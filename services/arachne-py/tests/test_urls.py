import pytest

from arachne.urls import BadUrl, in_scope, parse, repeats


@pytest.mark.parametrize("a, b", [
    ("HTTP://Shop.Test:80", "http://shop.test/"),
    ("https://shop.test:443/a", "https://shop.test/a"),
    ("http://shop.test/a#top", "http://shop.test/a"),
    ("http://shop.test/a?", "http://shop.test/a"),
    ("http://shop.test/a/../b/./c", "http://shop.test/b/c"),
    ("http://shop.test/%2e%2e/%7euser", "http://shop.test/~user"),
    ("http://shop.test/a%2fb", "http://shop.test/a%2Fb"),
    ("http://shop.test/x y", "http://shop.test/x%20y"),
    ("http://shop.test/caf\u00e9", "http://shop.test/caf%C3%A9"),
    ("http://b\u00fccher.test/", "http://xn--bcher-kva.test/"),
    ("http://shop.test./a", "http://shop.test/a"),
    ("http://shop.test/a?b=2&a=1", "http://shop.test/a?a=1&b=2"),
    ("http://shop.test/a?utm_source=x&id=7&gclid=1", "http://shop.test/a?id=7"),
    ("http://shop.test/a;jsessionid=9F?id=7&PHPSESSID=1", "http://shop.test/a?id=7"),
    ("http:\\\\shop.test\\a", "http://shop.test/a"),
    (" http://shop.test/a\n", "http://shop.test/a"),
])
def test_spellings_of_one_address_share_a_key(a, b):
    assert parse(a).key == parse(b).key == b


@pytest.mark.parametrize("a, b", [
    ("http://shop.test/a", "https://shop.test/a"), ("http://shop.test/a", "http://www.shop.test/a"),
    ("http://shop.test/a", "http://shop.test/a/"), ("http://shop.test/a", "http://shop.test/A"),
    ("http://shop.test/a%2Fb", "http://shop.test/a/b"), ("http://shop.test/?a=1&a=2", "http://shop.test/?a=2&a=1"),
    ("http://shop.test/?a=1", "http://shop.test/?a=2"), ("http://shop.test/?ref=1", "http://shop.test/"),
    ("http://shop.test/?sid=1", "http://shop.test/"), ("http://shop.test/", "http://shop.test:81/"),
    ("http://shop.test/a%26b", "http://shop.test/a&b"),
])
def test_addresses_that_can_be_different_pages_stay_different(a, b):
    assert parse(a).key != parse(b).key


def test_the_key_is_a_fixed_point():
    for u in ("http://shop.test/%zz?q=%zz&a", "http://shop.test/a?b=%26&a=+", "http://shop.test//x//?a=1&&b"):
        key = parse(u).key
        assert parse(key).key == key and parse(parse(u).url).key == key


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "mailto:a@example.com", "ftp://shop.test/", "http://",
                                 "http://u:p@shop.test/", "http://[::1", "http://a b/", "http://shop.test:99999/",
                                 "http://-/", "http://a..b/", "//", "http://shop.test/" + "a" * 2048,
                                 "http://\ufeff/", "http://" + "a" * 64 + ".test/"])
def test_what_is_not_a_web_address_is_refused(bad):
    with pytest.raises(BadUrl):
        parse(bad)


def test_relative_links_resolve_like_a_browser():
    base = "http://shop.test/a/b?x=1"
    assert [parse(h, base).url for h in ("c", "../c", "/c", "?y=2", "//other.test/c", "#x", "")] == [
        "http://shop.test/a/c", "http://shop.test/c", "http://shop.test/c", "http://shop.test/a/b?y=2",
        "http://other.test/c", "http://shop.test/a/b?x=1", "http://shop.test/a/b?x=1"]


def test_scope_and_gate_join_www_and_scheme_but_no_other_subdomain():
    assert parse("https://www.shop.test/").gate == parse("http://shop.test/").gate == "shop.test"
    assert in_scope(parse("https://www.shop.test/"), ["shop.test"])
    assert not in_scope(parse("https://a.shop.test/"), ["shop.test"])
    assert not in_scope(parse("https://shop.test.evil.test/"), ["shop.test"])


def test_a_path_that_nests_into_itself():
    assert repeats("/a/b/a/b/a/b/a/b") and not repeats("/a/b/a/b/a/b")
