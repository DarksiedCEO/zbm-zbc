"""Lane O test helpers: a fake Shopify that also answers the dispute form of the orders query and the disputes
query, dispute nodes, and the planted / clean stores. Fake data only (no real shop, person or card)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx

from _store_fakes import NOW, FakeShopify, cost, money, order
from store_connector import shopify_models as m

DISPUTE_SCOPES = ("read_orders", "read_shopify_payments_disputes")


def gid(n: int) -> str:
    return f"gid://shopify/ShopifyPaymentsDispute/{n}"


def summary(n: int, *, status: str = "LOST", kind: str = "CHARGEBACK") -> dict:
    return {"id": gid(n), "initiatedAs": kind, "status": status}


def detail(n: int, order_n: int, *, status: str = "LOST", kind: str = "CHARGEBACK", amount: str = "100.00",
           currency: str = "USD", reason: str = "GENERAL", initiated: datetime | None = None,
           due: str | None = "2026-10-10", sent: str | None = None, finalized: str | None = "2026-10-20",
           order_id: str | None = None) -> dict:
    """A ShopifyPaymentsDispute node as the disputes query answers it (field names unverified: needs a docs check)."""
    return {"__typename": "ShopifyPaymentsDispute", "id": gid(n), "legacyResourceId": str(n), "status": status,
            "type": kind, "initiatedAt": (initiated or NOW - timedelta(days=20)).isoformat().replace("+00:00", "Z"),
            "evidenceDueBy": due, "evidenceSentOn": sent, "finalizedOn": finalized,
            "amount": {"amount": amount, "currencyCode": currency}, "reasonDetails": {"reason": reason},
            "order": {"legacyResourceId": order_id if order_id is not None else str(5000 + order_n)}}


def tracked(number: str = "TRK-TEST-0001") -> list:
    return [{"trackingInfo": [{"number": number}]}]


UNTRACKED = [{"trackingInfo": []}]


def dorder(n: int, *, disputes: list | None = None, fulfillments: list | None = None, **kw) -> dict:
    """A fake order node with the Lane O fields (``disputes``, ``fulfillments``)."""
    node = order(n, **kw)
    node["disputes"] = disputes or []
    node["fulfillments"] = fulfillments if fulfillments is not None else tracked()
    return node


class DisputeShopify(FakeShopify):
    """FakeShopify that also serves ORDERS_QUERY_DISPUTES and DISPUTES_QUERY (ORDERS_QUERY gets the same orders
    without the Lane O fields). ``details`` maps a dispute GID to its
    node (absent: null in the answer). ``dispute_errors``: GraphQL error codes answered to the next disputes queries,
    one per query, before the normal answer."""

    def __init__(self, *, orders: list, details: dict, scopes=DISPUTE_SCOPES, dispute_errors=(), on_disputes=None,
                 **kw):
        super().__init__(orders=orders, scopes=scopes, **kw)
        self.details = details
        self.dispute_errors = list(dispute_errors)
        self.on_disputes = on_disputes
        self.dispute_batches: list[list] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/admin/api/{m.API_VERSION}/graphql.json":
            return super().handle(request)
        body = json.loads(request.content)
        if body["query"] not in (m.ORDERS_QUERY, m.ORDERS_QUERY_DISPUTES, m.DISPUTES_QUERY):
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        handle = request.url.host[: -len(".myshopify.com")]
        if request.headers.get("x-shopify-access-token") != self.tokens.get(handle):
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        v = body["variables"]
        if body["query"] == m.DISPUTES_QUERY:
            self.dispute_batches.append(list(v["ids"]))
            if self.on_disputes is not None:
                self.on_disputes()
            if self.dispute_errors:
                code = self.dispute_errors.pop(0)
                return self.json({"errors": [{"message": "x", "extensions": {"code": code}}]})
            return self.json({"data": {"nodes": [self.details.get(i) for i in v["ids"]]},
                              "extensions": cost(requested=10, actual=5)})
        nodes = self.shops[handle]
        if body["query"] == m.ORDERS_QUERY:           # Shopify answers only what was asked
            nodes = [{k: v for k, v in n.items() if k not in ("disputes", "fulfillments")} for n in nodes]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}},
                          "extensions": cost()})


def _line(sku: str, qty: int, price: str) -> dict:
    return {"sku": sku, "quantity": qty, "originalUnitPriceSet": money(price)}


def planted_store() -> tuple[list, dict, dict]:
    """(orders, dispute details, expected findings by order id). Every rule once, plus the cases that must give
    nothing. Amounts are chosen so every figure is distinct."""
    o, d = [], {}

    def add(n: int, disputes: list, *, fulfillments=None, **kw):
        o.append(dorder(n, disputes=[summary(x["legacyResourceId_n"], status=x["status"], kind=x["type"])
                                     for x in disputes], fulfillments=fulfillments, **kw))
        for x in disputes:
            d[gid(x["legacyResourceId_n"])] = {k: v for k, v in x.items() if k != "legacyResourceId_n"}

    def dd(n: int, order_n: int, **kw) -> dict:
        return {**detail(n, order_n, **kw), "legacyResourceId_n": n}

    # CB-1 lost, no evidence sent: est. $120.00
    add(1, [dd(101, 1, amount="120.00")])
    # CB-2 lost on a refunded order (contested, tracked): UNKNOWN, no figure (AEGIS r1 CB-T1: the $30.00 refund is
    # not tied to the disputed charge, so "paid twice" has no figure)
    add(2, [dd(102, 2, amount="80.00", sent="2026-10-05")], refunded="30.00", status="PARTIALLY_REFUNDED")
    # CB-3 item not received, lost although evidence was sent, shipped without tracking: est. $45.50
    add(3, [dd(103, 3, amount="45.50", reason="PRODUCT_NOT_RECEIVED", sent="2026-10-05")], fulfillments=UNTRACKED)
    # two lost chargebacks on one order: ONE finding, the larger ($70.00), never $130.00
    add(4, [dd(104, 4, amount="60.00"), dd(105, 4, amount="70.00")])
    # response due in the future: UNKNOWN, no figure
    add(5, [dd(106, 5, status="NEEDS_RESPONSE", due="2026-10-30", finalized=None, amount="55.00")])
    # response overdue: UNKNOWN, no figure
    add(6, [dd(107, 6, status="NEEDS_RESPONSE", due="2026-10-20", finalized=None, amount="65.00",
               reason="PRODUCT_NOT_RECEIVED")], fulfillments=UNTRACKED)
    # lost, uncontested, amount not in USD: UNKNOWN, no figure
    add(7, [dd(108, 7, amount="90.00", currency="EUR")])
    # nothing: won, under review, accepted, lost with evidence and tracking, lost inquiry, evidence sent on open one
    add(8, [dd(109, 8, status="WON", sent="2026-10-05")])
    add(9, [dd(110, 9, status="UNDER_REVIEW", sent="2026-10-05", finalized=None)])
    add(10, [dd(111, 10, status="ACCEPTED")])
    add(11, [dd(112, 11, sent="2026-10-05")])
    add(12, [dd(113, 12, kind="INQUIRY")])
    add(13, [dd(114, 13, status="NEEDS_RESPONSE", sent="2026-10-21", finalized=None)])
    # a stacked-code order that is also lost uncontested: the discount check and this check both flag it
    from _store_fakes import code_app
    add(14, [dd(115, 14, amount="25.00")], codes=[code_app("SAVE10", pct=10), code_app("EXTRA10", pct=10)])
    # an order with no dispute, and a test order whose dispute is left out
    o.append(dorder(15))
    add(16, [dd(116, 16, amount="500.00")], test=True)
    # a repeated item: SKU-HOT on 3 disputed orders (17, 18 and 19; all won, so no finding)
    for n, x in ((17, 117), (18, 118), (19, 119)):
        add(n, [dd(x, n, status="WON", sent="2026-10-05")], lines=[_line("SKU-HOT", 1, "40.00")])
    expected = {
        "shopify-order-5001": ("ESTIMATED", "120.00", "cb_lost_uncontested"),
        "shopify-order-5002": ("UNKNOWN", None, "cb_refunded_and_lost"),
        "shopify-order-5003": ("ESTIMATED", "45.50", "cb_inr_untracked"),
        "shopify-order-5004": ("ESTIMATED", "70.00", "cb_lost_uncontested"),
        "shopify-order-5005": ("UNKNOWN", None, "cb_response_due"),
        "shopify-order-5006": ("UNKNOWN", None, "cb_response_overdue"),
        "shopify-order-5007": ("UNKNOWN", None, "cb_lost_no_amount"),
        "shopify-order-5014": ("ESTIMATED", "25.00", "cb_lost_uncontested"),
    }
    return o, d, expected


def clean_store() -> tuple[list, dict]:
    """Disputes that are all handled (won, contested with tracking, under review with evidence) and plain orders."""
    o, d = [], {}
    rows = ((1, 201, "WON", "2026-10-05"), (2, 202, "LOST", "2026-10-05"), (3, 203, "UNDER_REVIEW", "2026-10-05"))
    for n, x, status, sent in rows:
        o.append(dorder(n, disputes=[summary(x, status=status)]))
        d[gid(x)] = detail(x, n, status=status, sent=sent, finalized=None if status == "UNDER_REVIEW" else "2026-10-20")
    o += [dorder(n) for n in range(4, 9)]
    return o, d
