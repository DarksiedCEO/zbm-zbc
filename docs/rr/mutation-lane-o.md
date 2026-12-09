# Mutation check: Lane O (chargeback and dispute leaks, `chargeback-leaks-v1`), lane head 6658555

Run by eng-mutation-10 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). This is the first M2 mutation test of Lane O. Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-10-o-20261209` at the lane head (claude/rr-leak-20-20261209 @ 6658555443a54c015bbe03e5b134a90edefc2361, after AEGIS round 2's fixes; AEGIS round 3 was running on the same head). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-10 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## Read first: survivors that touch coverage or money

1. **Coverage: "covered" when no non-test order's dispute list was read** (connector:146, `lists_read += 0 if node.test else 1` -> `-1 if node.test else 1`). With one or more TEST orders whose dispute list is readable and every non-test order's list unreadable, `orders_dispute_list_read` goes negative (truthy), so `coverage_entry` returns `covered: True` ("partly ...") instead of NOT COVERED. This is the exact AEGIS round 2 defect ("never yes with 0 disputes judged") coming back by another path. The r2 test `test_q2_...` has the test order UNREADABLE and a non-test order readable; no test has a READABLE test order next to only unreadable non-test lists. A negative count also reaches the ledger. **This is the one survivor that could mark the check covered when nothing was read.**
2. **A lost chargeback turned into an unread dispute** (connector:247 x2 on zero amounts, connector:234 on an unknown reason). A dispute with amount `0.00` (or a well-formed reason code the enum does not know, e.g. `NEW_REASON`) should be READ (no figure / reason `other`); under the mutants the record model refuses it and it is counted as `schema_refused`. It is still disclosed in the NOT COVERED line (not hidden silently), but a lost-without-response finding on that order disappears. No test sends a zero-amount dispute through the connector or an unknown-but-valid reason code.
3. **No survivor creates or raises a figure.** None of the 7 detector survivors changes which dispute carries a figure or its amount (all are cause wording or equivalent). The only money-adjacent ones are a `MAX_MONEY` edge (connector:247 `>` -> `>=`: an amount of exactly MAX_MONEY gets no figure, i.e. a figure is lost, not created) and the stopped-read label (connector:198, see below: records are still not kept, because the client returns an empty `by_id` on failure).

## Summary

| module | killed / total | score | survivors | likely equivalent among them |
|---|---|---|---|---|
| `src/agents/chargeback_leaks.py` | 33 / 40 (of 94 generated) | 0.825 | 7 | 2 |
| `src/store_connector/chargebacks.py` | 28 / 40 (of 173 generated) | 0.700 | 12 | 2 |
| `src/zbm_schema/chargebacks.py` | 4 / 8 (of 8 generated) | 0.500 | 4 | 1 |

The agent and connector are seeded samples (generated > 40): estimates, not a census. The schema module is a census (all 8 mutants). Timeouts 0, errors 0, PROBLEM lines 0. Total 65 / 88 killed (0.739).

Survivor themes (coverage/money first):
1. **Coverage count with test orders** (connector:146): see "Read first" 1.
2. **Disputes the connector should read but refuses** (connector:234, 247 const 0 -> -1, 247 not-remove): zero-amount disputes and unknown reason codes become `schema_refused` unread disputes. Disclosed, not hidden; a finding is lost.
3. **Stopped-read reason label** (connector:198): `read is None or read.failed` -> `and`. On a failed read the dispute is counted as `over_cap` / `not_returned` instead of `read_failed`; coverage stays NOT COVERED (it keys on `counts["read_failed"]`) and no record is kept only because `ShopifyClient.read_disputes` returns `by_id={}` on failure (shopify_client.py:383). The connector's own guard is untested; it is defence in depth.
4. **Money and SKU edges** (connector:247 `>= MAX_MONEY`, connector:261 SKU length `== SKU_MAX_CHARS`): no test at the edge.
5. **Repeated-SKU pattern constants** (connector:41, 42, 268): `REPEAT_MIN_ORDERS` 3 -> 2 lists a SKU on 2 disputed orders under the report's hard-coded "3 or more" heading; `MAX_REPEAT_ROWS` 10 -> 11 unpinned; `repeat_skus_more` becomes -1 when fewer than 10 rows (the report's `_count` hides negatives, the snapshot and ledger show -1). Counts only, no dollar figure.
6. **Cause wording not pinned** (agents:162, 187, 188, 197, 200): the no-amount cause loses its rule sentence; the "shipped without a tracking number" sentence can be added to tracked orders or dropped from untracked ones; "and 0 more" / "and -1 more"; a dispute due TODAY is not named as still needing a response. Text only, no figure; 187/188 would put a false statement in the client report.
7. **Date slack in the record model** (schema:93 x3): the one-day slack on `evidence_sent_on` / `finalized_on` before `initiated_at` is not tested at its edge (0, 1 or 2 days). A refused record is disclosed as `schema_refused`.
8. **Likely equivalent** (5): agents:79 (only a tzinfo whose `utcoffset()` returns None differs), agents:96 (None amount sorts last either way, amounts are positive), connector:133 x2 (`without_exact_amount` / `inr_untracked` initial values are overwritten by `_tally`), schema:72 (`frozen`).

## How it was run

- GitHub Actions run 48298390252 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48298390252). 30 mutate jobs + mutation-merge succeeded; test and code-harness (harness-2) were skipped as designed in mutation mode; secret-scan passed. The mutation-merge job (job 148284475165) checked that the shards together ran exactly the seeded selection (no problems). Results were read from its log (`gh run view --job 148284475165 --log`); `gh run download` is blocked by the proxy (artifact host refused).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files and the fixture modules they import:
  `tests/test_chargeback_leaks.py`, `tests/test_chargeback_leaks_tester.py`, `tests/test_lane_o_aegis_r1.py`, `tests/test_lane_o_aegis_r2.py`, `tests/_chargeback_fixtures.py`, `tests/_store_fakes.py` (the two fixture modules hold no tests; `conftest.py` loads on its own). Local baseline of that command at 6658555: 135 passed in 10 s.
- Deselected (known Q-A1/Q-O1, failing on main without any mutant; it is not in the selected files, so this is a no-op kept for parity):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline) = 60 s everywhere (baselines 2-3 s). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Not mutated: the lane's edits to existing files (`src/api.py`, `src/request_limits.py`, `src/rr_report.py`, `src/store_connector/config.py`, `service.py`, `shopify_client.py`, `shopify_models.py`, `src/zbm_schema/__init__.py`). The three mutated modules are the lane's new files.

## Raw counts

```
== services/detection-py/src/agents/chargeback_leaks.py (sha256 4cf468b557d1)
   generated 94, in scope 94, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 2.15..2.98 s; per-mutant timeout [60.0] s
   killed 33  survived 7  timeout 0  error 0  equivalent 0  score 0.825
```

```
== services/detection-py/src/store_connector/chargebacks.py (sha256 108b7ba7ad78)
   generated 173, in scope 173, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 2.36..3.02 s; per-mutant timeout [60.0] s
   killed 28  survived 12  timeout 0  error 0  equivalent 0  score 0.7
```

```
== services/detection-py/src/zbm_schema/chargebacks.py (sha256 6b32cabe2ae5)
   generated 8, in scope 8, selected 8 (cap 40, seed 1), ran 8 over 10/10 complete shards
   baseline 2.43..3.05 s; per-mutant timeout [60.0] s
   killed 4  survived 4  timeout 0  error 0  equivalent 0  score 0.5
```

## Survivors

"L" = the line is in the lane's diff against 87e98a58 (all three modules are new files in the lane, so every line is L). Notes are eng-mutation-10's reading of the code at 6658555.

### src/agents/chargeback_leaks.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 79 L | survived | bool-flip | `as_of.tzinfo is None or as_of.utcoffset() is None` -> `(as_of.tzinfo is None and as_of.utcoffset() is None)` <br>`bool-flip:detect:b909c52fc0` | Likely EQUIVALENT: a naive datetime has both None, so it still raises. Only a custom tzinfo whose `utcoffset()` returns None differs; no caller builds one. |
| 96 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_sort_key:64e31d061b` | Likely EQUIVALENT: a dispute with no USD amount sorts with key 0 (original) or +1 (mutant); every real amount is PositiveMoney, so its key is negative and the amount-less dispute sorts last either way. |
| 162 L | survived | return-falsy | `return {"cb_refunded_and_lost": ..., "cb_inr_untracked": ..., "cb_lost_uncontested": ...}[rule]` -> `return ''` <br>`return-falsy:_rule_sentence:96cfd55fc3` | The `cb_lost_no_amount` cause reads "Chargeback X (reason) was ; its amount is not readable US dollars". Tests check the methodology id and the missing figure, not the rule sentence in the cause. Text only. |
| 187 L | survived | bool-flip | `rule in ("cb_response_due", "cb_response_overdue") and d.reason == PRODUCT_NOT_RECEIVED and d.fulfilment == UNTRACKED` -> `(... or ... or ...)` <br>`bool-flip:_cause:893180d737` | "The order was shipped without a tracking number." is added to every open-dispute finding and to any finding on an untracked or item-not-received dispute, tracked or not. No test asserts the sentence is ABSENT on a tracked order. A false statement in the client report; no figure. |
| 188 L | survived | cmp-flip | `d.fulfilment == Fulfilment.UNTRACKED` -> `(d.fulfilment != Fulfilment.UNTRACKED)` <br>`cmp-flip:_cause:6e2bfacaa4` | Same sentence, inverted: an open item-not-received dispute on a tracked order says "shipped without a tracking number", an untracked one does not. No test pins the sentence for open item-not-received disputes either way. |
| 197 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_cause:c1b31f3dac` | With 1 or 2 other disputes the cause adds " and -1 more" / " and 0 more". Tests check the other disputes are named, not the exact tail. Text only. |
| 200 L | survived | cmp-flip | `r.evidence_due_by >= today` -> `(r.evidence_due_by > today)` <br>`cmp-flip:_cause:ffe0bb6b3f` | A second dispute on a lost-chargeback order whose response is due TODAY is no longer named ("still needs a response by ..."). No test puts the other dispute's due date on as_of's UTC date. Text only; the dispute still appears among "Other disputes". |

### src/store_connector/chargebacks.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 41 L | survived | const-tweak | `3` -> `2` <br>`const-tweak:<module>:033db91bee` | `REPEAT_MIN_ORDERS` not pinned at its edge: a SKU on exactly 2 disputed orders is listed, under rr_report's hard-coded "Items on 3 or more disputed orders" heading. No test has a SKU on 2 disputed orders. Count only. |
| 42 L | survived | const-tweak | `10` -> `11` <br>`const-tweak:<module>:e66be7603b` | `MAX_REPEAT_ROWS` not pinned: no test has more than 10 repeated SKUs. |
| 133 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:translate_disputes:527f2c0952` | Likely EQUIVALENT: an initial value in the `counts` dict on line 133 (`without_exact_amount` / `inr_untracked`); `_tally` overwrites both before return. |
| 133 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:translate_disputes:5643facaf4` | Likely EQUIVALENT: same, the other of the two. |
| 146 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:translate_disputes:7b5579aeac` | **COVERAGE.** A readable TEST order subtracts one from `orders_dispute_list_read`. With every non-test list unreadable, the count is negative (truthy) and `coverage_entry` says covered ("partly") instead of NOT COVERED: "yes" with nothing judged, the AEGIS round 2 defect. No test pairs a readable test order with only unreadable non-test lists (r2 `test_q2` has the reverse). |
| 198 L | survived | bool-flip | `read is None or read.failed` -> `(read is None and read.failed)` <br>`bool-flip:_record:cbd6835a68` | On a stopped read the unread reason becomes `over_cap` / `not_returned` instead of `read_failed`. Records are still not kept, but only because `read_disputes` returns `by_id={}` on failure (shopify_client.py:383); coverage stays NOT COVERED via `counts["read_failed"]`. No test asserts `unread == {"read_failed": n}` after a stopped read. (`read is None` with a readable id cannot reach this line: no id asked means no recognised id.) |
| 234 L | survived | return-none | `return DisputeReason.OTHER` -> `return None` <br>`return-none:_reason:689a8f7905` | A well-formed but unknown reason code (e.g. `NEW_REASON`, allowed by `_ENUM_TEXT`) should read as `other`; the mutant makes the record model refuse it (`schema_refused`, disclosed as unread). No test sends an unknown-but-valid reason. A lost chargeback with such a reason would lose its finding. |
| 247 L | survived | cmp-flip | `value > MAX_MONEY` -> `(value >= MAX_MONEY)` <br>`cmp-flip:_usd:77c2420bb1` | An amount (or refund total) of exactly MAX_MONEY reads as "no USD amount". No test at the money ceiling. Loses a figure; never creates one. |
| 247 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_usd:fb81d3662d` | A dispute amount of `0.00` is returned as 0.00 instead of None; PositiveMoney refuses it, so the dispute becomes `schema_refused` (unread, disclosed) instead of a read dispute with no amount. No connector test has a zero dispute amount (the only `"0.00"` amount test, test_chargeback_leaks.py:462, posts straight to the detect route). |
| 247 L | survived | not-remove | `not allow_zero` -> `(allow_zero)` <br>`not-remove:_usd:e88671782c` | Same zero-amount dispute -> `schema_refused`; also a 0.00 refund total reads as None, which CB-2 treats the same as zero (it needs > 0). Same gap. |
| 261 L | survived | cmp-flip | `len(li.sku.strip()) <= SKU_MAX_CHARS` -> `(len(li.sku.strip()) < SKU_MAX_CHARS)` <br>`cmp-flip:_order_skus:6d6822ad4c` | A SKU of exactly `SKU_MAX_CHARS` is left out of the repeat pattern. No test at the edge. Count only. |
| 268 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_repeat_skus:0e8160ac1f` | `repeat_skus_more` becomes -1 whenever there are fewer than 10 repeated SKUs. The report's `_count` turns negatives into 0, so the markdown is unchanged; the snapshot and ledger counts show -1. No test asserts `repeat_skus_more == 0`. |

### src/zbm_schema/chargebacks.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 72 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:DisputeRecord:649f3ac309` | Likely EQUIVALENT: `DisputeRecord` is no longer frozen. Nothing assigns to a record; nothing asserts immutability. |
| 93 L | survived | cmp-flip | `value < start - timedelta(days=1)` -> `(value <= start - timedelta(days=1))` <br>`cmp-flip:DisputeRecord._dates_in_order:cf2fc063a4` | A sent/finalized date exactly one day before the initiated date is refused. No test on the one-day edge. A refused record is disclosed as `schema_refused`. |
| 93 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:DisputeRecord._dates_in_order:1577a449ca` | Two days of slack: a date two days early is accepted. No test of a date two days before initiation (the tests' "before" case is further out). |
| 93 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:DisputeRecord._dates_in_order:6e879a73e2` | No slack: a date one day early (a zone difference) is refused. No test of the one-day zone slack. |

## Reproduce

```bash
cat > /tmp/mut-10-o.json <<'EOF'
{
 "modules": [
  "src/agents/chargeback_leaks.py",
  "src/store_connector/chargebacks.py",
  "src/zbm_schema/chargebacks.py"
 ],
 "tests": [
  "tests/test_chargeback_leaks.py",
  "tests/test_chargeback_leaks_tester.py",
  "tests/test_lane_o_aegis_r1.py",
  "tests/test_lane_o_aegis_r2.py",
  "tests/_chargeback_fixtures.py",
  "tests/_store_fakes.py"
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
MUTATION=/tmp/mut-10-o.json /home/claude/tools/remote_test.sh eng-mutation-10-o detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
