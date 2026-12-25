"""A made-up store that keeps its own plain list of what it is made of, and a second, independent way to work out what
the client's page must say about it. Nothing here imports from ``src``: the numbers come from the list alone, so a
mistake in the checks, in the accounts or in the page cannot be made here too. Fake data only.

``Made`` (an order) and ``Link`` (a menu link) are the facts. ``nodes`` / ``catalog`` turn them into Shopify's shapes,
``expected`` counts them by hand, ``Page`` reads the visible words of the HTML page."""

from __future__ import annotations

import random
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from html.parser import HTMLParser

from _store_fakes import code_app, money, order

DAY = timedelta(days=1)
UNPAID = ("AUTHORIZED", "PENDING", "PARTIALLY_PAID", "EXPIRED", "VOIDED")
MIN_AGE = {"AUTHORIZED": 3, "PENDING": 7, "PARTIALLY_PAID": 7, "EXPIRED": 7, "VOIDED": 7}
STACKED, UNPAID_T, DEAD, EMPTY, UNBUYABLE, FREE = (
    "Discount codes used together", "Payments that never completed", "Menu links that lead nowhere",
    "Menu links to empty collections", "Products shoppers can open but not buy", "Items on sale for $0.00")


@dataclass(frozen=True)
class Made:
    n: int
    age: float                      # days before the read
    state: str = "PAID"
    codes: int = 0                  # discount codes on it, 10 % and then 20 %
    other: str = ""                 # "" | "automatic" | "shipping"
    item: str = ""                  # the variant it holds; "" = one nobody else has
    test: bool = False
    cancelled: bool = False
    stored: str = ""                # a gift card or store credit was among its payments: the gateway's name
    gift: bool = False              # a gift card is in the basket too
    no_id: bool = False             # the line has no variant id (a deleted item): the same as nothing, whatever its SKU
    copy: str = ""                  # "" | "same" | "later_refunded" | "undated_refunded"


# links this audit does not look at: they lead to no product and no collection
ELSEWHERE = {"page": "PAGE", "blog": "BLOG", "article": "ARTICLE", "policy": "SHOP_POLICY", "home": "FRONTPAGE",
             "search": "SEARCH", "all products": "CATALOG", "all collections": "COLLECTIONS"}


@dataclass(frozen=True)
class Link:
    n: int
    kind: str                       # "good" | "gone" | "draft" | "empty" | "full" | "typed" | one of ELSEWHERE


@dataclass(frozen=True)
class World:
    orders: tuple = ()
    links: tuple = ()
    sold_out: int = 0               # live products with nothing to buy
    free: int = 0                   # live products at $0.00
    cut_at: int = 0                 # the read stops after this many orders (0: never)
    extra: dict = field(default_factory=dict)


def _node(o: Made, at: datetime) -> list[dict]:
    apps = [code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)][:o.codes]
    if o.other == "automatic":
        apps.append({"__typename": "AutomaticDiscountApplication", "allocationMethod": "ACROSS",
                     "targetSelection": "ALL", "targetType": "LINE_ITEM",
                     "value": {"__typename": "PricingPercentageValue", "percentage": 5.0}})
    if o.other == "shipping":
        apps.append(code_app("FREESHIP", pct=100.0, target="SHIPPING_LINE"))
    item = o.item or f"own-{o.n}"
    number = 1 + sum(ord(c) * 131 ** i for i, c in enumerate(item)) % 10 ** 12
    line = {"sku": item, "quantity": 1, "originalUnitPriceSet": money("100.00"),
            "variant": None if o.no_id else {"legacyResourceId": str(number)}, "isGiftCard": False}
    gift = [{**line, "sku": "GIFT", "variant": {"legacyResourceId": "77"}, "isGiftCard": True}] * o.gift
    created = at - timedelta(days=o.age)
    node = order(o.n, codes=apps, lines=[line, *gift], status=o.state, created=created, test=o.test,
                 cancelled=o.cancelled, refunded="70.00" if o.state == "REFUNDED" else "0.00", extra={
                     "updatedAt": _z(created), "paymentGatewayNames": ["shopify_payments", *filter(None, [o.stored])]})
    if o.copy == "same":
        return [node, dict(node)]
    if o.copy:
        later = {**node, "displayFinancialStatus": "REFUNDED", "totalRefundedSet": money("70.00"),
                 "updatedAt": _z(at - timedelta(hours=1)) if o.copy == "later_refunded" else node["updatedAt"]}
        return [node, later]
    return [node]


def _z(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def nodes(w: World, at: datetime) -> list[dict]:
    return [n for o in sorted(w.orders, key=lambda o: o.age) for n in _node(o, at)]


def _product(n: int, *, status="ACTIVE", sale=True, price="25.00") -> dict:
    return {"legacyResourceId": str(n), "handle": f"thing-{n}", "status": status,
            "onlineStoreUrl": f"https://example.com/products/thing-{n}" if status == "ACTIVE" else None,
            "variants": {"pageInfo": {"hasNextPage": False}, "nodes": [{
                "legacyResourceId": str(n + 50_000), "availableForSale": sale, "price": price,
                "inventoryPolicy": "DENY"}]}}


def catalog(w: World) -> dict:
    products, collections, items = [_product(1)], [], []
    products += [_product(100 + i, sale=False) for i in range(w.sold_out)]
    products += [_product(300 + i, price="0.00") for i in range(w.free)]
    for k in w.links:
        kind, target = {"typed": ("HTTP", None), **{k: (t, None) for k, t in ELSEWHERE.items()},
                        "page": ("PAGE", f"gid://shopify/Page/{k.n}"),
                        "good": ("PRODUCT", "gid://shopify/Product/1"),
                        "gone": ("PRODUCT", f"gid://shopify/Product/{900_000 + k.n}"),
                        "draft": ("PRODUCT", f"gid://shopify/Product/{1000 + k.n}")}.get(
                            k.kind, ("COLLECTION", f"gid://shopify/Collection/{2000 + k.n}"))
        if k.kind == "draft":
            products.append(_product(1000 + k.n, status="DRAFT"))
        if k.kind in ("empty", "full"):
            collections.append({"legacyResourceId": str(2000 + k.n), "handle": f"group-{k.n}", "productsCount": {
                "count": 4 * (k.kind == "full"), "precision": "EXACT"}})
        items.append({"id": f"gid://shopify/MenuItem/{k.n}", "title": f"Link {k.n}", "type": kind,
                      "resourceId": target, "items": []})
    return {"products": products, "collections": collections,
            "menus": [{"handle": "main-menu", "items": items}] if items else []}


# --- what the page must say, counted from the list -------------------------------------------------------------------

@dataclass
class Want:
    read: int
    looked: int
    found: int
    left: Counter
    cut: bool = False
    groups: int = 0
    named: frozenset = frozenset()          # unpaid orders with a later paid one


def _seen(w: World) -> list[Made]:
    """The orders the read reaches: newest first, up to the cut."""
    newest = sorted(w.orders, key=lambda o: o.age)
    return newest[:w.cut_at] if w.cut_at else newest


def _resolved(o: Made) -> Made | None:
    """The one state an order is judged in; None when its copies differ and nothing says which is later."""
    if o.copy == "undated_refunded":
        return None
    return replace(o, state="REFUNDED", copy="") if o.copy == "later_refunded" else o


def expected_stacked(w: World) -> Want:
    seen, left, looked, found = _seen(w), Counter(), 0, 0
    for o in seen:
        r = _resolved(o)
        why = ("came back twice" if r is None else "test order" if r.test else "cancelled" if r.cancelled else
               "refund" if r.state in ("REFUNDED", "PARTIALLY_REFUNDED") else
               "not paid" if r.state in UNPAID and r.state != "PARTIALLY_PAID" else
               "automatic" if r.other == "automatic" else
               "gift card" if r.gift and r.codes + (r.other == "shipping") >= 2 else
               "shipping" if r.other == "shipping" else None)
        if why:
            left[why] += 1
            continue
        looked += 1
        found += r.codes >= 2
    return Want(len(seen), looked, found, left, cut=len(seen) < len(w.orders))


def expected_unpaid(w: World) -> Want:
    seen, left, looked, open_ = _seen(w), Counter(), 0, []
    seen = [replace(o, item="") if o.no_id else replace(o, item=f"{o.item} and a gift") if o.gift and o.item else o
            for o in seen]
    paid = [o for o in seen if (r := _resolved(o)) and r.state in ("PAID", "PARTIALLY_REFUNDED") and o.item
            and not o.test and not o.cancelled]
    used: set = set()
    settled: set = set()
    for p in sorted(paid, key=lambda o: -o.age):                    # each paid order settles one earlier attempt
        near = [o for o in seen if o.state in UNPAID and o.item == p.item and 0 < o.age - p.age <= 7
                and o.n not in used and not o.test and not o.cancelled and not o.copy]
        if near:
            pick = min(near, key=lambda o: (o.age, -o.n))
            used.add(pick.n)
            settled.add(pick.n)
    for o in seen:
        r = _resolved(o)
        why = ("came back twice" if r is None else "test order" if r.test else "cancelled" if r.cancelled else None)
        if why is None and r.state in UNPAID:
            why = ("later paid order" if r.n in settled else "too new" if r.age < MIN_AGE[r.state] else None)
        if why:
            left[why] += 1
            continue
        looked += 1
        if r.state in UNPAID:
            open_.append(r)
    # a group: unpaid orders with the same item, up to 7 days after the first and 10 orders; it is told when one of its
    # orders is listed
    told, start, listed = set(), {}, {o.n for o in open_}
    tries = [o for o in seen if o.state in UNPAID and not (o.test or o.cancelled or o.copy == "undated_refunded")]
    for o in sorted(tries, key=lambda o: (-o.age, o.n)):
        name, first, size = start.get(o.item, (None, 0, 0)) if o.item else (None, 0, 0)
        if name is None or round(first - o.age, 6) > 7 or size == 10:
            name, first, size = o.n, o.age, 0
        start[o.item] = (name, first, size + 1)
        if o.n in listed:
            told.add(name)
    return Want(len(seen), looked, len(open_), left, cut=len(seen) < len(w.orders), groups=len(told),
                named=frozenset(settled))


def elsewhere(w: World) -> int:
    return sum(k.kind in ELSEWHERE for k in w.links)


def expected_dead(w: World) -> Want:
    kinds = Counter(k.kind for k in w.links)
    n, typed = len(w.links) - elsewhere(w), kinds["typed"]
    return Want(n, n - typed, kinds["gone"] + kinds["draft"], +Counter({"typed": typed}))


def expected_empty(w: World) -> Want:
    """A typed address may lead to an empty collection; a link to a product surely does not."""
    return replace(expected_dead(w), found=sum(k.kind == "empty" for k in w.links))


def expected_products(w: World) -> tuple[Want, Want]:
    n = 1 + w.sold_out + w.free + sum(k.kind == "draft" for k in w.links)
    return Want(n, n, w.sold_out, Counter()), Want(n, n, w.free, Counter())


def random_world(seed: int) -> World:
    r = random.Random(seed)
    orders = []
    for n in range(1, r.randint(2, 60)):
        state = r.choices(("PAID", *UNPAID, "REFUNDED"), (60, 6, 6, 6, 4, 4, 5))[0]
        orders.append(Made(n, round(r.uniform(0.1, 55), 2), state, codes=r.choice((0, 0, 1, 2)),
                           other=r.choices(("", "automatic", "shipping"), (8, 1, 1))[0],
                           item=r.choice(("", "", "", "mug", "tee")), test=r.random() < .04,
                           cancelled=r.random() < .04, gift=r.random() < .1, no_id=r.random() < .15))
    for i in range(r.randint(0, 3)):
        orders.append(Made(900 + i, round(r.uniform(8, 50), 2), codes=2,
                           copy=r.choice(("same", "later_refunded", "undated_refunded"))))
    links = tuple(Link(n, r.choice(("good", "gone", "draft", "empty", "full", "typed", *ELSEWHERE)))
                  for n in range(1, r.randint(1, 20)))
    return World(tuple(orders), links, sold_out=r.randint(0, 3), free=r.randint(0, 2))


# --- the page, as a person reads it ----------------------------------------------------------------------------------

class Page(HTMLParser):
    """The visible words: ``text`` (all), ``checks`` ({check title: words of its line in "What we could judge"})."""

    SKIP = frozenset({"style", "script", "title", "head"})
    BLOCK = frozenset({"li", "p", "h1", "h2", "h3", "div", "ul", "section", "span", "strong", "header"})

    def __init__(self, html: bytes) -> None:
        super().__init__(convert_charrefs=True)
        self._out, self._skip, self._line = [], 0, None
        self.checks: dict[str, str] = {}
        self.feed(html.decode("utf-8"))
        self.text = re.sub(r"\s+", " ", "".join(self._out))

    def handle_starttag(self, tag, attrs):
        self._skip += tag in self.SKIP
        if tag in self.BLOCK:
            self._out.append(" ")
        if tag == "li" and dict(attrs).get("class") == "check":
            self._line = [len(self._out), 0]
        elif tag == "li" and self._line:
            self._line[1] += 1

    def handle_endtag(self, tag):
        self._skip -= tag in self.SKIP
        if tag == "li" and self._line:
            if self._line[1]:
                self._line[1] -= 1
            else:
                words = re.sub(r"\s+", " ", "".join(self._out[self._line[0]:])).strip()
                title, _, rest = words.partition(". ")
                self.checks[title.strip()] = rest
                self._line = None
        if tag in self.BLOCK:
            self._out.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self._out.append(data)
