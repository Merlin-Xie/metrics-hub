"""Run pip with a tempfile.mkdtemp that works under the DSH Windows sandbox.

The sandbox creates directories returned by ``tempfile.mkdtemp`` with an ACL
that omits the current user, so pip cannot write into its wheel unpack
directory.  Replacing ``mkdtemp`` with a plain ``os.mkdir`` (default ACL)
before invoking pip keeps pip's own temporary files usable.

Usage (from the repository root):

    python backend/tools/pip_shim.py --python backend/.venv/Scripts/python.exe install ...
"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile


def _safe_mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | None = None) -> str:
    base = dir or tempfile.gettempdir()
    prefix = prefix or "tmp"
    suffix = suffix or ""
    for _ in range(100):
        path = os.path.join(base, f"{prefix}{secrets.token_hex(8)}{suffix}")
        try:
            # Deliberately no mode= argument: the default ACL inherits from
            # the parent and stays writable by the current user.
            os.mkdir(path)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"could not create a temporary directory under {base}")


tempfile.mkdtemp = _safe_mkdtemp

from pip._internal.cli.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
