# Wiring note: `zbm_guards` (ADR 0056)

Status: built, NOT wired into any lane. Nothing on this branch imports `zbm_guards` outside its own tests, so
`api.app`, the store connector and every agent behave exactly as on main (`tests/test_guards_parity.py` runs the
real store -> scan -> report path against a baseline recorded from main 87e98a58). Adoption comes after the red team.

## Map

entrypoint -> module -> storage -> next department

| Block | Entrypoint (a lane's code) | Module | Storage | Next department |
|---|---|---|---|---|
| strict_bool | pydantic request/record models; report readers | `zbm_guards.strict_bool` | none | refused input is a 422 (pydantic) or `ReportInputError` (CLI exit 2) |
| env | `*.from_env(env)` at startup | `zbm_guards.env` | none (reads the env mapping it is given) | a bad value stops startup, naming the variable |
| boundary | `install_error_boundary(app, detection_py_rules())` after the routes and mounts are added, before any request; `verify_error_boundary(app)` in a startup check or test | `zbm_guards.boundary` | none; logs type + route template | callers (orchestrator-go) get the store error's own 4xx/503 (502 -> 503) or 503 + fixed text instead of a 500 |
| deadline | outbound calls: `HttpLedger.record` / `read_events`, `HttpCompliance._get` | `zbm_guards.deadline` -> `store_connector.net.DeadlineBackend` (+ `StaticResolver` or `InternalResolver` for internal hosts) | none | Ledger (rr_store events), Compliance (38) |
| parity | a lane's parity test; `python -m zbm_guards.parity verify` in a job with main's history | `zbm_guards.parity` | committed baseline `tests/fixtures/parity/<name>.main.json` (format v2) | the lane's switch-off proof for merge review |

## How a lane adopts each block (after the red team; examples, not changes made here)

- Query/header flags: `apply: WireBool = Query(False)` is safe (a real type); run `devtools/guards_lint.py <src>`
  to find lax `bool` / pydantic `StrictBool` parameters in that style.
- Lax bools (sweep C1-02..C1-06): change `x: bool` to `x: StrictBool`, or set `ConfigDict(strict=True)` on the model
  (`tests/test_guards_worked_examples.py` shows both on the refunds and shipping-fee flag shapes). Read a coverage
  flag with `strict_bool(c["covered"], field="covered")` and turn `StrictBoolError` into `ReportInputError` (C1-01).
- Switches (sweep C5-01, C5-02): `refund_checks_enabled(env)` becomes `env_switch(env, REFUND_CHECKS_ENV)` and the
  docstring becomes "exactly "1" on, "0" or absent off; anything else stops startup".
- Env numbers (sweep C2-01): `RR_STORE_SYNC_DEADLINE_SECONDS` becomes
  `env_number(env, "RR_STORE_SYNC_DEADLINE_SECONDS", default=120.0, lo=10.0, hi=600.0, clamp=True)`.
- Ledger and Compliance calls (sweep C3-01, C3-02): replace `httpx.Client(timeout=...)` with
  `bounded_request(method, url, deadline=d, resolver=StaticResolver({host: [addr]}), ...)`. Pass ONE `Deadline` to
  every attempt and page. Release `_sync_lock` and any sync slot before the call (sweep C3-03, C3-04).
- Switch-off parity (sweep C4-01, C4-02): write `scenario(rec, env)`, record it once with
  `python -m zbm_guards.parity record --ref 87e98a58... --scenario <module>:scenario --switch <NAME> ...`, then add
  `assert_switch_off_parity(scenario, FIXTURE, switches=(NAME,))`.

## Cross-lane items (C6)

- No route, field, event or allowlist entry is added. The orchestrator allowlist (`svc_identity.py`) and composed
  queries are unchanged.
- At adoption: an escaped `StoreError` with a 502 code answers 503 (ruling Q1); orchestrator-go's retry handling of
  503 vs 502 needs checking.
- Open: `store_connector.net.is_public` still accepts `::ffff:0:0:0/96` and `5f00::/8` (the guards' default
  resolver refuses them); fixing net.py is the store connector's change.
- Open: a CI job with full history to run `parity verify` for every committed fixture.
