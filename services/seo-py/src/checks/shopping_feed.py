"""SEO-C1 (feed_validator) on supplied product-feed rows, beside the store's own catalog when it is supplied."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

import feed_validator
from checks import ITEMS_MAX, Check, CheckInput, Context, finding, result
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
                    Field(min_length=1, max_length=ITEMS_MAX)]                          # one finding each at most
    catalog: Annotated[list[Product], Field(max_length=1000)] | None = None
    merchant_issues: Annotated[list[Issue], Field(max_length=ITEMS_MAX)] | None = None


def _said(points: tuple) -> list[str]:
    return [f"{p.attribute.replace('_', ' ')}: {p.text}" for p in points]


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
        said = {"item": p.offer_id, "check": _said(p.reviews), "note": _said(p.notices)}
        if p.errors:
            findings.append(finding("feed_error", ref, fix=_said(p.errors), **said))
        elif report.status == "degraded":
            unread.append(finding("half_checked", ref, person=True, **said))
        elif p.reviews:
            findings.append(finding("feed_review", ref, person=True, **said))
        elif p.notices:
            findings.append(finding("feed_note", ref, **said))
    supplied = {p.offer_id for p in report.products}
    elsewhere = [finding("issue_elsewhere", f"issue-{n}", person=True, item=x["id"], severity=x["severity"],
                         google_code=x["code"])
                 for n, x in enumerate(issues or [], 1) if x["id"] not in supplied]
    if len(elsewhere) != report.unmatched_diagnostics:
        raise ValueError("Google's issues cannot be placed")
    limits = ["Only the supplied rows were read. The same id used twice in different parts of a feed is not "
              "seen.",
              "The feed was not compared with the live product pages, and nothing was submitted to Google."]
    if catalog is None:
        limits.append("No store catalog was supplied, so prices, stock and product codes are not confirmed.")
    if issues is None:
        limits.append("Google Merchant Center's own findings were not supplied.")
    return result(len(report.products), unread, findings, limits, elsewhere)


CHECK = Check(
    "shopping-feed", "Shopping feed",
    "Whether product-feed rows follow Google's product data specification and agree with the store's catalog.",
    Input, run, {
        "half_checked": ("The row is only half checked", "Supply the store catalog, then check it again."),
        "feed_error": ("The row has an error", "Correct it as shown before the feed is submitted."),
        "feed_note": ("The row is correct, with a note", "Read the note. It may need nothing."),
        "issue_elsewhere": ("Google reports an issue about an item that is not among the supplied rows",
                            "Check the part of the feed that holds this item. It is not an error of these rows."),
        "feed_review": ("The row needs a look", "Decide each point shown. The rules do not settle it."),
    })
