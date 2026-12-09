# Mutation check: Lane B (fix plans (rr_fix)), lane head c5c08c0

Run by Lane M (eng-mutation-2) on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-2-b-20261209` at the lane head (claude/rr-fix-3-20261208 @ c5c08c0). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. Lane M marks some as "likely equivalent" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48277609241 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48277609241). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_rr_fix_e2e.py`, `tests/test_rr_fix_ledger_order.py`, `tests/test_rr_fix_plan.py`, `tests/test_rr_fix_races.py`, `tests/test_rr_fix_restart.py`, `tests/test_rr_fix_revenant.py`.
- Deselected (failing on the lane head without any mutant; old expectations kept):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.

## Raw counts

```
== services/detection-py/src/rr_fix/state.py (sha256 5c1bc7ae1c0f)
generated 275, in scope 275, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 20.98..29.07 s; per-mutant timeout [104.9, 106.7, 106.85000000000001, 107.2, 108.80000000000001, 109.7, 110.05000000000001, 139.55, 141.3, 145.35] s
killed 24  survived 16  timeout 0  error 0  equivalent 0  score 0.6
```

```
== services/detection-py/src/rr_fix/service.py (sha256 a02afdfdb83c)
generated 277, in scope 277, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 18.72..28.69 s; per-mutant timeout [93.6, 99.0, 108.10000000000001, 109.55, 117.69999999999999, 131.3, 136.05, 138.15, 139.95, 143.45000000000002] s
killed 27  survived 13  timeout 0  error 0  equivalent 0  score 0.675
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code.

### src/rr_fix/state.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 62 L | survived | const-tweak | `280` -> `281` <br>`const-tweak:<module>:bc59939a9c` | SUMMARY_MAX edge (280) untested: no test reads a 280- or 281-char rr_fix summary. |
| 92 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:Event:755fd29fa0` | Event is no longer frozen. Nothing asserts the immutability of a parsed event. |
| 113 L | survived | cmp-flip | `len(summary) > SUMMARY_MAX` -> `(len(summary) >= SUMMARY_MAX)` <br>`cmp-flip:parse:66c323b36e` | A summary of exactly 280 chars is refused. The edge is untested. |
| 114 L | survived | raise-remove | `raise LedgerStateError("an rr_fix event is not in a format this build reads")` -> `pass` <br>`raise-remove:parse:c211ac4bbc` | parse() no longer refuses a bad payload sha or an oversize summary (a bad event id then fails on m_id=None with AttributeError, not LedgerStateError). No test feeds parse() such an entry. |
| 331 L | survived | return-falsy | `return cur is not None and cur.applied is not None and not cur.undone` -> `return False` <br>`return-falsy:finding_locked:f5bdbb102b` | finding_locked() always False: an applied, not-undone plan no longer locks its finding in the fold (_created line 367, _reselected line 409). No test replays a ledger where a second fix plan is created or reselected for a locked finding. The service's own write-time checks may be what the E2E exercises. |
| 331 L | survived | return-none | `return cur is not None and cur.applied is not None and not cur.undone` -> `return None` <br>`return-none:finding_locked:c726f1b0bc` | Same as above (None is falsy). |
| 359 L | survived | return-falsy | `return "PLAN_NOT_FOUND"` -> `return ''` <br>`return-falsy:_created:b524c3082e` | An undo whose parent is unknown is still inert, but with reason ''. No test pins inert_reason for this case. |
| 368 L | survived | return-falsy | `return "FINDING_HAS_APPLIED_PLAN"` -> `return ''` <br>`return-falsy:_created:1e867af956` | A fix plan created on a locked finding is still inert, but with reason ''. No test pins the inert_reason text. |
| 378 L | survived | return-none | `return "PLAN_STATE"` -> `return None` <br>`return-none:_approved:f9d257fc98` | A repeated or out-of-order approval (n <= last approved n) is folded as VALID instead of inert. No test replays a duplicate approval event. |
| 390 L | survived | return-falsy | `return "PLAN_NOT_FOUND"` -> `return ''` <br>`return-falsy:_voided:c36f27e3e9` | A void of an unknown plan is inert with reason ''. inert_reason is not pinned. |
| 390 L | survived | return-none | `return "PLAN_NOT_FOUND"` -> `return None` <br>`return-none:_voided:c50a72e550` | A void of an unknown plan is folded as valid (no inert record). Untested. |
| 410 L | survived | return-none | `return "FINDING_HAS_APPLIED_PLAN"` -> `return None` <br>`return-none:_reselected:adbc9e5eed` | Reselecting a superseded plan while its finding is locked is folded as valid. Untested (needs a replayed ledger). |
| 419 L | survived | return-none | `return "PLAN_NOT_FOUND"` -> `return None` <br>`return-none:_applied:f22011b12c` | An applied event for an unknown plan is folded as valid (no inert record, nothing applied). Untested. |
| 424 L | survived | cmp-flip | `st.steps[k][1] != e.plan_id` -> `(st.steps[k][1] == e.plan_id)` <br>`cmp-flip:_applied:87f6cb6d9e` | The step-already-applied check is inverted: an applied event whose step keys belong to ANOTHER plan is accepted at fold time. No replayed ledger has two plans sharing a step key (the service's write-time check at line 448 / 491 guards the live path). |
| 428 L | survived | return-falsy | `return "PLAN_STATE"` -> `return ''` <br>`return-falsy:_applied:6d33621523` | An undo applied with a non-applied parent is still inert, but with reason ''. inert_reason is not pinned. |
| 451 L | survived | cmp-flip | `(have.event_type, have.summary, have.payload_sha256) != (ev.event_type, ev.summary, ev.pay` -> `((have.event_type, have.summary, have.payload_sha256) == (ev.event_type, ev.summary, ev.pa` <br>`cmp-flip:apply_event:55aeffc3e0` | Inverted duplicate check: an event id re-read with DIFFERENT content is accepted silently, and an identical re-read raises. No test folds the same event id twice (identical or conflicting) through apply_event. |

### src/rr_fix/service.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 72 L | survived | const-tweak | `10_000` -> `9999` <br>`const-tweak:<module>:d7735afe74` | MAX_PLANS_PER_CLIENT edge (10,000) untested. |
| 73 L | survived | const-tweak | `50_000` -> `49999` <br>`const-tweak:<module>:58612a78e3` | MAX_PLANS edge (50,000) untested. |
| 75 L | survived | const-tweak | `1000` -> `999` <br>`const-tweak:<module>:391b2d4541` | READ_PAGE 999: no test reads 1,000+ ledger entries. Likely equivalent unless a page boundary matters. |
| 75 L | survived | const-tweak | `1000` -> `1001` <br>`const-tweak:<module>:ccc0f12234` | READ_PAGE 1001: same as above. |
| 97 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:_iso:e496626266` | Likely EQUIVALENT: the strftime format has no fractional seconds, so replace(microsecond=1) prints the same text. |
| 120 L | survived | return-falsy | `return f"FixPlanService(gate={self._gate!r})"` -> `return ''` <br>`return-falsy:FixPlanService.__repr__:d0c0eb07f6` | __repr__ returns ''. No test pins the repr (e.g. that it names the gate and no secret). |
| 120 L | survived | return-none | `return f"FixPlanService(gate={self._gate!r})"` -> `return None` <br>`return-none:FixPlanService.__repr__:d7c5e2b1fe` | __repr__ returns None. Same as above. |
| 201 L | survived | const-tweak | `2` -> `3` <br>`const-tweak:FixPlanService._locked:c41c251529` | Likely EQUIVALENT: with attempts (1, 3) a second _Moved ends the loop and line 211 raises the same LEDGER_STATE_INVALID. |
| 210 L | survived | raise-remove | `raise FixError("LEDGER_STATE_INVALID") from None` -> `pass` <br>`raise-remove:FixPlanService._locked:291f77a783` | Likely EQUIVALENT: the same error is raised at line 211 after the loop ends. |
| 343 L | survived | raise-remove | `raise` -> `pass` <br>`raise-remove:FixPlanService._check_store_at_applied:ab0a7d14b5` | Re-raise removed: a FixError other than FINDING_GONE / PLAN_STALE from the store check at apply time is swallowed, and apply continues to changes_not_in_place. No test makes that store check fail with another code (e.g. store unreachable) during apply. |
| 446 L | survived | raise-remove | `raise FixError("PLAN_STATE")` -> `pass` <br>`raise-remove:FixPlanService._approve:2e9225f1d1` | Approving a plan that is approved / applied / undone / superseded is no longer refused here. No test approves a plan in those states, or a later check gives the same answer. |
| 491 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:FixPlanService._record_applied:dbad105769` | prior[1] -> prior[0] compares the step's body sha with plan_id (always unequal), so re-applying the SAME plan's step keys raises STEP_ALREADY_APPLIED. No test replays an apply of the same plan through this path (an earlier idempotency short-circuit may answer first). |
| 494 L | survived | raise-remove | `raise FixError("STEP_KEY_CONFLICT")` -> `pass` <br>`raise-remove:FixPlanService._record_applied:819054aaf1` | STEP_KEY_CONFLICT (same plan, same key, different body) is never raised. Untested. |

## Reproduce

```bash
cat > /tmp/mut-b.json <<'EOF'
{
 "modules": [
  "src/rr_fix/state.py",
  "src/rr_fix/service.py"
 ],
 "tests": [
  "tests/test_rr_fix_e2e.py",
  "tests/test_rr_fix_ledger_order.py",
  "tests/test_rr_fix_plan.py",
  "tests/test_rr_fix_races.py",
  "tests/test_rr_fix_restart.py",
  "tests/test_rr_fix_revenant.py"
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
MUTATION=/tmp/mut-b.json /home/claude/tools/remote_test.sh eng-mutation-2-b detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
