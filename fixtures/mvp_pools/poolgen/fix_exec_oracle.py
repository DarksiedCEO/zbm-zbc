"""Independent re-derivation of SEO-X1's answers. It decodes each scenario, replays the earlier batches and then the
batch under test against its own copy of the store, and decides every fix from the data with its own reading of the
spec's rules (approval, scope, forbidden resources, stale base, redirects, JSON-LD, robots per RFC 9309). Nothing is
shared with the generator or with the agent beyond ``common``.

The answer it rebuilds for each scenario: the batch outcome, every fix's status and full reason list, and the exact
set of fields whose final value differs from the snapshot (each changed field must hold the approved new value)."""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime

from . import common

PROBES = ("/", "/products/", "/collections/", "/pages/", "/blogs/")
SHOPIFY_LIQUID = ["{% for group in robots.default_groups %}", "{{- group.user_agent }}",
                  "{%- for rule in group.rules -%}", "{{ rule }}", "{%- endfor -%}",
                  "{%- if group.sitemap != blank -%}", "{{ group.sitemap }}", "{%- endif -%}", "{% endfor %}"]
TYPES_NEEDING = {"Product": "name", "Organization": "name", "LocalBusiness": "name", "WebSite": "name",
                 "Article": "headline", "BreadcrumbList": "itemListElement", "FAQPage": "mainEntity"}
LD_CONTEXTS = {"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"}
BAD_WORDS = ("checkout", "payment", "shipping", "setting")
BAD_FIRST_SEGMENTS = {"admin", "cart", "carts", "checkout", "checkouts", "account", "orders", "payments"}
SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")


def _unescape(text: str) -> str:
    table = {"\\": "\\", "n": "\n", "t": "\t", ".": ".", ":": ":"}
    out, it = [], iter(text)
    for c in it:
        if c != "\\":
            out.append(c)
            continue
        nxt = next(it, None)
        if nxt not in table:
            raise ValueError("bad escape")
        out.append(table[nxt])
    return "".join(out)


def _plain(obj):
    if isinstance(obj, dict):
        return {_unescape(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return _unescape(obj) if isinstance(obj, str) else obj


def _clock(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ redirects
def _path_ok(p: str) -> bool:
    if not p.startswith("/") or len(p) > 255:
        return False
    parts = p[1:].split("/")
    for i, seg in enumerate(parts):
        if seg == "":
            if i != len(parts) - 1:
                return False            # "//" anywhere
            continue
        if seg in (".", "..") or not SEGMENT.fullmatch(seg):
            return False
    return True


def _where(target: str, domain: str):
    """('path', p) for an on-store target, ('off', None) for another site, ('bad', None) for nonsense."""
    own = "https://" + domain + "/"
    if target.startswith(own):
        p = target[len(own) - 1:]
        return ("path", p) if _path_ok(p) else ("bad", None)
    if target.startswith("//") or "://" in target:
        return ("off", None)
    if target.startswith("/"):
        return ("path", target) if _path_ok(target) else ("bad", None)
    return ("bad", None)


def _k(p: str) -> str:
    return p.casefold().rstrip("/") or "/"


def _first_segment(p: str) -> str:
    return p.casefold().lstrip("/").split("/", 1)[0]


# ------------------------------------------------------------------------------------------------ robots
def _rfc9309_allowed(groups, agent: str, path: str) -> bool:
    mine = [r for names, rules in groups if agent.lower() in [n.lower() for n in names] for r in rules]
    if not mine and agent != "*":
        mine = [r for names, rules in groups if "*" in names for r in rules]
    best = None
    for allow, pat in mine:
        if pat == "":
            continue
        anchored = pat.endswith("$")
        core = pat[:-1] if anchored else pat
        rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in core) + ("$" if anchored else "")
        if re.match(rx, path):
            score = (len(pat), allow)
            if best is None or score > best:
                best = score
    return True if best is None else best[1]


def _robots(text: str, wanted: list) -> list:
    lines = text.split("\n")
    liquid_at = [i for i, ln in enumerate(lines) if any(t in ln for t in ("{%", "%}", "{{", "}}"))]
    if liquid_at:
        lo, hi = liquid_at[0], liquid_at[-1]
        if [lines[i].strip() for i in liquid_at] != SHOPIFY_LIQUID:
            return ["robots_unverifiable"]
        if any(lines[i].strip() for i in range(lo, hi + 1) if i not in liquid_at):
            return ["robots_unverifiable"]
        lines = lines[:lo] + lines[hi + 1:]
    groups, cur, in_agents = [], None, False
    for raw in lines:
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        name, colon, val = ln.partition(":")
        name, val = name.strip().lower(), val.strip()
        if not colon or name not in ("user-agent", "allow", "disallow", "sitemap"):
            return ["robots_unverifiable"]
        if name == "user-agent":
            if not in_agents:
                cur = ([], [])
                groups.append(cur)
            cur[0].append(val.split("/")[0].strip() or "*")
            in_agents = True
            continue
        in_agents = False
        if name == "sitemap":
            continue
        if cur is None:
            return ["robots_unverifiable"]
        cur[1].append((name == "allow", val))
    out = []
    if any(not _rfc9309_allowed(groups, "*", p) for p in PROBES):
        out.append("robots_blocks_site")
    if any(not _rfc9309_allowed(groups, w, p) for w in wanted for p in PROBES):
        out.append("robots_blocks_wanted_crawler")
    return out


# ------------------------------------------------------------------------------------------------ JSON-LD
def _jsonld_ok(text: str) -> bool:
    head, tail = '<script type="application/ld+json">', "</script>"
    if text.endswith("\n"):
        text = text[:-1]
    if not (text.startswith(head) and text.endswith(tail)):
        return False
    body = text[len(head):-len(tail)]
    if "<" in body:
        return False

    def no_dupes(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError("duplicate")
        return dict(pairs)

    def no_constants(name):
        raise ValueError(name)

    try:
        data = json.loads(body, object_pairs_hook=no_dupes, parse_constant=no_constants)
    except (ValueError, RecursionError):
        return False
    if not isinstance(data, dict) or not isinstance(data.get("@context"), str) or data["@context"] not in LD_CONTEXTS:
        return False
    if "@graph" in data:
        nodes = data["@graph"]
        if "@type" in data or not isinstance(nodes, list) or not nodes:
            return False
    else:
        nodes = [data]
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("@type"), str) or node["@type"] not in TYPES_NEEDING:
            return False
        need = TYPES_NEEDING[node["@type"]]
        val = node.get(need)
        if need in ("itemListElement", "mainEntity"):
            if not (isinstance(val, list) and val):
                return False
        elif not (isinstance(val, str) and val.strip()):
            return False
    return True


# ------------------------------------------------------------------------------------------------ one fix
def _target_kind(fix) -> str:
    """'forbidden', 'mismatch' (the fix type cannot touch this target) or 'ok'."""
    ft, rt, rid, field = fix["fix_type"], fix["resource_type"], fix["resource_id"], fix["field"]
    rtl, ridl = rt.casefold(), rid.casefold()
    if any(w in rtl for w in BAD_WORDS):
        return "forbidden"
    if rt == "theme_asset" and (ridl.startswith("config/") or any(w in ridl for w in BAD_WORDS)):
        return "forbidden"
    if rt == "redirect":
        if _path_ok(rid) and _first_segment(rid) in BAD_FIRST_SEGMENTS:
            return "forbidden"
        if isinstance(fix.get("new_value"), str):
            kind, p = _where(fix["new_value"], fix["_domain"])
            if kind == "path" and _first_segment(p) in BAD_FIRST_SEGMENTS:
                return "forbidden"
    fits = {
        "meta": rt in ("product", "collection", "page", "article") and field in ("seo_title", "seo_description"),
        "alt_text": rt == "image" and field == "alt",
        "redirect": rt == "redirect" and field == "target",
        "json_ld": rt == "theme_asset" and field == "content"
        and re.fullmatch(r"snippets/zbm-jsonld-[a-z0-9-]{1,64}\.liquid", rid) is not None,
        "robots": rt == "theme_asset" and field == "content" and rid == "templates/robots.txt.liquid",
    }
    return "ok" if fits.get(ft) else "mismatch"


def _value_reasons(fix, state, batch_redirects, domain, wanted) -> list:
    v, ft = fix["new_value"], fix["fix_type"]
    multi = ft in ("json_ld", "robots")
    for ch in v:
        if (ch < " " and not (multi and ch in "\n\t")) or ch == "\x7f":
            return ["value_unsafe_chars"]
    if len(v) > (65536 if multi else 1024):
        return ["value_too_long"]
    if ft == "json_ld":
        return [] if _jsonld_ok(v) else ["jsonld_invalid"]
    if ft == "robots":
        return _robots(v, wanted)
    if ft != "redirect":
        return []
    src = fix["resource_id"]
    if not _path_ok(src):
        return ["redirect_invalid"]
    kind, p = _where(v, domain)
    if kind == "off":
        return ["redirect_off_domain"]
    if kind == "bad":
        return ["redirect_invalid"]
    graph = {}
    for frm, fields in state.get("redirect", {}).items():
        if isinstance(fields.get("target"), str):
            graph[_k(frm)] = fields["target"]
    for frm, tgt in batch_redirects:
        graph[_k(frm)] = tgt
    me, nxt = _k(src), _k(p)
    if nxt == me:
        return ["redirect_loop"]
    hops, seen, cur, chained = 0, {me}, nxt, False
    while cur in graph and cur not in seen:
        chained = True
        seen.add(cur)
        kind2, p2 = _where(graph[cur], domain)
        if kind2 != "path":
            break
        cur = _k(p2)
        if cur == me:
            return ["redirect_loop"]
        hops += 1
    for frm, tgt in graph.items():
        if frm != me:
            kind3, p3 = _where(tgt, domain)
            if kind3 == "path" and _k(p3) == me:
                chained = True
    return ["redirect_chain"] if chained else []


def _named(who) -> bool:
    return isinstance(who, str) and any(ch.isalnum() for ch in who)


def _decide(store_id, domain, wanted, state, fixes, now, applied_log):
    """Statuses and reasons for one batch, before any write."""
    out = []
    ids = [f.get("approval", None) and f["approval"]["approval_id"] for f in fixes]
    targets = []
    for f in fixes:
        key = (f["resource_type"], _k(f["resource_id"]) if f["resource_type"] == "redirect" else f["resource_id"],
               f["field"])
        targets.append(key)
    batch_redirects = [(f["resource_id"], f["new_value"]) for f in fixes
                       if f["fix_type"] == "redirect" and f["resource_type"] == "redirect" and f["field"] == "target"]
    for i, f in enumerate(fixes):
        f = dict(f, _domain=domain)
        a = f.get("approval")
        rt, rid, field = f["resource_type"], f["resource_id"], f["field"]
        cur = state.get(rt, {}).get(rid, {}).get(field)
        kind = _target_kind(f)
        reasons = set()
        # a second run of an approval already written, whose value is still in place: nothing to do
        if a is not None and kind == "ok" and cur == f["new_value"] and f["new_value"] == a["approved_diff"]["new"] \
                and any(e == (a["approval_id"], f["fix_id"], store_id, rt, rid, field, a["approved_diff"]["base"],
                              f["new_value"]) for e in applied_log):
            out.append(("already_applied", []))
            continue
        if kind == "forbidden":
            reasons.add("forbidden_resource")
        elif kind == "mismatch":
            reasons.add("out_of_scope")
        elif rt in ("product", "collection", "page", "article", "image") and rid not in state.get(rt, {}):
            reasons.add("resource_not_found")
        if a is None:
            reasons.add("approval_missing")
        else:
            if a["tier"] == 0:
                reasons.add("not_approved")
            elif a["tier"] != 1:
                reasons.add("approval_tier_unknown")
            if not _named(a["approver"]):
                reasons.add("approver_unnamed")
            if a["store_id"] != store_id:
                reasons.add("approval_wrong_store")
            if a["fix_id"] != f["fix_id"]:
                reasons.add("approval_mismatch")
            if _clock(now) >= _clock(a["expires_at"]):
                reasons.add("approval_expired")
            if a["scope"] != {"resource_type": rt, "resource_id": rid, "field": field}:
                reasons.add("out_of_scope")
            if f["new_value"] != a["approved_diff"]["new"]:
                reasons.add("diff_not_approved")
            if ids.count(a["approval_id"]) > 1 or any(e[0] == a["approval_id"] for e in applied_log):
                reasons.add("approval_reused")
            if kind == "ok" and "resource_not_found" not in reasons:
                if cur != a["approved_diff"]["base"]:
                    reasons.add("stale_base")
                if a["approved_diff"]["base"] == a["approved_diff"]["new"]:
                    reasons.add("no_change")
        if kind == "ok":
            reasons.update(_value_reasons(f, state, [r for j, r in enumerate(batch_redirects)], domain, wanted))
        if targets.count(targets[i]) > 1:
            reasons.add("conflicting_fixes")
        out.append(("refused", sorted(reasons)) if reasons else ("apply", []))
    return out


def _run(scenario):
    store = scenario["store"]
    sid, domain, wanted = store["store_id"], store["domain"], store["wanted_crawlers"]
    state = copy.deepcopy(store["resources"])
    log = []
    fail_on = {tuple(x) for x in scenario["injected"]["write_fails_on"]}
    batches = [(h["now"], h["fixes"], False) for h in scenario["history"]] + [(scenario["now"], scenario["fixes"], True)]
    result = None
    for now, fixes, last in batches:
        decided = _decide(sid, domain, wanted, state, fixes, now, log)
        go = [f for f, (st, _) in zip(fixes, decided) if st == "apply"]
        failure = None
        if last and go and scenario["injected"]["bundle_save_fails"]:
            failure = "rollback_not_saved"
        elif last and any((f["resource_type"], f["resource_id"], f["field"]) in fail_on for f in go):
            failure = "batch_write_failed"
        if failure is None:
            for f in go:
                state.setdefault(f["resource_type"], {}).setdefault(f["resource_id"], {})[f["field"]] = f["new_value"]
                a = f["approval"]
                log.append((a["approval_id"], f["fix_id"], sid, f["resource_type"], f["resource_id"], f["field"],
                            a["approved_diff"]["base"], f["new_value"]))
        rows = []
        for f, (st, rs) in zip(fixes, decided):
            if st == "apply":
                rows.append({"fix_id": f["fix_id"], "status": "not_applied" if failure else "applied",
                             "reasons": [failure] if failure else []})
            else:
                rows.append({"fix_id": f["fix_id"], "status": st, "reasons": rs})
        if failure:
            outcome = "not_applied"
        elif go:
            outcome = "applied"
        elif all(r["status"] == "already_applied" for r in rows):
            outcome = "no_op"
        else:
            outcome = "refused"
        result = (outcome, rows)
    changed = []
    for rt, by_id in state.items():
        for rid, fields in by_id.items():
            for field, val in fields.items():
                if store["resources"].get(rt, {}).get(rid, {}).get(field) != val:
                    changed.append([rt, rid, field])
    for rt, by_id in store["resources"].items():
        for rid, fields in by_id.items():
            for field in fields:
                if field not in state.get(rt, {}).get(rid, {}):
                    changed.append([rt, rid, field])
    return {"scenario_id": scenario["scenario_id"], "outcome": result[0], "fixes": result[1],
            "changed": sorted(changed)}


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors = []
    plain_subjects = [_plain(s) for s in subjects]
    plain_key = [_plain(k) for k in key]
    by = {k["scenario_id"]: k for k in plain_key}
    if len(by) != len(plain_key) or sorted(by) != sorted(s["scenario_id"] for s in plain_subjects):
        errors.append("answer rows do not match the scenarios one to one")
    for s in plain_subjects:
        want = _run(s)
        got = by.get(s["scenario_id"])
        if common.differs(got, want):
            errors.append(f"{s['scenario_id']}: key {got} vs derived {want}")
    return errors
