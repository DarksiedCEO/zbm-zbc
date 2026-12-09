# Revenue Recovery leak type: stock-outs and overselling (Lane S, inventory leaks)

Status: **spec for agent `inventory-leaks-v1`** (detection-py `src/agents/inventory_leaks.py`), built Dec 9 2026 by
eng-leak-28. **Detect-only and read-only** (ADR 0020): the check never writes to a store; any fix is advice a person
applies in Shopify. The data these checks need is read only when the scope amendment
(`docs/adr/0020-amendment-draft-inventory-reads.md`, **PROPOSED**) is approved and both switches are on; until then
the agent does not run on a connected store and the client report does not list it. With either switch off, the
store connector sends the same queries and produces the same snapshot, status and ledger bytes as base `87e98a58`
(pinned in `tests/test_inventory_leaks.py::test_either_switch_off_is_byte_identical_to_main`, the pin computed from
`git archive` of the base).

An *inventory leak* here is a stock set-up that loses sales (an out-of-stock variant shoppers still want or can still
reach) or sells units the store does not have. Every rule is deterministic (no model, sampling, threshold tuning or
LLM, no clock). Nothing reads a customer.

## Switches (both default OFF)

1. `RR_STORE_INVENTORY_CHECKS_ENABLED=1` in detection-py's environment (anything else, including `true`, is off).
2. `"inventory_reads": true` on the client's entry in `RR_STORE_CONNECTIONS_FILE`.

Either off: no new query, no `inventory` key in the snapshot or coverage, no `inventory_checks` status key, no ledger
key, and orchestrator-go runs the same eight agents as before.

## Inputs (the snapshot's `inventory` object)

Read by the store connector with two query constants in `store_connector/shopify_models.py` (API version `2026-10`),
minimised by `store_connector/inventory.py` into `zbm_schema.inventory.InventoryInput`.

| Field | From Shopify (Admin GraphQL 2026-10, **unverified: needs a docs check**) | Kept as |
|---|---|---|
| variant id | `ProductVariant.legacyResourceId` | `shopify-variant-<id>`; a non-canonical id (leading zero, zero) is refused and counted, never rewritten |
| product id | `ProductVariant.product.legacyResourceId` | `shopify-product-<id>` |
| on sale online | `Product.status` = `ACTIVE` and `Product.onlineStoreUrl` non-blank | a boolean; the URL is never kept |
| can be bought now | `ProductVariant.availableForSale` | boolean |
| policy | `ProductVariant.inventoryPolicy` (`DENY` / `CONTINUE`) | `DENY`, `CONTINUE` or `UNKNOWN` (any other value; counted, never read as either) |
| tracked | `InventoryItem.tracked` | untracked variants are out of scope (a read statistic) |
| available | `ProductVariant.inventoryQuantity` (nullable Int) | int, or null (counted) |
| on the way | `InventoryItem.inventoryLevels(first: 10) { quantities(names: ["incoming"]) { quantity } }` | the sum over every location, or null when more than 10 locations or an odd level answer (counted where INV-3 needed it) |
| in a collection | `Product.collections(first: 1) { nodes { id } }` | a boolean; the id is never kept |
| the window's sales | `LineItem.variant { legacyResourceId }` and `quantity` of orders read with `ORDERS_QUERY_INVENTORY` | orders and units per variant from orders not test and not cancelled; at most 10 order ids, newest first |

Records in the snapshot are only those a rule selects (`zbm_schema.inventory.inventory_rules`, the function the agent
itself applies): at most 1,000 per snapshot; more is counted (`variant_records_over_cap`) and disclosed.

An order with a refund or an edit still counts as a sale of the window (the shopper wanted the variant); a test or
cancelled order does not (`orders_out_of_scope`).

## The rules

Every finding: `agent_id` `inventory-leaks-v1`, `leak_category` `inventory_leak`, entity `product_variant`
(`shopify-variant-<id>`, the same form as Lanes A and R), `cause_certainty` `named`, `customer_id` `not-collected`,
**evidence UNKNOWN, no dollar figure**.

### INV-1 Out of stock, still wanted or reachable (`inv_out_of_stock_linked`)

- **Rule:** tracked stock; on sale online; `available <= 0`; `availableForSale` false (cannot be bought now); and the
  read window's orders included the variant **or** its product is in at least one collection.
- **Cause:** the stock count, that it cannot be bought now, the collection membership, and how many orders and units
  of the window included it.
- **Limit:** menu links are **not read** (no navigation scope is proposed); "linked" means "in a collection" only.
  A variant out of stock, never sold in the window and in no collection is not named (it may still be linked from a
  menu: a stated false negative, Q-S4).
- **False positives:** a variant deliberately retired but left published; a pre-order handled outside Shopify's
  inventory.

### INV-2 Sold below zero (`inv_oversold`)

- **Rule:** tracked stock; `available < 0`; policy **not** `CONTINUE` (`DENY`, or a value this version does not know:
  "continue selling off/unknown"). On sale online is not required: overselling matters on every channel.
- **Cause:** how many units more were sold than the store had (`-available`), the policy, and the read window's orders
  that included the variant: their count, their units, and at most ten order ids newest first ("and N more"). It says
  that the read does not show which of those orders took the units the store did not have.
- **False positives:** a stock adjustment entered after the orders (e.g. a count correction) that took stock below
  zero without any oversale; stock moved between locations.

### INV-3 Selling past zero with nothing on the way (`inv_continue_no_incoming`)

- **Rule:** tracked stock; on sale online; policy `CONTINUE`; and the `incoming` quantity of every location read is 0
  (all locations read). Fires whatever today's stock is (the spec as given); the cause states today's count.
  Q-S3 asks whether to require `available <= 0`.
- **False positives:** made-to-order, print-on-demand or drop-shipped variants where "continue selling" is the
  intended set-up and stock never arrives through Shopify transfers or purchase orders.

A variant that several rules name is **one** finding: INV-1 + INV-2 is `inv_oversold_and_out`, INV-1 + INV-3 is
`inv_out_and_continue` (INV-2 and INV-3 exclude each other by policy).

## Money rule (no figure on any rule)

A figure may never exceed money that actually moved, and anything not bounded by money that moved gets no figure.

- INV-1: a lost sale is a sale that did not happen: **no money moved**. No figure.
- INV-3: a policy set-up; **no money moved** because of it. No figure.
- INV-2: an oversold order's money moved when the order was paid, but that payment is a sale, not a loss. A loss from
  overselling exists only when the order is then refunded or cancelled, and this read cannot tell which units of which
  order were the oversold ones, nor attribute a refund to them. The refund money is already counted by the refund and
  chargeback checks from the orders themselves (Lanes J and O). **Rule: no figure; when in doubt, no figure.** A
  future figure could only be the refund recorded on a named order, capped at the refunded amount, and only if the
  oversold units can be tied to that order (Q-S2).

So every inventory finding has evidence UNKNOWN and no amount; `rr_report` refuses an inventory finding that carries
one (fail closed), lists `inventory-leaks-v1` in `NO_PROJECTION_AGENTS`, and the causes hold no `$` (the Hallucination
check refuses dollar text on a finding without a figure). Figures of different evidence classes are never summed and
nothing is projected to a year.

## Coverage and gaps

The coverage note marks `inventory-leaks-v1`:

- **NOT COVERED** when the variants read failed (`read_failed`: e.g. `STORE_AUTH_REFUSED`, `STORE_RESPONSE_INVALID` for
  a malformed page; nothing from it is kept, even pages read before the failure), when it was cut short
  (`variants_truncated_by`: `max_variants`, `cost_budget`, `max_pages`), or when it finished but **no variant with
  tracked stock could be judged** (e.g. every variant untracked: never a clean "yes", Lane R lesson MRG-T1). Each
  NOT COVERED reason says that no finding does not mean no leak.
- **covered** otherwise; the reason always states the menu-link limit, and adds "some items could not be checked"
  when a gap counter is non-zero.

A failed variant read never fails the orders sync; the kill switch during the variant read stops the whole sync (no
snapshot), as everywhere else.

Items no rule could judge inside a complete read are never silent: `INVENTORY_GAP_SPECS` in `zbm_schema/inventory.py`
is the one list. Each gap names the rules it disables; the report's "- Not checked (inventory check):" line and the
coverage reason are built from it; the connector refuses to emit an unclassified counter
(`check_inventory_counts`); the report refuses counts of the wrong kind (fail closed) and discloses an unknown
non-zero counter without echoing its text.

| Gap counter | Kind | Rules it disables |
|---|---|---|
| `read_failed` | reason | INV-1, INV-2, INV-3 |
| `variants_truncated_by` | reason | INV-1, INV-2, INV-3 |
| `variants_bad_record` | count | INV-1, INV-2, INV-3 (one odd variant: only itself) |
| `variants_quantity_missing` | count | INV-1, INV-2 |
| `variants_policy_unknown` | count | INV-3 |
| `variants_incoming_unread` | count | INV-3 |
| `variant_records_over_cap` | count | INV-1, INV-2, INV-3 |
| `orders_truncated_by` | reason | INV-1, INV-2 (the window's sales are partial) |
| `orders_id_unusable` | count | INV-1, INV-2 |
| `orders_lines_over_cap` | count | INV-1, INV-2 |
| `lines_variant_unreadable` | count | INV-1, INV-2 |

Read statistics (no gap): `variants_read`, `variants_offered_online`, `variants_tracked`, `variants_untracked`,
`variants_judged`, `variant_records`, `orders_read`, `orders_out_of_scope`, `lines_read`, `lines_no_variant` (a
custom item has no stock to judge).

### Lenient parsing (one odd record never fails the sync)

- Each entry of the variants page is parsed on its own (`InventoryVariantSeen`): a non-object, a missing or extra
  field (an unasked customer field included), a value of the wrong type or out of range, a lower-case policy, or a
  non-canonical id makes that one entry `variants_bad_record`. The odd value is dropped at parse time and never
  kept, logged or echoed. A policy text this version does not know (`^[A-Z][A-Z_]*$`, e.g. a new enum value) is kept
  as `UNKNOWN` and counted.
- Each order line's `variant` is parsed on its own (`LineVariantSeen`): null is a custom item (`lines_no_variant`); a
  missing key, a non-object, an extra key or an id that is not 1-20 digits is `lines_variant_unreadable`. **A missing
  key is never read as null** (Lane R finding MRG-T2). The orders page otherwise stays exactly as strict as main.
- The page itself (data null, `nodes` not a list, a missing `pageInfo`, more nodes than asked, a cursor that does not
  advance) fails the variants read: NOT COVERED, orders kept.

## Overlap with other checks (no double count by design)

| Other check | Same entity? | Same money? | What happens |
|---|---|---|---|
| Lane A broken store flows (`broken-store-flows-v1`, not merged): sold-out / unbuyable variant findings | yes: `product_variant` / `shopify-variant-<id>` | no: neither has a figure here | correlation flags the variant ("do not add"; nothing to add) — Q-S5 asks which lane owns "sold out but linked" |
| Lane R margin leaks MR-1/MR-2 (not merged) | yes: `product_variant` | no: MR-1/MR-2 have no figure | correlation flags the variant |
| Lane R MR-3, Lane J refunds, Lane O chargebacks, Lane L coupons, discount-misuse (order or code entities) | **no** | INV has no figure | never summed: there is nothing to add. An INV-2 order id may appear in their findings; the report does not link them |

## Determinism and identity

- `finding_id = compute_finding_id(client, "inventory-leaks-v1", "product_variant", variant_id, None)`: one finding per
  variant; a replay of the same store gives the same snapshot id, finding ids and causes; record order in the detect
  request does not change ids or causes (tested on permutations).
- Order ids on a record: newest first by `createdAt`, ties broken by the larger id; at most 10; the count says how many.

## Assumptions and unverified facts (no web access on Dec 9 2026)

1. Every field, argument and scope in the Inputs table: **unverified: needs a docs check**
   (`docs/adr/0020-amendment-draft-inventory-reads.md` lists each). A wrong field name fails closed: the variants read
   is refused (NOT COVERED, orders kept); a wrong `LineItem.variant` makes lines `lines_variant_unreadable`.
2. `inventoryQuantity` is the sellable quantity summed over locations (the "available" state), and can be negative
   when units were sold past zero.
3. Shopify sets `availableForSale` false for a tracked `DENY` variant at or below zero; INV-1 relies only on the flag.
4. `incoming` is the quantity on the way through transfers / purchase orders; a store that restocks outside Shopify
   shows 0 (INV-3 false positive).
5. The fixtures in `tests/_inventory_fixtures.py` are hand-built in the shape of the fields above; no real store was
   read.
