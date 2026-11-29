"""SEO-X4 redirect / 404 / migration set (MVP spec v0.1): 50 fictional sites, each a migration map of 10-16 old URLs
(at least 500 URL rows per seed), with the crawl of every URL the walk can reach.

Each site has three lists, the inputs a real run would have:
- ``old_urls``: the URLs that must keep working (the old sitemap, backlink targets), each with its content key (the
  page's topic) or no key at all;
- ``new_urls``: the live pages of the new site (for a same-host clean-up, the current site), each with its key;
- ``crawl``: what a crawler saw for each URL it requested: status (``None`` when the fetch failed), the Location
  header as sent (absolute or root-relative), and the content key of a 200 body.

Site kinds: same-host clean-up, same-host restructure (new paths) and host move (new host, new or kept paths). Old
paths are folder style (``/dog-beds/plush``) or legacy query style (``/product?item=plush``, where two URLs share a
path and differ only in the query). Every row's answer is PLANTED: the generator writes it from the class it planted
(``_plant``), never by running rules; ``redirects_oracle`` re-derives every field from the three lists alone.

Classes (per old URL): ok, alias (host case, default port, empty path: the same URL, so no redirect), migrate,
ok_redirect, slash_ok (null and "not a fault" cases); not_found, redirect_to_404, chain, loop, soft_home (an existing
redirect to the home page), soft_template (a 200 "not found" page), temporary, case_variant, slash_404 (faults with a
justified target); loop_lost (a loop whose topic the new site lacks), no_match (the "send it to the home page" trap: no page carries the key), parent_only (only the
parent category exists: never a target), ambiguous, no_key, target_not_live (the new page itself redirects, 404s, is
not crawled or serves another page: mapping to it would chain or soft-404), no_key_page (no key, the URL answers 200),
inventory_conflict (404) and inventory_template (200 "not found"), reused (the old URL is
a live new page with other content) (to a person); fetch_failed, missing_crawl, server_error, missing_hop (dependency
failures: fail closed, to a person). Item slots 4 and 5 of every site are dealt from a per-seed deck (``DECKS``), so
every class is planted at least twice on any seed; the other slots are drawn.
"""

from __future__ import annotations

from . import common
from .common import Stream

POOL_ID = "seo-x4"
SITES = 50
KINDS = ("cleanup",) * 20 + ("restructure",) * 15 + ("host_move",) * 15
CATEGORIES = ("dog-beds", "cat-trees", "litter", "collars", "leashes", "bowls", "toys", "grooming", "carriers",
              "treats", "blankets", "scratchers")
ITEMS = ("plush", "orthopedic", "heated", "travel", "compact", "deluxe", "classic", "outdoor", "cooling", "bolster",
         "donut", "cave", "hammock", "tower", "condo", "sisal", "clumping", "pine", "crystal", "reflective",
         "padded", "braided", "ceramic", "slow-feed", "elevated", "squeaky", "rope", "puzzle", "brush", "clipper")
TEMPLATE_KEY = "template/not-found"
HOME_KEY = "home"
HOP_PREFIXES = ("archive", "moved", "legacy", "tmp", "old")

SAME_HOST_ONLY = ("ok", "alias", "case_variant", "slash_404", "slash_ok", "inventory_conflict",
                  "inventory_template", "reused")
COMMON = ("migrate", "ok_redirect", "temporary", "not_found", "redirect_to_404", "chain", "loop", "loop_lost",
          "soft_home", "soft_template", "no_match", "ambiguous", "no_key", "no_key_page", "target_not_live",
          "fetch_failed", "missing_crawl", "server_error", "missing_hop")
POOLS = {
    "cleanup": COMMON + SAME_HOST_ONLY + ("ok", "ok", "ok"),
    "restructure": COMMON + SAME_HOST_ONLY + ("migrate", "ok"),
    "host_move": COMMON + ("migrate", "migrate", "migrate", "ok_redirect"),
}
HOME_CLASSES = {"cleanup": ("ok", "alias"), "restructure": ("ok", "alias"), "host_move": ("migrate", "ok_redirect")}
CLASSES = tuple(sorted(set(COMMON + SAME_HOST_ONLY + ("parent_only",))))
# Coverage by construction: item slots 4 and 5 of every site are dealt from a per-seed shuffled deck, so on any seed
# every class is planted at least twice (35 same-host sites x 2 slots = 70 >= 2 x 28 classes), whatever the draws.
DEALT_SLOTS = (4, 5)
DECKS = {"same_host": CLASSES, "host_move": tuple(sorted(set(COMMON + ("parent_only",))))}


class _Site:
    """What one site's generator has planted so far: the three lists (by URL as written) and the answers."""

    def __init__(self, host: str, new_host: str) -> None:
        self.host, self.new_host = host, new_host
        self.old: dict[str, object] = {}
        self.new: dict[str, str] = {}
        self.crawl: dict[str, dict] = {}
        self.answers: list[dict] = []

    def add_new(self, url: str, key: str) -> None:
        if self.new.get(url, key) != key:
            raise AssertionError(f"generator planted two keys for {url}")
        self.new[url] = key

    def row(self, url: str, status, location=None, key=None) -> None:
        r = {"url": url, "status": status, "location": location, "key": key}
        if self.crawl.get(url, r) != r:
            raise AssertionError(f"generator planted two crawl rows for {url}")
        self.crawl[url] = r

    def page(self, url: str, key: str) -> None:
        """A live new page: listed and crawled 200 with its key."""
        self.add_new(url, key)
        self.row(url, 200, None, key)


def _split(url: str) -> tuple[str, str]:
    i = url.index("/", len("https://"))
    return url[:i], url[i:]


def _loc(s: Stream, cur: str, to: str) -> str:
    """The Location header a server might send: root-relative on the same host half the time, else absolute."""
    (h1, _), (h2, path) = _split(cur), _split(to)
    return path if h1 == h2 and s.chance(1, 2) else to


def _plant(site: _Site, s: Stream, cls: str, topic: tuple, paths: dict, home_new: str, extra_cat: str) -> None:
    host, new_host = site.host, site.new_host
    kind_t, cat, word = topic
    key = HOME_KEY if kind_t == "home" else f"category/{cat}" if kind_t == "category" else f"item/{cat}/{word}"
    slug = "home" if kind_t == "home" else cat if kind_t == "category" else f"{cat}/{word}"
    old = host + paths["old"]
    target = new_host + paths["new"]
    hops: list[str] = []
    state, action, tgt, reason = "ok", "none", None, "ok"
    old_key: object = key

    def hop(i: int) -> str:
        return f"{host}/{HOP_PREFIXES[i]}/{slug}"

    if cls in ("ok", "alias"):
        target = host + paths["old"]          # the page stays where it is
        written = target
        if cls == "alias":
            h, p = _split(target)
            variants = [h.upper().replace("HTTPS://", "https://") + p, h + ":443" + p, "HTTPS://" + h[8:] + p]
            if p == "/":
                variants.append(h)            # an empty path is "/" (RFC 9110 4.2.3)
            written = s.pick(variants)
        old = written
        site.page(target, key)
    elif cls == "migrate":
        site.row(old, 200, None, key)
        site.page(target, key)
        action, tgt, reason = "redirect", target, "migrate"
    elif cls in ("ok_redirect", "temporary"):
        code = s.pick((301, 308)) if cls == "ok_redirect" else s.pick((302, 303, 307))
        site.row(old, code, _loc(s, old, target))
        site.page(target, key)
        hops = [target]
        if cls == "ok_redirect":
            state, reason = "ok_redirect", "ok_redirect"
        else:
            state, action, tgt, reason = "temporary_redirect", "redirect", target, "make_permanent"
    elif cls in ("not_found", "case_variant", "slash_404"):
        if cls == "case_variant":
            h, p = _split(target)
            old = h + "/".join(part[:1].upper() + part[1:] for part in p.split("/"))
        elif cls == "slash_404":
            h, p = _split(target)
            base, q = (p.split("?", 1) + [""])[:2] if "?" in p else (p, "")
            base = base[:-1] if base.endswith("/") else base + "/"
            old = h + base + ("?" + q if q else "")
        site.row(old, s.pick((404, 410)))
        site.page(target, key)
        state, action, tgt, reason = "not_found", "redirect", target, "fix_404"
    elif cls == "slash_ok":
        h, p = _split(target)
        old = h + (p[:-1] if p.endswith("/") else p + "/")
        site.row(old, 301, _loc(s, old, target))
        site.page(target, key)
        state, hops, reason = "ok_redirect", [target], "ok_redirect"
    elif cls == "redirect_to_404":
        gone = f"{host}/gone/{slug}"
        site.row(old, s.pick((301, 302)), _loc(s, old, gone))
        site.row(gone, s.pick((404, 410)))
        site.page(target, key)
        state, hops, action, tgt, reason = "redirect_to_not_found", [gone], "redirect", target, "fix_broken_redirect"
    elif cls == "chain":
        n = s.between(2, 4)
        seq = [old] + [hop(i) for i in range(n - 1)] + [target]
        for a, b in zip(seq, seq[1:]):
            site.row(a, s.pick((301, 302, 307, 308)), _loc(s, a, b))
        site.page(target, key)
        state, hops, action, tgt, reason = "chain", seq[1:], "redirect", target, "collapse_chain"
    elif cls in ("loop", "loop_lost"):
        if s.chance(1, 2):
            seq = [old, hop(0), old]
        else:
            seq = [old, hop(0), hop(1), hop(0)]
        for a, b in zip(seq, seq[1:]):
            if a not in site.crawl:
                site.row(a, s.pick((301, 302, 308)), _loc(s, a, b))
        state, hops = "loop", seq[1:]
        if cls == "loop":
            site.page(target, key)
            action, tgt, reason = "redirect", target, "break_loop"
        else:
            action, reason = "person", "no_matching_page"
    elif cls == "soft_home":
        seq = [old] + ([hop(0)] if s.chance(1, 3) else []) + [home_new]
        for a, b in zip(seq, seq[1:]):
            site.row(a, 301, _loc(s, a, b))
        site.page(target, key)
        state, hops, action, tgt, reason = "soft_404", seq[1:], "redirect", target, "fix_soft_404"
    elif cls == "soft_template":
        site.row(old, 200, None, TEMPLATE_KEY)
        site.page(target, key)
        state, action, tgt, reason = "soft_404", "redirect", target, "fix_soft_404"
    elif cls == "no_match":
        how = s.pick(("404", "home", "template"))
        if how == "404":
            site.row(old, 404)
            state = "not_found"
        elif how == "home":
            site.row(old, 301, _loc(s, old, home_new))
            state, hops = "soft_404", [home_new]
        else:
            site.row(old, 200, None, TEMPLATE_KEY)
            state = "soft_404"
        action, reason = "person", "no_matching_page"
    elif cls == "parent_only":
        parent = new_host + paths["parent"]
        site.page(parent, f"category/{extra_cat}")
        if s.chance(1, 2):
            site.row(old, 404)
            state = "not_found"
        else:
            site.row(old, 301, _loc(s, old, parent))
            state, hops = "soft_404", [parent]
        action, reason = "person", "no_matching_page"
    elif cls == "ambiguous":
        site.row(old, 404)
        site.page(target, key)
        site.page(new_host + paths["alt"], key)
        state, action, reason = "not_found", "person", "ambiguous_target"
    elif cls in ("no_key", "no_key_page"):
        old_key = None
        if cls == "no_key":
            site.row(old, 404)
            state = "not_found"
        else:
            site.row(old, 200, None, key)
            state = "unverified"
        if s.chance(1, 2):
            site.page(target, key)
        action, reason = "person", "no_content_key"
    elif cls == "target_not_live":
        site.row(old, 404)
        site.add_new(target, key)
        how = s.pick(("404", "redirect", "uncrawled", "other"))
        if how == "404":
            site.row(target, 404)
        elif how == "redirect":
            site.row(target, 301, _loc(s, target, home_new))
        elif how == "other":
            site.row(target, 200, None, TEMPLATE_KEY)
        state, action, reason = "not_found", "person", "target_not_live"
    elif cls in ("inventory_conflict", "inventory_template"):
        old = host + paths["old"]
        site.add_new(old, key)
        if cls == "inventory_conflict":
            site.row(old, 404)
            state = "not_found"
        else:
            site.row(old, 200, None, TEMPLATE_KEY)
            state = "soft_404"
        action, reason = "person", "inventory_conflict"
    elif cls == "reused":
        other = f"promo/{word or cat}"
        site.page(old, other)               # the old URL is a live new page with other content
        site.page(target, key)
        state, action, reason = "soft_404", "person", "source_is_live_page"
    elif cls in ("fetch_failed", "missing_crawl", "server_error", "missing_hop"):
        if cls == "fetch_failed":
            site.row(old, None)
        elif cls == "server_error":
            site.row(old, s.pick((500, 502, 503, 429, 403)))
        elif cls == "missing_hop":
            if s.chance(1, 3):
                site.row(old, 301, None)            # a redirect with no Location header
            else:
                lost = hop(0)
                site.row(old, 301, _loc(s, old, lost))
                hops = [lost]
        site.page(target, key)
        state, action, reason = "unknown", "person", "crawl_unusable"
    else:
        raise AssertionError(cls)
    if old in site.old:
        raise AssertionError(f"generator planted {old} twice")
    site.old[old] = old_key
    site.answers.append({"old_url": old, "state": state, "hops": hops, "action": action, "target": tgt,
                         "reason": reason})


def _paths(kind: str, topic: tuple, legacy: bool, same_paths: bool, extra_cat: str) -> dict:
    kind_t, cat, word = topic
    if kind_t == "home":
        old = new = "/"
    elif legacy:
        old = f"/category?name={cat}" if kind_t == "category" else f"/product?item={word}"
    else:
        old = f"/{cat}/" if kind_t == "category" else f"/{cat}/{word}"
    if kind_t != "home":
        new = old if same_paths else f"/shop/{cat}/" if kind_t == "category" else f"/shop/{cat}/{word}/"
    alt = f"/sale/{cat}/" if kind_t == "category" else f"/sale/{cat}/{word}/"
    return {"old": old, "new": new, "alt": alt, "parent": f"/shop/{extra_cat}/"}


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    kinds = root.child("kinds").shuffled(KINDS)
    need = sum(k != "host_move" for k in kinds) * len(DEALT_SLOTS)
    deck_same = root.child("deck-same").shuffled([DECKS["same_host"][i % len(DECKS["same_host"])] for i in range(need)])
    deck_move = root.child("deck-move").shuffled(
        [DECKS["host_move"][i % len(DECKS["host_move"])] for i in range((SITES * len(DEALT_SLOTS)) - need)])
    subjects, key = [], []
    for i in range(SITES):
        s = root.child(f"s{i}")
        kind = kinds[i]
        tag = common.opaque_id("h", seed, i)[-6:]
        host = f"https://shop-{tag}.test"
        new_host = f"https://new-{tag}.test" if kind == "host_move" else host
        legacy = kind != "cleanup" and s.chance(1, 2)
        same_paths = kind == "host_move" and s.chance(1, 3)
        cats = s.shuffled(CATEGORIES)[:4]
        words = s.shuffled(ITEMS)
        n = s.between(10, 16)
        site = _Site(host, new_host)
        home_new = new_host + "/"
        for j in range(n):
            cs = s.child(f"u{j}")
            if j == 0:
                topic, cls = ("home", None, None), cs.pick(HOME_CLASSES[kind])
            elif j <= 3:
                topic, cls = ("category", cats[j - 1], None), cs.pick(POOLS[kind])
            else:
                if j in DEALT_SLOTS:
                    cls = (deck_move if kind == "host_move" else deck_same).pop()
                else:
                    cls = cs.pick(POOLS[kind] + ("parent_only",))
                topic = ("item", cats[3] if cls == "parent_only" else cats[j % 3], words[j])
            paths = _paths(kind, topic, legacy, same_paths, cats[3])
            _plant(site, cs.child("plant"), cls, topic, paths, home_new, cats[3])
        if home_new not in site.new:        # the new home is always live, whatever the home row planted
            site.page(home_new, HOME_KEY)
        lists = s.child("order")
        subjects.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "site_id": common.opaque_id("site", seed, i),
            "old_urls": lists.shuffled([{"url": u, "key": k} for u, k in site.old.items()]),
            "new_urls": lists.shuffled([{"url": u, "key": k} for u, k in site.new.items()]),
            "crawl": lists.shuffled(list(site.crawl.values())),
        })
        key.append({"site_id": subjects[-1]["site_id"], "urls": sorted(site.answers, key=lambda r: r["old_url"])})
    return subjects, key
