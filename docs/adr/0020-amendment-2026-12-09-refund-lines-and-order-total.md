# ADR 0020 amendment — order total and per-line refund amounts for the refund-anomaly check (Lane J)

Status: **APPROVED BY ANDRE 2026-12-09 (voice, "yes on everything", relayed by the coordinator).** Approval covers
exactly the two read-only reads below (Q-J3 / RQ-2 and the per-line refund amounts AEGIS data round 3 asked for),
behind the existing default-OFF switch `RR_STORE_REFUND_CHECKS_ENABLED`. Written by eng-leak-38, Dec 9 2026, branch
`claude/rr-leak-38-20261209`. Not approved and not built: any customer field (Q-J2 stays open), any new scope, any
other Refund field. **Shopify field names and meanings are UNVERIFIED** (no web access on Dec 9 2026): the docs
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
