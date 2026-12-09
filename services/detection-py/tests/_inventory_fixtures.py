"""Lane S test helpers: a fake Shopify that also answers the inventory form of the orders query and the inventory
variants query, variant and order nodes, and the planted / clean stores. Fake data only (no real shop, person or
stock list).

Works against main's store connector too (the inventory query constants are looked up with ``getattr``), so the
switch-off fingerprint in test_inventory_leaks.py can be computed on base 87e98a58 and pinned."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import timedelta

import httpx

from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, money, order
from _store_fakes import write_connections, write_secret
from store_connector import shopify_models as m

INVENTORY_SCOPES = ("read_orders", "read_products", "read_inventory")
ORDERS_QUERY_INVENTORY = getattr(m, "ORDERS_QUERY_INVENTORY", None)
INVENTORY_VARIANTS_QUERY = getattr(m, "INVENTORY_VARIANTS_QUERY", None)


def vnode(n: int, product: int, *, available: int | None = 5, policy: str = "DENY", tracked: bool = True,
          buyable: bool | None = None, incoming: list[int] | None = None, more_levels: bool = False,
          status: str = "ACTIVE", published: bool = True, in_collection: bool = False) -> dict:
    """A ProductVariant node as INVENTORY_VARIANTS_QUERY answers it (field names unverified: needs a docs check).
    ``incoming``: one "incoming" quantity per location (default: one location with 0). ``buyable`` defaults to what
    Shopify would say: in stock, or out of stock with CONTINUE."""
    if buyable is None:
        buyable = (not tracked) or policy == "CONTINUE" or (available or 0) > 0
    levels = [{"quantities": [{"quantity": q}]} for q in (incoming if incoming is not None else [0])]
    url = f"https://fake-store.example.com/products/p-{product}" if published else None
    return {"legacyResourceId": str(n), "availableForSale": buyable, "inventoryPolicy": policy,
            "inventoryQuantity": available,
            "inventoryItem": {"tracked": tracked, "inventoryLevels": {"pageInfo": {"hasNextPage": more_levels},
                                                                       "nodes": levels}},
            "product": {"legacyResourceId": str(product), "status": status, "onlineStoreUrl": url,
                        "collections": {"nodes": [{"id": f"gid://shopify/Collection/{product}"}] if in_collection
                                        else []}}}


def line(variant: int | None, qty: int, price: str = "10.00", *, sku: str | None = None, raw_variant=None) -> dict:
    """An order line with the Lane S ``variant`` field (None: a custom item; ``raw_variant``: a raw value to send)."""
    li = {"sku": sku if sku is not None else f"SKU-V{variant}", "quantity": qty, "originalUnitPriceSet": money(price),
          "variant": None if variant is None else {"legacyResourceId": str(variant)}}
    if raw_variant is not None:
        li["variant"] = raw_variant
    return li


def strip_variants(nodes: list) -> list:
    """The same orders as ORDERS_QUERY answers them (no Lane S field)."""
    out = copy.deepcopy(nodes)
    for node in out:
        for li in node["lineItems"]["nodes"]:
            li.pop("variant", None)
    return out


class InventoryShopify(FakeShopify):
    """FakeShopify that also serves ORDERS_QUERY_INVENTORY and INVENTORY_VARIANTS_QUERY (ORDERS_QUERY gets the same
    orders without the Lane S field). ``variant_errors``: GraphQL error codes answered to the next variants queries,
    one per query, before the normal answer; ``variant_pages``: replace the variants page answer (a function of the
    page index returning the ``productVariants`` value)."""

    def __init__(self, *, orders: list, variants: list, scopes=INVENTORY_SCOPES, variant_errors=(), shops=None,
                 tokens=None, **kw):
        super().__init__(shops=shops, orders=orders, scopes=scopes, tokens=tokens, **kw)
        self.variants_by_shop = {h: variants for h in self.shops} if not isinstance(variants, dict) else variants
        self.variant_errors = list(variant_errors)
        self.variant_queries = 0
        self.variant_pages = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/admin/api/{m.API_VERSION}/graphql.json":
            return super().handle(request)
        body = json.loads(request.content)
        if body["query"] not in (m.ORDERS_QUERY, ORDERS_QUERY_INVENTORY, INVENTORY_VARIANTS_QUERY):
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        handle = request.url.host[: -len(".myshopify.com")]
        if request.headers.get("x-shopify-access-token") != self.tokens.get(handle):
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        v = body["variables"]
        if body["query"] == INVENTORY_VARIANTS_QUERY:
            self.variant_queries += 1
            if self.variant_errors:
                code = self.variant_errors.pop(0)
                return self.json({"errors": [{"message": "x", "extensions": {"code": code}}], "extensions": cost()})
            if self.variant_pages is not None:
                return self.json({"data": {"productVariants": self.variant_pages(self.variant_queries - 1, v)},
                                  "extensions": cost()})
            return self._page("productVariants", self.variants_by_shop[handle], v)
        nodes = self.shops[handle]
        nodes = nodes if body["query"] == ORDERS_QUERY_INVENTORY else strip_variants(nodes)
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
        vnode(9001, 8001, available=0),                                         # INV-1: sold in window, out, DENY
        vnode(9002, 8002, available=-3),                                        # INV-1 + INV-2: sold, below zero
        vnode(9003, 8003, available=-2, published=False),                       # INV-2 only (not online)
        vnode(9004, 8004, available=4, policy="CONTINUE", incoming=[0, 0]),     # INV-3 (in stock today)
        vnode(9005, 8005, available=0, in_collection=True),                     # INV-1 via a collection, no sale
        vnode(9006, 8006, available=0),                                         # out, never sold, no collection
        vnode(9007, 8007, available=-1, policy="CONTINUE", incoming=[0, 5]),    # stock on the way: clean
        vnode(9008, 8008, available=-1, tracked=False),                         # untracked: out of scope
        vnode(9009, 8009, available=0, status="DRAFT", in_collection=True),     # not on sale online: no INV-1
        vnode(9010, 8010, available=None),                                      # tracked, no count: gap
        vnode(9011, 8011, available=3, policy="SOMETHING_NEW"),                 # unknown policy: gap for INV-3
        vnode(9012, 8012, available=-5, policy="CONTINUE", incoming=[0]),       # INV-3, already below zero
        vnode(9013, 8013, available=2, policy="CONTINUE", more_levels=True),    # >10 locations: incoming unread
        vnode(9014, 8014, available=7),                                         # clean
    ]


def planted_orders() -> list:
    return [
        order(1, lines=[line(9001, 2), line(9014, 1)]),
        order(2, lines=[line(9002, 1)]),
        order(3, lines=[line(9002, 4), line(9003, 1)]),
        order(4, lines=[line(9003, 2)]),
        order(5, test=True, lines=[line(9006, 1)]),                             # out of scope: not a sale
        order(6, cancelled=True, lines=[line(9006, 1)]),                        # out of scope
        order(7, lines=[line(None, 1, sku="CUSTOM-ITEM")]),                    # custom item: no variant
        order(8, lines=[line(9001, 1, raw_variant={"legacyResourceId": 9001})]),  # odd line variant: unreadable
        order(9, status="REFUNDED", refunded="20.00", lines=[line(9002, 2)]),  # refunded: still a sale of the window
    ]


# finding entity -> methodology id (every inventory finding: UNKNOWN, no figure)
PLANTED_EXPECTED = {
    "shopify-variant-9001": "inv_out_of_stock_linked",
    "shopify-variant-9002": "inv_oversold_and_out",
    "shopify-variant-9003": "inv_oversold",
    "shopify-variant-9004": "inv_continue_no_incoming",
    "shopify-variant-9005": "inv_out_of_stock_linked",
    "shopify-variant-9012": "inv_continue_no_incoming",
}


def clean_variants() -> list:
    return [vnode(9101, 8101, available=10, in_collection=True), vnode(9102, 8102, available=0, policy="CONTINUE",
                                                                       incoming=[12])]


def clean_orders() -> list:
    return [order(1, lines=[line(9101, 2), line(9102, 1)])]


def many_orders_of(variant: int, n: int) -> list:
    """``n`` orders of one variant, an hour apart (order 1 the newest)."""
    return [order(i, created=NOW - timedelta(hours=i), lines=[line(variant, 1)]) for i in range(1, n + 1)]


# ---- the switch-off fingerprint ------------------------------------------------------------------------------------

def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def off_fingerprint(tmp_path, service_cls, *, service_kw: dict, flag: bool) -> dict:
    """SHA-256 of what a sync of the planted store gives with the token holding only the order scopes: the sync
    answer, the snapshot bytes, the status, the ledger events and the GraphQL bodies sent. The same on main (base
    87e98a58) and on this lane with either switch off."""
    fake = InventoryShopify(orders=planted_orders(), variants=planted_variants(), scopes=("read_orders",))
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if flag:
        c["inventory_reads"] = True
    ledger = MemoryLedger()
    svc = service_cls(connections_file=write_connections(tmp_path, [c]), ledger=ledger, transport=fake.transport,
                      monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                      new_sync_id=lambda: "sync-1", **service_kw)
    synced = svc.sync("acme")
    return {"sync": _sha(synced), "snapshot": hashlib.sha256(svc.snapshot("acme")).hexdigest(),
            "status": _sha(svc.status("acme")), "ledger": _sha(ledger.events),
            "queries": _sha([b["query"] for b in fake.graphql_bodies])}
