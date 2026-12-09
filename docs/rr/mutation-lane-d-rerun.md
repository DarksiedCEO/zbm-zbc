# Mutation re-run: Lane D (sandbox store) with the kill tests, lane head 4efb922

Run by eng-mutation-7 on Dec 9 2026. Same harness and the exact config of the first run (eng-mutation-3,
docs/rr/mutation-lane-d.md on claude/rr-mutation-3-20261209: run 48282452463 at a98b9ab), plus the lane's new kill
file `tests/test_lane_d_mutation_kills.py`. Lane code and tests untouched; the run used a throwaway branch
`claude/rr-mutation-7-d-20261209` at 4efb92201b49 (= claude/rr-sandbox-3-20261209 HEAD).

## How it was run

- GitHub Actions run 48297045872 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48297045872), conclusion
  success; mutation-merge job 148280359979 reported no PROBLEM (every shard complete and consistent, union of ids
  = the seeded selection). Read from the merge job log (`gh run download` is blocked by the proxy).
- `services/detection-py`, harness `devtools/mutation_harness.py` @ 304f569 (sha256 f19a1390...). Modules
  `src/sandbox_store/generator.py`, `plan.py`, `models.py`, `canonical.py`; seed 1, cap 40, 10 shards, timeout
  max(60 s, 5 x shard baseline), copy `docs`.
- Tests: `tests/test_sandbox_store.py`, **`tests/test_lane_d_mutation_kills.py`**. Deselected
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` (no-op, parity). The kill file's one strict
  xfail (raises=TypeError) passes as xfail in the baseline and does not count as a kill.
- Same mutants as the first run: module sha256 in the merge log equal the first run's (generator 5787a0fe6d53,
  plan 4e1a34ed3d30, models 030d269632d9, canonical 58f3e7bb9e00), same generated/in-scope counts (417, 177, 252,
  31), same seed and cap; `git diff a98b9ab 4efb922` touches only the kill file. Every survivor id below also
  appears in the first run.

## Before / after

| module | first run 48282452463 (a98b9ab) | re-run 48297045872 (4efb922) |
|---|---|---|
| src/sandbox_store/generator.py | killed 25/40, score 0.625 (15 survived) | killed 38/40, score 0.95 (2 survived) |
| src/sandbox_store/plan.py | killed 30/40, score 0.75 (10 survived) | killed 37/40, score 0.925 (3 survived) |
| src/sandbox_store/models.py | killed 10/40, score 0.25 (30 survived) | killed 40/40, score 1.0 (0 survived) |
| src/sandbox_store/canonical.py | killed 14/31, score 0.4516 (17 survived) | killed 28/31, score 0.9032 (3 survived) |
| total | 79/151 (0.523) | 143/151 (0.947) |

No timeouts, no errors in either run. 64 of the 72 first-run survivors are now killed, including six that
eng-mutation-3 had marked "likely equivalent" (canonical.py:59 both `-1` variants, :65 flush, :66 fsync, :69
missing_ok; plan.py:88 shop_handle).
The 8 that remain are exactly the ones the kill file's docstring names as equivalent (MUT-D-06, 07, 22, 23, 24,
63, 64, 67).

## Remaining survivors

| file:line | mutant (id) | why it survives |
|---|---|---|
| src/sandbox_store/generator.py:99 | `max(0, ...)` -> `max(-1, ...)` (`const-tweak:planted_menu_items:e054ee8dc9`) | EQUIVALENT: differs only for a negative count, and `range(-1)` is empty like `range(0)`. |
| src/sandbox_store/generator.py:300 | `variants[0]` -> `variants[-1]` (`const-tweak:_leak_zero_price:19bff2e65d`) | EQUIVALENT: that branch builds a one-variant product. |
| src/sandbox_store/plan.py:363 | `by_alias=True` -> `False` (`const-tweak:_cross_check:8ea936c6ef`) | EQUIVALENT: only renames `_fixture_note`, which store_counts never reads. |
| src/sandbox_store/plan.py:364 | `by_alias=True` -> `False` (`const-tweak:_cross_check:c152246b0c`) | EQUIVALENT: same, for history. |
| src/sandbox_store/plan.py:407 | `manifest is None or manifest_bytes is None` -> `and` (`bool-flip:load_inputs:992323febe`) | EQUIVALENT: `_parse` sets both together (both None or both set). |
| src/sandbox_store/canonical.py:43 | `allow_nan=False` -> `True` (`const-tweak:dumps:73c63e3314`) | EQUIVALENT: `_refuse_floats` refuses every float, NaN/Infinity included, before json.dumps. |
| src/sandbox_store/canonical.py:59 | `getattr(os, "O_NOFOLLOW", 0)` -> `1` (`const-tweak:write_atomic:2674137940`) | EQUIVALENT: on Linux the constant exists; where it does not, bit 1 is already set by O_WRONLY (== 1), so the flags are identical. |
| src/sandbox_store/canonical.py:59 | `getattr(os, "O_CLOEXEC", 0)` -> `1` (`const-tweak:write_atomic:ea07359f0c`) | EQUIVALENT: same reasoning as O_NOFOLLOW. |

Still a sample for generator/plan/models (seed 1, cap 40 of 417, 177 and 252 mutants); canonical.py is a full
census (31 of 31).

## Reproduce

```bash
# /home/claude/notes/mut7/mut-d.json = the first run's config + "tests/test_lane_d_mutation_kills.py"
MUTATION=/home/claude/notes/mut7/mut-d.json /home/claude/tools/remote_test.sh eng-mutation-7-d detection-py
```
