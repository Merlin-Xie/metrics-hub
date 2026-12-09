"""Pydantic mapping configuration and compiled runtime representation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.engine.mapper.jsonpath import JsonPath

TimestampFormat = Literal["iso8601", "unix_seconds", "unix_millis"]
TransformKind = Literal["none", "scale", "timestamp_diff", "value_map"]


class EventIdSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    path: str
    prefix: str = ""
    # Additional paths appended to the key, e.g. an action/status field.
    # This lets state transitions of the same object remain distinct while
    # retries of one transition still deduplicate.
    extra: list[str] = Field(default_factory=list)
    delimiter: str = "-"


class TimestampSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    path: str
    format: TimestampFormat = "iso8601"


class LabelSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str
    path: str
    default: str | None = None
    max_length: int = 128
    required: bool = False


class TransformSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    kind: TransformKind
    factor: float | None = None
    from_path: str | None = Field(default=None, alias="from")
    unit: Literal["seconds", "millis"] = "seconds"
    map: dict[str, float] | None = None


class ValueSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    path: str | None = None
    constant: float | None = None
    default: float | None = None
    transform: TransformSpec | None = None
    value_map: dict[str, float] | None = None


class MappingConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    event_id: EventIdSpec | None = None
    timestamp: TimestampSpec | None = None
    each: str | None = None
    labels: list[LabelSpec] = Field(default_factory=list)
    value: ValueSpec


@dataclass(frozen=True)
class CompiledLabel:
    name: str
    path: JsonPath
    default: str | None
    max_length: int
    required: bool


@dataclass(frozen=True)
class CompiledValue:
    path: JsonPath | None
    constant: float | None
    default: float | None
    transform: TransformSpec | None
    value_map: dict[str, float] | None
    from_path: JsonPath | None = None


@dataclass(frozen=True)
class CompiledMapping:
    event_id: EventIdSpec | None
    event_id_path: JsonPath | None
    event_id_extra_paths: tuple[JsonPath, ...]
    timestamp: TimestampSpec | None
    timestamp_path: JsonPath | None
    each: JsonPath | None
    labels: tuple[CompiledLabel, ...]
    value: CompiledValue


@dataclass(frozen=True)
class Observation:
    labels: dict[str, str]
    value: float


@dataclass(frozen=True)
class MappedEvent:
    event_id: str | None
    event_timestamp_ms: int | None
    observations: tuple[Observation, ...]
    mapping_version: int
