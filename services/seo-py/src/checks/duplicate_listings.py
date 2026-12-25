"""SEO-L5 (duplicate_listings) on pairs of listings a person suspects are one business listed twice.

Merging or removing a listing is the one mistake here that cannot be taken back, so a pair in which neither side carries
the client's own recorded name is not judged at all."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictInt, StrictStr

import duplicate_listings
import nap
from checks import Check, CheckInput, Context, Ref, distinct, finding, listing_fields, result
from models import Strict


class SideField(Strict):
    field: Literal["name", "street_address", "locality", "region", "postal_code", "telephone", "website"]
    value: Annotated[StrictStr, Field(max_length=300)]


class Side(Strict):
    status: Literal["open", "closed"]
    updated_days_ago: Annotated[StrictInt, Field(ge=0, le=36_500)] | None = None
    fields: Annotated[list[SideField], Field(min_length=1, max_length=7)]


class Pair(Strict):
    pair_id: Ref
    first: Side
    second: Side


class Input(CheckInput):
    pairs: Annotated[list[Pair], Field(min_length=1, max_length=50)]


def _listing(side: dict) -> dict:
    return listing_fields(side["fields"]) | {"status": side["status"],
                                             "last_owner_update_days_ago": side["updated_days_ago"]}


def run(body: dict, ctx: Context) -> dict:
    own = nap.loose(nap.name_key(ctx.facts("name")["name"]))
    distinct([p["pair_id"] for p in body["pairs"]])
    unread, findings, apart = [], [], {}
    for pair in body["pairs"]:
        ref, a, b = pair["pair_id"], _listing(pair["first"]), _listing(pair["second"])
        if own not in {nap.loose(nap.name_key(x.get("name"))) for x in (a, b)}:
            unread.append(finding("not_this_business", ref, person=True))
            continue
        v = duplicate_listings.check({"pair_id": ref, "listing_a": a, "listing_b": b})
        match v.action:
            case "leave_both":
                apart[ref] = v.reason.replace("_", " ")
            case "merge_or_remove_duplicate":
                findings.append(finding("duplicate", ref))
            case "mark_old_listing_moved":
                old = {"a": "first", "b": "second"}.get(v.old_listing)
                findings.append(finding("moved", ref, person=old is None, old_listing=old))
            case "owner_review":
                findings.append(finding("may_be_duplicate", ref, person=True, reason=v.reason.replace("_", " ")))
            case _:
                unread.append(finding("unreadable", ref, person=True, reason=v.reason.replace("_", " ")))
    limits = ["Only the supplied pairs were compared. No directory was searched for further duplicates."]
    if apart:
        limits.append("Two separate listings, to be left alone: "
                      + "; ".join(f"{ref} ({why})" for ref, why in apart.items()) + ".")
    return result(len(body["pairs"]), unread, findings, limits)


CHECK = Check(
    "duplicate-listings", "Duplicate listings",
    "Whether two listings show the same business twice, or its old address after a move.", Input, run, {
        "not_this_business": ("Neither listing carries the recorded business name",
                              "Look at the pair: nothing is proposed for a business that may be someone else's."),
        "unreadable": ("The pair could not be judged", "Complete the listing details and check the pair again."),
        "duplicate": ("The same business is listed twice",
                      "Prove ownership of both listings, then ask the platform to merge them."),
        "moved": ("An old address is still listed", "Mark the old listing as moved. Do not delete it."),
        "may_be_duplicate": ("The two may be one business", "Decide whether they are, before anything is merged."),
    })
