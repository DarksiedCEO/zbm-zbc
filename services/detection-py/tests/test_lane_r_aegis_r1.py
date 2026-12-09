"""AEGIS Lane R (margin-leaks-v1) review round 1 — regressions for each AEGIS case, from the real entrypoints.

Subject eb3f9fe (aegis-data finder output): t1 (MRG-T1), t2 (MRG-T2), t3 (MRG-T3), t4 (MRG-T4), trunc (truncated
variant read), ordq (refused margins orders query). Every test goes fake Shopify -> POST /stores/sync -> POST
/stores/snapshot -> POST /agents/discount-misuse/detect + POST /agents/margin-leaks/detect -> POST
/correlation/overlaps -> rr_report.build_report / render_markdown. Fake data only, no network.
"""

from __future__ import annotations

import copy
import inspect
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _margin_fixtures import MarginShopify, alloc, app, line, vnode
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, order, write_connections, write_secret
from agents import margin_leaks as ml
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
TITLE = "| Prices and sales below cost |"


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _svc(tmp_path, fake, *, flag: bool = True) -> StoreService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if flag:
        c["margin_reads"] = True
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                        compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", margin_checks_enabled=True)


def _sync(client: TestClient, monkeypatch, svc: StoreService):
    """(snapshot JSON or None, the sync response)."""
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    if r.status_code != 200:
        return None, r
    s = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert s.status_code == 200, s.text
    return s.json(), r


def _store(client, monkeypatch, tmp_path, orders: list, variants: list) -> dict:
    snap, r = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(orders=orders, variants=variants)))
    assert snap is not None, r.text
    return snap


def _findings(client: TestClient, snap: dict) -> list[dict]:
    r = client.post("/agents/discount-misuse/detect", json={"client_id": "acme", "orders": snap["orders"]},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    out = r.json()["findings"]
    r = client.post("/agents/margin-leaks/detect", json={"client_id": "acme", "margins": snap["margins"]},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    return out + r.json()["findings"]


def _report(client: TestClient, snap: dict, findings: list[dict]) -> tuple[dict, str]:
    ov = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json() if findings else {}
    scan = {"scan_id": "4" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": ov, "non_live_data_source": False,
            "ledger_events_created": 1, "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}
    rep = rr_report.build_report(scan)
    return rep, rr_report.render_markdown(rep)


def _row(md: str) -> str:
    rows = [ln for ln in md.splitlines() if ln.startswith(TITLE)]
    assert len(rows) == 1, rows
    return rows[0]


def _mine(findings: list[dict]) -> dict[str, dict]:
    return {f["entity_id"]: f for f in findings if f["agent_id"] == ml.AGENT_ID}


def _amount(f: dict) -> Decimal | None:
    rv = f.get("recoverable_value")
    return Decimal(rv["amount_usd"]) if rv else None


def _assert_not_covered_row_has_no_figure(row: str) -> None:
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[1].startswith("NOT COVERED — "), row
    assert cells[2:] == ["—", "—", "—", "—"], row


# ---- t1 (MRG-T1): covered only when something was judged --------------------------------------------------------

def test_t1_no_cost_recorded_anywhere_is_partly_never_yes_zero(tmp_path, client, monkeypatch):
    variants = [vnode(9100 + i, 8100 + i, price="10.00", cost_amount=None) for i in range(5)]
    orders = [order(i + 1, lines=[line(9100 + i, 4, "10.00")]) for i in range(5)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    c = snap["coverage"]["margins"]
    assert (c["variants_with_cost"], c["variants_checked_against_cost"], c["lines_checked"]) == (0, 0, 0)
    assert c["variants_checked"] == 5                       # MR-2 did look at the 5 prices
    cov = snap["coverage"]["agents"][ml.AGENT_ID]
    assert cov["covered"] is True and cov["partly"] is True
    assert "a price below the recorded unit cost (MR-1) or a sale below the recorded unit cost (MR-3)" in cov["why"]
    _, md = _report(client, snap, _findings(client, snap))
    row = _row(md)
    assert row.startswith(TITLE + " partly — nothing could be checked for "), row
    assert "| yes |" not in row
    assert "A check marked partly could look at only part of what it checks" in md


def test_t1_nothing_judged_at_all_is_not_covered_with_no_figure(tmp_path, client, monkeypatch):
    # every variant is a draft (no rule looks at it) and every line is for a variant with no cost recorded
    variants = [vnode(9150 + i, 8150 + i, price="10.00", cost_amount=None, status="DRAFT") for i in range(3)]
    orders = [order(i + 1, lines=[line(9150 + i, 2, "10.00")]) for i in range(3)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    cov = snap["coverage"]["agents"][ml.AGENT_ID]
    assert cov == {"covered": False, "why": cov["why"]}
    assert cov["why"].startswith("no margin rule could judge anything in this read")
    _, md = _report(client, snap, _findings(client, snap))
    _assert_not_covered_row_has_no_figure(_row(md))


def test_t1_a_store_where_every_rule_judged_stays_yes(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00", compare="11.00")]
    orders = [order(1, lines=[line(1, 3, "10.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    cov = snap["coverage"]["agents"][ml.AGENT_ID]
    assert cov["covered"] is True and "partly" not in cov
    f = _findings(client, snap)
    assert _amount(_mine(f)["shopify-order-5001"]) == Decimal("6.00")
    _, md = _report(client, snap, f)
    assert _row(md).startswith(TITLE + " yes | 2 |")
    assert "marked partly" not in md


# ---- t2 (MRG-T2): a missing line `variant` key is not "no variant" -------------------------------------------------

def _without_variant_key(orders: list) -> list:
    out = copy.deepcopy(orders)
    for o in out:
        for li in o["lineItems"]["nodes"]:
            li.pop("variant")
    return out


def test_t2_missing_variant_key_keeps_orders_and_refuses_the_margin_read(tmp_path, client, monkeypatch):
    variants = [vnode(9200, 8200, price="10.00", cost_amount="30.00")]
    orders = [order(i + 1, codes=[app(0, sel="ALL", pct=5.0), app(1, sel="ALL", pct=5.0)],
                    lines=[line(9200, 3, "10.00", allocations=[alloc(0, "1.50"), alloc(1, "1.50")])])
              for i in range(3)]
    control = _store(client, monkeypatch, tmp_path / "a", orders, variants)
    assert sum(_amount(f) for f in _mine(_findings(client, control)).values() if _amount(f)) == Decimal("180.00")

    snap = _store(client, monkeypatch, tmp_path / "b", _without_variant_key(orders), variants)
    assert len(snap["orders"]) == 3                           # the order checks still get the orders
    assert snap["margins"] == {"variants": [], "order_lines": []}
    assert snap["coverage"]["margins"] == {"orders_read_without_variant": "variant_key_missing"}
    cov = snap["coverage"]["agents"][ml.AGENT_ID]
    assert cov["covered"] is False and "without each line's product variant" in cov["why"]
    f = _findings(client, snap)
    assert _mine(f) == {}
    assert {x["agent_id"] for x in f} == {"discount-misuse-v1"}
    _, md = _report(client, snap, f)
    _assert_not_covered_row_has_no_figure(_row(md))
    assert "custom item or a deleted variant" not in md
    assert "the orders were answered without each line's product variant" in md


def test_t2_a_page_mixing_lines_with_and_without_the_key_fails_closed(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="30.00")]
    orders = [order(1, lines=[line(1, 1, "10.00"), line(1, 1, "10.00")])]
    orders[0]["lineItems"]["nodes"][1].pop("variant")
    snap, r = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(orders=orders, variants=variants)))
    assert snap is None and r.status_code == 502
    assert r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID"


def test_t2_null_variant_still_means_custom_item_or_deleted_variant(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00")]
    orders = [order(1, lines=[line(1, 1, "10.00"), line(None, 1, "1.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    c = snap["coverage"]["margins"]
    assert c["lines_no_variant"] == 1 and c["lines_checked"] == 1
    assert "orders_read_without_variant" not in c
    assert m.LineItemNodeMargins.model_fields["variant"].is_required()


# ---- t3 (MRG-T3): floor wording when the order-level money sits on another line ----------------------------------

def test_t3_floor_sentence_when_any_line_of_the_order_carried_an_order_level_discount(tmp_path, client, monkeypatch):
    variants = [vnode(9301, 8301, price="10.00", cost_amount="12.00"),
                vnode(9302, 8302, price="30.00", cost_amount="25.00")]
    o = order(1, codes=[app(0, sel="ALL", amount="8.00", code="ALLOFF")],
              lines=[line(9301, 1, "10.00", allocations=[]), line(9302, 1, "30.00", allocations=[alloc(0, "8.00")])])
    plain = order(2, lines=[line(9301, 1, "10.00")])
    snap = _store(client, monkeypatch, tmp_path, [o, plain], variants)
    assert snap["coverage"]["margins"]["lines_with_order_discount_not_counted"] == 1   # still per line
    mine = _mine(_findings(client, snap))
    assert _amount(mine["shopify-order-5001"]) == Decimal("2.00")
    assert "the figure is a floor" in mine["shopify-order-5001"]["cause_description"]
    assert _amount(mine["shopify-order-5002"]) == Decimal("2.00")
    assert "floor" not in mine["shopify-order-5002"]["cause_description"]


# ---- t4 (MRG-T4): one order, one id, the order agents' own ---------------------------------------------------------

def test_t4_order_ids_are_translates_and_zero_is_counted(tmp_path, client, monkeypatch):
    variants = [vnode(9401, 8401, price="10.00", cost_amount="12.00")]
    o1 = order(1, codes=[app(0, sel="ALL", pct=5.0, code="AAA1"), app(1, sel="ALL", pct=5.0, code="BBB2")],
               lines=[line(9401, 1, "10.00", allocations=[alloc(0, "0.50"), alloc(1, "0.50")])])
    o1["legacyResourceId"] = "05001"
    o2 = order(2, lines=[line(9401, 1, "10.00")])
    o2["legacyResourceId"] = "0"
    snap = _store(client, monkeypatch, tmp_path, [o1, o2], variants)
    snapshot_ids = {o["order_id"] for o in snap["orders"]}
    assert snapshot_ids == {"shopify-order-05001", "shopify-order-0"}
    assert {r["order_id"] for r in snap["margins"]["order_lines"]} == snapshot_ids
    assert snap["coverage"]["margins"]["orders_read"] == 2 == snap["coverage"]["counts"]["orders_read"]
    f = _findings(client, snap)
    ents = sorted({(x["agent_id"], x["entity_id"]) for x in f if x["entity_type"] == "order"})
    assert ents == [("discount-misuse-v1", "shopify-order-05001"), (ml.AGENT_ID, "shopify-order-0"),
                    (ml.AGENT_ID, "shopify-order-05001")]
    _, md = _report(client, snap, f)
    sec = md.split("### Prices and sales below cost — order `shopify-order-05001`")[1].split("###")[0]
    assert "do not add the two figures together" in sec


# ---- trunc: a truncated variant read carries no figure under its NOT COVERED row ----------------------------------

def test_trunc_truncated_variant_read_is_not_covered_with_no_record_and_no_figure(tmp_path, client, monkeypatch):
    monkeypatch.setattr(sc, "MAX_MARGIN_VARIANTS", 2)
    variants = [vnode(9700 + i, 8700 + i, price="10.00", cost_amount="12.00") for i in range(4)]
    orders = [order(i + 1, lines=[line(9700 + i, 1, "10.00")]) for i in range(4)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    assert snap["coverage"]["margins"] == {"variants_read": 2, "variants_truncated_by": "max_variants"}
    assert snap["coverage"]["agents"][ml.AGENT_ID]["covered"] is False
    assert snap["margins"] == {"variants": [], "order_lines": []}
    assert len(snap["orders"]) == 4                            # the orders still serve the order checks
    f = _findings(client, snap)
    assert _mine(f) == {}
    _, md = _report(client, snap, f)
    _assert_not_covered_row_has_no_figure(_row(md))
    assert "the read did not complete, so no margin rule was applied" in md
    assert "the variant list was not read to its end" in md
    assert "est. $" not in md


# ---- ordq: a refused margins orders query fails the sync closed (spec), and the comment says so -------------------

class _RefuseMarginsOrders(MarginShopify):
    def handle(self, request):
        body = json.loads(request.content) if request.content else {}
        if body.get("query") == m.ORDERS_QUERY_MARGINS:
            return self.json({"errors": [{"message": "Field 'variant' doesn't exist",
                                          "extensions": {"code": "undefinedField"}}]})
        return super().handle(request)


def test_ordq_refused_margins_orders_query_fails_the_sync_closed(tmp_path, client, monkeypatch):
    variants = [vnode(9601, 8601, price="10.00", cost_amount="12.00")]
    orders = [order(1, codes=[app(0, sel="ALL", pct=5.0), app(1, sel="ALL", pct=5.0)],
                    lines=[line(9601, 1, "10.00")])]
    snap, r = _sync(client, monkeypatch, _svc(tmp_path / "on", _RefuseMarginsOrders(orders=orders, variants=variants)))
    assert snap is None and r.status_code == 502
    assert r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID"
    off_fake = _RefuseMarginsOrders(orders=orders, variants=variants, scopes=("read_orders",))
    snap, r = _sync(client, monkeypatch, _svc(tmp_path / "off", off_fake, flag=False))
    assert r.status_code == 200 and snap is not None and "margins" not in snap
    src = inspect.getsource(m)
    assert "the orders still sync" not in src
    assert "fails the WHOLE sync" in src
