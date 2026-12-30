"""Share the Manchester study dashboard without the personal profile.

Usage:
  python run_share.py

The password is stored in data/share_password.txt, which is gitignored.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PASSWORD_FILE = ROOT / "data" / "share_password.txt"


def share_password() -> str:
    if PASSWORD_FILE.exists():
        password = PASSWORD_FILE.read_text(encoding="utf-8").strip()
        if password:
            return password
    password = secrets.token_urlsafe(9)
    PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
    PASSWORD_FILE.write_text(password + "\n", encoding="utf-8")
    PASSWORD_FILE.chmod(0o600)
    return password


def main() -> None:
    os.environ["DIABEATTHIS_SHARE"] = "1"
    os.environ["SHARE_PASSWORD"] = share_password()
    os.environ.pop("DIABETES_DB", None)

    from webapp import create_app

    app = create_app()
    print(f"Shared study dashboard: http://127.0.0.1:5074")
    print(f"Password: {os.environ['SHARE_PASSWORD']}")
    app.run(host="0.0.0.0", port=5074, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
