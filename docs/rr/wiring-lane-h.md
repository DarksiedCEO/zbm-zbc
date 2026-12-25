# Revenue Recovery, Lane H: integration on fake data (wiring)

Branch `claude/rr-integration-3-20261208` (base `87e98a58`; first built on `claude/rr-integration-1-20261208` by
eng-integration-1, AEGIS fix rounds by eng-integration-3); independent testing is the tester's (eng-integration-2).
Fake data only: nothing here reads a real store, a credential or the network.

Merged, in order, unchanged except where noted below:

| Lane | Branch @ commit | What it brings |
|---|---|---|
| D | `claude/rr-sandbox-1-20261208` @ `bd19bc0` | seeded fake store generator + manifest (ground truth) |
| A | `claude/rr-leak-1-20261208` @ `ec2abca` | catalog read path (two switches, default OFF), `broken-store-flows-v1`, detect route, report, orchestrator-go catalog step |
| C | `claude/rr-recheck-1-20261208` @ `8d62776` | `POST /revenue-recovery/recheck` (fixed / not_fixed / recurred / inconclusive; dollars per evidence class) |
| B | `claude/rr-fix-1-20261208` @ `f183714` | dry-run fix plans, approval gate, applied record answering `recheck_fix` (merged after its tester reported no open findings) |
| C | `claude/rr-recheck-3-20261208` @ `7e4cfc5` | AEGIS fix: the ledger is the re-check's system of record (`rr_recheck_ledger`, read back before each re-check) |
| B | `claude/rr-fix-3-20261208` @ `06eeeaf` | AEGIS fix: ledger-backed fixer state (`rr_fix/state.py`), plan rebuilt from the held snapshot at approve / applied |
| A | `claude/rr-leak-16-20261209` @ `7d3687d` | AEGIS fix: one catalog gap list (`CATALOG_GAPS`), canonical ids, strict detect route |
| C | `claude/rr-recheck-3-20261208` @ `a813576` | final AEGIS fix: bindings from ledger order only, read-back after every write, losing results void (`rr_recheck_voided`) |
| B | `claude/rr-fix-3-20261208` @ `c5c08c0` | final AEGIS fix: ledger-order fold with inert events, read-back writer, `UNDO_WOULD_BREAK` |
| A | `claude/rr-leak-16-20261209` @ `4c9d75a` | final AEGIS fix: gap registry `CATALOG_GAP_SPECS` (each gap declares the checks it skips), `is_blank`, wrong-kind refusals |
| D | `claude/rr-sandbox-1-20261208` @ `a98b9ab` | final AEGIS fix: plan accepts only what the generator produces; zero-price leaks get evidence orders (bytes per seed changed at 8c9e661) |

Final-merge notes: `rr_recheck_catalog` is classified against `CATALOG_GAP_SPECS` and applies a per-entity gap only
to the checks it skips. Lane D's conflicts (generator validation, CLI) kept both sides; Lane D's strict manifest
model gained an optional `config.repairs` so a repaired store (Lane H `--repair`) validates and regenerates byte for
byte. The seed-matrix E2E derives every expectation from the manifest, so the changed generator bytes changed none.

Merge conflicts: `services/detection-py/src/zbm_schema/limits.py` (A's `HANDLE_PATTERN` and C's `DATE_PATTERN` /
`PLAIN_DECIMAL_PATTERN`): both kept, all three in `ASCII_SAFE_PATTERNS`; `services/detection-py/src/api.py` (C's
re-check route and B's fixer routes appended at the same place): both kept. `tests/test_body_limits.py` merged
cleanly; every side's tests kept.

## Integration 5 (`claude/rr-integration-5-20261209`, eng-integration-5, Dec 9 2026)

Built from `claude/rr-integration-4-20261209` @ `a1805e2` (lanes A, B, C, D, the Lane H seam work, harness-2), base
main `87e98a5`. Fake data only. Each branch merged with `git merge --no-ff`, every SHA checked with `git rev-parse`
first, the lane's tests run after each merge. No lane's money rules changed, no main test expectation edited, no
lane test edited.

| # | Lane | Branch @ SHA merged | Conflicts | Resolution | Lane tests after the merge |
|---|---|---|---|---|---|
| 1 | B kill tests | `claude/rr-fix-4-20261209` @ `23b8f31` | none (tests + doc only) | - | pass |
| 2 | C kill tests | `claude/rr-recheck-4-20261209` @ `ae30e12` | none (tests + doc only) | - | **11 fail** (cross-lane, below: X1); lane stopped there, nothing edited |
| 3 | J refund anomalies | `claude/rr-leak-15-20261208` @ `cf1d924` | `api.py`, `rr_report.py`, `store_connector/service.py`, `zbm_schema/__init__.py`, orchestrator-go `client.go`, `store.go`, `ledger_record.go`, `orchestrator.go` | both kept; `entityTypes` is the union; `rr_report.ENTITY_LABELS` gains `sku` / `discount_code` so Lane A's unknown-entity check accepts Lane J findings; `service._encode` takes each switch's own part (`extra`), so catalog and refund records hash together and Lane J's over-cap drop keeps the catalog | 1 fail (X2); lane stopped: **J kill tests `claude/rr-leak-25-20261209` @ `4475775` NOT merged** |
| 4 | L coupon leaks | `claude/rr-leak-11-20261208` @ `8191d59` | `api.py`, `rr_report.py`, `service.py`, `zbm_schema/__init__.py`, `test_body_limits.py` | both kept; `NO_PROJECTION_AGENTS` is the union; Lane L's "code `X` (from date)" heading only for `coupon-leaks-v1` findings, so Lane J's "discount code" heading for its own findings is unchanged; coupon records join the hashed part before Lane J's sizing; status keeps Lane L's `coupon_checks` key | pass (only X2's known test) |
| 5 | L kill tests | `claude/rr-leak-26-20261209` @ `721b14c` | none | - | pass (23) |
| 6 | M revenue anomalies | `claude/rr-leak-7-20261208` @ `e2c9230` | `api.py`, `rr_report.py`, `config.py`, `service.py`, `zbm_schema/__init__.py`, `test_body_limits.py` | both kept; the coupon and revenue request models each keep their own `as_of` validator text; Lane M's "store days from ..." heading only for `revenue-anomalies-v1`; `Connection` has `catalog_reads` and `store_timezone`; revenue status key only when on | 1 fail (X2); lane stopped (no further Lane M branch) |
| 7 | N shipping and fee | `claude/rr-leak-10-20261208` @ `e84fbb3` | `api.py`, `rr_report.py`, `config.py`, `service.py`, `shopify_client.py`, `shopify_models.py`, `zbm_schema/__init__.py`, `limits.py`, `_store_fakes.py`, `test_body_limits.py`, orchestrator-go `client.go`, `store.go`, `orchestrator.go` | both kept. **Orders query: only Lane N replaces it** (`ORDERS_QUERY_SHIPPING_FEE`, switch off by default); Lane A adds separate catalog queries; J, L, M, I read the orders already fetched (`OrderNodeShipFee` subclasses `OrderNode`). No Q-R6-style conflict. `_registration` keeps Lane A's `catalog_reads` plus Lane N's optional rules; `DATE_PATTERN` (C and N, same value) kept once | pass (469) |
| 8 | I failed payments | `claude/rr-leak-13-20261208` @ `09284a8` (the same commit is the tip of `claude/rr-leak-29-20261209` and `claude/rr-mutation-2-i-20261209`) | `api.py`, `rr_report.py`, `service.py`, `zbm_schema/__init__.py`, `test_body_limits.py`, orchestrator-go `client.go`, `store.go`, `orchestrator.go` | both kept; Lane I's `_unique_rows` kept; payment records join the hashed part; payment status key only when on | 7 fail: 5 reproduce on Lane I's own head (X3), 2 are X2; lane stopped |

With every switch off, `_build` encodes `{client_id, orders, coverage}` exactly as main does (each lane's part is
added to the hashed object only when its switch is on). Lane N's `test_lane_n_switch_off.py` passes on this tree.

Full detection-py suite on this tree: 3996 passed, 22 failed, 2 xfailed. All 22 are listed:

- **Q-A1** (expected, not fixed): `test_dollar_range.py::test_class_names_are_the_detectors_own`.
- **X1** (11, Lane C kill tests vs Lane B's test fake): `tests/_store_fakes.MemoryLedger` gained `read_events` with a
  default `department="rr_fix"` (Lane B, `06eeeaf`). The kill tests build `RecheckService(ledger=MemoryLedger())`,
  written against Lane C's own fake that cannot read; here the re-check reads back `rr_fix`-department entries and
  answers 503 `LEDGER_STATE_UNREADABLE`. Lane C's other tests already pass `department=rr_recheck.DEPARTMENT` (added at
  the Lane B merge, `3280bd6`). A one-argument fixture change in the kill-test file would clear it; not made here.
- **X2** (4, status shape with every switch off): Lane A's `status()` always returns `catalog_reads` (open item 10,
  Q-H5) and Lane L's always returns `coupon_checks`; Lanes J, M and I each test that switch-off status keys equal
  main's (`test_refund_anomalies::test_aegis_status_has_no_refund_key_when_the_switch_is_off`,
  `test_lane_m_gremlin_r1::test_status_keys_equal_mains_with_the_switch_off_and_name_the_switch_when_on`,
  `test_failed_payments_aegis_r1::test_status_omits_payment_checks_when_the_switch_is_off`,
  `test_failed_payments_aegis_r1::test_status_route_with_the_switch_off_equals_main`). Lanes A and L break the
  "switch off = main" rule for `/stores/{client}/status`; snapshots themselves are unaffected.
- **X3** (5, Lane I's own branch): `test_failed_payments.py` (4: `same_items_paid_at`, `switch_off_keeps_...`,
  `switch_on_adds_...`, `planted_store_end_to_end_...`) and `test_body_limits.py[/agents/failed-payments/detect]` fail
  identically on `09284a8` alone: round-0 tests not updated after AEGIS rounds 1-2 (status key, new record fields,
  r2 figures).
- **X4** (1, main test): `test_request_limits.py::test_limits_are_the_documented_values` expects `MAX_BODY_BYTES` 35
  MiB; Lane J's refund route computes 37 MiB, which is the largest. Reproduces on `cf1d924` alone.

Cross-lane findings (not changed; money rules are the lanes'):

- **One discount code, two entity ids.** Lane J (`refund_anomalies.entity_id_for`: the text as written, else
  `sha256-<40>`) and Lane L (`coupon_leaks.entity_id_for`: the folded key upper-cased, else `code-sha256-<24>`) name
  the same code differently (`spring50` vs `SPRING50`). `find_overlapping_entities` keys on (client, entity_type,
  entity_id), so a code with a Lane J refund figure and a Lane L surge figure is NOT disclosed as an overlap.
- **One order, several figures.** Lanes I (failed payments), N (shipping fee), J (per-order refund rules) and main's
  discount-misuse all use `entity_type=order` and the store's order id, so figures on one order are disclosed by the
  overlap check but not capped across agents (Lane N's open item: per-order cap vs disclosure, Andre's ruling).
- **Orders query:** no conflict (row 7).

## Integration 7 (`claude/rr-integration-7-20261211`, eng-integration-7, Dec 11 2026)

Built from integration-6 @ `67071eb` (integration-5 plus Andre-approved main-test edits: `test_dollar_range` classes
for the six e-commerce detectors (`94168ed`), the Lane C kill-test department fix, RQ-3 body limit 37 MiB). Merge rule
(Andre, Dec 10): a lane is merged only when AEGIS clean (no open Critical/High within the round cap, a red-team pass
with no unfixed deterministic break, gitleaks clean, lane CI green). Fake data only; `git merge --no-ff`; SHA checked
with `git rev-parse` first. No money rule, figure, main test expectation or lane test expectation changed.

| # | Lane | Branch @ SHA merged | AEGIS clean | Conflicts | Resolution | Tests after the merge |
|---|---|---|---|---|---|---|
| 1 | I failed payments r2 (cancelled-but-PAID, p14 wording, customer matching) | `claude/rr-leak-41-20261211` @ `890a2b1` (descends from `09284a8`, merged at integration-5 row 8) | yes, 11:00 PT Dec 11 (red-team r2: no open Critical/High) | `rr_report.py`, `store_connector/service.py`, `shopify_client.py`, `shopify_models.py` | both kept. **Orders query: two independent switches** (Lane N shipping fee, Lane I customer id); both on -> new `ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER` (= Lane N's query + `customer { id }`, nothing else); a refused customer form falls back to the query without the customer field, i.e. `ORDERS_QUERY_SHIPPING_FEE` when Lane N is on (Lane N's fields never dropped because of Lane I's). `service.py`: integration-6's catalog/refund/coupon/revenue/shipping-fee reads moved into Lane I's `_read()`, so `sync` keeps Lane I's re-raise with no `__context__`; completion-record keys in the same order as before. Lane I's module-level `_parse()` moved below `ShopifySession` (the auto-merge had nested Lane A's catalog methods inside it: 21 `test_store_catalog` and 5 `test_broken_store_flows` tests failed until moved). `failed-payments-v1` already in RR-P3 CLASSES (`94168ed`): nothing added. New test `tests/test_integration7_shipfee_customer.py` (four switch combinations, composed fallback, customer switch without payment checks) | targeted 987: 983 pass, 4 fail (X2); remote full suite run 48852646906: 4 fail (X2), harness and gitleaks pass |
| 2 | C re-check r7 (random-id void markers; `run()` the sole marking point) | `claude/rr-recheck-7-20261211` @ `a69f86b` (descends from `ae30e12`, integration-5 row 2) | yes (red-team confirmation, no open Critical/High) | `rr_recheck.py` (`run`); `test_lane_c_mutation_kills.py` auto-merged | `run(req, held=None)` keeps integration-6's Lane H binding and Lane C's void-marker docstring; `held` threaded into Lane C's new `_run_read` (the auto-merge left it unbound). `rr_recheck_ledger.py` is exactly `a69f86b`'s (`_VOID_ID` accepts the random-id shape; older plain-marker readers 503 on random markers). Kill-test fixture: Lane C's `MemoryLedger` subclass (department default `rr_recheck.DEPARTMENT`) also accepts the `department=` integration-6's call sites pass (94168ed); no assertion changed | targeted 325 pass (re-check, Lane C, Lane H, e2e, body limits) |
| 3 | Per-service credentials r2 (ADR 0055 signed requests) | `claude/rr-creds-2-20261211` @ `0f37b85` (from main `87e98a5`) | yes (red-team confirmation, no open Critical/High) | `api.py` (imports); orchestrator-go `client.go`, `store.go`, `orchestrator.go`, `main.go` auto-merged | both imports kept; every detection call on this branch goes through `DetectionClient.authorize` (ledger and stripe-gateway bearers are outside ADR 0055). Switches `DETECTION_SERVICE_IDENTITY` / `ORCHESTRATOR_SERVICE_IDENTITY` default off. **Not changed, Q-I7-1:** `svc_identity.ROUTE_ALLOWLIST["orchestrator"]` lacks POST `/agents/{broken-store-flows,failed-payments,refund-anomalies,shipping-fee-leaks}/detect`, which this branch's orchestrator calls: signed mode would 403 them (allowlist is red-teamed policy; for the creds lane / AEGIS) | targeted 152 pass (svc_identity, replay, request limits); remote run 48859454584: orchestrator-go pass, detection-py 4 fail (X2) |
| 4 | Per-service credentials r3 hardening (kill M030, finite clock, Go signer key in a closure) | `claude/rr-creds-3-20261211` @ `526459d` (on `0f37b85`, row 3) | yes (red team r3: no open Critical/High, no break replays; mutation 0.925; lane CI 48858149906 green) | none | the five files (`svc_identity.py`, `test_svc_identity_replay.py`, Go `svcid.go` / `svcid_test.go`, ADR 0055) are identical to `526459d`; `ROUTE_ALLOWLIST` unchanged (Q-I7-1 stays open) | targeted 175 pass (svc_identity, replay, request limits); remote run 48862951275 (HEAD `17e3c7b`): orchestrator-go pass, detection-py 4 fail (X2) |
| 5 | A broken store flows r5 (9bef653: `catalog_reads` status key only with the switch on; report refuses a wrong-kind catalog counts container; r5: strict `covered`/`why` types, duplicate JSON keys refused at the CLI, per-part truncation and reasons pinned) | `claude/rr-leak-43-20261211` @ `f73132b` (remote ref checked; from `4c9d75a`) | yes (red team round 5: no open Critical/High; lane-caused breaks fixed; info items same as main or pre-existing) | `rr_report.py` (imports, coverage table, CLI), `store_connector/service.py` (`status`) | `rr_report`: both imports; every lane's agent titles kept in order, read through Lane A's strict `_coverage_agents`; CLI keeps Lane H's `--rechecks`, scan file gets Lane A's duplicate-key refusal. `status`: integration-6's shape (all lanes' switch keys, `configured`, `held_snapshot_id`) with Lane A's rule, `catalog_reads` only when the catalog switch is on; `coupon_checks` (Lane L) unchanged | targeted 1368: 1360 pass, 8 fail (below); remote run 48898093218 (CI commit `e46f26a` = `edc6e77` + CI files): orchestrator-go pass, detection-py 8 fail (below) |
| 6 | Shared orders-query composer (Andre, Dec 9 17:40: one composed Shopify orders query for all lanes) | `claude/rr-orders-query-2-20261211` @ `605212b` (remote ref checked; from integration-7 `37c45bc`) | yes (red team on `d2c7f71`: no Critical/High; its 2 review items fixed in `605212b`, red team plants killed, src AST-identical to `d2c7f71`) | none (auto-merged `store_connector/service.py`) | `orders_query.py` owns the orders query; Lane N (`shipping_fee`, hard) and Lane I (`customer_id`, soft, payment checks AND customer matching) are composer groups gated by their own switches. Checked after the merge: `ORDERS_QUERY`, `ORDERS_QUERY_SHIPPING_FEE`, `ORDERS_QUERY_WITH_CUSTOMER`, `ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER` byte-identical to `fb5dd91`; `compose()` with no group = main's text; rt-gremlin `_parse(..., dumped=True)` path and Lane I's drop-after-read untouched. Lane J (`refunds`) is declared but not wired (Q-I7-2: re-merge J on this). **Needs a red-team check of the combined read** | remote run 48937871644 (CI commit `d327e31` = `1f4f1cd` + CI files): 4841 pass, 8 fail = exactly row 5's 8 (Lane L `coupon_checks`), 2 xfail, 1 skip; harness and gitleaks pass |
| 7 | B ledger client r8 (HttpLedger overall deadline; fixer routes answer every FixError/StoreError through one mapping) | `claude/rr-fix-6-20261211` @ `f7b1100` (remote ref checked) | yes (src byte-identical to `442ff3e`, red-teamed round 7; ledger.py remote mutation 1.0, 126/126, run 48937118271; red-team repros bx1, sx1, s1_storm show no marker on fresh exports) | none (`api.py`, `wiring-lane-b.md` auto-merged) | merge `f97fcf0`; Lane B's hunks in `api.py` and its doc applied verbatim; every other Lane B file byte-identical to `f7b1100`. HttpLedger deadline NOT changed: `ledger_from_env` passes none, so production = 2 x timeout = 10 s (3 s deferred until a measured p99) | remote run 48940399916 (GO=1, HEAD `f97fcf0`): 5035 pass, 8 fail = exactly row 5's 8 (Lane L `coupon_checks`), 2 xfail, 1 skip; `test_dollar_range` passed; orchestrator-go, harness, gitleaks pass |
| 8 | Sweepfix r4 (coverage means ran: `agents_run` required, Q-SF1-1; compliance deadline; rr_recheck single-flight ledger read) | `claude/rr-sweepfix-1-20261211` @ `b863fb3` (remote ref checked; from integration-7 `37c45bc`) | B1 (waiter 503 blackout during a slow leader read) accepted as mitigated by row 7's bounded deadline; **joint B + sweepfix blackout red team pending** | `rr_report.py` (`_build_scan_report` coverage list), `store_connector/service.py` (`StoreService.__init__` checks) | `rr_report`: Lane A's strict `_coverage_agents(cov)` validates first, then sweepfix's `_ran_or_not(..., ran)` per check (`ran = _agents_run(scan)`). `service.py`: both kept, `_strict_bools(...)` then the `sync_deadline_s` 1..900 check. `rr_recheck.py` identical to `b863fb3` and imports only `store_connector.ledger` (row 7's file, identical to `f7b1100`); api.py builds RECHECK with `ledger_from_env`: one ledger client. Follow-up `2aa42a6`: Lane A's `test_bsf_aegis_round5.py` / `test_bsf_gremlin_round3.py` `_scan` builders send `agents_run` (input fixture only, sweepfix's own line; no assertion changed) | merge `e9f8f31`: run 48940917715: 5191 pass, 38 fail = row 5's 8 + 30 caused by the merge (scan fixtures without `agents_run`). After `2aa42a6`: run 48942362628 (GO=1): 5221 pass, 8 fail = row 5's 8, 2 xfail, 1 skip; `test_dollar_range` passed; orchestrator-go, harness, gitleaks pass |
| 9 | L coupon leaks claim book (C8 by construction: coupon figures capped by the evidence ledger; switch-off status and report rows main's) | `claude/rr-leak-45-20261211` @ `e29e7ca` (remote ref checked; from `721b14c`, row 5 of integration-5) | yes (coordinator: claim-book money rule CLEAN: red-team oracle 0 over-claims in 15,000 seeds with a catching control, races held (threads, 2,000 seeds, 3 processes), fail-closed on every corrupt-ledger shape, parity byte-identical to main; the one open High (no per-call ledger deadline) closed by this merge's ledger.py choice) | `ledger.py`, `api.py`, `rr_report.py`, `store_connector/service.py` | merge `71c3276`. `ledger.py`: integration-7's `01e00de` in full (Lane B r8 10 s per-call deadline and watchdog); Lane L's `6e3e928` is older and already in history (`06eeeaf`); `read_events(after_seq, limit)`, `LedgerConflict`, `LedgerUnreadable`, `department=` and `ledger_from_env(env, department)` have the same signatures. `api.py`: both kept (imports, claim-book route); `_run_agent` re-raises `coupon_claims.ClaimsUnavailable` ahead of Lane M's catch-all so Lane L's route answers its coded 503 at the first refusal (Lane L `test_the_route_with_no_ledger_configured...` failed without it; Lane M's `agent_internal_error` test still passes). `rr_report.py`: Lane L's `_entity_fields` (C4) for every non-order entity (discount code, SKU, product/variant/link, store days `platform`), so order rows have main's keys and Lanes J/A/M Markdown still read `entity_type`/`period_label`. `service.py`: integration-7's status with `coupon_checks` only when on. Red-team drip repro `bo_drip.py` (sha256 613214e2...) on a `git archive` export of `71c3276`: 3 callers and 1 caller `COUPON_LEDGER_UNREADABLE` at 10.0 s, no `BO-DRIP-OVERRUN`; route-level scratch check: 503 at 10.0 s | targeted 552 (Lane L, coupon, report, ledger r8, J/M e2e, BSF, refund, revenue) pass after the `_run_agent` fix; remote run 48956699195 (GO=1, CI commit `20307e4` = `71c3276` + CI files): 5387 pass, **0 fail**, 1 xfail, 1 skip: row 5's 8 `coupon_checks` (X2) failures gone, `test_dollar_range` passed; orchestrator-go, harness, gitleaks pass |

Full detection-py suite after row 1 (run 48852646906, HEAD `aca36da`), after rows 2-3 (run 48859454584, HEAD
`0f9d760`) and after row 4 (run 48862951275, HEAD `17e3c7b`), the last two with orchestrator-go: pass: shards 0, 1, 4,
6, 7 green; shards 2, 3, 5 fail with the 4 tests below and nothing else. **After row 5** (run 48898093218, HEAD
`edc6e77`, orchestrator-go pass): the same 4 tests plus Lane A's own 4 `test_bsf_gremlin_round3.py::test_x2_*` status
tests fail, and nothing else. Lane A cleared the `catalog_reads` half of X2; all 8 now fail only on Lane L's always-on
`coupon_checks` key (checked: with that one key made conditional in a throwaway local edit, reverted byte for byte,
the four files pass 121/121). Pending-lane fix: Lane L `c82f4da`. All 4 are **X2** (integration-5, above): Lanes A and L always return
`catalog_reads` / `coupon_checks` in `/stores/{client}/status`, so the "switch-off status equals main" tests of
Lanes J, M and I fail. They fail identically on integration-6 `67071eb` before these merges. Not caused by the merges;
**pending-lane fix**: Lane A `9bef653` and Lane L `c82f4da` (under red team; coordinator, Dec 11) drop the always-on
status keys.

- `test_refund_anomalies.py::test_aegis_status_has_no_refund_key_when_the_switch_is_off`
- `test_lane_m_gremlin_r1.py::test_status_keys_equal_mains_with_the_switch_off_and_name_the_switch_when_on`
- `test_failed_payments_aegis_r1.py::test_status_omits_payment_checks_when_the_switch_is_off`
- `test_failed_payments_aegis_r1.py::test_status_route_with_the_switch_off_equals_main`

Gone since integration-5: Q-A1 / `test_dollar_range` (approved edit on integration-6), X1 (fixed on integration-6), X3
(Lane I's round-0 tests re-pinned on its own branch), X4 (37 MiB, approved, integration-6).

Still open from Lane I (non-blocking, for Andre): Q-I9 a-d (malformed customer node fails the whole read; exact-"1"
switch rule; docs check that `Order.customer.id` may need `read_customers` / protected-customer-data access; A3);
red-team r2 info items b3 (a refused customer request is charged to the cost budget and may truncate the read,
disclosed) and g3 (a detect request can forge the `customer_compared` wording; no figure or class change; service
token required). Unverified, needs a docs check: the composed query's field placement is Lane N's and Lane I's own,
both already unverified.

Wiring (Lane I, switch on): `POST /stores/sync` -> `StoreService.sync` -> `_read` -> `ShopifySession.read_orders`
(`with_customer`, plus `shipping_fee` per Lane N) -> `store_connector.payments.translate_payments(customers=True)`
(id compared in this frame, then dropped) -> snapshot `payments` + coverage `customer_data` -> ledger
`rr_store_read_completed` (department `rr_store`, no id) -> orchestrator-go scan -> `POST /agents/failed-payments/detect`
-> `agents.failed_payments` -> `rr_report` (customer-matching lines) -> next department: Delivery (not wired).

## What Lane H added

1. **Broken-store-flow re-detection** (`src/rr_recheck.py`): `RecheckSnapshot.catalog` (optional
   `zbm_schema.catalog.StoreCatalog`, exactly what `/stores/snapshot` returns under `catalog`) and the
   `REDETECTORS["broken-store-flows-v1"]` entry. It re-runs Lane A's detector on the later catalog:
   - present: the detector gives the same finding id with the same check -> evidence
     `catalog:<snapshot_id>:<entity_id>`, seen at the snapshot's `taken_at` (so `recurred` works as for carts);
   - absent AND the catalog was read whole (products, collections and menus complete; the product's variants complete
     for BSF-3, every variant read for BSF-4 when the variant is gone) -> `fixed` (`leak_absent_catalog_read_whole`);
   - absent but a part was cut short -> `inconclusive` `catalog_incomplete`; no catalog -> `inconclusive`
     `no_catalog_in_snapshot`; same object now failing another check -> `inconclusive` `entity_has_another_leak`;
   - absent but the detector did not evaluate an entity the finding depends on, for ANY reason -> `inconclusive`
     with that reason (AEGIS fix rounds 1-2; `src/rr_recheck_catalog.py`). Built on Lane A's one gap list
     (`zbm_schema.catalog.CATALOG_GAPS`): every counter is classified there as a whole-part gap (a list or menu not
     read to its end, a dropped menu item: `catalog_incomplete`) or a per-entity gap, named per entity from the
     catalog: `menu_items_unresolved` -> `menu_link_not_evaluated` (a PRODUCT/COLLECTION link with no resolvable
     target or one of the other kind), `collection_links_without_count` -> `collection_count_unknown` (a linked
     collection whose productsCount is null or 0 AT_LEAST: BSF-2 cannot say it is empty), `products_variants_over_cap`
     -> `catalog_incomplete`, `products_without_variants` -> `product_variants_missing`. A gap on the finding's own
     entity (BSF-1, BSF-2, BSF-3), an unresolved PRODUCT link for a BSF-3 finding on an UNLISTED product no resolved
     link reaches, or a product gap for a BSF-4 variant that is gone, makes the re-check inconclusive. A new
     `CATALOG_GAPS` counter stops `rr_recheck_catalog` from importing until it is classified (fail closed).
     A skipped entity is never read as a repaired one.
     Unverified (needs a docs check): whether Shopify really returns `resourceId` null for a menu link after
     `productDelete`; the re-check treats it as unseen either way.
   `LeakCategory.BROKEN_STORE_FLOW` already came with Lane A. Pricing: RR-P3 has no class for broken store flows
   (Q-A1), so ESTIMATED gives no figure: with `pricing` given, a class RR-P3 does not price is answered with
   status, MODELED and an ESTIMATED entry with no figure and reason `class_not_priced_by_rr_p3:<class>` (the
   pricing input is still checked); MODELED (RR-P2) works for any fix when `revenue` is given.
   A snapshot with a catalog must carry its `client_id` (as `/stores/snapshot` gives it) and it must be the
   request's client, else 422 (tester finding LH-T1).
   **The catalog is bound to what the store connector read** (AEGIS fix round 1, item 1; `rr_recheck.bind_to_held`).
   A label is not a binding: a NEW re-check whose snapshot carries a catalog runs only when the snapshot is the one
   the store connector holds for the request's client (`StoreService.snapshot`, read through `api._HeldSnapshots`,
   the same accessor Lane B's fixer uses) and its content matches: same snapshot id and client, same `taken_at`
   instant, same catalog and orders (content hashes). Otherwise, before any ledger write: 409 `SNAPSHOT_NOT_HELD`
   (no held snapshot - NOT_CONNECTED, NOT_SYNCED, SNAPSHOT_STALE, named in the message - or another snapshot id),
   422 `SNAPSHOT_CONTENT_MISMATCH` (same id, other content), 503 `SNAPSHOT_SOURCE_UNCONFIGURED` (no store connector
   wired, or one with no connections file configured: `StoreService.from_env({})`). The store's own refusals keep
   their closed codes, never `SNAPSHOT_NOT_HELD`: 503 `COMPLIANCE_UNAVAILABLE`, 409 `COMPLIANCE_NOT_ACTIVATED`, 503
   `STORE_READS_DISABLED`, 503 `STORE_CONFIG_INVALID`. Outbound: reading the held snapshot makes Compliance's
   activation check (ADR 0024, one GET; its client retries a transport error once), so a catalog re-check's result
   records `external_calls` 1 (0 for an orders-only one). Just before and just after the ledger write the re-check
   confirms the snapshot is still the one held (`StoreService.held_snapshot_id`: memory and the connections file
   only, no outbound call; ids are content hashes): replaced before the write -> 409 `SNAPSHOT_NOT_HELD`, nothing
   recorded; replaced during the write -> 409 `SNAPSHOT_CHANGED_DURING_RECHECK`. In that last case the ledger keeps
   the result (immutable; it is true of the snapshot it names, now superseded by a newer read); Lane C's ledger format
   has no event to void it (open item 11). The request schema is unchanged. A replay of an already recorded request
   (same request hash, so the same snapshot content) is answered as recorded. Limits: only the connector's CURRENT held snapshot can be
   re-checked (a newer sync, a stale or a deregistered snapshot means: sync and re-check on the new one); an
   orders-only snapshot (the cart re-detector) is still caller-supplied, not bound (open, see below).
   Body limit of the re-check route: 21 -> 25 MiB (computed from the model; the catalog is up to 500 products).
2. **Re-check results in the client report** (`src/rr_report.py`, `devtools/rr_report.py --rechecks FILE`):
   `build_report(scan, rechecks=None)`; with re-checks, a `rechecks` list and a "Re-checks after fixes" section: status
   in words, reason, snapshot, fix (operator ref, time), one row per evidence class (OBSERVED, ESTIMATED, MODELED,
   UNKNOWN), figure or "no figure" with the reason. Never summed. A result is checked against an allowlist of the
   exact keys a re-check writes, at every depth (`rr_report.RECHECK_RESULT_KEYS`): any other key (a total under any
   name or case, at any depth) is refused, as is a result of another client or of a fix that is not a dry-run applied
   by a person. Without `rechecks` the report is byte-for-byte what it was.
3. **Repairs in the generator** (`sandbox_store/generator.py`, `generate --repair L00n`): the same seeded store after
   a person undid that planted leak the way a merchant would (restock, restore the historic price, remove the dead
   menu link, publish the product or collection, turn off `requiresSellingPlan`). Nothing else changes: no randomness
   is drawn for it, ids stay put; the manifest records `config.repairs` (absent when there are none, so a store
   without repairs keeps its exact bytes).
4. **Grader** (`sandbox_store/grade.py`, `devtools/sandbox_store.py grade --store DIR --findings FILE`): findings vs.
   manifest, exact or not (exit 0 / 1 / 2). Every detectable unrepaired leak must be reported as the one finding the
   mapping names; repaired leaks must not; no control may be named; no finding may be unmatched.
5. **The end-to-end test** `services/detection-py/tests/test_rr_integration_e2e.py` (below) and its test-only fake
   Shopify view of a generated store, `tests/_sandbox_admin.py`.

## Expected misses (the detector, as built, cannot see these; the grader lists them with the reason)

| Planted subtype | Why `broken-store-flows-v1` cannot report it |
|---|---|
| `menu_item_to_unpublished_collection` | no collection publication state in the catalog read (Collection has no `onlineStoreUrl`; needs `read_publications`, Lane A Q-A2); BSF-2 sees only an EMPTY linked collection |
| `collection_lists_unpublished_product` | the catalog read keeps no collection membership; BSF-3/4 look only at products a link can open |
| `requires_selling_plan_without_plan` | `requiresSellingPlan` / `sellingPlanGroupsCount` are not requested; the variant is in stock and priced. Unverified: whether Shopify reports `availableForSale` false for it (needs a docs check) |

With the default generator (seed 4242): 9 planted leaks, 6 found exactly (L001-L006), 3 expected misses (L007-L009),
8 controls, none flagged, no other finding.

## The full path, entrypoint by entrypoint

```
1. CLI devtools/sandbox_store.py generate --seed N --out DIR [--repair L00n ...]       (Lane D + H)
     -> sandbox_store.generator.generate -> _apply_repairs -> canonical files
     storage: DIR/store.json, history.json, orders.json, manifest.json (local disk)

2. Store read (fake Shopify in tests; the real sandbox needs the founder-approved apply step, NOT BUILT)
   POST /stores/sync {client_id}                         detection-py api.py store_sync (bearer token)
     -> store_connector.service.StoreService.sync -> ShopifySession (orders; catalog only when
        RR_STORE_CATALOG_READS_ENABLED=1 AND connection.catalog_reads) -> translate + translate_catalog
     -> ledger rr_store_read_requested / rr_store_read_completed (department rr_store)
     storage: snapshot in process memory; events on ledger-rust
   POST /stores/snapshot {client_id} -> {snapshot_id, orders, coverage{taken_at,...}, catalog?}

3. Scan
   orchestrator-go POST /revenue-recovery/scan?client_id=X -> Orchestrator.RunFullScan
     -> POST /stores/snapshot -> GET /ledger/verify -> 8 agent routes
     -> IF snapshot.catalog: POST /agents/broken-store-flows/detect {client_id, catalog}
        -> agents.broken_store_flows.detect (BSF-1..4, evidence UNKNOWN)
     -> POST /correlation/overlaps -> ledger: rr_scan_started, one event per finding, rr_scan_completed
     storage: ledger-rust (via orchestrator-go)

4. Grade (fake data only)
   CLI devtools/sandbox_store.py grade --store DIR --findings SCAN.json -> sandbox_store.grade.grade

5. Fix (dry run; ZBM never writes to a store, ADR 0020)                                   (Lane B)
   POST /revenue-recovery/fix-plans {client_id, finding_id}            -> decision plan (state draft)
   POST /revenue-recovery/fix-plans {..., choices: {s1: <option>}}     -> change plan (state ready)
     -> rr_fix.service.FixPlanService -> api._HeldSnapshots -> STORE.snapshot (held snapshot; Compliance GET)
        -> agents.broken_store_flows.detect (the finding must still be produced) -> rr_fix.plan
   POST /revenue-recovery/fix-plans/approve  (X-Andre-Approval-Token; secret from RR_FIX_APPROVAL_TOKEN_FILE)
   a person makes the plan's changes in the store's admin
   POST /revenue-recovery/fix-plans/applied  (approval token)          -> recheck_fix (Lane C FixRecord shape)
     storage: ledger-rust (department rr_fix: created / approved / applied_by_human), the system of record;
              process memory caches it (rr_fix/state.py)
   Findings with no automatable option (zero price, dead link to a deleted product, restock): a person decides and
   records the hand-applied fix in the same FixRecord shape (tests: human_applied_fix).

6. Later store read: as 2, at a later time (the store as the person left it)

7. Re-check
   POST /revenue-recovery/recheck {client_id, finding, fix, snapshot{snapshot_id, taken_at, client_id, orders,
                                  catalog}}
     -> rr_recheck.RecheckService.run (idempotent on finding/fix/snapshot; in-flight lock; caps)
     -> rr_recheck.bind_to_held -> api._HeldSnapshots -> STORE.snapshot (held snapshot; one Compliance GET)
     -> rr_recheck.evaluate -> REDETECTORS["broken-store-flows-v1"] -> agents.broken_store_flows.detect
     -> dollar_range (ESTIMATED) / recovery_reconciler (MODELED) when their inputs are given
     -> held_id checked, ledger rr_recheck_recorded (department rr_recheck) BEFORE the result is stored, held_id
        checked again
     storage: ledger-rust, the system of record (read back before each re-check: results, guards and history
              survive a restart); process memory is a cache

8. Report
   CLI devtools/rr_report.py SCAN.json --md OUT.md [--json OUT.json] [--rechecks RECHECKS.json]
     -> rr_report.build_report(scan, rechecks) -> render_markdown
     storage: the files written

9. Next department: Delivery / client portal receives the Markdown + dict report (not wired: no delivery call exists
   on this build). The fix itself is the merchant's, in the Shopify admin.
```

## The end-to-end test (`tests/test_rr_integration_e2e.py`)

Real entrypoints: the Lane D CLI (subprocess, `generate` and `generate --repair`), `POST /stores/sync` and
`/stores/snapshot` (real store connector over a fake Shopify transport serving the generated store), the detect
routes in RunFullScan's order, the grader CLI, `POST /revenue-recovery/recheck`, the report CLI (subprocess). Fakes:
Shopify transport, in-memory ledgers, Compliance ALLOW.

- scan of the generated store == manifest (6 found, 3 expected misses with reasons, no control, nothing else);
  the grader fails when a leak is dropped or a control is flagged;
- through Lane B's routes (plan -> choice -> approve -> a person applies the plan to the store, simulated by
  `tests/_sandbox_admin.apply_by_hand`, which refuses a change whose current value the store does not show ->
  applied -> `recheck_fix`): `set_status_active` (draft-product link), `allow_backorder` (both sold-out subtypes),
  `unpublish_product` -> `fixed`, and the report names the plan as the fix; recorded applied but store unchanged ->
  `not_fixed`; fixed then set back -> `recurred`; zero-price and deleted-product findings offer no automatable
  option;
- fixed (person's decision): the zero-price finding, human-applied fix record, later store regenerated with `--repair L003` -> `fixed`,
  ledger event, the later scan grades exact on the repaired manifest, the report CLI shows the re-check per class;
- not fixed: later store unchanged -> `not_fixed` with catalog evidence; report says so;
- recurred: fixed on a repaired snapshot, then the planted store again later -> `recurred`, naming the fixed snapshot;
- each of the six detectable leaks: `fixed` after its repair, `not_fixed` without;
- repairing an expected-miss leak changes no finding;
- fail closed: no catalog -> `inconclusive no_catalog_in_snapshot`; menus cut short -> `inconclusive
  catalog_incomplete`.

## Seams still open

1. **Lane B's unverified operations** (`productUpdate`, `productVariantsBulkUpdate`, and that `availableForSale`
   turns true after DENY -> CONTINUE) stay unverified: the test's `apply_by_hand` assumes the generator's rule
   (untracked, in stock or CONTINUE = available), not Shopify's documented behaviour.
2. **orchestrator-go has no fix or re-check step.** A scheduled re-check needs the applied records Lane B keeps
   (on the ledger since its AEGIS fix, but with no route to list them); adding the step would need a route to list
   applied fixes. Not small, so not done: the routes are called directly (operator), in this order.
3. **orchestrator-go is not run against the real detection-py in one process.** Its catalog step is tested with a
   fake detection-py (`store_catalog_scan_test.go`); the Python test drives the same routes in the same order.
4. **Expected misses** (table above): closing them needs the catalog read to request more (publications, selling-plan
   fields, collection membership) than the ADR 0020 amendment accepted on Dec 25 2026 allows: a founder decision of its
   own.
5. **Q-A1**: `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` fails on this branch (a new
   LeakCategory without an RR-P3 class); needs the founder's named approval to change.
6. **Delivery**: nothing sends the report anywhere.
7. **The sandbox apply step** (Lane D plan -> `ra4p-patbtc-gs.myshopify.com`) is not built and needs approval; the
   grader is ready for a real sandbox read once it exists.
8. **The re-check trusts the finding it is given.** The route checks the finding's id derivation and tenant, not that
   the finding is on the ledger. For a broken-store-flow finding whose object is gone from a whole catalog the answer
   is `fixed` (removing a dead link IS a fix), so a fabricated finding about an object that never existed would also
   read `fixed`. The caller is service-authenticated; checking the finding against the scan's ledger events is a
   follow-up (Lane C's design, unchanged here).
9. **Orders-only snapshots are not bound to the store connector.** The catalog binding (item 1 above) covers every
   snapshot that carries a catalog. A cart re-check (`abandoned-cart-coverage-v1`) still takes the orders the caller
   sends, as Lane C's contract does; binding it would refuse every orders-only snapshot that is not the connector's
   current one (a contract change for Lane C).
10. **`StoreService.status()` still shows `catalog_reads: false` with both switches off** (AEGIS A16): an existing
   test expects the key in that state; founder question Q-H5 in /home/claude/briefs/recheck-questions.md.
11. **A result recorded while a newer read lands stays on the ledger.** The re-check answers 409
   `SNAPSHOT_CHANGED_DURING_RECHECK`, but cannot void the recorded event, and a replay of that request answers the
   recorded result. Lane C's void (a813576, `rr_recheck_voided`) does not fit without a format change: a void there
   is DERIVED by every reader from rr_recheck ledger order (a fix or snapshot id first recorded with other content),
   and its marker is accepted only for a record derived void for that binding (`Index.add_void_marker`, else
   `LedgerStateError` for every reader). A held snapshot replaced by a newer store read is not visible in rr_recheck
   ledger order (the read is in department rr_store), so a marker for it would stop every reader. A supersession
   only moves a leak-present result. Closing it needs a Lane C format change (a new void binding with its own
   derivation rule): not done here.

## AEGIS probe notes

- rt-inquisitor `q_restart` (round 2, on ccddf6b) printed `CLAIM_FALSIFIED wiring-lane-h.md:132` because this map
  then said re-check results were lost on restart. The claim is now the opposite (step 7: the ledger is the system of
  record, results survive a restart), so the probe's expected outcome is flipped: a replay after a restart answers
  the recorded result with `Idempotent-Replay: true`; its marker line now confirms the claim, it does not falsify it.
