"""Management/API listener (default port 8080)."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import admin_api, health
from app.api.errors import install_exception_handlers
from app.engine.state.state import AppState


def create_admin_app(state: AppState) -> FastAPI:
    app = FastAPI(
        title="Merlin Metrics Hub",
        version=state.settings.version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.hub = state
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(admin_api.router)
    return app
