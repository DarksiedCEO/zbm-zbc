"""The store is measured once more when the client presses the payment button (ADR 0056): days can lie between the
invoice and the payment, and a store that grew, or a right that went, would make him pay for no report.

``store_says`` is asked right before Finance is asked for a payment page, by the press (``pay_link.PayLinks._press``).
``None``: go on. Any other word: no page is made, and the client reads it in plain words on our own page.

  store_no      this store cannot be audited (too large, or not in US dollars)
  store_right   something in his store keeps us from reading it, and he can change that
  not_now       we cannot say it now, or it is a matter of ours

An answer counts for ten minutes, whatever it was: who presses again and again does not use up the store's questions of
the day. A question and its answer are one record, because the question changes nothing anywhere.

``refused_there`` is the worker's part: Andre hears of it, and no more payment mails go out after a clear no. The next
press measures anew. The order ends on day 14 or when Andre stops it; its invoice is issued, and only he can take that
back."""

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
SILENT = "silent"
AN_ANSWER_COUNTS = timedelta(minutes=10)
IS_NEWS = timedelta(days=1)  # so long Andre's list shows a press that got no page for a passing cause


def store_says(look: Worker, j: Job) -> str | None:
    if j.product == "site_audit":  # nothing to measure
        return None
    last = [c for k, c in list(j.calls.items()) if ":measure" in k][-1:]
    fresh = last and look.now() - (last[0].at or look.now()) < AN_ANSWER_COUNTS
    if fresh and last[0].answer in ("yes", "no", "later"):
        return _word(last[0])
    silent_before = fresh and last[0].answer == SILENT
    answer, code, facts = _asked(look, j)
    look._fresh(j)
    if answer != SILENT or not silent_before:  # pressing again and again while nobody answers is one record
        key = j.key(f"measure{len(_asked_here(j))}")
        look.write("measured", j, still=look._same_words(j), key=key, answer=answer, code=code, facts=facts)
        last = [j.calls[key]]
    return _word(last[0])


def _asked(look: Worker, j: Job) -> tuple[str, str, dict]:
    plug = look.near.audits[j.product]
    try:
        return "yes", "", look._ask(j, "audit", lambda: plug.measure(j.client, LIMIT_S)) or {}
    except NotYet as n:
        return "later", n.code, {}
    except No as n:
        return "no", n.code, {}
    except Silent as s:
        return SILENT, s.code, {}


def refused_there(look: Worker, j: Job) -> bool:
    """True: his last press got a clear no, so nobody asks him for money."""
    last = _asked_here(j)[-1:]
    if not last or (last[0].answer == "yes" and last[0].facts.get("readable") == "yes"):
        return False
    c = last[0]
    if c.answer in ("yes", "no"):
        look._alert(j, "STORE_REFUSED_AT_PAYMENT")
        return True
    if look.now() - (c.at or look.now()) < IS_NEWS and c.code not in QUIET:
        look._alert(j, c.code if c.answer == "later" else "STORE_NOT_CHECKED_AT_PAYMENT")
    return False


def is_final(j: Job) -> bool:
    """His last press found that the store itself cannot be audited: then no page of this invoice stays open."""
    last = _asked_here(j)[-1:]
    return bool(last) and _word(last[0]) == STORE_NO


def why(j: Job) -> str | None:
    """Which no it was."""
    last = _asked_here(j)[-1:]
    return (last[0].code or last[0].facts.get("reason") or None) if last else None


def _asked_here(j: Job) -> list[Call]:
    return [c for k, c in list(j.calls.items()) if k.startswith(st.PAYMENT + ":") and ":measure" in k]


def _word(c: Call) -> str | None:
    from worker import CLIENTS_PART

    if c.answer == "yes":
        return None if c.facts.get("readable") == "yes" else STORE_NO
    return STORE_RIGHT if c.code in CLIENTS_PART else NOT_NOW


__all__ = ["NOT_NOW", "STORE_NO", "STORE_RIGHT", "is_final", "refused_there", "store_says", "why"]
