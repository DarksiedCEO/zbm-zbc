# ADR 0054 — Test identity against the base instead of a committed count; per-lane ADR amendment files

Status: implementation candidate on branch `claude/ci-counts-no-conflict-20261128` (founder-authorized change to
`.github/workflows/ci.yml` and `devtools/` for this task). Not yet run in GitHub Actions; see "Not verified".

Number: 0054, not the next number on `main`, because open branches already use 0046-0053.

## Problem

Every merge to `main` made every other open pull request conflict, which serialised merges at about two hours of CI
each. Two causes:

1. `docs/test-counts.md` held one exact count per suite, and rule R6 of `devtools/hygiene_check.py` failed a test job
   whenever the run's count differed from that row. Every branch that added a test edited the same row (the five
   seo-py lanes all edited `python:seo-py`), so any two such branches conflicted, and the second one's row was wrong
   after the first merged.
2. Lanes appended their notes to the end of the same ADR file (0017, 0001), so any two lanes conflicted there too.

What the count gave, and must still give: a test that silently disappears fails; a suite that runs nothing fails;
hidden skips fail (rule R5); tests that exist on some operating systems only follow their named rules.

## Decision

### R6 compares test identities with the base commit

- Each CI test job resolves a base commit (`hygiene_check.py base`): on a pull request, the first parent of the
  merge commit `actions/checkout` checks out (`refs/pull/N/merge`) — the base tip the PR was merged onto, so the
  comparison is exactly "what merging this now would remove"; on a push, `github.event.before` (fetched at depth 1
  when the clone lacks it); otherwise, and for a branch's first push, HEAD's first parent. The checkouts use
  `fetch-depth: 2` so the merge commit's parents are present. No base, no job: the step exits 2.
- `hygiene_check.py run --base <sha>` extracts that commit's tree with `git archive` into the run's work directory
  (outside the checkout and `/tmp`; nothing in `.git` changes) and lists the same suite there with its own runner,
  before the run's R1-R4 window opens: pytest `--collect-only` through the same plugin (node ids), `cargo test
  --locked -- --list` (sharing the head's `target/`, so only the crate itself is rebuilt), `go test -list .` with the
  run's packages and build tags. The run itself records its ids (the plugin now writes every collected node id;
  cargo `test <name> ... <outcome>` lines, doc tests included; go top-level `=== RUN Test*/Fuzz*`).
- A test the base has and the run lacks fails (`HYGIENE R6-identity`) unless a `docs/test-removals/*.md` file that
  differs between the base and HEAD lists it with a reason (format: `docs/test-removals/README.md`). One file per
  branch, so removals never conflict either. An entry merged earlier allows nothing later. A rename is a removal plus
  an addition. An entry for a test the run still collects fails.
- Additions need no edit anywhere. Two branches that add tests to one suite and their own ADR amendment files merge
  in either order without a conflict (simulated on this branch: see the commit's report).
- pytest parametrization: the unit is the test function with its number of cases. A function that keeps at least as
  many cases may change their ids; losing a case needs an entry naming the case or the function. Reason: some ids
  are not reproducible — seo-py's `test_h1_supported_codings_decode` parametrizes over gzip bytes that embed the
  compression time, so the same tree collected twice gives different ids.
- go and cargo: exact names as a multiset (the same name in two packages or binaries is counted twice).
- Fail closed: the base not a commit of the clone, `git archive` failing, the base's collection exiting with an error
  (a syntax or import error there, a cargo or go build failure), or this run's ids unreadable, each fail the job. A
  suite whose directory does not exist on the base (a new service) has nothing to lose and passes with a notice. In
  GitHub Actions (`GITHUB_ACTIONS=true`) a pytest, cargo or go run without `--base` fails; locally it is skipped with
  a printed line. `devtools/test_hygiene_check.py` (`CiWiring`) fails when a ci.yml pytest, cargo or go run lacks
  `--base "$BASE_SHA"`, its job lacks the base step, or its checkout lacks `fetch-depth: 2`.
- Kept exactly: R5 (expected skips) and the platform-only rules (a named test present where it should run, absent
  elsewhere). Base and run are listed on the same runner, so a platform-only test is absent on both sides on another
  OS and never reads as a removal.
- New: a run that collects no test, or executes none (every one skipped, even for expected reasons), fails
  (`R6-counts`). Before, zero only failed through a count mismatch.

### docs/test-counts.md becomes an informational snapshot

`run --counts write` still regenerates a row; CI no longer fails because a pull request did not. `counts --check`
stays in `hygiene-static` as a format check: one well-formed row per suite, and the platform-only column agrees with
the allowlist. Lint L3 (no hand-written counts outside that file) is unchanged.

Exception: `node:dashboard-ts`. `node --test` cannot list tests without running them, and listing the base would mean
building and running the base dashboard; the dashboard still compares its count with its row (the old R6). It is one
suite with little churn; a branch that changes its tests still edits that row.

### ADR notes go in per-lane amendment files

`docs/adr/NNNN-amendments/<YYYY-MM-DD>-<lane>.md`, documented in `docs/adr/README.md`. Existing ADR text is not moved.

## What was removed and what replaced it

Removed: the exact-count comparison for pytest, cargo and go suites (`docs/test-counts.md says N, this run counted
M`). Replaced by the per-test comparison with the base commit above, which is stricter: a branch that deletes one
test and adds another passed the count check and fails this one; a lost test on macOS was found only through the
per-OS count arithmetic and is now found by name.

## Consequences and risks

- Cost: each job lists the base once. pytest collection takes seconds; ledger-rust rebuilds its own crate once more
  for the base (dependencies come from the shared `target/`); go builds the base's test binaries without `-race`.
- A pull request that removes a Python dependency the base's tests import makes the base's collection fail in the
  head's environment, which fails the job closed. There is no override; the remedy is to land the dependency removal
  after the tests that need it are gone, or to change this rule.
- A removal must be listed on the branch that makes it; when two branches both remove the same test, each lists it
  in its own file.
- `required` (the one check branch protection requires) needs the same jobs as before; any new failure mode above
  turns it red, which is the intent.

## Not verified

Local only: the base resolution for real GitHub events (merge ref parents, `github.event.before`, the depth-1 fetch
of a deeper `before`), the macOS runners' `python3` (the base step and the ledger-rust / orchestrator-go hygiene runs
use the runner's `python3`; extraction needs Python's tar `filter="data"`, present in 3.12+ and backported to 3.9.17+,
3.10.12+, 3.11.4+), and the cargo and go listings on the real suites (this machine's go and cargo cannot build them;
their parsing is covered by the self-test with planted listings).
