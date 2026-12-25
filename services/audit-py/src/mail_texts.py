"""Every message of this service, word for word. Plain text, no name, no price, no shop: whoever reads over a shoulder,
or gets it by mistake, learns nothing but that there is an audit. A text is made once, before the first try, and
saved with the message: a new version of this file never changes a message that may have gone out already."""

from __future__ import annotations

import money_line
from plain_words import IN_STRIPE, NO_BUTTON, NO_STEP, plain

SIGNED = "\n\nQuestions? Answer this mail.\n\nZ Best Media\n"
PATHS = {"report_is_ready": "/report/", "payment_page": "/pay/", "reminder_payment": "/pay/"}
CLIENT = {
    "report_is_ready": (
        "Your audit report is ready",
        "Your audit report is ready. This private link opens it:\n\n{link}\n\nThe link works for {days}. Please "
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
    "store_has_nothing_to_audit": (
        "We cannot audit your store yet",
        "We looked at your store before sending an invoice, and there is not enough in it yet for our report: {missing}. "
        "We have closed your order. You have paid nothing, and there is nothing to pay. You can order again when that has "
        "changed.",
    ),
    "access_gone": (
        "Your audit needs your help: we cannot read your store any more",
        "Your payment has arrived, and we cannot finish your report: your store does not accept our access any more. "
        "Please answer this mail, and we tell you how to give us access again. We need read access only. The "
        "audit goes on "
        "by itself when the access is there.",
    ),
    "access_too_little": (
        "Your audit needs your help: a read right is missing",
        "Your payment has arrived, and we cannot finish your report: the access you gave us lacks a right to "
        "read. Please "
        "give it every right on the list we sent you, and answer this mail when that is done. The audit goes "
        "on by itself "
        "when the right is there.",
    ),
    "access_too_much": (
        "Your audit needs your help: our access has too many rights",
        "Your payment has arrived, and we cannot finish your report: the access you gave us can do more than "
        "read what is "
        "on our list, and we do not use such an access. Please take away every right that is not on the list "
        "we sent you, "
        "and answer this mail when that is done. The audit goes on by itself then.",
    ),
    "shop_is_closed": (
        "Your audit needs your help: your shop is not open",
        "Your payment has arrived, and we cannot finish your report: your shop is closed or paused, so we "
        "cannot read it. "
        "The audit goes on by itself when the shop is open again. If it stays closed, please answer this mail.",
    ),
    "audit_is_stopped": (
        "Your audit is stopped",
        "Your audit is stopped, and you will not get a report. Your payment is here with us, and it goes "
        "back to you the "
        "way you paid. After that your bank may need some days to show it. There is nothing you need to do.",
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
    if kind in PATHS:
        link = origin + PATHS[kind] + data["token"]
    return {
        "subject": subject,
        "text": text.format(
            link=link, days=_days(data.get("days", link_days)), missing=_missing(data.get("missing", []))
        )
        + SIGNED,
    }


MISSING = {
    "orders": "we found no orders of the last 60 days",
    "products": "we found no products",
    "menus": "we found no links in your menus",
}


def _missing(names: list[str]) -> str:
    """What the store has none of. Our own words only: a name that we do not know says nothing."""
    said = [MISSING[n] for n in MISSING if n in names]
    return ", and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said) or "a part of it is empty"


def _days(n: int) -> str:
    return "one day" if n == 1 else f"{n} days"


def for_andre(items: list) -> dict[str, str]:
    """``items``: [order number or None, cause, detail, word about the money, do its days run]. The words are those of
    ``plain_words``, the line about the money is ``money_line``'s; no client, no address, no amount."""
    parts, subjects = [], []
    for item in items:
        number, cause, detail, money, days_run = (*item, None, True)[:5] if len(item) < 5 else item
        w = plain(cause, detail, days_run)
        subjects.append(w.subject)
        about = f"Order {number}. " if number else ""
        code = cause + (f", {detail}" if detail and detail != cause else "")
        lines = [w.subject, f"{about}{w.happened}", *([f"The money: {money_line.SAYS[money]}"] if money else [])]
        parts.append("\n".join([*lines, w.do, f"If you do nothing: {w.otherwise}", f"[{code}]"]))
    if any(item[1] not in NO_STEP | IN_STRIPE for item in items):
        parts.append(NO_BUTTON)
    parts.append("You get one mail for each thing, not one a day.")
    more = len(items) - 1
    subject = subjects[0] + (f" (and {more} more)" if more else "")
    return {"subject": subject, "text": "\n\n".join(parts) + "\n"}
