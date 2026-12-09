"""Push ingest HTTP API."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import hub
from app.core.errors import AppError, payload_too_large, unauthorized
from app.core.security import extract_bearer
from app.core.validation import ensure_depth
from app.engine.state.runtime import ReceiverRuntime
from app.services.event_service import ingest

router = APIRouter()


async def _read_body(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length is not None:
        try:
            if int(length) > limit:
                raise payload_too_large()
        except ValueError:
            raise AppError("bad_request", "invalid Content-Length", status_code=400) from None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise payload_too_large()
        chunks.append(chunk)
    return b"".join(chunks)


def _authenticate(receiver: ReceiverRuntime, request: Request) -> None:
    if receiver.auth_type == "none":
        return
    token = extract_bearer(request.headers.get("authorization"))
    if token is None or not receiver.authorize(token):
        raise unauthorized()


def _parse_one(body: bytes, request: Request) -> Any:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AppError(
            "bad_request",
            f"invalid JSON: {exc.msg}",
            status_code=400,
            details=[{"path": "$", "reason": f"line {exc.lineno} column {exc.colno}"}],
        ) from exc
    ensure_depth(payload, request.app.state.hub.settings.max_payload_depth)
    return payload


@router.post("/ingest/{slug}")
async def ingest_event(slug: str, request: Request) -> Response:
    state = hub(request)
    receiver = state.registry.receivers_by_slug.get(slug)
    if receiver is None:
        raise AppError("not_found", "receiver not found", status_code=404)
    _authenticate(receiver, request)
    if receiver.source_type != "push":
        raise AppError(
            "not_a_push_receiver",
            "this receiver is not configured for push ingest",
            status_code=400,
        )

    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in {"application/json", "application/x-ndjson"}:
        raise AppError(
            "unsupported_media_type",
            "content type must be application/json or application/x-ndjson",
            status_code=415,
        )

    body = await _read_body(request, state.settings.max_body_bytes)
    if not body.strip():
        raise AppError("bad_request", "request body is empty", status_code=400)

    if content_type == "application/x-ndjson":
        results = []
        for line in body.splitlines():
            if not line.strip():
                continue
            payload = _parse_one(line, request)
            results.append(await ingest(state, receiver, payload, line))
        accepted = sum(1 for item in results if item.status == "accepted")
        duplicates = sum(1 for item in results if item.status == "duplicate")
        return JSONResponse(
            status_code=202,
            content={
                "status": "accepted",
                "accepted": accepted,
                "duplicates": duplicates,
                "events": [
                    {
                        "status": item.status,
                        "event_key": item.event_key,
                        "event_timestamp": item.event_timestamp,
                        "observations": item.observations,
                    }
                    for item in results
                ],
            },
        )

    payload = _parse_one(body, request)
    result = await ingest(state, receiver, payload, body)
    status_code = 202 if result.status == "accepted" else 200
    return JSONResponse(
        status_code=status_code,
        content={
            "status": result.status,
            "event_key": result.event_key,
            "event_timestamp": result.event_timestamp,
            "observations": result.observations,
        },
    )
