"""Lane O (chargeback-leaks-v1), AEGIS round 1 fixes: one regression test per fix and per AEGIS probe (p1..p11).

Every test runs the real entrypoints: fake Shopify (httpx.MockTransport, no network) -> POST /stores/sync ->
POST /stores/snapshot -> POST /agents/chargeback-leaks/detect -> rr_report.build_report / render_markdown. Fake data
only (example.com, 555-01xx; no real shop, person, card or tracking number).

Standing rule tested throughout: no figure may exceed money that actually moved; when in doubt, no figure.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _chargeback_fixtures import UNTRACKED, DisputeShopify, detail, dorder, gid, summary, tracked
from _store_fakes import NOW, TOKEN, TOKEN_B, AllowCompliance, Clock, MemoryLedger, conn, money, write_connections
from _store_fakes import write_secret
from agents import chargeback_leaks as cb
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import Finding
from zbm_schema.chargebacks import DisputeRecord

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/chargeback-leaks/detect"
ODD_TRACKING = "ZZODDTRK0555" * 22                 # 264 chars, fake: must never be stored or echoed
ODD_STATUS = "LOST_V2"


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _service(tmp_path, shops: dict[str, list], details: dict, *, flags: dict[str, bool | None] | None = None,
             env_on: bool = True, scopes: tuple[str, ...] = ("read_orders", "read_shopify_payments_disputes"),
             ) -> tuple[StoreService, DisputeShopify, MemoryLedger]:
    """shops: {shop handle: orders}; client ids are the handles without "-store"; tokens TOKEN, TOKEN_B in order."""
    fake = DisputeShopify(orders=[], details=details, scopes=scopes)
    fake.shops = dict(shops)
    fake.tokens = {}
    conns = []
    for (shop, _), tok in zip(shops.items(), (TOKEN, TOKEN_B)):
        cid = shop.removesuffix("-store")
        c = conn(cid, shop, write_secret(tmp_path, f"t-{cid}", tok))
        flag = (flags or {}).get(cid, True)
        if flag is not None:
            c["dispute_reads"] = flag
        conns.append(c)
        fake.tokens[shop] = tok
    ledger = MemoryLedger()
    svc = StoreService(connections_file=write_connections(tmp_path, conns), ledger=ledger, transport=fake.transport,
                       monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", dispute_checks_enabled=env_on)
    return svc, fake, ledger


def _scan(client: TestClient, client_id: str = "acme") -> dict:
    """sync -> snapshot -> chargeback detect route (as_of = coverage.taken_at, as orchestrator-go sends) -> report."""
    r = client.post("/stores/sync", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    sync_answer = r.text
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings: list = []
    if "disputes" in snap:
        r = client.post(ROUTE, json={"client_id": client_id, "as_of": snap["coverage"]["taken_at"],
                                     "disputes": snap["disputes"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings = r.json()["findings"]
    scan = {"scan_id": "3" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": snap["coverage"]["taken_at"], "findings": findings, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}
    rep = rr_report.build_report(scan)
    return {"snap": snap, "findings": findings, "report": rep, "md": rr_report.render_markdown(rep),
            "sync": sync_answer}


def _row(rep: dict) -> dict:
    return next(a for a in rep["agents"] if a["agent_id"] == cb.AGENT_ID)


def _line(sku: str, price: str) -> dict:
    return {"sku": sku, "quantity": 1, "originalUnitPriceSet": money(price)}


def _clean(findings: list) -> None:
    for f in findings:
        assert hallucination_check(Finding.model_validate(f)) is None
        if f["recoverable_value"] is None:
            assert f["evidence_class"] == "UNKNOWN" and "$" not in f["cause_description"]


# ==== item 1 / CB-T1 / probe p1: CB-2 never gives a figure for a refund it cannot tie to the disputed money ======

def test_p1_refund_for_another_item_gives_cb2_no_figure_and_says_why(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9001)], fulfillments=tracked(), refunded="50.00", status="PARTIALLY_REFUNDED",
                lines=[_line("SKU-A", "50.00"), _line("SKU-B", "50.00")])]
    d = {gid(9001): detail(9001, 1, amount="50.00", reason="PRODUCT_UNACCEPTABLE", sent="2026-10-05")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    (f,) = s["findings"]
    assert f["methodology_id"] == "cb_refunded_and_lost"
    assert f["recoverable_value"] is None and f["evidence_class"] == "UNKNOWN"
    assert "may have been paid back twice" in f["cause_description"]
    assert "not tied to the disputed charge" in f["cause_description"] and "$" not in f["cause_description"]
    _clean(s["findings"])
    row = _row(s["report"])
    assert row["estimated_usd_in_window"] is None and row["findings_without_figure"] == 1
    assert "$50.00" not in s["md"]


def test_p1_control_without_the_refund_gives_no_finding(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9001)], fulfillments=tracked())]
    d = {gid(9001): detail(9001, 1, amount="50.00", sent="2026-10-05")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    assert _scan(client)["findings"] == []


def test_p2_lost_chargebacks_recorded_in_the_refund_total_give_no_dollar_figure(tmp_path, client, monkeypatch):
    """Reading B (unverified Shopify semantics): every lost chargeback also moves totalRefundedSet. Before: 5 x est.
    $100.00 'paid twice' ($500.00 in the row) for a store that answered every dispute. Now: no figure anywhere."""
    o = [dorder(n, disputes=[summary(9100 + n)], refunded="100.00", status="REFUNDED") for n in range(1, 6)]
    d = {gid(9100 + n): detail(9100 + n, n, amount="100.00", reason="FRAUDULENT", sent="2026-10-05")
         for n in range(1, 6)}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert len(s["findings"]) == 5
    assert {f["methodology_id"] for f in s["findings"]} == {"cb_refunded_and_lost"}
    assert all(f["recoverable_value"] is None for f in s["findings"])
    _clean(s["findings"])
    assert _row(s["report"])["estimated_usd_in_window"] is None
    assert "$500.00" not in s["md"] and "$100.00" not in s["md"]


def test_cb2_alone_never_carries_a_figure_whatever_the_amounts():
    for refunded, amount in (("0.01", "100.00"), ("100.00", "100.00"), ("500.00", "80.00"), ("80.00", None)):
        recs = [DisputeRecord(order_id="shopify-order-1", dispute_id="shopify-dispute-1", kind="chargeback",
                                 status="lost", reason="general",
                                 amount_usd=Decimal(amount) if amount else None,
                                 initiated_at=NOW - timedelta(days=20), evidence_sent_on=NOW.date() - timedelta(days=5),
                                 order_refunded_usd=Decimal(refunded), fulfilment="tracked")]
        (f,) = cb.detect(recs, client_id="acme", as_of=NOW)
        assert f.methodology_id == "cb_refunded_and_lost" and f.recoverable_value is None
        assert hallucination_check(f) is None


# ==== item 2 / CB-T3 / probe p3: CB-2 never hides a loss that has a figure ====================================

def test_p3_tiny_refund_no_longer_hides_a_100_dollar_uncontested_loss(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9201)], refunded="0.01", status="PARTIALLY_REFUNDED")]
    d = {gid(9201): detail(9201, 1, amount="100.00")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    (f,) = s["findings"]
    assert f["methodology_id"] == "cb_lost_uncontested" and f["recoverable_value"]["amount_usd"] == "100.00"
    assert "no evidence was sent" in f["cause_description"] and "paid back twice" in f["cause_description"]
    assert "$0.01" not in f["cause_description"]
    _clean(s["findings"])
    assert _row(s["report"])["estimated_usd_in_window"] == "100.00"         # one figure, never a sum


def test_item_not_received_untracked_also_outranks_cb2():
    rec = DisputeRecord(order_id="shopify-order-1", dispute_id="shopify-dispute-1", kind="chargeback",
                           status="lost", reason="product_not_received", amount_usd=Decimal("45.50"),
                           initiated_at=NOW - timedelta(days=20), evidence_sent_on=NOW.date() - timedelta(days=5),
                           order_refunded_usd=Decimal("10.00"), fulfilment="untracked")
    (f,) = cb.detect([rec], client_id="acme", as_of=NOW)
    assert f.methodology_id == "cb_inr_untracked" and f.recoverable_value.amount_usd == Decimal("45.50")
    assert "paid back twice" in f.cause_description and hallucination_check(f) is None


def test_a_rule_without_a_usd_amount_never_hides_one_with_a_figure():
    base = dict(order_id="shopify-order-1", kind="chargeback", status="lost", initiated_at=NOW - timedelta(days=20),
                order_refunded_usd=Decimal("5.00"))
    inr_no_amount = DisputeRecord(**base, dispute_id="shopify-dispute-1", reason="product_not_received",
                                     amount_usd=None, fulfilment="untracked")
    uncontested = DisputeRecord(**base, dispute_id="shopify-dispute-2", reason="general",
                                   amount_usd=Decimal("70.00"), fulfilment="untracked")
    for recs in ([inr_no_amount, uncontested], [uncontested, inr_no_amount]):
        (f,) = cb.detect(recs, client_id="acme", as_of=NOW)
        assert f.methodology_id == "cb_lost_uncontested" and f.recoverable_value.amount_usd == Decimal("70.00")
        assert hallucination_check(f) is None and "$75" not in f.cause_description


# ==== item 3 / CB-T4 / probe p4: overdue is judged on as_of's UTC date ========================================

@pytest.mark.parametrize("as_of,want", [
    ("2026-10-23T20:00:00-08:00", "cb_response_overdue"),          # = 2026-10-24T04:00Z
    ("2026-10-24T04:00:00+00:00", "cb_response_overdue"),          # the same instant
    ("2026-10-24T02:00:00+14:00", "cb_response_due"),              # = 2026-10-23T12:00Z: due today, not overdue
    ("2026-10-23T12:00:00+00:00", "cb_response_due"),
])
def test_p4_the_same_instant_gives_one_answer_whatever_the_offset(client, as_of, want):
    rec = {"order_id": "shopify-order-5001", "dispute_id": "shopify-dispute-9401", "kind": "chargeback",
           "status": "needs_response", "reason": "general", "amount_usd": "40.00",
           "initiated_at": "2026-10-01T00:00:00Z", "evidence_due_by": "2026-10-23", "evidence_sent_on": None,
           "finalized_on": None, "order_refunded_usd": "0.00", "fulfilment": "tracked"}
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": as_of, "disputes": [rec]}, headers=AUTH)
    assert r.status_code == 200, r.text
    (f,) = r.json()["findings"]
    assert f["methodology_id"] == want and f["recoverable_value"] is None


# ==== item 4 / CB-T2 / probe p6: one odd order never fails the whole sync ======================================

ODD_ORDERS = {
    "a_51_disputes": (lambda: dorder(4, disputes=[summary(x) for x in range(9400, 9451)]),
                      {"too_many_on_order": 51}),
    "b_status_LOST_V2": (lambda: dorder(4, disputes=[summary(9400, status=ODD_STATUS)]),
                         {"summary_unreadable": 1}),
    "c_tracking_264": (lambda: dorder(4, disputes=[summary(9400)], fulfillments=tracked(ODD_TRACKING)), {}),
    "d_entry_not_an_object": (lambda: dorder(4, disputes=[summary(9400), "LOST"]), {"summary_unreadable": 1}),
    "e_entry_extra_field": (lambda: dorder(4, disputes=[{**summary(9400), "customer": {"email": "a@example.com"}}]),
                            {"summary_unreadable": 1}),
    "f_fulfilments_odd": (lambda: dorder(4, disputes=[summary(9400)], fulfillments={"trackingInfo": 7}), {}),
}


@pytest.mark.parametrize("name", sorted(ODD_ORDERS))
def test_p6_one_odd_order_keeps_every_order_and_discloses_only_its_own_disputes(tmp_path, client, monkeypatch,
                                                                                caplog, name):
    make, unread = ODD_ORDERS[name]
    o = [dorder(n, disputes=[summary(9300 + n)]) for n in (1, 2, 3)] + [make()]
    d = {gid(x): detail(x, 4, amount="20.00") for x in range(9400, 9460)}
    d |= {gid(9300 + n): detail(9300 + n, n, amount="10.00") for n in (1, 2, 3)}
    svc, _, ledger = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    caplog.set_level(logging.DEBUG)
    s = _scan(client)
    assert len(s["snap"]["orders"]) == 4                             # every order kept
    counts = s["snap"]["coverage"]["disputes"]
    assert counts["unread"] == unread
    assert {f["entity_id"] for f in s["findings"]} >= {"shopify-order-5001", "shopify-order-5002",
                                                        "shopify-order-5003"}
    if unread:
        assert "NOT COVERED: " in s["md"] and "partly" in _row(s["report"])["why"]
    blobs = [s["sync"], json.dumps(s["snap"]), json.dumps(s["findings"]), s["md"], json.dumps(ledger.events),
             caplog.text]
    for blob in blobs:                                               # the odd value itself is never echoed
        assert ODD_STATUS not in blob and ODD_TRACKING not in blob and "a@example.com" not in blob
    _clean(s["findings"])


def test_p6_long_tracking_number_counts_as_tracked_and_is_never_kept(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9500)], fulfillments=tracked(ODD_TRACKING))]
    d = {gid(9500): detail(9500, 1, reason="PRODUCT_NOT_RECEIVED", sent="2026-10-05")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert [r["fulfilment"] for r in s["snap"]["disputes"]] == ["tracked"]
    assert s["findings"] == []          # tracked: no item-not-received-untracked figure (lowers, never raises)


@pytest.mark.parametrize("fulfillments,want", [
    ({"trackingInfo": 7}, "unknown"), (None, "unknown"), ([{"trackingInfo": [{"number": 7}]}], "unknown"),
    ([{"trackingInfo": [{"number": "  "}]}, {"oops": 1}], "unknown"), (UNTRACKED, "untracked"), ([], "unfulfilled"),
    ([{"trackingInfo": [{"number": "TRK-TEST-0002"}]}, {"oops": 1}], "tracked"),
])
def test_odd_fulfilments_lower_the_class_never_raise_it(tmp_path, client, monkeypatch, fulfillments, want):
    o = [dorder(1, disputes=[summary(9500)])]
    o[0]["fulfillments"] = fulfillments
    d = {gid(9500): detail(9500, 1, reason="PRODUCT_NOT_RECEIVED", sent="2026-10-05", amount="45.50")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert [r["fulfilment"] for r in s["snap"]["disputes"]] == [want]
    figures = [f["recoverable_value"]["amount_usd"] for f in s["findings"] if f["recoverable_value"]]
    assert figures == (["45.50"] if want == "untracked" else [])


@pytest.mark.parametrize("raw", [None, {"nodes": []}, "LOST", 7])
def test_an_order_whose_dispute_list_cannot_be_read_is_not_covered_and_the_rest_sync(tmp_path, client, monkeypatch,
                                                                                    raw):
    o = [dorder(1, disputes=[summary(9601)]), dorder(2)]
    o[1]["disputes"] = raw
    d = {gid(9601): detail(9601, 1, amount="120.00")}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert len(s["snap"]["orders"]) == 2
    assert s["snap"]["coverage"]["disputes"]["orders_dispute_list_unreadable"] == 1
    assert [f["entity_id"] for f in s["findings"]] == ["shopify-order-5001"]
    assert "NOT COVERED: the dispute list of 1 orders could not be read" in s["md"]
    assert "partly" in _row(s["report"])["why"]


def test_an_order_with_a_missing_dispute_field_does_not_fail_the_sync(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9601)]), dorder(2)]
    del o[1]["disputes"]
    del o[1]["fulfillments"]
    svc, _, _ = _service(tmp_path, {"acme-store": o}, {gid(9601): detail(9601, 1)})
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert len(s["snap"]["orders"]) == 2 and s["snap"]["coverage"]["disputes"]["orders_dispute_list_unreadable"] == 1


def test_a_core_order_field_still_fails_closed_as_on_main(tmp_path):
    """Only the Lane O fields are lenient: a malformed order field main reads still refuses the page."""
    o = [dorder(1, disputes=[summary(9601)])]
    o[0]["currencyCode"] = "usd!"
    svc, _, _ = _service(tmp_path, {"acme-store": o}, {gid(9601): detail(9601, 1)})
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_RESPONSE_INVALID"


# ==== item 5 / CB-T5 / probe p5: a dispute listed twice on one order counts once ==============================

def test_p5_a_dispute_listed_twice_is_one_record_and_one_count(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9301), summary(9301)]), dorder(2, disputes=[summary(9301)])]
    svc, fake, _ = _service(tmp_path, {"acme-store": o}, {gid(9301): detail(9301, 1, amount="100.00")})
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    c = s["snap"]["coverage"]["disputes"]
    assert [r["dispute_id"] for r in s["snap"]["disputes"]] == ["shopify-dispute-9301"]
    assert (c["disputes_seen"], c["disputes_read"], c["by_status"]) == (2, 1, {"lost": 1})
    assert c["unread"] == {"order_mismatch": 1} and c["left_out"]["listed_twice_on_order"] == 1
    assert fake.dispute_batches == [[gid(9301)]]
    assert "found 2 disputes on 2 orders in the window and read 1 of them" in s["md"]
    assert [f["recoverable_value"]["amount_usd"] for f in s["findings"]] == ["100.00"]


def test_p5_replay_and_repeated_records_give_the_same_findings(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9301), summary(9301)])]
    svc, _, _ = _service(tmp_path, {"acme-store": o}, {gid(9301): detail(9301, 1, amount="100.00")})
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    body = {"client_id": "acme", "as_of": s["snap"]["coverage"]["taken_at"], "disputes": s["snap"]["disputes"] * 3}
    again = client.post(ROUTE, json=body, headers=AUTH).json()["findings"]
    assert [f["finding_id"] for f in again] == [f["finding_id"] for f in s["findings"]]


# ==== items 6 and 7 / probes p7, p11 (operations) and the held probes p8, p9, p10 ================================

@pytest.mark.parametrize("env_on,flag", [(False, True), (True, False)])
def test_p11_switch_off_with_the_dispute_scope_still_granted_is_refused_as_on_main(tmp_path, env_on, flag):
    """Main's excess-scope check is NOT weakened: the runbook (docs/rr/wiring-lane-o.md) says to re-scope the token
    first. Pinned so a later change cannot loosen it silently."""
    svc, _, _ = _service(tmp_path, {"acme-store": [dorder(1)]}, {}, flags={"acme": flag}, env_on=env_on)
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"


def test_p7_p11_runbook_names_both_operational_steps():
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[3] / "docs" / "rr" / "wiring-lane-o.md").read_text(encoding="utf-8")
    assert "STORE_TOKEN_EXCESS_SCOPE" in doc and "re-scope" in doc
    assert 'remove "dispute_reads"' in doc and "STORE_CONFIG_INVALID" in doc


@pytest.mark.parametrize("env_on,flag", [(False, None), (False, True), (False, False), (True, False), (True, None)])
def test_p8_switch_off_sends_main_query_and_parses_main_model_even_with_odd_lane_fields(tmp_path, env_on, flag):
    """Off: the order fields of Lane O are never asked, so an odd value there cannot matter; the snapshot has no
    dispute keys (the full main-tree byte parity is the AEGIS p8 probe, re-run for this round)."""
    from store_connector import shopify_models as m
    o = [dorder(1, disputes=[summary(9400, status=ODD_STATUS)], fulfillments=tracked(ODD_TRACKING))]
    svc, fake, _ = _service(tmp_path, {"acme-store": o}, {}, flags={"acme": flag}, env_on=env_on,
                            scopes=("read_orders",))
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    assert "disputes" not in snap and "disputes" not in snap["coverage"]
    assert {b["query"] for b in fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}


def test_p9_two_clients_stay_isolated(tmp_path):
    shops = {"acme-store": [dorder(1, disputes=[summary(9501)])], "beta-store": [dorder(51, disputes=[summary(9551)])]}
    d = {gid(9501): detail(9501, 1, amount="120.00"), gid(9551): detail(9551, 51, amount="77.00")}
    svc, _, _ = _service(tmp_path, shops, d, flags={"acme": True, "beta": False})
    svc.sync("acme")
    with pytest.raises(StoreError):                          # beta: switch off, token holds the dispute scope
        svc.sync("beta")
    snap = json.loads(svc.snapshot("acme"))
    assert [r["dispute_id"] for r in snap["disputes"]] == ["shopify-dispute-9501"]


def test_p10_failed_details_read_is_not_covered_and_orders_still_sync(tmp_path, client, monkeypatch):
    o = [dorder(1, disputes=[summary(9601)]), dorder(2, disputes=[summary(9602)]), dorder(3)]
    d = {gid(9601): detail(9601, 1, amount="120.00"), gid(9602): detail(9602, 2, amount="60.00")}
    svc, fake, _ = _service(tmp_path, {"acme-store": o}, d)
    fake.dispute_errors = ["ACCESS_DENIED"] * 10
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    assert len(s["snap"]["orders"]) == 3 and s["findings"] == []
    assert _row(s["report"])["covered"] is False and "NOT COVERED" in s["md"]


def test_the_utc_date_rule_matches_a_utc_as_of_exactly():
    """Guards the CB-T4 fix against a regression to the local date: an as_of with a +offset east of UTC."""
    rec = DisputeRecord(order_id="shopify-order-1", dispute_id="shopify-dispute-1", kind="chargeback",
                           status="needs_response", reason="general", amount_usd=Decimal("10.00"),
                           initiated_at=NOW - timedelta(days=20), evidence_due_by=datetime(2026, 10, 24).date(),
                           fulfilment="tracked")
    east = datetime(2026, 10, 25, 1, 0, tzinfo=timezone(timedelta(hours=5)))       # 2026-10-24T20:00Z
    (f,) = cb.detect([rec], client_id="acme", as_of=east)
    assert f.methodology_id == "cb_response_due"
