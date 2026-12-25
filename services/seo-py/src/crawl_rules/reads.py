"""The record fields each rule reads, as data. A field that no rule names need not be handed over.

A path starts with ``page``, ``link`` or ``summary``; ``[]`` stands for every entry of a list. ``extract`` paths hold for
``rendered_extract`` as well. When a listed field is missing from the records, the rules that name it are not judged;
fields that nobody names, and records of a kind these rules do not know, are ignored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

BASE = ("page.url", "page.key", "page.kind", "page.state", "page.status", "page.outcome", "page.reason", "page.soft_404",
        "page.depth", "page.render", "page.redirect_to", "page.extract", "page.rendered_extract", "summary.complete",
        "summary.seed")
KIND_OF_PAGE = ("page.extract.forms[].password", "page.extract.titles", "page.extract.headings[].level",
                "page.extract.headings[].text", "page.extract.index_blockers", "page.extract.scripts")
TEXT = ("page.extract.blocks[].kind", "page.extract.blocks[].place", "page.extract.blocks[].text")
LINKS = ("link.from", "link.to", "link.to_key", "link.internal", "link.to_status", "link.to_state")
HREFLANG = ("page.extract.hreflang[].hreflang", "page.extract.hreflang[].href")
CONTENT = (*KIND_OF_PAGE, *TEXT, "page.extract.offers", "summary.soft_404_site")
READS: dict[str, tuple[str, ...]] = {rule: (*BASE, *own) for rule, own in {
    "tel_dead": ("page.extract.tel[].href", "page.extract.tel[].text"),
    "form_dead": ("page.extract.forms[].action", "page.extract.forms[].action_kind", "page.extract.forms[].check",
                  "page.extract.scripts"),
    "redirect_loop": ("page.headers", *LINKS),
    "broken_link": LINKS,
    "soft_404": (*CONTENT, *LINKS),
    "nap_mismatch": ("page.extract.nap.phones[].value", "page.extract.nap.phones[].source", "page.extract.nap.phones[].place",
                     "page.extract.nap.addresses[].value", "page.extract.nap.addresses[].source",
                     "page.extract.nap.addresses[].place", "page.extract.nap.names[].value",
                     "page.extract.nap.names[].source", *TEXT),
    "broken_asset": ("page.extract.assets", "page.extract.images[].url"),
    "canonical_noindex_conflict": ("page.extract.canonicals", "page.extract.index_blockers"),
    "canonical_target_bad": ("page.extract.canonicals",),
    "canonical_multiple": ("page.extract.canonicals",),
    "js_only_content": CONTENT,
    "robots_blocks_asset": ("page.extract.assets",),
    "bot_content_differs": ("page.second_look",),
    "orphan_page": (*CONTENT, *LINKS, "page.in_sitemap", "page.extract.links_total", "page.extract.links", "page.extract.tel",
                    "page.extract.mailto_count", "page.extract.links_other", "page.extract.links_unreadable"),
    "slow_page": ("page.ttfb_ms",),
    "schema_mismatch": ("page.extract.offers[].price", "page.extract.offers[].lowPrice", "page.extract.offers[].highPrice",
                        "page.extract.offers[].currency", "page.extract.blocks[].heading_path",
                        "page.extract.headings[].level", "page.extract.headings[].text", *TEXT),
    "duplicate_page": (*CONTENT, *HREFLANG),
    "title_duplicate": (*CONTENT, *HREFLANG),
    "thin_page": (*CONTENT, *HREFLANG, "page.extract.forms[].fields", "page.extract.links[].url", "page.extract.images[].url"),
    "schema_incomplete": ("page.extract.jsonld[].nodes[].types", "page.extract.jsonld[].nodes[].issues",
                          "page.extract.jsonld[].nodes[].props", "page.extract.offers[].item", "page.extract.offers[].name"),
    "title_multiple": ("page.extract.titles",),
    "hreflang_bad_code": HREFLANG,
    "hreflang_no_return": HREFLANG,
    "hreflang_target_bad": HREFLANG,
    "description_multiple": ("page.extract.descriptions",),
    "description_duplicate": (*CONTENT, *HREFLANG, "page.extract.descriptions"),
    "broken_external_link": LINKS,
}.items()}


def _lacks(value: Any, path: list[str]) -> bool:
    if not path or value is None:
        return False
    step, rest = path[0], path[1:]
    name = step.removesuffix("[]")
    if not isinstance(value, Mapping) or name not in value:
        return True
    inner = value[name]
    if not step.endswith("[]"):
        return _lacks(inner, rest)
    return not isinstance(inner, list) or any(_lacks(x, rest) for x in inner[:1])  # entries of a list have one form


def missing(pages: Iterable[Mapping[str, Any]], links: Iterable[Mapping[str, Any]], summary: Mapping[str, Any]) -> set[str]:
    """The listed fields that some record does not have."""
    paths = {p for own in READS.values() for p in own}
    groups: dict[str, list[tuple[str, list[str]]]] = {"page": [], "link": [], "summary": []}
    for p in sorted(paths):
        root, _, rest = p.partition(".")
        groups[root].append((p, rest.split(".")))
    out = {p for p, path in groups["summary"] if _lacks(summary, path)}
    for name, records in (("page", pages), ("link", links)):
        todo = list(groups[name])
        for record in records:
            for item in list(todo):
                p, path = item
                twin = ["rendered_extract", *path[1:]] if path[0] == "extract" and len(path) > 1 else None
                if _lacks(record, path) or (twin and record.get("rendered_extract") and _lacks(record, twin)):
                    out.add(p)
                    todo.remove(item)
    return out
