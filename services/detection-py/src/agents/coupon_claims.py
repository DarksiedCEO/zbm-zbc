"""
Lane L claim book: coupon-leak figures capped by the evidence ledger, by construction (docs/rr/coupon-leaks.md
section 6; redesign approved by Andre Dec 11 2026 20:17 PT).

Why: ``coupon_leaks.detect`` is stateless. Two reads of one code (a back-fill, a read that starts earlier, a read
cut part-way through a day) can give one surge two onsets, so two finding ids, each with a figure from the same
days' dollars. No per-read check can see what another read claimed (C8 broke twice that way). The book can: before
a figure is reported, it reads every coupon claim already on the ledger, records its own claim, reads the ledger
again and reports what the ledger order leaves for it.

The rule, per client and code key (``scope``), in ledger order (``seq``). Each claim names its finding id, its days
``lo..hi`` (UTC), the integer cents Shopify recorded on those days in the read (``rec_cents``) and the detector's
figure (``cents``). Its effective figure is

    eff = max(0, min(cents, rec_cents - sum over every OTHER finding id j of
                     max(eff of j's earlier claims whose days overlap lo..hi)))

Every reader computes the same ``eff`` from the same ledger prefix, so a racing writer is capped by ledger order,
never by who read first. Why the sum can never exceed the recorded dollars (induction on seq; S is any set of
claims with distinct finding ids, r its latest claim, O the earlier claims of other ids that overlap r): if
eff(r) > 0 then sum(S) = eff(r) + sum(S - r) <= rec(r) - sum_j max_Oj eff + sum(S - r) <= rec(r) + sum(S - r - O),
and S - r - O lies on days disjoint from r's, so by induction sum(S) <= recorded dollars on the union of S's days.
Taking each id's largest claim, the same holds for any group of ids in any arrival order, since a read's
``rec_cents`` is at most what Shopify recorded on those days (a read sees a subset of the orders).

Fail closed (C2): a ledger that cannot be read, an entry the book cannot parse, a claim the ledger did not record,
an overall deadline passed (C3) or more claims than ``max_entries`` (rt-siphon): ``ClaimsUnavailable`` with a code,
and nothing is reported. Unpriced findings need the read too: a code is reported whole or not at all.

The ledger stores only a payload hash and the summary, so the summary carries the claim: ``ll1 <scope> <finding id>
<lo> <hi> <rec_cents> <cents>``. The scope is a SHA-256 digest of the client id and the code key: no code text, no
client name, no order and no customer on the ledger. Department ``rr_store`` (detection-py's one write grant,
devtools/ledger_callers.py), event type ``rr_coupon_claim``; the department's other events are skipped.

Format and recovery (integration-7 follow-up): the number after ``ll`` is the format. A claim or void of another
format is refused with its own code and can never be voided: newer code must read it. A claim entry this format
cannot parse blocks the book, because the claims after it cannot be placed. The way out is a void entry, ``llv1
<seq> <event id> UNPARSEABLE_ENTRY <operator>``, which names that one entry. A void never touches a claim the book
can read, so it can never lift a cap. Who may write voids is not decided, so ``honour_voids`` is off and nothing in
the product sets it: until then a void on the ledger is itself refused.

One deadline covers a whole ``report`` (both reads and every record); a ledger client that takes a ``budget`` gets
what is left of it on each call.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from bisect import bisect_left, bisect_right, insort
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from agents import coupon_leaks as cl
from store_connector.ledger import takes_budget
from zbm_schema import Finding
from zbm_schema.coupons import CouponLeakRules, CouponUse

DEPARTMENT = "rr_store"
EVENT_TYPE = "rr_coupon_claim"
PREFIX = "ll1 "
EVENT_PREFIX = "rrcc1-"
DEFAULT_PAGE = 10_000                       # ledger-rust MAX_PAGE
DEFAULT_MAX_ENTRIES = 1_000_000
DEFAULT_DEADLINE_S = 20.0
# Cents up to 24 digits: 1000 uses of MAX_MONEY is under 10**21 cents. A longer figure could never be parsed back,
# so a book that read it would refuse (fail closed); it cannot arise from a schema-valid request.
_SUMMARY = re.compile(r"ll1 ([0-9a-f]{40}) (rrf1-[0-9a-f]{40}) (\d{4}-\d\d-\d\d) (\d{4}-\d\d-\d\d) "
                      r"(0|[1-9][0-9]{0,23}) (0|[1-9][0-9]{0,23})", re.ASCII)
VOID_EVENT_TYPE = "rr_coupon_claim_void"
VOID_PREFIX = "llv1 "
VOID_EVENT_PREFIX = "rrcv1-"
VOID_REASONS = ("UNPARSEABLE_ENTRY",)
_VOID_SUMMARY = re.compile(r"llv1 (0|[1-9][0-9]{0,17}) ([A-Za-z0-9._:-]{1,128}) ([A-Z_]{1,32}) "
                           r"([A-Za-z0-9][A-Za-z0-9._:-]{0,63})", re.ASCII)
_FORMAT = re.compile(r"ll(v?)([0-9]+) ", re.ASCII)       # which kind of entry a summary is, and its format


class ClaimsUnavailable(Exception):
    """Nothing may be reported: ``code`` says why (COUPON_LEDGER_UNREADABLE, COUPON_LEDGER_STATE_UNREADABLE,
    COUPON_CLAIM_NOT_RECORDED, COUPON_LEDGER_DEADLINE, COUPON_LEDGER_TOO_LARGE, COUPON_LEDGER_FORMAT_UNSUPPORTED,
    COUPON_VOID_NOT_AUTHORISED, COUPON_VOID_INVALID)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def scope_digest(client_id: str, key: str) -> str:
    """40 hex of SHA-256 over client id and code key (a newline, which neither may hold as an id, between)."""
    return hashlib.sha256(f"{client_id}\n{key}".encode("utf-8")).hexdigest()[:40]


@dataclass(frozen=True)
class Claim:
    scope: str
    finding_id: str
    lo: date
    hi: date
    rec_cents: int
    cents: int

    def summary(self) -> str:
        return f"{PREFIX}{self.scope} {self.finding_id} {self.lo.isoformat()} {self.hi.isoformat()} " \
               f"{self.rec_cents} {self.cents}"

    def event_id(self) -> str:
        """Content-derived: the same claim made again is the ledger's idempotent 200, never a second entry."""
        return EVENT_PREFIX + hashlib.sha256(self.summary().encode("ascii")).hexdigest()[:48]

    def payload(self) -> dict:
        return {"summary": self.summary()}

    @classmethod
    def parse(cls, text: object) -> "Claim":
        m = _SUMMARY.fullmatch(text) if isinstance(text, str) else None
        if m is None:
            raise ValueError("not a coupon claim summary")
        lo, hi = date.fromisoformat(m.group(3)), date.fromisoformat(m.group(4))
        if lo > hi:
            raise ValueError("a claim's first day is after its last")
        return cls(scope=m.group(1), finding_id=m.group(2), lo=lo, hi=hi, rec_cents=int(m.group(5)),
                   cents=int(m.group(6)))


@dataclass(frozen=True)
class Void:
    """An operator's record that one entry the book cannot read is to be passed over."""
    target_seq: int
    target_event_id: str
    reason: str
    operator: str

    def __post_init__(self) -> None:
        if (type(self.target_seq) is not int or self.reason not in VOID_REASONS
                or _VOID_SUMMARY.fullmatch(self.summary()) is None):
            raise ValueError("not a valid void of a coupon claim entry")

    def summary(self) -> str:
        return f"{VOID_PREFIX}{self.target_seq} {self.target_event_id} {self.reason} {self.operator}"

    def event_id(self) -> str:
        return VOID_EVENT_PREFIX + hashlib.sha256(self.summary().encode("ascii")).hexdigest()[:48]

    def subject_id(self) -> str:
        return f"seq-{self.target_seq}"

    @classmethod
    def read(cls, entry: dict) -> "Void":
        """The void a ledger entry holds; ValueError when it is not exactly what ``Void`` writes."""
        summary = entry.get("summary")
        m = _VOID_SUMMARY.fullmatch(summary) if isinstance(summary, str) else None
        if m is None:
            raise ValueError("not a void summary")
        void = cls(target_seq=int(m.group(1)), target_event_id=m.group(2), reason=m.group(3), operator=m.group(4))
        if (entry.get("kind") != "event" or entry.get("event_type") != VOID_EVENT_TYPE
                or entry.get("event_id") != void.event_id() or entry.get("subject_id") != void.subject_id()):
            raise ValueError("a void entry that contradicts itself")
        return void


class _Poison(Exception):
    """A claim entry this format cannot read: only a void passes it."""


def _unreadable(message: str) -> ClaimsUnavailable:
    return ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", message)


class _Scope:
    """One code's claims that still hold dollars, sorted by first day. A claim whose effective figure is 0 takes
    nothing from a later one, so it is not kept: what overlaps a day is then bounded by the dollars recorded on it,
    and a claim looks only at claims whose first day is near enough to reach it."""

    def __init__(self) -> None:
        self._held: list[tuple[date, int, date, str, int]] = []         # first day, seq, last day, finding id, eff
        self._widest = timedelta(0)

    def add(self, claim: Claim, seq: int) -> int:
        """Place ``claim`` in ledger order; returns its effective cents (the rule in the module docstring)."""
        first = bisect_left(self._held, claim.lo - self._widest if claim.lo - date.min > self._widest else date.min,
                            key=lambda h: h[0])
        last = bisect_right(self._held, claim.hi, key=lambda h: h[0])
        best: dict[str, int] = {}
        for _lo, _seq, hi, finding_id, eff in self._held[first:last]:
            if finding_id != claim.finding_id and claim.lo <= hi:
                best[finding_id] = max(best.get(finding_id, 0), eff)
        eff = max(0, min(claim.cents, claim.rec_cents - sum(best.values())))
        if eff:
            insort(self._held, (claim.lo, seq, claim.hi, claim.finding_id, eff))
            self._widest = max(self._widest, claim.hi - claim.lo)
        return eff


def _format_of(entry: dict) -> tuple[bool, str] | None:
    """(is a void, format number) as the entry's summary says, or None."""
    summary = entry.get("summary")
    m = _FORMAT.match(summary) if isinstance(summary, str) else None
    return (m.group(1) == "v", m.group(2)) if m else None


def _is_void(entry: dict) -> bool:
    fmt = _format_of(entry)
    return entry.get("event_type") == VOID_EVENT_TYPE or (fmt is not None and fmt[0])


def _is_claim(entry: dict) -> bool:
    return not _is_void(entry) and (entry.get("event_type") == EVENT_TYPE or _format_of(entry) is not None)


def _check_format(entry: dict) -> None:
    fmt = _format_of(entry)
    if fmt is not None and fmt[1] != "1":
        raise ClaimsUnavailable("COUPON_LEDGER_FORMAT_UNSUPPORTED", "a claim format this version does not read")


def _read_void(entry: dict) -> Void:
    _check_format(entry)
    try:
        return Void.read(entry)
    except ValueError:
        raise _unreadable("a void entry the book cannot read") from None


class ClaimBook:
    """The ledger's coupon claims, read incrementally (in order of ``seq``), and the reporting path that caps every
    figure by them. One book may serve many requests; its cache only ever grows by what the ledger appends."""

    def __init__(self, ledger, *, deadline_s: float = DEFAULT_DEADLINE_S, page: int = DEFAULT_PAGE,
                 max_entries: int = DEFAULT_MAX_ENTRIES, clock: Callable[[], float] = time.monotonic,
                 honour_voids: bool = False):
        self._ledger = ledger
        self._deadline_s = deadline_s
        self._page = page
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()         # held only to apply a page already read, never across a ledger call
        self._after: int | None = None
        self._entries = 0
        self._by_scope: dict[str, _Scope] = {}
        self._eff: dict[str, int] = {}
        self._honour_voids = honour_voids
        self._waiting: list[tuple[int, dict]] = []      # an unreadable entry and the claims and voids after it
        self._voided: dict[int, str] = {}               # seq -> event id of each entry passed over
        self._void_log: list[dict] = []

    def __repr__(self) -> str:
        return "ClaimBook()"

    # ---- reading the ledger ---------------------------------------------------------------------------------

    def sync(self) -> None:
        """Read every entry after the last one held, page by page, within one overall deadline."""
        self._sync(self._clock() + self._deadline_s)

    def _call(self, call, end: float, code: str, message: str, *args):
        """One ledger call of a request that must be over at ``end``. Any failure is one coded refusal (C2); one at
        or past the deadline is the deadline's."""
        remaining = end - self._clock()
        if remaining < 0:
            raise ClaimsUnavailable("COUPON_LEDGER_DEADLINE", "the request passed its overall deadline")
        try:
            return call(*args, budget=remaining) if takes_budget(call) else call(*args)
        except Exception:
            if self._clock() >= end:
                code, message = "COUPON_LEDGER_DEADLINE", "the request passed its overall deadline"
            raise ClaimsUnavailable(code, message) from None

    def _sync(self, end: float) -> None:
        read = getattr(self._ledger, "read_events", None)
        if read is None:                      # a record-only client
            raise ClaimsUnavailable("COUPON_LEDGER_UNREADABLE", "the ledger client cannot read")
        with self._lock:
            after = self._after
        while True:
            page = self._call(read, end, "COUPON_LEDGER_UNREADABLE", "the ledger's entries could not be read",
                              after, self._page)
            if not isinstance(page, list) or len(page) > self._page:
                raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "the ledger answered with no entry page")
            if page:
                after = self._apply(page, after)
            if len(page) < self._page:
                with self._lock:
                    self._settle()
                return

    def _apply(self, page: list, after: int | None) -> int | None:
        """Validate and apply one page read after ``after``; returns the new cursor. Entries another thread already
        applied are skipped (same ledger, same order)."""
        with self._lock:
            for entry in page:
                seq = entry.get("seq") if isinstance(entry, dict) else None
                if type(seq) is not int or seq < 0 or (after is not None and seq <= after):
                    raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "ledger entries out of order")
                after = seq
                if self._after is not None and seq <= self._after:
                    continue
                self._check_department(entry)
                if not (_is_claim(entry) or _is_void(entry)):
                    self._after = seq         # the department's other events (store reads): nothing to hold or count
                    continue
                if self._entries >= self._max_entries:
                    raise ClaimsUnavailable("COUPON_LEDGER_TOO_LARGE", "more coupon claims than the book holds")
                if self._waiting:
                    self._waiting.append((seq, entry))
                else:
                    try:
                        self._take(entry, seq)
                    except _Poison:
                        if not self._honour_voids:
                            raise _unreadable("a coupon claim entry the book cannot read") from None
                        self._waiting.append((seq, entry))
                self._entries += 1
                self._after = seq
            return after

    @staticmethod
    def _check_department(entry: dict) -> None:
        if entry.get("department") != DEPARTMENT:
            raise _unreadable("an entry from another department")

    def _take(self, entry: dict, seq: int) -> None:
        """Apply one entry in ledger order. _Poison: a claim entry that cannot be read."""
        if _is_void(entry):
            self._take_void(entry, seq)
            return
        _check_format(entry)
        try:
            claim = Claim.parse(entry.get("summary"))
        except ValueError:
            raise _Poison from None
        if (entry.get("kind") != "event" or entry.get("event_type") != EVENT_TYPE
                or entry.get("event_id") != claim.event_id() or entry.get("subject_id") != claim.finding_id):
            raise _Poison
        self._eff[claim.event_id()] = self._by_scope.setdefault(claim.scope, _Scope()).add(claim, seq)

    def _take_void(self, entry: dict, seq: int) -> None:
        if not self._honour_voids:
            raise ClaimsUnavailable("COUPON_VOID_NOT_AUTHORISED", "a void entry, and nobody may write one yet")
        void = _read_void(entry)
        if self._voided.get(void.target_seq) != void.target_event_id:
            raise ClaimsUnavailable("COUPON_VOID_INVALID", "a void that does not name an unreadable entry before it")
        self._void_log.append({"void_seq": seq, "target_seq": void.target_seq,
                               "target_event_id": void.target_event_id, "reason": void.reason,
                               "operator": void.operator})

    def _settle(self) -> None:
        """At the end of a read: apply the waiting entries in ledger order, passing over each unreadable one whose void
        has arrived. Stops with a refusal at the first that has none; it and all after it keep waiting."""
        done = 0
        try:
            for seq, entry in self._waiting:
                try:
                    self._take(entry, seq)
                except _Poison:
                    self._voided[seq] = self._void_for(seq, entry)
                done += 1
        finally:
            del self._waiting[:done]

    def _void_for(self, seq: int, entry: dict) -> str:
        """The event id of the unreadable entry ``seq`` when a later void names exactly it; otherwise a refusal."""
        voids = [_read_void(e) for s, e in self._waiting if s > seq and _is_void(e)]
        event_id = entry.get("event_id")
        if any(v.target_seq == seq and v.target_event_id == event_id for v in voids):
            return event_id
        if voids:
            raise ClaimsUnavailable("COUPON_VOID_INVALID", "no void names the unreadable entry before it")
        raise _unreadable("a coupon claim entry the book cannot read")

    def voids(self) -> list[dict]:
        """Every void the book has honoured, in ledger order: who passed over which entry, and why."""
        with self._lock:
            return [dict(v) for v in self._void_log]

    def effective(self, event_id: str) -> int | None:
        """The effective cents of a claim the book has read (None: not on the ledger as far as the book read)."""
        with self._lock:
            return self._eff.get(event_id)

    # ---- the reporting path --------------------------------------------------------------------------------

    def report(self, uses: list[CouponUse], *, client_id: str, as_of: datetime, rules: CouponLeakRules | None = None,
               request_keys: frozenset[str] | None = None) -> list[Finding]:
        """``coupon_leaks.detect``'s findings, each figure capped by the ledger. A finding left with its full figure
        is byte-for-byte the detector's; a smaller figure is ``capped_finding``'s. Raises ClaimsUnavailable (and
        reports nothing) when the ledger cannot be read or a claim is not recorded; ValueError as ``detect``."""
        end = self._clock() + self._deadline_s
        found = cl.episodes(uses, as_of=as_of, rules=rules, request_keys=request_keys)
        if not found:
            return []
        # Every finding is built before anything is recorded: a request that is refused leaves no claim behind.
        full = [cl._finding(client_id, eid, display, ep) for _key, eid, display, ep in found]
        if len({f.finding_id for f in full}) != len(full):
            raise ValueError("two surges of this request share one finding id")
        self._sync(end)
        claims: list[Claim | None] = []
        for key, _eid, _display, ep in found:
            cents = cl.figure_cents(ep)
            if cents == 0:
                claims.append(None)
                continue
            claim = Claim(scope=scope_digest(client_id, key),
                          finding_id=cl.new_finding_id(client_id, _eid, ep), lo=ep.start, hi=ep.end,
                          rec_cents=cl.recorded_cents(ep), cents=cents)
            claims.append(claim)
            if self.effective(claim.event_id()) is not None:
                continue                      # already on the ledger: its place in ledger order stands
            # LedgerNotRecorded, LedgerConflict, or anything else: nothing is reported
            self._call(self._ledger.record, end, "COUPON_CLAIM_NOT_RECORDED", "the ledger did not record a claim",
                       claim.event_id(), EVENT_TYPE, claim.finding_id, claim.payload(), claim.summary())
        self._sync(end)
        out: list[Finding] = []
        for (_key, eid, display, ep), claim, finding in zip(found, claims, full):
            if claim is None:
                out.append(finding)
                continue
            eff = self.effective(claim.event_id())
            if eff is None:
                raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "a recorded claim is not on the ledger")
            if eff == claim.cents:
                out.append(finding)
            else:
                out.append(cl.capped_finding(client_id, eid, display, ep, eff))
        return out
