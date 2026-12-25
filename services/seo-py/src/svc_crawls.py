"""A whole crawl comes in: open with its summary, send numbered pieces, finish (docs/adr/0017-amendments, SEO checks).

The same shut door and gates as every check (svc_checks.py). A crawl can hold names and reviews of real people, so the
waiting pieces live only in files that have no name: the system frees them when they are closed, and also when this
process is killed. They are closed on every way out: finish, stop, refusal, a full disk, a failed record, a stop switch,
expiry and shutdown. The log and the ledger hold hashes and counts, never a line of a page. An upload whose pieces are
gone is ``interrupted``: it is sent again as a new one."""

from __future__ import annotations

import base64
import binascii
import hashlib
import tempfile
import threading
from datetime import timedelta
from typing import BinaryIO

import crawl_contract
from clock import parse_iso
from crawl_contract import STREAMS, CrawlRefused
from envelope import sha
from errors import Conflict, Forbidden, Invalid, NotFound, Throttled, Unavailable
from ledger import LedgerQueryFailed, derived_id, payload_sha256
from reasons import R

PIECE_MAX = 90_000                          # bytes of one piece; the request limit is 128 KiB of base64 and JSON
PACKED_MAX = 40 * 1024 * 1024
PAGES_MAX = 5000                            # far above a small business's site
PER_DAY = 4                                 # a crawl, its correction and a second look; each may take minutes to judge
WAIT_S = 2 * 60 * 60                        # an upload not finished by then is dropped


class Pieces:
    """The waiting pieces of one upload, and the timer that ends their wait."""

    def __init__(self, folder: str | None, on_expiry):
        self.files: dict[str, BinaryIO] = {}
        try:
            for name in STREAMS:
                self.files[name] = tempfile.TemporaryFile(dir=folder, buffering=0)
        except OSError:
            self.close()
            raise
        self.timer = threading.Timer(WAIT_S, on_expiry)
        self.timer.daemon = True
        self.timer.start()

    def add(self, stream: str, data: bytes) -> None:
        if self.files[stream].write(data) != len(data):
            raise OSError("short write")

    def close(self) -> None:
        if timer := getattr(self, "timer", None):
            timer.cancel()
        for f in self.files.values():
            f.close()


class CrawlsMixin:
    def open_crawl(self, actor: str, tid: str, body: dict, andre: bool) -> dict:
        actor = "andre" if andre else actor
        rk = self.rk("crawl", tid, body)
        with self.lock:
            if prev := self._crawl_admitted(tid, actor, rk, body):
                return self.crawl_view(tid, prev[1])
            client = self._checks_client(self.tenants[tid], andre)
        activation = None if client is None else self._verify_compliance(client)
        with self.lock:
            if prev := self._crawl_admitted(tid, actor, rk, body):
                return self.crawl_view(tid, prev[1])
            self._same_client(tid, client)
            if any(c["tenant_id"] == tid and self._crawl_status(c) in ("open", "finishing")
                   for c in self.crawls.values()):
                raise Conflict(R("CRAWL_OPEN"))
            s = self._judged(crawl_contract.check_summary, body["summary"], self._domains(tid), self.now())
            if s["tenant"] != tid:
                raise Forbidden(R("CRAWL_OTHER_TENANT"))
            uid = derived_id("crl", tid, actor, rk)
            data = {"upload_id": uid, "tenant_id": tid, "client_id": client, "crawl_id": s["crawl_id"],
                    "finished_at": s["finished_at"], "complete": s["complete"], "summary_sha256": sha(s)}
            events = [("crawl_opened", f"crawl:{uid}", dict(data), (actor, rk))]
            if activation is not None:
                events.append(("compliance_activation_confirmed", f"crawl:{uid}", {
                    "upload_id": uid, "ruling_id": activation["ruling_id"],
                    "jurisdiction": activation["jurisdiction"]}, (actor, rk)))
            try:
                pieces = Pieces(self.settings.data_dir, lambda: self._drop_pieces(uid))
            except OSError:
                raise Unavailable(R("STORE_UNAVAILABLE")) from None
            try:
                self._commit("crawl_opened", self._req(data, actor, rk, body, uid), actor, evidence=events)
            except BaseException:
                pieces.close()
                raise
            self.crawl_pieces[uid], self.crawl_summaries[uid] = pieces, s
            return self.crawl_view(tid, uid)

    def add_crawl_piece(self, actor: str, tid: str, uid: str, body: dict) -> dict:
        try:
            data = base64.b64decode(body["data_b64"], validate=True)
        except (binascii.Error, ValueError):
            raise Invalid(R("CHUNK_INVALID")) from None
        if not 0 < len(data) <= PIECE_MAX:
            raise Invalid(R("CHUNK_INVALID"))
        with self.lock:
            c, rk, prev = self._crawl_step("crawl_piece", actor, tid, uid, body)
            if prev:
                return self.crawl_view(tid, uid)
            if body["seq"] != c["next_seq"]:
                raise Conflict(R("CHUNK_SEQ"))
            if c["bytes"] + len(data) > PACKED_MAX:
                self._end_crawl(actor, uid, "CRAWL_TOO_LARGE")
                raise Conflict(R("CRAWL_TOO_LARGE"))
            told = {"upload_id": uid, "seq": body["seq"], "stream": body["stream"], "bytes": len(data),
                    "piece_sha256": hashlib.sha256(data).hexdigest()}
            try:
                self.crawl_pieces[uid].add(body["stream"], data)
                self._commit("crawl_piece", self._req(told, actor, rk, body, uid), actor,
                             evidence=("crawl_piece_received", f"crawl:{uid}", dict(told), (actor, rk)))
            except OSError:
                self._drop_pieces(uid)
                raise Unavailable(R("STORE_UNAVAILABLE")) from None
            except BaseException:            # the record may still arrive later, so file and record could part ways
                self._drop_pieces(uid)
                raise
            return self.crawl_view(tid, uid)

    def finish_crawl(self, actor: str, tid: str, uid: str, body: dict) -> dict:
        with self.lock:
            c, rk, prev = self._crawl_step("crawl_finish", actor, tid, uid, body)
            if prev:
                return self.crawl_view(tid, uid)
            pieces, summary = self.crawl_pieces.pop(uid), self.crawl_summaries.pop(uid)
            pieces.timer.cancel()
            self.crawls_finishing.add(uid)
        try:
            if c["client_id"] is not None:
                self._verify_compliance(c["client_id"])
            refused, got = None, None
            try:
                got = self._read_crawl(pieces, summary, self._domains(tid))
                on_ledger = self._crawl_on_ledger(summary)
            except CrawlRefused as exc:
                refused = exc.code
            pieces.close()                                 # before the record: a failed record must not keep them
            with self.lock:
                self._gate()
                self._same_client(tid, c["client_id"])
                self.check_kill(tenant=tid, capability="checks", write=True)
                if refused:
                    self._end_crawl(actor, uid, refused)
                    raise Conflict(R(refused))
                data = {"upload_id": uid, "records": got.records, "pages": got.pages, "links": got.links,
                        "robots": got.robots, "on_ledger": on_ledger,
                        "oldest_page": got.oldest_page, "unanchored": got.unanchored,
                        "unknown_fields": list(got.unknown_fields)}
                self._commit("crawl_received", self._req(data, actor, rk, body, uid), actor,
                             evidence=("crawl_received", f"crawl:{uid}", dict(data), (actor, rk)))
                return self.crawl_view(tid, uid)
        finally:
            pieces.close()
            with self.lock:
                self.crawls_finishing.discard(uid)

    def _read_crawl(self, pieces: Pieces, summary: dict, domains: tuple) -> crawl_contract.Received:
        budget = [crawl_contract.UNPACKED_MAX]
        for f in pieces.files.values():
            f.seek(0)
        streams = [crawl_contract.unpacked(pieces.files[name], budget) for name in STREAMS]
        return crawl_contract.check_records(*streams, summary, domains, PAGES_MAX)

    def _crawl_on_ledger(self, summary: dict) -> bool:
        """Whether Arachne told the ledger that this crawl ended as the summary says. It proves the summary, not each
        page. A crawl it does not hold is still taken: the document says so."""
        want = payload_sha256(crawl_contract.end_on_ledger(summary))
        try:
            return any(e.get("event_type") == "crawl_finished" and e.get("subject_id") == summary["crawl_id"]
                       and e.get("payload_sha256") == want for e in self.rec.client.entries())
        except LedgerQueryFailed:
            raise Unavailable(R("LEDGER_UNAVAILABLE")) from None

    def stop_crawl(self, actor: str, tid: str, uid: str, body: dict) -> dict:
        """Dropping what waits is always possible: no switch or gate stands in its way, only the record of it."""
        with self.lock:
            c = self._crawl(tid, uid)
            self._drop_pieces(uid)
            rk = self.rk("crawl_stop", uid, body)
            if self._idem(actor, rk, body) or c["status"] != "open":
                return self.crawl_view(tid, uid)
            self._gate()
            self._end_crawl(actor, uid, "STOPPED", self._req({}, actor, rk, body, uid))
            return self.crawl_view(tid, uid)

    # ------------------------------------------------------------------ gates

    def _crawl_admitted(self, tid: str, actor: str, rk: str, body: dict) -> tuple | None:
        self._gate()
        self._get(self.tenants, tid, "TENANT_NOT_FOUND")
        self.check_kill(tenant=tid, capability="checks", write=True)
        if prev := self._idem(actor, rk, body):
            return prev
        since = self.now() - timedelta(days=1)
        if sum(c["tenant_id"] == tid and parse_iso(c["opened_at"]) > since for c in self.crawls.values()) \
                >= PER_DAY:
            raise Throttled(R("CRAWL_DAILY_LIMIT"))
        return None

    def _crawl_step(self, op: str, actor: str, tid: str, uid: str, body: dict) -> tuple[dict, str, tuple | None]:
        self._gate()
        c = self._crawl(tid, uid)
        self.check_kill(tenant=tid, capability="checks", write=True)
        rk = self.rk(op, uid, body)
        prev = self._idem(actor, rk, body)
        if prev is None and self._crawl_status(c) != "open":
            raise Conflict(R("CRAWL_NOT_OPEN"))
        return c, rk, prev

    def _crawl(self, tid: str, uid: str) -> dict:
        c = self.crawls.get(uid)
        if c is None or c["tenant_id"] != tid:
            raise NotFound(R("CRAWL_NOT_FOUND"))
        return c

    def _domains(self, tid: str) -> tuple[str, ...]:
        with self.lock:
            return tuple(self.tenants[tid]["domains"])

    def _same_client(self, tid: str, client: str | None) -> None:
        if client is not None and self.tenants[tid]["finance_client_id"] != client:
            raise Conflict(R("TENANT_FINANCE_CLIENT_CHANGED"))

    @staticmethod
    def _judged(check, *args):
        try:
            return check(*args)
        except CrawlRefused as exc:
            raise (Forbidden if exc.code == "DOMAIN_NOT_AUTHORIZED" else Invalid)(R(exc.code)) from None

    # ------------------------------------------------------------------ the ways out

    def _drop_pieces(self, uid: str) -> None:
        with self.lock:
            self.crawl_summaries.pop(uid, None)
            if pieces := self.crawl_pieces.pop(uid, None):
                pieces.close()

    def _drop_stopped_crawls(self) -> None:
        """After a switch was engaged, recorded or not; also at shutdown."""
        with self.lock:
            for uid in list(self.crawl_pieces):
                tid = self.crawls[uid]["tenant_id"]
                if self._closed or self.kill_code(tenant=tid, capability="checks", write=True):
                    self._drop_pieces(uid)

    def _end_crawl(self, actor: str, uid: str, reason: str, request: dict | None = None) -> None:
        self._drop_pieces(uid)
        told = {"upload_id": uid, "reason": reason}
        self._commit("crawl_ended", (request or {}) | told, actor,
                     evidence=("crawl_ended", f"crawl:{uid}", told, ("ended", uid)))

    # ------------------------------------------------------------------ replay and views

    def _a_crawl_opened(self, d, at):
        self.crawls[d["upload_id"]] = {k: d[k] for k in (
            "upload_id", "tenant_id", "client_id", "crawl_id", "finished_at", "complete", "summary_sha256")} | {
            "status": "open", "opened_at": at, "next_seq": 1, "bytes": 0, "received": None, "reason": None}

    def _a_crawl_piece(self, d, at):
        c = self.crawls[d["upload_id"]]
        c["next_seq"], c["bytes"] = d["seq"] + 1, c["bytes"] + d["bytes"]

    def _a_crawl_ended(self, d, at):
        self.crawls[d["upload_id"]].update(status="ended", reason=d["reason"])

    def _a_crawl_received(self, d, at):
        self.crawls[d["upload_id"]].update(status="received", received={k: d[k] for k in (
            "records", "pages", "links", "robots", "on_ledger", "oldest_page", "unanchored", "unknown_fields")})

    def _crawl_status(self, c: dict) -> str:
        if c["status"] != "open" or c["upload_id"] in self.crawl_pieces:
            return c["status"]
        return "finishing" if c["upload_id"] in self.crawls_finishing else "interrupted"

    def crawl_view(self, tid: str, uid: str) -> dict:
        with self.lock:
            c = self._crawl(tid, uid)
            return {k: v for k, v in c.items() if k != "client_id"} | {"status": self._crawl_status(c)}

    def crawls_view(self, tid: str) -> list:
        with self.lock:
            return [self.crawl_view(tid, uid) for uid, c in self.crawls.items() if c["tenant_id"] == tid][-1000:]
