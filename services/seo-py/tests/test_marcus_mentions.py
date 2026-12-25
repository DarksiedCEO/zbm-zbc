"""Marcus 5: mentions without a link, and listings with a consistent name, address and phone."""

import pytest

import marcus_helpers as mh
from marcus import mentions
from marcus.sites import Client, Sites

RECORD = {"name": "Desert Sky Plumbing LLC", "street": "4533 Testwell Drive", "suite": "4", "city": "Las Vegas",
          "state": "NV", "zip": "89101", "phone": "+17025550102", "toll_free": "+18885550120",
          "website": "https://desert-sky.test/", "open": True}
CLIENT = Client(mh.CLIENT, ("Desert Sky Plumbing", "Skyworks"), ("drain cleaning",), (), "Las Vegas", "Nevada")
URL = "https://town.example.org/story"


def said(body, *links, url=URL, client=CLIENT, **kw):
    s = Sites(mh.store(mh.look(mh.page(url, *links, text=body, **kw))))
    return mentions.unlinked(s, client, RECORD, [mh.A])


@pytest.mark.parametrize("body, certainty", [
    ("Thanks to DESERT SKY PLUMBING, call (702) 555-0102.", "sure"),
    ("Desert\u200b Sky Plumbing, toll free 1-888-555-0120", "sure"),
    ("Desert Sky Plumbing (desert-sky.test) helped", "sure"),
    ("Desert Sky Plumbing (notdesert-sky.test) helped", "name_only"),
    ("Desert Sky Plumbing (desert-sky.test.evil.com) helped", "name_only"),
    ("Desert Sky Plumbing of Las Vegas helped", "likely"),
    ("Desert Sky Plumbing of Las Vegas, Nevada helped", "likely"),
    ("Desert Sky Plumbing of Las Vegas, New Mexico helped", "name_only"),
    ("Desert Sky Plumbing, call (505) 555-0102", "name_only"),
    ("Skyworks of Las Vegas helped", "name_only"), ("Skyworks, 702.555.0102", "sure")])
def test_a_name_alone_is_not_proof_that_it_is_the_client(body, certainty):
    (m,) = said(body)
    assert m.certainty == certainty and m.why and m.proof.snapshot_sha256 == mh.SHA


@pytest.mark.parametrize("body, kw", [
    ("Sky Plumbing", {}), ("Desert Skyline Plumbing", {}), ("Desert Sky Plumbing", {"url": "https://rival-a.test/x"}),
    ("Desert Sky Plumbing", {"url": "https://desert-sky.test/x"}),
    ("Desert Sky Plumbing. Buy backlinks here", {})])
def test_other_names_own_pages_rivals_and_sellers_are_no_mentions(body, kw):
    assert said(body, **kw) == ()


def test_a_page_that_links_to_the_client_is_no_unlinked_mention():
    assert said("Desert Sky Plumbing", mh.link("https://www.desert-sky.test/x")) == ()


def test_sure_mentions_come_first():
    s = Sites(mh.store(mh.look(mh.page("https://a.example.org/", text="Desert Sky Plumbing"),
                               mh.page("https://b.example.org/", text="Desert Sky Plumbing 702-555-0102"))))
    assert [m.certainty for m in mentions.unlinked(s, CLIENT, RECORD, [])] == ["sure", "name_only"]


def entry(**kw):
    return {"name": "Desert Sky Plumbing", "street": "4533 Testwell Dr #4", "city": "Las Vegas", "state": "NV",
            "zip": "89101", "phone": "(702) 555-0102", "website": "https://desert-sky.test", **kw}


def cited(*pages, record=RECORD):
    s = Sites(mh.store(mh.look(*pages)))
    return mentions.citations(s, CLIENT, record, [mh.A, mh.B])


def at(site, *listings):
    return mh.page(f"https://{site}/d", listings=list(listings))


def test_listings_are_judged_by_the_services_own_rules():
    c = cited(at("one.test", entry()), at("two.test", entry(phone="(702) 555-0119")),
              at("three.test", entry(name="Dessert Sky Plumbing")))
    got = {x.page.domain: (x.verdict, x.differences) for x in c.found}
    assert got == {"one.test": ("correct", ()), "two.test": ("wrong_phone", ("phone",)),
                   "three.test": ("wrong_name", ("name",))}
    assert next(x for x in c.found if x.page.domain == "two.test").proposed == {"phone": RECORD["phone"]}


def test_an_entry_keeps_the_status_its_source_shows_and_no_other():
    c = cited(at("one.test", entry(status="temporarily_closed")), at("two.test", entry(status=None)))
    assert {x.page.domain: (x.verdict, x.status_said) for x in c.found} == {
        "one.test": ("closed_listing", "temporarily_closed"), "two.test": ("correct", None)}


def test_a_namesake_elsewhere_is_another_business():
    c = cited(at("one.test", entry(street="9 Elm St", city="Reno", zip="89501", phone="(775) 555-0100", website=None)))
    assert (c.found, c.other_business) == ((), 1)


def test_two_entries_on_one_site_are_named():
    assert cited(at("one.test", entry(), entry(name="Desert Sky"))).several == ("one.test",)


def rival(domain):
    return {"name": "R", "website": f"https://{domain}/"}


def test_a_directory_of_two_rivals_without_the_client_is_a_missing_citation():
    c = cited(at("one.test", rival(mh.A), rival(mh.B)), at("two.test", rival(mh.A), rival(mh.B), entry()),
              at("three.test", rival(mh.A), rival(mh.A)), at(mh.A, rival(mh.A), rival(mh.B)))
    assert [(d, by) for d, by, _ in c.missing] == [("one.test", (mh.A, mh.B))]


def test_a_directory_whose_text_names_the_client_is_not_missing_him():
    page = mh.page("https://one.test/d", listings=[rival(mh.A), rival(mh.B)], text="Also: Desert Sky Plumbing")
    assert cited(page).missing == ()


def test_a_record_the_owner_has_not_completed_refuses():
    with pytest.raises(ValueError):
        cited(record={**RECORD, "phone": None})
