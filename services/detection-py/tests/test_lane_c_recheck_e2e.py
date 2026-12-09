"""Lane C tester: end-to-end re-check through the real FastAPI app (fixed / not fixed / recurred).

Every request goes through api.app with the repo's normal bearer auth, never a direct function call.
Written from the spec, not from the builder's code; the wire shape lives in test_lane_c_contract.py."""

from __future__ import annotations

from decimal import Decimal

import test_lane_c_contract as c


def _ok(body):
    r = c.post(body)
    assert r.status_code == 200, r.text
    return r.json()


def test_lane_c_fixed_reports_fixed_and_recovers_observed_exactly():
    out = _ok(c.scenario("fixed", fix_id="fix-e2e-fixed", snapshot_id="snap-e2e-fixed"))
    assert c.status_of(out) == "fixed"
    rec = c.recovered(out)
    assert set(rec) == set(c.CLASSES)
    assert c.as_decimal(rec["OBSERVED"]) == Decimal("120.00")
    assert c.as_decimal(rec["ESTIMATED"]) == Decimal("45.50")


def test_lane_c_unknown_class_never_carries_a_dollar_figure():
    out = _ok(c.scenario("fixed", fix_id="fix-e2e-unk", snapshot_id="snap-e2e-unk"))
    # Repo doctrine (zbm_schema.EvidenceClass): UNKNOWN means no defensible dollar figure exists.
    assert c.recovered(out)["UNKNOWN"] is None


def test_lane_c_not_fixed_reports_not_fixed_and_recovers_nothing():
    out = _ok(c.scenario("not_fixed", fix_id="fix-e2e-nf", snapshot_id="snap-e2e-nf"))
    assert c.status_of(out) == "not_fixed"
    rec = c.recovered(out)
    for cls in ("OBSERVED", "ESTIMATED"):
        value = c.as_decimal(rec[cls])
        assert value is None or value == Decimal("0.00"), (cls, rec[cls])
    assert rec["UNKNOWN"] is None


def test_lane_c_recurred_reports_recurred_and_recovers_nothing():
    out = _ok(c.scenario("recurred", fix_id="fix-e2e-rec", snapshot_id="snap-e2e-rec"))
    assert c.status_of(out) == "recurred"
    rec = c.recovered(out)
    for cls in ("OBSERVED", "ESTIMATED"):
        value = c.as_decimal(rec[cls])
        assert value is None or value == Decimal("0.00"), (cls, rec[cls])


def test_lane_c_partial_fix_recovers_only_the_observed_difference():
    body = c.scenario("fixed", fix_id="fix-e2e-part", snapshot_id="snap-e2e-part",
                      after={"OBSERVED": "20.00", "ESTIMATED": "45.50", "UNKNOWN": None})
    out = _ok(body)
    rec = c.recovered(out)
    # Never credit more than the leak actually shrank by, class by class.
    assert c.as_decimal(rec["OBSERVED"]) <= Decimal("100.00")
    assert c.as_decimal(rec["ESTIMATED"]) in (None, Decimal("0.00"))


def test_lane_c_response_echoes_the_idempotency_key():
    out = _ok(c.scenario("fixed", fix_id="fix-e2e-echo", snapshot_id="snap-e2e-echo"))
    flat = str(out)
    for key in ("rrf1-" + "a" * 40, "fix-e2e-echo", "snap-e2e-echo"):
        assert key in flat, key


def test_lane_c_fix_must_be_recorded_by_a_human():
    body = c.scenario("fixed", fix_id="fix-e2e-nohuman", snapshot_id="snap-e2e-nohuman")
    del body["fix"]["applied_by"]
    r = c.post(body)
    assert r.status_code == 422, r.text


def test_lane_c_fix_must_carry_its_timestamp():
    body = c.scenario("fixed", fix_id="fix-e2e-nots", snapshot_id="snap-e2e-nots")
    del body["fix"]["applied_at"]
    r = c.post(body)
    assert r.status_code == 422, r.text


def test_lane_c_naive_timestamp_is_refused():
    body = c.scenario("fixed", fix_id="fix-e2e-naive", snapshot_id="snap-e2e-naive", fix_at="2026-11-01T12:00:00")
    r = c.post(body)
    assert r.status_code == 422, r.text
