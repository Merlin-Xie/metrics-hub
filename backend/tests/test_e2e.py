"""End-to-end tests covering the main ingest and query paths."""

from __future__ import annotations

import asyncio
import time

import pytest

from tests.conftest import ADMIN


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def make_receiver(admin, **overrides):
    payload = {
        "slug": "gitea",
        "name": "Gitea",
        "source_type": "push",
        "auth_type": "bearer",
    }
    payload.update(overrides)
    response = await admin.post("/api/v1/receivers", json=payload, headers=ADMIN)
    assert response.status_code == 201, response.text
    return response.json()


async def make_metric(admin, receiver_id: str, **overrides):
    payload = {
        "name": "build_duration_seconds",
        "type": "gauge",
        "aggregation": "instant",
        "mapping": {
            "event_id": {"path": "$.id", "prefix": "evt-"},
            "timestamp": {"path": "$.ts", "format": "unix_millis"},
            "labels": [
                {"name": "job", "path": "$.job"},
                {"name": "status", "path": "$.status"},
            ],
            "value": {"path": "$.duration"},
        },
        "expose_last_event": True,
    }
    payload.update(overrides)
    response = await admin.post(
        f"/api/v1/receivers/{receiver_id}/metrics", json=payload, headers=ADMIN
    )
    assert response.status_code == 201, response.text
    return response.json()


def event(now: int, **overrides):
    payload = {
        "id": "1",
        "ts": now,
        "duration": 12.5,
        "job": "compile",
        "status": "success",
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_event_id_state_transitions_are_distinct(admin, ingest):
    receiver = await make_receiver(admin, slug="transitions")
    await make_metric(
        admin,
        receiver["id"],
        name="transition_total",
        type="counter",
        aggregation="cumulative",
        mapping={
            "event_id": {
                "path": "$.id",
                "prefix": "job-",
                "extra": ["$.state"],
            },
            "value": {"path": "$.value"},
        },
    )
    token = auth(receiver["token"])

    queued = await ingest.post(
        "/ingest/transitions",
        json={"id": "7", "state": "queued", "value": 1},
        headers=token,
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["event_key"] == "job-7-queued"

    completed = await ingest.post(
        "/ingest/transitions",
        json={"id": "7", "state": "completed", "value": 2},
        headers=token,
    )
    assert completed.status_code == 202, completed.text
    assert completed.json()["event_key"] == "job-7-completed"

    retry = await ingest.post(
        "/ingest/transitions",
        json={"id": "7", "state": "completed", "value": 2},
        headers=token,
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "duplicate"


@pytest.mark.asyncio
async def test_gauge_dedup_conflict_and_ordering(admin, ingest, metrics, hub):
    receiver = await make_receiver(admin)
    await make_metric(admin, receiver["id"])
    token = auth(receiver["token"])
    now = int(time.time() * 1000)

    first = await ingest.post("/ingest/gitea", json=event(now), headers=token)
    assert first.status_code == 202, first.text
    assert first.json()["status"] == "accepted"
    assert first.json()["observations"] == 1

    duplicate = await ingest.post("/ingest/gitea", json=event(now), headers=token)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "duplicate"

    conflict = await ingest.post(
        "/ingest/gitea", json=event(now, duration=99.0), headers=token
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "idempotency_conflict"

    older = await ingest.post(
        "/ingest/gitea", json=event(now - 60_000, id="2", duration=9.0), headers=token
    )
    assert older.status_code == 202, older.text

    queried = await admin.get(
        "/api/v1/query", params={"metric": "build_duration_seconds"}, headers=ADMIN
    )
    assert queried.status_code == 200
    series = queried.json()["series"]
    assert len(series) == 1
    assert series[0]["value"] == 12.5

    newer = await ingest.post(
        "/ingest/gitea", json=event(now + 60_000, id="3", duration=14.0), headers=token
    )
    assert newer.status_code == 202, newer.text

    queried = await admin.get(
        "/api/v1/query", params={"metric": "build_duration_seconds"}, headers=ADMIN
    )
    assert queried.json()["series"][0]["value"] == 14.0

    scraped = await metrics.get("/metrics")
    assert scraped.status_code == 200
    assert 'build_duration_seconds{job="compile",status="success"} 14' in scraped.text
    assert "build_duration_seconds_created{job=\"compile\",status=\"success\"}" in scraped.text
    assert "metrics_hub_last_event_timestamp_seconds{" in scraped.text

    events = await admin.get("/api/v1/events", headers=ADMIN)
    event_id = events.json()["events"][0]["id"]
    replay = await admin.post(f"/api/v1/events/{event_id}/preview", headers=ADMIN)
    assert replay.status_code == 200, replay.text
    assert replay.json()["previews"][0]["observations"][0]["value"] == 14.0


@pytest.mark.asyncio
async def test_counter_and_histogram(admin, ingest, metrics, hub):
    receiver = await make_receiver(admin)
    token = auth(receiver["token"])
    now = int(time.time() * 1000)

    await make_metric(
        admin,
        receiver["id"],
        name="builds_total",
        type="counter",
        aggregation="cumulative",
        mapping={
            "event_id": {"path": "$.id"},
            "timestamp": {"path": "$.ts", "format": "unix_millis"},
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {"constant": 1},
        },
    )
    for index in range(2):
        response = await ingest.post(
            "/ingest/gitea", json=event(now + index, id=str(index), duration=1), headers=token
        )
        assert response.status_code == 202, response.text

    scraped = await metrics.get("/metrics")
    assert 'builds_total{job="compile"} 2' in scraped.text, scraped.text
    assert 'builds_created{job="compile"}' in scraped.text, scraped.text

    await make_metric(
        admin,
        receiver["id"],
        name="build_seconds",
        type="histogram",
        aggregation="cumulative",
        buckets=[1.0, 2.0],
        mapping={
            "event_id": {"path": "$.id"},
            "timestamp": {"path": "$.ts", "format": "unix_millis"},
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {"path": "$.duration"},
        },
    )
    for index, duration in enumerate((0.5, 1.5)):
        response = await ingest.post(
            "/ingest/gitea",
            json=event(now + 10 + index, id=f"h{index}", duration=duration),
            headers=token,
        )
        assert response.status_code == 202, response.text

    scraped = await metrics.get("/metrics")
    # Every enabled definition on the receiver sees every event: the two
    # histogram events also increment builds_total (constant 1).
    assert 'builds_total{job="compile"} 4' in scraped.text, scraped.text
    assert 'build_seconds_bucket{job="compile",le="1"} 1' in scraped.text
    assert 'build_seconds_bucket{job="compile",le="2"} 2' in scraped.text
    assert 'build_seconds_bucket{job="compile",le="+Inf"} 2' in scraped.text
    assert 'build_seconds_sum{job="compile"} 2' in scraped.text
    assert 'build_seconds_count{job="compile"} 2' in scraped.text


@pytest.mark.asyncio
async def test_windowed_metric_and_rebuild(admin, ingest, metrics, hub):
    receiver = await make_receiver(admin)
    token = auth(receiver["token"])
    now = int(time.time() * 1000)
    await make_metric(
        admin,
        receiver["id"],
        name="requests_1h",
        type="gauge",
        aggregation="windowed",
        window="1h",
        mapping={
            "event_id": {"path": "$.id"},
            "timestamp": {"path": "$.ts", "format": "unix_millis"},
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {"path": "$.duration"},
        },
    )
    for index, (ts, value) in enumerate(((now - 30 * 60_000, 5.0), (now - 10 * 60_000, 7.0))):
        response = await ingest.post(
            "/ingest/gitea", json=event(ts, id=f"w{index}", duration=value), headers=token
        )
        assert response.status_code == 202, response.text

    scraped = await metrics.get("/metrics")
    assert 'requests_1h{job="compile"} 12' in scraped.text

    response = await admin.post(
        "/api/v1/rebuild", json={"metric": "requests_1h"}, headers=ADMIN
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    for _ in range(100):
        status = await admin.get(f"/api/v1/rebuild/{job_id}", headers=ADMIN)
        if status.json()["status"] != "running":
            break
        await asyncio.sleep(0.02)
    assert status.json()["status"] == "completed", status.text

    scraped = await metrics.get("/metrics")
    assert 'requests_1h{job="compile"} 12' in scraped.text


@pytest.mark.asyncio
async def test_auth_none_and_disabled_receiver(admin, ingest, metrics, hub):
    receiver = await make_receiver(admin, slug="open", auth_type="none")
    token = auth(receiver["token"])
    await make_metric(admin, receiver["id"], name="open_gauge")

    response = await ingest.post("/ingest/open", json={"id": "1", "duration": 1.0})
    assert response.status_code == 202, response.text

    disabled = await admin.patch(
        f"/api/v1/receivers/{receiver['id']}", json={"enabled": False}, headers=ADMIN
    )
    assert disabled.status_code == 200, disabled.text

    blocked = await ingest.post(
        "/ingest/open", json={"id": "2", "duration": 1.0}, headers=token
    )
    assert blocked.status_code == 503, blocked.text
    assert blocked.json()["error"]["code"] == "receiver_disabled"

    scraped = await metrics.get("/metrics")
    assert "open_gauge" not in scraped.text


@pytest.mark.asyncio
async def test_validation_errors(admin, hub):
    receiver = await make_receiver(admin)
    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/metrics",
        json={
            "name": "1invalid",
            "type": "gauge",
            "aggregation": "instant",
            "mapping": {"value": {"path": "$.x"}},
        },
        headers=ADMIN,
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_failed"

    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/metrics",
        json={
            "name": "bad_counter",
            "type": "counter",
            "aggregation": "cumulative",
            "mapping": {"value": {"constant": 1}},
        },
        headers=ADMIN,
    )
    assert response.status_code == 422, response.text

    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/metrics",
        json={
            "name": "no_window",
            "type": "gauge",
            "aggregation": "windowed",
            "mapping": {"value": {"path": "$.x"}},
        },
        headers=ADMIN,
    )
    assert response.status_code == 422, response.text

    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/metrics",
        json={
            "name": "bad_mapping",
            "type": "gauge",
            "aggregation": "instant",
            "mapping": {"value": {"path": "$.a[*]"}},
        },
        headers=ADMIN,
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_token_rotation_grace(admin, ingest, hub):
    receiver = await make_receiver(admin)
    await make_metric(admin, receiver["id"])
    old_token = receiver["token"]
    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/rotate-token",
        json={"grace_seconds": 3600},
        headers=ADMIN,
    )
    assert response.status_code == 200, response.text
    new_token = response.json()["token"]
    assert new_token != old_token

    payload = event(int(time.time() * 1000), id="rotate")
    old_response = await ingest.post("/ingest/gitea", json=payload, headers=auth(old_token))
    assert old_response.status_code == 202, old_response.text

    new_response = await ingest.post(
        "/ingest/gitea", json=event(int(time.time() * 1000), id="rotate2"), headers=auth(new_token)
    )
    assert new_response.status_code == 202, new_response.text


@pytest.mark.asyncio
async def test_preview_and_receiver_test(admin):
    receiver = await make_receiver(admin)
    definition = await make_metric(admin, receiver["id"])

    preview = await admin.post(
        "/api/v1/metrics/preview",
        json={
            "mapping": definition["mapping"],
            "sample_payload": event(int(time.time() * 1000), duration=2.5),
            "name": "build_duration_seconds",
            "type": "gauge",
        },
        headers=ADMIN,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["observations"][0]["value"] == 2.5
    assert "build_duration_seconds" in preview.json()["prometheus"]

    tested = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/test",
        json={"metric_id": definition["id"], "sample_payload": event(1, duration=4.0)},
        headers=ADMIN,
    )
    assert tested.status_code == 200, tested.text
    assert tested.json()["observations"][0]["value"] == 4.0


@pytest.mark.asyncio
async def test_duplicate_slug_and_metric_are_conflicts(admin):
    receiver = await make_receiver(admin)
    duplicate = await admin.post(
        "/api/v1/receivers",
        json={
            "slug": receiver["slug"],
            "name": "Another Gitea",
            "source_type": "push",
            "auth_type": "bearer",
        },
        headers=ADMIN,
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "slug_conflict"

    await make_metric(admin, receiver["id"])
    again = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/metrics",
        json={
            "name": "build_duration_seconds",
            "type": "gauge",
            "aggregation": "instant",
            "mapping": {"value": {"path": "$.duration"}},
        },
        headers=ADMIN,
    )
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "metric_conflict"


@pytest.mark.asyncio
async def test_cardinality_limit_rejects_only_new_series(admin, ingest, hub):
    receiver = await make_receiver(admin, slug="cardinality")
    await make_metric(admin, receiver["id"])
    token = auth(receiver["token"])
    hub.settings.max_series_per_metric = 1
    now = int(time.time() * 1000)

    first = await ingest.post("/ingest/cardinality", json=event(now, id="a"), headers=token)
    assert first.status_code == 202, first.text

    rejected = await ingest.post(
        "/ingest/cardinality",
        json=event(now + 1, id="b", job="test"),
        headers=token,
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "cardinality_exceeded"

    existing = await ingest.post(
        "/ingest/cardinality",
        json=event(now + 2, id="c", duration=13.0),
        headers=token,
    )
    assert existing.status_code == 202, existing.text

@pytest.mark.asyncio
async def test_counter_update_accepts_empty_buckets(admin):
    receiver = await make_receiver(admin, slug="empty-buckets")
    metric = await make_metric(
        admin,
        receiver["id"],
        name="events_total",
        type="counter",
        aggregation="cumulative",
        mapping={
            "event_id": {"path": "$.id"},
            "timestamp": {"path": "$.ts", "format": "unix_millis"},
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {"constant": 1},
        },
    )

    response = await admin.patch(
        f"/api/v1/metrics/{metric['id']}",
        json={"buckets": []},
        headers=ADMIN,
    )
    assert response.status_code == 200, response.text

    rejected = await admin.patch(
        f"/api/v1/metrics/{metric['id']}",
        json={"buckets": [1.0, 2.0]},
        headers=ADMIN,
    )
    assert rejected.status_code == 422, rejected.text


@pytest.mark.asyncio
async def test_receiver_exposes_cluster_ingest_url(admin, hub):
    hub.settings.service_name = "metrics-hub"
    hub.settings.namespace = "monitoring"
    hub.settings.ingest_port = 8081
    receiver = await make_receiver(admin, slug="cluster-url")
    assert (
        receiver["ingest_absolute_url"]
        == "http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/cluster-url"
    )


@pytest.mark.asyncio
async def test_mapping_change_clears_old_series(admin, ingest, metrics):
    receiver = await make_receiver(admin, slug="clear-series")
    created = await make_metric(admin, receiver["id"], name="clear_series_seconds")
    token = auth(receiver["token"])
    now = int(time.time() * 1000)

    pushed = await ingest.post(
        "/ingest/clear-series",
        json=event(now, id="clear-1", duration=1.0),
        headers=token,
    )
    assert pushed.status_code == 202, pushed.text
    before = (await metrics.get("/metrics")).text
    assert "clear_series_seconds{" in before

    patched = await admin.patch(
        f"/api/v1/metrics/{created['id']}",
        json={
            "mapping": {
                "event_id": {"path": "$.id", "prefix": "evt-"},
                "timestamp": {"path": "$.ts", "format": "unix_millis"},
                "labels": [{"name": "job", "path": "$.job"}],
                "value": {"path": "$.duration"},
            }
        },
        headers=ADMIN,
    )
    assert patched.status_code == 200, patched.text

    after = (await metrics.get("/metrics")).text
    assert "clear_series_seconds{" not in after
    queried = await admin.get("/api/v1/query?metric=clear_series_seconds", headers=ADMIN)
    assert queried.status_code == 200
    assert queried.json()["series"] == []
