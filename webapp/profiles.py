"""Switch the open dashboard between the personal log and Manchester study users."""

from __future__ import annotations

from pathlib import Path

import os

from flask import Request

from . import db

COOKIE = "diabeatthis_profile"
PERSONAL_ID = "me"
STUDY_IDS = (
    "2301", "2302", "2303", "2304", "2305", "2306", "2307", "2308", "2309",
    "2310", "2313", "2314", "2320", "2401", "2403", "2404", "2405",
)
LOCAL_STUDY_DIR = db.PROJECT_ROOT.parent / "diabetes_research" / "datasets" / "T1D-UOM_derived"
PACKAGED_STUDY_DIR = db.PROJECT_ROOT / "study_data"


def study_dir() -> Path:
    """Find the Manchester study databases on this Mac or inside a Railway image."""
    override = os.environ.get("STUDY_DB_DIR", "").strip()
    if override:
        return Path(override)
    if any((LOCAL_STUDY_DIR / f"diabeatthis_{pid}.db").exists() for pid in STUDY_IDS):
        return LOCAL_STUDY_DIR
    return PACKAGED_STUDY_DIR


def study_db(profile_id: str) -> Path:
    return study_dir() / f"diabeatthis_{profile_id}.db"


def share_mode() -> bool:
    return os.environ.get("DIABEATTHIS_SHARE") == "1"


def available_ids() -> list[str]:
    ids = [] if share_mode() else [PERSONAL_ID]
    ids.extend(pid for pid in STUDY_IDS if study_db(pid).exists())
    return ids


def default_id() -> str:
    ids = available_ids()
    if not ids:
        raise RuntimeError("No study databases are available to share.")
    return ids[0]


def selected_id(request: Request) -> str:
    chosen = (request.cookies.get(COOKIE) or default_id()).strip()
    return chosen if chosen in available_ids() else default_id()


def db_for(profile_id: str) -> Path:
    if profile_id == PERSONAL_ID:
        if share_mode():
            raise RuntimeError("The personal profile is not available in the shared dashboard.")
        return db.db_path()
    return study_db(profile_id)


def device_labels(settings: dict, profile_id: str) -> tuple[str, str]:
    glucose = (settings.get("glucose_device") or settings.get("glucose_source_label") or "").strip()
    insulin = (settings.get("insulin_device") or "").strip()
    if profile_id == PERSONAL_ID:
        glucose = glucose or "Libre"
        insulin = insulin or "Insulin pens"
    return glucose or "Glucose device not recorded", insulin or "Insulin device not recorded"


def profile_payload(profile_id: str) -> dict:
    path = db_for(profile_id)
    conn = db.connect(path)
    try:
        db.migrate(conn)
        settings = db.get_settings(conn)
        latest = conn.execute("SELECT MAX(ts) FROM glucose").fetchone()[0]
    finally:
        conn.close()
    glucose, insulin = device_labels(settings, profile_id)
    label = "My profile" if profile_id == PERSONAL_ID else f"User {profile_id}"
    return {
        "id": profile_id,
        "label": label,
        "glucose_device": glucose,
        "insulin_device": insulin,
        "latest_data_date": latest[:10] if latest else None,
    }
