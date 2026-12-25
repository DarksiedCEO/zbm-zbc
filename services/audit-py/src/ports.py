"""What the job asks of its neighbours, and the only answers there are (design, rule 3: no answer is not a no).

A call returns (yes), raises ``No(code)``, ``NotYet(code)`` (somebody has to do something first) or ``Silent``
(timeout, 5xx, a body that cannot be read: it may or may not have taken effect). Text from outside is data: only the
named fields are read, and a code that is not a short fixed word becomes ``REFUSED``.

The real clients are the ``net_`` files; the tests bring stand-ins of the others. No call here
has a place for Andre's approval token, and none may get one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

# What can be wrong in our own setup of the scan. Found before the invoice (``Audit.ready``); after the payment each of
# them would mean: he has paid and gets no report. The first three are about the way to the orchestrator, the others
# are its own words (``DryRunResult`` there).
SCAN_SETUP = frozenset(
    {
        "ORCHESTRATOR_REFUSED",
        "ORCHESTRATOR_NOT_BY_THE_EDGE",
        "DRY_RUN_OFF",
        "LEDGER_REFUSED",
        "LEDGER_ROUTE_REFUSED",
        "LEDGER_BROKEN",
        "LEDGER_UNREADABLE",
        "DETECTION_REFUSED",
        "DETECTION_ROUTE_REFUSED",
        "DETECTION_UNREADABLE",
    }
)
SCAN_SILENT = {"LEDGER_SILENT": "ledger", "DETECTION_SILENT": "detection"}  # a neighbour that gave it no answer

_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,48}\Z")


def code(value: Any) -> str:
    return value if isinstance(value, str) and _CODE.match(value) else "REFUSED"


class No(Exception):
    def __init__(self, why: str):
        self.code = code(why)
        super().__init__(self.code)


class NotYet(Exception):
    """``wait``: nothing was begun, and asking again before that is of no use. ``seconds_left``: of a read that goes on."""

    def __init__(self, why: str, wait: timedelta | None = None, alert: bool = True, seconds_left: int | None = None):
        self.code, self.wait, self.alert, self.seconds_left = code(why), wait, alert, seconds_left
        super().__init__(self.code)


class Silent(Exception):
    """``NO_ANSWER`` is for a timeout, no connection or a 5xx: the neighbour itself is in trouble. Any other code is
    about this one question."""

    def __init__(self, why: str = "NO_ANSWER"):
        self.code = code(why)
        super().__init__(self.code)


class NotAskedAgain(Silent):
    """This neighbour did not answer another job a moment ago: in the same round it is not asked again."""


class NewTry(Exception):
    """An audit was interrupted at its owner and ended without a result: a new try may start."""


class Legal(Protocol):
    def accepted(self, client: str) -> dict: ...


class Compliance(Protocol):
    def request(self, request_id: str, client: str, facts: dict) -> dict: ...
    def read(self, client: str) -> dict: ...


class Finance(Protocol):
    def draft(self, request_id: str, body: dict) -> dict: ...
    def page(self, request_id: str, invoice_id: str) -> dict: ...
    def replace(self, request_id: str, invoice_id: str) -> dict: ...  # closes the open page, gives a new one
    def close_pages(self, request_id: str, invoice_id: str) -> dict: ...  # {"pages": closed | paid | being_paid}
    def status(self, invoice_id: str) -> dict: ...
    def find(self, request_id: str) -> dict: ...  # a read: is there an invoice for this request id?
    def setup(
        self, limit: float | None = None
    ) -> dict: ...  # its own payment setup: Stripe's return addresses, and whether Stripe's events come


class Portal(Protocol):
    origin: str  # where clients open their links

    heard: Callable[[], bool]  # can its question reach this desk now?

    def wrong(
        self, limit: float | None = None
    ) -> list[str]: ...  # what a client would find closed: words of net_portal.PORTAL_WRONG


class Mail(Protocol):
    def compose(self, kind: str, data: dict) -> dict[str, str]: ...  # its words, saved before the first try
    def send(self, key: str, body: dict) -> dict: ...


class Files(Protocol):
    """Lane D's ``KeptFiles``, through ``local_parts.LocalFiles``."""

    def put(self, job: str, kind: str, data: bytes) -> str: ...
    def get(self, job: str, kind: str, sha256: str) -> bytes: ...
    def delete_job(self, job: str) -> None: ...
    def jobs(self) -> set[str]: ...  # a look at the disk: of whom is anything left?
    def left(self, job: str) -> set[tuple[str, str]]: ...  # and what, by kind and name
    def trim_job(self, job: str, kind: str, sha256: str) -> None: ...  # everything but this one file


@dataclass(frozen=True)
class Result:
    client_id: str
    try_no: int
    source: dict  # ids only: they go into the log
    data: bytes


class Page(bytes):
    """The client's report, and its own word about itself: did it judge everything? ``yes``, ``partly``,
    ``no``; None: it does
    not say."""

    complete: str | None = None


class Audit(Protocol):
    """The plug (design section 7). ``repeatable``: the same try may be asked again and is the same audit."""

    repeatable: bool

    def check_access(self, client: str) -> bool: ...  # ready; or not yet
    def access_gone(self, client: str) -> bool: ...
    # {readable: yes|no, orders, reason}; None: nothing to measure
    def measure(self, client: str, limit: float | None = None) -> dict | None: ...
    # what would stop any audit now: words of SCAN_SETUP, SCAN_SILENT; []: nothing
    def ready(self, limit: float | None = None) -> list[str]: ...
    def run(self, client: str, job: str, try_no: int) -> Result: ...
    def document(self, client: str, result: bytes) -> bytes: ...


@dataclass(frozen=True)
class Neighbours:
    legal: Legal
    compliance: Compliance
    finance: Finance
    mail: Mail
    files: Files
    audits: dict[str, Audit]  # by product
    portal: Portal
    stripe_test: bool = False  # a sandbox: Stripe's test keys at Finance are no fault
