# Wiring map: Lane Q tracking / attribution breaks (`tracking-leaks-v1`)

Written by eng-leak-19, Dec 9 2026. Spec: `docs/rr/tracking-leaks.md`. Everything below runs only with
`RR_STORE_TRACKING_CHECKS_ENABLED=1` on detection-py (default off; off = byte-identical to main).

```
POST /stores/sync {"client_id"}                       detection-py api.py store_sync (bearer token)
  -> StoreService.sync -> _sync_locked                store_connector/service.py (all ADR 0020 gates, record-first)
     -> ShopifySession.preflight / read_orders         shopify_client.py: ORDERS_QUERY, unchanged
     -> _read_tracking                                 service.py: only with the switch on
        -> timezone_facts(conn.store_timezone)         zbm_schema/store_zone.py (Q-T2): the registered zone, else
                                                       UTC; malformed / unresolvable -> nothing read, row NOT
                                                       COVERED (timezone_malformed / timezone_unresolved)
        -> ShopifySession.read_tracking                shopify_client.py _read_pages(TRACKING_QUERY,
                                                       TrackingOrdersData, 50): same deadline, cost budget, caps;
                                                       every requested field required (Q-T4: left out -> refused)
           failure (not kill switch) -> TrackingRead(failed=<code>): orders read stands
        -> translate_tracking + check_unique           store_connector/tracking.py: TrackingRecord per order
                                                       (categories only; test / cancelled counted, left out);
                                                       one order with two different records ->
                                                       TRACKING_RECORDS_CONFLICT, NOT COVERED, orders read stands
                                                       (Q-T5)
     -> _build -> _add_tracking                        service.py: snapshot.tracking {as_of, store_timezone,
                                                       records};
                                                       coverage.tracking (counts + facts) and
                                                       coverage.agents["tracking-leaks-v1"] via
                                                       tracking.coverage_entry -> agents.tracking_leaks.coverage_facts
     -> ledger rr_store_read_completed                 payload gains "tracking" (counts / read_failed only)
  storage: the in-memory snapshot per client (no disk; dropped on restart, deregistration, staleness)

POST /stores/snapshot {"client_id"}                   detection-py: the held body, unchanged (never outbound)

POST /revenue-recovery/scan?client_id=...             orchestrator-go (the real scan entrypoint)
  -> DetectionClient.StoreSnapshot                     internal/client/store.go checkTracking: tracking absent/null
                                                       (agent not run) or {as_of: RFC 3339 with offset, records:
                                                       list <= 1000, store_timezone: optional zone-shaped name};
                                                       else ErrBadSnapshot (nothing run or written)
  -> RunFullScan: agentCall "tracking-leaks-v1"        internal/orchestrator/orchestrator.go, whenever the snapshot
                                                       carries a tracking object (Q-T8: an empty records list still
                                                       runs the agent; harmless: it finds nothing)
  -> DetectionClient.DetectTrackingLeaks               internal/client/client.go: {client_id, as_of, tracking,
                                                       store_timezone (omitted when the snapshot names none)}

POST /agents/tracking-leaks/detect                    api.py detect_tracking_leaks (bearer token; no side effect)
  -> TrackingLeaksRequest                              body limit computed from the model; conflicting records for
                                                       one order_id -> 422; exact repeats count once;
                                                       store_timezone (default UTC) must resolve, else 422
  -> _run_agent(tracking_leaks.detect, group "store")  agents/tracking_leaks.py: TQ-1, TQ-2 over store days
  -> findings (tracking_attribution_break; platform; UNKNOWN; period_label = the break's onset day, stable across
     daily reads; Q-T1)
  -> orchestrator-go checkFinding, then the evidence ledger (rrf1 record, no amount)

rr_report.build_report / render_markdown              rr_report.py: "Tracking and attribution breaks" row from the
                                                       coverage note, no projection, store-level heading, counts line;
                                                       refuses a NOT COVERED tracking row that has findings
  -> next department: the client report (Delivery); onboarding-py i03 priority fusion consumes the category
     (unmapped today -> its own topic)
```

## What is wired and how it is tested

| Step | Test |
|---|---|
| ORDERS_QUERY / PREFLIGHT_QUERY SHA-256 equal main's | `services/detection-py/tests/test_tracking_leaks.py::test_main_queries_are_unchanged` |
| Switch off (unset, 0, true, " 1x", ""): sync answer, snapshot, status, ledger, query list byte-identical to main | `test_switch_off_is_byte_identical_to_main` (hashes from main's code) |
| Switch on: preflight, orders, then tracking pages; status flag | `test_switch_on_sends_both_queries_in_order` |
| Query has no customer / URL / click-id field; records keep categories only | `test_tracking_query_is_...`, `test_snapshot_keeps_categories_only_...` |
| Unrequested field, ACCESS_DENIED, unknown error, shop inactive, cost budget: NOT COVERED with the code, orders read stands, ledger says so, report says so | `test_an_unrequested_field_...`, `test_tracking_read_failure_...`, `test_cost_budget_...` |
| Q-T1..Q-T6 fixes (eng-leak-23): one id per break across 40/50/66 daily rolling reads (through sync -> snapshot -> detect); store days in the registered zone, unusable zone NOT COVERED, route refuses it, server TZ irrelevant; steady small stores silent over 30 reads; left-out fields refused; conflicting duplicate -> NOT COVERED with the orders read standing; PARTLY when one rule judged | `services/detection-py/tests/test_lane_q_fixes.py` |
| orchestrator-go forwards `tracking.store_timezone` unchanged (omitted when absent); a non-zone value refuses the snapshot | `store_tracking_scan_test.go::TestStoreTracking_StoreTimezoneIsForwardedUnchanged` |
| Kill switch mid tracking read stops the sync, nothing held | `test_kill_switch_during_the_tracking_read_...` |
| sync -> snapshot -> detect -> report, planted TQ-1 / TQ-2, clean store, noise channels, unjudgeable stores, not-ready orders, recovered breaks, stable finding id | `test_planted_*`, `test_clean_store_*`, `test_noise_*`, `test_unjudgeable_*`, `test_orders_shopify_*`, `test_a_break_*`, `test_finding_id_is_stable_*` |
| Thresholds exact (counts, half, 30 points, 1.5x, two-thirds baseline), coverage/finding agreement on 120 seeded stores | unit tests in the same file |
| Detect route: auth, duplicates, malformed bodies, body limit | same file; `tests/test_body_limits.py` (tracking worst case added) |
| orchestrator-go: records and as_of reach the route unchanged in one request; UNKNOWN platform finding recorded; no records -> agent not run; malformed tracking -> scan refused, nothing written | `services/orchestrator-go/cmd/orchestrator/store_tracking_scan_test.go` (fake detection-py) |

Not run: orchestrator-go against a live detection-py process (each side is tested against a fake of the other);
anything against a real Shopify store (none in scope); the Go tests locally under the module's own toolchain
(1.27.3 is not downloadable here: they ran in a scratch copy under Go 1.24 for a signal, and in the remote GO=1 run).
