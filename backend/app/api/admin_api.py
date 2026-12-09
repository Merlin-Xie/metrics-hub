"""Admin/management HTTP API."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from app.api.deps import hub, require_admin
from app.core.errors import internal_error, not_found, validation_failed
from app.engine.mapper.mapper import MappingError
from app.engine.state.runtime import ReceiverRuntime
from app.schemas.admin import MetricCreate, MetricUpdate, ReceiverCreate, ReceiverUpdate
from app.services import (
    audit_service,
    backup_service,
    metric_service,
    probe_service,
    preview_service,
    pull_service,
    query_service,
    receiver_service,
)
from app.storage.models import AdminAudit, EventJournal, EventObservation, MetricDefinition, Receiver

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])
log = logging.getLogger(__name__)


def receiver_json(request: Request, row: Receiver) -> dict[str, Any]:
    state = request.app.state.hub
    runtime: ReceiverRuntime | None = state.registry.receivers_by_id.get(row.id)
    definitions = [
        definition
        for definition in state.registry.definitions_by_id.values()
        if definition.receiver_id == row.id
    ]
    probe = state.probe_results.get(row.id)
    return {
        "id": row.id,
        "slug": row.slug,
        "name": row.name,
        "description": row.description,
        "source_type": row.source_type,
        "enabled": bool(row.enabled),
        "auth_type": row.auth_type,
        "token_prefix": row.token_prefix,
        "token_created_at": row.token_created_at,
        "token_last_used_at": row.token_last_used_at,
        "previous_token_expires_at": row.previous_token_expires_at,
        "content_type": row.content_type,
        "source_config": row.source_config,
        "probe": (
            {
                "success": probe.success,
                "duration_seconds": probe.duration_seconds,
                "status_code": probe.status_code,
                "last_check_at": probe.last_check_at,
                "last_error": probe.last_error,
            }
            if probe is not None
            else None
        ),
        "last_event_at": runtime.last_event_at if runtime else None,
        "definition_count": len(definitions),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "ingest_url": f"/ingest/{row.slug}",
        "ingest_absolute_url": (
            f"{state.settings.ingest_base_url}/ingest/{row.slug}"
            if state.settings.ingest_base_url
            else None
        ),
    }


def definition_json(definition: MetricDefinition) -> dict[str, Any]:
    return {
        "id": definition.id,
        "receiver_id": definition.receiver_id,
        "name": definition.name,
        "help": definition.help,
        "type": definition.type,
        "aggregation": definition.aggregation,
        "window": definition.window,
        "buckets": definition.buckets,
        "mapping": definition.mapping_config,
        "expose_last_event": bool(definition.expose_last_event),
        "enabled": bool(definition.enabled),
        "version": definition.version,
        "created_at": definition.created_at,
        "updated_at": definition.updated_at,
    }


@router.get("/receivers")
async def list_receivers(request: Request) -> dict[str, Any]:
    state = hub(request)
    source_type = request.query_params.get("source_type")
    if source_type is not None and source_type not in {"push", "pull", "probe"}:
        raise validation_failed("source_type must be push, pull or probe", field="source_type")
    raw_enabled = request.query_params.get("enabled")
    enabled: bool | None = None
    if raw_enabled is not None:
        if raw_enabled.lower() in {"true", "1"}:
            enabled = True
        elif raw_enabled.lower() in {"false", "0"}:
            enabled = False
        else:
            raise validation_failed("enabled must be true or false", field="enabled")
    async with state.db.session() as session:
        rows = await receiver_service.list_receivers(
            session, source_type=source_type, enabled=enabled
        )
        return {"receivers": [receiver_json(request, row) for row in rows]}


@router.post("/receivers", status_code=201)
async def create_receiver(request: Request, body: ReceiverCreate) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row, token = await receiver_service.create_receiver(session, state.registry, body.model_dump())
        await session.commit()
        request.state.audit_target_id = row.id
        state.sources.resync()
        payload = receiver_json(request, row)
        payload["token"] = token
        return payload


@router.get("/receivers/{receiver_id}")
async def get_receiver(request: Request, receiver_id: str) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row = await receiver_service.get_receiver(session, receiver_id)
        return receiver_json(request, row)


@router.patch("/receivers/{receiver_id}")
async def update_receiver(
    request: Request, receiver_id: str, body: ReceiverUpdate
) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row = await receiver_service.update_receiver(
            session, state.registry, receiver_id, body.model_dump(exclude_unset=True)
        )
        await session.commit()
        state.sources.resync()
        return receiver_json(request, row)


@router.delete("/receivers/{receiver_id}", status_code=204)
async def delete_receiver(request: Request, receiver_id: str) -> None:
    state = hub(request)
    async with state.db.session() as session:
        await receiver_service.delete_receiver(session, state.registry, state.collector, receiver_id)
        await session.commit()
        state.probe_results.pop(receiver_id, None)
        for slug in [s for s in state.pull_last_success if s not in state.registry.receivers_by_slug]:
            state.pull_last_success.pop(slug, None)
        state.sources.resync()


@router.post("/receivers/{receiver_id}/rotate-token")
async def rotate_token(
    request: Request, receiver_id: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    state = hub(request)
    body = body or {}
    try:
        grace = int(body.get("grace_seconds", state.settings.token_default_grace_seconds))
    except (TypeError, ValueError) as exc:
        raise validation_failed("grace_seconds must be an integer", field="grace_seconds") from exc
    async with state.db.session() as session:
        row, token = await receiver_service.rotate_token(
            session, state.registry, receiver_id, grace
        )
        await session.commit()
        payload = receiver_json(request, row)
        payload["token"] = token
        payload["grace_seconds"] = grace
        return payload


@router.post("/receivers/{receiver_id}/pull")
async def pull_receiver_now(request: Request, receiver_id: str) -> dict[str, Any]:
    state = hub(request)
    runtime = state.registry.receivers_by_id.get(receiver_id)
    if runtime is None:
        raise not_found("receiver not found")
    if runtime.source_type != "pull":
        raise validation_failed("receiver is not a pull source", field="source_type")
    return await pull_service.pull_once(state, runtime)


@router.post("/receivers/{receiver_id}/probe")
async def probe_receiver_now(request: Request, receiver_id: str) -> dict[str, Any]:
    state = hub(request)
    runtime = state.registry.receivers_by_id.get(receiver_id)
    if runtime is None:
        raise not_found("receiver not found")
    if runtime.source_type != "probe":
        raise validation_failed("receiver is not a probe source", field="source_type")
    return await probe_service.probe_once(state, runtime)


@router.get("/metrics")
async def list_metrics(request: Request, receiver_id: str | None = None) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        rows = await metric_service.list_definitions(session, receiver_id)
        return {"metrics": [definition_json(row) for row in rows]}


@router.get("/metrics/{definition_id}")
async def get_metric(request: Request, definition_id: str) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row = await metric_service.get_definition(session, definition_id)
        return definition_json(row)


@router.post("/receivers/{receiver_id}/metrics", status_code=201)
async def create_metric(
    request: Request, receiver_id: str, body: MetricCreate
) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row = await metric_service.create_definition(
            session, state.registry, receiver_id, body.model_dump()
        )
        await session.commit()
        request.state.audit_target_id = row.id
        return definition_json(row)


@router.post("/metrics/preview")
async def preview_metric(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    mapping = body.get("mapping")
    if not isinstance(mapping, dict):
        raise validation_failed("mapping is required", field="mapping")
    if "sample_payload" not in body:
        raise validation_failed("sample_payload is required", field="sample_payload")
    name = body.get("name") or "preview_metric"
    type_ = body.get("type") or "gauge"
    try:
        return preview_service.preview_mapping(
            mapping,
            body["sample_payload"],
            name=name,
            type=type_,
            buckets=body.get("buckets"),
        )
    except (MappingError, ValueError) as exc:
        raise validation_failed(f"preview failed: {exc}") from exc


@router.post("/receivers/{receiver_id}/test")
async def test_receiver(
    request: Request, receiver_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    state = hub(request)
    receiver = state.registry.receivers_by_id.get(receiver_id)
    if receiver is None:
        raise not_found("receiver_not_found", "receiver not found")
    if "sample_payload" not in body:
        raise validation_failed("sample_payload is required", field="sample_payload")
    metric_id = body.get("metric_id")
    if metric_id:
        definition = state.registry.definitions_by_id.get(metric_id)
        if definition is None or definition.receiver_id != receiver_id:
            raise not_found("metric_not_found", "metric not found")
        mapping = definition.mapping
        name = definition.name
        type_ = definition.type
        buckets = list(definition.buckets or [])
    else:
        mapping = body.get("mapping")
        if not isinstance(mapping, dict):
            raise validation_failed("mapping is required", field="mapping")
        name = body.get("name") or "test_metric"
        type_ = body.get("type") or "gauge"
        buckets = body.get("buckets")
    try:
        return preview_service.preview_mapping(
            mapping,
            body["sample_payload"],
            name=name,
            type=type_,
            buckets=buckets,
        )
    except (MappingError, ValueError) as exc:
        raise validation_failed(f"mapping failed: {exc}") from exc


@router.patch("/metrics/{definition_id}")
async def update_metric(
    request: Request, definition_id: str, body: MetricUpdate
) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        row = await metric_service.update_definition(
            session,
            state.registry,
            state.collector,
            definition_id,
            body.model_dump(exclude_unset=True),
        )
        await session.commit()
        return definition_json(row)


@router.delete("/metrics/{definition_id}", status_code=204)
async def delete_metric(request: Request, definition_id: str) -> None:
    state = hub(request)
    async with state.db.session() as session:
        await metric_service.delete_definition(
            session, state.registry, state.collector, definition_id
        )
        await session.commit()


@router.get("/query")
async def query_metric(request: Request) -> dict[str, Any]:
    metric = request.query_params.get("metric")
    if not metric:
        raise validation_failed("metric query parameter is required", field="metric")
    labels: dict[str, str] = {}
    raw_labels = request.query_params.get("labels")
    if raw_labels:
        try:
            parsed = json.loads(raw_labels)
        except json.JSONDecodeError as exc:
            raise validation_failed("labels must be a JSON object", field="labels") from exc
        if not isinstance(parsed, dict):
            raise validation_failed("labels must be a JSON object", field="labels")
        labels = {str(key): str(value) for key, value in parsed.items()}
    for item in request.query_params.getlist("label"):
        if "=" in item:
            key, value = item.split("=", 1)
            labels[key] = value
    def bound(name: str) -> int | None:
        raw = request.query_params.get(name)
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError as exc:
            raise validation_failed(f"{name} must be an integer", field=name) from exc

    return query_service.query_series(
        request.app.state.hub,
        metric,
        labels=labels or None,
        start=bound("start"),
        end=bound("end"),
    )


@router.post("/rebuild")
async def rebuild(request: Request, body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    job = await query_service.start_rebuild(request.app.state.hub, body.get("metric"))
    return {key: value for key, value in job.items() if key != "task"}


@router.get("/rebuild/{job_id}")
async def rebuild_status(request: Request, job_id: str) -> dict[str, Any]:
    job = request.app.state.hub.rebuild_jobs.get(job_id)
    if job is None:
        raise validation_failed("rebuild job not found", field="job_id")
    return {key: value for key, value in job.items() if key != "task"}


@router.get("/events")
async def list_events(request: Request) -> dict[str, Any]:
    state = hub(request)
    receiver_id = request.query_params.get("receiver_id")
    status = request.query_params.get("status")
    try:
        limit = min(max(int(request.query_params.get("limit", "50")), 1), 200)
    except ValueError as exc:
        raise validation_failed("limit must be an integer", field="limit") from exc
    statement = select(EventJournal).order_by(EventJournal.received_at.desc()).limit(limit)
    if receiver_id:
        statement = statement.where(EventJournal.receiver_id == receiver_id)
    if status:
        statement = statement.where(EventJournal.status == status)
    async with state.db.session() as session:
        rows = list((await session.execute(statement)).scalars())
        counts: dict[str, int] = {}
        if rows:
            count_rows = await session.execute(
                select(EventObservation.event_journal_id, func.count(EventObservation.id))
                .where(EventObservation.event_journal_id.in_([row.id for row in rows]))
                .group_by(EventObservation.event_journal_id)
            )
            counts = {key: value for key, value in count_rows.all() if key}
    return {
        "events": [
            {
                "id": row.id,
                "receiver_id": row.receiver_id,
                "event_key": row.event_key,
                "payload_hash": row.payload_hash,
                "event_timestamp": row.event_timestamp,
                "received_at": row.received_at,
                "processed_at": row.processed_at,
                "mapping_version": row.mapping_version,
                "status": row.status,
                "payload": row.payload,
                "observation_count": counts.get(row.id, 0),
            }
            for row in rows
        ]
    }


@router.post("/events/{event_id}/preview")
async def preview_event(
    request: Request, event_id: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    state = hub(request)
    body = body or {}
    metric_id = body.get("metric_id")
    async with state.db.session() as session:
        journal = await session.get(EventJournal, event_id)
        if journal is None:
            raise not_found("event not found")
        if journal.payload is None:
            raise validation_failed("event payload has expired", field="event_id")
        definitions = [
            row
            for row in (
                await session.execute(
                    select(MetricDefinition)
                    .where(MetricDefinition.receiver_id == journal.receiver_id)
                    .order_by(MetricDefinition.name)
                )
            ).scalars()
            if metric_id is None or row.id == metric_id
        ]
        previews = []
        for definition in definitions:
            try:
                preview = preview_service.preview_mapping(
                    definition.mapping_config,
                    journal.payload,
                    name=definition.name,
                    type=definition.type,
                    buckets=definition.buckets,
                )
            except MappingError as exc:
                raise mapping_failed(f"{definition.name}: {exc}") from exc
            previews.append(
                {
                    "metric_id": definition.id,
                    "name": definition.name,
                    "type": definition.type,
                    **preview,
                }
            )
    return {
        "event_id": journal.id,
        "receiver_id": journal.receiver_id,
        "event_key": journal.event_key,
        "event_timestamp": journal.event_timestamp,
        "received_at": journal.received_at,
        "previews": previews,
    }


@router.get("/audit")
async def list_audit(request: Request) -> dict[str, Any]:
    state = hub(request)
    try:
        limit = min(max(int(request.query_params.get("limit", "100")), 1), 500)
    except ValueError as exc:
        raise validation_failed("limit must be an integer", field="limit") from exc
    async with state.db.session() as session:
        rows = (
            await session.execute(
                select(AdminAudit).order_by(AdminAudit.created_at.desc()).limit(limit)
            )
        ).scalars().all()
    return {"audit": [audit_service.audit_json(row) for row in rows]}


@router.get("/backup")
async def backup_status(request: Request) -> dict[str, Any]:
    state = hub(request)
    return {
        "enabled": state.settings.backup_enabled,
        "hour": state.settings.backup_hour,
        "retention": state.settings.backup_retention,
        "last": state.last_backup,
        "next_hint": f"daily at {state.settings.backup_hour:02d}:00 local" if state.settings.backup_enabled else None,
    }


@router.post("/backup")
async def backup_now(request: Request) -> dict[str, Any]:
    state = hub(request)
    try:
        return await backup_service.run_backup(state)
    except Exception as exc:  # noqa: BLE001 - surfaced as a stable API error
        log.exception("manual backup failed")
        raise internal_error("backup_failed", "backup failed; check server logs") from exc


@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    state = hub(request)
    async with state.db.session() as session:
        receivers = (await session.execute(select(func.count()).select_from(Receiver))).scalar_one()
        definitions = (
            await session.execute(select(func.count()).select_from(MetricDefinition))
        ).scalar_one()
        journal = (await session.execute(select(func.count()).select_from(EventJournal))).scalar_one()
        observations = (
            await session.execute(select(func.count()).select_from(EventObservation))
        ).scalar_one()
    return {
        "version": state.settings.version,
        "revision": state.settings.revision,
        "uptime_seconds": round(state.uptime_seconds(), 3),
        "receivers": receivers,
        "metric_definitions": definitions,
        "active_metric_definitions": sum(
            1 for definition in state.registry.definitions_by_id.values() if definition.enabled
        ),
        "series": sum(len(items) for items in state.collector.series.values()),
        "event_journal": journal,
        "event_observations": observations,
        "last_event_at": max(state.collector.receiver_last_event.values(), default=None),
        "database": str(state.db.path),
    }
