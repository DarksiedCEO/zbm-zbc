"""SEO-L7 (review_responder) on public reviews: one vetted wording per review, for the owner to approve.

No name is taken in and no word of a review is kept: a draft depends on the stars and the kind of business only."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictInt, StrictStr

import review_responder
from checks import Check, CheckInput, Context, Ref, distinct, finding, result
from models import Strict

Count = Annotated[StrictInt, Field(ge=0, le=1_000_000)]


class Review(Strict):
    review_id: Ref
    stars: Annotated[StrictInt, Field(ge=1, le=5)]
    text: Annotated[StrictStr, Field(max_length=5000)]
    reviewer_reviews: Count
    account_age_days: Count
    same_day_new_accounts: Count


class Input(CheckInput):
    vertical: Literal["med_spa", "dental", "personal_injury_law", "hvac", "plumbing", "auto_dealer_service",
                      "restaurant", "insurance_agency", "other"]
    reviews: Annotated[list[Review], Field(min_length=1, max_length=100)]


def run(body: dict, _ctx: Context) -> dict:
    distinct([r["review_id"] for r in body["reviews"]])
    drafts = review_responder.draft_all([{
        "review_id": r["review_id"], "stars": r["stars"], "text": r["text"], "vertical": body["vertical"],
        "reviewer": {"review_count": r["reviewer_reviews"], "account_age_days": r["account_age_days"]},
        "same_day_reviews_from_new_accounts": r["same_day_new_accounts"]} for r in body["reviews"]])
    unread, findings = [], []
    for d in drafts:
        if d.flag_suspected_fake:
            findings.append(finding("suspected_fake", d.review_id, person=True))
        elif d.reply is None:
            unread.append(finding("unreadable", d.review_id, person=True))
        else:
            findings.append(finding("reply_for_owner" if d.route_to_owner else "reply_drafted", d.review_id,
                                    person=True, reply=d.reply))
    limits = ["Every reply needs the owner's approval. None was posted.",
              "The sign that a review asks for money comes from a word list. It can miss one."]
    if any("unknown_vertical_treated_as_regulated" in d.notes for d in drafts):
        limits.append("The kind of business is not one we know, so the most careful wording was used.")
    return result(len(drafts), unread, findings, limits)


CHECK = Check(
    "review-replies", "Replies to reviews", "A short, neutral reply for each public review, ready for your approval.",
    Input, run, {
        "unreadable": ("The review could not be read", "Answer it yourself."),
        "suspected_fake": ("The review may be fake", "Do not reply. Ask the platform to look at it."),
        "reply_for_owner": ("The review may ask for money or threaten a claim",
                            "Read it yourself before you approve the reply."),
        "reply_drafted": ("A reply is drafted", "Approve it before it is posted."),
    })
