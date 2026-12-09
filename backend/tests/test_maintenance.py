"""Retention cleanup and SQLite backup."""

from __future__ import annotations

from app.engine.state.runtime import now_ms
from app.services.cleanup_service import cleanup_once
from app.storage.models import AdminAudit, EventJournal, EventObservation, IngestError
from tests.conftest import ADMIN


async def test_backup_creates_integrity_checked_copy(admin, hub):
    response = await admin.post("/api/v1/backup", headers=ADMIN)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["integrity"] == "ok"
    assert body["path"].endswith(".sqlite")
    assert body["size_bytes"] > 0

    from pathlib import Path

    assert Path(body["path"]).exists()
    status = (await admin.get("/api/v1/backup", headers=ADMIN)).json()
    assert status["last"]["integrity"] == "ok"


async def test_recovered_backup_without_duration_renders(hub):
    # A backup discovered after restart has no in-process duration.
    text = hub.collector.render(
        hub.registry,
        hub.settings,
        {"finished_at_ms": 1_700_000_000_000, "duration_seconds": None},
    )
    assert "metrics_hub_backup_last_success_timestamp_seconds 1700000000" in text
    assert "metrics_hub_backup_last_duration_seconds 0" in text


async def test_cleanup_removes_expired_rows_and_nulls_payload(admin, hub):
    created = await admin.post(
        "/api/v1/receivers",
        json={"slug": "cleanup", "name": "cleanup", "source_type": "push"},
        headers=ADMIN,
    )
    receiver_id = created.json()["id"]
    current = now_ms()
    old = current - 10 * 86400_000

    async with hub.db.session() as session:
        journal = EventJournal(
            receiver_id=receiver_id,
            event_key="old-event",
            payload_hash="x",
            event_timestamp=old,
            received_at=old,
            payload={"value": 1},
            status="accepted",
            created_at=old,
        )
        recent = EventJournal(
            receiver_id=receiver_id,
            event_key="recent-event",
            payload_hash="y",
            event_timestamp=current,
            received_at=current - 48 * 3600_000,
            payload={"value": 2},
            status="accepted",
            created_at=current,
        )
        session.add_all([journal, recent])
        await session.flush()
        session.add(
            EventObservation(
                event_journal_id=journal.id,
                source_type="push",
                receiver_id=receiver_id,
                metric_id="m1",
                label_hash="h",
                labels={},
                value=1.0,
                observed_at=old,
                created_at=old,
            )
        )
        session.add(
            IngestError(
                receiver_id=receiver_id,
                source_type="push",
                error_code="old",
                created_at=old,
            )
        )
        session.add(
            AdminAudit(
                action="delete",
                target_type="receiver",
                created_at=current - 200 * 86400_000,
            )
        )
        await session.commit()

    stats = await cleanup_once(hub)
    assert stats["journal"] == 1
    assert stats["observations"] == 1
    assert stats["errors"] == 1
    assert stats["audit"] == 1
    assert stats["payloads"] == 1

    async with hub.db.session() as session:
        remaining = (await session.execute(EventJournal.__table__.select())).all()
        assert len(remaining) == 1
        assert remaining[0].event_key == "recent-event"
        assert remaining[0].payload is None
