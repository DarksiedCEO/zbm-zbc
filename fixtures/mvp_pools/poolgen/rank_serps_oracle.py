"""Independent re-derivation of SEO-X2's answers from the rendered tracking tasks alone (the request, the client's
match rule and the two SERP payloads), never from what the generator planted.

Rules (the spec's, written out here a second time on purpose, with this module's own parsing):
- a pull counts only if its payload has the documented shape, the task succeeded (20000 at both levels), the SERP is
  for the requested location, language, device and keyword, no query change was applied ("showing results for" and
  the like; "did you mean" is only a suggestion), it is not marked personalised, the item list is complete
  (``items_count`` equals the list and at least ``depth`` organic results are present), the ranks are consistent
  (overall ranks 1..n in order, organic ranks 1..k in order), and every organic link is a readable web address whose
  host equals the item's own domain field;
- the client is matched by the link's host: under "domain" any host on the client's registrable domain, under
  "host" that host only (one leading "www." ignored on both sides); hosts compare in their ASCII (punycode) form,
  lower case, one trailing dot ignored;
- positions are organic ranks (never deduplicated); ads, map pack and the other features are reported apart;
- two valid pulls one apart or less: measured at the first pull's position; further apart, or one ranked and one
  not: volatile; neither ranked: not_ranked; one valid pull: unconfirmed; none, or no usable rule: unmeasured.
"""

from __future__ import annotations

import encodings.idna
import unicodedata

from . import common

FEATURES = ("paid", "local_pack", "ai_overview", "featured_snippet", "people_also_ask", "video", "shopping")
QUERY_CHANGED = ("showing_results_for", "including_results_for", "no_results_found_for")
HOMOGLYPH = {"а": "a", "е": "e", "о": "o", "с": "c", "р": "p"}


class _Bad(Exception):
    pass


def _label_ascii(label: str) -> str | None:
    if not label or len(label) > 63:
        return None
    if label.isascii():
        if not all(c.isalnum() or c == "-" for c in label) or label[0] == "-" or label[-1] == "-":
            return None
        if label.startswith("xn--"):
            try:
                uni = encodings.idna.ToUnicode(label)
            except UnicodeError:
                return None
            if uni.isascii() or _label_ascii(uni) != label:
                return None
        return label
    if unicodedata.normalize("NFKC", label) != label or \
            not all(unicodedata.category(c)[0] in "LMN" or c == "-" for c in label):
        return None
    try:
        return encodings.idna.ToASCII(label).decode("ascii").lower()
    except UnicodeError:
        return None


def _fold(label: str) -> str | None:
    """ASCII first: an ASCII label lower-cases A-Z only; a non-ASCII label must be NFKC-stable and hold no character
    whose lower case is ASCII (the Kelvin sign is never "k") before it is lower-cased."""
    if label.isascii():
        return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in label)
    if unicodedata.normalize("NFKC", label) != label:
        return None
    for c in label:
        if not c.isascii() and any(x.isascii() for x in c.lower()):
            return None
    low = label.lower()
    return low if unicodedata.normalize("NFKC", low) == low else None


def _host(raw) -> str | None:
    """A host in ASCII form, lower case, one trailing dot dropped; None when it cannot be read."""
    if type(raw) is not str or not raw or any(unicodedata.category(c)[0] == "C" for c in raw):
        return None
    h = raw[:-1] if raw.endswith(".") else raw
    labels = [_fold(x) for x in h.split(".")]
    if any(x is None for x in labels):
        return None
    out = [_label_ascii(x) for x in labels]
    if any(x is None for x in out):
        return None
    return ".".join(out)


def _url_host(url) -> str | None:
    if type(url) is not str or not url.isascii():
        return None
    low = url[:8].lower()
    if not (low.startswith("https://") or low.startswith("http://")):
        return None
    rest = url.split("://", 1)[1]
    end = len(rest)
    for ch in "/?#":
        if ch in rest:
            end = min(end, rest.index(ch))
    netloc = rest[:end]
    if any(c in netloc for c in "@%\\ ") or not netloc:
        return None
    if ":" in netloc:
        netloc, port = netloc.rsplit(":", 1)
        if not port.isdigit():
            return None
    return _host(netloc)


def _scripts(text: str) -> set:
    out = set()
    for c in text:
        if c.isalpha():
            out.add("LATIN" if c.isascii() else unicodedata.name(c).split()[0])
    return out


def _target(target):
    """(match rule, reason): ("domain"|"host", ascii name) or (None, reason)."""
    if target is None:
        return None, "no_match_rule"
    dom, scope = target["domain"], target["scope"]
    if any(c in dom for c in ":/@"):
        return None, "match_rule_ambiguous"
    h = _host(dom)
    if h is None:
        return None, "match_rule_ambiguous"
    for lab in h.split("."):
        uni = encodings.idna.ToUnicode(lab) if lab.startswith("xn--") else lab
        if len(_scripts(uni)) > 1:
            return None, "match_rule_ambiguous"
    if h.startswith("www."):
        h = h[4:]
    parts = h.split(".")
    if len(parts) < 2 or (scope == "domain" and len(parts) != 2):
        return None, "match_rule_ambiguous"
    return (scope, h), None


def _registrable(h: str) -> str:
    return ".".join(h.split(".")[-2:])


def _is_client(rule, url) -> bool:
    h = _url_host(url)
    if rule is None or h is None:
        return False
    scope, name = rule
    if scope == "domain":
        return _registrable(h) == name
    return (h[4:] if h.startswith("www.") else h) == name


def _skeleton(name: str) -> str:
    out = []
    for lab in name.split("."):
        uni = encodings.idna.ToUnicode(lab) if lab.startswith("xn--") else lab
        uni = "".join(HOMOGLYPH.get(c, c) for c in uni)
        uni = "".join(c for c in unicodedata.normalize("NFKD", uni) if not unicodedata.combining(c)).lower()
        out.append(uni.replace("0", "o").replace("1", "l").replace("rn", "m").replace("-", ""))
    return ".".join(out)


def _pull(request: dict, p) -> tuple[list[str], list[dict] | None]:
    """(reasons, items) for one pull; items None when the pull's shape could not be read."""
    try:
        if type(p) is not dict or type(p.get("status_code")) is not int or type(p.get("tasks")) is not list \
                or len(p["tasks"]) != 1 or type(p["tasks"][0]) is not dict:
            raise _Bad
        t = p["tasks"][0]
        if type(t.get("status_code")) is not int:
            raise _Bad
        if p["status_code"] != 20000 or t["status_code"] != 20000:
            return ["task_failed"], None
        data, res = t.get("data"), t.get("result")
        if type(data) is not dict or type(res) is not list or len(res) != 1 or type(res[0]) is not dict:
            raise _Bad
        r = res[0]
        for obj, field, kind in ((r, "keyword", str), (r, "location_code", int), (r, "language_code", str),
                                 (data, "keyword", str), (data, "location_code", int),
                                 (data, "language_code", str), (data, "device", str)):
            if type(obj.get(field)) is not kind:
                raise _Bad
        if r.get("spell") is not None and (type(r["spell"]) is not dict or type(r["spell"].get("type")) is not str):
            raise _Bad
        items = r.get("items")
        if type(items) is not list or type(r.get("items_count")) is not int:
            raise _Bad
        for it in items:
            if type(it) is not dict or type(it.get("type")) is not str or type(it.get("rank_group")) is not int \
                    or type(it.get("rank_absolute")) is not int:
                raise _Bad
    except _Bad:
        return ["malformed_payload"], None
    reasons = []
    if r["location_code"] != request["location_code"] or data["location_code"] != request["location_code"]:
        reasons.append("location_mismatch")
    if r["language_code"] != request["language_code"] or data["language_code"] != request["language_code"]:
        reasons.append("language_mismatch")
    if data["device"] != request["device"]:
        reasons.append("device_mismatch")
    if r["keyword"] != request["keyword"] or data["keyword"] != request["keyword"]:
        reasons.append("keyword_mismatch")
    if r["spell"] is not None and r["spell"]["type"] in QUERY_CHANGED:
        reasons.append("autocorrected")
    if r.get("personalized", False) is not False:
        reasons.append("personalised")
    organic = [it for it in items if it["type"] == "organic"]
    if r["items_count"] != len(items) or len(organic) < request["depth"]:
        reasons.append("truncated")
    if [it["rank_absolute"] for it in items] != list(range(1, len(items) + 1)) or \
            [it["rank_group"] for it in organic] != list(range(1, len(organic) + 1)):
        reasons.append("rank_inconsistent")
    for it in organic:
        h = _url_host(it["url"])
        if h is None:
            reasons.append("bad_url")
        elif _host(it["domain"]) != h:
            reasons.append("item_domain_mismatch")
    return sorted(set(reasons)), items


def _feature_urls(it: dict) -> list:
    if it["type"] in ("paid", "local_pack", "featured_snippet"):
        return [it["url"]]
    key = "references" if it["type"] == "ai_overview" else "items"
    return [x["url"] for x in it[key]]


def derive(task: dict) -> dict:
    request = task["request"]
    rule, target_reason = _target(task["target"])
    pulls = [_pull(request, p) for p in task["pulls"]]
    pull_reasons = [r for r, _ in pulls]
    valid = [not r for r in pull_reasons]
    positions, urls, alls = [], [], []
    feats = {f: [False, False] for f in FEATURES}
    looks = set()
    for (reasons, items), ok in zip(pulls, valid):
        hits = []
        if ok:
            organic = [it for it in items if it["type"] == "organic"][: request["depth"]]
            for it in organic:
                if _is_client(rule, it["url"]):
                    hits.append((it["rank_group"], it["url"]))
            for it in items:
                if it["type"] in FEATURES:
                    feats[it["type"]][0] = True
                    if any(_is_client(rule, u) for u in _feature_urls(it)):
                        feats[it["type"]][1] = True
            if rule is not None:
                for it in items:
                    for u in ([it["url"]] if it["type"] == "organic" else
                              _feature_urls(it) if it["type"] in FEATURES else []):
                        h = _url_host(u)
                        if h and _registrable(h) != _registrable(rule[1]) and \
                                _skeleton(_registrable(h)) == _skeleton(_registrable(rule[1])):
                            looks.add(_registrable(h))
        positions.append(hits[0][0] if hits else None)
        urls.append(hits[0][1] if hits else None)
        alls.append([g for g, _ in hits])
    nvalid = sum(valid)
    report = None
    if rule is None or nvalid == 0:
        status, position = "unmeasured", None
        positions = [None] * len(pulls) if rule is None else positions
    elif nvalid == 1:
        report = valid.index(True)
        status, position = "unconfirmed", positions[report]
    elif positions[0] is None and positions[1] is None:
        status, position = "not_ranked", None
    elif None not in positions and abs(positions[0] - positions[1]) <= 1:
        status, position, report = "measured", positions[0], 0
    else:
        status, position = "volatile", None
    return {"task_id": task["task_id"], "status": status, "position": position,
            "reasons": sorted({x for r in pull_reasons for x in r} | ({target_reason} if target_reason else set())),
            "pull_reasons": pull_reasons, "pull_positions": positions,
            "ranking_url": urls[report] if report is not None else None,
            "all_positions": alls[report] if report is not None else [],
            "features": None if not nvalid else
            {f: {"present": v[0], "client": v[1] if rule is not None else None} for f, v in feats.items()},
            "lookalike_hosts": sorted(looks), "serps_used": len(pulls)}


def check(tasks: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["task_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(t["task_id"] for t in tasks):
        errors.append("answer rows do not match the tasks one to one")
    for t in tasks:
        want = derive(t)
        got = by.get(t["task_id"])
        if common.differs(got, want):
            errors.append(f"{t['task_id']}: key {got} vs derived {want}")
    return errors
