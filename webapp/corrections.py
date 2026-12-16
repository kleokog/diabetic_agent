"""Fast glucose treatments (Dextro Energy and similar), from Cronometer or a manual log."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any

# Energy tablets / glucose tabs used to treat a low. Avoid "energy bar" and "energy drink".
_CORRECTION_RE = re.compile(
    r"\b("
    r"dextro(?:se|sol)?(?:\s+energy)?|"
    r"glucose\s*(?:tab(?:let)?s?|gel)s?|"
    r"glucotabs?|"
    r"energy\s*tablets?|"
    r"lift\s+glucose|"
    r"hypo\s*(?:tab(?:let)?s?|treatment)"
    r")\b",
    re.IGNORECASE,
)


def is_correction_food(name: str | None) -> bool:
    return bool(name and _CORRECTION_RE.search(name))


def tag_existing(conn: sqlite3.Connection) -> int:
    """Mark already-imported food rows whose names are glucose treatments."""
    rows = conn.execute("SELECT id, name FROM food_items WHERE role != 'correction' OR role IS NULL").fetchall()
    ids = [r["id"] for r in rows if is_correction_food(r["name"])]
    if not ids:
        return 0
    conn.executemany("UPDATE food_items SET role = 'correction' WHERE id = ?", [(i,) for i in ids])
    return len(ids)


def list_between(
    conn: sqlite3.Connection,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    """Treatments in [start, end), with nearby glucose when CGM exists."""
    rows = conn.execute(
        "SELECT ts, name, amount, carbs, source FROM food_items "
        "WHERE role = 'correction' AND ts >= ? AND ts < ? ORDER BY ts",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        nearby = conn.execute(
            "SELECT ts, mg_dl FROM glucose WHERE ts >= ? AND ts < ? ORDER BY ts",
            (
                (ts - timedelta(minutes=25)).isoformat(timespec="seconds"),
                (ts + timedelta(minutes=90)).isoformat(timespec="seconds"),
            ),
        ).fetchall()
        before = [r for r in nearby if datetime.fromisoformat(r["ts"]) <= ts]
        after = [r for r in nearby if datetime.fromisoformat(r["ts"]) > ts]
        later_peak = max(after, key=lambda r: float(r["mg_dl"])) if after else None
        item: dict[str, Any] = {
            "t": row["ts"][:16],
            "name": row["name"],
            "amount": row["amount"] or None,
            "carbs_g": row["carbs"],
            "source": row["source"],
            "kind": "fast_glucose_treatment",
        }
        if before:
            item["glucose_at_mg_dl"] = round(float(before[-1]["mg_dl"]))
            item["glucose_at_t"] = before[-1]["ts"][:16]
        if later_peak is not None:
            item["glucose_within_90min_peak_mg_dl"] = round(float(later_peak["mg_dl"]))
            item["glucose_within_90min_peak_t"] = later_peak["ts"][:16]
        out.append(item)
    return out
