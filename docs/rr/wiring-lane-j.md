# Wiring map, Lane J: refund anomalies (`refund-anomalies-v1`)

Rules: `docs/rr/refund-anomalies.md`. Switch: `RR_STORE_REFUND_CHECKS_ENABLED=1` on detection-py (default off; off,
the snapshot is byte-for-byte what it was before this lane and orchestrator-go runs the same eight agents).

## Path

```
POST /stores/sync {client_id}                          detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                 store_connector/service.py (all ADR 0020 gates unchanged)
     -> ShopifySession.read_orders                     switch off: main's ORDERS_QUERY, byte-identical. Switch on
                                                       (Dec 9 2026 amendment): ORDERS_QUERY_REFUNDS (+ order total,
                                                       refund lines, Dec 11: refunds' orderAdjustments amounts);
                                                       same scopes. Refused / unparsed / too costly ->
                                                       same page again with ORDERS_QUERY, check NOT COVERED.
                                                       Customer switch also on (RR_STORE_REFUND_CUSTOMER_MATCH_
                                                       ENABLED=1 + RR_STORE_CUSTOMER_MATCH_KEY): ORDERS_QUERY_
                                                       REFUNDS_CUSTOMER (+ customer { id }); refused / unparsed /
                                                       too costly -> same page with ORDERS_QUERY_REFUNDS, no keys
     -> translate(read.orders)                         orders for the order agents (unchanged)
     -> translate_refunds(read.orders)                 store_connector/refunds.py, ONLY when the switch is on;
                                                       adjustments taken off refund lines; per-line amounts written
                                                       only when each is <= the record's adjustments, on a refunded
                                                       line, and entry + refunded subtotal <= the line's value
                                                       after discounts (leak-47); else "not recorded", order kept;
                                                       read-but-beyond-range orders counted apart (leak-44);
                                                       customer id -> keyed HMAC customer_key (customer switch
                                                       only), id dropped
     -> _build: snapshot["refunds"], coverage["refunds"], coverage.agents["refund-anomalies-v1"]
     -> ledger rr_store_read_completed                 payload gains "refunds" counts (no per-order data)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale)

POST /revenue-recovery/scan?client_id=...              orchestrator-go (the real scan entrypoint)
  -> DetectionClient.StoreSnapshot                     internal/client/store.go: refunds must be a list of <= 1000
                                                       (else ErrBadSnapshot: nothing run, nothing written)
  -> RunFullScan: agentCall "refund-anomalies-v1"      internal/orchestrator/orchestrator.go, only when the snapshot
                                                       carries refunds; ONE request (the rates are over the whole read)
  -> DetectionClient.DetectRefundAnomalies             internal/client/client.go: the snapshot's refunds, unchanged, to:

POST /agents/refund-anomalies/detect                   api.py detect_refund_anomalies (bearer token; no side effect)
     {client_id, refunds: snapshot.refunds (<= 1000), rules?}
  -> RefundAnomaliesRequest                            body limit computed from the model (request_limits); two
                                                       different records under one order_id -> 422; per-line
                                                       lists: 422 only for structural shapes no connector version
                                                       wrote (zbm_schema/refunds.py); every record an earlier
                                                       connector wrote is accepted and read as today's connector
                                                       writes it ('not recorded' where a value check fails;
                                                       leak-47 round 5, rt-revenant p102 / p106)
  -> _run_agent(refund_anomalies.detect, group "store") agents/refund_anomalies.py: R1-R4 over the whole batch
  -> findings (leak_category refund_anomaly; entity order | sku | discount_code; evidence ESTIMATED (R1, R2) or
     UNKNOWN (R3, R4); this check makes no OBSERVED figure since AEGIS fix round 1)
  -> orchestrator-go validates each finding (ledger_record.go: entityTypes now lists sku and discount_code) and
     records it on the evidence ledger

rr_report.build_report(scan) / render_markdown         rr_report.py: "Refund anomalies" row (covered when the coverage
                                                       note lists it), OBSERVED and ESTIMATED columns kept apart, no
                                                       projection, headings name the entity (order / SKU / discount
                                                       code), one line with the refund counts
  -> next department: the client report (Delivery) and, through orchestrator-go, the evidence ledger
```

## What is wired and how it is tested

| Step | Test |
|---|---|
| Records + counts + coverage (switch on), unchanged snapshot and ledger payload (switch off) | `services/detection-py/tests/test_refund_anomalies.py` |
| Each rule at and just past its thresholds, configurable rules, no-figure cases, determinism | same file |
| Detect route (auth, 422s, duplicate order ids, exact repeats) | same file, through the real FastAPI app |
| Fixture-fed sync -> snapshot -> detect -> report (planted: all 5 found with hand-worked figures; clean: 0) | same file, `test_planted_store_end_to_end...`, `test_clean_store_end_to_end...` |
| Refund form of the read, its fallback to ORDERS_QUERY (NOT COVERED), per-line attribution (AEGIS r3 P13 grids and e2e, P14 fuzz), R2 order total (p2 / p10 grids), switch-off query = main's (SHA-256 pinned) | `services/detection-py/tests/test_lane_j_refund_lines.py` (Dec 9 2026) |
| Worst-case legal batch fits the route's computed body limit | `services/detection-py/tests/test_body_limits.py` (a `refunds` worst-case item added) |
| orchestrator-go scan route -> snapshot -> refund-anomalies route -> ledger (sku and discount_code entities accepted) | `services/orchestrator-go/cmd/orchestrator/store_refunds_scan_test.go` (fake detection-py) |
| AEGIS @d8dbb47 fix round 3: customer tie-break gives the lowest figure (property test + direction shapes), per-line adjustments checked against the record, beyond-range coverage count, cause-length margin, mutation kills | `services/detection-py/tests/test_lane_j_leak44.py` (eng-leak-44, Dec 11 2026) |
| AEGIS @bd3bd3e fix round 4: customer step uses the largest refunder wherever it sorts (property test, p100 oracle), per-line bound (p101) and the connector never breaking it (property over random fake orders), d8dbb47 records accepted (p102), no amount without a per-line list (p67), stated adjustments bounded by the SKU's lines (property), changed-line mutation kills | `services/detection-py/tests/test_lane_j_leak47.py` (eng-leak-47, Dec 11 2026; round 5: p106 earlier-connector records, p107 price lift, the only remaining 422s) |

Not run: orchestrator-go against a live detection-py process (each side is tested against a fake of the other), and
anything against a real Shopify store (none is in scope tonight).

## Merge notes

- Lanes A (`claude/rr-leak-1-20261208`) and I (`claude/rr-leak-3-20261208`) edit the same spots: `zbm_schema`
  `LeakCategory` / `EntityType`, `api.py` route table, `rr_report.py` (`_title`, title maps, `NO_PROJECTION_AGENTS`),
  `store_connector/service.py` (`_build`, constructor, `from_env`, `status`), `tests/test_body_limits.py` (worst-case
  helper), and in orchestrator-go `client/store.go`, `client/client.go`, `ledger_record.go` `entityTypes` and the same
  place in `RunFullScan`. All three add; the conflicts are additive (keep all). `_title` should become one function
  over every title map, and `NO_PROJECTION_AGENTS` the union.
- Lane N (`claude/rr-leak-10-20261208`) adds its own second query form (`ORDERS_QUERY_SHIPPING_FEE`, also with
  `totalPriceSet`) and a `shipping_fee` flag on `read_orders`; Lane J adds `ORDERS_QUERY_REFUNDS` and a `refunds`
  flag. Merging both needs one combined form when both switches are on (keep both selections; `totalPriceSet` once).
- Open question Q-J1 (`/home/claude/briefs/refund-questions.md`): `tests/test_dollar_range.py::
  test_class_names_are_the_detectors_own` fails on the new leak category until Andre approves the test change
  (same as Q-A1 and Q-I1).
