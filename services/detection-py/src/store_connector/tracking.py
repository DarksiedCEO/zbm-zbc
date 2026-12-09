"""Shopify orders (tracking query) -> tracking records for the tracking/attribution-break check (Lane Q).

docs/rr/tracking-leaks.md. Runs only when detection-py runs with ``RR_STORE_TRACKING_CHECKS_ENABLED=1`` (default off).
Each order read with ``TRACKING_QUERY`` becomes a ``zbm_schema.tracking.TrackingRecord`` holding categories only: the
channel (from ``sourceName``), whether Shopify recorded the visit (``customerJourneySummary``) and, when it did, whether
that visit was direct/unknown or referred. The visit's source text and UTM values are read to classify the visit and
then dropped: nothing a visitor typed or a URL carried is kept.

Test orders and cancelled orders are left out and counted (a test order is not a customer's; a burst of cancelled
orders is often bot or fraud traffic, which carries no visit data and would look like a tracking break).

Shopify-side values this relies on, all unverified: needs a docs check: ``sourceName`` is ``"web"`` for online-store
orders, ``"pos"`` for point of sale and ``"shopify_draft_order"`` for draft orders; a visit Shopify could not
attribute has ``source`` ``"direct"`` or ``"unknown"`` (or empty); ``ready`` is false while Shopify is still building
the journey.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from agents.tracking_leaks import ConflictingRecords, coverage_facts, unique_records  # the check's own rules

from zbm_schema.tracking import AGENT_ID, Channel, Journey, TrackingRecord, VisitSource

from . import shopify_models as m

SOURCE_NAME_CHANNEL = {"web": Channel.WEB, "pos": Channel.POS, "shopify_draft_order": Channel.DRAFT}
DIRECT_SOURCES = frozenset({"direct", "unknown", ""})


def _blank(text: str | None) -> bool:
    return text is None or not text.strip()


def _visit_source(visit: m.CustomerVisitNode) -> VisitSource:
    """Direct/unknown: no source Shopify could name and no UTM source or medium; anything else is referred."""
    utm = visit.utmParameters
    tagged = utm is not None and not (_blank(utm.source) and _blank(utm.medium))
    if not tagged and (visit.source or "").strip().lower() in DIRECT_SOURCES:
        return VisitSource.DIRECT_UNKNOWN
    return VisitSource.REFERRED


def to_record(n: m.TrackingOrderNode) -> TrackingRecord:
    """One order as the tracking check sees it (categories only)."""
    channel = SOURCE_NAME_CHANNEL.get((n.sourceName or "").strip().lower(), Channel.OTHER)
    summary = n.customerJourneySummary
    visit = None
    if summary is None:
        journey = Journey.ABSENT
    elif not summary.ready:
        journey = Journey.NOT_READY
    else:
        visit = summary.lastVisit or summary.firstVisit
        journey = Journey.PRESENT if visit is not None else Journey.ABSENT
    return TrackingRecord(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt, channel=channel,
                          journey=journey, visit_source=_visit_source(visit) if visit is not None else None)


def translate_tracking(nodes: list) -> tuple[list[TrackingRecord], dict]:
    """(records, counts) for every order read; test and cancelled orders are counted, not kept. One record per node:
    whether two nodes are one order is the caller's to check (``check_unique``)."""
    records: list[TrackingRecord] = []
    left_out: Counter = Counter()
    for n in nodes:
        if n.test:
            left_out["test"] += 1
        elif n.cancelledAt is not None:
            left_out["cancelled"] += 1
        else:
            records.append(to_record(n))
    counts = {
        "orders_read": len(nodes),
        "records": len(records),
        "left_out": dict(sorted(left_out.items())),
        "by_channel": dict(sorted(Counter(r.channel.value for r in records).items())),
        "web_by_journey": dict(sorted(Counter(r.journey.value for r in records if r.channel == Channel.WEB).items())),
    }
    return records, counts


COVERED_WHY = ("each online-store order's visit data (whether Shopify recorded where the visit came from, and whether "
               "it was direct or unknown) is read from the store and compared with the store's own earlier weeks; "
               "the ad platforms' own pixels (Meta, Google, TikTok) are not read")
NOT_JUDGED_WHY = {
    "no_web_orders": "no online-store order in the read carried a judgeable visit record",
    "no_visit_data": "no online-store order in the read carried Shopify's visit data",
    "too_few_orders": ("no day in the read had enough online-store orders both in the 28 days before it and after it "
                       "to compare (at least 30 before and 20 after, over at least 3 days, 5 in the last 7 days)"),
    "baseline_untracked": ("before every day that could be compared, fewer than half of the online-store orders "
                           "carried Shopify's visit data, so a break cannot be told apart from a store that never "
                           "had it"),
    "baseline_mostly_direct": ("before every day that could be compared, more than two thirds of the visits Shopify "
                               "recorded were already direct or unknown, so a surge could not show"),
}
RULE_NAMES = {"visit_data": "missing visit data (TQ-1)", "direct_share": "a direct/unknown surge (TQ-2)"}
READ_FAILED_WHY = ("the store's visit data could not be read ({code}), so this check could not look; the rest of the "
                   "read is unaffected")
# Q-T5: the read answered, but its records could not be used; the orders read stands.
RECORDS_UNUSABLE_WHY = {
    "TRACKING_RECORDS_CONFLICT": ("the store answered one order twice with different visit data "
                                  "(TRACKING_RECORDS_CONFLICT), so this check could not look; the rest of the read is "
                                  "unaffected"),
}
# Q-T2: store days are drawn in the store's registered time zone (UTC when none is registered), never the server's.
TIMEZONE_WHY = {
    "timezone_malformed": ("the registered store time zone is not a well-formed IANA time zone name, so store days "
                           "cannot be drawn and the visit data was not read; fix the registration's store_timezone"),
    "timezone_unresolved": ("the registered store time zone is not in this service's time zone database, so store "
                            "days cannot be drawn and the visit data was not read; fix the registration's "
                            "store_timezone"),
}


def check_unique(records: list[TrackingRecord]) -> None:
    """Q-T5: raise ``ConflictingRecords`` when one order was answered twice with different records (an exact repeat
    is fine: the check counts it once). The caller makes the check NOT COVERED; the orders read stands."""
    unique_records(records)


def coverage_entry(records: list[TrackingRecord], as_of: datetime, store_timezone: str) -> tuple[dict, dict]:
    """(the agent's coverage row, the judgement facts) from the check's own rules, so a check the report calls
    covered is one that judged at least one day, and a check it calls NOT COVERED produced no finding.

    Q-T6: COVERED only when BOTH rules judged at least one day. When only one did, the row stays ``covered`` (that
    rule's findings are real) but carries ``partly: true`` and says which rule could not judge and why."""
    facts = coverage_facts(records, as_of, store_timezone)
    judged = {"visit_data": facts["days_judged_visit_data"], "direct_share": facts["days_judged_direct_share"]}
    if not any(judged.values()):
        return {"covered": False, "why": NOT_JUDGED_WHY[facts["reason_not_judged"]]}, facts
    why = (f"{COVERED_WHY}; store days in {store_timezone}; {judged['visit_data']} days judged for missing visit "
           f"data and {judged['direct_share']} for a direct/unknown surge")
    missing = [k for k, v in judged.items() if not v]
    if not missing:
        return {"covered": True, "why": why}, facts
    key = missing[0]
    reason = facts[f"reason_not_judged_{key}"]
    return {"covered": True, "partly": True,
            "why": f"PARTLY: {why}; {RULE_NAMES[key]} was not judged: {NOT_JUDGED_WHY[reason]}"}, facts


def read_failed_entry(code: str) -> dict:
    """The agent's coverage row when the tracking read failed: NOT COVERED, never a clean zero."""
    why = RECORDS_UNUSABLE_WHY.get(code) or READ_FAILED_WHY.format(code=code)
    return {"covered": False, "why": why}


def timezone_entry(reason: str) -> dict:
    """The agent's coverage row when the store's registered zone cannot be used: NOT COVERED, with the reason."""
    return {"covered": False, "why": TIMEZONE_WHY[reason]}


__all__ = ["AGENT_ID", "ConflictingRecords", "check_unique", "coverage_entry", "read_failed_entry", "timezone_entry", "to_record",
           "translate_tracking"]
