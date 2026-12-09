"""Batched retention cleanup.

Deletes in small batches so a busy hub never holds a long write transaction.
The scheduler runs this every ``MH_CLEANUP_INTERVAL_SECONDS`` (10 minutes by
default); callers can also invoke it from tests.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from app.engine.state.runtime import now_ms
from app.storage.models import AdminAudit, EventJournal, EventObservation, IngestError

log = logging.getLogger(__name__)

BATCH_SIZE = 500


async def _drain(session, model, condition) -> int:
    total = 0
    while True:
        ids = select(model.id).where(condition).limit(BATCH_SIZE).scalar_subquery()
        result = await session.execute(delete(model).where(model.id.in_(ids)))
        await session.commit()
        deleted = result.rowcount or 0
        total += deleted
        if deleted < BATCH_SIZE:
            return total


async def cleanup_once(state) -> dict[str, int]:
    settings = state.settings
    current = now_ms()
    journal_cutoff = current - settings.event_retention_days * 86400_000
    observation_cutoff = current - settings.observation_retention_days * 86400_000
    payload_cutoff = current - settings.payload_retention_hours * 3600_000
    error_cutoff = current - settings.error_retention_days * 86400_000
    audit_cutoff = current - settings.audit_retention_days * 86400_000

    stats = {"observations": 0, "journal": 0, "errors": 0, "audit": 0, "payloads": 0}
    async with state.db.session() as session:
        stats["observations"] = await _drain(
            session, EventObservation, EventObservation.observed_at < observation_cutoff
        )
        stats["journal"] = await _drain(
            session, EventJournal, EventJournal.received_at < journal_cutoff
        )
        stats["errors"] = await _drain(session, IngestError, IngestError.created_at < error_cutoff)
        stats["audit"] = await _drain(session, AdminAudit, AdminAudit.created_at < audit_cutoff)

        while True:
            ids = (
                select(EventJournal.id)
                .where(
                    EventJournal.received_at < payload_cutoff,
                    EventJournal.payload.is_not(None),
                )
                .limit(BATCH_SIZE)
                .scalar_subquery()
            )
            result = await session.execute(
                update(EventJournal)
                .where(EventJournal.id.in_(ids))
                .values(payload=None)
            )
            await session.commit()
            updated = result.rowcount or 0
            stats["payloads"] += updated
            if updated < BATCH_SIZE:
                break

    if any(stats.values()):
        log.info("cleanup removed %s", stats)
    return stats


class CleanupScheduler:
    def __init__(self, state) -> None:
        self.state = state
        self._task: asyncio.Task | None = None
        self._running = False

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="cleanup")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        interval = max(30, self.state.settings.cleanup_interval_seconds)
        while self._running:
            try:
                await asyncio.sleep(interval)
                await cleanup_once(self.state)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the maintenance loop alive
                log.exception("cleanup failed at %s", datetime.now(timezone.utc).isoformat())
