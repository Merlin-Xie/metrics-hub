"""In-memory metric state and Prometheus text rendering.

The collector is the only component that serves ``/metrics``: the read path
never touches SQLite.  Every mutation is first committed to the database by
the event service, then applied here.
"""

from __future__ import annotations

import bisect
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import WINDOW_MS
from app.engine.state.runtime import DefinitionRuntime, Registry, labels_hash, now_ms
from app.storage.models import EventObservation, MetricState


@dataclass
class Series:
    labels: dict[str, str]
    value: float | None = None
    last_event_ts: int | None = None
    last_event_key: str | None = None
    bucket_counts: list[int] | None = None
    hist_sum: float | None = None
    hist_count: int | None = None
    window_observations: deque[tuple[int, float]] = field(default_factory=deque)
    created_at: int | None = None
    updated_at: int = 0


def _copy(series: Series) -> Series:
    return Series(
        labels=dict(series.labels),
        value=series.value,
        last_event_ts=series.last_event_ts,
        last_event_key=series.last_event_key,
        bucket_counts=list(series.bucket_counts) if series.bucket_counts is not None else None,
        hist_sum=series.hist_sum,
        hist_count=series.hist_count,
        window_observations=deque(series.window_observations),
        created_at=series.created_at,
        updated_at=series.updated_at,
    )


def _aggregate(aggregation: str, observations: Iterable[tuple[int, float]]) -> float:
    values = [value for _, value in observations]
    if not values:
        return 0.0
    if aggregation == "max":
        return max(values)
    if aggregation == "min":
        return min(values)
    if aggregation == "avg":
        return sum(values) / len(values)
    if aggregation == "last":
        return values[-1]
    return sum(values)


class Collector:
    def __init__(self) -> None:
        self.series: dict[str, dict[str, Series]] = {}
        self.receiver_last_event: dict[str, int] = {}
        self.ingest_counts: dict[tuple[str, str], int] = {}

    def record_ingest(self, receiver: str, result: str) -> None:
        key = (receiver, result)
        self.ingest_counts[key] = self.ingest_counts.get(key, 0) + 1

    # ------------------------------------------------------------------ load

    async def rebuild(self, session: AsyncSession, registry: Registry) -> None:
        self.series = {definition_id: {} for definition_id in registry.definitions_by_id}
        self.receiver_last_event = {}

        rows = (await session.execute(select(MetricState))).scalars().all()
        for row in rows:
            if row.metric_id not in self.series:
                continue
            self.series[row.metric_id][row.label_hash] = Series(
                labels=dict(row.labels or {}),
                value=row.value,
                last_event_ts=row.last_event_ts,
                last_event_key=row.last_event_key,
                bucket_counts=list(row.bucket_counts) if row.bucket_counts is not None else None,
                hist_sum=row.hist_sum,
                hist_count=row.hist_count,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )

        now = now_ms()
        for definition in registry.definitions_by_id.values():
            if not definition.window:
                continue
            since = now - WINDOW_MS[definition.window]
            observations = (
                await session.execute(
                    select(EventObservation).where(
                        EventObservation.metric_id == definition.definition_id,
                        EventObservation.observed_at >= since,
                    )
                )
            ).scalars()
            for observation in observations:
                bucket = self.series.setdefault(definition.definition_id, {})
                key = observation.label_hash
                series = bucket.get(key)
                if series is None:
                    series = Series(labels=dict(observation.labels or {}))
                    bucket[key] = series
                series.window_observations.append((observation.observed_at, observation.value))
            for series in self.series[definition.definition_id].values():
                series.value = _aggregate(definition.aggregation, series.window_observations)

    # ------------------------------------------------------------------ read

    def get(self, metric_id: str, key: str) -> Series | None:
        return self.series.get(metric_id, {}).get(key)

    def all_series(self, metric_id: str) -> list[Series]:
        return list(self.series.get(metric_id, {}).values())

    # --------------------------------------------------------------- compute

    def compute(
        self,
        definition: DefinitionRuntime,
        *,
        labels: dict[str, str],
        value: float,
        observed_at: int,
        event_key: str,
        now: int,
    ) -> tuple[str, Series] | None:
        """Return ``(label_hash, new_series)`` or ``None`` when the write is a no-op."""
        key = labels_hash(labels)
        current = self.get(definition.definition_id, key)
        if current is None:
            current = Series(labels=labels)

        if definition.window:
            series = _copy(current)
            series.window_observations.append((observed_at, value))
            cutoff = now - WINDOW_MS[definition.window]
            while series.window_observations and series.window_observations[0][0] < cutoff:
                series.window_observations.popleft()
            series.value = _aggregate(definition.aggregation, series.window_observations)
            series.created_at = current.created_at or observed_at
            if current.last_event_ts is None or observed_at >= current.last_event_ts:
                series.last_event_ts = observed_at
                series.last_event_key = event_key
            series.updated_at = now
            return key, series

        if definition.type == "gauge" or definition.type == "cancel":
            if current.last_event_ts is not None:
                if observed_at < current.last_event_ts:
                    return None
                if observed_at == current.last_event_ts and current.last_event_key is not None:
                    if event_key <= current.last_event_key:
                        return None
            series = _copy(current)
            series.created_at = current.created_at or observed_at
            series.value = value
            series.last_event_ts = observed_at
            series.last_event_key = event_key
            series.updated_at = now
            return key, series

        if definition.type == "counter":
            series = _copy(current)
            series.created_at = current.created_at or observed_at
            series.value = (current.value or 0.0) + value
            if current.last_event_ts is None or observed_at >= current.last_event_ts:
                series.last_event_ts = observed_at
                series.last_event_key = event_key
            series.updated_at = now
            return key, series

        if definition.type == "histogram":
            buckets = definition.buckets or ()
            counts = list(current.bucket_counts or [0] * (len(buckets) + 1))
            if len(counts) != len(buckets) + 1:
                counts = [0] * (len(buckets) + 1)
            index = bisect.bisect_left(list(buckets), value)
            counts[index] += 1
            series = _copy(current)
            series.created_at = current.created_at or observed_at
            series.bucket_counts = counts
            series.hist_sum = (current.hist_sum or 0.0) + value
            series.hist_count = (current.hist_count or 0) + 1
            series.value = series.hist_sum
            if current.last_event_ts is None or observed_at >= current.last_event_ts:
                series.last_event_ts = observed_at
                series.last_event_key = event_key
            series.updated_at = now
            return key, series

        return None

    def apply(self, definition: DefinitionRuntime, key: str, series: Series) -> None:
        self.series.setdefault(definition.definition_id, {})[key] = series
        if series.last_event_ts is not None:
            previous = self.receiver_last_event.get(definition.receiver_id, 0)
            self.receiver_last_event[definition.receiver_id] = max(previous, series.last_event_ts)

    def drop_definition(self, metric_id: str) -> None:
        self.series.pop(metric_id, None)

    def prune(self, definition: DefinitionRuntime, now: int) -> None:
        """Drop expired window observations and recompute the value."""
        if not definition.window:
            return
        cutoff = now - WINDOW_MS[definition.window]
        for series in self.series.get(definition.definition_id, {}).values():
            changed = False
            while series.window_observations and series.window_observations[0][0] < cutoff:
                series.window_observations.popleft()
                changed = True
            if changed:
                series.value = _aggregate(definition.aggregation, series.window_observations)

    # ----------------------------------------------------------------- render

    def render(
        self,
        registry: Registry,
        settings: Any | None = None,
        backup: dict | None = None,
    ) -> str:
        lines: list[str] = []
        if settings is not None:
            lines.append("# HELP metrics_hub_build_info Build information")
            lines.append("# TYPE metrics_hub_build_info gauge")
            lines.append(
                'metrics_hub_build_info{version="'
                + _escape(settings.version)
                + '",revision="'
                + _escape(settings.revision)
                + '"} 1'
            )
            lines.append("# HELP metrics_hub_up Process liveness")
            lines.append("# TYPE metrics_hub_up gauge")
            lines.append("metrics_hub_up 1")
            if backup and backup.get("finished_at_ms") and not backup.get("error"):
                lines.append(
                    "# HELP metrics_hub_backup_last_success_timestamp_seconds "
                    "Unix time of the last successful backup"
                )
                lines.append("# TYPE metrics_hub_backup_last_success_timestamp_seconds gauge")
                lines.append(
                    "metrics_hub_backup_last_success_timestamp_seconds "
                    f"{_format(backup['finished_at_ms'] / 1000.0)}"
                )
                lines.append(
                    "# HELP metrics_hub_backup_last_duration_seconds Duration of the last backup"
                )
                lines.append("# TYPE metrics_hub_backup_last_duration_seconds gauge")
                lines.append(
                    "metrics_hub_backup_last_duration_seconds "
                    f"{_format(float(backup.get('duration_seconds') or 0.0))}"
                )

        for definition in sorted(registry.definitions_by_id.values(), key=lambda d: d.name):
            if not definition.enabled:
                continue
            receiver = registry.receivers_by_id.get(definition.receiver_id)
            if receiver is None or not receiver.enabled:
                continue
            series_list = self.series.get(definition.definition_id, {})
            if not series_list:
                continue
            lines.append(f"# HELP {definition.name} ingested from Merlin metrics hub")
            lines.append(f"# TYPE {definition.name} {definition.type}")
            for series in series_list.values():
                lines.extend(self._render_series(definition, series))
            last_event = max(
                (item.last_event_ts for item in series_list.values() if item.last_event_ts),
                default=None,
            )
            if last_event is not None:
                lines.append(
                    "metrics_hub_last_event_timestamp_seconds"
                    + _labels(
                        {"receiver": receiver.slug, "metric": definition.name}
                    )
                    + f" {_format(last_event / 1000.0)}"
                )

        lines.append("# HELP metrics_hub_ingest_total Accepted ingest events")
        lines.append("# TYPE metrics_hub_ingest_total counter")
        for (receiver, result), count in sorted(self.ingest_counts.items()):
            lines.append(
                "metrics_hub_ingest_total"
                + _labels({"receiver": receiver, "result": result})
                + f" {count}"
            )

        lines.append("# HELP metrics_hub_series Number of series per metric")
        lines.append("# TYPE metrics_hub_series gauge")
        for definition in sorted(registry.definitions_by_id.values(), key=lambda d: d.name):
            if not definition.enabled:
                continue
            receiver = registry.receivers_by_id.get(definition.receiver_id)
            if receiver is None or not receiver.enabled:
                continue
            lines.append(
                "metrics_hub_series"
                + _labels({"metric": definition.name})
                + f" {len(self.series.get(definition.definition_id, {}))}"
            )
        return "\n".join(lines) + ("\n" if lines else "")

    def _render_series(self, definition: DefinitionRuntime, series: Series) -> list[str]:
        if definition.type == "histogram":
            buckets = definition.buckets or ()
            counts = series.bucket_counts or [0] * (len(buckets) + 1)
            lines: list[str] = []
            cumulative = 0
            for index, bound in enumerate(buckets):
                cumulative += counts[index]
                lines.append(
                    f"{definition.name}_bucket{_labels(series.labels, le=_format(bound))} {cumulative}"
                )
            cumulative += counts[-1]
            lines.append(
                f"{definition.name}_bucket{_labels(series.labels, le='+Inf')} {cumulative}"
            )
            lines.append(f"{definition.name}_sum{_labels(series.labels)} {_format(series.hist_sum or 0.0)}")
            lines.append(f"{definition.name}_count{_labels(series.labels)} {series.hist_count or 0}")
            lines.extend(self._render_created(definition, series))
            return lines
        value = series.value
        if value is None:
            return []
        lines = [f"{definition.name}{_labels(series.labels)} {_format(value)}"]
        lines.extend(self._render_created(definition, series))
        return lines

    def _render_created(self, definition: DefinitionRuntime, series: Series) -> list[str]:
        if series.created_at is None:
            return []
        name = definition.name
        if definition.type == "counter" and name.endswith("_total"):
            name = name[: -len("_total")]
        return [f"{name}_created{_labels(series.labels)} {_format(series.created_at / 1000.0)}"]


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _labels(labels: dict[str, str], **extra: str) -> str:
    merged = dict(labels)
    merged.update(extra)
    if not merged:
        return ""
    body = ",".join(f'{key}="{_escape(merged[key])}"' for key in sorted(merged))
    return "{" + body + "}"


def _format(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return repr(float(value))
