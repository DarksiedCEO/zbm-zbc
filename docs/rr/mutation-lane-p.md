# Mutation check: Lane P (Amazon FBA reimbursements), lane head 3c25f95

Run by eng-mutation-9 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). This is the first M2 run on Lane P. Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-9-p-20261209` at the lane head (claude/rr-leak-22-20261209 @ 3c25f95c8fe5a5c3d70c4c4294b13a678903f6d7, after AEGIS rounds 1 and 2; round 3 was running against the same head). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-9 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## Summary

| module | killed / total | score | survivors | likely equivalent among them |
|---|---|---|---|---|
| `src/agents/fba_reimbursement.py` | 29 / 40 (of 289 generated) | 0.725 | 11 | 4 |
| `src/agents/_fba_rows.py` | 29 / 40 (of 134 generated) | 0.725 | 11 | 0 |
| `src/zbm_schema/fba.py` | 15 / 40 (of 46 generated) | 0.375 | 25 | 7 |

All three are seeded samples (generated > 40): estimates, not a census (`zbm_schema/fba.py` is close to one: 40 of 46). Timeouts 0, errors 0, PROBLEM lines 0.

### Money check: can a survivor let a figure exceed money that moved?

No survivor lets a P1 or P2 figure exceed the money that moved (P1's amount per unit, P2's refunded principal). Two survivors do change money:

- **MUT-P-12, `_fba_rows.py:261` `cash == 0` -> `cash == (-1)`: RAISES a P3 figure.** The parser stops refusing a reimbursement row that carries money but no cash unit. A reversal of that shape (0 cash, 1 inventory, $10.00) is then netted: it takes $10.00 off "money Amazon kept" and no cash unit, so P3's shortfall grows by $10.00. Probe on this head, outside the lane tree: R-1001 2 cash units, $20.00; reversal R-1002 0 cash, 1 inventory, $10.00; recorded value $15.00 manufacturing cost. Lane code: the reimbursements report is partial and P3 is NOT COVERED ("money reimbursed for no cash unit"). Mutant: P3 covered, finding **$20.00** (the same file without the reversal gives $10.00). The extra $10.00 comes from a row the spec says cannot be read. P3's figure is the merchant's recorded value, so it is never bounded by money that moved. The mutant makes it larger than the readable rows support. No Lane P test sends a money-only reversal (or a money-only row of any kind) as an input the parser must refuse.
- **MUT-P-30, `zbm_schema/fba.py:139` `return_before_refund_days` `ge=0` -> `ge=-1`.** A client may then send -1, and P2 judges refunds made up to a day before the returns report starts. A return received before that start is invisible, so P2 can report a refund that WAS returned. The figure stays at most the refunded principal, which is money that moved, but the finding itself can be false. No test sends a negative value (nor 0, see MUT-P-31).

Mutants that only hide money (an under-claim, never an over-claim): `fba_reimbursement.py:563` (`continue` -> `break`: after one reimbursement beyond the money range, P3 stops and every later reimbursement is dropped, while the coverage still says P3 ran), and `:307` / `:477` (a window of exactly zero length goes NOT COVERED).

Coverage honesty (no money, but against the lane's "a rule that did not run is never shown as clean"): `zbm_schema/fba.py:146` (`value_bases` may be empty, so P3 shows "covered" while comparing nothing). Two survivors make a bad row crash the request instead of being refused: `_fba_rows.py:287` (a 0-unit refund line -> `decimal.DivisionByZero` in `_Pair.split`/`share`) and `:298` (an unknown recorded-value basis -> `UnboundLocalError`). Both were confirmed by probe.

### Survivor themes (money-relevant first)

1. **Row refusals no test hits** (rows:259, 260, 261, 276, 278, 287, 298, 300). The parser refuses reimbursements with 0 units, money with no cash unit, returns or refunds of 0 units, a returns row whose FNSKU is not an identifier, an unknown value basis, and a recorded value of 0.00. No Lane P test sends any of these. One of them raises a P3 figure (261). Two turn a refused row into a crash (287, 298). The rest turn a partial report (rules NOT COVERED) into a usable one.
2. **Rule bounds the client can set** (schema:134, 136 x2, 139 x2, 146). Lower and upper limits on the waiting periods and `value_bases` are not tested at their edges. 139 allows a false P2 finding. 146 allows an empty P3 comparison shown as covered.
3. **P3 loop and gate** (agents:551, 563). A reimbursement beyond the money range stops P3 for every later one (563). A reimbursement with no cash unit left is counted in `left_out` (551; counts only).
4. **Boundary windows** (agents:307, 477). The files cover exactly the waiting period (cutoff == start).
5. **No-figure wording** (agents:295, 517, 533 `<= 0` -> `< 0`). The reason text on a no-figure finding is not asserted for a $0.00 refund, a $0.00 reimbursement or a refund of exactly MAX_MONEY. Only text changes.
6. **Envelope limits never hit at the edge** (schema:39, 40, 41, 42, 43 x2, 44 x2, 45 x2, 84, 88). Cell length limits, declared rows, rule-day ceiling, a negative `row_count`, and a zero-length report period. These size the request and decide 422 versus a partial report. No figure changes.
7. **Coverage text** (rows:32 x2, 180). How many refusal reasons are shown, and the "all N rows read" line.
8. **Likely equivalent** (11): an unused constant (`MAX_FBA_ROWS` x2), pydantic `frozen` flags (x5), a redundant division guard, the `amount` placeholder of a reimbursement whose money is unknown, a no-figure branch that only ever sees 0 or > MAX_MONEY, and a `return None` that the caller maps back to the same key.

## How it was run

- GitHub Actions run 48297999797 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48297999797). Conclusion success: 30 mutate jobs, mutation-merge and secret-scan succeeded. test, code-harness and orchestrator-go were skipped as designed in mutation mode. The mutation-merge job (job 148283454038) checked that the shards together ran exactly the seeded selection and found no problem. Results were read from its log (`gh run view --job 148283454038 --log`), because the proxy blocks `gh run download` (artifact blob host refused).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` plus the lane's own test files:
  `tests/test_fba_reimbursement.py`, `tests/test_lane_p_adversarial.py`, `tests/test_lane_p_aegis_r1.py`, `tests/test_lane_p_aegis_r2.py`. Their helpers `tests/_fba_fixtures.py`, `tests/conftest.py`, `tests/test_store_api_report.py` and `devtools/rr_report.py` come with the copied service tree. The 4 strict xfails (2 in the adversarial file, 2 in the round 2 file) count as passes and are never kills.
- Deselected: `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` (known Q-A1, failing on main without any mutant). That file is not in the selection, so the deselect does nothing here and is kept for parity with the other lanes.
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection). Per-mutant timeout = max(60 s, 5 x that shard's baseline). The baseline was 4.2 to 7.7 s, so every timeout was 60 s. Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Not mutated: the lane's edits to existing files (`src/api.py`, `src/rr_report.py`, `src/zbm_schema/__init__.py`). The three mutated modules are the lane's new source files (`git diff --stat 87e98a5..3c25f95 -- services/detection-py/src`).
- Repo-wide tests outside the Lane P files (for example `tests/test_body_limits.py`, which sizes the FBA route from the `*_CELL_CHARS` constants) were not run. Some schema survivors might die in the full suite. They still count as survivors here, because they are gaps in the lane's own tests.
- Survivor readings were checked with `mutation_harness.py list` / `apply_mutant` (exact replaced text). The money and crash readings (MUT-P-12, 17, 18) were checked by calling `detect()` on a copy of `src` in /tmp with the mutant applied. Nothing ran in the lane tree.

## Raw counts

```
== services/detection-py/src/agents/fba_reimbursement.py (sha256 e1536cecf1af)
   generated 289, in scope 289, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 4.34..7.35 s; per-mutant timeout [60.0] s
   killed 29  survived 11  timeout 0  error 0  equivalent 0  score 0.725
```

```
== services/detection-py/src/agents/_fba_rows.py (sha256 b282eb61a0a2)
   generated 134, in scope 134, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 4.32..6.9 s; per-mutant timeout [60.0] s
   killed 29  survived 11  timeout 0  error 0  equivalent 0  score 0.725
```

```
== services/detection-py/src/zbm_schema/fba.py (sha256 720c65a6fd72)
   generated 46, in scope 46, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
   baseline 4.24..7.69 s; per-mutant timeout [60.0] s
   killed 15  survived 25  timeout 0  error 0  equivalent 0  score 0.375
```

## Survivors

"L" means the line is in the lane's diff against 87e98a58. All three modules are new files in the lane, so every line is L. "MUT-P-NN" is the id in `/home/claude/briefs/fba-findings.md`. The notes are eng-mutation-9's reading of the code at 3c25f95.

### src/agents/fba_reimbursement.py

| id | line | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| MUT-P-01 | 156 L | const-tweak | `self.record.quantity_cash < 1` -> `< 0` <br>`const-tweak:NetReimbursement.cash_unit_amount:530b9aac40` | Likely EQUIVALENT: the clause before it already requires net `cash >= 1`. Outside the reversal-of-reversal branch (which returns earlier on `money_known` False), net cash is at most `record.quantity_cash`, so the original's cash is >= 1 too and the division guard is redundant. |
| MUT-P-02 | 248 L | const-tweak | `amount=Decimal(0)` -> `Decimal(1)` (reversal-of-reversal branch) <br>`const-tweak:net_reimbursements:d1a03d4463` | Likely EQUIVALENT: the record has `money_known=False`. `cash_unit_amount` returns None and P3 leaves it out as `reimbursement_money_unknown` before reading `amount`. No other code reads `NetReimbursement.amount`. It would matter only if a future path read `amount` without checking `money_known`. |
| MUT-P-03 | 295 L | const-tweak | `return lowest, False` -> `return lowest, True` <br>`const-tweak:_exact_unit:e509846f2d` | Wording only. The flag is read only when there is no figure. In this branch the only no-figure case is an amount per unit of 0.00 (a $0.00 cash reimbursement, which the parser accepts). The P1 reason then says "paid cash only for this FNSKU spelled in another letter case" instead of "Amazon paid no cash". No test has a $0.00 cash reimbursement on a lost FNSKU. |
| MUT-P-04 | 307 L | cmp-flip | `cutoff < start` -> `(cutoff <= start)` <br>`cmp-flip:lost_unreimbursed:70fbc02ce2` | Boundary: when the files cover exactly `lost_wait_days`, the lane judges a one-instant window and the mutant says NOT COVERED. No test sits on that edge. Hides findings only. |
| MUT-P-05 | 477 L | cmp-flip | `cutoff < start` -> `(cutoff <= start)` <br>`cmp-flip:refund_not_returned:8127df6ec0` | Same edge for P2: returns start + `return_before_refund_days` == end - `refund_return_wait_days`. The tester's notes list exact 30/45/30-day boundaries, but none makes cutoff equal start. Hides findings only. |
| MUT-P-06 | 517 L | cmp-flip | `p.money <= MAX_MONEY` -> `(p.money < MAX_MONEY)` <br>`cmp-flip:_refund_finding:4b70399227` | Wording only: with a refund pair of exactly MAX_MONEY, the text drops "of $X refunded". No test at the money ceiling. |
| MUT-P-07 | 533 L | cmp-flip | `total <= 0` -> `(total < 0)` <br>`cmp-flip:_refund_finding:4143799b50` | Wording: a P2 finding with $0.00 refunded says "the amount is beyond the money range" instead of "no principal refunded". Tests check that the finding has no figure but not this reason text. A wrong reason on a no-figure finding. |
| MUT-P-08 | 533 L | const-tweak | `total <= 0` -> `total <= 1` <br>`const-tweak:_refund_finding:42927f3f47` | Likely EQUIVALENT: this line runs only when `not (0 < total <= MAX_MONEY)`. Shares are never negative, so total is either 0 or above MAX_MONEY, and `<= 1` sorts both cases the same way. |
| MUT-P-09 | 551 L | const-tweak | `n.cash < 1` -> `n.cash < 0` <br>`const-tweak:below_recorded_value:73d38b81b3` | Counts only: a reimbursement with no cash unit left (inventory-only, or all cash reversed) now goes through P3. Owed is 0 and the shortfall is <= 0, so no finding. It is counted in the reimbursements report's `left_out` (`no_recorded_value`, `reimbursement_without_sku`, ...) when the lane skips it silently. No test asserts `left_out` with an inventory-only reimbursement. |
| MUT-P-10 | 563 L | loop-flip | `continue` -> `break` <br>`loop-flip:below_recorded_value:e2450cc102` | Under-claim: the first reimbursement (sorted by record id) whose recorded value x units exceeds MAX_MONEY stops P3. Every later reimbursement goes unjudged, while the coverage still says P3 ran. No test has a beyond-range reimbursement followed by another. |
| MUT-P-11 | 585 L | return-none | `return "no_recorded_value"` -> `return None` <br>`return-none:_value_left_out:5d2ddb35f7` | Likely EQUIVALENT: the only caller does `if reason is not None or value is None: left_out[reason or "no_recorded_value"]`, which gives the same key for None. |

### src/agents/_fba_rows.py

| id | line | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| MUT-P-12 | 261 L | const-tweak | `amount > 0 and cash == 0` -> `amount > 0 and cash == (-1)` <br>`const-tweak:_reimbursement:5d370db939` | **MONEY: raises a P3 figure** (see "Money check"). A row with money and no cash unit is no longer refused. As a reversal it lowers "money kept" without lowering cash units, so P3's shortfall rises (probe: $10.00 -> $20.00, and P3 NOT COVERED -> covered). As an original it does nothing (P1 and P3 need cash >= 1). No test sends such a row. |
| MUT-P-13 | 259 L | const-tweak | `cash + inventory < 1` -> `< 0` <br>`const-tweak:_reimbursement:bdce78df2e` | A reimbursement of 0 cash and 0 inventory units is read instead of refused. Its money must be 0 (line 261), so no figure changes, but the reimbursements report becomes usable and P1/P2/P3 run where the lane says NOT COVERED. No test sends a 0/0 row. |
| MUT-P-14 | 260 L | raise-remove | `raise RowError("no unit reimbursed")` -> `pass` <br>`raise-remove:_reimbursement:96218a99d0` | Same gap as MUT-P-13. |
| MUT-P-15 | 276 L | const-tweak | `quantity < 1` -> `quantity < 0` (customer return) <br>`const-tweak:_customer_return:04a19e1fd6` | A 0-unit return is read: `returned += 0`, so no figure changes. The returns report becomes usable instead of partial, so P2 runs. No test sends a 0-unit return. |
| MUT-P-16 | 278 L | stmt-delete | `_ident(_opt(row, "fnsku"), "fnsku")` -> `pass` <br>`stmt-delete:_customer_return:6eaa7770a9` | A returns row whose optional FNSKU is not an identifier (anything but "@", which the schema already refuses) is read. The cell is never used afterwards, so nothing reaches a finding. The report just becomes usable. No test sends a bad FNSKU on a return. |
| MUT-P-17 | 287 L | raise-remove | `raise RowError("quantity must be at least 1")` -> `pass` (refund) <br>`raise-remove:_refund:5d5f82371e` | **Crash instead of refusal.** A 0-unit refund line on a judged order raises `decimal.DivisionByZero` in `_Pair.split` / `share` (probe: 1-unit $15.00 line + 0-unit $5.00 line on one order -> exception, a 500 at the route). Lane code: refunds partial, P2 NOT COVERED. No test sends a 0-unit refund. |
| MUT-P-18 | 298 L | raise-remove | `raise RowError("reason is not a recorded-value basis") from None` -> `pass` <br>`raise-remove:_sku_value:5874ad73ae` | **Crash instead of refusal.** An unknown basis leaves `basis` unbound, and `UnboundLocalError` escapes `read_reports` (it is not a RowError). Probe: basis "bogus" -> exception. Lane code: sku values partial, P3 NOT COVERED. No test sends an unknown basis. |
| MUT-P-19 | 300 L | const-tweak | `value <= 0` -> `value <= -1` <br>`const-tweak:_sku_value:ef5b163fd0` | A recorded value of 0.00 is read (the cell regex has no sign, so -1 is never reached). P3's owed is 0, so there is no finding. The sku values report becomes usable instead of partial. No test sends a 0.00 recorded value. |
| MUT-P-20 | 32 L | const-tweak | `MAX_REASONS_SHOWN = 3` -> `2` <br>`const-tweak:<module>:033db91bee` | Text only: how many "row i: reason" items the partial-report reason lists. No test has 3+ refused rows and checks the list. |
| MUT-P-21 | 32 L | const-tweak | `MAX_REASONS_SHOWN = 3` -> `4` <br>`const-tweak:<module>:f0c3e9fcb1` | Same. |
| MUT-P-22 | 180 L | return-falsy | `return f"{name}: all {self.received} rows read"` -> `return ''` <br>`return-falsy:ReportRead.why:4890463411` | Text only: the usable report's `why` in the coverage note is never asserted. |

### src/zbm_schema/fba.py

| id | line | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| MUT-P-23 | 38 L | const-tweak | `MAX_FBA_ROWS = 1000` -> `999` <br>`const-tweak:<module>:391b2d4541` | Likely EQUIVALENT: the constant is unused (the route bounds rows with `api.MAX_BATCH_ITEMS`; grep finds no reader in src, tests or devtools). Dead code, or a missing tie to MAX_BATCH_ITEMS. |
| MUT-P-24 | 38 L | const-tweak | `1000` -> `1001` <br>`const-tweak:<module>:ccc0f12234` | Likely EQUIVALENT: same. |
| MUT-P-25 | 39 L | const-tweak | `MAX_DECLARED_ROWS` `10_000_000` -> `9999999` <br>`const-tweak:<module>:63ffed97b4` | No test declares a `row_count` at the bound (the largest is 4,321). |
| MUT-P-26 | 40 L | const-tweak | `MAX_RULE_DAYS` `3660` -> `3659` <br>`const-tweak:<module>:6019bcec80` | No test sets a rule's days to the ceiling. |
| MUT-P-27 | 41-45 L | const-tweak | `ID_CELL_CHARS` 64 -> 65; `DATE_CELL_CHARS` 40 -> 39; `NUMBER_CELL_CHARS` 24 -> 25 and -> 23; `REASON_CELL_CHARS` 40 -> 39 and -> 41; `CURRENCY_CELL_CHARS` 8 -> 9 and -> 7 (8 mutants) <br>`f4d0990504`, `706a19e54e`, `80aa87d3aa`, `d1cf079e69`, `4d0be78879`, `509a6b634f`, `7fe6b603a3`, `a4b564cdd2` (const-tweak:&lt;module&gt;) | Cell length limits are never tested at the edge in the Lane P files. A cell of exactly the limit (or limit + 1) decides 422 versus a row the parser refuses (partial report), and sets the route's worst-case body. `tests/test_body_limits.py` reads these constants symbolically and is outside the selection. No figure changes (the cell regexes are tighter than the lengths). |
| MUT-P-28 | 84 L | const-tweak | `row_count` `ge=0` -> `ge=-1` <br>`const-tweak:FbaReportHeader:248a654b4e` | A header declaring -1 rows is accepted instead of a 422. The report can never be usable (received != -1), so it is NOT COVERED, which is safe, but the 422 is untested. |
| MUT-P-29 | 88 L | cmp-flip | `period_end <= period_start` -> `<` <br>`cmp-flip:FbaReportHeader._period_in_order:149f29d47c` | A zero-length period (end == start) is accepted instead of a 422. The rules then see cutoff < start and say NOT COVERED. Safe, but untested. |
| MUT-P-30 | 139 L | const-tweak | `return_before_refund_days` `ge=0` -> `ge=-1` <br>`const-tweak:FbaReimbursementRules:64b8f168d8` | **Could make a false P2 finding** (figure still at most the refunded principal). With -1, refunds up to a day before the returns report starts are judged, and a return received before that start cannot be seen. No test sends a negative value. |
| MUT-P-31 | 139 L | const-tweak | `ge=0` -> `ge=1` <br>`const-tweak:FbaReimbursementRules:f6faedec07` | 0 days (a client trusting the returns report from its first day) becomes a 422. No test sends 0. |
| MUT-P-32 | 134 L | const-tweak | `lost_wait_days` `ge=1` -> `ge=2` <br>`const-tweak:FbaReimbursementRules:87f688a17f` | No test sets a 1-day wait. |
| MUT-P-33 | 136 L | const-tweak | `refund_return_wait_days` `ge=1` -> `ge=0` <br>`const-tweak:FbaReimbursementRules:bd859ac8e1` | 0 days is accepted. A refund made at the files' end is then judged with no time for the customer to return it. No test sends 0. |
| MUT-P-34 | 136 L | const-tweak | `ge=1` -> `ge=2` <br>`const-tweak:FbaReimbursementRules:ec750f7935` | No test sets a 1-day wait. |
| MUT-P-35 | 146 L | const-tweak | `value_bases` `min_length=1` -> `0` <br>`const-tweak:FbaReimbursementRules:b1d5c19247` | **Coverage honesty**: an empty list is accepted. Every recorded value is then `value_basis_not_compared`, and P3 still reports `covered: true` ("compared with recorded values ()"), so it looks clean while it compared nothing. No test sends an empty list. |
| MUT-P-36 | 79, 97, 130, 161, 177 L | const-tweak | `frozen=True` -> `False` on FbaReportHeader, FbaRow, FbaReimbursementRules, FbaReportCounts, FbaCoverage (5 mutants) <br>`8a5b91cfbb`, `a8c8bd44fa`, `693b629560`, `e9cb37f54e`, `4a5d704aaa` | Likely EQUIVALENT: nothing assigns to these models and no code path hashes them (`read_reports` compares rows with `==` and keeps them as dict values, not keys). |

## Reproduce

```bash
cat > /tmp/mut-9-p.json <<'EOF'
{
 "modules": [
  "src/agents/fba_reimbursement.py",
  "src/agents/_fba_rows.py",
  "src/zbm_schema/fba.py"
 ],
 "tests": [
  "tests/test_fba_reimbursement.py",
  "tests/test_lane_p_adversarial.py",
  "tests/test_lane_p_aegis_r1.py",
  "tests/test_lane_p_aegis_r2.py"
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
# worktree at the lane head on a claude/rr-*-YYYYMMDD branch named after the agent, e.g. /home/claude/wt/eng-mutation-9-p
MUTATION=/tmp/mut-9-p.json /home/claude/tools/remote_test.sh eng-mutation-9-p detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
