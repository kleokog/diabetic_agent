"""Unofficial LibreLinkUp API client + glucose sync.

Abbott does not publish this API. Headers/version can break when they change the app.
Requires a LibreLinkUp connection (share from LibreLink to a LibreLinkUp account).
Graph history is typically ~12 hours per sync — sync regularly for continuous coverage.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

# Pin like community clients; bump if Abbott returns 403 after an app update.
LLU_PRODUCT = "llu.android"
LLU_VERSION = "4.16.0"
DEFAULT_BASE = "https://api.libreview.io"


class LibreLinkUpError(Exception):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class LibreLinkUpSession:
    token: str
    user_id: str
    account_id: str
    base_url: str


def _request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    account_id: str | None = None,
    body: dict[str, Any] | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "product": LLU_PRODUCT,
        "version": LLU_VERSION,
        "User-Agent": "Mozilla/5.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if account_id:
        headers["Account-Id"] = account_id

    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise LibreLinkUpError(
            f"LibreLinkUp HTTP {exc.code}: {detail or exc.reason}",
            status=exc.code,
        ) from exc
    except urllib.error.URLError as exc:
        raise LibreLinkUpError(f"Could not reach LibreLinkUp: {exc.reason}") from exc


def login(email: str, password: str, *, base_url: str = DEFAULT_BASE) -> LibreLinkUpSession:
    email = (email or "").strip()
    password = password or ""
    if not email or not password:
        raise LibreLinkUpError("LibreLinkUp email and password are required.")

    payload = _request(
        "POST",
        f"{base_url.rstrip('/')}/llu/auth/login",
        body={"email": email, "password": password},
    )
    data = payload.get("data") or {}

    # Regional redirect: retry against api-{region}.libreview.io
    if data.get("redirect") and data.get("region"):
        region = str(data["region"]).strip().lower()
        redirected = f"https://api-{region}.libreview.io"
        return login(email, password, base_url=redirected)

    ticket = data.get("authTicket") or {}
    token = ticket.get("token")
    user = data.get("user") or {}
    user_id = user.get("id")
    if not token or not user_id:
        status = payload.get("status")
        msg = payload.get("error") or payload.get("message") or "Login failed"
        raise LibreLinkUpError(f"LibreLinkUp login failed ({status}): {msg}")

    account_id = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()
    return LibreLinkUpSession(
        token=str(token),
        user_id=str(user_id),
        account_id=account_id,
        base_url=base_url.rstrip("/"),
    )


def list_connections(session: LibreLinkUpSession) -> list[dict[str, Any]]:
    payload = _request(
        "GET",
        f"{session.base_url}/llu/connections",
        token=session.token,
        account_id=session.account_id,
    )
    # Token may rotate on every response
    ticket = (payload.get("ticket") or payload.get("data") or {}).get("authTicket") if False else None
    _ = ticket  # reserved if we persist sessions later
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("connection"), list):
        return data["connection"]
    return []


def fetch_graph(session: LibreLinkUpSession, patient_id: str) -> dict[str, Any]:
    payload = _request(
        "GET",
        f"{session.base_url}/llu/connections/{patient_id}/graph",
        token=session.token,
        account_id=session.account_id,
    )
    return payload.get("data") or {}


def _parse_factory_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _to_local_naive(dt: datetime, tz_name: str) -> datetime:
    try:
        zone = ZoneInfo(tz_name)
    except Exception:
        zone = ZoneInfo("UTC")
    return dt.astimezone(zone).replace(tzinfo=None)


def _mg_dl(entry: dict[str, Any]) -> float | None:
    for key in ("ValueInMgPerDl", "valueInMgPerDl"):
        if entry.get(key) is not None:
            try:
                return float(entry[key])
            except (TypeError, ValueError):
                pass
    for key in ("Value", "value"):
        if entry.get(key) is not None:
            try:
                return float(entry[key])
            except (TypeError, ValueError):
                pass
    return None


def readings_from_graph(graph_payload: dict[str, Any], *, timezone_name: str) -> list[dict[str, Any]]:
    """Return sensor-style readings as local naive datetimes + mg/dL."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(entry: dict[str, Any], kind: str) -> None:
        raw_ts = entry.get("FactoryTimestamp") or entry.get("factoryTimestamp")
        dt = _parse_factory_ts(raw_ts if isinstance(raw_ts, str) else None)
        mg = _mg_dl(entry)
        if dt is None or mg is None:
            return
        if not (20 <= mg <= 600):
            return
        local = _to_local_naive(dt, timezone_name)
        # Minute resolution matches CSV importer / UNIQUE(ts, kind)
        local = local.replace(second=0, microsecond=0)
        key = local.isoformat(timespec="seconds")
        if key in seen:
            return
        seen.add(key)
        out.append({"ts": local, "mg_dl": round(mg), "kind": kind})

    for entry in graph_payload.get("graphData") or []:
        if isinstance(entry, dict):
            add(entry, "sensor")

    # Current reading is often omitted from graphData — append it.
    current = graph_payload.get("connection") or {}
    if isinstance(current, dict):
        for key in ("glucoseMeasurement", "glucoseItem"):
            meas = current.get(key)
            if isinstance(meas, dict):
                add(meas, "sensor")

    out.sort(key=lambda r: r["ts"])
    return out


def sync_glucose(
    conn: sqlite3.Connection,
    *,
    email: str,
    password: str,
    timezone_name: str,
    patient_id: str | None = None,
) -> dict[str, Any]:
    """Login, fetch ~12h graph, insert new sensor points. Returns sync summary."""
    session = login(email, password)
    connections = list_connections(session)
    if not connections:
        raise LibreLinkUpError(
            "No LibreLinkUp connections. In LibreLink, invite/share with a LibreLinkUp "
            "account, accept in LibreLinkUp, then try again."
        )

    chosen = None
    if patient_id:
        for c in connections:
            if str(c.get("patientId") or c.get("patient_id") or "") == patient_id:
                chosen = c
                break
        if chosen is None:
            raise LibreLinkUpError(f"Patient id {patient_id} not found in LibreLinkUp connections.")
    else:
        chosen = connections[0]

    pid = str(chosen.get("patientId") or chosen.get("patient_id") or "")
    if not pid:
        raise LibreLinkUpError("Connection is missing patientId.")

    graph = fetch_graph(session, pid)
    # Some responses nest connection under data already handled; ensure measurement block
    if "connection" not in graph and chosen:
        graph = {**graph, "connection": chosen}

    readings = readings_from_graph(graph, timezone_name=timezone_name)
    if not readings:
        raise LibreLinkUpError("LibreLinkUp returned no glucose points in the graph window.")

    created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with conn:
        cur = conn.execute(
            "INSERT INTO import_batches (source, file_name, format, imported_at, counts) "
            "VALUES (?, ?, ?, ?, ?)",
            ("librelinkup", "LibreLinkUp sync", "librelinkup_graph", created_at, "{}"),
        )
        batch_id = int(cur.lastrowid)
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO glucose (ts, mg_dl, kind, source, import_batch_id) "
            "VALUES (?, ?, ?, 'librelinkup', ?)",
            [
                (r["ts"].isoformat(timespec="seconds"), r["mg_dl"], r["kind"], batch_id)
                for r in readings
            ],
        )
        inserted = conn.total_changes - before
        counts = {
            "sensor": inserted,
            "fetched": len(readings),
            "patient_id": pid,
            "first": readings[0]["ts"].isoformat(timespec="minutes"),
            "last": readings[-1]["ts"].isoformat(timespec="minutes"),
        }
        conn.execute(
            "UPDATE import_batches SET counts = ? WHERE id = ?",
            (json.dumps(counts), batch_id),
        )

    return {
        "batch_id": batch_id,
        "patient_id": pid,
        "patient_name": (
            f"{chosen.get('firstName') or ''} {chosen.get('lastName') or ''}".strip() or None
        ),
        "fetched": len(readings),
        "inserted": inserted,
        "skipped_existing": max(0, len(readings) - inserted),
        "first": counts["first"],
        "last": counts["last"],
        "note": (
            "LibreLinkUp graph covers roughly the last 12 hours. "
            "Sync a few times a day for continuous history, or keep using CSV for long backfills."
        ),
    }
