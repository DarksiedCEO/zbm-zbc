"""
Agent: RR-P4 recurrence monitor (MVP spec v0.1, wave 2; AEGIS rounds 1-3 rulings applied).
Single job: watch every verified fix once a month and alert when the leak comes back; at each monthly run, also scan
for leaks no verified fix covers.

At MVP the agent is a deterministic planner and evaluator over fixture-shaped input. It imports only the standard
library, ``zbm_schema`` (to read orders the way the store connector hands them over) and the detectors on main that
it replays: ``agents.tap_to_call`` (RR-S3), ``agents.abandoned_cart_coverage``, ``agents.form_reply_tester``
(RR-S1), ``agents.gbp_completeness`` (RR-S4) and ``agents.review_health`` (RR-S5). It does not import RR-P1 (the
fix verifier, being built in parallel), performs no network I/O, reads no clock (the schedule, every run time and
"now" are inputs), uses no randomness and makes no LLM call (``external_calls`` is 0).

Input (``monitor(request)``): a dict with exactly ``client_id``, ``schedule``, ``fixes``, ``consents`` and ``runs``.
- ``schedule``: ``{"first_run": T, "as_of": T}``. Runs are monthly on the first run's day of month (1-28) and time,
  planned for every slot at or before ``as_of`` (at most 60 slots).
- ``fixes``: the fixes RR-P1 verified, each ``{"fix_id", "business_id", "detector", "key", "verified_at": T}``; an
  RR-S1 fix may add ``"forms"`` (1-20 distinct RR-S1 form ids its verified evidence named).
  ``detector`` and ``key``: ``tap-to-call-v1`` (one of its five fault classes), ``abandoned-cart-coverage-v1``
  (``abandoned_cart_coverage``), ``RR-S1``, ``RR-S4`` or ``RR-S5`` (one of that detector's ``CLASSES``), or
  ``RR-S2`` / ``RR-S6`` (a lowercase slug). A fix is due at a slot when it was verified strictly before the slot.
- ``consents``: ``{"business_id", "detector", "granted_at": T, "revoked_at": T or null}`` for the contact-type
  detectors ``RR-S1``, ``RR-S2`` and ``RR-S6``.
- ``runs``: the runs that happened, each ``{"slot": T, "run_at": T, "data": [entry, ...]}``, one entry
  ``{"business_id", "detector", "payload"}`` per business and replayed detector (at most one each).
  A run serves one planned slot (``slot <= run_at <`` the next slot, ``run_at <= as_of``); a slot with no run was
  skipped. A payload is ``{"error": "rate_limited" | "fetch_failed"}`` or exactly one of:
  RR-S3 ``{"attempts": [page model, ...]}`` (1-3 render attempts, each the RR-S3 page model);
  carts ``{"orders": [order, ...]}`` (``zbm_schema.Order`` fields);
  RR-S1 ``{"form_test": {"business", "now", "local_time", "tests_already_sent", "observations"}}`` (the inputs of
  ``form_reply_tester.plan_tests`` and ``evaluate``; ``now`` is an int of epoch seconds, not after ``run_at``, and
  ``business.business_id`` must be the entry's business);
  RR-S4 ``{"profile": {"listing", "client_record"}}`` (the inputs of ``gbp_completeness.score``);
  RR-S5 ``{"reviews": [review, ...]}`` (the reviews ``review_health.detect`` reads, ages counted back from the read).
Sizes are bounded: at most 60 slots and 60 runs, 500 fixes, 1000 consents, 1000 entries per run, 3 attempts, 5000
orders per payload and 500 line items per order (zbm_schema and each replayed detector bound the rest). T is exactly
``YYYY-MM-DDTHH:MM:SSZ`` (UTC). Client, fix and business ids are 1-128 ASCII characters
``[A-Za-z0-9][A-Za-z0-9._:-]*`` (order fields follow ``zbm_schema``; an order's ``source_platform`` must be a
lowercase slug ``[a-z0-9][a-z0-9_]*`` of at most 32 characters). Strings are compared exactly (``type(x) is str``);
no Unicode normalisation is applied, so a look-alike, an NFKC variant or an invisible character is refused. Order
fields are then validated by ``zbm_schema.Order``; the monitor itself matches the order status exactly as sent (see
carts below). A payload a replayed detector refuses (including a business id outside that detector's own id rule)
raises its ValueError. Any malformed input raises ValueError and nothing else; the caller's input is only read,
never changed.

Leak identity is the fault FAMILY (``family(detector, key)``), the same unit recurrence is judged by: RR-S3
``FAMILIES`` (one viewport shows at most one of ``image_only_phone``, ``tel_missing``, ``tel_broken``;
``popup_covers_call`` and ``tap_target_small`` stand alone), RR-S1 (``form_slow_reply`` with ``form_never_replied``:
both are RR-S1's reading of the first human reply on one submission), RR-S4 (``gbp_missing_field`` with
``gbp_empty_field``; ``gbp_wrong_phone``; ``gbp_wrong_hours``); every other class is its own family. A fix carries
no page or field (an RR-S1 fix's optional ``forms`` only says where to look, see rule 7), so one leak is (business,
detector, family). Refixes: of the due fixes for one leak the newest by ``verified_at``
(then fix id) is live and every older one is ``superseded`` (kept in each report's history, not checked, no alert),
so a ``tel_missing`` fix refixed as ``tel_broken`` alerts once per run, not twice. An older fix may be superseded only
if it recurred at a run no later than the newer fix's ``verified_at`` (a recurrence exactly at it counts); two due
fixes for one leak where the older never recurred by then are both live and unrecurred, and raise ValueError.

Rules for each live fix at each slot, in this order (the first that applies decides):
1. the slot's run was skipped -> unchecked ``run_skipped``;
2. a contact-type check (``RR-S1``, ``RR-S2``, ``RR-S6``) with no consent valid at the run (granted at or before
   ``run_at`` and not revoked at or before it) -> unchecked ``no_consent``; the consent gate comes before anything
   else is looked at, and without it the detector is never called, not even by the scan;
3. a detector that is not replayed (``RR-S2``: its result is a caller's experience, not a leak class, so there is
   nothing to match a fix against; ``RR-S6``: not on main) -> unchecked ``detector_unavailable``;
4. no payload for the business and detector -> unchecked ``missing_data``; an error payload -> unchecked with it;
5. RR-S3: any class of the fix's family seen at any viewport of any attempt -> recurred (evidence: those
   viewports). Otherwise still fixed only when one attempt rendered every viewport it lists, including the three
   required ones (360x800, 390x844, 768x1024), so the detector's verdict on it is not ``needs_review``; otherwise
   unchecked ``not_fully_rendered``. Attempts are never pieced together;
6. abandoned carts are judged per order, once per fix; an order is (business, ``source_platform``, ``order_id``),
   so one id from two platforms is two orders and a repeat within one platform raises ValueError. The candidates are
   the orders in the payload placed after the fix's ``verified_at`` that are not in the fix's judged ledger, whatever
   their ``placed_at``: so a cart from a month whose read failed or was skipped, a cart that synced late, and a
   post-fix cart older than a month are all judged at the next successful read. An unrecovered cart with status
   exactly ``abandoned_cart`` placed less than ``RECOVERY_GRACE`` before ``run_at`` is pending: not judged now,
   judged at the next read that hands it over. Of the rest, a detector finding -> recurred (evidence:
   ``<source_platform>:<order_id>`` of those carts); else a status that is not exactly one of ``KNOWN_STATUSES`` ->
   unchecked ``unknown_order_status`` (case and separator variants included: the detector would read
   ``Abandoned_Cart`` as an abandoned cart, the monitor refuses to guess); else any pending cart -> ``pending`` (no
   alert); else still fixed only when a judged cart is an abandoned cart worth more than zero with a recovery
   attempt; else unchecked ``no_evidence``. Only orders with a known status enter the judged ledger: an order whose
   status was unknown at this read is judged again, normally, at the next read that hands it over (so an
   unrecovered ``abandoned_cart`` past the grace is then a recurrence);
7. RR-S1, RR-S4, RR-S5: the detector's findings of the fix's family -> recurred (evidence: RR-S1 the form ids,
   RR-S4 the faulty fields, RR-S5 the class). RR-S1 also recurs on the raw observation of a submission the form
   accepted (no script error, no captcha loop, an accepted HTTP status, every step completed) when it shows the reply
   family's fault itself: no human reply in a watch of at least ``NEVER_WATCH_SECONDS``, or a first human reply more
   than ``SLOW_REPLY_SECONDS`` after submit, whatever class RR-S1 gave the form. Otherwise still fixed only when the
   detector measured that family: RR-S1 when the plan was not refused, every planned form was submitted and
   measured, nothing went to a person (``needs_person`` empty), no form was left untested, and no form was masked:
   RR-S1 gives each form only its FIRST problem in ``CLASSES`` order, so on a form classed ``k`` every class after
   ``k`` is unmeasured; a fix whose family is unmeasured on a form is unchecked ``masked_by_earlier_fault`` and is
   listed under ``needs_review`` with those forms (its alert is of kind ``needs_review``). Before that, for RR-S1:
   a form whose observation holds a time strictly after ``run_at`` (the submission, the watch's end or any reply) is not
   measured and its findings are not used, and with no recurrence the fix is unchecked ``evidence_after_run``; and
   every form the fix must be looked for on (the fix's optional ``forms``, plus every form RR-S1 tested for the
   business at an earlier run with valid consent and an accepted plan) must be in this run's crawl, else unchecked
   ``form_missing`` (also when that set is empty: a fix that names no form, at its business's first tested run).
   RR-S4 when every field the family reads has a status other than ``needs_review`` and ``not_read`` (``gbp_wrong_phone`` and ``gbp_wrong_hours`` need the
   phone or the hours to read ``ok`` or ``wrong``); RR-S5 when the class is not left unmeasured
   (``no_organic_reviews`` leaves the reply rate, reply speed and star trend unmeasured, ``no_replies`` the reply
   speed, and ``star_trend_needs_both_windows`` the trend), a class RR-S5 leaves to a person is unmeasured too
   (``S5_FLAG_AFFECTS``: a reply dated after the scan, the reply rate and speed; a burst, every class scored on the
   organic reviews; any other flag, every class), and on an empty read (no review inside the detector's window)
   ``review_burst`` is unmeasured. Else unchecked ``not_measured`` (``detector_flagged`` for a flagged class,
   ``empty_read`` for an RR-S5 empty read); a refused RR-S1 plan -> unchecked ``detector_refused``.
A fault seen always wins over an incomplete check, so a flaky render never hides a recurrence and never becomes one.

The full scan at each run calls each replayed detector once per payload (RR-S3 once per attempt; carts with a known
status once per ``source_platform``; RR-S1 ``plan_tests`` and, unless the plan is refused, ``evaluate``; RR-S1 only
with a consent valid at the run, else the payload is ``unscanned`` ``no_consent``). A finding whose family no live
fix of that business and detector covers is ``newly_found``. A cart finding is ``newly_found`` when the store has no
live cart fix; carts are judged by the scan once per order, from one month before the first slot on, with the same
pending rule and the same known-status ledger rule, and an unknown status makes the store ``unscanned``
(``unknown_order_status``). ``known_fix_id`` names a fix for exactly that class that was not yet due. An error
payload is ``unscanned``, and so is a refused RR-S1 plan (``detector_refused``). A finding of the other detectors is
listed again at every run while it lasts.

Alerts (never silent): every recurred, unchecked and unscanned entry raises an alert whose deadline is detection time
+ 24 h (kind ``recurrence``, ``unchecked``, or ``needs_review`` for a masked fix, or ``unscanned``); pending and
superseded entries raise none. Detection time is the run's ``run_at``; for a skipped slot it is
the next run that happened, or ``as_of``. ``recurrence_alerts`` and ``unchecked_alerts`` (unchecked fixes, masked ones
included, and unscanned payloads) are counted separately.

Disclosed limits: RR-S3's page model is the harness's reading of the page (no harness is wired yet), and so are the
RR-S1 observations, the RR-S4 listing and the RR-S5 review list; ``RECOVERY_GRACE`` is a guess (UNVERIFIED) until real
recovery-flow timing is known; a pending or unknown-status cart the store never hands over again is never judged;
the positive "still fixed" tests for carts, RR-S1, RR-S4 and RR-S5 are this module's rules, not the detectors';
RR-S2 and RR-S6 fixes are always unchecked; the cart scan ignores carts older than a month before the first slot;
RR-S1's own consent record (inside its business input) is checked by RR-S1 as well, in addition to the monitor's
consent gate. Live wiring is OFF: the store connector's statuses (``pending``, ``paid`` ...) are not in
``KNOWN_STATUSES``, so until an explicit connector-status mapping exists every live cart read would come back
unchecked (fail closed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from agents import abandoned_cart_coverage as cart_detector
from agents import form_reply_tester as form_detector
from agents import gbp_completeness as gbp_detector
from agents import review_health as review_detector
from agents import tap_to_call as tap_detector
from zbm_schema import Order

AGENT = "RR-P4"
AGENT_ID = "recurrence-monitor-v1"
TAP = tap_detector.AGENT_ID                     # "tap-to-call-v1"
CART = cart_detector.AGENT_ID                   # "abandoned-cart-coverage-v1"
FORM = form_detector.AGENT                      # "RR-S1"
GBP = gbp_detector.AGENT                        # "RR-S4"
REVIEWS = review_detector.AGENT                 # "RR-S5"
CART_KEY = "abandoned_cart_coverage"
CONTACT_DETECTORS = (FORM, "RR-S2", "RR-S6")    # contact the business: need a consent valid at re-check time
REPLAYED = (TAP, CART, FORM, GBP, REVIEWS)      # the detectors on main this monitor replays
NOT_REPLAYED = ("RR-S2", "RR-S6")
DETECTORS = REPLAYED + NOT_REPLAYED
CLASSES = {TAP: tap_detector.FAULTS, CART: (CART_KEY,), FORM: form_detector.CLASSES, GBP: gbp_detector.CLASSES,
           REVIEWS: review_detector.CLASSES}
PAYLOAD_KEY = {TAP: "attempts", CART: "orders", FORM: "form_test", GBP: "profile", REVIEWS: "reviews"}
ERRORS = ("rate_limited", "fetch_failed")
# RR-S3 fault families, read off tap_to_call._judge: the phone shown as an image, else a missing tel: link, else a
# malformed one (one viewport shows at most one of the three); the pop-up and the tap target are independent checks.
FAMILIES = (("image_only_phone", "tel_broken", "tel_missing"), ("popup_covers_call",), ("tap_target_small",))
FAMILY = {cls: fam for fam in FAMILIES for cls in fam}
# RR-S1: the first human reply decides both (slow, or none in a full watch); one leak.
REPLY_FAMILY = ("form_slow_reply", "form_never_replied")
# Every replayed detector's families. RR-S4: a field that was missing and is now empty (or the reverse) is the same
# leak; the phone and the hours are their own. Every other class is its own family.
DETECTOR_FAMILIES = {
    TAP: FAMILIES,
    CART: ((CART_KEY,),),
    FORM: tuple((c,) for c in form_detector.CLASSES if c not in REPLY_FAMILY) + (REPLY_FAMILY,),
    GBP: (("gbp_empty_field", "gbp_missing_field"), ("gbp_wrong_hours",), ("gbp_wrong_phone",)),
    REVIEWS: tuple((c,) for c in review_detector.CLASSES),
}
ORDER = {c: i for i, c in enumerate(form_detector.CLASSES)}   # RR-S1's first-match order (form_reply_tester._classify)
MASKED = "masked_by_earlier_fault"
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
FORM_TEST_FIELDS = frozenset({"business", "now", "local_time", "tests_already_sent", "observations"})
PROFILE_FIELDS = frozenset({"listing", "client_record"})
# RR-S5: which classes each not-measured reason leaves unmeasured (read off review_health._judge).
S5_UNMEASURED = {"no_organic_reviews": ("review_low_reply_rate", "review_slow_reply", "review_star_trend_down"),
                 "no_replies": ("review_slow_reply",),
                 "star_trend_needs_both_windows": ("review_star_trend_down",)}
# RR-S5's "a person checks" flags and the classes each leaves unmeasured: a reply dated after the scan makes the reply
# rate and speed unreliable; a burst sets reviews aside (genuine ones on a burst day too), so every class scored on the
# organic reviews is unreliable. The burst class itself is measured by the burst. Any other flag affects every class.
S5_PERSON_CHECKS = review_detector.FLAG_ONLY
S5_FLAG_AFFECTS = {"reply_dated_after_scan": ("review_low_reply_rate", "review_slow_reply"),
                   "review_burst": ("review_low_reply_rate", "review_recency_gap", "review_slow_reply",
                                    "review_star_trend_down")}
# RR-S4: the field statuses a family can be judged on.
_GBP_JUDGED = ("ok", "missing", "empty", "wrong", "not_applicable")
_GBP_SINGLE = {("gbp_wrong_phone",): "phone", ("gbp_wrong_hours",): "hours"}
_GBP_EVIDENCE = {"gbp_missing_field": "missing", "gbp_empty_field": "empty"}

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_]{0,63}", re.ASCII)
_FORM_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", re.ASCII)    # form_reply_tester's form id rule
MAX_FIX_FORMS = form_detector.MAX_FORMS
_PLATFORM_RE = re.compile(r"[a-z0-9][a-z0-9_]{0,31}", re.ASCII)
_TIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z", re.ASCII)
_ISO = "%Y-%m-%dT%H:%M:%SZ"


def family(detector: str, key: str) -> tuple:
    """The fault family of ``key`` for ``detector``: the unit a leak is identified and judged by."""
    for fam in DETECTOR_FAMILIES.get(detector, ()):
        if key in fam:
            return fam
    return (key,)


@dataclass(frozen=True)
class Recurrence:
    fix_id: str
    evidence: tuple                     # viewports, "<platform>:<order id>"s, form ids, fields or the class; sorted


@dataclass(frozen=True)
class Pending:
    fix_id: str
    evidence: tuple                     # the carts still inside RECOVERY_GRACE ("<platform>:<order id>"), sorted


@dataclass(frozen=True)
class Unchecked:
    fix_id: str
    reason: str


@dataclass(frozen=True)
class NeedsReview:
    fix_id: str
    reason: str                         # "masked_by_earlier_fault"
    evidence: tuple                     # the forms where an earlier fault left the fix's family unmeasured, sorted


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
    needs_review: tuple = ()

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
                              for u in self.unscanned],
                "needs_review": [{"fix_id": n.fix_id, "reason": n.reason, "evidence": list(n.evidence)}
                                 for n in self.needs_review]}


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
    forms: frozenset = frozenset()      # RR-S1: the forms the fix's evidence named (optional)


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
        if type(f) is dict and "forms" in f:
            forms = _form_ids(f["forms"], f"fixes[{n}].forms")
            if f.get("detector") != FORM:
                raise ValueError(f"fixes[{n}].forms is for RR-S1 fixes only")
            f = {k: v for k, v in f.items() if k != "forms"}
        else:
            forms = frozenset()
        f = _obj(f, frozenset({"fix_id", "business_id", "detector", "key", "verified_at"}), f"fixes[{n}]")
        det = f["detector"]
        if type(det) is not str or det not in DETECTORS:
            raise ValueError(f"fixes[{n}].detector must be exactly one of {DETECTORS}")
        key = f["key"]
        allowed = CLASSES.get(det)
        if type(key) is not str or (allowed is not None and key not in allowed) or \
                (allowed is None and not _SLUG_RE.fullmatch(key)):
            raise ValueError(f"fixes[{n}].key is not a class of {det}")
        fix = _Fix(_id(f["fix_id"], f"fixes[{n}].fix_id"), _id(f["business_id"], f"fixes[{n}].business_id"),
                   det, key, _time(f["verified_at"], f"fixes[{n}].verified_at"), forms)
        if fix.fix_id in ids:
            raise ValueError(f"fix id {fix.fix_id} appears twice")
        ids.add(fix.fix_id)
        out.append(fix)
    return out


def _form_ids(value: object, name: str) -> frozenset:
    forms = _list(value, MAX_FIX_FORMS, name)
    if not forms or any(type(x) is not str or not _FORM_ID_RE.fullmatch(x) for x in forms) or \
            len(set(forms)) != len(forms):
        raise ValueError(f"{name} must be 1-{MAX_FIX_FORMS} distinct RR-S1 form ids")
    return frozenset(forms)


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


def _consented(consents: list, bid: str, det: str, at: datetime) -> bool:
    return any(b == bid and d == det and g <= at and (r is None or at < r) for b, d, g, r in consents)


def _orders(value: object, run_at: datetime, where: str) -> list[tuple]:
    """[(Order, the status exactly as the store sent it, the order's key (platform, order id))]."""
    out, seen = [], set()
    for n, o in enumerate(_list(value, MAX_ORDERS, f"{where}.orders")):
        here = f"{where}.orders[{n}]"
        o = _obj(o, ORDER_FIELDS, here)
        for k in ("order_id", "customer_id", "status", "source_platform"):
            if type(o[k]) is not str:
                raise ValueError(f"{here}.{k} must be text")
        if not _PLATFORM_RE.fullmatch(o["source_platform"]):
            raise ValueError(f"{here}.source_platform must be a lowercase slug of at most 32 characters")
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
        key = (o["source_platform"], order.order_id)
        if key in seen:
            raise ValueError(f"{here}: order id {order.order_id} appears twice for {key[0]}")
        seen.add(key)
        out.append((order, o["status"], key))
    return out


def _payload(value: object, det: str, run_at: datetime, where: str):
    """('error', reason) or (the detector's payload key, the payload read shallowly; the detector reads the rest)."""
    if type(value) is not dict or len(value) != 1:
        raise ValueError(f"{where} must hold exactly one field")
    (k,) = value
    if k == "error":
        if type(value[k]) is not str or value[k] not in ERRORS:
            raise ValueError(f"{where}.error must be exactly one of {ERRORS}")
        return "error", value[k]
    if k != PAYLOAD_KEY[det]:
        raise ValueError(f"{where} must hold {PAYLOAD_KEY[det]} or error")
    body = value[k]
    if det == TAP:
        attempts = _list(body, MAX_ATTEMPTS, f"{where}.attempts")
        if not attempts:
            raise ValueError(f"{where}.attempts must hold at least one render attempt")
        return k, attempts
    if det == CART:
        return k, _orders(body, run_at, where)
    if det == FORM:
        body = _obj(body, FORM_TEST_FIELDS, f"{where}.form_test")
        planned = body["now"]
        if type(planned) is not int or not 0 <= planned <= int(run_at.timestamp()):
            raise ValueError(f"{where}.form_test.now must be an int of epoch seconds, not after run_at")
        return k, body
    if det == GBP:
        return k, _obj(body, PROFILE_FIELDS, f"{where}.profile")
    return k, _list(body, review_detector.MAX_REVIEWS, f"{where}.reviews")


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


def _scan_cart(body: list, client_id: str, calls: _Calls) -> set:
    """The keys (platform, order id) of the carts the detector flags; it reads one platform's orders per call, since
    its finding names the order id only."""
    by_platform: dict = {}
    for o, raw, key in body:
        if raw in KNOWN_STATUSES:
            by_platform.setdefault(key[0], []).append(o)
    leaking = set()
    for platform in sorted(by_platform):
        calls.n += 1
        leaking.update((platform, f.entity_id) for f in cart_detector.detect(by_platform[platform],
                                                                             client_id=client_id))
    return leaking


def _accepted(o: dict, steps: int) -> bool:
    return (o["js_error"] is False and o["captcha"] != "loop" and o["http_status"] in form_detector.ACCEPTED_STATUS
            and o["steps_completed"] >= steps)


def _reply_fault(o: dict) -> bool:
    """The raw observation shows the reply family's fault: no human reply in a full watch, or a slow first one."""
    human = sorted(r["at"] for r in o["replies"] if r["human"] is True)
    if not human:
        return o["watch_ended_at"] - o["submitted_at"] >= form_detector.NEVER_WATCH_SECONDS
    return human[0] - o["submitted_at"] > form_detector.SLOW_REPLY_SECONDS


def _late(o: dict, read: int) -> bool:
    """Evidence dated after the run read it: the submission, the watch's end or any reply. RR-S1 already refuses a
    watch ending before the submission and a reply outside the watch, so in practice this is the watch's end; the
    other two terms are kept so the rule does not rest on RR-S1's validation."""
    return o["submitted_at"] > read or o["watch_ended_at"] > read or any(r["at"] > read for r in o["replies"])


def _scan_form(body: dict, bid: str, run_at: datetime, calls: _Calls):
    """RR-S1: ('refused', reason) or ('form', class -> form ids, complete, form id -> its class or None, reply-family
    forms evidenced by the raw observation, forms with evidence dated after run_at, the forms in the crawl, the
    forms tested). A late form's findings and observation are never used."""
    business = body["business"]
    if type(business) is not dict or business.get("business_id") != bid:
        raise ValueError(f"the RR-S1 business must be {bid}")
    calls.n += 1
    test_plan = form_detector.plan_tests(business, now=body["now"], local_time=body["local_time"],
                                         tests_already_sent=body["tests_already_sent"])
    if test_plan.refusal is not None:
        return "refused", test_plan.refusal
    calls.n += 1
    report = form_detector.evaluate(business, test_plan, body["observations"])
    found: dict = {}
    for f in report.findings:
        found.setdefault(f.cls, set()).add(f.form_id)
    complete = bool(not report.needs_person and not test_plan.not_tested and test_plan.submissions
                    and len(report.measurements) == len(test_plan.submissions))
    raw_back, late = set(), set()
    read = int(run_at.timestamp())
    by_test = {o["test_id"]: o for o in body["observations"]}      # read by evaluate already: exact types
    for sub in test_plan.submissions:
        o = by_test[sub.test_id]
        if _late(o, read):
            late.add(sub.form_id)
        elif _accepted(o, sub.steps) and _reply_fault(o):
            raw_back.add(sub.form_id)
    per_form = {m.form_id: (m.outcome if m.outcome in form_detector.CLASSES else None) for m in report.measurements
                if m.form_id not in late}
    found = {c: tuple(sorted(v - late)) for c, v in found.items() if v - late}
    crawl = frozenset(f["form_id"] for f in business["website"]["forms"])
    tested = frozenset(sub.form_id for sub in test_plan.submissions)
    return "form", found, complete, per_form, raw_back, late, crawl, tested


def _scan_gbp(body: dict, bid: str, calls: _Calls):
    """RR-S4: ('classes', class -> faulty fields, the families it measured)."""
    calls.n += 1
    out = gbp_detector.score(body["listing"], body["client_record"], business_id=bid)
    status = {f: out["fields"][f]["status"] for f in gbp_detector.FIELD_ORDER}
    found = {}
    for f in out["findings"]:
        cls = f["class"]
        want = _GBP_EVIDENCE.get(cls)
        found[cls] = (tuple(x for x in gbp_detector.FIELD_ORDER if status[x] == want) if want is not None
                      else (_GBP_SINGLE[(cls,)],))
    measured = set()
    for fam in DETECTOR_FAMILIES[GBP]:
        field = _GBP_SINGLE.get(fam)
        if field is None:
            if all(s in _GBP_JUDGED for s in status.values()):
                measured.add(fam)
        elif status[field] in ("ok", "wrong"):
            measured.add(fam)
    return "classes", found, measured, {}


def _scan_reviews(body: list, bid: str, calls: _Calls):
    """RR-S5: ('classes', class -> (class,), the families it measured, the reason for an unmeasured one). An empty
    read (no review inside the detector's window) measures no burst either."""
    calls.n += 1
    health = review_detector.detect({"business_id": bid, "reviews": body})
    found = {f.cls: (f.cls,) for f in health.findings}
    why = {c: "not_measured" for reason, _text in health.not_measured for c in S5_UNMEASURED.get(reason, ())}
    flagged = {reason for reason, _text, _ids in health.anomalies}
    if any(f.cls in S5_PERSON_CHECKS for f in health.findings):
        flagged.add("review_burst")
    for reason in sorted(flagged):
        for c in S5_FLAG_AFFECTS.get(reason, review_detector.CLASSES):   # an unknown flag affects every class
            why.setdefault(c, "detector_flagged")
    if health.metrics["reviews_in_window"] == 0:
        for c in review_detector.CLASSES:
            if c in why or c == "review_burst":
                why[c] = "empty_read"
    return "classes", found, {(c,) for c in review_detector.CLASSES if c not in why}, why


def _waiting(order: Order, raw: str, run_at: datetime) -> bool:
    return raw == "abandoned_cart" and order.recovery_attempted is False and run_at - order.placed_at < RECOVERY_GRACE


def _live(due: list[_Fix], first_back: dict) -> tuple[list[_Fix], list[str]]:
    """The newest due fix per leak (business, detector, family) is live; older ones are superseded, and must have
    recurred in time."""
    newest: dict = {}
    superseded = []
    for f in sorted(due, key=lambda f: (f.verified_at, f.fix_id)):
        leak = (f.business_id, f.detector, family(f.detector, f.key))
        old = newest.get(leak)
        if old is not None:
            back = first_back.get(old.fix_id)
            if back is None or back > f.verified_at:
                raise ValueError(f"fixes {old.fix_id} and {f.fix_id} are both live for one leak and the older "
                                 "has not recurred by the newer one's verification")
            superseded.append(old.fix_id)
        newest[leak] = f
    return list(newest.values()), superseded


def _ref(key: tuple) -> str:
    return f"{key[0]}:{key[1]}"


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
    judged = {f.fix_id: set() for f in fixes}   # (business, platform, order id) judged for each cart fix
    scanned: set = set()                        # (business, platform, order id) judged by the cart scan
    first_back: dict = {}                       # fix id -> run_at of its first recurrence
    s1_forms: dict = {}                         # business -> RR-S1 forms tested at earlier runs
    fix_forms = {f.fix_id: set(f.forms) for f in fixes}     # RR-S1 fix -> the forms its verified evidence named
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
            families.setdefault((f.business_id, f.detector), set()).add(family(f.detector, f.key))
        still, recurred, pending, unchecked, newly, unscanned, review = [], [], [], [], [], [], []

        scans: dict = {}
        if held:
            run_at, data = runs[slot]
            for bid, per in data.items():
                for det, (kind, body) in per.items():
                    if kind == "error":
                        unscanned.append(Unscanned(bid, det, body))
                    elif det in CONTACT_DETECTORS and not _consented(consents, bid, det, run_at):
                        unscanned.append(Unscanned(bid, det, "no_consent"))     # never run without consent
                    elif det == TAP:
                        scans[(bid, det)] = _scan_tap(body, bid, calls)
                    elif det == CART:
                        scans[(bid, det)] = (body, _scan_cart(body, client_id, calls))
                    elif det == FORM:
                        scans[(bid, det)] = _scan_form(body, bid, run_at, calls)
                    elif det == GBP:
                        scans[(bid, det)] = _scan_gbp(body, bid, calls)
                    else:
                        scans[(bid, det)] = _scan_reviews(body, bid, calls)

        for fix in live:
            checks += 1
            if not held:
                unchecked.append(Unchecked(fix.fix_id, "run_skipped"))
                continue
            if fix.detector in CONTACT_DETECTORS and not _consented(consents, fix.business_id, fix.detector, run_at):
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
            fam = family(fix.detector, fix.key)
            if fix.detector == TAP:
                seen, full = scan
                back = {vp for cls in fam for vp in seen.get(cls, ())}
                if back:
                    recurred.append(Recurrence(fix.fix_id, tuple(sorted(back))))
                elif full:
                    still.append(fix.fix_id)
                else:
                    unchecked.append(Unchecked(fix.fix_id, "not_fully_rendered"))
                continue
            if scan[0] == "refused":
                unchecked.append(Unchecked(fix.fix_id, "detector_refused"))
                continue
            if scan[0] == "form":
                _kind, found, complete, per_form, raw_back, late, crawl, _tested = scan
                back = {e for cls in fam for e in found.get(cls, ())}
                if fam == REPLY_FAMILY:
                    back |= raw_back
                masked = sorted(f for f, out in per_form.items() if out is not None and
                                any(ORDER[c] > ORDER[out] for c in fam))
                need = s1_forms.get(fix.business_id, set()) | fix_forms[fix.fix_id]
                if back:
                    recurred.append(Recurrence(fix.fix_id, tuple(sorted(back))))
                elif late:
                    unchecked.append(Unchecked(fix.fix_id, "evidence_after_run"))
                elif not need or need - crawl:
                    unchecked.append(Unchecked(fix.fix_id, "form_missing"))   # or no form known to look for
                elif not complete:
                    unchecked.append(Unchecked(fix.fix_id, "not_measured"))
                elif masked:
                    unchecked.append(Unchecked(fix.fix_id, MASKED))
                    review.append(NeedsReview(fix.fix_id, MASKED, tuple(masked)))
                else:
                    still.append(fix.fix_id)
                continue
            if fix.detector != CART:
                _kind, found, measured, why = scan
                back = {e for cls in fam for e in found.get(cls, ())}
                if back:
                    recurred.append(Recurrence(fix.fix_id, tuple(sorted(back))))
                elif fam in measured:
                    still.append(fix.fix_id)
                else:
                    unchecked.append(Unchecked(fix.fix_id, next((why[c] for c in fam if c in why), "not_measured")))
                continue
            orders, leaking = scan
            ledger = judged[fix.fix_id]
            fresh = [(o, raw, key) for o, raw, key in orders if (fix.business_id,) + key not in ledger
                     and o.placed_at > fix.verified_at]
            wait = [key for o, raw, key in fresh if _waiting(o, raw, run_at)]
            ripe = [(o, raw, key) for o, raw, key in fresh if key not in wait]
            # only a known status is judged: an unknown one is judged again at the next read (fail closed)
            ledger.update((fix.business_id,) + key for _o, raw, key in ripe if raw in KNOWN_STATUSES)
            lost = sorted(_ref(key) for _o, _raw, key in ripe if key in leaking)
            if lost:
                recurred.append(Recurrence(fix.fix_id, tuple(lost)))
            elif any(raw not in KNOWN_STATUSES for _o, raw, _key in ripe):
                unchecked.append(Unchecked(fix.fix_id, "unknown_order_status"))
            elif wait:
                pending.append(Pending(fix.fix_id, tuple(sorted(_ref(key) for key in wait))))
            elif any(raw == "abandoned_cart" and o.recovery_attempted and o.subtotal_usd > 0 for o, raw, _k in ripe):
                still.append(fix.fix_id)
            else:
                unchecked.append(Unchecked(fix.fix_id, "no_evidence"))

        for r in recurred:
            first_back.setdefault(r.fix_id, detected)
        # an RR-S1 recurrence's forms were tested at this run, so the per-business memory below holds them
        for (bid, det), scan in scans.items():
            if scan[0] == "form":
                s1_forms.setdefault(bid, set()).update(scan[7])

        for (bid, det), scan in scans.items():
            covered = families.get((bid, det), set())
            if det == TAP:
                found = {cls: tuple(sorted(vps)) for cls, vps in scan[0].items() if family(det, cls) not in covered}
            elif det == CART:
                orders, leaking = scan
                fresh = [(o, raw, key) for o, raw, key in orders if (bid,) + key not in scanned
                         and o.placed_at > scan_floor and not _waiting(o, raw, run_at)]
                scanned.update((bid,) + key for _o, raw, key in fresh if raw in KNOWN_STATUSES)
                if any(raw not in KNOWN_STATUSES for _o, raw, _key in fresh):
                    unscanned.append(Unscanned(bid, det, "unknown_order_status"))
                lost = tuple(sorted(_ref(key) for _o, _raw, key in fresh if key in leaking))
                found = {CART_KEY: lost} if lost and (CART_KEY,) not in covered else {}
            elif scan[0] == "refused":
                unscanned.append(Unscanned(bid, det, "detector_refused"))
                found = {}
            else:
                found = {cls: ev for cls, ev in scan[1].items() if family(det, cls) not in covered}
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
        review.sort(key=lambda r: r.fix_id)
        alerts = ([Alert("recurrence", r.fix_id, "leak is back", at, until) for r in recurred]
                  + [Alert("needs_review" if u.reason == MASKED else "unchecked", u.fix_id, u.reason, at, until)
                     for u in unchecked]
                  + [Alert("unscanned", f"{u.business_id} {u.detector}", u.reason, at, until) for u in unscanned])
        n_rec += len(recurred)
        n_unc += len(unchecked) + len(unscanned)
        reports.append(RunReport(_iso(slot), held, at, until, tuple(sorted(still)), tuple(recurred), tuple(pending),
                                 tuple(unchecked), planned[k].not_yet_due, tuple(sorted(superseded)),
                                 tuple(newly), tuple(unscanned), tuple(alerts), tuple(review)))
    return MonitorResult(client_id, AGENT_ID, tuple(reports), checks, calls.n, n_rec, n_unc)
