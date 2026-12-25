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

from pydantic import ValidationError

from zbm_schema.account import NAMES_FIELD, QUESTIONS, Account, NotListed
from zbm_schema.limits import ID_PATTERN
from zbm_schema.catalog import CATALOG_GAP_SPECS, CatalogCountsError, catalog_gaps
from zbm_schema.payments import MAX_INTENT_WINDOW_DAYS
from zbm_schema.money import WIRE_PATTERN, money_context, sum_money
from zbm_schema.money_moved import PAID_WITH_STORED_VALUE, no_figure_reason, state_word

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
# Checks fed by the store's catalog, not its orders (docs/rr/broken-store-flows.md). Kept apart from AGENT_TITLES,
# which lists the order-data checks: a catalog check appears in a report only when the snapshot carried a catalog
# (its coverage note lists it); it is never shown as NOT COVERED on a store whose catalog was not read, because it
# did not run there at all.
CATALOG_AGENT_TITLES = {
    "broken-store-flows-v1": "Broken store flows",
}
# What a finding's entity is, for the heading of each finding (``order`` for every order-data check).
ENTITY_LABELS = {"order": "order", "subscription": "subscription", "contract_term": "contract term",
                 "platform": "platform", "product": "product", "product_variant": "product variant",
                 "menu_item": "navigation link", "sku": "SKU",
                 "discount_code": "discount code"}
# Checks fed by the refund records a snapshot carries only when the refund-check switch is on
# (docs/rr/refund-anomalies.md). Kept apart from AGENT_TITLES (the checks every store snapshot lists): this check
# appears in a report only when the coverage note lists it.
REFUND_AGENT_TITLES = {
    "refund-anomalies-v1": "Refund anomalies",
}
# What a finding's entity is called in its heading. Orders keep the heading every report has always had.
ENTITY_NOUNS = {"order": "order", "sku": "SKU", "discount_code": "discount code"}
# Checks fed by the discount-code use records a snapshot carries only when the coupon-check switch is on
# (docs/rr/coupon-leaks.md). Kept apart from AGENT_TITLES (the checks every store snapshot lists): this check appears
# in a report only when the coverage note lists it.
COUPON_AGENT_TITLES = {
    "coupon-leaks-v1": "Discount codes used far above their usual rate",
}
# Checks whose figures are never projected to a year. Refund anomalies: an outlier rate in one window is not a
# rate the store keeps, and the projection's stated assumption (same codes, same stacking) does not describe it.
# Coupon leaks: a usage surge is an event in the window, not a rate over it, so "x 365 / window days" would
# invent revenue. (Revenue anomalies carry no figure, so nothing of them is ever projected.)
NO_PROJECTION_AGENTS = frozenset({"refund-anomalies-v1", "coupon-leaks-v1", "shipping-fee-leaks-v1",
                                  "failed-payments-v1"})
# What a finding's entity is called in the report, by entity type; anything not listed is an order.
# Integration: Lane L's words apply to Lane L's own findings (coupon-leaks-v1); Lane J's refund findings on a
# discount code keep Lane J's heading ("discount code", ENTITY_LABELS), so each lane's report text is its own.
ENTITY_WORDS = {"discount_code": "code"}
# Checks fed by the per-order revenue records a snapshot carries only when the revenue-anomaly switch is on
# (docs/rr/revenue-anomalies.md). Kept apart from AGENT_TITLES (the checks every store snapshot lists): this check
# appears in a report only when the coverage note lists it. Its findings carry no dollar figure, so nothing of it is
# ever projected.
REVENUE_AGENT_TITLES = {
    "revenue-anomalies-v1": "Revenue and order-volume anomalies",
}
# Lane N (docs/rr/shipping-and-fee-leaks.md): fed by the shipping-fee records a snapshot carries only when the
# shipping-fee switch is on. Kept apart from AGENT_TITLES (the checks every store snapshot lists): it appears in a
# report only when the coverage note lists it.
SHIPPING_FEE_AGENT_TITLES = {
    "shipping-fee-leaks-v1": "Shipping and currency-conversion leaks",
}
# Never projected to a year (NO_PROJECTION_AGENTS above). Shipping-fee leaks: they rest on the client's own floors,
# threshold and reference rates, which may change; a window's figures are not a rate the store keeps.
# Checks fed by the payment-state records a snapshot carries only when the payment-check switch is on
# (docs/rr/failed-payments.md). Kept apart from AGENT_TITLES (the checks every store snapshot lists): this check
# appears in a report only when the coverage note lists it.
PAYMENT_AGENT_TITLES = {
    "failed-payments-v1": "Failed and unpaid payments",
}
# Never projected to a year (NO_PROJECTION_AGENTS above). Failed payments: an uncaptured authorization is a state at the store read, not
# a rate over the window, so "x 365 / window days" would invent revenue.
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
    """The scan cannot be reported; ``code`` names the reason where a caller may need to tell it apart."""

    def __init__(self, message: str, code: str = "REPORT_INPUT_INVALID") -> None:
        super().__init__(message)
        self.code = code


def _title(agent_id: str) -> str:
    """The client-facing name of a check."""
    return (AGENT_TITLES.get(agent_id) or CATALOG_AGENT_TITLES.get(agent_id)
            or REFUND_AGENT_TITLES.get(agent_id) or COUPON_AGENT_TITLES.get(agent_id)
            or REVENUE_AGENT_TITLES.get(agent_id) or SHIPPING_FEE_AGENT_TITLES.get(agent_id)
            or PAYMENT_AGENT_TITLES.get(agent_id, agent_id))


def _entity_text(r: dict) -> str:
    """What a finding is about: an order, or, for the revenue-anomaly check, store days from its period label."""
    if r["agent_id"] in REVENUE_AGENT_TITLES:
        return f"store days from {_md(str(r.get('period_label')))} (`{r['entity_id']}`)"
    return f"order `{r['entity_id']}`"


def _entity_type(f: dict) -> str:
    """What a finding is about: absent or null means an order (main's findings). The one place that decides it; any
    other value that is not a known type is refused, a falsy one too."""
    value = f.get("entity_type")
    if value is None:
        return "order"
    if not isinstance(value, str) or value not in ENTITY_LABELS:
        raise ReportInputError("a finding names an unknown entity type", "REPORT_ENTITY_TYPE_INVALID")
    return value


def _entity_fields(f: dict) -> dict:
    """Extra report-row keys for a finding whose entity is not an order: its entity type and period. Integration-7:
    Lane L's rule (C4) applied to every lane's non-order entity (Lane L's discount code, Lane J's SKU / discount code,
    Lane A's product / variant / link, Lane M's store days), so each lane's Markdown still reads its own keys. Order
    findings keep exactly main's keys."""
    entity_type = _entity_type(f)
    return {} if entity_type == "order" else {"entity_type": entity_type, "period_label": f.get("period_label")}


# The connector writes a lane's counts only when that lane's switch is on; the report's key follows it. With every
# switch off the report JSON is byte-for-byte main's.
LANE_COUNTS = {"catalog": "catalog_counts", "refunds": "refund_counts", "revenue": "revenue_counts",
               "shipping_fee": "shipping_fee_counts", "payments": "payment_counts"}


def _money(s: object) -> Decimal:
    """A money figure from the scan: the canonical wire form ("12.30", ADR 0003) and nothing else. A scan is
    orchestrator-go output, which only ever carries that form; anything else is refused, never re-read."""
    if type(s) is not str or len(s) > 18 or not WIRE_PATTERN.fullmatch(s):
        raise ReportInputError("a money figure is not a canonical two-decimal amount")
    return Decimal(s)


def _fmt(d: Decimal) -> str:
    with money_context():
        return f"${d.quantize(CENT, ROUND_HALF_UP):,.2f}"


def _sum(figures: list) -> Decimal:
    """Exact sum of cent figures (integer cents), refused past the money bound (< 10^15 dollars)."""
    try:
        return sum_money(figures)
    except ValueError:
        raise ReportInputError("a sum of money figures is outside the money bound") from None


def _annualized(total: Decimal, window_days: int) -> str:
    """total x 365 / window_days, one half-up rounding to the cent, under the explicit money context."""
    with money_context():
        return str((total * Decimal(365) / Decimal(window_days)).quantize(CENT, ROUND_HALF_UP))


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


# Falcon sweep C6-01 (class C6, cross-lane drift): the store's coverage note says which checks the store's DATA feeds;
# only the scan's ``agents_run`` says which checks the orchestrator actually RAN. A check the note marks covered but the
# scan never ran found nothing because it never looked: it is shown NOT COVERED, never "yes | 0".
# The shared registry contract is an open item.
NOT_RUN_WHY = "this scan did not run this check, so it could not find anything"


def _agents_run(scan: dict) -> frozenset:
    """The checks the scan ran. Required on every scan (Andre, Dec 11 2026, Q-SF1-1): without it no check is ever
    reported covered from the coverage note alone. orchestrator-go always sends it (ScanResult.AgentsRun)."""
    ran = scan.get("agents_run")
    if not isinstance(ran, list) or not all(isinstance(a, str) for a in ran):
        raise ReportInputError("the scan does not say which checks it ran (agents_run must be a list of check ids)")
    return frozenset(ran)


def _ran_or_not(agent_id: str, c: dict, ran: frozenset) -> dict:
    if agent_id in ran or not c["covered"]:
        return c
    return {**c, "covered": False, "why": NOT_RUN_WHY}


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
            "amount_usd": _annualized(total, window_days),
            "basis": basis, "assumption": assumption}


RECHECK_STATUSES = ("fixed", "not_fixed", "recurred", "inconclusive")
RECHECK_CLASSES = ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")
RECHECK_STATUS_TEXT = {
    "fixed": "fixed — the leak was not found again on the later snapshot",
    "not_fixed": "not fixed — the leak is still there on the later snapshot",
    "recurred": "recurred — the leak came back after an earlier re-check found it fixed",
    "inconclusive": "inconclusive — the later snapshot cannot show whether the leak is gone",
}


def _recheck_figure(entry: object, ev_class: str) -> dict:
    """One evidence class of a re-check's ``recovered`` (rr_recheck): a figure in whole cents, or none with a
    reason. UNKNOWN never carries a figure."""
    if not isinstance(entry, dict) or entry.get("evidence_class") != ev_class:
        raise ReportInputError("a re-check's recovered entry is missing or mislabelled")
    fig = entry.get("figure")
    out = {"evidence_class": ev_class, "reason": str(entry.get("reason") or ""), "figure": None,
           "classes_without_figure": [str(c) for c in entry.get("classes") or []] if ev_class == "UNKNOWN" else []}
    if fig is None:
        return out
    if ev_class == "UNKNOWN" or not isinstance(fig, dict):
        raise ReportInputError("an UNKNOWN re-check entry carries a figure")
    texts = (fig.get("low_usd"), fig.get("high_usd"))
    if not all(isinstance(t, str) and re.fullmatch(r"[0-9]{1,15}\.[0-9]{2}", t) for t in texts):
        raise ReportInputError("a re-check figure is not dollars in whole cents")
    low, high = Decimal(texts[0]), Decimal(texts[1])
    if high < low:
        raise ReportInputError("a re-check figure is not a range of non-negative dollars")
    out["figure"] = {"low_usd": str(low.quantize(CENT)), "high_usd": str(high.quantize(CENT)),
                     "unit": str(fig.get("unit") or "")}
    return out


# The exact keys a re-check result (rr_recheck.evaluate, plus a replay's ``supersession``) may carry, at every depth.
# Anything else is refused, whatever its name or case: a total, or any figure rr_recheck does not write, never reaches
# a client report (AEGIS rt-inquisitor A13). A leaf (``LEAF``) holds a scalar or a list of scalars, never a mapping.
LEAF = None
_FIGURE_KEYS = {"low_usd": LEAF, "high_usd": LEAF, "unit": LEAF}
_SOURCE_KEYS = {"agent_id": LEAF, "method": LEAF, "sources": LEAF, "benchmark_table_sha256": LEAF,
                "wide_range": LEAF, "unit_id": LEAF, "control": LEAF}
_CLASS_ENTRY_KEYS = {"evidence_class": LEAF, "figure": _FIGURE_KEYS, "reason": LEAF, "classes": LEAF,
                     "unit_id": LEAF, "source": _SOURCE_KEYS, "assumptions": [{"id": LEAF, "text": LEAF}]}
RECHECK_RESULT_KEYS: dict = {
    "recheck_id": LEAF, "agent_id": LEAF, "client_id": LEAF, "finding_id": LEAF, "fix_id": LEAF, "snapshot_id": LEAF,
    "detector_id": LEAF, "leak_category": LEAF, "status": LEAF, "reason": LEAF, "recurred_after_snapshot_id": LEAF,
    "note": LEAF, "request_sha256": LEAF, "external_calls": LEAF,
    "fix": {"mode": LEAF, "applied_by_human": LEAF, "applied_by": LEAF, "applied_at": LEAF, "plan_sha256": LEAF},
    "snapshot": {"taken_at": LEAF, "orders": LEAF, "sha256": LEAF},
    "redetection": {"method": LEAF, "detector_calls": LEAF, "evidence_count": LEAF, "evidence": LEAF},
    "recovered": {c: _CLASS_ENTRY_KEYS for c in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")},
    "supersession": {"event_id": LEAF, "version": LEAF, "original_event_id": LEAF, "rule": LEAF},
}


def _only_known_keys(value: object, spec: object, where: str) -> None:
    """Refuse a re-check result holding any key ``spec`` does not name, at any depth (an allowlist, not a denylist)."""
    if spec is LEAF:
        items = value if isinstance(value, list) else [value]
        if not all(v is None or isinstance(v, (str, int, float, bool)) for v in items):
            raise ReportInputError(f"a re-check result holds an unexpected structure at {where or 'its top'}")
        return
    if isinstance(spec, list):
        if not isinstance(value, list):
            raise ReportInputError(f"a re-check result holds an unexpected structure at {where}")
        for v in value:
            _only_known_keys(v, spec[0], where + "[]")
        return
    if value is None and where:
        return                      # an absent optional block (a class entry's figure, say)
    if not isinstance(value, dict):
        raise ReportInputError(f"a re-check result holds an unexpected structure at {where or 'its top'}")
    unknown = sorted(str(k) for k in value if k not in spec)
    if unknown:
        if any("total" in k.lower() for k in unknown):
            raise ReportInputError("a re-check result carries a total; figures of different classes are never added")
        raise ReportInputError(f"a re-check result carries a field the re-check never writes ({where or 'top'})")
    for k, v in value.items():
        _only_known_keys(v, spec[k], f"{where}.{k}" if where else k)


def build_rechecks(results: list, client_id: str) -> list[dict]:
    """Rows for the re-check section from ``POST /revenue-recovery/recheck`` results (rr_recheck.evaluate). One row
    per re-check, its recovered dollars per evidence class, never added together (there is no total field, and a
    result that carries one is refused)."""
    if not isinstance(results, list):
        raise ReportInputError("re-checks must be a list of re-check results")
    rows = []
    for r in results:
        if not isinstance(r, dict) or r.get("client_id") != client_id:
            raise ReportInputError("a re-check belongs to another client")
        if r.get("status") not in RECHECK_STATUSES:
            raise ReportInputError("a re-check has an unknown status")
        _only_known_keys(r, RECHECK_RESULT_KEYS, "")
        fix = r.get("fix") or {}
        if fix.get("mode") != "dry_run" or fix.get("applied_by_human") is not True:
            raise ReportInputError("a re-check is not of a dry-run fix a person applied")
        recovered = r.get("recovered") or {}
        rows.append({"recheck_id": str(r.get("recheck_id")), "finding_id": str(r.get("finding_id")),
                     "agent_id": str(r.get("detector_id")), "status": r["status"], "reason": str(r.get("reason")),
                     "snapshot_id": str(r.get("snapshot_id")),
                     "snapshot_taken_at": str((r.get("snapshot") or {}).get("taken_at")),
                     "recurred_after_snapshot_id": r.get("recurred_after_snapshot_id"),
                     "fix_id": str(r.get("fix_id")), "applied_by": str(fix.get("applied_by")),
                     "applied_at": str(fix.get("applied_at")),
                     "recovered": [_recheck_figure(recovered.get(c), c) for c in RECHECK_CLASSES]})
    return rows


def build_report(scan: dict, rechecks: list | None = None) -> dict:
    """The client report for one scan; with ``rechecks`` (re-check results for this client), a re-check section."""
    rep = _build_scan_report(scan)
    if rechecks is not None:
        rep["rechecks"] = build_rechecks(rechecks, rep["client_id"])
    return rep


def _build_scan_report(scan: dict) -> dict:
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
        if f.get("agent_id") in REVENUE_AGENT_TITLES and (rv is not None or ev != "UNKNOWN"):
            # gremlin report_figure: an anomaly is never a measured loss (docs/rr/revenue-anomalies.md); a figure on
            # one is refused here too, so it can never be shown, summed or projected
            raise ReportInputError("a revenue-anomaly finding carries a dollar figure; it never has one")
        amount = _money(rv["amount_usd"]) if rv else None
        row = {"finding_id": f["finding_id"], "agent_id": f["agent_id"], "entity_id": f["entity_id"],
               **_entity_fields(f),
               "evidence_class": ev, "amount_usd": str(amount) if amount is not None else None,
               "classification": rv["classification"] if rv else None,
               "confidence": rv["confidence"] if rv else None, "cause": f["cause_description"],
               "methodology": f["methodology"], "quotable": ev == "OBSERVED" and amount is not None,
               "also_claimed_by_another_agent": f["entity_id"] in overlap_entities}
        rows.append(row)
        by_agent[f["agent_id"]].append(row)

    window = cov.get("window") or {}
    taken = _dt(cov.get("taken_at"))
    beyond = _not_listed(scan)
    window_days, window_basis = _window_days(window, taken)

    agents = []
    projections = []
    order = (list(AGENT_TITLES) + list(CATALOG_AGENT_TITLES) + list(REFUND_AGENT_TITLES)
             + list(COUPON_AGENT_TITLES) + list(REVENUE_AGENT_TITLES) + list(SHIPPING_FEE_AGENT_TITLES)
             + list(PAYMENT_AGENT_TITLES))
    ran = _agents_run(scan)
    listed = sorted(((agent_id, _ran_or_not(agent_id, c, ran)) for agent_id, c in _coverage_agents(cov).items()),
                    key=lambda kv: (not kv[1]["covered"], order.index(kv[0]) if kv[0] in order else len(order), kv[0]))
    for agent_id, c in listed:
        a_rows = by_agent.get(agent_id, [])
        observed = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "OBSERVED"]
        # L-A (AEGIS wave3): MODELED has its own column and projection; it is never summed under ESTIMATED.
        estimated = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "ESTIMATED"]
        more = beyond.get(agent_id)
        if more is not None and more.estimated_usd is not None:
            estimated.append(more.estimated_usd)
        modeled = [Decimal(r["amount_usd"]) for r in a_rows if r["evidence_class"] == "MODELED"]
        entry = {"agent_id": agent_id, "title": _title(agent_id), "covered": c["covered"],
                 "why": c["why"], "findings": len(a_rows),
                 "observed_usd_in_window": str(_sum(observed)) if observed else None,
                 "estimated_usd_in_window": str(_sum(estimated)) if estimated else None,
                 "modeled_usd_in_window": str(_sum(modeled)) if modeled else None,
                 "findings_without_figure": sum(1 for r in a_rows if r["evidence_class"] == "UNKNOWN"),
                 **({"not_listed": more.found} if more is not None else {})}
        agents.append(entry)
        if window_days and window_days >= MIN_PROJECTION_WINDOW_DAYS and agent_id not in NO_PROJECTION_AGENTS:
            for ev_class, figures in (("OBSERVED", observed), ("ESTIMATED", estimated), ("MODELED", modeled)):
                if figures:
                    projections.append(_projection(agent_id, ev_class, _sum(figures), window_days,
                                                   window_basis, window))
    _check_catalog_counts(cov)
    unknown_agents = sorted(set(by_agent) - {a["agent_id"] for a in agents})
    if unknown_agents:
        raise ReportInputError("findings from an agent the coverage note does not list")
    return {
        "report_version": "rr-client-report-1",
        "client_id": client, "shop": cov.get("shop"), "scan_id": scan["scan_id"], "as_of": scan["as_of"],
        "data_source": src, "snapshot_id": scan.get("store_snapshot_id"), "api_version": cov.get("api_version"),
        "window": window, "window_days": window_days, "window_basis": window_basis, "counts": cov.get("counts") or {},
        **{key: cov[lane] for lane, key in LANE_COUNTS.items() if isinstance(cov.get(lane), dict)},
        **({"orders_without_figure": _without_figure(cov)} if "orders_without_figure" in cov else {}),
        "agents": agents, "findings": rows, "projections": projections,
        "overlapping_entities": sorted(overlap_entities),
        "evidence_counts": {k: sum(1 for r in rows if r["evidence_class"] == k)
                            for k in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")},
        "customer_data": cov.get("customer_data"),
        "ledger": {"scan_events": scan.get("ledger_events_created", 0) + scan.get("ledger_events_already_present", 0),
                   "verified": True},
    }


# The first client audit (PLAN piece 1, Dec 24 2026): which checks it shows, and the one it shows as a count only.
FIRST_REPORT_AGENTS = ("discount-misuse-v1", "broken-store-flows-v1", "failed-payments-v1")
FLOW_QUESTIONS = {"bsf_dead_menu_link": "dead_links", "bsf_empty_collection": "empty_collections",
                  "bsf_unbuyable_product": "unbuyable_products", "bsf_zero_price_variant": "free_items"}
COUNT_ONLY_AGENTS = frozenset({"failed-payments-v1"})
NOT_IN_FIRST_REPORT_WHY = "not part of this first audit"
COUNT_ONLY_CAUSE = ("The payment for this order was not complete when the store was read. No dollar figure is given: "
                    "money that never moved is not counted as a loss.")
COUNT_ONLY_METHODOLOGY = ("The payment status the store recorded for the order, its age, and whether a later paid "
                          "order of the same items was found. Counted, not priced.")


def first_report(scan: dict) -> dict:
    """``build_report`` held to the first audit's scope, in the same shape, so every renderer can use it.

    Only FIRST_REPORT_AGENTS are shown; any other check is listed as not covered and its findings and counts are left
    out. A failed payment keeps its row and has no figure anywhere, its text included: an authorized amount never
    captured is money that has not moved. No projection: a year's figure is more than moved in the window. "Also
    claimed" looks only at the findings that are shown."""
    rep = build_report(scan)
    shown = set(FIRST_REPORT_AGENTS)
    rows = [dict(r) for r in rep["findings"] if r["agent_id"] in shown]
    claims = defaultdict(set)
    for r in rows:
        claims[(r.get("entity_type", "order"), r["entity_id"])].add(r["agent_id"])
    for r in rows:
        r["also_claimed_by_another_agent"] = len(claims[(r.get("entity_type", "order"), r["entity_id"])]) > 1
        if r["agent_id"] in COUNT_ONLY_AGENTS and (r["amount_usd"] is not None or "$" in r["cause"] + r["methodology"]):
            # a scan kept from before the check itself stopped giving the amount
            r.update(evidence_class="UNKNOWN", amount_usd=None, classification=None, confidence=None, quotable=False,
                     cause=COUNT_ONLY_CAUSE, methodology=COUNT_ONLY_METHODOLOGY)
    no_figures = {"observed_usd_in_window": None, "estimated_usd_in_window": None, "modeled_usd_in_window": None}
    agents = []
    for a in rep["agents"]:
        if a["agent_id"] not in shown:
            a = {**a, **no_figures, "covered": False, "findings": 0, "findings_without_figure": 0,
                 "why": NOT_IN_FIRST_REPORT_WHY if a["covered"] or a["findings"] else a["why"]}
        elif a["agent_id"] in COUNT_ONLY_AGENTS:
            a = {**a, **no_figures, "findings_without_figure": a["findings"]}
        agents.append(a)
    left_out = {LANE_COUNTS[lane] for lane in ("refunds", "revenue", "shipping_fee")}
    out = {k: v for k, v in rep.items() if k not in left_out}
    out.update(report_version="rr-first-report-1", findings=rows, projections=[],
               agents=sorted(agents, key=lambda a: not a["covered"]),
               overlapping_entities=sorted({r["entity_id"] for r in rows if r["also_claimed_by_another_agent"]}),
               evidence_counts={k: sum(1 for r in rows if r["evidence_class"] == k) for k in rep["evidence_counts"]})
    return out


def scan_accounts(scan: dict) -> dict[str, Account]:
    """{question: its account} of one scan result (docs/rr/contracts/check-account.md), or ReportInputError: a result
    from before the accounts existed, an account nobody closed, a check that ran and gave none, one that did not run and
    gave some, or a number of findings that is not the number in the result. The client's page is made from these."""
    raw, ran = scan.get("accounts"), set(scan.get("agents_run") or [])
    if not isinstance(raw, list) or not raw:
        raise ReportInputError("the scan has no accounts of what its checks judged: scan the store again")
    try:
        given = [Account.model_validate_json(json.dumps(a)) for a in raw]
    except ValidationError:
        raise ReportInputError("an account of a check is not readable, or nobody closed it") from None
    out = {a.question: a for a in given}
    if len(out) != len(given):
        raise ReportInputError("a check's account is there twice")
    for question, spec in QUESTIONS.items():
        if (spec.check in ran) != (question in out):
            raise ReportInputError("the accounts are not those of the checks that ran")
        if question in out and out[question].listed != sum(
                _question_of(f) == question for f in scan.get("findings") or []):
            raise ReportInputError("a check's account does not fit its findings")
    return {q: out[q] for q in QUESTIONS if q in out}               # one order, whatever the result's


_ORDER_ID = re.compile(ID_PATTERN)


def _not_listed(scan: dict) -> dict[str, NotListed]:
    """{check: what a large read found and does not list}: part of every total (zbm_schema/account.py)."""
    raw = scan.get("accounts")
    cut = [a for a in raw if isinstance(a, dict) and a.get("not_listed")] if isinstance(raw, list) else []
    try:
        given = [Account.model_validate_json(json.dumps(a)) for a in cut]
    except ValidationError:
        raise ReportInputError("an account of a check is not readable, or nobody closed it") from None
    return {QUESTIONS[a.question].check: a.not_listed for a in given}


def paid_later(scan: dict, accounts: dict[str, Account]) -> list[str]:
    """Every unpaid order with a later paid one, by id: those its check named, and those the reader left out itself."""
    here = [i for a in accounts.values() for i in a.paid_later]
    there = (scan.get("store_coverage") or {}).get(NAMES_FIELD, [])
    want = sum(a.named_elsewhere for a in accounts.values())
    if not isinstance(there, list) or not all(isinstance(i, str) and _ORDER_ID.fullmatch(i) for i in there) or \
            len(there) != want or len({*here, *there}) != len(here) + want:
        raise ReportInputError("the orders with a later paid order are not all named")
    return sorted(here + there, key=lambda i: (len(i), i))


def _question_of(f: dict) -> str | None:
    if f["agent_id"] == "broken-store-flows-v1":
        return FLOW_QUESTIONS.get(str(f.get("methodology_id")))
    return next((q for q, spec in QUESTIONS.items() if spec.check == f["agent_id"]), None)


def completeness(accounts: dict[str, Account]) -> str:
    """``yes``: every question of the audit was judged on enough of the store. ``no``: none was judged on anything.
    ``partly``: everything between."""
    if len(accounts) == len(QUESTIONS) and all(a.enough for a in accounts.values()):
        return "yes"
    return "partly" if any(a.looked_at for a in accounts.values()) else "no"


def _without_figure(cov: dict) -> dict[str, int]:
    """The coverage note's count of orders that get no figure in any check. A word that is not a plain one, a state
    that may have a figure, or a number that is none refuses the report: the count explains figures that are missing, so it is never dropped."""
    counts = cov["orders_without_figure"]
    if not isinstance(counts, dict) or not counts or not all(
            k == state_word(k) and no_figure_reason(k, refund_bounded=True) is not None and type(v) is int and v > 0
            for k, v in counts.items()):
        raise ReportInputError("the count of orders without a figure is not readable")
    return dict(sorted(counts.items()))


STATE_WORDS = {"authorized": "approved but not taken", "pending": "waiting for payment", "partially_paid": "partly paid",
               "expired": "with an approval that ran out", "voided": "with a cancelled approval",
               "payment_method_not_read": "paid, we do not know how"}


def without_figure_lines(rep: dict) -> list[str]:
    """How many orders get no dollar figure in any check, and why. The same sentences in every form of the report."""
    counts = dict(rep.get("orders_without_figure") or {})
    stored = counts.pop(PAID_WITH_STORED_VALUE, 0)
    lines = [] if not stored else [
        f"{stored:,} order{' was' if stored == 1 else 's were'} paid with a gift card or store credit, in full or in "
        f"part. We counted and checked {'it' if stored == 1 else 'them'} like the others, but give no dollar figure for "
        f"{'it' if stored == 1 else 'them'}, because we cannot tell how much of the price was money."]
    if not counts:
        return lines
    n = sum(counts.values())
    why = "; ".join(f"{v:,} {STATE_WORDS.get(k, k.replace('_', ' '))} ({no_figure_reason(k, refund_bounded=True)})" for k, v in counts.items())
    return [*lines, f"{n:,} order{' gets' if n == 1 else 's get'} no dollar figure in any check, because a figure is never "
            f"more than the money that moved: {why}."]


def _check_catalog_counts(cov: dict) -> None:
    """Fail closed on catalog counts whose gaps cannot be stated (AEGIS Gremlin 4c9d75a R7).

    Round 2 refused a gap VALUE of the wrong kind; the CONTAINER is held to the same rule: when a catalog check is in
    the coverage note, or a ``catalog`` key is present at all, the counts must be an object carrying every gap
    counter the connector emits (``CATALOG_GAP_SPECS``). A list, null, ``{}``, a missing ``catalog`` or a missing
    counter would otherwise read as "no gap" and the check would render "yes" with no "Not checked" line."""
    catalog_listed = any(agent_id in CATALOG_AGENT_TITLES for agent_id in (cov.get("agents") or {}))
    if not catalog_listed and "catalog" not in cov:
        return
    counts = cov.get("catalog")
    if not isinstance(counts, dict) or not counts:
        raise ReportInputError("catalog counts missing or not an object while a catalog check is reported")
    missing = sorted(set(CATALOG_GAP_SPECS) - set(counts))
    if missing:
        raise ReportInputError(f"catalog counts without the gap counters {missing}")
    try:
        catalog_gaps(counts)      # round 2: a gap value of the wrong kind refuses the report (fail closed)
    except CatalogCountsError:
        raise ReportInputError("catalog counts with a value of the wrong kind") from None


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    """``json`` object hook: a key given twice is refused, never resolved to its last value (R7: a second
    ``products_variants_over_cap`` reset the gap to 0)."""
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise ReportInputError(f"the scan repeats the JSON key {key!r}")
        out[key] = value
    return out


def _amount_text(r: dict) -> str:
    if r["amount_usd"] is None:
        return "no dollar figure"
    a = _fmt(_money(r["amount_usd"]))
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
         *_catalog_lines(rep.get("catalog_counts")), *_refund_lines(rep.get("refund_counts")),
         *_revenue_lines(rep.get("revenue_counts")), *_shipping_fee_lines(rep.get("shipping_fee_counts")),
         *_payment_lines(rep.get("payment_counts")), *(f"- {line}" for line in without_figure_lines(rep)), ""]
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
        shown = a['findings'] if a['covered'] or a['findings'] else '—'     # LA-05: a partial check's findings count
        L.append(f"| {a['title']} | {cov} | {shown} | {obs} | {est} | {mod} |")
    L += ["", "A check marked NOT COVERED had no data from this source: it found nothing because it could not look, "
          "not because there is nothing there.", "", "## Findings", ""]
    for a in rep["agents"]:
        if a.get("not_listed"):
            L += [f"- {a['title']}: {a['not_listed']:,} more were found and are not listed. The totals include them.",
                  ""]
    if not rep["findings"]:
        L += ["No findings in the covered checks for this window.", ""]
    for r in rep["findings"]:
        if r["agent_id"] in REVENUE_AGENT_TITLES:
            heading = _entity_text(r)
        elif r["agent_id"] in COUPON_AGENT_TITLES:
            word = ENTITY_WORDS.get(r.get("entity_type") or "order", "order")
            since = f" (from {r['period_label']})" if word == "code" and r.get("period_label") else ""
            heading = f"{word} `{r['entity_id']}`{since}"
        else:
            heading = f"{ENTITY_LABELS.get(r.get('entity_type') or 'order', 'order')} `{r['entity_id']}`"
        L += [f"### {_title(r['agent_id'])} — {heading}", "",
              f"- **{_amount_text(r)}** · evidence {r['evidence_class']}"
              + (f" · labels {r['classification']}/{r['confidence']}" if r["classification"] else "")
              + (" · quotable" if r["quotable"] else ""),
              f"- {_md(r['cause'])}",
              f"- How: {_md(r['methodology'])}"]
        if r["also_claimed_by_another_agent"]:
            L.append("- Also flagged by another check: do not add the two figures together.")
        L.append("")
    L += _recheck_lines(rep.get("rechecks") or [])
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


def _recheck_figure_text(entry: dict) -> str:
    fig = entry["figure"]
    if fig is None:
        return "no figure"
    rng = f"{_fmt(Decimal(fig['low_usd']))} to {_fmt(Decimal(fig['high_usd']))}"
    text = rng if entry["evidence_class"] == "OBSERVED" else f"est. {rng}"
    return f"{text} ({_md(fig['unit'])})" if fig["unit"] else text


def _recheck_lines(rows: list[dict]) -> list[str]:
    """The re-check section: one block per re-check, each evidence class on its own row, never a total."""
    if not rows:
        return []
    L = ["## Re-checks after fixes", "",
         "Each fix below is a dry-run change plan a person applied by hand in the store's admin; ZBM made no change "
         "to the store. A re-check runs the same check again on a later store snapshot. Recovered dollars are shown "
         "per evidence class and are never added together: there is no total.", ""]
    for r in rows:
        L += [f"### Re-check — {_title(r['agent_id'])} finding `{_md(r['finding_id'])}`", "",
              f"- **{RECHECK_STATUS_TEXT[r['status']]}** (`{_md(r['reason'])}`), on store snapshot "
              f"`{_md(r['snapshot_id'])}` taken {_md(r['snapshot_taken_at'])}.",
              f"- Fix `{_md(r['fix_id'])}`: applied by hand by operator `{_md(r['applied_by'])}` at "
              f"{_md(r['applied_at'])}."]
        if r["recurred_after_snapshot_id"]:
            L.append(f"- The earlier re-check that found it fixed was on snapshot "
                     f"`{_md(str(r['recurred_after_snapshot_id']))}`.")
        L += ["", "| Evidence class | Recovered | Why |", "|---|---|---|"]
        for e in r["recovered"]:
            why = _md(e["reason"])
            if e["classes_without_figure"]:
                why += f" (no figure from: {_md(', '.join(e['classes_without_figure']))})"
            L.append(f"| {e['evidence_class']} | {_recheck_figure_text(e)} | {why} |")
        L.append("")
    return L


def _catalog_lines(cc: dict | None) -> list[str]:
    """What was read of the catalog (only when the snapshot carried one). Numbers only: no store text.

    The "Not checked" line is built from ``zbm_schema.catalog.catalog_gaps``, the one list of gap counters the
    connector's coverage reason also uses (AEGIS Gremlin ec2abca R1): a counter cannot be counted and not shown."""
    if not cc:
        return []

    def n(key: str) -> int:
        v = cc.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    line = (f"- Catalog read for the store-flow checks: {n('products_read')} products, {n('collections_read')} "
            f"collections, {n('menu_items_read')} navigation links in {n('menus_read')} menus.")
    if n("collections_without_count"):
        line += f" {n('collections_without_count')} collections came back without a product count."
    gaps = catalog_gaps(cc)
    return [line] + ([f"- Not checked: {'; '.join(gaps)}."] if gaps else [])


def _refund_lines(rc: dict | None) -> list[str]:
    """What the refund-anomaly check read (only when the snapshot carried refund records). Numbers only."""
    if not rc:
        return []

    def n(v: object) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    line = (f"- The refund-anomaly check read {n(rc.get('orders_checked'))} orders, "
            f"{n(rc.get('orders_refunded'))} of them with a refund.")
    left = rc.get("left_out") if isinstance(rc.get("left_out"), dict) else {}
    parts = ", ".join(f"{n(v)} {str(k).replace('_', ' ')}" for k, v in sorted(left.items()) if n(v))
    if parts:
        line += f" Left out of it: {_md(parts)}."
    return [line]


def _revenue_lines(rc: dict | None) -> list[str]:
    """What the revenue-anomaly check read (only when the snapshot carried revenue records). Numbers and the time
    zone name only; anything else from the coverage note is not echoed."""
    if not rc:
        return []

    def n(v: object) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    by_status = rc.get("by_status") if isinstance(rc.get("by_status"), dict) else {}
    tz = rc.get("store_timezone") if isinstance(rc.get("store_timezone"), str) else "UTC"
    basis = "registered for the store" if rc.get("timezone_source") == "registration" else "none registered: UTC"
    read = (f"- The revenue-anomaly check read {n(rc.get('orders_recorded'))} orders "
            f"({n(by_status.get('counted'))} counted toward sales), store days in time zone {_md(tz)} ({basis}). ")
    judged = n(rc.get("days_judged"))
    if not judged:
        # LM-2: never "judged" when nothing was; the check's row above says why it is not covered
        return [read + "It judged no store day (see its row under Checks run)."]
    median = rc.get("median_orders_per_day")
    median_text = f", median {_md(median)} counted orders a day" if isinstance(median, str) else ""
    return [read + f"It judged {judged} whole store days{median_text}. Its findings are changes against the store's "
            f"own recent days, not measured losses, and carry no dollar figure."]


def _shipping_fee_lines(sc: dict | None) -> list[str]:
    """What the shipping-fee check read (only when the snapshot carried its records). Numbers only."""
    if not sc:
        return []

    def n(v: object) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    line = (f"- The shipping and currency-conversion check read {n(sc.get('orders_checked'))} orders: "
            f"{n(sc.get('orders_with_shipping'))} with shipping, {n(sc.get('orders_foreign_currency'))} paid in "
            f"another currency.")
    left = sc.get("left_out") if isinstance(sc.get("left_out"), dict) else {}
    parts = ", ".join(f"{n(v)} {str(k).replace('_', ' ')}" for k, v in sorted(left.items()) if n(v))
    if parts:
        line += f" Left out of it: {_md(parts)}."
    nc = sc.get("not_checked") if isinstance(sc.get("not_checked"), dict) else {}
    if n(nc.get("partially_paid_amount_received_not_read")):
        line += (f" Not checked: {n(nc.get('partially_paid_amount_received_not_read'))} partly paid orders "
                 f"(the amount received is not read, so no figure could be held to the money that moved).")
    return [line]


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
    # Order identity (docs/rr/contracts/order-identity.md, Dec 11 2026): an order whose copies in one read disagree
    # gives no figure from either copy; disclosed, never silently dropped.
    conflicted = n(left_out.get("order_copies_conflict"))
    if conflicted:
        lines.append(f"- NOT COVERED: {conflicted} orders came back more than once in this read with copies that "
                     "disagree (paged reads are not a transaction); no figure is taken from either copy, so any "
                     "failed payment among them is not in the findings.")
    return lines


def report_from_file(path: str, rechecks_path: str | None = None, first: bool = False) -> tuple[dict, str]:
    """(report, Markdown) from a scan result file and, optionally, a file holding a JSON list of re-check results.
    ``first``: the first client audit's scope (``first_report``), which has no re-checks. An audit's scan must say what
    its checks judged: without its accounts, or with some that do not fit it, there is no report."""
    if first and rechecks_path is not None:
        raise ReportInputError("the first audit has no re-checks")
    with open(path, "rb") as f:
        scan = json.loads(f.read(), object_pairs_hook=_no_duplicate_keys)
    rechecks = None
    if rechecks_path is not None:
        with open(rechecks_path, "rb") as f:
            rechecks = json.loads(f.read())
    if first or (isinstance(scan, dict) and scan.get("accounts")):
        scan_accounts(scan)
    rep = first_report(scan) if first else build_report(scan, rechecks)
    return rep, render_markdown(rep)


def _coverage_agents(cov: dict) -> dict:
    """The coverage note's checks, each held to the strict-type rule (AEGIS Gremlin 9bef653, rr_report.py:215).

    ``covered`` must be a JSON boolean and ``why`` a string, for every check (order and catalog checks alike): the
    connector only ever emits those types. Anything else is refused (exit 2 at the CLI), never coerced: ``bool()``
    read the STRING "false" (also "no", "0", [false], 1) as covered and rendered "yes" for a check that did not see
    the whole store. A missing or empty ``agents`` stays "no checks listed" (unchanged from main)."""
    agents = cov.get("agents") or {}
    if not isinstance(agents, dict):
        raise ReportInputError("the coverage note's checks are not an object")
    for c in agents.values():
        if not isinstance(c, dict) or not isinstance(c.get("covered"), bool) or not isinstance(c.get("why"), str):
            raise ReportInputError("a check's coverage is not a boolean with a reason")
    return agents
