"""The store is measured once more when the client presses the payment button (ADR 0056): days can lie between the
invoice and the payment, and a store that grew, or a right that went, would make him pay for no report.

``store_says`` is asked right before Finance is asked for a payment page, by the press (``pay_link.PayLinks._press``).
``None``: go on. Any other word: no page is made, and the client reads it in plain words on our own page.

  store_no      this store cannot be audited (too large, or not in US dollars)
  store_right   something in his store keeps us from reading it, and he can change that
  store_extra   the access he gave us has rights that we may not have: he takes them away
  our_side      a known fault of ours: a setting, a switch, a budget that is used up
  not_now       we cannot say it now: no answer, or a read that waits for its turn

All but the last close a page that is open from an earlier press (``cannot_run``): nobody pays for an audit that we cannot
run at that moment. First all that is ours is asked (``before_money.are_we_ready``), then the store is measured, together
within ``LIMIT_S``.

An answer counts for ten minutes, whatever it was. Detection measures a store 24 times a day, and the question before the
payment must not fail because he pressed often (red team, SIP-3). So a store is asked at once the first ``AT_ONCE`` times
of a day, then every ten minutes until ``EVERY_TEN`` times, then every three hours; in between its last answer counts, while
all that is ours is asked anew (``_known``). A question and its answer are one record, because the question changes nothing
anywhere.

``refused_there`` is the worker's part: Andre hears of it, and no more payment mails go out after a clear no. The next
press measures anew. The order ends on day 14 or when Andre stops it; its invoice is issued, and only he can take that
back."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import states as st
from before_money import IN_ALL_S, are_we_ready
from book import Call, Job
from clock import iso
from errors import LookAgain
from net_detection import HOUR, QUIET, WAIT
from ports import SCAN_SETUP, No, NotYet, Silent

if TYPE_CHECKING:
    from worker import Worker

STORE_NO, STORE_RIGHT, OUR_SIDE, NOT_NOW = "store_no", "store_right", "our_side", "not_now"
STORE_EXTRA, TOO_MANY = "store_extra", ("STORE_TOKEN_HAS_WRITE_SCOPE", "STORE_TOKEN_EXCESS_SCOPE")
LIMIT_S = 20.0  # the client is waiting, and the portal gives the whole press one minute
SILENT = "silent"
NOTHING_TO_MEASURE = {"readable": "yes"}  # a site audit
REFUSED = "STORE_REFUSED_AT_PAYMENT"
BUSY = frozenset({"STORE_SYNC_IN_PROGRESS", "STORE_SYNC_CAPACITY", "SCAN_IN_PROGRESS"})
TOO_LONG = timedelta(hours=1)
WATCH_S = 600.0
AN_ANSWER_COUNTS = timedelta(minutes=10)
AT_ONCE, EVERY_TEN, THEN = 4, 8, timedelta(hours=3)  # questions about one store in a day, all ways together
DAY = timedelta(days=1)
SPENT = "STORE_BUDGET_EXHAUSTED"
IS_NEWS = timedelta(days=1)  # so long Andre's list shows a press that got no page for a passing cause


def busy_too_long(asked: list[Call], now: datetime) -> bool:
    """The last answer is "busy", and for an hour there was nothing better."""
    since = None
    for c in reversed(asked):
        if c.answer in ("yes", "no"):
            break
        since = c.at or since
    return bool(asked) and asked[-1].code in BUSY and since is not None and now - since >= TOO_LONG


def store_says(look: Worker, j: Job) -> str | None:
    last = [c for k, c in list(j.calls.items()) if ":measure" in k][-1:]
    fresh = last and look.now() - (last[0].at or look.now()) < AN_ANSWER_COUNTS
    if fresh and last[0].answer in ("yes", "no", "later"):
        return _word(last[0])
    silent_before = fresh and last[0].answer == SILENT
    got = _asked(look, j, LIMIT_S, portal=False)
    look._fresh(j)
    if got[0] == SILENT and silent_before:  # pressing again and again while nobody answers is one record
        if _asked_the_store(got[0], got[2]):
            look.store_asked.setdefault(j.id, []).append(look.now())
        return NOT_NOW
    return _word(_record(look, j, *got))


def _asked_the_store(answer: str | None, facts: dict) -> bool:
    return answer in ("yes", "no", "later", SILENT) and not {"wrong", "as_of", "not_asked"} & facts.keys()


def _may_ask(look: Worker, j: Job) -> bool:
    """Is a question about this store left for now? Those of the worker count too, by whatever way they were asked."""
    now = look.now()
    said = [c.at for k, c in list(j.calls.items()) if ":measure" in k and c.at and _asked_the_store(c.answer, c.facts)]
    asked = [t for t in said + look.store_asked.get(j.id, []) if now - t < DAY]
    if len(asked) < AT_ONCE:
        return True
    return now - max(asked) >= (AN_ANSWER_COUNTS if len(asked) < EVERY_TEN else THEN)


def _known(look: Worker, j: Job, only_yes: bool = False) -> tuple[str, str, dict]:
    """The store's last answer of this day, for a press for which it is not asked again. ``as_of``: when it was given."""
    for k, c in reversed(list(j.calls.items())):
        if ":measure" in k and c.at and look.now() - c.at < DAY and _asked_the_store(c.answer, c.facts):
            if only_yes and c.answer == SILENT:
                continue
            if c.answer == SILENT or (only_yes and _word(c) is not None):
                break
            return c.answer, c.code, {**c.facts, "as_of": iso(c.at)}
    return SILENT, "NO_ANSWER", {"not_asked": True}


def _record(look: Worker, j: Job, answer: str, code: str, facts: dict) -> Call:
    key = j.key(f"measure{len(_asked_here(j))}")
    look.write("measured", j, still=look._same_words(j), key=key, answer=answer, code=code, facts=facts)
    return j.calls[key]


def _asked(look: Worker, j: Job, limit: float, portal: bool = True) -> tuple[str, str, dict]:
    plug, until = look.near.audits[j.product], time.monotonic() + limit
    try:
        ready = are_we_ready(look.near, j.product, lambda who, fn: look._ask(j, who, fn, False), limit, portal)
        if ready.faults:
            return "later", ready.faults[0], {"wrong": ready.faults}
        if ready.silent:
            return SILENT, ready.silent.code, {"not_asked": True}
        left = until - time.monotonic()
        if left < 1:
            return SILENT, "NO_ANSWER", {"not_asked": True}
        if look.killed(j.id):  # set since: his store is not asked
            raise LookAgain()
        if j.product == "store_audit" and not j.asked_again and not _may_ask(look, j):
            return _known(look, j)
        return "yes", "", look._ask(j, "audit", lambda: plug.measure(j.client, left)) or NOTHING_TO_MEASURE
    except NotYet as n:
        if n.code == SPENT and (known := _known(look, j, only_yes=True))[0] == "yes":
            return known  # he pressed often: that is no trouble of the store, nor of ours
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
        look._alert(j, REFUSED)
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


def hold_for_us(look: Worker, j: Job) -> None:
    """While a known fault of ours stands the job is held, as before the invoice: his days and the reminders stand still.
    Hourly, or when Andre says ``continue``, it is asked again, because after a fault nobody may ever press again."""
    here = _asked_here(j)
    fault = _fault_of_ours(j) or (here[-1].code if busy_too_long(here, look.now()) else None)
    if fault is None:
        return
    asked = here[-1].at or look.now()
    wait = HOUR if fault in BUSY else WAIT.get(fault, HOUR)
    if j.asked_again or look.now() - asked >= wait:
        got = _asked(look, j, IN_ALL_S)
        look._fresh(j)
        _record(look, j, *got)
        if j.asked_again:
            look.write("again", j, still=look._same_words(j))
        raise LookAgain()
    look._look_in = min(look._look_in, max((wait - (look.now() - asked)) / timedelta(minutes=1), 1.0))
    raise No(fault)


def _fault_of_ours(j: Job) -> str | None:
    said = [c for c in _asked_here(j) if _word(c) != NOT_NOW][-1:]
    if not said or _word(said[0]) != OUR_SIDE:
        return None
    return said[0].code if said[0].answer == "later" else REFUSED


class Watch:
    """While a payment page is open: are we still ready for his money? One question in ten minutes for all pages together. A fault
    is written down in each of their jobs, as if he had pressed, and the job's own look closes the page. The stores are
    not measured here. ``open`` is Finance's word of the last look, and every page that a press asks for."""

    def __init__(self) -> None:
        self.open: set[str] = set()
        self._next = 0.0  # ``counted()``
        self._found: dict[str, tuple[datetime, list[str]]] = {}

    def tick(self, worker: Worker) -> None:
        jobs = worker.book.jobs
        mine = [i for i in list(self.open) if jobs[i].state == st.PAYMENT]
        if not mine or not worker.time.sure or worker.time.counted() < self._next:
            return
        self._next = worker.time.counted() + WATCH_S
        at = worker.now()
        scan = any(jobs[i].product == "store_audit" for i in mine)
        found = are_we_ready(worker.near, "store_audit" if scan else jobs[mine[0]].product).faults
        for job_id in mine:
            store = jobs[job_id].product == "store_audit"
            if ours := [w for w in found if store or w not in SCAN_SETUP]:  # a site audit needs no scanner
                self._found[job_id] = (at, ours)
                worker.stir(job_id)

    def note(self, look: Worker, j: Job) -> None:
        """In the job's own look. An answer that a press got after the question is newer, and stands."""
        at, ours = self._found.pop(j.id, (None, []))
        if at is None or look.now() - at > AN_ANSWER_COUNTS:  # he may have been paying meanwhile: then it is asked anew
            return
        last = _asked_here(j)[-1:]
        if not (last and last[0].at and last[0].at > at and _word(last[0]) != NOT_NOW):
            _record(look, j, "later", ours[0], {"wrong": ours})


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
        return STORE_EXTRA if c.code in TOO_MANY else STORE_RIGHT
    known = c.answer == "no" or c.code in OUR_SETUP or c.code in WAIT.keys() - QUIET
    return OUR_SIDE if known else NOT_NOW


__all__ = [
    "NOT_NOW",
    "OUR_SIDE",
    "STORE_NO",
    "STORE_EXTRA",
    "STORE_RIGHT",
    "Watch",
    "cannot_run",
    "hold_for_us",
    "refused_there",
    "store_says",
    "why",
]
