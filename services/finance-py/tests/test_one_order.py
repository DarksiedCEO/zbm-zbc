"""Red team wave 2, K5: one order is billed once, whoever drafts it, by whichever link, in whatever spelling; instalments and
other work under the same SOW are free up to its price. Legal says what the order is; silence is not "none"."""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest

from helpers import ANDRE_TOKEN, Harness, rid
from ports import SowPrice
from store import StoreWriteError
from svc_orders import order_number
from test_audit_desk_requests import ACC, REF, body, draft, issued, pay_page
from test_audit_desk_status import completed
from test_media_billing import issue
from test_reconcile_anchor import _reconcile
from test_redteam_round2 import PRICE, durable, is_not_ok, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)

ACC2 = "lg-acc-" + "2" * 26
FILL2 = {**REF, "version": "1.2", "acceptance_id": ACC2, "doc_sha256": "d" * 64}


def legal(hr, a="AJ-1", b="AJ-1", price=PRICE, price2=None):
    hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, price, a), ACC2: SowPrice(True, True, True, price2 or price, b)}


def bill(hr, who, amount=PRICE, ref=REF, code="revenue_recovery_services", want=201):
    b = body(legal_ref=ref)
    b["lines"][0].update(unit_price=amount, line_code=code)
    if code == "creative_services":
        b["payment_methods"] = ["ach"]
    return hr.ok(hr.post("/fin/v1/invoices", b, caller=who), want).get("invoice")


def approve(hr, inv):
    return hr.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "approve"}, andre=ANDRE_TOKEN)


def issued_bill(hr, who, amount=PRICE, **k):
    """A bill that counts: drafted, and approved by Andre."""
    return hr.ok(approve(hr, bill(hr, who, amount, **k)))["invoice"]


def in_the_way(r, *ids):
    """The refusal names what is in the way and says what to do."""
    assert r.status_code == 409 and "already has an invoice" in r.text and all(i in r.text for i in ids), r.text
    assert "reject this draft" in r.text and "voids it first" in r.text
    return True


# ------------------------------------------------------------------------------- P2, P26

@pytest.mark.parametrize("second", [REF, FILL2, {**REF, "acceptance_id": ACC2}], ids=["same", "corrected", "second link"])
@pytest.mark.parametrize("whos", [("audit_desk", "onboarding"), ("onboarding", "audit_desk"), ("onboarding", "scheduler"),
                                  ("audit_desk", "audit_desk")], ids="-".join)
def test_p2_one_order_is_billed_once_whoever_comes_first(st, whos, second):  # noqa: F811
    legal(st)
    first, late = bill(st, whos[0]), bill(st, whos[1], ref=second)              # two drafts: nobody is billed yet
    assert first["sow_number"] == "AJ-1"                                        # on every invoice whose SOW has one
    st.ok(approve(st, first))
    assert in_the_way(approve(st, late), first["invoice_id"], "issued", PRICE)
    bill(st, whos[1], ref=second, want=409)


def test_a_void_invoice_bills_nothing_and_another_order_is_another_order(st):  # noqa: F811
    legal(st, b="AJ-2")
    inv = issued_bill(st, "audit_desk")
    issued_bill(st, "audit_desk", ref=FILL2)
    bill(st, "audit_desk", want=409)
    st.ok(st.post(f"/fin/v1/invoices/{inv['invoice_id']}/void", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "reason": "issued_in_error"}, andre=ANDRE_TOKEN))
    issued_bill(st, "audit_desk")


SAME = ["AJ-1 ", " aj-1", "ＡＪ－１", "AJ\u200b-1", "\u2066AJ-1\u2069", "AJ-1\ufe0f", "A\u00adJ-1"]


@pytest.mark.parametrize("spelling", SAME)
def test_p26_one_number_in_another_spelling_is_one_order(st, spelling):  # noqa: F811
    legal(st, b=spelling)
    issued_bill(st, "audit_desk")
    bill(st, "audit_desk", ref=FILL2, want=409)


def test_p26_what_is_one_number_and_what_is_not():
    assert order_number("SOW\u00a0  \u00e9") == order_number("sow e\u0301") == order_number("SOW \u00c9\n")
    assert len({order_number(x) for x in ("AJ-1", "AJ-11", "AJ 1", "AJ-l", "AJ-1a")}) == 5
    assert [order_number(x) for x in (None, "", " ", "\u200b", 7)] == [None] * 5


def test_one_document_accepted_on_two_links_without_a_number_is_one_order(st):  # noqa: F811
    legal(st, a=None, b=None)
    issued_bill(st, "audit_desk")
    bill(st, "onboarding", ref={**REF, "acceptance_id": ACC2}, want=409)        # no number, another acceptance: the version decides


def test_two_numbers_nobody_can_see_are_no_number(st):  # noqa: F811
    legal(st, a="\u200b", b="\u200b")
    issued_bill(st, "audit_desk")
    bill(st, "audit_desk", ref=FILL2)                                           # another version, no number: another order
    bill(st, "audit_desk", ref={**REF, "acceptance_id": ACC2}, want=409)        # the same version


# ------------------------------------------------------------------------------- P15: instalments, other work

def test_instalments_go_up_to_the_price_and_no_cent_beyond(st):  # noqa: F811
    legal(st, price="1000.00")
    a, b, c = bill(st, "onboarding", "600.00"), bill(st, "onboarding", "400.00", ref=FILL2), bill(st, "onboarding", "0.01")
    for inv in (a, b):
        st.ok(approve(st, inv))
    assert in_the_way(approve(st, c), a["invoice_id"], b["invoice_id"]) and "more than the 1000.00" in approve(st, c).text
    bill(st, "onboarding", "0.01", want=409)


def test_p15_other_work_under_the_same_sow_is_free(st):  # noqa: F811
    legal(st)
    issued_bill(st, "audit_desk")
    issued_bill(st, "onboarding", code="creative_services")
    bill(st, "onboarding", code="creative_services", want=409)


def test_an_invoice_of_the_desk_is_the_whole_price_or_nothing(st):  # noqa: F811
    legal(st, price="1000.00")
    bill(st, "audit_desk", "500.00", want=409)                                  # no instalment: no yes on a part
    issued_bill(st, "onboarding", "1.00")
    bill(st, "audit_desk", "1000.00", want=409)                                 # and nothing beside it
    issued_bill(st, "onboarding", "1.00")


def test_the_desks_invoice_stands_alone_even_when_legal_names_a_higher_price_later(st):  # noqa: F811
    legal(st, price="1000.00")
    issued_bill(st, "audit_desk", "1000.00")
    legal(st, price="5000.00")
    bill(st, "onboarding", "1.00", ref={**REF, "acceptance_id": ACC2}, want=409)


def test_a_sow_without_a_readable_price_is_billed_by_one_invoice(st):  # noqa: F811
    st.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, None, "AJ-1")}
    issued_bill(st, "onboarding", "10.00")
    bill(st, "onboarding", "10.00", want=409)


# ------------------------------------------------------------------------------- P35: silence, and the approval

def test_p35_legal_silent_the_desk_gets_no_draft_and_others_no_approval(st):  # noqa: F811
    legal(st)
    st.ok(approve(st, bill(st, "onboarding", ref=REF)))
    st.f["legal"].available = False
    bill(st, "audit_desk", ref=FILL2, want=503)
    inv = bill(st, "onboarding", ref=FILL2)                                     # a draft bills nobody yet
    assert "sow_number" not in inv
    r = approve(st, inv)
    assert r.status_code == 409 and "legal_37" in r.text
    st.f["legal"].available = True
    r = approve(st, inv)
    assert r.status_code == 409 and "already has an invoice" in r.text


def test_an_invoice_that_came_between_legals_answer_and_the_lock_is_asked_about(st, monkeypatch):  # noqa: F811
    legal(st)
    real = st.svc._ask_orders

    def late(*a, **k):
        out = real(*a, **k)
        monkeypatch.setattr(st.svc, "_ask_orders", real)
        issued_bill(st, "onboarding", ref=REF)
        return out
    monkeypatch.setattr(st.svc, "_ask_orders", late)
    bill(st, "audit_desk", ref=FILL2, want=503)
    bill(st, "audit_desk", ref=FILL2, want=409)


def test_an_old_invoice_without_a_number_is_asked_about(st):  # noqa: F811
    legal(st)
    inv = issued_bill(st, "onboarding")
    st.svc.db["invoices"][inv["invoice_id"]].pop("sow_number")
    bill(st, "audit_desk", ref=FILL2, want=409)


# ------------------------------------------------------------------------------- a draft bills nobody and blocks nobody

def reject(hr, inv):
    return hr.ok(hr.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "reject"}, andre=ANDRE_TOKEN))


@pytest.mark.parametrize("whos", [("onboarding", "onboarding"), ("onboarding", "audit_desk"), ("audit_desk", "audit_desk")],
                         ids="-".join)
def test_a_mistaken_early_draft_does_not_block_the_right_one(st, whos):  # noqa: F811
    """Nobody has to clean up first. The mistaken one can never be issued any more, and goes by a rejection."""
    legal(st)
    wrong, right = bill(st, whos[0]), bill(st, whos[1], ref=FILL2)
    st.ok(approve(st, right))
    assert in_the_way(approve(st, wrong), right["invoice_id"])
    reject(st, wrong)
    assert [x["status"] for x in (st.svc.db["invoices"][i["invoice_id"]] for i in (wrong, right))] == ["void", "issued"]


def test_a_draft_made_before_the_client_accepted_does_not_block_the_one_after(st):  # noqa: F811
    st.f["legal"].sow_prices = {}                                               # nothing accepted yet
    early = bill(st, "onboarding", ref={**REF, "acceptance_id": "lg-acc-" + "0" * 26})
    legal(st)
    issued_bill(st, "onboarding")
    assert st.svc.db["invoices"][early["invoice_id"]]["status"] == "draft"


def test_a_draft_legal_cannot_say_anything_about_does_not_stop_another_approval(st):  # noqa: F811
    legal(st)
    bill(st, "onboarding", ref=FILL2)
    right = bill(st, "onboarding")
    st.f["legal"].sow_prices[ACC2] = SowPrice(False)
    st.ok(approve(st, right))


@pytest.mark.parametrize("second", [REF, FILL2], ids=["same acceptance", "corrected"])
@pytest.mark.parametrize("who", ["audit_desk", "onboarding"])
def test_of_two_approvals_at_once_one_issues(st, who, second):  # noqa: F811
    """Both have Legal's answer and find no other bill before either has the lock."""
    legal(st)
    drafts = [bill(st, who), bill(st, who, ref=second)]
    real, gate, codes = st.svc._ask_orders, threading.Barrier(2, timeout=30), {}

    def together(*a, **k):
        out = real(*a, **k)
        gate.wait()
        return out
    st.svc._ask_orders = together
    ts = [threading.Thread(target=lambda n=n: codes.update({n: approve(st, drafts[n]).status_code})) for n in (0, 1)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    st.svc._ask_orders = real
    first, = (n for n in codes if codes[n] == 200)
    assert codes[1 - first] == (409 if who == "audit_desk" and second is REF else 503)      # not asked about the new one: ask again
    assert in_the_way(approve(st, drafts[1 - first]), drafts[first]["invoice_id"])
    assert sum(e["memo_code"] == "F11" for e in st.svc.entries) == 1


def test_nobody_passes_the_rule_while_another_approval_is_between_it_and_the_books(st):  # noqa: F811
    legal(st)
    drafts = [bill(st, "onboarding"), bill(st, "onboarding")]
    real, passed = st.svc._order_rule, threading.Barrier(2)

    def slow(*a):
        real(*a)
        try:
            passed.wait(2)                                                      # room for the other one, if the lock lets him in
        except threading.BrokenBarrierError:
            pass
    st.svc._order_rule = slow
    codes = []
    ts = [threading.Thread(target=lambda d=d: codes.append(approve(st, d).status_code)) for d in drafts]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes.count(200) == 1 and sum(e["memo_code"] == "F11" for e in st.svc.entries) == 1


def test_ten_drafts_approved_at_once_never_exceed_the_price(st):  # noqa: F811
    legal(st, price="1000.00")
    drafts = [bill(st, "onboarding", "300.00") for _ in range(10)]

    def go(d):
        while approve(st, d).status_code == 503:
            pass
    ts = [threading.Thread(target=go, args=(d,)) for d in drafts]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(i["status"] for i in st.svc.db["invoices"].values()) == ["draft"] * 7 + ["issued"] * 3
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 900


def restarted(tmp_path, keys, hr=None):  # noqa: F811
    if hr:
        hr.svc.close()
    hr = durable(tmp_path, keys, hr)
    legal(hr)
    return hr


def test_two_approvals_with_restarts_between_issue_one(tmp_path, keys):  # noqa: F811
    hr = restarted(tmp_path, keys)
    a, b = bill(hr, "audit_desk"), bill(hr, "onboarding", ref=FILL2)
    hr = restarted(tmp_path, keys, hr)                                          # both drafts are known again, and neither blocks
    hr.ok(approve(hr, b))
    hr = restarted(tmp_path, keys, hr)
    assert in_the_way(approve(hr, a), b["invoice_id"])
    bill(hr, "audit_desk", want=409)
    hr.svc.close()


@pytest.mark.parametrize("dies", ["before the line", "after the line"])
def test_an_approval_that_dies_half_way_never_lets_two_through(tmp_path, keys, dies):  # noqa: F811
    hr = restarted(tmp_path, keys)
    a, b = bill(hr, "onboarding"), bill(hr, "onboarding", ref=FILL2)
    real = hr.svc.log.append_prepared

    def die(rec, line):
        if dies == "after the line":
            real(rec, line)
        raise StoreWriteError("the process is gone")
    hr.svc.log.append_prepared = die
    assert approve(hr, a).status_code == 503                                    # the ledger has his approval already
    hr.svc.close()
    if dies == "before the line":
        with pytest.raises(RuntimeError, match="only Andre can void"):          # as for every such line: he reconciles first
            restarted(tmp_path, keys, hr)
        y = Harness(data_dir=str(tmp_path / "fin"), ledger=hr.ledger, clock=hr.clock, fakes=hr.f, env={**keys, "FIN_RECONCILE_MODE": "1"})
        assert _reconcile(y).status_code == 200
        y.svc.close()
    hr = restarted(tmp_path, keys, hr)
    was = hr.svc.db["invoices"][a["invoice_id"]]["status"]
    assert was == ("draft" if dies == "before the line" else "issued")
    codes = [approve(hr, x).status_code for x in (b, a)]
    assert codes == ([200, 409] if was == "draft" else [409, 409])
    assert sum(e["memo_code"] == "F11" for e in hr.svc.entries) == 1
    hr.svc.close()


# ------------------------------------------------------------------------------- P38

def test_p38_the_sow_ends_while_the_page_is_made(st):  # noqa: F811
    iid = issued(st)
    real = st.svc._checkout_recheck

    def ends(*a):
        st.f["legal"].sow_prices[ACC] = SowPrice(True, True, False, PRICE)
        return real(*a)
    st.svc._checkout_recheck = ends
    assert page(st, iid).status_code == 409
    assert [s["status"] for s in st.sim.sessions.values()] == ["expired"]


def test_the_desks_yes_is_the_whole_price_of_the_sow(st):  # noqa: F811
    legal(st)
    iid = issue(st, draft(st, body())["invoice"])["invoice_id"]
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert Decimal(is_ok(st, iid)["total"]) == Decimal(PRICE)
    st.receive("zbm", "1010", "1.00", iid)
    is_not_ok(st, iid, "extra")
