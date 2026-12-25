"""One look at one job: ask the gates, make at most one move (design sections 1, 3, 4 and 5).

``look`` finds events in the order of ``states.EVENTS`` and does what ``states.outcome`` says. Three things hold
everywhere:
- the intent of every outside call that has an effect is committed before the call (``_call``); a call without an
answer is made again with the same key and the same saved bytes;
- the gates are read in the SAME look, before the effect. Nothing decided earlier is trusted instead;
- a word of Andre or of the client that comes in during a look stops the next effect and the next move (``_fresh``).
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Callable, Iterator

import at_the_button
import before_money
import money_line
import order_number
import our_rules
import pay_link
import report_page
import restored
import states as st
import stop_switch
from book import Book, Call, Job
from causes import EVENTS, OF_THE_MONEY, ONCE
from clock import ClockUnsure, iso, parse_iso
from errors import AuditError, BrokenLog, LookAgain, Unavailable
from journal import Journal
from ledger import canonical, sha
from links import CannotSay, ReportLinks, token_sha
from net_detection import WAIT
from ports import Neighbours, NewTry, No, NotAskedAgain, NotYet, Silent
from settings import Settings

DEADLINE = pay_link.DEADLINE
SOW_OF = {"store_audit": "sow_revenue_recovery", "site_audit": "sow_seo_audit"}
LINE_OF = {"store_audit": "revenue_recovery_services", "site_audit": "seo_audit_services"}
RETRY = (1, 5, 15, 60)  # minutes; then hourly
WITH_INVOICE = (st.PAYMENT, st.AUDIT, st.DOCUMENT, st.RELEASE, st.DELIVERY, st.DELIVERED, st.CLOSING, st.REFUND_DUE)
ASKS_ALLOW = (st.ACCESS, st.INVOICE, st.PAYMENT, st.AUDIT, st.DOCUMENT, st.RELEASE, st.DELIVERY, st.REFUND_DUE)
LATE_AFTER = timedelta(days=7)  # from the payment: then the client hears once that it takes longer
OUR_SETUP = frozenset({"CONNECTIONS_NOT_CONFIGURED", "AUDIT_CHECKS_OFF"}) | before_money.FAULTS
BY_NAME = (
    OUR_SETUP | WAIT.keys() | {our_rules.IS_OVER, at_the_button.REFUSED} | at_the_button.BUSY
)  # a hold for one of these is told by it
A_YES_IS_FRESH = timedelta(minutes=10)  # an older "the store can be read" is asked for again before the invoice
# what only the client can do about his store before the invoice: he is reminded as for a store that is not connected
CLIENTS_PART = frozenset(
    {
        "NOT_CONNECTED",
        "STORE_AUTH_REFUSED",
        "STORE_SCOPE_MISSING",
        "PAYMENT_METHODS_REFUSED",
        "STORE_TOKEN_HAS_WRITE_SCOPE",
        "STORE_TOKEN_EXCESS_SCOPE",
        "STORE_SHOP_UNAVAILABLE",
    }
)
# what he reads when it is so after he paid: only he can end that wait
ASK_CLIENT = {
    "NOT_CONNECTED": "access_gone",
    "STORE_AUTH_REFUSED": "access_gone",
    "STORE_SCOPE_MISSING": "access_too_little",
    "PAYMENT_METHODS_REFUSED": "access_too_little",
    "STORE_TOKEN_HAS_WRITE_SCOPE": "access_too_much",
    "STORE_TOKEN_EXCESS_SCOPE": "access_too_much",
    "STORE_SHOP_UNAVAILABLE": "shop_is_closed",
}
ASK_AFTER = (1, 3, 7, 14, 30)  # days
READ_JUST_NOW = 5.0  # seconds: a status of the look right before a message is that message's status
REMIND = {st.CONTRACT: (3, 7), st.ACCESS: (1, 3, 7), st.INVOICE: (1, 3, 7)}  # INVOICE: only when a right is gone
PAID_FOR = (st.AUDIT, st.DOCUMENT, st.RELEASE, st.DELIVERY)  # these go on only while Finance says yes
# found at a gate, not in the step: these holds end before the step begins
FROM_GATES = ("MONEY_UNCLEAR", "INVOICE_CHANGED", "ACCEPTANCE_GONE", "ACCEPTANCE_CHANGED")
QUESTION = timedelta(hours=1)  # a new question to Compliance at most this often
QUESTION_REPEATS = timedelta(minutes=15)  # Compliance knows a request id for so long
RUNS_A_DAY = 3  # answers that came and could not be used; silence is not one of them
# an audit's answer that is there and is no result. Every other word of ``Silent`` means that somebody did not answer
UNUSABLE = frozenset({"ANOTHER_SNAPSHOT", "LATE_ANSWER", "REFUSED", "TOO_LONG", "UNREADABLE", "INTERRUPTED"})
SERVICES = frozenset({"detection", "orchestrator"})  # both are "audit" here, and Andre hears which of them it is
BACK = "PROVIDER_IS_BACK"
LOOK_FAILS, FAILS = "LOOK_FAILS", 3  # an error that nobody expected, in so many looks of one order one after the other
# Two lanes in the running service (``desk.lanes``): what protects money never waits behind a store read. In these states the
# next step is a long question; the quick lane goes there only for a word of Andre's or the client's, or the switch
LONG_STATES = (st.ACCESS, st.INVOICE, st.AUDIT, st.DOCUMENT)
LONG_QUESTIONS = ("audit", "portal")
QUICK, LONG = "quick", "long"
FEW = 2  # paid stores that are read at the same time, one step each in turn: more, and none of them comes to its end
NOT_FINISHED, NOT_YET_HIS_TURN = "STORE_READ_NOT_FINISHED", "EARLIER_READS_FIRST"
QUEUE_IS_LONG, A_READ_SHOULD_END = "AUDIT_QUEUE_IS_LONG", timedelta(days=1)  # Andre hears before that it will not
BUSY = at_the_button.BUSY  # "wait your turn": for an hour nobody hears of it, then it is told like a silence
TOLD_AFTER = timedelta(hours=1)  # a silence, and a "busy" without an end
WAITS_A_DAY = 300  # questions that were put off: a read that never ends comes to Andre
NOTHING_LANDS = 90 * 60  # seconds: the ledger is heard hourly
PROOF = 24 * 3600  # seconds: while a job is at work, one record a day shows that a record can land
# how often a job is looked at, by the time since something happened in it: hours -> minutes to the next look
PACE = ((3, 10.0), (24, 60.0))
SELDOM, DAILY = 360.0, 1440.0
STIRS = ("moved", "money", "money_seen", "link_published")
WORKER_STANDS = 10 * 60  # longer than the longest single look
DRAFT_ON_ITS_WAY = timedelta(hours=1)  # a call whose answer was lost may still arrive there
DOC_REF = ("doc_id", "version", "doc_sha256", "acceptance_id")
MAIL_KEY_LIFE = timedelta(hours=23)

Found = tuple[str, str]


sow_number = order_number.of


class Worker:
    def __init__(
        self,
        journal: Journal,
        book: Book,
        near: Neighbours,
        links: ReportLinks,
        killed: Callable[[str], bool] = lambda job: False,
        settings: Settings = Settings(),
    ):
        self.journal, self.book, self.near, self.killed = journal, book, near, killed
        self.time, self.links, self.set = journal.time, links, settings
        self._tidied: float | None = None
        self.started = self.moved = self.time.counted()  # ``moved``: when the last look, or round, came to its end
        self.busy = False
        self._quiet: dict[str, str] = {}  # neighbours that gave no answer in this round, and the name of the service
        self._ours = False  # the last refusal of Compliance is about our own rules, not about a client
        self.refused: dict[str, int] = {}  # orders refused since the last record, by reason
        self.pay_opened: set[str] = set()  # jobs whose payment link was opened for the first time: not in the log yet
        self.turned_away: dict[str, bool] = {}  # a press without a page (True), or with one again: not in the log yet
        self._no_record: dict[str, tuple[str, float]] = {}  # "last": why the last record could not land, and when
        self.lane: str | None = None  # None: one thread does everything, one thing after the other
        self.lanes: list[Worker] = []
        self.long_due: dict[str, tuple[int, bool]] = {}  # job -> its words and switch when it was left to the long lane
        self.first: set[str] = set()  # jobs in which something happened: looked at before the others
        self.pay_killed: set[str] = set()  # jobs in PAYMENT under the kill switch at the last tick
        self.watch = at_the_button.Watch()
        self.store_asked: dict[str, list[datetime]] = {}  # job -> questions about its store that are in no record
        self._strange: dict[str, float] = {}  # a folder no job knows -> when it was first seen
        self.next_look: dict[str, float] = {}  # ``counted()`` seconds, not a time of day
        self._misses: dict[str, int] = {}
        self._failed: dict[str, int] = {}  # job -> how many looks in a row ended in such an error
        self.errors: dict[str, str] = {}  # job -> the class name of an error nobody expected
        self._words, self._answers, self._status_now = 0, [], None
        self._found: list[str] = []
        self._stirred: dict[str, float] = {}  # ``counted()`` of the last thing that happened in a job
        self._own_link: dict[str, str] = {}  # job -> the token hash of the link this process published in one go
        self._refused_at: float | None = None
        self.leaves: Callable[[], bool] = lambda: False  # it shall come to rest: no further look in this round
        self._asked_access = False
        self._cut = False  # this look did not come to its end, so what it did not find may still be there
        self._read: dict[str, tuple[float, dict | None, bool | None]] = {}  # job -> when, the status, Compliance's word
        self.waits: dict[str, list[str]] = {}  # job -> what the last look found missing; for the view only

    def for_lane(self, lane: str) -> Worker:
        """Another worker over the same log and the same memory, with a look of its own."""
        other = Worker(self.journal, self.book, self.near, self.links, self.killed, self.set)
        for name in SHARED:
            setattr(other, name, getattr(self, name))
        other.leaves = lambda: self.leaves()
        other.lane = lane
        self.lanes.append(other)
        return other

    # ---- time, records
    def now(self) -> datetime:
        """Raises ClockUnsure: whoever needs a time then waits."""
        return self.time.now()

    def write(self, kind: str, j: Job, *, still: Callable[[], bool] | None = None, **data: Any) -> None:
        self.journal.commit(kind, {"job": j.id, **data}, still)
        if kind in STIRS:
            self._stirred[j.id] = self.time.counted()

    def stir(self, job_id: str) -> None:
        """Something is expected to happen: look now, and often for the next hours."""
        self._stirred[job_id] = self.time.counted()
        self.first.add(job_id)
        self.long_due.pop(job_id, None)
        self.next_look.pop(job_id, None)

    def _pace(self, j: Job) -> float:
        """Minutes to the next look. A word, a tap or an event is never made to wait for it (``stir``). After the
        delivery and after an end once a day: nothing goes out any more, and each look costs Finance a question."""
        if not self.time.sure or j.since is None:  # None: it came here while the time was not sure
            return DAILY if j.ended else 10.0
        now = self.now()
        if j.ended or j.state == st.DELIVERED:
            money = j.money_moved or j.since
            days = [(j.kept_since or j.since) + self.set.keep, money + self.set.warn, money + self.set.last]
            days += [j.link.expires_at] if j.link_lives else []
            return min([DAILY, *(max(1.0, (day - now) / timedelta(minutes=1)) for day in days if day > now)])
        quiet = _since(now, j.since).total_seconds()
        if j.id in self._stirred:
            quiet = min(quiet, self.time.counted() - self._stirred[j.id])
        return next((minutes for hours, minutes in PACE if quiet < hours * 3600), SELDOM)

    def _same_words(self, j: Job) -> Callable[[], bool]:
        return lambda: j.words == self._words

    def _fresh(self, j: Job) -> None:
        self.journal.settle()  # a word that is on the disk and not yet on the ledger counts too
        if j.words != self._words:
            raise LookAgain()

    def _later(self, job_id: str, minutes: float) -> None:
        """The next look. A word that came in during this one is not made to wait for it."""
        with self.journal.lock:
            if self.book.jobs[job_id].words == self._words:
                self.next_look[job_id] = self.time.counted() + minutes * 60
            else:
                self.next_look.pop(job_id, None)

    def _alert(self, j: Job, why: str, of: str | None = None) -> None:
        """A record, owed to Andre: when the cause comes, and when it comes back. The log says whether it stands
        (``Job.stands``), so a restart forgets nothing. ``of``: which thing it is about; another one is
        another cause. No date
        decides."""
        self._found.append(why)
        if why == our_rules.IS_OVER:  # told once for all orders, from its own record
            return
        of = self._about(j, why) if of is None else of
        if j.stands.get(why) != of:
            self.write("alert", j, code=why, day=self.now().date().isoformat(), of=of)

    @staticmethod
    def _about(j: Job, why: str) -> str:
        if why == "REPORT_NEEDS_ANDRE":
            return (j.report_sha or "")[:16]
        if why == "MONEY_MOVED_AFTER_THE_END":
            return str(j.finding)
        if why == BACK:
            return str(j.silences)
        return str(j.money_no) if why in OF_THE_MONEY else ""

    def _clear(self, j: Job) -> None:
        """After a look that came to its end: what it did not find is over, and is a new cause when it comes again."""
        gone = [c for c in j.stands if c not in self._found and c not in ONCE]
        if "ACCESS_IS_TO_BE_REMOVED" in gone and not self._asked_access:  # it is not asked at each look
            gone.remove("ACCESS_IS_TO_BE_REMOVED")
        if gone and not self._cut:
            self.write("cleared", j, codes=gone)

    def _hold(self, j: Job, why: str, detail: str) -> None:
        if (j.hold, j.hold_detail) != (why, detail):
            self.write("held", j, code=why, detail=detail)
        self._alert(j, detail if detail in BY_NAME else why)  # each fault of ours by its name, so each one once

    def _move(self, j: Job, to: str, event: str, why: str) -> None:
        with self.journal.lock:
            self._fresh(j)
            step = {"n": j.n + 1, "from": j.state, "to": to, "event": event, "why": why, "proof": sha(self._answers)}
            told = self.time.sure and self._silence_was_told(j)
            self.write("moved", j, still=self._same_words(j), **step)
            if told:  # the move ends the silence; he heard of it, so he hears that it is over
                self._alert(j, BACK)

    # ---- one look
    @pay_link.alone
    def look(self, job_id: str) -> bool:
        """True when it should be looked at again at once."""
        self.journal.settle()
        j = self.book.jobs[job_id]
        self._words, self._answers, self._status_now, self._found = j.words, [], None, []
        self._look_in = DAILY  # minutes: a shorter wait than the pace says
        self._cut = self._asked_access = False
        self.first.discard(job_id)
        again = False
        try:
            if self.time.sure:
                again = self._after_end(j) if j.ended else self._judge(j)
            else:
                again = self._without_time(j)
        except LookAgain:
            self.next_look.pop(j.id, None)
            return True
        except _ForTheLongLane:
            self.long_due[j.id] = (j.words, self.killed(j.id))
            return False
        except ClockUnsure:
            self._found.append("CLOCK_UNSURE")
        except NotAskedAgain as s:
            self.waits[j.id] = [s.args[1]]
            self._later(j.id, 1)
            return j.id not in self.next_look
        except Silent as s:
            self._nobody_answers(j, s)
            self.waits[j.id] = [j.silent or "UNKNOWN"]
            return j.id not in self.next_look  # a word came in during the call: look again at once
        self.waits[j.id] = list(dict.fromkeys(self._found))
        if j.silent and not again and self.time.sure:
            self._heard(j)
        self._misses.pop(j.id, None)
        if again:
            self.next_look.pop(j.id, None)
            return True
        if self.time.sure:
            self._clear(j)
        pace = 1.0 if "CLOCK_UNSURE" in self._found and not j.ended else self._pace(j)
        self._later(j.id, min(max(pace, 60.0) if j.hold else pace, self._look_in))
        return j.id not in self.next_look

    def _without_time(self, j: Job) -> bool:
        """No sure time: nothing ends, closes, goes live or goes out. Andre's stop needs no time, so it is done;
        everything else waits and goes on by itself."""
        self._found.append("CLOCK_UNSURE")
        if j.ended:
            return False
        if j.act and j.act.what in ("stop", "close"):
            paid = st.EV_STOP_PAID if self._paid(j) else st.EV_STOP
            event = st.EV_CLOSE if j.act.what == "close" else paid
            o = st.outcome(j.state, event)
            if isinstance(o, st.Move):
                self._move(j, o.to, event, j.act.reason)
                return True
        return False

    def _end_old_link(self, j: Job) -> None:
        """A link whose time is over ends by a record: until then the portal says "not now", never "ended". And a link
        whose line was set aside and completed by a later round, or by the next start, went live on gates asked long
        ago. If its message was never begun, nobody has it: it ends, and a new look asks anew."""
        if j.link_lives and self.now() >= j.link.expires_at:
            self.write("link_ended", j, why="EXPIRED")
        if not j.link_lives or self._own_link.get(j.id) == j.link.token_sha256:
            return
        mail = f":mail-report{j.links}"
        if not any(k.endswith(mail) or mail + "-to" in k for k in j.calls):
            self.write("link_ended", j, why="LATE")

    def _judge(self, j: Job) -> bool:
        self._end_old_link(j)
        with self.journal.lock:  # a correction of the address taken before the day is still carried out after it
            over = j.state == st.DELIVERED and self.keeping_is_over(j) and not j.send_again
        if over:
            self._delete_what_is_over(j)  # before anybody is asked: a silent Finance does not keep a client's address
            if j.wiped:
                self._move(j, st.DONE, st.EV_YES, "LAST_DAY")
                return True
        for event, why in self._events(j):
            o = st.outcome(j.state, event)
            if isinstance(o, st.Move):
                if event in st.MONEY_EVENTS:
                    self._alert(j, why)
                self._move(j, o.to, event, why)
                return True
            if isinstance(o, st.Hold):
                self._cut = True
                self._hold(j, o.code, why)
                break
            if isinstance(o, st.Stay) and o.alert:
                self._alert(j, why)
        else:
            if j.hold:
                self.write("lifted", j)
            elif j.id in self.book.lost.doubt:  # nothing was due that may have been done before the restore
                self.write("doubt_over", j)
        return False

    def _nobody_answers(self, j: Job, s: Silent) -> None:
        who = s.args[1] if len(s.args) > 1 else "UNKNOWN"
        if j.silent != who:
            self.write("silent", j, who=who, code=s.code)
        for_ = _since(self.now(), j.silent_since) if self.time.sure else timedelta(0)
        if for_ >= timedelta(hours=24) and not j.ended:
            o = st.outcome(j.state, st.EV_SILENT)
            assert isinstance(o, st.Hold)
            self._hold(j, o.code, who)
        elif for_ >= TOLD_AFTER:
            self._alert(j, "PROVIDER_SILENT")
        k = self._misses[j.id] = self._misses.get(j.id, 0) + 1
        self._later(j.id, RETRY[min(k, len(RETRY)) - 1])

    def _silence_was_told(self, j: Job) -> bool:
        long = j.silent_since is not None and _since(self.now(), j.silent_since) >= TOLD_AFTER
        return long and "PROVIDER_SILENT" in j.alerts

    def _heard(self, j: Job) -> None:
        told = self._silence_was_told(j)
        self.write("heard", j)
        if told:  # he heard of the silence, so he hears of its end
            self._alert(j, BACK)
        if j.hold == "PROVIDER_SILENT":
            self.write("lifted", j)

    def _ask(self, j: Job, who: str, fn: Callable[[], Any], ends_silence: bool = True) -> Any:
        """``ends_silence=False``: an answer to this question does not mean that the one before it is answered."""
        if self.lane == QUICK and who in LONG_QUESTIONS:
            raise _ForTheLongLane()
        if who in self._quiet:
            raise _named(NotAskedAgain(), self._quiet[who])
        try:
            out = fn()
        except Silent as s:
            s = _named(s, who)
            if self.busy and s.code == "NO_ANSWER" and who not in ("files", "links"):
                self._quiet[who] = s.args[1]
            raise s from None
        except (No, NotYet, NewTry):
            if j.hold == "PROVIDER_SILENT" and _same(j.silent, who):
                self._heard(j)
            raise
        if ends_silence and j.hold == "PROVIDER_SILENT" and _same(j.silent, who):
            self._heard(j)
        return out

    # ---- what there is to find, in the order it is judged
    def _events(self, j: Job) -> Iterator[Found]:
        if j.act and j.act.what in ("stop", "reject", "close"):
            if j.act.what != "stop":
                yield (st.EV_REJECT if j.act.what == "reject" else st.EV_CLOSE), j.act.reason
            else:
                yield (st.EV_STOP_PAID if self._paid(j) else st.EV_STOP), j.act.reason
        if j.send_again:
            yield st.EV_ADDRESS, "NEW_ADDRESS"
        if j.state in WITH_INVOICE and j.invoice:
            try:
                yield from self._money_events(j, pay_link.close_if_over(self, j))
            except No as n:
                yield st.EV_CANNOT, n.code
                return
        if j.cancelled:
            late = self._paid(j) and not (j.cancelled_first and j.state in (st.PAYMENT, st.CLOSING))
            yield (st.EV_CANCEL_PAID if late else st.EV_CANCEL), "CLIENT_CANCELS"
        if self.killed(j.id):
            yield st.EV_KILLED, "KILL_SWITCH"
        if j.state in ASKS_ALLOW:
            try:
                allowed = self._allowed(j)
            except No as n:
                allowed, why = False, n.code
            else:
                why = self._refusal("NOT_ALLOWED")
            if not allowed:
                if j.state == st.PAYMENT:
                    pay_link.close_if_over(self, j, refused=True)
                yield st.EV_NOT_ALLOWED, why
            if j.state == st.REFUND_DUE:
                self._advise_refund(j, allowed)
                return
        if j.state == st.DELIVERY:
            try:
                self._acceptance_stands(j)
            except No as n:
                yield st.EV_CANNOT, n.code
                return
        gone = restored.act_lost(self.book.lost, j)
        if gone:
            if j.asked_again:
                self._again_or(j, No(gone))
            if j.state == st.PAYMENT:  # nobody pays for an order that was perhaps stopped
                pay_link.close_if_over(self, j, refused=True)
            yield st.EV_CANNOT, gone
        if self._too_late(j):
            yield st.EV_DEADLINE, "DEADLINE"
        self._lift_before_step(j)
        self._notice(j)
        try:
            found = getattr(self, "_step_" + j.state.lower())(j)
        except No as n:
            found = (st.EV_CANNOT, n.code)
        except NotYet as n:
            found = None
            if n.alert:
                self._alert(j, n.code)
        if found:
            yield found

    def _advise_refund(self, j: Job, allowed: bool) -> None:
        """By the same word as the sentence that Andre reads. The client hears it then too: his audit is
        stopped, and his
        payment goes back."""
        due = money_line.code(self._status(j), over=True, allowed=allowed) in money_line.REFUNDS
        self._alert(j, "REFUND_IS_DUE" if due else "NO_REFUND_NOW")
        if not due:
            return
        try:
            self._mail(j, "stopped", "audit_is_stopped")
        except No:
            self._alert(j, "STOP_NOT_SENT")
        except Silent:
            self._found.append("NOTICE_WAITS")

    def money_now(self, j: Job) -> str:
        """The word of ``money_line`` for a message that goes out now. Finance is asked for it, unless a look has just
        done so; Compliance too, where a refund could be due."""
        if not j.invoice:
            asked = any(_is_draft(k) and (c.answer is None or c.facts.get("unsure")) for k, c in list(j.calls.items()))
            return "INVOICE_IN_DOUBT" if asked else "NO_INVOICE"
        at, s, allowed = self._read.get(j.id, (None, None, None))
        if at is None or self.time.counted() - at > READ_JUST_NOW:
            allowed = None
            try:
                s = _status_form(self.near.finance.status(j.invoice))
            except (No, Silent):
                s = None
        if s and (s["invoice_id"], s["client_id"], s["content_sha256"]) != (j.invoice, j.client, j.invoice_sha):
            return "UNCLEAR"
        over = not j.delivered and (j.stopped or j.ended or j.state in (st.CLOSING, st.REFUND_DUE))
        said = money_line.code(s, over=over, delivered=j.delivered, allowed=allowed)
        if said != "ALLOW_NOT_KNOWN":
            return said
        try:
            allowed = _says_allow(self.near.compliance.read(j.client), j.client)
        except (No, Silent):
            pass
        return money_line.code(s, over=over, delivered=j.delivered, allowed=allowed)

    def look_now(self, job_id: str) -> None:
        """Before Andre is told of it: what is true of this order now?"""
        for _ in range(40):
            if job_id not in self.book.jobs or self.book.jobs[job_id].at_rest or not self._one_look(job_id):
                return  # one that went with the disk is not here to be looked at

    def days_run(self, j: Job) -> bool:
        """Does the order close by itself on day 14?"""
        ends = not j.ended and isinstance(st.outcome(j.state, st.EV_DEADLINE), st.Move)
        return ends and j.hold is None and not j.money_seen

    def _lift_before_step(self, j: Job) -> None:
        """The gates above say yes again: a hold of theirs ends before anything goes out. A hold of the step itself,
        or of a silent provider, ends in the step."""
        own = st.outcome(j.state, st.EV_CANNOT)
        steps_own = isinstance(own, st.Hold) and own.code == j.hold and j.hold_detail not in FROM_GATES
        if j.hold and j.hold not in ("PROVIDER_SILENT", LOOK_FAILS) and not steps_own:
            self.write("lifted", j)

    def keeping_is_over(self, j: Job) -> bool:
        """By the clock, whether or not a look has deleted anything yet."""
        return j.trimmed or (j.state == st.DELIVERED and self.kept_for(j) <= timedelta(0))

    def kept_for(self, j: Job) -> timedelta:
        """How long the report of a delivered order can still be opened by anybody."""
        return self.set.keep - _since(self.now(), j.kept_since or j.since)

    def order_is_over(self, j: Job) -> bool:
        """By the clock alone. In PAYMENT Finance has a word too: a payment on its way keeps the order open."""
        return j.state in (st.CONTRACT, st.ACCESS) and not j.money_seen and self._age(j) >= DEADLINE

    def _too_late(self, j: Job) -> bool:
        if not isinstance(st.outcome(j.state, st.EV_DEADLINE), st.Move) or j.money_seen:
            return False
        if j.state == st.PAYMENT and _on_its_way(self._status(j)):
            return False
        return self._age(j) >= DEADLINE

    def _age(self, j: Job) -> timedelta:
        held = j.held + (_since(self.now(), j.hold_since) if j.hold else timedelta(0))
        return max(_since(self.now(), j.since) - held, timedelta(0))

    # ---- the money
    def _paid(self, j: Job) -> bool:
        if j.money_seen or j.state not in WITH_INVOICE or not j.invoice:
            return j.money_seen
        try:
            return _seen(self._status(j))
        except (No, Silent):  # not known: CLOSING finds out, and a stop does not wait for it
            return False

    def _status(self, j: Job) -> dict:
        """Finance's answer, once per look. No(...) when it is about another invoice or client."""
        if self._status_now is None:
            s = self._ask(j, "finance", lambda: _status_form(self.near.finance.status(j.invoice)))
            if (s["invoice_id"], s["client_id"]) != (j.invoice, j.client):
                raise No("WRONG_CLIENT")
            if s["content_sha256"] != j.invoice_sha:
                raise No("INVOICE_CHANGED")
            self._answers.append(s)
            self._status_now = s
            self._read[j.id] = (self.time.counted(), s, None)
            (self.watch.open.add if s["page"] == "open" else self.watch.open.discard)(j.id)
            if _seen(s) and not j.money_seen:
                self.write("money_seen", j)
            word = "/".join((s["state"], s["dispute"], "held" if s["held"] else "free"))
            mark = self.links.seal("|".join((j.id, s["refunded"], s["charged_back"], str(s["money_seen"]))))
            if (word, mark) != (j.money_word, j.money_mark):
                self.write("money", j, word=word, mark=mark, seen=_seen(s))
        return self._status_now

    def _money_events(self, j: Job, s: dict) -> Iterator[Found]:
        """Finance's word for the money, as events. Only ``deliver_ok`` is ever a yes; ``state`` says what is wrong."""
        state, wrong = s["state"], False
        if s["second_payment_on_its_way"]:
            self._alert(j, "SECOND_PAYMENT_ON_ITS_WAY")
        if state == "unclear":
            self._alert(j, "MONEY_UNCLEAR")
            raise No("MONEY_UNCLEAR")
        if state == "gone":
            refunded, charged = _cents(s["refunded"]), _cents(s["charged_back"])
            if refunded or charged:
                yield (st.EV_CHARGED_BACK, "CHARGED_BACK") if charged > refunded else (st.EV_ALL_BACK, "ALL_MONEY_BACK")
            else:  # the bank took a debit or transfer back: he never paid, and may pay on a page that Andre makes
                yield st.EV_CHARGED_BACK if j.state == st.REFUND_DUE else st.EV_PART_BACK, "BANK_TOOK_IT_BACK"
            wrong = True
        elif state in ("part", "extra"):
            yield st.EV_PART_BACK, "PART_OF_THE_MONEY" if state == "part" else "EXTRA_MONEY_IS_WITH_US"
            wrong = True
        if state == "disputed" or s["dispute"] == "open":
            yield st.EV_DISPUTE, "DISPUTE_OPEN"
            wrong = True
        if s["held"]:
            yield st.EV_MONEY_HELD, "MONEY_HELD"
            wrong = True
        if j.state in PAID_FOR and not s["deliver_ok"] and not wrong:
            yield st.EV_PART_BACK, "FINANCE_DOES_NOT_SAY_YES"
        if _seen(s):
            yield st.EV_MONEY_ARRIVED, "MONEY_ARRIVED"

    # ---- Compliance
    def _allowed(self, j: Job) -> bool:
        a = self._ask(
            j,
            "compliance",
            lambda: _form(
                self.near.compliance.read(j.client),
                client_id=str,
                lane=str,
                decision=str,
                current=bool,
                seed_pinned=bool,
            ),
        )
        self._answers.append(a)
        if a["client_id"] != j.client or a["lane"] != "client":
            raise No("WRONG_CLIENT")
        over, soon = our_rules.read(a)
        our_rules.note(self.journal, self.book, over, soon)
        self._ours = bool(over)
        return _says_allow(a, j.client)

    def _refusal(self, why: str) -> str:
        """After ``_allowed`` said no: is it about this client, or is a rule of ours over?"""
        return our_rules.IS_OVER if self._ours else why

    # ---- outside calls with an effect
    def _call(
        self,
        j: Job,
        name: str,
        who: str,
        fn: Callable[[Any], Any],
        keep: Callable[[Any], dict],
        body: Callable[[], Any] | None = None,
        life: timedelta | None = None,
    ) -> Call:
        """Intended, made, answered. ``body`` is built once and saved; every repeat sends the saved one."""
        key = j.key(name)
        c = j.calls.get(key)
        if c and c.answer == "yes":
            return c
        if c and c.answer == "no":
            self._again_or(j, No(c.code))
        if self.lane == QUICK and who in LONG_QUESTIONS:
            raise _ForTheLongLane()  # before anything is written down
        repeat = c is not None
        done = restored.stands_in_the_way(self.book.lost, j, name) if c is None else None
        if done == restored.SEEN:
            self.write("known_sent", j, key=key, answer="yes", code="", facts={})
            return j.calls[key]
        if done:
            self._again_or(j, No(done))
        if c is None:
            saved = self._save(j, body()) if body else None
            self.write("intended", j, still=self._same_words(j), key=key, request=saved)
            c = j.calls[key]
        elif life and _since(self.now(), c.at) >= life:
            self._answer(j, key, "no", "OUTCOME_UNKNOWN")
            raise No("OUTCOME_UNKNOWN")
        sent = self._saved(j, c.request) if c.request else None
        self._fresh(j)
        if self.killed(j.id) and not name.startswith(
            "close"
        ):  # set since this look began; closing a page is its own work
            if not repeat:  # it never went out, and nobody has to find out whether it did
                self._answer(j, key, "later", "KILL_SWITCH", {"until": iso(self.now())})
            raise LookAgain()
        try:
            facts = keep(self._ask(j, who, lambda: fn(sent)))
        except No as n:
            # a no to a repeat does not say what became of the first call
            self._answer(j, key, "no", n.code, {"unsure": True} if repeat else None)
            raise
        self._answer(j, key, "yes", "", facts)
        return j.calls[key]

    def _answer(self, j: Job, key: str, answer: str, why: str, facts: dict | None = None) -> None:
        self.write("answered", j, key=key, answer=answer, code=why, facts=facts or {})

    def _again_or(self, j: Job, no: No) -> None:
        """A recorded no stands until Andre says ``continue``: then a new try, under a new key."""
        if not j.asked_again:
            raise no
        self.write("again", j, still=self._same_words(j))
        raise LookAgain()

    def _save(self, j: Job, body: Any) -> str:
        """With a nonce: the hash of a small private body in the log would otherwise tell somebody who guesses it."""
        return self._file(
            j, lambda f: f.put(j.id, "request", canonical({"nonce": secrets.token_hex(16), "body": body}))
        )

    def _saved(self, j: Job, sha256: str, kind: str = "request") -> Any:
        return json.loads(self._file(j, lambda f: f.get(j.id, kind, sha256)))["body"]

    def _file(self, j: Job, fn: Callable[[Any], Any]) -> Any:
        return self._ask(j, "files", lambda: fn(self.near.files))

    def _mail(
        self, j: Job, name: str, kind: str, before: Callable[[dict], None] = lambda body: None, **more: Any
    ) -> None:
        """``before`` looks at the saved message right before each try, the first and every repeated one."""

        def body() -> dict:
            return {"to": self._address(j), "kind": kind, **more, **self.near.mail.compose(kind, more)}

        def send(b: dict) -> Any:
            before(b)
            key = j.key("mail-" + name)
            return self.near.mail.send(f"{j.id}:{j.key(name)}{j.calls[key].mark}", b)

        if j.addresses:  # another address is another message, with its own key
            name = f"{name}-to{j.addresses}"
        self._call(
            j,
            "mail-" + name,
            "mail",
            send,
            lambda a: {"message_id": code_free(a, "message_id")},
            body,
            MAIL_KEY_LIFE,
        )

    def _address(self, j: Job) -> str:
        if j.contact_sha:
            return self._saved(j, j.contact_sha, "contact")["email"]
        return self._saved(j, j.order_sha, "order")["contact"]["email"]

    def _remind(self, j: Job) -> None:
        due = [d for d in REMIND[j.state] if self._age(j) >= timedelta(days=d)]
        if due:
            which = f"{j.key('')}{due[-1]}-{j.addresses}"
            try:
                self._mail(j, f"day{due[-1]}", "reminder_contract" if j.state == st.CONTRACT else "reminder_access")
            except No:
                self._alert(j, "REMINDER_NOT_SENT", which)

    def _ask_client(self, j: Job, mine: list[Call]) -> None:
        """He paid, and only he can end the wait: he reads what to do, and is reminded while it lasts."""
        since = None
        for c in reversed(mine):
            if c.answer != "later" or c.code not in ASK_CLIENT:
                break
            since = c
        if since is None:
            return
        due = [d for d in ASK_AFTER if _since(self.now(), since.at) >= timedelta(days=d)]
        if not due or j.cancelled or j.stopped:
            return
        name = f"need{mine.index(since)}-{due[-1]}"
        which = f"{name}-{j.addresses}"
        try:
            self._mail(j, name, ASK_CLIENT[mine[-1].code])
        except No:
            self._alert(j, "REMINDER_NOT_SENT", which)
        except Silent:
            self._found.append("NOTICE_WAITS")

    def _clients_turn(self, j: Job) -> bool:
        mine = [c for k, c in j.calls.items() if j.state == st.AUDIT and k.startswith(j.key("run"))]
        return bool(mine) and mine[-1].answer == "later" and mine[-1].code in ASK_CLIENT

    def _notice(self, j: Job) -> None:
        """Paid a week ago and no report: the client hears it, once in the life of the job. All gates said yes in this
        look; a trouble with this mail never keeps the audit waiting."""
        waits = j.state in (st.AUDIT, st.DOCUMENT, st.RELEASE) or (j.state == st.DELIVERY and j.hold is not None)
        if not waits or j.cancelled or j.stopped or self._clients_turn(j) or _since(self.now(), j.paid_at) < LATE_AFTER:
            return
        mine = [(k, c.answer) for k, c in j.calls.items() if ":mail-late" in k]
        again = j.key("mail-late" + (f"-to{j.addresses}" if j.addresses else ""))
        if mine and mine[-1] != (again, None):  # answered; or lost in a former step or address: one is enough
            return
        try:
            self._mail(j, "late", "audit_takes_longer")
        except No:
            self._alert(j, "NOTICE_NOT_SENT")
        except Silent:
            self._found.append("NOTICE_WAITS")

    # ---- the ten steps, the keeping time, the closing
    def _step_taken(self, j: Job) -> Found:
        self._saved(j, j.order_sha, "order")
        return st.EV_YES, "ORDER_IS_VALID"

    def _accepted(self, j: Job) -> tuple[Any, list[dict]]:
        """What Legal says now: the client's MSA, and the SOWs of this order."""
        a = self._ask(
            j, "legal", lambda: _form(self.near.legal.accepted(j.client), client_id=str, sows=list, rules_pinned=bool)
        )
        self._answers.append(a)
        if a["client_id"] != j.client:
            raise No("WRONG_CLIENT")
        if not a["rules_pinned"]:
            raise _named(Silent("RULES_NOT_PINNED"), "legal")
        msa = a.get("msa")
        sows = [s for s in a["sows"] if isinstance(s, dict)]
        mine = [s for s in sows if order_number.read(s.get("sow_number")) == sow_number(j.id)]
        if not mine and j.state == st.CONTRACT:
            ours = {sow_number(i) for i in (*list(self.book.jobs), *list(self.book.lost.orders))}
            stray = [s for s in sows if s.get("doc_id") == SOW_OF[j.product] and s.get("in_force") is True]
            if any(order_number.read(s.get("sow_number")) not in ours for s in stray):
                self._alert(j, "PAPER_NAMES_NO_ORDER")
        return msa, mine

    def _acceptance_stands(self, j: Job) -> None:
        """Right before the delivery. A document that was retired since does not matter: it was in force when the client
        accepted it and paid. An acceptance that is missing, changed or no longer evidence does."""
        msa, sows = self._accepted(j)
        same = [s for s in sows if s.get("acceptance_id") == j.legal_ref["acceptance_id"]]
        if not isinstance(msa, dict) or len(same) != 1:
            raise No("ACCEPTANCE_GONE")
        if any(same[0].get(k) != j.legal_ref[k] for k in DOC_REF):
            raise No("ACCEPTANCE_CHANGED")

    def _step_contract(self, j: Job) -> Found | None:
        msa, sows = self._accepted(j)
        if not msa or not sows:
            self._alert(j, "CONTRACT_IS_AWAITED")
            self._remind(j)
            return None
        return self._fits(j, msa, sows)

    def _fits(self, j: Job, msa: Any, sows: list[dict]) -> Found:
        """The acceptance is in force and is this very order: product, price, currency, and the MSA it belongs to."""
        live = [s for s in sows if s.get("in_force") is True]
        if not live or not isinstance(msa, dict) or msa.get("in_force") is not True:
            raise No("NOT_IN_FORCE")
        if len(live) > 1:
            raise No("MORE_THAN_ONE_SOW")
        sow, order = live[0], self._saved(j, j.order_sha, "order")
        if sow.get("doc_id") != SOW_OF[j.product] or sow.get("msa_version") != msa.get("version"):
            raise No("WRONG_DOCUMENT")
        if (sow.get("price"), sow.get("currency")) != (order["price"], "USD"):
            raise No("WRONG_PRICE")
        ref, msa_ref = ({k: code_free(d, k) for k in DOC_REF} for d in (sow, msa))
        if (j.legal_ref, j.msa_ref) != (ref, msa_ref):
            self.write("contract", j, legal_ref=ref, msa_ref=msa_ref)
        return st.EV_YES, "ACCEPTED"

    def _step_clearance(self, j: Job) -> Found:
        """Each question has its own request id: a new one after an hour or after ``continue``, the old one only while
        the answer to the same question may have been lost. What decides is the read, never the answer to a request."""

        def facts() -> dict:
            return {**self._saved(j, j.order_sha, "order")["facts"], "legal_documents": [j.msa_ref]}

        asked = [(k, c) for k, c in j.calls.items() if k.startswith(j.key("activation"))]
        age = _since(self.now(), asked[-1][1].at) if asked else None
        repeat = asked and asked[-1][1].answer is None and age < QUESTION_REPEATS
        why = "NOT_ALLOWED"
        if j.asked_again:
            self.write("again", j, still=self._same_words(j))
            raise LookAgain()
        if repeat or age is None or age >= QUESTION or asked[-1][1].answer is None:
            name = f"activation{len(asked) - 1 if repeat else len(asked)}"

            def ask(b: Any) -> Any:
                return self.near.compliance.request(f"{j.id}:{j.key(name)}", j.client, b)

            try:
                self._call(j, name, "compliance", ask, lambda a: {}, facts)
            except No as n:
                why = n.code
        return (st.EV_YES, "ALLOW") if self._allowed(j) else (st.EV_CANNOT, self._refusal(why))

    def _step_access(self, j: Job) -> Found | None:
        if self._ask(j, "audit", lambda: self.near.audits[j.product].check_access(j.client)):
            return self._measured(j)
        self._remind(j)
        return None

    def _measured(self, j: Job) -> Found | None:
        """No invoice before it is known that the store can be read. A no is told to the client and ends the order."""
        plug = self.near.audits[j.product]
        mine = [c for k, c in j.calls.items() if k.startswith(j.key("measure"))]
        if self._put_off(mine):
            if mine[-1].code in CLIENTS_PART:
                self._remind(j)
            if mine[-1].code in OUR_SETUP or self._busy_too_long(mine):
                raise No(mine[-1].code)
            return None
        again = mine and (mine[-1].answer is None or self._fresh_yes(mine[-1]))
        name = f"measure{len(mine) - 1 if again else len(mine)}"
        try:
            size = self._call(j, name, "audit", lambda b: plug.measure(j.client), lambda a: a or {}).facts
        except NotYet as n:
            self._wait_for(j, name, n)
            if n.code in CLIENTS_PART:
                self._remind(j)
            mine = [c for k, c in j.calls.items() if k.startswith(j.key("measure"))]
            if n.code in OUR_SETUP or self._busy_too_long(mine):  # a hold: his days do not run for what is ours
                raise No(n.code) from None
            raise
        if size.get("readable", "yes") == "yes":
            return st.EV_YES, "CONNECTED"
        self._alert(j, "STORE_CANNOT_BE_READ")
        try:
            if (self.why_not(j) or "").startswith("NOTHING_TO_AUDIT"):
                self._mail(j, "no-audit", "store_has_nothing_to_audit", missing=size.get("missing") or [])
            else:
                self._mail(j, "no-audit", "store_cannot_be_audited")
        except No:
            self._alert(j, "REFUSAL_NOT_SENT")
        return st.EV_NO_AUDIT, "STORE_CANNOT_BE_READ"

    def _fresh_yes(self, c: Call) -> bool:
        return c.answer == "yes" and _since(self.now(), c.at) < A_YES_IS_FRESH

    def _still_readable(self, j: Job) -> Found | None:
        """Right before the invoice. ``YES``, or what stands in the way. A yes ages: the store grows, a right goes."""
        said = [c for k, c in j.calls.items() if ":measure" in k]
        if j.product == "site_audit" or (
            said and self._fresh_yes(said[-1]) and said[-1].facts.get("readable") == "yes"
        ):
            return st.EV_YES, "CONNECTED"
        return self._measured(j)

    def _all_would_work(self, j: Job) -> None:
        """Before each new invoice, and never from memory: would a scan run, does the portal open our links, does Stripe
        send him back to it, and do Stripe's events come? What is wrong here is ours: a hold, so the client's
        days do not
        run, and he hears nothing. Andre hears all of it at once, also when one of those asked says nothing."""
        got = before_money.are_we_ready(self.near, j.product, lambda who, fn: self._ask(j, who, fn, False))
        for w in got.faults:
            self._alert(j, w)
        if got.faults:
            raise No(got.faults[0])
        if got.silent:
            raise got.silent

    def why_not(self, j: Job) -> str | None:
        """Why this store cannot be audited, as it was measured."""
        said = [c.facts for k, c in j.calls.items() if ":measure" in k and c.answer == "yes"]
        if not said or not said[-1].get("reason"):
            return None
        missing = ", ".join(said[-1].get("missing") or [])
        return said[-1]["reason"] + (f": no {missing}" if missing else "")

    def _put_off(self, mine: list[Call]) -> bool:
        """The last answer was "later", and that time has not come."""
        last = mine[-1] if mine else None
        if not last or last.answer != "later" or self.now() >= parse_iso(last.facts["until"]):
            return False
        self._found.append(last.code)
        self._look_in = max(1.0, (parse_iso(last.facts["until"]) - self.now()) / timedelta(minutes=1))
        return True

    def _busy_too_long(self, mine: list[Call]) -> bool:
        return at_the_button.busy_too_long(mine, self.now())

    def _wait_for(self, j: Job, name: str, n: NotYet) -> None:
        if n.wait:
            left = {} if n.seconds_left is None else {"seconds_left": n.seconds_left}
            self._answer(j, j.key(name), "later", n.code, {"until": iso(self.now() + n.wait), **left})
            self._found.append(n.code)
            self._look_in = n.wait / timedelta(minutes=1)

    def _draft(self, j: Job) -> None:
        def body() -> dict:
            order = self._saved(j, j.order_sha, "order")
            return {
                "client_id": j.client,
                "entity": "zbm",
                "kind": "service",
                "due_days": 15,
                "payment_methods": ["card", "ach"],
                "legal_ref": j.legal_ref,
                "lines": [{"line_code": LINE_OF[j.product], "quantity": 1, "unit_price": order["price"]}],
            }

        self._call(
            j,
            "invoice",
            "finance",
            lambda b: _form(
                self.near.finance.draft(_draft_id(j, j.key("invoice")), b), invoice_id=str, content_sha256=str
            ),
            _invoice_facts,
            body,
        )

    def _step_invoice(self, j: Job) -> Found | None:
        drafted = j.calls.get(j.key("invoice"))
        if not (drafted and drafted.answer == "yes"):  # accepted once is not enough: nothing is billed on less
            msa, sows = self._accepted(j)
            if not msa or not sows:
                raise No("CONTRACT_GONE")
            self._fits(j, msa, sows)
        if drafted and drafted.answer is None:  # asked before, and no answer: is there an invoice?
            facts = self._drafted(j, j.key("invoice"))
            if facts:  # then nothing here holds it up
                self._answer(j, j.key("invoice"), "yes", "", facts)
        if drafted is None or drafted.answer not in ("yes", "no"):  # each try needs a yes of now, not of the first try
            self._all_would_work(j)
            found = self._still_readable(j)
            if found is None or found[0] != st.EV_YES:
                return found
        self._draft(j)
        s = self._status(j)
        order = self._saved(j, j.order_sha, "order")
        if (s["total"], s["currency"]) != (order["price"], "USD") or s.get("legal_ref") != j.legal_ref:
            raise No("INVOICE_IS_NOT_THE_ORDER")
        if s["status"] == "void":
            self._again_or(j, No("INVOICE_VOID"))
        if s["status"] == "draft":
            self._alert(j, "INVOICE_NEEDS_ANDRE")
            return None
        return st.EV_YES, "ISSUED"

    def _step_payment(self, j: Job) -> Found | None:
        s = self._status(j)
        if s["deliver_ok"] and not s["second_payment_on_its_way"]:
            return st.EV_YES, "PAID"
        if _on_its_way(s):
            return None
        if j.money_seen:  # never a second page for an order on which money was seen
            self._alert(j, "PAYMENT_NOT_COMPLETE")
            return None
        if s["status"] != "issued":
            raise No("INVOICE_NOT_ISSUED")
        pay_link.step(self, j, s)
        return None

    def _step_audit(self, j: Job) -> Found | None:
        plug, t = self.near.audits[j.product], j.tries.get(j.state, 0)
        mine = [(k, c) for k, c in j.calls.items() if k.startswith(j.key("run"))]
        if mine and mine[-1][1].answer == "yes":
            return st.EV_YES, "RESULT"
        if j.hold_detail == "TOO_MANY_TRIES":  # a hold never ends because time passed
            self._again_or(j, No("TOO_MANY_TRIES"))
        if mine and mine[-1][1].answer == "no":
            self._again_or(j, No(mine[-1][1].code))
        if self._busy_too_long([c for _, c in mine]):
            busy = [c.code for _, c in mine].pop()
            self._alert(j, busy)
        if self._age(j) >= timedelta(days=7):
            self._alert(j, "AUDIT_TAKES_LONG")
        elif self._ends_in(j) > A_READ_SHOULD_END:
            self._alert(j, QUEUE_IS_LONG)
        self._ask_client(j, [c for _, c in mine])
        if self._put_off([c for _, c in mine]):
            return None
        if not self._is_his_turn(j):
            self._found.append(NOT_YET_HIS_TURN)
            self._look_in = 2.0
            return None
        k = len(mine)
        if plug.repeatable and mine and mine[-1][1].answer is None:
            k -= 1
        else:
            today = [_begun(c) for _, c in mine if _since(self.now(), c.at) < timedelta(days=1)]
            if sum(today) >= RUNS_A_DAY or len(today) >= WAITS_A_DAY:
                self._again_or(j, No("TOO_MANY_TRIES"))
        no = 1000 * t + k  # one number for each try of this job, never used twice

        def keep(r: Any) -> dict:
            if r.try_no != no:
                raise _named(Silent("LATE_ANSWER"), "audit")
            if r.client_id != j.client:
                raise No("WRONG_CLIENT")
            return {"result_sha": self._file(j, lambda f: f.put(j.id, "result", r.data)), "source": r.source}

        name = f"run{k}"
        try:
            self._call(j, name, "audit", lambda b: plug.run(j.client, j.id, no), keep)
        except Silent as s:
            if not plug.repeatable and s.code not in UNUSABLE:  # nobody answered: that is no try, and is asked again
                self._answer(j, j.key(name), "later", s.code, {"until": iso(self.now())})
            raise
        except NewTry:
            self._answer(j, j.key(name), "later", "INTERRUPTED", {"until": iso(self.now())})
            return None
        except NotYet as n:
            self._wait_for(j, name, n)
            raise
        return st.EV_YES, "RESULT"

    def _ends_in(self, j: Job) -> timedelta:
        """How long until this store is read, by what detection says of it and of those that come before it: what a read
        that was begun still needs, or what the store was measured to need. Nothing is known of the others, so it can only
        be longer. One store alone has a pause after each step as long as the step."""

        def left(o: Job) -> int:
            said = [c.facts for k, c in list(o.calls.items()) if ":measure" in k or k.startswith(o.key("run"))]
            return next((f[n] for f in reversed(said) for n in ("seconds_left", "read_seconds") if n in f), 0)

        audits = [o for o in list(self.book.jobs.values()) if o.state == st.AUDIT and not o.hold]
        before = sum(left(o) for o in audits if o.id != j.id and _paid_first(o) < _paid_first(j))
        return timedelta(seconds=max(before + left(j), 2 * left(j)))

    def _is_his_turn(self, j: Job) -> bool:
        """A store that is being read is read to its end before another one begins: with one step for each of many in turn
        none came to its end, because detection drops a read that grows old. At most ``FEW`` at a time, who paid first
        before the others. An order that waits for something else keeps nobody waiting."""

        def last(o: Job) -> Call | None:
            mine = [c for k, c in list(o.calls.items()) if k.startswith(o.key("run"))]
            return mine[-1] if mine else None

        at_it, waiting = [], []
        for o in sorted((o for o in list(self.book.jobs.values()) if o.state == st.AUDIT), key=_paid_first):
            c = last(o)
            if o.hold and o.id != j.id:
                continue
            if c is not None and c.code == NOT_FINISHED:
                at_it.append(o.id)
            elif o.id == j.id or c is None:
                waiting.append(o.id)
        return j.id in at_it[:FEW] or j.id in waiting[: max(0, FEW - len(at_it))]

    def _step_document(self, j: Job) -> Found:
        plug = self.near.audits[j.product]

        def keep(page: Any) -> dict:
            if not isinstance(page, bytes):
                raise _named(Silent("UNREADABLE"), "audit")
            self._showable(page, hashlib.sha256(page).hexdigest())
            said = getattr(page, "complete", None)
            return {"report_sha": self._file(j, lambda f: f.put(j.id, "report", page)), "complete": said}

        self._call(
            j,
            "document",
            "audit",
            lambda b: plug.document(j.client, self._file(j, lambda f: f.get(j.id, "result", j.result_sha))),
            keep,
        )
        return st.EV_YES, "REPORT"

    def _step_release(self, j: Job) -> Found | None:
        if not (j.act and j.act.what == "release"):
            self._alert(j, "REPORT_NEEDS_ANDRE")
            return None
        if j.act.sha256 != j.report_sha:
            raise No("ANOTHER_REPORT")
        self._file(j, lambda f: f.get(j.id, "report", j.report_sha))
        return st.EV_YES, "RELEASED"

    @staticmethod
    def _showable(page: bytes, sha256: str) -> None:
        """The portal's own check. A page it would refuse is refused before anybody pays for it with his time."""
        try:
            report_page.check(page, sha256)
        except report_page.PageRefused:
            raise No("PAGE_NOT_SHOWABLE") from None

    def _step_delivery(self, j: Job) -> Found:
        if not j.link_lives or j.link.expires_at - self.now() < min(timedelta(days=1), self.set.link / 2):
            if j.link and not j.link.ended:
                self.write("link_ended", j, why="EXPIRED")
            token = self.links.mint()
            link = {
                "token_sha256": token_sha(token),
                "report_sha256": j.report_sha,
                "request": self._save(j, {"token": token}),
                "expires_at": iso(
                    self.now() + (min(self.set.link, self.kept_for(j)) if j.kept_since else self.set.link)
                ),
            }
            self._last_look(j)
            self.write("link_published", j, still=self._same_words(j), **link)
            self._own_link[j.id] = link["token_sha256"]
        token = self._saved(j, j.link.request)["token"]
        left = (j.link.expires_at - self.now()) / timedelta(days=1)  # it may have waited since it was made
        days = max(1, int(left + 0.05))
        self._mail(
            j, f"report{j.links}", "report_is_ready", lambda b: self._opens(j, b["token"]), token=token, days=days
        )
        return st.EV_YES, "DELIVERED"

    def _opens(self, j: Job, token: str) -> None:
        """Opens the link of the message as the client's browser would, without counting it."""
        try:
            got = self.links.open(token, count=False)
        except CannotSay:
            raise _named(Silent("LINK_NOT_NOW"), "links") from None
        if not isinstance(got, tuple):
            raise LookAgain()  # it ended meanwhile: the next look makes a new one
        if got[1] != j.report_sha:
            raise No("ANOTHER_REPORT")
        self._showable(*got)

    def _last_look(self, j: Job) -> None:
        """ALLOW and, last, Finance once more, right before the link goes live. Anything wrong: begin again, and the
        new look finds it and acts by the table."""
        self._status_now = None
        try:
            fine = self._allowed(j) and self._status(j)["deliver_ok"] and not self.killed(j.id)
        except No:
            fine = False
        self._fresh(j)
        if not fine:
            raise LookAgain()

    def _step_delivered(self, j: Job) -> Found | None:
        if not self._access_gone(j) or not j.trimmed:
            return None
        return (st.EV_YES, "KEEPING_TIME_OVER") if self._settled(j) else None

    def _step_closing(self, j: Job) -> Found | None:
        if not self._drafts_known(j):
            return None
        if j.invoice:
            s = self._status(j)
            if _on_its_way(s):
                self._alert(j, "MONEY_ON_ITS_WAY")
                return None
            if s["page"] != "ended" and (s["status"], s["page"]) != ("void", "none"):
                self._alert(j, "INVOICE_IS_TO_BE_VOIDED" if s["page"] == "none" else "PAGE_NOT_CLOSED")
                return None  # a void needs nobody once a page has ended unpaid: ``view`` says what is left
            if s["state"] != "none":
                return None
        return (st.EV_YES, "NO_MONEY_CAN_ARRIVE") if self._access_gone(j) else None

    def _drafts_known(self, j: Job) -> bool:
        for k, c in list(j.calls.items()):
            if _is_draft(k) and (c.answer is None or (c.answer == "no" and c.facts.get("unsure"))):
                if not self._was_drafted(j, k):
                    return False
        return True

    def _was_drafted(self, j: Job, key: str) -> bool:
        """The answer to a draft was lost: asks whether there is an invoice. Never by drafting again, which could
        make one. False: not known yet."""
        self._alert(j, "INVOICE_NOT_KNOWN")
        facts = self._drafted(j, key)
        if facts:
            self._answer(j, key, "yes", "", facts)
            raise LookAgain()
        if _since(self.now(), j.since) < DRAFT_ON_ITS_WAY:
            return False
        self._answer(j, key, "no", "NEVER_MADE")
        return True

    def _drafted(self, j: Job, key: str) -> dict | None:
        """Does Finance have an invoice for this request?"""
        rid = _draft_id(j, key)

        def find() -> dict | None:
            a = _form(self.near.finance.find(rid), request_id=str, found=bool)
            if a["request_id"] != rid:
                raise Silent("UNREADABLE")
            return _invoice_facts(a) if a["found"] else None

        return self._ask(j, "finance", find, ends_silence=False)

    def _step_refund_due(self, j: Job) -> None:
        raise AssertionError("REFUND_DUE has no step: the money and Andre decide")

    # ---- afterwards
    def _settled(self, j: Job) -> bool:
        """Nothing open about the money: the files may be needed as proof until then."""
        s = self._status(j)
        return s["dispute"] == "none" and s["state"] not in ("disputed", "extra", "unclear")

    def _access_gone(self, j: Job) -> bool:
        """The duty hangs on the client's store or site, so on the product too. Only an open job that reads the same one
        postpones it, and then takes it over."""
        mine = (j.client, j.product)
        if any(o.open and (o.client, o.product) == mine and o.id != j.id for o in list(self.book.jobs.values())):
            return True
        gone, self._asked_access = (
            self._ask(j, "audit", lambda: self.near.audits[j.product].access_gone(j.client)),
            True,
        )
        if gone:
            return True
        self._alert(j, "ACCESS_IS_TO_BE_REMOVED")
        return False

    def _last_day(self, j: Job) -> bool:
        """The last day on which anything is kept, whatever Finance says: counted from the last money movement. Andre
        hears of it before."""
        age = _since(self.now(), j.money_moved or j.since)
        if age >= self.set.warn and not j.wiped:
            self._alert(j, "LAST_DAY_NEAR")
        return age >= self.set.last

    def _trim(self, j: Job) -> None:
        """The keeping day: the result, the order, the client's address and every message go. What was released to the
        client stays, as proof, until the money is settled or the last day has come."""
        if j.trimmed:
            return
        if j.delivered and j.report_sha:
            self._file(j, lambda f: f.trim_job(j.id, "report", j.report_sha))
            if self._file(j, lambda f: f.left(j.id)) - {("report", j.report_sha)}:
                raise _named(Silent("FILES_LEFT"), "files")
        else:
            self._wipe(j)
        self.write("trimmed", j)

    def _wipe(self, j: Job) -> None:
        if j.wiped:
            return
        if not j.wipe_due:
            self.write("wipe_due", j)
        self._file(j, lambda f: f.delete_job(j.id))
        if self._file(j, lambda f: f.left(j.id)):  # done is what a look at the disk says
            raise _named(Silent("FILES_LEFT"), "files")
        self.write("wiped", j)

    def _delete_what_is_over(self, j: Job) -> None:
        self._trim(j)
        if (j.money_seen or j.delivered) and self._last_day(j):
            self._wipe(j)

    def _after_end(self, j: Job) -> bool:
        """An ended job is not left, but it is looked at once a day until its money cannot move any more. What Finance
        says otherwise than at the end goes to Andre, each day until he has seen it."""
        if j.at_rest:
            return False
        try:
            over = j.state == st.DONE or _since(self.now(), j.since) >= self.set.keep
            if over:
                self._delete_what_is_over(j)
            if j.finding:
                self._alert(j, "MONEY_MOVED_AFTER_THE_END")
            settled = self._drafts_known(j)  # Andre may have closed the job before Finance knew
            if j.invoice:
                s = pay_link.close_if_over(self, j)
                settled = s.get("settled") is True and settled  # a missing word is not a yes
                if (
                    j.state in (st.CLOSED_BY_ANDRE, st.CLOSED_UNPAID)
                    and s["status"] in ("draft", "issued")
                    and not _seen(s)
                ):
                    self._alert(j, "INVOICE_IS_TO_BE_VOIDED" if s["page"] == "none" else "INVOICE_STAYS_ISSUED")
            # the files go on the last day; the money is watched until it is settled, a card's for about 18 months
            if over and self._access_gone(j) and settled and not j.finding:
                self._wipe(j)
                self.write("at_rest", j)
        except (No, NotYet) as n:
            self._cut = True
            self._alert(j, n.code)
        return False

    # ---- all jobs
    def _desk_alert(self, code: str) -> None:
        """About the desk, not about one job: when it comes, and when it comes back."""
        day = self.now().date().isoformat() if self.time.sure else None
        if self.book.desk_alerts.get(code, "") != day if code in EVENTS else code not in self.book.desk_stands:
            self.journal.commit("desk_alert", {"code": code, "day": day})

    def _desk_clear(self, code: str) -> None:
        if code in self.book.desk_stands:
            self.journal.commit("desk_cleared", {"code": code})

    def standing(self) -> str | None:
        """Does anything move? Counted in memory, so it can be said when nothing can be written."""
        now = self.time.counted()
        landed = self.journal.landed if self.journal.landed is not None else self.started
        if now - landed > NOTHING_LANDS:
            return "NOTHING_LANDS"
        if any(now - w.moved > WORKER_STANDS for w in self.lanes or [self]):
            return "WORKER_STANDS"
        late = [
            now - due
            for job, due in list(self.next_look.items())
            if not self.book.jobs[job].at_rest and job not in self.long_due
        ]
        return (
            "A_LOOK_IS_OVERDUE"
            if not any(w.busy for w in self.lanes or [self]) and late and max(late) > WORKER_STANDS
            else None
        )

    def _write_refused(self) -> None:
        """At once, then at most every six hours: whoever sends bad orders does not fill the ledger."""
        now = self.time.counted()
        if not self.refused or (self._refused_at is not None and now - self._refused_at < SELDOM * 60):
            return
        for reason, count in list(self.refused.items()):
            try:
                self._desk_alert("ORDERS_REFUSED")
                self.journal.commit("orders_refused", {"reason": reason, "count": count})
            except Unavailable:
                return
            self.refused[reason] -= count
            if not self.refused[reason]:
                del self.refused[reason]
        self._refused_at = now

    def _write_openings(self) -> None:
        for job_id in list(self.links.opened):
            j = self.book.jobs[job_id]
            try:
                self.write("link_opened", j, still=lambda job=j: bool(job.link) and not job.link.opened)
            except LookAgain:
                pass  # it is recorded already, or a new link took its place
            except Unavailable:
                return
            self.links.opened.discard(job_id)

    def _tidy(self) -> None:
        """The disk compared with the log, at the start and every hour: a wiped job has no files, and a folder that no
        job knows (an order that was kept and then not taken) goes after an hour."""
        now = self.time.counted()
        if self._tidied is not None and now - self._tidied < 3600:
            return
        try:
            there = self.near.files.jobs()
            for name in sorted(there):
                j = self.book.jobs.get(name)
                if j is None:
                    if now - self._strange.setdefault(name, now) >= 3600:
                        self._delete_strange(name)
                    continue
                elif not j.trimmed and not j.wiped:
                    continue
                keep = {("report", j.report_sha)} if j is not None and not j.wiped else set()
                if not self.near.files.left(name) - keep and keep:
                    continue
                if keep:
                    self.near.files.trim_job(name, "report", j.report_sha)
                else:
                    self.near.files.delete_job(name)
                if self.near.files.left(name) - keep:
                    raise Silent("FILES_LEFT")
                self._desk_alert("WIPED_FILES_CAME_BACK")
            self._strange = {k: v for k, v in self._strange.items() if k in there}
            self._tidied = now
            self._desk_clear("FILES_NOT_DELETED")
            if self.time.sure:  # hourly: a clock that comes and goes is one trouble
                self._desk_clear("CLOCK_UNSURE")
        except (Silent, No):
            try:
                self._desk_alert("FILES_NOT_DELETED")
            except Unavailable:
                pass
        except Unavailable:
            pass

    def _delete_strange(self, name: str) -> None:
        """Under the lock that an intake holds from its file to its record; a record that was set aside is completed
        first. So no order that is being taken loses its file."""
        with self.journal.lock:
            self.journal.settle()
            if name in self.book.jobs or name not in self._strange:
                return
            self.near.files.delete_job(name)
            if self.near.files.left(name):
                raise Silent("FILES_LEFT")
            self._strange.pop(name)

    @staticmethod
    def _at_work(j: Job) -> bool:
        return not j.ended and j.state != st.DELIVERED

    def _beat(self) -> bool:
        """Once an hour, and every five minutes while the time is not sure, the ledger is heard: a read. A record is
        made only when it does not say the time, or when a job is at work and none has landed for a day. False: the
        ledger does not answer."""
        last = self.journal.landed
        if last is None or self.time.counted() - last >= (3600 if self.time.sure else 300):
            try:
                wrote, at_work = self.journal.wrote, any(self._at_work(j) for j in list(self.book.jobs.values()))
                proof = at_work and (wrote is None or self.time.counted() - wrote >= PROOF)
                heard = not proof and self.journal.hear()
                if not heard or (self.book.misses_a_time and self.time.sure):
                    self.journal.commit("beat", {})
                if not self.time.sure:
                    self._desk_alert("CLOCK_UNSURE")
            except Unavailable as no:
                self.no_record(no.reason)
                return no.reason != "LEDGER_SILENT"
        return True

    def no_record(self, why: str) -> None:
        self._no_record["last"] = (why, self.time.counted())

    def nothing_lands(self) -> str | None:
        """What keeps records from landing, as far as this service knows now."""
        why, at = self._no_record.get("last", (None, 0.0))
        if why and (self.journal.landed is None or self.journal.landed <= at):
            return why
        return None if self.time.sure else "CLOCK_UNSURE"

    def _hold_for_an_error(self, j: Job, what: str) -> None:
        """The same fault of this program again and again: nobody but Andre can see to it, so it is told like any other
        hold. It ends with the first look that comes to its end."""
        self._words = j.words
        try:
            if j.ended:
                self._alert(j, LOOK_FAILS)
            else:
                self._hold(j, LOOK_FAILS, what[:48].upper())
            self.waits[j.id] = [LOOK_FAILS]
        except (AuditError, ClockUnsure):
            pass  # the next failing look tries again

    def tick(self) -> int:
        """Looks at every job that is due. Returns how many looks were made."""
        self.busy, self._quiet = True, {}
        try:
            return self._tick()
        finally:
            self.busy, self.moved, self._quiet = False, self.time.counted(), {}

    def _tick(self) -> int:
        looks = 0
        if not self._beat():
            return looks
        self._tidy()
        if getattr(self.killed, "trouble", lambda: None)():
            self._desk_alert(stop_switch.UNREADABLE)
        else:
            self._desk_clear(stop_switch.UNREADABLE)
        self._write_refused()
        self._write_openings()
        if self.leaves():
            return looks
        pay_link.before_the_looks(self)
        for job_id in self._in_order():
            for _ in range(40):
                due = self.next_look.get(job_id)
                if self.leaves():
                    return looks
                if self.book.jobs[job_id].at_rest or (due is not None and self.time.counted() < due):
                    break
                if self.lane == QUICK and self._left_to_the_long_lane(self.book.jobs[job_id]):
                    break
                looks += 1
                again = self._one_look(job_id)
                if again is None:  # without the ledger no job can do anything
                    return looks
                if not again:
                    break
        return looks

    def _in_order(self) -> Iterator[str]:
        """Who met a silent neighbour goes last, so that one client's trouble starves nobody. A job in which something
        happened meanwhile (a stop, a press, a fault that was found) goes before all that are left."""
        left = sorted(list(self.book.jobs), key=lambda k: self._misses.get(k, 0))
        came: set[str] = set()
        while left:
            now = next((k for k in list(self.first) if k in self.book.jobs and k not in came), None)
            if now is None:
                now = left[0]
            else:
                came.add(now)
            if now in left:
                left.remove(now)
            yield now

    def _left_to_the_long_lane(self, j: Job) -> bool:
        """True: the long lane looks at it next. A word or the switch that came since then is looked at here first."""
        killed = self.killed(j.id)
        if j.id in self.long_due:
            return self.long_due[j.id] == (j.words, killed)
        if j.state in LONG_STATES and not (j.act or j.send_again or j.cancelled or killed):
            self.long_due[j.id] = (j.words, killed)
            return True
        return False

    def long_looks(self) -> int:
        """The long lane's round: whole looks at the orders that were left to it. Who paid comes first, also when he is due
        again before the round ends; between two of those at most one other order has its turn, so nobody is forgotten."""
        looks, paid = 0, False
        left = set(self.long_due)
        self.busy, self._quiet = True, {}
        try:
            while left and not self.leaves():
                due = sorted(
                    list(self.long_due), key=lambda k: (self._misses.get(k, 0), _paid_first(self.book.jobs[k]))
                )
                others = [k for k in due if self.book.jobs[k].state not in PAID_FOR and k in left]
                job_id = next(iter(others if paid and others else due), None)
                if job_id is None:
                    break
                left.discard(job_id)
                paid = self.book.jobs[job_id].state in PAID_FOR
                again: bool | None = True
                while again and not self.leaves() and self.long_due.pop(job_id, None) is not None:
                    looks += 1
                    again = self._one_look(job_id)
                    if again and self.book.jobs[job_id].state in LONG_STATES:
                        self.long_due[job_id] = (self.book.jobs[job_id].words, False)
                if again is None:
                    break
                left &= set(self.long_due)
            return looks
        finally:
            self.busy, self.moved, self._quiet = False, self.time.counted(), {}

    def _one_look(self, job_id: str) -> bool | None:
        """True: look again at once. None: the ledger does not answer."""
        try:
            again = self.look(job_id)
        except Unavailable as no:
            self.no_record(no.reason)
            self._later(job_id, 1)
            return None if no.reason == "LEDGER_SILENT" else False
        except BrokenLog:
            raise
        except Exception as exc:  # one job's programming error must not stop the others: health turns red
            self.errors[job_id] = type(exc).__name__
            self._failed[job_id] = self._failed.get(job_id, 0) + 1
            self._later(job_id, 60)
            if self._failed[job_id] >= FAILS:
                self._hold_for_an_error(self.book.jobs[job_id], type(exc).__name__)
            return False
        finally:
            self.moved = self.time.counted()
        self.errors.pop(job_id, None)
        self._failed.pop(job_id, None)
        return again


class _ForTheLongLane(Exception):
    """The next question of this look may take minutes: the other lane asks it."""


SHARED = (
    "refused",
    "pay_opened",
    "turned_away",
    "_no_record",
    "watch",
    "store_asked",
    "_strange",
    "next_look",
    "_misses",
    "_failed",
    "errors",
    "_stirred",
    "_own_link",
    "waits",
    "_read",
    "long_due",
    "first",
)


def _paid_first(j: Job) -> tuple[bool, str, str]:
    return j.paid_at is None, iso(j.paid_at) if j.paid_at else "", j.id


def _since(now: datetime, then: datetime | None) -> timedelta:
    """How long ago. Zero when the start has no sure time yet, or lies ahead after a small correction."""
    return timedelta(0) if then is None else max(now - then, timedelta(0))


def _begun(c: Call) -> bool:
    """A neighbour that said "later", or nothing, used up no try. An interrupted audit was begun; so was one whose answer
    this service could not write down (a crash), and there nobody knows more."""
    return c.answer != "later" or c.code in UNUSABLE


def _same(silent: str | None, who: str) -> bool:
    return silent == who or (who == "audit" and silent in SERVICES)


def _named(s: Silent, who: str) -> Silent:
    s.args = (s.code, who if len(s.args) < 2 else s.args[1])
    return s


def _form(body: Any, **fields: type) -> dict:
    """The named fields with exactly these types, or: no answer that can be read."""
    if not isinstance(body, dict) or any(type(body.get(k)) is not t for k, t in fields.items()):
        raise Silent("UNREADABLE")
    return body


def code_free(body: Any, name: str) -> str:
    """An id from outside that goes into the log: short and without spaces, so never a sentence."""
    v = body.get(name) if isinstance(body, dict) else None
    if not isinstance(v, str) or not 0 < len(v) <= 128 or not all(ch.isalnum() or ch in "._:-" for ch in v):
        raise Silent("UNREADABLE")
    return v


def _says_allow(a: Any, client: str) -> bool:
    if not isinstance(a, dict) or a.get("client_id") != client or a.get("lane") != "client":
        return False
    ruling = a.get("ruling_id")
    current = a.get("current") is True and a.get("seed_pinned") is True
    return a.get("decision") == "ALLOW" and current and isinstance(ruling, str) and bool(ruling)


def _is_draft(key: str) -> bool:
    """Other questions are asked in INVOICE too (is the store still readable?): they make no invoice."""
    return key.startswith(st.INVOICE + ":") and key.endswith(":invoice")


def _draft_id(j: Job, key: str) -> str:
    """The request id at Finance changes only when an invoice was made and voided. After a refusal it stays: if a former
    call did take effect after all, Finance answers with that invoice instead of refusing a second one."""
    made = sum(1 for k, c in j.calls.items() if _is_draft(k) and c.answer == "yes" and k != key)
    return f"{j.id}:invoice:{made}"


def _invoice_facts(a: dict) -> dict:
    return {"invoice": code_free(a, "invoice_id"), "invoice_sha": code_free(a, "content_sha256")}


def _cents(v: str) -> int:
    whole, _, part = v.partition(".")
    if not (whole.isascii() and whole.isdigit() and len(part) == 2 and part.isascii() and part.isdigit()):
        raise Silent("UNREADABLE")
    return int(whole) * 100 + int(part)


def _on_its_way(s: dict) -> bool:
    return s["page"] == "being_paid" or s["state"] == "on_its_way"


def _seen(s: dict) -> bool:
    return s["money_seen"] or s["state"] in ("here", "part", "extra", "disputed", "gone")


def _status_form(body: Any) -> dict:
    """A missing field, another type or a word we do not know: no answer. So it is never a yes."""
    s = _form(
        body,
        invoice_id=str,
        client_id=str,
        content_sha256=str,
        status=str,
        total=str,
        currency=str,
        deliver_ok=bool,
        state=str,
        money_seen=bool,
        refunded=str,
        charged_back=str,
        dispute=str,
        held=bool,
        page=str,
        second_payment_on_its_way=bool,
    )
    for name in ("total", "refunded", "charged_back"):
        _cents(s[name])
    if (
        s["status"] not in ("draft", "issued", "paid", "void")
        or s["state"] not in ("none", "on_its_way", "here", "part", "extra", "disputed", "gone", "unclear")
        or s["dispute"] not in ("none", "open")
        or s["page"] not in ("none", "open", "being_paid", "ended")
        or (s["deliver_ok"] and (s["state"] != "here" or s["dispute"] != "none" or s["held"]))
    ):
        raise Silent("UNREADABLE")
    return s
