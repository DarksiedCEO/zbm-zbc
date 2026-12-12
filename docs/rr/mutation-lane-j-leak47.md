# Mutation run: Lane J after AEGIS red team @bd3bd3e (eng-leak-47, Dec 11 2026, fix round 4)

All three modules touch money, so the bar is **0.80 raw on the changed lines** (day brief Dec 11; falcon
doctrine 3.1). Measured on the lines changed since d8dbb47 (`git diff -U0 d8dbb47..HEAD`, new-side line numbers),
not on the whole module: rt-mutagen showed the leak-44 numbers (0.975 / 0.975 / 0.950) were whole-module samples
while the changed lines of the agent stood at 0.700.

How: a **census**, not a sample. Lane M's pinned harness (`devtools/mutation_harness.py` @ 304f569, sha256
f19a1390...) through `remote_test.sh` MUTATION mode, cap 2000 (above every module's mutant count: agent 351,
connector 147, schema 143, so every mutant ran), 13 shards, seed 1, 13 test files (the leak-44 set plus
`test_lane_j_leak47.py`), deselect `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`. The
remote mode cannot pass `--lines`, so the changed-line score is the census filtered to the mutants that
`mutation_harness.py list --lines <changed ranges>` gives for each module (ids match). Read from the
mutation-merge job log of run 48897748890 (the artifact host is blocked by the proxy).

Changed ranges at a9baa17: agent `57 124-129 289-291 293 358-366 369-371 373 376 378 448-467 474-479 484-500
502-503 508-509 524-528 537-538 544 550-563 581-582 620-621`; connector `33-34 57-61 88 92-93 128 141-144 148-151
172-186 207 214 258 268 270-275 283 287-288`; schema `121-125 159-163 186-197`.

| module | changed-line mutants | census @ a9baa17 (run 48897748890) | after the two kills below (planted, killed) | equivalent (reasons below) |
|---|---|---|---|---|
| src/agents/refund_anomalies.py | 69 | 60/69, **0.870** | **61/69, 0.884** | 8 -> 61/61 |
| src/store_connector/refunds.py | 21 | 21/21, **1.000** | 21/21, 1.000 | 0 |
| src/zbm_schema/refunds.py | 17 | 15/17, **0.882** | **16/17, 0.941** | 1 -> 16/16 |

Whole-module census, for reference only: agent 311/351 (0.886), connector 143/147 (0.973), schema 126/143
(0.881). The rt-mutagen survivors M013 (:484 continue->break), M003, M007, M032-M037, M039 and connector M051 are
all killed in this census (`test_lane_j_leak47.py`).

## Census survivors on changed lines

Killed after the census (test added; each planted on a copy of the head and the test fails):

- schema `:194` `refunded_subtotal_usd or 0` -> `or (-1)`: a $0.00 subtotal is falsy, so the mutant let an entry up
  to $1.00 above the line's value through. `test_census_bound_counts_a_zero_refunded_subtotal_as_zero_not_minus_one`.
- agent `:582` `figure=amount > 0` -> `> 1`: a finding with a figure of $1.00 or less would say "still an outlier"
  (the no-figure wording). `test_census_a_figure_under_a_dollar_still_says_the_figure_leaves_the_customer_out`.

Equivalent (no input can tell them apart):

- agent `:454` `share = Fraction(0)` -> `-1` / `1`: `share` is replaced whenever the SKU is still an outlier; when
  it is not, it only orders candidates whose figure (0) and outlier flag (False) already tie, and the output of
  those candidates is the same (no figure; the text names only the refunded units, equal for tied customers).
- agent `:458` `max(t.value - value, Fraction(0))` -> `Fraction(-1)`: a customer's credited money is a part of the
  SKU's (both are added together in `_sku_tallies`), so `t.value - value >= 0` and the max never picks the constant.
- agent `:463` `0 < c.value` -> `-1 < c.value` and `0 <= c.value`: value is never negative, and at 0 the formula
  gives `min(0, 0) = 0`, the value returned anyway (rt-mutagen's M008).
- agent `:484`, `:486` `tied[0][2]` -> `tied[-1][2]`: every entry of `tied` has the same refunded units.
- agent `:493` `rank < best[0]` -> `<=` (rt-mutagen's M018): an equal rank means the same figure, the same outlier
  flag and the same exact amount; the text names only the refunded units, equal for tied customers.
- schema `:123` `refunded_subtotal_usd or 0` -> `or (-1)` in `line_has_refund`: None or 0.00 gives -1 instead of 0,
  and both answer False to `> 0`.

## Red-team oracles that this round's rules change (for the next red team)

Replayed on a9baa17 (exports of the head and main in a scratch dir): p30, p31, p50, p60, p61, p62, p63, p68, p69,
p75, p85, p90, p10, p41 and p40 (both modes) give output byte-identical to bd3bd3e's (x1); p70 differs only in its
run-to-run ok/busy counts; p100 holds (1,500 stores x seeds 1 and 2: 0 violations; 72,267 exhaustive cases: 0).
Four probes encode rules this round changes on purpose:

- **p101** inflate_pair / inflate_pair_max: 422 (were 200, stating $9,990.00). zero_adj_entry and unrefunded_line
  are now 200 with no amount stated (were 422; rt-revenant p102). move_between unchanged (Q-J44-2).
- **p65 / p65b**: 147 violations, all from one rule: the connector now writes "not recorded" when an entry plus
  what stayed on the line would exceed the line's value. p65b's generator lets a refund line name a line whose
  units were all refunded already, at up to the full unit price, so 130 of its 1,200 orders cross the line's
  value (whether Shopify allows that is Q-J47-1). p65c (p65b with that one rule added to its oracle, nothing else
  changed): 0 violations on 1,200 and on 3,600 orders.
- **p66** adj_lines: its input (a $999,999,999,999,999.99 entry on a 1 x $40.00 line with $40.00 left on it) is
  now invalid, so 422. adj_legacy: a record with no per-line list states no amount (p67), so nothing beyond the
  range is disclosed and HOT keeps its genuine figure. p66b (adj_lines put on a MAX-priced line with $0.00 left,
  which is legal; adj_legacy judged against the same store without the adjustment fields and must say "not
  recorded"): BREAKS 0.
- **p20** route A: HOT now has a figure ($380.00): the legacy amount is no longer stated. p20's own criterion (the
  route answers) holds.

## Reproduce

```bash
MUTATION=<file with the config above> /home/claude/tools/remote_test.sh eng-leak-47 detection-py
python3 -I devtools/mutation_harness.py list --root . --target services/detection-py/src/<module> --lines <range> ...
```

## Round 5 (AEGIS @fdb03a6: p106, p107, C5), census on the changed lines d8dbb47..094af4a

Same harness, config and filter as above; run 48912171966 (read from the mutation-merge job log). Changed ranges at
094af4a: agent `57 124-129 289-291 293 357-368 371-373 375 378-405 475-494 501-506 511-527 529-530 535-536 551-555
564-565 571 577-590 608-609 647-648`; connector `33-34 57-61 88 92-93 128 141-144 148-151 172-188 209 216 260 270
272-277 285 289-290`; schema `121-125 160-163 186-192`.

| module | changed-line mutants | census @ 094af4a | after the kills below | equivalent |
|---|---|---|---|---|
| src/agents/refund_anomalies.py | 81 | 72/81, **0.889** | **73/81, 0.901** | 8 (round 4's list, lines moved: `:481` x2, `:485`, `:490` x2, `:511`, `:513`, `:520`) |
| src/store_connector/refunds.py | 21 | 19/19 judged, **1.000** (2 not run: shard 9 had no report) | **21/21, 1.000** (the 2 planted on a copy of the head: killed) | 0 |
| src/zbm_schema/refunds.py | 12 | 11/12, **0.917** | 11/12, 0.917 | 1 (`:123`, round 4's reason) |

Kills after the census (each planted on a copy of the head; the test fails):

- agent `:391` `_entry_within_line` `refunded_subtotal_usd or 0` -> `or (-1)`: round 4's test of this case had a
  $10.00 refund total, so the new refund-total cap hid the mutant; the order's refund total is now $20.00.
- connector `:128` `return BEYOND_RANGE` -> `return None` (not run in the census): killed by the existing lane tests.
- connector `:276` `r.refunded_usd > 0` -> `> 1` (not run in the census):
  `test_census_a_refund_under_a_dollar_with_unread_lines_is_counted`.

Whole-module census, for reference only: agent 321/361, connector 132/136 run (shard 9 missing), schema 122/138.

Round-5 replay on 094af4a: p106 (both record sets) 200 and p110 SAME for the p102 and p106 records; p107
`lift_variants_overstating=0`; p100 0 violations (1,500 stores, 72,267 cases); p40 refund-off block and switch-off
query hash byte-identical to main; every other probe of the round-4 set byte-identical to fdb03a6 except p70
(run-to-run counts) and p109 (the zero-quantity-line entry is now 200, was 422; never 500). p65b: the same 147
round-4 differences; p65d (p65c plus the round-5 statement cap in its oracle): 0 violations on 1,200 and 3,600
orders; the cap fires on 152 of p65b's 1,200 orders (stated SKU amounts 112 -> 85). p66: its two original
expectation lines remain (adj_lines is now 200 with HOT's genuine figure, was 422; adj_legacy as in round 4); p66b
(the overflow made legal: MAX entry on a MAX-priced line, MAX refund totals): BREAKS 0.
