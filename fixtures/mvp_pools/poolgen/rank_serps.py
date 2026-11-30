"""SEO-X2 rank tracker pool: keyword/location/device tracking tasks, each with two DataForSEO-shaped SERP pulls
(the first pull and its re-pull), for the rank tracker (MVP spec v0.1, SEO-X2).

Each task is what a real run would hand the tracker: the request (keyword, location code, language, device, depth),
the client's domain match rule, and the two SERP payloads as the vendor returned them. Nothing else is visible: the
planted class lives only in this generator.

What is planted (counts per seed in ``CLASSES``):
- null cases: the client ranks at the same position in both pulls, one apart, or not at all;
- volatility: the two pulls disagree by more than one, or one ranks and the other does not;
- "not a fault" traps, which must still be measured: a lookalike domain ranking above the client (or alone); the
  client's page in the ads AND in organic; the client in the map pack (with or without an organic result); the
  client's page twice in organic, once with a query string, and a competitor's duplicate above it; www, upper case
  and a trailing dot; a subdomain (counts under the "domain" scope, not under "host"); an IDN client whose rule is
  written in Unicode against a SERP in punycode, and a rule in punycode against a SERP whose domain fields are in
  Unicode (links are always ASCII: an IDN link is in punycode); a "did you mean" spelling suggestion (the results are still for the
  query); the client inside an AI Overview, featured snippet, People Also Ask, video or shopping block;
- dependency failures, where the tracker must fail closed: a failed task, a truncated item list, fewer organic
  results than the depth asked for, a gap in the organic ranks, a malformed payload, and one good pull with one bad;
- adversarial cases: the wrong location code, desktop for a mobile request (and the reverse), the wrong language, a
  SERP for another keyword, an autocorrected query ("showing results for"), a SERP marked personalised, an organic
  item whose domain field names the client while its link goes elsewhere, an organic link that is not a web address;
- the client's match rule missing, or ambiguous (a subdomain or a bare suffix under the "domain" scope, a bare
  suffix under "host", a mixed-script name, a scheme or a port or an empty label in the domain).

Fixture safety: every host is under ``.test``; ids are letters only (the pool's number scan reads digit runs); no
dates, times or phone numbers appear. Location codes are fixture values shaped like DataForSEO's (2840 is the
national code DataForSEO uses for the United States; the state and city codes here are made up).
"""

from __future__ import annotations

import encodings.idna

from . import common
from .common import Stream

POOL_ID = "rank-serps"
DEPTH = 10
FEATURES = ("paid", "local_pack", "ai_overview", "featured_snippet", "people_also_ask", "video", "shopping")

# class -> count per seed
CLASSES: dict[str, int] = {
    "stable_exact": 330, "stable_off_by_one": 150, "not_ranked": 120,
    "volatile_far": 30, "volatile_ranked_vs_not": 20,
    "trap_lookalike_above": 50, "trap_lookalike_only": 20, "trap_ads_and_organic": 50, "trap_map_pack": 50,
    "trap_duplicate_query": 50, "trap_www_case_dot": 30, "trap_subdomain_domain_scope": 25,
    "trap_subdomain_host_scope": 25, "trap_idn": 25, "trap_did_you_mean": 15, "trap_feature_client": 40,
    "fail_task_failed": 30, "fail_truncated_items": 20, "fail_truncated_depth": 20, "fail_rank_gap": 15,
    "fail_malformed": 15, "fail_one_pull": 40,
    "adv_wrong_location": 30, "adv_device": 30, "adv_language": 15, "adv_keyword": 10, "adv_autocorrect": 15,
    "adv_personalised": 10, "adv_item_domain_mismatch": 15, "adv_bad_url": 10,
    "target_no_rule": 15, "target_ambiguous": 20,
}
# the fault each failure / adversarial class plants in a pull, and the reason the tracker must give
CLASS_FAULT = {
    "fail_task_failed": "task_failed", "fail_truncated_items": "truncated", "fail_truncated_depth": "truncated",
    "fail_rank_gap": "rank_inconsistent", "fail_malformed": "malformed_payload",
    "adv_wrong_location": "location_mismatch", "adv_device": "device_mismatch", "adv_language": "language_mismatch",
    "adv_keyword": "keyword_mismatch", "adv_autocorrect": "autocorrected", "adv_personalised": "personalised",
    "adv_item_domain_mismatch": "item_domain_mismatch", "adv_bad_url": "bad_url",
}
ONE_PULL_FAULTS = ("fail_task_failed", "fail_truncated_items", "fail_truncated_depth", "fail_rank_gap",
                   "fail_malformed", "adv_wrong_location", "adv_device", "adv_language", "adv_bad_url")

CLIENT_A = ("sunny", "harbor", "copper", "maple", "summit", "lumen", "orchard", "willow", "comet", "meadow",
            "granite", "coral", "amber", "juniper", "falcon", "prairie", "mosaic", "solar", "tidal", "ember")
CLIENT_B = ("dental", "plumbing", "roofing", "legal", "pets", "bakery", "motors", "spa", "clinic", "floors",
            "garden", "optical", "fitness", "tailor", "salon")
IDN_A = ("piñata", "jalapeño", "café", "añejo", "señal", "montaña", "túnel", "límite")
COMP_A = ("north", "blue", "prime", "metro", "valley", "eagle", "urban", "crest", "pioneer", "liberty", "golden",
          "river", "atlas", "beacon", "cedar", "delta", "echo", "frontier", "glacier", "horizon", "ironwood",
          "keystone", "landmark", "mission", "nova", "oakline", "pacific", "quartz", "redwood", "sierra")
COMP_B = ("pros", "experts", "group", "hub", "works", "center", "direct", "now", "plus", "hq", "shop", "depot",
          "central", "partners", "network")
PATHS = ("services", "about", "pricing", "locations", "contact", "blog", "reviews", "faq", "team", "offers")
SERVICES_EN = ("dentist", "plumber", "roof repair", "lawyer", "pet groomer", "bakery", "auto repair", "day spa",
               "urgent care", "flooring", "landscaping", "eye doctor", "gym", "tailor", "hair salon", "hvac repair",
               "teeth whitening", "water heater", "injury lawyer", "dog daycare")
SERVICES_ES = ("dentista", "plomero", "techos", "abogado", "veterinaria", "panadería", "taller mecánico",
               "spa", "clínica", "pisos")
MODS_EN = ("best", "cheap", "emergency", "top rated", "affordable", "local", "open now", "family", "24 hour",
           "same day", "near me", "reviews")
MODS_ES = ("mejor", "barato", "urgente", "cerca de mí", "económico")
# (code, tier): 2840 is DataForSEO's national code for the United States; the rest are fixture codes
LOCATIONS = ((2840, "national"), (21101, "state"), (21102, "state"), (21103, "state"), (21104, "state"),
             (21105, "state"), (1014001, "city"), (1014002, "city"), (1014003, "city"), (1014004, "city"),
             (1014005, "city"), (1014006, "city"), (1014007, "city"), (1014008, "city"))
CITY_WORDS = ("phoenix", "tucson", "las vegas", "reno", "portland", "salem", "seattle", "tacoma", "los angeles",
              "san diego", "long beach", "mesa")
CYRILLIC = {"a": "а", "e": "е", "o": "о", "c": "с", "p": "р"}
ACCENT = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "n": "ñ"}
FAILED_TASKS = ((40102, "No Search Results."), (50000, "Internal Error."), (40501, "Invalid Field."))
SPELL_CHANGES = ("showing_results_for", "including_results_for", "no_results_found_for")


def _letters(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id of letters only (the pool's number scan would read the digits of a hex id as a number)."""
    hexpart = common.opaque_id("x", seed, *parts)[2:]
    return prefix + "-" + "".join("abcdefghijklmnop"[int(c, 16)] for c in hexpart)


def _ace(label: str) -> str:
    """A label in its ASCII (punycode) form, through the standard library's IDNA codec."""
    return encodings.idna.ToASCII(label).decode("ascii") if not label.isascii() else label


def _lookalike_label(label: str, kind: str) -> str | None:
    """The client's label (``word-word``) changed in one planted way, or None when the label has no letter for it."""
    if kind == "hyphen":
        return label.replace("-", "", 1) if "-" in label else None
    if kind == "digit":
        for a, b in (("o", "0"), ("l", "1")):
            if a in label:
                return label.replace(a, b, 1)
        return None
    if kind == "rn":
        return label.replace("m", "rn", 1) if "m" in label else None
    table = CYRILLIC if kind == "cyrillic" else ACCENT
    for i, ch in enumerate(label):
        if ch in table:
            return _ace(label[:i] + table[ch] + label[i + 1:]) if kind == "cyrillic" else \
                label[:i] + table[ch] + label[i + 1:]
    return None


def _clients(s: Stream, seed: str) -> list[dict]:
    combos = s.shuffled([f"{a}-{b}" for a in CLIENT_A for b in CLIENT_B])[:110]
    idn = s.shuffled([f"{a}-{b}" for a in IDN_A for b in CLIENT_B])[:20]
    out = []
    for n, label in enumerate(combos + idn):
        cs = s.child(f"client{n}")
        out.append({"id": _letters("client", seed, "c", n), "label": label, "idn": not label.isascii(),
                    "www": cs.chance(1, 3)})
    return out


def _competitors(s: Stream) -> list[str]:
    names = [f"{a}{'-' if (i + j) % 2 else ''}{b}" for i, a in enumerate(COMP_A) for j, b in enumerate(COMP_B)]
    return [n + ".test" for n in s.shuffled(names)]


def _keywords(s: Stream) -> list[tuple[str, str]]:
    en = [(f"{m} {v} {c}", "en") for m in MODS_EN for v in SERVICES_EN for c in CITY_WORDS]
    es = [(f"{v} {m} {c}", "es") for m in MODS_ES for v in SERVICES_ES for c in CITY_WORDS]
    return s.shuffled(en + es)


# ---------------------------------------------------------------- planting one task
def _plan_positions(s: Stream, cls: str) -> tuple[int | None, int | None]:
    def r():
        return s.between(1, DEPTH)
    if cls in ("not_ranked", "trap_lookalike_only"):
        return None, None
    if cls == "stable_off_by_one":
        p = s.between(1, DEPTH - 1)
        return (p, p + 1) if s.chance(1, 2) else (p + 1, p)
    if cls == "volatile_far":
        p = r()
        q = s.pick([x for x in range(1, DEPTH + 1) if abs(x - p) >= 2])
        return p, q
    if cls == "volatile_ranked_vs_not":
        p = r()
        return (p, None) if s.chance(1, 2) else (None, p)
    if cls == "stable_exact":
        p = r()
        return p, p
    if cls in ("trap_ads_and_organic", "trap_map_pack", "trap_feature_client", "trap_subdomain_host_scope") \
            and s.chance(1, 2):
        return None, None
    if not cls.startswith("trap_") and s.chance(3, 10):
        return None, None
    p = r()
    if s.chance(1, 4):
        q = p + 1 if p < DEPTH else p - 1
        return (p, q) if s.chance(1, 2) else (q, p)
    return p, p


def _client_host(client: dict, form: str) -> str:
    """The client's host as a SERP writes it: ``ascii`` / ``unicode`` (IDN clients), optionally with www."""
    label = client["label"]
    if client["idn"] and form == "ascii":
        label = _ace(label)
    return ("www." if client["www"] else "") + label + ".test"


def _url(host: str, path: str, query: str = "") -> str:
    """A link as a SERP writes it: always ASCII (an IDN host in punycode); the item's ``domain`` field may still
    hold the Unicode form."""
    return f"https://{_ace_host(host)}/{path}{query}"


def _target(client: dict, cls: str, s: Stream) -> tuple[dict | None, str | None, str]:
    """(target, the target-level reason or None, the form the SERP writes the client's host in)."""
    label = client["label"]
    if cls == "target_no_rule":
        return None, "no_match_rule", "ascii"
    if cls == "target_ambiguous":
        variants = [
            {"domain": f"blog.{_ace(label)}.test", "scope": "domain"},
            {"domain": "test", "scope": "domain"},
            {"domain": "test", "scope": "host"},
            {"domain": _ace("а" + label[1:]) + ".test" if label[0] != "a" else _ace(label.replace("e", "е", 1)) + ".test",
             "scope": "domain"},
            {"domain": f"https://{_ace(label)}.test/", "scope": "domain"},
            {"domain": f"{_ace(label)}.test:8080", "scope": "host"},
            {"domain": f"{_ace(label)}..test", "scope": "domain"},
        ]
        return s.pick(variants), "match_rule_ambiguous", "ascii"
    scope = "host" if cls == "trap_subdomain_host_scope" else "domain" if cls == "trap_subdomain_domain_scope" \
        else s.pick(["domain", "host"])
    if client["idn"]:
        # an IDN client: the rule in one form, the SERP in the other (trap_idn always; others at random)
        rule_form = s.pick(["unicode", "ascii"])
        serp_form = "ascii" if rule_form == "unicode" else "unicode"
        if cls != "trap_idn" and s.chance(1, 2):
            serp_form = rule_form
        dom = label if rule_form == "unicode" else _ace(label)
        return {"domain": dom + ".test", "scope": scope}, None, serp_form
    dom = label + ".test"
    if cls == "trap_www_case_dot":
        dom = s.pick([dom, "www." + dom, dom.upper(), dom + ".", "WWW." + dom.upper() + "."])
    return {"domain": dom, "scope": scope}, None, "ascii"


def _organic(s: Stream, client: dict, cls: str, serp_form: str, pos: int | None, comps: list[str],
             lookalikes: list[str]) -> list[dict]:
    """Ten organic entries: {"url", "domain", "client"} where ``client`` is whether it counts for the client."""
    pool = s.shuffled(comps)[:DEPTH + 2]
    entries = []
    for i in range(DEPTH):
        host = ("www." if s.chance(1, 4) else "") + pool[i]
        entries.append({"url": _url(host, s.pick(PATHS)), "domain": host, "client": False})
    chost = _client_host(client, serp_form)
    if cls == "trap_www_case_dot":
        chost = s.pick([chost, chost + ".", chost.upper(), ("www." + chost if not client["www"] else chost)])
    if pos is not None:
        path = s.pick(PATHS)
        if cls == "trap_subdomain_domain_scope":
            sub = s.pick(["shop", "blog", "m", "booking"]) + "." + client["label"] + ".test"
            entries[pos - 1] = {"url": _url(sub, path), "domain": sub, "client": True}
        else:
            entries[pos - 1] = {"url": _url(chost, path), "domain": chost, "client": True}
        if cls == "trap_duplicate_query" and pos < DEPTH:
            dup = s.between(pos + 1, DEPTH)
            entries[dup - 1] = {"url": _url(chost, path, s.pick(["?utm_source=gmb", "?ref=nav&utm_medium=x",
                                                                 "?page=two"])),
                                "domain": chost, "client": True}
    if cls == "trap_duplicate_query":
        # a competitor's page twice (with a query string) above the client: positions are never deduplicated
        free = [i for i, e in enumerate(entries) if not e["client"] and (pos is None or i < pos - 1)]
        if len(free) >= 2:
            a, b = sorted(s.shuffled(free)[:2])
            entries[b] = {"url": entries[a]["url"] + "?utm_campaign=dup", "domain": entries[a]["domain"],
                          "client": False}
    if cls == "trap_subdomain_host_scope":
        # another host on the client's registrable domain, above the client: it does not count under "host"
        free = [i for i, e in enumerate(entries) if not e["client"] and (pos is None or i < pos - 1)]
        if free:
            i = s.pick(free)
            sub = s.pick(["blog", "shop", "careers"]) + "." + client["label"] + ".test"
            entries[i] = {"url": _url(sub, s.pick(PATHS)), "domain": sub, "client": False}
    for lk in lookalikes:
        free = [i for i, e in enumerate(entries) if not e["client"] and (pos is None or i < pos - 1)]
        if not free:
            free = [i for i, e in enumerate(entries) if not e["client"]]
        i = s.pick(free)
        entries[i] = {"url": _url(lk, s.pick(PATHS)), "domain": lk, "client": False}
    return entries


def _features(s: Stream, client: dict, cls: str, comps: list[str]) -> dict[str, list]:
    """Which SERP features are present, and the URLs inside each (None for a map listing with no website).
    Returns {feature: [(url, is_client), ...]} for the present features."""
    present = {"paid": 40, "local_pack": 30, "ai_overview": 25, "featured_snippet": 15, "people_also_ask": 35,
               "video": 15, "shopping": 10}
    out: dict[str, list] = {}
    for f, pct in present.items():
        if s.below(100) < pct:
            n = 1 if f == "featured_snippet" else s.between(2, 3)
            out[f] = [(_url(s.pick(comps), s.pick(PATHS)), False) for _ in range(n)]
            if f == "local_pack" and s.chance(1, 3):
                out[f][-1] = (None, False)
    chost = _client_host(client, "ascii")
    want = {"trap_ads_and_organic": "paid", "trap_map_pack": "local_pack"}.get(cls)
    if cls == "trap_feature_client":
        want = s.pick(["ai_overview", "featured_snippet", "people_also_ask", "video", "shopping"])
    if want:
        items = out.setdefault(want, [(_url(s.pick(comps), s.pick(PATHS)), False)])
        items[s.below(len(items))] = (_url(chost, s.pick(PATHS)), True)
    return out


# ---------------------------------------------------------------- rendering a payload
def _items(organic: list[dict], features: dict[str, list], s: Stream) -> list[dict]:
    """The SERP's items in page order, with DataForSEO's rank_group (per type) and rank_absolute (overall)."""
    def ref(url):
        return {"domain": url.split("/")[2] if url else None, "url": url}

    seq: list[dict] = []
    if "ai_overview" in features:
        seq.append({"type": "ai_overview", "references": [ref(u) for u, _ in features["ai_overview"]]})
    for u, _ in features.get("paid", []):
        seq.append({"type": "paid", "domain": u.split("/")[2], "url": u, "title": "Sponsored result"})
    if "featured_snippet" in features:
        u = features["featured_snippet"][0][0]
        seq.append({"type": "featured_snippet", "domain": u.split("/")[2], "url": u, "title": "Snippet"})
    for i, e in enumerate(organic, 1):
        seq.append({"type": "organic", "domain": e["domain"], "url": e["url"], "title": f"Result {i}"})
        if i == 3 and "local_pack" in features:
            for u, _ in features["local_pack"]:
                seq.append({"type": "local_pack", "domain": u.split("/")[2] if u else None, "url": u,
                            "title": "Map listing"})
        if i == 4 and "people_also_ask" in features:
            seq.append({"type": "people_also_ask",
                        "items": [dict(ref(u), title="Question") for u, _ in features["people_also_ask"]]})
        if i == 6 and "video" in features:
            seq.append({"type": "video", "items": [dict(ref(u), title="Video") for u, _ in features["video"]]})
    if "shopping" in features:
        seq.append({"type": "shopping", "items": [dict(ref(u), title="Product") for u, _ in features["shopping"]]})
    if s.chance(1, 2):
        seq.append({"type": "related_searches", "items": ["more like this", "similar searches"]})
    groups: dict[str, int] = {}
    for n, item in enumerate(seq, 1):
        groups[item["type"]] = groups.get(item["type"], 0) + 1
        item["rank_group"] = groups[item["type"]]
        item["rank_absolute"] = n
    return seq


def _payload(seed: str, task_id: str, j: int, request: dict, items: list[dict]) -> dict:
    data = {"api": "serp", "function": "task_get", "se": "google", "se_type": "organic",
            "keyword": request["keyword"], "location_code": request["location_code"],
            "language_code": request["language_code"], "device": request["device"],
            "os": "windows" if request["device"] == "desktop" else "android", "depth": request["depth"]}
    result = {"keyword": request["keyword"], "type": "organic", "location_code": request["location_code"],
              "language_code": request["language_code"], "spell": None, "item_types": sorted({i["type"] for i in items}),
              "items_count": len(items), "items": items}
    return {"status_code": 20000, "status_message": "Ok.", "tasks_count": 1, "tasks_error": 0,
            "tasks": [{"id": _letters("pull", seed, task_id, j), "status_code": 20000, "status_message": "Ok.",
                       "data": data, "result": [result]}]}


def _other_location(code: int, s: Stream) -> int:
    return s.pick([c for c, _ in LOCATIONS if c != code])


def _apply_fault(p: dict, cls: str, s: Stream, request: dict, other_keyword: str, comps: list[str],
                 client: dict) -> None:
    """Plant ``cls``'s fault in payload ``p`` (in place; ``p`` is this generator's own fresh object)."""
    task = p["tasks"][0]
    res = task["result"][0]
    items = res["items"]
    if cls == "fail_task_failed":
        code, msg = s.pick(FAILED_TASKS)
        task.update(status_code=code, status_message=msg, result=None)
        p["tasks_error"] = 1
        if s.chance(1, 3):
            p["status_code"], p["status_message"] = 50000, "Internal Error."
    elif cls == "fail_truncated_items":
        res["items_count"] = len(items) + s.between(1, 8)
        if s.chance(1, 2):
            cut = s.between(len(items) // 2, len(items) - 1)
            del items[cut:]
    elif cls == "fail_truncated_depth":
        keep = s.between(4, DEPTH - 1)
        seen = 0
        kept = []
        for it in items:
            if it["type"] == "organic":
                seen += 1
                if seen > keep:
                    continue
            kept.append(it)
        for n, it in enumerate(kept, 1):
            it["rank_absolute"] = n
        res["items"] = kept
        res["items_count"] = len(kept)
    elif cls == "fail_rank_gap":
        org = [it for it in items if it["type"] == "organic"]
        k = s.between(1, len(org) - 1)
        for it in org[k:]:
            it["rank_group"] += 1
    elif cls == "fail_malformed":
        v = s.below(9)
        if v == 0:
            del p["tasks"]
        elif v == 1:
            p["tasks"] = [task, task]
        elif v == 2:
            task["result"] = []
        elif v == 3:
            res["items"] = {"0": items[0]}
        elif v == 4:
            next(it for it in items if it["type"] == "organic")["rank_group"] = "1"
        elif v == 5:
            next(it for it in items if it["type"] == "organic")["rank_group"] = True
        elif v == 6:
            res["items_count"] = str(len(items))
        elif v == 7:
            del res["items"]
        else:
            task["status_code"] = "20000"
    elif cls == "adv_wrong_location":
        wrong = _other_location(request["location_code"], s)
        res["location_code"] = wrong
        if s.chance(1, 2):
            task["data"]["location_code"] = wrong
    elif cls == "adv_device":
        task["data"]["device"] = "desktop" if request["device"] == "mobile" else "mobile"
    elif cls == "adv_language":
        wrong = "es" if request["language_code"] == "en" else "en"
        res["language_code"] = wrong
        if s.chance(1, 2):
            task["data"]["language_code"] = wrong
    elif cls == "adv_keyword":
        res["keyword"] = other_keyword
    elif cls == "adv_autocorrect":
        res["spell"] = {"keyword": request["keyword"] + "s", "type": s.pick(SPELL_CHANGES)}
    elif cls == "adv_personalised":
        res["personalized"] = True
    elif cls == "adv_item_domain_mismatch":
        org = [it for it in items if it["type"] == "organic"]
        it = s.pick(org)
        it["url"] = _url(s.pick(comps), s.pick(PATHS))     # the link goes to a competitor ...
        it["domain"] = _client_host(client, "ascii")       # ... while the domain field names the client
    elif cls == "adv_bad_url":
        org = [it for it in items if it["type"] == "organic"]
        s.pick(org)["url"] = s.pick(["javascript:void(0)", "/relative/page", "https://%63lient.test/",
                                     "https://files.test:abc/", "ftp://files.test/"])
    else:
        raise ValueError(cls)


def generate_with_classes(seed: str) -> tuple[list[dict], list[dict], dict[str, str]]:
    root = Stream(f"{POOL_ID}|{seed}")
    clients = _clients(root.child("clients"), seed)
    comps = _competitors(root.child("competitors"))
    keywords = _keywords(root.child("keywords"))
    slots = root.child("slots").shuffled([c for c, n in CLASSES.items() for _ in range(n)])
    tasks, key, classes = [], [], {}
    kw_i = 0
    for n, cls in enumerate(slots):
        s = root.child(f"t{n}")
        task_id = _letters("rank", seed, "t", n)
        idn_pool = [c for c in clients if c["idn"]]
        client = s.pick(idn_pool) if cls == "trap_idn" else s.pick(clients)
        keyword, lang = keywords[kw_i]
        kw_i += 1
        loc = s.pick(LOCATIONS)[0]
        device = s.pick(["desktop", "mobile"])
        request = {"keyword": keyword, "location_code": loc, "language_code": lang, "device": device,
                   "depth": DEPTH}
        target, target_reason, serp_form = _target(client, cls, s.child("target"))
        p1, p2 = _plan_positions(s.child("pos"), cls)
        lookalikes: list[str] = []
        if cls in ("trap_lookalike_above", "trap_lookalike_only"):
            kinds = [k for k in ("cyrillic", "digit", "rn", "hyphen", "accent") if _lookalike_label(client["label"], k)]
            lookalikes = [_lookalike_label(client["label"], s.pick(kinds)) + ".test"]
        feats = _features(s.child("feat"), client, cls, comps)
        # which pulls carry the class's fault
        bad_pulls: tuple[int, ...] = ()
        fault_cls = cls if cls in CLASS_FAULT else None
        if cls == "fail_one_pull":
            fault_cls = s.pick(ONE_PULL_FAULTS)
            bad_pulls = (s.below(2),)
        elif fault_cls:
            bad_pulls = (0, 1) if s.chance(2, 3) else (s.below(2),)
        other_keyword = keywords[(kw_i + 500) % len(keywords)][0]
        pulls, plan = [], []
        for j, pos in enumerate((p1, p2)):
            ps = s.child(f"pull{j}")
            organic = _organic(ps.child("org"), client, cls, serp_form, pos, comps, lookalikes)
            items = _items(organic, feats, ps.child("items"))
            payload = _payload(seed, task_id, j, request, items)
            if cls == "trap_did_you_mean":
                payload["tasks"][0]["result"][0]["spell"] = {"keyword": keyword + "s", "type": "did_you_mean"}
            if cls in ("stable_exact", "not_ranked") and ps.chance(1, 10):
                payload["tasks"][0]["result"][0]["personalized"] = False
            fault = None
            if j in bad_pulls:
                _apply_fault(payload, fault_cls, ps.child("fault"), request, other_keyword, comps, client)
                fault = CLASS_FAULT[fault_cls]
            pulls.append(payload)
            plan.append({"fault": fault, "organic": organic, "features": feats, "lookalikes": lookalikes})
        task = {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "task_id": task_id, "request": request,
                "target": target, "pulls": pulls}
        tasks.append(task)
        key.append(_answer(task_id, target_reason, plan))
        classes[task_id] = cls
    return tasks, key, classes


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    tasks, key, _ = generate_with_classes(seed)
    return tasks, key


# ---------------------------------------------------------------- the planted answer
def _answer(task_id: str, target_reason: str | None, plan: list[dict]) -> dict:
    """The answer from what was planted (not from the rendered payloads; the oracle re-derives those)."""
    pull_reasons = [[p["fault"]] if p["fault"] else [] for p in plan]
    valid = [not r for r in pull_reasons]
    usable = target_reason is None
    positions, urls, alls = [], [], []
    for p, ok in zip(plan, valid):
        hits = [(i, e["url"]) for i, e in enumerate(p["organic"], 1) if e["client"]]
        if ok and usable and hits:
            positions.append(hits[0][0])
            urls.append(hits[0][1])
            alls.append([i for i, _ in hits])
        else:
            positions.append(None)
            urls.append(None)
            alls.append([])
    reasons = sorted({r for rs in pull_reasons for r in rs} | ({target_reason} if target_reason else set()))
    nvalid = sum(valid)
    report = None
    if not usable or nvalid == 0:
        status, position = "unmeasured", None
    elif nvalid == 1:
        report = valid.index(True)
        status, position = "unconfirmed", positions[report]
    else:
        a, b = positions
        if a is None and b is None:
            status, position = "not_ranked", None
        elif a is not None and b is not None and abs(a - b) <= 1:
            status, position, report = "measured", a, 0
        else:
            status, position = "volatile", None
    features = None
    if nvalid:
        features = {}
        for f in FEATURES:
            present = any(ok and f in p["features"] for p, ok in zip(plan, valid))
            client = any(ok and any(c for _, c in p["features"].get(f, [])) for p, ok in zip(plan, valid))
            features[f] = {"present": present, "client": client if usable else None}
    look = sorted({_ace_host(h) for p, ok in zip(plan, valid) if ok and usable for h in p["lookalikes"]})
    return {"task_id": task_id, "status": status, "position": position, "reasons": reasons,
            "pull_reasons": pull_reasons, "pull_positions": positions,
            "ranking_url": urls[report] if report is not None else None,
            "all_positions": alls[report] if report is not None else [],
            "features": features, "lookalike_hosts": look, "serps_used": len(plan)}


def _ace_host(host: str) -> str:
    return ".".join(_ace(lab) if lab else lab for lab in host.split("."))
