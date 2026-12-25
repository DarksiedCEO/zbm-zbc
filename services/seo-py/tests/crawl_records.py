"""Small crawl records for the crawl_rules tests, written by hand after contract arachne.v2."""

from __future__ import annotations

from typing import Any

from crawl_rules import Client, Place, Result, judge

SITE = "http://shop.test"
OWN = Client(names=("Harbor Lamp Company",), phones=("(213) 555-0123", "(800) 555-0144"),
             places=(Place("12 Ferry Street", "Port Dunwick", "CA", "00041"),))
VERBS = "oil turn hold pack mend fold wipe sort send weigh paint store lift trim check clean mark plane glue sand".split()
THINGS = "wick shade base chain bulb hook frame glass plug cord stand screw ring case crate label cloth brush lens clip".split()


def prose(n: int, sentences: int = 9) -> str:
    """Text that no other ``n`` repeats."""
    return " ".join(f"We {VERBS[(n * 7 + i * 3) % 20]} each {THINGS[(n * 11 + i) % 20]} {n * 31 + i} times before "
                    f"{THINGS[(n + i * 7) % 20]} {n * 17 + i} is ready." for i in range(sentences))


def block(text: str, kind: str = "text", place: str = "content", under: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"kind": kind, "heading_path": list(under), "row": None, "column": None, "place": place, "text": text}


def page(path: str, n: int, *, x: dict[str, Any] | None = None, body: list[str] | None = None, **more: Any) -> dict[str, Any]:
    """The record of a clean page; ``x`` changes its extract, ``body`` its text, the rest the record."""
    head = f"Lamp number {n}"
    texts = [prose(n)] if body is None else body
    extract = {
        "title": head, "titles": [head], "descriptions": [f"All about lamp number {n}."], "lang": "en", "canonicals": [],
        "headings": [{"level": 1, "text": head, "alt": ""}], "hreflang": [], "links": [], "links_total": 0, "links_other": 0, "links_unreadable": 0, "mailto_count": 0, "tel": [],
        "images": [], "assets": [], "scripts": 0, "forms": [], "jsonld": [], "offers": [], "index_blockers": [],
        "nap": {"phones": [], "addresses": [], "names": []},
        "blocks": [block("Home Lamps Contact", place="navigation"), block(head, "heading"),
                   *(block(t, under=(head,)) for t in texts), block("Harbor Lamp Company", place="footer")]} | (x or {})
    url = SITE + path
    return {"v": "arachne.v2", "url": url, "key": url, "kind": "PAGE", "state": "DONE", "reason": None, "status": 200,
            "outcome": "FETCHED", "ttfb_ms": 80, "wire_bytes": 5000, "sitemap": None, "headers": {}, "redirect_to": None, "depth": 1, "in_sitemap": True,
            "render": "NOT_NEEDED", "soft_404": False, "extract": extract, "rendered_extract": None,
            "second_look": {"state": "SAME", "signals": [], "status": 200}} | more


def answer(url: str, status: int, /, *, to: str | None = None, kind: str = "PAGE", **more: Any) -> dict[str, Any]:
    """An address that gave no page: an error, a redirect, or a file that was only asked for."""
    url = url if "://" in url else SITE + url
    return page("/", 0) | {"url": url, "key": url, "kind": kind, "status": status, "extract": None, "in_sitemap": False,
                           "redirect_to": SITE + to if to else None, "second_look": None} | more


def link(source: str, to: str, status: int | None = 200, state: str = "DONE", *, internal: bool = True) -> dict[str, Any]:
    to = to if "://" in to else SITE + to
    return {"v": "arachne.v2", "from": SITE + source, "to": to, "to_key": to, "internal": internal, "to_status": status,
            "to_state": state}


SUMMARY = {"v": "arachne.v2", "complete": True, "seed": SITE + "/", "soft_404_site": False}
HOME = page("/", 1, depth=0)
CLEAN = [HOME, *(page(f"/lamp-{n}", n) for n in range(2, 9))]
LINKS = [link("/", f"/lamp-{n}") for n in range(2, 9)]


def robots(text: str, state: str = "READ") -> dict[str, Any]:
    return {"v": "arachne.v2", "url": SITE + "/robots.txt", "state": state, "text": text, "text_truncated": False}


OPEN = (robots("User-agent: *\nDisallow: /admin\n"),)


def crawl(*pages: dict[str, Any], links: tuple[dict[str, Any], ...] = (), client: Client = OWN, linked: bool = True,
          rules: tuple[dict[str, Any], ...] = OPEN, **summary: Any) -> Result:
    """Judge the clean site with further pages, each linked from the home page unless said otherwise."""
    more = [link("/", p["url"], p["status"]) for p in pages if linked and p["kind"] == "PAGE" and p["status"] == 200]
    return judge([*CLEAN, *pages], [*LINKS, *more, *links], SUMMARY | summary, client, robots=rules)


def found(result: Result) -> dict[str, list[tuple[str, ...]]]:
    """rule -> the paths of each finding, the first one leading."""
    out: dict[str, list[tuple[str, ...]]] = {}
    for f in result.findings:
        out.setdefault(f.rule, []).append(tuple(u.removeprefix(SITE) for u in (f.url, *f.pages)))
    return out
