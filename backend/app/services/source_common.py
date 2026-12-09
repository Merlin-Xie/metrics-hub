"""Shared helpers for outbound source errors."""

from __future__ import annotations

import json
import logging
from typing import Any

from app.engine.state.runtime import now_ms
from app.storage.models import IngestError

log = logging.getLogger(__name__)


def _sample(payload: Any) -> str | None:
    try:
        raw = json.dumps(payload, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    return raw[:4096]


async def record_source_error(
    state,
    receiver,
    *,
    code: str,
    detail: str,
    payload: Any = None,
) -> None:
    log.warning("source %s failed: %s: %s", receiver.slug, code, detail)
    try:
        async with state.db.session() as session:
            session.add(
                IngestError(
                    receiver_id=receiver.receiver_id,
                    source_type=receiver.source_type,
                    error_code=code,
                    error_detail=detail[:8192],
                    payload_sample=_sample(payload),
                    created_at=now_ms(),
                )
            )
            await session.commit()
    except Exception:  # noqa: BLE001 - error logging must not break scheduling
        log.exception("could not persist source error for %s", receiver.slug)
