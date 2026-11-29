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
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import common

ISO = "%Y-%m-%dT%H:%M:%SZ"
TAP, CART = "tap-to-call-v1", "abandoned-cart-coverage-v1"
CONTACT = ("RR-S1", "RR-S2", "RR-S6")
VPS = ("360x800", "390x844", "768x1024")
GROUP = {"image_only_phone": 0, "tel_missing": 0, "tel_broken": 0, "popup_covers_call": 1, "tap_target_small": 2,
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
    return f["business_id"], f["detector"], GROUP.get(f["key"], f["key"])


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
               "unscanned": []}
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
            if det == "RR-S1" and payload is not None:
                raise ValueError("RR-S1 data in the pool: this oracle does not read it")
            if payload is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "missing_data"})
            elif "error" in payload:
                rep["unchecked"].append({"fix_id": fid, "reason": payload["error"]})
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
                if det == TAP:
                    found = {c: sorted(v) for c, v in _seen(payload["attempts"]).items() if GROUP[c] not in groups}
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
        for name in ("recurred", "pending", "unchecked"):
            rep[name].sort(key=lambda r: r["fix_id"])
        rep["newly_found"].sort(key=lambda r: (r["business_id"], r["detector"], r["key"]))
        rep["unscanned"].sort(key=lambda r: (r["business_id"], r["detector"], r["reason"]))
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
