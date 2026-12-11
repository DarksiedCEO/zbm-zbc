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

from zbm_schema.payments import MAX_INTENT_WINDOW_DAYS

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
# Checks fed by the payment-state records a snapshot carries only when the payment-check switch is on
# (docs/rr/failed-payments.md). Kept apart from AGENT_TITLES (the checks every store snapshot lists): this check
# appears in a report only when the coverage note lists it.
PAYMENT_AGENT_TITLES = {
    "failed-payments-v1": "Failed and unpaid payments",
}
# Checks whose figures are never projected to a year: an uncaptured authorization is a state at the store read, not
# a rate over the window, so "x 365 / window days" would invent revenue.
NO_PROJECTION_AGENTS = frozenset({"failed-payments-v1"})
# coverage.payments.left_out reasons that drop an unpaid order the check could not read (a test, cancelled or
# duplicate copy is not a failure the store has, so it is only counted).
UNREAD_PAYMENT_REASONS = {"money_format_or_currency": "non-USD or unreadable money",
                          "schema_refused": "a record the check could not hold"}
# Why the store read gave up the customer field (store_connector.shopify_client._FormRefused / too costly).
CUSTOMER_MATCHING_REFUSED_REASONS = {
    "customer_field_access_denied": "Shopify denied access to the customer field",
    "customer_field_refused": "Shopify answered the customer field with an error",
    "customer_field_unparsed": "Shopify's answer to the query with the customer field could not be read",
    "customer_query_too_costly": "the query with the customer field was too costly even one order at a time",
}
# The widest window in which the store read matches a paid order to an attempt (zbm_schema.payments).
MATCHED_TO_PAID_MAX_DAYS = MAX_INTENT_WINDOW_DAYS
MIN_PROJECTION_WINDOW_DAYS = 14
CENT = Decimal("0.01")


class ReportInputError(ValueError):
    pass


def _title(agent_id: str) -> str:
    """The client-facing name of a check."""
    return AGENT_TITLES.get(agent_id) or PAYMENT_AGENT_TITLES.get(agent_id, agent_id)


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


def build_report(scan: dict) -> dict:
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
    order = list(AGENT_TITLES) + list(PAYMENT_AGENT_TITLES)
    listed = sorted((cov.get("agents") or {}).items(),
                    key=lambda kv: (not kv[1]["covered"], order.index(kv[0]) if kv[0] in order else len(order), kv[0]))
    for agent_id, c in listed:
        a_rows = by_agent.get(agent_id, [])
        observed = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "OBSERVED"]
        # L-A (AEGIS wave3): MODELED has its own column and projection; it is never summed under ESTIMATED.
        estimated = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "ESTIMATED"]
        modeled = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "MODELED"]
        entry = {"agent_id": agent_id, "title": _title(agent_id), "covered": bool(c["covered"]),
                 "why": c["why"], "findings": len(a_rows),
                 "observed_usd_in_window": str(sum(observed, Decimal(0)).quantize(CENT)) if observed else None,
                 "estimated_usd_in_window": str(sum(estimated, Decimal(0)).quantize(CENT)) if estimated else None,
                 "modeled_usd_in_window": str(sum(modeled, Decimal(0)).quantize(CENT)) if modeled else None,
                 "findings_without_figure": sum(1 for r in a_rows if r["evidence_class"] == "UNKNOWN")}
        agents.append(entry)
        if window_days and window_days >= MIN_PROJECTION_WINDOW_DAYS and agent_id not in NO_PROJECTION_AGENTS:
            for ev_class, figures in (("OBSERVED", observed), ("ESTIMATED", estimated), ("MODELED", modeled)):
                if figures:
                    projections.append(_projection(agent_id, ev_class, sum(figures, Decimal(0)), window_days,
                                                   window_basis, window))
    unknown_agents = sorted(set(by_agent) - {a["agent_id"] for a in agents})
    if unknown_agents:
        raise ReportInputError("findings from an agent the coverage note does not list")
    return {
        "report_version": "rr-client-report-1",
        "client_id": client, "shop": cov.get("shop"), "scan_id": scan["scan_id"], "as_of": scan["as_of"],
        "data_source": src, "snapshot_id": scan.get("store_snapshot_id"), "api_version": cov.get("api_version"),
        "window": window, "window_days": window_days, "window_basis": window_basis, "counts": cov.get("counts") or {},
        "payment_counts": cov.get("payments") if isinstance(cov.get("payments"), dict) else None,
        "agents": agents, "findings": rows, "projections": projections,
        "overlapping_entities": sorted(overlap_entities),
        "evidence_counts": {k: sum(1 for r in rows if r["evidence_class"] == k)
                            for k in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")},
        "customer_data": cov.get("customer_data"),
        "ledger": {"scan_events": scan.get("ledger_events_created", 0) + scan.get("ledger_events_already_present", 0),
                   "verified": True},
    }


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
         *_payment_lines(rep.get("payment_counts")), ""]
    if c.get("orders_excluded"):
        L += ["| Left out because | Orders |", "|---|---|"]
        L += [f"| {k.replace('_', ' ')} | {v} |" for k, v in c["orders_excluded"].items()]
        L.append("")
    L += ["## Checks run", "", "| Check | Covered by this store's data | Findings | Observed in window | "
          "Estimated in window | Modeled in window |", "|---|---|---|---|---|---|"]
    for a in rep["agents"]:
        cov = "yes" if a["covered"] else f"NOT COVERED — {_md(a['why'])}"
        obs = _fmt(Decimal(a["observed_usd_in_window"])) if a["observed_usd_in_window"] else "—"
        est = f"est. {_fmt(Decimal(a['estimated_usd_in_window']))}" if a["estimated_usd_in_window"] else "—"
        mod = f"est. {_fmt(Decimal(a['modeled_usd_in_window']))}" if a.get("modeled_usd_in_window") else "—"
        L.append(f"| {a['title']} | {cov} | {a['findings'] if a['covered'] else '—'} | {obs} | {est} | {mod} |")
    L += ["", "A check marked NOT COVERED had no data from this source: it found nothing because it could not look, "
          "not because there is nothing there.", "", "## Findings", ""]
    if not rep["findings"]:
        L += ["No findings in the covered checks for this window.", ""]
    for r in rep["findings"]:
        L += [f"### {_title(r['agent_id'])} — order `{r['entity_id']}`", "",
              f"- **{_amount_text(r)}** · evidence {r['evidence_class']}"
              + (f" · labels {r['classification']}/{r['confidence']}" if r["classification"] else "")
              + (" · quotable" if r["quotable"] else ""),
              f"- {_md(r['cause'])}",
              f"- How: {_md(r['methodology'])}"]
        if r["also_claimed_by_another_agent"]:
            L.append("- Also flagged by another check: do not add the two figures together.")
        L.append("")
    if rep["projections"]:
        L += ["## Projections (ESTIMATED — not findings)", ""]
        for p in rep["projections"]:
            L += [f"- {_title(p['agent_id'])}: **est. {_fmt(Decimal(p['amount_usd']))} a "
                  f"year** ({p['basis']}). Assumes {p['assumption']}. Confidence: {p['confidence']}.", ""]
    L += ["## Your customers' data", "",
          f"- {rep['customer_data']}. Orders are identified by their Shopify order ID only.",
          "- The read was read-only: the connection had no write access, and we refuse any credential that has it.", "",
          "## Evidence", "",
          f"- Scan recorded on ZBM's tamper-evident ledger ({rep['ledger']['scan_events']} events; chain verified), "
          f"tied to the store read by snapshot `{rep['snapshot_id']}`.",
          ""]
    return "\n".join(L)


def _payment_lines(pc: dict | None) -> list[str]:
    """What the failed-payment check read (only when the snapshot carried payment records). Numbers only."""
    if not pc:
        return []

    def n(v: object) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    by_status = pc.get("by_status") if isinstance(pc.get("by_status"), dict) else {}
    parts = ", ".join(f"{n(v)} {str(k).replace('_', ' ')}" for k, v in sorted(by_status.items()) if n(v))
    line = (f"- The failed-payment check read {n(pc.get('orders_checked'))} orders whose payment had not completed"
            f"{' (' + _md(parts) + ')' if parts else ''}.")
    if n(pc.get("without_exact_amount")):
        line += f" {n(pc.get('without_exact_amount'))} of them have no exact amount and get no dollar figure."
    lines = [line]
    # AEGIS r3 (Andre's ruling, Dec 9 2026): attempts a paid order of the same items was matched to are not reported
    # when that paid order is inside the check's grouping window; how many, and that some may be other customers'
    # orders, is disclosed, never silent (p9 B1/B2: three such authorizations, $360, vanished without a word).
    matched = pc.get("matched_to_paid") if isinstance(pc.get("matched_to_paid"), dict) else {}
    matched = {str(k): n(v) for k, v in sorted(matched.items()) if n(v)}
    if matched and pc.get("customer_compared") is True:
        # Lane I customer matching on (Andre's approval, Dec 9 2026): a paid order completes only the same customer's
        # attempt when the store names a customer on both; with no customer on one side it is matched as before.
        parts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in matched.items())
        unknown = pc.get("matched_without_customer") if isinstance(pc.get("matched_without_customer"), dict) else {}
        unknown = {str(k): n(v) for k, v in sorted(unknown.items()) if n(v)}
        u_all, u_auths = sum(unknown.values()), unknown.get("authorized", 0)
        lines.append(f"- {sum(matched.values())} of these orders ({_md(parts)}) had a later paid order of the same "
                     f"items matched to them (up to {MATCHED_TO_PAID_MAX_DAYS} days later). The check treats one whose "
                     "paid order falls inside its grouping window (7 days by default; it follows the authorization "
                     "age limit) as completed and does not report it. The customer's id is compared: a paid order "
                     "completes only the same customer's attempt when the store names a customer on both orders. "
                     f"{u_all} of these matches had no customer on one side (for example a guest checkout), so their "
                     "paid order may be another customer's purchase"
                     + (f": up to {u_auths} uncaptured authorization{'s' if u_auths != 1 else ''} among them may "
                        "still be capturable." if u_auths else "."))
    elif matched:
        parts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in matched.items())
        auths = matched.get("authorized", 0)
        lines.append(f"- {sum(matched.values())} of these orders ({_md(parts)}) had a later paid order of the same "
                     f"items matched to them (up to {MATCHED_TO_PAID_MAX_DAYS} days later). The check treats one whose "
                     "paid order falls inside its grouping window (7 days by default; it follows the authorization "
                     "age limit) as completed and does not report it. "
                     + ("Customer ids were not compared (customer matching NOT COVERED, below)"
                        if pc.get("customer_matching_not_covered") else "No customer is read")
                     + ", so a paid order may be another customer's purchase"
                     + (f": up to {auths} uncaptured authorization{'s' if auths != 1 else ''} among them may still "
                        "be capturable." if auths else "."))
    # p16 (Andre's ruling for Lane I): cancelled orders still marked paid count as orders in which money moved.
    if n(pc.get("cancelled_still_paid")):
        k = n(pc.get("cancelled_still_paid"))
        lines.append(f"- {k} cancelled order{'s' if k != 1 else ''} that Shopify still marks paid (not refunded) "
                     "counted as orders in which money moved: an authorization sharing an item with one inside the "
                     "grouping window gets an estimated figure, never an observed one. They complete no attempt.")
    # Lane I customer matching on, but Shopify refused the customer field (store_connector.shopify_client): said, with
    # the reason (a fixed code of ours; anything else gets the generic sentence). Absent with the switch off.
    refused = pc.get("customer_matching_not_covered")
    if isinstance(refused, str) and refused:
        why = CUSTOMER_MATCHING_REFUSED_REASONS.get(refused, "Shopify refused the customer field")
        lines.append(f"- Customer matching NOT COVERED: {why}, so no customer was compared in this read; paid orders "
                     "were matched to attempts as with customer matching off.")
    # AEGIS r2 item 2: an unpaid order the check could not read is disclosed, never silently dropped.
    left_out = pc.get("left_out") if isinstance(pc.get("left_out"), dict) else {}
    unread = {k: n(left_out.get(k)) for k in UNREAD_PAYMENT_REASONS if n(left_out.get(k))}
    if unread:
        why = ", ".join(f"{v} {UNREAD_PAYMENT_REASONS[k]}" for k, v in unread.items())
        lines.append(f"- NOT COVERED: {sum(unread.values())} orders whose payment had not completed were excluded "
                     f"({why}); any failed payment among them is not in the findings.")
    return lines


def report_from_file(path: str) -> tuple[dict, str]:
    with open(path, "rb") as f:
        scan = json.loads(f.read())
    rep = build_report(scan)
    return rep, render_markdown(rep)
