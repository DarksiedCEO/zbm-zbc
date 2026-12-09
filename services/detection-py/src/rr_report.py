"""Revenue Recovery findings report for a client, from one orchestrator-go scan result (ADR 0020 section 8).

Input: the JSON body of ``POST /revenue-recovery/scan`` for a connected store (``data_source`` ``shopify:<snapshot>``,
with ``store_coverage``). Output: a structured report (dict) and its Markdown rendering.

The existing Revenue Recovery rules apply (ADR 0001 "Evidence class and methodology", AEGIS M1/M2/N4):
  - every dollar figure carries its evidence class; OBSERVED figures are read off the store's own records with exact
    arithmetic and are the only ones marked quotable; ESTIMATED figures read "est." and say what they assume;
    UNKNOWN findings carry no dollar figure and the text gives none;
  - there is no headline score and no grand total: figures of different evidence classes are never added together,
    and findings on one order from two agents are flagged, not summed (ADR 0001 decision 3);
  - an agent that had no data from this source is listed as NOT COVERED with the reason — its silence is never shown
    as a clean result.
Projections are ESTIMATED by construction (a window's figures extended to a year, with the assumption stated); they
are not findings and are not on the ledger. One projection per check and evidence class: an OBSERVED and an
ESTIMATED base are never added together, and a projection from ESTIMATED findings also carries their assumptions.

L-3 (final go-live AEGIS, Oct 25 2026): a scan whose ledger chain did not verify is refused, never rendered with
"chain verified: NO".
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

AGENT_TITLES = {
    "discount-misuse-v1": "Stacked discount codes",
    "affiliate-coupon-extension-v1": "Affiliate commission on coupon-driven orders",
    "abandoned-cart-coverage-v1": "Abandoned carts without a recovery flow",
    "renewal-never-triggered-v1": "Subscription renewals never triggered",
    "server-side-attribution-v1": "Orders invisible to server-side attribution",
    "cross-channel-attribution-v1": "Cross-channel attribution gaps",
    "platform-integration-v1": "Platform integration gaps",
    "contract-pricing-term-drift-v1": "Contract pricing drift",
}
MIN_PROJECTION_WINDOW_DAYS = 14
CENT = Decimal("0.01")

# Lane P (docs/rr/fba-reimbursement.md): the Amazon FBA reimbursement check runs on a file the merchant exported from
# Seller Central, not on the store snapshot, so it is not part of the orchestrator's scan. Its route's answer is
# attached to a report with build_report(scan, fba_reimbursement=...). Its findings are not on the evidence ledger
# and the report says so; none is quotable; nothing of it is projected.
FBA_AGENT_ID = "fba-reimbursement-v1"
FBA_AGENT_TITLES = {FBA_AGENT_ID: "Amazon FBA reimbursements"}
FBA_CHECKS = {
    "fba_lost_unreimbursed": "Units lost or damaged in an Amazon fulfilment centre, not reimbursed",
    "fba_refund_not_returned": "Refunded units neither returned nor reimbursed",
    "fba_below_recorded_value": "Reimbursements below your recorded unit value",
}
FBA_ENTITY_NOUNS = {"amazon_order": "Amazon order", "fnsku": "FNSKU", "reimbursement": "Amazon reimbursement"}
FBA_EVIDENCE = frozenset({"ESTIMATED", "UNKNOWN"})


class ReportInputError(ValueError):
    pass


def _money(s: str) -> Decimal:
    d = Decimal(s)
    if d.as_tuple().exponent < -2:
        raise ReportInputError("money with more than two decimals")
    return d


def _fmt(d: Decimal) -> str:
    return f"${d.quantize(CENT, ROUND_HALF_UP):,.2f}"


def _dt(s: object) -> datetime | None:
    """An ISO timestamp WITH a UTC offset, or None. Anything else is ReportInputError: a naive or malformed time
    cannot be compared with the snapshot time and must not reach the window arithmetic as a TypeError."""
    if s is None or s == "":
        return None
    if not isinstance(s, str):
        raise ReportInputError("a timestamp is not a string")
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ReportInputError("a timestamp is not ISO 8601") from None
    if d.tzinfo is None or d.utcoffset() is None:
        raise ReportInputError("a timestamp has no UTC offset")
    return d


_MD_SPECIAL = set("\\`*_[]<>|~&")
# A token GitHub-flavoured Markdown would turn into a link by itself (extended autolinks: scheme://, www., e-mail).
# Escapes do not stop those (they are matched after escapes are resolved), so such a token goes in a code span.
_LINKISH = re.compile(r"[^\s|]*(?:://|www\.|@)[^\s|]*", re.IGNORECASE)


def _code_span(tok: str) -> str:
    fence = "`" * (max((len(r) for r in re.findall(r"`+", tok)), default=0) + 1)
    return f"{fence} {tok} {fence}"


def _escape(text: str) -> str:
    return "".join("\\" + ch if ch in _MD_SPECIAL else ch for ch in text)


def _md(text: str) -> str:
    """Text from the store (a discount code inside a finding's cause) as literal Markdown: no link, autolink, image,
    HTML, emphasis or table cell can be smuggled into the client's report."""
    text = str(text).replace("\n", " ").replace("\r", " ")
    out, pos = [], 0
    for m_ in _LINKISH.finditer(text):
        out += [_escape(text[pos:m_.start()]), _code_span(m_.group(0))]
        pos = m_.end()
    out.append(_escape(text[pos:]))
    return "".join(out)


def _window_days(window: dict, taken: datetime | None) -> tuple[int | None, str | None]:
    """(days, basis) of the window the observed figures cover (AEGIS golive-rr M2).

    Not truncated: every order in the requested lookback was read, so the window is the lookback itself
    (``requested_start`` to the snapshot time, else ``lookback_days``) however few orders it held: measuring from the
    oldest order would shrink the window and inflate a yearly projection. Truncated: older orders were not read, so
    the figures cover only back to the oldest order read."""
    if not taken:
        return None, None
    if window.get("truncated_by"):
        oldest = _dt(window.get("oldest_order_read"))
        if not oldest:
            return None, None
        return max(1, round((taken - oldest).total_seconds() / 86400)), "oldest_order_read"
    start = _dt(window.get("requested_start"))
    if start:
        return max(1, round((taken - start).total_seconds() / 86400)), "requested_window"
    lb = window.get("lookback_days")
    if isinstance(lb, int) and not isinstance(lb, bool) and lb >= 1:
        return lb, "requested_window"
    return None, None


PROJECTION_ASSUMPTION = ("the store keeps the same order volume, the same codes and the same stacking rate for a "
                         "year; nothing in the data shows that it will. Orders left out of the analysis (listed "
                         "above) are not in the base")


def _projection(agent_id: str, ev_class: str, total: Decimal, window_days: int, window_basis: str | None,
                window: dict) -> dict:
    """One ESTIMATED yearly projection from one evidence class of one check's figures in the window (H-1: the base
    is the corrected findings, and an ESTIMATED base says so and keeps its findings' assumption)."""
    base = f"{_fmt(total)} observed" if ev_class == "OBSERVED" else f"est. {_fmt(total)} ({ev_class} findings)"
    if window_basis == "requested_window":
        basis = f"{base} in the {window_days}-day window read (every order in it was read) x 365/{window_days}"
    else:
        basis = (f"{base} over the {window_days} days back to the oldest order read (the read stopped at the "
                 f"{str(window.get('truncated_by')).replace('_', ' ')} limit) x 365/{window_days}")
    assumption = PROJECTION_ASSUMPTION
    if ev_class != "OBSERVED":
        assumption += "; and the assumption stated on each finding holds"
        if agent_id == "discount-misuse-v1":
            assumption += " (that the store intends at most one discount code per order)"
    return {"agent_id": agent_id, "evidence_class": "ESTIMATED", "base_evidence_class": ev_class, "confidence": "low",
            "amount_usd": str((total * Decimal(365) / Decimal(window_days)).quantize(CENT, ROUND_HALF_UP)),
            "basis": basis, "assumption": assumption}


def _fba_checks(cov: dict) -> dict:
    checks = cov.get("checks")
    if not isinstance(checks, dict) or set(checks) != set(FBA_CHECKS):
        raise ReportInputError("the FBA coverage note does not list its three rules")
    for c in checks.values():
        if not isinstance(c, dict) or not isinstance(c.get("covered"), bool) or not isinstance(c.get("why"), str):
            raise ReportInputError("an FBA rule has no boolean covered or no reason")
    if cov.get("covered") is not any(c["covered"] for c in checks.values()):
        raise ReportInputError("the FBA check's covered flag disagrees with its rules")
    return checks


def _fba_row(f: dict, client: str, checks: dict) -> dict:
    if f.get("client_id") != client:
        raise ReportInputError("an FBA finding belongs to another client")
    if f.get("agent_id") != FBA_AGENT_ID or f.get("entity_type") not in FBA_ENTITY_NOUNS:
        raise ReportInputError("an FBA finding names another agent or an unknown entity")
    rule = checks.get(f.get("methodology_id"))
    if not rule or not rule["covered"]:
        raise ReportInputError("an FBA finding comes from a rule the coverage note does not mark covered")
    rv, ev = f.get("recoverable_value"), f.get("evidence_class")
    if ev not in FBA_EVIDENCE or (rv is None) != (ev == "UNKNOWN"):
        raise ReportInputError("an FBA finding's evidence class and figure disagree")
    amount = _money(rv["amount_usd"]) if rv else None
    return {"finding_id": f["finding_id"], "agent_id": FBA_AGENT_ID, "entity_id": f["entity_id"],
            "entity_type": f["entity_type"], "evidence_class": ev,
            "amount_usd": str(amount) if amount is not None else None,
            "classification": rv["classification"] if rv else None, "confidence": rv["confidence"] if rv else None,
            "cause": f["cause_description"], "methodology": f["methodology"], "quotable": False,
            "also_claimed_by_another_agent": False, "on_ledger": False}


def _fba_part(fba: dict, client: str, listed: set[str]) -> tuple[dict, list[dict], dict]:
    """The FBA route's answer as (check entry, finding rows, coverage summary), refused unless it is consistent: one
    client, the FBA agent only, findings only from rules marked covered, ESTIMATED or UNKNOWN only."""
    if FBA_AGENT_ID in listed:
        raise ReportInputError("the scan's coverage note already lists the FBA check")
    cov = fba.get("coverage") if isinstance(fba, dict) else None
    findings = fba.get("findings") if isinstance(fba, dict) else None
    if not isinstance(cov, dict) or not isinstance(findings, list) or cov.get("agent_id") != FBA_AGENT_ID:
        raise ReportInputError("not an answer of the FBA reimbursement route")
    if not isinstance(cov.get("why"), str):
        raise ReportInputError("the FBA coverage note has no reason")
    checks = _fba_checks(cov)
    rows = [_fba_row(f, client, checks) for f in findings]
    if cov.get("client_id") != client:
        # FBA-T2: checked on the coverage note too, so a clean answer of another client (no finding to carry the
        # tenant) never lends its rules, periods and row counts to this client's report.
        raise ReportInputError("the FBA answer belongs to another client")
    if len({r["finding_id"] for r in rows}) != len(rows):
        raise ReportInputError("an FBA finding is listed twice")
    estimated = [Decimal(r["amount_usd"]) for r in rows if r["amount_usd"] is not None]
    # FBA-T5: a rule that ran on an empty report it subtracts from says "partly covered" in the note's reason too.
    partial = cov["covered"] and (not all(c["covered"] for c in checks.values())
                                  or cov["why"].startswith("partly covered"))
    entry = {"agent_id": FBA_AGENT_ID, "title": FBA_AGENT_TITLES[FBA_AGENT_ID], "covered": cov["covered"],
             "why": cov["why"], "partial": partial, "findings": len(rows), "observed_usd_in_window": None,
             "estimated_usd_in_window": str(sum(estimated, Decimal(0)).quantize(CENT)) if estimated else None,
             "modeled_usd_in_window": None,
             "findings_without_figure": sum(1 for r in rows if r["evidence_class"] == "UNKNOWN")}
    reports = cov.get("reports") if isinstance(cov.get("reports"), dict) else {}
    summary = {"checks": {k: {"covered": c["covered"], "why": c["why"]} for k, c in checks.items()},
               "reports": {k: v for k, v in sorted(reports.items()) if isinstance(v, dict)},
               "on_ledger": False}
    return entry, rows, summary


def build_report(scan: dict, fba_reimbursement: dict | None = None) -> dict:
    src = scan.get("data_source") or ""
    cov = scan.get("store_coverage")
    if not src.startswith("shopify:") or not isinstance(cov, dict) or scan.get("non_live_data_source") is not False:
        raise ReportInputError("not a scan of a connected store (fixture scans are never reported to a client)")
    if (scan.get("ledger_verify") or {}).get("valid") is not True:
        raise ReportInputError("the scan's ledger chain did not verify; no client report is rendered from it")
    client = scan["client_id"]
    findings = scan.get("findings") or []
    overlap_entities = {k.split("|", 2)[2] for k in (scan.get("overlapping_claims") or {})}
    rows, by_agent = [], defaultdict(list)
    for f in findings:
        if f.get("client_id") != client:
            raise ReportInputError("a finding belongs to another client")
        rv = f.get("recoverable_value")
        ev = f["evidence_class"]
        if (rv is None) != (ev == "UNKNOWN"):
            raise ReportInputError("evidence class and figure disagree")
        amount = _money(rv["amount_usd"]) if rv else None
        row = {"finding_id": f["finding_id"], "agent_id": f["agent_id"], "entity_id": f["entity_id"],
               "evidence_class": ev, "amount_usd": str(amount) if amount is not None else None,
               "classification": rv["classification"] if rv else None,
               "confidence": rv["confidence"] if rv else None, "cause": f["cause_description"],
               "methodology": f["methodology"], "quotable": ev == "OBSERVED" and amount is not None,
               "also_claimed_by_another_agent": f["entity_id"] in overlap_entities}
        rows.append(row)
        by_agent[f["agent_id"]].append(row)

    window = cov.get("window") or {}
    taken = _dt(cov.get("taken_at"))
    window_days, window_basis = _window_days(window, taken)

    agents = []
    projections = []
    order = list(AGENT_TITLES)
    listed = sorted((cov.get("agents") or {}).items(),
                    key=lambda kv: (not kv[1]["covered"], order.index(kv[0]) if kv[0] in order else len(order), kv[0]))
    for agent_id, c in listed:
        a_rows = by_agent.get(agent_id, [])
        observed = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "OBSERVED"]
        # L-A (AEGIS wave3): MODELED has its own column and projection; it is never summed under ESTIMATED.
        estimated = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "ESTIMATED"]
        modeled = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "MODELED"]
        entry = {"agent_id": agent_id, "title": AGENT_TITLES.get(agent_id, agent_id), "covered": bool(c["covered"]),
                 "why": c["why"], "findings": len(a_rows),
                 "observed_usd_in_window": str(sum(observed, Decimal(0)).quantize(CENT)) if observed else None,
                 "estimated_usd_in_window": str(sum(estimated, Decimal(0)).quantize(CENT)) if estimated else None,
                 "modeled_usd_in_window": str(sum(modeled, Decimal(0)).quantize(CENT)) if modeled else None,
                 "findings_without_figure": sum(1 for r in a_rows if r["evidence_class"] == "UNKNOWN")}
        agents.append(entry)
        if window_days and window_days >= MIN_PROJECTION_WINDOW_DAYS:
            for ev_class, figures in (("OBSERVED", observed), ("ESTIMATED", estimated), ("MODELED", modeled)):
                if figures:
                    projections.append(_projection(agent_id, ev_class, sum(figures, Decimal(0)), window_days,
                                                   window_basis, window))
    unknown_agents = sorted(set(by_agent) - {a["agent_id"] for a in agents})
    if unknown_agents:
        raise ReportInputError("findings from an agent the coverage note does not list")
    fba_summary = None
    if fba_reimbursement is not None:
        fba_entry, fba_rows, fba_summary = _fba_part(fba_reimbursement, client, {a["agent_id"] for a in agents})
        agents.append(fba_entry)
        rows.extend(fba_rows)
    report = {
        "report_version": "rr-client-report-1",
        "client_id": client, "shop": cov.get("shop"), "scan_id": scan["scan_id"], "as_of": scan["as_of"],
        "data_source": src, "snapshot_id": scan.get("store_snapshot_id"), "api_version": cov.get("api_version"),
        "window": window, "window_days": window_days, "window_basis": window_basis, "counts": cov.get("counts") or {},
        "agents": agents, "findings": rows, "projections": projections,
        "overlapping_entities": sorted(overlap_entities),
        "evidence_counts": {k: sum(1 for r in rows if r["evidence_class"] == k)
                            for k in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")},
        "customer_data": cov.get("customer_data"),
        "ledger": {"scan_events": scan.get("ledger_events_created", 0) + scan.get("ledger_events_already_present", 0),
                   "verified": True},
    }
    if fba_summary is not None:
        report["fba_reimbursement"] = fba_summary
    return report


def _amount_text(r: dict) -> str:
    if r["amount_usd"] is None:
        return "no dollar figure"
    a = _fmt(Decimal(r["amount_usd"]))
    return a if r["evidence_class"] == "OBSERVED" else f"est. {a}"


def render_markdown(rep: dict) -> str:
    if (rep.get("ledger") or {}).get("verified") is not True:
        raise ReportInputError("the scan's ledger chain did not verify; no client report is rendered from it")
    w = rep["window"]
    c = rep["counts"]
    if rep.get("window_basis") == "requested_window":
        scope_line = (f"- Window read: every order created from {w.get('requested_start') or '—'} to the snapshot "
                      f"({rep['window_days'] or 0} days; lookback asked: {w.get('lookback_days')} days")
    else:
        scope_line = (f"- Orders created from {w.get('oldest_order_read') or '—'} to {w.get('newest_order_read') or '—'} "
                      f"({rep['window_days'] or 0} days; lookback asked: {w.get('lookback_days')} days")
    L = [f"# Revenue Recovery findings — {rep['shop']}.myshopify.com", "",
         f"Client `{rep['client_id']}` · scan `{rep['scan_id']}` · as of {rep['as_of']} · "
         f"store snapshot `{rep['snapshot_id']}` (Shopify Admin API {rep['api_version']})", "",
         "## How to read this report", "",
         "- **OBSERVED** figures are read off your store's own order records with exact arithmetic. They are the only "
         "figures we quote as facts.",
         "- **est.** figures are ESTIMATED: observed inputs plus an assumption we state next to them. They hold only "
         "if that assumption holds, and we do not quote them as facts.",
         "- **MODELED** figures (marked est.) come from a statistical model; they have their own column and projection "
         "and are never added to observed or estimated figures.",
         "- **No dollar figure** means we found the gap but the data cannot support an amount.",
         "- There is no overall score and no grand total: figures of different kinds are never added together, and "
         "an order flagged by two checks is marked, not counted twice.", "",
         "## What we looked at", "",
         f"{scope_line}"
         f"{', limited to 60 days by the granted scopes' if w.get('lookback_limited_by_scope') else ''}"
         f"{'; read stopped at the ' + w['truncated_by'].replace('_', ' ') + ' limit, so older orders were not read' if w.get('truncated_by') else ''}).",
         *([f"- Orders found in the window are dated {w.get('oldest_order_read')} to {w.get('newest_order_read')}."]
           if rep.get("window_basis") == "requested_window" and w.get("oldest_order_read") else []),
         f"- {c.get('orders_read', 0)} orders read; {c.get('orders_analysed', 0)} analysed; "
         f"{sum((c.get('orders_excluded') or {}).values())} left out (below).",
         *_fba_scope_lines(rep.get("fba_reimbursement")), ""]
    if c.get("orders_excluded"):
        L += ["| Left out because | Orders |", "|---|---|"]
        L += [f"| {k.replace('_', ' ')} | {v} |" for k, v in c["orders_excluded"].items()]
        L.append("")
    L += ["## Checks run", "", "| Check | Covered by this store's data | Findings | Observed in window | "
          "Estimated in window | Modeled in window |", "|---|---|---|---|---|---|"]
    for a in rep["agents"]:
        cov = "yes" if a["covered"] else f"NOT COVERED — {_md(a['why'])}"
        if a.get("partial"):
            cov = f"partly — {_md(a['why'])}"
        obs = _fmt(Decimal(a["observed_usd_in_window"])) if a["observed_usd_in_window"] else "—"
        est = f"est. {_fmt(Decimal(a['estimated_usd_in_window']))}" if a["estimated_usd_in_window"] else "—"
        mod = f"est. {_fmt(Decimal(a['modeled_usd_in_window']))}" if a.get("modeled_usd_in_window") else "—"
        L.append(f"| {a['title']} | {cov} | {a['findings'] if a['covered'] else '—'} | {obs} | {est} | {mod} |")
    L += ["", "A check marked NOT COVERED had no data from this source: it found nothing because it could not look, "
          "not because there is nothing there.", "", *_fba_rule_lines(rep.get("fba_reimbursement")),
          "## Findings", ""]
    if not rep["findings"]:
        L += ["No findings in the covered checks for this window.", ""]
    for r in rep["findings"]:
        L += _finding_lines(r)
    if rep["projections"]:
        L += ["## Projections (ESTIMATED — not findings)", ""]
        for p in rep["projections"]:
            L += [f"- {AGENT_TITLES.get(p['agent_id'], p['agent_id'])}: **est. {_fmt(Decimal(p['amount_usd']))} a "
                  f"year** ({p['basis']}). Assumes {p['assumption']}. Confidence: {p['confidence']}.", ""]
    L += ["## Your customers' data", "",
          f"- {rep['customer_data']}. Orders are identified by their Shopify order ID only.",
          "- The read was read-only: the connection had no write access, and we refuse any credential that has it.", "",
          "## Evidence", "",
          f"- Scan recorded on ZBM's tamper-evident ledger ({rep['ledger']['scan_events']} events; chain verified), "
          f"tied to the store read by snapshot `{rep['snapshot_id']}`.",
          *([FBA_LEDGER_NOTE] if rep.get("fba_reimbursement") else []),
          ""]
    return "\n".join(L)


FBA_LEDGER_NOTE = ("- The Amazon FBA reimbursement findings come from files you exported from Amazon Seller Central. "
                   "They are not on the ledger and not tied to the snapshot: we did not read them from Amazon and "
                   "cannot confirm the files are complete beyond the row counts they declared.")


def _finding_lines(r: dict) -> list[str]:
    """One finding's section of the report."""
    title = AGENT_TITLES.get(r["agent_id"]) or FBA_AGENT_TITLES.get(r["agent_id"], r["agent_id"])
    noun = FBA_ENTITY_NOUNS.get(r.get("entity_type") or "", "order")
    out = [f"### {title} — {noun} `{r['entity_id']}`", "",
           f"- **{_amount_text(r)}** · evidence {r['evidence_class']}"
           + (f" · labels {r['classification']}/{r['confidence']}" if r["classification"] else "")
           + (" · quotable" if r["quotable"] else ""),
           f"- {_md(r['cause'])}",
           f"- How: {_md(r['methodology'])}"]
    if r["also_claimed_by_another_agent"]:
        out.append("- Also flagged by another check: do not add the two figures together.")
    if r.get("on_ledger") is False:
        out.append("- From the Amazon files you exported; not on ZBM's evidence ledger.")
    return [*out, ""]


def _count(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _fba_scope_lines(fba: dict | None) -> list[str]:
    """What the FBA check read, report by report (numbers, periods and the reader's own reasons only)."""
    if not fba:
        return []
    out = ["- Amazon FBA files you exported from Seller Central (we made no call to Amazon):"]
    for name, r in fba["reports"].items():
        declared = r.get("declared")
        got = f"{_count(r.get('read'))} of {_count(r.get('received'))} rows read"
        if isinstance(declared, int) and not isinstance(declared, bool):
            got += f", {declared} declared"
        period = f"{r.get('period_start') or '—'} to {r.get('period_end') or '—'}"
        state = "used" if r.get("usable") is True else f"NOT USED — {_md(str(r.get('why') or ''))}"
        left = r.get("left_out") if isinstance(r.get("left_out"), dict) else {}
        parts = ", ".join(f"{_count(v)} {str(k).replace('_', ' ')}" for k, v in sorted(left.items()) if _count(v))
        out.append(f"  - {_md(str(name).replace('_', ' '))}: {got}; period {_md(period)}; {state}"
                   + (f"; left out: {_md(parts)}" if parts else "") + ".")
    return out


def _fba_rule_lines(fba: dict | None) -> list[str]:
    """The FBA check's three rules, each covered or NOT COVERED with its reason."""
    if not fba:
        return []
    out = ["| Amazon FBA rule | Covered |", "|---|---|"]
    for key, title in FBA_CHECKS.items():
        c = fba["checks"][key]
        out.append(f"| {title} | {'yes — ' if c['covered'] else 'NOT COVERED — '}{_md(c['why'])} |")
    return [*out, ""]


def report_from_file(path: str, fba_path: str | None = None) -> tuple[dict, str]:
    """The report of one scan file, with the FBA reimbursement route's answer (a JSON file) attached when given."""
    with open(path, "rb") as f:
        scan = json.loads(f.read())
    fba = None
    if fba_path is not None:
        with open(fba_path, "rb") as f:
            fba = json.loads(f.read())
    rep = build_report(scan, fba_reimbursement=fba)
    return rep, render_markdown(rep)
