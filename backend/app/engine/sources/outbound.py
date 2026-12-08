"""Outbound HTTP with SSRF guards for pull/probe targets."""

from __future__ import annotations

import ipaddress
import json
import socket
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.engine.sources.types import SourceError


@dataclass(frozen=True)
class Target:
    url: str
    host: str
    port: int


def _is_blocked_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return _is_blocked_ip(address.ipv4_mapped)
    return (
        address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
    )


def validate_target(url: str, *, resolve: bool = True) -> Target:
    """Validate scheme/host and (optionally) the resolved address.

    Called both when a receiver is saved and again before every outbound
    request, so a DNS record that changes after saving is rejected at runtime.
    """
    if not isinstance(url, str) or not url.strip():
        raise SourceError("invalid_target", "url is required")
    if len(url) > 2048:
        raise SourceError("invalid_target", "url is too long")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise SourceError("invalid_target", "only http and https are allowed")
    if parts.username is not None or parts.password is not None:
        raise SourceError("invalid_target", "credentials in URLs are not allowed")
    if not parts.hostname:
        raise SourceError("invalid_target", "url must include a host")
    host = parts.hostname.rstrip(".").lower()
    if host == "kubernetes.default.svc" or host.endswith(".kubernetes.default.svc"):
        raise SourceError("invalid_target", "the Kubernetes API server is not a valid target")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise SourceError("invalid_target", "invalid port") from exc

    if resolve:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SourceError("dns_error", f"cannot resolve {host}: {exc}") from exc
        if not infos:
            raise SourceError("dns_error", f"cannot resolve {host}")
        for info in infos:
            try:
                address = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if _is_blocked_ip(address):
                raise SourceError(
                    "blocked_target",
                    f"{host} resolves to a blocked address ({address})",
                )
    return Target(url=url, host=host, port=port)


async def fetch_json(
    url: str,
    *,
    timeout_seconds: float,
    max_response_bytes: int,
) -> Any:
    """GET a JSON object/array, refusing redirects and oversized bodies."""
    validate_target(url)
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream("GET", url) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    raise SourceError(
                        "http_status",
                        f"target returned HTTP {response.status_code}",
                    )
                content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
                if content_type not in {"application/json", "application/x-json"}:
                    raise SourceError(
                        "not_json",
                        f"expected application/json, got {content_type or 'none'}",
                    )
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_response_bytes:
                        raise SourceError(
                            "response_too_large",
                            f"response exceeds {max_response_bytes} bytes",
                        )
                    chunks.append(chunk)
    except httpx.TimeoutException as exc:
        raise SourceError("timeout", str(exc)) from exc
    except httpx.HTTPError as exc:
        raise SourceError("connection_error", str(exc)) from exc

    raw = b"".join(chunks)
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError("invalid_json", f"invalid JSON: {exc}") from exc
    if not isinstance(payload, (dict, list)):
        raise SourceError("invalid_json", "target must return a JSON object or array")
    return payload


async def probe_target(
    url: str,
    *,
    timeout_seconds: float,
) -> tuple[bool, float, int, str | None]:
    """Return ``(reachable, duration_seconds, status_code, error)``.

    ``reachable`` only describes the transport; whether the status code is
    expected is decided by the caller so a 500 still produces ``probe_success=0``
    with a real status code.
    """
    validate_target(url)
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream("GET", url) as response:
                duration = time.monotonic() - started
                return True, duration, response.status_code, None
    except httpx.TimeoutException as exc:
        return False, time.monotonic() - started, 0, f"timeout: {exc}"
    except httpx.HTTPError as exc:
        return False, time.monotonic() - started, 0, f"connection_error: {exc}"
