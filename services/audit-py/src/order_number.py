"""The number of an order, AJ-1F2E3D4C5B6A: made here, typed by people, and read back from papers. One function reads it
everywhere, as Legal does: other shapes of the same letters, blanks around it and small letters are the same number."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_NUMBER = re.compile(r"AJ-[0-9A-F]{12}\Z")


def of(job_id: str) -> str:
    return "AJ-" + job_id[3:15].upper()


def read(text: Any) -> str | None:
    """None: this is no order number."""
    if not isinstance(text, str) or len(text) > 100:
        return None
    clean = " ".join(unicodedata.normalize("NFKC", text).split()).upper()
    return clean if _NUMBER.match(clean) else None
