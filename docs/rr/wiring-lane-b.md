# Wiring map, Lane B (fixer), Dec 8 2026

Branch `claude/rr-fix-1-20261208`. Founder decisions of Dec 8 22:15 PT: the first sellable leak type is **broken
store flows** (Lane A, [broken-store-flows.md](broken-store-flows.md)); Shopify write access stays forbidden
(ADR 0020). So a fix is a **dry-run change plan**: data a person applies by hand in the store's own admin. Nothing in
this lane has a write client, a store credential or a network call other than the evidence-ledger record
(`rr_fix.LIVE_ENABLED = False`; a test greps the package for any HTTP or socket client).

This branch contains Lane A's branch (`claude/rr-leak-1-20261208` at `ec2abca`, merged unchanged: the detector, the
catalog schema and the catalog read path the plans need) and Lane C's `store_connector/ledger.py` verbatim (the
optional `department` argument, so the fixer writes its own department). Neither lane's files were edited.

## Chain

```
finding id ──POST /revenue-recovery/fix-plans──▶ decision plan (state draft)
           ──POST /revenue-recovery/fix-plans {choices}──▶ change plan (state ready; supersedes the draft)
           ──POST /revenue-recovery/fix-plans/approve  (approval token)──▶ approved
           ── a person applies it in the store's admin (ZBM never writes)
           ──POST /revenue-recovery/fix-plans/applied  (approval token)──▶ applied + recheck_fix
           ──POST /stores/sync (a later snapshot) ──▶ Lane C POST /revenue-recovery/recheck {fix: recheck_fix}
optional:  ──POST /revenue-recovery/fix-plans/undo ──▶ undo plan ──approve──▶ applied ──▶ fix plan "undone"
```

## Entrypoints (detection-py `src/api.py`)

All need `Authorization: Bearer <ZBM_SERVICE_TOKEN>` (`require_auth`, deny by default). Bodies are strict JSON
(`wire_body`, unknown fields refused) and small: the four POST routes are in `SMALL_BODY_ROUTES` (64 KiB), because
the plan route reads the catalog from the client's held snapshot instead of the request. New plans and records
answer 201; replays answer 200 with `Idempotent-Replay: true`. Errors: `{"detail": {"code", "message"}}` with a
closed code (`rr_fix/errors.py`), or the store connector's own `{"detail": {"reason", "message"}}` when the held
snapshot is refused (NOT_CONNECTED, NOT_SYNCED, SNAPSHOT_STALE, STORE_READS_DISABLED, COMPLIANCE_*).

| Route | Body | Extra auth | Does |
|---|---|---|---|
| `POST /revenue-recovery/fix-plans` | `client_id`, `finding_id`, `choices` (`{"s1": "<option_id>"}`, optional) | — | re-runs the detector on the held snapshot's catalog, requires it to produce the finding, builds the plan |
| `POST /revenue-recovery/fix-plans/approve` | `client_id`, `plan_id`, `plan_sha256`, `approver` | `X-Andre-Approval-Token` | approves exactly that hash, after re-checking the store now |
| `POST /revenue-recovery/fix-plans/applied` | `client_id`, `plan_id`, `plan_sha256`, `step_keys`, `applied_by`, `applied_at` | `X-Andre-Approval-Token` | records that a person applied it; answers `recheck_fix` |
| `POST /revenue-recovery/fix-plans/undo` | `client_id`, `plan_id` | — | builds the exact reverse plan of an applied fix plan |
| `GET /revenue-recovery/fix-plans/{plan_id}?client_id=` | — | — | plan, state, approval, applied record, audit entries |

`approver` and `applied_by` are operator reference ids (`[A-Za-z0-9][A-Za-z0-9._:-]{0,63}`), never names or e-mail
addresses, as in Lane C's `FixRecord`.

## Modules

```
api.py fix_plan_* routes
  -> rr_fix.service.FixPlanService          per-client lock; registry; state machine; caps; record-first
     -> api._HeldSnapshots -> store_connector.service.StoreService.snapshot   (held snapshot; no outbound call)
     -> agents.broken_store_flows.detect     (Lane A's detector, re-run on the snapshot's catalog)
     -> rr_fix.plan                         (pure: build_fix_plan / build_undo_plan / seal / stale_changes)
     -> rr_fix.gate.ApprovalGate            (approval token; FounderGate pattern from creative-py / bizdev-py)
     -> store_connector.ledger.HttpLedger    (department rr_fix) -> ledger-rust POST /ledger/events
     -> in-process audit chain               (append-only, each entry hashes the previous one)
```

## Plan format (`zbm-rr-fix-plan/v1`)

`executes: false`, `requires_human_approval: true`, `live_enabled: false`, `applies_by` (the person, in the admin),
`api_version: 2026-10`, `kind` (`fix` / `undo`), `case`, `finding_id`, `finding_sha256` (the finding without
`detected_at`), `choices`, `snapshot` (`objects`: the pre-change state of every object the finding or any option
touches, plus `sha256`), `steps`, `approvable`, `idempotency_key`, `plan_sha256` (SHA-256 of the canonical JSON of
everything else), `plan_id` = `rrfp1-` + 40 hex. The snapshot id the catalog came from is not in the plan (every
sync gets a new id even for an unchanged store); it is kept next to the plan (`source_snapshot_id`) and on the
ledger.

A `decision` step lists options. A `change` step carries `changes`: `object_type`, `object_id`, `field`,
`current_value` (from the snapshot), `proposed_value`, `action`, `operation` (`name`, `verified`, `source`),
`reason`; and its own `idempotency_key`.

### Why every finding starts as a decision

Lane A's spec lists, for every check, a false positive that is a deliberate merchant choice (a product kept
unpublished, a placeholder collection, a sold-out product kept visible, a free sample). No finding kind therefore has
one change that is safe to pick for the merchant. An option is automatable only when its change is fully determined
by the snapshot and exactly reversible; choosing it makes a new plan. Everything else is a manual option with what a
person must do and what input it needs; it is never guessed and never approvable here.

| Case | From | Automatable options | Manual options |
|---|---|---|---|
| `dead_link_unpublished_product` | BSF-1, product ACTIVE/UNLISTED, not on the Online Store | `publish_product` (publishablePublish, verified) | `remove_link`, `repoint_link` |
| `dead_link_inactive_product` | BSF-1, product DRAFT/ARCHIVED | `set_status_active`, `set_status_unlisted` (productUpdate, **unverified**; plus publishablePublish when unpublished) | `remove_link`, `repoint_link` |
| `dead_link_missing_product` | BSF-1, product not in the store | — | `repoint_link`, `remove_link`, `recreate_product` |
| `dead_link_missing_collection` | BSF-1, collection not in the store | — | `repoint_link`, `remove_link` |
| `empty_collection_link` | BSF-2 | — | `add_products`, `remove_link`, `repoint_link` |
| `unbuyable_product` | BSF-3 | `allow_backorder` (every variant DENY -> CONTINUE; productVariantsBulkUpdate, **unverified**; only when every variant is DENY), `unpublish_product` (publishableUnpublish, verified; only when no navigation link targets the product) | `restock` |
| `zero_price_variant` | BSF-4 | — | `set_price` (no price is ever proposed), `keep_as_intended` |

`remove_link` is manual because a re-created menu link gets a new id: it cannot be undone exactly.

## Approval gate (deny by default)

Reuses the repo's `FounderGate` pattern: a separate secret, `RR_FIX_APPROVAL_TOKEN_FILE` (`*_FILE` rules via
`store_connector.config.read_secret_file`), header `X-Andre-Approval-Token`. Unset, unreadable or equal to the
service token: every approval and applied record is 503 `APPROVAL_NOT_CONFIGURED`. Missing header 401, wrong or
non-ASCII token 403. Approval also requires: the plan exists for this client, hashes to `plan_sha256`, is `ready`
(no open decision; else `PLAN_NOT_APPROVABLE`), none of its step keys is already applied under another plan
(`STEP_ALREADY_APPLIED`), the held snapshot still produces the finding with the same content (`FINDING_GONE`,
`PLAN_STALE`) and shows every changed field at the plan's `current_value` (`PLAN_STALE`). The record: `approval_id`,
`plan_id`, `plan_sha256`, `client_id`, `approver`, `approved_at` (server clock), `seq` (the plan's n-th approval;
part of `approval_id`, so a fresh approval after a re-selection never repeats a voided one's id, F-B3).

Voiding: a new plan for the same finding supersedes the current one; its approval is voided on the ledger first
(`rr_fix_approval_voided`), and recording it applied is then 409 `APPROVAL_VOID`. Going back to an earlier choice
(the same request as a superseded plan) re-selects that plan (`rr_fix_plan_reselected`): it is current again, in
state `ready`, and needs a fresh approval; its voided approvals stay in `voided_approvals` (F-B2, round 1). A plan is immutable once stored
(its id is its hash); `applied` re-checks the stored plan still hashes to the approved hash.

## Idempotency

- Plan key: client, finding, kind, parent plan, choices and the snapshot objects' hash. The same request returns the
  stored plan (replay); the same key with a different body is `PLAN_KEY_CONFLICT`.
- Step key: client plus the step's exact mutations (object, field, current, proposed). The same store change has the
  same key in every plan that carries it, so it is recorded applied once (`STEP_ALREADY_APPLIED` for a second plan);
  the same key with a different applied body is `STEP_KEY_CONFLICT`; the same body is a replay. When an undo is
  recorded applied, the fix plan's step keys are released.
- Approve: the same approver again is a replay; another approver is `APPROVAL_CONFLICT`.

## Undo

`build_undo_plan`: every change of the applied fix plan reversed (`current` and `proposed` swapped, actions swapped:
publish <-> unpublish), newest first, from the values the fix plan's snapshot recorded. Its snapshot is the fix's
post-change state. It is stored, approved and recorded applied like any plan; its approval needs a held snapshot
taken after the fix (the fields at their post-fix values), else `PLAN_STALE`. Recording it applied marks the fix plan
`undone`.

## Audit trail (record-first)

Department `rr_fix`, actor `detection_py`, subject the client id. Event ids are deterministic
(`rrx.<plan_id>.created`, `.approved.<n>`, `.voided.<n>`, `.reselected.<n>`, `.applied`; `<n>` counts that plan's
approvals or re-selections), so a retried append is the ledger's identical 200 and a second approval of a re-selected
plan never collides with the first.

| Event type | When | Payload (the ledger stores only its SHA-256 and the summary) |
|---|---|---|
| `rr_fix_plan_created` | fix plan stored | plan id and hash, finding id, kind, case, parent, keys, snapshot hash, source snapshot id, `executes: false` |
| `rr_fix_undo_planned` | undo plan stored | the same, for the undo plan |
| `rr_fix_plan_approved` | approval stored | the approval record |
| `rr_fix_plan_applied_by_human` | applied record stored | plan id and hash, approval id, step keys, `applied_by`, `applied_at` |
| `rr_fix_approval_voided` | a newer plan superseded an approved one | plan id, approval id, superseding plan id |
| `rr_fix_plan_reselected` | a superseded plan was chosen again | plan id and hash, source snapshot id, re-selection count |

A record the ledger refuses is 503 `LEDGER_UNAVAILABLE` and nothing changes. Each record is also appended to the
client's in-process audit chain (`seq`, event, plan id, time, ledger event id, payload SHA-256, `prev_sha256`,
`entry_sha256`), returned by `GET`. No store text (titles, handles) and no token goes into a payload, a summary or an
audit entry (tested).

Configuration: `DETECTION_LEDGER_URL`, `DETECTION_LEDGER_TOKEN_FILE` (shared; one client per department). In
deployment the detection caller must also be scoped to `rr_fix` in `LEDGER_CALLERS` (production config, not done).

## Next department: Lane C re-check

`applied` answers `recheck_fix` in Lane C's `FixRecord` shape: `fix_id` (= `plan_id`, 46 chars, within Lane C's
64-char `Ref`), `finding_id`, `mode: "dry_run"`, `plan_steps` (one line per change, at most 500 chars, at most 32),
`applied_by_human: true`, `applied_by`, `applied_at`. After a later `/stores/sync`, the caller posts it with the
finding and the new snapshot to `POST /revenue-recovery/recheck`. Closed by Lane H (docs/rr/wiring-lane-h.md): `RecheckSnapshot`
carries the snapshot's `catalog` and `REDETECTORS` has `broken-store-flows-v1`, so an applied plan re-checks `fixed`,
`not_fixed` or `recurred` (tests/test_rr_integration_e2e.py drives this lane's routes into the re-check). Nothing calls these routes
yet (orchestrator-go has no fix step).

## Tests

- `services/detection-py/tests/test_rr_fix_e2e.py`: through the real routes, from a synced fake store (Lane A's
  `FakeShopify` and catalog fixtures): the whole chain including undo; every planted finding's case and options;
  manual choices refused; the gate (missing, wrong, non-ASCII, service-equal, unconfigured tokens, file rules); hash
  binding and one approver; stale and fixed stores before approval; supersede voids an approval; applied checks
  (state, step keys, before approval, future); replays and key conflicts; one mutation carried by two plans; plan
  determinism across services; ledger down at create and at approve stores nothing; unknown finding, other tenant,
  no catalog; strict bodies; caps; no network or write client in the package.
- `services/detection-py/tests/test_rr_fix_plan.py`: the pure builder (determinism, seal, undo reversal, staleness).

## Unverified (needs a docs check; no web access tonight)

- `productUpdate` (product status) and `productVariantsBulkUpdate` (variant inventory policy) as the operation names
  and argument shapes for those changes. Marked `verified: false` in every plan.
- That `availableForSale` becomes true once a sold-out DENY variant is switched to CONTINUE (stated as an assumption
  in the `allow_backorder` option's risk text).
- Admin menu names for the manual steps.

## Open items

- Process memory: plans, approvals and the audit chain are lost on restart (the ledger keeps hashes). Capped per
  client (10,000) and in all (50,000), no eviction (`FIX_STORE_FULL`).
- Approvals do not expire; the approval token is one shared secret, not a per-person signature.
- Re-applying a fix after its undo: the same request replays the old (undone) plan, which cannot be approved again.
- The per-client state map holds only clients whose held snapshot was read (F-B1, round 1); it has no cap of its own
  beyond the store connector's registered clients.
- Partial application (a person applied some changes of a step) cannot be recorded: the record is all step keys.
