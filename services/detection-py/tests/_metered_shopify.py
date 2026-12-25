"""A Shopify that costs what the real one costs, as far as we know it (red team round 2, L18): a bucket of points that
refills, a price for every query, refusals over 1,000 points and over what is left, cursors that name a place in the
list and not a page number, date filters, the 60 days ``read_orders`` can see, and orders that come and change while
somebody reads. The clock is a made-up one: nothing waits.

From the public pages (ADR 0020 S5 to S10): 1,000 points a query, 100 points a second on the Standard plan, the error
words. From memory, to be checked in the sandbox: the bucket of 2,000 points, the price of each field (_gql_cost.py),
0.3 s for an answer, the order of ties, ``created_at`` and ``updated_at`` filters side by side."""

from __future__ import annotations

import bisect
import json
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

import httpx

import _gql_cost as gql
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money,
                          only_asked, order, write_connections, write_secret)
from store_connector.service import StoreService

SHOP = "acme-store"


@cache
def price(query: str, first: int) -> int:
    return gql.estimated_cost(query, first)


def text(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Sale:
    """One order, small: its node is made when it is asked for. ``n`` is its place in time and its number."""
    n: int
    created: datetime
    state: str = "PAID"
    codes: int = 0
    lines: int = 2
    updated: datetime | None = None
    refunded: str = "0.00"
    customer: str | None = None

    @property
    def key(self) -> tuple:
        return self.created, self.n

    def node(self) -> dict:
        lines = [{"sku": f"S-{self.n}-{k}", "quantity": 1, "originalUnitPriceSet": money("20.00")}
                 for k in range(self.lines)]
        codes = [code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)][:self.codes]
        return order(self.n, codes=codes, lines=lines, status=self.state, refunded=self.refunded, extra={
            "createdAt": text(self.created), "updatedAt": text(self.updated or self.created),
            "customer": {"id": self.customer} if self.customer else None})


def sales(n: int, *, days: float = 59.0, at: datetime = NOW, unpaid: int = 25, stacked: int = 50, **more) -> list[Sale]:
    """``n`` orders spread over ``days``, every ``unpaid``-th pending, every ``stacked``-th with two codes."""
    gap = timedelta(days=days) / n
    return [Sale(k, (at - gap * k).replace(microsecond=0), state="PENDING" if k % unpaid == 0 else "PAID",
                 codes=2 if k % stacked == 1 else 0, **more) for k in range(1, n + 1)]


# One product and one menu link: the least a store must have for an audit (service.measure).
GOODS = {
    "products": [{"legacyResourceId": "1", "handle": "mug", "status": "ACTIVE",
                  "onlineStoreUrl": "https://acme-store.myshopify.com/products/mug", "variants": {
                      "pageInfo": {"hasNextPage": False}, "nodes": [
                          {"legacyResourceId": "11", "availableForSale": True, "price": "9.00",
                           "inventoryPolicy": "DENY"}]}}],
    "collections": [],
    "menus": [{"handle": "main", "items": [{"id": "gid://shopify/MenuItem/1", "title": "Mug", "type": "PRODUCT",
                                            "resourceId": "gid://shopify/Product/1", "url": "/products/mug",
                                            "items": []}]}]}


@dataclass
class Metered(FakeShopify):
    orders: list[Sale]
    clock: Clock
    rate: float = 100.0
    bucket: float = 2000.0
    latency: float = 0.3
    events: list = field(default_factory=list)              # (seconds from the start, what happens to the store)
    cursor_life: float | None = None                        # a cursor older than this is refused
    shared: float | None = None                             # another program leaves at most this many points free
    cheap: bool = False                                     # every query fits: pages of ten, for tests about size only
    before: Callable | None = None                          # (self, query, variables) -> an answer instead, or None
    catalog: dict = field(default_factory=dict)
    granted: tuple = ("read_orders",)

    def __post_init__(self) -> None:
        super().__init__(shops={SHOP: []}, tokens={SHOP: TOKEN}, scopes=self.granted, catalogs={SHOP: self.catalog})
        self.start = self.changed = self.clock.t
        self.left = self.bucket
        self.points, self.refused, self.throttled = 0.0, 0, 0
        self.asked: list[tuple] = []                        # (query, variables) of every orders request
        self.given: list[str] = []                          # the number of every order handed out
        self._sort()

    def _sort(self) -> None:
        self.orders.sort(key=lambda s: s.key, reverse=True)

    @property
    def now(self) -> datetime:
        return NOW + timedelta(seconds=self.clock.t - self.start)

    def change(self, n: int, **facts) -> None:
        """Order ``n`` is changed now, as a payment, a refund or an edit does it."""
        self.orders = [replace(s, updated=self.now, **facts) if s.n == n else s for s in self.orders]

    def refund(self, n: int) -> None:
        self.change(n, state="REFUNDED", refunded="40.00")

    def place(self, sale: Sale) -> None:
        self.orders.append(replace(sale, created=self.now.replace(microsecond=0)))
        self._sort()

    def _found(self, q: str) -> list[Sale]:
        """The orders this search text finds, newest first. Any other text stops the test."""
        since, until, changed = None, None, None
        for term in q.split():
            name, op, at = re.fullmatch(r"(created_at|updated_at):([<>]=)'([0-9T:-]+Z)'", term).groups()
            at = datetime.fromisoformat(at)
            if name == "updated_at":
                assert op == ">="
                changed = at
            elif op == ">=":
                since = at
            else:
                until = at
        if "read_all_orders" not in self.granted:
            since = max(since, self.now - timedelta(days=60))

        def newest_first(s: Sale) -> float:
            return -s.created.timestamp()
        first = bisect.bisect_left(self.orders, -until.timestamp(), key=newest_first) if until else 0
        last = bisect.bisect_right(self.orders, -since.timestamp(), key=newest_first)
        return [s for s in self.orders[first:last] if changed is None or (s.updated or s.created) >= changed]

    def _orders(self, query: str, v: dict) -> dict:
        found = self._found(v["q"])
        at = 0
        if v["after"]:
            made, created, n = v["after"].split("|")
            if self.cursor_life is not None and self.clock.t - float(made) > self.cursor_life:
                raise LookupError
            at = bisect.bisect_right(found, (-datetime.fromisoformat(created).timestamp(), -int(n)),
                                     key=lambda s: (-s.created.timestamp(), -s.n))
        page = found[at:at + v["first"]]
        self.given += [str(5000 + s.n) for s in page]
        nodes = [only_asked(s.node(), query) for s in page]
        for node in nodes:
            if "customer {" not in query:
                node.pop("customer")
        end = f"{self.clock.t}|{text(page[-1].created)}|{page[-1].n}" if page else None
        return {"orders": {"pageInfo": {"hasNextPage": at + len(page) < len(found), "endCursor": end}, "nodes": nodes}}

    @staticmethod
    def _paid(data: dict) -> float:
        """The estimator's own price for what the answer really holds."""
        if "orders" not in data:
            return 10.0
        return 2 + sum(9 + 2 * len(n["discountApplications"]["nodes"]) + ("customer" in n) + sum(
            3 + bool(li.get("variant")) + 4 * len(li["discountAllocations"]) for li in n["lineItems"]["nodes"])
            for n in data["orders"]["nodes"])

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.clock.t += self.latency
        while self.events and self.events[0][0] <= self.clock.t - self.start:
            self.events.pop(0)[1](self)
        self.left = min(self.bucket, self.left + (self.clock.t - self.changed) * self.rate)
        self.changed = self.clock.t
        if self.shared is not None:
            self.left = min(self.left, self.shared)
        body = json.loads(request.content)
        query, v = body["query"], body.get("variables") or {}
        if self.before is not None and (instead := self.before(self, query, v)) is not None:
            return instead
        asked = 100 if self.cheap else price(query, v.get("first", 1))
        if asked > gql.MAX_SINGLE_QUERY_COST:
            self.refused += 1
            return self._error("MAX_COST_EXCEEDED", asked)
        if asked > self.left:
            self.throttled += 1
            return self._error("THROTTLED", asked)
        if query.startswith("query RrOrdersCount("):
            n = len(self._found(v["q"]))
            data = {"ordersCount": {"count": min(n, v["limit"]), "precision": "EXACT" if n <= v["limit"]
                                    else "AT_LEAST"}}
        elif query.startswith("query RrOrders("):
            self.asked.append((query, v))
            try:
                data = self._orders(query, v)
            except LookupError:
                return self._error(None, asked)
        else:
            asked_for = " url" in query                       # a field is given only to a query that names it
            data = json.loads(super().handle(request).content, object_hook=lambda o: {
                k: x for k, x in o.items() if k != "url" or asked_for})["data"]
        self.requests = self.requests[:0]
        paid = min(self._paid(data), asked)
        self.left -= paid
        self.points += paid
        return self.json({"data": data, "extensions": self._cost(asked, paid)})

    def _cost(self, asked: float, paid: float | None) -> dict:
        return {"cost": {"requestedQueryCost": asked, "actualQueryCost": paid, "throttleStatus": {
            "maximumAvailable": self.bucket, "currentlyAvailable": round(self.left, 2), "restoreRate": self.rate}}}

    def _error(self, code: str | None, asked: float) -> httpx.Response:
        error = {"message": "no"} | ({"extensions": {"code": code}} if code else {})
        return self.json({"errors": [error], "extensions": self._cost(asked, None)})


class Desk:
    """A store service in front of a metered store, and a caller that asks until it is told to stop. ``restart`` is a
    new process: what lived in memory only is gone."""

    def __init__(self, folder, shopify: Metered, *, budget: dict | None = None, wait: float = 0.0, **switches):
        self.folder, self.shopify, self.wait = folder, shopify, wait
        self.entry = conn("acme", SHOP, write_secret(folder, "t", TOKEN), **(budget or {}))
        self.switches = {"payment_checks_enabled": True, **switches}
        self.ledger, self.compliance = MemoryLedger(), AllowCompliance()
        self.answers: list[str] = []
        self.restart()

    def register(self, **changes) -> None:
        self.entry |= changes
        write_connections(self.folder, [self.entry])

    def restart(self) -> None:
        self.service = StoreService(
            connections_file=write_connections(self.folder, [self.entry]), ledger=self.ledger,
            transport=self.shopify.transport, monotonic=self.shopify.clock.monotonic, sleep=self.shopify.clock.sleep,
            now=lambda: self.shopify.now, compliance=self.compliance, **self.switches)

    def step(self) -> dict | None:
        """One sync: its answer, or None with the reason at the end of ``answers``."""
        try:
            got = self.service.sync("acme")
        except Exception as e:  # noqa: BLE001 - the test reads the word
            self.answers.append(getattr(e, "code", repr(e)))
            self.shopify.clock.t += self.wait
            return None
        self.answers.append("read")
        return got

    def read(self, steps: int = 200, going_on: tuple = ("STORE_READ_NOT_FINISHED",)) -> dict:
        while len(self.answers) < steps:
            got = self.step()
            if got is not None:
                return got
            assert self.answers[-1] in going_on, self.answers[-5:]
        raise AssertionError(f"not read in {steps} steps")

    def snapshot(self) -> dict:
        return json.loads(self.service.snapshot("acme"))


def table(sizes: list[int]) -> None:
    """What stores of these sizes cost to read, two lines an order, each step at once after the last."""
    print("orders | steps | calls | refused for cost | throttled | points | minutes | read twice | handed over, unpaid")
    for n in sizes:
        with tempfile.TemporaryDirectory() as folder:
            shop = Metered(sales(n, stacked=100), Clock())
            desk = Desk(Path(folder), shop, budget={"max_orders": 10_000, "max_cost_points": 400_000})
            told = desk.service.measure("acme")
            start, points = shop.clock.t, shop.points
            got = desk.read()
            snap = desk.snapshot()
            assert got["orders_read"] == n == len(set(shop.given)), got
            print(n, len(desk.answers), len(shop.asked), shop.refused, shop.throttled, round(shop.points - points),
                  round((shop.clock.t - start) / 60, 1), len(shop.given) - n,
                  f"{len(snap['orders'])}, {len(snap['payments'])}", sep=" | ")
            print("   told before:", {k: told[k] for k in ("orders_in_window", "readable", "read_seconds", "steps")})


if __name__ == "__main__":
    table([int(a) for a in sys.argv[1:]] or [100, 1_000, 10_000])
