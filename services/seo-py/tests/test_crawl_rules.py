"""crawl_rules: each rule finds its fault, stays silent on the look-alike, and says when it could not judge."""

from __future__ import annotations

import ast
import copy
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from crawl_records import (
    CLEAN, HOME, LINKS, OPEN, OWN, SITE, SUMMARY, answer, block, crawl, found, link, page, prose, robots,
)

import crawl_rules
from crawl_rules import (
    FINDINGS_MAX, OVERLAPS, PAGES_MAX, READS, RULES, Client, Place, RecordError, State, judge,
)
from crawl_rules.contact import called_number, tel_fault
from crawl_rules.index import code_fault
from crawl_rules.reads import OPTIONAL
from crawl_rules.site import Desk, Site
from crawl_rules.structured import amount

SRC = Path(crawl_rules.__file__).parent


def state(result: crawl_rules.Result, rule: str) -> State:
    return next(row.state for row in result.looked if row.rule == rule)


def reasons(result: crawl_rules.Result, rule: str) -> list[str]:
    return [n.reason for n in result.not_judged if n.rule == rule]


def test_a_clean_complete_crawl_finds_nothing_and_says_so() -> None:
    result = crawl()
    assert found(result) == {} and [r.rule for r in result.looked] == list(RULES)
    # what is made only for Google stays unseen on any site, and the report says so
    assert {r.rule for r in result.looked if r.state != State.NONE_FOUND} == {"bot_content_differs"}
    assert [(n.rule, n.count) for n in result.not_judged] == [("bot_content_differs", 1)]
    assert "only for Google" in result.not_judged[0].reason and state(result, "bot_content_differs") == State.PARTLY


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_site_that_refuses_the_crawler_is_never_none_found(status: int) -> None:
    result = judge([answer("/", status, depth=0), answer("/a", status)], [], SUMMARY, OWN, robots=OPEN)
    assert found(result) == {} and reasons(result, "title_missing") == ["the site refused our crawler"]
    assert {r.rule for r in result.looked if r.state == State.NONE_FOUND} <= {"server_error", "robots_sitemap_dead"}
    one = crawl(answer("/members", status))
    assert state(one, "title_missing") == State.PARTLY and state(crawl(answer("/old", 410)), "title_missing") == State.NONE_FOUND


def test_a_site_of_which_no_page_was_read_is_not_judged() -> None:
    shut = answer("/", 0, state="SKIPPED", reason="ROBOTS", status=None, depth=0)
    result = judge([shut], [], SUMMARY, OWN, robots=[robots("User-agent: *\nDisallow: /\n")])
    assert {r.state for r in result.looked if not r.judged} == {State.NOT_JUDGED}
    assert "no page could be read" in reasons(result, "title_missing")


def test_an_unfinished_crawl_is_never_none_found() -> None:
    result = crawl(complete=False)
    assert {r.state for r in result.looked} == {State.PARTLY, State.NOT_JUDGED}
    assert "the crawl was stopped before the end" in reasons(result, "title_multiple")


def test_a_page_that_did_not_answer_keeps_a_rule_from_none_found() -> None:
    silent = page("/lamp-9", 9, state="FAILED", reason="TIMEOUT", status=None, extract=None)
    assert state(crawl(silent, linked=False), "title_multiple") == State.PARTLY
    forbidden = silent | {"state": "SKIPPED", "reason": "ROBOTS"}
    assert state(crawl(forbidden, linked=False), "title_multiple") == State.NONE_FOUND


# --- reaching the business --------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("href", "label", "fault"), [
    ("tel:", "Call us", True), ("tel:call-now", "Call us", True), ("tel:+1213555012", "(213) 555-0123", True),
    ("tel:+12135550199", "Call (213) 555-0123", True), ("tel:5550123", "555-0123", True), ("tel:+4420", "London", True),
    ("tel:+12135550123", "Call (213) 555-0123", False), ("tel:213.555.0123", "213-555-0123", False),
    ("tel:+1-213-555-0123;ext=12", "(213) 555-0123 ext. 12", False), ("tel:2135550123,12", "(213) 555-0123", False),
    ("tel:+18005550144", "(213) 555-0123", False), ("tel:18003569377", "1-800-FLOWERS", False),
    ("tel:1-800-FLOWERS", "1-800-FLOWERS", False), ("tel:911", "911", False), ("tel:+442079460000", "020 7946 0000", False),
    ("tel:+12135550123", "Call us", False)])
def test_tap_to_call(href: str, label: str, fault: bool) -> None:
    result = crawl(page("/x", 20, x={"tel": [{"href": href, "number": "", "text": label, "place": "content"}]}))
    assert found(result) == ({"tel_dead": [("/x",)]} if fault else {})


def test_one_wrong_number_in_every_footer_is_one_finding() -> None:
    tel = [{"href": "tel:", "number": "", "text": "Call", "place": "footer"}]
    result = crawl(*(page(f"/x{i}", 20 + i, x={"tel": tel}) for i in range(30)))
    (one,) = result.findings
    assert (one.rule, len(one.pages), one.more) == ("tel_dead", PAGES_MAX, 29 - PAGES_MAX)
    assert called_number("tel:+1 (213) 555-0123 x4") == "+12135550123" and not tel_fault("tel:988", "988", set())


def form(action: str, kind: str = "http", check: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"action": action, "action_kind": kind, "method": "POST", "fields": [{"name": "m", "type": "text"}], "password": False,
            "check": check or {"state": "NOT_CHECKED", "why": "POST"}}


@pytest.mark.parametrize(("f", "scripts", "expected"), [
    (form("https://forms.example.com/x"), 0, "FOUND"), (form("http://yourdomain.com/send"), 0, "FOUND"),
    (form(SITE + "/s", check={"state": "CHECKED", "status": 404}), 0, "FOUND"),
    (form("javascript:void(0)", "javascript"), 0, "FOUND"), (form("javascript:void(0)", "javascript"), 3, "NOT_JUDGED"),
    (form(SITE + "/s"), 0, "NOT_JUDGED"), (form(SITE + "/x", "same_page"), 0, "NOT_JUDGED"),
    (form(SITE + "/s", check={"state": "CHECKED", "status": 200}), 0, "NONE_FOUND"),
    (form("https://forms.host.test/x"), 0, "NOT_JUDGED")])
def test_forms(f: dict[str, Any], scripts: int, expected: str) -> None:
    result = crawl(page("/x", 20, x={"forms": [f], "scripts": scripts}))
    assert state(result, "form_dead") == expected and set(found(result)) <= {"form_dead"}


@pytest.mark.parametrize(("fields", "buttons", "off", "scripts", "dead"), [
    (["text", "tel"], 0, 0, 0, True), (["textarea"], 0, 0, 0, True), (["text", "text"], 1, 1, 0, True), (["text"], 1, 1, 0, True),
    (["search"], 0, 0, 0, False), (["text", "tel"], 1, 0, 0, False), (["text", "tel"], 2, 1, 0, False),
    (["text", "tel"], 0, 0, 2, False), ([], 0, 0, 0, False), (["text", "tel"], None, None, 0, False)])
def test_a_form_without_a_button_that_sends_it(fields: list[str], buttons: int | None, off: int | None, scripts: int,
                                               dead: bool) -> None:
    f = form(SITE + "/x", "same_page") | {"fields": [{"name": str(i), "type": t} for i, t in enumerate(fields)]}
    if buttons is not None:
        f |= {"submit_buttons": buttons, "submit_buttons_disabled": off}
    result = crawl(page("/x", 20, x={"forms": [f], "scripts": scripts}))
    assert ("form_dead" in found(result)) is dead


@pytest.mark.parametrize(("handler", "scripts", "expected"), [
    ("return false", 0, "FOUND"), (" return false; ", 0, "FOUND"), ("return false", 2, "NOT_JUDGED"),
    ("send(this); return false", 0, "NOT_JUDGED"), ("", 0, "NOT_JUDGED"), (None, 0, "NOT_JUDGED"),
])
def test_a_form_that_its_own_page_stops(handler: str | None, scripts: int, expected: str) -> None:
    f = form(SITE + "/send") | {"onsubmit": handler, "submit_buttons": 1, "submit_buttons_disabled": 0}
    assert state(crawl(page("/x", 20, x={"forms": [f], "scripts": scripts})), "form_dead") == State(expected)


def test_files_that_the_record_had_no_room_for() -> None:
    many = page("/x", 20, x={"assets": [SITE + "/a.css"], "assets_total": 6000})
    result = crawl(many, answer("/a.css", 200, kind="CHECK"))
    assert state(result, "broken_asset") == State.PARTLY
    assert reasons(result, "broken_asset") == ["the page names more files than were kept"] == reasons(result, "robots_blocks_asset")


def test_a_picture_kept_from_crawlers_is_no_file_the_page_works_with() -> None:
    uses = {"assets": [SITE + "/files/wall.JPG", SITE + "/files/a.css"]}
    shut = robots("User-agent: *\nDisallow: /files\n")
    kept = [answer(u, 0, kind="CHECK", state="SKIPPED", reason="ROBOTS", status=None) for u in uses["assets"]]
    assert found(crawl(page("/x", 20, x=uses), *kept, rules=(shut,))) == {"robots_blocks_asset": [("/files/a.css", "/x")]}


def with_nap(n: int, texts: list[str], place: str = "content", **nap: list[tuple[str, str]]) -> dict[str, Any]:
    entries = {k: [{"value": v, "source": s, "place": place} for v, s in nap.get(k, [])] for k in ("phones", "addresses", "names")}
    head = f"Lamp number {n}"
    return page(f"/x{n}", n, x={"nap": entries, "blocks": [block(head, "heading"), block(prose(n)),
                                                             *(block(t, place=place) for t in texts)]})


def test_another_phone_address_or_name_as_the_own_one() -> None:
    phone = with_nap(20, ["Call us on (213) 555-0177."], phones=[("(213) 555-0177", "text")])
    street = with_nap(21, ["Harbor Lamp Company", "99 Mill Road, Port Dunwick, CA 00041"],
                      addresses=[("99 Mill Road, Port Dunwick, CA 00041", "text")])
    name = with_nap(22, ["Harbor Candle Works", "12 Ferry St., Port Dunwick, CA 00041"],
                    addresses=[("12 Ferry St., Port Dunwick, CA 00041", "text")], names=[("Harbor Candle Works", "beside_address")])
    assert found(crawl(phone, street, name)) == {"nap_mismatch": [("/x20",), ("/x21",), ("/x22",)]}


def test_the_own_details_written_another_way_are_no_fault() -> None:
    same = with_nap(20, ["Visit us", "12 Ferry St, Port Dunwick, California 00041", "213.555.0123"],
                    phones=[("213.555.0123", "text")], addresses=[("12 Ferry St, Port Dunwick, California 00041", "text")],
                    names=[("Visit us", "beside_address"), ("Harbor Lamp Company, LLC", "beside_address")])
    assert found(crawl(same)) == {}


def test_a_supplier_named_in_an_article_is_not_judged() -> None:
    supplier = with_nap(20, ["Our glass comes from a mill that answers on (310) 555-0188 most days."],
                        phones=[("(310) 555-0188", "text")])
    result = crawl(supplier)
    assert found(result) == {} and reasons(result, "nap_mismatch") == ["another phone stands in the text, perhaps of another business"]


def test_another_name_where_the_other_pages_have_the_own_one() -> None:
    def footer(n: int, name: str) -> dict[str, Any]:
        address = "12 Ferry Street, Port Dunwick, CA 00041"
        return with_nap(n, [f"{name}, {address}"], "footer", addresses=[(address, "text")], names=[(name, "beside_address")])
    own = [footer(n, "Harbor Lamp Company") for n in range(20, 34)]
    assert found(crawl(*own, footer(40, "Dunwick Light Center"))) == {"nap_mismatch": [("/x40",)]}
    assert found(crawl(*own, footer(40, "Visit our shop"), footer(41, "Our Port Dunwick location"))) == {}
    assert found(crawl(footer(40, "Free parking behind the house"))) == {}  # nothing to compare with


def test_a_number_said_to_be_of_another_firm_is_not_the_own_one_because_the_footer_is_near() -> None:
    lab = with_nap(20, ["The glass works at Dunwick has its own number: (310) 555-0188."], phones=[("(310) 555-0188", "text")])
    lab["extract"]["blocks"] += [block("Visit us", place="footer"), block("Harbor Lamp Company, 12 Ferry Street", place="footer")]
    assert found(crawl(lab)) == {}
    card = with_nap(21, ["Harbor Lamp Company", "(310) 555-0188"], phones=[("(310) 555-0188", "text")])
    assert found(crawl(card)) == {"nap_mismatch": [("/x21",)]}


def test_a_fax_number_is_no_other_phone() -> None:
    def lines(n: int, *texts: str) -> dict[str, Any]:
        return with_nap(n, ["Call us on (213) 555-0123.", *texts], phones=[("(213) 555-0124", "text")])
    fine = [lines(20, "Fax: (213) 555-0124"), lines(21, "Fax", "(213) 555-0124"), lines(22, "Our fax number is (213) 555-0124")]
    assert found(crawl(*fine)) == {}
    both = lines(23, "Fax: (213) 555-0124", "Or ring us at (213) 555-0124.")
    assert found(crawl(both)) == {"nap_mismatch": [("/x23",)]}


def test_what_the_client_did_not_give_is_not_judged() -> None:
    wrong = with_nap(20, ["Call us on (213) 555-0177."], phones=[("(213) 555-0177", "text")])
    assert state(crawl(wrong, client=Client()), "nap_mismatch") == State.NOT_JUDGED


# --- addresses --------------------------------------------------------------------------------------------------------

def test_links_to_pages_that_are_gone() -> None:
    result = crawl(answer("/old", 404), answer("/moved", 301, to="/old"), links=(
        link("/", "/old", 404), link("/lamp-2", "/old", 404), link("/lamp-3", "/moved", 301), link("/", "/wall", 403),
        link("/", "http://other.test/gone", 410, internal=False), link("/", "http://other.test/deny", 429, internal=False)))
    assert found(result) == {"broken_link": [("/old", "/", "/lamp-2"), ("/moved", "/lamp-3")],
                             "broken_external_link": [("http://other.test/gone", "/")]}
    assert reasons(result, "broken_link") == reasons(result, "broken_external_link") == ["the address gave no clear answer"]


def test_links_that_were_not_asked_are_not_judged() -> None:
    result = crawl(links=(link("/", "http://other.test/a", None, "NOT_CHECKED", internal=False),))
    assert state(result, "broken_external_link") == State.NOT_JUDGED


def test_a_circle_is_one_finding_whatever_leads_into_it() -> None:
    steps = [answer("/a", 301, to="/b"), answer("/b", 302, to="/c"), answer("/c", 301, to="/b"), answer("/fine", 301, to="/lamp-2")]
    result = crawl(*steps, links=(link("/lamp-4", "/a", 301), link("/lamp-5", "/c", 301)))
    assert found(result) == {"redirect_loop": [("/a", "/lamp-4", "/lamp-5")]}
    cookie = [s | {"headers": {"set-cookie": "seen=1"}} for s in steps]
    assert state(crawl(*cookie), "redirect_loop") == State.PARTLY


def test_files_that_are_gone_or_forbidden() -> None:
    uses = {"assets": [SITE + "/a.css", SITE + "/b.js", SITE + "/cart/c.js", "http://cdn.test/d.js"],
            "images": [{"url": SITE + "/e.png", "alt": ""}, {"url": SITE + "/f.png", "alt": ""}]}
    skipped = {"state": "SKIPPED", "reason": "ROBOTS"}
    files = [answer("/a.css", 404, kind="CHECK"), answer("/b.js", 0, kind="CHECK", **skipped),
             answer("/cart/c.js", 0, kind="CHECK", **skipped), answer("http://cdn.test/d.js", 0, kind="CHECK", **skipped),
             answer("/e.png", 403, kind="CHECK"), answer("/f.png", 200, kind="CHECK")]
    result = crawl(page("/x", 20, x=uses), page("/y", 21, x=uses), *files, rules=())
    assert found(result) == {"broken_asset": [("/a.css", "/x", "/y")], "robots_blocks_asset": [("/b.js", "/x", "/y")]}
    assert state(crawl(page("/x", 20, x=uses)), "broken_asset") == State.NOT_JUDGED


def test_files_that_googlebot_may_not_read() -> None:
    use = page("/x", 20, x={"assets": [SITE + "/js/a.js", SITE + "/css/b.css"]})
    files = [answer("/js/a.js", 200, kind="CHECK"), answer("/css/b.css", 0, kind="CHECK", state="SKIPPED", reason="ROBOTS")]
    told = robots("User-agent: Googlebot\nDisallow: /js/\n\nUser-agent: *\nDisallow: /css/\n")
    result = crawl(use, *files, rules=(told,))
    assert found(result) == {"robots_blocks_asset": [("/js/a.js", "/x")]} and "/js/" in result.findings[0].proof[0]


def test_a_page_nobody_links_to() -> None:
    lonely = page("/lonely", 20)
    assert found(crawl(lonely, linked=False)) == {"orphan_page": [("/lonely",)]}
    assert found(crawl(lonely, answer("/was", 301, to="/lonely"), links=(link("/", "/was", 301),), linked=False)) == {}
    for doubt in ({"complete": False}, {}):
        scripted = page("/x", 21, x={"scripts": 2}, render="NOT_RUN" if not doubt else "NOT_NEEDED")
        result = crawl(lonely, scripted, links=(link("/", "/x"),), linked=False, **doubt)
        assert "orphan_page" not in found(result) and "/lonely" in str(result.not_judged)
    phone = page("/x", 23, x={"links_total": 3, "mailto_count": 1, "links_other": 1, "tel": [
        {"href": "tel:+12135550123", "number": "", "text": "", "place": "footer"}]})
    assert found(crawl(lonely, phone, links=(link("/", "/x"),), linked=False)) == {"orphan_page": [("/lonely",)]}
    cut = page("/x", 23, x={"links_total": 9})
    assert found(crawl(lonely, cut, links=(link("/", "/x"),), linked=False)) == {}
    left_out = page("/advert", 22, x={"index_blockers": ["NOINDEX_META"]}, in_sitemap=False)
    assert found(crawl(left_out, linked=False)) == {}


def test_slow_answers() -> None:
    assert found(crawl(page("/x", 20, ttfb_ms=2400), page("/y", 21, ttfb_ms=900))) == {"slow_page": [("/x",)]}
    all_slow = judge([p | {"ttfb_ms": 3000} for p in CLEAN], LINKS, SUMMARY, OWN, robots=OPEN)
    assert [(f.rule, f.url) for f in all_slow.findings] == [("slow_page", SITE + "/")]
    assert state(crawl(page("/x", 20, outcome="CARRIED", ttfb_ms=2400)), "slow_page") == State.PARTLY


def test_the_second_look() -> None:
    def look(state: str, **more: Any) -> dict[str, Any]:
        return {"state": state, "signals": [], "status": 200} | more
    other = look("DIFFERENT", signals=[{"signal": "status", "bot": 200, "human": 403}])
    assert found(crawl(page("/x", 20, second_look=other))) == {"bot_content_differs": [("/x",)]}
    many = crawl(*(page(f"/x{i}", 20 + i, second_look=other) for i in range(6)))
    assert [len(paths) for paths in found(many)["bot_content_differs"]] == [6]
    refused = [p | {"second_look": look("NOT_CHECKED", why="NO_CONSENT")} for p in CLEAN]
    assert state(judge(refused, LINKS, SUMMARY, OWN), "bot_content_differs") == State.NOT_JUDGED


def test_other_words_for_a_browser() -> None:
    def text(similarity: float, words: int = 90) -> dict[str, Any]:
        return {"state": "SAME", "signals": [], "status": 200, "main_text": {
            "differs": True, "basis": "LANDMARK", "words_crawler": words, "words_browser": 80, "similarity": similarity,
            "only_crawler": ["Cheap lamps"], "only_browser": []}}
    (one,) = crawl(page("/x", 20, second_look=text(0.2))).findings
    assert one.rule == "bot_content_differs" and "Cheap lamps" in one.proof[1]
    same = [page("/x", 20, second_look=text(0.95)), page("/y", 21, second_look=text(0.1, 20) | {"main_text": None})]
    assert found(crawl(*same)) == {}


# --- the server, the sitemap and robots.txt ---------------------------------------------------------------------------

def test_server_errors() -> None:
    down = answer("/down", 503)
    tired = answer("/tired", 503, state="FAILED", reason="HTTP_5XX")
    result = crawl(down, tired, links=(link("/lamp-2", "/down", 503),))
    assert found(result)["server_error"] == [("/down", "/lamp-2"), ("/tired",)]
    many = crawl(*(answer(f"/d{i}", 500) for i in range(12)))
    assert [len(p) for p in found(many)["server_error"]] == [12]
    silent = answer("/x", 0, state="FAILED", reason="TIMEOUT", status=None)
    assert state(crawl(silent), "server_error") == State.PARTLY


def test_redirects_in_a_row() -> None:
    steps = [answer("/a", 301, to="/b"), answer("/b", 302, to="/lamp-2"), answer("/one", 301, to="/lamp-3"),
             answer("/lost", 301, to="/on"), answer("/on", 301, to="/old"), answer("/old", 404)]
    assert found(crawl(*steps, links=(link("/", "/a", 301),))) == {"redirect_chain": [("/a", "/")]}
    host = "http://www.shop.test"
    setting = [a for i in range(2, 5) for a in (answer(f"{host}/lamp-{i}/", 301, to=f"/lamp-{i}/"),
                                                answer(f"/lamp-{i}/", 301, to=f"/lamp-{i}"))]
    ways = tuple(link("/", f"{host}/lamp-{i}/", 301) for i in range(2, 5))
    assert [len(p) for p in found(crawl(*setting, links=ways))["redirect_chain"]] == [3]
    named = [answer("/c1", 301, to="/c2"), answer("/c2", 301, to="/lamp-2")]
    assert found(crawl(*named)) == {}, "no link leads there, so no visitor takes the detour"
    assert set(found(crawl(*named, links=(link("/", "/c1", 301),)))) == {"redirect_chain"}
    assert set(found(crawl(named[0] | {"in_sitemap": True}, named[1]))) == {"sitemap_bad_url"}
    assert set(found(crawl(named[0] | {"depth": 0}, named[1]))) == {"redirect_chain"}, "the address the business gave us"
    circle = [answer("/p", 301, to="/q"), answer("/q", 301, to="/p")]
    assert set(found(crawl(*circle))) == {"redirect_loop"}
    assert state(crawl(answer("/a", 301, to="/nowhere")), "redirect_chain") == State.NOT_JUDGED


def test_links_without_end() -> None:
    read = [page(f"/dates/{i}", 50 + i, in_sitemap=False, depth=2 + i) for i in range(4)]
    left = [answer(f"/dates/{i}", 0, state="SKIPPED", reason="TRAP_PATTERN", status=None, depth=9) for i in range(9, 20)]
    result = crawl(*read, *left, answer("/deep", 0, state="SKIPPED", reason="DEPTH", status=None))
    assert found(result) == {"crawl_trap": [("/dates/0", "/")]} and "11 more left out" in result.findings[0].proof[0]


def test_large_pages() -> None:
    packed = {"content-encoding": "gzip"}
    result = crawl(page("/big", 20, wire_bytes=2_400_000), page("/fine", 21, wire_bytes=1_900_000),
                   page("/zipped", 22, wire_bytes=2_100_000, headers=packed), page("/small", 23, wire_bytes=90_000, headers=packed),
                   page("/unsure", 24, wire_bytes=300_000, headers=packed),
                   answer("/cut", 0, state="FAILED", reason="TOO_LARGE", status=200))
    assert found(result) == {"huge_page": [("/big",), ("/zipped",), ("/cut",)]}
    assert reasons(result, "huge_page") == ["the page came packed, and its full size was not kept"]
    known = crawl(page("/zipped", 20, wire_bytes=300_000, body_bytes=2_000_001, headers=packed),
                  page("/fine", 21, wire_bytes=300_000, body_bytes=2_000_000, headers=packed))
    assert found(known) == {"huge_page": [("/zipped",)]} and state(known, "huge_page") == State.FOUND
    assert not reasons(known, "huge_page") and "2.0 million bytes" in known.findings[0].proof[0]


def test_the_sitemap_lists_what_is_no_page() -> None:
    listed = {"in_sitemap": True}
    hidden = page("/hidden", 20, x={"index_blockers": ["NOINDEX_HEADER"]})
    result = crawl(hidden, answer("/gone", 410, **listed), answer("/was", 301, to="/lamp-2", **listed),
                   answer("/busy", 429, **listed), page("/advert", 21, x={"index_blockers": ["NOINDEX_META"]}, in_sitemap=False))
    assert found(result) == {"sitemap_noindex": [("/hidden",)], "sitemap_bad_url": [("/gone",), ("/was",)]}
    assert reasons(result, "sitemap_bad_url") == ["the address gave no clear answer"]
    www = [answer(f"http://www.shop.test/lamp-{i}", 301, to=f"/lamp-{i}", **listed) for i in range(2, 6)]
    assert [len(p) for p in found(crawl(*www))["sitemap_bad_url"]] == [4]


def sitemap(path: str, status: int = 200, *, well_formed: bool = True) -> dict[str, Any]:
    told = {"well_formed": well_formed, "error": None if well_formed else "not well-formed (line 3)", "type": "urlset"}
    return answer(path, status, kind="SITEMAP", sitemap=told if status == 200 else None)


def test_sitemap_files_and_what_robots_says_of_them() -> None:
    told = robots(f"User-agent: *\nDisallow: /cart\nSitemap: {SITE}/old.xml\nSitemap: {SITE}/new.xml\n")
    files = [sitemap("/old.xml", 404), sitemap("/new.xml"), sitemap("/more.xml", well_formed=False), sitemap("/slow.xml", 503)]
    result = crawl(*files, rules=(told,))
    assert found(result) == {"robots_sitemap_dead": [("/old.xml",)], "sitemap_unreadable": [("/more.xml",)]}
    assert reasons(result, "sitemap_unreadable") == ["the sitemap file gave no clear answer"]
    assert state(crawl(*files, rules=()), "robots_sitemap_dead") == State.NOT_JUDGED
    assert state(crawl(rules=(robots("", "ABSENT"),)), "robots_sitemap_dead") == State.NONE_FOUND
    assert state(crawl(rules=(robots("", "TIMEOUT"),)), "robots_sitemap_dead") == State.NOT_JUDGED


def test_pages_that_the_sitemap_offers_and_robots_forbids() -> None:
    shut = [answer(f"/team/{n}", 0, state="SKIPPED", reason="ROBOTS", status=None, in_sitemap=True) for n in "ab"]
    told = robots("User-agent: *\nDisallow: /team/\nAllow: /team/b\n")
    assert found(crawl(*shut, rules=(told,))) == {"robots_blocks_listed": [("/team/a",)]}
    assert found(crawl(*shut, rules=())) == {"robots_blocks_listed": [("/team/a",), ("/team/b",)]}
    both = robots("User-agent: *\nDisallow: /team/\n")
    assert found(crawl(*shut, rules=(both,))) == {"robots_blocks_listed": [("/team/a", "/team/b")]}
    ours = robots("User-agent: Googlebot\nDisallow:\n\nUser-agent: *\nDisallow: /team/\n")
    assert found(crawl(*shut, rules=(ours,))) == {}


# --- canonicals and languages -----------------------------------------------------------------------------------------

def test_canonicals() -> None:
    def names(*urls: str, **more: Any) -> dict[str, Any]:
        return {"canonicals": [SITE + u for u in urls]} | more
    elsewhere = {"index_blockers": ["CANONICAL_ELSEWHERE"]}
    result = crawl(  # a canonical may name an address that redirects to a live page: Google follows it
        page("/two", 20, x=names("/two", "/lamp-2")), page("/dead", 21, x=names("/old", **elsewhere)),
        page("/moved", 22, x=names("/was", **elsewhere)), page("/lost", 27, x=names("/away", **elsewhere)),
        page("/back", 28, x=names("/home", index_blockers=["NOINDEX_META"]), in_sitemap=False), answer("/home", 301, to="/back"),
        answer("/away", 301, to="/old"), page("/hid", 23, x=names("/lamp-2", index_blockers=["NOINDEX_META"]), in_sitemap=False),
        page("/fine", 24, x=names("/fine")), page("/variant", 25, x=names("/lamp-2", **elsewhere)),
        page("/both", 26, x=names("/old", index_blockers=["NOINDEX_META"]), in_sitemap=False), answer("/old", 404), answer("/was", 301, to="/lamp-3"))
    assert found(result) == {"canonical_multiple": [("/two",)], "canonical_target_bad": [("/dead", "/both"), ("/lost",)],
                             "canonical_noindex_conflict": [("/hid",)]}


def test_a_canonical_setting_that_is_wrong_everywhere_is_one_finding() -> None:
    pages = [page(f"/x{i}", 20 + i, x={"canonicals": [f"http://www.shop.test/x{i}"]}) for i in range(4)]
    assert found(crawl(*pages, *(answer(f"http://www.shop.test/x{i}", 404) for i in range(4)))) == {
        "canonical_target_bad": [("/x0", "/x1", "/x2", "/x3")]}
    assert found(crawl(*pages, *(answer(f"http://www.shop.test/x{i}", 301, to=f"/x{i}") for i in range(4)))) == {}


def test_a_canonical_whose_redirects_have_no_known_end_is_not_judged() -> None:
    lost = page("/x", 20, x={"canonicals": [SITE + "/a"]})
    assert state(crawl(lost, answer("/a", 301, to="/unread")), "canonical_target_bad") == State.PARTLY
    circle = [answer("/a", 301, to="/b"), answer("/b", 301, to="/a")]
    assert found(crawl(lost, *circle)) == {"redirect_loop": [("/a",)], "canonical_target_bad": [("/x",)]}


def test_language_codes() -> None:
    good = ("en", "en-GB", "zh-Hant", "zh-Hant-TW", "x-default", "X-Default", "PT-br")
    assert not any(map(code_fault, good)) and all(map(code_fault, ("en-uk", "en_gb", "english", "xx", "en-", "", "xx-419")))
    unread, advice = code_fault("es-419") or ("", "")
    assert "Google does not support" in unread and "valid" not in unread and advice.startswith("Use es, or es with a country")
    assert "GB" in (code_fault("en-uk") or ("", ""))[0] and "does not exist" in (code_fault("xx-419") or ("", ""))[0]
    latin = crawl(page("/x", 20, x={"hreflang": [{"hreflang": "es-419", "href": SITE + "/x"}]}))
    assert [(f.rule, f.do) for f in latin.findings] == [("hreflang_bad_code", advice)]


def versions(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"hreflang": [{"hreflang": c, "href": SITE + u} for c, u in pairs]}


def test_language_versions() -> None:
    result = crawl(
        page("/en", 20, x=versions(("en", "/en"), ("es", "/es"), ("x-default", "/lamp-2"))), page("/es", 21, x=versions(("es", "/es"))),
        page("/a", 22, x=versions(("en-uk", "/b"), ("en-us", "/a"))), page("/b", 23, x=versions(("en-uk", "/b"), ("en-us", "/a"))),
        page("/c", 24, x=versions(("en", "/c"), ("fr", "/gone"))), answer("/gone", 404))
    assert found(result) == {"hreflang_no_return": [("/en",)], "hreflang_bad_code": [("/a", "/b")],
                             "hreflang_target_bad": [("/c",)]}
    assert state(crawl(page("/c", 24, x=versions(("fr", "/unread")))), "hreflang_no_return") == State.PARTLY


# --- content ----------------------------------------------------------------------------------------------------------

def head(title: str, **more: Any) -> dict[str, Any]:
    return {"titles": [title], "headings": [{"level": 1, "text": title, "alt": ""}]} | more


def test_a_missing_page_that_answers_as_if_it_existed() -> None:
    gone = page("/gone", 20, x=head("Page not found"), body=["Sorry, this page does not exist."])
    looks = page("/looks", 21, soft_404=True)
    article = page("/article", 22, x=head("What page not found means"))
    sold = page("/sold", 23, x=head("Brass lamp, no longer available", offers=[offer("40.00")]), body=["It cost $40.00."])
    assert found(crawl(gone, looks, article, sold)) == {"soft_404": [("/gone", "/"), ("/looks", "/")]}
    whole = crawl(gone, soft_404_site=True)
    assert found(whole) == {"soft_404": [("/", "/gone")]}


@pytest.mark.parametrize(("title", "text"), [
    ("We could not find that page", "Sorry."), ("Lamp 9: no longer sold", "Lamp 9 is no longer sold here."),
    ("Lamp 9, 2022", "410. This page has been taken down."), ("Lamp 9", "The address you typed does not exist on this site."),
    ("Oops", "We can't find that page."), ("Lamp 9", "Esta página no existe.")])
def test_a_page_may_say_in_other_words_that_it_is_gone(title: str, text: str) -> None:
    assert found(crawl(page("/x", 20, x=head(title), body=[text]))) == {"soft_404": [("/x", "/")]}


@pytest.mark.parametrize(("title", "body"), [
    ("Lost keys", ["If the keys are gone, the page in your booklet says what to do.", prose(20)]),
    ("Lamp 9", ["This lamp has been removed from its box. $20"]), ("Repairs", [prose(20), "That page has been removed."])])
def test_a_page_that_speaks_of_other_things_gone_exists(title: str, body: list[str]) -> None:
    assert "soft_404" not in found(crawl(page("/x", 20, x=head(title), body=body)))


def test_what_a_page_lacks() -> None:
    pages = [page("/t", 20, x={"titles": [" "]}), page("/d", 21, x={"descriptions": []}),
             page("/h", 22, x={"headings": [{"level": 2, "text": "Lamps", "alt": ""}]}),
             page("/logo", 23, x={"headings": [{"level": 1, "text": "", "alt": "Lamps"}]}),
             page("/list?page=3", 24, x={"descriptions": []}),
             page("/hidden", 25, x={"titles": [], "descriptions": [], "headings": [], "index_blockers": ["NOINDEX_META"]},
                  in_sitemap=False), page("/login", 26, x={"titles": [], "descriptions": []})]
    assert found(crawl(*pages)) == {"title_missing": [("/t",)], "description_missing": [("/d",)], "h1_missing": [("/h",)]}
    all_bare = crawl(*(page(f"/x{i}", 20 + i, x={"descriptions": []}) for i in range(20)))
    assert [len(p) for p in found(all_bare)["description_missing"]] == [20]
    unread = page("/t", 20, x={"titles": [], "scripts": 2}, render="FAILED")
    assert found(crawl(unread)) == {} and state(crawl(unread), "title_missing") == State.PARTLY


def test_the_same_text_silences_the_same_title_and_description() -> None:
    twin = {"titles": ["One lamp"], "descriptions": ["One lamp."]}
    pages = [page("/one", 20, x=twin), page("/two", 20, x=twin, body=[prose(20), "New."]), page("/three", 21, x=twin)]
    result = crawl(*pages)
    assert found(result) == {"duplicate_page": [("/one", "/two")], "title_duplicate": [("/one", "/three")],
                             "description_duplicate": [("/one", "/three")]}


STOCK = [prose(900 + i, 2) for i in range(10)]


def from_stock(i: int, k: int = 6) -> list[str]:
    """A body put together from a small stock of paragraphs, as sites with one text module per topic have."""
    return [STOCK[(i * 3 + j * (1 + i % 3)) % 10] for j in range(k)]


@pytest.mark.parametrize("count", [5, 12, 60])
def test_a_page_with_a_real_body_is_never_thin_however_much_it_shares(count: int) -> None:
    pages = [page(f"/x{i}", 100 + i, body=from_stock(i)) for i in range(count)]
    everywhere = [page(f"/y{i}", 200 + i, body=[prose(777, 7)]) for i in range(count)]
    for site in (pages, everywhere, [*pages, *everywhere]):
        result = judge(site, [], SUMMARY, OWN)
        assert not [f for f in result.findings if f.rule == "thin_page"] and state(result, "thin_page") == State.NONE_FOUND


def test_a_search_box_on_every_page_is_not_the_job_of_a_thin_page() -> None:
    box = {"forms": [form(SITE + "/search") | {"method": "GET", "fields": [{"name": "q", "type": "search"}]}]}
    pages = [page(f"/x{i}", 20 + i, x=box) for i in range(12)]
    result = crawl(*pages, page("/thin", 40, x=box, body=["Blanket: text follows."]))
    assert found(result)["thin_page"] == [("/thin",)]


def test_copies_are_found_among_pages_that_all_share_half_their_text() -> None:
    towns = [page(f"/t{i}", 100 + i, body=[prose(800 + i % 12), prose(900 + i % 11), f"In town {i}."]) for i in range(396)]
    result = judge(towns, [], SUMMARY, OWN, findings_max=None)
    assert sorted(len(f.pages) for f in result.findings if f.rule == "duplicate_page") == [2] * 132


def test_a_menu_without_any_landmark_does_not_fill_a_thin_page() -> None:
    def bare(path: str, n: int, *texts: str) -> dict[str, Any]:
        menu = [block(f"Lamps for room {i}", "list_item", "unknown") for i in range(30)]
        return page(path, n, x={"blocks": [*menu, *(block(t, place="unknown") for t in texts)]})
    pages = [bare(f"/x{i}", 20 + i, prose(20 + i)) for i in range(8)]
    assert found(crawl(*pages, bare("/thin", 40, "More soon."), linked=False))["thin_page"] == [("/thin",)]


def test_a_large_group_of_pages_with_one_text_is_one_finding() -> None:
    for count in (8, 60):
        pages = [page(f"/town-{i}", 100 + i, body=[prose(5), prose(6), f"We come to town number {i}."]) for i in range(count)]
        result = judge([*CLEAN, *pages], LINKS, SUMMARY, OWN, pages_max=None)
        (one,) = [f for f in result.findings if f.rule == "duplicate_page"]
        assert len(one.pages) == count - 1


def test_the_same_text_for_a_reason_is_no_fault() -> None:
    pair = versions(("en-us", "/us"), ("en-gb", "/gb"))
    pages = [page("/us", 20, x=pair), page("/gb", 20, x=pair), page("/lamp-2/print", 2, x={"index_blockers": ["NOINDEX_META"]}, in_sitemap=False),
             page("/lamp-3?ref=mail", 3, x={"index_blockers": ["CANONICAL_ELSEWHERE"], "canonicals": [SITE + "/lamp-3"]}),
             page("/list", 30, x=head("All lamps")), page("/list?page=2", 31, x=head("All lamps"))]
    assert found(crawl(*pages)) == {}


def test_more_than_one_title_or_description() -> None:
    pages = [page("/a", 20, x={"titles": ["Lamp A", "Shop"]}), page("/b", 21, x={"titles": ["Lamp B", "Shop"]}),
             page("/c", 22, x={"titles": ["Lamp C", "Other"]}), page("/d", 23, x={"descriptions": ["One.", "Two."]}),
             page("/e", 24, x={"descriptions": ["Same.", "Same."]})]
    assert found(crawl(*pages)) == {"title_multiple": [("/a", "/b"), ("/c",)], "description_multiple": [("/d",)]}


JOBS: list[tuple[dict[str, Any], list[str]]] = [
    (head("Contact"), ["Open Monday to Friday, 8 to 5."]), (head("Horario"), ["Lunes a viernes de 9 a 18."]),
    (head("Directions"), ["Call (213) 555-0123 at the gate."]), ({"forms": [form(SITE + "/s")]}, ["Book a visit."]),
    ({}, ["A gift card for $25."]), ({"links": [{"url": f"{SITE}/only/{i}"} for i in range(5)]}, ["Our range."]),
    ({"images": [{"url": f"{SITE}/{i}.png", "alt": ""} for i in range(3)]}, ["Our work."])]


@pytest.mark.parametrize(("x", "body"), JOBS)
def test_a_short_page_that_does_a_job_is_not_thin(x: dict[str, Any], body: list[str]) -> None:
    assert "thin_page" not in found(crawl(page("/x", 20, x=x, body=body)))


@pytest.mark.parametrize(("x", "body"), [
    ({}, ["More soon."]), ({}, []), (head("Contact"), ["Coming soon."]), ({}, ["We open again on Monday at 9 with news."]),
    ({"links": [{"url": f"{SITE}/only/{i}"} for i in range(4)]}, ["Our range."])])
def test_a_short_page_without_a_job_is_thin(x: dict[str, Any], body: list[str]) -> None:
    assert found(crawl(page("/x", 20, x=x, body=body))) == {"thin_page": [("/x",)]}


@pytest.mark.parametrize("path", ["/item/walnut-basket", "/golf-cart-repair", "/blog/how-to-search-for-a-lamp", "/thanks-giving-hours"])
def test_goods_and_articles_named_like_a_service_page_are_judged(path: str) -> None:
    assert found(crawl(page(path, 20, body=["Short."])))["thin_page"] == [(path,)]


@pytest.mark.parametrize("path", ["/login", "/account/login/", "/cart", "/thank-you.html", "/search?q=x", "/my-account", "/?s=lamp",
                                  "/shop/your-basket", "/order-confirmation/12", "/forgot_password.php", "/search-results/"])
def test_service_pages_raise_no_content_finding(path: str) -> None:
    assert found(crawl(page(path, 20, x={"titles": ["Lamp number 2"]}, body=["Hello."]), linked=False)) == {}
    guarded = page("/members", 20, x={"forms": [form(SITE + "/in") | {"password": True}]}, body=["Hello."])
    assert set(found(crawl(guarded))) == set()


def test_content_that_only_scripts_add() -> None:
    shell = page("/x", 20, x={"scripts": 3}, body=[])
    ran = shell | {"render": "NEEDED_OK", "rendered_extract": page("/x", 20, body=[prose(20), prose(40)])["extract"]}
    assert found(crawl(ran)) == {"js_only_content": [("/x",)]}
    unread = crawl(shell | {"render": "NOT_RUN"})
    assert found(unread) == {} and state(unread, "js_only_content") == state(unread, "thin_page") == State.PARTLY


# --- prices -----------------------------------------------------------------------------------------------------------

def offer(price: str | None = None, **more: Any) -> dict[str, Any]:
    return {"item": "Lamp", "name": None, "price": price, "lowPrice": None, "highPrice": None, "currency": "USD", "period": None,
            "availability": None, "source": "jsonld"} | more


@pytest.mark.parametrize(("offers", "text", "expected"), [
    ([offer("38.00")], "Price: $48.00", "FOUND"), ([offer("48")], "Price: $48.00", "NONE_FOUND"),
    ([offer("1299.00")], "Now $1,299.00, was $1,499.00", "NONE_FOUND"), ([offer("38.00")], "Ask us for a price.", "NOT_JUDGED"),
    ([offer("38.00")], "Preis: 48,00 €", "NOT_JUDGED"), ([offer(lowPrice="40", highPrice="60")], "From $48", "NONE_FOUND"),
    ([offer("38.00"), offer("48.00")], "Price: $52.00", "NOT_JUDGED"), ([offer("0")], "A free first talk.", "NONE_FOUND"),
    ([offer("0")], "Price: $48.00", "NOT_JUDGED"), ([offer(lowPrice="99")], "Price: $48.00", "FOUND"),
    ([offer("48.00")], "One evening Ada wrote $607 on a folded card and put it on the shelf.", "NOT_JUDGED"),
    ([offer("48.00")], "One evening Ada told us that the lamp now costs $52 with the shade.", "FOUND")])
def test_the_price_in_the_markup(offers: list[dict[str, Any]], text: str, expected: str) -> None:
    assert state(crawl(page("/x", 20, x={"offers": offers}, body=[prose(20), text])), "schema_mismatch") == expected


def test_a_price_under_another_heading_is_not_the_pages_own() -> None:
    p = page("/x", 20, x={"offers": [offer("38.00")]})
    p["extract"]["blocks"].append(block("Shade $12.00", under=("Lamp number 20", "Goes well with")))
    assert state(crawl(p), "schema_mismatch") == State.NOT_JUDGED


def test_amounts() -> None:
    read = {"1,299.00": "1299.00", "1.299,00": "1299.00", "1299": "1299", "48.5": "48.5", "1,299": "1299", "12.": "12"}
    assert {k: amount(k) for k in read} == {k: Decimal(v) for k, v in read.items()}
    assert amount("1.299") is amount("free") is amount(None) is None


def product(*issues: str, name: str | None = "Lamp") -> dict[str, Any]:
    return {"jsonld": [{"valid_json": True, "error": None, "nodes": [{
        "types": ["Product"], "issues": [{"code": "RECOMMENDED_MISSING", "property": i} for i in issues], "props": {"name": name}}]}]}


def test_a_product_without_its_name() -> None:
    nameless = product(name=None)
    nameless["jsonld"][0]["nodes"][0]["issues"].append({"code": "REQUIRED_MISSING", "property": "name"})
    p = page("/x", 20, x=nameless | {"offers": [offer("5.00", item=None)]}, body=[prose(20), "$5.00"])
    assert found(crawl(p)) == {"schema_incomplete": [("/x",)]}


def test_markup_that_cannot_be_read() -> None:
    def block_of(error: str) -> dict[str, Any]:
        return {"jsonld": [*product("offers")["jsonld"], {"valid_json": False, "error": error, "nodes": []}]}
    result = crawl(page("/x", 20, x=block_of("JSON_INVALID")), page("/y", 21, x=block_of("BLOCK_TOO_LARGE")))
    assert found(result) == {"schema_unparsable": [("/x",)]} and state(result, "schema_unparsable") == State.FOUND
    assert reasons(result, "schema_unparsable") == ["a block of structured data was too large to read"]


def test_an_offer_without_a_price() -> None:
    assert found(crawl(page("/x", 20, x=product()))) == {"schema_incomplete": [("/x",)]}
    assert found(crawl(page("/x", 20, x=product("offers")))) == {}
    assert found(crawl(page("/x", 20, x=product() | {"offers": [offer("5.00")]}, body=[prose(20), "$5.00"]))) == {}
    other = page("/x", 20, x=product() | {"offers": [offer("5.00", item="Shade")]}, body=[prose(20), "$5.00"])
    assert found(crawl(other)) == {} and state(crawl(other), "schema_incomplete") == State.NOT_JUDGED


# --- limits, order and which page leads -------------------------------------------------------------------------------

def words(n: int, seed: int = 0) -> str:
    return " ".join(f"w{seed}x{i}" for i in range(n))


def alone(*pages: dict[str, Any], **summary: Any) -> crawl_rules.Result:
    """The pages by themselves, without the clean site around them."""
    return judge(list(pages), [], SUMMARY | summary, OWN, robots=OPEN)


def only(result: crawl_rules.Result, rule: str) -> list[tuple[str, ...]]:
    return found(result).get(rule, [])


def test_the_sitemap_rules_at_their_edges() -> None:
    listed = {"in_sitemap": True}
    header, meta = ({"index_blockers": [b]} for b in ("NOINDEX_HEADER", "NOINDEX_META"))
    proofs = [f.proof[0] for f in crawl(page("/h", 20, x=header), page("/m", 21, x=meta)).findings if f.rule == "sitemap_noindex"]
    assert proofs == ["noindex stands in a header of its answer", "noindex stands in the page"]
    assert only(crawl(*(page(f"/h{i}", 20 + i, x=meta) for i in range(8))), "sitemap_noindex")[0][0] == "/h0"
    moved = [answer(f"/m{i}", 301, to=t, **listed) for i, t in enumerate(["/lamp-2", "/lamp-3"])]
    assert only(crawl(*moved), "sitemap_bad_url") == [("/m0",), ("/m1",)], "two addresses that moved for reasons of their own"
    hosts = [answer(f"/s{i}", 301, **listed) | {"redirect_to": f"http://{h}.test/s{i}"} for i, h in enumerate(["one", "two"])]
    assert only(crawl(*hosts), "sitemap_bad_url") == [("/s0",), ("/s1",)]
    www = [answer(f"http://www.shop.test/lamp-{i}", 301, to=f"/lamp-{i}", **listed) for i in (2, 3)]
    assert only(crawl(*www), "sitemap_bad_url")[0][0] == "http://www.shop.test/lamp-2"
    assert state(crawl(page("/kept", 20, status=304, outcome="NOT_MODIFIED")), "sitemap_bad_url") == State.NONE_FOUND
    files = [sitemap("/slow.xml", 503), sitemap("/bad.xml", well_formed=False)]
    assert only(crawl(*files), "sitemap_unreadable") == [("/bad.xml",)]
    told = robots(f"User-agent: *\nSitemap: {SITE}/unasked.xml\nSitemap: {SITE}/dead.xml\n")
    result = crawl(sitemap("/dead.xml", 404), rules=(told,))
    assert only(result, "robots_sitemap_dead") == [("/dead.xml",)]
    assert reasons(result, "robots_sitemap_dead") == ["the sitemap that robots.txt names gave no clear answer"]
    deep = answer("/deep", 0, state="SKIPPED", reason="DEPTH", status=None, **listed)
    assert only(crawl(deep, rules=()), "robots_blocks_listed") == [], "left out for its depth, not by robots.txt"


def test_the_answer_rules_at_their_edges() -> None:
    assert only(crawl(page("/x", 20, ttfb_ms=1800)), "slow_page") == [] and only(crawl(page("/x", 20, ttfb_ms=1801)), "slow_page")
    middle = alone(*(page(f"/{i}", i, ttfb_ms=ms) for i, ms in enumerate([900, 900, 1800, 2400, 2600])))
    assert only(middle, "slow_page") == [("/4",), ("/3",)], "the middle page is not slow, so each slow page speaks for itself"
    assert "2.6 seconds" in middle.findings[0].wrong or "2.6 seconds" in next(f.wrong for f in middle.findings if f.rule == "slow_page")
    odd = answer("/odd", 400) | {"redirect_to": SITE + "/gone"}
    assert only(crawl(odd, answer("/gone", 404), links=(link("/", "/odd", 400),)), "broken_link") == []
    file = {"assets": [SITE + "/a.css"]}
    assert reasons(crawl(page("/x", 20, x=file), answer("/a.css", 400, kind="CHECK")), "broken_asset") == ["the address gave no clear answer"]
    assert reasons(crawl(page("/x", 20, x=file)), "robots_blocks_asset") == ["the file was not asked in this crawl"]
    far = answer("/far", 0, state="SKIPPED", reason="HOPS", status=None)
    assert reasons(crawl(far), "redirect_loop") == ["too many redirects to follow to the end"] and not reasons(crawl(), "redirect_loop")
    look = {"state": "DIFFERENT", "signals": [{"signal": "h1"}], "status": 200}
    assert len(only(crawl(*(page(f"/x{i}", 20 + i, second_look=look) for i in range(4))), "bot_content_differs")) == 4
    assert len(only(crawl(*(page(f"/x{i}", 20 + i, second_look=look) for i in range(5))), "bot_content_differs")) == 1
    failed = answer("/f", 500, state="FAILED", reason="HTTP_5XX")
    assert only(crawl(failed, answer("/client-left", 499)), "server_error") == [("/f",)]
    packed = {"content-encoding": "gzip"}
    assert state(crawl(page("/z", 20, wire_bytes=100_000, headers=packed)), "huge_page") == State.NONE_FOUND
    assert state(crawl(page("/z", 20, wire_bytes=100_001, headers=packed)), "huge_page") == State.PARTLY
    assert state(crawl(page("/z", 20, wire_bytes=2_000_000, headers=packed)), "huge_page") == State.PARTLY
    assert only(crawl(*(page(f"/z{i}", 20 + i, wire_bytes=2_000_001) for i in range(8))), "huge_page")[0][0] == "/z0"


def test_chains_and_endless_lists_name_the_right_address_first() -> None:
    host = "http://www.shop.test"
    steps = [a for i in (2, 3) for a in (answer(f"{host}/lamp-{i}", 301, to=f"/lamp-{i}/"), answer(f"/lamp-{i}/", 301, to=f"/lamp-{i}"))]
    ways = tuple(link("/", f"{host}/lamp-{i}", 301) for i in (2, 3))
    assert only(crawl(*steps, links=ways), "redirect_chain") == [(f"{host}/lamp-2", f"{host}/lamp-3")]
    apart = [a for n in "ab" for a in (answer(f"/{n}", 301, to=f"/{n}/new/"), answer(f"/{n}/new/", 301, to=f"/{n}/new"), page(f"/{n}/new", ord(n)))]
    both = crawl(*apart, links=(link("/", "/a", 301), link("/", "/b", 301)))
    assert only(both, "redirect_chain") == [("/a", "/"), ("/b", "/")], "two pages that moved, no setting"
    left = [answer(f"/dates/{i}", 0, state="SKIPPED", reason="TRAP_CHAIN", status=None, depth=9) for i in range(5)]
    (one,) = [f for f in crawl(page("/dates/start-here", 50, depth=2, in_sitemap=False), *left).findings if f.rule == "crawl_trap"]
    assert one.url == SITE + "/dates/start-here" and len(one.proof) == 4 and one.proof[1] == SITE + "/dates/0"


@pytest.mark.parametrize(("offers", "text", "expected"), [
    ([offer("38.00")], "The lamp itself is yours for about $48.00", "FOUND"),  # eight words are still a line with a price
    ([offer("38.00")], "The lamp itself is yours today for about $48.00", "NOT_JUDGED"),  # nine are running text
    ([offer("38.00")], "Price $48.00 for the lamp with its shade and a cord of three metres.", "FOUND"),
    ([offer("48.00", currency="EUR")], "Price: $48.00", "NOT_JUDGED"), ([offer("38.00")], "Price: 48 USD", "FOUND"),
    ([offer("48.00", currency="EUR")], "Price: 48 USD", "NOT_JUDGED"), ([offer("38.00", currency=None)], "Price: $48.00", "FOUND"),
    ([offer(lowPrice="40")], "Price: $48.00", "NONE_FOUND"), ([offer(lowPrice="40", highPrice="48")], "Price: $48.00", "NONE_FOUND"),
    ([offer(lowPrice="40", highPrice="47")], "Price: $48.00", "FOUND"), ([offer(highPrice="47")], "Price: $48.00", "FOUND"),
])
def test_prices_at_their_edges(offers: list[dict[str, Any]], text: str, expected: str) -> None:
    several = page("/a", 21, x={"offers": [offer("1"), offer("2")]})
    result = crawl(page("/x", 20, x={"offers": offers}, body=[prose(20), text]))
    assert state(result, "schema_mismatch") == expected
    assert bool(only(crawl(several, page("/x", 20, x={"offers": offers}, body=[prose(20), text])), "schema_mismatch")) == (expected == "FOUND")


def test_markup_at_its_edges() -> None:
    assert amount("1,299,000") == Decimal(1299000) == amount("1.299.000")
    p = page("/x", 20, x={"offers": [offer("38.00")]})
    p["extract"]["blocks"].append(block("Shade $12.00", under=("Lamp number 20", "Goes well with")))
    p["extract"]["headings"].append({"level": 2, "text": "Goes well with", "alt": ""})
    assert state(crawl(p), "schema_mismatch") == State.NOT_JUDGED
    plain = product("offers")
    plain["jsonld"][0]["nodes"][0]["issues"].append({"code": "REQUIRED_MISSING", "property": "image"})
    plain["jsonld"][0]["nodes"][0]["issues"].append({"code": "RECOMMENDED_MISSING", "property": "name"})
    assert only(crawl(page("/x", 20, x=plain)), "schema_incomplete") == []
    broken = {"jsonld": [{"valid_json": False, "error": "JSON_INVALID", "nodes": []}]}
    (one,) = [f for f in crawl(*(page(f"/b{i}", 20 + i, x=broken) for i in range(9))).findings if f.rule == "schema_unparsable"]
    assert one.url == SITE + "/b0" and "1 of 1 blocks" in one.proof[0]


def test_too_few_pages_to_know_what_is_shared() -> None:
    four, five = ([page(f"/{i}", i, depth=1) for i in range(n)] for n in (4, 5))
    for rule in ("thin_page", "duplicate_page"):
        assert reasons(alone(*four), rule) == ["too few pages to tell a page's own text from what all pages share"]
        assert state(alone(*five), rule) == State.NONE_FOUND


def test_word_limits() -> None:
    assert only(crawl(page("/x", 20, body=[words(49)])), "thin_page") and not only(crawl(page("/x", 20, body=[words(50)])), "thin_page")

    def added(before: int, after: int) -> dict[str, Any]:
        return page("/x", 20, x={"scripts": 1}, body=[words(before)] if before else []) | {
            "render": "NEEDED_OK", "rendered_extract": page("/x", 20, body=[words(after)])["extract"]}
    said = {pair: bool(only(crawl(added(*pair)), "js_only_content")) for pair in [(0, 99), (0, 100), (40, 119), (40, 120), (49, 200), (50, 200)]}
    assert said == {(0, 99): False, (0, 100): True, (40, 119): False, (40, 120): True, (49, 200): True, (50, 200): False}
    unread = {n: state(crawl(page("/x", 20, x={"scripts": 1}, body=[words(n)], render="NOT_RUN")), "js_only_content") for n in (49, 50)}
    assert unread == {49: State.PARTLY, 50: State.NONE_FOUND}
    copies = {n: reasons(crawl(page("/x", 20, x={"scripts": 1}, body=[words(n)], render="NOT_RUN")), "duplicate_page") for n in (49, 50)}
    assert copies[49] and not copies[50]


def test_a_form_of_its_own_is_a_job_and_the_one_on_every_page_is_none() -> None:
    usual = form(SITE + "/news")
    around = [p | {"extract": p["extract"] | {"forms": [usual]}} for p in CLEAN]
    short = page("/x", 20, x={"forms": [usual]}, body=["Soon."])
    other = page("/y", 21, x={"forms": [usual, form(SITE + "/book")]}, body=["Soon."])
    fields = page("/z", 22, x={"forms": [usual | {"fields": [{"name": "size", "type": "text"}]}]}, body=["Soon."])
    assert only(alone(*around, short, other, fields), "thin_page") == [("/x",)]
    few = [p | {"extract": p["extract"] | {"forms": [usual]}} for p in CLEAN[:3]]
    assert only(alone(*few, *CLEAN[3:4], short), "thin_page") == [], "four pages do not make a form usual"
    assert only(alone(*around[:4], *CLEAN[4:], short), "thin_page") == [("/x",)], "five pages of nine do"


def test_a_template_without_titles_names_its_first_page() -> None:
    bare = [page(f"/t{i}", 20 + i, x={"titles": [], "headings": [{"level": 1, "text": f"Head {i}", "alt": ""}, {"level": 1, "text": "Last", "alt": ""}]})
            for i in range(9)]
    (one,) = [f for f in crawl(*bare).findings if f.rule == "title_missing"]
    assert one.url == SITE + "/t0" and one.proof == ("the page is about: Head 0",) and len(one.pages) == 8


def test_a_page_that_names_itself_as_its_canonical() -> None:
    hidden = {"index_blockers": ["NOINDEX_META"]}
    assert only(crawl(page("/x", 20, x=hidden | {"canonicals": [SITE + "/x"]})), "canonical_noindex_conflict") == []
    twice = [page(f"/x{i}", 20 + i, x={"canonicals": [SITE + f"/x{i}", SITE + "/lamp-2"]}) for i in range(3)]
    assert only(crawl(*twice), "canonical_multiple") == [("/x0", "/x1", "/x2")], "one foreign address on three pages is one cause"
    mixed = [page(f"/x{i}", 20 + i, x={"canonicals": [SITE + "/lamp-2", SITE + f"/lamp-{3 + i}"]}) for i in range(2)]
    assert only(crawl(*mixed), "canonical_multiple") == [("/x0", "/x1")]


def test_language_versions_that_give_no_clear_answer() -> None:
    for status in (401, 403, 429, 500):
        lost = page("/x", 20, x=versions(("fr", "/fr"), ("de", "/gone")))
        result = crawl(lost, answer("/fr", status), answer("/gone", 404))
        assert only(result, "hreflang_target_bad") == [("/x",)] and "a language version gave no clear answer" in reasons(result, "hreflang_target_bad")
    assert (code_fault("es-419") or ("", ""))[1] == "Use es, or es with a country (es-MX, es-US)."
    assert (code_fault("fr-419") or ("", ""))[1] == "Use fr, or fr with a country."
    own = alone(page("/x", 20, x=versions(("en", "/x"))))
    assert next(r.judged for r in own.looked if r.rule == "hreflang_target_bad") == 1


def test_more_than_one_form_on_a_page() -> None:
    fine = form(SITE + "/ok", check={"state": "CHECKED", "status": 200})
    unclear, dead = form(SITE + "/post"), form("http://yourdomain.com/send")
    assert only(crawl(page("/x", 20, x={"forms": [fine, dead]})), "form_dead") == only(
        crawl(page("/x", 20, x={"forms": [unclear, dead]})), "form_dead") == [("/x",)]


def test_phone_links_at_their_edges() -> None:
    assert tel_fault("tel:8004272675", "(800) HARBOR-LAMP", set()) == "", "letters beyond the tenth are not dialled"
    dead = [page(f"/x{i}", 20 + i, x={"tel": [{"href": "tel:1", "number": "1", "text": "Call", "place": "content"}]}) for i in range(3)]
    assert only(crawl(*dead), "tel_dead") == [("/x0", "/x1", "/x2")]


def test_addresses_and_cards_at_their_edges() -> None:
    def says(address: str, *texts: str, client: Client = OWN) -> list[tuple[str, ...]]:
        return only(crawl(with_nap(20, [*texts, address], addresses=[(address, "text")]), client=client), "nap_mismatch")
    long_code = Client(names=OWN.names, phones=OWN.phones, places=(Place("12 Ferry Street", "Port Dunwick", "CA", "00041-1234"),))
    assert says("12 Ferry Street, Port Dunwick, CA 00041", "Visit us", client=long_code) == []
    assert says("12 Ferry Street, Port Dunwick, CA 00042", "Visit us", client=long_code) == [("/x20",)]
    left_out = crawl(with_nap(20, ["Visit us"], addresses=[("12 Ferry Street, Suite 4, Port Dunwick, CA 00041", "text")]))
    assert state(left_out, "nap_mismatch") == State.NONE_FOUND, "the business gave its address without the suite: still its own"
    suite = Client(names=OWN.names, phones=OWN.phones, places=(Place("12 Ferry Street, Suite 4", "Port Dunwick", "CA", "00041"),))
    nine = with_nap(20, ["Visit us", "12 Ferry Street, Suite 9"], addresses=[("12 Ferry Street, Suite 9, Port Dunwick, CA 00041", "text")])
    assert only(crawl(nine, client=suite), "nap_mismatch") == [], "another suite may be a slip: said as not judged"
    assert reasons(crawl(nine, client=suite), "nap_mismatch") == ["an address may be the business's own, written another way"]
    split = with_nap(20, ["Visit us", "98 Mill Road", "Port Dunwick, CA 00041"], addresses=[("98 Mill Road, Port Dunwick, CA 00041", "text")])
    assert only(crawl(split), "nap_mismatch") == [("/x20",)], "street and town stand in two blocks"
    other = [("(213) 555-0177", "text")]
    card = with_nap(20, ["Harbor Lamp Company", "Open daily", "(213) 555-0177"], phones=other)
    assert only(crawl(card), "nap_mismatch") == [("/x20",)], "the name stands two blocks above the number"
    assert only(crawl(with_nap(20, ["Harbor Lamp Company", "Fax", "(213) 555-0177"], phones=other)), "nap_mismatch") == []


def test_a_copy_with_a_few_other_words_is_still_a_copy() -> None:
    text = words(200).split()
    near, far = ([*text[:n], *words(200 - n, 9).split()] for n in (185, 150))
    result = crawl(page("/one", 20, body=[" ".join(text)]), page("/near", 21, body=[" ".join(near)]), page("/far", 22, body=[" ".join(far)]))
    assert only(result, "duplicate_page") == [("/one", "/near")]


def test_when_a_fault_is_the_templates() -> None:
    def groups(bad: int, all_of_them: int) -> list[int]:
        pages = [page(f"/{i}", i, x={"titles": []} if i < bad else None) for i in range(all_of_them)]
        return [len(f.pages) + 1 for f in alone(*pages).findings if f.rule == "title_missing"]
    assert groups(5, 10) == [5] and groups(5, 11) == [1] * 5 and groups(4, 8) == [1] * 4


def test_pages_taken_over_from_the_crawl_before() -> None:
    for outcome in ("NOT_MODIFIED", "CARRIED"):
        kept = page("/x", 20, x={"titles": []}, status=304, outcome=outcome)
        assert only(crawl(kept), "title_missing") == [("/x",)]
    assert only(crawl(page("/x", 20, x={"titles": []}, status=203)), "title_missing") == []


def test_proof_is_cut_and_names_the_first_heading() -> None:
    whole, long = "x" * 160, "x" * 161
    says = [f.proof[-1] for t in (whole, long) for f in crawl(page("/x", 20, x={"titles": [t, "S"]})).findings if f.rule == "title_multiple"]
    first = [f.proof[0] for t in (whole, long) for f in crawl(page("/x", 20, x={"titles": [t[3:], "S"]})).findings if f.rule == "title_multiple"]
    assert says == ["2: S"] * 2 and [len(t) for t in first] == [160, 160] and not first[0].endswith("...")
    looks = page("/x", 20, x={"titles": ["First"], "headings": [{"level": 1, "text": "Second", "alt": ""}]}, soft_404=True)
    assert [f.proof[0] for f in crawl(looks).findings if f.rule == "soft_404"] == ["it says: First"]


def test_every_finding_carries_its_rules_advice() -> None:
    (slow,) = crawl(page("/x", 20, ttfb_ms=2400)).findings
    assert slow.do == RULES["slow_page"][1] != RULES["slow_page"][0]


def test_a_page_without_scripts_needs_no_browser_to_be_judged() -> None:
    bare = page("/x", 20, x={"titles": [], "scripts": 0}, render="NOT_RUN")
    assert only(crawl(bare), "title_missing") == [("/x",)]


def test_the_home_page_is_never_taken_for_a_missing_page() -> None:
    home = page("/", 1, x=head("Lost and not found: a lamp shop"), body=["Soon."], depth=0)
    assert only(judge([home, *CLEAN[1:]], LINKS, SUMMARY, OWN, robots=OPEN), "soft_404") == []


def test_a_field_missing_anywhere_in_the_records_is_noticed() -> None:
    lack = "the records lack a field that the rule needs"
    no_status = [{k: v for k, v in x.items() if k != "to_status"} for x in LINKS]
    assert reasons(judge(CLEAN, no_status, SUMMARY, OWN, robots=OPEN), "broken_link") == [lack]
    summary = {k: v for k, v in SUMMARY.items() if k != "soft_404_site"}
    assert reasons(judge(CLEAN, LINKS, summary, OWN, robots=OPEN), "soft_404") == [lack]
    two = [p | {"extract": {k: v for k, v in p["extract"].items() if k not in ("descriptions", "titles", "images")}} for p in CLEAN]
    assert all(reasons(judge(two, LINKS, SUMMARY, OWN, robots=OPEN), r)[0] == lack for r in ("title_missing", "description_missing", "broken_asset"))
    drawn = page("/x", 20, render="NEEDED_OK", rendered_extract={k: v for k, v in HOME["extract"].items() if k != "titles"})
    assert lack in reasons(judge([*CLEAN, drawn], LINKS, SUMMARY, OWN, robots=OPEN), "title_missing")


@pytest.mark.parametrize(("missing", "reason"), [
    ("NOT_ENDED", "the crawl was stopped before the end"), ("PAGES_WITHOUT_ANSWER", "some pages gave no proper answer"),
    ("SITEMAPS_WITHOUT_ANSWER", "a sitemap file gave no proper answer"), ("NEW_WORD", "the crawl did not see the whole site"),
])
def test_an_incomplete_crawl_says_what_it_lacks(missing: str, reason: str) -> None:
    result = crawl(complete=False, missing={missing: 1})
    assert reasons(result, "title_multiple") == [reason]
    lonely = crawl(page("/lonely", 20), linked=False, complete=False, missing={missing: 1})
    assert only(lonely, "orphan_page") == [] and reason in reasons(lonely, "orphan_page")
    assert state(result, "title_multiple") == State.PARTLY


def test_a_page_that_was_not_read_whole_lacks_nothing_for_certain() -> None:
    whole = "the page could not be read whole"
    cut = page("/x", 20, x={"titles": [], "headings": [], "unread": ["LIMIT_BLOCKS"]}, body=["Soon."], absence_judgeable=False)
    result = crawl(cut)
    assert found(result) == {}
    assert all(reasons(result, r) == [whole] for r in ("title_missing", "h1_missing", "thin_page", "duplicate_page", "js_only_content"))
    lonely = crawl(page("/lonely", 21), cut, links=(link("/", "/x"),), linked=False)
    assert only(lonely, "orphan_page") == [] and "a page could not be read whole, and it may hold more links" in reasons(lonely, "orphan_page")
    ran = cut | {"extract": cut["extract"] | {"unread": []}}
    assert reasons(crawl(ran), "title_missing") == ["scripts were not run, and they may fill the page"]


def test_a_page_whose_drawn_form_was_not_read_whole() -> None:
    drawn = page("/x", 20, body=["Soon."])["extract"] | {"unread": ["LIMIT_TEXT"]}
    result = crawl(page("/x", 20, body=["Soon."], render="NEEDED_OK", rendered_extract=drawn, absence_judgeable=False))
    assert found(result) == {} and reasons(result, "thin_page") == ["the page could not be read whole"]
    lonely = crawl(page("/lonely", 20), linked=False, complete=False, missing={"SITEMAPS_WITHOUT_ANSWER": 1, "NOT_ENDED": 1})
    assert next(n for n in lonely.not_judged if n.rule == "orphan_page" and n.examples).reason == "a sitemap file gave no proper answer"


def test_a_free_offer_does_not_end_the_look_at_prices() -> None:
    free = page("/free", 20, x={"offers": [offer("0")]}, body=[prose(20), "A free first talk."])
    wrong = page("/x", 21, x={"offers": [offer("38.00")]}, body=[prose(21), "Price: $48.00"])
    assert only(crawl(free, wrong), "schema_mismatch") == [("/x",)]


def test_a_second_look_that_broke_off() -> None:
    half = page("/x", 20, second_look={"state": "FAILED", "why": "NOT_READ_WHOLE", "signals": [], "status": 200})
    assert "the second look was not read to its end" in reasons(crawl(half), "bot_content_differs")


# --- the promises to the service --------------------------------------------------------------------------------------

def test_the_output_is_bounded_and_says_what_is_left_out() -> None:
    thin = [page(f"/x{i}", 100 + i, body=["Soon."]) for i in range(FINDINGS_MAX + 12)]
    result = crawl(*thin)
    row = next(r for r in result.looked if r.rule == "thin_page")
    assert (sum(f.rule == "thin_page" for f in result.findings), row.found, row.not_listed) == (FINDINGS_MAX, FINDINGS_MAX + 12, 12)
    assert all(len(p) <= 160 for f in result.findings for p in f.proof)


def test_the_limits_can_be_changed_and_the_counts_stay_exact() -> None:
    pages = [*CLEAN, *(page(f"/x{i}", 100 + i, body=["Soon."]) for i in range(60)),
             *(page(f"/y{i}", 200 + i, x={"titles": [f"Lamp Y{i}", "Shop"]}) for i in range(30))]

    def counts(**limits: int | None) -> tuple[int, int, int, int, int, int]:
        result = judge(pages, LINKS, SUMMARY, OWN, **limits)
        thin = next(r for r in result.looked if r.rule == "thin_page")
        shared = next((f for f in result.findings if f.rule == "title_multiple"), None)
        assert thin.found == 60 and (shared is None or len(shared.pages) + shared.more == 29)
        return (sum(f.rule == "thin_page" for f in result.findings), thin.found, thin.not_listed,
                len(shared.pages) if shared else -1, shared.more if shared else -1, len(result.looked))
    assert counts() == (50, 60, 10, 20, 9, len(RULES))
    assert counts(findings_max=None, pages_max=None) == (60, 60, 0, 29, 0, len(RULES))
    assert counts(findings_max=3, pages_max=0) == (3, 60, 57, 0, 29, len(RULES))
    assert counts(findings_max=0) == (0, 60, 60, -1, -1, len(RULES))
    with pytest.raises(ValueError, match="0 or more"):
        counts(pages_max=-1)


def test_proof_is_one_printable_line() -> None:
    bad = page("/x", 20, x={"titles": ["A\nB\u202e" + "x" * 500, "Shop"]})
    (one,) = crawl(bad).findings
    assert one.proof[0].startswith("1: A B x") and len(one.proof[0]) == 160 and one.proof[0].isprintable()


class Spy(dict[str, Any]):
    """A record that notes which of its fields are read."""

    def __init__(self, data: dict[str, Any], path: str, log: set[str]) -> None:
        super().__init__({k: watch(v, f"{path}.{k}".replace(".rendered_extract.", ".extract."), log) for k, v in data.items()})
        self.path, self.log = path, log

    def note(self, key: str) -> None:
        self.log.add(f"{self.path}.{key}".replace("page.rendered_extract.", "page.extract."))

    def __getitem__(self, key: str) -> Any:
        self.note(key)
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        self.note(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self.note(str(key))
        return super().__contains__(key)

    def __iter__(self) -> Iterator[str]:
        raise AssertionError("a rule walks over all fields of a record")

    keys = values = items = __iter__  # type: ignore[assignment]


def watch(value: Any, path: str, log: set[str]) -> Any:
    if isinstance(value, dict):
        return Spy(value, path, log)
    return [watch(v, path + "[]", log) for v in value] if isinstance(value, list) else value


BUSY = robots(f"User-agent: *\nDisallow: /lamp-3\nDisallow: /b.css\nSitemap: {SITE}/dead.xml\n")


def busy_site() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pages that make every rule go through its whole code."""
    tel = [{"href": "tel:1", "number": "1", "text": "Call", "place": "content"}]
    pages = [*CLEAN, page("/a", 20, x=product() | versions(("en-uk", "/b"), ("fr", "/gone")) | {"tel": tel, "titles": ["T", "S"]}),
             page("/b", 21, x={"offers": [offer("3.00")], "canonicals": [SITE + "/gone"], "descriptions": ["a", "b"]},
                  body=[prose(21), "$4.00"]), page("/c", 22, body=["Soon."], ttfb_ms=9000),
             page("/d", 22, x={"assets": [SITE + "/a.css", SITE + "/b.css"], "forms": [form("javascript:x", "javascript")], "links_total": 1,
                               "links": [{"url": SITE + "/"}], "images": [{"url": SITE + "/a.png", "alt": ""}]}, body=[]),
             page("/e", 23, x={"index_blockers": ["NOINDEX_META"], "canonicals": [SITE + "/", SITE + "/b"]}),
             page("/i", 27, x={"index_blockers": ["NOINDEX_META"], "canonicals": [SITE + "/lamp-2"]}),
             answer("/b.css", 0, kind="CHECK", state="SKIPPED", reason="ROBOTS"),
             page("/f", 24, x=head("Not found"), body=[]), page("/g", 25, x={"scripts": 1}, body=[]) | {
                 "render": "NEEDED_OK", "rendered_extract": page("/g", 25, body=[prose(25), prose(45)])["extract"]},
             with_nap(26, ["Call us (213) 555-0177"], phones=[("(213) 555-0177", "text")],
                      addresses=[("12 Ferry Street, Port Dunwick, CA 00041", "text")], names=[("Harbor Oil", "beside_address")]),
             page("/h", 20, second_look={"state": "DIFFERENT", "signals": [{"signal": "h1"}], "status": 200}),
             page("/j", 28, x={"titles": [], "descriptions": [], "headings": [], "jsonld": [{"valid_json": False, "error": "x",
                                                                                              "nodes": []}]}, wire_bytes=3_000_000),
             page("/k", 29, x={"index_blockers": ["NOINDEX_META"]}), answer("/down", 500), sitemap("/dead.xml", 404),
             sitemap("/bad.xml", well_formed=False), answer("/s1", 301, to="/s2"), answer("/s2", 301, to="/lamp-2"),
             answer("/lost", 404, in_sitemap=True), answer("/t/1", 0, state="SKIPPED", reason="TRAP_SAME", status=None),
             answer("/gone", 404), answer("/r", 301, to="/r"), answer("/a.css", 404, kind="CHECK")]
    links = [*LINKS, link("/", "/gone", 404), link("/", "/r", 301), link("/", "/s1", 301), link("/", "http://o.test/", 404, internal=False)]
    return pages, links


@pytest.mark.parametrize("rule", list(RULES))
def test_a_rule_reads_only_the_fields_on_its_list(rule: str) -> None:
    pages, links = busy_site()
    log: set[str] = set()
    site = Site([watch(p, "page", log) for p in pages], [watch(k, "link", log) for k in links], watch(SUMMARY, "summary", log), OWN,
                [watch(BUSY, "robots", log)])
    desk = Desk(rule)
    crawl_rules.JUDGES[rule](site, desk)
    listed = {re.sub(r"\[\]", "", p) for p in READS[rule]}
    roots = {".".join(p.split(".")[:i]) for p in listed for i in range(2, p.count(".") + 2)}
    inside = tuple(p + "." for p in listed if p.endswith((".offers", ".headers", ".sitemap", ".second_look", ".check", ".props", ".issues")))
    read = {re.sub(r"\[\]", "", p) for p in log}
    assert {p for p in read - roots if not p.startswith(inside)} == set()
    assert desk.findings, "the busy site must take the rule through its code"


# 20 pages answer; 16 are content (not /e, /i and /k, which ask to be left out, nor /f, which says that it is not there).
UNREAD = {"the page did not answer": 1, "the site refused our crawler": 1, "the crawl did not reach the page": 1, "the server answered with an error": 1}
NO_ANSWER = {"the page did not answer": 1, "the crawl did not reach the page": 1}
LOOKED: dict[str, tuple[int, int, dict[str, int]]] = {  # rule -> judged, found, and what was not judged for which reason
    **dict.fromkeys(["soft_404", "canonical_noindex_conflict", "canonical_target_bad", "canonical_multiple", "slow_page", "schema_unparsable",
                     "title_multiple", "hreflang_bad_code", "hreflang_no_return", "hreflang_target_bad", "description_multiple"], (20, 1, UNREAD)),
    **dict.fromkeys(["js_only_content", "duplicate_page", "title_missing", "title_duplicate", "thin_page", "h1_missing", "description_missing",
                     "description_duplicate"], (16, 1, UNREAD)),
    **dict.fromkeys(["tel_dead", "form_dead", "schema_mismatch", "schema_incomplete", "broken_external_link"], (1, 1, UNREAD)),
    **dict.fromkeys(["crawl_trap", "sitemap_unreadable", "robots_sitemap_dead"], (1, 1, {})),
    "nap_mismatch": (20, 2, UNREAD), "sitemap_noindex": (20, 3, UNREAD), "orphan_page": (15, 8, UNREAD),
    "bot_content_differs": (20, 1, UNREAD | {"pages made only for Google cannot be seen, because our crawler says who it is": 1}),
    "redirect_loop": (3, 1, {}), "redirect_chain": (2, 1, {}),
    "server_error": (27, 1, NO_ANSWER),  # and 7 addresses that gave no page
    "huge_page": (20, 1, NO_ANSWER),
    "broken_link": (10, 1, UNREAD), "robots_blocks_asset": (2, 1, UNREAD),
    "broken_asset": (1, 1, UNREAD | {"the file was not asked in this crawl": 1}),
    "sitemap_bad_url": (21, 1, {"the address gave no clear answer": 1}),  # the pages and /lost; /late is not known
    "robots_blocks_listed": (23, 1, {})}


@pytest.mark.parametrize("step", [1, -1])
def test_what_each_rule_looked_at_whatever_the_order_of_the_records(step: int) -> None:
    pages, links = busy_site()
    pages += [answer("/hang", 0, state="FAILED", reason="TIMEOUT", status=None), answer("/shy", 429),
              answer("/late", 0, state="QUEUED", status=None, in_sitemap=True),
              answer("/kept", 0, state="SKIPPED", reason="ROBOTS", status=None, in_sitemap=True)]
    result = judge(pages[::step], links[::step], SUMMARY, OWN, robots=[BUSY])
    assert {r.rule: (r.judged, r.found, {n.reason: n.count for n in result.not_judged if n.rule == r.rule}) for r in result.looked} == LOOKED
    paths = {(f.rule, f.url.removeprefix(SITE)) for f in result.findings}
    assert paths >= {("broken_asset", "/a.css"), ("broken_link", "/gone"), ("crawl_trap", "/t/1"), ("huge_page", "/j"), ("soft_404", "/f"),
                     ("js_only_content", "/g"), ("robots_blocks_asset", "/b.css"), ("robots_blocks_listed", "/lamp-3"), ("slow_page", "/c"),
                     ("sitemap_bad_url", "/lost"), ("sitemap_unreadable", "/bad.xml"), ("robots_sitemap_dead", "/dead.xml"), ("thin_page", "/c")}


@pytest.mark.parametrize("field", sorted({p for own in READS.values() for p in own if p.startswith("page.extract.")} - OPTIONAL))
def test_a_missing_field_stops_only_the_rules_that_need_it(field: str) -> None:
    pages, links = copy.deepcopy(busy_site())
    path = field.removeprefix("page.").split(".")

    def drop(value: Any, steps: list[str]) -> None:
        name = steps[0].removesuffix("[]")
        if len(steps) == 1:
            value.pop(name, None)
        else:
            inner = value.get(name)
            for v in inner if isinstance(inner, list) else [inner] if inner else []:
                drop(v, steps[1:])
    for p in pages:
        if p["extract"]:
            drop(p, path)
    result = judge(pages, links, SUMMARY, OWN, robots=[BUSY])
    need = {rule for rule, own in READS.items() if any(p.startswith((field, field.removesuffix("[]"))) for p in own)}
    lacking = {n.rule for n in result.not_judged if n.reason == "the records lack a field that the rule needs"}
    assert field in READS["thin_page"] or lacking
    assert lacking and lacking <= need and all(state(result, r) == State.NOT_JUDGED for r in lacking)
    assert set(RULES) - lacking


def test_unknown_records_and_fields_are_ignored_and_other_contracts_refused() -> None:
    unknown = {"v": "arachne.v2", "kind": "ROBOTS", "url": SITE + "/robots.txt", "rows": 3}
    more = [p | {"tenant": "t"} for p in CLEAN]
    assert judge([unknown, *more], LINKS, SUMMARY | {"tenant": "t", "last_root": "x", "rows": 9}, OWN) == judge(
        CLEAN, LINKS, SUMMARY, OWN)
    with pytest.raises(RecordError):
        judge([HOME | {"v": "arachne.v3"}], [], SUMMARY, OWN)


def test_the_overlaps_name_findings_that_the_agents_have() -> None:
    assert set(OVERLAPS) <= set(RULES)
    for agent, code in {pair for pairs in OVERLAPS.values() for pair in pairs}:
        assert f'"{code}"' in (SRC.parent / "agents" / f"{agent}.py").read_text(encoding="utf-8")


def test_the_package_is_pure_and_promises_nothing() -> None:
    allowed = {"__future__", "re", "unicodedata", "zlib", "collections", "functools", "typing", "urllib", "statistics", "decimal",
               "dataclasses", "enum", "nap", "crawl_rules", "primitives"}
    text = ""
    for path in SRC.glob("*.py"):
        text += (source := path.read_text(encoding="utf-8"))
        for node in ast.walk(ast.parse(source)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(
                node, ast.ImportFrom) else []
            assert {n.split(".")[0] for n in names} <= allowed, path.name
            assert not (isinstance(node, ast.Name) and node.id == "open")
    said = " ".join(t for pair in RULES.values() for t in pair).lower()
    assert "decide which" in RULES["canonical_noindex_conflict"][1]
    assert not re.search(r"\brank|guarante|\bscore|traffic", said) and set(READS) == set(RULES)


def test_the_same_records_give_the_same_result() -> None:
    pages, links = busy_site()
    before = copy.deepcopy((pages, links))
    assert judge(pages, links, SUMMARY, OWN) == judge(iter(pages), iter(links), SUMMARY, OWN) and (pages, links) == before
