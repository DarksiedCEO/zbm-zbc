"""Pages without end that look real, and catalogues that only look endless."""

import hashlib

import pytest

from arachne.reader import Reader
from arachne.store import Found
from arachne.urls import parse, pattern
from test_engine import HOME, link, prose


@pytest.mark.parametrize("url, form", [
    ("/", "/"), ("/about", "/*"), ("/p/hat", "/p/*"), ("/p/12/red", "/p/N/*"), ("/visit-0/?sid=9f", "/visit-N?sid"),
    ("/shop?page=2&sort=x", "/shop?page&sort"), ("/x?a=1&b=1&c=1&d=1", "/x?+"), ("/s/9f8e7d6c5b/cart", "/s/#/*")])
def test_the_form_of_an_address(url, form):
    assert pattern(HOME + url) == form


def endless(prefix, make):
    """A page with words of its own whose links lead to ever new addresses."""
    def page(h):
        n = hashlib.sha256(h.path.encode()).hexdigest()[:8]
        return f"<title>View {n}</title><h1>View {n}</h1>" + prose(n) + link(*make(h.path, n), "/")
    return page


TRAPS = {
    "session": lambda path, n: [f"/visit-0/?sid={n}{i}" for i in range(2)],
    "calendar": lambda path, n: [f"/visit-0/?month={int(path.split('=')[-1]) + d}" for d in (1, -1)],
    "filters": lambda path, n: [f"{path}{'&'}f{path.count('=') * 3 + i}=on" for i in range(3)],
    "two that feed each other": lambda path, n: [f"/{'b' if path.startswith('/visit') else 'visit-0'}/?sid={n}{i}"
                                                 for i in range(2)],
    "paths": lambda path, n: [f"/visit-0/{n}{i}a/" for i in range(2)],
}


@pytest.mark.parametrize("name", TRAPS)
def test_a_trap_of_real_looking_pages_is_closed_by_its_structure_and_the_site_is_whole(rig, site, tmp_path, name):
    start = {"calendar": "/visit-0/?month=5", "paths": "/visit-0/1/"}.get(name, "/visit-0/?sid=1")
    site["/"] = link(start, *(f"/p{i}" for i in range(30)))
    for i in range(30):
        site[f"/p{i}"] = prose(i) + link(f"/p{(i + 1) % 30}", start)
    site["*"] = lambda h: endless("", TRAPS[name])(h) if h.path.startswith(("/visit-0/", "/b/")) else (404, {}, "")
    crawl, state = rig.go(pattern_samples=20)
    assert state == "COMPLETE" and len(site.paths()) < 31 + 140
    assert all(f"/p{i}" in site.paths() for i in range(30))
    reader = Reader(tmp_path / "data", "acme")
    closed = reader.summary(crawl)["closed_patterns"]
    reader.close()
    assert closed and all(c["pattern"].startswith(("/visit-N", "/b")) and c["read"] >= 10 for c in closed)
    assert sum(c["left_out"] for c in closed) > 0


def catalogue(site, products, related, listing):
    site["/"] = link("/shop?page=1")
    pages = (products + listing - 1) // listing
    for i in range(products):
        near = [f"/item?id={(i * 7919 + k * 104729) % products}" for k in range(related)]
        site[f"/item?id={i}"] = f"<title>Item {i}</title>" + prose(i, 12) + link(*near)
    for n in range(1, pages + 1):
        shown = [f"/item?id={i}" for i in range((n - 1) * listing, min(n * listing, products))]
        site[f"/shop?page={n}"] = link(*shown, *([f"/shop?page={n + 1}"] if n < pages else []))


@pytest.mark.parametrize("related, listing", [(0, 5), (3, 5), (3, 60)])
def test_a_catalogue_of_one_pattern_is_read_whole(rig, site, related, listing):
    catalogue(site, 300, related, listing)
    crawl, state = rig.go(pattern_samples=20)
    assert state == "COMPLETE" and rig.store.closed(crawl) == set()
    assert len([p for p in site.paths() if p.startswith("/item")]) == 300


def test_what_a_closed_pattern_left_out_is_read_when_an_ordinary_page_names_it(rig, site):
    site["/"] = link("/visit-0/?sid=1")
    site["/visit-0/"] = endless("", lambda p, n: [f"/visit-0/?sid={int(p.split('=')[1]) + 1}"])
    site["/o"] = link("/visit-0/?sid=12", "/visit-0/?sid=900")
    c = rig.crawl(rig.new(pattern_samples=10))
    c.start()
    while not rig.store.closed(c.id):
        assert c.step() is not None
    assert "/visit-0/?sid=12" not in site.paths()
    rig.store.add(c.id, [Found(parse(HOME + "/o"), depth=1)])      # an ordinary page turns up only now
    assert c.run() == "COMPLETE"
    assert {"/visit-0/?sid=12", "/visit-0/?sid=900"} <= set(site.paths())
    assert "/visit-0/?sid=901" not in site.paths()


def test_the_ceiling_holds_when_no_rule_sees_the_trap(rig, site):
    def page(h):
        n = hashlib.sha256(h.path.encode()).hexdigest()
        word = "".join(chr(97 + int(c, 16)) for c in n[:10])
        return prose(n) + link(*(f"/{word}{k}/{word}/{k}" for k in "xyz"))
    site["*"] = page
    site["/robots.txt"], site["/sitemap.xml"] = "", (404, {}, "")
    crawl, state = rig.go(max_pages=60)
    assert state == "BUDGET" and len(site.paths()) == 60 and rig.store.crawl(crawl)["stopped_by"] == "max_pages"


def test_pages_only_the_sitemap_names_come_before_what_may_be_a_trap(rig, site):
    site["/sitemap.xml"] = "<urlset>" + "".join(f"<url><loc>{HOME}/only{i}</loc></url>" for i in range(5)) + "</urlset>"
    site["/"] = link("/visit-0/?sid=1")
    site["/visit-0/"] = endless("", TRAPS["session"])
    for i in range(5):
        site[f"/only{i}"] = prose(i)
    rig.go(max_pages=12)
    assert all(f"/only{i}" in site.paths() for i in range(5))


def test_what_was_left_out_is_not_let_in_by_the_next_page_of_the_same_kind(rig, site):
    """Pages the sitemap vouches for are read after their pattern is closed too, and all lead to one more address."""
    listed = [f"/visit-0/?sid={i}" for i in range(40)]
    site["/sitemap.xml"] = "<urlset>" + "".join(f"<url><loc>{HOME}{p}</loc></url>" for p in listed) + "</urlset>"
    site["/"] = "x"
    site["/visit-0/"] = endless("", lambda p, n: [f"/visit-0/?sid={n}"] if "sid=" in p and p[14:].isdecimal()
                                and int(p[14:]) < 30 else ["/visit-0/?sid=late"])
    crawl, state = rig.go(pattern_samples=10)
    assert state == "COMPLETE" and rig.store.closed(crawl) == {"/visit-N?sid"}
    assert set(listed) <= set(site.paths()) and "/visit-0/?sid=late" not in site.paths()


def test_addresses_an_ordinary_page_gives_are_read_even_when_their_pattern_is_closed_meanwhile(rig, site):
    site["/"] = link(*(f"/visit-0/?sid={i}" for i in range(40)))
    site["/visit-0/"] = endless("", TRAPS["session"])
    crawl, state = rig.go(pattern_samples=5)
    assert state == "COMPLETE" and rig.store.closed(crawl) == {"/visit-N?sid"}
    assert all(f"/visit-0/?sid={i}" in site.paths() for i in range(40)) and len(site.paths()) == 41


def test_an_ordinary_page_vouches_for_what_a_trap_found_first(rig, site):
    many = [f"/visit-0/?sid={i}" for i in range(1, 40)]
    site["/"] = link("/visit-0/?sid=0", "/o")
    site["/visit-0/"] = lambda h: prose(0) + link(*many) if h.path.endswith("sid=0") else endless(
        "", TRAPS["session"])(h)
    site["/o"] = link(*many)
    crawl, _ = rig.go(pattern_samples=5)
    assert rig.store.closed(crawl) == {"/visit-N?sid"} and set(many) <= set(site.paths())
