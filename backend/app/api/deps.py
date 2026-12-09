"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Request

from app.core.errors import unauthorized
from app.core.security import constant_time_equal, extract_bearer, hash_token


def hub(request: Request):
    return request.app.state.hub


def require_admin(request: Request) -> None:
    settings = request.app.state.hub.settings
    if not settings.admin_token:
        return
    token = extract_bearer(request.headers.get("authorization"))
    if token is None or not constant_time_equal(hash_token(token), hash_token(settings.admin_token)):
        raise unauthorized("missing or invalid admin token")
