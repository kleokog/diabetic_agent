"""Coverage-aware context pack for the LLM coach."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from .. import analytics, db
from ..corrections import is_correction_food, list_between as list_corrections
from ..analytics import LOW, VERY_HIGH, VERY_LOW

DEFAULT_COACH_DAYS = 7
ALLOWED_COACH_DAYS = (7, 14, 30)
# Day coach window: ~08:00 on the selected day → 08:00 next day, so overnight
# effects of that day's meals/exercise stay with that day's analysis.
DAY_ANALYSIS_HOUR = 8


def day_analysis_window(day: date) -> tuple[datetime, datetime]:
    """Return [start, end) for day-coach analysis (08:00 → next 08:00)."""
    start = datetime.combine(day, datetime.min.time()).replace(hour=DAY_ANALYSIS_HOUR)
    return start, start + timedelta(days=1)


def _slim_trends(trends: dict[str, Any]) -> dict[str, Any]:
    var = trends.get("variability") or {}
    period = var.get("period")
    hour_highlights = []
    for row in trends.get("hour_bands") or []:
        high = float(row.get("high_pct") or 0)
        low = float(row.get("low_pct") or 0)
        if high >= 35 or low >= 15:
            hour_highlights.append(
                {
                    "hour": row["hour"],
                    "high_pct": high,
                    "low_pct": low,
                    "in_range_pct": row.get("in_range_pct"),
                }
            )

    daily_cv = [
        {
            "date": d["date"],
            "cv_pct": d.get("cv_pct"),
            "spectrum": d.get("spectrum"),
            "average": d.get("average"),
            "n": d.get("n"),
        }
        for d in (var.get("daily") or [])
        if d.get("cv_pct") is not None
    ]
    daily_cv_sorted = sorted(daily_cv, key=lambda d: d["cv_pct"] or 0, reverse=True)
    notable_days = daily_cv_sorted[:3] + sorted(daily_cv, key=lambda d: d["cv_pct"] or 999)[:2]

    lows = trends.get("lows")
    low_count = lows if isinstance(lows, int) else len(lows or [])
    return {
        "start": trends["start"],
        "end": trends["end"],
        "days": trends["days"],
        "readings_n": trends.get("readings_n"),
        "average": trends.get("average"),
        "avg_delta": trends.get("avg_delta"),
        "gmi": trends.get("gmi"),
        "tir_pct": trends.get("tir_pct"),
        "tir_delta": trends.get("tir_delta"),
        "bands": trends.get("bands"),
        "cv": {
            "period": period,
            "within_day_cv_pct": var.get("within_day_cv_pct"),
            "day_to_day_sd": var.get("day_to_day_sd"),
            "unstable_days": var.get("unstable_days"),
            "days_with_cv": var.get("days_with_cv"),
            "cv_delta": trends.get("cv_delta"),
        },
        "notable_cv_days": notable_days[:5],
        "hour_risk_windows": hour_highlights[:8],
        "low_episode_count": low_count,
    }


def _slim_lifestyle(life: dict[str, Any]) -> dict[str, Any]:
    food = life.get("food") or {}
    sleep = life.get("sleep") or {}
    activity = life.get("activity") or {}
    daily_macros = food.get("daily_macros") or []
    high_carb_days = sorted(
        [d for d in daily_macros if d.get("carbs") is not None],
        key=lambda d: d["carbs"],
        reverse=True,
    )[:5]
    act_daily = activity.get("daily") or []
    train_days = [d for d in act_daily if d.get("training_strain") is not None][:8]
    walk_days = [d for d in act_daily if d.get("est_steps") is not None][:8]
    return {
        "start": life.get("start"),
        "end": life.get("end"),
        "has_food": life.get("has_food"),
        "has_sleep": life.get("has_sleep"),
        "has_activity": life.get("has_activity"),
        "food": {
            "logged_days": food.get("logged_days"),
            "avg_carbs": food.get("avg_carbs"),
            "macro_pct": food.get("macro_pct"),
            "avg_meals_per_day": food.get("avg_meals_per_day"),
            "avg_snacks_per_day": food.get("avg_snacks_per_day"),
            "highest_carb_days": high_carb_days,
            "insights": food.get("insights"),
        },
        "sleep": {
            "overall": sleep.get("overall"),
            "weekday": {
                "nights": (sleep.get("weekday") or {}).get("nights"),
                "avg_hours": (sleep.get("weekday") or {}).get("avg_hours"),
                "typical_bedtime": (sleep.get("weekday") or {}).get("typical_bedtime"),
                "typical_wake": (sleep.get("weekday") or {}).get("typical_wake"),
                "avg_quality_pct": (sleep.get("weekday") or {}).get("avg_quality_pct"),
            },
            "weekend": {
                "nights": (sleep.get("weekend") or {}).get("nights"),
                "avg_hours": (sleep.get("weekend") or {}).get("avg_hours"),
                "typical_bedtime": (sleep.get("weekend") or {}).get("typical_bedtime"),
                "typical_wake": (sleep.get("weekend") or {}).get("typical_wake"),
                "avg_quality_pct": (sleep.get("weekend") or {}).get("avg_quality_pct"),
            },
            "insights": sleep.get("insights"),
        },
        "activity": {
            "training_days": activity.get("training_days"),
            "training_day_pct": activity.get("training_day_pct"),
            "avg_training_strain": activity.get("avg_training_strain"),
            "avg_workout_hr": activity.get("avg_workout_hr"),
            "avg_resting_hr": activity.get("avg_resting_hr"),
            "avg_hrv_ms": activity.get("avg_hrv_ms"),
            "avg_recovery_pct": activity.get("avg_recovery_pct"),
            "walk_days": activity.get("walk_days"),
            "avg_walk_min": activity.get("avg_walk_min"),
            "avg_est_steps": activity.get("avg_est_steps"),
            "steps_estimated": activity.get("steps_estimated"),
            "training_day_examples": train_days,
            "walk_day_examples": walk_days,
            "by_type": activity.get("by_type"),
            "insights": activity.get("insights"),
        },
    }


def _severity_low(nadir: float | None, duration_min: int | None) -> str:
    if nadir is not None and nadir < VERY_LOW:
        return "severe"
    if duration_min is not None and duration_min >= 60:
        return "moderate"
    if nadir is not None and nadir < 60:
        return "moderate"
    return "mild"


def _severity_high(peak: float | None, duration_min: int | None, target_high: int) -> str:
    if peak is not None and peak >= VERY_HIGH:
        return "severe"
    if duration_min is not None and duration_min >= 120:
        return "moderate"
    if peak is not None and peak >= target_high + 50:
        return "moderate"
    return "mild"


def _time_bucket(hour: int) -> str:
    if 0 <= hour < 6:
        return "overnight"
    if 6 <= hour < 11:
        return "morning"
    if 11 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 21:
        return "evening"
    return "late_evening"


def _collect_low_episodes(rows: list[sqlite3.Row], threshold: int = LOW, min_minutes: int = 15) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    spell_start: datetime | None = None
    spell_end: datetime | None = None
    spell_nadir = None
    counted = False
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        value = float(row["mg_dl"])
        if value < threshold:
            if spell_start is None:
                spell_start, spell_nadir, counted = ts, value, False
            else:
                spell_nadir = min(spell_nadir, value) if spell_nadir is not None else value
            spell_end = ts
            if not counted and (ts - spell_start) >= timedelta(minutes=min_minutes):
                counted = True
        else:
            if counted and spell_start is not None and spell_end is not None:
                duration = int((spell_end - spell_start).total_seconds() / 60) + 15
                episodes.append(
                    {
                        "kind": "low",
                        "start": spell_start.isoformat(timespec="minutes"),
                        "end": spell_end.isoformat(timespec="minutes"),
                        "date": spell_start.date().isoformat(),
                        "nadir_mg_dl": round(spell_nadir) if spell_nadir is not None else None,
                        "duration_min": duration,
                        "threshold": threshold,
                        "very_low": spell_nadir is not None and spell_nadir < VERY_LOW,
                        "severity": _severity_low(spell_nadir, duration),
                        "time_of_day": _time_bucket(spell_start.hour),
                    }
                )
            spell_start, spell_end, spell_nadir, counted = None, None, None, False
    if counted and spell_start is not None and spell_end is not None:
        duration = int((spell_end - spell_start).total_seconds() / 60) + 15
        episodes.append(
            {
                "kind": "low",
                "start": spell_start.isoformat(timespec="minutes"),
                "end": spell_end.isoformat(timespec="minutes"),
                "date": spell_start.date().isoformat(),
                "nadir_mg_dl": round(spell_nadir) if spell_nadir is not None else None,
                "duration_min": duration,
                "threshold": threshold,
                "very_low": spell_nadir is not None and spell_nadir < VERY_LOW,
                "severity": _severity_low(spell_nadir, duration),
                "time_of_day": _time_bucket(spell_start.hour),
            }
        )
    return episodes


def _overnight_samples(rows: list[sqlite3.Row], target_high: int) -> list[dict[str, Any]]:
    """Per-night 00:00–06:00 min/max for dawn / overnight pattern examples."""
    by_night: dict[str, list[float]] = {}
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        if 0 <= ts.hour < 6:
            by_night.setdefault(ts.date().isoformat(), []).append(float(row["mg_dl"]))
    samples = []
    for day, values in sorted(by_night.items()):
        if len(values) < 4:
            continue
        samples.append(
            {
                "date": day,
                "min_mg_dl": round(min(values)),
                "max_mg_dl": round(max(values)),
                "avg_mg_dl": round(sum(values) / len(values)),
                "above_target": round(max(values)) > target_high,
                "below_70": round(min(values)) < LOW,
            }
        )
    # Prefer nights with clear movement.
    samples.sort(key=lambda s: abs(s["max_mg_dl"] - s["min_mg_dl"]), reverse=True)
    return samples[:6]


def _high_episodes(rows: list[sqlite3.Row], threshold: int = 180) -> list[dict[str, Any]]:
    """Spells above threshold with peak, duration, and severity."""
    episodes: list[dict[str, Any]] = []
    spell_start: datetime | None = None
    spell_end: datetime | None = None
    peak_ts = None
    peak_val = None
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        value = float(row["mg_dl"])
        if value > threshold:
            if spell_start is None:
                spell_start = ts
                peak_ts, peak_val = ts, value
            elif peak_val is None or value > peak_val:
                peak_ts, peak_val = ts, value
            spell_end = ts
        elif spell_start is not None and spell_end is not None and peak_ts is not None and peak_val is not None:
            duration = int((spell_end - spell_start).total_seconds() / 60) + 15
            episodes.append(
                {
                    "kind": "high",
                    "start": spell_start.isoformat(timespec="minutes"),
                    "end": spell_end.isoformat(timespec="minutes"),
                    "t": peak_ts.isoformat(timespec="minutes"),
                    "date": peak_ts.date().isoformat(),
                    "peak_mg_dl": round(peak_val),
                    "duration_min": duration,
                    "threshold": threshold,
                    "very_high": peak_val >= VERY_HIGH,
                    "severity": _severity_high(peak_val, duration, threshold),
                    "time_of_day": _time_bucket(spell_start.hour),
                }
            )
            spell_start, spell_end, peak_ts, peak_val = None, None, None, None
    if spell_start is not None and spell_end is not None and peak_ts is not None and peak_val is not None:
        duration = int((spell_end - spell_start).total_seconds() / 60) + 15
        episodes.append(
            {
                "kind": "high",
                "start": spell_start.isoformat(timespec="minutes"),
                "end": spell_end.isoformat(timespec="minutes"),
                "t": peak_ts.isoformat(timespec="minutes"),
                "date": peak_ts.date().isoformat(),
                "peak_mg_dl": round(peak_val),
                "duration_min": duration,
                "threshold": threshold,
                "very_high": peak_val >= VERY_HIGH,
                "severity": _severity_high(peak_val, duration, threshold),
                "time_of_day": _time_bucket(spell_start.hour),
            }
        )
    episodes.sort(key=lambda p: (0 if p["severity"] == "severe" else 1 if p["severity"] == "moderate" else 2, -(p["peak_mg_dl"] or 0)))
    return episodes


def _high_peaks(rows: list[sqlite3.Row], threshold: int = 180) -> list[dict[str, Any]]:
    """Backward-compatible peak list (top spells by peak)."""
    return [
        {
            "t": e["t"],
            "date": e["date"],
            "peak_mg_dl": e["peak_mg_dl"],
            "duration_min": e.get("duration_min"),
            "severity": e.get("severity"),
            "time_of_day": e.get("time_of_day"),
        }
        for e in _high_episodes(rows, threshold)[:8]
    ]


def _aggregate_excursions(
    low_eps: list[dict[str, Any]],
    high_eps: list[dict[str, Any]],
) -> dict[str, Any]:
    """Roll out-of-range spells into multi-day pattern buckets for the period coach."""
    def roll(eps: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for e in eps:
            tod = e.get("time_of_day") or "unknown"
            sev = e.get("severity") or "mild"
            key = (tod, sev)
            b = buckets.get(key)
            if b is None:
                b = {
                    "kind": kind,
                    "time_of_day": tod,
                    "severity": sev,
                    "count": 0,
                    "dates": [],
                    "example_starts": [],
                    "worst_mg_dl": None,
                    "longest_min": None,
                }
                buckets[key] = b
            b["count"] += 1
            day = e.get("date")
            if day and day not in b["dates"]:
                b["dates"].append(day)
            start = e.get("start") or e.get("t")
            if start and len(b["example_starts"]) < 3:
                b["example_starts"].append(start)
            level = e.get("nadir_mg_dl") if kind == "low" else e.get("peak_mg_dl")
            if level is not None:
                if b["worst_mg_dl"] is None:
                    b["worst_mg_dl"] = level
                elif kind == "low":
                    b["worst_mg_dl"] = min(b["worst_mg_dl"], level)
                else:
                    b["worst_mg_dl"] = max(b["worst_mg_dl"], level)
            dur = e.get("duration_min")
            if dur is not None:
                b["longest_min"] = dur if b["longest_min"] is None else max(b["longest_min"], dur)
        ranked = sorted(buckets.values(), key=lambda x: (-x["count"], 0 if x["severity"] == "severe" else 1))
        return ranked[:12]

    lows = roll(low_eps, "low")
    highs = roll(high_eps, "high")
    return {
        "low_episode_count": len(low_eps),
        "high_episode_count": len(high_eps),
        "low_by_time_and_severity": lows,
        "high_by_time_and_severity": highs,
        "note": (
            "Aggregate out-of-range spells across the window. "
            "Each bucket is a PATTERN candidate — explain WHY using dated examples, "
            "state severity from level + duration, then one TRY NEXT (or say what data is missing)."
        ),
    }


def _meal_linked_examples(
    conn: sqlite3.Connection,
    start: date,
    end: date,
    target_high: int,
) -> list[dict[str, Any]]:
    start_s = datetime.combine(start, datetime.min.time()).isoformat(timespec="seconds")
    end_s = datetime.combine(end + timedelta(days=1), datetime.min.time()).isoformat(timespec="seconds")
    meals = conn.execute(
        "SELECT start, label, carbs FROM eating_occasions WHERE start >= ? AND start < ? ORDER BY start",
        (start_s, end_s),
    ).fetchall()
    examples = []
    for meal in meals[:40]:
        meal_ts = datetime.fromisoformat(meal["start"])
        window_end = meal_ts + timedelta(hours=3)
        rows = analytics.stat_readings(analytics.glucose_between(conn, meal_ts, window_end))
        if len(rows) < 3:
            continue
        values = [float(r["mg_dl"]) for r in rows]
        peak = max(values)
        peak_row = max(rows, key=lambda r: float(r["mg_dl"]))
        if peak < target_high + 20:
            continue
        examples.append(
            {
                "meal_t": meal_ts.isoformat(timespec="minutes"),
                "label": meal["label"] or "Meal",
                "carbs": meal["carbs"],
                "pre_mg_dl": round(values[0]),
                "peak_mg_dl": round(peak),
                "peak_t": peak_row["ts"][:16],
                "rise_mg_dl": round(peak - values[0]),
            }
        )
    examples.sort(key=lambda e: e["rise_mg_dl"], reverse=True)
    return examples[:6]


def _workout_linked_examples(
    conn: sqlite3.Connection,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    start_s = datetime.combine(start, datetime.min.time()).isoformat(timespec="seconds")
    end_s = datetime.combine(end + timedelta(days=1), datetime.min.time()).isoformat(timespec="seconds")
    workouts = conn.execute(
        "SELECT start, end, activity, duration_min, strain FROM workouts "
        "WHERE start >= ? AND start < ? ORDER BY start",
        (start_s, end_s),
    ).fetchall()
    examples = []
    for w in workouts[:30]:
        w_start = datetime.fromisoformat(w["start"])
        w_end = datetime.fromisoformat(w["end"]) if w["end"] else w_start + timedelta(minutes=float(w["duration_min"] or 45))
        pre = analytics.stat_readings(analytics.glucose_between(conn, w_start - timedelta(minutes=30), w_start))
        during = analytics.stat_readings(analytics.glucose_between(conn, w_start, w_end + timedelta(hours=2)))
        if len(pre) < 1 or len(during) < 2:
            continue
        pre_v = round(float(pre[-1]["mg_dl"]))
        min_after = round(min(float(r["mg_dl"]) for r in during))
        max_after = round(max(float(r["mg_dl"]) for r in during))
        examples.append(
            {
                "t": w_start.isoformat(timespec="minutes"),
                "activity": w["activity"],
                "duration_min": w["duration_min"],
                "strain": w["strain"],
                "pre_mg_dl": pre_v,
                "min_during_or_2h_mg_dl": min_after,
                "max_during_or_2h_mg_dl": max_after,
                "delta_to_min": min_after - pre_v,
            }
        )
    examples.sort(key=lambda e: abs(e["delta_to_min"]), reverse=True)
    return examples[:6]


def _build_examples(
    conn: sqlite3.Connection,
    start: date,
    end: date,
    target_high: int,
) -> dict[str, Any]:
    start_dt = datetime.combine(start, datetime.min.time())
    end_dt = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = analytics.stat_readings(analytics.glucose_between(conn, start_dt, end_dt))
    low_eps = _collect_low_episodes(rows)
    high_eps = _high_episodes(rows, threshold=max(180, target_high))
    checkins = _self_reported_checkins(conn, start_dt, end_dt)
    return {
        "low_episodes": low_eps[:12],
        "high_episodes": high_eps[:12],
        "very_low_episode_count": sum(1 for e in low_eps if e.get("very_low")),
        "high_peaks": _high_peaks(rows, threshold=max(180, target_high))[:8],
        "excursion_aggregates": _aggregate_excursions(low_eps, high_eps),
        "overnight_windows": _overnight_samples(rows, target_high),
        "post_meal_spikes": _meal_linked_examples(conn, start, end, target_high),
        "exercise_glucose_examples": _workout_linked_examples(conn, start, end),
        "self_reported_checkins": checkins,
        "glucose_corrections": list_corrections(conn, start_dt, end_dt)[:40],
        "stress_data_note": (
            "self_reported_checkins capture emotional/work stress. "
            "Whoop stress is HR-based — weak for emotional load; prefer check-ins."
        ),
        "instruction": (
            "Explain each glucose move only with logged drivers: food, mood/sleep, bolus, "
            "activity, glucose before the event, basal, and technical notes. "
            "glucose_corrections are fast treatments (Dextro Energy etc.), not meals. "
            "Several drivers often act together — name each one the pack supports. "
            "If a driver is missing, do not invent it; lower confidence or skip the finding. "
            "Use excursion_aggregates for multi-day patterns. "
            "Do not invent episodes not listed here."
        ),
    }


def build_context_pack(
    conn: sqlite3.Connection,
    *,
    days: int = DEFAULT_COACH_DAYS,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compact analytics + coverage + concrete episode examples for the coach LLM."""
    if days not in ALLOWED_COACH_DAYS:
        days = DEFAULT_COACH_DAYS
    settings = settings or db.get_settings(conn)
    today = date.today()
    latest_glucose = analytics.latest_glucose_date(conn)
    latest_lifestyle = analytics.latest_lifestyle_date(conn)
    candidates = [d for d in (latest_glucose, latest_lifestyle) if d is not None]
    end = min(today, max(candidates)) if candidates else today
    start = end - timedelta(days=days - 1)

    trends = analytics.trends_summary(
        conn,
        days=days,
        end=end,
        target_low=settings["target_low"],
        target_high=settings["target_high"],
        cv_unstable_pct=float(settings["cv_unstable_pct"]),
    )
    lifestyle = analytics.lifestyle_summary(
        conn,
        days=days,
        end=end,
        target_high=settings["target_high"],
    )

    food = lifestyle.get("food") or {}
    sleep = (lifestyle.get("sleep") or {}).get("overall") or {}
    activity = lifestyle.get("activity") or {}

    coverage = {
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "days_requested": days,
        "today": today.isoformat(),
        "stale": end < today,
        "days_behind_today": (today - end).days if end < today else 0,
        "latest_glucose_date": latest_glucose.isoformat() if latest_glucose else None,
        "latest_lifestyle_date": latest_lifestyle.isoformat() if latest_lifestyle else None,
        "glucose": {
            "readings_n": trends.get("readings_n") or 0,
            "has_enough_for_cv": bool((trends.get("variability") or {}).get("period")),
            "days_with_cv": (trends.get("variability") or {}).get("days_with_cv") or 0,
            "sparse": (trends.get("readings_n") or 0) < 32,
        },
        "food": {
            "available": bool(lifestyle.get("has_food")),
            "logged_days": food.get("logged_days") or 0,
            "coverage_pct": round(100 * (food.get("logged_days") or 0) / days, 1),
        },
        "sleep": {
            "available": bool(lifestyle.get("has_sleep")),
            "nights": sleep.get("nights") or 0,
            "coverage_pct": round(100 * (sleep.get("nights") or 0) / days, 1),
        },
        "activity": {
            "available": bool(lifestyle.get("has_activity")),
            "training_days": activity.get("training_days") or 0,
            "walk_days": activity.get("walk_days") or 0,
            "steps_are_estimated": bool(activity.get("steps_estimated")),
        },
    }

    return {
        "profile": {
            "diabetes_type": settings.get("diabetes_type"),
            "target_low": settings["target_low"],
            "target_high": settings["target_high"],
            "timezone": settings.get("timezone"),
            "rapid_insulin_name": settings.get("rapid_insulin_name") or None,
            "long_insulin_name": settings.get("long_insulin_name") or None,
            "insulin_delivery": settings.get("insulin_delivery") or None,
            "carb_ratio": settings.get("carb_ratio"),
            "correction_factor": settings.get("correction_factor"),
            "cv_unstable_pct": settings.get("cv_unstable_pct"),
        },
        "coach_brief": (settings.get("coach_brief") or "").strip(),
        "coverage": coverage,
        "trends": _slim_trends(trends),
        "lifestyle": _slim_lifestyle(lifestyle),
        "examples": _build_examples(conn, start, end, settings["target_high"]),
    }


def glucose_reading_count(pack: dict[str, Any]) -> int:
    return int(((pack.get("coverage") or {}).get("glucose") or {}).get("readings_n") or 0)


# Match rapid boluses near typical meal times. Day-to-day timing often drifts by 1–2.5h.
_MEAL_INSULIN_MATCH_MIN = 150
_BOLUS_CLUSTER_GAP_MIN = 30


def _schedule_for_day(settings: dict[str, Any], day: date) -> dict[str, Any]:
    schedule = settings.get("meal_schedule") or db.DEFAULT_SETTINGS["meal_schedule"]
    kind = "weekend" if day.weekday() >= 5 else "weekday"
    block = schedule.get(kind) or schedule.get("weekday") or {}
    return {"kind": kind, **block}


def _cluster_rapid_boluses(doses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge rapid shots within a short gap into one bolus event (largest shot marks the time)."""
    rapid = sorted(
        (
            {
                "t": datetime.fromisoformat(str(d["t"])),
                "units": float(d["units"] or 0),
            }
            for d in doses
            if (d.get("kind") or "rapid") == "rapid" and d.get("units") is not None
        ),
        key=lambda d: d["t"],
    )
    if not rapid:
        return []

    clusters: list[dict[str, Any]] = []
    cur = {
        "units": rapid[0]["units"],
        "shots": 1,
        "_peak": rapid[0]["units"],
        "_peak_t": rapid[0]["t"],
        "_last_t": rapid[0]["t"],
    }
    for dose in rapid[1:]:
        gap = (dose["t"] - cur["_last_t"]).total_seconds() / 60
        if gap <= _BOLUS_CLUSTER_GAP_MIN:
            cur["units"] = round(cur["units"] + dose["units"], 1)
            cur["shots"] += 1
            cur["_last_t"] = dose["t"]
            if dose["units"] >= cur["_peak"]:
                cur["_peak"] = dose["units"]
                cur["_peak_t"] = dose["t"]
        else:
            clusters.append(
                {
                    "t": cur["_peak_t"],
                    "units": round(cur["units"], 1),
                    "shots": cur["shots"],
                }
            )
            cur = {
                "units": dose["units"],
                "shots": 1,
                "_peak": dose["units"],
                "_peak_t": dose["t"],
                "_last_t": dose["t"],
            }
    clusters.append(
        {
            "t": cur["_peak_t"],
            "units": round(cur["units"], 1),
            "shots": cur["shots"],
        }
    )
    return clusters


def _align_schedule_with_insulin(
    day: date,
    schedule_meals: list[dict[str, Any]],
    insulin_rows: list[Any],
) -> tuple[list[dict[str, Any]], int]:
    """
    Shift typical meal times toward nearby rapid boluses for this day.
    Larger boluses win when multiple candidates sit near the same slot.
    """
    normalized = []
    for r in insulin_rows:
        if hasattr(r, "keys"):
            keys = r.keys()
            ts = r["ts"] if "ts" in keys else r["t"]
            normalized.append({"t": ts, "units": r["units"], "kind": r["kind"]})
        else:
            normalized.append(r)
    anchors: list[dict[str, Any]] = []
    for m in schedule_meals:
        hh, mm = map(int, str(m.get("time") or "12:00").split(":"))
        anchors.append(
            {
                "label": m.get("label") or "Meal",
                "scheduled_t": datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm),
            }
        )
    if not anchors:
        return [], 0

    boluses = _cluster_rapid_boluses(normalized)
    matched: dict[int, dict[str, Any]] = {}
    if boluses:
        candidates: list[tuple[float, int, int]] = []
        for mi, anchor in enumerate(anchors):
            for bi, bolus in enumerate(boluses):
                delta = abs((bolus["t"] - anchor["scheduled_t"]).total_seconds()) / 60
                if delta > _MEAL_INSULIN_MATCH_MIN:
                    continue
                # Prefer bigger boluses that are closer to the typical slot
                score = float(bolus["units"]) * 10 - delta / 6
                candidates.append((score, mi, bi))
        candidates.sort(reverse=True)

        used_meals: set[int] = set()
        used_boluses: set[int] = set()
        for _score, mi, bi in candidates:
            if mi in used_meals or bi in used_boluses:
                continue
            used_meals.add(mi)
            used_boluses.add(bi)
            bolus = boluses[bi]
            matched[mi] = {
                "bolus_t": bolus["t"],
                "units": bolus["units"],
                "shots": bolus["shots"],
                "delta_min": round((bolus["t"] - anchors[mi]["scheduled_t"]).total_seconds() / 60),
            }

    meals: list[dict[str, Any]] = []
    aligned_n = 0
    prev_t: datetime | None = None
    for mi, anchor in enumerate(anchors):
        hit = matched.get(mi)
        scheduled_iso = anchor["scheduled_t"].isoformat(timespec="minutes")
        if hit:
            meal_t = hit["bolus_t"]
            # Keep chronological order if a late breakfast match would land after lunch
            if prev_t is not None and meal_t <= prev_t:
                meal_t = prev_t + timedelta(minutes=20)
            aligned_n += 1
            meals.append(
                {
                    "t": meal_t.isoformat(timespec="minutes"),
                    "label": anchor["label"],
                    "carbs": None,
                    "protein": None,
                    "fat": None,
                    "kcal": None,
                    "source": "estimated",
                    "scheduled_t": scheduled_iso,
                    "insulin_units": hit["units"],
                    "insulin_shots": hit["shots"],
                    "shift_min": hit["delta_min"],
                }
            )
            prev_t = meal_t
        else:
            meal_t = anchor["scheduled_t"]
            if prev_t is not None and meal_t <= prev_t:
                meal_t = prev_t + timedelta(minutes=45)
            meals.append(
                {
                    "t": meal_t.isoformat(timespec="minutes"),
                    "label": anchor["label"],
                    "carbs": None,
                    "protein": None,
                    "fat": None,
                    "kcal": None,
                    "source": "scheduled",
                    "scheduled_t": scheduled_iso,
                    "insulin_units": None,
                    "insulin_shots": None,
                    "shift_min": None,
                }
            )
            prev_t = meal_t
    return meals, aligned_n


def _annotate_logged_meals_insulin(
    conn: sqlite3.Connection,
    day: date,
    meals: list[dict[str, Any]],
    settings: dict[str, Any],
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[str, Any]:
    """Attach meal bolus + later corrections and compare to observed average I:C.

    Meal bolus = nearest rapid cluster within the match window of the meal.
    Corrections = later rapid clusters after that meal until the next meal (or +4h),
    excluding boluses claimed as another meal's dose. Heavy total insulin vs carbs
    (vs recent average) suggests underlogged food and/or reduced sensitivity.
    """
    if window_start is None or window_end is None:
        window_start, window_end = day_analysis_window(day)
    start, end = window_start, window_end
    pad = timedelta(minutes=_MEAL_INSULIN_MATCH_MIN)
    dose_rows = analytics.insulin_between(conn, start - pad, end + pad)
    boluses = _cluster_rapid_boluses(
        [{"t": r["ts"], "units": r["units"], "kind": r["kind"]} for r in dose_rows]
    )
    fat_threshold = float(
        settings.get("fat_carb_threshold_g") if settings.get("fat_carb_threshold_g") is not None else 15
    )
    # Baseline observed ratio over ~14 days ending on this day.
    baseline = analytics.insulin_carb_ratio(
        conn,
        day - timedelta(days=13),
        day,
        settings,
    )
    avg_gpu = baseline.get("grams_per_unit")

    meal_times = [datetime.fromisoformat(m["t"]) for m in meals]
    assigned_bolus_idx: dict[int, int] = {}
    # Greedy closest meal↔bolus pairs (same idea as I:C analytics).
    candidates: list[tuple[float, int, int]] = []
    for mi, mt in enumerate(meal_times):
        for bi, bolus in enumerate(boluses):
            delta = abs((bolus["t"] - mt).total_seconds()) / 60
            if delta > _MEAL_INSULIN_MATCH_MIN:
                continue
            score = -delta + float(bolus["units"]) * 0.05
            candidates.append((score, mi, bi))
    candidates.sort(reverse=True)
    used_meals: set[int] = set()
    used_boluses: set[int] = set()
    for _score, mi, bi in candidates:
        if mi in used_meals or bi in used_boluses:
            continue
        if boluses[bi]["units"] <= 0:
            continue
        used_meals.add(mi)
        used_boluses.add(bi)
        assigned_bolus_idx[mi] = bi

    reviews: list[dict[str, Any]] = []
    for mi, meal in enumerate(meals):
        mt = meal_times[mi]
        next_mt = meal_times[mi + 1] if mi + 1 < len(meal_times) else mt + timedelta(hours=4)
        correction_cutoff = min(next_mt, mt + timedelta(hours=4))

        carbs = float(meal["carbs"]) if meal.get("carbs") is not None else None
        fat = float(meal["fat"]) if meal.get("fat") is not None else 0.0
        fat_extra = max(0.0, fat - fat_threshold) if carbs is not None else 0.0
        effective = (carbs + fat_extra) if carbs is not None else None

        meal_u = 0.0
        meal_bolus_t = None
        meal_bi = assigned_bolus_idx.get(mi)
        if meal_bi is not None:
            b = boluses[meal_bi]
            meal_u = float(b["units"])
            meal_bolus_t = b["t"].isoformat(timespec="minutes")

        corr_u = 0.0
        corr_times: list[str] = []
        for bi, bolus in enumerate(boluses):
            if meal_bi is not None and bi == meal_bi:
                continue
            if bi in used_boluses:
                continue
            # Later rapid insulin after the meal, before the next meal (or +4h).
            if bolus["t"] <= mt + timedelta(minutes=30):
                continue
            if bolus["t"] >= correction_cutoff:
                continue
            corr_u += float(bolus["units"])
            corr_times.append(bolus["t"].isoformat(timespec="minutes"))

        total_u = meal_u + corr_u
        gpu_meal = round(effective / meal_u, 1) if effective is not None and meal_u > 0 else None
        gpu_total = round(effective / total_u, 1) if effective is not None and total_u > 0 else None

        note = None
        if effective is not None and total_u > 0 and avg_gpu:
            # Much less g/u than average ⇒ more insulin than usual for those carbs.
            if gpu_total is not None and gpu_total <= avg_gpu * 0.6 and corr_u > 0:
                note = (
                    "Total insulin (meal + later corrections) is heavy vs recent average I:C — "
                    "possible underlogged food/drink and/or reduced insulin sensitivity "
                    "(stress, prior highs, low activity, illness, timing)."
                )
            elif gpu_total is not None and gpu_total <= avg_gpu * 0.6:
                note = (
                    "Meal insulin looks heavy vs recent average I:C for the logged carbs — "
                    "possible underlogged food or lower sensitivity that day."
                )
            elif corr_u > 0 and gpu_meal is not None and avg_gpu and gpu_meal >= avg_gpu * 0.85:
                note = (
                    "Meal bolus was near your usual I:C, but later corrections added more insulin — "
                    "delayed rise, undercounted carbs, or a correction for a prior high."
                )

        review = {
            "label": meal.get("label"),
            "meal_t": meal["t"],
            "carbs_g": round(carbs, 1) if carbs is not None else None,
            "fat_g": round(fat, 1) if meal.get("fat") is not None else None,
            "effective_carbs_g": round(effective, 1) if effective is not None else None,
            "fat_carb_threshold_g": fat_threshold,
            "meal_insulin_u": round(meal_u, 1) if meal_u else None,
            "meal_bolus_t": meal_bolus_t,
            "correction_insulin_u": round(corr_u, 1) if corr_u else None,
            "correction_times": corr_times,
            "total_insulin_u": round(total_u, 1) if total_u else None,
            "g_per_u_meal_bolus": gpu_meal,
            "g_per_u_including_corrections": gpu_total,
            "recent_avg_g_per_u": avg_gpu,
            "interpretation": note,
        }
        meal["insulin_units"] = review["meal_insulin_u"]
        meal["insulin_carb"] = review
        reviews.append(review)

    return {
        "recent_avg_g_per_u": avg_gpu,
        "recent_avg_reliable": bool(baseline.get("reliable")),
        "fat_carb_threshold_g": fat_threshold,
        "meals": reviews,
    }


def _resolve_day_meals(
    conn: sqlite3.Connection,
    day: date,
    settings: dict[str, Any],
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[str, Any]:
    if window_start is None or window_end is None:
        window_start, window_end = day_analysis_window(day)
    start, end = window_start, window_end
    logged = conn.execute(
        "SELECT id, start, label, carbs, protein, fat, kcal FROM eating_occasions "
        "WHERE start >= ? AND start < ? ORDER BY start",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")),
    ).fetchall()
    schedule = _schedule_for_day(settings, day)
    window_note = (
        f"Analysis window {start.strftime('%H:%M')} → next day {end.strftime('%H:%M')} "
        "(overnight after this day's meals included)."
    )
    if logged:
        meals = [
            {
                "id": r["id"],
                "t": r["start"][:16],
                "label": r["label"] or "Meal",
                "carbs": r["carbs"],
                "protein": r["protein"],
                "fat": r["fat"],
                "kcal": r["kcal"],
                "source": "logged",
            }
            for r in logged
        ]
        # Attach food names so the coach can reason about absorption speed (beer vs fries vs pasta).
        for meal in meals:
            if not meal.get("id"):
                continue
            items = conn.execute(
                "SELECT name, amount FROM food_items WHERE occasion_id = ? ORDER BY ts LIMIT 12",
                (meal["id"],),
            ).fetchall()
            meal["foods"] = [
                {"name": it["name"], "amount": it["amount"]} for it in items if it["name"]
            ]
            meal.pop("id", None)
        # Glucose tablets are treatments, not meals.
        meals = [
            meal
            for meal in meals
            if not meal.get("foods") or not all(is_correction_food(f.get("name")) for f in meal["foods"])
        ]
        ic_review = _annotate_logged_meals_insulin(
            conn, day, meals, settings, window_start=start, window_end=end
        )
        return {
            "source": "logged",
            "schedule_kind": schedule.get("kind"),
            "meals": meals,
            "insulin_carb_review": ic_review,
            "window_start": start.isoformat(timespec="minutes"),
            "window_end": end.isoformat(timespec="minutes"),
            "note": (
                f"{window_note} Using {(settings.get('food_source_label') or 'logged').strip()} eating occasions. "
                "See insulin_carb_review for meal bolus vs later corrections vs recent average I:C."
            ),
        }

    schedule_meals = list(schedule.get("meals") or [])
    insulin_rows = analytics.insulin_between(conn, start, end)
    meals, aligned_n = _align_schedule_with_insulin(day, schedule_meals, insulin_rows)

    if aligned_n:
        return {
            "source": "estimated",
            "schedule_kind": schedule.get("kind"),
            "meals": meals,
            "aligned_with_insulin": aligned_n,
            "window_start": start.isoformat(timespec="minutes"),
            "window_end": end.isoformat(timespec="minutes"),
            "note": (
                f"{window_note} No food log — estimated meal times from your {schedule.get('kind')} "
                f"schedule, shifted using {aligned_n} of {len(meals)} rapid insulin "
                f"bolus(es) in this window (timing varies day to day)."
            ),
        }

    return {
        "source": "scheduled",
        "schedule_kind": schedule.get("kind"),
        "meals": meals,
        "aligned_with_insulin": 0,
        "window_start": start.isoformat(timespec="minutes"),
        "window_end": end.isoformat(timespec="minutes"),
        "note": (
            f"{window_note} No food log — using typical {schedule.get('kind')} "
            f"main-meal schedule from Settings ({len(meals)} meals). "
            "No nearby rapid boluses to refine timing."
        ),
    }


# Clinical rules of thumb (CUH / systematic reviews): protein ≥40 g and fat ≥30 g
# with carbs often delay and prolong the glucose rise (often 3–5+ hours).
_HIGH_PROTEIN_G = 40.0
_HIGH_FAT_G = 30.0
_LATE_MEAL_HOURS_BEFORE_SLEEP = 4.5


def _next_sleep_onset(conn: sqlite3.Connection, after: datetime) -> datetime | None:
    row = conn.execute(
        "SELECT onset FROM sleep WHERE is_nap = 0 AND onset > ? ORDER BY onset LIMIT 1",
        (after.isoformat(timespec="seconds"),),
    ).fetchone()
    return datetime.fromisoformat(row["onset"]) if row else None


def _meal_pattern_flags(
    conn: sqlite3.Connection,
    meals: list[dict[str, Any]],
    meal_windows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Late dinner / high protein-fat / overnight climb — pattern signals for the coach."""
    by_t = {w["meal_t"]: w for w in meal_windows}
    out: list[dict[str, Any]] = []
    for meal in meals:
        mt = datetime.fromisoformat(meal["t"])
        protein = float(meal["protein"]) if meal.get("protein") is not None else None
        fat = float(meal["fat"]) if meal.get("fat") is not None else None
        carbs = float(meal["carbs"]) if meal.get("carbs") is not None else None
        high_protein = protein is not None and protein >= _HIGH_PROTEIN_G
        high_fat = fat is not None and fat >= _HIGH_FAT_G
        sleep_onset = _next_sleep_onset(conn, mt)
        hours_to_sleep = None
        if sleep_onset is not None:
            hours_to_sleep = round((sleep_onset - mt).total_seconds() / 3600, 1)
        late_vs_sleep = hours_to_sleep is not None and 0 <= hours_to_sleep <= _LATE_MEAL_HOURS_BEFORE_SLEEP
        evening = mt.hour >= 20 or (meal.get("label") or "").lower().find("dinner") >= 0 and mt.hour >= 19

        win = by_t.get(meal["t"]) or {}
        # Meal windows only cover ~3h; for late/high-protein dinners look further
        # (through sleep / next morning) for a delayed overnight climb.
        look_end = (sleep_onset + timedelta(hours=8)) if sleep_onset else (mt + timedelta(hours=10))
        long_rows = analytics.stat_readings(analytics.glucose_between(conn, mt, look_end))
        long_vals = [float(r["mg_dl"]) for r in long_rows]
        peak = win.get("peak_mg_dl")
        peak_t = win.get("peak_t")
        at_2h = win.get("at_2h_mg_dl")
        if long_vals:
            peak_row = max(long_rows, key=lambda r: float(r["mg_dl"]))
            peak = round(float(peak_row["mg_dl"]))
            peak_t = peak_row["ts"][:16]
            if at_2h is None:
                for r in long_rows:
                    ts = datetime.fromisoformat(r["ts"])
                    if abs((ts - mt).total_seconds() - 7200) <= 20 * 60:
                        at_2h = round(float(r["mg_dl"]))
                        break
        delayed_overnight = False
        if peak is not None and peak_t and at_2h is not None:
            peak_dt = datetime.fromisoformat(peak_t)
            # Peak much later than 2h and still climbing a lot → delayed rise pattern.
            if (peak_dt - mt).total_seconds() >= 3 * 3600 and peak - at_2h >= 40:
                delayed_overnight = True
        if sleep_onset and peak_t:
            peak_dt = datetime.fromisoformat(peak_t)
            pre = win.get("pre_mg_dl")
            if pre is None and long_rows:
                pre = round(float(long_rows[0]["mg_dl"]))
            if peak_dt >= sleep_onset and peak is not None and pre is not None:
                if peak - int(pre) >= 80:
                    delayed_overnight = True

        flags = []
        if late_vs_sleep:
            flags.append("close_to_bedtime")
        if evening and (carbs or 0) >= 40:
            flags.append("large_evening_carbs")
        if high_protein:
            flags.append("high_protein")
        if high_fat:
            flags.append("high_fat")
        if delayed_overnight:
            flags.append("delayed_or_overnight_rise")
        if late_vs_sleep and delayed_overnight:
            flags.append("missed_correction_window_asleep")

        if not flags and not (high_protein or high_fat or late_vs_sleep):
            continue

        note_parts = []
        if high_protein and not high_fat:
            if fat is not None:
                note_parts.append(
                    f"Protein {protein:.0f} g is high (≥{_HIGH_PROTEIN_G:.0f} g) — can delay/prolong "
                    f"glucose rise even when fat is modest ({fat:.0f} g)."
                )
            else:
                note_parts.append(
                    f"Protein {protein:.0f} g is high (≥{_HIGH_PROTEIN_G:.0f} g) — can delay/prolong glucose rise."
                )
        elif high_fat and high_protein:
            note_parts.append(
                f"High fat ({fat:.0f} g) and high protein ({protein:.0f} g) together often delay the rise 3–5+ hours."
            )
        elif high_fat:
            note_parts.append(f"Fat {fat:.0f} g is high (≥{_HIGH_FAT_G:.0f} g) — can slow absorption and delay the rise.")
        if late_vs_sleep and hours_to_sleep is not None:
            note_parts.append(
                f"Only ~{hours_to_sleep:g} h from meal to sleep onset — little awake time to correct a late rise."
            )
        if delayed_overnight and peak is not None and peak_t:
            note_parts.append(f"Glucose kept rising after 2 h; peak {peak} mg/dL at {peak_t[11:16]}.")

        out.append(
            {
                "meal_t": meal["t"],
                "label": meal.get("label"),
                "carbs_g": round(carbs, 1) if carbs is not None else None,
                "protein_g": round(protein, 1) if protein is not None else None,
                "fat_g": round(fat, 1) if fat is not None else None,
                "high_protein": high_protein,
                "high_fat": high_fat,
                "hours_to_sleep": hours_to_sleep,
                "sleep_onset": sleep_onset.isoformat(timespec="minutes") if sleep_onset else None,
                "flags": flags,
                "note": " ".join(note_parts) or None,
            }
        )
    return out


def _self_reported_checkins(
    conn: sqlite3.Connection,
    start: datetime,
    end: datetime,
    *,
    day: date | None = None,
) -> list[dict[str, Any]]:
    """Journal events overlapping the window, plus that day's end-of-day overview.

    Older 0–3 check-ins are still included so earlier notes are not lost.
    """
    start_s = start.isoformat(timespec="seconds")
    end_s = end.isoformat(timespec="seconds")
    out: list[dict[str, Any]] = []
    events = conn.execute(
        "SELECT ts, end_ts, stress, feeling, note FROM wellbeing "
        "WHERE source = 'journal_event' AND ts < ? AND COALESCE(end_ts, ts) >= ? "
        "ORDER BY ts",
        (end_s, start_s),
    ).fetchall()
    for r in events:
        out.append(
            {
                "kind": "event",
                "start": r["ts"][:16],
                "end": (r["end_ts"] or r["ts"])[:16],
                "stress": r["stress"],
                "feeling": r["feeling"],
                "note": r["note"],
            }
        )
    day_key = day.isoformat() if day else start.date().isoformat()
    overview = conn.execute(
        "SELECT day, note FROM wellbeing "
        "WHERE source = 'journal_day' AND day = ?",
        (day_key,),
    ).fetchone()
    if overview and overview["note"]:
        out.append(
            {
                "kind": "day_overview",
                "day": overview["day"],
                "note": overview["note"],
            }
        )
    legacy = conn.execute(
        "SELECT ts, mood, stress, note FROM wellbeing "
        "WHERE source = 'checkin' AND ts >= ? AND ts < ? ORDER BY ts",
        (start_s, end_s),
    ).fetchall()
    for r in legacy:
        out.append(
            {
                "kind": "legacy_checkin",
                "t": r["ts"][:16],
                "emotional_stress_0_to_3": r["stress"],
                "mood": r["mood"],
                "note": r["note"],
            }
        )
    return out


MEAL_SUCCESS = {
    "in_range_no_spike",
    "spiked_back_in_range",
    "brought_back_in_range",
    "low_back_in_range",
}
MEAL_PROBLEM = {
    "still_high_at_2h",
    "low_at_2h",
    "low_still_low",
    "high_then_low",
    "low_then_high",
    "below_goal_at_2h",
    "low_still_below_goal",
}
MEAL_ACCEPT_LOW = 80
MEAL_ACCEPT_HIGH = 180
VERY_HIGH_MEAL = VERY_HIGH  # manual very high: above 250


def _assess_meal_window(
    pre: int,
    at_2h: int | None,
    peak_2h: int,
    nadir_2h: int,
    target_low: int = MEAL_ACCEPT_LOW,
    target_high: int = MEAL_ACCEPT_HIGH,
) -> tuple[str, str]:
    """Label the meal by the 2-hour landing.

    Acceptable meal range is 80–180. Green only when that landing and the
    2-hour peak both stayed inside it. Dark red is a 2-hour extreme: under 54
    or above 250.
    """
    if at_2h is None:
        return "no_2h_reading", "grey"

    if pre < LOW:
        if at_2h < LOW:
            label = "low_still_low"
        elif at_2h < target_low:
            label = "low_still_below_goal"
        elif at_2h <= target_high:
            label = "low_back_in_range"
        else:
            label = "low_then_high"
    elif pre > target_high:
        if nadir_2h < LOW or at_2h < LOW:
            label = "high_then_low"
        elif target_low <= at_2h <= target_high:
            label = "brought_back_in_range"
        elif at_2h < target_low:
            label = "below_goal_at_2h"
        else:
            label = "still_high_at_2h"
    elif at_2h > target_high:
        label = "still_high_at_2h"
    elif at_2h < LOW:
        label = "low_at_2h"
    elif at_2h < target_low:
        label = "below_goal_at_2h"
    elif peak_2h > target_high:
        label = "spiked_back_in_range"
    else:
        label = "in_range_no_spike"

    if at_2h < VERY_LOW or at_2h > VERY_HIGH_MEAL:
        tone = "dark_red"
    elif target_low <= at_2h <= target_high:
        tone = "green" if peak_2h <= target_high else "amber"
    elif nadir_2h < LOW or peak_2h > VERY_HIGH_MEAL or pre < LOW:
        tone = "red"
    else:
        tone = "amber"
    return label, tone


def _meal_glucose_windows(
    conn: sqlite3.Connection,
    meals: list[dict[str, Any]],
    target_high: int = MEAL_ACCEPT_HIGH,
    target_low: int = MEAL_ACCEPT_LOW,
) -> list[dict[str, Any]]:
    windows = []
    for meal in meals:
        meal_ts = datetime.fromisoformat(meal["t"])
        lookback = analytics.stat_readings(
            analytics.glucose_between(conn, meal_ts - timedelta(hours=3), meal_ts)
        )
        pre_rows = analytics.stat_readings(
            analytics.glucose_between(conn, meal_ts - timedelta(minutes=20), meal_ts)
        )
        post_rows = analytics.stat_readings(
            analytics.glucose_between(conn, meal_ts, meal_ts + timedelta(hours=3))
        )
        if len(post_rows) < 2:
            continue
        post_vals = [float(r["mg_dl"]) for r in post_rows]
        peak = max(post_vals)
        peak_row = max(post_rows, key=lambda r: float(r["mg_dl"]))
        pre = round(float(pre_rows[-1]["mg_dl"])) if pre_rows else round(post_vals[0])
        at_2h = None
        for r in post_rows:
            ts = datetime.fromisoformat(r["ts"])
            if abs((ts - meal_ts).total_seconds() - 7200) <= 20 * 60:
                at_2h = round(float(r["mg_dl"]))
                break
        rise = round(peak - pre)
        two_h_vals = [pre]
        for r in post_rows:
            ts = datetime.fromisoformat(r["ts"])
            if ts <= meal_ts + timedelta(hours=2):
                two_h_vals.append(round(float(r["mg_dl"])))
        peak_2h = max(two_h_vals)
        nadir_2h = min(two_h_vals)
        assessment, tone = _assess_meal_window(
            pre, at_2h, peak_2h, nadir_2h, target_low, target_high
        )
        lookback_vals = [float(r["mg_dl"]) for r in lookback]
        prior_min = round(min(lookback_vals)) if lookback_vals else None
        prior_max = round(max(lookback_vals)) if lookback_vals else None
        ic = meal.get("insulin_carb") or {}
        windows.append(
            {
                "meal_t": meal["t"],
                "label": meal.get("label"),
                "source": meal.get("source"),
                "scheduled_t": meal.get("scheduled_t"),
                "insulin_units": meal.get("insulin_units"),
                "carbs": meal.get("carbs"),
                "meal_insulin_u": ic.get("meal_insulin_u"),
                "correction_insulin_u": ic.get("correction_insulin_u"),
                "total_insulin_u": ic.get("total_insulin_u"),
                "g_per_u_including_corrections": ic.get("g_per_u_including_corrections"),
                "recent_avg_g_per_u": ic.get("recent_avg_g_per_u"),
                "insulin_carb_note": ic.get("interpretation"),
                "pre_mg_dl": pre,
                "peak_mg_dl": round(peak),
                "peak_t": peak_row["ts"][:16],
                "rise_mg_dl": rise,
                "at_2h_mg_dl": at_2h,
                "above_target": round(peak) > target_high,
                "peak_2h_mg_dl": peak_2h,
                "nadir_2h_mg_dl": nadir_2h,
                "assessment": assessment,
                "tone": tone,
                "hours_before": {
                    "min_mg_dl": prior_min,
                    "max_mg_dl": prior_max,
                    "had_near_low": prior_min is not None and prior_min < 80,
                    "had_high": prior_max is not None and prior_max > target_high,
                },
            }
        )
    return windows


def _soft_low_spells(rows: list[sqlite3.Row], soft_threshold: int = 80, min_minutes: int = 20) -> list[dict[str, Any]]:
    """Dips under 80 that may not count as formal hypos (<70) but still drive corrections/rebounds."""
    spells: list[dict[str, Any]] = []
    start: datetime | None = None
    nadir = None
    last: datetime | None = None
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        value = float(row["mg_dl"])
        if value < soft_threshold:
            if start is None:
                start, nadir = ts, value
            else:
                nadir = min(nadir, value) if nadir is not None else value
            last = ts
        else:
            if start is not None and last is not None and (last - start) >= timedelta(minutes=min_minutes):
                # Skip if already a formal hypo (<70 for 15+ min) — those are in low_episodes
                if nadir is None or nadir >= LOW:
                    spells.append(
                        {
                            "start": start.isoformat(timespec="minutes"),
                            "end": last.isoformat(timespec="minutes"),
                            "nadir_mg_dl": round(nadir) if nadir is not None else None,
                            "note": "near-low (under 80), not a formal hypo under 70",
                        }
                    )
            start, nadir, last = None, None, None
    if start is not None and last is not None and (last - start) >= timedelta(minutes=min_minutes):
        if nadir is None or nadir >= LOW:
            spells.append(
                {
                    "start": start.isoformat(timespec="minutes"),
                    "end": last.isoformat(timespec="minutes"),
                    "nadir_mg_dl": round(nadir) if nadir is not None else None,
                    "note": "near-low (under 80), not a formal hypo under 70",
                }
            )
    return spells[:8]


def _glucose_at(rows: list[sqlite3.Row], when: datetime, window_min: int = 20) -> int | None:
    best = None
    best_delta = None
    for row in rows:
        ts = datetime.fromisoformat(row["ts"])
        delta = abs((ts - when).total_seconds())
        if delta <= window_min * 60 and (best_delta is None or delta < best_delta):
            best_delta = delta
            best = round(float(row["mg_dl"]))
    return best


def _insulin_with_glucose(
    insulin: list[dict[str, Any]],
    rows: list[sqlite3.Row],
) -> list[dict[str, Any]]:
    out = []
    for d in insulin:
        ts = datetime.fromisoformat(d["t"])
        g = _glucose_at(rows, ts)
        out.append(
            {
                "t": d["t"][:16],
                "units": d.get("units"),
                "kind": d.get("kind"),
                "glucose_mg_dl": g,
                "bolus_while_low": bool(
                    d.get("kind") == "rapid" and g is not None and g < 90 and (d.get("units") or 0) >= 2
                ),
            }
        )
    return out


def _event_arcs(
    rows: list[sqlite3.Row],
    insulin_ctx: list[dict[str, Any]],
    target_high: int,
) -> list[dict[str, Any]]:
    """Causal chains the coach must prefer over isolated meal cards."""
    arcs: list[dict[str, Any]] = []
    for dose in insulin_ctx:
        if not dose.get("bolus_while_low"):
            continue
        arcs.append(
            {
                "kind": "bolus_while_low",
                "t": dose["t"],
                "units": dose["units"],
                "glucose_mg_dl": dose["glucose_mg_dl"],
                "summary": (
                    f"Rapid {dose['units']} u at {dose['t'][11:16]} while glucose was "
                    f"{dose['glucose_mg_dl']} mg/dL — hypo risk / likely later correction."
                ),
            }
        )

    # Local trough < 90 followed within 4h by a peak above target (rebound / overcorrection pattern)
    vals = [(datetime.fromisoformat(r["ts"]), float(r["mg_dl"])) for r in rows]
    for i, (ts, v) in enumerate(vals):
        if v >= 90:
            continue
        # local min in ±20 min
        nearby = [vv for tt, vv in vals if abs((tt - ts).total_seconds()) <= 20 * 60]
        if nearby and v > min(nearby) + 0.5:
            continue
        later = [(tt, vv) for tt, vv in vals if 15 * 60 <= (tt - ts).total_seconds() <= 4 * 3600]
        if not later:
            continue
        peak_t, peak_v = max(later, key=lambda x: x[1])
        if peak_v <= max(target_high, 180):
            continue
        arcs.append(
            {
                "kind": "low_then_high",
                "trough_t": ts.isoformat(timespec="minutes"),
                "trough_mg_dl": round(v),
                "peak_t": peak_t.isoformat(timespec="minutes"),
                "peak_mg_dl": round(peak_v),
                "summary": (
                    f"Glucose near {round(v)} mg/dL at {ts.strftime('%H:%M')}, then rose to "
                    f"{round(peak_v)} mg/dL by {peak_t.strftime('%H:%M')} — treat as "
                    f"correction/rebound chain, not as a meal failure if the next meal started high."
                ),
            }
        )

    # Dedupe low_then_high that share the same peak hour
    seen_peaks: set[str] = set()
    deduped = []
    for arc in arcs:
        if arc["kind"] == "low_then_high":
            key = arc["peak_t"][:13]
            if key in seen_peaks:
                continue
            seen_peaks.add(key)
        deduped.append(arc)
    return deduped[:8]


def build_day_context_pack(
    conn: sqlite3.Connection,
    day: date,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Context for coaching one day: 08:00 that day → 08:00 next day."""
    settings = settings or db.get_settings(conn)
    start, end = day_analysis_window(day)
    rows = analytics.stat_readings(analytics.glucose_between(conn, start, end))
    values = [float(r["mg_dl"]) for r in rows]
    day_cv = analytics.variability(
        values,
        unstable_pct=float(settings["cv_unstable_pct"]),
        min_readings=analytics.MIN_DAY_READINGS_FOR_CV,
    )
    meals_info = _resolve_day_meals(conn, day, settings, window_start=start, window_end=end)
    meal_windows = _meal_glucose_windows(
        conn, meals_info["meals"], MEAL_ACCEPT_HIGH, MEAL_ACCEPT_LOW
    )
    meal_patterns = _meal_pattern_flags(conn, meals_info["meals"], meal_windows)
    checkins = _self_reported_checkins(conn, start, end, day=day)
    corrections = list_corrections(conn, start, end)

    # Sleep overlapping this window (typically the night after the day's meals).
    sleep = conn.execute(
        "SELECT onset, wake, asleep_min, performance_pct FROM sleep "
        "WHERE is_nap = 0 AND onset >= ? AND onset < ? ORDER BY onset",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")),
    ).fetchall()
    sleep_rows = []
    for r in sleep:
        sleep_rows.append(
            {
                "onset": r["onset"][:16],
                "wake": (r["wake"] or "")[:16] or None,
                "hours": round(r["asleep_min"] / 60, 1) if r["asleep_min"] is not None else None,
                "performance_pct": r["performance_pct"],
            }
        )

    dose_rows = analytics.insulin_between(conn, start, end)
    insulin = [{"t": d["ts"], "units": d["units"], "kind": d["kind"]} for d in dose_rows]
    insulin_totals = {
        kind: round(sum(float(d["units"] or 0) for d in dose_rows if d["kind"] == kind), 1)
        for kind in ("rapid", "long")
    }
    workout_rows = conn.execute(
        "SELECT start, end, activity, duration_min FROM workouts WHERE start >= ? AND start < ? ORDER BY start",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")),
    ).fetchall()
    workouts = [
        {
            "t": w["start"][:16],
            "end": (w["end"] or "")[:16] or None,
            "activity": w["activity"],
            "duration_min": w["duration_min"],
        }
        for w in workout_rows
    ]
    insulin_ctx = _insulin_with_glucose(insulin, rows)
    soft_lows = _soft_low_spells(rows)
    arcs = _event_arcs(rows, insulin_ctx, settings["target_high"])

    coverage = {
        "day": day.isoformat(),
        "weekday": day.strftime("%A"),
        "is_weekend": day.weekday() >= 5,
        "window_start": start.isoformat(timespec="minutes"),
        "window_end": end.isoformat(timespec="minutes"),
        "window_label": f"{start.strftime('%a %H:%M')} → {end.strftime('%a %H:%M')}",
        "glucose_readings_n": len(rows),
        "sparse": len(rows) < 16,
        "meals_source": meals_info["source"],
        "has_logged_meals": meals_info["source"] == "logged",
        "meals_aligned_with_insulin": int(meals_info.get("aligned_with_insulin") or 0),
        "has_sleep": bool(sleep_rows),
        "has_workouts": bool(workouts),
        "has_insulin": bool(insulin),
        "has_event_arcs": bool(arcs),
        "well_managed_meals": sum(1 for w in meal_windows if w.get("assessment") in MEAL_SUCCESS),
        "problem_meals": sum(1 for w in meal_windows if w.get("assessment") in MEAL_PROBLEM),
        "has_meal_patterns": bool(meal_patterns),
        "has_self_reported_checkins": bool(checkins),
        "has_glucose_corrections": bool(corrections),
        "glucose_corrections_n": len(corrections),
        "drivers_present": {
            "food": meals_info["source"] == "logged",
            "mood": bool(checkins),
            "sleep": bool(sleep_rows),
            "bolus": insulin_totals.get("rapid", 0) > 0,
            "activity": bool(workouts),
            "glucose_before": bool(rows),
            "basal": insulin_totals.get("long", 0) > 0,
            "technical": False,
            "correction_carbs": bool(corrections),
        },
    }

    day_lows = _collect_low_episodes(rows)
    day_highs = _high_episodes(rows, threshold=max(180, settings["target_high"]))
    examples = {
        "low_episodes": day_lows[:8],
        "high_episodes": day_highs[:8],
        "soft_lows": soft_lows,
        "high_peaks": _high_peaks(rows, threshold=max(180, settings["target_high"]))[:8],
        "overnight_windows": _overnight_samples(rows, settings["target_high"]),
        "meal_glucose_windows": meal_windows,
        "meal_patterns": meal_patterns,
        "insulin_with_glucose": insulin_ctx,
        "event_arcs": arcs,
        "insulin_carb_review": meals_info.get("insulin_carb_review"),
        "self_reported_checkins": checkins,
        "glucose_corrections": corrections,
        "stress_data_note": (
            "self_reported_checkins are the user's journal. kind=event is an overwhelming moment "
            "with stress 1-10, a feeling, and a time span; a day can have several. "
            "kind=day_overview is the free-text end-of-day review. "
            "Whoop journal 'stress' is HR-linked and often a weak proxy — do not treat it as proof of emotional load. "
            "Sleep is part of mood context."
        ),
        "instruction": (
            f"This day pack covers {coverage['window_label']} (not midnight–midnight). "
            "Explain every out-of-range move using only drivers that are present in drivers_present "
            "and the logged rows: food, mood (check-ins + sleep), bolus, activity, glucose before "
            "the event, basal, technical (absent unless a note exists — never invent a faulty pen), "
            "and glucose_corrections (Dextro / glucose tablets — fast treatment, not a meal). "
            "Several drivers often combine; name each one the data supports. "
            "Glucose before is not linear: starting high means more insulin to return to range; "
            "starting low can make the next rise a treatment rebound. "
            "If a driver is missing, do not assume it. Low confidence if you bridge a gap; "
            "omit the finding if you cannot tie it to at least one logged driver. "
            "Name level AND duration_min, then severity. "
            "Use logged food names; absorption speed matters (tablets/beer fast vs high-fat delayed). "
            "Meal assessment is the 2-hour landing. Do not invent a fix when assessment is "
            "in_range_no_spike, brought_back_in_range, or low_back_in_range. "
            "Section is only food, glucose, insulin, sleep, or activity. Severity is the danger. Never use section=safety. "
            "Cite exact times and mg/dL from these examples only."
        ),
    }

    return {
        "mode": "day",
        "day": day.isoformat(),
        "profile": {
            "diabetes_type": settings.get("diabetes_type"),
            "target_low": settings["target_low"],
            "target_high": settings["target_high"],
            "timezone": settings.get("timezone"),
            "rapid_insulin_name": settings.get("rapid_insulin_name") or None,
            "long_insulin_name": settings.get("long_insulin_name") or None,
            "insulin_delivery": settings.get("insulin_delivery") or None,
            "carb_ratio": settings.get("carb_ratio"),
            "correction_factor": settings.get("correction_factor"),
            "cv_unstable_pct": settings.get("cv_unstable_pct"),
        },
        "coach_brief": (settings.get("coach_brief") or "").strip(),
        "coverage": coverage,
        "day_summary": {
            "average": round(sum(values) / len(values)) if values else None,
            "min": round(min(values)) if values else None,
            "max": round(max(values)) if values else None,
            "bands": analytics.band_shares(values, settings["target_low"], settings["target_high"]),
            "variability": day_cv,
            "low_episode_count": len(day_lows),
            "hours_above_target": analytics.hours_above(rows, settings["target_high"]),
            "insulin_totals": insulin_totals,
            "insulin": insulin_ctx,
            "workouts": workouts[:8],
            "window_start": start.isoformat(timespec="minutes"),
            "window_end": end.isoformat(timespec="minutes"),
        },
        "meals": meals_info,
        "glucose_corrections": corrections,
        "sleep": sleep_rows,
        "examples": examples,
    }


def list_glucose_days(conn: sqlite3.Connection, *, limit: int = 60) -> list[str]:
    rows = conn.execute(
        """
        SELECT day FROM (
            SELECT substr(ts, 1, 10) AS day FROM glucose GROUP BY 1
        ) ORDER BY day DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [r["day"] for r in rows]
