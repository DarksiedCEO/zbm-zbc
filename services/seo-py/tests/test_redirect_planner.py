"""SEO-X4 redirect planner: certification against the shared MVP pool (SEO-X4: 50 migration maps per seed, at least
500 URL rows), every must-never, validation and hostile input. The key is the generator's planted answer; this test
never imports the pool's oracle."""

import ast
import copy
import sys
from pathlib import Path

import pytest

import redirect_planner as rp

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
H = "https://shop.test"


def site(old, new, crawl, sid="site-1"):
    return {"site_id": sid, "old_urls": [{"url": u, "key": k} for u, k in old],
            "new_urls": [{"url": u, "key": k} for u, k in new],
            "crawl": [{"url": u, "status": s, "location": loc, "key": k} for u, s, loc, k in crawl]}


def one(old_url, key, new, crawl):
    return rp.plan(site([(old_url, key)], new, crawl)).urls[0]


LIVE = [(H + "/", "home"), (H + "/shop/beds/", "category/beds"), (H + "/shop/beds/plush/", "item/beds/plush")]
LIVE_CRAWL = [(u, 200, None, k) for u, k in LIVE]


def row(v):
    return (v.state, v.action, v.reason, v.target)


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import redirects
    return redirects


def _grade(seed, planner=rp.plan):
    subjects, key = _pool().generate(seed)
    by_id = {k["site_id"]: k for k in key}
    assert len(by_id) == len(subjects) == len(key)
    wrong, n, plans = [], 0, []
    for s in subjects:
        want = by_id[s["site_id"]]["urls"]
        p = planner(s)
        plans.append((s, p))
        got = [{"old_url": v.old_url, "state": v.state, "hops": list(v.hops), "action": v.action,
                "target": v.target, "reason": v.reason} for v in p.urls]
        assert [g["old_url"] for g in got] == [w["old_url"] for w in want]
        for g, w in zip(got, want):
            n += 1
            if g != w:
                wrong.append((w, g))
    return n, wrong, plans


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "x4-cert-1", "x4-cert-2", "x4-cert-3"])
def test_certification_on_the_shared_x4_pool(seed):
    n, wrong, plans = _grade(seed)
    assert n >= 500
    assert wrong == [], wrong[:3]
    for s, p in plans:              # 0 chains, 0 loops in what is planned
        crawl = {rp.canonical(r["url"]): r for r in s["crawl"]}
        new = {rp.canonical(e["url"]) for e in s["new_urls"]}
        sources = {r.source for r in p.redirects}
        for r in p.redirects:
            assert r.target != r.source and r.target in new and r.target not in sources
            assert crawl[r.target]["status"] == 200 and crawl[r.target]["key"] == r.key
            assert r.code == 301


def test_every_planted_404_is_found():
    subjects, key = _pool().generate("dev-a")
    planted = {u["old_url"] for k in key for u in k["urls"] if u["state"] in ("not_found", "redirect_to_not_found")}
    found = {u for s in subjects for u in rp.plan(s).not_found}
    assert planted and found == planted


def test_the_grader_catches_a_planner_that_sends_unmatched_urls_home():
    def lazy(s):
        p = rp.plan(s)
        home = next(e["url"] for e in s["new_urls"] if e["key"] == "home")
        urls = tuple(rp.UrlVerdict(v.old_url, v.state, v.hops, "redirect", home, "fix_404")
                     if v.reason == "no_matching_page" else v for v in p.urls)
        return rp.SitePlan(p.site_id, urls, p.redirects, p.for_person, p.not_found, p.soft_404s, p.chains, p.loops)
    assert _grade("dev-a", lazy)[1]


def test_the_grader_catches_one_missed_chain():
    def leaky(s):
        p = rp.plan(s)
        urls = list(p.urls)
        for i, v in enumerate(urls):
            if v.state == "chain":
                urls[i] = rp.UrlVerdict(v.old_url, "ok_redirect", v.hops[-1:], "none", None, "ok_redirect")
                break
        return rp.SitePlan(p.site_id, tuple(urls), p.redirects, p.for_person, p.not_found, p.soft_404s, p.chains,
                           p.loops)
    assert _grade("dev-a", leaky)[1]


# ---------------------------------------------------------------- must never: a chain
def test_a_target_that_itself_redirects_is_never_planned():
    crawl = [(H + "/beds/plush", 404, None, None), (H + "/shop/beds/plush/", 301, "/", None), (H + "/", 200, None, "home")]
    v = one(H + "/beds/plush", "item/beds/plush", LIVE, crawl)
    assert row(v) == ("not_found", "person", "target_not_live", None)


@pytest.mark.parametrize("target_row", [None, (404, None, None), (200, None, "template/not-found"), (200, None, None),
                                        (503, None, None), (None, None, None)])
def test_a_target_that_does_not_answer_200_with_the_key_is_never_planned(target_row):
    crawl = [(H + "/beds/plush", 404, None, None)] + ([] if target_row is None else
                                                      [(H + "/shop/beds/plush/", *target_row)])
    v = one(H + "/beds/plush", "item/beds/plush", [LIVE[2]], crawl)
    assert (v.action, v.reason) == ("person", "target_not_live")


def test_a_listed_live_page_is_never_a_source():
    """The old URL is a live new page with other content (a reused URL): redirecting it would take that page down,
    and any redirect to it would then chain."""
    old_u = H + "/beds/plush"
    new = LIVE + [(old_u, "promo/plush")]
    crawl = LIVE_CRAWL + [(old_u, 200, None, "promo/plush")]
    v = one(old_u, "item/beds/plush", new, crawl)
    assert row(v) == ("soft_404", "person", "source_is_live_page", None)


def test_a_listed_page_with_its_key_that_does_not_answer_is_an_inventory_conflict():
    crawl = [(H + "/shop/beds/plush/", 404, None, None)]
    v = one(H + "/shop/beds/plush/", "item/beds/plush", [LIVE[2]], crawl)
    assert row(v) == ("not_found", "person", "inventory_conflict", None)


@pytest.mark.parametrize("n, state", [(2, "chain"), (10, "chain"), (11, "unknown")])
def test_an_existing_chain_is_collapsed_to_one_hop_and_the_walk_is_bounded(n, state):
    hops = [f"{H}/h{chr(97 + i)}" for i in range(n - 1)] + [H + "/shop/beds/plush/"]
    seq = [H + "/beds/plush"] + hops
    crawl = [(a, 301, b, None) for a, b in zip(seq, seq[1:])] + LIVE_CRAWL
    p = rp.plan(site([(seq[0], "item/beds/plush")], LIVE, crawl))
    v = p.urls[0]
    assert v.state == state
    if state == "chain":
        assert (v.action, v.reason, v.target, len(v.hops)) == ("redirect", "collapse_chain", H + "/shop/beds/plush/", n)
        assert p.chains == ((seq[0], tuple(hops)),) and p.redirects[0].was == ("chain", tuple(hops))
    else:
        assert (v.action, v.reason, len(v.hops)) == ("person", "crawl_unusable", rp.MAX_HOPS + 1)


# ---------------------------------------------------------------- must never: a loop
@pytest.mark.parametrize("written", ["HTTPS://SHOP.TEST/shop/beds/plush/", "https://shop.test:443/shop/beds/plush/",
                                     "https://shop.test/shop/beds/./plush/", "https://shop.test/shop/beds/x/../plush/",
                                     "https://shop.test/shop/beds/%70lush/", "https://shop.test/shop/beds/plush/#top",
                                     "https://shop.test/shop/beds/plush/?"])
def test_the_same_url_in_another_form_needs_no_redirect(written):
    """A redirect from a URL to itself in another form would be a loop."""
    v = one(written, "item/beds/plush", LIVE, LIVE_CRAWL)
    assert (v.state, v.action, v.reason, v.target) == ("ok", "none", "ok", None) and v.old_url == written


def test_an_empty_path_is_the_root():
    v = one("https://shop.test", "home", LIVE, LIVE_CRAWL)
    assert (v.state, v.action) == ("ok", "none")


@pytest.mark.parametrize("old_u", [H + "/Shop/Beds/Plush/", H + "/shop/beds/plush", H + "/shop/beds/plush/?ref=a"])
def test_path_case_a_trailing_slash_and_a_query_make_another_url(old_u):
    crawl = LIVE_CRAWL + [(old_u, 404, None, None)]
    v = one(old_u, "item/beds/plush", LIVE, crawl)
    assert row(v) == ("not_found", "redirect", "fix_404", H + "/shop/beds/plush/")


@pytest.mark.parametrize("cycle", [["/a", "/b", "/a"], ["/a", "/b", "/c", "/b"], ["/a", "/a"]])
def test_an_existing_loop_is_found_and_broken_with_one_hop(cycle):
    seq = [H + p for p in cycle]
    crawl = [(a, 302, b, None) for a, b in dict(zip(seq, seq[1:])).items()] + LIVE_CRAWL
    p = rp.plan(site([(seq[0], "item/beds/plush")], LIVE, crawl))
    v = p.urls[0]
    assert (v.state, v.hops, v.action, v.reason) == ("loop", tuple(seq[1:]), "redirect", "break_loop")
    assert p.loops == ((seq[0], tuple(seq[1:])),) and p.chains == ()


# ---------------------------------------------------------------- must never: an irrelevant page
def test_a_topic_the_new_site_does_not_carry_goes_to_a_person_never_home():
    crawl = LIVE_CRAWL + [(H + "/old-thing", 404, None, None)]
    v = one(H + "/old-thing", "item/beds/heated", LIVE, crawl)
    assert row(v) == ("not_found", "person", "no_matching_page", None)


def test_only_the_parent_category_existing_is_not_a_justification():
    crawl = LIVE_CRAWL + [(H + "/beds/heated", 301, "/shop/beds/", None)]
    v = one(H + "/beds/heated", "item/beds/heated", LIVE, crawl)
    assert row(v) == ("soft_404", "person", "no_matching_page", None)


def test_an_existing_redirect_to_the_home_page_is_a_soft_404_and_is_fixed_to_the_topic():
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 301, "https://shop.test/", None)]
    p = rp.plan(site([(H + "/beds/plush", "item/beds/plush")], LIVE, crawl))
    assert row(p.urls[0]) == ("soft_404", "redirect", "fix_soft_404", H + "/shop/beds/plush/")
    assert p.soft_404s == (H + "/beds/plush",)


def test_a_200_not_found_page_is_a_soft_404():
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 200, None, "template/not-found")]
    assert row(one(H + "/beds/plush", "item/beds/plush", LIVE, crawl))[:3] == ("soft_404", "redirect", "fix_soft_404")


def test_two_pages_with_the_key_go_to_a_person():
    new = LIVE + [(H + "/sale/beds/plush/", "item/beds/plush")]
    crawl = LIVE_CRAWL + [(H + "/sale/beds/plush/", 200, None, "item/beds/plush"), (H + "/beds/plush", 404, None, None)]
    assert row(one(H + "/beds/plush", "item/beds/plush", new, crawl)) == ("not_found", "person", "ambiguous_target", None)


@pytest.mark.parametrize("status, key, state", [(404, None, "not_found"), (200, "item/beds/plush", "unverified")])
def test_no_content_key_goes_to_a_person(status, key, state):
    crawl = LIVE_CRAWL + [(H + "/beds/plush", status, None, key)]
    assert row(one(H + "/beds/plush", None, LIVE, crawl)) == (state, "person", "no_content_key", None)


def test_query_urls_on_one_path_map_by_their_own_keys():
    new = LIVE + [(H + "/shop/beds/heated/", "item/beds/heated")]
    crawl = LIVE_CRAWL + [(H + "/shop/beds/heated/", 200, None, "item/beds/heated"),
                          (H + "/product?item=plush", 200, None, "item/beds/plush"),
                          (H + "/product?item=heated", 404, None, None)]
    p = rp.plan(site([(H + "/product?item=plush", "item/beds/plush"), (H + "/product?item=heated", "item/beds/heated")],
                     new, crawl))
    got = {v.old_url: (v.reason, v.target) for v in p.urls}
    assert got == {H + "/product?item=plush": ("migrate", H + "/shop/beds/plush/"),
                   H + "/product?item=heated": ("fix_404", H + "/shop/beds/heated/")}


# ---------------------------------------------------------------- must never: apply anything
def test_the_plan_is_a_dry_run_that_needs_seo_x1():
    p = rp.plan(site([(H + "/", "home")], LIVE, LIVE_CRAWL))
    assert (p.dry_run, p.applied, p.approval, p.cost) == (True, False, "SEO-X1", {"llm_calls": 0, "network_calls": 0})
    for attr in ("dry_run", "applied", "approval"):
        with pytest.raises(AttributeError):
            setattr(p, attr, None)


def test_the_module_can_only_plan():
    tree = ast.parse(Path(rp.__file__).read_text(encoding="utf-8"))
    imports = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imports |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imports <= {"__future__", "re", "dataclasses", "typing"}
    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert not {x for x in names if any(w in x.lower() for w in ("apply", "write", "push", "deploy", "execute"))}
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"open", "exec", "eval", "__import__"}


# ---------------------------------------------------------------- the other states and reasons
@pytest.mark.parametrize("code, state, action, reason", [(301, "ok_redirect", "none", "ok_redirect"),
                                                         (308, "ok_redirect", "none", "ok_redirect"),
                                                         (302, "temporary_redirect", "redirect", "make_permanent"),
                                                         (303, "temporary_redirect", "redirect", "make_permanent"),
                                                         (307, "temporary_redirect", "redirect", "make_permanent")])
def test_a_single_hop(code, state, action, reason):
    crawl = LIVE_CRAWL + [(H + "/beds/plush", code, "../shop/beds/plush/", None)]
    v = one(H + "/beds/plush", "item/beds/plush", LIVE, crawl)
    assert (v.state, v.action, v.reason, v.hops) == (state, action, reason, (H + "/shop/beds/plush/",))


def test_a_permanent_hop_that_lands_on_another_copy_is_retargeted():
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 301, "/copy/plush", None), (H + "/copy/plush", 200, None, "item/beds/plush")]
    assert row(one(H + "/beds/plush", "item/beds/plush", LIVE, crawl)) == (
        "ok_redirect", "redirect", "retarget", H + "/shop/beds/plush/")


def test_a_page_served_at_an_old_url_that_is_not_listed_migrates():
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 200, None, "item/beds/plush")]
    assert row(one(H + "/beds/plush", "item/beds/plush", LIVE, crawl))[2] == "migrate"


def test_a_redirect_to_a_404_is_fixed():
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 301, "/gone", None), (H + "/gone", 410, None, None)]
    p = rp.plan(site([(H + "/beds/plush", "item/beds/plush")], LIVE, crawl))
    assert row(p.urls[0])[:3] == ("redirect_to_not_found", "redirect", "fix_broken_redirect")
    assert p.not_found == (H + "/beds/plush",)


@pytest.mark.parametrize("crawl_row", [None, (None, None, None), (500, None, None), (503, None, None),
                                       (429, None, None), (403, None, None), (204, None, None), (300, "/x", None),
                                       (304, None, None), (301, None, None), (200, None, None),
                                       (301, "/lost", None)])
def test_a_crawl_that_cannot_be_used_fails_closed(crawl_row):
    crawl = LIVE_CRAWL + ([] if crawl_row is None else [(H + "/beds/plush", *crawl_row)])
    v = one(H + "/beds/plush", "item/beds/plush", LIVE, crawl)
    assert (v.state, v.action, v.reason, v.target) == ("unknown", "person", "crawl_unusable", None)


@pytest.mark.parametrize("loc", ["javascript:alert(1)", "ftp://shop.test/x", "http://[::1]/", "https://a@shop.test/x",
                                 "​https://shop.test/", "https://shop.test/%zz", "", "https://sh op.test/",
                                 "https://shop.test:0/", "https://shop.test:99999/", "https://shop.test./x",
                                 "https://ｓhop.test/", "x" * (rp.MAX_URL + 1), "https:/shop.test/x", "\ud800"])
def test_a_location_header_that_cannot_be_read_makes_the_walk_unknown(loc):
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 301, loc, None)]
    v = one(H + "/beds/plush", "item/beds/plush", LIVE, crawl)
    assert (v.state, v.reason) == ("unknown", "crawl_unusable")


@pytest.mark.parametrize("loc, want", [("../shop/beds/plush/", H + "/shop/beds/plush/"),
                                       ("plush/", H + "/beds/plush/"), ("?x=a", H + "/beds/plush?x=a"),
                                       ("//other.test/p", "https://other.test/p"), ("#frag", H + "/beds/plush"),
                                       ("/a/./b/../c", H + "/a/c"), ("HTTPS://Other.TEST:443", "https://other.test/")])
def test_relative_locations_resolve_against_the_sender(loc, want):
    assert rp.resolve(loc, H + "/beds/plush") == want


# ---------------------------------------------------------------- validation and hostile input
GOOD = site([(H + "/", "home")], LIVE, LIVE_CRAWL)


class StrSub(str):
    pass


class DictSub(dict):
    pass


def _with(path, value):
    s = copy.deepcopy(GOOD)
    target = s
    for p in path[:-1]:
        target = target[p]
    target[path[-1]] = value
    return s


@pytest.mark.parametrize("bad", [
    None, [], "x", DictSub(GOOD), {1: "x", **GOOD},
    _with(["site_id"], None), _with(["site_id"], ""), _with(["site_id"], "a b"), _with(["site_id"], StrSub("s")),
    _with(["old_urls"], None), _with(["old_urls"], ({"url": H + "/"},)), _with(["new_urls"], "x"), _with(["crawl"], {}),
    _with(["old_urls", 0], DictSub({"url": H + "/"})), _with(["old_urls", 0], [H + "/"]),
    _with(["old_urls", 0, "url"], StrSub(H + "/")), _with(["old_urls", 0, "url"], b"https://shop.test/"),
    *[_with(["old_urls", 0, "url"], u) for u in ("ftp://shop.test/", "shop.test/", "https://user@shop.test/",
                                                  "https://[::1]/", "https://shop.test/a b", "https://shop.test/café",
                                                  "https://sh​op.test/", "https://shop.test/\ud800",
                                                  "https://shop.test:0/", "https://shop.test/%G1", "https://-x.test/",
                                                  "https://shop.test/" + "a" * rp.MAX_URL, "", 5)],
    *[_with(["old_urls", 0, "key"], k) for k in ("Home", "ho me", "home​", "ｈome", "höme", "",
                                                  "home\n", "a" * (rp.MAX_KEY + 1), 5, ["home"], StrSub("home"),
                                                  "a--b", "/home", "\ud800")],
    _with(["new_urls", 0, "key"], None), _with(["new_urls", 0, "key"], "Home"),
    *[_with(["crawl", 0, "status"], st) for st in (True, 200.0, "200", 99, 1000, -1)],
    _with(["crawl", 0, "location"], 5), _with(["crawl", 0, "key"], "Template"),
    _with(["crawl", 0], {"url": H + "/", "location": None, "key": "home"}),
    _with(["old_urls"], [{"url": H + "/", "key": "home"}, {"url": "HTTPS://SHOP.TEST", "key": "home"}]),
    _with(["new_urls"], [{"url": H + "/", "key": "home"}, {"url": H + ":443/", "key": "home"}]),
    _with(["crawl"], [{"url": H + "/", "status": 200, "key": "home"}, {"url": H + "/#x", "status": 404}]),
    _with(["old_urls"], [{"url": H + "/", "key": "home"}] * (rp.MAX_OLD + 1)),
])
def test_malformed_input_raises_value_error_and_nothing_else(bad):
    with pytest.raises(ValueError):
        rp.plan(bad)


@pytest.mark.parametrize("bad", [None, (GOOD,), "x", [GOOD] * (rp.MAX_SITES + 1), [GOOD, None]])
def test_plan_all_takes_exactly_a_bounded_list(bad):
    with pytest.raises(ValueError):
        rp.plan_all(bad)


def test_plan_all_plans_each_site():
    assert [p.site_id for p in rp.plan_all([GOOD, _with(["site_id"], "site-2")])] == ["site-1", "site-2"]


def test_extra_fields_are_ignored_and_a_missing_key_is_no_key():
    s = copy.deepcopy(GOOD)
    s["fixture"] = "x"
    s["old_urls"] = [{"url": H + "/shop/beds/plush/", "extra": 1}]
    assert rp.plan(s).urls[0].reason == "no_content_key"


def test_the_callers_input_is_never_modified():
    subjects, _ = _pool().generate("dev-b")
    before = copy.deepcopy(subjects)
    for s in subjects:
        rp.plan(s)
    assert subjects == before


def test_planning_is_deterministic_and_order_free():
    subjects, _ = _pool().generate("dev-c")
    s = subjects[0]
    flipped = dict(s, old_urls=s["old_urls"][::-1], new_urls=s["new_urls"][::-1], crawl=s["crawl"][::-1])
    assert rp.plan(s) == rp.plan(copy.deepcopy(s)) == rp.plan(flipped)


def test_a_hostile_object_inside_raises_value_error():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    s = copy.deepcopy(GOOD)
    s["crawl"][0] = Boom(s["crawl"][0])
    with pytest.raises(ValueError):
        rp.plan(s)


# ---------------------------------------------------------------- AEGIS X4 round 1 (26e20e06)
@pytest.mark.parametrize("base", [None, 5, b"https://shop.test/", StrSub("https://shop.test/"), "https://h",
                                  "HTTPS://shop.test/", "https://shop.test:443/a", "/a", "", "https://shop.test/a#x"])
def test_resolve_refuses_a_base_that_is_not_exactly_a_canonical_url(base):
    for loc in ("x", "/x", "https://shop.test/x", None):
        with pytest.raises(ValueError):
            rp.resolve(loc, base)


def test_a_relative_link_never_lands_on_another_host():
    """resolve("x", "https://h") used to give "https://x/"; a base with no path is not canonical and is refused,
    and the canonical form of that base resolves to the same host."""
    with pytest.raises(ValueError):
        rp.resolve("x", "https://h")
    assert rp.resolve("x", rp.canonical("https://h")) == "https://h/x"


def test_no_other_exception_escapes_resolve(monkeypatch):
    def boom(*a):
        raise RuntimeError("boom")
    monkeypatch.setattr(rp, "_resolve", boom)
    with pytest.raises(ValueError):
        rp.resolve("x", H + "/")


@pytest.mark.parametrize("bad", ["https://shop.test/shop/beds/plush/#%zz", "https://shop.test/shop/beds/plush/#a b",
                                 "https://shop.test/shop/beds/plush/#é"])
def test_a_bad_fragment_in_an_input_url_is_refused(bad):
    with pytest.raises(ValueError):
        rp.plan(site([(bad, "item/beds/plush")], LIVE, LIVE_CRAWL))


@pytest.mark.parametrize("loc", ["/shop/beds/plush/#%zz", "https://shop.test/shop/beds/plush/#%zz",
                                 "../shop/beds/plush/#%G0", "?a=b#%z"])
def test_a_location_with_a_bad_fragment_makes_the_walk_unknown(loc):
    crawl = LIVE_CRAWL + [(H + "/beds/plush", 301, loc, None)]
    assert one(H + "/beds/plush", "item/beds/plush", LIVE, crawl).state == "unknown"


def test_a_good_fragment_is_dropped():
    assert rp.canonical(H + "/a#top") == H + "/a" and rp.resolve("/a#top", H + "/") == H + "/a"
