"""In-memory runtime snapshots of receivers and metric definitions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_token
from app.engine.mapper.models import CompiledMapping
from app.engine.mapper.validator import compile_mapping
from app.storage.models import MetricDefinition, Receiver

log = logging.getLogger(__name__)


def now_ms() -> int:
    return int(time.time() * 1000)


def labels_hash(labels: dict[str, str]) -> str:
    canonical = json.dumps(labels, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class ReceiverRuntime:
    receiver_id: str
    slug: str
    name: str
    enabled: bool
    auth_type: str
    source_type: str
    token_hash: str | None
    previous_token_hash: str | None
    previous_token_expires_at: int | None
    token_prefix: str | None
    rate_limit_per_second: float | None = None
    content_type: str = "application/json"
    source_config: dict[str, Any] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    source_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_event_at: int | None = None
    last_event_key: str | None = None
    last_token_used_at: int = 0
    token_bucket_tokens: float = 0.0
    token_bucket_at: int = 0

    def authorize(self, token: str) -> bool:
        return verify_token(
            token,
            token_hash=self.token_hash,
            previous_token_hash=self.previous_token_hash,
            previous_token_expires_at=self.previous_token_expires_at,
            now_ms=now_ms(),
        )

    def allow_event(self, now: int) -> bool:
        if not self.rate_limit_per_second or self.rate_limit_per_second <= 0:
            return True
        elapsed = max(0, now - self.token_bucket_at) / 1000.0
        capacity = self.rate_limit_per_second
        self.token_bucket_tokens = min(
            capacity, self.token_bucket_tokens + elapsed * self.rate_limit_per_second
        )
        self.token_bucket_at = now
        if self.token_bucket_tokens < 1.0:
            return False
        self.token_bucket_tokens -= 1.0
        return True


@dataclass
class DefinitionRuntime:
    definition_id: str
    receiver_id: str
    name: str
    type: str
    aggregation: str
    window: str | None
    buckets: tuple[float, ...] | None
    mapping: dict[str, Any]
    compiled: CompiledMapping
    version: int
    enabled: bool
    expose_last_event: bool
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Registry:
    """Receiver and definition snapshots used on the ingest hot path."""

    def __init__(self) -> None:
        self.receivers_by_slug: dict[str, ReceiverRuntime] = {}
        self.receivers_by_id: dict[str, ReceiverRuntime] = {}
        self.definitions_by_id: dict[str, DefinitionRuntime] = {}
        self.definitions_by_name: dict[tuple[str, str], DefinitionRuntime] = {}

    async def reload(self, session: AsyncSession) -> None:
        receivers = (await session.execute(select(Receiver))).scalars().all()
        definitions = (await session.execute(select(MetricDefinition))).scalars().all()

        by_id: dict[str, ReceiverRuntime] = {}
        for row in receivers:
            source_config = row.source_config or {}
            runtime = ReceiverRuntime(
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
            by_id[row.id] = runtime

        definitions_by_id: dict[str, DefinitionRuntime] = {}
        definitions_by_name: dict[tuple[str, str], DefinitionRuntime] = {}
        for row in definitions:
            receiver = by_id.get(row.receiver_id)
            if receiver is None:
                continue
            try:
                compiled = compile_mapping(row.mapping_config)
            except Exception as exc:  # noqa: BLE001 - one bad definition must not stop the hub
                log.error("definition %s cannot be compiled: %s", row.name, exc)
                continue
            runtime = DefinitionRuntime(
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
            definitions_by_id[row.id] = runtime
            definitions_by_name[(row.receiver_id, row.name)] = runtime

        self.receivers_by_slug = {r.slug: r for r in by_id.values()}
        self.receivers_by_id = by_id
        self.definitions_by_id = definitions_by_id
        self.definitions_by_name = definitions_by_name

    def upsert_receiver(self, runtime: ReceiverRuntime) -> None:
        self.receivers_by_slug[runtime.slug] = runtime
        self.receivers_by_id[runtime.receiver_id] = runtime

    def remove_receiver(self, receiver_id: str) -> None:
        runtime = self.receivers_by_id.pop(receiver_id, None)
        if runtime is not None:
            self.receivers_by_slug.pop(runtime.slug, None)
        for key, definition in list(self.definitions_by_name.items()):
            if definition.receiver_id == receiver_id:
                self.definitions_by_name.pop(key, None)
                self.definitions_by_id.pop(definition.definition_id, None)

    def upsert_definition(self, runtime: DefinitionRuntime) -> None:
        self.definitions_by_id[runtime.definition_id] = runtime
        self.definitions_by_name[(runtime.receiver_id, runtime.name)] = runtime

    def remove_definition(self, definition_id: str) -> None:
        runtime = self.definitions_by_id.pop(definition_id, None)
        if runtime is not None:
            self.definitions_by_name.pop((runtime.receiver_id, runtime.name), None)
