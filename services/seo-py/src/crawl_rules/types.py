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
    "server_error": ("Page that the server fails to send", "Have the host or developer find out why the server fails on it."),
    "broken_link": ("Link to a page that is gone", "Link to the page that replaced it, or take the link out."),
    "soft_404": ("Missing page that answers as if it existed",
                 "Let the address answer 404 or 410, or send it to the page that replaced it."),
    "nap_mismatch": ("Name, address or phone that is not the business's own", "Put the business's own details there."),
    "broken_asset": ("Picture, style or script that is gone", "Restore the file or take it out of the page."),
    "sitemap_noindex": ("Page in the sitemap that asks to be left out of search",
                        "Please decide which you want: take noindex off the page, or the page out of the sitemap."),
    "robots_blocks_listed": ("Page in the sitemap that robots.txt forbids",
                             "Please decide which you want: allow the page in robots.txt, or take it out of the sitemap."),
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
    "crawl_trap": ("Links that make new addresses without end",
                   "Let these links stop, or forbid their pattern in robots.txt."),
    "slow_page": ("Slow answer from the server", "Ask the host or developer why the server needs so long for it."),
    "schema_mismatch": ("Price in the markup is not the price shown", "Make the markup carry the price the page shows."),
    "duplicate_page": ("Pages with the same text", "Keep one, and send the others to it or name it as their canonical."),
    "title_missing": ("Page without a title", "Give the page a title that says what it offers."),
    "title_duplicate": ("Pages that share one title", "Give each page a title that says what only it offers."),
    "thin_page": ("Page that offers next to nothing", "Write what a visitor needs there, or take the page out."),
    "huge_page": ("Page whose HTML is too large", "Take pictures and data out of the HTML and load them as files."),
    "schema_incomplete": ("Product in the markup without its name or price", "Add the name, price and currency to the markup."),
    "schema_unparsable": ("Structured data that cannot be read", "Correct the JSON, or have the app that writes it do so."),
    "title_multiple": ("More than one title in a page", "Keep one title."),
    "redirect_chain": ("Several redirects in a row", "Send the first address straight to the last."),
    "sitemap_unreadable": ("Sitemap file that cannot be read", "Have the file made again as valid XML."),
    "sitemap_bad_url": ("Address in the sitemap that is no page", "List the live address, or take the entry out."),
    "robots_sitemap_dead": ("robots.txt names a sitemap that is gone", "Name the sitemap that exists."),
    "h1_missing": ("Page without a main heading", "Mark the page's main heading as h1."),
    "hreflang_bad_code": ("Language code that search engines do not read", "Use a valid code, such as en-GB for British English."),
    "hreflang_no_return": ("Language version that is not named back", "Let both pages name each other."),
    "hreflang_target_bad": ("Language version that is gone", "Name the live page, or take the entry out."),
    "description_missing": ("Page without a description", "Describe in a sentence or two what the page offers."),
    "description_multiple": ("Descriptions that disagree on one page", "Keep one description."),
    "description_duplicate": ("Pages that share one description", "Describe on each page what only it offers."),
    "broken_external_link": ("Link to a page of another site that is gone", "Link to a live page, or take the link out."),
}

# rule -> what a present agent of this service says about the same fault, as (agent, finding code). Where a crawl is judged
# by these rules, switch those findings off for it, or the client reads one fault twice.
OVERLAPS: dict[str, tuple[tuple[str, str], ...]] = {
    "redirect_loop": (("selene", "PAGE_UNREACHABLE"),),  # its detail fetch_state TOO_MANY_REDIRECTS only
    "server_error": (("selene", "PAGE_HTTP_ERROR"),),  # status 500 and above
    "broken_link": (("selene", "PAGE_HTTP_ERROR"),),  # status 404 and 410
    "sitemap_bad_url": (("selene", "PAGE_HTTP_ERROR"), ("selene", "REDIRECTED")),
    "sitemap_noindex": (("selene", "NOINDEX"),),
    "robots_blocks_listed": (("delia", "SITEMAP_LISTS_ROBOTS_BLOCKED_URL"), ("selene", "ROBOTS_BLOCKS_SEARCH_CRAWLER")),
    "sitemap_unreadable": (("delia", "SITEMAP_QUARANTINED"), ("delia", "SITEMAP_DECOMPRESS_FAILED")),
    "robots_sitemap_dead": (("delia", "SITEMAP_MISSING"),),
    "redirect_chain": (("selene", "REDIRECT_CHAIN"),),
    "title_missing": (("roman", "TITLE_MISSING"),),
    "description_missing": (("roman", "META_DESCRIPTION_MISSING"),),
    "h1_missing": (("roman", "H1_COUNT"),),  # its detail h1_count 0 only
    "schema_unparsable": (("roman", "STRUCTURED_DATA_INVALID_JSON"),),
    "schema_incomplete": (("roman", "STRUCTURED_DATA_ERRORS"),),  # Product only; errors in other types stay with Roman
    "huge_page": (("selene", "PAGE_UNREACHABLE"),),  # its detail fetch_state TOO_LARGE only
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
