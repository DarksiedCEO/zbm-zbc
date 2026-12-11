# ADR 0020 amendment — order total and per-line refund amounts for the refund-anomaly check (Lane J)

Status: **APPROVED BY ANDRE 2026-12-09 (voice, "yes on everything", relayed by the coordinator).** Approval covers
exactly the two read-only reads below (Q-J3 / RQ-2 and the per-line refund amounts AEGIS data round 3 asked for),
behind the existing default-OFF switch `RR_STORE_REFUND_CHECKS_ENABLED`. Written by eng-leak-38, Dec 9 2026, branch
`claude/rr-leak-38-20261209`. Not approved and not built on Dec 9: any customer field (Q-J2 stays open), any new
scope, any other Refund field.

**Extended Dec 11 2026 (eng-leak-40, branch `claude/rr-leak-40-20261211`)** with two further reads Andre approved on
Dec 9 2026 (voice; listed in the coordinator's day brief of Dec 11 2026): **RQ-4** `Refund.orderAdjustments`
(section "RQ-4" below) and **customer identity for same-customer matching**, `Order.customer.id` ONLY (section
"Customer matching" below; closes Q-J2 for Lane J). Still not approved: any other customer field, any new scope,
any other Refund field. **Shopify field names and meanings are UNVERIFIED** (no web access on Dec 9 2026): the docs
check below must be done before the switch is set for a client.

## What changes in ADR 0020

### Section 4 "GraphQL Admin API only, read-only"

A second form of the orders query, `ORDERS_QUERY_REFUNDS` (`services/detection-py/src/store_connector/
shopify_models.py`), sent **instead of** `ORDERS_QUERY` only when detection-py runs with
`RR_STORE_REFUND_CHECKS_ENABLED=1`. It is today's query with, on each order:

- `totalPriceSet { shopMoney { amount currencyCode } }`
- `refunds(first: 5) { refundLineItems(first: 25) { pageInfo { hasNextPage } nodes { lineItem { id }
  subtotalSet { shopMoney { amount currencyCode } } } } }`

and, on each line item, `id` (only to match a refund line to its line). Same variables, session, deadline, cost
budget (page size still halves on `MAX_COST_EXCEEDED`), size cap and strict parsing (`OrderNodeRefunds` forbids any
other field). `ORDERS_QUERY` itself is unchanged; a test pins its SHA-256 to main's
(`d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4`).

**Not requested:** the customer or anything about a person; the refund's note, transactions, created time, staff
member, order adjustments, shipping lines, duties; the refund line's price, quantity, tax, restock type or location;
presentment money.

**Fails toward NOT COVERED, never a wrong figure.** If Shopify answers the refund form with any GraphQL error other
than throttling, cost, shop state or a server error (an unknown field name, a denied field), with data its strict
model does not accept, or refuses it as too costly even one order per page, the same page is asked again with
`ORDERS_QUERY` and so is the rest of the read: the order agents get exactly the switch-off data, no refund record is
kept, and `refund-anomalies-v1` is listed NOT COVERED (`records_dropped`: `refund_fields_refused`,
`refund_fields_unparsed`, `refund_query_too_costly`) in the coverage note and the ledger's completed-read payload.
Per order, refund lines are used only when all of them could be (fewer than 5 refunds, no refund line page cut,
USD, each naming one of the order's line ids, the order's lines complete); otherwise R1 takes no money from that
order and discloses it. A total that is not USD or not readable is left empty (R2 then uses its allowance rule).

### Section 4 "Minimum scopes" — unchanged

`read_orders` (required) and `read_all_orders` (optional). Any other scope is still `STORE_TOKEN_EXCESS_SCOPE`.
Whether `read_orders` covers `Order.refunds` and `RefundLineItem` is item D5 of the docs check.

### Section 6 "Minimisation" — what is kept

Per order, only with the switch on: the order total in USD; per line, the money refunded on it (the sum of its
refund lines' subtotals) and a flag saying whether every refund line was read. Line item ids are used to match and
then dropped (not in the snapshot). No person, no address, no note.

## Docs check (do before setting the switch for a client)

Each item: the field, what the code assumes, and what happens if the assumption is wrong.

| Id | Field / fact to check | Assumed | If wrong |
|---|---|---|---|
| D1 | `Order.refunds(first: Int)` | a plain list `[Refund!]!` taking `first` (not a connection) | GraphQL error or unparsed answer -> NOT COVERED (tested) |
| D2 | `Order.totalPriceSet` | exists; "total price of the order ... includes taxes and discounts", shipping included, before returns; whether it includes tips, duties, or charges added after the order | name wrong -> NOT COVERED. Meaning wrong (e.g. excludes a later charge) -> an R2 figure could count money that was charged; R2 stays ESTIMATED until checked |
| D3 | `Refund.refundLineItems(first: Int)` and `RefundLineItem.subtotalSet` | a connection with `pageInfo` and `nodes`; `subtotalSet` = money returned for those units after the line's discounts, before tax, **net of any restocking fee or refund discrepancy** | name or shape wrong -> NOT COVERED. If `subtotalSet` is gross of a fee kept outside the refund lines (e.g. a `REFUND_DISCREPANCY` order adjustment) and the same refund returned shipping or tax, R1 credits the fee to the SKU (bounded by the order's refund). Remedy needs `Refund.orderAdjustments` or the refund's own total: a separate approval |
| D4 | `RefundLineItem.lineItem { id }`, `LineItem.id` | both present; the id is `gid://shopify/LineItem/<digits>` | name wrong -> NOT COVERED; format wrong -> the strict model refuses it -> NOT COVERED |
| D5 | scope and protected-data level of `Order.refunds` / `RefundLineItem` | covered by `read_orders`; Level 1 protected customer data like the orders already read (S11 lists refunds) | a denied field -> NOT COVERED |
| D6 | query cost of `refunds(first: 5) x refundLineItems(first: 25)` per order | fits the 1,000-point cap at a page size >= 1 | too costly at page size 1 -> NOT COVERED (tested) |
| D7 | exchanges | an exchanged item with no money back has no refund line, or one with a $0.00 subtotal | if Shopify records the returned item's full value on a refund line while the money goes to the new item, R1 would credit an exchange: same remedy as D3 |

## What it costs

- The detect route's computed worst-case body (1,000 orders x 50 lines) grows from 37 MiB to **40 MiB** (one more
  money field per line, one per order); main's `tests/test_request_limits.py` pins 35 MiB (RQ-3, decided elsewhere).
- Snapshot bytes per order with the switch on grow by the same fields; the RF-2 drop (records dropped, NOT COVERED)
  still applies when they do not fit.
- Read cost: the nested refund lines make each orders page costlier, so Shopify may halve the page size more often.

## Merge note

Lane N (`docs/adr/0020-amendment-draft-shipping-fee-fields.md`, PROPOSED) adds another form of the same query with
`totalPriceSet` (plus presentment money) and shipping lines behind its own switch. When both switches are on, the
two forms must be combined into one (one `totalPriceSet` selection).

## RQ-4: order adjustments of each refund (APPROVED BY ANDRE 2026-12-09, voice, RQ-4)

Built Dec 11 2026 (eng-leak-40). Closes the D3 residual: a restocking fee or other adjustment the merchant kept must
never be credited to a SKU.

**Read** (only with `RR_STORE_REFUND_CHECKS_ENABLED=1`, inside `ORDERS_QUERY_REFUNDS`, on each refund):
`orderAdjustments(first: 10) { pageInfo { hasNextPage } nodes { amountSet { shopMoney { amount currencyCode } } } }`.
Not requested: the adjustment's reason or kind, its tax, its id. Same variables, deadline, cost budget, size cap
and strict parsing (`RefundNode` now requires `orderAdjustments`; `OrderAdjustmentNode` forbids any other field).

**Use** (`store_connector/refunds.py`): per refund, the sum of the absolute amounts of its adjustments is taken off
EVERY refund line of that refund, each floored at $0.00, before the line's money is summed. Which line a fee belongs
to is not in the answer and the sign of the amount is unverified, so every line bears all of it: a line's money can
only come out at or below what was given back for it, never above. A refund with no refund line credits no SKU, so
its adjustments are not counted. The record keeps `refund_adjustments_usd` (the adjustments taken off, absent when
none) only so an R1 finding can disclose it in dollars.

**Fallback, same rule as the rest of the refund form:** any GraphQL error other than throttling, cost, shop state or
a server error, or an answer the strict model does not accept (e.g. `orderAdjustments` as a plain list), makes the
page and the rest of the read use `ORDERS_QUERY`; no refund record is kept and `refund-anomalies-v1` is NOT COVERED
(`refund_fields_refused` / `refund_fields_unparsed` / `refund_query_too_costly`). Per order, an adjustment page cut,
a non-USD adjustment or an amount below a cent makes that order's refund lines unused (`refund_lines_read` false:
R1 takes no money from it and discloses it). Never a figure from a field that was not read in full.

**Measured** (the AEGIS P13 FEE+TAX+SHIP grid, 1,008 orders, through the connector translation and `_attribute`;
probe `/home/claude/scratch-leak40/probes/p13_fee_grid_rq4.py`, output `out/p13_rq4.out`):

| Refund line / fee as Shopify might record it (UNVERIFIED) | Credited above the money back | Credited below | Disclosed |
|---|---|---|---|
| line gross, fee an adjustment, negative amount | **$0.00** (was $6,631.67) | $0.00 | $8,056.80 |
| line gross, fee an adjustment, positive amount | **$0.00** | $0.00 | $8,056.80 |
| line net of the fee, no adjustment | $0.00 | $0.00 | $0.00 |
| line net of the fee AND the fee also an adjustment | $0.00 | $8,056.80 (1,008 cases) | $8,056.80 |
| line gross, fee recorded in no field this query reads | $6,631.67 (unchanged) | $0.00 | $0.00 |

The last row is the one RQ-4 cannot close: if Shopify keeps a restocking fee somewhere other than the refund line's
subtotal or the refund's order adjustments (for example on a return's own fee object), R1 still credits it, bounded
by the order's refund. Docs check D8 decides which row is real.

## Customer matching: `Order.customer.id` ONLY (APPROVED BY ANDRE 2026-12-09, voice)

Built Dec 11 2026 (eng-leak-40). Terms of the approval, as built:

- **Own switch, default off:** `RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED=1`, only together with
  `RR_STORE_REFUND_CHECKS_ENABLED=1` and `RR_STORE_CUSTOMER_MATCH_KEY` (at least 32 printable characters, no
  surrounding spaces). Anything else with the switch on refuses to start (`ValueError`); the key is never printed.
- **Off = byte-identical:** the request bodies are exactly the refund form's (`ORDERS_QUERY_REFUNDS`), and the
  snapshot, the coverage note, `GET /stores/{id}/status` and the ledger records carry no customer key, count or
  note (tested; `customer_key` is left out of a record when absent). Both switches off: main's `ORDERS_QUERY`.
- **Read:** `ORDERS_QUERY_REFUNDS_CUSTOMER` = the refund form plus `customer { id }` on the order, nothing else
  (`CustomerRef` forbids any other field: an answer with, say, an email is refused, never stored). `customer` stays in
  `FORBIDDEN_FIELDS`; this one query is the exception, and a test pins that it is the refund form plus exactly that
  selection.
- **Kept only as a keyed HMAC-SHA-256** (stdlib `hmac`, not hand-rolled): `hmac-sha256-` + HMAC(key,
  `rr-customer-v1 \x1f client_id \x1f shop \x1f customer gid`). Scoped to the client and shop (the same customer of
  two stores gets unrelated keys). The id itself is dropped after hashing; it is never in the snapshot, a finding, a
  report, a log or the ledger (tested on each). The record field is `customer_key`; the detect route refuses any
  value that is not that exact shape (422, the value not echoed).
- **Used only for same-customer matching where it makes the figure more accurate: R1.** When one customer refunded
  at least two of a SKU's units, R1 works its figure again without that customer's units and money and keeps the
  smaller figure; if without them the SKU is no longer an outlier (volumes, ratio, gap), it gives no figure. This
  is the doc's named false positive ("a wholesale customer returning a bulk order"). It can only lower or remove a
  figure. Guest orders (no customer) are never matched to each other. The finding states counts only ("one customer
  (not named) accounts for N of the M refunded units").
- **Fallback:** the customer form refused, unparsed, or too costly at one order a page -> the same page with the
  refund form, which keeps its own fallback. No record then carries a key, not even those of pages read with the
  customer form before the refusal (never a partial match); `coverage.refunds.customer_match.keys_dropped` says why
  (`customer_field_refused`, `customer_field_unparsed`, `customer_query_too_costly`). The findings are then exactly
  the switch-off findings (tested).
- **Not built:** a repeat-refunder finding (it would need a rule and an entity for a person; not in the approval as
  relayed: "used only for same-customer matching where it makes the figure more accurate").

## Docs check, added Dec 11 2026 (do before setting either switch for a client; unverified: no web access)

| Id | Field / fact to check | Assumed | If wrong |
|---|---|---|---|
| D8 | where Shopify records a restocking fee or refund discrepancy the merchant kept | as an `OrderAdjustment` on the refund (`Refund.orderAdjustments`), or already netted out of `RefundLineItem.subtotalSet` | if it is elsewhere (e.g. a return's own fee object) and the subtotal is gross, the RQ-4 table's last row applies: R1 can still credit the fee (bounded by the order's refund) |
| D9 | `Refund.orderAdjustments(first: Int)` and `OrderAdjustment.amountSet` | a connection with `pageInfo` and `nodes`; `amountSet` a `MoneyBag`; sign either way | name or shape wrong -> NOT COVERED (tested). The absolute value is used, so the sign does not matter |
| D10 | whether `amountSet` includes the adjustment's tax | either (the absolute amount is only ever taken off a credit) | if it excludes tax kept on the fee, R1 may still credit that tax: bounded by the order's refund |
| D11 | `Order.customer { id }`: name, nullability, gid format `gid://shopify/Customer/<digits>` | nullable (guest orders), that format | name wrong -> customer keys dropped, check still covered (tested); format wrong -> refused -> keys dropped |
| D12 | scope and protected customer data level for `Order.customer.id` | readable with `read_orders` and Level 1 protected customer data approval (the app's existing level); no `read_customers` | ACCESS_DENIED -> keys dropped (tested). If `read_customers` is required the connector refuses that scope today (`STORE_TOKEN_EXCESS_SCOPE`): a scope change needs Andre |
| D13 | whether a merged or deleted customer keeps the same id across orders | the id is stable for the window read | if not, two orders of one person look like two customers: the figure stays at the switch-off figure for them (never higher) |
| D14 | query cost of `orderAdjustments(first: 10)` and `customer { id }` per order | fits the 1,000-point cap at a page size >= 1 | too costly at page size 1 -> customer dropped first, then the refund form (both tested) |

## What it costs (Dec 11 2026)

- Detect route body: each record may carry `refund_adjustments_usd` (one money field) and `customer_key` (76
  characters). Computed worst case of `RefundAnomaliesRequest`: 31.27 MiB -> **31.77 MiB**; the route limit (worst
  case x headroom, rounded up to a MiB) stays **40 MiB**. `tests/test_request_limits.py` still pins 35 MiB and is not
  edited here (the 40 MiB re-pin happens at the integration merge, as approved).
- Snapshot: up to about 90 bytes more per order with customer matching on; the RF-2 drop still applies.
- Read cost: the refund form asks for up to 5 x 10 more nested nodes per order; Shopify may halve the page size more
  often.
