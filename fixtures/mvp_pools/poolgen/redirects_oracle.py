"""Independent re-derivation of SEO-X4's answers from the three lists alone (old URLs with keys, new pages with keys,
the crawl). Shares nothing with the generator but ``common``; written on ``urllib.parse`` (the agent has its own
strict parser), so a normalisation slip in either shows up as a disagreement.

Rules (spec SEO-X4 and the lane brief):
- URLs compare after RFC 3986 / RFC 9110 normalisation: scheme and host case, the default port and an empty path
  ("/") do not matter; path case, a trailing slash and the query do. A Location header resolves against the URL
  that sent it.
- Walk each old URL through the crawl: no row, a failed fetch (status null), any status other than 200, 301, 302,
  303, 307, 308, 404 or 410, or a redirect with no Location is ``unknown``. A repeat is a ``loop``. 404/410 is
  ``not_found`` (``redirect_to_not_found`` after a redirect). A 200 whose key differs from the old URL's key is a
  ``soft_404``; with no old key it is ``unverified``; else ``ok`` (no hop), ``ok_redirect`` (one 301/308 hop),
  ``temporary_redirect`` (one 302/303/307 hop) or ``chain`` (two or more hops).
- The target is the one new page with the old URL's key, crawled 200 with that key. Anything that cannot be
  justified that way goes to a person, never to the home page or a parent.
"""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit, urlunsplit

from . import common

REDIRECT = {301, 302, 303, 307, 308}
PERMANENT = {301, 308}
GONE = {404, 410}
MAX_HOPS = 10
FIX = {"not_found": "fix_404", "redirect_to_not_found": "fix_broken_redirect", "soft_404": "fix_soft_404",
       "chain": "collapse_chain", "loop": "break_loop", "temporary_redirect": "make_permanent", "ok": "migrate",
       "ok_redirect": "retarget"}


def norm(url: str, base: str | None = None) -> str:
    if base is not None:
        url = urljoin(base, url)
    p = urlsplit(url)
    default = {"http": 80, "https": 443}[p.scheme.lower()]
    netloc = p.hostname + (f":{p.port}" if p.port not in (None, default) else "")
    return urlunsplit((p.scheme.lower(), netloc, p.path or "/", p.query, ""))


def walk(start: str, crawl: dict) -> tuple[str, list, object]:
    """(state before the key check, hops, the final 200 row or None)."""
    seen, cur, hops = [norm(start)], norm(start), []
    while True:
        row = crawl.get(cur)
        if row is None or row["status"] is None:
            return "unknown", hops, None
        st = row["status"]
        if st == 200:
            return "page", hops, row
        if st in GONE:
            return ("redirect_to_not_found" if hops else "not_found"), hops, None
        if st not in REDIRECT or row["location"] is None:
            return "unknown", hops, None
        nxt = norm(row["location"], cur)
        hops.append(nxt)
        if nxt in seen:
            return "loop", hops, None
        if len(hops) > MAX_HOPS:
            return "unknown", hops, None
        seen.append(nxt)
        cur = nxt


def derive(site: dict) -> list[dict]:
    crawl = {norm(r["url"]): r for r in site["crawl"]}
    new = {norm(e["url"]): e for e in site["new_urls"]}
    out = []
    for entry in site["old_urls"]:
        url, key = entry["url"], entry["key"]
        state, hops, final = walk(url, crawl)
        if state == "page":
            if key is None:
                state = "unverified"
            elif final["key"] != key:
                state = "soft_404"
            elif not hops:
                state = "ok"
            elif len(hops) > 1:
                state = "chain"
            else:
                state = "ok_redirect" if crawl[norm(url)]["status"] in PERMANENT else "temporary_redirect"
        action, target, reason = "person", None, None
        src = norm(url)
        if state == "unknown":
            reason = "crawl_unusable"
        elif key is None:
            reason = "no_content_key"
        elif src in new:
            if new[src]["key"] == key and state == "ok":
                action, reason = "none", "ok"
            else:
                reason = "inventory_conflict" if new[src]["key"] == key else "source_is_live_page"
        else:
            cands = [e for e in site["new_urls"] if e["key"] == key]
            if not cands:
                reason = "no_matching_page"
            elif len(cands) > 1:
                reason = "ambiguous_target"
            else:
                t = norm(cands[0]["url"])
                row = crawl.get(t)
                if row is None or row["status"] != 200 or row["key"] != key:
                    reason = "target_not_live"
                elif state == "ok_redirect" and hops[-1] == t:
                    action, reason = "none", "ok_redirect"
                else:
                    action, target, reason = "redirect", cands[0]["url"], FIX[state]
        out.append({"old_url": url, "state": state, "hops": hops, "action": action, "target": target,
                    "reason": reason})
    return sorted(out, key=lambda r: r["old_url"])


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k.get("site_id"): k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(s["site_id"] for s in subjects):
        errors.append("answer rows do not match the sites one to one")
    for site in subjects:
        want = {"site_id": site["site_id"], "urls": derive(site)}
        got = by.get(site["site_id"])
        if common.differs(got, want):
            errors.append(f"{site['site_id']}: key disagrees with the lists")
    return errors
