"""Lane L: the coupon-code leak tracker (docs/rr/coupon-leaks.md). Builder's tests; fake data only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/coupon-leaks/detect ->
rr_report.build_report / render_markdown, with the coupon-check switch on; and the switch-off default."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _coupon_store import DAY0, EXPECTED_PLANTED, clean_store, planted_store
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, order,
                          write_connections, write_secret)
from agents import coupon_leaks as cl
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.coupons import MAX_USES_PER_REQUEST, translate_coupon_uses
from store_connector.service import StoreService, coupon_checks_enabled
from store_connector.translate import translate
from zbm_schema import EntityType, EvidenceClass, LeakCategory
from zbm_schema.coupons import CouponLeakRules, CouponUse


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 6: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
SEQ = iter(range(10**9))


def use(code: str, day: int, *, amount: str | None = "10.00", hour: int = 1, oid: str | None = None) -> CouponUse:
    """One code use on UTC day ``day`` back from NOW's day."""
    return CouponUse(order_id=oid or f"shopify-order-{next(SEQ)}", code=code,
                     placed_at=DAY0 - timedelta(days=day) + timedelta(hours=hour),
                     sole_code_discount_usd=Decimal(amount) if amount is not None else None)


def history(code: str, *, baseline: dict[int, int], surge: dict[int, int], amount: str | None = "10.00") -> list:
    """{day: uses} for the baseline and the surge."""
    out = []
    for days in (baseline, surge):
        for day, k in days.items():
            out += [use(code, day, amount=amount, hour=1 + (i % 10)) for i in range(k)]
    return out


def leak(code: str = "LEAK", *, surge_uses: int = 30, amount: str | None = "10.00") -> list:
    """28 baseline uses, one a day on days 7..34 (d = 28), and ``surge_uses`` spread over days 0..6."""
    surge: dict[int, int] = {}
    for i in range(surge_uses):
        surge[i % 7] = surge.get(i % 7, 0) + 1
    return history(code, baseline={d: 1 for d in range(7, 35)}, surge=surge, amount=amount)


# ---- the detector ------------------------------------------------------------------------------------------

def test_a_planted_surge_is_found_with_an_exact_estimated_figure():
    (f,) = cl.detect(leak(), client_id="acme", as_of=NOW)
    assert f.leak_category == LeakCategory.COUPON_LEAK and f.entity_type == EntityType.DISCOUNT_CODE
    assert f.entity_id == "LEAK" and f.period_label == "2026-10-18"
    # b = 28 over d = 28 days -> 7 expected in 7 days; k = 30. 30 x $10.00 x (30*28 - 28*7) / (30*28) = $230.00.
    assert f.recoverable_value.amount_usd == Decimal("230.00")
    assert f.evidence_class == EvidenceClass.ESTIMATED
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("attributed", "low")
    assert f.cause_certainty.value == "uncertain" and f.methodology_id == cl.METHODOLOGY_ID
    assert "$230.00" in f.cause_description and "30 times" in f.cause_description
    assert "campaign the store sent itself" in f.cause_description
    assert hallucination_check(f) is None and f.customer_id == "not-collected"


def test_the_rate_multiple_threshold_is_exact():
    # expected 7: 28 uses are exactly 4x and break; 27 do not.
    assert len(cl.detect(leak(surge_uses=28), client_id="acme", as_of=NOW)) == 1
    assert cl.detect(leak(surge_uses=27), client_id="acme", as_of=NOW) == []


def test_min_surge_uses_and_min_baseline_uses_and_days():
    rules = CouponLeakRules(min_surge_uses=31)
    assert cl.detect(leak(), client_id="acme", as_of=NOW, rules=rules) == []
    few = history("FEW", baseline={10: 1, 20: 1, 30: 1, 40: 1}, surge={d: 5 for d in range(7)})
    assert cl.detect(few, client_id="acme", as_of=NOW) == []                       # 4 baseline uses < 5
    assert len(cl.detect(few, client_id="acme", as_of=NOW, rules=CouponLeakRules(min_baseline_uses=4))) == 1
    short = history("SHORT", baseline={d: 1 for d in range(7, 27)}, surge={d: 10 for d in range(7)})
    assert cl.detect(short, client_id="acme", as_of=NOW) == []                     # 20 baseline days < 21
    assert len(cl.detect(short, client_id="acme", as_of=NOW, rules=CouponLeakRules(min_baseline_days=20))) == 1


def test_a_new_code_launched_with_a_burst_and_a_steady_busy_code_are_not_flagged():
    launch = history("NEW", baseline={}, surge={d: 20 for d in range(5)})
    steady = history("BUSY", baseline={d: 6 for d in range(7, 60)}, surge={d: 6 for d in range(7)})
    assert cl.detect(launch + steady, client_id="acme", as_of=NOW) == []


def test_codes_are_grouped_case_insensitively():
    uses = [u.model_copy(update={"code": ("leak", "Leak", " LEAK ")[i % 3]}) for i, u in enumerate(leak())]
    (f,) = cl.detect(uses, client_id="acme", as_of=NOW)
    assert f.entity_id == "LEAK"
    split = [u.model_copy(update={"code": "LEAK2"}) if u.placed_at > DAY0 - timedelta(days=6) else u
             for u in leak()]
    assert cl.detect(split, client_id="acme", as_of=NOW) == []                     # two codes, neither breaks


def test_stacked_uses_count_but_add_no_dollars_and_none_at_all_means_no_figure():
    uses = leak()
    half = [u.model_copy(update={"sole_code_discount_usd": None}) if i % 2 else u for i, u in enumerate(uses)]
    (f,) = cl.detect(half, client_id="acme", as_of=NOW)
    surge_with_amount = [u for i, u in enumerate(uses) if not i % 2 and u.placed_at >= DAY0 - timedelta(days=6)]
    cents = len(surge_with_amount) * 1000 * (30 * 28 - 28 * 7) // (30 * 28)
    assert f.recoverable_value.amount_usd == Decimal(cents) / 100
    (g,) = cl.detect(leak(amount=None), client_id="acme", as_of=NOW)
    assert g.recoverable_value is None and g.evidence_class == EvidenceClass.UNKNOWN
    assert "$" not in g.cause_description and hallucination_check(g) is None
    assert g.methodology_id == cl.METHODOLOGY_ID_NO_FIGURE and g.cause_certainty.value == "uncertain"


def test_the_figure_is_floored_to_the_cent():
    # expected 7 of k = 30, so the share above the earlier rate is 23/30. One sole-code use of $0.10 in the block:
    # 10 cents x 23/30 = 7.67 cents -> $0.07 (half-up would say $0.08).
    uses = leak(amount=None)
    uses[-1] = uses[-1].model_copy(update={"sole_code_discount_usd": Decimal("0.10")})
    (f,) = cl.detect(uses, client_id="acme", as_of=NOW)
    assert f.recoverable_value.amount_usd == Decimal("0.07")
    assert "$0.07" in f.cause_description and "1 of the 30 uses" in f.cause_description


def test_a_figure_under_one_cent_becomes_no_figure():
    uses = leak(amount=None)
    uses[-1] = uses[-1].model_copy(update={"sole_code_discount_usd": Decimal("0.01")})
    (f,) = cl.detect(uses, client_id="acme", as_of=NOW)
    assert f.recoverable_value is None and f.evidence_class == EvidenceClass.UNKNOWN


def test_one_finding_per_code_on_the_biggest_block_and_its_label_is_stable_across_days():
    uses = history("PAST", baseline={d: 1 for d in range(17, 50)}, surge={d: 6 for d in range(10, 17)})
    today = cl.detect(uses, client_id="acme", as_of=NOW)
    tomorrow = cl.detect(uses, client_id="acme", as_of=NOW + timedelta(days=1))
    assert len(today) == len(tomorrow) == 1
    assert today[0].period_label == tomorrow[0].period_label == "2026-10-08"
    assert today[0].finding_id == tomorrow[0].finding_id


def test_uses_after_as_of_are_ignored_and_as_of_must_be_aware():
    late = [u.model_copy(update={"placed_at": NOW + timedelta(hours=1)}) for u in leak()[-30:]]
    assert cl.detect(leak()[:-30] + late, client_id="acme", as_of=NOW) == []
    with pytest.raises(ValueError):
        cl.detect([], client_id="acme", as_of=NOW.replace(tzinfo=None))


def test_uses_older_than_any_store_read_are_ignored():
    ancient = [u.model_copy(update={"placed_at": datetime(1, 1, 2, tzinfo=timezone.utc)}) for u in leak()[:28]]
    assert cl.detect(ancient + leak()[28:], client_id="acme", as_of=NOW) == []     # no baseline left
    edge = history("EDGE", baseline={cl.MAX_HISTORY_DAYS: 28}, surge={d: 30 for d in range(1)})
    assert len(cl.detect(edge, client_id="acme", as_of=NOW)) == 1


def test_exact_repeats_are_dropped_and_conflicting_rows_are_refused():
    uses = leak()
    a = [f.model_dump(exclude={"detected_at"}) for f in cl.detect(uses + uses[:5], client_id="acme", as_of=NOW)]
    b = [f.model_dump(exclude={"detected_at"}) for f in cl.detect(uses, client_id="acme", as_of=NOW)]
    assert a == b
    other = uses[0].model_copy(update={"sole_code_discount_usd": Decimal("99.00")})
    with pytest.raises(ValueError):
        cl.detect(uses + [other], client_id="acme", as_of=NOW)


def test_code_text_that_is_not_an_id_or_holds_a_dollar_sign():
    (f,) = cl.detect(leak("été 20%"), client_id="acme", as_of=NOW)
    assert f.entity_id.startswith("code-sha256-") and len(f.entity_id) == len("code-sha256-") + 24
    assert "été 20%" in f.cause_description
    for text in ("SAVE$5", "$5OFF"):
        (g,) = cl.detect(leak(text, amount=None), client_id="acme", as_of=NOW)
        assert "$" not in g.cause_description and hallucination_check(g) is None
        assert g.entity_id in g.cause_description
        (h,) = cl.detect(leak(text), client_id="acme", as_of=NOW)
        assert hallucination_check(h) is None


def test_detection_is_deterministic_and_ordered_by_code():
    uses = leak("BBB") + leak("AAA")
    a = [f.model_dump(exclude={"detected_at"}) for f in cl.detect(uses, client_id="acme", as_of=NOW)]
    b = [f.model_dump(exclude={"detected_at"}) for f in cl.detect(list(reversed(uses)), client_id="acme", as_of=NOW)]
    assert a == b and [f["entity_id"] for f in a] == ["AAA", "BBB"]


def test_rules_and_records_refuse_out_of_range_values():
    for bad in ({"surge_window_days": 0}, {"surge_window_days": 31}, {"min_baseline_days": 6},
                {"min_surge_uses": 1}, {"min_rate_multiple": 1}, {"min_rate_multiple": 101}, {"other": 1}):
        with pytest.raises(ValueError):
            CouponLeakRules.model_validate(bad)
    good = use("X", 1).model_dump()
    for bad in ({**good, "code": ""}, {**good, "code": "x" * 65}, {**good, "sole_code_discount_usd": "0.00"},
                {**good, "placed_at": "2026-10-01T00:00:00"}, {**good, "extra": 1}, {**good, "order_id": "a b"}):
        with pytest.raises(ValueError):
            CouponUse.model_validate(bad)


# ---- the snapshot records (store_connector.coupons) --------------------------------------------------------

def _nodes(raw: list) -> list:
    return [m.OrderNode.model_validate_json(json.dumps(n)) for n in raw]


def test_records_count_accepted_codes_and_amounts_only_for_sole_code_orders():
    nodes = _nodes([
        order(1, codes=[code_app("A", pct=10.0)]),                                         # sole: $10.00
        order(2, codes=[code_app("A", pct=10.0), code_app("B", amount="5.00")]),           # stacked: no amounts
        order(3, codes=[code_app("A", pct=10.0)], status="REFUNDED", refunded="90.00"),    # a use, no amount
        order(4, codes=[code_app("A", pct=10.0)], status="PENDING"),                       # a use, no amount
        order(5, codes=[code_app("A", pct=10.0)], test=True),
        order(6, codes=[code_app("A", pct=10.0)], cancelled=True),
        order(7, codes=[code_app("A", pct=10.0)], status="VOIDED"),
        order(8, codes=[code_app("A", pct=10.0)], status="EXPIRED"),
        order(9),                                                                          # no code: ignored
        order(1, codes=[code_app("Z", pct=10.0)]),                                         # read twice
        order(10, codes=[code_app("A", pct=10.0, target="SHIPPING_LINE")]),               # a use, no amount
    ])
    records, counts = translate_coupon_uses(nodes, translate(nodes)[0])
    got = sorted((r.order_id, r.code, r.sole_code_discount_usd) for r in records)
    assert got == [("shopify-order-5001", "A", Decimal("10.00")), ("shopify-order-5002", "A", None),
                   ("shopify-order-5002", "B", None), ("shopify-order-5003", "A", None),
                   ("shopify-order-5004", "A", None), ("shopify-order-5010", "A", None)]
    assert counts == {"orders_with_codes": 5, "uses": 6, "codes": 2, "uses_with_exact_amount": 1,
                      "left_out": {"cancelled": 1, "duplicate_in_read": 1, "financial_status_expired": 1,
                                   "financial_status_voided": 1, "test_order": 1},
                      "over_request_cap": False}


def test_the_record_cap_matches_one_request():
    assert MAX_USES_PER_REQUEST == api.MAX_BATCH_ITEMS
    nodes = _nodes([order(i, codes=[code_app("A", pct=10.0), code_app("B", pct=5.0)]) for i in range(1, 502)])
    records, counts = translate_coupon_uses(nodes, [])
    assert len(records) == 1002 and counts["over_request_cap"] is True


# ---- the switch and the snapshot ---------------------------------------------------------------------------

def test_switch_is_off_unless_exactly_1():
    assert coupon_checks_enabled({}) is False
    for v in ("", "0", "true", "yes", "11"):
        assert coupon_checks_enabled({"RR_STORE_COUPON_CHECKS_ENABLED": v}) is False
    assert coupon_checks_enabled({"RR_STORE_COUPON_CHECKS_ENABLED": " 1 "}) is True


def _service(tmp_path, orders: list, *, enabled: bool | None) -> StoreService:
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    kw = {} if enabled is None else {"coupon_checks_enabled": enabled}
    return StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), **kw)


def test_switch_off_keeps_the_snapshot_byte_for_byte(tmp_path):
    default = _service(tmp_path, planted_store(), enabled=None)
    off = _service(tmp_path, planted_store(), enabled=False)
    default.sync("acme")
    off.sync("acme")
    assert default.snapshot("acme") == off.snapshot("acme")
    snap = json.loads(off.snapshot("acme"))
    assert set(snap) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "coupon_uses" not in snap["coverage"] and cl.AGENT_ID not in snap["coverage"]["agents"]
    assert "coupon_checks" not in off.status("acme")            # switch off: main's status keys (integration X2)


def test_switch_on_adds_records_counts_coverage_and_a_ledger_count(tmp_path):
    on = _service(tmp_path, planted_store(), enabled=True)
    out = on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    assert out["snapshot_id"] == snap["snapshot_id"]
    assert snap["coverage"]["agents"][cl.AGENT_ID] == {"covered": True, "why": cl_cov_why()}
    cov = snap["coverage"]["coupon_uses"]
    assert cov["uses"] == len(snap["coupon_uses"]) == 150
    assert cov["left_out"] == {"cancelled": 1, "financial_status_voided": 1, "test_order": 1}
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["coupon_uses"]["uses"] == 150
    for rec in snap["coupon_uses"]:
        assert set(rec) == {"order_id", "placed_at", "code", "sole_code_discount_usd"}


def cl_cov_why() -> str:
    from store_connector.coupons import COVERAGE_WHY
    return COVERAGE_WHY


def test_more_uses_than_one_request_holds_sends_none_and_says_not_covered(tmp_path):
    many = [order(i, codes=[code_app("A", pct=10.0), code_app("B", pct=5.0)], created=NOW - timedelta(minutes=i))
            for i in range(1, 502)]
    svc = _service(tmp_path, many, enabled=True)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert snap["coupon_uses"] == [] and snap["coverage"]["coupon_uses"]["over_request_cap"] is True
    assert snap["coverage"]["agents"][cl.AGENT_ID]["covered"] is False


# ---- the route and the end-to-end path ---------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries code-use records (orchestrator-go is not wired yet:
    docs/rr/wiring-lane-l.md): the order agents on the orders, this check on the records, then the report input."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    r = client.post(ROUTE, json={"client_id": client_id, "as_of": snap["coverage"]["taken_at"],
                                 "coupon_uses": snap["coupon_uses"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def _wire(tmp_path, monkeypatch, nodes: list) -> StoreService:
    svc = _service(tmp_path, nodes, enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    return svc


def test_planted_store_end_to_end_finds_every_planted_case(client, tmp_path, monkeypatch):
    _wire(tmp_path, monkeypatch, planted_store())
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == cl.AGENT_ID]
    got = {f["entity_id"]: {"evidence_class": f["evidence_class"],
                            "amount_usd": (f["recoverable_value"] or {}).get("amount_usd"),
                            "period_label": f["period_label"]} for f in mine}
    assert got == EXPECTED_PLANTED
    assert all(f["leak_category"] == "coupon_leak" and f["entity_type"] == "discount_code" for f in mine)
    stacked = [f for f in scan["findings"] if f["agent_id"] == "discount-misuse-v1"]
    assert len(stacked) == 2                                    # the two stacked surge orders, not double counted
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == cl.AGENT_ID)
    assert row["covered"] and row["findings"] == 2
    assert row["estimated_usd_in_window"] == "494.66" and row["observed_usd_in_window"] is None
    assert row["findings_without_figure"] == 1
    assert not [p for p in rep["projections"] if p["agent_id"] == cl.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Discount codes used far above their usual rate | yes | 2 | — | est. $494.66 | — |" in md
    assert "### Discount codes used far above their usual rate — code `LEAKED20` (from 2026-10-18)" in md
    assert "**est. $494.66** · evidence ESTIMATED · labels attributed/low" in md
    assert "— code `REVIVE` (from 2026-10-16)" in md
    assert "quotable" not in md.split("code `LEAKED20`")[1].split("###")[0]


def test_clean_store_end_to_end_gives_zero_findings(client, tmp_path, monkeypatch):
    _wire(tmp_path, monkeypatch, clean_store())
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Discount codes used far above their usual rate | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md


def test_route_needs_auth_and_refuses_bad_input(client):
    body = {"client_id": "acme", "as_of": NOW.isoformat(), "coupon_uses": [u.model_dump(mode="json") for u in leak()]}
    assert client.post(ROUTE, json=body).status_code == 401
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    first = body["coupon_uses"][0]
    for bad in ({**body, "as_of": future}, {**body, "as_of": "2026-10-24T12:00:00"},
                {**body, "rules": {"surge_window_days": 0}}, {**body, "rules": {"unknown": 1}},
                {**body, "client_id": "a|b"}, {**body, "coupon_uses": [{**first, "code": ""}]},
                {**body, "coupon_uses": [first] * 1001}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (str(bad)[:200], r.text[:300])


def test_two_different_rows_for_one_order_and_code_are_refused(client):
    rows = [u.model_dump(mode="json") for u in leak()]
    conflicting = {**rows[0], "sole_code_discount_usd": "99.00"}
    body = {"client_id": "acme", "as_of": NOW.isoformat(), "coupon_uses": rows + [rows[0]]}
    assert client.post(ROUTE, json=body, headers=AUTH).status_code == 200
    r = client.post(ROUTE, json={**body, "coupon_uses": rows + [conflicting]}, headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "agent_value_error"
