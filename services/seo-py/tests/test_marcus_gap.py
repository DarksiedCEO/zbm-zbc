"""Marcus 2: the competitor link gap, our standing measure, seller signs."""

from datetime import date

import pytest

import marcus_helpers as mh
from marcus import gap, kinds, sources
from marcus.sites import Client, Sites

CLIENT = Client(mh.CLIENT, ("Desert Sky Plumbing",), ("drain cleaning", "water heater repair"), ("plumbing",),
                "Las Vegas", "NV", ("Henderson", "89101"))
OWN = sources.search_console("Linking page\nhttps://known.example.org/\n", mh.CLIENT, "export-1", mh.DAY)
RIVALS = (mh.A, mh.B, mh.C)


def both(url, *extra, anchor="Rival", **kw):
    return mh.page(url, mh.link("https://rival-a.test/", anchor), mh.link("https://rival-b.test/", anchor + " B"),
                   *extra, **kw)


def run(*pages, more=(), rivals=RIVALS, own=OWN):
    s = mh.store(*([own] if own else []), mh.look(*pages), *more)
    return gap.find(Sites(s), CLIENT, rivals)


def names(g):
    return [o.domain for o in g.opportunities]


def test_a_site_linking_to_two_competitors_and_not_to_the_client_is_a_gap():
    g = run(both("https://list.example.com/directory/plumbing"),
            mh.page("https://one.example.net/", mh.link("https://rival-a.test/")),
            both("https://known.example.org/x"),                         # the client's own export knows it
            mh.page("https://rival-c.test/", mh.link("https://rival-a.test/"), mh.link("https://rival-b.test/")))
    assert names(g) == ["example.com"]
    o = g.opportunities[0]
    assert o.competitors == (mh.A, mh.B) and o.kind.name == "directory"
    assert [(c, page, p.seen_on, p.snapshot_sha256) for c, page, p in o.proofs] == [
        (c, "https://list.example.com/directory/plumbing", date(2026, 12, 19), mh.SHA) for c in (mh.A, mh.B)]


def test_two_addresses_of_one_competitor_are_one_competitor():
    page = mh.page("https://x.example.com/", mh.link("https://rival-a.test/"), mh.link("https://blog.rival-a.test/"))
    assert names(run(page)) == []
    with pytest.raises(ValueError):
        run(page, rivals=(mh.A, "www." + mh.A))
    with pytest.raises(ValueError):
        run(page, rivals=(mh.A, mh.CLIENT))


def test_without_a_look_at_the_client_no_gap_is_claimed():
    s = mh.store(sources.search_console("Linking page\nhttps://a.example.org/\n", mh.A, "export-a", mh.DAY),
                 sources.search_console("Linking page\nhttps://a.example.org/\n", mh.B, "export-b", mh.DAY))
    g = gap.find(Sites(s), CLIENT, (mh.A, mh.B))
    assert g.client.value is None and g.opportunities == ()


def test_a_link_that_has_gone_is_no_gap_on_either_side():
    old = mh.look(both("https://x.example.com/", on="2026-11-01"),
                  mh.page("https://y.example.net/", mh.link("https://desert-sky.test/"), on="2026-11-01"),
                  on="2026-11-02")
    g = run(mh.page("https://x.example.com/", mh.link("https://rival-a.test/")), both("https://y.example.net/"),
            more=[old])
    assert names(g) == []


def test_order_and_reasons_of_the_four_parts():
    g = run(both("https://a.example.net/directory/", title="Las Vegas plumbing directory"),
            both("https://b.example.com/page", title="Cooking for two"))
    best, last = g.opportunities
    assert (best.domain, last.domain) == ("example.net", "example.com")
    assert {k: p.value for k, p in best.parts.items()} == {"relevance": 0.7, "standing": None, "local": 1.0,
                                                          "winning": 0.8}
    assert best.score == round(0.4 * 0.7 + 0.2 + 0.2 * 0.8, 4)
    assert all(p.why for p in best.parts.values()) and "not known" in best.parts["standing"].why
    assert last.parts["relevance"].value == 0.0 and last.parts["local"].value == 0.0


def test_a_service_only_in_the_page_text_counts_less():
    g = run(both("https://a.example.com/p", text="We compare drain\u200b cleaning firms"))
    assert g.opportunities[0].parts["relevance"].value == 0.4


@pytest.mark.parametrize("title, value", [
    ("Trades in Las Vegas", 1.0), ("Trades in 89101", 1.0), ("Trades in Nevada", 0.5),
    ("Las Vegas, New Mexico", 0.0), ("Las Vegas, Nevada and Phoenix, Arizona", 1.0), ("The NV of things", 0.0)])
def test_local_fit_reads_the_place_and_its_state(title, value):
    assert run(both("https://a.example.com/p", title=title)).opportunities[0].parts["local"].value == value


@pytest.mark.parametrize("state, title, value", [
    ("WV", "Salem, West Virginia", 1.0), ("VA", "Salem, West Virginia", 0.0), ("VA", "Salem, Virginia", 1.0),
    ("WV", "Salem, Virginia", 0.0), ("VA", "Trades of West Virginia", 0.0)])
def test_west_virginia_is_not_virginia(state, title, value):
    c = Client(mh.CLIENT, ("X",), ("drain cleaning",), (), "Salem", state)
    s = mh.store(OWN, mh.look(both("https://a.example.com/p", title=title)))
    assert gap.find(Sites(s), c, RIVALS).opportunities[0].parts["local"].value == value


def test_a_site_known_only_from_the_graph_is_shown_with_unknown_parts_and_the_release_as_proof():
    g = run(mh.page("https://z.example.net/"), more=[sources.common_crawl_graph(
        ["0\tcom.example", "1\ttest.rival-a", "2\ttest.rival-b"], ["0\t1", "0\t2"], "cc-main-2026-aug-sep-oct",
        date(2026, 11, 1), RIVALS)])
    (o,) = g.opportunities
    assert o.parts["relevance"].value is None and o.parts["local"].value is None and o.kind.name == "not known"
    assert [(page, p.dataset) for _, page, p in o.proofs] == [(None, "cc-main-2026-aug-sep-oct")] * 2


def test_an_old_sighting_and_more_competitors_change_the_chance_of_winning():
    three = both("https://a.example.com/resources", mh.link("https://rival-c.test/"))
    old = both("https://b.example.net/resources", on="2026-03-01")
    g = run(three, more=[mh.look(old, on="2026-03-02")])
    assert {o.domain: o.parts["winning"].value for o in g.opportunities} == {"example.com": 0.7, "example.net": 0.3}


@pytest.mark.parametrize("page, words", [
    (both("https://daily-news.example.com/news/2026/12/story", title="Breaking news. Buy cheap backlinks here"),
     "for money"),
    (both("https://daily-news.example.com/news/", text="Sponsored post pricing: ask us"), "for money"),
    (mh.page("https://daily-news.example.com/news/", *(mh.link(f"https://rival-{x}.test/", "best plumber vegas")
                                                       for x in "abc")), "same anchor words")])
def test_a_link_farm_posing_as_news_is_refused_with_its_reason(page, words):
    g = run(page)
    assert names(g) == [] and g.refused[0].domain == "example.com" and words in g.refused[0].why[0]


def test_a_site_whose_links_are_sponsorships_is_refused_because_we_buy_none():
    g = run(both("https://club.example.com/our-sponsors", title="Our sponsors"))
    assert names(g) == [] and "we buy no links" in g.refused[0].why[0]
    open_page = both("https://club.example.com/directory", title="Club directory")
    assert names(run(both("https://club.example.com/our-sponsors", title="Our sponsors"), open_page)) == ["example.com"]


def test_ordinary_words_do_not_make_a_seller():
    g = run(mh.page("https://a.example.com/news/", *(mh.link(f"https://rival-{x}.test/", "Visit website")
                                                     for x in "abc"), title="Where to buy cheap pipes; order links in "
                                                                            "the footer"))
    assert names(g) == ["example.com"]


def graph(rows, day=date(2026, 11, 1), wanted=()):
    ids = {d: str(i) for i, d in enumerate(sorted({x for r in rows for x in r}))}
    return sources.common_crawl_graph([f"{i}\t{'.'.join(reversed(d.split('.')))}" for d, i in ids.items()],
                                      [f"{ids[a]}\t{ids[b]}" for a, b in rows], "g-1", day, wanted or ids)


def test_a_site_that_links_to_many_and_is_linked_by_nobody_is_refused():
    rows = [("farm.test", f"t{i}.test") for i in range(50)] + [("farm.test", mh.A), ("farm.test", mh.B)]
    g = gap.find(Sites(mh.store(OWN, graph(rows))), CLIENT, RIVALS)
    assert [r.domain for r in g.refused] == ["farm.test"] and "links to 52 sites" in g.refused[0].why[0]
    rows += [(f"r{i}.test", "farm.test") for i in range(3)]
    assert names(gap.find(Sites(mh.store(OWN, graph(rows))), CLIENT, RIVALS)) == ["farm.test"]


def test_our_standing_measure_counts_distinct_sites_and_drops_links_in_return():
    s = Sites(mh.store(graph([("a.test", "x.test"), ("b.test", "x.test"), ("x.test", "b.test"), ("a.test", "y.test"),
                              ("c.test", "y.test"), ("d.test", "z.test")])))
    x, y, z = (s.standing(d) for d in ("x.test", "y.test", "z.test"))
    # x: only a (1/sqrt 2); y: a and c (1/sqrt 2 + 1); z: d (1)
    assert (x.value, z.value, y.value) == (8, 10, 14) and "(1 not counted" in x.why
    assert s.standing("a.test").value is None and s.standing("nobody.test").value is None


@pytest.mark.parametrize("path, title, rel, want", [
    ("/news/2026/12/story", "A story", (), "news"), ("/p", "Our sponsors", (), "sponsorship"),
    ("/news/x", "News", ("sponsored",), "sponsorship"), ("/guest-post/pipes", "Pipes", (), "guest"),
    ("/resources", "Useful links", (), "resource"), ("/directory", "Our sponsors", (), "unclear"),
    ("/", "Daily Gazette", (), "not known"), ("/newspaper-recycling", "Paper", (), "not known")])
def test_the_kind_of_a_link_is_read_from_signs(path, title, rel, want):
    s = mh.store(mh.look(mh.page("https://a.example.com" + path, mh.link("https://rival-a.test/", rel=rel),
                                 title=title)))
    k = kinds.kind(s.links_to(mh.A)[0])
    assert k.name == want and bool(k.signs) == (want != "not known")


def test_the_client_record_must_be_complete():
    for kw in ({"domain": "www.desert-sky.test"}, {"services": ()}, {"state": "Bavaria"}, {"city": " "},
               {"topics": ("\u200b",)}):
        base = {"domain": mh.CLIENT, "names": ("X",), "services": ("a",), "topics": (), "city": "Reno", "state": "NV"}
        with pytest.raises(ValueError):
            Client(**{**base, **kw})
