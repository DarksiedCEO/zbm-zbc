"""Stand-ins for the ledger and the eight neighbours. Every call goes through ``World.step``, which can kill the
process there, be silent before or after the effect, or refuse. They count what they were asked and they judge the
job: a report that goes live without money and without ALLOW at that moment is noted in ``world.wrong``. Made-up data
only."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import states as st  # noqa: E402
from clock import FixedClock  # noqa: E402
from desk import AuditDesk  # noqa: E402
from errors import Unavailable  # noqa: E402
from founder import FounderGate  # noqa: E402
from ledger import LedgerRefused, LedgerSilent, sha  # noqa: E402
from links import CannotSay, Ended, token_sha  # noqa: E402
from plugs import SiteAudit, StoreAudit  # noqa: E402
from ports import Neighbours, No, NotYet, Silent  # noqa: E402
from settings import Settings  # noqa: E402
from worker import sow_number  # noqa: E402

START = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)
ANDRE = "andre-token-for-this-service-only"
MARKED = "marked.person@example.com"
KEY = b"k" * 32
PRICES = {"store_audit": "750.00", "site_audit": "350.00"}


MSA = {"doc_id": "client_msa", "version": "5.0", "doc_sha256": "c" * 64, "acceptance_id": "acc-msa", "in_force": True}
FACTS = {
    "country": "US",
    "legal_name": "Marked Name Example LLC",
    "flags": {"sells_to_children": False},
    "claims": {"health": False},
}
LINE = {"sow_revenue_recovery": "revenue_recovery_services", "sow_seo_audit": "seo_audit_services"}
PAY_MAILS = ("payment_page", "reminder_payment")
DRAFT = {"client_id", "entity", "kind", "due_days", "payment_methods", "legal_ref", "lines"}


class Killed(BaseException):
    """The process dies here. Nothing in the service may catch it."""


SITE = "https://shop.example"


def order(order_id="order-0001", client="shop-1", product="store_audit", **more):
    return {
        **({"site": SITE} if product == "site_audit" else {}),
        "order_id": order_id,
        "client_id": client,
        "product": product,
        "price": PRICES[product],
        "contact": {"email": MARKED},
        "facts": dict(FACTS),
        **more,
    }


ORIGIN = "https://portal.example.com"
BACK = ORIGIN + "/pay/back"


class World:
    """What is true outside. It outlives every restart of the service."""

    def __init__(self, folder, settings=Settings()):
        self.settings = settings
        self.folder = str(folder)
        self.clock = FixedClock(START)
        self.points: list[str] = []  # every numbered place where the process can die
        self.kill_at: int | None = None
        self.die = self._raise
        self.faults: dict[
            str, list[str]
        ] = {}  # call name -> "silent" | "lost" | "no" | "needs_andre", used up one by one
        self.always: dict[str, str] = {}
        self.count: dict[str, int] = {}
        self.wrong: list[str] = []
        self.killed_jobs: set[str] = set()
        self.events: dict[str, dict] = {}
        self.docs: dict[str, dict] = {}
        self.allow: dict[str, bool] = {}
        self.judged: dict[str, bool] = {}
        self.requests: dict[str, bytes] = {}
        self.connected: dict[str, bool] = {}
        self.invoices: dict[str, dict] = {}
        self.by_request: dict[str, tuple] = {}
        self.replaced: dict[str, int] = {}
        self.snapshots: dict[str, int] = {}
        self.site_runs: dict[str, dict] = {}
        self.site_started: set[str] = set()
        self.site_look: dict = {}
        self.wrong_seo: list[str] = []
        self.rendered: set[str] = set()
        self.sent: dict[str, dict] = {}
        self.sent_times: dict[str, int] = {}
        self.kept: dict[tuple, bytes] = {}
        self.live: list[tuple[str, str]] = []
        self.late_try: int | None = None
        self.other_sync = False
        self.scan_on_ledger = True
        self.rules: dict = {}  # rules_over, rules_soon_over: about our own rules at Compliance
        self.size: dict = {}
        self.tried: set[str] = set()
        self.wrong_setup: list[str] = []  # what a dry run of the scan finds
        self.wrong_portal: list[str] = []
        self.money_setup = {"stripe_incoming": True, "events": "ok", "success_url": BACK, "cancel_url": BACK}
        self.andre: str | None = None
        self.late: set[str] = set()
        self.heard, self.says_time = 0, True  # how often the ledger was asked for the time only
        self.scan_client: str | None = None
        self.ledger_off = timedelta(0)
        self.decided: dict[str, str] = {}  # job:move -> the true time at which its line was set aside, to be completed

    # ---- faults
    def _raise(self, name):
        raise Killed(name)

    def point(self, name):
        self.points.append(name)
        if self.kill_at is not None and len(self.points) == self.kill_at:
            self.die(name)

    def step(self, name, effect, silent=Silent):
        self.count[name] = self.count.get(name, 0) + 1
        fault = self.faults[name].pop(0) if self.faults.get(name) else self.always.get(name, "")
        self.point("before " + name)
        if fault == "silent":
            raise silent()
        if fault.startswith("no"):
            raise No(fault[3:] or "REFUSED_HERE")
        if fault == "needs_andre":
            raise NotYet("NEEDS_ANDRE")
        out = effect()
        self.point("after " + name)
        if fault == "lost":
            raise silent()
        return out

    # ---- the service
    def neighbours(self, near):
        """For a test that puts a real client in."""

    def ledger(self):
        return LedgerS(self)

    def desk(self) -> AuditDesk:
        near = Neighbours(
            LegalS(self),
            ComplianceS(self),
            FinanceS(self),
            MailS(self),
            FilesS(self),
            {"store_audit": StoreAudit(DetectionS(self), OrchestratorS(self)), "site_audit": SiteAudit(SeoS(self))},
            PortalS(self),
        )
        self.neighbours(near)
        desk = AuditDesk(
            self.folder,
            self.ledger(),
            near,
            FounderGate(ANDRE),
            self.clock,
            PRICES,
            lambda job: job in self.killed_jobs,
            link_key=KEY,
            settings=self.settings,
            andre=self.andre,
        )
        for name in ("write_pending", "append_prepared", "clear_pending"):
            setattr(desk.log, name, self._numbered(name, getattr(desk.log, name)))
        return desk

    def _numbered(self, name, fn):
        def run(*a):
            self.point("before " + name)
            out = fn(*a)
            if name == "write_pending" and (rec := json.loads(a[0]))["kind"] == "moved":
                self.decided[f"{rec['data']['job']}:{rec['data']['n']}"] = self.clock.true.isoformat()
            self.point("after " + name)
            return out

        return run

    # ---- what people do outside
    def accept(self, desk, job, **more):
        j = desk.book.jobs[job]
        sow = {
            "doc_id": {"store_audit": "sow_revenue_recovery", "site_audit": "sow_seo_audit"}[j.product],
            "version": "3.0",
            "doc_sha256": "a" * 64,
            "acceptance_id": f"acc-{job[-6:]}",
            "in_force": True,
            "sow_number": sow_number(job),
            "price": PRICES[j.product],
            "currency": "USD",
            "msa_version": "5.0",
            **more,
        }
        others = [s for s in self.docs.get(j.client, {}).get("sows", []) if s["sow_number"] != sow["sow_number"]]
        self.docs[j.client] = {"client_id": j.client, "rules_pinned": True, "msa": dict(MSA), "sows": [*others, sow]}

    def press(self, desk, job):
        """The client opens the newest payment mail of this job and presses the button."""
        mine = [b for k, b in self.sent.items() if k.startswith(job) and b["kind"] in PAY_MAILS]
        return desk.pay.start(mine[-1]["token"]) if mine else (None, None)

    def invoice(self, desk, job):
        return self.invoices[desk.book.jobs[job].invoice]

    def pay(self, inv, amount=None):
        inv.update(status="paid", money_seen=True, paid_in_full=True, page="ended")

    def finance_says(self, i):
        """What is true in this world (``i``) in Finance's words. A test may set ``says`` to give any answer."""
        out = {k: v for k, v in i.items() if k not in ("paid_in_full", "taken_back", "unapplied", "says", "pages")}
        extra, lost = i["unapplied"] != "0.00", i["dispute"] == "lost" and i["taken_back"] == "none"
        words = (
            ("unclear", lost),
            ("extra", extra),
            ("gone", i["taken_back"] == "full"),
            ("part", i["taken_back"] == "part"),
            ("disputed", i["dispute"] == "open"),
            ("here", i["paid_in_full"]),
            ("on_its_way", i["page"] == "being_paid"),
        )
        state = next((word for word, true in words if true), "none")
        yes = state == "here" and not i["held"] and i["status"] == "paid"
        dispute = "open" if i["dispute"] == "open" else "none"
        calm = state in ("none", "here", "part", "gone") and dispute == "none" and i["page"] in ("none", "ended")
        second = i["page"] == "being_paid" and i["money_seen"]
        words = {"state": state, "deliver_ok": yes, "dispute": dispute, "settled": calm and not second}
        return {**out, **words, "second_payment_on_its_way": second, **i.get("says", {})}

    def take_back(self, inv, how="refunded", amount=None):
        """As Finance does it today: an invoice whose money all went back reads ``issued`` again."""
        part = amount is not None
        inv.update({how: amount or inv["total"], "taken_back": "part" if part else "full"})
        if not part:
            inv["status"] = "issued"

    def people(self, desk, job, until=None):
        """Everybody does his part for the state the job is in."""
        j = desk.book.jobs[job]
        s = j.state
        if s == st.CONTRACT:
            self.accept(desk, job)
        elif s == st.CLEARANCE:
            self.allow[j.client] = True
        elif s == st.ACCESS:
            self.connected[j.client] = True
        elif s == st.INVOICE and j.invoice and self.invoice(desk, job)["status"] == "draft":
            self.invoice(desk, job)["status"] = "issued"
        elif s == st.PAYMENT and self.press(desk, job)[0] == "page":  # he pays when he has the mail
            self.pay(self.invoice(desk, job))
        elif s == st.AUDIT:
            self.site_started.add(j.client)
        elif s == st.DOCUMENT:
            self.rendered.add(j.client)
        elif s == st.RELEASE and j.report_sha and not j.act:
            tap(desk, "release", job, j.n, sha256=j.report_sha)
        elif s == st.CLOSING and j.invoice:
            if self.invoice(desk, job)["pages"] == 0:  # Finance voids no invoice that ever had a page
                self.invoice(desk, job)["status"] = "void"
        if s in (st.DELIVERED, st.CLOSING) or j.ended:
            self.connected[j.client] = False

    def turn(self, desk, job, minutes=61):
        """One round: the service looks, people act, time passes."""
        desk.tick()
        assert desk.health()["ok"], desk.health()
        self.people(desk, job)
        self.clock.advance(minutes=minutes)

    def walk(self, desk, job, to=None, turns=200):
        """Single looks, so that it stops exactly on arriving in ``to``; without ``to``: until the files are gone."""
        for _ in range(turns):
            j = desk.book.jobs[job]
            if j.state == to or j.at_rest or (to and j.ended):
                break
            try:
                if desk.worker.look(job):
                    continue
            except Unavailable:
                pass
            self.people(desk, job)
            self.clock.advance(minutes=60 * 24 * 31 if j.state == st.DELIVERED or j.ended else 61)
        return desk.book.jobs[job]

    def states_of(self, desk, job):
        return [st.TAKEN] + [
            r["data"]["to"] for r in desk.log.records if r["kind"] == "moved" and r["data"]["job"] == job
        ]


def tap(desk, what, job, move, token=ANDRE, **more):
    """Andre taps on the present screen: the act carries what the screen shows, unless the test says otherwise."""
    seen = desk.view(job)
    more.setdefault("number", seen["next_act"])
    if what == "continue":
        more.setdefault("hold", seen["hold_number"])
    if what == "seen":
        more.setdefault("finding", seen["finding"])
    desk.act(token, what, job, move, **more)


def correct(desk, job, move, email, reason, token=ANDRE, **more):
    more.setdefault("number", desk.view(job)["next_act"])
    desk.correct_address(token, job, move, email, reason, **more)


def about_jobs(desk) -> int:
    """Records about jobs: the hourly beat and the format line are not counted."""
    return sum("job" in r["data"] for r in desk.log.records)


def page(text: str) -> bytes:
    """A page the portal shows."""
    head = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>Audit</title><style>p{color:#111}</style>'
    )
    return f"{head}</head><body><main><p>{text}</p></main></body></html>\n".encode()


def connection(w, client) -> dict:
    """As detection's ``status``: false with a reason, and only one reason means that there is no connection."""
    on = w.connected.get(client, False)
    reason = None if on is True else on if isinstance(on, str) else "NOT_CONNECTED"
    return {"client_id": client, "connected": on is True, "reason": reason}


def door(desk, token) -> str:
    """What the portal is told about a link now, without counting it as opened."""
    try:
        got = desk.links.open(token, count=False)
    except CannotSay:
        return "not now"
    return "unknown" if got is None else "ended" if isinstance(got, Ended) else "live"


def pay_tokens(w) -> list[str]:
    """Of every payment link that was mailed, in order."""
    return list(dict.fromkeys(b["token"] for b in w.sent.values() if b["kind"] in PAY_MAILS))


def tokens(w) -> list[str]:
    return [b["token"] for b in w.sent.values() if b["kind"] == "report_is_ready"]


class _S:
    def __init__(self, w: World):
        self.w = w


class LedgerS(_S):
    def record(self, event_id, event_type, subject_id, payload_sha256, summary):
        rec = {
            "event_id": event_id,
            "event_type": event_type,
            "subject_id": subject_id,
            "payload_sha256": payload_sha256,
            "summary": summary,
        }

        late = event_id in self.w.tried  # a line set aside in an earlier look, or by a process that died
        self.w.tried.add(event_id)

        def effect():
            new = event_id not in self.w.events
            if new and summary.startswith("link_published") and late:
                line = json.loads(Path(self.w.folder, "pending.line").read_bytes())["data"]
                self.w.late.add(line["token_sha256"])  # its gates were asked long ago: it may never be sent
                self.w.live.append((line["job"], line["report_sha256"]))
            elif new and summary.startswith("link_published"):
                self._judge(json.loads(Path(self.w.folder, "pending.line").read_bytes())["data"])
            if self.w.events.setdefault(event_id, rec) != rec:
                raise LedgerRefused(event_id)
            return self.w.clock.true + self.w.ledger_off if new else None  # the ledger has a clock of its own

        return self.w.step("ledger.record", effect, LedgerSilent)

    def _judge(self, d):
        """The moment a link goes live. The record is read where the service set it aside."""
        job, report = d["job"], d["report_sha256"]
        self.w.live.append((job, report))
        invoice = next((i for q, (_, i) in reversed(self.w.by_request.items()) if q.startswith(job)), None)
        i = self.w.invoices.get(invoice, {})
        clean = i.get("paid_in_full") and i["taken_back"] == "none" and i["dispute"] not in ("open", "lost")
        if not clean or i["held"]:
            self.w.wrong.append(f"live without money: {job}")
        if not self.w.allow.get(i.get("client_id")):
            self.w.wrong.append(f"live without ALLOW: {job}")
        if job in self.w.killed_jobs:
            self.w.wrong.append(f"live under the kill switch: {job}")
        if self.w.kept and (job, "report", report) not in self.w.kept:
            self.w.wrong.append(f"live without its file: {job}")

    def time(self):
        self.w.heard += 1
        self.w.point("before ledger.time")
        if self.w.always.get("ledger.record") == "silent":
            raise LedgerSilent()
        return self.w.clock.true + self.w.ledger_off if self.w.says_time else None

    def entries(self):
        if self.w.always.get("ledger.record") == "silent":
            raise LedgerSilent()
        return list(self.w.events.values())


class LegalS(_S):
    def accepted(self, client):
        return self.w.step(
            "legal.accepted",
            lambda: self.w.docs.get(client, {"client_id": client, "rules_pinned": True, "msa": None, "sows": []}),
        )


class ComplianceS(_S):
    def request(self, request_id, client, facts):
        def effect():
            want = {k: MSA[k] for k in ("doc_id", "version", "doc_sha256", "acceptance_id")}
            if facts.get("legal_documents") != [want] or "country" not in facts:
                raise No("FACTS_MISSING")
            if self.w.requests.setdefault(request_id, facts) != facts:
                raise No("REQUEST_ID_USED")
            self.w.judged[client] = self.w.allow.get(client, False)  # read answers with the latest judgement
            return {"decision": "ALLOW" if self.w.allow.get(client) else "NOT_YET"}

        return self.w.step("compliance.request", effect)

    def read(self, client):
        yes = (
            self.w.allow.get(client, False) and self.w.judged.get(client, False) and not self.w.rules.get("rules_over")
        )
        return self.w.step(
            "compliance.read",
            lambda: {
                "client_id": client,
                "lane": "client",
                "decision": "ALLOW" if yes else "REFUSE",
                "current": True,
                "seed_pinned": True,
                "ruling_id": "rul-1",
                **self.w.rules,
            },
        )


class PortalS(_S):
    origin = ORIGIN

    def wrong(self, limit=None):
        return self.w.step("portal.wrong", lambda: list(self.w.wrong_portal))


class FinanceS(_S):
    def setup(self, limit=None):
        return self.w.step("finance.setup", lambda: dict(self.w.money_setup))

    def draft(self, request_id, body):
        def effect():
            if request_id in self.w.by_request:
                old, inv = self.w.by_request[request_id]
                if old != body:
                    raise No("REQUEST_ID_USED")
                return dict(self.w.invoices[inv])
            ref, line = body["legal_ref"], body["lines"][0]
            if set(body) != DRAFT or body["due_days"] != 15 or line["line_code"] != LINE[ref["doc_id"]]:
                raise No("NOT_THE_SHAPE")
            if any(v["legal_ref"] == ref and v["status"] != "void" for v in self.w.invoices.values()):
                raise No("ONE_INVOICE_PER_ACCEPTANCE")
            inv = f"inv-{len(self.w.invoices) + 1}"
            self.w.by_request[request_id] = (body, inv)
            self.w.invoices[inv] = {
                "invoice_id": inv,
                "client_id": body["client_id"],
                "content_sha256": sha([inv, body]),
                "status": "draft",
                "total": body["lines"][0]["unit_price"],
                "currency": "USD",
                "legal_ref": body["legal_ref"],
                "money_seen": False,
                "paid_in_full": False,
                "refunded": "0.00",
                "charged_back": "0.00",
                "unapplied": "0.00",
                "taken_back": "none",
                "dispute": "none",
                "held": False,
                "page": "none",
                "pages": 0,
            }
            return dict(self.w.invoices[inv])

        return self.w.step("finance.draft", effect)

    def page(self, request_id, invoice_id):
        def effect():
            i = self.w.invoices[invoice_id]
            if i["status"] != "issued":
                raise No("NOT_ISSUED")
            if i["money_seen"]:
                self.w.wrong.append("a page for an order on which money was seen")
            if i["page"] != "open":
                i.update(page="open", pages=i["pages"] + 1)
            return {"url": f"https://checkout.stripe.com/c/pay/{invoice_id}/{i['pages']}"}

        return self.w.step("finance.page", effect)

    def replace(self, request_id, invoice_id):
        def effect():
            i = self.w.invoices[invoice_id]
            if i["money_seen"] or i["page"] == "being_paid":
                raise No("MONEY_SEEN")
            if self.w.replaced.get(request_id) != i["pages"]:
                i.update(page="open", pages=i["pages"] + 1)
                self.w.replaced[request_id] = i["pages"]
            return {"url": f"https://checkout.stripe.com/c/pay/{invoice_id}/{i['pages']}"}

        return self.w.step("finance.replace", effect)

    def close_pages(self, request_id, invoice_id):
        """Closes what is open now, whatever this id closed before. Proposed to Finance, not built there yet."""

        def effect():
            i = self.w.invoices[invoice_id]
            if i["page"] == "open":
                i["page"] = "ended"
            return {"pages": "paid" if i["money_seen"] else "being_paid" if i["page"] == "being_paid" else "closed"}

        return self.w.step("finance.close", effect)

    def find(self, request_id):
        def effect():
            made = self.w.by_request.get(request_id)
            if made is None:
                return {"request_id": request_id, "found": False}
            sha256 = self.w.invoices[made[1]]["content_sha256"]
            return {"request_id": request_id, "found": True, "invoice_id": made[1], "content_sha256": sha256}

        return self.w.step("finance.find", effect)

    def status(self, invoice_id):
        return self.w.step("finance.status", lambda: self.w.finance_says(self.w.invoices[invoice_id]))


class DetectionS(_S):
    def status(self, client):
        return self.w.step("detection.status", lambda: connection(self.w, client))

    def sync(self, client):
        def effect():
            self.w.snapshots[client] = n = self.w.snapshots.get(client, 0) + 1
            if self.w.other_sync:
                self.w.snapshots[client] += 1
            return {"client_id": client, "snapshot_id": f"snap-{client}-{n}"}

        return self.w.step("detection.sync", effect)

    def measure(self, client, limit=None):
        def effect():
            return {
                "orders_in_window": 120,
                "exact": True,
                "limit": 1000,
                "checks": ["discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"],
                "readable": "yes",
                "reason": None,
                **self.w.size,
            }

        return self.w.step("detection.measure", effect)

    def report(self, client, result):
        if json.loads(result)["client_id"] != client:
            raise No("REPORT_REFUSED")
        return self.w.step("detection.report", lambda: page("report " + hashlib.sha256(result).hexdigest()))


class OrchestratorS(_S):
    def dry_run(self, limit=None):
        return self.w.step("orchestrator.dry_run", lambda: list(self.w.wrong_setup))

    def scan(self, client):
        def effect():
            self.w.count["scans made"] = k = self.w.count.get("scans made", 0) + 1
            return json.dumps(
                {
                    "client_id": self.w.scan_client or client,
                    "scan_id": f"scan-{k}",
                    "ledger_verify": {"valid": self.w.scan_on_ledger},
                    "tenant_defaulted": False,
                    "non_live_data_source": False,
                    "store_snapshot_id": f"snap-{client}-{self.w.snapshots.get(client, 0)}",
                    "findings": [{"dollars": "12.00", "who": "Marked Name"}],
                }
            ).encode()

        return self.w.step("orchestrator.scan", effect)


class SeoS(_S):
    """seo-py as ``net_seo`` tells it. ``connected`` stands for: he has shown that the site is his."""

    def ready(self, limit=None):
        return self.w.step("seo.ready", lambda: {"wrong": list(self.w.wrong_seo)})

    def _his(self, client, site):
        if site != SITE:
            self.w.wrong.append(f"seo-py was asked about {site!r}")

    def domain(self, client, site):
        def effect():
            self._his(client, site)
            on = self.w.connected.get(client, False)
            if isinstance(on, str):
                raise NotYet(on)
            state = "proven" if on is True else "not_proven"
            return {"client_id": client, "state": state, "line": "zbm-site-check=" + "a" * 32}

        return self.w.step("seo.domain", effect)

    def look(self, client, site, limit=None):
        def effect():
            self._his(client, site)
            return {"client_id": client, "readable": "yes", "pages": 40, "reason": None, **self.w.site_look}

        return self.w.step("seo.look", effect)

    def audit(self, request_id, client, site, invoice):
        def effect():
            self._his(client, site)
            i = self.w.invoices[invoice]
            if i["status"] != "paid" or i["taken_back"] != "none":
                self.w.wrong.append("a crawl without a paid invoice")
            run = self.w.site_runs.setdefault(request_id, {"audit_id": f"site-{len(self.w.site_runs) + 1}", "asked": 0})
            run["asked"] += 1
            status = "completed" if client in self.w.site_started else "running"
            body = {"client_id": self.w.scan_client or client, "order_id": run["audit_id"], "status": status}
            return body if self.w.late_try is None else {**body, "try_no": self.w.late_try}

        return self.w.step("seo.audit", effect)

    def document(self, client, audit_id):
        return self.w.step("seo.document", lambda: page("site report " + audit_id))


class MailS(_S):
    def compose(self, kind, data):
        return {}

    def send(self, key, body):
        def effect():
            if body["kind"] == "report_is_ready" and token_sha(body["token"]) in self.w.late:
                self.w.wrong.append("a link was sent that went live on an old yes")
            if self.w.sent.setdefault(key, body) != body:
                raise No("KEY_USED")
            return {"message_id": "msg-" + hashlib.sha256(key.encode()).hexdigest()[:8]}

        return self.w.step("mail.send", effect)

    def of(self, kind):
        return [b for b in self.w.sent.values() if b["kind"] == kind]


class FilesS(_S):
    def put(self, job, kind, data):
        def effect():
            digest = hashlib.sha256(data).hexdigest()
            self.w.kept[(job, kind, digest)] = bytes(data)
            return digest

        return self.w.step("files.put", effect)

    def get(self, job, kind, sha256):
        if (job, kind, sha256) not in self.w.kept:
            raise No("FILE_GONE")
        return self.w.kept[(job, kind, sha256)]

    def delete_job(self, job):
        def effect():
            for k in [k for k in self.w.kept if k[0] == job]:
                del self.w.kept[k]

        self.w.step("files.delete_job", effect)

    def jobs(self):
        return {k[0] for k in self.w.kept}

    def left(self, job):
        return {k[1:] for k in self.w.kept if k[0] == job}

    def trim_job(self, job, kind, sha256):
        def effect():
            for k in [k for k in self.w.kept if k[0] == job and k[1:] != (kind, sha256)]:
                del self.w.kept[k]

        self.w.step("files.trim_job", effect)


def private_texts(w: World) -> list[str]:
    return [MARKED, "Marked Name", "checkout.stripe.com", "750.00", "350.00", "12.00", ANDRE, *tokens(w), *pay_tokens(w)]


__all__ = [n for n in dir() if not n.startswith("__")] + ["timedelta"]
