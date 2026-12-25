"""The portal's pages, Stripe's return addresses and Stripe's events, asked by the job before each new invoice; and the
program's own wiring: the desk that hears the portal's question is the one that asked."""

import before_money as B
import config
import pytest
import serve
from ledger_program import TOKEN, LedgerProgram
from net_ledger import HttpLedger
from standins import BACK, World, order
from test_03_walks import at
from test_21_server_start import good
from ways_out import WAITS

WORDS = {
    "STRIPE_IS_OFF": {"stripe_incoming": False},
    "STRIPE_TEST_KEYS": {"livemode": False},
    "STRIPE_RETURN_ADDRESS_WRONG": {"success_url": "https://elsewhere.example/thanks"},
    "STRIPE_EVENTS_REFUSED": {"events": "refused"},
    "STRIPE_EVENTS_SILENT": {"events": "silent"},
}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def make_wrong(w, word):
    if word in WORDS:
        w.money_setup |= WORDS[word]
    else:
        w.wrong_portal = [word]


def make_right(w):
    w.money_setup |= {"stripe_incoming": True, "livemode": True, "events": "ok", "success_url": BACK, "cancel_url": BACK}
    w.wrong_portal = []


@pytest.mark.parametrize("word", sorted(B.WRONG))
def test_no_invoice_while_one_of_ours_is_wrong_and_it_goes_on_by_itself(w, word):
    desk, job = at(w, "INVOICE")
    make_wrong(w, word)
    for _ in range(16 * 24):
        desk.tick()
        w.clock.advance(hours=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail, w.invoices) == ("INVOICE", "INVOICE_REFUSED", word, {})
    told = [r["data"]["code"] for r in desk.log.records if r["kind"] == "alert"]
    assert told.count(word) == 1 and "INVOICE_REFUSED" not in told
    desk.nudge(job)
    desk.tick()
    assert desk.view(job)["ways_out"][word]["needs"] == WAITS[word].needs
    assert [b["kind"] for b in w.sent.values() if b["kind"] != "for_andre"] == []
    make_right(w)
    w.walk(desk, job, to="DELIVERED")
    assert len(w.invoices) == 1


def test_andre_hears_everything_at_once_also_beside_a_silence(w):
    desk, job = at(w, "INVOICE")
    w.wrong_setup, w.wrong_portal = ["LEDGER_REFUSED"], ["PORTAL_LINK_KEY_DIFFERS"]
    w.always["finance.setup"] = "silent"
    desk.tick()
    j = desk.book.jobs[job]
    assert {"LEDGER_REFUSED", "PORTAL_LINK_KEY_DIFFERS"} <= set(j.alerts) and j.hold_detail == "LEDGER_REFUSED"


@pytest.mark.parametrize("call, who", [("portal.wrong", "portal"), ("finance.setup", "finance")])
def test_no_answer_is_never_a_yes(w, call, who):
    desk, job = at(w, "INVOICE")
    w.always[call] = "silent"
    desk.tick()
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.silent, w.invoices) == ("INVOICE", None, who, {})
    w.always.clear()
    w.clock.advance(minutes=5)
    desk.tick()
    assert len(w.invoices) == 1


@pytest.mark.parametrize("product", ["store_audit", "site_audit"])
@pytest.mark.parametrize("word", sorted(B.WRONG))
def test_a_fault_of_ours_closes_a_page_that_is_open_and_goes_on_by_itself(w, word, product):
    """Nobody presses again: the question of every ten minutes finds it."""
    desk = w.desk()
    job = desk.take(order(product=product))
    w.walk(desk, job, to="PAYMENT")
    desk.tick()
    assert w.press(desk, job)[0] == "page"
    make_wrong(w, word)
    for _ in range(14):
        desk.tick()
        w.clock.advance(minutes=1)
    j = desk.book.jobs[job]
    assert w.invoice(desk, job)["page"] == "ended" and j.hold_detail == word and word in j.alerts
    if word in B.MONEY_WRONG:
        assert w.press(desk, job) == ("our_side", None)
    for _ in range(3):
        desk.tick()
        w.clock.advance(hours=1)
    assert j.hold_detail == word  # asked again hourly, with the portal among it
    make_right(w)
    for _ in range(3):
        desk.tick()
        w.clock.advance(hours=1)
    assert j.hold is None and w.press(desk, job)[0] == "page"


@pytest.mark.parametrize("how", ["never", "finance.setup", "portal.wrong"])
def test_no_event_yet_and_a_silence_close_no_page(w, how):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    assert w.press(desk, job)[0] == "page"
    if how == "never":
        w.money_setup["events"] = "never"
    else:
        w.always[how] = "silent"
    for _ in range(25):
        desk.tick()
        w.clock.advance(minutes=1)
    assert w.invoice(desk, job)["page"] == "open" and desk.book.jobs[job].hold is None


def test_the_press_asks_finance_and_not_the_portal_he_came_through(w):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    w.clock.advance(hours=1)
    asked = dict(w.count)
    w.money_setup["events"] = "refused"
    assert w.press(desk, job) == ("our_side", None) and "finance.page" not in w.count
    assert w.count["portal.wrong"] == asked["portal.wrong"] and w.count["finance.setup"] == asked["finance.setup"] + 1


def test_the_program_hears_its_own_question(tmp_path, monkeypatch):
    ledger = LedgerProgram().transport()
    monkeypatch.setattr(serve, "HttpLedger", lambda url, _: HttpLedger(url, TOKEN, ledger))
    office, _ = serve.build(config.load(good(tmp_path)))
    try:
        portal = office.desk.near.portal
        assert portal.origin == "https://portal.example.com"
        token = portal._knock.made(portal._key)
        assert office.portal._knock is portal._knock
        assert office.portal._knock.is_ours(token) and portal._knock.came(token)
    finally:
        office.close()
