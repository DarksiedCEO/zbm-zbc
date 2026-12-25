"""Where a menu link that was typed in as an address leads, in one word (docs/adr/0020-amendment-draft-read-catalog.md).

A typed address can hold anything: a customer's name, a key, an attack. So it is judged on the page of Shopify's answer
it came with, before that page is kept anywhere, and only the word stays: ``outside``; ``own_product`` or
``own_collection`` with the handle; ``own_other``; ``unknown``. Unknown is the answer to everything that is odd. No
function here raises, logs, or gives back a piece of an address other than a handle that is a plain one."""

from __future__ import annotations

import re
from collections.abc import Iterable

from zbm_schema.catalog import HANDLE_MAX_CHARS

MAX_ADDRESS_CHARS = 2048
_HOST = re.compile(r"(?=.{4,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_ADDRESS = re.compile(r"https?://([^/?#]*)(/[^?#]*)?(?:[?#].*)?", re.IGNORECASE)
_RELATIVE = re.compile(r"(/[^?#]*)?(?:[?#].*)?")
_PATH = re.compile(r"(?:/[A-Za-z0-9_-][A-Za-z0-9._~-]*)*/?")
_HANDLE = re.compile(r"[a-z0-9][a-z0-9-]*")
_LISTS = frozenset({"products", "collections"})
BUILT_IN = frozenset({"all", "types", "vendors"})        # collection pages every shop has and the API does not list
Word = tuple[str, str | None]
UNKNOWN: Word = ("unknown", None)


def _host(url: object) -> str | None:
    """The host of a plain http(s) address, or None. A port, a name and password, a percent sign, a letter that is not
    ASCII or a "xn--" name in its place is none of ours to guess at."""
    match = _ADDRESS.fullmatch(url) if isinstance(url, str) and len(url) <= MAX_ADDRESS_CHARS else None
    host = match[1].lower() if match else ""
    return host if _HOST.fullmatch(host) and "xn--" not in host else None


def own_hosts(host: str, product_urls: Iterable[object]) -> frozenset[str]:
    """``host``, the shop's myshopify one, and the one its live products carry.
    Products that carry different ones prove none."""
    carried = {h for url in product_urls if (h := _host(url)) is not None}
    return frozenset({host} | (carried if len(carried) == 1 else set()))


def _own_page(path: str) -> Word:
    if not _PATH.fullmatch(path):
        return UNKNOWN
    parts = path.strip("/").split("/")
    if len(parts) == 4 and parts[0] == "collections" and parts[2] == "products":
        parts = parts[2:]
    if len(parts) == 2 and parts[0] in _LISTS and parts[1] not in (BUILT_IN if parts[0] == "collections" else ()):
        plain = len(parts[1]) <= HANDLE_MAX_CHARS and _HANDLE.fullmatch(parts[1])
        return (f"own_{parts[0][:-1]}", parts[1]) if plain else UNKNOWN
    built_in = parts[0] == "collections" and parts[1:2] and parts[1] in BUILT_IN
    if len(parts) > 1 and _LISTS & {p.lower() for p in parts} and not built_in:
        return UNKNOWN                                  # behind a language, or a filter: we cannot tell what it names
    return "own_other", None


def leads_to(url: object, own: frozenset[str]) -> Word:
    """The word for one address, and the handle when it names a product or a collection of the shop's own."""
    if not isinstance(url, str) or not 0 < len(url) <= MAX_ADDRESS_CHARS or not url.isascii() or not url.isprintable() \
            or " " in url or "\\" in url:
        return UNKNOWN
    if url[0] in "/?#":
        match = _RELATIVE.fullmatch(url)
        return _own_page(match[1] or "/") if match else UNKNOWN
    host, match = _host(url), _ADDRESS.fullmatch(url)
    if host is None or match is None:
        return UNKNOWN
    if host in own:
        return _own_page(match[2] or "/")
    # Another host is outside only when we know our own and this one has nothing of it in its name.
    names = {h.removeprefix("www.") for h in own}
    if len(own) < 2 or host.endswith(".myshopify.com") or any(n in host or host in n for n in names):
        return UNKNOWN
    return "outside", None


def drop_addresses(menus: list, own: frozenset[str]) -> list:
    """The menus as Shopify gave them, with ``url`` taken out at every depth and, on a typed link, the word instead."""
    def clean(raw: object) -> object:
        if isinstance(raw, list):
            return [clean(x) for x in raw]
        if not isinstance(raw, dict):
            return raw
        out = {k: clean(v) for k, v in raw.items() if k not in ("url", "leads_to", "leads_to_handle")}
        if raw.get("type") == "HTTP":
            out["leads_to"], out["leads_to_handle"] = leads_to(raw.get("url"), own)
        return out
    return [clean(x) for x in menus]
