# Revenue Recovery re-check chain (Lane C, Dec 8 2026)

What the four existing RR proof modules in `services/detection-py/src/agents/` do today, what they take and give, and
what was missing to run them in order after a fix. Read from the code at base commit 87e98a58. The pipeline that now
runs them is `services/detection-py/src/rr_recheck.py` (wiring: [wiring-lane-c.md](wiring-lane-c.md)).

Founder decisions this chain follows (Dec 8 2026): the first leak type is broken store flows (Lane A builds that
detector in parallel), and fixes are dry-run only (ADR 0020: the store connection is read-only). So a "fix" is a
recorded change plan that a person applied by hand, and a re-check is a re-detection on a snapshot taken later.

## The four modules today

| Module | Agent | Job | Input | Output |
|---|---|---|---|---|
| `fix_verifier.py` | RR-P1 `fix-verifier-v1` | Re-run the exact detector check that found a leak, after a fix, and say VERIFIED / FAILED / INCONCLUSIVE with a before/after evidence pair | `verify(finding, before, recheck, consents, history)`: a finding with detector id, version, code hash, scope and input/evidence hashes; the stored before-inputs; a re-check with 2-3 harness renders of the same scope at day 0/7/30 after the fix day; contact consents | `VerifyRecord` (result, one reason, hashes of before/after inputs and evidence, replays run) |
| `recurrence_monitor.py` | RR-P4 `recurrence-monitor-v1` | Watch every verified fix once a month and alert when the leak comes back; scan for leaks no fix covers | `monitor(request)`: client, monthly schedule (first run on day 1-28, `as_of`), the fixes RR-P1 verified (`verified_at`), consents, the runs that happened with one payload per business and detector (RR-S3 renders, cart orders, RR-S1 form tests, RR-S4 profile, RR-S5 reviews) | `MonitorResult`: per slot, each live fix is `still_fixed`, `recurred` (with evidence), `pending`, `unchecked` (reason), `not_yet_due` or `superseded`; newly found leaks; alerts |
| `dollar_range.py` | RR-P3 `dollar-range-v1` | Price each leak found in a scan as a sourced low/high monthly range, before any fix | `price(request)`: client (vertical, numbers consent, business numbers) and 1-64 findings (detector id, leak class, finding numbers) | one line per finding: `priced` (low/high `USD per month`, factors, sources, assumptions) or `person_prices` with a reason; no total |
| `recovery_reconciler.py` | RR-P2 `recovery-reconciler-v2` | Turn VERIFIED fixes into a recovered-revenue range by ratio-adjusted difference-in-differences against a same-season control, or say exactly why not | `reconcile(store, as_of=)`: store id, segments, daily revenue rows per segment, fixes with `verify_status`, promotions | `ReconcileReport`: one unit per overlapping fix group, `recovery_measured` with an outward-rounded cents range over the 28-day post window, or another status with its reason; totals of measured units |

`src/rr_report.py` (ADR 0020 section 8) renders a scan's findings for a client: every figure carries its evidence
class (OBSERVED, ESTIMATED, MODELED; UNKNOWN has no figure), only OBSERVED is quotable, and there is no grand total:
classes are never added together.

All four are deterministic, read no clock, make no network or LLM call, and refuse malformed input with ValueError.
Money: RR-P2 works in integer cents with a private Decimal context; RR-P3 in `fractions.Fraction`, rounded outward to
cents. Both return dollars as decimal strings.

## Why they did not run in order after a fix

1. **No entrypoint.** None of the four was reachable from a route, a CLI or a scheduler: each was a pure function
   called only by its own tests.
2. **RR-P1 cannot replay a store flow.** Its replay registry (`REPLAYABLE`) holds only RR-S3 (`tap_to_call`), and
   its inputs are page renders of a scope (viewports) at day 0/7/30, not store snapshots. A cart-flow or other store
   finding always comes back `detector_not_on_build`. Store flows need their own re-detector (below).
3. **RR-P4 expects verified fixes and a monthly schedule.** It is the module that can actually replay a store
   detector over a snapshot's orders (abandoned carts), but it takes fixes "verified" by RR-P1 at `verified_at` and
   a monthly slot plan. Nothing turned a dry-run fix record ("a person applied this plan at T") into that shape.
4. **RR-P2 expects a `verify_status` per fix.** Nothing produced it from a re-check.
5. **RR-P3 prices before the fix**, not after; nothing said when its price may stand in for a recovery.
6. **No fix record, no snapshot identity, no idempotency.** There was no model of a dry-run fix (who applied it,
   when, which plan), no rule tying a re-check to (finding, fix, snapshot), and no record of a re-check's result.
7. **No ledger write for a re-check.** The ledger client that exists (`store_connector/ledger.py`, `HttpLedger`) was
   hard-wired to department `rr_store`.
8. **No recurrence memory.** "Recurred" needs an earlier "fixed" for the same finding and fix; nothing kept one.

## What the pipeline now does (rr_recheck.py)

1. Gate: the snapshot must be taken after the fix was applied (else `inconclusive` `snapshot_not_after_fix`).
2. Re-detect with the finding's registered re-detector (`REDETECTORS`, keyed by detector agent id). On this build:
   `abandoned-cart-coverage-v1` (the store's abandoned-cart recovery flow) through RR-P4, with the fix as verified at
   `applied_at` and one slot read at the snapshot. Any other detector: `inconclusive` `detector_not_on_build`.
3. Status: `fixed` / `not_fixed` / `recurred` (an earlier stored `fixed` for the same finding and fix, and all the
   leak evidence dated after that snapshot; evidence from before it is `not_fixed` `leak_missed_by_earlier_recheck`)
   / `inconclusive` (with the monitor's reason).
4. Dollars per class, figure only when `fixed`: OBSERVED none (no snapshot record ties revenue to the fix);
   ESTIMATED from RR-P3; MODELED from RR-P2 with this fix as VERIFIED/FAILED/INCONCLUSIVE. Never summed.
5. Record on the ledger (department `rr_recheck`, existing client), then store for idempotency on
   (finding_id, fix_id, snapshot_id).

## Still missing (open items)

- **Lane A's broken-store-flow detector is not on this build.** It joins by one `REDETECTORS` entry: a function
  `RecheckRequest -> Redetection` that replays that detector on the snapshot. `zbm_schema.LeakCategory` is a closed
  enum, so its findings also need a new category value before a `Finding` can carry them.
- **RR-P1 is not in the chain** (see 2 above). Bringing it in needs a store-snapshot replay in its registry, or a
  decision that RR-P4's replay is the re-check for store flows.
- **OBSERVED recovered dollars.** No snapshot field links a recovered cart to the order it became, and live Shopify
  snapshots do not read abandoned checkouts at all (ADR 0020 translate coverage: they hold customer contact
  details). On a live snapshot the cart flow therefore comes back `no_evidence` (fail closed).
- **Durable result store.** Results are kept in process memory. After a restart a replay recomputes the same
  result and the ledger answers 200 (same event id, same payload), but earlier `fixed` results are forgotten, so a
  recurrence would read `not_fixed`. A durable store, or a ledger read client (`GET /ledger/entries` filtered by
  department), is needed.
- **Ledger caller scope.** In deployment detection-py's ledger token is scoped to `rr_store` only
  (docs/deploy/railway.md). `rr_recheck` must be added to its `LEDGER_CALLERS` entry, or every re-check is 503
  `LEDGER_UNAVAILABLE` (fail closed). This is a production config change for Andre/ops.
- **Per-caller auth.** The route uses the service's shared bearer token like every other detection-py route; there
  is no per-caller permission model in this service yet (documented gap in `api.py`).
- **RR-P4's `RECOVERY_GRACE`** (24 h) is its own UNVERIFIED guess.
