"""The review-replies check end to end: vetted wordings only, nothing of the review kept, the whole reply shown."""

from __future__ import annotations

import pytest

from checks_support import found, opened, report, run, supplied
from review_responder import WORDINGS

KIND = "review-replies"


def review(ref: str, stars: int = 5, text: str = "Great work", **over) -> dict:
    return {"review_id": ref, "stars": stars, "text": text, "reviewer_reviews": 12, "account_age_days": 900,
            "same_day_new_accounts": 0} | over


def body(*reviews, vertical: str = "hvac") -> dict:
    return supplied(vertical=vertical, reviews=list(reviews))


@pytest.fixture
def o(hd):
    return opened(hd)


def test_each_review_gets_a_vetted_reply_or_none(o):
    got = o.ok(run(o, KIND, body(
        review("happy"), review("angry", 1, "I want my $200 back"),
        review("fake", 1, "Awful", reviewer_reviews=1, account_age_days=2, same_day_new_accounts=6))), 201)
    assert found(got) == {"happy": "reply_drafted", "angry": "reply_for_owner", "fake": "suspected_fake"}
    assert all(f["needs_person"] for f in got["result"]["findings"])
    replies = {f["ref"]: f["detail"].get("reply") for f in got["result"]["findings"]}
    assert replies == {"happy": WORDINGS[False, "high"], "angry": WORDINGS[False, "low"], "fake": None}


@pytest.mark.parametrize("vertical", ["dental", "other"])
def test_a_regulated_or_unknown_business_never_confirms_a_visit(o, vertical):
    got = o.ok(run(o, KIND, body(review("r", 3), vertical=vertical)), 201)
    assert got["result"]["findings"][0]["detail"]["reply"] == WORDINGS[True, "mid"]
    assert any("not one we know" in x for x in got["result"]["limits"]) is (vertical == "other")


def test_no_word_of_the_review_is_kept(o):
    o.ok(run(o, KIND, body(review("r", 2, "Doctor Mirabel ruined my crown"))), 201)
    assert "Mirabel" not in str(list(o.svc.log.iter_records())) and "Mirabel" not in str(o.ledger.events)


def test_a_name_has_no_place_in_the_input(o):
    assert run(o, KIND, body(review("r", reviewer_name="Jane Roe"))).status_code == 422
    o.refused(run(o, KIND, body(review("r"), review("r"))), 422, "CHECK_INPUT_INVALID")


@pytest.mark.parametrize("fmt", ["markdown", "html"])
def test_the_document_shows_the_whole_reply(o, fmt):
    cid = o.ok(run(o, KIND, body(review("r", 1, "Slow"))), 201)["check_id"]
    doc = o.ok(report(o, [cid], fmt=fmt), 201)["content"]
    assert WORDINGS[False, "low"] in doc and "None was posted." in doc
