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
| `lines[]` | `lineItems`: `sku`, `quantity`, `currentQuantity`, `originalUnitPriceSet.shopMoney`; `line_discount_usd` = the sum of the line's `discountAllocations[].allocatedAmountSet.shopMoney` (already fetched for the discount agents) |
| `codes[]` | `discountApplications` of type `DiscountCodeApplication`: `code` (case-insensitive, de-duplicated) |

What the brief listed that is **not** fetched: the order's **customer**. The connector forbids it (ADR 0020 S11,
`FORBIDDEN_FIELDS`), and every order carries `customer_id = "not-collected"`. Repeat refunders are therefore not
built (see "Needs a query change").

Left out of the records, and counted in `coverage.refunds.left_out`: test orders, an extra identical copy of an order
read twice (`duplicate_in_read`; the store sync's order view collapses it, docs/rr/contracts/order-identity.md), non-USD orders or money the connector cannot read exactly, and records the schema
refuses (a line whose recorded discounts exceed its value is `schema_refused`; a non-USD allocation is
`money_format_or_currency`). When any order's copies in one read disagree (`order_copies_conflict`), the check is NOT
COVERED for that read and the snapshot carries no refund records: its rates compare an order with the rest of the store,
so leaving the order out could raise another figure (Dec 11 2026). Kept but marked: an order with more line items (50) or discount applications (10) than one page holds has
`lines_complete` / `codes_complete` false and that list empty, never cut.

Semantics relied on, **unverified tonight (no web; needs a docs check)**: `currentQuantity` is "the number of units
ordered, excluding refunded and removed units" (the connector's own comment in `shopify_models.py` says so), so on an
unedited order `quantity - currentQuantity` is the units refunded; a refund issued as a plain amount, with no line
selected, leaves `currentQuantity` unchanged; and a line's `discountAllocations` cover the whole line, refunded units
included (the connector's comment on `LineItemNode` says so), so a line's net paid value is quantity x original price
minus their sum.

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
- Evidence: **ESTIMATED**, labels attributed/low, cause UNCERTAIN. Figure = (money refunded for the SKU's units) x
  (rate - baseline) / rate: the refunds above what the rest-of-store rate would have given.
- Which money is the SKU's (AEGIS fix round 2): the connector reads only each order's refunded total, not what was
  refunded per line (no `refundLineItems`). So an order's money is credited to a SKU **only when that is
  unambiguous**: every unit taken off the order is of that one named SKU, and the refund lies between what those
  units were paid (their **net paid price**: original price minus the line's recorded discounts; less a cent per
  unit for rounding) and that plus the tax share of the R2 allowance (12%). The SKU is then credited with the
  smaller of the two. Units taken off with nothing refunded (an exchange) are credited $0. Every other order
  credits nothing and is counted, with its reason (a short label), in the finding's text as "not in any figure":
  units of more than one SKU (or an unnamed line) taken off; a refund below what the units were paid (a partial refund, or an exchange
  plus another refund such as shipping); a refund above their price plus tax (shipping or other money in the same
  refund); free units. Round 1 scaled all units against the order's whole refund, which credited an exchanged SKU
  with money refunded for another line ($361.29 against $0.00) or for shipping ($147.50 against $0.00).
- Rounding: the figure is cent-quantized half-up once but never above the SKU's credited money rounded down to the
  cent; with each order credited to one SKU at most, the R1 figures together never exceed the money refunded.
- Assumption (stated in the finding): the SKU would refund at the rest of the store's rate. **UNKNOWN** (no figure)
  when no money can be credited (nothing refunded, or nothing attributable; the text says which) or the value is
  beyond the money range. The figure is a floor when some orders are not attributable.
- False positives: a product recall or a known defect the store is already handling; a deliberately lenient policy
  on one product (try-on, sizing); a wholesale customer returning a bulk order; seasonal items returned after an
  event. Test orders are already out.

### R2 `refund_over_items`: refund above the order's item value plus an allowance

- Input: any order (cancelled included) with complete lines, not edited, with a refund.
- Rule: refunded > item value + allowance, where allowance = `over_refund_allowance_usd` ($90.00) **plus** item
  value x `over_refund_allowance_pct` (12) / 100. The allowance stands for the shipping and tax the connector does
  not read, so it is a sum: shipping is a charge per order (the fixed part) and sales tax is a share of the items (the
  percent part).
- Why these defaults (AEGIS fix round 1; was max($50.00, 20%)): the AEGIS grid of 770 legitimate full refunds
  (items $10-$1,000 + shipping $0-$89.99 + sales tax on items 0-11.5%) flagged 130 as over-refunds ($3,399.85) under
  the old allowance, all of them express or freight shipping. $90.00 covers shipping up to $89.99; 12% covers US
  combined sales tax up to 11.5% plus its half-up rounding to the cent. Under them a full refund of items + shipping
  <= $90.00 + tax <= 12% is never flagged, at any item value (the grid gives 0 flags; test
  `test_aegis_r2_full_refunds_with_tax_to_11_5_and_shipping_to_89_99_are_never_flagged`). The cost: an over-refund
  smaller than $90 + 12% is not seen. Both parts stay configurable per request (`rules`). Question RQ-2 below.
- Entity: `order`.
- Evidence: **ESTIMATED**, labels attributed/medium, cause NAMED. Figure = refunded - item value - allowance: a
  floor of the over-refund only if shipping and tax were at most the allowance (stated in the finding).
- Why not "refund above the amount paid": the paid amount is not read (see "Needs a query change"). Item value is
  before discounts, so it is higher than what was paid: the rule is conservative.
- False positives: shipping above $90.00 (freight, express international), sales tax above 12% or tax on shipping
  on a large order, duties, tips or gift cards refunded through the order, a refund that deliberately compensates beyond the order (a goodwill gesture recorded as a refund).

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
- Evidence: **UNKNOWN**, no figure, cause UNCERTAIN (AEGIS fix round 1; was OBSERVED with the refunded total). The
  finding is kept as an observation, "refund with no units returned", with no dollar amount in its text. Why no
  figure: the order's shipping charge is not read in this lane, and a refund with no unit returned cannot be told
  apart from a shipping refund (the AEGIS grid of 140 shipping-only refunds had 18 marked OBSERVED, every one a
  $29.99+ shipping refund on a $10-$150 order). OBSERVED would claim money was lost that may only be shipping given
  back. Question RQ-1 below.
- False positives: a shipping-only refund (the reason it has no figure), a price adjustment after a sale, a refund
  recorded as an amount when the item did come back (the store did not select the line).

### Dollar figures, all rules

Decimal only (`zbm_schema.money`). Figures of different evidence classes are never added: the report keeps its
OBSERVED, ESTIMATED and MODELED columns apart; this check fills only ESTIMATED (R1, R2), and R3 and R4 have no figure.
**The figures together never exceed the money refunded** (tested on a seeded grid with known per-line truth): an
order's money is credited to one SKU at most, never above that order's refund, and an R1 figure is at most its
credited money rounded down to the cent. R2 is rounded down to the cent (the allowance shown is rounded up, so the
text's arithmetic still holds). R1 and R2 never use the same order: R1 credits an order only when its refund is at
most the units' price plus 12%, which is never above the item value plus the R2 allowance. R4 orders have no
refunded units, so they are not in R1.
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
- The NOT COVERED note itself adds a few hundred bytes (421 on the planted fixture). AEGIS fix round 1: the drop
  decision sizes the note too. When even the note does not fit, the snapshot served is byte-for-byte the switch-off
  one (the check is then not listed in the coverage note at all, so the report has no row for it: absent, never
  shown as covered), and the `rr_store_read_completed` ledger event's `refunds` counts carry both
  `records_dropped` and `coverage_note_dropped: snapshot_size_limit`. Turning the switch on can therefore never fail
  a sync that the switch-off sync would pass.
- `GET /stores/{client_id}/status` has a `refund_checks: true` key only when the switch is on; off, its keys are
  exactly main's.
- Multi-currency stores: only USD orders are read.

## Worked example (the planted fixture)

`services/detection-py/tests/_refund_fixtures.py` `planted()`, worked by hand:

- Units on captured, uncancelled, unedited, complete orders: MUG-01 100 (2 refunded), LAMP-9 25 (10), SOCK-3 80 (10),
  PLATE-4 2 (0), BOWL-6 1 (1), GIFT-BOX 1 (1), CHAIR-7 1 (0), RARE-1 3 (3): 213 units, 27 refunded.
- R1 LAMP-9: 10/25 = 40% vs 17/188 = 9.0% (>= 3x and >= 10 points). Each refunded unit was paid $80.00 (no
  discount) and $80.00 was refunded on its order, so the money refunded for the units is $800.00. Figure = $800.00 x
  (1 - (17/188)/(10/25)) = $800.00 x 1455/1880 = **est. $619.15** (unchanged by AEGIS fix round 1). SOCK-3 12.5% vs
  12.8%: no. RARE-1: 3 units, under 20: no.
- R3 SPRING50: 10 of 20 orders refunded (50%) vs 18 of 132 without it (13.6%): flagged, no figure.
- R2 GIFT-BOX order 5151: $140.00 refunded on $40.00 of items, allowance $90.00 + $4.80: **est. $5.20** (was $50.00
  under the old allowance). Cancelled CANDLE-5 order 5152: $120.00 on $30.00 is under $30.00 + $93.60: no finding
  (was est. $40.00). BOWL-6 ($150.00 on $100.00, allowance $102.00): no.
- R4 CHAIR-7 order 5153: a refund, no unit refunded, item value $200.00 (threshold $100.00): flagged, **UNKNOWN, no
  figure** (was $150.00 OBSERVED). PLATE-4 ($10.00 on $100.00): under the share: no.
- Report row: 4 findings, OBSERVED none, ESTIMATED $624.35, 2 without a figure (was 5 findings, $150.00 OBSERVED,
  $709.15 ESTIMATED, 1 without a figure).
- Left out: one test order, one CAD order. The order whose lines did not fit one page (BULK-2, $500.00 refunded) gets
  no R2 (no item value).

`clean()` gives zero findings.

## Questions for Andre (AEGIS fix round 1)

- **RQ-1 (R4 evidence class).** R4 is UNKNOWN with no figure because a refund with no unit returned cannot be told
  apart from a shipping refund without the order's shipping amount. OBSERVED (refund minus the shipping charged)
  would need `Order.totalShippingPriceSet` or `shippingLines`, which Lane N's shipping read behind its own switch could
  supply later. Should R4 take a figure from Lane N's data once that lane is approved, or stay a figure-less
  observation?
- **RQ-2 (R2 allowance).** The default allowance is now $90.00 + 12% of the item value, chosen so that no
  legitimate full refund with shipping up to $89.99 and sales tax up to 11.5% is flagged. Over-refunds smaller than
  that are not seen. Is $89.99 the right shipping ceiling for the stores ZBM serves, or should a store's own
  shipping rates (or the shipping and tax fields in "Needs a query change") set it per store? AEGIS measured the
  cost (round 2, 540-case grid of real over-refunds on top of legitimate full refunds): the rule hides $27,720.00 of
  $48,183.51 (round-1 rule: $18,214.23), and a duplicate full refund on an order of $50 or less is never flagged.
  Alternative, measured by the same formulas: flag any refund above the order's total (needs the order total, a
  query field outside this lane, which could sit behind the default-off switch): 0 false flags on the 770 legitimate
  refunds, $0.00 hidden on the 540 cases. Not changed without Andre's decision.
- **RQ-3 (body limit) — APPROVED by Andre 2026-12-09: 37 MiB.** Carrying each line's discount adds one money field per line, so the detect route's
  computed worst-case body (1,000 orders x 50 lines) is 37 MiB, above the 35 MiB that
  `tests/test_request_limits.py::test_limits_are_the_documented_values` pins for the service. That test is not
  edited: it needs Andre's approval (37 MiB), or ASCII-only SKUs in refund records. One discount total per order
  (option C) was checked in round 2 and **not built**: an attributable order may keep other discounted lines, and
  one total cannot say how much of it was on the units taken off, so R1's net price would no longer be exact.
