"""SEO-X3 (schema_markup.validate) on the structured data pages already carry, beside what those pages show.

Only the validator is reached. Writing new markup needs the client's facts from the canonical record and what the page
shows from a page reader, and goes live through SEO-X1; none of the three is connected."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, StrictStr

import schema_markup
from checks import ITEMS_MAX, Check, CheckInput, Context, NotTheirDomain, Ref, distinct, finding, result
from models import Strict

PLACE_MAX = 200


class Page(Strict):
    page_id: Ref
    url: Annotated[StrictStr, Field(max_length=2048)]
    scripts: Annotated[list[Annotated[StrictStr, Field(max_length=100_000)]], Field(min_length=1, max_length=20)]
    visible: dict[StrictStr, object] | None = None         # the module's own strict reader judges its shape


class Input(CheckInput):
    pages: Annotated[list[Page], Field(min_length=1, max_length=ITEMS_MAX // 20)]      # one finding a script


def _points(verdict: schema_markup.ScriptVerdict) -> list[str]:
    return [f.code.replace("_", " ") + (" at " + "/".join(map(str, f.path))[:PLACE_MAX] if f.path else "")
            for f in verdict.findings]


def run(body: dict, ctx: Context) -> dict:
    name = ctx.facts("name")["name"]
    distinct([p["page_id"] for p in body["pages"]])
    scripts, unread, findings = 0, [], []
    for page in body["pages"]:
        if urlsplit(page["url"]).hostname not in ctx.domains:
            raise NotTheirDomain
        for v in schema_markup.validate(page["scripts"], page["visible"], [name], page["url"]):
            scripts += 1
            ref = f"{page['page_id']}/{v.index + 1}"
            if v.verdict == "invalid":
                findings.append(finding("markup_wrong", ref, points=_points(v)))
            elif page["visible"] is None:
                unread.append(finding("page_not_seen", ref, person=True, points=_points(v)))
            elif v.verdict == "needs_review":
                findings.append(finding("markup_review", ref, person=True, points=_points(v)))
    return result(scripts, unread, findings,
                  ["Only the supplied markup was read. A page without markup was not looked for.",
                   "Star ratings are never passed automatically. A person checks each one."])


CHECK = Check(
    "structured-data", "Structured data",
    "Whether the machine-readable data on a page is valid and says only what visitors can see there.", Input, run, {
        "page_not_seen": ("The markup could not be compared with the page", "Supply what the page shows."),
        "markup_wrong": ("The markup is wrong", "Correct or remove it. It can cost you search features."),
        "markup_review": ("The markup needs a look", "Decide each point shown."),
    })
