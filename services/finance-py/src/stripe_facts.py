"""
What a signed Stripe event claims, whether an answer of Stripe satisfies it, and whether an answer contradicts itself or
the payment Finance booked. Pure: no clock, no network, no state. An event is a claim; only an answer that was asked for
after the event and satisfies the claim ends it (red team wave 2, K3).
"""

from __future__ import annotations

import money as M
from ports import StripeDispute, StripePayment, StripeRefunds
from stripe_incoming import from_cents

DONE_DISPUTE = ("won", "lost", "warning_closed", "prevented")


def _text(x) -> str | None:
    x = x.get("id") if isinstance(x, dict) else x
    return x if isinstance(x, str) and 0 < len(x) <= 128 else None


def claim_of(typ: str, obj: dict) -> dict:
    """The part of a VERIFIED event that must be true at Stripe from now on. Amounts in cents."""
    if typ.startswith("charge.dispute."):
        amount = obj.get("amount")
        rows = obj.get("balance_transactions")
        return {"dispute": obj["id"], "amount": amount if type(amount) is int and amount > 0 else 0,
                "txns": [t for t in map(_text, rows if isinstance(rows, list) else []) if t],
                "out": typ.endswith(".funds_withdrawn"), "back": typ.endswith(".funds_reinstated"),
                "done": typ.endswith(".closed")}
    if typ.startswith("refund.") or typ == "charge.refund.updated":
        txns = [t for t in (_text(obj.get("balance_transaction")), _text(obj.get("failure_balance_transaction"))) if t]
        if typ == "refund.failed" or obj.get("status") in ("failed", "canceled"):
            return {"refund_txns": txns} if txns else {}         # no money went by it: an answer without it hides no loss
        # one without a transaction yet claims something too: Stripe must list it (P48). Stripe's refunds always carry their
        # amount; an object without one is not trusted for its id either: then some refund must be listed at all
        return {"refund": obj["id"] if type(obj.get("amount")) is int else "any", "refund_txns": txns}
    if typ == "charge.failed":
        return {"failed": obj["id"]}
    if typ == "payment_intent.payment_failed":
        charge = _text(obj.get("latest_charge"))
        return {"failed": charge} if charge else {}
    back = obj.get("amount_refunded")
    return {"refunded": back} if typ.startswith("charge.") and type(back) is int and back > 0 else {}


def claim_met(claim: dict, p: StripePayment | None, refunds: StripeRefunds | None, disputes: dict) -> bool:
    """``disputes``: the disputes read with this answer, by id. What was not read satisfies nothing."""
    if "dispute" in claim:
        d = disputes.get(claim["dispute"])
        if d is None or not (d.available and d.found) or dispute_problem(d):
            return False
        moved = [M.D(t["amount"]) for t in d.txns]
        return (M.D(d.amount or "0.00") >= M.D(from_cents(claim["amount"]))
                and set(claim["txns"]) <= {t["txn_id"] for t in d.txns}
                and (not claim["out"] or any(a < 0 for a in moved)) and (not claim["back"] or any(a > 0 for a in moved))
                and (not claim["done"] or d.status in DONE_DISPUTE))
    if p is None or not (p.available and p.found):
        return False
    listed = refunds is not None and refunds.available
    if "failed" in claim:                            # an earlier try that failed says nothing about the charge that counts
        return p.charge != claim["failed"] or p.charge_status == "failed"
    if "refund_txns" in claim:
        ids = {r["refund_id"] for r in refunds.items} if listed else set()
        return listed and (claim.get("refund") in {None, *ids} or claim["refund"] == "any" and bool(ids)) \
            and set(claim["refund_txns"]) <= {r[k] for r in refunds.items for k in ("txn_id", "failure_txn_id")}
    if "refunded" in claim:
        # every refund ever made counts: one that bounced since was made all the same
        seen = M.total(M.D(r["amount"]) for r in refunds.items) if listed else M.D(p.amount_refunded or "0.00")
        return seen >= M.D(from_cents(claim["refunded"]))
    return True


def dispute_problem(d: StripeDispute) -> str | None:
    if d.status in ("won", "lost") and not d.txns:
        return f"a {d.status} dispute without any movement of money"
    return None


def problem(p: StripePayment, refunds: StripeRefunds | None, rc: dict | None) -> str | None:
    """Why this answer cannot be true beside itself and the payment Finance booked (``rc``: its receipt), or None."""
    st = (rc or {}).get("stripe") or {}
    if rc is not None and st.get("charge"):
        if p.charge != st["charge"]:
            return "another charge than the one booked"
        if p.charge_status not in ("succeeded", "failed"):
            return f"a booked charge that is {p.charge_status}"
        if p.charge_status == "succeeded":
            if p.status != "succeeded" or p.currency != st.get("currency", "usd"):
                return f"a booked payment that is {p.status} in {p.currency}"
            if p.gross is not None and M.D(p.gross) != M.D(rc["amount"]):
                return "another amount than the one booked"
            if p.currency == "usd" and M.D(p.amount_received or "0.00") != M.D(rc["amount"]):
                return "another amount received than the one booked"
    for r in refunds.items if refunds is not None and refunds.available else ():
        if r["txn_amount"] is not None and (M.D(r["txn_amount"]) != -M.D(r["amount"]) or M.D(r["amount"]) <= 0):
            return "a refund that did not move its own amount"
        if r["failure_amount"] is not None and not 0 < M.D(r["failure_amount"]) <= M.D(r["amount"]):
            return "a failed refund that brought back another amount"
    return None


def words(p: StripePayment | None, refunds: StripeRefunds | None, disputes: dict) -> str:
    """Stripe's answer in a few words, for the break Andre reads. States and sums only."""
    if p is None or not (p.available and p.found):
        out = "payment not readable"
    else:
        out = f"charge {p.charge_status}, refunded {p.amount_refunded}"
    if refunds is not None and refunds.available:
        out += f", {len(refunds.items)} refund(s)"
    return (out + "".join(f", dispute {d.status} of {d.amount}" for d in disputes.values()))[:200]
