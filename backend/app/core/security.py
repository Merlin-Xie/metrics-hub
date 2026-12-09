"""Bearer-token generation, hashing and constant-time verification."""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_PREFIX = "mh_"


def new_token() -> str:
    """Return a new plaintext token. Only shown once, never stored."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def token_prefix(token: str) -> str:
    return token[: len(TOKEN_PREFIX) + 8]


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equal(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a, b)


def verify_token(
    presented: str,
    *,
    token_hash: str | None,
    previous_token_hash: str | None = None,
    previous_token_expires_at: int | None = None,
    now_ms: int,
) -> bool:
    presented_hash = hash_token(presented)
    if constant_time_equal(presented_hash, token_hash):
        return True
    if previous_token_hash and (
        previous_token_expires_at is None or previous_token_expires_at > now_ms
    ):
        return constant_time_equal(presented_hash, previous_token_hash)
    return False


def extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value:
        return None
    return value.strip()
