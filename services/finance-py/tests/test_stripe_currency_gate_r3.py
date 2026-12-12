"""Money lane round 3 (red team on 8df90849, classified STRUCTURAL): the currency class, field by field.

Rules (each fails on 8df90849):
  G   ONE currency gate: every money figure stripe_incoming.py hands Finance passes through ``_usd_cents``; no raw read
      of a money key reaches a returned field (AST check, below).
  H1  a refund on a charge not in USD is never booked from foreign units; Finance fails closed with a break that says
      the currency is unknown.
  R1  a dispute not in USD never carries its foreign figure into a break; the disclosure says the currency is unknown.
  H2/R2  a failure reversal never exceeds the receipt's recorded amount minus refunds booked from it; a USD failure
      amount above that is capped and the excess flagged; nothing held means nothing reversed (disclosed). Covers a
      refund then a failure, and a refund cancelled then a failure. The client's A/R never exceeds the invoice.
  R3  an unknown failure fee is disclosed (break + receipt flag), never silently left as cash in 1060.
  R4  the L2 scenario (partial refund, then the payment fails) with its A/R pinned (test_sweep_followup.py is on main
      and is not edited).
Fake data only; the repo's Stripe simulator; no network."""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal

import pytest

import answers as A
from ports import StripeDispute, StripePayment
from test_stripe_incoming import checkout, keys, make, paid_rr, rr_invoice, send, sent  # noqa: F401
from test_stripe_incoming_rules import _adapter, _answer

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "stripe_incoming.py"
MONEY_KEYS = {"amount", "fee", "net", "amount_received", "amount_refunded"}
MONEY_FIELDS = {"amount_received", "gross", "fee", "failure_amount", "failure_fee", "amount_refunded", "amount",
                "balance"}
GATE = {"_usd_cents", "_money"}            # _money only formats what _usd_cents returns
PORT_TYPES = {"StripePayment", "StripeDispute", "StripePayout", "RailBalance"}


# ------------------------------------------------------------------------------------------------- G: the gate (AST)

def _gate_violations(source: str) -> list[str]:
    tree = ast.parse(source)
    out: list[str] = []
    gate_args: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in GATE \
                and node.args:
            gate_args.add(id(node.args[0]))
    if not any(isinstance(n, ast.FunctionDef) and n.name == "_usd_cents" for n in ast.walk(tree)):
        out.append("no _usd_cents gate function")

    def money_key(node) -> bool:
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) \
                and node.slice.value in MONEY_KEYS:
            return True
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
            and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in MONEY_KEYS

    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        if fn.name == "create_checkout":
            continue          # amount_total is only compared with what was asked for; it is never handed to Finance
        gated_names: set[str] = set()
        assigns: dict[str, list] = {}
        for n in ast.walk(fn):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                assigns.setdefault(n.targets[0].id, []).append(n.value)
            elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
                assigns.setdefault(n.target.id, []).append(n.value)

        def is_gate_call(v) -> bool:
            return isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in GATE

        for name, values in assigns.items():
            if all(is_gate_call(v) or (isinstance(v, ast.Constant) and v.value == 0) for v in values):
                gated_names.add(name)
        for name, values in assigns.items():   # one level: total += c, where c is gated
            if all(is_gate_call(v) or (isinstance(v, ast.Constant) and v.value == 0)
                   or (isinstance(v, ast.Name) and v.id in gated_names) for v in values):
                gated_names.add(name)
        for n in ast.walk(fn):
            if money_key(n) and id(n) not in gate_args:
                out.append(f"{fn.name}:{n.lineno} raw money read outside _usd_cents")
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "from_cents":
                a = n.args[0] if n.args else None
                if not (is_gate_call(a) or (isinstance(a, ast.Name) and a.id in gated_names)):
                    out.append(f"{fn.name}:{n.lineno} from_cents of an ungated value")
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in PORT_TYPES:
            for kw in n.keywords:
                if kw.arg in MONEY_FIELDS and not (isinstance(kw.value, ast.Constant) and kw.value.value is None):
                    if not any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                               and x.func.id in ("from_cents", "_money") for x in ast.walk(kw.value)):
                        out.append(f"{n.func.id}.{kw.arg}:{n.lineno} not produced by the gate")
        if isinstance(n, ast.Dict):                     # the dispute's balance transactions handed to Finance
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value in ("amount", "fee"):
                    if not any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                               and x.func.id in ("from_cents", "_money") for x in ast.walk(v)):
                        out.append(f"dict[{k.value}]:{n.lineno} not produced by the gate")
    return out


def test_g_every_money_field_passes_the_one_currency_gate():
    assert _gate_violations(SRC.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("bypass", [
    ("amount_received=_money(doc.get(\"amount_received\"), cur)",
     "amount_received=from_cents(doc[\"amount_received\"])"),
    ("amount=_money(doc.get(\"amount\"), doc.get(\"currency\"))", "amount=from_cents(doc[\"amount\"])"),
])
def test_g_the_gate_check_catches_a_planted_bypass(bypass):
    src = SRC.read_text(encoding="utf-8")
    good, bad = bypass
    assert good in src, good
    assert _gate_violations(src.replace(good, bad, 1)), bad


# ------------------------------------------------------------------------------------------------- adapter units

def _pi(pi_cur="usd", ch_cur="usd", refunded=50000):
    return {"id": "pi_1", "object": "payment_intent", "status": "succeeded", "amount_received": 180000,
            "currency": pi_cur, "livemode": False, "metadata": {"invoice_id": "fin-inv-1"},
            "latest_charge": {"id": "ch_1", "status": "succeeded", "currency": ch_cur, "amount_refunded": refunded,
                              "payment_method_details": {"type": "card"},
                              "balance_transaction": {"id": "txn_1", "currency": "usd", "amount": 120000, "fee": 0}}}


@pytest.mark.parametrize("pi_cur,ch_cur", [("jpy", "jpy"), ("usd", "jpy"), ("jpy", "usd"), ("usd", None)])
def test_units_a_refunded_figure_is_read_only_when_charge_and_payment_are_usd(pi_cur, ch_cur):
    ad, _ = _adapter(handler=_answer(200, _pi(pi_cur, ch_cur)))
    p = ad.payment("pi_1")
    assert p.available and p.found and p.amount_refunded is None
    assert (p.gross, p.fee) == ("1200.00", "0.00")                 # the USD settlement still reads
    ad, _ = _adapter(handler=_answer(200, _pi()))
    assert ad.payment("pi_1").amount_refunded == "500.00"


def test_units_a_payment_amount_in_another_currency_is_none_and_still_a_valid_answer():
    ad, _ = _adapter(handler=_answer(200, _pi("jpy", "jpy")))
    p = ad.payment("pi_1")
    assert p.amount_received is None and p.currency == "jpy"
    assert A.check(p, StripePayment(False)) is p                     # not refused (no retry loop)
    ad, _ = _adapter(handler=_answer(200, _pi()))
    assert ad.payment("pi_1").amount_received == "1800.00"


def test_units_a_dispute_amount_in_another_currency_is_none_and_still_a_valid_answer():
    du = {"id": "du_1", "object": "dispute", "status": "needs_response", "amount": 180000, "currency": "jpy",
          "payment_intent": "pi_1", "livemode": False,
          "balance_transactions": [{"id": "txn_d", "currency": "usd", "amount": -120000, "fee": 1500}]}
    ad, _ = _adapter(handler=_answer(200, du))
    d = ad.dispute("du_1")
    assert d.available and d.found and d.amount is None
    assert d.txns == ({"txn_id": "txn_d", "amount": "-1200.00", "fee": "15.00"},)
    assert A.check(d, StripeDispute(False)).amount is None
    ad, _ = _adapter(handler=_answer(200, {**du, "currency": "usd"}))
    assert ad.dispute("du_1").amount == "1800.00"


# ------------------------------------------------------------------------------------------------- service paths

def _hr(keys):  # noqa: F811
    return make(keys, FIN_CARD_PREPAYMENTS="1")


def _rc(hr, pi):
    return [v for v in hr.svc.db["receipts"].values() if (v.get("stripe") or {}).get("payment_intent") == pi][0]


def _breaks(hr, leg):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == leg]


def _ar(hr):
    return hr.bal("1100", "client:zbm-client-7", "zbm")


def _c1060(hr):
    return hr.bal("1060", None, "zbm")


def _ev(hr, typ, ch, pi):
    return send(hr, typ, {"id": ch["id"], "object": "charge", "payment_intent": pi})


def _jpy_paid(hr):
    inv = rr_invoice(hr, "1200.00")
    cs = hr.ok(checkout(hr, inv["invoice_id"]))["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="card", fee=0)                  # USD settlement: +$1,200.00
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    hr.sim.pis[pi].update(currency="jpy", amount=180000, amount_received=180000)
    ch.update(currency="jpy", amount=180000)
    r = sent(hr, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    return inv, pi, ch, r


def test_mismatch_break_never_carries_the_foreign_figure(keys):  # noqa: F811
    hr = _hr(keys)
    _, pi, ch, r = _jpy_paid(hr)
    assert r["status"] == "unapplied_currency_mismatch"
    b = _breaks(hr, "stripe_currency_mismatch")[0]
    assert Decimal(b["difference"]) <= Decimal("1200.00"), b             # was 1800.00 (180,000 yen read as cents)
    assert "jpy" in b["note"]


def test_h1_a_refund_on_a_foreign_currency_charge_is_never_booked_from_foreign_units(keys):  # noqa: F811
    hr = _hr(keys)
    _, pi, ch, _ = _jpy_paid(hr)
    ch["amount_refunded"] = 100000                                         # 100,000 yen
    hr.sim._txn(-66667, 0, ch["id"], "refund")                             # $666.67 actually left the balance
    before = _c1060(hr)
    r = _ev(hr, "charge.refunded", ch, pi)
    assert r.status_code == 200, r.text
    assert before - _c1060(hr) <= Decimal("666.67")                        # was 1000.00 booked out
    assert r.json()["status"] == "refund_unreadable_break"
    b = _breaks(hr, "stripe_refund_unreadable")
    assert len(b) == 1 and "currency" in b[0]["note"] and b[0]["difference"] == "0.00"
    assert _rc(hr, pi)["status"] == "unapplied"                            # nothing guessed


def test_r1_a_foreign_currency_dispute_carries_no_inflated_figure(keys):  # noqa: F811
    hr = _hr(keys)
    _, pi, ch, _ = _jpy_paid(hr)
    du = hr.sim.dispute(pi, fee=1500, amount=120000)                       # USD withdrawal: -$1,200.00
    hr.sim.disputes[du].update(currency="jpy", amount=180000)
    b0 = _c1060(hr)
    r = send(hr, "charge.dispute.created", {"id": du, "object": "dispute", "payment_intent": pi})
    assert r.status_code == 200, r.text
    assert all(Decimal(b.get("difference") or "0") <= Decimal("1200.00") for b in hr.svc.db["breaks"].values())
    assert b0 - _c1060(hr) == Decimal("1215.00")                           # booked from the USD transactions only
    b = _breaks(hr, "stripe_dispute_currency")
    assert len(b) == 1 and "currency" in b[0]["note"] and "unknown" in b[0]["note"]


@pytest.mark.parametrize("case", ["partial", "full", "partial_refund_canceled"])
def test_h2_a_failure_after_a_refund_never_reverses_more_than_was_kept(keys, case):  # noqa: F811
    hr = _hr(keys)
    inv = rr_invoice(hr, "1200.00")
    cs = hr.ok(checkout(hr, inv["invoice_id"]))["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="us_bank_account", fee=0)
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    sent(hr, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    start = _c1060(hr)
    refund = 120000 if case == "full" else 30000
    hr.sim.refund(pi, refund)
    sent(hr, "charge.refunded", {"id": ch["id"], "object": "charge", "payment_intent": pi})
    hr.sim.fail_after_success(pi)
    hr.sim.txns[ch["failure_balance_transaction"]].update(currency="eur", amount=-110000, fee=0)
    if case == "partial_refund_canceled":
        ch["amount_refunded"] = 0
        hr.sim._txn(refund, 0, ch["id"], "refund_failure")
    r = _ev(hr, "charge.failed", ch, pi)
    assert r.status_code == 200, r.text
    out = start - _c1060(hr)
    assert out <= Decimal("1200.00"), (case, out)                          # was 1400.00 / 2300.00 / 1400.00
    assert _ar(hr) <= Decimal(inv["total"]), (case, _ar(hr))
    if case == "full":
        assert r.json()["status"] == "payment_failure_nothing_held"
        assert len(_breaks(hr, "stripe_failure_nothing_held")) == 1
    else:
        assert r.json()["status"] == "payment_failed_after_success" and out == Decimal("1200.00")


def test_r2_a_usd_failure_amount_above_the_net_is_capped_and_flagged(keys):  # noqa: F811
    hr = _hr(keys)
    inv, cs, pi, _ = paid_rr(hr, "1200.00")
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    hr.sim.fail_after_success(pi)
    hr.sim.txns[ch["failure_balance_transaction"]].update(amount=-999999)  # USD, above the receipt
    s0 = _c1060(hr)
    r = _ev(hr, "charge.failed", ch, pi)
    assert r.status_code == 200 and r.json()["status"] == "payment_failed_after_success"
    assert s0 - _c1060(hr) <= Decimal("1200.00")                           # was 9999.99
    b = _breaks(hr, "stripe_failure_over_net")
    assert len(b) == 1 and b[0]["difference"] == "8799.99"
    assert _ar(hr) == Decimal("1200.00")


def test_r2_partial_capture_failure_reverses_only_the_receipt(keys):  # noqa: F811
    hr = _hr(keys)
    inv = rr_invoice(hr, "1200.00")
    cs = hr.ok(checkout(hr, inv["invoice_id"]))["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="us_bank_account", fee=0, amount=70000, force=True)
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    sent(hr, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    assert _rc(hr, pi)["amount"] == "700.00"
    hr.sim.fail_after_success(pi)
    hr.sim.txns[ch["failure_balance_transaction"]].update(currency="eur", amount=-200000)
    s0 = _c1060(hr)
    assert _ev(hr, "charge.failed", ch, pi).status_code == 200
    assert s0 - _c1060(hr) == Decimal("700.00")


def test_r3_an_unknown_failure_fee_is_disclosed_not_left_as_cash(keys):  # noqa: F811
    hr = _hr(keys)
    inv, cs, pi, _ = paid_rr(hr, "1200.00")
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    hr.sim.fail_after_success(pi, fee_back=-1500)
    hr.sim.txns[ch["failure_balance_transaction"]].update(currency="eur")
    r = _ev(hr, "charge.failed", ch, pi)
    assert r.status_code == 200 and r.json()["status"] == "payment_failed_after_success"
    b = _breaks(hr, "stripe_failure_fee_unknown")
    assert len(b) == 1 and "fee" in b[0]["note"] and "1060" in b[0]["note"]
    assert _rc(hr, pi)["returned"]["fee_unknown"] is True


def test_r3_a_known_failure_fee_opens_no_unknown_fee_break(keys):  # noqa: F811
    hr = _hr(keys)
    inv, cs, pi, _ = paid_rr(hr, "1200.00")
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    hr.sim.fail_after_success(pi, fee_back=-1500)
    assert _ev(hr, "charge.failed", ch, pi).json()["status"] == "payment_failed_after_success"
    assert not _breaks(hr, "stripe_failure_fee_unknown") and _rc(hr, pi)["returned"]["fee_unknown"] is False


def test_r4_l2_partial_refund_then_failure_pins_the_client_ar(keys):  # noqa: F811
    hr = _hr(keys)
    inv, cs, pi, _ = paid_rr(hr, "1200.00")
    ch = hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]
    hr.sim.refund(pi, 20000)
    sent(hr, "charge.refunded", {"id": ch["id"], "object": "charge", "payment_intent": pi})
    hr.sim.fail_after_success(pi)                                          # USD failure txn of the full 1,200.00
    assert _ev(hr, "charge.failed", ch, pi).json()["status"] == "payment_failed_after_success"
    assert _ar(hr) == Decimal("1200.00")                                   # was 1400.00: above the invoice
    assert len(_breaks(hr, "stripe_failure_over_net")) == 1

