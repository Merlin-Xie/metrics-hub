"""Admin API request models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ReceiverCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    description: str | None = None
    source_type: str = "push"
    auth_type: str | None = None
    enabled: bool = True
    content_type: str = "application/json"
    source_config: dict[str, Any] | None = None


class ReceiverUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    enabled: bool | None = None
    source_type: str | None = None
    content_type: str | None = None
    source_config: dict[str, Any] | None = None


class MetricCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    help: str = ""
    type: str
    aggregation: str
    window: str | None = None
    buckets: list[float] | None = None
    mapping: dict[str, Any]
    expose_last_event: bool = True
    enabled: bool = True


class MetricUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    help: str | None = None
    buckets: list[float] | None = None
    mapping: dict[str, Any] | None = None
    expose_last_event: bool | None = None
    enabled: bool | None = None
