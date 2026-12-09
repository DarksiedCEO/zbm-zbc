# Wiring map — Lane S, inventory leaks (`inventory-leaks-v1`)

Branch `claude/rr-leak-28-20261209` from base `87e98a58`. Spec: `docs/rr/inventory-leaks.md`. Scope amendment:
`docs/adr/0020-amendment-draft-inventory-reads.md` (**PROPOSED**). Detect-only, read-only (ADR 0020). Everything below
runs only with **both** switches on: `RR_STORE_INVENTORY_CHECKS_ENABLED=1` on detection-py AND `"inventory_reads":
true` on the client's entry in `RR_STORE_CONNECTIONS_FILE`. Either off: no new query, no `inventory` key, no new
status key, no new ledger key, and orchestrator-go runs the same eight agents as before (pinned by sha256 against
`git archive` of the base).

## Entrypoint -> modules -> storage -> next department

```
Andre/ops ── POST /stores/sync {"client_id"} ──▶ detection-py api.store_sync
   └─ store_connector.service.StoreService.sync
        ├─ gates (kill switch, registration, Compliance ALLOW, locks, budget, secrets) — unchanged
        ├─ ledger rr_store_read_requested (record-first) — payload unchanged
        ├─ ShopifySession(inventory_reads=True)
        │    ├─ preflight: check_scopes(inventory=True) — read_orders + read_products + read_inventory required,
        │    │             write_* refused first, any other scope refused
        │    ├─ read_orders: ORDERS_QUERY_INVENTORY (ORDERS_QUERY + line variant id) -> OrderNodeInventory
        │    │             (line `variant` parsed leniently: LineVariantSeen id / none / unreadable)
        │    └─ read_inventory_variants: INVENTORY_VARIANTS_QUERY pages -> InventoryVariantsRead (failed /
        │                  truncated_by); each node parsed on its own (InventoryVariantSeen: node or None)
        ├─ translate(orders)                          — unchanged: order agents get the same orders
        ├─ store_connector.inventory.build_inventory  — records (rule-selected) + counts (one gap list)
        ├─ snapshot (process memory only): "inventory": {"variants"}, coverage.inventory (counts),
        │                                  coverage.agents["inventory-leaks-v1"] (covered / NOT COVERED + why)
        └─ ledger rr_store_read_completed + "inventory": counts (numbers and reason codes only)

orchestrator-go POST /revenue-recovery/scan?client_id=<tenant>
   └─ client.StoreSnapshot (POST /stores/snapshot): Inventory json.RawMessage, must be an object or absent/null
   └─ orchestrator.RunFullScan: snapshot carries inventory -> agentCall "inventory-leaks-v1"
        └─ client.DetectInventoryLeaks ── POST /agents/inventory-leaks/detect {"client_id", "inventory"} ──▶
              detection-py api.detect_inventory_leaks (InventoryLeaksRequest, extra fields refused, body limit
              computed from the model: 1 MiB)
              └─ agents.inventory_leaks.detect (per variant record: INV-1 / INV-2 / INV-3, one finding, UNKNOWN)
   └─ checkFinding (entity type product_variant now allowed), correlation (/correlation/overlaps), ledger
      rr_scan_* records (unchanged formats), scan result with store_coverage

devtools/rr_report.py SCAN.json ──▶ rr_report.build_report / render_markdown
   ├─ coverage row "Stock-outs and overselling" (covered / NOT COVERED — why)
   ├─ "- Stock read for the inventory check: ..." and "- Not checked (inventory check): ..." (inventory_gaps)
   ├─ findings: "product variant `shopify-variant-<id>`", "no dollar figure"; overlaps "do not add"
   ├─ an inventory finding with a figure refuses the report (fail closed)
   └─ no projection for inventory-leaks-v1 (NO_PROJECTION_AGENTS)

Next department: Client Success (29) receives the rendered report (no receiver is built: Lane W seam 2; today Andre
sends it by hand). Fix planning (Lane B) has no inventory fix kind; an inventory finding is advice only (restock,
unpublish, change the policy), applied by a person in Shopify.
```

## Files

| Layer | File | What changed |
|---|---|---|
| schema | `services/detection-py/src/zbm_schema/__init__.py` | `LeakCategory.INVENTORY_LEAK`, `EntityType.PRODUCT_VARIANT` |
| schema | `services/detection-py/src/zbm_schema/inventory.py` (new) | records, `Policy`, `inventory_rules`, the one gap list, counts checks |
| connector | `store_connector/shopify_models.py` | `ORDERS_QUERY_INVENTORY`, `INVENTORY_VARIANTS_QUERY`, lenient per-record models |
| connector | `store_connector/shopify_client.py` | `inventory_reads`, `INVENTORY_SCOPES`, `check_scopes(inventory=)`, `read_inventory_variants` |
| connector | `store_connector/config.py` | `Connection.inventory_reads`, `inventory_checks_enabled(env)` |
| connector | `store_connector/inventory.py` (new) | `build_inventory`, `coverage_entry`, `ledger_counts` |
| connector | `store_connector/service.py` | the second switch in the registration, status key when on, read + build + ledger |
| agent | `services/detection-py/src/agents/inventory_leaks.py` (new) | INV-1, INV-2, INV-3 |
| route | `services/detection-py/src/api.py` | `POST /agents/inventory-leaks/detect` |
| report | `services/detection-py/src/rr_report.py` | title, entity label, inventory lines, no projection, figure refused, fail-closed counts |
| orchestrator | `services/orchestrator-go/internal/client/{store,client}.go`, `internal/orchestrator/{orchestrator,ledger_record}.go` | `Inventory` passthrough, `DetectInventoryLeaks`, agent call, `product_variant` entity |
| tests | `tests/test_inventory_leaks.py`, `tests/_inventory_fixtures.py`, `tests/test_body_limits.py` (helper only, additive), `cmd/orchestrator/store_inventory_scan_test.go` | builder's tests |

## Runbook: scope, switching off, rollback

1. **Switching on for a client:** Andre approves the amendment; the merchant adds `read_products` and
   `read_inventory` (and `read_locations` if the docs check says so) to the app's scopes; set
   `"inventory_reads": true` on that client's entry; set `RR_STORE_INVENTORY_CHECKS_ENABLED=1` and restart
   detection-py. The first sync after the flag change re-reads (the held snapshot is dropped).
2. **Switching off while the merchant's token still holds the inventory scopes disconnects the store.** With either
   switch off, main's scope check is unchanged: a token holding `read_products` / `read_inventory` fails every sync
   with `STORE_TOKEN_EXCESS_SCOPE` (no order scan, every check NOT_SYNCED) until re-scoped. Order of steps: (a) have
   the merchant re-scope the token to the order scopes, (b) then turn the switch off. To stop inventory reads at once,
   use the store kill switch (`RR_STORE_KILL_SWITCH_FILE` / `RR_STORE_READS_DISABLED=1`, all clients) and re-scope
   before re-enabling (same as Lane O's CB-T6 / Q-O7).
3. **Rolling the code back to main needs the connections file cleaned first.** Main's `Connection` refuses unknown
   keys: an entry with `"inventory_reads"` makes main's `load_connections` fail with `STORE_CONFIG_INVALID`, so every
   client in that file is NOT_CONNECTED. Before deploying main: remove `"inventory_reads"` from every entry (and
   re-scope the tokens as in step 2). Then deploy.
4. **A wrong field name after a Shopify change:** the variants read fails closed (`STORE_RESPONSE_INVALID`, check NOT
   COVERED, orders still synced and scanned). No action is needed to protect the other checks; fix the query after a
   docs check.

## Seams not built / to settle at merge

- **Lane R (margins)** proposes the same scopes (`read_products`, `read_inventory`), the same orders-query change
  (`ORDERS_QUERY_MARGINS` is byte-identical to `ORDERS_QUERY_INVENTORY`), the same `EntityType.PRODUCT_VARIANT`, the
  same `canonical_numeric_id` / id prefixes (this lane refuses a non-canonical id instead of rewriting it, the MRG-T4
  fix), and edits the same spots (`check_scopes`, `ShopifySession.__init__`, `read_orders`, `Snapshot`,
  `_registration`, `_build`, `status`, `rr_report._title` / `_entity_label` / `NO_PROJECTION_AGENTS`,
  `test_body_limits.worst_body`). With both switches on for one connection, `check_scopes` must allow the union, the
  orders query needs one composed form, and the line model one class (one lenient `variant` field). Lane R's
  `LineItemNodeMargins.variant` defaults to None (MRG-T2): adopt this lane's `LineVariantSeen` at merge. One variants
  read could serve both (Lane R's `RrMarginVariants` plus this lane's stock fields), within one cost budget.
- **Lane A (catalog / broken store flows)** also proposes `read_products`, `EntityType.PRODUCT_VARIANT` and may name
  sold-out variants: correlation flags a shared variant; Q-S5 asks which lane owns "sold out but linked".
- **Lane O / Lane N** derive an orders query at the order-node head; this lane at the line-node head: a composed
  builder is needed when several switches are on.
- **`tests/test_dollar_range.py::test_class_names_are_the_detectors_own`** (main) fails on the new LeakCategory
  (Q-S1, same as Q-A1 / Q-R1); not edited.
- **RR-P3 benchmark pricing** (`agents/dollar_range.py`): inventory-leaks is not added to `CLASSES` (no figure).
