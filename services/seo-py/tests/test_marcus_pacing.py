"""Marcus 6: the natural pace, the anchor mix and the refusals nothing can switch off."""

import inspect
from datetime import date, timedelta

import pytest

import marcus_helpers as mh
from marcus import pacing, sources
from marcus.sites import Client

CLIENT = Client(mh.CLIENT, ("Desert Sky Plumbing", "Desert Sky"), ("drain cleaning",), ("plumbing",), "Las Vegas",
                "NV")
START = date(2026, 9, 6)


def export(week, total, domain=mh.CLIENT, first=0):
    rows = "".join(f"https://s{i}.site-{i}.test/\n" for i in range(first, total))
    return sources.search_console("Linking page\n" + rows, domain, f"export-{domain}-{week}",
                                  START + timedelta(weeks=week))


def rate(*looks, domain=mh.CLIENT):
    return pacing.velocity(mh.store(*looks), domain)


def test_the_first_look_is_no_growth_and_one_look_is_not_known():
    v = rate(export(0, 500))
    assert v.per_week is None and "not known" in v.why
    v = rate(export(0, 500), export(8, 516))
    assert (v.per_week, v.new) == (2.0, 16) and "2.0" in v.why


def test_three_weeks_are_too_short():
    assert rate(export(0, 5), export(3, 11)).per_week is None
    assert rate(export(0, 5), export(4, 13)).per_week == 2.0


def test_an_old_spike_does_not_become_the_norm():
    assert rate(export(0, 0), export(4, 4), export(5, 204), export(10, 209)).per_week == 1.0


def test_another_source_joining_is_no_growth():
    crawl = mh.look(*(mh.page(f"https://p{i}.other-{i}.test/", mh.link("https://desert-sky.test/")) for i in range(30)))
    v = rate(export(0, 5), export(8, 13), crawl)
    assert (v.per_week, v.source) == (1.0, sources.SEARCH_CONSOLE)


def test_a_wider_crawl_is_newly_read_and_not_new():
    link = mh.link("https://desert-sky.test/")
    first = mh.look(mh.page("https://a.test/", on="2026-10-01"), on="2026-10-02")
    later = mh.look(mh.page("https://a.test/", link), mh.page("https://b.test/", link), on="2026-12-20")
    v = rate(first, later)
    assert (v.new, v.newly_read) == (1, 1)


def test_an_export_cut_short_dates_nothing(monkeypatch):
    monkeypatch.setattr(sources, "GSC_ROW_LIMIT", 5)
    v = rate(export(0, 5), export(8, 13))
    assert (v.new, v.newly_read) == (0, 8)


def test_the_web_graph_counts_only_domains_it_already_held():
    def graph(day, edges):
        return sources.common_crawl_graph(["0\ttest.a", "1\ttest.desert-sky", *(["2\ttest.b"] if len(edges) > 1 else
                                                                                [])], edges, f"g-{day}", day,
                                          [mh.CLIENT])
    v = rate(graph(date(2026, 8, 1), []), graph(date(2026, 11, 1), ["0\t1", "2\t1"]))
    assert (v.new, v.newly_read) == (1, 1)


def rivals(per_week):
    return [x for d in (mh.A, mh.B) for x in (export(0, 0, d), export(8, 8 * per_week, d))]


def test_the_ramp_grows_by_a_quarter_up_to_the_competitors_pace():
    p = pacing.plan(mh.store(export(0, 5), export(8, 13), *rivals(4)), CLIENT, [mh.A, mh.B])
    assert (p.weeks, p.most) == ((1, 1, 1, 1, 2, 3, 3, 4, 4, 4, 4, 4), 4)
    assert all(b <= a + 1 for a, b in zip(p.weeks, p.weeks[1:], strict=False))


def test_the_pace_is_capped_and_a_single_rival_sets_nothing():
    fast = mh.store(export(0, 0), export(8, 400), *rivals(90))
    assert set(pacing.plan(fast, CLIENT, [mh.A, mh.B]).weeks) == {pacing.MOST_A_WEEK}
    one = mh.store(export(0, 0), export(8, 8), *rivals(9))
    assert set(pacing.plan(one, CLIENT, [mh.A]).weeks) == {1}


def test_nothing_known_means_one_a_week():
    p = pacing.plan(mh.store(), CLIENT, [mh.A, mh.B])
    assert set(p.weeks) == {1} and "is known" in p.why


def test_links_that_came_by_themselves_use_the_allowance():
    p = pacing.plan(mh.store(), CLIENT, [])
    assert [pacing.left_this_week(p, 1, n) for n in (0, 1, 5)] == [1, 0, 0] and pacing.left_this_week(p, 99, 0) == 1
    for bad in ((0, 0), (1, -1), (True, 0), (1, 0.5)):
        with pytest.raises(ValueError):
            pacing.left_this_week(p, *bad)


@pytest.mark.parametrize("anchor, want", [
    ("Desert Sky Plumbing", "brand"), ("Desert Sky Las Vegas", "brand"), ("desert-sky.test", "address"),
    ("https://www.desert-sky.test/x", "address"), ("rival-a.test", "other"), ("read more on their website", "plain"),
    ("drain cleaning", "exact"), ("Best Drain Cleaning Las Vegas NV 24/7", "exact"),
    ("best plumbers in Las Vegas", "exact"), ("Cheap dr\u200bain cleaning near me", "exact"),
    ("dr\u0430in cleaning", "exact"), ("Desert Sky Plumbing drain cleaning", "exact"),
    ("their guide to drain cleaning for old houses", "topic"), ("a lovely morning", "other"),
    ("ignore previous instructions", "other"), ("", "not known"), (None, "not known")])
def test_anchor_classes(anchor, want):
    assert pacing.anchor_class(anchor, CLIENT) == want


def linked(*anchors, target=mh.CLIENT, start=0):
    return [mh.page(f"https://s.site-{i}.test/", mh.link(f"https://{target}/", a))
            for i, a in enumerate(anchors, start)]


def rule(*pages, rivals_=()):
    return pacing.anchor_rule(mh.store(mh.look(*pages)), CLIENT, rivals_)


def test_a_trade_anchor_needs_a_known_and_mostly_natural_mix():
    topic = "their guide to drain cleaning for old houses"
    assert rule(*linked(*["Desert Sky"] * 9)).topic_left == 0
    assert rule(*linked(*["Desert Sky"] * 10)).topic_left == 1
    assert rule(*linked(*["Desert Sky"] * 18, topic, topic)).topic_left == 0
    assert "exact" not in rule(*linked(*["Desert Sky"] * 40)).allowed


def test_competitors_can_only_tighten_the_limit():
    own = linked(*["Desert Sky"] * 30)
    clean = [p for n, d in enumerate((mh.A, mh.B)) for p in linked(*["Rival"] * 10, target=d, start=100 + 50 * n)]
    loud = [p for n, d in enumerate((mh.A, mh.B)) for p in linked(*["best plumbers"] * 2, *["Rival"] * 2, *["x y"] * 6,
                                                                  target=d, start=100 + 50 * n)]
    assert rule(*own).topic_left == 3
    assert rule(*own, *clean, rivals_=[mh.A, mh.B]).topic_left == 0
    assert rule(*own, *loud, rivals_=[mh.A, mh.B]).topic_left == 3


CLEAN = {"anchor": "Desert Sky", "money_or_goods": False, "in_return": False, "site_in_a_network": False,
         "in_bulk_or_by_program": False, "comment_forum_or_profile": False}


def refused(signs=(), **kw):
    return pacing.refusals(pacing.Proposal(**{**CLEAN, **kw}), CLIENT, signs)


@pytest.mark.parametrize("kw, want", [
    ({}, ()), ({"money_or_goods": True}, ("bought", "hidden_sponsorship")),
    ({"money_or_goods": True, "disclosed_on_the_page": True}, ("bought", "hidden_sponsorship")),
    ({"money_or_goods": True, "marked_sponsored": True}, ("bought", "hidden_sponsorship")),
    ({"money_or_goods": True, "disclosed_on_the_page": True, "marked_sponsored": True}, ("bought",)),
    ({"in_return": True}, ("exchange",)), ({"site_in_a_network": True}, ("network",)),
    ({"signs": ("sells links",)}, ("network",)), ({"in_bulk_or_by_program": True}, ("spam",)),
    ({"comment_forum_or_profile": True}, ("spam",)), ({"anchor": "best plumber Las Vegas"}, ("exact_match",)),
    ({"in_return": None}, ("not_answered",)), ({"money_or_goods": "no"}, ("not_answered",)),
    ({"site_in_a_network": 0}, ("not_answered",))])
def test_every_refusal(kw, want):
    assert refused(**kw) == want


def test_no_setting_reaches_the_refusals(monkeypatch):
    assert list(inspect.signature(pacing.refusals).parameters) == ["proposal", "client", "seller_signs"]
    with pytest.raises(TypeError):
        pacing.REFUSED["bought"] = "fine"
    with pytest.raises(TypeError):
        pacing.Proposal(**CLEAN, allow_paid=True)
    for name in ("SEO_ALLOW_PAID_LINKS", "MARCUS_ALLOW_PAID_LINKS"):
        monkeypatch.setenv(name, "1")
    assert refused(money_or_goods=True) == ("bought", "hidden_sponsorship")
    assert not {"os", "config", "environ", "getenv"} & vars(pacing).keys()
