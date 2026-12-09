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

from agents.tracking_leaks import coverage_facts       # the check's own rules decide what it could judge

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
    """(records, counts) for every order read; test and cancelled orders are counted, not kept."""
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
    "too_few_orders": ("no day in the read had enough online-store orders both in the 28 days before it and after it "
                       "to compare (at least 30 before and 20 after, over at least 3 days, 5 in the last 7 days)"),
    "baseline_untracked": ("before every day that could be compared, fewer than half of the online-store orders "
                           "carried Shopify's visit data, so a break cannot be told apart from a store that never "
                           "had it"),
}
READ_FAILED_WHY = ("the store's visit data could not be read ({code}), so this check could not look; the rest of the "
                   "read is unaffected")


def coverage_entry(records: list[TrackingRecord], as_of: datetime) -> tuple[dict, dict]:
    """(the agent's coverage row, the judgement facts) from the check's own rules, so a check the report calls
    covered is one that judged at least one day, and a check it calls NOT COVERED produced no finding."""
    facts = coverage_facts(records, as_of)
    if facts["days_judged_visit_data"] or facts["days_judged_direct_share"]:
        why = (f"{COVERED_WHY}; {facts['days_judged_visit_data']} days judged for missing visit data and "
               f"{facts['days_judged_direct_share']} for a direct/unknown surge")
        return {"covered": True, "why": why}, facts
    return {"covered": False, "why": NOT_JUDGED_WHY[facts["reason_not_judged"]]}, facts


def read_failed_entry(code: str) -> dict:
    """The agent's coverage row when the tracking read failed: NOT COVERED, never a clean zero."""
    return {"covered": False, "why": READ_FAILED_WHY.format(code=code)}


__all__ = ["AGENT_ID", "coverage_entry", "read_failed_entry", "to_record", "translate_tracking"]
