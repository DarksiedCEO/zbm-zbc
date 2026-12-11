# ADR 0056 — Falcon shared guards (`zbm_guards`): make the recurring bug classes impossible to repeat

Status: built on branch `claude/rr-guards-1-20261211` from `main` 87e98a58, under the Falcon doctrine trial (Andre,
Dec 11 2026). Not adopted by any lane yet: adoption comes after the red team. Revised once mid-build after the
Falcon class sweep (`/home/claude/aegis/sweep-2026-12-11/sweep.md`): the deadline block now uses the store
connector's existing `net.DeadlineBackend` instead of a second mechanism, and a shared env parser was added.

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
| `strict_bool` | C1 | `strict_bool(value, *, field, wire=None)`, `StrictBoolError` (a `TypeError` and a `ValueError`), `WireSpecError`, `ENV_WIRE`, pydantic `StrictBool` (re-export), `WireBool`, `wire_bool(wire)` |
| `env` | C1, C2, C5 | `env_switch(env, name, *, wire=SWITCH_WIRE)`, `SWITCH_WIRE` (`"1"`/`"0"`), `env_number(env, name, *, default, lo, hi, clamp=False)`, `EnvValueError` |
| `boundary` | C2 | `install_error_boundary(app, rules=DEPENDENCY_RULES)`, `ErrorRule(exc_type, status, detail, retry_after_s=None)`, `DEPENDENCY_RULES`, `detection_py_rules()`, `UNHANDLED_DETAIL`, `BoundaryMisuse` |
| `deadline` | C3 | `bounded_request(method, url, *, deadline, max_bytes, resolver=None, transport=None, **kw)`, `abounded_request(client, method, url, *, deadline, max_bytes, **kw)`, `Deadline`, `StaticResolver`, `BoundedResponse`, `DeadlineExceeded`, `ResponseTooLarge` |
| `parity` | C4 (test helper) | `ParityRecorder`, `assert_switch_off_parity(scenario, fixture, *, switches, off_forms=(None, "0"))`, `record_baseline(...)` / `python -m zbm_guards.parity record`, `compare`, `load_baseline`, `write_baseline`, `ParityMismatch`, `ParityFixtureError` |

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

## Limits (true today; each is pinned by a test or listed as open)

- The boundary does not cover an error raised after a streaming response has started.
- `bounded_request(transport=...)` (a test transport) is bounded between body chunks only.
- In the async form, DNS runs in a worker thread that the cancel abandons.
- The parity checker compares what the scenario records; a channel the scenario never records is not compared.
- Mapping `StoreError` to 503 in `detection_py_rules()` differs from the store routes' own 502 codes (ADR 0020).
  Routes keep mapping `StoreError` themselves; the boundary only catches what escapes them. Open question below.

## Open questions

1. `StoreError` codes that ADR 0020 answers with 502 conflict with the falcon rule "4xx/503 only". The boundary uses
   503 for an escaped `StoreError`. Keep 503, or allow 502 for upstream failures?
2. An env switch with an unlisted value raises at startup. Lanes' current docstrings say anything but "1" is off.
   Which rule should lanes adopt?
3. Internal services that need DNS (not fixed addresses) need a resolver policy that allows private addresses.
   `StaticResolver` covers fixed addresses only.
