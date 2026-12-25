"""Every message of this service, word for word. Plain text, no name, no price, no shop: whoever reads over a shoulder,
or gets it by mistake, learns nothing but that there is an audit. A text is made once, before the first try, and
saved with the message: a new version of this file never changes a message that may have gone out already."""

from __future__ import annotations

from plain_words import IN_STRIPE, NO_BUTTON, NO_STEP, plain

SIGNED = "\n\nQuestions? Answer this mail.\n\nZ Best Media\n"
PATHS = {"report_is_ready": "/report/", "payment_page": "/pay/", "reminder_payment": "/pay/"}
CLIENT = {
    "report_is_ready": (
        "Your audit report is ready",
        "Your audit report is ready. This private link opens it:\n\n{link}\n\nThe link works for {days} days. Please "
        "do not pass it on: whoever has the link can read the report.",
    ),
    "payment_page": (
        "Your audit: payment",
        "Thank you for your order. This private link opens your payment page:\n\n{link}\n\nWe start the audit when "
        "your payment has arrived.",
    ),
    "reminder_payment": (
        "Your audit is waiting for the payment",
        "We have not seen a payment for your audit yet. This private link opens your payment page:\n\n{link}\n\nIf you "
        "have paid already, there is nothing to do. If you do not want the audit any more, there is nothing to do "
        "either: the order closes by itself.",
    ),
    "reminder_contract": (
        "Your audit is waiting for your agreement",
        "We can go on with your audit when you have accepted the documents. You have the link to them in an earlier "
        "mail from us. If you do not want the audit any more, there is nothing to do: the order closes by itself.",
    ),
    "reminder_access": (
        "Your audit is waiting for access to your store",
        "We can go on with your audit when we can read your store. We need read access only, with every right on the "
        "list we sent you, and we change nothing there. If you do not want the audit any more, there is nothing to do: "
        "the order closes by itself.",
    ),
    "store_cannot_be_audited": (
        "We cannot audit your store",
        "We looked at your store before sending an invoice, and we cannot audit it the way we work today. We have "
        "closed your order. You have paid nothing, and there is nothing to pay.",
    ),
    "audit_takes_longer": (
        "Your audit takes longer than usual",
        "Your payment has arrived, and your report is not ready yet. It takes longer than usual, and we are working on "
        "it. There is nothing you need to do. You get a mail when the report is ready.",
    ),
}


def compose(kind: str, data: dict, origin: str, link_days: int) -> dict[str, str]:
    """KeyError for a kind that has no text: a programming error, found by a test."""
    if kind == "for_andre":
        return for_andre(data["items"])
    subject, text = CLIENT[kind]
    link = ""
    if kind in PATHS:  # ``url``: Stripe's own page, until the payment link of ours is merged
        link = data["url"] if "url" in data else origin + PATHS[kind] + data["token"]
    return {"subject": subject, "text": text.format(link=link, days=link_days) + SIGNED}


def for_andre(items: list) -> dict[str, str]:
    """``items``: [order number or None, cause, detail]. Words of ``plain_words``; no client, no address, no amount."""
    parts, words = [], [plain(cause, detail) for _, cause, detail in items]
    for (number, cause, detail), w in zip(items, words):
        about = f"Order {number}. " if number else ""
        code = cause + (f", {detail}" if detail and detail != cause else "")
        parts.append(f"{w.subject}\n{about}{w.happened}\n{w.do}\nIf you do nothing: {w.otherwise}\n[{code}]")
    if any(cause not in NO_STEP | IN_STRIPE for _, cause, _ in items):
        parts.append(NO_BUTTON)
    parts.append("You get one mail for each thing, not one a day.")
    more = len(items) - 1
    subject = words[0].subject + (f" (and {more} more)" if more else "")
    return {"subject": subject, "text": "\n\n".join(parts) + "\n"}
