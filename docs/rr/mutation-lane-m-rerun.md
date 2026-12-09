# Mutation re-run: Lane M (revenue / AOV anomalies) with the kill tests, lane head 407559e

Run by eng-mutation-7 on Dec 9 2026. Same harness and the exact config of the first run (eng-mutation-3,
docs/rr/mutation-lane-m.md on claude/rr-mutation-3-20261209: run 48283602040 at e2c9230), plus the lane's new kill
file `tests/test_lane_m_mutation_kills.py`. Lane code and tests untouched; the run used a throwaway branch
`claude/rr-mutation-7-m-20261209` at 407559ea27e3 (= claude/rr-leak-27-20261209 HEAD).

## How it was run

- GitHub Actions run 48294148530 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48294148530), conclusion
  success; mutation-merge job 148269992452 reported no PROBLEM (every shard complete and consistent, union of ids
  = the seeded selection). Read from the merge job log (`gh run download` is blocked by the proxy).
- `services/detection-py`, harness `devtools/mutation_harness.py` @ 304f569 (sha256 f19a1390...). Modules
  `src/agents/revenue_anomalies.py`, `src/zbm_schema/revenue.py`; seed 1, cap 40, 10 shards, timeout
  max(60 s, 5 x shard baseline), copy `docs`.
- Tests: `tests/test_revenue_anomalies.py`, `tests/test_lane_m_adversarial.py`, `tests/test_lane_m_e2e.py`,
  `tests/test_lane_m_gremlin_r1.py`, `tests/test_lane_m_gremlin_r2.py`, **`tests/test_lane_m_mutation_kills.py`**.
  Deselected `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` (no-op, parity).
  The kill file's 2 strict xfails (zero-dollar baseline days called unvarying, a real defect) pass as xfail in
  the baseline, so they do not count as kills.
- Same mutants as the first run: module sha256 in the merge log equal the first run's (revenue_anomalies.py
  0c509a5835ae, zbm_schema/revenue.py 864807fc5eb3), same generated/in-scope counts (411, 99), same seed and cap;
  `git diff e2c9230 407559e` touches only the kill file. Every survivor id below also appears in the first run.

## Before / after

| module | first run 48283602040 (e2c9230) | re-run 48294148530 (407559e) |
|---|---|---|
| src/agents/revenue_anomalies.py | killed 29/40, score 0.725 (11 survived) | killed 37/40, score 0.925 (3 survived) |
| src/zbm_schema/revenue.py | killed 20/40, score 0.50 (20 survived) | killed 36/40, score 0.90 (4 survived) |
| total | 49/80 (0.6125) | 73/80 (0.9125) |

No timeouts, no errors in either run. 24 of the 31 first-run survivors are now killed. The 7 that remain are
exactly the 7 the kill file names as equivalent (MUT-M-04, 10, 11, 13, 14, 15, 16); none of them is a test gap
by eng-mutation-7's reading below.

## Remaining survivors

| file:line | mutant (id) | why it survives |
|---|---|---|
| src/agents/revenue_anomalies.py:348 | `value > base.median` -> `value >= base.median` (`cmp-flip:_aov:cd09eda808`) | EQUIVALENT: `up` only differs when value == median, and then line 349 returns None (abs(value - median) * 100 = 0 < median * pct, pct >= 5), so no finding is ever built from it. |
| src/agents/revenue_anomalies.py:549 | `ctx.prec = 50` -> `49` (`const-tweak:judgement_facts:ab090ac62c`) | EQUIVALENT in practice: Decimal precision 49 vs 50 digits cannot change medians/ratios of cent amounts and order counts at these sizes. |
| src/agents/revenue_anomalies.py:549 | `ctx.prec = 50` -> `51` (`const-tweak:judgement_facts:b5b9601d8f`) | EQUIVALENT in practice: same, precision 51. |
| src/zbm_schema/revenue.py:48 | `lru_cache(maxsize=1)` -> `2` (`const-tweak:iana_zone_names:1961711f30`) | EQUIVALENT: function takes no arguments, one cache entry either way. |
| src/zbm_schema/revenue.py:56 | `lru_cache(maxsize=256)` -> `255` (`const-tweak:resolve_timezone:11099a5d51`) | EQUIVALENT: cache size affects speed only. |
| src/zbm_schema/revenue.py:56 | `lru_cache(maxsize=256)` -> `257` (`const-tweak:resolve_timezone:314da49d7c`) | EQUIVALENT: cache size affects speed only. |
| src/zbm_schema/revenue.py:85 | `len(value) <= ISO_INSTANT_MAX_CHARS` -> `<` (`cmp-flip:_iso_instant_text:e38bb2a4e1`) | EQUIVALENT: ISO_INSTANT_MAX_CHARS = 40 and the ISO pattern matches at most 35 characters, so a 40-char string is refused by the regex either way. |

Still a sample (seed 1, cap 40 of 411 and 40 of 99 mutants), not a census. `src/store_connector/revenue.py` and
the lane's edits to api.py, rr_report.py, store_connector/config.py and service.py are still not mutated.

## Reproduce

```bash
# /home/claude/notes/mut7/mut-m.json = the first run's config + "tests/test_lane_m_mutation_kills.py"
MUTATION=/home/claude/notes/mut7/mut-m.json /home/claude/tools/remote_test.sh eng-mutation-7-m detection-py
```
