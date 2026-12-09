# Mutation check: Lane C (re-check (rr_recheck)), lane head a813576

Run by Lane M (eng-mutation-2) on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-2-c-20261209` at the lane head (claude/rr-recheck-3-20261208 @ a813576). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. Lane M marks some as "likely equivalent" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48277620260 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48277620260). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_rr_recheck_e2e.py`, `tests/test_rr_recheck_race.py`, `tests/test_rr_recheck_restart.py`.
- Deselected (failing on the lane head without any mutant; old expectations kept):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.

## Raw counts

```
== services/detection-py/src/rr_recheck.py (sha256 c976109defb1)
generated 507, in scope 507, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 19.57..26.79 s; per-mutant timeout [97.85, 100.45, 107.95, 110.7, 112.15, 113.0, 115.5, 130.25, 131.1, 133.95] s
killed 18  survived 22  timeout 0  error 0  equivalent 0  score 0.45
```

```
== services/detection-py/src/rr_recheck_ledger.py (sha256 832555c2187f)
generated 204, in scope 204, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 22.06..26.02 s; per-mutant timeout [110.3, 110.45, 111.19999999999999, 112.35, 112.4, 113.6, 114.65, 116.35, 124.9, 130.1] s
killed 25  survived 12  timeout 3  error 0  equivalent 0  score 0.7
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code.

### src/rr_recheck.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 136 L | survived | const-tweak | `500` -> `501` <br>`const-tweak:<module>:c7a64b5006` | MAX_SNAPSHOT_ORDERS edge (500) untested. |
| 141 L | survived | const-tweak | `8000` -> `8001` <br>`const-tweak:<module>:64d823ffa7` | MAX_DAILY_ROWS edge (8,000) untested. |
| 142 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:<module>:6a4746a0b1` | MAX_OTHER_FIXES edge (recovery_reconciler.MAX_FIXES - 1) untested. |
| 144 L | survived | const-tweak | `10_000` -> `10001` <br>`const-tweak:<module>:b8e6d4fa0f` | MAX_RECORDS_PER_CLIENT module default (10,000) untested (tests that reach the tenant limit appear to pass a small max_records_per_client to the service). |
| 144 L | survived | const-tweak | `10_000` -> `9999` <br>`const-tweak:<module>:d7735afe74` | Same as above. |
| 164 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:<module>:b2803c5008` | NumberText min_length 1 -> 0. Likely EQUIVALENT if PLAIN_DECIMAL_PATTERN already refuses an empty string. |
| 191 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_Strict:38f0552453` | _Strict models are no longer frozen. Nothing asserts request-model immutability. |
| 277 L | survived | cmp-flip | `o.placed_at > self.taken_at` -> `(o.placed_at >= self.taken_at)` <br>`cmp-flip:RecheckSnapshot._orders_not_after_snapshot:fc301eedb8` | An order placed at EXACTLY snapshot.taken_at is refused. The edge is untested. |
| 324 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:RevenueInput:9cc6171e62` | RevenueInput.segments min_length 1 -> 2: a single-segment store is refused. No test sends exactly one segment. |
| 431 L | survived | return-none | `return str(v)` -> `return None` <br>`return-none:_utc_plain:8ed2163471` | _utc_plain renders a Decimal as None. No test checks a Decimal value rendered through this path. |
| 471 L | survived | const-tweak | `28` -> `29` <br>`const-tweak:_first_slot:c23524c918` | The monthly slot boundary moves from day 28 to day 29. No snapshot is taken on day 29-31 in the tests. |
| 628 L | survived | return-none | `return _no_figure("MODELED", f"{unit.status}:{unit.reason}", unit_id=unit.unit_id)` -> `return None` <br>`return-none:_modeled:f51f0cfa06` | A unit whose status is not recovery_measured loses its MODELED no-figure entry (None). No test has such a revenue unit. |
| 648 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:evaluate:f9c54909b1` | The public evaluate() returns the second element of _evaluate's tuple. The selected tests only drive the service and never call evaluate() directly. |
| 669 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_evaluate:5c2dcdd3c3` | fix.applied_by_human is constant True; no test asserts it. |
| 684 L | survived | const-tweak | `1000` -> `999` <br>`const-tweak:<module>:391b2d4541` | READ_PAGE 999: no test reads 1,000+ ledger entries. Likely equivalent. |
| 786 L | survived | cmp-flip | `held[0] != ids.snapshot_content` -> `(held[0] == ids.snapshot_content)` <br>`cmp-flip:RecheckService._admit:0924e341d2` | Inverted in-flight check: a snapshot id reserved by a concurrent request with OTHER content is not detected (and the same content is refused). The race tests do not overlap two requests on one snapshot id with different content. |
| 866 L | survived | stmt-delete | `self._sync()` -> `pass` <br>`stmt-delete:RecheckService._new:430edf4848` | No ledger re-read after LedgerConflict on write. In the tests' conflict cases the index is already current, so _recorded() still finds the record. |
| 878 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:RecheckService._new:daab9d789a` | Likely EQUIVALENT: a record written just now has one version, so versions[0] == versions[-1]. |
| 884 L | survived | const-tweak | `False` -> `True` <br>`const-tweak:RecheckService._new:9e33cef620` | reconcile(strict=False) -> strict=True after a successful write: a reconcile conflict there would now raise 409. No test produces a reconcile conflict on this path. |
| 914 L | survived | const-tweak | `503` -> `504` <br>`const-tweak:RecheckService._learn:026a61586d` | The HTTP status of LEDGER_STATE_UNREADABLE (503) is not asserted. |
| 968 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:RecheckService._reconcile:f802a0ad80` | No retry after the first LedgerConflict in _reconcile. No test makes the first reconcile write conflict. |
| 972 L | survived | raise-remove | `raise _result_conflict() from None` -> `pass` <br>`raise-remove:RecheckService._reconcile:8020714f51` | A strict reconcile conflict on the second attempt is swallowed. Untested. |

### src/rr_recheck_ledger.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 58 L | survived | const-tweak | `280` -> `279` <br>`const-tweak:<module>:b9c2adbbc3` | SUMMARY_MAX edge (280) untested: no test builds a summary of 280 chars (max-length ids). |
| 63 L | timeout | const-tweak | `1` -> `2` <br>`const-tweak:<module>:b45d1a25ea` | encode_time with a shifted epoch never ends (negative n): the tests hang. Caught only by the timeout (counted as detected). |
| 63 L | timeout | const-tweak | `1` -> `2` <br>`const-tweak:<module>:7623ca2d42` | Same as above (the other `1` in datetime(1, 1, 1)). |
| 111 L | timeout | const-tweak | `0` -> `1` <br>`const-tweak:encode_time:7113d111d9` | `if n == 0` -> `if n == 1`: the base-36 loop never ends for most inputs. Caught only by the timeout (counted as detected). |
| 189 L | survived | bool-flip | `len(text) > SUMMARY_MAX or not _RESULT_SUMMARY.fullmatch(text)` -> `(len(text) > SUMMARY_MAX and (not _RESULT_SUMMARY.fullmatch(text)))` <br>`bool-flip:result_summary:3cfce96aac` | A summary is refused only when it is BOTH too long AND malformed. No test builds an oversize or malformed result summary. |
| 190 L | survived | raise-remove | `raise LedgerStateError("a re-check summary does not fit the ledger's summary contract")` -> `pass` <br>`raise-remove:result_summary:d440b59e04` | The summary contract check never raises. Untested (as above). |
| 261 L | survived | raise-remove | `raise LedgerStateError("an rr_recheck supersession event is not in a format this build rea` -> `pass` <br>`raise-remove:parse_supersede:f86e4692fe` | A malformed supersession event is not refused at parse. No test feeds one. |
| 263 L | survived | bool-flip | `int(n) < 2 or not _consistent(status, code, after, "x")` -> `(int(n) < 2 and (not _consistent(status, code, after, 'x')))` <br>`bool-flip:parse_supersede:63c8534af8` | A supersession with n < 2 or inconsistent status/code/after is refused only when both are true. Untested. |
| 285 L | survived | raise-remove | `raise LedgerStateError("an rr_recheck ledger entry is not an event")` -> `pass` <br>`raise-remove:Index.apply_entry:22ea513f1e` | A ledger entry whose kind is not "event" is not refused. No test feeds one. |
| 291 L | survived | raise-remove | `raise LedgerStateError("an rr_recheck ledger entry is malformed")` -> `pass` <br>`raise-remove:Index.apply_entry:6a48cdd760` | A malformed entry (non-string field or another department) is not refused here. No test feeds one. |
| 311 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:Index._known:5434f24e15` | _known() reports a known, identical event id as new, so it would be applied twice. No test re-reads entries it already applied (cursor replay). |
| 331 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:Index.add_result:41a6b31842` | per_client counts +2 per result. No test reaches the tenant limit through the index's own count. |
| 353 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:Index.add_void_marker:a6e05c5cde` | rec.void_marked is never set. No test reads void_marked. |
| 354 L | survived | stmt-delete | `self.unmarked.pop(key40, None)` -> `pass` <br>`stmt-delete:Index.add_void_marker:1c8177b663` | A marked void stays in `unmarked`, so another void marker would be written. No test checks that a void marker is written once (e.g. after a restart). |
| 362 L | survived | bool-flip | `rec is None or n != len(rec.versions) + 1 or rec.current.status not in PRESENT_STATUSES` -> `(rec is None and n != len(rec.versions) + 1 and (rec.current.status not in PRESENT_STATUSE` <br>`bool-flip:Index.add_version:26349f3b52` | A supersession that does not follow the record's last version is refused only when all three conditions hold. No test feeds an out-of-order supersession. |

## Reproduce

```bash
cat > /tmp/mut-c.json <<'EOF'
{
 "modules": [
  "src/rr_recheck.py",
  "src/rr_recheck_ledger.py"
 ],
 "tests": [
  "tests/test_rr_recheck_e2e.py",
  "tests/test_rr_recheck_race.py",
  "tests/test_rr_recheck_restart.py"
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
MUTATION=/tmp/mut-c.json /home/claude/tools/remote_test.sh eng-mutation-2-c detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
