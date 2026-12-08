"""In-process SQLite backups on the data volume.

The hub runs one replica, so a daily `VACUUM INTO` on the PVC is enough for v1;
we deliberately do not mount the same RWO volume into a CronJob.
"""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from app.core.constants import SCHEMA_VERSION

log = logging.getLogger(__name__)


def _backup_sync(db_path: Path, backup_dir: Path, retention: int) -> dict:
    started = time.time()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    destination = backup_dir / f"metrics-hub-{stamp}-v{SCHEMA_VERSION}.sqlite"
    temporary = destination.with_suffix(".tmp")
    if temporary.exists():
        temporary.unlink()

    connection = sqlite3.connect(db_path, timeout=30)
    try:
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("VACUUM INTO ?", (str(temporary),))
    finally:
        connection.close()

    check = sqlite3.connect(temporary)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if integrity != "ok":
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"backup integrity_check failed: {integrity}")

    os.replace(temporary, destination)
    backups = sorted(glob.glob(str(backup_dir / f"metrics-hub-*-v{SCHEMA_VERSION}.sqlite")))
    removed: list[str] = []
    for old in backups[:-retention] if retention > 0 else backups:
        os.unlink(old)
        removed.append(os.path.basename(old))

    return {
        "path": str(destination),
        "size_bytes": destination.stat().st_size,
        "integrity": integrity,
        "pruned": removed,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at_ms": int(time.time() * 1000),
        "duration_seconds": round(time.time() - started, 3),
    }


def latest_backup(backup_dir: Path) -> dict | None:
    """Describe the newest backup after a restart, without re-running VACUUM."""
    files = sorted(glob.glob(str(backup_dir / f"metrics-hub-*-v{SCHEMA_VERSION}.sqlite")))
    if not files:
        return None
    path = Path(files[-1])
    stat = path.stat()
    return {
        "path": str(path),
        "size_bytes": stat.st_size,
        "integrity": "not checked",
        "pruned": [],
        "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        "finished_at_ms": int(stat.st_mtime * 1000),
        "duration_seconds": None,
        "recovered": True,
    }


async def run_backup(state) -> dict:
    destination = state.settings.data_dir / "backups"
    async with state.backup_lock:
        try:
            result = await asyncio.to_thread(
                _backup_sync,
                state.db.path,
                destination,
                state.settings.backup_retention,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced through the API/status
            log.exception("backup failed")
            state.last_backup = {"error": str(exc), "created_at": datetime.now().isoformat(timespec="seconds")}
            raise
        state.last_backup = result
        state.last_backup_date = datetime.now().strftime("%Y-%m-%d")
        return result


class BackupScheduler:
    def __init__(self, state) -> None:
        self.state = state
        self._task: asyncio.Task | None = None
        self._running = False

    async def start(self) -> None:
        self._running = True
        self.state.last_backup_date = self._today_existing()
        if self.state.last_backup is None:
            self.state.last_backup = latest_backup(self.state.settings.data_dir / "backups")
        self._task = asyncio.create_task(self._loop(), name="backup")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def _today_existing(self) -> str | None:
        stamp = datetime.now().strftime("%Y%m%d")
        path = self.state.settings.data_dir / "backups" / f"metrics-hub-{stamp}-v{SCHEMA_VERSION}.sqlite"
        return datetime.now().strftime("%Y-%m-%d") if path.exists() else None

    async def _loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(30)
                if not self.state.settings.backup_enabled:
                    continue
                now = datetime.now()
                if now.hour < self.state.settings.backup_hour:
                    continue
                if self.state.last_backup_date == now.strftime("%Y-%m-%d"):
                    continue
                await run_backup(self.state)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the scheduler alive
                log.exception("scheduled backup failed")
