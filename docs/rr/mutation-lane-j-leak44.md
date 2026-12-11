# Mutation run: Lane J after AEGIS red team @d8dbb47 (eng-leak-44, Dec 11 2026, fix round 3 of 3)

All three modules touch money (R1 figures and their caps; money credited per refund line; the per-line adjustment
amounts the schema carries), so the bar is **0.80 raw** for each (day brief Dec 11). `zbm_schema/refunds.py` is
measured this round (the previous round left it out; rt-mutagen measured it at 0.714 on d8dbb47's changed lines).

Harness: Lane M's `devtools/mutation_harness.py` through `remote_test.sh` (lanes.yml "mutation" mode, GitHub
runners): a seeded SAMPLE, cap 40 per module, seed 1, 12 shards, timeout max(60 s, 5 x baseline), copy `docs`,
deselect `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. **Changed lines:** the three modules
are new files on this lane (`git diff --name-status 87e98a58..HEAD`: `A`), so every line is a changed line and the
whole-module sample is the changed-line sample against main. Not a census. Read from the mutation-merge job log
(the artifact host is blocked by the proxy).

Tests (12 files): `test_lane_j_leak44.py` (new), `test_lane_j_leak42.py`, `test_lane_j_leak42_client.py`,
`test_refund_anomalies.py`, `test_lane_j_e2e.py`, `test_lane_j_adversarial.py`, `test_lane_j_support.py`,
`test_lane_j_mutation_kills.py`, `test_lane_j_refund_lines.py`, `test_lane_j_rq4_customer.py`,
`test_store_connector.py`, `test_body_limits.py`.

| module (sha256 prefix at the final run) | run 48873668819 @ 3b65e21 | run 48876905021 @ 0c53262 | **run 48879894775 @ 6cb8e0a** | equivalence-adjusted |
|---|---|---|---|---|
| src/agents/refund_anomalies.py (e9bdc56b023c) | 36/40, 0.900 | 38/40, 0.950 | **39/40, 0.975** | 39/39, 1.000 |
| src/store_connector/refunds.py (a74cce28a627) | 36/40, 0.900 | 39/40, 0.975 | **39/40, 0.975** | 39/39, 1.000 |
| src/zbm_schema/refunds.py (fd4182a44f4d) | 32/40, 0.800 | 38/40, 0.950 | **38/40, 0.950** | 38/38, 1.000 |

Between the runs only tests changed, except the connector's coverage count at 0c53262 (computed before the counts
dict; same bytes). The agent and schema sources are byte-identical across all three runs.

## Survivors judged equivalent (no test can tell them apart)

- `refund_anomalies.py:578` `amount > 0` -> `amount > -1` (customer cap): with `amount == 0`,
  `min(0, _figure_without(...) >= 0) == 0`, the value it already has.
- `store_connector/refunds.py:66` `super().__init__(reason)` deleted: the reason travels in `self.reason` (as the
  leak-40 and leak-42 runs).
- `zbm_schema/refunds.py:24` `CustomerKey` `min_length` / `max_length` `76` -> `75` or `77`: the pattern
  `^hmac-sha256-[0-9a-f]{64}$` already fixes the length at 76, so no value is accepted or refused differently (the
  lengths are kept because `request_limits` sizes the route body from `max_length`; at 77 the 40 MiB limit is
  unchanged, `test_body_limits.py`).

## Survivors killed this round (test added, then the run above)

| run | survivor | kill |
|---|---|---|
| 48873668819 | agent `:211` `refunded_usd <= 0` -> `<= 1` | `test_r2_one_dollar_refund_above_the_total_is_a_finding` |
| 48873668819 | agent `:227` `excess > 0` -> `> -1` | `test_r2_excess_below_a_cent_is_no_finding` |
| 48873668819 | connector `:204` raise-remove (non-USD refund total) | `test_connector_non_usd_refund_total_is_left_out_as_money_format` |
| 48873668819 | connector `:227` raise-remove (record refused) | `test_connector_record_the_schema_refuses_is_left_out_not_raised` (defence: not reachable from a parsed node) |
| 48873668819 | connector `:270` `"orders_refunded_lines_not_read": 0` placeholder | removed (the count is computed before the dict) |
| 48873668819 | schema `:33` `MAX_RULE_PERCENT`, `:217` rules frozen, `:225`/`:226`/`:233`/`:236` rule bounds | `test_rule_bounds_are_exact` (every field, both ends), `test_rules_are_frozen` |
| 48876905021 | agent `:346` `sum(credited.values(), Fraction(0))` -> `Fraction(-1)` (under this planted mutant only, a single-SKU credit above the order's refund by under $1 would escape the cap; see the correction below) | `test_a_single_sku_credit_above_the_order_refund_by_under_a_dollar_is_capped` |

**Correction (eng-leak-47, Dec 11 2026; AEGIS rt-counterfeit @bd3bd3e, out-of-class finding at agent `:346`):** no
money gap existed in the source. Line 346 and all of `_attribute` / `_order_cap` are byte-identical between d8dbb47
and bd3bd3e, the change at 6cb8e0a is a test only, and that test passes against d8dbb47's source: the cap held
before. The "<$1 escape" was the planted mutant's behaviour, which the test now kills. Any report of this round
that calls it a real money gap found and fixed (including the 14:00 PT coordinator log entry, written from this
round's hand-back) is wrong; the commit message of 6cb8e0a describes the mutant, not the source.

## rt-mutagen's d8dbb47 survivors, re-planted on this head by content

`/home/claude/scratch-leak44/replant.py` (outside the repo): the d8dbb47 line text located on the head, the same
column splice, `tests/test_lane_j_leak44.py` run against it (one targeted file).

| id | d8dbb47 site | on this head | result |
|---|---|---|---|
| M006a | `_adjusted_by_sku` `<= 0` -> `< 0` | `refund_anomalies.py:364` | KILLED (`test_m006a_explicit_zero_adjustment_is_not_called_unrecorded`) |
| M017 (+ r1 M015, M017) | tie tuple `(hit, value, -units)` | line rewritten (the tie-break compares figures) | gone; the new tie-break is in the sample above, pinned by the property test and three direction shapes |
| M015 (fresh) | `hit < 2` -> `< 1` | `:481` | KILLED (`test_most_refunded_units_decides_before_any_figure`) |
| M023 | `compact: bool = False` -> `True` | `:512` | KILLED (`test_m023_left_out_wording_is_pinned`) |
| M042, M044 | connector `>` -> `>=` at MAX_MONEY | `store_connector/refunds.py:127` | KILLED (`test_m042_m044_sums_exactly_max_money_are_kept`) |
| M063 | `LineAdjustment` `frozen=True` -> `False` | `zbm_schema/refunds.py:115` (planted by hand: the line text occurs 4 times) | KILLED (`test_line_adjustment_bounds_and_frozen`) |
| M065, M066, M067 | `le=MAX_LINES - 1` -> `+ 1` / `- 2` / `- 0` | `:117` | KILLED (`test_line_adjustment_bounds_and_frozen`, `test_m066_fifty_line_order_with_an_adjustment_on_its_last_line_is_accepted`) |
| M007, M008, M010 | `_adjusted_by_sku` 'not recorded' set (`and`->`or`, `>`->`>=`, `or 0`->`or 1`) | `:377` | survive (equivalent, as rt-mutagen judged): the set is looked up only for SKUs already in the order's refunded set, which a line with units or money off already put there |
| M022 | `*` -> `/` in `_not_attributable_text`'s signature | `:512` | survive (equivalent): every caller passes keywords |
| M033 | `0 < t.value` -> `0 <= t.value` | `:574` | survive (equivalent): value 0 gives figure 0 either way |

## Reproduce

```bash
MUTATION=/home/claude/scratch-leak44/mut-j44.json /home/claude/tools/remote_test.sh eng-leak-44 detection-py
```
