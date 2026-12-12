# ADR 0056 — Falcon shared guards (`zbm_guards`): make the recurring bug classes impossible to repeat

Status: built on branch `claude/rr-guards-1-20261211` from `main` 87e98a58, under the Falcon doctrine trial (Andre,
Dec 11 2026). Not adopted by any lane yet: adoption comes after the red team. Revised once mid-build after the
Falcon class sweep (`/home/claude/aegis/sweep-2026-12-11/sweep.md`): the deadline block now uses the store
connector's existing `net.DeadlineBackend` instead of a second mechanism, and a shared env parser was added.

Revised again after the first red team on 465b214 (`/home/claude/aegis/rt-2026-12-11/guards-465b214/`, one High
and eight review breaks): see "Round 2" below.

Number: 0056, because the creds lanes' branches already use 0055.

## Problem

Red-team rounds kept finding the same few bug classes in every lane, one instance at a time (falcon brief section 2;
the sweep counts dozens of findings per class):

- C1 truthy coercion: `bool("false")`, lax pydantic `bool` fields that accept `"yes"`, `1`, `"on"`;
- C2 unhandled errors: a store, ledger or dependency error escaping a route as a 500;
- C3 unbounded waits: per-operation timeouts that a server sending one byte at a time defeats;
- C4 switch-off drift: with a lane's switch off, outputs that are no longer byte-identical to main;
- C5 false promises, such as a switch docstring that says "exactly 1" over code that strips whitespace.

## Decision

One small package, `services/detection-py/src/zbm_guards/`, with one module per class. Each module refuses misuse
at the moment it is configured, so the bug cannot be written back in by a caller.

| Module | Class | Public API |
|---|---|---|
| `strict_bool` | C1 | `strict_bool(value, *, field, wire=None)`, `StrictBoolError` (a `TypeError` and a `ValueError`), `WireSpecError`, `ENV_WIRE`, `StrictBool` and `WireBool` (validation types), `wire_bool(wire)`, `REFUSED_PLACEHOLDER` |
| `env` | C1, C2, C5 | `env_switch(env, name, *, wire=SWITCH_WIRE)`, `SWITCH_WIRE` (`"1"`/`"0"`), `env_number(env, name, *, default, lo, hi, clamp=False)`, `EnvValueError` |
| `boundary` | C2 | `install_error_boundary(app, rules=DEPENDENCY_RULES)`, `verify_error_boundary(app)`, `ErrorRule(exc_type, status, detail, retry_after_s=None, status_attr=None, detail_method=None)`, `DEPENDENCY_RULES`, `detection_py_rules()`, `UNHANDLED_DETAIL`, `BoundaryMisuse` |
| `deadline` | C3 | `bounded_request(method, url, *, deadline, max_bytes, resolver=None, transport=None, **kw)`, `abounded_request(client, method, url, *, deadline, max_bytes, **kw)`, `Deadline`, `StaticResolver`, `InternalResolver`, `HostGates`/`HOST_GATES`, `BoundedResponse`, `DeadlineExceeded`, `ResponseTooLarge`, `ResponseRefused`, `ResponseDecodeError`, `DECODE_STEP`, `ACCEPT_ENCODING` |
| `parity` | C4 (test helper) | `ParityRecorder`, `assert_switch_off_parity(scenario, fixture, *, switches, off_forms=(None, "0"))`, `record_baseline(...)` / `python -m zbm_guards.parity record`, `verify_baseline(...)` / `... verify`, `compare`, `load_baseline`, `scenario_source_sha256`, `MAIN_SERVICE_TREE`, `ParityMismatch`, `ParityFixtureError` |

Each block, what it promises and what it refuses: `docs/rr/contracts/zbm-guards.md` (checked by
`tests/test_guards_contract.py`). How a lane wires each block: `docs/rr/wiring-guards.md`.

### C1: strict booleans

Only `True` and `False` pass. A string passes only when the caller lists it as an exact wire form, as an exact `str`:
no case folding, no trimming, no `str` subclass. The error names the field and the type, never the value. For JSON
body fields use pydantic `StrictBool` or `ConfigDict(strict=True)`; for string-shaped inputs use `WireBool`.

### Env parsing (C1, C2, C5): one parser

`env_switch`: absent is off; present must be exactly `"1"` or `"0"` (the repo's existing convention); anything else
raises at startup, naming the switch. `env_number`: absent gives the default; present must be a plain ASCII decimal
in range. `nan`, `inf`, exponents, padding and other scripts' digits are refused. `clamp=True` clamps only finite,
well-formed values, because `min(max(nan, lo), hi)` is `nan`.

### C2: error boundary

`install_error_boundary` registers one handler per rule and a catch-all. A listed error answers its rule's 4xx or
503 with fixed text. Anything else answers a generic `500 {"detail": "internal error"}` with no traceback, type or
message. A rule may not use 500 or 502. The handlers log the type, status, method and route template, never the
message. Install refuses a debug app, an app that has already served, duplicate rules, and overriding an existing
handler.

### C3: one overall deadline, on the existing mechanism

`bounded_request` gives each call a fresh transport whose network backend is `store_connector.net.DeadlineBackend`
(ADR 0020 section 4), bound to the call's `Deadline`. DNS runs inside the deadline on the shared `DnsGate`, and
every connect, TLS handshake, read and write gets only the time left. The deadline is also checked between body
chunks. The resolver is a separate policy: the default `net.Resolver` (public addresses only, no literals), or
`StaticResolver` (configured addresses, no DNS) for internal services. The async form runs inside
`asyncio.timeout`.

### C4: switch-off parity

A lane writes one `scenario(rec, env)`. `record` runs it on main's tree (from `git archive`), refusing any run that
imported branch code and any scenario whose two runs differ. The resulting baseline is committed. The check runs
the scenario on the branch once per off form and compares six channels byte for byte: status, snapshot, report
JSON, report Markdown, ledger events and request bodies. Running both absent and `"0"` catches a truthy switch read.

## Consequences

- Each lane can drop its own one-off checks for these classes by adopting the blocks, after the red team.
- The deadline block depends on httpx's private `HTTPTransport._pool._network_backend` seam, the same one
  `ShopifySession` already uses. It fails closed if that seam is missing, and httpx is pinned.
- `bounded_request` builds one transport per call, with no connection reuse, the same as `ShopifySession._post`.

## Round 2 (red team on 465b214)

| Finding | Class | Change |
|---|---|---|
| rt-siphon HIGH (p10, p11, p12): a stacked `Content-Encoding: gzip, gzip, gzip` body was decoded inside httpx before size and time were checked (286 B on the wire, 1582 MiB in memory) | C3 / siphon | raw bytes are read and decoded in `deadline`, at most `DECODE_STEP` (64 KiB) of output per step, size and deadline checked per step, sync and async; one gzip/deflate layer only, stacked or unknown codings raise `ResponseRefused` before decoding; corrupt or truncated bodies raise `ResponseDecodeError`; requests advertise `Accept-Encoding: gzip, deflate` |
| rt-siphon (p70): one shared 2-slot DNS gate | C3 | the default resolver uses a gate per host name (`HOST_GATES`: 2 per name, 16 names); `InternalResolver` has its own gate |
| rt-usurper info (p71): `::ffff:0:0:0/96` and `5f00::/8` pass Python's `is_global` | C3 | refused by the default resolver here; `store_connector.net` is unchanged (open item) |
| rt-revenant info (p102): a clock stepping back reopened a 1 s budget to 3600 s | C3 | a step back expires the deadline for good; `remaining()` never exceeds the budget; `DeadlineBackend` reads the guarded `Deadline.now` |
| rt-blackout (p20): known errors in middleware, ExceptionGroups and sub-apps answered 500 | C2 | the catch-all maps known errors and unwraps groups; mounted Starlette sub-apps get the boundary at install; background tasks and streaming after the first chunk are documented and pinned as not covered |
| rt-usurper (p30): debug on later, a later catch-all, a subclass handler | C2 | install refuses subclass handlers; the middleware-stack build runs `verify_error_boundary`, so a takeover before the first request makes the app refuse to serve (plain 500) instead of leaking |
| rt-splitsecond info (p80): concurrent installs | C2 | installs take a lock; one wins |
| coordinator ruling on Q1 | C2 | an escaped `StoreError` answers its own status and closed detail; 502 codes answer 503 |
| rt-gremlin (p62): `x: WireBool = Query(False)` dropped the validator | C1 | `StrictBool`/`WireBool` are real types with their own schema; `devtools/guards_lint.py` flags lax booleans in that style (detection-py's src has none today, pinned) |
| rt-gremlin info (p60): a 422 echoed the refused value; env_number rounded into range and returned -0.0 | C1 | the 422 input is `REFUSED_PLACEHOLDER`; env_number compares the exact decimal and never returns -0.0 |
| rt-counterfeit (p40): headers not recorded, JSON folding, a forged baseline accepted | C4 | headers recorded (sensitive values as sha256), JSON types only, baseline v2 bound to main's tree and the scenario source, private writer, `verify_baseline` re-records from main |
| rt-counterfeit (p41), rt-labyrinth (p50): record fooled by runpy and by repo substitution | C4 | the scenario runs in a `-I` child on copies only, under an audit hook refusing reads outside the copies and the Python install, writes outside its temp dir and process starts |
| rt-counterfeit: the 434/434 mutation figure was measured on a child of 5102a5b | report | mutation is re-measured on the round-2 head and the report names the lane head the harness printed |

## Limits (true today; each is pinned by a test or listed as open)

- The boundary does not cover an error raised after a streaming response has started.
- `bounded_request(transport=...)` (a test transport) is bounded between body chunks only; a transport that
  answers with an in-memory body has had httpx read and decode it already (size and time are still checked).
- A DNS lookup that stalls past its caller's deadline keeps its slot until `getaddrinfo` returns: per name, at most
  `per_host` threads, and at most `per_host x max_hosts` in all.
- In the async form, DNS runs in a worker thread that the cancel abandons.
- The parity checker compares what the scenario records; a channel the scenario never records is not compared.
- Offline, a hand-written fixture cannot be told from a recorded one: `verify` needs main's commit in the clone
  (lane CI checks out depth 1). A CI job with full history should run `verify` for every fixture (open item).
- The record sandbox is a Python audit hook: native code in a C extension could bypass it.
- Fixtures include the `user-agent` request header (`python-httpx/<version>`): re-record after an httpx upgrade.
- Routes keep mapping `StoreError` themselves; the boundary only catches what escapes them.

## Questions from round 1, answered by the red team and the coordinator (Dec 11 2026)

1. An escaped `StoreError` answers its own `http_status`; only its 502 codes map to 503. Applied.
2. A strict `env_switch` (unlisted values stop startup) is fine, once the deployed switch values are listed.
   Listing them is an adoption step for each lane.
3. Internal DNS: allowlisted names, configured ranges, a separate gate. Applied as `InternalResolver`.
4. NaN goes to `env_number` at startup (shown in the worked examples).
