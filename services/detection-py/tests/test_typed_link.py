"""Where a typed menu link leads, in one word, and that the address is nowhere afterwards (typed_link.py)."""

from __future__ import annotations

import json
import random
import string

import pytest

from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost,
                          order, write_connections, write_secret)
from store_connector.service import StoreService
from store_connector.shopify_models import MENUS_QUERY, MENUS_QUERY_NO_ADDRESS
from store_connector.typed_link import drop_addresses, leads_to, own_hosts
from zbm_schema.catalog import CatalogMenuItem

HOST = "acme-store.myshopify.com"
OWN = own_hosts(HOST, ["https://www.acme.com/products/mug", None, "https://www.acme.com/products/tee"])


@pytest.mark.parametrize(("url", "word"), [
    ("https://www.acme.com/products/mug", "own_product mug"), ("/products/mug", "own_product mug"),
    ("https://acme-store.myshopify.com/products/mug?variant=12#a", "own_product mug"),
    ("HTTP://WWW.Acme.com/products/mug/", "own_product mug"), ("/collections/hats/products/mug", "own_product mug"),
    ("/collections/hats", "own_collection hats"), ("/collections/hats?sort_by=price", "own_collection hats"),
    ("/", "own_other"), ("#", "own_other"), ("#main", "own_other"), ("?q=1", "own_other"), ("/cart", "own_other"),
    ("https://www.acme.com", "own_other"), ("/pages/about-us", "own_other"), ("/products", "own_other"),
    ("/collections/all", "own_other"), ("/collections/vendors?q=Acme", "own_other"),
    ("https://instagram.com/acme", "outside"), ("https://l.example.org/?u=https%3A%2F%2Fx.org", "outside")])
def test_a_plain_address_has_its_word(url, word):
    said, handle = leads_to(url, OWN)
    assert " ".join(filter(None, (said, handle))) == word


@pytest.mark.parametrize("url", [
    None, "", " ", 7, ["https://instagram.com"], "mailto:a@example.org", "tel:+1555", "javascript:alert(1)", "data:,x",
    "ftp://www.acme.com/products/mug", "products/mug", "//www.acme.com/products/mug", "\\\\www.acme.com/products/mug",
    "https:/www.acme.com/products/mug", "https:\\\\www.acme.com/products/mug", "https:///products/mug",
    "https://user:pw@www.acme.com/products/mug", "https://www.acme.com@evil.example/products/mug",
    "https://www.acme.com:443/products/mug", "https://www.acme.com%2eevil.example/", "https://www.acme.com./products/mug",
    "https://10.0.0.1/products/mug", "https://[::1]/", "https://localhost/",
    # looks like the shop's own, or belongs to it for all we can tell
    "https://acme.com/products/mug", "https://shop.acme.com/products/mug", "https://www.acme.com.evil.example/",
    "https://acme-store.myshopify.com.evil.example/", "https://other.myshopify.com/products/mug",
    "https://xn--cme-5cd.com/", "https://\u0430cme.com/products/mug", "https://www.acme\u3002com/products/mug",
    # not a plain page
    "/products/%6dug", "/products/mug%00", "/products/..", "/products/../admin", "/./products/mug", "/products//mug",
    "/products/Mug", "/products/mug.json", "/products/m_ug", "/products/-mug", "/products/" + "a" * 129,
    "/products/mug/reviews", "/Products/mug", "/en-us/products/mug", "/collections/hats/blue", "/products/mug\n",
    "/products/m\u200bug", " /products/mug", "/" + "a" * 3000,
    "/products/mug?a=\u00e9", "/products/mug?a=\\b", "/products/mug#\x00", "/products/mug?a b"])
def test_everything_odd_is_unknown(url):
    assert leads_to(url, OWN) == ("unknown", None)


def test_nothing_is_called_outside_before_the_shops_own_host_is_known():
    for urls in ([], [None, ""], ["https://a.example/p", "https://b.example/p"], ["https://a.example:8/p"]):
        own = own_hosts(HOST, urls)
        assert own == {HOST}
        assert leads_to("https://instagram.com/acme", own)[0] == "unknown"
        assert leads_to(f"https://{HOST}/products/mug", own) == ("own_product", "mug")


def test_no_string_raises_or_comes_back_other_than_as_a_plain_handle():
    r = random.Random(1)
    bits = ["https://", "http:", "//", "/", "products", "collections", "www.acme.com", HOST, "@", ":", "%", "\\", "?",
            "#", ".", "..", "mug", "all", "\n", "\x00", "\u202e", "xn--a", *string.punctuation]
    for _ in range(20_000):
        word, handle = leads_to("".join(r.choices(bits, k=r.randint(0, 9))), OWN)
        assert word in {"outside", "own_product", "own_collection", "own_other", "unknown"}
        assert (handle is not None) == (word in ("own_product", "own_collection"))
        CatalogMenuItem(menu_item_id="shopify-menu-item-1", title="", type="HTTP", depth=1, leads_to=word,
                        leads_to_handle=handle)


def test_the_address_is_taken_out_at_every_depth_and_shopify_cannot_put_a_word_in():
    raw = [{"handle": "m", "url": "SECRET", "items": [
        {"type": "HTTP", "url": "/products/mug", "items": [{
            "type": "PAGE", "url": "SECRET", "leads_to": "outside", "items": [
            {"type": "HTTP", "url": {"a": "SECRET"}, "leads_to": "outside"}]}]}, "odd", 5]}]
    got = drop_addresses(raw, OWN)
    assert "SECRET" not in json.dumps(got) and "url" not in json.dumps(got)
    (first, *odd), third = got[0]["items"], got[0]["items"][0]["items"][0]["items"][0]
    assert (first["leads_to"], first["leads_to_handle"], odd) == ("own_product", "mug", ["odd", 5])
    assert third["leads_to"] == "unknown" and "leads_to" not in first["items"][0]


# ---- through the real reader ----------------------------------------------------------------------------------------

def item(n, type_, url, resource=None, items=()):
    return {"id": f"gid://shopify/MenuItem/{n}", "title": f"Link {n}", "type": type_, "resourceId": resource,
            "url": url, "items": list(items)}


SECRET = "https://instagram.com/acme?customer=jane-doe-token-123"
MENUS = [{"handle": "main", "items": [
    item(1, "HTTP", SECRET), item(2, "HTTP", "https://www.acme.com/collections/hats"),
    item(3, "PRODUCT", "https://www.acme.com/products/mug?jane-doe=1", "gid://shopify/Product/1", [
        {k: v for k, v in item(4, "HTTP", "https://jane-doe:pw@www.acme.com/").items()}])]}]
PRODUCTS = [{"legacyResourceId": "1", "handle": "mug", "status": "ACTIVE", "variants": {
    "pageInfo": {"hasNextPage": False}, "nodes": []}, "onlineStoreUrl": "https://www.acme.com/products/mug"}]


class Shop(FakeShopify):
    """Gives ``url`` only when it is asked for, and refuses that when ``refuse`` is set."""
    refuse: str | None = None
    calls = 0

    def handle(self, request):
        query = json.loads(request.content).get("query", "")
        if query == MENUS_QUERY:
            self.calls += 1
            if self.refuse is not None:
                return self.json({"errors": [{"message": SECRET, "extensions": {"code": self.refuse}}],
                                  "extensions": cost()})
        answer = super().handle(request)
        return self.json(json.loads(answer.content, object_hook=lambda o: {k: v for k, v in o.items() if k != "url"})) \
            if query == MENUS_QUERY_NO_ADDRESS else answer


def store(tmp_path, menus=MENUS):
    fake = Shop(orders=[order(1)], scopes=CATALOG_SCOPES, catalogs={"acme-store": {
        "products": PRODUCTS, "collections": [], "menus": menus}})
    ledger = MemoryLedger()
    entry = {**conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN)), "catalog_reads": True}
    service = StoreService(connections_file=write_connections(tmp_path, [entry]), ledger=ledger,
                           transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                           compliance=AllowCompliance(), catalog_reads_enabled=True)
    return fake, ledger, service


def words(service):
    snap = json.loads(service.snapshot("acme"))
    return snap, [(i.get("leads_to"), i.get("leads_to_handle")) for i in snap["catalog"]["menu_items"]]


def test_the_snapshot_holds_the_words_and_nothing_holds_the_address(tmp_path, monkeypatch):
    kept = []
    fake, ledger, service = store(tmp_path)
    drop = service._shelf.drop
    monkeypatch.setattr(service._shelf, "drop", lambda c: kept.append(
        repr([read.pages(p) for p in read.parts]) if (read := service._shelf.get(c)) else "") or drop(c))
    service.sync("acme")
    snap, said = words(service)
    assert said == [("outside", None), ("own_collection", "hats"), (None, None), ("unknown", None)]
    assert "catalog_fields_refused" not in snap["coverage"]
    assert any("own_collection" in k for k in kept)                         # the pages of the read, just before they go
    for place in (json.dumps(snap), json.dumps(ledger.events), *kept):
        assert "jane-doe" not in place and "instagram" not in place


@pytest.mark.parametrize("code", ["ACCESS_DENIED", None])
def test_an_address_shopify_refuses_costs_only_the_words(tmp_path, code):
    fake, _, service = store(tmp_path)
    fake.refuse = code or "undefinedField"
    service.sync("acme")
    snap, said = words(service)
    assert said == [("unknown", None), ("unknown", None), (None, None), ("unknown", None)] and fake.calls == 1
    assert snap["coverage"]["catalog_fields_refused"] == ["menu_item_url"]
    assert snap["catalog"]["menus_complete"] is True


def test_a_refusal_in_the_middle_makes_all_of_them_unknown(tmp_path):
    fake, _, service = store(tmp_path, menus=[{**MENUS[0], "handle": f"m{k}", "items": [
        item(100 + k, "HTTP", "/products/mug")]} for k in range(25)])
    page = fake._page

    def second_page_refused(field, nodes, v):
        if field == "menus" and v["after"]:
            fake.refuse = "ACCESS_DENIED"
        return page(field, nodes, v)
    fake._page = second_page_refused
    fake.script = []
    service.sync("acme")
    _, said = words(service)
    assert said == [("unknown", None)] * 25


def test_an_answer_that_does_not_parse_names_no_address(tmp_path):
    fake, ledger, service = store(tmp_path, menus=[{"handle": "main", "items": [
        {**item(1, "HTTP", SECRET), "extra": SECRET}]}])
    service.sync("acme")
    snap, said = words(service)
    assert said == [] and snap["catalog"]["menus_complete"] is False
    assert "jane-doe" not in json.dumps([snap, ledger.events])


@pytest.mark.parametrize("bad", [
    {"type": "PAGE", "leads_to": "outside"}, {"type": "HTTP", "leads_to": "own_product"},
    {"type": "HTTP", "leads_to": "outside", "leads_to_handle": "mug"}, {"type": "HTTP", "leads_to": "https://x.org"},
    {"type": "HTTP", "leads_to": "own_product", "leads_to_handle": "Mug"}, {"type": "HTTP", "leads_to_handle": "mug"}])
def test_the_checks_refuse_a_word_that_does_not_fit(bad):
    good = {"menu_item_id": "shopify-menu-item-1", "title": "", "depth": 1, "type": "HTTP"}
    assert "leads_to" not in CatalogMenuItem(**good).model_dump()
    with pytest.raises(ValueError):
        CatalogMenuItem(**{**good, **bad})
