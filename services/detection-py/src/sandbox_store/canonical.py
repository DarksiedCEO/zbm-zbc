"""Canonical JSON bytes, their sha256, and an atomic file write.

The same value always gives the same bytes: keys sorted, two-space indent, ASCII only, one trailing newline. Floats
are refused (money and every other number in these files is a string or an int), so no platform float formatting
can change the output.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any


class CanonicalError(ValueError):
    """A value cannot be written canonically (it holds a float or a non-JSON type)."""


def _refuse_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return
    if isinstance(value, float):
        raise CanonicalError(f"float at {path}: write money and quantities as strings or ints")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError(f"non-string key at {path}")
            _refuse_floats(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _refuse_floats(item, f"{path}[{index}]")
        return
    raise CanonicalError(f"unsupported type {type(value).__name__} at {path}")


def dumps(value: Any) -> bytes:
    """The canonical UTF-8 bytes of ``value``."""
    _refuse_floats(value)
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
    return (text + "\n").encode("ascii")


def sha256_hex(data: bytes) -> str:
    """Hex sha256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a fresh temporary file in the same directory, then rename over it.

    The temporary name is new and random, and it is opened with O_CREAT|O_EXCL|O_NOFOLLOW, so a file or symlink
    planted at a predictable ``.partial`` name is never followed or written through. On any failure (for example
    ``path`` is a directory) the temporary file is removed and the error is raised; ``path`` is left as it was.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.partial")
    fd = os.open(tmp, flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
