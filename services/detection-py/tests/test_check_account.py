"""zbm_schema/account.py, the routes that close an account, and the store reader that opens it
(docs/rr/contracts/check-account.md). Fake data only."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
import rr_report_html as H
from _audit_world import Link, Made, World, catalog, nodes
from _report_html_fx import AT, AUTH, make_scan
from agents import broken_store_flows as bsf
from store_connector import accounts as open_accounts
from store_connector import translate as translate_mod
from zbm_schema import account as A
from zbm_schema.catalog import StoreCatalog

SRC = Path(__file__).resolve().parents[1] / "src"
CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rr" / "contracts" / "check-account.md"


OPEN = {"question": "stacked_codes", "read": 5, "looked_at": 5}
CLOSED = {**OPEN, "paid_later": [], "found": 1, "listed": 1}


@pytest.mark.parametrize("bad", [
    dict(looked_at=4), dict(looked_at=6), dict(looked_at=-1), dict(read=True), dict(read=5.0), dict(question="other"),
    dict(left_out=[{"word": "nobody_knows", "n": 1}], looked_at=4), dict(left_out=[{"word": "cancelled", "n": 0}]),
    dict(left_out=[{"word": "cancelled", "n": 1}] * 2, looked_at=3),
    dict(left_out=[{"word": "test_order", "n": 1}, {"word": "cancelled", "n": 1}], looked_at=3),
    dict(left_out=[{"word": "too_new_approved", "n": 1}], looked_at=4), dict(cut_by="tired"), dict(extra=1)])
def test_an_account_that_does_not_add_up_cannot_be_built(bad):
    for model, good in ((A.OpenAccount, OPEN), (A.Account, CLOSED)):
        model.model_validate(good)
        with pytest.raises(ValidationError):
            model.model_validate({**good, **bad})


@pytest.mark.parametrize("bad", [
    dict(found=None), dict(listed=None), dict(listed=2), dict(read=0, looked_at=0), dict(paid_later=["o1"]),
    dict(left_out=[{"word": "paid_later", "n": 1}], looked_at=4),
    dict(left_out=[{"word": "paid_later", "n": 2}], looked_at=3, paid_later=["o1", "o1"]),
    dict(left_out=[{"word": "paid_later", "n": 1}], looked_at=4, paid_later=["o1", "o1"])])
def test_a_closed_account_that_does_not_fit_cannot_be_built(bad):
    with pytest.raises(ValidationError):
        A.Account.model_validate({**CLOSED, **bad})


BACK = [{"word": "under_two_codes", "n": 3}]


@pytest.mark.parametrize("bad", [
    dict(kept_back=BACK * 2), dict(kept_back=[{"word": "under_two_codes", "n": 6}]), dict(question="unpaid_orders"),
    dict(kept_back=[{"word": "under_two_codes", "n": 0}]), dict(kept_back=[{"word": "cancelled", "n": 1}])])
def test_what_the_reader_kept_back_has_a_reason_and_fits(bad):
    assert A.OpenAccount.model_validate({**OPEN, "kept_back": BACK}).handed_over == 2
    with pytest.raises(ValidationError):
        A.OpenAccount.model_validate({**OPEN, "kept_back": BACK, **bad})


def test_the_stacked_check_takes_exactly_what_was_handed_over_and_all_orders_count_as_looked_at(tmp_path, monkeypatch):
    s = _snap(World(tuple(Made(i, i, codes=2 * (i < 3)) for i in range(1, 6))), tmp_path, monkeypatch)
    (own,) = s["accounts"]["discount-misuse-v1"]
    two = [o for o in s["orders"] if len(o["discounts"]) >= 2]
    given = {**own, "kept_back": BACK}
    r = _ask("discount-misuse", s, orders=two, accounts=[given])
    (a,) = r.json()["accounts"]
    assert (a["read"], a["looked_at"], a["found"], a["kept_back"]) == (5, 5, 2, BACK)
    assert "We could judge 5 of 5 orders. Found 2." in H._judged(A.Account.model_validate(a))
    for orders, account in ((two, own), (two[:1], given), (s["orders"], given),
                            (two, {**own, "kept_back": [{"word": "under_two_codes", "n": 2}]})):
        assert _ask("discount-misuse", s, orders=orders, accounts=[account]).status_code == 422


def test_a_finished_account_is_no_open_one():
    for more in ({"found": 0}, {"listed": 0}, {"paid_later": []}):
        with pytest.raises(ValidationError):
            A.OpenAccount.model_validate({**OPEN, **more})


def test_closing_takes_out_what_the_check_left_out():
    a = A.opened("unpaid_orders", read=10, left_out={"cancelled": 2, "test_order": 0})
    assert (a.looked_at, [x.word for x in a.left_out]) == (8, ["cancelled"])
    b = a.close({"too_new_approved": 3, "cancelled": 1}, rules={"approved_min_days": 3}, found=2, listed=1)
    assert (b.looked_at, b.found, b.listed) == (4, 2, 1)
    assert b.reasons() == [("Cancelled orders", 3),
                           ("Too new to judge, because the payment was approved less than 3 days before our check", 3)]
    with pytest.raises(ValidationError):
        a.close({"cancelled": 9}, found=0)


@pytest.mark.parametrize("read, looked, cut, enough", [(100, 90, None, True), (100, 89, None, False),
                                                       (100, 100, "max_orders", False), (0, 0, None, False)])
def test_ninety_percent_and_a_whole_read_are_enough(read, looked, cut, enough):
    left = {"cancelled": read - looked}
    assert A.opened("stacked_codes", read=read, left_out=left, cut_by=cut).close(found=0).enough is enough


def test_every_sentence_is_fit_for_the_page():
    for text in [*A.WORDS.values(), *A.CUTS.values()]:
        assert ":" not in text and "." not in text and "_" not in text and text[0].isupper(), text
        assert not re.search(r"\\b(null|gid|API|scan|coverage|snapshot|sku|variant)\\b", text, re.I), text
    assert set(A.RULE_OF) == {w for w, t in A.WORDS.items() if "{n}" in t}


def test_every_reason_of_mains_translate_has_its_word():
    """The reasons are read out of translate.py's own text, so a new one fails here before it fails a sync."""
    text = Path(translate_mod.__file__).read_text(encoding="utf-8")
    words = set(re.findall(r'excluded\["([a-z_]+)"\]', text)) | set(re.findall(r'return None, "([a-z_]+)"', text))
    states = {"AUTHORIZED", "EXPIRED", "PENDING", "REFUNDED", "VOIDED", "UNKNOWN"}
    words = words - {"duplicate_in_read"} | {f"financial_status_{s.lower()}" for s in states}
    assert len(words) > 15 and words <= set(open_accounts.STACKED_WORDS)
    assert set(open_accounts.STACKED_WORDS.values()) <= set(A.WORDS)


def _snap(w: World, tmp_path, monkeypatch) -> dict:
    make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=catalog(w))
    return json.loads(api.STORE.snapshot("example-client"))


@pytest.fixture
def snap(tmp_path, monkeypatch) -> dict:
    return _snap(World((Made(1, 1, codes=2), Made(2, 9, "PENDING"), Made(3, 1, "PENDING"), Made(4, 2, cancelled=True)),
                       (Link(1, "gone"), Link(2, "typed"))), tmp_path, monkeypatch)


BODIES = {
    "discount-misuse": lambda s: {"orders": s["orders"]}, "broken-store-flows": lambda s: {"catalog": s["catalog"]},
    "failed-payments": lambda s: {"payments": s["payments"], "as_of": s["coverage"]["taken_at"]}}


def _ask(agent: str, snap: dict, **change):
    body = {"client_id": "example-client", **BODIES[agent](snap), "accounts": snap["accounts"][f"{agent}-v1"], **change}
    return TestClient(api.app, headers=AUTH).post(f"/agents/{agent}/detect", json=body)


@pytest.mark.parametrize("agent", BODIES)
def test_a_check_closes_the_accounts_it_is_given_and_only_then_answers_with_some(agent, snap):
    closed = _ask(agent, snap).json()
    assert [a["question"] for a in closed["accounts"]] == list(A.questions_of(f"{agent}-v1"))
    assert all(a["found"] is not None for a in closed["accounts"]) and sum(a["found"] for a in closed["accounts"]) == 1
    plain = _ask(agent, snap, accounts=[])
    assert set(plain.json()) == {"findings"} and len(plain.json()["findings"]) == 1


@pytest.mark.parametrize("agent", BODIES)
def test_an_account_that_does_not_belong_is_refused_with_no_finding(agent, snap):
    own = snap["accounts"][f"{agent}-v1"]
    other = snap["accounts"]["failed-payments-v1" if agent != "failed-payments" else "discount-misuse-v1"]
    wrong = [{**own[0], "read": 0, "looked_at": 0, "left_out": [], "rules": []}, *own[1:]]
    for given in (other, wrong):
        r = _ask(agent, snap, accounts=given)
        assert r.status_code == 422 and "findings" not in r.json(), given
    r = _ask(agent, snap, accounts=[{**own[0], "looked_at": own[0]["looked_at"] + 1}, *own[1:]])
    assert r.status_code == 422


def test_the_contract_names_every_question_word_and_cut():
    text = CONTRACT.read_text(encoding="utf-8")
    for name in [*A.QUESTIONS, *A.WORDS, *A.CUTS]:
        assert f"`{name}`" in text, name
    for sentence in A.WORDS.values():
        assert sentence in text, sentence


# --- menu links: what the two questions are about, and the reader's word for a typed address (L4) ---------------------

def _typed_catalog(*links: dict, products_complete=True, collections_complete=True, twin=False):
    made = json.loads(TYPED_STORE)
    made["products_complete"], made["collections_complete"] = products_complete, collections_complete
    if twin:
        made["products"].append({**made["products"][0], "product_id": "shopify-product-7", "variants": []})
    made["menu_items"] = [{"menu_item_id": f"shopify-menu-item-{n}", "menu_handle": "main-menu", "title": f"L{n}",
                           "type": "HTTP", "depth": 1, **link} for n, link in enumerate(links, 1)]
    return StoreCatalog.model_validate_json(json.dumps(made))


def _thing(n: int, handle: str, status="ACTIVE") -> dict:
    return {"product_id": f"shopify-product-{n}", "handle": handle, "status": status,
            "online_store_published": status == "ACTIVE", "variants_complete": True, "variants": [
                {"variant_id": f"shopify-variant-{n}", "available_for_sale": True, "price_usd": "5.00",
                 "inventory_policy": "DENY"}]}


def _group(n: int, handle: str, count: int) -> dict:
    return {"collection_id": f"shopify-collection-{n}", "handle": handle, "products_count": count,
            "products_count_exact": True}


TYPED_STORE = json.dumps({
    "products_complete": True, "collections_complete": True, "menus_complete": True,
    "products": [_thing(1, "mug"), _thing(2, "old-mug", "DRAFT")],
    "collections": [_group(1, "mugs", 3), _group(2, "sale", 0), _group(3, "mug", 1)]})


def _close(catalog):
    n = len(catalog.menu_items)
    found = bsf.detect([catalog], client_id="example-client")
    opened = [A.opened(q, read=n if q in A.SCOPED else len(catalog.products)) for q in bsf.METHOD_OF]
    return {a.question: a for a in bsf.close_accounts(catalog, found, opened)}, found


@pytest.mark.parametrize("link, dead, empty", [
    # each: (looked_at, found, the word it is left out under, not covered)
    ({"leads_to": "outside"}, (0, 0, None, 1), (0, 0, None, 1)),
    ({"leads_to": "own_other"}, (0, 0, None, 1), (0, 0, None, 1)),
    ({"leads_to": "unknown"}, (0, 0, "typed_address", 0), (0, 0, "typed_address", 0)),
    ({}, (0, 0, "typed_address", 0), (0, 0, "typed_address", 0)),
    ({"leads_to": "own_product", "leads_to_handle": "mug"}, (1, 0, None, 0), (1, 0, None, 0)),
    ({"leads_to": "own_product", "leads_to_handle": "old-mug"}, (1, 1, None, 0), (1, 0, None, 0)),
    ({"leads_to": "own_product", "leads_to_handle": "mugs"}, (0, 0, "typed_not_found", 0),
     (0, 0, "typed_not_found", 0)),
    ({"leads_to": "own_collection", "leads_to_handle": "mugs"}, (1, 0, None, 0), (1, 0, None, 0)),
    ({"leads_to": "own_collection", "leads_to_handle": "sale"}, (1, 0, None, 0), (1, 1, None, 0)),
    ({"leads_to": "own_collection", "leads_to_handle": "gone"}, (0, 0, "typed_not_found", 0),
     (0, 0, "typed_not_found", 0))])
def test_l4_a_typed_address_is_judged_exactly_as_far_as_the_reader_can_place_it(link, dead, empty):
    accounts, _ = _close(_typed_catalog(link))
    for question, want in (("dead_links", dead), ("empty_collections", empty)):
        a = accounts[question]
        assert (a.looked_at, a.found, next((x.word for x in a.left_out), None), a.not_covered) == want, question
        assert a.enough is (want[2] is None)


def test_l4_a_handle_we_do_not_have_says_nothing_when_the_lists_were_cut_or_name_two():
    link = {"leads_to": "own_product", "leads_to_handle": "gone"}
    for part in ("products_complete", "collections_complete"):
        accounts, found = _close(_typed_catalog(link, **{part: False}))
        assert [x.word for x in accounts["dead_links"].left_out] == ["lists_cut"] and not found
    accounts, _ = _close(_typed_catalog({"leads_to": "own_product", "leads_to_handle": "mug"}, twin=True))
    assert not accounts["dead_links"].looked_at


def test_l4_a_word_only_where_it_can_be_true_and_no_trace_where_there_is_none():
    for bad in ({"leads_to": "own_product"}, {"leads_to": "outside", "leads_to_handle": "mug"},
                {"leads_to_handle": "mug"}, {"leads_to": "outside", "type": "PAGE"},
                {"leads_to": "https://example.com/products/mug"},
                {"leads_to": "own_product", "leads_to_handle": "https://example.com/products/mug"}):
        with pytest.raises(ValueError):
            _typed_catalog(bad)
    plain, told = _typed_catalog({}, {"leads_to": "outside"}).menu_items
    assert set(plain.model_dump()) == {"menu_item_id", "menu_handle", "title", "type", "depth", "target_id"}
    assert told.model_dump(mode="json")["leads_to"] == "outside" and "leads_to_handle" not in told.model_dump()


def test_l4_a_recheck_never_calls_a_link_fixed_that_it_can_no_longer_place():
    from rr_recheck_catalog import entity_gaps
    for link, gap in (({"leads_to": "unknown"}, True), ({"leads_to": "own_product", "leads_to_handle": "gone"}, True),
                      ({"leads_to": "own_product", "leads_to_handle": "mug"}, False), ({"leads_to": "outside"}, False)):
        assert ("shopify-menu-item-1" in entity_gaps(_typed_catalog(link))) is gap, link


def test_only_the_menu_questions_have_something_they_do_not_cover():
    with pytest.raises(ValueError, match="covers everything"):
        A.opened("stacked_codes", read=3).close(found=0, not_covered=1)
    cut = A.opened("dead_links", read=3, cut_by="max_items").close(found=0, not_covered=3)
    assert not cut.enough and not cut.nothing_to_check
    unread = A.opened("dead_links", read=3, left_out={"link_unreadable": 1}).close(found=0, not_covered=2)
    assert not unread.enough and not A.opened("dead_links", read=0).close(found=0).enough
