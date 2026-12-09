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

POST /stores/snapshot {client_id}                     returns the snapshot JSON (payments included when on)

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

## What is wired and what is not

| Step | State |
|---|---|
| Snapshot records + coverage (switch on) | built, tested (`tests/test_failed_payments.py` switch tests) |
| Detect route | built, tested through the real FastAPI app (auth, 422s, duplicate ids) |
| Report | built, tested end to end from the fixture-fed `/stores/sync` (`test_planted_store_end_to_end...`, `test_clean_store...`) |
| orchestrator-go `RunFullScan` calling the route | NOT wired in this commit (see below) |

orchestrator-go today posts a store snapshot's `orders` to the order agents only and ignores unknown snapshot keys
(`internal/client/store.go` uses `json.Unmarshal`, not strict), so a snapshot with `payments` is read safely and the
check simply does not run in a real scan until the Go call is added: `StoreSnapshot.Payments json.RawMessage`,
`DetectionClient.DetectFailedPayments(ctx, tenant, asOf, payments)` with `asOf` = the coverage note's `taken_at`,
and an `agentCall{"failed-payments-v1", ...}` appended when the snapshot carries `payments` (the same shape Lane A
used for `broken-store-flows-v1` on `claude/rr-leak-1-20261208`).

## Merge notes

- Lane A (`claude/rr-leak-1-20261208`) edits the same spots: `zbm_schema.LeakCategory`, `api.py` route table,
  `rr_report.py` (`_title`, title maps), `store_connector/service.py` (`_build`, constructor), `tests/test_body_limits.py`
  (worst-case helper). Both sides add; the conflicts are additive (keep both). Lane A's `_title` and this lane's
  `_title` should become one function over `AGENT_TITLES`, `CATALOG_AGENT_TITLES` and `PAYMENT_AGENT_TITLES`.
- Open question Q-I1 (`/home/claude/briefs/failedpay-questions.md`): `tests/test_dollar_range.py::
  test_class_names_are_the_detectors_own` fails on the new leak category until Andre approves the test change.
