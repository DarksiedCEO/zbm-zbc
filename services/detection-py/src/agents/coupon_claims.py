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
an overall deadline passed (C3) or a ledger past ``max_entries`` (rt-siphon): ``ClaimsUnavailable`` with a code,
and nothing is reported. Unpriced findings need the read too: a code is reported whole or not at all.

The ledger stores only a payload hash and the summary, so the summary carries the claim: ``ll1 <scope> <finding id>
<lo> <hi> <rec_cents> <cents>``. The scope is a SHA-256 digest of the client id and the code key: no code text, no
client name, no order and no customer on the ledger. Department ``rr_store`` (detection-py's one write grant,
devtools/ledger_callers.py), event type ``rr_coupon_claim``; the department's other events are skipped.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from agents import coupon_leaks as cl
from zbm_schema import Finding
from zbm_schema.coupons import CouponLeakRules, CouponUse

DEPARTMENT = "rr_store"
EVENT_TYPE = "rr_coupon_claim"
PREFIX = "ll1 "
EVENT_PREFIX = "rrcc1-"
MAX_CENTS = 10 ** 24 - 1                    # 1000 uses of MAX_MONEY is under 10**21 cents
DEFAULT_PAGE = 10_000                       # ledger-rust MAX_PAGE
DEFAULT_MAX_ENTRIES = 1_000_000
DEFAULT_DEADLINE_S = 20.0
_SUMMARY = re.compile(r"ll1 ([0-9a-f]{40}) (rrf1-[0-9a-f]{40}) (\d{4}-\d\d-\d\d) (\d{4}-\d\d-\d\d) "
                      r"(0|[1-9][0-9]{0,23}) (0|[1-9][0-9]{0,23})", re.ASCII)


class ClaimsUnavailable(Exception):
    """Nothing may be reported: ``code`` says why (COUPON_LEDGER_UNREADABLE, COUPON_LEDGER_STATE_UNREADABLE,
    COUPON_CLAIM_NOT_RECORDED, COUPON_LEDGER_DEADLINE, COUPON_LEDGER_TOO_LARGE)."""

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
class _Held:
    seq: int
    claim: Claim
    eff: int


class ClaimBook:
    """The ledger's coupon claims, read incrementally (in order of ``seq``), and the reporting path that caps every
    figure by them. One book may serve many requests; its cache only ever grows by what the ledger appends."""

    def __init__(self, ledger, *, deadline_s: float = DEFAULT_DEADLINE_S, page: int = DEFAULT_PAGE,
                 max_entries: int = DEFAULT_MAX_ENTRIES, clock: Callable[[], float] = time.monotonic):
        self._ledger = ledger
        self._deadline_s = deadline_s
        self._page = page
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()         # held only to apply a page already read, never across a ledger call
        self._after: int | None = None
        self._entries = 0
        self._by_scope: dict[str, list[_Held]] = {}
        self._eff: dict[str, int] = {}

    def __repr__(self) -> str:
        return "ClaimBook()"

    # ---- reading the ledger ---------------------------------------------------------------------------------

    def sync(self) -> None:
        """Read every entry after the last one held, page by page. The overall deadline is checked before each page:
        a page already in flight may overrun it by the client's own per-request timeouts (HttpLedger: two 5 s tries)."""
        read = getattr(self._ledger, "read_events", None)
        if not callable(read):
            raise ClaimsUnavailable("COUPON_LEDGER_UNREADABLE", "this ledger client cannot read the ledger")
        start = self._clock()
        with self._lock:
            after = self._after
        while True:
            if self._clock() - start > self._deadline_s:
                raise ClaimsUnavailable("COUPON_LEDGER_DEADLINE", "the ledger read passed its overall deadline")
            try:
                page = read(after, self._page)
            except Exception:                 # C2: any client or transport failure is one coded refusal
                raise ClaimsUnavailable("COUPON_LEDGER_UNREADABLE", "the ledger's entries could not be read") from None
            if not isinstance(page, list) or len(page) > self._page:
                raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "the ledger answered with no entry page")
            if page:
                after = self._apply(page, after)
            if len(page) < self._page:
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
                if self._entries >= self._max_entries:
                    raise ClaimsUnavailable("COUPON_LEDGER_TOO_LARGE", "more ledger entries than the book holds")
                self._entries += 1
                self._take(entry, seq)
                self._after = seq
            return after

    def _take(self, entry: dict, seq: int) -> None:
        if entry.get("department") != DEPARTMENT:
            raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "an entry from another department")
        summary = entry.get("summary")
        claim_like = entry.get("event_type") == EVENT_TYPE or (isinstance(summary, str) and summary.startswith(PREFIX))
        if not claim_like:
            return                            # the department's other events (store syncs): not claims
        try:
            claim = Claim.parse(summary)
        except ValueError:
            claim = None
        if (claim is None or entry.get("kind") != "event" or entry.get("event_type") != EVENT_TYPE
                or entry.get("event_id") != claim.event_id() or entry.get("subject_id") != claim.finding_id):
            raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "a coupon claim entry the book cannot read")
        held = self._by_scope.setdefault(claim.scope, [])
        best: dict[str, int] = {}
        for h in held:
            if h.claim.finding_id != claim.finding_id and h.claim.lo <= claim.hi and claim.lo <= h.claim.hi:
                best[h.claim.finding_id] = max(best.get(h.claim.finding_id, 0), h.eff)
        eff = max(0, min(claim.cents, claim.rec_cents - sum(best.values())))
        held.append(_Held(seq=seq, claim=claim, eff=eff))
        self._eff[claim.event_id()] = eff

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
        found = cl.episodes(uses, as_of=as_of, rules=rules, request_keys=request_keys)
        if not found:
            return []
        self.sync()
        claims: list[Claim | None] = []
        for key, _eid, _display, ep in found:
            cents = cl.figure_cents(ep)
            if cents == 0:
                claims.append(None)
                continue
            claim = Claim(scope=scope_digest(client_id, key),
                          finding_id=cl.new_finding_id(client_id, _eid, ep), lo=ep.start, hi=ep.end,
                          rec_cents=cl.recorded_cents(ep), cents=cents)
            if claim.rec_cents > MAX_CENTS or claim.cents > claim.rec_cents:
                raise ClaimsUnavailable("COUPON_CLAIM_NOT_RECORDED", "a claim outside what the ledger can hold")
            claims.append(claim)
            if self.effective(claim.event_id()) is not None:
                continue                      # already on the ledger: its place in ledger order stands
            try:
                self._ledger.record(claim.event_id(), EVENT_TYPE, claim.finding_id, claim.payload(), claim.summary())
            except Exception:                 # LedgerNotRecorded, LedgerConflict, or anything else: nothing reported
                raise ClaimsUnavailable("COUPON_CLAIM_NOT_RECORDED", "the ledger did not record a claim") from None
        self.sync()
        out: list[Finding] = []
        for (_key, eid, display, ep), claim in zip(found, claims):
            if claim is None:
                out.append(cl._finding(client_id, eid, display, ep))
                continue
            eff = self.effective(claim.event_id())
            if eff is None:
                raise ClaimsUnavailable("COUPON_LEDGER_STATE_UNREADABLE", "a recorded claim is not on the ledger")
            if eff == claim.cents:
                out.append(cl._finding(client_id, eid, display, ep))
            else:
                out.append(cl.capped_finding(client_id, eid, display, ep, eff))
        return out
