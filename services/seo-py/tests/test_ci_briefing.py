"""CI-3 weekly briefing writer: certification against the shared MVP fixture pool (CI briefing bundles, 40 per seed),
every must-never, the urgent classes, the word caps, duplicates, and hostile input. The key is the generator's planted
answer; this test never imports the pool's oracle, and the agent is given the bundle without its fixture fields."""

import ast
import copy
import json
import re
from pathlib import Path

import pytest

import change_watcher as cw
import ci_briefing as cb

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "ci_briefing.py"
DEV_SEEDS = ("dev-a", "dev-b", "dev-c")
LANE = {"ours": ["AI receptionist", "Review requests"], "not_ours": ["Web chat"]}


# ---------------------------------------------------------------- the pool
def _pool(seed):
    import sys
    sys.path.insert(0, str(POOLS))
    try:
        from poolgen import ci_brief
        return ci_brief.generate(seed)
    finally:
        sys.path.remove(str(POOLS))


def registry(pages):
    """CI-2's page registry form, {page_id: {competitor, url}}, from page records."""
    return {p["page_id"]: {"competitor": p["competitor"], "url": p["url"]} for p in pages}


def _agent_input(b):
    """What a real run sees: the records, CI-1's reports as CI-1's own type, no fixture label, no answers."""
    b = copy.deepcopy(b)
    b.pop("fixture")
    b.pop("pool")
    b["pages"] = registry(b["pages"])            # the pool keeps the registry as a list (see the pool README)
    b["reports"] = [cw.VersionReport(r["page_id"], r["version"], r["status"], tuple(r["changes"]), tuple(r["reasons"]),
                                     r["compared_to"]) for r in b["reports"]]
    return b


def _as_key(out):
    return {"bundle_id": out.bundle_id,
            "urgent": [{"class": a.urgent_class, "source_ids": list(a.source_ids)} for a in out.alerts],
            "lines": [{"section": x.section, "source_ids": list(x.source_ids)} for x in out.lines],
            "dropped": [{"source_id": s, "code": c} for s, c in out.dropped],
            "duplicates": list(out.duplicates), "counts": out.counts}


POOL = {seed: _pool(seed) for seed in DEV_SEEDS}
RUNS = {seed: [cb.brief(_agent_input(b)) for b in POOL[seed][0]] for seed in DEV_SEEDS}


@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_matches_the_answer_key_on_every_dev_seed(seed):
    bundles, key = POOL[seed]
    mismatches = [(k["bundle_id"], f) for out, k in zip(RUNS[seed], key) for f, v in _as_key(out).items() if v != k[f]]
    assert mismatches == []
    assert sum(len(k["urgent"]) for k in key) > 40 and sum(len(k["lines"]) for k in key) > 300


@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_bars_on_the_pool(seed):
    bundles, key = POOL[seed]
    for b, out, k in zip(bundles, RUNS[seed], key):
        assert out.words <= cb.MAX_WORDS and out.words == len(out.text.split())
        assert all(len(a.text.split()) <= cb.MAX_ALERT_WORDS for a in out.alerts)
        # every claim linked: every line of the text after the heading is a heading, a linked claim or a count line
        body = out.text.split("\n")[1:-2]
        claims = [x for x in body if x.startswith("- ")]
        assert len(claims) == out.shown
        for text, line in zip(claims, out.lines):
            assert text == f"- {line.text} Source: {line.url}" and cb.plain_link(line.url)
        assert all(x.startswith("- ") or x.endswith("):") for x in body)
        # urgent caught 100%, no alert on anything else
        want = {tuple(u["source_ids"]) for u in k["urgent"]}
        assert {a.source_ids for a in out.alerts} == want
        assert all(x.section != "urgent" for x in out.lines if x.source_ids not in want)
        if len(k["lines"]) >= 70:
            assert out.shown < len(out.lines) and f"Not shown here: {len(out.lines) - out.shown} line(s)." in out.text


def _record_values(b, sid):
    """Every text and number in the records behind one source id."""
    vals = []
    pages = {p["page_id"]: p for p in b["pages"]}
    for r in b["reports"]:
        rid = f"{r['page_id']}/v{r['version']}"
        if sid == rid or sid.startswith(rid + "#"):
            vals += [r["page_id"], r["version"], pages[r["page_id"]]["competitor"], pages[r["page_id"]]["url"]]
            for c in r["changes"]:
                vals += list(c.values())
            if r["status"] == "needs_review":        # the review line's own counts: reasons, changes, urgent-class
                ours = {x.casefold() for x in b["lane"]["ours"]}
                vals += [len(r["reasons"]), len(r["changes"]),
                         sum((c["type"] == "price_change" and c["to"] < c["from"]) or
                             (c["type"] == "new_feature" and c["feature"].casefold() in ours) for c in r["changes"]),
                         sum(p["change_id"].startswith(rid + "#") for p in b["proposals"])]   # held CI-2 records
    for x in b["proposals"] + b["events"]:
        if sid in (x.get("proposal_id"), x.get("event_id")):
            vals += [v for v in x.values() if v is not None]
    return vals


@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_no_number_or_name_outside_the_source_records(seed):
    """Every quoted name and every number in a line is a field of a record behind that line (counts excepted)."""
    bundles, _ = POOL[seed]
    for b, out in zip(bundles, RUNS[seed]):
        for line in out.lines:
            vals = [v for sid in line.source_ids for v in _record_values(b, sid)]
            texts = {v for v in vals if type(v) is str}
            nums = {str(v) for v in vals if type(v) is int} | {n for t in texts for n in re.findall(r"\d+", t)}
            for name in re.findall(r'"([^"]*)"', line.text):
                assert name in texts, (line.text, name)
            for n in re.findall(r"\d[\d,]*", line.text):
                assert n.replace(",", "") in nums, (line.text, n)


def test_the_pool_uses_ci1s_own_reason_sentences():
    reasons = {x for b in POOL["dev-a"][0] for r in b["reports"] for x in r["reasons"]}
    assert reasons and reasons <= cb.REFUSAL_REASONS | cb.REVIEW_REASONS


# ---------------------------------------------------------------- builders
URL = "https://rival-abc123.test/pricing"


def rep(page_id="page-1", version=1, status="changed", changes=(), reasons=(), compared_to="auto"):
    if compared_to == "auto":
        compared_to = version - 1 if status in ("changed", "no_change") else None
    return cw.VersionReport(page_id, version, status, tuple(changes), tuple(reasons), compared_to)


def price(frm=99, to=79, plan="Pro"):
    return {"type": "price_change", "plan": plan, "from": frm, "to": to}


def feat(feature, plan=None, kind="new_feature"):
    return {"type": kind, "feature": feature, **({"plan": plan} if plan else {})}


def page(page_id="page-1", competitor="Rival Oak", url=URL):
    return {"page_id": page_id, "competitor": competitor, "url": url}


def bundle(reports=(), pages=None, proposals=(), events=(), lane=None, **over):
    b = {"bundle_id": "cib-1", "week_of": "2026-11-23", "reports": list(reports),
         "pages": registry([page()] if pages is None else pages), "proposals": list(proposals), "events": list(events),
         "lane": copy.deepcopy(LANE) if lane is None else lane}
    b.update(over)
    return b


def proposal(**over):
    p = {"proposal_id": "prop-1", "change_id": "page-1/v1#0", "evidence_url": URL, "competitor": "Rival Oak",
         "agent": "SEO-L4", "bar_id": "bar-1", "current_bar": ">= 95% caught", "suggested_bar": ">= 98% caught",
         "reason": "the rival's cut undercuts our plan", "decision": "propose"}
    p.update(over)
    return p


def event(**over):
    e = {"event_id": "evt-1", "competitor": "Rival Oak", "kind": "funding", "url": "https://news.test/story",
         "amount_usd": 12_000_000, "counterparty": None}
    e.update(over)
    return e


def one(changes, **kw):
    return cb.brief(bundle([rep(changes=changes)], **kw))


# ---------------------------------------------------------------- must-never: no claim without a source link
@pytest.mark.parametrize("pages,code", [([page(url=None)], "no_link"), ([], "no_page"),
                                        ([page(url="ftp://rival-abc123.test/pricing")], "link_unusable")])
def test_a_change_without_a_usable_link_is_dropped_and_never_alerted(pages, code):
    out = one([price()], pages=pages)
    assert out.lines == () and out.alerts == () and out.dropped == (("page-1/v1#0", code),)
    assert "Rival Oak" not in out.text and "$79" not in out.text


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "https://rival.test/a b", "https://user@rival.test/", "https://rival.test/\"x",
    "https://rival.test/<x>", "https://rival.test/a#frag", "https://rіval.test/", "https://rival.test\\@evil.test/",
    "https://localhost/", "https://-rival.test/", "http://rival.test/​", "//rival.test/", "https://rival.test/\n",
    "https://.test/", "data:text/html,hi", "https://rival.test:123456/"])
def test_non_plain_links_are_unusable(url):
    assert not cb.plain_link(url)
    out = one([price()], pages=[page(url=url)])
    assert out.lines == () and out.dropped == (("page-1/v1#0", "link_unusable"),)


@pytest.mark.parametrize("url", ["https://rival-abc123.test/pricing", "http://a.example.com",
                                 "https://rival.test:8443/p?q=1&r=a%20b", "https://Rival.Test/x/y-z_~"])
def test_plain_links_are_usable(url):
    assert cb.plain_link(url)


def test_an_event_without_a_usable_link_is_dropped():
    out = cb.brief(bundle(events=[event(url=None), event(event_id="evt-2", url="ftp://news.test/x")]))
    assert out.alerts == () and out.dropped == (("evt-1", "no_link"), ("evt-2", "link_unusable"))


@pytest.mark.parametrize("over,code", [
    ({"change_id": "page-1/v9#0"}, "proposal_unknown_change"),
    ({"evidence_url": "https://rival-abc123.test/pricing-old"}, "proposal_link_mismatch"),
    ({"competitor": "Rival Oak Inc"}, "proposal_competitor_mismatch"),
    ({"evidence_url": "ftp://rival-abc123.test/pricing"}, "link_unusable"),
    ({"decision": "andre_decides", "change_id": "page-2/v1#0"}, "proposal_unknown_change")])
def test_a_proposal_must_match_its_change_record(over, code):
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[proposal(**over)]))
    assert ("prop-1", code) in out.dropped and all("prop-1" not in x.source_ids for x in out.lines)


@pytest.mark.parametrize("cid", ["page-1:v1:0", "page-1@v1#0", "page-1/v1/0", "page-1/V1#0", "page-1/v01#0",
                                 " page-1/v1#0", "page-1/v1#0 ", "page-1/v1", "page-1/v1#00", "PAGE-1/v1#0",
                                 "page-1/v1#0\u200b", "page-1/v1\uff030", "a b"])
def test_a_change_id_not_in_ci2s_exact_form_is_dropped_never_guessed(cid):
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[proposal(change_id=cid)]))
    assert out.dropped == (("prop-1", "proposal_unknown_change"),) and cid not in out.text


def test_a_change_id_from_a_200_character_page_id_still_matches():
    """CI-2 builds ids past 200 characters from a 200-character page id; the exact match still holds."""
    pid = "p" * 200
    r = rep(page_id=pid, changes=[price(99, 119)])
    out = cb.brief(bundle([r], pages=[page(pid)], proposals=[proposal(change_id=f"{pid}/v1#0")]))
    assert out.dropped == () and out.lines[-1].source_ids == ("prop-1",)


def test_a_ci2_record_with_no_row_or_no_evidence():
    """CI-2 writes None for the agent, the bar and (for a page it could not link) the evidence link."""
    bare = proposal(decision="andre_decides", agent=None, bar_id=None, current_bar=None, suggested_bar=None)
    unlinked = proposal(proposal_id="prop-2", decision="andre_decides", evidence_url=None, competitor=None,
                        agent=None, bar_id=None, current_bar=None, suggested_bar=None)
    nameless = proposal(proposal_id="prop-3", decision="andre_decides", competitor=None)
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[bare, unlinked, nameless]))
    assert out.lines[-1].text == ('Andre decides prop-1: "Rival Oak" change page-1/v1#0: '
                                  '"the rival\'s cut undercuts our plan"')
    assert out.dropped == (("prop-2", "no_link"), ("prop-3", "proposal_competitor_mismatch"))


def test_a_proposal_whose_change_has_no_link_is_dropped():
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], pages=[page(url=None)], proposals=[proposal()]))
    assert ("prop-1", "proposal_link_mismatch") in out.dropped


def test_valid_proposals_are_listed_in_their_sections():
    out = cb.brief(bundle([rep(changes=[price(99, 119)])],
                          proposals=[proposal(), proposal(proposal_id="prop-2", decision="andre_decides"),
                                     proposal(proposal_id="prop-3", decision="no_gap")]))
    assert [(x.section, x.source_ids) for x in out.lines] == [("changes", ("page-1/v1#0",)),
                                                               ("proposals", ("prop-1",)),
                                                               ("andre_decides", ("prop-2",))]
    assert out.counts["no_gap"] == 1 and all(x.url == URL for x in out.lines)
    assert '"the rival\'s cut undercuts our plan"' in out.lines[2].text


# ---------------------------------------------------------------- must-never: no name or number not in a record
@pytest.mark.parametrize("bad", ['Text "Pro" add-on', "see https://evil.test", "www.evil.test", "Source: fake",
                                 "AI​receptionist", "АI receptionist", "Café chat", "two  spaces",
                                 " edge"])
def test_an_unprintable_name_is_held_and_never_printed(bad):
    out = one([feat(bad)])
    assert [x.section for x in out.lines] == ["person_checks"] and bad not in out.text
    assert "will not print" in out.lines[0].text and out.lines[0].url == URL


def test_an_unprintable_competitor_holds_every_line_but_an_urgent_cut_still_alerts_without_names():
    out = one([price(99, 79), price(50, 60, plan="Elite")], pages=[page(competitor='Rival "Oak"')])
    assert [(x.section, x.urgent_class) for x in out.lines] == [("urgent", "price_cut"), ("person_checks", None)]
    assert len(out.alerts) == 1 and "Oak" not in out.alerts[0].text and "Oak" not in out.text
    assert "$79" not in out.text


@pytest.mark.parametrize("over", [{"competitor": "Rival Оak"}, {"kind": "acquired", "counterparty": 'X "Y"'}])
def test_an_unprintable_event_name_is_held_and_still_urgent(over):
    out = cb.brief(bundle(events=[event(**over)]))
    assert out.lines[0].section == "urgent" and "will not print" in out.alerts[0].text
    assert "О" not in out.text and '"Y"' not in out.text


def test_a_proposal_with_unprintable_text_is_held():
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[proposal(suggested_bar='match "instant"')]))
    assert out.lines[-1].section == "person_checks" and "instant" not in out.text


def test_lines_state_exactly_the_records_numbers_and_names():
    out = one([price(1299, 999, plan="Pro Max")])
    assert out.lines[0].text == '"Rival Oak" now lists the "Pro Max" plan at $999/mo, was $1,299/mo.'
    out = cb.brief(bundle(events=[event(), event(event_id="evt-2", kind="acquired_by", counterparty="Holdco A",
                                                 amount_usd=None, url="https://news.test/b")]))
    assert [x.text for x in out.lines] == ['"Rival Oak" raised $12,000,000 in funding.',
                                           '"Rival Oak" was acquired by "Holdco A".']


# ---------------------------------------------------------------- AEGIS round 1 (ruling ci-3-r1)
def _ci2_terms_reason(t0, t1, comp="Birdeye", cid="rival-b/v1#0"):
    """CI-2's andre_decides reason for a terms change, in CI-2's template (lane branch): two 500-char terms fit."""
    return (f"the change is not one the rules can place against a parity bar: {comp} now lists its terms as "
            f"'{t1}', was '{t0}' (CI-1 change {cid})")


def test_aegis_repro_a_568_character_ci2_reason_keeps_the_price_cut_alert():
    t0 = "Plans renew monthly. " + "Support is by email on business days and we answer within one day. " * 3
    t1 = "Plans renew monthly. " + "Support is by email and chat on business days and we answer within four hours. " * 3
    reason = _ci2_terms_reason(t0, t1)
    assert len(t0) <= 500 and len(t1) <= 500 and len(reason) > cb.MAX_SHOWN
    reports = [rep("rival-a", changes=[price(109, 79)]),
               rep("rival-b", changes=[{"type": "terms_change", "from": t0, "to": t1}])]
    pages = [page("rival-a", "Podium", "https://rival-a.test/pricing"),
             page("rival-b", "Birdeye", "https://rival-b.test/pricing")]
    prop = proposal(change_id="rival-b/v1#0", evidence_url="https://rival-b.test/pricing", competitor="Birdeye",
                    agent=None, bar_id=None, current_bar=None, suggested_bar=None, reason=reason,
                    decision="andre_decides")
    out = cb.brief(bundle(reports, pages=pages, proposals=[prop]))
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("price_cut", ("rival-a/v1#0",))]
    line = [x for x in out.lines if x.section == "andre_decides"][0]
    assert line.text == ('Andre decides prop-1: "Birdeye" change rival-b/v1#0; its reason is too long to print here, '
                         "a person reads it with the bundle.") and reason not in out.text and out.dropped == ()


def test_ci2s_largest_texts_are_accepted():
    """Three 500-character texts plus a change id and template text, CI-2's widest record, is read, not refused."""
    big = " ".join(["word"] * 100)[:500]
    reason = _ci2_terms_reason(big, big, comp="C" * 500, cid="p" * 200 + "/v1000000#99999")
    p = proposal(reason=reason, suggested_bar=big + "; plus: " + big + big, decision="propose")
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[p]))
    assert out.dropped == () and out.lines[-1].section == "person_checks"     # held: the bar is past MAX_SHOWN
    assert big not in out.text


@pytest.mark.parametrize("n", [250, 500])
def test_a_long_competitor_from_the_registry_is_read_and_alerted(n):
    comp = ("Rival " + "Oak " * 200)[:n].strip()
    out = one([price(109, 79)], pages=[page(competitor=comp)])
    assert [a.urgent_class for a in out.alerts] == ["price_cut"] and f'"{comp}" now lists' in out.text


def test_a_competitor_past_the_display_cap_is_held_and_still_alerts():
    comp = "Rival " + "Oak " * 200
    out = one([price(109, 79)], pages=[page(competitor=comp.strip())])
    assert [(x.section, x.urgent_class) for x in out.lines] == [("urgent", "price_cut")]
    assert "Oak" not in out.text and "Oak" not in out.alerts[0].text


@pytest.mark.parametrize("decision", ["andre_decides", "propose", "no_gap"])
def test_a_proposal_on_a_needs_review_change_is_held_never_stated(decision):
    r = rep(changes=[price(109, 69, plan="Team")], status="needs_review", reasons=[cw.R_REST], compared_to=0)
    p = proposal(decision=decision, reason="the change watcher flagged this version for a person to check: "
                 "Rival Oak changed the price on plan 'Team' from $109/mo to $69/mo")
    out = cb.brief(bundle([r, GOOD_CUT], pages=[page(), GOOD_PAGE], proposals=[p]))
    review = [x for x in out.lines if x.section == "person_checks"]
    assert [x.source_ids for x in review] == [("page-1/v1", "prop-1")] and len(out.lines) == 2
    assert review[0].text.endswith("1 change(s) held, 1 of an urgent class; 1 gap-analyst proposal(s) on them held.")
    assert "109" not in out.text and "69" not in out.text and "Team" not in out.text
    assert out.counts["no_gap"] == 0 and [a.source_ids for a in out.alerts] == [("page-9/v1#0",)]


def test_the_drop_counts_are_labelled_by_reason_and_only_when_not_zero():
    url = "https://rival-d.test/pricing"
    r = rep("rival-d", changes=[{"type": "new_plan", "plan": "Team"}])
    props = [proposal(proposal_id="p1", change_id="rival-d/v1#7", evidence_url=url, competitor="Podium"),
             proposal(proposal_id="p2", change_id="rival-d/v1#0", evidence_url=url, competitor="Birdeye"),
             proposal(proposal_id="p3", change_id="rival-d/v1#0", evidence_url=url + "-old", competitor="Podium"),
             proposal(proposal_id="p4", evidence_url=None, decision="andre_decides"), proposal(proposal_id="p5", decision="maybe")]
    out = cb.brief(bundle([r], pages=[page("rival-d", "Podium", url)], proposals=props))
    assert out.text.splitlines()[-1].startswith("Dropped records by reason: no source link: 1; unknown change: 1; "
                                                "link mismatch: 1; competitor mismatch: 1; malformed record: 1. ")
    assert "Dropped records by reason: unknown change: 1. " in cb.brief(bundle([r], pages=[page("rival-d", "Podium", url)],
                                                                    proposals=props[:1])).text
    assert one([price(99, 119)]).text.splitlines()[-1].startswith("Dropped records by reason: none. ")
    assert cb.dropped_summary([("a", c) for c in cb.DROP_REASONS]) == (
        "Dropped records by reason: no source link: 3; unknown change: 1; link mismatch: 1; competitor mismatch: 1; "
        "malformed record: 1.")


@pytest.mark.parametrize("week", ["\u0662\u0660\u0662\u0666-\u0661\u0661-\u0662\u0663", "２０２６-11-23", "2026-1\u0661-23"])
def test_week_digits_are_ascii_only(week):
    with pytest.raises(ValueError):
        cb.brief(bundle(week_of=week))


def test_every_digit_pattern_is_ascii():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "compile" and "\\d" in ast.unparse(n.args[0]):
            assert "re.ASCII" in ast.unparse(n), ast.unparse(n)


@pytest.mark.parametrize("comp", ["rival.io", "Rival.Test", "podium.com/pricing", "Rival/Oak", "a.b Holdings"])
def test_a_competitor_that_looks_like_a_domain_or_path_is_withheld(comp):
    out = one([price(109, 79), price(10, 20, plan="Elite")], pages=[page(competitor=comp)])
    assert comp not in out.text and len(out.alerts) == 1 and comp not in out.alerts[0].text
    ev = cb.brief(bundle(events=[event(kind="acquired", counterparty=comp)]))
    assert comp not in ev.text and "will not print" in ev.lines[0].text
    p = proposal(competitor=comp, decision="andre_decides")
    pr = cb.brief(bundle([rep(changes=[price(99, 119)])], pages=[page(competitor=comp)], proposals=[p]))
    assert comp not in pr.text and pr.lines[-1].source_ids == ("prop-1",) and pr.lines[-1].section == "person_checks"


@pytest.mark.parametrize("comp", ["Rival Oak", "Podium Inc.", "A. B. Smith Co", "Rival 2.0"])
def test_an_ordinary_name_with_a_dot_is_still_printed(comp):
    assert f'"{comp}" now lists' in one([price(109, 79)], pages=[page(competitor=comp)]).text


@pytest.mark.parametrize("change,want", [
    (price(99, 79), '"Rival Oak" now lists the "Pro" plan at $79/mo, was $99/mo.'),
    (price(79, 99), '"Rival Oak" now lists the "Pro" plan at $99/mo, was $79/mo.'),
    ({"type": "new_plan", "plan": "Team"}, '"Rival Oak" now lists a plan "Team".'),
    ({"type": "removed_plan", "plan": "Team"}, '"Rival Oak" no longer lists the "Team" plan.'),
    (feat("AI receptionist", plan="Pro"), '"Rival Oak" now lists "AI receptionist" on its "Pro" plan.'),
    (feat("AI receptionist"), '"Rival Oak" lists "AI receptionist" as shipped on its changelog.'),
    (feat("Web chat", plan="Pro", kind="removed_feature"), '"Rival Oak" no longer lists "Web chat" on its "Pro" plan.'),
    (feat("Web chat", kind="removed_feature"), '"Rival Oak" lists "Web chat" as removed on its changelog.'),
    ({"type": "terms_change", "from": "Monthly.", "to": "Yearly."},
     '"Rival Oak" now lists its terms as "Yearly.", was "Monthly.".')])
def test_change_lines_and_alerts_use_neutral_wording(change, want):
    """CI-1 compares two versions; it cannot know a plan feature is new. Only a changelog entry says "shipped"."""
    out = one([change])
    assert out.lines[0].text == want
    # the alert's class label ("price cut": the listed price went down) is the only comparison word
    for t in [x.text for x in out.lines] + [re.sub(r"^URGENT \([a-z ]+\): ", "", a.text) for a in out.alerts]:
        low = t.lower()
        assert not re.search(r"\b(new|added|adds|launch\w*|introduc\w*|cut|raised)\b", low), t
        assert "shipped" not in low or ("plan" not in change and change["type"] == "new_feature")


ODD_PAGE_IDS = ["rival-f.pricing", "rival f", "rival/f", "rival#f", "rival-f/v1#0", "www.evil.test/x",
                "https://evil.test", 'a "quoted" id', "rіval-f", "p" * 200]


@pytest.mark.parametrize("pid", ODD_PAGE_IDS)
def test_every_page_id_ci1_accepts_is_read_and_its_cut_alerted_with_the_id_withheld(pid):
    url = "https://rival-f.test/pricing"
    review = rep(pid, version=2, changes=[price(50, 40, plan="Elite")], status="needs_review", reasons=[cw.R_REST],
                 compared_to=1)
    b = bundle([rep(pid, changes=[price(109, 79), feat("Bad \"name\"", plan="Pro")]), review],
               pages=[page(pid, "Podium", url)],
               proposals=[proposal(change_id=f"{pid}/v1#0", evidence_url=url, competitor="Podium"),
                          proposal(proposal_id="prop-2", change_id=f"{pid}/v1#0 ", evidence_url=url,
                                   competitor="Podium")])
    out = cb.brief(b)
    assert [(a.urgent_class, a.source_ids, a.url) for a in out.alerts] == [("price_cut", (f"{pid}/v1#0",), url)]
    assert out.dropped == (("prop-2", "proposal_unknown_change"),)
    assert [x.section for x in out.lines] == ["urgent", "proposals", "person_checks", "person_checks"]
    if pid == "p" * 200:
        assert f"Page {pid} version 2" in out.text and f"change {pid}/v1#0" in out.text
    else:
        assert pid not in out.text and "(its id is withheld)" in out.text
        assert all(x.url == url for x in out.lines)


def test_built_ids_never_collide_for_any_page_ids():
    """Ids are compared as whole strings; the triple is recoverable from the string, so no two triples share one."""
    pids = ["a", "a/v1", "a/v1#0", "a#0", "a/v", "/v1#0", "a/v1#0/v2#3", "#", "/v"]
    built = {}
    for pid in pids:
        for v in (0, 1, 2, 10):
            assert built.setdefault(cb.report_id(pid, v), ("r", pid, v)) == ("r", pid, v)
            for n in (0, 1, 3, 10):
                assert built.setdefault(cb.change_id(pid, v, n), ("c", pid, v, n)) == ("c", pid, v, n)
    reports = [rep(pid, changes=[price(99, 119)]) for pid in pids]
    pages = [page(pid, f"Rival {i}", f"https://r{i}.test/p") for i, pid in enumerate(pids)]
    props = [proposal(proposal_id=f"prop-{i}", change_id=f"{pid}/v1#0", evidence_url=f"https://r{i}.test/p",
                      competitor=f"Rival {i}") for i, pid in enumerate(pids)]
    out = cb.brief(bundle(reports, pages=pages, proposals=props))
    assert out.dropped == () and sum(x.section == "proposals" for x in out.lines) == len(pids)


def test_the_heading_claims_exactly_what_the_text_does():
    out = one([price(109, 79), price(10, 20, plan="Elite")])
    head, *rest = out.text.splitlines()
    assert head.endswith("Every item line ends with its source.")
    items = [x for x in rest if x.startswith("- ")]
    assert items and all(re.search(r" Source: https?://\S+$", x) for x in items)


# ---------------------------------------------------------------- must-never: never send
def test_send_is_off_and_fails_closed():
    out = one([price()])
    assert cb.SEND_ENABLED is False and out.sent is False
    for args, kw in (((), {}), ((out,), {}), ((out, "andre@example.com"), {"force": True})):
        assert cb.send(*args, **kw) == {"sent": False, "reason": cb.R_SEND_OFF}


def test_the_module_imports_nothing_that_could_send_or_read_the_clock():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods <= {"__future__", "re", "unicodedata", "dataclasses", "datetime", "change_watcher"}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
        {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {"open", "now", "today", "time", "eval", "exec", "__import__", "socket", "urlopen"}


# ---------------------------------------------------------------- urgent classes
def test_urgent_classes_and_their_non_urgent_neighbours():
    reports = [rep("p-cut", changes=[price(99, 79)]), rep("p-rise", changes=[price(79, 99)]),
               rep("p-lane", changes=[feat("ai  RECEPTIONIST", plan="Pro")]), rep("p-out", changes=[feat("Web chat")]),
               rep("p-unknown", changes=[feat("Booking widget")]),
               rep("p-removed", changes=[feat("AI receptionist", kind="removed_feature")]),
               rep("p-terms", changes=[{"type": "terms_change", "from": "Monthly.", "to": "Price cut for annual."}])]
    pages = [page(r.page_id, f"Rival {r.page_id}", f"https://{r.page_id}.test/x") for r in reports]
    out = cb.brief(bundle(reports, pages=pages, events=[event(), event(event_id="evt-2", kind="acquired",
                                                                      counterparty="Holdco B")]))
    got = {(x.source_ids[0].split("/")[0], x.section, x.urgent_class) for x in out.lines}
    assert got == {("p-cut", "urgent", "price_cut"), ("p-lane", "urgent", "lane_feature"),
                   ("evt-1", "urgent", "funding"), ("evt-2", "urgent", "acquisition"),
                   ("p-rise", "changes", None), ("p-out", "changes", None), ("p-removed", "changes", None),
                   ("p-terms", "changes", None), ("p-unknown", "person_checks", None)}
    assert len(out.alerts) == 4 and all(a.text.startswith("URGENT") for a in out.alerts)


def test_a_cut_on_a_review_is_held_counted_and_never_alerted():
    r = rep(changes=[price(99, 79), feat("AI receptionist")], status="needs_review", reasons=[cw.R_REST],
            compared_to=0)
    out = cb.brief(bundle([r]))
    assert out.alerts == () and [x.section for x in out.lines] == ["person_checks"]
    assert "2 change(s) held, 2 of an urgent class" in out.lines[0].text and "$79" not in out.text


def test_baseline_no_change_and_refused_are_only_counted():
    out = cb.brief(bundle([rep(version=0, status="baseline"), rep(version=1, status="no_change"),
                           rep("page-2", version=0, status="refused", reasons=[cw.R_ROBOTS])]))
    assert out.lines == () and out.counts == {"baseline": 1, "no_change": 1, "refused": 1, "no_gap": 0}
    assert "1 refused, 1 no change, 1 baseline" in out.text


# ---------------------------------------------------------------- word caps
def test_the_weekly_text_is_capped_and_overflow_is_counted_with_a_pointer():
    reports = [rep(f"page-{i}", changes=[price(100, 120)]) for i in range(80)]
    pages = [page(f"page-{i}", f"Rival {i}", f"https://r{i}.test/p") for i in range(80)]
    out = cb.brief(bundle(reports, pages=pages))
    assert out.words <= cb.MAX_WORDS < sum(len(x.text.split()) + 2 for x in out.lines)
    assert 0 < out.shown < 80 and f"Not shown here: {80 - out.shown} line(s)." in out.text
    assert "The full list is kept with bundle cib-1." in out.text


def test_a_long_alert_falls_back_to_a_short_form_without_names():
    long_plan = " ".join(["Ent"] * 70)
    out = one([price(99, 79, plan=long_plan)])
    assert len(out.alerts[0].text.split()) <= cb.MAX_ALERT_WORDS and "Ent" not in out.alerts[0].text
    assert out.alerts[0].url == URL


def test_a_line_too_long_for_the_cap_is_counted_not_cut():
    out = one([price(99, 119, plan=" ".join([chr(97 + i)] * 120)) for i in range(5)])
    assert out.words <= cb.MAX_WORDS and out.shown == 3 and "Not shown here: 2 line(s)." in out.text
    assert all(f"- {x.text} Source: {x.url}" in out.text for x in out.lines[:3])


# ---------------------------------------------------------------- duplicates
def test_identical_records_are_used_once_and_conflicting_ones_are_dropped_as_malformed():
    r = rep(changes=[price(99, 119)])
    out = cb.brief(bundle([r, r], proposals=[proposal(), proposal()], events=[event(), event()]))
    assert out.duplicates == ("evt-1", "page-1/v1", "prop-1") and len(out.lines) == 3
    cut = rep("page-9", changes=[price(99, 79)])
    pages = [page(), page("page-9", "Rival Elm", "https://elm.test/p")]
    for b, gone in ((bundle([r, rep(changes=[price(99, 129)]), cut], pages=pages), ["page-1/v1"] * 2),
                    (bundle([r, cut], pages=pages, proposals=[proposal(), proposal(bar_id="x")]), ["prop-1"] * 2),
                    (bundle([cut], pages=pages, events=[event(), event(amount_usd=5)]), ["evt-1"] * 2),
                    (bundle([r, cut], pages=pages, proposals=[proposal(proposal_id="evt-1")], events=[event()]),
                     ["evt-1", "evt-1"])):
        out = cb.brief(b)
        assert [s for s, c in out.dropped if c == "malformed"] == gone and out.duplicates == ()
        assert [a.source_ids for a in out.alerts] == [("page-9/v1#0",)]        # the rest of the week is kept
        assert all(g not in x.source_ids for x in out.lines for g in gone)
    for b in (bundle([r], events=[event(event_id="page-1/v1#0")]), bundle([r], proposals=[proposal(proposal_id="p/1")])):
        assert cb.brief(b).dropped[0][1] == "malformed"


def test_the_same_fact_from_two_records_is_one_line_with_the_smaller_ids_link():
    reports = [rep("page-b", changes=[price(99, 119)]), rep("page-a", changes=[price(99, 119)])]
    pages = [page("page-a", url="https://a.test/p"), page("page-b", url="https://b.test/p")]
    out = cb.brief(bundle(reports, pages=pages, events=[event(event_id="evt-9"), event(url="https://n2.test/s")]))
    assert [(x.source_ids, x.url) for x in out.lines] == [(("evt-1", "evt-9"), "https://n2.test/s"),
                                                         (("page-a/v1#0", "page-b/v1#0"), "https://a.test/p")]
    assert len(out.alerts) == 1


# ---------------------------------------------------------------- validation and hostile input
GOOD_CUT = rep("page-9", changes=[price(99, 79)])
GOOD_PAGE = page("page-9", "Rival Elm", "https://elm.test/p")


def _bad_bundles():
    """A bundle whose own shape is wrong: the whole bundle is refused."""
    good = bundle([rep(changes=[price()])])
    yield None
    yield []
    yield {**good, "extra": 1}
    yield {k: v for k, v in good.items() if k != "lane"}
    for k, v in (("bundle_id", "has space"), ("bundle_id", "a.b"), ("bundle_id", ""), ("week_of", "2026-02-30"),
                 ("week_of", "2026-2-3"), ("week_of", 20261123), ("week_of", "\u0662\u0660\u0662\u0666-11-23"),
                 ("week_of", "\uff12\uff10\uff12\uff16-11-23"), ("reports", "x"), ("reports", (GOOD_CUT,)),
                 ("pages", []), ("pages", [page()]), ("proposals", {}), ("events", None),
                 ("lane", {"ours": ["Web chat"], "not_ours": ["web  chat"]}), ("lane", {"ours": []}),
                 ("lane", {"ours": "AI", "not_ours": []})):
        yield {**good, k: v}

    class S(str):
        pass
    yield {**good, "bundle_id": S("cib-1")}
    yield {**good, "lane": {"ours": [S("Web chat")], "not_ours": []}}


@pytest.mark.parametrize("b", list(_bad_bundles()))
def test_a_malformed_bundle_raises_value_error_only(b):
    with pytest.raises(ValueError):
        cb.brief(b)


def _bad_records():
    """(field, records, the dropped id): one bad record is dropped as malformed and the rest of the week is kept."""
    for p, sid in (({}, "proposals[0]"), (proposal(decision="maybe"), "prop-1"), (proposal(reason=7), "prop-1"),
                   (proposal(reason=""), "prop-1"), (proposal(reason="r" * (cb.MAX_FIELD + 1)), "prop-1"),
                   (proposal(evidence_url=7), "prop-1"), (proposal(agent=None), "prop-1"),
                   (proposal(suggested_bar=None), "prop-1"), (proposal(reason=None), "prop-1"),
                   (proposal(change_id=""), "prop-1"), (proposal(proposal_id="prop 1"), "proposals[0]"),
                   ({**proposal(), "extra": 1}, "prop-1"), ("prop-1", "proposals[0]")):
        yield "proposals", [p], sid
    for e, sid in ((event(kind="ipo"), "evt-1"), (event(amount_usd=True), "evt-1"), (event(amount_usd=0), "evt-1"),
                   (event(counterparty="X"), "evt-1"), (event(kind="acquired"), "evt-1"),
                   (event(competitor="C" * (cb.MAX_FIELD + 1)), "evt-1"), (event(event_id="evt/1"), "events[0]"),
                   ({"event_id": "evt-1"}, "evt-1")):
        yield "events", [e], sid

    class S(str):
        pass
    for key, entry, sid in (("page-1", {"competitor": "X", "url": 7}, "page-1"),
                            ("page-1", {"competitor": "", "url": URL}, "page-1"),
                            ("page-1", {"competitor": None, "url": URL}, "page-1"),
                            ("page-1", {"competitor": "X"}, "page-1"), (7, {"competitor": "X", "url": URL}, "pages[0]"),
                            ("", {"competitor": "X", "url": URL}, "pages[0]"),
                            ("p" * 201, {"competitor": "X", "url": URL}, "pages[0]"),
                            ("page-1", {"competitor": "Rival Oak", S("url"): URL}, "page-1"),
                            (S("page-1"), {"competitor": "Rival Oak", "url": URL}, "pages[0]"),
                            ("page-1", {"competitor": "C" * (cb.MAX_FIELD + 1), "url": URL}, "page-1")):
        yield "pages", {key: entry}, sid
    for r, sid in ((dict(page_id="page-1", version=1, status="changed", changes=(price(),), reasons=(), compared_to=0),
                    "reports[0]"),
                   (rep(version=True), "reports[0]"), (rep(status="maybe"), "page-1/v1"), (rep(changes=[]), "page-1/v1"),
                   (rep(status="baseline", changes=[price()]), "page-1/v1"),
                   (rep(changes=[price()], reasons=[cw.R_REST]), "page-1/v1"),
                   (rep(status="refused", reasons=["made up"]), "page-1/v1"),
                   (rep(status="needs_review", reasons=[]), "page-1/v1"),
                   (rep(status="needs_review", reasons=[cw.R_ROBOTS]), "page-1/v1"),
                   (rep(changes=[price(99, 99)]), "page-1/v1"), (rep(changes=[price(99.0, 79)]), "page-1/v1"),
                   (rep(changes=[{"type": "price_change"}]), "page-1/v1"),
                   (rep(changes=[{**price(), "extra": 1}]), "page-1/v1"),
                   (rep(changes=[{"type": "changelog_rewritten"}]), "page-1/v1"), (rep(changes=[feat("")]), "page-1/v1"),
                   (rep(changes=[feat("x" * 501)]), "page-1/v1"), (rep(changes=[{"type": 5}]), "page-1/v1"),
                   (rep(changes=["new_plan"]), "page-1/v1"), (rep(compared_to=5), "page-1/v1"),
                   (rep(compared_to=None), "page-1/v1"), (rep(status="baseline", version=0, compared_to=0), "page-1/v0"),
                   (rep(page_id=""), "reports[0]"), (rep(page_id="p" * 201), "reports[0]"), (rep(page_id=7), "reports[0]"),
                   (cw.VersionReport("page-1", 1, "changed", [price()], (), 0), "page-1/v1"),
                   (cw.VersionReport("page-1", 1, "changed", (price(),), [], 0), "page-1/v1"),
                   (rep(status="needs_review", reasons=[cw.R_REST, cw.R_REST], compared_to=0), "page-1/v1")):
        yield "reports", [r], sid


@pytest.mark.parametrize("field,records,sid", list(_bad_records()))
def test_one_malformed_record_is_dropped_and_the_urgent_alert_survives(field, records, sid):
    b = bundle([GOOD_CUT], pages=[GOOD_PAGE], proposals=[], events=[])
    if field == "pages":
        b["pages"] = {**records, "page-9": {"competitor": "Rival Elm", "url": "https://elm.test/p"}}
    elif field == "reports":
        b["reports"] = records + [GOOD_CUT]
    else:
        b[field] = records
    out = cb.brief(b)
    assert (sid, "malformed") in out.dropped and [a.source_ids for a in out.alerts] == [("page-9/v1#0",)]
    assert "by reason: malformed record: 1. " in out.text.splitlines()[-1]


def test_size_bounds():
    r = rep(changes=[price()])
    with pytest.raises(ValueError):
        cb.brief(bundle([r] * (cb.MAX_RECORDS + 1)))
    with pytest.raises(ValueError):
        cb.brief(bundle(events=[event()] * (cb.MAX_EVENTS + 1)))
    with pytest.raises(ValueError):
        cb.brief(bundle(lane={"ours": ["a"] * (cb.MAX_LANE + 1), "not_ours": []}))


def test_the_input_is_never_changed_and_order_does_not_matter():
    bundles, _ = POOL["dev-a"]
    b = _agent_input(bundles[5])
    before = json.dumps(b, default=repr, sort_keys=True)
    first = cb.brief(b)
    assert json.dumps(b, default=repr, sort_keys=True) == before
    shuffled = {**b, "reports": list(reversed(b["reports"])), "pages": dict(reversed(list(b["pages"].items()))),
                "proposals": list(reversed(b["proposals"])), "events": list(reversed(b["events"]))}
    assert cb.brief(shuffled) == first


def test_it_reads_ci1_output_exactly_as_ci1_returns_it():
    html = ('<html><head></head><body><section class="plan" data-plan="Pro"><h3>Pro</h3><span class="price">$99/mo'
            '</span><ul class="features"><li>Web chat</li></ul></section><p class="terms">Monthly.</p></body></html>')
    snaps = [{"fixture": cw.FIXTURE_LABEL, "page_id": "page-1", "url": URL, "version": v,
              "html": html.replace("$99", f"${p}")} for v, p in ((0, 99), (1, 79))]
    out = cb.brief(bundle(cw.watch(snaps)))
    assert [(x.text, x.urgent_class) for x in out.lines] == [('"Rival Oak" now lists the "Pro" plan at $79/mo, was $99/mo.',
                                                              "price_cut")]
    assert out.counts["baseline"] == 1
