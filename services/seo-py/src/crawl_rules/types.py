"""The interface of ``crawl_rules``: what goes in, what comes out, and the rules it knows."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

CONTRACT = "arachne.v2"
VERSION = "seo-crawl-rules/1"
# The limits that ``judge`` uses unless it is told others.
PAGES_MAX = 20  # pages listed in one finding; ``more`` counts the rest
FINDINGS_MAX = 50  # findings of one rule; ``Looked.not_listed`` counts the rest
EXAMPLES_MAX = 5
Record = Mapping[str, Any]
Records = Iterable[Record]

# rule -> (title, one plain instruction). The order is what usually costs a small business most.
RULES: dict[str, tuple[str, str]] = {
    "tel_dead": ("Tap-to-call link does not call the number shown", "Make the link call the number the page shows."),
    "form_dead": ("Form that reaches nobody", "Give the form a working address, then send one test message."),
    "redirect_loop": ("Address that redirects in a circle", "Send the address to one page that exists."),
    "broken_link": ("Link to a page that is gone", "Link to the page that replaced it, or take the link out."),
    "soft_404": ("Missing page that answers as if it existed",
                 "Let the address answer 404 or 410, or send it to the page that replaced it."),
    "nap_mismatch": ("Name, address or phone that is not the business's own", "Put the business's own details there."),
    "broken_asset": ("Picture, style or script that is gone", "Restore the file or take it out of the page."),
    "canonical_noindex_conflict": ("Page whose noindex and canonical say two different things",
                                   "Please decide which you want: noindex takes the page out of search, the canonical lets the "
                                   "other page stand for it."),
    "canonical_target_bad": ("Canonical that leads to no page", "Name the address of the live page."),
    "canonical_multiple": ("Canonicals that disagree", "Keep one canonical, in the page or in the header."),
    "js_only_content": ("Content that is there only after scripts ran", "Send the main text with the page itself."),
    "robots_blocks_asset": ("Style or script that robots.txt forbids", "Allow the file in robots.txt."),
    "bot_content_differs": ("Our crawler and a browser are served different pages",
                            "Serve the same content to both; check firewall and app settings first."),
    "orphan_page": ("Page that no other page links to", "Link to it from a page that fits, or drop it from the sitemap."),
    "slow_page": ("Slow answer from the server", "Ask the host or developer why the server needs so long for it."),
    "schema_mismatch": ("Price in the markup is not the price shown", "Make the markup carry the price the page shows."),
    "duplicate_page": ("Pages with the same text", "Keep one, and send the others to it or name it as their canonical."),
    "title_duplicate": ("Pages that share one title", "Give each page a title that says what only it offers."),
    "thin_page": ("Page that offers next to nothing", "Write what a visitor needs there, or take the page out."),
    "schema_incomplete": ("Offer in the markup without a price", "Add the price and currency to the markup."),
    "title_multiple": ("More than one title in a page", "Keep one title."),
    "hreflang_bad_code": ("Language code that search engines do not read", "Use a valid code, such as en-GB for British English."),
    "hreflang_no_return": ("Language version that is not named back", "Let both pages name each other."),
    "hreflang_target_bad": ("Language version that is gone", "Name the live page, or take the entry out."),
    "description_multiple": ("Descriptions that disagree on one page", "Keep one description."),
    "description_duplicate": ("Pages that share one description", "Describe on each page what only it offers."),
    "broken_external_link": ("Link to a page of another site that is gone", "Link to a live page, or take the link out."),
}

# rule -> what a present agent of this service says about the same fault, as (agent, finding code). Where a crawl is judged
# by these rules, switch those findings off for it, or the client reads one fault twice.
OVERLAPS: dict[str, tuple[tuple[str, str], ...]] = {
    "redirect_loop": (("selene", "PAGE_UNREACHABLE"),),  # its detail fetch_state TOO_MANY_REDIRECTS only
    "broken_link": (("selene", "PAGE_HTTP_ERROR"),),  # status 404 and 410 only; 5xx stays with Selene
    "nap_mismatch": (("entity_check", "ENTITY_FIELD_MISMATCH"),),
    "canonical_noindex_conflict": (("selene", "NOINDEX_CANONICAL_CONFLICT"),),
    "canonical_target_bad": (("selene", "CANONICAL_TARGET_NOT_200"),),
    "canonical_multiple": (("selene", "CANONICAL_MULTIPLE"),),
    "js_only_content": (("roman", "LITTLE_TEXT_IN_RAW_HTML"),),
    "bot_content_differs": (("selene", "BOT_DIFFERENTIAL"),),
    "thin_page": (("roman", "LITTLE_TEXT_IN_RAW_HTML"),),
}


class RecordError(ValueError):
    """The records do not follow the contract. Nothing was judged."""


@dataclass(frozen=True, slots=True)
class Place:
    street: str
    city: str
    region: str
    postcode: str = ""


@dataclass(frozen=True, slots=True)
class Client:
    """What the business says about itself. Give every name it trades under, every location, and every number that
    reaches it, call-tracking numbers included. What is left empty is not judged."""
    names: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    places: tuple[Place, ...] = ()


@dataclass(frozen=True, slots=True)
class Finding:
    """One cause. ``url`` is the address to put right; ``pages`` are the pages where it shows (``url`` itself left out).
    ``more`` says how many further pages show it. ``proof`` is quoted from the site: untrusted text, already cut short, to
    be escaped like any crawled text."""
    rule: str
    url: str
    wrong: str
    proof: tuple[str, ...]
    do: str
    pages: tuple[str, ...] = ()
    more: int = 0


@dataclass(frozen=True, slots=True)
class NotJudged:
    """``count`` items a rule could not judge for one reason; ``examples`` are a few of their addresses."""
    rule: str
    reason: str
    count: int
    examples: tuple[str, ...] = ()


class State(StrEnum):
    FOUND = "FOUND"
    NONE_FOUND = "NONE_FOUND"  # the crawl was complete and every item was judged
    PARTLY = "PARTLY"  # nothing found in what was judged, but not everything was
    NOT_JUDGED = "NOT_JUDGED"


@dataclass(frozen=True, slots=True)
class Looked:
    rule: str
    state: State
    judged: int  # pages, links, files or offers, whatever the rule looks at
    not_judged: int
    found: int  # causes, listed or not
    not_listed: int  # causes beyond the limit


@dataclass(frozen=True, slots=True)
class Result:
    """``looked`` has one row for every rule in ``RULES``, in that order; FOUND may still have items not judged."""
    version: str
    findings: tuple[Finding, ...]
    not_judged: tuple[NotJudged, ...]
    looked: tuple[Looked, ...]
