"""The structured-data check end to end: registered sites, the client's recorded name, no unseen page reads as valid."""

from __future__ import annotations

import json

import pytest

from checks_support import RECORD, found, opened, report, run, supplied

KIND = "structured-data"
ORG = {"@context": "https://schema.org", "@type": "Organization", "name": RECORD["name"]}


def page(ref: str, *blocks, shown: list | None = None, seen: bool = True, url: str = "https://acme.test/") -> dict:
    return {"page_id": ref, "url": url, "scripts": [b if isinstance(b, str) else json.dumps(b) for b in blocks],
            "visible": {"text": shown or [RECORD["name"]]} if seen else None}


def body(*pages) -> dict:
    return supplied(pages=list(pages))


@pytest.fixture
def o(hd):
    return opened(hd)


def test_each_script_is_valid_wrong_or_a_question(o):
    stars = {"@type": "AggregateRating", "ratingValue": "5", "reviewCount": 9}
    got = o.ok(run(o, KIND, body(
        page("home", ORG, "{broken", ORG | {"aggregateRating": stars}, ORG | {"founder": "Somebody"}),
        page("other", ORG, shown=["Something else"]), page("blind", ORG, seen=False))), 201)
    assert found(got) == {"home/2": "markup_wrong", "home/3": "markup_wrong", "home/4": "markup_review",
                          "other/1": "markup_wrong", "blind/1": "page_not_seen"}
    points = {f["ref"]: f["detail"].get("points") for f in got["result"]["findings"]}
    assert points["home/2"] == ["unparseable json"] and any("self serving review" in x for x in points["home/3"])
    assert (got["result"]["outcome"], got["result"]["judged"], got["result"]["items"]) == ("PARTIAL", 5, 6)
    assert "A person checks each one." in o.ok(report(o, [got["check_id"]]), 201)["content"]


def test_the_recorded_name_decides_what_is_self_praise(o):
    """A product that carries the business's own name with stars: known as self-praise only through the record."""
    b = {"@context": "https://schema.org", "@type": "Review",
         "itemReviewed": {"@type": "Thing", "name": RECORD["name"]},
         "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "author": "A"}
    got = o.ok(run(o, KIND, body(page("p", b))), 201)
    assert any("self serving review" in x for x in got["result"]["findings"][0]["detail"]["points"])


def test_another_site_is_refused(o):
    o.refused(run(o, KIND, body(page("p", ORG, url="https://globex.test/"))), 403, "DOMAIN_NOT_AUTHORIZED")


def test_a_client_without_a_recorded_name_and_malformed_pages_are_refused(o):
    zbm = body(page("p", ORG, url="https://zbm.test/"))
    o.refused(run(o, KIND, zbm, tid="zbm", andre=False, caller="seo_agent"), 403, "DOMAIN_NOT_AUTHORIZED")
    o.refused(run(o, KIND, body(page("p", ORG), page("p", ORG))), 422, "CHECK_INPUT_INVALID")
    b = body(page("p", ORG))
    b["pages"][0]["visible"] = {"text": "not a list"}
    o.refused(run(o, KIND, b), 422, "CHECK_INPUT_INVALID")
    b["pages"][0]["url"] = "https://[broken"
    o.refused(run(o, KIND, b), 422, "CHECK_INPUT_INVALID")
