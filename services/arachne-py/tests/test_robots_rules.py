import time

import pytest

from arachne.robots_rules import read
from arachne.urls import parse
from primitives.fetch import PRODUCT_TOKEN


def test_an_encoded_dollar_is_a_character_and_not_the_end_of_the_path():
    r = read("User-agent: *\nDisallow: /%24\n")
    assert not r.allowed("/$%20.pdf") and not r.allowed("/$") and r.allowed("/a")
    assert read("User-agent: *\nDisallow: /a$\n").allowed("/ab")


@pytest.mark.parametrize("path, allowed", [
    ("/private.html", False), ("/*.html", True), ("/%2A.html", True), ("/a%2Fb", False), ("/a/b", True)])
def test_encoded_and_raw_spellings_as_our_own_addresses_carry_them(path, allowed):
    rules = read("User-agent: *\nDisallow: /\nAllow: /%2A.html\nAllow: /a/b\n")
    assert rules.allowed(parse("http://shop.test" + path).url.removeprefix("http://shop.test")) is allowed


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


def test_a_delay_is_for_every_name_above_it():
    assert read("User-agent: *\nUser-agent: a\nCrawl-delay: 3\n").delay == 3


def test_a_rule_made_to_hang_a_matcher_costs_nothing():
    began = time.process_time()
    assert read("User-agent: *\nDisallow: /" + "*a" * 900 + "b\n").allowed("/" + "a" * 2000)
    assert time.process_time() - began < 1


def test_encoded_spellings_are_one_path():
    assert not read("User-agent: *\nDisallow: /caf%C3%A9\n").allowed("/caf\u00e9")
