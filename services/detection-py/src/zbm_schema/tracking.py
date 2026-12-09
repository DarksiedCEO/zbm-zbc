"""Per-order tracking records for the tracking/attribution-break check (Lane Q, docs/rr/tracking-leaks.md).

One record per order read with the tracking query (``store_connector.shopify_models.TRACKING_QUERY``). It keeps only
categories derived from what Shopify recorded about the visit that led to the order — never a URL, a referrer, a
campaign name, a click id or anything about the customer:

- ``channel``: where the order was placed, from ``Order.sourceName`` (``web`` = the online store; only web orders
  are judged, because point-of-sale and draft orders never carry visit data);
- ``journey``: whether Shopify's visit data (``Order.customerJourneySummary``) is ``present``, ``absent`` or
  ``not_ready`` (Shopify is still building it: such an order is not judged either way);
- ``visit_source``: for an order whose visit data is present, whether the visit that led to it is ``direct_unknown``
  (no source Shopify could name and no UTM tag) or ``referred`` (anything else); ``None`` otherwise.

Field names on the Shopify side are unverified: needs a docs check (no web access on Dec 9 2026).
"""

from __future__ import annotations

from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

from .limits import Id

AGENT_ID = "tracking-leaks-v1"


class Channel(str, Enum):
    """Where the order was placed (from ``Order.sourceName``)."""
    WEB = "web"
    POS = "pos"
    DRAFT = "draft"
    OTHER = "other"


class Journey(str, Enum):
    """Whether Shopify recorded the visit that led to the order."""
    PRESENT = "present"
    ABSENT = "absent"
    NOT_READY = "not_ready"


class VisitSource(str, Enum):
    """The class of the visit that led to the order (only when the journey is present)."""
    DIRECT_UNKNOWN = "direct_unknown"
    REFERRED = "referred"


class TrackingRecord(BaseModel):
    """One order, as the tracking check sees it. No customer data, no URL, no campaign text."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: Id
    placed_at: AwareDatetime
    channel: Channel
    journey: Journey
    visit_source: VisitSource | None = None

    @model_validator(mode="after")
    def _visit_source_only_with_a_journey(self) -> "TrackingRecord":
        if (self.journey == Journey.PRESENT) != (self.visit_source is not None):
            raise ValueError("visit_source is set exactly when the journey is present")
        return self

