"""Red team wave 2, K1: what is here and where it stands in the books follows from the facts alone. Small sets of facts about
one invoice, run in every order that can happen, each heard of in three ways: at once by its event, late and backwards, or by
nobody until the status is asked. All of them end in the same books and the same answer, and those are what a plain list of
cents in this file says, which shares no line with Finance."""

from __future__ import annotations

from decimal import Decimal
from itertools import permutations

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import body, draft, issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, status
from test_marks_and_claims import job
from test_media_billing import issue
from test_money_ways_out import settle
from test_one_register import bank_back, breaks, feed, over_recovered, rcts, ref
from test_redteam_round2 import PRICE, books_equal_stripe, charge, is_not_ok, is_ok, page, refund_said, refunded_event
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, make, send  # noqa: F401  (keys: a fixture)

CENTS = 75000


class World:
    """The simulated Stripe, the bank and a list of cents. ``tell``: what Finance is told, and when."""

    def __init__(self, hr, how, method):
        self.hr, self.how, self.method, self.left, self.held, self.late = hr, how, method, {}, {}, []
        self.iid = None

    def begin(self, first):
        self.iid = issued(self.hr) if first != "issue" else draft(self.hr, body())["invoice"]["invoice_id"]
        self.cs = pay_page(self.hr, self.iid)["checkout"] if first != "issue" else None

    def say(self, typ, obj):
        if self.how == "event":
            self.hr.ok(send(self.hr, typ, obj))
        elif self.how == "late":
            self.late.append((typ, obj))

    def hear(self):
        for typ, obj in reversed(self.late):
            self.hr.ok(send(self.hr, typ, obj))
        self.late = []

    def pay(self):
        self.pi = self.hr.sim.pay(self.cs["session_id"], method=self.method, force=True)
        self.left["p"] = CENTS
        self.say("payment_intent.succeeded", {"id": self.pi, "object": "payment_intent"})

    def refund(self, cents=CENTS):
        self.re = self.hr.sim.refund(self.pi, cents)
        self.left["p"] -= cents
        self.refunded = cents
        self.say("charge.refunded", refund_said(self.hr, self.pi))

    def bounce(self):
        self.hr.sim.bounce(self.re)
        self.left["p"] += self.refunded
        self.say("refund.failed", {"id": self.re, "object": "refund", "payment_intent": self.pi})

    def dispute(self):
        self.du = self.hr.sim.dispute(self.pi)
        self.left["p"] -= CENTS
        self.held["p"] = CENTS
        self.say("charge.dispute.created", {"id": self.du, "object": "dispute", "payment_intent": self.pi, "amount": CENTS})

    def lost(self):
        self.hr.sim.close_dispute(self.du, won=False)
        self.held["p"] = 0
        self.say("charge.dispute.closed", {"id": self.du, "object": "dispute", "payment_intent": self.pi, "amount": CENTS})

    def won(self):
        self.hr.sim.close_dispute(self.du, won=True)
        self.left["p"] += CENTS
        self.held["p"] = 0
        self.say("charge.dispute.funds_reinstated", {"id": self.du, "object": "dispute", "payment_intent": self.pi})

    def fails(self):
        self.hr.sim.fail_after_success(self.pi)
        self.left["p"] -= CENTS
        self.say("charge.failed", {"id": charge(self.hr, self.pi)["id"], "object": "charge", "payment_intent": self.pi})

    def wire(self, n=1):
        self.rct = feed(self.hr, n, PRICE, self.iid)["receipt_id"]
        self.left[n] = CENTS
        self.wires = {**getattr(self, "wires", {}), n: self.rct}

    def wire2(self):
        self.wire(2)

    def back(self):
        bank_back(self.hr, self.wires[1], 11)
        self.left[1] = 0

    def issue(self):
        inv = self.hr.svc.db["invoices"][self.iid]
        issue(self.hr, inv)

    # --- what must be true, from the list alone

    def books(self):
        here, held = sum(self.left.values()), sum(self.held.values())
        bank = sum(v for k, v in self.left.items() if k != "p")
        return {"1010": bank, "1300": held, "1100": CENTS - min(here + held, CENTS), "2070": max(0, here + held - CENTS),
                "stripe": self.left.get("p", 0)}

    def state(self):
        here, held = sum(self.left.values()), sum(self.held.values())
        return "unclear" if here < 0 else "disputed" if held else "gone" if here == 0 else "here" if here == CENTS else \
            "extra" if here > CENTS else "part"


def finance_books(hr):
    b = {a: int(hr.svc.bal(a, entity="zbm") * 100) for a in ("1010", "1300", "2070")}
    b["1100"] = int(hr.svc.bal("1100", "client:acme-1", entity="zbm") * 100)
    fees = hr.svc.bal("5020", entity="zbm") + hr.svc.bal("5030", entity="zbm")
    b["stripe"] = int((hr.svc.bal("1060", entity="zbm") + fees) * 100)
    return b


# facts, and which must come before which; ``no``: two that Stripe does not do in this order (a refund beside an open dispute)
FACTS = {
    "two part refunds": ("card", ["pay", ("refund", 30000), ("refund", 45000)], []),
    "refund and failure": ("us_bank_account", ["pay", "refund", "fails"], []),
    "refund and lost": ("card", ["pay", "refund", "dispute", "lost"], [("dispute", "lost")]),
    "part refund and lost": ("card", ["pay", ("refund", 30000), "dispute", "lost"], [("dispute", "lost")]),
    "twice, one refunded": ("card", ["pay", "wire", "refund"], []),
    "twice, one part refunded": ("card", ["pay", "wire", ("refund", 100)], []),
    "twice, one lost": ("card", ["pay", "wire", "dispute", "lost"], [("dispute", "lost")]),
    "twice, one won": ("card", ["pay", "wire", "dispute", "won"], [("dispute", "won")]),
    "twice, one failed": ("us_bank_account", ["pay", "wire", "fails"], []),
    "two wires, one back": ("card", ["wire", "wire2", "back"], []),
    "refund bounced beside a wire": ("card", ["pay", "wire", "refund", "bounce"], [("refund", "bounce")]),
    "overturned beside a wire": ("card", ["pay", "wire", "dispute", "lost", "won"], [("dispute", "lost"), ("lost", "won")]),
    "lost and failed": ("us_bank_account", ["pay", "dispute", "lost", "fails"], [("dispute", "lost")]),
    "refund, failure and a wire": ("us_bank_account", ["pay", "wire", "refund", "fails"], []),
    "wire before the approval": ("card", ["wire", "issue"], []),
    "two wires and the approval": ("card", ["wire", "wire2", "issue"], []),
}


def name(f):
    return f if isinstance(f, str) else f[0]


def orders(facts, before):
    before = [*before, *(("pay", name(f)) for f in facts if name(f) in ("refund", "dispute", "fails")), ("wire", "back")]
    for order in permutations(facts):
        names = [name(f) for f in order]
        if any(a in names and b in names and names.index(a) > names.index(b) for a, b in before):
            continue
        if "dispute" in names and "refund" in names:          # no refund while a dispute is open
            end = names.index("lost") if "lost" in names else names.index("won")
            if names.index("dispute") < names.index("refund") < end:
                continue
        yield order


@pytest.mark.parametrize("set_", FACTS)
def test_every_order_ends_in_the_same_books_and_the_same_answer(keys, set_):  # noqa: F811
    method, facts, before = FACTS[set_]
    answers, runs = {}, 0
    for order in orders(facts, before):
        for how in ("event", "late", "nobody"):
            if how != "event" and not any(name(f) == "pay" for f in facts):
                continue
            hr = make(keys, FIN_CARD_PREPAYMENTS="1")
            from ports import SowPrice
            from test_audit_desk_requests import ACC
            hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, PRICE)}
            w = World(hr, how, method)
            w.begin("issue" if "issue" in facts else None)
            for f in order:
                getattr(w, name(f))(*(f[1:] if not isinstance(f, str) else ()))
            w.hear()
            if how == "nobody":
                hr.clock.advance(hours=25)            # the page is over: only now does anybody ask how it ended
            s = status(hr, w.iid)
            told = (set_, [name(f) for f in order], how)
            assert finance_books(hr) == w.books(), told
            assert s["state"] == w.state() and s["deliver_ok"] is (w.state() == "here"), (told, s)
            books_equal_stripe(hr)
            assert "BOOKS_DISAGREE" not in s["unclear"] and "STATUS_DISAGREES" not in s["unclear"], (told, s)
            lines = len(hr.svc.entries)
            status(hr, w.iid)
            assert len(hr.svc.entries) == lines, told
            answers[str({k: s[k] for k in ("status", "state", "deliver_ok", "here", "unapplied", "refunded", "charged_back",
                                           "failed_after_success", "dispute", "settled", "why")})] = told
            runs += 1
    assert runs >= 2 and len(answers) == 1, answers


# ------------------------------------------------------------------------------- the ways out (P1)

@pytest.mark.parametrize("second", ["lost", "fails"])
def test_p1_refunded_and_taken_back_too_the_client_pays_both_and_is_clean(st, second):  # noqa: F811
    iid, _, pi = paid(st, "card" if second == "lost" else "us_bank_account")
    st.sim.refund(pi)
    refunded_event(st, pi)
    if second == "lost":
        du = st.sim.dispute(pi)
        st.sim.close_dispute(du, won=False)
        st.ok(dispute_event(st, "closed", du, pi))
    else:
        st.sim.fail_after_success(pi)
        st.ok(send(st, "charge.failed", refund_said(st, pi)))
    assert is_not_ok(st, iid, "unclear")["why"] == ["MORE_WENT_BACK_THAN_CAME"]
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 2 * Decimal(PRICE)      # he owes it, and it says so
    st.ok(settle(st, rcts(st)[0], "in", PRICE, bank=ref(1)), 201)
    is_not_ok(st, iid, "gone")
    cs = st.ok(page(st, iid, andre=ANDRE_TOKEN))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    is_ok(st, iid)
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 0 == st.svc.bal("2070", entity="zbm")


def test_p1_a_duplicate_refunded_and_charged_back_does_not_touch_the_honest_price(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    feed(st, 1, token=iid)
    pi = st.sim.pay(cs["session_id"], method="card", force=True)
    completed(st, cs)
    st.sim.refund(pi)
    refunded_event(st, pi)
    is_ok(st, iid)
    du = st.sim.dispute(pi)
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    is_not_ok(st, iid, "gone")                                                  # 750 more went back: nothing is left of the price
    card = next(r["receipt_id"] for r in st.svc.db["receipts"].values() if r.get("stripe"))
    feed(st, 2, PRICE)
    st.ok(settle(st, card, "in", PRICE, bank=ref(2)))
    is_ok(st, iid)


def test_a_line_of_the_feed_that_andre_reversed_comes_back_and_is_given_away(st):  # noqa: F811
    """His way out of the wrong turn: reverse the reversal; then settle knows the line again."""
    iid, rct = over_recovered(st)
    line = feed(st, 1, "300.00")
    gone = reverse(st, line["entry_id"])["entry"]
    assert settle(st, rct, "in", "300.00", bank=ref(1)).status_code == 409
    reverse(st, gone["entry_id"])
    st.ok(settle(st, rct, "in", "300.00", bank=ref(1)))
    is_not_ok(st, iid, "gone")
    assert st.svc.bal("1010", entity="zbm") == 300 and st.svc.bal("2070", entity="zbm") == 0


# ------------------------------------------------------------------------------- P11, P12, P17, P22, P23, P40, decision 6

def reverse(hr, entry_id, code=201):
    return hr.ok(hr.post("/fin/v1/journal/zbm/corrections", {
        "request_id": rid(), "effective_date": hr.svc._today_la().isoformat(), "reverses_entry_id": entry_id},
        andre=ANDRE_TOKEN), code)


def entry(hr, memo):
    return [e for e in hr.svc.entries if e["memo_code"] == memo][-1]


def test_p11_an_invoice_that_is_not_in_the_books_is_no_yes_and_gets_no_page(st):  # noqa: F811
    iid = issued(st)
    e = reverse(st, entry(st, "F11")["entry_id"])["entry"]
    assert page(st, iid).status_code == 409 and page(st, iid, andre=ANDRE_TOKEN).status_code == 409
    feed(st, 1, token=iid)
    assert "INVOICE_NOT_IN_THE_BOOKS" in is_not_ok(st, iid, "unclear")["why"]
    assert st.svc.bal("2070", entity="zbm") == Decimal(PRICE)                   # money we hold for nothing we billed
    reverse(st, e["entry_id"])
    is_ok(st, iid)
    assert st.svc.bal("2070", entity="zbm") == 0


@pytest.mark.parametrize("how", ["lost", "failed", "refund"])
def test_p12_a_hold_on_money_that_is_gone_is_released_whatever_took_it(st, how):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    no = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
    st.f["compliance"].activations = no
    pi = st.sim.pay(cs["session_id"], method="us_bank_account" if how == "failed" else "card")
    completed(st, cs)

    def release(memo, code):
        return st.ok(st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {
            "request_id": rid(), "basis": "refund", "entry_id": entry(st, memo)["entry_id"]}, andre=ANDRE_TOKEN), code)
    release("F13", 409)                                                         # the payment itself gives nothing back
    if how == "lost":
        du = st.sim.dispute(pi)
        st.ok(dispute_event(st, "created", du, pi))
        release("F7", 409)                                                      # only withheld yet
        st.sim.close_dispute(du, won=False)
        st.ok(dispute_event(st, "closed", du, pi))
    elif how == "failed":
        st.sim.fail_after_success(pi)
        st.ok(send(st, "charge.failed", refund_said(st, pi)))
    else:
        st.sim.refund(pi)
        refunded_event(st, pi)
    assert is_not_ok(st, iid)["held"] is True
    release("F13", 409)                                                         # nor when the money is gone
    release({"lost": "F7l", "failed": "F13x", "refund": "F7r"}[how], 200)
    assert is_not_ok(st, iid, "gone")["held"] is False


def test_p12_money_that_is_only_withheld_is_not_gone(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
    pi = st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    st.sim.refund(pi, 100)
    refunded_event(st, pi)
    du = st.sim.dispute(pi, amount=CENTS - 100)
    st.ok(dispute_event(st, "created", du, pi))
    ask = {"basis": "refund", "entry_id": entry(st, "F7r")["entry_id"]}
    assert st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {"request_id": rid(), **ask},
                   andre=ANDRE_TOKEN).status_code == 409
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    st.ok(st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {"request_id": rid(), **ask}, andre=ANDRE_TOKEN))


def test_p17_refunded_is_not_said_for_ever(st):  # noqa: F811
    iid, _, pi = paid(st)

    def said():
        s = st.ok(st.get(f"/fin/v1/invoices/{iid}/status", caller="seo_02"))
        return s["refunded"], s["charged_back"], s["status"]
    assert said() == (False, False, "paid")
    st.sim.refund(pi, 100)
    refunded_event(st, pi)
    assert said() == (True, False, "paid")
    st.sim.refund(pi)
    refunded_event(st, pi)
    assert said() == (True, False, "issued")
    cs = st.ok(page(st, iid, andre=ANDRE_TOKEN))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert said() == (False, False, "paid")


def test_p23_a_loss_whose_withdrawal_is_shown_late_is_booked(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.svc.db["stripe_disputes"][du].update(status="lost", finalized=True, final_status="lost")   # as an odd answer left it
    st.sim.close_dispute(du, won=False)
    s = is_not_ok(st, iid, "gone")
    assert s["charged_back"] == PRICE and s["past_dispute"] == "lost" and st.svc.bal("1300", entity="zbm") == 0


def test_p22_lost_without_a_movement_is_open_in_an_old_record(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.svc.db["stripe_disputes"]["du_old"] = {**st.svc._new_dispute("du_old", pi), "status": "lost", "finalized": True}
    assert is_not_ok(st, iid)["dispute"] == "open"


def test_p40_a_second_payment_on_its_way_beside_the_price(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    feed(st, 1, token=iid)
    s = is_ok(st, iid)                                                          # the price is here
    assert s["settled"] is False and s["page"] == "being_paid" and s["second_payment_on_its_way"] is True

    def told():
        return [b for b in breaks(st, "invoice_unclear") if b["cause"] == "SECOND_PAYMENT_ON_ITS_WAY"]
    assert len(told()) == 1
    st.clock.advance(days=600)
    assert is_ok(st, iid)["settled"] is False
    st.sim.succeed(pi)
    assert is_not_ok(st, iid, "extra")["second_payment_on_its_way"] is False
    assert not told()


def test_fifteen_at_once_and_the_books_after_they_all_tried_again(st):  # noqa: F811
    """One refund: Andre's one request sent again and again, other requests of his, the event and the status, all at once. A
    503 is an honest answer, so everybody asks again until he has another; only then the books are looked at."""
    import threading
    from test_redteam_round2 import signed
    iid, _, pi = paid(st)
    txn, rct = st.sim.refunds[st.sim.refund(pi)]["_out"]["id"], rcts(st)[0]
    one, deliver = rid(), signed(st, "charge.refunded", refund_said(st, pi))
    asks = [lambda: settle(st, rct, "out", PRICE, txn=txn, request_id=one)] * 5 + \
        [lambda: settle(st, rct, "out", PRICE, txn=txn)] * 4 + [deliver] * 3 + \
        [lambda: st.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk")] * 3
    codes = []

    def until(ask):
        for _ in range(50):
            code = ask().status_code
            if code != 503:
                break
        codes.append(code)
    ts = [threading.Thread(target=until, args=(a,)) for a in asks]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert len(codes) == 15 and set(codes) <= {200, 201}, codes
    assert sum(txn in e["idempotency_key"] for e in st.svc.entries) == 1
    books_equal_stripe(st)
    is_not_ok(st, iid, "gone")


@pytest.mark.parametrize("amount,token,counts", [(PRICE, True, True), ("749.99", True, False), (PRICE, False, False)])
def test_a_wire_before_the_approval_counts_only_for_the_exact_price_and_the_invoice_it_names(st, amount, token, counts):  # noqa: F811
    inv = draft(st, body())["invoice"]
    r = feed(st, 1, amount, inv["invoice_id"] if token else None)
    assert r["status"] == "unapplied"
    out = issue(st, inv)
    assert out["status"] == ("paid" if counts else "issued")
    s = status(st, inv["invoice_id"])
    assert s["deliver_ok"] is counts and s["unclear"] == [], s
    assert st.svc.bal("2070", entity="zbm") == (0 if counts else Decimal(amount))


# ------------------------------------------------------------------------------- F14, and records from before

def test_f14_never_moves_cash_and_says_why(st):  # noqa: F811
    from intelligences import i01_journal as J
    iid = issued(st)
    for n in (1, 2):
        feed(st, n, token=iid)
    st.ok(settle(st, rcts(st)[0], "out", PRICE, bank=ref(3)), 201)
    is_ok(st, iid)
    moved = [e for e in st.svc.entries if e["memo_code"] == "F14"]
    assert moved and all({ln["account"] for ln in e["lines"]} <= {"1100", "2070", "5030"} for e in moved)
    assert all(e["source"]["why"].startswith("after ") for e in moved)
    assert reverse(st, moved[0]["entry_id"], 409)
    for account in ("1010", "1060", "1300", "4110"):
        bad = {**moved[0], "lines": [{**moved[0]["lines"][0], "account": account, "subledger": None}, *moved[0]["lines"][1:]]}
        assert [p for p in J.validate(bad, set(), {}) if "F14" in p["message"]], account


def old_loss(hr):
    """A chargeback after a full refund as it was booked before: the loss on 5030."""
    iid, _, pi = paid(hr)
    hr.sim.refund(pi)
    refunded_event(hr, pi)
    du = hr.sim.dispute(pi)
    hr.sim.close_dispute(du, won=False)
    hr.ok(dispute_event(hr, "closed", du, pi))
    e = entry(hr, "F7l")
    assert e["lines"][0]["account"] == "1100"
    e["lines"][0].update(account="5030", subledger=None)
    hr.svc.balances[("zbm", "1100", "client:acme-1")] -= Decimal(PRICE)
    hr.svc.balances[("zbm", "5030", None)] = hr.svc.balances.get(("zbm", "5030", None), Decimal(0)) + Decimal(PRICE)
    return iid


def test_an_old_loss_on_our_own_expense_is_put_right_by_the_next_question(st):  # noqa: F811
    iid = old_loss(st)
    s = is_not_ok(st, iid, "unclear")
    assert s["why"] == ["MORE_WENT_BACK_THAN_CAME"] and entry(st, "F14")["source"]["why"] == "an older record"
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 2 * Decimal(PRICE)
    assert st.svc.bal("5030", entity="zbm") == Decimal("15.00")                 # Stripe's fee is our expense


def test_an_old_loss_andre_corrected_himself_is_not_moved_twice(st):  # noqa: F811
    iid = old_loss(st)
    lines = [{"account": "1100", "subledger": "client:acme-1", "debit": PRICE, "credit": "0.00"},
             {"account": "5030", "debit": "0.00", "credit": PRICE}]
    e = st.ok(st.post("/fin/v1/journal/zbm/corrections", {
        "request_id": rid(), "effective_date": st.svc._today_la().isoformat(), "lines": lines}, andre=ANDRE_TOKEN), 201)["entry"]
    assert "OLD_LOSS_CORRECTED_BY_HAND" in is_not_ok(st, iid, "unclear")["why"]
    assert not [x for x in st.svc.entries if x["memo_code"] == "F14"]
    reverse(st, e["entry_id"])                                                  # the way out
    assert is_not_ok(st, iid, "unclear")["why"] == ["MORE_WENT_BACK_THAN_CAME"]
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 2 * Decimal(PRICE)


def test_the_job_leaves_an_over_recovered_invoice_alone(st):  # noqa: F811
    iid, _ = over_recovered(st)
    n = len(st.svc.entries)
    job(st)
    is_not_ok(st, iid, "unclear")
    assert len(st.svc.entries) == n


@pytest.mark.parametrize("why", ["held", "not allowed"])
def test_money_that_may_not_count_does_not_even_at_exactly_the_price(st, why):  # noqa: F811
    """Held by Compliance, or paid in a way the invoice does not allow: exactly the price, on his page, and no yes."""
    if why == "held":
        inv = draft(st, body())["invoice"]
        st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
        feed(st, 1, PRICE, inv["invoice_id"])
        st.f["compliance"].activations = {}
        issue(st, inv)
        iid = inv["invoice_id"]
    else:
        iid = issued(st)
        cs = pay_page(st, iid)["checkout"]
        st.svc.cfg.card_prepayments = False
        st.sim.pay(cs["session_id"], method="card")
        completed(st, cs)
        st.svc.cfg.card_prepayments = True
    s = is_not_ok(st, iid)
    assert s["unapplied"] == PRICE and st.svc.bal("2070", entity="zbm") == Decimal(PRICE), s
    assert st.svc.db["invoices"][iid]["status"] == "issued"
