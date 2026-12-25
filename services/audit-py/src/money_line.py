"""The one sentence about money that Andre reads, in a mail, in his list or after an act (ADR 0056).

``code`` turns Finance's status, read for this message, into one word; ``SAYS`` has the sentence for it. No other text
of this service says that somebody paid, did not pay, or is to get money back: a cause knows why an order waits, only
Finance knows its money. "Refund him" is said only when the order is over without a report, Compliance allows the
client, and the money lies here free and at rest: beside a dispute, a hold or a refund that is under way it would pay
him twice."""

from __future__ import annotations

SAYS = {
    "NO_INVOICE": "There is no invoice, and nothing was charged.",
    "INVOICE_IN_DOUBT": "It is not known yet whether there is an invoice. Finance is asked again every hour.",
    "NOT_KNOWN": "Finance gave no answer just now, so nothing is certain. Do not refund before you have looked there.",
    "UNCLEAR": "Finance cannot say what happened to the payment. Do not refund before that is settled.",
    "DRAFT": "The invoice is a draft, and nothing was charged.",
    "VOID": "The invoice is void, and nothing was charged.",
    "UNPAID": "Nothing was paid.",
    "UNPAID_PAGE_OPEN": "Nothing was paid. A payment page is open, so he can still pay.",
    "ON_ITS_WAY": "A payment is on its way and is not here yet. Do not refund before it has arrived.",
    "PAID": "His payment is here, and who has paid waits for his report.",
    "DELIVERED": "His payment is here.",
    "SECOND": (
        "His payment is here, and a second one is on its way. Do not refund before that one has arrived or failed."
    ),
    "NOT_CONFIRMED": "Finance does not confirm the payment: something about it is under way. Do not refund now.",
    "DISPUTED": (
        "He disputes the payment at his bank. Do not refund: he could be paid twice. Answer the dispute in Stripe, "
        "which shows the last day for it."
    ),
    "HELD": (
        "Finance holds his payment. Do not refund. Once Compliance allows the client, release the payment in Finance."
    ),
    "NOT_ALLOWED": "His payment is here, and Compliance does not allow this client now. Do not refund before it does.",
    "ALLOW_NOT_KNOWN": (
        "His payment is here, and Compliance gave no answer just now. Do not refund before you have looked there."
    ),
    "REFUND": "The money is here and free. Refund him in Stripe.",
    "REFUND_REST": "Only a part of the price is here, and it is free. Refund that part in Stripe.",
    "REFUND_ALL": "More than the price is here, and it is free. Refund him all of it in Stripe.",
    "PART": "Only a part of the price is here.",
    "EXTRA": "More than the price is here. Give him the extra back in Stripe.",
    "ALL_BACK": "He has all his money back. There is nothing to refund.",
    "CHARGED_BACK": "The bank has taken the money back. There is nothing to refund.",
    "BANK_FAILED": (
        "The bank took the payment back after it had arrived, so nothing is paid. There is nothing to refund."
    ),
}
REFUNDS = frozenset({"REFUND", "REFUND_REST", "REFUND_ALL"})
# nothing of the client's is here or on its way, by Finance's own word: only then an order is closed without a sum
NOTHING_HERE = frozenset(
    {
        "NO_INVOICE",
        "INVOICE_IN_DOUBT",
        "DRAFT",
        "VOID",
        "UNPAID",
        "UNPAID_PAGE_OPEN",
        "ALL_BACK",
        "CHARGED_BACK",
        "BANK_FAILED",
    }
)


def code(s: dict | None, *, over: bool, delivered: bool = False, allowed: bool | None = None) -> str:
    """``s``: a status that passed ``worker._status_form``, or None: no answer. ``over``: no report will come for this
    money. ``allowed``: Compliance's word of now; None: not known."""
    if s is None:
        return "NOT_KNOWN"
    state = s["state"]
    if state == "unclear":
        return "UNCLEAR"
    if state == "gone":
        refunded, charged = (int(s[k].replace(".", "")) for k in ("refunded", "charged_back"))
        return "BANK_FAILED" if not refunded and not charged else "CHARGED_BACK" if charged > refunded else "ALL_BACK"
    if state == "disputed" or s["dispute"] != "none":
        return "DISPUTED"
    if s["held"]:
        return "HELD"
    if state == "on_its_way" or s["page"] == "being_paid" or s["second_payment_on_its_way"]:
        return "SECOND" if state in ("here", "part", "extra") else "ON_ITS_WAY"
    if state == "none":
        if s["money_seen"]:
            return "NOT_CONFIRMED"
        if s["page"] == "open":
            return "UNPAID_PAGE_OPEN"
        return {"draft": "DRAFT", "void": "VOID"}.get(s["status"], "UNPAID")
    if not over:
        if state != "here":
            return "PART" if state == "part" else "EXTRA"
        return "NOT_CONFIRMED" if not s["deliver_ok"] else "DELIVERED" if delivered else "PAID"
    if state == "here" and s["status"] == "paid" and not s["deliver_ok"]:
        return "NOT_CONFIRMED"  # a refund is under way already
    if not allowed:
        return "ALLOW_NOT_KNOWN" if allowed is None else "NOT_ALLOWED"
    return {"here": "REFUND", "part": "REFUND_REST", "extra": "REFUND_ALL"}[state]
