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

Drift rule: for every caller, the allowlist equals the routes that caller's code calls, no more and no fewer.

The authoritative control is the verifier: in signed mode detection-py refuses (403) any route that is not on the
signing caller's allowlist, whatever the caller's code does. Three red-team rounds on Dec 11 never widened a route
past it. What they did defeat, every round and a different way each time, was the CI promise that drift is caught
before production: a static reading of the call sites (9 bypasses), then runtime evidence with a coverage gate (8:
a call that shares a coverage block with an allowed one, a goroutine, `init()`, an error path behind an interface, a
package-level helper, a shared line or an alias in Python, a curl through a variable or a full path). Any check that
tries to observe or predict every call can be dodged, because a caller's code is free to send HTTP however it likes.
So since creds-4 redesign #2 each caller has **one choke point that alone can send to detection-py, enforced by
construction**, and the drift check is a comparison of that choke point's closed surface with the inventory.

- orchestrator-go: `internal/detectioncall` is the only package that may import `net` or `net/http` (exceptions,
  each by package path with its reason: `cmd/orchestrator` and `internal/edge` serve and may not build or use an
  outbound client; `cmd/stripe-gateway` forwards to finance-py). `internal/boundary` checks every non-test `.go` file:
  imports are read from every file whatever its build constraint; types are checked with `go/types` over
  `go list -export`, once for the default build and once per build tag found in the module, and any expression or
  object in a non-exempt package whose type comes from `net`, `net/http`, `crypto/tls`, `os/exec`, `syscall`,
  `reflect` or `unsafe` is named, so an exempt package cannot hand out an `*http.Client` or a func taking an
  `*http.Request`. `reflect`, `unsafe`, `os/exec`, `syscall`, cgo, `//go:linkname` and any third-party module are
  refused outside the exceptions; a package that does not build or type-check fails closed. Because the rule judges
  imports and types, not executed lines, `init()`, goroutines, error paths, aliases and interface dispatch cannot hide
  a request (G1-G4b). `TestDetectionCallSurface` holds the choke point's exported surface to one method per route of
  the orchestrator's entry in `docs/security/service-identity-routes.json` (named from the route, body exactly `return c.doJSON|exchange(ctx,
  http.MethodX, "<route>", ...)`), the four ledger-rust methods and a fixed list of constructors, types and test
  hooks; inside it, only the two transports may touch the `http.Client` field or build a request, there is no
  `init()`, goroutine or package-level request. `internal/client` keeps its API on top of it and imports no network
  package. Every red-team variant of rounds 1-3 is planted in `plants_test.go` and must be named.
- onboarding-py: `src/integrations/detection_call.py` is the only module that may send to detection-py. It holds its
  `httpx` client only inside a closure and exposes one function per route of onboarding's inventory entry, as
  `__slots__`; there is no function that takes a path. `tests/test_http_boundary.py` (onboarding) checks every other
  module: imports from a positive list only; the names of HTTP and process libraries, dynamic import (`__import__`,
  `importlib`, `sys.modules`, `eval`/`exec`/`compile`), the dunders that reach a closure, frame or module, computed
  `getattr` outside four reviewed modules, `os.system`/`exec*`/`spawn*`, HTTP-verb calls (`.post`, `.request`,
  `.stream` ...) and `._client` read off anything but `self` are refused; `revenue_recovery.py` may name no detection
  route the choke point lacks. Exceptions by module with their reason: `ledger.py` (ledger-rust) and
  `integrations/compliance38.py` (compliance-py) own `httpx` for those services; `api.py`, `serve.py` and
  `graceful_close.py` serve; `service.py` and `intelligences/__init__.py` import the intelligence modules by name.
- operator: `devtools/det-call` (arguments METHOD PATH) is the only way the docs call detection-py. It reads the
  operator allowlist from the committed inventory (`docs/security/service-identity-routes.json`), refuses anything else before running anything, and runs exactly the curl
  the runbook used to spell out (same arguments). The doc check (`services/detection-py/tests/_svcid_doccheck.py`,
  `test_operator_det_call.py`) reads every line of every doc under `docs/` as text, whatever its markdown form, and
  fails on detection's address or credential (the tunnel port, the operator's header file and the variable that
  overrides it, and detection's private host on a line that runs an HTTP client), in any quoting, outside a det-call line and three reviewed lines; on a
  variable or substitution in command position next to a URL or an HTTP client; on a URL host built from a variable
  joined to text; on curl options that take the target or the connection from elsewhere (`-K`, `--resolve`,
  `--connect-to`, `--proxy`, `--url`, `--next`); and on a det-call route off the allowlist.

The runtime evidence (`internal/client/route_evidence_test.go`: `TestRecordedRouteEvidence` and
`TestRouteEvidenceCoverageGate`; `services/detection-py/tests/test_svc_identity_route_evidence.py`, which now also
runs every runbook det-call line for real under a recording curl) and the static deriver (`tests/_svcid_routes.py`,
which now reads the choke points) stay as **secondary checks**: they still render the inventory and must agree, but
the guarantee rests on the choke points. The coverage gate no longer skips itself on an environment variable (it
did on `ZBM_ROUTE_EVIDENCE_CHILD`, which could be set from the parent environment); `internal/boundary` refuses any
`Skip` or `os.Getenv` in the gate tests.

What is guaranteed now, and what is not:
- Guaranteed by CI: a non-exempt orchestrator-go package or onboarding module cannot contain code that sends to
  detection-py without failing the boundary test, whether or not any test runs that code; the choke points'
  surfaces equal the inventory in both directions; the docs call detection-py only through det-call, whose routes
  are the operator allowlist.
- NOT guaranteed by CI: code inside an exempt package or module (a detection call planted in `cmd/stripe-gateway`,
  `ledger.py`, `compliance38.py`, or the server packages beyond the outbound-object rule, or in one of the four
  reflection-reviewed onboarding modules through a computed `getattr`) is not judged by the boundary; those services
  hold no detection credential, and the verifier still refuses them. Test files are not judged (they do not ship).
  The operator's own shell outside the docs is out of scope. A Python program can always reach anything through
  enough reflection; the onboarding rules refuse the known primitives, they cannot prove there is no other.
  Each caller's set is also pinned literally in `test_svc_identity_route_drift.py` (sweep C7-01), and Lane W's
  re-check calls (`GET /revenue-recovery/fix-plans/{plan_id}`, `POST /revenue-recovery/recheck`, open item C6-04)
  must add a route method to the choke point and move the allowlist with it, or the surface test fails at W's merge.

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
