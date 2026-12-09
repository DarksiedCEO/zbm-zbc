# Wiring map, Lane O: chargeback and dispute leaks (`chargeback-leaks-v1`)

Rules: `docs/rr/chargeback-leaks.md`. PROPOSED scope and queries: `docs/adr/0020-amendment-draft-dispute-reads.md`.
Switches (both default off): `RR_STORE_DISPUTE_CHECKS_ENABLED=1` on detection-py AND `"dispute_reads": true` on the
connection entry. Either off: the query, snapshot, status and ledger payload are byte-for-byte main's (tested).

## Path

```
POST /stores/sync {client_id}                         detection-py api.py store_sync (service bearer token)
  -> StoreService.sync -> _sync_locked                store_connector/service.py (every ADR 0020 gate unchanged)
     -> ShopifySession(dispute_reads=True)            store_connector/shopify_client.py, only with both switches
        -> preflight: check_scopes(disputes=True)     + read_shopify_payments_disputes required (PROPOSED)
        -> read_orders: ORDERS_QUERY_DISPUTES         store_connector/shopify_models.py (OrderNodeDisputes)
     -> translate(read.orders)                        orders for the order agents (unchanged)
     -> _read_disputes                                 service.py
        -> dispute_ids(read.orders)                   store_connector/chargebacks.py
        -> session.read_disputes(ids)                 DISPUTES_QUERY via nodes(ids:), 50 per request, <= 250
                                                      (a refusal here -> DisputesRead.failed, NOT a failed sync;
                                                      the kill switch still stops everything)
        -> translate_disputes(...)                    DisputeRecord per dispute read in full; unread counted
     -> _build: snapshot["disputes"], coverage["disputes"], coverage.agents["chargeback-leaks-v1"]
     -> ledger rr_store_read_completed                payload gains "disputes" counts (numbers only)
  storage: the in-memory snapshot per client (no disk; dropped on restart, on deregistration, when stale, and when the
           connection's dispute_reads flag changes while the environment switch is on)

GET /stores/{client_id}/status                        gains "dispute_checks": true only with both switches on

POST /revenue-recovery/scan?client_id=...             orchestrator-go (the real scan entrypoint)
  -> DetectionClient.StoreSnapshot                    internal/client/store.go checkDisputes: a list of <= 250 and
                                                      coverage.taken_at RFC 3339 (else ErrBadSnapshot, nothing written)
  -> RunFullScan: agentCall "chargeback-leaks-v1"     internal/orchestrator/orchestrator.go, only when the snapshot
                                                      carries disputes; one request, as_of = coverage.taken_at
  -> DetectionClient.DetectChargebackLeaks            internal/client/client.go: the records, unchanged, to:

POST /agents/chargeback-leaks/detect                  api.py detect_chargeback_leaks (bearer token; no side effect)
     {client_id, as_of, disputes (<= 1000)}           ChargebackLeaksRequest (extra fields refused; body limit 1 MiB
                                                      computed from the model; dates strict YYYY-MM-DD)
  -> _unique_disputes                                 exact repeat dropped; two rows with one dispute_id -> 422
  -> _run_agent(chargeback_leaks.detect, group_by=order_id)
  -> findings (leak_category chargeback_dispute, entity order, ESTIMATED or UNKNOWN)

  -> orchestrator-go: checkFinding, ledger record (started/findings/completed), correlation overlaps

rr_report.build_report(scan) / render_markdown        rr_report.py: "Chargebacks and disputes" row (from the coverage
                                                      note), Estimated column only, NO projection, the dispute lines
                                                      (read counts, NOT COVERED for a failed or partial read, fees not
                                                      read, repeated SKUs escaped, untracked INR count)
  -> next department: the client report (Delivery / report receiver, see Lane W's report-handoff-seam note) and,
     through orchestrator-go, the evidence ledger
```

## What is wired and how it is tested

| Step | Test |
|---|---|
| Switch off (3 combinations) = main: sync answer, snapshot bytes, status, ledger events, queries sent | `tests/test_chargeback_leaks.py::test_either_switch_off_is_byte_identical_to_main` |
| `ORDERS_QUERY` unchanged (SHA-256 pinned to base) | `test_main_orders_query_is_unchanged` |
| Scopes both modes | `test_switch_on_requires_the_dispute_scope_and_still_refuses_write_and_excess` |
| Records, counts, coverage, ledger counts, no tracking number kept | `test_switch_on_builds_records_counts_and_coverage_without_any_tracking_number` |
| Unread / caps / failed read / kill switch | `test_a_dispute_that_cannot_be_read_...`, `test_too_many_...`, `test_a_failed_dispute_read_...`, `test_kill_switch_...` |
| Sync -> snapshot -> detect route -> correlation -> report (planted 8 findings; clean 0; switch off no row) | `test_planted_store_end_to_end...`, `test_clean_store...`, `test_switch_off_end_to_end...` |
| Detect route auth, 422s, duplicates | `test_route_needs_auth...`, `test_route_drops_an_exact_repeat...` |
| Route body limit from the model | `tests/test_body_limits.py` (worst-case row added for `disputes`) |
| orchestrator-go scan route -> snapshot -> chargeback route -> ledger | `services/orchestrator-go/cmd/orchestrator/store_disputes_scan_test.go` (fake detection-py) |

Not run: orchestrator-go against a live detection-py process (each side is tested against a fake of the other), and
anything against a real Shopify store (none in scope; the GraphQL field names are unverified).

## Runbook: switching off and rolling back (AEGIS round 1, NEW-7 / CB-T6)

Main's excess-scope check is deliberately unchanged: with either switch off, a token must hold exactly the order
scopes, as on main. Two operational consequences, both recorded as questions for Andre (Q-O7, Q-O8):

1. **Switching the check off while the merchant's token still holds the disputes scope disconnects the store.**
   Turning off `RR_STORE_DISPUTE_CHECKS_ENABLED` (or setting `"dispute_reads": false`) for a client whose token was
   granted `read_shopify_payments_disputes` (switch-on requires it) makes every sync of that client fail with
   `STORE_TOKEN_EXCESS_SCOPE` (no order scan, every check NOT_SYNCED) until the token is re-scoped. Order of steps to
   switch off: (a) have the merchant re-scope the app's token to the order scopes only (remove
   `read_shopify_payments_disputes`), (b) then turn the switch off. To stop dispute reads at once without waiting,
   use the store kill switch (`RR_STORE_KILL_SWITCH_FILE` / `RR_STORE_READS_DISABLED=1`), which stops all reads for
   every client, and re-scope before re-enabling. Tested: `test_lane_o_aegis_r1.py::
   test_p11_switch_off_with_the_dispute_scope_still_granted_is_refused_as_on_main`.
2. **Rolling the code back to main needs the connections file cleaned first.** Main's `Connection` refuses unknown
   keys: a connections entry with `"dispute_reads"` makes main's `load_connections` fail with `STORE_CONFIG_INVALID`,
   so every client in that file is NOT_CONNECTED. Before deploying main: remove "dispute_reads" from every entry of the
   connections file (and re-scope the tokens as in step 1, since main also refuses the disputes scope). Then deploy.

## Merge notes

- Q-O9 (open, integration): Lane J's `refund-anomalies-v1` emits SKU- and discount-code-level figures built from the
  same `totalRefundedSet` money. Correlation keys on the entity, so a Lane J SKU finding that includes a CB-2 order's
  refund is not marked "do not add" against this check's ORDER finding. CB-2 now carries no figure, so no dollar can
  be added twice through CB-2, but CB-1 / CB-3 figures on an order that Lane J also prices at SKU level are not marked.
  Not changed here (Lane J untouched); decide at merge whether correlation needs an order-to-SKU link.

- Lanes A, I, J, N edit the same spots: `zbm_schema.LeakCategory`, `api.py` route table and imports,
  `rr_report.py` (`_title`, title maps, `NO_PROJECTION_AGENTS`, the "What we looked at" lines),
  `store_connector/service.py` (`Snapshot`, `_registration`, `_build`, constructor, `status`),
  `store_connector/shopify_client.py` (`check_scopes`, `read_orders`), `shopify_models.py` (Lane N also defines
  `_ORDER_NODE_HEAD`; keep one), `config.Connection`, `tests/test_body_limits.py` (`worst_item`, `worst_body`'s
  `as_of` list), and in orchestrator-go `client/store.go` (`StoreSnapshot` fields, the coverage `TakenAt`),
  `client/client.go`, `RunFullScan`. All additive; keep both sides. `NO_PROJECTION_AGENTS` must become the union of
  Lane I's and this lane's. With several query forms (Lane N shipping fee, this lane's disputes), the orders query
  needs one builder that appends each switched-on selection, and the order node model needs one class with every
  switched-on field: two subclasses cannot both be the parsed type.
- `request_limits.py` gains a `date` rule (12 bytes, strict dates only). Additive.
- Open question Q-O1: `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` fails on the new leak
  category until Andre approves the test change (same as Q-A1 / Q-I1 / Q-N1). Not edited.
