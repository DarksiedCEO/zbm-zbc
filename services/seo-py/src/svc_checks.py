"""Checks on supplied input: the one door for finished modules that need no fetcher, vendor or model.

- OFF until Andre releases ``capability:checks`` (config.DEFAULT_OFF); global, write and tenant switches apply too.
- A client's check follows the client's audit: Andre's approval, a bound client id, and Compliance's CURRENT
  activation. No invoice is asked for: whether checks are billed is Andre's open decision, so each one needs him.
- Record first: ``check_recorded`` is on the ledger and the log before the answer leaves. Of the input only its
  SHA-256 is kept. The same request answers the same record.
- The module runs outside the service lock on a snapshot; if the client's record or domains changed meanwhile, nothing
  is recorded.
- A client sees results only through the document Andre releases (``check_report_rendered``, recorded first with its
  hash). It holds each kind once, never a check a later one replaced, and names every kind it does not cover."""

from __future__ import annotations

from datetime import date, timedelta

import checks_report
import client_report
from checks import Context, NotTheirDomain, RecordIncomplete
from checks.registry import CHECKS
from clock import parse_iso
from envelope import sha
from errors import Conflict, Forbidden, Invalid, NotFound, Throttled
from ledger import derived_id
from reasons import R

PER_DAY = 20
INPUT_MAX_AGE_DAYS = 30


class ChecksMixin:
    def run_check(self, actor: str, tid: str, kind: str, body: dict, andre: bool) -> dict:
        actor = "andre" if andre else actor
        rk = self.rk(f"check_{kind}", tid, body)
        with self.lock:
            if prev := self._check_admitted(tid, actor, rk, body):
                return self.check_view(tid, prev[1])
            client = self._checks_client(self.tenants[tid], andre)
            ctx = self._check_context(tid)
        activation = None if client is None else self._verify_compliance(client)
        self._input_age_ok(body["observed_on"])
        try:
            found = CHECKS[kind].run(body, ctx)
        except RecordIncomplete as exc:
            raise Conflict(R("CHECK_RECORD_INCOMPLETE"), missing=exc.missing) from None
        except NotTheirDomain:
            raise Forbidden(R("DOMAIN_NOT_AUTHORIZED")) from None
        except ValueError:
            raise Invalid(R("CHECK_INPUT_INVALID")) from None
        with self.lock:
            if prev := self._check_admitted(tid, actor, rk, body):
                return self.check_view(tid, prev[1])
            if client is not None and self.tenants[tid]["finance_client_id"] != client:
                raise Conflict(R("TENANT_FINANCE_CLIENT_CHANGED"))
            now = self._check_context(tid)
            if (now.domains, now.record) != (ctx.domains, ctx.record):
                raise Conflict(R("ENTITY_VERSION_STALE"))
            cid = derived_id("chk", tid, actor, rk)
            data = {"check_id": cid, "tenant_id": tid, "kind": kind, "source": body["source"],
                    "observed_on": body["observed_on"], "input_sha256": sha(body), "result": found,
                    "result_sha256": sha(found), "record_version": (ctx.record or {}).get("version")}
            proof = {k: v for k, v in data.items() if k != "result"} | {"outcome": found["outcome"]}
            events = [("check_recorded", f"check:{cid}", proof, (actor, rk))]
            if activation is not None:
                events.append(("compliance_activation_confirmed", f"check:{cid}", {
                    "check_id": cid, "ruling_id": activation["ruling_id"],
                    "jurisdiction": activation["jurisdiction"]}, (actor, rk)))
            self._commit("check_recorded", self._req(data, actor, rk, body, cid), actor, evidence=events)
            return self.check_view(tid, cid)

    def _check_admitted(self, tid: str, actor: str, rk: str, body: dict) -> tuple | None:
        """Under the lock: the gates of every check, then an earlier answer to this request, then the daily cap."""
        self._gate()
        self._get(self.tenants, tid, "TENANT_NOT_FOUND")
        self.check_kill(tenant=tid, capability="checks", write=True)
        if prev := self._idem(actor, rk, body):
            return prev
        since = self.now() - timedelta(days=1)
        if sum(c["tenant_id"] == tid and c["kind"] in CHECKS and parse_iso(c["at"]) > since for c in self.checks.values()) >= PER_DAY:
            raise Throttled(R("CHECK_DAILY_LIMIT"))
        return None

    @staticmethod
    def _checks_client(tenant: dict, andre: bool) -> str | None:
        """The client id Compliance is asked about; None for Z Best Media's own properties."""
        if tenant["kind"] != "client":
            return None
        if not andre:
            raise Forbidden(R("ANDRE_APPROVAL_REQUIRED"))
        if not tenant["finance_client_id"]:
            raise Conflict(R("TENANT_FINANCE_CLIENT_UNBOUND"))
        return tenant["finance_client_id"]

    def _check_context(self, tid: str) -> Context:
        return Context(tuple(self.tenants[tid]["domains"]), self.entity_for_tenant(tid), self.today())

    def _input_age_ok(self, observed_on: str) -> None:
        try:
            age = (date.fromisoformat(self.today()) - date.fromisoformat(observed_on)).days
        except ValueError:
            raise Invalid(R("CHECK_INPUT_INVALID")) from None
        if not 0 <= age <= INPUT_MAX_AGE_DAYS:
            raise Invalid(R("CHECK_INPUT_INVALID"))

    def _a_check_recorded(self, d, at):
        self.checks[d["check_id"]] = {k: d[k] for k in (
            "check_id", "tenant_id", "kind", "source", "observed_on", "input_sha256", "result", "result_sha256",
            "record_version")} | {"at": at, "by": d["actor"]}

    def check_view(self, tid: str, cid: str) -> dict:
        with self.lock:
            c = self.checks.get(cid)
            if c is None or c["tenant_id"] != tid:
                raise NotFound(R("CHECK_NOT_FOUND"))
            return dict(c)

    def checks_view(self, tid: str) -> list:
        with self.lock:
            return [{k: v for k, v in c.items() if k != "result"} | {"outcome": c["result"]["outcome"]}
                    for c in self.checks.values() if c["tenant_id"] == tid][-1000:]

    # ------------------------------------------------------------------ the client document

    def render_check_report(self, tid: str, body: dict) -> dict:
        with self.lock:
            self._gate()
            tenant = self._get(self.tenants, tid, "TENANT_NOT_FOUND")
            chosen = [self.check_view(tid, cid) for cid in body["check_ids"]]
            client = self._checks_client(tenant, andre=True)
        if client is not None:
            self._verify_compliance(client)
        with self.lock:
            self._gate()
            if client is not None and self.tenants[tid]["finance_client_id"] != client:
                raise Conflict(R("TENANT_FINANCE_CLIENT_CHANGED"))
            self.check_kill(tenant=tid, capability="reports", write=True)
            self.check_kill(capability="checks")
            rk = self.rk("check_report", tid, body)
            prev = self._idem("andre", rk, body)
            if len({c["kind"] for c in chosen}) != len(chosen):
                raise Invalid(R("INVALID"), field="check_ids")
            latest = {c["kind"]: c["check_id"] for c in self.checks.values() if c["tenant_id"] == tid}
            if prev is None and any(latest[c["kind"]] != c["check_id"] for c in chosen):
                raise Conflict(R("CHECK_SUPERSEDED"))
            data = checks_report.render(chosen, CHECKS, body["format"], self.settings.report_branding)
            digest = client_report.document_sha256(data)
            if prev:
                rec = self.check_reports[prev[1]]
                if rec["document_sha256"] != digest:
                    raise Conflict(R("REPORT_CHANGED"))
                return self._report_answer(rec, data)
            rid = derived_id("crp", tid, rk)
            rec = {"report_id": rid, "tenant_id": tid, "check_ids": body["check_ids"], "format": body["format"],
                   "renderer_version": checks_report.RENDERER_VERSION, "document_sha256": digest, "bytes": len(data),
                   "branding_sha256": self.settings.report_branding.digest()}
            self._commit("check_report_rendered", self._req(rec, "andre", rk, body, rid), "andre",
                         evidence=("check_report_rendered", f"tenant:{tid}", dict(rec), ("andre", rk)))
            return self._report_answer(self.check_reports[rid], data)

    def _a_check_report_rendered(self, d, at):
        self.check_reports[d["report_id"]] = {k: d[k] for k in (
            "report_id", "tenant_id", "check_ids", "format", "renderer_version", "document_sha256", "bytes",
            "branding_sha256")} | {"rendered_at": at}
