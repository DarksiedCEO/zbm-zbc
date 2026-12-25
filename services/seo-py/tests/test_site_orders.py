"""What the audit desk gets from seo-py for a paid site audit, through the real app and a local site."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import threading
from datetime import timedelta
from pathlib import Path

import pytest
import uvicorn

import api
import crawl_support as cs
import helpers
from checks_support import RECORD, fields
from clock import iso
from finance_client import FinanceLookupError
from helpers import Harness, invoice_id, rid
from ports import Ports

pytestmark = pytest.mark.local_http
SITE, CLIENT, INVOICE = "http://site.test", "party-1", invoice_id(1)
DESK = Path(__file__).resolve().parents[2] / "audit-py" / "src"
MAP = '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{}</urlset>'


class Finance:
    connected = True

    def __init__(self) -> None:
        self.says: dict = {}
        self.asked, self.error = 0, None

    def lookup(self, invoice: str) -> dict:
        self.asked += 1
        if self.error:
            raise FinanceLookupError(self.error)
        return {"invoice_id": invoice, "status": "paid", "entity": "zbm", "client_id": CLIENT, "kind": "service",
                "currency": "USD", "refunded": False, "charged_back": False, "paid_at": None, "held": False} | self.says


@pytest.fixture
def h(tmp_path, srv):
    ports = Ports.default(None)
    ports.fetcher, ports.finance = srv.site_fetcher(), Finance()
    x = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports)
    x.ok(x.switch("capability:checks", engaged=False, andre=True))
    x.tenant("acme", domains=("site.test",))
    x.ok(x.post("/tenants/acme/finance-client", {"request_id": rid(), "finance_client_id": CLIENT}, andre=True))
    x.ok(x.post("/tenants/acme/entity", {"request_id": rid(), "fields": [
        {**f, "source": "client_statement", "provenance": "Synthetic", "authority": "first_party"} for f in fields()]},
        andre=True), 201)
    srv.html("site.test", "/", "<title>Fixture</title><h1>Fixture</h1>")
    yield x
    x.svc.close()


def ask(h, what: str, caller: str = "audit_desk", **body):
    return h.client.post(f"/seo/v1/site-orders/{what}", json=body, headers=h.headers(caller))


def his(h, srv, site: str = SITE) -> None:
    line = h.ok(ask(h, "proof", client_id=CLIENT, site=site))["line"]
    srv.text("site.test", "/.well-known/zbm-site-check.txt", f"{line}\n")
    assert h.ok(ask(h, "proof", client_id=CLIENT, site=site))["state"] == "proven"


def crawl(h, request: str = "aj-1:site:0", **over):
    return ask(h, "crawl", **{"client_id": CLIENT, "site": SITE, "request_id": request, "invoice_id": INVOICE} | over)


def arrives(h, pages: list | None = None, **told) -> object:
    """Arachne sends a crawl of this site, with its own token only."""
    pages = pages or [p | {k: p[k].replace("acme.test", "site.test") for k in ("url", "key")}
                      for p in (cs.page("/"), cs.page("/a", extract={"titles": []}))]
    h.clock.advance(minutes=5)
    summary = cs.summary(pages, seed=SITE + "/", finished_at=iso(h.clock.now())) | told
    r = cs.open_crawl(h, summary, andre=False, caller="seo_agent")
    if r.status_code != 201:
        return r
    uid = r.json()["upload_id"]
    for n, (name, records) in enumerate((("pages", pages), ("links", cs.links_of(pages)), ("robots", [cs.robots()])), 1):
        h.ok(cs.piece(h, uid, n, name, cs.packed(records)))
    return cs.finish(h, uid)


# ------------------------------------------------------------------------------------------------ whose site

def test_only_the_line_on_the_site_itself_shows_that_it_is_his(h, srv):
    told = h.ok(ask(h, "proof", client_id=CLIENT, site=SITE))
    assert told["state"] == "not_proven" and re.fullmatch(r"zbm-site-check=[0-9a-f]{40}", told["line"])
    where = "/.well-known/zbm-site-check.txt"
    for body in ("", "zbm-site-check=" + "0" * 40, told["line"][:-1], "x" + told["line"], "<p>" + told["line"] + "</p>"):
        srv.text("site.test", where, body)
        assert h.ok(ask(h, "proof", client_id=CLIENT, site=SITE))["state"] == "not_proven", body
    srv.text("other.test", where, told["line"])
    srv.redirect("site.test", where, srv.url("other.test", where).replace(f":{srv.port}", ""))
    assert h.ok(ask(h, "proof", client_id=CLIENT, site=SITE))["state"] == "not_proven"
    srv.text("site.test", where, told["line"], status=404)
    assert h.ok(ask(h, "proof", client_id=CLIENT, site=SITE))["state"] == "not_proven"
    his(h, srv)
    again = h.restart()
    assert again.ok(ask(again, "proof", client_id=CLIENT, site=SITE))["state"] == "proven"
    again.svc.close()


def test_a_site_nobody_set_up_or_another_clients_gets_its_own_word(h):
    h.refused(ask(h, "proof", client_id=CLIENT, site="http://new.test"), 503, "SITE_NOT_SET_UP")
    h.refused(ask(h, "proof", client_id="party-2", site=SITE), 409, "SITE_NOT_THIS_CLIENTS")


def test_only_the_desk_may_ask_and_andre_is_not_needed(h):
    for caller in ("dashboard", "seo_agent", "hub", "compliance_38"):
        assert ask(h, "proof", caller=caller, client_id=CLIENT, site=SITE).status_code == 403
    assert h.client.get("/seo/v1/crawl-orders", headers=h.headers("audit_desk")).status_code == 403


# ------------------------------------------------------------------------------------------------ the free look

def test_nothing_is_looked_at_before_the_proof(h, srv):
    before = len(srv.seen)
    h.refused(ask(h, "look", client_id=CLIENT, site=SITE), 409, "SITE_NOT_PROVEN")
    assert len(srv.seen) == before


def seen_as(h, srv) -> tuple:
    r = h.ok(ask(h, "look", client_id=CLIENT, site=SITE))
    assert r["client_id"] == CLIENT
    return r["readable"], r["reason"], r["pages"]


def named(n: int, first: int = 0) -> str:
    return MAP.format("".join(f"<url><loc>{SITE}/p{i}</loc></url>" for i in range(first, first + n)))


def test_the_free_look_says_yes_no_or_not_known(h, srv):
    his(h, srv)
    assert seen_as(h, srv) == ("yes", None, None)                            # no sitemap: the size is not known
    srv.text("site.test", "/sitemap.xml", named(40), "application/xml")
    assert seen_as(h, srv) == ("yes", None, 40)
    srv.text("site.test", "/sitemap.xml", named(5001), "application/xml")
    assert seen_as(h, srv) == ("no", "SITE_TOO_LARGE", 5001)
    parts = "".join(f"<sitemap><loc>{SITE}/m{i}.xml</loc></sitemap>" for i in range(3))
    srv.text("site.test", "/sitemap.xml", f"<sitemapindex>{parts}</sitemapindex>", "application/xml")
    for i in range(3):
        srv.text("site.test", f"/m{i}.xml", named(2000, 2000 * i), "application/xml")
    assert seen_as(h, srv)[:2] == ("no", "SITE_TOO_LARGE")
    for status in (401, 403, 429):
        srv.html("site.test", "/", "no", status)
        assert seen_as(h, srv)[:2] == ("no", "SITE_REFUSES_US")
    for status in (404, 500, 503):
        srv.html("site.test", "/", "no", status)
        assert seen_as(h, srv)[:2] == ("unknown", "SITE_DOES_NOT_ANSWER")
    srv.html("other.test", "/", "<title>x</title>")
    srv.redirect("site.test", "/", "http://other.test/")
    assert seen_as(h, srv)[:2] == ("no", "SITE_LEADS_ELSEWHERE")
    srv.text("site.test", "/robots.txt", "User-agent: *\nDisallow: /\n")
    assert seen_as(h, srv)[:2] == ("no", "SITE_ROBOTS_KEEPS_US_OUT")
    srv.text("site.test", "/robots.txt", "", status=503)
    assert seen_as(h, srv)[:2] == ("unknown", "SITE_DOES_NOT_ANSWER")


def test_a_look_is_a_handful_of_requests(h, srv):
    his(h, srv)
    parts = "".join(f"<sitemap><loc>{SITE}/m{i}.xml</loc></sitemap>" for i in range(500))
    srv.text("site.test", "/sitemap.xml", f"<sitemapindex>{parts}</sitemapindex>", "application/xml")
    before = len(srv.seen)
    assert seen_as(h, srv) == ("yes", None, None) and len(srv.seen) - before <= 12


# ------------------------------------------------------------------------------------------------ the paid crawl

def test_one_paid_order_lets_in_one_crawl_and_gives_one_page(h, srv):
    his(h, srv)
    assert arrives(h).json()["detail"] == "ANDRE_APPROVAL_REQUIRED"          # nobody paid
    first = h.ok(crawl(h))
    assert (first["status"], first["client_id"]) == ("running", CLIENT) and h.ok(crawl(h)) == first
    (work,) = h.ok(h.client.get("/seo/v1/crawl-orders", headers=h.headers("seo_agent")))
    assert (work["tenant"], work["seed"], work["order_id"]) == ("acme", SITE + "/", first["order_id"])
    assert work["own_site_consent"]["site"] == "site.test" and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", work["own_site_consent"]["recorded_at"])
    h.refused(ask(h, "document", client_id=CLIENT, order_id=first["order_id"]), 409, "NO_RESULT")
    assert h.ok(arrives(h))["status"] == "received"
    assert h.ok(crawl(h))["status"] == "completed"
    assert h.ok(h.client.get("/seo/v1/crawl-orders", headers=h.headers("seo_agent"))) == []
    assert arrives(h).json()["detail"] == "ANDRE_APPROVAL_REQUIRED"          # the second one is nobody's order
    r = ask(h, "document", client_id=CLIENT, order_id=first["order_id"])
    assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == r.headers["x-report-sha256"]
    spec = importlib.util.spec_from_file_location("desk_report_page", DESK / "report_page.py")
    portal = importlib.util.module_from_spec(spec)
    sys.modules["desk_report_page"] = portal
    spec.loader.exec_module(portal)
    portal.check(r.content, r.headers["x-report-sha256"])                     # the portal shows it
    text = r.content.decode()
    assert "Page without a title: 1 found." in text and "https://site.test/a" in text and "Your site audit" in text
    assert ask(h, "document", client_id="party-2", order_id=first["order_id"]).status_code == 404
    again = h.restart()
    assert ask(again, "document", client_id=CLIENT, order_id=first["order_id"]).content == r.content
    again.svc.close()


@pytest.mark.parametrize("says, word", [
    ({"status": "issued"}, "INVOICE_NOT_PAID"), ({"refunded": True}, "INVOICE_REFUNDED"), ({"held": True}, "INVOICE_HELD"),
    ({"charged_back": True}, "INVOICE_REFUNDED"), ({"client_id": "party-2"}, "INVOICE_TENANT_MISMATCH")])
def test_finance_is_asked_before_the_order_the_crawl_and_the_page(h, srv, says, word):
    his(h, srv)
    f = h.ports.finance
    f.says = says
    h.refused(crawl(h), 409, word)
    assert not h.svc.site_orders
    f.says = {}
    order = h.ok(crawl(h))["order_id"]
    f.says = says
    assert arrives(h).json()["detail"] == word and not h.svc.crawls
    f.says = {}
    h.ok(arrives(h))
    f.says = says
    h.refused(ask(h, "document", client_id=CLIENT, order_id=order), 409, word)
    f.says, f.error = {}, "FINANCE_UNAVAILABLE"
    h.refused(ask(h, "document", client_id=CLIENT, order_id=order), 503, "FINANCE_UNAVAILABLE")


def test_compliance_can_take_its_yes_back_at_every_step(h, srv):
    his(h, srv)
    h.ports.compliance.refuse.add(CLIENT)
    h.refused(crawl(h), 409, "COMPLIANCE_NOT_ACTIVATED")
    h.ports.compliance.refuse.clear()
    order = h.ok(crawl(h))["order_id"]
    h.ok(arrives(h))
    h.ports.compliance.refuse.add(CLIENT)
    h.refused(ask(h, "document", client_id=CLIENT, order_id=order), 409, "COMPLIANCE_NOT_ACTIVATED")


def test_never_two_crawls_for_one_payment(h, srv):
    his(h, srv)
    first = h.ok(crawl(h))
    assert h.ok(crawl(h, "aj-1:site:1"))["order_id"] == first["order_id"]     # the desk lost count
    h.refused(crawl(h, site="https://site.test"), 409, "REQUEST_ID_REUSED")
    h.ok(arrives(h))
    second = h.ok(crawl(h, "aj-1:site:1000"))                                # Andre rejected the report: made again
    assert second["order_id"] != first["order_id"] and second["status"] == "running"
    for n in range(2001, 2004):
        h.ok(arrives(h))
        h.clock.advance(days=1, minutes=1)
        h.ok(crawl(h, f"aj-1:site:{n}"))
    h.ok(arrives(h))
    h.refused(crawl(h, "aj-1:site:9000"), 409, "TOO_MANY_CRAWLS")


def test_a_crawl_made_before_the_order_or_of_another_site_is_not_the_one(h, srv):
    his(h, srv)
    h.ok(crawl(h))
    old = iso(h.clock.now() - timedelta(hours=1))
    for told in ({"finished_at": old}, {"seed": "http://other.test/"}, {"seed": 7}, {"finished_at": "yesterday"}, {"seed": "http://["}):
        assert arrives(h, **told).json()["detail"] == "ANDRE_APPROVAL_REQUIRED", told
    assert not h.svc.crawls


def test_a_refused_crawl_is_told_to_the_desk_with_its_reason(h, srv, monkeypatch):
    his(h, srv)
    h.ok(crawl(h))
    monkeypatch.setattr("svc_crawls.PAGES_MAX", 1)
    h.refused(arrives(h), 409, "CRAWL_TOO_LARGE")
    got = h.ok(crawl(h))
    assert (got["status"], got["reason"]) == ("refused", "CRAWL_TOO_LARGE")


def test_ready_names_everything_of_ours_that_is_missing(h):
    assert h.ok(ask(h, "ready")) == {"wrong": []}
    h.clock.advance(hours=1, minutes=1)
    assert h.ok(ask(h, "ready")) == {"wrong": ["CRAWLER_NOT_SEEN"]}
    h.ok(h.client.get("/seo/v1/crawl-orders", headers=h.headers("seo_agent")))
    h.ports.finance.connected = h.ports.compliance.connected = False
    h.ok(h.switch("capability:checks"))
    assert h.ok(ask(h, "ready")) == {"wrong": ["SITE_AUDITS_OFF", "FINANCE_NOT_CONFIGURED", "COMPLIANCE_NOT_CONFIGURED"]}
    h.ports.compliance.connected = True
    h.refused(ask(h, "proof", client_id=CLIENT, site=SITE), 503, "SITE_AUDITS_OFF")
    assert h.ok(h.client.get("/seo/v1/crawl-orders", headers=h.headers("seo_agent"))) == []


def test_nothing_private_reaches_the_ledger(h, srv):
    his(h, srv)
    order = h.ok(crawl(h))["order_id"]
    h.ok(arrives(h))
    ask(h, "document", client_id=CLIENT, order_id=order)
    text = json.dumps([{k: v for k, v in e.items() if k != "_payload"} for e in h.ledger.events])
    assert "site.test" not in text and RECORD["telephone"] not in text and "site_page_rendered" in text


# ------------------------------------------------------------------------------------------------ the desk's own plug

PLUG = """
import json, sys
sys.path.insert(0, {src!r})
from net_seo import HttpSeo
from plugs import SiteAudit
plug = SiteAudit(HttpSeo({url!r}, {token!r}, {caller!r})).for_order({{"site": {site!r}}}, {invoice!r})
for line in sys.stdin:
    act, args = json.loads(line)
    try:
        out = getattr(plug, act)(*args)
        if act == "run":
            kept, out = out.data, [out.client_id, out.try_no, sorted(out.source)]
        if act == "document":
            out = out.decode()
        said = {{"said": out, "asks_for": plug.asks_for}}
    except Exception as exc:
        said = {{"raised": type(exc).__name__, "code": getattr(exc, "code", str(exc))}}
    print(json.dumps(said), flush=True)
"""


@pytest.fixture
def desk(h):
    """audit-py's real plug and client, in a process of its own (the two services share module names)."""
    server = uvicorn.Server(uvicorn.Config(api._wrap(api.create_app(h.svc, h.settings)), host="127.0.0.1", port=0,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    code = PLUG.format(src=str(DESK), url=url, token=helpers.SERVICE_TOKEN, caller=helpers.CALLERS["audit_desk"], site=SITE,
                       invoice=INVOICE)
    run = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def act(what: str, *args):
        run.stdin.write(json.dumps([what, args]) + "\n")
        run.stdin.flush()
        return json.loads(run.stdout.readline())
    yield act
    run.kill()
    run.communicate()
    server.should_exit = True


def test_the_desks_own_plug_walks_one_order(h, srv, desk):
    assert desk("ready")["said"] == []
    first = desk("check_access", CLIENT)
    assert first["said"] is False and first["asks_for"]["site"] == SITE
    srv.text("site.test", "/.well-known/zbm-site-check.txt", first["asks_for"]["line"])
    assert desk("check_access", CLIENT) == {"said": True, "asks_for": {}}
    srv.text("site.test", "/sitemap.xml", named(40), "application/xml")
    assert desk("measure", CLIENT)["said"] == {"readable": "yes", "pages": 40, "reason": ""}
    srv.html("site.test", "/", "no", 403)
    assert desk("measure", CLIENT) == {"raised": "NotYet", "code": "SITE_REFUSES_US"}
    h.ports.finance.says = {"status": "issued"}
    assert desk("run", CLIENT, "aj-1", 0) == {"raised": "No", "code": "INVOICE_NOT_PAID"}
    h.ports.finance.says = {}
    assert desk("run", CLIENT, "aj-1", 0) == {"raised": "NotYet", "code": "RUNNING"}
    h.ok(arrives(h))
    assert desk("run", CLIENT, "aj-1", 0)["said"] == [CLIENT, 0, ["audit_id"]]
    (order,) = h.svc.site_orders
    page = desk("document", CLIENT, json.dumps({"order_id": order}))
    assert "Your site audit" in page["said"]
    h.ports.finance.says = {"refunded": True}
    assert desk("document", CLIENT, json.dumps({"order_id": order})) == {"raised": "No", "code": "INVOICE_REFUNDED"}
