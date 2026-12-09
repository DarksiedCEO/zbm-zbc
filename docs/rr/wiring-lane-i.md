# Wiring map, Lane I: failed and unpaid payments (`failed-payments-v1`)

Rules: `docs/rr/failed-payments.md`. Switch: `RR_STORE_PAYMENT_CHECKS_ENABLED=1` on detection-py (default off; off,
the snapshot is byte-for-byte what it was before this lane).

## Path

```
POST /stores/sync {client_id}                         detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                store_connector/service.py (all ADR 0020 gates unchanged)
     -> ShopifySession.read_orders                    same ORDERS_QUERY, same scopes (read_orders [+ read_all_orders])
     -> translate(read.orders)                        orders for the order agents (unchanged)
     -> translate_payments(read.orders)               store_connector/payments.py, ONLY when the switch is on
     -> _build: snapshot["payments"], coverage["payments"], coverage.agents["failed-payments-v1"]
     -> ledger rr_store_read_completed                payload gains "payments" counts (no per-order data)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale)

POST /revenue-recovery/scan?client_id=...             orchestrator-go (the real scan entrypoint)
  -> DetectionClient.StoreSnapshot                    internal/client/store.go: payments must be a list of <= 1000
                                                      and coverage.taken_at RFC 3339 (else ErrBadSnapshot, no ledger)
  -> RunFullScan: agentCall "failed-payments-v1"      internal/orchestrator/orchestrator.go, only when the snapshot
                                                      carries payments; one request, as_of = coverage.taken_at
  -> DetectionClient.DetectFailedPayments             internal/client/client.go: the snapshot's payments, unchanged, to:

POST /agents/failed-payments/detect                   api.py detect_failed_payments (bearer token; no side effect)
     {client_id, as_of: coverage.taken_at, payments: snapshot.payments (<= 1000), rules?}
  -> FailedPaymentsRequest                            body limit computed from the model (request_limits)
  -> _run_agent(failed_payments.detect)               agents/failed_payments.py, per record, duplicate-id guard
  -> findings (leak_category failed_payment, entity order, evidence OBSERVED or UNKNOWN)

rr_report.build_report(scan) / render_markdown        rr_report.py: "Failed and unpaid payments" row (covered when the
                                                      coverage note lists it), OBSERVED column only, no projection,
                                                      one line with the payment-state counts
  -> next department: the client report (Delivery) and, through orchestrator-go, the evidence ledger
```

## What is wired and how it is tested

| Step | Test |
|---|---|
| Snapshot records + coverage (switch on), unchanged snapshot (switch off) | `services/detection-py/tests/test_failed_payments.py` |
| Detect route (auth, 422s, duplicate ids) | same file, through the real FastAPI app |
| Fixture-fed sync -> snapshot -> detect -> report (planted: all 7 found; clean: 0) | same file, `test_planted_store_end_to_end...`, `test_clean_store...` |
| orchestrator-go scan route -> snapshot -> failed-payments route -> ledger | `services/orchestrator-go/cmd/orchestrator/store_payments_scan_test.go` (fake detection-py) |

Not run: orchestrator-go against a live detection-py process (both sides are tested against fakes of the other),
and anything against a real Shopify store (none is in scope tonight).

## Merge notes

- Lane A (`claude/rr-leak-1-20261208`) edits the same spots (and, in orchestrator-go, `client/store.go`,
  `client/client.go` and the same place in `RunFullScan`): `zbm_schema.LeakCategory`, `api.py` route table,
  `rr_report.py` (`_title`, title maps), `store_connector/service.py` (`_build`, constructor), `tests/test_body_limits.py`
  (worst-case helper). Both sides add; the conflicts are additive (keep both). Lane A's `_title` and this lane's
  `_title` should become one function over `AGENT_TITLES`, `CATALOG_AGENT_TITLES` and `PAYMENT_AGENT_TITLES`.
- Open question Q-I1 (`/home/claude/briefs/failedpay-questions.md`): `tests/test_dollar_range.py::
  test_class_names_are_the_detectors_own` fails on the new leak category until Andre approves the test change.
