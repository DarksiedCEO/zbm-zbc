"""Rules on what a page says and whether it is the page's own."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from urllib.parse import urlsplit

from crawl_rules.site import FEW_WORDS, Desk, Page, Site, by_template, fold, grouped, main_texts, words_of
from crawl_rules.types import Record

ENOUGH_WORDS = 100
FEW_PAGES = 5
LATER_PAGE = re.compile(r"(?:^|&)(?:page|paged|pg)=(?!1(?:&|$))\d+|/page/(?!1(?:/|$))\d+|/index\d+\.", re.I)
WEEKDAY = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
HOURS = re.compile(rf"\b{WEEKDAY}\b.{{0,40}}?\b\d{{1,2}}(?::\d\d)?\b", re.I)
PHONE = re.compile(r"(?<!\d)\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
MONEY = re.compile(r"[$€£]\s?\d")
REACH_US = re.compile(r"\b(?:contact|contacto|directions|hours|horario|find us|visit us|locations?|ubicaci[oó]n|call us)\b", re.I)
MANY_LINKS, MANY_PICTURES = 5, 3
MAYBE_SCRIPTS = "scripts were not run, and they may fill the page"


def count_words(texts: list[str]) -> int:
    return sum(len(words_of(t)) for t in texts)


def soft_404(site: Site, desk: Desk) -> None:
    site.unread(desk)
    for p in site.pages:
        desk.saw(p.url)
    if site.summary["soft_404_site"]:
        desk.find(site.summary["seed"], "The site answers any address that does not exist as if the page were there.",
                  ["an address that cannot exist answered 200"], site.notices)
        return
    for p in site.pages:
        if p.url in site.notices:
            says = site.notices[p.url]
            pages = site.linking.get(p.r["key"], [])
            desk.find(p.url, "The address tells visitors that the page does not exist, but answers 200, as a page that does.",
                      [f"it says: {says}" if says else "it looks like the site's answer to an address that cannot exist",
                       f"linked from {pages[0]}" if pages else ""], pages)


def js_only_content(site: Site, desk: Desk) -> None:
    site.unread(desk)
    for p in site.content:
        before = count_words(main_texts(p.source))
        if p.scripts_unread:
            if before < FEW_WORDS:
                desk.skip(p.url, MAYBE_SCRIPTS)
            else:
                desk.saw(p.url)
            continue
        desk.saw(p.url)
        after = count_words(p.main)
        if p.r["render"] == "NEEDED_OK" and before < FEW_WORDS and after >= max(ENOUGH_WORDS, 3 * before):
            desk.find(p.url, "The main text is not in the page the server sends; a script adds it. Crawlers that run no scripts "
                             "see an empty page.", [f"{before} words of main text as sent, {after} after scripts ran"])


# --- what is missing ---------------------------------------------------------------------------------------------------

def _absent(site: Site, desk: Desk, lacks: Callable[[Page], bool], wrong: str) -> None:
    site.unread(desk)
    hits = []
    for p in site.content:
        if lacks(p) and p.scripts_unread:
            desk.skip(p.url, MAYBE_SCRIPTS)
            continue
        desk.saw(p.url)
        if lacks(p):
            hits.append(p)
    for many in by_template(hits, len(site.content)):
        heads = [h for h in many[0].heads if h.strip()]
        desk.find(many[0].url, wrong, [f"the page is about: {heads[0]}" if heads else "the page has no title and no heading"],
                  [p.url for p in many])


def title_missing(site: Site, desk: Desk) -> None:
    _absent(site, desk, lambda p: not any(t.strip() for t in p.x["titles"]), "The page has no title, so search engines make one up.")


def description_missing(site: Site, desk: Desk) -> None:
    _absent(site, desk, lambda p: not any(t.strip() for t in p.x["descriptions"]) and not _later_page(p),
            "The page has no description, so search engines pick a piece of its text.")


def h1_missing(site: Site, desk: Desk) -> None:
    _absent(site, desk, lambda p: not any(h["level"] == 1 and (h["text"] or h["alt"]).strip() for h in p.x["headings"]),
            "No heading of the page is marked as its main one.")


# --- the same text, title or description ------------------------------------------------------------------------------

def duplicate_page(site: Site, desk: Desk) -> None:
    site.unread(desk)
    if len(site.content) < FEW_PAGES:
        for p in site.content:
            desk.skip(p.url, "too few pages to tell a page's own text from what all pages share")
        return
    for p in site.content:
        if p.scripts_unread and count_words(site.body[p.url]) < FEW_WORDS:
            desk.skip(p.url, MAYBE_SCRIPTS)
        else:
            desk.saw(p.url)
    for group in site.twins:
        first = min(group, key=lambda p: (p.r["depth"] if p.r["depth"] is not None else 99, len(p.url), p.url))
        text = max(site.body[first.url], key=len, default="")
        desk.find(first.url, f"{len(group)} pages carry the same main text, and none says which one counts.",
                  [f"the text begins: {text}"], [p.url for p in group])


def _later_page(p: Page) -> bool:
    parts = urlsplit(p.url)
    return bool(LATER_PAGE.search(parts.query) or LATER_PAGE.search(parts.path))


def _shared(site: Site, desk: Desk, field: str, what: str) -> None:
    site.unread(desk)
    twin = {p.url: i for i, group in enumerate(site.twins) for p in group}
    found = []
    for p in site.content:
        desk.saw(p.url)
        said = next((t for t in p.x[field] if t.strip()), "")
        if said and not _later_page(p):
            found.append((fold(said), (p, said)))
    for hits in grouped(found).values():
        pages: list[Page] = []
        for p, _ in hits:  # duplicate pages count once: duplicate_page speaks of them; so do versions in other languages
            if not any(twin.get(p.url, -1) == twin.get(q.url, -2) or q.url in site.alternates[p.url]
                       or p.url in site.alternates[q.url] for q in pages):
                pages.append(p)
        if len(pages) > 1:
            desk.find(pages[0].url, f"{len(pages)} pages with different content have the same {what}.", [f"{what}: {hits[0][1]}"],
                      [p.url for p in pages])


def title_duplicate(site: Site, desk: Desk) -> None:
    _shared(site, desk, "titles", "title")


def description_duplicate(site: Site, desk: Desk) -> None:
    _shared(site, desk, "descriptions", "description")


def _several(site: Site, desk: Desk, field: str, wrong: str) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        desk.saw(p.url)
        said = p.x[field]
        distinct = list(dict.fromkeys(fold(t) for t in said))
        if len(said) > 1 and (field == "titles" or len(distinct) > 1):
            found.append((p, said, distinct))
    often = Counter(t for _, _, distinct in found for t in distinct)
    keyed = [(max(distinct, key=lambda t: often[t]) if any(often[t] > 1 for t in distinct) else p.url, (p.url, said))
             for p, said, distinct in found]
    for hits in grouped(keyed).values():  # one text that stands beside the own one on many pages comes from one template
        url, said = hits[0]
        desk.find(url, wrong, [f"{n}: {t or '(empty)'}" for n, t in enumerate(said, 1)], [u for u, _ in hits])


def title_multiple(site: Site, desk: Desk) -> None:
    _several(site, desk, "titles", "The page has more than one title, so search engines choose one themselves.")


def description_multiple(site: Site, desk: Desk) -> None:
    _several(site, desk, "descriptions", "The page has descriptions that differ, so search engines choose one themselves.")


# --- thin pages -------------------------------------------------------------------------------------------------------

def _form_key(form: Record) -> tuple[str, ...]:
    return (str(form["action_kind"]), str(form["action"]) if form["action_kind"] == "http" else "",
            *(f"{f['name']}:{f['type']}" for f in form["fields"]))


def _does_a_job(p: Page, usual_links: set[str], usual_pictures: set[str], usual_forms: set[tuple[str, ...]]) -> bool:
    """A short page is not thin when it does a job that needs few words: how to reach the business, a form, a price, a
    list to choose from, pictures to look at."""
    text = " \n ".join(p.main)
    reach = any(REACH_US.search(h) for h in p.heads) and (HOURS.search(text) or PHONE.search(text))
    return bool(reach or p.x["offers"] or MONEY.search(text)
                or any(f["fields"] and _form_key(f) not in usual_forms for f in p.x["forms"])
                or len({k["url"] for k in p.x["links"]} - usual_links) >= MANY_LINKS
                or len({i["url"] for i in p.x["images"]} - usual_pictures) >= MANY_PICTURES)


def thin_page(site: Site, desk: Desk) -> None:
    site.unread(desk)
    pages = site.content
    if len(pages) < FEW_PAGES:
        for p in pages:
            desk.skip(p.url, "too few pages to tell a page's own text from what all pages share")
        return
    often = max(4, len(pages) / 10)
    links, pictures, forms = Counter[str](), Counter[str](), Counter[tuple[str, ...]]()
    for p in pages:
        links.update({k["url"] for k in p.x["links"]})
        pictures.update({i["url"] for i in p.x["images"]})
        forms.update({_form_key(f) for f in p.x["forms"]})
    usual_links, usual_pictures = ({u for u, n in seen.items() if n > often} for seen in (links, pictures))
    usual_forms = {f for f, n in forms.items() if 2 * n >= len(pages) and n > 4}  # a search box or newsletter on every page
    for p in pages:
        words = count_words(site.body[p.url])
        if words >= FEW_WORDS or _does_a_job(p, usual_links, usual_pictures, usual_forms):
            desk.saw(p.url)
        elif p.scripts_unread:
            desk.skip(p.url, MAYBE_SCRIPTS)
        else:
            desk.saw(p.url)
            desk.find(p.url, "The page has next to no text of its own, and nothing else a visitor could use: no way to reach "
                             "you, no form, price, list or pictures.",
                      [f"{words} words of main text", " ".join(site.body[p.url]) or "(no text)"])
