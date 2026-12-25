"""The store is measured once more when the client presses the payment button (ADR 0056): days can lie between the
invoice and the payment, and a store that grew, or a right that went, would make him pay for no report.

``store_says`` is asked right before Finance is asked for a payment page, by the press (``pay_link.PayLinks._press``).
``None``: go on. Any other word: no page is made, and the client reads it in plain words on our own page.

  store_no      this store cannot be audited (too large, or not in US dollars)
  store_right   something in his store keeps us from reading it, and he can change that
  not_now       we cannot say it now, or it is a matter of ours

An answer counts for ten minutes, whatever it was: who presses again and again does not use up the store's questions of
the day. Every answer is in the log like that of any other call.

``refused_there`` is the worker's part: Andre hears of it, and no more payment mails go out after a clear no. The order
does not close by itself: its invoice is issued, and only Andre can take that back. The next press measures anew."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import states as st
from book import Call, Job
from net_detection import QUIET
from ports import No, NotYet, Silent

if TYPE_CHECKING:
    from worker import Worker

STORE_NO, STORE_RIGHT, NOT_NOW = "store_no", "store_right", "not_now"
LIMIT_S = 20.0  # the client is waiting, and the portal gives the whole press one minute
AN_ANSWER_COUNTS = timedelta(minutes=10)
IS_NEWS = timedelta(days=1)  # so long Andre's list shows a press that got no page for a passing cause


def store_says(look: Worker, j: Job) -> str | None:
    if j.product == "site_audit":  # nothing to measure
        return None
    said = [c for k, c in list(j.calls.items()) if ":measure" in k][-1:]
    if said and said[0].answer is not None and look.now() - _at(look, said[0]) < AN_ANSWER_COUNTS:
        return _word(said[0])
    mine = _asked_here(j)
    open_ = mine and mine[-1].answer is None and look.now() - _at(look, mine[-1]) < AN_ANSWER_COUNTS
    name = f"measure{len(mine) - 1 if open_ else len(mine)}"
    plug = look.near.audits[j.product]
    try:
        look._call(j, name, "audit", lambda _: plug.measure(j.client, LIMIT_S), lambda a: a or {})
    except NotYet as n:
        look._answer(j, j.key(name), "later", n.code)
    except No:
        pass  # it is in the log
    except Silent:
        return NOT_NOW
    return _word(j.calls[j.key(name)])


def refused_there(look: Worker, j: Job) -> bool:
    """True: his last press got a clear no, so nobody asks him for money."""
    last = _asked_here(j)[-1:]
    if not last or (last[0].answer == "yes" and last[0].facts.get("readable") == "yes"):
        return False
    c = last[0]
    if c.answer in ("yes", "no"):
        look._alert(j, "STORE_REFUSED_AT_PAYMENT")
        return True
    if look.now() - _at(look, c) < IS_NEWS and c.code not in QUIET:
        look._alert(j, c.code if c.answer == "later" else "STORE_NOT_CHECKED_AT_PAYMENT")
    return False


def why(j: Job) -> str | None:
    """Which no it was."""
    last = _asked_here(j)[-1:]
    return (last[0].code or last[0].facts.get("reason") or None) if last else None


def _asked_here(j: Job) -> list[Call]:
    return [c for k, c in list(j.calls.items()) if k.startswith(st.PAYMENT + ":") and ":measure" in k]


def _at(look: Worker, c: Call):
    return c.at or look.now()


def _word(c: Call) -> str | None:
    from worker import CLIENTS_PART

    if c.answer == "yes":
        return None if c.facts.get("readable") == "yes" else STORE_NO
    return STORE_RIGHT if c.code in CLIENTS_PART else NOT_NOW


__all__ = ["NOT_NOW", "STORE_NO", "STORE_RIGHT", "refused_there", "store_says", "why"]
