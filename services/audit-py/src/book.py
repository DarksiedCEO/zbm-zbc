"""The jobs as the log tells them. ``apply`` is the ONLY thing that changes a job: live after a commit, and again at
every start.

The log and the ledger carry ids, codes, hashes and times. Names, addresses, prices, findings and tokens are in the
kept files, which can be deleted; a log line is for ever."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from causes import OF_THE_STATE
from clock import parse_iso
from errors import BrokenLog
from restored import WORDS as FROM_BEFORE
from restored import Lost
from states import AUDIT, DELIVERED, DELIVERY, DOCUMENT, ENDS, PAYMENT, RELEASE, TAKEN, allowed_moves

_MOVES = allowed_moves()


@dataclass
class Call:
    """One outside call: intended, and perhaps answered (``yes``, ``no``, ``later``)."""

    at: datetime | None
    request: str | None
    answer: str | None = None
    code: str = ""
    facts: dict = field(default_factory=dict)
    mark: str = ""  # intended after a restore: its name at the mail provider may be taken by a lost one


@dataclass
class Link:
    token_sha256: str
    report_sha256: str
    request: str  # the kept file with the token
    expires_at: datetime
    ended: bool = False
    opened: bool = False


@dataclass
class PayLink:
    token_sha256: str
    request: str  # the kept file with the token
    address: int  # ``Job.addresses`` when it was made: whom it is for
    day: int  # whole days in PAYMENT until then
    opened: bool = False


@dataclass
class AndreMail:
    n: int
    seq: int
    items: list
    at: datetime | None = None


@dataclass
class Act:
    what: str
    sha256: str | None
    reason: str


@dataclass
class Job:
    id: str
    order_id: str
    client: str
    product: str
    order_sha: str
    since: datetime | None  # in this state; None: not known yet, see Book._when
    state: str = TAKEN
    n: int = 0  # moves made
    money_seen: bool = False  # never goes back
    cancelled: bool = False
    cancelled_first: bool = False  # by the log, before any money was seen
    act: Act | None = None  # Andre's word in this state
    again_for: int | None = None  # the hold that his ``continue`` was for
    requests: dict[str, str] = field(default_factory=dict)  # the ids of acts that were done -> what was in them
    acts: int = 0  # Andre's acts so far; the next one carries acts + 1
    last_act: dict | None = None
    contact_sha: str | None = None  # the corrected address; None: the one in the order
    addresses: int = 0
    link: Link | None = None  # the newest one; every earlier one has ended
    links: int = 0
    pay: PayLink | None = None  # the newest payment link
    send_again: bool = False
    turned_away: datetime | None = None  # since when his presses get no payment page
    was_silent: str | None = None  # the last one that did not answer
    silences: int = 0  # how many times one of them fell silent
    was_paid: bool = False
    paid_at: datetime | None = None  # when the audit began, for the first time
    stopped: bool = False  # Andre stopped it, for good
    words: int = 0  # acts and wishes so far: the worker sees that a new one came in
    rejects: int = 0
    hold: str | None = None
    hold_no: int = 0  # the number of the record that set it
    hold_detail: str = ""
    hold_since: datetime | None = None
    held: timedelta = timedelta(0)  # in this state: a deadline does not run during a hold
    silent: str | None = None  # who does not answer
    silent_since: datetime | None = None
    calls: dict[str, Call] = field(default_factory=dict)
    tries: dict[str, int] = field(default_factory=dict)
    alerts: dict[str, str] = field(default_factory=dict)  # every cause there ever was, and its last day
    stands: dict[str, str] = field(default_factory=dict)  # the causes of now, as recorded -> which thing it is about
    legal_ref: dict | None = None
    msa_ref: dict | None = None
    invoice: str | None = None
    invoice_sha: str | None = None
    invoice_void: bool = False
    result_sha: str | None = None
    report_sha: str | None = None
    complete: str | None = None  # the report's own word: did it judge everything? yes, partly, no
    kept_since: datetime | None = None  # the keeping time counts from here: a new link to the same person moves nothing
    delivered: bool = False  # once, for good
    money_word: str = ""  # Finance's last words about the money, and a seal of the amounts
    money_mark: str = ""
    money_no: int = 0  # the record of the last change of its state or its amounts
    money_moved: datetime | None = None
    finding: int | None = None  # the record of a money movement after the end that Andre has not seen
    trimmed: bool = False  # the keeping time is over: at most the released report is left
    wipe_due: bool = False
    wiped: bool = False
    at_rest: bool = False  # nothing about this job can change any more

    @property
    def link_lives(self) -> bool:
        """By the records alone; its time is compared where it is opened."""
        fine = self.link is not None and not self.link.ended and self.link.report_sha256 == self.report_sha
        return fine and not self.stopped and not self.wipe_due and self.state in (DELIVERY, DELIVERED)

    @property
    def pay_lives(self) -> bool:
        """May its button lead to a payment page? By the records alone."""
        fine = self.pay is not None and self.pay.address == self.addresses and self.state == PAYMENT
        return fine and not self.stopped and not self.cancelled and not self.money_seen

    @property
    def ended(self) -> bool:
        return self.state in ENDS

    @property
    def asked_again(self) -> bool:
        return self.hold is not None and self.again_for == self.hold_no

    @property
    def open(self) -> bool:
        """It may still read the client's store or site. A job that was delivered once never does again."""
        return not self.ended and not self.delivered

    def key(self, name: str) -> str:
        return f"{self.state}:{self.tries.get(self.state, 0)}:{name}"

    def _lift(self, at: datetime | None) -> None:
        for cause in (self.hold, self.hold_detail):
            self.stands.pop(cause, None)
        if self.hold_since and at:
            self.held += max(at - self.hold_since, timedelta(0))
        self.hold, self.hold_detail, self.hold_since = None, "", None


class Book:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.tokens: dict[str, str] = {}  # sha256 of every token ever published -> its job
        self.pay_tokens: dict[
            str, tuple[str, PayLink]
        ] = {}  # the same for payment links; neither opens the other's page
        self._locks: dict[str, threading.Lock] = {}
        self.desk_alerts: dict[str, str | None] = {}
        self.desk_stands: set[str] = set()
        self.rules_over: list[str] = []  # our own rules at Compliance whose date is over, as last read
        self.rules_soon: list[list[str]] = []  # [rule, the day from which it is over]: the newest ones told
        self.rules_ending: set[tuple[str, str]] = set()  # every one of them that was ever told
        self.lost = Lost()  # what a restored disk does not know any more
        self.owed: dict[tuple[str | None, str], int] = {}  # (job, cause) Andre was not told yet -> its record's number
        self.andre_mail: AndreMail | None = None  # begun, and its answer is not known
        self.andre_mails = 0
        self._seq = 0
        self._last: datetime | None = None  # the newest time in the log
        self._gap: tuple[datetime, list[Job]] | None = None  # a restore: from when on, and whose days stand still
        self._waiting: list[tuple[object, str]] = []  # times that the next record with a sure time will fill in

    def lock_of(self, job_id: str) -> threading.Lock:
        """For one look, or one press of the payment button, at a time."""
        return self._locks.setdefault(job_id, threading.Lock())

    @property
    def misses_a_time(self) -> bool:
        """A record was made without a sure time, and its date comes with the next one that has it."""
        return bool(self._waiting)

    def _when(self, obj: object, name: str, at: datetime | None) -> None:
        """A record made while the time was not sure counts from the next record that has one: never too early."""
        setattr(obj, name, at)
        if at is None:
            self._waiting.append((obj, name))

    def apply(self, rec: dict) -> None:
        self._seq = rec["seq"]
        d, at = rec["data"], parse_iso(rec["at"]) if rec["at"] is not None else None
        if at is not None and self._waiting:
            for obj, name in self._waiting:
                over = {"hold_since": "hold", "silent_since": "silent", "turned_away": "pay"}.get(
                    name
                )  # it ended before it had a time
                if getattr(obj, name) is None and (over is None or getattr(obj, over) is not None):
                    setattr(obj, name, at)
            self._waiting = []
        handler = getattr(self, f"_on_{rec['kind']}", None)
        if handler is None:
            raise BrokenLog("UNKNOWN_RECORD")
        if rec["kind"] in (
            "format",
            "beat",
            "desk_alert",
            "desk_cleared",
            "our_rules",
            "restored",
            "orders_refused",
            "andre_told",
        ):
            handler(d)
        elif rec["kind"] == "andre_mail":
            handler(d, at)
        elif rec["kind"] == "job_taken":
            j = Job(d["job"], d["order_id"], d["client"], d["product"], d["order_sha256"], at)
            self._when(j, "since", at)
            self.jobs[j.id] = j
            self.lost.orders.pop(j.id, None)
            self.owed.pop((j.id, "ORDER_LOST"), None)
        elif rec["kind"] == "lost_settled":
            self.lost.orders.pop(d["job"], None)
            self.owed.pop((d["job"], "ORDER_LOST"), None)
        elif d["job"] not in self.jobs:
            raise BrokenLog("UNKNOWN_RECORD")
        else:
            handler(self.jobs[d["job"]], d, at)
        if at is not None:
            if self._gap:
                self._stand_still(at)
            self._last = at

    def _stand_still(self, at: datetime) -> None:
        """Between the backup and the restore no order's days ran: what stood still there, and for how long,
        went with the
        disk. So a client can have a day too many, and never one too few. An order that is held stands still anyway."""
        since, jobs = self._gap
        self._gap = None
        for j in jobs:
            if j.hold is None:
                j.held += max(at - since, timedelta(0))

    def _on_format(self, d: dict) -> None: ...

    def _on_beat(self, d: dict) -> None: ...

    def _on_orders_refused(self, d: dict) -> None: ...

    def _on_job_taken(self) -> None: ...

    def _on_lost_settled(self) -> None: ...

    def _on_desk_alert(self, d: dict) -> None:
        self.desk_alerts[d["code"]] = d["day"]
        self.desk_stands.add(d["code"])
        self.owed[(None, d["code"])] = self._seq

    def _on_desk_cleared(self, d: dict) -> None:
        self.desk_stands.discard(d["code"])

    def _on_our_rules(self, d: dict) -> None:
        if set(d["over"]) - set(self.rules_over):
            self.owed[(None, "OUR_RULE_IS_OVER")] = self._seq
        self.rules_over = d["over"]
        if d["soon"]:
            self.rules_soon = d["soon"]
            self.rules_ending |= {(r, day) for r, day in d["soon"]}
            self.owed[(None, "OUR_RULE_ENDS_SOON")] = self._seq

    def _on_andre_mail(self, d: dict, at: datetime | None) -> None:
        self.andre_mails, self.andre_mail = d["n"], AndreMail(d["n"], self._seq, d["items"])
        self._when(self.andre_mail, "at", at)

    def _on_andre_told(self, d: dict) -> None:
        m, self.andre_mail = self.andre_mail, None
        for job, cause, *_ in m.items if m and m.n == d["n"] and d["told"] else ():
            if self.owed.get((job, cause), m.seq + 1) < m.seq:  # one that came again since is owed again
                del self.owed[(job, cause)]

    def _on_moved(self, j: Job, d: dict, at: datetime | None) -> None:
        if (j.state, d["to"]) not in _MOVES or d["from"] != j.state or d["n"] != j.n + 1:
            raise BrokenLog("MOVE_NOT_ALLOWED")
        if (j.state, d["to"]) == (RELEASE, AUDIT):
            j.rejects += 1
            j.result_sha = j.report_sha = j.complete = None
            for s in (AUDIT, DOCUMENT, RELEASE):
                j.tries[s] = j.tries.get(s, 0) + 1
        j._lift(at)
        for cause in OF_THE_STATE:
            j.stands.pop(cause, None)
        j.state, j.n, j.held = d["to"], d["n"], timedelta(0)
        self._when(j, "since", at)
        if j.state == AUDIT and not j.was_paid:
            j.was_paid = True
            self._when(j, "paid_at", at)
        j.was_silent = j.silent or j.was_silent
        j.act, j.again_for, j.silent, j.silent_since, j.turned_away = None, None, None, None, None
        j.stands.pop("PROVIDER_SILENT", None)
        j.send_again = False
        j.delivered = j.delivered or j.state == DELIVERED
        if j.state == DELIVERED and j.kept_since is None:
            self._when(j, "kept_since", at)
        if j.state not in (DELIVERY, DELIVERED):
            self._end_link(j)

    def _on_restored(self, d: dict) -> None:
        self.lost.restored(d, [j.id for j in self.jobs.values() if not j.ended])
        self.owed[(None, "RESTORED")] = self._seq
        if self._last is not None:
            self._gap = (self._last, [j for j in self.jobs.values() if not j.ended])
        self.owed |= {(job, "ORDER_LOST"): self._seq for job in d["orders"]}

    def _on_doubt_over(self, j: Job, d: dict, at: datetime | None) -> None:
        self.lost.doubt.discard(j.id)

    def _on_intended(self, j: Job, d: dict, at: datetime | None) -> None:
        c = j.calls[d["key"]] = Call(at, d["request"], mark=self.lost.mark)
        self._when(c, "at", at)

    def _on_answered(self, j: Job, d: dict, at: datetime | None) -> None:
        c = j.calls[d["key"]]
        c.answer, c.code, c.facts = d["answer"], d["code"], d["facts"]
        if d["answer"] == "yes" and re.match(PAYMENT + r":\d+:(page|replace)\d", d["key"]):
            self.lost.maybe_run.discard(j.id)
        for name in ("invoice", "invoice_sha", "result_sha", "report_sha", "complete"):
            if name in d["facts"]:
                setattr(j, name, d["facts"][name])

    def _on_measured(self, j: Job, d: dict, at: datetime | None) -> None:
        """At the payment button: a question without an effect, so one record holds it and its answer."""
        c = j.calls[d["key"]] = Call(at, None)
        self._when(c, "at", at)
        c.answer, c.code, c.facts = d["answer"], d["code"], d["facts"]

    _on_known_sent = _on_measured  # before a restore: one record holds the mail and that it went out

    def _on_again(self, j: Job, d: dict, at: datetime | None) -> None:
        if j.hold_detail in FROM_BEFORE:  # his word was about that, and not about another hold
            self.lost.decided(j.id, j.state)
        j.tries[j.state] = j.tries.get(j.state, 0) + 1
        self._end_link(j)
        j._lift(at)

    def _on_contract(self, j: Job, d: dict, at: datetime | None) -> None:
        j.legal_ref, j.msa_ref = d["legal_ref"], d["msa_ref"]

    def _on_held(self, j: Job, d: dict, at: datetime | None) -> None:
        j._lift(at)
        j.hold, j.hold_detail, j.hold_no = d["code"], d["detail"], self._seq
        self._when(j, "hold_since", at)

    def _on_lifted(self, j: Job, d: dict, at: datetime | None) -> None:
        j._lift(at)

    def _on_silent(self, j: Job, d: dict, at: datetime | None) -> None:
        if j.silent is None:
            self._when(j, "silent_since", at)
            j.silences += 1
        j.silent = d["who"]

    def _on_heard(self, j: Job, d: dict, at: datetime | None) -> None:
        j.was_silent, j.silent, j.silent_since = j.silent or j.was_silent, None, None
        j.stands.pop("PROVIDER_SILENT", None)

    def _on_turned_away(self, j: Job, d: dict, at: datetime | None) -> None:
        self._when(j, "turned_away", at)

    def _on_page_again(self, j: Job, d: dict, at: datetime | None) -> None:
        j.turned_away = None

    def _on_money_seen(self, j: Job, d: dict, at: datetime | None) -> None:
        j.money_seen = True

    def _on_alert(self, j: Job, d: dict, at: datetime | None) -> None:
        j.alerts[d["code"]], j.stands[d["code"]] = d["day"], d.get("of", "")
        self.owed[(j.id, d["code"])] = self._seq

    def _on_cleared(self, j: Job, d: dict, at: datetime | None) -> None:
        for cause in d["codes"]:
            j.stands.pop(cause, None)

    def _on_cancel(self, j: Job, d: dict, at: datetime | None) -> None:
        j.cancelled_first = j.cancelled_first or not (j.cancelled or j.money_seen)
        j.cancelled, j.words = True, j.words + 1
        self.lost.acted(j.id, "cancel")

    @staticmethod
    def _requested(j: Job, d: dict) -> None:
        if "request" in d:
            name, mark = d["request"]
            j.requests[name] = mark

    def _on_act(self, j: Job, d: dict, at: datetime | None) -> None:
        j.words, j.acts, j.last_act = j.words + 1, j.acts + 1, d
        self._requested(j, d)
        if d["act"] != "continue":  # that one counts when the worker takes it up
            self.lost.acted(j.id, d["act"])
        if d["act"] == "continue":
            j.again_for = d["hold"]
        elif d["act"] == "seen":
            j.finding = None
        else:
            j.stopped = j.stopped or d["act"] == "stop"
            j.act = Act(d["act"], d["sha256"], d["reason"])

    def _on_address(self, j: Job, d: dict, at: datetime | None) -> None:
        j.words, j.acts, j.last_act = j.words + 1, j.acts + 1, d
        self._requested(j, d)
        self.lost.acted(j.id, "address")
        j.contact_sha, j.addresses = d["contact"], j.addresses + 1
        if d["reason"] != "NEW_LINK":  # another person may read it, for the whole time
            j.kept_since = None
        if j.state in (DELIVERY, DELIVERED):  # new keys: a new link and a new message
            j.tries[DELIVERY] = j.tries.get(DELIVERY, 0) + 1
            j.send_again = j.state == DELIVERED
            self._end_link(j)
            if j.hold == "DELIVERY_REFUSED":
                j._lift(at)

    def _end_link(self, j: Job) -> None:
        if j.link:
            j.link.ended = True

    def _on_link_published(self, j: Job, d: dict, at: datetime | None) -> None:
        j.link = Link(d["token_sha256"], d["report_sha256"], d["request"], parse_iso(d["expires_at"]))
        j.links += 1
        self.tokens[d["token_sha256"]] = j.id

    def _on_link_ended(self, j: Job, d: dict, at: datetime | None) -> None:
        self._end_link(j)

    def _on_link_opened(self, j: Job, d: dict, at: datetime | None) -> None:
        if j.link:
            j.link.opened = True

    def _on_pay_link(self, j: Job, d: dict, at: datetime | None) -> None:
        j.pay = PayLink(d["token_sha256"], d["request"], d["address"], d["day"])
        self.pay_tokens[d["token_sha256"]] = (j.id, j.pay)

    def _on_pay_opened(self, j: Job, d: dict, at: datetime | None) -> None:
        if j.pay:
            j.pay.opened = True

    def _on_invoice_void(self, j: Job, d: dict, at: datetime | None) -> None:
        j.invoice_void = True

    def _on_money(self, j: Job, d: dict, at: datetime | None) -> None:
        moved = bool(j.money_word) or d["seen"]  # the first words are news only when money was there
        if (j.money_word.partition("/")[0], j.money_mark) != (d["word"].partition("/")[0], d["mark"]):
            j.money_no = self._seq
        j.money_word, j.money_mark = d["word"], d["mark"]
        if moved:
            self._when(j, "money_moved", at)
            if j.ended:
                j.finding = self._seq

    def _on_trimmed(self, j: Job, d: dict, at: datetime | None) -> None:
        j.trimmed = True

    def _on_at_rest(self, j: Job, d: dict, at: datetime | None) -> None:
        j.at_rest = True
        self.owed = {(job, cause): seq for (job, cause), seq in self.owed.items() if job != j.id}

    def _on_wipe_due(self, j: Job, d: dict, at: datetime | None) -> None:
        j.wipe_due = True

    def _on_wiped(self, j: Job, d: dict, at: datetime | None) -> None:
        j.wiped = True
