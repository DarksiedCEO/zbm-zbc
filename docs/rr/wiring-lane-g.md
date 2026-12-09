# Lane G wiring map: the 2026 code harness

Branch `claude/rr-harness-1-20261208`, base `87e98a58`. Builder eng-harness-1; tester eng-harness-2.
Round Dec 9 2026 (AEGIS rr-supply-chain-8bff96a fixes): branch `claude/rr-harness-2-20261209` from `a8e87e6`,
eng-harness-2: companions `modern_code_core.py` (rules, findings, pins), `modern_code_supply.py` (locks, Dockerfiles,
workflows: M41-M46), `modern_code_guard.py` (allowlist/approvers/snapshot vs the base), `release_dates.py` (network,
CI only).
Round harness-4 (AEGIS rr-supply-chain-a1805e2 fixes): branch `claude/rr-harness-4-20261209` from `2cd9319`,
eng-harness-4: the CI harness moved to its own `code-harness` job (base from the event payload, base copies under
`python -I -S`, no code of the change), the `pull_request_target` twin `.github/workflows/harness-gate.yml`, trust
files read only as regular files at fixed paths, the workflow gate (`guard.workflow_gate`), and new-pin dating
(`supply.pin_dates`: an undated pin added or changed since the base fails in every mode; pre-existing ones are a CI
ratchet).

## Entrypoints

| Entrypoint | Who runs it | What it does |
|---|---|---|
| `python3 devtools/modern_code_check.py check --base <rev> [--strict-allowlist] [--repo DIR] [--allowlist FILE]` | every lane before it reports; Lane CI `code-harness` (pinned copy); CI `code-harness` job and the `harness-gate` workflow (BASE copies) | the ratchet: exit 1 on a finding on a line changed since `<rev>` or a finding the allowlist does not cover; exit 2 when the base, the allowlist or git cannot be read (fails closed) |
| `python3 devtools/modern_code_check.py report [--summary-only] [--write-allowlist --base <rev>]` | whoever pays down debt; CI prints the summary | the debt list with counts per rule and per service; regenerates the allowlist |
| `python3 -B -m unittest devtools/test_modern_code_check.py -v` | CI `hygiene-static` | the checker's self-test (positive and negative case per rule, CLI cases over a throwaway git repository) |
| `python3 -B -m unittest devtools/test_modern_code_supply.py -v` | CI `hygiene-static` | supply-chain rules and the trust boundary (AEGIS forged-allowlist and null-floor repros through the CLI) |
| `python3 devtools/release_dates.py generate\|verify` | `release-dates` workflow (manual); CI `code-harness` and `harness-gate` (verify, BASE copy) | writes / re-checks `devtools/release_dates.json` against PyPI, crates.io, npm, the Go proxy (network) |

## Flow

```
CLI main()
  -> cmd_check / cmd_report
       -> tree_files()            git ls-files (tracked + untracked, not ignored)
       -> scan()
            *.py              -> check_python()   (_PyVisitor: ast, import aliases resolved)   M0-M14
            *.go              -> check_go()                                                   M21, M22
            go.mod            -> check_go_mod()                                               M20
            Cargo.toml        -> check_cargo_toml() (tomllib)                                 M30
            requirements*.txt -> check_requirements()                                         M40
            pyproject.toml    -> check_pyproject()   (tomllib, [tool.uv.sources] git revs)    M40
            uv.lock           -> uv_lock_dates()     (upload-time = release date, offline)    M41
            Cargo.lock / package-lock.json / go.mod go+toolchain -> supply.*_pins()           M41
            release_dates.json -> supply.parse_snapshot() (dates for the pins uv.lock lacks)   M41, M41-date-unknown
            Dockerfile*       -> supply.check_dockerfile()                                    M42 (M43, M45)
            .github/workflows -> supply.check_workflow()                                      M43-M45; M46 cross-file
       -> changed_lines()         git diff --unified=0 <base> (working tree) + untracked files
       -> judge()                 allowlist budgets per (rule, path, line text); approved_by entries only
                                  cover changed lines
       -> guard.regular_head_text / check_base_regular   trust files: regular files at fixed paths (else exit 2)
       -> trust_inputs()          approvers + snapshot at the base (git show) and at HEAD -> guard.honoured()
       -> strict_allowlist_problems()  stale budget; growth vs `git show <base>:devtools/modern_code_allowlist.json`
       -> supply.pin_dates()      undated pins: added/changed since the base -> fail (every mode);
                                  pre-existing -> warn; CI: count may not exceed the base tree's (ratchet)
       -> guard.workflow_gate()   (strict) ci.yml's pinned code-harness block, top-level on/env/defaults/permissions,
                                  `required` needs + success check, harness-gate.yml identical, no spoofed check names
       -> guard.allowlist_widening / approvers_widening / snapshot_widening   (base approvers decide)
  -> stdout: `HYGIENE <rule> <path>:<line>: ...` (failures) -> devtools/ci_annotate.py -> check-run annotations
```

## Storage

- `devtools/modern_code_allowlist.json` (read; written only by `report --write-allowlist`),
  `devtools/modern_code_approvers.json` and `devtools/release_dates.json` (read; the base version decides). The
  checker writes nothing else and makes no network call; `release_dates.py` is the only file that goes online.

## Next department

- CI `code-harness` job (`.github/workflows/ci.yml`; no `needs`, runs no code of the change), then the `required`
  job (needs it and requires success); the `harness-gate` workflow (`pull_request_target`, base copy of the file).
  Branch protection must require `required` and `harness-gate` (docs/ci.md, PROPOSED, UNVERIFIED). The self-tests
  stay in `hygiene-static`.
- Every other lane: the command in `/home/claude/briefs/harness-command.md`, before it reports.
- Lane CI (`/home/claude/tools/lane-ci/lanes.yml`, coordinator-owned): the prepared, NOT installed, repin to this
  round is in `/home/claude/tools/lane-ci-harness4/` (README there), with the corrected `remote_test.sh` run selection.
