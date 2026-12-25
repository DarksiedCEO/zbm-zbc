"""A site's robots.txt cannot hang the matcher (found by the Arachne lane, Dec 24 2026): one ``.*`` per wildcard in a
regular expression backtracks exponentially, and the match runs outside every fetch deadline. The matcher is proved
linear by counting the characters it looks at, never by a clock, and its decisions are compared with the regular
expression it replaced (kept here as the reference) wherever that one can still answer."""

from __future__ import annotations

import itertools
import random
import re
from pathlib import Path

import pytest

from primitives import robots as robots_mod


class CountedPath(str):
    """A path that counts the characters each search looks at."""

    looked_at = 0

    def find(self, sub, start=0, end=None):
        end = len(self) if end is None else end
        at = str.find(self, sub, start, end)
        self.looked_at += (end if at < 0 else at + len(sub)) - start
        return at

    def startswith(self, prefix, *a):
        self.looked_at += len(prefix)
        return str.startswith(self, prefix, *a)

    def endswith(self, suffix, *a):
        self.looked_at += len(suffix)
        return str.endswith(self, suffix, *a)


def by_regex(pattern: str, path: str):
    """The matcher as it was at 87e98a58, word for word: the reference for its decisions."""
    anchored = pattern.endswith("$")
    body = robots_mod._norm(pattern[:-1] if anchored else pattern)
    rx = "".join(".*" if c == "*" else re.escape(c) for c in body)
    m = re.match(rx + ("$" if anchored else ""), path)
    return len(pattern) if m else None


HOSTILE = ["/" + "*a" * n + tail for n in (6, 60, 600) for tail in ("b", "b$", "$", "*b", "*b$")]


@pytest.mark.parametrize("pattern", HOSTILE)
def test_a_rule_full_of_wildcards_looks_at_each_character_a_fixed_number_of_times(pattern, monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("a robots.txt rule reached the regular expression engine")
    monkeypatch.setattr(re, "match", refuse)
    for size in (100, 1000, 2000):
        path = CountedPath("/" + "a" * size)
        robots_mod._match_len(pattern, path)
        assert 0 < path.looked_at <= 4 * (len(path) + len(pattern))


def test_newlines_do_not_make_the_search_quadratic():
    path = CountedPath("/\udc80" + "a\n" * 1000 + "b")
    rule = "/\udc80" + "a\n*" * 900 + "b"            # the lone surrogate keeps the newlines unencoded
    assert robots_mod._match_len(rule, path) is None and path.looked_at > 1000
    assert path.looked_at <= 6 * len(path)


def test_the_reported_rule_is_answered_through_the_public_door():
    rb = robots_mod.parse("User-agent: *\nDisallow: /*a*a*a*a*a*ab\n")
    assert rb.allowed("ZBM-SEO-Audit", "/" + "a" * 100) is True
    assert rb.allowed("ZBM-SEO-Audit", "/" + "a" * 100 + "b") is False


def _agree(pattern: str, path: str):
    assert robots_mod._match_len(pattern, path) == by_regex(pattern, path), (pattern, path)


def test_every_short_rule_decides_as_before_on_sampled_short_paths():
    """Every rule of up to 4 characters over a small alphabet, each against 40 sampled paths of up to 4."""
    rules = ["".join(t) for n in range(5) for t in itertools.product("/ab*$", repeat=n)]
    paths = ["".join(t) for n in range(5) for t in itertools.product("/ab$\n", repeat=n)]
    rng = random.Random(1224)
    hits = 0
    for rule in rules:
        for path in rng.sample(paths, 40):
            _agree(rule, path)
            hits += by_regex(rule, path) is not None
    assert hits > 1200                              # not a comparison of two "no" answers


def test_random_rules_with_few_wildcards_decide_as_before():
    rng = random.Random(20261224)
    pieces = ["/", "a", "b", "ab", "%2F", "%2A", "%24", "$", "?", "é", "%C3%A9", "~", "%7E", ".pdf", "\n", " ", "\udc80"]
    hits = 0
    for _ in range(15_000):
        path = "/" + "".join(rng.choices(pieces, k=rng.randint(0, 9)))
        parts = rng.choices(pieces, k=rng.randint(0, 5))
        for _w in range(rng.randint(0, 4)):
            parts.insert(rng.randint(0, len(parts)), "*")
        rule = "/" + "".join(parts) + rng.choice(["", "$"])
        if "%2A" in rule:                           # the one rule changed on purpose since (below)
            continue
        for p in (path, robots_mod._norm(path)):
            _agree(rule, p)
            hits += by_regex(rule, p) is not None
    assert hits > 1200


@pytest.mark.parametrize(("rule", "path"), [
    ("/a*b", "/a\nb"), ("/a*\nb", "/ax\nb"), ("/a$", "/a\n"), ("/a*b$", "/axb\n"), ("/a*$", "/a\n"), ("/a*$", "/a\n\n"),
    ("*\n*b", "\n\nb"), ("/a*b*c$", "/a\nb\nc"), ("$", ""), ("$", "\n"), ("*$", "\n"), ("/a*a$", "/a"),
    ("/\udc80*\n*b", "/\udc80x\nyb"), ("/\udc80*\n*b$", "/\udc80x\nyb\n"), ("/\udc80*\n*b", "/\udc80x\ny\nb"), ("/ab*b$", "/ab"),
])
def test_newlines_and_overlaps_decide_as_before(rule, path):
    _agree(rule, path)


# ------------------------------------------------------------------------------------------------ RFC 9309 2.2.3
# Only a "*" written as such is a wildcard and only a final "$" written as such is the end; "%2A" and "%24" are the
# characters themselves, in a rule and in a path.

@pytest.mark.parametrize(("rule", "path", "matches"), [
    ("/path/file-with-a-%2A.html", "/path/file-with-a-*.html", True),               # the RFC's own two examples
    ("/path/foo-%24", "/path/foo-$", True),
    ("/%2A.html", "/private.html", False), ("/%2a.html", "/private.html", False),
    ("/%2A.html", "/*.html", True), ("/%2A.html", "/%2A.html", True), ("/%2A.html", "/%2a.html", True),
    ("/*.html", "/private.html", True), ("/*.html", "/%2A.html", True),
    ("/a*%2A$", "/ab*", True), ("/a*%2A$", "/ab", False), ("/a%2A*c", "/a*bc", True), ("/a%2A*c", "/abc", False),
    ("/a%24", "/a", False), ("/a%24", "/a$", True), ("/a%24", "/a%24b", True), ("/a%24$", "/a$b", False),
    ("/a%24$", "/a%24", True), ("/a$", "/a%24", False), ("/a%252A", "/a*", False),
])
def test_an_encoded_star_or_dollar_is_the_character(rule, path, matches):
    allow = robots_mod.parse(f"User-agent: *\nDisallow: /\nAllow: {rule}\n")
    disallow = robots_mod.parse(f"User-agent: *\nDisallow: {rule}\n")
    assert allow.allowed("ZBM-SEO-Audit", path) is matches
    assert disallow.allowed("ZBM-SEO-Audit", path) is not matches


def test_encoded_stars_and_dollars_decide_as_the_rfc_oracle_does(monkeypatch):
    """The fixture pool's dynamic-programming matcher as an independent reading. It keeps every escaped reserved
    character apart from the raw one, so a literal star or dollar is given to it encoded on both sides."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"))
    from poolgen import ai_crawlers_oracle as oracle
    rng = random.Random(9309)
    pieces = ["/", "a", "b", "%2A", "%2a", "%24", "%7E", ".html", "%C3%A9"]
    matches = {True: 0, False: 0}
    for _ in range(20_000):
        path = "/" + "".join(rng.choices([*pieces, "*", "$"], k=rng.randint(0, 6)))
        rule = "/" + "".join(rng.choices([*pieces, "*", "*"], k=rng.randint(0, 5))) + rng.choice(["", "$"])
        want = oracle.glob(rule, path.replace("*", "%2A").replace("$", "%24"))
        assert (robots_mod._match_len(rule, robots_mod._norm(path)) is not None) is want, (rule, path)
        matches[want] += 1
    assert min(matches.values()) > 2000
