# Revenue Recovery, Lane W: wiring the re-check step and the report hand-off

Branch `claude/rr-wiring-1-20261208` (from the RR integration head `e3f8e43`: Lanes D, A, C, B merged). Built by
eng-wiring-1; not independently tested yet (no tester assigned). Fake data only.

Closes Lane H's open seam 2 (orchestrator-go has no fix or re-check step) with a real entrypoint, and records seam 6
(nothing hands the client report onward) as a founder decision: [report-handoff-seam.md](report-handoff-seam.md).

## The re-check step

```
POST /revenue-recovery/recheck-applied-fixes?client_id=<tenant>        orchestrator-go (operator bearer token)
  body {"findings": [...]}: the findings exactly as POST /revenue-recovery/scan returned them for the tenant
  cmd/orchestrator/main.go limitRequests (this route's body read whole, <= 2 MiB, then handed over; every other
                           route still discards its body) -> recheckHandler
  -> orchestrator.RunRecheck (internal/orchestrator/recheck.go; one run at a time, else 409 + Retry-After)
     1. checkRecheckRequest: tenant id; each finding passes the scan contract (checkFinding: this tenant, derived
        id, fields); <= 1,000; the same id twice only with the same content                    (400 / 422)
     2. detection-py POST /stores/snapshot (held snapshot; refusal -> 409/429/503 with its reason, nothing written);
        coverage.taken_at must be RFC 3339; more than 500 orders (the re-check route's cap) -> 422
     3. ledger-rust GET /ledger/verify (a chain that does not verify: nothing run or written)
     4. ledger-rust GET /ledger/entries (one read, as RecordedFindings). Round 2 (W2-1): the read must be whole -
        every seq from 0 with no gap and at least the verify verdict's count - else 503 LEDGER_READ_INCOMPLETE,
        nothing written (a caller-scoped read without rr_fix must not look like "nothing applied"). W2-2: an rr_fix
        applied record of the tenant whose id is not rrx.<plan_id>.applied -> 503 LEDGER_STATE_INVALID, nothing
        re-checked, the run recorded aborted (Lane B's reader refuses such an event the same way).
          - applied fixes: events department rr_fix, type rr_fix_plan_applied_by_human, subject = tenant,
            id rrx.<plan_id>.applied (Lane B; only id/type/department/subject are read, never the summary, whose
            format Lane B is changing rrx1 -> rrx2 on its AEGIS branch)
          - recorded findings: payload_sha256 of every rr_finding event of every COUNTED scan of the tenant
          - outcomes already recorded: rr_recheck_run_item events of this (client, fix, snapshot). A `rechecked`
            one (status in the closed set) is honoured while the fix is still applied: not re-checked again (item
            `already_recorded: true`, status/reason from the ledger; detection-py replays the full result). A skip or
            refusal counts only if it is exactly the event this step writes for its fields. Wiring-5 (AEGIS
            rt-siphon): ANY recorded outcome takes the fix out of the serial first phase of later runs, so a re-run
            always reaches the fixes no run has decided yet; `not_a_fix_plan` is final with no read (a Lane B plan
            id is the hash of the plan body, kind included) only when the plan's own applied record on the ledger
            also says kind=undo (Wiring-7: one detection-py answer never parks a fix the ledger calls a fix); every other recorded outcome is read again in the
            bounded parallel phase, not written again when unchanged, and a refusal is re-checked after new work
     5. ledger: rrk.<run_id>.started (department revenue_recovery)
     6. per applied plan, in ledger order (W2-4: none is started with less than 12 s left before the handler
        deadline; a run stopped by its own deadline answers 503 RUN_DEADLINE_REACHED, is recorded aborted with that
        reason, never "detection-py unreachable", and the next run continues where it stopped):
          detection-py GET /revenue-recovery/fix-plans/{plan_id}?client_id=   (Lane B: state, plan.kind, recheck_fix)
            refusal (PLAN_STALE, PLAN_NOT_FOUND, ...)  -> skipped fix_plan_refused (code kept)
            not the contract                            -> skipped fix_plan_out_of_contract
            kind undo, ledger applied record kind=undo  -> skipped not_a_fix_plan (final on later runs)
            kind undo, ledger applied record not undo   -> skipped fix_plan_out_of_contract (read again next run)
            state undone / not applied                  -> skipped fix_undone / fix_not_applied
          the finding: the caller's, used only if sha256(its JSON) is a payload hash a counted scan recorded for it
            not sent                                    -> skipped finding_not_supplied
            not what the ledger holds                   -> skipped finding_not_on_ledger (closes Lane H seam 8 here)
          detection-py POST /revenue-recovery/recheck {client_id, finding, fix: recheck_fix unchanged,
                                                       snapshot {snapshot_id, taken_at, client_id, orders, catalog}}
            result (same client, finding, fix, snapshot) -> rechecked, status + reason, result kept unchanged
            refusal (LEDGER_UNAVAILABLE, RECHECK_IN_PROGRESS, FIX_OF_ANOTHER_FINDING, ...) -> refused (code kept)
            unreachable / other status / out of contract -> the run stops: rrk.<run_id>.aborted, 502
          ledger: rrk.i.<sha(client,fix,snapshot)>.<sha(outcome)>  rr_recheck_run_item  (subject plan_id;
                  W2-3: keyed on the fix, snapshot and outcome, not the run, so a re-run reaching the same outcome
                  is the ledger's identical 200; payload = the outcome's fields, without the run id)
          (Wiring-9: no other event. Round 8's rrk.r.<key>.<run_id> rr_recheck_resend_refused events are no longer
                  written; where a ledger still holds them, nothing reads them.)
     7. ledger: rrk.<run_id>.completed (payload: hash of every item event), then GET /ledger/verify
  storage: ledger-rust (the run's events, department revenue_recovery; each re-check's own rr_recheck event is
           detection-py's); no process state
  answer: run_id, snapshot_id, snapshot_taken_at, applied_fixes, items[] (fix_id, finding_id, outcome, reason, code,
          status, recheck_id, result), ledger counts, ledger_verify. No total: each result keeps its figures per
          evidence class.
  next department: the items' `result` objects are exactly the re-check results `devtools/rr_report.py --rechecks`
          reads; the report itself has no receiver (report-handoff-seam.md).
```

Idempotency (round 2): the run id is random per request (like a scan id) and names only the started / completed /
aborted events. Each outcome is one event per (client, fix, snapshot, outcome), whichever run writes it; since the id
embeds the payload's hash, a 409 cannot come from a different outcome and is treated as ledger corruption (the run
stops). A re-run on the same snapshot sends no fix already recorded `rechecked` (while still applied); skipped and
refused fixes are decided again (plan read in the parallel phase; a refusal re-checked last, up to 8 at once), and a
new outcome is its own event. Wiring-9 (AEGIS red team at 15b52342, classified STRUCTURAL; replaces round 8's
per-attempt rr_recheck_resend_refused counts, which grew the ledger by one entry per refused fix per run, were cut at
the same ledger position every run, could be forged, and never counted a failing fix): phase-3 fairness keeps no state
of its own and writes nothing. A run's re-sends start in `resendStartOrder` (recheck.go): the first 4 positions are a
deterministic window at d = (this tenant's earlier runs x 4) mod S, counted from the `rrk.<run_id>.started` events
every run already writes; the next 4 a random window from sha256 of the run's own id; then the rest, cyclic, ledger
order breaking ties. The 8 workers' first starts are those 8 positions. One writer records each answer as its turn in
that start order comes, while later re-sends are still in flight; an answer the ledger already holds exactly is not
written again, so a run adds 2 entries (started, completed) plus one per changed outcome. A re-send that fails (no
closed code) is never recorded and halts further starts, every answer received is still recorded (start order), and
the failure named is the first in ledger order among re-sends that failed while the run's context was live; a ledger
append that fails is named first. Bound and conditions (stated in the code too): (1) a run whose phase 3 begins with
more than the 12 s reserve left starts the first min(8, S) positions at once; each answers within the client's 10 s;
the answer at start position p is recorded in that run if the appends of positions 0..p not already on the ledger fit
in what is left, at worst 2 s (0.5 s an append for p < 4, 0.25 s for p < 8; a ledger append that retries for longer
breaks this, and the run stops at its deadline, truthfully); (2) with no forged or concurrent run starts and every run
meeting (1), every fix of an unchanged phase-3 set is started and recorded within ceil(S/4) runs; a change of the set
(a fix answered `rechecked` leaves, a newly refused or re-applied fix enters) restarts that count; (3) whatever the
ledger holds, each run meeting (1) starts each fix among its first 8 with probability >= min(4, S)/S, independently
(the run id is drawn after the ledger read): not started within k such runs with probability <= (1 - 4/S)^k. Phase 1-2
still read every earlier fix's plan before phase 3 (8 at a time): if those reads alone outlast the budget, phase 3 never
starts (disclosed precondition, unchanged). Wiring-5: the deadline is checked before every plan read, every phase-2 item write and
every re-check sent again, and a call or write cut off because the run's own context ended is answered and recorded
as the deadline (503 RUN_DEADLINE_REACHED), never as the dependency. The 503 text says how many fixes with no
recorded outcome a re-run will take first, or that none are left (then a re-run repeats the re-verification). The `rrk.` prefix keeps run events out of the
scan fold (`recorded.go` reads only `rr.<32 hex>.` ids; unit-tested).

## Decisions and assumptions (stated, not asked: unattended night)

1. **Why the caller sends the findings.** The re-check route needs the finding as the detector wrote it. The ledger
   keeps only its SHA-256 and a 280-character summary (no cause, no methodology text, no customer id), and no route
   serves a recorded finding. Rather than invent a finding store or rebuild a finding from its summary, the step
   takes the findings the scan returned (the operator already keeps that JSON: it is the report CLI's input) and
   accepts one only when the ledger proves a counted scan recorded exactly it. A durable finding store, if wanted,
   is a design decision for Andre (it would change what the ledger keeps or add storage).
2. **The fix record comes from detection-py's GET route**, not the ledger (the ledger has only its hash). On e3f8e43
   Lane B keeps plans in process memory: after a detection-py restart the GET is `PLAN_NOT_FOUND` and the item is
   `skipped fix_plan_refused`. Lane B's AEGIS branch (`claude/rr-fix-3-20261208`) rebuilds state from the ledger, but
   documents that a plan whose content the held snapshot can no longer rebuild is `PLAN_STALE` for every action,
   GET included - after a restart and a sync of the fixed store, an applied plan may read `PLAN_STALE`. That is
   Lane B's open item; this step reports it per fix and never guesses the record.
3. **No sync.** Like the scan, the step reads the held snapshot (`/stores/snapshot`); the sync that makes it fresh
   (`/stores/sync`, an outbound store read) is the operator's or a scheduler's step, as for scans.
4. **Body on one route.** The orchestrator's middleware discarded every body; it now hands this one route's body to
   its handler, read whole and bounded (2 MiB) before the handler runs, exactly as before for the rest.

## Tests (`services/orchestrator-go`)

`cmd/orchestrator/recheck_run_test.go`, through the real routes and the production middleware (`limitRequests`):
a real scan of a fake connected store records findings; Lane B applied records are put on the ledger as
detection-py writes them; a fake detection-py answers the fix-plan read and the re-check (refusing unknown fields at
every level, as Lane C's model does):

- every applied fix found, once, for this tenant only; another tenant's record and a non-applied event type ignored;
  fixed plan re-checked on the current snapshot (id, taken_at, client, orders, catalog unchanged); undone fix, undo
  plan and missing finding skipped with their reasons; run recorded started / items / completed; the scan view
  (`GET /revenue-recovery/findings`) unchanged by the run's events;
- a finding whose content differs from what the scan recorded is never re-checked (`finding_not_on_ledger`);
- closed-code refusals (re-check 503 LEDGER_UNAVAILABLE, plan 409 PLAN_STALE) are item outcomes, the run completes;
- an unreadable re-check answer (500) stops the run: 502 without an address, `aborted` recorded;
- an answer naming another fix fails the run (contract);
- a store that is not connected: 409 NOT_CONNECTED, nothing read or written;
- request rules: 401 (no / wrong token), 400 (no client, extra query, bad client, no body, null findings, unknown
  field, two objects), 422 (another tenant's finding), 413 (> 2 MiB), a 100 KiB body accepted, GET 405;
- one run at a time (409 while a run is in flight).

Round 2: the tester's `w2_recheck_step_test.go` / `w2_recheck_fakes_test.go` (eng-wiring-2, merged unchanged) and
`TestRecheckRun_Round2ReasonCodesAndResume` (closed reason codes, resumed run, aborted record).

`internal/orchestrator/recheck_test.go`: the worst-case item summary fits 280 characters; run events are not folded
as scans; the body decoder accepts only `{"findings": [...]}`.

Cross-language check (ad hoc, not committed): a body built by the Go client from real `broken_store_flows.detect`
output validated against detection-py's real `rr_recheck.RecheckRequest` and evaluated (`not_fixed` on an unchanged
catalog).

## Open

- Not run against the real detection-py and ledger-rust in one process (as Lane H seam 3). The fix-plan view and the
  re-check result are read from fakes built from Lane B's and Lane C's code; the request body was validated against
  the real Python model ad hoc.
- Snapshot order cap mismatch: `/stores/snapshot` serves up to 1,000 orders, the re-check takes at most 500
  (`rr_recheck.MAX_SNAPSHOT_ORDERS`). The step refuses a larger snapshot up front (422, nothing run or written)
  instead of sending re-checks the route would refuse. Raising one cap or the other is Lane C's decision.
- A run is bounded by the orchestrator's 60 s handler budget (12 s kept in reserve); a long list takes several runs
  (1,000 fixes at 100 ms each: ~460 per run in the tester's test). Each run re-reads every fix plan it has not
  finished and re-sends the whole held snapshot per re-check: Lane C's request model (`RecheckSnapshot`) requires the
  snapshot's orders and catalog inline and has no snapshot reference, so the per-call body was left as it is (a
  reference would be a Lane C contract change).
- A resumed item carries status and reason from the ledger summary, not detection-py's full result (the ledger keeps
  only its hash).
- Deployment: with `LEDGER_CALLERS_FILE`, orchestrator-go's caller needs `read_departments: ["rr_fix"]` to see the
  applied records (production config, not done here).
- No pricing / revenue inputs are sent, so ESTIMATED and MODELED give no figure in a run (Lane C's documented
  behaviour without those inputs).
