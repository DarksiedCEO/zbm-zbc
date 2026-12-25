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
import logging
import tempfile
import threading
from datetime import timedelta
from typing import BinaryIO

import crawl_contract
import crawl_report
import crawl_rules
import crawl_today
from annex_store import KEEP_DAYS
from checks import FIRST_PARTY
from clock import parse_iso
from crawl_contract import STREAMS, CrawlRefused
from envelope import sha
from errors import Conflict, Forbidden, Invalid, NotFound, Throttled, Unavailable
from ledger import LedgerQueryFailed, derived_id, payload_sha256
from reasons import R
from svc_audits import _where

log = logging.getLogger("seo.crawls")
PIECE_MAX = 90_000                          # bytes of one piece; the request limit is 128 KiB of base64 and JSON
PACKED_MAX = 40 * 1024 * 1024
PAGES_MAX = 5000                            # far above a small business's site; devtools/crawl_size.py has the cost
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
                    "finished_at": s["finished_at"], "complete": s["complete"], "summary_sha256": sha(s),
                    "record_is_complete": body["record_is_complete"]}
            events = [("crawl_opened", f"crawl:{uid}", dict(data), (actor, rk))]
            if activation is not None:
                events.append(("compliance_activation_confirmed", f"crawl:{uid}", {
                    "upload_id": uid, "ruling_id": activation["ruling_id"],
                    "jurisdiction": activation["jurisdiction"]}, (actor, rk)))
            self._sweep_annexes()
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
            record = self.entity_for_tenant(tid)
            pieces.timer.cancel()
            self.crawls_finishing.add(uid)
        try:
            if c["client_id"] is not None:
                self._verify_compliance(c["client_id"])
            refused, data = None, None
            try:
                data = self._judge_crawl(uid, c, pieces, summary, record)
            except CrawlRefused as exc:
                refused = exc.code
            except OSError:
                raise Unavailable(R("STORE_UNAVAILABLE")) from None
            pieces.close()                                 # before the record: a failed record must not keep them
            with self.lock:
                self._gate()
                self._same_client(tid, c["client_id"])
                self.check_kill(tenant=tid, capability="checks", write=True)
                if refused:
                    self._end_crawl(actor, uid, refused)
                    raise Conflict(R(refused))
                if self.entity_for_tenant(tid) != record:
                    raise Conflict(R("ENTITY_VERSION_STALE"))
                check = data["check"]
                proof = {k: v for k, v in data.items() if k != "check"} | {
                    "check_id": check["check_id"], "result_sha256": check["result_sha256"],
                    "outcome": check["result"]["outcome"], "annex": check["result"]["annex"]}
                self._commit("crawl_received", self._req(data, actor, rk, body, uid), actor,
                             evidence=("crawl_received", f"crawl:{uid}", proof, (actor, rk)))
                return self.crawl_view(tid, uid)
        finally:
            pieces.close()
            with self.lock:
                self.crawls_finishing.discard(uid)
                if c["status"] != "received":
                    self.annexes.drop(uid)

    def _judge_crawl(self, uid: str, c: dict, pieces: Pieces, summary: dict, record: dict | None) -> dict:
        """Read twice: once to see that the crawl is whole and this client's, once to judge it."""
        got = crawl_contract.check_records(*self._streams(pieces), summary, self._domains(c["tenant_id"]),
                                           PAGES_MAX)
        pages, links, robots = self._streams(pieces)
        held, joined = [crawl_contract.slim(r) for r in pages], [crawl_contract.slim_link(r) for r in links]
        client, compared = _client_facts(record) if c["record_is_complete"] else (crawl_rules.Client(), None)
        try:
            results = [crawl_rules.judge(held, joined, summary, client),
                       crawl_today.judge(held, joined, robots, summary)]
        except (LookupError, TypeError, AttributeError, ValueError) as exc:
            if isinstance(exc, CrawlRefused):
                raise
            # a record that lacks what the contract promises inside ``extract``; only the place is logged, never a value
            log.error("a crawl could not be judged: %s at %s", type(exc).__name__, _where(exc))
            raise CrawlRefused("CRAWL_RECORD_INVALID") from None
        shown = crawl_report.Shown()
        annex = self.annexes.write(uid, crawl_report.files(crawl_report.annex(results, shown)))
        told = {"crawl_id": summary["crawl_id"], "day": summary["finished_at"][:10], "complete": summary["complete"],
                "pages": got.pages, "pages_read": summary["pages"], "oldest_page": got.oldest_page,
                "on_ledger": self._crawl_on_ledger(summary)}
        result = crawl_report.record(results, told, compared, annex, shown.withheld)
        check = {"check_id": derived_id("chk", c["tenant_id"], "crawl", uid), "tenant_id": c["tenant_id"],
                 "kind": crawl_report.KIND, "source": "own_crawler", "observed_on": told["day"],
                 "input_sha256": c["summary_sha256"], "result": result, "result_sha256": sha(result),
                 "record_version": (record or {}).get("version")}
        return {"upload_id": uid, "records": got.records, "pages": got.pages, "links": got.links, "robots": got.robots,
                "on_ledger": told["on_ledger"], "oldest_page": got.oldest_page, "unanchored": got.unanchored,
                "unknown_fields": list(got.unknown_fields), "check": check}

    @staticmethod
    def _streams(pieces: Pieces) -> list:
        budget = [crawl_contract.UNPACKED_MAX]
        for f in pieces.files.values():
            f.seek(0)
        return [crawl_contract.unpacked(pieces.files[name], budget) for name in STREAMS]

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

    # ------------------------------------------------------------------ the annex

    def annex_file(self, tid: str, uid: str, n: int) -> dict:
        """One numbered file, for Andre: under the same switches and Compliance's current word as the document."""
        with self.lock:
            self._gate()
            c = self._crawl(tid, uid)
            client = self._checks_client(self.tenants[tid], andre=True)
        if client is not None:
            self._verify_compliance(client)
        with self.lock:
            self._same_client(tid, client)
            self.check_kill(tenant=tid, capability="reports", write=True)
            self.check_kill(capability="checks")
            self._sweep_annexes()
            check = self.checks.get((c["received"] or {}).get("check_id"))
            told = next((a for a in check["result"]["annex"] if a["file"] == n), None) if check else None
        try:
            data = self.annexes.read(uid, told) if told else None
        except ValueError:
            raise Conflict(R("ANNEX_CHANGED")) from None
        if data is None:
            raise NotFound(R("ANNEX_NOT_FOUND"))
        return {**told, "upload_id": uid, "media_type": "text/csv; charset=utf-8", "content": data.decode("utf-8")}

    def _sweep_annexes(self) -> None:
        """Files past their time go, and files without a record. A crawl that is being judged now keeps its own."""
        since = self.now() - timedelta(days=KEEP_DAYS)
        self.annexes.keep_only({uid for uid, c in self.crawls.items() if uid in self.crawls_finishing
                                or c["status"] == "received" and parse_iso(c["opened_at"]) > since})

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
            "upload_id", "tenant_id", "client_id", "crawl_id", "finished_at", "complete", "summary_sha256",
            "record_is_complete")} | {
            "status": "open", "opened_at": at, "next_seq": 1, "bytes": 0, "received": None, "reason": None}

    def _a_crawl_piece(self, d, at):
        c = self.crawls[d["upload_id"]]
        c["next_seq"], c["bytes"] = d["seq"] + 1, c["bytes"] + d["bytes"]

    def _a_crawl_ended(self, d, at):
        self.crawls[d["upload_id"]].update(status="ended", reason=d["reason"])

    def _a_crawl_received(self, d, at):
        self._a_check_recorded(d["check"] | {"actor": d["actor"]}, at)
        self.crawls[d["upload_id"]].update(status="received", received={k: d[k] for k in (
            "records", "pages", "links", "robots", "on_ledger", "oldest_page", "unanchored", "unknown_fields")}
            | {"check_id": d["check"]["check_id"]})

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


def _client_facts(record: dict | None) -> tuple[crawl_rules.Client, dict]:
    """The business's own first-party facts, for the rule and in words for the document."""
    held = {k: f["value"] for k, f in (record or {}).get("fields", {}).items() if f["authority"] in FIRST_PARTY}
    names, phones = ([held[k]] if k in held else [] for k in ("name", "telephone"))
    where = [held.get(k, "") for k in ("street_address", "locality", "region", "postal_code")]
    places = [crawl_rules.Place(*where)] if all(where[:3]) else []
    client = crawl_rules.Client(tuple(names), tuple(phones), tuple(places))
    return client, {"name": names, "number": phones, "address": [", ".join(filter(None, where))] if places else []}
