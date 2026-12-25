"""Where in this service an error came from, for a log line that must hold no value."""

from __future__ import annotations

import re
import traceback
from pathlib import Path

_SRC = Path(__file__).resolve().parent


def where(exc: BaseException) -> str:
    """``module:function:line`` of the innermost frame inside this service's source (no message, no values)."""
    best = "unknown"
    for fr in traceback.extract_tb(exc.__traceback__):
        try:
            rel = Path(fr.filename).resolve().relative_to(_SRC)
        except ValueError:
            continue
        mod = ".".join(rel.with_suffix("").parts)
        if re.fullmatch(r"[A-Za-z0-9_.]{1,80}", mod) and re.fullmatch(r"[A-Za-z0-9_<>]{1,80}", fr.name or ""):
            best = f"{mod}:{fr.name}:{fr.lineno}"
    return best
