# Wiring map, Lane L: coupon-code leak tracker (`coupon-leaks-v1`)

Rules: `docs/rr/coupon-leaks.md`. Switch: `RR_STORE_COUPON_CHECKS_ENABLED=1` on detection-py (default off; off, the
snapshot is byte-for-byte what it was before this lane).

## Path

```
POST /stores/sync {client_id}                         detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                store_connector/service.py (all ADR 0020 gates unchanged)
     -> ShopifySession.read_orders                    same ORDERS_QUERY, same scopes (read_orders [+ read_all_orders])
     -> translate(read.orders)                        orders for the order agents (unchanged)
     -> translate_coupon_uses(read.orders, orders)    store_connector/coupons.py, ONLY when the switch is on
     -> _build: snapshot["coupon_uses"], coverage["coupon_uses"], coverage.agents["coupon-leaks-v1"]
                                                      (NOT COVERED with the reason when > 1000 uses; then no records)
     -> ledger rr_store_read_completed                payload gains "coupon_uses" counts (no per-order data)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale)

POST /stores/snapshot {client_id}                     api.py store_snapshot: the held snapshot, no outbound call

POST /agents/coupon-leaks/detect                      api.py detect_coupon_leaks (bearer token; records claims)
     {client_id, as_of: coverage.taken_at, coupon_uses: snapshot.coupon_uses (<= 1000), rules?}
  -> CouponLeaksRequest                               body limit computed from the model (request_limits)
  -> _run_agent(ClaimBook.report, group_by=code)      agents/coupon_claims.py (coupon-leaks.md section 6): reads
                                                      rr_store claims (read_events), records rr_coupon_claim, caps
                                                      each figure by ledger order; unreadable/unrecorded: 503 coded
  -> coupon_leaks.episodes                            agents/coupon_leaks.py: per code (simple case variants), every
                                                      key of the request passed along (distinct entity ids), exact
                                                      repeats dropped, one order's case variants counted once,
                                                      conflicting rows 422; one finding per surge episode
  -> findings (leak_category coupon_leak, entity discount_code, period_label = surge episode onset day,
               evidence ESTIMATED attributed/low or UNKNOWN; cause UNCERTAIN)

rr_report.build_report(scan) / render_markdown        rr_report.py: "Discount codes used far above their usual rate"
                                                      row (only when the coverage note lists it), ESTIMATED column,
                                                      never projected to a year; findings titled "code `X` (from day)"
  -> next department: the client report (Delivery); evidence ledger once orchestrator-go is wired (below)
```

## What is wired and how it is tested

| Step | Test (all in `services/detection-py/tests/test_coupon_leaks.py`) |
|---|---|
| Detector rules, thresholds, figure arithmetic, dedupe, hostile code text | `test_a_planted_surge...` through `test_rules_and_records_refuse...` |
| Snapshot records from fake Shopify nodes | `test_records_count_accepted_codes...`, `test_the_record_cap_matches_one_request` |
| Switch off = unchanged snapshot bytes; switch on = records, counts, coverage, ledger count; over-cap = NOT COVERED | `test_switch_*`, `test_more_uses_than_one_request_holds...` |
| Detect route (auth, 422s, conflicting rows) through the real FastAPI app | `test_route_needs_auth...`, `test_two_different_rows...` |
| Fake Shopify -> /stores/sync -> /stores/snapshot -> detect -> report (planted: both cases found with the expected figure and label, discount-misuse still finds the 2 stacked orders; clean store: 0 findings) | `test_planted_store_end_to_end...`, `test_clean_store_end_to_end...` (fixtures: `tests/_coupon_store.py`) |
| Worst-case legal body accepted, one byte over is 413 | `tests/test_body_limits.py` (additive `coupon_uses` case) |

## Not wired (stated, not hidden)

- **orchestrator-go** does not call `/agents/coupon-leaks/detect`. To wire it, mirror Lane I: `internal/client/store.go`
  (accept `coupon_uses` <= 1000 in the snapshot), `internal/client/client.go` (`DetectCouponLeaks`),
  `internal/orchestrator/orchestrator.go` `RunFullScan` (call it only when the snapshot carries `coupon_uses`, with
  `as_of = coverage.taken_at`), and `ledger_record.go` `entityTypes` must accept `discount_code` (Q-L2). Until then a
  real scan never runs this check, and the switch should stay off in deployment.
- Nothing ran against a real Shopify store, and no Shopify docs were read tonight (no web tools): field meanings
  are from ADR 0020 S12-S18.

## Merge notes

- Lane I (`claude/rr-leak-3-20261208`) edits the same spots: `zbm_schema.LeakCategory`, `api.py` (imports, request
  model, route table, route), `rr_report.py` (`_title`, a second titles map, `NO_PROJECTION_AGENTS`, `build_report`
  agent order), `store_connector/service.py` (module docstring, imports, switch helper, constructor, `from_env`,
  `status`, `_sync_locked`, `_build`), `tests/test_body_limits.py` (`worst_item`, `worst_body` head). All conflicts
  are additive: keep both. When merging: one `_title` over `AGENT_TITLES`, `PAYMENT_AGENT_TITLES` and
  `COUPON_AGENT_TITLES`; one `NO_PROJECTION_AGENTS` holding both agents; in `_build` apply both optional record sets
  to the same `hashed` dict.
- Open question Q-L1 (`/home/claude/briefs/coupon-questions.md`): `tests/test_dollar_range.py::
  test_class_names_are_the_detectors_own` fails on the new `coupon_leak` category until Andre approves a test change.
