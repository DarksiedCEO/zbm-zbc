"""What only shows once a client has paid, asked before he gets an invoice (beside the scanner's own dry run): the
portal's pages, the two addresses Stripe sends him back to, and whether Stripe's events reach Finance.

Each word is our own fault. The order is held, Andre hears each once, the client hears nothing."""

from __future__ import annotations

from typing import Any, Protocol

from net_portal import BACK, PORTAL_WRONG
from ports import Silent

MONEY_WRONG = frozenset({"STRIPE_IS_OFF", "STRIPE_RETURN_ADDRESS_WRONG", "STRIPE_EVENTS_REFUSED", "STRIPE_EVENTS_SILENT"})
WRONG = PORTAL_WRONG | MONEY_WRONG
EVENTS = {"refused": "STRIPE_EVENTS_REFUSED", "silent": "STRIPE_EVENTS_SILENT", "ok": None, "never": None}


class Portal(Protocol):
    origin: str

    def wrong(self) -> list[str]: ...


def money_wrong(setup: Any, origin: str) -> list[str]:
    """Finance's ``GET /fin/v1/audit-desk/money-setup``, judged against the portal's own address."""
    on = setup.get("stripe_incoming") if isinstance(setup, dict) else None
    if type(on) is not bool or (on and setup.get("events") not in list(EVENTS)):
        raise Silent("UNREADABLE")
    if not on:
        return ["STRIPE_IS_OFF"]
    back = origin.rstrip("/") + BACK
    out = [] if (setup.get("success_url"), setup.get("cancel_url")) == (back, back) else ["STRIPE_RETURN_ADDRESS_WRONG"]
    word = EVENTS[setup["events"]]
    return out + ([word] if word else [])


def wrong_before_money(portal: Portal, setup: Any) -> list[str]:
    """Every fault there is now, all at once, so that Andre mends them in one go. ``[]`` is the only yes."""
    return portal.wrong() + money_wrong(setup, portal.origin)
