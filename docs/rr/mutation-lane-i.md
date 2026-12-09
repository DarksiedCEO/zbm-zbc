# Mutation check: Lane I (failed payments), lane head 09284a8

Run by Lane M (eng-mutation-2) on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-2-i-20261209` at the lane head (claude/rr-leak-13-20261208 @ 09284a8). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. Lane M marks some as "likely equivalent" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48279385935 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48279385935). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_failed_payments.py`, `tests/test_failed_payments_aegis_r1.py`, `tests/test_failed_payments_aegis_r2.py`.
- Deselected (failing on the lane head without any mutant; old expectations kept):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
  - `tests/test_failed_payments.py::test_same_items_paid_at_is_the_earliest_later_completed_order`
  - `tests/test_failed_payments.py::test_switch_off_keeps_the_snapshot_exactly_as_before`
  - `tests/test_failed_payments.py::test_switch_on_adds_records_counts_and_coverage`
  - `tests/test_failed_payments.py::test_planted_store_end_to_end_finds_every_planted_case_with_evidence`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.
- Lane I only: the first run (48278745195) stopped at baseline because four tests in tests/test_failed_payments.py fail on 09284a8 without any mutant. These are founder question Q-I6 items 1-4 in failedpay-questions.md (they pin pre-AEGIS-round-2 behaviour; not edited). They were deselected for the rerun. One of them is the lane's planted-store end-to-end test, so this selection is WEAKER than the lane's full E2E: a survivor here may be killed once Q-I6 is settled and that test runs again.

## Raw counts

```
== services/detection-py/src/agents/failed_payments.py (sha256 1cde1dbc166f)
generated 142, in scope 142, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 3.49..5.39 s; per-mutant timeout [60.0] s
killed 34  survived 6  timeout 0  error 0  equivalent 0  score 0.85
```

```
== services/detection-py/src/store_connector/payments.py (sha256 8c37bac51780)
generated 127, in scope 127, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 2.75..4.27 s; per-mutant timeout [60.0] s
killed 32  survived 8  timeout 0  error 0  equivalent 0  score 0.8
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code.

### src/agents/failed_payments.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 229 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_mark_same_cart:edeb1ecfc7` | The same-cart sort key uses an intent's LAST member instead of its first. No test has two figured intents sharing a sku whose first and last orders interleave. |
| 233 L | survived | cmp-flip | `start - seen[0] <= window` -> `(start - seen[0] < window)` <br>`cmp-flip:_mark_same_cart:cc2e1813d3` | Same-cart window boundary: an intent starting EXACTLY `window` after the previous one's end. Untested edge. |
| 254 L | survived | cmp-flip | `pick.open_auths > 1` -> `(pick.open_auths >= 1)` <br>`cmp-flip:_intent_text:1c7b9ce33f` | A single uncaptured authorization gets the "1 uncaptured authorizations, possibly different customers" text. No test pins the cause text of a one-authorization intent. |
| 283 L | survived | cmp-flip | `p.financial_status == PaymentState.PENDING` -> `(p.financial_status != PaymentState.PENDING)` <br>`cmp-flip:_cause:002d59876d` | The PENDING cause wording goes to every other status that reaches this line, and vice versa. Cause texts for PENDING and the other statuses here are not pinned. |
| 326 L | survived | cmp-flip | `len(cause) + len(evidence_text) > CAUSE_DESCRIPTION_MAX_CHARS` -> `(len(cause) + len(evidence_text) >= CAUSE_DESCRIPTION_MAX_CHARS)` <br>`cmp-flip:_finding:c4ef50a9e1` | A cause of exactly CAUSE_DESCRIPTION_MAX_CHARS takes the short form. The edge is untested. |
| 327 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_finding:71deb44231` | The short form names 1 order id instead of 0. No test builds an intent long enough to need the short form, or none checks its content and length. |

### src/store_connector/payments.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 69 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:_signature:1e2aa8deea` | Line items after a zero-quantity line are dropped from the paid order's signature. No test has a zero-quantity line before other lines. |
| 89 L | survived | return-none | `return AmountBasis.MONEY_FORMAT, None` -> `return None` <br>`return-none:_merchandise_net:b03f98ac45` | _merchandise_net returns None instead of a tuple when the refunded total is not a USD money value; the caller would crash unpacking it. No test sends an unparseable totalRefundedSet. |
| 132 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:_Attempt:0f0e0f1aa1` | Likely EQUIVALENT: a paid order's index is never used as a key (only attempts are pushed and popped in _match_paid). |
| 138 L | survived | return-none | `return self.at, len(self.oid), self.oid` -> `return None` <br>`return-none:_Attempt.key:3775b3b326` | _Attempt.key returns None: the sort key then compares None only on exact time ties (TypeError). No test has two attempts / paid orders of one signature at the same instant. |
| 159 L | survived | bool-flip | `i not in first or n.test or n.cancelledAt is not None` -> `(i not in first and n.test and (n.cancelledAt is not None))` <br>`bool-flip:_paid_by_signature:5fb6ba2e89` | Test orders, cancelled orders and duplicate reads are skipped only when all three hold, so they can complete an attempt. No test has a test or cancelled paid order with the same items as a failed attempt. |
| 183 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:_match_paid:6d261eeeb4` | stack[-1] -> stack[0]: a paid order is paired with the OLDEST unmatched attempt instead of the newest. No test has two unmatched attempts of one signature before one paid order. |
| 183 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:_match_paid:fa7023ac22` | Same as above (the second stack[-1] on the line). |
| 216 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:translate_payments:c5dcd6fea0` | A duplicate order in the read stops the read of every later order. No test reads a duplicated order followed by other orders. |

## Reproduce

```bash
cat > /tmp/mut-i.json <<'EOF'
{
 "modules": [
  "src/agents/failed_payments.py",
  "src/store_connector/payments.py"
 ],
 "tests": [
  "tests/test_failed_payments.py",
  "tests/test_failed_payments_aegis_r1.py",
  "tests/test_failed_payments_aegis_r2.py"
 ],
 "deselect": [
  "tests/test_dollar_range.py::test_class_names_are_the_detectors_own",
  "tests/test_failed_payments.py::test_same_items_paid_at_is_the_earliest_later_completed_order",
  "tests/test_failed_payments.py::test_switch_off_keeps_the_snapshot_exactly_as_before",
  "tests/test_failed_payments.py::test_switch_on_adds_records_counts_and_coverage",
  "tests/test_failed_payments.py::test_planted_store_end_to_end_finds_every_planted_case_with_evidence"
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
MUTATION=/tmp/mut-i.json /home/claude/tools/remote_test.sh eng-mutation-2-i detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
