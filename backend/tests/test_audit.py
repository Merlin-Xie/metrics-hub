"""Admin audit middleware."""

from __future__ import annotations

from tests.conftest import ADMIN


async def test_admin_writes_are_audited_without_secrets(admin):
    created = await admin.post(
        "/api/v1/receivers",
        json={"slug": "audited", "name": "audited", "source_type": "push"},
        headers=ADMIN,
    )
    assert created.status_code == 201, created.text
    receiver_id = created.json()["id"]
    plaintext = created.json()["token"]

    rotated = await admin.post(
        f"/api/v1/receivers/{receiver_id}/rotate-token",
        json={"grace_seconds": 0},
        headers=ADMIN,
    )
    assert rotated.status_code == 200, rotated.text

    response = await admin.get("/api/v1/audit", headers=ADMIN)
    assert response.status_code == 200
    rows = response.json()["audit"]
    actions = {(row["action"], row["target_type"], row["target_id"]) for row in rows}
    assert ("create", "receiver", receiver_id) in actions
    assert ("rotate", "receiver", receiver_id) in actions
    assert all(plaintext not in (row["detail"] or "") for row in rows)
