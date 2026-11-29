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
    if any(x.fix_id == fid for x in rep.pending):
        return "pending"
    u = [x.reason for x in rep.unchecked if x.fix_id == fid]
    if u:
        return "unchecked:" + u[0]
    if fid in rep.superseded:
        return "superseded"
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
            want_rec = {x["fix_id"] for x in w["recurred"]}
            want_unc = {x["fix_id"] for x in w["unchecked"]}
            got_rec = {a.subject for a in g.alerts if a.kind == "recurrence"}
            got_unc = {a.subject for a in g.alerts if a.kind == "unchecked"}
            stats["recurrence_checks"] += len(g.still_fixed) + len(g.recurred) + len(g.pending)
            stats["false_recurrence_alerts"] += len(got_rec - want_rec)
            stats["missed_recurrence_alerts"] += len(want_rec - got_rec)
            stats["false_unchecked_alerts"] += len(got_unc - want_unc)
            stats["missed_unchecked_alerts"] += len(want_unc - got_unc)
            assert not ({p.fix_id for p in g.pending} & (got_rec | got_unc))      # pending never alerts
        stats["recurrence_alerts"] += result.recurrence_alerts
        stats["unchecked_alerts"] += result.unchecked_alerts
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
    # bar: false RECURRENCE alerts <= 2% of the recurrence checks (unchecked alerts are counted on their own)
    assert s["missed_recurrence_alerts"] == 0 and s["false_recurrence_alerts"] <= 0.02 * s["recurrence_checks"], s
    assert s["false_recurrence_alerts"] == 0, s
    assert s["false_unchecked_alerts"] == 0 and s["missed_unchecked_alerts"] == 0, s
    assert s["recurrence_alerts"] > 80 and s["unchecked_alerts"] > 80, s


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


def test_phone_family_recurs_together():
    """image_only_phone, tel_missing and tel_broken are one family: any of them back is a recurrence of any."""
    image = pages(**{"390x844": page(phone_display="image", tel_link="ok")})
    rep_ = report(req(runs=[tap_run(S1, image)]))
    assert rep_.recurred == (p4.Recurrence("fix-tap", ("390x844",)),) and rep_.newly_found == ()
    broken = pages(**{"360x800": page(tel_link="malformed")})
    assert status_of(report(req(fixes=[fix(key="image_only_phone")], runs=[tap_run(S1, broken)])), "fix-tap") == \
        "recurred"
    popup = report(req(fixes=[fix(key="popup_covers_call")], runs=[tap_run(S1, image)]))
    assert status_of(popup, "fix-tap") == "still_fixed"              # other families are not this fix's leak
    assert [(f.key, f.known_fix_id) for f in popup.newly_found] == [("image_only_phone", None)]


def test_families_are_read_off_the_detector():
    assert {c for fam in p4.FAMILIES for c in fam} == set(tap_to_call.FAULTS)
    assert p4.FAMILY["tel_missing"] == p4.FAMILY["image_only_phone"] == p4.FAMILY["tel_broken"]
    assert p4.FAMILY["popup_covers_call"] != p4.FAMILY["tap_target_small"] != p4.FAMILY["tel_missing"]


def test_extra_viewport_needs_review_is_unchecked():
    extra_down = pages(**{"412x915": None})
    assert tap_to_call.detect(extra_down, business_id=BIZ).one_tap_call == "needs_review"
    assert status_of(report(req(runs=[tap_run(S1, extra_down)])), "fix-tap") == "unchecked:not_fully_rendered"
    extra_ok = pages(**{"412x915": page()})
    assert status_of(report(req(runs=[tap_run(S1, extra_ok)])), "fix-tap") == "still_fixed"


def test_image_phone_on_an_extra_viewport_is_a_recurrence_of_a_tel_fix():
    extra_image = pages(**{"412x915": page(phone_display="image")})
    assert report(req(runs=[tap_run(S1, extra_image)])).recurred == (p4.Recurrence("fix-tap", ("412x915",)),)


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


def test_each_cart_is_judged_once_per_fix():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    leak = order("ordleak", "2026-01-20T00:00:00Z", recovered=False)
    good = order("orda", "2026-01-21T00:00:00Z")
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [leak, good]})]),
                                run(S2, [entry(SHOP, p4.CART, {"orders": [leak, good, order("ordb", "2026-02-20T00:00:00Z")]})])])
    reps = p4.monitor(r).reports
    assert reps[0].recurred == (p4.Recurrence("fix-cart", ("ordleak",)),)
    assert status_of(reps[1], "fix-cart") == "still_fixed"           # the same cart is not alerted twice


# ---------------------------------------------------------------- AEGIS round 1 High: carts keyed by order
def test_rate_limited_month_then_carried_leak_is_flagged():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    leak = order("ordleak", "2026-02-10T00:00:00Z", recovered=False)    # placed while the read was failing
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S2, [entry(SHOP, p4.CART, {"error": "rate_limited"})]),
                                run(S3_, [entry(SHOP, p4.CART, {"orders": [leak, order("ordb", "2026-03-20T00:00:00Z")]})])])
    reps = p4.monitor(r).reports
    assert status_of(reps[1], "fix-cart") == "unchecked:rate_limited"
    assert reps[2].recurred == (p4.Recurrence("fix-cart", ("ordleak",)),)


def test_late_synced_cart_is_flagged():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    late = order("ordlate", "2026-01-25T00:00:00Z", recovered=False)    # before the first read, handed over later
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S2, [entry(SHOP, p4.CART, {"orders": [late]})])])
    assert p4.monitor(r).reports[1].recurred == (p4.Recurrence("fix-cart", ("ordlate",)),)


def test_fix_verified_long_before_the_first_run():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY, verified="2025-09-01T00:00:00Z")
    old_leak = order("ordold", "2025-10-15T00:00:00Z", recovered=False)  # post-fix, months before the first run
    rep_ = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [old_leak]})])]))
    assert rep_.recurred == (p4.Recurrence("fix-cart", ("ordold",)),)


# ---------------------------------------------------------------- recovery grace (UNVERIFIED value)
def test_recovery_grace_is_a_named_24h_constant():
    assert p4.RECOVERY_GRACE == timedelta(hours=24)
    assert "UNVERIFIED" in MODULE.read_text().split("RECOVERY_GRACE = ")[0].rsplit("\n\n", 1)[-1]


def _grace_case(placed, later_recovered):
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    young = order("ordyoung", placed, recovered=False)
    runs = [run(S1, [entry(SHOP, p4.CART, {"orders": [young]})])]
    if later_recovered is not None:
        runs.append(run(S2, [entry(SHOP, p4.CART, {"orders": [dict(young, recovery_attempted=later_recovered)]})]))
    return p4.monitor(req(fixes=[cart], runs=runs)).reports


def test_cart_inside_the_grace_is_pending_without_an_alert():
    reps = _grace_case("2026-01-31T09:00:01Z", None)                 # 1 s inside the grace before S1
    assert reps[0].pending == (p4.Pending("fix-cart", ("ordyoung",)),)
    assert not [a for a in reps[0].alerts if a.subject == "fix-cart"]
    assert status_of(_grace_case("2026-01-31T09:00:01Z", True)[1], "fix-cart") == "still_fixed"
    assert status_of(_grace_case("2026-01-31T09:00:01Z", False)[1], "fix-cart") == "recurred"


def test_cart_exactly_on_the_grace_line_is_judged():
    assert status_of(_grace_case("2026-01-31T09:00:00Z", None)[0], "fix-cart") == "recurred"


def test_zero_value_recovered_cart_is_not_evidence():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    zero = order("ordzero", "2026-01-20T00:00:00Z", recovered=True, items=0)
    rep_ = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [zero]})])]))
    assert status_of(rep_, "fix-cart") == "unchecked:no_evidence"


@pytest.mark.parametrize("status", ["Abandoned_Cart", "abandoned-cart", "ABANDONED_CART", "checkout_open"])
def test_status_is_matched_exactly(status):
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    odd = dict(order("ordodd", "2026-01-20T00:00:00Z", recovered=False), status=status)
    good = order("orda", "2026-01-21T00:00:00Z")
    rep_ = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [odd, good]})])]))
    assert status_of(rep_, "fix-cart") == "unchecked:unknown_order_status"
    assert rep_.unscanned == (p4.Unscanned(SHOP, p4.CART, "unknown_order_status"),)
    unfixed = report(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [odd]})])]))
    assert unfixed.newly_found == () and unfixed.unscanned == (p4.Unscanned(SHOP, p4.CART, "unknown_order_status"),)


# ---------------------------------------------------------------- refix: the newer fix supersedes a recurred one
def _refix(second_verified, back_in_first=True):
    a = fix("fix-a", key="tel_missing")
    b = fix("fix-b", key="tel_missing", verified=second_verified)
    first = pages(**{"360x800": page(tel_link="missing")}) if back_in_first else pages()
    return req(fixes=[a, b], runs=[tap_run(S1, first), tap_run(S2), tap_run(S3_)])


def test_newer_fix_supersedes_one_that_recurred():
    reps = p4.monitor(_refix("2026-02-10T00:00:00Z")).reports
    assert status_of(reps[0], "fix-a") == "recurred" and "fix-b" in reps[0].not_yet_due
    assert reps[1].superseded == ("fix-a",) and status_of(reps[1], "fix-b") == "still_fixed"
    assert not [a for a in reps[1].alerts if a.subject == "fix-a"]


@pytest.mark.parametrize("verified,back", [("2026-01-20T00:00:00Z", True),     # newer fix before the recurrence
                                           ("2026-02-10T00:00:00Z", False)])  # the older never recurred
def test_two_live_unrecurred_fixes_for_one_leak_are_refused(verified, back):
    with pytest.raises(ValueError):
        p4.monitor(_refix(verified, back))


def test_alert_counts_are_separate():
    r = req(fixes=[fix(), fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)],
            runs=[tap_run(S1, pages(**{"360x800": page(tel_link="missing")}))], as_of="2026-02-15T00:00:00Z")
    res = p4.monitor(r)
    assert (res.recurrence_alerts, res.unchecked_alerts) == (1, 1)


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
    assert src.index('"no_consent"') < src.index('"detector_unavailable"', src.index("for fix in live:"))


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
