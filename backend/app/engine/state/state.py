"""Application state shared by the three HTTP listeners."""

from __future__ import annotations

import asyncio
import time

from sqlalchemy import select

from app.config import Settings
from app.engine.metrics.collector import Collector
from app.engine.sources.scheduler import SourceScheduler
from app.engine.sources.types import ProbeResult
from app.engine.state.runtime import Registry, now_ms
from app.services.backup_service import BackupScheduler
from app.services.cleanup_service import CleanupScheduler
from app.storage.database import Database
from app.storage.models import ProbeState


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.database_file)
        self.registry = Registry()
        self.collector = Collector()
        self.started_at = now_ms()
        self.rebuild_jobs: dict[str, dict[str, object]] = {}
        self.pull_last_success: dict[str, int] = {}
        self.probe_results: dict[str, ProbeResult] = {}
        self.sources = SourceScheduler(self)
        self.cleanup = CleanupScheduler(self)
        self.backups = BackupScheduler(self)
        self.backup_lock = asyncio.Lock()
        self.last_backup: dict[str, object] | None = None
        self.last_backup_date: str | None = None

    async def start(self) -> None:
        await self.db.connect()
        async with self.db.session() as session:
            await self.registry.reload(session)
            await self.collector.rebuild(session, self.registry)
            rows = (await session.execute(select(ProbeState))).scalars().all()
            self.probe_results = {
                row.receiver_id: ProbeResult(
                    receiver_id=row.receiver_id,
                    target=row.target,
                    success=bool(row.success),
                    duration_seconds=row.duration_seconds,
                    status_code=row.status_code,
                    last_check_at=row.last_check_at,
                    last_error=row.last_error,
                )
                for row in rows
            }
        await self.sources.start()
        await self.cleanup.start()
        await self.backups.start()

    async def stop(self) -> None:
        await self.backups.stop()
        await self.cleanup.stop()
        await self.sources.stop()
        await self.db.close()

    def uptime_seconds(self) -> float:
        return max(0.0, (time.time() * 1000 - self.started_at) / 1000.0)
