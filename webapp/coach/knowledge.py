"""Local RAG index for the insulin-pump and CGM book."""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from ..db import PROJECT_ROOT

EMBED_MODEL = "text-embedding-3-small"
INDEX_PATH = PROJECT_ROOT / "data" / "coach_knowledge" / "pump_book.json"
PACKAGED_INDEX_PATH = Path(__file__).resolve().parent / "pump_book.json"


def index_path() -> Path:
    """Use the local RAG index on this Mac, or the copy packaged for Railway."""
    override = os.environ.get("COACH_INDEX_PATH", "").strip()
    if override:
        return Path(override)
    if INDEX_PATH.exists():
        return INDEX_PATH
    return PACKAGED_INDEX_PATH
DEFAULT_PDF = (
    PROJECT_ROOT.parent
    / "diabetes_research"
    / "diabetes_source_of_turth"
    / "Antlies Insoulinis LQ for EDE - SECURED - watermark.pdf"
)
BOOK_TITLE = "Αντλίες Ινσουλίνης. Συνεχής Παρακολούθηση Σακχάρου"
MAX_CONTEXT_CHARS = 22000
TOP_CHUNKS = 10

_HEADER = re.compile(
    r"^(?:Ανδριανή Βαζαίου\s*•\s*Άγγελος Παππάς|Αντλίες Ινσουλίνης)\s*",
    re.IGNORECASE,
)
_PRINTED_PAGE = re.compile(r"Παππάς\s+([0-9]{1,3}|[ivxlcdm]+)\b", re.IGNORECASE)


def pdf_path() -> Path:
    override = os.environ.get("COACH_SOURCE_PDF", "").strip()
    return Path(override) if override else DEFAULT_PDF


def _clean_page(text: str) -> str:
    lines = []
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        line = _HEADER.sub("", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _printed_page(text: str, pdf_page: int) -> str:
    for line in (text or "").splitlines()[:8]:
        token = line.strip()
        if re.fullmatch(r"[0-9]{1,3}|[ivxlcdm]+", token, re.IGNORECASE):
            return token
    match = _PRINTED_PAGE.search(text[:160])
    return match.group(1) if match else str(pdf_page)


def _is_reference(text: str) -> bool:
    head = text[:120]
    if "Βιβλιογραφία" in head:
        return True
    latin = sum(ch.isascii() and ch.isalpha() for ch in text)
    greek = sum("\u0370" <= ch <= "\u03ff" or "\u1f00" <= ch <= "\u1fff" for ch in text)
    return latin > max(80, greek)


def extract_chunks(path: Path | None = None) -> list[dict[str, Any]]:
    from pypdf import PdfReader

    source = path or pdf_path()
    reader = PdfReader(str(source))
    if reader.is_encrypted:
        reader.decrypt("")
    chunks: list[dict[str, Any]] = []
    for index, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        printed = _printed_page(raw, index)
        text = _clean_page(raw)
        if len(text) < 80 or _is_reference(text):
            continue
        pieces = _split_text(text)
        for part, piece in enumerate(pieces, start=1):
            chunks.append(
                {
                    "id": f"p{index}-{part}",
                    "pdf_page": index,
                    "page": printed,
                    "text": piece,
                }
            )
    return chunks


def _split_text(text: str, size: int = 1600, overlap: int = 200) -> list[str]:
    if len(text) <= size:
        return [text]
    pieces = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [piece for piece in pieces if piece]


def _client():
    from openai import OpenAI

    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    return OpenAI(api_key=key)


def embed_texts(texts: list[str]) -> list[list[float]]:
    client = _client()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 40):
        batch = texts[start : start + 40]
        response = client.embeddings.create(model=EMBED_MODEL, input=batch)
        ordered = sorted(response.data, key=lambda item: item.index)
        vectors.extend([[round(float(x), 6) for x in item.embedding] for item in ordered])
    return vectors


def build_index(path: Path | None = None) -> Path:
    chunks = extract_chunks(path)
    vectors = embed_texts([chunk["text"] for chunk in chunks])
    for chunk, vector in zip(chunks, vectors):
        chunk["embedding"] = vector
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "title": BOOK_TITLE,
        "source": str(path or pdf_path()),
        "embed_model": EMBED_MODEL,
        "chunks": chunks,
    }
    INDEX_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    load_index.cache_clear()
    return INDEX_PATH


@lru_cache(maxsize=1)
def load_index() -> dict[str, Any]:
    path = index_path()
    if not path.exists():
        raise RuntimeError(
            "The pump-book index is missing. Build it with: "
            "python -m webapp.coach.build_knowledge"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def retrieval_queries(pack: dict[str, Any]) -> list[str]:
    """One Greek query per topic present in the day, so each chapter can be retrieved."""
    examples = pack.get("examples") or {}
    summary = pack.get("day_summary") or {}
    queries = []
    lows = examples.get("low_episodes") or summary.get("low_episode_count")
    highs = examples.get("high_episodes") or examples.get("high_peaks")
    meals = examples.get("meal_glucose_windows") or (pack.get("meals") or {}).get("source") == "logged"
    workouts = summary.get("workouts") or []
    activity = ((pack.get("lifestyle") or {}).get("activity") or {})
    exercised = bool(workouts or activity.get("walk_days") or activity.get("training_days"))
    pen = ((pack.get("profile") or {}).get("insulin_delivery") or "") == "pen"
    if lows:
        queries.append("Κεφάλαιο 11. Η υπογλυκαιμία και η αντιμετώπισή της. Θεραπεία με υδατάνθρακες και επανέλεγχος.")
    if highs:
        queries.append("Κεφάλαιο 12. Η υπεργλυκαιμία και η αντιμετώπισή της. Αίτια και διόρθωση με ινσουλίνη.")
    if examples.get("overnight_windows"):
        queries.append(
            "βασική ινσουλίνη με πένα και νυχτερινή υπεργλυκαιμία"
            if pen
            else "νυχτερινός βασικός ρυθμός αντλίας ινσουλίνης και νυχτερινή υπεργλυκαιμία"
        )
    if meals:
        queries.append(
            "γευματική δόση ινσουλίνης με πένα. Υδατάνθρακες, λίπος και πρωτεΐνη, καθυστερημένη άνοδος."
            if pen
            else "Κεφάλαιο 7. Τύποι δόσεων bolus. Γεύμα, υδατάνθρακες, λίπος και πρωτεΐνη, καθυστερημένη άνοδος."
        )
    if exercised:
        queries.append(
            "άσκηση και ινσουλίνη με πένα. Περπάτημα, υπογλυκαιμία, μείωση δόσης."
            if pen
            else "Κεφάλαιο 14. Φυσική δραστηριότητα και αντλία. Άσκηση, περπάτημα, μείωση ινσουλίνης."
        )
    if pack.get("sleep") or ((pack.get("coverage") or {}).get("sleep") or {}).get("available"):
        queries.append("ύπνος νυχτερινή γλυκόζη")
    if pack.get("glucose_corrections") or examples.get("glucose_corrections"):
        queries.append("διόρθωση υπογλυκαιμίας υπερδιόρθωση υπεργλυκαιμία")
    if not queries:
        queries.append(
            "πένα ινσουλίνης υπογλυκαιμία υπεργλυκαιμία γεύμα δόση"
            if pen
            else "αντλία ινσουλίνης υπογλυκαιμία υπεργλυκαιμία γεύμα δόση"
        )
    return queries


def retrieval_query(pack: dict[str, Any]) -> str:
    """Greek query, because the book is Greek and English queries match the bibliography."""
    return ". ".join(retrieval_queries(pack))


def retrieve(pack: dict[str, Any], *, limit: int = TOP_CHUNKS) -> list[dict[str, Any]]:
    index = load_index()
    chunks = [
        chunk
        for chunk in (index.get("chunks") or [])
        if not _is_reference(chunk.get("text") or "")
        and int(chunk.get("pdf_page") or 0) >= 12
        and not re.fullmatch(r"[ivxlcdm]+", str(chunk.get("page") or ""), re.IGNORECASE)
    ]
    if not chunks:
        return []
    queries = retrieval_queries(pack)
    query_vecs = np.array(embed_texts(queries), dtype=np.float32)
    matrix = np.array([chunk["embedding"] for chunk in chunks], dtype=np.float32)
    chunk_norm = np.linalg.norm(matrix, axis=1)
    chunk_norm[chunk_norm == 0] = 1.0
    best: dict[int, float] = {}
    chosen_ids: list[int] = []
    per_query = 2
    for query_vec in query_vecs:
        query_norm = np.linalg.norm(query_vec) or 1.0
        scores = (matrix @ query_vec) / (chunk_norm * query_norm)
        taken = 0
        for idx in np.argsort(-scores):
            idx = int(idx)
            best[idx] = max(best.get(idx, -1.0), float(scores[idx]))
            if idx in chosen_ids:
                continue
            chosen_ids.append(idx)
            taken += 1
            if taken >= per_query:
                break
    chosen: list[dict[str, Any]] = []
    used = 0
    for idx in chosen_ids:
        chunk = chunks[idx]
        text = chunk["text"]
        if used + len(text) > MAX_CONTEXT_CHARS and chosen:
            continue
        chosen.append(
            {
                "page": chunk["page"],
                "pdf_page": chunk["pdf_page"],
                "score": round(best[idx], 4),
                "text": text,
            }
        )
        used += len(text)
        if len(chosen) >= limit:
            break
    chosen.sort(key=lambda item: (int(item["pdf_page"]), item["page"]))
    return chosen


def format_passages(passages: list[dict[str, Any]]) -> str:
    blocks = [
        f"Source of truth: {BOOK_TITLE}.",
        "Use only these retrieved pages for recommendations. Cite the printed book page.",
    ]
    for passage in passages:
        blocks.append(
            f"[Book page {passage['page']} | PDF page {passage['pdf_page']}]\n{passage['text']}"
        )
    return "\n\n".join(blocks)
