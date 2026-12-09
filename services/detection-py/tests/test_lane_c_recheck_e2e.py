"""Lane C tester: end-to-end re-check through the real FastAPI app (fixed / not fixed / recurred).

Every request goes through api.app with the repo's normal bearer auth, never a direct function call, and the result
is recorded through the real HttpLedger client. Written from the spec, not from the builder's code; the wire shape
lives in test_lane_c_contract.py."""

from __future__ import annotations

from decimal import Decimal

import pytest

import test_lane_c_contract as c

ledger = c.ledger
pytestmark = pytest.mark.usefixtures("ledger")


def _ok(body):
    r = c.post(body)
    assert r.status_code == 200, r.text
    return r.json()


def test_lane_c_fixed_reports_fixed_with_a_figure(ledger):
    out = _ok(c.scenario("fixed"))
    assert c.status_of(out) == "fixed"
    est = c.figures(out)["ESTIMATED"]
    assert est is not None, out["recovered"]
    low, high = c.as_decimal(est["low_usd"]), c.as_decimal(est["high_usd"])
    assert Decimal("0") < low <= high
    assert len(ledger.events) == 1


def test_lane_c_response_has_one_entry_per_spec_evidence_class():
    out = _ok(c.scenario("fixed", fix_id="fix-lc-classes"))
    # Spec: figures PER evidence class OBSERVED / ESTIMATED / UNKNOWN.
    assert set(c.recovered(out)) == set(c.SPEC_CLASSES), sorted(c.recovered(out))


def test_lane_c_every_entry_names_its_own_class():
    out = _ok(c.scenario("fixed", fix_id="fix-lc-names"))
    for cls, entry in c.recovered(out).items():
        assert entry["evidence_class"] == cls


def test_lane_c_unknown_class_never_carries_a_dollar_figure():
    out = _ok(c.scenario("fixed", fix_id="fix-lc-unk"))
    # Repo doctrine (zbm_schema.EvidenceClass): UNKNOWN means no defensible dollar figure exists.
    assert c.figures(out).get("UNKNOWN") is None


def test_lane_c_not_fixed_reports_not_fixed_and_no_figure_in_any_class(ledger):
    out = _ok(c.scenario("not_fixed"))
    assert c.status_of(out) == "not_fixed"
    assert all(v is None for v in c.figures(out).values()), out["recovered"]
    assert len(ledger.events) == 1


def test_lane_c_recurred_after_an_earlier_fixed_recheck(ledger):
    first = _ok(c.scenario("fixed", fix_id="fix-lc-rec", snapshot_id="snap-lc-rec-1"))
    assert c.status_of(first) == "fixed"
    second = _ok(c.scenario("recurred_second", fix_id="fix-lc-rec", snapshot_id="snap-lc-rec-2"))
    assert c.status_of(second) == "recurred"
    assert all(v is None for v in c.figures(second).values()), second["recovered"]
    assert len(ledger.events) == 2


def test_lane_c_leak_present_without_an_earlier_fixed_is_not_recurred():
    out = _ok(c.scenario("recurred_second", fix_id="fix-lc-norec", snapshot_id="snap-lc-norec"))
    assert c.status_of(out) == "not_fixed"


def test_lane_c_pre_fix_unrecovered_carts_do_not_count_against_the_fix():
    # ORDERS_FIXED still holds the two pre-fix unrecovered carts the finding was written from.
    out = _ok(c.scenario("fixed", fix_id="fix-lc-prefix"))
    assert c.status_of(out) == "fixed"


def test_lane_c_response_names_the_idempotency_key():
    body = c.scenario("fixed", fix_id="fix-lc-echo", snapshot_id="snap-lc-echo")
    out = _ok(body)
    assert (out["finding_id"], out["fix_id"], out["snapshot_id"]) == (
        body["finding"]["finding_id"], "fix-lc-echo", "snap-lc-echo")


def test_lane_c_fix_not_applied_by_a_human_is_refused(ledger):
    body = c.scenario("fixed", fix_id="fix-lc-bot")
    body["fix"]["applied_by_human"] = False
    assert c.post(body).status_code == 422
    assert ledger.events == {}


def test_lane_c_fix_must_carry_its_timestamp():
    body = c.scenario("fixed", fix_id="fix-lc-nots")
    del body["fix"]["applied_at"]
    assert c.post(body).status_code == 422


def test_lane_c_naive_timestamp_is_refused():
    body = c.scenario("fixed", fix_id="fix-lc-naive", applied_at="2026-07-03T09:30:00")
    assert c.post(body).status_code == 422


def test_lane_c_non_dry_run_fix_is_refused():
    body = c.scenario("fixed", fix_id="fix-lc-live")
    body["fix"]["mode"] = "live"
    assert c.post(body).status_code == 422


def test_lane_c_ledger_down_is_503_and_nothing_is_stored(ledger):
    ledger.down = True
    body = c.scenario("fixed", fix_id="fix-lc-down")
    r = c.post(body)
    assert r.status_code == 503, r.text
    ledger.down = False
    r2 = c.post(body)
    assert r2.status_code == 200, r2.text
    assert r2.headers.get("Idempotent-Replay") == "false"
    assert c.status_of(r2.json()) == "fixed"
