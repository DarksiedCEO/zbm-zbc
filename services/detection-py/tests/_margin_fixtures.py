"""Lane R test helpers: a fake Shopify that also answers the margins form of the orders query and the variants query,
variant and order nodes, and the planted / clean stores. Fake data only (no real shop, person, price list or cost).

Works against main's store connector too (the margin query constants are looked up with ``getattr``), so the
switch-off fingerprint in test_margin_leaks.py can be computed on base 87e98a58 and pinned."""

from __future__ import annotations

import copy
import hashlib
import json

import httpx

from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, money, order
from _store_fakes import write_connections, write_secret
from store_connector import shopify_models as m

MARGIN_SCOPES = ("read_orders", "read_products", "read_inventory")
ORDERS_QUERY_MARGINS = getattr(m, "ORDERS_QUERY_MARGINS", None)
MARGIN_VARIANTS_QUERY = getattr(m, "MARGIN_VARIANTS_QUERY", None)


def vnode(n: int, product: int, *, price: str, cost_amount: str | None = None, currency: str = "USD",
          compare: str | None = None, status: str = "ACTIVE", published: bool = True, available: bool = True) -> dict:
    """A ProductVariant node as MARGIN_VARIANTS_QUERY answers it (field names unverified: needs a docs check)."""
    unit_cost = None if cost_amount is None else {"amount": cost_amount, "currencyCode": currency}
    url = f"https://fake-store.example.com/products/p-{product}" if published else None
    return {"legacyResourceId": str(n), "availableForSale": available, "price": price, "compareAtPrice": compare,
            "inventoryItem": {"unitCost": unit_cost},
            "product": {"legacyResourceId": str(product), "status": status, "onlineStoreUrl": url}}


def line(variant: int | None, qty: int, price: str, *, current: int | None = None, allocations: list | None = None,
         sku: str | None = None) -> dict:
    """An order line with the Lane R ``variant`` field (None: a custom item)."""
    li = {"sku": sku if sku is not None else f"SKU-V{variant}", "quantity": qty,
          "originalUnitPriceSet": money(price), "variant": None if variant is None else {"legacyResourceId":
                                                                                         str(variant)}}
    if current is not None:
        li["currentQuantity"] = current
    if allocations is not None:
        li["discountAllocations"] = allocations
    return li


def app(index: int, *, sel: str, pct: float | None = None, amount: str | None = None, code: str | None = None,
        target: str = "LINE_ITEM", kind: str = "DiscountCodeApplication") -> dict:
    """A discount application (code, automatic or manual) with an explicit ``index``."""
    value = ({"__typename": "PricingPercentageValue", "percentage": pct} if pct is not None
             else {"__typename": "MoneyV2", "amount": amount, "currencyCode": "USD"})
    node = {"__typename": kind, "index": index, "allocationMethod": "ACROSS", "targetSelection": sel,
            "targetType": target, "value": value}
    if kind == "DiscountCodeApplication":
        node["code"] = code or f"CODE{index}"
    return node


def alloc(index: int, amount: str) -> dict:
    return {"allocatedAmountSet": money(amount), "discountApplication": {"index": index}}


def strip_variants(nodes: list) -> list:
    """The same orders as ORDERS_QUERY answers them (no Lane R field)."""
    out = copy.deepcopy(nodes)
    for node in out:
        for li in node["lineItems"]["nodes"]:
            li.pop("variant", None)
    return out


class MarginShopify(FakeShopify):
    """FakeShopify that also serves ORDERS_QUERY_MARGINS and MARGIN_VARIANTS_QUERY (ORDERS_QUERY gets the same orders
    without the Lane R field). ``variant_errors``: GraphQL error codes answered to the next variants queries, one per
    query, before the normal answer; ``variant_pages_cut``: answer hasNextPage with a cursor that does not advance."""

    def __init__(self, *, orders: list, variants: list, scopes=MARGIN_SCOPES, variant_errors=(), **kw):
        super().__init__(orders=orders, scopes=scopes, **kw)
        self.margin_orders = orders
        self.variants = variants
        self.variant_errors = list(variant_errors)
        self.variant_queries = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/admin/api/{m.API_VERSION}/graphql.json":
            return super().handle(request)
        body = json.loads(request.content)
        if body["query"] not in (m.ORDERS_QUERY, ORDERS_QUERY_MARGINS, MARGIN_VARIANTS_QUERY):
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        handle = request.url.host[: -len(".myshopify.com")]
        if request.headers.get("x-shopify-access-token") != self.tokens.get(handle):
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        v = body["variables"]
        if body["query"] == MARGIN_VARIANTS_QUERY:
            self.variant_queries += 1
            if self.variant_errors:
                code = self.variant_errors.pop(0)
                return self.json({"errors": [{"message": "x", "extensions": {"code": code}}],
                                  "extensions": cost()})
            return self._page("productVariants", self.variants, v)
        nodes = self.margin_orders if body["query"] == ORDERS_QUERY_MARGINS else strip_variants(self.margin_orders)
        return self._page("orders", nodes, v)

    def _page(self, key: str, nodes: list, v: dict) -> httpx.Response:
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {key: {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                      "endCursor": f"c:{nxt}" if page else None},
                                         "nodes": page}},
                          "extensions": cost()})


# ---- the planted store -------------------------------------------------------------------------------------------

def planted_variants() -> list:
    return [
        vnode(9001, 8001, price="10.00", cost_amount="12.00"),                       # MR-1
        vnode(9002, 8002, price="20.00", cost_amount="8.00", compare="15.00"),       # MR-2
        vnode(9003, 8003, price="5.00", cost_amount="6.00", compare="4.00"),         # MR-1 and MR-2
        vnode(9004, 8004, price="1.00", cost_amount="5.00", status="DRAFT"),         # not on sale online
        vnode(9005, 8005, price="30.00", cost_amount="10.00"),                       # clean
        vnode(9006, 8006, price="25.00", cost_amount=None),                          # cost missing
        vnode(9007, 8007, price="0.00", cost_amount="3.00"),                         # $0.00 variant (BSF-4 overlap)
        vnode(9008, 8008, price="2.00", cost_amount="3.00", published=False),        # not published: out of scope
        vnode(9009, 8009, price="9.00", cost_amount="12.00", currency="CAD"),        # cost not in USD
        vnode(9010, 8010, price="40.00", cost_amount="39.99", compare="40.00"),      # clean (equal compare-at)
    ]


def planted_orders() -> list:
    return [
        # 5001: a line-level 80% code takes a $30.00 x 2 line to $12.00 against a $20.00 recorded cost: $8.00
        order(1, codes=[app(0, sel="ENTITLED", pct=80.0)],
              lines=[line(9005, 2, "30.00", allocations=[alloc(0, "48.00")])]),
        # 5002: priced below cost, no discount: 3 x ($12.00 - $10.00) = $6.00; the second line is above cost
        order(2, lines=[line(9001, 3, "10.00"), line(9005, 1, "30.00")]),
        # 5003: a draft variant sold below cost ($4.00), with two order-level codes (not counted: a floor); the
        # discount-misuse check also flags this order, so the report marks it "do not add"
        order(3, codes=[app(0, sel="ALL", pct=10.0), app(1, sel="ALL", pct=10.0)],
              lines=[line(9004, 1, "1.00", allocations=[alloc(0, "0.10"), alloc(1, "0.10")])]),
        order(4, status="PARTIALLY_REFUNDED", refunded="10.00", lines=[line(9001, 3, "10.00")]),
        order(5, refunded="5.00", lines=[line(9001, 1, "10.00")]),
        order(6, edited=True, lines=[line(9001, 1, "10.00")]),
        order(7, lines=[line(None, 1, "10.00", sku="CUSTOM-ITEM")]),                 # no variant
        order(8, lines=[line(9006, 1, "25.00")]),                                      # cost missing
        order(9, status="REFUNDED", refunded="10.00", lines=[line(9001, 1, "10.00")]),  # out of scope
        order(10, test=True, lines=[line(9001, 1, "10.00")]),                         # out of scope
        order(11, lines=[line(9999, 1, "10.00")]),                                     # variant not read
        order(12, lines=[line(9007, 1, "0.00")]),                                      # $0.00 variant: $3.00
        order(13, lines=[line(9009, 1, "9.00")]),                                      # cost not in USD
        # 5014: a $0.02 line-level fixed discount takes $40.00 to $39.98 against $39.99: $0.01
        order(14, codes=[app(0, sel="EXPLICIT", amount="0.02", kind="ManualDiscountApplication")],
              lines=[line(9010, 1, "40.00", allocations=[alloc(0, "0.02")])]),
        order(15, lines=[line(9001, 2, "10.00", current=1)]),                          # a unit removed
    ]


# finding entity -> (evidence class, figure, methodology id)
PLANTED_EXPECTED = {
    "shopify-variant-9001": ("UNKNOWN", None, "margin_below_cost"),
    "shopify-variant-9002": ("UNKNOWN", None, "margin_compare_at"),
    "shopify-variant-9003": ("UNKNOWN", None, "margin_cost_and_compare"),
    "shopify-variant-9007": ("UNKNOWN", None, "margin_below_cost"),
    "shopify-order-5001": ("ESTIMATED", "8.00", "margin_line_below_cost"),
    "shopify-order-5002": ("ESTIMATED", "6.00", "margin_line_below_cost"),
    "shopify-order-5003": ("ESTIMATED", "4.00", "margin_line_below_cost"),
    "shopify-order-5012": ("ESTIMATED", "3.00", "margin_line_below_cost"),
    "shopify-order-5014": ("ESTIMATED", "0.01", "margin_line_below_cost"),
}


def clean_variants() -> list:
    return [vnode(9101, 8101, price="20.00", cost_amount="8.00", compare="25.00"),
            vnode(9102, 8102, price="15.00", cost_amount="15.00")]


def clean_orders() -> list:
    return [order(1, lines=[line(9101, 2, "20.00"), line(9102, 1, "15.00")]),
            order(2, codes=[app(0, sel="ENTITLED", pct=10.0)],
                  lines=[line(9101, 1, "20.00", allocations=[alloc(0, "2.00")])])]


# ---- the switch-off fingerprint ------------------------------------------------------------------------------------

def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def off_fingerprint(tmp_path, service_cls, *, service_kw: dict, flag: bool) -> dict:
    """SHA-256 of what a sync of the planted store gives with the token holding only the order scopes: the sync
    answer, the snapshot bytes, the status, the ledger events and the GraphQL bodies sent. The same on main (base
    87e98a58) and on this lane with either switch off."""
    fake = MarginShopify(orders=planted_orders(), variants=planted_variants(), scopes=("read_orders",))
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if flag:
        c["margin_reads"] = True
    ledger = MemoryLedger()
    svc = service_cls(connections_file=write_connections(tmp_path, [c]), ledger=ledger, transport=fake.transport,
                      monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                      new_sync_id=lambda: "sync-1", **service_kw)
    synced = svc.sync("acme")
    return {"sync": _sha(synced), "snapshot": hashlib.sha256(svc.snapshot("acme")).hexdigest(),
            "status": _sha(svc.status("acme")), "ledger": _sha(ledger.events),
            "queries": _sha([b["query"] for b in fake.graphql_bodies])}
