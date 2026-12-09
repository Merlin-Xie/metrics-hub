"""Unit tests for mapping, validation and in-memory aggregation."""

from __future__ import annotations

import time

import pytest

from app.core.errors import AppError
from app.core.validation import validate_metric_definition
from app.engine.mapper.jsonpath import evaluate, parse
from app.engine.mapper.mapper import map_event
from app.engine.mapper.validator import compile_mapping
from app.engine.metrics.collector import Collector
from app.engine.state.runtime import DefinitionRuntime


def test_jsonpath_keys_wildcard_and_index() -> None:
    payload = {"runners": [{"name": "a"}, {"name": "b"}]}
    assert evaluate(parse("$.runners[*].name"), payload) == ["a", "b"]
    assert evaluate(parse("$.runners[1].name"), payload) == ["b"]
    assert evaluate(parse("$.a.b"), {"a": {"b": 1}}) == [1]


def test_mapper_each_scale_and_labels() -> None:
    mapping = compile_mapping(
        {
            "each": "$.runners[*]",
            "labels": [{"name": "runner", "path": "$.name"}],
            "value": {"path": "$.load", "transform": {"kind": "scale", "factor": 0.1}},
        }
    )
    mapped = map_event(
        {"runners": [{"name": "a", "load": 10}, {"name": "b", "load": 20}]},
        mapping,
        emitted_at_ms=0,
    )
    assert [(item.labels["runner"], item.value) for item in mapped.observations] == [
        ("a", 1.0),
        ("b", 2.0),
    ]


def test_event_id_can_include_transition_parts() -> None:
    mapping = compile_mapping(
        {
            "event_id": {
                "path": "$.workflow_job.id",
                "prefix": "gitea-job-",
                "extra": ["$.action", "$.workflow_job.status"],
            },
            "labels": [{"name": "repository", "path": "$.repository.full_name"}],
            "value": {"path": "$.duration_ms"},
        }
    )
    queued = map_event(
        {
            "action": "queued",
            "workflow_job": {"id": 42, "status": "queued"},
            "repository": {"full_name": "a/b"},
            "duration_ms": 10,
        },
        mapping,
        emitted_at_ms=0,
    )
    completed = map_event(
        {
            "action": "completed",
            "workflow_job": {"id": 42, "status": "completed"},
            "repository": {"full_name": "a/b"},
            "duration_ms": 10,
        },
        mapping,
        emitted_at_ms=0,
    )
    assert queued.event_id == "gitea-job-42-queued-queued"
    assert completed.event_id == "gitea-job-42-completed-completed"
    assert queued.event_id != completed.event_id


def test_mapper_timestamp_diff_and_value_map() -> None:
    mapping = compile_mapping(
        {
            "timestamp": {"path": "$.end", "format": "iso8601"},
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {
                "path": "$.end",
                "transform": {
                    "kind": "timestamp_diff",
                    "from": "$.start",
                    "unit": "seconds",
                },
            },
        }
    )
    mapped = map_event(
        {
            "job": "build",
            "start": "2026-12-08T01:00:00Z",
            "end": "2026-12-08T01:02:06Z",
        },
        mapping,
        emitted_at_ms=0,
    )
    assert mapped.observations[0].value == 126.0

    status_mapping = compile_mapping(
        {
            "labels": [{"name": "job", "path": "$.job"}],
            "value": {"path": "$.status", "value_map": {"ok": 1, "bad": 0}},
        }
    )
    mapped = map_event(
        {"job": "build", "status": "bad"}, status_mapping, emitted_at_ms=0
    )
    assert mapped.observations[0].value == 0.0


def test_metric_definition_validation() -> None:
    with pytest.raises(AppError):
        validate_metric_definition(
            name="1bad",
            type_="gauge",
            aggregation="instant",
            window=None,
            buckets=None,
            label_names=[],
        )
    with pytest.raises(AppError):
        validate_metric_definition(
            name="bad_counter",
            type_="counter",
            aggregation="cumulative",
            window=None,
            buckets=None,
            label_names=[],
        )
    with pytest.raises(AppError):
        validate_metric_definition(
            name="no_window",
            type_="gauge",
            aggregation="windowed",
            window=None,
            buckets=None,
            label_names=[],
        )
    with pytest.raises(AppError):
        compile_mapping({"value": {"path": "$.a[*]"}})


def _definition(
    *,
    aggregation: str = "instant",
    window: str | None = None,
    type_: str = "gauge",
) -> DefinitionRuntime:
    return DefinitionRuntime(
        definition_id="m1",
        receiver_id="r1",
        name="test_metric",
        type=type_,
        aggregation=aggregation,
        window=window,
        buckets=None,
        mapping={},
        compiled=None,
        version=1,
        enabled=True,
        expose_last_event=True,
    )


def test_collector_gauge_ordering_and_window_pruning() -> None:
    now = int(time.time() * 1000)
    collector = Collector()
    gauge = _definition()
    first = collector.compute(
        gauge, labels={"job": "a"}, value=10.0, observed_at=now, event_key="e1", now=now
    )
    assert first is not None
    key, series = first
    assert series.created_at == now
    collector.apply(gauge, key, series)

    stale = collector.compute(
        gauge,
        labels={"job": "a"},
        value=99.0,
        observed_at=now - 1000,
        event_key="e0",
        now=now,
    )
    assert stale is None

    windowed = _definition(aggregation="windowed", window="1h")
    old = collector.compute(
        windowed,
        labels={"job": "a"},
        value=5.0,
        observed_at=now - 2 * 3600_000,
        event_key="old",
        now=now,
    )
    assert old is not None
    key, series = old
    collector.apply(windowed, key, series)
    assert series.value == 0.0

    fresh = collector.compute(
        windowed,
        labels={"job": "a"},
        value=7.0,
        observed_at=now - 60_000,
        event_key="fresh",
        now=now,
    )
    assert fresh is not None
    key, series = fresh
    collector.apply(windowed, key, series)
    assert series.value == 7.0
