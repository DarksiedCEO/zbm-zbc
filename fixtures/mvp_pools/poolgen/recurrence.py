"""RR-P4 recurrence-monitor timelines: verified fixes watched month by month (test-set spec v0 for RR-P4).

Each timeline is one client: the fixes RR-P1 verified (which detector, which business, which leak class, when),
the consent records on file, a monthly schedule (first run and "now"), and the data each monthly run read (one entry
per business and detector). A run that was skipped has no record at all. The monitor must say, per scheduled run and
per fix, whether the fix still holds, whether the leak came back, whether a cart is still pending its recovery flow,
or that it could not tell (and alert); and it must list the leaks the run's full scan found that no fix covers.

Detectors in the data are the two that are on main in detection-py and fit a monthly re-check:
- ``tap-to-call-v1`` (RR-S3): the harness's mobile page model per viewport, one or more render attempts per run;
- ``abandoned-cart-coverage-v1``: the store's orders as the connector reads them.
Fixes for the contact-type detectors RR-S1 (form test) and RR-S2 (after-hours call test) also appear: neither is on
main, and each needs a valid consent record at re-check time.

Planted, per fix (``SCENARIOS``). RR-S3: a fix that holds; a recurrence after a theme update, an app reinstall or a
staff edit; a recurrence that goes away again; a recurrence followed by a NEW verified fix for the same leak (the old
fix is superseded); a flaky first render with a clean retry (NOT a recurrence); a page never fully rendered; an extra
viewport not rendered, or a phone image on an extra viewport; a rate-limited read; a business missing from a run; a
different class of the same family (phone shown as an image after a tel fix: a recurrence); a recurrence as another
class of the family refixed under that class (the refix supersedes the first fix: one leak, one alert); a fault of
another family (newly found, not a recurrence); a fix verified mid-timeline. Carts: a fix that holds; a recurrence
after an app reinstall or a staff edit; a month with no evidence; stale pre-fix orders; a rate-limited read followed by the
carried leak; a late-synced cart (placed before the store's last read, first seen now); a fix verified long before
the first run, with a post-fix leak older than a month; a cart still inside the recovery grace (pending, then
recovered or not; one exactly on the grace line); an order status that is not exactly a known one; a zero-value
recovered cart; a fix verified mid-timeline; a cart handed over first with an unknown status and at the next read
as exactly ``abandoned_cart``, unrecovered past the grace (unchecked, then a recurrence: an unknown status is never
judged); one order id from two platforms in one read (two orders: the other platform's unrecovered cart is the
leak). Some stores also hand over a completed order on a second platform with an id the first platform uses.
Consent: revoked or valid for a contact-type fix with no data (a valid RR-S1 consent then reads ``missing_data``;
RR-S2 is never replayed: ``detector_unavailable``). RR-S1 form tests (AEGIS round 3): a fix that holds; the fixed
class back; an EARLIER class on the fixed form, which RR-S1's first-match order lets mask the fixed one (unchecked
``masked_by_earlier_fault`` and ``needs_review``), and the same with the raw observation showing the reply fault
itself (no human reply in a 96 h watch, or a slow first human reply: a recurrence). RR-S5 review reads: an empty read
(no review, or none inside the 730-day window: ``empty_read``), and a burst or slow replies coming back. Round 4
follow-up: RR-S1 tests that go to a person (HTTP 429, notification not found, a short watch, a step missing:
``not_measured``), a reply dated after the run read the data (``evidence_after_run``) and a month whose crawl lacks
the fixed form (``form_missing``); RR-S5 owner replies dated after the scan (``detector_flagged``); and an RR-S4 slice
(Business Profile listings: holds, a fault back, a field the scorer cannot judge: ``not_measured``). About half the
stores' payloads repeat earlier orders. Per timeline: about a third skip one scheduled month, and unfixed businesses
(clean or leaking) give the full scan something to find.

Ground truth: each order and page fault is planted with its fate; the answer row is computed here by bookkeeping over
the planted rows (``_answer``), and ``recurrence_oracle.py`` re-derives it from the rendered data alone with its own
code. Ids are letters only (no digit runs for the fixture number scan) except ``business_id`` and ``client_id``,
which use the pool's generated id shapes.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from . import common
from .common import Stream

POOL_ID = "rr-p4-recurrence"
TIMELINES = 140
S3, AC = "tap-to-call-v1", "abandoned-cart-coverage-v1"
CONTACT = ("RR-S1", "RR-S2")
CONTACT_CLASSES = {"RR-S1": ("form_dead_endpoint", "form_mail_to_spam", "form_slow_reply"),
                   "RR-S2": ("ah_voicemail_full", "ah_no_answer", "ah_slow_callback")}
VIEWPORTS = ("360x800", "390x844", "768x1024")
EXTRA_VP = "412x915"
S3_FAULTS = ("image_only_phone", "popup_covers_call", "tap_target_small", "tel_broken", "tel_missing")
FAMILY = {"image_only_phone": "phone", "tel_missing": "phone", "tel_broken": "phone",
          "popup_covers_call": "popup", "tap_target_small": "target",
          "form_slow_reply": "reply", "form_never_replied": "reply",
          "gbp_missing_field": "field", "gbp_empty_field": "field"}
S1, S4, S5 = "RR-S1", "RR-S4", "RR-S5"
S4_CLASSES = ("gbp_empty_field", "gbp_missing_field", "gbp_wrong_hours", "gbp_wrong_phone")
S4_HOURS = {"mon_fri": ["09:00", "17:00"], "sat": ["10:00", "14:00"], "sun": None}
S4_PHONE = "+12065550127"
S4_PHONE_FORMS = ("+12065550127", "(206) 555-0127", "206-555-0127", "1 206 555 0127")
S1_NEEDS_PERSON = ("np_429", "np_not_found", "np_short_watch", "np_steps")
# RR-S1's classes in its first-match order (form_reply_tester._classify): a form gets only its first problem.
S1_ORDER = ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam", "form_wrong_inbox",
            "form_slow_reply", "form_never_replied")
S1_REPLY = ("form_slow_reply", "form_never_replied")
S1_WATCH = 96 * 3600                 # every planted watch is longer than RR-S1's 72 h "never replied" minimum
S5_KEYS = ("review_burst", "review_slow_reply")
S5_UNMEASURED_EMPTY = ("review_burst", "review_low_reply_rate", "review_slow_reply", "review_star_trend_down")
AC_KEY = "abandoned_cart_coverage"
KNOWN_STATUS = ("abandoned_cart", "completed", "cancelled")
ODD_STATUS = ("Abandoned_Cart", "abandoned-cart", "ABANDONED_CART", "checkout_open")
GRACE = timedelta(hours=24)          # the monitor's RECOVERY_GRACE; planted on both sides of the line
RECURRING = ("theme_update", "app_reinstall", "staff_edit", "refixed", "refix_new", "refix_family", "phone_family",
             "extra_viewport", "ac_app_reinstall", "ac_staff_edit", "s1_back", "s1_masked_raw", "s5_back", "s4_back")
REFIX = ("refix_new", "refix_family")      # the leak is back for one month, then fixed again and re-verified
PHONE = ("image_only_phone", "tel_missing", "tel_broken")
TWIN_PLATFORM = "tiktok_shop"
SCENARIOS = ("holds", "theme_update", "app_reinstall", "staff_edit", "refixed", "refix_new", "refix_family", "flaky_ok",
             "flaky_unrendered", "extra_viewport", "rate_limited", "missing_data", "phone_family", "other_fault",
             "verified_mid",
             "ac_holds", "ac_app_reinstall", "ac_staff_edit", "ac_no_evidence", "ac_stale", "ac_rate_limited",
             "ac_late_sync", "ac_verified_early", "ac_pending", "ac_odd_status", "ac_zero_recovered",
             "ac_verified_mid", "ac_unknown_then_known", "ac_twin_platform", "consent_revoked", "consent_valid",
             "s1_holds", "s1_back", "s1_masked", "s1_masked_raw", "s5_empty_read", "s5_back",
             "s1_needs_person", "s1_late_evidence", "s1_form_missing", "s5_flagged", "s4_holds", "s4_back",
             "s4_unread")
ISO = "%Y-%m-%dT%H:%M:%SZ"
_LETTERS = "abcdefghijklmnopqrstuvwxyz"


def letters_id(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id made of letters only, so the fixture number scan never reads a phone shape in it."""
    digest = hashlib.sha256("|".join([POOL_ID, seed, *map(str, parts)]).encode("utf-8")).digest()
    return prefix + "-" + "".join(_LETTERS[b % 26] for b in digest[:14])


def iso(t: datetime) -> str:
    return t.strftime(ISO)


def add_months(t: datetime, k: int) -> datetime:
    m = t.month - 1 + k
    return t.replace(year=t.year + m // 12, month=m % 12 + 1)


def _within(s: Stream, lo: datetime, hi: datetime) -> datetime:
    """A minute in (lo, hi]."""
    span = int((hi - lo).total_seconds() // 60)
    if span < 1:
        raise AssertionError("empty planting window")       # a generator bug, never data
    return lo + timedelta(minutes=s.between(1, span))


# ------------------------------------------------------------------ RR-S3 pages
class S3Plan:
    """Per slot: faults {class: set(viewports)}, render mode, extra viewport, read error, absent from the data."""

    def __init__(self, n: int):
        self.faults = [dict() for _ in range(n)]
        self.render = ["ok"] * n            # ok | flaky_ok | unrendered
        self.flaky_vp = [None] * n
        self.extra = [None] * n             # None | "rendered" | "unrendered"
        self.error = [None] * n
        self.absent = [False] * n

    def add(self, k: int, cls: str, vps) -> None:
        self.faults[k].setdefault(cls, set()).update(vps)


def _s3_scenario(s: Stream, plan: S3Plan, sc: str, key: str, n: int, onset: int, skip, held) -> None:
    free = [k for k in range(n) if k != skip]
    if sc == "theme_update":
        for k in range(onset, n):
            plan.add(k, key, VIEWPORTS)
    elif sc == "app_reinstall":
        vps = s.shuffled(VIEWPORTS)[: s.between(1, 3)]
        for k in range(onset, n):
            plan.add(k, key, vps)
    elif sc == "staff_edit":
        vp = s.pick(VIEWPORTS)
        for k in range(onset, n):
            plan.add(k, key, [vp])
    elif sc == "refixed":
        vps = s.shuffled(VIEWPORTS)[: s.between(1, 3)]
        for k in range(onset, min(n, onset + 2)):
            plan.add(k, key, vps)
    elif sc == "refix_new":
        plan.add(onset, key, s.shuffled(VIEWPORTS)[: s.between(1, 3)])      # back for one month, then fixed anew
    elif sc == "flaky_ok":
        for k in s.shuffled(free)[: s.between(1, 3)]:
            plan.render[k] = "flaky_ok"
            plan.flaky_vp[k] = s.pick(VIEWPORTS)
        if s.chance(1, 3):                  # the retry shows the fault the failed first attempt could not
            k = next((k for k in range(n) if plan.render[k] == "flaky_ok"), None)
            if k is not None:
                for j in range(k, n):
                    plan.add(j, key, [plan.flaky_vp[k]])
    elif sc == "flaky_unrendered":
        plan.render[s.pick(free)] = "unrendered"
    elif sc == "extra_viewport":
        for k in range(n):
            plan.extra[k] = "rendered" if s.chance(1, 2) else None
        if s.chance(1, 2):                  # the fix's family shows up on the extra viewport only
            cls = "image_only_phone" if FAMILY[key] == "phone" else key
            for k in range(onset, n):
                plan.extra[k] = "rendered"
                plan.add(k, cls, [EXTRA_VP])
        else:                               # the extra viewport fails to render: the detector says needs_review
            for k in s.shuffled(free)[: s.between(1, 2)]:
                plan.extra[k] = "unrendered"
    elif sc == "rate_limited":
        plan.error[s.pick(free)] = "rate_limited" if s.chance(2, 3) else "fetch_failed"
    elif sc == "missing_data":
        plan.absent[s.pick(free)] = True
    elif sc == "phone_family":
        cls = s.pick([c for c in ("image_only_phone", "tel_missing", "tel_broken") if c != key])
        vp = s.pick(VIEWPORTS)
        for k in range(onset, n):
            plan.add(k, cls, [vp])
    elif sc == "other_fault":
        other = s.pick([c for c in S3_FAULTS if FAMILY[c] != FAMILY[key]])
        vps = s.shuffled(VIEWPORTS)[: s.between(1, 2)]
        for k in range(onset, n):
            plan.add(k, other, vps)


def _s3_attempts(s: Stream, plan: S3Plan, k: int) -> list[dict]:
    """Render the planted state into the harness's page model, one dict per render attempt."""
    vps = VIEWPORTS + ((EXTRA_VP,) if plan.extra[k] else ())

    def full():
        out = {}
        for vp in vps:
            if vp == EXTRA_VP and plan.extra[k] == "unrendered":
                out[vp] = None
                continue
            here = {c for c, v in plan.faults[k].items() if vp in v}
            tel = ("missing" if "tel_missing" in here else "malformed" if "tel_broken" in here else "ok")
            if "image_only_phone" in here and s.chance(1, 3):
                tel = s.pick(["ok", "missing"])  # behind an image the tel link is not judged
            px = (23 if s.chance(1, 4) else s.between(8, 22)) if "tap_target_small" in here else \
                (24 if s.chance(1, 4) else s.between(25, 64))
            out[vp] = {"phone_display": "image" if "image_only_phone" in here else "text", "tel_link": tel,
                       "call_button_px": px, "popup_covers_call_button": "popup_covers_call" in here,
                       "sticky_call_bar": s.chance(1, 3)}
        return out

    mode = plan.render[k]
    if mode == "ok":
        return [full()] + ([full()] if s.chance(1, 5) else [])
    if mode == "flaky_ok":
        first = full()
        first[plan.flaky_vp[k]] = None
        return [first, full()]
    # unrendered: every attempt misses a viewport; the misses differ between attempts half the time, so a rule that
    # pieces one page together from two attempts is wrong (each attempt is its own render)
    a, b = full(), full()
    gone = s.pick(VIEWPORTS)
    a[gone] = None
    b[gone if s.chance(1, 2) else s.pick([v for v in VIEWPORTS if v != gone])] = None
    return [a, b]


# ------------------------------------------------------------------ carts
class Store:
    """A store's planted carts per month and every order it has ever handed over (``rows``, current state)."""

    def __init__(self, n: int):
        self.leak = [0] * n
        self.recovered = [1] * n
        self.zero_sub = [False] * n         # an unrecovered cart with no line items: never a finding
        self.zero_rec = [False] * n         # a recovered cart with no line items: never evidence
        self.error = [None] * n
        self.late = [False] * n             # plant a late-synced unrecovered cart at the next read that can hold one
        self.pending = [None] * n           # None | "recovers" | "leaks" | "boundary"
        self.odd = [False] * n
        self.flip = [False] * n             # an unknown status now, exactly abandoned_cart (unrecovered) next read
        self.twin = [False] * n             # one order id on two platforms: recovered here, a leak on the other
        self.twin_noise = False             # completed orders on a second platform reusing this platform's ids
        self.stale = False
        self.early = 0                      # post-fix leaks older than the month before the first run
        self.residue = None
        self.carry = False
        self.rows: dict = {}                # (platform, order id) -> row (planted state as last handed over)
        self.fates: dict = {}               # pending (platform, order id) -> "recovers" | "leaks"
        self.flips: dict = {}               # (platform, order id) handed over with an unknown status, to flip
        self.last_ok = None                 # (index, run_at) of the last successful read
        self.late_due = False
        self.stale_ids: list = []
        self.counter = 0


def _row(s: Stream, seed: str, bid: str, store: Store, placed: datetime, status: str, recovered: bool,
         items: int = 1, platform: str = "shopify", order_id: str | None = None) -> dict:
    store.counter += 1
    n = store.counter
    row = {"order_id": order_id or letters_id("ord", seed, bid, n), "customer_id": letters_id("cus", seed, bid, n),
           "placed_at": iso(placed), "status": status, "source_platform": platform, "recovery_attempted": recovered,
           "line_items": [{"sku": letters_id("sku", seed, bid, n, j),
                           "unit_price_usd": f"{s.between(5, 240)}.{s.between(0, 99):02d}",
                           "quantity": s.between(1, 3)} for j in range(items)]}
    store.rows[_key(row)] = row
    return row


def _key(row: dict) -> tuple:
    return row["source_platform"], row["order_id"]


def _read(s: Stream, seed: str, bid: str, store: Store, k: int, hi: datetime, window0: datetime,
          verified: datetime | None) -> list[dict]:
    """One successful read at run k: new orders for every month since the store's last successful read (so a failed
    or skipped read loses nothing), the pending carts again with their outcome, the stale ones, and, for carrying
    stores, everything handed over before. Returns a snapshot of the rows as handed over now."""
    last_idx, lo = store.last_ok if store.last_ok else (-1, window0)
    leak_hi = hi - GRACE
    # carts go after the fix; a fix verified less than the grace before this read is not due here yet
    after = verified if verified is not None and lo < verified < leak_hi - timedelta(minutes=1) else lo
    new = []
    for m in range(last_idx + 1, k + 1):
        for _ in range(store.leak[m]):
            new.append(_row(s, seed, bid, store, _within(s, after, leak_hi), "abandoned_cart", False))
        for _ in range(store.recovered[m]):
            new.append(_row(s, seed, bid, store, _within(s, after, hi), "abandoned_cart", True))
        for _ in range(s.between(0, 2)):
            new.append(_row(s, seed, bid, store, _within(s, lo, hi), s.pick(("completed", "cancelled")), False))
        if store.zero_sub[m]:
            new.append(_row(s, seed, bid, store, _within(s, after, leak_hi), "abandoned_cart", False, 0))
        if store.zero_rec[m]:
            new.append(_row(s, seed, bid, store, _within(s, after, hi), "abandoned_cart", True, 0))
        if store.odd[m]:
            new.append(_row(s, seed, bid, store, _within(s, after, leak_hi), s.pick(ODD_STATUS), s.chance(1, 2)))
        if store.flip[m] and m == k:                    # unknown now; exactly abandoned_cart at the next read
            row = _row(s, seed, bid, store, _within(s, after, leak_hi), s.pick(ODD_STATUS), False)
            store.flips[_key(row)] = True
            new.append(row)
        if store.twin[m]:                               # one id, two platforms: a recovered cart and a leak
            mine = _row(s, seed, bid, store, _within(s, after, hi), "abandoned_cart", True)
            new += [mine, _row(s, seed, bid, store, _within(s, after, leak_hi), "abandoned_cart", False,
                               platform=TWIN_PLATFORM, order_id=mine["order_id"])]
        if store.twin_noise and s.chance(1, 3):         # a completed order on a second platform reusing an id
            base = next((r for r in new if r["source_platform"] == "shopify"), None)
            if base is not None and (TWIN_PLATFORM, base["order_id"]) not in store.rows:
                new.append(_row(s, seed, bid, store, _within(s, lo, hi), "completed", False, platform=TWIN_PLATFORM,
                                order_id=base["order_id"]))
        store.late_due = store.late_due or store.late[m]
        fate = store.pending[m]
        if fate == "boundary":                          # exactly on the grace line: judged now, a leak
            new.append(_row(s, seed, bid, store, leak_hi, "abandoned_cart", False))
        elif fate is not None and m == k:               # inside the grace: pending, re-judged at the next read
            row = _row(s, seed, bid, store, leak_hi + timedelta(minutes=s.between(1, 1440)), "abandoned_cart", False)
            store.fates[_key(row)] = fate
            new.append(row)
    if store.late_due and store.last_ok is not None and verified is not None and \
            store.last_ok[1] - timedelta(days=2) > verified:
        # placed before the store's last successful read, handed over only now
        new.append(_row(s, seed, bid, store, _within(s, max(verified, store.last_ok[1] - timedelta(days=20)),
                                                     store.last_ok[1] - timedelta(hours=1)), "abandoned_cart", False))
        store.late_due = False
    if store.last_ok is None and verified is not None:
        if store.stale:
            for _ in range(s.between(1, 2)):
                row = _row(s, seed, bid, store, verified - timedelta(days=s.between(2, 20)), "abandoned_cart", False)
                store.stale_ids.append(_key(row))
        for _ in range(store.early):
            new.append(_row(s, seed, bid, store, _within(s, verified, add_months(window0, -1)), "abandoned_cart",
                            False))
    if store.residue == k and verified is not None:
        new.append(_row(s, seed, bid, store, verified - timedelta(minutes=5), "abandoned_cart", False))
    ids = [_key(r) for r in new]
    for oid, fate in list(store.fates.items()):
        if oid not in ids:                              # a cart pending at the last read, now with its outcome
            store.rows[oid]["recovery_attempted"] = fate == "recovers"
            del store.fates[oid]
            ids.append(oid)
    for oid in list(store.flips):
        if oid not in ids:                              # read with an unknown status last time; exact now
            store.rows[oid]["status"] = "abandoned_cart"
            del store.flips[oid]
            ids.append(oid)
    for oid in store.rows:
        if oid not in ids and (store.carry or oid in store.stale_ids):
            ids.append(oid)
    store.last_ok = (k, hi)
    return [dict(store.rows[i], line_items=[dict(li) for li in store.rows[i]["line_items"]]) for i in s.shuffled(ids)]


# ------------------------------------------------------------------ RR-S1 form tests and RR-S5 review reads
def _epoch(t: datetime) -> int:
    return int((t - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds())


def _form_tag(bid: str, form_id: str) -> str:
    """RR-S1's test tag for the first test under the consent (its own published shape, written out here)."""
    return "zbmt-" + hashlib.sha256(f"{bid}|{form_id}|1".encode("ascii")).hexdigest()[:12]


def _form_id(seed: str, bid: str) -> str:
    """A letters-only form id whose test tag holds no run of 7 or more digits (the pool's number scan)."""
    for attempt in range(100):
        fid = letters_id("form", seed, bid, attempt)
        if not any(len(run) >= 7 for run in "".join(c if c.isdigit() else " " for c in _form_tag(bid, fid)).split()):
            return fid
    raise AssertionError("no form id with a clean tag")       # a generator bug, never data


def _s1_payload(s: Stream, bid: str, form_id: str, at: datetime, spec: tuple) -> dict:
    """One form test, planned five days before the read: spec = (planted class or None, raw reply fault shown, extra:
    None, a needs-person kind, "late" (planned an hour before the read) or "missing" (the form is not crawled))."""
    cls, raw, extra = spec
    planned = _epoch(at) - (3600 if extra == "late" else 5 * 86400)
    t0 = planned + 5
    human = lambda secs: {"at": t0 + secs, "channel": s.pick(("email", "sms", "call")), "human": True}  # noqa: E731
    o = {"test_id": _form_tag(bid, form_id), "submitted_at": t0, "steps_completed": 1, "js_error": False,
         "captcha": s.pick(("none", "passed")), "http_status": s.pick((200, 302)), "delivery": "inbox",
         "replies": [human(s.between(60, 4 * 3600))], "watch_ended_at": t0 + S1_WATCH}
    if cls in ("form_js_error", "form_captcha_loop", "form_dead_endpoint"):
        o["replies"] = [human(s.between(60, 3600))] if s.chance(1, 3) else []    # no submission reached anyone
        o["delivery"] = None
        if cls == "form_js_error":
            o.update(js_error=True, http_status=None)
        elif cls == "form_captcha_loop":
            o.update(captcha="loop", http_status=None)
        else:
            o["http_status"] = s.pick((404, 500, 503))
    elif cls in ("form_mail_to_spam", "form_wrong_inbox"):
        o["delivery"] = "spam_folder" if cls == "form_mail_to_spam" else "unmonitored_inbox"
        if raw:
            o["replies"] = [] if s.chance(1, 2) else [human(s.between(4 * 3600 + 1, 30 * 3600))]
    elif cls == "form_slow_reply":
        o["replies"] = [human(s.between(4 * 3600 + 1, 30 * 3600))]
    elif cls == "form_never_replied":
        o["replies"] = []
    steps = 1
    if extra == "late":                 # a human reply two hours after submit: after the read
        o["replies"] = [human(7200)]
    elif extra == "np_429":
        o.update(http_status=429, delivery=None, replies=[])
    elif extra == "np_not_found":
        o.update(delivery="not_found", replies=[human(s.between(60, 3600))])
    elif extra == "np_short_watch":
        o.update(replies=[], watch_ended_at=t0 + s.between(1, 70) * 3600)
    elif extra == "np_steps":
        steps = 2
    if s.chance(1, 4):                  # an auto-reply never counts as a human reply
        o["replies"] = [{"at": t0 + 30, "channel": "email", "human": False}] + o["replies"]
    forms = [] if extra == "missing" else [
        {"form_id": form_id, "page": "/contact", "builder": s.pick(("wix", "squarespace", "custom")), "steps": steps,
         "honeypot_field": False, "fields": ["name", "phone", "email", "message"]}]
    business = {"business_id": bid, "website": {"domain": "acme-fixture.test", "forms": forms},
        "consent": {"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 3,
                    "recorded_at": planned - 3600}, "lead_log": []}
    return {"form_test": {"business": business, "now": planned, "local_time": "10:00", "tests_already_sent": 0,
                          "observations": [] if extra == "missing" else [o]}}


def _s5_payload(s: Stream, seed: str, bid: str, k: int, pattern: str) -> dict:
    """normal | slow | burst | empty. Normal: 6-9 organic reviews 40 days apart, replied within 3 days."""
    def rid(n):
        return common.opaque_id("rev7", seed, POOL_ID, bid, k, n)
    if pattern == "empty":
        return {"reviews": [] if s.chance(1, 2) else
                [{"review_id": rid(n), "days_ago": s.between(731, 2000), "stars": s.between(1, 5),
                  "owner_reply_after_days": None} for n in range(s.between(1, 3))]}
    slow = pattern == "slow"
    out = [{"review_id": rid(n), "days_ago": 3 + 40 * n + s.between(0, 5), "stars": s.between(4, 5),
            "owner_reply_after_days": s.between(10, 20) if slow else s.between(0, 3)} for n in range(s.between(6, 9))]
    if pattern == "flagged":            # replies dated after the scan: their delay exceeds the review's age
        for r in out[: s.between(1, 2)]:
            r["owner_reply_after_days"] = r["days_ago"] + s.between(1, 30)
    if pattern == "burst":
        out += [{"review_id": rid(100 + n), "days_ago": 60 + s.between(0, 2), "stars": 5,
                 "owner_reply_after_days": None} for n in range(s.between(10, 14))]
    return {"reviews": s.shuffled(out)}


def _s4_payload(s: Stream, pattern: str) -> dict:
    """A Business-Profile-like listing and the owner's record. pattern: ok | missing | empty_description |
    empty_photos | wrong_phone |
    wrong_hours | unread_services | unread_name | phone_none | hours_none."""
    listing = {"name": "Acme Plumbing (Fixture)", "primary_category": "Plumber", "phone": s.pick(S4_PHONE_FORMS),
               "website": "https://acme-fixture.test/",
               "hours": {d: (list(v) if v else None) for d, v in S4_HOURS.items()},
               "address": "1 Fixture Way", "service_area_only": False, "photos_count": s.between(1, 40),
               "booking_link": "https://acme-fixture.test/book", "description": "A fixture listing.",
               "attributes": ["online_appointments"], "services": ["repair"], "seasonal_hours": s.chance(1, 5)}
    if pattern == "missing":
        listing["description"] = None
    elif pattern == "empty_description":
        listing["description"] = ""
    elif pattern == "empty_photos":
        listing["photos_count"] = 0
    elif pattern == "wrong_phone":
        listing["phone"] = "+12065550199"
    elif pattern == "wrong_hours":
        listing["hours"]["mon_fri"] = ["08:00", "17:00"]
    elif pattern == "unread_services":
        del listing["services"]
    elif pattern == "unread_name":
        listing["name"] = " " * s.between(1, 3)
    elif pattern == "phone_none":
        listing["phone"] = None
    elif pattern == "hours_none":
        listing["hours"] = None
    return {"profile": {"listing": listing, "client_record": {"main_phone": S4_PHONE, "hours": S4_HOURS}}}


def _s4_read(pattern: str):
    """(class -> evidence fields, the families left unmeasured) for a planted listing."""
    found = {"ok": {}, "missing": {"gbp_missing_field": ["description"]},
             "empty_description": {"gbp_empty_field": ["description"]},
             "empty_photos": {"gbp_empty_field": ["photos_count"]},
             "wrong_phone": {"gbp_wrong_phone": ["phone"]},
             "wrong_hours": {"gbp_wrong_hours": ["hours"]}, "unread_services": {}, "unread_name": {},
             "phone_none": {"gbp_missing_field": ["phone"]}, "hours_none": {"gbp_missing_field": ["hours"]}}
    unmeasured = {"unread_services": {"field"}, "unread_name": {"field"}, "phone_none": {"gbp_wrong_phone"},
                  "hours_none": {"gbp_wrong_hours"}}
    return found.get(pattern, {}), unmeasured.get(pattern, set())


# ------------------------------------------------------------------ one timeline
def _pick_free(s: Stream, n: int, skip, lo: int = 0, hi: int | None = None, need_next: bool = False) -> int:
    hi = n - 1 if hi is None else hi
    opts = [k for k in range(lo, hi + 1) if k != skip and (not need_next or (k + 1 < n and k + 1 != skip))]
    return s.pick(opts)


def _timeline(seed: str, i: int, deck: list[str]):
    s = Stream(f"{POOL_ID}|{seed}|timeline|{i}")
    n = s.between(6, 9)
    first = datetime(2026, s.between(1, 3), s.between(1, 28), s.between(0, 20), s.pick([0, 15, 30]), tzinfo=timezone.utc)
    slots = [add_months(first, k) for k in range(n)]
    as_of = slots[-1] + timedelta(days=s.between(1, 25))
    window0 = add_months(first, -1)
    skip = (s.between(1, n - 2) if s.chance(5, 6) else n - 1) if s.chance(1, 3) else None
    run_at = [None if k == skip else slots[k] + timedelta(minutes=0 if s.chance(1, 4) else s.between(1, 360))
              for k in range(n)]
    client = common.opaque_id("client", seed, POOL_ID, i)

    fixes, consents, labels = [], [], {}
    s3_plans, stores, s1_plans, s5_plans, s4_plans = {}, {}, {}, {}, {}
    for j, sc in enumerate(deck):
        fs = s.child(f"fix{j}")
        bid = common.opaque_id("svc", seed, POOL_ID, i, j)
        fid = letters_id("fix", seed, i, j)
        onset = (skip if skip is not None and sc in RECURRING and sc not in REFIX and fs.chance(1, 2)
                 else fs.between(1, n - 1))
        verified = window0 + timedelta(days=fs.between(1, 25), minutes=fs.between(0, 1439))
        labels[fid] = {"scenario": sc}
        if sc in ("verified_mid", "ac_verified_mid"):
            mid = fs.pick([m for m in range(1, n) if skip not in (m, m - 1)])
            # verified after run mid-1 and before slot mid (or exactly at slot mid: not yet due there)
            verified = (slots[mid] if fs.chance(1, 4) else
                        run_at[mid - 1] + timedelta(minutes=fs.between(60, 60 * 24 * 20)))
            labels[fid]["verified_slot"] = mid
        if sc == "ac_verified_early":
            verified = add_months(first, -fs.between(3, 6)) + timedelta(minutes=fs.between(0, 9000))
        if sc in REFIX:
            onset = _pick_free(fs, n, skip, 0, n - 2, need_next=True)
        if sc.startswith("consent"):
            det = CONTACT[fs.below(2)]
            key = fs.pick(CONTACT_CLASSES[det])
            granted = verified - timedelta(days=fs.between(1, 30))
            revoked = None
            if sc == "consent_revoked":
                m = _pick_free(fs, n, skip, 1)
                revoked = run_at[m] if fs.chance(1, 3) else run_at[m] - timedelta(hours=fs.between(1, 400))
                revoked = max(revoked, verified + timedelta(minutes=1))
            consents.append({"business_id": bid, "detector": det, "granted_at": iso(granted),
                             "revoked_at": None if revoked is None else iso(revoked)})
        elif sc.startswith("s1_"):
            det = S1
            key = fs.pick(S1_ORDER if sc in ("s1_holds", "s1_back") else S1_REPLY if sc == "s1_masked_raw"
                          else S1_ORDER[3:])
            consents.append({"business_id": bid, "detector": S1, "granted_at": iso(verified - timedelta(days=2)),
                             "revoked_at": None})
            spec = [(None, False, None)] * n
            if sc == "s1_back":
                for k in range(onset, n):
                    spec[k] = (key, False, None)
            elif sc == "s1_masked":
                m = _pick_free(fs, n, skip)
                earliest = min(S1_ORDER.index(c) for c in (S1_REPLY if key in S1_REPLY else (key,)))
                spec[m] = (fs.pick(S1_ORDER[:earliest]), False, None)
                labels[fid]["masked_slot"] = m
            elif sc == "s1_masked_raw":
                for k in range(onset, n):
                    spec[k] = (fs.pick(("form_mail_to_spam", "form_wrong_inbox")), True, None)
            elif sc in ("s1_needs_person", "s1_late_evidence", "s1_form_missing"):
                m = _pick_free(fs, n, skip)
                spec[m] = (None, False, fs.pick(S1_NEEDS_PERSON) if sc == "s1_needs_person" else
                           "late" if sc == "s1_late_evidence" else "missing")
                labels[fid]["edge_slot"] = m
            s1_plans[bid] = (_form_id(seed, bid), spec)
            fix_forms = [s1_plans[bid][0]]
        elif sc.startswith("s5_"):
            det, key = S5, fs.pick(S5_KEYS)
            pattern = ["normal"] * n
            if sc == "s5_flagged":
                key = fs.pick(("review_low_reply_rate", "review_slow_reply"))
                m = _pick_free(fs, n, skip)
                pattern[m] = "flagged"
                labels[fid]["edge_slot"] = m
            elif sc == "s5_empty_read":
                m = _pick_free(fs, n, skip)
                pattern[m] = "empty"
                labels[fid]["empty_slot"] = m
            else:
                for k in range(onset, n):
                    pattern[k] = "burst" if key == "review_burst" else "slow"
            s5_plans[bid] = pattern
        elif sc.startswith("s4_"):
            det, key = S4, fs.pick(S4_CLASSES)
            pattern = ["ok"] * n
            if sc == "s4_back":
                fault = (fs.pick(("missing", "empty_description", "empty_photos")) if FAMILY.get(key) == "field"
                         else key[len("gbp_"):])
                for k in range(onset, n):
                    pattern[k] = fault
            elif sc == "s4_unread":
                m = _pick_free(fs, n, skip)
                pattern[m] = {"gbp_wrong_phone": "phone_none", "gbp_wrong_hours": "hours_none"}.get(
                    key, fs.pick(("unread_services", "unread_name")))
                labels[fid]["edge_slot"] = m
            s4_plans[bid] = pattern
        elif sc.startswith("ac_"):
            det, key = AC, AC_KEY
            st = Store(n)
            st.carry = fs.chance(1, 2)
            st.twin_noise = fs.chance(1, 4)
            for k in range(n):
                st.recovered[k] = fs.between(1, 3)
                st.zero_sub[k] = fs.chance(1, 6)
            if sc == "ac_app_reinstall":
                for k in range(onset, n):
                    st.leak[k] = fs.between(1, 3)
            elif sc == "ac_staff_edit":
                for k in range(onset, min(n, onset + fs.between(1, 2))):
                    st.leak[k] = fs.between(1, 2)
            elif sc == "ac_no_evidence":
                k = _pick_free(fs, n, skip)
                st.recovered[k] = 0
                if k > 0:
                    st.recovered[k - 1] = 0 if k - 1 == skip else st.recovered[k - 1]
            elif sc == "ac_zero_recovered":
                k = _pick_free(fs, n, skip)
                st.recovered[k] = 0
                if k - 1 == skip:
                    st.recovered[k - 1] = 0
                st.zero_rec[k] = True
                labels[fid]["zero_slot"] = k
            elif sc == "ac_stale":
                st.stale = True
            elif sc == "ac_rate_limited":
                m = _pick_free(fs, n, skip, 0, n - 2, need_next=True)
                st.error[m] = "rate_limited"
                if fs.chance(2, 3):                     # the leak placed while the read failed, read next month
                    st.leak[m] = fs.between(1, 2)
                    labels[fid]["onset_slot"] = m + 1      # readable from the next read (m is unchecked)
            elif sc == "ac_late_sync":
                m = _pick_free(fs, n, skip, 1)
                st.late[m] = True
                labels[fid]["onset_slot"] = m
            elif sc == "ac_verified_early":
                st.early = fs.between(1, 2)
                labels[fid]["onset_slot"] = 0
            elif sc == "ac_pending":
                m = _pick_free(fs, n, skip, 0, n - 2, need_next=True)
                fate = fs.pick(("recovers", "leaks", "boundary"))
                st.pending[m] = fate
                labels[fid].update(pending_slot=m, fate=fate)
                if fate != "recovers":
                    labels[fid]["onset_slot"] = m if fate == "boundary" else m + 1
            elif sc == "ac_odd_status":
                k = _pick_free(fs, n, skip)
                st.odd[k] = True
                labels[fid]["odd_slot"] = k
            elif sc == "ac_unknown_then_known":
                m = _pick_free(fs, n, skip, 0, n - 2, need_next=True)
                st.flip[m] = True
                labels[fid].update(unknown_slot=m, onset_slot=m + 1)
            elif sc == "ac_twin_platform":
                m = _pick_free(fs, n, skip)
                st.twin[m] = True
                labels[fid]["onset_slot"] = m
            elif sc == "ac_verified_mid":
                mid = labels[fid]["verified_slot"]
                for k in range(mid):
                    st.leak[k] = fs.between(1, 2)          # the open leak before the fix
                if run_at[mid - 1] < verified < slots[mid]:
                    st.residue = mid                       # pre-fix orders inside the first due window
            if sc in ("ac_app_reinstall", "ac_staff_edit"):
                labels[fid]["onset_slot"] = onset
            stores[bid] = (st, verified)
        else:
            det, key = S3, fs.pick(S3_FAULTS)
            if sc == "theme_update":
                key = fs.pick(("tel_missing", "tel_broken", "tap_target_small"))
            elif sc == "app_reinstall":
                key = "popup_covers_call"
            elif sc == "staff_edit":
                key = fs.pick(("image_only_phone", "tel_broken"))
            elif sc == "phone_family":
                key = fs.pick(("tel_missing", "tel_broken", "image_only_phone"))
            elif sc == "refix_family":
                key = fs.pick(PHONE)
            plan = S3Plan(n)
            _s3_scenario(fs, plan, sc, key, n, onset, skip, run_at)
            if sc == "refix_family":                     # back as another class of the family for one month
                refix_key = fs.pick([c for c in PHONE if c != key])
                plan.add(onset, refix_key, [fs.pick(VIEWPORTS)])
            if sc == "verified_mid":
                for k in range(labels[fid]["verified_slot"]):
                    plan.add(k, key, VIEWPORTS)              # the open leak before the fix
            if sc == "holds" and fs.chance(1, 4):            # a revoked contact consent does not touch RR-S3
                consents.append({"business_id": bid, "detector": "RR-S1", "granted_at": iso(verified),
                                 "revoked_at": iso(slots[0])})
            s3_plans[bid] = plan
            if sc in RECURRING and not (sc == "extra_viewport" and not any(
                    EXTRA_VP in v for v in plan.faults[onset].values())):
                labels[fid]["onset_slot"] = onset
        if sc in ("s1_back", "s1_masked_raw", "s5_back", "s4_back"):
            labels[fid]["onset_slot"] = onset
        fixes.append({"fix_id": fid, "business_id": bid, "detector": det, "key": key, "verified_at": iso(verified)})
        if sc.startswith("s1_"):
            fixes[-1]["forms"] = fix_forms
        if sc in REFIX:                                  # the leak came back, was fixed again and re-verified
            fid2 = letters_id("fix", seed, i, j, "refix")
            v2 = run_at[onset] + timedelta(minutes=fs.between(60, 60 * 24 * 10))
            fixes.append({"fix_id": fid2, "business_id": bid, "detector": det,
                          "key": refix_key if sc == "refix_family" else key, "verified_at": iso(v2)})
            labels[fid2] = {"scenario": sc, "supersedes": fid}

    for u in range(s.between(0, 2)):
        us = s.child(f"unfixed{u}")
        bid = common.opaque_id("svc", seed, POOL_ID, i, "u", u)
        start = us.between(0, n - 1) if us.chance(2, 3) else None
        if us.chance(1, 2):
            plan = S3Plan(n)
            if start is not None:
                cls, vps = us.pick(S3_FAULTS), us.shuffled(VIEWPORTS)[: us.between(1, 3)]
                for k in range(start, n):
                    plan.add(k, cls, vps)
            if us.chance(1, 6):
                plan.error[_pick_free(us, n, skip)] = "rate_limited"
            s3_plans[bid] = plan
        else:
            st = Store(n)
            st.carry = us.chance(1, 2)
            for k in range(n):
                st.recovered[k] = us.between(0, 2)
                st.leak[k] = us.between(1, 2) if start is not None and k >= start else 0
            if us.chance(1, 6):
                st.error[_pick_free(us, n, skip)] = "rate_limited"
            stores[bid] = (st, None)

    # ------------------------------------------------------------ the data each held run read
    runs, payloads = [], {}
    for k in range(n):
        if run_at[k] is None:
            continue
        ds = s.child(f"run{k}")
        entries = {}
        for bid, plan in s3_plans.items():
            if plan.absent[k]:
                continue
            entries[(bid, S3)] = ({"error": plan.error[k]} if plan.error[k] else
                                  {"attempts": _s3_attempts(ds, plan, k)})
        for bid, (form_id, spec) in s1_plans.items():
            entries[(bid, S1)] = _s1_payload(ds, bid, form_id, run_at[k], spec[k])
        for bid, pattern in s5_plans.items():
            entries[(bid, S5)] = _s5_payload(ds, seed, bid, k, pattern[k])
        for bid, pattern in s4_plans.items():
            entries[(bid, S4)] = _s4_payload(ds, pattern[k])
        for bid, (st, verified) in stores.items():
            entries[(bid, AC)] = ({"error": st.error[k]} if st.error[k] else
                                  {"orders": _read(ds, seed, bid, st, k, run_at[k], window0, verified)})
        payloads[k] = entries
        data = [{"business_id": b, "detector": d, "payload": p} for (b, d), p in s.shuffled(sorted(entries.items()))]
        runs.append({"slot": iso(slots[k]), "run_at": iso(run_at[k]), "data": data})
    runs = s.shuffled(runs)                     # the monitor orders runs by slot itself

    subject = {"fixture": common.FIXTURE_LABEL, "timeline_id": letters_id("tl", seed, i), "client_id": client,
               "schedule": {"first_run": iso(first), "as_of": iso(as_of)},
               "fixes": s.shuffled(fixes), "consents": s.shuffled(consents), "runs": runs}
    answer = {"timeline_id": subject["timeline_id"],
              "runs": _answer(fixes, consents, slots, run_at, as_of, window0, s3_plans, payloads, s1_plans,
                              s5_plans, s4_plans),
              "planted": {fid: labels[fid] for fid in sorted(labels)}}
    return subject, answer


def _t(text: str) -> datetime:
    return datetime.strptime(text, ISO).replace(tzinfo=timezone.utc)


def _ref(row: dict) -> str:
    return f"{row['source_platform']}:{row['order_id']}"


def _s1_answer(key: str, spec: tuple):
    """The verdict for a fix of class ``key`` given the planted (class, raw, extra) of its form test."""
    cls, raw, extra = spec
    fam = S1_REPLY if key in S1_REPLY else (key,)
    if cls in fam or (fam == S1_REPLY and (raw or cls in S1_REPLY)):
        return "recurred"
    if extra == "late":
        return "evidence_after_run"
    if extra == "missing":
        return "form_missing"
    if extra in S1_NEEDS_PERSON:
        return "not_measured"
    if cls is not None and any(S1_ORDER.index(c) > S1_ORDER.index(cls) for c in fam):
        return "masked"
    return "still_fixed"


S5_FOUND = {"normal": (), "slow": ("review_slow_reply",), "burst": ("review_burst",), "empty": ("review_recency_gap",),
            "flagged": ()}
S5_FLAGGED = {"flagged": ("review_low_reply_rate", "review_slow_reply"),
              "burst": ("review_low_reply_rate", "review_recency_gap", "review_slow_reply", "review_star_trend_down")}


def _answer(fixes, consents, slots, run_at, as_of, window0, s3_plans, payloads, s1_plans, s5_plans,
            s4_plans) -> list[dict]:
    """The key, by bookkeeping over the planted state: RR-S3 from the planted faults and render modes, carts from the
    planted rows each read handed over."""
    n = len(slots)
    fix_judged = {f["fix_id"]: set() for f in fixes}
    scan_judged: dict = {}
    first_back: dict = {}                       # fix id -> run_at of its first recurrence
    reports = []
    for k in range(n):
        held = run_at[k] is not None
        detected = run_at[k] if held else next((run_at[j] for j in range(k + 1, n) if run_at[j] is not None), as_of)
        rep = {"slot": iso(slots[k]), "ran": held, "detected_at": iso(detected),
               "alert_deadline": iso(detected + timedelta(hours=24)), "still_fixed": [], "recurred": [],
               "pending": [], "unchecked": [], "not_yet_due": [], "superseded": [], "newly_found": [],
               "unscanned": [], "needs_review": []}
        due = [f for f in fixes if _t(f["verified_at"]) < slots[k]]
        rep["not_yet_due"] = sorted(f["fix_id"] for f in fixes if f not in due)
        newest: dict = {}
        for f in sorted(due, key=lambda f: (f["verified_at"], f["fix_id"])):
            leak = (f["business_id"], f["detector"], FAMILY.get(f["key"], f["key"]))     # one leak per family
            if leak in newest:
                old = newest[leak]
                assert old["fix_id"] in first_back and first_back[old["fix_id"]] <= _t(f["verified_at"])
                rep["superseded"].append(old["fix_id"])
            newest[leak] = f
        active = list(newest.values())
        entries = payloads.get(k, {})
        hi = run_at[k]
        for f in active:
            fid, bid, det, key = f["fix_id"], f["business_id"], f["detector"], f["key"]
            if not held:
                rep["unchecked"].append({"fix_id": fid, "reason": "run_skipped"})
                continue
            if det in CONTACT:
                c = next(c for c in consents if c["business_id"] == bid and c["detector"] == det)
                ok = _t(c["granted_at"]) <= hi and (c["revoked_at"] is None or hi < _t(c["revoked_at"]))
                if not ok or det != "RR-S1":
                    rep["unchecked"].append({"fix_id": fid,
                                             "reason": "no_consent" if not ok else "detector_unavailable"})
                    continue
            payload = entries.get((bid, det))       # the pool plants no RR-S1 data: an RR-S1 check is missing_data
            if payload is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "missing_data"})
                continue
            if "error" in payload:
                rep["unchecked"].append({"fix_id": fid, "reason": payload["error"]})
                continue
            if det == S1:
                form_id, spec = s1_plans[bid]
                verdict = _s1_answer(key, spec[k])
                if verdict == "recurred":
                    rep["recurred"].append({"fix_id": fid, "evidence": [form_id]})
                    first_back.setdefault(fid, hi)
                elif verdict in ("evidence_after_run", "form_missing", "not_measured"):
                    rep["unchecked"].append({"fix_id": fid, "reason": verdict})
                elif verdict == "masked":
                    rep["unchecked"].append({"fix_id": fid, "reason": "masked_by_earlier_fault"})
                    rep["needs_review"].append({"fix_id": fid, "reason": "masked_by_earlier_fault",
                                                "evidence": [form_id]})
                else:
                    rep["still_fixed"].append(fid)
                continue
            if det == S5:
                pattern = s5_plans[bid][k]
                if key in S5_FOUND[pattern]:
                    rep["recurred"].append({"fix_id": fid, "evidence": [key]})
                    first_back.setdefault(fid, hi)
                elif pattern == "empty" and key in S5_UNMEASURED_EMPTY:
                    rep["unchecked"].append({"fix_id": fid, "reason": "empty_read"})
                elif key in S5_FLAGGED.get(pattern, ()):
                    rep["unchecked"].append({"fix_id": fid, "reason": "detector_flagged"})
                else:
                    rep["still_fixed"].append(fid)
                continue
            if det == S4:
                found, unmeasured = _s4_read(s4_plans[bid][k])
                fam = FAMILY.get(key, key)
                ev = sorted({e for c, v in found.items() if FAMILY.get(c, c) == fam for e in v})
                if ev:
                    rep["recurred"].append({"fix_id": fid, "evidence": ev})
                    first_back.setdefault(fid, hi)
                elif fam in unmeasured:
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_measured"})
                else:
                    rep["still_fixed"].append(fid)
                continue
            if det == S3:
                plan = s3_plans[bid]
                fam = {vp for c, vps in plan.faults[k].items() if FAMILY[c] == FAMILY[key] for vp in vps}
                if fam:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(fam)})
                    first_back.setdefault(fid, hi)
                elif plan.render[k] == "unrendered" or plan.extra[k] == "unrendered":
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_fully_rendered"})
                else:
                    rep["still_fixed"].append(fid)
                continue
            v = _t(f["verified_at"])
            cand = [r for r in payload["orders"] if _key(r) not in fix_judged[fid] and _t(r["placed_at"]) > v]
            pend = [r for r in cand if r["status"] == "abandoned_cart" and r["recovery_attempted"] is False
                    and _t(r["placed_at"]) > hi - GRACE]
            now = [r for r in cand if r not in pend]
            fix_judged[fid] |= {_key(r) for r in now if r["status"] in KNOWN_STATUS}     # unknown: judged again
            leaks = sorted(_ref(r) for r in now if r["status"] == "abandoned_cart"
                           and r["recovery_attempted"] is False and r["line_items"])
            if leaks:
                rep["recurred"].append({"fix_id": fid, "evidence": leaks})
                first_back.setdefault(fid, hi)
            elif any(r["status"] not in KNOWN_STATUS for r in now):
                rep["unchecked"].append({"fix_id": fid, "reason": "unknown_order_status"})
            elif pend:
                rep["pending"].append({"fix_id": fid, "evidence": sorted(_ref(r) for r in pend)})
            elif any(r["status"] == "abandoned_cart" and r["recovery_attempted"] and r["line_items"] for r in now):
                rep["still_fixed"].append(fid)
            else:
                rep["unchecked"].append({"fix_id": fid, "reason": "no_evidence"})
        covered = {(f["business_id"], f["detector"]) : set() for f in active}
        for f in active:
            covered[(f["business_id"], f["detector"])].add(FAMILY.get(f["key"], f["key"]))
        for (bid, det), payload in sorted(entries.items()):
            if "error" in payload:
                rep["unscanned"].append({"business_id": bid, "detector": det, "reason": payload["error"]})
                continue
            fams = covered.get((bid, det), set())
            if det == S3:
                found = {c: sorted(v) for c, v in s3_plans[bid].faults[k].items() if FAMILY[c] not in fams}
            elif det == S1:
                form_id, spec = s1_plans[bid]
                cls = spec[k][0]
                found = {cls: [form_id]} if cls is not None and FAMILY.get(cls, cls) not in fams else {}
            elif det == S4:
                found = {c: v for c, v in _s4_read(s4_plans[bid][k])[0].items() if FAMILY.get(c, c) not in fams}
            elif det == S5:
                found = {c: [c] for c in S5_FOUND[s5_plans[bid][k]] if c not in fams}
            else:
                seen = scan_judged.setdefault(bid, set())
                new = [r for r in payload["orders"] if _key(r) not in seen and _t(r["placed_at"]) > window0
                       and not (r["status"] == "abandoned_cart" and r["recovery_attempted"] is False
                                and _t(r["placed_at"]) > hi - GRACE)]
                seen |= {_key(r) for r in new if r["status"] in KNOWN_STATUS}
                if any(r["status"] not in KNOWN_STATUS for r in new):
                    rep["unscanned"].append({"business_id": bid, "detector": det, "reason": "unknown_order_status"})
                leaks = sorted(_ref(r) for r in new if r["status"] == "abandoned_cart"
                               and r["recovery_attempted"] is False and r["line_items"])
                found = {AC_KEY: leaks} if leaks and AC_KEY not in fams else {}
            for cls, ev in found.items():
                known = next((f["fix_id"] for f in fixes if (f["business_id"], f["detector"], f["key"]) ==
                              (bid, det, cls) and f["fix_id"] in rep["not_yet_due"]), None)
                rep["newly_found"].append({"business_id": bid, "detector": det, "key": cls, "evidence": ev,
                                           "known_fix_id": known})
        for name in ("still_fixed", "not_yet_due", "superseded"):
            rep[name].sort()
        for name in ("recurred", "pending", "unchecked", "needs_review"):
            rep[name].sort(key=lambda r: r["fix_id"])
        rep["newly_found"].sort(key=lambda r: (r["business_id"], r["detector"], r["key"]))
        rep["unscanned"].sort(key=lambda r: (r["business_id"], r["detector"], r["reason"]))
        reports.append(rep)
    return reports


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    """(timelines, answer key). Every scenario is dealt from shuffled decks, so each appears about evenly."""
    s = Stream(f"{POOL_ID}|{seed}|deck")
    sizes = [s.between(2, 5) for _ in range(TIMELINES)]
    deck: list[str] = []
    while len(deck) < sum(sizes):
        deck += s.shuffled(SCENARIOS)
    subjects, key, at = [], [], 0
    for i, size in enumerate(sizes):
        sub, ans = _timeline(seed, i, deck[at: at + size])
        at += size
        subjects.append(sub)
        key.append(ans)
    order = s.shuffled(range(TIMELINES))
    return [subjects[j] for j in order], [key[j] for j in order]
