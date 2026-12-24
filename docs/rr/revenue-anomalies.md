# Revenue and order-volume anomalies: Revenue Recovery check `revenue-anomalies-v1` (Lane M)

Status: built on branch `claude/rr-leak-7-20261208`, **off by default** (`RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED=1`
on detection-py turns it on). Read-only. No new Shopify scope and no new query field: every input below is a field
the store connector already fetches under ADR 0020 (`read_orders`, optionally `read_all_orders`), in `ORDERS_QUERY`
(`services/detection-py/src/store_connector/shopify_models.py`). Deterministic rules, no machine learning, no
randomness, no clock read inside the check.

Code: `src/store_connector/revenue.py` (snapshot records), `src/zbm_schema/revenue.py` (record, rules, time zones),
`src/agents/revenue_anomalies.py` (the rules), route `POST /agents/revenue-anomalies/detect` (`src/api.py`), report
rows in `src/rr_report.py`. Wiring: `docs/rr/wiring-lane-m.md`.

## What an anomaly is, and what it is not

An anomaly here is an **observation of change**: a store day whose numbers sit far from the store's own recent days.
It is not a proven loss. What the store would have sold on that day is not in the data, and the same change can come
from causes that are not leaks (a holiday, a product launch, a planned sale, an ad campaign ending, a tracking change).
So every finding is:

- `evidence_class` **UNKNOWN**, `recoverable_value` **null**: no dollar figure is attached, ever;
- `cause_certainty` **UNCERTAIN**: the check names the change, not its cause;
- written with counts and percentages only. The cause text never states a dollar amount (the Hallucination Agent,
  `safety/hallucination_check.py`, refuses a dollar amount in a finding without a backing figure), and the report
  never projects the check to a year (there is no figure to project).

A dollar figure would need a counterfactual ("what this day would have sold"), which is a model, not an observation:
it would be MODELED at best, and no MODELED figure is produced. If Andre later wants one, the honest form is a
MODELED range ("median day minus this day"), labelled as such; that is a decision for him, not built.

## Inputs (all already fetched)

| Field (Admin GraphQL `Order`, API 2026-10) | Used for |
|---|---|
| `legacyResourceId` | the record's id, `shopify-order-<id>`; identical copies of an id in a read are one order (`duplicate_in_read`); when copies disagree (`order_copies_conflict`) no day is judged for that read and the check is NOT COVERED (docs/rr/contracts/order-identity.md) |
| `createdAt` | which store day the order falls on |
| `test` | test orders are dropped (counted in `left_out.test_order`) |
| `cancelledAt` | cancelled orders are recorded as `cancelled`, not counted |
| `currencyCode` | non-USD orders are recorded as `not_usd`, not counted (Revenue Recovery is USD-only) |
| `displayFinancialStatus` | `EXPIRED`, `VOIDED` -> `not_paid` (the sale never completed), absent -> `no_status`; every other status counts |
| `lineItems { quantity originalUnitPriceSet }`, `pageInfo.hasNextPage` | gross merchandise amount = sum of original unit price x ordered quantity |
| `totalDiscountsSet` | the discounts Shopify recorded on the order |
| `edited` | an edited order counts as an order but gets no amount (its quantities may not be what was ordered) |

**Definition of a counted order**: not a test, not cancelled, USD, and a financial status other than `EXPIRED`,
`VOIDED` or absent. `PAID`, `PARTIALLY_PAID`, `PENDING`, `AUTHORIZED`, `PARTIALLY_REFUNDED` and `REFUNDED` all count:
the check measures **order-time demand** on the day the order was placed. A later refund does not move an order out
of its day (refunds are a separate signal, not this check). This differs from Shopify Analytics "total sales" (which
nets returns and adds shipping and tax): numbers here will not match that dashboard, by design.

**Exact amount**: a counted order gets `merchandise_gross_usd` and `discounts_usd` only when every line price is USD
with at most two decimals, the lines fit in one page (50), the order is not edited, `totalDiscountsSet` is present,
the sum stays within `MAX_MONEY`, and the discount total is not larger than the gross (a shipping discount larger than
the merchandise). Otherwise it still counts as an order, with no amount; the reason is counted in
`coverage.revenue.counted_without_exact_amount`.

Per store day: **orders** (counted orders), **net merchandise sales** (gross minus recorded discounts over the counted
orders with an exact amount, before tax and shipping), **average order value** (net sales / counted orders with an
exact amount), **discount share** (recorded discounts / gross, over the same orders).

## Store time zone and which days are judged

- **Time zone**: day boundaries are the store's. The connector does not read the shop's time zone (that would be a
  query change, see "Proposed"), so it comes from the connection registration: the optional `store_timezone` field
  (an IANA name such as `America/Los_Angeles`) in the connections file Andre writes when he approves a client. Unset:
  UTC days, and the report says "none registered: UTC". The name is checked per client and never fatally (AEGIS
  gremlin cfg_tz_probe, fix round 1): a value that is not a well-formed name
  (`^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$`, at most 64 characters: no `.`, so no path can reach the tz
  database loader) is held as `(malformed)` and never echoed (`reason_not_judged: timezone_malformed`); a well-formed
  name that is not an IANA zone of this service's tz database is `timezone_unresolved`. Only real IANA zones are
  accepted, here and on the detect route (gremlin round 2 host_zone): the name must be in
  `zoneinfo.available_timezones()`, and the tz-database files `localtime` (the host's own zone), `posixrules`,
  `Factory`, `right/*` and `posix/*` are refused. Either turns only this check off for that client
  (`coverage.agents["revenue-anomalies-v1"].covered = false` with the reason), never the whole connections file and
  never another client.
- **Why it matters**: for a Los Angeles store, a UTC "day" is 17:00 to 17:00 local, so one evening's orders land on the
  next day. The planted test shows the difference: the same store judged on UTC days produces different findings
  (`tests/test_revenue_anomalies.py`, and the exploration in the wiring map).
- **Daylight saving**: days come from `createdAt` converted to the zone (`zoneinfo`), so a 23-hour or 25-hour day is
  one day. Counts are not scaled for the day's length (a 23-hour day has about 4% fewer orders, well inside every
  threshold).
- **Dates a zone skipped** (gremlin apia_skipped_day): a calendar date with no instant in the zone (Pacific/Apia
  skipped 2011-12-30) is no store day, so it can never be an empty day. A date is a store day when its start or end,
  read before or after a transition, maps back to it; a daylight-saving gap at midnight keeps the day.
- **When a day is complete** (gremlin round 2 casey_fold): a store day is judged only when its first instant is not
  before `complete_from` and its end instant is not after `as_of`. The end is the latest reading of the next local
  midnight (fold 0 or 1) with the day just before it: Antarctica/Casey went from +11 back to +08 at
  2010-03-04T15:00Z, so local 2010-03-04 resumed for an hour after 2010-03-05 had begun and ends at 16:00Z.
- **Instants on the wire** (gremlin round 2 numeric_instants): `as_of`, `complete_from` and each `placed_at` are
  ISO-8601 text with a date, a time and an offset; a JSON number, a digit string or a date alone is 422 (pydantic
  would read numbers as Unix seconds or milliseconds, guessing the unit), as the money fields refuse numbers.
- **Complete days only**: the read is complete from `complete_from`: the requested window start, or, when the read
  stopped at a limit (`truncated_by`: `max_orders`, `cost_budget`, `max_pages`), the oldest order it did read. The
  first judged day is the first whole store day at or after `complete_from`; the last is the day before the snapshot
  time (`as_of`, the snapshot's `coverage.taken_at`). The partial first day and today are never judged: a half-read
  day would look like a drop. Every store day in that range is listed, including days with no orders (that is what
  makes a zero-order day visible).
- **Span limit**: `as_of - complete_from` at most 366 days (the connector's lookback is at most 365); more is 422.
  Neither instant may be before 1970-01-01T00:00Z (gremlin year1_500): 422 at the route, ValueError in the agent.
- **Read start at sync**: `complete_from` is never before the requested window start, even when an order dated
  outside the window is in the read (gremlin sync_probe). If the revenue records or their facts cannot be built at
  all, only this check is NOT COVERED (`reason_not_judged: revenue_records_unusable`, the exception class as `error`)
  and the snapshot's other checks are untouched; `revenue_orders` is then empty.

## Baseline (robust, deterministic)

For each judged day D, the baseline is the previous `baseline_days` (default 28) complete store days, oldest first.
No day is judged with fewer than `min_baseline_days` (default 14) baseline days: **minimum-history guard** (with the
default 60-day lookback that leaves about 45 judged days).

- **Centre**: the median. **Spread**: 1.4826 x the median absolute deviation (MAD): the robust stand-in for a standard
  deviation (1.4826 makes it consistent for normally distributed data). One wild day in the baseline moves neither.
- **Scale**: orders, net sales and average order value change multiplicatively (a busy day is busier in proportion),
  and are bounded at zero, so their z-score is taken on the **natural log** of the values (baseline days with a zero
  value take no part there). Measured on the planted fixture: on the plain scale a store whose daily sales vary by
  about 30% can never reach z 3.5 even at a 100% drop (the median is under 3.5 spreads from zero); on the log scale a
  drop to 20% of normal is z about -8. A value of zero on a log scale is beyond any threshold. The discount share is
  a proportion and is compared on its plain scale.
- **Robust z-score**: `(value - centre) / spread` on that scale. When the spread is zero (the baseline did not vary),
  the percentage threshold alone decides and the text says so. Equal baseline values have a spread of exactly zero
  (compared as raw values, before any log; two equal middle values are their own median), and a spread below
  `1e-12` is zero (gremlin flat_store_500: a flat store's log-scale spread used to come out as rounding residue,
  about 1e-49, giving a z of about 1e49 and a 500). Bounded so, every z-score is below 1e15. The text says "did not
  vary" only when the baseline values were exactly equal; a real spread under the tolerance (cents at about $1e11 a
  day) is worded "varied by less than a robust spread of 1e-12" (gremlin round 2 spread_tolerance).
- **Two thresholds, both required** (except RA-4): the change must be material (a percentage) AND unusual for this
  store (the z-score). The percentage alone would flag every routine swing of a small store; the z-score alone would
  flag tiny moves of a very steady one.
- **Same-weekday check (every rule; tester LM-3)**: the percentage change must ALSO hold against the median of the
  same weekday in the baseline (at least 2 such days must have the metric, else the day is not judged). Four quiet
  Sundays in a 28-day window move neither the median nor the MAD, so without this every quiet Sunday was flagged
  (measured: 14 findings on a perfectly regular store); with it, a weekly rhythm (quiet Sundays, a weekly sale day,
  bigger weekend baskets) is never a finding, while a Sunday far below the store's usual Sunday still is.
- **Episodes**: consecutive days on which one rule fired in one direction are one finding (`period_label` = the first
  day; the text names the whole run and the most extreme day). A three-day outage is one finding, not three.

All arithmetic is `Decimal` (money sums exact in cents; ratios and logs at 50 significant digits).

## Rules

| Rule | Finding `entity_id` / `methodology_id` | Fires on day D when | Guards |
|---|---|---|---|
| RA-1 net sales drop | `store-daily-net-sales` / `ra_net_sales_drop` | net sales <= median x (100 - `drop_min_percent`)% AND <= same-weekday median x the same AND log z <= -`z` | baseline median orders >= `min_baseline_median_orders`; at least `min_baseline_days` baseline days with sales; D has at most 10% of its counted orders without an exact amount |
| RA-2 orders drop | `store-daily-orders` / `ra_orders_drop` | orders <= median x (100 - `drop_min_percent`)% AND <= same-weekday median x the same AND log z <= -`z` | baseline median orders >= `min_baseline_median_orders` |
| RA-3 average order value shift (both ways) | `store-average-order-value` / `ra_aov_shift` | AOV moved >= `aov_min_change_percent`% from the median AND, the same way, from the same-weekday median AND log abs z >= `z` | D has >= `aov_min_orders` exact orders; baseline median orders >= `aov_min_orders`; baseline = days with >= `aov_min_orders` exact orders, at least `min_baseline_days` of them |
| RA-4 zero orders on a normally active day | `store-zero-order-day` / `ra_zero_orders` | no counted orders on D | the empty days just before D (the same outage) are not baseline; at least `min_baseline_days` remain; the store had orders on **every same weekday** in them; their median day >= `zero_min_baseline_median_orders` orders. RA-1/2/3/5 are not evaluated on an empty day |
| RA-5 discount share spike | `store-discount-share` / `ra_discount_share` | share >= median + `discount_share_min_increase_points` points AND >= same-weekday median + the same AND z >= `z` | D has gross sales and >= `min_baseline_median_orders` exact orders; baseline median orders >= that; at least `min_baseline_days` baseline days with sales |

Revenue and order **spikes** are not reported: a busy day is not a leak. An AOV rise is reported (RA-3 is two-way, as
asked) because unusually large baskets can be a pricing or quantity error, and the text says both readings.

Every finding: `leak_category` `revenue_anomaly` (new, see Q-M1), `entity_type` `platform` (the store as a whole; no
new entity type, so orchestrator-go's ledger record check accepts it unchanged), `customer_id` `not-collected`,
`period_label` the episode's first day (`YYYY-MM-DD`). Different rules have different `entity_id`s, so the
correlation check never mistakes two of this check's findings for a double count.

## Thresholds (request field `rules`; all integers; defaults and why)

| Field | Default | Range | Why this default |
|---|---|---|---|
| `baseline_days` | 28 | 14-90 | four whole weeks: every weekday appears four times (the same-weekday check needs at least two, so under 14 is refused: tester LM-5) |
| `min_baseline_days` | 14 | 14-90, <= `baseline_days` | two whole weeks; a median of fewer days is one week's pattern, and the same-weekday check needs two of each weekday |
| `z_threshold_tenths` | 35 (3.5) | 20-100 | the cut-off Iglewicz and Hoaglin recommend for the MAD-based modified z-score (recalled, not re-checked tonight: **unverified, needs a docs check**); about 1 in 4,000 days one-sided for normal data |
| `drop_min_percent` | 30 | 5-95 | a smaller drop is routine day-to-day for small stores (assumption from the fixture's own 15-30% swings; tune per client) |
| `min_baseline_median_orders` | 5 | 1-100,000 | below about 5 orders a day chance alone moves a day by 30% or more (Poisson with mean 5: 3 or fewer orders about 27% of days) |
| `aov_min_change_percent` | 25 | 5-500 | an average of 10+ orders that moved a quarter is outside normal basket mix |
| `aov_min_orders` | 10 | 1-100,000 | an average of fewer orders is one or two baskets |
| `zero_min_baseline_median_orders` | 8 | 1-100,000 | Poisson with mean 8 is empty on about 0.034% of days (e^-8), about 1 in 3,000 |
| `discount_share_min_increase_points` | 10 | 1-100 | ten points of gross going to discounts is a material change for any margin |

Unknown fields, out-of-range values and `min_baseline_days > baseline_days` are 422.

## False positives and how each is handled

| Case | Handling |
|---|---|
| Holidays (Thanksgiving, Christmas closures, a quiet holiday Monday) | NOT recognised: reported (a holiday drop is a real change; the text lists holidays as a possible cause). No holiday calendar is built in: which holidays matter is per store and per country. A store closed every Christmas will be flagged on it. |
| Launches, sales, influencer spikes | spikes are not reported (RA-1/RA-2 are drops only). A planned sale raises the discount share (RA-5 fires) and may lower AOV (RA-3): stated as possible causes in the text. The day after a big launch is judged against a baseline the launch hardly moves (median). |
| Low-volume stores | RA-1/2/3/5 need a baseline median of 5+ orders a day (AOV: 10+); RA-4 needs 8+. A store below these gets no finding at all from those rules, rather than noise. |
| Stores closed on certain weekdays (B2B, Sunday closure) | RA-4 needs orders on every same weekday in the baseline, so a regular closed day is never flagged; the log baseline ignores the zero days. |
| Weekly rhythm (quiet Sundays, a weekly sale day, bigger weekend baskets) | every rule's change must also hold against the same weekday's median (LM-3), so a regular pattern is never flagged. A weekday with fewer than 2 baseline days that have the metric is not judged. |
| A previous outage in the baseline | the median and MAD barely move; RA-4 still fires on a later empty day of a weekday that had orders. The days of the current outage are not used as its own baseline. |
| A sustained level change (the store got smaller) | fires for the first days, then stops once half the baseline is at the new level (about two weeks): one episode, not a daily alarm forever. |
| Orders left out of the read (test, cancelled, voided, expired, non-USD) | not counted; an all-cancelled day can show as zero orders: RA-4's text gives how many orders were placed but not counted. |
| Read cut short at the order cap | only days after the oldest order read are judged (`complete_from`); older days are not read, never "zero". |
| A read that lets no day be judged (tester LM-2, LM-4) | `days_judged` counts the days the rules' own rolling guards let through (history, and the baseline median orders each rule needs: RA-4 on an empty day, the others otherwise), so the note always agrees with the findings. Fewer complete days than `min_baseline_days` + 1 (`too_few_complete_days`) or no day with a busy enough baseline (`low_volume`): the check is NOT COVERED with the reason, and the report says it judged no store day. Never a clean zero. |
| Partial days (first day of the window, today) | never judged. |
| Wrong or missing registered time zone | days are UTC (said in the report and in every finding); a wrong zone shifts orders across days and can make an evening look like a drop: register the zone. |
| Daylight-saving days | one day each (23 or 25 hours), not scaled. |
| A day's money not exact for many orders (edited orders) | RA-1 skips a day with more than 10% of counted orders without an exact amount; RA-3/RA-5 use the exact orders only. |

## Coverage note (what the report states)

At sync, with the default rules, the connector records in `coverage.revenue`: `complete_from`, `store_timezone`,
`timezone_source`, `timezone_resolved`, `complete_days`, `days_judged` (days the rules' own guards can judge, LM-4),
`median_orders_per_day` (over the whole read, for the reader), `min_history_days`,
`min_median_orders`, `reason_not_judged` (null, `too_few_complete_days`, `low_volume`, `timezone_malformed`,
`timezone_unresolved` or `revenue_records_unusable`) plus
the record counts. The check is listed as covered only when the zone resolves and at least one store day can be
judged; otherwise NOT COVERED with a reason in plain words. The report's line says how many store days were judged
and in which zone. (A caller that passes stricter `rules` to the detect route can judge fewer days than the note says;
orchestrator-go will use the defaults.)

**Order-cap limit.** The connector reads at most 1,000 orders (`HARD_MAX_ORDERS`, ADR 0020). Judging one day needs
`min_baseline_days` + 1 = 15 complete days, so a store above about 60-66 orders a day is never judged: it is reported
NOT COVERED ("only N complete store days were read (the read stopped at the max orders limit)"), not clean. Judging
large stores needs daily aggregates instead of orders (ShopifyQL, a new scope) or a higher cap: both are ADR 0020
decisions for Andre (Q-M6).

## Proposed, not built

| Signal | Why not built | What it needs |
|---|---|---|
| **Conversion rate** (orders / sessions) | **PROPOSED, needs a data source.** The connector reads no sessions or visits: orders alone cannot tell "fewer visitors" from "visitors stopped buying". | A sessions source: Shopify Analytics (ShopifyQL `sessions` dataset; scope believed to be `read_reports`; **unverified: needs a docs check**) or the client's web analytics. A new scope means an ADR 0020 amendment approved by Andre. |
| The shop's own time zone | it is a field the connector does not ask for | `shop { ianaTimezone }` in `PREFLIGHT_QUERY` (a query change; believed to need no new scope; **unverified: needs a docs check**), replacing the registration field |
| Revenue including tax and shipping, net of refunds by refund date | not fetched | `Order.currentTotalPriceSet`, `refunds { createdAt totalRefundedSet }` (query changes under `read_orders`; **unverified**) |
| Holiday calendar | per store and country; a fixed list would be wrong for many clients | a per-client calendar in the registration, approved by Andre |
| A MODELED dollar range for a drop | a counterfactual, not an observation | Andre's decision on whether any figure belongs on an anomaly |

## Unverified (needs a docs check; no web access tonight)

- The Iglewicz-Hoaglin 3.5 cut-off for the modified z-score (recalled).
- `shop.ianaTimezone`, ShopifyQL sessions and the `read_reports` scope (recalled field and scope names).
- That `python:3.12-slim` (detection-py's Dockerfile base) ships the tz database `zoneinfo` needs. If it does not, a
  registered zone other than `UTC` resolves to nothing and the check reports itself NOT COVERED for that client
  (fail closed); `UTC` works without it.
