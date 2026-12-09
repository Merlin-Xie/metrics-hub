"""Liveness probe shared by all three listeners."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/healthz")
async def healthz(request: Request) -> dict[str, Any]:
    state = request.app.state.hub
    return {
        "status": "ok",
        "version": state.settings.version,
        "revision": state.settings.revision,
        "uptime_seconds": round(state.uptime_seconds(), 3),
    }
