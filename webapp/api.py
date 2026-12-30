from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, make_response, request

from . import analytics, db, profiles
from .coach import get_coach, get_day_coach, refresh_coach, refresh_day_coach
from .coach.service import CoachError

api = Blueprint("api", __name__)


def _profile_info() -> dict:
    return profiles.profile_payload(getattr(g, "profile_id", profiles.default_id()))


@api.get("/profiles")
def list_profiles():
    current = getattr(g, "profile_id", profiles.default_id())
    return jsonify(
        {
            "current": current,
            "profiles": [profiles.profile_payload(profile_id) for profile_id in profiles.available_ids()],
        }
    )


@api.post("/profile")
def set_profile():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400
    profile_id = str(data.get("id") or "").strip()
    if profile_id not in profiles.available_ids():
        return jsonify({"error": "Unknown profile"}), 400
    payload = profiles.profile_payload(profile_id)
    response = make_response(jsonify(payload))
    response.set_cookie(
        profiles.COOKIE,
        profile_id,
        max_age=90 * 24 * 60 * 60,
        samesite="Lax",
        httponly=True,
        path="/",
    )
    return response


@api.get("/settings")
def get_settings():
    settings = db.get_settings(g.db)
    info = _profile_info()
    settings["profile_id"] = info["id"]
    settings["profile_label"] = info["label"]
    settings["glucose_device"] = info["glucose_device"]
    settings["insulin_device"] = info["insulin_device"]
    if profiles.share_mode():
        settings["librelinkup_email"] = ""
        settings["librelinkup_password"] = ""
        settings["librelinkup_patient_id"] = ""
    return jsonify(settings)


@api.put("/settings")
def put_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400
    try:
        return jsonify(db.update_settings(g.db, data))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400


@api.get("/today")
def today():
    """Glucose for one day: today by default, or the latest day with data if today has none."""
    settings = db.get_settings(g.db)
    latest = analytics.latest_glucose_date(g.db)
    requested = request.args.get("date")
    if requested:
        try:
            day = date.fromisoformat(requested)
        except ValueError:
            return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    elif latest and latest < date.today():
        day = latest
    else:
        day = date.today()

    summary = analytics.day_summary(
        g.db,
        day,
        settings["target_low"],
        settings["target_high"],
        cv_unstable_pct=float(settings["cv_unstable_pct"]),
    )
    summary.update(
        today=date.today().isoformat(),
        latest_data_date=latest.isoformat() if latest else None,
        target_low=settings["target_low"],
        target_high=settings["target_high"],
        cv_unstable_pct=settings["cv_unstable_pct"],
    )
    summary["dataset_label"] = settings.get("dataset_label") or ""
    summary["glucose_source_label"] = settings.get("glucose_source_label") or ""
    info = _profile_info()
    summary["profile_id"] = info["id"]
    summary["profile_label"] = info["label"]
    summary["glucose_device"] = info["glucose_device"]
    summary["insulin_device"] = info["insulin_device"]
    return jsonify(summary)


@api.get("/trends")
def trends():
    """Period metrics with glycemic variability as a first-class outcome."""
    settings = db.get_settings(g.db)
    days_raw = request.args.get("days", "14")
    try:
        days = int(days_raw)
    except ValueError:
        return jsonify({"error": "days must be an integer"}), 400
    if days not in (7, 14, 30, 90):
        return jsonify({"error": "days must be 7, 14, 30 or 90"}), 400

    end = None
    if request.args.get("end"):
        try:
            end = date.fromisoformat(request.args["end"])
        except ValueError:
            return jsonify({"error": "end must be YYYY-MM-DD"}), 400

    summary = analytics.trends_summary(
        g.db,
        days=days,
        end=end,
        target_low=settings["target_low"],
        target_high=settings["target_high"],
        cv_unstable_pct=float(settings["cv_unstable_pct"]),
    )
    return jsonify(summary)


@api.get("/lifestyle")
def lifestyle():
    """Simple food + sleep/activity views for Cronometer and Whoop data."""
    settings = db.get_settings(g.db)
    days_raw = request.args.get("days", "14")
    try:
        days = int(days_raw)
    except ValueError:
        return jsonify({"error": "days must be an integer"}), 400
    if days not in (7, 14, 30, 90):
        return jsonify({"error": "days must be 7, 14, 30 or 90"}), 400
    return jsonify(
        analytics.lifestyle_summary(
            g.db,
            days=days,
            target_high=settings["target_high"],
            settings=settings,
        )
    )


@api.post("/insulin/reapply-priming")
def insulin_reapply_priming():
    """Re-run pen priming / long-acting rules on stored Libre insulin."""
    from .importers import libre

    settings = db.get_settings(g.db)
    return jsonify(libre.reapply_priming(g.db, settings))


def _coach_days_arg(raw: str | None, default: str = "7"):
    try:
        days = int(raw or default)
    except ValueError:
        return None, (jsonify({"error": "days must be an integer"}), 400)
    if days not in (7, 14, 30):
        return None, (jsonify({"error": "days must be 7, 14 or 30"}), 400)
    return days, None


@api.get("/coach")
def coach_get():
    """Latest active finding cards (+ coverage meta). Default window preview: 7 days."""
    days, err = _coach_days_arg(request.args.get("days"), "7")
    if err:
        return err
    return jsonify(get_coach(g.db, days=days))


@api.post("/coach/refresh")
def coach_refresh():
    """Rebuild context for the chosen window, call the LLM, persist ranked findings."""
    payload = request.get_json(silent=True) or {}
    days, err = _coach_days_arg(
        str(payload.get("days")) if payload.get("days") is not None else request.args.get("days"),
        "7",
    )
    if err:
        return err
    try:
        return jsonify(refresh_coach(g.db, days=days))
    except CoachError as exc:
        return jsonify({"error": str(exc)}), exc.status


@api.get("/coach/day")
def coach_day_get():
    """Findings + meal context for one day (08:00 → next 08:00)."""
    raw = request.args.get("date")
    if not raw:
        return jsonify({"error": "date is required (YYYY-MM-DD)"}), 400
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    return jsonify(get_day_coach(g.db, day))


@api.post("/coach/day/refresh")
def coach_day_refresh():
    """Generate meal-centred findings for one day (08:00 → next 08:00)."""
    payload = request.get_json(silent=True) or {}
    raw = payload.get("date") or request.args.get("date")
    if not raw:
        return jsonify({"error": "date is required (YYYY-MM-DD)"}), 400
    try:
        day = date.fromisoformat(str(raw))
    except ValueError:
        return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    try:
        return jsonify(refresh_day_coach(g.db, day))
    except CoachError as exc:
        return jsonify({"error": str(exc)}), exc.status


FEELINGS = {"happy", "sad", "fear", "anger", "disgust", "surprise"}


def _journal_stress(payload: dict) -> int:
    try:
        stress = int(payload.get("stress"))
    except (TypeError, ValueError) as exc:
        raise ValueError("stress must be a whole number from 1 to 10") from exc
    if not 1 <= stress <= 10:
        raise ValueError("stress must be a whole number from 1 to 10")
    return stress


def _journal_feeling(payload: dict) -> str:
    feeling = str(payload.get("feeling") or "").strip().lower()
    if feeling not in FEELINGS:
        raise ValueError("feeling must be happy, sad, fear, anger, disgust, or surprise")
    return feeling


def _journal_note(payload: dict, *, limit: int = 1000) -> str | None:
    note = (payload.get("note") or "").strip() or None
    if note and len(note) > limit:
        raise ValueError(f"note is limited to {limit} characters")
    return note


def _parse_local_dt(raw: str, field: str) -> datetime:
    try:
        return datetime.fromisoformat(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"{field} must be a local date and time") from exc


def _journal_row(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"] or "event",
        "start": row["ts"][:16],
        "end": (row["end_ts"] or "")[:16] or None,
        "day": row["day"],
        "stress": row["stress"],
        "feeling": row["feeling"],
        "note": row["note"],
    }


@api.get("/journal")
def list_journal():
    """Overwhelming moments and the end-of-day review, optionally for one day."""
    day = (request.args.get("day") or "").strip()
    if day:
        try:
            date.fromisoformat(day)
        except ValueError:
            return jsonify({"error": "day must be YYYY-MM-DD"}), 400
        events = g.db.execute(
            "SELECT id, ts, end_ts, day, stress, feeling, note, kind FROM wellbeing "
            "WHERE source = 'journal_event' AND COALESCE(day, substr(ts, 1, 10)) = ? "
            "ORDER BY ts",
            (day,),
        ).fetchall()
        days = g.db.execute(
            "SELECT id, ts, end_ts, day, stress, feeling, note, kind FROM wellbeing "
            "WHERE source = 'journal_day' AND day = ? ORDER BY ts DESC",
            (day,),
        ).fetchall()
        return jsonify({"events": [_journal_row(r) for r in events], "days": [_journal_row(r) for r in days]})
    try:
        limit = min(60, max(1, int(request.args.get("limit", "21"))))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    events = g.db.execute(
        "SELECT id, ts, end_ts, day, stress, feeling, note, kind FROM wellbeing "
        "WHERE source = 'journal_event' ORDER BY ts DESC LIMIT ?",
        (limit,),
    ).fetchall()
    days = g.db.execute(
        "SELECT id, ts, end_ts, day, stress, feeling, note, kind FROM wellbeing "
        "WHERE source = 'journal_day' ORDER BY day DESC, ts DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return jsonify({"events": [_journal_row(r) for r in events], "days": [_journal_row(r) for r in days]})


@api.post("/journal/event")
def create_journal_event():
    """Log an overwhelming moment: stress, feeling, optional note, and time span."""
    payload = request.get_json(silent=True) or {}
    try:
        stress = _journal_stress(payload)
        feeling = _journal_feeling(payload)
        note = _journal_note(payload)
        start = _parse_local_dt(payload.get("start") or "", "start")
        end = _parse_local_dt(payload.get("end") or "", "end")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if end < start:
        return jsonify({"error": "end must be at or after start"}), 400
    start_s = start.replace(microsecond=0).isoformat(timespec="seconds")
    end_s = end.replace(microsecond=0).isoformat(timespec="seconds")
    with g.db:
        cur = g.db.execute(
            "INSERT INTO wellbeing (ts, end_ts, day, stress, feeling, note, kind, tags, source) "
            "VALUES (?, ?, ?, ?, ?, ?, 'event', '[]', 'journal_event')",
            (start_s, end_s, start.date().isoformat(), stress, feeling, note),
        )
        row_id = cur.lastrowid
    return jsonify(
        {
            "id": row_id,
            "kind": "event",
            "start": start_s[:16],
            "end": end_s[:16],
            "day": start.date().isoformat(),
            "stress": stress,
            "feeling": feeling,
            "note": note,
        }
    ), 201


@api.post("/journal/day")
def save_journal_day():
    """Save or replace the free-text end-of-day review for one date."""
    payload = request.get_json(silent=True) or {}
    try:
        note = _journal_note(payload, limit=2000)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not note:
        return jsonify({"error": "day review is required"}), 400
    try:
        day = date.fromisoformat(str(payload.get("day") or ""))
    except ValueError:
        return jsonify({"error": "day must be YYYY-MM-DD"}), 400
    ts = datetime.now().replace(microsecond=0).isoformat(timespec="seconds")
    day_s = day.isoformat()
    with g.db:
        existing = g.db.execute(
            "SELECT id FROM wellbeing WHERE source = 'journal_day' AND day = ?",
            (day_s,),
        ).fetchone()
        if existing:
            g.db.execute(
                "UPDATE wellbeing SET ts = ?, stress = NULL, feeling = NULL, note = ?, kind = 'day' WHERE id = ?",
                (ts, note, existing["id"]),
            )
            row_id = existing["id"]
        else:
            cur = g.db.execute(
                "INSERT INTO wellbeing (ts, day, note, kind, tags, source) "
                "VALUES (?, ?, ?, 'day', '[]', 'journal_day')",
                (ts, day_s, note),
            )
            row_id = cur.lastrowid
    return jsonify({"id": row_id, "kind": "day", "day": day_s, "note": note}), 201


@api.get("/corrections")
def list_glucose_corrections():
    """Recent fast glucose treatments (Dextro Energy and similar)."""
    from .corrections import list_between

    try:
        limit = min(60, max(1, int(request.args.get("limit", "21"))))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    end = datetime.now().replace(microsecond=0)
    start = end - timedelta(days=21)
    items = list_between(g.db, start, end)
    return jsonify({"corrections": list(reversed(items))[:limit]})


@api.post("/corrections")
def create_glucose_correction():
    """Log a glucose tablet / energy tablet used to treat a low."""
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "Dextro Energy").strip()
    if not name or len(name) > 120:
        return jsonify({"error": "name is required (max 120 characters)"}), 400
    raw_ts = (payload.get("ts") or "").strip()
    if raw_ts:
        try:
            ts = datetime.fromisoformat(raw_ts)
        except ValueError:
            return jsonify({"error": "ts must be a local datetime"}), 400
    else:
        ts = datetime.now().replace(microsecond=0)
    tablets = payload.get("tablets")
    amount = (payload.get("amount") or "").strip()
    if tablets not in (None, ""):
        try:
            tablets_n = int(tablets)
        except (TypeError, ValueError):
            return jsonify({"error": "tablets must be a whole number"}), 400
        if not 1 <= tablets_n <= 30:
            return jsonify({"error": "tablets must be between 1 and 30"}), 400
        if not amount:
            amount = f"{tablets_n} tablet" + ("s" if tablets_n != 1 else "")
    carbs = payload.get("carbs")
    if carbs not in (None, ""):
        try:
            carbs_n = float(carbs)
        except (TypeError, ValueError):
            return jsonify({"error": "carbs must be a number of grams"}), 400
        if not 0 <= carbs_n <= 120:
            return jsonify({"error": "carbs must be between 0 and 120 g"}), 400
    else:
        carbs_n = None
    ts_s = ts.replace(microsecond=0).isoformat(timespec="seconds")
    with g.db:
        cur = g.db.execute(
            "INSERT INTO food_items (ts, name, amount, carbs, role, nutrition_basis, source) "
            "VALUES (?, ?, ?, ?, 'correction', 'exact', 'manual')",
            (ts_s, name, amount or None, carbs_n),
        )
        item_id = cur.lastrowid
    return jsonify(
        {
            "id": item_id,
            "t": ts_s[:16],
            "name": name,
            "amount": amount or None,
            "carbs_g": carbs_n,
            "source": "manual",
        }
    ), 201
