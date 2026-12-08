"""Management/API listener (default port 8080)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import admin_api, health
from app.api.errors import install_exception_handlers
from app.engine.state.state import AppState
from app.services.audit_service import AdminAuditMiddleware


def create_admin_app(state: AppState) -> FastAPI:
    app = FastAPI(
        title="Merlin Metrics Hub",
        version=state.settings.version,
        docs_url="/api/docs" if state.settings.debug else None,
        openapi_url="/api/openapi.json" if state.settings.debug else None,
    )
    app.state.hub = state
    app.add_middleware(AdminAuditMiddleware)
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(admin_api.router)

    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app
