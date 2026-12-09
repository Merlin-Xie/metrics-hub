"""Settings-derived ingress URL."""

from __future__ import annotations

from app.config import Settings


def test_ingest_base_url_derives_from_cluster_identity():
    settings = Settings(service_name="metrics-hub", namespace="monitoring", ingest_port=8081)
    assert settings.ingest_base_url == "http://metrics-hub.monitoring.svc.cluster.local:8081"


def test_ingest_base_url_override_wins():
    settings = Settings(
        service_name="metrics-hub",
        namespace="monitoring",
        ingest_advertise_url="https://ingest.example.com/",
    )
    assert settings.ingest_base_url == "https://ingest.example.com"


def test_ingest_base_url_local_fallback_is_empty():
    assert Settings().ingest_base_url == ""
