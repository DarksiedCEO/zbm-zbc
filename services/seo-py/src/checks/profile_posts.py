"""SEO-L2 (gbp_posts.draft_posts): post drafts for a Google Business Profile from the client's own news and offers.

Drafts only. The module's scheduler needs a proved approval and its publisher always refuses; neither is reached."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, StrictStr

import gbp_posts
from checks import Check, CheckInput, Context, NotTheirDomain, Ref, distinct, finding, result
from models import DOMAIN


class Input(CheckInput):
    domain: Annotated[StrictStr, Field(pattern=DOMAIN)]
    language: Literal["en", "es"]
    vertical: Literal["med_spa", "dental", "personal_injury_law", "hvac", "plumbing", "auto_dealer_service",
                      "restaurant", "insurance_agency", "hotel"]
    local_time: Annotated[StrictStr, Field(pattern=r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$")]
    item_ids: Annotated[list[Ref], Field(min_length=1, max_length=100)]
    items: Annotated[list[dict[StrictStr, object]], Field(min_length=1, max_length=100)]       # the module reads them


def _draft(d: gbp_posts.Draft) -> dict:
    when = [" ".join(x for x in part if x) for part in ((d.start, d.start_time), (d.end, d.end_time))]
    return {"kind": d.kind, "language": d.language, "title": d.title, "text": d.summary,
            "runs": " to ".join(filter(None, when)), "button": [x for x in d.cta or () if x],
            "coupon": d.coupon_code, "terms": d.terms, "link": d.redeem_url,
            "show_from": d.window_start, "show_until": d.window_end}


def run(body: dict, ctx: Context) -> dict:
    if body["domain"] not in ctx.domains:
        raise NotTheirDomain
    if abs((date.fromisoformat(body["local_time"][:10]) - date.fromisoformat(ctx.today)).days) > 1:
        raise ValueError("the business's local time is not now")        # else an ended offer could pass as running
    distinct(body["item_ids"])
    if len(body["item_ids"]) != len(body["items"]) or any("id" in item for item in body["items"]):
        raise ValueError("each item takes its id from item_ids")
    report = gbp_posts.draft_posts({
        "client_id": "check", "vertical": body["vertical"], "language": body["language"],
        "website": f"https://{body['domain']}/", "now": body["local_time"],
        "pack": {"status": "ok", "items": [{"id": i} | item
                                           for i, item in zip(body["item_ids"], body["items"], strict=True)]}})
    findings = [finding("post_drafted", r.item_id, person=True, **_draft(r.draft)) if r.draft else
                finding("not_drafted", r.item_id, person=True, why=r.reason.replace("_", " ")) for r in report.results]
    return result(len(report.results), [], findings,
                  [report.notice, *(f"Before you approve a post: {x}" for x in gbp_posts.APPROVER_CHECKS)])


CHECK = Check(
    "profile-posts", "Posts for your business profile",
    "Draft posts from your own news and offers, in your own words.", Input, run, {
        "post_drafted": ("A post is drafted", "Approve it before it is posted. Nothing was posted."),
        "not_drafted": ("No post was drafted", "Correct the item for the reason shown, or write the post yourself."),
    })
