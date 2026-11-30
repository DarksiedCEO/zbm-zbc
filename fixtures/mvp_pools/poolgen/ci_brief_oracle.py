"""Independent re-derivation of CI-3's answers from each bundle's records alone (never the planted kinds).

Rules, written out here on their own (the agent's module is never imported):
1. Records: a report, proposal or event repeated with identical content is used once and its id is a duplicate.
2. Reports: baseline, no_change and refused are counted. A needs_review report is one "person_checks" line (its id
   ``<page>/v<version>``) when its page has a usable link. A changed report gives one line per change (its id
   ``<page>/v<version>#<n>``) when its page has a usable link.
3. Links: no page record -> dropped ``no_page``; an address of None -> ``no_link``; an address that is not a plain
   http(s) address -> ``link_unusable``. Plain: scheme http or https, a host of two or more letters-digits-hyphens
   labels, no user part, no fragment, only the characters listed in ``SAFE``.
4. A change whose competitor, plan, feature or terms text is not printable (printable ASCII with no double quote,
   "://", "www." or "source:", no edge or double spaces) is held: one line per (report, urgent class); urgent when
   the class is set, else "person_checks".
5. Urgent classes, on changed reports only: a price that went down; a new feature whose folded name is in the lane's
   own list. A new feature in neither lane list is "person_checks". Everything else is "changes".
6. Events: link checks as in 3 (``no_link`` / ``link_unusable``); otherwise urgent (funding, or acquisition for both
   acquisition kinds). Proposals: no evidence link -> ``no_link``; an unusable one -> ``link_unusable``; a change
   id not in the bundle ->
   ``proposal_unknown_change``; the change's page link not equal to the evidence link ->
   ``proposal_link_mismatch``; another competitor -> ``proposal_competitor_mismatch``; then no_gap is counted, a
   proposal with unprintable text is "person_checks", propose -> "proposals", andre_decides -> "andre_decides".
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
FIELDS = ("bundle_id", "urgent", "lines", "dropped", "duplicates", "counts")


def _label_ok(label: str) -> bool:
    return (0 < len(label) <= 63 and label[0].isalnum() and label[-1].isalnum() and label.isascii()
            and all(c.isalnum() or c == "-" for c in label))


def usable(url) -> bool:
    if not isinstance(url, str) or not url.isascii() or any(c not in SAFE for c in url):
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


def clean(text: str) -> bool:
    if any(ord(c) < 32 or ord(c) > 126 for c in text) or text.strip() != text or "  " in text:
        return False
    low = text.lower()
    return '"' not in low and "://" not in low and "www." not in low and "source:" not in low


def fold(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def derive(bundle: dict) -> dict:
    dups, seen = set(), {}

    def once(items, key):
        out = []
        for it in items:
            k = it[key] if key else f"{it['page_id']}/v{it['version']}"
            if k in seen:
                dups.add(k)
                continue
            seen[k] = True
            out.append(it)
        return out

    reports = once(bundle["reports"], None)
    proposals = once(bundle["proposals"], "proposal_id")
    events = once(bundle["events"], "event_id")
    pages = {p["page_id"]: p for p in bundle["pages"]}
    ours = {fold(x) for x in bundle["lane"]["ours"]}
    known = ours | {fold(x) for x in bundle["lane"]["not_ours"]}
    counts = {"baseline": 0, "no_change": 0, "refused": 0, "no_gap": 0}
    dropped, groups, change_page = [], {}, {}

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
                texts = [p["competitor"], c.get("plan", ""), c.get("feature", "")]
                if c["type"] == "terms_change":
                    texts += [c["from"], c["to"]]
                cls = None
                if c["type"] == "price_change" and c["to"] < c["from"]:
                    cls = "price_cut"
                elif c["type"] == "new_feature" and fold(c["feature"]) in ours:
                    cls = "lane_feature"
                if not all(clean(t) for t in texts if t != ""):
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
        fact = ("held", e["event_id"]) if not all(clean(x) for x in names) else \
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
        elif p["decision"] == "no_gap":
            counts["no_gap"] += 1
        elif not all(clean(p[k]) for k in ("competitor", "agent", "bar_id", "current_bar", "suggested_bar", "reason")
                     if p[k] is not None):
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
