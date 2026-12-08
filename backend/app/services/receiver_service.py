"""Receiver CRUD and token lifecycle."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict, not_found, validation_failed
from app.core.security import hash_token, new_token, token_prefix
from app.engine.sources.config import normalize_source_config
from app.engine.state.runtime import ReceiverRuntime, Registry, now_ms
from app.storage.models import Receiver

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _validate_common(payload: dict[str, Any], *, creating: bool) -> None:
    if creating:
        slug = payload.get("slug") or ""
        if not SLUG_RE.match(slug):
            raise validation_failed(
                "slug must be lowercase letters, digits and hyphens", field="slug"
            )
        if not payload.get("name"):
            raise validation_failed("name is required", field="name")
    if "source_type" in payload and payload["source_type"] not in {"push", "pull", "probe"}:
        raise validation_failed("source_type must be push, pull or probe", field="source_type")
    if payload.get("auth_type") not in (None, "bearer", "none"):
        raise validation_failed("auth_type must be bearer or none", field="auth_type")
    rate = (payload.get("source_config") or {}).get("rate_limit_per_second")
    if rate is not None and (not isinstance(rate, (int, float)) or rate <= 0):
        raise validation_failed("rate_limit_per_second must be positive", field="source_config")


def _runtime(row: Receiver) -> ReceiverRuntime:
    source_config = row.source_config or {}
    return ReceiverRuntime(
        receiver_id=row.id,
        slug=row.slug,
        name=row.name,
        enabled=bool(row.enabled),
        auth_type=row.auth_type,
        source_type=row.source_type,
        token_hash=row.token_hash,
        previous_token_hash=row.previous_token_hash,
        previous_token_expires_at=row.previous_token_expires_at,
        token_prefix=row.token_prefix,
        rate_limit_per_second=source_config.get("rate_limit_per_second"),
        content_type=row.content_type,
        source_config=dict(source_config),
    )


async def list_receivers(
    session: AsyncSession,
    *,
    source_type: str | None = None,
    enabled: bool | None = None,
) -> list[Receiver]:
    statement = select(Receiver).order_by(Receiver.created_at)
    if source_type:
        statement = statement.where(Receiver.source_type == source_type)
    if enabled is not None:
        statement = statement.where(Receiver.enabled.is_(enabled))
    return (await session.execute(statement)).scalars().all()


async def get_receiver(session: AsyncSession, receiver_id: str) -> Receiver:
    row = await session.get(Receiver, receiver_id)
    if row is None:
        raise not_found("receiver not found")
    return row


async def create_receiver(
    session: AsyncSession,
    registry: Registry,
    payload: dict[str, Any],
) -> tuple[Receiver, str | None]:
    _validate_common(payload, creating=True)
    existing = (
        await session.execute(select(Receiver).where(Receiver.slug == payload["slug"]))
    ).scalar_one_or_none()
    if existing is not None:
        raise conflict("slug_conflict", "a receiver with this slug already exists")

    now = now_ms()
    source_type = payload.get("source_type", "push")
    auth_type = payload.get("auth_type") or ("none" if source_type in {"pull", "probe"} else "bearer")
    if source_type in {"pull", "probe"} and auth_type != "none":
        raise validation_failed(
            "pull and probe receivers cannot require an inbound token",
            field="auth_type",
        )
    if source_type in {"pull", "probe"}:
        limit = 20 if source_type == "pull" else 50
        existing_sources = await session.scalar(
            select(func.count()).select_from(Receiver).where(Receiver.source_type == source_type)
        )
        if int(existing_sources or 0) >= limit:
            raise validation_failed(
                f"at most {limit} {source_type} receivers are supported",
                field="source_type",
            )
    source_config = normalize_source_config(source_type, payload.get("source_config"))
    token: str | None = None
    if auth_type == "bearer":
        token = new_token()
    row = Receiver(
        slug=payload["slug"],
        name=payload["name"],
        description=payload.get("description"),
        source_type=source_type,
        enabled=bool(payload.get("enabled", True)),
        auth_type=auth_type,
        token_hash=hash_token(token) if token else None,
        token_prefix=token_prefix(token) if token else None,
        token_created_at=now if token else None,
        content_type=payload.get("content_type", "application/json"),
        source_config=source_config,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    registry.upsert_receiver(_runtime(row))
    return row, token


async def update_receiver(
    session: AsyncSession,
    registry: Registry,
    receiver_id: str,
    payload: dict[str, Any],
) -> Receiver:
    _validate_common(payload, creating=False)
    row = await get_receiver(session, receiver_id)
    if "auth_type" in payload and payload["auth_type"] != row.auth_type:
        raise validation_failed(
            "auth_type cannot be changed; create a new receiver or rotate its token",
            field="auth_type",
        )
    if "source_type" in payload and payload["source_type"] != row.source_type:
        raise validation_failed(
            "source_type cannot be changed; create a new receiver",
            field="source_type",
        )
    if "source_config" in payload:
        payload = {**payload, "source_config": normalize_source_config(row.source_type, payload["source_config"])}
    for field in ("name", "description", "enabled", "source_type", "content_type", "source_config"):
        if field in payload:
            setattr(row, field, payload[field])
    row.updated_at = now_ms()
    await session.flush()
    registry.upsert_receiver(_runtime(row))
    return row


async def rotate_token(
    session: AsyncSession,
    registry: Registry,
    receiver_id: str,
    grace_seconds: int,
) -> tuple[Receiver, str]:
    row = await get_receiver(session, receiver_id)
    if row.auth_type != "bearer":
        raise validation_failed("only bearer receivers have tokens", field="auth_type")
    if grace_seconds < 0 or grace_seconds > 7 * 24 * 3600:
        raise validation_failed("grace_seconds must be between 0 and 604800")
    now = now_ms()
    token = new_token()
    row.previous_token_hash = row.token_hash
    row.previous_token_expires_at = now + grace_seconds * 1000 if grace_seconds else now
    row.token_hash = hash_token(token)
    row.token_prefix = token_prefix(token)
    row.token_created_at = now
    row.updated_at = now
    await session.flush()
    registry.upsert_receiver(_runtime(row))
    return row, token


async def delete_receiver(
    session: AsyncSession,
    registry: Registry,
    collector,
    receiver_id: str,
) -> None:
    row = await get_receiver(session, receiver_id)
    for definition in list(registry.definitions_by_id.values()):
        if definition.receiver_id == receiver_id:
            collector.drop_definition(definition.definition_id)
    await session.delete(row)
    await session.flush()
    registry.remove_receiver(receiver_id)
