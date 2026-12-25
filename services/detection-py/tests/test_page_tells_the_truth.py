"""The client's page against a second count of the same store (PLAN-2 step 6; red team round 2, L1 to L10).

The store keeps its own list (_audit_world.py). The page is made by the real program: connector, routes, report. Every
number in "What we could judge", every reason and every "nothing found" must equal what the list says."""

from __future__ import annotations

import json
import random
import re

import pytest

import rr_report_html
from _audit_world import (DEAD, EMPTY, FREE, MIN_AGE, STACKED, UNBUYABLE, UNPAID, UNPAID_T, Link, Made, Page, World,
                          _seen, catalog, elsewhere, expected_dead, expected_empty, expected_products, expected_stacked,
                          expected_unpaid, nodes, random_world)
from _report_html_fx import AT, make_scan
from _store_fakes import FakeShopify, cost

# our words for a reason (test) -> what must stand in the page's sentence for it
REASON = {
    "came back twice": "two different versions", "test order": "test order", "cancelled": "cancelled",
    "refund": "refund", "not paid": "has not come in", "automatic": "automatic", "shipping": "shipping",
    "gift card": "gift card in the basket",
    "later paid order": "a later paid order has the same items", "too new": "too new to judge",
    "typed": "typed in as an address"}
LINK = ("menu link to a product or collection", "menu links to products and collections")


def page_of(w: World, tmp_path, monkeypatch, **kw) -> Page:
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=catalog(w), max_orders=w.cut_at, **kw)
    return Page(rr_report_html.render_html(scan))


def check(page: Page, title: str, want, unit: str, many: str = "", beyond: int = 0) -> None:
    line = page.checks.get(title)
    assert line is not None, f"{title}: no line on the page"
    units = unit if want.read == 1 else many or unit + "s"
    if not want.read and beyond:
        assert line.startswith("Nothing to check. Your menus have no link to a product or collection."), line
    elif not want.looked:
        assert line.startswith("Could not check."), line
        assert "othing found" not in line, line
    elif want.found:
        assert f"We could judge {want.looked:,} of {want.read:,} {units}." in line, line
        assert f"Found {want.found:,}" in line and "othing found" not in line, line
    elif want.cut or want.looked < 0.9 * want.read:
        assert f"Nothing found in the {want.looked:,} of {want.read:,} {units} we could judge." in line, line
        assert "This is not an all-clear." in line, line
    else:
        assert f"Nothing found in {want.looked:,} of {want.read:,} {units}." in line, line
        assert "all-clear" not in line, line
    said: dict = {}
    for sentence, n in re.findall(r"([^:.]+): ([0-9,]+)\.", line):
        key = next((k for k, words in REASON.items() if words in sentence.lower()), sentence)
        said[key] = said.get(key, 0) + int(n.replace(",", ""))
    assert said == dict(want.left), line
    assert ("did not read all of them" in line) == want.cut, line


def check_all(w: World, tmp_path, monkeypatch) -> Page:
    page = page_of(w, tmp_path, monkeypatch)
    check(page, STACKED, expected_stacked(w), "order")
    check(page, UNPAID_T, expected_unpaid(w), "order")
    check(page, DEAD, expected_dead(w), *LINK, beyond=elsewhere(w))
    check(page, EMPTY, expected_empty(w), *LINK, beyond=elsewhere(w))
    told = re.findall(r"Your menus also have ([0-9,]+) links? to (?:another page|other pages), such as", page.text)
    assert [int(n) for n in told] == [elsewhere(w)] * bool(elsewhere(w))        # once, with the number
    for title, want in zip((UNBUYABLE, FREE), expected_products(w)):
        check(page, title, want, "product")
    want, line = expected_unpaid(w), page.checks[UNPAID_T]
    assert ("shown as" in line) == (want.groups < want.found)
    if want.groups < want.found:
        assert f"Found {want.found}, shown as {want.groups} group{'' if want.groups == 1 else 's'}." in line
    full = page.text.rpartition("Full list")[2]
    for o in _seen(w):                               # H1: no unpaid order vanishes, each one is there by its number
        if o.state in UNPAID and not (o.test or o.cancelled or o.copy) and o.age >= MIN_AGE[o.state]:
            assert re.search(rf"\b{5000 + o.n}\b", full), o
    findings = full.partition("Payments that never completed (")[2].partition("Unpaid orders with a later paid")[0]
    findings = findings.partition("Discount codes used together (")[0]
    assert not {str(5000 + n) for n in want.named} & set(re.findall(r"\b5[0-9]{3}\b", findings))
    later = full.partition("Unpaid orders with a later paid order")[2]
    assert {int(n) - 5000 for n in re.findall(r"\b5[0-9]{3}\b", later)} == set(want.named)
    return page


CASES = {
    "L1 every order has an automatic discount": World(tuple(Made(i, i, other="automatic") for i in range(1, 41))),
    "L1 one of a hundred could be looked at": World(
        (Made(1, 1), *(Made(i, i / 2, other="shipping") for i in range(2, 101)))),
    "L3 the read was cut": World(tuple(Made(i, i, codes=2 * (i > 20)) for i in range(1, 31)), cut_at=20),
    "L4 links typed as addresses and to pages": World(
        (Made(1, 1),), (*(Link(i, "typed") for i in range(1, 9)), Link(9, "page"), Link(10, "good"))),
    "L5 unpaid orders that are too new": World(
        (*(Made(i, 1, "AUTHORIZED") for i in range(1, 4)), *(Made(i, 5, "PENDING") for i in range(4, 9)))),
    "L5 no orders at all": World(),
    "L6 twenty unpaid orders of one product": World(tuple(Made(i, 8 + i, "PENDING", item="mug") for i in range(20))),
    "L6 more than ten in one week are more than one group": World(
        tuple(Made(i, 9 + i / 4, "PENDING", item="mug") for i in range(1, 24))),
    "H1 only an unpaid order with a later paid one": World(
        (Made(1, 12, "PENDING", item="box"), Made(2, 9, item="box"), Made(3, 2))),
    "H1 one of a group was paid later": World(
        (*(Made(i, 13 - i / 2, "PENDING", item="box") for i in range(1, 5)), Made(9, 9, item="box"))),
    "L7 a weekly renewal is not hidden without a word": World(
        tuple(Made(i, 7 * i + 1, "PENDING" if i % 2 else "PAID", item="box") for i in range(1, 7))),
    "L7 no line has an id: the SKU says nothing": World(
        (*(Made(i, 20 - i, "PENDING", item="mug", no_id=True) for i in range(1, 7)),
         *(Made(i, 12 - i / 10, item="mug", no_id=True) for i in range(7, 11)))),
    "L14 a gift card beside two codes": World((Made(1, 3, codes=2, gift=True), Made(2, 4, codes=2), Made(3, 5))),
    "L8 a later copy says refunded": World((Made(1, 10, codes=2, copy="later_refunded"), Made(2, 3))),
    "L8 copies differ and nothing says which is later": World(
        (Made(1, 10, codes=2, copy="undated_refunded"), Made(2, 3))),
    "L8 the same order twice": World((Made(1, 10, codes=2, copy="same"), Made(2, 3))),
}


@pytest.mark.parametrize("name", CASES)
def test_the_page_says_what_the_store_holds(name, tmp_path, monkeypatch):
    check_all(CASES[name], tmp_path, monkeypatch)


@pytest.mark.parametrize("seed", range(40))
def test_any_made_up_store(seed, tmp_path, monkeypatch):
    check_all(random_world(seed), tmp_path, monkeypatch)


@pytest.mark.parametrize("off, title", [("payments", UNPAID_T), ("catalog_reads", "Dead ends in your store")])
def test_l2_a_promised_check_that_was_switched_off_is_named(off, title, tmp_path, monkeypatch):
    page = page_of(World((Made(1, 1),)), tmp_path, monkeypatch, **{off: False})
    assert page.checks[title].startswith("Not checked."), page.checks
    assert "real result" not in page.text and ("products and menus" in page.text) == (off == "payments")


def test_l2_with_both_switched_off_there_is_no_page(tmp_path, monkeypatch):
    with pytest.raises(rr_report_html.R.ReportInputError):
        page_of(World((Made(1, 1),)), tmp_path, monkeypatch, payments=False, catalog_reads=False)


def test_l6_the_page_names_every_unpaid_order(tmp_path, monkeypatch):
    w = CASES["L6 twenty unpaid orders of one product"]
    page = page_of(w, tmp_path, monkeypatch)
    want = expected_unpaid(w)
    groups = "1 group" if want.groups == 1 else f"{want.groups} groups"
    assert f"20 unpaid orders, shown as {groups}" in page.text
    for o in w.orders:
        assert re.search(rf"\b{5000 + o.n}\b", page.text), o.n


def test_l10_the_amount_names_the_orders_that_have_one(tmp_path, monkeypatch):
    w = World((Made(1, 2, codes=2), *(Made(i, i, "PARTIALLY_PAID", codes=2) for i in range(2, 11))))
    page = page_of(w, tmp_path, monkeypatch)
    assert page.text.count("on 1 of 10 orders; 9 have no amount") == 2        # the first screen and the section


ORDINARY = (Link(1, "home"), Link(2, "all products"), Link(3, "page"), Link(4, "blog"), Link(5, "policy"),
            Link(6, "search"), Link(7, "article"), Link(8, "all collections"))


@pytest.mark.parametrize("links", [ORDINARY, (*ORDINARY, Link(9, "good"), Link(10, "full")), (Link(1, "page"),)])
def test_links_to_other_pages_do_not_spoil_the_all_clear(links, tmp_path, monkeypatch):
    """The menu Shopify makes for a new store is home, all products and a contact page."""
    page = check_all(World(tuple(Made(i, i) for i in range(1, 31)), links), tmp_path, monkeypatch)
    assert "real result" in page.text and "all-clear" not in page.text and "Not judged" not in page.checks[DEAD]
    assert "This check does not cover" in page.checks[DEAD] and "does not cover" not in page.checks[EMPTY]


def test_links_to_other_pages_do_not_make_up_for_a_typed_address(tmp_path, monkeypatch):
    """L4: one typed address among nine product links is ten percent; twenty links elsewhere change nothing."""
    many = tuple(Link(100 + i, "page") for i in range(20))
    w = World((Made(1, 1),), (*(Link(i, "good") for i in range(1, 9)), Link(9, "typed"), *many))
    page = check_all(w, tmp_path, monkeypatch)
    assert "Nothing found in the 8 of 9 menu links to products and collections we could judge." in page.checks[DEAD]
    assert "real result" not in page.text


def test_only_a_page_with_every_question_answered_says_it_is_a_real_result(tmp_path, monkeypatch):
    clean = World(tuple(Made(i, i) for i in range(1, 31)), (Link(1, "good"), Link(2, "full")))
    assert "real result" in check_all(clean, tmp_path, monkeypatch).text
    for i, w in enumerate((CASES["L5 no orders at all"], CASES["L4 links typed as addresses and to pages"])):
        (tmp_path / str(i)).mkdir()
        assert "real result" not in page_of(w, tmp_path / str(i), monkeypatch).text


# --- L11, L12, L13, L19: what the page may not claim ------------------------------------------------------------------

EVENING = 20 + 11 / 24          # days before AT (12:00 UTC): 01:00 UTC on November 11, still November 10 in Los Angeles


@pytest.mark.parametrize("zone, day, says", [
    ("America/Los_Angeles", "November 10, 2026", "All dates are in your store's time zone (America/Los_Angeles)."),
    (None, "November 11, 2026 (UTC)", "All dates are in UTC, because we did not read your store's time zone."),
    ("Mars/Base", "November 11, 2026 (UTC)", "All dates are in UTC, because we did not read your store's time zone.")])
def test_l11_a_date_is_the_stores_day_or_the_page_says_it_is_not(zone, day, says, tmp_path, monkeypatch):
    w = World((Made(1, EVENING, "PENDING", item="mug"), Made(2, EVENING - 8, item="mug"), Made(3, 1)))
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=catalog(w))
    if zone:
        scan["store_coverage"]["store_timezone"] = zone
    text = Page(rr_report_html.render_html(scan)).text
    assert f"Ordered {day}." in text and says in text.split("The short answer")[0]
    assert "(placed 2026-11-11 01:00 UTC, 20 days before the store read)" in text              # the full list
    assert f"in an order of November {int(day[9:11]) + 8}, 2026" in text                      # the other date too


def test_l12_an_order_that_may_not_be_due_is_not_called_lost(tmp_path, monkeypatch):
    text = page_of(World((Made(1, 9, "PENDING"),)), tmp_path, monkeypatch).text
    assert "it may not be due yet: we do not read payment terms" in text and "cancel the order" not in text


def test_l13_a_dead_link_names_its_menu_and_does_not_claim_that_shoppers_meet_it(tmp_path, monkeypatch):
    page = page_of(World((Made(1, 1),), (Link(1, "gone"), Link(2, "empty"))), tmp_path, monkeypatch)
    assert page.text.count('This link in the menu "main-menu" points to a') == 2
    assert "Shoppers cannot buy here" not in page.text and "also one your theme no longer shows" in page.text


@pytest.mark.parametrize("name", ["gift_card", "shopify_store_credit", "Store-Credit"])
def test_l19_an_order_paid_with_stored_value_is_counted_told_and_in_no_total(name, tmp_path, monkeypatch):
    w = World((Made(1, 2, codes=2), Made(2, 3, codes=2, stored=name), Made(3, 4, codes=2, stored=name), Made(4, 5)))
    page = page_of(w, tmp_path, monkeypatch)
    check(page, STACKED, expected_stacked(w), "order")                          # all three stacks are found
    alone = page_of(World((Made(1, 2, codes=2), Made(4, 5))), tmp_path, monkeypatch)
    total = [re.findall(r"est\. (\$[0-9.,]+)", p.text.partition("What we found")[0]) for p in (page, alone)]
    assert total[0] == total[1] == ["$10.00"]                                   # the total is the first order's
    assert "on 1 of 3 orders; 2 have no amount" in page.text
    assert ("2 orders were paid with a gift card or store credit, in full or in part. We counted and checked them like "
            "the others, but give no dollar figure for them, because we cannot tell how much of the price was money."
            ) in page.text
    assert "stored value" not in page.text and "stored_value" not in page.text and "gift card" not in alone.text


def _refuse(monkeypatch, field):
    real = FakeShopify.handle

    def refusing(self, request):
        body = json.loads(request.content)
        if field in body.get("query", ""):
            self.graphql_bodies.append(body)
            return self.json({"errors": [{"message": "no", "extensions": {"code": "ACCESS_DENIED"}}],
                              "extensions": cost()})
        return real(self, request)
    monkeypatch.setattr(FakeShopify, "handle", refusing)


def test_when_shopify_does_not_say_how_orders_were_paid_no_order_has_a_figure(tmp_path, monkeypatch):
    """Measured before the invoice (test_store_measure.py); this is a shop that takes the right away after it."""
    w = World((Made(1, 5, codes=2), Made(2, 6, codes=2), Made(3, 7), Made(4, 9, "PENDING")))
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=catalog(w))
    assert "est. $20.00" in Page(rr_report_html.render_html(scan)).text
    _refuse(monkeypatch, "paymentGatewayNames")
    (tmp_path / "2").mkdir()
    scan = make_scan(tmp_path / "2", monkeypatch.setattr, orders=nodes(w, AT), catalog=catalog(w))
    assert not any(f["recoverable_value"] for f in scan["findings"])
    assert scan["store_coverage"]["order_fields_refused"] == ["order_gateways"]
    assert scan["store_coverage"]["orders_without_figure"] == {"payment_method_not_read": 3, "pending": 1}
    page = Page(rr_report_html.render_html(scan))
    assert "est. $" not in page.text and "Found 2." in page.checks[STACKED]
    assert "Shopify did not tell us how each order was paid." in page.text
    assert "we give no dollar figure for any order" in page.text and "4 orders get no dollar figure" in page.text


def test_an_order_paid_with_a_gift_card_is_counted_among_those_without_a_figure(tmp_path, monkeypatch):
    raw = nodes(World((Made(1, 5, codes=2), Made(2, 6, codes=2))), AT)
    raw[0]["paymentGatewayNames"] = ["gift_card"]
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=raw, catalog=catalog(World()))
    assert scan["store_coverage"]["orders_without_figure"] == {"paid_with_stored_value": 1}
    text = Page(rr_report_html.render_html(scan)).text
    assert "est. $10.00" in text and "1 order was paid with a gift card or store credit, in full or in part." in text


@pytest.mark.parametrize("field, says", [
    ("variant {", "Shopify did not tell us which product each order line is."),
    ("isGiftCard", "Shopify did not tell us which order lines are gift cards."),
    ("updatedAt", "Shopify did not tell us when each order last changed.")])
def test_a_fact_shopify_refuses_is_named_and_nothing_is_claimed_on_it(field, says, tmp_path, monkeypatch):
    """L7, L8, L14 with the field refused for the whole read: through the real connector, not a hand-made note."""
    _refuse(monkeypatch, field)
    w = World((Made(1, 10, "PENDING", item="box"), Made(2, 9, item="box"), Made(3, 5, codes=2, copy="later_refunded"),
               Made(4, 6, codes=2)))
    page = page_of(w, tmp_path, monkeypatch)
    assert says in page.text and page.text.count("Shopify did not tell us") == 1
    stacked, unpaid = page.checks[STACKED], page.checks[UNPAID_T]
    assert ("Found 1." in unpaid) == (field == "variant {")                     # no id: nothing settles the unpaid one
    assert ("two different versions" in stacked) == (field == "updatedAt")
    assert ("Found 1." in stacked) == (field != "isGiftCard")


@pytest.mark.parametrize("seed", range(6))
def test_the_same_store_gives_the_same_page_in_whatever_order_it_is_read(seed, tmp_path, monkeypatch):
    """Orders placed at one time, or a page of the read that comes in another order (found by wave 1's held.py)."""
    w = random_world(100 + seed)
    pages = []
    for k in range(3):
        given = nodes(w, AT)
        if k:
            random.Random(seed * 10 + k).shuffle(given)
        (tmp_path / str(k)).mkdir()
        scan = make_scan(tmp_path / str(k), monkeypatch.setattr, orders=given, catalog=catalog(w))
        pages.append(re.sub(r"snap-[0-9a-f]+", "", Page(rr_report_html.render_html(scan)).text))
    assert pages[1] == pages[0] and pages[2] == pages[0]
