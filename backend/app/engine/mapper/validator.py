"""Compile and validate mapping configuration."""

from __future__ import annotations

import math
from typing import Any

from pydantic import ValidationError

from app.core.constants import MAX_LABEL_COUNT
from app.core.errors import validation_failed
from app.core.validation import validate_label_name
from app.engine.mapper.jsonpath import JsonPath, JsonPathError, parse
from app.engine.mapper.models import (
    CompiledLabel,
    CompiledMapping,
    CompiledValue,
    MappingConfig,
    ValueSpec,
)


def _details(path: str, reason: str) -> list[dict[str, str]]:
    return [{"path": path, "reason": reason}]


def _parse_path(raw: str, path: str, *, allow_wildcard: bool = False) -> JsonPath:
    try:
        parsed = parse(raw)
    except JsonPathError as exc:
        raise validation_failed(f"invalid JSONPath '{raw}'", _details(path, str(exc))) from exc
    if parsed.has_wildcard and not allow_wildcard:
        raise validation_failed(
            f"JSONPath '{raw}' cannot contain [*] here",
            _details(path, "wildcards are only allowed in each"),
        )
    if allow_wildcard and not parsed.ends_with_wildcard:
        raise validation_failed(
            f"each path '{raw}' must end with [*]",
            _details(path, "expected a trailing wildcard"),
        )
    if allow_wildcard and sum(1 for token in parsed.tokens if token.kind == "wildcard") > 1:
        raise validation_failed(
            "nested array fan-out is not supported",
            _details(path, "only one [*] is allowed"),
        )
    return parsed


def _compile_value(value: ValueSpec) -> CompiledValue:
    if value.path is not None and value.constant is not None:
        raise validation_failed(
            "value.path and value.constant are mutually exclusive",
            _details("value", "provide exactly one source"),
        )
    if value.path is None and value.constant is None:
        raise validation_failed(
            "value needs a path or a constant",
            _details("value", "missing value source"),
        )

    path = _parse_path(value.path, "value.path") if value.path else None
    transform = value.transform
    from_path = None
    if transform is not None:
        if transform.kind == "scale" and (
            transform.factor is None or not math.isfinite(transform.factor)
        ):
            raise validation_failed(
                "scale transform needs a finite factor",
                _details("value.transform.factor", "missing or not finite"),
            )
        if transform.kind == "timestamp_diff":
            if not transform.from_path:
                raise validation_failed(
                    "timestamp_diff needs a from path",
                    _details("value.transform.from", "missing"),
                )
            from_path = _parse_path(transform.from_path, "value.transform.from")
        if transform.kind == "value_map" and not transform.map:
            raise validation_failed(
                "value_map transform needs a map",
                _details("value.transform.map", "missing"),
            )

    value_map = value.value_map
    if value_map is not None and transform is not None:
        raise validation_failed(
            "value.value_map cannot be combined with value.transform",
            _details("value", "use one of them"),
        )

    return CompiledValue(
        path=path,
        constant=float(value.constant) if value.constant is not None else None,
        default=float(value.default) if value.default is not None else None,
        transform=transform,
        value_map={str(k): float(v) for k, v in value_map.items()} if value_map else None,
        from_path=from_path,
    )


def compile_mapping(raw: dict[str, Any]) -> CompiledMapping:
    try:
        config = MappingConfig.model_validate(raw)
    except ValidationError as exc:
        details = [
            {"path": ".".join(str(part) for part in error["loc"]), "reason": error["msg"]}
            for error in exc.errors()
        ]
        raise validation_failed("invalid mapping configuration", details) from exc

    if len(config.labels) > MAX_LABEL_COUNT:
        raise validation_failed(
            f"too many labels ({len(config.labels)})",
            _details("labels", f"at most {MAX_LABEL_COUNT}"),
        )

    labels: list[CompiledLabel] = []
    seen: set[str] = set()
    for index, label in enumerate(config.labels):
        validate_label_name(label.name)
        if label.name in seen:
            raise validation_failed(
                f"duplicate label name '{label.name}'",
                _details(f"labels[{index}].name", "duplicate"),
            )
        seen.add(label.name)
        if label.max_length < 1 or label.max_length > 4096:
            raise validation_failed(
                "label max_length must be between 1 and 4096",
                _details(f"labels[{index}].max_length", "out of range"),
            )
        labels.append(
            CompiledLabel(
                name=label.name,
                path=_parse_path(label.path, f"labels[{index}].path"),
                default=label.default,
                max_length=label.max_length,
                required=label.required,
            )
        )

    event_id_path = None
    event_id_extra_paths: tuple[JsonPath, ...] = ()
    if config.event_id is not None:
        event_id_path = _parse_path(config.event_id.path, "event_id.path")
        if len(config.event_id.prefix) > 64:
            raise validation_failed(
                "event_id prefix is too long",
                _details("event_id.prefix", "at most 64 characters"),
            )
        if len(config.event_id.extra) > 4:
            raise validation_failed(
                "event_id.extra accepts at most 4 paths",
                _details("event_id.extra", "too many paths"),
            )
        if len(config.event_id.delimiter) > 8:
            raise validation_failed(
                "event_id.delimiter is too long",
                _details("event_id.delimiter", "at most 8 characters"),
            )
        event_id_extra_paths = tuple(
            _parse_path(path, f"event_id.extra[{index}]")
            for index, path in enumerate(config.event_id.extra)
        )

    timestamp_path = None
    if config.timestamp is not None:
        timestamp_path = _parse_path(config.timestamp.path, "timestamp.path")

    each = _parse_path(config.each, "each", allow_wildcard=True) if config.each else None

    return CompiledMapping(
        event_id=config.event_id,
        event_id_path=event_id_path,
        event_id_extra_paths=event_id_extra_paths,
        timestamp=config.timestamp,
        timestamp_path=timestamp_path,
        each=each,
        labels=tuple(labels),
        value=_compile_value(config.value),
    )
