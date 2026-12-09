# Lane G wiring map: the 2026 code harness

Branch `claude/rr-harness-1-20261208`, base `87e98a58`. Builder eng-harness-1; tester eng-harness-2.
Round Dec 9 2026 (AEGIS rr-supply-chain-8bff96a fixes): branch `claude/rr-harness-2-20261209` from `a8e87e6`,
eng-harness-2: companions `modern_code_core.py` (rules, findings, pins), `modern_code_supply.py` (locks, Dockerfiles,
workflows: M41-M46), `modern_code_guard.py` (allowlist/approvers/snapshot vs the base), `release_dates.py` (network,
CI only).

## Entrypoints

| Entrypoint | Who runs it | What it does |
|---|---|---|
| `python3 devtools/modern_code_check.py check --base <rev> [--strict-allowlist] [--repo DIR] [--allowlist FILE]` | every lane before it reports; CI `hygiene-static` | the ratchet: exit 1 on a finding on a line changed since `<rev>` or a finding the allowlist does not cover; exit 2 when the base, the allowlist or git cannot be read (fails closed) |
| `python3 devtools/modern_code_check.py report [--summary-only] [--write-allowlist --base <rev>]` | whoever pays down debt; CI prints the summary | the debt list with counts per rule and per service; regenerates the allowlist |
| `python3 -B -m unittest devtools/test_modern_code_check.py -v` | CI `hygiene-static` | the checker's self-test (positive and negative case per rule, CLI cases over a throwaway git repository) |
| `python3 -B -m unittest devtools/test_modern_code_supply.py -v` | CI `hygiene-static` | supply-chain rules and the trust boundary (AEGIS forged-allowlist and null-floor repros through the CLI) |
| `python3 devtools/release_dates.py generate\|verify` | `release-dates` workflow (manual); CI `hygiene-static` (verify) | writes / re-checks `devtools/release_dates.json` against PyPI, crates.io, npm, the Go proxy (network) |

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
       -> trust_inputs()          approvers + snapshot at the base (git show) and at HEAD -> guard.honoured()
       -> strict_allowlist_problems()  stale budget; growth vs `git show <base>:devtools/modern_code_allowlist.json`
       -> guard.allowlist_widening / approvers_widening / snapshot_widening   (base approvers decide)
  -> stdout: `HYGIENE <rule> <path>:<line>: ...` (failures) -> devtools/ci_annotate.py -> check-run annotations
```

## Storage

- `devtools/modern_code_allowlist.json` (read; written only by `report --write-allowlist`),
  `devtools/modern_code_approvers.json` and `devtools/release_dates.json` (read; the base version decides). The
  checker writes nothing else and makes no network call; `release_dates.py` is the only file that goes online.

## Next department

- CI `hygiene-static` job (`.github/workflows/ci.yml`), then the `required` job that branch protection reads.
- Every other lane: the command in `/home/claude/briefs/harness-command.md`, before it reports.
- Not wired here: the lane-ci workflow (`/home/claude/tools/lane-ci/lanes.yml`); the step to add is in
  `harness-command.md` for the coordinator.
