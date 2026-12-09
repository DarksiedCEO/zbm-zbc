# Wiring map, Lane M: revenue and order-volume anomalies (`revenue-anomalies-v1`)

Rules: `docs/rr/revenue-anomalies.md`. Switch: `RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED=1` on detection-py (default
off; off, the snapshot is byte-for-byte what it was before this lane). Optional registration field: `store_timezone`
on a connection in `RR_STORE_CONNECTIONS_FILE` (unset = UTC days).

## Path

```
POST /stores/sync {client_id}                         detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                store_connector/service.py (all ADR 0020 gates unchanged)
     -> ShopifySession.read_orders                    same ORDERS_QUERY, same scopes (read_orders [+ read_all_orders])
     -> translate(read.orders)                        orders for the order agents (unchanged)
     -> StoreService._revenue: translate_revenue      store_connector/revenue.py, ONLY when the switch is on; any
        + revenue_facts                               failure marks only revenue-anomalies-v1 NOT COVERED
                                                      (revenue_records_unusable), never the sync
     -> _build: snapshot["revenue_orders"], coverage["revenue"] (counts, complete_from, store_timezone,
                timezone_source, timezone_resolved, complete_days, days_judged, reason_not_judged: computed by
                revenue_facts -> agents/revenue_anomalies.judgement_facts with the default rules),
                coverage.agents["revenue-anomalies-v1"] (NOT covered, with the reason, when no day can be judged)
     -> ledger rr_store_read_completed                payload gains "revenue" counts (no per-order data)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale)

POST /stores/snapshot {client_id}                     the held snapshot (no outbound call)

POST /agents/revenue-anomalies/detect                 api.py detect_revenue_anomalies (bearer token; no side effect)
     {client_id, as_of: coverage.taken_at, complete_from: coverage.revenue.complete_from,
      store_timezone: coverage.revenue.store_timezone, revenue_orders: snapshot.revenue_orders (<= 1000), rules?}
  -> RevenueAnomaliesRequest                          body limit computed from the model (request_limits); 422 on a
                                                      future as_of, complete_from after as_of or > 366 days before it,
                                                      an unresolvable zone, two different records under one id
                                                      ; unknown keys (extra="forbid"), instants before 1970, instants
                                                      that are not ISO text, and non-IANA zones are 422
  -> _run_agent(revenue_anomalies.detect, one group)  agents/revenue_anomalies.py: store days -> baselines -> rules
                                                      -> episodes; a ValueError is 422 agent_value_error, any other
                                                      exception (every agent) a closed 503 agent_internal_error
  -> findings (leak_category revenue_anomaly, entity platform/<rule series>, period = first day, evidence UNKNOWN,
               no figure, cause UNCERTAIN)

rr_report.build_report(scan) / render_markdown        rr_report.py: refuses (ReportInputError) a revenue-anomaly
                                                      finding with a dollar figure or evidence other than UNKNOWN;
                                                      "Revenue and order-volume anomalies" row (covered
                                                      when the coverage note lists it), no figure, no projection; one
                                                      line with the record counts and the time zone; finding headings
                                                      "store days from <date> (`<series>`)"
  -> next department: the client report (Delivery) and, through orchestrator-go, the evidence ledger
```

## What is wired and how it is tested

| Step | Test (`services/detection-py/tests/`) |
|---|---|
| Records + coverage (switch on); unchanged snapshot (switch off); `store_timezone` unset / malformed / unknown | `test_revenue_anomalies.py` |
| Detect route (auth, 422s, duplicate ids, exact repeats) | same file, through the real FastAPI app |
| Fake Shopify -> `/stores/sync` -> `/stores/snapshot` -> detect route -> `rr_report` (planted: all 7 expected findings, nothing else; steady: 0) | same file, `test_planted_store_end_to_end...`, `test_steady_store_end_to_end...`; plans in `tests/fixtures/revenue_anomalies_{planted,steady}.json` |
| Worst-case legal body is accepted and inside the route's computed limit | `test_body_limits.py` (helper branch added for `revenue_orders`) |
| AEGIS rt-gremlin fix round 2 (day end with fold rules, truthful tolerance text, IANA-only zones on route and registration, ISO-only instants) | `test_lane_m_gremlin_r2.py` |
| AEGIS rt-gremlin fix round 1 (flat baseline, year 1, out-of-window order at sync, per-client time zone, report figure, skipped date, unknown key, `-0.00`, switch-OFF status keys, 503 guard) | `test_lane_m_gremlin_r1.py` |

## NOT wired (needs a decision or another lane)

- **orchestrator-go** does not call `/agents/revenue-anomalies/detect` yet: `RunFullScan` and `client/store.go` (the
  snapshot decoder) know nothing of `revenue_orders`, so a live scan never runs this check. The ledger record check
  (`internal/orchestrator/ledger_record.go`) would accept its findings as they are: it checks `leak_category` by
  pattern and length (`revenue_anomaly` passes) and `entity_type` against a list that has `platform`. Lane I made the same change for `failed_payments` on `claude/rr-leak-3-20261208`; this lane's Go side
  should follow that one once Q-M1 is answered (the edits overlap the same lines). In the tests above, the scan is
  done by the test itself (`_scan`), exactly as Lane I's detection-py tests do.
- `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` fails on the new category (Q-M1).
- Not run: anything against a real Shopify store or a live orchestrator-go (none in scope tonight).

## Merge notes

Lane I (`claude/rr-leak-3-20261208`) and Lane A (`claude/rr-leak-1-20261208`) touch the same spots; every conflict is
additive (keep both): `zbm_schema.LeakCategory`, `api.py` (imports, request model, `ROUTE_REQUEST_MODELS`, route),
`rr_report.py` (Lane I's `_title` and this lane's `_title` become one function over `AGENT_TITLES`,
`PAYMENT_AGENT_TITLES` and `REVENUE_AGENT_TITLES`; both lanes add a line after the orders-read line),
`store_connector/service.py` (constructor flag, `from_env`, `status`, `_sync_locked`, `_build`: both lanes now build
`hashed` the same way), `tests/test_body_limits.py` (worst-case helper branches).
