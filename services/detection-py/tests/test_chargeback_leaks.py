"""Lane O: the chargeback-leaks check (docs/rr/chargeback-leaks.md). Builder's tests; fake data only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/chargeback-leaks/detect (and
the order agents) -> /correlation/overlaps -> rr_report.build_report / render_markdown, with both switches on; and
both switches off, byte for byte against a service built as on main."""

from __future__ import annotations

import hashlib
import itertools
import json
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _chargeback_fixtures import (UNTRACKED, DisputeShopify, clean_store, detail, dorder, gid, planted_store,
                                  summary, tracked)
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, write_connections, write_secret
from agents import chargeback_leaks as cb
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.config import dispute_checks_enabled
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import EvidenceClass, LeakCategory
from zbm_schema.chargebacks import DisputeKind, DisputeReason, DisputeRecord, DisputeStatus, Fulfilment

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/chargeback-leaks/detect"
MAIN_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"   # base 87e98a58


def _rec(n: int = 1, *, order: int = 1, kind=DisputeKind.CHARGEBACK, status=DisputeStatus.LOST,
         reason=DisputeReason.GENERAL, amount: str | None = "100.00", sent: date | None = None,
         due: date | None = date(2026, 10, 10), refunded: str | None = "0.00", fulfilment=Fulfilment.TRACKED,
         initiated: datetime | None = None) -> DisputeRecord:
    return DisputeRecord(order_id=f"shopify-order-{order}", dispute_id=f"shopify-dispute-{n}", kind=kind,
                         status=status, reason=reason, amount_usd=Decimal(amount) if amount else None,
                         initiated_at=initiated or NOW - timedelta(days=20), evidence_due_by=due,
                         evidence_sent_on=sent, order_refunded_usd=Decimal(refunded) if refunded else None,
                         fulfilment=fulfilment)


def _detect(recs: list) -> list:
    return cb.detect(recs, client_id="acme", as_of=NOW)


# ---- the detector ------------------------------------------------------------------------------------------

def test_lost_without_evidence_is_estimated_at_the_lost_amount():
    (f,) = _detect([_rec(amount="123.45")])
    assert f.leak_category == LeakCategory.CHARGEBACK_DISPUTE and f.methodology_id == "cb_lost_uncontested"
    assert f.evidence_class == EvidenceClass.ESTIMATED and f.recoverable_value.amount_usd == Decimal("123.45")
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("attributed", "low")
    assert "$123.45" in f.cause_description and "Estimate" in f.cause_description
    assert hallucination_check(f) is None
    assert f.customer_id == "not-collected" and f.entity_type.value == "order" and f.period_label is None


def test_lost_with_evidence_and_tracking_is_not_a_leak():
    assert _detect([_rec(sent=date(2026, 10, 5))]) == []


@pytest.mark.parametrize("refunded,amount", [("30.00", "80.00"), ("200.00", "80.00"), ("80.00", "80.00")])
def test_refunded_and_lost_has_no_figure_because_the_refund_is_not_tied_to_the_dispute(refunded, amount):
    """AEGIS round 1 (CB-T1 / Q-O5): was "capped at the smaller of refund and lost amount"; now no figure at all."""
    (f,) = _detect([_rec(amount=amount, refunded=refunded, sent=date(2026, 10, 5))])
    assert f.methodology_id == "cb_refunded_and_lost" and f.recoverable_value is None
    assert f.evidence_class == EvidenceClass.UNKNOWN and "$" not in f.cause_description
    assert hallucination_check(f) is None


def test_item_not_received_lost_on_an_untracked_order_even_with_evidence():
    rec = _rec(reason=DisputeReason.PRODUCT_NOT_RECEIVED, fulfilment=Fulfilment.UNTRACKED, sent=date(2026, 10, 5),
               amount="45.50")
    (f,) = _detect([rec])
    assert f.methodology_id == "cb_inr_untracked" and f.recoverable_value.amount_usd == Decimal("45.50")
    assert "without a tracking number" in f.cause_description


@pytest.mark.parametrize("fulfilment", [Fulfilment.TRACKED, Fulfilment.UNKNOWN, Fulfilment.UNFULFILLED])
def test_item_not_received_is_not_blamed_on_tracking_unless_shipped_untracked(fulfilment):
    rec = _rec(reason=DisputeReason.PRODUCT_NOT_RECEIVED, fulfilment=fulfilment, sent=date(2026, 10, 5))
    assert _detect([rec]) == []


def test_two_lost_chargebacks_on_one_order_give_one_finding_with_the_larger_amount_never_the_sum():
    four = [_rec(1, amount="60.00"), _rec(2, amount="70.00"), _rec(3, amount="5.00"), _rec(4, amount="1.00")]
    for recs in itertools.permutations(four):
        (f,) = _detect(list(recs))
        assert f.recoverable_value.amount_usd == Decimal("70.00")
        assert "shopify-dispute-2" in f.cause_description and "shopify-dispute-1 (lost)" in f.cause_description
        assert "and 1 more" in f.cause_description and "$130" not in f.cause_description


def test_open_disputes_carry_no_figure_due_and_overdue():
    due = _detect([_rec(status=DisputeStatus.NEEDS_RESPONSE, due=date(2026, 10, 24))])[0]
    over = _detect([_rec(status=DisputeStatus.NEEDS_RESPONSE, due=date(2026, 10, 23))])[0]
    assert (due.methodology_id, over.methodology_id) == ("cb_response_due", "cb_response_overdue")
    for f in (due, over):
        assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
        assert "$" not in f.cause_description and hallucination_check(f) is None
    assert "respond by 2026-10-24" in due.cause_description


def test_open_inquiry_needs_a_response_too_but_a_lost_inquiry_is_not_money_taken_back():
    (f,) = _detect([_rec(kind=DisputeKind.INQUIRY, status=DisputeStatus.NEEDS_RESPONSE, due=date(2026, 11, 1))])
    assert f.methodology_id == "cb_response_due" and "inquiry" in f.cause_description
    assert _detect([_rec(kind=DisputeKind.INQUIRY)]) == []


@pytest.mark.parametrize("status", [DisputeStatus.WON, DisputeStatus.UNDER_REVIEW, DisputeStatus.ACCEPTED,
                                    DisputeStatus.CHARGE_REFUNDED])
def test_won_under_review_accepted_and_charge_refunded_give_nothing(status):
    assert _detect([_rec(status=status)]) == []


def test_lost_without_a_usd_amount_is_reported_without_a_figure():
    (f,) = _detect([_rec(amount=None)])
    assert f.methodology_id == "cb_lost_no_amount" and f.recoverable_value is None and "$" not in f.cause_description


def test_open_dispute_is_named_on_a_finding_with_a_figure_and_never_counted():
    recs = [_rec(1, amount="50.00"), _rec(2, status=DisputeStatus.NEEDS_RESPONSE, due=date(2026, 11, 2))]
    (f,) = _detect(recs)
    assert f.recoverable_value.amount_usd == Decimal("50.00")
    assert "shopify-dispute-2 on this order still needs a response by 2026-11-02" in f.cause_description


def test_a_dispute_initiated_after_the_read_is_not_seen_and_naive_as_of_is_refused():
    assert _detect([_rec(initiated=NOW + timedelta(seconds=1))]) == []
    with pytest.raises(ValueError):
        cb.detect([], client_id="acme", as_of=NOW.replace(tzinfo=None))


def test_no_figure_ever_exceeds_money_that_moved_random_orders():
    rng = random.Random(17)
    for _ in range(400):
        recs = []
        refunded = rng.choice([None, "0.00", "5.00", "500.00"])      # one order: one recorded refund total
        for i in range(rng.randint(1, 4)):
            recs.append(_rec(i, order=1, kind=rng.choice(list(DisputeKind)), status=rng.choice(list(DisputeStatus)),
                             reason=rng.choice([DisputeReason.GENERAL, DisputeReason.PRODUCT_NOT_RECEIVED]),
                             amount=rng.choice([None, "0.01", "10.00", "99.99", "250.00"]),
                             sent=rng.choice([None, date(2026, 10, 5)]),
                             refunded=refunded,
                             fulfilment=rng.choice(list(Fulfilment)), due=rng.choice([None, date(2026, 10, 1),
                                                                                       date(2026, 11, 1)])))
        found = _detect(recs)
        assert len(found) <= 1
        moved = [r.amount_usd for r in recs if r.kind == DisputeKind.CHARGEBACK and r.status == DisputeStatus.LOST
                 and r.amount_usd is not None]
        for f in found:
            assert hallucination_check(f) is None
            if f.recoverable_value is None:
                continue
            amount = f.recoverable_value.amount_usd
            assert moved and amount <= max(moved)
            if f.methodology_id == "cb_refunded_and_lost":
                assert amount <= recs[0].order_refunded_usd
        shuffled = recs[:]
        rng.shuffle(shuffled)
        a = [x.model_dump(exclude={"detected_at"}) for x in found]
        assert a == [x.model_dump(exclude={"detected_at"}) for x in _detect(shuffled)]


# ---- the connector: switches, scopes, records ----------------------------------------------------------------

def _service(tmp_path, orders: list, details: dict, *, env: bool, flag: bool, scopes=None, fake=None,
             base: bool = False, **fake_kw) -> tuple[StoreService, DisputeShopify]:
    fake = fake or DisputeShopify(orders=orders, details=details,
                                  **({"scopes": scopes} if scopes else {}), **fake_kw)
    tok = write_secret(tmp_path, "t", TOKEN)
    c = conn("acme", "acme-store", tok)
    if flag:
        c["dispute_reads"] = True
    kw = {} if base else {"dispute_checks_enabled": env}
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", **kw)
    return svc, fake


def test_main_orders_query_is_unchanged():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == MAIN_ORDERS_QUERY_SHA256
    assert m.ORDERS_QUERY_DISPUTES != m.ORDERS_QUERY and "disputes { id initiatedAs status }" in m.ORDERS_QUERY_DISPUTES
    for q in (m.ORDERS_QUERY_DISPUTES, m.DISPUTES_QUERY):
        for forbidden in m.FORBIDDEN_FIELDS:
            assert f" {forbidden} " not in q and f"{{ {forbidden}" not in q, forbidden


@pytest.mark.parametrize("env,flag", [(False, False), (False, True), (True, False)])
def test_either_switch_off_is_byte_identical_to_main(tmp_path, env, flag):
    orders, details, _ = planted_store()
    main_dir, lane_dir = tmp_path / "main", tmp_path / "lane"
    main_dir.mkdir()
    lane_dir.mkdir()
    main, main_fake = _service(main_dir, orders, details, env=False, flag=False, base=True, scopes=("read_orders",))
    lane, lane_fake = _service(lane_dir, orders, details, env=env, flag=flag, scopes=("read_orders",))
    assert main.sync("acme") == lane.sync("acme")
    assert main.snapshot("acme") == lane.snapshot("acme")
    assert main.status("acme") == lane.status("acme") and "dispute_checks" not in lane.status("acme")
    assert main._ledger.events == lane._ledger.events
    assert [b["query"] for b in lane_fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY, m.ORDERS_QUERY]
    assert lane_fake.dispute_batches == []


def test_switch_on_requires_the_dispute_scope_and_still_refuses_write_and_excess(tmp_path):
    orders, details, _ = planted_store()
    for scopes, code in ((("read_orders",), "STORE_SCOPE_MISSING"),
                         (("read_orders", "read_shopify_payments_disputes", "write_orders"),
                          "STORE_TOKEN_HAS_WRITE_SCOPE"),
                         (("read_orders", "read_shopify_payments_disputes", "read_customers"),
                          "STORE_TOKEN_EXCESS_SCOPE")):
        svc, fake = _service(tmp_path, orders, details, env=True, flag=True, scopes=scopes)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == code
        assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY]     # no order was read
    # off, the dispute scope is an excess scope exactly as on main
    with pytest.raises(StoreError) as e:
        sc.check_scopes({"read_orders", "read_shopify_payments_disputes"})
    assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"


def test_switch_reads_from_the_environment():
    assert dispute_checks_enabled({"RR_STORE_DISPUTE_CHECKS_ENABLED": "1"})
    for v in ("", "0", "true", "yes", " 2"):
        assert not dispute_checks_enabled({"RR_STORE_DISPUTE_CHECKS_ENABLED": v})
    assert not dispute_checks_enabled({})


def test_switch_on_builds_records_counts_and_coverage_without_any_tracking_number(tmp_path):
    orders, details, _ = planted_store()
    svc, fake = _service(tmp_path, orders, details, env=True, flag=True)
    svc.sync("acme")
    body = svc.snapshot("acme")
    snap = json.loads(body)
    cov = snap["coverage"]["disputes"]
    assert snap["coverage"]["agents"][cb.AGENT_ID]["covered"] is True
    assert cov["disputes_seen"] == 18 and cov["disputes_read"] == len(snap["disputes"]) == 18
    assert cov["unread"] == {} and cov["read_failed"] is None and cov["left_out"] == {"test_order": 1}
    assert cov["repeat_skus"] == [{"sku": "SKU-HOT", "disputed_orders": 3}] and cov["inr_untracked"] == 2
    assert cov["without_exact_amount"] == 1 and cov["dispute_fees"] == "not_read"
    assert b"TRK-TEST" not in body
    assert svc.status("acme")["dispute_checks"] is True
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"][0]["payload"]
    assert done["disputes"]["disputes_read"] == 18 and done["disputes"]["repeat_skus"] == 1
    assert "TRK-TEST" not in json.dumps(svc._ledger.events) and "SKU-HOT" not in json.dumps(svc._ledger.events)
    assert [len(b) for b in fake.dispute_batches] == [18]
    for rec in snap["disputes"]:
        assert set(rec) == set(DisputeRecord.model_fields)


def _unread_case(tmp_path, details_change):
    orders = [dorder(1, disputes=[summary(1)]), dorder(2, disputes=[summary(2)])]
    details = {gid(1): detail(1, 1), gid(2): detail(2, 2)}
    details_change(orders, details)
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True)
    svc.sync("acme")
    return json.loads(svc.snapshot("acme"))


@pytest.mark.parametrize("change,reason", [
    (lambda o, d: d.pop(gid(2)), "not_returned"),
    (lambda o, d: d.__setitem__(gid(2), {"__typename": "Order"}), "not_returned"),
    (lambda o, d: d.__setitem__(gid(2), detail(2, 2, order_id="9999")), "order_mismatch"),
    (lambda o, d: d.__setitem__(gid(2), {**detail(2, 2), "order": None}), "order_mismatch"),
    (lambda o, d: d.__setitem__(gid(2), detail(2, 2, status="PARKED")), "unknown_value"),
    (lambda o, d: d.__setitem__(gid(2), detail(2, 2, kind="RETRIEVAL")), "unknown_value"),
    (lambda o, d: d.__setitem__(gid(2), detail(2, 2, due="2026-02-30")), "unknown_value"),
    (lambda o, d: d.__setitem__(gid(2), detail(2, 2, sent="2020-01-01")), "schema_refused"),
    (lambda o, d: o[1]["disputes"].__setitem__(0, {**summary(2), "id": "gid://shopify/Dispute/2"}),
     "id_not_readable"),
])
def test_a_dispute_that_cannot_be_read_is_counted_and_disclosed_never_dropped(tmp_path, change, reason):
    snap = _unread_case(tmp_path, change)
    cov = snap["coverage"]["disputes"]
    assert cov["unread"] == {reason: 1} and cov["disputes_read"] == 1
    assert "partly: 1 of 2 disputes could not be read" in snap["coverage"]["agents"][cb.AGENT_ID]["why"]
    md = "\n".join(rr_report._dispute_lines(cov))
    assert "NOT COVERED: 1 disputes could not be read in full" in md


def test_too_many_disputes_on_one_order_and_over_the_sync_cap_are_disclosed(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_DISPUTES_PER_SYNC", 3)
    orders = [dorder(1, disputes=[summary(10 + i) for i in range(21)]),
              dorder(2, disputes=[summary(40 + i) for i in range(5)])]
    details = {gid(40 + i): detail(40 + i, 2) for i in range(5)}
    svc, fake = _service(tmp_path, orders, details, env=True, flag=True)
    svc.sync("acme")
    cov = json.loads(svc.snapshot("acme"))["coverage"]["disputes"]
    assert cov["unread"] == {"over_cap": 2, "too_many_on_order": 21} and cov["disputes_read"] == 3
    assert fake.dispute_batches == [[gid(40), gid(41), gid(42)]]


@pytest.mark.parametrize("code", ["ACCESS_DENIED", "SOMETHING_NEW"])
def test_a_failed_dispute_read_is_not_covered_but_the_orders_still_sync(tmp_path, client, monkeypatch, code):
    orders, details, _ = planted_store()
    svc, fake = _service(tmp_path, orders, details, env=True, flag=True, dispute_errors=[code])
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert [f for f in scan["findings"] if f["agent_id"] == cb.AGENT_ID] == []
    agent = scan["store_coverage"]["agents"][cb.AGENT_ID]
    assert agent["covered"] is False and "could not be read" in agent["why"]
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Chargebacks and disputes | NOT COVERED — the dispute details could not be read" in md
    assert "NOT COVERED: the dispute details could not be read" in md
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"][0]["payload"]
    assert done["disputes"]["read_failed"] in ("STORE_AUTH_REFUSED", "STORE_RESPONSE_INVALID")


def test_kill_switch_during_the_dispute_read_stops_the_whole_sync(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "DISPUTES_PER_REQUEST", 5)          # several batches: the switch is seen between them
    orders, details, _ = planted_store()
    kill = tmp_path / "KILL"
    fake = DisputeShopify(orders=orders, details=details, on_disputes=lambda: kill.touch())
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True, fake=fake)
    svc._kill_file = str(kill)
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_READS_DISABLED"


def test_no_dispute_on_any_order_asks_nothing_more_and_is_covered(tmp_path):
    svc, fake = _service(tmp_path, [dorder(n) for n in range(1, 4)], {}, env=True, flag=True)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert fake.dispute_batches == [] and snap["disputes"] == []
    assert snap["coverage"]["agents"][cb.AGENT_ID]["covered"] is True


def test_fulfilment_states(tmp_path):
    many = [{"trackingInfo": []}] * m.FULFILLMENTS_PER_ORDER
    orders = [dorder(1, disputes=[summary(1)], fulfillments=tracked()),
              dorder(2, disputes=[summary(2)], fulfillments=UNTRACKED),
              dorder(3, disputes=[summary(3)], fulfillments=[]),
              dorder(4, disputes=[summary(4)], fulfillments=many),
              dorder(5, disputes=[summary(5)], fulfillments=[{"trackingInfo": [{"number": "  "}]}])]
    details = {gid(n): detail(n, n) for n in range(1, 6)}
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True)
    svc.sync("acme")
    got = {r["order_id"]: r["fulfilment"] for r in json.loads(svc.snapshot("acme"))["disputes"]}
    assert got == {"shopify-order-5001": "tracked", "shopify-order-5002": "untracked",
                   "shopify-order-5003": "unfulfilled", "shopify-order-5004": "unknown",
                   "shopify-order-5005": "untracked"}


def test_turning_the_connection_flag_off_drops_the_held_snapshot(tmp_path):
    orders, details, _ = planted_store()
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True)
    svc.sync("acme")
    tok = write_secret(tmp_path, "t", TOKEN)
    write_connections(tmp_path, [conn("acme", "acme-store", tok)])
    with pytest.raises(StoreError) as e:
        svc.snapshot("acme")
    assert e.value.code == "NOT_SYNCED"


# ---- the route and the end-to-end path ---------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries dispute records (orchestrator-go does the same: see
    docs/rr/wiring-lane-o.md): the order agents on the orders, this agent on the disputes, correlation, report."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    if "disputes" in snap:
        r = client.post(ROUTE, json={"client_id": client_id, "as_of": snap["coverage"]["taken_at"],
                                     "disputes": snap["disputes"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def test_planted_store_end_to_end_finds_every_planted_case(tmp_path, client, monkeypatch):
    orders, details, expected = planted_store()
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == cb.AGENT_ID]
    got = {f["entity_id"]: (f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"),
                            f["methodology_id"]) for f in mine}
    assert got == expected
    assert all(f["leak_category"] == "chargeback_dispute" for f in mine)
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == cb.AGENT_ID)
    assert row["covered"] and row["findings"] == 8 and row["observed_usd_in_window"] is None
    assert row["estimated_usd_in_window"] == "260.50" and row["findings_without_figure"] == 4
    assert not [p for p in rep["projections"] if p["agent_id"] == cb.AGENT_ID]
    assert "shopify-order-5014" in rep["overlapping_entities"]
    md = rr_report.render_markdown(rep)
    assert "| Chargebacks and disputes | yes | 8 | — | est. $260.50 | — |" in md
    assert "### Chargebacks and disputes — order `shopify-order-5001`" in md
    assert "**est. $120.00** · evidence ESTIMATED · labels attributed/low" in md
    assert "The chargeback check found 18 disputes on 17 orders in the window and read 18 of them." in md
    assert "SKU SKU-HOT on 3 disputed orders" in md and "Dispute fees are not read" in md
    assert "2 item-not-received disputes are on orders shipped without a tracking number." in md
    assert "$260.50" not in md.split("## Findings")[1]          # the column total is never a headline figure


def test_clean_store_end_to_end_gives_zero_findings(tmp_path, client, monkeypatch):
    orders, details = clean_store()
    svc, _ = _service(tmp_path, orders, details, env=True, flag=True)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Chargebacks and disputes | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md and "NOT COVERED: " not in md


def test_switch_off_end_to_end_the_report_has_no_chargeback_row(tmp_path, client, monkeypatch):
    orders, details, _ = planted_store()
    svc, _ = _service(tmp_path, orders, details, env=False, flag=True, scopes=("read_orders",))
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    md = rr_report.render_markdown(rr_report.build_report(_scan(client, "acme")))
    assert "Chargebacks" not in md and "chargeback" not in md


def _body(*recs) -> dict:
    return {"client_id": "acme", "as_of": NOW.isoformat(), "disputes": [r.model_dump(mode="json") for r in recs]}


def test_route_needs_auth_and_refuses_bad_input(client):
    body = _body(_rec())
    assert client.post(ROUTE, json=body).status_code == 401
    assert client.post(ROUTE, json=body, headers=AUTH).status_code == 200
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    rec = body["disputes"][0]
    for bad in ({**body, "as_of": future}, {**body, "as_of": "2026-10-24T12:00:00"}, {**body, "client_id": "a|b"},
                {**body, "extra": 1}, {**body, "disputes": [{**rec, "evidence_due_by": 1760000000}]},
                {**body, "disputes": [{**rec, "amount_usd": "0.00"}]},
                {**body, "disputes": [{**rec, "amount_usd": "1.001"}]},
                {**body, "disputes": [{**rec, "status": "PARKED"}]},
                {**body, "disputes": [{**rec, "tracking_number": "TRK-1"}]}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)


def test_route_drops_an_exact_repeat_and_refuses_two_rows_with_one_dispute_id(client):
    a, b = _rec(amount="10.00"), _rec(amount="11.00")
    r = client.post(ROUTE, json=_body(a, a), headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    r = client.post(ROUTE, json=_body(a, b), headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "duplicate_entity"
    other_order = _rec(order=2, amount="10.00")
    r = client.post(ROUTE, json=_body(a, other_order), headers=AUTH)
    assert r.status_code == 422
