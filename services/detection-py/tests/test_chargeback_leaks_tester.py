"""Lane O (chargeback-leaks-v1): independent adversarial and end-to-end tests by the tester (eng-leak-20).

Written from the spec (docs/rr/chargeback-leaks.md) and the builder's claims, not from the builder's tests. Fake data
only: no real shop, person, card or tracking number; no network. Defects are pinned as ``xfail(strict=True)`` with
their finding id in /home/claude/briefs/chargeback-findings.md (CB-T<n>), so the suite stays green while the defect
stands and turns red the moment it is fixed (then the marker is removed).

Paths exercised: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/chargeback-leaks/detect ->
/correlation/overlaps -> rr_report.build_report / render_markdown; and the detector and connector directly.
"""

from __future__ import annotations

import itertools
import json
import logging
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _chargeback_fixtures import DisputeShopify, detail, dorder, gid, planted_store, summary, tracked
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, write_connections, write_secret
from agents import chargeback_leaks as cb
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import EntityType, EvidenceClass, LabeledValue, LeakCategory, ValueClassification, new_finding
from zbm_schema import CauseCertainty, DecisionConfidence
from zbm_schema.chargebacks import DisputeKind, DisputeReason, DisputeRecord, DisputeStatus, Fulfilment

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/chargeback-leaks/detect"
PII_TRACKING = "ZZPIITRK7781000555"          # a fake tracking number used only to prove it is never kept


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def rec(n: int, *, order: int = 1, kind: DisputeKind = DisputeKind.CHARGEBACK,
        status: DisputeStatus = DisputeStatus.LOST, reason: DisputeReason = DisputeReason.GENERAL,
        amount: str | None = "100.00", sent: date | None = None, due: date | None = date(2026, 10, 10),
        refunded: str | None = "0.00", fulfilment: Fulfilment = Fulfilment.TRACKED,
        initiated: datetime | None = None) -> DisputeRecord:
    """A dispute record as the connector would build it."""
    return DisputeRecord(order_id=f"shopify-order-{order}", dispute_id=f"shopify-dispute-{n}", kind=kind,
                         status=status, reason=reason, amount_usd=Decimal(amount) if amount else None,
                         initiated_at=initiated or NOW - timedelta(days=20), evidence_due_by=due,
                         evidence_sent_on=sent, order_refunded_usd=Decimal(refunded) if refunded else None,
                         fulfilment=fulfilment)


def detect(recs: list, as_of: datetime = NOW) -> list:
    return cb.detect(recs, client_id="acme", as_of=as_of)


def service(tmp_path, orders: list, details: dict, *, fake: DisputeShopify | None = None,
            **budget) -> tuple[StoreService, DisputeShopify]:
    """Both switches on (the environment flag and the connection's dispute_reads)."""
    fake = fake or DisputeShopify(orders=orders, details=details)
    tok = write_secret(tmp_path, "t", TOKEN)
    c = conn("acme", "acme-store", tok, **budget)
    c["dispute_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", dispute_checks_enabled=True)
    return svc, fake


def scan(client: TestClient, client_id: str = "acme", extra_findings: list | None = None) -> dict:
    """What orchestrator-go's RunFullScan does with a snapshot that carries disputes (docs/rr/wiring-lane-o.md)."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings: list = []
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
    findings += extra_findings or []
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    cov = json.loads(json.dumps(snap["coverage"]))
    for f in extra_findings or []:          # a stand-in lane's check is listed as covered, as its own snapshot would
        cov["agents"].setdefault(f["agent_id"], {"covered": True, "why": "stand-in for the overlap test"})
    return {"scan_id": "2" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": cov, "_snap": snap}


def mine(scan_: dict) -> dict:
    return {f["entity_id"]: f for f in scan_["findings"] if f["agent_id"] == cb.AGENT_ID}


# ==== money: never above money that moved, never a sum ======================================================

def test_inquiry_that_became_a_chargeback_is_counted_once():
    recs = [rec(1, kind=DisputeKind.INQUIRY, amount="100.00"), rec(2, amount="100.00")]
    (f,) = detect(recs)
    assert f.recoverable_value.amount_usd == Decimal("100.00")
    assert "$200" not in f.cause_description


def test_three_lost_chargebacks_on_one_order_never_sum():
    recs = [rec(1, amount="40.00"), rec(2, amount="40.00"), rec(3, amount="40.00")]
    (f,) = detect(recs)
    assert f.recoverable_value.amount_usd == Decimal("40.00")
    assert "$80" not in f.cause_description and "$120" not in f.cause_description


def test_refunded_and_lost_figure_is_capped_at_refund_even_when_lost_is_bigger_qo5():
    """Q-O5: $100 order of two $50 items; a $50 refund for item A; a $50 chargeback for item B lost. Nothing was paid
    twice, yet CB-2 fires; the cap keeps the figure at $50.00 (not $100). Recorded as CB-T1 (dollars), Q-O5 open."""
    (f,) = detect([rec(1, amount="50.00", refunded="50.00", sent=date(2026, 10, 5))])
    assert f.methodology_id == "cb_refunded_and_lost"
    assert f.recoverable_value.amount_usd == Decimal("50.00")
    assert "may have been paid back twice" in f.cause_description and "Estimate" in f.cause_description


def test_a_tiny_refund_turns_a_100_dollar_uncontested_loss_into_a_one_cent_figure():
    """CB-2 outranks CB-1: a lost, never-answered $100.00 chargeback on an order with a $0.01 refund is reported as
    'paid twice, at most $0.01', and the uncontested loss is not mentioned (CB-T3, Low: under-statement)."""
    (f,) = detect([rec(1, amount="100.00", refunded="0.01")])
    assert f.methodology_id == "cb_refunded_and_lost" and f.recoverable_value.amount_usd == Decimal("0.01")


@pytest.mark.parametrize("seed", range(6))
def test_random_orders_never_exceed_the_largest_lost_chargeback_or_the_refund(seed):
    rng = random.Random(seed)
    recs = []
    n = 0
    for order_no in range(1, 120):
        refunded = rng.choice([None, "0.00", "0.01", "25.00", "500.00"])
        fulfil = rng.choice(list(Fulfilment))
        for _ in range(rng.randint(1, 5)):
            n += 1
            days = rng.randint(-3, 40)
            recs.append(rec(n, order=order_no, kind=rng.choice(list(DisputeKind)),
                            status=rng.choice(list(DisputeStatus)), reason=rng.choice(list(DisputeReason)),
                            amount=rng.choice([None, "0.01", "19.99", "100.00", "999.95"]),
                            sent=rng.choice([None, date(2026, 10, 5)]) if days >= 19 else None,
                            due=rng.choice([None, date(2026, 10, 1), date(2026, 10, 24), date(2026, 11, 2)]),
                            refunded=refunded, fulfilment=fulfil,
                            initiated=NOW - timedelta(days=days)))
    findings = detect(recs)
    by_order: dict = {}
    for r in recs:
        if r.initiated_at <= NOW:
            by_order.setdefault(r.order_id, []).append(r)
    assert len({f.entity_id for f in findings}) == len(findings)          # one finding per order
    for f in findings:
        assert hallucination_check(f) is None
        lost = [r for r in by_order[f.entity_id] if r.kind == DisputeKind.CHARGEBACK and r.status == DisputeStatus.LOST]
        if f.recoverable_value is None:
            assert f.evidence_class == EvidenceClass.UNKNOWN and "$" not in f.cause_description
            continue
        amt = f.recoverable_value.amount_usd
        assert f.evidence_class == EvidenceClass.ESTIMATED
        assert lost, "a figure without a lost chargeback"
        assert amt <= max(r.amount_usd for r in lost if r.amount_usd is not None)
        if f.methodology_id == "cb_refunded_and_lost":
            assert amt <= lost[0].order_refunded_usd
        # a figure is one dispute's amount (or the refund cap), never a sum of two
        singles = {r.amount_usd for r in lost if r.amount_usd is not None} | {lost[0].order_refunded_usd}
        assert amt in singles
    # input order never changes the answer
    shuffled = recs[:]
    rng.shuffle(shuffled)
    strip = [f.model_dump(exclude={"detected_at"}) for f in findings]
    assert strip == [f.model_dump(exclude={"detected_at"}) for f in detect(shuffled)]


def test_a_dispute_initiated_after_the_snapshot_is_ignored():
    assert detect([rec(1, initiated=NOW + timedelta(seconds=1))]) == []


@pytest.mark.xfail(strict=True, reason="CB-T4: overdue is judged on as_of's own calendar date, not its UTC date")
def test_overdue_uses_the_utc_date_of_as_of_even_when_as_of_has_another_offset():
    """Spec: 'due date before as_of's UTC date'. 2026-10-23T20:00-08:00 is 2026-10-24T04:00Z, so a response due
    2026-10-23 is overdue."""
    as_of = datetime(2026, 10, 23, 20, 0, tzinfo=timezone(timedelta(hours=-8)))
    (f,) = detect([rec(1, status=DisputeStatus.NEEDS_RESPONSE, due=date(2026, 10, 23))], as_of=as_of)
    assert f.methodology_id == "cb_response_overdue"


def test_route_finding_ids_are_stable_on_replay_and_under_permutation(client):
    recs = [rec(1, order=1), rec(2, order=1, amount="5.00"), rec(3, order=2, status=DisputeStatus.NEEDS_RESPONSE)]
    bodies = [{"client_id": "acme", "as_of": NOW.isoformat(), "disputes": [r.model_dump(mode="json") for r in p]}
              for p in itertools.permutations(recs)]
    answers = []
    for b in bodies + bodies[:1]:
        r = client.post(ROUTE, json=b, headers=AUTH)
        assert r.status_code == 200, r.text
        answers.append(sorted((f["finding_id"], f["methodology_id"], json.dumps(f["recoverable_value"]))
                              for f in r.json()["findings"]))
    assert all(a == answers[0] for a in answers) and len(answers[0]) == 2


# ==== the connector: hidden failures, malformed answers, whole-sync failures ====================================

def _many_orders(k: int) -> tuple[list, dict]:
    orders = [dorder(n, disputes=[summary(1000 + n)]) for n in range(1, k + 1)]
    details = {gid(1000 + n): detail(1000 + n, n, amount="10.00") for n in range(1, k + 1)}
    return orders, details


def test_a_dispute_read_cut_short_on_the_second_page_keeps_nothing_and_says_not_covered(tmp_path, client,
                                                                                         monkeypatch):
    """60 disputes -> two batches (50 + 10). The second answers an unknown error: batch 1's 50 records must not be
    shown as a clean, covered read; the orders still sync."""
    orders, details = _many_orders(60)
    fake = DisputeShopify(orders=orders, details=details)
    real = fake.handle

    def second_batch_fails(request):
        body = json.loads(request.content)
        if body["query"] == m.DISPUTES_QUERY and len(fake.dispute_batches) == 1:
            fake.dispute_batches.append(list(body["variables"]["ids"]))
            return fake.json({"errors": [{"message": "x", "extensions": {"code": "SOMETHING_NEW"}}]})
        return real(request)

    fake.handle = second_batch_fails
    svc, _ = service(tmp_path, orders, details, fake=fake)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    s = scan(client)
    assert len(fake.dispute_batches) == 2
    assert s["_snap"]["disputes"] == [] and len(s["_snap"]["orders"]) == 60
    assert mine(s) == {}
    agent = s["store_coverage"]["agents"][cb.AGENT_ID]
    assert agent["covered"] is False
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "NOT COVERED: the dispute details could not be read (STORE\\_RESPONSE\\_INVALID)" in md


@pytest.mark.parametrize("answer", [
    {"data": None},
    {"data": {"nodes": None}},
    {"data": {"nodes": [{"__typename": "ShopifyPaymentsDispute", "id": gid(1001)}]}},          # fields missing
    {"data": {"nodes": [{**detail(1001, 1), "customer": {"email": "a@example.com"}}]}},     # a field not asked
    {"data": {"nodes": [{**detail(1001, 1), "initiatedAt": "2026-10-01T00:00:00"}]}},       # no offset
    {"data": {"nodes": [{**detail(1001, 1), "reasonDetails": {"reason": "reason 9"}}]}},    # not an enum text
    {"data": {"nodes": []}},                                                                # too few
])
def test_a_malformed_disputes_answer_fails_the_check_closed_and_the_orders_still_sync(tmp_path, answer):
    orders, details = _many_orders(1)
    fake = DisputeShopify(orders=orders, details=details)
    real = fake.handle

    def malformed(request):
        if json.loads(request.content)["query"] == m.DISPUTES_QUERY:
            return fake.json(answer)
        return real(request)

    fake.handle = malformed
    svc, _ = service(tmp_path, orders, details, fake=fake)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert snap["disputes"] == [] and len(snap["orders"]) == 1
    assert snap["coverage"]["agents"][cb.AGENT_ID]["covered"] is False
    assert snap["coverage"]["disputes"]["read_failed"]


def test_cost_budget_spent_by_the_orders_read_leaves_the_check_not_covered(tmp_path, monkeypatch):
    import _chargeback_fixtures
    real_cost = _chargeback_fixtures.cost
    monkeypatch.setattr(_chargeback_fixtures, "cost", lambda **kw: real_cost(requested=1000, actual=1000))
    orders, details = _many_orders(3)
    svc, fake = service(tmp_path, orders, details, max_cost_points=1000)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert fake.dispute_batches == []
    assert snap["coverage"]["disputes"]["read_failed"] == "STORE_COST_BUDGET_EXHAUSTED"
    assert snap["coverage"]["agents"][cb.AGENT_ID]["covered"] is False and len(snap["orders"]) == 3


def test_unknown_dispute_status_is_disclosed_and_the_check_says_partly(tmp_path, client, monkeypatch):
    orders, details = _many_orders(2)
    details[gid(1002)] = detail(1002, 2, status="PREARBITRATION")
    svc, _ = service(tmp_path, orders, details)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    s = scan(client)
    assert list(mine(s)) == ["shopify-order-5001"]
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "NOT COVERED: 1 disputes could not be read in full (1 an unknown status, type or date)" in md
    assert "partly: 1 of 2 disputes" in s["store_coverage"]["agents"][cb.AGENT_ID]["why"]


@pytest.mark.xfail(strict=True, reason="CB-T2: one order with 51+ disputes fails the whole orders read (no scan)")
def test_an_order_with_51_disputes_does_not_stop_the_orders_from_syncing(tmp_path):
    orders = [dorder(1, disputes=[summary(10 + i) for i in range(51)]), dorder(2, disputes=[summary(99)])]
    details = {gid(99): detail(99, 2)}
    svc, _ = service(tmp_path, orders, details)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert len(snap["orders"]) == 2 and snap["coverage"]["disputes"]["unread"] == {"too_many_on_order": 51}


@pytest.mark.xfail(strict=True, reason="CB-T2: an unexpected dispute summary status text fails the whole orders read")
def test_an_odd_dispute_summary_status_does_not_stop_the_orders_from_syncing(tmp_path):
    orders, details = _many_orders(2)
    orders[1]["disputes"][0]["status"] = "LOST_V2"          # an enum value with a digit is legal GraphQL
    svc, _ = service(tmp_path, orders, details)
    svc.sync("acme")
    assert len(json.loads(svc.snapshot("acme"))["orders"]) == 2


@pytest.mark.xfail(strict=True, reason="CB-T2: a tracking number over 255 characters fails the whole orders read")
def test_a_long_tracking_number_does_not_stop_the_orders_from_syncing(tmp_path):
    orders, details = _many_orders(2)
    orders[0]["fulfillments"] = tracked("Z" * 256)
    svc, _ = service(tmp_path, orders, details)
    svc.sync("acme")
    assert len(json.loads(svc.snapshot("acme"))["orders"]) == 2


def test_a_failed_sync_caused_by_a_tracking_number_never_records_it(tmp_path, caplog):
    orders, details = _many_orders(1)
    orders[0]["fulfillments"] = tracked(PII_TRACKING * 15)          # 270 chars: refused by the order model
    svc, _ = service(tmp_path, orders, details)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert PII_TRACKING not in str(e.value) and PII_TRACKING not in repr(e.value)
    assert PII_TRACKING not in json.dumps(svc._ledger.events) and PII_TRACKING not in caplog.text


@pytest.mark.xfail(strict=True, reason="CB-T5: a dispute listed twice on one order is kept and counted twice")
def test_a_dispute_listed_twice_on_one_order_is_one_record(tmp_path):
    orders, details = _many_orders(1)
    orders[0]["disputes"] = [summary(1001), summary(1001)]
    svc, _ = service(tmp_path, orders, details)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert [r["dispute_id"] for r in snap["disputes"]] == ["shopify-dispute-1001"]
    assert snap["coverage"]["disputes"]["disputes_read"] == 1


# ==== PII: tracking numbers and customer data nowhere ========================================================

def test_tracking_numbers_never_reach_snapshot_ledger_status_findings_report_or_logs(tmp_path, client, monkeypatch,
                                                                                    caplog):
    caplog.set_level(logging.DEBUG)
    orders, details, _ = planted_store()
    for o in orders:
        if o["fulfillments"] and o["fulfillments"][0]["trackingInfo"]:
            o["fulfillments"] = tracked(PII_TRACKING)
    svc, fake = service(tmp_path, orders, details)
    monkeypatch.setattr(api, "STORE", svc)
    sync = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    status = client.get("/stores/acme/status", headers=AUTH)
    s = scan(client)
    md = rr_report.render_markdown(rr_report.build_report(s))
    blobs = [sync.text, status.text, json.dumps(s), md, json.dumps(svc._ledger.events), caplog.text]
    assert any(PII_TRACKING in json.dumps(n) for n in orders)          # it was really in the store's answer
    for blob in blobs:
        assert PII_TRACKING not in blob
    for q in (m.ORDERS_QUERY_DISPUTES, m.DISPUTES_QUERY):
        for word in ("email", "phone", "customer", "Address", "firstName", "lastName", "evidence {", "note"):
            assert word not in q, word
    for r in s["_snap"]["disputes"]:
        assert set(r) == set(DisputeRecord.model_fields)


# ==== overlap with Lane J (refunds) and discount misuse: marked, never added =================================

def _lane_j_finding(order_id: str, amount: str) -> dict:
    """A stand-in for a refund-anomalies-v1 finding on the same order (Lane J is not in this base)."""
    f = new_finding(client_id="acme", agent_id="refund-anomalies-v1", entity_type=EntityType.ORDER,
                    entity_id=order_id, leak_category=LeakCategory.CHARGEBACK_DISPUTE, customer_id="not-collected",
                    cause_certainty=CauseCertainty.NAMED,
                    cause_description=f"Refund of ${amount} on this order exceeds what the line was sold for.",
                    recoverable_value=LabeledValue(amount_usd=Decimal(amount),
                                                   classification=ValueClassification.ATTRIBUTED,
                                                   confidence=DecisionConfidence.LOW),
                    evidence_class=EvidenceClass.ESTIMATED, methodology_id="r1_stand_in",
                    methodology="Stand-in for Lane J R1, used only to test the overlap marking.")
    return json.loads(f.model_dump_json())


def test_a_refunded_and_lost_order_also_flagged_by_refunds_is_marked_do_not_add(tmp_path, client, monkeypatch):
    orders, details, _ = planted_store()
    svc, _ = service(tmp_path, orders, details)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    s = scan(client, extra_findings=[_lane_j_finding("shopify-order-5002", "30.00")])
    cb2 = mine(s)["shopify-order-5002"]
    assert cb2["methodology_id"] == "cb_refunded_and_lost" and cb2["recoverable_value"]["amount_usd"] == "30.00"
    rep = rr_report.build_report(s)
    flagged = [r for r in rep["findings"] if r["entity_id"] == "shopify-order-5002"]
    assert len(flagged) == 2 and all(r["also_claimed_by_another_agent"] for r in flagged)
    md = rr_report.render_markdown(rep)
    section = md.split("order `shopify-order-5002`")
    assert len(section) == 3
    for part in section[1:]:
        assert "do not add the two figures together" in part.split("### ")[0]
    assert "$60.00" not in md                       # the two $30.00 figures are never added anywhere
