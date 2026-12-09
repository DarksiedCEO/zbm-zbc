# Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and `integration-**`, on every pull request, and on
demand (`workflow_dispatch`). One workflow, one job per service, one `required` check at the end. Every command
below is the one the service's own README prescribes, run from the service directory; nothing was invented for CI.
Since fix wave 25 every suite runs inside `devtools/hygiene_check.py run` (section "Hygiene" below). The commands
were exercised locally before the workflow was written (wave 21: Python 3.12 and 3.13, cargo 1.95, go 1.24.7, Node
22.22; wave 25: every suite under the hygiene wrapper, see that wave's report) — the Docker live job and the macOS
entries are the ones that could not be run here (no daemon, no Mac). No CI run of this workflow exists yet.

## Branch protection on `main`

GitHub → repository **Settings → Branches → Add branch ruleset** (or a classic branch protection rule) for `main`:

1. **Require a pull request before merging.** Required approvals: at least 1.
2. **Require status checks to pass before merging.** Add exactly one required check: **`required`** (the job of
   that name in `ci.yml`). Do not list the individual jobs — `required` needs every one of them, so it is red if
   any of them failed or was cancelled, and green when each either passed or was legitimately skipped by the
   path filter. Tick **Require branches to be up to date before merging** so the check ran against the merge
   result, not a stale base.
3. **Require linear history** (no merge commits on `main`; squash or rebase merges only).
4. **Do not allow bypassing the above settings** — the "include administrators" / "no bypass" toggle. Admins
   go through the same PR and the same `required` check as everyone else. In a ruleset this is the Bypass list:
   leave it empty.
5. Block force pushes and deletions of `main` (on by default in a ruleset; tick them in a classic rule).

The `required` job runs `if: always()`, so it reports even when upstream jobs are skipped or failed; branch
protection sees a single check name regardless of which matrix entries ran. It needs `code-harness` and fails unless
that job SUCCEEDED (skipped does not count); the base checker fails any change that drops either line.

**The 2026 code harness needs these settings (harness-4, Dec 9 2026). PROPOSED for Andre; none is set or verified
from here.** A change edits `.github/workflows/ci.yml` and GitHub runs the change's copy on `pull_request`, so the
harness gate (devtools/modern_code_guard.py) can only refuse a change that removes or weakens it if the check it
reports through is required. The setting names below are as remembered from GitHub's UI and are UNVERIFIED (not read
from GitHub's docs or the repository's settings page in this round):

- Ruleset (or classic rule) on `main` and on `integration-**`: "Require status checks to pass" with the checks
  **`required`** AND **`harness-gate`** (`.github/workflows/harness-gate.yml`, below), and, if the UI offers it, the check's source pinned to the GitHub Actions app ("Select the source" /
  expected source: GitHub Actions) so a check of the same name from another app cannot satisfy it. UNVERIFIED.
- "Require branches to be up to date before merging" (the check ran on the merge result). UNVERIFIED.
- "Do not allow bypassing the above settings" / an empty Bypass list. UNVERIFIED.
- "Require review from Code Owners" with a CODEOWNERS entry for `/.github/workflows/`, `/devtools/modern_code_*`,
  `/devtools/release_dates*` and `/devtools/ci_annotate.py` owned by Andre's account. UNVERIFIED; needs his account.
- Settings → Actions → General → "Workflow permissions": read repository contents (the workflows already declare
  `permissions: contents: read`; a workflow a change adds would otherwise get the repository default). UNVERIFIED.

## How path filtering works

The `changes` job diffs the pull request base (or, on a push, the previous commit) against `HEAD` and classifies
every changed path with a short script inside the workflow (no third-party action). Rules, in order:

| Changed path | Runs |
|---|---|
| `README.md`, `.gitleaks.toml`, `.gitignore`, anything under `docs/`, `fixtures/`, `devtools/`, `.github/` | everything |
| `services/<name>-py/**` (any of the fifteen Python services) | all Python jobs (`python-tests`, `delivery-py`, `live-runs`, `delivery-docker-live`) |
| `services/ledger-rust/**` | `ledger-rust` **and** all Python jobs |
| `services/orchestrator-go/**` | `orchestrator-go` |
| `apps/dashboard-ts/**` | `dashboard-ts` |
| any other path | everything (fail safe) |

The Python services are treated as one cluster on purpose. Their tests read each other's sources, so a change in
one can break another: `finance-py/tests/test_protocol_contracts.py` and `legal-py/tests/contract_maps.py` import
`compliance-py`, `clipper-network-py`, `verification-py`, `creative-py` and `onboarding-py` `ports.py` /
`departments.py` by file path; `clipper-network-py/tests/test_cert_guardrail.py` compares against
`compliance-py/requirements.txt`; `clipper-network-py/tests/contract_vi_runner.py` imports `verification-py/src`
and `verification-py/tests/helpers.py` (fix wave 26b, W25-EB-R2); `onboarding-py/tests/test_unit_clients.py` reads
`detection-py/src/api.py`;
`creative-py/tests/test_fix_wave_5.py` reads `ledger-rust/src/bin/server.rs`; `onboarding-py`'s conftest builds
`ledger-rust` with cargo. Narrower per-service filters would have to enumerate those reads by hand and would go
silently green the first time one was missed.

The audit jobs (`audit-python`, `audit-rust`, `audit-node`) and `secret-scan` always run. With no reliable base
commit (first push of a branch, a force push, `workflow_dispatch`) every job runs.

## macOS (fix wave 21; runner moved in fix wave 25)

The founder's rule: the Mac checks run without him. Every job that ran only on Linux and has a Mac failure history
(or could have one) now also runs on **`macos-26`** — GitHub's Apple Silicon (arm64) runner, pinned by name like
`ubuntu-24.04`.

Why not `macos-14` any more (scout C3-2, HIGH): GitHub's runner-images README
(`https://raw.githubusercontent.com/actions/runner-images/main/README.md`, read 2026-10-01, sha256 `7691efc4…`)
marks "macOS 14 Arm64" (label `macos-14`) **deprecated** and carries the announcement "[macOS] The macOS 14 Sonoma
based runner images will begin deprecation on July 6th and will be fully unsupported by November 2nd for GitHub
Actions and Azure DevOps" (actions/runner-images#13518). From 2026-11-02 the twelve `macos-14` entries could get no
runner, and a brownout before that cancels them — `required` is red on a cancelled job. The same table lists
"macOS 26 Arm64" with the labels `macos-latest`, `macos-26` or `macos-26-xlarge` (GA, not deprecated) and "macOS 15
Arm64" (`macos-15`). `macos-26` was chosen: the newest GA arm64 image, the one `macos-latest` points to, so the
longest runway before the next forced move; it is pinned by name (not `macos-latest`) so a future image migration is
a deliberate change. Its image README (`images/macos/macos-26-arm64-Readme.md`, read the same day) lists Rust/Cargo
1.98.1, rustup 1.29.0 and Python 3.14.7 preinstalled; the jobs install their own Python (setup-python), Node 22
(setup-node) and Go (setup-go). Re-check the README's deprecation column when a wave touches CI.

| Job | macOS entries |
|---|---|
| `python-tests` | one per service (all fourteen) on Python 3.13, next to the 28 Linux entries (3.12 + 3.13) |
| `delivery-py` | one entry, Python 3.13, with the same Node 22 / Go / Rust / uv steps as on Linux |
| `ledger-rust` | `cargo test --locked` + clippy, same as Linux |
| `orchestrator-go` | `go vet` + `go test -race`, same as Linux |

They report as separate checks (e.g. `python-tests (creative-py, 3.13, macos-26)`, `ledger-rust (macos-26)`) and
all of them feed the one `required` check: a red Mac entry is a red `required`. One Python version on macOS keeps
the (roughly ten times more expensive) macOS minutes bounded; the 3.12/3.13 split is still covered on Linux.

GitHub's macOS runners have **no Docker daemon**, so `delivery-docker-live` stays Linux-only; delivery-py's
`tests/test_live_docker.py` skips on the macOS entry with its printed reason, exactly as it does in the Linux
`delivery-py` job, and must pass (no skip allowed) in `delivery-docker-live`. The `live-runs` and audit jobs are
unchanged (Linux only: they prove cross-process behaviour and dependency advisories, not OS behaviour).

What this does not prove: that the founder's own Mac (its macOS version, Python build, Homebrew toolchains, a
Docker Desktop VM) behaves like GitHub's `macos-26` image. The first CI run on this workflow is the first time
these suites run on macOS without a person; its results were not available when this was written.

## Jobs and what each one proves

Runner: `ubuntu-24.04` everywhere except the macOS entries above (what `ubuntu-latest` resolves to today; pinned by
name so a runner-image migration is a deliberate change). Preinstalled tools relied on, checked against the runner
image README (`https://raw.githubusercontent.com/actions/runner-images/main/images/ubuntu/Ubuntu2404-Readme.md`, read
2026-10-01 by fix wave 25, scout C3-11: "Image Version: 20260920.314.1", Docker Client and Server 28.0.4, Rustup
1.29.1, Cargo/Rust 1.98.1, GNU C++ 12.4/13.3/14.2 — the Go race detector needs cgo —, curl 8.5.0, Python 3.12.3).
Everything else is installed by a pinned step. **Rust is not pinned:** every Rust-using job runs `rustup toolchain
install stable`, which floats with the stable channel (scout C3-12; a new stable can add a clippy lint and turn
`ledger-rust` red without a code change — pin a version in `rust-toolchain.toml` if that becomes a problem).

| Job | Command(s) run (from the service directory) | Proves |
|---|---|---|
| `changes` | `git diff --name-only <base> <head>` + the classification script | which suites a change can affect |
| `python-tests (<svc>, 3.12/3.13, ubuntu-24.04)` and `(<svc>, 3.13, macos-26)` for detection-py, fulfillment-py, onboarding-py, creative-py, compliance-py, verification-py, clipper-network-py, finance-py, legal-py, security-py, sales-py, service-py, influencer-py, bizdev-py, seo-py, ooh-py | `python -m pip install -r requirements.txt` then `python devtools/hygiene_check.py run --suite python:<svc> --kind pytest --cwd services/<svc> -- python -m pytest -q -rfEs -p no:cacheprovider -o faulthandler_timeout=<N> --durations=10`, tee'd and annotated ("Reading a red job" below) | each department's suite (unit, scenario, attack, guardrail and live-launcher tests) on both interpreters. onboarding-py's entry installs Rust stable first because its conftest runs `cargo build --release --bin server` on ledger-rust and drives the real binary; without cargo those tests skip and the count is a lie. |
| `delivery-py (3.12/3.13, ubuntu-24.04)`, `delivery-py (3.13, macos-26)` | Node 22 (setup-node) + Go 1.27.3 (setup-go, pinned in the workflow to orchestrator-go's `go.mod` version) + Rust stable (`rustup toolchain install stable --profile minimal`) → `uv sync --frozen --python <v>` (uv 0.8.17, the version `uv.lock` was produced with) → `uvx ruff@0.15.11 check src tests devtools` → the same pytest command under the hygiene check (the `.venv` is the one allowlisted ignored path) | the fix-engine suite plus lint, including `tests/test_toolchains.py`, which runs the REAL `go`, `cargo` and `node` on the toy fixtures through the whole loop (fix wave 20 / R15: without the three toolchains those tests fail on a missing binary instead of skipping, so the job installs them first). `tests/test_live_docker.py` skips here with its printed reason — that is expected; the next job is where it must pass. |
| `ledger-rust (ubuntu-24.04 / macos-26)` | `rustup toolchain install stable --profile minimal --component clippy` → `cargo test --locked` (under the hygiene check; `target/` allowlisted) → `cargo clippy --locked --all-targets -- -D warnings` | the unit and integration tests (counts: docs/test-counts.md; the integration tests spawn the compiled server over a real TCP socket, on a port the server picks and reports back), clippy clean, and `Cargo.lock` matches `Cargo.toml` (`--locked` fails on drift). |
| `orchestrator-go` | `go vet ./...` → `go test -race -count=1 -v ./...` under the hygiene check (Go version from `go.mod`, 1.27.3; `GOTELEMETRY=off`) | the orchestrator's tests (three packages) with the race detector; no cached results; the binary tests start the real orchestrator on port 0 and read its port file. |
| `dashboard-ts` | Node 22 → `npm ci` → `npm run lint` (`tsc --noEmit`) → `npm run build` → `npm test` under the hygiene check → `npm run check:dynamic` (job env `NODE_DISABLE_COMPILE_CACHE=1`: npm otherwise leaves `node-compile-cache` in the suite's private TMPDIR, an R3 failure; `NEXT_TELEMETRY_DISABLED=1`) | lockfile-exact install, typecheck, production build, the tests (the live ones start the built server on a port it picks; any skip fails the job; money vectors shared with the other three languages), and the package's own check that `/` and `/healthz` are dynamic routes. |
| `live-run (<svc>, 3.12/3.13)` for compliance-py, verification-py, clipper-network-py, finance-py, legal-py, security-py, sales-py, service-py, influencer-py, bizdev-py, seo-py, ooh-py | `cargo build --locked --release --bin server` in ledger-rust, then `LEDGER_BIN=<that binary> LIVE_WORK_DIR=$RUNNER_TEMP/live-work python devtools/live_run.py` under the hygiene check (`--kind none`: no test count; temp files and processes must not outlive the run), then the work dir is listed and removed | each department's own live integration run: the real ledger-rust binary and the department's production entrypoint as separate processes over real HTTP with real tokens, every narrated behaviour asserted, a restart with the ledger-anchor check, and `GET /ledger/verify` valid on every ledger at the end. Exit 0 only when every check held (each script prints its own N/N). verification-py's run also starts compliance-py's production entrypoint, so both requirement files are installed. seo-py's run also starts finance-py's production entrypoint (its invoice verification leg, ADR 0017 W3-2), so finance-py's requirements are installed too, and it makes no outbound connection: it engages the web provider switch over the API before its first audit, so every fetch stops at the kill-switch guard before name resolution (the crawler is proven in its pytest suite against an in-process fixture). |
| `delivery-docker-live` | base digest = the job's `RECORDED_BASE_DIGEST` (= ADR 0011; the `DLV_SANDBOX_BASE_DIGEST` repository variable, if set, must equal it or the step fails; `docker buildx imagetools inspect python:3.12-slim` only reports, as a notice, when upstream has moved — fix wave 26b, R26-4) → `docker run registry:2` on 127.0.0.1:5000 → `docker build -f services/delivery-py/docker/sandbox.Dockerfile --build-arg BASE_DIGEST=… --build-arg NODE_VERSION=… --build-arg NODE_SHA256=… --build-arg GO_VERSION=… --build-arg GO_SHA256=… --build-arg RUSTUP_VERSION=… --build-arg RUSTUP_INIT_SHA256=… --build-arg RUST_TOOLCHAIN=… -t 127.0.0.1:5000/zbm/dlv-sandbox:ci .` (every pin from the job's env = ADR 0011; `devtools/test_ci_docker_args.py` checks both) → `docker push` → `uv sync --frozen` → `DLV_LIVE_SANDBOX_IMAGE=127.0.0.1:5000/zbm/dlv-sandbox@sha256:<digest> .venv/bin/python -m pytest tests/test_live_docker.py -q -rfEs -p no:cacheprovider -o faulthandler_timeout=900 --durations=10 --junitxml=…` (tee'd and annotated) → a script that fails if any of the three tests was skipped | the sandbox properties only a Docker daemon can prove (ADR 0011 R4/R6, spec C.2): uid 65532 inside, seccomp on, `/var/run/docker.sock` absent, read-only root with `/tmp` and the workspace writable, no route out and no `curl`/`wget` in the image, no `.git` in the copied workspace, the `zbm.dlv.run` label on container and volume, the deadline kills a running process, the volume is gone after destroy. A skip is a failure here, by construction. |
| `railway-images` | `docker build -f <Dockerfile> -t zbm-ci/<name>:ci .` for each of the seven Railway Dockerfiles (ledger-rust, detection-py, finance-py, legal-py, seo-py, orchestrator-go's `Dockerfile.orchestrator` and `Dockerfile.stripe-gateway`; never pushed) → the pulled digests of the tag-pinned build bases are printed → `python3 devtools/railway_smoke.py` (both steps tee'd and annotated) | each image builds from the repo root, and each container started the way Railway starts it (PORT set, the production bind value from `.railway/railway.ts`) answers `/health` 200, runs as uid 10001, stops on `docker stop` without a SIGKILL (the entrypoint forwards SIGTERM as PID 1), and refuses to start without its token with exit 1 and the service's own refusal naming it (not just any non-zero exit); seo-py starts as root (its entrypoint writes the `SEO_LOG_HASH_KEY` secret file, which it does only as root) and its secret file, environment and non-root refusal are checked; the ledger also on a root-owned volume with `RAILWAY_RUN_UID=0` (directory handed to 10001, lock on the volume). The ledger runs first: finance, legal and seo refuse to start without it. Runbook: `docs/deploy/railway.md`. Linux only, like `delivery-docker-live`. |
| `audit-python` | `pip-audit==2.10.1`: `pip-audit -r services/<svc>/requirements.txt --strict` for every `*-py/requirements.txt`; `pip-audit -r deploy/python/requirements.lock.txt --require-hashes --no-deps --disable-pip --strict` (what the Railway images install); for delivery-py, `uv export --frozen --no-hashes --no-emit-project` then `pip-audit -r … --no-deps --disable-pip --strict` on the registry packages | no known advisory against any pinned Python dependency (the two git-sourced deer-flow packages are excluded — see below). |
| `audit-rust` | `cargo install cargo-audit --locked --version 0.22.2` → `cargo audit` | no RustSec advisory against `Cargo.lock` (70 crates). |
| `audit-node` | `npm audit --audit-level=high` | no high or critical advisory against `package-lock.json`. |
| `secret-scan` | gitleaks 8.30.1 release binary (sha256 `551f6fc8…` verified before use) → `gitleaks git --no-banner --redact --exit-code 1 --config .gitleaks.toml .` over the full history | no secret in any commit. `.gitleaks.toml` allowlists exact strings only: four (two fake `AKIA…` shapes, one fake token, one fake cued password) that onboarding-py's redaction tests use as inputs, two fake Stripe test-key shapes used by finance-py's simulated Stripe, the retired test-only PII hash key still in sales-py's history (`tests/helpers.py`, replaced in 6072160), and the fake tax id still in bizdev-py's history (`tests/test_aegis_r1.py` in 22fe413, built from parts since); it exempts no file and no path. |
| `hygiene-static` | Python 3.13 (setup-python) + `pip install pytest==9.1.1` (the services' pin; the self-test drives a planted pytest suite through the plugin) → `python -B -m unittest devtools/test_hygiene_check.py` (and `devtools/test_ci_docker_args.py`, `devtools/test_deploy_config.py` — the Railway Dockerfiles, lock, entrypoint, IaC, CI job and `docs/deploy/railway.md` agree, including every environment variable the deployed code reads —, `devtools/test_ci_annotate.py`; `-B`: no `devtools/__pycache__/` left in a developer's checkout, F-11) → `python devtools/hygiene_check.py lint --strict-allowlist` → `python devtools/hygiene_check.py counts --check` | the checker's self-test (each rule fails on a planted violation in a throwaway repository, the clean probe passes), then the static hygiene rules over the whole tree (below), then one well-formed row per suite in `docs/test-counts.md` (a format check: the counts there are an informational snapshot, ADR 0054); then the 2026 code harness's self-tests (`devtools/test_modern_code_check.py` and `devtools/test_modern_code_supply.py`; the harness itself runs in `code-harness`, below); always runs. |
| `warroom` | Python 3.13 + the pinned requirements of service-py, sales-py, verification-py, clipper-network-py, onboarding-py, seo-py and ooh-py → `python -B -m unittest devtools/test_warroom.py` → `python devtools/warroom/run.py --all --seed 1 --out $RUNNER_TEMP/warroom` under the hygiene check (`--kind none`) | the war room launch gate (ADR 0018): every seeded public-facing department, driven through its own in-process harness in a sealed sandbox with its scenario library, seeded chaos variants and the replay library, holds every MUST invariant (a triaged known failure in `devtools/warroom/findings.md` excepted) and no case ERRORs; the engine's own self-test passes first. Runs when the Python cluster or a shared path changed. |
| `code-harness` | checkout (`persist-credentials: false`) + setup-python 3.13 → the base commit from the event payload (git only) → `git show <base>:devtools/{modern_code_*,release_dates,ci_annotate}.py` → `python -I -S <copy>/modern_code_check.py check --repo . --base <base> --strict-allowlist` with `MODERN_CODE_CI=1` → `release_dates.py verify` (network) | the 2026 code harness, judged by the BASE commit's checker, before and without any code of the change (section "2026 code harness"); never path-filtered; always runs. |
| `required` | reads the result of every job above | one green check for branch protection; red if any job failed or was cancelled; a job skipped by the path filter is fine, except `code-harness`, which must have succeeded. |

## Pins

- Actions, by commit SHA (tag in the trailing comment; resolved with `git ls-remote --tags` on 2026-09-27):
  `actions/checkout` v5.1.0, `actions/setup-python` v6.3.0, `actions/setup-node` v5.0.0, `actions/setup-go`
  v6.5.0, `astral-sh/setup-uv` v7.6.0, `Swatinem/rust-cache` v2.9.2. No other third-party action is used: Rust
  comes from the runner's `rustup`, gitleaks and cargo-audit are installed by version, path filtering is a script.
- Tools by version: uv 0.8.17, ruff 0.15.11, pip-audit 2.10.1, cargo-audit 0.22.2, gitleaks 8.30.1 (checksum
  verified), pytest 9.1.1 (hygiene-static). Language runtimes: Python 3.12 and 3.13 (both, because a 3.13-only
  breakage has been missed before), Go from `go.mod`, Node 22 — and Rust **stable, floating** (not pinned; see above).
  Not pinned either: `registry:2` and `python:3.12-slim` in `delivery-docker-live` (below).
- Concurrency: one run per ref; a newer push to a pull request cancels the older run. Pushes to `main` and
  `integration-*` are never cancelled.
- `permissions: contents: read` for the whole workflow.

## Deliberately NOT in CI yet

- **The Revenue Recovery three-process live run** (ledger-rust + detection-py + orchestrator-go, the run that
  produced `ledger_verify: valid: true` in the root README's review table). No script for it exists in the
  repository — it was driven by hand — so it is not wired. Writing one is the next step; do not add a job that
  claims it until the script exists and exits non-zero on a mismatch like the eleven department `live_run.py`s do.
- **creative-py's `devtools/live_smoke.py`** and **onboarding-py's live server** as separate live-run jobs. The
  smoke script needs an already-running creative-py and ledger and does not start them itself; onboarding-py's
  live ledger-rust tests run inside its pytest suite (and therefore in `python-tests`), so nothing is lost.
- **The deer-flow harness packages in the Python audit.** `deerflow-harness` and `deerflow-extension-api` are
  git-sourced at commit `345f08be` in `uv.lock`; pip-audit has no registry version to look up for them and refuses
  URL requirements, so they are filtered out of the export before the audit. Their transitive dependencies (187
  registry packages) are audited.
- **A pinned base digest for the sandbox image.** `docker/sandbox.Dockerfile` requires `python:3.12-slim`'s digest
  as a build argument. ADR 0011's "Pinned hashes" records one (2026-10-02, fix wave 26a W26-3; also
  `RECORDED_BASE_DIGEST` in the job), but the build uses the `DLV_SANDBOX_BASE_DIGEST` repository variable, which
  only the repository owner can set. Until it is set, `delivery-docker-live` resolves the current digest at run
  time and emits a workflow warning saying whether it equals the recorded one — an unpinned float, stated plainly.
  Likewise `registry:2` (the throwaway local registry) is pulled by tag, and the sandbox image's Go tarball and
  rustup installer are downloaded without a checksum (docs/findings/OPEN.md W26-3b); the Node tarball is checked
  against its pinned sha256 (`NODE_SHA256`, a required build argument — CI #2's docker-live build failed because
  it was not passed; `devtools/test_ci_docker_args.py` in `hygiene-static` now fails any `docker build` in this
  workflow that omits a build argument its Dockerfile declares without a default).
- **cargo fmt.** The ledger crate is not rustfmt-clean today and the README does not require it; adding
  `cargo fmt --check` is a formatting change first, then a CI change.
- **Building or publishing container images** for the services (`docker/Dockerfile`), deployments, and any job
  that needs a secret. Nothing in this workflow uses a secret.
- **Coverage thresholds, benchmarks, mutation testing.**
- **delivery-py's `devtools/audit_gate.py` and `licence_gate.py`** as gates (the licence gate's allowlist and
  the advisory gate's `pip-audit` dependency need their own decision about what a failure means in CI).

## Hygiene (fix wave 25, founder ruling R-HYGIENE)

`devtools/hygiene_check.py` (standard library only). `run` wraps one suite: the suite gets a private TMPDIR
(`$RUNNER_TEMP/hyg-…/tmp`, outside `/tmp`), starts as its own session leader with an inherited environment marker,
and on Linux the wrapper is its child subreaper. The job fails when, for that run:

| Rule | Fails when |
|---|---|
| R1 tracked | `git status --porcelain` differs after the run from before it |
| R2 ignored | a new git-ignored path appears (`git status --porcelain --ignored`), except paths given with `--allow-ignored` (delivery-py's `.venv`, ledger-rust's `target/`) |
| R3 tmp | the private TMPDIR is not empty at the end, or a new entry appeared directly in `/tmp` |
| R4 procs | a process of the suite is still alive after its command exited (it is then listed and killed by PID) |
| R5 skips | a test was skipped (Python), skipped (Go `--- SKIP`), ignored (cargo) or skipped (node) for a reason not on the suite's `expected_skips` list in `devtools/hygiene_allowlist.json` — scout C3-5: before, `-rs` only printed skips |
| R6 tests | (ADR 0054) the suite collected no test, or executed none (every test skipped); or — pytest, cargo and go suites, `--base "$BASE_SHA"` — a test of the suite's FULL listing on the base commit is missing from HEAD's full listing and no line the branch adds to `docs/test-removals/*.md` lists it with a reason (`R6-identity`), or a test of HEAD's full listing has no outcome in the run (`R6-coverage`: the run was narrowed or stopped early; additions need no edit; format and rules in `docs/test-removals/README.md`); a platform-only test (below) runs where it should not or is missing where it should run. The dashboard (`node --test` cannot list tests without running them) still compares its count with its row in `docs/test-counts.md` |

`lint` (job `hygiene-static`): L1 a test asserting an upper bound on a wall-clock delta against a literal — or
against a name bound only to a literal (`PROMPT = 1.0`, `const PROMPT: Duration = Duration::from_secs(1)`, `const
bound = 2 * time.Second`) — (lower bounds are not flagged: load can only lengthen elapsed time); L2 a test binding or
targeting a hard-coded port; L3 a hand-written test count in README / docs/ci.md / an ADR / a service README /
ci.yml comments, also when it is wrapped across two lines (a count tied to a resolvable commit in the same paragraph
is history and allowed); L4 the shared files (`graceful_close.py` and its pin, the two shared graceful-close test
files, `tests/_procinfo.py`, `tests/test_procinfo.py`, `tests/test_shared_ports.py`) differing between services.
Exceptions need an entry with a reason in `devtools/hygiene_allowlist.json`; `--strict-allowlist` also fails an
entry that matches nothing. `docs/test-counts.md` counts every test of a suite; a test that exists on some OSes
only is NAMED in the allowlist's `platform_only_tests` (test name, `only_on`, reason) and in the generated file's
last column (`counts --check` fails if the two differ). On another OS, R6 expects exactly those tests absent — by
name — and the count lower by that many, and prints that in its summary line; a listed test that runs where it
should not, or is missing where it should run, fails the job. Today: ledger-rust's
`f5_real_sigxfsz_kill_mid_write_leaves_a_torn_tail_that_recovers` (`#[cfg(target_os = "linux")]`), so macOS expects
one test fewer. (Fix wave 26a, W26-5: this replaced `count_os_delta`, an anonymous per-OS number applied without a
word in the output — CI #2's macOS ledger-rust job counted one fewer and R6 rightly passed, but nothing said why,
and a lost test would have been hidden had the platform gate been removed at the same time.)

Test identity (ADR 0054; it replaced the per-suite count, which made every branch that added a test edit the same
row of `docs/test-counts.md`, so any two such branches conflicted). Each pytest, cargo and go job first resolves its
base commit (`hygiene_check.py base`: a pull request's merge commit's first parent, i.e. the base tip it was merged
onto; a push to main's `github.event.before`, fetched at depth 1 if the clone lacks it; any other event
merge-base(HEAD, origin/main); checkouts use `fetch-depth: 2`). The suite is listed in full on both sides with a fixed
command that takes none of the run's selection (ADR 0054 "Full listings"); pytest listings load no plugin from the
job (autoload off, `PYTEST_PLUGINS` / `PYTEST_ADDOPTS` cleared, `PYTHONPATH` the listing's own directory; only the
allowlist's `listing_plugins`; `-s`, no user site, no `PYTHONUSERBASE` / `PYTHONSTARTUP` / `PYTHONHOME`; every `.pth`
on its site-packages paths allowlisted in `pth_files` by name and sha256, with the modules it imports
pinned; no `sitecustomize` / `usercustomize` on its path but the stdlib's own), every listing has a timeout, and
the base is extracted into a fresh directory, verified by hash before and after its listing, and listed before any
HEAD code runs. Dependency changes are a trust boundary of this check (ADR 0054). In every job a suite's base
listing comes before any HEAD code (lint rule L5): the cold-ledger-shutdown suite runs in its own job,
`ledger-cold-shutdown`, and delivery-py's lint and orchestrator-go's `go vet` follow their test steps. Every
Python invocation before a hygiene run is isolated (`python -I -m pip`, `python3 -I devtools/hygiene_check.py
base`), and the base step fails closed when the branch adds or changes a `rust-toolchain*` / `.cargo/config*` file
(allowlist `toolchain_files`). L5 reads ci.yml strictly and fails closed on any non-canonical form (ADR 0054 round 10). The run then extracts that commit with `git archive` into its work directory, lists the same suite
there with its own runner (pytest `--collect-only` through the plugin, `cargo test --locked -- --list`, `go test -list
.`) before the R1-R4 window opens, and compares: a test on the base and not in the run fails unless the branch's own
`docs/test-removals/<branch-slug>.md` lists it. A pytest function keeping at least as many parametrized cases may
change their ids (some ids are not reproducible). Anything that prevents listing the base fails the job (fail
closed), and in GitHub Actions a pytest, cargo or go run without `--base` fails. `docs/test-counts.md` is now a
generated, informational snapshot (`--counts write` rewrites a row; nobody has to); `counts --check` checks its
shape only.

What the static rules cannot see (fix wave 26b, H9-R3m / F-9 — stated, not fixed): L1 in Python follows clock readings through this module's imports (`import time as tm`, `from time import monotonic as now`), names, and helpers that `return` a clock delta; it does not follow a delta stored in an attribute or a container, passed to another function, or a bound held in a local name computed from a constant (`bound = TIMEOUT + 2`). L1 for Rust, Go and TypeScript is line patterns over `elapsed`, `time.Since`, `open` and `Date.now()` only — a delta in another name is not seen. L2 finds a port literal, or a name bound to one, at a bind/connect, in a PORT-named place or a literal address; a port computed at run time or passed as an argument is not seen. L3 reads English count phrases (`N tests`, `N passed`, `N unit`, `N integration`, `N/M passed`) and lets a resolvable commit id pin the counts of its own sentence only.

What the dynamic rules cannot see: a file a suite writes OUTSIDE the checkout, its TMPDIR and `/tmp` (e.g. `~/.cache`,
`~/.config/go/telemetry` — the Go job sets `GOTELEMETRY=off`); on macOS (no subreaper there) a process that left
the suite's process group AND either scrubbed its environment or is an Apple platform binary (`/bin/sleep`, `/bin/sh`,
whose environment macOS withholds) — the marker is read from every other process of the user through sysctl
`KERN_PROCARGS2` since fix wave 26b (R26-1; before, ANY orphan that left the group escaped on macOS, delivery-py's
`start_new_session=True` children included). On a shared machine another process can create `/tmp` entries
during a run; R3 prints the names (a CI runner is the job's alone, except for the OS itself). One OS entry is not
counted (Nov 19 2026, after CI run 44622855476 failed `live-run (security-py, 3.13)` on
`systemd-private-…-systemd-timedated.service-JgwdsW`, made when the Ubuntu runner started systemd-timedated
mid-run): systemd's `PrivateTmp=` directory, and only when all of these hold: Linux, the checker is not root, the
name is exactly `systemd-private-<32 hex>-<unit>.service-<6 letters/digits>`, and the entry (not followed) is a
directory owned by root with mode 0700. The run prints `R3 not counted: …` for it. What this cannot see: a suite
that escalates to root (on a GitHub runner, `sudo` needs no password) can make such a directory itself; no suite
here calls `sudo`. A look-alike made by the suite's own user still fails (`devtools/test_hygiene_check.py`,
`SystemdPrivateTmp` and `test_r3_a_planted_systemd_private_tmp_lookalike_still_fails`).

The `live-runs` job runs each department's `devtools/live_run.py` under the same wrapper (`--kind none`). Those
scripts `mkdtemp` a work directory (ledger and service logs: the run's evidence). Since fix wave 26b (scout C6-2) a
script removes it when the run ends, passed or failed, unless `LIVE_WORK_DIR=<dir>` names a directory to keep it in:
then the run's directory is made inside `<dir>`, kept, and its path printed at the end ("work dir kept
(LIVE_WORK_DIR): …"). Every `live_run.py` reads `LIVE_WORK_DIR`; finance-py's old name `FIN_LIVE_WORKDIR` (C5-7)
is still honoured with a deprecation notice on stderr, and ignored (with a notice) when `LIVE_WORK_DIR` is set too.
The job keeps the directory in `LIVE_WORK_DIR=$RUNNER_TEMP/live-work`, outside the wrapper's private TMPDIR and
outside `/tmp`, and a following step (`if: always()`) lists what it holds into the log and removes it (fix wave 25,
E-C). R3 is not relaxed: anything else the run leaves in its TMPDIR or `/tmp` still fails the job; a local run
without the variable leaves nothing.

## 2026 code harness (Lane G, Dec 8 2026)

`devtools/modern_code_check.py` (standard library only; Python read with `ast`, Go and `go.mod` line by line, TOML
with `tomllib`) blocks outdated or unsafe-by-modern-standards code. Rules, each with its reason in the file's `RULES`
table: M1 naive-UTC `utcnow()`/`utcfromtimestamp()`, M2 `asyncio.get_event_loop()` outside a coroutine, M3 modules
removed in Python 3.12/3.13 or setuptools 82 (`distutils`, `imp`, PEP 594's, `pkg_resources`), M4 `random` feeding a
token/id/secret-named value, M5 MD5/SHA-1 without `usedforsecurity=False`, M6 `yaml.load` without a safe loader, M7
TLS verification off, M8 a network call without an explicit timeout, M9 shell execution, M10 `eval`/`exec`, M11
unpickling, M12 `tempfile.mktemp`, M20 `go.mod` below 1.22, M21 `io/ioutil`, M22 `math/rand` for a
security-named value, M30 a Rust edition below 2021 (2021 is info), M40 a Python dependency not pinned with `==` (or
a 40-hex git commit), M41 a pinned release older than `release_date_floor` (2020-01-01) where `uv.lock` records the
date. M13 legacy `typing` aliases and M14 float money are warnings: printed for changed lines, never failing.

`check --base <rev>` fails a finding on any line changed since the base (untracked files included) unless an
allowlist entry with `approved_by` covers it, and any finding the allowlist (`devtools/modern_code_allowlist.json`)
does not cover; `--strict-allowlist` also fails an entry that covers more than exists and an entry grown since the
base without `approved_by`. `report` prints the debt with counts per rule and per service; `report
--write-allowlist` regenerates the file, keeping reasons and approvals. No rule repeats L1-L5. What it cannot see is
listed in the module docstring (receivers whose type is not resolvable, values that reach a security name through
more than one step, name heuristics for M4/M22/M14). Moving or re-indenting debt is not new; editing or copying it is. A
changed file that cannot be parsed or decoded (M0) always fails; a call whose `**` argument is not a dict literal
fails M8 closed; a computed `getattr` name on `datetime.datetime`, `hashlib`, `pickle`, `tempfile`, `yaml`, `os` or
`subprocess` fails under that module's rule. The acceptance bar's banned constructs (eval, exec, pickle.loads,
shell=True) had no automated check before: they are M9-M11, and an allowlist entry with `approved_by` is the
"signed allowlist" the bar names (see "Trust boundary" below for what binds it). Known-vulnerability lookups stay in `audit-python`, `audit-rust` and `audit-node`.

### Supply-chain rules (Lane G round Dec 9 2026, `devtools/modern_code_supply.py`)

M41's release floor reaches every lock the repo ships from: `deploy/python/requirements.lock.txt` (the detection-py
image) and every other requirements*.txt, `Cargo.lock` (crates.io packages), `package-lock.json` (npm registry
packages) and the `go`/`toolchain` lines of `go.mod`. Release dates come from `uv.lock` (upload-time, in the tree) or
from `devtools/release_dates.json`, a snapshot only `devtools/release_dates.py generate` writes, in the manual
`release-dates` workflow (network, read-only token; a human commits its output from the job summary). A pin with no
date is M41-date-unknown (`report` keeps one info line per file). Harness-4 (AEGIS rr-supply-chain-a1805e2):

- A pin ADDED or CHANGED since the base (by file, name and version against the base version of its file, so a
  `Cargo.lock` version bump counts although its name line did not change) with no date FAILS in every mode: on a
  developer box, in Lane CI (local mode) and in CI. `requests==2.22.0` (2019) added to a requirements file is exit 1.
  Not allowlistable. Lock kinds: requirements*.txt, pyproject.toml, uv.lock, Cargo.lock, package-lock.json, go.mod.
- Pre-existing undated pins (159 on Dec 9 2026: the snapshot is empty) are warnings, printed for changed files, so an
  honest change is not red. In CI mode (`--ci` / `MODERN_CODE_CI=1`) they are a RATCHET: the number of undated pins in
  the tree may not exceed the base tree's (a snapshot date removed or a uv.lock date dropped fails). This holds until
  the Q-G7 snapshot is generated and committed (release-dates workflow, Andre); then the count is 0 and stays 0.
- A date ADDED to the snapshot by the change is unverified offline; CI re-fetches it (`release_dates.py verify`, the
  BASE copy). Lane CI pins the snapshot (a lane cannot edit it). A `uv.lock` upload-time is the change's own data
  and is not re-verified anywhere yet (residual, stated).
Docker image dates are not checked (a registry manifest lookup; not implemented); M42 requires every Dockerfile `FROM`
to carry `@sha256:<digest>` (`@sha256:${ARG}` is accepted: the build passes the digest; an image that is wholly a
build arg without a default is not). Warnings (not failures until the founder rules): M43 a Rust toolchain by channel
(`rustup ... stable`, `dtolnay/rust-toolchain@stable`), M44 a CI container run or pulled by tag (`registry:2`; an
image the same workflow builds is exempt), M45 `pip install -r` without `--require-hashes` on a file without `--hash`
lines, M46 a Go version in CI or a Dockerfile below the highest non-fixture `go.mod` line (`GO_VERSION 1.23.1` vs
`go 1.27.3`). Warnings print in `check` only on changed lines; `report` lists them all.

### Trust boundary (`devtools/modern_code_guard.py`)

AEGIS (rr-supply-chain-8bff96a) showed a change could approve itself: `approved_by` was any non-empty string, a
change could set `release_date_floor` to null, and CI ran the change's own copy of the checker. Now:

- `check --strict-allowlist` compares the allowlist with `git show <base>:devtools/modern_code_allowlist.json`. Any
  widening fails unless approved by an approver the BASE's `devtools/modern_code_approvers.json` names: a new entry or
  a larger count, an entry whose rule, path or line text changed (a new key), an `approved_by` added or changed, and
  the floor removed or lowered (needs `release_date_floor_approved_by`). `approved_by` is `"<approver id>: <where the
  approval was given>"`. An approval that does not count is stripped before the ratchet, so it covers nothing.
- Approvers added since the base fail strict mode. An approver is therefore added only by a commit a human lands on
  the protected branch over that red check; a change can never approve itself. With no approvers file at the base,
  approvals are free text off CI (the earlier behaviour, kept for existing checkouts) and count for nothing in CI.
- `devtools/release_dates.json`: a date changed or removed since the base fails; added dates are re-fetched by the
  `release_dates.py verify --base <sha>` step.
- CI runs `devtools/modern_code_check.py` and its companions **from the base commit** (`git show
  <base>:devtools/<file>` into `$RUNNER_TEMP/harness-base`), so a change to the checker is judged by the checker it
  replaces. When the base has no harness (first merge) the job warns `harness BOOTSTRAP` and runs the change's own
  copy: that merge needs a human review of `devtools/` and of the `code-harness` job. The checker loads its companions
  by path from its own directory (never `sys.path`) and exits 2 when one is missing.

Harness-4 (AEGIS rr-supply-chain-a1805e2, three HIGH and two REVIEW findings):

- **The base never comes from the change's code.** The `code-harness` job resolves it in the workflow from the event
  payload: `github.event.pull_request.base.sha` for a pull request; `github.event.before` for a push (a new branch:
  the merge base with the default branch's tip, fetched by name); for `workflow_dispatch` the merge base with the
  default branch (its first parent when dispatched on the default branch itself). It is fetched by git if missing and
  must be a PROPER ancestor of the checked-out commit (not HEAD itself); anything else, an unknown event included,
  fails closed (exit 2). `devtools/hygiene_check.py` is not on this path (its `base` still serves the test-identity
  steps of the other jobs, ADR 0054). Before: a change that edited `hygiene_check.py base` to print HEAD made the
  checker diff the change against itself (0 changed files, exit 0).
- **No code of the change runs before or in the harness job.** `code-harness` is its own job: checkout, setup-python,
  then git and the base copies only, run with `python -I -S` (no site-packages and no `.pth`, which `-I` alone still
  runs). The self-tests (`test_modern_code_*.py`, the change's code) stay in `hygiene-static`. `ci_annotate.py` is the
  base's copy too.
- **Trust files are regular files at fixed paths.** The allowlist, the approvers file and the snapshot are read at
  HEAD only after `lstat` of every path component (a symlink anywhere, a directory or a device: exit 2), and at the base
  only when `git ls-tree` says mode 100644/100755. The base allowlist is always `<base>:devtools/modern_code_allowlist.json`
  (also with `--allowlist <file>` outside the repo, Lane CI), never where a HEAD path resolves. Before: a symlinked
  allowlist made the comparison look for the TARGET at the base, find nothing and skip the floor check (exit 0).
- **A change cannot remove or weaken its own gate.** `check --strict-allowlist` (the BASE copy) compares
  `.github/workflows/ci.yml` with the base's once the base carries the pinned block between
  `# >>> code-harness gate` and `# <<< code-harness gate`: the block must be byte-identical and be the `code-harness`
  job under `jobs:`; the top-level `on:`, `env:`, `defaults:` and `permissions:` blocks must equal the base's (a
  workflow `env:` such as `GIT_CONFIG_*` reaches the job); `required` must exist once, be `if: always()`, need
  `code-harness`, fail unless it succeeded, and carry no `continue-on-error`; no other workflow file may define a job
  keyed or named `required` or `code-harness`; `ci.yml` may not be a symlink; no duplicate top-level key. A change to
  the gate therefore lands only by a human merging over that red check, like an approver. This holds only while
  branch protection requires `required` (Branch protection, above: PROPOSED, UNVERIFIED).

- **The run that judges a change is not the change's.** On `pull_request` GitHub runs the change's own ci.yml, so a
  change that deletes or edits `code-harness` (an `|| true`, an `exit 0`) also deletes or edits the run that would
  refuse it, and the in-workflow comparison above never fires. `.github/workflows/harness-gate.yml` is the same
  harness on `pull_request_target`, which GitHub runs from the BASE branch's copy of the file: it checks out
  `refs/pull/<n>/merge` as data (`persist-credentials: false`, token `contents: read`, no secrets), refuses a merge
  ref that is not the merge of the event's head (stale) and has no bootstrap. Its base checker fails any change to
  ci.yml's gate or to `harness-gate.yml` itself, and any other workflow that defines a job named `required`,
  `code-harness` or `harness-gate` (a spoofed check name). It reports the check `harness-gate`, which branch protection
  must require (PROPOSED, UNVERIFIED). The workflow exists only once this round lands on the base branch.

What this does not do, stated plainly: it binds approvals to a short list a change cannot extend, not to a person.
Anyone can type `andre: ...`. Until branch protection requires `harness-gate` (and `required`), nothing stops a merge
over a red or missing check: those settings are Andre's (Branch protection, above). Whether GitHub blocks a merge
when two check runs share the required name and one is green is not verified here; the guard makes the real one red
in that case. PROPOSED, not built (each needs the founder's key or a repository setting):

1. CODEOWNERS + branch protection "Require review from Code Owners": `/devtools/modern_code_*`, `/devtools/release_dates*`
   and `/.github/workflows/` owned by the founder's account, so the strings above only land with his review.
2. Signed approvals: approvers carry an SSH public key in a committed `devtools/allowed_signers` (format of
   `ssh-keygen -Y verify`); an approval is a signed tag on the approving commit, made with
   `git -c gpg.format=ssh -c user.signingkey=~/.ssh/id_ed25519.pub tag -s harness-approve-<sha> <sha> -m "<entry>"`,
   and CI checks it with `git -c gpg.ssh.allowedSignersFile=<base>:devtools/allowed_signers tag -v
   harness-approve-<sha>` (equivalently `ssh-keygen -Y verify -f allowed_signers -I <id> -n git -s <sig> < <msg>`),
   reading `allowed_signers` from the base like the approvers file.
3. (Built in harness-4: `.github/workflows/harness-gate.yml`; it still needs the required-check setting.)

## Known behaviours worth knowing before you debug a red run

- delivery-py's venv: the READMEs and CI both run `uv sync --frozen` (the `dev` dependency group, which holds
  `pytest`, included); `--no-dev` would leave no `pytest` in the venv. (Fix wave 26b, W25-EB-R1: this bullet used to
  say the READMEs had `--no-dev`.)
- delivery-py's `tests/test_live_launcher.py` spawns the service with the interpreter running the suite
  (`sys.executable`, since fix wave 22), so the venv may live anywhere. Its live log goes to
  `$TMPDIR/dlv-live-runs` (fix wave 24; `DLV_LIVE_LOG_DIR` moves it) — never into the source tree; no test rewrites
  a tracked file, and `tests/test_live_tracked_files.py` fails if the live tests change `git status --porcelain`.
  (Fix wave 26b, W25-EB-R1: this bullet used to say it needed `services/delivery-py/.venv` and logged under
  `docs/evidence/dept28/_runs/`.)
- Ports. ledger-rust's integration tests and (since fix wave 25) orchestrator-go's binary tests start the server
  on port 0 and read the bound port back from `LEDGER_PORT_FILE` / `ORCHESTRATOR_PORT_FILE`; the dashboard's live
  tests start `next start -p 0` and use the port the child printed; none picks a port. The Python live tests of
  creative-py, detection-py, fulfillment-py and onboarding-py pick with the shared helper in `tests/_procinfo.py`
  since fix wave 26b (C5-6): one knob, `ZBM_TEST_PORT_RANGE` ("lo-hi"; each suite's older knob —
  `CREATIVE_TEST_PORTS`, `DETECTION_LIVE_TEST_PORTS`, `FULFILLMENT_TEST_PORT_RANGE`, `ONBOARDING_TEST_PORT_RANGE` —
  is read when it is unset), and a child's port is trusted only once that child holds it: its own announced bind
  ("Uvicorn running on …", creative/detection/fulfillment launchers) or the owner check of
  `_procinfo.start_owned` (onboarding-py's launchers, creative-py's lossy-proxy stack), with a retry on another
  port when the child lost the race. A range hands each port out once, then any port of it that is free again.
  delivery-py's live tests still use their own picker (`DLV_TEST_PORT_RANGE`) and are not moved yet
  (docs/findings/OPEN.md).
- onboarding-py's suite is the slow one (~6 minutes plus a cold ledger-rust release build); the
  `test_procinfo.py` copies in creative-py, fulfillment-py and onboarding-py skip one IPv6 case on hosts without
  an IPv6 loopback and say so (an expected skip in `devtools/hygiene_allowlist.json`).
- `-rfEs` is passed everywhere (fix wave 26c; was `-rs`, which also suppressed pytest's `FAILED`/`ERROR` summary
  lines): any skip prints its reason in the log, an unexpected skip fails the job (R5), and a skip in
  `delivery-docker-live` fails that job.

## Reading a red job: annotations (fix wave 26c)

The job logs of this repository's runs cannot be read from the team's environment (the log blob storage answers
403), and a failed step's only annotation used to be "Process completed with exit code 1". Check-run annotations
CAN be read, so every test-running step now writes its own:

```bash
set +e
<the suite's command> 2>&1 | tee "$RUNNER_TEMP/<name>.log"
code=${PIPESTATUS[0]}
python3 devtools/ci_annotate.py --log "$RUNNER_TEMP/<name>.log" --code "$code" --suite "<suite>"
exit "$code"
```

with `shell: bash` on the step. The console still streams every line (tee writes as it reads; the suite's stdout was
already a pipe, not a terminal, so nothing in the suite behaves differently), the step exits with the suite's own
exit code, and `ci_annotate.py` itself always exits 0. The log file lives in `$RUNNER_TEMP`
(`/home/runner/work/_temp` on Linux, `/Users/runner/work/_temp` on macOS): outside the checkout (no R1/R2 change),
outside `/tmp` (R3 watches new direct entries of `/tmp` only) and outside the wrapper's private TMPDIR
(`$RUNNER_TEMP/hyg-…/tmp`, removed by the wrapper). No allowlist was widened for it. Wrapped: `python-tests`,
`delivery-py`, `ledger-rust`, `orchestrator-go`, `dashboard-ts`, `live-runs`, `delivery-docker-live`, the war room's
self-tests and gate, and `hygiene-static`'s self-tests and lint; `devtools/test_ci_annotate.py` fails if a test step
of `ci.yml` is not wrapped this way.

What a red step's annotations hold (title = the suite, e.g. `python:creative-py`):

- one error per failing test it recognises, the test's id first, then the first reason lines: pytest
  `FAILED <nodeid> - <reason>` / `ERROR <nodeid>` with that test's `E` lines and `file.py:N: Error` line; cargo
  `test <name> ... FAILED` with the panic message; Go `--- FAIL:` with the `x_test.go:N:` lines; node `not ok` with
  its `error:`; unittest `FAIL:`/`ERROR:` with the exception line; `HYGIENE <rule> …` violations; a live run's
  `CHECK FAIL:` / `MISMATCH:`; the war room's new MUST failures and errors;
- a faulthandler dump: the pytest steps pass `-o faulthandler_timeout=<N>`, so a test still running after N seconds
  writes every thread's stack into the log WITHOUT being stopped; the annotation names the running test's entry
  frame and the first frames of each thread. N is above the longest subprocess timeout any test of that suite
  allows: 600 s by default, clipper-network-py 900 (a 600 s contract run), onboarding-py 1500 (its conftest's
  1200 s `cargo build`), delivery-py 2100 (`tests/test_live_tracked_files.py`'s 1800 s nested run), the Docker live
  tests 900. `--durations=10` prints the slowest tests, and a green step's notice quotes the slowest one, so these
  numbers can be checked against measured times;
- last, the summary: exit code, pytest's count line, `test result: FAILED`, the hygiene wrapper's
  `hygiene_check: suite … exited N; …` line. When no failure was recognised (a crash, a kill, an unknown format) it
  carries the last lines of the log instead.

GitHub keeps 10 error and 10 warning annotations per step and 50 per job, so a step gets at most 10 errors (the
summary always the last of them), then up to 10 warnings for further failures; any failure beyond that is named in
the summary. Each quoted line is cut at 500 characters. A green step gets one notice (count line, slowest test,
hygiene line) and no error. The log is untrusted: quoted lines are redacted (Bearer/Basic/authorization values,
`key=value` secrets, URL credentials, known token shapes, long high-entropy strings — 32+ hex digits included),
control characters are dropped, a leading `::` or `##[` is neutralised, and messages and titles are escaped as
GitHub requires, so a log line cannot start a workflow command of its own. Lines that already are workflow commands
(the live runs print their own `::error` for a failed check) are not repeated.

To read them for a run (`gh` authenticated for the repository):

```bash
# the run (or take the id from the run's URL)
gh run list --repo DarksiedCEO/zbm-zbc --workflow ci.yml --branch <branch> --limit 5
# its jobs that did not succeed; a job id is also its check-run id
gh api "repos/DarksiedCEO/zbm-zbc/actions/runs/<run_id>/jobs?per_page=100" --paginate \
  --jq '.jobs[] | select(.conclusion != "success" and .conclusion != "skipped") | "\(.id) \(.conclusion) \(.name)"'
# a job's annotations
gh api "repos/DarksiedCEO/zbm-zbc/check-runs/<job_id>/annotations?per_page=100" \
  --jq '.[] | "\(.annotation_level) | \(.title) | \(.message)"'
```

The API reports an `::error` as level `failure`. Which step failed, and when, is in
`gh api repos/DarksiedCEO/zbm-zbc/actions/jobs/<job_id> --jq '.steps[] | "\(.number) \(.name) \(.conclusion) \(.started_at) \(.completed_at)"'`.

Limits: a step stopped by the job's `timeout-minutes` (or cancelled) never reaches the `ci_annotate.py` line, so it
gets no annotation — the faulthandler dump is in the log, which cannot be read from here; keep `timeout-minutes` well
above the faulthandler limits (it is). A workflow command a test prints to the console is acted on by the runner as
before; the converter only guarantees that it adds none of its own.

