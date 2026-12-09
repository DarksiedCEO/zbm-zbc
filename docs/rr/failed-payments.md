# Failed and unpaid payments: Revenue Recovery check `failed-payments-v1` (Lane I)

Status: built on branch `claude/rr-leak-3-20261208`, **off by default** (`RR_STORE_PAYMENT_CHECKS_ENABLED=1` turns it
on). Read-only. No new Shopify scope, no new query field: every input below is a field the store connector already
fetches under ADR 0020 (`read_orders`, optionally `read_all_orders`), in `ORDERS_QUERY`
(`services/detection-py/src/store_connector/shopify_models.py`).

Scope note. `agents/renewal_never_triggered.py` records that "payment/dunning recovery" was once out of scope for
Revenue Recovery. The Lane A brief (Dec 8 2026) puts "failed payments" in the leak-finder lane, so this check is
built; whether it ships is Andre's call (question Q-I2 in `/home/claude/briefs/failedpay-questions.md`).

## What the connector already fetches, and what this check uses

| Field (Admin GraphQL `Order`, API 2026-10) | Used for |
|---|---|
| `legacyResourceId` | the order's id, `shopify-order-<id>` (the same id the other order checks use) |
| `createdAt` | the order's age at the store read |
| `cancelledAt` | cancelled orders are left out |
| `test` | test orders are left out |
| `currencyCode` | non-USD orders are left out (as everywhere in Revenue Recovery) |
| `displayFinancialStatus` | the payment state: `AUTHORIZED`, `PENDING`, `PARTIALLY_PAID`, `EXPIRED`, `VOIDED` are checked; `PAID`, `PARTIALLY_REFUNDED`, `REFUNDED` mark a completed purchase (re-order matching) |
| `lineItems { sku quantity currentQuantity originalUnitPriceSet }` + `pageInfo.hasNextPage` | the merchandise amount and the item signature for re-order matching |
| `totalDiscountsSet` | subtracted from the merchandise amount |
| `totalRefundedSet`, `edited` | an order with a refund or an edit has no exact merchandise amount |

Not fetched, so not used (see "Needs a read-scope or query change" below): the customer, the outstanding balance,
the order total (tax, shipping), payment transactions and gateways, capture deadlines, selling plans and
subscription contracts.

## The snapshot record (built only when the switch is on)

`store_connector/payments.py` turns the orders already read into one minimised record per order in a checked payment
state (`zbm_schema/payments.py`, `OrderPaymentState`). Nothing about a person is in it.

- `order_id`: `shopify-order-<legacyResourceId>`.
- `placed_at`: `createdAt`.
- `financial_status`: `authorized` | `pending` | `partially_paid` | `expired` | `voided`.
- `amount_basis` and `merchandise_net_usd`: see "Dollar figure method".
- `same_items_paid_at`: the `createdAt` of the EARLIEST order created strictly later than this one, in the same read,
  that has the same item signature and a completed-purchase status (`PAID`, `PARTIALLY_REFUNDED`, `REFUNDED`), is not
  a test order and is not cancelled; otherwise null. The signature is the sorted multiset of
  (`sku` or empty, `quantity`, `originalUnitPriceSet.shopMoney` amount and currency) over the lines with a positive
  quantity. An order whose lines run past one page (`hasNextPage`) or that has no such line has no signature and
  matches nothing. The read is newest-first (`sortKey: CREATED_AT, reverse: true`), so every order created after a
  checked order is in the same read even when the read was cut short.

Left out of the records, and counted in `coverage.payments.left_out`: test orders, cancelled orders, non-USD orders,
a second copy of an order id in one read (`duplicate_in_read`: the FIRST copy is the order, whatever its status, as in
`translate`, so an order is never both analysed as paid and reported as unpaid; tester FP-T2), and an order the record
model refuses (`schema_refused`: one bad order never fails the whole read). The coverage note lists `failed-payments-v1` as covered, with the counts per status.

## Rules (deterministic; `as_of` is the snapshot's `coverage.taken_at`)

`age` = `as_of - placed_at`. Thresholds are request fields (`rules`), whole days, 1 to 90:
`authorized_min_age_days` (default 3), `pending_min_age_days` (default 7), `reorder_window_days` (default 7).

**Re-order suppression (every rule).** No finding when `same_items_paid_at` is set and
`same_items_paid_at <= placed_at + reorder_window_days`: the same items were bought and paid for soon after, which is
most often the same purchase completed again (and, for an authorization, capturing the old one would charge twice).

| Rule | Input state | Fires when | Evidence | Dollar figure | Cause certainty |
|---|---|---|---|---|---|
| FP-1 `fp_auth_uncaptured` | `authorized` | `age >= authorized_min_age_days` | OBSERVED when `amount_basis` is `exact`, else UNKNOWN | `merchandise_net_usd` (OBSERVED / OBSERVED / MEDIUM) | NAMED |
| FP-2 `fp_pending_unpaid` | `pending` | `age >= pending_min_age_days` | UNKNOWN | none | NAMED |
| FP-3 `fp_partial_balance` | `partially_paid` | `age >= pending_min_age_days` | UNKNOWN | none (the balance is not read) | NAMED |
| FP-4 `fp_auth_expired` | `expired` | `age >= reorder_window_days` (the customer had the whole window to re-order) | UNKNOWN | none | NAMED |
| FP-5 `fp_auth_voided` | `voided` | `age >= reorder_window_days` | UNKNOWN | none | UNCERTAIN (a void is often deliberate) |

An order younger than its threshold produces nothing (not yet a leak). A `placed_at` after `as_of` gives a negative
age and produces nothing. Every finding: `leak_category` `failed_payment`, `entity_type` `order`, `entity_id` the
order id, `customer_id` `not-collected`, no period label (one finding per order).

Why only FP-1 carries a figure. An authorization is money the customer's bank has already approved; capturing it is
a step the merchant controls, and the uncaptured amount is read off the order's own records. For FP-2..FP-5 the
amount that would come back depends on the customer paying again, which nothing in the data measures (the same
reasoning as `abandoned-cart-coverage-v1`): the order's value is a ceiling, not a recoverable amount, so no figure is
claimed and the cause text states none (the Hallucination Agent rejects a stated figure without a value).

## Dollar figure method (Decimal only; FP-1 only)

`merchandise_net_usd = sum(originalUnitPrice x quantity over every line) - totalDiscountsSet`, in `Decimal`, cents,
USD. `amount_basis` is `exact` only when all of these hold; otherwise it names the first that fails and the figure is
null:

| `amount_basis` | Meaning |
|---|---|
| `lines_over_cap` | more lines than one page (50): the sum would be partial |
| `edited` | `edited` is true: `quantity` is the original, not what is owed |
| `lines_changed` | some line's `currentQuantity` differs from `quantity` (removed or refunded units) |
| `refunded` | `totalRefundedSet` above zero |
| `money_format` | a price, the refund or the discount total is not USD, negative or has more than two decimals |
| `no_discount_total` | `totalDiscountsSet` is absent |
| `not_positive` | the result is zero or less |
| `out_of_range` | the running sum passes $999,999,999,999,999.99 (`zbm_schema.money.MAX_MONEY`), which no money field holds (tester FP-T1: it used to fail the whole store read) |

What the figure is: the merchandise amount after the discounts Shopify recorded, before tax and shipping (neither is
fetched), so it is at most the authorized amount. `totalDiscountsSet` may include a shipping discount; subtracting it
can only lower the figure. The report never adds it to a figure of another evidence class, never projects it to a
year (an open authorization is a state at the read, not a rate over the window), and shows it in the OBSERVED column.

## False positives and how each is handled

| Case | Handling |
|---|---|
| Test order (`test: true`) | left out, counted `test_order` |
| Cancelled order (`cancelledAt` set) | left out, counted `cancelled` |
| Refunded / partly refunded | those statuses are completed purchases, not checked; an `authorized` order with a refund recorded gets no figure (`refunded`) |
| Customer re-ordered the same items and paid | suppressed by `same_items_paid_at` within the window |
| Customer re-ordered with different items, quantities or a changed price | NOT recognised: the old order is still reported (stated false positive; fixing it needs the customer link, below) |
| A different customer bought the same items soon after | suppresses a real finding (stated false negative, conservative direction) |
| Merchant captures on fulfilment (pre-orders, made-to-order) | an `authorized` order of 3+ days is still reported: the authorization can lapse before fulfilment; the cause says capture is merchant-controlled |
| Manual payment methods (bank deposit, cash on delivery) | `pending` for days is normal for them; the 7-day default and the per-request threshold are the control |
| Voided on purpose (fraud, stock-out) but the order left open | reported with cause certainty UNCERTAIN; the text says a void is often deliberate |
| Status changed after the read | the finding is as of `coverage.taken_at`; the snapshot's age limit (`snapshot_max_age_hours`) bounds how stale it can be |
| Non-USD store | every order left out (`money_format_or_currency`), as for the other checks |

## Needs a read-scope or query change (PROPOSED, not built)

None of these is built. Each needs an ADR 0020 amendment approved by Andre before any code asks for it.

| Signal | Field(s) | Scope / data level | What it would add |
|---|---|---|---|
| Outstanding balance on partly paid and pending orders | `Order.totalOutstandingSet`, `totalReceivedSet` | `read_orders` (query change only) | an OBSERVED figure for FP-3 and the unpaid amount for FP-2 |
| Exact authorized amount and capture deadline | `Order.totalCapturableSet`, `transactions { kind status authorizationExpiresAt amountSet gateway }` | `read_orders` (query change) | FP-1 figure = the capturable amount (tax and shipping included) and "lapses on <date>" instead of a day threshold |
| Failed payment attempts (declines) | `transactions(status: FAILURE)` / `OrderTransaction.errorCode` | `read_orders` (query change) | a decline-rate check per gateway |
| Re-order by the same customer | `Order.customer { id }` | protected customer data, Level 2 review; ADR 0020 S11 deliberately avoids it | exact re-order suppression instead of item matching |
| Subscription / recurring billing failures | `Order.lineItems.sellingPlan`, `SubscriptionContract`, `SubscriptionBillingAttempt` | `read_own_subscription_contracts` (new scope) | dunning on recurring charges (failed renewals), the classic dunning leak |
| Order total including tax and shipping | `Order.currentTotalPriceSet` | `read_orders` (query change) | the order value ceiling for FP-2/FP-4 (still not a recoverable figure) |

Field names above come from the 2026-10 Admin schema as recalled, not re-checked tonight (no web access):
**unverified: needs a docs check** before any amendment is drafted.

## Unverified (needs a docs check)

- The exact meaning Shopify gives `EXPIRED` and `VOIDED` on `displayFinancialStatus` (the enum values themselves are
  in ADR 0020 S12; their semantics here are the usual ones: an authorization that lapsed uncaptured, and one that was
  cancelled before capture).
- Authorization validity periods (commonly about 7 days for card payments; set by the provider). The 3-day default
  for FP-1 is chosen to leave time to capture, not taken from a document.
