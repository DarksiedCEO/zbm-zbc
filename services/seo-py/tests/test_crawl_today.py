"""Today's rules over a whole crawl: each fault, what must stay silent, and what may never read as clean."""

from __future__ import annotations

import pytest

import crawl_records as cr
import crawl_rules
import crawl_today
from crawl_records import CLEAN, LINKS, SITE, SUMMARY
from crawl_rules import State

MORE = {"redirect_chain": [], "redirect_loop": False, "found_by": "link", "wire_bytes": 9_000}


def page(path: str, x: dict | None = None, **over) -> dict:
    return cr.page(path, 77, x=x) | MORE | over


def answer(path: str, status: int | None, **over) -> dict:
    return cr.answer(path, status) | MORE | over


def robots(text: str | None = "User-agent: *\nDisallow: /admin/\n", **over) -> dict:
    return {"origin": SITE, "host": SITE.split("//")[1], "url": SITE + "/robots.txt", "status": 200, "state": "READ",
            "text": text, "text_truncated": False} | over


def judge(*pages: dict, robots_txt: tuple = (robots(),), links: tuple = (), **summary) -> crawl_rules.Result:
    clean = [p | MORE for p in CLEAN]
    return crawl_today.judge([*clean, *pages], [*LINKS, *links], robots_txt, SUMMARY | summary)


def found(result: crawl_rules.Result) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in result.findings:
        out.setdefault(f.rule, []).append(f.url.removeprefix(SITE))
    return out


def row(result: crawl_rules.Result, rule: str) -> crawl_rules.Looked:
    return next(x for x in result.looked if x.rule == rule)


def test_a_clean_site_has_no_finding_and_every_rule_says_so():
    r = judge()
    assert found(r) == {} and not r.not_judged
    assert [x.rule for x in r.looked] == list(crawl_today.RULES)
    assert {x.state for x in r.looked} == {State.NONE_FOUND}


def sitemap(path: str = "/sitemap.xml", status: int = 200, well_formed: bool = True, **over) -> dict:
    return answer(path, status, kind="SITEMAP", sitemap={"well_formed": well_formed, "error": "mismatched tag"}, **over)


PRODUCT = {"valid_json": True, "nodes": [{"types": ["Product"], "issues": [
    {"code": "REQUIRED_MISSING", "level": "error", "type": "Product", "property": "name"}]}]}
FAULTS = {
    "server_error": answer("/x", 503),
    "redirect_chain": answer("/x", 301, to="/lamp-2", redirect_chain=[SITE + "/y", SITE + "/lamp-2"]),
    "sitemap_unreadable": sitemap("/x", well_formed=False),
    "sitemap_bad_url": answer("/x", 404, in_sitemap=True),
    "sitemap_noindex": page("/x", {"index_blockers": ["NOINDEX_META"]}),
    "title_missing": page("/x", {"title": "", "titles": [" "]}),
    "h1_missing": page("/x", {"headings": [{"level": 1, "text": "", "alt": ""},
                                           {"level": 2, "text": "Two", "alt": ""}]}),
    "description_missing": page("/x", {"descriptions": [""]}),
    "huge_page": page("/x", wire_bytes=2_000_001),
    "schema_unparsable": page("/x", {"jsonld": [{"valid_json": False, "nodes": []}]}),
    "schema_no_name": page("/x", {"jsonld": [PRODUCT]}),
}


@pytest.mark.parametrize("rule", FAULTS)
def test_each_fault_is_found_once_and_by_its_own_rule_only(rule):
    assert found(judge(FAULTS[rule])) == {rule: ["/x"]}


def test_a_page_too_large_for_the_crawler_is_a_finding_not_a_gap():
    r = judge(answer("/x", None, state="FAILED", reason="TOO_LARGE"))
    assert found(r) == {"huge_page": ["/x"]} and row(r, "server_error").not_judged == 0


@pytest.mark.parametrize("silent", [
    answer("/x", 404), answer("/x", 301, to="/lamp-2", redirect_chain=[SITE + "/lamp-2"]),
    answer("/x", 301, to="/x", redirect_chain=[SITE + "/y", SITE + "/x"], redirect_loop=True),
    answer("/x", 301, to="/lamp-2", redirect_chain=[SITE + "/y", SITE + "/lamp-2"], found_by="redirect"),
    page("/x", {"index_blockers": ["NOINDEX_META"], "descriptions": []}, in_sitemap=False),
    page("/x", {"headings": [{"level": 1, "text": "", "alt": "Harbor Lamp logo"}]}),
    page("/x", {"titles": ["Page not found"], "title": "", "descriptions": []}, soft_404=True, in_sitemap=False),
    page("/x", {"jsonld": [{"valid_json": True, "nodes": [{"types": ["Offer"], "issues": [
        {"code": "REQUIRED_MISSING", "level": "error", "type": "WebSite", "property": "name"}]}]}]}),
    page("/x", wire_bytes=2_000_000)])
def test_what_is_no_fault_of_these_rules_stays_silent(silent):
    assert found(judge(silent)) == {}


# ------------------------------------------------------------------------------------------------ robots.txt

def test_robots_rules_are_judged_for_the_search_engine_not_for_us():
    ours = robots("User-agent: ZBM-SEO-Audit\nDisallow: /\n")
    assert found(judge(robots_txt=(ours,))) == {}
    theirs = robots("User-agent: Googlebot\nDisallow: /lamp-3\nUser-agent: Bingbot\nDisallow: /\n")
    r = judge(robots_txt=(theirs,))
    assert found(r) == {"robots_blocks_search": ["/"], "robots_blocks_listed": ["/lamp-3"]}
    assert next(f for f in r.findings if f.rule == "robots_blocks_search").proof == ("Bingbot",)


def test_the_robots_txt_of_a_site_that_is_only_linked_to_says_nothing_about_ours():
    other = robots(None, state="REFUSED", status=503, origin="http://other.test", host="other.test",
                   url="http://other.test/robots.txt")
    r = judge(robots_txt=(robots(), other))
    assert found(r) == {} and not r.not_judged


def test_a_dead_sitemap_counts_only_when_robots_names_it():
    dead = sitemap("/old.xml", 404)
    assert found(judge(dead)) == {}
    named = robots(f"User-agent: *\nDisallow:\nSitemap: {SITE}/old.xml\n")
    assert found(judge(dead, robots_txt=(named,))) == {"robots_sitemap_dead": ["/old.xml"]}


def test_the_last_reading_of_robots_counts():
    shut = robots("User-agent: *\nDisallow: /\n")
    assert found(judge(robots_txt=(shut, robots()))) == {}


@pytest.mark.parametrize(("record", "states"), [
    (robots(None, state="REFUSED", status=503), (State.FOUND, State.NOT_JUDGED)),
    (robots(None, state="TIMEOUT", status=None), (State.NOT_JUDGED, State.NOT_JUDGED)),
    (robots(None, state="REFUSED", status=429), (State.NOT_JUDGED, State.NOT_JUDGED)),
    (robots(text_truncated=True), (State.NONE_FOUND, State.NOT_JUDGED)),
    (robots(None, state="ABSENT", status=404), (State.NONE_FOUND, State.NONE_FOUND)),
    (None, (State.NOT_JUDGED, State.NOT_JUDGED))])
def test_a_robots_txt_that_was_not_read_in_full_proves_nothing(record, states):
    r = judge(sitemap(), robots_txt=(record,) if record else ())
    assert (row(r, "robots_unreachable").state, row(r, "robots_blocks_listed").state) == states
    assert row(r, "robots_blocks_search").state == states[1]


# ----------------------------------------------------------------------------------------------- never clean by silence

@pytest.mark.parametrize("gap", [answer("/x", None, state="FAILED", reason="TIMEOUT"),
                                 answer("/x", None, state="QUEUED"), answer("/x", 503), answer("/x", 403)])
def test_a_page_that_was_not_read_keeps_every_page_rule_from_a_clean_answer(gap):
    r = judge(gap)
    for rule in ("title_missing", "h1_missing", "description_missing", "sitemap_noindex", "schema_unparsable"):
        assert (row(r, rule).state, row(r, rule).not_judged) == (State.PARTLY, 1), rule


def test_an_unfinished_crawl_has_no_clean_answer_but_keeps_what_it_saw():
    r = judge(FAULTS["title_missing"], complete=False)
    assert found(r) == {"title_missing": ["/x"]}
    clean = {x.rule for x in r.looked if x.state == State.NONE_FOUND}
    assert clean == {"robots_unreachable", "robots_blocks_search"}          # one file answers those


def test_an_empty_shell_whose_scripts_were_not_run_is_not_judged():
    shell = page("/x", {"titles": [], "headings": [], "descriptions": [], "scripts": 3, "blocks": []}, render="NOT_RUN")
    r = judge(shell)
    assert found(r) == {} and row(r, "title_missing").state == row(r, "h1_missing").state == State.PARTLY
    full = page("/x", {"titles": [], "scripts": 3}, render="NOT_RUN")
    assert found(judge(full)) == {"title_missing": ["/x"]}


def test_what_a_script_adds_counts():
    shell = page("/x", {"titles": []}, render="NEEDED_OK", rendered_extract=page("/x")["extract"])
    assert found(judge(shell)) == {}


def test_a_packed_page_of_unknown_size_and_an_unanswered_sitemap_are_not_judged():
    r = judge(page("/x", wire_bytes=150_000, headers={"content-encoding": "gzip"}), sitemap(status=500))
    assert (row(r, "huge_page").state, row(r, "huge_page").not_judged) == (State.PARTLY, 1)
    assert row(r, "sitemap_unreadable").state == State.NOT_JUDGED


def test_a_page_in_the_sitemap_that_refuses_us_is_not_called_bad():
    r = judge(answer("/x", 403, in_sitemap=True))
    assert "sitemap_bad_url" not in found(r) and row(r, "sitemap_bad_url").not_judged == 1


# ----------------------------------------------------------------------------------------- beside the rules package

def test_the_two_judges_never_share_a_rule():
    assert not crawl_today.RULES.keys() & crawl_rules.RULES.keys()
    assert all(title and do.endswith(".") for title, do in crawl_today.RULES.values())


def test_nothing_is_shortened_here():
    pages = [page(f"/p{n}", {"titles": []}) for n in range(120)]
    links = tuple(cr.link(f"/lamp-{2 + n % 7}?n={n}", "/x") for n in range(60))
    r = judge(*pages, answer("/x", 500), links=links)
    assert len(found(r)["title_missing"]) == row(r, "title_missing").found == 120
    assert row(r, "title_missing").not_listed == 0
    assert len(next(f for f in r.findings if f.rule == "server_error").pages) == 60
