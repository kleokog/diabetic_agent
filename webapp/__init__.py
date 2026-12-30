"""Diabetes coach web app."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, jsonify, redirect, request, session, url_for

from . import db, profiles

PUBLIC_ENDPOINTS = {"pages.login", "static"}
SHARE_WRITE_ENDPOINTS = {
    "pages.login",
    "pages.logout",
    "api.set_profile",
    "api.coach_day_refresh",
    "api.coach_refresh",
}


def create_app() -> Flask:
    on_railway = bool(os.environ.get("RAILWAY_ENVIRONMENT"))
    # Locally, .env wins over stale shell exports. On Railway, dashboard Variables win.
    load_dotenv(db.PROJECT_ROOT / ".env", override=not on_railway)

    share_mode = profiles.share_mode()
    app_password = os.environ.get("SHARE_PASSWORD") if share_mode else os.environ.get("APP_PASSWORD")
    if on_railway and not app_password:
        raise RuntimeError("APP_PASSWORD is required on Railway — set it in Variables.")
    if share_mode and not app_password:
        raise RuntimeError("SHARE_PASSWORD is required for the shared study dashboard.")

    # Behind HTTPS on Railway, secure cookies unless explicitly disabled.
    if on_railway and os.environ.get("SECURE_COOKIES") is None:
        os.environ["SECURE_COOKIES"] = "1"

    app = Flask(__name__)
    # Without SECRET_KEY, a random key is used and logins reset whenever the app restarts.
    app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    app.config.update(
        APP_PASSWORD=app_password,
        PERMANENT_SESSION_LIFETIME=timedelta(days=90),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SECURE_COOKIES") == "1",
        MAX_CONTENT_LENGTH=200 * 1024 * 1024,
    )

    if not share_mode:
        conn = db.connect()
        db.migrate(conn)
        conn.close()
    for profile_id in profiles.available_ids():
        if profile_id == profiles.PERSONAL_ID:
            continue
        study = db.connect(profiles.db_for(profile_id))
        db.migrate(study)
        study.close()

    @app.before_request
    def open_db() -> None:
        g.profile_id = profiles.selected_id(request)
        g.db = db.connect(profiles.db_for(g.profile_id))

    @app.teardown_request
    def close_db(_exc: BaseException | None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def require_login():
        # Login is only enforced when APP_PASSWORD is set; always set it on a public server.
        if not app.config["APP_PASSWORD"] or request.endpoint in PUBLIC_ENDPOINTS:
            return None
        if session.get("authenticated"):
            return None
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not logged in"}), 401
        return redirect(url_for("pages.login"))

    @app.before_request
    def share_read_only():
        if not share_mode or request.method in {"GET", "HEAD", "OPTIONS"}:
            return None
        if request.endpoint in SHARE_WRITE_ENDPOINTS:
            return None
        if request.path.startswith("/api/"):
            return jsonify({"error": "The shared dashboard is read-only"}), 403
        return redirect(url_for("pages.index"))

    @app.context_processor
    def asset_helpers():
        # The version query string changes whenever the file changes, so browsers
        # (and the iPhone home-screen app) can't keep serving an outdated copy.
        def asset_url(filename: str) -> str:
            path = Path(app.static_folder) / filename
            return url_for("static", filename=filename, v=int(path.stat().st_mtime))

        return {
            "asset_url": asset_url,
            "auth_enabled": bool(app.config["APP_PASSWORD"]),
            "share_mode": share_mode,
        }

    from .api import api
    from .imports import imports
    from .pages import pages

    app.register_blueprint(pages)
    app.register_blueprint(api, url_prefix="/api")
    app.register_blueprint(imports, url_prefix="/api/imports")
    return app
