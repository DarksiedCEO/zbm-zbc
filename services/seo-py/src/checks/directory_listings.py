"""SEO-L4 (citation_audit) on a client's directory listings, against the client's own canonical record."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictStr

import citation_audit
from checks import Check, CheckInput, Context, Ref, distinct, finding, listing_fields, result
from models import Strict

FACTS = ("name", "street_address", "locality", "region", "postal_code", "telephone")
REVIEW = ("name_needs_review", "address_needs_review")
LISTING_TO_RECORD = {"name": "name", "street": "street_address", "city": "locality", "state": "region",
                     "zip": "postal_code", "phone": "telephone", "status": "status"}


class ListingField(Strict):
    field: Literal["name", "street_address", "locality", "region", "postal_code", "telephone"]
    value: Annotated[StrictStr, Field(max_length=200)]


class Listing(Strict):
    listing_id: Ref
    status: Literal["open", "closed"]
    fields: Annotated[list[ListingField], Field(min_length=1, max_length=6)]


class Input(CheckInput):
    business_open: StrictBool
    listings: Annotated[list[Listing], Field(min_length=1, max_length=100)]


def run(body: dict, ctx: Context) -> dict:
    facts = ctx.facts(*FACTS)
    distinct([x["listing_id"] for x in body["listings"]])
    canonical = listing_fields([{"field": k, "value": v} for k, v in facts.items()]) | {"open": body["business_open"]}
    verdicts = citation_audit.audit({"canonical": canonical, "listings": [
        {"citation_id": x["listing_id"], "status": x["status"], **listing_fields(x["fields"])}
        for x in body["listings"]]})
    unread = [finding("unreadable", v.citation_id, person=True) for v in verdicts if v.verdict == "unreadable"]
    faults = [finding(v.verdict, v.citation_id, person=v.verdict in REVIEW,
                      differs=[LISTING_TO_RECORD.get(d, d) for d in v.differences],
                      proposed={LISTING_TO_RECORD[k]: x for k, x in v.proposed.items()})
              for v in verdicts if v.verdict not in ("correct", "unreadable")]
    limits = ["Website addresses are not compared: the business record does not hold one."]
    if stale := ctx.stale(*FACTS):
        limits.append("These facts in the business record have not been confirmed for 180 days: " + ", ".join(stale)
                      + ". Confirm them before correcting a listing.")
    return result(len(verdicts), unread, faults, limits)


CHECK = Check(
    "directory-listings", "Directory listings",
    "Whether directory listings show the name, address, phone number and open status in your own business record.",
    Input, run, {
        "unreadable": ("The listing could not be judged", "Look at the listing: its name, street or phone number is "
                                                          "missing or unreadable."),
        "closed_listing": ("An open business is shown as closed", "Ask the directory to mark it open."),
        "wrong_status": ("A closed business is shown as open", "Ask the directory to mark it closed."),
        "wrong_name": ("Wrong business name", "Correct the name to the one in your record."),
        "wrong_address": ("Wrong address", "Correct the address to the one in your record."),
        "wrong_phone": ("Wrong phone number", "Correct the phone number to the one in your record."),
        "name_needs_review": ("The name is written differently", "Decide whether this spelling is acceptable."),
        "address_needs_review": ("The address may be written differently", "Decide whether this is the same address."),
    })
