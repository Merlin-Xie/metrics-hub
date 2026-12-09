"""Value coercion and the four supported metric transforms."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.engine.mapper.models import TransformSpec


def coerce_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def parse_timestamp(value: Any, fmt: str) -> int:
    """Parse a mapped timestamp to epoch milliseconds.

    Raises ``ValueError`` when the value cannot be interpreted.
    """
    if fmt == "auto":
        number = coerce_number(value)
        if number is not None:
            # Heuristic for the ``from`` side of timestamp_diff: values below
            # 10^11 are interpreted as seconds, larger values as milliseconds.
            return int(number * 1000) if abs(number) < 1e11 else int(number)
        fmt = "iso8601"
    if fmt == "unix_seconds":
        number = coerce_number(value)
        if number is None:
            raise ValueError("not a unix timestamp in seconds")
        return int(number * 1000)
    if fmt == "unix_millis":
        number = coerce_number(value)
        if number is None:
            raise ValueError("not a unix timestamp in milliseconds")
        return int(number)
    if not isinstance(value, str):
        raise ValueError("not an ISO-8601 string")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def apply_transform(
    raw: Any,
    transform: TransformSpec | None,
    *,
    event_timestamp_ms: int,
) -> float | None:
    """Apply a configured transform and return a finite float or ``None``."""
    if transform is None or transform.kind == "none":
        return coerce_number(raw)

    if transform.kind == "scale":
        number = coerce_number(raw)
        if number is None or transform.factor is None:
            return None
        scaled = number * transform.factor
        return scaled if math.isfinite(scaled) else None

    if transform.kind == "value_map":
        mapping = transform.map or {}
        if not isinstance(raw, str):
            raw = str(raw)
        mapped = mapping.get(raw)
        return float(mapped) if mapped is not None and math.isfinite(mapped) else None

    if transform.kind == "timestamp_diff":
        if transform.from_path is None:
            return None
        try:
            from_ms = parse_timestamp(raw, "unix_millis") if not isinstance(raw, str) else parse_timestamp(raw, "iso8601")
        except ValueError:
            return None
        diff_ms = event_timestamp_ms - from_ms
        if transform.unit == "seconds":
            return diff_ms / 1000.0
        return float(diff_ms)

    return None
