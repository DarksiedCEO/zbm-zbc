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
snapshot is refused (NOT_CONNECTED, NOT_SYNCED, SNAPSHOT_STALE, STORE_READS_DISABLED, COMPLIANCE_*, every
`store_connector/reasons.py` code with its own status). All five routes, `GET` included, answer through one mapping
(`api._fix_call`, fix round 6): a `GET` after a restart rebuilds the plan from the held snapshot, so before the first
sync it is 409 `NOT_SYNCED` like `approve`, never a 500. `applied_at` is held as UTC; a value whose UTC form leaves
year 1..9999 (e.g. `0001-01-01T00:00:00+14:00`) is a 422 validation error (`models.UtcInstant`), and the service
refuses it on any other path with 422 `APPLIED_AT_OUT_OF_RANGE`.

| Route | Body | Extra auth | Does |
|---|---|---|---|
| `POST /revenue-recovery/fix-plans` | `client_id`, `finding_id`, `choices` (`{"s1": "<option_id>"}`, optional) | — | re-runs the detector on the held snapshot's catalog, requires it to produce the finding, builds the plan |
| `POST /revenue-recovery/fix-plans/approve` | `client_id`, `plan_id`, `plan_sha256`, `approver` | `X-Andre-Approval-Token` | approves exactly that hash, after re-checking the store now |
| `POST /revenue-recovery/fix-plans/applied` | `client_id`, `plan_id`, `plan_sha256`, `step_keys`, `applied_by`, `applied_at` | `X-Andre-Approval-Token` | records that a person applied it; answers `recheck_fix` |
| `POST /revenue-recovery/fix-plans/undo` | `client_id`, `plan_id` | — | builds the exact reverse plan of an applied fix plan |
| `GET /revenue-recovery/fix-plans/{plan_id}?client_id=` | — | — | plan, state, approval, applied record, audit entries; reads the held snapshot only to rebuild a plan after a restart |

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
     -> rr_fix.state                        (rrx2 event summaries, parse, apply_event: the ONE state transition)
     -> store_connector.ledger.HttpLedger    (department rr_fix) -> ledger-rust POST /ledger/events (record)
                                                                -> GET /ledger/entries?department=rr_fix (read back)
     -> audit chain                          (rebuilt from the ledger; each entry hashes the previous one)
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
(`STEP_ALREADY_APPLIED`), and the store matches NOW (AEGIS Revenant fix round 1): a fix plan is rebuilt from the live
held snapshot with the same choices and must equal the plan being approved, so every option's precondition (an
`unpublish_product` option exists only while no navigation link targets the product), every touched object and the
finding are re-checked (`FINDING_GONE`, else `PLAN_STALE`); an undo plan's changed fields must be at its recorded
values (`PLAN_STALE`). The store check runs before the replay branch: replaying an approval of a stale plan is
`PLAN_STALE`, never a 200. The record: `approval_id`,
`plan_id`, `plan_sha256`, `client_id`, `approver`, `approved_at` (server clock), `seq` (the plan's n-th approval;
part of `approval_id`, so a fresh approval after a re-selection never repeats a voided one's id, F-B3).

Voiding: a new plan for the same finding supersedes the current one; its approval is voided on the ledger first
(`rr_fix_approval_voided`), and recording it applied is then 409 `APPROVAL_VOID`. Going back to an earlier choice
(the same request as a superseded plan) re-selects that plan (`rr_fix_plan_reselected`): it is current again, in
state `ready`, and needs a fresh approval; its voided approvals stay in `voided_approvals` (F-B2, round 1). A plan is immutable once stored
(its id is its hash); `applied` re-checks the stored plan still hashes to the approved hash, and re-checks the held
snapshot: it must be the plan's pre-change store (the approval check again) or show every change already in place
(the person applied it and the store was synced). Anything else is `PLAN_STALE` and nothing is recorded.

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

An undone plan is final (fix round 6, AEGIS rt-counterfeit c1). Create with the same request, approve (any approver)
and applied (a replay of the original body or a new one) are 409 `PLAN_UNDONE`, checked before any store check or
replay branch, and write nothing. Its `GET` keeps the applied record as history, with state `undone`, and has no
`recheck_fix`: nothing it changed is in place for Lane C to confirm. The undo request for it still answers its undo
plan (state `applied`). Another automatable option for the same finding is a new plan as usual. (Before round 6,
approve by the same approver answered 200 `Idempotent-Replay` and an applied replay 200 with `applied_by_human:
true`, while the plan could never be applied again.)

## Audit trail (record-first)

Department `rr_fix`, actor `detection_py`, subject the client id. Event ids are deterministic
(`rrx.<plan_id>.created`, `.approved.<n>`, `.voided.<n>`, `.reselected.<n>`, `.applied.<n>`; `<n>` counts that
plan's approvals, re-selections or applied claims, inert ones included), so a retried append is the ledger's identical
200, a second approval of a re-selected plan never collides with the first, and an inert applied claim never holds
the id a later valid claim needs.

| Event type | When | Payload (the ledger stores only its SHA-256 and the summary) |
|---|---|---|
| `rr_fix_plan_created` | fix plan stored | plan id and hash, finding id, kind, case, parent, keys, snapshot hash, `executes: false` (no snapshot id: a retry after a re-sync is the same event) |
| `rr_fix_undo_planned` | undo plan stored | the same, for the undo plan |
| `rr_fix_plan_approved` | approval stored | the approval record |
| `rr_fix_plan_applied_by_human` | applied record stored | plan id and hash, approval id, step keys, `applied_by`, `applied_at` |
| `rr_fix_approval_voided` | a newer plan superseded an approved one | plan id, the voided approval's seq, approver and time, superseding plan id |
| `rr_fix_plan_reselected` | a superseded plan was chosen again | plan id and hash, re-selection count |

### The ledger is the system of record (AEGIS Revenant fix round 1, Dec 9 2026)

ledger-rust keeps each event's payload SHA-256 and a summary (at most 280 printable ASCII), never the payload. So
every fact needed to rebuild the guards is in the summary, in a fixed form (`rr_fix/state.py`):

```
rrx2 created k=<fix|undo> f=<finding_id> o=<option|-> par=<parent plan id|-> ik=<plan idempotency key>
rrx2 approved n=<n> by=<approver> at=<YYYY-MM-DDTHH:MM:SSZ>
rrx2 voided n=<n of the voided approval> by=<superseding plan id>
rrx2 reselected n=<n>
rrx2 applied n=<n> ap=<n of the approval it was made under> by=<applied_by> at=<YYYY-MM-DDTHH:MM:SSZ> sk=<step key>[,...]
```

Before every action, under the client's lock, the service reads the rr_fix events it has not seen
(`HttpLedger.read_events`, Lane C's method, copied from `claude/rr-recheck-3-20261208` 7e4cfc5:
`GET /ledger/entries?department=rr_fix&after_seq=&limit=`) and applies them with `state.apply_event`; its own records
go through the same function once the ledger confirms them. State is derived, never stored: undone > applied >
superseded (a fix plan that is not its finding's current plan) > approved (last approval not voided) > ready/draft.
So the current plan per finding, the applied-and-not-undone guard (`FINDING_HAS_APPLIED_PLAN`), applied step keys,
approval and re-selection counts and voided approvals survive a restart and hold across processes. A plan's content is
not on the ledger: it is rebuilt from the held snapshot with the recorded choice (an undo from its parent) and
accepted only when its id (its content hash) is the ledger's and every recorded payload hash recomputes from it.

Failures: the ledger cannot be read: 503 `LEDGER_UNAVAILABLE`, nothing changes. A write whose answer is lost, or
refused 409 because the event id is taken, is read back: the same event is success (the plan is not stuck); another
event under that id is applied as the ledger holds it and the action is decided again (a replay, or a clear 409 such
as `APPROVAL_CONFLICT`). A new plan whose `created` is refused after the previous plan's approval was voided is 503
`PLAN_NOT_STORED_APPROVAL_VOIDED` (the void is real and recorded; the old plan needs a fresh approval). An rr_fix
event this build cannot read (another summary format, e.g. an `rrx1` event from f183714 or earlier), or one that
contradicts the state, is 503 `LEDGER_STATE_INVALID` (fail closed; a dev ledger with `rrx1` events must be reset).

### An applied claim binds its approval (AEGIS Revenant round 3, fix round 5, Dec 9 2026)

An applied event names the approval it was made under (`ap=<n>`; its payload carries that approval's id) and is
numbered (`.applied.<n>`). The fold accepts it only when that approval is the plan's LIVE approval at the event's
ledger position. A claim made under approval #1 that lands after #1 was voided and the plan re-approved (#2) by
another process is inert `APPROVAL_VOID`: the writer answers 409 with `ledger_event`, the plan stays `approved` under
#2 and usable (before: accepted, then `verify` rebuilt the payload from #2, hash mismatch, permanent 503
`LEDGER_STATE_INVALID`). A later claim gets the next number, so it is never refused because an inert claim holds the
id. A ledger holding un-numbered `rrx.<plan>.applied` events (written by 23b8f31 or earlier) is unreadable for that
client (503 `LEDGER_STATE_INVALID`, fail closed): a dev ledger with such events must be reset, as for `rrx1`.

### Ledger order is the only truth (AEGIS Revenant fix round 2, Dec 9 2026)

ledger-rust has no conditional append: two processes can each catch up, check, and write, and their events land in
either order. Round 2 found three races (F1 applied after another process voided and applied plan B: two applied
records and a client stuck at 503; F2 a void after the applied record bypassed the applied guard; F3 an approval
after a supersede revived on re-select). One rule closes all three:

- The fold (`state.apply_event`) judges every event against the state produced by the events BEFORE it in seq order.
  created (fix) makes the plan current unless its finding's current plan is applied and not undone; created (undo)
  needs an applied, not undone parent; approved needs a `ready` plan; voided needs the plan's live approval and an
  unapplied plan; reselected needs a superseded plan and an unlocked finding; applied needs an `approved` plan whose
  step keys no other applied plan holds. A plan that stops being current loses its live approval even without a
  `voided` event (a racing supersede), so an approval never comes back with a re-selection.
- An event invalid at its position is INERT: recorded, listed in the plan's `inert_events` (event id, step, seq,
  reason code) and in the audit trail (`inert_reason`), and without any effect. It never makes the client 503.
- After every write the writer reads the ledger back up to and including its own event and answers from the fold. If
  its event is inert, the action answers 409 with the fold's reason (`APPROVAL_VOID`, `PLAN_STATE`,
  `FINDING_HAS_APPLIED_PLAN`, `STEP_ALREADY_APPLIED`, ...) and `detail.ledger_event`; the person is never told
  "applied" (or "approved") for an event the ledger holds as inert.
- Consequence: with two processes, the applied record the person sees confirmed is exactly the one the ledger fold
  accepts; every process and every restart folds the same events in the same order and agrees.
- New approval and re-selection numbers follow every such event on the ledger, inert ones included, so a new event
  never reuses an event id.

Lane C's round-2 fix (`claude/rr-recheck-3-20261208` a8135761) follows the same rule (bindings only from ledger
order); `tests/_ledger_standin.py` is byte-identical to Lane C's. `store_connector/ledger.py` was too, until fix
round 6 added the overall deadline below (same API, same request bytes; open item for the Lane H merge).

### Bounded ledger waits (fix round 6, AEGIS rt-blackout b2)

- Every `HttpLedger` call (`record`, `read_events`) has ONE overall deadline across its two tries: 10 s by default
  (`deadline`, the old worst case of a silent hang: two tries of 5 s). Each try gets the per-operation timeout (5 s) or
  what is left, whichever is less; at the deadline a watchdog shuts the try's socket down whatever it is doing
  (connecting, sending, reading headers or body), and the body read checks the clock per chunk. A ledger that drips its
  answer one byte every 2 s held one `POST /fix-plans` for about 60 s; since the per-request deadline below
  (integration-7 H1) the whole request, every ledger call and the lock wait included, is a 503 (`LEDGER_UNAVAILABLE`,
  `LEDGER_READ_INCOMPLETE` or `FIX_BUSY`) by 10 s plus its own CPU work. (Before that fix, one call was bounded at
  10 s but a request makes several, and the same client's requests queued: 10, 20, ... 50 s, rt-blackout on
  integration-7.)
- The fixer reads the ledger OFF its service-wide lock (`_sync_lock`): each page is read from where that reader is,
  checked for seq order on its own (out of order: 503 `LEDGER_STATE_INVALID`), and merged under the lock, which skips
  entries another reader already merged (an entry's seq names it; the ledger is append-only). So one client's slow
  ledger read no longer holds every other client. The per-client lock is still held across that client's own action,
  within the request's deadline (below).

### One deadline per fixer request (AEGIS rt-blackout on integration-7, Dec 12 2026, H1/R2/R4)

- Every fixer action (`create_plan`, `approve`, `record_applied`, `plan_undo`, `get`) has ONE overall deadline,
  `REQUEST_DEADLINE_S` = 10 s (the ledger client's own per-call deadline), set when the request begins. It covers the
  catch-up read, the wait for the client's lock, the record and its read-back. Each ledger call gets only what is left
  (`HttpLedger` `budget`: it can only shorten the call's own deadline; no time left fails at once without connecting).
- The catch-up read runs BEFORE the client's lock (off every lock). A request whose client's lock does not come free
  within what is left is 503 `FIX_BUSY` at once; nothing is written. So concurrent requests for one client on a stalled
  ledger each answer within one deadline (10 s plus CPU work), never N x 10 s.
- The catch-up stops at `MAX_CATCHUP_PAGES` (120) pages or at the deadline: 503 `LEDGER_READ_INCOMPLETE`, never a
  truncated read taken as the end; what was read is kept, so the next request continues from there.
- Plan state under concurrency: the state drained under the lock holds at least every entry the ledger held when the
  request began; anything later is judged by the record-then-read-back fold (an action decided on older state is
  inert: 409, never a success). Event ids are deterministic, so two attempts at one event are one entry.
- No single-flight for the fixer's catch-up (unlike `rr_recheck`): one stalled reader would hold every request
  (rt-splitsecond sx1, pinned by `test_rr_fix_round7.py` R7c). Concurrent catch-ups read on their own; their duplicate
  reads are bounded per request by the deadline and the page cap, and the merge skips entries another reader merged.
- Known limit (unchanged): a write whose read-back runs out of time answers 503 (`LEDGER_UNAVAILABLE` /
  `LEDGER_READ_INCOMPLETE`, "nothing was stored") although the record may have landed; the next request folds it.
- Tests: `tests/test_rrfix_lock_deadline.py`.

An rr_fix entry this build cannot read blocks only the client it names (503 `LEDGER_STATE_INVALID` for that client);
an entry that names no well-formed client and seq still fails closed for every client.

### Undo re-checks the whole store

Approving an undo plan, and recording it applied, runs the whole broken-store-flow detector on the live held snapshot
as the store is without the undo and as it would be with it (when the snapshot already shows the undo, "without" is
simulated). A finding only the undone store has, other than the fix's own finding, is 409 `UNDO_WOULD_BREAK`, listed
in `detail.would_break` (finding kind and store object id), e.g. a menu item added after the fix that links to the
product the fix made live. "Did not exist before" is judged against the store as it is now: a second link that was
dead before the fix too and that the fix incidentally repaired is also listed (conservative: repair or remove it,
then undo).

A record the ledger refuses is 503 `LEDGER_UNAVAILABLE` and nothing changes. Each record is also appended to the
client's audit chain (`seq`, event, plan id, time, ledger event id, payload SHA-256, `prev_sha256`,
`entry_sha256`), returned by `GET`. No store text (titles, handles) and no token goes into a payload, a summary or an
audit entry (tested).

Configuration: `DETECTION_LEDGER_URL`, `DETECTION_LEDGER_TOKEN_FILE` (shared; one client per department). In
deployment the detection caller must also be scoped to `rr_fix` in `LEDGER_CALLERS` (production config, not done).

## Next department: Lane C re-check

`applied` answers `recheck_fix` in Lane C's `FixRecord` shape (only while the plan is `applied`; an undone plan has
none; contract `docs/rr/contracts/b-to-c-fixrecord.md`): `fix_id` (= `plan_id`, 46 chars, within Lane C's
64-char `Ref`), `finding_id`, `mode: "dry_run"`, `plan_steps` (one line per product change and one line per product for its variants' changes, with the variant
count: at most `RECHECK_MAX_PLAN_STEP_CHARS` (500) chars each and complete, never cut, at the schema's longest ids; at
most two lines per change step, so always within `RECHECK_MAX_PLAN_STEPS` (32) whatever the variant count; AEGIS
Inquisitor r3 seam fix, Dec 9 2026; on the Lane H merge both constants are checked equal to Lane C's and every record
is validated by Lane C's own `FixRecord`, fix round 6),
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
- `services/detection-py/tests/test_rr_fix_revenant.py`: AEGIS Revenant round 1 regressions through the real routes
  over a ledger-rust-contract fake (stale option at approve and applied, store moved, restart guards, lost answers,
  racing writes, refused plan after a void, unreadable ledger, unreadable or contradicting events).
- `services/detection-py/tests/test_rr_fix_ledger_order.py`: round 2 in one process (a second FixPlanService is the
  other process; the fake's `before_record` hook orders the writes): F1-F3, approval ending on a racing supersede,
  every fold agrees, undo would-break at approval and at applied, unreadable entries scoped to their client.
- `services/detection-py/tests/test_rr_fix_races.py`: F1-F3 and the racing-supersede case with two LIVE app processes
  (`_rr_fix_child.py` `touch`/`wait` ops) and the stand-in holding one write (a subclass; the stand-in is unchanged).
- `services/detection-py/tests/test_rr_fix_round6.py` (fix round 6, rules written before the fixes): `applied_at` at
  the range edges and a seeded walk over them (422, nothing recorded); every fixer route x every StoreError code after
  a restart; ledger calls cut at their deadline (body drip, header drip, hang; read and write; through the route);
  no client waits on the global ledger lock; a stale off-lock page is never folded twice; an undone plan gets no
  success answer (the red team's sequence, after a restart, and seeded guided walks of 90 actions); re-check lines
  complete at the schema's longest ids.
- `services/detection-py/tests/test_lane_b_mutation_kills.py`: also the seven rt-mutagen survivors of Dec 11 (state150,
  state507: a forged applied payload on the ledger is 503 `LEDGER_STATE_INVALID`; service74; plan79sort: golden plan
  id; plan79ascii; plan415; plan439).
- `services/detection-py/tests/test_rr_fix_recheck_seam.py`: the B->C seam; Lane C's own `FixRecord` and constants on
  the Lane H merge (skipped by name on this branch, where `rr_recheck` is absent).
- `services/detection-py/tests/test_rr_fix_restart.py`: the same guards across REAL process restarts
  (`tests/_rr_fix_child.py` imports `api` with FIXER from the environment) over Lane C's ledger-rust stand-in
  (`tests/_ledger_standin.py`, copied unchanged from 7e4cfc5).

## Fix round 6 (Dec 11 2026): AEGIS red team lane-b-26e77d7, the final round

Rules first (falcon doctrine): `tests/test_rr_fix_round6.py` was committed before any fix (4efb678) and failed on
26e77d7 in 58 of 61 tests; the three that passed are the regression guards. Breaks fixed, by class:

| Break | Class | Cause (one line) | Fix |
|---|---|---|---|
| gremlin g1: `applied_at` at the range edge, 500 | C2 | the UTC conversion ran before any check, on any AwareDatetime | `models.UtcInstant` (422 naming the field); service `APPLIED_AT_OUT_OF_RANGE` on every other path |
| blackout b1: GET after restart, store not synced, 500 | C2 | GET's handler caught FixError only | one error mapping for all five routes (`api._fix_call`) |
| blackout b2: dripping ledger held a request 60 s under the global lock | C3 | per-operation timeout, no overall deadline; ledger read under `_sync_lock` | `HttpLedger` deadline + watchdog (`_Watchdog`); ledger read off the lock, merged under it |
| counterfeit c1: success answers for an undone plan | C5 | the replay branches did not ask whether the plan was undone; the doc said otherwise | undone is final: 409 `PLAN_UNDONE`; no `recheck_fix` when undone; doc and contract agree |
| mutagen: 7 survivors | C7 | no test reached those lines with a distinguishing input | behaviour tests in `test_lane_b_mutation_kills.py` (golden plan id for plan79sort; a forged applied payload on the ledger for state507) |
| info: seam test copied Lane C's 32; the 500 check could not fail | C7 | Lane C is not on Lane B's branch | Lane C's own `FixRecord` and constants on the Lane H merge; completeness check at the schema's longest ids |

Mutation (pinned harness `devtools/mutation_harness.py` @304f569, sha256 f19a1390; full census, cap 2000, seed 1, on
GitHub runners through `remote_test.sh` `MUTATION=`). Whole modules (every line is new against main):

| Module | Run | Killed | Survived | Score |
|---|---|---|---|---|
| `rr_fix/state.py` | 48884247213 (head 52bb50d) | 231 | 49 | 0.825 |
| `rr_fix/service.py` | 48884247213 | 245 | 32 | 0.8845 |
| `rr_fix/plan.py` | 48884247213 | 167 | 28 | 0.8564 |

Round-6 changed lines (against 26e77d7; mutants listed with the harness's `list`, survivors from the census):

| Module | Run | Mutants | Killed | Equivalent | Score |
|---|---|---|---|---|---|
| `rr_fix/service.py` | 48884247213 | 23 | 22 | 1 | 0.957 |
| `rr_fix/plan.py` | 48884247213 | 3 | 1 on this branch, 3 on the Lane H merge | 2 on this branch | 0.333 here, 1.0 on the merge |
| `store_connector/ledger.py` | 48893599880 (head 66ed527) | 49 | 45, then 46 (cancel test, planted) | 3 | 0.918, then 0.939 |
| `rr_fix/models.py` | 48884247213 | 2 | 2 | 0 | 1.0 |
| `api.py` | 48884247213 | 10 | 10 | 0 | 1.0 |
| `rr_fix/errors.py` | 48884247213 | 4 | 4 | 0 | 1.0 |

Equivalent mutants (argued):
- service.py `seq > self._cursor` -> `>=` (merge skip): only refolds an already-folded identical event, and
  `apply_event` returns False for the same id and content.
- plan.py `RECHECK_MAX_PLAN_STEP_CHARS` 500 -> 499 / 501: no line comes near 500 characters (under 300 at the schema's
  longest ids, `test_r6_every_recheck_line_is_complete...`), so the cut never fires on this branch; on the Lane H merge
  both are killed by the equality with Lane C's `MAX_PLAN_STEP_CHARS` (3 seam tests fail for each, planted).
- ledger.py `remaining <= 0` -> `< 0`: needs a float exactly 0. The chunk check `expired or now > end` -> `and` /
  `>=`: the watchdog sets `expired` when the deadline passes, so both halves turn true together (timer jitter aside).

Pre-check (falcon section 3), on this branch: every repro of the red team replayed on a fresh export (g1, b1, b2,
c1: markers gone; every HELD attempt still HELD; the 7 mutant repros kill their mutant with the line found by its text);
switch-off parity: every main route and every `HttpLedger.record` outcome byte-identical to main (87e98a5) on the
wire, and 26e77d7 vs this head identical, with the probe shown to fail on a planted one-byte change.

## Fix round 7 (Dec 11 2026): AEGIS red team lane-b-0e560ec, final cleanup

Rules first (test_rr_fix_round7.py, commit a63a41a), then the fixes:

- bx1 (C3) cause: the watchdog held the plain socket, and ssl's wrap_socket (httpcore start_tls) detaches it, so the
  deadline cut nothing over https. Fix: at connect_tcp the watchdog keeps a dup of the connection's descriptor
  (shutdown acts on the connection) and also tracks the TLS socket from start_tls. If no handle shuts down, it closes
  them and sets `cut_failed`. Rules: a TLS ledger that drips the handshake, headers or body, or hangs, is cut at the
  deadline (read and write). Shown to fail on the old ledger.py: still held at 150 s against a 2 s bound.
- sx1 (C3) cause: a check-then-act across the unlocked catch-up. Fix: `_existing` checks pending, then the clients
  (`_drain` pops pending only for a client already created), and holds no lock across the ledger read. Rule: 20 cold
  trials with no PLAN_NOT_FOUND, shown to fail 20/20 on the old service.py.
- bx2 info (C5): the module docstring now says that host-name resolution is NOT bounded by the deadline. Not fixed in
  code. Operators should configure the ledger URL with an IP address or a locally answered name. The shared guards
  module (round 2, another branch) is the place for a bounded resolver.

## Fix round 8 (Dec 11 2026): ledger client mutation gap

Remote mutation run 48925442050 on 442ff3e scored store_connector/ledger.py 0.6984 (88/126), under the 0.80 money
bar. Cause (C7): the client's own rules (contract check, read_events bounds, retry shape, unconfigured, constants)
were only exercised through the service, which never sends a bad event or a bad page size. No code change: the rules
are now behaviour tests (tests/test_ledger_contract_r8.py, L1-L6). Each of the 38 survivors, planted one at a time,
fails that file. Remote mutation run 48937118271 on d99c5fb: ledger.py 126/126 killed, score 1.0, no equivalents.

## Unverified (needs a docs check; no web access tonight)

- `productUpdate` (product status) and `productVariantsBulkUpdate` (variant inventory policy) as the operation names
  and argument shapes for those changes. Marked `verified: false` in every plan.
- That `availableForSale` becomes true once a sold-out DENY variant is switched to CONTINUE (stated as an assumption
  in the `allow_backorder` option's risk text).
- Admin menu names for the manual steps.

## Open items

- After a restart, a plan whose content the held snapshot can no longer rebuild (the store moved, e.g. a fix plan
  after the person applied it and the store was synced, before `applied` was recorded) is `PLAN_STALE` for every
  action, `GET` included: its guards still hold (they come from the ledger), but it cannot be approved or recorded.
  Capped per client (10,000) and in all (50,000), no eviction (`FIX_STORE_FULL`).
- Every action reads the ledger once (incremental, by `after_seq`); the read covers every client of department
  rr_fix and parks other clients' events in memory until that client is touched.
- Approvals do not expire; the approval token is one shared secret, not a per-person signature.
- Re-applying a fix after its undo: not supported. An undone plan is final (409 `PLAN_UNDONE` for create, approve and
  applied), and the same fix would rebuild the same plan id (the id is the plan's content hash), so re-applying the
  identical change needs a plan format with a generation field (a new plan id). Another automatable option for the
  finding can still be planned. Question for Andre in the round-6 report.
- `store_connector/ledger.py` is no longer byte-identical to Lane C's copy (fix round 6 adds the overall deadline; same
  API and request bytes). At the Lane H merge, Lane C's department `rr_recheck` takes this version.
- The per-client state map holds only clients whose held snapshot was read (F-B1, round 1); it has no cap of its own
  beyond the store connector's registered clients.
- Partial application (a person applied some changes of a step) cannot be recorded: the record is all step keys.
- rr_fix event ids are predictable (`rrx.<plan id>.<step>`): another department's caller with ledger write access could
  claim one first. Ops: scope `LEDGER_CALLERS` so only the detection caller writes department rr_fix (not done in
  code; production config).
- A write that the ledger recorded but whose read-back fails answers 503 `LEDGER_UNAVAILABLE`; the event is on the
  ledger and a retry reads it back (the same request replays).
- The undo simulation sets only the fields the undo changes; Shopify-computed fields (e.g. `availableForSale` after an
  inventory-policy change) are not recomputed, so an undo of `allow_backorder` can under-report a new finding.
