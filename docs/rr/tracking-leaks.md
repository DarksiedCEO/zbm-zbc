# Tracking / pixel / attribution breaks (`tracking-leaks-v1`, Lane Q)

Written by eng-leak-19, Dec 9 2026. Status: rules TQ-1 and TQ-2 are **built, switched off by default**. TQ-3 (ad-pixel
connection), TQ-4 (click-id loss) and TQ-5 (a past, recovered gap) are **PROPOSED, not built**. Nothing here runs for
a client until Andre approves the query addition (`docs/adr/0020-amendment-draft-tracking-fields.md`) and turns the
switch on. This lane DETECTS only: it reads, it never changes a store, and it proposes no automatic fix.

## What the leak is

When a store's conversion tracking breaks, the orders still arrive and are still paid, but the record of which
channel brought them is lost or skewed. Ad platforms then optimise spend on a blind or wrong signal, and the client's
own reports credit "direct" with revenue that paid channels earned. The money that costs (spend steered wrong) is not
in the store's data, so **no finding here ever carries a dollar figure**: every finding is `UNKNOWN`, cause certainty
`uncertain`, entity `platform`.

## Overlap: who already owns what

| Concern | Owner today | Lane Q |
|---|---|---|
| Is a Meta / Google / GTM / TikTok tag on the page? | onboarding-py `intelligences/i04_platform_access.py` (pattern scan of HTML the caller supplies) | not duplicated; no HTML fetch |
| Per-order "server saw it, pixel missed it" from a server-side event stream | detection-py `server-side-attribution-v1` (tier 2 events; NOT COVERED by the Shopify source) | not duplicated; different source and entity |
| Paid first touch overridden by last click, per order | detection-py `cross-channel-attribution-v1` (touchpoint stream) | not duplicated |
| A ZBM data integration missing for a platform | detection-py `platform-integration-v1` | not duplicated |
| `utm_*` / `gclid` / `fbclid` params in URLs | seo-py `change_watcher.py` strips them to normalise page URLs (SEO change detection), not attribution | not duplicated |
| Revenue / order-volume drops against the store's baseline | Lane M `revenue-anomalies-v1` (branch `claude/rr-leak-7-20261208`) | not duplicated: a tracking break does not change Shopify revenue; Lane Q judges shares of visit data, not money |
| **The store's own Shopify visit record broke, or direct/unknown surged, against its own earlier weeks** | nobody | **Lane Q (this)** |

No other branch reads `customerJourneySummary`, `sourceName`, `utmParameters` or a web pixel (grep over every
`claude/rr-*` branch, Dec 9 2026). onboarding-py `i03_priority_fusion.CATEGORY_TOPIC` has no entry for the new
category `tracking_attribution_break`; it passes through as its own topic (no crash). Mapping it to `"tracking"` is
onboarding's change to make (merge note below).

## What it reads (a second, read-only query)

`ORDERS_QUERY` is untouched (a test pins its SHA-256 to main's). With the switch on, after the orders read the
connector reads the same window again with `TRACKING_QUERY`:

```
orders(first, after, query: created_at:>=..., sortKey: CREATED_AT, reverse: true) {
  pageInfo { hasNextPage endCursor }
  nodes { legacyResourceId createdAt cancelledAt test sourceName
          customerJourneySummary { ready firstVisit { source utmParameters { source medium } }
                                         lastVisit  { source utmParameters { source medium } } } } }
```

Why a second query, not more fields on the first: if a field name is wrong, or `customerJourneySummary` turns out to
need access the app lacks, only this check is lost (`NOT COVERED` with the code), never the discount read. Cost:
pages of 50 orders, halved on `MAX_COST_EXCEEDED`; both reads count against one sync deadline and one cost budget.

**Every Shopify field name and value above is unverified: needs a docs check** against shopify.dev's 2026-10 Admin
GraphQL reference (no web access tonight; none of these names is used anywhere in the repo or in Lane D's
`sandbox_store/plan.py`). Specifically unverified: that `Order.sourceName` is `"web"` / `"pos"` /
`"shopify_draft_order"`; that `customerJourneySummary` (`CustomerJourneySummary`) has `ready`, `firstVisit`,
`lastVisit`; that `CustomerVisit` has `source` and `utmParameters { source medium }`; that a visit Shopify could not
attribute has `source` `"direct"` or `"unknown"`; that `read_orders` alone grants all of it; and whether
`customerJourneySummary` counts as protected customer data (and at which level). A wrong name fails closed: a GraphQL
error refuses the answer (`STORE_RESPONSE_INVALID`) and the check is NOT COVERED.

**Never requested** (pinned by a test over the query text): `landingPage`, `landingPageHtml`, `referrerUrl`,
`referralCode`, `referralInfoHtml`, `marketingEvent`, `customerOrderIndex`, `moments`, UTM `campaign` / `content` /
`term`, `sourceDescription`, `occurredAt`, ids, and every field in `FORBIDDEN_FIELDS`. Landing and referrer URLs can
carry an email or a click id in the query string; they are the reason TQ-4 is not built.

**Kept per order** (`zbm_schema/tracking.py` `TrackingRecord`): `order_id` (`shopify-order-<id>`), `placed_at`,
`channel` (`web` / `pos` / `draft` / `other`), `journey` (`present` / `absent` / `not_ready`), `visit_source`
(`direct_unknown` / `referred`, only when present). The visit's source text and UTM values are read to classify and
dropped. Test and cancelled orders are counted and left out (a burst of cancelled bot or fraud orders carries no
visit data and would look like a break).

Classification: `journey` is `not_ready` when Shopify says it has not finished; `absent` when there is no summary or
neither visit; otherwise `present`, judged on `lastVisit` (else `firstVisit`). `direct_unknown` = no UTM source or
medium and `source` blank, `direct` or `unknown` (case-insensitive); anything else is `referred`.

## Switch

Environment `RR_STORE_TRACKING_CHECKS_ENABLED=1` on detection-py (exactly `1` after trimming; anything else is off).
No per-client configuration: every threshold is relative to the store's own baseline.

- **Off:** the queries sent, the sync answer, the snapshot body, `GET /stores/{id}/status` and the ledger events are
  byte-identical to main (`test_switch_off_is_byte_identical_to_main`, hashes produced by main's code at 87e98a58 with
  the same inputs).
- **On, read succeeded:** snapshot gains `tracking: {as_of, records}`; coverage gains `tracking` (counts and the
  judgement facts) and the row `agents["tracking-leaks-v1"]`; status gains `tracking_checks: true`; the
  `rr_store_read_completed` payload gains `tracking` (the same counts, no per-order data).
- **On, read failed** (any `StoreError` but the kill switch: access denied, invalid answer, cost budget, throttled,
  deadline, ...): the orders read stands; the snapshot has no `tracking`; the row is **NOT COVERED** with the reason
  code; coverage and the ledger say `tracking: {read_failed: <code>}`. **Kill switch** during the tracking read stops
  the whole sync (as it does mid orders-read).

## Rules

Only `web` orders, only orders placed at or before `as_of` (the snapshot's taken time), never `not_ready` ones.
Days are UTC. For every UTC day D with a counted order: **baseline** = the 28 days before D; **since** = D to
`as_of`; **tail** = from max(D, `as_of` - 7 days) to `as_of`. A day is **judged** for a rule when the baseline has
>= 30 counted orders, since has >= 20 over >= 3 distinct days, the tail has >= 5, and the rule's baseline
precondition holds. Among judged days that meet the rule's move (since AND tail), the day with the largest move is
named; ties go to the earliest. At most one finding per rule. All comparisons are exact fractions.

### TQ-1 `trk_visit_data_break` (built) — entity `store-visit-data`

Counted: web orders with `journey` present or absent. Share = present / counted. Precondition: baseline share >= 50%
(else a break cannot be told from a store that never had visit data). Move: since and tail each at most half the
baseline and >= 30 points below it.

### TQ-2 `trk_direct_surge` (built) — entity `store-direct-share`

Counted: web orders with `journey` present. Share = `direct_unknown` / counted. Precondition: baseline share at most
two thirds (the highest from which a 1.5x rise can still happen). Move: since and tail each >= 30 points above the
baseline and >= 1.5x it.

### Finding

`leak_category` `tracking_attribution_break` (new; see Q-Q1), `entity_type` `platform`, `period_label` = the named
day (so the finding id is stable as later daily reads extend the window: tested over four shifted reads),
`customer_id` `not-collected`, `evidence_class` `UNKNOWN`, `recoverable_value` null. The cause states the counts and
shares either side of the day, says the data cannot tell a tracking change from a real change in where customers come
from, says the ad platforms' pixels are not read, and says why there is no figure.

### False positives left

A real channel shift (a paid campaign stopped: TQ-2 rises; uncertainty is stated). A store whose orders move to a
headless or app channel Shopify reports as `web` but without visit data (the finding is then correct about the
record, whatever the cause). The named day is "on or about": an adjacent day can win when the counts are close.

### False negatives left

A gap that already recovered (the tail guard drops it; TQ-5 below). A store with under ~30 web orders a month
(NOT COVERED, with the reason). A partial break smaller than half / 30 points. A read truncated at 1,000 orders covers
fewer days (the coverage counts say so; at > ~20 web orders a day the 28-day baseline cannot fill).

## Coverage: never a clean zero for what was not judged

`coverage.tracking` carries `days_judged_visit_data`, `days_judged_direct_share` and `reason_not_judged`, computed by
`agents/tracking_leaks.coverage_facts` with exactly the detector's guards. Covered only when at least one day was
judged; otherwise NOT COVERED with `no_web_orders`, `too_few_orders` or `baseline_untracked` (each with a sentence in
`store_connector/tracking.NOT_JUDGED_WHY`). A finding only comes from a judged day (randomised check over 120 seeded
stores), and `rr_report` refuses a scan whose tracking row is NOT COVERED but has findings.

## Report

`rr_report`: row "Tracking and attribution breaks" (only when the coverage note lists it), never projected, findings
headed by the store-level signal (not "order"), shown as "no dollar figure", one line with the tracking read's counts
(or the failed read's code). A switch-off scan renders exactly as before (no new keys).

## PROPOSED, not built

- **TQ-3 ad-pixel connected / disconnected.** Shopify's `webPixel` query (unverified) appears to return only the
  calling app's own pixel and to need `read_pixels` / `write_pixels`; whether another app's (Meta's) pixel status or
  the store's customer-privacy / consent settings are readable read-only is unverified: needs a docs check. A new scope
  would be needed; not built. The per-page tag check is onboarding's (i04).
- **TQ-4 click ids lost** (gclid / fbclid / ttclid share on landing pages falls). Needs `landingPage`, a URL that can
  carry personal data; would need extract-a-boolean-and-discard at parse time and a privacy decision. Not built.
- **TQ-5 a past gap that recovered** (two change points). Valuable for "you were blind from X to Y", but doubles the
  false-positive surface; not built.
- **Dollar figure.** Only if a client connects ad spend by day (not in Shopify) could "spend during the break" be
  shown, and even that is spend, not loss. Default stays no figure.

## Merge notes

Same spots as Lanes A/I/J/M/N: `LeakCategory`, `api.py` imports/route table, `rr_report.py` (`_title` should become
one function over every title map; `NO_PROJECTION_AGENTS` the union), `store_connector/service.py` (`__init__`,
`from_env`, `status`, `Snapshot`, `_build`), `tests/test_body_limits.py` (`worst_item`, `worst_body` head), and in
orchestrator-go `client/store.go`, `client/client.go`, `RunFullScan` (the Go test asserts the tracking agent runs 9th:
with Lane N merged it becomes 10th). `shopify_client.read_orders` now delegates to `_read_pages(query, model,
page_size, ...)`; Lane N's `shipping_fee` flag can become another caller of it. onboarding-py may map
`tracking_attribution_break` to the `tracking` topic.
