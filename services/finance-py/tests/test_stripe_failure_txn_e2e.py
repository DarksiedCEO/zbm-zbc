"""End to end (C8): a payment that fails after it succeeded, where Stripe's failure balance transaction is not in
USD. The service must book the reversal from the money it recorded, never from foreign cents read as dollars
(stripe_incoming.payment() R8 rule; svc_stripe._stripe_payment_failed falls back to the receipt's amount)."""

from __future__ import annotations

from decimal import Decimal

from test_stripe_incoming import bal, keys, paid_rr, sent, st  # noqa: F401 - pytest fixtures


def test_a_non_usd_failure_txn_never_books_more_than_the_recorded_payment(st):  # noqa: F811
    inv, cs, pi, _ = paid_rr(st, "1200.00")
    st.sim.fail_after_success(pi, fee_back=500)
    ch = st.sim.charges[st.sim.pis[pi]["latest_charge"]]
    ft = st.sim.txns[ch["failure_balance_transaction"]]
    ft.update(currency="jpy", amount=-999999, fee=-77777)        # foreign figures: larger than the payment
    r = sent(st, "charge.failed", {"id": ch["id"], "object": "charge", "payment_intent": pi})
    assert r["status"] == "payment_failed_after_success"
    assert bal(st, "1100", "client:zbm-client-7") == Decimal("1200.00")   # the recorded payment, not 9,999.99
    rc = [c for c in st.svc.db["receipts"].values() if c.get("invoice_id") == inv["invoice_id"]][0]
    assert rc["status"] == "returned" and rc["returned"]["failure_txn"] is None
    assert bal(st, "5020") >= 0                                     # no foreign fee credited back as dollars
