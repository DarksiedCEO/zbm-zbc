# Failed and unpaid payments: Revenue Recovery check `failed-payments-v1` (Lane I)

Status: built on branch `claude/rr-leak-3-20261208`, **off by default** (`RR_STORE_PAYMENT_CHECKS_ENABLED=1` turns it
on). Read-only. No new Shopify scope, no new query field: every input below is a field the store connector already
fetches under ADR 0020 (`read_orders`, optionally `read_all_orders`), in `ORDERS_QUERY`
(`services/detection-py/src/store_connector/shopify_models.py`).

> **No dollar figure since Dec 24 2026** (`zbm_schema/money_moved.py`). An authorization that was never captured is
> money that has not moved, so no finding of this check carries a figure, in any field or sentence. Everything below
> about *which* attempt stands for a purchase still holds and is read from the methodology id: `fp_auth_uncaptured`
> (was OBSERVED), `fp_auth_maybe_paid` and `fp_auth_maybe_same_cart` (were ESTIMATED). Where this page speaks of a
> figure, an OBSERVED or ESTIMATED class or an amount in the text, it describes the check before that date; "Dollar
> figure method" now only decides which attempt is the largest.

Scope note. `agents/renewal_never_triggered.py` records that "payment/dunning recovery" was once out of scope for
Revenue Recovery. The Lane A brief (Dec 8 2026) puts "failed payments" in the leak-finder lane, so this check is
built; whether it ships is Andre's call (question Q-I2 in `/home/claude/briefs/failedpay-questions.md`).

## What the connector already fetches, and what this check uses

| Field (Admin GraphQL `Order`, API 2026-10) | Used for |
|---|---|
| `legacyResourceId` | the order's id, `shopify-order-<id>` (the same id the other order checks use) |
| `createdAt` | the order's age at the store read |
| `cancelledAt` | cancelled orders are left out of the records; a cancelled order Shopify still marks paid still counts as an order in which money moved (p16) |
| `test` | test orders are left out |
| `currencyCode` | non-USD orders are left out (as everywhere in Revenue Recovery) |
| `displayFinancialStatus` | the payment state: `AUTHORIZED`, `PENDING`, `PARTIALLY_PAID`, `EXPIRED`, `VOIDED` are checked; `PAID`, `PARTIALLY_REFUNDED`, `REFUNDED` mark a completed purchase (re-order matching) |
| `lineItems { quantity currentQuantity originalUnitPriceSet variant { legacyResourceId } }` + `pageInfo.hasNextPage` | the merchandise amount and the item signature for re-order matching (the variant is a field group of its own that Shopify may refuse: then nothing is matched) |
| `totalDiscountsSet` | subtracted from the merchandise amount |
| `totalRefundedSet`, `edited` | an order with a refund or an edit has no exact merchandise amount |

Customer matching (Andre's approval, Dec 9 2026; built Dec 11 by eng-leak-39): behind its OWN switch
`RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED=1`, default off, effective only while the payment checks are on. On, the
orders query is `ORDERS_QUERY` plus `customer { id }` and nothing else (`ORDERS_QUERY_WITH_CUSTOMER`). The id is used at
the read only, to tell whether a paid order and an attempt are the same customer's: a paid order completes only the
nearest unmatched attempt of a COMPATIBLE customer (the same id, or no customer on either side: a guest order keeps
the behaviour before). It is replaced at once by a per-read number and is never put in a record, count, snapshot,
ledger entry, finding, report, log or error (the id's repr is hidden; a node of unexpected shape refuses the read as
`STORE_RESPONSE_INVALID` without echoing it). Nothing is persisted, so no keyed hash is needed. Customer identity never
raises a class: `shared_item_paid_at` ("maybe paid") ignores customers. The coverage note says the customer id is read
(`customer_data`, the agent's `why`), `coverage.payments` gains `customer_compared: true` and
`matched_without_customer` (per status), and the report's matched line says how many matches had no customer on one
side. Off: every request body, the snapshot, the status and the ledger records are byte-identical to before (parity
probe: sha256 of snapshot, GraphQL bodies, status and ledger payload). **Unverified, needs a docs check:** the field
shape (`Order.customer` nullable `Customer`, `Customer.id` a `gid://shopify/Customer/<n>` global id) and the
protected-customer-data access level, and any scope, Shopify requires for `Order.customer` (the connector still
refuses any scope but `read_orders` / `read_all_orders`).

Hardening (Dec 11, eng-leak-41, from the red team on 6e15f3d):
- The switch is on only for exactly `1`: unset, empty, `0`, `false`, and also ` 1` / `1\n` are off (no whitespace is
  stripped, unlike the payment switch). Pinned through `StoreService.from_env` and the sync's request bodies.
- No exception reachable from a failed sync holds a customer id: the client and `StoreService.sync` raise their
  `StoreError` outside any `except` block (no `__cause__` / `__context__`), and the nodes read live only in the read's
  own frame, which is not on the error's traceback.
- If Shopify refuses the customer field (a GraphQL error answer other than throttling, cost, shop state or a server
  error; an envelope that does not parse; too costly even one order per page) the same page is asked again with
  `ORDERS_QUERY`, and so is every later page; no customer is compared for that read (ids already received are dropped
  unused), `coverage.payments.customer_matching_not_covered` carries a fixed reason code
  (`customer_field_access_denied`, `customer_field_refused`, `customer_field_unparsed`, `customer_query_too_costly`),
  `customer_data` and the agent's `why` say the id was refused, and the report lists "Customer matching NOT COVERED"
  with the reason. The records are those of the switch off. HTTP 401/403 (the credential) and SHOP_INACTIVE still fail
  the read. A customer node of unexpected shape in a data answer still refuses the read (pinned since 6e15f3d).
  **Unverified, needs a docs check:** how Shopify answers an app without protected-customer-data access for
  `Order.customer` (assumed: an `ACCESS_DENIED` GraphQL error, possibly with partial data).
- Wording (Q-I8b): with customers compared, each record carries `customer_compared: true` (the key is never written
  otherwise, so switch-off records are byte-identical), and the check's text follows it: "possibly different customers
  (customer ids are compared only to match paid orders)" and, for `fp_auth_maybe_paid`, "the customer's id is compared
  only to match a paid order to the same customer's attempt, never to clear this, so it cannot be told".

Not fetched, so not used (see "Needs a read-scope or query change" below): the customer (unless the switch above is
on), the outstanding balance,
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
  this attempt (one paid order to one attempt, within 30 days, below); otherwise `open`. Set at the read; it carries
  no position. The check counts the attempt as completed only when that paid order is inside the request's grouping
  window (AEGIS round 3, F3).
- `same_items_paid_at`: the `createdAt` of that matched paid order (set exactly when `completed_by_paid`); a
  hand-built record may carry it with `open`, and the check judges it the same way (inside the grouping window).
- `items_key`: an opaque key of the item signature (first 24 hex characters of a SHA-256 over the signature): equal
  items give equal keys; null when the order has no signature. `sku_keys`: one such key per distinct **variant**, sorted
  (at most 50; the field keeps its old name), and none when a line has no variant id. A SKU is no identity since Dec 24
  2026 (red team round 2, L7): shops leave it empty or use one for many items, and an unpaid order was then hidden behind
  somebody else's paid one. No item text is kept; keys are pseudonymous, not secret (ids are guessable).
- `shared_item_paid_at` (AEGIS round 3, F2): the `createdAt` of the order nearest in time to this one, before or
  after it, **in which money moved** (`PAID`, `PARTIALLY_REFUNDED`, `PARTIALLY_PAID`; first copies, not test,
  cancelled or not, any currency; never the order itself) and that **may share an item** with it: a shared key, or a
  paid order with more lines than were read, which may share any item (`UNKNOWN_ITEM_KEY`). A paid line without a
  variant id shares nothing.
  Null when there is none. A fully `REFUNDED` order is not one (the money went back).

The item signature is the sorted multiset of (variant id, summed `quantity`, `originalUnitPriceSet.shopMoney`
amount and currency) over the lines with a positive quantity, with quantities summed per (variant id, unit price, currency)
first, so one line of quantity 2 equals two lines of quantity 1 (AEGIS round 1, item 3b). An order whose lines run past
one page (`hasNextPage`), that has no such line, or that has a line without a variant id has no signature and is grouped with nothing. The read is
newest-first (`sortKey: CREATED_AT, reverse: true`), so every order created after a checked order is in the same read
even when the read was cut short (an order created before the oldest one read is not seen).

## Purchase intents (AEGIS rounds 1-3; Andre's rulings of Dec 9 2026 for round 3)

Guiding rules (Andre's): a dollar figure never exceeds money that actually moved (this page said "or was authorized" until Dec 24 2026; see the box above); when in doubt the
evidence class is lowered; and a real failure never vanishes silently from the report (a hidden failure is as bad as
a double count). Round 1 grouped same-items attempts and reported an intent by its LATEST attempt; AEGIS round 2
showed that a later pending, voided, expired, too-young or excluded attempt then hid a capturable authorization
(cases U3, U4a-c, U5), and that a paid order created BEFORE a failure, or one paid order among several customers'
authorizations, erased real money (U2a, U2b, U6). Round 2 chooses by what can still be collected, not by position.
AEGIS round 3 (09284a8) showed that a paid re-order at another price or with a dropped item left the original OBSERVED
(F2: capturing it charges twice), that lines without a sku never matched each other (F1: two OBSERVED figures for one
purchase), and that grouping followed the age limit while the paid match was fixed at 7 days (F3). Andre's rulings
(Dec 9 2026): any order in which money moved that may share an item with an attempt inside the grouping window lowers
it to ESTIMATED "maybe paid"; the paid-match window follows the grouping window; the report discloses how many
attempts paid orders were matched to. No customer identity is used (Q-I4: item matching is kept).

**At the read** (`store_connector/payments.py`, rule-independent):

1. Only records join anything: an order left out of the records (non-USD, test, cancelled, a duplicate copy, a record
   the model refuses) is never an attempt and never drags a USD authorization out of the report (item 2). The report
   discloses the non-USD / unreadable and refused ones: "NOT COVERED: N orders whose payment had not completed were
   excluded (...); any failed payment among them is not in the findings."
2. **Paid orders** (`PAID`, `PARTIALLY_REFUNDED`; first copies, not test, not cancelled, same signature) are matched
   to attempts **one paid order to one attempt**: the unmatched attempt created nearest BEFORE the paid order, within
   `PAID_MATCH_WINDOW_DAYS` = 30 days (inclusive), the widest grouping window any rule allows (round 3, F3; it was 7).
   The check counts a match only inside the request's own grouping window (item 4a). Keeping the 30-day matches whose
   paid order is within w days gives exactly the matching made within w (proof in `_match_paid`; seeded differential
   test for w = 7..30). A paid order created before every attempt, or at the same instant, completes nothing (round 2
   item 3; it may still lower the class, item 6). A paid order never completes an attempt created after it, so it can
   never complete the wrong one of two intents (U6). A fully **`REFUNDED`** order completes nothing (round 1 item 3c).
   The coverage note counts the matched attempts per status (`coverage.payments.matched_to_paid`).

**At `as_of`** (`agents/failed_payments.py`, with the request's rules; the route passes the whole batch at once):

3. Records with the same `items_key`, in time order, are one purchase intent **up to 7 days after the first attempt and
   up to 10 attempts** (`GROUP_DAYS`, `GROUP_ORDERS`; round 2 of Dec 24 2026, L6: measured from the attempt before,
   without an end, 40 unpaid orders of a store with one product were told as "1 order"). The finding names every other
   unpaid order of the group by its number, and the account counts orders, not groups. The paid match (item 4a) keeps
   the grouping window `max(7, authorized_observed_max_age_days)`. A record without an items key is its own intent.
4. **The figure comes from what can still be collected.** Capturable = `authorized`, exact amount, aged at least
   `authorized_min_age_days` and at most `authorized_observed_max_age_days`, not completed (item 4a). The intent is
   reported by its largest capturable authorization (the newest on a tie), with that ONE amount: one cart's worth,
   never a sum. Every other attempt is named in the cause as evidence (two ids, then a count) and gets no figure or
   finding of its own. With no capturable authorization, the newest attempt that is due under its own rule is
   reported without a figure (its own methodology); with none due, the intent waits. A later scan never loses a figure
   while an authorization of the intent is still capturable (tests: the p7-style 12-hour sweeps).
4b. **Nothing vanishes** (round 2, H1): a completed attempt is no finding, but the check's account names it
   (`paid_later`), and the page lists it under "Unpaid orders with a later paid order".
4a. **Completed** (round 3, F3): an attempt whose `same_items_paid_at` is at most the grouping window after it. It is
   never reported and never a figure; the report discloses the matched attempts (item 8). `reorder_window_days` no
   longer decides completion; it only sets when an `expired` / `voided` order is due.
   A reported attempt that the read DID match to a paid order (outside the grouping window) says so in its cause:
   "a paid order of the same items placed <date> UTC was matched to this attempt, but it is outside the N-day grouping
   window, so it is not counted as completing this purchase", never "no paid order of the same items was matched"
   (AEGIS confirm probe p14: the text contradicted the record and the report's matched line).
5. **Customers cannot be separated** at this step (ADR 0020 S11: no customer is read; with customer matching on, the
   customer is compared at the read for paid matches only, never here). When an intent holds several uncaptured
   authorizations, the cause says how many and that they may be different customers, and the figure is one cart, a
   lower bound: "N uncaptured authorizations, possibly different customers (no customer is read); one cart is
   counted: at least $X for all of them." Evidence OBSERVED. (Customers compared at the read: "(customer ids are
   compared only to match paid orders)" instead.)
6. **Money that moved near the purchase lowers the class; it never hides it** (Andre's ruling, round 3 F2). The
   figure stays but is **ESTIMATED** (`fp_auth_maybe_paid`, labels attributed/low; the cause says "may already be paid
   for; check before capturing") when a paid order completed another attempt of the intent (round 2), or when any
   attempt of the intent has `shared_item_paid_at` within the grouping window of it, **before or after** (a paid
   re-order at a sale price, with a dropped item, a partly paid retry, a double submit after a paid order). Such an
   authorization may already be paid for (capturing it would charge twice) or may be another customer's order; no
   customer is read, so it cannot be told.
7. **Overlapping intents with different items** (a retry that added an item, or a changed price: review item,
   $245 / $230 for one cart; round 3 F1: the same with lines without a sku). Intents with a figure are taken in order
   of their first attempt; one that may share an item with an EARLIER intent with a figure (a shared sku key, or the
   unknown-item key on either side) is marked **ESTIMATED** (`fp_auth_maybe_same_cart`, "may be the same cart as
   <order>"). The earliest keeps its class, so the OBSERVED column never holds two figures for one purchase. There is
   no time test: every intent with a figure is reported by a capturable authorization, aged between
   `authorized_min_age_days` (at least 1) and `authorized_observed_max_age_days`, so any two are at most
   `max_age - min_age` days apart, always inside the grouping window `max(7, max_age)`. The former comparison with
   the window could never be false (mutation survivor MUT-I-02, round 3 side note); it was removed, not kept as dead
   code.
8. **Disclosure** (round 3): the report says how many attempts a paid order of the same items was matched to (per
   status, from `coverage.payments.matched_to_paid`), that one inside the grouping window is treated as completed and
   not reported, and that a paid order may be another customer's: "up to N uncaptured authorizations among them may
   still be capturable". A matched attempt is never dropped without a word (round 3: three authorizations, $360).

Equal created times fall back to the order id (numeric first); the result never depends on the order of the read or
of the request rows. The route drops an exact repeat of a row and refuses two different rows with one order id (422
`duplicate_entity`). Matching and grouping are O(n log n).

Cost of these rules: two different customers' authorizations of the same items within the window give one figure (a
lower bound, stated in the text); an earlier purchase sharing a sku turns a real second figure into an ESTIMATED one;
any paid order sharing an item within the window does the same (in a store with one bestseller, or without skus, most
figures near a paid order are ESTIMATED); another customer's paid order of the same items completes an attempt
(disclosed, item 8). Still open (not in the round-3 rulings): a retry that swaps to a variant with a different sku and
shares nothing (AEGIS r3 review, $240 for one cart) cannot be told from two customers without the customer id (Q-I4);
both stay OBSERVED.

Left out of the records, and counted in `coverage.payments.left_out`: test orders, cancelled orders, non-USD orders,
an extra IDENTICAL copy of an order id in one read (`duplicate_in_read`, counted over every status: the store sync's
order view collapses it, see docs/rr/contracts/order-identity.md), an order whose copies in one read DISAGREE
(`order_copies_conflict`, tester FP-T2 as amended Dec 11 2026: AUTHORIZED on page 1 and PAID on page 2 gives no record
and no figure from either copy, since either may be the stale one; each copy still only LOWERS other figures: a copy in
which money moved may share an item with an attempt, and a completed copy may complete an attempt of its items), and
an order the record
model refuses (`schema_refused`: one bad order never fails the whole read). The coverage note lists `failed-payments-v1` as covered, with the counts per status.

`GET /stores/{client_id}/status` carries `payment_checks: true` only when the switch is on; off, the key is absent and
the status is exactly what it was before Lane I (AEGIS round 1, item 4).

## Rules (deterministic; `as_of` is the snapshot's `coverage.taken_at`)

`age` = `as_of - placed_at`. Thresholds are request fields (`rules`), whole days, 1 to 90:
`authorized_min_age_days` (default 3), `pending_min_age_days` (default 7), `reorder_window_days` (default 7); and
`authorized_observed_max_age_days` (default 7, 1 to 30).

**Purchase intents (every rule).** At most one finding per intent, chosen as in "Purchase intents" item 4. An attempt
is completed (never reported, never a figure) when `same_items_paid_at` is set and
`same_items_paid_at <= placed_at + grouping window` (`max(7, authorized_observed_max_age_days)`; round 3, F3).

**OBSERVED age bound (FP-1; AEGIS round 1, item 2).** `authorized_observed_max_age_days` (default 7, 1 to 30). An
authorization older than that (exact time, inclusive at the bound) keeps its finding but gets evidence UNKNOWN, no
figure, methodology `fp_auth_likely_lapsed`, and the cause says "Authorization likely expired; recapture not assumed".
Card authorizations commonly last about 7 days (set by the provider): **unverified tonight, needs a docs check**.

| Rule | Input state | Fires when | Evidence | Dollar figure | Cause certainty |
|---|---|---|---|---|---|
| FP-1 `fp_auth_uncaptured` | `authorized` | `age >= authorized_min_age_days` | OBSERVED when `amount_basis` is `exact` and `age <= authorized_observed_max_age_days`; ESTIMATED instead (`fp_auth_maybe_paid` / `fp_auth_maybe_same_cart`) under "Purchase intents" items 6 and 7; else UNKNOWN (`fp_auth_no_exact_amount`, or `fp_auth_likely_lapsed` past the age bound) | `merchandise_net_usd` (OBSERVED / OBSERVED / MEDIUM; ESTIMATED: ATTRIBUTED / LOW) | NAMED |
| FP-2 `fp_pending_unpaid` | `pending` | `age >= pending_min_age_days` | UNKNOWN | none | NAMED |
| FP-3 `fp_partial_balance` | `partially_paid` | `age >= pending_min_age_days` | UNKNOWN | none (the balance is not read) | NAMED |
| FP-4 `fp_auth_expired` | `expired` | `age >= reorder_window_days` (the customer had the whole window to re-order; this is all `reorder_window_days` decides) | UNKNOWN | none | NAMED |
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
| Cancelled order Shopify still marks `PAID` / `PARTIALLY_REFUNDED` / `PARTIALLY_PAID` (not refunded) | counts as an order in which money moved (Andre's ruling for Lane I, AEGIS probe p16): an authorization sharing an item with it inside the window is ESTIMATED "maybe paid", never OBSERVED. It completes no attempt (no finding is hidden by it). Counted in `coverage.payments.cancelled_still_paid` (absent at 0) and disclosed in the report |
| Refunded / partly refunded | those statuses are not checked; an `authorized` order with a refund recorded gets no figure (`refunded`). A fully `REFUNDED` re-order completes nothing (the failure stands); `PARTIALLY_REFUNDED` completes its intent |
| Customer retried the same cart (two uncaptured authorizations, or an authorization then a pending re-order) | one purchase intent, one finding; the figure is the largest still-capturable authorization (one cart), the other attempts are named as evidence |
| Customer re-ordered the same items and paid after the failure (within the grouping window, 7 days by default) | the paid order completes the one attempt nearest before it (disclosed in the report); another capturable authorization of the intent keeps an ESTIMATED figure |
| A paid order of the same items created BEFORE the failure | completes nothing (AEGIS r2 item 3); within the window the figure is ESTIMATED "maybe paid" (r3 F2: a double submit) |
| Paid or partly paid order sharing an item, other price or items, within the window (either side) | ESTIMATED "maybe paid" (r3 F2) |
| Lines without a variant id (deleted or typed-in item, field refused) | no match: the order stands for itself, nothing completes it |
| Retry with an added item or a changed price (shares a variant, within the window) | the later figure is ESTIMATED "may be the same cart" |
| Same items split over lines differently (1 + 1 vs 2) | the same items (quantities summed per variant, unit price, currency) |
| Customer re-ordered with different items, quantities or a changed price | not completed: the old order is still reported, ESTIMATED when the re-order shares an item within the window (r3 F2); a re-order sharing no item is not recognised (needs the customer link, below) |
| Authorization older than `authorized_observed_max_age_days` | finding kept, no figure: "authorization likely expired; recapture not assumed" |
| A different customer bought the same items soon after | completes one attempt created before it (stated false negative for that attempt, counted in the report's disclosure line); other authorizations keep an ESTIMATED figure |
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
| Re-order by the same customer | `Order.customer { id }` | BUILT behind its own switch, default off (see "Customer matching" above); access level unverified | a different customer's paid order no longer completes an attempt |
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
