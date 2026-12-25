"""Writes every mail text into one page for Andre, made from the code, so what he approves is what goes out.

usage: python3 devtools/mail_texts_page.py OUT.md"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import mail_texts  # noqa: E402
import money_line  # noqa: E402
import plain_words  # noqa: E402
from settings import Settings  # noqa: E402

WHEN = {
    "report_is_ready": "when you have released the report; once more, with a new link, if you correct the address",
    "payment_page": "when you have approved the invoice",
    "reminder_payment": "not paid after 1, 3 and 7 days",
    "reminder_contract": "documents not accepted after 3 and 7 days",
    "reminder_access": "store not readable after 1, 3 and 7 days",
    "store_cannot_be_audited": "the store is too large, or does not sell in US dollars; before any invoice",
    "store_has_nothing_to_audit": "the store has no orders, products or menus to judge; before any invoice",
    "access_gone": "paid, and his store refuses our access: after 1, 3, 7, 14 and 30 days",
    "access_too_little": "paid, and a read right is missing: after 1, 3, 7, 14 and 30 days",
    "access_too_much": "paid, and our access has too many rights: after 1, 3, 7, 14 and 30 days",
    "shop_is_closed": "paid, and his shop is closed: after 1, 3, 7, 14 and 30 days",
    "audit_is_stopped": "the order was stopped after he paid, and his refund is due; once",
    "audit_takes_longer": "paid 7 days ago, no report yet, and it is not up to him; once",
}


def page() -> str:
    out = [
        "# Every mail of the audit desk",
        "Made from the code by `services/audit-py/devtools/mail_texts_page.py`. Drafts: none goes to a real client "
        "before Andre has approved them. `<link>` is the client's private link.",
        "# To the client",
    ]
    for kind in mail_texts.CLIENT:
        said = mail_texts.compose(kind, {"token": "<link>"}, "", Settings().link_days)
        text = said["text"].replace("/report/<link>", "<link>").replace("/pay/<link>", "<link>").strip()
        out += [f"## {said['subject']}", f"*Sent: {WHEN[kind]}.*", text]
    out += [
        "# To Andre",
        "Several new things within an hour come in one mail. Each comes once. At the end of a mail, when a step has no "
        f'button yet: "{plain_words.NO_BUTTON}"',
    ]
    for key, w in {**plain_words.WORDS, "any other word": plain_words.UNKNOWN}.items():
        out += [f"## {w.subject}", f"{w.happened}  \n{w.do}  \nIf you do nothing: {w.otherwise}  \n[{key}]"]
    out += [
        "# The line about the money",
        "One of these stands in each mail and beside each order. It is made from what Finance says at that moment.",
        *(f"- {sentence} [{code}]" for code, sentence in money_line.SAYS.items()),
        "# When the desk refuses something you want to do",
        "Not a mail: the answer on the screen, once there is one.",
        *(f"- {sentence} [{code}]" for code, sentence in plain_words.REFUSED.items()),
    ]
    return "\n\n".join(out) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    Path(sys.argv[1]).write_text(page())
