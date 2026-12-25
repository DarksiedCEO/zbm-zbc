# ADR 0020 amendment — read-only catalog and navigation scopes for broken store flows

Status: **ACCEPTED by Andre, Dec 25 2026**: the product catalog at 08:06 PT, the store menus at 08:50 PT, for the paid
audit. Its text is in ADR 0020 (sections 3, 4, 6, 8 and 9) since that day. Written by eng-leak-1 (Lane A), Dec 8 2026,
after the founder decision (Dec 8, 22:15 PT) that broken store flows is the first sellable leak type and that ADR 0020
stays read-only with no write scopes. **Both switches stay off by default**: nothing below changes what a connected store
is asked for until Andre turns on the switch in the deployment and the one of a named client. Every write right stays
refused. The file keeps the word "draft" in its name because the code refers to it by that name.

## What changes in ADR 0020

### Section 4 "Minimum scopes" — replacement text

- **Minimum scopes (orders):** `read_orders` (required) and `read_all_orders` (optional), unchanged.
- **Catalog scopes (only for a connection with catalog reads on):** `read_products` (products, variants,
  collections — Shopify: the `Product`, `ProductVariant` and `Collection` objects "Require `read_products` access
  scope") and `read_online_store_navigation` (menus — the `Menu` object "Requires `read_online_store_navigation`
  access scope"). With catalog reads on, both are **required**; with catalog reads off, either one is
  `STORE_TOKEN_EXCESS_SCOPE`, exactly as today.
- **Unchanged and absolute:** any `write_*` scope is `STORE_TOKEN_HAS_WRITE_SCOPE` in every mode, checked first —
  before the token is used (client credentials) or before any order or catalog page is read (preflight). Any other
  read scope (`read_customers`, `read_inventory`, `read_publications`, `read_themes`, ...) stays
  `STORE_TOKEN_EXCESS_SCOPE`.

### Section 4 "GraphQL Admin API only, read-only" — three more query constants

`RrProducts`, `RrCollections`, `RrMenus` (`store_connector/shopify_models.py`), variables `$first` / `$after` only.
Fields requested: product `legacyResourceId handle status onlineStoreUrl` and the first 50 variants'
`legacyResourceId availableForSale price inventoryPolicy`; collection `legacyResourceId handle productsCount { count
precision }`; menu `handle` and items (3 levels) `id title type resourceId url`. **Not** requested: product titles,
descriptions, images, vendors, tags, inventory items, costs, anything about a customer. If Shopify refuses `url`, the
menus are read again without it (`catalog_fields_refused: ["menu_item_url"]` in the coverage note). Same session,
deadline, cost budget, throttle handling, size cap and strict parsing as the orders read; caps 500 products, 250
collections, 50 menus, 500 menu items.

### Section 3 "Credentials" — the two switches (both default OFF)

1. Environment `RR_STORE_CATALOG_READS_ENABLED=1` on detection-py (anything else is off).
2. `"catalog_reads": true` on the client's entry in `RR_STORE_CONNECTIONS_FILE` (default false), written by Andre
   when he approves catalog reads for that client. Changing it drops the client's held snapshot.

`GET /stores/{client}/status` carries `catalog_reads` (true only when both switches are on) only while switch 1 is
on; with it off the status is exactly the pre-amendment one.

### Section 6 "Minimisation" — what is kept

Per product: id, plain-ASCII handle, status, a boolean "published to the Online Store" (the URL is dropped), up to
50 variants (id, availability, price, inventory policy). Per collection: id, handle, product count and precision.
Per menu item: id, menu handle, the first 64 printable characters of its title, type, depth, and the product or
collection id it links to. **The `url` of a menu item is read and dropped at once** (changed Dec 24 2026; before, it was
not requested): while the answer is in hand, a link that was typed in as an address becomes one word: `outside`,
`own_product` or `own_collection` with the handle, `own_other`, or `unknown` for everything odd
(`store_connector/typed_link.py`). "Own" is the shop's myshopify domain, a relative address, or the one host its
products' `onlineStoreUrl` carries. The address is in no kept page, no snapshot, no ledger entry, no log and no error,
because it can hold anything: a name, a key, an attack. In memory only, with the same retention as the order snapshot.

### Section 8 "The scan" — one more agent

`broken-store-flows-v1` (docs/rr/broken-store-flows.md) runs on a store scan only when the snapshot carries a
catalog; its findings are evidence class UNKNOWN (no dollar figure) and the client report lists it as a covered
check. Without a catalog it does not run and the report does not list it.

### Section 9 "Connecting a store" — the merchant's steps change

The merchant (or Andre for the client's own Dev Dashboard app) adds **`read_products`** and
**`read_online_store_navigation`** to the app's Admin API access scopes — still no `write_` scope — and approves the
new scopes on the install. The data-processing notice to the merchant must add "products, collections and
navigation menus (no customer data)".

## Why this is safe

- Read scopes only; the write refusal is unchanged and is tested in both modes
  (`tests/test_store_catalog.py`, `tests/test_store_connector.py::test_scope_policy`).
- No customer data: catalog objects hold none, and the queries ask for no customer field (pinned by a test over the
  query text).
- Off by default twice over; with either switch off, the connector behaves byte-for-byte as before this amendment (no
  catalog query is sent; tested).

## What Andre decided, and what is still open

1. **Approved Dec 25 2026:** `read_products` and `read_online_store_navigation` as optional, per-client read scopes.
2. **Still Andre's, for each client:** who gets `"catalog_reads": true`, and when the switch is set in the deployment.
3. **Not approved, not asked for:** `read_publications` (Q-A2). Without it, a menu link to an unpublished collection is not
   detected.
4. Q-A1, a test expectation, was settled apart from this amendment (`docs/rr/wiring-lane-h.md`).

## Unverified

The field and scope facts above are from shopify.dev's 2026-10 Admin GraphQL reference pages (Product,
ProductVariant, Collection, Menu, MenuItem, MenuItemType, CountPrecision), read Dec 8 2026. No real store was read;
whether `onlineStoreUrl` needs any scope beyond `read_products` is not stated there and is assumed not, and the same for
`MenuItem.url` beside `read_online_store_navigation`.
