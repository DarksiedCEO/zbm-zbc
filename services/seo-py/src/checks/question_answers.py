"""SEO-L3 (ask_readiness): do the business's own public sources answer what customers ask, and do they agree.

The sources arrive already tagged with the topic each sentence states; no extractor exists here, so the tags are the
supplier's reading. Of reviews and pages only the ids that bear on a question are kept."""

from __future__ import annotations

import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, StrictInt, StrictStr

import ask_readiness
from checks import Check, CheckInput, Context, NotTheirDomain, finding, result

_ID = re.compile(r"[a-z0-9][a-z0-9:_-]{0,127}")


class Input(CheckInput):
    timezone: Literal["America/Los_Angeles", "America/Phoenix", "America/Denver", "America/Chicago",
                      "America/New_York"]
    stale_after_days: Annotated[StrictInt, Field(ge=30, le=730)] = 365
    questions: Annotated[list[dict[StrictStr, StrictStr]], Field(min_length=1, max_length=64)]
    sources: dict[StrictStr, dict[StrictStr, object]]       # the module's own strict reader judges their shape


def _pages(sources: dict) -> list:
    pages = sources.get("website", {}).get("pages", [])
    return [p for p in pages if isinstance(p, dict)] if isinstance(pages, list) else []


def run(body: dict, ctx: Context) -> dict:
    report = ask_readiness.assess({
        "business_id": "check", "timezone": body["timezone"], "as_of": body["observed_on"],
        "stale_after_days": body["stale_after_days"], "questions": body["questions"], "sources": body["sources"]})
    if any(urlsplit(p["url"]).hostname not in ctx.domains for p in _pages(body["sources"])):
        raise NotTheirDomain
    unread, findings = [], []
    for v in report.verdicts:
        if not all(_ID.fullmatch(i) for i in (v.question_id, *v.cited)):
            raise ValueError("an id is not a plain one")
        if v.fix is None:
            continue
        found = finding(v.verdict, v.question_id, person=True, topic=v.topic, why=v.reason.replace("_", " "),
                        stated_in=list(v.cited), look_at=list(v.fix.targets), priority=v.fix.priority,
                        answer_to_use=v.fix.fact, answer_from=v.fix.fact_from,
                        next_step=v.fix.action.replace("_", " "))
        (unread if v.verdict == "needs_review" else findings).append(found)
    return result(len(report.verdicts), unread, findings, [report.notice])


CHECK = Check(
    "question-answers", "Answers to customer questions",
    "Whether your profile, website and FAQ answer common questions, and whether they agree.", Input, run, {
        "needs_review": ("The answer could not be judged", "Look at the sources named."),
        "conflicting": ("Your sources disagree", "Decide which answer is right, then correct the others."),
        "unsafe": ("Only reviews answer this", "State the answer yourself on your profile or website."),
        "stale": ("The answer is old", "Confirm it, then update it."),
        "missing": ("Nothing answers this", "Add the answer to your profile or website."),
    })
