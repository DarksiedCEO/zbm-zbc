"""What the journal needs from the evidence ledger (ledger-rust ``POST /ledger/events``, ``GET /ledger/entries``): the
same id with the same content is accepted again, with other content it is a conflict (409). The HTTP client comes with
the real neighbours; this first version has none."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Protocol

DEPARTMENT = "audit_desk"
ACTOR = "audit_desk"


class LedgerSilent(Exception):
    """No answer, or none that can be read: the ledger may or may not hold the record."""


class LedgerRefused(Exception):
    """The ledger holds another record under this id, or refuses the record."""


class Ledger(Protocol):
    def record(
        self, event_id: str, event_type: str, subject_id: str, payload_sha256: str, summary: str
    ) -> datetime | None:
        """The time the ledger wrote it, when this call made a NEW record. None: it held the same record already."""
        ...

    def time(self) -> datetime | None:
        """What time it is there, by a read: nothing is recorded. None: it answers, but does not say."""
        ...

    def entries(self) -> list[dict]:
        """Every record of this department, the oldest first: event_id, event_type, subject_id, payload_sha256,
        summary."""
        ...


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def sha(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()
