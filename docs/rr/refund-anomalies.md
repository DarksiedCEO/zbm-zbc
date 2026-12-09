# Refund anomalies (`refund-anomalies-v1`), Lane J, Dec 8 2026

Read-only Revenue Recovery check: refunds that are out of line with the store's own order records. It runs on the
refund records a store snapshot carries when detection-py is started with `RR_STORE_REFUND_CHECKS_ENABLED=1`
(default **off**; off, the snapshot is byte-for-byte what it was before this lane).

Code: `services/detection-py/src/agents/refund_anomalies.py` (rules), `src/store_connector/refunds.py` (records),
`src/zbm_schema/refunds.py` (record and rule models). Route: `POST /agents/refund-anomalies/detect`.
Wiring: `docs/rr/wiring-lane-j.md`.

## Inputs (no new scope, no new query field: ADR 0020)

Every input is already selected by `ORDERS_QUERY` (`store_connector/shopify_models.py`, API 2026-10, `read_orders`):

| Record field | Shopify field |
|---|---|
| `order_id` | `legacyResourceId` (as `shopify-order-<id>`) |
| `placed_at` | `createdAt` |
| `financial_status` | `displayFinancialStatus`, lower-cased (`unknown` when null) |
| `cancelled` | `cancelledAt` is set |
| `edited` | `edited` |
| `refunded_usd` | `totalRefundedSet.shopMoney` (USD only, at most two decimals) |
| `lines[]` | `lineItems`: `sku`, `quantity`, `currentQuantity`, `originalUnitPriceSet.shopMoney` |
| `codes[]` | `discountApplications` of type `DiscountCodeApplication`: `code` (case-insensitive, de-duplicated) |

What the brief listed that is **not** fetched: the order's **customer**. The connector forbids it (ADR 0020 S11,
`FORBIDDEN_FIELDS`), and every order carries `customer_id = "not-collected"`. Repeat refunders are therefore not
built (see "Needs a query change").

Left out of the records, and counted in `coverage.refunds.left_out`: test orders, a second copy of an order read
twice (the first copy decides), non-USD orders or money the connector cannot read exactly, and records the schema
refuses. Kept but marked: an order with more line items (50) or discount applications (10) than one page holds has
`lines_complete` / `codes_complete` false and that list empty, never cut.

Semantics relied on, **unverified tonight (no web; needs a docs check)**: `currentQuantity` is "the number of units
ordered, excluding refunded and removed units" (the connector's own comment in `shopify_models.py` says so), so on an
unedited order `quantity - currentQuantity` is the units refunded; and a refund issued as a plain amount, with no line
selected, leaves `currentQuantity` unchanged.

## Rules

Common terms. **Captured** order: financial status `paid`, `partially_paid`, `partially_refunded` or `refunded`.
**Item value**: the sum over lines of quantity x original unit price (before discounts, tax and shipping). **Rate
outlier**: a rate at least `rate_ratio_pct` percent of the baseline (default 300, i.e. 3x) AND at least
`rate_min_gap_points` percentage points above it (default 10). Both are needed: 3x alone flags 0.3% vs 0.1%; 10
points alone flags 60% vs 50% in a store where everything is returned. Rates are compared as exact fractions; the
percentages in the text are display only.

An order gets at most one finding (R2 before R4); one finding id per entity (zbm_schema identity).

### R1 `refund_sku_rate`: one SKU's refunded-unit rate far above the rest of the store's

- Input: captured, uncancelled, unedited orders with complete lines; lines with a SKU (lines without one count in the
  baseline only).
- Rule: for each SKU, units sold = sum of `quantity`, units refunded = sum of `quantity - currentQuantity`. Baseline =
  the same rate over every other unit the store sold. Flag when units sold >= `sku_min_units_sold` (20), units
  refunded >= `sku_min_units_refunded` (5), baseline units >= `sku_baseline_min_units` (50), and the rate is an
  outlier.
- Defaults: 20 units / 5 refunds keeps one unlucky week of a slow SKU from being called a pattern (5 of 20 is 25%:
  below that a single customer's bulk return can make the rate); 50 baseline units so the baseline itself is not one
  or two orders.
- Entity: `sku` (the SKU text when it is a valid identifier, else `sha256-<40 hex>` of it; the text is in the cause).
- Evidence: **ESTIMATED**, labels attributed/low, cause UNCERTAIN. Figure = (refunded units x their original unit
  price) x (rate - baseline) / rate: the refunds above what the rest-of-store rate would have given. Assumption
  (stated in the finding): the SKU would refund at the rest of the store's rate. **UNKNOWN** (no figure) when that
  value is zero or beyond the money range.
- False positives: a product recall or a known defect the store is already handling; a deliberately lenient policy
  on one product (try-on, sizing); a wholesale customer returning a bulk order; seasonal items returned after an
  event. Test orders are already out.

### R2 `refund_over_items`: refund above the order's item value plus an allowance

- Input: any order (cancelled included) with complete lines, not edited, with a refund.
- Rule: refunded > item value + allowance, where allowance = max(`over_refund_allowance_usd` ($50.00),
  item value x `over_refund_allowance_pct` (20) / 100). The allowance stands for the shipping and tax the connector
  does not read: US combined sales tax tops out near 11.5%, so 20% covers tax plus ordinary shipping on a mid-size
  order, and $50 covers shipping on a small one.
- Entity: `order`.
- Evidence: **ESTIMATED**, labels attributed/medium, cause NAMED. Figure = refunded - item value - allowance: a
  floor of the over-refund only if shipping and tax were at most the allowance (stated in the finding).
- Why not "refund above the amount paid": the paid amount is not read (see "Needs a query change"). Item value is
  before discounts, so it is higher than what was paid: the rule is conservative.
- False positives: very high shipping (freight, express international), duties, tips or gift cards refunded through
  the order, a refund that deliberately compensates beyond the order (a goodwill gesture recorded as a refund).

### R3 `refund_code_rate`: refunds concentrated on a discount code

- Input: captured, uncancelled orders with complete codes.
- Rule: for each code (case-insensitive), orders with it that have any refund over orders with it; baseline = the same
  rate over orders without that code. Flag when orders >= `code_min_orders` (20), refunded orders >=
  `code_min_refunded_orders` (5), baseline orders >= `code_baseline_min_orders` (50), and the rate is an outlier.
  Defaults follow R1's reasoning at the order level.
- Entity: `discount_code` (case-folded code, or its hash). The cause shows the code as written.
- Evidence: **UNKNOWN**, no figure, cause UNCERTAIN. The refunds on those orders are the same money R1 and R2 may
  already count; giving R3 a figure would put the same dollars in this check's ESTIMATED column twice.
- False positives: a code given as an apology to customers who already had a problem (their orders refund more by
  construction); a promotion on a product with a high but known return rate (apparel sizing).

### R4 `refund_no_units`: a large refund with no unit refunded

- Input: captured, uncancelled, unedited orders with complete lines, a positive item value and a refund.
- Rule: every line's `currentQuantity` equals its `quantity` (no unit refunded or removed) and refunded >= max(
  `kept_items_min_usd` ($25.00), item value x `kept_items_min_share_pct` (50) / 100). Half the item value is far more
  than a shipping refund or a typical price-match; $25 keeps small-ticket noise out.
- Entity: `order`.
- Evidence: **OBSERVED**, labels observed/low, cause UNCERTAIN. Figure = the refunded total, read off the order
  (exact). What is observed is "this money went back and, by the store's records, every item stayed"; whether that
  was a leak (an item kept after a complaint, a refund without a return) or a decision (a goodwill credit) is not in
  the data, which is why the confidence is low and the cause uncertain.
- False positives: a shipping-only refund on a cheap order (below the share it is not flagged), a price adjustment
  after a sale, a refund recorded as an amount when the item did come back (the store did not select the line).

### Dollar figures, all rules

Decimal only (`zbm_schema.money`), cent-quantized half-up once per figure. Figures of different evidence classes are
never added: the report puts OBSERVED (R4) and ESTIMATED (R1, R2) in separate columns, R3 has none. R1 and R2 do not
count the same dollars (R1 counts refunded units at their price, never more than an order's item value; R2 counts
only what lies above item value plus the allowance), and R4 orders have no refunded units, so they are not in R1.
No yearly projection is made for this check (`rr_report.NO_PROJECTION_AGENTS`): an outlier in one window is not a
rate the store keeps.

### Thresholds

All thresholds are fields of `RefundAnomalyRules` (`zbm_schema/refunds.py`) and can be sent per request as
`rules` on the detect route; anything outside their bounds is a 422. orchestrator-go does not send `rules` (the
defaults apply).

## Needs a query change (PROPOSED, not built)

Each needs an ADR 0020 amendment (Andre's approval) before anything is read. Field names are from memory and
**unverified tonight (no web; needs a docs check)**.

| Signal | What it needs | Why |
|---|---|---|
| Repeat refunders (one customer, many refunds in a window) | `Order.customer { id }` | Protected customer data (Level 2 review); ADR 0020 S11 forbids it today. A hashed id stored in the snapshot would be enough. |
| Refund above the amount actually paid (R2 exact, OBSERVED) | `Order.totalReceivedSet` or `netPaymentSet`, `totalShippingPriceSet`, `totalTaxSet` | Turns R2's allowance into exact arithmetic. Query change only, under `read_orders`. |
| Refund timing (refund soon after a cancellation, before fulfilment, or long after delivery) | `Order.refunds { createdAt totalRefundedSet }`, `Order.fulfillments { createdAt deliveredAt }` (`read_fulfillments` may be needed) | The brief's "refunds shortly after delivery-free cancellations": the records hold no refund or delivery time. |
| Return reasons, restocked vs not restocked | `Order.returns` / `refunds { refundLineItems { restockType } }` (`read_returns` may be needed) | Separates "refunded and returned" from "refunded, kept" at the unit level (R4 today works only at the order level). |
| Refunds of orders older than the read window | a window over refund dates, not order creation dates | Today a refund issued this month on an order older than the lookback is not seen. |

## Known limits

- The window is the orders read (creation date within the lookback), not refund dates; a refund recorded on an older
  order is outside it, and a recent order may still be refunded after the read.
- Snapshot size: with the switch on, the snapshot also carries one record per order read (at most 1,000, up to 50
  lines each). If the records would push the snapshot over its 7 MiB cap (about 48 lines per order on average at
  1,000 orders), they are dropped whole: `refund-anomalies-v1` is listed NOT COVERED with the reason, the coverage
  note's `refunds` counts carry `records_dropped: snapshot_size_limit`, and the other checks keep their data (RF-2,
  tester round 2). Nothing partial is served: the records are all there or none are.
- Multi-currency stores: only USD orders are read.

## Worked example (the planted fixture)

`services/detection-py/tests/_refund_fixtures.py` `planted()`, worked by hand:

- Units on captured, uncancelled, unedited, complete orders: MUG-01 100 (2 refunded), LAMP-9 25 (10), SOCK-3 80 (10),
  PLATE-4 2 (0), BOWL-6 1 (1), GIFT-BOX 1 (1), CHAIR-7 1 (0), RARE-1 3 (3): 213 units, 27 refunded.
- R1 LAMP-9: 10/25 = 40% vs 17/188 = 9.0% (>= 3x and >= 10 points). Figure = 10 x $80.00 x (1 - (17/188)/(10/25)) =
  $800.00 x 1455/1880 = **est. $619.15**. SOCK-3 12.5% vs 12.8%: no. RARE-1: 3 units, under 20: no.
- R3 SPRING50: 10 of 20 orders refunded (50%) vs 18 of 132 without it (13.6%): flagged, no figure.
- R2 GIFT-BOX order 5151: $140.00 refunded on $40.00 of items, allowance $50.00: **est. $50.00**. Cancelled CANDLE-5
  order 5152: $120.00 on $30.00: **est. $40.00**. BOWL-6 ($150.00 on $100.00, exactly at the allowance): no.
- R4 CHAIR-7 order 5153: $150.00 refunded, no unit refunded, item value $200.00 (threshold $100.00): **$150.00
  OBSERVED**. PLATE-4 ($10.00 on $100.00): under the share: no.
- Left out: one test order, one CAD order. The order whose lines did not fit one page (BULK-2, $500.00 refunded) gets
  no R2 (no item value).

`clean()` gives zero findings.
