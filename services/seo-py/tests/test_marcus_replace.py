"""Marcus 4: dead links and closed businesses, and only what the client really offers."""

from datetime import date

import pytest

import marcus_helpers as mh
from marcus import replace
from marcus.sites import Client, Sites

CLIENT = Client(mh.CLIENT, ("Desert Sky Plumbing",), ("drain cleaning", "water heater repair"), ("plumbing",),
                "Las Vegas", "NV", ("Henderson",))
DEAD = "https://old.example.net/drain-cleaning-guide.html"
OWN = mh.page("https://desert-sky.test/drains", title="Drain cleaning in Las Vegas", text="We do drain cleaning.")


def check(state="not_found", on="2026-12-10", url=DEAD):
    return {"url": url, "state": state, "checked_at": f"{on}T00:00:00Z"}


TWICE = (check(on="2026-12-01"), check(on="2026-12-10"))


def source(anchor="Drain cleaning guide", href=DEAD, url="https://help.example.org/resources", **kw):
    return mh.page(url, mh.link(href, anchor, **kw))


def run(*pages, checks=TWICE, more=(), client=CLIENT):
    return replace.find(Sites(mh.store(mh.look(*pages, checks=checks), *more)), client, [mh.A])


def test_a_dead_link_with_a_fitting_page_of_the_client():
    (r,) = run(source(), OWN).fits
    assert (r.service, r.client_page.url, r.unexplained) == ("drain cleaning", "https://desert-sky.test/drains",
                                                             ("guide",))
    assert r.link.page.url == "https://help.example.org/resources" and len(r.broken.proofs) == 2
    assert "2026-12-01 and 2026-12-10" in r.broken.why


@pytest.mark.parametrize("checks", [
    (), (check(),), (check(), check()), (check("unclear", "2026-12-01"), check()),
    (check("unclear", "2026-12-01"), check("unclear")), (*TWICE, check("ok", "2026-12-15")),
    (check(on="2026-12-01"), check("ok", "2026-12-05"), check()), (*TWICE, check("ok", "2026-12-10"))])
def test_one_failed_look_or_a_later_good_one_is_not_dead(checks):
    r = run(source(), OWN, checks=checks)
    assert (r.fits, r.no_fit) == ((), ())


def test_a_name_that_does_not_resolve_twice_is_dead_and_an_unclear_look_changes_nothing():
    assert run(source(), OWN, checks=[check("no_such_host", "2026-12-01"), check("unclear", "2026-12-05"),
                                      check("no_such_host", "2026-12-15")]).fits


@pytest.mark.parametrize("anchor, href, words", [
    ("Water softener rental", "https://old.example.net/softeners", "none of your confirmed services"),
    ("Water heater installation", "https://old.example.net/wh", "none of your confirmed services"),
    ("click here", "https://old.example.net/", "nothing in the link says"),
    ("Water heater repair", "https://old.example.net/wh", "no page of yours")])
def test_what_the_client_does_not_offer_or_show_is_never_offered(anchor, href, words):
    checks = [check(on=d, url=href) for d in ("2026-12-01", "2026-12-10")]
    page = mh.page("https://help.example.org/drain-cleaning-links", mh.link(href, anchor), title="Drain cleaning help",
                   text="Everything on drain cleaning")
    r = run(page, OWN, checks=checks)
    assert r.fits == () and words in r.no_fit[0].why


def test_words_about_another_place_are_put_before_a_person():
    (r,) = run(source("Emergency drain cleaning in Reno and Henderson, Nevada"), OWN).fits
    assert "reno" in r.unexplained and "henderson" not in r.unexplained and "nevada" not in r.unexplained


def test_a_client_page_that_is_gone_is_not_offered():
    old = mh.look(mh.page("https://desert-sky.test/drains", title="Drain cleaning", text="x", on="2026-11-01"),
                  on="2026-11-02")
    r = run(source(), mh.page("https://desert-sky.test/drains", status=404), more=[old])
    assert r.fits == () and "no page of yours" in r.no_fit[0].why


@pytest.mark.parametrize("page", [
    source(url="https://rival-a.test/links"), source(url="https://old.example.net/links"),
    source(url="https://desert-sky.test/links"), source(place="comment"), source(rel=["sponsored"]),
    mh.page("https://help.example.org/r", mh.link(DEAD, "Drain cleaning"), title="Buy backlinks")])
def test_pages_of_rivals_sellers_the_same_site_and_comments_are_left_out(page):
    r = run(page, OWN)
    assert (r.fits, r.no_fit, r.own) == ((), (), ())


def test_a_dead_link_to_the_clients_own_site_is_repaired_at_home():
    href = "https://desert-sky.test/old"
    r = run(source(href=href), OWN, checks=[check(on=d, url=href) for d in ("2026-12-01", "2026-12-10")])
    assert (r.fits, len(r.own)) == ((), 1)


def test_two_directories_that_call_the_client_closed_do_not_make_his_pages_gone():
    his = "https://desert-sky.test/"
    entries = [mh.page(f"https://{d}.test/x", listings=[{"name": "Desert Sky", "website": his, "status":
                                                         "permanently_closed"}]) for d in ("one", "two")]
    assert run(source(href=his), *entries, checks=()).own == ()


SHUT = "https://joes-drains.example.com/"


def listing(site, status="permanently_closed", on="2026-12-19", website=SHUT, name="Joe's Drains"):
    return mh.page(f"https://{site}/joe", listings=[{"name": name, "website": website, "status": status}], on=on)


def closed(*listings, website=SHUT, more=()):
    return run(mh.page("https://help.example.org/r", mh.link(website, "Joe: drain cleaning")), OWN, *listings,
               checks=(), more=more)


def test_a_business_two_sites_list_as_closed_can_be_replaced():
    (r,) = closed(listing("one.test"), listing("two.test", "Closed permanently")).fits
    assert "one.test and two.test" in r.broken.why and {u for u, _ in r.broken.proofs} == {
        "https://one.test/joe", "https://two.test/joe"}


@pytest.mark.parametrize("listings", [
    (listing("one.test"),), (listing("a.one.test"), listing("b.one.test")),
    (listing("one.test"), listing("two.test", "temporarily_closed")),
    (listing("one.test"), listing(mh.A)), (listing("one.test"), listing(mh.CLIENT)),
    (listing("one.test"), listing("two.test", name="Another Joe")),
    (listing("one.test"), listing("two.test"), listing("three.test", "open")),
    (listing("one.test", on="2026-12-01"), listing("two.test"), listing("three.test", "open", on="2026-12-10"))])
def test_one_voice_a_rivals_voice_or_an_open_listing_does_not_close_a_business(listings):
    assert closed(*listings).fits == ()


def test_an_entry_whose_status_nobody_read_says_neither():
    assert closed(listing("one.test"), listing("two.test"), listing("three.test", None)).fits
    assert closed(listing("one.test"), listing("two.test", None), listing("three.test", " ")).fits == ()


def test_an_older_open_listing_gives_way_and_a_profile_page_closes_no_network():
    old = mh.look(listing("three.test", "open", on="2026-10-01"), on="2026-10-02")
    assert closed(listing("one.test"), listing("two.test"), more=[old]).fits
    profile = "https://social.example.com/joe"
    r = closed(listing("one.test", website=profile), listing("two.test", website=profile), website=profile)
    assert (r.fits, r.no_fit) == ((), ())


def test_dead_targets_are_kept_with_each_look():
    broken = replace.dead_targets(mh.look(checks=TWICE).checks)
    ((_, b),) = broken.items()
    assert [p.seen_on for _, p in b.proofs] == [date(2026, 12, 1), date(2026, 12, 10)]
