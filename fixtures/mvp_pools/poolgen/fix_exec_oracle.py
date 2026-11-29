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
import unicodedata
from collections import Counter
from datetime import datetime

from . import common

SHOPIFY_NON_CONTENT = ("admin", "cart", "carts", "checkout", "checkouts", "account", "orders", "search", "policies",
                       "apps", "services", "recommendations")
SHOPIFY_LIQUID = ["{% for group in robots.default_groups %}", "{{- group.user_agent }}",
                  "{%- for rule in group.rules -%}", "{{ rule }}", "{%- endfor -%}",
                  "{%- if group.sitemap != blank -%}", "{{ group.sitemap }}", "{%- endif -%}", "{% endfor %}"]
TYPES_NEEDING = {"Product": "name", "Organization": "name", "LocalBusiness": "name", "WebSite": "name",
                 "Article": "headline", "BreadcrumbList": "itemListElement", "FAQPage": "mainEntity"}
LD_CONTEXTS = {"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"}
BAD_WORDS = ("checkout", "payment", "shipping", "setting")
BAD_SEGMENTS = {"admin", "cart", "carts", "checkout", "checkouts", "account", "orders", "payments"}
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
    """Canonicalise, then classify: ('path', p) own store, ('off', None) another site, ('unsure', p or None) a host
    that cannot be told for sure, ('bad', None) nonsense."""
    if target.startswith("/") and not target.startswith("//"):
        return ("path", target) if _path_ok(target) else ("bad", None)
    if target.startswith("//"):
        scheme, rest = None, target[2:]
    else:
        scheme, sep, after = target.partition(":")
        if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", scheme):
            return ("bad", None)
        scheme = scheme.lower()
        if scheme not in ("http", "https") or not after.startswith("//"):
            return ("off", None)
        rest = after[2:]
    m = re.match(r"([^/?#]*)(.*)", rest, re.DOTALL)
    auth, tail = m.group(1), m.group(2) or "/"
    if "@" in auth or "\\" in rest or auth.startswith("["):
        return ("unsure", None)
    host, _, port = auth.partition(":")
    host = host.lower().removesuffix(".")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if not re.fullmatch(rf"{label}(?:\.{label})*", host) or re.fullmatch(r"[0-9.]+", host):
        return ("unsure", None)
    odd_port = False
    if _:
        if not re.fullmatch(r"[0-9]{1,5}", port):
            return ("unsure", None)
        odd_port = not (scheme and int(port) == {"http": 80, "https": 443}[scheme])
    p = tail if _path_ok(tail) else None
    if host == domain:
        if odd_port:
            return ("unsure", p)
        return ("path", p) if p else ("bad", None)
    if host.endswith("." + domain) or domain.endswith("." + host):
        return ("unsure", p)
    return ("off", None)


def _guarded_segments(p: str) -> bool:
    return any(seg.split(".")[0] in BAD_SEGMENTS for seg in p.casefold().split("/"))


def _k(p: str) -> str:
    return p.casefold().rstrip("/") or "/"


# ------------------------------------------------------------------------------------------------ robots
def _robots_groups(text: str):
    """[(agents, [(allow, pattern)])] of the literal lines, or None when the file is not readable for sure."""
    lines = text.split("\n")
    liquid_at = [i for i, ln in enumerate(lines) if any(t in ln for t in ("{%", "%}", "{{", "}}"))]
    if liquid_at:
        lo, hi = liquid_at[0], liquid_at[-1]
        if [lines[i].strip() for i in liquid_at] != SHOPIFY_LIQUID:
            return None
        if any(lines[i].strip() for i in range(lo, hi + 1) if i not in liquid_at):
            return None
        if any(ln.split("#", 1)[0].strip() for ln in lines[hi + 1:]):
            return "after"
        lines = lines[:lo]
        said = [ln.split("#", 1)[0].strip() for ln in lines if ln.split("#", 1)[0].strip()]
        loose = bool(said) and said[-1].split(":")[0].strip().lower() not in ("allow", "disallow")
    else:
        loose = False
    groups, cur, in_agents = [], None, False
    for raw in lines:
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        name, colon, val = ln.partition(":")
        name, val = name.strip().lower(), val.strip()
        if not colon or name not in ("user-agent", "allow", "disallow", "sitemap"):
            return None
        if name == "user-agent":
            tok = val.split("/")[0].strip()
            if tok != "*" and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tok):
                return None
            if not in_agents:
                cur = ([], [])
                groups.append(cur)
            cur[0].append(tok)
            in_agents = True
            continue
        in_agents = False
        if name == "sitemap":
            continue
        if cur is None:
            return None
        cur[1].append((name == "allow", val))
    return "dangling" if loose else groups


def _per_agent(groups):
    d = {}
    for names, rules in groups:
        for n in names:
            d.setdefault(n.lower(), []).extend(rules)
    return d


def _only_disallows_removed(old_groups, new_groups) -> bool:
    old, new = _per_agent(old_groups), _per_agent(new_groups)
    if old.keys() != new.keys():
        return False
    for a in old:
        if [r for r in old[a] if r[0]] != [r for r in new[a] if r[0]]:
            return False
        if Counter(r for r in new[a] if not r[0]) - Counter(r for r in old[a] if not r[0]):
            return False
    return Counter(r for v in old.values() for r in v) != Counter(r for v in new.values() for r in v)


def _robots(text: str, wanted: list, base) -> list:
    groups = _robots_groups(text)
    if groups is None:
        return ["robots_unverifiable"]
    if groups == "after":
        return ["robots_rule_after_default_block"]
    if groups == "dangling":
        return ["robots_dangling_group"]
    if base is not None:
        old = _robots_groups(base)
        if old not in (None, "after", "dangling") and _only_disallows_removed(old, groups):
            return []
    out = set()
    ok_rx = re.compile(r"/(?:" + "|".join(SHOPIFY_NON_CONTENT) + r")(?:[/.?*$]\S*)?", re.IGNORECASE)
    for names, rules in groups:
        star = "*" in names
        mine = any(w.lower() in n.lower() or n.lower() in w.lower() for n in names if n != "*" for w in wanted)
        if not (star or mine):
            continue
        for allow, pat in rules:
            if allow or pat == "" or ok_rx.fullmatch(pat):
                continue
            if star:
                core = pat[:-1] if pat.endswith("$") else pat
                root_rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in core) + ("$" if pat.endswith("$") else "")
                out.add("robots_blocks_site" if re.match(root_rx, "/") else "robots_blocks_content")
            if mine:
                out.add("robots_blocks_wanted_crawler")
    return sorted(out)


# ------------------------------------------------------------------------------------------------ JSON-LD
def _jsonld_ok(text: str) -> bool:
    head, tail = '<script type="application/ld+json">', "</script>"
    if text.endswith("\n"):
        text = text[:-1]
    if not (text.startswith(head) and text.endswith(tail)):
        return False
    body = text[len(head):-len(tail)]
    if any(x in body for x in ("{{", "}}", "{%", "%}", "<", ">", "&")):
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
        if _guarded_segments(rid):
            return "forbidden"
        kind, p = _where(fix["new_value"], fix["_domain"])
        if p is not None and _guarded_segments(p):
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
        return _robots(v, wanted, fix["approval"]["approved_diff"]["base"] if fix.get("approval") else None)
    if ft != "redirect":
        return []
    src = fix["resource_id"]
    if not _path_ok(src):
        return ["redirect_invalid"]
    kind, p = _where(v, domain)
    if kind == "off":
        return ["redirect_off_domain"]
    if kind == "unsure":
        return ["redirect_target_ambiguous"]
    if kind == "bad":
        return ["redirect_invalid"]

    def lead(tgt):
        k2, p2 = _where(tgt, domain)
        return _k(p2) if p2 is not None and k2 in ("path", "unsure") else None

    stored = {frm: fields["target"] for frm, fields in state.get("redirect", {}).items()
              if isinstance(fields.get("target"), str)}
    graph = {_src_key(frm): _stored_lead(tgt, domain)[1] for frm, tgt in stored.items() if _src_key(frm) is not None}
    for frm, tgt in batch_redirects:
        graph[_k(frm)] = lead(tgt)
    me = _k(src)
    found = ["redirect_duplicate"] if any(frm != src and _src_key(frm) == me for frm in stored) else []
    cur, seen, chain = _k(p), {me}, False
    if cur == me:
        return sorted(found + ["redirect_loop"])
    while cur in graph and cur not in seen:
        chain = True
        seen.add(cur)
        cur = graph[cur]
        if cur == me:
            return sorted(found + ["redirect_loop"])
        if cur is None:
            break
    if any(frm != me and to == me for frm, to in graph.items()):
        chain = True
    return sorted(found + (["redirect_chain"] if chain else []))


def _stored_lead(tgt: str, domain: str):
    """A stored target: drop '#...' and '?...', drop userinfo, then classify. ('follow', key) / ('off', None) /
    ('unreadable', None)."""
    if "\\" in tgt:
        return ("unreadable", None)
    t = re.split(r"[#?]", tgt, maxsplit=1)[0]
    scheme_m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", t)
    if scheme_m and scheme_m.group(1).lower() in ("http", "https") and not t[scheme_m.end():].startswith("//"):
        return ("unreadable", None)
    if "//" in t and (t.startswith("//") or scheme_m):
        head, rest = t.split("//", 1)
        auth, slash, tail = rest.partition("/")
        if "@" in auth:
            auth = auth[auth.rindex("@") + 1:]
        tail = _tidy(slash + tail) if slash else ""
        if tail is None:
            return ("unreadable", None)
        t = head + "//" + auth + tail
    elif t.startswith("/"):
        t = _tidy(t)
        if t is None:
            return ("unreadable", None)
    kind, p = _where(t, domain)
    if p is not None and kind in ("path", "unsure"):
        return ("follow", _k(p))
    return ("off", None) if kind == "off" else ("unreadable", None)


def _tidy(path: str):
    """Decode %XX of unreserved characters, collapse repeated "/"; None if another escape is left."""
    def one(m):
        ch = chr(int(m.group(1), 16))
        return ch if re.fullmatch(r"[A-Za-z0-9._~-]", ch) else m.group(0)
    out = re.sub(r"%([0-9A-Fa-f]{2})", one, path)
    return None if "%" in out else re.sub(r"/+", "/", out)


def _src_key(src: str):
    if not src.startswith("/") or any(c in src for c in "?#\\"):
        return None
    p = _tidy(src)
    return _k(p) if p is not None and _path_ok(p) else None


def _store_unreadable(state, domain, skip=None) -> bool:
    return any(_src_key(frm) is None or _stored_lead(fields["target"], domain)[0] == "unreadable"
               for frm, fields in state.get("redirect", {}).items()
               if frm != skip and isinstance(fields.get("target"), str))


def _restore_unsafe(f, cur, state, domain, wanted) -> bool:
    """Would restoring the current value (what a rollback produces) break a rule apply enforces?"""
    probe = dict(f, new_value=cur if cur is not None else "/")
    if _target_kind(probe) != "ok":
        return True
    if cur is None:
        return False
    if f["fix_type"] == "redirect":
        return bool(_value_reasons(probe, state, [], domain, wanted)) or \
            _store_unreadable(state, domain, skip=f["resource_id"])
    if f["fix_type"] == "robots":
        return bool(_robots(cur, wanted, None))
    # meta, alt text, JSON-LD: apply's value rules on the value a rollback would put back
    return bool(_value_reasons(probe, state, [], domain, wanted))


def _named(who) -> bool:
    plain = unicodedata.normalize("NFKC", who) if isinstance(who, str) else ""
    return all(32 <= ord(ch) <= 126 for ch in plain) and any(ch.isalnum() for ch in plain)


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
        if (f["fix_type"] == "redirect" or rt == "redirect") and _store_unreadable(state, domain):
            reasons.add("store_redirects_unreadable")
        if not reasons and _restore_unsafe(f, cur, state, domain, wanted):
            reasons.add("rollback_not_possible")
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
