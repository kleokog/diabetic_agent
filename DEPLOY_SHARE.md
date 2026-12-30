# Deploy the study-share dashboard (Railway)

This is a separate Railway project from any personal DiaBeatThis deploy.
It serves the 17 Manchester T1D-UOM users only. The personal glucose log stays off this service.

## What you get

- URL like `https://….up.railway.app`
- Password login (`SHARE_PASSWORD`)
- Study users only, read-only
- Study databases packaged in `study_data/`

## 1. New Railway project

1. Sign in at [railway.com](https://railway.com).
2. Create an **empty** project named for the study share.
3. Add a GitHub service for `kleokog/diabetic_agent`.
4. Deploy branch `web_app` after the share-ready code is on that branch.
5. Choose **Add variables** before the first public deploy.

Do not reuse a personal DiaBeatThis project, volume, or `data/diabetes.db`.

## 2. Variables

```text
DIABEATTHIS_SHARE=1
SHARE_PASSWORD=the-password-you-will-send
SECRET_KEY=paste-a-long-random-string-here
SECURE_COOKIES=1
STUDY_DB_DIR=/app/study_data
OPENAI_API_KEY=the-same-key-used-on-your-Mac
```

Leave `DIABETES_DB`, `.env`, and LibreLinkUp credentials unset.
`OPENAI_API_KEY` is required for **Analyse day**.

## 3. Public URL

After the deploy succeeds: service **Settings** → **Networking** → **Generate Domain**.

Send the Railway URL and `SHARE_PASSWORD`.
