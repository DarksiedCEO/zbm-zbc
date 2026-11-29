"""Independent re-derivation of the RR-P4 answers from the timeline data alone (no planted state, no generator code).

Its own reading of the rules: monthly slots from the schedule; a fix is due at a slot when it was verified before the
slot; a skipped slot leaves every due fix unchecked; a contact-type fix needs a consent valid at the run and a
detector on main (neither RR-S1 nor RR-S2 is); RR-S3 faults are read off the page model with the tap-to-call rules
written out here again; abandoned carts are read off the orders in the run's window. It shares nothing with the
generator but ``common``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import common

ISO = "%Y-%m-%dT%H:%M:%SZ"
TAP, CART = "tap-to-call-v1", "abandoned-cart-coverage-v1"
CONTACT = ("RR-S1", "RR-S2", "RR-S6")
VPS = ("360x800", "390x844", "768x1024")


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


def _cart_leaks(orders: list, lo: datetime, hi: datetime) -> list:
    return [o for o in orders if o["status"] == "abandoned_cart" and o["recovery_attempted"] is False
            and any(li["quantity"] > 0 for li in o["line_items"]) and lo < _t(o["placed_at"]) <= hi]


def derive(tl: dict) -> list[dict]:
    first, as_of = _t(tl["schedule"]["first_run"]), _t(tl["schedule"]["as_of"])
    slots = []
    while _month(first, len(slots)) <= as_of:
        slots.append(_month(first, len(slots)))
    runs = {_t(r["slot"]): r for r in tl["runs"]}
    out, prev = [], _month(first, -1)
    for k, slot in enumerate(slots):
        run = runs.get(slot)
        if run is not None:
            at = _t(run["run_at"])
        else:
            later = [_t(runs[x]["run_at"]) for x in slots[k + 1:] if x in runs]
            at = later[0] if later else as_of
        rep = {"slot": slot.strftime(ISO), "ran": run is not None, "detected_at": at.strftime(ISO),
               "alert_deadline": (at + timedelta(days=1)).strftime(ISO), "still_fixed": [], "recurred": [],
               "unchecked": [], "not_yet_due": [], "newly_found": [], "unscanned": []}
        due = [f for f in tl["fixes"] if _t(f["verified_at"]) < slot]
        rep["not_yet_due"] = sorted(f["fix_id"] for f in tl["fixes"] if f not in due)
        data: dict = {}
        for e in (run["data"] if run is not None else []):
            data.setdefault(e["business_id"], {})[e["detector"]] = e["payload"]
        for f in due:
            fid, bid, det, key = f["fix_id"], f["business_id"], f["detector"], f["key"]
            if run is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "run_skipped"})
                continue
            if det in CONTACT:
                ok = any(c["business_id"] == bid and c["detector"] == det and _t(c["granted_at"]) <= at
                         and (c["revoked_at"] is None or at < _t(c["revoked_at"])) for c in tl["consents"])
                rep["unchecked"].append({"fix_id": fid, "reason": "detector_unavailable" if ok else "no_consent"})
                continue
            payload = data.get(bid, {}).get(det)
            if payload is None:
                rep["unchecked"].append({"fix_id": fid, "reason": "missing_data"})
            elif "error" in payload:
                rep["unchecked"].append({"fix_id": fid, "reason": payload["error"]})
            elif det == TAP:
                seen = _seen(payload["attempts"])
                whole = [a for a in payload["attempts"] if all(a.get(v) is not None for v in VPS)]
                clear = [a for a in whole if not (key.startswith("tel_") and
                                                  any(a[v]["phone_display"] == "image" for v in VPS))]
                if key in seen:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(seen[key])})
                elif clear:
                    rep["still_fixed"].append(fid)
                else:
                    rep["unchecked"].append({"fix_id": fid,
                                             "reason": "masked_by_image_phone" if whole else "not_fully_rendered"})
            else:
                v = _t(f["verified_at"])
                after = [o for o in _cart_leaks(payload["orders"], prev, at) if _t(o["placed_at"]) > v]
                good = [o for o in payload["orders"] if o["status"] == "abandoned_cart" and o["recovery_attempted"]
                        and o["line_items"] and prev < _t(o["placed_at"]) <= at and _t(o["placed_at"]) > v]
                if after:
                    rep["recurred"].append({"fix_id": fid, "evidence": sorted(o["order_id"] for o in after)})
                elif good:
                    rep["still_fixed"].append(fid)
                else:
                    rep["unchecked"].append({"fix_id": fid, "reason": "no_evidence"})
        for bid, per in data.items():
            for det, payload in per.items():
                if "error" in payload:
                    rep["unscanned"].append({"business_id": bid, "detector": det, "reason": payload["error"]})
                    continue
                mine = {f["key"]: f for f in tl["fixes"] if f["business_id"] == bid and f["detector"] == det}
                if det == TAP:
                    found = {c: sorted(v) for c, v in _seen(payload["attempts"]).items()}
                else:
                    leaks = _cart_leaks(payload["orders"], prev, at)
                    found = {"abandoned_cart_coverage": sorted(o["order_id"] for o in leaks)} if leaks else {}
                for cls, ev in found.items():
                    f = mine.get(cls)
                    if f is not None and f in due:
                        continue
                    rep["newly_found"].append({"business_id": bid, "detector": det, "key": cls, "evidence": ev,
                                               "known_fix_id": None if f is None else f["fix_id"]})
        if run is not None:
            prev = at
        rep["recurred"].sort(key=lambda r: r["fix_id"])
        rep["unchecked"].sort(key=lambda r: r["fix_id"])
        rep["still_fixed"].sort()
        rep["newly_found"].sort(key=lambda r: (r["business_id"], r["detector"], r["key"]))
        rep["unscanned"].sort(key=lambda r: (r["business_id"], r["detector"]))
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
        want = derive(tl)
        if k is None or common.differs(k["runs"], want):
            errors.append(f"{tl['timeline_id']}: key runs differ from the data")
        fixed = {f["fix_id"] for f in tl["fixes"]}
        if k is not None and sorted(k["planted"]) != sorted(fixed):
            errors.append(f"{tl['timeline_id']}: planted labels do not name exactly the fixes")
    return errors
