"""SEO-X2 rank tracker: unit rules, must-nevers, hostile input, and certification against the shared MVP fixture pool
(SEO-X2, 1,340 tracking tasks per seed, two pulls each). The key is the generator's planted answer; this test never
imports the pool's oracle, and the module never reads an answer field."""

import copy
import encodings.idna
import json
import sys
from pathlib import Path

import pytest

import rank_tracker as rt

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "rank_tracker.py"
CLIENT = "sunny-dental.test"


def _strict(x):
    return json.dumps(x, sort_keys=True)


# ---------------------------------------------------------------- a small SERP builder for the unit tests
def ace(host):
    """A host's link form: SERP links are ASCII, an IDN host in punycode (the domain field may stay Unicode)."""
    return ".".join(lab if lab.isascii() else encodings.idna.ToASCII(lab).decode("ascii") for lab in host.split("."))


def organic(host, path="services", n=None, domain=None):
    return {"type": "organic", "domain": domain if domain is not None else host,
            "url": f"https://{ace(host)}/{path}", "title": "t"}


def serp(org_hosts, features=(), keyword="best dentist phoenix", loc=2840, lang="en", device="desktop",
         spell=None, extra=None):
    """A passing payload: ``org_hosts`` (10 by default) in organic order, ``features`` (dicts) placed first."""
    items = [dict(f) for f in features] + [organic(h) if isinstance(h, str) else dict(h) for h in org_hosts]
    groups = {}
    for n, it in enumerate(items, 1):
        groups[it["type"]] = groups.get(it["type"], 0) + 1
        it.setdefault("rank_group", groups[it["type"]])
        it["rank_absolute"] = n
    result = {"keyword": keyword, "type": "organic", "location_code": loc, "language_code": lang, "spell": spell,
              "items_count": len(items), "items": items}
    if extra:
        result.update(extra)
    return {"status_code": 20000, "status_message": "Ok.", "tasks_count": 1,
            "tasks": [{"id": "pull-a", "status_code": 20000, "status_message": "Ok.",
                       "data": {"keyword": keyword, "location_code": loc, "language_code": lang, "device": device,
                                "depth": 10},
                       "result": [result]}]}


def comps(n=10):
    return [f"rival{chr(97 + i)}.test" for i in range(n)]


def ranked(pos, host=CLIENT, n=10):
    hosts = comps(n)
    hosts[pos - 1] = host
    return hosts


def task(pulls, target=None, scope="domain", **req):
    request = {"keyword": "best dentist phoenix", "location_code": 2840, "language_code": "en",
               "device": "desktop", "depth": 10}
    request.update(req)
    tgt = {"domain": CLIENT, "scope": scope} if target is None else target
    return {"task_id": "t1", "request": request, "target": None if target == "none" else tgt, "pulls": pulls}


def run(*pulls, **kw):
    return rt.track_one(task(list(pulls), **kw))


# ---------------------------------------------------------------- combining pulls
def test_two_agreeing_pulls_are_measured_at_the_first_pulls_position():
    r = run(serp(ranked(4)), serp(ranked(5)))
    assert (r.status, r.position, r.pull_positions) == ("measured", 4, (4, 5))
    assert r.ranking_url == "https://sunny-dental.test/services" and r.serps_used == 2


def test_pulls_more_than_one_apart_are_volatile_and_give_no_number():
    r = run(serp(ranked(2)), serp(ranked(4)))
    assert (r.status, r.position, r.pull_positions) == ("volatile", None, (2, 4))


def test_ranked_in_one_pull_only_is_volatile():
    r = run(serp(ranked(10)), serp(comps()))
    assert (r.status, r.position) == ("volatile", None)


def test_neither_pull_ranks_the_client():
    r = run(serp(comps()), serp(comps()))
    assert (r.status, r.position, r.reasons) == ("not_ranked", None, ())


def test_one_pull_alone_is_unconfirmed_with_its_number():
    r = run(serp(ranked(3)))
    assert (r.status, r.position, r.serps_used) == ("unconfirmed", 3, 1)


def test_a_failed_first_pull_takes_the_repull_number_unconfirmed():
    bad = serp(ranked(1))
    bad["tasks"][0]["status_code"] = 50000
    r = run(bad, serp(ranked(6)))
    assert (r.status, r.position, r.reasons) == ("unconfirmed", 6, ("task_failed",))


# ---------------------------------------------------------------- must-never: a number from a bad SERP
def _both(fn, pos=3):
    a, b = serp(ranked(pos)), serp(ranked(pos))
    fn(a), fn(b)
    return run(a, b)


BAD_SERPS = {
    "task_failed": lambda p: p["tasks"][0].update(status_code=40102, result=None),
    "top_failed": lambda p: p.update(status_code=50000),
    "malformed_no_tasks": lambda p: p.pop("tasks"),
    "malformed_two_tasks": lambda p: p["tasks"].append(p["tasks"][0]),
    "malformed_rank_bool": lambda p: p["tasks"][0]["result"][0]["items"][0].update(rank_group=True),
    "malformed_rank_str": lambda p: p["tasks"][0]["result"][0]["items"][0].update(rank_group="1"),
    "malformed_count_float": lambda p: p["tasks"][0]["result"][0].update(items_count=10.0),
    "malformed_status_str": lambda p: p["tasks"][0].update(status_code="20000"),
    "malformed_empty_result": lambda p: p["tasks"][0].update(result=[]),
    "truncated_count": lambda p: p["tasks"][0]["result"][0].update(items_count=11),
    "truncated_depth": lambda p: (p["tasks"][0]["result"][0].update(items=p["tasks"][0]["result"][0]["items"][:7],
                                                                    items_count=7)),
    "rank_gap": lambda p: p["tasks"][0]["result"][0]["items"][5].update(rank_group=7),
    "rank_absolute_gap": lambda p: p["tasks"][0]["result"][0]["items"][0].update(rank_absolute=2),
    "location_result": lambda p: p["tasks"][0]["result"][0].update(location_code=21101),
    "location_echo": lambda p: p["tasks"][0]["data"].update(location_code=21101),
    "language": lambda p: p["tasks"][0]["result"][0].update(language_code="es"),
    "language_echo": lambda p: p["tasks"][0]["data"].update(language_code="es"),
    "device": lambda p: p["tasks"][0]["data"].update(device="mobile"),
    "keyword": lambda p: p["tasks"][0]["result"][0].update(keyword="best plumber phoenix"),
    "keyword_invisible": lambda p: p["tasks"][0]["result"][0].update(keyword="best den​tist phoenix"),
    "showing_results_for": lambda p: p["tasks"][0]["result"][0].update(spell={"keyword": "x",
                                                                              "type": "showing_results_for"}),
    "unknown_spell": lambda p: p["tasks"][0]["result"][0].update(spell={"keyword": "x", "type": "new_kind"}),
    "personalised": lambda p: p["tasks"][0]["result"][0].update(personalized=True),
    "personalised_str": lambda p: p["tasks"][0]["result"][0].update(personalized="no"),
    "bad_url": lambda p: p["tasks"][0]["result"][0]["items"][0].update(url="javascript:void(0)"),
    "domain_field_lies": lambda p: p["tasks"][0]["result"][0]["items"][0].update(domain=CLIENT),
}
WANT = {"task_failed": "task_failed", "top_failed": "task_failed", "truncated_count": "truncated",
        "truncated_depth": "truncated", "rank_gap": "rank_inconsistent", "rank_absolute_gap": "rank_inconsistent",
        "location_result": "location_mismatch", "location_echo": "location_mismatch",
        "language": "language_mismatch", "language_echo": "language_mismatch", "device": "device_mismatch",
        "keyword": "keyword_mismatch", "keyword_invisible": "keyword_mismatch",
        "showing_results_for": "autocorrected", "unknown_spell": "autocorrected", "personalised": "personalised",
        "personalised_str": "personalised", "bad_url": "bad_url", "domain_field_lies": "item_domain_mismatch"}


@pytest.mark.parametrize("name", sorted(BAD_SERPS))
def test_no_number_from_a_failed_truncated_foreign_or_personalised_serp(name):
    r = _both(BAD_SERPS[name])
    want = WANT.get(name, "malformed_payload")
    assert (r.status, r.position, r.reasons) == ("unmeasured", None, (want,))
    assert r.pull_positions == (None, None) and r.features is None and r.ranking_url is None


def test_a_truncated_serp_with_the_client_inside_it_still_gives_no_number():
    a = serp(ranked(2))
    res = a["tasks"][0]["result"][0]
    res["items"], res["items_count"] = res["items"][:6], 6
    r = run(a)
    assert (r.status, r.position) == ("unmeasured", None)


def test_did_you_mean_is_only_a_suggestion():
    sp = {"keyword": "x", "type": "did_you_mean"}
    r = run(serp(ranked(3), spell=sp), serp(ranked(3), spell=sp))
    assert (r.status, r.position) == ("measured", 3)


def test_personalized_false_and_keyword_case_are_fine():
    r = run(serp(ranked(3), extra={"personalized": False}), serp(ranked(3), keyword="Best  Dentist PHOENIX"))
    assert (r.status, r.position) == ("measured", 3)


def test_only_the_data_echo_keyword_differs():
    p = serp(ranked(3))
    p["tasks"][0]["data"]["keyword"] = "best plumber phoenix"
    assert run(p).reasons == ("keyword_mismatch",)


def test_a_result_past_the_depth_is_not_ranked():
    """AEGIS round 1 review: position 11 at depth 10 is not a position."""
    hosts = comps(11)
    hosts[10] = CLIENT
    r = run(serp(hosts), serp(hosts))
    assert (r.status, r.position, r.pull_positions, r.reasons) == ("not_ranked", None, (None, None), ())


def test_the_mobile_serp_for_a_mobile_request_is_read():
    r = run(serp(ranked(3), device="mobile"), serp(ranked(3), device="mobile"), device="mobile")
    assert (r.status, r.position) == ("measured", 3)


def test_mobile_serp_for_a_desktop_request_is_refused_and_vice_versa():
    assert run(serp(ranked(3), device="mobile")).reasons == ("device_mismatch",)
    assert run(serp(ranked(3)), device="mobile").reasons == ("device_mismatch",)


# ---------------------------------------------------------------- must-never: mixing organic with features
FEATURE_ITEMS = {
    "paid": {"type": "paid", "domain": CLIENT, "url": f"https://{CLIENT}/ad"},
    "local_pack": {"type": "local_pack", "domain": CLIENT, "url": f"https://{CLIENT}/"},
    "featured_snippet": {"type": "featured_snippet", "domain": CLIENT, "url": f"https://{CLIENT}/a"},
    "ai_overview": {"type": "ai_overview", "references": [{"domain": CLIENT, "url": f"https://{CLIENT}/b"}]},
    "people_also_ask": {"type": "people_also_ask", "items": [{"domain": CLIENT, "url": f"https://{CLIENT}/c"}]},
    "video": {"type": "video", "items": [{"url": f"https://{CLIENT}/v"}]},
    "shopping": {"type": "shopping", "items": [{"url": f"https://{CLIENT}/s"}]},
}


@pytest.mark.parametrize("feature", rt.FEATURES)
def test_the_client_in_a_feature_only_is_reported_there_and_never_given_a_position(feature):
    r = run(serp(comps(), [FEATURE_ITEMS[feature]]), serp(comps(), [FEATURE_ITEMS[feature]]))
    assert (r.status, r.position) == ("not_ranked", None)
    flags = {n: (p, c) for n, p, c in r.features}
    assert flags[feature] == (True, True)
    assert all(flags[f] == (False, False) for f in rt.FEATURES if f != feature)


@pytest.mark.parametrize("feature", rt.FEATURES)
def test_features_above_the_organic_results_do_not_shift_the_position(feature):
    feats = [FEATURE_ITEMS[feature], FEATURE_ITEMS["paid"]]
    r = run(serp(ranked(4), feats), serp(ranked(4), feats))
    assert (r.status, r.position) == ("measured", 4)
    assert dict((n, c) for n, _p, c in r.features)["paid"] is True


def test_a_feature_relabelled_as_organic_type_breaks_the_ranks_not_the_count():
    p = serp(ranked(4))
    p["tasks"][0]["result"][0]["items"][1]["type"] = "Organic"
    assert run(p).reasons == ("rank_inconsistent", "truncated")


def test_a_map_listing_with_no_website_is_not_the_client():
    lp = {"type": "local_pack", "domain": None, "url": None}
    r = run(serp(comps(), [lp]))
    assert dict((n, (p, c)) for n, p, c in r.features)["local_pack"] == (True, False)


def test_duplicate_urls_are_two_positions_never_deduplicated():
    hosts = comps()
    hosts[1] = {"type": "organic", "domain": "rivala.test", "url": "https://rivala.test/services?utm_campaign=x"}
    hosts[4] = CLIENT
    hosts[7] = {"type": "organic", "domain": CLIENT, "url": f"https://{CLIENT}/services?utm_source=gmb"}
    r = run(serp(hosts), serp(hosts))
    assert (r.position, r.all_positions) == (5, (5, 8))


# ---------------------------------------------------------------- domain matching rules
@pytest.mark.parametrize("host, scope, counts", [
    ("www.sunny-dental.test", "host", True), ("www.sunny-dental.test", "domain", True),
    ("SUNNY-DENTAL.TEST", "host", True), ("sunny-dental.test.", "host", True),
    ("shop.sunny-dental.test", "domain", True), ("shop.sunny-dental.test", "host", False),
    ("www2.sunny-dental.test", "host", False), ("sunny-dental.test..", "domain", False),
    ("sunnydental.test", "domain", False), ("sunny-dentaI.test", "domain", False),
    ("sunny-dental.test.evil.test", "domain", False), ("xn--unny-dental-mvj.test", "domain", False),
])
def test_match_rules(host, scope, counts):
    rule, why = rt._read_rule({"domain": CLIENT, "scope": scope})
    assert why is None
    assert rule.matches(rt.url_host(f"https://{host}/x")) is counts


@pytest.mark.parametrize("url", ["https://sunny-dental.test@evil.test/", "https://evil.test\\@sunny-dental.test/",
                                 "https://%73unny-dental.test/", "https://sunny-dental.test:abc/",
                                 "https://ｓｕｎｎｙ-dental.test/", "https://sunny-dental.test /",
                                 "ftp://sunny-dental.test/", "//sunny-dental.test/", "https://[::1]/",
                                 "https://sunny­-dental.test/", "https://sunny-dental.test​/",
                                 "https://sunny-dental.test\ud800/", "https://" + "a" * 64 + ".test/", 7, None,
                                 "https://rivala.test/a\\b"])          # a backslash anywhere, the path included
def test_unreadable_urls_never_match(url):
    assert rt.url_host(url) is None


def test_idn_hosts_match_in_either_form():
    for dom in ("piñata-pets.test", "xn--piata-pets-u9a.test", "PIÑATA-PETS.TEST", "XN--PIATA-PETS-U9A.TEST"):
        rule, why = rt._read_rule({"domain": dom, "scope": "host"})
        assert why is None and rule.matches(rt.url_host("https://www.xn--piata-pets-u9a.test/")), dom
    # a Unicode domain field over its punycode link is the same host (not a mismatch)
    item = {"type": "organic", "domain": "piñata-pets.test", "url": "https://xn--piata-pets-u9a.test/a"}
    hosts = comps()
    hosts[2] = item
    r = rt.track_one(task([serp(hosts)], target={"domain": "piñata-pets.test", "scope": "host"}))
    assert (r.status, r.position) == ("unconfirmed", 3)


# AEGIS round 1 (bd98b72b) High: ASCII first, then fold. No Unicode case mapping decides a match.
@pytest.mark.parametrize("url", ["httpſ://sunny-dental.test/", "https://piñata-pets.test/",
                                 "https://\u212aey.test/", "https://sunny-dental.tesſ/", "HTTPſ://x.test/"])
def test_a_link_must_be_ascii_before_it_is_parsed(url):
    assert rt.url_host(url) is None


def test_the_long_s_scheme_never_gives_the_client_a_position():
    hosts = comps()
    hosts[0] = {"type": "organic", "domain": CLIENT, "url": "httpſ://sunny-dental.test/"}
    r = run(serp(hosts), serp(hosts))
    assert (r.status, r.position, r.reasons) == ("unmeasured", None, ("bad_url",))


def test_ascii_case_is_still_ignored_in_scheme_and_host():
    assert rt.url_host("HTTPS://WWW.Sunny-Dental.TEST/x") == "www.sunny-dental.test"


@pytest.mark.parametrize("host", ["\u212aey.test", "\u017funny-dental.test", "sunny-dental.\u212aest",
                                  "\u0130nfo.test"])
def test_kelvin_sign_long_s_and_dotted_capital_i_are_unreadable_hosts(host):
    assert rt.read_host(host) is None


def test_the_dotless_i_is_its_own_idn_label_never_i():
    h = rt.read_host("\u0131nfo.test")
    assert h is not None and h.startswith("xn--") and h != "info.test"
    rule, _ = rt._read_rule({"domain": "info.test", "scope": "host"})
    assert not rule.matches(h)


def test_a_kelvin_sign_in_the_rule_or_the_domain_field_is_refused():
    assert rt._read_rule({"domain": "\u212aey.test", "scope": "host"})[1] == "match_rule_ambiguous"
    hosts = comps()
    hosts[0] = {"type": "organic", "domain": "\u212aey.test", "url": "https://key.test/"}
    assert run(serp(hosts)).reasons == ("item_domain_mismatch",)


def test_a_kelvin_sign_in_the_keyword_is_a_mismatch():
    p = serp(ranked(3))
    p["tasks"][0]["result"][0]["keyword"] = "bes\u212a dentist phoenix"          # Kelvin sign, not "k"
    assert run(p).reasons == ("keyword_mismatch",)
    p = serp(ranked(3))
    p["tasks"][0]["result"][0]["keyword"] = "best\u3000dentist phoenix"       # ideographic space is not ASCII
    assert run(p).reasons == ("keyword_mismatch",)


def test_deviation_characters_and_non_canonical_punycode_are_unreadable():
    assert rt.read_host("faß.test") is None
    assert rt.read_host("xn--fa-hia.test") is None          # decodes to "faß"
    assert rt.read_host("xn--zz.test") is None               # not valid punycode
    assert rt.read_host("XN--PIATA-PETS-U9A.TEST") == "xn--piata-pets-u9a.test"


@pytest.mark.parametrize("target, why", [
    (None, "no_match_rule"),
    ({"domain": "blog.sunny-dental.test", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "test", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "test", "scope": "host"}, "match_rule_ambiguous"),
    ({"domain": "co.uk", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "github.io", "scope": "host"}, "match_rule_ambiguous"),
    ({"domain": "shop.co.uk", "scope": "domain"}, None),
    ({"domain": "me.github.io", "scope": "domain"}, None),
    ({"domain": "xn--sunny-dentl-7ij.test", "scope": "domain"}, "match_rule_ambiguous"),   # Latin + Cyrillic a
    ({"domain": "https://sunny-dental.test/", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "sunny-dental.test:8080", "scope": "host"}, "match_rule_ambiguous"),
    ({"domain": "sunny-dental..test", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "me@sunny-dental.test", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "sunny dental.test", "scope": "domain"}, "match_rule_ambiguous"),
    ({"domain": "www.sunny-dental.test", "scope": "domain"}, None),
    ({"domain": "sunny-dental.test.", "scope": "domain"}, None),
])
def test_the_match_rule_is_read_or_refused(target, why):
    assert rt._read_rule(target)[1] == why


def test_mixed_script_fixture_target_is_really_mixed():
    rule, why = rt._read_rule({"domain": rt.read_host("сunny-dental.test"), "scope": "domain"})
    assert why == "match_rule_ambiguous"


@pytest.mark.parametrize("target", [None, {"domain": "blog.sunny-dental.test", "scope": "domain"}])
def test_no_or_ambiguous_rule_is_unmeasured_and_names_no_client(target):
    r = rt.track_one(task([serp(ranked(3)), serp(ranked(3))], target="none" if target is None else target))
    assert (r.status, r.position, r.pull_positions, r.lookalike_hosts) == ("unmeasured", None, (None, None), ())
    assert all(c is None for _n, _p, c in r.features)


# ---------------------------------------------------------------- lookalikes are never the client
@pytest.mark.parametrize("look, listed", [
    ("xn--unny-dental-mvj.test", "xn--unny-dental-mvj.test"),      # Cyrillic dze for s
    ("xn--sunny-dentl-7ij.test", "xn--sunny-dentl-7ij.test"),      # Cyrillic a, mixed script
    ("sunny-denta1.test", "sunny-denta1.test"), ("sunnydental.test", "sunnydental.test"),
    ("súnny-dental.test", "xn--snny-dental-4gb.test"), ("surnny-dental.test", None),
    ("sunny-dentaI.test", None),                                    # upper-case I reads as "i": not the skeleton
    ("sunny-dental-reviews.test", None)])
def test_a_lookalike_ranking_above_the_client_is_listed_and_never_counted(look, listed):
    hosts = ranked(6)
    hosts[1] = look
    r = run(serp(hosts), serp(hosts))
    assert (r.status, r.position) == ("measured", 6)
    assert r.lookalike_hosts == ((listed,) if listed else ())


def test_the_fixture_lookalike_kinds_are_all_detected():
    for look in ("xn--sunny-dentl-7ij.test", "sunny-denta1.test", "sunnydental.test", "súnny-dental.test"):
        h = rt.read_host(look)
        assert h is not None and rt.skeleton(h) == rt.skeleton(CLIENT), look
    assert rt.skeleton(rt.read_host("summit-spa.test")) == rt.skeleton("surnmit-spa.test")


def test_a_lookalike_alone_leaves_the_client_not_ranked():
    hosts = comps()
    hosts[0] = "sunny-denta1.test"
    r = run(serp(hosts), serp(hosts))
    assert (r.status, r.position, r.lookalike_hosts) == ("not_ranked", None, ("sunny-denta1.test",))


# ---------------------------------------------------------------- input validation (ValueError only)
def _good():
    return task([serp(ranked(3))])


@pytest.mark.parametrize("mutate", [
    lambda t: t.update(task_id=1), lambda t: t.update(task_id=""), lambda t: t.update(task_id="é"),
    lambda t: t.update(extra=1), lambda t: t.pop("pulls"), lambda t: t.update(pulls=[]),
    lambda t: t.update(pulls=[{}, {}, {}]), lambda t: t.update(pulls=({},)),
    lambda t: t["request"].update(location_code=True), lambda t: t["request"].update(location_code=2840.0),
    lambda t: t["request"].update(location_code=0), lambda t: t["request"].update(location_code="2840"),
    lambda t: t["request"].update(depth=0), lambda t: t["request"].update(depth=101),
    lambda t: t["request"].update(depth=False), lambda t: t["request"].update(device="tablet"),
    lambda t: t["request"].update(language_code="EN"), lambda t: t["request"].update(language_code="english"),
    lambda t: t["request"].update(keyword=""), lambda t: t["request"].update(keyword=" "),
    lambda t: t["request"].update(keyword="a​b"), lambda t: t["request"].update(keyword="a\ud800"),
    lambda t: t["request"].update(keyword="x" * 501), lambda t: t["request"].pop("depth"),
    lambda t: t["request"].update(os="windows"),
    lambda t: t.update(target={"domain": CLIENT}), lambda t: t.update(target={"domain": CLIENT, "scope": "url"}),
    lambda t: t.update(target={"domain": 5, "scope": "host"}), lambda t: t.update(target=CLIENT),
    lambda t: t.update(target={"domain": "a\ud800.test", "scope": "host"}),
    lambda t: t.update(target={"domain": "", "scope": "host"}),
])
def test_malformed_tasks_raise_value_error(mutate):
    t = _good()
    mutate(t)
    with pytest.raises(ValueError):
        rt.track_one(t)


def test_subclasses_are_refused():
    class S(str):
        pass

    class D(dict):
        pass
    t = _good()
    t["task_id"] = S("t1")
    with pytest.raises(ValueError):
        rt.track_one(t)
    with pytest.raises(ValueError):
        rt.track_one(D(_good()))


def test_batch_rules():
    with pytest.raises(ValueError):
        rt.track([_good(), _good()])                    # duplicate task_id
    with pytest.raises(ValueError):
        rt.track((_good(),))
    with pytest.raises(ValueError):
        rt.track([_good()] * (rt.MAX_TASKS + 1))
    with pytest.raises(ValueError):
        rt.track([1])


# ---------------------------------------------------------------- hostile payloads: never a crash, never a number
class Weird:
    def __eq__(self, other):
        raise RuntimeError("boom")

    def __hash__(self):
        raise RuntimeError("boom")


def _nest(depth):
    x = []
    for _ in range(depth):
        x = [x]
    return x


HOSTILE = [None, 0, True, "x", [], {}, {"status_code": True, "tasks": []}, {"status_code": 20000},
           {"status_code": 20000, "tasks": [None]}, {"status_code": 20000, "tasks": [{"status_code": 20000}]},
           {"status_code": 20000, "tasks": [{"status_code": 20000, "data": {}, "result": [{}]}]},
           {"status_code": Weird(), "tasks": [Weird()]}, _nest(10_000), {"tasks": _nest(10_000)}]


@pytest.mark.parametrize("payload", HOSTILE, ids=range(len(HOSTILE)))
def test_hostile_payloads_are_malformed_never_a_crash(payload):
    r = run(payload)
    assert (r.status, r.position, r.reasons) == ("unmeasured", None, ("malformed_payload",))


def test_hostile_values_inside_a_good_payload():
    cases = []
    for field, value in (("items", [{"type": "organic"}] * 3), ("items", [None]), ("items", [Weird()]),
                         ("items", [{}] * (rt.MAX_ITEMS + 1)), ("spell", "showing"), ("spell", {"type": 1}),
                         ("keyword", 5), ("location_code", "2840"), ("items_count", None)):
        p = serp(ranked(3))
        p["tasks"][0]["result"][0][field] = value
        cases.append(p)
    p = serp(ranked(3), [{"type": "ai_overview", "references": [{"url": 5}]}])
    cases.append(p)
    p = serp(ranked(3), [{"type": "video", "items": [{"url": "x"}] * (rt.MAX_SUBITEMS + 1)}])
    cases.append(p)
    p = serp(ranked(3), [{"type": "paid", "url": ["https://sunny-dental.test/"]}])
    cases.append(p)
    p = serp(ranked(3))
    p["tasks"][0]["result"][0]["items"][2]["url"] = None
    cases.append(p)
    for p in cases:
        r = run(p)
        assert (r.status, r.reasons) == ("unmeasured", ("malformed_payload",)), p["tasks"][0]["result"][0]


def test_huge_strings_in_the_payload_are_bounded():
    p = serp(ranked(3))
    p["tasks"][0]["result"][0]["keyword"] = "best dentist phoenix " * 100_000
    p["tasks"][0]["result"][0]["items"][0]["url"] = "https://rivala.test/" + "a" * 100_000
    assert set(run(p).reasons) == {"keyword_mismatch", "bad_url"}


def test_unknown_item_types_are_ignored_but_ranked():
    extra = {"type": "related_searches", "items": [Weird()]}
    r = run(serp(ranked(3), [extra]))
    assert (r.status, r.position) == ("unconfirmed", 3)


# ---------------------------------------------------------------- purity and cost
def test_input_is_never_mutated_and_output_is_deterministic():
    tasks = [task([serp(ranked(3)), serp(ranked(4))]), dict(task([serp(comps())]), task_id="t2")]
    before = copy.deepcopy(tasks)
    a, b = rt.track(tasks), rt.track(tasks)
    assert tasks == before and a == b


def test_cost_counts_every_serp_including_failed_ones():
    bad = serp(ranked(3))
    bad["status_code"] = 50000
    run_ = rt.track([task([bad, serp(ranked(3))]), dict(task([serp(ranked(3))]), task_id="t2")])
    assert run_.serps_used == 3 and run_.cost_ceiling_micro_usd == 3 * 600


def test_the_module_never_reads_the_answer_key_or_the_oracle():
    text = SRC.read_text(encoding="utf-8")
    for word in ("oracle", "poolgen", "answers", "_answer", "mvp_pools"):
        assert word not in text, word


# ---------------------------------------------------------------- certification on the pool's DEV seeds
@pytest.fixture(scope="module")
def pool():
    sys.path.insert(0, str(POOLS))
    try:
        from poolgen import rank_serps
    finally:
        sys.path.remove(str(POOLS))
    return rank_serps


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_dev_seed_matches_the_key_exactly(pool, seed):
    tasks, key = pool.generate(seed)
    frozen = copy.deepcopy(tasks)
    result = rt.track(tasks)
    got = [r.as_dict() for r in result.reports]
    mismatches = [(g["task_id"], g, k) for g, k in zip(got, key) if _strict(g) != _strict(k)]
    assert not mismatches, mismatches[:3]
    assert tasks == frozen
    # the bars, as measured on this seed
    both = [g for g in got if g["pull_reasons"] == [[], []] and None not in g["pull_positions"]]
    agree = sum(abs(g["pull_positions"][0] - g["pull_positions"][1]) <= 1 for g in both)
    assert len(tasks) >= 1000 and agree / len(both) >= 0.95
    assert all(g["status"] == "volatile" for g in both if abs(g["pull_positions"][0] - g["pull_positions"][1]) > 1)
    assert all(g["position"] is None for g in got if g["status"] in ("unmeasured", "volatile", "not_ranked"))
    assert result.serps_used == 2 * len(tasks)
    assert result.cost_ceiling_micro_usd == result.serps_used * 600


def test_the_grader_notices_a_wrong_answer(pool):
    tasks, key = pool.generate("dev-a")
    got = [r.as_dict() for r in rt.track(tasks).reports]
    i = next(n for n, k in enumerate(key) if k["status"] == "measured")
    wrong = copy.deepcopy(got)
    wrong[i]["position"] += 1
    assert sum(_strict(g) != _strict(k) for g, k in zip(wrong, key)) == 1
    wrong[i] = dict(got[i], position=True if got[i]["position"] == 1 else got[i]["position"])
    j = next(n for n, k in enumerate(key) if k["position"] == 1)
    wrong[j] = dict(got[j], position=True)
    assert _strict(wrong[j]) != _strict(key[j])            # True is not 1
