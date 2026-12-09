# ADR 0020 amendment DRAFT — tracking query (Lane Q)

Status: **PROPOSED, not approved.** Written by eng-leak-19, Dec 9 2026. Needs Andre's approval before
`RR_STORE_TRACKING_CHECKS_ENABLED=1` is set anywhere. Spec: `docs/rr/tracking-leaks.md`.

## Change

Amends ADR 0020 section 4 ("Two query constants"): a third read-only query constant, `TRACKING_QUERY`
(`RrOrdersTracking`), sent only with the switch on, after `RrOrders`, over the same window, deadline, cost budget and
order cap. It selects `legacyResourceId createdAt cancelledAt test sourceName customerJourneySummary { ready
firstVisit { source utmParameters { source medium } } lastVisit { source utmParameters { source medium } } }`.
`RrOrders` and `RrPreflight` are unchanged.

## Scopes

**No new scope is requested by this draft.** The assumption is that `read_orders` covers `sourceName` and
`customerJourneySummary` — unverified: needs a docs check. If shopify.dev says otherwise, the connector fails closed
(ACCESS_DENIED -> the tracking check is NOT COVERED, the rest of the sync stands) and no scope is added without a new
amendment. PROPOSED only (not built, would each need a new amendment): `read_pixels` (web pixel status, TQ-3) and any
scope for customer-privacy / consent settings.

## Protected customer data (S11)

Unverified: whether `customerJourneySummary` is protected customer data and at which level. The draft's position: the
query requests no name, email, phone, address, URL, referrer, landing page, click id, campaign text or customer
history; what is kept per order is four categories and a timestamp (section 6 minimisation holds). The visit's source
text and UTM values are read and discarded at parse time. If Shopify classes the field as Level 2, this amendment is
withdrawn.

## Verification before approval (docs check)

1. `Order.sourceName` and its values for online store, POS and draft orders.
2. `Order.customerJourneySummary` type, `ready`, `firstVisit`, `lastVisit` nullability.
3. `CustomerVisit.source` values for unattributed visits (`direct`? `unknown`?) and `utmParameters { source medium }`.
4. The access scope(s) and protected-data level these need.
5. Query cost of a 50-order page (the connector halves on MAX_COST_EXCEEDED either way).

## Rollback

Unset the environment variable (or set anything but `1`): the next sync is byte-identical to main.
