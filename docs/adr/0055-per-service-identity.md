# ADR 0055: Per-service identity for service-to-service calls (signed requests)

Status: proposed (Dec 11 2026). Approved direction: Andre, Dec 10 2026 ("separate least-privilege rotated credential
per service"). Crypto policy: project doc `claude/decision-2026-12-10-crypto-hybrid-pq-required.md` (HMAC-SHA-256 is
approved; no hand-rolled crypto). That doc was not readable from this worktree; this ADR relies on the day brief's
summary of it.

Inventory: `docs/security/service-identity-inventory.md`.

## Context

detection-py accepts one bearer value (`ZBM_SERVICE_TOKEN`) for every route. The orchestrator, onboarding-py and the
operator's curl file all hold that same value. Nothing says which of them made a call. Any holder can reach any
route, including `/stores/sync`, which calls Shopify. To rotate it, every holder has to change at the same moment.
To revoke one holder, every holder has to rotate. And because a bearer is the same on every request, a captured
request can be replayed for as long as the token stays valid.

## Decision

### Mechanism: HMAC-SHA-256 signed requests with a key id

Each caller has its own 256-bit key per verifier, named by a key id (`kid`). The caller signs every request, and the
verifier recomputes the signature. Only standard-library primitives are used: Python `hmac`/`hashlib`/`secrets`, Go
`crypto/hmac`/`crypto/sha256`/`crypto/rand`. No new dependency, and no crypto of our own beyond assembling the
canonical string.

Why not mTLS: the repo has no mTLS anywhere. Railway's private network does not terminate TLS between services, and
adding a CA, issuance and rotation is a larger change. HMAC is already approved and needs no infrastructure. mTLS
can sit underneath later without changing the route allowlist.

Why not asymmetric signatures (Ed25519) now: they would let a verifier hold no secret, which is a real gain. But the
crypto policy asks for hybrid post-quantum constructions for new asymmetric use, and that is its own decision.
HMAC-SHA-256 with 256-bit keys is symmetric and needs no PQ hybrid.

### Wire format (v1)

Request headers, all required on a signed request:

| Header | Value |
|---|---|
| `X-ZBM-Caller` | caller name, e.g. `orchestrator` (from the verifier's fixed table) |
| `X-ZBM-Key-Id` | `[a-z0-9][a-z0-9._-]{0,63}` |
| `X-ZBM-Timestamp` | Unix seconds, 1-12 decimal digits |
| `X-ZBM-Nonce` | 32 lowercase hex characters (128 random bits) |
| `X-ZBM-Signature` | `v1=` + 64 lowercase hex characters |

The signature is `HMAC-SHA-256(key, canonical)`, where `canonical` is these UTF-8 lines joined by `\n`, with no
trailing newline:

```
ZBM-SVCID-HMAC-SHA256-v1
<audience>              e.g. detection-py: the verifier's own name, so a signature for one service is useless at another
<caller>
<kid>
<timestamp>
<nonce>
<METHOD>                upper case
<request-target>        raw path + "?" + raw query if any, exactly as sent on the request line
<hex sha256(body)>      the body bytes as sent; an empty body hashes the empty string
```

Cross-language test vector: `detection-py/tests/test_svc_identity.py::test_known_vector` and
`orchestrator-go/internal/client/svcid_test.go::TestKnownVector` check the same value.

### Verification order (detection-py)

Every failure except steps 5 and 6's 403/503 is the same response: `401 {"detail": "invalid service credential"}` with
`WWW-Authenticate: ZBM-HMAC-SHA256`. The reason code goes to the log, never into the response.

1. All five headers present and well formed (`MALFORMED`).
2. `(caller, kid)` is configured, the key is not revoked (`REVOKED_KEY`) and not past its `not_after` (`EXPIRED_KEY`).
   Otherwise `UNKNOWN_KEY`. An unknown caller is also `UNKNOWN_KEY`.
3. `|now - timestamp| <= DETECTION_SVCID_MAX_SKEW_S` (default 120 s, allowed range 5-300) (`STALE`). Steps 2 and 3
   use one clock reading, taken when the headers arrive. Edges are inclusive: exactly `skew` seconds off is fresh.
4. The body is read (still bounded by the existing body-limit middleware) and hashed. The signature is compared with
   `hmac.compare_digest` on two equal-length ASCII byte strings (`BAD_SIGNATURE`).
5. Route allowlist: `(caller, METHOD, route template)` must be in the fixed table. Otherwise `403 {"detail": "caller
   not allowed for this route"}` (`ROUTE_DENIED`). This runs before the nonce is recorded, so a request to a route
   the caller is denied consumes nothing (rt-siphon, Dec 11).
6. Freshness again, then replay, against a second clock reading taken here, after the body. The key must still be
   usable and `|now - timestamp| <= skew` must still hold (`STALE`, `EXPIRED_KEY`): a signed request must be fully
   delivered within the window, so a body trickled past it is refused. Then the `(caller, nonce)` pair must be new
   (`REPLAY`). A nonce is kept until `timestamp + skew` (the SIGNED time, not the arrival time), inclusive, which is
   exactly as long as any request carrying it can still pass the freshness check: a replay that is fresh at this
   reading is guaranteed to find its nonce. The cache also remembers the latest reading it ever acted on and drops
   entries only below it; a request whose `timestamp + skew` is below that reading is `STALE`, so a dropped nonce is
   never accepted again even if the wall clock steps back (rt-revenant, Dec 11).
   Nonces are recorded only after a valid signature and an allowed route, so an unauthenticated sender, or a caller
   on a route it is denied, cannot fill the cache. The cache has one partition per caller, each bounded (100,000
   entries), so one caller can never refuse another. Expired entries leave through a heap, at most 64 per request
   (more only when a partition is full), so the work under the lock is O(log n) amortized, never an O(n) rebuild. If a
   partition is still full, the answer is `503` with `Retry-After`, never acceptance.

The allowlist lives in code (`svc_identity.ROUTE_ALLOWLIST`), not in env, so a configuration change cannot widen
it. Today's table is in the inventory, section 1: onboarding gets the 8 agent routes and `/correlation/overlaps`;
operator gets `GET /stores/{client_id}/status`, `POST /stores/sync` and, since Dec 11 (sweep C6-03), Lane B's
fix-plan path (`POST /revenue-recovery/fix-plans`, `.../approve`, `.../applied`, `.../undo` and `GET
/revenue-recovery/fix-plans/{plan_id}`; approve and applied still also need the `X-Andre-Approval-Token`), whose call
sites are the runbook's steps 15-19; orchestrator gets everything it calls,
which since Dec 11 includes the four store-snapshot agents `broken-store-flows`, `failed-payments`,
`refund-anomalies` and `shipping-fee-leaks` (Q-I7-1: the first table, written from main's call sites, lacked them,
so a signed scan on the integration branch would have been refused 403).

Drift rule: for every caller, the allowlist equals the routes that caller's code calls, no more and no fewer. Since
Dec 11 (creds-4 redesign: two red-team rounds fooled a static reading of the call sites nine times, while the
verifier's allowlist held every time) the check is **runtime evidence** of what each caller actually sends, judged in
both directions: every recorded (caller, METHOD, route template) must be on that caller's allowlist or public, and
every allowlisted route must be recorded at least once.

- orchestrator: `services/orchestrator-go/internal/client/route_evidence_test.go`. `TestRecordedRouteEvidence` calls
  every exported `DetectionClient` method (bearer and signed) and `LedgerClient` method against recording fake
  upstreams and judges what reached the fake detection-py against the orchestrator's entry of
  `docs/security/service-identity-routes.json`. `TestRouteEvidenceCoverageGate` reruns only `TestRecordedRouteEvidence`
  under `go test -coverprofile -coverpkg=./...`, finds every transport call site in the module's non-test code with
  `go/types` (`http.NewRequest*`, `(*http.Client).Do/Get/Post/Head/PostForm`, `RoundTrip`, and any call or method value
  of a module function that contains one, such as `doJSON` or `rrCall`), and fails closed, naming file:line, on any
  site no recorded test ran. The Stripe gateway package is exempt only while it neither imports the client package nor
  mentions detection. This half runs in the Go job (`remote_test.sh` with `GO=1`).
- onboarding and operator: `services/detection-py/tests/test_svc_identity_route_evidence.py` (library
  `tests/_svcid_evidence.py`). Onboarding's real client runs against a recording `httpx` transport (a request that
  escapes to a real transport is recorded and refused); line coverage (stdlib `sys.monitoring`; coverage.py is not in
  the pinned requirements) must show every transport call site in onboarding's code ran, except the named ledger and
  compliance functions that reach other services. Every `curl ` in the runbook, in any markdown form (prose, inline
  code, fenced or indented block, header in a variable), is executed by bash with a recording `curl` as the only
  program on `PATH`; method and URL come from curl's own arguments. A curl that cannot be run, names no judgeable host,
  or uses a feature that hides or rewrites the target (`-K`, `--connect-to`, `--resolve`, curl variables, a program run
  by path in a substitution) fails closed with its file:line. A request to port 18000 (the operator's tunnel), a host
  naming detection, or a detection route through an unset variable counts as a detection call. No other doc under
  `docs/` may hold a detection call.

What this does NOT check: code that no test exercises and that has no transport call site the gate recognises (for
example a request sent through a third-party HTTP library added to orchestrator-go, or through `urllib` in onboarding),
and runbook commands other than `curl `. Each caller's set is also pinned literally in
`test_svc_identity_route_drift.py`, so widening or narrowing needs an edit there too (sweep C7-01).

The static deriver (`tests/_svcid_routes.py`, run by `test_svc_identity_route_drift.py` and
`test_svc_identity_route_bypasses.py`) stays as a **secondary check**: it still renders the inventory and refuses call
sites it cannot read, but its passing alone no longer satisfies the drift rule. `route_inventory_test.go` and
`svcid_scan_e2e_test.go` (a signed scan through the real binary reaches all four store agents) keep reading the
rendered inventory. Lane W's re-check calls (`GET /revenue-recovery/fix-plans/{plan_id}`, `POST
/revenue-recovery/recheck`, open item C6-04) will fail the evidence gate, by route, at W's merge unless the allowlist
moves with them.

### Keys: issuance, storage, rotation, revocation

- Configuration comes from `DETECTION_SVCID_KEYS` (JSON) or `DETECTION_SVCID_KEYS_FILE` (a path, at most 64 KiB),
  never both. The shape is `{"<caller>": [{"kid": "...", "key": "<64 lowercase hex>", "not_after": "<RFC 3339 UTC,
  optional>"}]}`. Keys are generated with `openssl rand -hex 32`, one per (caller, verifier).
- Start-up refuses (fail closed): an unknown caller name; a malformed kid or key; a duplicate kid or key; a key equal
  to `ZBM_SERVICE_TOKEN`; more than 2 keys for one caller; two live keys for one caller where neither has a
  `not_after`; a `not_after` more than `DETECTION_SVCID_MAX_OVERLAP_S` (default 7 days, at most 30) after start; and,
  in mode `on`, no usable key at all.
- Rotation with overlap: (1) add the new kid next to the old one, give the old one `not_after` = now + window, and
  redeploy the verifier. (2) Switch the caller to the new kid and key. (3) After the window the old kid stops
  verifying on its own; remove it at the next deploy. The window is bounded by the start-up rule above.
- Revocation: `DETECTION_SVCID_REVOKED_KIDS` (comma-separated kids) refuses those kids at once on the next start,
  even if they are still in the keys JSON. Revoking one caller's kid never affects another caller.
- Keys never appear in logs, error messages, `repr` or exceptions. The loader's errors name the caller and kid, never
  the key, and never echo a value that failed validation (an unknown caller name or a malformed revoked kid is
  reported by its position): a mis-nested config can put a key in any of those places. A kid containing a run of 32
  or more hex characters is refused at start-up, because kids are logged. Invalid JSON and non-UTF-8 key files are
  refused with no chained exception (the decoder's error would carry the raw document). The key object has no
  `__dict__`, refuses pickling, and stays a redacted object inside `dataclasses.asdict`. On the Go side, the
  signer's `String`, `GoString` and `Format` use value receivers, so fmt prints a `Signer`, a `*Signer` or a copy
  redacted under every verb. Where fmt cannot call those methods (a `Signer` reached through an unexported struct
  field), the `Signer` holds no key bytes to walk to: the key lives only inside its HMAC closure, which fmt and
  `reflect` print as an address (a pointer would not do: on an unsupported verb such as `%s`, fmt re-prints from the
  top and follows it). The guarantee is about fmt/reflect output only; `unsafe`, a debugger or a memory dump can still
  read process memory. `TestSignerNeverFormatsItsKey` and `TestSignerInUnexportedFieldNeverFormatsItsKey` guard it. On
  the Python side, the key object's `__getstate__` refuses and `__init__` cannot be re-run. A non-finite verifier clock
  reading (NaN, inf) is never compared: requests are refused with 503 and start-up refuses. Log lines carry `reason`, `caller` and `kid` only, each cut to 64 characters with non-printable characters
  replaced.

### Caller side (orchestrator-go, this slice)

`ORCHESTRATOR_SERVICE_IDENTITY=on` needs `DETECTION_SVCID_KEY_ID` and `DETECTION_SVCID_KEY` (64 lowercase hex,
different from `ORCHESTRATOR_SERVICE_TOKEN`). The detection client then signs every request and sends no
`Authorization` header. `DETECTION_SERVICE_TOKEN` is then optional and is never sent.

## Migration (feature switch, default off)

Verifier switch `DETECTION_SERVICE_IDENTITY`:

| Value | Behavior |
|---|---|
| unset / `off` | **Byte-identical to main.** The bearer path is the unchanged `require_auth`. No `DETECTION_SVCID_*` variable is read. |
| `dual` | `ZBM_SERVICE_TOKEN` is still required. A request carrying `X-ZBM-Signature` goes through the signed path only, with no fallback to bearer if the signature fails. A request without it goes through the unchanged bearer path. Bearer use is logged (`svcid event=legacy_bearer`) so you can see which callers still need to move. |
| `on` | Signed only. A bare bearer is a 401. `ZBM_SERVICE_TOKEN` is not required, and if set it is ignored. |
| anything else | Refuse to start. |

Steps: deploy detection with `dual` and keys -> switch orchestrator to `on` -> migrate onboarding-py and the operator
(needs a signing helper; follow-up) -> once the log has shown no `legacy_bearer` for one full window, switch detection
to `on` -> delete `ZBM_SERVICE_TOKEN` and `DETECTION_SERVICE_TOKEN` everywhere (IaC, gate5 plan, runbook).

Rollback: set detection back to `dual` or `off`. In `dual`, the orchestrator can go back to `off` (bearer) at any
time.

## Consequences and limits

- The replay cache is per process. detection-py runs one uvicorn process per replica. With more than one replica, a
  replay to a different replica within the skew window would pass. A shared nonce store (or sticky routing) is needed
  before scaling out, and is listed as a follow-up.
- The verifier still holds every caller's secret. A compromised detection could impersonate callers to detection,
  but not to other services, because of the audience line and keys being per verifier.
- Clock skew between services must stay under the window. Railway hosts use NTP; a larger skew fails closed (401).
  The window also bounds delivery: skew plus upload time must stay within it, so at `DETECTION_SVCID_MAX_SKEW_S=5` a
  large body on a slow link is refused (401 `STALE`) and the caller must re-sign. A forward clock jump that is later
  corrected makes requests signed before the jump's high-water mark `STALE` until real time catches up (fail closed).
- Signing hashes the whole body (up to 40 MiB) once per request on each side. SHA-256 at around 1 GB/s is tens of ms
  at worst, and hashing runs off the event loop for large bodies.
- Out of this slice: onboarding-py and the operator signing helper (CQ-1), IaC and Dockerfile wiring of the new
  variables (CQ-4), a replay store shared across replicas (CQ-3, see the first point), and the other shared bearers
  (inventory section 2), which reuse this format with their own audience and switch.
