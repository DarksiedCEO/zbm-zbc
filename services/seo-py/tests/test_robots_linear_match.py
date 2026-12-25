"""A site's robots.txt cannot hang the matcher (found by the Arachne lane, Dec 24 2026): one ``.*`` per wildcard in a
regular expression backtracks exponentially, and the match runs outside every fetch deadline. The matcher is proved
linear by counting the characters it looks at, never by a clock. Its decisions are compared with the regular expression
it replaced, on rules and paths without an encoded reserved character, and with the fixture pool's independent matcher
on those with one (RFC 9309 2.2.2: only unreserved characters are decoded)."""

from __future__ import annotations

import itertools
import random
import re
from pathlib import Path
from urllib.parse import quote, unquote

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


def old_norm(text: str) -> str:
    return quote(unquote(text), safe="/?=&*$%:;@+,!~'()[]-._")


def by_regex(pattern: str, path: str) -> bool:
    """The matcher as it was at 87e98a58: the reference for its decisions."""
    anchored = pattern.endswith("$")
    body = old_norm(pattern[:-1] if anchored else pattern)
    rx = "".join(".*" if c == "*" else re.escape(c) for c in body)
    return re.match(rx + ("$" if anchored else ""), old_norm(path)) is not None


def matches(pattern: str, path: str) -> bool:
    return robots_mod._match_len(pattern, robots_mod._literal(path)) is not None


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


def test_the_reported_rule_is_answered_through_the_public_door():
    rb = robots_mod.parse("User-agent: *\nDisallow: /*a*a*a*a*a*ab\n")
    assert rb.allowed("ZBM-SEO-Audit", "/" + "a" * 100) is True
    assert rb.allowed("ZBM-SEO-Audit", "/" + "a" * 100 + "b") is False


def test_every_short_rule_decides_as_before_on_sampled_short_paths():
    """Every rule of up to 4 characters over a small alphabet, each against 40 sampled paths of up to 4."""
    rules = ["".join(t) for n in range(5) for t in itertools.product("/ab*$", repeat=n)]
    paths = ["".join(t) for n in range(5) for t in itertools.product("/ab$*", repeat=n)]
    rng = random.Random(1224)
    hits = 0
    for rule in rules:
        for path in rng.sample(paths, 40):
            assert matches(rule, path) is by_regex(rule, path), (rule, path)
            hits += matches(rule, path)
    assert hits > 1200                              # not a comparison of two "no" answers


def test_random_rules_with_few_wildcards_decide_as_before():
    rng = random.Random(20261224)
    pieces = ["/", "a", "b", "ab", "$", "?", "é", "%C3%A9", "%c3%a9", "~", "%7E", ".pdf", "\n", " ", "%20", "%"]
    hits = 0
    for _ in range(15_000):
        path = "/" + "".join(rng.choices(pieces, k=rng.randint(0, 9)))
        parts = rng.choices(pieces, k=rng.randint(0, 5))
        for _w in range(rng.randint(0, 4)):
            parts.insert(rng.randint(0, len(parts)), "*")
        rule = "/" + "".join(parts) + rng.choice(["", "$"])
        if "%" in re.sub(r"%C3%A9|%7E|%20", "", (rule + " " + path).upper()):
            continue                                # a bare "%" may join the next piece into an escape
        assert matches(rule, path) is by_regex(rule, path), (rule, path)
        hits += matches(rule, path)
    assert hits > 1000


@pytest.mark.parametrize(("rule", "path", "match"), [
    ("/a$", "/a\n", False), ("/a*a$", "/a", False), ("/ab*b$", "/ab", False), ("$", "", True), ("$", "/", False),
    ("/\udc80*b", "/\udc80\nb", True), ("/a%*b", "/a%xb", True), ("/%zz", "/%zz", True),
])
def test_ends_overlaps_and_what_cannot_be_encoded(rule, path, match):
    assert matches(rule, path) is match


# ------------------------------------------------------------------------------------------------ RFC 9309 2.2.2, 2.2.3
# An encoded reserved character is the character itself, never its raw form: "%2F" separates no segments, "%3F" starts no
# query, "%2A" is no wildcard and "%24" no end. A star or dollar in a path is only ever the character.

RESERVED = "/?#:@!&'()+,;=[]"


@pytest.mark.parametrize(("rule", "path", "match"), [
    ("/path/file-with-a-%2A.html", "/path/file-with-a-*.html", True),               # the RFC's own two examples
    ("/path/foo-%24", "/path/foo-$", True),
    ("/%2A.html", "/private.html", False), ("/%2a.html", "/private.html", False),
    ("/%2A.html", "/*.html", True), ("/%2A.html", "/%2A.html", True), ("/%2A.html", "/%2a.html", True),
    ("/*.html", "/private.html", True), ("/*.html", "/%2A.html", True),
    ("/a*%2A$", "/ab*", True), ("/a*%2A$", "/ab", False), ("/a%2A*c", "/a*bc", True), ("/a%2A*c", "/abc", False),
    ("/a%24", "/a", False), ("/a%24", "/a$", True), ("/a%24", "/a%24b", True), ("/a%24$", "/a$b", False),
    ("/a%24$", "/a%24", True), ("/a$", "/a%24", False), ("/a%252A", "/a*", False),
    ("/%61%2D%5f", "/a-_", True), ("/a-_", "/%61%2d%5F", True), ("/a%252Fb", "/a%2Fb", False),
    *[case for c in RESERVED for case in (
        (f"/a%{ord(c):02X}b", f"/a{c}b", False), (f"/a%{ord(c):02x}b", f"/a%{ord(c):02X}b", True),
        (f"/a%{ord(c):02X}b", f"/a%{ord(c):02x}b", True))],
    *[(f"/a{c}b", f"/a%{ord(c):02X}b", False) for c in RESERVED if c != "#"],       # a raw "#" starts a comment
    *[(f"/a{c}b", f"/a{c}b", True) for c in RESERVED if c != "#"],
])
def test_only_unreserved_escapes_are_decoded(rule, path, match):
    allow = robots_mod.parse(f"User-agent: *\nDisallow: /\nAllow: {rule}\n")
    disallow = robots_mod.parse(f"User-agent: *\nDisallow: {rule}\n")
    assert allow.allowed("ZBM-SEO-Audit", path) is match
    assert disallow.allowed("ZBM-SEO-Audit", path) is not match


def test_encoded_characters_decide_as_the_rfc_oracle_does(monkeypatch):
    """The fixture pool's dynamic-programming matcher as an independent reading. It also keeps a raw star or dollar in
    a path apart from the encoded one, which 2.2.3 does not, so those are given to it encoded."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"))
    from poolgen import ai_crawlers_oracle as oracle
    rng = random.Random(9309)
    pieces = ["/", "?", "a", "b", "%2A", "%2a", "%24", "%2F", "%2f", "%3F", "%3f", "%23", "%7E", "%C3%A9"]
    counts = {True: 0, False: 0}
    for _ in range(20_000):
        path = "/" + "".join(rng.choices([*pieces, "*", "$"], k=rng.randint(0, 6)))
        rule = "/" + "".join(rng.choices([*pieces, "*", "*", "*"], k=rng.randint(0, 5))) + rng.choice(["", "$"])
        want = oracle.glob(rule, path.replace("*", "%2A").replace("$", "%24"))
        assert matches(rule, path) is want, (rule, path)
        counts[want] += 1
    assert min(counts.values()) > 1500
