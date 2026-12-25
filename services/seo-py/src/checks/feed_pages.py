"""SEO-C2 (feed_page_check) on supplied pairs of a feed item and what its product page showed."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, StrictBool, StrictStr

import feed_page_check
from checks import Check, CheckInput, Context, NotTheirDomain, Ref, distinct, finding, result
from models import Strict

Text = Annotated[StrictStr, Field(max_length=2000)]
Url = Annotated[StrictStr, Field(max_length=2048)]
EVIDENCE_MAX = 300


class FeedItem(Strict):
    id: Text
    title: Text
    price: Text
    availability: Text
    image_link: Url
    link: Url
    sale_price: Text | None = None
    sale_price_effective_date: Text | None = None


class Block(Strict):
    format: Annotated[StrictStr, Field(max_length=40)]
    text: Annotated[StrictStr, Field(max_length=100_000)]


class Variant(Strict):
    variant_id: Text
    sku: Text
    label: Text
    price_texts: Annotated[list[Text], Field(max_length=20)]
    availability_text: Text | None
    image_url: Url | None


class ProductPage(Strict):
    url: Url
    locale: Annotated[StrictStr, Field(max_length=20)]
    truncated: StrictBool
    title: Text | None
    image_url: Url | None
    og_image: Url | None
    tax_display: Annotated[StrictStr, Field(max_length=40)]
    was_price_text: Text | None
    price_texts: Annotated[list[Text], Field(max_length=20)]
    availability_text: Text | None
    structured_data: Annotated[list[Block], Field(max_length=20)]
    variants: Annotated[list[Variant], Field(max_length=100)]


class Pair(Strict):
    pair_id: Ref
    checked_at: Annotated[StrictStr, Field(max_length=40)]
    feed_item: FeedItem
    page: ProductPage | None


class Input(CheckInput):
    pairs: Annotated[list[Pair], Field(min_length=1, max_length=100)]


def _theirs(url: str, ctx: Context) -> bool:
    try:
        return urlsplit(url).hostname in ctx.domains
    except ValueError:
        return False


def _seen(verdict: feed_page_check.FieldVerdict) -> str:
    read = f"{verdict.reason.replace('_', ' ')}: feed {verdict.feed_value}, page {verdict.page_value}"
    return read if len(read) <= EVIDENCE_MAX else read[:EVIDENCE_MAX - 1] + "…"


def run(body: dict, ctx: Context) -> dict:
    distinct([p["pair_id"] for p in body["pairs"]])
    for p in body["pairs"]:
        if not p["checked_at"].startswith(body["observed_on"] + "T"):
            raise ValueError("a page was captured on another day than the check says")
        if not all(_theirs(u, ctx) for u in [p["feed_item"]["link"], *([p["page"]["url"]] if p["page"] else [])]):
            raise NotTheirDomain
    unread, findings = [], []
    for report in feed_page_check.check(body["pairs"]):
        variant = report.matched_variant and report.matched_variant[:EVIDENCE_MAX]
        wrong = [f for f in report.fields if f.verdict == "mismatch"]
        unsure = {f.field: f.reason.replace("_", " ") for f in report.fields if f.verdict == "needs_review"}
        if wrong:
            findings.append(finding("feed_differs", report.pair_id, differs={f.field: _seen(f) for f in wrong},
                                    not_known=unsure, variant=variant))
        elif unsure:
            unread.append(finding("not_compared", report.pair_id, person=True, not_known=unsure, variant=variant))
    return result(len(body["pairs"]), unread, findings,
                  ["The page is what the supplier of this check captured. It may have changed since."])


CHECK = Check(
    "feed-pages", "Feed against product pages",
    "Whether price, stock, title and picture in the feed are the ones on the product page.", Input, run, {
        "not_compared": ("Not everything could be compared", "Compare the points shown by hand."),
        "feed_differs": ("The feed does not match the page", "Correct the feed or the page, whichever is wrong."),
    })
