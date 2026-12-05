# Deploy the diabetes coach (Railway)

Public HTTPS host for this app. OpenAI coach and future vendor APIs work here (unlike free PythonAnywhere outbound limits). Back pain can stay on PythonAnywhere.

## What you get

- URL like `https://….up.railway.app` (custom domain optional)
- Password login (`APP_PASSWORD`)
- SQLite on a **persistent volume** at `/data/diabetes.db`
- `gunicorn` production server

## 1. One-time: Railway project

1. Sign up / log in at [railway.app](https://railway.app) and connect GitHub.
2. **New Project** → **Deploy from GitHub repo** → `kleokog/diabetic_agent`.
3. Set the service to deploy branch **`web_app`** (or merge this work to the branch Railway watches).
4. Railway should detect the `Dockerfile` / `railway.toml`.

## 2. Persistent volume (required)

Without a volume, the database is wiped on every redeploy.

1. Open the service → **Volumes** → **Add Volume**.
2. Mount path: `/data`
3. In **Variables**, set:

```text
DIABETES_DB=/data/diabetes.db
```

## 3. Environment variables

In the service **Variables** tab, set at least:

| Variable | Value |
| --- | --- |
| `APP_PASSWORD` | Strong password you will type on your phone |
| `SECRET_KEY` | `python -c "import secrets; print(secrets.token_hex(32))"` |
| `OPENAI_API_KEY` | Your OpenAI key (coach) |
| `DIABETES_DB` | `/data/diabetes.db` |
| `SECURE_COOKIES` | `1` (Dockerfile also defaults this) |

Optional: `OPENAI_MODEL=gpt-4o-mini`

Do **not** upload your local `.env` file into the image.

## 4. Deploy

Trigger a deploy (push to the watched branch, or **Deploy** in the dashboard).

Health check hits `/login`. When the deploy is live, open the public URL → enter `APP_PASSWORD`.

On iPhone: Safari → login → Share → **Add to Home Screen**.

## 5. Bring your existing data (optional)

Your Mac DB is `data/diabetes.db` (gitignored). After the first successful deploy with an empty volume:

1. Install [Railway CLI](https://docs.railway.app/guides/cli) and link the project.
2. Copy the file onto the volume, e.g. via a one-off shell / SCP workflow Railway documents for volumes, **or** use Import in the app to re-upload Libre / Cronometer / Whoop CSVs.

After cutover, treat **Railway** as the source of truth. Stop writing long-term data only on the Mac copy.

## 6. Smoke test

1. Login works.
2. **Import** → upload a small Libre CSV from phone Files.
3. **Today** shows glucose.
4. **Coach** → Analyse day (needs working `OPENAI_API_KEY` + credits).

## 7. Backups

Periodically download `/data/diabetes.db` from the volume (Railway UI/CLI) and keep a copy offline. Health data is yours — the host is not a backup service.

## Local vs production

| | Local | Railway |
| --- | --- | --- |
| Start | `python run_web.py` → `:5070` | `gunicorn` via Dockerfile |
| DB | `data/diabetes.db` | `/data/diabetes.db` on volume |
| Login | Optional (`APP_PASSWORD`) | **Required** |

See `.env.example` for local secrets.

## LibreLinkUp (after deploy)

In the live app: **Settings → LibreLinkUp** → save the LibreLinkUp follower email/password → **Import → Sync Libre now**.

Prerequisite: in LibreLink, share your sensor with that LibreLinkUp account (and accept the invite). Each sync pulls about the last 12 hours of CGM.

## Later

- Scheduled auto-sync
- Whoop / Cronometer live APIs
- Custom domain
