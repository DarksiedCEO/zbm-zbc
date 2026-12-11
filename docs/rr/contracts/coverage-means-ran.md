# Contract: "covered" means the check ran (Falcon sweep C6-01, Dec 11 2026)

Parties: detection-py store connector (coverage note), orchestrator-go (scan), detection-py `rr_report` (client report).

## What each side promises

- **detection-py store connector** (`store_connector/service.py`): the snapshot's coverage note says, per check id,
  whether the store's DATA feeds that check (`agents.<id>.covered`) and why. It makes no claim that any check ran.
- **orchestrator-go** (`internal/orchestrator`): `ScanResult.agents_run` lists exactly the checks this scan called,
  and is always sent (never omitted). `store_coverage` is the note's bytes unchanged, EXCEPT that a check the note marks
  covered but missing from `agents_run` is passed on as `{"covered": false, "why": NotRunWhy}`
  (`coverage_honest.go`). The ledger's started record names only checks that ran (unchanged, AEGIS golive-rr L5).
- **rr_report**: a check is shown covered ("yes") only if the coverage note marks it covered AND the scan's
  `agents_run` names it. Otherwise it is NOT COVERED with the note's reason, or with `NOT_RUN_WHY` when it was fed
  but not run. Its findings count is shown as "—", never "0".

## What each side refuses

- rr_report refuses a scan with no `agents_run`, or one that is not a list of check-id strings (`ReportInputError`):
  a check is never reported covered from the coverage note alone (Andre, Dec 11 2026 15:46, named approval Q-SF1-1).
- orchestrator-go fails the scan (nothing written) if it must correct a coverage note that has no `agents` object.

## Known limits (open items)

- coupon-leaks-v1 and revenue-anomalies-v1 have no orchestrator call yet; until they are wired, both are reported
  NOT COVERED whenever their switch is on.

## Checks

- `services/detection-py/tests/test_sweepfix_c6_unrun_covered.py` (report rule, property test, parity)
- `services/orchestrator-go/internal/orchestrator/coverage_honest_test.go`,
  `services/orchestrator-go/cmd/orchestrator/store_unrun_coverage_test.go` (orchestrator rule, byte parity)
- `services/detection-py/tests/test_sweepfix_c6_contract.py` (both sides give the same reason text; this file names
  every check above)
