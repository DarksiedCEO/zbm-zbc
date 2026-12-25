"""SEO-X4 (redirect_planner) on a supplied crawl: broken addresses, chains, loops and a one-hop redirect map.

Every old and new address must be on a site registered to this client; where an old address leads is evidence and may be
anywhere. An address that looks like personal data is judged but not kept."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import unquote, urlsplit

from pydantic import Field, StrictInt, StrictStr

import redirect_planner
from agents.prompt_guard import personal_data
from checks import FINDINGS_MAX, Check, CheckInput, Context, NotTheirDomain, finding, result
from models import Strict

Url = Annotated[StrictStr, Field(min_length=1, max_length=2048)]
Key = Annotated[StrictStr, Field(min_length=1, max_length=256)]
NOT_JUDGED = ("crawl_unusable", "no_content_key")
WITHHELD = "withheld: looks like personal data"


class Page(Strict):
    url: Url
    key: Key | None = None


class NewPage(Strict):
    url: Url
    key: Key


class Seen(Page):
    status: Annotated[StrictInt, Field(ge=100, le=999)] | None
    location: Annotated[StrictStr, Field(max_length=2048)] | None = None


class Input(CheckInput):
    old_pages: Annotated[list[Page], Field(min_length=1, max_length=FINDINGS_MAX)]      # one finding each at most
    new_pages: Annotated[list[NewPage], Field(max_length=1000)]
    crawl: Annotated[list[Seen], Field(max_length=2000)]


def _kept(url: str) -> str:
    return WITHHELD if personal_data(unquote(url)) else url


def run(body: dict, ctx: Context) -> dict:
    for page in body["old_pages"] + body["new_pages"]:
        url = redirect_planner.canonical(page["url"])
        if url is None:
            raise ValueError("an address is not an absolute http(s) URL")
        if urlsplit(url).hostname not in ctx.domains:
            raise NotTheirDomain
    plan = redirect_planner.plan({"site_id": "site", "old_urls": body["old_pages"], "new_urls": body["new_pages"],
                                  "crawl": body["crawl"]})
    ref = {page["url"]: f"old-{n}" for n, page in enumerate(body["old_pages"], 1)}
    unread, findings = [], []
    for v in plan.urls:
        detail = {"address": _kept(v.old_url), "now": v.state.replace("_", " "), "hops": len(v.hops)}
        if v.action == "redirect":
            findings.append(finding(v.reason, ref[v.old_url], redirect_to=_kept(v.target), **detail))
        elif v.action == "person":
            (unread if v.reason in NOT_JUDGED else findings).append(
                finding(v.reason, ref[v.old_url], person=True, **detail))
    return result(len(plan.urls), unread, findings,
                  ["Only the supplied addresses were judged. An address nobody listed is not covered.",
                   "The redirects are a proposal. None was set."])


_SET = "Send it to the address shown with one permanent redirect."
CHECK = Check(
    "redirects", "Redirects and broken addresses",
    "Whether old addresses still reach the same content in one step.", Input, run, {
        "crawl_unusable": ("The address could not be judged", "Crawl it again: there is no usable answer for it."),
        "no_content_key": ("What the address used to show is not known", "State what it showed, then check it again."),
        "inventory_conflict": ("A listed page does not answer as expected", "Repair the page or correct the list."),
        "source_is_live_page": ("The address now shows another page", "Decide which content belongs here."),
        "no_matching_page": ("No new page carries this content", "Choose a page with the same content, or let it go. "
                                                                 "Do not send it to the home page."),
        "ambiguous_target": ("Several new pages carry this content", "Choose the one page it should lead to."),
        "target_not_live": ("The matching new page does not answer", "Publish or repair the new page first."),
        "fix_404": ("The address is broken", _SET),
        "fix_broken_redirect": ("The address redirects to a broken page", _SET),
        "fix_soft_404": ("The address shows other content", _SET),
        "collapse_chain": ("The address redirects more than once", _SET),
        "break_loop": ("The address redirects in a circle", _SET),
        "make_permanent": ("The redirect is only temporary", _SET),
        "migrate": ("The old page still answers beside the new one", _SET),
        "retarget": ("The redirect leads to other content", _SET),
    })
