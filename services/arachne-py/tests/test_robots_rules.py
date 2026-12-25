import itertools
import time

import pytest

from arachne.robots_rules import match, read
from primitives import robots as certified
from primitives.fetch import PRODUCT_TOKEN


def test_it_agrees_with_the_certified_matcher_on_every_small_rule():
    for parts in itertools.product("/ab*$", repeat=4):
        pattern = "/" + "".join(parts)
        if "$" in pattern[:-1]:
            continue                                   # a $ inside a rule is a plain character in both
        text = f"User-agent: *\nDisallow: {pattern}\n"
        old, new = certified.parse(text), read(text)
        for path in ("/", "/a", "/ab", "/aab", "/abab", "/a/b", "/b/a/b", "/ba", "//"):
            assert new.allowed(path) == old.allowed(PRODUCT_TOKEN, path), (pattern, path)


def test_the_longest_rule_wins_and_allow_wins_a_tie():
    r = read("User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /a/b/c\nDisallow: /tie\nAllow: /tie\n")
    assert [r.allowed(p) for p in ("/a", "/a/b", "/a/b/c", "/tie", "/x", "/robots.txt")] == \
        [False, True, False, True, True, True]


def test_our_own_group_replaces_the_star_group():
    r = read("User-agent: *\nDisallow: /\nCrawl-delay: 9\n"
             f"User-agent: {PRODUCT_TOKEN}\nDisallow: /no\nCrawl-delay: 2\n")
    assert r.allowed("/yes") and not r.allowed("/no") and r.delay == 2


def test_a_named_group_without_delay_does_not_inherit_one():
    assert read(f"User-agent: *\nCrawl-delay: 9\nUser-agent: {PRODUCT_TOKEN}\nDisallow: /no\n").delay == 0


@pytest.mark.parametrize("value, seconds", [("2.5", 2.5), ("nan", 0), ("-1", 0), ("inf", 86400), ("x", 0), ("", 0)])
def test_crawl_delay_values(value, seconds):
    assert read(f"User-agent: a\nUser-agent: *\nCrawl-delay: {value}\n").delay == seconds


def test_a_rule_made_to_hang_a_matcher_costs_nothing():
    began = time.process_time()
    assert not match("/" + "*a" * 900 + "b", "/" + "a" * 2000)
    assert time.process_time() - began < 1


def test_encoded_spellings_are_one_path():
    assert not read("User-agent: *\nDisallow: /caf%C3%A9\n").allowed("/caf\u00e9")
