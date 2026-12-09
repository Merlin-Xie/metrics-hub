"""Pull source: fetch one JSON payload and apply every mapped definition."""

from __future__ import annotations

import logging

from app.core.errors import AppError
from app.engine.mapper.mapper import MappingError, map_event
from app.engine.sources.outbound import fetch_json
from app.engine.sources.types import SourceError
from app.engine.state.runtime import labels_hash, now_ms
from app.services.event_service import _upsert_state, ensure_series_capacity
from app.services.source_common import record_source_error
from app.storage.models import EventObservation

log = logging.getLogger(__name__)


async def pull_once(state, receiver) -> dict:
    config = receiver.source_config or {}
    url = config.get("url")
    if not url:
        return {"status": "error", "detail": "source_config.url is missing"}

    try:
        payload = await fetch_json(
            url,
            timeout_seconds=float(config.get("timeout_seconds", 5)),
            max_response_bytes=int(config.get("max_response_bytes", 262144)),
        )
    except SourceError as exc:
        await record_source_error(
            state, receiver, code=exc.code, detail=exc.detail, payload=None
        )
        state.collector.record_ingest(receiver.slug, "error")
        return {"status": "error", "code": exc.code, "detail": exc.detail}

    now = now_ms()
    definitions = [
        item
        for item in state.registry.definitions_by_id.values()
        if item.receiver_id == receiver.receiver_id and item.enabled
    ]
    if not definitions:
        return {"status": "skipped", "detail": "no enabled metric definitions"}

    mapped: list[tuple[object, list]] = []
    for definition in definitions:
        try:
            item = map_event(
                payload,
                definition.compiled,
                emitted_at_ms=now,
                mapping_version=definition.version,
            )
        except MappingError as exc:
            await record_source_error(
                state,
                receiver,
                code="mapping_error",
                detail=f"{definition.name}: {exc}",
                payload=payload,
            )
            state.collector.record_ingest(receiver.slug, "error")
            continue
        mapped.append((definition, item.observations))

    if not mapped:
        state.collector.record_ingest(receiver.slug, "error")
        return {"status": "error", "code": "mapping_error", "detail": "no definition accepted the payload"}

    try:
        ensure_series_capacity(
            state,
            [
                (definition, observation.labels)
                for definition, observations in mapped
                for observation in observations
            ],
        )
    except AppError as exc:
        await record_source_error(
            state, receiver, code=exc.code, detail=exc.message, payload=payload
        )
        state.collector.record_ingest(receiver.slug, "error")
        return {"status": "error", "code": exc.code, "detail": exc.message}

    accepted = 0
    counter = 0
    computed_rows = []
    try:
        async with state.db.session() as session:
            for definition, observations in mapped:
                for observation in observations:
                    counter += 1
                    computed = state.collector.compute(
                        definition,
                        labels=observation.labels,
                        value=observation.value,
                        observed_at=now,
                        event_key=f"pull:{now}:{counter}",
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
                        computed_rows.append((definition, key, series))
                        accepted += 1
                    session.add(
                        EventObservation(
                            event_journal_id=None,
                            source_type="pull",
                            receiver_id=receiver.receiver_id,
                            metric_id=definition.definition_id,
                            metric_version=definition.version,
                            label_hash=labels_hash(observation.labels),
                            labels=observation.labels,
                            value=observation.value,
                            observed_at=now,
                            created_at=now,
                        )
                    )
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - scheduler must not crash
        log.exception("pull persistence failed for %s", receiver.slug)
        await record_source_error(
            state, receiver, code="storage_error", detail=str(exc), payload=None
        )
        state.collector.record_ingest(receiver.slug, "error")
        return {"status": "error", "code": "storage_error", "detail": str(exc)}

    for definition, key, series in computed_rows:
        state.collector.apply(definition, key, series)

    receiver.last_event_at = now
    state.pull_last_success[receiver.slug] = now
    state.collector.record_ingest(receiver.slug, "accepted" if accepted else "ignored")
    return {
        "status": "ok",
        "observations": counter,
        "accepted": accepted,
        "definitions": len(mapped),
    }
