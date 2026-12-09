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
- `intent_role`: `completed_by_paid` when a paid order of the same items, created after this order, was matched to
  this attempt (one paid order to one attempt, below); otherwise `open`. Set at the read; it carries no position.
- `same_items_paid_at`: the `createdAt` of that matched paid order (set exactly when `completed_by_paid`); a
  hand-built record may carry it with `open`, and the check then applies the request's `reorder_window_days`.
- `items_key`: an opaque key of the item signature (first 24 hex characters of a SHA-256 over the signature): equal
  items give equal keys; null when the order has no signature. `sku_keys`: one such key per distinct non-empty sku,
  sorted (at most 50). No item text is kept; keys are pseudonymous, not secret (skus are guessable).

The item signature is the sorted multiset of (`sku` or empty, summed `quantity`, `originalUnitPriceSet.shopMoney`
amount and currency) over the lines with a positive quantity, with quantities summed per (sku, unit price, currency)
first, so one line of quantity 2 equals two lines of quantity 1 (AEGIS round 1, item 3b). An order whose lines run past
one page (`hasNextPage`) or that has no such line has no signature and is grouped with nothing. The read is
newest-first (`sortKey: CREATED_AT, reverse: true`), so every order created after a checked order is in the same read
even when the read was cut short (an order created before the oldest one read is not seen).

## Purchase intents (AEGIS rounds 1 and 2; assumptions Q-I5 for Andre)

Guiding rules (Andre's): a dollar figure never exceeds money that actually moved or was authorized; when in doubt the
evidence class is lowered; and a real failure never vanishes silently from the report (a hidden failure is as bad as
a double count). Round 1 grouped same-items attempts and reported an intent by its LATEST attempt; AEGIS round 2
showed that a later pending, voided, expired, too-young or excluded attempt then hid a capturable authorization
(cases U3, U4a-c, U5), and that a paid order created BEFORE a failure, or one paid order among several customers'
authorizations, erased real money (U2a, U2b, U6). Round 2 chooses by what can still be collected, not by position.

**At the read** (`store_connector/payments.py`, rule-independent):

1. Only records join anything: an order left out of the records (non-USD, test, cancelled, a duplicate copy, a record
   the model refuses) is never an attempt and never drags a USD authorization out of the report (item 2). The report
   discloses the non-USD / unreadable and refused ones: "NOT COVERED: N orders whose payment had not completed were
   excluded (...); any failed payment among them is not in the findings."
2. **Paid orders** (`PAID`, `PARTIALLY_REFUNDED`; first copies, not test, not cancelled, same signature) complete
   attempts **one paid order to one attempt**: the unmatched attempt created nearest BEFORE the paid order, within
   `PAID_MATCH_WINDOW_DAYS` (the default re-order window, 7 days, inclusive). A paid order created before every
   attempt, or at the same instant, completes nothing (item 3: this reverses round 1, where a paid order before the
   failure also completed it). A paid order never completes an attempt created after it, so it can never complete the
   wrong one of two intents (U6). A fully **`REFUNDED`** order completes nothing (round 1 item 3c).

**At `as_of`** (`agents/failed_payments.py`, with the request's rules; the route passes the whole batch at once):

3. Records with the same `items_key`, in time order, each within the **grouping window** of the previous one, are one
   purchase intent. The window is `max(7, authorized_observed_max_age_days)` days, so it follows the age limit: two
   capturable authorizations of the same items are always in one intent at every allowed setting (review item:
   30 days, $240 for one cart). A record without an items key is its own intent.
4. **The figure comes from what can still be collected.** Capturable = `authorized`, exact amount, aged at least
   `authorized_min_age_days` and at most `authorized_observed_max_age_days`, not `completed_by_paid`. The intent is
   reported by its largest capturable authorization (the newest on a tie), with that ONE amount: one cart's worth,
   never a sum. Every other attempt is named in the cause as evidence (two ids, then a count) and gets no figure or
   finding of its own. With no capturable authorization, the newest attempt that is due under its own rule is
   reported without a figure (its own methodology); with none due, the intent waits. A later scan never loses a figure
   while an authorization of the intent is still capturable (tests: the p7-style 12-hour sweeps).
5. **Customers cannot be separated** (ADR 0020 S11: no customer is read). When an intent holds several uncaptured
   authorizations, the cause says how many and that they may be different customers, and the figure is one cart, a
   lower bound: "N uncaptured authorizations, possibly different customers (no customer is read); one cart is
   counted: at least $X for all of them." Evidence OBSERVED.
6. **A paid order removes one attempt's worth, not the intent.** When a paid order completed one attempt of an intent
   and a capturable authorization remains, the figure stays but is **ESTIMATED** (`fp_auth_maybe_paid`, labels
   attributed/low): it may be that purchase's leftover (capturing it would charge the customer twice) or another
   customer's order. Fixer's choice, Q-I5 (Andre may prefer OBSERVED).
7. **Overlapping intents with different items** (a retry that added an item, or a changed price: review item,
   $245 / $230 for one cart). Intents with a figure are taken in order of their first attempt; one that starts within
   the grouping window of the end of an EARLIER intent with a figure sharing any sku is marked **ESTIMATED**
   (`fp_auth_maybe_same_cart`, "may be the same cart as <order>"). The earliest keeps its class, so the OBSERVED column
   never holds two figures for one purchase.

Equal created times fall back to the order id (numeric first); the result never depends on the order of the read or
of the request rows. The route drops an exact repeat of a row and refuses two different rows with one order id (422
`duplicate_entity`). Matching and grouping are O(n log n).

Cost of these rules: two different customers' authorizations of the same items within the window give one figure (a
lower bound, stated in the text); an earlier purchase sharing a sku turns a real second figure into an ESTIMATED one.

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

**Purchase intents (every rule).** At most one finding per intent, chosen as in "Purchase intents" item 4. An attempt
is completed (never reported, never a figure) when `intent_role` is `completed_by_paid`, or, for a hand-built record,
when `same_items_paid_at` is set and `same_items_paid_at <= placed_at + reorder_window_days`.

**OBSERVED age bound (FP-1; AEGIS round 1, item 2).** `authorized_observed_max_age_days` (default 7, 1 to 30). An
authorization older than that (exact time, inclusive at the bound) keeps its finding but gets evidence UNKNOWN, no
figure, methodology `fp_auth_likely_lapsed`, and the cause says "Authorization likely expired; recapture not assumed".
Card authorizations commonly last about 7 days (set by the provider): **unverified tonight, needs a docs check**.

| Rule | Input state | Fires when | Evidence | Dollar figure | Cause certainty |
|---|---|---|---|---|---|
| FP-1 `fp_auth_uncaptured` | `authorized` | `age >= authorized_min_age_days` | OBSERVED when `amount_basis` is `exact` and `age <= authorized_observed_max_age_days`; ESTIMATED instead (`fp_auth_maybe_paid` / `fp_auth_maybe_same_cart`) under "Purchase intents" items 6 and 7; else UNKNOWN (`fp_auth_no_exact_amount`, or `fp_auth_likely_lapsed` past the age bound) | `merchandise_net_usd` (OBSERVED / OBSERVED / MEDIUM; ESTIMATED: ATTRIBUTED / LOW) | NAMED |
| FP-2 `fp_pending_unpaid` | `pending` | `age >= pending_min_age_days` | UNKNOWN | none | NAMED |
| FP-3 `fp_partial_balance` | `partially_paid` | `age >= pending_min_age_days` | UNKNOWN | none (the balance is not read) | NAMED |
| FP-4 `fp_auth_expired` | `expired` | `age >= reorder_window_days` (the customer had the whole window to re-order) | UNKNOWN | none | NAMED |
| FP-5 `fp_auth_voided` | `voided` | `age >= reorder_window_days` | UNKNOWN | none | UNCERTAIN (a void is often deliberate) |

An order younger than its threshold produces nothing (not yet a leak). A `placed_at` after `as_of` gives a negative
age and produces nothing. Every finding: `leak_category` `failed_payment`, `entity_type` `order`, `entity_id` the
order id of the attempt the intent is reported by, `customer_id` `not-collected`, no period label (one finding per
purchase intent).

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
| Customer retried the same cart (two uncaptured authorizations, or an authorization then a pending re-order) | one purchase intent, one finding; the figure is the largest still-capturable authorization (one cart), the other attempts are named as evidence |
| Customer re-ordered the same items and paid after the failure (within 7 days) | the paid order completes the one attempt nearest before it; another capturable authorization of the intent keeps an ESTIMATED figure |
| A paid order of the same items created BEFORE the failure | completes nothing (AEGIS r2 item 3) |
| Retry with an added item or a changed price (shares a sku, within the window) | the later figure is ESTIMATED "may be the same cart" |
| Same items split over lines differently (1 + 1 vs 2) | the same items (quantities summed per sku, unit price, currency) |
| Customer re-ordered with different items, quantities or a changed price | NOT recognised: the old order is still reported (stated false positive; fixing it needs the customer link, below) |
| Authorization older than `authorized_observed_max_age_days` | finding kept, no figure: "authorization likely expired; recapture not assumed" |
| A different customer bought the same items soon after | completes one attempt created before it (stated false negative for that attempt); other authorizations keep an ESTIMATED figure |
| Two customers' authorizations of the same items within the window | one intent, one figure (a lower bound); the text gives the authorization count and says they may be different customers |
| Non-USD or unreadable order among the attempts | left out before grouping; the report's "NOT COVERED: N orders ... excluded" line discloses it |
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
