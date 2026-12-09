# Mutation check: Lane J (refund anomalies), lane head cf1d924

Run by Lane M (eng-mutation-2) on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-2-j-20261209` at the lane head (claude/rr-leak-15-20261208 @ cf1d924). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. Lane M marks some as "likely equivalent" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48278761926 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48278761926). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_refund_anomalies.py`, `tests/test_lane_j_e2e.py`, `tests/test_lane_j_adversarial.py`, `tests/test_lane_j_support.py`.
- Deselected (failing on the lane head without any mutant; old expectations kept):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.

## Raw counts

```
== services/detection-py/src/agents/refund_anomalies.py (sha256 ad285e6ab256)
generated 185, in scope 185, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 11.8..17.88 s; per-mutant timeout [60.0, 60.7, 62.300000000000004, 62.35, 63.05, 64.65, 64.9, 89.39999999999999] s
killed 27  survived 13  timeout 0  error 0  equivalent 0  score 0.675
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code.

### src/agents/refund_anomalies.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 117 L | survived | cmp-flip | `len(text) <= ID_MAX_CHARS` -> `(len(text) < ID_MAX_CHARS)` <br>`cmp-flip:entity_id_for:41312c8f49` | An identifier of exactly ID_MAX_CHARS is hashed instead of kept. The edge is untested. |
| 125 L | survived | return-falsy | `return f"{value}%"` -> `return ''` <br>`return-falsy:_pct:86a3ca0507` | _pct returns '' (display only). The percent text in a finding is not pinned. |
| 145 L | survived | const-tweak | `100` -> `101` <br>`const-tweak:_outlier:498ffb8212` | Outlier ratio boundary: rate*101 vs base*ratio. No test sits exactly at the rate-ratio threshold. |
| 182 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_order_finding:cf252ed29c` | `items > 0` -> `items > 1`: an order with items worth more than $0 but at most $1 is no longer eligible. Untested. |
| 246 L | survived | cmp-flip | `li.units_refunded_or_removed > 0` -> `(li.units_refunded_or_removed >= 0)` <br>`cmp-flip:_attribute:b8b2e9d344` | Lines with zero units off join `off`, which can turn a one-SKU attribution into several_skus. No selected test has a refunded order with an untouched line of another SKU in the attribution path. |
| 255 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_attribute:4aab05da20` | `paid <= 0` -> `paid <= 1`: paid units worth $0-$1 are treated as no_paid_units. Untested. |
| 258 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_attribute:2bcf1a8903` | Likely EQUIVALENT: an attribution with a reason is never credited (line 287 reads the reason first), so its value is unused. |
| 261 L | survived | const-tweak | `100` -> `101` <br>`const-tweak:_attribute:40b30ce768` | Over-refund allowance boundary (100 -> 101 in the denominator). No test sits at the tax-share edge. |
| 274 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_sku_tallies:110a0679c7` | Likely EQUIVALENT unless a zero-quantity line carries refunded units: it would add 0 to the totals. |
| 275 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:_sku_tallies:ea88820a95` | SKU tallies stop at the first zero/negative-quantity line instead of skipping it. No test has such a line before others. |
| 289 L | survived | cmp-flip | `a.value > 0` -> `(a.value >= 0)` <br>`cmp-flip:_sku_tallies:eec94fae64` | Zero-value attributions (exchanges) count in attributed_orders. No test pins attributed_orders for a $0 exchange. |
| 324 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_sku_finding:b2768d40ef` | Likely EQUIVALENT: with t.value == 0 the amount is still min(0, 0) = 0. |
| 329 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_sku_finding:931b76e8b4` | A SKU figure of more than $0 but at most $1.00 is treated as "no money refunded". No test has a SKU figure of $1 or less. |

## Reproduce

```bash
cat > /tmp/mut-j.json <<'EOF'
{
 "modules": [
  "src/agents/refund_anomalies.py"
 ],
 "tests": [
  "tests/test_refund_anomalies.py",
  "tests/test_lane_j_e2e.py",
  "tests/test_lane_j_adversarial.py",
  "tests/test_lane_j_support.py"
 ],
 "deselect": [
  "tests/test_dollar_range.py::test_class_names_are_the_detectors_own"
 ],
 "copy": [
  "docs"
 ],
 "cap": 40,
 "seed": 1,
 "shards": 10,
 "timeout_factor": 5,
 "min_timeout": 60
}
EOF
MUTATION=/tmp/mut-j.json /home/claude/tools/remote_test.sh eng-mutation-2-j detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
