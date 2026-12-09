"""Metric/label naming and definition validation shared by API and engine."""

from __future__ import annotations

import math
from typing import Any

from app.core.constants import (
    DEFAULT_HISTOGRAM_BUCKETS,
    LABEL_NAME_RE,
    MAX_HISTOGRAM_BUCKETS,
    MAX_LABEL_COUNT,
    METRIC_NAME_RE,
    RESERVED_HISTOGRAM_SUFFIXES,
    RESERVED_LABEL_NAMES,
    RESERVED_METRIC_PREFIXES,
)
from app.core.errors import validation_failed

AGGREGATION_BY_TYPE: dict[str, set[str]] = {
    "gauge": {"instant", "windowed"},
    "counter": {"cumulative"},
    "histogram": {"cumulative"},
}
ALLOWED_WINDOWS = {"1h", "24h", "7d"}


def validate_metric_name(name: str) -> None:
    if not METRIC_NAME_RE.match(name):
        raise validation_failed(
            f"invalid metric name '{name}'",
            [{"path": "name", "reason": "must match [a-zA-Z_][a-zA-Z0-9_]*"}],
        )
    for prefix in RESERVED_METRIC_PREFIXES:
        if name.startswith(prefix):
            raise validation_failed(
                f"metric name '{name}' uses reserved prefix '{prefix}'",
                [{"path": "name", "reason": f"reserved prefix {prefix}"}],
            )


def validate_label_name(name: str) -> None:
    if not LABEL_NAME_RE.match(name):
        raise validation_failed(
            f"invalid label name '{name}'",
            [{"path": "labels", "reason": "must match [a-zA-Z_][a-zA-Z0-9_]*"}],
        )
    if name in RESERVED_LABEL_NAMES:
        raise validation_failed(
            f"label name '{name}' is reserved",
            [{"path": "labels", "reason": f"reserved label {name}"}],
        )


def validate_buckets(buckets: list[float] | None) -> list[float]:
    if not buckets:
        return list(DEFAULT_HISTOGRAM_BUCKETS)
    if len(buckets) > MAX_HISTOGRAM_BUCKETS:
        raise validation_failed(
            "too many histogram buckets",
            [{"path": "buckets", "reason": f"at most {MAX_HISTOGRAM_BUCKETS}"}],
        )
    previous = 0.0
    for index, bound in enumerate(buckets):
        if not isinstance(bound, (int, float)) or not math.isfinite(bound) or bound <= 0:
            raise validation_failed(
                "histogram bucket bounds must be finite and positive",
                [{"path": f"buckets[{index}]", "reason": "not a positive finite number"}],
            )
        if bound <= previous:
            raise validation_failed(
                "histogram bucket bounds must be strictly increasing",
                [{"path": f"buckets[{index}]", "reason": "not greater than previous bound"}],
            )
        previous = float(bound)
    return [float(bound) for bound in buckets]


def validate_metric_definition(
    *,
    name: str,
    type_: str,
    aggregation: str,
    window: str | None,
    buckets: list[float] | None,
    label_names: list[str],
) -> list[float]:
    """Validate the non-DB parts of a metric definition.

    Returns the normalized bucket list (empty for non-histogram metrics).
    """
    validate_metric_name(name)

    if type_ not in AGGREGATION_BY_TYPE:
        raise validation_failed(
            f"unsupported metric type '{type_}'",
            [{"path": "type", "reason": "must be gauge, counter or histogram"}],
        )
    if aggregation not in AGGREGATION_BY_TYPE[type_]:
        allowed = ", ".join(sorted(AGGREGATION_BY_TYPE[type_]))
        raise validation_failed(
            f"aggregation '{aggregation}' is not valid for type '{type_}'",
            [{"path": "aggregation", "reason": f"allowed: {allowed}"}],
        )

    if type_ == "counter" and not name.endswith("_total"):
        raise validation_failed(
            "counter metric names must end with '_total'",
            [{"path": "name", "reason": "missing _total suffix"}],
        )
    if type_ == "histogram" and name.endswith(RESERVED_HISTOGRAM_SUFFIXES):
        raise validation_failed(
            "histogram metric names must not use generated suffixes",
            [{"path": "name", "reason": "suffix reserved by histogram output"}],
        )

    if aggregation == "windowed":
        if window not in ALLOWED_WINDOWS:
            raise validation_failed(
                "windowed metrics need window in 1h, 24h or 7d",
                [{"path": "window", "reason": "invalid or missing window"}],
            )
    elif window is not None:
        raise validation_failed(
            "window is only valid for windowed aggregation",
            [{"path": "window", "reason": "must be null for this aggregation"}],
        )

    if len(label_names) > MAX_LABEL_COUNT:
        raise validation_failed(
            f"too many labels ({len(label_names)})",
            [{"path": "mapping_config.labels", "reason": f"at most {MAX_LABEL_COUNT}"}],
        )
    seen: set[str] = set()
    for label_name in label_names:
        validate_label_name(label_name)
        if label_name in seen:
            raise validation_failed(
                f"duplicate label name '{label_name}'",
                [{"path": "mapping_config.labels", "reason": "duplicate label"}],
            )
        seen.add(label_name)

    if type_ == "histogram":
        return validate_buckets(buckets)
    return []


def label_name_set(mapping_config: dict[str, Any]) -> frozenset[str]:
    return frozenset(label["name"] for label in mapping_config.get("labels", []))


def validate_definition_payload(payload: dict[str, Any]) -> list[float]:
    """Validate the API shape of a metric definition and return its buckets."""
    mapping = payload.get("mapping") or {}
    label_names = [str(label.get("name", "")) for label in mapping.get("labels", [])]
    return validate_metric_definition(
        name=str(payload.get("name", "")),
        type_=str(payload.get("type", "")),
        aggregation=str(payload.get("aggregation", "")),
        window=payload.get("window"),
        buckets=payload.get("buckets"),
        label_names=label_names,
    )


def ensure_event_time(observed_at: int, now: int) -> None:
    from app.core.constants import MAX_EVENT_FUTURE_MS, MIN_EVENT_TIME_MS

    if observed_at < MIN_EVENT_TIME_MS:
        raise validation_failed(
            "event timestamp is before 2000-01-01",
            [{"path": "timestamp", "reason": "too old"}],
        )
    if observed_at > now + MAX_EVENT_FUTURE_MS:
        raise validation_failed(
            "event timestamp is more than 24 hours in the future",
            [{"path": "timestamp", "reason": "too far in the future"}],
        )


def ensure_depth(value: Any, limit: int) -> None:
    """Reject nested payloads deeper than ``limit`` (iterative to avoid recursion)."""
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            raise validation_failed(
                "payload nesting is too deep",
                [{"path": "$", "reason": f"maximum depth is {limit}"}],
            )
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)
