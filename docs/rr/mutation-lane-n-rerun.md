# Mutation re-run: Lane N (shipping-fee and FX fee leaks), lane head 65cd0bc

Run by eng-mutation-8 on Dec 9 2026. Lane code and tests are untouched. The re-run measures
`tests/test_lane_n_mutation_kills.py` (eng-leak-30, commit 65cd0bc), which adds tests only, against the survivors of
the first run (eng-mutation-6, run 48290467788 at e84fbb3; `docs/rr/mutation-lane-n.md` on branch
`claude/rr-mutation-6-n-20261209`).

## Result

| module | before (run 48290467788, e84fbb3) | after (run 48296127966, 65cd0bc) | survivors after |
|---|---|---|---|
| `src/agents/shipping_fee_leaks.py` | 32 / 40, 0.800 | 36 / 40, 0.900 | 4: lines 80, 117, 185, 249 |
| `src/store_connector/shipping_fee.py` | 32 / 40, 0.800 | 39 / 40, 0.975 | 1: line 48 |
| `src/zbm_schema/shipping_fee.py` | 23 / 40, 0.575 | 40 / 40, 1.000 | 0 |
| total | 87 / 120, 0.725 | 115 / 120, 0.958 | 5 |

Timeouts 0, errors 0, PROBLEM lines 0 in both runs. 28 of the 33 first-run survivors are now killed. The 5 that
remain are exactly the 5 that eng-leak-30 argued equivalent (N-05..N-08, N-16). No new survivor appeared. All three
modules are still seeded samples (40 of 107 / 72 / 81 generated), so the scores are estimates, not a census.

## Same mutants as the first run

- The source under test is byte-identical. `git diff e84fbb3 65cd0bc -- services/detection-py/src` is empty. The merge
  log prints the same module sha256 prefixes as the first run: `64e07c075b6e` (agents), `ff0207cd5ed0` (connector),
  `dca28f687943` (schema). The full values at 65cd0bc are 64e07c075b6e010963c8d6e432b397a5b2a4fc5ea6c1ab36b4292e8db791a3da,
  ff0207cd5ed06cb95d80e4883814ade2d2335b600fb6ebc814777840f745c11d and
  dca28f6879435f4ee68e9c2fd3132d9c0a869ef3cea6a253df714a4ce7be65a3.
- The config is the same: same generated / in-scope totals (107 / 72 / 81), seed 1, cap 40, 10 shards, timeout factor
  5, min 60 s, the same deselect and `copy: ["docs"]`. The only difference is that the test list gains
  `tests/test_lane_n_mutation_kills.py`. Mutant selection depends only on source, seed and cap, so the 120 mutants are
  the same ones, with the same ids. Each of the 5 surviving ids below matches the first run's id for that line.
- The mutation-merge job checked that each module's shards together ran exactly the seeded selection: 10/10 complete
  shards per module, no PROBLEM.

## Remaining survivors (all argued equivalent)

| id | mutant | why no test can kill it |
|---|---|---|
| N-05 | `src/agents/shipping_fee_leaks.py:80` `@dataclass(frozen=True)` -> `frozen=False` on `_Hit` `[const-tweak:_Hit:b908b430b1]` | `_Hit` is module-private. The module never assigns to one and never hashes one, so frozen or not, behaviour is the same. A test could only see it by reaching into a private class. |
| N-06 | `src/agents/shipping_fee_leaks.py:117` same flag on `_Capped` `[const-tweak:_Capped:8de2e85b8d]` | Same reasoning as N-05. |
| N-07 | `src/agents/shipping_fee_leaks.py:185` `return False` -> `return None` in `_threshold_candidate` `[return-none:_threshold_candidate:b2bf651c98]` | The only caller uses the result as a list-comprehension filter, where None and False are both falsy. |
| N-08 | `src/agents/shipping_fee_leaks.py:249` `if loss <= 0` -> `if loss <= -1` in `_fx_hit` `[const-tweak:_fx_hit:0c7ba76cda]` | A loss in (-1, 0] now goes on to the cap and the minimums. The capped amount is then <= 0, which is never more than the positive `fx_min_loss_usd` (PositiveMoney), so the function still returns None. The output is the same. |
| N-16 | `src/store_connector/shipping_fee.py:48` `super().__init__(reason)` -> `pass` in `_LeftOut` `[stmt-delete:_LeftOut.__init__:280a19edbb]` | Only `e.args` / `str(e)` change. Every caller reads `e.reason`, which is set on the next line. `_LeftOut` is private and never escapes `translate_shipping_fee`. |

These are the same 5 that eng-leak-30's commit message lists as argued equivalent (agents:80/117/185/249,
connector:48). The first run also marked them "likely EQUIVALENT". The other 5 first-run "likely equivalent" mutants
(connector:93, schema:51, 82, 118, 119) are now killed by behaviour tests (non-USD shop currency, frozen public
models, and request sizing tight to each pattern), so they were not equivalent in the tested sense.

Not fully settled: N-08 is equivalent only while `fx_min_loss_usd` stays a PositiveMoney. If that type is ever relaxed
to allow 0, the mutant becomes a real defect: a zero-loss SF-4 finding. That is a dependency, not a gap the current
tests can close.

## Raw merge output (mutation-merge job 148278667725)

```
== services/detection-py/src/agents/shipping_fee_leaks.py (sha256 64e07c075b6e)
   generated 107, in scope 107, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 28.66..45.28 s; per-mutant timeout [143.3, 153.8, 153.85, 155.35, 155.9, 156.75, 156.8, 171.05, 174.85, 226.4] s
   killed 36  survived 4  timeout 0  error 0  equivalent 0  score 0.9
SURVIVED src/agents/shipping_fee_leaks.py:80 const-tweak `True` -> `False`  [const-tweak:_Hit:b908b430b1]
SURVIVED src/agents/shipping_fee_leaks.py:117 const-tweak `True` -> `False`  [const-tweak:_Capped:8de2e85b8d]
SURVIVED src/agents/shipping_fee_leaks.py:185 return-none `return False` -> `return None`  [return-none:_threshold_candidate:b2bf651c98]
SURVIVED src/agents/shipping_fee_leaks.py:249 const-tweak `0` -> `(-1)`  [const-tweak:_fx_hit:0c7ba76cda]
== services/detection-py/src/store_connector/shipping_fee.py (sha256 ff0207cd5ed0)
   generated 72, in scope 72, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 30.74..45.61 s; per-mutant timeout [153.7, 153.8, 155.25, 156.4, 156.8, 158.35, 225.35, 225.75, 226.4, 228.05] s
   killed 39  survived 1  timeout 0  error 0  equivalent 0  score 0.975
SURVIVED src/store_connector/shipping_fee.py:48 stmt-delete `super().__init__(reason)` -> `pass`  [stmt-delete:_LeftOut.__init__:280a19edbb]
== services/detection-py/src/zbm_schema/shipping_fee.py (sha256 dca28f687943)
   generated 81, in scope 81, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 27.62..45.36 s; per-mutant timeout [138.1, 146.25, 148.9, 151.7, 153.5, 155.05, 172.65, 182.95, 222.3, 226.8] s
   killed 40  survived 0  timeout 0  error 0  equivalent 0  score 1.0
```

(Timeouts are rounded to 2 decimals from the log's float text.)

## How it was run

- GitHub Actions run 48296127966 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48296127966): 30 mutate jobs
  and mutation-merge succeeded; test, code-harness and orchestrator-go were skipped as designed in mutation mode.
  Results were read from the mutation-merge job log (`gh run view --job 148278667725 --log`), because the proxy blocks
  `gh run download` (artifact host refused).
- Pushed from a temporary worktree at 65cd0bc on branch `claude/rr-mutation-8-n-20261209` (CI branch
  `claude/rr-ci/eng-mutation-8-n`), so the lane's own CI branch was not overwritten. The temporary worktree was
  removed after the run.
- Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` on `tests/test_shipping_fee_leaks.py`,
  `tests/test_lane_n_adversarial.py`, `tests/test_lane_n_e2e.py`, `tests/test_lane_n_minimums_after_cap.py`,
  `tests/test_lane_n_money_moved.py`, `tests/test_lane_n_switch_off.py` and `tests/test_lane_n_mutation_kills.py`, with
  `--deselect=tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. That deselect is a no-op, kept for
  parity with the first run.

```bash
cat > /tmp/mut-8-n.json <<'EOF'
{"modules": ["src/agents/shipping_fee_leaks.py", "src/store_connector/shipping_fee.py", "src/zbm_schema/shipping_fee.py"],
 "tests": ["tests/test_shipping_fee_leaks.py", "tests/test_lane_n_adversarial.py", "tests/test_lane_n_e2e.py",
           "tests/test_lane_n_minimums_after_cap.py", "tests/test_lane_n_money_moved.py", "tests/test_lane_n_switch_off.py",
           "tests/test_lane_n_mutation_kills.py"],
 "deselect": ["tests/test_dollar_range.py::test_class_names_are_the_detectors_own"],
 "copy": ["docs"], "cap": 40, "seed": 1, "shards": 10, "timeout_factor": 5, "min_timeout": 60}
EOF
MUTATION=/tmp/mut-8-n.json /home/claude/tools/remote_test.sh <agent-with-worktree-at-65cd0bc> detection-py
```
