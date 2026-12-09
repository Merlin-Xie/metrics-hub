"""Probe source: one HTTP check per interval, persisted in ``probe_state``."""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.engine.sources.outbound import probe_target
from app.engine.sources.types import ProbeResult, SourceError
from app.engine.state.runtime import now_ms
from app.services.source_common import record_source_error
from app.storage.models import ProbeState

log = logging.getLogger(__name__)


async def probe_once(state, receiver) -> dict:
    config = receiver.source_config or {}
    url = config.get("url")
    if not url:
        return {"status": "error", "detail": "source_config.url is missing"}
    expected = set(config.get("expected_status") or [200])
    now = now_ms()

    try:
        reachable, duration, status_code, error = await probe_target(
            url, timeout_seconds=float(config.get("timeout_seconds", 5))
        )
    except SourceError as exc:
        await record_source_error(state, receiver, code=exc.code, detail=exc.detail)
        return {"status": "error", "code": exc.code, "detail": exc.detail}

    success = reachable and status_code in expected
    if error is None and not success:
        error = f"unexpected HTTP {status_code} (expected {sorted(expected)})"

    result = ProbeResult(
        receiver_id=receiver.receiver_id,
        target=url,
        success=success,
        duration_seconds=duration,
        status_code=status_code,
        last_check_at=now,
        last_error=error,
    )

    try:
        async with state.db.session() as session:
            existing = await session.scalar(
                select(ProbeState).where(
                    ProbeState.receiver_id == receiver.receiver_id,
                    ProbeState.target == url,
                )
            )
            if existing is None:
                session.add(
                    ProbeState(
                        receiver_id=receiver.receiver_id,
                        target=url,
                        success=success,
                        duration_seconds=duration,
                        status_code=status_code,
                        last_check_at=now,
                        last_error=error,
                    )
                )
            else:
                existing.success = success
                existing.duration_seconds = duration
                existing.status_code = status_code
                existing.last_check_at = now
                existing.last_error = error
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - scheduler must not crash
        log.exception("probe persistence failed for %s", receiver.slug)
        await record_source_error(
            state, receiver, code="storage_error", detail=str(exc)
        )
        return {"status": "error", "code": "storage_error", "detail": str(exc)}

    state.probe_results[receiver.receiver_id] = result
    if error:
        state.collector.record_ingest(receiver.slug, "error")
    return {
        "status": "ok",
        "success": success,
        "duration_seconds": round(duration, 6),
        "status_code": status_code,
        "last_error": error,
    }
