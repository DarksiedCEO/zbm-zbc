# Wiring map, Lane N: shipping-margin and FX leaks (`shipping-fee-leaks-v1`)

Rules: `docs/rr/shipping-and-fee-leaks.md`. Field change: `docs/adr/0020-amendment-draft-shipping-fee-fields.md`
(PROPOSED). Switches (both default off): `RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1` on detection-py, and at least one rule in the
client's `shipping_fee_rules`. Either off, the orders query is byte-for-byte the one at base 87e98a58 (its SHA-256 is
pinned in a test), the snapshot and ledger payload are unchanged, and orchestrator-go runs the same eight agents.

## Path

```
POST /stores/sync {client_id}                          detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                 store_connector/service.py (all ADR 0020 gates unchanged)
     -> StoreService._ship_fee_on(conn)                env switch AND a configured rule for this client
     -> ShopifySession.read_orders(shipping_fee=on)    ORDERS_QUERY_SHIPPING_FEE / OrdersDataShipFee when on;
                                                       ORDERS_QUERY / OrdersData when off. Same scopes.
     -> translate(read.orders)                         orders for the order agents (unchanged)
     -> translate_shipping_fee(read.orders)            store_connector/shipping_fee.py, ONLY when both are on
     -> _build: snapshot["shipping_fee"], ["shipping_fee_rules"] (the connection entry's rules),
                coverage["shipping_fee"] (counts), coverage.agents["shipping-fee-leaks-v1"] (covered; names the rules)
     -> ledger rr_store_read_completed                 payload gains "shipping_fee" counts (no per-order data)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale, and — with
           the env switch on — when the client's shipping_fee_rules are added, changed or removed)

POST /revenue-recovery/scan?client_id=...              orchestrator-go (the real scan entrypoint)
  -> DetectionClient.StoreSnapshot                     internal/client/store.go checkShippingFee: shipping_fee a list
                                                       of <= 1000, shipping_fee_rules absent/null/object (else
                                                       ErrBadSnapshot: nothing run, nothing written)
  -> RunFullScan: agentCall "shipping-fee-leaks-v1"    internal/orchestrator/orchestrator.go, only when the snapshot
                                                       carries records; ONE request (SF-2 counts a pattern)
  -> DetectionClient.DetectShippingFeeLeaks            internal/client/client.go: records and rules, unchanged, to:

POST /agents/shipping-fee-leaks/detect                 api.py detect_shipping_fee_leaks (bearer token; no side effect)
     {client_id, shipping_fee: snapshot.shipping_fee (<= 1000), rules?: snapshot.shipping_fee_rules}
  -> ShippingFeeLeaksRequest                           body limit computed from the model (request_limits); two
                                                       different records under one order_id -> 422
  -> _run_agent(shipping_fee_leaks.detect, group "store")  agents/shipping_fee_leaks.py: SF-2, SF-1, SF-4
  -> findings (leak_category shipping_fee_leak; entity order; evidence OBSERVED, ESTIMATED or UNKNOWN)
  -> orchestrator-go validates each finding and records it on the evidence ledger

rr_report.build_report(scan) / render_markdown         rr_report.py: "Shipping and currency-conversion leaks" row
                                                       (covered when the coverage note says so), OBSERVED / ESTIMATED
                                                       columns apart, no projection, one line with the counts
  -> next department: the client report (Delivery) and, through orchestrator-go, the evidence ledger
```

## What is wired and how it is tested

| Step | Test |
|---|---|
| ORDERS_QUERY SHA-256 equals base; switch off sends exactly it; off snapshot/ledger unchanged | `services/detection-py/tests/test_shipping_fee_leaks.py` |
| Switch on sends ORDERS_QUERY_SHIPPING_FEE; no forbidden or unrequested field; strict parse refuses extras | same file |
| Records, counts, coverage, rules in the snapshot; no configured rule = exactly as off; rules change drops the snapshot (env on only) | same file |
| SF-1 / SF-2 / SF-4 at and past each threshold, classes, precedence, determinism, longest causes | same file |
| Detect route (auth, 422s, duplicate order ids, exact repeats) | same file, through the real FastAPI app |
| Fixture-fed sync -> snapshot -> detect -> report (planted: all 7 found with hand-worked figures; clean: 0) | same file, `test_planted_store_end_to_end...`, `test_clean_store_end_to_end...` |
| Worst-case legal batch fits the route's computed body limit | `services/detection-py/tests/test_body_limits.py` (a `shipping_fee` worst-case item and rules added) |
| orchestrator-go scan route -> snapshot -> shipping-fee route -> ledger; malformed values refused | `services/orchestrator-go/cmd/orchestrator/store_shipping_fee_scan_test.go` (fake detection-py) |

Not run: orchestrator-go against a live detection-py process (each side is tested against a fake of the other), and
anything against a real Shopify store (none in scope). The Go tests ran only on the remote runner (the local Go
toolchain is 1.24.7; the module needs 1.27.3).

## Merge notes

- Lanes A, I and J edit the same spots: `zbm_schema` `LeakCategory`, `api.py` route table and imports,
  `rr_report.py` (`_title`, title maps, `NO_PROJECTION_AGENTS`, the counts line), `store_connector/service.py`
  (`_build`, constructor, `from_env`, `status`, `Snapshot`), `tests/test_body_limits.py`, `tests/_store_fakes.py`
  (the fake's query assertion), and in orchestrator-go `client/store.go`, `client/client.go` and `RunFullScan`. All
  are additive; keep all. `_title` should become one function over every title map, `NO_PROJECTION_AGENTS` the union.
  `zbm_schema.shipping_fee.OrderFinancialStatus` duplicates Lane J's `zbm_schema.refunds.FinancialStatus`: merge to
  one enum.
- Open question Q-N1 (`/home/claude/briefs/shipfee-questions.md`): `tests/test_dollar_range.py::
  test_class_names_are_the_detectors_own` fails on the new leak category until Andre approves the test change (same as
  Q-A1, Q-I1, Q-J1).
