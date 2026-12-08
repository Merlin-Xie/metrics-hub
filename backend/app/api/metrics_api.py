"""Prometheus scrape endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

router = APIRouter()


@router.get("/metrics")
async def metrics(request: Request) -> Response:
    state = request.app.state.hub
    body = state.collector.render(state.registry, state.settings)
    return Response(
        content=body,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
