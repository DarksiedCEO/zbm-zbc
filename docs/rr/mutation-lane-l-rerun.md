# Mutation re-run: Lane L (coupon-leaks-v1), hardening head e0be249

Written by eng-mutation-5 on Dec 9 2026 to /home/claude/notes instead of the lane worktree: at 03:27 the eng-leak-26
agent was still running its own `GO=1 remote_test.sh eng-leak-26 detection-py 8` (full suite), so it may still commit.
Move this file to `docs/rr/mutation-lane-l-rerun.md` in eng-leak-26 once that agent has finished.

Same harness (304f569, sha256 f19a1390...), seeded selection and per-mutant rules as the first run, so the scores
compare one for one. Lane code is unchanged between the heads (8191d59 -> e0be249 adds only
`tests/test_lane_l_mutation_kills.py`), and the merge job reports the same module sha256s as the first run: the same
40 mutant ids per module.

## How it was run

- First run: GitHub Actions 48283151519, lane head claude/rr-leak-11-20261208 @ 8191d59 (`docs/rr/mutation-lane-l.md` in eng-mutation-3).
- Re-run: GitHub Actions 48290788344 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48290788344), lane head
  claude/rr-leak-26-20261209 @ e0be249, CI branch claude/rr-ci/eng-leak-26. All 30 mutate shards and mutation-merge
  succeeded; no PROBLEM (10/10 complete shards per module, union = selection).
- Config identical to the first run plus one test file: modules `src/agents/coupon_leaks.py`,
  `src/store_connector/coupons.py`, `src/zbm_schema/coupons.py`; `--seed 1`, cap 40, 10 shards,
  timeout = max(60 s, 5 x shard baseline), copy `docs`, deselect
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. Tests: `tests/test_coupon_leaks.py`,
  `tests/test_lane_l_adversarial.py`, `tests/test_lane_l_e2e.py`, `tests/test_lane_l_fixes.py`,
  `tests/test_lane_l_overlap.py`, `tests/test_lane_l_round3.py`, `tests/test_lane_l_support.py`, plus
  `tests/test_lane_l_mutation_kills.py` (new).
- The installed lanes.yml was updated at 03:15 (code-harness job now "Lane G harness-2 @ 2cd9319"); that job is
  skipped in mutation mode, and the mutate job still pins harness 304f569 / f19a1390, so the mutation path is the same.
- Results read from the mutation-merge job log (`gh run download` is blocked by the proxy).
- coupon_leaks.py (153 generated) and store_connector/coupons.py (70) are seeded SAMPLES of 40; zbm_schema/coupons.py
  (43) is 40 of 43.

## Before / after

| module | before (run 48283151519) | after (run 48290788344) |
|---|---|---|
| src/agents/coupon_leaks.py | 32/40 killed, 8 survived, score 0.80 | 38/40 killed, 2 survived, score 0.95 |
| src/store_connector/coupons.py | 31/40 killed, 9 survived, score 0.775 | 39/40 killed, 1 survived, score 0.975 |
| src/zbm_schema/coupons.py | 32/40 killed, 8 survived, score 0.80 | 40/40 killed, 0 survived, score 1.0 |

No timeouts or errors. 22 of 25 survivors killed.

```
== services/detection-py/src/agents/coupon_leaks.py (sha256 89002fb12c82)
   killed 38  survived 2  timeout 0  error 0  equivalent 0  score 0.95
== services/detection-py/src/store_connector/coupons.py (sha256 25be18b918f4)
   killed 39  survived 1  timeout 0  error 0  equivalent 0  score 0.975
== services/detection-py/src/zbm_schema/coupons.py (sha256 4719cede5923)
   killed 40  survived 0  timeout 0  error 0  equivalent 0  score 1.0
```

The survivors the coordinator flagged as possible real gaps are all killed now (tests pass on current code, so
the behaviour was right, just unpinned): store_connector/coupons.py:53 (hasNextPage order skipped),
coupon_leaks.py:308 and store_connector/coupons.py:82 (continue -> break), coupons.py:39 (sole-code amounts <= $1.00).

## Remaining survivors

Exactly the 3 the hardening commit argues equivalent in the kill file (MUT-L-04, 05, 10). No unexpected survivor.

| line | operator | mutant | why it survives |
|---|---|---|---|
| coupon_leaks.py:170 | loop-flip | `break` -> `continue` `[loop-flip:_breaking_starts:2b1c9737f8]` | baseline_days = oldest - (s + w) + 1 falls by one per step of s, so once under min_baseline_days it stays under; `continue` skips the same remaining iterations, only slower (<= 401 steps). Equivalent (MUT-L-04). |
| coupon_leaks.py:206 | const-tweak | `1` -> `2` `[const-tweak:_episodes:5b8fd03555]` | Range stop -1 -> -2: the extra i = -1 step writes suffix[-1], the sentinel suffix[oldest + 1]. Every read is at x <= oldest - 6 (min_baseline_days >= 7 schema floor), so the sentinel is never read. Equivalent (MUT-L-05). |
| store_connector/coupons.py:40 | const-tweak | `0` -> `(-1)` `[const-tweak:_sole_code_amounts:599c971d20]` | discounts[0] -> discounts[-1] under the guard len(o.discounts) == 1: the same element. Equivalent (MUT-L-10). |

## Reproduce

```bash
# /home/claude/notes/mut5/mut-l.json = the first run's config with "tests/test_lane_l_mutation_kills.py" added
MUTATION=/home/claude/notes/mut5/mut-l.json /home/claude/tools/remote_test.sh eng-leak-26 detection-py
```
