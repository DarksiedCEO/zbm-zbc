import time

import pytest

from arachne.extract import LINKS_MAX, decode, extract
from arachne.readers import Reader, ReaderFailed

URL = "http://shop.test/a/b"


def page(html, url=URL, **headers):
    body = html if isinstance(html, bytes) else html.encode()
    return extract(body, url, {k.replace("_", "-"): v for k, v in headers.items()})


def hrefs(html, **kw):
    return [x["url"] for x in page(html, **kw)["links"]]


@pytest.mark.parametrize("html, expected", [
    ("<a href=c>x</a>", ["http://shop.test/a/c"]),
    ("<base href='/z/'><a href=c>x</a>", ["http://shop.test/z/c"]),
    ("<a href=/1>one<a href=/2>two", ["http://shop.test/1", "http://shop.test/2"]),
    ("<A HREF='/1#x'>x</A><a>no</a><a href=>self</a>", ["http://shop.test/1", URL]),
    ("<map><area href=/1 alt=z></map><iframe src=/2></iframe>", ["http://shop.test/1", "http://shop.test/2"]),
    ("<a href='mailto:a@example.com'>m</a><a href=' javascript:x()'>j</a><a href='http://['>b</a>", []),
    ("<!-- <a href=/1>x</a> --><script>'<a href=/2>x</a>'</script><template><a href=/3>x</a></template>", []),
    ("<noscript><a href=/1>x</a></noscript>", ["http://shop.test/1"]),
    ("<a href='/1?utm_source=n'>x</a>", ["http://shop.test/1?utm_source=n"]),
    ("<div <a href=/0>><a href=/1 href=/2 title='a>b'>x</a>", ["http://shop.test/1"]),
    ("<svg><a href=/1>x</a></svg><a href=/2>y</a>", ["http://shop.test/2"]),
])
def test_links(html, expected):
    assert hrefs(html) == expected


def test_a_link_says_its_words_its_image_and_its_rel():
    link, = page("<a href=/1 rel='NoFollow Sponsored'><b>Buy</b> <img src=x alt='a hat'></a>")["links"]
    assert (link["text"], link["alt"], link["nofollow"], link["rel"]) == ("Buy", "a hat", True, "nofollow sponsored")


def test_an_h1_that_is_only_a_logo_is_not_an_empty_h1():
    assert page("<h1><img alt='Shop'></h1><h2>a<h3>b</h3>")["headings"] == [
        {"level": 1, "text": "", "alt": "Shop"}, {"level": 2, "text": "a", "alt": ""},
        {"level": 3, "text": "b", "alt": ""}]


def test_titles_and_descriptions_are_all_kept_and_svg_titles_are_not_the_pages():
    e = page("<svg><title>icon</title></svg><title> A &amp; B </title><title>C</title>"
             "<meta name=Description content=d><meta name=description content=''>")
    assert (e["title"], e["titles"], e["descriptions"]) == ("A & B", ["A & B", "C"], ["d", ""])
    assert page("<p>x")["title"] is None and page("<title></title>")["title"] == ""


def test_canonical_and_hreflang_from_tag_and_header():
    e = page("<head><link rel=canonical href=/x><link rel=canonical href='http://['><link rel=alternate hreflang=de "
             "href=/de></head><body><link rel=canonical href=/late>", link='<http://shop.test/y>; rel="canonical"')
    assert e["canonicals"] == ["http://shop.test/x", "http://shop.test/y"]
    assert (e["canonicals_invalid"], e["canonicals_in_body"]) == (1, 1)
    assert e["hreflang"] == [{"hreflang": "de", "href": "http://shop.test/de"}]


@pytest.mark.parametrize("html, headers, blockers", [
    ("<link rel=canonical href='/a/b?utm_source=1#x'>", {}, []),
    ("<link rel=canonical href='/other'>", {}, ["CANONICAL_ELSEWHERE"]),
    ("<meta name=robots content='Follow, NOINDEX'>", {}, ["NOINDEX_META"]),
    ("<meta name=googlebot content=none>", {}, ["NOINDEX_META"]),
    ("<meta name=bingbot content=noindex>", {}, []),
    ("", {"x_robots_tag": "googlebot: noindex"}, ["NOINDEX_HEADER"]),
    ("", {"x_robots_tag": "noindex"}, ["NOINDEX_HEADER"]),
    ("", {"x_robots_tag": "otherbot: noindex"}, []),
])
def test_what_keeps_a_page_out_of_the_index(html, headers, blockers):
    e = page(html, **headers)
    assert e["index_blockers"] == blockers and e["indexable"] is not bool(blockers)


def test_phone_links_keep_the_number_shown_beside_them_and_empty_ones():
    e = page("<a href='tel:+1 (213) 555-0100'>(213) 555-0199</a><a href='tel:'>Call</a>"
             "<a href='mailto:x@example.com'>m</a>")
    assert [(t["number"], t["text"]) for t in e["tel"]] == [("+12135550100", "(213) 555-0199"), ("", "Call")]
    assert e["mailto_count"] == 1 and "example.com" not in str(e)


@pytest.mark.parametrize("form, kind, check", [
    ("<form action=/s>", "http", {"state": "TO_CHECK"}),
    ("<form method=post action=/s>", "http", {"state": "NOT_CHECKED", "why": "POST"}),
    ("<form action='javascript:go()'>", "javascript", {"state": "NOT_CHECKED", "why": "NOT_HTTP"}),
    ("<form action=/account/logout>", "http", {"state": "NOT_CHECKED", "why": "UNSAFE_NAME"}),
    ("<form action='/x?do=delete'>", "http", {"state": "NOT_CHECKED", "why": "UNSAFE_NAME"}),
    ("<form>", "same_page", {"state": "TO_CHECK"}),
    ("<form action='http://['>", "other", {"state": "NOT_CHECKED", "why": "NOT_HTTP"}),
])
def test_forms(form, kind, check):
    f, = page(form + "<input name=q><input type=password name=p>")["forms"]
    assert (f["action_kind"], f["check"], f["password"]) == (kind, check, True)
    assert f["fields"] == [{"name": "q", "type": "text"}, {"name": "p", "type": "password"}]


def test_a_javascript_action_is_kept_as_written():
    assert page("<form action='javascript:go()'>")["forms"][0]["action"] == "javascript:go()"


def test_images_tell_a_missing_alt_from_an_empty_one():
    assert [i["alt"] for i in page("<img src=a><img src=b alt><img src=c alt=' x '>")["images"]] == [None, "", "x"]


def test_name_address_phone_from_every_source():
    e = page('<script type="application/ld+json">{"@context":"https://schema.org","@type":"Store","name":"Hats",'
             '"telephone":"213-555-0100","address":{"streetAddress":"1 Main St","addressLocality":"LA"}}</script>'
             '<p itemscope><span itemprop=telephone>213-555-0101</span></p>Call (213) 555-0102, no. 1234-567-890-1234')
    assert {(p["value"], p["source"]) for p in e["nap"]["phones"]} == {
        ("213-555-0100", "jsonld"), ("213-555-0101", "microdata"), ("(213) 555-0102", "text")}
    assert e["nap"]["addresses"] == [{"value": "1 Main St, LA", "source": "jsonld"}]


@pytest.mark.parametrize("body, content_type, expected", [
    ("\u00e9".encode("cp1252"), "text/html; charset=ISO-8859-1", ("\u00e9", "cp1252", "header")),
    ("\ufeff\u00e9".encode(), "text/html; charset=latin-1", ("\u00e9", "utf-8", "bom")),
    (b"<meta charset=windows-1251>\xe9", "text/html", ("<meta charset=windows-1251>\u0439", "cp1251", "meta")),
    ("\u00e9".encode(), "", ("\u00e9", "utf-8", "default")), (b"\xe9", "", ("\u00e9", "cp1252", "default")),
    (b"\\x41", "text/html; charset=unicode_escape", ("\\x41", "utf-8", "default")),
    (b"+AGE-", "text/html; charset=utf-7", ("+AGE-", "utf-8", "default")),
    (b"\xff\xff", "text/html; charset=utf-8", ("\ufffd\ufffd", "utf-8", "header")),
])
def test_encodings(body, content_type, expected):
    assert decode(body, content_type) == expected


def test_visible_text_only_and_words_do_not_run_together():
    e = page("<title>t</title><p>one</p><p>t<b>w</b>o<br>three<style>x{}</style><script>y</script>")
    assert (e["text"], e["words"]) == ("one two three", 3)


def test_a_hundred_thousand_links_are_counted_and_capped():
    e = page("".join(f"<a href=/{i}>x</a>" for i in range(100_000)))
    assert e["links_total"] == 100_000 and len(e["links"]) == LINKS_MAX


@pytest.mark.parametrize("html", [b"", b"\x00" * 1000, b"<" * 50_000, b"<a " * 50_000, b"<!--" * 30_000,
                                  b"<div>" * 50_000, b"</" * 50_000, b"<![CDATA[" * 20_000, b"&" * 50_000,
                                  b"<script>" * 10_000,
                                  b"<title>" * 20_000, b"\xff\xfe" + b"<" * 999, bytes(range(256)) * 200])
def test_no_markup_makes_it_raise(html):
    assert extract(html, URL, {})["links_total"] >= 0


# ---------------------------------------------------------------------------------------------- the child process

@pytest.fixture
def reader():
    r = Reader(deadline_s=10)
    yield r
    r.close()


def test_the_child_gives_what_the_function_gives(reader):
    body, headers = b"<title>x</title><a href=/1>y</a>", {"content-type": "text/html"}
    assert reader(URL, body, headers) == extract(body, URL, headers)
    assert reader(URL, b"%PDF", {"content-type": "application/pdf"}) is None
    big = b"<p>" + b"word " * 900_000
    assert reader(URL, big, headers)["text_length"] == 200_000 - 1


def test_a_child_that_dies_or_hangs_is_replaced(reader):
    headers = {"content-type": "text/html"}
    reader(URL, b"x", headers)
    child = reader.local.child
    child.kill()
    child.wait()
    assert reader(URL, b"<title>a", headers)["title"] == "a"
    reader.deadline_s = 0.0
    with pytest.raises(ReaderFailed):
        reader(URL, b"x", headers)
    reader.deadline_s = 10
    assert reader(URL, b"<title>b", headers)["title"] == "b" and len(reader.children) == 1


def test_memory_is_limited():
    r = Reader(memory=60 * 1024 ** 2)
    with pytest.raises(ReaderFailed):
        r(URL, b"<a b>" * 10_000_000, {"content-type": "text/html"})
    r.close()


def test_the_reader_is_not_slow_on_a_large_ordinary_page():
    html = "<div class=c><p>word word <a href=/x>y</a></p></div>" * 20_000
    began = time.process_time()
    page(html)
    assert time.process_time() - began < 30


def test_a_link_says_which_part_of_the_page_it_is_in():
    html = ("<a href=/0>x</a><header><a href=/1>x</a></header><nav><div><nav><a href=/2>x</a></nav></div>"
            "<a href=/3>x</a></nav>"
            "<main><a href=/4>x</a><header><a href=/5>x</a></header>"
            "<div class='post-comments'><div><a href=/6>x</a></div>"
            "<a href=/7>x</a></div><a href=/8>x</a></main>"
            "<aside><a href=/9>x</a></aside><footer><a href=/10>x</a></footer>"
            "<div role=navigation><a href=/11>x</a></div><a href=/12>x</a>")
    assert [k["place"] for k in page(html)["links"]] == [
        "unknown", "header", "navigation", "navigation", "content", "content", "comment", "comment", "content",
        "sidebar", "footer", "navigation", "unknown"]


def test_the_date_a_page_gives_itself():
    assert page("<time datetime=2026-01-02>x</time>")["page_date"] == "2026-01-02"
    assert page("<meta property=article:published_time content=2025-01-01><time datetime=2026-01-02>")["page_date"] == \
        "2025-01-01"
    assert page("<p>May 3")["page_date"] is None
