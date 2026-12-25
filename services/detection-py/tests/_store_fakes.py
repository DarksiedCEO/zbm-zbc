"""Fakes for the store connector tests (ADR 0020): a fake Shopify GraphQL Admin API behind httpx.MockTransport, an
injected clock, an in-memory ledger, and secret/connection file writers. No network, no wall clock."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import httpx

from store_connector import shopify_models as m

TOKEN = "shpat_TESTONLY_9f8e7d6c5b4a39281706f5e4d3c2b1a0"          # a fake value, never a real token
TOKEN_B = "shpat_TESTONLY_b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0"
CC_ID = "cc-client-id-TESTONLY-1234567890"
CC_SECRET = "cc-secret-TESTONLY-abcdefabcdefabcdefabcdef"
CC_TOKEN = "shpat_TESTONLY_exchanged_aaaaaaaaaaaaaaaaaaaaaaaa"
NOW = datetime(2026, 10, 24, 12, 0, 0, tzinfo=timezone.utc)
SECRETS = (TOKEN, TOKEN_B, CC_ID, CC_SECRET, CC_TOKEN)


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


class MemoryLedger:
    """In-memory ledger. ``read_events`` answers like ``HttpLedger.read_events`` (ledger-rust GET /ledger/entries for
    one department): ``department`` is the department its entries carry (the fixer's tests read them back)."""

    def __init__(self, fail_types: tuple = (), department: str = "rr_fix"):
        self.events: list[dict] = []
        self.fail_types = fail_types
        self.department = department

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        from store_connector.ledger import LedgerNotRecorded
        if event_type in self.fail_types:
            raise LedgerNotRecorded("down")
        self.events.append({"event_id": event_id, "event_type": event_type, "subject_id": subject_id,
                            "payload": json.loads(json.dumps(payload, default=str)), "summary": summary})

    def read_events(self, after_seq, limit: int) -> list:
        from store_connector.ledger import payload_sha256
        start = 0 if after_seq is None else after_seq + 1
        return [{"kind": "event", "seq": n, "event_id": e["event_id"], "department": self.department,
                 "event_type": e["event_type"], "actor": "detection_py", "subject_id": e["subject_id"],
                 "payload_sha256": payload_sha256(e["payload"]), "summary": e["summary"],
                 "recorded_at": "2026-10-24T12:00:00Z"}
                for n, e in enumerate(self.events) if n >= start][:limit]

    def __repr__(self) -> str:
        return "MemoryLedger()"


def money(amount: str, cur: str = "USD") -> dict:
    return {"shopMoney": {"amount": amount, "currencyCode": cur}}


def code_app(code: str, *, pct: float | None = None, amount: str | None = None, alloc: str = "ACROSS",
             sel: str = "ALL", target: str = "LINE_ITEM") -> dict:
    value = ({"__typename": "PricingPercentageValue", "percentage": pct} if pct is not None
             else {"__typename": "MoneyV2", "amount": amount, "currencyCode": "USD"})
    return {"__typename": "DiscountCodeApplication", "allocationMethod": alloc, "targetSelection": sel,
            "targetType": target, "value": value, "code": code}


def allocation(index: int, amount: str) -> dict:
    return {"allocatedAmountSet": money(amount), "discountApplication": {"index": index}}


def shopify_allocations(apps: list, lines: list) -> list:
    """Per-line ``discountAllocations`` as Shopify records them for order-level (ALL / LINE_ITEM) discounts, per its
    combination rules (help.shopify.com/manual/discounts/discount-combinations): every percentage discount is
    computed on the same subtotal, then fixed-amount discounts apply to what is left. The whole amount is put on the
    first priced line (only the per-application sum matters to the connector). Shipping discounts get none."""
    out = [[] for _ in lines]
    priced = [i for i, li in enumerate(lines) if Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) > 0
              and li["quantity"] > 0]
    if not priced:
        return out
    subtotal = sum(Decimal(lines[i]["originalUnitPriceSet"]["shopMoney"]["amount"]) * lines[i]["quantity"]
                   for i in priced)
    pct_given = Decimal("0.00")
    for a in apps:
        if a["targetType"] == "LINE_ITEM" and a["value"]["__typename"] == "PricingPercentageValue":
            g = (subtotal * Decimal(str(a["value"]["percentage"])) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
            pct_given += g
            if g > 0:
                out[priced[0]].append(allocation(a["index"], str(g)))
    remaining = subtotal - pct_given
    for a in apps:
        if a["targetType"] == "LINE_ITEM" and a["value"]["__typename"] == "MoneyV2":
            g = max(min(Decimal(a["value"]["amount"]), remaining), Decimal("0.00"))
            remaining -= g
            if g > 0:
                out[priced[0]].append(allocation(a["index"], str(g)))
    return out


def order(n: int, *, codes: list | None = None, lines: list | None = None, status: str = "PAID",
          created: datetime | None = None, test: bool = False, cancelled: bool = False,
          more_lines: bool = False, extra: dict | None = None, refunded: str = "0.00",
          allocations: list | None = None, total_discounts: str | None = None, edited: bool = False) -> dict:
    """A fake Shopify order node. Discount applications get their position as ``index`` unless they carry one;
    lines get ``currentQuantity = quantity`` unless set, and ``discountAllocations`` from ``allocations`` (one list
    per line) or, by default, as Shopify would record them (``shopify_allocations``)."""
    apps = [{"index": i, **a} for i, a in enumerate(codes or [])]
    lines = [dict(li) for li in (lines if lines is not None else
                                 [{"sku": f"SKU-{n}", "quantity": 2, "originalUnitPriceSet": money("50.00")}])]
    for li in lines:
        li.setdefault("currentQuantity", li["quantity"])
    try:
        default_allocs = shopify_allocations(apps, lines)
    except (ArithmeticError, KeyError, TypeError, ValueError):
        default_allocs = [[] for _ in lines]   # malformed money in a test of the money checks: nothing allocated
    for i, li in enumerate(lines):
        li.setdefault("discountAllocations", allocations[i] if allocations is not None else default_allocs[i])
    if total_discounts is None:     # default: what Shopify records, the sum of every line allocation
        try:
            total_discounts = str(sum((Decimal(al["allocatedAmountSet"]["shopMoney"]["amount"])
                                       for li in lines for al in li["discountAllocations"]), Decimal("0.00")))
        except (ArithmeticError, KeyError, TypeError, ValueError):
            total_discounts = "0.00"
    node = {
        "legacyResourceId": str(5000 + n),
        "createdAt": (created or (NOW - timedelta(hours=n))).isoformat().replace("+00:00", "Z"),
        "cancelledAt": (NOW - timedelta(hours=1)).isoformat() if cancelled else None,
        "test": test,
        "currencyCode": "USD",
        "displayFinancialStatus": status,
        "edited": edited,
        "totalRefundedSet": money(refunded),
        "totalDiscountsSet": money(total_discounts),
        "discountApplications": {"pageInfo": {"hasNextPage": False}, "nodes": apps},
        "lineItems": {"pageInfo": {"hasNextPage": more_lines}, "nodes": lines},
    }
    if extra:
        node.update(extra)
    return node


def cost(requested=100, actual=50, available=900, restore=100, maximum=1000) -> dict:
    return {"cost": {"requestedQueryCost": requested, "actualQueryCost": actual,
                     "throttleStatus": {"maximumAvailable": maximum, "currentlyAvailable": available,
                                        "restoreRate": restore}}}


# the forms without a customer, with and without the audit's fields
PLAIN_FORMS = frozenset(m.compose(g) for g in m._ORDERS_MODELS if m.CUSTOMER_ID not in g)
MAX_PAGE_SIZE = 250            # Shopify's largest ``first``


def in_window(nodes: list, q: str) -> list:
    """The orders Shopify returns for our one search text, ``created_at:>='<instant>'``. Any other text is a mistake of
    the caller and stops the test (red team round 2, L18: this fake used to give back orders of any age)."""
    found = re.fullmatch(r"created_at:>='([0-9T:-]+)Z'", q)
    assert found, f"unexpected orders filter {q!r}"
    start = datetime.fromisoformat(found[1]).replace(tzinfo=timezone.utc)
    return [n for n in nodes if datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00")) >= start]


def variant_of(sku: str | None) -> dict | None:
    """A made-up variant for a made-up SKU: the same SKU, the same variant; no SKU, an item Shopify knows no variant
    of. A test about SKUs and variants that do not go together gives the line its own ``variant``."""
    return {"legacyResourceId": str(int.from_bytes(hashlib.sha256(sku.encode()).digest()[:6]))} if sku else None


def only_asked(node: dict, query: str) -> dict:
    """The order with the fields the audit may ask for on top of main's exactly as this query names them: left out
    when not asked for, made up when asked for and the test gave none. Any other odd field of a test gets through."""
    made = {"updatedAt": node["createdAt"], "paymentGatewayNames": ["shopify_payments"]}
    node = {k: v for k, v in node.items() if k not in made} | {
        k: node.get(k, v) for k, v in made.items() if k in query}
    lines = node.get("lineItems")
    if isinstance(lines, dict):
        made = {k: f for k, f in (("variant", lambda li: variant_of(li.get("sku"))), ("isGiftCard", lambda li: False))
                if k in query}
        node["lineItems"] = {**lines, "nodes": [
            {k: v for k, v in li.items() if k not in ("variant", "isGiftCard")}
            | {k: li[k] if k in li else f(li) for k, f in made.items()} for li in lines["nodes"]]}
    return node


PLAIN_OF = {m.compose(g): m.compose(g - frozenset(m.AUDIT_GROUPS)) for g in m._ORDERS_MODELS} | {
    m.PREFLIGHT_ZONE_QUERY: m.PREFLIGHT_QUERY}


def plain(query: str) -> str:
    """The query without the fields the audit adds to every form while the payment or the catalog checks are on (their
    own tests: test_orders_audit_fields.py), so a test about another field names main's or its own lane's form."""
    return PLAIN_OF.get(query, query)


def audit_nodes(raw: list) -> list:
    """The orders parsed as a read with the audit's fields gives them."""
    query, model = m.orders_form(frozenset(m.AUDIT_GROUPS))
    page = {"orders": {"pageInfo": {"hasNextPage": False}, "nodes": [only_asked(n, query) for n in raw]}}
    return model.model_validate_json(json.dumps(page)).orders.nodes


class FakeShopify:
    """A scripted Shopify. ``script`` (optional) is a list of callables/responses consumed per GraphQL request
    before the default behaviour; each entry is an httpx.Response or a function(request) -> httpx.Response."""

    def __init__(self, shops: dict | None = None, *, scopes=("read_orders",), currency="USD", orders=None,
                 tokens=None, version=m.API_VERSION, script=None, cc_scope="read_orders", catalogs=None,
                 any_age: bool = False):
        """``any_age``: a Shopify that ignores the date filter; only for a test about such an answer."""
        self.zone: str | None = None                # what the shop says its time zone is (None: nothing)
        self.shops = shops or {"acme-store": orders if orders is not None else []}
        self.any_age = any_age
        self.scopes = list(scopes)
        self.currency = currency
        self.tokens = tokens or {"acme-store": TOKEN}
        self.version = version
        self.script = list(script or [])
        self.cc_scope = cc_scope
        self.requests: list[httpx.Request] = []
        self.graphql_bodies: list[dict] = []
        # shop handle -> {"products": [...], "collections": [...], "menus": [...]} (Shopify node shapes); a shop
        # with no entry answers every catalog query with an empty connection
        self.catalogs = catalogs or {}

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def json(self, obj, status=200, headers=None) -> httpx.Response:
        h = {"content-type": "application/json", "x-shopify-api-version": self.version}
        h.update(headers or {})
        return httpx.Response(status, content=json.dumps(obj).encode(), headers=h)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        assert request.url.scheme == "https" and host.endswith(".myshopify.com"), request.url
        handle = host[: -len(".myshopify.com")]
        if request.url.path == "/admin/oauth/access_token":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            if form.get("client_id") != CC_ID or form.get("client_secret") != CC_SECRET:
                return httpx.Response(401, content=b"{}")
            self.tokens[handle] = CC_TOKEN
            return httpx.Response(200, headers={"content-type": "application/json"},
                                  content=json.dumps({"access_token": CC_TOKEN, "scope": self.cc_scope,
                                                      "expires_in": 86399}).encode())
        assert request.url.path == f"/admin/api/{m.API_VERSION}/graphql.json"
        body = json.loads(request.content)
        self.graphql_bodies.append(body)
        if self.script:
            step = self.script.pop(0)
            if step is not None:
                return step(request) if callable(step) else step
        if request.headers.get("x-shopify-access-token") != self.tokens.get(handle):
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        if body["query"] in (m.PREFLIGHT_QUERY, m.PREFLIGHT_ZONE_QUERY):
            return self.json({"data": {"shop": {"currencyCode": self.currency,
                                                "myshopifyDomain": f"{handle}.myshopify.com",
                                                **({"ianaTimezone": self.zone} if "ianaTimezone" in body["query"]
                                                   else {})},
                                       "currentAppInstallation": {"accessScopes":
                                                                  [{"handle": s} for s in self.scopes]}},
                              "extensions": cost(requested=2, actual=2)})
        catalog_field = {m.PRODUCTS_QUERY: "products", m.COLLECTIONS_QUERY: "collections",
                         m.MENUS_QUERY: "menus", m.MENUS_QUERY_NO_ADDRESS: "menus"}.get(body["query"])
        if catalog_field is not None:
            return self._page(catalog_field, self.catalogs.get(handle, {}).get(catalog_field, []), body["variables"])
        # Lane N: the shipping-fee form of the orders query is sent only with its switch on (tests check which)
        assert body["query"] in PLAIN_FORMS
        v = body["variables"]
        assert 1 <= v["first"] <= MAX_PAGE_SIZE, v
        nodes = self.shops[handle] if self.any_age else in_window(self.shops[handle], v["q"])
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = [only_asked(n, body["query"]) for n in nodes[start:start + v["first"]]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}},
                          "extensions": cost()})

    def _page(self, field: str, nodes: list, v: dict) -> httpx.Response:
        assert 1 <= v["first"] <= MAX_PAGE_SIZE, v
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {field: {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                        "endCursor": f"c:{nxt}" if page else None},
                                           "nodes": page}},
                          "extensions": cost()})


CATALOG_SCOPES = ("read_orders", "read_products", "read_online_store_navigation")
FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load_catalog_fixture(name: str) -> dict:
    """A hand-built catalog fixture (tests/fixtures/catalog_<name>.json): Shopify node lists plus the expected
    findings per methodology id. Not a real store."""
    with open(os.path.join(FIXTURES_DIR, f"catalog_{name}.json")) as f:
        return json.load(f)


def write_secret(dirpath, name: str, value: str, mode: int = 0o600) -> str:
    p = os.path.join(str(dirpath), name)
    with open(p, "w") as f:
        f.write(value + "\n")
    os.chmod(p, mode)
    return p


def write_connections(dirpath, conns: list, name: str = "connections.json") -> str:
    p = os.path.join(str(dirpath), name)
    with open(p, "w") as f:
        json.dump({"version": 1, "connections": conns}, f)
    os.chmod(p, 0o600)
    return p


def conn(client_id: str, shop: str, token_file: str, **budget) -> dict:
    c = {"client_id": client_id, "platform": "shopify", "shop": shop,
         "credential": {"kind": "static_token", "token_file": token_file},
         "approval": {"approved_by": "andre", "approved_on": "2026-10-24", "approval_ref": "andre-approval-1"}}
    if budget:
        c["budget"] = budget
    return c


# ---- ADR 0024: the Compliance (38) gate --------------------------------------------------------------------------
# TEST-ONLY: Compliance answers a current ALLOW for every client unless told otherwise. The production default
# (NotConfiguredCompliance) refuses every client; the connector's other tests run behind this fake, as they do behind
# a fake Shopify and a memory ledger. test_compliance_gate_adr0024.py tests the gate itself.


class AllowCompliance:
    connected = True

    def __init__(self):
        self.refuse: set = set()
        self.unavailable = False
        self.asked: list = []

    def require_allow(self, client_id: str) -> dict:
        from store_connector.reasons import StoreError
        self.asked.append(client_id)
        if self.unavailable:
            raise StoreError("COMPLIANCE_UNAVAILABLE")
        if client_id in self.refuse:
            raise StoreError("COMPLIANCE_NOT_ACTIVATED")
        return {"ruling_id": f"cmp-rul-{client_id}", "jurisdiction": "US-CA"}
