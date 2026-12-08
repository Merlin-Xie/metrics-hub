"""A deliberately small JSONPath subset.

Supported syntax:

- ``$``          root
- ``$.a.b``      object member access
- ``$.a[0]``     array index
- ``$.a[*]``     one-level array fan-out

Filters, recursive descent, unions and slices are rejected.  This keeps the
mapping language predictable and cheap to evaluate on every event.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


class JsonPathError(ValueError):
    pass


@dataclass(frozen=True)
class Token:
    kind: str  # "key" | "index" | "wildcard"
    value: str | int | None = None


@dataclass(frozen=True)
class JsonPath:
    raw: str
    tokens: tuple[Token, ...]

    @property
    def has_wildcard(self) -> bool:
        return any(token.kind == "wildcard" for token in self.tokens)

    @property
    def ends_with_wildcard(self) -> bool:
        return bool(self.tokens) and self.tokens[-1].kind == "wildcard"


def parse(raw: str) -> JsonPath:
    if not isinstance(raw, str) or not raw.startswith("$"):
        raise JsonPathError("JSONPath must start with '$'")
    tokens: list[Token] = []
    pos = 1
    while pos < len(raw):
        char = raw[pos]
        if char == ".":
            match = _KEY_RE.match(raw, pos + 1)
            if not match:
                raise JsonPathError(f"invalid member access at position {pos}: {raw!r}")
            tokens.append(Token("key", match.group(0)))
            pos = match.end()
        elif char == "[":
            if raw.startswith("[*]", pos):
                tokens.append(Token("wildcard"))
                pos += 3
            else:
                match = re.match(r"\[(\d+)\]", raw[pos:])
                if not match:
                    raise JsonPathError(f"invalid array access at position {pos}: {raw!r}")
                tokens.append(Token("index", int(match.group(1))))
                pos += match.end()
        else:
            raise JsonPathError(f"unexpected character {char!r} at position {pos}: {raw!r}")
    if pos != len(raw):
        raise JsonPathError(f"trailing characters in JSONPath: {raw!r}")
    return JsonPath(raw=raw, tokens=tuple(tokens))


def evaluate(path: JsonPath, data: Any) -> list[Any]:
    current: list[Any] = [data]
    for token in path.tokens:
        if token.kind == "key":
            current = [
                item[token.value]
                for item in current
                if isinstance(item, dict) and token.value in item
            ]
        elif token.kind == "index":
            index = int(token.value or 0)
            current = [
                item[index] for item in current if isinstance(item, list) and index < len(item)
            ]
        else:  # wildcard
            next_values: list[Any] = []
            for item in current:
                if isinstance(item, list):
                    next_values.extend(item)
            current = next_values
    return current


MISSING = object()


def extract(path: JsonPath, data: Any, default: Any = MISSING) -> Any:
    values = evaluate(path, data)
    if not values:
        return default
    if len(values) == 1:
        return values[0]
    return values
