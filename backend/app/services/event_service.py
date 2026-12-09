"""Ingest pipeline: validate, map, deduplicate, journal and update state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import MAX_OBSERVATIONS_PER_EVENT
from app.core.errors import AppError, conflict, not_found, validation_failed
from app.core.validation import ensure_event_time
from app.engine.mapper.mapper import MappingError, map_event
from app.engine.state.runtime import ReceiverRuntime, labels_hash, now_ms
from app.storage.models import EventJournal, EventObservation, MetricState, Receiver


@dataclass
class IngestResult:
    status: str  # accepted | duplicate
    event_key: str
    event_timestamp: int
    observations: int


def ensure_series_capacity(
    state,
    observations: list[tuple[Any, dict[str, str]]],
) -> None:
    """Reject an event only when it would create series beyond the limits.

    Existing series keep updating even after a metric reaches its limit, which
    prevents one bad label value from freezing a whole metric.
    """
    per_metric: dict[str, set[str]] = {}
    new_series = 0
    for definition, labels in observations:
        key = labels_hash(labels)
        existing = state.collector.series.get(definition.definition_id, {})
        if key in existing:
            continue
        keys = per_metric.setdefault(definition.definition_id, set())
        if key not in keys:
            keys.add(key)
            new_series += 1

    limit = state.settings.max_series_per_metric
    for definition_id, keys in per_metric.items():
        existing = len(state.collector.series.get(definition_id, {}))
        if existing + len(keys) > limit:
            raise AppError(
                "cardinality_exceeded",
                f"metric exceeds the {limit} series limit",
                status_code=422,
                details=[{"path": "$", "reason": "cardinality limit reached"}],
            )

    total = sum(len(items) for items in state.collector.series.values())
    if total + new_series > state.settings.max_series_global:
        raise AppError(
            "cardinality_exceeded",
            f"hub exceeds the {state.settings.max_series_global} series limit",
            status_code=422,
            details=[{"path": "$", "reason": "global cardinality limit reached"}],
        )


def canonical_payload(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


async def _find_duplicate(
    session: AsyncSession, receiver_id: str, event_key: str
) -> EventJournal | None:
    return (
        await session.execute(
            select(EventJournal).where(
                EventJournal.receiver_id == receiver_id,
                EventJournal.event_key == event_key,
            )
        )
    ).scalar_one_or_none()


async def _upsert_state(
    session: AsyncSession,
    *,
    definition_id: str,
    key: str,
    labels: dict[str, str],
    value: float | None,
    bucket_counts: list[int] | None,
    hist_sum: float | None,
    hist_count: int | None,
    last_event_ts: int | None,
    last_event_key: str | None,
    version: int,
    now: int,
    created_at: int | None = None,
) -> None:
    row = await session.get(MetricState, (definition_id, key))
    if row is None:
        row = MetricState(
            metric_id=definition_id,
            label_hash=key,
            labels=labels,
            created_at=created_at or now,
            updated_at=now,
            metric_version=version,
        )
        session.add(row)
    row.labels = labels
    row.value = value
    row.bucket_counts = bucket_counts
    row.hist_sum = hist_sum
    row.hist_count = hist_count
    row.last_event_ts = last_event_ts
    row.last_event_key = last_event_key
    row.metric_version = version
    row.updated_at = now


async def ingest(
    state,
    receiver: ReceiverRuntime,
    payload: dict[str, Any],
    raw_body: bytes,
) -> IngestResult:
    if not receiver.enabled:
        raise AppError("receiver_disabled", "receiver is disabled", status_code=503)
    if not isinstance(payload, dict):
        raise validation_failed(
            "payload must be a JSON object", [{"path": "$", "reason": "object expected"}]
        )

    definitions = [
        definition
        for definition in state.registry.definitions_by_id.values()
        if definition.receiver_id == receiver.receiver_id and definition.enabled
    ]
    if not definitions:
        raise not_found("no enabled metric definition for this receiver")

    now = now_ms()
    if not receiver.allow_event(now):
        raise AppError("rate_limited", "receiver rate limit exceeded", status_code=429)

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    mapped = []
    for definition in definitions:
        try:
            mapped.append(
                (
                    definition,
                    map_event(
                        payload,
                        definition.compiled,
                        emitted_at_ms=now,
                        mapping_version=definition.version,
                    ),
                )
            )
        except (MappingError, ValueError) as exc:
            raise validation_failed(
                f"event does not match metric {definition.name!r}: {exc}"
            ) from exc

    event_id = next((item.event_id for _, item in mapped if item.event_id), None)
    event_timestamp = next(
        (item.event_timestamp_ms for _, item in mapped if item.event_timestamp_ms is not None),
        now,
    )
    ensure_event_time(event_timestamp, now)
    event_key = event_id or hashlib.sha256(canonical_payload(payload)).hexdigest()[:32]
    if len(event_key) > 256:
        raise validation_failed("event key is too long")

    total_observations = sum(len(item.observations) for _, item in mapped)
    if total_observations > MAX_OBSERVATIONS_PER_EVENT:
        raise validation_failed(
            f"event produces more than {MAX_OBSERVATIONS_PER_EVENT} observations",
            [{"path": "$", "reason": "too many observations"}],
        )

    async with receiver.lock:
        async with state.db.session() as session:
            duplicate = await _find_duplicate(session, receiver.receiver_id, event_key)
            if duplicate is not None:
                if duplicate.payload_hash == payload_hash:
                    state.collector.record_ingest(receiver.slug, "duplicate")
                    return IngestResult(
                        status="duplicate",
                        event_key=event_key,
                        event_timestamp=duplicate.event_timestamp,
                        observations=0,
                    )
                raise conflict(
                    "idempotency_conflict",
                    "event key already exists with a different payload",
                )

            ensure_series_capacity(
                state,
                [
                    (definition, observation.labels)
                    for definition, item in mapped
                    for observation in item.observations
                ],
            )

            journal = EventJournal(
                receiver_id=receiver.receiver_id,
                event_key=event_key,
                payload_hash=payload_hash,
                event_timestamp=event_timestamp,
                received_at=now,
                payload=payload,
                mapping_version=definitions[0].version,
                status="accepted",
                processed_at=now,
                created_at=now,
            )
            session.add(journal)
            await session.flush()

            applied = []
            for definition, item in mapped:
                for observation in item.observations:
                    key = labels_hash(observation.labels)
                    computed = state.collector.compute(
                        definition,
                        labels=observation.labels,
                        value=observation.value,
                        observed_at=event_timestamp,
                        event_key=event_key,
                        now=now,
                    )
                    if computed is not None:
                        key, series = computed
                        await _upsert_state(
                            session,
                            definition_id=definition.definition_id,
                            key=key,
                            labels=series.labels,
                            value=series.value,
                            bucket_counts=series.bucket_counts,
                            hist_sum=series.hist_sum,
                            hist_count=series.hist_count,
                            last_event_ts=series.last_event_ts,
                            last_event_key=series.last_event_key,
                            version=definition.version,
                            now=now,
                            created_at=series.created_at,
                        )
                        applied.append((definition, key, series))

                    session.add(
                        EventObservation(
                            event_journal_id=journal.id,
                            source_type=receiver.source_type,
                            receiver_id=receiver.receiver_id,
                            metric_id=definition.definition_id,
                            metric_version=definition.version,
                            label_hash=key,
                            labels=observation.labels,
                            value=observation.value,
                            observed_at=event_timestamp,
                            created_at=now,
                        )
                    )

            if now - receiver.last_token_used_at >= 60_000:
                await session.execute(
                    update(Receiver)
                    .where(Receiver.id == receiver.receiver_id)
                    .values(token_last_used_at=now)
                )
                receiver.last_token_used_at = now

            await session.commit()

        for definition, key, series in applied:
            state.collector.apply(definition, key, series)
        receiver.last_event_at = event_timestamp
        receiver.last_event_key = event_key
        state.collector.record_ingest(receiver.slug, "accepted")

    return IngestResult(
        status="accepted",
        event_key=event_key,
        event_timestamp=event_timestamp,
        observations=total_observations,
    )
