"""One order through the whole house, each service its own real program over HTTP: Legal, Compliance, Finance, detection,
orchestrator-go and the client portal as processes, this service's real desk, files, links and portal routes here.

Stand-ins: Stripe (Finance's simulator behind its real adapter), Shopify (detection's fake behind its real client), the mail
provider (behind this service's real mail client), and the evidence ledger (each service's own; ledger-rust is not part of
this test). Glue of this test and not the product is only the public edge: ``Edge`` and ``PublicWay`` write its one header
for the orchestrator and for the portal. The clients, Andre and the client of the shop do what they do through the services' routes.

The orchestrator binary: ``CHAIN_ORCHESTRATOR``, or built here with ``go build``. Without either the test fails."""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import uvicorn
from assemble import open_desk
from clock import FixedClock, parse_iso
from founder import FounderGate
from ledger_program import TOKEN as LEDGER_TOKEN
from ledger_program import LedgerProgram
from net_compliance import HttpCompliance
from net_detection import HttpDetection
from net_finance import HttpFinance
from net_ledger import HttpLedger
from mail_program import KEY, REPLY, SENDER, MailProgram
from net_legal import HttpLegal
from net_mail import HttpMail
from net_orchestrator import HttpOrchestrator
from net_portal import HttpPortal, Knock
from plugs import StoreAudit
from ports import Neighbours
from standins import ANDRE, PRICES, tap
from worker import sow_number

HERE = Path(__file__).resolve().parent
CLIENT, EMAIL, ANDRE_READS = "acme-1", "owner@acme.example", "andre@example.com"
START = "2026-10-30T17:00:00+00:00"  # the seed register is approved, and no rule of a plain US web client is over
OVER = "2026-12-25"  # the day (UTC) on which US-OFAC-04 of the seed register is over
ORIGIN = "https://accept.zbm.example"  # the portal's public address: in the mails, and where Stripe sends a client back to
PORTAL, LINK_KEY = "test-audit-portal-token-do-not-use-01234567", "test-report-link-key-do-not-use-0123456789"
PAY, READY = "Your audit: payment", "Your audit report is ready"
BROWSER = {"X-Real-IP": "203.0.113.7", "User-Agent": "Mozilla/5.0 (TestBrowser)"}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """In place of conftest's: these programs speak over 127.0.0.1. Any other address is refused, as in every test here."""
    real = socket.socket.connect

    def only_here(sock, address):
        if not isinstance(address, tuple) or address[0] != "127.0.0.1":
            raise RuntimeError("network access attempted in a test (not allowed)")
        return real(sock, address)

    monkeypatch.setattr(socket.socket, "connect", only_here)


class Part:
    """A neighbour's process (chain_program.py)."""

    def __init__(self, service: str, folder: Path, **given):
        self.service = service
        given.update(folder=str(folder), time=str(folder / "time"))
        self._errors = (folder / f"{service}.err").open("w+")
        self._run = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "chain_program.py"), service],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._errors,
            text=True,
            env={"PATH": os.environ["PATH"], "HOME": str(folder), "TMPDIR": str(folder)},
        )
        self.facts = self._say(given)

    def _say(self, what) -> dict:
        self._run.stdin.write(json.dumps(what) + "\n")
        self._run.stdin.flush()
        line = self._run.stdout.readline()
        if not line:
            self._errors.seek(0)
            raise RuntimeError(f"{self.service} stopped:\n{self._errors.read()[-3000:]}")
        return json.loads(line)

    def __getattr__(self, act: str):
        def ask(**kw):
            answer = self._say([act, kw])
            assert "error" not in answer, (self.service, act, answer)
            return answer["said"]

        return ask

    def stop(self) -> None:
        self._run.kill()
        self._run.wait()
        for pipe in (self._run.stdin, self._run.stdout, self._errors):
            pipe.close()


class Watched(httpx.HTTPTransport):
    """The real client's own wire; what was said is kept for the test to read."""

    def __init__(self):
        super().__init__()
        self.said: list[tuple] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        r = super().handle_request(request)
        self.said.append((request.method, request.url.path.split("/")[-1], r.status_code))
        return r


class Edge(httpx.HTTPTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["X-Real-IP"] = "203.0.113.7"
        return super().handle_request(request)


class PublicWay(httpx.HTTPTransport):
    """The portal's public address leads to the portal's process, through its edge."""

    def __init__(self, portal):
        super().__init__()
        self._portal = portal

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert f"{request.url.scheme}://{request.url.host}" == ORIGIN
        request.url = httpx.URL(self._portal().facts["url"] + request.url.raw_path.decode())
        request.headers["X-Real-IP"] = "203.0.113.9"
        return super().handle_request(request)


def serve(app) -> tuple[uvicorn.Server, str]:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return server, f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


@pytest.fixture(scope="session")
def orchestrator_binary(tmp_path_factory) -> str:
    given = os.environ.get("CHAIN_ORCHESTRATOR")
    if given:
        return given
    out = tmp_path_factory.mktemp("bin") / "orchestrator"
    source = HERE.parents[1] / "orchestrator-go"
    subprocess.run(["go", "build", "-o", str(out), "./cmd/orchestrator"], cwd=source, check=True, timeout=600)
    return str(out)


class House:
    """Every service up, one shop owner, one order taken."""

    def __init__(self, folder: Path, orchestrator: str, start: str = START):
        self.folder, self.stops = folder, []
        self.clock = FixedClock(parse_iso(start))
        self.controlled = self.clock.now()
        self.finance: Part | None = None
        self._tell_time()
        self.legal = self._part("legal-py")
        le = self.legal.facts
        self.compliance = self._part("compliance-py", legal=le)
        co = self.compliance.facts
        self.finance = self._part("finance-py", legal=le, compliance=co, back=f"{ORIGIN}/pay/back")
        orch_key, desk_key = secrets.token_hex(32), secrets.token_hex(32)
        keys = {"orchestrator": [{"kid": "chain-o", "key": orch_key}], "audit_desk": [{"kid": "chain-a", "key": desk_key}]}
        self.detection = self._part("detection-py", compliance=co, keys=keys)
        de = self.detection.facts
        operator = secrets.token_urlsafe(48)
        url = self._orchestrator(orchestrator, de, orch_key, operator)
        self.money, self.mail, self.killed = Watched(), MailProgram(self.clock), False
        mail = HttpMail("https://mail.example", KEY, SENDER, ORIGIN, REPLY, transport=self.mail.transport())
        fi = self.finance.facts
        knock = Knock()
        near = Neighbours(
            HttpLegal(le["url"], le["token"], le["callers"]["audit_desk"]),
            HttpCompliance(co["url"], co["token"], co["callers"]["audit_desk"]),
            HttpFinance(fi["url"], fi["token"], fi["callers"]["audit_desk"], self.money),
            mail,
            None,
            {"store_audit": StoreAudit(HttpDetection(de["url"], "chain-a", desk_key), HttpOrchestrator(url, operator, Edge()))},
            HttpPortal(ORIGIN, LINK_KEY.encode(), knock, PublicWay(lambda: self.portal)),
            stripe_test=True,
        )
        ledger = HttpLedger("http://ledger.test", LEDGER_TOKEN, LedgerProgram(self.clock.now).transport())
        office = open_desk(
            str(folder / "desk"),
            ledger,
            near,
            FounderGate(ANDRE),
            self.clock,
            PRICES,
            link_key=LINK_KEY.encode(),
            portal_token=PORTAL,
            killed=lambda job: self.killed,
            andre=ANDRE_READS,
            knock=knock,
        )
        self.stops.append(office.close)
        server, desk_url = serve(office.portal)
        self.stops.append(lambda: setattr(server, "should_exit", True))
        self.desk = office.desk
        self.portal = self._part("client-portal-py", legal=le, desk={"url": desk_url, "token": PORTAL, "link_key": LINK_KEY})
        assert self.portal.facts["origin"] == ORIGIN
        order = {
            "order_id": "order-0001",
            "client_id": CLIENT,
            "product": "store_audit",
            "price": PRICES["store_audit"],
            "contact": {"email": EMAIL},
            "facts": self.compliance.order_facts(),
        }
        self.job = self.desk.take(order)

    def _part(self, service: str, **given) -> Part:
        part = Part(service, self.folder, **given)
        self.stops.append(part.stop)
        return part

    def _orchestrator(self, binary: str, detection: dict, key: str, operator: str) -> str:
        port, ledger = self.folder / "orchestrator.port", detection["ledger"]
        run = subprocess.Popen(
            [binary],
            stderr=(self.folder / "orchestrator.err").open("w"),
            env={
                "PATH": "/usr/bin:/bin",
                "ORCHESTRATOR_SERVICE_IDENTITY": "on",
                "DETECTION_SVCID_KEY_ID": "chain-o",
                "DETECTION_SVCID_KEY": key,
                "DETECTION_SERVICE_URL": detection["url"],
                "LEDGER_SERVICE_URL": ledger["url"],
                "LEDGER_SERVICE_TOKEN": ledger["token"],
                "ORCHESTRATOR_SERVICE_TOKEN": operator,
                "ORCHESTRATOR_DRY_RUN": "1",
                "ORCHESTRATOR_BIND_ADDR": "127.0.0.1",
                "ORCHESTRATOR_PORT": "0",
                "ORCHESTRATOR_PORT_FILE": str(port),
            },
        )
        self.stops.append(lambda: (run.kill(), run.wait()))
        until = time.monotonic() + 60
        while not (port.exists() and port.read_text().strip()):
            assert run.poll() is None and time.monotonic() < until, (self.folder / "orchestrator.err").read_text()
            time.sleep(0.05)
        return f"http://127.0.0.1:{int(port.read_text())}"

    def close(self) -> None:
        for stop in reversed(self.stops):
            stop()

    # ---- time and the desk's looks
    def _tell_time(self) -> None:
        new = self.folder / "time.new"
        new.write_text(self.clock.now().isoformat())
        new.replace(self.folder / "time")
        if self.finance is not None:
            self.finance.reports()
        if self.clock.now() - self.controlled >= timedelta(hours=6):  # Compliance's own scheduler
            self.compliance.controls()
            self.controlled = self.clock.now()

    @property
    def state(self) -> str:
        return self.desk.book.jobs[self.job].state

    @property
    def invoice(self) -> dict:
        (one,) = self.finance.invoices()
        return one

    def until(self, state: str, waits_for: str | None = None, turns: int = 60) -> None:
        """Time passes, ten minutes a turn, until the job is in this state (and waits for this)."""
        for _ in range(turns):
            self.desk.tick()
            seen = self.desk.view(self.job)
            if seen["state"] == state and (waits_for is None or waits_for in seen["waits_for"]):
                return
            self.clock.advance(minutes=10)
            self._tell_time()
        raise AssertionError((state, waits_for, seen, self.desk.health(), self.money.said[-3:]))

    def passes(self, hours: int) -> None:
        for _ in range(6 * hours):
            self.desk.tick()
            self.clock.advance(minutes=10)
            self._tell_time()

    def minute(self) -> None:
        self.desk.tick()
        self.clock.advance(minutes=1)
        self._tell_time()

    def andre(self, what: str, **more) -> None:
        tap(self.desk, what, self.job, self.desk.book.jobs[self.job].n, **more)

    def allowance(self) -> dict:
        """What the job's own client is told by Compliance."""
        return self.desk.near.compliance.read(CLIENT)

    @property
    def pages(self) -> list[str]:
        """How each payment page stands at Stripe."""
        return list(self.finance.pages().values())

    @property
    def store_reads(self) -> int:
        """Questions for orders since the measuring, which was before the invoice."""
        return self.detection.asked() - self.measured

    # ---- the shop owner in his mailbox and his browser
    @property
    def letters(self) -> list[str]:
        """The subjects of what he got, in order."""
        return [m["subject"] for m in self.mail.to(EMAIL)]

    def link(self, kind: str) -> str:
        """The path in the newest mail with a link of this kind (pay, report)."""
        found = [m for mail in self.mail.to(EMAIL) for m in re.findall(rf"https://\S+(/{kind}/\S+)", mail["text"])]
        return found[-1]

    def browser(self, method: str, path: str, **kw) -> httpx.Response:
        return httpx.request(method, self.portal.facts["url"] + path, headers=BROWSER | kw.pop("headers", {}), timeout=60, **kw)

    def signs(self) -> None:
        token = self.legal.offer(number=sow_number(self.job), price=PRICES["store_audit"])
        page = self.browser("GET", f"/accept/{token}")
        assert page.status_code == 200
        form = dict(re.findall(r'<input type="hidden" name="([a-z_0-9]+)" value="([^"]*)"', page.text))
        form |= {"accept_doc_1": "yes", "accept_doc_2": "yes", "full_name": "Pat Example", "title": "Owner"}
        done = self.browser(
            "POST",
            f"/accept/{token}",
            data=form | {"company": "Acme LLC"},
            headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
        )
        assert done.status_code == 200, done.text[:500]

    def presses(self) -> httpx.Response:
        return self.browser("POST", self.link("pay"))

    # ---- the way to a stop on it
    def to_payment(self) -> None:
        self.until("CONTRACT")
        self.signs()
        assert self.compliance.search() == 200
        self.until("ACCESS")
        self.detection.connect()
        self.until("INVOICE", waits_for="INVOICE_NEEDS_ANDRE")
        assert self.finance.andre(invoice=self.invoice["invoice_id"], what="approve") == 200
        self.until("PAYMENT")
        self.desk.tick()
        self.measured = self.detection.asked()

    def to_paid(self) -> str:
        """Returns Stripe's id of the payment."""
        self.to_payment()
        opened = self.browser("GET", self.link("pay"))
        assert opened.status_code == 200 and self.finance.pages() == {}             # opening makes no page
        pressed = self.presses()
        assert pressed.status_code == 303, pressed.text[:300]
        return self.finance.pay(url=pressed.headers["location"])


@pytest.fixture
def house(request, tmp_path, orchestrator_binary, _no_network):
    made = House.__new__(House)
    made.stops = []
    try:
        made.__init__(tmp_path, orchestrator_binary, getattr(request, "param", START))
        yield made
    finally:
        made.close()


SAID = {
    "planted": "We looked for 6 kinds of problem and found 6 of them.",
    "look-alikes": "We looked for 6 kinds of problem and found none. That is a real result",
    "partly": "We found nothing, but this is not an all-clear: some things we could judge only in part",
}


@pytest.mark.parametrize("store", SAID)
def test_from_the_order_to_the_opened_report(house, store):
    """What the client reads is true of his shop: every one of the six questions, each with its numbers and what was left out,
    is compared with a second count of the shop that uses nothing of the program (chain_program.py ``judge``)."""
    house.detection.fill(store=store)
    house.to_paid()
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")
    assert house.invoice["status"] == "paid" and house.invoice["total"] == PRICES["store_audit"]
    house.passes(hours=1)                                                                   # one mail an hour to Andre
    shown = house.desk.view(house.job)
    whole = store == "look-alikes"                                                          # the others: something was left out
    assert shown["report_complete"] == ("yes" if whole else "partly")
    told = " ".join(m["text"] for m in house.mail.to(ANDRE_READS))
    assert ("it could judge everything" in told, "It could judge only a part" in told) == (whole, not whole)
    house.andre("release", sha256=shown["report_sha256"])
    house.until("DELIVERED")
    report = house.browser("GET", house.link("report"))
    assert report.status_code == 200 and report.headers["cache-control"] == "no-store"
    assert SAID[store] in house.detection.judge(page=report.text)
    assert house.letters == [PAY, READY]


NOTHING = ("no orders", "no products", "no menus")


@pytest.mark.parametrize("store", NOTHING)
def test_a_store_with_nothing_to_judge_is_never_billed(house, store):
    """Red until the reader's repair of CF-1 is joined: the word of the no is decided, the client's mail is the desk's."""
    house.until("CONTRACT")
    house.signs()
    house.compliance.search()
    house.until("ACCESS")
    house.detection.fill(store=store)
    house.detection.connect()
    said = house.detection.measure()
    house.passes(hours=3)
    assert house.finance.invoices() == [] and PAY not in house.letters
    assert said["readable"] == "no" and "NOTHING_TO_AUDIT" in said["reason"]


@pytest.mark.parametrize("store", NOTHING)
def test_a_store_that_was_emptied_before_the_press_gets_no_payment_page(house, store):
    """Red until the reader's repair of CF-1 is joined."""
    house.to_payment()
    house.detection.fill(store=store)
    house.passes(hours=1)                                                                   # an answer counts ten minutes
    told = house.presses()
    assert told.status_code == 200 and house.finance.pages() == {} and house.letters[0] == PAY


def test_refunded_before_the_audit_reads_no_store_and_sends_no_report(house):
    payment = house.to_paid()
    asked = house.detection.asked()
    house.finance.refund(payment=payment)
    house.until("REFUNDED")
    house.passes(hours=3)
    assert house.state == "REFUNDED" and house.detection.asked() == asked
    assert house.letters == [PAY]
    assert house.presses().status_code == 404


def test_andre_stops_while_the_payment_page_is_open(house):
    """Our link is dead at once, Finance closes the page at Stripe in the same round, no report is made, and the order ends
    without a void. The invoice stays in Finance's books until Andre voids it there (ADR 0061, not approved yet)."""
    house.to_payment()
    assert house.presses().status_code == 303
    house.andre("stop", reason="CLIENT_WITHDREW")
    house.until("CLOSING", waits_for="ACCESS_IS_TO_BE_REMOVED")
    assert ("POST", "close", 200) in house.money.said and house.pages == ["expired"]
    assert house.presses().status_code == 404
    house.detection.connect(shop="none")
    house.until("CLOSED_UNPAID")
    assert house.letters == [PAY] and "INVOICE_STAYS_ISSUED" in house.desk.view(house.job)["left"]
    assert house.finance.andre(invoice=house.invoice["invoice_id"], what="void") == 409


def test_a_client_who_pays_between_the_stop_and_the_close_is_owed_his_money(house):
    house.to_payment()
    address = house.presses().headers["location"]
    house.andre("stop", reason="CLIENT_WITHDREW")
    house.finance.pay(url=address)
    house.until("REFUND_DUE", waits_for="REFUND_IS_DUE")
    assert house.store_reads == 0


def test_a_store_that_cannot_be_read_is_never_billed(house):
    """A shop that does not sell in US dollars: a no without a number of orders. He is told, and the order ends."""
    house.until("CONTRACT")
    house.signs()
    house.compliance.search()
    house.until("ACCESS")
    house.detection.currency(code="EUR")
    house.detection.connect()
    said = house.detection.measure()
    assert (said["readable"], said["reason"], said["orders_in_window"]) == ("no", "STORE_CURRENCY_UNSUPPORTED", None)
    house.until("CLOSING", waits_for="ACCESS_IS_TO_BE_REMOVED")
    house.detection.connect(shop="none")
    house.until("CLOSED_UNPAID", turns=26 * 6)
    assert house.finance.invoices() == [] and house.letters == ["We cannot audit your store"]


@pytest.mark.parametrize("won", [True, False])
def test_the_client_pays_and_then_disputes(house, won):
    payment = house.to_paid()
    dispute = house.finance.dispute(payment=payment)
    house.passes(hours=2)
    assert house.desk.view(house.job)["hold"] == "DISPUTE_OPEN" and house.store_reads == 0
    house.finance.decided(dispute=dispute, won=won)
    if won:
        house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")
    else:
        house.until("CHARGED_BACK")
        assert house.store_reads == 0 and house.presses().status_code == 404
    assert house.letters == [PAY]


def test_andre_sets_the_kill_switch_in_the_middle_and_takes_it_back(house):
    house.to_payment()
    house.killed = True
    house.passes(hours=1)
    assert house.desk.view(house.job)["hold"] == "KILL_SWITCH"
    assert house.presses().status_code == 503 and house.finance.pages() == {}               # not now, and no page was made
    house.killed = False
    house.passes(hours=1)
    pressed = house.presses()
    assert pressed.status_code == 303
    house.killed = True                                                                     # while he is paying
    house.finance.pay(url=pressed.headers["location"])
    house.passes(hours=2)
    assert house.desk.view(house.job)["hold"] == "KILL_SWITCH" and house.store_reads == 0
    house.killed = False
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")
    house.andre("release", sha256=house.desk.view(house.job)["report_sha256"])
    house.until("DELIVERED")
    assert house.browser("GET", house.link("report")).status_code == 200 and house.letters == [PAY, READY]


# ---- today: the rules in Compliance's register have a date
@pytest.mark.parametrize("house", [(datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()], indirect=True, ids=["now"])
def test_on_todays_date_with_a_renewed_register(house):
    """The other cases have a fixed date. This one is red on the day on which a rule cannot be renewed as the runbook says, or
    on which something else in the chain has a date that is over. Six hours ago, because the orchestrator has the machine's
    clock and scans nothing from its future."""
    house.compliance.renew()
    assert house.compliance.expired() == []
    house.to_paid()
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")


@pytest.mark.parametrize("house", [f"{OVER}T00:00:00+00:00"], indirect=True, ids=["over"])
def test_a_rule_that_is_over_stops_the_order_before_the_invoice(house):
    """Andre is told once, and by its name, that one of our own rules is over; the client is told nothing."""
    house.until("CONTRACT")
    house.signs()
    assert house.compliance.search() == 200
    house.until("CLEARANCE", waits_for="OUR_RULE_IS_OVER")
    house.passes(hours=2)
    assert house.finance.invoices() == [] and house.letters == []
    about = [m["text"] for m in house.mail.to(ANDRE_READS) if "OUR_RULE_IS_OVER" in m["text"]]
    assert len(about) == 1 and "US-OFAC-04" in about[0]
    assert not [m for m in house.mail.to(ANDRE_READS) if "NOT_ALLOWED" in m["text"]]
    assert house.compliance.expired() == ["US-OFAC-04"] == house.allowance()["rules_over"]
    house.compliance.renew()
    assert house.allowance()["rules_over"] == []
    house.until("ACCESS")                                                                   # by itself, within the hour


@pytest.mark.parametrize("house", ["2026-12-24T20:00:00+00:00"], indirect=True, ids=["eve"])
def test_a_client_who_paid_as_a_rule_ended_waits_and_goes_on_by_himself_after_the_renewal(house):
    house.to_payment()
    pressed = house.presses()
    assert house.allowance()["rules_soon_over"] == [{"id": "US-OFAC-04", "over_from": OVER}]    # a day ahead
    house.passes(hours=3)
    assert house.compliance.expired() == []
    house.finance.pay(url=pressed.headers["location"])
    house.clock.advance(hours=2)                                                            # midnight, UTC
    house._tell_time()
    house.until("PAYMENT", waits_for="OUR_RULE_IS_OVER")
    house.passes(hours=3)
    assert house.compliance.expired() == ["US-OFAC-04"] and house.store_reads == 0
    assert house.browser("GET", house.link("pay")).status_code == 404
    told = house.presses()
    assert told.status_code == 200 and "We have received your payment" in told.text
    assert house.letters == [PAY] and house.invoice["status"] == "paid"
    house.compliance.renew()
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")


@pytest.mark.parametrize("house", ["2026-12-24T20:00:00+00:00"], indirect=True, ids=["late"])
def test_a_client_who_pays_after_the_rule_ended_and_before_his_page_is_closed(house):
    """His page was made while the rule stood; see the next test for how long that can happen. NOT solved, pinned here:
    Finance holds his money, as for a client whom Compliance refuses, and neither the renewal nor Finance's hourly job lets it
    go. Andre has to release each such payment by itself."""
    house.to_payment()
    pressed = house.presses()
    house.passes(hours=3)
    house.clock.advance(hours=2)                                                            # midnight, UTC
    house._tell_time()
    house.finance.pay(url=pressed.headers["location"])
    house.until("PAYMENT", waits_for="MONEY_HELD")
    assert house.letters == [PAY] and "We have received your payment" in house.presses().text
    house.compliance.renew()
    assert house.finance.hourly() == 200
    house.passes(hours=3)
    assert house.desk.view(house.job)["hold"] == "MONEY_HELD" and house.store_reads == 0
    assert house.finance.release(invoice=house.invoice["invoice_id"]) == 200
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")


@pytest.mark.parametrize("house", ["2026-12-24T20:00:00+00:00"], indirect=True, ids=["window"])
def test_an_open_page_is_closed_within_the_hour_after_a_rule_ended(house):
    """So long, and no longer, can a client still pay on a page that was made while the rule stood. After the renewal he gets
    a new page from the same link."""
    house.to_payment()
    assert house.presses().status_code == 303
    while house.clock.now() < parse_iso(f"{OVER}T00:00:00+00:00"):
        assert house.pages == ["open"]
        house.minute()
    open_for = 0
    while house.pages == ["open"]:
        house.minute()
        open_for += 1
        assert open_for <= 60
    assert "OUR_RULE_IS_OVER" in house.desk.view(house.job)["waits_for"]
    told = house.presses()
    assert told.status_code == 200 and "Something on our side is not ready" in told.text and house.pages == ["expired"]
    house.compliance.renew()
    house.passes(hours=2)
    assert house.desk.view(house.job)["hold"] is None
    again = house.presses()
    assert again.status_code == 303 and house.pages == ["expired", "open"]
    house.finance.pay(url=again.headers["location"])
    house.until("RELEASE", waits_for="REPORT_NEEDS_ANDRE")
    assert house.letters == [PAY]
