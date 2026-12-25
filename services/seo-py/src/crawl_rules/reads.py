"""The record fields each rule reads, as data. A field that no rule names need not be handed over.

A path starts with ``page``, ``link``, ``robots`` or ``summary``; ``[]`` stands for every entry of a list. ``extract`` paths hold for
``rendered_extract`` as well. When a listed field is missing from the records, the rules that name it are not judged;
fields that nobody names, and records of a kind these rules do not know, are ignored. ``OPTIONAL`` fields may be missing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

BASE = ("page.url", "page.key", "page.kind", "page.state", "page.status", "page.outcome", "page.reason", "page.soft_404",
        "page.depth", "page.render", "page.redirect_to", "page.extract", "page.rendered_extract", "summary.complete",
        "summary.seed", "summary.missing", "page.absence_judgeable", "page.extract.unread")
KIND_OF_PAGE = ("page.extract.forms[].password", "page.extract.titles", "page.extract.headings[].level",
                "page.extract.headings[].text", "page.extract.index_blockers", "page.extract.scripts")
ROBOTS = ("robots.url", "robots.state", "robots.text", "robots.text_truncated")
TEXT = ("page.extract.blocks[].kind", "page.extract.blocks[].place", "page.extract.blocks[].text")
LINKS = ("link.from", "link.to", "link.to_key", "link.internal", "link.to_status", "link.to_state")
HREFLANG = ("page.extract.hreflang[].hreflang", "page.extract.hreflang[].href")
CONTENT = (*KIND_OF_PAGE, *TEXT, "page.extract.offers", "summary.soft_404_site")
READS: dict[str, tuple[str, ...]] = {rule: (*BASE, *own) for rule, own in {
    "tel_dead": ("page.extract.tel[].href", "page.extract.tel[].text"),
    "form_dead": ("page.extract.forms[].action", "page.extract.forms[].action_kind", "page.extract.forms[].check",
                  "page.extract.scripts", "page.extract.forms[].fields[].type", "page.extract.forms[].submit_buttons",
                  "page.extract.forms[].submit_buttons_disabled", "page.extract.forms[].onsubmit"),
    "server_error": ("link.from", "link.to_key"),
    "redirect_loop": ("page.headers", *LINKS),
    "broken_link": LINKS,
    "soft_404": (*CONTENT, *LINKS),
    "nap_mismatch": ("page.extract.nap.phones[].value", "page.extract.nap.phones[].source", "page.extract.nap.phones[].place",
                     "page.extract.nap.addresses[].value", "page.extract.nap.addresses[].source",
                     "page.extract.nap.addresses[].place", "page.extract.nap.names[].value",
                     "page.extract.nap.names[].source", "page.extract.nap.names[].place", *TEXT),
    "broken_asset": ("page.extract.assets", "page.extract.assets_total", "page.extract.images[].url"),
    "canonical_noindex_conflict": ("page.extract.canonicals", "page.extract.index_blockers"),
    "canonical_target_bad": ("page.extract.canonicals",),
    "canonical_multiple": ("page.extract.canonicals",),
    "sitemap_noindex": ("page.in_sitemap", "page.extract.index_blockers"),
    "robots_blocks_listed": ("page.in_sitemap", *ROBOTS),
    "js_only_content": CONTENT,
    "robots_blocks_asset": ("page.extract.assets", "page.extract.assets_total", *ROBOTS),
    "crawl_trap": ("link.from", "link.to_key"),
    "bot_content_differs": ("page.second_look",),
    "orphan_page": (*CONTENT, *LINKS, "page.in_sitemap", "page.extract.links_total", "page.extract.links", "page.extract.tel",
                    "page.extract.mailto_count", "page.extract.links_other", "page.extract.links_unreadable"),
    "slow_page": ("page.ttfb_ms",),
    "schema_mismatch": ("page.extract.offers[].price", "page.extract.offers[].lowPrice", "page.extract.offers[].highPrice",
                        "page.extract.offers[].currency", "page.extract.blocks[].heading_path",
                        "page.extract.headings[].level", "page.extract.headings[].text", *TEXT),
    "duplicate_page": (*CONTENT, *HREFLANG),
    "title_missing": CONTENT,
    "h1_missing": (*CONTENT, "page.extract.headings[].alt"),
    "description_missing": (*CONTENT, "page.extract.descriptions"),
    "huge_page": ("page.wire_bytes", "page.body_bytes", "page.headers"),
    "redirect_chain": ("link.from", "link.to_key"),
    "sitemap_unreadable": ("page.sitemap",),
    "sitemap_bad_url": ("page.in_sitemap",),
    "robots_sitemap_dead": ROBOTS,
    "schema_unparsable": ("page.extract.jsonld[].valid_json", "page.extract.jsonld[].error"),
    "title_duplicate": (*CONTENT, *HREFLANG),
    "thin_page": (*CONTENT, *HREFLANG, "page.extract.forms[].fields[].name", "page.extract.forms[].fields[].type",
                  "page.extract.forms[].action", "page.extract.forms[].action_kind", "page.extract.links[].url", "page.extract.images[].url"),
    "schema_incomplete": ("page.extract.jsonld[].nodes[].types", "page.extract.jsonld[].nodes[].issues",
                          "page.extract.jsonld[].nodes[].props", "page.extract.titles",
                          "page.extract.headings[].level", "page.extract.headings[].text", "page.extract.offers[].item", "page.extract.offers[].name"),
    "title_multiple": ("page.extract.titles",),
    "hreflang_bad_code": HREFLANG,
    "hreflang_no_return": HREFLANG,
    "hreflang_target_bad": HREFLANG,
    "description_multiple": ("page.extract.descriptions",),
    "description_duplicate": (*CONTENT, *HREFLANG, "page.extract.descriptions"),
    "broken_external_link": LINKS,
}.items()}


# Read when they are there: records of older crawls lack them, and the rules then go by the rest.
OPTIONAL = frozenset({"summary.missing", "page.extract.unread", "page.body_bytes", "page.extract.assets_total", "page.extract.forms[].onsubmit",
                      "page.absence_judgeable", "page.extract.forms[].submit_buttons",
                      "page.extract.forms[].submit_buttons_disabled", *ROBOTS})
Tree = dict[str, tuple[str, bool, "Tree"]]


def _tree(paths: Iterable[str]) -> Tree:
    """Field -> (its full path, whether it is a list, the fields below it)."""
    out: Tree = {}
    for path in sorted(paths):
        level, done = out, path.partition(".")[0]
        for step in path.split(".")[1:]:
            done = f"{done}.{step}"
            name = step.removesuffix("[]")
            known = level.get(name)
            if known is None or (step.endswith("[]") and not known[1]):
                level[name] = (done, step.endswith("[]"), known[2] if known else {})
            level = level[name][2]
    return out


def _lacking(value: Mapping[str, Any], tree: Tree, out: set[str]) -> None:
    for name, (path, many, below) in tree.items():
        if name not in value:
            out.add(path)
            continue
        inner = value[name]
        if not below or not inner:
            continue
        first = inner[0] if many and isinstance(inner, list) else inner  # entries of a list have one form
        if isinstance(first, Mapping):
            _lacking(first, below, out)
        else:
            out |= {p for p, _, _ in below.values()}


def missing(pages: Iterable[Mapping[str, Any]], links: Iterable[Mapping[str, Any]], summary: Mapping[str, Any]) -> set[str]:
    """The listed fields that some record does not have, with all that would lie below them."""
    paths = {p for own in READS.values() for p in own} - OPTIONAL
    page, link, whole = (_tree(p for p in paths if p.startswith(root + ".")) for root in ("page", "link", "summary"))
    out: set[str] = set()
    _lacking(summary, whole, out)
    for record in pages:
        _lacking(record, page, out)
        if record.get("rendered_extract"):
            _lacking(record["rendered_extract"], page["extract"][2], out)
    for record in links:
        _lacking(record, link, out)
    bare = {o.removesuffix("[]") for o in out}
    return {p for p in paths if any(p == o or p.startswith((o + ".", o + "[]")) for o in bare)}
