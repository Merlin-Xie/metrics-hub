"""Metric definition CRUD."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict, not_found, validation_failed
from app.core.validation import validate_definition_payload
from app.engine.mapper.validator import compile_mapping
from app.engine.state.runtime import DefinitionRuntime, Registry, now_ms
from app.services.receiver_service import get_receiver
from app.storage.models import EventObservation, MetricDefinition, MetricState


def _runtime(row: MetricDefinition, compiled) -> DefinitionRuntime:
    return DefinitionRuntime(
        definition_id=row.id,
        receiver_id=row.receiver_id,
        name=row.name,
        type=row.type,
        aggregation=row.aggregation,
        window=row.window,
        buckets=tuple(row.buckets) if row.buckets else None,
        mapping=row.mapping_config,
        compiled=compiled,
        version=row.version,
        enabled=bool(row.enabled),
        expose_last_event=bool(row.expose_last_event),
    )


async def list_definitions(session: AsyncSession, receiver_id: str | None = None) -> list[MetricDefinition]:
    query = select(MetricDefinition).order_by(MetricDefinition.created_at)
    if receiver_id:
        query = query.where(MetricDefinition.receiver_id == receiver_id)
    return (await session.execute(query)).scalars().all()


async def get_definition(session: AsyncSession, definition_id: str) -> MetricDefinition:
    row = await session.get(MetricDefinition, definition_id)
    if row is None:
        raise not_found("metric definition not found")
    return row


async def create_definition(
    session: AsyncSession,
    registry: Registry,
    receiver_id: str,
    payload: dict[str, Any],
) -> MetricDefinition:
    await get_receiver(session, receiver_id)
    validated_buckets = validate_definition_payload(payload)
    existing = (
        await session.execute(
            select(MetricDefinition).where(
                MetricDefinition.receiver_id == receiver_id,
                MetricDefinition.name == payload["name"],
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise conflict("metric_conflict", "a metric with this name already exists for the receiver")
    compiled = compile_mapping(payload["mapping"])
    now = now_ms()
    row = MetricDefinition(
        receiver_id=receiver_id,
        name=payload["name"],
        help=payload.get("help", ""),
        type=payload["type"],
        aggregation=payload["aggregation"],
        window=payload.get("window"),
        buckets=validated_buckets if payload["type"] == "histogram" else None,
        mapping_config=payload["mapping"],
        expose_last_event=bool(payload.get("expose_last_event", True)),
        enabled=bool(payload.get("enabled", True)),
        version=1,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    registry.upsert_definition(_runtime(row, compiled))
    return row


async def update_definition(
    session: AsyncSession,
    registry: Registry,
    collector,
    definition_id: str,
    payload: dict[str, Any],
) -> MetricDefinition:
    row = await get_definition(session, definition_id)
    for immutable in ("type", "aggregation", "window", "name"):
        if immutable in payload and payload[immutable] != getattr(row, immutable):
            raise validation_failed(f"{immutable} cannot be changed after creation", field=immutable)
    invalidate = False
    if "mapping" in payload:
        compile_mapping(payload["mapping"])
        row.mapping_config = payload["mapping"]
        row.version += 1
        invalidate = True
    if "buckets" in payload:
        buckets = payload["buckets"] or []
        if row.type != "histogram":
            # The UI sends an empty list for every type; only a non-empty list
            # is a real error for gauge/counter.
            if buckets:
                raise validation_failed(
                    "buckets are only valid for histogram metrics", field="buckets"
                )
        else:
            payload_for_validation = {
                "name": row.name,
                "type": row.type,
                "aggregation": row.aggregation,
                "window": row.window,
                "buckets": buckets,
                "mapping": row.mapping_config,
            }
            validated_buckets = validate_definition_payload(payload_for_validation)
            if (row.buckets or []) != validated_buckets:
                invalidate = True
            row.buckets = validated_buckets
    if "help" in payload:
        row.help = payload["help"]
    if "enabled" in payload:
        row.enabled = bool(payload["enabled"])
    if "expose_last_event" in payload:
        row.expose_last_event = bool(payload["expose_last_event"])
    row.updated_at = now_ms()
    await session.flush()
    if invalidate:
        # A mapping or histogram bucket change makes old label sets/buckets
        # incompatible. Drop the series and its replay history rather than
        # mixing old and new structures.
        await session.execute(delete(MetricState).where(MetricState.metric_id == definition_id))
        await session.execute(
            delete(EventObservation).where(EventObservation.metric_id == definition_id)
        )
        collector.drop_definition(definition_id)
    compiled = compile_mapping(row.mapping_config)
    registry.upsert_definition(_runtime(row, compiled))
    return row


async def delete_definition(
    session: AsyncSession,
    registry: Registry,
    collector,
    definition_id: str,
) -> None:
    row = await get_definition(session, definition_id)
    await session.delete(row)
    await session.flush()
    registry.remove_definition(definition_id)
    collector.drop_definition(definition_id)
