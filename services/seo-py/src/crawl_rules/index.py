"""Rules on canonicals and language versions."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from crawl_rules.site import GONE, Desk, Page, Site, grouped
from crawl_rules.types import Record

# ISO 639-1 and ISO 3166-1 alpha-2 as known in 2026; the lists change rarely.
LANGUAGES = frozenset(
    "aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en eo es et "
    "eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv ka kg ki kj kk kl "
    "km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj "
    "om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te tg th ti tk tl tn to "
    "tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu".split())
REGIONS = frozenset(
    "ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bl bm bn bo bq br bs bt bv bw by bz ca cc cd cf "
    "cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg eh er es et fi fj fk fm fo fr ga gb gd ge gf gg gh "
    "gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id ie il im in io iq ir is it je jm jo jp ke kg kh ki km kn kp kr kw "
    "ky kz la lb lc li lk lr ls lt lu lv ly ma mc md me mf mg mh mk ml mm mn mo mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng "
    "ni nl no np nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc sd se sg sh si sj sk sl sm sn "
    "so sr ss st sv sx sy sz tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug um us uy uz va vc ve vg vi vn vu wf ws ye yt "
    "za zm zw".split())
CODE = re.compile(r"([a-z]{2})(?:-[a-z]{4})?(?:-([a-z]{2}|[0-9]{3}))?")


def code_fault(code: str) -> tuple[str, str] | None:
    """What is wrong with a language code and what to do; None for x-default, or a language with an optional region.

    Google's page on localized versions (checked 2026-12-24) takes ISO 639-1 languages and ISO 3166-1 alpha-2 regions and names
    es-419 as not supported, though it is a valid code elsewhere. A script such as zh-Hant is let pass: not checked."""
    text = code.strip().lower()
    m = CODE.fullmatch(text)
    if text == "x-default":
        return None
    if not m or m[1] not in LANGUAGES or not (m[2] is None or m[2].isdecimal() or m[2] in REGIONS):
        why = "UK is not a region code; Great Britain is GB. " if re.fullmatch(r"[a-z]{2}-uk", text) else ""
        return f"{why}Search engines ignore a language code that does not exist.", ""
    if m[2] and m[2].isdecimal():
        sample = " (es-MX, es-US)" if m[1] == "es" else ""
        return ("Google does not support this code: it reads countries, not regions of the world given as a number.",
                f"Use {m[1]}, or {m[1]} with a country{sample}.")
    return None


def same_page(site: Site, page: Page, url: str) -> bool:
    record = site.at.get(url)
    return url == page.url or (record is not None and record["key"] == page.r["key"])


def canonicals_of(page: Page) -> list[str]:
    return list(dict.fromkeys(page.x["canonicals"]))


def canonical_multiple(site: Site, desk: Desk) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        desk.saw(p.url)
        named = canonicals_of(p)
        if len(named) > 1:
            others = [c for c in named if not same_page(site, p, c)]
            found.append((others[0] if others else named[0], (p.url, named)))
    for hits in grouped(found).values():
        url, named = hits[0]
        desk.find(url, f"The page names {len(named)} different addresses as its canonical, so search engines have to guess.",
                  named, [u for u, _ in hits])


def _single_elsewhere(site: Site) -> Iterable[tuple[Page, str]]:
    """Pages with one canonical that leads elsewhere. One that redirects back to the page is the page's own."""
    for p in site.pages:
        named = canonicals_of(p)
        end = site.end_of(named[0]) if len(named) == 1 else None
        if len(named) == 1 and not same_page(site, p, named[0]) and not (end and end["key"] == p.r["key"]):
            yield p, named[0]


def _dead_target(site: Site, url: str) -> str | None:
    """How a canonical's address fails; "" when it leads to a page, redirects included, since Google follows them (checked
    2026-12-24); None when that is not known."""
    r, end = site.at.get(url), site.end_of(url)
    if end is not None and end["status"] in GONE:
        return f"redirects to {end['url']}, which answers {end['status']}" if r is not end else f"answers {end['status']}"
    if end is not None and end["status"] == 200:
        return ""
    return "redirects in a circle" if r is not None and _circles(site, r) else None


def _circles(site: Site, r: Record | None) -> bool:
    seen: set[str] = set()
    while r is not None and r["redirect_to"] and r["key"] not in seen:
        seen.add(r["key"])
        r = site.at.get(r["redirect_to"])
    return r is not None and r["key"] in seen


def canonical_target_bad(site: Site, desk: Desk) -> None:
    site.unread(desk)
    elsewhere = {p.url: target for p, target in _single_elsewhere(site)}
    found = []
    for p in site.pages:
        if p.url not in elsewhere:
            desk.saw(p.url)
            continue
        target = elsewhere[p.url]
        leads = _dead_target(site, target)
        if leads is None:
            desk.skip(p.url, "the canonical's address gave no clear answer")
            continue
        desk.saw(p.url)
        if leads:
            a, b = urlsplit(p.url), urlsplit(target)
            moved = (a.path, a.query) == (b.path, b.query)  # only http or www differs: one setting, many pages
            found.append(((b.scheme, b.netloc) if moved else target, (p.url, target, leads)))
    for hits in grouped(found).values():
        url, target, leads = hits[0]
        desk.find(url, "The canonical names an address that is not a live page.", [f"canonical: {target}", f"it {leads}"],
                  [u for u, _, _ in hits])


def canonical_noindex_conflict(site: Site, desk: Desk) -> None:
    site.unread(desk)
    elsewhere = {p.url: target for p, target in _single_elsewhere(site)}
    for p in site.pages:
        desk.saw(p.url)
        target = elsewhere.get(p.url)
        if p.noindex and target and not _dead_target(site, target):  # canonical_target_bad speaks of a dead one
            desk.find(p.url, "The page asks to be left out of search and names another page to stand for it. These are two "
                             "different wishes.",
                      ["robots: noindex", f"canonical: {target}"])


# --- language versions ------------------------------------------------------------------------------------------------

def hreflang_bad_code(site: Site, desk: Desk) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        desk.saw(p.url)
        for h in p.x["hreflang"]:
            if code_fault(h["hreflang"]):
                found.append((h["hreflang"].strip(), p.url))
    for code, urls in grouped(found).items():
        wrong, do = code_fault(code) or ("", "")
        desk.find(urls[0], wrong, [f'hreflang="{code}"'], urls, do=do)


def _versions(site: Site, desk: Desk) -> Iterable[tuple[Page, str, str]]:
    site.unread(desk)
    for p in site.pages:
        if not p.x["hreflang"]:
            desk.saw(p.url)
        for h in p.x["hreflang"]:
            if same_page(site, p, h["href"]):
                desk.saw(p.url)
            else:
                yield p, h["hreflang"].strip().lower(), h["href"]


def hreflang_target_bad(site: Site, desk: Desk) -> None:
    found = []
    for p, code, url in _versions(site, desk):
        end = site.end_of(url)
        if end is None or end["status"] is None or end["status"] >= 500 or end["status"] in (401, 403, 429):
            desk.skip(p.url, "a language version gave no clear answer")
            continue
        desk.saw(p.url)
        if end["status"] in GONE:
            found.append((url, (p.url, code, end["status"])))
    for url, hits in grouped(found).items():
        page, code, status = hits[0]
        desk.find(page, "The page names a language version that is gone.", [f'hreflang="{code}" {url}', f"it answers {status}"],
                  [u for u, _, _ in hits])


def hreflang_no_return(site: Site, desk: Desk) -> None:
    by_key = {p.r["key"]: p for p in site.pages}
    found = []
    for p, code, url in _versions(site, desk):
        end = site.end_of(url)
        other = by_key.get(end["key"]) if end else None
        if other is None:
            if end is None or end["status"] not in GONE:
                desk.skip(p.url, "a language version was not read")
            continue
        desk.saw(p.url)
        back = {r["key"] for h in other.x["hreflang"] if (r := site.end_of(h["href"]))}
        if code != "x-default" and other is not p and p.r["key"] not in back:
            found.append((other.url, (p.url, code)))
    for url, hits in grouped(found).items():
        page, code = hits[0]
        desk.find(page, "The page names a language version that does not name it back, so search engines may ignore both.",
                  [f'hreflang="{code}" {url}', f"{url} does not name {page}"], [u for u, _ in hits])
