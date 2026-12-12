# Contract: Lane B (fixer) -> Lane C (re-check): `recheck_fix`

Written Dec 11 2026, fix round 6 (falcon doctrine rule 1, cross-lane work). The seam is checked by
`services/detection-py/tests/test_rr_fix_recheck_seam.py`.

## What Lane B promises

- `POST /revenue-recovery/fix-plans/applied` answers `recheck_fix` only for a plan whose state is `applied`. A plan
  that was applied and then undone (state `undone`) has no `recheck_fix` in any answer: nothing it changed is still in
  place for Lane C to confirm. Create, approve and applied of an undone plan are refused (409 `PLAN_UNDONE`).
- `recheck_fix` has Lane C's `FixRecord` fields and nothing else: `fix_id` (the plan id, 46 characters), `finding_id`,
  `mode: "dry_run"`, `plan_steps`, `applied_by_human: true`, `applied_by` (an operator reference id, never a name or
  an e-mail address), `applied_at` (`YYYY-MM-DDTHH:MM:SSZ`, UTC).
- `plan_steps`: at most two lines per change step (one per product change; one per product for its variants'
  changes, with the variant count). So a plan of one change step gives one or two lines, whatever the variant count.
  Lane B's bound is `rr_fix.plan.RECHECK_MAX_PLAN_STEPS` (32).
- Each line is complete: it ends with its operation hint `(...)` and carries its step's idempotency key. At the
  schema's longest ids a line is under 300 characters, far inside `rr_fix.plan.RECHECK_MAX_PLAN_STEP_CHARS` (500).
  `human_steps` still cuts a line at that bound as a last guard; a test shows no line is ever cut.

## What Lane B refuses

- To send a `recheck_fix` for an undone plan, a superseded plan, or an approval that was never applied.
- To send more than `RECHECK_MAX_PLAN_STEPS` lines, or a line over `RECHECK_MAX_PLAN_STEP_CHARS` characters.

## What Lane C promises (rr_recheck on the Lane H integration branch, checked at 67071eb)

- `FixRecord.plan_steps`: 1 to `MAX_PLAN_STEPS` (32) lines of 1 to `MAX_PLAN_STEP_CHARS` (500) characters.
- `FixRecord` refuses `applied_by_human` other than true.

## What Lane C refuses

- More than 32 lines, a line over 500 characters, or a fix no person applied (422).

## How it is checked

- On Lane B's branch: lines are complete and within Lane B's bounds for every automatable option of every planted
  finding, for 1..50 variants, and at the schema's longest ids (`test_rr_fix_round6.py` R6).
- On the Lane H merge (Lane C present): every `recheck_fix` is validated by Lane C's own `rr_recheck.FixRecord`, and
  Lane B's two constants must equal Lane C's `MAX_PLAN_STEPS` and `MAX_PLAN_STEP_CHARS`; a second test shows Lane C's
  validator refuses 33 lines, a 501-character line and a fix not applied by a person (so the check can fail). On
  Lane B's branch alone these tests are skipped by name (`rr_recheck` is not on the branch).
