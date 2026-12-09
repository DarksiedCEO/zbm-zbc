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
- `intent_role`: where the order stands in its purchase intent (see "Purchase intents" below): `only_attempt`,
  `latest_attempt`, `earlier_attempt` or `completed_by_paid`. A hand-built record without it defaults to
  `only_attempt`; the store connector always sets it.
- `same_items_paid_at`: the `createdAt` of the paid attempt matched one-to-one to this order's purchase intent, when
  that paid attempt was created after this order; otherwise null (also when it was created before).

The item signature is the sorted multiset of (`sku` or empty, summed `quantity`, `originalUnitPriceSet.shopMoney`
amount and currency) over the lines with a positive quantity, with quantities summed per (sku, unit price, currency)
first, so one line of quantity 2 equals two lines of quantity 1 (AEGIS round 1, item 3b). An order whose lines run past
one page (`hasNextPage`) or that has no such line has no signature and is grouped with nothing. The read is
newest-first (`sortKey: CREATED_AT, reverse: true`), so every order created after a checked order is in the same read
even when the read was cut short (an order created before the oldest one read is not seen).

## Purchase intents (AEGIS round 1; assumption Q-I5 for Andre)

Guiding rule: an OBSERVED dollar figure must never overstate recoverable money. Two uncaptured authorizations of one
cart (the customer retried) used to get an OBSERVED figure each, so the report showed $240 for one $120 cart, and
capturing both would charge the customer twice. The store connector (`store_connector/payments.py`) therefore groups,
per item signature, over first copies that are not test and not cancelled:

1. **Uncompleted attempts** (`AUTHORIZED`, `PENDING`, `PARTIALLY_PAID`, `EXPIRED`, `VOIDED`, in any currency: an
   attempt left out of the records still joins its purchase) are chained in time order: an attempt created within
   the window of the previous one joins its intent (inclusive). Chaining merges a retry sequence rather than
   splitting it, so one cart is never counted twice.
2. **Paid attempts** (`PAID`, `PARTIALLY_REFUNDED`) are matched **one-to-one** to intents (item 3a): a paid attempt
   completes at most ONE intent, the one with the member nearest to it in time within the window, before or after it
   (a tie goes to the intent before the paid attempt, a re-order of it). Pairs are taken nearest first. A completed
   intent gives no finding at all (`completed_by_paid`), whichever of its attempts the paid one is near.
3. A fully **`REFUNDED`** order is neither an attempt nor a completion (item 3c): the money went back, so the original
   failure still stands. `PARTIALLY_REFUNDED` stays a completion (the customer kept part of the purchase).
4. **At most one finding per intent**, about its latest attempt (`latest_attempt`, or `only_attempt` when it is
   alone), under that attempt's own rule; every other attempt is `earlier_attempt` and is never reported. So an FP-1
   figure appears only when the latest attempt is the uncaptured authorization. Equal created times fall back to the
   order id (numeric first), so the result does not depend on the order of the read. When the latest attempt is
   younger than its rule's threshold, the intent gives nothing yet (the customer is mid-retry); a later scan sees it.

The window is `PURCHASE_INTENT_WINDOW_DAYS`, the check's default re-order window (7 days), fixed at the read: the
connector does not know a later request's `rules`. The request's `reorder_window_days` still applies to
`same_items_paid_at` on hand-built records. With the defaults (7-day window, 7-day OBSERVED bound below) at most one
OBSERVED figure per item signature can exist in one read: a second intent starts more than 7 days after the first
one's latest attempt, which is then past the OBSERVED bound. A request that raises
`authorized_observed_max_age_days` above 7 loses that guarantee (stated in Q-I5).

Cost of the rule (the conservative direction): without the customer (ADR 0020 S11) two different customers buying the
same items within the window are one intent, so a real failure can be hidden (false negative, as in Q-I4). Item
matching is O(n log n) per read.

Left out of the records, and counted in `coverage.payments.left_out`: test orders, cancelled orders, non-USD orders,
a second copy of an order id in one read (`duplicate_in_read`: the FIRST copy is the order, whatever its status, as in
`translate`, so an order is never both analysed as paid and reported as unpaid; tester FP-T2), and an order the record
model refuses (`schema_refused`: one bad order never fails the whole read). The coverage note lists `failed-payments-v1` as covered, with the counts per status.

`GET /stores/{client_id}/status` carries `payment_checks: true` only when the switch is on; off, the key is absent and
the status is exactly what it was before Lane I (AEGIS round 1, item 4).

## Rules (deterministic; `as_of` is the snapshot's `coverage.taken_at`)

`age` = `as_of - placed_at`. Thresholds are request fields (`rules`), whole days, 1 to 90:
`authorized_min_age_days` (default 3), `pending_min_age_days` (default 7), `reorder_window_days` (default 7); and
`authorized_observed_max_age_days` (default 7, 1 to 30).

**Purchase-intent suppression (every rule).** No finding when `intent_role` is `earlier_attempt` or
`completed_by_paid` (see "Purchase intents"), or, for a hand-built record, when `same_items_paid_at` is set and
`same_items_paid_at <= placed_at + reorder_window_days`.

**OBSERVED age bound (FP-1; AEGIS round 1, item 2).** `authorized_observed_max_age_days` (default 7, 1 to 30). An
authorization older than that (exact time, inclusive at the bound) keeps its finding but gets evidence UNKNOWN, no
figure, methodology `fp_auth_likely_lapsed`, and the cause says "Authorization likely expired; recapture not assumed".
Card authorizations commonly last about 7 days (set by the provider): **unverified tonight, needs a docs check**.

| Rule | Input state | Fires when | Evidence | Dollar figure | Cause certainty |
|---|---|---|---|---|---|
| FP-1 `fp_auth_uncaptured` | `authorized` | `age >= authorized_min_age_days` | OBSERVED when `amount_basis` is `exact` and `age <= authorized_observed_max_age_days`; else UNKNOWN (`fp_auth_no_exact_amount`, or `fp_auth_likely_lapsed` past the age bound) | `merchandise_net_usd` (OBSERVED / OBSERVED / MEDIUM) | NAMED |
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

What the figure is: the merchandise amount after the order discounts Shopify recorded (`totalDiscountsSet`, which may
include shipping discounts; subtracting one can only lower the figure). Shipping and any tax added on top of the line
prices are not fetched, so the figure is at most the authorized amount. Whether the store's prices include tax is not
detected, so the figure is NOT described as "before tax". The cause text says: "Uncaptured merchandise amount after
recorded order discounts (may include shipping discounts): $X, at most the authorized amount." One figure per
purchase intent. The report never adds it to a figure of another evidence class, never projects it to a
year (an open authorization is a state at the read, not a rate over the window), and shows it in the OBSERVED column.

## False positives and how each is handled

| Case | Handling |
|---|---|
| Test order (`test: true`) | left out, counted `test_order` |
| Cancelled order (`cancelledAt` set) | left out, counted `cancelled` |
| Refunded / partly refunded | those statuses are not checked; an `authorized` order with a refund recorded gets no figure (`refunded`). A fully `REFUNDED` re-order completes nothing (the failure stands); `PARTIALLY_REFUNDED` completes its intent |
| Customer retried the same cart (two uncaptured authorizations, or an authorization then a pending re-order) | one purchase intent, one finding about the latest attempt; one figure at most |
| Customer re-ordered the same items and paid (before or after, within the window) | the paid attempt completes that one intent (one-to-one, nearest in time) |
| Same items split over lines differently (1 + 1 vs 2) | the same items (quantities summed per sku, unit price, currency) |
| Customer re-ordered with different items, quantities or a changed price | NOT recognised: the old order is still reported (stated false positive; fixing it needs the customer link, below) |
| Authorization older than `authorized_observed_max_age_days` | finding kept, no figure: "authorization likely expired; recapture not assumed" |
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
  for FP-1 is chosen to leave time to capture, and the 7-day default of `authorized_observed_max_age_days` (AEGIS
  round 1) is the commonly cited card period; neither is taken from a document tonight (no web): needs a docs check.
