"""Map a raw JSON event to one or more observations."""

from __future__ import annotations

from typing import Any

from app.engine.mapper.jsonpath import MISSING, JsonPath, extract, evaluate
from app.engine.mapper.models import CompiledMapping, MappedEvent, Observation
from app.engine.mapper.transformer import coerce_number, parse_timestamp


class MappingError(ValueError):
    """Raised when a mapping cannot be applied to a payload."""


def _label_value(raw: Any) -> str:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return str(raw)


def _resolve_value(
    item: Any,
    mapping: CompiledMapping,
    event_ts_ms: int,
) -> float | None:
    value = mapping.value
    raw: Any = MISSING
    if value.path is not None:
        raw = extract(value.path, item)

    if (raw is MISSING or raw is None) and value.constant is not None:
        return float(value.constant)
    if (raw is MISSING or raw is None) and value.default is not None:
        return float(value.default)
    if raw is MISSING or raw is None:
        return None

    transform = value.transform
    map_values = value.value_map or (transform.map if transform else None)
    if map_values is not None:
        mapped = map_values.get(_label_value(raw))
        if mapped is None:
            return None
        raw = mapped

    if transform is not None and transform.kind == "timestamp_diff":
        if value.from_path is None:
            raise MappingError("timestamp_diff requires a from path")
        source = extract(value.from_path, item)
        if source is MISSING or source is None:
            return None
        to_ms = parse_timestamp(raw, "auto")
        source_ms = parse_timestamp(source, "auto")
        divider = 1000.0 if transform.unit == "seconds" else 1.0
        return (to_ms - source_ms) / divider

    number = coerce_number(raw)
    if number is None:
        raise MappingError(f"value at {value.path} is not numeric")

    if transform is not None and transform.kind == "scale":
        if transform.factor is None:
            raise MappingError("scale transform requires factor")
        number *= transform.factor
    return number


def map_event(
    payload: Any,
    mapping: CompiledMapping,
    *,
    emitted_at_ms: int,
    mapping_version: int = 1,
) -> MappedEvent:
    if not isinstance(payload, dict):
        raise MappingError("payload must be a JSON object")

    items: list[Any]
    if mapping.each is not None:
        selected = evaluate(mapping.each, payload)
        if not isinstance(selected, list):
            raise MappingError("each path must select an array")
        items = selected
    else:
        items = [payload]

    event_id: str | None = None
    if mapping.event_id_path is not None:
        raw_parts = [extract(mapping.event_id_path, payload)]
        raw_parts.extend(extract(path, payload) for path in mapping.event_id_extra_paths)
        if all(part is not MISSING and part is not None for part in raw_parts):
            assert mapping.event_id is not None
            event_id = mapping.event_id.prefix + mapping.event_id.delimiter.join(
                _label_value(part) for part in raw_parts
            )

    timestamp_ms: int | None = None
    if mapping.timestamp_path is not None:
        raw_ts = extract(mapping.timestamp_path, payload)
        if raw_ts is not MISSING and raw_ts is not None:
            timestamp_ms = parse_timestamp(raw_ts, mapping.timestamp.format)  # type: ignore[union-attr]
    event_ts_ms = timestamp_ms if timestamp_ms is not None else emitted_at_ms

    observations: list[Observation] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        labels: dict[str, str] = {}
        skip = False
        for label in mapping.labels:
            raw = extract(label.path, item)
            if raw is MISSING or raw is None:
                if label.required:
                    raise MappingError(f"required label {label.name!r} is missing")
                if label.default is None:
                    continue
                raw = label.default
            text = _label_value(raw)
            if len(text) > label.max_length:
                raise MappingError(f"label {label.name!r} exceeds {label.max_length} characters")
            labels[label.name] = text
        value = _resolve_value(item, mapping, event_ts_ms)
        if value is None:
            skip = True
        if not skip:
            observations.append(Observation(labels=labels, value=value))

    return MappedEvent(
        event_id=event_id,
        event_timestamp_ms=timestamp_ms,
        observations=tuple(observations),
        mapping_version=mapping_version,
    )

