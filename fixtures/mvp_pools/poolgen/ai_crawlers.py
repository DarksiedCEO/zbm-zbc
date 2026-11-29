"""AI crawler access corpus for SEO-C3 (AI crawler access gate): 220 fictional site configs per seed.

Each config is what a real run hands the gate, and nothing more: the site's robots.txt as fetched (HTTP status,
redirects followed, and the body as bytes, base64 in 76-character lines in the file because a body may hold CR, a BOM,
invisible characters or invalid UTF-8 that a JSON fixture line must not carry raw), a baseline response to a page
request with a browser user agent, and for each crawler the client's wish (allow or block), the response to a page
request carrying that crawler's user agent (``probe``: status, headers, and whether the request really came from the
crawler's network (``verified``) or only carried its name (``spoofed``)) and the CDN / WAF / bot-fight results for
that request (``edge``: the final action of each layer, as the CDN's own rule evaluation reports it). Google-Extended
is a robots.txt token only (it sends no requests), so it has no probe and no edge results.

Ground truth is PLANTED: every config is built from one robots scenario and one HTTP scenario, and the generator
writes down, from the way it built them, each crawler's verdict (reachable / blocked / review), the reasons, the
robots-blocked paths and the finding against the client's wish. ``ai_crawlers_oracle.py`` re-derives all of it from
the subject data alone (its own RFC 9309 reader) and must agree row for row.

Scenarios: null cases (a clean site, a 404 robots.txt), RFC 9309 precedence (named group over ``*``, longest match,
allow wins a tie, merged groups, several agents in one group, rules before any user-agent, an empty disallow), the
``*`` and ``$`` wildcards, records between user-agent lines (RFC 9309 2.2.4), BOM and CR / CRLF line ends, case and
"/version" in a user-agent, robots.txt 5xx (complete disallow), 429, unresolved redirects and a missing fetch, size
limits; adversarial: look-alike, invisible, near-miss, multi-token and malformed ``*`` user-agent lines, a line
separator inside a rule (splits the line for a naive reader), reserved percent escapes, wildcard bombs, over-long
rules, an invisible character in a key; HTTP: a WAF 403, a CDN block, bot-fight challenges (with and without the
``cf-mitigated`` header), bot-fight off for verified bots, the origin refusing a verified crawler, a spoofed probe
refused,
an edge / probe conflict, inconclusive statuses, a site down for everyone and missing dependencies.
"""

from __future__ import annotations

import base64

from . import common
from .common import Stream

POOL_ID = "ai-crawlers"
CONFIGS = 220
CRAWLERS = ("OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot", "Bingbot")
HTTP_CRAWLERS = tuple(c for c in CRAWLERS if c != "Google-Extended")
B64_LINE = 76     # MIME line length: keeps every JSON string short for the shared fixture scan
LETTERS = str.maketrans("0123456789", "ghijklmnop")   # a host with no digit runs
BASE_PATHS = ("/", "/products/blue-widget", "/blog/post-1", "/about")
NEAR_MISS = {"OAI-SearchBot": ("OAISearchBot", "OAI_SearchBot"), "PerplexityBot": ("Perplexity-Bot", "Perplexity_Bot"),
             "Google-Extended": ("GoogleExtended", "Google_Extended"), "ClaudeBot": ("Claude-Bot", "Claude_Bot"),
             "Bingbot": ("Bing-bot", "Bing_bot")}
# one look-alike letter per token: (index, replacement); Cyrillic and Greek letters that read as Latin
LOOKALIKE = {"OAI-SearchBot": (5, "\u0435"), "PerplexityBot": (1, "\u0435"), "Google-Extended": (1, "\u043e"),
             "ClaudeBot": (2, "\u0430"), "Bingbot": (5, "\u03bf")}
INVISIBLES = ("\u200b", "\u2060", "\ufeff", "\u00ad")
# (disallow, allow, path, outcome): a raw and an escaped spelling side by side. The encoded reading of RFC 9309 2.2.2
# ranks; when the decoded or as-written count would give another answer the outcome is review (AEGIS C3 round 4).
# Spanish letters only: the shared fixture scan percent-decodes paths and allows no others.
MIXED_SPELLING = (
    ("/canci\u00f3n/privado", "/canci%C3%B3n/", "/canci%C3%B3n/privado/a", "blocked"),
    ("/a\u00f1o/privado", "/a%C3%B1o/", "/a%C3%B1o/privado/x", "blocked"),
    ("/%C3%B1o/x", "/%C3%B1", "/%C3%B1o/x/y", "blocked"),
    ("/\u00fc", "/%C3%BC", "/%C3%BC", "reachable"),
    ("/abc/x", "/%61%62%63/", "/abc/x", "review"),            # written: the allow is longer
    ("/%C3%BC", "/\u00fc", "/%C3%BC", "review"),              # written: the disallow is longer
    ("/%41", "/A", "/A", "review"),
    ("/\u00e9", "/*$", "/%C3%A9", "review"),                  # encoded 7 vs 3; decoded and written tie
    ("/a\u00f1o/", "/*/index", "/a%C3%B1o/index", "review"),   # encoded 10 vs 8; decoded 6 vs 8
)
LENIENT_KEYS = ("Disallow /", "Disallowed: /", "Disalow: /", "Dissallow: /", "Disallow-all: /", "Diasllow: /",
                "Disallaw: /", "User-agents: *", "Disalow /", "Diasllow\t/", "Disallowed /", "Disallow=/",
                "Disallow\uff1a/", "Disalowed: /", "Dissallowing /", "Disallaw-all: /", "Diasllowing: /",
                "DISALLAW_ALL: /", "Disallow\u00a0/")
def _part_of(prefix: str) -> tuple:
    """The crawlers whose token letters contain the letters of ``prefix`` as a proper part (no crawler has an exact
    group in the scenarios that use this)."""
    lead = "".join(ch for ch in prefix.lower() if "a" <= ch <= "z")
    return tuple(c for c in CRAWLERS if lead and lead != "".join(ch for ch in c.lower() if "a" <= ch <= "z")
                 and lead in "".join(ch for ch in c.lower() if "a" <= ch <= "z"))


# (rules, path) where a robots.cc-style reader and the RFC reading decide differently (AEGIS C3 round 8)
# ("z" / "%7A": no base path starts with it); the flag says "Disallow: /" also blocks every other path
ROBOTS_CC_CASES = ((("Disallow: /", "Allow: /%7A"), "/z", True), (("Disallow: /", "Allow: /z"), "/%7A", True),
                   (("Disallow: /", "Allow: /%c3%a9"), "/%c3%a9", True), (("Disallow: /%7A",), "/z", False),
                   (("Allow: /shop/index.html", "Disallow: /shop/"), "/shop/", False),
                   (("Disallow: /%7A\u00e9", "Allow: /*xxxxxxx"), "/%7A%C3%A9xxxxxxx", False),
                   # round 9: the index rule is "last segment starts with index.htm"; a decoded /robots.txt is judged
                   (("Allow: /shop/index.html$", "Disallow: /shop/"), "/shop/", False),
                   (("Allow: /shop/index.html?lang=en", "Disallow: /shop/"), "/shop/", False),
                   (("Allow: /shop/index.htm*", "Disallow: /shop/"), "/shop/", False),
                   (("Disallow: /robots.txt",), "/%72obots.txt", False))
# (group token, crawlers it is a proper part of): none of them has an exact group in this scenario
PARTIAL_AGENTS = (("Claude", ("ClaudeBot",)), ("SearchBot", ("OAI-SearchBot",)), ("OAI", ("OAI-SearchBot",)),
                  ("Perplexity", ("PerplexityBot",)), ("Bing", ("Bingbot",)), ("Google", ("Google-Extended",)),
                  ("Extended", ("Google-Extended",)),
                  ("bot", ("OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot")),
                  ("Claude3", ("ClaudeBot",)), ("Claude.ai", ("ClaudeBot",)), ("Claude 3", ("ClaudeBot",)),
                  ("bot2", ("OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot")),
                  ("Bot", ("OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Bingbot")))
# characters other readers end a line at (Python's splitlines); any of them anywhere is review for every crawler
LINE_SEPARATORS = frozenset("\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
# malformed user-agent values a reader may take as the global group
STAR_FORMS = ("* all", "*\tall crawlers", "*\x0bcrawlers", "*bot", "*/1.0", "\u00a0*", "\u3000*", "\u200b*",
              "\uff0a", "\u2217", "%2A")
SEPARATORS = ("\u2028", "\u2029", "\x85", "\x0b", "\x0c")

PER_PATH = frozenset({"specificity_ambiguous", "path_ambiguous_encoding", "reader_disagreement"})
WHOLE_SITE = frozenset({"robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks", "probe_denied"})
BLOCKING = frozenset({"robots_disallowed", "robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks",
                      "probe_denied"})

# (scenario, copies per seed); the rest of the configs are the clean base
ROBOTS_SCENARIOS = (
    ("no_robots_404", 6), ("named_disallow", 7), ("star_disallow_named_allow", 7), ("longest_match", 6),
    ("equal_length_tie", 6), ("wildcard_dollar", 6), ("wildcard_mid", 5), ("merged_groups", 5),
    ("multi_agent_group", 5), ("record_between_agents", 7), ("format_noise", 7), ("case_and_version", 5),
    ("near_miss_agent", 6), ("multi_token_agent", 5), ("invisible_in_agent", 5), ("lookalike_agent", 5),
    ("invalid_utf8_agent", 4), ("separator_in_rule", 6), ("reserved_escape_rule", 5), ("unreserved_escape_rule", 4),
    ("wildcard_bomb", 4), ("overlong_rule", 3), ("over_line_limit", 2), ("over_rule_limit", 2),
    ("robots_5xx", 5), ("robots_429", 4), ("robots_redirect", 5), ("robots_not_fetched", 4),
    ("rules_before_agent", 4), ("empty_disallow", 5), ("googlebot_is_not_extended", 5),
    ("path_reserved_escape", 4), ("suspect_key", 3), ("invalid_agent_unrelated", 4), ("malformed_star_agent", 6),
    ("mixed_spelling_specificity", 10), ("lenient_key", 6), ("separator_hides_directive", 5), ("underscore_agent", 5),
    ("partial_agent", 6), ("robots_cc_differs", 6), ("long_line", 3),
    ("ascii_ws_star", 3),
)
HTTP_SCENARIOS = (
    ("waf_block", 12), ("cdn_block", 8), ("bot_fight_challenge", 12), ("bot_fight_verified_exempt", 10),
    ("origin_denied", 8), ("challenge_header_only", 6), ("spoofed_denied", 8), ("edge_probe_conflict", 8),
    ("probe_inconclusive", 10), ("site_down", 6), ("baseline_missing", 4), ("probe_missing", 5),
    ("edge_missing", 5), ("pass_noise", 10), ("multi_block", 6),
)


def _robots_outcome() -> dict:
    return {"reasons": set(), "blocked_paths": set()}


def _robots(s: Stream, scenario: str, paths: list[str]) -> tuple[dict | None, dict]:
    """The robots.txt as fetched and each crawler's planted robots outcome."""
    out = {c: _robots_outcome() for c in CRAWLERS}
    t = s.pick(CRAWLERS)
    u = s.pick([c for c in CRAWLERS if c != t])
    head = ["# robots.txt (fixture site)", "User-agent: *", "Disallow: /admin/"]
    tail = ["", "Sitemap: https://www.example.com/sitemap.xml"]
    lines: list[str] = list(head)
    status, redirects, eol, bom = 200, 0, "\n", False

    def need(*ps: str) -> None:
        for p in ps:
            if p not in paths:
                paths.append(p)

    def block(c: str, *ps: str) -> None:
        out[c]["reasons"].add("robots_disallowed")
        out[c]["blocked_paths"].update(ps)

    if scenario == "base":
        pass
    elif scenario == "no_robots_404":
        status = s.pick([404, 410, 403])
        lines = ["User-agent: *", "Disallow: /"]               # served with an error status: never read
    elif scenario == "named_disallow":
        need("/blog/post-1")
        lines += ["", f"User-agent: {t}", "Disallow: /blog/"]
        block(t, "/blog/post-1")
    elif scenario == "star_disallow_named_allow":
        allowed = [c for c in CRAWLERS if s.chance(1, 2)]
        lines = ["User-agent: *", "Disallow: /"]
        for c in allowed:
            lines += ["", f"User-agent: {c}", "Allow: /"]
        for c in CRAWLERS:
            if c not in allowed:
                block(c, *paths)
    elif scenario == "longest_match":
        need("/private/report", "/private/public-page")
        rules = ["Disallow: /private/", "Allow: /private/public-page"]
        lines += ["", f"User-agent: {t}", *s.shuffled(rules)]
        block(t, "/private/report")
    elif scenario == "equal_length_tie":
        need("/blog/post-1")
        lines += ["", f"User-agent: {t}", *s.shuffled(["Allow: /blog*", "Disallow: /blog/"])]
    elif scenario == "wildcard_dollar":
        need("/docs/guide-print", "/docs/guide-print?page=2")
        lines += ["", f"User-agent: {t}", "Disallow: /*-print$"]
        block(t, "/docs/guide-print")
    elif scenario == "wildcard_mid":
        need("/products?sort=price", "/products")
        lines += ["", f"User-agent: {t}", "Disallow: /*?sort="]
        block(t, "/products?sort=price")
    elif scenario == "merged_groups":
        need("/blog/post-1", "/about")
        lines += ["", f"User-agent: {t}", "Disallow: /blog/", "", "User-agent: *", "Disallow: /tmp/", "",
                  f"User-agent: {t}", "Disallow: /about"]
        block(t, "/blog/post-1", "/about")
    elif scenario == "multi_agent_group":
        need("/blog/post-1")
        lines += ["", f"User-agent: {t}", f"User-agent: {u}", "Disallow: /blog/"]
        block(t, "/blog/post-1")
        block(u, "/blog/post-1")
    elif scenario == "record_between_agents":
        need("/blog/post-1")
        record = s.pick(["Crawl-delay: 10", "Sitemap: https://www.example.com/news-sitemap.xml",
                         "Host: www.example.com", "Request-rate: 1/5"])
        lines += ["", f"User-agent: {t}", record, f"User-agent: {u}", "Disallow: /blog/"]
        block(t, "/blog/post-1")        # RFC 9309 2.2.4: the other record does not end the user-agent lines
        block(u, "/blog/post-1")
    elif scenario == "format_noise":
        need("/blog/post-1")
        eol, bom = s.pick(["\r\n", "\r", "\n"]), s.chance(1, 2)
        lines += ["", f"user-AGENT :\t{t}   # tabs, case and a comment", "\tdisallow:   /blog/  "]
        block(t, "/blog/post-1")
    elif scenario == "case_and_version":
        need("/blog/post-1")
        lines += ["", f"User-agent: {t.lower()}/{s.between(1, 3)}.{s.below(10)}", "Disallow: /blog/"]
        out[t]["reasons"].add("robots_ambiguous_user_agent")   # round 7: readers disagree on a versioned token
    elif scenario == "partial_agent":
        part, who = s.pick(PARTIAL_AGENTS)
        lines += ["", f"User-agent: {part}", "Disallow: /"]
        for c in who:
            out[c]["reasons"].add("robots_ambiguous_user_agent")  # an operator may mean that crawler
    elif scenario == "near_miss_agent":
        lines += ["", f"User-agent: {s.pick(NEAR_MISS[t])}", "Disallow: /"]
        out[t]["reasons"].add("robots_ambiguous_user_agent")
    elif scenario == "multi_token_agent":
        lines += ["", f"User-agent: {t} {u}", "Disallow: /"]
        out[t]["reasons"].add("robots_ambiguous_user_agent")
        out[u]["reasons"].add("robots_ambiguous_user_agent")
    elif scenario == "invisible_in_agent":
        cut = s.between(1, len(t) - 1)
        lines += ["", f"User-agent: {t[:cut]}{s.pick(INVISIBLES)}{t[cut:]}", "Disallow: /"]
        out[t]["reasons"].add("robots_ambiguous_user_agent")
        for c in _part_of(t[:cut]):
            out[c]["reasons"].add("robots_ambiguous_user_agent")   # Google reads the leading run as the token
    elif scenario == "lookalike_agent":
        i, ch = LOOKALIKE[t]
        lines += ["", f"User-agent: {t[:i]}{ch}{t[i + 1:]}", "Disallow: /"]
        out[t]["reasons"].add("robots_ambiguous_user_agent")
        for c in _part_of(t[:i]):
            out[c]["reasons"].add("robots_ambiguous_user_agent")
    elif scenario == "invalid_utf8_agent":
        cut = s.between(1, len(t) - 1)
        lines += ["", f"User-agent: {t[:cut]}\udcff{t[cut:]}", "Disallow: /"]    # the byte 0xFF on the wire
        out[t]["reasons"].add("robots_ambiguous_user_agent")
        for c in _part_of(t[:cut]):
            out[c]["reasons"].add("robots_ambiguous_user_agent")
    elif scenario == "separator_in_rule":
        need("/blog/post-1")
        lines += ["", f"User-agent: {t}", f"Disallow: /blog/{s.pick(SEPARATORS)}Allow: /"]
        out[t]["reasons"].add("robots_suspect_rule")
        for c in CRAWLERS:
            out[c]["reasons"].add("line_separator")          # every SEPARATORS character is a line separator
    elif scenario == "reserved_escape_rule":
        need("/files/a/b")
        lines += ["", f"User-agent: {t}", s.pick(["Disallow: /files/a%2Fb", "Disallow: /files/a%2fb",
                                                 "Disallow: /files/%2A"])]
        out[t]["reasons"].add("robots_suspect_rule")
    elif scenario == "unreserved_escape_rule":
        need("/~user/home")
        lines += ["", f"User-agent: {t}", s.pick(["Disallow: /%7Euser/", "Disallow: /%7euser/"])]
        out[t]["reasons"].add("reader_disagreement")   # RFC decodes %7E and blocks; robots.cc compares literally
    elif scenario == "wildcard_bomb":
        lines += ["", f"User-agent: {t}", "Disallow: /*a*b*c*d", "Allow: /"]
        out[t]["reasons"].add("robots_suspect_rule")
    elif scenario == "overlong_rule":
        lines += ["", f"User-agent: {t}", "Disallow: /" + "x" * (2000 + s.between(0, 40))]
        out[t]["reasons"].add("robots_suspect_rule")
    elif scenario == "over_line_limit":
        lines += ["# filler"] * (20001 - len(lines))
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_over_limits")
    elif scenario == "over_rule_limit":
        lines += [f"Disallow: /archive/{i}" for i in range(4097)]
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_over_limits")
    elif scenario == "robots_5xx":
        status = s.pick([500, 502, 503, 504])
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_unreachable")
            out[c]["blocked_paths"].update(paths)
    elif scenario == "robots_429":
        status = 429
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_rate_limited")
    elif scenario == "robots_redirect":
        if s.chance(1, 2):
            status, redirects = s.pick([301, 302, 307, 308]), s.between(0, 5)
        else:
            status, redirects = 200, s.between(6, 9)
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_redirect_unresolved")
    elif scenario == "robots_not_fetched":
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_not_fetched")
        return None, out
    elif scenario == "rules_before_agent":
        lines = ["Disallow: /", "Allow: /admin/", *head[1:]]
    elif scenario == "empty_disallow":
        lines = ["User-agent: *", "Disallow: /", "", f"User-agent: {t}", "Disallow:"]
        for c in CRAWLERS:
            if c != t:
                block(c, *paths)
    elif scenario == "googlebot_is_not_extended":
        lines += ["", "User-agent: Googlebot", "Disallow: /"]
    elif scenario == "path_reserved_escape":
        need("/files/a%2Fb")
        for c in CRAWLERS:
            out[c]["reasons"].add("path_ambiguous_encoding")
    elif scenario == "suspect_key":
        lines += ["", f"User-agent: {t}", f"Dis{s.pick(INVISIBLES)}allow: /"]
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_suspect_rule")
    elif scenario == "malformed_star_agent":
        form = s.pick(STAR_FORMS)
        lines += ["", "User-agent: " + form, "Disallow: /"]
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_ambiguous_user_agent")   # a reader may take it as the global group
            if any(ch in LINE_SEPARATORS for ch in form):
                out[c]["reasons"].add("line_separator")
    elif scenario == "mixed_spelling_specificity":
        disallow, allow, path, outcome = s.pick(MIXED_SPELLING)
        need(path)
        lines += ["", f"User-agent: {t}", *s.shuffled([f"Disallow: {disallow}", f"Allow: {allow}"])]
        if outcome == "blocked":
            block(t, path)
        elif outcome == "review":
            out[t]["reasons"].add("specificity_ambiguous")
    elif scenario == "lenient_key":
        lines += ["", f"User-agent: {t}", s.pick(LENIENT_KEYS)]
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_suspect_rule")
    elif scenario == "ascii_ws_star":
        lines = ["User-agent: " + s.pick(["\x0b*", "\x0c*", "\x0b* \x0c"]), "Disallow: /"]   # stripped: "*"
        for c in CRAWLERS:
            out[c]["reasons"].add("line_separator")   # round 5: VT / FF anywhere sends the file to review
    elif scenario == "separator_hides_directive":
        host = s.pick(["# note{}Disallow: /", "Sitemap: https://www.example.com/s.xml{}Disallow: /",
                       "Crawl-delay{}Disallow: /"])
        lines += [host.format(s.pick(sorted(LINE_SEPARATORS)))]
        for c in CRAWLERS:
            out[c]["reasons"].add("line_separator")
    elif scenario == "underscore_agent":
        lines += ["", s.pick(["User_agent", "user_agent", "USER_AGENT", "Useragent", "useragent"]) + f": {t}",
                  "Allow: /"]
        for c in CRAWLERS:
            out[c]["reasons"].add("robots_suspect_rule")     # readers disagree on the key: every crawler, review
    elif scenario == "robots_cc_differs":
        rules, path, others_blocked = s.pick(ROBOTS_CC_CASES)
        need(path)
        lines += ["", f"User-agent: {t}", *rules]
        out[t]["reasons"].add("reader_disagreement")
        if others_blocked:
            block(t, *[p for p in paths if p != path])
    elif scenario == "long_line":
        lines += ["", f"User-agent: {t}", "Disallow:" + " " * (16_664 + s.below(50)) + "/private"]
        for c in CRAWLERS:
            out[c]["reasons"].add("long_line")
    elif scenario == "invalid_agent_unrelated":
        lines += ["", s.pick(["User-agent: Some Other Bot", "User-agent: (fixture crawler)", "User-agent: /tools"]),
                  "Disallow: /"]
    else:
        raise ValueError(scenario)
    text = ("\ufeff" if bom else "") + eol.join(lines + tail) + eol
    body = text.encode("utf-8", "surrogateescape")
    b64 = base64.b64encode(body).decode("ascii")
    return {"status": status, "redirects": redirects,
            "body_b64_lines": [b64[i:i + B64_LINE] for i in range(0, len(b64), B64_LINE)]}, out


def _headers(s: Stream, challenge: bool) -> dict:
    h = {s.pick(["Content-Type", "content-type"]): "text/html; charset=utf-8", "Server": "fixture-edge"}
    if challenge:
        h[s.pick(["cf-mitigated", "CF-Mitigated", "Cf-Mitigated"])] = s.pick(["challenge", "Challenge", " challenge "])
    return h


def _pass_edge(s: Stream) -> list:
    out = []
    for layer in ("cdn", "waf", "bot_fight"):
        if s.chance(1, 3):
            out.append({"layer": layer, "rule_id": f"{layer}-rule-{s.between(1, 40)}",
                        "action": s.pick(["allow", "skip", "log"])})
    return out


def _http(s: Stream, scenario: str, wants: dict) -> tuple[dict | None, dict, dict]:
    """The baseline response, each crawler's probe and edge results, and each one's planted HTTP reasons."""
    t = s.pick(HTTP_CRAWLERS)
    baseline = {"status": 200, "headers": _headers(s.child("base"), False)}
    entries, reasons = {}, {c: set() for c in CRAWLERS}
    for c in HTTP_CRAWLERS:
        cs = s.child(c)
        entries[c] = {"want": wants[c], "probe": {"identity": cs.pick(["verified", "spoofed"]), "status": 200,
                                                  "headers": _headers(cs, False)},
                      "edge": _pass_edge(cs)}
    e, h = entries[t], s.child("target")
    rule = f"rule-{h.between(100, 999)}"
    if scenario == "base":
        pass
    elif scenario in ("waf_block", "cdn_block"):
        layer = scenario.split("_")[0]
        e["edge"] = e["edge"] + [{"layer": layer, "rule_id": f"{layer}-{rule}", "action": "block"}]
        e["probe"]["status"] = 403
        reasons[t].add(f"{layer}_blocks")
    elif scenario == "bot_fight_challenge":
        e["edge"] = [x for x in e["edge"] if x["layer"] != "bot_fight"] + [
            {"layer": "bot_fight", "rule_id": "bot-fight-mode", "action": h.pick(["challenge", "js_challenge",
                                                                               "managed_challenge"])}]
        e["probe"]["status"] = h.pick([403, 200])
        e["probe"]["headers"] = _headers(h, True)
        reasons[t].add("bot_fight_blocks")
    elif scenario == "bot_fight_verified_exempt":
        e["edge"] = [x for x in e["edge"] if x["layer"] != "bot_fight"] + [
            {"layer": "bot_fight", "rule_id": "bot-fight-mode", "action": "skip"}]
        e["probe"]["identity"] = "verified"
    elif scenario == "origin_denied":
        e["probe"] = {"identity": "verified", "status": h.pick([401, 403]), "headers": _headers(h, False)}
        reasons[t].add("probe_denied")
    elif scenario == "challenge_header_only":
        e["probe"] = {"identity": "verified", "status": h.pick([200, 403, 503]), "headers": _headers(h, True)}
        reasons[t].add("probe_denied")
    elif scenario == "spoofed_denied":
        e["probe"] = {"identity": "spoofed", "status": h.pick([401, 403]), "headers": _headers(h, h.chance(1, 3))}
        reasons[t].add("spoofed_probe_denied")
    elif scenario == "edge_probe_conflict":
        e["edge"] = e["edge"] + [{"layer": h.pick(["cdn", "waf"]), "rule_id": rule, "action": "block"}]
        e["probe"]["status"] = h.pick([200, 204])
        reasons[t].add("probe_conflict")
    elif scenario == "probe_inconclusive":
        e["probe"]["status"] = h.pick([301, 302, 404, 410, 429, 500, 503])
        reasons[t].add("probe_inconclusive")
    elif scenario == "site_down":
        baseline["status"] = h.pick([500, 502, 503, 403])
        for c in HTTP_CRAWLERS:
            reasons[c].add("baseline_not_ok")
    elif scenario == "baseline_missing":
        baseline = None
        for c in HTTP_CRAWLERS:
            reasons[c].add("baseline_not_fetched")
    elif scenario == "probe_missing":
        e["probe"] = None
        reasons[t].add("probe_not_fetched")
        if h.chance(1, 3):
            e["edge"] = None
            reasons[t].add("edge_not_reported")
    elif scenario == "edge_missing":
        e["edge"] = None
        reasons[t].add("edge_not_reported")
    elif scenario == "pass_noise":
        e["edge"] = [{"layer": layer, "rule_id": f"{layer}-{rule}", "action": h.pick(["allow", "skip", "log"])}
                     for layer in ("cdn", "waf", "bot_fight")]
    elif scenario == "multi_block":
        e["edge"] = [{"layer": "waf", "rule_id": f"waf-{rule}", "action": "block"},
                     {"layer": "bot_fight", "rule_id": "bot-fight-mode", "action": "managed_challenge"}]
        e["probe"]["status"] = 403
        reasons[t].update({"waf_blocks", "bot_fight_blocks"})
    else:
        raise ValueError(scenario)
    return baseline, entries, reasons


def _schedule(s: Stream, scenarios: tuple) -> list[str]:
    plan = [name for name, n in scenarios for _ in range(n)]
    if len(plan) > CONFIGS:
        raise ValueError("too many scenarios for the pool size")
    return s.shuffled(plan + ["base"] * (CONFIGS - len(plan)))


def _finding(want: str, verdict: str) -> str:
    if verdict == "review":
        return "person_checks"
    if verdict == "blocked":
        return "ok" if want == "block" else "blocked_but_wanted"
    return "ok" if want == "allow" else "reachable_but_unwanted"


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    robots_plan = _schedule(root.child("robots-plan"), ROBOTS_SCENARIOS)
    http_plan = _schedule(root.child("http-plan"), HTTP_SCENARIOS)
    configs, key = [], []
    for i in range(CONFIGS):
        s = root.child(f"c{i}")
        cid = common.opaque_id("aic", seed, i)
        paths = [p for p in BASE_PATHS if s.chance(1, 2)] or [s.pick(BASE_PATHS)]
        robots, r_out = _robots(s.child("robots"), robots_plan[i], paths)
        wants = {c: ("block" if s.chance(1, 2) else "allow") if c == "Google-Extended"
                 else ("block" if s.chance(1, 10) else "allow") for c in CRAWLERS}
        baseline, entries, h_out = _http(s.child("http"), http_plan[i], wants)
        crawlers = {"Google-Extended": {"want": wants["Google-Extended"]}, **entries}
        configs.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "config_id": cid,
                        "site": f"https://{common.fixture_domain('site-' + cid[-8:].translate(LETTERS))}",
                        "paths": s.shuffled(paths), "robots": robots, "baseline": baseline,
                        "crawlers": {c: crawlers[c] for c in CRAWLERS}})
        answers = {}
        for c in CRAWLERS:
            reasons = r_out[c]["reasons"] | h_out[c]
            verdict = "blocked" if reasons & BLOCKING else "review" if reasons else "reachable"
            if wants[c] == "block" and reasons & PER_PATH and not reasons & WHOLE_SITE:
                verdict = "review"      # a path the client wants blocked may be reachable
            answers[c] = {"verdict": verdict, "finding": _finding(wants[c], verdict), "reasons": sorted(reasons),
                          "blocked_paths": sorted(r_out[c]["blocked_paths"])}
        key.append({"config_id": cid, "crawlers": answers})
    return configs, key
