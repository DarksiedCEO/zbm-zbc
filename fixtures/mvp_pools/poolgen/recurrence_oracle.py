"""Independent re-derivation of the RR-P4 answers from the timeline data alone (no planted state, no generator code).

Its own reading of the rules: monthly slots from the schedule; a fix is due at a slot when it was verified before the
slot, and of two due fixes for one leak (business, detector and fault family) the older is superseded (it must have
recurred, at a run no later than the newer fix's verification); a skipped slot leaves every live fix unchecked; a
contact-type fix needs a consent valid at the run and a replayed detector (RR-S2 is not; RR-S1 is, and with no RR-S1
data in the pool its check reads missing data); RR-S3 faults are read off the page model with the
tap-to-call rules written out here again, by family (phone: image, tel missing, tel broken; pop-up; tap target), and
an attempt counts as a full render only when every viewport it lists rendered and the three required ones are there;
carts are judged once per fix per (platform, order id), after the fix's verification and whatever the order's date,
with unrecovered abandoned carts younger than the 24 h grace left pending and an order of an unknown status judged
again at the next read (only a known status is ever recorded as judged); cart evidence is ``platform:order id``. It
shares nothing with the generator but ``common``.

RR-S1 (round 3) is read off the observation with this module's own copy of the form tester's rules: the first
problem in a fixed order (script error, captcha loop, 429 for a person, 4xx/5xx, other non-accepted status for a
person, missing steps for a person, spam, unwatched inbox, notification not found for a person, first human reply
over 4 h, no human reply in a watch of 72 h or more, else a short watch for a person); a fix class after the form's
class is masked (unchecked, needs review), the reply classes are one family, and an accepted submission whose raw
replies show the reply fault is a recurrence of that family. RR-S5 reads its own copy of the review-health rules
(730-day window, bursts of 10 within under 3 days set aside, the 90-day gap, the 30% reply rate, the 7-day median,
the star trend); a read with no review in the window measures no burst (``empty_read``).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from . import common

ISO = "%Y-%m-%dT%H:%M:%SZ"
TAP, CART = "tap-to-call-v1", "abandoned-cart-coverage-v1"
CONTACT = ("RR-S1", "RR-S2", "RR-S6")
VPS = ("360x800", "390x844", "768x1024")
FORM_ORDER = ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam", "form_wrong_inbox",
              "form_slow_reply", "form_never_replied")
ACCEPTED = set(range(200, 300)) | {302, 303}
BUILDERS = {"wordpress_cf7", "wix", "squarespace", "jotform", "typeform", "hubspot", "custom"}
PERSONA = {"name", "first_name", "last_name", "email", "phone", "message", "subject"}
GROUP = {"form_slow_reply": 4, "form_never_replied": 4, "gbp_missing_field": 5, "gbp_empty_field": 5,
         "image_only_phone": 0, "tel_missing": 0, "tel_broken": 0, "popup_covers_call": 1, "tap_target_small": 2,
         "abandoned_cart_coverage": 3}
STATUSES = {"abandoned_cart", "completed", "cancelled"}
WAIT = timedelta(days=1)


def _t(text: str) -> datetime:
    return datetime.strptime(text, ISO).replace(tzinfo=timezone.utc)


def _month(t: datetime, k: int) -> datetime:
    y, m = divmod(t.month - 1 + k, 12)
    return t.replace(year=t.year + y, month=m + 1)


def _page_faults(page: dict) -> set:
    out = set()
    if page["phone_display"] == "image":
        out.add("image_only_phone")
    elif page["tel_link"] != "ok":
        out.add("tel_missing" if page["tel_link"] == "missing" else "tel_broken")
    if page["popup_covers_call_button"]:
        out.add("popup_covers_call")
    if page["call_button_px"] < 24:
        out.add("tap_target_small")
    return out


def _seen(attempts: list) -> dict:
    """class -> viewports where any attempt showed it."""
    seen: dict = {}
    for att in attempts:
        for vp, page in att.items():
            if page is not None:
                for c in _page_faults(page):
                    seen.setdefault(c, set()).add(vp)
    return seen


def _lost(o: dict) -> bool:
    return o["status"] == "abandoned_cart" and o["recovery_attempted"] is False and len(o["line_items"]) > 0


def _oid(o: dict) -> tuple:
    return o["source_platform"], o["order_id"]


def _cite(o: dict) -> str:
    return o["source_platform"] + ":" + o["order_id"]


def _leak(f: dict) -> tuple:
    return f["business_id"], f["detector"], _fam(f["key"])


def _fam(key: str) -> object:
    return GROUP.get(key, key)


def _form_outcome(o: dict, steps: int):
    """The form tester's first problem: (class, None) or (None, person reason) or (None, None) for a clean test."""
    if o["js_error"]:
        return "form_js_error", None
    if o["captcha"] == "loop":
        return "form_captcha_loop", None
    code = o["http_status"]
    if code == 429:
        return None, "rate_limited"
    if 400 <= code <= 599:
        return "form_dead_endpoint", None
    if code not in ACCEPTED:
        return None, "unexpected_status"
    if o["steps_completed"] < steps:
        return None, "incomplete"
    if o["delivery"] == "spam_folder":
        return "form_mail_to_spam", None
    if o["delivery"] == "unmonitored_inbox":
        return "form_wrong_inbox", None
    if o["delivery"] == "not_found":
        return None, "delivery_not_found"
    first = min((r["at"] for r in o["replies"] if r["human"]), default=None)
    if first is not None:
        return ("form_slow_reply", None) if first - o["submitted_at"] > 4 * 3600 else (None, None)
    if o["watch_ended_at"] - o["submitted_at"] >= 72 * 3600:
        return "form_never_replied", None
    return None, "watch_too_short"


def _form_read(test: dict, read: int):
    """None for a refused plan, else (class -> forms, complete, form -> class or None, forms with raw reply fault,
    forms with evidence dated after the read, crawled forms, tested forms). A late form's evidence is not used."""
    b, c = test["business"], test["business"]["consent"]
    if (c is None or c["form_test"] is not True or c.get("recorded_at") is None or c["recorded_at"] >= test["now"]
            or not c["window_local"][0] <= test["local_time"] < c["window_local"][1]
            or c["max_tests_per_type"] - test["tests_already_sent"] <= 0):
        return None
    by_test = {o["test_id"]: o for o in test["observations"]}
    found, outcome, raw, person, late, tested = {}, {}, set(), False, set(), set()
    seq = test["tests_already_sent"]
    for form in sorted(b["website"]["forms"], key=lambda f: f["form_id"]):
        if form["builder"] not in BUILDERS or not set(form["fields"]) <= PERSONA or \
                set(form["fields"]) & set(form.get("hidden_fields", [])):
            person = True                               # a form not tested
            continue
        seq += 1
        tag = "zbmt-" + hashlib.sha256(f"{b['business_id']}|{form['form_id']}|{seq}".encode()).hexdigest()[:12]
        o = by_test[tag]
        tested.add(form["form_id"])
        cls, why = _form_outcome(o, form["steps"])
        person = person or why is not None
        if max([o["submitted_at"], o["watch_ended_at"]] + [r["at"] for r in o["replies"]]) > read:
            late.add(form["form_id"])
            continue
        outcome[form["form_id"]] = cls
        if cls is not None:
            found.setdefault(cls, set()).add(form["form_id"])
        accepted = (not o["js_error"] and o["captcha"] != "loop" and o["http_status"] in ACCEPTED
                    and o["steps_completed"] >= form["steps"])
        first = min((r["at"] for r in o["replies"] if r["human"]), default=None)
        if accepted and (first - o["submitted_at"] > 4 * 3600 if first is not None
                         else o["watch_ended_at"] - o["submitted_at"] >= 72 * 3600):
            raw.add(form["form_id"])
    lost = any(r["channel"] == "form" and r["outcome"] != "handled" for r in b["lead_log"])
    faults = sum(len(v) for v in found.values())
    person = person or (lost and faults != 1) or not tested
    crawl = {f["form_id"] for f in b["website"]["forms"]}
    return found, not person, outcome, raw, late, crawl, tested


def _epoch(t: datetime) -> int:
    return int((t - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds())


PROFILE_ORDER = ("name", "primary_category", "website", "photos_count", "booking_link", "description", "attributes",
                 "services", "address", "phone", "hours")


def _digits(phone: str) -> str:
    d = "".join(ch for ch in phone if ch.isdigit())
    return d[1:] if len(d) == 11 and d[0] == "1" else d


def _profile_read(listing: dict, record: dict):
    """RR-S4 as this oracle reads it: (class -> faulty fields, families left unmeasured). Presence: None missing,
    "" / [] / 0 / {} empty, a blank string a person checks; an absent optional list is not read. Phone by digits
    (a leading 1 dropped), hours by equality with the owner's record."""
    status = {}
    for f in PROFILE_ORDER:
        if f not in listing:
            status[f] = "not_read"
            continue
        v = listing[f]
        if v is None:
            status[f] = "missing"
        elif v in ("", [], {}, 0) and type(v) is not bool:
            status[f] = "empty"
        elif type(v) is str and not v.strip():
            status[f] = "needs_review"
        elif f == "phone":
            ok = {_digits(record["main_phone"])} | {_digits(x) for x in record.get("also_answered_phones", [])}
            status[f] = "ok" if _digits(v) in ok else "wrong"
        elif f == "hours":
            status[f] = "ok" if v == record["hours"] else "wrong"
        else:
            status[f] = "ok"
    if listing["service_area_only"] and status["address"] in ("missing", "empty", "needs_review"):
        status["address"] = "not_applicable"
    found = {}
    for cls, want in (("gbp_missing_field", "missing"), ("gbp_empty_field", "empty")):
        fields = [f for f in PROFILE_ORDER if status[f] == want]
        if fields:
            found[cls] = fields
    for cls, f in (("gbp_wrong_phone", "phone"), ("gbp_wrong_hours", "hours")):
        if status[f] == "wrong":
            found[cls] = [f]
    unmeasured = set()
    if any(v in ("needs_review", "not_read") for v in status.values()):
        unmeasured.add(_fam("gbp_missing_field"))
    for cls, f in (("gbp_wrong_phone", "phone"), ("gbp_wrong_hours", "hours")):
        if status[f] not in ("ok", "wrong"):
            unmeasured.add(cls)
    return found, unmeasured


def _reviews_read(reviews: list):
    """(classes found, class -> why it is unmeasured, empty read). A reply dated after the scan (its delay longer
    than the review's age) leaves the reply rate and speed to a person; a burst leaves every organic class to one."""
    window = [r for r in reviews if r["days_ago"] <= 730]
    ages = sorted(r["days_ago"] for r in window)
    burst = set()
    for i, a in enumerate(ages):
        run = [x for x in ages[i:] if x - a < 3]
        if len(run) >= 10:
            burst.update(run)
    organic = [r for r in window if r["days_ago"] not in burst]
    found, unmeasured = set(), set()
    if burst:
        found.add("review_burst")
    if not organic or min(r["days_ago"] for r in organic) > 90:
        found.add("review_recency_gap")
    replied = [r for r in organic if r["owner_reply_after_days"] is not None]
    if not organic:
        unmeasured |= {"review_low_reply_rate", "review_slow_reply", "review_star_trend_down"}
    else:
        if 10 * len(replied) < 3 * len(organic):
            found.add("review_low_reply_rate")
        if not replied:
            unmeasured.add("review_slow_reply")
        else:
            d = sorted(r["owner_reply_after_days"] for r in replied)
            median2 = 2 * d[len(d) // 2] if len(d) % 2 else d[len(d) // 2 - 1] + d[len(d) // 2]
            if median2 > 14:
                found.add("review_slow_reply")
        recent = [r["stars"] for r in organic if r["days_ago"] <= 180]
        older = [r["stars"] for r in organic if r["days_ago"] > 180]
        if not (recent and older):
            unmeasured.add("review_star_trend_down")
        elif 2 * sum(recent) <= 5 * len(recent) and sum(older) >= 4 * len(older):
            found.add("review_star_trend_down")
    why = {c: "not_measured" for c in unmeasured}
    flagged = set()
    if any(r["owner_reply_after_days"] is not None and r["owner_reply_after_days"] > r["days_ago"] for r in window):
        flagged |= {"review_low_reply_rate", "review_slow_reply"}
    if burst:
        flagged |= {"review_low_reply_rate", "review_slow_reply", "review_recency_gap", "review_star_trend_down"}
    for c in flagged:
        why.setdefault(c, "detector_flagged")
    if not window:
        why = {c: "empty_read" for c in set(why) | {"review_burst"}}
    return found, why, not window


def _waiting(o: dict, at: datetime) -> bool:
    return o["status"] == "abandoned_cart" and o["recovery_attempted"] is False and at - _t(o["placed_at"]) < WAIT


def derive(tl: dict) -> list[dict]:
    first, as_of = _t(tl["schedule"]["first_run"]), _t(tl["schedule"]["as_of"])
    slots = []
    while _month(first, len(slots)) <= as_of:
        slots.append(_month(first, len(slots)))
    floor = _month(first, -1)
    runs = {_t(r["slot"]): r for r in tl["runs"]}
    judged = {f["fix_id"]: set() for f in tl["fixes"]}
    scanned: dict = {}
    back: dict = {}
    forms_seen: dict = {}                       # business -> RR-S1 forms tested at earlier runs
    fix_ev = {f["fix_id"]: set(f.get("forms", [])) for f in tl["fixes"]}
    out = []
    for k, slot in enumerate(slots):
        run = runs.get(slot)
        if run is not None:
            at = _t(run["run_at"])
        else:
            later = [_t(runs[x]["run_at"]) for x in slots[k + 1:] if x in runs]
            at = later[0] if later else as_of
        rep = {"slot": slot.strftime(ISO), "ran": run is not None, "detected_at": at.strftime(ISO),
               "alert_deadline": (at + timedelta(days=1)).strftime(ISO), "still_fixed": [], "recurred": [],
               "pending": [], "unchecked": [], "not_yet_due": [], "superseded": [], "newly_found": [],
               "unscanned": [], "needs_review": []}
        due = [f for f in tl["fixes"] if _t(f["verified_at"]) < slot]
        rep["not_yet_due"] = sorted(f["fix_id"] for f in tl["fixes"] if f not in due)
        live = []
        for f in due:
            same = [g for g in due if _leak(g) == _leak(f)]
            later = [g for g in same if (g["verified_at"], g["fix_id"]) > (f["verified_at"], f["fix_id"])]
            if later:
                nxt = min(later, key=lambda g: (g["verified_at"], g["fix_id"]))
                if f["fix_id"] not in back or back[f["fix_id"]] > _t(nxt["verified_at"]):
                    raise ValueError("two live fixes for one leak")
                rep["superseded"].append(f["fix_id"])
            else:
                live.append(f)
        data: dict = {}
        for e in (run["data"] if run is not None else []):
            data.setdefault(e["business_id"], {})[e["detector"]] = e["payload"]
        for f in live:
            fid, bid, det, key = f["fix_id"], f["business_id"], f["detector"], f["key"]
            if run is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "run_skipped"})
                continue
            if det in CONTACT:
                ok = any(c["business_id"] == bid and c["detector"] == det and _t(c["granted_at"]) <= at
                         and (c["revoked_at"] is None or at < _t(c["revoked_at"])) for c in tl["consents"])
                if not ok:
                    rep["unchecked"].append({"fix_id": fid, "reason": "no_consent"})
                    continue
                if det != "RR-S1":
                    rep["unchecked"].append({"fix_id": fid, "reason": "detector_unavailable"})
                    continue
            payload = data.get(bid, {}).get(det)
            if payload is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "missing_data"})
            elif "error" in payload:
                rep["unchecked"].append({"fix_id": fid, "reason": payload["error"]})
            elif det == "RR-S1":
                read = _form_read(payload["form_test"], _epoch(at))
                if read is None:
                    rep["unchecked"].append({"fix_id": fid, "reason": "detector_refused"})
                    continue
                found, complete, outcome, raw, late, crawl, _tested = read
                looked_for = forms_seen.get(bid, set()) | fix_ev[fid]
                fam = [c for c in FORM_ORDER if _fam(c) == _fam(key)]
                hit = set().union(*[found.get(c, set()) for c in fam]) | (raw if _fam(key) == 4 else set())
                masked = sorted(fm for fm, c in outcome.items() if c is not None
                                and any(FORM_ORDER.index(x) > FORM_ORDER.index(c) for x in fam))
                if hit:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(hit)})
                    back.setdefault(fid, at)
                elif late:
                    rep["unchecked"].append({"fix_id": fid, "reason": "evidence_after_run"})
                elif not looked_for or looked_for - crawl:
                    rep["unchecked"].append({"fix_id": fid, "reason": "form_missing"})
                elif not complete:
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_measured"})
                elif masked:
                    rep["unchecked"].append({"fix_id": fid, "reason": "masked_by_earlier_fault"})
                    rep["needs_review"].append({"fix_id": fid, "reason": "masked_by_earlier_fault",
                                                "evidence": masked})
                else:
                    rep["still_fixed"].append(fid)
            elif det == "RR-S5":
                found, why, _empty = _reviews_read(payload["reviews"])
                if key in found:
                    rep["recurred"].append({"fix_id": fid, "evidence": [key]})
                    back.setdefault(fid, at)
                elif key in why:
                    rep["unchecked"].append({"fix_id": fid, "reason": why[key]})
                else:
                    rep["still_fixed"].append(fid)
            elif det == "RR-S4":
                found, unmeasured = _profile_read(payload["profile"]["listing"], payload["profile"]["client_record"])
                hit = sorted({x for c, v in found.items() if _fam(c) == _fam(key) for x in v})
                if hit:
                    rep["recurred"].append({"fix_id": fid, "evidence": hit})
                    back.setdefault(fid, at)
                elif _fam(key) in unmeasured:
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_measured"})
                else:
                    rep["still_fixed"].append(fid)
            elif det == TAP:
                seen = _seen(payload["attempts"])
                hit = set().union(*[v for c, v in seen.items() if GROUP[c] == GROUP[key]])
                whole = [a for a in payload["attempts"]
                         if all(v in a for v in VPS) and all(p is not None for p in a.values())]
                if hit:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(hit)})
                    back.setdefault(fid, at)
                elif whole:
                    rep["still_fixed"].append(fid)
                else:
                    rep["unchecked"].append({"fix_id": fid, "reason": "not_fully_rendered"})
            else:
                fresh = [o for o in payload["orders"] if _oid(o) not in judged[fid]
                         and _t(o["placed_at"]) > _t(f["verified_at"])]
                wait = [o for o in fresh if _waiting(o, at)]
                done = [o for o in fresh if not _waiting(o, at)]
                judged[fid].update(_oid(o) for o in done if o["status"] in STATUSES)
                lost = [_cite(o) for o in done if _lost(o)]
                if lost:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(lost)})
                    back.setdefault(fid, at)
                elif any(o["status"] not in STATUSES for o in done):
                    rep["unchecked"].append({"fix_id": fid, "reason": "unknown_order_status"})
                elif wait:
                    rep["pending"].append({"fix_id": fid, "evidence": sorted(_cite(o) for o in wait)})
                elif any(o["status"] == "abandoned_cart" and o["recovery_attempted"] is True and o["line_items"]
                         for o in done):
                    rep["still_fixed"].append(fid)
                else:
                    rep["unchecked"].append({"fix_id": fid, "reason": "no_evidence"})
        for bid, per in data.items():
            for det, payload in per.items():
                if "error" in payload:
                    rep["unscanned"].append({"business_id": bid, "detector": det, "reason": payload["error"]})
                    continue
                groups = {GROUP[f["key"]] for f in live if f["business_id"] == bid and f["detector"] == det
                          and f["key"] in GROUP}
                if det == "RR-S1" and not any(
                        c["business_id"] == bid and c["detector"] == det and _t(c["granted_at"]) <= at
                        and (c["revoked_at"] is None or at < _t(c["revoked_at"])) for c in tl["consents"]):
                    rep["unscanned"].append({"business_id": bid, "detector": det, "reason": "no_consent"})
                    continue
                covered = {_fam(f["key"]) for f in live if f["business_id"] == bid and f["detector"] == det}
                if det == TAP:
                    found = {c: sorted(v) for c, v in _seen(payload["attempts"]).items() if GROUP[c] not in groups}
                elif det == "RR-S1":
                    read = _form_read(payload["form_test"], _epoch(at))
                    if read is None:
                        rep["unscanned"].append({"business_id": bid, "detector": det, "reason": "detector_refused"})
                        continue
                    found = {c: sorted(v) for c, v in read[0].items() if _fam(c) not in covered}
                elif det == "RR-S5":
                    found = {c: [c] for c in sorted(_reviews_read(payload["reviews"])[0]) if c not in covered}
                elif det == "RR-S4":
                    found = {c: v for c, v in _profile_read(payload["profile"]["listing"],
                                                            payload["profile"]["client_record"])[0].items()
                             if _fam(c) not in covered}
                else:
                    prior = scanned.setdefault(bid, set())
                    fresh = [o for o in payload["orders"] if _oid(o) not in prior
                             and _t(o["placed_at"]) > floor and not _waiting(o, at)]
                    prior.update(_oid(o) for o in fresh if o["status"] in STATUSES)
                    if any(o["status"] not in STATUSES for o in fresh):
                        rep["unscanned"].append({"business_id": bid, "detector": det,
                                                 "reason": "unknown_order_status"})
                    lost = sorted(_cite(o) for o in fresh if _lost(o))
                    found = {"abandoned_cart_coverage": lost} if lost and GROUP["abandoned_cart_coverage"] not in \
                        groups else {}
                for cls, ev in found.items():
                    known = [f["fix_id"] for f in tl["fixes"] if f["fix_id"] in rep["not_yet_due"]
                             and (f["business_id"], f["detector"], f["key"]) == (bid, det, cls)]
                    rep["newly_found"].append({"business_id": bid, "detector": det, "key": cls, "evidence": ev,
                                               "known_fix_id": known[0] if known else None})
        for name in ("still_fixed", "superseded"):
            rep[name].sort()
        for name in ("recurred", "pending", "unchecked", "needs_review"):
            rep[name].sort(key=lambda r: r["fix_id"])
        rep["newly_found"].sort(key=lambda r: (r["business_id"], r["detector"], r["key"]))
        rep["unscanned"].sort(key=lambda r: (r["business_id"], r["detector"], r["reason"]))
        det_of = {f["fix_id"]: f["detector"] for f in tl["fixes"]}
        for r in rep["recurred"]:
            if det_of[r["fix_id"]] == "RR-S1":
                fix_ev[r["fix_id"]].update(r["evidence"])
        for bid, per in data.items():
            test = per.get("RR-S1", {}).get("form_test")
            consented = any(c["business_id"] == bid and c["detector"] == "RR-S1" and _t(c["granted_at"]) <= at
                            and (c["revoked_at"] is None or at < _t(c["revoked_at"])) for c in tl["consents"])
            if test is not None and consented:
                read = _form_read(test, _epoch(at))
                if read is not None:
                    forms_seen.setdefault(bid, set()).update(read[6])
        out.append(rep)
    return out


def check(timelines: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["timeline_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(t["timeline_id"] for t in timelines):
        errors.append("answer rows do not match the timelines one to one")
    for tl in timelines:
        k = by.get(tl["timeline_id"])
        if any(len({(e["business_id"], e["detector"]) for e in r["data"]}) != len(r["data"]) for r in tl["runs"]):
            errors.append(f"{tl['timeline_id']}: a run holds two entries for one business and detector")
        if any(len({_oid(o) for o in e["payload"].get("orders", [])}) != len(e["payload"].get("orders", []))
               for r in tl["runs"] for e in r["data"]):
            errors.append(f"{tl['timeline_id']}: a read holds one platform's order id twice")
        try:
            want = derive(tl)
        except ValueError as exc:
            errors.append(f"{tl['timeline_id']}: {exc}")
            continue
        if k is None or common.differs(k["runs"], want):
            errors.append(f"{tl['timeline_id']}: key runs differ from the data")
        if k is not None and sorted(k["planted"]) != sorted(f["fix_id"] for f in tl["fixes"]):
            errors.append(f"{tl['timeline_id']}: planted labels do not name exactly the fixes")
    return errors
