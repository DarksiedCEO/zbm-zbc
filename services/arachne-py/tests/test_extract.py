import time

import pytest

from arachne.extract import ASSETS_MAX, LINKS_MAX, decode, extract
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
        ("213-555-0100", "jsonld"), ("213-555-0101", "microdata"), ("213-555-0101", "text"),
        ("(213) 555-0102", "text")}
    assert e["nap"]["addresses"] == [
        {"value": "1 Main St, LA", "source": "jsonld", "place": "structured_data"}]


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
    """The child dies of it, long before its time is up."""
    body, headers = b"<p>" + b"x" * 80_000_000, {"content-type": "text/html"}
    small, enough = Reader(300, 100 * 1024 ** 2), Reader(300)
    with pytest.raises(ReaderFailed, match="EOFError|BrokenPipeError|ConnectionResetError"):
        small(URL, body, headers)
    assert enough(URL, body, headers)["text_length"] > 100_000
    small.close()
    enough.close()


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


def test_blocks_say_what_the_text_is_and_what_it_stands_under():
    html = ("<main><h1>Plans</h1><p>For <b>every</b> shop</p><section><h2>Pro</h2><div>$49<span>/mo</span></div>"
            "<ul><li>Two seats<li>Support</ul></section><h2>Basic</h2><button>Buy</button></main>"
            "<footer><table><tr><th>Day<th>Open<tr><td>Mon<td>9-5</table></footer>")
    got = [(b["kind"], b["heading_path"], b["row"], b["column"], b["place"], b["text"]) for b in page(html)["blocks"]]
    pro = ["Plans", "Pro"]
    under = ["Plans", "Basic"]
    assert got == [
        ("heading", [], None, None, "content", "Plans"), ("text", ["Plans"], None, None, "content", "For every shop"),
        ("heading", ["Plans"], None, None, "content", "Pro"), ("text", pro, None, None, "content", "$49/mo"),
        ("list_item", pro, None, None, "content", "Two seats"), ("list_item", pro, None, None, "content", "Support"),
        ("heading", pro, None, None, "content", "Basic"), ("button", under, None, None, "content", "Buy"),
        ("table_cell", under, 1, 1, "footer", "Day"), ("table_cell", under, 1, 2, "footer", "Open"),
        ("table_cell", under, 2, 1, "footer", "Mon"), ("table_cell", under, 2, 2, "footer", "9-5")]


@pytest.mark.parametrize("html, addresses, names", [
    ("<footer>Hat House, 12 Main St, Los Angeles, CA 90012</footer>",
     ["12 Main St, Los Angeles, CA 90012"], ["Hat House"]),
    ("<footer><p>Hat House</p><p>12 Main St<br>Los Angeles, CA 90012</p></footer>",
     ["12 Main St Los Angeles, CA 90012"], ["Hat House"]),
    ("<footer><div>12 Main St</div><div>Los Angeles, CA 90012-1234</div></footer>",
     ["12 Main St, Los Angeles, CA 90012-1234"], []),
    ("<footer>\u00a9 2020\u20132026 Hat House Inc. All rights reserved</footer>", [], ["Hat House Inc"]),
    ("<footer>We sold 12 Hats in 2020 for $90012</footer>", [], []),
    ("<footer>Visit 5 Oak Ave, Reno, NV 89501 or 7 Elm Rd, Troy, NY 12180</footer>",
     ["5 Oak Ave, Reno, NV 89501", "7 Elm Rd, Troy, NY 12180"], ["Visit", "or"])])
def test_names_and_addresses_in_running_text_are_recorded_as_found(html, addresses, names):
    nap = page(html)["nap"]
    assert [a["value"] for a in nap["addresses"]] == addresses
    assert {n["value"] for n in nap["names"]} >= set(names) - {"or"}
    assert {x["place"] for x in nap["addresses"] + nap["names"]} <= {"footer"}


def test_two_spellings_on_one_page_are_both_kept():
    nap = page("<header>12 Main St, Reno, NV 89501</header><footer>21 Main St, Reno, NV 89501</footer>"
               "<meta property=og:site_name content='Hat House'>")["nap"]
    assert [(a["value"][:2], a["place"]) for a in nap["addresses"]] == [("12", "header"), ("21", "footer")]
    assert nap["names"][0] == {"value": "Hat House", "source": "site_name", "place": "unknown"}


def test_prices_in_structured_data_are_kept_as_written():
    e = page('<script type="application/ld+json">{"@type":"Product","name":"Hat","offers":[{"@type":"Offer",'
             '"price":19.90,"priceCurrency":"USD"},{"@type":"Offer","name":"Club","priceSpecification":{"price":"5","unitText":"MONTH",'
             '"priceCurrency":"EUR"}}]}</script><script type="application/ld+json">{broken</script>'
             '<span itemprop=priceCurrency content=USD><b itemprop=price content="21.00">$21')
    assert [(o["item"], o["name"], o["price"], o["currency"], o["period"], o["source"]) for o in e["offers"]] == [
        ("Hat", None, "19.90", "USD", None, "jsonld"), ("Hat", "Club", "5", "EUR", "MONTH", "jsonld"),
        (None, None, "21.00", "USD", None, "microdata")]


def test_structured_data_without_end_is_bounded():
    deep = "[" * 900 + "]" * 900
    wide = '{"@graph":[' + ",".join(['{"price":"1"}'] * 6000) + "]}"
    for block in (deep, wide, "[" * 100_000):
        assert len(page(f'<script type="application/ld+json">{block}</script>')["offers"]) <= 200


@pytest.mark.parametrize("html, counts", [
    ("<form><button>Send</button></form>", [(1, 0)]),
    ("<form><button type=submit>a</button><input type=submit><input type=image src=x></form>", [(3, 0)]),
    ("<form><button type=button>a</button><button type=RESET>b</button><input type=button></form>", [(0, 0)]),
    ("<form><button type=nonsense>a</button><button type=''>b</button></form>", [(2, 0)]),
    ("<form><button disabled>a</button><button>b</button></form>", [(2, 1)]),
    ("<button>outside</button><form><input name=q></form><button>after</button>", [(0, 0)]),
    ("<button form=b>x</button><form id=a><button form=b>y</button></form><form id=b></form>", [(0, 0), (2, 0)]),
    ("<form id=a></form><form id=a></form><button form=a>x</button><button form=none>y</button>", [(1, 0), (0, 0)]),
    ("<form><template><button>a</button></template><svg><button>b</button></svg></form>", [(0, 0)])])
def test_whether_a_form_has_a_button_that_submits_it(html, counts):
    assert [(f["submit_buttons"], f["submit_buttons_disabled"]) for f in page(html)["forms"]] == counts


@pytest.mark.parametrize("html, expected", [
    ("<img src=/a srcset='/b.jpg 1x, /c.jpg 2x'>", ["/b.jpg", "/c.jpg"]),
    ("<picture><source srcset='b.webp 480w,\n /c,d.webp 800w'></picture>", ["/a/b.webp", "/c,d.webp"]),
    ("<img srcset='/one.jpg'><img srcset=' , /two.jpg, /three.jpg 2x'><img srcset=''><img srcset>", ["/one.jpg", "/two.jpg", "/three.jpg"]),
    ("<img srcset='/a.jpg (x, y) 1x, data:image/png;base64,AA,BB 2x'>", ["/a.jpg"]),
    ("<base href=/z/><p style='background: url(b.png)'>", ["/z/b.png"]),
    ("<p style='background:URL( \"/a b.png\" ), url(&#39;/c.png&#39;)'>", ["/a b.png", "/c.png"]),
    ("<p style='fill:url(#g);background:url()'><p style='background:url(data:image/png;base64,AA)'>", []),
    ("<style>@import 'a.css'; @import url(/b.css) print; @IMPORT url('/c.css');</style>",
     ["/a/a.css", "/b.css", "/c.css"]),
    ("<style>/* url(/no.png) @import '/no.css' */ p{content:'url(/no.png)'} a{background:url(/yes.png)}</style>",
     ["/yes.png"]),
    ("<style>@namespace svg url(http://www.w3.org/2000/svg); @charset 'x'; p{cursor:url(/c.cur)}</style>",
     ["/c.cur"]),
    ("<style>p{background:url(/a\\)b\\20 c.png)} b{background:url(/open.png</style><img srcset=/after.png>",
     ["/a)b c.png", "/open.png", "/after.png"]),
    ("<style type=text/less>p{background:url(/no.png)}</style><style type='text/CSS'>p{src:url(/f.woff)}</style>",
     ["/f.woff"]),
    ("<svg><style>p{fill:url(/in-svg.png)}</style></svg><script>'<p style=\"x:url(/no.png)\">'</script>",
     ["/in-svg.png"]),
    ("<svg><style/></svg><p style='x:url(/a.png)'>", ["/a.png"]),
    ("<template><p style='x:url(/no.png)'><img srcset=/no.png></template><noscript><img srcset=/ns.png></noscript>",
     ["/ns.png"]),
    ("<link rel=stylesheet href=/s.css><script src=/s.js></script><p style='x:url(/s.css)'>", ["/s.css", "/s.js"]),
])
def test_every_file_a_page_names_is_an_asset(html, expected):
    e = page(html)
    assert e["assets"] == ["http://shop.test" + x for x in expected] and e["assets_total"] == len(expected)


def test_assets_have_a_limit_and_say_how_many_there_were():
    e = page("<style>" + "".join(f"a{{background:url(/{i}.png)}}" for i in range(ASSETS_MAX + 5)) + "</style>")
    assert (len(e["assets"]), e["assets_total"]) == (ASSETS_MAX, ASSETS_MAX + 5)
    assert page("<p>x")["assets_total"] == 0


@pytest.mark.parametrize("css", ["url(" * 300_000, "url('" * 300_000, "@import " * 200_000, "/*" * 500_000,
                                 "'" * 500_001, "url( " + " " * 500_000, "\\" * 500_001, "@namespace " * 100_000])
def test_a_hostile_style_costs_no_time(css):
    began = time.process_time()
    page(f"<style>{css}</style><p style=\"{css.replace(chr(34), '')}\">")
    assert time.process_time() - began < 5


def test_a_form_says_what_it_does_when_it_is_sent():
    forms = page("<form onsubmit=' return  false '></form><form></form><form onsubmit></form>"
                 f"<form onsubmit='{'x' * 900}'></form>")["forms"]
    assert [f["onsubmit"] for f in forms] == ["return false", None, "", "x" * 500]


def test_a_style_that_closes_itself_in_a_drawing_swallows_no_text():
    assert page("<svg><style/></svg><p>The shop is open.</p>")["text"] == "The shop is open."
