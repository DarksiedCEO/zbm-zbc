"""Lane C re-check, end to end from the real entrypoint (``POST /revenue-recovery/recheck`` on the detection-py app,
bearer auth, JSON body parsing, the body-limit middleware) through rr_recheck, RR-P4 (recurrence monitor replaying
the real abandoned-cart detector), RR-P3 (dollar range) and RR-P2 (recovery reconciler) to the evidence-ledger client
(the in-memory ledger the store-connector tests use). Fixture: a store whose abandoned-cart recovery flow is broken
(tests/_recheck_fx.py)."""

from __future__ import annotations

import copy
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
from _recheck_fx import (
    BEFORE_ORDERS,
    FRESH_UNRECOVERED_CART,
    POST_COMPLETED,
    PRICING,
    RECOVERED_CART,
    S1_TAKEN,
    S2_TAKEN,
    UNRECOVERED_CART,
    finding_json,
    fix,
    request,
    revenue,
    snapshot,
)
from _store_fakes import MemoryLedger
from agents import dollar_range
from conftest import TEST_SERVICE_TOKEN
from zbm_schema import Order

PATH = "/revenue-recovery/recheck"
FIXED_ORDERS = BEFORE_ORDERS + [RECOVERED_CART, POST_COMPLETED]


@pytest.fixture()
def ledger(monkeypatch):
    mem = MemoryLedger(department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))
    return mem


@pytest.fixture()
def client():
    return TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})


def post(client, body):
    return client.post(PATH, json=body)


def fixed_body(**extra):
    f = finding_json()
    return request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS), **extra)


# ---------------------------------------------------------------- the four outcomes
def test_fixed_flow_gives_fixed_and_figures_per_class_never_a_total(client, ledger):
    r = post(client, fixed_body(pricing=PRICING, revenue=revenue()))
    assert r.status_code == 200, r.text
    assert r.headers["Idempotent-Replay"] == "false"
    out = r.json()
    assert (out["status"], out["reason"]) == ("fixed", "leak_absent_flow_exercised")
    assert out["redetection"]["method"] == "recurrence-monitor-v1 replay of abandoned-cart-coverage-v1"
    rec = out["recovered"]
    assert set(rec) == {"OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"}
    assert rec["UNKNOWN"]["figure"] is None and rec["UNKNOWN"]["classes"] == ["OBSERVED"]
    assert rec["OBSERVED"]["figure"] is None and rec["OBSERVED"]["reason"] == "no_observed_recovery_record"
    est, mod = rec["ESTIMATED"]["figure"], rec["MODELED"]["figure"]
    assert est["unit"] == "USD per month" and mod["unit"].startswith("USD over the post window")
    for fig in (est, mod):
        lo, hi = Decimal(fig["low_usd"]), Decimal(fig["high_usd"])
        assert lo == lo.quantize(Decimal("0.01")) and 0 < lo < hi
    # the ESTIMATED range is exactly RR-P3's price for the finding, not re-derived here
    f = finding_json()
    line = dollar_range.price({"client": {"business_id": f["client_id"], "vertical": "ecommerce",
                                          "numbers_consented": True, "numbers": {}},
                               "findings": [{"finding_id": f["finding_id"], "detector_id": f["agent_id"],
                                             "leak_class": f["leak_category"],
                                             "numbers": {"unrecovered_abandoned_carts_per_month":
                                                         {"low": "40", "high": "60"}}}]})["lines"][0]
    assert (est["low_usd"], est["high_usd"]) == (line["low_usd"], line["high_usd"])
    # no field anywhere adds classes together
    assert not any("total" in k for k in out) and not any("total" in k for v in rec.values() for k in v)
    # recorded on the ledger, department rr_recheck's event, once
    (ev,) = ledger.events
    assert ev["event_type"] == "rr_recheck_recorded" and ev["subject_id"] == out["finding_id"]
    assert ev["payload"] == out and ev["event_id"].startswith("rrc.")


def test_unrecovered_post_fix_cart_is_not_fixed(client, ledger):
    f = finding_json()
    body = request(f, fix(f), snapshot("snap-s2", S2_TAKEN, FIXED_ORDERS + [UNRECOVERED_CART]), pricing=PRICING)
    out = post(client, body).json()
    assert (out["status"], out["reason"]) == ("not_fixed", "leak_present_after_fix")
    assert out["redetection"]["evidence"] == ["shopify:ord-3001"]
    assert all(out["recovered"][c]["figure"] is None and out["recovered"][c]["reason"] == "status_not_fixed"
               for c in rr_recheck.EVIDENCE_CLASSES)
    assert out["recovered"]["UNKNOWN"]["classes"] == list(rr_recheck.EVIDENCE_CLASSES)


def test_back_after_an_earlier_fixed_recheck_is_recurred(client, ledger):
    f = finding_json()
    first = post(client, request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS))).json()
    assert first["status"] == "fixed"
    later = post(client, request(f, fix(f), snapshot("snap-s2", S2_TAKEN, FIXED_ORDERS + [UNRECOVERED_CART])))
    out = later.json()
    assert (out["status"], out["reason"]) == ("recurred", "leak_back_after_fixed_recheck")
    assert out["recurred_after_snapshot_id"] == "snap-s1"
    assert all(v["figure"] is None for v in out["recovered"].values())
    assert len(ledger.events) == 2


def test_an_earlier_fixed_of_another_fix_does_not_make_a_recurrence(client, ledger):
    f = finding_json()
    post(client, request(f, fix(f, fix_id="fix-a"), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS)))
    out = post(client, request(f, fix(f, fix_id="fix-b"),
                               snapshot("snap-s2", S2_TAKEN, FIXED_ORDERS + [UNRECOVERED_CART]))).json()
    assert out["status"] == "not_fixed"


@pytest.mark.parametrize("orders,taken,reason", [
    (FIXED_ORDERS, "2026-03-06T09:00:00Z", "snapshot_not_after_fix"),
    (BEFORE_ORDERS + [POST_COMPLETED], S2_TAKEN, "no_evidence"),
    (FIXED_ORDERS + [FRESH_UNRECOVERED_CART], S2_TAKEN, "recovery_grace_pending"),
    (BEFORE_ORDERS[:1], "2026-03-30T12:00:00Z", "no_evidence"),
])
def test_inconclusive_never_claims_fixed(client, ledger, orders, taken, reason):
    f = finding_json()
    orders = [o for o in orders if o["placed_at"] <= taken]
    out = post(client, request(f, fix(f), snapshot("snap-x", taken, orders), pricing=PRICING)).json()
    assert (out["status"], out["reason"]) == ("inconclusive", reason)
    assert all(v["figure"] is None for v in out["recovered"].values())


def test_a_detector_with_no_redetector_on_this_build_is_inconclusive(client, ledger):
    from _fx import make_finding
    fnd = make_finding(client_id="client-rc-demo", agent_id="discount-misuse-v1").model_dump(mode="json")
    out = post(client, request(fnd, fix(fnd), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS))).json()
    assert (out["status"], out["reason"]) == ("inconclusive", "detector_not_on_build")


def test_a_snapshot_on_day_29_to_31_reads_at_day_28(client, ledger):
    f = finding_json()
    late = snapshot("snap-31", "2026-03-31T12:00:00Z", FIXED_ORDERS[:3] + [
        {**RECOVERED_CART, "placed_at": "2026-03-20T08:00:00Z"}])
    assert post(client, request(f, fix(f), late)).json()["status"] == "fixed"
    edge = snapshot("snap-30", "2026-03-30T12:00:00Z", FIXED_ORDERS[:3])
    out = post(client, request(f, fix(f, fix_id="fix-late", applied_at="2026-03-29T00:00:00Z"), edge)).json()
    assert (out["status"], out["reason"]) == ("inconclusive", "fix_not_due_at_snapshot")


# ---------------------------------------------------------------- idempotency
def test_same_request_twice_is_one_result_one_ledger_event(client, ledger):
    body = fixed_body(pricing=PRICING)
    a = post(client, body)
    again = copy.deepcopy(body)
    again["finding"]["detected_at"] = "2026-12-01T00:00:00Z"     # a detector's own stamp is not content
    b = post(client, again)
    assert a.status_code == b.status_code == 200
    assert b.headers["Idempotent-Replay"] == "true" and a.json() == b.json()
    assert len(ledger.events) == 1


@pytest.mark.parametrize("change", [
    lambda b: b["fix"].update(applied_at="2026-03-07T10:00:00Z"),
    lambda b: b["snapshot"]["orders"].pop(),
    lambda b: b.update(pricing=PRICING),
])
def test_same_key_with_other_content_is_409(client, ledger, change):
    body = fixed_body()
    assert post(client, body).status_code == 200
    other = copy.deepcopy(body)
    change(other)
    r = post(client, other)
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] in ("RECHECK_KEY_CONFLICT", "SNAPSHOT_ID_CONFLICT")
    assert len(ledger.events) == 1


def test_a_fix_id_belongs_to_one_finding_and_a_snapshot_id_to_one_content(client, ledger):
    f = finding_json()
    assert post(client, request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS))).status_code == 200
    g = finding_json()
    g_entity = dict(g)
    from zbm_schema import compute_finding_id
    g_entity["entity_id"] = "ord-1003"
    g_entity["finding_id"] = compute_finding_id(g["client_id"], g["agent_id"], "order", "ord-1003", None)
    r = post(client, request(g_entity, fix(g_entity), snapshot("snap-s9", S1_TAKEN, FIXED_ORDERS)))
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "FIX_ID_CONFLICT"
    r = post(client, request(f, fix(f, fix_id="fix-2"), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS[:4])))
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "SNAPSHOT_ID_CONFLICT"


def test_ledger_down_stores_nothing_and_a_retry_records_it(client, monkeypatch):
    down = MemoryLedger(fail_types=(rr_recheck.EVENT_TYPE,), department=rr_recheck.DEPARTMENT)
    svc = rr_recheck.RecheckService(ledger=down)
    monkeypatch.setattr(api, "RECHECK", svc)
    body = fixed_body()
    r = post(client, body)
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "LEDGER_UNAVAILABLE"
    assert down.events == []
    down.fail_types = ()
    r = post(client, body)
    assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "false"
    assert len(down.events) == 1


def test_unconfigured_ledger_fails_closed():
    svc = rr_recheck.RecheckService(ledger=api.ledger_from_env({}, department=rr_recheck.DEPARTMENT))
    req = rr_recheck.RecheckRequest.model_validate(fixed_body())
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc.run(req)
    assert e.value.http_status == 503


# ---------------------------------------------------------------- refusals at the entrypoint
def test_auth_is_required(ledger):
    r = TestClient(api.app).post(PATH, json=fixed_body())
    assert r.status_code == 401
    assert ledger.events == []


@pytest.mark.parametrize("change,status", [
    (lambda b: b["fix"].update(applied_by_human=False), 422),
    (lambda b: b["fix"].update(mode="live"), 422),
    (lambda b: b["fix"].update(plan_steps=[]), 422),
    (lambda b: b["fix"].update(applied_by="ops@example.com"), 422),
    (lambda b: b["fix"].update(applied_at="2026-03-06T10:00:00"), 422),
    (lambda b: b["snapshot"]["orders"].append({**UNRECOVERED_CART, "placed_at": "2026-06-01T00:00:00Z"}), 422),
    (lambda b: b.update(client_id="client-rc-other"), 422),
    (lambda b: b["fix"].update(finding_id="rrf1-" + "0" * 40), 422),
    (lambda b: b.update(extra_field=1), 422),
    (lambda b: b.update(pricing={**PRICING, "finding_numbers": PRICING["finding_numbers"] * 2}), 422),
    (lambda b: b.update(revenue={**revenue(), "segments": ["web"]}), 422),
])
def test_malformed_requests_are_refused_and_not_recorded(client, ledger, change, status):
    body = fixed_body()
    change(body)
    r = post(client, body)
    assert r.status_code == status, r.text
    assert ledger.events == []


def test_money_on_the_wire_is_never_a_float(client, ledger):
    body = fixed_body()
    body["snapshot"]["orders"][0]["line_items"][0]["unit_price_usd"] = 48.0
    assert post(client, body).status_code == 422


def test_finding_written_by_the_detector_round_trips_as_the_schema_model():
    f = finding_json()
    assert f["agent_id"] == "abandoned-cart-coverage-v1" and f["evidence_class"] == "UNKNOWN"
    assert Order.model_validate(BEFORE_ORDERS[1]).status == "abandoned_cart"


def test_vertical_and_verify_enums_match_the_modules():
    from agents import recovery_reconciler
    assert tuple(v.value for v in rr_recheck.Vertical) == dollar_range.VERTICALS
    assert tuple(v.value for v in rr_recheck.VerifyStatus) == recovery_reconciler.STATUSES


def test_a_late_synced_cart_from_before_the_fixed_recheck_is_not_a_recurrence(client, ledger):
    f = finding_json()
    assert post(client, request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS))).json()["status"] == "fixed"
    late = {**UNRECOVERED_CART, "order_id": "ord-2500", "placed_at": "2026-04-05T09:00:00Z"}
    out = post(client, request(f, fix(f), snapshot("snap-s2", S2_TAKEN, FIXED_ORDERS + [late]))).json()
    assert (out["status"], out["reason"]) == ("not_fixed", "leak_missed_by_earlier_recheck")
    assert out["recurred_after_snapshot_id"] is None


@pytest.mark.parametrize("change", [
    lambda b: [o.update(currency="EUR") for o in b["snapshot"]["orders"]],
    lambda b: b["snapshot"].update(taken_at="2099-01-12T12:00:00Z"),
    lambda b: b["fix"].update(applied_at="2099-01-12T12:00:00Z"),
])
def test_untagged_currency_and_future_times_are_refused(client, ledger, change):
    body = fixed_body(pricing=PRICING)
    change(body)
    assert post(client, body).status_code == 422
    assert ledger.events == []


def test_one_full_client_does_not_stop_another(monkeypatch, client):
    mem = MemoryLedger(department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem, max_records_per_client=1))
    f = finding_json()
    assert post(client, request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED_ORDERS))).status_code == 200
    r = post(client, request(f, fix(f), snapshot("snap-s2", S2_TAKEN, FIXED_ORDERS)))
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "RECHECK_STORE_FULL"
    g = finding_json(client_id="client-rc-other")
    assert post(client, request(g, fix(g), snapshot("snap-o1", S1_TAKEN, FIXED_ORDERS))).status_code == 200


def _models(tp, seen):
    """Every pydantic model reachable from a type annotation."""
    import typing
    from pydantic import BaseModel
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        if tp not in seen:
            seen.add(tp)
            for f in tp.model_fields.values():
                _models(f.annotation, seen)
        return seen
    for arg in typing.get_args(tp):
        _models(arg, seen)
    return seen


def test_every_model_in_the_request_refuses_unknown_fields():
    models = _models(rr_recheck.RecheckRequest, set())
    assert len(models) >= 15
    loose = sorted(m.__name__ for m in models if m.model_config.get("extra") != "forbid")
    assert loose == []


@pytest.mark.parametrize("change", [
    lambda b: b["snapshot"]["orders"][0]["line_items"][0].update(currency="EUR"),
    lambda b: b["snapshot"]["orders"][0].update(discounts=[{"code": "SAVE5", "percent_off": 5.0,
                                                            "currency_code": "EUR"}]),
    lambda b: b["snapshot"]["orders"][0].update(affiliate={
        "affiliate_id": "aff-1", "click_timestamp": "2026-02-19T09:00:00Z", "order_timestamp": "2026-02-20T09:00:00Z",
        "attribution_window_hours": 24, "currency": "EUR"}),
    lambda b: b["finding"].update(currency="EUR"),
])
def test_nested_unknown_fields_are_refused(client, ledger, change):
    body = fixed_body(pricing=PRICING)
    change(body)
    assert post(client, body).status_code == 422
    assert ledger.events == []
