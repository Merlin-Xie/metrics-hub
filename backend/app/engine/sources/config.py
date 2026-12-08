"""Validation and normalization of ``source_config``."""

from __future__ import annotations

from typing import Any

from app.core.errors import validation_failed
from app.engine.sources.outbound import validate_target
from app.engine.sources.types import SourceError

PULL_KEYS = {"url", "method", "interval_seconds", "timeout_seconds", "max_response_bytes"}
PROBE_KEYS = {"url", "method", "interval_seconds", "timeout_seconds", "expected_status"}
PUSH_KEYS = {"rate_limit_per_second"}

MIN_INTERVAL_SECONDS = 15
MAX_INTERVAL_SECONDS = 3600
MAX_TIMEOUT_SECONDS = 5
MAX_RESPONSE_BYTES = 256 * 1024


def _fail(message: str, field: str = "source_config") -> None:
    raise validation_failed(message, field=field)


def normalize_source_config(source_type: str, raw: Any) -> dict[str, Any] | None:
    if source_type == "push":
        if raw is None:
            return None
        if not isinstance(raw, dict):
            _fail("source_config must be an object")
        unknown = set(raw) - PUSH_KEYS
        if unknown:
            _fail(f"unsupported push source_config keys: {', '.join(sorted(unknown))}")
        rate = raw.get("rate_limit_per_second")
        if rate is not None and (not isinstance(rate, (int, float)) or rate <= 0):
            _fail("rate_limit_per_second must be positive")
        return dict(raw)

    if source_type not in {"pull", "probe"}:
        _fail("source_type must be push, pull or probe", field="source_type")
    if not isinstance(raw, dict):
        _fail("source_config is required for pull/probe receivers")

    allowed = PULL_KEYS if source_type == "pull" else PROBE_KEYS
    unknown = set(raw) - allowed
    if unknown:
        _fail(f"unsupported {source_type} source_config keys: {', '.join(sorted(unknown))}")

    url = raw.get("url")
    if not isinstance(url, str):
        _fail("source_config.url is required")
    try:
        validate_target(url)
    except SourceError as exc:
        _fail(str(exc))
    if raw.get("method", "GET") != "GET":
        _fail("only GET is supported")

    interval = raw.get("interval_seconds", 60)
    if not isinstance(interval, int) or not MIN_INTERVAL_SECONDS <= interval <= MAX_INTERVAL_SECONDS:
        _fail(f"interval_seconds must be an integer between {MIN_INTERVAL_SECONDS} and {MAX_INTERVAL_SECONDS}")

    timeout = raw.get("timeout_seconds", 5)
    if not isinstance(timeout, (int, float)) or not 1 <= timeout <= MAX_TIMEOUT_SECONDS:
        _fail(f"timeout_seconds must be between 1 and {MAX_TIMEOUT_SECONDS}")

    config: dict[str, Any] = {
        "url": url,
        "method": "GET",
        "interval_seconds": interval,
        "timeout_seconds": float(timeout),
    }
    if source_type == "pull":
        max_bytes = raw.get("max_response_bytes", MAX_RESPONSE_BYTES)
        if not isinstance(max_bytes, int) or not 1024 <= max_bytes <= MAX_RESPONSE_BYTES:
            _fail(f"max_response_bytes must be between 1024 and {MAX_RESPONSE_BYTES}")
        config["max_response_bytes"] = max_bytes
    else:
        expected = raw.get("expected_status", [200])
        if not isinstance(expected, list) or not expected:
            _fail("expected_status must be a non-empty list")
        codes: list[int] = []
        for code in expected:
            if not isinstance(code, int) or not 100 <= code <= 599:
                _fail("expected_status entries must be HTTP status codes")
            codes.append(code)
        config["expected_status"] = sorted(set(codes))
    return config


def interval_and_timeout(source_config: dict[str, Any]) -> tuple[float, float]:
    return (
        float(source_config.get("interval_seconds", 60)),
        float(source_config.get("timeout_seconds", 5)),
    )
