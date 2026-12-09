# Mutation check: Lane M (revenue / AOV anomalies), lane head e2c9230

Run by eng-mutation-3 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-3-m-20261209` at the lane head (claude/rr-leak-7-20261208 @ e2c9230). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-3 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48283602040 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48283602040). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems). Results were read from the mutation-merge job log (`gh run view --job <id> --log`; `gh run download` is blocked by the proxy).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_revenue_anomalies.py`, `tests/test_lane_m_adversarial.py`, `tests/test_lane_m_e2e.py`, `tests/test_lane_m_gremlin_r1.py`, `tests/test_lane_m_gremlin_r2.py`.
- Deselected (known Q-A1, failing on main without any mutant; it is not in the selected files, so this is a no-op kept for parity with eng-mutation-2):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.
- Not mutated: `src/store_connector/revenue.py` (189 lines, new in the lane) and the lane's edits to `src/api.py`, `src/rr_report.py`, `src/store_connector/config.py`, `src/store_connector/service.py`. The AEGIS Gremlin round 3 on e2c9230 was running in parallel; its outcome is not reflected here.

## Raw counts

```
== services/detection-py/src/agents/revenue_anomalies.py (sha256 0c509a5835ae)
generated 411, in scope 411, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 11.67..18.08 s; per-mutant timeout [60.0, 65.85, 67.25, 67.9, 70.05, 71.0, 85.5, 85.8, 87.0, 90.39999999999999] s
killed 29  survived 11  timeout 0  error 0  equivalent 0  score 0.725
```

```
== services/detection-py/src/zbm_schema/revenue.py (sha256 864807fc5eb3)
generated 99, in scope 99, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 13.46..17.95 s; per-mutant timeout [67.30000000000001, 67.45, 68.15, 68.5, 69.80000000000001, 69.85000000000001, 71.55, 84.25, 89.75] s
killed 20  survived 20  timeout 0  error 0  equivalent 0  score 0.5
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58 (every module here is a new file in the lane, so every line is L). Notes are eng-mutation-3's reading of the code.

### src/agents/revenue_anomalies.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 64 L | survived | const-tweak | `100` -> `99` <br>`const-tweak:<module>:1606fc1099` | HUNDRED (used only for display percentages: _pct and the discount 'points' text) becomes 99. No test pins a computed percentage or points value in a finding's text. |
| 114 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:DayStats:8f83d269b9` | DayStats is no longer frozen. Nothing asserts immutability. |
| 332 L | survived | const-tweak | `100` -> `99` <br>`const-tweak:_drop:cf3e061f10` | RA-1/RA-2's drop gate against the baseline median moves by 1% (value*99 vs value*100). No test puts a day exactly at the drop_min_percent edge. |
| 348 L | survived | cmp-flip | `value > base.median` -> `(value >= base.median)` <br>`cmp-flip:_aov:cd09eda808` | Likely EQUIVALENT: a day can only pass the next gate with \|value - median\| >= median x 5%, so value == median never reaches the Hit. |
| 353 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_aov:1aeff17653` | The AOV finding's weekday_median becomes wd[1] (the count of same-weekday days) instead of the weekday median. It only feeds the AOV text (wd_ratio, '... % of the median of their <weekday>s'); no test pins that number. |
| 361 L | survived | cmp-flip | `base.days < rules.min_baseline_days` -> `(base.days <= rules.min_baseline_days)` <br>`cmp-flip:_discount:73b1d55f36` | RA-5 (discount share) refuses a baseline of exactly min_baseline_days. The edge is untested for this rule (the LM-5 tests cover it for other rules). |
| 444 L | survived | const-tweak | `10` -> `11` <br>`const-tweak:_z_text:6d418b2ce8` | The 'threshold' shown in the text is z_threshold_tenths/11. No test pins the threshold text (e.g. 'threshold 3.5'). |
| 455 L | survived | return-none | `return f"robust z-score{scale} {z.quantize(Decimal('0.1'), ROUND_HALF_UP)}, threshold {thr` -> `return None` <br>`return-none:_z_text:4afacdf6a6` | The z-score text becomes 'None'. No test pins the 'robust z-score ... threshold ...' wording of a finding with a varied baseline. |
| 547 L | survived | raise-remove | `raise ValueError("store_timezone is not a time zone this service can resolve")` -> `pass` <br>`raise-remove:judgement_facts:c64a716ad2` | An unresolvable store_timezone is no longer refused; build_days then calls astimezone(None), i.e. the server's local zone, silently. The API and connector resolve the zone before calling, so no test calls judgement_facts directly with a bad zone. |
| 549 L | survived | const-tweak | `50` -> `49` <br>`const-tweak:judgement_facts:ab090ac62c` | Likely EQUIVALENT: decimal precision 49 vs 50 digits cannot change medians of order counts at these sizes. |
| 549 L | survived | const-tweak | `50` -> `51` <br>`const-tweak:judgement_facts:b5b9601d8f` | Likely EQUIVALENT: same, precision 51. |

### src/zbm_schema/revenue.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 27 L | survived | const-tweak | `64` -> `63` <br>`const-tweak:<module>:2cc374fcdc` | TIMEZONE_MAX_CHARS 64 -> 63. The longest real IANA name is about 32 characters, so only a well-formed 64-char non-zone string differs, and it is refused anyway as not an IANA zone. Likely EQUIVALENT in outcome. |
| 48 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:iana_zone_names:1961711f30` | Likely EQUIVALENT: lru_cache size only (no arguments, so one entry either way). |
| 56 L | survived | const-tweak | `256` -> `255` <br>`const-tweak:resolve_timezone:11099a5d51` | Likely EQUIVALENT: cache size only affects speed. |
| 56 L | survived | const-tweak | `256` -> `257` <br>`const-tweak:resolve_timezone:314da49d7c` | Likely EQUIVALENT: cache size only affects speed. |
| 85 L | survived | cmp-flip | `len(value) <= ISO_INSTANT_MAX_CHARS` -> `(len(value) < ISO_INSTANT_MAX_CHARS)` <br>`cmp-flip:_iso_instant_text:e38bb2a4e1` | Likely EQUIVALENT: the longest string the ISO pattern matches is 35 characters, so a 40-char string can never match. |
| 87 L | survived | raise-remove | `raise ValueError("an instant must be ISO-8601 text with a date, a time and an offset, e.g.` -> `pass` <br>`raise-remove:_iso_instant_text:c424cb1684` | Likely EQUIVALENT: (in outcome): the validator then returns None, and AwareDatetime refuses None, so the value is still a 422; only the message changes. No test pins the message. |
| 137 L | survived | const-tweak | `35` -> `34` <br>`const-tweak:RevenueAnomalyRules:09fa2d4542` | Default z threshold 3.5 -> 3.4. No test pins the default rules (or a day between 3.4 and 3.5 robust spreads). |
| 137 L | survived | const-tweak | `35` -> `36` <br>`const-tweak:RevenueAnomalyRules:8ba6b7c82b` | Default z threshold 3.5 -> 3.6. Same: the default is not pinned. |
| 137 L | survived | const-tweak | `20` -> `19` <br>`const-tweak:RevenueAnomalyRules:529a582aa4` | z_threshold_tenths lower bound 20 -> 19. Untested edge. |
| 138 L | survived | const-tweak | `30` -> `29` <br>`const-tweak:RevenueAnomalyRules:db3589f4b0` | Default drop_min_percent 30 -> 29. No test pins the default or a day dropping between 29% and 30%. |
| 138 L | survived | const-tweak | `5` -> `6` <br>`const-tweak:RevenueAnomalyRules:54ff08aac6` | drop_min_percent lower bound 5 -> 6. Untested edge. |
| 138 L | survived | const-tweak | `5` -> `4` <br>`const-tweak:RevenueAnomalyRules:72a9397a7c` | drop_min_percent lower bound 5 -> 4. Untested edge. |
| 139 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:RevenueAnomalyRules:dd9a218614` | min_baseline_median_orders lower bound 1 -> 2. Untested edge. |
| 140 L | survived | const-tweak | `5` -> `6` <br>`const-tweak:RevenueAnomalyRules:234699a95b` | aov_min_change_percent lower bound 5 -> 6. Untested edge. |
| 140 L | survived | const-tweak | `5` -> `4` <br>`const-tweak:RevenueAnomalyRules:76b33ab358` | aov_min_change_percent lower bound 5 -> 4. Untested edge. |
| 140 L | survived | const-tweak | `500` -> `501` <br>`const-tweak:RevenueAnomalyRules:8015cc85dd` | aov_min_change_percent upper bound 500 -> 501. Untested edge. |
| 141 L | survived | const-tweak | `100_000` -> `99999` <br>`const-tweak:RevenueAnomalyRules:3d6022369d` | aov_min_orders upper bound 100,000 -> 99,999. Untested edge. |
| 142 L | survived | const-tweak | `100_000` -> `99999` <br>`const-tweak:RevenueAnomalyRules:b7848898d8` | zero_min_baseline_median_orders upper bound 100,000 -> 99,999. Untested edge. |
| 143 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:RevenueAnomalyRules:7ff875293c` | discount_share_min_increase_points = 0 is accepted. Untested edge. |
| 143 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:RevenueAnomalyRules:81a73c7edd` | discount_share_min_increase_points lower bound 1 -> 2. Untested edge. |

## Reproduce

```bash
cat > /tmp/mut-m.json <<'EOF'
{
 "modules": [
  "src/agents/revenue_anomalies.py",
  "src/zbm_schema/revenue.py"
 ],
 "tests": [
  "tests/test_revenue_anomalies.py",
  "tests/test_lane_m_adversarial.py",
  "tests/test_lane_m_e2e.py",
  "tests/test_lane_m_gremlin_r1.py",
  "tests/test_lane_m_gremlin_r2.py"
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
MUTATION=/tmp/mut-m.json /home/claude/tools/remote_test.sh eng-mutation-3-m detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
