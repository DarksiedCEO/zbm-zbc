"""An order for the audit of a site: his own site, a free look, one paid crawl, one report. No word of a store."""

from __future__ import annotations

import hashlib
import re

import by_product
import httpx
import mail_texts
import plain_words
import pytest
from errors import Refused
from net_seo import NO, WAIT, HttpSeo
from ports import SITE_SETUP, No, NotYet, Silent
from standins import SITE, World, order, page, tap

BAD_SITES = [
    None, "", "shop.example", "ftp://shop.example", "https://shop.example/", "https://shop.example/a", "https://SHOP.example",
    "https://user@shop.example", "https://shop.example:8443", "https://127.0.0.1", "https://localhost", "https://shop..example",
    "https://-a.example", "https://shop.example\n", " https://shop.example", 7,
]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def at(w, state):
    desk = w.desk()
    job = desk.take(order(product="site_audit"))
    assert w.walk(desk, job, to=state).state == state
    return desk, job


def days(w, desk, n):
    for _ in range(n * 4):
        desk.tick()
        assert not desk.worker.errors, desk.worker.errors
        w.clock.advance(hours=6)


def kinds(w):
    return [b["kind"] for b in w.sent.values()]


# ------------------------------------------------------------------------------------------------ the order

@pytest.mark.parametrize("site", BAD_SITES)
def test_an_order_needs_the_plain_address_of_a_site(w, site):
    desk = w.desk()
    with pytest.raises(Refused, match="ORDER_FORM"):
        desk.take({**order(product="site_audit"), "site": site})


def test_a_site_belongs_to_a_site_audit_and_only_there(w):
    desk, bare = w.desk(), order(product="site_audit")
    del bare["site"]
    for wrong in (bare, {**order(), "site": SITE}):
        with pytest.raises(Refused, match="ORDER_FORM"):
            desk.take(wrong)


def test_without_a_price_it_is_not_sold(w):
    desk = w.desk()
    del desk.prices["site_audit"]
    with pytest.raises(Refused, match="NOT_THE_FIXED_PRICE"):
        desk.take(order(product="site_audit"))
    desk.near.audits.pop("site_audit")
    with pytest.raises(Refused, match="PRODUCT_NOT_SOLD"):
        desk.take(order(product="site_audit"))


# ------------------------------------------------------------------------------------------------ before the money

def test_nothing_is_looked_at_before_he_showed_that_the_site_is_his(w):
    desk, job = at(w, "ACCESS")
    w.connected.clear()
    desk.tick()
    (first,) = [b for b in w.sent.values() if b["kind"] == "site_proof"]                    # at once
    assert (first["line"], first["site"]) == ("zbm-site-check=" + "a" * 32, SITE)
    said = mail_texts.compose("site_proof", first, "", 30)["text"]
    assert first["line"] in said and SITE + "/.well-known/zbm-site-check.txt" in said
    days(w, desk, 16)
    assert kinds(w).count("site_proof") == 4 and "seo.look" not in w.count
    assert desk.book.jobs[job].state in ("CLOSED_UNPAID", "CLOSING") and w.invoices == {}


def test_a_site_too_large_ends_before_any_invoice_and_he_is_told_once(w):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"], w.site_look = True, {"readable": "no", "pages": 6000, "reason": "SITE_TOO_LARGE"}
    days(w, desk, 3)
    assert desk.book.jobs[job].state == "CLOSED_UNPAID" and w.invoices == {} and w.site_runs == {}
    assert kinds(w).count("site_cannot_be_audited") == 1 and "SITE_CANNOT_BE_READ" in desk.book.jobs[job].alerts


@pytest.mark.parametrize("look", [
    {"readable": "no", "reason": "SITE_REFUSES_US"}, {"readable": "no", "reason": "SITE_ROBOTS_KEEPS_US_OUT"},
    {"readable": "unknown", "reason": "SITE_DOES_NOT_ANSWER"}])
def test_a_site_that_keeps_us_out_is_his_to_open_and_nobody_is_billed_meanwhile(w, look):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"], w.site_look = True, look
    days(w, desk, 8)
    assert desk.book.jobs[job].state == "ACCESS" and w.invoices == {}
    assert kinds(w).count("site_does_not_let_us_in") == 3 and look["reason"] in desk.book.jobs[job].alerts
    w.site_look = {}
    days(w, desk, 1)
    assert desk.book.jobs[job].state == "INVOICE"


def test_an_unknown_answer_is_never_a_yes(w):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"] = True
    for look in ({"readable": "maybe"}, {"readable": "yes", "pages": "40"}, {"readable": True}, {"client_id": "shop-2"}):
        w.site_look = look
        days(w, desk, 1)
        assert desk.book.jobs[job].state == "ACCESS" and w.invoices == {}, look


@pytest.mark.parametrize("ours", sorted(SITE_SETUP))
def test_a_fault_of_ours_holds_the_order_and_his_days_stand_still(w, ours):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"] = ours
    days(w, desk, 20)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("ACCESS", ours) and "site_proof" not in kinds(w)
    w.connected["shop-1"] = True
    days(w, desk, 2)
    assert desk.book.jobs[job].state == "INVOICE"


@pytest.mark.parametrize("ours", sorted(SITE_SETUP))
def test_no_page_is_open_while_we_could_not_run_it(w, ours):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    w.wrong_seo = [ours]
    assert w.press(desk, job) == ("our_side", None)
    w.wrong_seo = []
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "page"


def test_the_site_is_looked_at_once_more_when_he_presses(w):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    w.clock.advance(minutes=11)
    w.site_look = {"readable": "no", "pages": 9000, "reason": "SITE_TOO_LARGE"}
    assert w.press(desk, job) == ("site_no", None)
    desk.tick()
    assert "SITE_REFUSED_AT_PAYMENT" in desk.book.jobs[job].alerts
    w.clock.advance(minutes=11)
    w.site_look = {"readable": "no", "reason": "SITE_REFUSES_US"}
    assert w.press(desk, job) == ("site_right", None)


# ------------------------------------------------------------------------------------------------ one paid crawl

def test_one_order_is_one_crawl_however_long_it_runs(w):
    desk, job = at(w, "AUDIT")
    assert w.site_runs == {}                                                                # not before he paid
    days(w, desk, 3)
    assert len(w.site_runs) == 1 and next(iter(w.site_runs.values()))["asked"] > 5
    desk.close()
    desk = w.desk()                                                                         # after a crash too
    days(w, desk, 1)
    assert len(w.site_runs) == 1
    w.site_started.add("shop-1")
    w.walk(desk, job, to="DELIVERED")
    assert len(w.site_runs) == 1 and kinds(w).count("report_is_ready") == 1 and w.wrong == []


@pytest.mark.parametrize("word", sorted(WAIT))
def test_a_question_put_off_keeps_its_number(w, word):
    desk, job = at(w, "AUDIT")
    days(w, desk, 1)
    seo, asked = desk.near.audits["site_audit"].seo, []

    def later(request_id, *_a):
        asked.append(request_id)
        raise NotYet(word, WAIT[word])
    seo.audit = later
    days(w, desk, 2)
    assert set(asked) == set(w.site_runs) and len(w.site_runs) == 1


def test_a_crawl_refused_for_good_comes_to_andre(w):
    desk, job = at(w, "AUDIT")
    desk.near.audits["site_audit"].seo.audit = lambda _id, client, *_a: {
        "client_id": client, "order_id": "site-1", "status": "refused", "reason": "CRAWL_TOO_HEAVY"}
    days(w, desk, 1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("AUDIT", "AUDIT_CANNOT", "CRAWL_TOO_HEAVY")


@pytest.mark.parametrize("how", ["stop", "refund"])
@pytest.mark.parametrize("state", ["AUDIT", "DOCUMENT", "RELEASE"])
def test_a_stop_or_a_refund_ends_it_without_a_report(w, how, state):
    desk, job = at(w, state)
    if how == "stop":
        tap(desk, "stop", job, desk.book.jobs[job].n)
    else:
        w.take_back(w.invoice(desk, job))
    desk.nudge(job)
    desk.tick()
    asked = dict(w.count)
    days(w, desk, 2)
    assert desk.book.jobs[job].state in ("REFUND_DUE", "REFUNDED") and w.live == []
    assert [w.count.get(n, 0) for n in ("seo.audit", "seo.document")] == [asked.get(n, 0) for n in ("seo.audit",
                                                                                                    "seo.document")]


# ------------------------------------------------------------------------------------------------ words

def test_nobody_who_ordered_a_site_audit_reads_of_a_store(w):
    site = by_product.SITE
    for kind in ("site_proof", site.cannot_mail, site.access_mail, "audit_takes_longer", "report_is_ready"):
        said = mail_texts.compose(kind, {"token": "t", "line": "l", "site": SITE}, "https://p.example", 30)
        assert not re.search(r"\bstores?\b", said["subject"] + said["text"], re.I), kind
    codes = {site.cannot, site.refused, site.not_checked, site.not_told, *SITE_SETUP, "CRAWL_TOO_HEAVY", "SITE_REFUSES_US",
             "SITE_ROBOTS_KEEPS_US_OUT", "SITE_DOES_NOT_ANSWER", "INVOICE_NEEDS_ANDRE", "REPORT_NEEDS_ANDRE", "NEEDS_ANDRE"}
    for c in codes:
        words = plain_words.plain(c)
        assert words is not plain_words.UNKNOWN and not re.search(r"\bstores?\b", " ".join(words), re.I), c


# ------------------------------------------------------------------------------------------------ over the network

def seo(answer):
    seen = []

    def handler(request):
        seen.append(request)
        return answer if isinstance(answer, httpx.Response) else answer(request)
    return HttpSeo("http://seo.example", "t" * 40, "c" * 40, httpx.MockTransport(handler)), seen


def test_it_shows_its_own_two_tokens_and_never_andres():
    client, seen = seo(httpx.Response(200, json={"client_id": "c"}))
    client.audit("aj-1:site:0", "shop-1", SITE, "fin-inv-1")
    (r,) = seen
    assert r.headers["authorization"] == "Bearer " + "t" * 40 and r.headers["x-seo-caller-token"] == "c" * 40
    assert not [k for k in r.headers if "andre" in k] and r.url.path == "/seo/v1/site-orders/crawl"


@pytest.mark.parametrize("status, word, means", [
    *((409, w, No) for w in sorted(NO)), *((409, w, NotYet) for w in sorted(WAIT)), *((503, w, NotYet) for w in sorted(SITE_SETUP)),
    (409, "SOMETHING_NEW", Silent), (401, "UNAUTHORIZED", Silent), (403, "FORBIDDEN", Silent), (404, "NOT FOUND", Silent),
    (503, "LEDGER_UNAVAILABLE", Silent), (500, "INVOICE_NOT_PAID", Silent)])
def test_every_answer_has_one_meaning_and_an_unknown_one_is_no_answer(status, word, means):
    client, _ = seo(httpx.Response(status, json={"detail": word}))
    with pytest.raises(means):
        client.audit("aj-1:site:0", "shop-1", SITE, "fin-inv-1")


def test_a_page_that_changed_on_its_way_is_no_page():
    body = page("report")
    good = httpx.Response(200, content=body, headers={"X-Report-SHA256": hashlib.sha256(body).hexdigest()})
    assert seo(good)[0].document("shop-1", "o") == body
    with pytest.raises(Silent):
        seo(httpx.Response(200, content=body + b" ", headers=good.headers))[0].document("shop-1", "o")


# ------------------------------------------------------------------------------------------------ settings

def test_it_stays_off_until_there_is_a_price_and_then_needs_the_seo_service(tmp_path):
    import config
    from test_21_server_start import good, wrong

    env, more = good(tmp_path), {"AUDIT_SEO_URL": "http://seo.railway.internal:8500", "AUDIT_SEO_TOKEN": "s" * 40,
                                 "AUDIT_SEO_CALLER_TOKEN": "d" * 40}
    for off in ({}, {"AUDIT_PRICE_SITE_AUDIT": ""}, {"AUDIT_PRICE_SITE_AUDIT": " ", **more}):
        assert "site_audit" not in config.load({**env, **off}).prices
    on = {**env, "AUDIT_PRICE_SITE_AUDIT": "350.00"}
    assert [s.split()[0] for s in wrong(on)] == sorted(more, key=lambda k: k != "AUDIT_SEO_URL")
    c = config.load({**on, **more})
    assert c.prices == {"store_audit": "750.00", "site_audit": "350.00"} and "s" * 40 not in repr(c)
    assert wrong({**on, **more, "AUDIT_SEO_TOKEN": env["AUDIT_LEDGER_TOKEN"]})[0].startswith("AUDIT_SEO_TOKEN and")
    assert wrong({**on, **more, "AUDIT_PRICE_SITE_AUDIT": "free"})[0].startswith("AUDIT_PRICE_SITE_AUDIT is wrong")


def test_the_program_builds_the_plug_only_with_a_price(tmp_path, monkeypatch):
    import config
    import serve
    from plugs import SiteAudit
    from test_21_server_start import good

    built = []
    monkeypatch.setattr(serve, "open_desk", lambda *a, **k: built.append(a[2]) or type("O", (), {"desk": None})())
    monkeypatch.setattr(serve, "AndreDesk", lambda *_a: None)
    more = {"AUDIT_PRICE_SITE_AUDIT": "350.00", "AUDIT_SEO_URL": "http://seo.railway.internal:8500",
            "AUDIT_SEO_TOKEN": "s" * 40, "AUDIT_SEO_CALLER_TOKEN": "d" * 40}
    serve.build(config.load(good(tmp_path)))
    serve.build(config.load({**good(tmp_path), **more}))
    assert [set(n.audits) for n in built] == [{"store_audit"}, {"store_audit", "site_audit"}]
    assert isinstance(built[1].audits["site_audit"], SiteAudit)
