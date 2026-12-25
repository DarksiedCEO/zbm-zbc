"""The audit desk: opens the data folder, checks it against the ledger, takes orders, takes Andre's four acts, runs
the worker.

This is the entry point of the first version. There is no HTTP route, no real neighbour and no deployment yet."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from datetime import timedelta
from typing import Any, Callable, Mapping

import at_the_button
import intake
import money_line
import order_number
import our_rules
import states as st
from book import Book, Job
from causes import ONCE
from clock import Clock, ClockUnsure, Timekeeper
from errors import BrokenLog, Refused, Unavailable
from founder import FounderGate
from journal import Journal
from ledger import Ledger, canonical
from links import ReportLinks
from pay_link import PayLinks, left, seen
from plain_words import STATES
from ports import Neighbours, No, Silent
from settings import Settings
from tell_andre import Teller
from stop_switch import THIS
from store import DataDirLock, RecordLog
from ways_out import act, way
from without_ledger import WithoutLedger
from worker import BACK as PROVIDER_IS_BACK
from worker import BY_NAME, LONG, QUICK, SOW_OF, Worker

MAX_OPEN = 20
_PRICE = re.compile(r"[1-9][0-9]{0,6}\.[0-9]{2}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,99}\Z")
_REASON = re.compile(r"[A-Z][A-Z_]{2,40}\Z")
SILENT_FOR = timedelta(hours=1)
ACTS = {
    "continue": None,
    "stop": st.EV_STOP,
    "close": st.EV_CLOSE,
    "release": None,
    "reject": st.EV_REJECT,
    "seen": None,
}


class AuditDesk:
    def __init__(
        self,
        data_dir: str,
        ledger: Ledger,
        near: Neighbours,
        founder: FounderGate,
        clock: Clock,
        prices: Mapping[str, str],
        killed: Callable[[str], bool] = lambda job: False,
        *,
        link_key: bytes,
        settings: Settings = Settings(),
        restored_from: str | None = None,  # the backup this folder was restored from (``restored.py``)
        andre: str | None = None,  # his address: without it he is told nothing, and ``health`` says so
    ):
        self.founder, self.near, self.prices = founder, near, dict(prices)
        self._dir_lock = DataDirLock(data_dir)
        try:
            self.log = RecordLog(data_dir)
            self.book = Book()
            self.journal = Journal(self.log, ledger, self.book.apply, Timekeeper(clock), restored_from)
            self.links = ReportLinks(self.book, self.journal, near.files, link_key)
            try:
                self.journal.check()
            except Unavailable:
                pass  # it starts, does nothing and serves nothing, says so in ``health``, and asks again at each tick
        except BaseException:
            self._dir_lock.release()
            raise

        def worker() -> Worker:
            return Worker(self.journal, self.book, near, self.links, killed, settings)

        self.worker = worker()
        self._new_worker = worker  # for a read on another thread: it shares the log and the neighbours, and no memory
        self.pay = PayLinks(self.worker, worker)
        self.teller = Teller(
            self.journal, self.book, near.mail, andre, self._is_so, self._facts, lambda job: self._main.look_now(job)
        )
        self.without_ledger = WithoutLedger(near.mail, andre)
        self._killed = killed
        self._one_worker = threading.Lock()
        self._main = self.worker

    def close(self) -> None:
        # a record that is being written is finished first: afterwards the folder may have a new owner
        with self.journal.lock:
            self.log.closed = True
            self._dir_lock.release()

    # ---- orders
    def take(self, order: Any) -> str:
        """The same order again is the same job, also after its end: ``view`` says in which state it is. Returns the job
        id."""
        try:
            return self._take(order)
        except Refused as no:
            if no.reason != "ORDER_FORM":  # an order somebody meant: Andre hears how many, and why
                self.worker.refused[no.reason] = self.worker.refused.get(no.reason, 0) + 1
            raise

    def _take(self, order: Any) -> str:
        clean = self._order(order)
        job = "aj-" + hashlib.sha256(clean["order_id"].encode()).hexdigest()[:32]
        with self.journal.lock:
            self.journal.settle()
            known = self.book.jobs.get(job)
            if known:
                kept = self._kept_order(known)
                same = (known.client, known.product) == (clean["client_id"], clean["product"])
                if not same or (kept is not None and kept != clean):
                    raise Refused("ORDER_ID_USED")
                return job
            others = (*self.book.jobs, *self.book.lost.orders)
            if any(i != job and order_number.of(i) == order_number.of(job) for i in others):
                raise Refused("ORDER_NUMBER_USED")
            if any(c == clean["client_id"] and i != job for i, (_, c, _) in self.book.lost.orders.items()):
                raise Refused("CLIENT_HAS_A_LOST_ORDER")
            open_ = [j for j in list(self.book.jobs.values()) if j.open]
            if any(j.client == clean["client_id"] for j in open_):
                raise Refused("CLIENT_HAS_AN_OPEN_JOB")
            if len(open_) >= MAX_OPEN:
                raise Refused("TOO_MANY_OPEN_JOBS")
            self.worker._strange.pop(job, None)  # what the tidying saw of it before is not this intake
            try:
                kept = self.near.files.put(job, "order", canonical({"nonce": secrets.token_hex(16), "body": clean}))
            except Silent:
                raise Unavailable("FILES_SILENT") from None
            except No as n:
                raise Refused(n.code) from None
            self.journal.commit(
                "job_taken",
                {
                    "job": job,
                    "order_id": clean["order_id"],
                    "client": clean["client_id"],
                    "product": clean["product"],
                    "order_sha256": kept,
                },
            )
            return job

    def _kept_order(self, j: Job) -> dict | None:
        """None: deleted at the end of the job, so there is nothing left to compare with."""
        try:
            return json.loads(self.near.files.get(j.id, "order", j.order_sha))["body"]
        except No:
            if not j.open:
                return None
            raise Unavailable("FILE_GONE") from None
        except Silent:
            raise Unavailable("FILES_SILENT") from None

    def _order(self, o: Any) -> dict:
        if not isinstance(o, dict) or set(o) != {"order_id", "client_id", "product", "price", "contact", "facts"}:
            raise Refused("ORDER_FORM")
        contact = o["contact"]
        ok = (
            all(isinstance(o[k], str) for k in ("order_id", "client_id", "product", "price"))
            and _ID.match(o["order_id"])
            and _PRICE.match(o["price"])
            and isinstance(contact, dict)
            and set(contact) == {"email"}
            and isinstance(o["facts"], dict)
            and intake.is_finite(o)
            and not {"legal_documents", "sanctions_attestation_id"} & set(o["facts"])  # Legal's and Compliance's own
        )
        if not ok:
            raise Refused("ORDER_FORM")
        if not intake.is_client(o["client_id"]):
            raise Refused("CLIENT_ID_FORM")
        if not intake.is_address(contact["email"]):
            raise Refused("ADDRESS_FORM")
        said = [o["facts"].get("flags"), o["facts"].get("claims")]
        if not all(isinstance(v, dict) and v and None not in v.values() for v in said) or None in o["facts"].values():
            raise Refused("CLIENT_STATEMENT_MISSING")  # a question back to the client: never a value of ours
        if o["product"] not in SOW_OF or o["product"] not in self.near.audits:
            raise Refused("PRODUCT_NOT_SOLD")
        if self.prices.get(o["product"]) != o["price"]:
            raise Refused("NOT_THE_FIXED_PRICE")
        try:
            clean = json.loads(canonical(o))
        except (TypeError, ValueError):
            raise Refused("ORDER_FORM") from None
        if len(canonical(clean)) > 60_000:
            raise Refused("ORDER_FORM")
        return clean

    def cancel(self, job: str) -> bool:
        """The client's wish. Before money it closes the job; afterwards Andre decides. True: it was written "
        "down now."""
        new = False
        with self.journal.lock:
            self.journal.settle()
            j = self._job(job)
            if not j.ended and not j.cancelled:
                self.journal.commit("cancel", {"job": job})
                new = True
        self.nudge(job)
        return new

    # ---- Andre
    def act(
        self,
        token: str | None,
        what: str,
        job: str,
        move: int,
        *,
        number: int,
        sha256: str | None = None,
        hold: int | None = None,
        finding: int | None = None,
        reason: str = "NO_REASON_GIVEN",
        sum: str | None = None,
        complete: str | None = None,
        request: str | None = None,
    ) -> bool:
        """Every act says what it is for: the ``move`` and its own ``number`` from the screen (``view``), the report
        he looked at (``sha256``) for release and reject, the ``hold`` for continue, the ``finding`` for
        seen (money that moved after the end), the ``sum`` for a close while something of the client may be here, the
        report's own word (``complete``) for the release of one that judged nothing. The last act sent again is
        already recorded; one that was overtaken by a later act is dead. True: it was done before."""
        self.founder.verify(token)
        if what == "close" and reason in ("", "NO_REASON_GIVEN"):
            raise Refused("REASON_NEEDED")
        if what not in ACTS or not isinstance(reason, str) or not _REASON.match(reason):
            raise Refused("ACT_FORM")
        data = {"act": what, "sha256": sha256, "hold": hold, "finding": finding, "reason": reason}
        needs = self._sum_to_close(job, move) if what == "close" else None
        more = {k: v for k, v in (("sum", sum), ("complete", complete)) if v is not None}
        with self.journal.lock:
            done, mark = self._request(job, request, {**data, **more, "move": move, "number": number})
            if done:
                return True
            j = self._numbered(job, move, number, data)
            if j is None:
                return True
            if (finding is not None) != (what == "seen"):
                raise Refused("ACT_FORM")
            if what == "seen" and (type(finding) is not int or finding != j.finding):
                raise Refused("ANOTHER_FINDING")
            if what == "stop" and j.stopped:
                raise Refused("ALREADY_STOPPED")
            if what == "stop" and j.state in (st.CLOSING, st.REFUND_DUE):
                raise Refused("ALREADY_CLOSING")
            event = ACTS[what]
            if event and isinstance(st.outcome(j.state, event), st.Refuse):
                raise Refused("NOT_IN_THIS_STATE")
            if (sum is not None and what != "close") or (complete is not None and what != "release"):
                raise Refused("ACT_FORM")
            on_report = what in ("release", "reject")
            if (sha256 is not None and not on_report) or (hold is not None and what != "continue"):
                raise Refused("ACT_FORM")
            if on_report:
                if j.state != st.RELEASE:
                    raise Refused("NOT_IN_THIS_STATE")
                if not j.report_sha or sha256 != j.report_sha:
                    raise Refused("ANOTHER_REPORT")
                if what == "reject" and j.rejects >= 2:
                    raise Refused("REJECTED_TWICE")
                if what == "release" and j.complete == "no" and complete != "no":
                    raise Refused("REPORT_JUDGED_NOTHING")
            if what == "continue" and (type(hold) is not int or j.hold is None or hold != j.hold_no):
                raise Refused("ANOTHER_HOLD")
            if needs is not None and sum != needs:
                raise Refused("SUM_NEEDED")
            if what != "continue" and j.act and j.act.what in ("stop", "close"):
                raise Refused("ALREADY_STOPPED")
            self.journal.commit("act", {"job": job, "n": move, "number": number, **data, **mark})
            self.nudge(job)
        return False

    def _sum_to_close(self, job: str, move: int) -> str | None:
        """The price that he types to close an order while something of the client is here, on its way, or not known."""
        j = self._job(job)
        if j.state not in (st.CLOSING, st.REFUND_DUE) or move != j.n:
            return None  # refused, or answered, for another reason
        if self.money(j) in money_line.NOTHING_HERE:
            return None
        try:
            kept = self._kept_order(j)
        except Unavailable:  # a damaged file keeps no order open for ever
            kept = None
        return kept["price"] if kept else self.prices.get(j.product)

    def money(self, j: Job) -> str:
        """The word about its money, read now (``money_line``)."""
        return self._new_worker().money_now(j)

    def _request(self, job: str, request: str | None, body: dict) -> tuple[bool, dict]:
        """(was it done before?, what its record keeps). The same id with other content is refused. The content is kept
        as a sealed mark: it can hold an address."""
        if request is None:
            return False, {}
        if not isinstance(request, str) or not _ID.match(request):
            raise Refused("ACT_FORM")
        try:
            mark = self.links.seal(canonical(body).decode())
        except (TypeError, ValueError):
            raise Refused("ACT_FORM") from None
        self.journal.settle()
        known = self._job(job).requests.get(request)
        if known is not None and known != mark:
            raise Refused("REQUEST_ID_USED")
        return known is not None, {"request": [request, mark]}

    def _numbered(self, job: str, move: int, number: int, data: dict) -> Job | None:
        """The job, when this is a new act on the present screen. None: it is the last act once more."""
        if type(move) is not int or type(number) is not int:
            raise Refused("ACT_FORM")
        self.journal.settle()
        j = self._job(job)
        last = j.last_act or {}
        if number == j.acts and last.get("n") == move and all(last.get(k) == v for k, v in data.items()):
            return None
        if number != j.acts + 1:
            raise Refused("OLD_ACT")
        if move != j.n:
            raise Refused("OLD_MOVE_NUMBER")
        if j.ended and data.get("act") != "seen":
            raise Refused("NOT_IN_THIS_STATE")
        return j

    def correct_address(
        self,
        token: str | None,
        job: str,
        move: int,
        email: str | None,
        reason: str,
        *,
        number: int,
        request: str | None = None,
    ) -> bool:
        """Andre's fifth act. From now on every message goes to ``email``. If the report was already sent, its link ends
        and a new one goes out, after all gates were asked again. The address is kept in a file, never in the log.
        ``email`` None: the address stays, and only the report's link is made anew, because the old one has ended."""
        self.founder.verify(token)
        if not isinstance(reason, str) or not _REASON.match(reason):
            raise Refused("ACT_FORM")
        if email is not None and not intake.is_address(email):
            raise Refused("ADDRESS_FORM")
        with self.journal.lock:
            done, mark = self._request(job, request, {"email": email, "reason": reason, "move": move, "number": number})
            if done:
                return True
            try:
                now = self.worker._address(self._job(job))
                same, email = email in (None, now), email or now
                j = self._numbered(job, move, number, {"act": None, "reason": reason} if same else {"another": True})
                if j is None:
                    return True
                if isinstance(st.outcome(j.state, st.EV_ADDRESS), st.Refuse):
                    raise Refused("NOT_IN_THIS_STATE")
                if j.stopped:
                    raise Refused("ALREADY_STOPPED")
                if same and reason != "NEW_LINK":
                    raise Refused("SAME_ADDRESS")
                if same and not self.link_is_over(j):
                    raise Refused("LINK_STILL_WORKS" if j.state == st.DELIVERED else "NOT_IN_THIS_STATE")
                self.not_over(j)
                body = {"nonce": secrets.token_hex(16), "body": {"email": email}}
                kept = self.near.files.put(job, "contact", canonical(body))
            except Silent:
                raise Unavailable("FILES_SILENT") from None
            except No as n:
                raise Refused(n.code) from None
            data = {"job": job, "n": move, "number": number, "contact": kept, "reason": reason, **mark}
            self.not_over(j)  # the file took its time: the record is made in time, or not at all
            self.journal.commit("address", data)
            self.nudge(job)
        return False

    def link_is_over(self, j: Job) -> bool:
        """He has had his report, and its link does not open it any more: Andre may give a new one."""
        try:
            if j.state != st.DELIVERED or self.worker.kept_for(j) < timedelta(days=2):
                return False
            return not (j.link_lives and self.worker.now() < j.link.expires_at)
        except ClockUnsure:
            return False

    def settle_lost(self, token: str | None, job: str) -> bool:
        """An order that went with the disk, and that nobody will enter again. Not while Finance has an invoice for it
        that can be paid, or was. True: it is off the list already."""
        self.founder.verify(token)
        with self.journal.lock:
            self.journal.settle()
            if job not in self.book.lost.orders:
                return True
        try:
            for k in range(10):
                found = self.near.finance.find(f"{job}:invoice:{k}")
                if found.get("found") is False:
                    break
                s = self.near.finance.status(found["invoice_id"])
                if s.get("status") != "void" or s.get("money_seen") is not False:
                    raise Refused("LOST_ORDER_HAS_AN_INVOICE")
        except No:
            raise Refused("LOST_ORDER_HAS_AN_INVOICE") from None
        except (Silent, KeyError):
            raise Unavailable("FINANCE_SILENT") from None
        self.journal.commit("lost_settled", {"job": job}, lambda: job in self.book.lost.orders)
        return False

    def not_over(self, j: Job) -> None:
        """The moment that ends something counts by the clock, not by the next look, which may be a day away."""
        try:
            if self.worker.keeping_is_over(j):
                raise Refused("FILES_ARE_DELETED")
            if self.worker.order_is_over(j):
                raise Refused("ORDER_IS_OVER")
        except ClockUnsure:
            raise Unavailable("CLOCK_UNSURE") from None

    def _job(self, job: str) -> Job:
        j = self.book.jobs.get(job)
        if j is None:
            raise Refused("NO_SUCH_JOB")
        return j

    # ---- running
    def nudge(self, job: str) -> None:
        """An event, a mail, a tap: look sooner. It says nothing about what is true."""
        self.worker.stir(job)

    def beside(self) -> list[Callable[[], None]]:
        """From now on the work is done in three lanes, each in a thread of its own, so that what protects money never
        waits behind a store read. ``tick`` is then the quick one: every gate, stop, cancel, switch, last day, the closing
        of pages, all mails. The two others are given back here: the long questions (stores, scans, reports), and the one
        of every ten minutes whether we are ready. An order is looked at by one lane at a time (``Book.lock_of``)."""
        self._main, long, watch = (self.worker.for_lane(n) for n in (QUICK, LONG, "watch"))

        def ask_long() -> None:
            if self.journal.checked and not long.leaves():
                long.long_looks()
            long.moved = self.journal.time.counted()

        def keep_watch() -> None:
            if self.journal.checked and not watch.leaves():
                watch.watch.tick(watch)
            watch.moved = self.journal.time.counted()

        return [ask_long, keep_watch]

    def tick(self) -> int:
        """Everything, one thing after the other; or the quick lane (``beside``)."""
        with self._one_worker:
            return self._tick(self._main)

    def _tick(self, worker: Worker) -> int:
        if not self.journal.checked:
            try:
                self.journal.check()
            except Unavailable as no:
                self.worker.no_record(no.reason)
                self._without_ledger()
                return 0
        looks = worker.tick()
        self.teller.tick()
        self._without_ledger()
        return looks

    def _without_ledger(self) -> None:
        """The one mail to Andre that needs no record, and the record of it when one can land again."""
        now = self.journal.time.counted()
        why = self.worker.nothing_lands()
        due = self.without_ledger.tick(why, now, f"{self.journal.branch}:{len(self.log)}")
        if why is None:
            try:
                if due:
                    day = self.journal.time.now().date().isoformat()
                    self.journal.commit("desk_alert", {**due, "day": day})
                self.without_ledger.is_over()
            except (Unavailable, ClockUnsure):
                pass  # the next round

    def _is_so(self, job: str | None, cause: str) -> bool:
        """Is it to be told? From the last look, without asking anybody. An order that was not looked at
        since the start:
        nobody knows, so not yet. Every cause of the desk is, also one that nobody has written words for."""
        if job is None:
            if cause in (our_rules.IS_OVER, our_rules.ENDS_SOON):
                return our_rules.which(self.book, cause) is not None
            return cause in ONCE or cause in self.book.desk_stands
        if job in self.book.lost.orders:
            return cause == "ORDER_LOST"
        j = self.book.jobs.get(job)
        if j is None or cause == "ORDER_LOST":
            return False
        if cause in ONCE:
            return True
        if j.at_rest or job not in self.worker.waits:
            return False
        if cause not in j.stands:  # by the log it is over, or another cause has taken its place
            return False
        return (
            cause == j.hold or cause in self.worker.waits[job] or (cause == "PROVIDER_SILENT" and j.silent is not None)
        )

    def _stands(self, job: str | None, cause: str) -> tuple[str | None] | None:
        """The detail of a cause that stands; None: it does not."""
        return (self._detail(self.book.jobs.get(job or ""), cause, job),) if self._is_so(job, cause) else None

    def _facts(self, job: str | None, cause: str) -> list:
        """For a mail that goes out now: the cause, its detail, the word about the money, and whether the days run."""
        if job is None or job not in self.book.jobs:
            return [cause, self._detail(None, cause, job), None, True]
        j = self.book.jobs[job]
        return [cause, self._detail(j, cause, job), self.worker.money_now(j), self.worker.days_run(j)]

    def _detail(self, j: Job | None, cause: str, job: str | None = None) -> str | None:
        """What the cause alone does not say: which one, or what is possible in the state of now."""
        if j is None:
            if job is not None:
                return STATES[self.book.lost.orders[job][2]]
            if cause == "CLOCK_UNSURE":
                return "OVER" if self.journal.time.sure else None
            if cause == "RESTORED":
                return "SAME_NIGHT" if self.book.lost.same_night else None
            return our_rules.which(self.book, cause)
        if cause == PROVIDER_IS_BACK:
            return (j.was_silent or "").upper() or None
        if cause == "PROVIDER_SILENT":
            return j.silent.upper() if j.silent else None  # which service
        if cause == "CLIENT_CANCELS":
            return "DELIVERED" if j.state == st.DELIVERED else None
        if cause == "SECOND_PAYMENT_ON_ITS_WAY":
            return "PAYMENT" if j.state == st.PAYMENT else None
        if cause == "REPORT_NEEDS_ANDRE":
            if j.complete == "no":
                return "NOTHING_JUDGED"
            if j.complete == "partly":
                return "PARTLY_AND_REJECTED_TWICE" if j.rejects >= 2 else "PARTLY"
            return "REJECTED_TWICE" if j.rejects >= 2 else "COMPLETE" if j.complete == "yes" else None
        if cause == j.hold:
            return j.hold_detail
        if cause == "STORE_CANNOT_BE_READ":
            return self.worker.why_not(j)
        return at_the_button.why(j) if cause == at_the_button.REFUSED else None

    def shows(self, j: Job) -> list[list]:
        """What his list says of an order: [cause, detail, do its days run]."""
        waits = [] if j.at_rest else list(self.worker.waits.get(j.id, []))
        also = [c for c in waits if not j.hold or c != j.hold_detail]  # the hold says that one already
        run = self.worker.days_run(j)
        return [[c, self._detail(j, c), run] for c in dict.fromkeys([*([j.hold] if j.hold else []), *also])]

    def view(self, job: str) -> dict:
        """What a screen shows: codes and numbers, nothing private."""
        j = self._job(job)
        causes = [] if j.at_rest else list(self.worker.waits.get(j.id, []))
        if j.hold:
            causes.insert(0, j.hold)
        ways = {c: way(c) for c in causes}
        if j.hold and j.hold_detail in BY_NAME:  # "INVOICE_REFUSED" would send Andre to Finance
            ways[j.hold] = way(j.hold_detail)
        return {
            "job": j.id,
            "state": j.state,
            "move": j.n,
            "stopped": j.stopped,
            "hold": j.hold,
            "hold_detail": j.hold_detail,
            "stop_switch": self._stop_switch(j.id),
            "hold_number": j.hold_no if j.hold else None,
            "finding": j.finding,
            "next_act": j.acts + 1,
            "waits_for": [] if j.at_rest else list(self.worker.waits.get(j.id, [])),
            "ways_out": {c: {"needs": w.needs, "looks_again": w.again} for c, w in ways.items()},
            "ends_with": act(j.state, j.finding is not None),
            "report_sha256": j.report_sha,
            "report_complete": j.complete,
            "address_corrected": j.addresses,
            "payment": seen(j),
            "left": left(j),
        }

    def silent(self) -> list[str]:
        """The services that an open order has waited for, for more than an hour."""
        if not self.worker.time.sure:
            return []
        now = self.worker.now()
        waits = [j for j in list(self.book.jobs.values()) if j.silent and not j.ended]
        return sorted({j.silent for j in waits if j.silent_since and now - j.silent_since >= SILENT_FOR})

    def _stop_switch(self, job: str) -> str | None:
        """Which emergency switch holds this order: its own, the one for every order, or one that nobody can read."""
        holds = getattr(self._killed, "holds", None)
        return holds(job) if holds else THIS if self._killed(job) else None

    def _stop_trouble(self) -> str | None:
        return getattr(self._killed, "trouble", lambda: None)()

    def health(self) -> dict:
        why = (
            self.journal.broken
            or ("LOG_WRITE_FAULT" if self.log.fault else None)
            or ("NOT_CHECKED_YET" if not self.journal.checked else None)
            or ("CLOCK_UNSURE" if not self.worker.time.sure else None)
            or self._stop_trouble()
            or self.worker.standing()
            or self.teller.trouble()
        )
        return {
            "ok": why is None and not self.worker.errors,
            "why": why,
            "restart": why == "WORKER_STANDS",  # only then can a new process help; every other red is for a person
            "ledger": getattr(self.journal.ledger, "why", "") or None,
            "tells_andre": self.teller.to is not None,
            "errors": dict(self.worker.errors),
            "silent": self.silent(),
            "open": sum(j.open for j in list(self.book.jobs.values())),
        }


__all__ = ["AuditDesk", "BrokenLog"]
