"""Application state shared by the three HTTP listeners."""

from __future__ import annotations

import time

from app.config import Settings
from app.engine.metrics.collector import Collector
from app.engine.state.runtime import Registry, now_ms
from app.storage.database import Database


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.database_file)
        self.registry = Registry()
        self.collector = Collector()
        self.started_at = now_ms()
        self.rebuild_jobs: dict[str, dict[str, object]] = {}

    async def start(self) -> None:
        await self.db.connect()
        async with self.db.session() as session:
            await self.registry.reload(session)
            await self.collector.rebuild(session, self.registry)

    async def stop(self) -> None:
        await self.db.close()

    def uptime_seconds(self) -> float:
        return max(0.0, (time.time() * 1000 - self.started_at) / 1000.0)
