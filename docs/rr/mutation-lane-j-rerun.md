# Mutation re-run: Lane J (refund anomalies), hardening head f4eb7df

Written by eng-mutation-5 on Dec 9 2026 to /home/claude/notes instead of the lane worktree: eng-leak-25's own local
mutation run (`/tmp/eng-leak-25/mutate.py`, waiting on /tmp/zbm-suite.lock since 03:07) was still live, so its agent may
still commit. Move this file to `docs/rr/mutation-lane-j-rerun.md` in eng-leak-25 once that agent has finished.

Same harness, seeded selection and per-mutant rules as the first run, so the scores compare one for one. Lane code is
unchanged between the heads (cf1d924 -> f4eb7df adds only `tests/test_lane_j_mutation_kills.py`), and the merge job
reports the same module sha256 as the first run (ad285e6ab256): the same 40 mutant ids.

## How it was run

- First run: GitHub Actions 48278761926, lane head claude/rr-leak-15-20261208 @ cf1d924 (`docs/rr/mutation-lane-j.md` in eng-mutation-2).
- Re-run: GitHub Actions 48289246826 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48289246826), lane head
  claude/rr-leak-25-20261209 @ f4eb7dfadccb01e09bffd22028efc28bb8db4f5f, CI branch claude/rr-ci/eng-leak-25.
  All 10 mutate shards and mutation-merge succeeded; no PROBLEM (10/10 complete shards, union = selection).
- Config identical to the first run plus one test file: module `src/agents/refund_anomalies.py`; `--seed 1`, cap 40,
  10 shards, timeout = max(60 s, 5 x shard baseline), copy `docs`, deselect
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. Tests: `tests/test_refund_anomalies.py`,
  `tests/test_lane_j_e2e.py`, `tests/test_lane_j_adversarial.py`, `tests/test_lane_j_support.py`, plus
  `tests/test_lane_j_mutation_kills.py` (new; contains one strict xfail, which passes as xfail on the lane head).
- Results read from the mutation-merge job log (`gh run download` is blocked by the proxy).
- 185 mutants generated, 40 selected: a seeded SAMPLE, not a census.

## Before / after

| module | before (run 48278761926) | after (run 48289246826) |
|---|---|---|
| src/agents/refund_anomalies.py | 27/40 killed, 13 survived, score 0.675 | 37/40 killed, 3 survived, score 0.925 |

No timeouts or errors. Baselines 12.4..18.5 s per shard (first run 11.8..17.9 s).

```
== services/detection-py/src/agents/refund_anomalies.py (sha256 ad285e6ab256)
   generated 185, in scope 185, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   killed 37  survived 3  timeout 0  error 0  equivalent 0  score 0.925
```

## Remaining survivors

Exactly the 3 the hardening commit argues equivalent in the kill file's module docstring (MUT-J-07, 09, 12). The 10 it
claimed to kill (lines 117, 125, 145, 182, 246, 255, 261, 275, 289, 329) are all killed. No unexpected survivor.

| line | operator | mutant | why it survives |
|---|---|---|---|
| refund_anomalies.py:258 | const-tweak | `0` -> `1` `[const-tweak:_attribute:2bcf1a8903]` | Value of an attribution that carries a reason (refund_below_price). `_sku_tallies` reads `reason` first and never reads `value` of such an attribution; `_attribute` has no other caller. Equivalent (MUT-J-07). |
| refund_anomalies.py:274 | const-tweak | `0` -> `(-1)` `[const-tweak:_sku_tallies:110a0679c7]` | `quantity <= 0` -> `quantity <= -1`. quantity is `ge=0`, so only quantity-0 lines change path; they add 0 to every total and at most create an empty tally that `sku_min_units_sold >= 1` skips. Equivalent (MUT-J-09). |
| refund_anomalies.py:324 | const-tweak | `0` -> `(-1)` `[const-tweak:_sku_finding:b2768d40ef]` | `0 < t.value` -> `-1 < t.value`. Credited money is never negative; at 0 both compute min(0, 0) = 0 and take the same no-figure branch. Equivalent (MUT-J-12). |

Not a mutation result, but in the kill file: one strict xfail (Low) - credited R1 money under a cent is described as
"No money was refunded". Open for the lane / Andre.

## Reproduce

```bash
# /home/claude/notes/mut5/mut-j.json = the first run's config with "tests/test_lane_j_mutation_kills.py" added
MUTATION=/home/claude/notes/mut5/mut-j.json /home/claude/tools/remote_test.sh eng-leak-25 detection-py
```
