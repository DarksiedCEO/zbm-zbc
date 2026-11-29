"""RR-P4 recurrence monitor: certification on the RR-P4 timelines (DEV seeds), must-nevers, the traps, validation and
hostile input. The key is the generator's planted answer; this test never imports the pool's oracle, and the agent is
given only the request fields a real run would see (never the timeline id, the fixture label or the answer row)."""

import ast
import copy
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agents import recurrence_monitor as p4
from agents import tap_to_call

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(p4.__file__)
CLIENT = "client-0123456789abcdef"
BIZ, SHOP = "svc-aaaaaaaaaaaaaaaa", "svc-bbbbbbbbbbbbbbbb"
REQUEST_FIELDS = ("client_id", "schedule", "fixes", "consents", "runs")


# ---------------------------------------------------------------- builders
def page(**kw):
    base = {"phone_display": "text", "tel_link": "ok", "call_button_px": 44, "popup_covers_call_button": False,
            "sticky_call_bar": False}
    base.update(kw)
    return base


def pages(**per_vp):
    out = {vp: page() for vp in tap_to_call.REQUIRED_VIEWPORTS}
    out.update(per_vp)
    return out


def order(oid, placed, recovered=True, status="abandoned_cart", items=1):
    return {"order_id": oid, "customer_id": "cus-" + oid, "placed_at": placed, "status": status,
            "source_platform": "shopify", "recovery_attempted": recovered,
            "line_items": [{"sku": "sku-a", "unit_price_usd": "20.00", "quantity": 1}] * items}


def fix(fid="fix-tap", bid=BIZ, det=p4.TAP, key="tel_missing", verified="2026-01-02T00:00:00Z"):
    return {"fix_id": fid, "business_id": bid, "detector": det, "key": key, "verified_at": verified}


def entry(bid, det, payload):
    return {"business_id": bid, "detector": det, "payload": payload}


def req(fixes=None, runs=None, consents=None, first="2026-02-01T09:00:00Z", as_of="2026-04-15T00:00:00Z"):
    return {"client_id": CLIENT, "schedule": {"first_run": first, "as_of": as_of},
            "fixes": [fix()] if fixes is None else fixes, "consents": consents or [],
            "runs": runs if runs is not None else []}


def run(slot, data, run_at=None):
    return {"slot": slot, "run_at": run_at or slot, "data": data}


def tap_run(slot, *attempts, run_at=None, bid=BIZ):
    return run(slot, [entry(bid, p4.TAP, {"attempts": list(attempts) or [pages()]})], run_at)


def report(r, k=0):
    return p4.monitor(r).reports[k]


def status_of(rep, fid):
    if fid in rep.still_fixed:
        return "still_fixed"
    if any(x.fix_id == fid for x in rep.recurred):
        return "recurred"
    u = [x.reason for x in rep.unchecked if x.fix_id == fid]
    if u:
        return "unchecked:" + u[0]
    return "not_yet_due" if fid in rep.not_yet_due else None


S1, S2, S3_ = "2026-02-01T09:00:00Z", "2026-03-01T09:00:00Z", "2026-04-01T09:00:00Z"


# ---------------------------------------------------------------- certification on the RR-P4 timelines
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import recurrence
    return recurrence


def _grade(seed):
    subjects, key = _pool().generate(seed)
    by_id = {k["timeline_id"]: k for k in key}
    stats = Counter()
    for t in subjects:
        request = {f: t[f] for f in REQUEST_FIELDS}          # nothing else reaches the agent
        result = p4.monitor(request)
        want = by_id[t["timeline_id"]]
        got = [r.as_dict() for r in result.reports]
        stats["timelines"] += 1
        stats["mismatch"] += got != want["runs"]
        stats["checks"] += result.checks
        assert result.external_calls == 0
        for g, w in zip(result.reports, want["runs"]):
            want_alerts = {(x["fix_id"], "recurrence") for x in w["recurred"]} | \
                          {(x["fix_id"], "unchecked") for x in w["unchecked"]}
            got_alerts = {(a.subject, a.kind) for a in g.alerts if a.kind != "unscanned"}
            stats["false_alerts"] += len(got_alerts - want_alerts)
            stats["missed_alerts"] += len(want_alerts - got_alerts)
        runs = want["runs"]
        for fid, lab in want["planted"].items():
            if "onset_slot" not in lab:
                continue
            nxt = next((j for j in range(lab["onset_slot"], len(runs)) if runs[j]["ran"]), None)
            if nxt is None:
                continue
            stats["recurrences"] += 1
            stats["flagged_next_run"] += any(r.fix_id == fid for r in result.reports[nxt].recurred)
    return stats


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_dev_seed_matches_the_key_exactly(seed):
    s = _grade(seed)
    assert s["timelines"] >= 100
    assert s["mismatch"] == 0, s
    assert s["recurrences"] > 80 and s["flagged_next_run"] == s["recurrences"], s     # bar: 100%
    assert s["missed_alerts"] == 0 and s["false_alerts"] <= 0.02 * s["checks"], s       # bar: <= 2%
    assert s["false_alerts"] == 0, s


def test_request_carries_only_what_a_run_sees():
    t = _pool().generate("dev-a")[0][0]
    assert set(t) - set(REQUEST_FIELDS) == {"fixture", "timeline_id"}


# ---------------------------------------------------------------- must-never: never silent on a recurrence
def test_every_recurrence_alerts_with_a_24h_deadline():
    r = req(runs=[tap_run(S1, pages(**{"390x844": page(tel_link="missing")}), run_at="2026-02-01T10:30:00Z")])
    rep = report(r)
    assert [x.fix_id for x in rep.recurred] == ["fix-tap"] and rep.recurred[0].evidence == ("390x844",)
    (alert,) = [a for a in rep.alerts if a.kind == "recurrence"]
    assert alert.detected_at == "2026-02-01T10:30:00Z" and alert.deadline == "2026-02-02T10:30:00Z"
    assert rep.alert_deadline == alert.deadline


def test_every_unchecked_and_unscanned_entry_alerts():
    r = req(fixes=[fix(), fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)],
            runs=[run(S1, [entry(BIZ, p4.TAP, {"error": "rate_limited"})])])
    rep = report(r)
    assert {(a.kind, a.subject) for a in rep.alerts} == {("unchecked", "fix-tap"), ("unchecked", "fix-cart"),
                                                         ("unscanned", f"{BIZ} {p4.TAP}")}
    assert all(a.deadline == "2026-02-02T09:00:00Z" for a in rep.alerts)


def test_recurrence_in_a_skipped_month_is_flagged_at_the_next_run():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    leak = order("ordleak", "2026-02-20T00:00:00Z", recovered=False)        # placed in the skipped month
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S3_, [entry(SHOP, p4.CART, {"orders": [leak]})])])
    reps = p4.monitor(r).reports
    assert status_of(reps[0], "fix-cart") == "still_fixed"
    assert status_of(reps[1], "fix-cart") == "unchecked:run_skipped"
    assert reps[1].detected_at == S3_                # the next run that happened notices the gap
    assert reps[2].recurred == (p4.Recurrence("fix-cart", ("ordleak",)),)


def test_skipped_last_month_is_detected_at_as_of():
    reps = p4.monitor(req(runs=[tap_run(S1), tap_run(S2)])).reports
    assert status_of(reps[2], "fix-tap") == "unchecked:run_skipped"
    assert reps[2].detected_at == "2026-04-15T00:00:00Z" and reps[2].alert_deadline == "2026-04-16T00:00:00Z"


# ---------------------------------------------------------------- must-never: "still fixed" without a check that ran
@pytest.mark.parametrize("payload,reason", [({"error": "rate_limited"}, "rate_limited"),
                                            ({"error": "fetch_failed"}, "fetch_failed")])
def test_read_errors_are_unchecked(payload, reason):
    assert status_of(report(req(runs=[run(S1, [entry(BIZ, p4.TAP, payload)])])), "fix-tap") == "unchecked:" + reason


def test_missing_data_is_unchecked():
    assert status_of(report(req(runs=[run(S1, [])])), "fix-tap") == "unchecked:missing_data"
    other = run(S1, [entry(BIZ, p4.CART, {"orders": []})])           # the business, but not this detector
    assert status_of(report(req(runs=[other])), "fix-tap") == "unchecked:missing_data"


def test_flaky_first_render_with_clean_retry_is_still_fixed_not_a_recurrence():
    flaky = pages(**{"360x800": None})
    assert status_of(report(req(runs=[tap_run(S1, flaky, pages())])), "fix-tap") == "still_fixed"


def test_attempts_are_never_pieced_together():
    a, b = pages(**{"360x800": None}), pages(**{"390x844": None})
    assert status_of(report(req(runs=[tap_run(S1, a, b)])), "fix-tap") == "unchecked:not_fully_rendered"


def test_a_fault_on_any_attempt_wins_over_a_clean_one():
    bad = pages(**{"768x1024": page(tel_link="missing")})
    rep = report(req(runs=[tap_run(S1, pages(), bad)]))
    assert status_of(rep, "fix-tap") == "recurred"
    flaky_retry_shows_it = report(req(runs=[tap_run(S1, pages(**{"768x1024": None}), bad)]))
    assert status_of(flaky_retry_shows_it, "fix-tap") == "recurred"


def test_a_partial_render_still_reports_a_fault_it_saw():
    partial = pages(**{"360x800": None, "390x844": page(tel_link="missing")})
    assert status_of(report(req(runs=[tap_run(S1, partial)])), "fix-tap") == "recurred"


def test_phone_as_image_masks_a_tel_fix():
    masked = pages(**{"390x844": page(phone_display="image", tel_link="missing")})
    rep = report(req(runs=[tap_run(S1, masked)]))
    assert status_of(rep, "fix-tap") == "unchecked:masked_by_image_phone"
    assert [(f.key, f.known_fix_id) for f in rep.newly_found] == [("image_only_phone", None)]
    popup = report(req(fixes=[fix(key="popup_covers_call")], runs=[tap_run(S1, masked)]))
    assert status_of(popup, "fix-tap") == "still_fixed"           # only tel fixes are hidden behind an image


def test_tap_target_line():
    small = fix(key="tap_target_small")
    edge = pages(**{"360x800": page(call_button_px=24)})
    assert status_of(report(req(fixes=[small], runs=[tap_run(S1, edge)])), "fix-tap") == "still_fixed"
    under = pages(**{"360x800": page(call_button_px=23)})
    assert status_of(report(req(fixes=[small], runs=[tap_run(S1, under)])), "fix-tap") == "recurred"


def test_cart_month_without_evidence_is_unchecked():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    for orders in ([], [order("ordc", "2026-01-20T00:00:00Z", status="completed")],
                   [order("ordz", "2026-01-20T00:00:00Z", recovered=False, items=0)]):   # zero value: no finding
        rep = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": orders})])]))
        assert status_of(rep, "fix-cart") == "unchecked:no_evidence" and rep.newly_found == ()


def test_pre_fix_and_pre_window_carts_are_not_a_recurrence():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY, verified="2026-01-10T00:00:00Z")
    orders = [order("ordold", "2025-12-01T00:00:00Z", recovered=False),          # before the first window
              order("ordpre", "2026-01-05T00:00:00Z", recovered=False),          # in the window, before the fix
              order("ordnew", "2026-01-20T00:00:00Z")]
    rep = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": orders})])]))
    assert status_of(rep, "fix-cart") == "still_fixed" and rep.newly_found == () and rep.recurred == ()
    # a second run's window starts at the first run: an old unrecovered cart is not re-counted
    r2 = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": orders})]),
                                 run(S2, [entry(SHOP, p4.CART, {"orders": orders + [order("ordb", S2)]})])])
    assert status_of(p4.monitor(r2).reports[1], "fix-cart") == "still_fixed"


def test_window_boundaries():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    at_prev = order("ordprev", S1, recovered=False)                 # exactly at the previous run: its window
    at_now = order("ordnow", S2, recovered=False)                   # exactly at this run: this window
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S2, [entry(SHOP, p4.CART, {"orders": [at_prev, at_now]})])])
    assert p4.monitor(r).reports[1].recurred == (p4.Recurrence("fix-cart", ("ordnow",)),)


# ---------------------------------------------------------------- must-never: no contact-type check without consent
def _contact(revoked=None, granted="2026-01-01T00:00:00Z", det="RR-S1"):
    f = fix("fix-form", BIZ, det, "form_dead_endpoint")
    c = [{"business_id": BIZ, "detector": det, "granted_at": granted, "revoked_at": revoked}]
    return f, c


def test_contact_fix_with_consent_is_unchecked_detector_unavailable():
    f, c = _contact()
    rep = report(req(fixes=[f], consents=c, runs=[run(S1, [])]))
    assert status_of(rep, "fix-form") == "unchecked:detector_unavailable"
    assert p4.monitor(req(fixes=[f], consents=c, runs=[run(S1, [])])).detector_calls == 0


@pytest.mark.parametrize("revoked,granted", [("2026-01-15T00:00:00Z", "2026-01-01T00:00:00Z"),
                                             (S1, "2026-01-01T00:00:00Z"),             # revoked at the run
                                             (None, "2026-02-01T09:00:01Z")])           # granted after the run
def test_contact_fix_without_valid_consent_is_unchecked_no_consent(revoked, granted):
    f, c = _contact(revoked, granted)
    assert status_of(report(req(fixes=[f], consents=c, runs=[run(S1, [])])), "fix-form") == "unchecked:no_consent"


def test_consent_for_another_detector_or_business_does_not_count():
    f, _ = _contact()
    for c in ({"business_id": BIZ, "detector": "RR-S2", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None},
              {"business_id": SHOP, "detector": "RR-S1", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None}):
        assert status_of(report(req(fixes=[f], consents=[c], runs=[run(S1, [])])), "fix-form") == \
            "unchecked:no_consent"


def test_a_revoked_contact_consent_does_not_touch_tap_to_call():
    _, c = _contact("2026-01-15T00:00:00Z")
    assert status_of(report(req(consents=c, runs=[tap_run(S1)])), "fix-tap") == "still_fixed"


def test_consent_gate_comes_first():
    """If the gate were dropped or moved after the availability check, the reason would change."""
    src = MODULE.read_text()
    assert src.index('"no_consent"') < src.index('"detector_unavailable"', src.index("for fix in due:"))


# ---------------------------------------------------------------- plan, scan and the not-yet-due rule
def test_plan_and_not_yet_due():
    late = fix("fix-late", key="popup_covers_call", verified=S2)    # exactly at slot 2: not due there
    plan = p4.plan([fix(), late], {"first_run": S1, "as_of": "2026-04-15T00:00:00Z"})
    assert [(s.slot, s.due, s.not_yet_due) for s in plan] == [
        (S1, ("fix-tap",), ("fix-late",)), (S2, ("fix-tap",), ("fix-late",)), (S3_, ("fix-late", "fix-tap"), ())]


def test_findings_of_a_not_yet_due_fix_are_newly_found_with_its_id():
    late = fix("fix-late", key="popup_covers_call", verified="2026-02-10T00:00:00Z")
    leak = pages(**{"360x800": page(popup_covers_call_button=True)})
    rep = report(req(fixes=[fix(), late], runs=[tap_run(S1, leak)]))
    assert [(f.key, f.known_fix_id, f.evidence) for f in rep.newly_found] == [
        ("popup_covers_call", "fix-late", ("360x800",))]
    assert status_of(rep, "fix-tap") == "still_fixed"


def test_full_scan_reports_unfixed_businesses_and_other_classes():
    other = pages(**{"390x844": page(call_button_px=10)})
    shop = [order("ordx", "2026-01-20T00:00:00Z", recovered=False)]
    rep = report(req(runs=[run(S1, [entry(BIZ, p4.TAP, {"attempts": [other]}),
                                    entry(SHOP, p4.CART, {"orders": shop})])]))
    assert status_of(rep, "fix-tap") == "still_fixed"
    assert [(f.business_id, f.key, f.evidence, f.known_fix_id) for f in rep.newly_found] == [
        (BIZ, "tap_target_small", ("390x844",), None), (SHOP, p4.CART_KEY, ("ordx",), None)]


def test_result_is_deterministic_and_costs_no_external_calls():
    r = req(runs=[tap_run(S1), tap_run(S2, pages(), pages())])
    a, b = p4.monitor(r), p4.monitor(copy.deepcopy(r))
    assert a == b and a.external_calls == 0 and a.detector_calls == 3 and a.checks == 3


# ---------------------------------------------------------------- input is never changed
def test_input_is_never_mutated():
    for seed in ("dev-a",):
        for t in _pool().generate(seed)[0][:30]:
            request = {f: t[f] for f in REQUEST_FIELDS}
            before = copy.deepcopy(request)
            p4.monitor(request)
            assert request == before


# ---------------------------------------------------------------- validation: ValueError and nothing else
def _bad(mutate):
    r = req(fixes=[fix(), fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)],
            runs=[run(S1, [entry(BIZ, p4.TAP, {"attempts": [pages()]}),
                           entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})])])
    mutate(r)
    with pytest.raises(ValueError):
        p4.monitor(r)


class _Str(str):
    pass


def _set(path, value):
    def m(r):
        obj = r
        for p in path[:-1]:
            obj = obj[p]
        obj[path[-1]] = value
    return m


BAD = {
    "extra request field": lambda r: r.update(extra=1),
    "missing request field": lambda r: r.pop("consents"),
    "request not a dict": None,
    "client id lookalike": _set(["client_id"], "client-0123456789abcdеf"),
    "client id str subclass": _set(["client_id"], _Str(CLIENT)),
    "time with offset": _set(["schedule", "first_run"], "2026-02-01T09:00:00+00:00"),
    "time fullwidth digit": _set(["schedule", "first_run"], "２026-02-01T09:00:00Z"),
    "feb 30": _set(["schedule", "as_of"], "2026-02-30T00:00:00Z"),
    "day 29": _set(["schedule", "first_run"], "2026-01-29T09:00:00Z"),
    "as_of before first": _set(["schedule", "as_of"], "2026-01-01T00:00:00Z"),
    "too many slots": _set(["schedule", "as_of"], "2031-12-31T00:00:00Z"),
    "unknown detector": _set(["fixes", 0, "detector"], "RR-S9"),
    "detector lookalike": _set(["fixes", 0, "detector"], "tap-to-call-v1​"),
    "wrong key for tap": _set(["fixes", 0, "key"], "abandoned_cart_coverage"),
    "key nfkc variant": _set(["fixes", 0, "key"], "tel_ｍissing"),
    "fix id bool": _set(["fixes", 0, "fix_id"], True),
    "duplicate fix id": _set(["fixes", 1, "fix_id"], "fix-tap"),
    "duplicate leak": lambda r: r["fixes"].append(fix("fix-two")),
    "fix extra field": _set(["fixes", 0, "note"], "x"),
    "fixes not list": _set(["fixes"], {"a": 1}),
    "consent bad detector": lambda r: r["consents"].append(
        {"business_id": BIZ, "detector": p4.TAP, "granted_at": S1, "revoked_at": None}),
    "consent revoked before grant": lambda r: r["consents"].append(
        {"business_id": BIZ, "detector": "RR-S1", "granted_at": S2, "revoked_at": S1}),
    "run slot not planned": _set(["runs", 0, "slot"], "2026-02-02T09:00:00Z"),
    "run before slot": _set(["runs", 0, "run_at"], "2026-02-01T08:59:59Z"),
    "run in next month": _set(["runs", 0, "run_at"], S2),
    "two runs one slot": lambda r: r["runs"].append(copy.deepcopy(r["runs"][0])),
    "data dict not list": _set(["runs", 0, "data"], {BIZ: {}}),
    "duplicate entry": lambda r: r["runs"][0]["data"].append(copy.deepcopy(r["runs"][0]["data"][0])),
    "contact detector in data": _set(["runs", 0, "data", 0, "detector"], "RR-S1"),
    "error not in list": _set(["runs", 0, "data", 0, "payload"], {"error": "timeout"}),
    "payload two keys": _set(["runs", 0, "data", 0, "payload"], {"error": "rate_limited", "attempts": []}),
    "orders on tap": _set(["runs", 0, "data", 0, "payload"], {"orders": []}),
    "no attempts": _set(["runs", 0, "data", 0, "payload"], {"attempts": []}),
    "four attempts": _set(["runs", 0, "data", 0, "payload"], {"attempts": [pages()] * 4}),
    "page px bool": _set(["runs", 0, "data", 0, "payload", "attempts", 0, "360x800", "call_button_px"], True),
    "page px float": _set(["runs", 0, "data", 0, "payload", "attempts", 0, "360x800", "call_button_px"], 44.0),
    "order placed after run": _set(["runs", 0, "data", 1, "payload", "orders", 0, "placed_at"],
                                   "2026-02-01T09:00:01Z"),
    "order recovered as int": _set(["runs", 0, "data", 1, "payload", "orders", 0, "recovery_attempted"], 1),
    "order price float": _set(["runs", 0, "data", 1, "payload", "orders", 0, "line_items", 0, "unit_price_usd"],
                              20.0),
    "order quantity str": _set(["runs", 0, "data", 1, "payload", "orders", 0, "line_items", 0, "quantity"], "1"),
    "order status lookalike": _set(["runs", 0, "data", 1, "payload", "orders", 0, "status"], "abandoned_cаrt"),
    "order extra field": _set(["runs", 0, "data", 1, "payload", "orders", 0, "discounts"], []),
    "order zero price": _set(["runs", 0, "data", 1, "payload", "orders", 0, "line_items", 0, "unit_price_usd"],
                             "0.00"),
    "duplicate order id": lambda r: r["runs"][0]["data"][1]["payload"]["orders"].append(
        order("orda", "2026-01-21T00:00:00Z")),
    "lone surrogate": _set(["fixes", 0, "business_id"], "svc-\ud800"),
    "deep nesting": _set(["runs", 0, "data", 0, "payload", "attempts", 0], [[[[[[[[[]]]]]]]]]),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_malformed_input_raises_value_error(name):
    if BAD[name] is None:
        for value in (None, [], "x", 1):
            with pytest.raises(ValueError):
                p4.monitor(value)
        return
    _bad(BAD[name])


def test_the_valid_base_request_passes():
    _ = p4.monitor(req(fixes=[fix(), fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)],
                       runs=[run(S1, [entry(BIZ, p4.TAP, {"attempts": [pages()]}),
                                      entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})])]))


def test_hostile_mutations_raise_only_value_error():
    """Replace every leaf of a real timeline, one at a time, with hostile values: only ValueError may escape."""
    t = next(t for t in _pool().generate("dev-b")[0] if len(t["runs"]) >= 5)
    base = {f: t[f] for f in REQUEST_FIELDS}
    hostile = [None, True, 0, -1, 10 ** 30, 1.5, float("nan"), "", "\u0000", "x" * 300, [], {}, [[]], {"a": {}}]
    leaves = []

    def walk(obj, path):
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, path + [k])
        elif isinstance(obj, list):
            for i, v in enumerate(obj[:2]):
                walk(v, path + [i])
        else:
            leaves.append(path)
    walk(base, [])
    tried = 0
    for path in leaves[::3]:
        for h in hostile:
            r = copy.deepcopy(base)
            obj = r
            for p in path[:-1]:
                obj = obj[p]
            obj[path[-1]] = h
            try:
                p4.monitor(r)
            except ValueError:
                pass
            tried += 1
    assert tried > 300


# ---------------------------------------------------------------- what the module may import and call
def test_imports_are_stdlib_and_the_replayed_detectors_only():
    tree = ast.parse(MODULE.read_text())
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module)
    assert mods == {"__future__", "re", "dataclasses", "datetime", "typing", "agents", "zbm_schema"}
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "agents"
             for a in n.names}
    assert names == {"abandoned_cart_coverage", "tap_to_call"}        # never RR-P1 (fix verifier)


def test_no_clock_randomness_or_network():
    """No clock read: no call or attribute named like a clock; the imports test already bars random and network."""
    tree = ast.parse(MODULE.read_text())
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not ({"now", "utcnow", "today", "time", "monotonic", "perf_counter"} & (attrs | names))
    assert not ({"open", "eval", "exec", "__import__"} & names)
