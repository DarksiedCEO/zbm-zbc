# Mutation run: Lane J RQ-4 and customer matching (eng-leak-40, Dec 11 2026)

Both modules touch money (R1 figures; the money credited per refund line), so the bar is **0.80** (day brief Dec 11).
Seeded sample (cap 40 per module, seed 1, 10 shards, timeout max(60 s, 5 x baseline), copy `docs`, deselect
`tests/test_dollar_range.py::test_class_names_are_the_detectors_own`), same harness as `mutation-lane-j-rerun.md`.
A seeded SAMPLE, not a census. Results read from the mutation-merge job log (artifact download is blocked by the proxy).

Tests: `test_refund_anomalies.py`, `test_lane_j_e2e.py`, `test_lane_j_adversarial.py`, `test_lane_j_support.py`,
`test_lane_j_mutation_kills.py`, `test_lane_j_refund_lines.py`, `test_lane_j_rq4_customer.py`.

| module (sha256 prefix) | first run 48825643149 @ 97912bd | final run 48828314866 @ 3fb7be8 |
|---|---|---|
| src/agents/refund_anomalies.py (2e24fc827294) | 28/40, score 0.700 | **37/40, score 0.925** |
| src/store_connector/refunds.py (781dd8ffd800) | 35/40, score 0.875 | **39/40, score 0.975** |

The module sources are byte-identical between the two runs (same sha256, same 40 mutant ids); only tests were added
(commits c1cdbf5, 3fb7be8). No timeouts, no errors, 10/10 shards complete in both runs.

## Killed by the added tests

419 / 431 (top customer chosen and named by refunded units), 466 (a small adjustment still disclosed), 495 / 497
(the right no-figure text on the customer branch), 155 (hash entity id is 40 hex), 545 / 566 (R3 skips cancelled
orders; R3 checks every code after a non-outlier), refunds.py 234-238 (coverage counts). Each was also planted by
hand and seen to fail a test before the remote re-run.

## Survivors, judged equivalent (no test can tell them apart)

- `refund_anomalies.py:482` `0 < t.value` -> `0 <= t.value`: with `t.value == 0` the guarded expression is
  `min(quantize(0), cents_down(0)) == 0`, the same as the default `amount = 0`.
- `refund_anomalies.py:489` `without = Decimal(0)` -> `Decimal(-1)`: reached only when the SKU is not an outlier
  without the top customer; `amount = min(amount, without)` is then <= 0 either way, the no-figure branch is taken,
  and `amount` is not used again.
- `refund_anomalies.py:490` `0 < one.value` -> `0 <= one.value`: as 482, the value 0 gives 0 either way.
- `refunds.py:60` `super().__init__(reason)` deleted in `_LeftOut`: only the exception's message changes; the
  reason travels in `self.reason`, which is what `translate_refunds` counts. The exception never leaves the module.

## Reproduce

```bash
MUTATION=/home/claude/scratch-leak40/mut-j40.json /home/claude/tools/remote_test.sh eng-leak-40 detection-py
```
