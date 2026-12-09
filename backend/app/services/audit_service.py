"""Admin audit records for successful management writes."""

from __future__ import annotations

import json
import logging
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.engine.state.runtime import now_ms
from app.storage.models import AdminAudit

log = logging.getLogger(__name__)

WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}
ACTOR_HEADERS = ("X-Auth-Request-User", "X-Forwarded-User", "X-Remote-User")


def _actor(request: Request) -> str:
    for header in ACTOR_HEADERS:
        value = request.headers.get(header)
        if value:
            return value[:200]
    return "admin"


def _target(path: str) -> tuple[str, str | None]:
    parts = [part for part in path.strip("/").split("/") if part]
    # /api/v1/<collection>[/<id>][/<action>]
    if len(parts) < 3:
        return "api", None
    collection = parts[2]
    singular = {
        "receivers": "receiver",
        "metrics": "metric",
        "events": "event",
        "rebuild": "rebuild",
        "backup": "backup",
        "audit": "audit",
    }.get(collection, collection)
    target_id = parts[3] if len(parts) >= 4 and collection in {"receivers", "metrics"} else None
    return singular, target_id


def _action(request: Request) -> str:
    path = request.url.path
    if path.endswith("/rotate-token"):
        return "rotate"
    if path.endswith("/preview"):
        return "preview"
    if path.endswith("/test"):
        return "test"
    if path.endswith("/pull"):
        return "pull"
    if path.endswith("/probe"):
        return "probe"
    if path.endswith("/backup"):
        return "backup"
    if path.endswith("/rebuild"):
        return "rebuild"
    return {
        "POST": "create",
        "PATCH": "update",
        "PUT": "update",
        "DELETE": "delete",
    }.get(request.method, request.method.lower())


class AdminAuditMiddleware(BaseHTTPMiddleware):
    """Persist one row for every successful admin write.

    Mounted only on the hub app. It deliberately captures metadata, not request
    bodies, so tokens and payload secrets never enter the audit table.
    """

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        if (
            request.method in WRITE_METHODS
            and request.url.path.startswith("/api/v1/")
            and response.status_code < 400
        ):
            state = request.app.state.hub
            target_type, target_id = _target(request.url.path)
            target_id = getattr(request.state, "audit_target_id", target_id)
            detail = json.dumps(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "actor": _actor(request),
                },
                ensure_ascii=False,
            )
            try:
                async with state.db.session() as session:
                    session.add(
                        AdminAudit(
                            action=_action(request),
                            target_type=target_type,
                            target_id=target_id,
                            detail=detail,
                            client_addr=request.client.host if request.client else None,
                            created_at=now_ms(),
                        )
                    )
                    await session.commit()
            except Exception:  # noqa: BLE001 - never fail the admin request for audit
                log.exception("failed to write admin audit record")
        return response


def audit_json(row: AdminAudit) -> dict[str, Any]:
    return {
        "id": row.id,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "detail": row.detail,
        "client_addr": row.client_addr,
        "created_at": row.created_at,
    }
