# devtools/preflight.py: the falcon pre-check, automated (zero-trust redesign, Dec 11 2026)

The falcon doctrine (section 3) asks every engineer to run a pre-check before hand-back. This script runs it
deterministically. It is a script that runs checks, not an AI judgement.

Two red-team rounds (edb8ed8, 28c0419) found ten fake-green Highs of one class: the gate trusted inputs that the
caller or the diff controls. The redesign removes that class by construction: **the gate derives everything from git
objects and pinned tools, and the caller supplies only the lane name.**

## Usage

```
python3 devtools/preflight.py --lane <lane> [--out <dir>] [--require-parity] [--only <kinds>]
```

- Run it from your worktree after you commit. It judges the **committed HEAD** only: every check runs on a fresh
  temporary `git worktree` of HEAD, removed afterwards.
- `--base <rev>` is optional and only an assertion: a commit other than the lane's base is refused (exit 2).
- `--only` runs a subset; the report is then incomplete (exit bit 128).
- `--lock`, `--lock-timeout`, `--nice`, `--lock-scope per-command|run` control the shared suite lock (default
  `/tmp/zbm-suite.lock`). Do not wrap the script in `flock` on the same lock.
- There are no override flags. `--bars`, `--equivalents`, `--repros`, `--markers`, `--claims`, `--harness`,
  `--code-harness-dir`, `--allow-unpinned`, `--ruff`, `--gitleaks`, `--mutation-remote`, `--remote-test` and `--head`
  are gone; passing one is a usage error.

## Where each input comes from

| input | source | who controls it |
|---|---|---|
| main | the commit `git ls-remote MAIN_URL refs/heads/main` names (run outside the repo, so the repo's config cannot redirect it), which must be in the clone | the reviewed main branch |
| lane base | `devtools/preflight_lanes.json` **on main**; a lane not listed there uses `merge-base(main, HEAD)` | main |
| money bars | `devtools/preflight_money_modules.json` **on main**; anything not listed as "other" is money (0.80) | main |
| non-production allow-list | `devtools/preflight_scope.json` **on main**: exact paths, each with a reason | main |
| tests per module, parity paths | `docs/rr/<lane>/lane.json` in the **head commit** | the lane (mutation judges it) |
| equivalents, claims, planted patches, repros | `docs/rr/<lane>/*.json` and `planted/*.patch` in the **head commit** | the lane, each checked by the gate (below) |
| mutation harness, code harness | git objects at pinned commits, sha256-pinned | pinned in preflight.py |
| ruff 0.15.11, gitleaks | absolute paths, sha256-pinned (no PATH lookup) | pinned in preflight.py |

The working tree is never read. Copies of the three main manifests on a lane branch have no effect until merged.
Every git call ignores replace refs (`GIT_NO_REPLACE_OBJECTS=1`) and hooks; diffs use `--no-ext-diff --no-textconv`.

## Exit codes

0 every check ran with pinned tools and passed; 2 usage/config error (nothing judged); otherwise the OR of mutation 4,
lint 8, repro 16, claims 32, parity 64, plus 128 when the report is incomplete. 1 means the script crashed.

Incomplete (128) means: `--only`; a pinned tool missing or with a different sha256 (that part did not run); a changed
non-Python file under `src/` that main's allow-list does not name; a module with changed lines but no mutant on them.

## The checks

### 1. Mutation (scope and equivalents)

- **Scope.** Every changed `.py` file is production, except (a) a file main's allow-list names, and (b) outside any
  `src/` directory, a file named `test_*.py`, `*_test.py` or `conftest.py`. Under `src/` there are no name or
  directory exceptions (`src/fixtures/`, `src/tests/` are production). Repros never exempt anything.
- Each production module gets one run of the pinned harness on its changed lines: seed 1, cap 40, the lane's mapped
  tests. Bar 0.80 for money, 0.70 for modules main lists as other. Any harness failure, incomplete report, changed
  target, errored mutant or killed "equivalent" fails the module.
- **Neutral-change probe.** Before mutating, the gate appends an unused name (derived from the head sha, so a commit
  cannot predict it) to the target and runs the mapped tests. If they fail, they react to source text (a hash, a
  snapshot), not to behaviour, and the module fails.
- **Timeouts.** A timed-out mutant counts as detected, so the per-mutant timeout is at least 60 s, and when any
  mutant timed out it must be at least 3x the harness's baseline run.
- **Equivalents** (`docs/rr/<lane>/equivalents.json`):

  ```json
  {"equivalents": [{"module": "services/x-py/src/a.py", "id": "cmp-flip:cap:1a2b3c4d5e",
                    "reason": "amount is an int >= 1 here, so < 1 and <= 0 are the same test",
                    "inputs": ["python3", "-c", "..."]}]}
  ```

  The gate builds the mutant with the pinned harness's own `generate`/`apply_mutant` and runs `inputs` on the
  original and on the mutant (two head trees). Any difference in exit code or output refuses the equivalent. Only
  accepted equivalents reach the harness. Equivalents must be **strictly fewer than half** of the survivors. An
  entry for an unchanged module, or for an id that is not a mutant at head, fails. The differential check can only
  refute an equivalent, not prove one: a weak `inputs` command proves little, and the reviewer still reads the reason.

### 2. Lint

The pinned ruff (`check --select E,F,W --ignore E741 --line-length 120` on the changed `.py` files), the pinned 2026
code harness (`check --base <base> --strict-allowlist`, trust inputs installed as Lane CI does), and the pinned
gitleaks on the lane's commits (`base..head`) and on the head tree.

### 3. Repros (`docs/rr/<lane>/repros.json`)

```json
{"repros": [{"id": "fg3_bars", "finding": "...", "marker": "BARS_SELF_SERVED", "expect_exit": 0, "timeout": 600,
             "files": [{"path": "/abs/path/fg3_bars.py", "sha256": "<64 hex>", "as": "fg3_bars.py"}],
             "cmd": ["python3", ".aegis-repro/fg3_bars.py"]}]}
```

Each file's sha256 is checked, the files are copied to `<head tree>/.aegis-repro/<as>`, and the command runs from
the tree root. A repro passes only when it exits with its declared `expect_exit` (required) and its output lacks the
marker. A crash, a timeout, a missing or changed file is a fail. A repro is a check only.

### 4. Claims (`docs/rr/<lane>/claims.json`)

```json
{"claims": [{"id": "unlisted-is-money", "text": "...", "cmd": ["python3", "-c", "..."],
             "expect": {"exit": 0, "stdout": "money 0.8"},
             "target": {"path": "devtools/preflight.py", "function": "classify"},
             "can_fail": {"planted": "docs/rr/<lane>/planted/unlisted-is-other.patch"}}]}
```

The claim's command must give the expected output on HEAD. Its proof is the planted patch (read from the head
commit), checked by diff inspection before it is applied: the target must be a production file; the patch may touch
only that file, may not add, delete or rename files or change modes, and every line it removes or adds next to must
lie inside the target function (decorators included) or `lines: [lo, hi]`. Then the same command runs on a tree with
the patch applied and must not give the expected output. `can_fail` takes only `planted`.

### 5. Switch-off parity

`pytest -m switch_off_parity` in each changed service (or the `parity.paths` lane.json declares; declaring paths makes
parity required, as does `parity.require` or `--require-parity`).

## Lane file (`docs/rr/<lane>/lane.json`)

```json
{"mutation": {"services/detection-py/src/agents/fix_ledger.py": {"tests": ["tests/test_fix_ledger.py"],
                                                                 "timeout": 300, "deadline": 7200}},
 "parity": {"paths": ["services/detection-py"], "require": true, "timeout": 1800}}
```

Service modules run in `services/<svc>-py` with `PYTHONPATH=src:tests`; others from the repo root, copying the
module's directory (`workdir`, `copy`, `env`, `deselect` override). Booleans must be JSON booleans (C1).

## Determinism

No timings or timestamps in the report; temporary paths appear as `<tree>`, `<work>`, `<lock>`. Failure output tails
are kept with ANSI codes stripped. Progress goes to stderr. SIGTERM unwinds and removes the worktrees (exit 143).
`test_report_is_deterministic` compares two runs byte for byte.

## What it does not do (residual limits)

- It does not run the full service suite: run `remote_test.sh` (falcon item 6). Remote mutation is not offered:
  results the gate did not produce itself are never accepted.
- It cannot know which red-team repros a lane owes: the coordinator checks that `repros.json` lists every previous
  finding.
- A claim whose command checks source text (grep) rather than behaviour can still be "proven" by an on-target patch;
  the reviewer reads the claim's command.
- The neutral-change probe stops tests that hash or snapshot the target; a test written to recognise the probe
  itself is not stopped.
- `MAIN_URL` must be reachable (`git ls-remote`); offline the gate refuses (exit 2) rather than falling back to a local
  ref.
- Lane CI does not run the devtools tests, and ci.yml does not list `devtools/test_preflight.py`: open item (C6).

## Dogfood

`python3 devtools/preflight.py --lane preflight-self` judges this branch with `docs/rr/preflight-self/`: lane.json,
eight claims with on-target planted patches, nine repros (the builder's ports of rt-counterfeit's fg/fg2 probes to
the new interface, outside the repo and sha256-pinned), and no equivalents. The final run's numbers are in the
hand-back report for the final head, each with its command.
