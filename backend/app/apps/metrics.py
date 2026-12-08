"""Prometheus metrics listener (default port 9090)."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import health, metrics_api
from app.api.errors import install_exception_handlers
from app.engine.state.state import AppState


def create_metrics_app(state: AppState) -> FastAPI:
    app = FastAPI(
        title="Merlin Metrics Hub metrics",
        version=state.settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.hub = state
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(metrics_api.router)
    return app
