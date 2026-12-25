"""SEO-C3 AI crawler access gate: RFC 9309 rules, the Wave 1 parser gaps the gate closes, the HTTP / edge rules,
must-nevers, strict validation, hostile input, and certification against the shared MVP pool (SEO-C3, 220 configs per
seed, 1,100 crawler verdicts). The key is the generator's planted answer; certification never uses the pool's oracle
(one differential test imports only the oracle's matcher)."""

import ast
import base64
import copy
import random
import re
import sys
import time
from pathlib import Path

import pytest

import ai_crawler_gate as gate
from primitives import robots as wave1

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "ai_crawler_gate.py"
HTTP = ("OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot")
OK = {"identity": "verified", "status": 200, "headers": {"Content-Type": "text/html"}}


def cfg(text="User-agent: *\nDisallow: /admin/\n", paths=("/", "/blog/post-1"), status=200, redirects=0,
        crawlers=None, baseline=None, **entries):
    base = {name: {"want": "allow", "probe": copy.deepcopy(OK), "edge": []} for name in HTTP}
    base["Google-Extended"] = {"want": "allow"}
    for name, change in entries.items():
        base[name.replace("_", "-")].update(change)
    return {"config_id": "cfg-1", "site": "https://shop.test", "paths": list(paths),
            "robots": {"status": status, "redirects": redirects, "text": text},
            "baseline": baseline if baseline is not None else {"status": 200, "headers": {}},
            "crawlers": crawlers if crawlers is not None else base}


def run(config):
    return {v.crawler: v for v in gate.evaluate(config).verdicts}


def one(text, name="ClaudeBot", paths=("/", "/blog/post-1")):
    return run(cfg(text, paths))[name]


# ---------------------------------------------------------------- RFC 9309 through Wave 1's parser
def test_a_clean_site_is_reachable_for_every_crawler():
    out = run(cfg())
    assert {v.verdict for v in out.values()} == {"reachable"} and {v.finding for v in out.values()} == {"ok"}
    assert all(v.handoff is None for v in out.values())


def test_named_group_beats_star_and_groups_do_not_inherit():
    text = "User-agent: *\nDisallow: /\n\nUser-agent: ClaudeBot\nDisallow: /blog/\n"
    out = run(cfg(text))
    assert out["ClaudeBot"].blocked_paths == ("/blog/post-1",)        # "/" allowed: * rules do not apply
    assert out["Bingbot"].blocked_paths == ("/", "/blog/post-1") and out["Bingbot"].verdict == "blocked"


@pytest.mark.parametrize("rules, path, blocked", [
    (["Disallow: /private/", "Allow: /private/public-page"], "/private/public-page", False),
    (["Allow: /private/public-page", "Disallow: /private/"], "/private/report", True),
    (["Allow: /blog*", "Disallow: /blog/"], "/blog/post-1", False),                 # equal length: allow wins
    (["Disallow: /*-print$"], "/docs/guide-print", True),
    (["Disallow: /*-print$"], "/docs/guide-print?page=2", False),
    (["Disallow: /*?sort="], "/products?sort=price", True),
    (["Disallow: /*?sort="], "/products", False),
    (["Disallow:"], "/anything", False),                                           # empty disallow
    (["Disallow: /"], "/robots.txt", False),                                       # always allowed
    (["Disallow: /~user/"], "/~user/home", True),
    (["Disallow: /blog$"], "/blog/x", False),
])
def test_longest_match_wildcards_and_anchors(rules, path, blocked):
    v = one("User-agent: ClaudeBot\n" + "\n".join(rules) + "\n", paths=(path,))
    assert (path in v.blocked_paths) is blocked and v.verdict == ("blocked" if blocked else "reachable")


def test_groups_for_one_crawler_merge_and_several_agents_share_a_group():
    text = ("User-agent: ClaudeBot\nDisallow: /blog/\n\nUser-agent: *\nDisallow: /tmp/\n\nUser-agent: claudebot\n"
            "Disallow: /about\n\nUser-agent: Bingbot\nUser-agent: PerplexityBot\nDisallow: /about\n")
    out = run(cfg(text, paths=("/blog/post-1", "/about", "/")))
    assert out["ClaudeBot"].blocked_paths == ("/about", "/blog/post-1")
    assert out["Bingbot"].blocked_paths == out["PerplexityBot"].blocked_paths == ("/about",)


def test_rules_before_any_user_agent_are_ignored():
    assert one("Disallow: /\nUser-agent: *\nDisallow: /admin/\n").verdict == "reachable"


def test_case_in_a_user_agent_still_applies_and_a_version_is_review():
    assert one("User-agent: claudebot\nDisallow: /blog/\n").blocked_paths == ("/blog/post-1",)
    assert one("User-agent: claudebot/1.2\nDisallow: /blog/\n").reasons == ("robots_ambiguous_user_agent",)


def test_googlebot_rules_do_not_bind_google_extended():
    out = run(cfg("User-agent: Googlebot\nDisallow: /\n\nUser-agent: Google-Extended\nDisallow: /blog/\n"))
    assert out["Google-Extended"].blocked_paths == ("/blog/post-1",)
    assert run(cfg("User-agent: Googlebot\nDisallow: /\n"))["Google-Extended"].verdict == "reachable"


@pytest.mark.parametrize("status, reason, verdict", [(404, None, "reachable"), (410, None, "reachable"),
                                                     (403, None, "reachable"), (401, None, "reachable"),
                                                     (429, "robots_rate_limited", "review"),
                                                     (500, "robots_unreachable", "blocked"),
                                                     (503, "robots_unreachable", "blocked"),
                                                     (301, "robots_redirect_unresolved", "review"),
                                                     (308, "robots_redirect_unresolved", "review")])
def test_robots_status_rules(status, reason, verdict):
    v = run(cfg("User-agent: *\nDisallow: /\n", status=status))["Google-Extended"]
    assert v.verdict == verdict and v.reasons == ((reason,) if reason else ())
    if verdict == "blocked":
        assert v.blocked_paths == ("/", "/blog/post-1")


def test_five_redirects_are_followed_six_are_not():
    assert run(cfg(redirects=5))["ClaudeBot"].verdict == "reachable"
    assert run(cfg(redirects=6))["ClaudeBot"].reasons == ("robots_redirect_unresolved",)


def test_robots_not_fetched_is_review_never_a_guess():
    c = cfg()
    c["robots"] = None
    assert {v.reasons for v in run(c).values()} == {("robots_not_fetched",)}


# ---------------------------------------------------------------- the Wave 1 gaps the gate closes
def test_another_record_between_user_agent_lines_does_not_split_the_group():
    for record in ("Crawl-delay: 10", "Sitemap: https://www.example.com/s.xml", "Host: www.example.com"):
        text = f"User-agent: ClaudeBot\n{record}\nUser-agent: Bingbot\nDisallow: /blog/\n"
        assert wave1.parse(text).allowed("ClaudeBot", "/blog/post-1")      # Wave 1 alone: allowed
        assert one(text).blocked_paths == ("/blog/post-1",)                  # RFC 9309 2.2.4


def test_a_leading_bom_and_cr_or_crlf_line_ends():
    body = "User-agent: ClaudeBot\nDisallow: /blog/\n"
    assert wave1.parse("\ufeffUser-agent: *\nDisallow: /\n").allowed("x", "/")   # Wave 1 alone: BOM hides the line
    for text in ("\ufeff" + body, body.replace("\n", "\r\n"), body.replace("\n", "\r"),
                 "\ufeff" + body.replace("\n", "\r\n")):
        assert one(text).blocked_paths == ("/blog/post-1",), repr(text)


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1e"])
def test_a_line_separator_inside_a_rule_is_review(sep):
    text = f"User-agent: ClaudeBot\nDisallow: /blog/{sep}Allow: /\n"
    v = one(text)
    assert v.verdict == "review" and v.reasons == ("line_separator", "robots_suspect_rule")
    assert run(cfg(text))["Bingbot"].reasons == ("line_separator",)        # round 5: the whole file goes to review


@pytest.mark.parametrize("ch", ["\u200b", "\u2060", "\ufeff", "\u00ad", "\u00a0", "\u3000", "\udcff", "\x00", "\x7f"])
def test_an_odd_character_in_a_rule_is_review_but_not_in_a_comment(ch):
    assert one(f"User-agent: ClaudeBot\nDisallow: /bl{ch}og/\n").reasons == ("robots_suspect_rule",)
    assert one(f"User-agent: ClaudeBot\nDisallow: /blog/ # note{ch}\n").blocked_paths == ("/blog/post-1",)


@pytest.mark.parametrize("rule", ["Disallow: /files/a%2Fb", "Disallow: /files/a%2fb", "Disallow: /files/%2A",
                                  "Disallow: /a%25", "Disallow: /a%3Fb", "Disallow: /a%20b"])
def test_a_reserved_percent_escape_in_a_rule_is_review(rule):
    assert one(f"User-agent: ClaudeBot\n{rule}\n", paths=("/files/a/b",)).reasons == ("robots_suspect_rule",)


def test_wave1_alone_splits_at_separators_and_cuts_long_rules():
    assert len(wave1.parse("User-agent: *\nDisallow: /blog/\u2028Allow: /\n").groups[0].rules) == 2
    assert len(wave1.parse("User-agent: *\nDisallow: /" + "x" * 2500 + "\n").groups[0].rules[0][1]) == wave1.MAX_RULE


def test_wave1_alone_keeps_reserved_escapes():
    """RFC 9309 2.2.2 keeps "%2F" and "%2A" encoded. Wave 1 decoded both until Dec 24 2026, so /files/a/b was blocked
    by either rule."""
    slash = wave1.parse("User-agent: *\nDisallow: /files/a%2Fb\n")
    assert slash.allowed("x", "/files/a/b") and not slash.allowed("x", "/files/a%2fb")
    star = wave1.parse("User-agent: *\nDisallow: /files/%2A\n")
    assert star.allowed("x", "/files/a/b") and not star.allowed("x", "/files/*")


def test_a_reserved_percent_escape_in_a_path_is_review_for_that_path_only():
    v = one("User-agent: ClaudeBot\nDisallow: /blog/\n", paths=("/files/a%2Fb", "/blog/post-1"))
    assert v.verdict == "blocked" and v.reasons == ("path_ambiguous_encoding", "robots_disallowed")
    v = one("User-agent: *\nDisallow: /admin/\n", paths=("/files/a%2Fb", "/"))
    assert v.verdict == "review" and v.reasons == ("path_ambiguous_encoding",)


def test_wildcard_and_length_bounds():
    assert one("User-agent: ClaudeBot\nDisallow: /*a*b\n", paths=("/xaxb",)).blocked_paths == ("/xaxb",)
    assert one("User-agent: ClaudeBot\nDisallow: /*a*b*c\n").reasons == ("robots_suspect_rule",)
    rule = "/" + "x" * (gate.MAX_RULE - 1)
    assert one(f"User-agent: ClaudeBot\nDisallow: {rule}\n", paths=(rule[:255],)).verdict == "reachable"
    assert one(f"User-agent: ClaudeBot\nDisallow: {rule}x\n").reasons == ("robots_suspect_rule",)


def filler(n):
    """``n`` bytes of comment lines, each at most 16,000 bytes (under the long-line limit)."""
    k, rest = divmod(n, 16_000)
    return ("#" * 15_999 + "\n") * k + ("#" * (rest - 1) + "\n" if rest else "")


def test_size_line_and_rule_limits_exactly_at_the_line():
    head = "User-agent: *\nDisallow: /admin/\n"
    pad = gate.MAX_BYTES - len(head)
    assert len(head + filler(pad)) == gate.MAX_BYTES
    assert one(head + filler(pad)).verdict == "reachable"
    assert one(head + filler(pad + 1)).reasons == ("robots_over_limits",)
    assert one(head + "#\n" * (gate.MAX_LINES - 2)).verdict == "reachable"
    assert one(head + "#\n" * (gate.MAX_LINES - 1)).reasons == ("robots_over_limits",)
    rules = "".join(f"Disallow: /z{i}\n" for i in range(gate.MAX_RULE_LINES - 1))
    assert one(head + rules).verdict == "reachable"
    assert one(head + rules + "Disallow: /last\n").reasons == ("robots_over_limits",)
    assert one("\u00e9" * (gate.MAX_BYTES // 2 + 1)).reasons == ("robots_over_limits",)      # counted in bytes


@pytest.mark.parametrize("agent, who", [
    ("Claude-Bot", {"ClaudeBot"}), ("Claude_Bot", {"ClaudeBot"}), ("OAISearchBot", {"OAI-SearchBot"}),
    ("GoogleExtended", {"Google-Extended"}), ("Bing-bot", {"Bingbot"}),
    ("ClaudeBot PerplexityBot", {"ClaudeBot", "PerplexityBot"}), ("Cl\u0430udeBot", {"ClaudeBot"}),
    ("Clau\u200bdeBot", {"ClaudeBot"}), ("Claude\udcffBot", {"ClaudeBot"}), ("\uff23laudeBot", {"ClaudeBot"}),
    ("B\u0456ngbot", {"Bingbot", "OAI-SearchBot", "PerplexityBot", "ClaudeBot"}),   # leading run "B": a part
    ("ClaudeBot/1.0 (+https://x.test/bot)", {"ClaudeBot"}),
])
def test_an_ambiguous_user_agent_line_is_review_for_the_crawler_it_may_mean(agent, who):
    out = run(cfg(f"User-agent: {agent}\nDisallow: /\n"))
    for name, v in out.items():
        assert (v.reasons == ("robots_ambiguous_user_agent",)) is (name in who), (name, v.reasons)


@pytest.mark.parametrize("agent", ["Some Other Bot", "/tools", "(fixture crawler)", "", "Googlebot-Image x"])
def test_a_malformed_user_agent_naming_none_of_ours_addresses_nobody(agent):
    text = f"User-agent: {agent}\nDisallow: /\n"
    assert {v.verdict for v in run(cfg(text)).values()} == {"reachable"}
    if agent == "/tools":
        assert not wave1.parse(text).allowed("ClaudeBot", "/")       # Wave 1 alone read "/tools" as "*"


@pytest.mark.parametrize("key", ["Dis\u200ballow", "Dis\u00adallow", "User agent", "\uff24isallow", "Allow\u00a0"])
def test_a_key_that_hides_a_directive_is_review_for_everyone(key):
    out = run(cfg(f"User-agent: ClaudeBot\n{key}: /\n"))
    assert {v.reasons for v in out.values()} == {("robots_suspect_rule",)}


def test_an_unknown_ordinary_record_is_ignored():
    assert one("User-agent: *\nCrawl-delay: 5\nNoindex: /\n").verdict == "reachable"   # misspelt keys: review


def worst_case():
    """AEGIS round 1's worst case: 4,096 two-star rules (about 240 KB) and 8 paths of 256 characters."""
    rules = "".join(f"Disallow: /*{'a' * 40}*b{i:04d}\n" for i in range(gate.MAX_RULE_LINES))
    paths = tuple("/" + "a" * 254 + str(i) for i in range(gate.MAX_PATHS))
    return "User-agent: *\n" + rules, paths


def test_matching_cost_is_linear_not_backtracking():
    """Wave 1's per-rule regex backtracks (35.8 s on this case in AEGIS round 1); the gate's octet matcher uses
    str.startswith / find / endswith only. CPU time, not wall-clock: the bound is generous (measured 0.25-0.32 s with
    round 8's two readings)."""
    text, paths = worst_case()
    assert 230_000 < len(text) <= gate.MAX_BYTES
    start = time.process_time()
    out = run(cfg(text, paths=paths))
    spent = time.process_time() - start
    assert out["ClaudeBot"].verdict == "reachable" and out["ClaudeBot"].reasons == ()
    assert spent < 10, spent


def test_the_matcher_never_uses_a_regex():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in ("matches", "_decide")):
        for node in ast.walk(fn):
            assert not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                        and node.value.id in ("re", "wave1", "robots_parser")), ast.dump(node)


# AEGIS round 1 High 1: Wave 1's unquote/quote turned a partial or invalid UTF-8 escape into U+FFFD
FALSE_ALLOWS = [("/%E2%82", "/%E2%82%AC"), ("/caf%C3", "/caf%C3%A9"), ("/%e2%82", "/%E2%82%AC"),
                ("/caf\u00e9", "/caf%C3%A9"), ("/%E2", "/%E2%82%AC"),
                ("/%C3", "/%C3%A9x"), ("/a%E2%82$", "/a%E2%82"), ("/*%82%AC", "/x%E2%82%AC"),
                ("/\u20ac", "/%E2%82%AC")]
FALSE_BLOCKS = [("/%FF", "/%FE"), ("/%E9", "/%E8"), ("/%C0%AF", "/%C0%AE")]


@pytest.mark.parametrize("rule, path", FALSE_ALLOWS)
def test_a_rule_that_is_an_octet_prefix_blocks(rule, path):
    out = run(cfg(f"User-agent: *\nDisallow: {rule}\n", paths=(path,)))
    assert {v.verdict for v in out.values()} == {"blocked"}
    assert {v.blocked_paths for v in out.values()} == {(path,)}


@pytest.mark.parametrize("rule, path", FALSE_BLOCKS)
def test_different_octets_never_match(rule, path):
    out = run(cfg(f"User-agent: *\nDisallow: {rule}\n", paths=(path,)))
    assert {v.verdict for v in out.values()} == {"reachable"}


def test_octets_keep_escapes_and_case_apart():
    assert gate.octets("/%7e%41") == "/~A"                     # unreserved escapes decoded
    assert gate.octets("/%2f") == gate.octets("/%2F") != "//"   # others kept, hex case ignored
    assert gate.octets("/\u00e9") == gate.octets("/%C3%A9") and gate.octets("/%") == gate.octets("/%25")
    assert not gate.matches(gate.compile_rule("/*2F"), gate.octets("/a%2F"))   # never inside an escape


def test_the_matcher_agrees_with_the_oracle_matcher_on_escape_heavy_rules():
    """Differential: the gate's find-based matcher against the pool oracle's dynamic-programming matcher (only its
    matcher is imported; certification never uses the oracle)."""
    _pool()
    from poolgen import ai_crawlers_oracle as oracle
    atoms = ["/", "a", "b", "~", "%7E", "%41", "%2F", "%2f", "%E2", "%82", "%ac", "%C3", "%A9", "%FF", "%25", "%",
             "\u00e9", "\u20ac", "-", "."]
    differences, compared = [], 0
    for seed in range(6):
        rnd = random.Random(seed)
        for _ in range(1500):
            rule = "/" + "".join(rnd.choice(atoms + ["*"] * 3) for _ in range(rnd.randint(0, 6)))
            if rnd.random() < 0.3:
                rule += "$"
            path = "/" + "".join(rnd.choice(atoms) for _ in range(rnd.randint(0, 8)))
            compared += 1
            if gate.matches(gate.compile_rule(rule), gate.octets(path)) != oracle.glob(rule, path):
                differences.append((rule, path))
    assert compared == 9000 and differences == [], differences[:5]


# AEGIS round 2: specificity is the most octets (RFC 9309 2.2.2), counted as UTF-8 octets of the pattern as written
# AEGIS rounds 2-4: the encoded reading of RFC 9309 2.2.2 ranks (unreserved escape 1, every other octet 3); when the
# decoded (round 3) or as-written (round 2) count would give another answer the path is review, never reachable
SPECIFICITY = [
    ("Disallow: /\u00e9\u00e9\nAllow: /%C3\n", "/%C3%A9%C3%A9", "blocked"),            # 13/7, 5/2, 5/4
    ("Disallow: /\u20ac\nAllow: /%E2%82\n", "/%E2%82%AC", "review"),                    # written 4/7
    ("Disallow: /a\u00e9\nAllow: /a%C3\n", "/a%C3%A9x", "review"),                      # written 4/5
    ("Disallow: /\u20ac\u20ac\nAllow: /%E2%82\n", "/%E2%82%AC%E2%82%AC", "review"),     # written 7/7 tie
    ("Disallow: /\u5546\u54c1/\u975e\u516c\u958b\nAllow: /%E5%95%86%E5%93%81/\n",
     "/%E5%95%86%E5%93%81/%E9%9D%9E%E5%85%AC%E9%96%8B/a", "review"),                     # written 17/20
    ("Disallow: /gr\u00f6\u00dfe/privat\nAllow: /gr%C3%B6%C3%9Fe/\n", "/gr%C3%B6%C3%9Fe/privat/x", "review"),
    ("Disallow: /abc/x\nAllow: /%61%62%63/\n", "/abc/x", "review"),                      # written 6/11
    ("Disallow: /%41\nAllow: /A\n", "/A", "review"),                                     # written 4/2
    ("Disallow: /A\nAllow: /%41\n", "/A", "reader_disagreement"),     # robots.cc: "/%41" never matches "/A"
    ("Disallow: /%E3%83%84\nAllow: /\u30c4\n", "/%E3%83%84", "review"),                 # written 10/4
    ("Disallow: /\u30c4\nAllow: /%E3%83%84\n", "/%E3%83%84", "reachable"),
    ("Disallow: /\u20ac\u20ac\nAllow: /%E2%82%AC%E2%82%AC\n", "/%E2%82%AC%E2%82%AC", "reachable"),
    ("Disallow: /%e2%82%ac\nAllow: /%E2%82%AC\n", "/%E2%82%AC", "reachable"),            # equal in every reading
    ("Disallow: /%61*$\nAllow: /a*$\n", "/ab", "review"),                                # written 6/4
    ("Disallow: /%C3%B1o/x\nAllow: /%C3%B1\n", "/%C3%B1o/x/y", "blocked"),               # every reading blocks
]


@pytest.mark.parametrize("rules, path, verdict", SPECIFICITY)
def test_specificity_ranks_encoded_and_disagreement_is_review(rules, path, verdict):
    out = run(cfg("User-agent: *\n" + rules, paths=(path,)))
    if verdict == "reader_disagreement":            # round 8: the readings agree, a robots.cc-style reader does not
        assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("reader_disagreement",))}
        return
    assert {v.verdict for v in out.values()} == {verdict}
    if verdict == "review":
        assert {v.reasons for v in out.values()} == {("specificity_ambiguous",)}


# inq4-c3 specificity4.py: the encoded reading blocks, the decoded one allows, so each is review (never reachable)
INQ4 = [("/\u5546\u54c1/", "/*/index.html", "/%E5%95%86%E5%93%81/index.html"),
        ("/gr\u00f6\u00dfe/", "/*/index.html", "/gr%C3%B6%C3%9Fe/index.html"),
        ("/caf\u00e9", "/*.html$", "/caf%C3%A9.html"), ("/\u00e9", "/*$", "/%C3%A9"),
        ("/%E5%95%86%E5%93%81/", "/*/index.html", "/%E5%95%86%E5%93%81/index.html"),
        ("/gr%C3%B6%C3%9Fe/", "/*/index.html", "/gr%C3%B6%C3%9Fe/index.html")]


@pytest.mark.parametrize("disallow, allow, path", INQ4)
def test_inq4_cases_are_never_reachable(disallow, allow, path):
    out = run(cfg(f"User-agent: *\nDisallow: {disallow}\nAllow: {allow}\n", paths=(path,)))
    assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("specificity_ambiguous",))}


def three_readings(rule):
    """The test's own counts: (encoded, decoded, as written)."""
    enc = dec = 0
    i = 0
    while i < len(rule):
        if rule[i] == "%" and len(rule) >= i + 3 and all(c in "0123456789abcdefABCDEF" for c in rule[i + 1:i + 3]):
            b = int(rule[i + 1:i + 3], 16)
            enc += 1 if chr(b) in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~" else 3
            dec += 1
            i += 3
            continue
        k = len(rule[i].encode("utf-8"))
        enc += 3 if rule[i] == "%" else 1 if k == 1 else 3 * k
        dec += k
        i += 1
    return enc, dec, len(rule.encode("utf-8"))


def test_never_reachable_when_any_reading_blocks():
    """Differential (round 4): over random raw / escaped rule pairs, whenever any of the three readings of 2.2.2
    makes the disallow win, the gate's answer is blocked or review, never reachable."""
    checked = 0
    for seed in range(5):
        rnd = random.Random(41000 + seed)
        for _ in range(800):
            text, path = mixed_spelling_case(rnd)
            d, a = (line.split(": ", 1)[1] for line in text.splitlines()[1:])
            p = gate.octets(path)
            if not (gate.matches(gate.compile_rule(d), p) and gate.matches(gate.compile_rule(a), p)):
                continue
            if d == "" or not any(x > y for x, y in zip(three_readings(d), three_readings(a))):
                continue
            checked += 1
            assert run(cfg(text, paths=(path,)))["ClaudeBot"].verdict != "reachable", (text, path)
    assert checked > 300


LENIENT_UA = ["User-agent: Google-Extended", "User-agent Google-Extended", "User agent: Google-Extended",
              "User-agents: Google-Extended"]
LENIENT_RULE = ["Disallow /", "Disallowed: /", "Disallow-all: /", "Disalow: /", "Dissallow: /", "Dissalow: /",
                "Diasllow: /", "Disallaw: /", "Disallow: /"]


@pytest.mark.parametrize("ua", LENIENT_UA)
@pytest.mark.parametrize("rule", LENIENT_RULE)
def test_google_lenient_directive_forms_are_never_reachable(ua, rule):
    """inq4-c3 key_lenient.out: 26 forms came out reachable; a lenient reader takes them as directives."""
    v = run(cfg(f"{ua}\n{rule}\n"))["Google-Extended"]
    if (ua, rule) == (LENIENT_UA[0], LENIENT_RULE[-1]):
        assert v.verdict == "blocked"
    else:
        assert v.verdict == "review" and "robots_suspect_rule" in v.reasons


@pytest.mark.parametrize("key", ["Crawl-delay", "Host", "Sitemap", "Request-rate", "Noindex", "Clean-param"])
def test_ordinary_other_records_stay_ignored(key):
    assert one(f"User-agent: *\n{key}: 5\nDisallow: /admin/\n").verdict == "reachable"


@pytest.mark.parametrize("agent", ["* all", "*\tall crawlers", "*\x0bcrawlers", "*bot", "*(any)", "*/1.0", "*/",
                                   "\u00a0*", "\u3000*", "\u200b*", "\ufeff*", "\u2028*", "\uff0a", "\u2217",
                                   "\u204e", "\u066d", "\ufe61", "\u2731", "*\u0301", "Claude*", "%2A", "%2a",
                                   "\\*", "'*'", '"*"', "*\u00a0all", "\u2051", "\u229b", "\ua673", "\u273b",
                                   "\u273d", "\u274b", "\u2736", "x\u20f0", "\U0001031f", "%252A", "%252a"])
def test_a_malformed_star_user_agent_is_review_for_everyone(agent):
    out = run(cfg(f"User-agent: {agent}\nDisallow: /\n"))
    assert all(v.verdict == "review" and "robots_ambiguous_user_agent" in v.reasons for v in out.values())


@pytest.mark.parametrize("agent", ["*", " *\t"])
def test_a_star_with_only_space_or_tab_around_it_is_the_global_group(agent):
    out = run(cfg(f"User-agent: {agent}\nDisallow: /\n"))
    assert {v.verdict for v in out.values()} == {"blocked"}


@pytest.mark.parametrize("agent", ["\x0b*", "\x0c*", "\x0b* \x0c"])
def test_vt_or_ff_around_a_star_sends_the_file_to_review(agent):
    """Round 3 read these as "*"; round 5 sends any line-separator character to review for every crawler."""
    out = run(cfg(f"User-agent: {agent}\nDisallow: /\n"))
    assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("line_separator",))}


# the reviewer's hand cases (inq3-c3 oracle_indep.out): the oracle now folds exactly as the gate does
HAND_AGENTS = {"\u0421laudeBot": "ClaudeBot", "\u0421laudeBot x": "ClaudeBot", "Bing\u0432ot": "Bingbot",
               "\u0412ingbot x": "Bingbot", "Perplexity\u0412ot x": "PerplexityBot", "Cl\u00e1udeBot": "ClaudeBot",
               "ClaudeBot\u00e9": "ClaudeBot", "Cla\u0456udeBot": "ClaudeBot"}   # leading run "Cla": a part


@pytest.mark.parametrize("agent, who", list(HAND_AGENTS.items()))
def test_hand_cases_gate_and_oracle_fold_alike(agent, who):
    _pool()
    from poolgen import ai_crawlers_oracle as oracle
    c = cfg(f"User-agent: {agent}\nDisallow: /\n")
    out = run(c)
    assert {n for n, v in out.items() if v.verdict == "review"} == ({who} if who else set())
    o = dict(copy.deepcopy(c), robots={"status": 200, "redirects": 0, "body_b64_lines": [
        base64.b64encode(c["robots"]["text"].encode("utf-8")).decode()]})
    assert {n: v["verdict"] for n, v in oracle.derive(o).items()} == {n: v.verdict for n, v in out.items()}


@pytest.mark.parametrize("ch", ["\u3164", "\u2800", "\u115f", "\u034f", "\ufe0f"])
def test_blank_rendering_characters_in_a_rule_are_review(ch):
    assert one(f"User-agent: ClaudeBot\nDisallow: /bl{ch}og/\n").reasons == ("robots_suspect_rule",)


KEY_ATOMS = ["User-agent: ", "Disallow: ", "Allow: ", "\n", "\r\n", "*", "* all", "$", "/", "a", "%C3", "%A9",
             "\u00e9", "%2F", "%7E", "ClaudeBot", "Claude-Bot", "Bingbot", "Google-Extended", "#c", " ", "\t",
             "\u3164", "\u2800", "\u200b", "\u00ad", "\u2028", "\x85", "\x0b", "Crawl-delay: 1", "Dis\u00adallow: ",
             "Cl\u0430udeBot", "\udcff", ":", "\ufeff", "Disalowed", "Dissallowing ", "Disallaw-", "User_agent: ",
             "useragent: ", "Disa", "Allo", "Usera", "\u00a0", "\u3000", "=", "\uff1a", "Disallow ", "Dixallow",
             "Sitemap: ", "Host: ", "Noindex: ", "ed", "ing", "_all", "-ai", "Below", "Flow"]


def _gate_and_oracle(text, paths, want):
    _pool()
    from poolgen import ai_crawlers_oracle as oracle
    c = cfg(text, paths=paths, ClaudeBot={"want": want})
    got = {v.crawler: v for v in gate.evaluate(c).verdicts}
    body = base64.b64encode(text.encode("utf-8", "surrogateescape")).decode()
    o = dict(copy.deepcopy(c), robots={"status": 200, "redirects": 0, "body_b64_lines": [body]})
    return got, oracle.derive(o)


def test_the_gate_is_never_reachable_where_the_oracle_is_not():
    """Round 6-7 property: the oracle's key rule is narrower and written separately (the gate is at least as broad),
    so the two need not agree; but on
    fuzzed robots files heavy in key, typo, invisible, separator and escape forms, the gate never says reachable /
    ok for a crawler the oracle reviews or blocks."""
    breaches, n, oracle_review = [], 0, 0
    for seed in range(4):
        rnd = random.Random(6000 + seed)
        for _ in range(800):
            text = "".join(rnd.choice(KEY_ATOMS) for _ in range(rnd.randint(1, 40)))
            got, want = _gate_and_oracle(text, tuple(rnd.sample(["/", "/a", "/%C3%A9", "/a/b", "/x"], 2)),
                                         rnd.choice(["allow", "block"]))
            for name, v in got.items():
                n += 1
                oracle_review += want[name]["verdict"] != "reachable"
                if want[name]["verdict"] != "reachable" and v.verdict == "reachable":
                    breaches.append((text, name))
    assert n == 16000 and oracle_review > 2000 and breaches == [], breaches[:3]


MIXED = [("\u00e9", "%C3%A9"), ("\u20ac", "%E2%82%AC"), ("\u30c4", "%E3%83%84"), ("a", "%61"), ("A", "%41"),
         ("~", "%7E"), ("\u5546", "%E5%95%86"), ("b", "%62"), ("/", "/")]


def mixed_spelling_case(rnd):
    """Two rules and a path over the same octets, each atom spelled raw or escaped at random; rules may be cut
    partway through an escaped atom, carry a "*" or end with "$"."""
    atoms = [rnd.choice(MIXED) for _ in range(rnd.randint(1, 6))]
    path = "/" + "".join(esc for _raw, esc in atoms)
    def rule():
        k = rnd.randint(0, len(atoms))
        text = "/" + "".join(rnd.choice(pair) for pair in atoms[:k])
        if rnd.random() < 0.2 and atoms[k:]:
            text += atoms[k][1][:3]                        # stops partway through a multi-byte escape
        if rnd.random() < 0.2:
            text = text[:1] + "*" + text[1:]
        return text + ("$" if rnd.random() < 0.15 else "")
    return f"User-agent: *\nDisallow: {rule()}\nAllow: {rule()}\n", path


def test_gate_and_oracle_agree_on_mixed_spelling_rules():
    """AEGIS round 3: a fresh end-to-end differential over random raw / escaped rule pairs (specificity and match)."""
    _pool()
    from poolgen import ai_crawlers_oracle as oracle
    diffs, verdicts = [], set()
    for seed in range(5):
        rnd = random.Random(31000 + seed)
        for _ in range(800):
            text, path = mixed_spelling_case(rnd)
            c = cfg(text, paths=(path,))
            got = {n: (v.verdict, v.reasons, v.blocked_paths) for n, v in run(c).items()}
            o = dict(copy.deepcopy(c), robots={"status": 200, "redirects": 0, "body_b64_lines": [
                base64.b64encode(text.encode("utf-8")).decode()]})
            want = {n: (v["verdict"], tuple(v["reasons"]), tuple(v["blocked_paths"]))
                    for n, v in oracle.derive(o).items()}
            verdicts.add(got["ClaudeBot"][0])
            if got != want:
                diffs.append((text, path))
    assert diffs == [], diffs[:3]
    assert {"blocked", "reachable"} <= verdicts


# AEGIS round 5 High: a misspelt key with whitespace (or "=" or a look-alike colon) where the colon should be
TYPO_KEYS = ["Disalow", "Dissallow", "Dissalow", "Diasllow", "Disallaw", "Disallowed", "Disallw"]


@pytest.mark.parametrize("key", TYPO_KEYS)
@pytest.mark.parametrize("sep", [" ", "\t"])
def test_a_misspelt_key_without_a_colon_is_review(key, sep):
    out = run(cfg(f"User-agent: *\n{key}{sep}/private\n", paths=("/private/a",)))
    assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("robots_suspect_rule",))}


@pytest.mark.parametrize("sep", ["=", "\uff1a", "\ufe55", "\u2236", "\u0589", "\ua789", "\uff1a ", " = "])
def test_equals_or_a_look_alike_colon_stands_for_the_colon(sep):
    out = run(cfg(f"User-agent: *\nDisallow{sep}/private\n", paths=("/private/a",)))
    assert {v.verdict for v in out.values()} == {"review"}


LINESEP = ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
LINESEP_HOSTS = ["# note{}Disallow: /private", "Sitemap: https://e.test/s.xml{}Disallow: /private",
                 "Crawl-delay{}Disallow: /private", "xyz{}Disallow: /private"]


@pytest.mark.parametrize("sep", LINESEP)
@pytest.mark.parametrize("host", LINESEP_HOSTS)
def test_a_line_separator_anywhere_is_review_for_every_crawler(sep, host):
    """inq5-c3 linesep5.py (its 6 separators x 2 hosts, 60 verdicts) and more: a splitlines reader sees a
    directive after the separator; the gate sends the file to review."""
    text = "User-agent: *\n" + host.format(sep) + "\n"
    out = run(cfg(text, paths=("/private/a",)))
    assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("line_separator",))}
    assert not wave1.parse(text).allowed("ClaudeBot", "/private/a")       # what a splitlines reader decides


def test_line_separators_are_the_eight_splitlines_breaks_beside_cr_and_lf():
    assert gate.LINE_SEPARATORS == {ch for ch in map(chr, range(0x3000)) if len(("a" + ch + "a").splitlines()) == 2} \
        - {"\n", "\r"}


# AEGIS round 5: with want=block, an ambiguous path must not hide behind another blocked path
def ambiguous_and_blocked(want, edge=None):
    text = "User-agent: *\nAllow: /%C3\nDisallow: /*x*\nDisallow: /y\n"
    return run(cfg(text, paths=("/%C3x", "/y"), ClaudeBot={"want": want, "edge": edge or []}))["ClaudeBot"]


def test_want_block_with_an_ambiguous_path_is_review_not_ok():
    v = ambiguous_and_blocked("block")
    assert (v.verdict, v.finding) == ("review", "person_checks")
    assert v.reasons == ("robots_disallowed", "specificity_ambiguous") and v.blocked_paths == ("/y",)


def test_want_allow_with_an_ambiguous_path_and_a_blocked_one_stays_blocked():
    v = ambiguous_and_blocked("allow")
    assert (v.verdict, v.finding) == ("blocked", "blocked_but_wanted")


def test_a_whole_site_block_covers_the_ambiguous_path():
    v = run(cfg("User-agent: *\nAllow: /%C3\nDisallow: /*x*\n", paths=("/%C3x",),
                ClaudeBot={"want": "block", "edge": waf(), "probe": dict(OK, status=403)}))["ClaudeBot"]
    assert (v.verdict, v.finding) == ("blocked", "ok")


def test_want_block_with_an_ambiguously_encoded_path_is_review():
    v = run(cfg("User-agent: *\nDisallow: /y\n", paths=("/a%2Fb", "/y"), ClaudeBot={"want": "block"}))["ClaudeBot"]
    assert (v.verdict, v.finding) == ("review", "person_checks")


# AEGIS round 5 info: "allow" now one edit; the reviewer's 33 ordinary records, re-measured
ORDINARY_33 = ["Crawl-delay: 5", "Host: example.com", "Sitemap: https://e.test/s.xml", "Request-rate: 1/5",
               "Noindex: /x", "Clean-param: ref /", "Visit-time: 0600-0845", "Content-Signal: search=yes, ai-train=no",
               "Content-Usage: train-ai=n", "Allowed-Origins: *", "All: x", "Alloy: x", "Below: x", "Flow: x",
               "Disclaimer: x", "Useragent-note: x", "Agent: x", "Policy: x", "Comment: x", "Nofollow: /x",
               "Noarchive: /x", "Allow-AI: no", "Disallow-AI-training: /", "Cache-delay: 1", "Default: x", "Hallo: x",
               "Slow: x", "Ally: x", "Alias: x", "Low: x", "Aallow: x", "Disallows-list: x", "Preferred-host: x"]
STILL_REVIEW = {"Allowed-Origins: *", "Useragent-note: x", "Allow-AI: no", "Disallow-AI-training: /",
                "Disallows-list: x", "Alloy: x", "Aallow: x",      # prefix forms, and one edit from "allow"
                "Disclaimer: x"}       # round 6: "discl" is one edit from "disal", disallow's first five letters


@pytest.mark.parametrize("record", ORDINARY_33)
def test_ordinary_records_and_the_remaining_over_blocks(record):
    v = one("User-agent: *\nAllow: /\n" + record + "\n")
    assert (v.verdict == "review") is (record in STILL_REVIEW), (record, v.reasons)


# AEGIS round 6 High 1: Google's typo stems with a suffix (googlekeys6.py, 106 forms)
GOOGLE_TYPOS = ("dissallow", "dissalow", "disalow", "diasllow", "disallaw")
GOOGLE_SUFFIXES = ["ed", "ing", "s-list", "-all", "_all", "-ai", "ment", "ance", "ed-paths", "x2"]
GOOGLE_FORMS = [t[0].upper() + t[1:] + suf + sep + "/private" for t in GOOGLE_TYPOS for suf in GOOGLE_SUFFIXES
                for sep in (": ", " ")] + ["Dissallowed: /private", "Disalowed: /private", "DISALOWED: /private",
                                           "Diasllowing /private", "Disallaw-AI /private", "Dissalowance: /private"]


def test_the_google_form_list_has_106_entries():
    assert len(GOOGLE_FORMS) == 106


@pytest.mark.parametrize("line", GOOGLE_FORMS)
def test_google_typo_stems_with_a_suffix_are_review(line):
    out = run(cfg(f"User-agent: *\n{line}\n", paths=("/private/a",)))
    assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("robots_suspect_rule",))}


# AEGIS round 6 High 2: only the exact key user-agent starts a group (underscore6.py, 20 verdicts)
@pytest.mark.parametrize("key", ["User_agent", "user_agent", "USER_AGENT", "User_Agent", "useragent", "UserAgent",
                                 "User-agent_", "User--agent"])
def test_a_near_user_agent_key_is_review_for_every_crawler(key):
    for name in gate.CRAWLERS:
        out = run(cfg(f"User-agent: *\nDisallow: /\n\n{key}: {name}\nAllow: /public\n", paths=("/private/a",)))
        assert {(v.verdict, v.reasons) for v in out.values()} == {("review", ("robots_suspect_rule",))}, name


@pytest.mark.parametrize("key", ["Dis_allow", "Disallow_", "_Disallow", "Al_low", "Allow_"])
def test_underscores_in_any_directive_key_are_review(key):
    assert one(f"User-agent: *\n{key}: /x\n", paths=("/x",)).verdict == "review"


@pytest.mark.parametrize("key", ["User-agent", "USER-AGENT", "user-AGENT"])
def test_the_exact_user_agent_key_in_any_case_still_starts_a_group(key):
    assert one(f"{key}: ClaudeBot\nDisallow: /blog/\n").blocked_paths == ("/blog/post-1",)


# AEGIS round 6 review: a colon-less line cuts at any Unicode whitespace (keyattack6.out)
@pytest.mark.parametrize("ws", ["\u00a0", "\u3000", "\u2002", "\u1680", "\u2009", "\u202f", "\u205f"])
def test_unicode_whitespace_for_a_colon_is_review(ws):
    out = run(cfg(f"User-agent: *\nDisallow{ws}/private\n", paths=("/private/a",)))
    assert {v.verdict for v in out.values()} == {"review"}


@pytest.mark.parametrize("line", ["Disallow\r/private", "Disallow", "Disalow0 /private", "DISALLAW_ALL: /private",
                                  "Disalowed /private", "Diasllowing: /private", "Disallow\ufe13/private",
                                  "Disallow\u02d0/private", "Disallow\ua4fd/private", "Disallow\u0703/private",
                                  "Disallow\u05c3/private", "Disallow\u2982/private", "Disallow\ufe30/private"])
def test_keyattack6_silent_forms_are_review(line):
    out = run(cfg(f"User-agent: *\n{line}\n", paths=("/private/a",)))
    assert {v.verdict for v in out.values()} == {"review"}


@pytest.mark.parametrize("key", ["Disa", "Allox", "Usera", "Dixalow-all", "Disallowx", "Dsallow"])
def test_prefix_and_first_letters_rules(key):
    assert one(f"User-agent: *\nAllow: /\n{key}: /x\n").verdict == "review"


# AEGIS round 7 (urllib.robotparser is out of the reader set; these two are real ambiguities between RFC and Google)
@pytest.mark.parametrize("text, name", [
    ("User-agent: *\nDisallow: /\n\nUser-agent: ClaudeBot/1.0\nAllow: /\n", "ClaudeBot"),
    ("User-agent: *\nDisallow: /\n\nUser-agent: PerplexityBot/2\nAllow: /\n", "PerplexityBot")])
def test_a_versioned_token_is_review_for_its_crawler(text, name):
    out = run(cfg(text, paths=("/page",)))
    assert (out[name].verdict, out[name].reasons) == ("review", ("robots_ambiguous_user_agent",))
    assert all(v.verdict == "blocked" for n, v in out.items() if n != name)


@pytest.mark.parametrize("text, who", [
    ("User-agent: *\nAllow: /\n\nUser-agent: Claude\nDisallow: /\n", {"ClaudeBot"}),
    ("User-agent: SearchBot\nDisallow: /\n", {"OAI-SearchBot"}),
    ("User-agent: bot\nDisallow: /\n", {"OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot"}),
    ("User-agent: Bot\nDisallow: /\n", {"OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot"}),
    ("User-agent: Perplexity\nDisallow: /\n", {"PerplexityBot"}),
    ("User-agent: Bing\nDisallow: /\n", {"Bingbot"}),
    ("User-agent: OAI\nDisallow: /\n", {"OAI-SearchBot"}),
    ("User-agent: Search\nDisallow: /\n", {"OAI-SearchBot"}),
    ("User-agent: Google\nDisallow: /\n", {"Google-Extended"}),
    ("User-agent: Extended\nDisallow: /\n", {"Google-Extended"}),
    ("User-agent: e\nDisallow: /\n", {"OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot"}),
    ("User-agent: Claude/1.0\nDisallow: /\n", {"ClaudeBot"})])
def test_a_partial_token_is_review_for_the_crawler_it_is_part_of(text, who):
    out = run(cfg(text, paths=("/page",)))
    assert {n for n, v in out.items() if v.reasons == ("robots_ambiguous_user_agent",)} == who
    assert all(v.verdict == "reachable" for n, v in out.items() if n not in who)


def test_a_partial_token_is_not_review_when_the_crawler_has_its_own_group():
    out = run(cfg("User-agent: Claude\nDisallow: /\n\nUser-agent: ClaudeBot\nAllow: /\n", paths=("/page",)))
    assert out["ClaudeBot"].verdict == "reachable"


def test_googlebot_is_not_a_part_of_google_extended():
    assert run(cfg("User-agent: Googlebot\nDisallow: /\n"))["Google-Extended"].verdict == "reachable"


def test_every_key_the_oracle_reviews_the_gate_reviews():
    """Round 7 (oracle_broader7): the oracle's key rule is a strict subset of the gate's, measured. Every key the
    oracle sends to review must also be review in the gate; for key forms the oracle can only catch gate misses
    inside its own narrower rule (disclosed in ADR 0017)."""
    _pool()
    from poolgen import ai_crawlers_oracle as oracle
    rnd = random.Random(70707)
    pieces = ["dis", "allow", "user", "agent", "a", "l", "o", "w", "s", "-", "_", " ", "d", "i", "u", "e", "r",
              "g", "n", "t", "x", "\u00e9", "\u0430", "\u00ad", "Disa", "Allo", "Usera", "ed", "ing"]
    oracle_review, gate_only = 0, 0
    for _ in range(6000):
        key = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 5))).strip() or "x"
        if ":" in key or "#" in key:
            continue
        text = f"User-agent: *\nAllow: /\n{key}: /x\n"
        got, want = _gate_and_oracle(text, ("/x",), "allow")
        o = "robots_suspect_rule" in want["ClaudeBot"]["reasons"]
        g = "robots_suspect_rule" in got["ClaudeBot"].reasons
        oracle_review += o
        gate_only += g and not o
        assert g or not o, key
    assert oracle_review > 500 and gate_only > 0


# AEGIS round 8: a robots.cc-style reading (robotscc8.py, all 11 cases) and the long-line limit
PAD = " " * 20000
ROBOTSCC8 = [
    ("User-agent: ClaudeBot\nDisallow: /\nAllow: /%61\n", "/a", "allow", "reader_disagreement"),
    ("User-agent: ClaudeBot\nDisallow: /\nAllow: /a\n", "/%61", "allow", "reader_disagreement"),
    ("User-agent: ClaudeBot\nDisallow: /\nAllow: /%c3%a9\n", "/%c3%a9", "allow", "reader_disagreement"),
    ("User-agent: ClaudeBot\nDisallow: /%61\n", "/a", "block", "reader_disagreement"),
    ("User-agent: ClaudeBot\nDisallow: /~\n", "/%7e", "block", "reader_disagreement"),
    ("User-agent: ClaudeBot\nAllow: /shop/index.html\nDisallow: /shop/\n", "/shop/", "block", "reader_disagreement"),
    ("User-agent: ClaudeBot\nDisallow: /\nAllow:" + PAD + "/blog\n", "/blog", "allow", "long_line"),
    ("User-agent: ClaudeBot\nDisallow:" + PAD + "/private\n", "/private", "block", "long_line"),
    ("User-agent:" + PAD + "ClaudeBot\nAllow: /\n\nUser-agent: *\nDisallow: /\n", "/blog", "allow", "long_line"),
    ("User-agent: ClaudeBot\nDisallow: /%61\u00e9\nAllow: /*xxxxxxx\n", "/%61%C3%A9xxxxxxx", "allow",
     "reader_disagreement"),
    ("User-agent: ClaudeBot\nAllow: /%61\u00e9\nDisallow: /*xxxxxxx\n", "/%61%C3%A9xxxxxxx", "block",
     "reader_disagreement"),
]


@pytest.mark.parametrize("text, path, want, reason", ROBOTSCC8)
def test_robotscc8_cases_are_review_never_reachable_or_ok(text, path, want, reason):
    v = run(cfg(text, paths=(path,), ClaudeBot={"want": want}))["ClaudeBot"]
    assert (v.verdict, v.finding, v.reasons) == ("review", "person_checks", (reason,))


@pytest.mark.parametrize("rules, path, blocked", [
    (["Disallow: /", "Allow: /%61"], "/a", True), (["Disallow: /", "Allow: /a"], "/%61", True),
    (["Disallow: /", "Allow: /%c3%a9"], "/%c3%a9", True), (["Disallow: /", "Allow: /%C3%A9"], "/%C3%A9", False),
    (["Disallow: /", "Allow: /\u00e9"], "/%C3%A9", False), (["Allow: /x/index.html", "Disallow: /x/"], "/x/", False),
    (["Allow: /x/index.htm", "Disallow: /x/"], "/x/", False), (["Allow: /x/index.html", "Disallow: /x/"], "/x/a", True),
    (["Disallow: /%61\u00e9", "Allow: /*xxxxxxx"], "/%61%C3%A9xxxxxxx", True), (["Disallow: /*.pdf$"], "/a.pdf", True),
    (["Disallow:"], "/a", False)])
def test_the_robots_cc_reading_on_its_own(rules, path, blocked):
    assert gate.rcc_blocked([(r.startswith("Allow"), r.split(":", 1)[1].strip()) for r in rules], path) is blocked


# AEGIS round 9: robots.cc derives "<dir>/$" from an allow whose text from its last "/" STARTS WITH "/index.htm"
# (rcc9_index.py, 11 allows x 5 crawlers), and only the literal path /robots.txt is exempt (rcc9_robotstxt.py)
RCC9_INDEX = [("/shop/index.html$", True), ("/shop/index.html?", True), ("/shop/index.htm*", True),
              ("/shop/index.html*", True), ("/shop/index.htmlx", True), ("/shop/index.html5", True),
              ("/shop/index.htm$", True), ("/shop/index.html?lang=en", True), ("/shop/index.html.gz", True),
              ("/*/index.html$", False),       # derived "/*/$" (4) loses to "/shop/" (6): robots.cc blocks too
              ("/shop/index.html", True)]


def _one_crawler(crawler, text, path, want):
    e = {"want": want} if crawler in gate.POLICY_ONLY else {"want": want, "probe": copy.deepcopy(OK), "edge": []}
    return run(cfg(text, paths=(path,), crawlers={crawler: e}))[crawler]


@pytest.mark.parametrize("crawler", gate.CRAWLERS)
@pytest.mark.parametrize("allow, robots_cc_allows", RCC9_INDEX)
def test_rcc9_index_rule_is_starts_with_and_never_a_false_ok(crawler, allow, robots_cc_allows):
    text = f"User-agent: {crawler}\nDisallow: /shop/\nAllow: {allow}\n"
    assert gate.rcc_blocked([(False, "/shop/"), (True, allow)], "/shop/") is not robots_cc_allows
    v = _one_crawler(crawler, text, "/shop/", "block")
    if robots_cc_allows:
        assert (v.verdict, v.finding, v.reasons) == ("review", "person_checks", ("reader_disagreement",))
    else:
        assert (v.verdict, v.finding, v.reasons) == ("blocked", "ok", ("robots_disallowed",))


@pytest.mark.parametrize("allow, path, blocked", [
    ("/x/index.htmlfoo", "/x/", False), ("/x/index.htm/a", "/x/", True),     # "/a" is the last segment
    ("/x/index.html$", "/x/a", True), ("/x/Index.html", "/x/", True), ("/x/index.ht", "/x/", True),
    ("/index.html", "/", False), ("/x/index.html?", "/x/?", True)])
def test_the_index_rule_edges(allow, path, blocked):
    assert gate.rcc_blocked([(False, "/x/" if path != "/" else "/"), (True, allow)], path) is blocked


RCC9_ROBOTSTXT = ["/%72obots.txt", "/robots%2Etxt", "/%72%6F%62%6F%74%73%2E%74%78%74", "/robots.tx%74", "/robots.txt"]


@pytest.mark.parametrize("crawler", gate.CRAWLERS)
@pytest.mark.parametrize("path", RCC9_ROBOTSTXT)
def test_rcc9_only_the_literal_robots_txt_is_exempt(crawler, path):
    v = _one_crawler(crawler, f"User-agent: {crawler}\nDisallow: /\n", path, "allow")
    if path == "/robots.txt":
        assert (v.verdict, v.finding) == ("reachable", "ok")
    else:
        assert (v.verdict, v.finding, v.reasons) == ("blocked", "blocked_but_wanted", ("robots_disallowed",))


@pytest.mark.parametrize("path", RCC9_ROBOTSTXT[:4])
def test_a_spelling_of_robots_txt_goes_through_the_disagreement_guard(path):
    v = _one_crawler("ClaudeBot", "User-agent: ClaudeBot\nDisallow: /robots.txt\n", path, "allow")
    assert (v.verdict, v.finding, v.reasons) == ("review", "person_checks", ("reader_disagreement",))


# AEGIS round 10: the index rule applies to allows only. Each case is blocked by the RFC reading ("/%73hop/" decodes
# to "/shop/" and outranks "/shop") and allowed by robots.cc (which does not decode and has no rule deriving "/shop/$"
# from a disallow), so it is review; a gate that also derived "<dir>/$" from a disallow would say blocked / ok.
RCC10_DISALLOW_INDEX = [
    ("Allow: /shop", "Disallow: /%73hop/", "Disallow: /shop/index.html"),
    ("Allow: /shop", "Disallow: /%73hop/", "Disallow: /shop/index.htm?x"),
    ("Allow: /s", "Disallow: /%73hop/", "Disallow: /*/index.html"),
]


@pytest.mark.parametrize("crawler", gate.CRAWLERS)
@pytest.mark.parametrize("rules", RCC10_DISALLOW_INDEX)
def test_rcc10_a_disallow_ending_in_index_html_derives_nothing(crawler, rules):
    assert gate.rcc_blocked([(r.startswith("Allow"), r.split(":", 1)[1].strip()) for r in rules], "/shop/") is False
    v = _one_crawler(crawler, f"User-agent: {crawler}\n" + "\n".join(rules) + "\n", "/shop/", "block")
    assert (v.verdict, v.finding, v.reasons) == ("review", "person_checks", ("reader_disagreement",))


def test_a_path_where_the_readings_disagree_is_never_ok_with_want_block():
    v = run(cfg("User-agent: *\nAllow: /shop/index.html\nDisallow: /shop/\nDisallow: /y\n", paths=("/shop/", "/y"),
                ClaudeBot={"want": "block"}))["ClaudeBot"]
    assert (v.verdict, v.finding) == ("review", "person_checks") and v.blocked_paths == ("/y",)


def test_the_long_line_limit_is_exactly_16663_bytes():
    ok = "User-agent: *\nDisallow: /x\n#" + "a" * (gate.MAX_LINE_BYTES - 1) + "\n"
    over = "User-agent: *\nDisallow: /x\n#" + "a" * gate.MAX_LINE_BYTES + "\n"
    assert one(ok, paths=("/x",)).verdict == "blocked"
    assert {v.reasons for v in run(cfg(over, paths=("/x",))).values()} == {("long_line",)}
    multibyte = "User-agent: *\nDisallow: /x\n#" + "\u00e9" * (gate.MAX_LINE_BYTES // 2) + "\n"   # 16,663 bytes
    assert one(multibyte, paths=("/x",)).verdict == "blocked"
    assert one(multibyte.replace("#", "#a"), paths=("/x",)).reasons == ("long_line",)


TOKEN8 = ["CLAUDEBOT", "claudebot", "cLaUdEbOt", "ClaudeBot2", "Claude3", "Claude-3", "Claude 3", "Claude.ai",
          "Bingbot2",
          "OAI-SearchBot1", "Claude-Bot", "-ClaudeBot", "ClaudeBot-", "Perplexity-Bot", "OAI-Search-Bot",
          "Google-Extended-", "Claude", "Bot", "bot", "SearchBot", "Search", "*/1.0", "*/", "* /1.0", "*1", "Googlebot",
          "Google", "Google-Extended/2", "GoogleExtended", "Googlebot-Extended", "msnbot", "BingPreview", "bing",
          "Bingbot/2.0", "GPTBot", "ChatGPT-User", "OAI", "OAI-SearchBot/1.3", "Perplexity-User", "Perplexity",
          "PerplexityBot/1.0", "ClaudeBot/1.0", "Claude-User", "Claude-SearchBot", "anthropic-ai", "Bing-bot",
          "BINGBOT/",
          "Bot/1.0", "Claude/1.0", "Claude1", "bot2", "Claude_", "laude"]


def _ruling_says_review(value, name):
    """The lead ruling, read independently: own token + "/version", or a token (the strict one, or Google's leading
    [A-Za-z_-] run) whose letters are a proper part of the crawler's, when the crawler has no exact group."""
    nl = re.sub(r"[^a-z]", "", name.lower())
    for tok in {value if re.fullmatch(r"[A-Za-z_-]+(/[!-~]*)?", value) else None,
                re.match(r"[A-Za-z_-]*", value).group(0)}:
        if not tok:
            continue
        t = tok.split("/")[0]
        if t.lower() == name.lower() and value.startswith(t + "/"):
            return True
        tl = re.sub(r"[^a-z]", "", t.lower())
        if tl and tl != nl and tl in nl:
            return True
    return False


@pytest.mark.parametrize("value", TOKEN8)
@pytest.mark.parametrize("star", ["Allow: /", "Disallow: /"])
def test_token8_values_follow_the_ruling(value, star):
    """tokens8.py: 72 ruling misses before round 8 (malformed values Google reads as a partial token)."""
    out = run(cfg(f"User-agent: {value}\nDisallow: /\n\nUser-agent: *\n{star}\n", paths=("/p",)))
    for name, v in out.items():
        if _ruling_says_review(value, name):
            assert v.verdict == "review", (value, name, v.reasons)


def test_google_extended_note_when_googlebot_is_blocked():
    v = run(cfg("User-agent: Googlebot\nDisallow: /blog/\n", paths=("/", "/blog/post-1")))["Google-Extended"]
    assert v.verdict == "reachable" and v.reasons == () and len(v.notes) == 1 and "/blog/post-1" in v.notes[0]
    assert run(cfg())["Google-Extended"].notes == ()
    blocked = run(cfg("User-agent: Googlebot\nDisallow: /\n\nUser-agent: Google-Extended\nDisallow: /\n"))
    assert blocked["Google-Extended"].verdict == "blocked" and blocked["Google-Extended"].notes == ()


# ---------------------------------------------------------------- HTTP and edge
def waf(action="block", layer="waf"):
    return [{"layer": layer, "rule_id": f"{layer}-7", "action": action}]


@pytest.mark.parametrize("edge, probe, reasons, verdict", [
    (waf(), {"status": 403}, ("waf_blocks",), "blocked"),
    (waf("block", "cdn"), {"status": 403}, ("cdn_blocks",), "blocked"),
    (waf("managed_challenge", "bot_fight"), {"status": 403, "headers": {"cf-mitigated": "challenge"}},
     ("bot_fight_blocks",), "blocked"),
    (waf("js_challenge", "bot_fight"), {"status": 200, "headers": {"CF-Mitigated": " Challenge "}},
     ("bot_fight_blocks",), "blocked"),
    (waf("skip", "bot_fight"), {}, (), "reachable"),                                 # verified bots exempt
    (waf("log") + waf("allow", "cdn"), {}, (), "reachable"),
    ([], {"status": 401}, ("probe_denied",), "blocked"),
    ([], {"status": 200, "headers": {"cf-mitigated": "challenge"}}, ("probe_denied",), "blocked"),
    ([], {"identity": "spoofed", "status": 403}, ("spoofed_probe_denied",), "review"),
    (waf(), {"status": 200}, ("probe_conflict",), "review"),
    (waf(), {"status": 503}, ("probe_inconclusive",), "review"),
    ([], {"status": 404}, ("probe_inconclusive",), "review"),
    ([], {"status": 429}, ("probe_inconclusive",), "review"),
    ([], {"status": 302}, ("probe_inconclusive",), "review"),
    ([], {"status": 403, "headers": {"cf-mitigated": "block"}}, ("probe_inconclusive",), "review"),
    (waf() + waf("challenge", "bot_fight"), {"status": 403}, ("bot_fight_blocks", "waf_blocks"), "blocked"),
])
def test_http_and_edge_rules(edge, probe, reasons, verdict):
    p = dict(OK, **probe)
    v = run(cfg(ClaudeBot={"edge": edge, "probe": p}))["ClaudeBot"]
    assert (v.reasons, v.verdict) == (reasons, verdict)
    assert run(cfg(ClaudeBot={"edge": edge, "probe": p}))["Bingbot"].verdict == "reachable"


def test_missing_dependencies_are_review():
    assert run(cfg(ClaudeBot={"probe": None}))["ClaudeBot"].reasons == ("probe_not_fetched",)
    assert run(cfg(ClaudeBot={"edge": None}))["ClaudeBot"].reasons == ("edge_not_reported",)
    assert run(cfg(ClaudeBot={"edge": None, "probe": None}))["ClaudeBot"].reasons == \
        ("edge_not_reported", "probe_not_fetched")
    c = cfg()
    c["baseline"] = None
    out = run(c)
    assert all(out[n].reasons == ("baseline_not_fetched",) for n in HTTP)
    assert out["Google-Extended"].verdict == "reachable"


@pytest.mark.parametrize("status", [403, 500, 503, 301])
def test_a_site_down_for_everyone_is_not_a_crawler_block(status):
    out = run(cfg(baseline={"status": status, "headers": {}}, ClaudeBot={"edge": waf(), "probe": dict(OK, status=403)}))
    assert all(out[n].reasons == ("baseline_not_ok",) and out[n].verdict == "review" for n in HTTP)


def test_robots_block_wins_over_an_http_review_and_reasons_add_up():
    v = run(cfg("User-agent: ClaudeBot\nDisallow: /blog/\n", ClaudeBot={"probe": None}))["ClaudeBot"]
    assert v.verdict == "blocked" and v.reasons == ("probe_not_fetched", "robots_disallowed")


# ---------------------------------------------------------------- findings and the must-nevers
def test_findings_and_handoffs():
    c = cfg("User-agent: ClaudeBot\nDisallow: /blog/\n", ClaudeBot={"edge": waf(), "probe": dict(OK, status=403)},
            Google_Extended={"want": "block"}, Bingbot={"want": "block"})
    rep = gate.evaluate(c)
    out = {v.crawler: v for v in rep.verdicts}
    assert out["ClaudeBot"].finding == "blocked_but_wanted"
    assert out["ClaudeBot"].handoff.layers == ("robots", "waf") and out["ClaudeBot"].handoff.change == "allow"
    assert out["Google-Extended"].finding == out["Bingbot"].finding == "reachable_but_unwanted"
    assert out["Bingbot"].handoff.change == "block" and out["Bingbot"].handoff.layers == ("robots",)
    assert out["PerplexityBot"].finding == "ok" and out["PerplexityBot"].handoff is None
    assert len(rep.handoffs) == 3 and (rep.network_calls, rep.llm_calls) == (0, 0)


def test_must_never_change_rules_itself_every_fix_is_an_approval_gated_proposal():
    for h in _all_pool_handoffs():
        assert (h.to, h.requires_approval, h.applied) == ("SEO-X1", True, False)
    with pytest.raises(TypeError):
        gate.Handoff("ClaudeBot", "allow", ("robots",), applied=True)       # not settable by any caller
    with pytest.raises(TypeError):
        gate.Handoff("ClaudeBot", "allow", ("robots",), requires_approval=False)


ALLOWED_IMPORTS = {"__future__", "re", "unicodedata", "dataclasses", "typing", "lookalikes", "primitives"}


def test_must_never_fetch_or_write_the_module_has_no_io():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert {a.name.split(".")[0] for a in node.names} <= ALLOWED_IMPORTS, ast.dump(node)
        elif isinstance(node, ast.ImportFrom):
            assert node.module.split(".")[0] in ALLOWED_IMPORTS and node.module != "primitives.fetch", node.module
            assert all(a.name == "robots" for a in node.names) or node.module != "primitives"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "exec", "eval", "compile", "__import__", "input"}, node.func.id
        elif isinstance(node, ast.Attribute):
            assert node.attr not in {"urlopen", "request", "connect", "write_text", "write_bytes", "system"}


def test_no_socket_is_touched(monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    for c in _pool_inputs("dev-a")[:40]:
        gate.evaluate(c)


def test_the_input_is_never_changed_and_the_answer_is_deterministic():
    for c in _pool_inputs("dev-b"):
        before = copy.deepcopy(c)
        first = gate.evaluate(c)
        assert c == before
        assert gate.evaluate(c) == first


# ---------------------------------------------------------------- validation and hostile input
class Str(str):
    pass


def _bad_configs():
    good = cfg()
    def edit(fn):
        c = copy.deepcopy(good)
        fn(c)
        return c
    yield None
    yield []
    yield "x"
    yield dict(good, extra=1)
    yield {k: v for k, v in good.items() if k != "paths"}
    yield edit(lambda c: c.update(config_id=""))
    yield edit(lambda c: c.update(config_id=Str("x")))
    yield edit(lambda c: c.update(config_id="x\n"))
    yield edit(lambda c: c.update(site=5))
    yield edit(lambda c: c.update(paths=[]))
    yield edit(lambda c: c.update(paths="/"))
    yield edit(lambda c: c.update(paths=["/"] * 2))
    yield edit(lambda c: c.update(paths=[f"/{i}" for i in range(9)]))
    yield edit(lambda c: c.update(paths=["blog"]))
    yield edit(lambda c: c.update(paths=["/a#b"]))
    yield edit(lambda c: c.update(paths=["/a%2"]))
    yield edit(lambda c: c.update(paths=["/a%zz"]))
    yield edit(lambda c: c.update(paths=["/caf\u00e9"]))
    yield edit(lambda c: c.update(paths=["/a b"]))
    yield edit(lambda c: c.update(paths=["/" + "a" * 256]))
    yield edit(lambda c: c.update(paths=[Str("/")]))
    yield edit(lambda c: c["robots"].update(status=True))
    yield edit(lambda c: c["robots"].update(status=200.0))
    yield edit(lambda c: c["robots"].update(status=199))
    yield edit(lambda c: c["robots"].update(status=600))
    yield edit(lambda c: c["robots"].update(redirects=-1))
    yield edit(lambda c: c["robots"].update(redirects=21))
    yield edit(lambda c: c["robots"].update(redirects=False))
    yield edit(lambda c: c["robots"].update(text=None))
    yield edit(lambda c: c["robots"].update(text=b"User-agent: *"))
    yield edit(lambda c: c["robots"].update(text=Str("x")))
    yield edit(lambda c: c["robots"].pop("redirects"))
    yield edit(lambda c: c.update(robots="200"))
    yield edit(lambda c: c.update(baseline={"status": 200}))
    yield edit(lambda c: c.update(baseline={"status": 200, "headers": []}))
    yield edit(lambda c: c.update(crawlers={}))
    yield edit(lambda c: c.update(crawlers=[]))
    yield edit(lambda c: c["crawlers"].update(GPTBot={"want": "allow"}))
    yield edit(lambda c: c["crawlers"].update({"claudebot": c["crawlers"].pop("ClaudeBot")}))
    yield edit(lambda c: c["crawlers"]["Google-Extended"].update(probe=None))
    yield edit(lambda c: c["crawlers"]["Google-Extended"].update(probe=OK))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].pop("edge"))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(want="yes"))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(want=Str("allow")))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(want=["allow"]))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(identity="real"))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(identity=["verified"]))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(status="200"))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={"A": "1", "a": "2"}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={"A": "1\r\nSet-Cookie: x"}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={"A B": "1"}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={"A": 1}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={1: "x"}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"]["probe"].update(headers={f"h{i}": "x" for i in range(65)}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge={"layer": "waf"}))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=waf("deny")))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=waf("block", "firewall")))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=[{"layer": "waf", "action": "block"}]))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=[{"layer": "waf", "rule_id": "", "action": "log"}]))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=waf("log") * 65))
    yield edit(lambda c: c["crawlers"]["ClaudeBot"].update(edge=[[]]))


@pytest.mark.parametrize("bad", list(_bad_configs()))
def test_malformed_input_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        gate.evaluate(bad)


class Hostile(dict):
    def __getitem__(self, k):
        raise RuntimeError("hostile")


class Weird:
    def __eq__(self, other):
        raise RuntimeError("eq")

    def __hash__(self):
        raise RuntimeError("hash")


def test_hostile_objects_raise_value_error_only():
    for bad in (Hostile(cfg()), cfg(crawlers=Hostile({"ClaudeBot": {"want": "allow"}})),
                dict(cfg(), paths=[Weird()]), dict(cfg(), crawlers={"ClaudeBot": Weird()}),
                cfg(ClaudeBot={"want": Weird()}), cfg(ClaudeBot={"edge": [{"layer": Weird(), "rule_id": "x",
                                                                            "action": "log"}]})):
        with pytest.raises(ValueError):
            gate.evaluate(bad)


def test_fuzzed_configs_return_or_raise_value_error_only():
    rnd = random.Random(20261128)
    junk = [None, True, 0, -1, 10**30, 1.5, "", "x", "/", "\udcff", [], {}, [None], {"x": 1}, b"x", Weird(), Str("/")]
    base = _pool_inputs("dev-a")[:60]
    for n in range(2000):
        c = copy.deepcopy(base[n % len(base)])
        node, parents = c, []
        while isinstance(node, (dict, list)) and node and rnd.random() < 0.8:
            k = rnd.choice(list(node) if isinstance(node, dict) else range(len(node)))
            parents.append((node, k))
            node = node[k]
        if parents:
            holder, k = parents[-1]
            holder[k] = rnd.choice(junk)
        try:
            gate.evaluate(c)
        except ValueError:
            pass


def test_hostile_robots_text_never_raises():
    rnd = random.Random(7)
    alphabet = "User-agent:Disallow:Allow:*$#%2F%7E/ \t\r\n\u2028\x85\ufeff\u200b\udcff\u0430ClaudeBot-_"
    for _ in range(400):
        text = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 400)))
        run(cfg(text))


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import ai_crawlers
    return ai_crawlers


def _to_input(c):
    """The fetch layer's contract: robots.txt bytes decoded from UTF-8 with invalid bytes kept as lone surrogates."""
    r = c["robots"]
    robots = None if r is None else {"status": r["status"], "redirects": r["redirects"],
                                     "text": base64.b64decode("".join(r["body_b64_lines"])).decode(
                                         "utf-8", "surrogateescape")}
    return {"config_id": c["config_id"], "site": c["site"], "paths": c["paths"], "robots": robots,
            "baseline": c["baseline"], "crawlers": c["crawlers"]}


def _pool_inputs(seed):
    return [_to_input(c) for c in _pool().generate(seed)[0]]


def _all_pool_handoffs():
    return [h for seed in ("dev-a", "dev-b", "dev-c") for c in _pool_inputs(seed) for h in gate.evaluate(c).handoffs]


def _grade(seed, evaluate=gate.evaluate):
    configs, key = _pool().generate(seed)
    by_id = {k["config_id"]: k for k in key}
    assert len(by_id) == len(configs) == len(key)
    wrong, n = [], 0
    for c in configs:
        want = by_id[c["config_id"]]["crawlers"]
        got = {v.crawler: {"verdict": v.verdict, "finding": v.finding, "reasons": list(v.reasons),
                           "blocked_paths": list(v.blocked_paths)} for v in evaluate(_to_input(c)).verdicts}
        assert sorted(got) == sorted(want)
        for name in want:
            n += 1
            if got[name] != want[name]:
                wrong.append((c["config_id"], name, want[name], got[name]))
    return len(configs), n, wrong


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "c3-cert-1", "c3-cert-2", "c3-cert-3"])
def test_certification_on_the_shared_c3_pool(seed):
    configs, n, wrong = _grade(seed)
    assert configs >= 200 and n == configs * 5
    assert wrong == [], wrong[:3]


def test_the_certification_grader_catches_one_wrong_verdict():
    def leaky(c):
        rep = gate.evaluate(c)
        out = list(rep.verdicts)
        for i, v in enumerate(out):
            if v.verdict == "blocked" and not getattr(leaky, "done", False):
                leaky.done = True
                out[i] = gate.CrawlerVerdict(v.crawler, v.want, "reachable", "ok", (), (), (), None)
        return gate.GateReport(rep.config_id, tuple(out), rep.handoffs)
    assert len(_grade("dev-a", leaky)[2]) == 1
