# Mutation check: Lane L (coupon-leaks-v1: coupon surge / velocity-break check), lane head 8191d59

Run by eng-mutation-3 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-3-l-20261209` at the lane head (claude/rr-leak-11-20261208 @ 8191d59). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-3 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48283151519 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48283151519). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems). Results were read from the mutation-merge job log (`gh run view --job <id> --log`; `gh run download` is blocked by the proxy).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_coupon_leaks.py`, `tests/test_lane_l_adversarial.py`, `tests/test_lane_l_e2e.py`, `tests/test_lane_l_fixes.py`, `tests/test_lane_l_overlap.py`, `tests/test_lane_l_round3.py`, `tests/test_lane_l_support.py`.
- Deselected (known Q-A1, failing on main without any mutant; it is not in the selected files, so this is a no-op kept for parity with eng-mutation-2):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.
- The dispatch called Lane L "inventory/surge"; head 8191d59 (the only branch containing it is claude/rr-leak-11-20261208) holds coupon-leaks-v1, the coupon-use surge check, so its modules were mutated. Not mutated: the lane's edits to `src/api.py`, `src/rr_report.py`, `src/store_connector/service.py`, `src/zbm_schema/__init__.py` (shared files).

## Raw counts

```
== services/detection-py/src/agents/coupon_leaks.py (sha256 89002fb12c82)
generated 153, in scope 153, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 4.02..7.04 s; per-mutant timeout [60.0] s
killed 32  survived 8  timeout 0  error 0  equivalent 0  score 0.8
```

```
== services/detection-py/src/store_connector/coupons.py (sha256 25be18b918f4)
generated 70, in scope 70, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 4.24..6.46 s; per-mutant timeout [60.0] s
killed 31  survived 9  timeout 0  error 0  equivalent 0  score 0.775
```

```
== services/detection-py/src/zbm_schema/coupons.py (sha256 4719cede5923)
generated 43, in scope 43, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 4.25..6.1 s; per-mutant timeout [60.0] s
killed 32  survived 8  timeout 0  error 0  equivalent 0  score 0.8
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58 (every module here is a new file in the lane, so every line is L). Notes are eng-mutation-3's reading of the code.

### src/agents/coupon_leaks.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 52 L | survived | const-tweak | `400` -> `399` <br>`const-tweak:<module>:fe9f8d4c2a` | MAX_HISTORY_DAYS 400 -> 399: a use exactly 400 days before as_of is dropped. No test places a use at exactly day 400 (the edge). |
| 126 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:entity_ids_for:47f5f5897a` | Flips the rank-suffix rule for keys whose short (24-hex) ids collide: a key alone on its long id gets a -000 suffix, and keys that collide on the long id too would share one id. Reaching it needs a sha256-prefix collision, which only the `_digest` seam can produce; no test drives the seam into this branch and checks the ids. Unreachable with real sha256 in practice; the lane decides. |
| 150 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_dedupe:bbfe49349a` | When one order carries the same code in several spellings, the LAST spelling (sorted) is kept instead of the first. No test pins which spelling the merged CouponUse keeps. |
| 170 L | survived | loop-flip | `break` -> `continue` <br>`loop-flip:_breaking_starts:2b1c9737f8` | Likely EQUIVALENT: baseline_days falls as s grows, so once it is under min_baseline_days every later s is too; `continue` only wastes iterations. |
| 206 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:_episodes:5b8fd03555` | Likely EQUIVALENT: the extra i = -1 step writes suffix[-1] (= suffix[oldest+1], the sentinel). Breaking starts need baseline_days >= min_baseline_days >= 7, so s + w <= oldest - 6 and the sentinel is never read. The lane confirms. |
| 234 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_figure:5e2fa289f2` | A computed figure of exactly $0.01 is reported as no figure. The 1-cent edge is untested. |
| 248 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:_days:13a22eeaab` | _days(1) says '1 days' and _days(0) says '0 day'. No test pins the singular wording in a finding's text. |
| 308 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:detect:81bd1337a3` | The first use placed after as_of stops the scan of every later use (all codes). No test puts a future-dated use before other uses in the input. |

### src/store_connector/coupons.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 39 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_sole_code_amounts:605e7f47ad` | A sole-code amount from $0.01 to $1.00 is dropped (None, so no figure). No test uses a discount of $1.00 or less. |
| 40 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_sole_code_amounts:599c971d20` | Likely EQUIVALENT: the branch requires exactly one discount, so `discounts[-1]` is `discounts[0]`. |
| 53 L | survived | return-falsy | `return "discount_applications_over_cap"` -> `return ''` <br>`return-falsy:_skip_reason:a07f01aa56` | An order whose discountApplications page has more (hasNextPage) is no longer left out: '' is falsy, so its first page of codes is counted as uses. No test reads an order with more discount applications than one page holds. |
| 80 L | survived | cmp-flip | `len(code) > 64` -> `(len(code) >= 64)` <br>`cmp-flip:translate_coupon_uses:5218956869` | A code of exactly 64 characters (the schema's DISCOUNT_CODE_MAX_CHARS) is refused as discount_code_format. The 64-char edge is untested. |
| 80 L | survived | const-tweak | `64` -> `65` <br>`const-tweak:translate_coupon_uses:344bc5dac4` | A 65-char code passes this check and is then refused by the schema, so it is counted under schema_refused instead of discount_code_format. No test sends a 65-char code and checks the left_out key. |
| 80 L | survived | const-tweak | `64` -> `63` <br>`const-tweak:translate_coupon_uses:a60503e35d` | A 64-char code is refused. Same untested 64-char edge. |
| 82 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:translate_coupon_uses:2c09ac125a` | A bad code stops the order's later codes from being read. No test has an order with a bad code before a good one. |
| 89 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:translate_coupon_uses:cfc5bf17a0` | The schema_refused counter is never incremented. Every field is pre-checked (code length/printable, order id, aware time), so CouponUse probably never refuses here; likely unreachable. No test reaches it. |
| 89 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:translate_coupon_uses:e2dc03a88a` | schema_refused counts 2 per refusal. Same: likely unreachable, untested. |

### src/zbm_schema/coupons.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 17 L | survived | const-tweak | `30` -> `29` <br>`const-tweak:<module>:5acdded619` | MAX_SURGE_WINDOW_DAYS 30 -> 29. The rules bound is untested at 30. |
| 18 L | survived | const-tweak | `365` -> `366` <br>`const-tweak:<module>:608eb1ff0e` | MAX_BASELINE_DAYS 365 -> 366. Untested edge. |
| 19 L | survived | const-tweak | `1000` -> `999` <br>`const-tweak:<module>:391b2d4541` | MAX_RULE_USES 1000 -> 999. Untested edge. |
| 19 L | survived | const-tweak | `1000` -> `1001` <br>`const-tweak:<module>:ccc0f12234` | MAX_RULE_USES 1000 -> 1001. Untested edge. |
| 20 L | survived | const-tweak | `100` -> `99` <br>`const-tweak:<module>:1606fc1099` | MAX_RATE_MULTIPLE 100 -> 99. Untested edge. |
| 47 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:CouponUse:d6254f8c6f` | CouponUse is no longer frozen. Nothing asserts immutability. |
| 61 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:CouponLeakRules:512b27c951` | CouponLeakRules is no longer frozen. Nothing asserts immutability (DEFAULT rules are shared). |
| 65 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:CouponLeakRules:95df2af083` | min_baseline_uses = 0 is accepted. No test sends 0 and expects a 422. |

## Reproduce

```bash
cat > /tmp/mut-l.json <<'EOF'
{
 "modules": [
  "src/agents/coupon_leaks.py",
  "src/store_connector/coupons.py",
  "src/zbm_schema/coupons.py"
 ],
 "tests": [
  "tests/test_coupon_leaks.py",
  "tests/test_lane_l_adversarial.py",
  "tests/test_lane_l_e2e.py",
  "tests/test_lane_l_fixes.py",
  "tests/test_lane_l_overlap.py",
  "tests/test_lane_l_round3.py",
  "tests/test_lane_l_support.py"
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
MUTATION=/tmp/mut-l.json /home/claude/tools/remote_test.sh eng-mutation-3-l detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
