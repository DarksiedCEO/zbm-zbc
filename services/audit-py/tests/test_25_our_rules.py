"""One of our own rules at Compliance is over, or ends soon: Andre hears it once for all orders, a client never."""

import our_rules
import pytest
import states as st
from book import Book
from standins import order
from test_03_walks import at
from test_18_mail import ANDRE_AT, CLIENT, MailWorld, go, told

OFAC, FTC = "US-OFAC-04", "US-FTC-465-07"
SOON = [{"id": FTC, "over_from": "2027-03-25"}]


@pytest.fixture
def a(tmp_path):
    return MailWorld(tmp_path / "d", ANDRE_AT)


def about(a, cause):
    return [m for m in told(a) if cause in m["text"]]


def alerts(desk, code):
    return sum(r["kind"] == "alert" and r["data"]["code"] == code for r in desk.log.records)


@pytest.mark.parametrize("state", ["CLEARANCE", "ACCESS", "INVOICE", "PAYMENT", "AUDIT", "RELEASE", "DELIVERY"])
def test_a_rule_that_is_over_holds_every_order_and_no_client_hears_of_it(a, state):
    desk, job = at(a, state)
    a.allow["shop-1"] = True
    a.rules = {"rules_over": [OFAC], "rules_soon_over": []}
    before, refusals = len(a.post.to(CLIENT)), alerts(desk, "NOT_ALLOWED")
    go(a, desk, 20 * 24, 60)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == (state, "NOT_ALLOWED", "OUR_RULE_IS_OVER")
    assert alerts(desk, "NOT_ALLOWED") == refusals and len(a.post.to(CLIENT)) == before
    (mail,) = about(a, "OUR_RULE_IS_OVER")
    assert OFAC in mail["text"] and "step H" in mail["text"] and "goes on by itself" in mail["text"]
    assert "Finance holds already" in mail["text"] and "Every client waits" in mail["subject"]
    a.rules = {}
    a.walk(desk, job, to="DELIVERED")  # by itself, and twenty days on hold did not count
    assert j.state == "DELIVERED"


def test_andre_hears_once_for_all_orders_and_again_only_for_a_new_end(a):
    desk = a.desk()
    for i in range(6):
        desk.take(order(f"order-{i:04}", client=f"shop-{i}"))
        a.allow[f"shop-{i}"] = True
    for job in list(desk.book.jobs):
        a.accept(desk, job)
        desk.nudge(job)
    a.rules = {"rules_over": [OFAC]}
    go(a, desk, 48, 60)
    assert {j.hold_detail for j in desk.book.jobs.values()} == {"OUR_RULE_IS_OVER"}
    assert len(about(a, "OUR_RULE_IS_OVER")) == 1 and alerts(desk, "OUR_RULE_IS_OVER") == 0
    desk.close()
    desk = a.desk()
    go(a, desk, 24, 60)
    assert len(about(a, "OUR_RULE_IS_OVER")) == 1 and sum(r["kind"] == "our_rules" for r in desk.log.records) == 1
    a.rules = {"rules_over": [FTC, OFAC]}
    go(a, desk, 24, 60)
    assert len(about(a, "OUR_RULE_IS_OVER")) == 2 and f"{FTC}, {OFAC}" in told(a)[-1]["text"]
    a.rules = {"rules_over": [OFAC]}
    go(a, desk, 24, 60)
    assert len(about(a, "OUR_RULE_IS_OVER")) == 2  # one of two is renewed: nothing new
    a.rules = {}
    go(a, desk, 24, 60)
    a.rules = {"rules_over": [OFAC]}
    go(a, desk, 24, 60)
    assert len(about(a, "OUR_RULE_IS_OVER")) == 3


def test_a_rule_that_ends_soon_is_one_mail_ahead_and_holds_nothing(a):
    desk, job = at(a, "ACCESS")
    a.rules = {"rules_over": [], "rules_soon_over": SOON}
    go(a, desk, 5 * 24, 60)
    (mail,) = about(a, "OUR_RULE_ENDS_SOON")
    assert f"{FTC} (last day 2027-03-24)" in mail["text"] and desk.book.jobs[job].hold is None
    assert len(about(a, "OUR_RULE_IS_OVER")) == 0
    a.rules = {"rules_over": [FTC]}
    go(a, desk, 5, 60)
    assert len(about(a, "OUR_RULE_IS_OVER")) == 1


def test_a_refusal_with_no_rule_over_is_about_the_client_as_before(a):
    desk, job = at(a, "AUDIT")
    a.rules = {"rules_over": [OFAC]}
    go(a, desk, 3, 60)
    a.rules, a.allow["shop-1"] = {}, False
    go(a, desk, 24, 60)
    j = desk.book.jobs[job]
    assert (j.hold, j.hold_detail) == ("NOT_ALLOWED", "NOT_ALLOWED") and len(about(a, "[NOT_ALLOWED")) == 1


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"rules_over": None, "rules_soon_over": None},
        {"rules_over": OFAC, "rules_soon_over": {"id": FTC}},
        {"rules_over": [5, None, "a sentence of somebody", "US-OFAC-04\n", ["US-OFAC-04"]]},
        {
            "rules_soon_over": [
                FTC,
                {"id": FTC},
                {"id": FTC, "over_from": "soon"},
                {"id": "x y", "over_from": "2027-03-25"},
            ]
        },
        {"rules_soon_over": [{"id": FTC, "over_from": "20270325"}, {"id": FTC, "over_from": "0001-01-01"}]},
    ],
)
def test_what_is_missing_or_cannot_be_read_counts_as_nothing(answer):
    assert our_rules.read(answer) == ([], [])


def test_the_order_in_the_view_says_it_in_plain_words_too(a):
    from test_20_andre_desk import Desk

    desk, job = at(a, "ACCESS")
    a.rules = {"rules_over": [OFAC]}
    go(a, desk, 2, 60)
    (shown,) = Desk(desk).json("GET", "/orders")[1]["orders"]
    assert shown["waits"][0]["what"].startswith("Every client waits") and len(shown["waits"]) == 1


def test_a_refund_is_not_suggested_and_says_nothing_about_the_client(a):
    desk, job = at(a, "RELEASE")
    a.rules = {"rules_over": [OFAC]}
    from standins import tap

    tap(desk, "stop", job, desk.book.jobs[job].n, reason="CLIENT_IN_TROUBLE")
    refusals = alerts(desk, "NOT_ALLOWED")
    go(a, desk, 24, 60)
    j = desk.book.jobs[job]
    assert j.state == st.REFUND_DUE and alerts(desk, "NOT_ALLOWED") == refusals and "REFUND_IS_DUE" not in j.alerts


def test_the_mail_about_held_money_sends_him_to_finance(a):
    desk, job = at(a, "AUDIT")
    a.invoice(desk, job).update(held=True)
    go(a, desk, 3, 60)
    (mail,) = about(a, "MONEY_HELD")
    assert "release the payment in Finance" in mail["text"] and "hold in Compliance" not in mail["text"]


def test_a_rule_renewed_before_the_mail_went_out_is_not_told():
    b = Book()
    b._on_our_rules({"over": [OFAC], "soon": []})
    assert our_rules.which(b, our_rules.IS_OVER) == OFAC
    b._on_our_rules({"over": [], "soon": []})
    assert our_rules.which(b, our_rules.IS_OVER) is None


def test_a_rule_that_is_over_meanwhile_does_not_end_soon():
    b = Book()
    b._on_our_rules({"over": [], "soon": [[OFAC, "2026-12-25"], [FTC, "2027-03-25"]]})
    b._on_our_rules({"over": [OFAC], "soon": []})
    assert our_rules.which(b, our_rules.ENDS_SOON) == f"{FTC} (last day 2027-03-24)"
