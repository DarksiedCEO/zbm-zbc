"""What comes in from a person: one strict rule each, used wherever it comes in.

An address is what a mail server can deliver to and an eye can check: visible ASCII, a domain with a dot in its ASCII
form (``xn--`` for others). A character that nobody sees would make another address of it, and the mail "delivered".

A client id is used by every service, so it has the strictest form of all of them: Legal refuses one that holds an IP
address, and the scanner scans no store for its own test tenant.

JSON: a name that is there twice, NaN, Infinity and a number that is too large to be one are refused, not read as
something else."""

from __future__ import annotations

import json
import math
import re
from typing import Any

_LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_ADDRESS = re.compile(
    rf"(?=.{{3,254}}\Z)(?=[^@]{{1,64}}@){_LOCAL}@(?:{_LABEL}\.)+(?:[A-Za-z]{{2,63}}|xn--[A-Za-z0-9-]{{1,59}})\Z"
)
_CLIENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_IPV4 = re.compile(r"(?<![0-9])([0-9]{1,3})([.-])([0-9]{1,3})\2([0-9]{1,3})\2([0-9]{1,3})(?![0-9])")
NOT_CLIENTS = frozenset({"fixture-pool"})  # the scanner's own test tenant


def is_address(v: Any) -> bool:
    return isinstance(v, str) and _ADDRESS.match(v) is not None


def is_client(v: Any) -> bool:
    if not isinstance(v, str) or not _CLIENT.match(v) or v.lower() in NOT_CLIENTS:
        return False
    return not any(all(int(m[i]) <= 255 for i in (1, 3, 4, 5)) for m in _IPV4.finditer(v))


def read_json(raw: bytes | str) -> Any:
    """ValueError: it cannot be read as one thing only."""

    def once(pairs: list[tuple[str, Any]]) -> dict:
        got = dict(pairs)
        if len(got) != len(pairs):
            raise ValueError("a name is there twice")
        return got

    def number(text: str) -> float:
        n = float(text)
        if not math.isfinite(n):
            raise ValueError("this is no number")
        return n

    def never(text: str) -> None:
        raise ValueError("this is no number")

    return json.loads(raw, object_pairs_hook=once, parse_float=number, parse_constant=never)


def is_finite(v: Any) -> bool:
    """Can it be written as JSON? An order can come from our own program too, not only as text."""
    try:
        json.dumps(v, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return False
    return True
