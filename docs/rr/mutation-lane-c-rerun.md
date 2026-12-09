# Mutation re-run: Lane C (re-check), lane head 1a22ef9 (adds the kill tests)

Re-run by eng-mutation-4 on Dec 9 2026, with the same Lane CI mutation mode and harness (`devtools/mutation_harness.py` @ 304f569, sha256 f19a1390...) as the first run (`docs/rr/mutation-lane-c.md` on claude/rr-mutation-2-20261209, run 48277620260, head a813576). Lane code and tests are untouched. The run used a throwaway branch `claude/rr-mutation-4-c-20261209` at the lane head (claude/rr-recheck-4-20261209 @ 1a22ef918571edaeb8cc6da3a8c806f3b9089276).

## Why the scores compare

- Commit 1a22ef9 adds only `services/detection-py/tests/test_lane_c_mutation_kills.py`. Both target modules are byte-identical to a813576: same sha256 in both runs (rr_recheck.py c976109defb1, rr_recheck_ledger.py 832555c2187f). Same seed and cap, so the 40 + 40 selected mutants are the same ids.
- Same config: seed 1, cap 40 per module, 10 shards, timeout = max(60 s, 5 x shard baseline), copy `docs`, deselect `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. The test files are the first run's three plus the new one: `tests/test_rr_recheck_e2e.py`, `tests/test_rr_recheck_race.py`, `tests/test_rr_recheck_restart.py`, `tests/test_lane_c_mutation_kills.py`.
- GitHub Actions run 48287834898 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48287834898): conclusion success, 20/20 mutate shards succeeded. mutation-merge reported 10/10 complete shards per module and no PROBLEM lines. Results were read from the mutation-merge job log, because the proxy blocks `gh run download`.

## Before / after

| module | before (run 48277620260, a813576) | after (run 48287834898, 1a22ef9) |
|---|---|---|
| src/rr_recheck.py | 18 killed / 40, 22 survived, score 0.45 | 39 killed / 40, 1 survived, score 0.975 |
| src/rr_recheck_ledger.py | 25 killed + 3 timeout / 40, 12 survived, score 0.70 | 36 killed + 3 timeout / 40, 1 survived, score 0.975 |

All 34 survivors of the first run are now killed, except the two below. Score = (killed + timeout) / (killed + timeout + survived). Nothing is marked equivalent in the harness.

## Raw counts (mutation-merge log)

```
== services/detection-py/src/rr_recheck.py (sha256 c976109defb1)
   generated 507, in scope 507, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 25.18..29.93 s; per-mutant timeout [125.9, 130.85, 131.4, 133.65, 133.95, 136.9, 144.5, 145.8, 146.95, 149.65] s
   killed 39  survived 1  timeout 0  error 0  equivalent 0  score 0.975
SURVIVED src/rr_recheck.py:164 const-tweak `1` -> `0`  [const-tweak:<module>:b2803c5008]
== services/detection-py/src/rr_recheck_ledger.py (sha256 832555c2187f)
   generated 204, in scope 204, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 25.68..29.86 s; per-mutant timeout [128.4, 131.25, 132.35, 132.95, 133.3, 135.2, 147.25, 147.3, 149.3] s
   killed 36  survived 1  timeout 3  error 0  equivalent 0  score 0.975
SURVIVED src/rr_recheck_ledger.py:58 const-tweak `280` -> `279`  [const-tweak:<module>:b9c2adbbc3]
TIMEOUT src/rr_recheck_ledger.py:63 const-tweak `1` -> `2`  [const-tweak:<module>:b45d1a25ea]
TIMEOUT src/rr_recheck_ledger.py:63 const-tweak `1` -> `2`  [const-tweak:<module>:7623ca2d42]
TIMEOUT src/rr_recheck_ledger.py:111 const-tweak `0` -> `1`  [const-tweak:encode_time:7113d111d9]
```

(The ledger list shows 9 timeout values for 10 shards. The merge script prints the list as-is; both modules report 10/10 complete shards.)

## What is left

| location | status | mutant | why it is left |
|---|---|---|---|
| src/rr_recheck.py:164 | survived | NumberText `min_length=1` -> `0` (MUT-C-06) | Equivalent. PLAIN_DECIMAL_PATTERN (`src/zbm_schema/limits.py:102`, `^[0-9]{1,8}(\.[0-9]{1,4})?$`) needs at least one digit, so `""` is refused either way. The lane records this in `test_mut_c_06_equivalent_number_text_needs_a_digit_whatever_min_length_says`, which passes with the mutant. |
| src/rr_recheck_ledger.py:58 | survived | SUMMARY_MAX `280` -> `279` (MUT-C-23) | Equivalent. Any text that fully matches `_RESULT_SUMMARY` is at most 276 characters, and the longest real summary (year 9999, 64-character snapshot id) is 270. The length check never decides. `test_mut_c_23_equivalent_no_summary_in_the_contract_reaches_280_characters` asserts both bounds. |
| src/rr_recheck_ledger.py:63 (x2) | timeout | `datetime(1, 1, 1)` epoch `1` -> `2` | Same as the first run. A shifted epoch makes encode_time loop forever (negative n), and the per-mutant timeout catches it. This counts as detected, but only by the timeout: no test fails fast. |
| src/rr_recheck_ledger.py:111 | timeout | encode_time `if n == 0` -> `if n == 1` | Same as above: the base-36 loop never ends, and the timeout catches it. |

Optional, and not needed for the score: a guard in encode_time (refuse n < 0, or bound the loop) would turn the three timeouts into fast kills. That is a source change, so it is the lane's call.

## Reproduce

Use the first run's `/tmp/mut-c.json`, with `tests/test_lane_c_mutation_kills.py` added to `tests`, from a worktree at 1a22ef9:

```bash
MUTATION=/tmp/mut-c-rerun.json /home/claude/tools/remote_test.sh eng-mutation-4-c detection-py
```
