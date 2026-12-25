"""The payment link (ADR 0056, "The payment link"): one link of ours per address, made by the worker and mailed on day 0, 1,
3 and 7. Its page has one button. Only a press of that button asks Finance for a payment page.

- ``step`` is the worker's part in PAYMENT: the link, and the mails with it. It makes no payment page.
- ``close_if_over``: no money is taken for an order that is over. The worker has an open page closed.
- ``PayLinks`` is the portal's part: ``look`` (is the link live? from memory, nobody is asked) and ``start`` (the button).

Whether a link is live is what the log says (``Job.pay_lives``): the newest one, in PAYMENT, not stopped or cancelled, no
money seen, the address not changed. The token is in the job's files; the log holds its SHA-256.

A press is a look of its own at the job, with the same gates and the same rule for every call that has an effect. One lock
per job lets only one look, or one press, happen at a time. Finance is asked at each press; no answer of an earlier one is
used, and the address of the payment page is never kept."""

from __future__ import annotations

import functools
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

import states as st
from at_the_button import OUR_SIDE, cannot_run, hold_for_us, refused_there, store_says
from book import Job, PayLink
from clock import ClockUnsure
from errors import BrokenLog, LookAgain, Unavailable
from links import CannotSay, token_sha
from ports import No, NotYet, Silent
from restored import act_lost
from ways_out import way

if TYPE_CHECKING:
    from rounds import Rounds
    from worker import Worker

DEADLINE = timedelta(days=14)  # of a state that waits for the client
CLOSED = ("closed", "paid", "being_paid")  # nobody can begin to pay any more; what was paid, the status says
ASK_AGAIN = timedelta(hours=1)  # after a refusal to close
NO_PAGE_FOR = timedelta(hours=1)  # a client pressed and got no page: then Andre hears of it
REMIND = (1, 3, 7)  # days in PAYMENT, after the first mail
PRESS_WAITS = 20.0  # seconds, for a look or another press at the same job
LOOK_WAITS = 5.0  # the other way round; then the worker comes back in a minute
AFTER_PAYMENT = (st.AUDIT, st.DOCUMENT, st.RELEASE, st.DELIVERY, st.DELIVERED)

# what the portal is told. "not_now" is never "ended": the link may still be good
PAGE, RECEIVED, ON_ITS_WAY, PART, DISPUTED = "page", "received", "on_its_way", "part", "disputed"
ENDED, UNKNOWN, NOT_NOW, LIVE = "ended", "unknown", "not_now", "live"
Word = Literal[
    "page", "received", "on_its_way", "part", "disputed", "ended", "unknown", "not_now", "live", "store_no", "store_right",
    "store_extra", "our_side",
]
MONEY: dict[str, Word] = {"here": RECEIVED, "extra": RECEIVED, "part": PART, "disputed": DISPUTED}  # Finance's state


# ---- the worker's part
def alone(look: Callable[..., bool]) -> Callable[..., bool]:
    """Around the worker's look: never beside a press at the same job."""

    @functools.wraps(look)
    def one_at_a_time(self: Worker, job_id: str) -> bool:
        lock = self.book.lock_of(job_id)
        if not lock.acquire(timeout=0 if self.lane == "quick" else LOOK_WAITS):
            if self.lane == "quick":  # a press or a long question has it: at the next round, in seconds
                return False
            self.next_look[job_id] = self.time.counted() + 60
            return False
        try:
            return look(self, job_id)
        finally:
            lock.release()

    return one_at_a_time


def step(look: Worker, j: Job, s: dict) -> None:
    """The invoice is issued and no money is in sight: the client needs a link that works, and to hear of it."""
    last = _pages(j)[-1:]
    if last and last[0].answer == "no":  # Finance refused at the last press: that stands until Andre says continue
        look._again_or(j, No(last[0].code))
    if last and last[0].answer is None and last[0].at and look.now() - last[0].at >= NO_PAGE_FOR:
        look._alert(j, "PAYMENT_PAGE_NOT_GIVEN")
    elif j.turned_away and look.now() - j.turned_away >= NO_PAGE_FOR:
        look._alert(j, "PAYMENT_PAGE_NOT_GIVEN")
    look._look_in = min(look._look_in, max((DEADLINE - look._age(j)) / timedelta(minutes=1), 1.0))
    look.watch.note(look, j)
    clear_no = refused_there(look, j)
    if cannot_run(j):  # a page whose closing got no answer at the press closes now
        s = close_if_over(look, j, refused=True)
    if _money_word(s) is not None:
        return
    hold_for_us(look, j)
    if clear_no:  # nobody asks him for money
        return
    if j.pay is None or j.pay.address != j.addresses:
        if j.pay and s["page"] == "open":  # it shows the client's name and price, and its link went to a wrong address
            look._alert(j, "ADDRESS_NEEDS_NEW_PAGE")
            _finance(look, j, f"replace{j.addresses}", look.near.finance.replace)
        token = look.links.mint()
        link = {
            "token_sha256": token_sha(token),
            "request": look._save(j, {"token": token}),
            "address": j.addresses,
            "day": look._age(j).days,
        }
        look.write("pay_link", j, still=look._same_words(j), **link)
    if not _sent(j, 0):
        _mail(look, j, 0, "payment_page")
        return
    due = [d for d in REMIND if d > j.pay.day and look._age(j) >= timedelta(days=d)]
    if due and not _sent(j, due[-1]):
        try:
            _mail(look, j, due[-1], "reminder_payment")
        except No:
            look._alert(j, "REMINDER_NOT_SENT")


def _mail(look: Worker, j: Job, day: int, kind: str) -> None:
    def still_live(body: dict) -> None:
        if not (j.pay_lives and j.pay.token_sha256 == token_sha(body["token"])):
            raise LookAgain()

    look._mail(j, f"pay{day}", kind, still_live, token=look._saved(j, j.pay.request)["token"])


def _sent(j: Job, day: int) -> bool:
    """To the present address, in any try: ``continue`` sends nobody the same mail again."""
    name = f":mail-pay{day}" + (f"-to{j.addresses}" if j.addresses else "")
    return any(k.startswith(st.PAYMENT) and k.endswith(name) and c.answer == "yes" for k, c in list(j.calls.items()))


def close_if_over(look: Worker, j: Job, *, refused: bool = False) -> dict:
    """Finance's status, after a page that is open was closed because the order is over or may not go on: under the kill
    switch, refused by Compliance (``refused``), on the way to an end or at one. A stop, a cancel and the deadline bring
    the job to CLOSING in the same round, so what is paid in between goes back. Whether a page is open is Finance's word
    of this look. No answer to the close is no answer: the same question again. The status is then asked once more, because
    he may have paid in the last moment."""
    s = look._status(j)
    if s["status"] == "void" and not j.invoice_void:
        look.write("invoice_void", j)
    over = refused or j.ended or j.state in (st.CLOSING, st.REFUND_DUE) or look.killed(j.id)
    if s["page"] != "open" or not over:
        return s
    asked = [c for k, c in list(j.calls.items()) if k.startswith(j.key("close"))]
    if asked and asked[-1].answer == "no" and (asked[-1].at is None or look.now() - asked[-1].at < ASK_AGAIN):
        look._alert(j, "PAGE_NOT_CLOSED")
        return s
    name = f"close{sum(c.answer is not None for c in asked)}"  # one that was not answered is asked again as it was
    try:
        look._call(j, name, "finance", lambda _: _closed(look, f"{j.id}:{j.key(name)}", j), lambda a: {"pages": a})
    except No:
        look._alert(j, "PAGE_NOT_CLOSED")
        return s
    look._status_now = None
    return look._status(j)


def _closed(look: Worker, rid: str, j: Job) -> str:
    answer = look.near.finance.close_pages(rid, j.invoice)
    word = answer.get("pages") if isinstance(answer, dict) else None
    if word not in CLOSED:
        raise Silent("UNREADABLE")
    return word


def before_the_looks(worker: Worker) -> None:
    """At each tick. A kill switch that was set or set back brings the look at once: it tells nobody by itself."""
    write_openings(worker)
    write_presses(worker)
    if worker.lane is None:  # otherwise a lane of its own asks, so that no store read keeps it waiting
        worker.watch.tick(worker)
    jobs = [j.id for j in list(worker.book.jobs.values()) if j.state == st.PAYMENT]
    now = {job_id for job_id in jobs if worker.killed(job_id)}
    for job_id in now ^ worker.pay_killed:
        worker.stir(job_id)
    worker.pay_killed = now


def left(j: Job) -> dict:
    """What an order that is over leaves to do for a person, and for whom, as far as the last look saw."""
    if not j.invoice or j.invoice_void or j.money_seen or j.state not in (st.CLOSING, st.CLOSED_UNPAID, st.CLOSED_BY_ANDRE):
        return {}
    w = way("INVOICE_STAYS_ISSUED")
    return {"INVOICE_STAYS_ISSUED": {"who": w.who, "needs": w.needs}}


def write_presses(worker: Worker) -> None:
    """The first press that got no page, and the first that got one again (red team, BLK-3): whatever page he had before."""
    for job_id, away in list(worker.turned_away.items()):
        j = worker.book.jobs[job_id]
        if j.state == st.PAYMENT and away != (j.turned_away is not None):
            try:
                worker.write("turned_away" if away else "page_again", j)
            except Unavailable:
                return
            worker.stir(job_id)
        if worker.turned_away.get(job_id) is away:
            worker.turned_away.pop(job_id)


def write_openings(worker: Worker) -> None:
    for job_id in list(worker.pay_opened):
        j = worker.book.jobs[job_id]
        try:
            worker.write("pay_opened", j, still=lambda job=j: bool(job.pay) and not job.pay.opened)
        except LookAgain:
            pass  # recorded already
        except Unavailable:
            return
        worker.pay_opened.discard(job_id)


def seen(j: Job) -> dict:
    """What Andre's screen shows."""
    made = [k for k, c in list(j.calls.items()) if k.startswith(st.PAYMENT) and ":page" in k and c.answer == "yes"]
    return {"link_sent": _sent(j, 0), "opened": bool(j.pay and j.pay.opened), "page_started": bool(made)}


# ---- Finance's payment page
def _pages(j: Job) -> list:
    return [c for k, c in list(j.calls.items()) if k.startswith(j.key("page"))]


def _finance(look: Worker, j: Job, name: str, ask: Callable[[str, str], Any]) -> str | None:
    """Intended, asked, answered: like every call with an effect. Returns the page's address when it was asked now."""
    got: list[str] = []

    def call(_: Any) -> None:
        got.append(_url(ask(f"{j.id}:{j.key(name)}", j.invoice)))

    look._call(j, name, "finance", call, lambda _: {})
    return got[0] if got else None


def _url(answer: Any) -> str:
    url = answer.get("url") if isinstance(answer, dict) else None
    if not isinstance(url, str) or not url:
        raise Silent("UNREADABLE")
    return url


def _page(look: Worker, j: Job, s: dict) -> str:
    """The one page. Its number goes up only when Finance says that the page before has ended; until then the same request
    is repeated, and Finance hands back the page that is open. A refusal stands until Andre says continue (``_call``)."""
    pages = _pages(j)
    n = max(len(pages) - 1, 0)
    if pages and pages[-1].answer == "yes" and s["page"] == "ended":
        n += 1
    name = f"page{n}"
    url = _finance(look, j, name, look.near.finance.page)
    if url is None:  # it was answered before: the record stands, and the page of now is asked for
        rid = f"{j.id}:{j.key(name)}"
        try:
            url = _url(look._ask(j, "finance", lambda: look.near.finance.page(rid, j.invoice)))
        except No as n_:
            look._answer(j, j.key(name), "no", n_.code)
            raise
    return url


def _money_word(s: dict) -> Word | None:
    """What a client with money on this invoice is told; None: there is none."""
    whole = s["state"] in ("here", "extra")  # then a second payment may be on its way beside it
    if not whole and (s["page"] == "being_paid" or s["state"] == "on_its_way"):
        return ON_ITS_WAY
    return MONEY.get(s["state"])


# ---- the portal's part
class PayLinks:
    def __init__(self, worker: Worker, fresh: Callable[[], Worker]):
        """``fresh`` gives a worker for one press: it shares the log and the neighbours, not what the other one found."""
        self._worker, self._fresh = worker, fresh
        self.gate: Rounds | None = None  # ``rounds.py``: at rest for the backup no press begins
        self._journal, self._book, self._links = worker.journal, worker.book, worker.links

    def _find(self, token: str) -> tuple[Job, PayLink] | None:
        """The job of a token, and the link when it is the newest one of the job. Under the journal's lock."""
        if self._journal.broken or not self._journal.checked:
            raise CannotSay("the log is not checked")
        if not self._links.made_here(token):
            return None
        found = self._book.pay_tokens.get(token_sha(token))
        return None if found is None else (self._book.jobs[found[0]], found[1])

    def look(self, token: str, *, count: bool = True) -> Word:
        """For the page with the button. No neighbour is asked, however often this is called."""
        try:
            with self._journal.lock:
                found = self._find(token)
                if found is None:
                    return UNKNOWN
                j, link = found
                if j.pay is not link or not j.pay_lives:
                    return ENDED
                if count and not link.opened:
                    self._worker.pay_opened.add(j.id)
                return LIVE
        except CannotSay:
            return NOT_NOW

    def start(self, token: str) -> tuple[Word, str | None]:
        """The button. A page's address comes only with ``PAGE``."""
        if self.gate is None:
            return self._start(token)
        if not self.gate.enter():
            return NOT_NOW, None
        try:
            return self._start(token)
        finally:
            self.gate.leave()

    def _start(self, token: str) -> tuple[Word, str | None]:
        try:
            with self._journal.lock:
                found = self._find(token)
        except CannotSay:
            return NOT_NOW, None
        if found is None:
            return UNKNOWN, None
        j, link = found
        lock = self._book.lock_of(j.id)
        if not lock.acquire(timeout=PRESS_WAITS):
            self._worker.turned_away[j.id] = True
            return NOT_NOW, None
        try:
            for _ in range(3):  # a word of Andre's or the client's came in between: from the start
                try:
                    word, url = self._press(self._fresh(), j, link)
                except LookAgain:
                    continue
                if word != ENDED and j.state == st.PAYMENT:
                    self._worker.stir(j.id)  # money is on its way, or soon may be: looks are frequent for some hours
                return word, url
        except No:
            self._worker.stir(j.id)  # the worker holds the job and tells Andre
        except (NotYet, Silent, ClockUnsure, Unavailable, BrokenLog):
            self._worker.turned_away[j.id] = True
        except Exception:
            self._worker.turned_away[j.id] = True
            raise
        finally:
            lock.release()
        return NOT_NOW, None

    def _press(self, look: Worker, j: Job, link: PayLink) -> tuple[Word, str | None]:
        self._journal.settle()
        look.store_asked = self._worker.store_asked
        look._words = j.words  # before anything is read: whatever comes in from here on is noticed
        if j.pay is not link or link.address != j.addresses or j.stopped or j.state not in (st.PAYMENT, *AFTER_PAYMENT):
            return ENDED, None
        killed = look.killed(j.id)
        may, silent = (False, None) if killed else self._allowed(look, j)
        s = look._status(j)
        if (money := _money_word(s)) is not None:
            return money, None
        if not j.pay_lives:  # cancelled, or money was seen once: also when it has gone back since
            return ENDED, None
        if act_lost(look.book.lost, j):  # he may have stopped it before the disk was lost: Andre says so first
            return NOT_NOW, None
        clean = s["state"] == "none" and s["dispute"] == "none" and not s["held"] and s["status"] == "issued"
        if not clean or look._too_late(j):
            return NOT_NOW, None
        if not may:
            if silent:
                raise silent
            if killed or not look._ours:
                return NOT_NOW, None
            return _money_word(close_if_over(look, j, refused=True)) or OUR_SIDE, None  # a rule of ours is over
        said = store_says(look, j)
        if said is not None:  # no page; one that is open from an earlier press goes when the store is refused
            s = close_if_over(look, j, refused=cannot_run(j))
            return _money_word(s) or said, None  # he may have paid on it in the last moment
        if look.killed(j.id) or look._too_late(j):  # measuring takes up to twenty seconds
            return NOT_NOW, None
        self._worker.watch.open.add(j.id)  # also when the answer gets lost
        url = _page(look, j, s)
        look._fresh(j)
        self._worker.turned_away[j.id] = False
        if look.killed(j.id) or look._too_late(j):  # meanwhile: the worker closes the page
            return NOT_NOW, None
        return PAGE, url

    @staticmethod
    def _allowed(look: Worker, j: Job) -> tuple[bool, Silent | None]:
        """He may have paid: Finance is asked all the same, and no page is made."""
        try:
            return look._allowed(j), None
        except No:
            return False, None
        except Silent as s:
            return False, s


__all__ = ["PayLinks", "alone", "seen", "step", "write_openings"]
