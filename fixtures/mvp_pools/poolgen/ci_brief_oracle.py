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
   ``<page>/v<version>``) when its page has a usable link. Changed reports give one line per item (rule 4a), its ids
   ``<page>/v<version>#<n>``, when its page has a usable link.
4a. Chains: a page whose reports do not chain (``chain_complete``: each version read, not refused and not the
   unreadable form, compared with the one read just before it in the bundle; the first read a baseline or compared
   with a version absent from the bundle) states no item: one "person_checks" line with every change id of its
   changed reports, an alert per urgent class among those changes, and one "incomplete" alert keyed by the page's
   report ids whatever they hold (a page with a report of a well-formed id dropped as malformed is broken too, and
   those ids are among its alert's) (``urgent`` lists these after the urgent lines, by source ids; with no usable link,
   ``unlinked_urgent`` under the smallest report id). On a complete chain, the changes of changed and needs_review reports of one page are
   grouped by what they are about (a plan's price, a plan, a feature on a plan, a changelog feature, the terms) and
   taken in version order. A plan whose listing changes include a removal (``plan_held``; one removal alone with no
   price or feature change of the plan is stated) is held with every item of that plan: one "person_checks" line
   per plan and reason, alerted per urgent class as above. An item with no change on a changed report makes no
   line. An item touched by a needs_review change, a changelog
   feature with a rewritten changelog after its first changed version, or one whose versions do not chain (a price or
   terms "from" not the previous "to"; a plan or feature listed twice or delisted twice in a row) is held: one line
   per (last changed report, class of each change, reason: review or disagreement), urgent when that class is set,
   else "person_checks".
   Otherwise the item's net change decides (rule 5): a price ends lower than it started -> urgent; a price, terms,
   plan or feature that ends where it started -> "changes"; a changelog feature decides by its first and last
   entries (its latest entry a removal -> "changes"; a latest "Shipped:" -> its lane, whatever came before). Two items merge when competitor, item and what the line says match (the price values; the
   terms printed; the plan or feature start, end and whether it returned; the changelog first and last entries).
3. Links: no page record -> dropped ``no_page``; an address of None -> ``no_link``; an address the gap analyst (CI-2)
   would not take as an evidence link -> ``link_unusable``. Its rule, read here on its own: at most 2,048 characters,
   every one from "!" to "~" with no backslash and no "@"; a scheme of http or https in any case, then "://"; a host
   of two or more letters-digits-hyphens labels (each 1-63, no edge hyphen), the last starting with a letter, not
   ``localhost`` or under it, no trailing dot; an optional port of 1-5 digits worth 1-65535; then a path, query or
   fragment (a fragment is allowed); and no credential-like key (CI-1's list, copied) in the query or fragment or as
   a ``name=`` / ``name:`` token in the percent-decoded, lower-cased address. An urgent change (rule 5) or an event
   whose link fails is also listed in ``unlinked_urgent`` (its class and id).
4. An item (rule 4a) whose competitor, plan, feature or printed terms text is not printable (printable ASCII with no "://", "www." or
   "source:", no edge or double spaces, at most 500 characters; a double quote is printed) is held: one line per
   (last changed report, the item's net class); urgent when the class is set, else "person_checks". A competitor also may hold no "/" and
   no letter, dot, letter unless it is one of CI-2's parity competitors (copied); a plan neither, with no exemption; a
   feature or terms text no host shape (a dotted name whose last label is two or more letters) and no path shape (a
   "/" opening a word, or two "/" around one step), each of CI-2's competitor names read as the letter "x" unless
   followed by "/" or by "." and a letter, and no
   page id outside the record-id form unless that id is a registered competitor name, counted only outside such
   names.
5. Urgent classes, on changed reports only, from an item's net change: a price that ends lower; a feature that ends
   listed on a plan where it started unlisted, or a changelog feature whose latest entry this week ships it (any order), when
   its folded name is in the lane's own list (in neither lane list -> "person_checks"). Everything else is
   "changes". An unlinked urgent item is listed once, under its smallest id.
6. Events: link checks as in 3 (``no_link`` / ``link_unusable``); otherwise urgent (funding, or acquisition for both
   acquisition kinds). Proposals: no evidence link -> ``no_link``; an unusable one -> ``link_unusable``; a change
   id not in the bundle ->
   ``proposal_unknown_change``; the change's page link not equal to the evidence link ->
   ``proposal_link_mismatch``; another competitor -> ``proposal_competitor_mismatch``; then a proposal on a change of
   a needs_review report joins that report's line (any decision); then no_gap is counted, a proposal whose
   competitor is not printable (rule 4) or whose agent or bar id is not printable or holds a double quote is
   "person_checks" (a reason or suggested bar that cannot be printed is only withheld from its line), propose ->
   "proposals", andre_decides -> "andre_decides".
7. Lines with the same facts in the same section merge (an item: rule 4a; event: kind, competitor, counterparty,
   amount). Order: section, then the smallest source id.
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
UNREADABLE = "the page cannot be read in the fixed form; a person checks"      # CI-1's sentence, copied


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


def _blank(text: str, names, mark: str) -> str:
    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, mark)
    return text


def parity_letters(text: str) -> str:
    """Each of CI-2's competitor names read as the letter "x", except where it is followed by "/" or by "." and a
    letter ("Smith.ai/pricing", "Podium.com" keep their shape)."""
    for name in sorted(PARITY_NAMES, key=len, reverse=True):
        out, i = "", 0
        while True:
            j = text.find(name, i)
            if j < 0:
                out += text[i:]
                break
            after = text[j + len(name):j + len(name) + 2]
            linked = after[:1] == "/" or (after[:1] == "." and len(after) == 2 and after[1].isascii() and
                                           after[1].isalpha())
            out += text[i:j] + (name if linked else "x")
            i = j + len(name)
        text = out
    return text


def clean_text(text: str, hidden: tuple) -> bool:
    """``hidden`` is (page ids never printed, registered printable competitor names). A hidden id counts only outside
    those names; the host and path shapes are read after ``parity_letters``."""
    ids, names = hidden
    if not clean(text) or any(h in _blank(text, names, "\0") for h in ids):
        return False
    text = parity_letters(text)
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


def item_of(c: dict):
    """What a change is about on its page (None for a rewritten changelog)."""
    if c["type"] == "price_change":
        return ("price", c["plan"])
    if c["type"] in ("new_plan", "removed_plan"):
        return ("plan", c["plan"])
    if c["type"] in ("new_feature", "removed_feature"):
        return ("feat", c.get("plan"), fold(c["feature"]))       # case variants are one item (ci-3-r6 item 3)
    if c["type"] == "terms_change":
        return ("terms",)
    return None


def change_class(c: dict, ours: set):
    if c["type"] == "price_change" and c["to"] < c["from"]:
        return "price_cut"
    if c["type"] == "new_feature" and fold(c["feature"]) in ours:
        return "lane_feature"
    return None


def settle(it: tuple, changes: list, ours: set, known: set):
    """(section, class, texts printed, what the line says) for one item's net change, or None when its versions do not
    agree. Values chain from the first change's "from"; a presence item (a plan, a feature on a plan) alternates."""
    kind = it[0]
    if kind in ("price", "terms"):
        values = [changes[0]["from"]]
        for c in changes:
            if c["from"] != values[-1]:
                return None
            values.append(c["to"])
        back = len(changes) > 1 and values[-1] == values[0]
        if kind == "terms":
            shown = list(values) if back else [values[0], values[-1]]
            return "changes", None, shown, tuple(shown)
        if not back and values[-1] < values[0]:
            return "urgent", "price_cut", [], tuple(values)
        return "changes", None, [], tuple(values)
    if kind == "feat":                                          # printed: the latest text; checked: every variant
        said, seen = changes[-1]["feature"], sorted({c["feature"] for c in changes})
    if kind == "feat" and it[1] is None:                       # a changelog entry: its latest entry decides
        first, last = changes[0]["type"], changes[-1]["type"]
        if last == "removed_feature":           # a latest "Shipped:" entry decides, in any order (ci-3-r5 item 2)
            return "changes", None, seen, (first, last, said)
        return lane(said, ours, known) + (seen, (first, last, said))
    if kind == "feat":                                          # a feature on a plan: the latest version's listing
        return plan_feature(changes, ours, known)
    listed = "new_plan"
    state = changes[0]["type"] != listed
    start = state
    for c in changes:
        if (c["type"] == listed) == state:
            return None
        state = not state
    back = len(changes) > 1 and state == start
    return "changes", None, [], (start, state, back)


def plan_feature(changes: list, ours: set, known: set):
    """A feature on a plan, its case variants one item (ruling ci-3-r7 item 2): each exact text keeps its own listed
    state (before its first change: the opposite of that change); the item is listed when any text is, read after
    each version (``_version``). None when an exact text is listed or removed twice in a row."""
    texts = {}
    for c in changes:
        if c["feature"] not in texts:
            texts[c["feature"]] = c["type"] == "removed_feature"
    on = dict(texts)
    course = [any(on.values())]
    versions = sorted({c["_version"] for c in changes})
    for v in versions:
        for c in [c for c in changes if c["_version"] == v]:
            now = c["type"] == "new_feature"
            if on[c["feature"]] == now:
                return None
            on[c["feature"]] = now
        course.append(any(on.values()))
    seen = sorted({c["feature"] for c in changes})
    still = [c["feature"] for c in changes if on[c["feature"]]]
    said = still[-1] if still else changes[-1]["feature"]
    start, end = course[0], course[-1]
    moved = any(x != start for x in course)
    if start == end and not moved:
        return None if not end else ("changes", None, seen, (start, end, "recase", said))
    if start == end or not end:
        return "changes", None, seen, (start, end, start == end, said)
    return lane(said, ours, known) + (seen, (start, end, False, said))


def chain_complete(reports: list) -> bool:
    """One page's reports form one chain: every version read (not refused; not the unreadable form, no compared
    version and only CI-1's unreadable reason) is compared with the one read just before it in the bundle; the first
    read is a baseline or compared with a version absent from the bundle."""
    versions = {r["version"] for r in reports}
    last = None
    for r in sorted(reports, key=lambda r: r["version"]):
        unread = r["status"] == "refused" or (r["compared_to"] is None and list(r["reasons"]) == [UNREADABLE]
                                              and not r["changes"])
        if unread:
            continue
        if last is None and r["compared_to"] in versions:
            return False
        if last is not None and r["compared_to"] != last:
            return False
        last = r["version"]
    return True


def holes(dropped_ids: list, page_of: dict) -> dict:
    """Page id -> its report ids dropped as malformed (only ids built from a well-formed page id and version)."""
    out = {}
    for sid in dropped_ids:
        if sid in page_of:
            out.setdefault(page_of[sid], set()).add(sid)
    return out


def now_listed_not_at_start(moves: list) -> bool:
    """A plan whose first listing change lists it (so the week's start did not) and whose last one lists it too."""
    return bool(moves) and moves[0] == "new_plan" and moves[-1] == "new_plan"


def relisted(moves: list) -> bool:
    """A plan removed and, later in the week, listed again."""
    return "removed_plan" in moves and "new_plan" in moves[moves.index("removed_plan"):]


def plan_held(moves: list, has_items: bool) -> object:
    """The reason a plan's items are held, from its listing changes in version order, or None: never removed, or
    removed once with no price or feature change of it this week."""
    if "removed_plan" not in moves or (len(moves) == 1 and not has_items):
        return None
    if moves[-1] == "new_plan":                 # the reason follows where the plan ends (ruling ci-3-r5 item 1)
        return "relisted"
    return "listed_removed" if "new_plan" in moves else "removed"


def hold_reason(under_review: bool) -> str:
    """A held item's reason, part of its line's facts: held lines of different reasons never merge."""
    return "review" if under_review else "disagree"


def lane(feature: str, ours: set, known: set) -> tuple:
    if fold(feature) in ours:
        return "urgent", "lane_feature"
    return ("changes", None) if fold(feature) in known else ("person_checks", None)


def derive(bundle: dict) -> dict:
    dups, dropped = set(), []

    def first_group(items, name, ok, id_of, conflict):
        """Grouped by id before any check (rulings ci-3-r8 item 3, ci-3-r9 item 2): an id whose copies differ in
        anything drops every copy (code ``conflict``); a record with no well-formed id drops under its place; a lone
        survivor is then checked. Returns (kept, {id: records lost}, {id: every copy})."""
        by_id, lost_here = {}, {}
        for n, it in enumerate(items):
            k = id_of(it)
            if k is None:
                dropped.append({"source_id": f"{name}[{n}]", "code": "malformed"})
                lost_here[f"{name}[{n}]"] = [it]
            else:
                by_id.setdefault(k, []).append(it)
        out = []
        for k, copies in by_id.items():
            if any(common.differs(c, copies[0]) for c in copies):
                dropped.extend({"source_id": k, "code": conflict} for _ in copies)
                lost_here[k] = copies
                continue
            if len(copies) > 1:
                dups.add(k)
            if ok(copies[0]):
                out.append(copies[0])
            else:
                dropped.append({"source_id": k, "code": "malformed"})
                lost_here[k] = copies[:1]
        return out, lost_here, by_id

    def rid_of(r):
        ok = isinstance(r, dict) and page_name(r.get("page_id")) and _num(r.get("version"), 0, 1_000_000)
        return f"{r['page_id']}/v{r['version']}" if ok else None

    mark = len(dropped)
    reports, _, _ = first_group(bundle["reports"], "reports", report_ok, rid_of, "malformed")
    # a page with a report of a well-formed id dropped as malformed has a hole in its chain (ci-3-r5 item 3)
    page_of = {rid_of(r): r["page_id"] for r in bundle["reports"] if rid_of(r)}
    holed = holes([d["source_id"] for d in dropped[mark:]], page_of)
    proposals, _, prop_ids = first_group(
        bundle["proposals"], "proposals", proposal_ok,
        lambda p: p.get("proposal_id") if isinstance(p, dict) and ident(p.get("proposal_id")) else None,
        "proposal_conflict")
    events, lost, by_id = first_group(
        bundle["events"], "events", event_ok,
        lambda e: e.get("event_id") if isinstance(e, dict) and ident(e.get("event_id")) else None, "malformed")
    # a proposal and an event sharing any id seen, dropped copies included (ruling ci-3-r9 item 4): both dropped
    both = set(prop_ids) & set(by_id)
    dropped.extend({"source_id": p["proposal_id"], "code": "malformed"} for p in proposals if p["proposal_id"] in both)
    dropped.extend({"source_id": e["event_id"], "code": "malformed"} for e in events if e["event_id"] in both)
    for e in events:
        if e["event_id"] in both:
            lost[e["event_id"]] = [e]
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
    registered = {p["competitor"] for p in pages.values() if clean_name(p["competitor"])}
    hidden = ({pid for pid in list(pages) + [r["page_id"] for r in reports] if not ident(pid)} - registered,
              registered)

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

    # changed reports: one line per item's net change over the week (rules 4a-4d)
    per_page = {}
    for r in reports:
        per_page.setdefault(r["page_id"], []).append(r)
    broken = {pid for pid, rs in per_page.items() if not chain_complete(rs)} | set(holed)
    alerts = []

    def held(pid, fact, live):
        """One person_checks line for ``live`` ((version, n, change) on changed reports) and an alert per class."""
        ids = sorted(f"{pid}/v{v}#{n}" for v, n, _ in live)
        parts = {}
        for v, n, c in sorted(live, key=lambda m: f"{pid}/v{m[0]}#{m[1]}"):
            parts.setdefault(change_class(c, ours), []).append(f"{pid}/v{v}#{n}")
        if not page_link_all(pid, ids, parts):
            return
        for sid in ids:
            add("person_checks", fact, sid)
        alerts.extend({"class": cls, "source_ids": sorted(group)} for cls, group in parts.items() if cls)

    def page_link_all(pid, ids, parts):
        p = pages.get(pid)
        problem = "no_page" if p is None else "no_link" if p["url"] is None else None if usable(p["url"]) else \
            "link_unusable"
        if problem:
            dropped.extend({"source_id": sid, "code": problem} for sid in ids)
            unlinked.extend({"class": cls, "source_id": min(group)} for cls, group in parts.items() if cls)
            return False
        return True

    for pid in broken:                     # the gap itself alerts once, keyed by the page's report ids
        rids = sorted({f"{pid}/v{r['version']}" for r in per_page.get(pid, [])} | holed.get(pid, set()))
        p = pages.get(pid)
        if p is not None and p["url"] is not None and usable(p["url"]):
            alerts.append({"class": "incomplete", "source_ids": rids})
        else:
            unlinked.append({"class": "incomplete", "source_id": rids[0]})
        live = [(r["version"], n, c) for r in per_page.get(pid, []) if r["status"] == "changed" for n, c in enumerate(r["changes"])]
        if live:
            held(pid, ("captures", pid), live)
        elif p is not None and p["url"] is not None and usable(p["url"]):   # its one held line, always (ci-3-r6 2)
            for sid in sorted({f"{pid}/v{r['version']}" for r in per_page.get(pid, [])}) or rids:
                add("person_checks", ("captures", pid), sid)

    track, rewritten = {}, {}
    for r in reports:
        if r["status"] not in ("changed", "needs_review") or r["page_id"] in broken:
            continue
        for n, c in enumerate(r["changes"]):
            it = item_of(c)
            if it is None:
                rewritten.setdefault(r["page_id"], set()).add(r["version"])
            else:
                track.setdefault((r["page_id"], it), []).append((r["version"], n, r["status"], c))
    # a plan delisted or relisted in the week: all of its items held, one line per plan (ruling ci-3-r4 item 1)
    # listing alerts, read from every version (ruling ci-3-r10 item 1), one per plan when a review is behind them
    for (pid, it), lst in sorted(track.items(), key=lambda kv: str(kv[0])):
        if it[0] != "plan":
            continue
        ordered = sorted(lst)
        moves = [m[3]["type"] for m in ordered]
        family = [m for k, ms in track.items() if k[0] == pid and k[1][0] in ("plan", "price", "feat")
                  and k[1][1] == it[1] for m in ms]
        listed_end = now_listed_not_at_start(moves)
        again = relisted(moves)
        # first listed on a changed report, later touched by a review, not listed at the end (ruling ci-3-r9 item 3)
        later_review = bool(moves) and moves[0] == "new_plan" and moves[-1] != "new_plan" and \
            ordered[0][2] == "changed" and any(m[2] != "changed" and m[0] > ordered[0][0] for m in family)
        if not (listed_end or again or later_review):
            continue
        ids = sorted(f"{pid}/v{v}#{n}" for v, n, _, _ in family)
        if any(m[2] != "changed" for m in ordered):     # a listing change on a review: one alert (ruling ci-3-r11 2)
            classes = ["listing"]
        else:
            classes = (["new_plan"] if listed_end or later_review else []) + (["relisted"] if again else [])
        p = pages.get(pid)
        for cls in classes:
            if p is not None and p["url"] is not None and usable(p["url"]):
                alerts.append({"class": cls, "source_ids": ids})
            else:
                unlinked.append({"class": cls, "source_id": ids[0]})
    for (pid, it), lst in list(track.items()):
        if it[0] != "plan":
            continue
        moves = [m[3]["type"] for m in sorted(lst)]
        mine = [k for k in track if k[0] == pid and (k[1][0] == "price" or (k[1][0] == "feat" and k[1][1] is not None))
                and k[1][1] == it[1]]
        why = plan_held(moves, bool(mine))
        if why is None:
            continue
        if any(m[2] != "changed" for m in lst):         # a review touches the plan: no listing claim (ci-3-r8 item 2)
            why = "reviewed"
        everything = [m for k in [(pid, it)] + mine for m in track[k]]
        for k in [(pid, it)] + mine:
            del track[k]
        live = [(v, n, c) for v, n, st, c in everything if st == "changed"]
        if live:
            held(pid, ("plan", pid, it[1], why), live)
    for (pid, it), own in track.items():
        live = sorted((m[0], m[1], m[3]) for m in own if m[2] == "changed")
        if not live:
            continue
        ids = [f"{pid}/v{v}#{n}" for v, n, _ in live]
        last_rid = f"{pid}/v{live[-1][0]}"
        under_review = any(m[2] == "needs_review" for m in own) or \
            (it[0] == "feat" and it[1] is None and any(x > live[0][0] for x in rewritten.get(pid, ())))
        mine = [dict(c, _version=v) for v, _, c in live]
        verdict = None if under_review else settle(it, mine, ours, known)
        if verdict is None:
            parts = {}
            for sid, (_, _, c) in zip(ids, live):
                parts.setdefault(change_class(c, ours), []).append(sid)
        else:
            parts = {verdict[1]: ids}
        if not page_link_all(pid, ids, parts):
            continue
        p = pages[pid]
        if verdict is None:
            why = hold_reason(under_review)
            for cls, group in parts.items():
                for sid in group:
                    add("urgent" if cls else "person_checks", ("chain", last_rid, cls, why), sid, cls)
            continue
        section, cls, texts, fact = verdict
        planned = it[0] in ("price", "plan") or (it[0] == "feat" and it[1] is not None)
        if not clean_name(p["competitor"]) or (planned and not clean_plan(it[1])) or \
                not all(clean_text(t, hidden) for t in texts):
            for sid in ids:
                add("urgent" if cls else "person_checks", ("held", last_rid, cls), sid, cls)
            continue
        for sid in ids:
            add(section, ("net", p["competitor"], it, fact), sid, cls)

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
    # an event id dropped as malformed, with a copy of a known kind, still alerts (ruling ci-3-r7 item 3): one per class
    # among its copies; linked only when every copy carries the same address and it is usable
    for eid in sorted(lost):
        copies = [e for e in lost[eid] if isinstance(e, dict) and e.get("kind") in ("funding", "acquired", "acquired_by")]
        addresses = {e.get("url") if isinstance(e, dict) and isinstance(e.get("url"), str) else None
                     for e in lost[eid]}                  # every copy of the id, not only those of a known kind
        link = next(iter(addresses)) if len(addresses) == 1 else None
        for cls in sorted({"funding" if e["kind"] == "funding" else "acquisition" for e in copies}):
            if link is not None and usable(link):
                alerts.append({"class": cls, "source_ids": [eid]})
            else:
                unlinked.append({"class": cls, "source_id": eid})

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

    # an urgent-class change seen only on a review of a complete chain: one alert per (page, plan, class) unless that
    # class is already alerted for that plan (ruling ci-3-r11 item 1)
    plan_of = {f"{r['page_id']}/v{r['version']}#{n}": (r["page_id"], c.get("plan"))
               for r in reports for n, c in enumerate(r["changes"])}
    covered = set()
    for g in groups.values():
        if g["section"] == "urgent" and g["cls"]:
            covered |= {(*plan_of[i], g["cls"]) for i in g["ids"] if i in plan_of}
    for a in alerts:
        covered |= {(*plan_of[i], a["class"]) for i in a["source_ids"] if i in plan_of}
    for u in unlinked:
        if u["source_id"] in plan_of:
            covered.add((*plan_of[u["source_id"]], u["class"]))
    on_review = {}
    for r in reports:
        if r["status"] != "needs_review" or r["page_id"] in broken:
            continue
        for n, c in enumerate(r["changes"]):
            cls = change_class(c, ours)
            if cls:
                on_review.setdefault((r["page_id"], c.get("plan"), cls), []).append(f"{r['page_id']}/v{r['version']}#{n}")
    for (pid, plan, cls), ids in on_review.items():
        if (pid, plan, cls) in covered:
            continue
        p = pages.get(pid)
        if p is not None and p["url"] is not None and usable(p["url"]):
            alerts.append({"class": cls, "source_ids": sorted(ids)})
        else:
            unlinked.append({"class": cls, "source_id": min(ids)})

    lines = sorted(({"section": g["section"], "source_ids": sorted(g["ids"]), "cls": g["cls"]} for g in groups.values()),
                   key=lambda x: (ORDER.index(x["section"]), x["source_ids"][0]))
    return {"bundle_id": bundle["bundle_id"],
            "urgent": [{"class": x["cls"], "source_ids": x["source_ids"]} for x in lines if x["section"] == "urgent"]
            + sorted(alerts, key=lambda a: (a["source_ids"], a["class"])),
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
