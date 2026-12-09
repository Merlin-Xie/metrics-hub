"""ORM models for the Metrics Hub schema."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.storage.base import Base


def new_id() -> str:
    return str(uuid.uuid4())


class Receiver(Base):
    __tablename__ = "receivers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(16), default="push")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_type: Mapped[str] = mapped_column(String(16), default="bearer")
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_prefix: Mapped[str | None] = mapped_column(String(32), nullable=True)
    token_created_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_last_used_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_token_expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str] = mapped_column(String(64), default="application/json")
    source_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[int] = mapped_column(Integer)


class MetricDefinition(Base):
    __tablename__ = "metric_definitions"
    __table_args__ = (UniqueConstraint("receiver_id", "name", name="uq_metric_receiver_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    receiver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("receivers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    help: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(16))
    aggregation: Mapped[str] = mapped_column(String(16))
    window: Mapped[str | None] = mapped_column(String(8), nullable=True)
    buckets: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    mapping_config: Mapped[dict[str, Any]] = mapped_column(JSON)
    expose_last_event: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[int] = mapped_column(Integer)


class EventJournal(Base):
    __tablename__ = "event_journal"
    __table_args__ = (
        UniqueConstraint("receiver_id", "event_key", name="uq_event_receiver_key"),
        Index("idx_event_receiver_time", "receiver_id", "event_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    receiver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("receivers.id", ondelete="CASCADE"), index=True
    )
    event_key: Mapped[str] = mapped_column(String(256))
    payload_hash: Mapped[str] = mapped_column(String(64))
    event_timestamp: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    mapping_version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="accepted")
    processed_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)


class EventObservation(Base):
    __tablename__ = "event_observations"
    __table_args__ = (
        Index("idx_obs_metric_time", "metric_id", "observed_at"),
        Index("idx_obs_receiver_time", "receiver_id", "observed_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_journal_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("event_journal.id", ondelete="CASCADE"), nullable=True, index=True
    )
    source_type: Mapped[str] = mapped_column(String(16), default="push")
    receiver_id: Mapped[str] = mapped_column(String(36), index=True)
    metric_id: Mapped[str] = mapped_column(String(36), index=True)
    metric_version: Mapped[int] = mapped_column(Integer, default=1)
    label_hash: Mapped[str] = mapped_column(String(64))
    labels: Mapped[dict[str, str]] = mapped_column(JSON)
    value: Mapped[float] = mapped_column(Float)
    observed_at: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[int] = mapped_column(Integer)


class MetricState(Base):
    __tablename__ = "metric_state"

    metric_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("metric_definitions.id", ondelete="CASCADE"), primary_key=True
    )
    label_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    labels: Mapped[dict[str, str]] = mapped_column(JSON)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    bucket_counts: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    hist_sum: Mapped[float | None] = mapped_column(Float, nullable=True)
    hist_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)
    last_event_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_event_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    metric_version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[int] = mapped_column(Integer)


class AdminAudit(Base):
    __tablename__ = "admin_audit"
    __table_args__ = (Index("idx_admin_audit_created", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    action: Mapped[str] = mapped_column(String(32))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_addr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)


class ProbeState(Base):
    __tablename__ = "probe_state"

    receiver_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("receivers.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target: Mapped[str] = mapped_column(String(2048), primary_key=True)
    success: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    last_check_at: Mapped[int] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IngestError(Base):
    __tablename__ = "ingest_errors"
    __table_args__ = (Index("idx_ingest_errors_receiver_time", "receiver_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    receiver_id: Mapped[str] = mapped_column(String(36), index=True)
    source_type: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_sample: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)
