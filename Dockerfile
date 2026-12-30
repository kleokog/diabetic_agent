FROM python:3.12-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt

COPY wsgi.py .
COPY webapp ./webapp
COPY study_data ./study_data

ENV PORT=8080
ENV PYTHONUNBUFFERED=1
ENV SECURE_COOKIES=1
ENV STUDY_DB_DIR=/app/study_data

EXPOSE 8080

CMD gunicorn -b 0.0.0.0:${PORT} -w 2 --timeout 180 wsgi:app
