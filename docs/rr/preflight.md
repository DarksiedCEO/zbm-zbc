# devtools/preflight.py: the falcon pre-check, automated

The falcon doctrine (Dec 11 2026, section 3) asks every engineer to run a pre-check before hand-back. This script
runs it deterministically: the same refs and inputs give the same report and the same exit code. It is a script
that runs checks, not an AI judgement.

## Usage

```
python3 devtools/preflight.py --base 87e98a58 --head HEAD \
    --lane docs/rr/<lane>/preflight-lane.json \
    [--equivalents docs/rr/<lane>/equivalents.json] \
    [--repros <dir> --markers <markers.json>] \
    [--claims docs/rr/<lane>/claims.json] \
    [--require-parity] [--out <dir>]
```

- Run it from your worktree, after you commit. It checks the **committed** head only: every check runs on a fresh
  temporary `git worktree` of `--head`. It removes those worktrees when it finishes.
- `--lock-scope per-command` (default): every command takes the suite lock for itself, and the harness takes it
  around each test run. That is fair to others, but on a busy box each of the many acquisitions can wait behind jobs
  that hold the lock for a whole run. `--lock-scope run`: preflight takes the suite lock once, holds it for its whole
  run, and gives the harness a private lock. That is what `flock <whole run>` does. If it cannot get the lock within
  `--lock-timeout`, every selected check fails with that reason.
- Do **not** wrap it in `flock /tmp/zbm-suite.lock`. It takes that lock itself around every command (the mutation
  harness takes it around every test run), with a bounded wait (`--lock-timeout`, default 7200 s). If you wrap it,
  it waits for itself until that timeout runs out.
- Output: `<out>/preflight-report.json` and `<out>/preflight-report.md`. The default `<out>` is
  `$TMPDIR/preflight-<head12>`. The Markdown is also printed. Put its table at the top of your report.
- `--only mutation,lint,...` runs some of the checks. The report is then marked **NOT VALID FOR HAND-BACK**. The
  same goes for `--allow-unpinned` (harness files that differ from the pins below).

## Exit codes

| code | meaning |
|---|---|
| 0 | every check passed (or was "not provided" / "absent", see below) |
| 1 | the script itself crashed (a bug: report it) |
| 2 | usage or input error: nothing was judged |
| 4 | mutation failed |
| 8 | lint / checks failed |
| 16 | a repro still shows its break marker |
| 32 | a claim failed (output mismatch, or its can-fail proof does not fail) |
| 64 | switch-off parity failed |

When several checks fail, the code is the sum of their bits (all five = 124). Example: `exit 36` = mutation (4) +
claims (32).

## The checks

### 1. Mutation on changed lines

- The changed lines come from `git diff --unified=0 <merge-base(base, head)> <head>`. A pure deletion marks the line
  it follows.
- Every changed Python module that is not a test (not `test_*.py`, `*_test.py`, `conftest.py`, nor under a
  `tests/`, `test/` or `fixtures/` directory) gets one run of Lane M's mutation harness. The harness is
  `devtools/mutation_harness.py` at commit `304f569`, the pin the Lane CI mutate job uses. The script reads it with
  `git show` and checks its sha256 `f19a1390...`.
- Harness flags: `--lines <changed ranges> --seed 1 --max-mutants 40`, plus the tests the lane file maps to the
  module.
- **Bar:** 0.80 for money modules, 0.70 for the others. The bars are fixed in the script.
  `devtools/preflight_money_modules.json` only classifies modules: `money` and `other` lists of fnmatch globs, each
  entry with a reason. **A module on neither list is money.** A module on both lists is money.
- **Scores:** `score_raw` counts your listed equivalents as survivors. `score_without_equivalents` leaves them out,
  and that score is held to the bar. A module also fails if any of these happen:
  - the harness exits non-zero (for example, a listed equivalent was killed, so it is not equivalent);
  - a mutant ends in `error`;
  - the report is incomplete;
  - the target changed during the run.
- A module whose changed lines hold no mutation site reports `no-mutants`. It does not fail.
- A changed module with no tests in the lane file fails. Tests are never guessed.
- `--mutation-remote eng-<lane>-<n>` sends the mutation step to `remote_test.sh` MUTATION mode on GitHub runners
  instead. **That mode only partly supports this check:**
  - it mutates `services/<svc>-py/src/*.py` modules only, from one service per run;
  - its config has no `lines` key and no equivalents input, so it samples 40 mutants from the **whole** module.

  Preflight therefore scores only the remote results on changed lines and applies your equivalents itself. A
  remote sample that hits none of your changed lines fails ("run locally"). Remote mode also pushes your lane
  branch, as `remote_test.sh` always does, and it refuses to run unless `--head` is your worktree's HEAD.

### 2. Lint and checks

- **ruff:** `uvx ruff@0.15.11 check --select E,F,W --ignore E741 --line-length 120` on the changed `.py` files (the
  command from the common brief). `--ruff` overrides the command. A ruff that cannot run is a failure.
- **2026 code harness:** `modern_code_check.py check --base <base> --strict-allowlist` in local mode, run exactly as
  the Lane CI `lane-code-harness` job runs it. That means:
  - the seven harness files come from commit `225c80f`, each sha256-checked;
  - the pinned approvers and release-date files are installed only where the lane has none;
  - a lane copy that differs from the pin fails;
  - `MODERN_CODE_CI` is unset.
- **gitleaks:** if gitleaks is on PATH (or at `/home/claude/tools/gitleaks/gitleaks`), the script runs
  `gitleaks git` on `merge-base..head` and `gitleaks dir` on the head tree, with the repo's `.gitleaks.toml`.
  Otherwise the report says **"deferred to CI"**, and that does not fail the check.

### 3. Repro replay

`--repros <dir> --markers <file>`. The markers file (JSON or YAML) looks like this:

```json
{"repros": [{"id": "rt-revenant-3", "cmd": ["python3", "{repros}/revenant_3.py"], "marker": "BREAK-RT3",
             "expect_exit": 0, "cwd": "tree", "timeout": 600}]}
```

- `{repros}` becomes the repros directory and `{tree}` the head tree. Commands run in the head tree by default
  (`"cwd": "repros"` for the repros directory). There is no shell.
- A repro fails when its marker appears in its output, when it times out, when it cannot run, or when its exit code
  differs from `expect_exit` (if given). Use `expect_exit`: a repro that crashes before reaching the code also prints
  no marker.
- The marker must be a non-empty string.

### 4. Claims with can-fail proofs

`--claims <file>` (JSON or YAML). Every number or pass/fail statement in your report gets a claim:

```json
{"claims": [
  {"id": "mutation-score", "text": "fix_ledger.py scores 0.87 without equivalents",
   "cmd": ["python3", "-m", "pytest", "-q", "services/x-py/tests/test_fix_ledger.py"],
   "expect": {"exit": 0, "regex": "^14 passed"},
   "can_fail": {"planted": "planted/no-cap.patch"}},
  {"id": "rejects-bad-input",
   "cmd": ["python3", "tools/check.py", "fixtures/good.json"], "expect": {"stdout": "ok"},
   "can_fail": {"fixture": "fixtures/bad.json", "cmd": ["python3", "tools/check.py", "{fixture}"]}}
]}
```

- `expect` needs an expected output: `stdout` (exact, compared after stripping surrounding whitespace), `contains`
  (list of substrings) or `regex` (multiline). `exit` defaults to 0.
- `can_fail` is required. Without it the claim fails. It names exactly one of:
  - `planted`: a patch file. It is `git apply`'d to a fresh head worktree, and the command (or `can_fail.cmd`) must
    then **not** give the expected output. A patch that does not apply, or changes nothing, fails.
  - `fixture`: a file. `can_fail.cmd` must use `{fixture}`, and run with it, it must not give the expected output.
- A proof that still gives the expected output is "still holds (cannot fail)", and the claim fails.
- Relative `planted`/`fixture` paths are relative to the claims file.

### 5. Switch-off parity

By convention a lane's parity test is a pytest test marked `@pytest.mark.switch_off_parity`.

- Preflight runs `pytest -m switch_off_parity tests` in every service the diff touches, or in the lane file's
  `parity.paths`, with `PYTHONPATH=src:tests` for services.
- No marked test (pytest exit 5) reports **absent**. Absent fails only with `--require-parity`, with
  `"parity": {"require": true}` in the lane file, or when the lane file declares `parity.paths` (a declared hook
  must exist).

## Lane file

```json
{
  "mutation": {
    "services/detection-py/src/agents/fix_ledger.py": {
      "tests": ["tests/test_fix_ledger.py"],
      "deselect": [], "timeout": 300, "deadline": 7200
    }
  },
  "parity": {"paths": ["services/detection-py"], "require": true, "timeout": 1800}
}
```

- **Service modules:** the harness runs in `services/<svc>-py` with `PYTHONPATH=src:tests` and copies that service.
- **Other modules:** the harness runs from the repo root and copies the module's directory. Override this with
  `workdir`, `copy` and `env`.
- **Limits:** `timeout` is per mutant and `deadline` is per module (whole run).
- **Booleans:** must be JSON/YAML booleans (C1). `"false"` is refused.

## Equivalents file

```json
{"equivalents": [{"module": "services/x-py/src/a.py", "id": "cmp-flip:cap:1a2b3c4d5e",
                  "reason": "amount is an int >= 1 here, so < 1 and <= 0 are the same test"}]}
```

- Ids are the harness's own (`mutation_harness.py list ...`).
- A reason needs at least 20 characters saying why no test can tell the mutant apart.
- An entry for a module the diff did not change fails (stale). So does an entry the harness kills.

## Determinism

- The report holds no timings or timestamps. Temporary paths appear as `<tree>`, `<work>` and `<repros>`. Output
  tails are kept only for failures, with ANSI colour codes stripped. Apart from that they are copied as printed: a
  tool that prints the time in its failure output (gitleaks does) makes that tail differ between runs. Statuses,
  scores and exit codes do not.
- Progress lines go to stderr only.
- SIGTERM (for example from `timeout`) unwinds normally, so the temporary worktrees are removed (exit 143). An
  interrupted mutation harness may leave its own `/tmp/zbm-mutation-*` directory behind.
- `devtools/test_preflight.py::TestEndToEnd::test_report_is_deterministic` runs the same fixture twice and compares
  the bytes.

## What it does not do

- It does not run the full service suite: run `remote_test.sh` (falcon section 3, item 6).
- It does not judge whether your rule tests are the right rules (falcon item 2). Put "rule tests pass" in the claims
  file.
- Lane CI does not run the devtools tests (lanes.yml runs `services/<svc>/tests` only), and ci.yml does not list
  `devtools/test_preflight.py` yet: open item for the coordinator (C6).

## Dogfood: preflight on its own diff

Inputs are in `docs/rr/preflight-self/`: the lane file, equivalents, six claims (each with a planted patch as its
can-fail proof) and one repro. The repro is self-found during the build, not a red-team finding. Command:

```
python3 devtools/preflight.py --base 87e98a58 --head HEAD --lock-scope run \
    --lane docs/rr/preflight-self/lane.json --equivalents docs/rr/preflight-self/equivalents.json \
    --repros docs/rr/preflight-self/repros --markers docs/rr/preflight-self/markers.json \
    --claims docs/rr/preflight-self/claims.json
```

History (each run's numbers come from its own preflight-report.json):

- At f074927, mutation scored 0.575 (23 killed, 17 survived of 40 sampled from 894) against the 0.70 bar, so it
  FAILED. Fourteen survivors were test gaps, now covered by tests. Three are listed as equivalent, with reasons.
- At 3cb57c4, preflight.py scored 0.80 raw and 0.8649 without equivalents (32 killed, 5 survived, 3 equivalents
  held), a pass. Exit 36 came from two other faults, both now fixed:
  - the repro script was mutated as if it were a module. Files under `--repros` are now excluded.
  - two planted patches had gone stale after later edits, so "planted change does not apply". They are now
    regenerated. The claims check caught this as designed.
- The final run's numbers are in the hand-back report for the final head.

## Round 2 (rt-counterfeit on edb8ed8: three Highs where the gate went green when it should not)

- **Exit 128 = incomplete.** It is set whenever the report is not complete, so exit 0 means every required check
  ran with pinned tools. All of these count as incomplete:
  - `--only`, `--allow-unpinned` or `--bars`;
  - gitleaks "deferred to CI";
  - a module with changed lines but no mutant on them;
  - an equivalents file that is not committed at head.
- **Repros:** only the files a marker command names (via `{repros}/...`) are left out of mutation. A `--repros`
  directory that holds any other changed production module is refused (exit 2). An empty markers list is refused.
- **Bars:** the classification is read from the committed head (`git show <head>:devtools/preflight_money_modules.json`),
  never from the working tree. A module that is money at the merge-base stays money: the diff under test cannot lower
  its bar, only main can.
- **Claims:** the can-fail proof must run the claim's own command against a planted patch. A different
  `can_fail.cmd` is refused, and so are fixture proofs. (The fixture sections above describe round 1.)
- **Equivalents:** a module fails for review when more than half of its survivors are listed as equivalent.
