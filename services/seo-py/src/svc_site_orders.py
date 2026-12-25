"""What the audit desk (audit-py) asks for a paid site audit: is it the client's site, would we get in, one crawl, its
page. Nothing here needs Andre's token: he makes the invoice, and he releases the report at the desk.

- One paid invoice stands for one crawl at a time. Finance and Compliance are asked HERE, before the order is kept,
  before its crawl is taken and before the page is given. The desk's word for the money is never enough.
- An order lets in exactly one crawl of its own site that ended after it was made (``svc_crawls.open_crawl``).
- The crawler asks ``crawl_orders`` for work. If it has not for an hour, ``ready`` says so and nothing is sold."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

import client_report
import site_look
import site_page
from clock import parse_iso
from errors import Conflict, NotFound, Unavailable
from finance_client import DEFINITIVE, PAID, FinanceLookupError, assess
from ledger import derived_id
from primitives import Killed
from reasons import R
from svc_crawls import PAGES_MAX

CRAWLS_PER_INVOICE = 5              # a rejected report or a crawl that ended without a result may be made again
CRAWLER_SILENT = timedelta(hours=1)
ACTOR = "audit_desk"


class SiteOrdersMixin:
    # ------------------------------------------------------------------ before the money

    def site_ready(self) -> dict:
        with self.lock:
            self._gate()
            wrong = [] if self.kill_code(capability="checks", write=True) is None else ["SITE_AUDITS_OFF"]
            if self.now() - self.crawler_seen > CRAWLER_SILENT:
                wrong.append("CRAWLER_NOT_SEEN")
        if not getattr(self.ports.finance, "connected", False):
            wrong.append("FINANCE_NOT_CONFIGURED")
        if not getattr(self.ports.compliance, "connected", False):
            wrong.append("COMPLIANCE_NOT_CONFIGURED")
        return {"wrong": wrong}

    def site_proof(self, body: dict) -> dict:
        tid, host = self._site_tenant(body)
        line = site_look.proof_line(self.settings.log_hash_key, body["client_id"], host)
        with self.lock:
            known = (tid, body["client_id"], body["site"]) in self.sites_proven
        if not known:
            known = self._on_the_web(tid, site_look.proven, body["site"], line)
            if known:
                with self.lock:
                    self._gate()
                    if (tid, body["client_id"], body["site"]) not in self.sites_proven:
                        data = {"tenant_id": tid, "client_id": body["client_id"], "site": body["site"]}
                        self._commit("site_proven", data, ACTOR, evidence=(
                            "site_proven", f"tenant:{tid}", {"client_id": body["client_id"], "proof": derived_id(
                                "prf", tid, body["client_id"], body["site"])}, (tid, body["client_id"], body["site"])))
        return {"client_id": body["client_id"], "state": "proven" if known else "not_proven", "line": line}

    def site_look(self, body: dict) -> dict:
        tid, _host = self._site_tenant(body)
        with self.lock:
            if (tid, body["client_id"], body["site"]) not in self.sites_proven:
                raise Conflict(R("SITE_NOT_PROVEN"))
        return {"client_id": body["client_id"]} | self._on_the_web(tid, site_look.look, body["site"], PAGES_MAX)

    def _on_the_web(self, tid: str, fn, site: str, more):
        if self.ports.fetcher is None:
            raise Unavailable(R("FETCHER_NOT_CONNECTED"))
        guard = self.guard(tid, run="checks")
        try:
            return fn(self.ports.fetcher, site, more, guard) if fn is site_look.proven else \
                fn(self.ports.fetcher, site, guard, more)
        except Killed as k:
            raise Unavailable(R(k.code)) from None

    def _site_tenant(self, body: dict) -> tuple[str, str]:
        """The tenant that is this client and holds this site; the door and the switches first."""
        host = urlsplit(body["site"]).hostname or ""
        with self.lock:
            self._gate()
            if self.kill_code(capability="checks", write=True) is not None:
                raise Unavailable(R("SITE_AUDITS_OFF"))
            holds = [t for t in self.tenants.values() if any(site_look.same_site(d, host) for d in t["domains"])]
            mine = [t for t in holds if t["kind"] == "client" and t["finance_client_id"] == body["client_id"]]
            if not mine:
                raise (Conflict(R("SITE_NOT_THIS_CLIENTS")) if any(t["finance_client_id"] for t in holds)
                       else Unavailable(R("SITE_NOT_SET_UP")))
            self.check_kill(tenant=mine[0]["tenant_id"], capability="checks", write=True)
            return mine[0]["tenant_id"], host

    # ------------------------------------------------------------------ the paid crawl

    def site_crawl(self, body: dict) -> dict:
        """The same request id is the same crawl, however often it is asked."""
        with self.lock:
            self._gate()
            if known := self._known_order(body):
                return known
        tid, _host = self._site_tenant(body)
        self._still_paid(body["client_id"], body["invoice_id"])
        with self.lock:
            self._gate()
            if known := self._known_order(body):
                return known
            if self._site_tenant(body)[0] != tid:
                raise Conflict(R("TENANT_FINANCE_CLIENT_CHANGED"))
            if (tid, body["client_id"], body["site"]) not in self.sites_proven:
                raise Conflict(R("SITE_NOT_PROVEN"))
            mine = [o for o in self.site_orders.values() if o["invoice_id"] == body["invoice_id"]]
            if any(o["site"] != body["site"] or o["client_id"] != body["client_id"] for o in mine) \
                    or any(a.get("invoice_id") == body["invoice_id"] for a in self.audits.values()):
                raise Conflict(R("INVOICE_USED_FOR_ANOTHER_SITE"))
            if any(o["status"] == "open" for o in mine):       # the desk lost count: never two crawls for one payment
                return self._order_view(next(o for o in mine if o["status"] == "open"))
            if len(mine) >= CRAWLS_PER_INVOICE:
                raise Conflict(R("TOO_MANY_CRAWLS"))
            oid = derived_id("sod", tid, body["request_id"])
            data = {"order_id": oid, "tenant_id": tid, **body}
            self._commit("site_order_opened", data, ACTOR, evidence=(
                "site_order_opened", f"tenant:{tid}", {"order_id": oid, "invoice_id": body["invoice_id"]}, (oid,)))
            return self._order_view(self.site_orders[oid])

    def _known_order(self, body: dict) -> dict | None:
        for o in self.site_orders.values():
            if o["request_id"] == body["request_id"]:
                if any(o[k] != v for k, v in body.items()):
                    raise Conflict(R("REQUEST_ID_REUSED"))
                return self._order_view(o)
        return None

    @staticmethod
    def _order_view(o: dict) -> dict:
        return {"client_id": o["client_id"], "order_id": o["order_id"], "reason": o["reason"],
                "status": {"open": "running"}.get(o["status"], o["status"])}

    def _still_paid(self, client: str, invoice: str) -> None:
        """Outside the lock. A refund, a hold or a no of Compliance ends it here, whatever the desk knows."""
        self._verify_compliance(client)
        try:
            word = assess(self.ports.finance.lookup(invoice), client)
        except FinanceLookupError as exc:
            word = exc.code
        if word != PAID:
            raise (Conflict if word in DEFINITIVE else Unavailable)(R(word))

    def crawl_orders(self) -> list:
        """For the crawler: the paid orders whose crawl has not come yet. Asking shows that it is there."""
        with self.lock:
            self._gate()
            self.crawler_seen = self.now()
            if self.kill_code(capability="checks", write=True) is not None:
                return []
            busy = {c["site_order"] for c in self.crawls.values() if self._crawl_status(c) in ("open", "finishing")}
            return [{"order_id": o["order_id"], "tenant": o["tenant_id"], "seed": o["site"] + "/",
                     "ordered_at": o["at"],
                     "own_site_consent": {"site": urlsplit(o["site"]).hostname, "reference": o["order_id"],
                                          "recorded_at": o["at"]}}
                    for o in self.site_orders.values() if o["status"] == "open" and o["order_id"] not in busy
                    and self.kill_code(tenant=o["tenant_id"], capability="checks", write=True) is None]

    def order_for_crawl(self, tid: str, summary: dict) -> dict | None:
        """Under the lock: the paid order that this crawl is for. ``summary`` was not checked yet, so nothing in it is
        trusted to have a form."""
        seed, ended = summary.get("seed"), summary.get("finished_at")
        if not isinstance(seed, str) or not isinstance(ended, str):
            return None
        try:
            host, when = urlsplit(seed).hostname, parse_iso(ended)
            return next((o for o in self.site_orders.values() if o["tenant_id"] == tid and o["status"] == "open"
                         and site_look.same_site(host, urlsplit(o["site"]).hostname or "")
                         and when >= parse_iso(o["at"])), None)
        except (ValueError, TypeError):
            return None

    # ------------------------------------------------------------------ its page

    def site_document(self, body: dict) -> bytes:
        with self.lock:
            self._gate()
            o = self.site_orders.get(body["order_id"])
            if o is None or o["client_id"] != body["client_id"]:
                raise NotFound(R("SITE_ORDER_NOT_FOUND"))
            if o["status"] != "completed":
                raise Conflict(R("NO_RESULT"))
        self._still_paid(o["client_id"], o["invoice_id"])
        with self.lock:
            self._gate()
            self.check_kill(tenant=o["tenant_id"], capability="reports", write=True)
            self.check_kill(capability="checks")
            check = self.checks[o["check_id"]]
            day, brand = check["result"]["crawl"]["day"], self.settings.report_branding.name
            page = site_page.render(check, o["site"], day, brand)
            digest = client_report.document_sha256(page)
            if o["page_sha256"] != digest:                 # first time, or this version writes it differently
                data = {"order_id": o["order_id"], "page_sha256": digest, "renderer_version": site_page.VERSION}
                self._commit("site_page_rendered", data, ACTOR, evidence=(
                    "site_page_rendered", f"tenant:{o['tenant_id']}", dict(data), (o["order_id"], digest)))
            return page

    # ------------------------------------------------------------------ replay

    def _a_site_proven(self, d, at):
        self.sites_proven.add((d["tenant_id"], d["client_id"], d["site"]))

    def _a_site_order_opened(self, d, at):
        self.site_orders[d["order_id"]] = {k: d[k] for k in (
            "order_id", "tenant_id", "client_id", "site", "invoice_id", "request_id")} | {
            "at": at, "status": "open", "reason": None, "check_id": None, "page_sha256": None}

    def _a_site_page_rendered(self, d, at):
        self.site_orders[d["order_id"]]["page_sha256"] = d["page_sha256"]

    def _order_ended(self, upload: dict, *, check: str | None = None, reason: str | None = None) -> None:
        """Told by the replay of its crawl. A crawl that was refused is no result: the desk asks Andre."""
        if o := self.site_orders.get(upload["site_order"]):
            o.update(status="completed" if check else "refused", check_id=check, reason=reason)
