"""The store is measured once more when the client presses the payment button (ADR 0056): days can lie between the
invoice and the payment, and a store that grew, or a right that went, would make him pay for no report.

``store_says`` is asked right before Finance is asked for a payment page, by the press (``pay_link.PayLinks._press``).
``None``: go on. Any other word: no page is made, and the client reads it in plain words on our own page.

  store_no      this store cannot be audited (too large, or not in US dollars)
  store_right   something in his store keeps us from reading it, and he can change that
  our_side      a known fault of ours: a setting, a switch, a budget that is used up
  not_now       we cannot say it now: no answer, or a read that waits for its turn

The first three close a page that is open from an earlier press (``cannot_run``): nobody pays for an audit that we cannot
run at that moment. First the scan is tried (``Audit.ready``), then the store is measured, both within ``LIMIT_S``.

An answer counts for ten minutes, whatever it was: who presses again and again does not use up the store's questions of
the day. A question and its answer are one record, because the question changes nothing anywhere.

``refused_there`` is the worker's part: Andre hears of it, and no more payment mails go out after a clear no. The next
press measures anew. The order ends on day 14 or when Andre stops it; its invoice is issued, and only he can take that
back."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING

import states as st
from book import Call, Job
from net_detection import QUIET, WAIT
from ports import SCAN_SETUP, No, NotYet, Silent

if TYPE_CHECKING:
    from worker import Worker

STORE_NO, STORE_RIGHT, OUR_SIDE, NOT_NOW = "store_no", "store_right", "our_side", "not_now"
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
    plug, until = look.near.audits[j.product], time.monotonic() + LIMIT_S
    try:
        wrong = look._ask(j, "audit", lambda: plug.ready(LIMIT_S))
        if ours := [w for w in wrong if w in SCAN_SETUP]:
            return "later", ours[0], {"wrong": ours}
        if wrong:
            return SILENT, wrong[0], {}
        left = until - time.monotonic()
        if left < 1:
            return SILENT, "NO_ANSWER", {}
        return "yes", "", look._ask(j, "audit", lambda: plug.measure(j.client, left)) or {}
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
        for word in c.facts.get("wrong", [c.code]) if c.answer == "later" else ["STORE_NOT_CHECKED_AT_PAYMENT"]:
            look._alert(j, word)
    return False


def cannot_run(j: Job) -> bool:
    """The last press that got an answer found a known fault, whoever's it is: until a press finds a yes, no page of this
    invoice stays open. A silence says nothing, so it neither closes a page nor ends an earlier fault."""
    said = [w for w in map(_word, _asked_here(j)) if w != NOT_NOW]
    return bool(said) and said[-1] is not None


def why(j: Job) -> str | None:
    """Which no it was."""
    last = _asked_here(j)[-1:]
    return (last[0].code or last[0].facts.get("reason") or None) if last else None


def _asked_here(j: Job) -> list[Call]:
    return [c for k, c in list(j.calls.items()) if k.startswith(st.PAYMENT + ":") and ":measure" in k]


def _word(c: Call) -> str | None:
    from worker import CLIENTS_PART, OUR_SETUP

    if c.answer == "yes":
        return None if c.facts.get("readable") == "yes" else STORE_NO
    if c.answer == SILENT:
        return NOT_NOW
    if c.code in CLIENTS_PART:
        return STORE_RIGHT
    known = c.answer == "no" or c.code in OUR_SETUP or c.code in WAIT.keys() - QUIET
    return OUR_SIDE if known else NOT_NOW


__all__ = ["NOT_NOW", "STORE_NO", "STORE_RIGHT", "OUR_SIDE", "cannot_run", "refused_there", "store_says", "why"]
