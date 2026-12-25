"""A fake Shopify that answers ANY composed orders form with exactly the order fields it selects, plus a one-call sync
runner (orders-read fix 1, Dec 11 2026; adapted from the AEGIS int7 red-team harness). Fake data only: no real store,
order, customer or rate.

``hook(fake, body, query, idx)`` may return an httpx.Response that replaces the answer to the idx-th orders request
(0-based). ``pager(fake, nodes, variables, idx)`` may replace the page slicing and return (page, has_next, cursor):
that is how a test repeats an order on a later page (a duplicate across pages, or a cursor reset partway)."""

from __future__ import annotations

import json
import tempfile

import _gql_cost as gq
import _shipfee_fixtures as sfx
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, in_window,
                          only_asked, write_connections, write_secret)
from store_connector.service import StoreService

FAKE_CUSTOMER = {"id": "gid://shopify/Customer/" + "5550100" * 2}      # fake, built from a 555-01xx pattern


def wanted_fields(query: str) -> set:
    return set(gq.names(gq.order_node(gq.parse(query))))


class AnyFormShopify(FakeShopify):
    def __init__(self, nodes, *, hook=None, pager=None, customer=lambda n, i: FAKE_CUSTOMER, **kw):
        super().__init__(orders=nodes, **kw)
        self.hook, self.pager, self.customer = hook, pager, customer
        self.orders_bodies: list = []

    def handle(self, request):
        body = json.loads(request.content) if request.content else {}
        query = body.get("query", "")
        if not query.startswith("query RrOrders("):
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        idx = len(self.orders_bodies)
        self.orders_bodies.append(body)
        if self.hook is not None:
            r = self.hook(self, body, query, idx)
            if r is not None:
                return r
        want = wanted_fields(query)
        nodes = []
        for i, n in enumerate(in_window(self.shops["acme-store"], body["variables"]["q"])):
            n = dict(n)
            n.setdefault("customer", self.customer(n, i))
            n.setdefault("presentmentCurrencyCode", "USD")
            n.setdefault("totalPriceSet", {"shopMoney": {"amount": "100.00", "currencyCode": "USD"},
                                           "presentmentMoney": {"amount": "100.00", "currencyCode": "USD"}})
            n.setdefault("shippingLines", {"pageInfo": {"hasNextPage": False}, "nodes": []})
            n = only_asked(n, query)
            nodes.append({k: v for k, v in n.items() if k in want})
        v = body["variables"]
        if self.pager is not None:
            page, has_next, end = self.pager(self, nodes, v, idx)
            page = [only_asked(n, query) for n in page]
        else:
            start = int(v["after"].split(":")[1]) if v["after"] else 0
            page = nodes[start:start + v["first"]]
            nxt = start + len(page)
            has_next, end = nxt < len(nodes), (f"c:{nxt}" if page else None)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": has_next, "endCursor": end},
                                              "nodes": page}}, "extensions": cost()})


def err(fake, code, msg="refused", cst=None):
    e = {"message": msg}
    if code is not None:
        e["extensions"] = {"code": code}
    return fake.json({"errors": [e], "extensions": cst if cst is not None else cost()})


def repeat_on_page_two(mutate, ids_from: int = 0, ids_to: int = 4, page: int = 4):
    """A pager: pages of ``page`` orders; the second page first repeats orders [ids_from, ids_to) of the store, each
    passed through ``mutate`` (a dict -> dict on a deep copy). ``mutate`` returning the node unchanged is an identical
    repeat."""
    def pager(fake, nodes, v, idx):
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        out = nodes[start:start + page]
        if start == page:
            out = [mutate(json.loads(json.dumps(n))) for n in nodes[ids_from:ids_to]] + out
        return out[:v["first"]], start + page < len(nodes), f"c:{start + page}"
    return pager


def run_sync(fake, *, rules: bool = False, tmp=None, entry: dict | None = None, **switches):
    """One sync of the fake store 'acme'. Returns (service, result or None, error code or None, snapshot dict or
    None)."""
    d = tmp or tempfile.mkdtemp()
    entry = conn("acme", "acme-store", write_secret(d, "t", TOKEN)) | (entry or {})
    if rules:
        entry["shipping_fee_rules"] = sfx.RULES
    svc = StoreService(connections_file=write_connections(d, [entry]), ledger=MemoryLedger(), transport=fake.transport,
                       monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), **switches)
    result = error = None
    try:
        result = svc.sync("acme")
    except Exception as e:  # noqa: BLE001 - the test reads the code
        error = getattr(e, "code", type(e).__name__)
    snap = svc._snapshots.get("acme")
    return svc, result, error, (json.loads(snap.body) if snap is not None else None)
