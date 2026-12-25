"""RR-P4 recurrence monitor: certification on the RR-P4 timelines (DEV seeds), must-nevers, the traps, validation and
hostile input. The key is the generator's planted answer; this test never imports the pool's oracle, and the agent is
given only the request fields a real run would see (never the timeline id, the fixture label or the answer row)."""

import ast
import copy
import dataclasses
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import get_args

import pytest

from agents import recurrence_monitor as p4
from agents import form_reply_tester as ft
from agents import review_health as rh
from agents import tap_to_call
from store_connector.shopify_models import FinancialStatus
from store_connector.translate import translate

from _store_fakes import audit_nodes
from _store_fakes import order as shop_order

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
            got_unc = {a.subject for a in g.alerts if a.kind in ("unchecked", "needs_review")}
            assert {a.subject for a in g.alerts if a.kind == "needs_review"} == {x["fix_id"] for x in w["needs_review"]}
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
    assert reps[2].recurred == (p4.Recurrence("fix-cart", ("shopify:ordleak",)),)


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
                                run(S2, [entry(SHOP, p4.CART, {
                                    "orders": [leak, good, order("ordb", "2026-02-20T00:00:00Z")]})])])
    reps = p4.monitor(r).reports
    assert reps[0].recurred == (p4.Recurrence("fix-cart", ("shopify:ordleak",)),)
    assert status_of(reps[1], "fix-cart") == "still_fixed"           # the same cart is not alerted twice


# ---------------------------------------------------------------- AEGIS round 1 High: carts keyed by order
def test_rate_limited_month_then_carried_leak_is_flagged():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    leak = order("ordleak", "2026-02-10T00:00:00Z", recovered=False)    # placed while the read was failing
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S2, [entry(SHOP, p4.CART, {"error": "rate_limited"})]),
                                run(S3_, [entry(SHOP, p4.CART, {
                                    "orders": [leak, order("ordb", "2026-03-20T00:00:00Z")]})])])
    reps = p4.monitor(r).reports
    assert status_of(reps[1], "fix-cart") == "unchecked:rate_limited"
    assert reps[2].recurred == (p4.Recurrence("fix-cart", ("shopify:ordleak",)),)


def test_late_synced_cart_is_flagged():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    late = order("ordlate", "2026-01-25T00:00:00Z", recovered=False)    # before the first read, handed over later
    r = req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [order("orda", "2026-01-20T00:00:00Z")]})]),
                                run(S2, [entry(SHOP, p4.CART, {"orders": [late]})])])
    assert p4.monitor(r).reports[1].recurred == (p4.Recurrence("fix-cart", ("shopify:ordlate",)),)


def test_fix_verified_long_before_the_first_run():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY, verified="2025-09-01T00:00:00Z")
    old_leak = order("ordold", "2025-10-15T00:00:00Z", recovered=False)  # post-fix, months before the first run
    rep_ = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [old_leak]})])]))
    assert rep_.recurred == (p4.Recurrence("fix-cart", ("shopify:ordold",)),)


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
    assert reps[0].pending == (p4.Pending("fix-cart", ("shopify:ordyoung",)),)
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


def test_rr_s2_fix_with_consent_is_unchecked_detector_unavailable():
    f, c = _contact(det="RR-S2")
    f["key"] = "ah_no_answer"
    rep = report(req(fixes=[f], consents=c, runs=[run(S1, [])]))
    assert status_of(rep, "fix-form") == "unchecked:detector_unavailable"
    assert p4.monitor(req(fixes=[f], consents=c, runs=[run(S1, [])])).detector_calls == 0
    assert p4.NOT_REPLAYED == ("RR-S2", "RR-S6")


def test_rr_s1_fix_with_consent_and_no_data_is_missing_data():
    f, c = _contact()
    assert status_of(report(req(fixes=[f], consents=c, runs=[run(S1, [])])), "fix-form") == "unchecked:missing_data"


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
        (BIZ, "tap_target_small", ("390x844",), None), (SHOP, p4.CART_KEY, ("shopify:ordx",), None)]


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
    "unreplayed detector in data": _set(["runs", 0, "data", 0, "detector"], "RR-S2"),
    "rr-s6 in data": _set(["runs", 0, "data", 0, "detector"], "RR-S6"),
    "platform not a slug": _set(["runs", 0, "data", 1, "payload", "orders", 0, "source_platform"], "Shopify"),
    "platform lookalike": _set(["runs", 0, "data", 1, "payload", "orders", 0, "source_platform"], "shopifу"),
    "attempts on cart": _set(["runs", 0, "data", 1, "payload"], {"attempts": [pages()]}),
    "wrong key for rr-s1": _set(["fixes", 0], fix(det="RR-S1", key="gbp_missing_field")),
    "wrong key for rr-s5": _set(["fixes", 0], fix(det="RR-S5", key="Review_slow_reply")),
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
    assert names == {"abandoned_cart_coverage", "form_reply_tester", "gbp_completeness", "review_health",
                     "tap_to_call"}                                   # never RR-P1 (fix verifier)


def test_no_clock_randomness_or_network():
    """No clock read: no call or attribute named like a clock; the imports test already bars random and network."""
    tree = ast.parse(MODULE.read_text())
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not ({"now", "utcnow", "today", "time", "monotonic", "perf_counter"} & (attrs | names))
    assert not ({"open", "eval", "exec", "__import__"} & names)


# ================================================================ AEGIS round 2

def test_aegis_r2_high_unknown_status_is_never_consumed():
    """Copy of the round 2 repro (rt-inquisitor/unknown_status_consumed.py), its evidence check updated to the
    qualified cart evidence ("shopify:leak"); the original is not edited. Before the fix every case was a hit."""
    C, SHOP_ = "client-0123456789abcdef", "svc-bbbbbbbbbbbbbbbb"
    S = ["2026-02-01T09:00:00Z", "2026-03-01T09:00:00Z", "2026-04-01T09:00:00Z"]

    def order_(oid, placed, rec, status="abandoned_cart"):
        return {"order_id": oid, "customer_id": "cus-" + oid, "placed_at": placed, "status": status,
                "source_platform": "shopify", "recovery_attempted": rec,
                "line_items": [{"sku": "sku-a", "unit_price_usd": "20.00", "quantity": 1}]}
    fix_ = {"fix_id": "fix-cart", "business_id": SHOP_, "detector": p4.CART, "key": p4.CART_KEY,
            "verified_at": "2026-01-02T00:00:00Z"}

    def run_(i, orders):
        return {"slot": S[i], "run_at": S[i], "data": [{"business_id": SHOP_, "detector": p4.CART,
                                                       "payload": {"orders": orders}}]}
    hits = 0
    for unk in ("pending", "Abandoned_Cart"):
        res = p4.monitor({"client_id": C, "schedule": {"first_run": S[0], "as_of": "2026-04-15T00:00:00Z"},
                          "fixes": [fix_], "consents": [], "runs": [
            run_(0, [order_("ok1", "2026-01-20T00:00:00Z", True), order_("leak", "2026-01-25T00:00:00Z", False, unk)]),
            run_(1, [order_("leak", "2026-01-25T00:00:00Z", False), order_("ok2", "2026-02-11T00:00:00Z", True)]),
            run_(2, [order_("leak", "2026-01-25T00:00:00Z", False), order_("ok3", "2026-03-11T00:00:00Z", True)])]})
        seen = sum("shopify:leak" in r.evidence for rep in res.reports for r in rep.recurred) + \
            sum("shopify:leak" in f.evidence for rep in res.reports for f in rep.newly_found)
        still = [i for i, rep in enumerate(res.reports) if "fix-cart" in rep.still_fixed]
        if seen == 0 and still and res.recurrence_alerts == 0:
            hits += 1
        # the ruling, stated directly: unchecked at the unknown read, judged normally at the next read
        assert status_of(res.reports[0], "fix-cart") == "unchecked:unknown_order_status"
        assert res.reports[1].recurred == (p4.Recurrence("fix-cart", ("shopify:leak",)),)
        assert status_of(res.reports[2], "fix-cart") == "still_fixed" and res.recurrence_alerts == 1
    assert hits == 0


def test_unknown_status_cart_is_rejudged_by_the_scan_too():
    odd = order("ordodd", "2026-01-20T00:00:00Z", recovered=False, status="Abandoned_Cart")
    known = dict(odd, status="abandoned_cart")
    reps = p4.monitor(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [odd]})]),
                                          run(S2, [entry(SHOP, p4.CART, {"orders": [known]})])])).reports
    assert reps[0].unscanned == (p4.Unscanned(SHOP, p4.CART, "unknown_order_status"),) and reps[0].newly_found == ()
    assert [(f.key, f.evidence) for f in reps[1].newly_found] == [(p4.CART_KEY, ("shopify:ordodd",))]


def test_unknown_status_stays_unchecked_while_it_stays_unknown():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    odd = order("ordodd", "2026-01-20T00:00:00Z", recovered=False, status="checkout_open")
    reps = p4.monitor(req(fixes=[cart], runs=[run(s, [entry(SHOP, p4.CART, {"orders": [odd]})])
                                              for s in (S1, S2, S3_)])).reports
    assert [status_of(r, "fix-cart") for r in reps] == ["unchecked:unknown_order_status"] * 3


# ---------------------------------------------------------------- ruling 2: the ledger key carries the platform
def test_one_order_id_from_two_platforms_is_two_orders():
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    mine = order("ordsame", "2026-01-20T00:00:00Z")
    theirs = dict(order("ordsame", "2026-01-21T00:00:00Z", recovered=False), source_platform="amazon")
    reps = p4.monitor(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [mine, theirs]})]),
                                              run(S2, [entry(SHOP, p4.CART, {"orders": [mine, theirs]})])])).reports
    assert reps[0].recurred == (p4.Recurrence("fix-cart", ("amazon:ordsame",)),)
    assert status_of(reps[1], "fix-cart") == "unchecked:no_evidence"   # both judged once: nothing new to read
    scan = report(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [mine, theirs]})])]))
    assert [(f.key, f.evidence) for f in scan.newly_found] == [(p4.CART_KEY, ("amazon:ordsame",))]


def test_the_cart_detector_reads_one_platform_per_call():
    mine = order("ordsame", "2026-01-20T00:00:00Z", recovered=False)
    theirs = dict(order("ordsame", "2026-01-21T00:00:00Z"), source_platform="amazon")
    res = p4.monitor(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [mine, theirs]})])]))
    assert res.detector_calls == 2
    assert [f.evidence for f in res.reports[0].newly_found] == [("shopify:ordsame",)]   # not amazon's recovered one


def test_a_repeat_within_one_platform_is_refused():
    with pytest.raises(ValueError, match="twice for shopify"):
        p4.monitor(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [
            order("ordsame", "2026-01-20T00:00:00Z"), order("ordsame", "2026-01-21T00:00:00Z")]})])]))


def test_ledgers_are_kept_per_business():
    """The same (platform, order id) at two stores is two orders: judging one never consumes the other."""
    a, b = fix("fix-a", SHOP, p4.CART, p4.CART_KEY), fix("fix-b", BIZ, p4.CART, p4.CART_KEY)
    leak = order("ordsame", "2026-01-20T00:00:00Z", recovered=False)
    rep = report(req(fixes=[a, b], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [leak]}),
                                                  entry(BIZ, p4.CART, {"orders": [leak]})])]))
    assert [r.fix_id for r in rep.recurred] == ["fix-a", "fix-b"]


# ---------------------------------------------------------------- ruling 3: leak identity is the family
def _family_refix(second_key, second_verified="2026-02-10T00:00:00Z", back_in_first=True):
    a = fix("fix-a", key="tel_missing")
    b = fix("fix-b", key=second_key, verified=second_verified)
    first = pages(**{"360x800": page(tel_link="malformed")}) if back_in_first else pages()
    again = pages(**{"390x844": page(tel_link="missing")})
    return req(fixes=[a, b], runs=[tap_run(S1, first), tap_run(S2, again), tap_run(S3_)])


def test_refix_under_another_class_of_the_family_supersedes_and_alerts_once():
    reps = p4.monitor(_family_refix("tel_broken")).reports
    assert status_of(reps[0], "fix-a") == "recurred"
    assert reps[1].superseded == ("fix-a",) and reps[2].superseded == ("fix-a",)
    assert [a.subject for a in reps[1].alerts if a.kind == "recurrence"] == ["fix-b"]   # one alert, not two
    assert status_of(reps[2], "fix-b") == "still_fixed"


def test_two_live_unrecurred_fixes_in_one_family_are_refused():
    with pytest.raises(ValueError, match="both live for one leak"):
        p4.monitor(_family_refix("image_only_phone", back_in_first=False))
    with pytest.raises(ValueError, match="both live for one leak"):
        p4.monitor(_family_refix("tel_broken", second_verified="2026-01-20T00:00:00Z"))


def test_fixes_of_different_families_or_businesses_are_both_live():
    a, b = fix("fix-a", key="tel_missing"), fix("fix-b", key="popup_covers_call")
    c = fix("fix-c", bid=SHOP, key="tel_broken")
    r = req(fixes=[a, b, c], runs=[run(S1, [entry(BIZ, p4.TAP, {"attempts": [pages()]}),
                                           entry(SHOP, p4.TAP, {"attempts": [pages()]})])])
    assert report(r).still_fixed == ("fix-a", "fix-b", "fix-c")


def test_family_of_each_detector():
    assert p4.family(p4.TAP, "tel_broken") == p4.family(p4.TAP, "image_only_phone")
    assert p4.family(p4.GBP, "gbp_missing_field") == p4.family(p4.GBP, "gbp_empty_field")
    assert p4.family(p4.GBP, "gbp_wrong_phone") != p4.family(p4.GBP, "gbp_wrong_hours")
    assert p4.family("RR-S2", "ah_no_answer") == ("ah_no_answer",)
    for det, fams in p4.DETECTOR_FAMILIES.items():
        assert sorted(c for fam in fams for c in fam) == sorted(p4.CLASSES[det]), det


# ---------------------------------------------------------------- ruling 4: the surviving mutants
def test_scan_leaves_a_cart_inside_the_grace_for_the_next_read():
    """Kills 'scan ignores grace' (docstring: the scan uses the same pending rule)."""
    young = order("ordyoung", "2026-02-01T08:00:00Z", recovered=False)     # 1 h before the read
    reps = p4.monitor(req(fixes=[], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": [young]})]),
                                          run(S2, [entry(SHOP, p4.CART, {"orders": [young]})])])).reports
    assert reps[0].newly_found == () and reps[0].alerts == ()
    assert [f.evidence for f in reps[1].newly_found] == [("shopify:ordyoung",)]
    recovered = p4.monitor(req(fixes=[], runs=[
        run(S1, [entry(SHOP, p4.CART, {"orders": [young]})]),
        run(S2, [entry(SHOP, p4.CART, {"orders": [dict(young, recovery_attempted=True)]})])])).reports
    assert recovered[0].newly_found == () and recovered[1].newly_found == ()


def test_supersede_boundary_a_recurrence_exactly_at_the_refix_counts():
    """Kills 'back > verified_at' -> '>=': the newer fix verified at the very run that saw the leak back."""
    a = fix("fix-a", key="tel_missing")
    b = fix("fix-b", key="tel_missing", verified=S1)
    r = req(fixes=[a, b], runs=[tap_run(S1, pages(**{"360x800": page(tel_link="missing")})), tap_run(S2)])
    reps = p4.monitor(r).reports
    assert reps[0].recurred[0].fix_id == "fix-a" and reps[0].detected_at == S1
    assert reps[1].superseded == ("fix-a",) and status_of(reps[1], "fix-b") == "still_fixed"
    one_second_late = req(fixes=[a, b], runs=[tap_run(S1, pages(**{"360x800": page(tel_link="missing")}),
                                                      run_at="2026-02-01T09:00:01Z"), tap_run(S2)])
    with pytest.raises(ValueError):
        p4.monitor(one_second_late)


# ---------------------------------------------------------------- ruling 5: live wiring stays OFF
def test_connector_statuses_are_not_known_statuses():
    """No word the store connector hands over as an order's status is one this monitor knows, so a live read is
    unchecked, never judged as recovered or as a leak, until a connector-status mapping exists. The words are those the
    translator really gives: one order in each payment state of Shopify, and each paid with a gift card too."""
    states = get_args(FinancialStatus)
    assert {"PAID", "PARTIALLY_PAID", "PENDING", "AUTHORIZED", "REFUNDED"} <= set(states)
    nodes = audit_nodes([shop_order(n, status=s, extra={"paymentGatewayNames": names}) for n, (s, names) in enumerate(
        (s, names) for s in states for names in (["shopify_payments"], ["gift_card"]))])
    emitted = {o.status for gift_cards in (False, True) for o in translate(nodes, gift_cards=gift_cards)[0]}
    assert emitted == {"paid", "partially_paid", "paid_with_stored_value"} and not emitted & set(p4.KNOWN_STATUSES)
    cart = fix("fix-cart", SHOP, p4.CART, p4.CART_KEY)
    for recovered in (True, False):
        for word in sorted(emitted):
            live = [dict(order("ordlive", "2026-01-20T00:00:00Z", recovered=recovered), status=word)]
            rep = report(req(fixes=[cart], runs=[run(S1, [entry(SHOP, p4.CART, {"orders": live})])]))
            assert status_of(rep, "fix-cart") == "unchecked:unknown_order_status", word
            assert not rep.recurred and not rep.newly_found and not rep.still_fixed


# ================================================================ replay of RR-S1, RR-S4 and RR-S5
EPOCH_S1 = 1769936400                       # S1 as epoch seconds
FT_NOW = EPOCH_S1 - 5 * 86400               # the harness planned the form test five days before the read


def ft_business(leads=None, consent=True, bid=BIZ, planned=FT_NOW):
    c = {"form_test": consent, "window_local": ["09:00", "17:00"], "max_tests_per_type": 3,
         "recorded_at": planned - 10}
    return {"business_id": bid, "website": {"domain": "acme-fixture.test", "forms": [
        {"form_id": "contact", "page": "/contact", "builder": "wix", "steps": 1, "honeypot_field": False,
         "fields": ["name", "phone", "email", "message"]}]}, "consent": c, "lead_log": leads or []}


def ft_payload(b=None, planned=FT_NOW, **obs_kw):
    b = ft_business(planned=planned) if b is None else b
    t = ft.plan_tests(b, now=planned, local_time="10:00", tests_already_sent=0)
    observations = []
    if t.refusal is None:
        t0 = planned + 5
        o = {"test_id": t.submissions[0].test_id, "submitted_at": t0, "steps_completed": 1, "js_error": False,
             "captcha": "passed", "http_status": 200, "delivery": "inbox",
             "replies": [{"at": t0 + 600, "channel": "email", "human": True}], "watch_ended_at": t0 + 72 * 3600}
        o.update(obs_kw)
        observations = [o]
    return {"form_test": {"business": b, "now": planned, "local_time": "10:00", "tests_already_sent": 0,
                          "observations": observations}}


FORM_CONSENT = [{"business_id": BIZ, "detector": "RR-S1", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None}]


def form_case(payload, key="form_dead_endpoint", consents=FORM_CONSENT, forms=("contact",)):
    f = fix("fix-form", BIZ, "RR-S1", key)
    if forms is not None:
        f["forms"] = list(forms)
    return p4.monitor(req(fixes=[f], consents=consents, runs=[run(S1, [entry(BIZ, "RR-S1", payload)])],
                          as_of="2026-02-15T00:00:00Z"))


def test_rr_s1_replay_recurrence_still_fixed_and_newly_found():
    back = form_case(ft_payload(http_status=500, delivery=None))
    assert back.reports[0].recurred == (p4.Recurrence("fix-form", ("contact",)),) and back.detector_calls == 2
    clean = form_case(ft_payload())
    assert status_of(clean.reports[0], "fix-form") == "still_fixed" and clean.reports[0].newly_found == ()
    spam = form_case(ft_payload(delivery="spam_folder")).reports[0]
    assert status_of(spam, "fix-form") == "still_fixed"
    assert [(f.key, f.evidence) for f in spam.newly_found] == [("form_mail_to_spam", ("contact",))]


def test_rr_s1_needs_a_person_is_not_measured_and_a_refused_plan_is_refused():
    busy = form_case(ft_payload(http_status=429, delivery=None)).reports[0]
    assert status_of(busy, "fix-form") == "unchecked:not_measured"
    lost = ft_business(leads=[{"lead_id": "svc-1-L001", "day": 3, "channel": "form", "outcome": "no_reply"}])
    assert status_of(form_case(ft_payload(lost)).reports[0], "fix-form") == "unchecked:not_measured"
    refused = form_case(ft_payload(ft_business(consent=False))).reports[0]
    assert status_of(refused, "fix-form") == "unchecked:detector_refused"
    assert refused.unscanned == (p4.Unscanned(BIZ, "RR-S1", "detector_refused"),)


def test_rr_s1_is_never_run_without_the_monitor_consent():
    revoked = [dict(FORM_CONSENT[0], revoked_at="2026-01-15T00:00:00Z")]
    res = form_case(ft_payload(http_status=500, delivery=None), consents=revoked)
    assert status_of(res.reports[0], "fix-form") == "unchecked:no_consent" and res.detector_calls == 0
    assert res.reports[0].unscanned == (p4.Unscanned(BIZ, "RR-S1", "no_consent"),)
    dead = ft_payload(http_status=500, delivery=None)
    scan_only = p4.monitor(req(fixes=[], runs=[run(S1, [entry(BIZ, "RR-S1", dead)])], as_of="2026-02-15T00:00:00Z"))
    assert scan_only.detector_calls == 0 and scan_only.reports[0].newly_found == ()


@pytest.mark.parametrize("mutate", [
    lambda p: p["form_test"].update(now=True),
    lambda p: p["form_test"].pop("observations"),
    lambda p: p["form_test"]["observations"][0].update(submitted_at=FT_NOW - 100),   # before the plan: a KILL
])
def test_rr_s1_malformed_payload_raises_value_error(mutate):
    p = ft_payload()
    mutate(p)
    with pytest.raises(ValueError):
        form_case(p)


def test_rr_s1_test_planned_after_the_read_is_refused():
    """A form test RR-S1 itself would accept, but planned after the monitor's read: only the monitor refuses it."""
    # planned exactly at the read is allowed, but its submission and replies then postdate the read
    assert status_of(form_case(ft_payload(planned=EPOCH_S1)).reports[0], "fix-form") == "unchecked:evidence_after_run"
    with pytest.raises(ValueError, match="not after run_at"):
        form_case(ft_payload(planned=EPOCH_S1 + 1))


def test_rr_s1_test_of_another_business_is_refused():
    """A consistent RR-S1 test of SHOP handed over under BIZ: only the monitor's business check refuses it."""
    with pytest.raises(ValueError, match="RR-S1 business must be"):
        form_case(ft_payload(ft_business(bid=SHOP)))


HOURS4 = {"mon_fri": ["09:00", "17:00"], "sat": None, "sun": None}


def gbp_payload(**kw):
    listing = {"name": "Acme (Fixture)", "primary_category": "Plumber", "phone": "+12065550127",
               "website": "https://acme.test/", "hours": copy.deepcopy(HOURS4), "address": "1 Fixture Way",
               "service_area_only": False, "photos_count": 4, "booking_link": "https://acme.test/book",
               "description": "Fixture listing.", "attributes": ["online_appointments"], "services": ["repair"],
               "seasonal_hours": False}
    listing.update(kw)
    for k in [k for k, v in kw.items() if v is _DROP]:
        del listing[k]
    return {"profile": {"listing": listing, "client_record": {"main_phone": "+12065550127", "hours": HOURS4}}}


_DROP = object()


def gbp_case(payload, key="gbp_missing_field", extra_fixes=()):
    f = fix("fix-gbp", BIZ, p4.GBP, key)
    return report(req(fixes=[f, *extra_fixes], runs=[run(S1, [entry(BIZ, p4.GBP, payload)])],
                      as_of="2026-02-15T00:00:00Z"))


def test_rr_s4_replay_by_family():
    assert gbp_case(gbp_payload(description=None)).recurred == (p4.Recurrence("fix-gbp", ("description",)),)
    assert gbp_case(gbp_payload(description="")).recurred == (p4.Recurrence("fix-gbp", ("description",)),)
    assert status_of(gbp_case(gbp_payload()), "fix-gbp") == "still_fixed"
    wrong = gbp_case(gbp_payload(phone="+12065550199"))
    assert status_of(wrong, "fix-gbp") == "still_fixed"
    assert [(f.key, f.evidence) for f in wrong.newly_found] == [("gbp_wrong_phone", ("phone",))]
    assert gbp_case(gbp_payload(phone="+12065550199"), "gbp_wrong_phone").recurred == (
        p4.Recurrence("fix-gbp", ("phone",)),)


def test_rr_s4_unread_or_unjudged_fields_are_not_measured():
    assert status_of(gbp_case(gbp_payload(services=_DROP)), "fix-gbp") == "unchecked:not_measured"
    assert status_of(gbp_case(gbp_payload(name="​")), "fix-gbp") == "unchecked:not_measured"
    missing_phone = gbp_case(gbp_payload(phone=None), "gbp_wrong_phone")
    assert status_of(missing_phone, "fix-gbp") == "unchecked:not_measured"     # absent is not "not wrong"
    hours_ok = gbp_case(gbp_payload(services=_DROP), "gbp_wrong_hours")
    assert status_of(hours_ok, "fix-gbp") == "still_fixed"                     # services do not touch hours


def test_rr_s4_missing_then_empty_is_one_leak():
    newer = fix("fix-gbp2", BIZ, p4.GBP, "gbp_empty_field", verified="2026-02-10T00:00:00Z")
    r = req(fixes=[fix("fix-gbp", BIZ, p4.GBP, "gbp_missing_field"), newer],
            runs=[run(S1, [entry(BIZ, p4.GBP, gbp_payload(description=None))]),
                  run(S2, [entry(BIZ, p4.GBP, gbp_payload())])], as_of="2026-03-15T00:00:00Z")
    reps = p4.monitor(r).reports
    assert reps[1].superseded == ("fix-gbp",) and reps[1].still_fixed == ("fix-gbp2",)


def review(rid, days, stars=5, reply=1):
    return {"review_id": rid, "days_ago": days, "stars": stars, "owner_reply_after_days": reply}


def s5_case(reviews, key="review_slow_reply"):
    f = fix("fix-rev", BIZ, p4.REVIEWS, key)
    return report(req(fixes=[f], runs=[run(S1, [entry(BIZ, p4.REVIEWS, {"reviews": reviews})])],
                      as_of="2026-02-15T00:00:00Z"))


def test_rr_s5_replay():
    fast = [review(f"r{i}", 10 * i + 1) for i in range(6)]
    assert status_of(s5_case(fast), "fix-rev") == "still_fixed"
    slow = [review(f"r{i}", 10 * i + 1, reply=12) for i in range(6)]
    assert s5_case(slow).recurred == (p4.Recurrence("fix-rev", ("review_slow_reply",)),)
    none_replied = [review(f"r{i}", 10 * i + 1, reply=None) for i in range(6)]
    rep = s5_case(none_replied)
    assert status_of(rep, "fix-rev") == "unchecked:not_measured"
    assert ("review_low_reply_rate" in [f.key for f in rep.newly_found])
    assert status_of(s5_case([], "review_star_trend_down"), "fix-rev") == "unchecked:empty_read"
    assert status_of(s5_case(fast, "review_star_trend_down"), "fix-rev") == "unchecked:not_measured"  # one side only
    assert status_of(s5_case([], "review_recency_gap"), "fix-rev") == "recurred"


def test_rr_s5_unmeasured_map_matches_the_detector():
    assert set(p4.S5_UNMEASURED) == set(p4.review_detector.NOT_MEASURED_TEXT) - {"competitors_not_measured"}


@pytest.mark.parametrize("payload", [{"reviews": "x"}, {"reviews": [review("r1", -1)]}, {"profile": {}},
                                     {"orders": []}])
def test_rr_s4_s5_malformed_payload_raises_value_error(payload):
    det = p4.GBP if "profile" in payload else p4.REVIEWS
    with pytest.raises(ValueError):
        p4.monitor(req(fixes=[], runs=[run(S1, [entry(BIZ, det, payload)])], as_of="2026-02-15T00:00:00Z"))


# ================================================================ AEGIS round 3
R3_CASES = [("form_never_replied", {"delivery": "spam_folder"}),
            ("form_never_replied", {"delivery": "unmonitored_inbox"}),
            ("form_never_replied", {"js_error": True, "http_status": None, "delivery": None}),
            ("form_slow_reply", {"delivery": "spam_folder",
                                 "replies": [{"at": FT_NOW + 5 + 10 * 3600, "channel": "email", "human": True}]}),
            ("form_slow_reply", {"captcha": "loop", "http_status": None, "delivery": None})]


def _r3(key, **obs):
    """The round 3 repro's observation: a 96 h watch with no human reply, then the case's changes."""
    base = {"replies": [], "watch_ended_at": FT_NOW + 5 + 96 * 3600}
    base.update(obs)
    return form_case(ft_payload(**base), key=key)


def test_aegis_r3_high_masked_rr_s1_fix_is_never_still_fixed():
    """Copy of rt-inquisitor/s1_masked_still_fixed.py (round 3): before the fix every case read still fixed with no
    alert. Now 0 still fixed, and each case is recurred or unchecked with a needs_review alert."""
    masked = []
    for key, obs in R3_CASES:
        rep_ = _r3(key, **obs).reports[0]
        fix_alerts = [a for a in rep_.alerts if a.subject == "fix-form"]
        if "fix-form" in rep_.still_fixed and not fix_alerts:
            masked.append(key)
        assert "fix-form" not in rep_.still_fixed
        st = status_of(rep_, "fix-form")
        assert st == "recurred" or (st == "unchecked:masked_by_earlier_fault" and [a.kind for a in fix_alerts] ==
                                    ["needs_review"] and [n.fix_id for n in rep_.needs_review] == ["fix-form"])
    assert masked == []


def test_raw_reply_fault_on_an_accepted_submission_is_a_recurrence():
    # spam + no human reply in 96 h: the never-replied leak itself is in the observation
    assert _r3("form_never_replied", delivery="spam_folder").reports[0].recurred == (
        p4.Recurrence("fix-form", ("contact",)),)
    # wrong inbox + human reply after 10 h: a slow reply, judged on the raw observation
    late = [{"at": FT_NOW + 5 + 10 * 3600, "channel": "sms", "human": True}]
    assert status_of(_r3("form_slow_reply", delivery="unmonitored_inbox", replies=late).reports[0],
                     "fix-form") == "recurred"
    # an auto-reply is not a human reply; the 96 h watch still shows none
    auto = [{"at": FT_NOW + 60, "channel": "email", "human": False}]
    assert status_of(_r3("form_never_replied", delivery="spam_folder", replies=auto).reports[0],
                     "fix-form") == "recurred"


def test_a_blocked_submission_is_masked_not_a_raw_recurrence():
    for obs in ({"js_error": True, "http_status": None, "delivery": None},
                {"captcha": "loop", "http_status": None, "delivery": None},
                {"http_status": 500, "delivery": None}):
        rep_ = _r3("form_never_replied", **obs).reports[0]
        assert status_of(rep_, "fix-form") == "unchecked:masked_by_earlier_fault", obs
        assert rep_.needs_review == (p4.NeedsReview("fix-form", p4.MASKED, ("contact",)),)


def test_masking_follows_the_detector_order_both_ways():
    fast = [{"at": FT_NOW + 600, "channel": "email", "human": True}]
    # spam on the form masks the wrong-inbox fix (later in the order) ...
    assert status_of(form_case(ft_payload(delivery="spam_folder"), key="form_wrong_inbox").reports[0],
                     "fix-form") == "unchecked:masked_by_earlier_fault"
    # ... but measures the dead-endpoint and js-error fixes (earlier in the order): still fixed
    for key in ("form_dead_endpoint", "form_js_error", "form_captcha_loop"):
        assert status_of(form_case(ft_payload(delivery="spam_folder", replies=fast), key=key).reports[0],
                         "fix-form") == "still_fixed", key
    # no reply in a full watch measures the slow-reply family: a recurrence (same family), never masked
    assert status_of(_r3("form_slow_reply").reports[0], "fix-form") == "recurred"


def test_masking_is_per_form():
    """Two forms: an earlier fault on one masks the fix there, so it is unchecked even though the other is clean."""
    b = ft_business()
    b["website"]["forms"].append(dict(b["website"]["forms"][0], form_id="quote", page="/quote"))
    t = ft.plan_tests(b, now=FT_NOW, local_time="10:00", tests_already_sent=0)
    t0 = FT_NOW + 5
    obs = []
    for sub in t.submissions:
        o = {"test_id": sub.test_id, "submitted_at": t0, "steps_completed": 1, "js_error": False,
             "captcha": "passed", "http_status": 200, "delivery": "inbox",
             "replies": [{"at": t0 + 600, "channel": "email", "human": True}], "watch_ended_at": t0 + 96 * 3600}
        if sub.form_id == "quote":
            o.update(js_error=True, http_status=None, delivery=None)
        obs.append(o)
    payload = {"form_test": {"business": b, "now": FT_NOW, "local_time": "10:00", "tests_already_sent": 0,
                             "observations": obs}}
    rep_ = form_case(payload, key="form_mail_to_spam").reports[0]
    assert rep_.needs_review == (p4.NeedsReview("fix-form", p4.MASKED, ("quote",)),)
    assert [(f.key, f.evidence) for f in rep_.newly_found] == [("form_js_error", ("quote",))]


def test_rr_s1_order_and_reply_family_are_read_off_the_detector():
    assert list(p4.ORDER) == list(ft.CLASSES)
    src = Path(ft.__file__).read_text()
    body = src[src.index("def _classify"):src.index("def _evaluate")]
    assert [body.index(f'"{c}"') for c in ft.CLASSES] == sorted(body.index(f'"{c}"') for c in ft.CLASSES)
    assert p4.family("RR-S1", "form_slow_reply") == p4.family("RR-S1", "form_never_replied") == p4.REPLY_FAMILY


def test_needs_review_is_in_the_report_data():
    d = _r3("form_never_replied", js_error=True, http_status=None, delivery=None).reports[0].as_dict()
    assert d["needs_review"] == [{"fix_id": "fix-form", "reason": p4.MASKED, "evidence": ["contact"]}]
    assert d["unchecked"] == [{"fix_id": "fix-form", "reason": p4.MASKED}]


# ---------------------------------------------------------------- round 3 review: an empty RR-S5 read
def test_empty_review_read_does_not_measure_a_burst():
    assert status_of(s5_case([], "review_burst"), "fix-rev") == "unchecked:empty_read"
    stale = [review(f"r{i}", 731 + i) for i in range(12)]          # outside the 730-day window, even a burst
    assert status_of(s5_case(stale, "review_burst"), "fix-rev") == "unchecked:empty_read"
    assert status_of(s5_case(stale, "review_slow_reply"), "fix-rev") == "unchecked:empty_read"
    fast = [review(f"r{i}", 10 * i + 1) for i in range(6)]
    assert status_of(s5_case(fast, "review_burst"), "fix-rev") == "still_fixed"
    one = [review("r1", 730)]                                     # one review on the window's edge: not empty
    assert status_of(s5_case(one, "review_burst"), "fix-rev") == "still_fixed"
    burst = fast + [review(f"b{i}", 200 + i % 2, reply=None) for i in range(10)]
    assert status_of(s5_case(burst, "review_burst"), "fix-rev") == "recurred"


def test_rr_s4_and_rr_s3_are_not_first_match():
    """RR-S4 scores every field on its own; RR-S3 judges the pop-up and the tap target on every viewport whatever
    the phone shows (its only first-match chain is inside the phone family, which is one leak)."""
    both = pages(**{"360x800": page(phone_display="image", popup_covers_call_button=True, call_button_px=10)})
    rep_ = report(req(fixes=[fix(key="popup_covers_call"), fix("fix-t", key="tap_target_small")],
                      runs=[tap_run(S1, both)]))
    assert [r.fix_id for r in rep_.recurred] == ["fix-t", "fix-tap"]
    many = gbp_case(gbp_payload(description=None, phone="+12065550199",
                                hours={"mon_fri": ["08:00", "17:00"], "sat": None, "sun": None}), "gbp_wrong_hours")
    assert many.recurred == (p4.Recurrence("fix-gbp", ("hours",)),)
    assert {f.key for f in many.newly_found} == {"gbp_missing_field", "gbp_wrong_phone"}


def test_raw_reply_evidence_is_only_for_the_reply_family():
    """A spam fix on a form that now never replies: spam is measured (earlier in the order) and still fixed; the
    no-reply fault is newly found, not a recurrence of the spam fix."""
    rep_ = _r3("form_mail_to_spam").reports[0]
    assert status_of(rep_, "fix-form") == "still_fixed"
    assert [f.key for f in rep_.newly_found] == ["form_never_replied"]


def test_raw_slow_reply_line_is_the_detectors():
    """A first human reply exactly 240 min after submit is not slow (RR-S1's line), so on a spam form the slow-reply
    fix stays masked; one second later it is a raw recurrence."""
    def at(secs):
        return [{"at": FT_NOW + 5 + secs, "channel": "email", "human": True}]
    on_line = _r3("form_slow_reply", delivery="spam_folder", replies=at(ft.SLOW_REPLY_SECONDS)).reports[0]
    assert status_of(on_line, "fix-form") == "unchecked:masked_by_earlier_fault"
    past = _r3("form_slow_reply", delivery="spam_folder", replies=at(ft.SLOW_REPLY_SECONDS + 1)).reports[0]
    assert status_of(past, "fix-form") == "recurred"


# ================================================================ AEGIS round 4 follow-up


R4_RUN1, R4_RUN2 = 1769936400, 1772355600


def _r4_form(f):
    return {"form_id": f, "page": "/" + f, "builder": "wix", "steps": 1, "honeypot_field": False,
            "fields": ["name", "phone", "email", "message"]}


def _r4_s1(planned, forms, obs):
    """rt-inquisitor/still_fixed_edges.py's RR-S1 payload builder."""
    b = {"business_id": BIZ, "website": {"domain": "acme-fixture.test", "forms": [_r4_form(f) for f in forms]},
         "consent": {"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 10,
                     "recorded_at": 1}, "lead_log": []}
    t = ft.plan_tests(b, now=planned, local_time="10:00", tests_already_sent=0)
    out = []
    for sub in t.submissions:
        t0 = planned + 5
        o = {"test_id": sub.test_id, "submitted_at": t0, "steps_completed": 1, "js_error": False, "captcha": "passed",
             "http_status": 200, "delivery": "inbox", "replies": [], "watch_ended_at": t0 + 96 * 3600}
        o.update(obs(sub.form_id, t0))
        out.append(o)
    return {"form_test": {"business": b, "now": planned, "local_time": "10:00", "tests_already_sent": 0,
                          "observations": out}}


def _r4_quick(t0, d=60):
    return {"replies": [{"at": t0 + d, "channel": "email", "human": True}]}


def _r4_mon(det, key, runs, as_of="2026-02-15T00:00:00Z", forms=None):
    f = fix("fx", BIZ, det, key)
    if forms is not None:
        f["forms"] = forms
    return p4.monitor(req(fixes=[f], consents=FORM_CONSENT, runs=runs, as_of=as_of))


def _r4_silent(res, i):
    rep_ = res.reports[i]
    return "fx" in rep_.still_fixed and not [a for a in rep_.alerts if a.subject == "fx"]


def test_aegis_r4_reviewer_edges_are_never_silently_still_fixed():
    """Copy of rt-inquisitor/still_fixed_edges.py (round 4 review): before the follow-up each of the three printed
    a silent still_fixed. The original is not edited."""
    an = [review(f"r{i}", 5 + 20 * i, reply=400 if i < 3 else None) for i in range(10)]
    assert rh.detect({"business_id": BIZ, "reviews": an}).anomalies
    a = _r4_mon("RR-S5", "review_low_reply_rate", [run(S1, [entry(BIZ, "RR-S5", {"reviews": an})])])
    assert not _r4_silent(a, 0) and status_of(a.reports[0], "fx") == "unchecked:detector_flagged"
    planned = R4_RUN1 - 3600
    c = _r4_mon("RR-S1", "form_slow_reply",
                [run(S1, [entry(BIZ, "RR-S1", _r4_s1(planned, ["contact"], lambda f, t0: _r4_quick(t0, 7200)))])])
    assert not _r4_silent(c, 0) and status_of(c.reports[0], "fx") == "unchecked:evidence_after_run"
    d = _r4_mon("RR-S1", "form_never_replied",
                [run(S1, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN1 - 5 * 86400, ["a", "b"],
                                                     lambda f, t0: _r4_quick(t0) if f == "a" else {}))]),
                 run(S2, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN2 - 5 * 86400, ["a"], lambda f, t0: _r4_quick(t0)))])],
                as_of="2026-03-15T00:00:00Z")
    assert d.reports[0].recurred == (p4.Recurrence("fx", ("b",)),)
    assert not _r4_silent(d, 1) and status_of(d.reports[1], "fx") == "unchecked:form_missing"
    e = _r4_mon("RR-S1", "form_never_replied",
                [run(S1, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN1 - 5 * 86400, ["a"], lambda f, t0: _r4_quick(t0)))])])
    assert not _r4_silent(e, 0) and status_of(e.reports[0], "fx") == "unchecked:form_missing"


# ---------------------------------------------------------------- 1. RR-S5 "a person checks" flags
def test_rr_s5_reply_after_scan_flags_only_the_reply_classes():
    flagged = [review(f"r{i}", 10 * i + 1) for i in range(6)]
    flagged[0]["owner_reply_after_days"] = 5          # replied 5 days after a review 1 day old: after the scan
    for key, want in (("review_low_reply_rate", "unchecked:detector_flagged"),
                      ("review_slow_reply", "unchecked:detector_flagged"),
                      ("review_recency_gap", "still_fixed"), ("review_burst", "still_fixed")):
        assert status_of(s5_case(flagged, key), "fix-rev") == want, key


def test_rr_s5_burst_flags_every_organic_class_but_not_itself():
    fast = [review(f"r{i}", 10 * i + 1) for i in range(6)]
    burst = fast + [review(f"b{i}", 200 + i % 2, reply=None) for i in range(10)]
    for key in ("review_low_reply_rate", "review_slow_reply", "review_recency_gap"):
        assert status_of(s5_case(burst, key), "fix-rev") == "unchecked:detector_flagged", key
    assert status_of(s5_case(burst, "review_burst"), "fix-rev") == "recurred"
    assert p4.S5_PERSON_CHECKS == rh.FLAG_ONLY and set(p4.S5_FLAG_AFFECTS) >= set(rh.ANOMALY_TEXT)


def test_rr_s5_an_unknown_flag_leaves_every_class_unmeasured(monkeypatch):
    """A "a person checks" flag RR-S5 adds later, unknown to the monitor, makes every class unmeasured."""
    real = rh.detect

    def flagged(request):
        h = real(request)
        return dataclasses.replace(h, anomalies=h.anomalies + (("some_new_flag", "a person checks", ("r0",)),))
    fast = [review(f"r{i}", 10 * i + 1) for i in range(6)]
    before = {key: status_of(s5_case(fast, key), "fix-rev") for key in sorted(rh.CLASSES)}
    assert "still_fixed" in before.values()
    monkeypatch.setattr(p4.review_detector, "detect", flagged)
    for key, was in before.items():        # a reason RR-S5 already gave (not_measured) is kept
        want = "unchecked:detector_flagged" if was == "still_fixed" else was
        assert status_of(s5_case(fast, key), "fix-rev") == want, key


def test_rr_s5_a_flagged_class_that_is_found_still_recurs():
    slow = [review(f"r{i}", 10 * i + 1, reply=12) for i in range(6)]
    slow[0]["owner_reply_after_days"] = 30           # after the scan, and slow
    assert s5_case(slow).recurred == (p4.Recurrence("fix-rev", ("review_slow_reply",)),)


# ---------------------------------------------------------------- 2. RR-S1 evidence dated after the read
@pytest.mark.parametrize("late", ["reply", "watch", "submitted"])
def test_rr_s1_evidence_after_the_read_is_not_measured(late):
    planned = R4_RUN1 - 4 * 86400 - 3600            # the 96 h watch ends 55 min before the read

    def obs(f, t0):
        o = _r4_quick(t0)
        if late == "reply":              # RR-S1 keeps a reply inside the watch, so the watch runs past the read too
            o["replies"] = [{"at": R4_RUN1 + 1, "channel": "email", "human": True}]
            o["watch_ended_at"] = R4_RUN1 + 1
        elif late == "watch":
            o["watch_ended_at"] = R4_RUN1 + 1
        return o
    p = _r4_s1(R4_RUN1 if late == "submitted" else planned, ["contact"], obs)
    res = _r4_mon("RR-S1", "form_dead_endpoint", [run(S1, [entry(BIZ, "RR-S1", p)])], forms=["contact"])
    assert status_of(res.reports[0], "fx") == "unchecked:evidence_after_run"


def test_rr_s1_a_reply_outside_the_watch_is_refused_by_rr_s1():
    """Why a late reply or submission always shows as a late watch end: RR-S1 refuses a reply outside
    [submitted_at, watch_ended_at], so the monitor never sees a reply after run_at with the watch ended before it."""
    planned = R4_RUN1 - 4 * 86400 - 3600

    def obs(f, t0):
        return {"replies": [{"at": R4_RUN1 + 1, "channel": "email", "human": True}], "watch_ended_at": t0 + 60}
    p = _r4_s1(planned, ["contact"], obs)
    with pytest.raises(ValueError):
        _r4_mon("RR-S1", "form_dead_endpoint", [run(S1, [entry(BIZ, "RR-S1", p)])], forms=["contact"])


def test_rr_s1_late_form_findings_are_never_used():
    """A form whose evidence postdates the read shows a dead endpoint: neither a recurrence nor newly found."""
    p = _r4_s1(R4_RUN1 - 60, ["contact"], lambda f, t0: {"http_status": 500, "delivery": None})
    res = _r4_mon("RR-S1", "form_dead_endpoint", [run(S1, [entry(BIZ, "RR-S1", p)])], forms=["contact"])
    assert status_of(res.reports[0], "fx") == "unchecked:evidence_after_run" and res.reports[0].newly_found == ()


def test_rr_s1_evidence_exactly_at_the_read_is_used():
    planned = R4_RUN1 - 96 * 3600 - 5                 # the watch ends exactly at the read
    p = _r4_s1(planned, ["contact"], lambda f, t0: _r4_quick(t0))
    res = _r4_mon("RR-S1", "form_dead_endpoint", [run(S1, [entry(BIZ, "RR-S1", p)])], forms=["contact"])
    assert status_of(res.reports[0], "fx") == "still_fixed"


# ---------------------------------------------------------------- 3. RR-S1 forms remembered across runs
def _two_runs(forms1, forms2, fix_forms=None):
    return _r4_mon("RR-S1", "form_dead_endpoint", [
        run(S1, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN1 - 5 * 86400, forms1, lambda f, t0: _r4_quick(t0)))]),
        run(S2, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN2 - 5 * 86400, forms2, lambda f, t0: _r4_quick(t0)))])],
        as_of="2026-03-15T00:00:00Z", forms=fix_forms).reports


def test_rr_s1_a_form_tested_earlier_and_gone_now_is_form_missing():
    reps = _two_runs(["a", "b"], ["a"], ["a"])
    assert status_of(reps[0], "fx") == "still_fixed" and status_of(reps[1], "fx") == "unchecked:form_missing"
    reps = _two_runs(["a"], ["a", "b"], ["a"])          # a new form is fine
    assert status_of(reps[1], "fx") == "still_fixed"


def test_rr_s1_fix_names_its_forms_or_the_first_run_is_form_missing():
    reps = _two_runs(["a"], ["a"])                      # no forms named: first run unknown, then remembered
    assert status_of(reps[0], "fx") == "unchecked:form_missing" and status_of(reps[1], "fx") == "still_fixed"
    reps = _two_runs(["a"], ["a"], ["b"])               # names a form the crawl never shows
    assert [status_of(r, "fx") for r in reps] == ["unchecked:form_missing"] * 2


def test_rr_s1_a_skipped_or_unconsented_read_teaches_no_forms():
    revoked = [dict(FORM_CONSENT[0], revoked_at="2026-02-15T00:00:00Z")]
    f = fix("fx", BIZ, "RR-S1", "form_dead_endpoint")
    r = req(fixes=[f], consents=revoked, as_of="2026-03-15T00:00:00Z", runs=[
        run(S1, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN1 - 5 * 86400, ["a"], lambda f_, t0: _r4_quick(t0)))]),
        run(S2, [entry(BIZ, "RR-S1", _r4_s1(R4_RUN2 - 5 * 86400, ["a"], lambda f_, t0: _r4_quick(t0)))])])
    reps = p4.monitor(r).reports
    assert status_of(reps[0], "fx") == "unchecked:form_missing" and status_of(reps[1], "fx") == "unchecked:no_consent"


@pytest.mark.parametrize("forms", [[], ["a", "a"], ["a b"], "a", [1], ["a"] * 21])
def test_rr_s1_fix_forms_are_validated(forms):
    f = fix("fx", BIZ, "RR-S1", "form_dead_endpoint")
    f["forms"] = forms
    with pytest.raises(ValueError):
        p4.monitor(req(fixes=[f]))


def test_fix_forms_are_for_rr_s1_only():
    f = fix()
    f["forms"] = ["contact"]
    with pytest.raises(ValueError, match="RR-S1 fixes only"):
        p4.monitor(req(fixes=[f]))
