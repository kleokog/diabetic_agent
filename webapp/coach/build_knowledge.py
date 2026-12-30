"""Build the local pump-book RAG index.

Usage, from diabetic_agent_project:
  python -m webapp.coach.build_knowledge
"""

from __future__ import annotations

from dotenv import load_dotenv

from ..db import PROJECT_ROOT
from .knowledge import INDEX_PATH, build_index, extract_chunks, pdf_path


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    source = pdf_path()
    if not source.exists():
        raise SystemExit(f"PDF not found: {source}")
    chunks = extract_chunks(source)
    print(f"Extracted {len(chunks)} chunks from {source.name}")
    path = build_index(source)
    print(f"Wrote {path} ({INDEX_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
