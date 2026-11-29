"""
Agent: RR-P4 recurrence monitor (MVP spec v0.1, wave 2).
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
``YYYY-MM-DDTHH:MM:SSZ`` (UTC). Client, fix and business ids are 1-128 ASCII characters ``[A-Za-z0-9][A-Za-z0-9._:-]*`` (order fields
follow ``zbm_schema``). Strings
are compared exactly (``type(x) is str``); no Unicode normalisation is applied, so a look-alike, an NFKC variant or an
invisible character is refused. Order fields are then validated by ``zbm_schema.Order`` (which normalises the case
and separators of ``status``, as the real connector path does). Any malformed input raises ValueError and nothing
else; the caller's input is only read, never changed.

Rules for each due fix at each slot, in this order (the first that applies decides):
1. the slot's run was skipped -> unchecked ``run_skipped``;
2. a contact-type check with no consent valid at the run (granted at or before ``run_at`` and not revoked at or
   before it) -> unchecked ``no_consent``; the consent gate comes before anything else is looked at;
3. a detector that is not on main (every contact-type detector today) -> unchecked ``detector_unavailable``;
4. no payload for the business and detector -> unchecked ``missing_data``; an error payload -> unchecked with it;
5. RR-S3: the fixed fault class seen at any viewport of any attempt -> recurred (evidence: those viewports); else
   still fixed only when one attempt rendered all three required viewports (360x800, 390x844, 768x1024) and, for a
   tel fix, showed no phone as an image (behind an image RR-S3 does not judge the tel link); else unchecked
   ``masked_by_image_phone`` (a full render exists but every one is masked) or ``not_fully_rendered``. Attempts are
   never pieced together: a viewport missing from one attempt is not filled in from another;
6. abandoned carts: the orders placed in the run's window (after the previous run that happened, or one month before
   the first slot, up to ``run_at``) and after the fix was verified. A finding by the detector on one of them ->
   recurred (evidence: those order ids); else still fixed only when at least one such abandoned cart with a value
   above zero had a recovery attempt; else unchecked ``no_evidence``.
A fault seen always wins over an incomplete render, so a flaky render never hides a recurrence and never becomes one.

The full scan at each run calls each replayed detector once per payload (RR-S3 once per attempt). Every finding that
is not a due fix's own class is ``newly_found``, with ``known_fix_id`` set when a fix for it exists but was not yet
due; a business with a due abandoned-cart fix has no newly found carts (carts placed before the fix are the leak that
was fixed). An error payload is ``unscanned``. A newly found leak is listed again at every run while it lasts.

Alerts (never silent): every recurred, unchecked and unscanned entry raises an alert whose deadline is detection time
+ 24 h. Detection time is the run's ``run_at``; for a skipped slot it is the next run that happened, or ``as_of``.

Disclosed limits: RR-S3's page model is the harness's reading of the page (no harness is wired yet); the positive
"still fixed" test for abandoned carts (a recovered cart with a value above zero) is this module's rule, not the
detector's; contact-type fixes can never be re-checked until their detectors are on main, so they are always
unchecked; ``newly_found`` is not de-duplicated across runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from agents import abandoned_cart_coverage as cart_detector
from agents import tap_to_call as tap_detector
from zbm_schema import ORDER_STATUS_ABANDONED_CART, Order

AGENT = "RR-P4"
AGENT_ID = "recurrence-monitor-v1"
TAP = tap_detector.AGENT_ID                     # "tap-to-call-v1"
CART = cart_detector.AGENT_ID                   # "abandoned-cart-coverage-v1"
CART_KEY = "abandoned_cart_coverage"
CONTACT_DETECTORS = ("RR-S1", "RR-S2", "RR-S6")  # contact the business: need a consent valid at re-check time
REPLAYED = (TAP, CART)                          # the detectors on main this monitor replays
DETECTORS = REPLAYED + CONTACT_DETECTORS
ERRORS = ("rate_limited", "fetch_failed")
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
class Unchecked:
    fix_id: str
    reason: str


@dataclass(frozen=True)
class NewFinding:
    business_id: str
    detector: str
    key: str
    evidence: tuple
    known_fix_id: Optional[str]         # a fix for this leak exists but was not yet due at this slot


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
    unchecked: tuple
    not_yet_due: tuple
    newly_found: tuple
    unscanned: tuple
    alerts: tuple

    def as_dict(self) -> dict:
        """The report as plain data (alerts left out: one per recurred, unchecked and unscanned entry)."""
        return {"slot": self.slot, "ran": self.ran, "detected_at": self.detected_at,
                "alert_deadline": self.alert_deadline, "still_fixed": list(self.still_fixed),
                "recurred": [{"fix_id": r.fix_id, "evidence": list(r.evidence)} for r in self.recurred],
                "unchecked": [{"fix_id": u.fix_id, "reason": u.reason} for u in self.unchecked],
                "not_yet_due": list(self.not_yet_due),
                "newly_found": [{"business_id": f.business_id, "detector": f.detector, "key": f.key,
                                 "evidence": list(f.evidence), "known_fix_id": f.known_fix_id}
                                for f in self.newly_found],
                "unscanned": [{"business_id": u.business_id, "detector": u.detector, "reason": u.reason}
                              for u in self.unscanned]}


@dataclass(frozen=True)
class PlannedSlot:
    slot: str
    due: tuple                          # fix ids due at this slot
    not_yet_due: tuple


@dataclass(frozen=True)
class MonitorResult:
    client_id: str
    agent_id: str
    reports: tuple                      # RunReport, one per planned slot, in slot order
    checks: int                         # due-fix checks made (one per due fix per slot)
    detector_calls: int                 # calls into the replayed detectors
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
    out, ids, leaks = [], set(), set()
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
        if (fix.business_id, det, key) in leaks:
            raise ValueError(f"two fixes for the same leak ({fix.business_id}, {det}, {key})")
        ids.add(fix.fix_id)
        leaks.add((fix.business_id, det, key))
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


def _orders(value: object, run_at: datetime, where: str) -> list[Order]:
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
        out.append(order)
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
    """The monthly re-check plan: one PlannedSlot per slot at or before ``as_of``. ValueError on malformed input."""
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


def _scan_tap(attempts: list, bid: str, calls: _Calls) -> tuple[dict, bool, bool]:
    """Run RR-S3 on every attempt: (class -> viewports seen, a full render exists, a full render without an image
    phone exists)."""
    seen: dict = {}
    full = clear = False
    for att in attempts:
        calls.n += 1
        report = tap_detector.detect(att, business_id=bid)
        for f in report.findings:
            seen.setdefault(f.cls, set()).update(f.viewports)
        rendered = {c.viewport for c in report.viewports if c.rendered}
        if set(tap_detector.REQUIRED_VIEWPORTS) <= rendered:
            full = True
            if not any("image_only_phone" in c.faults for c in report.viewports):
                clear = True
    return seen, full, clear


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
    calls, checks, reports = _Calls(), 0, []
    window_start = _add_months(slots[0], -1)
    for k, slot in enumerate(slots):
        held = slot in runs
        if held:
            detected = runs[slot][0]
        else:
            detected = next((runs[s][0] for s in slots[k + 1:] if s in runs), as_of)
        deadline = detected + ALERT_WITHIN
        due = [by_id[i] for i in planned[k].due]
        due_leaks = {(f.business_id, f.detector, f.key) for f in due}
        still, recurred, unchecked, newly, unscanned = [], [], [], [], []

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
                        window = [o for o in body if window_start < o.placed_at <= run_at]
                        calls.n += 1
                        found = cart_detector.detect(window, client_id=client_id)
                        scans[(bid, det)] = (window, {f.entity_id for f in found})

        for fix in due:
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
                seen, full, clear = scan
                if fix.key in seen:
                    recurred.append(Recurrence(fix.fix_id, tuple(sorted(seen[fix.key]))))
                elif clear or (full and not fix.key.startswith("tel_")):
                    still.append(fix.fix_id)
                else:
                    unchecked.append(Unchecked(fix.fix_id, "masked_by_image_phone" if full else "not_fully_rendered"))
            else:
                window, leaking = scan
                after = [o for o in window if o.placed_at > fix.verified_at]
                back = sorted(o.order_id for o in after if o.order_id in leaking)
                if back:
                    recurred.append(Recurrence(fix.fix_id, tuple(back)))
                elif any(o.status == ORDER_STATUS_ABANDONED_CART and o.recovery_attempted and o.subtotal_usd > 0
                         for o in after):
                    still.append(fix.fix_id)
                else:
                    unchecked.append(Unchecked(fix.fix_id, "no_evidence"))

        for (bid, det), scan in scans.items():
            if det == TAP:
                found = {cls: tuple(sorted(vps)) for cls, vps in scan[0].items()}
            else:
                found = {CART_KEY: tuple(sorted(scan[1]))} if scan[1] else {}
            for cls, evidence in found.items():
                if (bid, det, cls) in due_leaks:
                    continue
                known = next((f.fix_id for f in fixes if (f.business_id, f.detector, f.key) == (bid, det, cls)), None)
                newly.append(NewFinding(bid, det, cls, evidence, known))

        if held:
            window_start = runs[slot][0]
        at, until = _iso(detected), _iso(deadline)
        recurred.sort(key=lambda r: r.fix_id)
        unchecked.sort(key=lambda u: u.fix_id)
        newly.sort(key=lambda f: (f.business_id, f.detector, f.key))
        unscanned.sort(key=lambda u: (u.business_id, u.detector))
        alerts = ([Alert("recurrence", r.fix_id, "leak is back", at, until) for r in recurred]
                  + [Alert("unchecked", u.fix_id, u.reason, at, until) for u in unchecked]
                  + [Alert("unscanned", f"{u.business_id} {u.detector}", u.reason, at, until) for u in unscanned])
        reports.append(RunReport(_iso(slot), held, at, until, tuple(sorted(still)), tuple(recurred),
                                 tuple(unchecked), planned[k].not_yet_due, tuple(newly), tuple(unscanned),
                                 tuple(alerts)))
    return MonitorResult(client_id, AGENT_ID, tuple(reports), checks, calls.n)
