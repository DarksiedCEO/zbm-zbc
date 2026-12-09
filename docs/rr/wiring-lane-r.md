# Wiring map — Lane R, margin leaks (`margin-leaks-v1`)

Branch `claude/rr-leak-21-20261209` from base `87e98a58`. Spec: `docs/rr/margin-leaks.md`. Scope amendment:
`docs/adr/0020-amendment-draft-margin-reads.md` (**PROPOSED**). Everything below runs only with **both** switches on:
`RR_STORE_MARGIN_CHECKS_ENABLED=1` on detection-py AND `"margin_reads": true` on the client's entry in
`RR_STORE_CONNECTIONS_FILE`. Either off: no new query, no `margins` key, no new status key, no new ledger key, and
orchestrator-go runs the same eight agents as before.

## Entrypoint -> modules -> storage -> next department

```
Andre/ops ── POST /stores/sync {"client_id"} ──▶ detection-py api.store_sync
   └─ store_connector.service.StoreService.sync
        ├─ gates (kill switch, registration, Compliance ALLOW, locks, budget, secrets) — unchanged
        ├─ ledger rr_store_read_requested (record-first) — payload unchanged
        ├─ ShopifySession(margin_reads=True)
        │    ├─ preflight: check_scopes(margins=True) — read_orders + read_products + read_inventory required,
        │    │             write_* refused first, any other scope refused
        │    ├─ read_orders: ORDERS_QUERY_MARGINS (ORDERS_QUERY + line variant id) -> OrderNodeMargins
        │    └─ read_margin_variants: MARGIN_VARIANTS_QUERY pages -> MarginVariantsRead (failed / truncated_by)
        ├─ translate(orders)                      — unchanged: discount-misuse orders, same bytes
        ├─ store_connector.margins.build_margins  — records (rule-selected) + counts (one gap list)
        ├─ snapshot (process memory only): "margins": {"variants", "order_lines"}, coverage.margins (counts),
        │                                  coverage.agents["margin-leaks-v1"] (covered / partly / NOT COVERED + why;
        │                                  NOT COVERED always with no record)
        └─ ledger rr_store_read_completed + "margins": counts (numbers and reason codes only)

orchestrator-go POST /revenue-recovery/scan?client_id=<tenant>
   └─ client.StoreSnapshot (POST /stores/snapshot): Margins json.RawMessage, must be an object or absent/null
   └─ orchestrator.RunFullScan: snapshot carries margins -> agentCall "margin-leaks-v1"
        └─ client.DetectMarginLeaks ── POST /agents/margin-leaks/detect {"client_id", "margins"} ──▶ detection-py
              api.detect_margin_leaks (MarginLeaksRequest, extra fields refused, body limit from request_limits)
              ├─ agents.margin_leaks.detect_variants  (per variant record: MR-1 / MR-2, UNKNOWN)
              └─ agents.margin_leaks.detect_order_lines (grouped by order: MR-3, ESTIMATED attributed/low)
   └─ checkFinding (entity type product_variant now allowed), correlation (/correlation/overlaps), ledger
      rr_scan_* records (unchanged formats), scan result with store_coverage

devtools/rr_report.py SCAN.json ──▶ rr_report.build_report / render_markdown
   ├─ coverage row "Prices and sales below cost" (yes / partly — why / NOT COVERED — why); a "partly" sentence under
   │  the table only when a row is partly (absent for every main check, so main reports keep their bytes)
   ├─ "- Prices and costs read for the margin check: ..." and "- Not checked (margin check): ..." (margin_gaps)
   ├─ findings: "product variant `shopify-variant-<id>`" / "order `shopify-order-<id>`"; overlaps "do not add"
   └─ no projection for margin-leaks-v1 (NO_PROJECTION_AGENTS)

Next department: Client Success (29) receives the rendered report (no receiver is built: Lane W seam 2; today
Andre sends it by hand). Fix planning (Lane B) has no margin fix kind; a margin finding is advice only.
```

## Files

| Layer | File | What changed |
|---|---|---|
| schema | `services/detection-py/src/zbm_schema/__init__.py` | `LeakCategory.MARGIN_LEAK`, `EntityType.PRODUCT_VARIANT` |
| schema | `services/detection-py/src/zbm_schema/margins.py` (new) | records, `variant_rules`, `line_shortfall`, the one gap list |
| connector | `store_connector/shopify_models.py` | `ORDERS_QUERY_MARGINS`, `MARGIN_VARIANTS_QUERY`, strict models |
| connector | `store_connector/shopify_client.py` | `margin_reads`, `MARGIN_SCOPES`, `check_scopes(margins=)`, `read_margin_variants` |
| connector | `store_connector/config.py` | `Connection.margin_reads`, `margin_checks_enabled(env)` |
| connector | `store_connector/margins.py` (new) | `build_margins`, `coverage_entry`, `ledger_counts` |
| connector | `store_connector/service.py` | the second switch in the registration, status key when on, read + build + ledger |
| agent | `services/detection-py/src/agents/margin_leaks.py` (new) | MR-1, MR-2, MR-3 |
| route | `services/detection-py/src/api.py` | `POST /agents/margin-leaks/detect` |
| report | `services/detection-py/src/rr_report.py` | title, entity label, margin lines, no projection, fail-closed counts |
| orchestrator | `services/orchestrator-go/internal/client/{store,client}.go`, `internal/orchestrator/{orchestrator,ledger_record}.go` | `Margins` passthrough, `DetectMarginLeaks`, agent call, `product_variant` entity |
| tests | `tests/test_margin_leaks.py`, `tests/_margin_fixtures.py`, `tests/test_body_limits.py` (helper only), `cmd/orchestrator/store_margins_scan_test.go` | builder's tests |

## Seams not built / to settle at merge

- **Lane A (catalog read):** this lane reads variants with its own `RrMarginVariants` query. When Lane A's catalog
  amendment merges, `compareAtPrice` and `inventoryItem { unitCost { amount currencyCode } }` could be added to
  Lane A's `RrProducts` variant selection and one read could serve both (Lane A caps 50 variants per product; this
  lane reads flat, up to 2,500). Both lanes add `EntityType.PRODUCT_VARIANT` with the same value and id form.
- **Lane O / other lanes that also derive an orders query by string replacement:** each lane's `ORDERS_QUERY_*`
  is `ORDERS_QUERY` plus its own selection. With two lanes switched on for one connection, only one form is sent
  today; a merge needs one composed query (order-level selections + line-level `variant { legacyResourceId }`).
- **Lane L coupon leaks:** money overlap not flagged by correlation (different entity types). Q-R4 (open).
- **Q-R3 (open):** a cost edit changes the MR-3 figure under the same finding id; options in
  `docs/rr/margin-leaks.md` "Open for Andre". Not implemented.
- **AEGIS Lane R round 1 (Dec 9 2026):** `ORDERS_QUERY_MARGINS` pages are parsed as `OrdersDataMarginsAnswer`
  (margins form, else today's form = orders kept, margin check NOT COVERED); margin order ids are `translate()`'s;
  regressions in `tests/test_lane_r_aegis_r1.py`.
- **`tests/test_dollar_range.py::test_class_names_are_the_detectors_own`** (main) fails on any new LeakCategory.
  Q-R1; not edited.
- **RR-P3 benchmark pricing** (`agents/dollar_range.py`): margin-leaks is not added to `CLASSES` (no loss model;
  Q-R1).
