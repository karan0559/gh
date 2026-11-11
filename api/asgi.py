"""The ASGI entry point: ``uvicorn api.asgi:app``. Kept apart so importing ``api.app`` has no side effects."""

from api.app import startup_app

app = startup_app()
