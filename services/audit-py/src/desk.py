"""The audit desk: opens the data folder, checks it against the ledger, takes orders, takes Andre's four acts, runs
the worker.

This is the entry point of the first version. There is no HTTP route, no real neighbour and no deployment yet."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from typing import Any, Callable, Mapping

import at_the_button
import our_rules
import states as st
from book import Book, Job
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
from stop_switch import UNREADABLE as STOP_UNREADABLE
from store import DataDirLock, RecordLog
from ways_out import act, way
from without_ledger import OVER, WithoutLedger
from worker import BACK as PROVIDER_IS_BACK
from worker import BY_NAME, LONG, QUICK, SOW_OF, Worker

MAX_OPEN = 20
_CLIENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_PRICE = re.compile(r"[1-9][0-9]{0,6}\.[0-9]{2}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,99}\Z")
_EMAIL = re.compile(r"[^\s@<>,;:\"]{1,64}@[A-Za-z0-9.-]{1,190}\Z")
_REASON = re.compile(r"[A-Z][A-Z_]{2,40}\Z")
ACTS = {"continue": None, "stop": st.EV_STOP, "release": None, "reject": st.EV_REJECT, "seen": None}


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
        self.pay = PayLinks(self.worker, worker)
        self.teller = Teller(self.journal, self.book, near.mail, andre, self._stands)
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
            and _CLIENT.match(o["client_id"])
            and _PRICE.match(o["price"])
            and isinstance(contact, dict)
            and set(contact) == {"email"}
            and isinstance(contact["email"], str)
            and _EMAIL.match(contact["email"])
            and isinstance(o["facts"], dict)
            and not {"legal_documents", "sanctions_attestation_id"} & set(o["facts"])  # Legal's and Compliance's own
        )
        if not ok:
            raise Refused("ORDER_FORM")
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

    def cancel(self, job: str) -> None:
        """The client's wish. Before money it closes the job; afterwards Andre decides."""
        with self.journal.lock:
            self.journal.settle()
            j = self._job(job)
            if not j.ended and not j.cancelled:
                self.journal.commit("cancel", {"job": job})
        self.nudge(job)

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
        request: str | None = None,
    ) -> bool:
        """Every act says what it is for: the ``move`` and its own ``number`` from the screen (``view``), the report
        he looked at (``sha256``) for release and reject, the ``hold`` for continue, the ``finding`` for
        seen (money that moved after the end). The last act sent again is
        already recorded; one that was overtaken by a later act is dead. True: it was done before."""
        self.founder.verify(token)
        if what not in ACTS or not isinstance(reason, str) or not _REASON.match(reason):
            raise Refused("ACT_FORM")
        data = {"act": what, "sha256": sha256, "hold": hold, "finding": finding, "reason": reason}
        with self.journal.lock:
            done, mark = self._request(job, request, {**data, "move": move, "number": number})
            if done:
                return True
            j = self._numbered(job, move, number, data)
            if j is None:
                return True
            if (finding is not None) != (what == "seen"):
                raise Refused("ACT_FORM")
            if what == "seen" and (type(finding) is not int or finding != j.finding):
                raise Refused("ANOTHER_FINDING")
            event = ACTS[what]
            if event and isinstance(st.outcome(j.state, event), st.Refuse):
                raise Refused("NOT_IN_THIS_STATE")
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
            if what == "continue" and (type(hold) is not int or j.hold is None or hold != j.hold_no):
                raise Refused("ANOTHER_HOLD")
            if what == "stop" and j.state in (st.REFUND_DUE, st.CLOSING) and reason == "NO_REASON_GIVEN":
                raise Refused("REASON_NEEDED")
            if what != "continue" and j.act and j.act.what == "stop":
                raise Refused("ALREADY_STOPPED")
            self.journal.commit("act", {"job": job, "n": move, "number": number, **data, **mark})
            self.nudge(job)
        return False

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
        email: str,
        reason: str,
        *,
        number: int,
        request: str | None = None,
    ) -> bool:
        """Andre's fifth act. From now on every message goes to ``email``. If the report was already sent, its link ends
        and a new one goes out, after all gates were asked again. The address is kept in a file, never in the log."""
        self.founder.verify(token)
        if not isinstance(reason, str) or not _REASON.match(reason):
            raise Refused("ACT_FORM")
        if not isinstance(email, str) or not _EMAIL.match(email):
            raise Refused("ADDRESS_FORM")
        with self.journal.lock:
            done, mark = self._request(job, request, {"email": email, "reason": reason, "move": move, "number": number})
            if done:
                return True
            try:
                same = self.worker._address(self._job(job)) == email
                j = self._numbered(job, move, number, {"act": None, "reason": reason} if same else {"another": True})
                if j is None:
                    return True
                if isinstance(st.outcome(j.state, st.EV_ADDRESS), st.Refuse):
                    raise Refused("NOT_IN_THIS_STATE")
                if j.stopped:
                    raise Refused("ALREADY_STOPPED")
                if same:
                    raise Refused("SAME_ADDRESS")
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

    def _stands(self, job: str | None, cause: str) -> tuple[str | None] | None:
        """Does the view still show this cause, and its detail? A job that was not looked at since the start: nobody
        knows, so no."""
        if job is None:  # of the desk, not of an order
            if cause in OVER.values() or (cause == STOP_UNREADABLE and self._stop_trouble()):
                return (None,)
            rules = our_rules.which(self.book, cause)
            return (rules,) if rules else None
        if job in self.book.lost.orders:
            return (STATES[self.book.lost.orders[job][2]],) if cause == "ORDER_LOST" else None
        if job not in self.book.jobs:
            return None
        j = self.book.jobs[job]
        if j.at_rest or job not in self.worker.waits:
            return (self.worker.why_not(j),) if cause == "STORE_CANNOT_BE_READ" else None
        if cause == PROVIDER_IS_BACK:  # it happened once, and stays true
            return ((j.was_silent or "").upper() or None,)
        if cause == "PROVIDER_SILENT" and j.silent is not None:
            return (j.silent.upper(),)  # which service
        if cause == j.hold:
            return (j.hold_detail,)
        if cause == "STORE_CANNOT_BE_READ":
            return (self.worker.why_not(j),)
        if cause == "STORE_REFUSED_AT_PAYMENT" and cause in self.worker.waits[job]:
            return (at_the_button.why(j),)
        return (None,) if cause in self.worker.waits[job] else None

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
            "address_corrected": j.addresses,
            "payment": seen(j),
            "left": left(j),
        }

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
            "open": sum(j.open for j in list(self.book.jobs.values())),
        }


__all__ = ["AuditDesk", "BrokenLog"]
