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
from store_connector import accounts as open_accounts
from store_connector import translate as translate_mod
from zbm_schema import account as A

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
