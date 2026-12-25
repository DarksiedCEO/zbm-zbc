"""SEO-C3 (ai_crawler_gate) on supplied observations: can the AI crawlers the owner wants reach the site.

Only what a real crawler's own request met proves access; an answer that is missing or was got under a borrowed name
leaves that crawler unjudged. Reasons and blocked paths are kept, never headers or the text of robots.txt."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictInt, StrictStr

import ai_crawler_gate
from checks import Check, CheckInput, Context, NotTheirDomain, distinct, finding, result
from models import DOMAIN, Strict

Status = Annotated[StrictInt, Field(ge=200, le=599)]
Headers = Annotated[dict[StrictStr, StrictStr], Field(max_length=64)]


class Robots(Strict):
    status: Status
    redirects: Annotated[StrictInt, Field(ge=0, le=20)] = 0
    text: Annotated[StrictStr, Field(max_length=100_000)] | None = None


class Answer(Strict):
    status: Status
    headers: Headers = {}


class Probe(Answer):
    identity: Literal["verified", "spoofed"]


class Rule(Strict):
    layer: Literal["cdn", "waf", "bot_fight"]
    rule_id: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    action: Literal["block", "challenge", "js_challenge", "managed_challenge", "allow", "skip", "log"]


class Crawler(Strict):
    name: Literal["OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot", "Bingbot"]
    want: Literal["allow", "block"]
    probe: Probe | None = None
    edge: Annotated[list[Rule], Field(max_length=64)] | None = None


class Input(CheckInput):
    domain: Annotated[StrictStr, Field(pattern=DOMAIN)]
    paths: Annotated[list[Annotated[StrictStr, Field(max_length=256)]], Field(min_length=1, max_length=8)]
    robots: Robots | None = None
    baseline: Answer | None = None
    crawlers: Annotated[list[Crawler], Field(min_length=1, max_length=5)]


def run(body: dict, ctx: Context) -> dict:
    if body["domain"] not in ctx.domains:
        raise NotTheirDomain
    distinct([c["name"] for c in body["crawlers"]])
    asked = {c["name"]: {"want": c["want"]} | ({} if c["name"] in ai_crawler_gate.POLICY_ONLY else
                                               {"probe": c["probe"], "edge": c["edge"]}) for c in body["crawlers"]}
    report = ai_crawler_gate.evaluate({"config_id": "check", "paths": body["paths"], "robots": body["robots"],
                                       "baseline": body["baseline"], "crawlers": asked})
    unread, findings = [], []
    for v in report.verdicts:
        detail = {"reasons": [r.replace("_", " ") for r in v.reasons], "blocked_paths": list(v.blocked_paths)}
        if v.finding == "person_checks":
            unread.append(finding("not_known", v.crawler, person=True, **detail))
        elif v.finding != "ok":
            findings.append(finding(v.finding, v.crawler, change_in=list(v.handoff.layers), **detail))
        if v.notes:
            findings.append(finding("crawler_note", v.crawler, person=True, note=list(v.notes)))
    return result(len(report.verdicts), unread, findings,
                  [f"Only these paths of {body['domain']} were judged: {', '.join(body['paths'])}.",
                   "Being reachable does not mean being cited."])


CHECK = Check(
    "ai-crawlers", "Access for AI crawlers",
    "Whether the AI search crawlers you want can reach your pages, and whether those you do not want are kept out.",
    Input, run, {
        "not_known": ("Not known for this crawler", "Supply what is missing, then check again."),
        "crawler_note": ("Another crawler decides here", "Read the note, then decide whether to open that crawler too."),
        "blocked_but_wanted": ("A crawler you want is blocked", "Open the place shown for this crawler."),
        "reachable_but_unwanted": ("A crawler you do not want can get in", "Close the place shown for this crawler."),
    })
