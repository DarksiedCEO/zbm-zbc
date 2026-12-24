"""The jobs as the log tells them. ``apply`` is the ONLY thing that changes a job: live after a commit, and again at every start.

The log and the ledger carry ids, codes, hashes and times. Names, addresses, prices, findings and tokens are in the kept files,
which can be deleted; a log line is for ever."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from clock import parse_iso
from errors import BrokenLog
from states import AUDIT, DELIVERED, DOCUMENT, ENDS, RELEASE, TAKEN, allowed_moves

_MOVES = allowed_moves()


@dataclass
class Call:
    """One outside call: intended, and perhaps answered (``yes``, ``no``, ``later``)."""
    at: datetime
    request: Optional[str]
    answer: Optional[str] = None
    code: str = ""
    facts: dict = field(default_factory=dict)


@dataclass
class Act:
    what: str
    sha256: Optional[str]
    reason: str


@dataclass
class Job:
    id: str
    order_id: str
    client: str
    product: str
    order_sha: str
    since: datetime                              # in this state
    state: str = TAKEN
    n: int = 0                                   # moves made
    money_seen: bool = False                     # never goes back
    cancelled: bool = False
    act: Optional[Act] = None                    # Andre's word in this state
    asked_again: bool = False
    words: int = 0                               # acts and wishes so far: the worker sees that a new one came in
    rejects: int = 0
    hold: Optional[str] = None
    hold_detail: str = ""
    hold_since: Optional[datetime] = None
    held: timedelta = timedelta(0)               # in this state: a deadline does not run during a hold
    silent: Optional[str] = None                 # who does not answer
    silent_since: Optional[datetime] = None
    calls: dict[str, Call] = field(default_factory=dict)
    tries: dict[str, int] = field(default_factory=dict)
    alerts: dict[str, str] = field(default_factory=dict)
    legal_ref: Optional[dict] = None
    invoice: Optional[str] = None
    invoice_sha: Optional[str] = None
    result_sha: Optional[str] = None
    report_sha: Optional[str] = None
    wiped: bool = False

    @property
    def ended(self) -> bool:
        return self.state in ENDS

    @property
    def open(self) -> bool:
        return not self.ended and self.state != DELIVERED

    def key(self, name: str) -> str:
        return f"{self.state}:{self.tries.get(self.state, 0)}:{name}"

    def _lift(self, at: datetime) -> None:
        if self.hold_since:
            self.held += at - self.hold_since
        self.hold, self.hold_detail, self.hold_since = None, "", None


class Book:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.latest: Optional[datetime] = None

    def apply(self, rec: dict) -> None:
        d, at = rec["data"], parse_iso(rec["at"])
        self.latest = max(at, self.latest or at)
        if rec["kind"] == "job_taken":
            self.jobs[d["job"]] = Job(d["job"], d["order_id"], d["client"], d["product"], d["order_sha256"], at)
            return
        handler = getattr(self, f"_on_{rec['kind']}", None)
        if handler is None or d["job"] not in self.jobs:
            raise BrokenLog("UNKNOWN_RECORD")
        handler(self.jobs[d["job"]], d, at)

    def _on_moved(self, j: Job, d: dict, at: datetime) -> None:
        if (j.state, d["to"]) not in _MOVES or d["from"] != j.state or d["n"] != j.n + 1:
            raise BrokenLog("MOVE_NOT_ALLOWED")
        if (j.state, d["to"]) == (RELEASE, AUDIT):
            j.rejects += 1
            j.result_sha = j.report_sha = None
            for s in (AUDIT, DOCUMENT, RELEASE):
                j.tries[s] = j.tries.get(s, 0) + 1
        j._lift(at)
        j.state, j.n, j.since, j.held = d["to"], d["n"], at, timedelta(0)
        j.act, j.asked_again, j.silent, j.silent_since = None, False, None, None

    def _on_intended(self, j: Job, d: dict, at: datetime) -> None:
        j.calls[d["key"]] = Call(at, d["request"])

    def _on_answered(self, j: Job, d: dict, at: datetime) -> None:
        c = j.calls[d["key"]]
        c.answer, c.code, c.facts = d["answer"], d["code"], d["facts"]
        for name in ("invoice", "invoice_sha", "result_sha", "report_sha"):
            if name in d["facts"]:
                setattr(j, name, d["facts"][name])

    def _on_again(self, j: Job, d: dict, at: datetime) -> None:
        if d["new_try"]:
            j.tries[j.state] = j.tries.get(j.state, 0) + 1
            j._lift(at)
        j.asked_again = False

    def _on_contract(self, j: Job, d: dict, at: datetime) -> None:
        j.legal_ref = d["legal_ref"]

    def _on_held(self, j: Job, d: dict, at: datetime) -> None:
        j._lift(at)
        j.hold, j.hold_detail, j.hold_since = d["code"], d["detail"], at

    def _on_lifted(self, j: Job, d: dict, at: datetime) -> None:
        j._lift(at)

    def _on_silent(self, j: Job, d: dict, at: datetime) -> None:
        j.silent, j.silent_since = d["who"], j.silent_since or at

    def _on_heard(self, j: Job, d: dict, at: datetime) -> None:
        j.silent = j.silent_since = None

    def _on_money_seen(self, j: Job, d: dict, at: datetime) -> None:
        j.money_seen = True

    def _on_alert(self, j: Job, d: dict, at: datetime) -> None:
        j.alerts[d["code"]] = d["day"]

    def _on_cancel(self, j: Job, d: dict, at: datetime) -> None:
        j.cancelled, j.words = True, j.words + 1

    def _on_act(self, j: Job, d: dict, at: datetime) -> None:
        j.words += 1
        if d["act"] == "continue":
            j.asked_again = True
        else:
            j.act = Act(d["act"], d["sha256"], d["reason"])

    def _on_wiped(self, j: Job, d: dict, at: datetime) -> None:
        j.wiped = True
