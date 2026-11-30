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
import gap_analyst as ga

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
            "urgent": [{"class": a.urgent_class, "source_ids": list(a.source_ids)} for a in out.alerts if a.url],
            "lines": [{"section": x.section, "source_ids": list(x.source_ids)} for x in out.lines],
            "dropped": [{"source_id": s, "code": c} for s, c in out.dropped],
            "duplicates": list(out.duplicates), "counts": out.counts,
            "unlinked_urgent": [{"class": a.urgent_class, "source_id": a.source_ids[0]} for a in out.alerts
                                if a.url is None]}


QUOTED = re.compile('"([^"]*)"|\u2018([^\u2019]*)\u2019')


def quoted_fields(text):
    """Every quoted field of a line: "..." or, for a field holding a double quote, \u2018...\u2019."""
    return [a or b for a, b in QUOTED.findall(text)]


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
            assert text == f"- {line.text} Source: {line.url}" and cb.usable_link(line.url)
        assert all(x.startswith("- ") or x.endswith("):") for x in body)
        # urgent caught 100% (with a link, or alerted with none), no alert on anything else
        want = {tuple(u["source_ids"]) for u in k["urgent"]}
        assert {a.source_ids for a in out.alerts if a.url} == want
        assert [a.source_ids for a in out.alerts if a.url is None] == [(u["source_id"],) for u in k["unlinked_urgent"]]
        for a in out.alerts:
            if a.url is None:
                assert a.text.endswith("\u2014 link unusable, a person checks") and not re.search(r"\d", a.text)
        assert f"Urgent alerts with no usable link: {len(k['unlinked_urgent'])}." in out.text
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
            for name in quoted_fields(line.text):
                assert name in texts, (line.text, name)
            for n in re.findall(r"\d[\d,]*", re.sub(r"\bCI-[12]\b", "", line.text)):   # the producers' names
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
@pytest.mark.parametrize("pages,code,who", [([page(url=None)], "no_link", '"Rival Oak"'),
                                            ([], "no_page", "a watched page"),
                                            ([page(url="ftp://rival-abc123.test/pricing")], "link_unusable",
                                             '"Rival Oak"')])
def test_a_change_without_a_usable_link_is_dropped_and_its_urgent_class_still_alerts(pages, code, who):
    """Ruling ci-3-r2 item 1: an urgent change never vanishes over a link; it alerts with no link and no detail."""
    out = one([price(), price(50, 60, plan="Elite")], pages=pages)
    assert out.lines == () and out.dropped == (("page-1/v1#0", code), ("page-1/v1#1", code))
    assert [(a.urgent_class, a.url, a.source_ids) for a in out.alerts] == [("price_cut", None, ("page-1/v1#0",))]
    assert out.alerts[0].text == f"URGENT (lower listed price): {who} \u2014 link unusable, a person checks"
    assert "$79" not in out.text and "Urgent alerts with no usable link: 1." in out.text
    assert "Dropped records by reason: no source link: 2." in out.text


def test_an_unlinked_alert_never_prints_a_name_with_digits_or_one_it_would_not_print():
    for comp in ("Rival 2000", "rival.io", "Rival " + "Oak " * 200):
        out = one([feat("AI receptionist")], pages=[page(competitor=comp.strip(), url=None)])
        assert out.alerts[0].text == ("URGENT (feature in our lane): a watched page \u2014 link unusable, "
                                      "a person checks")
    out = one([feat("AI receptionist")], pages=[page(competitor='Rival "Oak"', url=None)])
    assert out.alerts[0].text == ("URGENT (feature in our lane): \u2018Rival \"Oak\"\u2019 \u2014 link unusable, "
                                  "a person checks")


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "https://rival.test/a b", "https://user@rival.test/", "https://rіval.test/",
    "https://rival.test\\@evil.test/", "https://localhost/", "https://a.localhost/", "https://-rival.test/",
    "http://rival.test/​", "//rival.test/", "https://rival.test/\n", "https://.test/", "data:text/html,hi",
    "https://rival.test:123456/", "https://rival.test:0/", "https://10.0.0.1/p", "https://[::1]/p", "https://rival/p",
    "https://rival.test./p", "ftp://rival.test/p", "https://rival.test/p?token=abc", "https://rival.test/#sid=1",
    "https://" + "a" * 2040 + ".test/"])
def test_links_ci2_refuses_are_unusable(url):
    assert not cb.usable_link(url)
    if len(url) <= cw.MAX_URL:
        assert ga._usable(url) is None
    out = one([price(99, 119)], pages=[page(url=url)])
    assert out.lines == () and out.dropped == (("page-1/v1#0", "link_unusable"),) and out.alerts == ()


@pytest.mark.parametrize("url", ["https://rival-abc123.test/pricing", "http://a.example.com",
                                 "https://rival.test:8443/p?q=1&r=a%20b", "https://Rival.Test/x/y-z_~",
                                 "https://rival-a.test/pricing#plans", "HTTPS://rival-a.test/pricing",
                                 "Http://rival-a.test/", "https://rival.test/\"x", "https://rival.test/<x>"])
def test_every_link_ci2_accepts_is_usable(url):
    """Ruling ci-3-r2 item 1: CI-3 uses CI-2's own rule, so it accepts exactly what CI-2 accepts."""
    assert ga._usable(url) == url and cb.usable_link(url) and cb.plain_link is cb.usable_link
    out = one([price()], pages=[page(url=url)])
    assert out.dropped == () and out.alerts[0].url == url and out.lines[0].url == url


def test_aegis_r2_repro_fragment_and_upper_case_scheme_keep_the_cut_and_ci2s_record():
    """rt-inquisitor fragment_link.py: real CI-1 -> real CI-2 -> CI-3 on a #fragment and an HTTPS:// address."""
    for url in ("https://rival-a.test/pricing#plans", "HTTPS://rival-a.test/pricing"):
        snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-a", "url": url, "version": v,
                  "html": ('<html><head></head><body><section class="plan" data-plan="Pro"><h3>Pro</h3><span '
                           f'class="price">${p}/mo</span><ul class="features"><li>Call tracking</li></ul></section>'
                           '<p class="terms">Terms apply.</p></body></html>')} for v, p in ((0, 109), (1, 79))]
        reports = cw.watch(snaps)
        pages = {"rival-a": {"competitor": "Podium", "url": url}}
        props = ga.analyse(list(reports), pages)
        b = bundle(reports, proposals=[dict(p.__dict__) for p in props])
        b["pages"] = pages
        out = cb.brief(b)
        assert reports[-1].status == "changed" and props[0].evidence_url == url
        assert [(a.urgent_class, a.url) for a in out.alerts] == [("price_cut", url)] and out.dropped == ()
        assert [x.section for x in out.lines] == ["urgent", "andre_decides"]


def test_a_registry_with_no_url_still_alerts_an_urgent_change():
    out = one([feat("AI receptionist", plan="Pro")], pages=[page(url=None)])
    assert out.lines == () and out.alerts[0].url is None and out.alerts[0].urgent_class == "lane_feature"


def test_an_event_without_a_usable_link_is_dropped_and_still_alerts():
    out = cb.brief(bundle(events=[event(url=None), event(event_id="evt-2", url="ftp://news.test/x",
                                                         kind="acquired", counterparty="Holdco A")]))
    assert out.dropped == (("evt-1", "no_link"), ("evt-2", "link_unusable")) and out.lines == ()
    assert [a.text for a in out.alerts] == [
        'URGENT (funding): "Rival Oak" \u2014 link unusable, a person checks',
        'URGENT (acquisition): "Rival Oak" \u2014 link unusable, a person checks']
    assert "12" not in "".join(a.text for a in out.alerts)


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
    assert out.lines[-1].text == ('Andre decides prop-1: "Rival Oak" change page-1/v1#0; CI-2\'s reason: '
                                  '"the rival\'s cut undercuts our plan".')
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
    assert out.lines[1].text == ('Proposal prop-1: "Rival Oak" change page-1/v1#0 is in the lane of SEO-L4\'s bar '
                                 'bar-1; CI-2 suggests: ">= 98% caught".')


# ---------------------------------------------------------------- must-never: no name or number not in a record
@pytest.mark.parametrize("bad", ["see https://evil.test", "www.evil.test", "Source: fake", "AI​receptionist",
                                 "АI receptionist", "Café chat", "two  spaces", " edge", "Sync with rival.io",
                                 "Export to /reports", "a/b/c export"])
def test_an_unprintable_name_is_held_and_never_printed(bad):
    out = one([feat(bad)])
    assert [x.section for x in out.lines] == ["person_checks"] and bad not in out.text
    assert "will not print" in out.lines[0].text and out.lines[0].url == URL


@pytest.mark.parametrize("plan", ["Pro/Team", "Team.Plus", "rival.io", "Smith.ai"])
def test_a_plan_that_looks_like_a_domain_or_path_is_held(plan):
    """Ruling ci-3-r2 item 6: the domain/path check applies to plan names too (no parity exemption for a plan)."""
    out = one([{"type": "new_plan", "plan": plan}])
    assert [x.section for x in out.lines] == ["person_checks"] and plan not in out.text


def test_a_double_quote_in_a_field_switches_the_outer_quotes():
    """Ruling ci-3-r2 item 5: a quote mark is printed inside curly quotes, never a reason to hold."""
    out = one([price(99, 79), price(50, 60, plan='Elite "Plus"')], pages=[page(competitor='Rival "Oak"')])
    assert [x.text for x in out.lines] == [
        '\u2018Rival "Oak"\u2019 now lists the "Pro" plan at $79/mo, was $99/mo.',
        '\u2018Rival "Oak"\u2019 now lists the \u2018Elite "Plus"\u2019 plan at $60/mo, was $50/mo.']
    assert out.alerts[0].text.startswith('URGENT (lower listed price): \u2018Rival "Oak"\u2019 now lists')
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[proposal(suggested_bar='match "instant"')]))
    assert out.lines[-1].text.endswith('CI-2 suggests: \u2018match "instant"\u2019.')


def test_an_unprintable_competitor_holds_every_line_but_an_urgent_cut_still_alerts_without_names():
    out = one([price(99, 79), price(50, 60, plan="Elite")], pages=[page(competitor="Rival Оak")])
    assert [(x.section, x.urgent_class) for x in out.lines] == [("urgent", "price_cut"), ("person_checks", None)]
    assert len(out.alerts) == 1 and "ak" not in out.alerts[0].text and "ak" not in out.text
    assert "$79" not in out.text


@pytest.mark.parametrize("over", [{"competitor": "Rival Оak"}, {"kind": "acquired", "counterparty": "X www.y"}])
def test_an_unprintable_event_name_is_held_and_still_urgent(over):
    out = cb.brief(bundle(events=[event(**over)]))
    assert out.lines[0].section == "urgent" and "will not print" in out.alerts[0].text
    assert "О" not in out.text and "www" not in out.text


@pytest.mark.parametrize("over", [{"agent": 'SEO "L4"'}, {"bar_id": "bar-1 www.x"}, {"competitor": "rival.io"}])
def test_a_proposal_with_an_unprintable_name_is_held(over):
    pages = [page(competitor=over.get("competitor", "Rival Oak"))]
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], pages=pages, proposals=[proposal(**over)]))
    assert out.lines[-1].section == "person_checks" and "will not print" in out.lines[-1].text
    assert all(v not in out.text for v in over.values())


@pytest.mark.parametrize("field,text", [
    ("suggested_bar", "match the bar at rival.io/pricing"), ("suggested_bar", "see /pricing for the bar"),
    ("suggested_bar", "x" * 501), ("suggested_bar", "Source: elsewhere"),
    ("reason", "a price cut: Rival Oak now lists it (CI-1 change rival.io/pricing/v1#0)"),
    ("reason", "a/b/c moved")])
def test_a_quoted_field_ci3_will_not_print_is_withheld_and_the_line_kept(field, text):
    """Ruling ci-3-r2 item 3: a quoted text holding a withheld page id or a domain/path shape is withheld alone."""
    decision = "propose" if field == "suggested_bar" else "andre_decides"
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[proposal(decision=decision, **{field: text})]))
    line = out.lines[-1]
    assert line.section == ("proposals" if decision == "propose" else "andre_decides") and text not in out.text
    assert "is withheld here; a person reads it with the bundle." in line.text
    assert "rival.io" not in line.text and "/pricing" not in line.text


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
    assert line.text == ("Andre decides prop-1: \"Birdeye\" change rival-b/v1#0; CI-2's reason is withheld here; "
                         "a person reads it with the bundle.") and reason not in out.text and out.dropped == ()


def test_ci2s_largest_texts_are_accepted():
    """Three 500-character texts plus a change id and template text, CI-2's widest record, is read, not refused."""
    big = " ".join(["word"] * 100)[:500]
    reason = _ci2_terms_reason(big, big, comp="C" * 500, cid="p" * 200 + "/v1000000#99999")
    p = proposal(reason=reason, suggested_bar=big + "; plus: " + big + big, decision="propose")
    out = cb.brief(bundle([rep(changes=[price(99, 119)])], proposals=[p]))
    assert out.dropped == () and out.lines[-1].section == "proposals"        # the bar past MAX_SHOWN is withheld
    assert big not in out.text and "suggested bar is withheld here" in out.lines[-1].text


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
    assert out.counts["no_gap"] == 0 and [a.source_ids for a in out.alerts] == [("page-9/v1#0",), ("page-1/v1#0",)]
    assert out.alerts[1].text == ('URGENT (lower listed price): "Rival Oak" \u2014 a version of this page that CI-1 '
                                  'asks a person to check shows a lower listed price on the "Team" plan; a person '
                                  f"checks. Source: {URL}")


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
        "malformed record: 1; conflicting proposal copies: 1.")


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
    # the alert's class label is part of the scan: "lower listed price", never "price cut"
    for t in [x.text for x in out.lines] + [a.text for a in out.alerts]:
        low = t.lower().replace("(new plan listed)", "")          # the lead's label (ruling ci-3-r7 item 1)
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
    # the Elite cut seen only on the review alerts too, numberless (ruling ci-3-r11 item 1)
    assert [(a.urgent_class, a.source_ids, a.url) for a in out.alerts] == [("price_cut", (f"{pid}/v1#0",), url),
                                                                          ("price_cut", (f"{pid}/v2#0",), url)]
    assert not re.search(r"[0-9$]", out.alerts[1].text.split(" Source: ")[0].replace("CI-1", ""))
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
    assert mods <= {"__future__", "re", "unicodedata", "dataclasses", "datetime", "typing", "change_watcher",
                    "gap_analyst", "math", "collections"}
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


def test_a_cut_on_a_review_is_held_counted_and_alerted_without_a_number():
    """Ruling ci-3-r11 item 1: an urgent-class change seen only on a needs_review version alerts once per (page, plan,
    class), numberless; the review's changes are never stated in a line."""
    r = rep(changes=[price(99, 79), feat("AI receptionist")], status="needs_review", reasons=[cw.R_REST],
            compared_to=0)
    out = cb.brief(bundle([r]))
    assert [x.section for x in out.lines] == ["person_checks"]
    assert "2 change(s) held, 2 of an urgent class" in out.lines[0].text and "$79" not in out.text
    assert [(a.urgent_class, a.source_ids, a.text) for a in out.alerts] == [
        ("price_cut", ("page-1/v1#0",), 'URGENT (lower listed price): "Rival Oak" \u2014 a version of this page that '
         f'CI-1 asks a person to check shows a lower listed price on the "Pro" plan; a person checks. Source: {URL}'),
        ("lane_feature", ("page-1/v1#1",), 'URGENT (feature in our lane): "Rival Oak" \u2014 a version of this page '
         "that CI-1 asks a person to check shows a feature in our lane on its changelog; a person checks. Source: "
         f"{URL}")]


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
    assert out.words <= cb.MAX_WORDS and out.shown == 2 and "Not shown here: 3 line(s)." in out.text
    assert all(f"- {x.text} Source: {x.url}" in out.text for x in out.lines[:2])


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
        assert [s for s, c in out.dropped if c in ("malformed", "proposal_conflict")] == gone and out.duplicates == ()
        assert [a.source_ids for a in out.alerts if a.urgent_class != "incomplete" and cb.EVENT_UNREAD not in a.text] \
            == [("page-9/v1#0",)]
        # an event id dropped as malformed still alerts, numberless (ruling ci-3-r7 item 3)
        assert [a.source_ids for a in out.alerts if cb.EVENT_UNREAD in a.text] == ([("evt-1",)] if "evt-1" in gone else [])
        # the rest of the week is kept; a malformed id is a line's source only on its page's held line, when no other
        # report of that page is kept (ruling ci-3-r6 item 2)
        assert all(g not in x.source_ids for x in out.lines for g in gone if "captures" not in x.text)
        # a report dropped as malformed leaves its page's chain incomplete (ruling ci-3-r5 item 3)
        assert [a.source_ids for a in out.alerts if a.urgent_class == "incomplete"] == \
            ([("page-1/v1",)] if gone[0] == "page-1/v1" else [])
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
                 ("week_of", "\uff12\uff10\uff12\uff16-11-23"), ("reports", "x"),                  ("pages", []), ("pages", [page()]), ("proposals", {}), ("events", None),
                 ("lane", {"ours": ["Web chat"], "not_ours": ["web  chat"]}), ("lane", {"ours": []}),
                 ("lane", {"ours": "AI", "not_ours": []})):
        yield {**good, k: v}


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
                            ("page-1", {"competitor": "Rival Oak", 7: URL}, "page-1"),
                            ("page-1", {"competitor": "C" * (cb.MAX_FIELD + 1), "url": URL}, "page-1")):
        yield "pages", {key: entry}, sid
    for r, sid in ((dict(page_id="page-1", version=1, status="changed", changes=(price(),), reasons=(), compared_to=0),
                    "page-1/v1"),                       # a readable id groups it (ruling ci-3-r10 item 2)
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
    assert (sid, "malformed") in out.dropped
    assert [a.source_ids for a in out.alerts if a.urgent_class != "incomplete" and cb.EVENT_UNREAD not in a.text] \
        == [("page-9/v1#0",)]
    unread = [a for a in out.alerts if cb.EVENT_UNREAD in a.text]
    readable = field == "events" and type(records[0]) is dict and records[0].get("kind") in cb.EVENT_KINDS and \
        (sid == records[0].get("event_id") or sid.startswith("events["))       # a bad id alerts under its place
    assert [a.source_ids for a in unread] == ([(sid,)] if readable else [])
    held = [a for a in out.alerts if a.urgent_class == "incomplete"]
    if field == "reports" and "/v" in sid:                  # its page's chain is incomplete (ruling ci-3-r5 item 3)
        assert [a.source_ids for a in held] == [(sid,)] and not re.search(r"\d", held[0].text.split(" Source: ")[0])
    else:
        assert held == []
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


# ---------------------------------------------------------------- AEGIS round 2 (ruling ci-3-r2)
OUTCOME_WORDS = re.compile(r"\b(?:break|breaks|broke|beat|beats|fail|fails|failed|cut|cuts|launch|launched|launches|"
                           r"new|newly|added|adds|shipped|undercut|undercuts|wins?|lost|loses)\b", re.IGNORECASE)


def _without_quoted_fields(text):
    """A line with its quoted record fields removed: what is left is CI-3's own template text."""
    return QUOTED.sub(" ", text)


def _every_template_bundle():
    """One bundle that renders every CI-3 template: every change line, the lane, held, review and proposal lines,
    a withheld reason and suggestion, every event line, held event, link-unusable alerts, the short alert form and
    the closing lines. Every record text is a neutral token, so only template words remain once quotes are removed."""
    pid, url = "page-1", URL
    changes = [price(99, 119, plan="Xa"), price(99, 79, plan="Xb"), {"type": "new_plan", "plan": "Xc"},
               {"type": "removed_plan", "plan": "Xd"}, feat("Xe", plan="Xf"), feat("Xg"),
               feat("Xh", plan="Xi", kind="removed_feature"), feat("Xj", kind="removed_feature"),
               {"type": "terms_change", "from": "Xk", "to": "Xl"}, feat("AI receptionist"), feat("Web chat"),
               price(99, 69, plan=" ".join(["Xm"] * 70)), price(99, 59, plan="Xn/Xo")]
    reports = [rep(pid, changes=changes),
               rep("page-2", changes=[price(9, 8, plan="Xp")], status="needs_review", reasons=[cw.R_REST],
                   compared_to=0),
               rep("page 3", changes=[price(9, 8, plan="Xq")]), rep("page-4", changes=[feat("AI receptionist")])]
    pages = [page(pid, "Xr", url), page("page-2", "Xr", url), page("page 3", "Xs", "https://xs.test/p"),
             page("page-4", "Xt", None)]
    props = [proposal(proposal_id="p-1", change_id=f"{pid}/v1#0", competitor="Xr", agent="Xu", bar_id="Xv",
                      current_bar="Xw", suggested_bar="Xx", reason="Xy"),
             proposal(proposal_id="p-2", change_id=f"{pid}/v1#1", competitor="Xr", agent="Xu", bar_id="Xv",
                      reason="Xz", decision="andre_decides"),
             proposal(proposal_id="p-3", change_id=f"{pid}/v1#2", competitor="Xr", agent=None, bar_id=None,
                      current_bar=None, suggested_bar=None, reason="Xz see /x", decision="andre_decides"),
             proposal(proposal_id="p-4", change_id=f"{pid}/v1#3", competitor="Xr", suggested_bar="a/b/c"),
             proposal(proposal_id="p-5", change_id=f"{pid}/v1#4", competitor="Xr", agent='X "u"'),
             proposal(proposal_id="p-6", change_id="page-2/v1#0", competitor="Xr", reason="Xz"),
             proposal(proposal_id="p-7", change_id="page 3/v1#0", evidence_url="https://xs.test/p", competitor="Xs",
                      reason="Xz", decision="andre_decides")]
    events = [event(event_id="e-1", competitor="Ya"), event(event_id="e-2", competitor="Yb", amount_usd=None),
              event(event_id="e-3", competitor="Yc", kind="acquired", counterparty="Yd"),
              event(event_id="e-4", competitor="Ye", kind="acquired_by", counterparty="Yf", amount_usd=None),
              event(event_id="e-5", competitor="Yg www.x"), event(event_id="e-6", competitor="Yh", url=None),
              event(event_id="e-7", competitor="Yi", kind="acquired", counterparty="Yj", url="ftp://x.test/y")]
    return bundle(reports, pages=pages, proposals=props, events=events,
                  lane={"ours": ["AI receptionist"], "not_ours": ["Web chat"]})


def test_no_template_states_an_outcome_the_records_do_not():
    """Ruling ci-3-r2 item 2: render every template; none may say breaks, beats, fails, cut, launched, new or
    shipped (except "as shipped on its changelog", said only of a changelog entry that itself reads "Shipped:")."""
    out = cb.brief(_every_template_bundle())
    sections = {x.section for x in out.lines}
    assert sections == set(cb.SECTIONS)
    texts = [x.text for x in out.lines] + [a.text for a in out.alerts] + out.text.split("\n")
    rendered = set(texts)
    # every template is reached: each line kind, the withheld forms, the alert forms and the closing lines
    for marker in ("now lists the", "now lists a plan", "no longer lists the", "as shipped on its changelog",
                   "as removed on its changelog", "now lists its terms as", "in neither lane list", "will not print",
                   "CI-1 asks a person to check it", "is in the lane of", "CI-2 suggests:", "CI-2's reason:",
                   "suggested bar is withheld here", "reason is withheld here", "its id is withheld",
                   "raised $12,000,000 in funding", "announced a funding round", "acquired", "was acquired by",
                   "link unusable, a person checks", "an item is too long for an alert", "Not shown here:",
                   "Dropped records by reason:", "Urgent alerts with no usable link:"):
        assert any(marker in t for t in rendered), marker
    for t in texts:
        # "new plan listed" is the lead's own label (ruling ci-3-r7 item 1), the only exemption
        own = _without_quoted_fields(t).replace("as shipped on its changelog", "").replace("(new plan listed)", "")
        assert not OUTCOME_WORDS.search(own), t
    for words in ([w for k, w in cb.URGENT_LABELS.items() if k != "new_plan"] + list(cb.HEADINGS.values())
                  + [lb for lb, _ in cb.DROP_LABELS] + [cb.UNLINKED_PAGE, cb.UNLINKED_EVENT]):
        assert not OUTCOME_WORDS.search(words), words


def test_the_outcome_word_scan_would_catch_round_2s_wording():
    """The scan above is not vacuous: round 2's proposal template and alert label fail it."""
    old = 'Proposal p-1: "Xr" change page-1/v1#0 breaks Xu bar Xv; now "Xw", suggested "Xx".'
    assert OUTCOME_WORDS.search(_without_quoted_fields(old))
    assert OUTCOME_WORDS.search("URGENT (price cut): a competitor price cut was reported")


def test_a_withheld_page_id_inside_ci2s_reason_is_never_printed():
    """rt-inquisitor unsafe_id_in_reason.py: real CI-1 -> real CI-2 on page id 'rival.io/pricing'."""
    pid, url = "rival.io/pricing", "https://rival-w.test/pricing"
    html = ('<html><head></head><body><section class="plan" data-plan="Pro"><h3>Pro</h3><span class="price">${}/mo'
            '</span><ul class="features"><li>Call tracking</li></ul></section><p class="terms">T.</p></body></html>')
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": pid, "url": url, "version": v,
              "html": html.replace("{}", str(p))} for v, p in ((0, 109), (1, 79))]
    reports = cw.watch(snaps)
    pages = {pid: {"competitor": "Podium", "url": url}}
    props = ga.analyse(list(reports), pages)
    b = bundle(reports, proposals=[dict(p.__dict__) for p in props])
    b["pages"] = pages
    out = cb.brief(b)
    assert pid not in out.text and "rival.io" not in out.text and len(out.alerts) == 1
    assert [x.section for x in out.lines] == ["urgent", "andre_decides"]
    assert "CI-2's reason is withheld here" in out.lines[1].text


def _ci2_changelog_chain(comp, feature):
    url = "https://rival-r.test/changelog"
    def log(entries):
        arts = "".join(f'<article class="entry" data-type="ship"><time>2026-11-{d:02d}</time><p>Shipped: {f}</p>'
                       "</article>" for d, f in entries)
        return f'<html><head></head><body>{arts}<p class="terms">Terms apply.</p></body></html>'
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-r", "url": url, "version": v,
              "html": log(e)} for v, e in ((0, [(1, "Call tracking")]), (1, [(1, "Call tracking"), (20, feature)]))]
    reports = cw.watch(snaps)
    pages = {"rival-r": {"competitor": comp, "url": url}}
    props = ga.analyse(list(reports), pages)
    b = bundle(reports, proposals=[dict(p.__dict__) for p in props])
    b["pages"] = pages
    return props, cb.brief(b)


def test_every_ci2_propose_record_prints_and_smith_ai_with_it():
    """Ruling ci-3-r2 item 5 (rt-inquisitor rows_printable.py): every parity row and Beat competitor's propose record
    prints in the proposals section, its suggested bar verbatim; the one bar holding a host shape (SEO-X3's
    "schema.org") has its suggestion withheld, the line kept."""
    for row in ga.PARITY_TABLE:
        for comp in row.competitors:
            props, out = _ci2_changelog_chain(comp, row.lane_features[0])
            assert props[0].decision == "propose"
            line = [x for x in out.lines if x.section == "proposals"]
            assert len(line) == 1 and line[0].text.startswith(f'Proposal {props[0].proposal_id}: "{comp}" ')
            assert f"is in the lane of {row.agent}'s bar {row.bar_id};" in line[0].text
            if "schema.org" in row.current_bar:
                assert "suggested bar is withheld here" in line[0].text
            else:
                assert line[0].text.endswith(f"CI-2 suggests: {cb.quoted(props[0].suggested_bar)}.")


def test_the_proposal_bound_is_ci2s_maximum_and_still_a_bound():
    """Ruling ci-3-r2 item 4 (rt-inquisitor count_bound.py): CI-2 writes up to 100,000 records; all are read."""
    assert cb.MAX_PROPOSALS == ga.MAX_CHANGES == 100_000
    p = proposal(decision="no_gap")
    out = cb.brief(bundle([rep(changes=[price(99, 79)])], proposals=[p] * cb.MAX_PROPOSALS))
    assert [a.urgent_class for a in out.alerts] == ["price_cut"] and out.duplicates == ("prop-1",)
    with pytest.raises(ValueError):
        cb.brief(bundle([rep(changes=[price(99, 79)])], proposals=[p] * (cb.MAX_PROPOSALS + 1)))


# ---------------------------------------------------------------- AEGIS round 3 (lead ruling ci-3-r3)
def _pricing_html(plans):
    s = "".join(f'<section class="plan" data-plan="{n}"><h3>{n}</h3><span class="price">${p}/mo</span>'
                f'<ul class="features">{"".join(f"<li>{x}</li>" for x in fs)}</ul></section>' for n, p, fs in plans)
    return f'<html><head></head><body>{s}<p class="terms">Terms apply.</p></body></html>'


def _changelog_html(entries):
    s = "".join(f'<article class="entry" data-type="{t}"><time>2026-11-{d:02d}</time><p>'
                f'{"Shipped" if t == "ship" else "Removed"}: {f}</p></article>' for t, d, f in entries)
    return f'<html><head></head><body>{s}<p class="terms">Terms apply.</p></body></html>'


def _chain(pid, url, htmls, comp="Podium", lane=None):
    """Real CI-1 -> real CI-2 -> CI-3 over one page's versions."""
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": pid, "url": url, "version": v, "html": h}
             for v, h in enumerate(htmls)]
    reports = cw.watch(snaps)
    pages = {pid: {"competitor": comp, "url": url}}
    props = ga.analyse(list(reports), pages)
    b = bundle(reports, proposals=[dict(p.__dict__) for p in props], lane=lane)
    b["pages"] = pages
    return reports, props, cb.brief(b)


def _prices(pid, *ps):
    return [rep(pid, version=v, changes=[price(a, b)]) for v, (a, b) in enumerate(zip(ps, ps[1:]), start=1)]


def test_aegis_r3_repro_a_price_back_where_it_started_is_one_line_not_urgent():
    """rt-inquisitor stale_now.py: Pro $109 -> $79 -> $109 in one week. One line, the ruling's wording, no alert, and
    CI-2's reason on the superseded v1 change (it says "now lists ... at $79/mo") is withheld."""
    url = "https://rival-a.test/pricing"
    reports, props, out = _chain("rival-a", url, [_pricing_html([("Pro", p, ["Call tracking"])]) for p in (109, 79, 109)])
    assert [r.status for r in reports] == ["baseline", "changed", "changed"]
    assert out.alerts == ()
    changes = [x for x in out.lines if x.section == "changes"]
    assert [(x.text, x.source_ids) for x in changes] == [
        ('"Podium" listed the "Pro" plan at $79/mo during the week and now lists $109/mo again.',
         ("rival-a/v1#0", "rival-a/v2#0"))]
    assert "now lists the" not in out.text and "$79/mo, was" not in out.text
    andre = [x for x in out.lines if x.section == "andre_decides"]
    assert len(andre) == 1 and "CI-2's reason is withheld here" in andre[0].text and "$79" not in andre[0].text


def test_up_down_up_states_the_latest_price_only_and_is_not_urgent():
    out = cb.brief(bundle(_prices("page-1", 99, 119, 89, 129)))
    assert out.alerts == () and [x.section for x in out.lines] == ["changes"]
    assert out.lines[0].text == ('"Rival Oak" now lists the "Pro" plan at $129/mo, was $99/mo; in between it listed '
                                 "$119/mo, then $89/mo.")
    assert out.lines[0].source_ids == ("page-1/v1#0", "page-1/v2#0", "page-1/v3#0")


def test_down_up_down_to_below_the_start_is_one_urgent_line_with_the_latest_price():
    out = cb.brief(bundle(_prices("page-1", 109, 79, 119, 99)))
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [
        ("price_cut", ("page-1/v1#0", "page-1/v2#0", "page-1/v3#0"))]
    assert out.lines[0].text.startswith('"Rival Oak" now lists the "Pro" plan at $99/mo, was $109/mo;')


def test_three_decreases_are_one_alert_on_the_net_change():
    out = cb.brief(bundle(_prices("page-1", 109, 99, 89, 79)))
    assert len(out.lines) == 1 and len(out.alerts) == 1
    a = out.alerts[0]
    assert a.urgent_class == "price_cut" and a.source_ids == ("page-1/v1#0", "page-1/v2#0", "page-1/v3#0")
    assert a.text == ('URGENT (lower listed price): "Rival Oak" now lists the "Pro" plan at $79/mo, was $109/mo; in '
                      f"between it listed $99/mo, then $89/mo. Source: {URL}")


def test_a_plan_listed_then_removed_or_removed_then_listed_is_held_per_plan_with_the_true_reason():
    """Ruling ci-3-r4 item 1: a plan delisted or relisted in the week is held per plan, with its true reason."""
    reports, _, out = _chain("rival-p", "https://rival-p.test/pricing", [
        _pricing_html([("Pro", 99, ["Call tracking"])]),
        _pricing_html([("Pro", 99, ["Call tracking"]), ("Max", 199, ["AI receptionist"])]),
        _pricing_html([("Pro", 99, ["Call tracking"])])])
    assert [c["type"] for r in reports for c in r.changes] == ["new_plan", "removed_plan"]
    assert [(x.section, x.text) for x in out.lines if x.section != "andre_decides"] == [
        ("person_checks", 'Page rival-p version 2: its "Max" plan was listed and then removed this week, so the '
         "plan's price and features this week are not stated; a person checks.")]
    assert out.alerts == ()
    out = cb.brief(bundle([rep(changes=[{"type": "removed_plan", "plan": "Max"}]),
                           rep(version=2, changes=[{"type": "new_plan", "plan": "Max"}])]))
    assert [x.text for x in out.lines] == ['Page page-1 version 2: its "Max" plan was removed and listed again this '
                                           "week, so the plan's price and features this week are not stated; a person "
                                           "checks."]


def test_a_plan_removed_once_with_nothing_else_said_of_it_is_stated():
    out = cb.brief(bundle([rep(changes=[{"type": "removed_plan", "plan": "Max"}])]))
    assert [(x.section, x.text) for x in out.lines] == [("changes", '"Rival Oak" no longer lists the "Max" plan.')]


def test_a_cut_on_a_plan_later_delisted_is_held_per_plan_and_alerts_without_numbers():
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), rep(version=2, changes=[{"type": "removed_plan", "plan": "Pro"}])]))
    assert [(x.section, x.text, x.source_ids) for x in out.lines] == [
        ("person_checks", 'Page page-1 version 2: its "Pro" plan was removed this week, so the plan\'s price and '
         "features this week are not stated; a person checks; it holds a change of an urgent class, alerted without "
         "detail.", ("page-1/v1#0", "page-1/v2#0"))]
    assert [(a.text, a.url, a.source_ids) for a in out.alerts] == [
        ('URGENT (lower listed price): "Rival Oak" \u2014 a person checks this week\'s changes to a plan on this page. '
         f"Source: {URL}", URL, ("page-1/v1#0",))]
    # delisted and listed again: CI-1's new_plan carries no price, so none is stated and a person checks
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), rep(version=2, changes=[{"type": "removed_plan", "plan": "Pro"}]),
                           rep(version=3, changes=[{"type": "new_plan", "plan": "Pro"}])]))
    assert "$" not in out.text and [(x.section, x.source_ids) for x in out.lines] == [
        ("person_checks", ("page-1/v1#0", "page-1/v2#0", "page-1/v3#0"))]
    assert 'its "Pro" plan was removed and listed again this week' in out.lines[0].text
    assert [a.urgent_class for a in out.alerts] == ["price_cut", "relisted"]
    assert out.alerts[1].text == ('URGENT (plan relisted): "Rival Oak" \u2014 this page\'s "Pro" plan was removed and listed '
                                  f"again this week; a person checks. Source: {URL}")
    assert out.alerts[1].source_ids == ("page-1/v1#0", "page-1/v2#0", "page-1/v3#0")
    assert not re.search(r"\d", out.alerts[0].text.split(" Source: ")[0])


def test_a_lane_feature_listed_then_removed_is_not_urgent():
    add, drop = feat("AI receptionist", plan="Pro"), feat("AI receptionist", plan="Pro", kind="removed_feature")
    out = cb.brief(bundle([rep(changes=[add]), rep(version=2, changes=[drop])]))
    assert out.alerts == ()
    assert [x.text for x in out.lines] == ['"Rival Oak" listed "AI receptionist" on its "Pro" plan during the week and '
                                           "no longer lists it."]
    out = cb.brief(bundle([rep(changes=[drop]), rep(version=2, changes=[add])]))
    assert out.alerts == () and out.lines[0].text.endswith("during the week and now lists it again.")
    # three versions ending listed: a net change, urgent once
    out = cb.brief(bundle([rep(changes=[add]), rep(version=2, changes=[drop]), rep(version=3, changes=[add])]))
    assert [(a.urgent_class, len(a.source_ids)) for a in out.alerts] == [("lane_feature", 3)]
    assert out.lines[0].text == '"Rival Oak" now lists "AI receptionist" on its "Pro" plan.'


def test_a_changelog_entry_shipped_then_removed_is_not_urgent():
    url = "https://rival-c.test/changelog"
    reports, _, out = _chain("rival-c", url, [_changelog_html([("ship", 1, "Call tracking")]),
                                              _changelog_html([("ship", 1, "Call tracking"), ("ship", 2, "AI receptionist")]),
                                              _changelog_html([("ship", 1, "Call tracking"), ("ship", 2, "AI receptionist"),
                                                               ("remove", 3, "AI receptionist")])])
    assert [r.status for r in reports] == ["baseline", "changed", "changed"]
    assert out.alerts == ()
    line = [x for x in out.lines if x.section == "changes"]
    assert [x.text for x in line] == ['"Podium" lists "AI receptionist" as shipped on its changelog, then lists it as '
                                      "removed on its changelog."]
    assert all("CI-2's reason:" not in x.text and "CI-2 suggests:" not in x.text for x in out.lines)


def test_terms_back_where_they_started_say_so():
    t = [{"type": "terms_change", "from": "A b.", "to": "C d."}, {"type": "terms_change", "from": "C d.", "to": "A b."}]
    out = cb.brief(bundle([rep(changes=[t[0]]), rep(version=2, changes=[t[1]])]))
    assert [x.text for x in out.lines] == ['"Rival Oak" listed its terms as "C d." during the week and now lists "A b." '
                                           "again."]


def test_a_later_review_of_the_same_item_holds_the_line_and_the_cut_still_alerts():
    review = rep(version=2, status="needs_review", changes=[price(79, 109)], reasons=[cw.R_REST], compared_to=1)
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), review],
                          proposals=[proposal(decision="andre_decides", reason="Rival Oak now lists Pro at 79")]))
    assert "$" not in out.text and "79" not in out.text
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("price_cut", ("page-1/v1#0",))]
    held = [x for x in out.lines if x.section == "urgent"]
    assert held[0].text == ("Page page-1 version 1: a version of this page that CI-1 asks a person to check changes the "
                            "same item, so it is not stated; a person checks.")
    assert "CI-2's reason is withheld here" in [x for x in out.lines if x.section == "andre_decides"][0].text


def test_a_later_rewritten_changelog_holds_its_entries():
    review = rep(version=2, status="needs_review", changes=[{"type": "changelog_rewritten"}],
                 reasons=[cw.R_REWRITTEN], compared_to=1)
    out = cb.brief(bundle([rep(changes=[feat("AI receptionist")]), review]))
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("lane_feature", ("page-1/v1#0",))]
    assert "AI receptionist" not in out.text


def test_versions_that_do_not_agree_are_held_never_netted():
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), rep(version=2, changes=[price(99, 89)])]))
    assert "$" not in out.text and [a.urgent_class for a in out.alerts] == ["price_cut"]
    assert out.lines[0].text.endswith("this week's versions of this page do not agree on one item, so it is not "
                                      "stated; a person checks.")
    assert out.alerts[0].source_ids == ("page-1/v1#0", "page-1/v2#0")
    out = cb.brief(bundle([rep(changes=[{"type": "new_plan", "plan": "Max"}]),
                           rep(version=2, changes=[{"type": "new_plan", "plan": "Max"}])]))
    assert [x.section for x in out.lines] == ["person_checks"] and "Max" not in out.text


def test_aegis_r3_repro_a_held_plan_is_never_printed_through_ci2s_reason():
    """rt-inquisitor plan_via_reason.py: plans CI-3 holds ("Pro/Team", "Pro.v2") never reach the text via CI-2."""
    for plan in ("Pro/Team", "Pro.v2"):
        _, props, out = _chain("rival-a", "https://rival-a.test/pricing",
                               [_pricing_html([(plan, p, ["Call tracking"])]) for p in (109, 79)])
        assert props and plan not in out.text and "$79" not in out.text
        assert "CI-2's reason is withheld here" in out.text
        assert [a.urgent_class for a in out.alerts] == ["price_cut"]


def test_a_ci2_text_naming_a_refused_plan_is_withheld_on_any_line():
    """The plan rule applies to any quoted text naming that plan, even on another change's proposal line."""
    b = bundle([rep(changes=[price(99, 119), {"type": "new_plan", "plan": "Pro/Team"}])],
               proposals=[proposal(decision="andre_decides", reason="see the Pro/Team plan")])
    out = cb.brief(b)
    assert "Pro/Team" not in out.text and "CI-2's reason is withheld here" in out.text


def test_aegis_r3_repro_a_page_id_equal_to_a_registered_name_is_printed_not_withheld():
    """rt-inquisitor withheld_in_name.py: page id "Local Falcon" registered as competitor "Local Falcon". The id is
    not a secret: it is printed (quoted), never said to be withheld, and CI-2's suggested bar holding the name prints."""
    url = "https://localfalcon.test/changelog"
    _, props, out = _chain("Local Falcon", url, [_changelog_html([("ship", 1, "Call tracking")]),
                                                 _changelog_html([("ship", 1, "Call tracking"),
                                                                  ("ship", 20, "Profile completeness audit")])],
                           comp="Local Falcon")
    assert props[0].decision == "propose" and "withheld" not in out.text
    prop = [x for x in out.lines if x.section == "proposals"][0]
    assert 'change #0 of page "Local Falcon" version 1' in prop.text
    assert prop.text.endswith(f"CI-2 suggests: {cb.quoted(props[0].suggested_bar)}.")


def test_a_page_id_named_only_by_another_registry_entry_or_by_ci2s_table_is_still_withheld_when_not_registered():
    url = "https://rival-n.test/pricing"
    b = bundle([rep("Local Falcon", changes=[price(99, 79)])], pages=[page("Local Falcon", "Rival Oak", url)])
    out = cb.brief(b)
    assert "Local Falcon" not in out.text and "(its id is withheld)" not in out.text      # the line names no id
    b = bundle([rep("Local Falcon", version=2, status="needs_review", reasons=[cw.R_REST], compared_to=1)],
               pages=[page("Local Falcon", "Rival Oak", url)])
    out = cb.brief(b)
    assert "Local Falcon" not in out.text and "(its id is withheld)" in out.text
    b["pages"]["other"] = {"competitor": "Local Falcon", "url": url}           # now a registered name
    out = cb.brief(b)
    assert 'Page "Local Falcon" version 2' in out.text and "withheld" not in out.text


def test_setting_names_aside_never_lets_a_host_or_path_through():
    withheld = frozenset({"rival c"})
    assert cb.printable_text("Podium now lists it", withheld, frozenset({"Podium"}))
    assert not cb.printable_text("see Podium.com for it", frozenset(), frozenset({"Podium"}))
    assert not cb.printable_text("see Podium/a/b", frozenset(), frozenset())
    assert cb.printable_text("(CI-1 change Local Falcon/v1#0)", frozenset({"Local Falcon"}), frozenset({"Local Falcon"}))
    assert not cb.printable_text("(CI-1 change Local Falcon/v1#0)", frozenset({"Local Falcon"}), frozenset())
    assert not cb.printable_text("a rival c here", withheld, frozenset({"Podium"}))


# ---------------------------------------------------------------- AEGIS round 4 (lead ruling ci-3-r4)
def _real(pid, url, seq, keep=None, comp="Podium", extra=None):
    """Real CI-1 over one pricing page's versions -> real CI-2 -> CI-3; ``keep`` the versions put in the bundle."""
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": pid, "url": url, "version": v,
              "html": _pricing_html(p).replace("<p class=", (extra or {}).get(v, "") + "<p class=")}
             for v, p in enumerate(seq)]
    reports = [r for r in cw.watch(snaps) if keep is None or r.version in keep]
    pages = {pid: {"competitor": comp, "url": url}}
    props = ga.analyse(list(reports), pages)
    b = bundle(reports, proposals=[dict(p.__dict__) for p in props])
    b["pages"] = pages
    return reports, cb.brief(b)


def _no_number_before_source(alert):
    return not re.search(r"\d", alert.text.split(" Source: ")[0].replace("CI-1", ""))


def test_aegis_r4_repro_relist_is_held_with_its_true_reason_not_disagree():
    """rt-inquisitor relist_disagree.py: Pro $39, $45, delisted, listed again at $79, $69, a complete chain. Held per
    plan as removed and listed again (never "do not agree"); the v4 cut alerts with no number."""
    url = "https://rival-a.test/pricing"
    seq = [[("Pro", 39, []), ("Team", 50, [])], [("Pro", 45, []), ("Team", 50, [])], [("Team", 50, [])],
           [("Pro", 79, []), ("Team", 50, [])], [("Pro", 69, []), ("Team", 50, [])]]
    reports, out = _real("rival-a", url, seq)
    assert all(r.compared_to == r.version - 1 for r in reports[1:])
    assert "do not agree" not in out.text and "$" not in out.text
    held = [x for x in out.lines if x.section == "person_checks"]
    assert [x.text for x in held] == ['Page rival-a version 4: its "Pro" plan was removed and listed again this week, '
                                      "so the plan's price and features this week are not stated; a person checks; it "
                                      "holds a change of an urgent class, alerted without detail."]
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [
        ("relisted", ("rival-a/v1#0", "rival-a/v2#0", "rival-a/v3#0", "rival-a/v4#0")), ("price_cut", ("rival-a/v4#0",))]
    assert all(_no_number_before_source(a) and a.url == url for a in out.alerts)
    assert all("CI-2's reason:" not in x.text for x in out.lines)


def test_aegis_r4_repro_a_gap_in_the_chain_states_nothing_about_the_page():
    """rt-inquisitor gap_plan_stale.py: v2 missing from the bundle (v3 is compared with it). Nothing about the page's
    items is stated: one held line for the page, one numberless alert for the urgent class its versions carry."""
    url = "https://rival-a.test/pricing"
    seq = [[("Pro", 79, ["Call tracking"]), ("Team", 50, [])], [("Team", 50, [])],
           [("Pro", 79, ["Call tracking"]), ("Team", 50, [])], [("Pro", 69, ["Call tracking"]), ("Team", 50, [])]]
    _, out = _real("rival-a", url, seq, keep={0, 1, 3})
    assert "now lists" not in out.text and "no longer lists" not in out.text and "$" not in out.text
    assert [(x.section, x.text, x.source_ids) for x in out.lines if x.section != "andre_decides"] == [
        ("person_checks", "Page rival-a: this week's captures of this page are incomplete (a version is not in this "
         "bundle, or one was dropped as malformed), so its changes are not stated; a person checks; it holds a change "
         "of an urgent class, alerted without detail.", ("rival-a/v1#0", "rival-a/v3#0"))]
    assert [(a.text, a.source_ids) for a in out.alerts] == [
        ("URGENT (incomplete captures): \"Podium\" \u2014 this page's captures this week are incomplete; a person checks. "
         "Source: " + url, ("rival-a/v0", "rival-a/v1", "rival-a/v3")),
        ("URGENT (lower listed price): \"Podium\" \u2014 a person checks this page's captures this week. Source: " + url,
         ("rival-a/v3#0",))]
    assert "CI-2's reason is withheld here" in out.text


def test_aegis_r4_repro_relist_then_price_states_no_was_and_no_net_cut():
    """rt-inquisitor relist_then_price.py: Pro $39, delisted, listed again at $79, $69. No "was $79" and no numbered
    lower-price line; the plan is held per plan and its recorded $79 -> $69 change alerts with no number. (The repro's
    marker counts any price-cut alert; this one is the ruling's numberless alert on a held plan.)"""
    url = "https://rival-a.test/pricing"
    seq = [[("Pro", 39, []), ("Team", 50, [])], [("Team", 50, [])], [("Pro", 79, []), ("Team", 50, [])],
           [("Pro", 69, []), ("Team", 50, [])]]
    _, out = _real("rival-a", url, seq)
    assert "was $" not in out.text and not [x for x in out.lines if x.section in ("urgent", "changes")]
    assert [x.section for x in out.lines if x.section != "andre_decides"] == ["person_checks"]
    assert "removed and listed again" in out.text
    assert all(_no_number_before_source(a) and a.url == url for a in out.alerts)


def test_aegis_r4_repro_held_lines_of_different_reasons_never_merge():
    """rt-inquisitor merged_hold_reason.py (ruling ci-3-r4 item 2): on a complete chain, Pro changed by a review and
    Team's versions not agreeing, both last changed in v3 and both of the price class, are two held lines, each with
    its own reason and only its own ids."""
    review = rep(version=2, status="needs_review", changes=[price(90, 85)], reasons=[cw.R_REST], compared_to=1)
    out = cb.brief(bundle([rep(changes=[price(100, 90), price(50, 40, plan="Team")]), review,
                           rep(version=3, changes=[price(85, 80), price(45, 35, plan="Team")])]))
    urgent = [(x.text.split(": ", 1)[1], x.source_ids) for x in out.lines if x.section == "urgent"]
    assert urgent == [
        ("a version of this page that CI-1 asks a person to check changes the same item, so it is not stated; a person "
         "checks.", ("page-1/v1#0", "page-1/v3#0")),
        ("this week's versions of this page do not agree on one item, so it is not stated; a person checks.",
         ("page-1/v1#1", "page-1/v3#1"))]
    # the real repro (v3 missing from the bundle) is an incomplete chain: the page is held whole
    url = "https://rival-a.test/pricing"
    promo = '<div class="promo">Holiday promo</div>'
    seq = [[("Pro", 100, []), ("Team", 50, [])], [("Pro", 90, []), ("Team", 40, [])], [("Pro", 85, []), ("Team", 40, [])],
           [("Pro", 85, []), ("Team", 45, [])], [("Pro", 80, []), ("Team", 35, [])]]
    _, out = _real("rival-a", url, seq, keep={0, 1, 2, 4}, extra={2: promo, 3: promo, 4: promo})
    assert "asks a person to check changes the same item" not in out.text
    assert "this week's captures of this page are incomplete" in out.text


def test_aegis_r4_repro_a_parity_name_followed_by_a_path_or_dot_is_refused():
    """rt-inquisitor parity_path_link.py (ruling ci-3-r4 item 3): "Smith.ai/pricing" is link-like and never printed."""
    url = "https://rival-s.test/changelog"
    feature = "Import from Smith.ai/pricing"
    reports, props, out = _chain("rival-s", url, [_changelog_html([("ship", 1, "Call tracking")]),
                                                  _changelog_html([("ship", 1, "Call tracking"), ("ship", 2, feature)])])
    assert props and "Smith.ai" not in out.text and "pricing" not in out.text.replace(url, "")
    for text in ("Import from Smith.ai/pricing", "see Smith.ai.com", "Smith.ai/a", "Podium.com/x"):
        assert not cb.printable_text(text, frozenset()), text
    for text in ("Import from Smith.ai", "Smith.ai, then Podium.", "Smith.ai. Next", "Local Falcon/v1#0"):
        assert cb.printable_text(text, frozenset()), text


def test_a_complete_chain_skips_refused_and_unreadable_versions_and_may_start_outside_the_bundle():
    refused = rep(version=2, status="refused", reasons=[cw.R_ROBOTS], compared_to=None)
    unread = rep(version=3, status="needs_review", reasons=[cw.R_UNREADABLE], compared_to=None)
    out = cb.brief(bundle([rep(changes=[price(109, 99)]), refused, unread,
                           rep(version=4, changes=[price(99, 89)], compared_to=1)]))
    assert [a.urgent_class for a in out.alerts] == ["price_cut"] and "was $109/mo" in out.text
    # the week's first version compared with one outside the bundle: still one chain
    out = cb.brief(bundle([rep(version=5, changes=[price(109, 99)], compared_to=2),
                           rep(version=6, changes=[price(99, 89)])]))
    assert "now lists the \"Pro\" plan at $89/mo, was $109/mo" in out.text
    # a first version compared with a version in the bundle that CI-1 did not read, or a skipped version: incomplete
    for reports in ([refused, rep(version=4, changes=[price(109, 99)], compared_to=2)],
                    [rep(changes=[price(109, 99)]), rep(version=3, changes=[price(99, 89)], compared_to=2)],
                    [rep(version=0, status="baseline", compared_to=None), rep(version=1, status="baseline",
                                                                              compared_to=None),
                     rep(version=2, changes=[price(109, 99)])]):
        out = cb.brief(bundle(reports))
        assert "captures of this page are incomplete" in out.text and "$" not in out.text


def test_an_incomplete_page_without_a_usable_link_still_alerts_with_no_link():
    out = cb.brief(bundle([rep(changes=[price(109, 99)]), rep(version=3, changes=[feat("AI receptionist", "Pro")],
                                                              compared_to=2)], pages=[page(url=None)]))
    assert out.lines == ()
    assert [(a.urgent_class, a.url, a.source_ids) for a in out.alerts] == [
        ("incomplete", None, ("page-1/v1", "page-1/v3")), ("price_cut", None, ("page-1/v1#0",)),
        ("lane_feature", None, ("page-1/v3#0",))]
    assert out.alerts[0].text == "URGENT (incomplete captures): \"Rival Oak\" \u2014 link unusable, a person checks"


def test_a_held_alert_names_no_competitor_it_would_not_print_and_stays_short():
    for comp, who in (("Rival 2000", "a watched page"), ("rival.io", "a watched page"),
                      ("Rival " + "Oak " * 100, "a watched page"), ("Rival Oak", '"Rival Oak"')):
        out = cb.brief(bundle([rep(changes=[price(109, 99)]), rep(version=3, changes=[price(99, 89)], compared_to=2)],
                              pages=[page(competitor=comp.strip())]))
        assert [a.text for a in out.alerts] == [
            f"URGENT (incomplete captures): {who} \u2014 this page's captures this week are incomplete; a person checks. Source: "
            f"{URL}",
            f"URGENT (lower listed price): {who} \u2014 a person checks this page's captures this week. Source: {URL}"]
        assert all(len(a.text.split()) <= cb.MAX_ALERT_WORDS for a in out.alerts)


def test_no_was_is_printed_unless_it_is_the_earliest_from_of_a_complete_simple_chain():
    """A property over generated multi-version weeks: every "was $A" is the first "from" of its plan's price changes,
    on a page whose chain is complete and whose plan was never delisted or relisted in the week."""
    import random
    rng = random.Random(4)
    for _ in range(300):
        n = rng.randint(2, 5)
        p, listed, reports = 100, True, []
        for v in range(1, n + 1):
            r = rng.random()
            if r < 0.2:
                c = {"type": "removed_plan" if listed else "new_plan", "plan": "Pro"}
                listed = not listed
            elif listed:
                q = p + rng.choice([-20, -10, 10, 20])
                c, p = price(p, q), q
            else:
                c = {"type": "new_plan", "plan": "Pro"}
                listed = True
            reports.append(rep(version=v, changes=[c]))
        if rng.random() < 0.3 and len(reports) > 2:
            reports.pop(rng.randrange(1, len(reports) - 1))
        out = cb.brief(bundle(reports))
        plan_moves = [c["type"] for r in reports for c in r.changes if c["type"] != "price_change"]
        prices = [c for r in reports for c in r.changes if c["type"] == "price_change"]
        chained = all(b.compared_to == a.version for a, b in zip(reports, reports[1:]))
        for m in re.finditer(r"was \$([0-9,]+)/mo", out.text):
            assert chained and "removed_plan" not in plan_moves
            assert int(m.group(1).replace(",", "")) == prices[0]["from"]


def test_every_incomplete_page_alerts_once_whatever_its_versions_hold():
    """Coordinator follow-up to ruling ci-3-r4: a gap alone alerts (a cut that lived only in the missing version is in
    no record CI-3 receives), with no number; a complete chain never gets this alert."""
    out = cb.brief(bundle([rep(version=0, status="baseline"), rep(version=2, status="no_change", compared_to=1)]))
    assert [(x.section, x.source_ids) for x in out.lines] == [("person_checks", ("page-1/v0", "page-1/v2"))]
    assert [(a.urgent_class, a.url, a.source_ids) for a in out.alerts] == [("incomplete", URL, ("page-1/v0", "page-1/v2"))]
    assert _no_number_before_source(out.alerts[0])
    out = cb.brief(bundle([rep(version=0, status="baseline"), rep(changes=[price(99, 119)]),
                           rep(version=3, status="needs_review", changes=[price(129, 99)], reasons=[cw.R_REST],
                               compared_to=2)]))
    assert [a.urgent_class for a in out.alerts] == ["incomplete"]          # a review's cut is never alerted itself
    out = cb.brief(bundle([rep(version=0, status="baseline"), rep(changes=[price(99, 119)]),
                           rep(version=2, status="no_change")]))
    assert out.alerts == ()


# ---------------------------------------------------------------- AEGIS round 5 (lead ruling ci-3-r5)
@pytest.mark.parametrize("seq,why", [
    # absent -> listed -> removed -> listed: listed at the end
    ([[("Team", 50, [])], [("Pro", 79, []), ("Team", 50, [])], [("Team", 50, [])], [("Pro", 69, []), ("Team", 50, [])]],
     "was removed and listed again this week"),
    # listed -> removed -> listed -> removed: not listed at the end
    ([[("Pro", 79, []), ("Team", 50, [])], [("Team", 50, [])], [("Pro", 69, []), ("Team", 50, [])], [("Team", 50, [])]],
     "was listed and then removed this week"),
    # listed -> removed -> listed: listed at the end
    ([[("Pro", 79, []), ("Team", 50, [])], [("Team", 50, [])], [("Pro", 69, []), ("Team", 50, [])]],
     "was removed and listed again this week"),
    # absent -> listed -> removed: not listed at the end
    ([[("Team", 50, [])], [("Pro", 79, []), ("Team", 50, [])], [("Team", 50, [])]],
     "was listed and then removed this week"),
])
def test_aegis_r5_repro_a_held_plans_reason_follows_its_latest_state(seq, why):
    """rt-inquisitor relist_reason.py (ruling ci-3-r5 item 1): three toggles both ways, and two."""
    _, out = _real("rival-a", "https://rival-a.test/pricing", seq)
    held = [x.text for x in out.lines if '"Pro" plan' in x.text]
    assert len(held) == 1 and f'its "Pro" plan {why},' in held[0]


def test_a_single_removal_with_a_price_change_says_removed():
    out = cb.brief(bundle([rep(changes=[price(109, 119)]), rep(version=2, changes=[{"type": "removed_plan", "plan": "Pro"}])]))
    assert 'its "Pro" plan was removed this week,' in out.lines[0].text


@pytest.mark.parametrize("entries,urgent", [
    ([[("remove", 2, "AI receptionist")], [("remove", 2, "AI receptionist"), ("ship", 3, "AI receptionist")]], True),
    ([[("ship", 2, "AI receptionist")], [("ship", 2, "AI receptionist"), ("remove", 3, "AI receptionist")],
      [("ship", 2, "AI receptionist"), ("remove", 3, "AI receptionist"), ("ship", 4, "AI receptionist")]], True),
    ([[("ship", 2, "AI receptionist")], [("ship", 2, "AI receptionist"), ("remove", 3, "AI receptionist")]], False),
    ([[("remove", 2, "AI receptionist")], [("remove", 2, "AI receptionist"), ("ship", 3, "Web chat")]], False),
])
def test_aegis_r5_repro_a_lane_entry_alerts_when_its_latest_entry_is_shipped(entries, urgent):
    """rt-inquisitor entry_removed_then_shipped.py (ruling ci-3-r5 item 2): in any order of the week's entries."""
    base = [("ship", 1, "Call tracking")]
    reports, _, out = _chain("rival-l", "https://rival-l.test/changelog",
                             [_changelog_html(base)] + [_changelog_html(base + e) for e in entries], comp="Goodcall",
                             lane={"ours": ["AI receptionist"], "not_ours": ["Web chat"]})
    assert all(r.status in ("baseline", "changed") for r in reports)
    lane = [a for a in out.alerts if a.urgent_class == "lane_feature"]
    assert bool(lane) == urgent
    if urgent:
        assert lane[0].text.split(" Source: ")[0].endswith('as shipped on its changelog.')


def _ext_reports():
    url = "https://rival-a.test/pricing"
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-a", "url": url, "version": v,
              "html": _pricing_html([("Pro", p, [])])} for v, p in enumerate((109, 99, 89, 79))]
    return cw.watch(snaps), url


@pytest.mark.parametrize("case", ["self-middle", "forward-middle", "self-last", "dup-differ-middle", "dup-differ-last"])
def test_aegis_r5_a_dropped_report_leaves_its_page_incomplete(case):
    """rt-inquisitor ext_cases.py (ruling ci-3-r5 item 3): a report of a well-formed id dropped as malformed, anywhere
    in the chain, makes the page incomplete: no numbered line, one numberless incomplete-captures alert."""
    import dataclasses
    reps, url = _ext_reports()
    R = dataclasses.replace
    cut = ({"type": "price_change", "plan": "Pro", "from": 89, "to": 69},)
    reports = {"self-middle": [reps[0], reps[1], R(reps[2], compared_to=2), reps[3]],
               "forward-middle": [reps[0], reps[1], R(reps[2], compared_to=3), reps[3]],
               "self-last": [reps[0], reps[1], reps[2], R(reps[3], compared_to=3)],
               "dup-differ-middle": [reps[0], reps[1], R(reps[1], changes=({"type": "price_change", "plan": "Pro",
                                                                            "from": 109, "to": 59},)), reps[2], reps[3]],
               "dup-differ-last": [reps[0], reps[1], reps[2], reps[3], R(reps[3], changes=cut)]}[case]
    b = bundle(reports)
    b["pages"] = {"rival-a": {"competitor": "Podium", "url": url}}
    out = cb.brief(b)
    assert any(c == "malformed" for _, c in out.dropped)
    assert "$" not in out.text and "now lists" not in out.text
    inc = [a for a in out.alerts if a.urgent_class == "incomplete"]
    assert len(inc) == 1 and _no_number_before_source(inc[0]) and inc[0].url == url
    assert all(_no_number_before_source(a) for a in out.alerts)


def test_an_identical_duplicate_report_keeps_the_chain_complete():
    reps, url = _ext_reports()
    b = bundle([reps[0], reps[1], reps[1], reps[2], reps[3]])
    b["pages"] = {"rival-a": {"competitor": "Podium", "url": url}}
    out = cb.brief(b)
    assert [a.urgent_class for a in out.alerts] == ["price_cut"] and "was $109/mo" in out.text


# ---------------------------------------------------------------- AEGIS round 6 (lead ruling ci-3-r6)
@pytest.mark.parametrize("pid,seq", [
    ("rival-a", [[("Pro", 109, ["Web chat"]), ("Team", 50, [])], [("Team", 50, [])],
                 [("Pro", 59, ["Web chat"]), ("Team", 50, [])]]),
    ("rival-b", [[("Pro", 109, ["Web chat"]), ("Team", 50, [])], [("Team", 50, [])],
                 [("Pro", 109, ["AI receptionist", "Web chat"]), ("Team", 50, [])]]),
])
def test_aegis_r6_repro_a_relisted_plan_always_alerts_without_numbers(pid, seq):
    """rt-inquisitor relist_hides_cut.py (ruling ci-3-r6 item 1): CI-1's new_plan carries no price or feature, so a cut
    or a lane feature across a relist is hidden; the relisted plan always alerts, numberless, with its link."""
    url = f"https://{pid}.test/pricing"
    reports, out = _real(pid, url, seq)
    rel = [a for a in out.alerts if a.urgent_class == "relisted"]
    ids = {cb.change_id(r.page_id, r.version, n) for r in reports for n, c in enumerate(r.changes) if c.get("plan") == "Pro"}
    assert len(rel) == 1 and set(rel[0].source_ids) == ids and rel[0].url == url
    assert rel[0].text == ('URGENT (plan relisted): "Podium" \u2014 this page\'s "Pro" plan was removed and listed again this '
                           f"week; a person checks. Source: {url}")
    assert "$" not in out.text


def test_a_relisted_plan_the_plan_rule_refuses_is_not_named_and_no_link_still_alerts():
    removed, listed = {"type": "removed_plan", "plan": "Pro/Team"}, {"type": "new_plan", "plan": "Pro/Team"}
    out = cb.brief(bundle([rep(changes=[removed]), rep(version=2, changes=[listed])]))
    rel = [a for a in out.alerts if a.urgent_class == "relisted"]
    assert rel[0].text.startswith('URGENT (plan relisted): "Rival Oak" \u2014 a plan on this page was removed and listed')
    assert "Pro/Team" not in out.text + "".join(a.text for a in out.alerts)
    out = cb.brief(bundle([rep(changes=[removed]), rep(version=2, changes=[listed])], pages=[page(url=None)]))
    assert [(a.urgent_class, a.url) for a in out.alerts] == [("relisted", None)]
    # listed then removed (not listed again): no relist alert
    out = cb.brief(bundle([rep(changes=[listed]), rep(version=2, changes=[removed])]))
    assert out.alerts == ()


def test_aegis_r6_repro_an_incomplete_page_always_gets_its_held_line():
    """rt-inquisitor incomplete_no_line.py (ruling ci-3-r6 item 2): v1 (a cut) missing, the rest a baseline and a
    no_change: one held line on the page's report ids, and the incomplete-captures alert."""
    url = "https://rival-a.test/pricing"
    seq = [[("Pro", 109, []), ("Team", 50, [])], [("Pro", 59, []), ("Team", 50, [])], [("Pro", 59, []), ("Team", 50, [])]]
    _, out = _real("rival-a", url, seq, keep={0, 2})
    assert [(x.section, x.source_ids) for x in out.lines] == [("person_checks", ("rival-a/v0", "rival-a/v2"))]
    assert "captures of this page are incomplete" in out.lines[0].text
    assert [a.urgent_class for a in out.alerts] == ["incomplete"]


def test_aegis_r6_repro_case_variants_of_a_changelog_entry_are_one_item():
    """rt-inquisitor entry_case_variant.py (ruling ci-3-r6 item 3): "Shipped: AI receptionist" then "Removed: AI
    Receptionist" is one item whose latest entry is a removal: no lane alert; one line printing the latest text."""
    base = [("ship", 1, "Web chat")]
    _, _, out = _chain("rival-l", "https://rival-l.test/changelog",
                       [_changelog_html(base), _changelog_html(base + [("ship", 2, "AI receptionist")]),
                        _changelog_html(base + [("ship", 2, "AI receptionist"), ("remove", 3, "AI Receptionist")])],
                       comp="Goodcall", lane={"ours": ["AI receptionist"], "not_ours": ["Web chat"]})
    assert out.alerts == ()
    assert [x.text for x in out.lines if x.section == "changes"] == [
        '"Goodcall" lists "AI Receptionist" as shipped on its changelog, then lists it as removed on its changelog.']
    # the other order alerts once, on both ids
    _, _, out = _chain("rival-l", "https://rival-l.test/changelog",
                       [_changelog_html(base), _changelog_html(base + [("remove", 2, "AI Receptionist")]),
                        _changelog_html(base + [("remove", 2, "AI Receptionist"), ("ship", 3, "AI receptionist")])],
                       comp="Goodcall", lane={"ours": ["AI receptionist"], "not_ours": ["Web chat"]})
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("lane_feature", ("rival-l/v1#0", "rival-l/v2#0"))]


def test_case_variants_of_a_feature_on_a_plan_are_one_item_and_every_variant_must_print():
    add, drop = feat("AI receptionist", plan="Pro"), feat("AI Receptionist", plan="Pro", kind="removed_feature")
    out = cb.brief(bundle([rep(changes=[add]), rep(version=2, changes=[drop])]))
    assert out.alerts == () and len(out.lines) == 1
    # "AI Receptionist" was listed at the start (its first change removes it) and "AI receptionist" is listed at the
    # end: the item, by the lane fold, is listed throughout (ruling ci-3-r7 item 2)
    assert out.lines[0].text == ('"Rival Oak" now lists "AI receptionist" on its "Pro" plan; only the way its name is '
                                 "written changed this week.")
    bad = feat("AI receptionist see rival.test", plan="Pro", kind="removed_feature")
    out = cb.brief(bundle([rep(changes=[feat("AI receptionist see rival.test", plan="Pro")]),
                           rep(version=2, changes=[bad, feat("ai RECEPTIONIST see rival.test", plan="Pro")])]))
    assert "rival.test" not in out.text and "a person checks" in out.text


# ---------------------------------------------------------------- AEGIS round 7 (lead ruling ci-3-r7)
def _pages_run(pages_seq, comp="Podium"):
    reps, pages = [], {}
    for pid, seq in pages_seq.items():
        url = f"https://{pid}.test/pricing"
        pages[pid] = {"competitor": comp, "url": url}
        reps += cw.watch([{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": pid, "url": url, "version": v,
                           "html": _pricing_html(p)} for v, p in enumerate(seq)])
    b = bundle(reps, proposals=[dict(p.__dict__) for p in ga.analyse(list(reps), pages)])
    b["pages"] = pages
    return reps, cb.brief(b)


@pytest.mark.parametrize("name,pages_seq,plan", [
    ("rename_cheaper_with_lane", {"rival-a": [[("Pro", 109, ["Web chat"])], [("Pro AI", 59, ["AI receptionist", "Web chat"])]]},
     "Pro AI"),
    ("new_plan_with_lane", {"rival-b": [[("Pro", 109, ["Web chat"])],
                                        [("Pro", 109, ["Web chat"]), ("Enterprise", 299, ["AI receptionist"])]]},
     "Enterprise"),
    ("moved_between_pages", {"rival-c": [[("Pro", 109, ["Web chat"]), ("Team", 50, [])], [("Team", 50, [])]],
                             "rival-c2": [[("Starter", 19, [])], [("Starter", 19, []), ("Pro", 59, ["AI receptionist"])]]},
     "Pro"),
    ("case_rename_cheaper", {"rival-d": [[("Pro", 109, ["Web chat"])], [("PRO", 59, ["Web chat"])]]}, "PRO"),
])
def test_aegis_r7_repro_a_plan_listed_now_and_not_at_the_start_always_alerts(name, pages_seq, plan):
    """rt-inquisitor new_plan_hides.py (ruling ci-3-r7 item 1): CI-1's new_plan carries no price or feature."""
    reps, out = _pages_run(pages_seq)
    new = [a for a in out.alerts if a.urgent_class == "new_plan"]
    assert len(new) == 1 and _no_number_before_source(new[0])
    assert new[0].text.startswith(f'URGENT (new plan listed): "Podium" — this page now lists a "{plan}" plan it did not '
                                  "list at the start of the week; a person checks. Source: https://")
    page_id = new[0].source_ids[0].rsplit("/v", 1)[0]
    ids = {cb.change_id(r.page_id, r.version, n) for r in reps if r.page_id == page_id for n, c in enumerate(r.changes)
           if c.get("plan") == plan}
    assert set(new[0].source_ids) == ids
    assert "$" not in new[0].text


def test_a_plan_listed_throughout_or_removed_never_gets_the_new_plan_alert():
    out = cb.brief(bundle([rep(changes=[price(109, 99)])]))
    assert [a.urgent_class for a in out.alerts] == ["price_cut"]
    out = cb.brief(bundle([rep(changes=[{"type": "new_plan", "plan": "Pro/Team"}])], pages=[page(url=None)]))
    assert [(a.urgent_class, a.url) for a in out.alerts] == [("new_plan", None)]
    out = cb.brief(bundle([rep(changes=[{"type": "new_plan", "plan": "Pro/Team"}])]))
    assert out.alerts[0].text.startswith('URGENT (new plan listed): "Rival Oak" — this page now lists a plan it did not')
    out = cb.brief(bundle([rep(changes=[{"type": "new_plan", "plan": "Max"}]),
                           rep(version=2, changes=[{"type": "removed_plan", "plan": "Max"}])]))
    assert out.alerts == ()


@pytest.mark.parametrize("seq,want", [
    ([[("Pro", 109, ["AI receptionist", "Web chat"])], [("Pro", 109, ["AI Receptionist", "Web chat"])]],
     '"Podium" now lists "AI Receptionist" on its "Pro" plan; only the way its name is written changed this week.'),
    ([[("Pro", 109, ["Call tracking"])], [("Pro", 109, ["Call Tracking"])]],
     '"Podium" now lists "Call Tracking" on its "Pro" plan; only the way its name is written changed this week.'),
    ([[("Pro", 109, ["AI receptionist"])], [("Pro", 109, ["AI Receptionist"])], [("Pro", 99, ["AI Receptionist"])]],
     '"Podium" now lists "AI Receptionist" on its "Pro" plan; only the way its name is written changed this week.'),
])
def test_aegis_r7_repro_a_recase_is_never_a_removal(seq, want):
    """rt-inquisitor recase_no_longer.py (ruling ci-3-r7 item 2): the state follows the latest version's listing by
    the lane fold; the latest listed variant's text is printed; no lane alert (listed at the start too)."""
    _, out = _pages_run({"rival-r": seq})
    assert want in [x.text for x in out.lines]
    assert "no longer" not in out.text
    assert all(a.urgent_class != "lane_feature" for a in out.alerts)


def test_a_feature_variant_listed_at_the_end_and_none_at_the_start_is_now_listed():
    out = cb.brief(bundle([rep(changes=[feat("AI receptionist", plan="Pro")]),
                           rep(version=2, changes=[feat("AI Receptionist", plan="Pro"),
                                                   feat("AI receptionist", plan="Pro", kind="removed_feature")])]))
    assert [x.text for x in out.lines] == ['"Rival Oak" now lists "AI Receptionist" on its "Pro" plan.']
    assert [a.urgent_class for a in out.alerts] == ["lane_feature"]


def test_aegis_r7_repro_an_unreadable_event_of_a_readable_kind_still_alerts():
    """rt-inquisitor event_vanish.py (ruling ci-3-r7 item 3)."""
    events = [event(event_id="e1", url="https://news.test/b"), event(event_id="e1", url="https://news.test/c"),
              event(event_id="e2", amount_usd=0), event(event_id="e3", counterparty="Yext"),
              event(event_id="e4", kind="ipo"), event(event_id="e5", kind="acquired", counterparty=None,
                                                      url="ftp://news.test/x")]
    out = cb.brief(bundle([], events=events))
    got = [(a.source_ids, a.urgent_class, a.url, a.text) for a in out.alerts]
    assert got == [
        (("e2",), "funding", "https://news.test/story",
         'URGENT (funding): "Rival Oak" — an event record could not be read; a person checks. Source: '
         "https://news.test/story"),
        (("e3",), "funding", "https://news.test/story",
         'URGENT (funding): "Rival Oak" — an event record could not be read; a person checks. Source: '
         "https://news.test/story"),
        (("e1",), "funding", None, 'URGENT (funding): "Rival Oak" — an event record could not be read; a person checks'),
        (("e5",), "acquisition", None,
         'URGENT (acquisition): "Rival Oak" — an event record could not be read; a person checks')]
    assert all(not re.search(r"\d", a.text.split(" Source: ")[0]) for a in out.alerts)


# ---------------------------------------------------------------- AEGIS round 8 (lead ruling ci-3-r8)
def test_aegis_r8_repro_new_plan_alert_speaks_of_the_page():
    """rt-inquisitor new_plan_same_comp.py (ruling ci-3-r8 item 1): one competitor, two pages; "Pro" listed on page A
    all week and added to page B. The alert says this page now lists it, never that the competitor did not."""
    _, out = _pages_run({"rival-a": [[("Pro", 109, [])], [("Pro", 109, [])]],
                         "rival-b": [[("Starter", 19, [])], [("Starter", 19, []), ("Pro", 109, [])]]})
    new = [a for a in out.alerts if a.urgent_class == "new_plan"]
    assert [a.text for a in new] == ['URGENT (new plan listed): "Podium" — this page now lists a "Pro" plan it did '
                                     "not list at the start of the week; a person checks. Source: https://rival-b.test/"
                                     "pricing"]
    assert all("it now lists" not in a.text and "one of its plans" not in a.text for a in out.alerts)


@pytest.mark.parametrize("name,seq", [
    ("new_plan_on_review", [[("Pro", 109, [])], [("Pro", 109, []), ("Enterprise", 299, [])]]),
    ("relist_on_review", [[("Pro", 109, []), ("Team", 50, [])], [("Team", 50, [])], [("Pro", 109, []), ("Team", 50, [])]]),
])
def test_aegis_r8_repro_a_review_change_is_never_stated_in_a_line_and_alerts_read_every_report(name, seq):
    """rt-inquisitor review_change_alerted.py: no LINE names the plan or says it was listed or removed (ruling ci-3-r8
    item 2 for lines); the numberless listing alerts read every report (ruling ci-3-r10 item 1, which replaces r8
    item 2's changed-only scope for them): a plan the latest version lists and the start did not, or one removed and
    listed again, alerts even when a listing change is on a needs_review report."""
    url = "https://rival-r.test/pricing"
    promo = '<div class="promo">x</div>'
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-r", "url": url, "version": v,
              "html": _pricing_html(p).replace("<p class=", (promo if v == 1 else "") + "<p class=")}
             for v, p in enumerate(seq)]
    reps = cw.watch(snaps)
    assert reps[1].status == "needs_review"
    b = bundle(reps)
    b["pages"] = {"rival-r": {"competitor": "Podium", "url": url}}
    out = cb.brief(b)
    assert "Enterprise" not in out.text and "removed and listed" not in out.text and "listed and then" not in out.text
    # a listing change behind the alert is on a review: one "plan listing" alert, no removal asserted (ruling ci-3-r11
    # item 2)
    assert [a.urgent_class for a in out.alerts] == ["listing"]
    assert "removed" not in out.alerts[0].text and "now lists" not in out.alerts[0].text
    assert all(not re.search(r"\d", a.text.split(" Source: ")[0].replace("CI-1", "")) for a in out.alerts)


def test_a_plan_held_over_a_review_names_no_plan_and_no_listing():
    review = rep(version=2, status="needs_review", changes=[{"type": "removed_plan", "plan": "Pro"}],
                 reasons=[cw.R_REST], compared_to=1)
    out = cb.brief(bundle([rep(changes=[price(109, 99)]), review]))
    held = [x.text for x in out.lines if "plan on it" in x.text]
    assert held == ["Page page-1 version 1: a plan on it is changed by a version of this page that CI-1 asks a person "
                    "to check, so the plan's price and features this week are not stated; a person checks; it holds a "
                    "change of an urgent class, alerted without detail."]
    assert "Pro" not in out.text and "removed" not in out.text


def test_aegis_r8_repro_differing_event_copies_drop_the_id_whole():
    """rt-inquisitor event_copy_conflict.py (ruling ci-3-r8 item 3): one valid funding copy and one invalid acquisition
    copy of e7: both dropped, one numberless alert per readable kind, no amount stated."""
    base = {"event_id": "e7", "competitor": "Podium", "url": "https://news.test/a", "counterparty": None}
    events = [dict(base, kind="funding", amount_usd=5000000),
              dict(base, kind="acquired", counterparty="Yext", amount_usd=0)]
    out = cb.brief(bundle([], events=events))
    assert [d for d in out.dropped if d[0] == "e7"] == [("e7", "malformed")] * 2
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("acquisition", ("e7",)), ("funding", ("e7",))]
    assert "$" not in out.text + "".join(a.text for a in out.alerts) and out.lines == ()
    # identical copies stay one record; a True for an int is not identical
    out = cb.brief(bundle([], events=[event(), event()]))
    assert out.duplicates == ("evt-1",) and len(out.lines) == 1
    out = cb.brief(bundle([], events=[event(amount_usd=1), event(amount_usd=True)]))
    assert out.lines == () and [a.source_ids for a in out.alerts] == [("evt-1",)]


@pytest.mark.parametrize("record,sid", [
    (dict(event(), event_id="e 1"), "events[0]"), (dict(event(), event_id=17), "events[0]"),
    ({k: v for k, v in event().items() if k != "event_id"}, "events[0]"), (dict(event(), event_id="e" * 201), "events[0]"),
    (dict(event(), note="x"), "evt-1"),
])
def test_aegis_r8_probe_an_unreadable_event_of_a_readable_kind_alerts_under_its_id_or_place(record, sid):
    """rt-inquisitor probe_events.py (ruling ci-3-r8 item 4): a bad or missing id alerts under its place."""
    out = cb.brief(bundle([], events=[record]))
    assert (sid, "malformed") in out.dropped
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("funding", (sid,))]
    assert cb.EVENT_UNREAD in out.alerts[0].text and _no_number_before_source(out.alerts[0])


# ---------------------------------------------------------------- AEGIS round 9 (lead ruling ci-3-r9)
class _S(str):
    pass


def test_the_door_reads_mappings_sequences_and_str_subclasses_as_plain_values():
    """Ruling ci-3-r9 item 1: an OrderedDict, a tuple and str subclasses are read as plain JSON values at the door."""
    import collections
    good = bundle([rep(changes=[price(99, 79)])])
    for b in ({**good, "reports": tuple(good["reports"])}, {**good, "bundle_id": _S("cib-1")},
              {**good, "lane": {"ours": [_S("AI receptionist")], "not_ours": []}},
              collections.OrderedDict(good),
              {**good, "pages": collections.OrderedDict({_S("page-1"): collections.OrderedDict(
                  {_S("competitor"): _S("Rival Oak"), "url": URL})})}):
        out = cb.brief(b)
        assert [a.urgent_class for a in out.alerts] == ["price_cut"] and out.dropped == ()
    r = cw.VersionReport(_S("page-1"), 1, "changed", [collections.OrderedDict(price(99, 79))], [], 0)
    assert [a.urgent_class for a in cb.brief(bundle([r])).alerts] == ["price_cut"]


def test_aegis_r9_repro_an_ordered_dict_event_is_read_like_a_dict():
    """rt-inquisitor r9_event_mapping_lost.py and r9_event_probes.py A/B."""
    import collections
    import json as _json
    raw = '{"event_id": "e7", "competitor": "Podium", "kind": "funding", "url": "https://news.test/a", ' \
          '"amount_usd": 5000000, "counterparty": null}'
    out = cb.brief(bundle([], events=[_json.loads(raw, object_pairs_hook=collections.OrderedDict)]))
    assert [a.text for a in out.alerts] == ['URGENT (funding): "Podium" raised $5,000,000 in funding. Source: '
                                            "https://news.test/a"]
    base = _json.loads(raw)
    for second in (collections.OrderedDict(dict(base, amount_usd=90000000)), dict(base, event_id=_S("e7"),
                                                                                 amount_usd=90000000)):
        out = cb.brief(bundle([], events=[dict(base), second]))
        assert ("e7", "malformed") in out.dropped and "$" not in "".join(a.text for a in out.alerts)
        assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("funding", ("e7",))]
    # identical copies, one an OrderedDict and one a str-subclass id: one record
    out = cb.brief(bundle([], events=[dict(base), collections.OrderedDict(dict(base, event_id=_S("e7")))]))
    assert out.duplicates == ("e7",) and "$5,000,000" in out.alerts[0].text


def test_aegis_r9_repro_deep_records_are_dropped_alone_and_the_week_is_kept():
    """rt-inquisitor r9_event_deep_copies.py and r9_event_probes.py D: a counterparty nested 500 or 600 deep, given
    twice, is unreadable at the door: the event is dropped (alerted numberless) and the price cut still alerts."""
    for depth in (cb.MAX_DEPTH, 500, 600, 5000):
        d = "x"
        for _ in range(depth):
            d = [d]
        ev = dict(event(event_id="e9", kind="acquired"), counterparty=d)
        out = cb.brief(bundle([rep(changes=[price(109, 79)])], events=[ev, ev]))
        assert [a.urgent_class for a in out.alerts] == ["price_cut", "acquisition"]
        assert ("e9", "malformed") in out.dropped
    wide = dict(event(event_id="e8"), counterparty=["x"] * (cb.MAX_NODES + 1))
    out = cb.brief(bundle([rep(changes=[price(109, 79)])], events=[wide]))
    assert ("e8", "malformed") in out.dropped and [a.urgent_class for a in out.alerts] == ["price_cut", "funding"]


def test_a_record_with_a_key_that_is_not_text_is_malformed_alone():
    out = cb.brief(bundle([rep(changes=[price(109, 79)])], events=[{**event(), 7: "x"}]))
    assert ("evt-1", "malformed") in out.dropped and [a.urgent_class for a in out.alerts] == ["price_cut", "funding"]


def test_aegis_r9_repro_differing_proposal_copies_drop_the_id_under_its_own_label():
    """rt-inquisitor r9_proposal_copy_conflict.py (ruling ci-3-r9 item 2)."""
    url = "https://rival-p.test/pricing"
    reports, props, out = _chain("rival-p", url, [_pricing_html([("Pro", p, [])]) for p in (109, 79)])
    p0 = dict(props[0].__dict__)
    b = bundle(reports, proposals=[p0, dict(p0, reason="no gap", decision="no_gap", note="x")])
    b["pages"] = {"rival-p": {"competitor": "Podium", "url": url}}
    out = cb.brief(b)
    assert [d for d in out.dropped if d[0] == p0["proposal_id"]] == [(p0["proposal_id"], "proposal_conflict")] * 2
    assert all(p0["proposal_id"] not in x.text for x in out.lines)
    assert "conflicting proposal copies: 2." in out.text and [a.urgent_class for a in out.alerts] == ["price_cut"]


def test_differing_report_copies_drop_the_id_whole_even_when_one_is_invalid():
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), rep(changes=[price(109, 79)], compared_to=5)]))
    assert out.dropped.count(("page-1/v1", "malformed")) == 2
    assert [a.urgent_class for a in out.alerts] == ["incomplete"]


@pytest.mark.parametrize("seq,promo_at", [
    ([[("Pro", 109, [])], [("Pro", 109, []), ("Enterprise", 299, [])], [("Pro", 109, [])]], 2),
    ([[("Pro", 109, [])], [("Pro", 109, []), ("Ent", 299, [])], [("Pro", 109, [])], [("Pro", 109, []), ("Ent", 199, [])]], 3),
])
def test_aegis_r9_repro_a_new_plan_later_touched_by_a_review_still_alerts_numberless(seq, promo_at):
    """rt-inquisitor r9_new_plan_then_review.py and r9_misc.py (ruling ci-3-r9 item 3)."""
    url = "https://rival-n.test/pricing"
    promo = '<div class="promo">x</div>'
    snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-n", "url": url, "version": v,
              "html": _pricing_html(p).replace("<p class=", (promo if v == promo_at else "") + "<p class=")}
             for v, p in enumerate(seq)]
    reps = cw.watch(snaps)
    assert reps[promo_at].status == "needs_review" and reps[1].status == "changed"
    b = bundle(reps, proposals=[dict(p.__dict__) for p in ga.analyse(list(reps), {"rival-n": {"competitor": "Podium",
                                                                                            "url": url}})])
    b["pages"] = {"rival-n": {"competitor": "Podium", "url": url}}
    out = cb.brief(b)
    # a listing change on the review: one "plan listing" alert for the plan (ruling ci-3-r11 item 2)
    new = [a for a in out.alerts if a.urgent_class == "listing"]
    assert [a.text for a in new] == ['URGENT (plan listing): "Podium" \u2014 this week\'s captures of this page disagree '
                                     f'on whether the "{"Enterprise" if promo_at == 2 else "Ent"}" plan is listed, and '
                                     "CI-1 asks a person to check some of them; a person checks. Source: " + url]
    assert "rival-n/v1#0" in new[0].source_ids


def test_aegis_r9_the_clash_counts_dropped_ids_and_an_unread_event_names_only_what_every_copy_names():
    """rt-inquisitor r9_misc.py (1) and r9_event_probes.py C (ruling ci-3-r9 item 4)."""
    r = rep(changes=[price(99, 119)])
    out = cb.brief(bundle([r], proposals=[proposal(proposal_id="evt-1")], events=[event(), event(amount_usd=6)]))
    assert all("evt-1" not in x.text for x in out.lines)
    assert out.dropped.count(("evt-1", "malformed")) == 3
    out = cb.brief(bundle([], events=[event(event_id="e8"), event(event_id="e8", competitor=None, amount_usd=7)]))
    assert [a.text for a in out.alerts] == ["URGENT (funding): a competitor \u2014 an event record could not be read; "
                                            "a person checks. Source: https://news.test/story"]


# ---------------------------------------------------------------- AEGIS round 10 (lead ruling ci-3-r10)
_R10_PROMO = '<div class="promo">x</div>'


def _r10_page(plans, promo=False):
    s = "".join(f'<section class="plan" data-plan="{n}"><h3>{n}</h3><span class="price">${p}/mo</span>'
                f'<ul class="features"></ul></section>' for n, p in plans)
    return f'<html><head></head><body>{s}{_R10_PROMO if promo else ""}<p class="terms">Setup fee of $299 applies.</p>' \
        "</body></html>"


def _r10_run(pid, htmls):
    u = f"https://{pid}.test/pricing"
    pg = {pid: {"competitor": "Podium", "url": u}}
    rs = cw.watch([{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": pid, "url": u, "version": v, "html": h}
                   for v, h in enumerate(htmls)])
    b = {"bundle_id": "b1", "week_of": "2026-11-23", "reports": list(rs), "pages": pg,
         "proposals": [dict(p.__dict__) for p in ga.analyse(list(rs), pg)], "events": [],
         "lane": {"ours": ["AI receptionist"], "not_ours": ["Web chat"]}}
    return rs, cb.brief(b)


def test_aegis_r10_repro_a_plan_removed_on_a_review_and_listed_again_alerts_relisted():
    """rt-inquisitor r10_review_removed_then_new.py (ruling ci-3-r10 item 1)."""
    rs, out = _r10_run("rival-r", [_r10_page([("Pro", 109), ("Ent", 299)]), _r10_page([("Pro", 109)], True),
                                   _r10_page([("Pro", 109), ("Ent", 199)], True)])
    assert [r.status for r in rs] == ["baseline", "needs_review", "changed"]
    assert [a.text for a in out.alerts] == ['URGENT (plan listing): "Podium" \u2014 this week\'s captures of this page '
                                            'disagree on whether the "Ent" plan is listed, and CI-1 asks a person to '
                                            "check some of them; a person checks. Source: https://rival-r.test/pricing"]
    assert out.alerts[0].source_ids == ("rival-r/v1#0", "rival-r/v2#0") and "$199" not in out.text


def test_aegis_r10_repro_a_plan_first_listed_on_a_review_and_listed_at_the_end_alerts_new_plan():
    """rt-inquisitor r10_new_plan_first_on_review.py (ruling ci-3-r10 item 1)."""
    rs, out = _r10_run("rival-f", [_r10_page([("Pro", 109)]), _r10_page([("Pro", 109), ("Ent", 299)], True),
                                   _r10_page([("Pro", 109)]), _r10_page([("Pro", 109), ("Ent", 199)])])
    assert [r.status for r in rs] == ["baseline", "needs_review", "needs_review", "changed"]
    assert [a.urgent_class for a in out.alerts] == ["listing"]          # one per plan (ruling ci-3-r11 item 2)
    assert out.alerts[0].source_ids == ("rival-f/v1#0", "rival-f/v2#0", "rival-f/v3#0")


R10_NO_PROMO_DIGEST = "a729d980394c092ce3243451833c1a97fa67e06d0d2af85a276783f8866195ff"   # computed at c3c59c41


def test_aegis_r10_every_four_version_week_of_one_plan_alerts_its_urgent_outcome():
    """rt-inquisitor r10_enum_relist.py, ported (ruling ci-3-r10 item 1): every four-version week of a plan "Ent"
    (absent, $299 or $199 per version) beside a steady "Pro", a promo block on or off per version after the first
    (a version CI-1 then marks needs_review). A week whose truth is urgent (listed at the start and the end at a lower
    price, or listed at the end and not at the start), whose last listing change is on a changed report and whose cut
    is not itself a price change on a review, gets an alert of some class. The 81 weeks with no promo give
    byte-for-byte what round 9 gave (the digest of their text, lines and alerts)."""
    import hashlib
    import itertools
    weeks, urgent, holes, control = 0, 0, [], hashlib.sha256()
    for st in itertools.product((None, 299, 199), repeat=4):
        for pr in itertools.product((0, 1), repeat=4):
            if pr[0]:
                continue
            rs, out = _r10_run("rival-e", [_r10_page([("Pro", 109)] + ([("Ent", p)] if p else []), bool(f))
                                           for p, f in zip(st, pr)])
            weeks += 1
            if not any(pr):
                control.update(repr((out.text, out.lines, out.alerts)).encode())
            if not ((st[0] and st[3] and st[3] < st[0]) or (st[0] is None and st[3] is not None)):
                continue
            urgent += 1
            ent = [(r.status, c) for r in rs for c in r.changes if c.get("plan") == "Ent"]
            listing = [e for e in ent if e[1]["type"] in ("new_plan", "removed_plan")]
            review_cut = any(s_ == "needs_review" and c["type"] == "price_change" and c["to"] < c["from"]
                             for s_, c in ent)
            if listing and listing[-1][0] == "changed" and not review_cut and not out.alerts:
                holes.append((st, pr))
    assert (weeks, urgent) == (648, 216)
    assert holes == []
    assert control.hexdigest() == R10_NO_PROMO_DIGEST


def test_aegis_r10_repro_a_mapping_form_report_groups_with_its_copies_and_holes_its_page():
    """rt-inquisitor r10_report_copy_forms.py (ruling ci-3-r10 item 2)."""
    import dataclasses
    rs, _ = _r10_run("rival-d", [_r10_page([("Pro", 109)]), _r10_page([("Pro", 79)])])
    u = "https://rival-d.test/pricing"
    for reports in ([rs[0], rs[1], dict(dataclasses.asdict(rs[1]), status="needs_review", reasons=[cw.R_REST])],
                    [rs[0], dataclasses.asdict(rs[1])]):
        b = bundle(reports)
        b["pages"] = {"rival-d": {"competitor": "Podium", "url": u}}
        out = cb.brief(b)
        assert ("rival-d/v1", "malformed") in out.dropped and not any(d[0].startswith("reports[") for d in out.dropped)
        assert [a.urgent_class for a in out.alerts] == ["incomplete"] and "$79" not in out.text
        assert any("captures of this page are incomplete" in x.text for x in out.lines)
    # with no readable id it stays a place
    out = cb.brief(bundle([{"page_id": 7, "version": 1}]))
    assert out.dropped == (("reports[0]", "malformed"),)


def test_aegis_r10_repro_huge_or_non_finite_numbers_drop_their_record_alone():
    """rt-inquisitor r10_huge_int_copies.py (ruling ci-3-r10 item 3): the 4,301-digit copies, an int past 10**15 and a
    NaN are unreadable at the door; the record is dropped alone and the week (its price cut) is kept."""
    for amount in (10 ** 4300, 10 ** 15 + 1, -(10 ** 15) - 1, float("nan"), float("inf")):
        ev = dict(event(event_id="e1"), amount_usd=amount)
        out = cb.brief(bundle([rep(changes=[price(109, 79)])], events=[ev, dict(ev)]))
        assert [a.urgent_class for a in out.alerts] == ["price_cut", "funding"]
        assert ("e1", "malformed") in out.dropped
    out = cb.brief(bundle([rep(changes=[price(109, 79)])], events=[dict(event(), amount_usd=10 ** 13)]))
    assert "$10,000,000,000,000" in out.text
    assert cb._same({"a": [1, True]}, {"a": [1, True]}) and not cb._same({"a": [1]}, {"a": [True]})
    assert not cb._same({"a": 1}, {"a": 1.0}) and not cb._same([float("nan")], [float("nan")])


# ---------------------------------------------------------------- AEGIS round 11 (lead ruling ci-3-r11)
def _r11_body(alert):
    return alert.text.split(" Source: ")[0].replace("CI-1", "")


def test_aegis_r11_repro_a_cut_seen_only_on_a_review_alerts_without_a_number():
    """rt-inquisitor r11_review_cut_no_alert.py (ruling ci-3-r11 item 1): a promo banner plus a price cut."""
    banner = '<div class="promo">Black Friday: save on every plan</div>'
    rs, out = _r10_run("rival-k", [_r10_page([("Pro", 299)]),
                                   _r10_page([("Pro", 199)]).replace("<p class=", banner + "<p class=")])
    assert rs[1].status == "needs_review"
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("price_cut", ("rival-k/v1#0",))]
    assert out.alerts[0].text == ('URGENT (lower listed price): "Podium" — a version of this page that CI-1 asks a '
                                  'person to check shows a lower listed price on the "Pro" plan; a person checks. '
                                  "Source: https://rival-k.test/pricing")
    assert not re.search(r"[0-9$]", _r11_body(out.alerts[0])) and "$199" not in out.text


def test_a_review_alert_never_duplicates_a_class_already_alerted_for_that_plan():
    review = rep(version=2, status="needs_review", changes=[price(79, 69)], reasons=[cw.R_REST], compared_to=1)
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), review]))
    assert [a.urgent_class for a in out.alerts] == ["price_cut"]          # the held line's cut covers the review's
    review = rep(version=2, status="needs_review", changes=[price(50, 40, plan="Team")], reasons=[cw.R_REST],
                 compared_to=1)
    out = cb.brief(bundle([rep(changes=[price(109, 79)]), review]))
    assert [(a.urgent_class, a.source_ids) for a in out.alerts] == [("price_cut", ("page-1/v1#0",)),
                                                                   ("price_cut", ("page-1/v2#0",))]


def test_aegis_r11_repro_an_address_or_kind_round_trip_gives_one_listing_alert_per_plan_and_no_removal_claim():
    """rt-inquisitor r11_address_roundtrip.py (ruling ci-3-r11 item 2)."""
    plans = [("Starter", 29), ("Pro", 79), ("Team", 149), ("Max", 299)]
    a, b_ = "https://rival-x.test/pricing", "https://rival-x.test/enterprise"
    for middle in ({"url": b_, "html": _r10_page([("Enterprise", 999)])},
                   {"url": a, "html": _changelog_html([("ship", 3, "Web chat")])}):
        snaps = [{"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-x", "url": a, "version": 0,
                  "html": _r10_page(plans)},
                 {"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-x", "version": 1, **middle},
                 {"fixture": cw.FIXTURE_LABEL, "pool": "ci-watch", "page_id": "rival-x", "url": a, "version": 2,
                  "html": _r10_page(plans)}]
        rs = cw.watch(snaps)
        b = bundle(rs)
        b["pages"] = {"rival-x": {"competitor": "Podium", "url": a}}
        out = cb.brief(b)
        assert [r.status for r in rs] == ["baseline", "needs_review", "needs_review"]
        assert [x.urgent_class for x in out.alerts] == ["listing"] * 4
        assert all("removed" not in x.text and "now lists" not in x.text for x in out.alerts)
        assert sorted(x.text.split('"')[3] for x in out.alerts) == sorted(p for p, _ in plans)


R11_NO_PROMO_DIGEST = "c5adc158dfa77d182b4261ecf1ada619cba3c4a129e888ed3e1361cedcb3c547"   # computed at 196495c7


def test_aegis_r11_every_week_with_a_price_cut_dimension_alerts_its_urgent_outcome_and_states_no_review_number():
    """The r10 enumerator extended with a price-cut dimension (ruling ci-3-r11, bars): "Ent" absent, $299 or $199 per
    version; "Pro" $109 at the start and $109 or $89 after; a promo block (a version CI-1 marks needs_review) on or off
    after the first. Every week whose truth is urgent (Ent or Pro lower at the end than at the start, or Ent listed at
    the end and not at the start) gets an alert carrying a change of that plan; no line cites a review change outside
    "a person checks", no alert citing one holds a digit or "$"; the weeks with no promo give round 10's output."""
    import hashlib
    import itertools
    weeks, urgent, holes, numbers, control = 0, 0, [], [], hashlib.sha256()
    for st in itertools.product((None, 299, 199), repeat=4):
        for pro in itertools.product((109, 89), repeat=3):
            pp = (109,) + pro
            for pr in itertools.product((0, 1), repeat=3):
                pr = (0,) + pr
                rs, out = _r10_run("rival-e", [_r10_page([("Pro", a)] + ([("Ent", p)] if p else []), bool(f))
                                               for a, p, f in zip(pp, st, pr)])
                weeks += 1
                if not any(pr):
                    control.update(repr((out.text, out.lines, out.alerts)).encode())
                status = {cb.report_id(r.page_id, r.version): r.status for r in rs}
                ids = {plan: {cb.change_id("rival-e", r.version, n) for r in rs for n, c in enumerate(r.changes)
                              if c.get("plan") == plan} for plan in ("Ent", "Pro")}
                truth = {"Ent": (st[0] and st[3] and st[3] < st[0]) or (st[0] is None and st[3] is not None),
                         "Pro": pp[3] < pp[0]}
                for plan, due in truth.items():
                    if due:
                        urgent += 1
                        if not any(set(a.source_ids) & ids[plan] for a in out.alerts):
                            holes.append((plan, st, pp, pr))
                for x in out.lines:
                    if any(status.get(s.rsplit("#", 1)[0]) == "needs_review" for s in x.source_ids if "#" in s) and \
                            x.section != "person_checks":
                        numbers.append(x.text)
                for a in out.alerts:
                    if any(status.get(s.rsplit("#", 1)[0]) == "needs_review" for s in a.source_ids if "#" in s) and \
                            re.search(r"[0-9$]", _r11_body(a)):
                        numbers.append(a.text)
    assert weeks == 5184 and urgent > 0
    assert holes == [] and numbers == []
    assert control.hexdigest() == R11_NO_PROMO_DIGEST
