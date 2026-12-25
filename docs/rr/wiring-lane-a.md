# Wiring map — Lane A, broken store flows (Dec 8 2026)

Branch `claude/rr-leak-1-20261208`. Read-only throughout: no write scope, no store write, no side effect on the
store. Everything below is off on a connected store until both switches of the ADR 0020 amendment
(`docs/adr/0020-amendment-draft-read-catalog.md`, accepted by Andre Dec 25 2026) are on; both are off by default.

## 1. Store read (detection-py, the only outbound path)

```
POST /stores/sync {client_id}                     api.py store_sync  (service bearer token)
  -> StoreService.sync                            store_connector/service.py
       kill switch -> registration -> Compliance ALLOW (ADR 0024) -> locks -> daily budget -> credential files
       -> ledger rr_store_read_requested (record-first)
       -> ShopifySession(catalog_reads = RR_STORE_CATALOG_READS_ENABLED=1 AND connection.catalog_reads)
            token exchange (client credentials): check_scopes(scope, catalog=...)      write_* refused first
            preflight: check_scopes(accessScopes, catalog=...), shop identity, USD
            read_orders  (RrOrders)                                                    unchanged
            read_catalog (RrProducts, RrCollections, RrMenus) only when catalog_reads  shopify_client.py
       -> translate (orders)                      store_connector/translate.py
       -> translate_catalog                       store_connector/catalog.py  -> zbm_schema.catalog.StoreCatalog
       -> _build: snapshot body {orders, coverage, catalog?}; coverage.agents["broken-store-flows-v1"]
          covered only when every catalog part was read to its end; coverage.catalog = counts
       -> ledger rr_store_read_completed (payload carries catalog counts)
  storage: the snapshot, in process memory only, keyed by client_id; dropped when stale, deregistered, or the
           registration (shop, credential, approval, catalog_reads flag) changes
```

## 2. Scan (orchestrator-go -> detection-py)

```
POST /revenue-recovery/scan?client_id=X           orchestrator-go cmd/orchestrator/main.go
  -> Orchestrator.RunFullScan                     internal/orchestrator/orchestrator.go
       -> DetectionClient.StoreSnapshot           internal/client/store.go  POST /stores/snapshot
            snapshot.catalog: object or absent/null (anything else: ErrBadSnapshot, 502, nothing written)
       -> ledger GET /ledger/verify
       -> 8 existing agents (unchanged)
       -> IF snapshot.catalog present: DetectionClient.DetectBrokenStoreFlows  internal/client/client.go
            POST /agents/broken-store-flows/detect {client_id, catalog}   one request, catalog passed unchanged
              detection-py api.py detect_broken_store_flows
                -> BrokenStoreFlowsRequest (StoreCatalog validated, body limit 5 MiB from request_limits.py)
                -> _run_agent -> agents/broken_store_flows.detect   BSF-1..4, evidence UNKNOWN
       -> checkFinding (entity types product / product_variant / menu_item allowed)  ledger_record.go
       -> POST /correlation/overlaps
       -> ledger: rr_scan_started (agents = covered + any that found something), one event per finding,
          rr_scan_completed
  storage: ledger-rust (evidence ledger), via orchestrator-go
```

## 3. Report

```
scan result JSON -> rr_report.build_report / render_markdown        services/detection-py/src/rr_report.py
                    (CLI: services/detection-py/devtools/rr_report.py)
  - lists "Broken store flows" only when the coverage note lists it (CATALOG_AGENT_TITLES)
  - refuses (CLI exit 2) a coverage-note entry that is not {covered: JSON boolean, why: string}, for order and
    catalog checks alike (round 5, _coverage_agents); never coerces "false" to "yes"
  - refuses catalog counts of the wrong kind whenever a catalog check is listed OR a `catalog` key is present
  - findings under "No dollar figure", headed by entity: navigation link / product / product variant
  - "What we looked at" adds the catalog counts and what was not checked
  - never in a total or projection (UNKNOWN carries no figure)
```

## 4. Next department

The client report (Markdown + dict) goes to whoever delivers Revenue Recovery reports to the client (Delivery /
client portal); a broken-flow finding's fix is the merchant's (menu or product settings in Shopify admin), since ZBM
holds no write scope. Nothing in this lane calls another department.

## Tests that start from a real entrypoint

- detection-py: `tests/test_broken_store_flows.py` — `/stores/sync` -> `/stores/snapshot` -> every detect route
  (as orchestrator-go calls them) -> `/correlation/overlaps` -> `rr_report`; planted fixture finds exactly the six
  planted leaks, clean fixture finds zero, catalog-off store does not run or list the check.
- detection-py: `tests/test_store_catalog.py` — the read path, switches, scopes, caps, strict parsing.
- detection-py: `tests/test_bsf_aegis_round5.py` — one truncated part at a time through sync -> snapshot -> detect
  -> CLI (never "yes"), the exact coverage reasons, the default-off switch, strict `covered`/`why` in the report.
- orchestrator-go: `cmd/orchestrator/store_catalog_scan_test.go` — `POST /revenue-recovery/scan` with a fake
  detection-py: catalog passed unchanged, findings recorded on the (fake) ledger, no catalog means no run.
