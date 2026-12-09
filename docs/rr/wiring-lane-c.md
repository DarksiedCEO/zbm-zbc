# Wiring map, Lane C (re-check and dollar count), Dec 8 2026

Branch `claude/rr-recheck-1-20261208`. Chain analysis: [recheck-chain.md](recheck-chain.md).

## Entrypoint

`POST /revenue-recovery/recheck` on detection-py (`services/detection-py/src/api.py`).

- Auth: `Authorization: Bearer <ZBM_SERVICE_TOKEN>` (`require_auth`, deny by default; 401 otherwise).
- Body: JSON, parsed by `wire_body(rr_recheck.RecheckRequest)` (pydantic JSON mode: money must be a JSON string,
  NaN refused, unknown fields refused). Body limit 25 MiB (21 MiB until Lane H added the snapshot `catalog`),
  computed from the model like every other route (`ROUTE_REQUEST_MODELS`); the snapshot carries at most 500 orders.
- Idempotency: (finding_id, fix_id, snapshot_id). A replay of the same request answers the stored result with
  header `Idempotent-Replay: true`.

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
`RECHECK_IN_PROGRESS`; 413; 415; 422 (schema, `FINDING_OF_ANOTHER_CLIENT`, `FIX_OF_ANOTHER_FINDING`,
`RECHECK_INPUT_REFUSED`); 503 `LEDGER_UNAVAILABLE` / `RECHECK_STORE_FULL`.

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
     -> store_connector.ledger.HttpLedger.record      (existing client, department rr_recheck,
                                                       event rr_recheck_recorded, id rrc.<key>.result)
        -> ledger-rust POST /ledger/events            (idempotent on event_id: 201 new, 200 identical, 409 conflict)
     -> in-memory result store                        (only after the ledger recorded it)
  -> next department: orchestrator-go / the client report (rr_report) reads the result; not wired yet
```

Storage: ledger-rust (durable, hash-chained: payload SHA-256 and a 280-character summary); detection-py process
memory (results for idempotency and recurrence; lost on restart, see open items).

Configuration: `DETECTION_LEDGER_URL`, `DETECTION_LEDGER_TOKEN_FILE` (shared with the store connector; one client per
department). Unset: every re-check is 503 `LEDGER_UNAVAILABLE`, nothing stored. In deployment the detection caller
must be scoped to `rr_recheck` in `LEDGER_CALLERS` as well as `rr_store` (not done: production config).

Next department: not wired. Nothing calls this route yet (orchestrator-go has no re-check step), and `rr_report` does
not render re-check results. Both are open items.

## Changed files

- `services/detection-py/src/rr_recheck.py` (new): request models, pipeline, service.
- `services/detection-py/src/api.py`: the route and its body-limit entry.
- `services/detection-py/src/store_connector/ledger.py`: optional `department` on `HttpLedger` and `ledger_from_env`
  (default `rr_store`, unchanged behaviour for the store connector).
- `services/detection-py/src/zbm_schema/limits.py`: `DATE_PATTERN` and `PLAIN_DECIMAL_PATTERN`, ASCII-safe for body
  sizing.
- `services/detection-py/tests/test_rr_recheck_e2e.py`, `tests/_recheck_fx.py` (new).
- `services/detection-py/tests/test_body_limits.py`: a worst-case body builder for the new route and an in-memory
  ledger for it. No existing expectation changed.
