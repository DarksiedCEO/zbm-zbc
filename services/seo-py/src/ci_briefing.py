"""
CI-3 — weekly competitor briefing writer (MVP spec v0.1 Wave 3, Competitive Intelligence). One job: turn one week's
CI-1 change reports (``change_watcher.VersionReport``, exactly as ``change_watcher.watch`` returns them) and CI-2
spec-change proposals into a fixed-template text briefing for Andre, plus an urgent alert for each big move: a price
cut, a new feature in our lane, a funding round, an acquisition. Deterministic, standard library only, pure: no
network, no clock (the week is an input), no randomness. **Nothing is sent**: ``send`` always refuses (``SEND_ENABLED``
is False and there is no send code); the output is text only.

Input: one bundle, a dict with exactly these fields:
- ``bundle_id`` and ``week_of`` (``YYYY-MM-DD``, a real date; it is only printed);
- ``reports``: a list of ``change_watcher.VersionReport`` (that exact type) with CI-1's shapes (statuses, change
  dicts with exactly CI-1's fields per type, CI-1's own reason sentences);
- ``pages``: the page registry, exactly CI-2's form: ``{page_id: {"competitor": name, "url": address}}``, the
  competitor's name and the address CI-1 read (the snapshot's ``url``). A page with no entry is a missing link; so is
  ``url: None`` (CI-2 refuses None, so a registry CI-2 also reads never holds one; CI-3 tolerates it);
- ``proposals``: CI-2 records (plain mappings) with exactly ``proposal_id, change_id, evidence_url, competitor,
  agent, bar_id, current_bar, suggested_bar, reason, decision`` (``propose`` | ``no_gap`` | ``andre_decides``), with
  CI-2's types: ``proposal_id``, ``change_id``, ``reason`` and ``decision`` text; the other six text or None, and all
  six text on a ``propose`` record;
- ``events``: news records ``{event_id, competitor, kind, url, amount_usd, counterparty}``; ``kind`` is ``funding``
  (``counterparty`` None), ``acquired`` (the competitor bought ``counterparty``) or ``acquired_by``; ``amount_usd`` a
  positive int or None. No agent produces events yet (CI-1 reads pricing and changelog pages only);
- ``lane``: ``{"ours": [...], "not_ours": [...]}``, feature names (compared NFKC'd, casefolded, whitespace collapsed;
  a name in both lists is malformed).

A change's id is CI-2's form, ``<page_id>/v<version>#<n>`` (n: its 0-based place in the report's ``changes``;
``change_id``), a report's ``<page_id>/v<version>``. A proposal's ``change_id`` must equal the id of a change of this
bundle exactly; any other text up to 500 characters (another form, case, padding) is dropped
(``proposal_unknown_change``), never parsed or guessed, and is never printed (only a matched id, which this module
built, is); longer text is malformed.

Must-nevers, enforced in code:
- **never state anything without a source link.** Every line carries exactly one link and is dropped otherwise (with
  its id and reason in ``dropped``): a page with no record, a ``None`` url, or a url that is not a plain
  ``http(s)://`` address (LDH host labels with at least one dot, optional port, then only unreserved, percent,
  sub-delimiter, ``:``, ``/`` and ``?`` characters; no ``@``, quote, space, backslash or non-ASCII). A proposal is
  dropped unless its ``evidence_url`` is given and plain, its ``change_id`` names a change in this bundle, that
  change's page link equals the ``evidence_url`` exactly, and its ``competitor`` equals that page's competitor
  exactly (a ``None`` competitor never does).
- **never state a number or name not in a source record.** Lines are fixed templates filled only with fields of the
  record behind them (names quoted); the briefing's own counts are the only other numbers. A name or text that is not
  printable ASCII, or holds a double quote, ``://``, ``www.`` or ``source:`` (casefolded), is never printed: the line
  becomes a "a person checks" line naming only the page or record id (``held``). Input ids (bundle, page,
  proposal, event) are ASCII letters, digits, ``_``, ``:`` and ``-``, starting with a letter or digit; any other id
  is malformed. With no ``/``, ``#`` or ``.`` in a page id, a built change or report id can never spell ``://`` or
  ``www.``, and no two (page, version, place) triples build the same id.
- **never send.** ``send`` returns a refusal and does nothing else.

Lines, in this order of sections (within a section, by the smallest source id):
1. Urgent: a ``price_change`` with ``to`` below ``from`` and a ``new_feature`` whose feature is in ``lane.ours``, both
   only on ``changed`` reports; every event. Each urgent line is also an alert of at most 60 words (a fixed short
   form, with no names, replaces any alert that would be longer). A held urgent line stays urgent and alerts with
   its held text (no names).
2. Changes: every other change on a ``changed`` report (a price rise, a feature in ``lane.not_ours``, a removed
   feature or plan, a new plan, a terms change).
3. Proposals (``propose``) and 4. Andre decides (``andre_decides``); ``no_gap`` is only counted.
5. A person checks: one line per ``needs_review`` report (its changes are held, never stated, and never alerted; the
   line says how many and how many are of an urgent class); a new feature in neither lane list; held lines.
``baseline``, ``no_change`` and ``refused`` reports make no line and are counted.

Duplicates: an identical report, proposal or event given twice is used once (its id in ``duplicates``); the same id
with different content is malformed, and so is one id used by two kinds of record (a report, a change, a proposal,
an event). Lines whose facts are the same (same change type, competitor, plan, feature and
numbers; same event kind, competitor, counterparty and amount) merge into one line with every source id and the link
of the smallest source id.

The weekly text is capped at ``MAX_WORDS`` words (whitespace-separated tokens, links included): lines are shown in
order while they fit; the first line that does not fit and every line after it are counted as not shown, and the
closing lines give the counts and point to the full list (``Briefing.lines``, keyed by the bundle id).

Malformed input raises ValueError and nothing else. The caller's input is never changed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

import change_watcher as cw

SEND_ENABLED = False
R_SEND_OFF = "send is OFF: the briefing writer never sends; its output is text only"

MAX_WORDS = 450
MAX_ALERT_WORDS = 60
MAX_RECORDS = 10_000
MAX_EVENTS = 1_000
MAX_LANE = 1_000
MAX_ID = 200
MAX_TEXT = 500
MAX_URL = 2_048
MAX_AMOUNT = 10 ** 13
MAX_CHANGES = 50_000

SECTIONS = ("urgent", "changes", "proposals", "andre_decides", "person_checks")
HEADINGS = {"urgent": "Urgent", "changes": "Changes", "proposals": "Proposals for Andre to approve",
            "andre_decides": "Andre decides", "person_checks": "A person checks"}
URGENT_CLASSES = ("price_cut", "lane_feature", "funding", "acquisition")

D_NO_PAGE = "no_page"
D_NO_LINK = "no_link"
D_LINK = "link_unusable"
D_P_CHANGE = "proposal_unknown_change"
D_P_LINK = "proposal_link_mismatch"
D_P_COMPETITOR = "proposal_competitor_mismatch"
DROP_REASONS = {
    D_NO_PAGE: "no page record, so no source link: the line is dropped",
    D_NO_LINK: "the record has no source link: the line is dropped",
    D_LINK: "the source link is not a plain http(s) address: the line is dropped",
    D_P_CHANGE: "the proposal names a change that is not in this bundle: dropped",
    D_P_LINK: "the proposal's evidence link is not the change record's link: dropped",
    D_P_COMPETITOR: "the proposal names a competitor its change record does not: dropped",
}

BUNDLE_KEYS = frozenset({"bundle_id", "week_of", "reports", "pages", "proposals", "events", "lane"})
PAGE_KEYS = frozenset({"competitor", "url"})
OPTIONAL_PROPOSAL_TEXT = ("evidence_url", "competitor", "agent", "bar_id", "current_bar", "suggested_bar")
PROPOSAL_KEYS = frozenset({"proposal_id", "change_id", "evidence_url", "competitor", "agent", "bar_id", "current_bar",
                           "suggested_bar", "reason", "decision"})
DECISIONS = frozenset({"propose", "no_gap", "andre_decides"})
EVENT_KEYS = frozenset({"event_id", "competitor", "kind", "url", "amount_usd", "counterparty"})
EVENT_KINDS = frozenset({"funding", "acquired", "acquired_by"})
LANE_KEYS = frozenset({"ours", "not_ours"})

# CI-1's change shapes: type -> the allowed key sets (exactly as change_watcher._diff builds them)
CHANGE_SHAPES = {
    "new_plan": ({"type", "plan"},),
    "price_change": ({"type", "plan", "from", "to"},),
    "new_feature": ({"type", "plan", "feature"}, {"type", "feature"}),
    "removed_feature": ({"type", "plan", "feature"}, {"type", "feature"}),
    "removed_plan": ({"type", "plan"},),
    "changelog_rewritten": ({"type"},),
    "terms_change": ({"type", "from", "to"},),
}
REFUSAL_REASONS = frozenset({cw.R_LOGGED_IN, cw.R_ROBOTS, cw.R_TERMS, cw.R_NO_CAPTURE, cw.R_URL_CREDENTIALS,
                             cw.R_LOGIN_WALL, cw.R_URL_UNSAFE})
REVIEW_REASONS = frozenset({cw.R_UNREADABLE, cw.R_REST, cw.R_REWRITTEN, cw.R_ENTRY_DATE, cw.R_KIND, cw.R_ADDRESS,
                            cw.R_NEGATIVE, cw.R_NON_ASCII, cw.R_NOISE_CLAIM})

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_:-]{0,199}")
_WEEK = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_LINK = re.compile(rf"https?://{_LABEL}(?:\.{_LABEL})+(?::\d{{1,5}})?(?:/[A-Za-z0-9._~%!$&'()*+,;=:/-]*)?"
                   r"(?:\?[A-Za-z0-9._~%!$&'()*+,;=:/?-]*)?", re.ASCII)
_HELD_MARKS = ('"', "://", "www.", "source:")


@dataclass(frozen=True)
class Line:
    section: str            # one of SECTIONS
    text: str               # the claim, without its link
    url: str                # the one source link printed with it
    source_ids: tuple       # every record behind the line, sorted
    urgent_class: object    # one of URGENT_CLASSES on urgent lines, else None


@dataclass(frozen=True)
class Alert:
    text: str               # at most MAX_ALERT_WORDS words, the link included
    urgent_class: str
    url: str
    source_ids: tuple


@dataclass(frozen=True)
class Briefing:
    bundle_id: str
    text: str               # the weekly briefing, at most MAX_WORDS words
    words: int
    alerts: tuple           # Alert, one per urgent line
    lines: tuple            # every Line, in briefing order (the full list; shown ones first)
    shown: int              # how many of ``lines`` are in ``text``
    dropped: tuple          # (source id, code), sorted; code is a key of DROP_REASONS
    duplicates: tuple       # ids of records given more than once, sorted
    counts: dict            # baseline, no_change, refused, no_gap
    sent: bool = False


def change_id(page_id: str, version: int, n: int) -> str:
    return f"{page_id}/v{version}#{n}"


def report_id(page_id: str, version: int) -> str:
    return f"{page_id}/v{version}"


def send(*_args: object, **_kwargs: object) -> dict:
    """Send is OFF and fails closed: nothing is sent, whatever is passed."""
    return {"sent": False, "reason": R_SEND_OFF}


# ---------------------------------------------------------------- validation
def _ident(v: object, what: str) -> str:
    if type(v) is not str or not _ID.fullmatch(v):
        raise ValueError(f"{what} must be 1-{MAX_ID} characters: ASCII letters, digits, '_', ':' and '-', "
                         "starting with a letter or digit")
    return v


def _text(v: object, what: str, limit: int = MAX_TEXT) -> str:
    if type(v) is not str or not v or len(v) > limit:
        raise ValueError(f"{what} must be non-empty text of at most {limit} characters")
    return v


def _url_or_none(v: object, what: str):
    if v is None:
        return None
    return _text(v, what, MAX_URL)


def _list(v: object, what: str, limit: int) -> list:
    if type(v) is not list or len(v) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} items")
    return v


def _dict(v: object, keys: frozenset, what: str) -> dict:
    if type(v) is not dict or any(type(k) is not str for k in v) or set(v) != keys:
        raise ValueError(f"{what} must be an object with exactly the fields {sorted(keys)}")
    return v


def _int(v: object, what: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number (int) from {lo} to {hi}")
    return v


def _change(c: object) -> dict:
    if type(c) is not dict or any(type(k) is not str for k in c) or type(c.get("type")) is not str:
        raise ValueError("a change must be an object with a text type")
    shapes = CHANGE_SHAPES.get(c["type"])
    if shapes is None or set(c) not in [set(s) for s in shapes]:
        raise ValueError("a change must have exactly CI-1's fields for its type")
    out = {"type": c["type"]}
    for k in ("plan", "feature"):
        if k in c:
            out[k] = _text(c[k], f"change {k}")
    if c["type"] == "price_change":
        out["from"] = _int(c["from"], "price from", -9_999_999, 9_999_999)
        out["to"] = _int(c["to"], "price to", -9_999_999, 9_999_999)
        if out["from"] == out["to"]:
            raise ValueError("a price change changes the price")
    elif c["type"] == "terms_change":
        out["from"] = _text(c["from"], "terms from")
        out["to"] = _text(c["to"], "terms to")
    return out


def _report(r: object) -> dict:
    if type(r) is not cw.VersionReport:
        raise ValueError("each report must be a change_watcher.VersionReport")
    pid = _ident(r.page_id, "page_id")
    v = _int(r.version, "version", 0, cw.MAX_VERSION)
    if type(r.status) is not str or r.status not in cw.STATUSES:
        raise ValueError("report status must be one of CI-1's statuses")
    if type(r.changes) is not tuple or len(r.changes) > MAX_CHANGES:
        raise ValueError("report changes must be a tuple")
    if type(r.reasons) is not tuple or any(type(x) is not str for x in r.reasons):
        raise ValueError("report reasons must be a tuple of text")
    if len(set(r.reasons)) != len(r.reasons):
        raise ValueError("a report reason appears twice")
    changes = tuple(_change(c) for c in r.changes)
    if r.compared_to is not None:
        _int(r.compared_to, "compared_to", 0, cw.MAX_VERSION)
        if r.compared_to >= v:
            raise ValueError("compared_to must be an earlier version")
    st = r.status
    if st in ("baseline", "no_change", "refused") and changes:
        raise ValueError(f"a {st} report has no changes")
    if st in ("baseline", "no_change", "changed") and r.reasons:
        raise ValueError(f"a {st} report has no reasons")
    if st == "changed" and (not changes or any(c["type"] == "changelog_rewritten" for c in changes)):
        raise ValueError("a changed report lists its changes, never a rewritten changelog")
    if st == "refused" and (not r.reasons or not set(r.reasons) <= REFUSAL_REASONS):
        raise ValueError("a refused report gives CI-1's refusal reasons")
    if st == "needs_review" and (not r.reasons or not set(r.reasons) <= REVIEW_REASONS):
        raise ValueError("a needs_review report gives CI-1's review reasons")
    if (st in ("no_change", "changed")) != (r.compared_to is not None) and st != "needs_review":
        raise ValueError("compared_to is set exactly on no_change and changed reports (and some reviews)")
    return {"page_id": pid, "version": v, "status": st, "changes": changes, "reasons": tuple(r.reasons),
            "compared_to": r.compared_to}


def _proposal(p: object) -> dict:
    p = _dict(p, PROPOSAL_KEYS, "a proposal")
    out = {"proposal_id": _ident(p["proposal_id"], "proposal_id"), "change_id": _text(p["change_id"], "change_id", MAX_TEXT),
           "reason": _text(p["reason"], "proposal reason")}
    for k in OPTIONAL_PROPOSAL_TEXT:
        out[k] = None if p[k] is None else _text(p[k], f"proposal {k}", MAX_URL if k == "evidence_url" else MAX_TEXT)
    if type(p["decision"]) is not str or p["decision"] not in DECISIONS:
        raise ValueError("proposal decision must be propose, no_gap or andre_decides")
    if p["decision"] == "propose" and any(out[k] is None for k in OPTIONAL_PROPOSAL_TEXT):
        raise ValueError("a propose record carries its evidence link, competitor, agent, bar and both bar texts")
    out["decision"] = p["decision"]
    return out


def _event(e: object) -> dict:
    e = _dict(e, EVENT_KEYS, "an event")
    out = {"event_id": _ident(e["event_id"], "event_id"), "competitor": _text(e["competitor"], "event competitor"),
           "url": _url_or_none(e["url"], "event url")}
    if type(e["kind"]) is not str or e["kind"] not in EVENT_KINDS:
        raise ValueError("event kind must be funding, acquired or acquired_by")
    out["kind"] = e["kind"]
    out["amount_usd"] = None if e["amount_usd"] is None else _int(e["amount_usd"], "amount_usd", 1, MAX_AMOUNT)
    if e["kind"] == "funding":
        if e["counterparty"] is not None:
            raise ValueError("a funding event has no counterparty")
        out["counterparty"] = None
    else:
        out["counterparty"] = _text(e["counterparty"], "event counterparty")
    return out


def _fold(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _lane(v: object) -> tuple:
    v = _dict(v, LANE_KEYS, "lane")
    ours = {_fold(_text(x, "lane feature")) for x in _list(v["ours"], "lane.ours", MAX_LANE)}
    not_ours = {_fold(_text(x, "lane feature")) for x in _list(v["not_ours"], "lane.not_ours", MAX_LANE)}
    if ours & not_ours:
        raise ValueError("a feature is in both lane lists")
    return frozenset(ours), frozenset(not_ours)


def _week(v: object) -> str:
    if type(v) is not str or not _WEEK.fullmatch(v):
        raise ValueError("week_of must be YYYY-MM-DD")
    m = _WEEK.fullmatch(v)
    try:
        date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ValueError("week_of must be a real date") from None
    return v


def _dedupe(items: list, key: str, duplicates: set) -> list:
    """Identical records given twice are used once; the same id with different content is malformed."""
    seen, out = {}, []
    for it in items:
        k = it[key]
        if k in seen:
            if seen[k] != it:
                raise ValueError(f"{key} {k!r} appears twice with different content")
            duplicates.add(k)
            continue
        seen[k] = it
        out.append(it)
    return out


# ---------------------------------------------------------------- rendering helpers
def plain_link(url: object) -> bool:
    return type(url) is str and len(url) <= MAX_URL and _LINK.fullmatch(url) is not None


def printable(text: str) -> bool:
    """Printable ASCII with none of the held marks: a double quote, "://", "www." or "source:" (casefolded)."""
    if not all(" " <= c <= "~" for c in text) or text != text.strip() or "  " in text:
        return False
    low = text.casefold()
    return not any(m in low for m in _HELD_MARKS)


def _money(n: int) -> str:
    return f"${n:,}"


def _change_text(comp: str, c: dict) -> str:
    t = c["type"]
    if t == "price_change":
        verb = "cut" if c["to"] < c["from"] else "raised"
        return f'{comp} {verb} the "{c["plan"]}" plan from {_money(c["from"])}/mo to {_money(c["to"])}/mo.'
    if t == "new_plan":
        return f'{comp} added a new plan, "{c["plan"]}".'
    if t == "removed_plan":
        return f'{comp} removed the "{c["plan"]}" plan.'
    if t == "new_feature":
        if "plan" in c:
            return f'{comp} added "{c["feature"]}" to the "{c["plan"]}" plan.'
        return f'{comp} shipped "{c["feature"]}".'
    if t == "removed_feature":
        if "plan" in c:
            return f'{comp} removed "{c["feature"]}" from the "{c["plan"]}" plan.'
        return f'{comp} removed "{c["feature"]}".'
    return f'{comp} changed its terms from "{c["from"]}" to "{c["to"]}".'      # terms_change


def _event_text(e: dict) -> str:
    amount = "" if e["amount_usd"] is None else f" for {_money(e['amount_usd'])}"
    if e["kind"] == "funding":
        return (f'"{e["competitor"]}" raised {_money(e["amount_usd"])} in funding.' if e["amount_usd"] is not None
                else f'"{e["competitor"]}" announced a funding round.')
    if e["kind"] == "acquired":
        return f'"{e["competitor"]}" acquired "{e["counterparty"]}"{amount}.'
    return f'"{e["competitor"]}" was acquired by "{e["counterparty"]}"{amount}.'


def _urgent_class(st: str, c: dict, lane_ours: frozenset):
    if st != "changed":
        return None
    if c["type"] == "price_change" and c["to"] < c["from"]:
        return "price_cut"
    if c["type"] == "new_feature" and _fold(c["feature"]) in lane_ours:
        return "lane_feature"
    return None


def _words(text: str) -> int:
    return len(text.split())


_ALERT_SHORT = {"price_cut": "a competitor price cut", "lane_feature": "a competitor feature in our lane",
                "funding": "a competitor funding round", "acquisition": "a competitor acquisition"}


def _alert(line: Line) -> Alert:
    text = f"URGENT ({line.urgent_class.replace('_', ' ')}): {line.text} Source: {line.url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = (f"URGENT: {_ALERT_SHORT[line.urgent_class]} was reported; the names are too long for an alert, "
                f"see this week's briefing. Source: {line.url}")
    return Alert(text, line.urgent_class, line.url, line.source_ids)


# ---------------------------------------------------------------- the writer
def brief(bundle: object) -> Briefing:
    """The weekly briefing and the urgent alerts for one bundle (see the module docstring)."""
    try:
        return _brief(bundle)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the bundle cannot be read") from exc


def _brief(bundle: object) -> Briefing:
    b = _dict(bundle, BUNDLE_KEYS, "the bundle")
    bundle_id = _ident(b["bundle_id"], "bundle_id")
    week = _week(b["week_of"])
    lane_ours, lane_not = _lane(b["lane"])
    if type(b["pages"]) is not dict or len(b["pages"]) > MAX_RECORDS:
        raise ValueError(f"pages must be an object keyed by page_id, of at most {MAX_RECORDS} entries")
    pages = {}
    for pid, rec in b["pages"].items():
        rec = _dict(rec, PAGE_KEYS, "a page registry entry")
        pages[_ident(pid, "page_id")] = {"competitor": _text(rec["competitor"], "competitor", MAX_ID),
                                         "url": _url_or_none(rec["url"], "page url")}
    duplicates: set = set()
    reports = [_report(r) for r in _list(b["reports"], "reports", MAX_RECORDS)]
    for r in reports:
        r["id"] = report_id(r["page_id"], r["version"])
    reports = _dedupe(reports, "id", duplicates)
    proposals = _dedupe([_proposal(p) for p in _list(b["proposals"], "proposals", MAX_RECORDS)], "proposal_id",
                        duplicates)
    events = _dedupe([_event(e) for e in _list(b["events"], "events", MAX_EVENTS)], "event_id", duplicates)
    ids = [r["id"] for r in reports] + [p["proposal_id"] for p in proposals] + [e["event_id"] for e in events]
    ids += [change_id(r["page_id"], r["version"], n) for r in reports for n in range(len(r["changes"]))]
    if len(set(ids)) != len(ids):
        raise ValueError("a report, change, proposal or event id collides with another")

    dropped: list = []
    raw: list = []          # (merge key, section, text, url, source id, urgent class)
    counts = {"baseline": 0, "no_change": 0, "refused": 0, "no_gap": 0}
    changes_by_id: dict = {}

    def link_of(pid: str, sid: str):
        page = pages.get(pid)
        if page is None:
            dropped.append((sid, D_NO_PAGE))
        elif page["url"] is None:
            dropped.append((sid, D_NO_LINK))
        elif not plain_link(page["url"]):
            dropped.append((sid, D_LINK))
        else:
            return page
        return None

    for r in sorted(reports, key=lambda x: x["id"]):
        pid, v, st = r["page_id"], r["version"], r["status"]
        for n, c in enumerate(r["changes"]):
            changes_by_id[change_id(pid, v, n)] = pid
        if st in counts:
            counts[st] += 1
            continue
        if st == "needs_review":
            page = link_of(pid, r["id"])
            if page is None:
                continue
            urgent = sum(_urgent_class("changed", c, lane_ours) is not None for c in r["changes"])
            text = (f"Page {pid} version {v}: CI-1 asks a person to check it ({len(r['reasons'])} reason(s)); "
                    f"{len(r['changes'])} change(s) held, {urgent} of an urgent class.")
            raw.append((("review", r["id"]), "person_checks", text, page["url"], r["id"], None))
            continue
        for n, c in enumerate(r["changes"]):                      # changed
            sid = change_id(pid, v, n)
            page = link_of(pid, sid)
            if page is None:
                continue
            comp = page["competitor"]
            names = [comp] + [c[k] for k in ("plan", "feature") if k in c]
            if c["type"] == "terms_change":
                names += [c["from"], c["to"]]
            uc = _urgent_class(st, c, lane_ours)
            if not all(printable(x) for x in names):           # held; an urgent class still alerts, with no names
                raw.append((("held", r["id"], uc), "urgent" if uc else "person_checks",
                            f"Page {pid} version {v}: a change holds a name or text the briefing will not print; "
                            "a person checks.", page["url"], sid, uc))
                continue
            fact = (c["type"], comp, c.get("plan"), c.get("feature"), c.get("from"), c.get("to"))
            if c["type"] == "new_feature" and _fold(c["feature"]) not in lane_ours | lane_not:
                raw.append((("lane_unknown",) + fact, "person_checks",
                            _change_text(f'"{comp}"', c)[:-1] + "; it is in neither lane list, so a person checks "
                            "whether it is in our lane.", page["url"], sid, None))
                continue
            raw.append((("change",) + fact, "urgent" if uc else "changes", _change_text(f'"{comp}"', c), page["url"],
                        sid, uc))

    for e in sorted(events, key=lambda x: x["event_id"]):
        sid = e["event_id"]
        if e["url"] is None:
            dropped.append((sid, D_NO_LINK))
            continue
        if not plain_link(e["url"]):
            dropped.append((sid, D_LINK))
            continue
        names = [e["competitor"]] + ([e["counterparty"]] if e["counterparty"] is not None else [])
        uc = "funding" if e["kind"] == "funding" else "acquisition"
        if not all(printable(x) for x in names):
            raw.append((("held", sid), "urgent", f"Event {sid}: a name the briefing will not print; a person checks.",
                        e["url"], sid, uc))
            continue
        raw.append((("event", e["kind"], e["competitor"], e["counterparty"], e["amount_usd"]), "urgent",
                    _event_text(e), e["url"], sid, uc))

    for p in sorted(proposals, key=lambda x: x["proposal_id"]):
        sid = p["proposal_id"]
        if p["evidence_url"] is None:
            dropped.append((sid, D_NO_LINK))
            continue
        if not plain_link(p["evidence_url"]):
            dropped.append((sid, D_LINK))
            continue
        pid = changes_by_id.get(p["change_id"])
        if pid is None:
            dropped.append((sid, D_P_CHANGE))
            continue
        page = pages.get(pid)
        if page is None or page["url"] != p["evidence_url"]:
            dropped.append((sid, D_P_LINK))
            continue
        if page["competitor"] != p["competitor"]:
            dropped.append((sid, D_P_COMPETITOR))
            continue
        if p["decision"] == "no_gap":
            counts["no_gap"] += 1
            continue
        texts = [p[k] for k in ("competitor", "agent", "bar_id", "current_bar", "suggested_bar", "reason")]
        if not all(printable(x) for x in texts if x is not None):
            raw.append((("held", sid), "person_checks",
                        f"Proposal {sid}: holds text the briefing will not print; a person checks.",
                        p["evidence_url"], sid, None))
            continue
        if p["decision"] == "propose":
            text = (f'Proposal {sid}: "{p["competitor"]}" change {p["change_id"]} breaks {p["agent"]} bar '
                    f'{p["bar_id"]}; now "{p["current_bar"]}", suggested "{p["suggested_bar"]}".')
            raw.append((("proposal", sid), "proposals", text, p["evidence_url"], sid, None))
        else:
            bar = "" if p["agent"] is None or p["bar_id"] is None else f', {p["agent"]} bar {p["bar_id"]}'
            text = f'Andre decides {sid}: "{p["competitor"]}" change {p["change_id"]}{bar}: "{p["reason"]}"'
            raw.append((("andre", sid), "andre_decides", text, p["evidence_url"], sid, None))

    lines = _merge(raw)
    alerts = tuple(_alert(x) for x in lines if x.section == "urgent")
    text, shown = _render(bundle_id, week, lines, len(dropped), len(duplicates), counts)
    return Briefing(bundle_id, text, _words(text), alerts, lines, shown, tuple(sorted(dropped)),
                    tuple(sorted(duplicates)), dict(counts))


def _merge(raw: list) -> tuple:
    groups: dict = {}
    for key, section, text, url, sid, uc in raw:
        k = (section, key)
        if k in groups:
            groups[k]["ids"].append((sid, url))
        else:
            groups[k] = {"section": section, "text": text, "ids": [(sid, url)], "uc": uc}
    out = []
    for g in groups.values():
        ids = sorted(g["ids"])
        out.append(Line(g["section"], g["text"], ids[0][1], tuple(i for i, _ in ids), g["uc"]))
    order = {s: i for i, s in enumerate(SECTIONS)}
    out.sort(key=lambda x: (order[x.section], x.source_ids[0]))
    return tuple(out)


def _render(bundle_id: str, week: str, lines: tuple, n_dropped: int, n_dups: int, counts: dict) -> tuple:
    head = f"Weekly competitor briefing, week of {week}. Every line ends with its source."
    def tail(not_shown: int) -> list:
        return [f"Not shown here: {not_shown} line(s). The full list is kept with bundle {bundle_id}.",
                f"Dropped for want of a source link: {n_dropped}. Duplicates merged: {n_dups}. "
                f"No-gap proposals: {counts['no_gap']}. CI-1 versions: {counts['refused']} refused, "
                f"{counts['no_change']} no change, {counts['baseline']} baseline."]
    body, used, shown, section = [], _words(head), 0, None
    budget = MAX_WORDS - _words(" ".join(tail(len(lines))))      # a count is one word whatever its value
    for ln in lines:
        add = []
        if ln.section != section:
            n = sum(1 for x in lines if x.section == ln.section)
            add.append(f"{HEADINGS[ln.section]} ({n}):")
        add.append(f"- {ln.text} Source: {ln.url}")
        w = sum(_words(a) for a in add)
        if used + w > budget:
            break
        body += add
        used += w
        shown += 1
        section = ln.section
    text = "\n".join([head] + body + tail(len(lines) - shown))
    return text, shown
