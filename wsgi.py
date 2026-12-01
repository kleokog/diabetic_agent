"""Production WSGI entrypoint for gunicorn / Railway."""

from webapp import create_app

app = create_app()
