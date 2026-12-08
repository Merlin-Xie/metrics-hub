"""Shared value objects for pull/probe."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ProbeResult:
    receiver_id: str
    target: str
    success: bool
    duration_seconds: float
    status_code: int
    last_check_at: int
    last_error: str | None = None


class SourceError(Exception):
    """A pull/probe failure that should be logged but must not crash the scheduler."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
