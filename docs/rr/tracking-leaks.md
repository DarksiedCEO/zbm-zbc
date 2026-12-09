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
- **On, read succeeded:** snapshot gains `tracking: {as_of, store_timezone, records}`; coverage gains `tracking` (counts and the
  judgement facts) and the row `agents["tracking-leaks-v1"]`; status gains `tracking_checks: true`; the
  `rr_store_read_completed` payload gains `tracking` (the same counts, no per-order data).
- **On, read failed** (any `StoreError` but the kill switch: access denied, invalid answer, cost budget, throttled,
  deadline, ...; or records that cannot be used, `TRACKING_RECORDS_CONFLICT`): the orders read stands; the snapshot has no `tracking`; the row is **NOT COVERED** with the reason
  code; coverage and the ledger say `tracking: {read_failed: <code>}`. **Kill switch** during the tracking read stops
  the whole sync (as it does mid orders-read).

## Rules

Only `web` orders, only orders placed at or before `as_of` (the snapshot's taken time), never `not_ready` ones.

**Days are the store's days** (Q-T2, eng-leak-23): drawn in the IANA zone registered for the store
(`store_timezone` in the connection entry; the same field and rules as Lane M's revenue check), UTC when none is
registered (the coverage note says `timezone_source: default_utc` and the report says "none registered"); never the
server's local time. A registered name that is malformed (`timezone_malformed`) or that this service's tz database
cannot resolve (`timezone_unresolved`, also `localtime`, `posixrules`, `Factory`, `right/*`, `posix/*`) means the
visit data is not read and the row is NOT COVERED with the reason; it never falls back to UTC. The snapshot's
`tracking.store_timezone` travels with the records to the detect route (orchestrator-go forwards it), which refuses
a zone it cannot resolve (422).

For every store day D with a counted order: **baseline** = the 28 days before D; **since** = D to `as_of`;
**tail** = from max(D, `as_of` - 7 days) to `as_of`; **week before** = the 7 days before D; **first week** = D and
the 6 days after it. A day is **judged** for a rule when the baseline has >= 30 counted orders, since has >= 20 over
>= 3 distinct days, the tail has >= 5, and the rule's baseline precondition holds. A **move** (each rule's own,
below) is always measured from a reference share to a later share, exactly (fractions).

### The named day: the break's onset, the same on every later read (Q-T1, eng-leak-23)

The finding's `period_label` (and so its id) is the onset of the break, found by a rule whose answer does not change as
later daily reads extend or roll the 60-day window (`agents/tracking_leaks._break_day`). Days are taken in order, and
the **first day the change shows from decides**. A day shows the change when, against **the week before it** (a
reference that later reads do not change while the day is in view): its own orders moved; the block of whole days
starting with it moved, and so did the block after that (each block holds at least 5 orders); and its first week (it
and the 6 days after it) moved. That day is named only if also:

- the change is a **step, not a drift**: from the week two weeks before the day to the week before it, the share had
  moved (in the rule's direction) by at most 1/3 of the move from the week before to the first week;
- since moved against the 28-day baseline (the rule's move), and the last 7 days still moved against the week before
  the day (the tail guard: a recovered break is not reported); every count guard holds (judged);
- the move from the baseline to since is **significant** (Q-T3): a pooled two-proportion z score of at least 4,
  compared exactly (squared, as fractions).

Otherwise nothing is named for that rule; a later day is never named in its place. **The read's first week:** a day
without a whole week before it in the read is never named; if it shows the change against the part of that week the
read holds (with the two blocks' move at z >= 2, since a short reference is noisy) and since moved, the break may
have begun before the read can see it whole, and nothing is named. A day after it inside the same break has broken
days in the week before it, so it does not show the change. So when a break's onset rolls out of the daily read
(about 53 days after it), the break goes unreported rather than being re-labelled under a day inside it (Lane L's
LL11-F5 failure mode); the ledger keeps the id it already had.

Why it is stable: the onset's own orders, the blocks after it, its first week and the two weeks before it are fixed
facts once its first week has passed; later reads only add days after it. **Never a fully tracked day:** the named
day's own orders moved by the full test against the week before it. Tolerance: a change made part-way through a day
is named on that day when that day's own orders already moved by the full test, else on the next day, and the same
day on every later read. What can still move it: an order whose visit data Shopify finishes later (`not_ready` ->
ready), or a late-arriving order, on the days around the onset; and the tail guard and the count guards are judged
on each read, so a break near their thresholds can be reported on some reads and not others (same id; measured below).

Measured (eng-leak-23, fake data, `tests/test_lane_q_fixes.py` and a scratch simulation; daily 60-day rolling reads):

| Sequence | Before (a60b61a) | After |
|---|---|---|
| Break at 12:00 UTC, 40 daily reads (tester) | 2 ids (09-01 on 9 reads, 09-02 on 31) | 1 id (09-02), reads 1-39 |
| Clean midnight break, noisy, 50 reads, seeds 0-7 (tester probe) | ids per break 2,1,2,2,4,3,3,2 | 1 each, on the break day |
| Gradual 40-day decay, 60 reads (tester) | 7 ids | none (a drift has no onset; see false negatives) |
| Break 2 days old, read the next day (tester) | names 10-22 (fully tracked), then moves | nothing, then 10-23 on every read |
| Break 90% -> 10% at a random hour, reads 3-70 days after, 30 seeds each at 2/3/5/10/20 orders a day | 2+ ids for 30/30/30/30/28 of 30 | 1 id for every seed (table below) |

### TQ-1 `trk_visit_data_break` (built) — entity `store-visit-data`

Counted: web orders with `journey` present or absent. Share = present / counted. Precondition: baseline share >= 50%
(else a break cannot be told from a store that never had visit data). Move: at most half the reference share and
>= 30 points below it (since against the baseline; the day, its blocks, its first week and the tail against the week
before the day).

### TQ-2 `trk_direct_surge` (built) — entity `store-direct-share`

Counted: web orders with `journey` present. Share = `direct_unknown` / counted. Precondition: baseline share at most
two thirds (the highest from which a 1.5x rise can still happen). Move: >= 30 points above the reference share and
>= 1.5x it (references as for TQ-1).

### Finding

`leak_category` `tracking_attribution_break` (new; see Q-Q1), `entity_type` `platform`, `period_label` = the onset
day (above: the same day on every later read that reports it),
`customer_id` `not-collected`, `evidence_class` `UNKNOWN`, `recoverable_value` null. The cause states the counts and
shares either side of the day, says the data cannot tell a tracking change from a real change in where customers come
from, says the ad platforms' pixels are not read, and says why there is no figure.

### False positives left

A real channel shift (a paid campaign stopped: TQ-2 rises; uncertainty is stated). A store whose orders move to a
headless or app channel Shopify reports as `web` but without visit data (the finding is then correct about the
record, whatever the cause). The named day is "on or about": a change part-way through a day is named on the next
day when that day's own share had not moved by the full test (the same day on every read).

**Steady stores (Q-T3).** The significance guard and the onset tests together. Measured on steady stores (the same
share every day, 1 either side of the daily count, random order times; scratch simulation, fake data):

| Steady store | Stores with a finding, before (a60b61a) | After |
|---|---|---|
| Tester's 300 seeds, 2 a day at 55%, one read | 5 of 300 (1.7%) | 0 of 300 |
| 2 a day, 55% visit data, 30 daily rolling reads, 60 stores | 3 of 60 | 0 of 60 (0 of 1,800 reads) |
| 3 a day, 55% visit data, same | 5 of 60 | 0 of 60 |
| 5 a day, 50% visit data, same | 8 of 60 | 0 of 60 |
| 10 a day, 60% visit data, same | 3 of 60 | 0 of 60 |
| 2 a day, 30% direct (TQ-2), same | 4 of 60 | 0 of 60 |
| 3 a day, 40% direct (TQ-2), same | 5 of 60 | 0 of 60 |

The guard's nominal rate: z >= 4 is about 1 in 30,000 one-sided per comparison; with one onset judged per rule per
read, 0 false findings in 10,800 steady-store reads plus 300 single reads is what was measured (an upper bound near
0.03% per read at 95%).

### False negatives left

A gap that already recovered (the tail guard drops it; TQ-5 below). A store with under ~30 web orders a month
(NOT COVERED, with the reason). A partial break smaller than half / 30 points. A read truncated at 1,000 orders covers
fewer days (the coverage counts say so; at > ~20 web orders a day the 28-day baseline cannot fill). New with the
Q-T1/Q-T3 fixes (eng-leak-23): a **slow drift** (visit data fading over weeks) has no step, so it is usually not
reported (the tester's 40-day fade, seeds 0-19: 17 name nothing, 3 name one day, never two);
a break whose move is **not significant** (z < 4: e.g. 60% -> 30% on 40 baseline and 20 later orders) is not
reported until more orders accumulate; a break whose onset is in the **read's first week**, or **older than about 53
days** (its week before has left the 60-day read), is not reported by that read (an older one keeps the id already in
the ledger); a break whose first blocks are too noisy to show the change against the week before it is not reported, and a
noisy pre-break day that does show it can take the onset (measured below).

Measured on real-looking breaks (random order times, 1 either side of the daily count, break at a random hour of
2026-09-01, daily 60-day reads from day 3 to day 70 after it, 30 seeds each; "gaps": the same id missing on some
reads between its first and last, from the tail and count guards being judged on each read):

| Break | Found | 2+ ids | Gaps | Reads reporting (of 68) |
|---|---|---|---|---|
| TQ-1 90% -> 10%, 2 a day | 30 | 0 | 1 | 35.3 |
| TQ-1 90% -> 10%, 3 a day | 30 | 0 | 0 | 43.8 |
| TQ-1 90% -> 10%, 5 a day | 30 | 0 | 0 | 46.4 |
| TQ-1 90% -> 10%, 10 a day | 30 | 0 | 0 | 50.0 |
| TQ-1 90% -> 10%, 20 a day | 30 | 0 | 0 | 50.6 |
| TQ-2 20% -> 70%, 3 a day | 28 | 1 (a noise day 2 weeks early took the onset, then a later read re-named it) | 11 | 39.2 |
| TQ-2 20% -> 70%, 10 a day | 30 | 0 | 1 | 49.9 |
| TQ-1 80% -> 30%, 3 a day (near the half threshold) | 17 | 0 | 11 | 20.5 |
| TQ-1 80% -> 35%, 10 a day (5 points inside half) | 14 | 0 | 7 | 13.0 |
| TQ-1 60% -> 25%, 10 a day | 16 | 0 | 12 | 19.0 |
| TQ-1 60% -> 30%, 30 a day (exactly half) | 10 | 0 | 4 | 5.5 |

Before the fix the same near-threshold breaks were found on more reads (e.g. 80% -> 35% at 10 a day: 20 of 20, 44.4
reads) but under 2+ ids each. The cost of one stable id is recall on breaks close to the half / 30-point line: the
day and its next two blocks (at least 5 orders each) must each pass the full move against the week before.

## Coverage: never a clean zero for what was not judged

`coverage.tracking` carries `days_judged_visit_data`, `days_judged_direct_share`, `reason_not_judged` and, per rule,
`reason_not_judged_visit_data` / `reason_not_judged_direct_share`, computed by `agents/tracking_leaks.coverage_facts`
with exactly the detector's guards, plus the zone facts (`store_timezone`, `timezone_source`, `timezone_resolved`).
**COVERED only when both rules judged at least one day** (Q-T6). When only one did, the row stays `covered: true`
(that rule's findings are real) with `partly: true` and a why starting `PARTLY:` that names the rule that could not
judge and why (`no_visit_data`, `too_few_orders`, `baseline_untracked`, `baseline_mostly_direct`); the report shows
`PARTLY — <why>`. When neither did: NOT COVERED with `no_web_orders`, `too_few_orders` or `baseline_untracked` (each
with a sentence in `store_connector/tracking.NOT_JUDGED_WHY`).

**Malformed or unusable answers** are NOT COVERED with the reason, and the orders read stands: an answer that leaves
out any requested field (Q-T4: every field of `TRACKING_QUERY` is required, though most may be null: a left-out
`customerJourneySummary`, `sourceName`, `cancelledAt`, visit, `source`, `utmParameters` or UTM field is
`STORE_RESPONSE_INVALID`, never read as "no visit data"); one order answered twice with different visit data (Q-T5:
`TRACKING_RECORDS_CONFLICT`; an exact repeat counts once); an unusable registered zone (Q-T2: `timezone_malformed`,
`timezone_unresolved`; nothing is read). A finding only comes from a judged day (randomised check over 120 seeded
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

`zbm_schema/store_zone.py` is a copy of Lane M's time-zone helpers (`zbm_schema/revenue.py` on
`claude/rr-leak-7-20261208`) and `Connection.store_timezone` is the same field with the same validator: on merge keep
one copy (import the helpers from wherever Lane M's land) and one field. Same spots as Lanes A/I/J/M/N: `LeakCategory`, `api.py` imports/route table, `rr_report.py` (`_title` should become
one function over every title map; `NO_PROJECTION_AGENTS` the union), `store_connector/service.py` (`__init__`,
`from_env`, `status`, `Snapshot`, `_build`), `tests/test_body_limits.py` (`worst_item`, `worst_body` head), and in
orchestrator-go `client/store.go`, `client/client.go`, `RunFullScan` (the Go test asserts the tracking agent runs 9th:
with Lane N merged it becomes 10th). `shopify_client.read_orders` now delegates to `_read_pages(query, model,
page_size, ...)`; Lane N's `shipping_fee` flag can become another caller of it. onboarding-py may map
`tracking_attribution_break` to the `tracking` topic.
