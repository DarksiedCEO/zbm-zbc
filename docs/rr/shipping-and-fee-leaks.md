# Shipping-margin and payment/FX-fee leaks (`shipping-fee-leaks-v1`, Lane N)

Written by eng-leak-10, Dec 8-9 2026. Status: rules SF-1, SF-2 and SF-4 are **built, switched off by default**; rule
SF-3 is **PROPOSED, not built**. Nothing here is in force for a client until Andre approves the field additions
(`docs/adr/0020-amendment-draft-shipping-fee-fields.md`) and turns the switch on.

## What the connector reads today, and what this needs

`store_connector/shopify_models.ORDERS_QUERY` (ADR 0020 section 4) asks for no shipping line, no transaction, no fee
and no presentment-currency amount. Every leak below needs at least one field the connector does not read.

No web lookup was possible tonight (common brief). None of the field names below is used anywhere in the repo or in
Lane D's `sandbox_store/plan.py`, so **every new field name is "unverified: needs a docs check"** against
shopify.dev's 2026-10 Admin GraphQL reference before the first live sync. A wrong name fails closed: Shopify answers
with a GraphQL error, the connector refuses any answer with `errors` (`STORE_RESPONSE_INVALID`), and with the switch
off the query is the one approved today, byte for byte (tested).

### Fields each rule would need

| Field (Admin GraphQL, on `Order` unless stated) | Rules | Scope | Status |
|---|---|---|---|
| `shippingLines(first: 5) { pageInfo { hasNextPage } nodes { code originalPriceSet { shopMoney } discountedPriceSet { shopMoney } } }` | SF-1, SF-2 | `read_orders` (query change only) | built, behind the switch; field names unverified: needs a docs check |
| `presentmentCurrencyCode` | SF-2, SF-4 | `read_orders` (query change only) | built, behind the switch; unverified: needs a docs check |
| `totalPriceSet { shopMoney presentmentMoney }` (the MoneyBag's `presentmentMoney`) | SF-4 | `read_orders` (query change only) | built, behind the switch; unverified: needs a docs check |
| `lineItems { quantity currentQuantity originalUnitPriceSet discountAllocations }`, `totalRefundedSet`, `displayFinancialStatus`, `cancelledAt`, `edited`, `test` | SF-2 | `read_orders` | **already read** today (verified in ADR 0020 S12-S18) |
| `transactions { gateway kind status amountSet { shopMoney presentmentMoney } }` | SF-3 | `read_orders` per Lane I's notes (`docs/rr/failed-payments.md`, also unverified) | PROPOSED, not built |
| `OrderTransaction.fees { amount { amount currencyCode } type flatFee rate }` (the processing fee Shopify Payments charged) | SF-3, SF-4 (settled FX fee) | **not known tonight**: whether `read_orders` alone returns it or another scope (for example `read_shopify_payments_payouts`) is needed is unverified: needs a docs check | PROPOSED, not built |
| Shopify Payments balance transactions / payouts (the amount actually settled in USD after conversion) | SF-4 (settled form), SF-3 (fee per payout) | a payouts scope, name unverified (`read_shopify_payments_payouts` assumed) — **new scope** | PROPOSED, not built |
| Delivery profiles / zones / method definitions, including a free-shipping condition (`deliveryProfiles`, `DeliveryMethodDefinition`, `DeliveryCondition`) | SF-1 (zones), SF-2 (the threshold read from the store instead of configured) | `read_shipping` (name unverified) — **new scope** | PROPOSED, not built |
| The order's shipping address or country | SF-1 by zone | protected customer data, `FORBIDDEN_FIELDS` (`shippingAddress`) | **refused**: not proposed. Zones come from the rate code, never the address |

Why SF-3 is not built even though `transactions` is probably under `read_orders`: the fee figure is the whole rule,
and if `fees` turned out to need another scope the one orders query would fail with `ACCESS_DENIED` for every
agent, not just this one. A rule whose field cannot be checked tonight is not added to the query that feeds the
discount agent.

## Switch and rules configuration

- **Two switches, both default off:** environment `RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1` on detection-py (anything
  else is off), AND at least one rule configured in the client's `shipping_fee_rules` (below). Either off: the
  orders query, the snapshot, the coverage note, `GET /stores/{id}/status` and the ledger payload are exactly what
  they are today (no extra
  field is read for a client whose rules could not use it). Both on: the orders query is `ORDERS_QUERY_SHIPPING_FEE` (today's query plus the three rows marked "built" above), each order
  read also becomes a `ShipFeeOrderRecord` (`zbm_schema/shipping_fee.py`), the snapshot gains `shipping_fee` (the
  records), `shipping_fee_rules` (the client's rules) and the coverage note gains `shipping_fee` (counts, including
  `not_checked`) and the agent's row; the status gains `"shipping_fee_checks": true`.
- **Rules:** per client, in the client's entry of `RR_STORE_CONNECTIONS_FILE` as `"shipping_fee_rules": {...}`
  (written by Andre with the client, like the budget). Absent, or with no floor, threshold or reference rate: the
  check does not run for that client and the report does not list it (as with the switch off). With the environment
  switch on, adding, changing or removing the rules drops the client's held snapshot (they are part of the
  registration the snapshot was read under), so a scan never runs new rules on old records or old rules on new ones.
  The coverage row, when listed, names the rules that ran and says that card fees are not checked.
- No rule infers a business rule the store did not state: the floors, the threshold and the reference rates are the
  client's own numbers. That is what keeps the rules deterministic and the false-positive rate down.

## Rules

Money is `Decimal`, quantized to cents half-up once at the end of each figure. Each finding carries one evidence
class; figures of different classes are never added together (the report keeps OBSERVED, ESTIMATED and UNKNOWN in
separate columns, and this check is never projected to a year). One finding per order: SF-2, then SF-1, then SF-4;
an order a later rule also matched says so in the text, without that rule's figure.

Orders every rule skips: test orders (left out at translation), cancelled orders, and orders whose
`displayFinancialStatus` is not one where money was taken (`PAID`, `PARTIALLY_PAID`, `PARTIALLY_REFUNDED`,
`REFUNDED`).

**One order, one set of facts (Dec 11 2026; docs/rr/contracts/order-identity.md).** A paged read is not a transaction:
an order can come back on a later page. The store sync hands this check only its order view: identical copies are
one order (`left_out.duplicate_in_read` counts the extra copies), and an order whose copies DISAGREE (say no refund on
page 1 and a full refund on page 2) gets no record and no figure from either copy (`left_out.order_copies_conflict`).
This replaces "the first copy of an order read twice decides", which reported $28.89 for four orders a later copy
showed as refunded in full (AEGIS rt-gremlin, int7 7585e14). Leaving such an order out can only lower SF-2's pattern
count, never raise a figure: every figure is per order.

**Money that moved (every rule; AEGIS data round 1, Dec 9 2026).** Andre's rule: a dollar figure must never exceed
money that actually moved; lower the class when in doubt. One rule, applied to SF-1, SF-2 and SF-4 alike:

- `money kept = max(0, totalPriceSet.shopMoney - totalRefundedSet.shopMoney)`, exact Decimal.
- An order that kept nothing (refunded in full, whatever its status says) gives **no finding**.
- Every figure is **capped at the money kept**. A capped figure's text says so, with the uncapped figure, the shop
  total and the refund. A figure the cap lowered is never OBSERVED: an SF-2 OBSERVED figure that is capped becomes
  **ESTIMATED** (attributed / low) — the cap is a bound, not a recorded amount.
- `PARTIALLY_PAID`: the amount received is not a field the query reads, so no figure can be held to the money that
  moved. These orders are kept in the snapshot, **not scored by any rule**, and counted in the coverage counts as
  `not_checked: {"partially_paid_amount_received_not_read": n}`; the report says "Not checked: n partly paid orders".
  Reading the amount received (e.g. `totalReceivedSet`; unverified: needs a docs check) would be a PROPOSED query
  change behind this same default-off switch; it is not made.
- Assumption (unverified: needs a docs check): `totalPriceSet` is the order total at checkout and `totalRefundedSet`
  everything refunded since, both in shop currency.

### SF-1 `ship_below_floor` — a paid shipping rate charged below the client's floor (built)

- **Inputs:** each shipping line's `code` (the rate's handle) and `originalPriceSet.shopMoney` (the rate's price
  before any shipping discount); rule `paid_rate_floors`: a list of `{code, floor_usd}` (at most 50) naming the rates
  that should never be free or cheap, and their minimum.
- **Fires when:** the order's shipping lines are complete (not more than one page), and at least one line whose `code`
  is listed has a pre-discount price below that code's floor (zero included).
- **Figure:** sum over those lines of `floor - pre-discount price`. **ESTIMATED** (labels attributed / medium): the
  floor is the client's stated price, not a recorded charge; it assumes the customer would have paid the floor.
- **Decision (SN-3, Dec 9 2026):** a listed paid rate whose pre-discount price is at or above the floor but which a
  shipping discount brought to 0.00 is **not** an SF-1 finding. The money not charged is a discount the store
  granted; pricing it here would put a figure on the same order as the discount agent's (discount codes are its
  job) and would assume the customer would have paid without the code. The spec's "or zero" is met for a rate
  priced zero before discounts. A leaked free-shipping code shows up in SF-2 when it forms that pattern. Open for
  Andre as Q-N4 (the tester's strict xfail stays until he decides).
- **Not flagged (false positives avoided):** a rate brought under the floor by a shipping discount (the pre-discount
  price is at or above the floor; that is a promotion, not a mispriced rate — SF-2 covers the threshold case); a
  shipping line without a `code` (custom or manual shipping); a code not in the list.
- **False positives left:** a rate deliberately free for one zone that shares its code with a paid zone (zones are
  not read: `read_shipping` is PROPOSED); a floor the client set too high. Both are the client's configuration to fix.

### SF-2 `free_ship_threshold` — free-shipping threshold met at checkout, then items refunded below it (built)

- **Inputs:** lines (ordered and current quantity, unit price, Shopify's recorded line discount allocations),
  `totalRefundedSet`, `edited`, the shipping lines' pre-discount and charged prices, `presentmentCurrencyCode`; rules
  `free_shipping_threshold_usd` (required for this rule to run), `threshold_band_usd` (default 10.00),
  `threshold_min_orders` (default 3), `standard_shipping_usd` (optional).
- **Per order:** USD presentment; not edited (an edit also lowers `currentQuantity`, and a merchant's edit is not a
  customer's return); lines and shipping lines complete; at least one shipping line (no shipping line: pickup or
  digital); checkout subtotal `S = sum(quantity x unit price) - sum(line discount allocations)` with
  `threshold <= S < threshold + band`; charged shipping `sum(discountedPriceSet) == 0`; a refund recorded
  (`0 < totalRefundedSet < totalPriceSet`: some money back, some kept) and at least one unit refunded, at least one
  kept; kept item value
  `K = sum(currentQuantity x unit price)` (before discounts, so an **upper bound** of what was kept) `< threshold`.
  Because K is an upper bound, an order this rule names certainly fell below the threshold.
- **Pattern gate:** fires only when at least `threshold_min_orders` orders in the read qualify. One return is a
  return; several orders sitting just over the threshold and refunded under it is the pattern.
- **Figure, per order (one class each, never added across classes):**
  - free by a shipping discount (`originalPriceSet` above zero): the waived pre-discount shipping, **OBSERVED**
    (labels observed / medium; cause certainty uncertain: intent is not in the data). It is read off the order. Capped at the money kept; when the cap
    lowers it, ESTIMATED (attributed / low) instead. The standard-rate figure below is capped the same way.
  - free by a zero-priced rate and `standard_shipping_usd` set: that amount, **ESTIMATED** (attributed / low):
    assumes the order would otherwise have paid the standard rate.
  - otherwise: **UNKNOWN**, no figure.
- **False positives left:** a genuine return of a wrong size or a damaged item on an order that happened to be near
  the threshold (the band and the pattern gate keep this low, not zero); a threshold that changed during the window.

### SF-3 `gateway_fee_share` — a gateway's fee share well above the store's baseline (PROPOSED, not built)

- **Inputs it would need:** each successful `SALE`/`CAPTURE` transaction's `gateway`, `amountSet.shopMoney` and
  `fees { amount type }`; rules `fee_ratio_pct` (default 150: 1.5x), `fee_min_gap_bps` (default 50),
  `gateway_min_volume_usd` (default 1,000.00), `baseline_min_volume_usd` (default 5,000.00).
- **Rule:** per gateway, `fee share = sum(fees) / sum(amounts)` as an exact fraction; the baseline is the same share
  over every other gateway. Fires when the gateway's share is at least the ratio times and the gap above the baseline,
  both volumes above their minimums.
- **Figure:** `gateway volume x (share - baseline share)`, **ESTIMATED** (assumes that volume could have gone through
  the baseline gateways at their share); per gateway, entity `platform` (the gateway name hashed if it is not an id).
  Fees refunded with a refund are subtracted (fee refunds are themselves unverified: needs a docs check).
- **False positives:** a gateway that is dearer by contract but brings sales the cheaper one would not (PayPal,
  buy-now-pay-later); international cards on one gateway and domestic on another. The figure says "assumes".
- **Why not built:** see "Fields each rule would need" — the fee field's scope is unverified.

### SF-4 `fx_below_reference` — a foreign-currency order converted below the reference rate (built)

- **Inputs:** `presentmentCurrencyCode`, `totalPriceSet.shopMoney` (USD) and `totalPriceSet.presentmentMoney`, the
  order's UTC date; rules `fx_reference_rates`: a list of `{currency, date, usd_per_unit}` (at most 1,000) the client
  or Andre supplies (no network call is ever made for a rate), `fx_min_loss_usd` (default 1.00), `fx_min_loss_bps`
  (default 200: 2%).
- **Fires when:** the presentment currency is not USD, a reference rate exists for that currency on the order's UTC
  date, and `loss = round(presentment total x usd_per_unit) - shop total` is **more than** the minimum dollars and
  **more than** the minimum share (in basis points) of the reference amount (a loss exactly at either threshold is
  not flagged; SN-2).
- **Order of checks (AEGIS data round 2):** the loss is capped at the money kept FIRST, and both minimums apply to
  the capped figure, so no reported figure is at or below the client's own minimum. An order that kept $0.50 of a
  $6.00 loss gives no finding under a $1.00 minimum; one that kept $1.01 gives $1.01 (capped). SF-1 and SF-2 have no
  figure minimum beyond "above zero", which the cap keeps (an order that kept nothing is never scored).
- **Figure:** `loss`, capped at the money kept, **ESTIMATED** (attributed / low): the reference rate is not a recorded transaction, and the
  amount actually settled in USD (after Shopify's conversion fee) is not read — the settled form needs the payouts
  scope (PROPOSED). It assumes the store's settlement follows the order's recorded shop-currency total.
- **Not flagged:** a date with no reference rate (no guess, no nearest-day fill); USD orders.
- **False positives left:** a reference rate from a source with a different fixing time than Shopify's; a store that
  prices foreign markets by hand on purpose (Markets fixed prices) — the loss is then a pricing choice. The text says
  both.

## Evidence on each finding

Every finding names the order (`shopify-order-<id>`), the rule's methodology id, the inputs it compared (rate code,
pre-discount and charged shipping, floor; or subtotal, threshold, kept value, refund; or presentment total, rate,
shop total) and its assumption. `customer_id` is `not-collected`: nothing about a person is read.

## Known open items

- **Q-N1 — still OPEN; a code-only fix is not possible (checked Dec 9 2026, AEGIS data round 2).**
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` pins the e-commerce side of
  `agents/dollar_range.py` `CLASSES` to a fixed list of eight agent modules (line 146-149) AND requires their classes
  to equal every `LeakCategory` value, one class each (lines 150-152). With `shipping_fee_leak` in `LeakCategory`:
  without a `CLASSES` entry, line 150 fails ("Extra items in the right set: 'shipping_fee_leak'"); with
  `"shipping-fee-leaks-v1": ("shipping_fee_leak",)` added, line 149 fails instead ("Extra items in the right set:
  'shipping-fee-leaks-v1'") — measured, 1 failed / 161 passed either way. No `CLASSES` change satisfies both lines
  while the category exists, so the entry was NOT added (it would also change what RR-P3 accepts for pricing, an
  Andre decision). Resolving it needs Andre's named approval to add `shipping_fee_leaks` to that test's module tuple
  together with the `CLASSES` entry (the Q-N1 proposal), decided with Q-A1 / Q-I1 / Q-J1 / Q-M1. Details in
  `/home/claude/briefs/shipfee-questions.md`.
- **Cross-agent overlap (OPEN, needs Andre's ruling).** The money-kept cap binds inside this agent only. On one PAID
  order, discount-misuse (main code) and SF-1 can each report a figure within its own bound that together exceed the
  money kept (AEGIS r2: $10.00 + $5.00 on $5.00 kept). The overlap is disclosed (`find_overlapping_entities`; the
  report says not to add the two figures). Andre to rule whether the rule binds per order across agents (a per-order
  cap at correlation or report time) or per agent with the disclosure. Not changed.
- **Tax inside "money kept" (OPEN, needs Andre's ruling or a query change).** Money kept is shop total less refunded,
  and the shop total includes collected sales tax, so a figure can be bounded by tax money (AEGIS r2: $3.60 kept, all
  tax, gives SF-1 $3.60). Fix options: read `totalTaxSet` (PROPOSED query change) or Andre rules that tax counts as
  money that moved. Not changed.
- **`tests/_store_fakes.py` (OPEN, test-verification ruling).** The builder widened FakeShopify's query assertion to
  accept `ORDERS_QUERY` or `ORDERS_QUERY_SHIPPING_FEE`; compensated by `test_lane_n_switch_off` pinning main's query
  sha256 and AEGIS's parity probe. Not changed.
