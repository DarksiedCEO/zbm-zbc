# Test counts (generated)

A generated, informational snapshot (ADR 0054): `devtools/hygiene_check.py run --counts write` rewrites a suite's
row from a real run. A pull request does NOT have to update it: CI compares every pytest, cargo and go run test by
test with the same suite on the base commit instead (a removed test must be listed in `docs/test-removals/`), and
`counts --check` only checks that every suite has one well-formed row. The one exception is `node:dashboard-ts`:
`node --test` cannot list tests without running them, so CI still compares that suite's count with its row here.
Do not edit by hand, and do not quote a test count anywhere else in the docs: link here (the hygiene lint, rule
L3, fails a hand-written count).

How each suite is counted: Python — tests collected by pytest (skips included); Rust — tests run by `cargo test`
(passed + failed + ignored, every test binary, doc tests included); Go — top-level tests run by `go test -v`
(`=== RUN` lines without a `/`); dashboard — `# tests` reported by `node --test`.

A row counts every test of the suite, including tests that exist on some operating systems only. Those are named in
the last column (from `devtools/hygiene_allowlist.json` "platform_only_tests", with the reason there): on any other
OS the check expects exactly those tests to be absent — by name — and says so in its summary line; a listed test
that runs where it should not, or is missing where it should run, fails the check.

| Suite | Tests | Counted by | Platform-only tests |
|---|---|---|---|
| `go:orchestrator-go` | 191 | go test -v | — |
| `node:dashboard-ts` | 55 | node --test | — |
| `python:bizdev-py` | 358 | pytest collection | — |
| `python:client-portal-py` | 222 | pytest collection | — |
| `python:clipper-network-py` | 432 | pytest collection | — |
| `python:cold-ledger-shutdown` | 3 | pytest collection | — |
| `python:compliance-py` | 816 | pytest collection | — |
| `python:creative-py` | 870 | pytest collection | — |
| `python:delivery-py` | 738 | pytest collection | — |
| `python:detection-py` | 959 | pytest collection | — |
| `python:finance-py` | 1621 | pytest collection | — |
| `python:fulfillment-py` | 1119 | pytest collection | — |
| `python:influencer-py` | 441 | pytest collection | — |
| `python:legal-py` | 843 | pytest collection | — |
| `python:onboarding-py` | 849 | pytest collection | — |
| `python:ooh-py` | 212 | pytest collection | — |
| `python:sales-py` | 898 | pytest collection | — |
| `python:security-py` | 192 | pytest collection | — |
| `python:seo-py` | 2365 | pytest collection | — |
| `python:service-py` | 2107 | pytest collection | — |
| `python:verification-py` | 350 | pytest collection | — |
| `rust:ledger-rust` | 160 | cargo test | `f5_real_sigxfsz_kill_mid_write_leaves_a_torn_tail_that_recovers` only on linux |
