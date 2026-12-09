# Mutation check: Lane N (shipping-fee and FX fee leaks), lane head e84fbb3

Run by eng-mutation-6 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-6-n-20261209` at the lane head (claude/rr-leak-10-20261208 @ e84fbb3e85559cde46565adaefd038b1e1c5def2, after the lane's 3 AEGIS rounds). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-6 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## Summary

| module | killed / total | score | survivors | likely equivalent among them |
|---|---|---|---|---|
| `src/agents/shipping_fee_leaks.py` | 32 / 40 (of 107 generated) | 0.800 | 8 | 4 |
| `src/store_connector/shipping_fee.py` | 32 / 40 (of 72 generated) | 0.800 | 8 | 2 |
| `src/zbm_schema/shipping_fee.py` | 23 / 40 (of 81 generated) | 0.575 | 17 | 4 |

All three are seeded samples (generated > 40): estimates, not a census. Timeouts 0, errors 0, PROBLEM lines 0.

Survivor themes:
1. **Rule ordering when one hit has no figure** (agents:298, 2 mutants). No test has an order that matches SF-2 with no dollar figure (free rate, no standard rate) and also SF-1, so the "first rule WITH a figure leads" sort is unchecked. This is the only survivor where a real finding's figure would change.
2. **Paged line items in the connector** (connector:62, 63, 142 x2). No test reads an order whose `lineItems.pageInfo.hasNextPage` is true through the connector, and none asserts `orders_lines_incomplete`.
3. **Duplicate order in the middle of a read** (connector:129). `continue` -> `break` survives: the only duplicate test puts the copy last.
4. **Schema bounds and consistency checks never hit directly** (schema:20, 23, 25 x2, 77, 78, 90, 95, 110, 157): limits and validator raises with no test at the edge, including two real validators (`lines_complete` false with non-zero totals; two reference rates for one currency and date).
5. **Defaults not pinned** (schema:143, 148 x2): `threshold_min_orders` 3 and `fx_min_loss_bps` 200.
6. **Money-range edges** (agents:203, 245; connector:74): `== MAX_MONEY` exactly, untested.
7. **Likely equivalent** (10): dataclass/model `frozen` flags, a `return None` vs `return False` in a filter, a loss gate that the positive minimum re-checks, regex-bounded `max_length`s, an exception's args, a currency check `_usd` repeats.

## How it was run

- GitHub Actions run 48290467788 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48290467788). 30 mutate jobs + mutation-merge succeeded; test and code-harness (harness-2) were skipped as designed in mutation mode. The mutation-merge job (job 148258611510) checked that the shards together ran exactly the seeded selection (no problems). Results were read from its log (`gh run view --job 148258611510 --log`); `gh run download` is blocked by the proxy (artifact host refused).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_shipping_fee_leaks.py`, `tests/test_lane_n_adversarial.py`, `tests/test_lane_n_e2e.py`, `tests/test_lane_n_minimums_after_cap.py`, `tests/test_lane_n_money_moved.py`, `tests/test_lane_n_switch_off.py`.
- Deselected (known Q-A1/Q-N1, failing on main without any mutant; it is not in the selected files, so this is a no-op kept for parity):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Not mutated: the lane's edits to existing files (`src/api.py`, `src/rr_report.py`, `src/store_connector/config.py`, `service.py`, `shopify_client.py`, `shopify_models.py`, `src/zbm_schema/__init__.py`, `limits.py`). The three mutated modules are the lane's new files.

## Raw counts

```
== services/detection-py/src/agents/shipping_fee_leaks.py (sha256 64e07c075b6e)
   generated 107, in scope 107, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 30.22..46.63 s; per-mutant timeout [151.1, 154.05, 154.15, 155.5, 156.5, 156.95, 208.8, 223.4, 225.65, 233.15] s
   killed 32  survived 8  timeout 0  error 0  equivalent 0  score 0.8
```

```
== services/detection-py/src/store_connector/shipping_fee.py (sha256 ff0207cd5ed0)
   generated 72, in scope 72, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 29.13..45.06 s; per-mutant timeout [145.65, 151.4, 151.85, 153.6, 156.6, 203.75, 209.8, 222.6, 224.15, 225.3] s
   killed 32  survived 8  timeout 0  error 0  equivalent 0  score 0.8
```

```
== services/detection-py/src/zbm_schema/shipping_fee.py (sha256 dca28f687943)
   generated 81, in scope 81, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 30.76..46.58 s; per-mutant timeout [153.8, 154.2, 156.5, 157.1, 160.35, 167.1, 171.7, 205.5, 225.7, 232.9] s
   killed 23  survived 17  timeout 0  error 0  equivalent 0  score 0.575
```

(Timeouts rounded to 2 decimals from the log's float text.)

## Survivors

"L" = the line is in the lane's diff against 87e98a58 (all three modules are new files in the lane, so every line is L). Notes are eng-mutation-6's reading of the code at e84fbb3.

### src/agents/shipping_fee_leaks.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 80 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_Hit:b908b430b1` | Likely EQUIVALENT: `_Hit` is no longer frozen. It is internal and never assigned to; nothing asserts immutability. |
| 117 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_Capped:8de2e85b8d` | Likely EQUIVALENT: same, for `_Capped`. |
| 185 L | survived | return-none | `return False` -> `return None` <br>`return-none:_threshold_candidate:b2bf651c98` | Likely EQUIVALENT: the only caller uses it as a list-comprehension filter, where None and False are both falsy. |
| 203 L | survived | cmp-flip | `0 < waived <= MAX_MONEY` -> `(0 < waived < MAX_MONEY)` <br>`cmp-flip:_threshold_hit:2a04ba568b` | SF-2 with waived shipping of exactly MAX_MONEY falls to the standard-rate / no-figure branch. No test puts waived shipping at the money ceiling. |
| 245 L | survived | cmp-flip | `raw > MAX_MONEY` -> `(raw >= MAX_MONEY)` <br>`cmp-flip:_fx_hit:2b0e5fa5ba` | SF-4 drops an order whose presentment total x rate is exactly MAX_MONEY. No test at that edge. |
| 249 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_fx_hit:0c7ba76cda` | Likely EQUIVALENT: a loss in (-1, 0] now reaches the cap and the minimums, and `cap.amount <= fx_min_loss_usd` (PositiveMoney, > 0) still returns None. |
| 298 L | survived | stmt-delete | `hits.sort(key=lambda h: h.finding.recoverable_value is None)` -> `pass` <br>`stmt-delete:detect:14d5f56b1a` | Test gap. The sort only matters when an SF-2 hit with NO figure (free rate, no `standard_shipping_usd`) is on the same order as an SF-1 hit (a rate code that is on the floor list with original price 0.00 < floor). SF-2 and SF-4 cannot both match (SF-2 is USD only). No test builds that order, so the finding could lead with the no-figure SF-2 and drop SF-1's figure unnoticed. |
| 298 L | survived | cmp-flip | `h.finding.recoverable_value is None` -> `(h.finding.recoverable_value is not None)` <br>`cmp-flip:detect:168e60f41c` | Same gap: inverting the key puts figured hits last only when the order mixes a no-figure hit with a figured one. |

### src/store_connector/shipping_fee.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 48 L | survived | stmt-delete | `super().__init__(reason)` -> `pass` <br>`stmt-delete:_LeftOut.__init__:280a19edbb` | Likely EQUIVALENT: only `e.args` / `str(e)` change; callers read `e.reason`, which is set on the next line. |
| 62 L | survived | const-tweak | `False` -> `True` <br>`const-tweak:_line_totals:123d13dd46` | An order whose line items span more than one page is recorded as `lines_complete=True` with all-zero totals. No finding changes (units 0 stop SF-2), but `orders_lines_incomplete` under-counts. No test reads an order with `lineItems.pageInfo.hasNextPage: true` through the connector (the fixtures have no such option). |
| 63 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_line_totals:5340dda327` | Same gap: a non-zero unit count in the incomplete branch makes the schema refuse the record (`lines_complete` false with non-zero totals, or units_kept > units_ordered), so the order is left out as `schema_refused` instead of kept and counted as lines-incomplete. Untested. |
| 74 L | survived | cmp-flip | `max(item, discounts, kept) > MAX_MONEY` -> `(... >= MAX_MONEY)` <br>`cmp-flip:_line_totals:2977546943` | Line totals of exactly MAX_MONEY are left out as `money_out_of_range`. No test at the edge. |
| 93 L | survived | raise-remove | `raise _LeftOut("money_format_or_currency")` -> `pass` <br>`raise-remove:_record:9adec3f8f8` | Likely EQUIVALENT in outcome: with a non-USD shop currency, `_money` -> `translate._usd` refuses non-USD shop money with the same reason. It differs only if Shopify sent a non-USD `currencyCode` with USD shop-money amounts (inconsistent data). |
| 129 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:translate_shipping_fee:fbea4762f5` | A second copy of an order would stop the read: every later order is silently dropped. The only duplicate test (`test_translation_leaves_out_and_counts_what_it_cannot_read_exactly`) puts the copy last. |
| 142 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:translate_shipping_fee:3e9cc96356` | `orders_lines_incomplete` doubles. No test has a lines-incomplete record, so the count is always 0 either way (theme 2). |
| 142 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:translate_shipping_fee:9206eece0b` | `orders_lines_incomplete` is always 0. Same gap. |

### src/zbm_schema/shipping_fee.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 20 L | survived | const-tweak | `5` -> `6` <br>`const-tweak:<module>:ef7c7b5be0` | MAX_SHIPPING_LINES 5 -> 6. The connector pages 5 shipping lines, and no test builds a record with 6 directly or checks request sizing at this bound. |
| 23 L | survived | const-tweak | `50` -> `49` <br>`const-tweak:<module>:fc4144a3ce` | MAX_FLOORS 50 -> 49. No test configures 50 floors. |
| 25 L | survived | const-tweak | `1_000_000` -> `1000001` <br>`const-tweak:<module>:464eda60c1` | MAX_RULE_COUNT (threshold_min_orders upper bound) not tested at the edge. |
| 25 L | survived | const-tweak | `1_000_000` -> `999999` <br>`const-tweak:<module>:65f655fb49` | Same. |
| 51 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_Frozen:4f374ec81d` | Records and rules are no longer frozen. Nothing asserts immutability (no assignment is attempted). Not strictly equivalent (frozen pydantic models are hashable), but no code path hashes them. |
| 77 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:ShipFeeOrderRecord:f961b7a864` | `units_ordered` accepts -1. No test feeds a negative unit count (the connector bounds Shopify quantities upstream). |
| 78 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:ShipFeeOrderRecord:b3a8e6dd74` | `units_kept` accepts -1. Same. |
| 82 L | survived | const-tweak | `3` -> `4` <br>`const-tweak:ShipFeeOrderRecord:ecbf90693f` | Likely EQUIVALENT: `presentment_currency` max_length 3 -> 4, but CURRENCY_PATTERN `^[A-Z]{3}$` already fixes the length. |
| 90 L | survived | raise-remove | `raise ValueError("line totals must be zero when lines_complete is false")` -> `pass` <br>`raise-remove:ShipFeeOrderRecord._consistent:719ffea3fa` | A record with `lines_complete=False` and non-zero totals is accepted. The adversarial case at test_lane_n_adversarial.py:140 builds a lines-incomplete record with all zeros only; no test builds the inconsistent one. |
| 95 L | survived | bool-flip | `kept > item or discounts > item` -> `(kept > item and discounts > item)` <br>`bool-flip:ShipFeeOrderRecord._consistent:3b544828d9` | The validator only refuses when BOTH exceed the item value. No test has exactly one of kept value / line discounts above the item value. |
| 110 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:RateFloor:25fc0b7178` | RateFloor code min_length 1 -> 2: a one-character rate code is refused. No test uses a 1-char code (or an empty one). |
| 118 L | survived | const-tweak | `10` -> `11` <br>`const-tweak:ReferenceRate:5e0d96b5ee` | Likely EQUIVALENT: DATE_PATTERN `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` is exactly 10 characters. |
| 119 L | survived | const-tweak | `17` -> `18` <br>`const-tweak:ReferenceRate:541a8bf14e` | Likely EQUIVALENT: FX_RATE_PATTERN `^(0\|[1-9][0-9]{0,5})\.[0-9]{1,10}$` matches at most 6 + 1 + 10 = 17 characters. |
| 143 L | survived | const-tweak | `3` -> `2` <br>`const-tweak:ShippingFeeRules:ad5a046ec7` | Default `threshold_min_orders` 3 -> 2. The tests set it explicitly or use 3+ orders; no test pins the default (e.g. 2 gamed orders with default rules give no finding). |
| 148 L | survived | const-tweak | `200` -> `201` <br>`const-tweak:ShippingFeeRules:0d8261bca2` | Default `fx_min_loss_bps` 200 not pinned at its edge. The SN-2 boundary test is a strict xfail sitting on the 1.00 dollar minimum too, so it cannot see a 1 bps move. |
| 148 L | survived | const-tweak | `200` -> `199` <br>`const-tweak:ShippingFeeRules:f2a0b9c369` | Same. |
| 157 L | survived | raise-remove | `raise ValueError("a currency has two reference rates on one date")` -> `pass` <br>`raise-remove:ShippingFeeRules._unique_keys:666664147a` | Two reference rates for one currency and date are accepted; `detect` then silently keeps the last one. No Lane N test builds duplicate keys (the sibling duplicate-floor raise was not in the sample; a grep finds no test for it either). |

## Reproduce

```bash
cat > /tmp/mut-6-n.json <<'EOF'
{
 "modules": [
  "src/agents/shipping_fee_leaks.py",
  "src/store_connector/shipping_fee.py",
  "src/zbm_schema/shipping_fee.py"
 ],
 "tests": [
  "tests/test_shipping_fee_leaks.py",
  "tests/test_lane_n_adversarial.py",
  "tests/test_lane_n_e2e.py",
  "tests/test_lane_n_minimums_after_cap.py",
  "tests/test_lane_n_money_moved.py",
  "tests/test_lane_n_switch_off.py"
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
MUTATION=/tmp/mut-6-n.json /home/claude/tools/remote_test.sh eng-mutation-6-n detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
