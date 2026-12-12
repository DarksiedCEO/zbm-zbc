"""Revenue Recovery re-check pipeline (Lane C, Dec 8 2026): re-detect a finding's leak on a later store snapshot after
a human applied a recorded dry-run fix, and count the recovered dollars per evidence class.

Fixes are DRY-RUN only (ADR 0020: the store connection is read-only). A fix is therefore a recorded change plan that a
person applied by hand at ``applied_at``; ZBM never changes the store. A re-check is a re-detection on a snapshot
taken after that time. Outbound calls: the evidence-ledger record and read-back (``ledger``) and, for a snapshot
that carries a catalog, one Compliance activation check when the store connector's held snapshot is read
(``bind_to_held``; recorded in the result as ``external_calls`` 1).

Request (``RecheckRequest``): the tenant, the finding (``zbm_schema.Finding``, as the detector wrote it), the fix
record (``mode`` ``dry_run``, ``applied_by_human`` true, ``applied_by`` an operator reference, ``applied_at``), the
later snapshot (``snapshot_id``, ``taken_at``, its orders) and, optionally, the inputs of the two dollar modules:
``pricing`` (RR-P3 ``dollar_range``) and ``revenue`` (RR-P2 ``recovery_reconciler``). A snapshot that carries a
catalog is bound to the store connector's held snapshot of the client (``bind_to_held``: same id, client, time,
catalog and orders) before anything is computed or recorded; a caller-supplied catalog is never trusted on its word.

Pipeline, in order (the first rule that decides, decides):
1. the snapshot was taken at or before the fix was applied -> ``inconclusive`` ``snapshot_not_after_fix``;
2. the finding's detector has no re-detector on this build (``REDETECTORS``) -> ``inconclusive``
   ``detector_not_on_build``. On this build re-detectors exist for ``abandoned-cart-coverage-v1`` (the store's
   abandoned-cart recovery flow) and ``broken-store-flows-v1`` (Lane A's catalog checks, wired by Lane H: re-run on
   the snapshot's ``catalog``; leak absent only when the catalog was read whole); a new detector joins by adding an
   entry;
3. re-detection: the RR-P4 recurrence monitor (``agents.recurrence_monitor``) replays the detector over the snapshot
   for one monthly slot, with the fix as verified at ``applied_at`` (rounded UP to the second; order and snapshot
   times rounded DOWN: both directions can only leave a post-fix order out, never let a pre-fix one in). Its verdict
   for the fix maps to: recurred -> leak present; still fixed -> leak absent; pending -> ``inconclusive``
   ``recovery_grace_pending``; unchecked -> ``inconclusive`` with the monitor's reason (``no_evidence``: no post-fix
   cart exercised the flow; ``unknown_order_status``); not yet due -> ``inconclusive`` ``fix_not_due_at_snapshot``;
4. status: leak absent -> ``fixed``; leak present -> ``recurred`` when an earlier re-check of the same finding and fix
   (an earlier snapshot ``taken_at``) said ``fixed`` and every piece of evidence is dated after the last such
   snapshot, else ``not_fixed`` (``leak_missed_by_earlier_recheck`` when evidence predates it: that re-check missed
   the leak, for example a cart that synced late; ``leak_present_time_unknown`` when evidence carries no time);
5. dollars, one entry per evidence class (plus ``UNKNOWN``, never a figure, listing the classes that gave none),
   never added together (rr_report, ADR 0001 decision 3). A class gives a
   figure only when the status is ``fixed``:
   - OBSERVED: no figure on this build. No snapshot record ties revenue to the fix (a recovered cart is not linked to
     the order it became), so nothing recovered can be read off the store;
   - ESTIMATED: RR-P3's priced range for the finding's class (``USD per month``, the leak's price before the fix),
     when ``pricing`` is given and RR-P3 prices it; a class RR-P3 has no entry or no loss model for (a broken store
     flow) gives no figure (``class_not_priced_by_rr_p3:<class>``), whatever the status, and the rest of the result
     stands;
   - MODELED: RR-P2's measured range (difference-in-differences, ``USD over the post window``), when ``revenue`` is
     given and the fix's unit is ``recovery_measured`` and the fix's own (``sole``); a ``joint`` unit's range is never
     split among its fixes, so it gives no figure here.
   ``pricing`` and ``revenue`` are always run when given, so malformed ones are refused whatever the status; RR-P2
   gets this fix as VERIFIED (fixed), FAILED (not_fixed, recurred) or INCONCLUSIVE.
Money is ``Decimal`` only: every figure string the modules return is parsed as Decimal, checked to be whole cents and
not negative, and written back with two decimals.

Idempotency: one result per (finding_id, fix_id, snapshot_id). The same key with the same request (the finding's
``detected_at`` aside; every time compared as its UTC instant, so the same instant with another UTC offset is the same
request) returns the stored result (``replayed``); with a different request it is ``RECHECK_KEY_CONFLICT``.
A fix id is bound to one finding and to its content (mode, plan steps, applied by, applied at): the same fix id with
any other content is ``FIX_ID_CONFLICT``, always. A snapshot id is bound to one snapshot content
(``SNAPSHOT_ID_CONFLICT``). One re-check of a (finding, fix) runs at a time in a process (``RECHECK_IN_PROGRESS``).

The evidence ledger is the system of record (``rr_recheck_ledger``): each result is recorded (department
``rr_recheck``, event ``rr_recheck_recorded``, deterministic id ``rrc.<key>.result``) BEFORE it is stored, with a
summary that carries every fact a later re-check needs (the bindings, the request hash, the snapshot time, the
evidence time, the decision). Before each re-check the service reads the rr_recheck entries it has not read yet
(``GET /ledger/entries``), so the guards, the recurrence history and replays survive a restart and see other
processes' writes. A ledger that cannot be read, or an entry this build cannot read, is 503 (``LEDGER_UNAVAILABLE``,
``LEDGER_STATE_UNREADABLE``) and nothing is computed or stored. A write the ledger did not confirm is
``LEDGER_UNAVAILABLE`` (503) and no result is given; it may still be recorded (an answer lost on the way back), so
the message says to retry the same request, which returns the recorded result or records it once. A replay is
recomputed and checked against the ledger; when the ledger answers 409 for this re-check's event (a write whose
answer was lost, another process), the stored event is read back: if it is this request's result, that is the
replay; otherwise ``RECHECK_RESULT_CONFLICT`` (409), never a 503.

Bindings come from ledger order only (``rr_recheck_ledger``). The index learns every record, this process's own
writes included, by applying ledger entries in seq order: after each write the service reads the ledger back before
it answers. Two processes racing on one new fix id or snapshot id with different content can both be recorded; the
first in ledger order binds, and the later one is VOID: its caller gets ``FIX_ID_CONFLICT`` / ``SNAPSHOT_ID_CONFLICT``
(409), never its figures; it is in no history and every replay of it is the same 409; a void marker
(``rr_recheck_voided``, id ``rrc.<key>.void``) is recorded for it. Every process and every restart derives the same
bindings, because they are decided from the entries before each one.

Ordering rule (one rule, whatever order snapshots arrive in): a status is computed against the full history of the
finding and fix, every other stored re-check of it. A stored leak-present result (``not_fixed``, ``recurred``) that an
earlier-dated ``fixed`` re-check recorded later would change is superseded by a new ledger event
(``rr_recheck_superseded``, id ``rrc.<key>.v<n>``) that names the event it supersedes; the original is never
rewritten. A replay answers the current version, with a ``supersession`` block naming it. ``fixed`` and
``inconclusive`` never depend on history, so they are never superseded.

Disclosed limits: process memory holds an index of the ledger's rr_recheck records (and a cache of results), capped
at ``MAX_RECORDS_PER_CLIENT`` per client and ``MAX_RECORDS`` in all for NEW re-checks, with no eviction (evicting
would break idempotency): a full client gets 503 ``RECHECK_STORE_FULL`` (also after a restart, since the index is read
back), other clients are unaffected until the global cap (void results count toward it). A void marker is best
effort: if the losing process stops before it is recorded, the next request of this build that reads the void record
records it (at most ``VOID_MARKS_PER_REQUEST`` marker writes per request in total), whether that request is new, a
replay or refused; a marker that cannot be written goes to the back of the queue and never blocks the others; a marker
id held by another department (ledger event ids are global) is replaced by a random one (``rr_recheck_ledger``);
every reader of this build derives the void from ledger order with or without it. A replay after a code change that
changes a result's bytes is ``RECHECK_RESULT_CONFLICT``.
A snapshot taken at or before the fix was applied is not refused: it is ``inconclusive`` ``snapshot_not_after_fix``
(rule 1). Times later than now + 60 s (``CLOCK_SKEW``) are refused at
parsing (the one clock read, in the request models; ``evaluate`` itself reads none). RR-P1
(``agents.fix_verifier``) is not in this chain: its replay registry holds only RR-S3 page renders, not store
snapshots; the monitor's ``RECOVERY_GRACE`` is its own UNVERIFIED guess; live Shopify snapshots do
not hold abandoned checkouts (ADR 0020 translate coverage), so on a live snapshot the cart flow comes back
``no_evidence`` (fail closed).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Annotated, Callable, Iterator, Optional, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

import rr_recheck_catalog
import rr_recheck_ledger as rl
from agents import abandoned_cart_coverage, broken_store_flows, dollar_range, recovery_reconciler, recurrence_monitor
from store_connector.ledger import (Ledger, LedgerConflict, LedgerNotRecorded, LedgerUnreadable, call_within,
                                     payload_sha256, takes_budget)
from rr_fix.service import SnapshotSource   # the one held-snapshot accessor type (api._HeldSnapshots)
from store_connector.reasons import StoreError
from zbm_schema import (
    AffiliateAttribution,
    DiscountApplication,
    Finding,
    LabeledValue,
    Order,
    OrderLineItem,
    ValueBasis,
)
from zbm_schema.catalog import StoreCatalog
from zbm_schema.limits import (
    CLIENT_ID_PATTERN,
    DATE_PATTERN,
    MAX_DISCOUNTS_PER_ORDER,
    MAX_LINE_ITEMS_PER_ORDER,
    PLAIN_DECIMAL_PATTERN,
    SLUG_PATTERN,
    ClientId,
    FindingRef,
)

AGENT_ID = "rr-recheck-v1"
DEPARTMENT = "rr_recheck"
EVENT_TYPE = "rr_recheck_recorded"
STATUSES = ("fixed", "not_fixed", "recurred", "inconclusive")
EVIDENCE_CLASSES = ("OBSERVED", "ESTIMATED", "MODELED")   # the classes that can carry a figure; UNKNOWN never does
CENT = Decimal("0.01")
MAX_SNAPSHOT_ORDERS = 500
MAX_PLAN_STEPS = 32
MAX_PLAN_STEP_CHARS = 500
MAX_NUMBERS = 32
MAX_SEGMENTS = 16
MAX_DAILY_ROWS = 8000
MAX_OTHER_FIXES = recovery_reconciler.MAX_FIXES - 1
MAX_PROMOTIONS = recovery_reconciler.MAX_PROMOS
MAX_RECORDS_PER_CLIENT = 10_000   # one tenant's re-checks; a full tenant does not stop the others
MAX_RECORDS = 50_000              # the whole process (memory bound)
CLOCK_SKEW = timedelta(seconds=60)  # as api.AS_OF_CLOCK_SKEW: a time later than now + this is refused
MAX_EVIDENCE_REFS = 50
SUMMARY_MAX = 280
_ISO = "%Y-%m-%dT%H:%M:%SZ"
ASSUMPTIONS = {
    "recheck:whole_leak_removed": "The re-check found the leak gone on the later snapshot; this figure assumes the "
                                  "fix removed the whole leak RR-P3 priced before the fix. It is an estimate of a "
                                  "monthly loss no longer suffered, not money counted in the store.",
    "reconciler:parallel_trends": "RR-P2 assumes the fixed segment and its control would have moved together "
                                  "without the fix; this is assumed, not tested.",
    "reconciler:nominal_98_percent_range": "The range is RR-P2's nominal 98 percent range under roughly "
                                           "independent daily noise; strong day-to-day correlation would make it "
                                           "too narrow.",
}

# An id the ledger, the monitor and the reconciler all accept: ASCII [A-Za-z0-9][A-Za-z0-9._:-]*, at most 64.
Ref = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=CLIENT_ID_PATTERN)]
DateText = Annotated[str, StringConstraints(min_length=10, max_length=10, pattern=DATE_PATTERN)]
NumberText = Annotated[str, StringConstraints(min_length=1, max_length=13, pattern=PLAIN_DECIMAL_PATTERN)]
FactorName = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=SLUG_PATTERN)]
PlanStep = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PLAN_STEP_CHARS)]
Cents = Annotated[int, Field(ge=0, le=recovery_reconciler.MAX_DAY_CENTS, strict=True)]
OrderCount = Annotated[int, Field(ge=0, le=recovery_reconciler.MAX_ORDERS, strict=True)]


class FixMode(str, Enum):
    """How a fix reached the store. Only ``dry_run``: ZBM records the plan, a person applies it (ADR 0020)."""
    DRY_RUN = "dry_run"


class Vertical(str, Enum):
    """RR-P3's verticals (``dollar_range.VERTICALS``)."""
    HOME_SERVICES = "home_services"
    OTHER_SERVICE = "other_service"
    ECOMMERCE = "ecommerce"


class VerifyStatus(str, Enum):
    """RR-P2's verify statuses (``recovery_reconciler.STATUSES``)."""
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    INCONCLUSIVE = "INCONCLUSIVE"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixRecord(_Strict):
    """A recorded dry-run fix plan that a person applied to the store by hand."""
    fix_id: Ref
    finding_id: FindingRef
    mode: FixMode
    plan_steps: list[PlanStep] = Field(min_length=1, max_length=MAX_PLAN_STEPS)
    applied_by_human: StrictBool          # Falcon sweep C1-02 (class C1): only a real true, never "yes", 1, "true"
    applied_by: Ref                       # an operator reference id, never a name or an e-mail address
    applied_at: AwareDatetime

    @model_validator(mode="after")
    def _applied_by_a_person(self) -> "FixRecord":
        _not_in_the_future(self.applied_at, "fix.applied_at")
        if self.applied_by_human is not True:
            raise ValueError("a re-check needs a fix a person applied (applied_by_human must be true)")
        return self


def _not_in_the_future(value: datetime, what: str) -> datetime:
    """A time later than now + CLOCK_SKEW is refused: a snapshot from the future would prove a fix."""
    now = datetime.now(timezone.utc)
    if value > now + CLOCK_SKEW:
        raise ValueError(f"{what} is in the future (later than now + {int(CLOCK_SKEW.total_seconds())} s)")
    return value


# Every model in a re-check request refuses unknown fields, at every depth, so a tag the schema does not model (a
# currency, say) is never silently dropped. The zbm_schema models ignore unknown fields, so each one used here has a
# strict subclass with the same fields, limits and validators (tests/test_rr_recheck_e2e.py walks the whole request
# model and fails on any model that does not forbid them). Amounts are USD: the store connector refuses a store whose
# currency is not USD at preflight (ADR 0020), and no schema model has a currency field.
_FORBID = ConfigDict(extra="forbid")


class StrictLineItem(OrderLineItem):
    """``zbm_schema.OrderLineItem``, unknown fields refused."""
    model_config = _FORBID


class StrictDiscount(DiscountApplication):
    """``zbm_schema.DiscountApplication``, unknown fields refused."""
    model_config = _FORBID


class StrictAffiliate(AffiliateAttribution):
    """``zbm_schema.AffiliateAttribution``, unknown fields refused."""
    model_config = _FORBID


class SnapshotOrder(Order):
    """A snapshot order: ``zbm_schema.Order`` with unknown fields refused at every depth."""
    model_config = _FORBID
    line_items: list[StrictLineItem] = Field(max_length=MAX_LINE_ITEMS_PER_ORDER)
    discounts: list[StrictDiscount] = Field(default_factory=list, max_length=MAX_DISCOUNTS_PER_ORDER)
    affiliate: Optional[StrictAffiliate] = None


class StrictLabeledValue(LabeledValue):
    """``zbm_schema.LabeledValue``, unknown fields refused."""
    model_config = _FORBID


class StrictValueBasis(ValueBasis):
    """``zbm_schema.ValueBasis``, unknown fields refused."""
    model_config = _FORBID


class StrictFinding(Finding):
    """``zbm_schema.Finding`` (its id derivation and checks included), unknown fields refused at every depth."""
    model_config = _FORBID
    recoverable_value: Optional[StrictLabeledValue] = None
    value_basis: Optional[StrictValueBasis] = None


class RecheckSnapshot(_Strict):
    """The later store snapshot: its id, when it was taken, the orders it holds and, when the store connector read
    it (``/stores/snapshot`` ``catalog``), the store's catalog and navigation (Lane H: the broken-store-flow
    re-detector reads it; absent, a broken-store-flow finding is ``inconclusive`` ``no_catalog_in_snapshot``)."""
    snapshot_id: Ref
    taken_at: AwareDatetime
    orders: list[SnapshotOrder] = Field(max_length=MAX_SNAPSHOT_ORDERS)
    catalog: StoreCatalog | None = None
    # Whose store this snapshot is (``/stores/snapshot`` ``client_id``). Required with a catalog (LH-T1): a catalog
    # read whole is proof a leak is gone, so it must be bound to the tenant whose fix it proves; any given value
    # must be the request's client (RecheckRequest).
    client_id: ClientId | None = None

    @model_validator(mode="after")
    def _orders_not_after_snapshot(self) -> "RecheckSnapshot":
        _not_in_the_future(self.taken_at, "snapshot.taken_at")
        if any(o.placed_at > self.taken_at for o in self.orders):
            raise ValueError("an order is placed after the snapshot was taken")
        return self


class NumberRange(_Strict):
    """One client number for RR-P3: a factor name and its low and high, as plain decimal text."""
    name: FactorName
    low: NumberText
    high: NumberText


class PricingInput(_Strict):
    """RR-P3's client inputs for this finding (consent flag, business-level and finding-level numbers)."""
    vertical: Vertical
    numbers_consented: bool
    business_numbers: list[NumberRange] = Field(max_length=MAX_NUMBERS)
    finding_numbers: list[NumberRange] = Field(max_length=MAX_NUMBERS)


class DailyRow(_Strict):
    """One store segment's revenue on one day (RR-P2 ``daily`` row)."""
    segment: Ref
    date: DateText
    revenue_cents: Cents
    orders: OrderCount
    complete: bool


class OtherFix(_Strict):
    """Another fix on the store (RR-P2 ``fixes`` row): needed so overlaps and controls are judged right."""
    fix_id: Ref
    verify_status: VerifyStatus
    fixed_on: DateText
    segments: list[Ref] = Field(min_length=1, max_length=MAX_SEGMENTS)


class Promotion(_Strict):
    """A promotion on the store's calendar (RR-P2 ``promotions`` row)."""
    promo_id: Ref
    start: DateText
    end: DateText
    segments: list[Ref] = Field(min_length=1, max_length=MAX_SEGMENTS)


class RevenueInput(_Strict):
    """RR-P2's store record minus this fix (its row is built from the fix record and the re-check status)."""
    segments: list[Ref] = Field(min_length=1, max_length=MAX_SEGMENTS)
    fix_segments: list[Ref] = Field(min_length=1, max_length=MAX_SEGMENTS)
    daily: list[DailyRow] = Field(max_length=MAX_DAILY_ROWS)
    other_fixes: list[OtherFix] = Field(max_length=MAX_OTHER_FIXES)
    promotions: list[Promotion] = Field(max_length=MAX_PROMOTIONS)


class RecheckRequest(_Strict):
    """``POST /revenue-recovery/recheck``: one finding, one applied fix record, one later snapshot."""
    client_id: ClientId
    finding: StrictFinding
    fix: FixRecord
    snapshot: RecheckSnapshot
    pricing: Optional[PricingInput] = None
    revenue: Optional[RevenueInput] = None

    @model_validator(mode="after")
    def _snapshot_is_this_clients(self) -> "RecheckRequest":
        """A snapshot of another tenant's store never proves this tenant's fix (LH-T1)."""
        if self.snapshot.catalog is not None and self.snapshot.client_id is None:
            raise ValueError("a snapshot with a catalog must name its client (snapshot.client_id)")
        if self.snapshot.client_id is not None and self.snapshot.client_id != self.client_id:
            raise ValueError("the snapshot is of another client's store")
        return self

    @model_validator(mode="after")
    def _times_have_a_utc_instant(self) -> "RecheckRequest":
        """Every time must have a UTC instant in years 1-9999 (``0001-01-01T00:30:00+01:00`` has none): every hash
        and every ledger time is taken from the UTC instant, so such a time is refused here (422)."""
        try:
            _utc_plain(self.model_dump(mode="python"))
        except OverflowError:
            raise ValueError("a time has no UTC instant in years 1-9999") from None
        return self


class RecheckError(Exception):
    """A refused re-check: an HTTP status, a closed reason code and a fixed message (never upstream text)."""

    def __init__(self, http_status: int, reason: str, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.reason = reason
        self.message = message

    def detail(self) -> dict:
        """The JSON ``detail`` body of the refusal."""
        return {"reason": self.reason, "message": self.message}


@dataclass(frozen=True)
class Prior:
    """An earlier stored re-check of the same finding and fix."""
    snapshot_id: str
    taken_at: datetime
    status: str


@dataclass(frozen=True)
class Redetection:
    """What re-detection said: ``present`` True / False, or None with an inconclusive reason."""
    present: Optional[bool]
    reason: str
    evidence: tuple = ()
    detector_calls: int = 0
    method: Optional[str] = None
    seen_at: tuple = ()             # when each piece of evidence happened (a cart: when it was placed)


# ------------------------------------------------------------------ helpers
def _canonical(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha(obj: object) -> str:
    return hashlib.sha256(_canonical(obj).encode("ascii")).hexdigest()


def _floor_second(t: datetime) -> datetime:
    return t.astimezone(timezone.utc).replace(microsecond=0)


def _ceil_second(t: datetime) -> datetime:
    u = t.astimezone(timezone.utc)
    return u.replace(microsecond=0) + (timedelta(seconds=1) if u.microsecond else timedelta(0))


def _iso(t: datetime) -> str:
    return t.strftime(_ISO)


def _usd(text: object) -> str:
    """A module's dollar string as exact Decimal whole cents, never negative, written with two decimals."""
    if type(text) is not str:
        raise ValueError("a dollar figure is not text")
    try:
        d = Decimal(text)
    except InvalidOperation:
        raise ValueError("a dollar figure is not a decimal number") from None
    if not d.is_finite() or d < 0 or d != d.quantize(CENT):
        raise ValueError("a dollar figure is not whole, non-negative cents")
    return str(d.quantize(CENT))


def _utc_plain(v: object) -> object:
    """A python-mode model dump as plain JSON values, every time as its UTC instant (one instant, one text: the same
    time sent with another UTC offset hashes the same)."""
    if isinstance(v, dict):
        return {k: _utc_plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_utc_plain(x) for x in v]
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, Enum):
        return v.value
    if v is None or isinstance(v, (str, int, bool, float)):
        return v
    raise TypeError(f"no canonical form for {type(v).__name__}")


def request_sha256(req: RecheckRequest) -> str:
    """The request's content hash for idempotency: the finding's ``detected_at`` is left out (a detector stamps it
    with its own clock, so the same finding can carry two); times count as UTC instants."""
    return _sha(_utc_plain(req.model_dump(mode="python", exclude={"finding": {"detected_at"}})))


def snapshot_sha256(snap: RecheckSnapshot) -> str:
    """The snapshot's content hash: one snapshot id names one content (times as UTC instants)."""
    return _sha(_utc_plain(snap.model_dump(mode="python")))


def fix_sha256(req: RecheckRequest) -> str:
    """The fix record's content hash, bound to its fix id for good: the finding it fixes, mode, plan steps, who
    applied it and when (as a UTC instant)."""
    return _sha(["fix", req.client_id, _utc_plain(req.fix.model_dump(mode="python"))])


def recheck_key(req: RecheckRequest) -> str:
    """The idempotency key's hash: (finding_id, fix_id, snapshot_id)."""
    return _sha([req.finding.finding_id, req.fix.fix_id, req.snapshot.snapshot_id])


# ------------------------------------------------------------------ re-detection
def _monitor_order(o: Order) -> dict:
    return {"order_id": o.order_id, "customer_id": o.customer_id, "placed_at": _iso(_floor_second(o.placed_at)),
            "status": o.status, "source_platform": o.source_platform, "recovery_attempted": o.recovery_attempted,
            "line_items": [{"sku": li.sku, "unit_price_usd": str(li.unit_price_usd), "quantity": li.quantity}
                           for li in o.line_items]}


def _first_slot(taken: datetime) -> datetime:
    """The monitor's monthly slots fall on day 1-28: a snapshot on day 29-31 is read at the slot of day 28."""
    return taken if taken.day <= 28 else taken - timedelta(days=taken.day - 28)


def _redetect_carts(req: RecheckRequest) -> Redetection:
    """RR-P4 replay of the abandoned-cart detector over the snapshot, for this fix only."""
    taken = _floor_second(req.snapshot.taken_at)
    applied = _ceil_second(req.fix.applied_at)
    slot = _first_slot(taken)
    if applied >= slot:
        return Redetection(None, "fix_not_due_at_snapshot")
    cart = recurrence_monitor.CART
    monitor_request = {
        "client_id": req.client_id,
        "schedule": {"first_run": _iso(slot), "as_of": _iso(taken)},
        "fixes": [{"fix_id": req.fix.fix_id, "business_id": req.client_id, "detector": cart,
                   "key": recurrence_monitor.CART_KEY, "verified_at": _iso(applied)}],
        "consents": [],
        "runs": [{"slot": _iso(slot), "run_at": _iso(taken),
                  "data": [{"business_id": req.client_id, "detector": cart,
                            "payload": {"orders": [_monitor_order(o) for o in req.snapshot.orders]}}]}],
    }
    result = recurrence_monitor.monitor(monitor_request)
    (report,) = result.reports
    method = f"{recurrence_monitor.AGENT_ID} replay of {cart}"
    fid = req.fix.fix_id
    calls = result.detector_calls
    placed = {f"{o.source_platform}:{o.order_id}": o.placed_at for o in req.snapshot.orders}
    for r in report.recurred:
        if r.fix_id == fid:
            seen = tuple(placed[ref] for ref in r.evidence if ref in placed)
            return Redetection(True, "leak_present_after_fix", tuple(r.evidence), calls, method, seen)
    if fid in report.still_fixed:
        return Redetection(False, "leak_absent_flow_exercised", (), calls, method)
    for p in report.pending:
        if p.fix_id == fid:
            return Redetection(None, "recovery_grace_pending", tuple(p.evidence), calls, method)
    for u in report.unchecked:
        if u.fix_id == fid:
            return Redetection(None, u.reason, (), calls, method)
    return Redetection(None, "fix_not_due_at_snapshot", (), calls, method)


def _redetect_broken_store_flows(req: RecheckRequest) -> Redetection:
    """Lane A's broken-store-flow detector, re-run on the later snapshot's catalog. The leak is present when the
    detector gives the same finding again (same finding id, same check); absent when it does not and the catalog was
    read whole. The catalog is the store's state at ``taken_at``, so that is when the evidence was seen."""
    catalog = req.snapshot.catalog
    if catalog is None:
        return Redetection(None, "no_catalog_in_snapshot")
    method = f"{broken_store_flows.AGENT_ID} on the snapshot catalog"
    found = broken_store_flows.detect([catalog], client_id=req.client_id)
    f = req.finding
    same = [g for g in found if g.finding_id == f.finding_id]
    if any(g.methodology_id == f.methodology_id for g in same):
        evidence = (f"catalog:{req.snapshot.snapshot_id}:{f.entity_id}",)
        return Redetection(True, "leak_present_after_fix", evidence, 1, method, (req.snapshot.taken_at,))
    if same:
        # the same object now fails another check: the original leak is gone but the object is still broken
        return Redetection(None, "entity_has_another_leak", (), 1, method)
    gap = rr_recheck_catalog.catalog_gap(catalog, f)
    if gap is not None:
        return Redetection(None, gap, (), 1, method)
    return Redetection(False, "leak_absent_catalog_read_whole", (), 1, method)


# A detector joins the re-check chain by adding its re-detector here.
REDETECTORS: dict[str, Callable[[RecheckRequest], Redetection]] = {
    abandoned_cart_coverage.AGENT_ID: _redetect_carts,
    broken_store_flows.AGENT_ID: _redetect_broken_store_flows,
}


def evidence_at(red: Redetection) -> rl.EvidenceAt:
    """When the leak evidence happened, for the recurrence rule: None (no leak seen), UNKNOWN (a piece of evidence
    carries no time) or the earliest evidence time."""
    if red.present is not True:
        return None
    if not red.seen_at or len(red.seen_at) != len(red.evidence):
        return rl.UNKNOWN
    return min(red.seen_at)


def present_decision(at: rl.EvidenceAt, taken_at: datetime, history: tuple) -> tuple[str, str, Optional[Prior]]:
    """The status of a leak seen on a snapshot taken at ``taken_at``, against the FULL history of the same finding and
    fix (every other stored re-check, whatever order they arrived in): (status, code, the earlier fixed re-check a
    recurrence counts after). Codes: P no earlier fixed (the re-detector's own reason), U evidence time unknown,
    M evidence from before the last earlier fixed (that re-check missed it), B back after it (recurred)."""
    earlier = sorted((p for p in history if p.taken_at < taken_at and p.status == "fixed"),
                     key=lambda p: (p.taken_at, p.snapshot_id))
    if not earlier:
        return "not_fixed", "P", None
    last = earlier[-1]
    # Recurred only when the leak is seen after the last re-check that said fixed. Evidence from before it (a cart
    # that synced late) means that re-check missed the leak: not fixed. Evidence with no time proves neither.
    if isinstance(at, rl.Unknown) or at is None:
        return "not_fixed", "U", None
    if at <= last.taken_at:
        return "not_fixed", "M", None
    return "recurred", "B", last


def _status(red: Redetection, req: RecheckRequest, history: tuple) -> tuple[str, str, Optional[str]]:
    """(status, reason, the earlier snapshot that said fixed when it recurred)."""
    if red.present is None:
        return "inconclusive", red.reason, None
    if red.present is False:
        return "fixed", red.reason, None
    status, code, last = present_decision(evidence_at(red), req.snapshot.taken_at, history)
    reason = red.reason if code == "P" else rl.REASON_OF_CODE[code]
    return status, reason, None if last is None else last.snapshot_id


# ------------------------------------------------------------------ dollars
def _no_figure(cls: str, reason: str, **extra: object) -> dict:
    return {"evidence_class": cls, "figure": None, "reason": reason, **extra}


def _numbers(rows: list[NumberRange], where: str) -> dict:
    out = {}
    for n in rows:
        if n.name in out:
            raise ValueError(f"pricing.{where}: factor {n.name} appears twice")
        out[n.name] = {"low": n.low, "high": n.high}
    return out


def _estimated(req: RecheckRequest, status: str) -> dict:
    """RR-P3: the finding's leak priced before the fix, as the ESTIMATED monthly recovery of a fixed leak."""
    if req.pricing is None:
        return _no_figure("ESTIMATED", "no_pricing_input" if status == "fixed" else f"status_{status}")
    p, f = req.pricing, req.finding
    if f.leak_category.value not in dollar_range.DETECTOR_OF:
        # RR-P3 has no loss model for this class (a broken store flow, say): ESTIMATED gives no figure, whatever the
        # status. The pricing input is still checked, so a malformed one is refused as it is for a priced class.
        _numbers(p.business_numbers, "business_numbers")
        _numbers(p.finding_numbers, "finding_numbers")
        return _no_figure("ESTIMATED", f"class_not_priced_by_rr_p3:{f.leak_category.value}")
    priced = dollar_range.price({
        "client": {"business_id": req.client_id, "vertical": p.vertical.value,
                   "numbers_consented": p.numbers_consented,
                   "numbers": _numbers(p.business_numbers, "business_numbers")},
        "findings": [{"finding_id": f.finding_id, "detector_id": f.agent_id, "leak_class": f.leak_category.value,
                      "numbers": _numbers(p.finding_numbers, "finding_numbers")}]})
    (line,) = priced["lines"]
    if f.leak_category.value not in dollar_range.MODELS:
        # RR-P3 lists the class but has no loss model for it (a broken store flow, say): as above, no figure whatever
        # the status; the pricing input was checked by RR-P3 itself.
        return _no_figure("ESTIMATED", f"class_not_priced_by_rr_p3:{f.leak_category.value}")
    if status != "fixed":
        return _no_figure("ESTIMATED", f"status_{status}")
    if line["status"] != "priced":
        return _no_figure("ESTIMATED", f"person_prices:{line['reason']}")
    return {"evidence_class": "ESTIMATED", "reason": "priced_before_fix",
            "figure": {"low_usd": _usd(line["low_usd"]), "high_usd": _usd(line["high_usd"]), "unit": line["unit"]},
            "source": {"agent_id": priced["agent_id"], "method": line["method"], "sources": line["sources"],
                       "benchmark_table_sha256": priced["benchmark_table_sha256"],
                       "wide_range": line["wide_range"]},
            "assumptions": [{"id": a["id"], "text": a["text"]} for a in line["assumptions"]]
            + [{"id": "recheck:whole_leak_removed", "text": ASSUMPTIONS["recheck:whole_leak_removed"]}]}


_VERIFY_OF = {"fixed": "VERIFIED", "not_fixed": "FAILED", "recurred": "FAILED", "inconclusive": "INCONCLUSIVE"}


def _store_record(req: RecheckRequest, status: str) -> dict:
    r = req.revenue
    fixes = [{"fix_id": o.fix_id, "verify_status": o.verify_status.value, "fixed_on": o.fixed_on,
              "segments": list(o.segments)} for o in r.other_fixes]
    fixes.append({"fix_id": req.fix.fix_id, "verify_status": _VERIFY_OF[status],
                  "fixed_on": req.fix.applied_at.astimezone(timezone.utc).date().isoformat(),
                  "segments": list(r.fix_segments)})
    return {"store_id": "rrc-" + _sha(req.client_id)[:16], "segments": list(r.segments),
            "daily": [d.model_dump() for d in r.daily], "fixes": fixes,
            "promotions": [{"promo_id": p.promo_id, "start": p.start, "end": p.end, "segments": list(p.segments)}
                           for p in r.promotions]}


def _modeled(req: RecheckRequest, status: str) -> dict:
    """RR-P2: the measured difference-in-differences range of the fix's own unit."""
    if req.revenue is None:
        return _no_figure("MODELED", "no_daily_revenue" if status == "fixed" else f"status_{status}")
    as_of = req.snapshot.taken_at.astimezone(timezone.utc).date().isoformat()
    report = recovery_reconciler.reconcile(_store_record(req, status), as_of=as_of)
    unit = next((u for u in report.units if req.fix.fix_id in u.fix_ids), None)
    if unit is None:
        raise ValueError("the reconciler gave no unit for this fix")
    if status != "fixed":
        return _no_figure("MODELED", f"status_{status}")
    if len(unit.fix_ids) > 1:
        return _no_figure("MODELED", "joint_unit_range_not_split", unit_id=unit.unit_id)
    if unit.status != "recovery_measured":
        return _no_figure("MODELED", f"{unit.status}:{unit.reason}", unit_id=unit.unit_id)
    return {"evidence_class": "MODELED", "reason": "recovery_measured",
            "figure": {"low_usd": _usd(unit.low_usd), "high_usd": _usd(unit.high_usd),
                       "unit": f"USD over the post window {unit.post_window[0]} to {unit.post_window[1]}"},
            "source": {"agent_id": report.agent_id, "method": report.method, "unit_id": unit.unit_id,
                       "control": unit.control[0] if unit.control else None},
            "assumptions": [{"id": k, "text": ASSUMPTIONS[k]} for k in ("reconciler:parallel_trends",
                                                                        "reconciler:nominal_98_percent_range")]}


def _observed(status: str) -> dict:
    if status != "fixed":
        return _no_figure("OBSERVED", f"status_{status}")
    return _no_figure("OBSERVED", "no_observed_recovery_record")


# ------------------------------------------------------------------ the pure evaluation
def evaluate(req: RecheckRequest, history: tuple = ()) -> dict:
    """The re-check result for one request, given the other stored re-checks of the same finding and fix.
    Deterministic: no clock, no randomness, no network. Malformed module input raises ValueError."""
    return _evaluate(req, history)[0]


def _evaluate(req: RecheckRequest, history: tuple) -> tuple[dict, Redetection]:
    if req.snapshot.taken_at <= req.fix.applied_at:
        red = Redetection(None, "snapshot_not_after_fix")
    elif req.finding.agent_id not in REDETECTORS:
        red = Redetection(None, "detector_not_on_build")
    else:
        red = REDETECTORS[req.finding.agent_id](req)
    status, reason, recurred_after = _status(red, req, history)
    recovered = {"OBSERVED": _observed(status), "ESTIMATED": _estimated(req, status),
                 "MODELED": _modeled(req, status)}
    recovered["UNKNOWN"] = {"evidence_class": "UNKNOWN", "figure": None,
                            "reason": "no_defensible_figure_in_these_classes",
                            "classes": [c for c in EVIDENCE_CLASSES if recovered[c]["figure"] is None]}
    f, fix, snap = req.finding, req.fix, req.snapshot
    return {
        "recheck_id": "rrc-" + recheck_key(req)[:32], "agent_id": AGENT_ID, "client_id": req.client_id,
        "finding_id": f.finding_id, "fix_id": fix.fix_id, "snapshot_id": snap.snapshot_id,
        "detector_id": f.agent_id, "leak_category": f.leak_category.value,
        "fix": {"mode": fix.mode.value, "applied_by_human": True, "applied_by": fix.applied_by,
                "applied_at": fix.applied_at.astimezone(timezone.utc).isoformat(),
                "plan_sha256": _sha(list(fix.plan_steps))},
        "snapshot": {"taken_at": snap.taken_at.astimezone(timezone.utc).isoformat(), "orders": len(snap.orders),
                     "sha256": snapshot_sha256(snap)},
        "status": status, "reason": reason, "recurred_after_snapshot_id": recurred_after,
        "redetection": {"method": red.method, "detector_calls": red.detector_calls,
                        "evidence_count": len(red.evidence), "evidence": list(red.evidence[:MAX_EVIDENCE_REFS])},
        "recovered": recovered,
        "note": "Figures of different evidence classes are never added together; there is no total.",
        "request_sha256": request_sha256(req),
        "external_calls": CATALOG_RECHECK_EXTERNAL_CALLS if snap.catalog is not None else 0,
    }, red


# ------------------------------------------------------------------ the held snapshot (Lane H AEGIS fixes 1-2)
class HeldStore(SnapshotSource, Protocol):
    """The store connector as the re-check sees it (``api._HeldSnapshots``, the one accessor; Lane B's fixer uses
    its ``snapshot``). ``snapshot`` serves the held snapshot as ``POST /stores/snapshot`` does, after Compliance's
    activation check (ADR 0024: ONE outbound call, the activation GET); ``held_id`` names the held snapshot from
    process memory and the connections file only (no outbound call, no data); ``configured`` is whether a store
    connections file is configured at all."""

    def held_id(self, client_id: str) -> Optional[str]:
        """The id of the snapshot held for ``client_id`` under its current registration, or None."""

    def configured(self) -> bool:
        """Whether the store connector has a connections file configured."""


# The store connector's refusal codes the re-check passes on under their own name (never SNAPSHOT_NOT_HELD): the
# store holds a snapshot, but it cannot be served right now.
_STORE_REFUSALS = {"COMPLIANCE_UNAVAILABLE": 503, "COMPLIANCE_NOT_ACTIVATED": 409, "STORE_READS_DISABLED": 503,
                   "STORE_CONFIG_INVALID": 503}
# Outbound calls a catalog re-check makes besides the ledger: the Compliance activation check of the held read
# (store_connector.compliance; its client retries a transport error once). An orders-only re-check makes none.
CATALOG_RECHECK_EXTERNAL_CALLS = 1


def _content_sha(obj: object) -> str:
    return _sha(_utc_plain(obj))


def _catalog_sha(catalog: StoreCatalog) -> str:
    return _content_sha(catalog.model_dump(mode="python"))


def _orders_sha(orders: list) -> str:
    return _content_sha([o.model_dump(mode="python") for o in orders])


def _held_view(held: SnapshotSource, client_id: str) -> dict:
    """The connector's held snapshot of ``client_id`` as JSON, or a refusal naming the connector's reason code."""
    try:
        body = held.snapshot(client_id)
    except StoreError as e:
        if e.code in _STORE_REFUSALS:
            raise RecheckError(_STORE_REFUSALS[e.code], e.code, f"the store connector could not serve its held "
                               f"snapshot ({e.code}); nothing was stored") from None
        raise RecheckError(409, "SNAPSHOT_NOT_HELD", f"the store connector holds no snapshot it may serve for this "
                           f"client ({e.code}); sync the store and re-check on the snapshot it holds") from None
    try:
        view = json.loads(body)
    except (TypeError, ValueError):
        view = None
    if not isinstance(view, dict):
        raise RecheckError(409, "SNAPSHOT_NOT_HELD", "the store connector's held snapshot cannot be read")
    return view


def bind_to_held(req: RecheckRequest, held: Optional[HeldStore]) -> None:
    """A re-check whose snapshot carries a catalog is run only on the snapshot the store connector itself holds for
    the request's client, with the same content: the snapshot id, the client, the time it was taken, the catalog
    (content hash) and the orders. A catalog the caller supplies is never trusted on its word (a catalog read whole is
    proof that a leak is gone). Anything else is refused before any ledger write."""
    if req.snapshot.catalog is None:
        return                      # an orders-only snapshot is not bound here (disclosed: docs/rr/wiring-lane-h.md)
    if held is None or not held.configured():
        raise RecheckError(503, "SNAPSHOT_SOURCE_UNCONFIGURED", "no store connector is configured for this re-check, "
                           "so a snapshot with a catalog cannot be checked against what the store connector read")
    view = _held_view(held, req.client_id)
    if view.get("client_id") != req.client_id or view.get("snapshot_id") != req.snapshot.snapshot_id:
        raise RecheckError(409, "SNAPSHOT_NOT_HELD", "this snapshot id is not the snapshot the store connector holds "
                           "for this client; sync the store and re-check on the snapshot it holds")
    try:
        taken = datetime.fromisoformat(str((view.get("coverage") or {}).get("taken_at")))
        catalog = StoreCatalog.model_validate(view.get("catalog"))
        orders = [SnapshotOrder.model_validate(o) for o in view.get("orders") or []]
    except (TypeError, ValueError):
        raise RecheckError(409, "SNAPSHOT_NOT_HELD", "the store connector's held snapshot cannot be read") from None
    same = (taken.tzinfo is not None and taken == req.snapshot.taken_at
            and _catalog_sha(catalog) == _catalog_sha(req.snapshot.catalog)
            and _orders_sha(orders) == _orders_sha(req.snapshot.orders))
    if not same:
        raise RecheckError(422, "SNAPSHOT_CONTENT_MISMATCH", "the snapshot's content (taken_at, catalog or orders) is "
                           "not what the store connector read under this snapshot id; nothing was stored")


def _still_held(req: RecheckRequest, held: Optional[HeldStore]) -> Optional[Callable[[str], None]]:
    """For a bound (catalog) re-check: a check run just before and just after the ledger write that the snapshot is
    still the one the connector holds. Snapshot ids are content hashes (StoreService._build), so the same id is the
    same content. Before the write a change refuses with nothing recorded; after it, the result is on the ledger
    (immutable, a true statement about that snapshot) and the caller is refused, told to re-check on the held one."""
    if req.snapshot.catalog is None or held is None:
        return None
    client, snapshot_id = req.client_id, req.snapshot.snapshot_id

    def check(when: str) -> None:
        if held.held_id(client) == snapshot_id:
            return
        if when == "before":
            raise RecheckError(409, "SNAPSHOT_NOT_HELD", "a newer store read replaced this snapshot before the "
                               "re-check was recorded; nothing was stored; re-check on the snapshot now held")
        raise RecheckError(409, "SNAPSHOT_CHANGED_DURING_RECHECK", "a newer store read replaced this snapshot while "
                           "the re-check was being recorded; the recorded result names the earlier snapshot; "
                           "re-check on the snapshot now held")
    return check


# ------------------------------------------------------------------ the service (idempotency + ledger)
READ_PAGE = 1000
# Falcon sweep C3-03 (class C3, unbounded wait): one _sync call reads at most MAX_SYNC_PAGES pages and stops starting
# new reads after SYNC_DEADLINE_S; past either it refuses (503) and keeps its progress, so the next request continues
# from the cursor. Round 3 (rt-siphon): overlapping calls share one in-flight read sequence (_Flight). 120 pages x
# 1,000 entries covers a full store (MAX_RECORDS results plus a supersede or void marker each). Each page read is
# bounded by what is left of the leader's own deadline (``budget`` on a ledger client that takes one, HttpLedger) and
# by the ledger client's own per-call deadline (C3-02), so a flight never runs past its leader's sync_deadline_s
# (rt-blackout on integration-7, Dec 11 2026, R1/R3: it overran by about one page). Local fix.
SYNC_DEADLINE_S = 30.0
MAX_SYNC_PAGES = 120
PAGE_READ_S = 10.0          # one page read's bound when the ledger client does not state one (HttpLedger.deadline_s)
VOID_MARKS_PER_REQUEST = 16
SUPERSEDE_EVENT_TYPE = rl.EVENT_SUPERSEDED
VOID_RULE = ("A re-check result recorded under a fix id or snapshot id whose first record in ledger order has other "
             "content is void: it binds nothing, is in no history, is never replayed and carries no figure.")
SUPERSEDE_RULE = ("A re-check's status is computed against the full ordered history of its finding and fix. A stored "
                  "result that an earlier-dated fixed re-check, recorded later, changes is superseded by this event; "
                  "the original event stays on the ledger unchanged.")


@dataclass(frozen=True)
class _Ids:
    """The hashes one request is filed under (rr_recheck_ledger: summary fields)."""
    key: str
    key40: str
    client: str
    fix_key: str            # (client, fix id): one (finding, fix) pair
    fix_content: str
    snapshot: tuple         # (client hash, snapshot id)
    snapshot_content: str
    request: str

    @classmethod
    def of(cls, req: RecheckRequest) -> "_Ids":
        """The ids of ``req``."""
        key, client = recheck_key(req), rl.sha(["client", req.client_id])[:16]
        return cls(key, key[:40], client, rl.sha(["fix", req.client_id, req.fix.fix_id])[:16], fix_sha256(req)[:32],
                   (client, req.snapshot.snapshot_id), snapshot_sha256(req.snapshot)[:32], request_sha256(req)[:32])


@dataclass
class _Flight:
    """One in-flight ledger read sequence shared by every overlapping _sync call (round 3, rt-siphon)."""
    done: threading.Event = field(default_factory=threading.Event)
    final_tick: Optional[int] = None           # the tick the flight's final (short) read was issued at
    error: Optional["RecheckError"] = None     # set when the flight failed; sharers raise it with their own tail
    retryable: bool = False                    # the flight failed reading the ledger (not a crash, not a bad entry)


_TAILS = ("the re-check may be recorded; no result is given, retry the same request", "nothing was stored")


def _with_tail(message: str, tail: str) -> str:
    """The flight leader's refusal message with this call's tail in place of the leader's (or a generic one when the
    leader crashed with no message)."""
    for t in _TAILS:
        if message.endswith(t):
            return message[: -len(t)] + tail
    return f"the evidence ledger could not be read; {tail}"


def _code(result: dict) -> str:
    """The summary's decision code of a result (rr_recheck_ledger)."""
    if result["status"] not in rl.PRESENT_STATUSES:
        return "-"
    return rl.CODE_OF_REASON.get(result["reason"], "P")


def _decision(result: dict) -> tuple[str, str, str]:
    return result["status"], _code(result), rl.after_hash(result["recurred_after_snapshot_id"])


@dataclass
class RecheckService:
    """Runs re-checks: idempotency on (finding_id, fix_id, snapshot_id), record-first on the evidence ledger, which is
    the system of record. Before each re-check the service reads the ledger's rr_recheck entries it has not read yet
    (when the ledger client can read: ``read_events``), so the conflict guards, the recurrence history and earlier
    results survive a restart and see every other process's writes. Process memory only caches what the ledger says."""
    ledger: Ledger
    max_records: int = MAX_RECORDS
    max_records_per_client: int = MAX_RECORDS_PER_CLIENT
    sync_deadline_s: float = SYNC_DEADLINE_S
    max_sync_pages: int = MAX_SYNC_PAGES
    monotonic: Callable[[], float] = field(default=time.monotonic, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _flight: Optional["_Flight"] = None                                # the in-flight ledger read, if any
    _ticks: Iterator[int] = field(default_factory=itertools.count)     # unique, increasing: arrivals and read issues
    _index: rl.Index = field(default_factory=rl.Index, repr=False)
    _cache: dict = field(default_factory=dict, repr=False)          # key40 -> (version event id, result JSON)
    _running: set = field(default_factory=set, repr=False)          # fix keys ((finding, fix) pairs) in flight
    _reserved: dict = field(default_factory=dict, repr=False)       # (client, snapshot id) -> [content, requests]

    def __post_init__(self) -> None:
        d, p = self.sync_deadline_s, self.max_sync_pages
        try:
            finite = isinstance(d, (int, float)) and math.isfinite(d)
        except OverflowError:               # rt-gremlin: an int too large for a float is a ValueError, not Overflow
            finite = False
        if isinstance(d, bool) or not finite or d <= 0:
            raise ValueError("sync_deadline_s must be a finite number of seconds above 0")
        if isinstance(p, bool) or not isinstance(p, int) or p < 1:
            raise ValueError("max_sync_pages must be a whole number of pages, at least 1")

    def run(self, req: RecheckRequest, held: Optional[HeldStore] = None) -> tuple[dict, bool]:
        """(result, replayed). Raises RecheckError on a refusal; nothing is stored unless the ledger recorded it.
        ``held`` is the store connector's held snapshot (``bind_to_held``): a NEW re-check whose snapshot carries a
        catalog must be on that snapshot, with that content; without ``held`` such a re-check is refused. A replay
        of a recorded request (same request hash, so the same snapshot content) is answered as recorded.

        Every request that read the ledger records the void markers it found missing before it answers, whatever
        the answer (a new result, a replay, a refusal): a reader that does not derive void from ledger order (an
        older build sharing the ledger) learns it only from the marker. Each marker is read back (``_learn``)."""
        _check_references(req)
        ids = _Ids.of(req)
        self._sync()
        try:
            out = self._run_read(req, ids, held)
        except RecheckError:
            self._mark_voids()
            raise
        self._mark_voids()
        return out

    def _run_read(self, req: RecheckRequest, ids: _Ids, held: Optional[HeldStore]) -> tuple[dict, bool]:
        """``run`` once the ledger is read: replay, refusal or a new re-check."""
        with self._lock:
            known = ids.key40 in self._index.records
        if not known:
            bind_to_held(req, held)
        with self._lock:
            rec = self._index.records.get(ids.key40)
            if rec is not None:
                _same_request(rec, ids)
                if rec.void is None:
                    cached = self._cached_replay(rec, ids)
                    if cached is not None:
                        return cached, True
            if rec is None or rec.void is None:
                self._admit(ids, new=rec is None)
                history = self._history(ids.fix_key, ids.key40)
        if rec is not None and rec.void is not None:
            raise _void_error(rec.void)             # run() records missing void markers before it answers
        try:
            if rec is not None:
                return self._replay(req, ids), True
            return self._new(req, ids, history, _still_held(req, held))
        finally:
            with self._lock:
                self._release(ids, new=rec is None)

    # -------------------------------------------------------------- admission (under the lock)
    def _cached_replay(self, rec: rl.Record, ids: _Ids) -> Optional[dict]:
        hit = self._cache.get(ids.key40)
        if hit is None or hit[0] != rec.current.event_id or self._pending(ids.fix_key):
            return None
        return json.loads(hit[1])

    def _admit(self, ids: _Ids, new: bool) -> None:
        """Refusals decided under the lock before any work: in flight, id reuse, capacity; then claim the pair."""
        if ids.fix_key in self._running:
            raise RecheckError(409, "RECHECK_IN_PROGRESS", "a re-check of this finding and fix is running")
        if new:
            bound = self._index.fix_content.get(ids.fix_key)
            if bound is not None and bound != ids.fix_content:
                raise RecheckError(409, "FIX_ID_CONFLICT", "this fix id is recorded for another finding or with "
                                   "other content (finding, mode, plan, applied by, applied at)")
            seen = self._index.snapshots.get(ids.snapshot)
            held = self._reserved.get(ids.snapshot)
            if (seen is not None and seen != ids.snapshot_content) or (held and held[0] != ids.snapshot_content):
                raise RecheckError(409, "SNAPSHOT_ID_CONFLICT", "this snapshot id is recorded with other content")
            if self._index.per_client.get(ids.client, 0) >= self.max_records_per_client:
                raise RecheckError(503, "RECHECK_STORE_FULL", "this client's re-check store is full; no new re-check "
                                   "is taken for it")
            if len(self._index.records) >= self.max_records:
                raise RecheckError(503, "RECHECK_STORE_FULL", "the re-check store is full; no new re-check is taken")
            self._reserved.setdefault(ids.snapshot, [ids.snapshot_content, 0])[1] += 1
        self._running.add(ids.fix_key)

    def _release(self, ids: _Ids, new: bool) -> None:
        self._running.discard(ids.fix_key)
        if new:
            held = self._reserved[ids.snapshot]
            held[1] -= 1
            if held[1] == 0:
                del self._reserved[ids.snapshot]

    def _history(self, fix_key: str, exclude: str) -> tuple:
        """Every other stored re-check of the same (finding, fix), with its current status."""
        return tuple(Prior(r.facts.snapshot_id, r.facts.taken_at, r.current.status)
                     for r in self._index.pair_records(fix_key) if r.facts.key40 != exclude)

    def _pending(self, fix_key: str) -> list:
        """Stored leak-present results of the pair that the full history now decides otherwise (to supersede)."""
        out = []
        for rec in self._index.pair_records(fix_key):
            if rec.current.status not in rl.PRESENT_STATUSES:
                continue
            history = self._history(fix_key, rec.facts.key40)
            status, code, last = present_decision(rec.facts.evidence_at, rec.facts.taken_at, history)
            if code == "P":         # no earlier fixed re-check: the re-detector's own decision stands
                continue
            after = None if last is None else last.snapshot_id
            if (status, code, rl.after_hash(after)) != rec.current.decision():
                out.append((rec, status, code, after))
        return out

    # -------------------------------------------------------------- the ledger
    def _sync(self, after_write: bool = False) -> None:
        """Read every rr_recheck ledger entry not read yet, in seq order. Fails closed: a ledger that cannot be read,
        or an entry this build cannot read, refuses the re-check (503). Before a write nothing was stored; after one
        (``after_write``) the write may be recorded, and the message says so."""
        read = getattr(self.ledger, "read_events", None)
        if read is None:
            return                  # a ledger client that cannot read (tests' memory ledger): see _learn
        tail = _TAILS[0] if after_write else _TAILS[1]
        # Falcon sweep C3-03 + round 3 (rt-siphon): no lock is held across a ledger read, and overlapping calls share
        # ONE in-flight read sequence (single-flight): the first leads it, the others wait for it (bounded by their own
        # deadline). A call returns only on a flight whose final read was issued after the call began, so it has every
        # entry written before it began; otherwise it leads or joins the next flight.
        # Round 4 (M1): a waiter is given only the time left on its own deadline, on every flight it joins.
        # B1, corrected (rt-blackout on integration-7, Dec 11 2026): the leader gives each page only what is left of
        # ITS OWN deadline (HttpLedger ``budget``) and checks the clock before every page, so a flight ends by its
        # leader's deadline. A waiter that joined later than the leader can still be refused at its own deadline
        # while the flight is reading (it joined with less time than the leader has left); it never starts a second
        # flight beside a running one: two flights would apply pages to one index out of order.
        # Q-SF4-2: a waiter whose shared flight failed READING THE LEDGER (LEDGER_UNAVAILABLE; never a crashed flight
        # or an unreadable entry) retries once, as the leader of or a sharer in a NEW flight (the failed one is cleared
        # before its sharers wake), only when its own time left is at least one page read (``_page_read_s``);
        # otherwise, and on the second failure, it answers the flight's error with its own tail.
        end = self.monotonic() + self.sync_deadline_s
        with self._lock:
            arrived = next(self._ticks)
        retried = False
        while True:
            with self._lock:
                flight, lead = self._flight, self._flight is None
                if lead:
                    flight = self._flight = _Flight()
            if lead:
                try:
                    flight.final_tick = self._read_to_end(read, tail, end)
                except RecheckError as e:
                    flight.error, flight.retryable = e, e.reason == "LEDGER_UNAVAILABLE"
                    raise
                except BaseException:
                    flight.error = RecheckError(503, "LEDGER_UNAVAILABLE", "")
                    raise
                finally:
                    with self._lock:
                        self._flight = None
                    flight.done.set()
                return
            if not self._await_flight(flight, end - self.monotonic()):
                raise RecheckError(503, "LEDGER_UNAVAILABLE", "the evidence ledger was not read to its end within "
                                   f"this request's bounds (progress is kept; retry); {tail}")
            if flight.error is not None:
                if flight.retryable and not retried and end - self.monotonic() >= self._page_read_s():
                    retried = True
                    continue
                raise RecheckError(flight.error.http_status, flight.error.reason,
                                   _with_tail(flight.error.message, tail))
            if flight.final_tick > arrived:
                return

    def _page_read_s(self) -> float:
        """How long one page read may take: the ledger client's overall per-call deadline (``deadline_s``), or
        PAGE_READ_S when it states none."""
        d = getattr(self.ledger, "deadline_s", None)
        return d if type(d) in (int, float) and d > 0 else PAGE_READ_S

    @staticmethod
    def _await_flight(flight: "_Flight", timeout: float) -> bool:
        """Wait for another call's flight to finish (True) or ``timeout`` seconds (False; at once when the timeout is
        zero or less and the flight is still running). No lock is held."""
        return flight.done.wait(timeout)

    def _read_to_end(self, read, tail: str, end: float) -> int:
        """Read and apply pages until a short one (the leader of a flight only). Returns the tick its final read was
        issued at. Bounded by the page cap and ``end``: the clock is checked before every page and each page gets only
        what is left (``budget``). With a client that cuts a page at its budget, a page is started only with at least
        as much time left as this flight's last page took (a page cut at the deadline is wasted ledger work). Past
        either bound, 503 with the progress kept."""
        cuts = takes_budget(read)
        pages, last = 0, 0.0
        while True:
            left = end - self.monotonic()
            if left <= 0 or left < last:
                raise RecheckError(503, "LEDGER_UNAVAILABLE", "the evidence ledger was not read to its end within "
                                   f"this request's bounds (progress is kept; retry); {tail}")
            with self._lock:
                after = self._index.cursor
                issued = next(self._ticks)
            started = self.monotonic()
            try:
                page = call_within(read, left, after, READ_PAGE)
            except (LedgerUnreadable, LedgerNotRecorded):
                raise RecheckError(503, "LEDGER_UNAVAILABLE",
                                   f"the evidence ledger could not be read; {tail}") from None
            pages += 1
            last = self.monotonic() - started if cuts else 0.0
            with self._lock:
                for entry in page:
                    try:
                        self._index.apply_entry(entry)
                    except rl.LedgerStateError:
                        raise RecheckError(503, "LEDGER_STATE_UNREADABLE", "the evidence ledger holds a "
                                           f"re-check record this build cannot read; {tail}") from None
            if len(page) < READ_PAGE:
                return issued
            if pages >= self.max_sync_pages:
                raise RecheckError(503, "LEDGER_UNAVAILABLE", "the evidence ledger was not read to its end within "
                                   f"this request's bounds (progress is kept; retry); {tail}")

    def _new(self, req: RecheckRequest, ids: _Ids, history: tuple,
             still_held: Optional[Callable[[str], None]] = None) -> tuple[dict, bool]:
        result, red = _evaluate_or_refuse(req, history)
        facts = rl.Facts(ids.key40, req.finding.finding_id, ids.client, ids.fix_key, ids.fix_content,
                         ids.snapshot_content, ids.request, req.snapshot.taken_at, evidence_at(red),
                         req.snapshot.snapshot_id)
        status, code, after = _decision(result)
        summary = rl.result_summary(facts, status, code, after)
        event_id = rl.result_event_id(ids.key40)
        if still_held is not None:
            still_held("before")
        try:
            self.ledger.record(event_id, EVENT_TYPE, req.finding.finding_id, result, summary)
        except LedgerConflict:
            # The ledger already holds a result for this re-check: another process, or our own earlier write whose
            # answer was lost. Read it; if it is this request's valid result, this is a replay.
            self._sync()
            rec = self._recorded(ids)
            if rec is None:
                raise _result_conflict() from None
            return self._replay(req, ids), True
        except LedgerNotRecorded:
            raise RecheckError(503, "LEDGER_UNAVAILABLE", "the evidence ledger did not confirm the re-check; it may "
                               "be recorded. No result is given: retry the same request, which returns the recorded "
                               "result or records it once") from None
        # The binding is decided by ledger order, never by our own copy: read our write back in seq order first.
        self._learn(event_id, EVENT_TYPE, req.finding.finding_id, result, summary)
        rec = self._recorded(ids)
        if rec is None or rec.versions[0].payload_sha256 != payload_sha256(result):
            raise RecheckError(503, "LEDGER_UNAVAILABLE", "the re-check was sent to the evidence ledger but was not "
                               "read back as recorded; no result is given, retry the same request")
        with self._lock:
            self._cache[ids.key40] = (event_id, _canonical(result))
        self._reconcile(ids.fix_key, strict=False)
        if still_held is not None:
            still_held("after")
        return result, False

    def _recorded(self, ids: _Ids) -> Optional[rl.Record]:
        """This re-check's record as the ledger order decides it: None if absent; 409 for another request's record
        or a void one (run() records its void marker before it answers, best effort)."""
        with self._lock:
            rec = self._index.records.get(ids.key40)
            if rec is not None:
                _same_request(rec, ids)
        if rec is not None and rec.void is not None:
            raise _void_error(rec.void)
        return rec

    def _learn(self, event_id: str, event_type: str, subject_id: str, payload: dict, summary: str) -> None:
        """After a recorded write, the index learns it the one way it learns anything: by applying ledger entries in
        seq order. A client that can read reads the ledger back; one that cannot (tests' memory ledger, one
        process) applies the entry it wrote, in the order written, through the same ``apply_entry``."""
        if getattr(self.ledger, "read_events", None) is not None:
            self._sync(after_write=True)
            return
        entry = {"kind": "event", "department": DEPARTMENT, "event_id": event_id, "event_type": event_type,
                 "subject_id": subject_id, "summary": summary, "payload_sha256": payload_sha256(payload)}
        with self._lock:
            cursor = self._index.cursor
            entry["seq"] = 0 if cursor is None else cursor + 1
            try:
                self._index.apply_entry(entry)
            except rl.LedgerStateError:
                raise RecheckError(503, "LEDGER_STATE_UNREADABLE", "a re-check record contradicts what was already "
                                   "recorded; no result is given") from None

    def _mark_voids(self) -> None:
        """Best effort: record the void marker of void results that have none yet, with at most
        VOID_MARKS_PER_REQUEST marker writes (``run`` calls this once per request). A failure changes no answer:
        every reader of this build derives void from ledger order; a later request retries.

        A record whose marker is not written now moves to the back of the queue (``Index.defer``), so no single
        record stops the others. The two failures differ: LedgerConflict (409) is about one id, which the ledger
        holds with other content. If a read of this department still shows no marker for the record, the holder is
        outside rr_recheck (event ids are global, and this department never reads it), so the marker is recorded
        under a fresh random id instead (``rr_recheck_ledger.void_event_id``) and the loop goes on. A write the
        ledger did not record, or one not read back (RecheckError), means the ledger is not taking writes now: stop."""
        budget = VOID_MARKS_PER_REQUEST
        with self._lock:
            todo = list(itertools.islice(self._index.unmarked, VOID_MARKS_PER_REQUEST))
        for key40 in todo:
            if budget == 0:
                return
            with self._lock:
                rec = self._index.unmarked.get(key40)
            if rec is None:
                continue            # marked since (read back with an earlier marker)
            budget -= 1
            try:
                self._write_void_marker(rec, None)
                continue
            except LedgerConflict:
                pass
            except (LedgerNotRecorded, RecheckError):
                self._defer(key40)
                return
            try:
                self._sync(after_write=True)
            except RecheckError:
                self._defer(key40)
                return
            with self._lock:
                held_outside = key40 in self._index.unmarked
            if not held_outside:
                continue            # the holder is this record's marker (another process or build wrote it)
            if budget == 0:
                self._defer(key40)
                return
            budget -= 1
            try:
                self._write_void_marker(rec, secrets.token_hex(16))
            except LedgerConflict:
                self._defer(key40)
            except (LedgerNotRecorded, RecheckError):
                self._defer(key40)
                return

    def _write_void_marker(self, rec: rl.Record, nonce: Optional[str]) -> None:
        """Record one void marker (under the plain id, or the random one) and read it back."""
        f, first = rec.facts, rec.versions[0]
        payload = {"agent_id": AGENT_ID, "recheck_id": "rrc-" + f.key40[:32], "finding_id": f.subject_id,
                   "snapshot_id": f.snapshot_id, "voided_event_id": first.event_id,
                   "voided_payload_sha256": first.payload_sha256, "lost_binding": rec.void, "rule": VOID_RULE}
        event_id, summary = rl.void_event_id(f.key40, nonce), rl.void_summary(rec.void, f.snapshot_id)
        self.ledger.record(event_id, rl.EVENT_VOIDED, f.subject_id, payload, summary)
        self._learn(event_id, rl.EVENT_VOIDED, f.subject_id, payload, summary)

    def _defer(self, key40: str) -> None:
        with self._lock:
            self._index.defer(key40)

    def _replay(self, req: RecheckRequest, ids: _Ids) -> dict:
        """The stored result of this exact request, recomputed and checked against the ledger: the payload hash of
        an original, the decision of a supersession. Anything else is a 409, never a silent second answer."""
        self._reconcile(ids.fix_key, strict=True)
        with self._lock:
            rec = self._index.records[ids.key40]
            history = self._history(ids.fix_key, ids.key40)
            cur, first = rec.current, rec.versions[0]
        result, _ = _evaluate_or_refuse(req, history)
        if len(rec.versions) == 1:
            same = payload_sha256(result) == cur.payload_sha256
        else:
            same = _decision(result) == cur.decision()
            result["supersession"] = {"event_id": cur.event_id, "version": len(rec.versions),
                                      "original_event_id": first.event_id, "rule": SUPERSEDE_RULE}
        if not same:
            raise _result_conflict()
        with self._lock:
            self._cache[ids.key40] = (cur.event_id, _canonical(result))
        return result

    def _reconcile(self, fix_key: str, strict: bool) -> None:
        """Supersede every stored result of the pair that the full history now decides otherwise. Strict (a replay):
        a failure refuses the request. Not strict (just after a new result was recorded): a failure leaves the
        supersession to the next request for this pair, which reconciles before it answers."""
        for attempt in range(2):
            with self._lock:
                todo = self._pending(fix_key)
            try:
                for rec, status, code, after in todo:
                    self._supersede(rec, status, code, after)
                return
            except LedgerConflict:
                if attempt == 0:
                    self._sync()
                    continue
                if strict:
                    raise _result_conflict() from None
            except LedgerNotRecorded:
                if strict:
                    raise RecheckError(503, "LEDGER_UNAVAILABLE", "the evidence ledger did not confirm a "
                                       "supersession this re-check needs; retry") from None
                return
            except RecheckError:
                if strict:          # the supersession was sent but could not be read back
                    raise
                return

    def _supersede(self, rec: rl.Record, status: str, code: str, after: Optional[str]) -> None:
        f, cur = rec.facts, rec.current
        n = len(rec.versions) + 1
        event_id = rl.version_event_id(f.key40, n)
        payload = {"agent_id": AGENT_ID, "recheck_id": "rrc-" + f.key40[:32], "finding_id": f.subject_id,
                   "snapshot_id": f.snapshot_id, "version": n, "original_event_id": rec.versions[0].event_id,
                   "supersedes_event_id": cur.event_id, "superseded_payload_sha256": cur.payload_sha256,
                   "status": status, "reason": rl.REASON_OF_CODE[code], "recurred_after_snapshot_id": after,
                   "rule": SUPERSEDE_RULE}
        summary = rl.supersede_summary(n, status, code, rl.after_hash(after))
        self.ledger.record(event_id, SUPERSEDE_EVENT_TYPE, f.subject_id, payload, summary)
        self._learn(event_id, SUPERSEDE_EVENT_TYPE, f.subject_id, payload, summary)


def _same_request(rec: rl.Record, ids: _Ids) -> None:
    if rec.facts.request != ids.request:
        raise RecheckError(409, "RECHECK_KEY_CONFLICT", "this finding, fix and snapshot were already re-checked "
                           "with a different request")


def _void_error(binding: str) -> RecheckError:
    if binding == "fix":
        return RecheckError(409, "FIX_ID_CONFLICT", "this fix id was first recorded on the evidence ledger for "
                            "another finding or with other content; this re-check is recorded as void and carries "
                            "no figure")
    return RecheckError(409, "SNAPSHOT_ID_CONFLICT", "this snapshot id was first recorded on the evidence ledger with "
                        "other content; this re-check is recorded as void and carries no figure")


def _result_conflict() -> RecheckError:
    return RecheckError(409, "RECHECK_RESULT_CONFLICT", "the evidence ledger holds another result for this "
                        "finding, fix and snapshot; nothing was stored")


def _check_references(req: RecheckRequest) -> None:
    if req.finding.client_id != req.client_id:
        raise RecheckError(422, "FINDING_OF_ANOTHER_CLIENT", "the finding belongs to another client")
    if req.fix.finding_id != req.finding.finding_id:
        raise RecheckError(422, "FIX_OF_ANOTHER_FINDING", "the fix record names another finding")


def _evaluate_or_refuse(req: RecheckRequest, history: tuple) -> tuple[dict, Redetection]:
    try:
        return _evaluate(req, history)
    except ValueError as exc:
        raise RecheckError(422, "RECHECK_INPUT_REFUSED", _bounded(str(exc))) from None


def _bounded(text: str) -> str:
    return "".join(ch if " " <= ch <= "~" else "?" for ch in text)[:300]
