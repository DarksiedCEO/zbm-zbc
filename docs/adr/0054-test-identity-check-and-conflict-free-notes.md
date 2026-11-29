# ADR 0054 — Test identity against the base instead of a committed count; per-lane ADR amendment files

Status: implementation candidate on branch `claude/ci-counts-no-conflict-20261128` (founder-authorized change to
`.github/workflows/ci.yml` and `devtools/` for this task). Not yet run in GitHub Actions; see "Not verified". Revised after AEGIS rt-counterfeit on 6025616d (three Highs and
one review item), round 2 on 0c82e888 (one High, three review items) and round 3 on 2353aaf8 (four Highs, one
review item), closed below; round 4 on a57cd5e4 (three findings the lead ruled equal-visibility review items, with
the cheap hardening below and the limits disclosed); round 5 on 3109cfb4 (one High: a BOM-prefixed `.pth` import line); round 6 on fd7e4f75 (a
borderline High and a review item: the `.pth` scan could miss the base interpreter's site-packages); round 7
on da1bbb66 (a High and a review item: a `pyvenv.cfg` in `bin/`, and directories added by `.pth` path lines); round 8 on
b44eec3b (three review items, closed by structural fail-closed rules below); round 9 on c6102468 (one High: a base
listing ran after HEAD code in the same job; two review items); round 10 on 4de2a66f (two Highs: `python -m
pip` from the checkout root could be shadowed, and L5 parsed layout, not meaning); round 11: the first real CI run
(PR #83).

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

- Each CI test job resolves a base commit (`hygiene_check.py base --ref "$GITHUB_REF"`): on a pull request, the
  first parent of the merge commit `actions/checkout` checks out (`refs/pull/N/merge`) — the base tip the PR was
  merged onto, so the comparison is exactly "what merging this now would remove"; on a push to `main`,
  `github.event.before` (fetched at depth 1 when the clone lacks it); on anything else — `workflow_dispatch`, a
  branch's first push, any later push to `integration-**` or another branch — `merge-base(HEAD, origin/main)`
  (main is fetched, and the history deepened when the clone is shallow), so a removal made in an earlier commit of
  the branch is still compared with main. The checkouts use `fetch-depth: 2`. No base, no job: the step exits 2.
- Full listings on both sides (AEGIS rt-counterfeit H1). The suite is listed IN FULL, on HEAD and on the base, with
  a fixed command that takes none of the run's selection, before the run's R1-R4 window opens: pytest
  `--collect-only -o addopts=` through the same plugin, from the suite's directory, with no `-k`, `-m`,
  `--deselect` or path argument and `PYTEST_ADDOPTS` unset (the cold-ledger suite's one file is named in
  `hygiene_check.py`, not taken from ci.yml); `cargo test [--locked] -- --list` with no filter or `--skip`; `go test
  -list . ./...` from the suite's directory. The base tree is extracted with `git archive` into the run's work
  directory (outside the checkout and `/tmp`; nothing in `.git` changes); cargo builds it in its own target
  directory (sharing HEAD's `target/` made cargo list HEAD's test binary: `git archive` gives the base's sources the
  commit's older mtimes, so cargo found HEAD's binary fresh). No plugin from the job shapes a pytest listing
  (round 2 High: a plugin through `PYTEST_PLUGINS` + `PYTHONPATH`, or a `pytest11` entry point installed from a
  service's requirements.txt, deselected a test on the base, on HEAD and in the run alike): the listings run with
  `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `PYTEST_PLUGINS` and `PYTEST_ADDOPTS` cleared and `PYTHONPATH` set to the
  listing's own directory, and load only the hygiene plugin plus the allowlist's `listing_plugins` (each with `-p`
  and a reason; empty today — every suite pins pytest alone, and anyio's entry point changes no collection). The
  listing interpreter also runs with `-s` and `PYTHONNOUSERSITE=1`, without `PYTHONUSERBASE`, `PYTHONSTARTUP`,
  `PYTHONHOME`, `PYTHONSAFEPATH`, `PYTHONINSPECT`, `PYTHONPLATLIBDIR` or `PYTHONEXECUTABLE` (round 3: a user-site
  `.pth` set `PYTEST_PLUGINS` inside the process). Before any listing, every `.pth` file on the listing interpreter's site-packages paths — over-scanned, failing
  closed (round 6): the site directories of `sys.prefix`, `sys.exec_prefix`, `sys.base_prefix`,
  `sys.base_exec_prefix`, the venv itself, the base named by `pyvenv.cfg`'s `home` and the real executable's prefix,
  whatever `include-system-site-packages` says (site.py reads a missing key as true, and under `-I -S` Python 3.14
  reports the venv as `sys.prefix`); round 7: like site.py, the venv root is `dirname(exe_dir)` whether
  `pyvenv.cfg` sits in the venv root or in `bin/` (a cfg copied into `bin/` had made the scan look under `bin/` and
  miss the venv's own site-packages), with `exe_dir` taken from the listing's own interpreter path as given
  (unresolved, so a venv's `bin/python` symlink counts) and from its resolved path, and both `lib/` and `lib64/` are
  scanned (uv venvs); asked with `-I -S`, so none runs while it is asked — must be
  named in the allowlist's `pth_files` with a reason AND match one of its listed sha256 values, whether it holds an `import` line or not;
  anything else fails closed (round 3: a package installed from a requirements.txt shipped a `.pth` that set
  `PYTEST_PLUGINS`; round 5: a name-only entry let a BOM-prefixed import line through — the check read raw bytes,
  while site.py on 3.13+ decodes `.pth` files as utf-8-sig and splits with `str.splitlines`). The lines that count as
  code, for the module pins, are read the way any supported site.py would read them: utf-8-sig, utf-8 and the
  locale / latin-1 decodings, `str.splitlines` and universal newlines, leading white space and BOMs ignored. Round 4 hardening: every non-stdlib module an allowlisted `.pth` imports
  (`_virtualenv`, `_distutils_hack`) is pinned too — each copy of it on the path, file or package, by sha256 in the
  entry's `modules`; and no `sitecustomize` / `usercustomize` module or package may exist in any site directory,
  any directory of the interpreter's `-I -S` sys.path, any directory an allowlisted `.pth`'s path lines add (read
  as site.addpackage reads them: relative to the site directory, `#` and blank lines skipped; round 7), or the
  listing's own directory, except the interpreter's own
  stdlib one, matched by path under its stdlib directory and by sha256 (`stdlib_customize`).
- Order (round 3 High: a HEAD conftest, run by HEAD's listing, wrote `sitecustomize.py` / `conftest.py` into the
  directory the base was then extracted into, and the base listing imported them): the base is extracted with `git
  archive` into a FRESH directory (the run refuses one that already exists), every file's sha256 is recorded right
  after extraction and checked again just before the base listing, and the base is listed completely — and its
  tree removed — before any HEAD code runs: HEAD's listing, any build (cargo's `build.rs`, go's `TestMain` run only
  inside HEAD's listing or the run) and the run itself all come after. The tree's hashes are checked again AFTER
  the base listing too (round 4: a process left running by an earlier step — an sdist's `setup.py` during `pip
  install` — could write into the tree while it was listed); any change fails closed. The run
  keeps its environment: a plugin that deselects there leaves a listed test without an outcome, which coverage
  fails. Every listing has a timeout (`--list-timeout`, default 1800 s) and fails closed when it is hit. Go
  `Example` functions count as tests (`go test -list` prints those with an `// Output:` comment, and they run). A
  run whose `--cwd` is not the suite's own directory
  (`services/<name>`, `apps/<name>`) fails, since a narrower directory would narrow both listings.
- Identity: a test of the base's full listing that HEAD's full listing lacks fails (`HYGIENE R6-identity`) unless a
  line ADDED by the branch to `docs/test-removals/*.md` lists it with a reason (format:
  `docs/test-removals/README.md`). Only the `+` lines of `git diff -U0 --no-renames <base> HEAD --
  docs/test-removals/` count, and an added line that already exists in a removal file on the base allows nothing
  (H2: a blank-line touch or a pure rename of an old file used to bring all its entries back). An added entry must
  be ASCII only — a zero-width space, a soft hyphen or a Cyrillic look-alike made a copy of an old entry look new
  (round 3) — and the separator is ` -- ` (or ` - `). Lines are compared
  after normalising (NFKC, every Unicode dash and quote unified, white space collapsed, casefolded, punctuation and
  symbols dropped from the reason), so a near-copy of an old entry allows nothing either. One file per branch,
  so removals never conflict either. A rename is a removal plus an addition. An entry for a test HEAD still has
  fails.
- Coverage: every test of HEAD's full listing must have an outcome in the run itself — passed, failed, or skipped
  (R5 then judges the reason); a platform-only test is absent from the listing where it does not exist. A test
  collected but never run fails (`HYGIENE R6-coverage`): this catches a run narrowed by ci.yml (`-k`, `-m`,
  `--deselect`, paths, `PYTEST_ADDOPTS`, ini `addopts`, `-- --skip`, a go package pattern) and a session the suite
  itself ends early (`pytest.exit(returncode=0)` in a conftest hook).
- Moved suites (H3): when the suite's `--cwd` does not exist on the base, the base is checked for the suite: its row
  in the base's `docs/test-counts.md`, its id in the base's ci.yml, its own directory on the base, or files git sees
  as renamed into the new directory. If any is found, the job fails unless the branch adds a ``- `<suite>` `moved:
  <old dir>` -- <reason>`` line, and the base is then listed from that old directory. The `moved:` target is
  validated: a plain relative path inside the base tree (no `..`, no absolute path, no symlink on the way), an
  existing directory of the base, and EXACTLY the suite's whole old home — its conventional directory
  (`services/<name>`, `apps/<name>`) or a `--cwd` of the base's ci.yml. A subdirectory of it is refused (round 3: it
  would compare part of the old suite only), and git's rename evidence alone is not enough. A target where the suite
  has no test on the base fails. Only a suite id the base has no trace of passes, with a notice.
- Additions need no edit anywhere. Two branches that add tests to one suite and their own ADR amendment files merge
  in either order without a conflict (simulated on this branch: see the commit's report).
- pytest parametrization: the unit is the test function with its number of cases. A function that keeps at least as
  many cases may change their ids; losing a case needs an entry naming the case or the function. Reason: some ids
  are not reproducible — seo-py's `test_h1_supported_codings_decode` parametrizes over gzip bytes that embed the
  compression time, so the same tree collected twice gives different ids.
- go and cargo: exact names as a multiset (the same name in two packages or binaries is counted twice).
- Fail closed: the base not a commit of the clone, `git archive` failing, either full listing exiting with an error
  (a syntax or import error, a cargo or go build failure), or this run's outcomes unreadable, each fail the job. In
  GitHub Actions (`GITHUB_ACTIONS=true`) a pytest, cargo or go run without `--base`, or with the self-test's
  `--list-cmd`, fails; locally a run without `--base` is skipped with a printed line. `devtools/test_hygiene_check.py`
  (`CiWiring`) fails when a ci.yml pytest, cargo or go run lacks `--base "$BASE_SHA"` or has `--list-cmd`, its job
  lacks the base step (with `--ref`), or its checkout lacks `fetch-depth: 2`.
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
M`). Replaced by the full-listing identity and coverage checks above, which are stricter: a branch that deletes one
test and adds another passed the count check and fails this one; a lost test on macOS was found only through the
per-OS count arithmetic and is now found by name.

## What is still not checked (the same limits as the old count check)

- A test skipped for a reason on the suite's allowlist (`expected_skips`) counts as having an outcome: a branch can
  turn a test into such a skip. The old count check counted it too.
- A parametrized function may swap its cases for other cases (same function, at least as many cases) without an
  entry. The old count check allowed any swap that kept the total.
- A `conftest.py` hook (`pytest_collection_modifyitems`, `pytest_pyfunc_call`, …) runs in the listings and the run,
  from each side's own tree. One the branch ADDS (or changes) is caught: on HEAD it deselects from the listing (a
  base test goes missing) or from the run only (a listed test gets no outcome). One present, unchanged, on BOTH
  sides shapes both listings the same way; that is the same limit as the old count check, which counted what the
  same conftest let through.
- The suite's own code can still lie about a test it collects, as it could to the old check: a conftest that
  makes `pytest_pyfunc_call` return without calling the body, one that rewrites the results file the plugin writes,
  or a module that parametrizes differently when it sees `--collect-only`. (A test printing another test's outcome
  line no longer counts: go needs the runner's own `=== RUN` line as well, and cargo's `test result:` summaries must
  count at least the whole listing — the same summaries the old count check read — and report nothing filtered
  out. A go test that prints BOTH a forged `=== RUN` and a forged `--- PASS` line for another test still counts it;
  the old check, which counted `=== RUN` lines, was fooled the same way.)
- Correction (round 3): an earlier revision listed "a `.pth` file of an installed package" here as the same limit as
  the old count check. It was not — the old check counted the run, which such a `.pth` changed too — and it is now
  closed by the `pth_files` allowlist above, with the modules those `.pth` files import pinned as well (round 4).
- A cargo run narrowed to one target (`cargo test --lib`) whose test prints a forged `test ... ok` line and a forged
  `test result:` summary that reports nothing filtered out (round 4, review): the integration-test binary never
  builds, so no real summary reports it. The old count check summed the same summaries and was fooled the same way.

## Round 8: structural rules for the start-up scan

Three review items, each closed by a rule rather than one more pattern:

- `._pth`: CPython 3.11+ honours a `<exe-stem>._pth` / `python._pth` / `pythonXY._pth` next to the executable, and
  it replaces `sys.path` entirely. ANY `*._pth` in any executable directory the scan computes — the listing
  interpreter as given and resolved, the scan's own, the base executable, `pyvenv.cfg`'s `home` — fails closed,
  named; the interpreter's own directories are checked before it is even run.
- Non-directory path entries: the `sitecustomize` scan lists directories, so a zip or egg on `sys.path` went
  unscanned, and a `.pth` path line naming a file was skipped. Any `sys.path` entry the scan sees, or path-line
  target, that exists but is not a directory fails closed unless its sha256 is pinned in the allowlist's
  `path_files` (empty: no interpreter CI uses has one; the stdlib `pythonXY.zip` entry is normally absent).
- Order: module pins were checked before later `.pth` files had added their directories. The scan now runs two
  passes: pass 1 gathers every directory (site directories, the `-I -S` `sys.path`, the listing's directory and
  every path-line directory, to a fixed point); pass 2 checks every module copy and every `sitecustomize` /
  `usercustomize` against that complete set.

## Round 9: a suite's base listing comes before any HEAD code in its job

The High: in the ledger-rust job the branch's `cargo test` ran before the cold-ledger-shutdown pytest suite's
hygiene run, so a HEAD test able to write to the runner's toolcache Python (a stdlib module such as
`encodings/__init__.py`) could have poisoned that suite's base listing and its HEAD listing alike. Interpreter
integrity cannot be scanned for, so the fix is ordering, made a rule:

- In every CI job, a suite's base listing (inside its pytest / cargo / go `hygiene_check.py run`) happens before
  any HEAD-controlled code runs in that job. The cold-ledger-shutdown suite moved to its own job,
  `ledger-cold-shutdown` (a fresh runner; chosen over reordering because ledger-rust holds two identity runs, and
  only one of them can be first in a job); its crates come from `cargo fetch --locked` (no build script runs).
  delivery-py's `ruff check` and orchestrator-go's `go vet` (which compiles HEAD's code) now run after their test
  steps.
- Lint rule L5 (`hygiene_check.py lint`) parses ci.yml and fails any job where a step before a pytest / cargo / go
  run is not an action pinned by commit SHA or a run step made only of known setup commands (toolchain install, the
  base step, `pip install` of the pinned requirements or pytest, `uv sync --frozen`, `cargo fetch --locked`), naming
  the job and the step. It flagged exactly the three cases above on the previous ci.yml.
- Honesty about "setup": `pip install -r` and `uv sync` run build backends of the packages the branch's
  requirements / lockfiles name, which is HEAD-controlled code. It is a dependency change, the equal-visibility
  limit above; the lint does not pretend otherwise. The base step and the hygiene run themselves run the branch's
  own `devtools/` (the branch controls its validator, also disclosed).
- Review items: a `.pth` line counts as code exactly as site.py decides (`import ` or `import\t`; `importdir` is a
  path line and its directory is scanned); a `._pth` beside the base executable named by `pyvenv.cfg`'s `home` is
  read before the interpreter runs (it may not start with one), named in the error; and the round-8 fixed-point
  loop, which could never iterate (site.py reads `.pth` files in site directories only), is one sweep now. The race
  (R2) stays the disclosed limit.

## Round 10: nothing before the base listing can load code from the checkout; L5 reads strictly

- H1: `python -m pip` puts the working directory first on `sys.path`, so a branch's top-level `pip/__main__.py` ran
  in the steps before the base listing (python-tests, ledger-cold-shutdown). Every Python invocation before a
  hygiene run now uses isolated mode: `python -I -m pip install …` (no cwd or script directory on `sys.path`, no
  `PYTHON*` variables) and `python3 -I devtools/hygiene_check.py base …`. Audit of the other pre-hygiene tools:
  `uv sync --frozen` uses the branch's lockfile and project (the dependency trust boundary below; `uv` itself is
  the setup-uv binary on PATH, which holds no checkout directory); `cargo --version` / `cargo fetch` and rustup
  read `rust-toolchain`, `rust-toolchain.toml`, `.cargo/config` and `.cargo/config.toml` from the working directory
  and its parents, where a toolchain `path`, a `rustc-wrapper` or a target `runner` would run a branch binary —
  so `hygiene_check.py base`, the first step after checkout in every test job, now fails closed when the branch
  adds, changes or removes any such file, unless its path and sha256 are pinned in the allowlist's
  `toolchain_files` (empty: the tree has none). `go version` / `node --version` read no checkout file that can run
  code (a `go.mod` `toolchain` line can only select an official, checksummed Go release).
- H2: L5 now reads ci.yml with a strict reader (no YAML library is a devtools dependency, so none is used) that
  accepts only the canonical forms ci.yml uses, and fails closed — naming the job and line — on anything else in a
  job that lists a base: flow-style steps, quoted keys, `|-` / `>` / next-line `run`, other indents, trailing
  comments on structural keys, anchors / aliases / merge keys / tags anywhere in the file, duplicate keys, `run :`,
  `--kind=` or a quoted kind, more than one hygiene run in the job or in its step. Before the hygiene run it also
  fails on any `env:` / `shell:` / `working-directory:` (except in the byte-for-byte canonical base step), job or
  workflow `defaults:` other than an allowlisted `run: working-directory: services/<svc>`, workflow `env:` other
  than its exact block, `container:` / `services:`, a matrix that is not plain tokens, a `${{ }}` expression
  outside the two allowlisted exact setup forms, a local (`./`) or `docker://` action even with a SHA, an action
  step with `run`, and any `GITHUB_ENV` / `GITHUB_PATH` write outside the canonical base step. The hygiene step
  itself must be `set +e` and then the canonical command, with only `shell: bash`, `working-directory: .` and its
  allowlisted `env` entries. All 57 round-10 bypass forms fail it (self-test `CiOrder`); the real ci.yml passes;
  c6102468's ci.yml fails on its three cases (and on the non-isolated pip / base step forms).
- A ci.yml edit is reviewer-visible, so H2 is defense in depth; it is closed this way all the same.

## Round 11: the first real CI run — outcomes are read from stdout only

On PR #83's first CI run, `ledger-rust (ubuntu-24.04)` failed R6-coverage on a test that had run: the suite's
stderr (the spawned server's log, `ledger-rust: EVENT `) was written without its newline yet when libtest's stdout
outcome line `test persistence::tests::opening_a_fresh_path_starts_empty_and_valid ... ok` arrived, and the two
landed on one line of the merged output, so the line-anchored outcome parser saw no outcome. It failed closed (a
false red, nothing slipped through). Fix, structural: `hygiene_check.py run` reads the child's stdout and stderr
from separate pipes, echoes both to the job log as they arrive, and parses outcome lines (cargo `test … ok`,
`test result:` summaries, go `=== RUN` / `--- PASS`, node TAP) from stdout only — where libtest, `go test -v` and
`node --test` write them. The full listings read stdout only as well (stderr goes into the failure tail). pytest is
unaffected: its outcomes come from the plugin's results file. The parser stays anchored at line start (matching
mid-line would widen results forging), and R6-coverage is exactly as strict: a forged outcome or summary line
written to stderr is not counted. libtest captures a test's own `print!` / `eprint!` (no `--nocapture` is used), so
the stdout-only rule changes nothing for them; what remains is a process a test spawns that writes to the INHERITED
stdout without a newline — that can still split an outcome line and fail the run closed (a false red, never a
false green).

## Round 12: the first-CI `.pth` pin (coloredlogs)

PR #83's CI failed `delivery-py (3.13)` closed on `.venv/lib/python3.13/site-packages/coloredlogs.pth` (and its
`lib64` path): the first-run case the "First CI run" note above predicted, with the file named. Pinned, the rule
unchanged: the entry holds the `.pth`'s sha256 (coloredlogs 15.0.1, the wheel `uv.lock` pins, its sha256 checked
against the lock), the `coloredlogs` package its code names and the `humanfriendly` 10.0 package coloredlogs imports
(every module an entry pins is now checked, not only those its code names). Its one line imports coloredlogs and
installs a log handler only when `COLOREDLOGS_AUTO_INSTALL` is set; that variable, and `SETUPTOOLS_USE_DISTUTILS`
(read by `distutils-precedence.pth`), are dropped from the listing environment. Every other wheel `uv.lock` installs
on Linux x86_64 for Python 3.12 and 3.13 was downloaded, checked against the lock's sha256 and searched: only
setuptools 84.0.0 ships a `.pth` (`distutils-precedence.pth`, already pinned). The lock's sdist-only packages
(grpcio, grpcio-tools, jsonschema-rs, audioop-lts, forbiddenfruit) carry `sys_platform == 'never'` and are not
installed; pywin32 is Windows-only; the two git-sourced deer-flow packages are built from their pinned commit.

## Same visibility as the old check: dependency changes are a trust boundary

Round 4 found three ways a branch can still shape the listings, all of which need the branch to ADD OR CHANGE a
package in a service's `requirements.txt` (or `pyproject.toml` / `uv.lock`): a package that replaces a module an
allowlisted `.pth` imports with a matching name; site-packages content other than `.pth` files and
`sitecustomize` / `usercustomize` (which are checked) — for example a module that shadows one pytest imports from
site-packages; and a process an sdist's `setup.py` leaves running from the `pip install` step, which can race the
checks (the base tree is verified before and after its listing, but not continuously). The lead's ruling: that diff
is at least as visible as the old check's need to edit the `docs/test-counts.md` row, so these are equal-visibility
limits, rated review, not High. Dependency changes are therefore a trust boundary of this check. Recommendations,
each Andre's decision (nothing here is created by this change):

- `pip install --require-hashes` with hash-pinned requirements files for every service (the Railway images already
  install `deploy/python/requirements.lock.txt` that way), so an install cannot pull an unreviewed sdist.
- CODEOWNERS on `services/*/requirements*.txt` (and `pyproject.toml` / `uv.lock`), `devtools/` and `.github/`, with
  branch protection that requires a code-owner review.
- The structural fix, as the next step: a separate CI job that lists the BASE before any HEAD dependency is
  installed — a fresh runner, the base's own pinned requirements, the base tree only — and hands its full listing to
  the test jobs as an immutable artifact (by digest), so nothing HEAD installs can reach the base listing at all.
  Not built in this change.
- The branch controls its own validator: `devtools/`, `.github/workflows/ci.yml` and the allowlist are files of the
  pull request, so a branch can weaken the check in the same change. This was equally true of the count check.
  Recommendation for Andre (his decision; no file is created here): a CODEOWNERS entry for `devtools/` and
  `.github/` plus branch protection that requires a code-owner review, so a change to the validator cannot merge
  without someone outside the lane reading it.

## Consequences and risks

- Cost: each job lists HEAD and the base once more. pytest collection takes seconds; ledger-rust builds the base
  in a separate target directory (its dependencies too, a few minutes; the HEAD listing reuses `target/`); go builds
  the base's test binaries without `-race` (the build cache is content-addressed, so this is shared safely).
- A pull request that removes a Python dependency the base's tests import makes the base's collection fail in the
  head's environment, which fails the job closed. There is no override; the remedy is to land the dependency removal
  after the tests that need it are gone, or to change this rule.
- A removal must be listed on the branch that makes it; when two branches both remove the same test, each lists it
  in its own file.
- `required` (the one check branch protection requires) needs the same jobs as before; any new failure mode above
  turns it red, which is the intent.

## First CI run: start-up code pins

The listings fail closed on any `.pth`, imported module or `sitecustomize` that `devtools/hygiene_allowlist.json`
does not pin. Pinned from the exact versions CI installs, where ci.yml determines them: uv 0.8.17 (setup-uv's
`version`; its `_virtualenv.pth` and `_virtualenv.py`, from the PyPI sdist) and setuptools 84.0.0 (delivery-py's
`uv.lock`; its `distutils-precedence.pth` and `_distutils_hack`, from the PyPI wheel). NOT determined by ci.yml:
the exact setup-python interpreters (`python-version: "3.12"` / `"3.13"` take the image's newest patch release)
and what they ship besides pip (no `.pth` or `sitecustomize.py` is expected; none is pinned), and whatever pip
version or extra packages those images carry. If one ships start-up code, the first CI run fails with

    HYGIENE R6-identity python:<svc>: the base <sha> could not be listed, so the identity check fails closed: the
    listing interpreter has start-up code that is not allowlisted, so the listings fail closed: <path> (<reason>)

and the one-line fix is to add the named file to the allowlist after reading it: `{"name": "<file>.pth", "sha256":
["<sha256 printed>"], "why": "<what it is>"}` in `pth_files` (a module it imports: its printed sha256 in that
entry's `modules`; a stdlib `sitecustomize.py`: its sha256 in `stdlib_customize`).

## Not verified

Local only: the base resolution for real GitHub events (merge ref parents, `github.event.before`, the depth-1 fetch
of a deeper `before`, the fetch and unshallow of `origin/main` for other events), the macOS runners' `python3` (the base step and the ledger-rust / orchestrator-go hygiene runs
use the runner's `python3`; extraction needs Python's tar `filter="data"`, present in 3.12+ and backported to 3.9.17+,
3.10.12+, 3.11.4+), and the cargo and go listings on the real suites (this machine's go and cargo cannot build them;
their parsing is covered by the self-test with planted listings).
