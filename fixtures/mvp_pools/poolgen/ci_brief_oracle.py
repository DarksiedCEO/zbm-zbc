"""Independent re-derivation of CI-3's answers from each bundle's records alone (never the planted kinds).

Rules, written out here on their own (the agent's module is never imported):
0. Shape, one record at a time: a registry entry, report, proposal or event not in its producer's form (fields,
   types, sizes: change texts 500 characters, other texts 10,000; a page id any text of 1-200 characters, other ids
   letters, digits, ``_ : -``) is dropped as
   ``malformed`` under its id (a report's ``<page>/v<version>``), or ``<list>[<n>]`` when the id itself is bad; the
   rest of the bundle is read as if it were absent.
1. Records: a report, proposal or event repeated with identical content is used once and its id is a duplicate; one id
   with two different contents drops every copy as ``malformed``, and so does a proposal id that is also an event id.
2. Reports: baseline, no_change and refused are counted. A needs_review report is one "person_checks" line (its id
   ``<page>/v<version>``) when its page has a usable link. A changed report gives one line per change (its id
   ``<page>/v<version>#<n>``) when its page has a usable link.
3. Links: no page record -> dropped ``no_page``; an address of None -> ``no_link``; an address that is not a plain
   http(s) address -> ``link_unusable``. Plain: scheme http or https, a host of two or more letters-digits-hyphens
   labels, no user part, no fragment, only the characters listed in ``SAFE``, at most 2,048 characters.
4. A change whose competitor, plan, feature or terms text is not printable (printable ASCII with no double quote,
   "://", "www." or "source:", no edge or double spaces, at most 500 characters; a competitor also with no "/" and no
   letter, dot, letter) is held: one line per (report, urgent class); urgent when the class is set, else
   "person_checks".
5. Urgent classes, on changed reports only: a price that went down; a new feature whose folded name is in the lane's
   own list. A new feature in neither lane list is "person_checks". Everything else is "changes".
6. Events: link checks as in 3 (``no_link`` / ``link_unusable``); otherwise urgent (funding, or acquisition for both
   acquisition kinds). Proposals: no evidence link -> ``no_link``; an unusable one -> ``link_unusable``; a change
   id not in the bundle ->
   ``proposal_unknown_change``; the change's page link not equal to the evidence link ->
   ``proposal_link_mismatch``; another competitor -> ``proposal_competitor_mismatch``; then a proposal on a change of
   a needs_review report joins that report's line (any decision); then no_gap is counted, a proposal whose
   competitor, agent, bar or bar texts are not printable (rule 4) or whose reason has a character rule 4 forbids (any
   length) is "person_checks", propose -> "proposals", andre_decides -> "andre_decides".
7. Lines with the same facts in the same section merge (change: type, competitor, plan, feature, from, to; event:
   kind, competitor, counterparty, amount). Order: section, then the smallest source id.
"""

from __future__ import annotations

import string
import unicodedata
from urllib.parse import urlsplit

from . import common

ORDER = ("urgent", "changes", "proposals", "andre_decides", "person_checks")
SAFE = set(string.ascii_letters + string.digits + "-._~%!$&'()*+,;=:/?")
IDCHARS = set(string.ascii_letters + string.digits + "_:-")
SHAPES = {"new_plan": [{"plan"}], "price_change": [{"plan", "from", "to"}], "removed_plan": [{"plan"}],
          "new_feature": [{"plan", "feature"}, {"feature"}], "removed_feature": [{"plan", "feature"}, {"feature"}],
          "terms_change": [{"from", "to"}], "changelog_rewritten": [set()]}
FIELDS = ("bundle_id", "urgent", "lines", "dropped", "duplicates", "counts")


def _label_ok(label: str) -> bool:
    return (0 < len(label) <= 63 and label[0].isalnum() and label[-1].isalnum() and label.isascii()
            and all(c.isalnum() or c == "-" for c in label))


def usable(url) -> bool:
    if not isinstance(url, str) or len(url) > 2048 or not url.isascii() or any(c not in SAFE for c in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not url.startswith(parts.scheme + "://") or parts.fragment:
        return False
    netloc = parts.netloc
    if "@" in netloc or not netloc:
        return False
    host = netloc.rsplit(":", 1)[0] if port is not None or netloc.endswith(":") else netloc
    if port is None and ":" in netloc:
        return False
    if port is not None and len(netloc.rsplit(":", 1)[1]) > 5:
        return False
    labels = host.split(".")
    if len(labels) < 2 or not all(_label_ok(x) for x in labels):
        return False
    rest = url[len(parts.scheme) + 3 + len(netloc):]
    return rest == "" or rest[0] in "/?"


def clean_chars(text: str) -> bool:
    if any(ord(c) < 32 or ord(c) > 126 for c in text) or text.strip() != text or "  " in text:
        return False
    low = text.lower()
    return '"' not in low and "://" not in low and "www." not in low and "source:" not in low


def clean(text: str) -> bool:
    return len(text) <= 500 and clean_chars(text)


def clean_name(name: str) -> bool:
    if not clean(name) or "/" in name:
        return False
    return not any(name[i - 1].isascii() and name[i - 1].isalpha() and name[i + 1].isascii() and name[i + 1].isalpha()
                   for i in range(1, len(name) - 1) if name[i] == ".")


def _str(v, cap) -> bool:
    return type(v) is str and 0 < len(v) <= cap


def _num(v, lo, hi) -> bool:
    return type(v) is int and lo <= v <= hi


def ident(v) -> bool:
    return type(v) is str and 0 < len(v) <= 200 and v[0] not in "_:-" and all(c in IDCHARS for c in v)


def page_name(v) -> bool:
    """Any page id the change watcher accepts: text of 1-200 characters."""
    return type(v) is str and 0 < len(v) <= 200


def page_ok(pid, p) -> bool:
    return (page_name(pid) and type(p) is dict and set(p) == {"page_id", "competitor", "url"}
            and _str(p["competitor"], 10_000) and (p["url"] is None or _str(p["url"], 10_000)))


def change_ok(c) -> bool:
    if type(c) is not dict or c.get("type") not in SHAPES or set(c) - {"type"} not in SHAPES[c["type"]]:
        return False
    for k in ("plan", "feature"):
        if k in c and not _str(c[k], 500):
            return False
    if c["type"] == "price_change":
        return _num(c["from"], -9_999_999, 9_999_999) and _num(c["to"], -9_999_999, 9_999_999) and c["from"] != c["to"]
    if c["type"] == "terms_change":
        return _str(c["from"], 500) and _str(c["to"], 500)
    return True


def report_ok(r) -> bool:
    if not (page_name(r["page_id"]) and _num(r["version"], 0, 1_000_000)):
        return False
    st, ch, rs, cmp = r["status"], r["changes"], r["reasons"], r["compared_to"]
    if not all(change_ok(c) for c in ch) or len(set(rs)) != len(rs) or not all(_str(x, 10_000) for x in rs):
        return False
    if cmp is not None and not (_num(cmp, 0, 1_000_000) and cmp < r["version"]):
        return False
    rules = {"baseline": not ch and not rs and cmp is None, "refused": not ch and rs and cmp is None,
             "no_change": not ch and not rs and cmp is not None,
             "changed": ch and not rs and cmp is not None and all(c["type"] != "changelog_rewritten" for c in ch),
             "needs_review": bool(rs)}
    return bool(rules.get(st, False))


def proposal_ok(p) -> bool:
    keys = {"proposal_id", "change_id", "evidence_url", "competitor", "agent", "bar_id", "current_bar",
            "suggested_bar", "reason", "decision"}
    if type(p) is not dict or set(p) != keys or not ident(p["proposal_id"]):
        return False
    opt = ("evidence_url", "competitor", "agent", "bar_id", "current_bar", "suggested_bar")
    if not (_str(p["change_id"], 10_000) and _str(p["reason"], 10_000)):
        return False
    if not all(p[k] is None or _str(p[k], 10_000) for k in opt):
        return False
    if p["decision"] not in ("propose", "no_gap", "andre_decides"):
        return False
    return p["decision"] != "propose" or all(p[k] is not None for k in opt)


def event_ok(e) -> bool:
    keys = {"event_id", "competitor", "kind", "url", "amount_usd", "counterparty"}
    if type(e) is not dict or set(e) != keys or not ident(e["event_id"]) or not _str(e["competitor"], 10_000):
        return False
    if e["url"] is not None and not _str(e["url"], 10_000):
        return False
    if e["amount_usd"] is not None and not _num(e["amount_usd"], 1, 10 ** 13):
        return False
    if e["kind"] == "funding":
        return e["counterparty"] is None
    return e["kind"] in ("acquired", "acquired_by") and _str(e["counterparty"], 10_000)


def fold(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def derive(bundle: dict) -> dict:
    dups, dropped = set(), []

    def keep(items, name, ok, id_of):
        good = []
        for n, it in enumerate(items):
            if ok(it):
                good.append(it)
            else:
                dropped.append({"source_id": id_of(it) or f"{name}[{n}]", "code": "malformed"})
        by_id = {}
        for it in good:
            by_id.setdefault(id_of(it), []).append(it)
        out = []
        for k, copies in by_id.items():
            if any(common.differs(c, copies[0]) for c in copies):
                dropped.extend({"source_id": k, "code": "malformed"} for _ in copies)
                continue
            if len(copies) > 1:
                dups.add(k)
            out.append(copies[0])
        return out

    def rid_of(r):
        ok = isinstance(r, dict) and page_name(r.get("page_id")) and _num(r.get("version"), 0, 1_000_000)
        return f"{r['page_id']}/v{r['version']}" if ok else None

    reports = keep(bundle["reports"], "reports", report_ok, rid_of)
    proposals = keep(bundle["proposals"], "proposals", proposal_ok,
                     lambda p: p.get("proposal_id") if isinstance(p, dict) and ident(p.get("proposal_id")) else None)
    events = keep(bundle["events"], "events", event_ok,
                  lambda e: e.get("event_id") if isinstance(e, dict) and ident(e.get("event_id")) else None)
    both = {p["proposal_id"] for p in proposals} & {e["event_id"] for e in events}
    dropped.extend({"source_id": i, "code": "malformed"} for i in sorted(both) for _ in (0, 1))
    proposals = [p for p in proposals if p["proposal_id"] not in both]
    events = [e for e in events if e["event_id"] not in both]
    pages = {}
    for n, p in enumerate(bundle["pages"]):
        if page_ok(p.get("page_id"), p):
            pages[p["page_id"]] = p
        else:
            dropped.append({"source_id": p["page_id"] if page_name(p.get("page_id")) else f"pages[{n}]",
                            "code": "malformed"})
    ours = {fold(x) for x in bundle["lane"]["ours"]}
    known = ours | {fold(x) for x in bundle["lane"]["not_ours"]}
    counts = {"baseline": 0, "no_change": 0, "refused": 0, "no_gap": 0}
    groups, change_page, review_of = {}, {}, {}

    def add(section, fact, sid, cls=None):
        g = groups.setdefault((section, fact), {"section": section, "ids": [], "cls": cls})
        g["ids"].append(sid)

    def page_link(pid, sid):
        p = pages.get(pid)
        problem = "no_page" if p is None else "no_link" if p["url"] is None else None if usable(p["url"]) else \
            "link_unusable"
        if problem:
            dropped.append({"source_id": sid, "code": problem})
            return None
        return p

    for r in reports:
        rid = f"{r['page_id']}/v{r['version']}"
        for n in range(len(r["changes"])):
            change_page[f"{rid}#{n}"] = r["page_id"]
            if r["status"] == "needs_review":
                review_of[f"{rid}#{n}"] = rid
        if r["status"] in counts:
            counts[r["status"]] += 1
        elif r["status"] == "needs_review":
            if page_link(r["page_id"], rid):
                add("person_checks", ("review", rid), rid)
        else:
            for n, c in enumerate(r["changes"]):
                sid = f"{rid}#{n}"
                p = page_link(r["page_id"], sid)
                if not p:
                    continue
                texts = [c.get("plan", ""), c.get("feature", "")]
                if c["type"] == "terms_change":
                    texts += [c["from"], c["to"]]
                cls = None
                if c["type"] == "price_change" and c["to"] < c["from"]:
                    cls = "price_cut"
                elif c["type"] == "new_feature" and fold(c["feature"]) in ours:
                    cls = "lane_feature"
                if not clean_name(p["competitor"]) or not all(clean(t) for t in texts if t != ""):
                    add("urgent" if cls else "person_checks", ("held", rid, cls), sid, cls)
                    continue
                fact = (c["type"], p["competitor"], c.get("plan"), c.get("feature"), c.get("from"), c.get("to"))
                if c["type"] == "new_feature" and fold(c["feature"]) not in known:
                    add("person_checks", ("unknown",) + fact, sid)
                else:
                    add("urgent" if cls else "changes", fact, sid, cls)

    for e in events:
        if e["url"] is None or not usable(e["url"]):
            dropped.append({"source_id": e["event_id"], "code": "no_link" if e["url"] is None else "link_unusable"})
            continue
        cls = "funding" if e["kind"] == "funding" else "acquisition"
        names = [e["competitor"]] + ([e["counterparty"]] if e["counterparty"] else [])
        fact = ("held", e["event_id"]) if not all(clean_name(x) for x in names) else \
            ("event", e["kind"], e["competitor"], e["counterparty"], e["amount_usd"])
        add("urgent", fact, e["event_id"], cls)

    for p in proposals:
        sid = p["proposal_id"]
        page = pages.get(change_page.get(p["change_id"], ""))
        if p["evidence_url"] is None:
            code = "no_link"
        elif not usable(p["evidence_url"]):
            code = "link_unusable"
        elif p["change_id"] not in change_page:
            code = "proposal_unknown_change"
        elif page is None or page["url"] != p["evidence_url"]:
            code = "proposal_link_mismatch"
        elif page["competitor"] != p["competitor"]:
            code = "proposal_competitor_mismatch"
        else:
            code = None
        if code:
            dropped.append({"source_id": sid, "code": code})
        elif p["change_id"] in review_of:
            add("person_checks", ("review", review_of[p["change_id"]]), sid)
        elif p["decision"] == "no_gap":
            counts["no_gap"] += 1
        elif not clean_name(p["competitor"]) or not clean_chars(p["reason"]) or \
                not all(clean(p[k]) for k in ("agent", "bar_id", "current_bar", "suggested_bar") if p[k] is not None):
            add("person_checks", ("held", sid), sid)
        else:
            add("proposals" if p["decision"] == "propose" else "andre_decides", ("p", sid), sid)

    lines = sorted(({"section": g["section"], "source_ids": sorted(g["ids"]), "cls": g["cls"]} for g in groups.values()),
                   key=lambda x: (ORDER.index(x["section"]), x["source_ids"][0]))
    return {"bundle_id": bundle["bundle_id"],
            "urgent": [{"class": x["cls"], "source_ids": x["source_ids"]} for x in lines if x["section"] == "urgent"],
            "lines": [{"section": x["section"], "source_ids": x["source_ids"]} for x in lines],
            "dropped": sorted(dropped, key=lambda d: (d["source_id"], d["code"])),
            "duplicates": sorted(dups), "counts": counts}


def check(bundles: list[dict], key: list[dict]) -> list[str]:
    errors = []
    if [k.get("bundle_id") for k in key] != [b["bundle_id"] for b in bundles]:
        errors.append("answer rows do not match the bundles one to one")
    for b, k in zip(bundles, key):
        want = derive(b)
        if set(k) != set(FIELDS):
            errors.append(f"{b['bundle_id']}: key fields {sorted(k)}")
        for f in FIELDS:
            if common.differs(k.get(f), want[f]):
                errors.append(f"{b['bundle_id']} {f}: key {k.get(f)} vs records {want[f]}")
    return errors
