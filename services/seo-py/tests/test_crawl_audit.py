"""A whole crawl judged through the real app: the record, the client document, the annex, and who may have them."""

from __future__ import annotations

import csv
import gzip
import hashlib
import html
import io
import os
import tracemalloc

import pytest

import annex_store
import crawl_report
from checks_support import RECORD, SAMPLES, report, run
from crawl_rules import Finding, Looked, NotJudged, Result, State
from crawl_support import (
    SITE, finish, here, links_of, open_crawl, opened, packed, page, piece, robots, sent, summary, upload,
)
from helpers import rid


@pytest.fixture
def o(hd):
    h = opened(hd)
    yield h
    h.svc.close()


def site(*more: dict) -> list:
    """A small sound site and what is wrong with it."""
    home = page("/", ("/a", "/b", "/gone"), depth=0)
    gone = page("/gone", status=404, extract=None, in_sitemap=False)
    return [home, page("/a", ("/",)), page("/b", ("/",)), gone, *more]


def judged(h, pages: list, told: dict | None = None) -> dict:
    got = h.ok(upload(h, pages, told=told))
    return h.ok(h.get(f"/tenants/acme/checks/{got['received']['check_id']}")) | {"upload_id": got["upload_id"]}


def rule(check: dict, name: str) -> dict:
    return next(x for x in check["result"]["rules"] if x["rule"] == name)


def annex(h, uid: str, n: int = 1, tid: str = "acme", andre: bool = True):
    headers = h.headers("dashboard", andre)
    return h.client.get(f"/seo/v1/tenants/{tid}/crawls/{uid}/annex/{n}", headers=headers)


def rows(answer: dict) -> list:
    return list(csv.reader(io.StringIO(answer["content"].removeprefix("\ufeff"))))[1:]


def document(h, check: dict, fmt: str = "html") -> str:
    return h.ok(report(h, [check["check_id"]], fmt=fmt), 201)["content"]


# ------------------------------------------------------------------------------------------------ what a client reads

@pytest.mark.parametrize("fmt", ["markdown", "html"])
def test_faults_of_both_judges_reach_the_document_and_the_annex(o, fmt):
    c = judged(o, site(page("/t", extract={"titles": []}), page("/e", status=503, extract=None)))
    assert rule(c, "broken_link")["found"] == rule(c, "title_missing")["found"] == rule(c, "server_error")["found"] == 1
    doc = document(o, c, fmt)
    for said in ("Page without a title: 1 found.", SITE + "/t", "Link to a page that is gone: 1 found.", SITE + "/gone",
                 "listed once, as errors", "Annex: every address with a fault", c["result"]["annex"][0]["sha256"]):
        assert said in doc, said
    got = o.ok(annex(o, c["upload_id"]))
    told = {(r[0], r[2], r[5]) for r in rows(got)}
    assert {("title_missing", SITE + "/t", ""), ("server_error", SITE + "/e", ""),
            ("broken_link", SITE + "/gone", SITE + "/")} <= told
    assert hashlib.sha256(got["content"].encode()).hexdigest() == got["sha256"] == c["result"]["annex"][0]["sha256"]


def test_every_rule_is_in_the_document_with_its_state(o):
    c = judged(o, site(page("/late", state="QUEUED", status=None, extract=None, fetched_at=None)))
    assert [x["rule"] for x in c["result"]["rules"]] == list(crawl_report.RULES)
    assert {x["state"] for x in c["result"]["rules"]} == {str(s) for s in State}
    doc = html.unescape(document(o, c))
    assert all(crawl_report.RULES[x["rule"]][0] in doc for x in c["result"]["rules"])
    clean, part, unknown = (doc.index(x) for x in ("Judged in full, and none found", "PARTLY CHECKED", "NOT CHECKED"))
    assert clean < part < unknown
    for x in c["result"]["rules"]:
        at = doc.index(crawl_report.RULES[x["rule"]][0], 0 if x["state"] == "FOUND" else clean)
        assert {"FOUND": at < clean, "NONE_FOUND": clean < at < part, "PARTLY": part < at < unknown,
                "NOT_JUDGED": at > unknown}[x["state"]], x
    assert "the crawl did not reach the page (1)" in doc and c["result"]["outcome"] == "PARTIAL"


def test_a_stopped_crawl_never_reads_as_clean(o):
    c = judged(o, site(), told=summary(site(), complete=False, state="BUDGET"))
    states = {x["rule"]: x["state"] for x in c["result"]["rules"]}
    assert {r for r, s in states.items() if s == "NONE_FOUND"} == {"robots_unreachable", "robots_blocks_search"}
    assert "stopped before the end, so the rest of the site is not known" in document(o, c)


def confirmed(h, pages: list) -> dict:
    b = {"request_id": rid(), "summary": summary(pages), "record_is_complete": True}
    uid = h.ok(h.post("/tenants/acme/crawls", b, andre=True), 201)["upload_id"]
    for n, (name, data) in enumerate((("pages", pages), ("links", links_of(pages)), ("robots", [robots()])), 1):
        h.ok(piece(h, uid, n, name, packed(data)))
    got = h.ok(finish(h, uid))
    return h.ok(h.get(f"/tenants/acme/checks/{got['received']['check_id']}"))


def test_the_document_says_what_the_business_facts_were_compared_with(o):
    unconfirmed = judged(o, site())
    assert unconfirmed["result"]["compared"] is None and rule(unconfirmed, "nap_mismatch")["state"] == "NOT_JUDGED"
    assert "were not compared: nobody has confirmed" in document(o, unconfirmed)
    doc = document(o, confirmed(o, site()))
    assert f"Compared with this name: {RECORD['name']}, this number: {RECORD['telephone']}, this address: " in doc
    assert "100 Example Street, Example City, CA, 90001" in doc and "If a branch" in doc


def refused(path: str, status: int = 403) -> dict:
    return page(path, status=status, extract=None)


ABOUT_THE_ROBOTS_FILE = {"robots_unreachable", "robots_blocks_search"}


@pytest.mark.parametrize("wall", [
    [refused("/", 403)], [refused("/", 401), refused("/a", 429)],
    [page("/", state="SKIPPED", reason="ROBOTS", status=None, extract=None, fetched_at=None)]])
def test_a_site_that_shuts_us_out_is_never_called_clean(o, wall):
    c = judged(o, wall)
    unseen = {x["rule"] for x in c["result"]["rules"] if x["state"] == "NONE_FOUND" and not x["judged"]}
    assert not unseen
    doc = document(o, c, "markdown")
    clean = doc[doc.index("Judged in full"):doc.index("NOT CHECKED")]
    assert "nothing of this kind" not in doc and "Page that offers next to nothing" not in clean
    assert "could not read a single page" in doc and "No fault was found" not in doc


def test_pages_that_refuse_us_are_named_beside_what_was_judged(o):
    c = judged(o, site(refused("/members"), refused("/staff", 401)))
    for name in ("canonical_multiple", "title_multiple", "description_missing"):
        x = rule(c, name)
        assert x["state"] == "PARTLY" and ["the site refused our crawler", 2] in x["reasons"], name
    assert rule(c, "server_error")["state"] == "NONE_FOUND"  # an answer, and no server error
    assert ["the site refused our crawler", 2] in rule(c, "broken_link")["reasons"]  # found, and not all seen
    assert "It was refused at 2 of them" in document(o, c)


def test_pages_that_robots_txt_keeps_us_out_of_are_counted_in_the_document(o):
    closed = page("/admin/x", state="SKIPPED", reason="ROBOTS", status=None, extract=None, fetched_at=None)
    c = judged(o, site(closed))
    assert rule(c, "title_multiple")["state"] == "NONE_FOUND"  # closed to others too, as a rule
    assert "keeps our crawler out of 1 address. Nothing is known of it" in document(o, c)


def test_an_annex_without_a_fault_does_not_claim_one(o):
    c = judged(o, [page("/", ("/a", "/b"), depth=0), page("/a", ("/",)), page("/b", ("/",)), refused("/members")])
    assert not any(x["found"] for x in c["result"]["rules"])
    assert "Annex: examples of what was not judged, as CSV" in document(o, c)


def test_a_crawl_that_the_ledger_does_not_know_is_said(o):
    assert "its origin is not proved" in document(o, judged(o, site()))


def test_hostile_page_text_stays_text(o):
    evil = "<script>alert(1)</script> [x](http://evil.test)"
    pages = site(*(page(f"/{n}", extract={"titles": [evil]}) for n in ("d1", "d2")))
    c = judged(o, pages)
    assert rule(c, "title_duplicate")["found"] == 1
    assert "<script>" not in document(o, c, "html")
    assert "[x](http" not in document(o, c, "markdown").replace("` [x](http://evil.test `", "")


# ---------------------------------------------------------------------------------------------- large, and nothing cut

def test_the_document_shows_twenty_and_the_annex_has_all_in_numbered_files(o, monkeypatch):
    here(monkeypatch)
    monkeypatch.setattr(crawl_report, "FILE_ROWS", 40)
    c = judged(o, site(*(page(f"/p{n}", extract={"titles": []}) for n in range(90))))
    doc = document(o, c)
    assert "Page without a title: 90 found." in doc and "And 70 more, all in the annex." in doc
    files = c["result"]["annex"]
    assert [f["file"] for f in files] == list(range(1, len(files) + 1)) and len(files) >= 3
    got = [r for f in files for r in rows(o.ok(annex(o, c["upload_id"], f["file"])))]
    assert len(got) == sum(f["rows"] for f in files) and all(f["rows"] == 40 for f in files[:-1])
    assert {r[2] for r in got if r[0] == "title_missing"} == {f"{SITE}/p{n}" for n in range(90)}
    assert all(f["sha256"] in doc for f in files)
    o.refused(annex(o, c["upload_id"], len(files) + 1), 404, "ANNEX_NOT_FOUND")


def test_every_fault_and_every_page_it_shows_on_is_in_the_annex(o):
    dead = [f"/dead-{n}" for n in range(60)]
    pages = [page("/", ("/a", "/b"), depth=0), *(page(f"/p{n}", tuple(dead)) for n in range(30)),
             *(page(d, status=404, extract=None, in_sitemap=False) for d in dead)]
    c = judged(o, pages)
    got = [r for f in c["result"]["annex"] for r in rows(o.ok(annex(o, c["upload_id"], f["file"])))]
    links = {(r[2], r[5]) for r in got if r[0] == "broken_link"}
    assert links >= {(SITE + d, f"{SITE}/p{n}") for d in dead for n in range(30)}
    assert not [r for r in got if r[5].startswith("and ")] and not any(x["not_listed"] for x in c["result"]["rules"])
    doc = document(o, c)
    assert "Annex: every address with a fault, and examples of what was not judged" in doc
    assert "not listed anywhere" not in doc


def result(findings: list, not_judged: tuple = (), **looked) -> list:
    rows_ = [Looked(r, State.NONE_FOUND, 1, 0, 0, 0) for r in crawl_report.RULES]
    n = len(findings)
    rows_[0] = Looked("server_error", **({"state": State.FOUND, "judged": n, "not_judged": 0, "found": n,
                                          "not_listed": 0} | looked))
    return [Result("t/1", tuple(findings), not_judged, tuple(rows_))]


def test_what_a_judge_counts_but_does_not_list_is_said():
    found = [Finding("server_error", SITE + "/x", "w", (), "do", (SITE + "/y",), more=7)]
    judges = result(found, judged=60, found=60, not_listed=59)
    assert [r[5] for r in crawl_report.annex(judges, crawl_report.Shown())] == [SITE + "/y", "and 7 more pages"]
    crawl = {"pages": 60, "pages_read": 60, "refused": 0, "closed": 0, "read": 60,
             "day": "2026-10-08", "oldest_page": None, "complete": True,
             "on_ledger": True}
    kept = crawl_report.record(judges, crawl, None, [], 0)
    text = " ".join(t for _s, t in crawl_report.lines(kept))
    assert kept["outcome"] == "PARTIAL" and "59 more were counted and are not listed anywhere." in text
    assert "It shows on 8 more pages." in text
    held = kept | {"annex": [{"file": 1, "rows": 2, "sha256": "0" * 64}]}
    assert "every address" not in " ".join(t for _, t in crawl_report.lines(held))


def test_items_not_judged_are_in_the_annex_too():
    left = (NotJudged("server_error", "the page did not answer", 9, (SITE + "/a", SITE + "/b")),)
    got = list(crawl_report.annex(result([], left), crawl_report.Shown()))
    assert [(r[1], r[2], r[4]) for r in got] == [("NOT JUDGED", SITE + x, "9 in all") for x in ("/a", "/b")]


# ---------------------------------------------------------------------------------------------- personal data, formulas

@pytest.mark.parametrize("text", [
    "write to jane.roe@example.com", "jane.roe@exam...", "call 202 555 0147", "Ring 202 555 01...", "Jane at @janeroe",
    "x " * 146 + "jane.roe@example.com", "x " * 143 + "202 555 0147 now", "from 192.0.2.44"])
def test_a_quote_with_personal_data_is_withheld_or_loses_it(text):
    shown = crawl_report.Shown()
    got = shown.quote(text)
    assert (got == crawl_report.WITHHELD and shown.withheld == 1) or not any(x in got for x in ("jane", "555", "192."))


def test_a_plain_quote_is_shown_and_a_long_one_says_it_goes_on():
    shown = crawl_report.Shown()
    assert shown.quote("Lamp number 5, 19.99 USD") == "Lamp number 5, 19.99 USD"
    long = shown.quote("word " * 100)
    assert len(long) <= crawl_report.QUOTE_MAX + 4 and long.endswith("word ...") and not shown.withheld


@pytest.mark.parametrize(("url", "shown"), [
    ("/u?mail=jane%40example.com", False), ("/member/202-555-0147", False), ("/u/2025550147", False),
    ("/products/lamp?variant=41234567890123", True), ("/products/1234567-lamp", True), ("/2026/12/24/news", True)])
def test_an_address_is_withheld_for_a_person_not_for_a_shop_number(url, shown):
    assert (crawl_report.Shown().address(SITE + url) == SITE + url) is shown


def test_withheld_addresses_are_counted_in_the_document(o):
    c = judged(o, site(page("/u?mail=jane%40example.com", extract={"titles": []})))
    assert c["result"]["withheld"] >= 1 and "look like personal data and are withheld" in document(o, c)
    kept = str(list(o.svc.log.iter_records())) + o.ok(annex(o, c["upload_id"]))["content"] + document(o, c)
    assert "jane" not in kept


@pytest.mark.parametrize("cell", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\uff1d1"])
def test_a_formula_in_a_cell_is_defused(cell):
    (data, n), = crawl_report.files([("r", cell)])
    assert n == 1 and list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))[1] == ["r", "'" + cell]


# ------------------------------------------------------------------------------------------------ who, and for how long

def test_only_andre_gets_an_annex_and_only_the_clients_own(o):
    uid = judged(o, site())["upload_id"]
    assert annex(o, uid, andre=False).status_code == 403
    o.refused(annex(o, uid, tid="globex"), 404, "CRAWL_NOT_FOUND")
    o.ports.compliance.refuse.add("fc-acme")
    o.refused(annex(o, uid), 409, "COMPLIANCE_NOT_ACTIVATED")


@pytest.mark.parametrize("switch", ["capability:reports", "capability:checks", "tenant:acme"])
def test_the_switches_stop_the_annex(o, switch):
    uid = judged(o, site())["upload_id"]
    o.ok(o.switch(switch))
    assert annex(o, uid).status_code == 403


def test_a_second_crawl_replaces_the_first_and_other_checks_stand_beside_it(o):
    first, second = judged(o, site()), judged(o, site())
    o.refused(report(o, [first["check_id"]]), 409, "CHECK_SUPERSEDED")
    other = o.ok(run(o, "redirects", SAMPLES["redirects"]()), 201)["check_id"]
    both = o.ok(report(o, [second["check_id"], other]), 201)["content"]
    assert "## The whole website" in both and "## Redirects and broken addresses" in both
    alone = o.ok(report(o, [other]), 201)["content"]
    assert "The whole website" in alone[alone.index("This is not a clean result"):]


def test_the_check_and_its_annex_survive_a_restart(o):
    c = judged(o, site())
    again = o.restart()
    assert again.ok(again.get(f"/tenants/acme/checks/{c['check_id']}"))["result"] == c["result"]
    assert again.ok(annex(again, c["upload_id"]))["sha256"] == c["result"]["annex"][0]["sha256"]
    again.svc.close()


def test_a_changed_file_is_not_given_out_and_an_old_one_is_gone(o):
    c = judged(o, site())
    path = o.svc.annexes.root / c["upload_id"] / "001.csv.gz"
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    for changed in (gzip.compress(b"another text"), b"no gzip", path.read_bytes()[:-20], gzip.compress(b"x" * 10 ** 6)):
        path.write_bytes(changed)
        o.refused(annex(o, c["upload_id"]), 409, "ANNEX_CHANGED")
    o.clock.advance(days=annex_store.KEEP_DAYS, seconds=1)
    o.refused(annex(o, c["upload_id"]), 404, "ANNEX_NOT_FOUND")
    assert not path.exists()


def test_the_files_are_stored_compressed(o):
    c = judged(o, site(*(page(f"/p{n}", extract={"titles": []}) for n in range(200))))
    told = c["result"]["annex"][0]
    stored = (o.svc.annexes.root / c["upload_id"] / "001.csv.gz").read_bytes()
    assert len(stored) == o.svc.annexes.size(c["upload_id"]) < told["bytes"] / 4
    assert gzip.decompress(stored).decode() == o.ok(annex(o, c["upload_id"]))["content"]


def test_a_small_file_that_unpacks_into_a_huge_one_is_stopped_early(tmp_path):
    store = annex_store.AnnexStore(str(tmp_path))
    told = annex_store.write(store.root / "x", [(b"rows", 1)])[0]
    (store.root / "x" / "001.csv.gz").write_bytes(gzip.compress(b"0" * 50_000_000))
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="changed"):
            store.read("x", told)
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def test_a_client_over_its_share_loses_its_oldest_files_and_never_the_newest(o, monkeypatch):
    first, second = (judged(o, site())["upload_id"] for _ in range(2))
    one = o.svc.annexes.size(first)
    monkeypatch.setattr(annex_store, "CLIENT_MAX", 2 * one + one // 2)
    third = judged(o, site())["upload_id"]
    assert sorted(os.listdir(o.svc.annexes.root)) == sorted([second, third])
    o.refused(annex(o, first), 404, "ANNEX_NOT_FOUND")
    monkeypatch.setattr(annex_store, "CLIENT_MAX", 1)
    assert o.ok(annex(o, third)) and os.listdir(o.svc.annexes.root) == [third]
    o.ok(o.get(f"/tenants/acme/checks/{o.svc.crawls[first]['received']['check_id']}"))       # the record stays


def test_one_clients_files_do_not_count_for_another(o, monkeypatch):
    mine = judged(o, site())["upload_id"]
    monkeypatch.setattr(annex_store, "CLIENT_MAX", 1)
    o.svc.crawls["seo-crl-other"] = o.svc.crawls[mine] | {"upload_id": "seo-crl-other", "tenant_id": "globex"}
    (o.svc.annexes.root / "seo-crl-other").mkdir()
    o.ok(annex(o, mine))
    assert sorted(os.listdir(o.svc.annexes.root)) == sorted([mine, "seo-crl-other"])


def test_files_without_a_record_go_at_the_next_start(o):
    stray = o.svc.annexes.root / "seo-crl-stray"
    stray.mkdir(parents=True)
    (stray / "001.csv.gz").write_text("x")
    kept = judged(o, site())["upload_id"]
    again = o.restart()
    assert sorted(os.listdir(again.svc.annexes.root)) == [kept]
    again.svc.close()


# ------------------------------------------------------------------------------------------------ record first

def failed(h, uid: str) -> None:
    assert not (h.svc.annexes.root / uid).exists() and not h.svc.checks and not h.svc.crawl_pieces


def test_an_annex_whose_record_fails_is_removed(o):
    uid = sent(o, site())
    o.ledger.fail = True
    assert finish(o, uid).status_code == 503
    failed(o, uid)


def test_a_disk_that_fills_while_the_annex_is_written_leaves_none(o, monkeypatch):
    here(monkeypatch)
    uid = sent(o, site())
    real = os.fsync

    def full(_fd):
        monkeypatch.setattr(annex_store.os, "fsync", real)
        raise OSError(28, "no space left")
    monkeypatch.setattr(annex_store.os, "fsync", full)
    o.refused(finish(o, uid), 503, "STORE_UNAVAILABLE")
    failed(o, uid)


def test_the_ledger_holds_the_hash_of_every_file_and_of_the_result(o):
    c = judged(o, site())
    told = o.ledger.of_type("crawl_received")[-1]["_payload"]
    assert told["result_sha256"] == c["result_sha256"] and told["annex"] == c["result"]["annex"]


def test_a_business_record_changed_meanwhile_records_nothing(o, monkeypatch):
    uid, real = sent(o, site()), o.ports.compliance.activation

    def edited(client):
        monkeypatch.setattr(o.ports.compliance, "activation", real)
        o.svc.update_entity_field("ent-acme", {
            "request_id": rid(), "field": "name", "value": "New Name", "source": "client_statement",
            "provenance": "Synthetic", "authority": "first_party", "expected_version": 1})
        return real(client)
    monkeypatch.setattr(o.ports.compliance, "activation", edited)
    o.refused(finish(o, uid), 409, "ENTITY_VERSION_STALE")
    failed(o, uid)


def test_a_record_without_what_the_judges_read_refuses_the_crawl(o):
    bad = site()
    del bad[1]["extract"]["headings"]
    o.refused(upload(o, bad), 409, "CRAWL_RECORD_INVALID")
    assert o.ok(o.get("/tenants/acme/crawls"))[-1]["reason"] == "CRAWL_RECORD_INVALID"


def test_the_daily_number_of_other_checks_is_not_used_up_by_crawls(o, monkeypatch):
    monkeypatch.setattr("svc_checks.PER_DAY", 1)
    judged(o, site())
    o.ok(run(o, "redirects", SAMPLES["redirects"]()), 201)
    assert open_crawl(o, summary(site())).status_code == 201
