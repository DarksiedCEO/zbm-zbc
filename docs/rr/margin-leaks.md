# Revenue Recovery leak type: prices and sales below cost (Lane R, margin leaks)

Status: **spec for agent `margin-leaks-v1`** (detection-py `src/agents/margin_leaks.py`), built Dec 9 2026 by
eng-leak-21. The data these checks need is read only when the scope amendment
(`docs/adr/0020-amendment-draft-margin-reads.md`, **PROPOSED**) is approved and both switches are on; until then the
agent does not run on a connected store and the client report does not list it. With either switch off, the store
connector sends the same queries and produces the same snapshot, status and ledger bytes as base `87e98a58`
(pinned in `tests/test_margin_leaks.py::test_either_switch_off_is_byte_identical_to_main`).

A *margin leak* here is a price set-up or a sale that leaves the store below the unit cost **the merchant recorded in
Shopify**. Every rule is deterministic (no model, sampling, threshold tuning or LLM, no clock). Nothing reads a
customer.

## Inputs (the snapshot's `margins` object)

Read by the store connector with two query constants in `store_connector/shopify_models.py` (API version
`2026-10`), minimised by `store_connector/margins.py` into `zbm_schema.margins.MarginInput`.

| Field | From Shopify (Admin GraphQL 2026-10, **unverified: needs a docs check**) | Kept as |
|---|---|---|
| variant id | `ProductVariant.legacyResourceId` | `shopify-variant-<id>`, digits canonical (no leading zero; zero refused) — the same form as Lane A, so one variant is one correlation entity |
| product id | `ProductVariant.product.legacyResourceId` | `shopify-product-<id>` |
| on sale online | `Product.status` = `ACTIVE` and `Product.onlineStoreUrl` non-blank | used to select records; status text kept only as a decision (an unknown status = not on sale online); the URL is never kept |
| availability | `ProductVariant.availableForSale` | boolean, shown in the cause |
| price | `ProductVariant.price` (Money scalar, shop currency; the preflight checks USD) | Decimal, 2 places |
| compare-at price | `ProductVariant.compareAtPrice` (Money, nullable) | Decimal or null |
| unit cost | `ProductVariant.inventoryItem.unitCost { amount currencyCode }` (MoneyV2, nullable) | Decimal if USD with at most 2 decimals; else counted as unusable |
| order line's variant | `LineItem.variant { legacyResourceId }` (nullable: custom item or deleted variant), read with `ORDERS_QUERY_MARGINS`. The key is **required** (AEGIS MRG-T2): a page whose lines carry no `variant` key at all is today's `ORDERS_QUERY` answer (the selection did not go out): orders kept, margin check NOT COVERED (`orders_read_without_variant`); a page mixing the two forms is refused (`STORE_RESPONSE_INVALID`, whole sync) | `shopify-variant-<id>` |
| order id | `Order.legacyResourceId` | `shopify-order-<id>` **exactly as `translate()` names it** (digits as read, no leading-zero stripping; AEGIS MRG-T4), so discount-misuse and MR-3 name one order with one id |
| order line money | `originalUnitPriceSet`, `discountAllocations { allocatedAmountSet discountApplication { index } }`, `quantity`, `currentQuantity` — already read by `ORDERS_QUERY` | units, unit price, the line-level discount total |

Queries: `RrMarginVariants` (`productVariants(first: 50, after:)`, flat pagination, halved on `MAX_COST_EXCEEDED`, at
most 2,500 variants and 200 pages per sync), and `RrOrders` in its margins form (`ORDERS_QUERY` plus
`variant { legacyResourceId }` on each line; `ORDERS_QUERY` itself is pinned by SHA-256 and unchanged).

Records in the snapshot are only those a rule selects (`zbm_schema.margins.variant_rules` and `line_shortfall`, the
functions the agent itself applies), so one detect request carries them: at most 1,000 variant records and 1,000
order line records. More is counted (`variant_records_over_cap`, `line_records_over_cap`) and disclosed; order lines
are cut at whole orders only, so no order's figure is ever partial.

## The rules

Every finding: `agent_id` `margin-leaks-v1`, `leak_category` `margin_leak`, `cause_certainty` `named`,
`customer_id` `not-collected`. A variant is **on sale online** when its product's status is `ACTIVE` and the
product is published to the Online Store (non-blank `onlineStoreUrl`).

### MR-1 Price below the recorded unit cost (`margin_below_cost`, entity `product_variant`)

- **Inputs:** variants on sale online with a usable recorded unit cost.
- **Rule:** `price < unitCost` (strict). Availability is not required (a sold-out variant is still listed at that
  price); the cause says whether it can be bought now.
- **Evidence UNKNOWN, no dollar figure.** A price is not a sale. The money is counted only where a sale happened
  (MR-3). The cause gives the gap as whole percent of cost, rounded down ("at least 16% below", "less than 1%
  below"), never in dollars (the Hallucination check refuses dollar text on a finding without a figure).
- **False positives:** a deliberate loss leader; a cost entered wrongly (e.g. a case cost on a unit variant); a
  bundle component priced at zero on purpose.
- **Not evaluated:** variants with no cost recorded (`variants_cost_missing`) or a cost not in USD to the cent
  (`variants_cost_unusable`).

### MR-2 Compare-at price below the price (`margin_compare_at`, entity `product_variant`)

- **Inputs:** variants on sale online with a compare-at price.
- **Rule:** `compareAtPrice < price` (strict; equal is not flagged).
- **Evidence UNKNOWN, no dollar figure:** a display and data fault; no money moved because of it. The cause says
  that wherever the compare-at price is shown, the "sale" is a higher price than the "was" price, and that the two
  **may** have been entered the wrong way round — the data does not show which.
- A variant MR-1 and MR-2 both name is **one** finding, `margin_cost_and_compare` (one finding per entity).
- **False negatives / limits:** many themes show no compare-at price when it is below the price, so shoppers may
  never see it; the finding states the fact and leaves the display question to the merchant.

### MR-3 Sold below the recorded unit cost (`margin_line_below_cost`, entity `order`)

- **Inputs:** order lines of orders the store kept in full: not test, not cancelled, `displayFinancialStatus`
  `PAID`, no refund recorded (`totalRefundedSet` 0), not edited, no line or discount page cut short, every line's
  `currentQuantity` equal to its `quantity`, all money USD to the cent, the line's variant read with a usable cost.
- **Per line:** `cost_units = unitCost x units`; `paid = price x units - line_discount`, where `line_discount` is
  the sum of the line's `discountAllocations` whose discount application has `targetType LINE_ITEM` and
  `targetSelection ENTITLED` or `EXPLICIT` (line-level: product codes, automatic product discounts, manual line
  discounts). `shortfall = min(max(cost_units - max(paid, 0), 0), cost_units)`.
- **Per order (the finding):** the sum of its lines' shortfalls. Lines are never netted (a line above cost never
  offsets one below). Exact cents (`Decimal`).
- **Order-level discounts are never attributed to a line.** Allocations from `targetSelection ALL` applications are
  not subtracted; when **any** line of the order carried one, every record of that order is marked and the cause
  says "the figure is a floor" (AEGIS MRG-T3: the money may sit on a line that is not itself below cost).
  `lines_with_order_discount_not_counted` still counts the lines that carried one. An allocation that
  names no single application of the order, or a shipping application, makes the line not checked
  (`lines_discount_unreadable`); so does a line discount above the line's price.
- **Evidence ESTIMATED, labels attributed/low.** Assumption, stated in every cause: the unit cost is the value
  recorded in Shopify **when the store was read** (entered by the merchant), taken as the cost when the order was
  placed. Shopify's line price includes tax in tax-inclusive stores, which can only make `paid` larger and the
  figure smaller.
- **Cap:** a line's figure is never above the recorded cost of its units, and the order's figure is the money the
  store recorded paying out for goods it sold for less. Refunded, partly refunded, edited and unpaid orders are not
  in the input at all, so no figure rests on money that was given back or never received.
- **Never projected:** `rr_report.NO_PROJECTION_AGENTS` lists `margin-leaks-v1`; the report shows the window's
  ESTIMATED subtotal in its column and no yearly figure.
- **False positives:** a cost entered wrongly or changed since the sale (the cost read is today's); a deliberate
  promotion below cost. **False negatives:** lines pushed below cost only by an order-level discount; orders left
  out (counted); variants deleted since the sale.

## Coverage and gaps

The coverage note's row for `margin-leaks-v1` has three states (AEGIS Lane R round 1):

- **NOT COVERED, no record kept** (so the report row never shows a figure under it, and the report's sentence "it
  found nothing because it could not look" holds): a failed variant read (`read_failed`, e.g. `STORE_AUTH_REFUSED`,
  `STORE_COST_BUDGET_EXHAUSTED` — the orders read spends the budget first); a variant read cut short
  (`variants_truncated_by`: `max_variants`, `cost_budget`, `max_pages`) — **decision (review, truncated read): no
  finding is emitted from a partial read** rather than "partly covered" with figures, because an order's lines whose
  variant was not read would make its figure partial and the spec promises no partial order figure; the counts keep
  `variants_read` only; an orders answer without the line `variant` key (`orders_read_without_variant`); and a
  complete read in which **no rule judged anything** (no variant on sale online with a readable price, no order line
  checked).
- **Partly** (`"covered": true, "partly": true`; report row "partly — <reason>" and one sentence under the table):
  at least one rule judged items while another rule, which had items, judged none — e.g. no unit cost recorded on any
  variant (MRG-T1): MR-2 judged the prices, MR-1 and MR-3 judged nothing. The reason names the rules not checked.
  Read statistics `variants_checked` (MR-2), `variants_checked_against_cost` (MR-1) and `lines_checked` (MR-3) say what
  each rule judged.
- **Covered** ("yes"): every rule that had items judged some; any remaining gap is named under "Not checked".

A failed or truncated variant read, or an orders answer without the variant key, never fails the orders sync: the
orders still serve the order checks. The store **refusing** `ORDERS_QUERY_MARGINS` (a GraphQL error) fails the whole
sync closed (assumption 1 below; the `shopify_models.py` comment now says so). The kill switch during the variant
read stops the whole sync (no snapshot).

Items no rule could judge inside a complete read are never silent: `MARGIN_GAP_SPECS` in `zbm_schema/margins.py`
is the one list. Each gap names the rules it disables; the report's "- Not checked (margin check):" line and the
coverage reason are built from it; the connector refuses to emit an unclassified counter
(`check_margin_counts`); the report refuses counts of the wrong kind (fail closed) and discloses an unknown
non-zero counter.

| Gap counter | Kind | Rules it disables |
|---|---|---|
| `read_failed` | reason | MR-1, MR-2, MR-3 |
| `variants_truncated_by` | reason | MR-1, MR-2, MR-3 |
| `orders_read_without_variant` | reason | MR-1, MR-2, MR-3 |
| `variants_bad_record` | count | MR-1, MR-2 |
| `variants_cost_missing` | count | MR-1 |
| `variants_cost_unusable` | count | MR-1 |
| `variant_records_over_cap` | count | MR-1, MR-2 |
| `orders_partially_refunded`, `orders_refund_recorded`, `orders_edited`, `orders_lines_over_cap`, `orders_status_unknown`, `orders_money_unusable` | count | MR-3 |
| `lines_units_removed`, `lines_no_variant`, `lines_variant_not_read`, `lines_cost_missing`, `lines_cost_unusable`, `lines_discount_unreadable`, `lines_bad_record` | count | MR-3 |
| `line_records_over_cap` | count | MR-3 |

Read statistics (no gap): `variants_read`, `variants_offered_online`, `variants_with_cost`, `variants_checked`,
`variants_checked_against_cost`, `variant_records`,
`orders_read`, `orders_checked`, `orders_out_of_scope` (test, cancelled, or not PAID in full: `AUTHORIZED`,
`EXPIRED`, `PARTIALLY_PAID`, `PENDING`, `REFUNDED`, `VOIDED` — no money kept for the items), `lines_checked`,
`line_records`, `lines_with_order_discount_not_counted`.

## Overlap with other checks (no double count by design)

| Other check | Same entity? | Same money? | What happens |
|---|---|---|---|
| Lane A BSF-4 buyable $0.00 variant (`broken-store-flows-v1`, not merged) | yes: `product_variant` / `shopify-variant-<id>` (same id form) | no: both have no figure | correlation flags the variant; nothing to add |
| discount-misuse-v1 (stacked codes) | yes: `order` | no: it analyses only orders whose codes are all `targetSelection ALL` and that have no automatic/manual discount; MR-3 never subtracts `ALL` allocations | correlation flags the order; the report prints "do not add the two figures together" (planted case `shopify-order-5003`) |
| Lane L coupon leaks (`coupon-leaks`, not merged) | **no**: its money findings are on `discount_code` entities | **possibly**: a line-level code's discount can be both in the coupon figure and in MR-3's shortfall | **not flagged by correlation** (different entity types). Open question Q-R4 |
| Lane N shipping/fee leaks (not merged) | yes: `order` | no: shipping lines only; MR-3 reads product lines only | flagged "do not add" |
| Lane J refund anomalies (not merged) | yes: `order` | no: MR-3 leaves out every order with a refund | cannot co-occur on an analysed order |
| Lane I failed payments (not merged) | yes: `order` | no: MR-3 reads only `PAID` orders | flagged if both fire |
| Lane O chargebacks (not merged) | yes: `order` | possibly (a lost chargeback on a still-PAID order) | flagged "do not add" |

## Determinism and identity

- `finding_id = compute_finding_id(client, "margin-leaks-v1", entity_type, entity_id, None)`. One finding per
  variant (MR-1/MR-2 merged) and one per order (MR-3). A variant finding and an order finding never share an entity.
- Findings come in a fixed order (variant records in read order, then orders in first-appearance order, lines by
  position); no clock, no randomness, no network.
- Known drift: an order's MR-3 figure is computed from the cost read at each sync. If the merchant changes a cost,
  the same finding id comes back with a different figure (Q-R3, open; see "Open for Andre").

## Open for Andre (after AEGIS Lane R round 1, Dec 9 2026)

- **Q-R3 — a cost edit changes the figure under the same finding id** (AEGIS reproduced: $6.00 at cost $12.00, then
  $15.00 under the same `rrf1-...` id at cost $15.00, no sale changed; the orchestrator's ledger ids are per scan, so
  both figures sit under one finding id). Not implemented. Options: (a) put the cost basis in the finding id
  (`period_label` = a short hash of the order's (variant, unit cost) pairs): a cost edit then makes a *new* finding and
  the old one stops recurring — safe and stateless, but tracking by finding id sees one leak "fixed" and another
  "found"; (b) record cost-at-first-sight per variant on the ledger and use it for later scans (needs state; the
  builder's preferred option before any billing); (c) accept and say it in the cause (as built). Recommendation: (b)
  before any client is billed on MR-3, (a) as a cheap interim if billing keys on finding id earlier. No billing path
  keys on finding id at this SHA.
- **Q-R4 — overlap with Lane L coupon leaks not flagged** (different entity types). Unchanged; options in the
  questions brief ((a) MR-3 subtracts only non-code line discounts).
- **Q-R6 — merging two lanes' orders queries.** MRG-T2 now makes a merged query that drops `variant
  { legacyResourceId }` fail safe (orders kept, margin check NOT COVERED, never "no variant"), and a mixed answer fail
  closed; the composed query itself is still a merge-time decision.

## Assumptions and unverified facts (no web access on Dec 9 2026)

1. Field names and types in the table above: **unverified: needs a docs check** (`productVariants`,
   `ProductVariant.compareAtPrice`, `ProductVariant.inventoryItem.unitCost`, `InventoryItem.unitCost` as MoneyV2,
   `LineItem.variant`). A wrong name fails closed: the variants read is refused (NOT COVERED, orders kept) or the
   orders read is refused (the whole sync fails, as today for any invalid answer; AEGIS "ordq" confirmed this is the
   behaviour, and the misleading `shopify_models.py` comment was corrected, behaviour unchanged). An answer that simply
   lacks the line `variant` key is not a refusal: orders kept, margin check NOT COVERED (MRG-T2).
2. Which scope covers `InventoryItem.unitCost`: assumed `read_inventory` (with `read_products` for variants,
   products and `LineItem.variant`). **Unverified: needs a docs check.**
3. `unitCost` is the merchant's per-unit cost as entered in Shopify; it is not a landed cost and is not historical.
4. `onlineStoreUrl` is non-null exactly when the product is published to the Online Store (Lane A's assumption 1).
5. The fixtures in `tests/_margin_fixtures.py` are hand-built in the shape of the fields above; no real store was
   read.
