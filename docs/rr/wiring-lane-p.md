# Wiring map, Lane P: Amazon FBA reimbursements (`fba-reimbursement-v1`)

Rules and the accepted file: `docs/rr/fba-reimbursement.md`. Switch: `RR_FBA_REIMBURSEMENT_ENABLED=1` on
detection-py (default off: the route reads nothing and answers NOT COVERED; nothing else changes). Connector:
none (PROPOSED in `docs/adr/drafts/PROPOSED-amazon-fba-reimbursement-connector.md`).

## Path

```
merchant: Seller Central -> exported reports (TSV)     OUTSIDE ZBM; the TSV -> rows converter is NOT built (Q-P4)
  |
POST /agents/fba-reimbursement/detect                  detection-py api.py detect_fba_reimbursement
     {client_id, rows[<=1000], reports[<=5], rules?}   service bearer token (require_auth); no side effect, no
                                                       outbound call; body limit computed from the model (4 MiB)
  -> wire_body(FbaReimbursementRequest)                strict envelope: unknown key (customer column) -> 422;
                                                       two headers for one report / period end in future -> 422
  -> fba_enabled(os.environ)                           off -> 200 {findings: [], coverage: NOT COVERED (switched off)}
  -> _run_agent(run, rows, "rows", group "file")       one batch: an agent ValueError -> 422 naming every row
     -> agents/fba_reimbursement.detect
        -> agents/_fba_rows.read_reports               per-row parse; unreadable / partial / header-less / ambiguous
                                                       report -> unusable (reason, row positions, never content)
        -> agents/_fba_rows.canonical_events           ONE canonical event layer, run once before any rule
                                                       (round 5): copies of every kind merged by content and date
                                                       span; reversals attached to their canonical payment and
                                                       netted once; inconsistent reversals fail closed; a
                                                       reversal meeting a merge is ambiguous (round 6: never a
                                                       figure, PARTLY COVERED); the rules receive ONLY the Events
                                                       object (report views + events, no route to raw rows)
        -> lost_unreimbursed (P1, entity fnsku)        ESTIMATED (lowest cash unit amount paid) or UNKNOWN
        -> refund_not_returned (P2, entity amazon_order) ESTIMATED (refunded principal for the units) or UNKNOWN
        -> below_recorded_value (P3, entity reimbursement) ESTIMATED (recorded value x units - money kept)
  <- 200 {findings: [Finding...], coverage: FbaCoverage {covered, why, checks{3}, reports{5}}}
  storage: none (the answer is returned only; nothing is kept in memory or on disk)

rr_report.build_report(scan, fba_reimbursement=answer) rr_report.py _fba_part: refuses an inconsistent answer
  (devtools/rr_report.py SCAN.json --md OUT.md          (other client / agent, OBSERVED/MODELED, finding from an
   --fba FBA.json)                                       uncovered rule, rules missing, duplicates, listed twice)
  -> report["agents"] += FBA row (yes / partly / NOT COVERED), report["findings"] += rows (on_ledger false,
     quotable false), report["fba_reimbursement"] = {checks, reports, on_ledger: false}; no projection
  -> render_markdown: rule table, per-report scope lines, findings marked "not on ZBM's evidence ledger",
     ledger note under Evidence
  -> next department: the client report (two local files, as every RR report today: docs/rr/report-handoff-seam.md
     on the wiring branch says no receiver exists yet)
```

AEGIS round 1 (Dec 9 2026): the coverage note carries `client_id` (both switch states) and `rr_report._fba_part`
refuses it when it is not the report's client; an `@` in `amazon_order_id` is a 422 at `wire_body` in both switch
states; tests in `tests/test_lane_p_aegis_r1.py`.

## What is NOT wired (open seams)

| Seam | State |
|---|---|
| Seller Central -> ZBM | No connector; no SP-API call. The merchant (or ops) exports reports and converts them to rows. The converter is not built (Q-P4); the column mapping in the spec is unverified. |
| orchestrator-go | Does not call this route. `POST /revenue-recovery/scan` runs the eight snapshot agents only; `ledger_record.go` `entityTypes` does not list `amazon_order`, `fnsku`, `reimbursement`, so these findings could not be recorded there today. |
| Evidence ledger | FBA findings are not recorded; the report says so on every finding and under Evidence. |
| `/correlation/overlaps` | Not run over FBA findings. Their entity types (`amazon_order`, `fnsku`, `reimbursement`) never equal a Shopify `order`, so no cross-check claim on the same key is possible; within the check, the three rules claim disjoint units by construction. |
| Amazon-only merchant | rr_report needs a connected Shopify store scan to attach to. |

## What is wired and how it is tested

All in `services/detection-py/tests/test_fba_reimbursement.py` (58 tests), through the real FastAPI app:

| Step | Test |
|---|---|
| Switch off (unset, "", "0", "true", "yes", " 1"): no finding, NOT COVERED, nothing read | `test_switch_off_reads_nothing_and_says_not_covered` |
| Auth | `test_route_needs_the_service_token` |
| Planted file: 9 findings with hand-worked figures; labels; hallucination check; left-out counts | `test_planted_file_finds_each_case_with_hand_worked_figures`, `test_planted_texts_say_what_was_counted` |
| Clean file: 0 findings, every rule ran | `test_clean_file_has_no_finding_and_every_rule_ran` |
| Partial / unreadable / header-less / ambiguous / too-short files -> NOT COVERED with reason | `test_a_file_cut_short...`, `test_more_rows_than_one_request...`, `test_an_unreadable_row...`, `test_each_kind_of_unreadable_adjustment_row` (7 cases), `test_a_missing_report_header...`, `test_no_file_at_all...`, `test_identical_duplicate_rows...`, `test_two_values_for_one_sku...`, `test_files_shorter_than_the_waiting_period...` |
| No customer column can enter; envelope 422s | `test_an_unknown_cell_is_refused_with_its_name`, `test_envelope_errors_are_422` |
| Rule edges (wait boundary, window start, reversals, SKU-less reimbursement, sale-price basis, SKU text, max lengths) | `test_lost_wait_period_edges` and the tests after it |
| Money bounds and disjoint units on 120 + 120 seeded random files | `test_seeded_grid_figures_never_exceed_the_money_that_moved`, `test_units_claimed_by_p1_and_p3_never_overlap` |
| Fake connected store: /stores/sync -> /stores/snapshot -> agent routes (simulate_scan) + FBA route -> `report_from_file(scan, fba)` -> Markdown | `test_end_to_end_route_to_report`, `test_end_to_end_partial_file_shows_not_covered_in_the_report`, `test_end_to_end_switch_off_shows_not_covered` |
| The CLI entrypoint `devtools/rr_report.py --fba` | `test_cli_attaches_the_fba_answer` |
| Report unchanged without the FBA answer; refusals of inconsistent answers | `test_report_without_the_fba_answer_is_unchanged`, `test_report_refuses_an_inconsistent_fba_answer` (8), `test_report_refuses_the_fba_check_listed_twice` |
| Worst-case legal body (switch off: existing `tests/test_body_limits.py`, a `rows` item added; switch on: ours) | `test_worst_case_legal_body_with_the_switch_on_is_read_and_not_covered` |

Not run: anything against Amazon (no connector, no call allowed), a real Seller Central export (the column mapping is
from memory), orchestrator-go (not wired), a live detection-py process (TestClient in-process only).

## Merge notes

- Edits shared with other lanes (all additive): `zbm_schema.LeakCategory` / `EntityType` (Lanes A, I, J, L, N add
  members; Lane J also adds `sku`), `api.py` imports, route table and a new route, `rr_report.py` (a new optional
  `build_report` argument; Lane W's branch adds `rechecks=`; Lane J adds `entity_type` to every row and a `_title`
  helper: keep both, the FBA nouns map can join Lane J's `ENTITY_NOUNS`), `devtools/rr_report.py` (`--fba`; Lane W
  adds `--rechecks`), `tests/test_body_limits.py` `worst_item` (one more branch).
- Q-P1: `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` fails on the new leak category until
  Andre approves the test change (same as Q-A1, Q-I1, Q-J1).
