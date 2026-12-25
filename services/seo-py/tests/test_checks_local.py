"""The duplicate-listings check end to end: real app, the client's own record, stored result, client document."""

from __future__ import annotations

import pytest

import duplicate_listings
from checks_support import RECORD, found, opened, report, run, side, supplied

KIND = "duplicate-listings"


def body(**pairs) -> dict:
    return supplied(pairs=[{"pair_id": k, "first": a, "second": b} for k, (a, b) in pairs.items()])


@pytest.fixture
def o(hd):
    return opened(hd)


def test_pairs_are_judged_stored_and_shown(o):
    got = o.ok(run(o, KIND, body(
        twice=(side(), side(name="The Owned Example Inc.")), two_lines=(side(), side(telephone="202-555-0142")),
        moved=(side("closed", street_address="7 Other Road"), side()),
        unsure=(side(), side(street_address="7 Other Road")),
        spelled=(side(), side(name="OwnedExample")), bare=(side(), side(street_address=None)),
        stranger=(side(name="Someone Else"), side(name="Someone Else")))), 201)
    assert found(got) == {"twice": "duplicate", "moved": "moved", "unsure": "moved", "spelled": "may_be_duplicate",
                          "bare": "unreadable", "stranger": "not_this_business"}
    by_ref = {f["ref"]: f for f in got["result"]["findings"]}
    assert by_ref["moved"]["detail"] == {"old_listing": "first"} and by_ref["moved"]["needs_person"] is False
    assert by_ref["unsure"]["needs_person"] is True and by_ref["spelled"]["needs_person"] is True
    assert (got["result"]["outcome"], got["result"]["judged"]) == ("PARTIAL", 5)
    again = o.restart()
    doc = again.ok(report(again, [got["check_id"]]), 201)["content"]
    assert "Mark the old listing as moved. Do not delete it." in doc and "old listing: first" in doc
    assert RECORD["street_address"] not in doc
    assert "left alone: two\\_lines (different phones)" in doc or "left alone: two_lines (different phones)" in doc


def test_nothing_is_proposed_for_a_stranger_even_when_the_module_would_merge(o):
    pair = (side(name="Someone Else"), side(name="Someone Else"))
    listing = {"name": "Someone Else", "street": "1 A St", "city": "X", "state": "CA", "zip": "90001",
               "phone": "202-555-0100"}
    assert duplicate_listings.check({"pair_id": "p", "listing_a": listing, "listing_b": listing}).is_duplicate
    got = o.ok(run(o, KIND, body(p=pair)), 201)
    assert got["result"]["outcome"] == "INSUFFICIENT_EVIDENCE" and found(got) == {"p": "not_this_business"}


def test_a_client_without_a_recorded_name_is_refused_and_a_twin_pair_id_too(o):
    o.tenant("newco")
    o.ok(o.post("/tenants/newco/finance-client", {"request_id": supplied()["request_id"],
                                                  "finance_client_id": "fc-newco"}, andre=True))
    pair = (side(), side())
    assert o.refused(run(o, KIND, body(p=pair), tid="newco"), 409, "CHECK_RECORD_INCOMPLETE")["missing"] == ["name"]
    b = body(p=pair)
    b["pairs"] *= 2
    o.refused(run(o, KIND, b), 422, "CHECK_INPUT_INVALID")


def test_z_best_medias_own_pair_needs_no_client_gates(o):
    zbm = {"name": "Z Best Media"}
    got = o.ok(run(o, KIND, body(p=(side(**zbm), side(**zbm))), tid="zbm", andre=False, caller="seo_agent"), 201)
    assert found(got) == {"p": "duplicate"} and got["by"] == "seo_agent" and not o.ports.compliance.asked


def test_one_clients_pair_does_not_exist_for_another(o):
    cid = o.ok(run(o, KIND, body(p=(side(), side()))), 201)["check_id"]
    o.refused(o.get(f"/tenants/globex/checks/{cid}"), 404, "CHECK_NOT_FOUND")
    o.refused(report(o, [cid], tid="globex"), 404, "CHECK_NOT_FOUND")
