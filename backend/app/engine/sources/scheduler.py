"""Per-receiver scheduling for pull and probe sources."""

from __future__ import annotations

import asyncio
import logging

from app.services.probe_service import probe_once
from app.services.pull_service import pull_once

log = logging.getLogger(__name__)

MAX_CONCURRENT_OUTBOUND = 8
MAX_BACKOFF_SECONDS = 300.0


class SourceScheduler:
    def __init__(self, state) -> None:
        self.state = state
        self._tasks: dict[str, asyncio.Task] = {}
        self._signatures: dict[str, tuple] = {}
        self._sem: asyncio.Semaphore | None = None
        self._running = False
        self._background: asyncio.Task | None = None

    async def start(self) -> None:
        self._sem = asyncio.Semaphore(MAX_CONCURRENT_OUTBOUND)
        self._running = True
        self.resync()

    async def stop(self) -> None:
        self._running = False
        tasks = list(self._tasks.values())
        self._tasks.clear()
        self._signatures.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def resync(self) -> None:
        if not self._running:
            return
        wanted: dict[str, tuple] = {}
        for receiver in self.state.registry.receivers_by_slug.values():
            if receiver.source_type not in {"pull", "probe"}:
                continue
            signature = (
                receiver.source_type,
                receiver.source_config.get("url"),
                receiver.source_config.get("interval_seconds"),
                id(receiver),
            )
            wanted[receiver.slug] = signature

        for slug in list(self._tasks):
            if slug not in wanted or self._signatures.get(slug) != wanted[slug]:
                task = self._tasks.pop(slug)
                task.cancel()
                self._signatures.pop(slug, None)

        for receiver in self.state.registry.receivers_by_slug.values():
            if receiver.slug not in wanted or receiver.slug in self._tasks:
                continue
            self._signatures[receiver.slug] = wanted[receiver.slug]
            self._tasks[receiver.slug] = asyncio.create_task(
                self._loop(receiver.slug), name=f"source:{receiver.slug}"
            )

    async def _loop(self, slug: str) -> None:
        failures = 0
        while self._running:
            receiver = self.state.registry.receivers_by_slug.get(slug)
            if receiver is None or receiver.source_type not in {"pull", "probe"}:
                return
            interval = float(receiver.source_config.get("interval_seconds", 60))
            result: dict | None = None
            try:
                async with self._sem:
                    if receiver.source_type == "pull":
                        result = await pull_once(self.state, receiver)
                    else:
                        result = await probe_once(self.state, receiver)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("scheduled %s failed for %s", receiver.source_type, slug)
                failures += 1

            if result is not None and result.get("status") == "error":
                failures += 1
            elif result is not None:
                failures = 0

            delay = interval
            if failures:
                delay = min(interval * (2 ** min(failures, 4)), MAX_BACKOFF_SECONDS)
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise
