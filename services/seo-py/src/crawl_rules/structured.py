"""Rules on what the structured data says something costs."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from crawl_rules.site import AROUND, Desk, Page, Site, by_template, fold
from crawl_rules.types import Record

PRICE_WORDS = re.compile(r"\b(?:prices?|priced|costs?|from|now|only|each|per|was|sale|total|pay|fee|precio|desde)\b", re.I)
PRICE_LINE = 8  # words: in a line this short an amount is a price; in running text a word beside it must say so
FREE = re.compile(r"\b(?:free|no charge|complimentary|gratis)\b", re.I)
SIGNS = {"$": "USD", "€": "EUR", "£": "GBP"}
AMOUNT = re.compile(r"(?:(US)?([$€£])\s?(\d[\d.,]*\d|\d))|(?:(\d[\d.,]*\d|\d)\s?(€|USD|EUR|GBP)\b)")


def amount(text: str | None) -> Decimal | None:
    """1,299.00 and 1.299,00 and 1299 as a number; None when it cannot be read for certain."""
    if not text or not re.fullmatch(r"\d[\d.,]*", text.strip()):
        return None
    text = text.strip().rstrip(".,")
    last = max(text.rfind("."), text.rfind(","))
    if last >= 0 and len(text) - last - 1 == 3 and text.count(text[last]) == 1 and len({*text} & {".", ","}) == 1:
        if text[last] == ".":  # 1.299 may be a thousand in one country and a bit over one in another
            return None
        text = text.replace(",", "")
    elif last >= 0 and len(text) - last - 1 != 3:
        text = re.sub(r"[.,]", "", text[:last]) + "." + text[last + 1:]
    else:
        text = re.sub(r"[.,]", "", text)
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def shown_prices(p: Page) -> dict[Decimal, tuple[str, str]]:
    """Prices under the page's main heading -> (as written, currency). What stands under a further heading, such as goods
    that go with it, is not the page's own price."""
    heads = {fold(h["text"]) for h in p.x["headings"] if h["level"] == 1 and h["text"]}
    out = {}
    for b in p.x["blocks"]:
        path = [fold(h) for h in b["heading_path"]]
        if b["place"] in AROUND or not path or path[-1] not in heads:
            continue
        short = len(b["text"].split()) <= PRICE_LINE
        for m in AMOUNT.finditer(b["text"]):
            value = amount(m[3] or m[4])
            if value is not None and (short or PRICE_WORDS.search(b["text"][max(0, m.start() - 20):m.end() + 8])):
                out[value] = (m[0], SIGNS.get(m[2] or m[5], m[5] or ""))
    return out


def _fits(offer: Record, shown: dict[Decimal, tuple[str, str]]) -> bool | None:
    """Whether the offer's price is among those shown; None when that cannot be told."""
    price, low, high = (amount(offer[k]) for k in ("price", "lowPrice", "highPrice"))
    same = [v for v, (_, sign) in shown.items() if not offer["currency"] or not sign or sign == offer["currency"]]
    if not same or (price is None and low is None and high is None):
        return None
    if price is not None:
        return price in same
    return any((low is None or v >= low) and (high is None or v <= high) for v in same)


def schema_mismatch(site: Site, desk: Desk) -> None:
    site.unread(desk)
    for p in site.pages:
        offers = [o for o in p.x["offers"] if any(o[k] for k in ("price", "lowPrice", "highPrice"))]
        if not offers:
            continue
        if len({(o["price"], o["lowPrice"], o["highPrice"]) for o in offers}) > 1:
            desk.skip(p.url, "the markup holds several prices, and which one belongs to the page is not certain")
            continue
        if amount(offers[0]["price"]) == 0:  # free of charge: amounts on the page are something else
            if any(FREE.search(b["text"]) for b in p.x["blocks"]):
                desk.saw(p.url)
            else:
                desk.skip(p.url, "the markup says that it costs nothing, and the text does not speak of it")
            continue
        shown = shown_prices(p)
        fits = _fits(offers[0], shown)
        if fits is None:
            desk.skip(p.url, "no price in the text under the main heading that could be compared")
            continue
        desk.saw(p.url)
        if not fits:
            o = offers[0]
            says = o["price"] or f"{o['lowPrice']} to {o['highPrice']}"
            desk.find(p.url, "Search engines are told another price than the page shows.",
                      [f"markup: {says} {o['currency'] or ''}", f"shown: {', '.join(w for w, _ in shown.values())}"])


def schema_incomplete(site: Site, desk: Desk) -> None:
    """The records keep an offer only when it states a price. So a Product that has offers (no word that they are missing)
    while no price stands in the page's markup is an offer without one."""
    site.unread(desk)
    for p in site.pages:
        for node in (n for block in p.x["jsonld"] for n in block["nodes"] if "Product" in n["types"]):
            if any(i["code"] == "REQUIRED_MISSING" and i.get("property") == "name" for i in node["issues"]):
                desk.saw(p.url)
                desk.find(p.url, "The markup describes a product without its name, so search engines cannot show it as one.",
                          [f"the page is about: {p.heads[0]}" if p.heads else "", "Product without name"])
                continue
            has_offers = not any(i.get("property") == "offers" for i in node["issues"])
            name = node["props"]["name"]
            if not has_offers:
                desk.saw(p.url)
            elif not p.x["offers"]:
                desk.saw(p.url)
                desk.find(p.url, "The markup offers a product but states no price, so search results cannot show one.",
                          [f"product: {name or '(no name)'}", "offers: present, without price, lowPrice or priceSpecification"])
            elif name and any(name in (o["item"], o["name"]) for o in p.x["offers"]):
                desk.saw(p.url)
            else:
                desk.skip(p.url, "the markup holds prices, but not clearly for this product")


def schema_unparsable(site: Site, desk: Desk) -> None:
    site.unread(desk)
    hits = []
    for p in site.pages:
        bad = [b for b in p.x["jsonld"] if not b["valid_json"]]
        if any(b["error"] == "BLOCK_TOO_LARGE" for b in bad):
            desk.skip(p.url, "a block of structured data was too large to read")
            continue
        desk.saw(p.url)
        if bad:
            hits.append((p.url, f"{len(bad)} of {len(p.x['jsonld'])} blocks of structured data are not valid JSON"))
    for many in by_template(hits, len(site.pages)):
        desk.find(many[0][0], "Search engines throw structured data away when it has a mistake in its form.", [many[0][1]],
                  [u for u, _ in many])
