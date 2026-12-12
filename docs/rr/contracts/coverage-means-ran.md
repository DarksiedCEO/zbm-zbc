# Contract: "covered" means the check ran (Falcon sweep C6-01, Dec 11 2026)

Parties: detection-py store connector (coverage note), orchestrator-go (scan), detection-py `rr_report` (client report).

## What each side promises

- **detection-py store connector** (`store_connector/service.py`): the snapshot's coverage note says, per check id,
  whether the store's DATA feeds that check (`agents.<id>.covered`) and why. It makes no claim that any check ran.
- **orchestrator-go** (`internal/orchestrator`): `ScanResult.agents_run` lists exactly the checks this scan called,
  and is always sent (never omitted). It reads `covered` by exact key, the way rr_report does. When every check the
  note marks covered ran, `store_coverage` is the note's bytes unchanged. Otherwise only the entries of the covered
  checks missing from `agents_run` change, to `{"covered": false, "why": NotRunWhy}`; every other value keeps its JSON
  text (no HTML escaping) and the top-level members are re-written compactly in sorted key order
  (`coverage_honest.go`). The ledger's started record names only checks that ran (unchanged, AEGIS golive-rr L5).
- **rr_report**: a check is shown covered ("yes") only if the coverage note marks it covered AND the scan's
  `agents_run` names it. Otherwise it is NOT COVERED with the note's reason, or with `NOT_RUN_WHY` when it was fed
  but not run. Its findings count is shown as "—", never "0".

## What each side refuses

- rr_report refuses a scan with no `agents_run`, or one that is not a list of check-id strings (`ReportInputError`):
  a check is never reported covered from the coverage note alone (Andre, Dec 11 2026 15:46, named approval Q-SF1-1).
- orchestrator-go fails the scan (nothing written) on a coverage note two readers could read differently: no
  `agents` object; a duplicate key at the top level, in `agents` or in an entry; a key that differs from `agents` or
  `covered` only in case; an entry without a boolean `covered`; anything after the note; or a reading that
  disagrees with the client's (`internal/client/store.go`, case-insensitive) one (round 3, rt-counterfeit).

## Known limits (open items)

- coupon-leaks-v1 and revenue-anomalies-v1 have no orchestrator call yet; until they are wired, both are reported
  NOT COVERED whenever their switch is on.

## Checks

- `services/detection-py/tests/test_sweepfix_c6_unrun_covered.py` (report rule, property test, parity)
- `services/orchestrator-go/internal/orchestrator/coverage_honest_test.go`,
  `services/orchestrator-go/cmd/orchestrator/store_unrun_coverage_test.go` (orchestrator rule, byte parity)
- `services/detection-py/tests/test_sweepfix_c6_contract.py` (both sides give the same reason text; this file names
  every check above)
