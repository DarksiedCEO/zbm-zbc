# Revenue Recovery, Lane D: fake store and sandbox load plan (wiring)

Branch `claude/rr-sandbox-1-20261208`. Status: built and tested by the builder. Independent testing is lane D's
tester's job (`eng-sandbox-2`). Nothing here has been applied to any Shopify store.

## What it is for

Founder decisions (Dec 8 2026): prove Revenue Recovery on fake data first, then on the approved free sandbox store
`ra4p-patbtc-gs.myshopify.com` (an empty PreviewStore; ZBM's code has no Admin API token for it). The first leak
type is **broken store flows**. Lane D supplies:

1. a deterministic, seeded fake store with planted broken-store-flow leaks and a ground-truth manifest;
2. a loader that turns that store into a **plan** of Shopify Admin GraphQL operations for the sandbox. The plan is
   data. Applying it is a separate step that needs the founder's approval and is not built here.

Nothing in Lane D opens a network connection, reads a credential or calls Shopify. Tests enforce this (an import
scan, a subprocess import check, and runs with `socket` disabled).

## Files

| Path | Role |
|---|---|
| `services/detection-py/src/sandbox_store/generator.py` | seeded generator, leak and control planting, orders, manifest |
| `services/detection-py/src/sandbox_store/plan.py` | plan builder, target check, plan validator, input loader |
| `services/detection-py/src/sandbox_store/models.py` | strict pydantic models of `store.json`, `history.json`, `manifest.json` |
| `services/detection-py/src/sandbox_store/canonical.py` | canonical JSON bytes (no floats), sha256, atomic write |
| `services/detection-py/devtools/sandbox_store.py` | the CLI (`generate`, `plan`) |
| `services/detection-py/tests/test_sandbox_store.py` | builder's tests, including the end-to-end CLI run |

## CLI (run from `services/detection-py`)

```
python3 devtools/sandbox_store.py generate --seed 4242 --out /path/store
    [--products 24] [--orders 40] [--leak KIND=COUNT ...] [--leak all=0] [--no-controls]
python3 devtools/sandbox_store.py plan --store /path/store --shop ra4p-patbtc-gs.myshopify.com --out /path/plan.json
```

Exit 0 on success, 2 when refused or invalid (one line on stderr starting `refused:`, never a traceback). By default
one leak of each subtype is planted (9 leaks) plus 8 controls. `--leak dead_link=6` plants six dead links, rotating
the subtypes.

Limits (one source of truth: `generator.py` and `models.py`; the CLI and the models use the same constants):
`--seed` 0..2^32-1, `--products` 0..500, `--orders` 0..1000, each `--leak` count 0..50. Numbers are ASCII digits
only (no sign, space, `_`, or other-script digits). The menu-linked leaks plus the three base collection links must
fit one menu (`MAX_MENU_ITEMS` = 50): `--leak all=50` needs 116 items and is refused with that reason; decorative
links for clean products are added only while the main menu has room. Each `zero_or_missing_price` leak needs one
order (its earlier sale), so `--orders` must be at least that leak count. `--out ""` is refused.

Orders are capped at 1000, the detection API's batch size (`api.MAX_BATCH_ITEMS`): a consumer can send a generated
store's orders in one batch and never has to split them. (Chosen over documenting batching.)

## Generated files

All three are canonical JSON: sorted keys, two-space indent, ASCII, trailing newline, no floats. Same seed and
options, same bytes. Money is a string with two decimals (`"24.99"`), computed in integer cents.

- `store.json` (`zbm-sandbox-store/v1`): what a reader of the store sees. `client` and `shop` (fake: host
  `fake-store-<seed>.example.com`, phone `+1-202-555-01xx`), one location, `collections`, `products` (with
  `variants`), `menus` (`zbm-fake-main-menu`, `zbm-fake-footer`) and `orders`.
  - Field names are Shopify Admin GraphQL 2026-10 names where Shopify has them (`handle`, `status`,
    `requiresSellingPlan`, `sellingPlanGroupsCount`, `publishedAt`, `price`, `compareAtPrice`,
    `availableForSale`, `inventoryPolicy`, `inventoryQuantity`, `inventoryItem.tracked`, `selectedOptions`,
    `Collection.products.nodes`, `MenuItem.type/url/resourceId/tags/items`).
  - `onlineStoreUrl` (Shopify's field, null unless the product is visible on the Online Store) is set for ACTIVE,
    published products to `https://<fake host>/products/<handle>`. The catalog read path proposed in the
    broken-store-flows lane (eng-leak-1, not merged here) reads this field as its publication signal.
  - ZBM's own names: `publishedOnOnlineStore` is the alias a reader should use for
    `publishedOnPublication(publicationId: <Online Store publication>)`; `productOptions` mirrors
    `ProductCreateInput.productOptions`.
  - `orders` are exactly the store connector's `OrderNode` shape (`store_connector/shopify_models.py`); the
    store model types them as `OrderNode` (so no customer field can appear) and every line's SKU must be a
    generator `FAKE-` SKU; `translate()` analyses all of them (paid, USD, no discounts). Order line prices are each
    SKU's price before any planted fault.
  - The store model also checks: each variant's `selectedOptions` name exactly the product's options in order and
    use only listed values; no two variants share an option combination, id or SKU; a collection lists only products
    of the store (no ghost members); an HTTP menu item has an `http(s)://` url on example.com (or a subdomain) and
    no `resourceId`; other menu items have a `resourceId` and no url. Emails are exactly `@example.com` or
    `@<sub>.example.com`.
- `history.json` (`zbm-sandbox-history/v1`): products that were linked from a menu and then deleted. The plan needs
  them to reproduce the dead link. **A detector must not read this file**: a real store read cannot see them.
- `orders.json`: the same orders in the shared fixture pool format (`fixtures/orders.json`, `zbm_schema.Order`,
  each with a `_fixture_note`), produced by the store connector's own `translate()`. `fixtures_loader.load_orders()`
  reads it when its fixtures directory points at the output directory.
- `manifest.json` (`zbm-sandbox-manifest/v1`): ground truth for graders. **Never give it to a detector.** Holds the
  config, the sha256 of `store.json`, `history.json` and `orders.json`, every leak (`L001`...) with its kind,
  subtype, entities
  (gids, handles, SKUs), the objects that link to it, the affected SKUs, how many orders carried them and their
  historic revenue, every control (`C001`...) with why it is not a leak, and counts.

## Leaks planted (family `broken_store_flows`)

Each leak uses its own store objects, so leaks never overlap. Titles carry random numbers and product ids are given
after a shuffle, so neither reveals what was planted.

| Kind | Subtype | What is in the store |
|---|---|---|
| `no_purchasable_variant` | `single_variant_sold_out`, `all_variants_sold_out` | ACTIVE, published, linked (collection; the second also a menu item) product; every variant tracked, quantity 0, policy DENY |
| `zero_or_missing_price` | `only_variant_zero_price`, `one_of_many_variants_zero_price` | ACTIVE, published, linked product with a variant at `0.00` that sold for more before. The generator guarantees at least one order carries that SKU at its earlier, non-zero price (that is what tells the fault from an item that is free on purpose), and the manifest `why` is written from those orders ("N earlier order(s) in this store bought SKU X at P"). Shopify's `ProductVariant.price` is non-null, so "missing" reads as `0.00` |
| `dead_link` | `menu_item_to_deleted_product` | main-menu PRODUCT item whose `resourceId` names a product that is not in the store (it is in `history.json`) |
| `dead_link` | `menu_item_to_draft_product` | main-menu PRODUCT item to a DRAFT, unpublished product |
| `dead_link` | `menu_item_to_unpublished_collection` | main-menu COLLECTION item to a collection not published to the Online Store |
| `dead_link` | `collection_lists_unpublished_product` | a published collection lists an ACTIVE product that is not published to the Online Store |
| `unaddable_to_cart` | `requires_selling_plan_without_plan` | ACTIVE, published, in-stock, priced product linked from the menu with `requiresSellingPlan: true` and `sellingPlanGroupsCount.count == 0` |

Controls (must not be flagged): `draft_product_unlinked`, `archived_product_unlinked`, `partially_sold_out`,
`oversell_allowed_at_zero` (CONTINUE at 0), `untracked_at_zero`, `on_sale_compare_at_price`,
`external_http_menu_item` (`https://www.example.com/...`), `unpublished_collection_unlinked`.

## The plan (`zbm-sandbox-plan/v1`)

- `target_shop` is always `ra4p-patbtc-gs.myshopify.com`. Any other value is refused before any input is read,
  including the bare handle, other case, surrounding whitespace, a trailing dot, a scheme, a path, a port, other
  shops, look-alike characters and non-strings. `validate_plan` refuses a plan for any other shop as well.
- Inputs must be generator fake data (products titled `FAKE ...` and tagged `zbm-fake`, shop host under
  example.com). `store.json`, `history.json` and `manifest.json` are all required and each is validated by its model
  before use (a file that is not JSON, not an object, or has a wrong field is refused, exit 2). The manifest's hashes
  and seed must match `store.json` and `history.json`; every order line's SKU must be a variant (of the store or a
  deleted product), every manifest entity must exist, and the manifest's counts must be the store's real counts.
- The manifest's sha256 fields are not a key (anyone can recompute them), so they prove nothing on their own. The
  proof is regeneration: `plan` regenerates the store from the manifest's `seed` and `config` (typed
  `ManifestConfig`) and requires `store.json`, `history.json` and `manifest.json` to equal the generator's output
  byte for byte. Any hand edit (a vendor, a SKU, a tag, a title, a menu handle, a price, a manifest line) is refused,
  so only generator text can reach a plan step. Cost: one generation, under 2 s at the largest allowed config.
  A store written by a different generator version is refused the same way; regenerate it with the current one.
- The store model also refuses order lines priced in another currency than their order or below zero, and two
  collections with one id.
- `--out` may not be one of the generator's files in `--store`, nor any file named `store.json`, `history.json`,
  `manifest.json` or `orders.json` anywhere (directly or through a symlink), nor a directory, nor empty; all are
  refused. Files are written through a fresh random temporary name opened with `O_CREAT|O_EXCL|O_NOFOLLOW` and then
  renamed, so a planted `.partial` symlink is never followed and a failed write leaves no temporary file.
- Orders are NOT in the plan. Broken store flows are catalog faults (products, variants, collections, menus), so the
  sandbox needs no orders to show them. After an approved apply the sandbox has no orders, so the manifest's
  `orders_with_affected_skus` and `historic_revenue_usd` stay fixture-only context and cannot be read back from the
  sandbox. Creating orders on the sandbox would be a separate, founder-approved addition.
- `executes: false`, `requires_human_approval: true`, `api_version: "2026-10"`, `sources` (input hashes),
  `plan_sha256` (canonical hash of everything else).
- `steps`, in order: `locations` lookup; `publications` lookup; `collectionCreate` per collection;
  `productCreate` (with `productOptions` and `collectionsToJoin`) then `productVariantsBulkCreate` with
  `strategy: REMOVE_STANDALONE_VARIANT` per product (Shopify's documented way to create all variants of a new
  product); `publishablePublish` or `publishableUnpublish` per product and per collection; `menuCreate` per menu;
  `productDelete` for the products in `history.json` (after the menus link to them).
- Each step: `step`, `key`, `kind` (query/mutation), `operation`, `document` (a constant; nothing from the input is
  interpolated, values go in `variables`), `variables`, `captures`, `user_errors_path`, `idempotency_key`
  (sha256 of format, target and key, first 32 hex chars; for the applier's own record of applied steps).
- References: an id that only exists after an earlier step is `{"$ref": "<name>"}`. The step that produces it lists
  it in `captures`, either `{"path": "data.productCreate.product.id"}` or, for a lookup,
  `{"list": ..., "where": {...}, "take": "id", "exactly_one": true}`. `validate_plan` checks every reference is
  captured by an earlier step, every document is the known constant and the hash matches.

Operation names, argument names and input types were read from shopify.dev (Admin GraphQL, 2026-10) on
2026-12-08: `productCreate(product: ProductCreateInput)`, `ProductCreateInput.requiresSellingPlan` and
`.collectionsToJoin`, `productVariantsBulkCreate(productId, strategy, variants)` and the
`ProductVariantsBulkInput` fields used (`price`, `compareAtPrice`, `optionValues`, `inventoryItem {sku, tracked}`,
`inventoryPolicy`, `inventoryQuantities {availableQuantity, locationId}`), `collectionCreate(collection:
CollectionCreateInput)`, `publishablePublish` / `publishableUnpublish(id, input: [PublicationInput!]!)`,
`menuCreate(title, handle, items)` with `MenuItemCreateInput {title, type, url, resourceId, tags, items}`,
`productDelete(input: ProductDeleteInput!, synchronous)`, `locations`, `publications` and `Catalog.title`.

## Not verified (must be checked when the plan is first applied, with approval)

No operation has been run against any store. These are assumptions about Shopify's behaviour:

1. `collectionCreate` without `sources` makes a manual collection that `collectionsToJoin` can add products to.
2. The Online Store publication is the one whose `catalog.title` is `Online Store`; the store has exactly one
   location. The lookups require exactly one match; the applier must stop otherwise.
3. A product with `requiresSellingPlan: true` and no selling plan group can be created, and the storefront cannot
   add it to a cart.
4. After `productDelete`, the menu item that named the product still exists (as a broken item). If Shopify removes
   it instead, that subtype cannot be reproduced on the sandbox and the manifest will not match the sandbox read.
5. New products may be auto-published (`Publication.autoPublish`); the plan unpublishes every product and
   collection meant to be unpublished, so this should not matter.
6. Access scopes: `write_online_store_navigation` (menus) and `write_products` (products, collections) are
   documented; the publish, location and inventory scopes must be confirmed at approval time.
7. Menu handles `zbm-fake-main-menu` / `zbm-fake-footer` are new handles; the store's own `main-menu` and `footer`
   are not touched.

## Wiring map

```
CLI devtools/sandbox_store.py generate
  -> sandbox_store.generator.generate (random.Random(seed); store_connector.shopify_models.OrderNode validates
     orders; sandbox_store.models validates every file)
  -> files: <out>/store.json, history.json, orders.json, manifest.json (local disk only; no database, no ledger)
  -> next: the Revenue Recovery broken-store-flow detector (the eng-leak lane) reads store.json as its fixture input;
     graders compare its findings with manifest.json (leaks must be found, controls must not be flagged)

CLI devtools/sandbox_store.py plan --shop ra4p-patbtc-gs.myshopify.com
  -> sandbox_store.plan.check_target (store_connector.shop_domain.shop_handle + exact match)
  -> sandbox_store.plan.load_inputs (models, manifest hash, cross-checks, regeneration) -> build_plan -> validate_plan
  -> file: plan.json (local disk only)
  -> next: a founder-approved apply step (NOT BUILT; out of Lane D's scope tonight) would send each step to the
     sandbox's Admin API, substitute $ref values from captures, stop on any userErrors, and record each
     idempotency_key it has applied. Then the store connector would read the sandbox, and the detector's
     findings would be graded against manifest.json.
```
