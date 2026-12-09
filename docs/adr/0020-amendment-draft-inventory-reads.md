# ADR 0020 amendment (DRAFT) — read-only variant stock reads for inventory leaks

Status: **PROPOSED — needs Andre's approval.** Not in force. Written by eng-leak-28 (Lane S), Dec 9 2026. The code
ships **switched off**; nothing below changes what a connected store is asked for until Andre approves this
amendment and turns both switches on for a named client. ADR 0020 stays read-only: no write scope in any mode, and
the inventory check only detects (any fix is advice a person applies in Shopify).

## What changes in ADR 0020

### Section 4 "Minimum scopes" — proposed addition

- **Inventory scopes (only for a connection with inventory reads on):** `read_products` (product variants, their
  product's status, Online Store URL and collection membership, `LineItem.variant`) and `read_inventory`
  (`inventoryQuantity`, `inventoryPolicy`, `InventoryItem.tracked`, `InventoryItem.inventoryLevels` and their
  `incoming` quantity). With inventory reads on, both are **required** (`STORE_SCOPE_MISSING` otherwise, before any
  order is read); with inventory reads off, either one is `STORE_TOKEN_EXCESS_SCOPE`, exactly as today.
- **Unverified: needs a docs check:** whether `InventoryItem.inventoryLevels` also needs `read_locations`; whether
  `ProductVariant.inventoryQuantity` needs `read_inventory` or `read_products`; whether `Product.collections` needs
  only `read_products`. If a further scope is needed, the read fails closed (`STORE_AUTH_REFUSED` on the variants
  read: the inventory check is NOT COVERED and the orders still sync) until this draft is corrected.
- **Unchanged and absolute:** any `write_*` scope is `STORE_TOKEN_HAS_WRITE_SCOPE` in every mode, checked first. Any
  other read scope (`read_customers`, ...) stays `STORE_TOKEN_EXCESS_SCOPE`.
- Lane R (margin reads) proposes the **same two scopes**. One decision can cover both; at merge the scope check must
  allow the union when both switches are on (see docs/rr/wiring-lane-s.md "Seams").

### Section 4 "GraphQL Admin API only, read-only" — two more query constants

- `RrInventoryVariants` (`INVENTORY_VARIANTS_QUERY`): `productVariants(first: $first, after: $after)`, fields
  `legacyResourceId availableForSale inventoryPolicy inventoryQuantity inventoryItem { tracked inventoryLevels(first:
  10) { pageInfo { hasNextPage } nodes { quantities(names: ["incoming"]) { quantity } } } } product { legacyResourceId
  status onlineStoreUrl collections(first: 1) { nodes { id } } }`; 25 per page, halved on `MAX_COST_EXCEEDED`; at most
  2,500 variants and 200 pages per sync.
- `RrOrders` in its inventory form (`ORDERS_QUERY_INVENTORY`): `ORDERS_QUERY` with `variant { legacyResourceId }` on
  each line item (the same string as Lane R's `ORDERS_QUERY_MARGINS`). Sent **instead of** `ORDERS_QUERY` only with
  inventory reads on.
- Not requested: titles, SKUs beyond what `ORDERS_QUERY` already reads, location names or addresses, quantity names,
  menus, anything about a customer. Same session, deadline, cost budget, throttle handling and size cap as the orders
  read. Page-level parsing is strict (a malformed page fails the variants read: NOT COVERED, orders kept); each
  variant and each line's `variant` is parsed on its own, so one odd record is counted and dropped, never echoed, and
  never fails the sync.

### Fields to check against the Shopify Admin GraphQL 2026-10 docs (each **unverified: needs a docs check**)

| Field | Assumed type / meaning |
|---|---|
| `QueryRoot.productVariants(first, after)` | connection of `ProductVariant`, flat over all products |
| `ProductVariant.inventoryPolicy` | enum `ProductVariantInventoryPolicy`: `DENY` / `CONTINUE` |
| `ProductVariant.inventoryQuantity` | nullable `Int`, the sellable quantity across locations |
| `ProductVariant.availableForSale` | `Boolean!` |
| `InventoryItem.tracked` | `Boolean!` (false: Shopify keeps no count) |
| `InventoryItem.inventoryLevels(first)` | connection of `InventoryLevel`, one per location |
| `InventoryLevel.quantities(names: ["incoming"])` | list of `InventoryQuantity { quantity: Int! }`, one per name |
| `Product.collections(first: 1) { nodes { id } }` | connection; non-empty = in at least one collection |
| `Product.status`, `Product.onlineStoreUrl` | as Lane A / Lane R assume |
| `LineItem.variant { legacyResourceId }` | nullable (custom item or deleted variant) |

### Section 3 "Credentials" — the two switches (both default OFF)

1. Environment `RR_STORE_INVENTORY_CHECKS_ENABLED=1` on detection-py (anything else is off).
2. `"inventory_reads": true` on the client's entry in `RR_STORE_CONNECTIONS_FILE` (default false), written by Andre
   when he approves inventory reads for that client. With the environment switch on, changing it drops the client's
   held snapshot.

### Section 6 "Minimisation" — what is kept

Only records an inventory rule selects: per variant id, product id, on sale online (a decision; the URL is dropped),
available for sale, policy (DENY / CONTINUE / UNKNOWN), available stock, stock on the way, in a collection (a
decision; the collection id is dropped), the count of the read window's orders and units for the variant, and at most
ten of those orders' ids. No price, no amount, no customer. Counts only for everything else. In memory only, with the
same retention as the order snapshot. The ledger's completion record gains the counts (numbers and reason codes, no
store text).

### Section 8 "The scan" — one more agent

`inventory-leaks-v1` (docs/rr/inventory-leaks.md) runs on a store scan only when the snapshot carries `inventory`.
Every finding is evidence class UNKNOWN with **no dollar figure**; never projected. A failed or cut-short variant read,
or a read where no variant with tracked stock could be judged, lists the check NOT COVERED. Without inventory records
it does not run and the report does not list it.

### Section 9 "Connecting a store" — the merchant's steps change

The merchant adds **`read_products`** and **`read_inventory`** to the app's Admin API access scopes (still no `write_`
scope; and `read_locations` if the docs check says so) and approves them on the install. The data-processing notice
adds "product variants, their stock counts and selling policy (no customer data)".

## Rollback

See docs/rr/wiring-lane-s.md "Runbook". In short: re-scope the token first, then switch off; remove
`"inventory_reads"` from every connections entry before deploying main (main refuses unknown keys).

## What Andre is asked to decide

1. Approve or refuse `read_products` + `read_inventory` as optional, per-client read scopes for inventory checks
   (shared with Lane R's margin amendment and Lane A's catalog amendment).
2. If approved: which client(s) get `"inventory_reads": true`, and when the environment switch is set in deployment.
3. The open questions in `/home/claude/briefs/inventory-questions.md` (Q-S1..).

## Unverified

Every Shopify field and scope named above (no web access on Dec 9 2026). No real store was read.
