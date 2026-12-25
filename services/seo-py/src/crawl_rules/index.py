"""Rules on canonicals and language versions."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from crawl_rules.site import GONE, Desk, Page, Site, grouped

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


def valid_code(code: str) -> bool:
    """x-default, or a language with an optional script and an optional region (two letters, or three digits)."""
    m = CODE.fullmatch(code.strip().lower())
    return code.strip().lower() == "x-default" or bool(
        m and m[1] in LANGUAGES and (m[2] is None or m[2].isdecimal() or m[2] in REGIONS))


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
    for p in site.pages:
        named = canonicals_of(p)
        if len(named) == 1 and not same_page(site, p, named[0]):
            yield p, named[0]


def canonical_target_bad(site: Site, desk: Desk) -> None:
    site.unread(desk)
    elsewhere = {p.url: target for p, target in _single_elsewhere(site)}
    found = []
    for p in site.pages:
        if p.url not in elsewhere:
            desk.saw(p.url)
            continue
        target = elsewhere[p.url]
        r = site.at.get(target)
        if r is not None and r["state"] == "DONE" and (r["status"] in GONE or r["redirect_to"]):
            desk.saw(p.url)
            a, b = urlsplit(p.url), urlsplit(target)
            moved = (a.path, a.query) == (b.path, b.query)  # only http or www differs: one setting, many pages
            leads = f"redirects to {r['redirect_to']}" if r["redirect_to"] else f"answers {r['status']}"
            found.append(((b.scheme, b.netloc) if moved else target, (p.url, target, leads)))
        elif r is not None and r["state"] == "DONE" and r["status"] == 200:
            desk.saw(p.url)
        else:
            desk.skip(p.url, "the canonical's address gave no clear answer")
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
        r = site.at.get(target) if target else None
        dead = r is not None and (r["status"] in GONE or r["redirect_to"])  # canonical_target_bad speaks of those
        if p.noindex and target and not dead:
            desk.find(p.url, "The page asks not to be indexed and at the same time names another page as the one that counts.",
                      ["robots: noindex", f"canonical: {target}"])


# --- language versions ------------------------------------------------------------------------------------------------

def hreflang_bad_code(site: Site, desk: Desk) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        desk.saw(p.url)
        for h in p.x["hreflang"]:
            if not valid_code(h["hreflang"]):
                found.append((h["hreflang"].strip(), p.url))
    for code, urls in grouped(found).items():
        why = "UK is not a region code; Great Britain is GB. " if re.fullmatch(r"[a-z]{2}-uk", code.lower()) else ""
        desk.find(urls[0], f"{why}Search engines ignore a language code that does not exist.", [f'hreflang="{code}"'], urls)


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
