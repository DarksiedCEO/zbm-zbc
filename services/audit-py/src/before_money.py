"""Are we ready for a client's money? The one place that knows (``are_we_ready``): would a scan run through, do the two
addresses at Stripe lead back to our portal, do Stripe's events reach Finance, does the portal open our links.

It is asked before each new invoice, when a client presses the payment button, every ten minutes while a payment page is
open, and hourly while an order is held for one of its faults. Each fault is ours: the order is held, no page stays open,
Andre hears each once. A silence is no fault, and ``never`` (no event of Stripe yet, and none due) is none either."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, NamedTuple

from net_portal import BACK, PORTAL_WRONG
from ports import SCAN_SETUP, SCAN_SILENT, Neighbours, No, NotYet, Silent

MONEY_WRONG = frozenset({"STRIPE_IS_OFF", "STRIPE_RETURN_ADDRESS_WRONG", "STRIPE_EVENTS_REFUSED", "STRIPE_EVENTS_SILENT", "STRIPE_TEST_KEYS"})
WRONG = PORTAL_WRONG | MONEY_WRONG
FAULTS = WRONG | SCAN_SETUP
IN_ALL_S = 90.0  # nobody waits for it but the worker
EVENTS = {"refused": "STRIPE_EVENTS_REFUSED", "silent": "STRIPE_EVENTS_SILENT", "ok": None, "never": None}


def money_wrong(setup: Any, origin: str, test: bool = False) -> list[str]:
    """Finance's ``GET /fin/v1/audit-desk/money-setup``, judged against the portal's own address. With Stripe's test keys
    no real card can pay, and a test card would count as money: right in a sandbox (``test``) and nowhere else."""
    on = setup.get("stripe_incoming") if isinstance(setup, dict) else None
    if type(on) is not bool or (on and (setup.get("events") not in list(EVENTS) or type(setup.get("livemode")) is not bool)):
        raise Silent("UNREADABLE")
    if not on:
        return ["STRIPE_IS_OFF"]
    back = origin.rstrip("/") + BACK
    out = [] if (setup.get("success_url"), setup.get("cancel_url")) == (back, back) else ["STRIPE_RETURN_ADDRESS_WRONG"]
    if not (setup["livemode"] or test):
        out.append("STRIPE_TEST_KEYS")
    word = EVENTS[setup["events"]]
    return out + ([word] if word else [])


class Ready(NamedTuple):
    faults: list[str]  # every one there is now, so that Andre mends them in one go
    silent: Silent | None  # the first that gave no answer, with its name


def are_we_ready(
    near: Neighbours,
    product: str,
    ask: Callable[[str, Callable[[], Any]], Any] = lambda who, fn: fn(),
    limit: float = IN_ALL_S,
    portal: bool = True,
) -> Ready:
    """Ready means no fault and no silence. ``limit`` is for all of it. ``portal=False``: he has just come through it."""
    until = time.monotonic() + limit
    questions: list[tuple[str, Callable[[float], list[str]]]] = [
        ("audit", near.audits[product].ready),
        ("finance", lambda left: money_wrong(near.finance.setup(left), near.portal.origin, near.stripe_test)),
    ]
    if portal:
        questions.append(("portal", near.portal.wrong))
    faults: list[str] = []
    silent: Silent | None = None
    for who, question in questions:
        try:
            left = until - time.monotonic()
            if left < 1:
                raise Silent()
            words = ask(who, lambda q=question, t=left: q(t))
        except Silent as s:
            silent = silent or _named(s, who)
            continue
        except (No, NotYet) as n:  # none of them is asked for anything that it could refuse
            silent = silent or _named(Silent(n.code), who)
            continue
        faults += [w for w in words if w in FAULTS]
        for w in words:
            if w not in FAULTS:
                silent = silent or _named(Silent(w), SCAN_SILENT.get(w, who))
    return Ready(faults, silent)


def _named(s: Silent, who: str) -> Silent:
    s.args = (s.code, s.args[1] if len(s.args) > 1 else who)
    return s
