"""RR-P4 recurrence-monitor timelines: verified fixes watched month by month (test-set spec v0 for RR-P4).

Each timeline is one client: the fixes RR-P1 verified (which detector, which business, which leak class, when),
the consent records on file, a monthly schedule (first run and "now"), and the data each monthly run read (one entry
per business and detector). A run that was skipped has no record at all. The monitor must say, per scheduled run and
per fix, whether the fix still holds, whether the leak came back, or that it could not tell (and alert); and it must
list the leaks the run's full scan found that no verified fix covers.

Detectors in the data are the two that are on main in detection-py and fit a monthly re-check:
- ``tap-to-call-v1`` (RR-S3): the harness's mobile page model per viewport, one or more render attempts per run;
- ``abandoned-cart-coverage-v1``: the store's orders as the connector reads them.
Fixes for the contact-type detectors RR-S1 (form test) and RR-S2 (after-hours call test) also appear: neither is on
main, and each needs a valid consent record at re-check time.

Planted, per fix (``SCENARIOS``): a fix that holds; a recurrence after a theme update, an app reinstall or a staff
edit; a recurrence that is fixed again; a flaky page that is NOT a recurrence (a render that failed on the first
attempt and succeeded on the retry); a page that never fully rendered; a rate-limited read; a business missing from
the run's data; a tel fix masked by a phone shown as an image; a different fault on a fixed page (newly found, not a
recurrence); a fix verified mid-timeline; abandoned-cart months with no evidence either way; stale pre-fix orders;
consent revoked for a contact-type fix; about half the stores' payloads repeat the previous run's orders (outside the
window). Per timeline: about a third skip one scheduled month, and unfixed businesses (clean or leaking) give the full
scan something to find.

Ground truth is planted: the answer row is computed here from the planted state, not by judging the data;
``recurrence_oracle.py`` re-derives it from the data alone. Ids are letters only (no digit runs for the fixture
number scan) except ``business_id`` and ``client_id``, which use the pool's generated id shapes.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from . import common
from .common import Stream

POOL_ID = "rr-p4-recurrence"
TIMELINES = 120
S3, AC = "tap-to-call-v1", "abandoned-cart-coverage-v1"
CONTACT = ("RR-S1", "RR-S2")
CONTACT_CLASSES = {"RR-S1": ("form_dead_endpoint", "form_mail_to_spam", "form_slow_reply"),
                   "RR-S2": ("ah_voicemail_full", "ah_no_answer", "ah_slow_callback")}
VIEWPORTS = ("360x800", "390x844", "768x1024")
S3_FAULTS = ("image_only_phone", "popup_covers_call", "tap_target_small", "tel_broken", "tel_missing")
AC_KEY = "abandoned_cart_coverage"
RECURRING = ("theme_update", "app_reinstall", "staff_edit", "refixed", "ac_app_reinstall", "ac_staff_edit")
SCENARIOS = ("holds", "theme_update", "app_reinstall", "staff_edit", "refixed", "flaky_ok", "flaky_unrendered",
             "rate_limited", "missing_data", "masked", "other_fault", "verified_mid",
             "ac_holds", "ac_app_reinstall", "ac_staff_edit", "ac_no_evidence", "ac_stale", "ac_rate_limited",
             "ac_verified_mid", "consent_revoked", "consent_valid")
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


# ------------------------------------------------------------------ planted state per business
class S3Plan:
    """Per slot: faults {class: set(viewports)}, render mode, read error, absent from the data."""

    def __init__(self, n: int):
        self.faults = [dict() for _ in range(n)]
        self.render = ["ok"] * n            # ok | flaky_ok | unrendered
        self.flaky_vp = [None] * n          # the viewport the first attempt failed to render (flaky_ok)
        self.error = [None] * n
        self.absent = [False] * n

    def add(self, k: int, cls: str, vps) -> None:
        self.faults[k].setdefault(cls, set()).update(vps)


class ACPlan:
    """Per slot: how many unrecovered (leaking) and recovered abandoned carts, plus traps."""

    def __init__(self, n: int):
        self.leak = [0] * n
        self.recovered = [1] * n
        self.zero_subtotal = [False] * n
        self.error = [None] * n
        self.stale = False                  # pre-fix unrecovered orders carried in every payload
        self.residue = None                 # slot whose window holds pre-fix orders (verified mid-window)

    def counts(self, cover: list[int]) -> tuple[int, int]:
        """Carts are orders: a run after a skipped month reads the skipped month's carts too."""
        return sum(self.leak[m] for m in cover), sum(self.recovered[m] for m in cover)


def _s3_scenario(s: Stream, plan: S3Plan, sc: str, key: str, n: int, onset: int, skip) -> None:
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
    elif sc == "flaky_ok":
        months = [k for k in range(n) if k != skip]
        for k in s.shuffled(months)[: s.between(1, 3)]:
            plan.render[k] = "flaky_ok"
            plan.flaky_vp[k] = s.pick(VIEWPORTS)
        if s.chance(1, 3):                  # the retry shows the fault the failed first attempt could not
            k = next((k for k in range(n) if plan.render[k] == "flaky_ok"), None)
            if k is not None:
                for j in range(k, n):
                    plan.add(j, key, [plan.flaky_vp[k]])
    elif sc == "flaky_unrendered":
        k = s.pick([k for k in range(n) if k != skip])
        plan.render[k] = "unrendered"
    elif sc == "rate_limited":
        k = s.pick([k for k in range(n) if k != skip])
        plan.error[k] = "rate_limited" if s.chance(2, 3) else "fetch_failed"
    elif sc == "missing_data":
        plan.absent[s.pick([k for k in range(n) if k != skip])] = True
    elif sc == "masked":
        vp = s.pick(VIEWPORTS)
        for k in range(onset, n):
            plan.add(k, "image_only_phone", [vp])
    elif sc == "other_fault":
        other = s.pick([c for c in S3_FAULTS if c != key and not (key.startswith("tel_") and c == "image_only_phone")
                        and not (key.startswith("tel_") and c.startswith("tel_"))])
        vps = s.shuffled(VIEWPORTS)[: s.between(1, 2)]
        for k in range(onset, n):
            plan.add(k, other, vps)


def _s3_attempts(s: Stream, plan: S3Plan, k: int) -> list[dict]:
    """Render the planted state into the harness's page model, one dict per render attempt."""
    def full():
        out = {}
        for vp in VIEWPORTS:
            here = {c for c, vps in plan.faults[k].items() if vp in vps}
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


def _orders(s: Stream, seed: str, bid: str, k: int, lo: datetime, hi: datetime, plan: ACPlan,
            verified_at: datetime | None, cover: list[int]) -> list[dict]:
    """Orders placed in the window (lo, hi]; leak-relevant ones after verified_at unless planted as residue."""
    after = verified_at if verified_at is not None and lo < verified_at < hi else lo
    span = int((hi - after).total_seconds() // 60)

    def when(start: datetime, minutes: int) -> datetime:
        return start + timedelta(minutes=s.between(1, max(1, minutes)))

    rows, n = [], 0

    def order(status: str, recovered: bool, placed: datetime, items: int = 1) -> None:
        nonlocal n
        n += 1
        rows.append({"order_id": letters_id("ord", seed, bid, k, n), "customer_id": letters_id("cus", seed, bid, k, n),
                     "placed_at": iso(placed), "status": status, "source_platform": "shopify",
                     "recovery_attempted": recovered,
                     "line_items": [{"sku": letters_id("sku", seed, bid, k, n, j),
                                     "unit_price_usd": f"{s.between(5, 240)}.{s.between(0, 99):02d}",
                                     "quantity": s.between(1, 3)} for j in range(items)]})

    leak, recovered = plan.counts(cover)
    for _ in range(leak):
        order("abandoned_cart", False, when(after, span))
    for _ in range(recovered):
        order("abandoned_cart", True, when(after, span))
    for _ in range(s.between(0, 3)):
        order("completed", False, when(lo, int((hi - lo).total_seconds() // 60)), s.between(1, 2))
    if plan.zero_subtotal[k]:
        order("abandoned_cart", False, when(after, span), 0)       # nothing to recover: not a finding
    if plan.stale and verified_at is not None:
        order("abandoned_cart", False, verified_at - timedelta(days=s.between(2, 20)))   # before the window
    if plan.residue == k and verified_at is not None:
        order("abandoned_cart", False, lo + timedelta(minutes=max(1, int((verified_at - lo).total_seconds() // 60) - 5)))
    return s.shuffled(rows)


# ------------------------------------------------------------------ one timeline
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
    s3_plans, ac_plans, fix_rows = {}, {}, []
    for j, sc in enumerate(deck):
        fs = s.child(f"fix{j}")
        bid = common.opaque_id("svc", seed, POOL_ID, i, j)
        fid = letters_id("fix", seed, i, j)
        onset = (skip if skip is not None and sc in RECURRING and fs.chance(1, 2) else fs.between(1, n - 1))
        verified = window0 + timedelta(days=fs.between(1, 25), minutes=fs.between(0, 1439))
        if sc in ("verified_mid", "ac_verified_mid"):
            mid = fs.pick([m for m in range(1, n) if skip not in (m, m - 1)])
            # verified after run mid-1 and before slot mid (or exactly at slot mid: not yet due there)
            verified = (slots[mid] if fs.chance(1, 4) else
                        run_at[mid - 1] + timedelta(minutes=fs.between(60, 60 * 24 * 20)))
            labels[fid] = {"scenario": sc, "verified_slot": mid}
        else:
            labels[fid] = {"scenario": sc}
        if sc.startswith("consent"):
            det = CONTACT[fs.below(2)]
            key = fs.pick(CONTACT_CLASSES[det])
            granted = verified - timedelta(days=fs.between(1, 30))
            revoked = None
            if sc == "consent_revoked":
                m = fs.between(1, n - 1)
                m = m if m != skip else (m + 1 if m + 1 < n else m - 1)
                anchor = run_at[m] if run_at[m] is not None else slots[m]
                revoked = anchor if fs.chance(1, 3) else anchor - timedelta(hours=fs.between(1, 400))
                revoked = max(revoked, verified + timedelta(minutes=1))
            consents.append({"business_id": bid, "detector": det, "granted_at": iso(granted),
                             "revoked_at": None if revoked is None else iso(revoked)})
        elif sc.startswith("ac_"):
            det, key = AC, AC_KEY
            plan = ACPlan(n)
            for k in range(n):
                plan.recovered[k] = fs.between(1, 3)
                plan.zero_subtotal[k] = fs.chance(1, 6)
            if sc == "ac_app_reinstall":
                for k in range(onset, n):
                    plan.leak[k] = fs.between(1, 3)
            elif sc == "ac_staff_edit":
                for k in range(onset, min(n, onset + fs.between(1, 2))):
                    plan.leak[k] = fs.between(1, 2)
            elif sc == "ac_no_evidence":
                k = fs.pick([k for k in range(n) if k != skip])
                plan.recovered[k] = 0
            elif sc == "ac_stale":
                plan.stale = True
            elif sc == "ac_rate_limited":
                plan.error[fs.pick([k for k in range(n) if k != skip])] = "rate_limited"
            elif sc == "ac_verified_mid":
                mid = labels[fid]["verified_slot"]
                for k in range(mid):
                    plan.leak[k] = fs.between(1, 2)          # the open leak before the fix
                if verified > run_at[mid - 1] and verified < slots[mid]:
                    plan.residue = mid                       # pre-fix orders inside the first due window
            ac_plans[bid] = (plan, verified)
        else:
            det, key = S3, fs.pick(S3_FAULTS)
            if sc == "theme_update":
                key = fs.pick(("tel_missing", "tel_broken", "tap_target_small"))
            elif sc == "app_reinstall":
                key = "popup_covers_call"
            elif sc == "staff_edit":
                key = fs.pick(("image_only_phone", "tel_broken"))
            elif sc == "masked":
                key = fs.pick(("tel_missing", "tel_broken"))
            plan = S3Plan(n)
            _s3_scenario(fs, plan, sc, key, n, onset, skip)
            if sc == "verified_mid":
                for k in range(labels[fid]["verified_slot"]):
                    plan.add(k, key, VIEWPORTS)              # the open leak before the fix
            if sc == "holds" and fs.chance(1, 4):            # a revoked contact consent does not touch RR-S3
                consents.append({"business_id": bid, "detector": "RR-S1", "granted_at": iso(verified),
                                 "revoked_at": iso(slots[0])})
            s3_plans[bid] = plan
        if sc in RECURRING:
            labels[fid]["onset_slot"] = onset
        fixes.append({"fix_id": fid, "business_id": bid, "detector": det, "key": key, "verified_at": iso(verified)})
        fix_rows.append((fid, bid, det, key, verified))

    # unfixed businesses: clean or leaking, so the full scan has something to find (and to stay silent on)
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
                plan.error[us.pick([k for k in range(n) if k != skip])] = "rate_limited"
            s3_plans[bid] = plan
        else:
            plan = ACPlan(n)
            for k in range(n):
                plan.recovered[k] = us.between(0, 2)
                plan.leak[k] = us.between(1, 2) if start is not None and k >= start else 0
            ac_plans[bid] = (plan, None)

    # ------------------------------------------------------------ the data each held run read
    runs = []
    prev_held, prev_idx = window0, -1
    windows, covers, carried = {}, {}, {}
    carry = {bid for bid in sorted(ac_plans) if s.child("carry/" + bid).chance(1, 2)}
    for k in range(n):
        if run_at[k] is None:
            continue
        covers[k] = list(range(prev_idx + 1, k + 1))
        prev_idx = k
        entries = {}
        ds = s.child(f"run{k}")
        for bid, plan in s3_plans.items():
            if plan.absent[k]:
                continue
            entries[(bid, S3)] = ({"error": plan.error[k]} if plan.error[k] else
                                  {"attempts": _s3_attempts(ds, plan, k)})
        for bid, (plan, verified) in ac_plans.items():
            if plan.error[k]:
                entries[(bid, AC)] = {"error": plan.error[k]}
                continue
            fresh = _orders(ds, seed, bid, k, prev_held, run_at[k], plan, verified, covers[k])
            # about half the stores' connectors read a longer history: last run's orders come again, outside
            # this run's window, and must not be counted twice
            entries[(bid, AC)] = {"orders": ds.shuffled(fresh + carried.get(bid, [])) if bid in carry else fresh}
            carried[bid] = fresh
        data = [{"business_id": b, "detector": d, "payload": p} for (b, d), p in s.shuffled(sorted(entries.items()))]
        windows[k] = (prev_held, run_at[k])
        runs.append({"slot": iso(slots[k]), "run_at": iso(run_at[k]), "data": data})
        prev_held = run_at[k]
    runs = s.shuffled(runs)                     # the monitor orders runs by slot itself

    subject = {"fixture": common.FIXTURE_LABEL, "timeline_id": letters_id("tl", seed, i), "client_id": client,
               "schedule": {"first_run": iso(first), "as_of": iso(as_of)},
               "fixes": s.shuffled(fixes), "consents": s.shuffled(consents), "runs": runs}

    # ------------------------------------------------------------ the planted answer
    reports = []
    for k in range(n):
        held = run_at[k] is not None
        detected = run_at[k] if held else next((run_at[j] for j in range(k + 1, n) if run_at[j] is not None), as_of)
        rep = {"slot": iso(slots[k]), "ran": held, "detected_at": iso(detected),
               "alert_deadline": iso(detected + timedelta(hours=24)), "still_fixed": [], "recurred": [],
               "unchecked": [], "not_yet_due": [], "newly_found": [], "unscanned": []}
        covered = {}                                         # (bid, det, key) -> fix id, for the scan
        for fid, bid, det, key, verified in fix_rows:
            covered[(bid, det, key)] = fid
            if not verified < slots[k]:
                rep["not_yet_due"].append(fid)
                continue
            if not held:
                rep["unchecked"].append({"fix_id": fid, "reason": "run_skipped"})
                continue
            if det in CONTACT:
                c = next(c for c in consents if c["business_id"] == bid and c["detector"] == det)
                ok = c["revoked_at"] is None or run_at[k] < datetime.strptime(c["revoked_at"], ISO).replace(
                    tzinfo=timezone.utc)
                rep["unchecked"].append({"fix_id": fid, "reason": "detector_unavailable" if ok else "no_consent"})
                continue
            if det == S3:
                plan = s3_plans[bid]
                if plan.absent[k]:
                    rep["unchecked"].append({"fix_id": fid, "reason": "missing_data"})
                elif plan.error[k]:
                    rep["unchecked"].append({"fix_id": fid, "reason": plan.error[k]})
                elif key in plan.faults[k]:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(plan.faults[k][key])})
                elif plan.render[k] == "unrendered":
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_fully_rendered"})
                elif key.startswith("tel_") and "image_only_phone" in plan.faults[k]:
                    rep["unchecked"].append({"fix_id": fid, "reason": "masked_by_image_phone"})
                else:
                    rep["still_fixed"].append(fid)
            else:
                plan, _v = ac_plans[bid]
                if plan.error[k]:
                    rep["unchecked"].append({"fix_id": fid, "reason": plan.error[k]})
                elif plan.counts(covers[k])[0]:
                    rep["recurred"].append({"fix_id": fid, "evidence": "ORDERS"})   # filled from the data below
                elif plan.counts(covers[k])[1] == 0:
                    rep["unchecked"].append({"fix_id": fid, "reason": "no_evidence"})
                else:
                    rep["still_fixed"].append(fid)
        if held:
            run = next(r for r in runs if r["slot"] == iso(slots[k]))
            for bid, plan in s3_plans.items():
                if plan.absent[k]:
                    continue
                if plan.error[k]:
                    rep["unscanned"].append({"business_id": bid, "detector": S3, "reason": plan.error[k]})
                    continue
                for cls, vps in plan.faults[k].items():
                    fid = covered.get((bid, S3, cls))
                    if fid is not None and fid not in rep["not_yet_due"]:
                        continue
                    rep["newly_found"].append({"business_id": bid, "detector": S3, "key": cls,
                                               "evidence": sorted(vps), "known_fix_id": fid})
            for bid, (plan, verified) in ac_plans.items():
                if plan.error[k]:
                    rep["unscanned"].append({"business_id": bid, "detector": AC, "reason": plan.error[k]})
                    continue
                orders = next(e["payload"]["orders"] for e in run["data"]
                              if e["business_id"] == bid and e["detector"] == AC)
                lo, hi = windows[k]
                leak_ids = sorted(o["order_id"] for o in orders if o["status"] == "abandoned_cart"
                                  and not o["recovery_attempted"] and o["line_items"]
                                  and lo < datetime.strptime(o["placed_at"], ISO).replace(tzinfo=timezone.utc) <= hi)
                fid = covered.get((bid, AC, AC_KEY))
                due = fid is not None and fid not in rep["not_yet_due"]
                if due:
                    after = sorted(o["order_id"] for o in orders if o["order_id"] in leak_ids
                                   and datetime.strptime(o["placed_at"], ISO).replace(tzinfo=timezone.utc) > verified)
                    for r in rep["recurred"]:
                        if r["fix_id"] == fid:
                            r["evidence"] = after
                elif leak_ids:
                    rep["newly_found"].append({"business_id": bid, "detector": AC, "key": AC_KEY,
                                               "evidence": leak_ids, "known_fix_id": fid})
        rep["still_fixed"].sort()
        rep["not_yet_due"].sort()
        rep["recurred"].sort(key=lambda r: r["fix_id"])
        rep["unchecked"].sort(key=lambda r: r["fix_id"])
        rep["newly_found"].sort(key=lambda r: (r["business_id"], r["detector"], r["key"]))
        rep["unscanned"].sort(key=lambda r: (r["business_id"], r["detector"]))
        reports.append(rep)
    answer = {"timeline_id": subject["timeline_id"], "runs": reports,
              "planted": {fid: labels[fid] for fid in sorted(labels)}}
    return subject, answer


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    """(timelines, answer key). Every scenario is dealt from shuffled decks, so each appears about evenly."""
    s = Stream(f"{POOL_ID}|{seed}|deck")
    sizes = [s.between(2, 4) for _ in range(TIMELINES)]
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
