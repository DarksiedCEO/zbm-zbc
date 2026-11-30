"""
CI-2 — gap analyst (MVP spec v0.1, Competitive Intelligence). One job: for each competitor change that CI-1
(``change_watcher.py``) reports, decide whether it breaks one of our specialist-parity bars and, when it does, draft a
spec-change proposal for Andre. Nothing is applied: the output is a tuple of frozen records, and this module has no
write, send or apply path of any kind. Deterministic, standard library only (plus CI-1's own module, read and never
changed); no network, no clock, no randomness.

Inputs:
- ``reports``: CI-1's output, a list of ``change_watcher.VersionReport`` (exactly that class), every field
  type- and shape-checked (statuses, change shapes, types, and status-field consistency);
- ``pages``: the page registry, ``{page_id: {"competitor": name, "url": address}}``. CI-1's records carry no address
  and no competitor name, so the evidence link comes from here: the address of the page CI-1 watched.

The parity table (``PARITY_TABLE``) is committed below. Each row names one of our agents, one of its spec bars (its
text transcribed in ASCII from the MVP spec, some parenthetical notes and trailing clauses left out), the competitors
that bar must beat (the named products on the spec's "Beat" line; unnamed ones such as "secret-shopper services" or
"generic CRO tools" are not rows) and the lane features: exact capability names that, if one of those competitors
ships them, put the bar in question. The lane features and the out-of-lane list are DRAFTED by this lane (the spec
names competitors, not feature names); Andre confirms them. Source: project doc
``claude/spec-2026-11-21-mvp-32-agent-draft-specs.md`` (v0.1, draft bars).

One proposal record per change in a report whose status is ``changed`` or ``needs_review`` (a ``baseline``,
``no_change`` or ``refused`` report carries no changes and yields nothing). The rules, applied in this order; any
change they do not place by an exact match goes to ``andre_decides`` with the reason, never a guess:
1. the page is not in the registry, or its address is not a plain, credential-free http(s) address (CI-1's own
   address check): ``andre_decides``, no evidence link;
2. CI-1 flagged the version for review: ``andre_decides``;
3. the competitor name or any text in the change holds a character outside printable ASCII: ``andre_decides``;
4. the competitor is not named in any row of the table: ``andre_decides``;
5. by change type:
   - ``new_feature`` whose feature is a lane feature of a row (exact, case-sensitive match), from a competitor that
     row names: ``propose`` (with a suggested bar); from a competitor the row does not name: ``andre_decides``;
     an exact out-of-lane feature: ``no_gap``; any other feature: ``andre_decides``;
   - ``removed_feature`` and ``removed_plan``: ``no_gap`` (a competitor losing something cannot break a parity bar);
   - ``price_change``: a negative price on either side, or a cut: ``andre_decides`` (the table holds no price bars;
     pricing is Andre's call); a rise: ``no_gap``;
   - ``new_plan`` (CI-1 does not itemise its contents), ``terms_change`` (free text) and ``changelog_rewritten``:
     ``andre_decides``.
CI-1 emits no limit or SLA fields, so no rule reads them: limits and SLAs that appear in terms text reach Andre
through the ``terms_change`` rule.

Must-nevers, enforced in code: a ``propose`` record always carries the change id and an evidence address (rule 1
runs first, and ``_record`` re-checks before it returns); neither the reason nor the suggested bar states a number
that is not in the change record, the competitor's name or our own bar text (``_record`` checks every digit run and
fails closed to ``andre_decides`` with a fixed, digit-free reason); nothing is applied.

Malformed input (wrong types, a field outside CI-1's contract, a duplicate page version, sizes past the bounds) raises
ValueError and nothing else. The caller's input is never changed.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Optional

import change_watcher as cw

DECISIONS = ("propose", "no_gap", "andre_decides")
SPEC_SOURCE = "claude/spec-2026-11-21-mvp-32-agent-draft-specs.md (MVP draft specs v0.1)"

MAX_REPORTS = 10_000
MAX_CHANGES = 100_000
MAX_PAGES = 10_000
MAX_TEXT = 500
MAX_PRICE = 10_000_000


@dataclass(frozen=True)
class ParityRow:
    agent: str
    bar_id: str
    current_bar: str
    competitors: tuple          # named products on the spec's "Beat" line
    lane_features: tuple        # exact capability names (drafted by this lane; Andre confirms)


@dataclass(frozen=True)
class Proposal:
    """One per CI-1 change. Field names and meanings are stable (CI-3 consumes them)."""
    proposal_id: str
    change_id: str                       # "<page_id>/v<version>#<index of the change in the report>"
    evidence_url: Optional[str]          # the watched page's address; None only for andre_decides
    competitor: Optional[str]            # from the page registry; None when the page is not in it
    agent: Optional[str]                 # our agent whose bar is in question, when a row applies
    bar_id: Optional[str]
    current_bar: Optional[str]           # the row's bar text, when a row applies
    suggested_bar: Optional[str]         # only on propose
    reason: str
    decision: str                        # one of DECISIONS


PARITY_TABLE = (
    ParityRow("RR-S1", "RR-S1/form-and-reply",
              "broken-form detection 100% on the fixture set (JS errors, captcha loops, dead endpoints, mail going to "
              "spam); reply time measured to +/-1 minute",
              ("Podium",), ("Speed-to-lead reporting", "Form testing")),
    ParityRow("RR-S3", "RR-S3/one-tap",
              ">= 98% agreement with labeled fixtures on 'can a visitor call or book in one tap'",
              ("Lighthouse",), ("Mobile tap-target audit", "Click-to-call check")),
    ParityRow("RR-S4", "RR-S4/field-accuracy",
              ">= 99% field-level accuracy on 100 fixture profiles; 0 false 'missing' flags on fields that are present",
              ("BrightLocal", "Local Falcon"), ("Profile completeness audit",)),
    ParityRow("RR-S5", "RR-S5/review-metrics",
              "metrics match the answer key within +/-1 review on every profile; the competitor set matches the "
              "map-pack top 3 for the client's main query",
              ("Birdeye", "Podium"), ("Review dashboard", "Competitor review benchmark")),
    ParityRow("SEO-L1", "SEO-L1/field-match",
              "after sync, 100% field match on the fixture network; conflicts always surfaced, never silently "
              "overwritten",
              ("Yext", "BrightLocal"), ("Listing sync", "Apple Business Connect sync")),
    ParityRow("SEO-L2", "SEO-L2/policy-and-facts",
              "0 policy violations; every fact traces to a pack id (100%); 0 invented facts",
              ("Local Viking", "Local Optics"), ("Scheduled GBP posts",)),
    ParityRow("SEO-C3", "SEO-C3/crawler-verdicts",
              ">= 99% correct allow/block verdicts on >= 200 fixture configs",
              ("Cloudflare",), ("AI crawler report",)),
    ParityRow("SEO-X2", "SEO-X2/position-match",
              "position matches a re-pull within +/-1 on >= 95% of 1,000 fixture keyword/location pairs; volatility "
              "marked when results disagree",
              ("Semrush", "SE Ranking"), ("Rank tracking", "AI Overview tracking", "Local rank grid")),
    ParityRow("SEO-X3", "SEO-X3/schema-valid",
              "100% pass schema.org validation and Google's rich-result rules on >= 300 fixture pages; 0 markup of "
              "content not on the page",
              ("Schema App",), ("Schema markup generator",)),
    ParityRow("SEO-X4", "SEO-X4/redirects",
              "100% of planted 404s found; redirect targets correct per the oracle on >= 500 fixture URL pairs; 0 "
              "chains or loops",
              ("Screaming Frog",), ("Redirect map", "Broken link crawl")),
    ParityRow("RR-F6", "RR-F6/no-double-booking",
              "0 double-bookings and 0 out-of-rule bookings on >= 300 fixture booking requests; 100% of 'booked' "
              "confirmations backed by a read-back",
              ("Empathia", "Smith.ai", "Goodcall"), ("AI receptionist booking", "Calendar write-back")),
)

# Known capabilities outside every bar's lane (drafted by this lane; Andre confirms). Exact, case-sensitive.
OUT_OF_LANE = frozenset({"Payments by text", "Zapier integration", "Team inbox", "Web chat", "Two-way texting",
                         "Spanish support", "Reporting dashboard", "Invoicing", "Email marketing"})

R_NO_EVIDENCE = ("the page is not in the registry or its address is not a plain http(s) address, so there is no "
                 "evidence link")
R_CI1_REVIEW = "the change watcher flagged this version for a person to check"
R_NON_ASCII = "the competitor name or the change holds a character outside printable ASCII"
R_UNKNOWN_COMPETITOR = "the competitor is not named in the parity table"
R_IN_LANE = "a competitor this bar must beat shipped a capability in the bar's lane"
R_OUTSIDE_BEAT = "a capability in this bar's lane, shipped by a competitor the bar's Beat line does not name"
R_OUT_OF_LANE = "the capability is outside every parity bar's lane"
R_UNKNOWN_FEATURE = "the capability is not in the parity table (no exact match)"
R_REMOVED_FEATURE = "a competitor removing a capability cannot break a parity bar"
R_REMOVED_PLAN = "a competitor removing a plan cannot break a parity bar"
R_PRICE_RISE = "a price rise cannot break a parity bar (the table holds no price bars)"
R_PRICE_CUT = "a price cut, and the table holds no price bars, so pricing is Andre's call"
R_NEGATIVE_PRICE = "a negative price in the change record"
R_NEW_PLAN = "a new plan, whose contents the change watcher does not itemise"
R_TERMS = "a terms change is free text the rules do not read"
R_REWRITTEN = "the competitor rewrote its changelog"
R_NUMBER_GUARD = "a drafted sentence held a number not in the change record or our bar, so it is withheld"

_CHANGE_KEYS = {
    "new_plan": ({"type", "plan"},),
    "price_change": ({"type", "plan", "from", "to"},),
    "new_feature": ({"type", "feature"}, {"type", "plan", "feature"}),
    "removed_feature": ({"type", "feature"}, {"type", "plan", "feature"}),
    "removed_plan": ({"type", "plan"},),
    "changelog_rewritten": ({"type"},),
    "terms_change": ({"type", "from", "to"},),
}
_INT_FIELDS = {"price_change": ("from", "to")}
_REPORT_FIELDS = ("page_id", "version", "status", "changes", "reasons", "compared_to")
_DIGITS = re.compile(r"\d+")


# ---------------------------------------------------------------- the table, checked once at import
def _check_table(table: tuple) -> tuple:
    by_feature, competitors, ids = {}, set(), set()
    for row in table:
        if row.bar_id in ids:
            raise ValueError(f"duplicate bar id {row.bar_id}")
        ids.add(row.bar_id)
        for f in row.lane_features:
            if f in by_feature or f in OUT_OF_LANE:
                raise ValueError(f"lane feature {f!r} is in more than one place")
            by_feature[f] = row
        competitors |= set(row.competitors)
    return by_feature, frozenset(competitors)


_BY_FEATURE, _COMPETITORS = _check_table(PARITY_TABLE)


# ---------------------------------------------------------------- input validation
def _ascii(text: str) -> bool:
    return all(" " <= c <= "~" for c in text)


def _text(v: object, what: str) -> str:
    if type(v) is not str or not v or len(v) > MAX_TEXT:
        raise ValueError(f"{what} must be non-empty text of at most {MAX_TEXT} characters")
    return v


def _change(c: object) -> dict:
    if type(c) is not dict or any(type(k) is not str for k in c):
        raise ValueError("each change must be an object with text keys")
    t = c.get("type")
    if type(t) is not str or t not in _CHANGE_KEYS or set(c) not in _CHANGE_KEYS[t]:
        raise ValueError("a change must have one of the change watcher's types and exactly its fields")
    out = {"type": t}
    for k in c:
        if k == "type":
            continue
        if k in _INT_FIELDS.get(t, ()):
            if type(c[k]) is not int or not -MAX_PRICE <= c[k] <= MAX_PRICE:
                raise ValueError("a price must be a whole number (int) within bounds")
            out[k] = c[k]
        else:
            out[k] = _text(c[k], f"change field {k!r}")
    if t == "price_change" and out["from"] == out["to"]:
        raise ValueError("a price change must change the price")
    return out


def _report(r: object) -> tuple:
    if type(r) is not cw.VersionReport:
        raise ValueError("each report must be a change_watcher.VersionReport")
    page_id, version, status, changes, reasons, compared_to = (getattr(r, f) for f in _REPORT_FIELDS)
    page_id = _text(page_id, "page_id")
    if not _ascii(page_id) or len(page_id) > cw.MAX_ID:
        raise ValueError("page_id must be printable ASCII of at most 200 characters")
    if type(version) is not int or not 0 <= version <= cw.MAX_VERSION:
        raise ValueError("version must be a whole number (int) from 0 to 1,000,000")
    if type(status) is not str or status not in cw.STATUSES:
        raise ValueError("status must be one of the change watcher's statuses")
    if type(changes) is not tuple or type(reasons) is not tuple:
        raise ValueError("changes and reasons must be tuples")
    if len(changes) > MAX_CHANGES:
        raise ValueError("too many changes in one report")
    for x in reasons:
        _text(x, "a reason")
    if compared_to is not None and (type(compared_to) is not int or not 0 <= compared_to < version):
        raise ValueError("compared_to must be None or an earlier version (int)")
    if status in ("baseline", "no_change", "refused") and changes:
        raise ValueError(f"a {status} report carries no changes")
    if status == "changed" and (not changes or reasons or compared_to is None):
        raise ValueError("a changed report has changes, no reasons and the version it was compared to")
    if status in ("needs_review", "refused") and not reasons:
        raise ValueError(f"a {status} report says why")
    if status in ("baseline", "no_change") and reasons:
        raise ValueError(f"a {status} report has no reasons")
    if (status == "no_change" and compared_to is None) or (status in ("baseline", "refused") and
                                                           compared_to is not None):
        raise ValueError("compared_to does not fit the status")
    if status == "needs_review" and changes and compared_to is None:
        raise ValueError("a needs_review report with changes says which version it was compared to")
    return page_id, version, status, tuple(_change(c) for c in changes)


def _pages(pages: object) -> dict:
    if type(pages) is not dict:
        raise ValueError("pages must be an object keyed by page_id")
    if len(pages) > MAX_PAGES:
        raise ValueError(f"at most {MAX_PAGES} pages")
    out = {}
    for pid, p in pages.items():
        _text(pid, "a registry page_id")
        if type(p) is not dict or set(p) != {"competitor", "url"} or any(type(k) is not str for k in p):
            raise ValueError("a registry entry must be exactly {competitor, url}")
        url = p["url"]
        if type(url) is not str or not url or len(url) > cw.MAX_URL:
            raise ValueError("a registry url must be non-empty text of at most 2,048 characters")
        host, problems = cw._read_url(url)
        out[pid] = (_text(p["competitor"], "a competitor name"), url if host is not None and not problems else None)
    return out


# ---------------------------------------------------------------- the rules
def _place(change: dict, competitor: str) -> tuple:
    """(decision, row or None, reason) for a change from a competitor the table names, every text ASCII."""
    t = change["type"]
    if t == "new_feature":
        f = change["feature"]
        row = _BY_FEATURE.get(f)
        if row is not None:
            if competitor in row.competitors:
                return "propose", row, R_IN_LANE
            return "andre_decides", row, R_OUTSIDE_BEAT
        if f in OUT_OF_LANE:
            return "no_gap", None, R_OUT_OF_LANE
        return "andre_decides", None, R_UNKNOWN_FEATURE
    if t == "removed_feature":
        return "no_gap", _BY_FEATURE.get(change["feature"]), R_REMOVED_FEATURE
    if t == "removed_plan":
        return "no_gap", None, R_REMOVED_PLAN
    if t == "price_change":
        if change["from"] < 0 or change["to"] < 0:
            return "andre_decides", None, R_NEGATIVE_PRICE
        if change["to"] < change["from"]:
            return "andre_decides", None, R_PRICE_CUT
        return "no_gap", None, R_PRICE_RISE
    if t == "new_plan":
        return "andre_decides", None, R_NEW_PLAN
    if t == "terms_change":
        return "andre_decides", None, R_TERMS
    return "andre_decides", None, R_REWRITTEN          # changelog_rewritten, the only type left


def _detail(change: dict, competitor: Optional[str]) -> str:
    """The change in a fixed sentence, every value copied from the record."""
    who = competitor if competitor is not None else "an unregistered page"
    t = change["type"]
    plan = f" on plan '{change['plan']}'" if "plan" in change else ""
    if t in ("new_feature", "removed_feature"):
        verb = "shipped" if t == "new_feature" else "removed"
        return f"{who} {verb} '{change['feature']}'{plan}"
    if t == "price_change":
        return f"{who} changed the price{plan} from ${change['from']}/mo to ${change['to']}/mo"
    if t in ("new_plan", "removed_plan"):
        return f"{who} {'added' if t == 'new_plan' else 'removed'} plan '{change['plan']}'"
    if t == "terms_change":
        return f"{who} changed its terms from '{change['from']}' to '{change['to']}'"
    return f"{who} rewrote its changelog"


def _record(change_id: str, url: Optional[str], competitor: Optional[str], change: dict, decision: str,
            row: Optional[ParityRow], reason: str) -> Proposal:
    suggested = None
    if decision == "propose":
        suggested = (f"{row.current_bar}; plus: match {competitor}'s new capability '{change['feature']}' on the "
                     f"fixture set before live use")
    text = f"{reason}: {_detail(change, competitor)}"
    allowed = set()
    for v in list(change.values()) + [competitor or "", row.current_bar if row else ""]:
        allowed |= set(_DIGITS.findall(str(v)))
    if any(set(_DIGITS.findall(s or "")) - allowed for s in (text, suggested)):
        decision, suggested, text = "andre_decides", None, R_NUMBER_GUARD
    if decision == "propose" and (not url or not change_id):    # never propose without an evidence link
        decision, suggested, text = "andre_decides", None, R_NO_EVIDENCE
    pid = "gap-" + hashlib.sha256(change_id.encode("ascii")).hexdigest()[:16]
    return Proposal(pid, change_id, url, competitor, row.agent if row else None, row.bar_id if row else None,
                    row.current_bar if row else None, suggested, text, decision)


def _one(page_id: str, version: int, status: str, i: int, change: dict, registry: dict) -> Proposal:
    change_id = f"{page_id}/v{version}#{i}"
    entry = registry.get(page_id)
    competitor = entry[0] if entry else None
    url = entry[1] if entry else None
    if url is None:
        return _record(change_id, None, competitor, change, "andre_decides", None, R_NO_EVIDENCE)
    if status == "needs_review":
        return _record(change_id, url, competitor, change, "andre_decides", None, R_CI1_REVIEW)
    texts = [competitor] + [v for v in change.values() if type(v) is str]
    if not all(_ascii(x) for x in texts):
        return _record(change_id, url, competitor, change, "andre_decides", None, R_NON_ASCII)
    if competitor not in _COMPETITORS:
        return _record(change_id, url, competitor, change, "andre_decides", None, R_UNKNOWN_COMPETITOR)
    decision, row, reason = _place(change, competitor)
    return _record(change_id, url, competitor, change, decision, row, reason)


# ---------------------------------------------------------------- the analyst
def analyse(reports: list, pages: dict) -> tuple:
    """One ``Proposal`` per change in ``reports``, sorted by page_id, version, then the change's place in its report."""
    try:
        return _analyse(reports, pages)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the reports or the page registry cannot be read") from exc


def _analyse(reports: list, pages: dict) -> tuple:
    if type(reports) is not list:
        raise ValueError("reports must be a list")
    if len(reports) > MAX_REPORTS:
        raise ValueError(f"at most {MAX_REPORTS} reports per call")
    registry = _pages(pages)
    read, total = [], 0
    for r in reports:
        total += len(r.changes) if type(r) is cw.VersionReport and type(r.changes) is tuple else 0
        if total > MAX_CHANGES:
            raise ValueError(f"at most {MAX_CHANGES} changes per call")
        read.append(_report(r))
    if len({(r[0], r[1]) for r in read}) != len(read):
        raise ValueError("a page version appears twice")
    read.sort(key=lambda r: (r[0], r[1]))
    return tuple(_one(pid, v, status, i, c, registry)
                 for pid, v, status, changes in read for i, c in enumerate(changes))
