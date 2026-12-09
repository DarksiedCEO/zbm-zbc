# Mutation re-run: Lane B (fix plans (rr_fix)), hardening head e4c5fb2

Run by eng-mutation-5 on Dec 9 2026. Same harness, same seeded selection and same per-mutant rules as the first run, so the scores compare one for one. Lane code is unchanged between the two heads (c5c08c0 -> e4c5fb2 adds only `tests/test_lane_b_mutation_kills.py`), and the merge job reports the same module sha256 as the first run (state.py 5c1bc7ae1c0f, service.py a02afdfdb83c), so the 40 mutants per module are the same ids.

## How it was run

- First run: GitHub Actions 48277609241, lane head claude/rr-fix-3-20261208 @ c5c08c0 (`docs/rr/mutation-lane-b.md` in eng-mutation-2).
- Re-run: GitHub Actions 48288528440 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48288528440), lane head claude/rr-fix-4-20261209 @ e4c5fb2ad3e16cfbc92ab7f51614a4052ff0a374, CI branch claude/rr-ci/eng-fix-4. All 20 mutate shards and mutation-merge succeeded; the merge job reported no PROBLEM (10/10 complete shards per module, union = selection).
- Config identical to the first run except one added test file: modules `src/rr_fix/state.py`, `src/rr_fix/service.py`; `--seed 1`, cap 40 per module, 10 shards, per-mutant timeout = max(60 s, 5 x shard baseline), copy `docs`, deselect `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. Tests: `tests/test_rr_fix_e2e.py`, `tests/test_rr_fix_ledger_order.py`, `tests/test_rr_fix_plan.py`, `tests/test_rr_fix_races.py`, `tests/test_rr_fix_restart.py`, `tests/test_rr_fix_revenant.py`, plus `tests/test_lane_b_mutation_kills.py` (new).
- Results read from the mutation-merge job log (`gh run download` is blocked by the proxy).
- Both modules generate more than 40 mutants (275 / 277), so each score is a seeded SAMPLE of 40, not a census.

## Before / after

| module | before (run 48277609241) | after (run 48288528440) |
|---|---|---|
| src/rr_fix/state.py | 24/40 killed, 16 survived, score 0.60 | 40/40 killed, 0 survived, score 1.0 |
| src/rr_fix/service.py | 27/40 killed, 13 survived, score 0.675 | 33/40 killed, 7 survived, score 0.825 |

No timeouts and no errors in either run. Baselines 21.6..28.4 s per shard (first run 18.7..29.1 s).

## Raw counts (re-run)

```
== services/detection-py/src/rr_fix/state.py (sha256 5c1bc7ae1c0f)
   generated 275, in scope 275, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   killed 40  survived 0  timeout 0  error 0  equivalent 0  score 1.0
== services/detection-py/src/rr_fix/service.py (sha256 a02afdfdb83c)
   generated 277, in scope 277, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   killed 33  survived 7  timeout 0  error 0  equivalent 0  score 0.825
```

## Remaining survivors

All 7 are in `src/rr_fix/service.py`, and all 7 are the ones the hardening commit argues equivalent in the footer of `tests/test_lane_b_mutation_kills.py` (MUT-B-19, 20, 21, 24, 25, 28, 29). The 6 service.py survivors that were not argued equivalent (lines 72, 73, 120 x2, 343, 446) are now killed, as are all 16 state.py survivors. No unexpected survivor.

| line | operator | mutant | why it survives |
|---|---|---|---|
| service.py:75 | const-tweak | `1000` -> `999` `[const-tweak:<module>:391b2d4541]` | READ_PAGE page size. `_catch_up` reads until a page is shorter than READ_PAGE; any size in the ledger's 1..10000 range reads the same entries in the same order, only the number of reads changes. Argued equivalent (MUT-B-19). |
| service.py:75 | const-tweak | `1000` -> `1001` `[const-tweak:<module>:ccc0f12234]` | Same as above (MUT-B-20). |
| service.py:97 | const-tweak | `0` -> `1` `[const-tweak:_iso:e496626266]` | `replace(microsecond=1)`: the strftime format has no fractional seconds, so the text is identical. Equivalent (MUT-B-21). |
| service.py:201 | const-tweak | `2` -> `3` `[const-tweak:FixPlanService._locked:c41c251529]` | Retry attempts (1, 2) -> (1, 3): a second `_Moved` ends the loop and line 211 raises the same `LEDGER_STATE_INVALID`. Same API answer (MUT-B-24). |
| service.py:210 | raise-remove | `raise FixError("LEDGER_STATE_INVALID") from None` -> `pass` `[raise-remove:FixPlanService._locked:291f77a783]` | Line 211 raises the same code after the loop (MUT-B-25). |
| service.py:491 | const-tweak | `1` -> `0` `[const-tweak:FixPlanService._record_applied:dbad105769]` | The `prior[1] == plan_id` branch is unreachable: line 482 answers first for an applied plan, and the fold only holds a step key for an applied, not-undone plan (`_invariants`, asserted on every replayed ledger in the kill file). With `e.applied is None` every held prior belongs to another plan, so prior[0] and prior[1] both differ from plan_id and both versions raise STEP_ALREADY_APPLIED (MUT-B-28). |
| service.py:494 | raise-remove | `raise FixError("STEP_KEY_CONFLICT")` -> `pass` `[raise-remove:FixPlanService._record_applied:819054aaf1]` | Same unreachable branch: line 494 is dead code (MUT-B-29). STEP_KEY_CONFLICT for an applied plan is still raised at line 486. |

Reading for the lane: lines 491-494 are dead code rather than a test gap. Removing or simplifying that branch would remove two permanent survivors; that is a src change and is left to the lane and Andre.

## Reproduce

```bash
# /home/claude/notes/mut5/mut-b.json = the first run's config with "tests/test_lane_b_mutation_kills.py" added to "tests"
MUTATION=/home/claude/notes/mut5/mut-b.json /home/claude/tools/remote_test.sh eng-fix-4 detection-py
```
