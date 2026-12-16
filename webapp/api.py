from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, request

from . import analytics, db
from .coach import get_coach, get_day_coach, refresh_coach, refresh_day_coach
from .coach.service import CoachError

api = Blueprint("api", __name__)


@api.get("/settings")
def get_settings():
    return jsonify(db.get_settings(g.db))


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


@api.get("/checkins")
def list_checkins():
    """Recent self-reported emotional check-ins (not Whoop HR stress)."""
    try:
        limit = min(60, max(1, int(request.args.get("limit", "21"))))
    except ValueError:
        return jsonify({"error": "limit must be an integer"}), 400
    rows = g.db.execute(
        "SELECT id, ts, mood, stress, energy, tags, note FROM wellbeing "
        "WHERE source = 'checkin' ORDER BY ts DESC LIMIT ?",
        (limit,),
    ).fetchall()
    items = []
    for r in rows:
        try:
            tags = json.loads(r["tags"] or "[]")
        except (TypeError, json.JSONDecodeError):
            tags = []
        items.append(
            {
                "id": r["id"],
                "t": r["ts"][:16],
                "emotional_stress": r["stress"],
                "mood": r["mood"],
                "energy": r["energy"],
                "tags": tags,
                "note": r["note"],
            }
        )
    return jsonify({"checkins": items})


@api.post("/checkins")
def create_checkin():
    """Log emotional/work stress for the coach (self-report, not Whoop)."""
    payload = request.get_json(silent=True) or {}
    try:
        stress = int(payload.get("emotional_stress"))
    except (TypeError, ValueError):
        return jsonify({"error": "emotional_stress must be 0–3 (none → high)"}), 400
    if not 0 <= stress <= 3:
        return jsonify({"error": "emotional_stress must be 0–3 (none → high)"}), 400

    mood = payload.get("mood")
    if mood not in (None, ""):
        try:
            mood = int(mood)
        except (TypeError, ValueError):
            return jsonify({"error": "mood must be an integer 1–5"}), 400
        if not 1 <= mood <= 5:
            return jsonify({"error": "mood must be 1–5"}), 400
    else:
        mood = None

    note = (payload.get("note") or "").strip() or None
    if note and len(note) > 500:
        return jsonify({"error": "note is limited to 500 characters"}), 400

    tags = payload.get("tags") or []
    if not isinstance(tags, list):
        return jsonify({"error": "tags must be a list"}), 400
    tags = [str(t).strip()[:40] for t in tags if str(t).strip()][:8]
    if stress >= 2 and "emotional_stress" not in tags:
        tags.append("emotional_stress")
    if "work" in (payload.get("context") or "").lower() and "work" not in tags:
        tags.append("work")

    day = payload.get("date")
    if day:
        try:
            d = date.fromisoformat(str(day))
        except ValueError:
            return jsonify({"error": "date must be YYYY-MM-DD"}), 400
        ts = datetime.combine(d, datetime.min.time()).replace(hour=12).isoformat(timespec="seconds")
    else:
        ts = datetime.now().replace(microsecond=0).isoformat(timespec="seconds")

    with g.db:
        cur = g.db.execute(
            "INSERT INTO wellbeing (ts, mood, stress, energy, tags, note, source) VALUES (?, ?, ?, ?, ?, ?, 'checkin')",
            (ts, mood, stress, None, json.dumps(tags), note),
        )
        checkin_id = cur.lastrowid
    return jsonify(
        {
            "id": checkin_id,
            "t": ts[:16],
            "emotional_stress": stress,
            "mood": mood,
            "tags": tags,
            "note": note,
        }
    ), 201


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
