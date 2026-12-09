# Wiring map, Lane C (re-check and dollar count), Dec 8 2026

Branch `claude/rr-recheck-1-20261208`. Chain analysis: [recheck-chain.md](recheck-chain.md).

## Entrypoint

`POST /revenue-recovery/recheck` on detection-py (`services/detection-py/src/api.py`).

- Auth: `Authorization: Bearer <ZBM_SERVICE_TOKEN>` (`require_auth`, deny by default; 401 otherwise).
- Body: JSON, parsed by `wire_body(rr_recheck.RecheckRequest)` (pydantic JSON mode: money must be a JSON string,
  NaN refused, unknown fields refused). Body limit 25 MiB (21 MiB until Lane H added the snapshot `catalog`),
  computed from the model like every other route (`ROUTE_REQUEST_MODELS`); the snapshot carries at most 500 orders.
- Idempotency: (finding_id, fix_id, snapshot_id). A replay of the same request answers the stored result with
  header `Idempotent-Replay: true`, also after a restart (the result is recomputed and checked against the ledger's
  event: its payload hash, or the decision of its latest supersession). Times are compared as UTC instants.
- Bindings (AEGIS fix round 1, Dec 9): a fix id is bound to its finding AND its content (mode, plan steps, applied by,
  applied at); a snapshot id to its content. Both are read back from the ledger, so they hold across restarts.
- Ledger order binds (AEGIS fix round 2, Dec 9): the service learns every record, its own writes included, only by
  applying ledger entries in seq order (after each write it reads the ledger back before it answers). Two processes
  racing on one new fix id or snapshot id with different content can both be recorded: the first in ledger order
  binds, the later one is void (409 `FIX_ID_CONFLICT` / `SNAPSHOT_ID_CONFLICT` to its caller and on every replay,
  never a figure, in no history) and a marker event `rr_recheck_voided` (id `rrc.<key>.void`, summary
  `rrc2v <fix|snapshot> s=<snapshot_id>`) names it. Every process and every restart derives the same answer.

Request:

```json
{"client_id": "...", "finding": {<zbm_schema.Finding>},
 "fix": {"fix_id": "...", "finding_id": "rrf1-...", "mode": "dry_run", "plan_steps": ["..."],
         "applied_by_human": true, "applied_by": "<operator ref>", "applied_at": "<RFC 3339 with offset>"},
 "snapshot": {"snapshot_id": "...", "taken_at": "...", "orders": [<zbm_schema.Order>, ...]},
 "pricing": null | {"vertical", "numbers_consented", "business_numbers": [...], "finding_numbers": [...]},
 "revenue": null | {"segments", "fix_segments", "daily": [...], "other_fixes": [...], "promotions": [...]}}
```

Answers: 200 result; 401; 409 `RECHECK_KEY_CONFLICT` / `FIX_ID_CONFLICT` / `SNAPSHOT_ID_CONFLICT` /
`RECHECK_IN_PROGRESS` / `RECHECK_RESULT_CONFLICT` (the ledger holds another result for this key); 413; 415; 422
(schema, `FINDING_OF_ANOTHER_CLIENT`, `FIX_OF_ANOTHER_FINDING`, `RECHECK_INPUT_REFUSED`); 503 `LEDGER_UNAVAILABLE`
(the ledger could not be read, or did not confirm a write: the write may be recorded, retry the same request) / `LEDGER_STATE_UNREADABLE` (an rr_recheck entry this build cannot
read) / `RECHECK_STORE_FULL`. A snapshot taken at or before the fix is not refused: 200 `inconclusive`
`snapshot_not_after_fix`.

Ordering rule: a status is computed against the full history of the finding and fix (every other stored re-check,
whatever order they arrived in). A stored `not_fixed` / `recurred` that an earlier-dated `fixed` re-check, recorded
later, changes is superseded by event `rr_recheck_superseded` (id `rrc.<key>.v<n>`, payload naming the event it
supersedes and that event's payload hash); the original event is never rewritten. A replay answers the current
version with a `supersession` block.

Result (abridged): `status` (`fixed` | `not_fixed` | `recurred` | `inconclusive`), `reason`,
`recurred_after_snapshot_id`, `redetection` (method, detector calls, evidence refs such as `shopify:ord-3001`),
`recovered` = `{"OBSERVED": {...}, "ESTIMATED": {...}, "MODELED": {...}, "UNKNOWN": {...}}`, each with `figure`
null or `{low_usd, high_usd, unit}` (Decimal text, whole cents) and a `reason`; `UNKNOWN` never has a figure and
lists the classes that gave none. No total field exists. Every model in the request refuses unknown fields at every depth (strict subclasses of
the zbm_schema models: no silent currency tag); `taken_at` and `applied_at` later than now + 60 s are 422. The result store is capped per client (10,000) and
in all (50,000), no eviction.

## Map

```
POST /revenue-recovery/recheck                       (api.py: require_auth -> wire_body -> RECHECK.run)
  -> rr_recheck.RecheckService.run                   (references, idempotency key, conflicts, in-flight lock)
     -> rr_recheck.evaluate                          (pure, deterministic)
        -> REDETECTORS[finding.agent_id]
           abandoned-cart-coverage-v1 -> agents.recurrence_monitor.monitor  (RR-P4)
                                          -> agents.abandoned_cart_coverage.detect  (the real detector)
           anything else              -> inconclusive detector_not_on_build (Lane A joins here)
        -> agents.dollar_range.price                 (RR-P3)  -> recovered.ESTIMATED
        -> agents.recovery_reconciler.reconcile      (RR-P2)  -> recovered.MODELED
        -> OBSERVED: no source on this build
     -> store_connector.ledger.HttpLedger.read_events (before each re-check: the entries not read yet)
        -> ledger-rust GET /ledger/entries?department=rr_recheck&after_seq=<n>&limit=1000
        -> rr_recheck_ledger.Index                    (bindings, history, versions, from each event's summary)
     -> store_connector.ledger.HttpLedger.record      (existing client, department rr_recheck,
                                                       event rr_recheck_recorded, id rrc.<key>.result;
                                                       supersessions: rr_recheck_superseded, id rrc.<key>.v<n>;
                                                       void markers: rr_recheck_voided, id rrc.<key>.void)
        -> ledger-rust POST /ledger/events            (idempotent on event_id: 201 new, 200 identical, 409 conflict)
     -> read back (GET /ledger/entries) after every write, applied in seq order: the binding is decided there
     -> in-memory index and result cache              (only from ledger entries in seq order; rebuilt from the ledger)
  -> next department: orchestrator-go / the client report (rr_report) reads the result; not wired yet
```

Storage: ledger-rust is the system of record (durable, hash-chained: payload SHA-256 and a 280-character summary;
the summary carries the re-check's bindings, request hash, snapshot and evidence times and decision, format in
`rr_recheck_ledger.py`). detection-py process memory holds only an index and a cache of what the ledger says, read
back incrementally before every re-check. Choice (AEGIS fix round 1): reading the ledger back, not a local store,
keeps one source of truth, covers several processes, and makes a lost answer (recorded, response lost) findable by
the retry. Cost: one `GET /ledger/entries` per re-check (ledger-rust serves it from its per-department index).

Configuration: `DETECTION_LEDGER_URL`, `DETECTION_LEDGER_TOKEN_FILE` (shared with the store connector; one client per
department). Unset: every re-check is 503 `LEDGER_UNAVAILABLE`, nothing stored. In deployment the detection caller
must be scoped to `rr_recheck` in `LEDGER_CALLERS` as well as `rr_store` (a write caller reads its own departments,
which the re-check now needs; not done: production config).

Next department: not wired. Nothing calls this route yet (orchestrator-go has no re-check step), and `rr_report` does
not render re-check results. Both are open items.

## Changed files

AEGIS fix round 1 (Dec 9, branch `claude/rr-recheck-3-20261208`): `src/rr_recheck.py` (service, hashing, ordering
rule), `src/rr_recheck_ledger.py` (new: summary format and ledger index), `src/store_connector/ledger.py`
(`LedgerConflict`, `LedgerUnreadable`, `read_events`), `src/api.py` (comment only), `tests/test_rr_recheck_restart.py`,
`tests/_ledger_standin.py`, `tests/_recheck_child.py` (new), this file.

Round 0:

- `services/detection-py/src/rr_recheck.py` (new): request models, pipeline, service.
- `services/detection-py/src/api.py`: the route and its body-limit entry.
- `services/detection-py/src/store_connector/ledger.py`: optional `department` on `HttpLedger` and `ledger_from_env`
  (default `rr_store`, unchanged behaviour for the store connector).
- `services/detection-py/src/zbm_schema/limits.py`: `DATE_PATTERN` and `PLAIN_DECIMAL_PATTERN`, ASCII-safe for body
  sizing.
- `services/detection-py/tests/test_rr_recheck_e2e.py`, `tests/_recheck_fx.py` (new).
- `services/detection-py/tests/test_body_limits.py`: a worst-case body builder for the new route and an in-memory
  ledger for it. No existing expectation changed.
