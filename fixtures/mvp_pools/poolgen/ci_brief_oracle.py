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
3. Links: no page record -> dropped ``no_page``; an address of None -> ``no_link``; an address the gap analyst (CI-2)
   would not take as an evidence link -> ``link_unusable``. Its rule, read here on its own: at most 2,048 characters,
   every one from "!" to "~" with no backslash and no "@"; a scheme of http or https in any case, then "://"; a host
   of two or more letters-digits-hyphens labels (each 1-63, no edge hyphen), the last starting with a letter, not
   ``localhost`` or under it, no trailing dot; an optional port of 1-5 digits worth 1-65535; then a path, query or
   fragment (a fragment is allowed); and no credential-like key (CI-1's list, copied) in the query or fragment or as
   a ``name=`` / ``name:`` token in the percent-decoded, lower-cased address. An urgent change (rule 5) or an event
   whose link fails is also listed in ``unlinked_urgent`` (its class and id).
4. A change whose competitor, plan, feature or terms text is not printable (printable ASCII with no "://", "www." or
   "source:", no edge or double spaces, at most 500 characters; a double quote is printed) is held: one line per
   (report, urgent class); urgent when the class is set, else "person_checks". A competitor also may hold no "/" and
   no letter, dot, letter unless it is one of CI-2's parity competitors (copied); a plan neither, with no exemption; a
   feature or terms text no host shape (a dotted name whose last label is two or more letters) and no path shape (a
   "/" opening a word, or two "/" around one step), once CI-2's competitor names are set aside, and no page id outside
   the record-id form.
5. Urgent classes, on changed reports only: a price that went down; a new feature whose folded name is in the lane's
   own list. A new feature in neither lane list is "person_checks". Everything else is "changes".
6. Events: link checks as in 3 (``no_link`` / ``link_unusable``); otherwise urgent (funding, or acquisition for both
   acquisition kinds). Proposals: no evidence link -> ``no_link``; an unusable one -> ``link_unusable``; a change
   id not in the bundle ->
   ``proposal_unknown_change``; the change's page link not equal to the evidence link ->
   ``proposal_link_mismatch``; another competitor -> ``proposal_competitor_mismatch``; then a proposal on a change of
   a needs_review report joins that report's line (any decision); then no_gap is counted, a proposal whose
   competitor is not printable (rule 4) or whose agent or bar id is not printable or holds a double quote is
   "person_checks" (a reason or suggested bar that cannot be printed is only withheld from its line), propose ->
   "proposals", andre_decides -> "andre_decides".
7. Lines with the same facts in the same section merge (change: type, competitor, plan, feature, from, to; event:
   kind, competitor, counterparty, amount). Order: section, then the smallest source id.
"""

from __future__ import annotations

import string
import unicodedata
from urllib.parse import unquote

from . import common

ORDER = ("urgent", "changes", "proposals", "andre_decides", "person_checks")
IDCHARS = set(string.ascii_letters + string.digits + "_:-")
SHAPES = {"new_plan": [{"plan"}], "price_change": [{"plan", "from", "to"}], "removed_plan": [{"plan"}],
          "new_feature": [{"plan", "feature"}, {"feature"}], "removed_feature": [{"plan", "feature"}, {"feature"}],
          "terms_change": [{"from", "to"}], "changelog_rewritten": [set()]}
FIELDS = ("bundle_id", "urgent", "lines", "dropped", "duplicates", "counts", "unlinked_urgent")
# copied from CI-1 and CI-2 (the pool never imports the service; a wrong copy fails the agent's own pool test)
CREDENTIAL_KEYS = {"token", "access_token", "auth", "auth_token", "password", "passwd", "pwd", "session", "sessionid",
                   "session_id", "sid", "key", "api_key", "apikey", "signature", "sig", "jwt", "login", "user",
                   "username", "phpsessid", "jsessionid"}
PARITY_NAMES = ("Podium", "Lighthouse", "BrightLocal", "Local Falcon", "Birdeye", "Yext", "Local Viking",
                "Local Optics", "Cloudflare", "Semrush", "SE Ranking", "Schema App", "Screaming Frog", "Empathia",
                "Smith.ai", "Goodcall")
LDH = set(string.ascii_letters + string.digits + "-")


def _label_ok(label: str) -> bool:
    return (0 < len(label) <= 63 and label[0] != "-" and label[-1] != "-" and all(c in LDH for c in label))


def _credential_like(url: str) -> bool:
    low = unquote(url).lower()
    tail = url.split("?", 1)[1] if "?" in url else (url.split("#", 1)[1] if "#" in url else "")
    keys = set()
    for piece in tail.replace("#", "&").replace(";", "&").split("&"):
        name = unquote(piece.split("=", 1)[0]).lower().strip()
        keys |= {name} | set(name.replace("[", ".").replace("]", ".").split("."))
    word = ""
    for n, c in enumerate(low + " "):
        if c.isascii() and (c.isalnum() or c == "_"):
            word += c
            continue
        if word and c in "=:" and word in CREDENTIAL_KEYS:
            return True
        word = ""
    return bool(keys & CREDENTIAL_KEYS)


def usable(url) -> bool:
    if not isinstance(url, str) or not 0 < len(url) <= 2048 or any(not "!" <= c <= "~" or c in "\\@" for c in url):
        return False
    scheme, sep, rest = url.partition("://")
    if not sep or scheme.lower() not in ("http", "https"):
        return False
    cut = min([i for i in (rest.find("/"), rest.find("?"), rest.find("#")) if i >= 0] or [len(rest)])
    authority = rest[:cut]
    host, colon, port = authority.partition(":")
    if colon and not (port.isdigit() and port.isascii() and len(port) <= 5 and 1 <= int(port) <= 65535):
        return False
    labels = host.split(".")
    if len(labels) < 2 or not all(_label_ok(x) for x in labels) or not labels[-1][0].isalpha():
        return False
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return False
    return not _credential_like(url)


def domain_shape(text: str) -> bool:
    """A dotted name whose last label is two or more letters, in a run of letters, digits, hyphens and dots."""
    run = ""
    for c in text + " ":
        if c.isascii() and (c.isalnum() or c in "-."):
            run += c
            continue
        labels = run.split(".")
        if any(labels[b].isalpha() and len(labels[b]) >= 2 and labels[b - 1] for b in range(1, len(labels))):
            return True
        run = ""
    return False


def path_shape(text: str) -> bool:
    """A "/" opening a word ("/pricing") or two "/" around one step ("a/b/c")."""
    first = set(string.ascii_letters + string.digits + "._~-")
    step = first | {"%"}
    for i, c in enumerate(text):
        if c != "/":
            continue
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if (i == 0 or text[i - 1].isspace() or text[i - 1] in "([{'\"") and nxt.isascii() and nxt.isalnum():
            return True
        if i > 0 and text[i - 1] in first:
            j = i + 1
            while j < len(text) and text[j] in step:
                j += 1
            if j > i + 1 and j < len(text) and text[j] == "/":
                return True
    return False


def dotted_or_slashed(name: str) -> bool:
    return "/" in name or any(name[i] == "." and name[i - 1].isascii() and name[i - 1].isalpha() and
                              name[i + 1].isascii() and name[i + 1].isalpha() for i in range(1, len(name) - 1))


def clean_chars(text: str) -> bool:
    if any(ord(c) < 32 or ord(c) > 126 for c in text) or text.strip() != text or "  " in text:
        return False
    low = text.lower()
    return "://" not in low and "www." not in low and "source:" not in low


def clean(text: str) -> bool:
    return len(text) <= 500 and clean_chars(text)


def clean_name(name: str) -> bool:
    return clean(name) and (name in PARITY_NAMES or not dotted_or_slashed(name))


def clean_plan(name: str) -> bool:
    return clean(name) and not dotted_or_slashed(name)


def clean_text(text: str, hidden: set) -> bool:
    if not clean(text) or any(h in text for h in hidden):
        return False
    for name in PARITY_NAMES:
        text = text.replace(name, " ")
    return not domain_shape(text) and not path_shape(text)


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
    groups, change_page, review_of, unlinked = {}, {}, {}, []
    hidden = {pid for pid in list(pages) + [r["page_id"] for r in reports] if not ident(pid)}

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
                cls = None
                if c["type"] == "price_change" and c["to"] < c["from"]:
                    cls = "price_cut"
                elif c["type"] == "new_feature" and fold(c["feature"]) in ours:
                    cls = "lane_feature"
                p = page_link(r["page_id"], sid)
                if not p:
                    if cls:
                        unlinked.append({"class": cls, "source_id": sid})
                    continue
                texts = [c["feature"]] if "feature" in c else []
                if c["type"] == "terms_change":
                    texts += [c["from"], c["to"]]
                if not clean_name(p["competitor"]) or ("plan" in c and not clean_plan(c["plan"])) or \
                        not all(clean_text(t, hidden) for t in texts):
                    add("urgent" if cls else "person_checks", ("held", rid, cls), sid, cls)
                    continue
                fact = (c["type"], p["competitor"], c.get("plan"), c.get("feature"), c.get("from"), c.get("to"))
                if c["type"] == "new_feature" and fold(c["feature"]) not in known:
                    add("person_checks", ("unknown",) + fact, sid)
                else:
                    add("urgent" if cls else "changes", fact, sid, cls)

    for e in events:
        cls = "funding" if e["kind"] == "funding" else "acquisition"
        if e["url"] is None or not usable(e["url"]):
            dropped.append({"source_id": e["event_id"], "code": "no_link" if e["url"] is None else "link_unusable"})
            unlinked.append({"class": cls, "source_id": e["event_id"]})
            continue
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
        elif not clean_name(p["competitor"]) or \
                not all(clean(p[k]) and '"' not in p[k] for k in ("agent", "bar_id") if p[k] is not None):
            add("person_checks", ("held", sid), sid)
        else:
            add("proposals" if p["decision"] == "propose" else "andre_decides", ("p", sid), sid)

    lines = sorted(({"section": g["section"], "source_ids": sorted(g["ids"]), "cls": g["cls"]} for g in groups.values()),
                   key=lambda x: (ORDER.index(x["section"]), x["source_ids"][0]))
    return {"bundle_id": bundle["bundle_id"],
            "urgent": [{"class": x["cls"], "source_ids": x["source_ids"]} for x in lines if x["section"] == "urgent"],
            "lines": [{"section": x["section"], "source_ids": x["source_ids"]} for x in lines],
            "dropped": sorted(dropped, key=lambda d: (d["source_id"], d["code"])),
            "duplicates": sorted(dups), "counts": counts,
            "unlinked_urgent": sorted(unlinked, key=lambda u: u["source_id"])}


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
