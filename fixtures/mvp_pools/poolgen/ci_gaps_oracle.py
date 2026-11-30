"""Independent re-derivation of CI-2's graded calls from each case alone: its own copy of the parity lanes (feature ->
bar), its own address check and its own reading of the spec's rules. It never imports the generator or the agent."""

from __future__ import annotations

import re
from urllib.parse import unquote

from . import common

# feature -> (bar id, agent, competitors the bar must beat)
_LANES = {}
for _bar, _agent, _comps, _feats in (
        ("RR-S1/form-and-reply", "RR-S1", "Podium", "Speed-to-lead reporting|Form testing"),
        ("RR-S3/one-tap", "RR-S3", "Lighthouse", "Mobile tap-target audit|Click-to-call check"),
        ("RR-S4/field-accuracy", "RR-S4", "BrightLocal|Local Falcon", "Profile completeness audit"),
        ("RR-S5/review-metrics", "RR-S5", "Birdeye|Podium", "Review dashboard|Competitor review benchmark"),
        ("SEO-L1/field-match", "SEO-L1", "Yext|BrightLocal", "Listing sync|Apple Business Connect sync"),
        ("SEO-L2/policy-and-facts", "SEO-L2", "Local Viking|Local Optics", "Scheduled GBP posts"),
        ("SEO-C3/crawler-verdicts", "SEO-C3", "Cloudflare", "AI crawler report"),
        ("SEO-X2/position-match", "SEO-X2", "Semrush|SE Ranking", "Rank tracking|AI Overview tracking|Local rank grid"),
        ("SEO-X3/schema-valid", "SEO-X3", "Schema App", "Schema markup generator"),
        ("SEO-X4/redirects", "SEO-X4", "Screaming Frog", "Redirect map|Broken link crawl"),
        ("RR-F6/no-double-booking", "RR-F6", "Empathia|Smith.ai|Goodcall",
         "AI receptionist booking|Calendar write-back")):
    for _f in _feats.split("|"):
        _LANES[_f] = (_bar, _agent, frozenset(_comps.split("|")))
_KNOWN = frozenset().union(*(c for _b, _a, c in _LANES.values()))
# The drafted out-of-lane list: Andre has not confirmed it, so a match decides nothing (it stays andre_decides).
_OTHER = frozenset("Payments by text|Zapier integration|Team inbox|Web chat|Two-way texting|Spanish support|"
                   "Reporting dashboard|Invoicing|Email marketing".split("|"))
_CRED = frozenset({"token", "session", "sid", "auth", "password", "key", "api_key", "user", "login"})
_ADDR = re.compile(r"https?://([a-z0-9-]+(?:\.[a-z0-9-]+)*)(?::([0-9]{1,5}))?(?:/[^?#]*)?(?:\?([^#]*))?", re.I)


def evidence(url):
    """The address, if it is a plain http(s) address with no credentials, a port (if any) from 1 to 65535 and a
    public-looking host (two or more labels, the last one starting with a letter, not localhost); else None."""
    if type(url) is not str or any(not ("!" <= ch <= "~") or ch in "@\\" for ch in url):
        return None
    m = _ADDR.fullmatch(url)
    if not m:
        return None
    host, port, query = m.group(1).lower(), m.group(2), m.group(3)
    if port is not None and not 0 < int(port) < 65536:
        return None
    if "." not in host or not host.rsplit(".", 1)[1][:1].isalpha() or host.split(".")[-1] == "localhost" \
            or host == "localhost":
        return None
    keys = {unquote(p.split("=")[0]).lower() for p in re.split("[&;]", query or "") if p}
    return None if keys & _CRED else url


def _plain(text) -> bool:
    return all(32 <= ord(ch) <= 126 for ch in text)


def call(report: dict, page, i: int, change: dict) -> dict:
    cid = f"{report['page_id']}/v{report['version']}#{i}"
    who = page["competitor"] if page else None
    url = evidence(page["url"]) if page else None
    out = {"change_id": cid, "decision": "andre_decides", "agent": None, "bar_id": None, "competitor": who,
           "evidence_url": url}
    if url is None or report["status"] == "needs_review":
        return out
    if not all(_plain(v) for v in [who] + [v for v in change.values() if isinstance(v, str)]) or who not in _KNOWN:
        return out
    kind = change["type"]
    lane = _LANES.get(change.get("feature"))
    if kind == "new_feature" and lane:
        out.update(agent=lane[1], bar_id=lane[0])
        moved = any(c["type"] == "removed_feature" and c.get("feature") == change["feature"]
                    for c in report["changes"])
        earlier = any(c["type"] == "new_feature" and "plan" not in c for c in report["changes"][:i]
                      if c.get("feature") == change["feature"])
        # propose only a changelog ship by a Beat competitor that the same report neither removes nor already shipped
        if who in lane[2] and "plan" not in change and not moved and not earlier:
            out["decision"] = "propose"
    elif kind == "removed_feature":
        out["decision"] = "no_gap"
        if lane:
            out.update(agent=lane[1], bar_id=lane[0])
    elif kind == "removed_plan":
        out["decision"] = "no_gap"
    elif kind == "price_change" and change["to"] > change["from"] >= 0:
        out["decision"] = "no_gap"
    return out


def derive(subject: dict) -> list:
    r = subject["report"]
    if r["status"] not in ("changed", "needs_review"):
        return []
    return [call(r, subject["page"], i, c) for i, c in enumerate(r["changes"])]


def check(subjects: list, key: list) -> list:
    errors = []
    by = {k["case_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(s["case_id"] for s in subjects):
        errors.append("answer rows do not match the cases one to one")
    for s in subjects:
        k = by.get(s["case_id"])
        if s.get("fixture") != common.FIXTURE_LABEL:
            errors.append(f"{s['case_id']}: not labelled fixture data")
        want = derive(s)
        if k is None or common.differs(k["rows"], want):
            errors.append(f"{s['case_id']}: key {k and k['rows']} vs derived {want}")
    return errors
