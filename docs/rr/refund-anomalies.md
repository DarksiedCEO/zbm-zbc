# Refund anomalies (`refund-anomalies-v1`), Lane J, Dec 8 2026

Read-only Revenue Recovery check: refunds that are out of line with the store's own order records. It runs on the
refund records a store snapshot carries when detection-py is started with `RR_STORE_REFUND_CHECKS_ENABLED=1`
(default **off**; off, the snapshot is byte-for-byte what it was before this lane).

Code: `services/detection-py/src/agents/refund_anomalies.py` (rules), `src/store_connector/refunds.py` (records),
`src/zbm_schema/refunds.py` (record and rule models). Route: `POST /agents/refund-anomalies/detect`.
Wiring: `docs/rr/wiring-lane-j.md`.

**Dec 9 2026, AEGIS fix round 4 (eng-leak-38):** Andre approved (voice, "yes on everything") the ADR 0020 amendment
`docs/adr/0020-amendment-2026-12-09-refund-lines-and-order-total.md`: with the switch on, the orders are read with
`ORDERS_QUERY_REFUNDS`, which adds the order's total and the refund lines' amounts (read-only, no new scope, no
customer). R1 now credits a SKU from its own refund lines only; R2 compares the refund with the order total. Off,
the connector sends exactly main's `ORDERS_QUERY` and the snapshot is byte-for-byte main's.
**Dec 11 2026 (eng-leak-40):** two more reads Andre approved on Dec 9 2026 (voice), recorded in the ADR amendment's
sections "RQ-4" and "Customer matching": each refund's **order adjustments** (amount only; a kept restocking fee or
discrepancy is taken off the refund lines, so it is never credited to a SKU) inside the refund form, and the order's
**customer id only**, behind its own default-off switch `RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED`, kept as a keyed
HMAC-SHA-256 and used only by R1's same-customer step (it can only lower or remove a figure). Customer switch off: the
requests and the snapshot are exactly those of the refund switch alone.

## Inputs (no new scope; two read-only fields added by the Dec 9 2026 amendment, switch on only)

From `ORDERS_QUERY` (`store_connector/shopify_models.py`, API 2026-10, `read_orders`):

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

Added by `ORDERS_QUERY_REFUNDS` (the amendment; field names **UNVERIFIED**, docs check listed there):

| Record field | Shopify field |
|---|---|
| `order_total_usd` | `totalPriceSet.shopMoney` (USD only; empty when not readable) |
| `lines[].refunded_subtotal_usd` | the sum of `refunds[].refundLineItems[].subtotalSet.shopMoney` whose `lineItem.id` is this line's `id` (`lineItems.nodes.id`, read only to match them) |
| `refund_lines_read` | true only when every refund line of the order was read and used: fewer than 5 refunds (`refunds(first: 5)`), no refund line page cut (`refundLineItems(first: 25)`), no order adjustment page cut (`orderAdjustments(first: 10)`), each amount in USD and whole cents, each refund line naming one of the order's lines (ids unique), and the order's lines complete. Otherwise false and no line carries the amount (never a partial sum). |
| (RQ-4, Dec 11 2026) `lines[].refunded_subtotal_usd` is net of adjustments | per refund, the absolute amounts of `refunds[].orderAdjustments[].amountSet.shopMoney` are taken off **every** refund line of that refund, each floored at $0.00, before the sum above |
| `refund_adjustments_usd` | the adjustments so taken off (refunds with at least one refund line), disclosure only; absent when none |
| (AEGIS p61, Dec 11 2026) `refund_adjustment_lines` | per line that adjustments took money off: `{"line": index, "usd": amount}`, the amount the $0.00 floor let them take (`min(refund line subtotal, that refund's adjustments)`, summed over refunds); ascending, at most 4 lines (the detect route's approved 40 MiB body limit holds no more). Present (possibly empty) with `refund_adjustments_usd`; absent when more than 4 lines bore adjustments (each SKU's finding then says the amount off its lines was not recorded). (eng-leak-47 round 5, AEGIS rt-revenant p102 / p106) The schema refuses only shapes no connector version ever wrote: indexes that are not ascending, distinct indexes of the order's lines, an amount of $0.00 or less, more than 4 entries, the list without `refund_adjustments_usd`. Every value question is the agent's, so no record any connector version wrote turns the store's batch into a 422 (leak-44 and round 4 refused some, and one refused record lost the whole store's findings). The connector writes each entry as at most `refund_adjustments_usd` (a line named twice in one refund would bear the adjustment twice) and records none ("not recorded"), keeping the order, if an entry would name a line with no units taken off and no money refunded, or if an entry plus what stayed on the line would exceed the line's value after its discounts (the price the connector reads: `originalUnitPriceSet` less `discountAllocations`; whether Shopify's refund lines ever exceed it is unverified: Q-J47-1). The agent reads every stored record by the same rules, so a record an earlier connector wrote (an entry above `refund_adjustments_usd`, on a line with no refund, or above the line's value) gives the findings today's connector would give for the same Shopify data (tested on rt-revenant's p102 and p106 records). An order whose refund-line, adjustment or per-line sums exceed the money range has its refund lines marked unusable (`refund_lines_read` false: no money, disclosed), never refused; the sync's coverage counts it as `orders_refunded_lines_beyond_range` (present only when nonzero), apart from `orders_refunded_lines_not_read`. |
| `customer_key` (customer switch only) | `hmac-sha256-` + HMAC-SHA-256(`RR_STORE_CUSTOMER_MATCH_KEY`, `rr-customer-v1`, client, shop, `customer.id`); absent for a guest order, with the switch off, or when the customer form was given up |

If Shopify refuses the refund form (any GraphQL error but throttling, cost, shop state or a server error, e.g. a
field name it does not know or a field it denies), answers in a shape its model does not accept, or finds it too
costly even one order at a time, the page is asked again with `ORDERS_QUERY`, the rest of the read uses it, no
refund record is kept and `refund-anomalies-v1` is **NOT COVERED** with the reason (`coverage.refunds.records_dropped`:
`refund_fields_refused`, `refund_fields_unparsed` or `refund_query_too_costly`). A wrong field name can therefore
never produce a figure; the other checks keep their data.

What the brief listed that is **not** fetched with the customer switch off (the default): the order's **customer**.
The connector forbids it (ADR 0020 S11, `FORBIDDEN_FIELDS`). With the customer switch on (Dec 11 2026, approved Dec 9
2026: Q-J2 decided for Lane J) only `customer { id }` is read, by `ORDERS_QUERY_REFUNDS_CUSTOMER`, and kept only as
`customer_key`. Either way every finding carries `customer_id = "not-collected"`, and repeat refunders are not built
(see "Needs a query change").

Left out of the records, and counted in `coverage.refunds.left_out`: test orders, a second copy of an order read
twice (the first copy decides), non-USD orders or money the connector cannot read exactly, and records the schema
refuses (a line whose recorded discounts exceed its value is `schema_refused`; a non-USD allocation is
`money_format_or_currency`). Kept but marked: an order with more line items (50) or discount applications (10) than one page holds has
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
- Which money is the SKU's (AEGIS fix round 4, Dec 9 2026; the round-3 High): **only the money on its own refund
  lines.** Per line: the smaller of its refund lines' `subtotalSet` (after the line's discounts, before tax) and what
  its units taken off were paid (net paid price x units off; a refund line can never credit more than the units
  were paid). Shipping, tax, duties, fees and goodwill credits are never on a refund line, so they are never
  credited to a SKU. Per order: the credits together never exceed the order's refund (nor its total, when read, so
  R1 never takes the part R2 counts as above the total); if the lines say more than that and more than one SKU is
  credited, which got less cannot be told, so the order gives no money (reason "refund lines above the order's
  refund"); with one SKU, it is credited the order's refund. An unnamed (blank SKU) line's money is no SKU's. Units
  taken off with nothing on their refund lines (an exchange, a removal) are credited $0.
  An order whose refund lines were not read or not usable (records from before the amendment, or
  `refund_lines_read` false: not read in full, or read but a sum beyond the money range) gives **no money** and is
  counted with its reason, "refund lines not read or not usable" (AEGIS rt-counterfeit p66, Dec 11 2026: was "refund
  lines not read", untrue for an order read but beyond the range; the record does not say which, the sync's
  coverage counts do). A finding with a figure states these
  orders' refund totals in dollars ("their refunds total $X (whole orders: other lines, shipping and tax
  included)"), so the money left out is disclosed, not only counted; a finding with no figure states counts only
  (the hallucination rule forbids a dollar amount on a finding without a figure).
  History: round 2 credited a SKU when every unit taken off was its own and the order's whole refund lay in a
  price window (price paid less a cent per unit, up to +12%). AEGIS round 3 showed that this takes other money on
  the same order whenever it happens to land in the window: an exchange plus a shipping refund (HOT est. $123.41
  against $0.00 refunded for HOT), an exchange plus a goodwill credit, a restocking fee plus tax plus shipping (192
  of 1,008 grid cases, $2,326.63 over-credit), while hiding 21.9% of the real money ($357,952.22 of $1,638,141.59
  on its seeded fuzz). Re-run on this branch with refund lines read: over-credit $0.00 on all three grids; the fuzz
  hides $4.99 (cent rounding: a refund line rounded up past the exact net price is capped at that price) and
  overstates $0.00. With 20% of orders' refund lines not read: 20.7% hidden, all of it disclosed on the findings'
  text ($477,281.74 of refund totals named), $0.00 overstated.
- **Residual risk (amendment item D3), closed by RQ-4 where the fee is an order adjustment (Dec 11 2026):** each
  refund's order adjustments (absolute amounts) are taken off every refund line of that refund before the SKU is
  credited, so a restocking fee or discrepancy the merchant kept is never the SKU's money. On AEGIS's fee grid (1,008
  cases, refund line gross of the fee) the over-credit goes from $6,631.67 to **$0.00** whatever the adjustment's
  sign; if Shopify also nets the fee out of the line, the SKU is under-credited (by $8,056.80 on the grid), and the
  finding discloses the adjustments taken off in dollars. **Still open (docs check D8):** if Shopify keeps the fee
  in neither the line's subtotal nor the refund's order adjustments, the $6,631.67 remains (bounded by each order's
  refund). Full table: the amendment's section "RQ-4".
- **Adjustment disclosure is per SKU (AEGIS rt-counterfeit p61, Dec 11 2026):** a SKU's finding states the money
  adjustments took off ITS lines (from `refund_adjustment_lines`), never the order's total; a SKU refunded in a
  refund with no adjustment is told nothing. **No per-line amounts, no amount (AEGIS rt-revenant p67, eng-leak-47):**
  a record without them, with one line or several, states no amount; the finding counts those orders ("not
  recorded"). Until leak-44 a one-line record stated its whole `refund_adjustments_usd` as off that line, which
  over-states when a refund's line was floored at $0.00 (p67: $150.00 stated, $100.00 came off), and today's
  connector writes such one-line records too (a refund line on a kept unit, $0.00 refunded): bd3bd3e stated $50.00
  on 10 such orders where nothing was refunded. Disclosure only; figures were never affected.
  A record's 0.00 adjustments are no adjustment (no sentence). **Checked against the record (AEGIS rt-gremlin
  p64, p101, p107; eng-leak-47 round 5):** a SKU's amount from one order is never above the record's
  `refund_adjustments_usd` (two lines of one SKU in one refund each bear the whole adjustment; the SKU is stated the
  record's amount); an entry is used only if, with what stayed on its line, it is within the line's value after
  discounts; and a SKU's amount from one order is never above that order's refund total nor, when read, its order
  total. A record that breaks any of these is "not recorded" for that order (no amount), never refused and never
  clamped. The refund-total cap is not a truth bound: a fee larger than the money given back is a real shape, and
  such an order loses its stated amount (on rt-counterfeit's p65b generator, 152 of 1,200 orders; 85 of 112
  figures still state an amount). **Disclosed limit (Q-J47-3):** these caps use fields of the same record. A
  caller holding the service token who forges the adjustment fields together with the unit price and the refund
  total, and, **when an order total is present**, the order total too (fields R1's figure does not use, except that
  a refund total above the order total makes an R2 finding), can still get an amount stated up to the forged
  totals. When the record has no order total (a non-USD or not whole-cent total, or a forger who simply leaves it
  out), lifting the refund total alone is enough. The cap is **per SKU**: one order's refund total can be stated
  once for each of its SKUs (AEGIS rt-gremlin p114 @4859976: A9, two SKUs of one order each stated
  $400.00 on $400.00 of refunds; A2, a SKU stated at the cap). No figure moves in any such
  forgery. Only provenance (a signed snapshot, Q-J44-2) closes it; the trusted orchestrator is the route's only
  caller and sends the connector's records. p101's exact repro (a forged total and entry on a $40.00 line) and
  p107's price lift are closed by these caps; the class is not. **Residual, recorded as a question (Q-J44-2):**
  within one order, an entry the connector did not write can still move between two lines that were both
  refunded, within the caps above; figures never change.
- **Sums beyond the money range (AEGIS rt-gremlin p20):** when a SKU's credited money, its adjustments or the refund
  totals of its orders left out add up beyond $999,999,999,999,999.99, that SKU gets no figure and its finding says
  why; the rest of the store's findings are unaffected (was: the whole batch refused with 422).
- Assumption (stated in the finding): the SKU would refund at the rest of the store's rate. **UNKNOWN** (no figure)
  when no money can be credited (nothing refunded, refund lines not read, or a figure below one cent; the text says
  which: MUT-J-BUG-1 fixed, a sub-cent credit no longer reads "No money was refunded") or the value is beyond the
  money range. The figure is a floor when some orders are not in it.
- **Customer matching (switch on only, Dec 11 2026).** When one customer (matched across orders by the keyed hash of
  the store's customer id; guest orders never match) refunded at least two of the SKU's units, the figure is worked
  again without that customer's units and money, against the same baseline, and the smaller figure is used; if
  without them the SKU fails any R1 threshold (volumes, ratio, gap) the finding has no figure. The largest refunding
  customer is the one with the most refunded units of the SKU. **Ties (AEGIS rt-counterfeit p62, Dec 11 2026):** every
  customer tied on that count is tried and the one whose removal gives the **lowest** figure is used (no figure is
  the lowest; at an equal figure "not an outlier" first, then the lower exact amount, then the first by key), so the
  step gives the lowest figure any tied choice would give. (d8dbb47 took the one with fewer units sold, which can
  raise it: p62, $297.60 where the other tied customer gives no figure; "more money" and "more units sold" each fail
  on another shape, pinned in test_lane_j_leak44.py.) With no figure the text never says "the figure leaves them
  out" ("without them the rate is still an outlier"). Worked: HOT $40.00, 10 of 25 refunded vs 2 of 100: est. $380.00;
  one customer with 8 of the 10 -> 2 of 17 left, under the 5-refund minimum: no figure; one customer with 2 of the
  10 -> 8 of 23 vs 2/100, share 377/400, $320.00 x 0.9425 = **est. $301.60**. The text names counts only, never the
  customer or the key. The customer form refused, unparsed or too costly: no key on any record and the figure is
  the switch-off figure.
- False positives: a product recall or a known defect the store is already handling; a deliberately lenient policy
  on one product (try-on, sizing); a wholesale customer returning a bulk order; seasonal items returned after an
  event. Test orders are already out.

### R2 `refund_over_total`: refund above the order's total (order total read)

Q-J3 / RQ-2, approved Dec 9 2026 with the amendment. Used whenever the record carries `order_total_usd`.

- Input: any order (cancelled included) not edited, with a refund (its lines need not be complete: the total does
  not depend on them).
- Rule: refunded > order total (`totalPriceSet`: items after discounts, shipping and tax). Figure = refunded - order
  total, exact cents. Equal is not flagged.
- Measured on AEGIS's round-2 grids through the real detect(): the 770 legitimate full refunds (shipping to
  $89.99, tax to 11.5%) give **0 false flags ($0.00)**; the 540 real over-refunds give **540 flagged, $48,183.51
  found, $0.00 hidden**, each figure exactly its over-refund (the allowance rule below: 145 flagged, $20,463.51,
  $27,720.00 hidden).
- Entity: `order`. Evidence: **ESTIMATED**, labels attributed/medium, cause NAMED: the figure is exact arithmetic on
  two read fields, but the meaning of `totalPriceSet` (does it hold tips, later charges, duties?) is unverified until
  the docs check (amendment item D2), so it is not OBSERVED yet. Stated in the finding.
- False positives: a charge added after the order outside an edit (unverified whether `totalPriceSet` includes it),
  a goodwill refund beyond the order the store chose to make (still money out beyond money in).

### R2 fallback `refund_over_items`: refund above the order's item value plus an allowance (order total not read)

- Input: any order (cancelled included) with complete lines, not edited, with a refund, **whose record has no
  order total** (records from before the amendment, or a total that was not readable).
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
**The figures together never exceed the money refunded** (tested on seeded grids with known per-line truth): an
order's credits are each SKU's own refund lines, together never above the order's refund, and an R1 figure is at
most its credited money rounded down to the cent. R2 (allowance) is rounded down to the cent (the allowance shown is
rounded up, so the text's arithmetic still holds); R2 (total) is exact. On one order R1 credits at most the smaller
of the refund and the order total, and R2 (total) counts only the refund above the total, so the two never count
the same dollar. R4 orders have no refunded units, so they are not in R1.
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
| Repeat refunders (one customer, many refunds in a window) | `Order.customer { id }`: **read since Dec 11 2026** behind the customer switch (keyed hash) | The id is read and used only for R1's same-customer step (approval: "only for same-customer matching where it makes the figure more accurate"). A repeat-refunder finding is **not built**: it needs its own rule and a person entity; ask Andre. |
| ~~Refund above the order total~~ | BUILT Dec 9 2026 (`totalPriceSet`, amendment) | R2 `refund_over_total`. |
| ~~Per-line refund amounts for R1~~ | BUILT Dec 9 2026 (`refunds.refundLineItems { lineItem { id } subtotalSet }`, amendment) | R1 credits a SKU only from its own refund lines. |
| ~~A restocking fee or refund discrepancy kept outside the refund lines~~ | BUILT Dec 11 2026 (`Refund.orderAdjustments { amountSet }`, RQ-4) | Taken off the refund lines; open only if the fee is in neither field (D8). |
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
- Every planted order carries its total (Dec 9 2026): items after discounts + 8.25% tax + $5.99 shipping, unless
  given. R2 GIFT-BOX order 5151: $140.00 refunded on a $49.29 total: **est. $90.71** (the allowance rule gave $5.20).
  Cancelled CANDLE-5 order 5152: $120.00 on $38.47: **est. $81.53** (the allowance rule hid it). BOWL-6 ($150.00 on
  a $150.00 total with freight): no. BULK-2 (lines did not fit; $500.00 on a $600.00 total): no.
- R4 CHAIR-7 order 5153: a refund, no unit refunded, item value $200.00 (threshold $100.00): flagged, **UNKNOWN, no
  figure** (was $150.00 OBSERVED). PLATE-4 ($10.00 on $100.00): under the share: no.
- R1 LAMP-9 with refund lines: each refunded unit's refund line is $80.00, so the money and the figure are as above.
- Report row: 5 findings, OBSERVED none, ESTIMATED $791.39 ($619.15 + $90.71 + $81.53), 2 without a figure (round 1-3:
  4 findings, ESTIMATED $624.35).
- Left out: one test order, one CAD order. BULK-2's refund lines are not read (its lines did not fit one page).

`clean()` gives zero findings.

## Questions for Andre (AEGIS fix round 1; status Dec 9 2026)

- RQ-2 and Q-J3: **decided** (order total approved Dec 9 2026; R2 `refund_over_total`). The allowance rule stays as
  the fallback for records with no total.
- RQ-3: the two approved fields add one money field per line and one per order, so the detect route's computed
  worst-case body is now **40 MiB** (was 37 MiB with the line discount; main pins 35 MiB). Being decided elsewhere;
  `tests/test_request_limits.py` is not edited here.
- D3: **answered Dec 11 2026** (RQ-4 approved and built; see R1). Original question: if the docs check finds
  `RefundLineItem.subtotalSet` gross of a restocking fee, approve
  `Refund.orderAdjustments` (or keep the residual, bounded by each order's refund)?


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
- **RQ-3 (body limit).** Carrying each line's discount adds one money field per line, so the detect route's
  computed worst-case body (1,000 orders x 50 lines) is 37 MiB, above the 35 MiB that
  `tests/test_request_limits.py::test_limits_are_the_documented_values` pins for the service. That test is not
  edited: it needs Andre's approval (37 MiB), or ASCII-only SKUs in refund records. One discount total per order
  (option C) was checked in round 2 and **not built**: an attributable order may keep other discounted lines, and
  one total cannot say how much of it was on the units taken off, so R1's net price would no longer be exact.
