# Revenue Recovery leak type: broken store flows (Lane A, first sellable leak type)

Status: **spec for agent `broken-store-flows-v1`** (detection-py `src/agents/broken_store_flows.py`). Founder
decision Dec 8 2026, 22:15 PT: broken store flows is the first sellable leak type; ADR 0020 stays read-only (no
write scope). The data these checks need is read under the read-only scope amendment
(`docs/adr/0020-amendment-draft-read-catalog.md`, **accepted by Andre Dec 25 2026**, now in ADR 0020), and only when both of
its switches are on, the deployment's and the client's; both are off by default. Until then the agent does not run on a
connected store and the client report does not list it.

A *broken store flow* is a path a shopper can take on the Online Store that cannot end in a purchase, caused by the
store's own catalog or navigation set-up. Every check below is **deterministic**: the same catalog snapshot always
gives the same findings, with no model, sampling, threshold tuning or LLM. Every check reads only catalog and
navigation data (products, variants, collections, menus); none reads an order, a customer or a theme.

## Inputs (the snapshot's `catalog` object)

Read by the store connector with the query constants in `store_connector/shopify_models.py`
(`RrProducts`, `RrCollections`, `RrMenus`, API version `2026-10`), minimised by `store_connector/catalog.py` into
`zbm_schema.catalog.StoreCatalog`:

| Field | From Shopify (Admin GraphQL 2026-10) | Kept as |
|---|---|---|
| product id | `Product.legacyResourceId` | `shopify-product-<id>`, `<id>` canonical (leading zeros dropped; zero refused) |
| product handle | `Product.handle` | the handle if it is 1-128 of `[a-z0-9-]`, else null |
| product status | `Product.status` (`ACTIVE`, `ARCHIVED`, `DRAFT`, `UNLISTED`) | as is |
| published to Online Store | `Product.onlineStoreUrl` ("null if the product isn't published to the online store") | boolean only; the URL is not kept. Null **or blank** (`""`, spaces) is NOT published (round 2, R4): a blank URL is no page a shopper can open |
| variants | `Product.variants(first: 50)` | up to 50; `variants_complete` false when `pageInfo.hasNextPage` |
| variant id | `ProductVariant.legacyResourceId` | `shopify-variant-<id>` |
| variant availability | `ProductVariant.availableForSale` ("Whether the variant is available for sale") | as is |
| variant price | `ProductVariant.price` (Money, shop currency) | Decimal, 2 places; the shop currency is checked USD by the preflight |
| variant inventory policy | `ProductVariant.inventoryPolicy` (`CONTINUE`, `DENY`) | as is |
| collection id / handle | `Collection.legacyResourceId`, `Collection.handle` | `shopify-collection-<id>`, handle as above |
| collection size | `Collection.productsCount { count precision }` (`EXACT`, `AT_LEAST`) | count and `products_count_exact` |
| menu item | `Menu.handle`, `MenuItem { id title type resourceId }`, nested up to the 3 levels Shopify allows | `shopify-menu-item-<id>`, menu handle, title (non-printable characters, including bidi and zero-width, become spaces; first 64 kept), type, depth |
| menu item target | `MenuItem.resourceId` (`gid://shopify/Product/<n>` or `gid://shopify/Collection/<n>`) | `shopify-product-<n>` / `shopify-collection-<n>`; any other or malformed id: null |
| typed link | `MenuItem.url` of an `HTTP` item, read and dropped at once (`store_connector/typed_link.py`) | `leads_to`: `outside`, `own_product` or `own_collection` with `leads_to_handle`, `own_other`, `unknown`; both absent on every other item. Refused by Shopify: all `unknown`, `coverage.catalog_fields_refused` |
| completeness | every connection read to its end, within the caps | `products_complete`, `collections_complete`, `menus_complete` |

Caps (hard, config cannot raise them): 500 products, 50 variants per product, 250 collections, 50 menus, 500 menu
items in all. A cap reached sets the matching `*_complete` flag false; nothing is guessed past it.

One shape on both ways in (round 2, AEGIS Gremlin R2/R3): the connector's output and the detect route's body are
the same strict model (`zbm_schema.catalog.StoreCatalog`): strict types (a bool is a JSON boolean, an int a JSON
integer), canonical numeric ids only (`shopify-product-01` is refused; the connector turns Shopify's `"0001"` and
`gid://shopify/Product/0001` into `1`, so string equality is numeric equality), titles through the one label
normaliser (`printable_label`), and the route refuses (422) a `PRODUCT` item whose target is a collection or a
`COLLECTION` item whose target is a product.

## The checks

Every finding: `agent_id` `broken-store-flows-v1`, `leak_category` `broken_store_flow`, `cause_certainty` `named`,
**evidence class `UNKNOWN`, no dollar figure** (see "Why no dollar figure"). A product is **live** when its status
is `ACTIVE` and it is published to the Online Store. A product is **reachable by link** when its status is `ACTIVE`
or `UNLISTED` (Shopify: UNLISTED is "viewable only through a direct link") and it is published to the Online Store.

### BSF-1 Dead navigation link (`bsf_dead_menu_link`, entity `menu_item`)

- **Inputs:** menu items of type `PRODUCT` or `COLLECTION` with a parsed target; the full product and collection
  lists.
- **Rule:** fires when `products_complete` and `collections_complete` are both true, and the item's target is
  (a) a product or collection id not among those read (deleted, or never existed), or (b) a product that is not
  reachable by link (status `DRAFT` or `ARCHIVED`, or not published to the Online Store). Does not run at all when
  either list is incomplete (a missing id could then be one we did not read).
- **Why it loses revenue:** a shopper who clicks the store's own navigation lands on a 404 or "product unavailable"
  page; the session ends without a product page, so it cannot end in a cart.
- **Typed addresses (LA-04, L4):** an `HTTP` menu item is judged as far as the reader can say where it leads
  (`leads_to`, `contracts/check-account.md`). `own_product` / `own_collection` with a handle the store has is the same
  link as any other. An unknown address, or a handle the store does not have, is no finding and is told as not judged.
- **Not covered:** links to text pages, blogs, articles, policies, the home page, search, the lists of all products or
  all collections, and other sites. No read right is asked for them; the client's page gives their number.
- **False negatives (stated):** A link to an **unpublished collection** (LA-01) is not found:
  Shopify's `Collection` has no `onlineStoreUrl`; the publish state needs `read_publications`, which is not
  requested (not part of the amendment accepted on Dec 25 2026; still an open question for Andre).
- **False positives:** a menu that is not placed in the theme (the Admin API does not say which menus the theme
  shows; the finding names the menu handle so the merchant can see it); a product published only to another
  channel on purpose while the menu is unused; a product scheduled to publish later. Collection publication to the
  Online Store is **not** checked (it needs `read_publications`, not requested): an unpublished collection is not
  flagged (false negative, stated).
- **Not evaluated:** a `PRODUCT`/`COLLECTION` item with a null or malformed `resourceId` (counted in
  `menu_items_unresolved`; whether Shopify keeps such a link working is not documented).

### BSF-2 Navigation link to an empty collection (`bsf_empty_collection`, entity `menu_item`)

- **Inputs:** menu items of type `COLLECTION`; the target collection's `productsCount`.
- **Rule:** the target collection was read, its count is `0` and its precision is `EXACT`.
- **Not evaluated:** a link to a collection whose `productsCount` is null, or `0` with precision `AT_LEAST`
  (counted per link in `collection_links_without_count`, named under "Not checked" and in the coverage reason).
- **Why it loses revenue:** the store's own navigation sends shoppers to a page with nothing on it to buy.
- **False positives:** a collection being filled right now ("A write may not be reflected instantaneously" -
  Shopify on `EXACT`); a placeholder collection for a launch. A collection whose products are all unpublished or
  sold out is not caught (false negative: `productsCount` counts products, not buyable ones).

### BSF-3 Live product that cannot be bought (`bsf_unbuyable_product`, entity `product`)

- **Inputs:** live products, and UNLISTED products reachable by link that a navigation `PRODUCT` item links to
  (round 1, LA-03: the store sends shoppers there too), with `variants_complete` true and at least one variant.
- **Rule:** no variant has `availableForSale` true. The cause text says "sold out with continue-selling off" when
  every variant's `inventoryPolicy` is `DENY`, and "no variant is available for sale" otherwise.
- **Why it loses revenue:** the product page is live (search, collections, ads and links still send traffic) but
  the add-to-cart is disabled: every visit to it is a dead end.
- **False positives:** a merchant who keeps sold-out products visible on purpose (back-in-stock capture, "coming
  soon", SEO); a product whose stock is being received. The finding states the fact and leaves the judgement to
  the merchant.
- **Not evaluated:** products with more than 50 variants (`variants_complete` false; counted in
  `products_variants_over_cap`) — one unread variant could be buyable. The same products are not fully checked by
  BSF-4 either (an unread variant could be $0.00); the gap sentence names both. A product in scope whose variants were all
  read but are none (Shopify products always have one) is counted in `products_without_variants`.

### BSF-4 Buyable variant priced at $0.00 (`bsf_zero_price_variant`, entity `product_variant`)

- **Inputs:** variants of products reachable by link.
- **Rule:** `availableForSale` is true and `price` is exactly `0.00`.
- **Why it loses revenue:** a shopper can check out the variant for nothing; every unit sold is a full unit of
  revenue lost (and a unit of stock given away).
- **False positives:** free samples, gift-with-purchase products and bundle components priced at zero on purpose;
  subscription-only products whose selling plan sets the price.

A missing price cannot occur (Shopify's `ProductVariant.price` is non-null `Money!`); a negative or over-precise
price is refused by the connector, never shown as a finding. Since Dec 25 2026 (red team GRE-1) that refuses the one product
or collection, not the store: it is left out, counted (`products_unreadable`, `collections_unreadable`) and named by its id
in the catalog (`products_refused`, `collections_refused`), so a link to it is "not judged" and never a false BSF-1. When
more than half of a list cannot be read, or a record holds a field nobody asked for, the whole sync is refused as before
(LA-02): `STORE_RESPONSE_INVALID`, on the ledger as `rr_store_read_failed`, no snapshot kept. A non-USD shop is refused.

## Coverage (round 1, LA-05)

The coverage note marks `broken-store-flows-v1` **covered only when products, collections and menus were all read
to their end**. If any part was cut short (the 500/250/50/500 caps or the connection's query-cost budget, which the
orders read spends first), the check is **NOT COVERED** with a reason naming the parts not read and saying that no
finding does not mean no leak. Findings produced from what was read are still real and still listed, and the
report's table shows their count on the NOT COVERED row. Round 5 pins this per part: any ONE of products,
collections, menus or menu items one past its cap gives `covered: false`, a reason naming that part (and only the
cut parts, in read order), and a checks table row that reads NOT COVERED, never "yes". A complete read with no gap
has the bare reason "products, variants, collections and navigation menus are read from the store".

The report holds every check in the coverage note (order and catalog checks alike) to the strict-type rule (round 5,
AEGIS 9bef653 g02): `covered` must be a JSON boolean and `why` a string, and each entry an object. A string such as
`"false"`, a number, a list, null or a missing reason refuses the report (CLI exit 2); it is never coerced with
`bool()` (which read `"false"` as covered and rendered "yes"). A missing or empty `agents` is still "no checks
listed", as on main.

Items no check could judge inside a read that was complete (round 2, R1) are never silent: `CATALOG_GAPS` in
`zbm_schema/catalog.py` is the one list of gap counters. Each declares its value kind and the checks it disables;
the client sentence is built from that list of checks, so it cannot name fewer than the gap skips. Every non-zero
gap is named in the coverage reason and in the report's "- Not checked:" line, both built from that list; the
connector refuses to emit a counter that is neither in it nor in `CATALOG_READ_STATS`, and the report discloses an
unrecognised non-zero counter as a gap. A value of the wrong kind (a negative or non-integer count, a non-boolean
flag, a blank reason, a read statistic that is not a count) refuses the counts (fail closed): the sync cannot
complete and the report is not rendered. The counts container is held to the same rule (round 3, R7): with a
catalog check in the coverage note (or a `catalog` key present), counts that are not a non-empty object carrying
every gap counter, and a scan that repeats any JSON key, refuse the report; a `catalog` key of the wrong kind
(`[]`, `{}`, null, a string) refuses the report even when no catalog check is listed (round 5 test). The check stays "covered" (the lists were read to the end) but is never
shown clean while a gap exists.

| Gap counter | Kind | Checks it disables |
|---|---|---|
| `products_truncated_by` | reason | BSF-1, BSF-3, BSF-4 |
| `collections_truncated_by` | reason | BSF-1, BSF-2 |
| `menus_truncated_by` | reason | BSF-1, BSF-2, BSF-3 |
| `menu_items_capped` | flag | BSF-1, BSF-2, BSF-3 |
| `menu_items_bad_id` | count | BSF-1, BSF-2, BSF-3 |
| `menu_items_unresolved` | count | BSF-1, BSF-2, BSF-3 |
| `products_unreadable` | count | BSF-1, BSF-3, BSF-4 |
| `collections_unreadable` | count | BSF-1, BSF-2 |
| `products_variants_over_cap` | count | BSF-3, BSF-4 |
| `collection_links_without_count` | count | BSF-2 |
| `products_without_variants` | count | BSF-3, BSF-4 |

(BSF-3 is listed for link gaps because a menu-linked UNLISTED product is in BSF-3's scope, LA-03.) "Blank" (a blank
`onlineStoreUrl`, a blank truncation reason) has one meaning, `is_blank`: nothing left after removing whitespace and
every non-printable or format character (the `printable_label` notion), so U+200B and U+FEFF are blank like U+3000.

## Why no dollar figure (evidence class UNKNOWN)

The catalog says a flow is broken; it does not say how many shoppers hit it or what they would have bought. Any
figure (traffic x conversion x price) would need traffic and conversion data the connector does not read, so by the
ADR 0001 evidence rules there is no defensible OBSERVED or ESTIMATED amount. The report shows these findings under
"No dollar figure", never in a total or a projection. A later version may attach an ESTIMATED figure from the
store's own order history (units of the same variant sold in the window); that is not built.

## Determinism and identity

- One finding per entity: `finding_id = compute_finding_id(client, "broken-store-flows-v1", entity_type,
  entity_id, None)`. BSF-1 and BSF-2 cannot both fire on one menu item (a target that was not read is never
  "empty"); BSF-3 is per product and BSF-4 per variant, so the checks never claim the same entity.
- Findings are produced in a fixed order (menu items in read order, then products, then variants); which findings
  and their ids come from the inputs only (no randomness, no network), so finding ids are stable. `detected_at` is
  NOT: it is the wall clock at detection (the `zbm_schema.Finding.detected_at` default), so the same catalog checked
  twice gives the same finding ids with different `detected_at` (the re-check's request hash leaves it out).
- The catalog must belong to the scanned client (the request names the client; the snapshot is per client).

## Assumptions (stated, not verified against a live store)

1. `Product.onlineStoreUrl` is non-null exactly when the product is published to the Online Store (Shopify's field
   description); a product published but with the Online Store channel removed is not distinguished.
2. `ProductVariant.availableForSale` already combines status, inventory tracking, quantity and `inventoryPolicy`
   the way the storefront does; the checks read it rather than recompute it.
3. `read_products` covers products, variants and collections, and `read_online_store_navigation` covers menus
   (Shopify object pages: "Requires `read_products` access scope", "Requires `read_online_store_navigation` access
   scope"). `onlineStoreUrl` is assumed to need nothing more.
4. A menu item's `resourceId` for a product or collection is that resource's global id
   (`gid://shopify/Product/<n>`, `gid://shopify/Collection/<n>`), whose number equals `legacyResourceId`.
5. Which menus the theme actually renders is unknown to the Admin API; every menu is checked and the finding names
   its menu handle.
6. The fixtures in `services/detection-py/tests/fixtures/catalog_*.json` are hand-built in the shape of the
   documented fields; no real store was read.
