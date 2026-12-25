"""SEO-C1 (feed_validator) on supplied product-feed rows, beside the store's own catalog when it is supplied."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

import feed_validator
from checks import FINDINGS_MAX, Check, CheckInput, Context, finding, result
from models import Strict

Text = Annotated[StrictStr, Field(max_length=6000)]
Id = Annotated[StrictStr, Field(min_length=1, max_length=256)]


class Variant(Strict):
    offer_id: Id
    price: Annotated[StrictStr, Field(max_length=64)]
    barcode: Annotated[StrictStr, Field(max_length=64)] = ""
    inventory_quantity: StrictInt
    inventory_policy: Literal["deny", "continue"]
    inventory_tracked: StrictBool


class Product(Strict):
    product_id: Id
    condition: Literal["new", "used", "refurbished"] = "new"
    variants: Annotated[list[Variant], Field(min_length=1, max_length=100)]


class Issue(Strict):
    id: Id
    severity: Literal["error", "warning"]
    code: Annotated[StrictStr, Field(max_length=100)]


class Input(CheckInput):
    as_of: Annotated[StrictStr, Field(max_length=40)]
    target_country: Annotated[StrictStr, Field(pattern=r"^[A-Z]{2}$")]
    currency: Annotated[StrictStr, Field(pattern=r"^[A-Z]{3}$")]
    account_shipping: StrictBool | None = None
    rows: Annotated[list[Annotated[dict[StrictStr, Text | list[Text]], Field(max_length=100)]],
                    Field(min_length=1, max_length=FINDINGS_MAX)]                       # one finding each at most
    catalog: Annotated[list[Product], Field(max_length=1000)] | None = None
    merchant_issues: Annotated[list[Issue], Field(max_length=1000)] | None = None


def run(body: dict, _ctx: Context) -> dict:
    if not body["as_of"].startswith(body["observed_on"] + "T"):
        raise ValueError("the feed's moment is not on the day it was observed")
    catalog, issues = body["catalog"], body["merchant_issues"]
    report = feed_validator.validate({
        "as_of": body["as_of"], "target_country": body["target_country"], "currency": body["currency"],
        "account_shipping": body["account_shipping"], "rows": body["rows"],
        "catalog": {"status": "unavailable"} if catalog is None else {"status": "ok", "products": catalog},
        "diagnostics": None if issues is None else {"status": "ok", "issues": issues}})
    unread, findings = [], []
    for p in report.products:
        ref = f"row-{p.row}"
        if p.errors:
            findings.append(finding("feed_error", ref, item=p.offer_id, fix=[f.text for f in p.errors],
                                    also_check=[f.text for f in p.reviews]))
        elif catalog is None:
            unread.append(finding("half_checked", ref, person=True, item=p.offer_id))
        elif p.reviews:
            findings.append(finding("feed_review", ref, person=True, item=p.offer_id,
                                    check=[f.text for f in p.reviews]))
    limits = ["Only the supplied rows were read. A double id in another part of the feed is not seen.",
              "The feed was not compared with the live product pages, and nothing was submitted to Google."]
    if catalog is None:
        limits.append("No store catalog was supplied, so prices, stock and product codes are not confirmed.")
    if issues is None:
        limits.append("Google Merchant Center's own findings were not supplied.")
    return result(len(report.products), unread, findings, limits)


CHECK = Check(
    "shopping-feed", "Shopping feed",
    "Whether product-feed rows follow Google's product data specification and agree with the store's catalog.",
    Input, run, {
        "half_checked": ("The row is only half checked", "Supply the store catalog, then check it again."),
        "feed_error": ("The row has an error", "Correct it as shown before the feed is submitted."),
        "feed_review": ("The row needs a look", "Decide each point shown. The rules do not settle it."),
    })
