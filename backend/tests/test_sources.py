"""Pull/probe source tests with faked outbound HTTP."""

from __future__ import annotations

import pytest

from app.engine.sources.outbound import validate_target
from app.engine.sources.types import SourceError
from app.services import probe_service, pull_service
from tests.conftest import ADMIN


def _pull_body(**overrides) -> dict:
    body = {
        "slug": "pull-src",
        "name": "Pull source",
        "source_type": "pull",
        "source_config": {
            "url": "http://10.0.0.5:8080/state",
            "interval_seconds": 15,
            "timeout_seconds": 2,
            "max_response_bytes": 4096,
        },
    }
    body.update(overrides)
    return body


def _probe_body(**overrides) -> dict:
    body = {
        "slug": "probe-src",
        "name": "Probe source",
        "source_type": "probe",
        "source_config": {
            "url": "http://10.0.0.5:8080/health",
            "interval_seconds": 15,
            "timeout_seconds": 2,
            "expected_status": [200],
        },
    }
    body.update(overrides)
    return body


async def _create_metric(admin, receiver_id: str, name: str) -> dict:
    response = await admin.post(
        f"/api/v1/receivers/{receiver_id}/metrics",
        json={
            "name": name,
            "type": "gauge",
            "aggregation": "instant",
            "mapping": {"value": {"path": "$.value"}},
        },
        headers=ADMIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_pull_receiver_pulls_and_maps_payload(admin, metrics, monkeypatch):
    created = await admin.post("/api/v1/receivers", json=_pull_body(), headers=ADMIN)
    assert created.status_code == 201, created.text
    receiver = created.json()
    assert receiver["auth_type"] == "none"
    assert receiver["token"] is None
    await _create_metric(admin, receiver["id"], "pulled_value")

    async def fake_fetch(url, *, timeout_seconds, max_response_bytes):
        assert url == "http://10.0.0.5:8080/state"
        assert timeout_seconds == 2.0
        assert max_response_bytes == 4096
        return {"value": 7}

    monkeypatch.setattr(pull_service, "fetch_json", fake_fetch)
    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/pull", headers=ADMIN
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "ok"
    assert result["observations"] == 1

    scrape = await metrics.get("/metrics")
    assert "pulled_value 7" in scrape.text
    assert "metrics_hub_pull_last_success_timestamp_seconds" in scrape.text


@pytest.mark.asyncio
async def test_probe_receiver_renders_builtin_metrics(admin, metrics, monkeypatch):
    created = await admin.post("/api/v1/receivers", json=_probe_body(), headers=ADMIN)
    assert created.status_code == 201, created.text
    receiver = created.json()
    assert receiver["auth_type"] == "none"

    async def fake_probe(url, *, timeout_seconds):
        assert url == "http://10.0.0.5:8080/health"
        return True, 0.05, 200, None

    monkeypatch.setattr(probe_service, "probe_target", fake_probe)
    response = await admin.post(
        f"/api/v1/receivers/{receiver['id']}/probe", headers=ADMIN
    )
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True

    scrape = await metrics.get("/metrics")
    labels = 'receiver="probe-src",target="http://10.0.0.5:8080/health"'
    assert f"probe_success{{{labels}}} 1" in scrape.text
    assert f"probe_duration_seconds{{{labels}}} 0.050000" in scrape.text
    assert f"probe_status_code{{{labels}}} 200" in scrape.text
    assert "probe_last_check_timestamp_seconds" in scrape.text


@pytest.mark.asyncio
async def test_pull_receiver_rejects_bearer_auth(admin):
    response = await admin.post(
        "/api/v1/receivers",
        json=_pull_body(auth_type="bearer"),
        headers=ADMIN,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


@pytest.mark.asyncio
async def test_pull_receiver_rejects_loopback_target(admin):
    body = _pull_body()
    body["source_config"] = {**body["source_config"], "url": "http://127.0.0.1:8080/state"}
    response = await admin.post("/api/v1/receivers", json=body, headers=ADMIN)
    assert response.status_code == 422
    assert "blocked" in response.json()["error"]["message"]


def test_validate_target_rules():
    assert validate_target("http://10.1.2.3:9090/x").host == "10.1.2.3"
    for url in (
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "ftp://example.com/",
        "http://user:pass@example.com/",
        "http://kubernetes.default.svc/api",
    ):
        with pytest.raises(SourceError):
            validate_target(url)


def test_probe_target_label_escaping():
    from app.engine.sources.metrics import _escape

    assert _escape('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
