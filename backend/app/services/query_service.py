"""Read queries and background rebuild jobs."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlalchemy import delete, select

from app.engine.state.runtime import DefinitionRuntime, now_ms
from app.storage.models import EventObservation, MetricState


def query_series(
    state,
    metric_name: str,
    *,
    labels: dict[str, str] | None = None,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    definitions = [
        item
        for item in state.registry.definitions_by_id.values()
        if item.name == metric_name
    ]
    if not definitions:
        return {"metric": metric_name, "series": [], "missing": True}

    samples = []
    for definition in definitions:
        for series in state.collector.all_series(definition.definition_id):
            if labels and any(series.labels.get(key) != value for key, value in labels.items()):
                continue
            if series.value is None:
                continue
            timestamp = series.last_event_ts or now_ms()
            if start is not None and timestamp < start:
                continue
            if end is not None and timestamp > end:
                continue
            samples.append({"labels": series.labels, "value": series.value, "timestamp": timestamp})
    return {"metric": metric_name, "type": definitions[0].type, "series": samples}


async def _rebuild_definition(state, definition: DefinitionRuntime) -> dict[str, Any]:
    async with state.db.session() as session:
        observations = (
            await session.execute(
                select(EventObservation)
                .where(EventObservation.metric_id == definition.definition_id)
                .order_by(EventObservation.observed_at, EventObservation.id)
            )
        ).scalars().all()
        await session.execute(
            delete(MetricState).where(MetricState.metric_id == definition.definition_id)
        )
        collector = state.collector
        collector.drop_definition(definition.definition_id)
        now = now_ms()
        applied = 0
        final_series: dict[str, Any] = {}
        for observation in observations:
            computed = collector.compute(
                definition,
                labels=dict(observation.labels or {}),
                value=observation.value,
                observed_at=observation.observed_at,
                event_key=observation.id,
                now=now,
            )
            if computed is None:
                continue
            key, series = computed
            final_series[key] = series
            collector.apply(definition, key, series)
            applied += 1
        for key, series in final_series.items():
            session.add(
                MetricState(
                    metric_id=definition.definition_id,
                    label_hash=key,
                    labels=series.labels,
                    value=series.value,
                    bucket_counts=series.bucket_counts,
                    hist_sum=series.hist_sum,
                    hist_count=series.hist_count,
                    created_at=now,
                    last_event_ts=series.last_event_ts,
                    last_event_key=series.last_event_key,
                    metric_version=definition.version,
                    updated_at=now,
                )
            )
        await session.commit()
    return {"metric": definition.name, "observations": len(observations), "applied": applied}


async def start_rebuild(state, metric_name: str | None) -> dict[str, Any]:
    targets = [
        definition
        for definition in state.registry.definitions_by_id.values()
        if metric_name is None or definition.name == metric_name
    ]
    if not targets:
        return {"error": "metric not found"}
    job_id = str(uuid.uuid4())
    job: dict[str, Any] = {
        "id": job_id,
        "status": "running",
        "metric": metric_name,
        "started_at": now_ms(),
        "finished_at": None,
        "results": [],
        "error": None,
    }
    state.rebuild_jobs[job_id] = job
    task = asyncio.create_task(_run_rebuild(state, job, targets))
    state.rebuild_jobs[job_id]["task"] = task
    return job


async def _run_rebuild(state, job: dict[str, Any], targets: list[DefinitionRuntime]) -> None:
    try:
        for definition in targets:
            job["results"].append(await _rebuild_definition(state, definition))
        job["status"] = "completed"
    except Exception as exc:  # noqa: BLE001 - surface the failure in the job record
        job["status"] = "failed"
        job["error"] = str(exc)
    finally:
        job["finished_at"] = now_ms()
