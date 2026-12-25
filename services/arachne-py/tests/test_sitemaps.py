import gzip

import pytest

from arachne import words
from arachne.sitemaps import URLS_MAX, read_sitemap

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
ONE = f'<?xml version="1.0"?><urlset {NS}><url><loc> http://shop.test/a?x=1&amp;y=2 </loc>' \
      '<lastmod>2026-01-02</lastmod>' \
      '<image:image xmlns:image="i"><image:loc>http://shop.test/i.png</image:loc></image:image></url></urlset>'


def test_urlset_index_text_and_gzip():
    want = [("http://shop.test/a?x=1&y=2", "2026-01-02")]
    assert read_sitemap(ONE.encode(), 10 ** 6).pages == want
    assert read_sitemap(gzip.compress(ONE.encode()), 10 ** 6).pages == want
    listed = f"<sitemapindex {NS}><sitemap><loc>http://shop.test/1.xml</loc></sitemap></sitemapindex>"
    index = read_sitemap(listed.encode(), 10 ** 6)
    assert (index.type, index.children, index.pages) == ("index", ["http://shop.test/1.xml"], [])
    assert read_sitemap(b"\xef\xbb\xbfhttp://shop.test/a\r\n\nhttp://shop.test/b", 99).type == "text"


@pytest.mark.parametrize("body, error", [
    (b"", "no element found"), (b"<html><body>x</html>", "not a sitemap"), (b"<urlset><url></urlset>", "mismatched"),
    (b"\x1f\x8bjunk", "Error"), (gzip.compress(b"<urlset></urlset>")[:-9], "ends early"),
    (gzip.compress(b" " * 5_000_000), "larger than the limit"),
    (b'<!DOCTYPE u [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><urlset>&b;</urlset>', "entity"),
    (b"<urlset><url><loc>http://shop.test/a&b</loc></url></urlset>", "well-formed"),
])
def test_a_file_that_is_not_well_formed_says_why(body, error):
    told = read_sitemap(body, 1_000_000).facts()
    assert told["well_formed"] is False and error in told["error"]


def test_the_number_of_addresses_and_their_length_are_bounded():
    many = "<urlset>" + "<url><loc>http://s.test/</loc></url>" * (URLS_MAX + 1) + "</urlset>"
    told = read_sitemap(many.encode(), 10 ** 8)
    assert len(told.pages) == URLS_MAX and told.truncated
    long = f"<urlset><url><loc>http://s.test/{'a' * 9000}</loc></url></urlset>"
    assert read_sitemap(long.encode(), 10 ** 6).pages == []


def test_likeness_ignores_numbers_and_tells_articles_apart():
    a, b = (words.sketch(f"events in our shop for week {n} of the year") for n in (7, 8))
    assert words.alike(a, b) and not words.alike(a, words.sketch("how to wash a cat without losing an arm"))
    assert words.skeleton("May 7") == words.skeleton("may 8") and not words.alike(["x"], ["x"])
