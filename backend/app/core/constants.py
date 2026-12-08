"""Shared limits and naming constants."""

from __future__ import annotations

import re

SCHEMA_VERSION = 1

METRIC_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LABEL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

RESERVED_METRIC_PREFIXES = (
    "metrics_hub_",
    "probe_",
    "promhttp_",
    "go_",
    "process_",
    "python_",
)

RESERVED_LABEL_NAMES = frozenset({"__name__", "le", "quantile"})
RESERVED_HISTOGRAM_SUFFIXES = ("_bucket", "_sum", "_count", "_created")

DEFAULT_HISTOGRAM_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
    60.0,
    120.0,
    300.0,
)

MAX_HISTOGRAM_BUCKETS = 30
MAX_LABEL_COUNT = 16
MAX_LABEL_LENGTH = 128
MAX_OBSERVATIONS_PER_EVENT = 100
MAX_EVENT_BODY_BYTES = 1024 * 1024

WINDOW_SPECS: dict[str, tuple[int, int]] = {
    "1h": (60, 60_000),
    "24h": (288, 300_000),
    "7d": (168, 3_600_000),
}
WINDOW_MS: dict[str, int] = {window: buckets * width for window, (buckets, width) in WINDOW_SPECS.items()}

# Event times outside this range are considered a mapping error.
MIN_EVENT_TIME_MS = 946_684_800_000  # 2000-01-01T00:00:00Z
MAX_EVENT_FUTURE_MS = 24 * 60 * 60 * 1000

RETENTION_EVENT_JOURNAL_MS = 7 * 24 * 60 * 60 * 1000
RETENTION_OBSERVATIONS_MS = 7 * 24 * 60 * 60 * 1000
RETENTION_PAYLOAD_MS = 24 * 60 * 60 * 1000
