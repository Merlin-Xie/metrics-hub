"""Mapping preview helpers shared by the UI and tests.

Nothing here writes to the database or mutates the collector.  Both the
``/metrics/preview`` endpoint and the receiver test endpoint use the exact
runtime mapper so a preview cannot drift from production behaviour.
"""

from __future__ import annotations

import bisect
from typing import Any

from app.engine.mapper.mapper import map_event
from app.engine.mapper.validator import compile_mapping
from app.engine.state.runtime import now_ms


def _labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    body = ",".join(f'{key}="{_escape(value)}"' for key, value in sorted(labels.items()))
    return "{" + body + "}"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(float(value))


def preview_mapping(
    mapping: dict[str, Any],
    sample_payload: Any,
    *,
    name: str = "preview_metric",
    type: str = "gauge",
    buckets: list[float] | None = None,
) -> dict[str, Any]:
    compiled = compile_mapping(mapping)
    mapped = map_event(sample_payload, compiled, emitted_at_ms=now_ms())

    observations = [
        {"labels": observation.labels, "value": observation.value}
        for observation in mapped.observations
    ]
    lines: list[str] = []
    if type == "histogram":
        bounds = sorted(buckets or [])
        for observation in mapped.observations:
            counts = [0] * (len(bounds) + 1)
            counts[bisect.bisect_left(bounds, observation.value)] += 1
            cumulative = 0
            for index, bound in enumerate(bounds):
                cumulative += counts[index]
                lines.append(
                    f"{name}_bucket{_labels({**observation.labels, 'le': _format(bound)})} {cumulative}"
                )
            cumulative += counts[-1]
            lines.append(
                f"{name}_bucket{_labels({**observation.labels, 'le': '+Inf'})} {cumulative}"
            )
            lines.append(f"{name}_sum{_labels(observation.labels)} {_format(observation.value)}")
            lines.append(f"{name}_count{_labels(observation.labels)} 1")
    else:
        for observation in mapped.observations:
            lines.append(
                f"{name}{_labels(observation.labels)} {_format(observation.value)}"
            )

    return {
        "event_id": mapped.event_id,
        "event_timestamp": mapped.event_timestamp_ms,
        "observations": observations,
        "prometheus": "\n".join(lines),
    }
