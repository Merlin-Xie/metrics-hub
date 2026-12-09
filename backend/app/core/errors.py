"""Application errors with stable, client-facing codes."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 422,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return {"error": body}


def bad_request(code: str, message: str, details: list[dict[str, Any]] | None = None) -> AppError:
    return AppError(code, message, status_code=400, details=details)


def not_found(code: str, message: str) -> AppError:
    return AppError(code, message, status_code=404)


def conflict(code: str, message: str, details: list[dict[str, Any]] | None = None) -> AppError:
    return AppError(code, message, status_code=409, details=details)


def unauthorized(message: str = "missing or invalid bearer token") -> AppError:
    return AppError("unauthorized", message, status_code=401)


def payload_too_large() -> AppError:
    return AppError("payload_too_large", "request body exceeds the 1 MiB limit", status_code=413)


def internal_error(code: str, message: str) -> AppError:
    return AppError(code, message, status_code=500)


def mapping_failed(message: str, details: list[dict[str, Any]] | None = None) -> AppError:
    return AppError("mapping_failed", message, status_code=422, details=details)


def validation_failed(
    message: str,
    details: list[dict[str, Any]] | None = None,
    *,
    field: str | None = None,
) -> AppError:
    if field is not None and details is None:
        details = [{"path": field, "reason": message}]
    return AppError("validation_failed", message, status_code=422, details=details)
