# ADR 0020 amendment (DRAFT) — read-only variant price and cost reads for margin leaks

Status: **PROPOSED — needs Andre's approval.** Not in force. Written by eng-leak-21 (Lane R), Dec 9 2026. The code
ships **switched off**; nothing below changes what a connected store is asked for until Andre approves this
amendment and turns both switches on for a named client. ADR 0020 stays read-only: no write scope in any mode.

## What changes in ADR 0020

### Section 4 "Minimum scopes" — proposed addition

- **Margin scopes (only for a connection with margin reads on):** `read_products` (product variants, their product's
  status and Online Store URL, `LineItem.variant`) and `read_inventory` (the inventory item's `unitCost`). With
  margin reads on, both are **required** (`STORE_SCOPE_MISSING` otherwise, before any order is read); with margin
  reads off, either one is `STORE_TOKEN_EXCESS_SCOPE`, exactly as today. **Unverified: needs a docs check** that
  `InventoryItem.unitCost` needs `read_inventory` and nothing more.
- **Unchanged and absolute:** any `write_*` scope is `STORE_TOKEN_HAS_WRITE_SCOPE` in every mode, checked first. Any
  other read scope (`read_customers`, ...) stays `STORE_TOKEN_EXCESS_SCOPE`.

### Section 4 "GraphQL Admin API only, read-only" — two more query constants

- `RrMarginVariants`: `productVariants(first: $first, after: $after)`, fields `legacyResourceId availableForSale
  price compareAtPrice inventoryItem { unitCost { amount currencyCode } } product { legacyResourceId status
  onlineStoreUrl }`; 50 per page, halved on `MAX_COST_EXCEEDED`; at most 2,500 variants and 200 pages per sync.
- `RrOrders` in its margins form (`ORDERS_QUERY_MARGINS`): `ORDERS_QUERY` with `variant { legacyResourceId }` on each
  line item. Sent **instead of** `ORDERS_QUERY` only with margin reads on.
- Not requested: titles, descriptions, SKUs beyond what `ORDERS_QUERY` already reads, vendors, inventory levels,
  locations, anything about a customer. Same session, deadline, cost budget, throttle handling, size cap and strict
  parsing as the orders read. Field names: **unverified: needs a docs check**; a wrong one fails closed.

### Section 3 "Credentials" — the two switches (both default OFF)

1. Environment `RR_STORE_MARGIN_CHECKS_ENABLED=1` on detection-py (anything else is off).
2. `"margin_reads": true` on the client's entry in `RR_STORE_CONNECTIONS_FILE` (default false), written by Andre
   when he approves margin reads for that client. With the environment switch on, changing it drops the client's
   held snapshot.

### Section 6 "Minimisation" — what is kept

Only records a margin rule selects: per variant id, product id, availability, price, compare-at price and recorded
unit cost; per below-cost order line, order id, line position, variant id, units, unit price, the line-level
discount total, the variant's recorded unit cost and whether an order-level discount was also on the line. Counts
only for everything else. The Online Store URL is read as a published / not-published signal and dropped. In memory
only, with the same retention as the order snapshot. The ledger's completion record gains the counts (numbers and
reason codes, no store text).

### Section 8 "The scan" — one more agent

`margin-leaks-v1` (docs/rr/margin-leaks.md) runs on a store scan only when the snapshot carries `margins`. MR-1 and
MR-2 findings are evidence class UNKNOWN (no dollar figure); MR-3 findings are ESTIMATED (attributed/low), never
projected. A failed or cut-short variant read lists the check NOT COVERED. Without margin records it does not run
and the report does not list it.

### Section 9 "Connecting a store" — the merchant's steps change

The merchant adds **`read_products`** and **`read_inventory`** to the app's Admin API access scopes (still no
`write_` scope) and approves them on the install. The data-processing notice adds "product variants, their prices
and the unit costs you recorded (no customer data)". The merchant should know the check uses the cost **as
recorded in Shopify today**.

## Why this is safe to approve

- Read scopes only; the write refusal is unchanged and tested in both modes (`tests/test_margin_leaks.py`).
- No customer data: variant and inventory-cost objects hold none; the queries ask for no customer field (pinned by a
  test over the query text).
- Off by default twice over; with either switch off, the sync answer, snapshot bytes, status, ledger events and
  queries sent are pinned to what base 87e98a58 gives for the same fake store.

## What Andre is asked to decide

1. Approve or refuse `read_products` + `read_inventory` as optional, per-client read scopes for margin checks (and
   whether they are shared with Lane A's catalog amendment, which also proposes `read_products`).
2. If approved: which client(s) get `"margin_reads": true`, and when the environment switch is set in deployment.
3. The open questions in `/home/claude/briefs/margin-questions.md` (Q-R1 test expectation, Q-R3 cost history,
   Q-R4 overlap with coupon leaks).

## Unverified

Every Shopify field and scope named above (no web access on Dec 9 2026). No real store was read.
