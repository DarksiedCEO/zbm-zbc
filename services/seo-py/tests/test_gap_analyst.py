"""CI-2 gap analyst: the rules, every must-never, hostile input, CI-1's real output shape, and certification against
the shared MVP fixture pool (CI gap corpus). The key is the generator's planted (synthetic) call; this test never
imports the pool's oracle."""

import ast
import copy
import re
import sys
from pathlib import Path
from unittest import mock

import pytest

import change_watcher as cw
import gap_analyst as ga

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "gap_analyst.py"
URL = "https://rival-abc123.test/pricing"
FIELDS = ("change_id", "decision", "agent", "bar_id", "competitor", "evidence_url")


def rep(*changes, status="changed", page_id="page-1", version=3, reasons=None, compared_to="auto"):
    if reasons is None:
        reasons = ("something outside the known page sections changed; a person checks",) \
            if status in ("needs_review", "refused") else ()
    if compared_to == "auto":
        compared_to = None if status in ("baseline", "refused") else version - 1
    return cw.VersionReport(page_id, version, status, tuple(changes), tuple(reasons), compared_to)


def reg(competitor="Semrush", url=URL, page_id="page-1"):
    return {page_id: {"competitor": competitor, "url": url}}


def one(change, competitor="Semrush", url=URL, **kw):
    out = ga.analyse([rep(change, **kw)], reg(competitor, url))
    assert len(out) == 1
    return out[0]


SHIP_RANK = {"type": "new_feature", "feature": "Rank tracking"}                 # a changelog ship
ADD_RANK_PRO = {"type": "new_feature", "plan": "Pro", "feature": "Rank tracking"}   # an add on a pricing plan


# ---------------------------------------------------------------- the rules
def test_an_in_lane_ship_by_a_listed_competitor_is_proposed_with_evidence_and_a_suggested_bar():
    p = one(SHIP_RANK)
    row = next(r for r in ga.PARITY_TABLE if r.bar_id == "SEO-X2/position-match")
    assert (p.decision, p.agent, p.bar_id, p.current_bar) == ("propose", "SEO-X2", row.bar_id, row.current_bar)
    assert p.change_id == "page-1/v3#0" and p.evidence_url == URL and p.competitor == "Semrush"
    assert p.suggested_bar.startswith(row.current_bar) and "'Rank tracking'" in p.suggested_bar
    assert p.reason.startswith(ga.R_IN_LANE) and p.proposal_id.startswith("gap-")
    assert "(CI-1 change page-1/v3#0)" in p.reason and "(CI-1 change page-1/v3#0)" in p.suggested_bar


def test_no_sentence_calls_a_capability_new_or_shipped_by_the_competitor():
    for change in (SHIP_RANK, ADD_RANK_PRO, {"type": "removed_feature", "feature": "Rank tracking"}):
        p = one(change)
        for text in (p.reason, p.suggested_bar or ""):
            assert not re.search(r"\bnew\b|shipped '|Semrush shipped", text, re.I), text
    assert "Semrush now lists 'Rank tracking' as shipped on its changelog" in one(SHIP_RANK).reason
    assert "Semrush now lists 'Rank tracking' on its 'Pro' plan" in one(ADD_RANK_PRO).reason


def test_an_add_on_a_pricing_plan_goes_to_andre_because_the_report_hides_unchanged_plans():
    p = one(ADD_RANK_PRO)
    assert (p.decision, p.bar_id, p.suggested_bar) == ("andre_decides", "SEO-X2/position-match", None)
    assert p.reason.startswith(ga.R_PLAN_UNSEEN + ": ")


def _ci1(mode):
    """CI-1's real reports for a page whose 'Pro' plan already lists 'Rank tracking' at baseline (AEGIS repro)."""
    def page(basic, pro):
        li = lambda fs: "".join(f"<li>{f}</li>" for f in fs)        # noqa: E731
        return ("<html><head></head><body>"
                f'<section class="plan" data-plan="Basic"><h3>Basic</h3><span class="price">$49/mo</span>'
                f'<ul class="features">{li(basic)}</ul></section>'
                f'<section class="plan" data-plan="Pro"><h3>Pro</h3><span class="price">$99/mo</span>'
                f'<ul class="features">{li(pro)}</ul></section>'
                '<p class="terms">Billed monthly.</p></body></html>')
    v1 = page(["Web chat"], ["Web chat", "Rank tracking"])
    v2 = page(["Web chat", "Rank tracking"], ["Web chat"] if mode == "moved" else ["Web chat", "Rank tracking"])
    return cw.watch([{"page_id": "page-1", "url": URL, "version": v, "html": h, "fixture": cw.FIXTURE_LABEL}
                     for v, h in ((1, v1), (2, v2))])


def test_aegis_repro_a_capability_added_to_a_second_plan_is_not_proposed():
    reports = _ci1("added")
    assert reports[1].changes == ({"type": "new_feature", "plan": "Basic", "feature": "Rank tracking"},)
    (p,) = ga.analyse(reports, reg())
    assert (p.decision, p.bar_id) == ("andre_decides", "SEO-X2/position-match")
    assert p.reason.startswith(ga.R_PLAN_UNSEEN)


def test_aegis_repro_a_capability_moved_down_a_tier_is_not_proposed():
    reports = _ci1("moved")
    out = ga.analyse(reports, reg())
    assert [(p.decision, p.reason.split(":")[0]) for p in out] == [
        ("andre_decides", ga.R_MOVED), ("no_gap", ga.R_REMOVED_FEATURE)]


def test_a_changelog_ship_the_same_report_also_removes_is_not_proposed():
    out = ga.analyse([rep({"type": "removed_feature", "feature": "Rank tracking"}, SHIP_RANK)], reg())
    assert [p.decision for p in out] == ["no_gap", "andre_decides"] and out[1].reason.startswith(ga.R_MOVED)


def test_one_proposal_per_competitor_feature_and_bar_in_a_call():
    out = ga.analyse([rep(SHIP_RANK, SHIP_RANK, page_id="a", version=2), rep(SHIP_RANK, page_id="b", version=4),
                      rep(SHIP_RANK, page_id="c", version=1)],
                     {"a": {"competitor": "Semrush", "url": URL}, "b": {"competitor": "Semrush", "url": URL},
                      "c": {"competitor": "SE Ranking", "url": URL}})
    assert [(p.change_id, p.decision) for p in out] == [
        ("a/v2#0", "propose"), ("a/v2#1", "andre_decides"), ("b/v4#0", "andre_decides"), ("c/v1#0", "propose")]
    assert out[1].reason.startswith(ga.R_ALREADY_PROPOSED) and out[1].suggested_bar is None
    many = ga.analyse([rep(*[dict(ADD_RANK_PRO, plan=n) for n in ("A", "B", "C")])], reg())
    assert [p.decision for p in many] == ["andre_decides"] * 3          # added to several plans at once


def test_a_changelog_ship_without_a_plan_is_proposed():
    assert one({"type": "new_feature", "feature": "Listing sync"}, competitor="Yext").decision == "propose"


def test_an_in_lane_ship_by_a_competitor_the_bar_does_not_name_goes_to_andre_with_the_bar():
    p = one(SHIP_RANK, competitor="Yext")
    assert (p.decision, p.agent, p.bar_id, p.reason.split(":")[0]) == \
        ("andre_decides", "SEO-X2", "SEO-X2/position-match", ga.R_OUTSIDE_BEAT)
    assert p.suggested_bar is None


@pytest.mark.parametrize("change, decision, reason", [
    ({"type": "new_feature", "feature": "Web chat"}, "andre_decides", ga.R_OUT_OF_LANE),
    ({"type": "new_feature", "plan": "Pro", "feature": "Team inbox"}, "andre_decides", ga.R_OUT_OF_LANE),
    ({"type": "new_feature", "feature": "Loyalty points"}, "andre_decides", ga.R_UNKNOWN_FEATURE),
    ({"type": "removed_feature", "feature": "Rank tracking"}, "no_gap", ga.R_REMOVED_FEATURE),
    ({"type": "removed_feature", "plan": "Pro", "feature": "Loyalty points"}, "no_gap", ga.R_REMOVED_FEATURE),
    ({"type": "removed_plan", "plan": "Pro"}, "no_gap", ga.R_REMOVED_PLAN),
    ({"type": "price_change", "plan": "Pro", "from": 99, "to": 129}, "no_gap", ga.R_PRICE_RISE),
    ({"type": "price_change", "plan": "Pro", "from": 129, "to": 99}, "andre_decides", ga.R_PRICE_CUT),
    ({"type": "price_change", "plan": "Pro", "from": 99, "to": -1}, "andre_decides", ga.R_NEGATIVE_PRICE),
    ({"type": "price_change", "plan": "Pro", "from": -5, "to": 10}, "andre_decides", ga.R_NEGATIVE_PRICE),
    ({"type": "new_plan", "plan": "Plan 4"}, "andre_decides", ga.R_NEW_PLAN),
    ({"type": "terms_change", "from": "Cancel anytime.", "to": "12-month agreement required."}, "andre_decides",
     ga.R_TERMS),
])
def test_each_change_type(change, decision, reason):
    p = one(change)
    assert p.decision == decision and p.reason.startswith(reason + ": ")
    assert p.suggested_bar is None


def test_a_rewritten_changelog_goes_to_andre():
    p = one({"type": "changelog_rewritten"}, status="needs_review")
    assert p.decision == "andre_decides" and p.reason.startswith(ga.R_CI1_REVIEW)


def test_the_drafted_out_of_lane_list_is_kept_but_never_gives_no_gap():
    assert {"Team inbox", "Web chat", "Two-way texting"} <= ga.OUT_OF_LANE
    for competitor in ("Podium", "Birdeye"):
        for feature in sorted(ga.OUT_OF_LANE):
            p = one({"type": "new_feature", "feature": feature}, competitor=competitor)
            assert p.decision == "andre_decides" and "not yet confirmed" in p.reason


def test_a_removed_in_lane_feature_names_the_bar_but_is_no_gap():
    p = one({"type": "removed_feature", "feature": "Rank tracking"})
    assert (p.decision, p.bar_id) == ("no_gap", "SEO-X2/position-match")


@pytest.mark.parametrize("feature", ["rank tracking", "RANK TRACKING", "Rank tracking Pro", "Rank  tracking",
                                     " Rank tracking", "Rank tracking ", "Rank-tracking", "Rank trackings"])
def test_a_near_match_is_never_a_match(feature):
    p = one(dict(SHIP_RANK, feature=feature))
    assert p.decision == "andre_decides" and p.bar_id is None


@pytest.mark.parametrize("competitor, feature", [
    ("Semrush", "Rаnk tracking"), ("Semrush", "Rank​tracking"), ("Sem​rush", "Rank tracking"),
    ("Semrush", "Ｒank tracking"), ("Semrush", "Rank tracking "), ("Semruѕh", "Rank tracking")])
def test_look_alikes_and_invisibles_go_to_andre(competitor, feature):
    p = one(dict(SHIP_RANK, feature=feature), competitor=competitor)
    assert p.decision == "andre_decides" and p.reason.startswith(ga.R_NON_ASCII)


def test_a_look_alike_in_a_field_that_would_be_no_gap_still_goes_to_andre():
    assert one({"type": "removed_plan", "plan": "Prо"}).decision == "andre_decides"
    assert one({"type": "price_change", "plan": "P​ro", "from": 1, "to": 2}).decision == "andre_decides"


def test_an_unknown_competitor_goes_to_andre():
    p = one(SHIP_RANK, competitor="Acme Rivals")
    assert p.decision == "andre_decides" and p.reason.startswith(ga.R_UNKNOWN_COMPETITOR)
    assert one(SHIP_RANK, competitor="semrush").decision == "andre_decides"


def test_ci1_review_beats_everything_after_the_evidence_rule():
    p = one(SHIP_RANK, status="needs_review")
    assert p.decision == "andre_decides" and p.reason.startswith(ga.R_CI1_REVIEW) and p.evidence_url == URL


@pytest.mark.parametrize("status", ["baseline", "no_change", "refused"])
def test_reports_without_changes_yield_nothing(status):
    assert ga.analyse([rep(status=status)], reg()) == ()


def test_every_change_in_a_report_gets_one_record_in_order():
    out = ga.analyse([rep(SHIP_RANK, {"type": "removed_plan", "plan": "Pro"}, {"type": "new_plan", "plan": "X"})],
                     reg())
    assert [p.change_id for p in out] == ["page-1/v3#0", "page-1/v3#1", "page-1/v3#2"]
    assert [p.decision for p in out] == ["propose", "no_gap", "andre_decides"]
    assert len({p.proposal_id for p in out}) == 3


def test_output_is_sorted_and_deterministic():
    reports = [rep(SHIP_RANK, page_id="b", version=2), rep(SHIP_RANK, page_id="b", version=1),
               rep(SHIP_RANK, page_id="a", version=5)]
    pages = {"a": {"competitor": "Semrush", "url": URL}, "b": {"competitor": "Semrush", "url": URL}}
    a, b = ga.analyse(reports, pages), ga.analyse(list(reversed(reports)), pages)
    assert a == b and [p.change_id for p in a] == ["a/v5#0", "b/v1#0", "b/v2#0"]


# ---------------------------------------------------------------- must-never: propose without an evidence link
@pytest.mark.parametrize("url", ["https://fixture@rival.test/p", "https://rival.test/p?session=x",
                                 "https://rival.test/p?a=1&token=x", "https://rival.test/p#access_token=x",
                                 "https://rival.test\\p", "ftp://rival.test/p", "javascript:alert(1)",
                                 "https://rival.test/p q", "https://rivаl.test/p", "//rival.test/p",
                                 "https://rival.test/p?%74oken=x", "https://rival.test/p?a[token]=x",
                                 "https://rival.test:99999/pricing", "https://rival.test:0/p", "http://0/",
                                 "https://localhost/pricing", "https://app.localhost/p", "http://intranet/p",
                                 "http://10.0.0.1/p", "http://127.1/p", "https://rival.test./p",
                                 "https://rival.123/p"])
def test_never_propose_without_a_usable_evidence_link(url):
    p = one(SHIP_RANK, url=url)
    assert (p.decision, p.evidence_url, p.reason.split(":")[0]) == ("andre_decides", None, ga.R_NO_EVIDENCE)
    assert p.competitor == "Semrush"


@pytest.mark.parametrize("url", ["https://rival.test/p", "http://rival-1.example.com:8080/x?y=1",
                                 "https://a.b.test:65535/", "https://rival.test:1/p"])
def test_a_usable_public_address_is_kept_as_the_evidence_link(url):
    p = one(SHIP_RANK, url=url)
    assert (p.decision, p.evidence_url) == ("propose", url)


def test_aegis_repro_an_unopenable_link_is_never_proposed():
    from urllib.parse import urlsplit
    for url in ("https://rival-podium.test:99999/pricing", "http://0/", "https://localhost/pricing"):
        p = one(SHIP_RANK, competitor="Semrush", url=url)
        assert (p.decision, p.evidence_url) == ("andre_decides", None)
    with pytest.raises(ValueError):
        urlsplit("https://rival-podium.test:99999/pricing").port


def test_the_evidence_link_is_the_registry_address_and_the_report_holds_none_to_bind_it_to():
    assert tuple(cw.VersionReport.__dataclass_fields__) == (
        "page_id", "version", "status", "changes", "reasons", "compared_to")
    assert one(SHIP_RANK, url="https://other.test/x").evidence_url == "https://other.test/x"


def test_never_propose_for_a_page_missing_from_the_registry():
    out = ga.analyse([rep(SHIP_RANK, page_id="other")], reg())
    assert (out[0].decision, out[0].evidence_url, out[0].competitor) == ("andre_decides", None, None)
    assert ga.analyse([rep(SHIP_RANK)], {})[0].decision == "andre_decides"


def test_the_record_guard_refuses_a_propose_without_evidence_even_if_the_rules_were_bypassed():
    with mock.patch.object(ga, "_one", lambda pid, v, st, i, c, r, sib, done: ga._record(
            f"{pid}/v{v}#{i}", None, "Semrush", c, "propose", ga._BY_FEATURE["Rank tracking"], ga.R_IN_LANE)):
        p = ga.analyse([rep(SHIP_RANK)], reg())[0]
    assert (p.decision, p.suggested_bar, p.reason) == ("andre_decides", None, ga.R_NO_EVIDENCE)


# ---------------------------------------------------------------- must-never: a competitor number not in the record
def _numbers_ok(p, change):
    allowed = set()
    for v in list(change.values()) + [p.competitor or "", p.current_bar or ""]:
        allowed |= set(re.findall(r"\d+", str(v)))
    cite = f"(CI-1 change {p.change_id})"                     # the citation is exempt, nothing else
    return all(set(re.findall(r"\d+", (s or "").replace(cite, ""))) <= allowed for s in (p.reason, p.suggested_bar))


def test_reason_templates_hold_no_digits():
    for name in dir(ga):
        if name.startswith("R_"):
            assert not re.search(r"[\d:]", getattr(ga, name)), name


def test_a_price_reason_states_only_the_records_numbers():
    c = {"type": "price_change", "plan": "Pro", "from": 129, "to": 99}
    p = one(c)
    assert "$129/mo" in p.reason and "$99/mo" in p.reason and _numbers_ok(p, c)


def test_the_number_guard_withholds_a_sentence_with_an_invented_number():
    with mock.patch.object(ga, "R_IN_LANE", "Semrush now tracks 500 keywords"):
        p = one(SHIP_RANK)
    assert (p.decision, p.suggested_bar, p.reason) == ("andre_decides", None, ga.R_NUMBER_GUARD)
    with mock.patch.object(ga, "R_PRICE_CUT", "cut by 30%"):
        assert one({"type": "price_change", "plan": "Pro", "from": 129, "to": 99}).reason == ga.R_NUMBER_GUARD


# ---------------------------------------------------------------- must-never: auto-apply
def test_the_module_has_no_io_and_no_apply_path():
    tree = ast.parse(SRC.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in ("open", "eval", "exec", "__import__", "print")
        elif isinstance(node, (ast.FunctionDef, ast.Name)):
            name = node.name if isinstance(node, ast.FunctionDef) else node.id
            assert not re.search(r"apply|send|write|post|publish|commit", name, re.I), name
    assert imported <= {"__future__", "hashlib", "re", "dataclasses", "typing", "urllib.parse", "change_watcher"}


def test_outputs_and_the_table_are_frozen_and_the_input_is_unchanged():
    reports, pages = [rep(SHIP_RANK, {"type": "removed_plan", "plan": "Pro"})], reg()
    before, table = copy.deepcopy((reports, pages)), copy.deepcopy(ga.PARITY_TABLE)
    out = ga.analyse(reports, pages)
    assert (reports, pages) == before and ga.PARITY_TABLE == table
    with pytest.raises(Exception):
        out[0].decision = "applied"
    with pytest.raises(Exception):
        ga.PARITY_TABLE[0].current_bar = "x"
    assert type(out) is tuple and all(type(r.competitors) is tuple and type(r.lane_features) is tuple
                                      for r in ga.PARITY_TABLE)


def test_the_proposal_fields_are_the_stable_contract():
    assert tuple(ga.Proposal.__dataclass_fields__) == (
        "proposal_id", "change_id", "evidence_url", "competitor", "agent", "bar_id", "current_bar", "suggested_bar",
        "reason", "decision")


# ---------------------------------------------------------------- the parity table
def test_the_table_cites_the_spec_and_is_consistent():
    assert "spec-2026-11-21-mvp-32-agent-draft-specs.md" in ga.SPEC_SOURCE
    assert len({r.bar_id for r in ga.PARITY_TABLE}) == len(ga.PARITY_TABLE)
    feats = [f for r in ga.PARITY_TABLE for f in r.lane_features]
    assert len(feats) == len(set(feats)) and not set(feats) & ga.OUT_OF_LANE
    assert all(r.bar_id.startswith(r.agent + "/") and r.competitors and r.lane_features for r in ga.PARITY_TABLE)
    for r in ga.PARITY_TABLE:
        assert all(" " <= c <= "~" for c in r.current_bar + "".join(r.competitors + r.lane_features))
        assert r.bar_source and r.beat_source and all(" " <= c <= "~" for c in r.bar_source + r.beat_source)
        assert ("MVP doc" in r.bar_source) or ("lane extract" in r.bar_source and "newer authority" in r.bar_source
                                               or "states no" in r.bar_source)
    with pytest.raises(ValueError):
        ga._check_table(ga.PARITY_TABLE + (ga.PARITY_TABLE[0],))


def test_the_table_matches_the_pools_planted_world():
    gen = _pool()
    assert {r.bar_id: (r.agent, r.competitors, r.lane_features) for r in ga.PARITY_TABLE} == gen.BARS
    assert ga.OUT_OF_LANE == frozenset(gen.OUT_OF_LANE)


# ---------------------------------------------------------------- malformed input raises ValueError only
class Text(str):
    pass


BAD_CHANGES = [
    {"type": "new_feature"}, {"type": "new_feature", "feature": "x", "extra": 1}, {"type": "unknown"},
    {"type": "new_feature", "feature": ""}, {"type": "new_feature", "feature": "x" * 501},
    {"type": "new_feature", "feature": 5}, {"type": "new_feature", "feature": Text("Rank tracking")},
    {"type": "price_change", "plan": "P", "from": True, "to": 5}, {"type": "price_change", "plan": "P", "from": 1.0,
                                                                   "to": 5},
    {"type": "price_change", "plan": "P", "from": 5, "to": 5}, {"type": "price_change", "plan": "P", "from": 1,
                                                                "to": 10 ** 8},
    {"type": "terms_change", "from": "a"}, {"type": "changelog_rewritten", "x": 1}, {1: "x"}, ["type"], None,
]


@pytest.mark.parametrize("change", BAD_CHANGES)
def test_a_malformed_change_raises_value_error(change):
    r = cw.VersionReport("page-1", 3, "changed", (change,), (), 2)
    with pytest.raises(ValueError):
        ga.analyse([r], reg())


BAD_REPORTS = [
    {"page_id": "page-1", "version": 3}, None,
    cw.VersionReport("", 3, "changed", (SHIP_RANK,), (), 2), cw.VersionReport(5, 3, "changed", (SHIP_RANK,), (), 2),
    cw.VersionReport("pagé", 3, "changed", (SHIP_RANK,), (), 2),
    cw.VersionReport("page-1", True, "changed", (SHIP_RANK,), (), 0),
    cw.VersionReport("page-1", -1, "changed", (SHIP_RANK,), (), None),
    cw.VersionReport("page-1", 3, "applied", (SHIP_RANK,), (), 2),
    cw.VersionReport("page-1", 3, "changed", [SHIP_RANK], (), 2),
    cw.VersionReport("page-1", 3, "changed", (SHIP_RANK,), ["r"], 2),
    cw.VersionReport("page-1", 3, "changed", (), (), 2),
    cw.VersionReport("page-1", 3, "changed", (SHIP_RANK,), ("r",), 2),
    cw.VersionReport("page-1", 3, "changed", (SHIP_RANK,), (), None),
    cw.VersionReport("page-1", 3, "changed", (SHIP_RANK,), (), 3),
    cw.VersionReport("page-1", 3, "changed", (SHIP_RANK,), (), False),
    cw.VersionReport("page-1", 3, "baseline", (SHIP_RANK,), (), None),
    cw.VersionReport("page-1", 3, "no_change", (), (), None),
    cw.VersionReport("page-1", 3, "baseline", (), (), 2),
    cw.VersionReport("page-1", 3, "refused", (), (), None),
    cw.VersionReport("page-1", 3, "needs_review", (SHIP_RANK,), (), 2),
    cw.VersionReport("page-1", 3, "needs_review", (SHIP_RANK,), ("r",), None),
    cw.VersionReport("page-1", 3, "needs_review", (), ("",), None),
]


@pytest.mark.parametrize("report", BAD_REPORTS)
def test_a_malformed_report_raises_value_error(report):
    with pytest.raises(ValueError):
        ga.analyse([report], reg())


@pytest.mark.parametrize("pages", [
    [], None, {"page-1": {"competitor": "Semrush"}}, {"page-1": {"competitor": "Semrush", "url": URL, "x": 1}},
    {"page-1": {"competitor": "", "url": URL}}, {"page-1": {"competitor": "Semrush", "url": 5}},
    {"page-1": {"competitor": "Semrush", "url": ""}}, {"page-1": {"competitor": "Semrush", "url": "h" * 3000}},
    {"page-1": ["Semrush", URL]}, {5: {"competitor": "Semrush", "url": URL}},
    {"page-1": {"competitor": Text("Semrush"), "url": URL}}])
def test_a_malformed_registry_raises_value_error(pages):
    with pytest.raises(ValueError):
        ga.analyse([rep(SHIP_RANK)], pages)


def test_other_malformed_calls_raise_value_error():
    for reports in ({}, (rep(SHIP_RANK),), "x", None):
        with pytest.raises(ValueError):
            ga.analyse(reports, reg())
    with pytest.raises(ValueError):
        ga.analyse([rep(SHIP_RANK), rep(SHIP_RANK)], reg())          # the same page version twice
    with mock.patch.object(ga, "MAX_REPORTS", 1), pytest.raises(ValueError):
        ga.analyse([rep(SHIP_RANK, version=1), rep(SHIP_RANK, version=2)], reg())
    with mock.patch.object(ga, "MAX_CHANGES", 1), pytest.raises(ValueError):
        ga.analyse([rep(SHIP_RANK, version=1), rep(SHIP_RANK, version=2)], reg())
    with mock.patch.object(ga, "MAX_PAGES", 0), pytest.raises(ValueError):
        ga.analyse([], reg())


def test_an_unexpected_internal_error_surfaces_as_value_error():
    with mock.patch.object(ga, "_place", side_effect=KeyError("boom")), pytest.raises(ValueError):
        ga.analyse([rep(SHIP_RANK)], reg())


# ---------------------------------------------------------------- CI-1's real output
def test_ci1s_real_output_on_its_own_pool_is_accepted_and_every_change_is_placed():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import ci_watch
    snaps, _key = ci_watch.generate("dev-a")
    reports = cw.watch(snaps)
    names = ("Podium", "Semrush", "Acme Rivals")
    pages = {s["page_id"]: {"competitor": names[i % 3], "url": s["url"]}
             for i, s in enumerate(sorted({s["page_id"]: s for s in snaps}.values(), key=lambda s: s["page_id"]))}
    out = ga.analyse(reports, pages)
    assert len(out) == sum(len(r.changes) for r in reports) > 50
    assert {p.decision for p in out} <= set(ga.DECISIONS)
    assert all(p.evidence_url for p in out if p.decision == "propose")
    assert all(p.decision == "andre_decides" for p in out if p.competitor == "Acme Rivals")


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import ci_gaps
    return ci_gaps


def _report_of(d):
    return cw.VersionReport(d["page_id"], d["version"], d["status"], tuple(d["changes"]), tuple(d["reasons"]),
                            d["compared_to"])


def _grade(seed, analyse=ga.analyse):
    subjects, key = _pool().generate(seed)
    want = {k["case_id"]: k["rows"] for k in key}
    graded = agree = 0
    wrong = []
    for s in subjects:          # the agent sees the report and the registry entry only, never the class or the key
        pages = {s["report"]["page_id"]: s["page"]} if s["page"] else {}
        out = analyse([_report_of(s["report"])], pages)
        got = [{f: getattr(p, f) for f in FIELDS} for p in out]
        w = want[s["case_id"]]
        if len(got) != len(w):
            wrong.append((s["case_id"], got, w))
            continue
        for g, x, p in zip(got, w, out):
            graded += 1
            ok = g == x and (p.suggested_bar is not None) == (p.decision == "propose") and \
                _numbers_ok(p, s["report"]["changes"][int(p.change_id.rsplit("#", 1)[1])])
            agree += ok
            if not ok:
                wrong.append((s["case_id"], g, x))
    return {"graded": graded, "agree": agree, "wrong": wrong}


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "ci2-cert-1", "ci2-cert-2"])
def test_certification_on_the_shared_ci_gaps_pool(seed):
    g = _grade(seed)
    assert g["graded"] >= 50
    assert g["wrong"] == [], g["wrong"][:3]
    assert g["agree"] == g["graded"]                 # 100% (draft bar: >= 90% on synthetic labels)


def test_the_certification_grader_catches_one_wrong_call():
    def flipped(reports, pages):
        out = list(ga.analyse(reports, pages))
        if out and out[0].decision == "propose":
            out[0] = ga.Proposal(*[getattr(out[0], f) for f in ga.Proposal.__dataclass_fields__][:-1], "no_gap")
        return tuple(out)
    g = _grade("dev-a", flipped)
    assert g["agree"] < g["graded"] and g["wrong"]


def test_a_change_that_would_be_no_gap_still_goes_to_andre_without_evidence():
    for change in ({"type": "removed_plan", "plan": "Pro"}, {"type": "new_feature", "feature": "Web chat"}):
        p = one(change, url="https://fixture@rival.test/p")
        assert (p.decision, p.evidence_url) == ("andre_decides", None)
        assert ga.analyse([rep(change)], {})[0].decision == "andre_decides"
