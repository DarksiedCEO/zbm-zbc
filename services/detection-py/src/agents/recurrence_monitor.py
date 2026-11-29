"""
Agent: RR-P4 recurrence monitor (MVP spec v0.1, wave 2; AEGIS round 1 rulings applied).
Single job: watch every verified fix once a month and alert when the leak comes back; at each monthly run, also scan
for leaks no verified fix covers.

At MVP the agent is a deterministic planner and evaluator over fixture-shaped input. It imports only the standard
library, ``zbm_schema`` (to read orders the way the store connector hands them over) and the two detectors on main
that it replays: ``agents.tap_to_call`` (RR-S3) and ``agents.abandoned_cart_coverage``. It does not import RR-P1 (the
fix verifier, being built in parallel), performs no network I/O, reads no clock (the schedule, every run time and
"now" are inputs), uses no randomness and makes no LLM call (``external_calls`` is 0).

Input (``monitor(request)``): a dict with exactly ``client_id``, ``schedule``, ``fixes``, ``consents`` and ``runs``.
- ``schedule``: ``{"first_run": T, "as_of": T}``. Runs are monthly on the first run's day of month (1-28) and time,
  planned for every slot at or before ``as_of`` (at most 60 slots).
- ``fixes``: the fixes RR-P1 verified, each ``{"fix_id", "business_id", "detector", "key", "verified_at": T}``.
  ``detector`` is ``tap-to-call-v1`` (``key`` one of its five fault classes), ``abandoned-cart-coverage-v1``
  (``key`` ``abandoned_cart_coverage``), or a contact-type detector ``RR-S1``, ``RR-S2`` or ``RR-S6`` (``key`` a
  lowercase slug). A fix is due at a slot when it was verified strictly before the slot.
- ``consents``: ``{"business_id", "detector", "granted_at": T, "revoked_at": T or null}`` for contact-type checks.
- ``runs``: the runs that happened, each ``{"slot": T, "run_at": T, "data": [entry, ...]}``, one entry
  ``{"business_id", "detector", "payload"}`` per business and replayed detector (at most one each).
  A run serves one planned slot (``slot <= run_at <`` the next slot, ``run_at <= as_of``); a slot with no run was
  skipped. Payloads: ``{"attempts": [page model, ...]}`` (1-3 render attempts, each the RR-S3 page model) or
  ``{"orders": [order, ...]}`` (``zbm_schema.Order`` fields), or ``{"error": "rate_limited" | "fetch_failed"}``.
Sizes are bounded: at most 60 slots and 60 runs, 500 fixes, 1000 consents, 1000 entries per run, 3 attempts, 5000
orders per payload and 500 line items per order (zbm_schema bounds them further). T is exactly
``YYYY-MM-DDTHH:MM:SSZ`` (UTC). Client, fix and business ids are 1-128 ASCII characters
``[A-Za-z0-9][A-Za-z0-9._:-]*`` (order fields follow ``zbm_schema``). Strings are compared exactly (``type(x) is
str``); no Unicode normalisation is applied, so a look-alike, an NFKC variant or an invisible character is refused.
Order fields are then validated by ``zbm_schema.Order``; the monitor itself matches the order status exactly as sent
(see carts below). Any malformed input raises ValueError and nothing else; the caller's input is only read, never
changed.

Refixes: of the due fixes for one leak (same business, detector and key) the newest by ``verified_at`` (then fix id)
is live and every older one is ``superseded`` (kept in each report's history, not checked, no alert). An older fix
may be superseded only if it recurred at a run no later than the newer fix's ``verified_at``; two due fixes for one
leak where the older never recurred by then are both live and unrecurred, and raise ValueError.

Rules for each live fix at each slot, in this order (the first that applies decides):
1. the slot's run was skipped -> unchecked ``run_skipped``;
2. a contact-type check with no consent valid at the run (granted at or before ``run_at`` and not revoked at or
   before it) -> unchecked ``no_consent``; the consent gate comes before anything else is looked at;
3. a detector that is not on main (every contact-type detector today) -> unchecked ``detector_unavailable``;
4. no payload for the business and detector -> unchecked ``missing_data``; an error payload -> unchecked with it;
5. RR-S3, by fault family (``FAMILIES``, read off the detector: one viewport shows at most one of
   ``image_only_phone``, ``tel_missing``, ``tel_broken``; ``popup_covers_call`` and ``tap_target_small`` stand
   alone): any class of the fix's family seen at any viewport of any attempt -> recurred (evidence: those
   viewports). Otherwise still fixed only when one attempt rendered every viewport it lists, including the three
   required ones (360x800, 390x844, 768x1024), so the detector's verdict on it is not ``needs_review``; otherwise
   unchecked ``not_fully_rendered``. Attempts are never pieced together;
6. abandoned carts are judged by order id, once per fix. The candidates are the orders in the payload placed after
   the fix's ``verified_at`` that were not judged for this fix at an earlier run, whatever their ``placed_at``: so a
   cart from a month whose read failed or was skipped, a cart that synced late, and a post-fix cart older than a
   month are all judged at the next successful read. An unrecovered cart with status exactly ``abandoned_cart``
   placed less than ``RECOVERY_GRACE`` before ``run_at`` is pending: not judged now, judged at the next read that
   hands it over. Of the rest, a detector finding -> recurred (evidence: those order ids); else a status that is not
   exactly one of ``KNOWN_STATUSES`` -> unchecked ``unknown_order_status`` (case and separator variants included:
   the detector would read ``Abandoned_Cart`` as an abandoned cart, the monitor refuses to guess); else any pending
   cart -> ``pending`` (no alert); else still fixed only when a judged cart is an abandoned cart worth more than zero
   with a recovery attempt; else unchecked ``no_evidence``.
A fault seen always wins over an incomplete render, so a flaky render never hides a recurrence and never becomes one.

The full scan at each run calls each replayed detector once per payload (RR-S3 once per attempt; carts with a known
status). An RR-S3 finding whose family no live fix of that business covers is ``newly_found``. A cart finding is
``newly_found`` when the store has no live cart fix; carts are judged by the scan once per order id, from one month
before the first slot on, with the same pending rule, and an unknown status makes the store ``unscanned``
(``unknown_order_status``). ``known_fix_id`` names a fix for exactly that class that was not yet due. An error payload
is ``unscanned``. An RR-S3 leak is listed again at every run while it lasts.

Alerts (never silent): every recurred, unchecked and unscanned entry raises an alert whose deadline is detection time
+ 24 h; pending and superseded entries raise none. Detection time is the run's ``run_at``; for a skipped slot it is
the next run that happened, or ``as_of``. ``recurrence_alerts`` and ``unchecked_alerts`` are counted separately.

Disclosed limits: RR-S3's page model is the harness's reading of the page (no harness is wired yet);
``RECOVERY_GRACE`` is a guess (UNVERIFIED) until real recovery-flow timing is known; a pending cart the store never
hands over again is never judged; the positive "still fixed" test for carts is this module's rule, not the
detector's; contact-type fixes can never be re-checked until their detectors are on main, so they are always
unchecked; the cart scan ignores carts older than a month before the first slot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from agents import abandoned_cart_coverage as cart_detector
from agents import tap_to_call as tap_detector
from zbm_schema import Order

AGENT = "RR-P4"
AGENT_ID = "recurrence-monitor-v1"
TAP = tap_detector.AGENT_ID                     # "tap-to-call-v1"
CART = cart_detector.AGENT_ID                   # "abandoned-cart-coverage-v1"
CART_KEY = "abandoned_cart_coverage"
CONTACT_DETECTORS = ("RR-S1", "RR-S2", "RR-S6")  # contact the business: need a consent valid at re-check time
REPLAYED = (TAP, CART)                          # the detectors on main this monitor replays
DETECTORS = REPLAYED + CONTACT_DETECTORS
ERRORS = ("rate_limited", "fetch_failed")
# RR-S3 fault families, read off tap_to_call._judge: the phone shown as an image, else a missing tel: link, else a
# malformed one (one viewport shows at most one of the three); the pop-up and the tap target are independent checks.
FAMILIES = (("image_only_phone", "tel_broken", "tel_missing"), ("popup_covers_call",), ("tap_target_small",))
FAMILY = {cls: fam for fam in FAMILIES for cls in fam}
KNOWN_STATUSES = ("abandoned_cart", "cancelled", "completed")
# UNVERIFIED: how long a store's recovery flow may take to send its first email or text. 24 h is a guess until real
# recovery-flow timing is measured; an unrecovered cart younger than this is pending, not a leak.
RECOVERY_GRACE = timedelta(hours=24)
ALERT_WITHIN = timedelta(hours=24)
MAX_SLOTS, MAX_FIXES, MAX_CONSENTS, MAX_ENTRIES, MAX_ATTEMPTS, MAX_ORDERS = 60, 500, 1000, 1000, 3, 5000
MAX_LINE_ITEMS = 500
ORDER_FIELDS = frozenset({"order_id", "customer_id", "placed_at", "status", "line_items", "source_platform",
                          "recovery_attempted"})
LINE_FIELDS = frozenset({"sku", "unit_price_usd", "quantity"})

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_]{0,63}", re.ASCII)
_TIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z", re.ASCII)
_ISO = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class Recurrence:
    fix_id: str
    evidence: tuple                     # viewports (RR-S3) or order ids (abandoned carts), sorted


@dataclass(frozen=True)
class Pending:
    fix_id: str
    evidence: tuple                     # the carts still inside RECOVERY_GRACE, sorted


@dataclass(frozen=True)
class Unchecked:
    fix_id: str
    reason: str


@dataclass(frozen=True)
class NewFinding:
    business_id: str
    detector: str
    key: str
    evidence: tuple
    known_fix_id: Optional[str]         # a fix for exactly this class exists but was not yet due at this slot


@dataclass(frozen=True)
class Unscanned:
    business_id: str
    detector: str
    reason: str


@dataclass(frozen=True)
class Alert:
    kind: str                           # "recurrence" | "unchecked" | "unscanned"
    subject: str                        # the fix id, or "<business_id> <detector>" for an unscanned payload
    reason: str
    detected_at: str
    deadline: str                       # detected_at + 24 h


@dataclass(frozen=True)
class RunReport:
    slot: str
    ran: bool
    detected_at: str
    alert_deadline: str
    still_fixed: tuple
    recurred: tuple
    pending: tuple
    unchecked: tuple
    not_yet_due: tuple
    superseded: tuple
    newly_found: tuple
    unscanned: tuple
    alerts: tuple

    def as_dict(self) -> dict:
        """The report as plain data (alerts left out: one per recurred, unchecked and unscanned entry)."""
        return {"slot": self.slot, "ran": self.ran, "detected_at": self.detected_at,
                "alert_deadline": self.alert_deadline, "still_fixed": list(self.still_fixed),
                "recurred": [{"fix_id": r.fix_id, "evidence": list(r.evidence)} for r in self.recurred],
                "pending": [{"fix_id": p.fix_id, "evidence": list(p.evidence)} for p in self.pending],
                "unchecked": [{"fix_id": u.fix_id, "reason": u.reason} for u in self.unchecked],
                "not_yet_due": list(self.not_yet_due), "superseded": list(self.superseded),
                "newly_found": [{"business_id": f.business_id, "detector": f.detector, "key": f.key,
                                 "evidence": list(f.evidence), "known_fix_id": f.known_fix_id}
                                for f in self.newly_found],
                "unscanned": [{"business_id": u.business_id, "detector": u.detector, "reason": u.reason}
                              for u in self.unscanned]}


@dataclass(frozen=True)
class PlannedSlot:
    slot: str
    due: tuple                          # fix ids due at this slot (superseding is decided while running)
    not_yet_due: tuple


@dataclass(frozen=True)
class MonitorResult:
    client_id: str
    agent_id: str
    reports: tuple                      # RunReport, one per planned slot, in slot order
    checks: int                         # live-fix checks made (one per live fix per slot)
    detector_calls: int                 # calls into the replayed detectors
    recurrence_alerts: int              # the <= 2% false-alert bar is measured on these
    unchecked_alerts: int               # unchecked fixes and unscanned payloads
    external_calls: int = 0             # cost per run: no network, no LLM


@dataclass(frozen=True)
class _Fix:
    fix_id: str
    business_id: str
    detector: str
    key: str
    verified_at: datetime


# ------------------------------------------------------------------ validation helpers
def _time(value: object, name: str) -> datetime:
    if type(value) is not str:
        raise ValueError(f"{name} must be a UTC time YYYY-MM-DDTHH:MM:SSZ")
    m = _TIME_RE.fullmatch(value)
    if not m:
        raise ValueError(f"{name} must be a UTC time YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime(*(int(g) for g in m.groups()), tzinfo=timezone.utc)
    except ValueError:
        raise ValueError(f"{name} is not a real date and time") from None


def _id(value: object, name: str) -> str:
    if type(value) is not str or not _ID_RE.fullmatch(value):
        raise ValueError(f"{name} must be 1-128 ASCII letters, digits or . _ : -")
    return value


def _obj(value: object, keys: frozenset, name: str) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{name} must be an object")
    for k in value:
        if type(k) is not str:
            raise ValueError(f"{name}: every field name must be text")
    if set(value) != keys:
        raise ValueError(f"{name} must hold exactly the fields {sorted(keys)}")
    return value


def _list(value: object, most: int, name: str) -> list:
    if type(value) is not list:
        raise ValueError(f"{name} must be a list")
    if len(value) > most:
        raise ValueError(f"{name}: at most {most} entries")
    return value


def _add_months(t: datetime, k: int) -> datetime:
    y, m = divmod(t.month - 1 + k, 12)
    return t.replace(year=t.year + y, month=m + 1)


def _iso(t: datetime) -> str:
    return t.strftime(_ISO)


def _slots(schedule: object) -> tuple[list[datetime], datetime]:
    schedule = _obj(schedule, frozenset({"first_run", "as_of"}), "schedule")
    first = _time(schedule["first_run"], "schedule.first_run")
    as_of = _time(schedule["as_of"], "schedule.as_of")
    if first.day > 28:
        raise ValueError("schedule.first_run must fall on day 1-28, so every month has the run day")
    if as_of < first:
        raise ValueError("schedule.as_of is before the first run")
    slots = []
    while _add_months(first, len(slots)) <= as_of:
        if len(slots) == MAX_SLOTS:
            raise ValueError(f"at most {MAX_SLOTS} monthly slots")
        slots.append(_add_months(first, len(slots)))
    return slots, as_of


def _fixes(value: object) -> list[_Fix]:
    out, ids = [], set()
    for n, f in enumerate(_list(value, MAX_FIXES, "fixes")):
        f = _obj(f, frozenset({"fix_id", "business_id", "detector", "key", "verified_at"}), f"fixes[{n}]")
        det = f["detector"]
        if type(det) is not str or det not in DETECTORS:
            raise ValueError(f"fixes[{n}].detector must be exactly one of {DETECTORS}")
        key = f["key"]
        allowed = (tap_detector.FAULTS if det == TAP else (CART_KEY,) if det == CART else None)
        if type(key) is not str or (allowed is not None and key not in allowed) or \
                (allowed is None and not _SLUG_RE.fullmatch(key)):
            raise ValueError(f"fixes[{n}].key is not a class of {det}")
        fix = _Fix(_id(f["fix_id"], f"fixes[{n}].fix_id"), _id(f["business_id"], f"fixes[{n}].business_id"),
                   det, key, _time(f["verified_at"], f"fixes[{n}].verified_at"))
        if fix.fix_id in ids:
            raise ValueError(f"fix id {fix.fix_id} appears twice")
        ids.add(fix.fix_id)
        out.append(fix)
    return out


def _consents(value: object) -> list[tuple]:
    out = []
    for n, c in enumerate(_list(value, MAX_CONSENTS, "consents")):
        c = _obj(c, frozenset({"business_id", "detector", "granted_at", "revoked_at"}), f"consents[{n}]")
        det = c["detector"]
        if type(det) is not str or det not in CONTACT_DETECTORS:
            raise ValueError(f"consents[{n}].detector must be exactly one of {CONTACT_DETECTORS}")
        granted = _time(c["granted_at"], f"consents[{n}].granted_at")
        revoked = None if c["revoked_at"] is None else _time(c["revoked_at"], f"consents[{n}].revoked_at")
        if revoked is not None and revoked <= granted:
            raise ValueError(f"consents[{n}] is revoked before it was granted")
        out.append((_id(c["business_id"], f"consents[{n}].business_id"), det, granted, revoked))
    return out


def _orders(value: object, run_at: datetime, where: str) -> list[tuple]:
    """[(Order, the status exactly as the store sent it)]."""
    out, seen = [], set()
    for n, o in enumerate(_list(value, MAX_ORDERS, f"{where}.orders")):
        here = f"{where}.orders[{n}]"
        o = _obj(o, ORDER_FIELDS, here)
        for k in ("order_id", "customer_id", "status", "source_platform"):
            if type(o[k]) is not str:
                raise ValueError(f"{here}.{k} must be text")
        if type(o["recovery_attempted"]) is not bool:
            raise ValueError(f"{here}.recovery_attempted must be true or false")
        placed = _time(o["placed_at"], f"{here}.placed_at")
        for j, li in enumerate(_list(o["line_items"], MAX_LINE_ITEMS, f"{here}.line_items")):
            li = _obj(li, LINE_FIELDS, f"{here}.line_items[{j}]")
            if type(li["sku"]) is not str or type(li["unit_price_usd"]) is not str or type(li["quantity"]) is not int:
                raise ValueError(f"{here}.line_items[{j}]: sku and unit_price_usd are text, quantity an int")
        if placed > run_at:
            raise ValueError(f"{here} was placed after the run read the store")
        try:
            order = Order.model_validate(o)
        except ValueError as exc:
            raise ValueError(f"{here} is not a valid order: {exc}") from None
        if order.order_id in seen:
            raise ValueError(f"{here}: order id {order.order_id} appears twice")
        seen.add(order.order_id)
        out.append((order, o["status"]))
    return out


def _payload(value: object, det: str, run_at: datetime, where: str):
    """('error', reason) | ('attempts', [mobile pages]) | ('orders', [Order])."""
    if type(value) is not dict or len(value) != 1:
        raise ValueError(f"{where} must hold exactly one of attempts, orders or error")
    (k,) = value
    if k == "error":
        if type(value[k]) is not str or value[k] not in ERRORS:
            raise ValueError(f"{where}.error must be exactly one of {ERRORS}")
        return "error", value[k]
    if det == TAP and k == "attempts":
        attempts = _list(value[k], MAX_ATTEMPTS, f"{where}.attempts")
        if not attempts:
            raise ValueError(f"{where}.attempts must hold at least one render attempt")
        return "attempts", attempts
    if det == CART and k == "orders":
        return "orders", _orders(value[k], run_at, where)
    raise ValueError(f"{where} must hold {'attempts' if det == TAP else 'orders'} or error")


# ------------------------------------------------------------------ the plan
def plan(fixes: list, schedule: dict) -> tuple:
    """The monthly re-check plan: one PlannedSlot per slot at or before ``as_of``. ValueError on malformed input.
    Which of two due fixes for one leak is live depends on recurrences, so it is decided by ``monitor``."""
    try:
        slots, _as_of = _slots(schedule)
        return _plan(_fixes(fixes), slots)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the fixes or the schedule cannot be read") from exc


def _plan(fixes: list[_Fix], slots: list[datetime]) -> tuple:
    return tuple(PlannedSlot(_iso(s), tuple(sorted(f.fix_id for f in fixes if f.verified_at < s)),
                             tuple(sorted(f.fix_id for f in fixes if not f.verified_at < s))) for s in slots)


# ------------------------------------------------------------------ the run
def monitor(request: dict) -> MonitorResult:
    """Plan the monthly re-checks and run them over the runs that happened. Malformed input raises ValueError only."""
    try:
        return _monitor(request)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the monitoring request cannot be read") from exc


class _Calls:
    def __init__(self) -> None:
        self.n = 0


def _scan_tap(attempts: list, bid: str, calls: _Calls) -> tuple[dict, bool]:
    """Run RR-S3 on every attempt: (class -> viewports seen, one attempt rendered fully)."""
    seen: dict = {}
    full = False
    for att in attempts:
        calls.n += 1
        report = tap_detector.detect(att, business_id=bid)
        for f in report.findings:
            seen.setdefault(f.cls, set()).update(f.viewports)
        listed = {c.viewport for c in report.viewports}
        if report.one_tap_call != "needs_review" and set(tap_detector.REQUIRED_VIEWPORTS) <= listed and \
                all(c.rendered for c in report.viewports):
            full = True
    return seen, full


def _waiting(order: Order, raw: str, run_at: datetime) -> bool:
    return raw == "abandoned_cart" and order.recovery_attempted is False and run_at - order.placed_at < RECOVERY_GRACE


def _live(due: list[_Fix], first_back: dict) -> tuple[list[_Fix], list[str]]:
    """The newest due fix per leak is live; older ones are superseded, and must have recurred in time."""
    newest: dict = {}
    superseded = []
    for f in sorted(due, key=lambda f: (f.verified_at, f.fix_id)):
        leak = (f.business_id, f.detector, f.key)
        old = newest.get(leak)
        if old is not None:
            back = first_back.get(old.fix_id)
            if back is None or back > f.verified_at:
                raise ValueError(f"fixes {old.fix_id} and {f.fix_id} are both live for one leak and the older "
                                 "has not recurred by the newer one's verification")
            superseded.append(old.fix_id)
        newest[leak] = f
    return list(newest.values()), superseded


def _monitor(request: object) -> MonitorResult:
    request = _obj(request, frozenset({"client_id", "schedule", "fixes", "consents", "runs"}), "request")
    client_id = _id(request["client_id"], "client_id")
    slots, as_of = _slots(request["schedule"])
    fixes = _fixes(request["fixes"])
    consents = _consents(request["consents"])
    planned = _plan(fixes, slots)
    slot_index = {s: i for i, s in enumerate(slots)}

    runs: dict = {}
    for n, r in enumerate(_list(request["runs"], MAX_SLOTS, "runs")):
        r = _obj(r, frozenset({"slot", "run_at", "data"}), f"runs[{n}]")
        slot = _time(r["slot"], f"runs[{n}].slot")
        run_at = _time(r["run_at"], f"runs[{n}].run_at")
        if slot not in slot_index:
            raise ValueError(f"runs[{n}].slot is not a planned monthly slot")
        if slot in runs:
            raise ValueError(f"two runs for the slot {_iso(slot)}")
        if not slot <= run_at < _add_months(slots[0], slot_index[slot] + 1) or run_at > as_of:
            raise ValueError(f"runs[{n}].run_at must be in its slot's month and not after as_of")
        parsed: dict = {}
        for j, e in enumerate(_list(r["data"], MAX_ENTRIES, f"runs[{n}].data")):
            where = f"runs[{n}].data[{j}]"
            e = _obj(e, frozenset({"business_id", "detector", "payload"}), where)
            bid = _id(e["business_id"], f"{where}.business_id")
            det = e["detector"]
            if type(det) is not str or det not in REPLAYED:
                raise ValueError(f"{where}.detector must be exactly one of {REPLAYED}")
            if det in parsed.setdefault(bid, {}):
                raise ValueError(f"{where}: two entries for {bid} and {det}")
            parsed[bid][det] = _payload(e["payload"], det, run_at, where)
        runs[slot] = (run_at, parsed)

    by_id = {f.fix_id: f for f in fixes}
    judged = {f.fix_id: set() for f in fixes}   # order ids judged for each cart fix
    scanned: dict = {}                          # order ids judged by the cart scan, per store
    first_back: dict = {}                       # fix id -> run_at of its first recurrence
    scan_floor = _add_months(slots[0], -1)
    calls, checks, n_rec, n_unc, reports = _Calls(), 0, 0, 0, []
    for k, slot in enumerate(slots):
        held = slot in runs
        if held:
            detected = runs[slot][0]
        else:
            detected = next((runs[s][0] for s in slots[k + 1:] if s in runs), as_of)
        deadline = detected + ALERT_WITHIN
        live, superseded = _live([by_id[i] for i in planned[k].due], first_back)
        families: dict = {}
        for f in live:
            families.setdefault((f.business_id, f.detector), set()).add(FAMILY.get(f.key, (f.key,)))
        still, recurred, pending, unchecked, newly, unscanned = [], [], [], [], [], []

        scans: dict = {}
        if held:
            run_at, data = runs[slot]
            for bid, per in data.items():
                for det, (kind, body) in per.items():
                    if kind == "error":
                        unscanned.append(Unscanned(bid, det, body))
                    elif kind == "attempts":
                        scans[(bid, det)] = _scan_tap(body, bid, calls)
                    else:
                        calls.n += 1
                        found = cart_detector.detect([o for o, raw in body if raw in KNOWN_STATUSES],
                                                     client_id=client_id)
                        scans[(bid, det)] = (body, {f.entity_id for f in found})

        for fix in live:
            checks += 1
            if not held:
                unchecked.append(Unchecked(fix.fix_id, "run_skipped"))
                continue
            if fix.detector in CONTACT_DETECTORS and not any(
                    b == fix.business_id and d == fix.detector and g <= run_at and (r is None or run_at < r)
                    for b, d, g, r in consents):
                unchecked.append(Unchecked(fix.fix_id, "no_consent"))   # consent gate first: nothing is run
                continue
            if fix.detector not in REPLAYED:
                unchecked.append(Unchecked(fix.fix_id, "detector_unavailable"))
                continue
            entry = data.get(fix.business_id, {}).get(fix.detector)
            if entry is None:
                unchecked.append(Unchecked(fix.fix_id, "missing_data"))
                continue
            if entry[0] == "error":
                unchecked.append(Unchecked(fix.fix_id, entry[1]))
                continue
            scan = scans[(fix.business_id, fix.detector)]
            if fix.detector == TAP:
                seen, full = scan
                back = {vp for cls in FAMILY[fix.key] for vp in seen.get(cls, ())}
                if back:
                    recurred.append(Recurrence(fix.fix_id, tuple(sorted(back))))
                elif full:
                    still.append(fix.fix_id)
                else:
                    unchecked.append(Unchecked(fix.fix_id, "not_fully_rendered"))
                continue
            orders, leaking = scan
            fresh = [(o, raw) for o, raw in orders if o.order_id not in judged[fix.fix_id]
                     and o.placed_at > fix.verified_at]
            wait = [o.order_id for o, raw in fresh if _waiting(o, raw, run_at)]
            ripe = [(o, raw) for o, raw in fresh if o.order_id not in wait]
            judged[fix.fix_id].update(o.order_id for o, _raw in ripe)
            lost = sorted(o.order_id for o, _raw in ripe if o.order_id in leaking)
            if lost:
                recurred.append(Recurrence(fix.fix_id, tuple(lost)))
            elif any(raw not in KNOWN_STATUSES for _o, raw in ripe):
                unchecked.append(Unchecked(fix.fix_id, "unknown_order_status"))
            elif wait:
                pending.append(Pending(fix.fix_id, tuple(sorted(wait))))
            elif any(raw == "abandoned_cart" and o.recovery_attempted and o.subtotal_usd > 0 for o, raw in ripe):
                still.append(fix.fix_id)
            else:
                unchecked.append(Unchecked(fix.fix_id, "no_evidence"))

        for r in recurred:
            first_back.setdefault(r.fix_id, detected)

        for (bid, det), scan in scans.items():
            covered = families.get((bid, det), set())
            if det == TAP:
                found = {cls: tuple(sorted(vps)) for cls, vps in scan[0].items() if FAMILY[cls] not in covered}
            else:
                orders, leaking = scan
                prior = scanned.setdefault(bid, set())
                fresh = [(o, raw) for o, raw in orders if o.order_id not in prior and o.placed_at > scan_floor
                         and not _waiting(o, raw, run_at)]
                prior.update(o.order_id for o, _raw in fresh)
                if any(raw not in KNOWN_STATUSES for _o, raw in fresh):
                    unscanned.append(Unscanned(bid, det, "unknown_order_status"))
                lost = tuple(sorted(o.order_id for o, _raw in fresh if o.order_id in leaking))
                found = {CART_KEY: lost} if lost and (CART_KEY,) not in covered else {}
            for cls, evidence in found.items():
                known = next((f.fix_id for f in fixes if f.fix_id in planned[k].not_yet_due
                              and (f.business_id, f.detector, f.key) == (bid, det, cls)), None)
                newly.append(NewFinding(bid, det, cls, evidence, known))

        at, until = _iso(detected), _iso(deadline)
        recurred.sort(key=lambda r: r.fix_id)
        pending.sort(key=lambda p: p.fix_id)
        unchecked.sort(key=lambda u: u.fix_id)
        newly.sort(key=lambda f: (f.business_id, f.detector, f.key))
        unscanned.sort(key=lambda u: (u.business_id, u.detector, u.reason))
        alerts = ([Alert("recurrence", r.fix_id, "leak is back", at, until) for r in recurred]
                  + [Alert("unchecked", u.fix_id, u.reason, at, until) for u in unchecked]
                  + [Alert("unscanned", f"{u.business_id} {u.detector}", u.reason, at, until) for u in unscanned])
        n_rec += len(recurred)
        n_unc += len(unchecked) + len(unscanned)
        reports.append(RunReport(_iso(slot), held, at, until, tuple(sorted(still)), tuple(recurred), tuple(pending),
                                 tuple(unchecked), planned[k].not_yet_due, tuple(sorted(superseded)),
                                 tuple(newly), tuple(unscanned), tuple(alerts)))
    return MonitorResult(client_id, AGENT_ID, tuple(reports), checks, calls.n, n_rec, n_unc)
