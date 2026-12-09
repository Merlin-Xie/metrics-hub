"""Push ingest listener (default port 8081)."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import health, ingest_api
from app.api.errors import install_exception_handlers
from app.engine.state.state import AppState


def create_ingest_app(state: AppState) -> FastAPI:
    app = FastAPI(
        title="Merlin Metrics Hub ingest",
        version=state.settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.hub = state
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(ingest_api.router)
    return app
