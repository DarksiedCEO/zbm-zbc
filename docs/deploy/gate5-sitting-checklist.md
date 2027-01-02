# Gate 5 sitting — HOLD; approval checklist

Preparation source and images remain separately pinned. This checklist is not
permission to write, spend, merge or admit clients. Estimates exclude CI queues
and unexpected failures; stop on a failed gate, with no automatic retry.

1. **Read-only baseline / rollback (10–15 min).** Confirm exact project,
   environment and existing service/volume IDs, creation after 2025-10-16,
   no staged changes, current rollback artifacts and preservation restore.
   Record the source bytes, source files and free space of today; admission stays
   closed if a store has reached 50% of a limit. No growth: there is no client yet.
2. **Decisions (10–15 min).** Approve exact reviewed commit/CI, digest manifest,
   new-role/volume monthly cost, CPU/RAM, UTC nightly cron and first due.
   PID policy accepted: Railway-managed limits for client #1. Record each
   service process count; explicit per-container caps are post-launch hardening.
   Do not claim Mac caps apply on Railway.
   Approve the exact production delta and, separately, merge at rollout start.
3. **Secrets / closed preparation (15–25 min).** Hidden input only: dedicated
   new coordination token; the writer asks for the scoped B2 keyID/applicationKey,
   the Restic repository password and the alert sending key as NEW values (round
   13, option A; the Restic password must be 32-128 printable characters with no
   space: if an existing repository's password does not fit, add a fitting key to
   the repository first, a dry-run item); approved service-local matched credentials.
   Generate new matched credentials in memory once, copy directly to required
   services, preserve existing ones. URLs alone use references. No SSH token.
   Commission Compliance against legacy Ledger before its supervisor switch.
4. **Controlled rollout (20–30 min).** Approve new Compliance/control resources.
   Bind returned IDs; prepare scoped staged payloads, compare readback and obtain
   approval before committing each phase. Preserve all four existing /data
   volume identities, sizes, regions, domains and schedules. Keep ingress and
   client admission closed, trigger disabled until deliberate schedule activation.
   [Round 31] Plan 25 minutes more: the logs of seven services are read at control-activation, and at schedule-activation the export is taken 13 minutes after the trigger was deployed.
5. **First backup / restore (20–35 min).** Set/read back approved cron, first due
   and observer cadence. Verify all-five seal, restart and actual traffic reopen.
   Verify B2 snapshots/catalog, restore into approved empty isolated targets and
   check application balances/acceptance. Delete targets and report cost.
   Only after both backup and restore pass may separately approved platform
   backup-schedule removal occur. Missing schedule observations are not empty.
6. **Portal (15–25 min).** Packages-only token session; publish approved standalone
   image, verify registry/scanned identity and anonymous pull. On denial stop;
   founder must inspect/approve any package deletion. Obtain explicit approval
   for new Railway service, public domain and monthly cost. Check public health
   and acceptance flow; no accepting on a client's behalf. Logout/revoke token.
7. **Admission (5–10 min).** Confirm alert inbox evidence, operator-run report,
   live Stripe configuration, real audit price in SOW 4.1, capacity report and
   explicit founder GO. Gate 5 remains HOLD until every preceding check passes.
   (Round 10: a separate, later admission run, bound to the completed sitting-1 run; see the round-10 section.)

## Review before staging (no separate dry-run command)

[Round 17 (rt-nemesis unowned-surface:53): the offline command that stood here, `apply_plan.mjs` run by hand, is retired:
it accepts no export the runner accepts.] The owner image and settings changes are reviewed in the table that
`begin closed-configuration` prints from the accepted export: one row per real difference.
The targeted tools support staged environment-scoped changes. Never use live
connect_service_source: its default scope includes every environment. Never apply
this repository's partial SDK graph. Before committing any stage, compare the
actual staged diff and settings to the baseline and approved fields; concurrent
changes invalidate the plan. No provider atomic compare-and-swap is claimed.

## Remaining-phase templates (offline, review required)

```sh
python3 -B deploy/gate5/phase_templates.py
```

This generates resource, disabled configuration, credential-custody, URL routing,
activation, schedule and portal templates using the pinned f5fa44b images.
It performs no provider calls and never accepts or emits credential values.
Returned IDs fill named slots; secret values belong only in the future qualified
in-memory writer. No template is itself safe to submit as an API payload.

**Approved inputs:** `approved_decisions.json` records 256 MB Ledger, 512 MB
Python services, 1 vCPU each; new 5 GB volumes in us-west2; $35/month for the
whole workspace; 11:00 UTC nightly, starting the night after the sitting.
These are decimal units; verify effective Railway byte limits before activation,
without claiming equivalence to Docker MiB caps. The budget is not a hard
provider cap. Verify the workspace forecast before spending. Derive the first
due timestamp from the sitting completion date in America/Los_Angeles and
require it to be in the future. Never silently start an overdue run.

**Pre-sitting HOLDs:** qualify the secure production variable writer and complete
portal-specific settings/port preflight. These are not resolved by generating
templates and must not become unplanned live engineering at the sitting.
Only then freeze the filled non-secret plan for Claude review. Each stage must
have exact readback and explicit commit approval; never commit unrelated staged
changes. Existing schedules remain untouched until remote backup/restore PASS
and separate removal approval. No additional platform run is authorized.

## Source scope and crash policy clarification

The Railway `connect_service_source` tool contract explicitly says that
`staged: true` together with `environmentId` stages the source in **that one
 environment**, with no build until `accept-deploy`. Every generated source
operation supplies both fields. The prohibited form is live/default mode,
which changes all environments. Do not strip either field. Verify the staged
patch's environment and image before committing; having one environment is
not a safety argument. This is tool-contract evidence, not a new live test.

`NEVER` intentionally prevents the platform from automatically restarting a
failed owner and bypassing the repair decision. It is NOT proof of complete
crash alerting, nor founder acceptance of unattended downtime. The observer's
`cold_alerts.py` maps missing trigger, missed completion, backup failure,
archive full and recovery lock events to email. It does not monitor every
service process continuously. `admin_entrypoint.py` runs that dispatcher in
the observer process: an observer crash cannot send its own alert. The earlier
LOCKED inbox PASS proves transport delivery only, not arbitrary crash detection.
**HOLD before rollout:** settle outage/restart policy and independent notification
coverage. Do not silently enable automatic restart or promise 2 AM alerts.

Portal template now fixes port 8480, IPv6 bind, /health, origin from the returned
public domain, Pacific display timezone and the existing one-proxy/x-real-ip
contract. Domain creation precedes filling the origin; stage settings before
first application deploy. Verify proxy behavior and acceptance at the sitting.
Four portal secrets remain in the existing direct-copy credential manifest;
no volume, secret references or backup wrapper are introduced.

Local CLI compatibility observation: installed Railway 5.71.0 advertises
`variable set KEY --stdin --skip-deploys` plus explicit project/environment/service
selectors, matching `provision_operator.py`. This is credential-free local help,
not proof of sealed-value readback or a production write. Those require the
complete sitting inventory and guarded operator preflight; no write was made.

## Railway crash-notification sitting check (5–10 minutes; not yet proven)

Railway's [2025-11-21 notification announcement](https://railway.com/changelog/2025-11-21-notifications)
lists crashed deployments and out-of-memory kills under Build & deployment
failures, with Email & In-App delivery and project overrides. Founder confirms
that delivery mode and the target project's effective override at the sitting;
configuration alone is not a PASS.

Before client admission, obtain approval for the exact synthetic crash target,
recovery steps and any incremental cost. No new platform run or intentional
production crash is authorized by this checklist. Record the healthy deployment
ID, induced process exit and Railway's resulting deployment status, then confirm
the matching service/environment email actually arrives in andre's inbox.
A successful normal crash test does not certify OOM delivery or child-process
failure while a supervisor remains alive. Record those separately as unproven.
On missing email, stop admission and report; do not repeat automatically.

The observer is stateful: `/volume/control/monitor.sqlite` and
`/volume/control/outbox` persist schedule and delivery state. Restart-on-failure
is a proposal only, requiring safe replay/recovery evidence and explicit policy
approval. Keep the current template unchanged; no blanket stateless claim.

## Frozen plan, open decisions and sitting runner (2026-11-07, offline)

Still HOLD. Nothing below was executed against Railway.

**Writer qualification.** `provision_operator.py` was qualified offline with synthetic
transports (Q1–Q7, see `provision_operator_README.md`). Two defects were fixed:
a forbidden name no longer triggers a hidden prompt, and hidden input needs two
matching entries. Q3 (do CLI reads return references raw or resolved?) is OPEN
and blocks the writer.

**Freeze.** `freeze_plan.py` fills existing project/environment/service IDs from
the private baseline into the phase templates, checks the four `/data` volumes
(us-west2, 5000 MB), records schedules as `UNKNOWN_NOT_EMPTY`, restart policy as
`UNKNOWN` when not exposed, each service's source repo/branch/image (D07, 2026-12-11),
and hashes every input. It writes only to a new
0600 file under `~/.codex/private/` and prints names and status:

```sh
python3 -I -B -P deploy/gate5/freeze_plan.py /absolute/private/production-baseline.json /absolute/private/frozen-plan.json --reviewed-head <40-hex reviewed lane head>
```

[Round 10: this is the plan of the SITTING run (`--kind sitting`, the default; `--reviewed-head` required). The
admission run has its own plan, frozen later from a fresh export of production after sitting 1 with
`--kind admission` (no `--reviewed-head`); see the round-10 section.]

Remaining slots after freezing: five new service IDs, three new volume IDs,
first-due time, portal digest and portal domain.

**Open decisions.** `deploy/gate5/open_decisions.json` lists (2026-11-07: 15; today 16) non-ID, non-secret
decisions that must be RESOLVED by Andre before the sitting. They include
conflicts found while freezing: the writer needs the portal service before it
exists (D01); URL cutover is defined twice (D02); owner settings differ between
`apply_plan.mjs` and the phase templates (D03); CLI write/staging semantics (D04,
D05); how the legacy Ledger accepts the new Compliance grant (D06); repo-connected
services and auto-deploy at merge (D07); meaning of closed ingress with two
existing public domains (D08).

**Runner.** `sitting_runner.py` turns every sitting step into a guarded step
(25 steps since 2026-12-11, owner activation one per owner in start order). Dormant by default.
Each step: typed approval on a terminal; durable UNKNOWN before any action;
never begun twice; PASS only with verified evidence (names/status JSON; values
that look like secrets are refused); FAIL writes STOP and prints the step's
rollback. Steps whose `blocks` entry is still OPEN refuse to begin. Live actions
stay operator actions under separate approval; the only Railway-touching path
it can start is the reviewed writer. Run directory: a 0700 folder under
`~/.codex/private/`.

```sh
python3 -I -B -P deploy/gate5/sitting_runner.py status --run /absolute/private/run-dir
```

(Round 4, wording corrected in round 6: the runner, `freeze_plan.py` and the writer refuse any launch that is not
isolated with `-I` and `-B`. `python3 -I -B -P` is the documented launch; `python3 -I -B` is accepted too, because
`-I` implies `-P`. See the round-4 section at the end.)

### Decision update (2026-11-07)

Founder decisions recorded as RESOLVED: D01 (empty portal service early),
D08 (existing domains stay), D09 (NEVER; crash-test the backup trigger),
D13 (schedules UNKNOWN, never touched), D15 (founder's local Railway login,
logged out after). D10, D12 and D14 remain the founder's, OPEN.

Engineering answers recorded as RECOMMENDED, which still block the runner
until reviewed: D02 (routing phase alone writes URLs; the writer writes none),
D03 (owners: apply_plan fields only, image entrypoint, limits in a new
`owner-limits` phase), D06 (Ledger unstaged until after commissioning; legacy
Ledger redeploys its current build to load the grant), D07 (auto-deploy re-read
at baseline; repo-connected services redeploy their current build, never main),
D11 (one-shot start-command override on Compliance, then cleared).

D04 and D05 stay OPEN until one approved throwaway-project test with fake values.

### D04/D05 throwaway result (2026-11-07)

One approved test in a throwaway project with fake values. D05: `railway
variable list --json` returns references resolved, not raw; routing must be
checked against the raw staged diff. D04: a CLI write is listed immediately;
the staged-banner check was skipped, so the plan assumes CLI writes join staged
changes. The writer therefore runs only with zero staged changes, followed by a
separate `secret-commit` step whose staged diff must be exactly the writer's
names. The throwaway project's deletion was accepted but it was still listed
immediately after (deletion is scheduled); re-check before the sitting.

### Review outcome (2026-11-07)

A Claude review (advisory only, never the approver of record) recommended d24dcc2 and D02, D03, D06, D07, D11.
They are RESOLVED only through Andre's own approval. Since round 9 that approval is typed by Andre on the sitting
Mac at the runner's `decisions` step (round 10: the fingerprint of EVERY entry, whatever its status, see the
round-9 and round-10 sections); no file entry is an approval (the round-8 founder approval ledger is gone).
D11 condition: commissioning is proven only by the COMMISSIONED_CLOSED output,
never by Railway deployment status; the runner refuses deployment status as
evidence. D12 (updated 2026-11-07 15:26 PST): sitting today, 2026-11-07 Pacific; first due 2026-11-08 11:00 UTC if completed today. [Superseded: D12 is RESOLVED, see 2026-11-18 and 2026-12-20.] D10 (seed) and D14
(audit price) were DEFERRED on 2026-11-07. [Superseded 2026-11-18: D10 is RESOLVED as a conditional approval of the
exact seed hash, see below; D14 stays DEFERRED and still blocks admission until recorded RESOLVED.] [Round 10:
admission is no step of the sitting run; it is a separate admission run, frozen from the then-current
open_decisions.json, whose decisions step refuses while any entry still blocks admission. So D14 and D16 are recorded
RESOLVED (by Andre) before the admission run's plan is frozen; the sitting run itself is not blocked by them.]

### Writer binding and baseline source (2026-11-07)

`writer_binding.py` builds the writer's binding offline from the step-1
baseline, the new-resources ID evidence and a fresh names-only inventory of
all 12 services taken just before the writer. Every ID is pinned to those
inputs, any staged change refuses (D04), and the output is a new private 0600
file. The inventory and the step-1 baseline must come from the Railway
connector's describe output, as the original baseline did: CLI variable lists
omit sealed names and return values. No CLI-to-baseline converter is provided;
the connector must be connected, with founder approval, before the sitting.

## Capacity step moved (founder decision, 2026-11-07)

The `capacity` runner step now runs after `portal` and gates only `admission`.
[N24, Andre 2026-12-24: no client is needed.] After its begin it needs fresh bytes, files and free space of all five stores, measured as
`gate5-cutover.md` says ("Pinned rollout inputs and manual capacity check"); its record says that growth is not measured in production. A capacity HOLD leaves admission closed. [Round 12: since round 10 capacity is the last step
of the sitting run, so a HOLD also keeps sitting 1 from SITTING1_COMPLETE, and every admission run needs that:
close capacity again with a fresh measurement once it passes.] Never close it FAIL because of a HOLD: a
FAIL close stops the run; a refused PASS leaves the step open.

## Decision update (2026-11-18)

No production write happened on 2026-11-07; that sitting date is void.
D12: sitting resumed 2026-11-18 Pacific; part 1 stops before closed-configuration.
The no-pause block runs in a morning session, with a fresh baseline and re-freeze.
[Superseded 2026-12-22 (Andre): sitting 1 is ONE continuous session with no part 1; see round 11b at the end.]
First due is derived when schedule-activation completes (superseded 2026-12-20: chosen and checked at closed-configuration, see below). D10 RESOLVED as a
conditional approval: only if COMMISSIONED_CLOSED reports seed bc6d371a… with a
clean assessment. D14 stays DEFERRED. New D16 (DEFERRED, blocks admission): the
pinned SEO image has the robots.txt freeze bug. SEO still ships as one of the five
owners. /health shares the service lock with audits, so SEO audits stay off via a
start-time kill switch, verified at control-activation [Round 30: before it SEO does not run], until the certified fix
ships as a one-owner image update. (2026-12: the kill switch is now in the plan: closed-configuration stages
`SEO_KILLED_CAPABILITIES=audit,fetch,render,ai_probe` on seo.)

## D07 revision and Compliance guards (2026-12-11, DRAFT for Andre's approval)

The 2026-11-07 D07 assumption was wrong: ledger, detection, orchestrator and
stripe-gateway are sourced from `main` with watch patterns, all on commit 569b029.
Andre approved a `production` branch pinned at 569b029 (Ledger added 20:35 PT).
New runner step `production-branch-repoint`, between `decisions` and `merge`:
stage source branch `production` for those four only, commit, and read back by
commit (branch head and deployment commit 569b029, image digest unchanged; Ledger
volume, `LEDGER_LOG_PATH` under `/data` [Round 21: exactly the one ledger-switch sets], variable names and settings unchanged).
The baseline step now compares each service's source with the frozen plan; merge
and secret-commit read back production@569b029 by commit. The writer flag is now
`--confirm-production-branch-pinned`.

Compliance: commissioning needs `LEDGER_SERVICE_URL=http://ledger.railway.internal:8090`,
which no phase set. The compliance-commission phase now stages it with the
one-shot command, `begin compliance-commission` refuses unless the staged readback
shows both and nothing else, and ledger-switch removes it again. `begin
secret-commit` and `begin compliance-commission` need guard evidence: every
Compliance deployment stopped at `config.load`, `COMPLIANCE_LEGAL_URL` absent,
both Legal tokens present, no `railway config apply` (a deployment past
`config.load` or a config apply writes STOP [Round 25, Andre 2026-12-25 08:06 PT: only after you typed the phrase that is asked for; see "The Compliance guard".]). Never run `railway config apply`
during the sitting. The runner now has 25 steps. These change frozen inputs:
re-freeze before the next sitting.

## Sitting runner v2: bound run, chained records, typed evidence (2026-12-20, DRAFT for Andre's approval)

Approved by Andre on 2026-12-20 at 09:52 PT as a structural redesign after the red team of c752915. Not run against
Railway. Exactly what `deploy/gate5/sitting_runner.py` now enforces:

- **Run binding.** `init` (or the first `begin`) writes `manifest.json` once (O_EXCL) in an empty 0700 run directory
  under `~/.codex/private/`: run id, sha256 of the exact frozen-plan bytes, sha256 of every file under
  `deploy/gate5/` (the list is `freeze_plan.INPUTS`, documentation included; round 4: every entry under
  `deploy/gate5/` is enumerated recursively and any entry that is not a listed regular file refuses
  `CODE_UNLISTED:<name>`, a directory such as `__pycache__` or `.ruff_cache`, a `.pyc` or a symlink included, so the
  sitting runs from a clean checkout), the
  frozen target project, environment, service and volume IDs, and the run directory's path and inode. Every
  `begin` and `close` re-checks all of it: another plan file, a changed gate5 file, an input map that is not
  exactly `freeze_plan.INPUTS`, or a copied run directory refuses.
- **Records.** Each transition (begin = UNKNOWN, close = PASS or FAIL, and STOP) is one atomic file `rec-NNNN.json`
  (tmp, fsync, link, directory fsync) carrying run id, plan sha256, step, status, evidence sha256, the sha256 of the
  previous record and an HMAC-SHA256 over its canonical bytes. A record that is edited, reordered, missing or
  copied from another run, or any other entry in the run directory (a sub-directory included), refuses ([Round 23] a
  leftover `.tmp-writer-*` of a killed writer refuses nothing: it may belong to a writer that still runs). Evidence single use is keyed by the sha256 of its typed normal form (round 4: keys and strings
  NFC, integral numbers as integers, booleans kept apart from numbers, and every list treated as a set, sorted and
  deduplicated), so a re-encoded copy (indent, key order, escapes, list order, duplicates, Unicode normalisation) is
  the same evidence: it closes one step in one run only (also across runs, through
  `~/.codex/private/.gate5-evidence-used/`); if a close is interrupted after that marker, capture fresh evidence.
- **Key and chain head (round 3).** `init` (or the first `begin`) generates a per-sitting key and stores it only in
  the macOS login keychain (`security`, item `zbm-gate5-sitting.<run id>.key`; written through `security -i` so the
  key is never in argv), together with the chain head (`...head`: last record number and sha256). The manifest and
  every record carry an HMAC under that key, and every `begin`, `close` and `status` checks all of them and the
  head: editing or forging any record refuses; [Round 23] with its last record deleted the run is not
  stopped and does not go on: every command refuses `RECORD_MISSING`, `status` says `stopped: "UNKNOWN"`, until the exact file is back; deleting more refuses too. On any other
  OS the runner refuses (`KEYSTORE_UNAVAILABLE`); tests inject an in-memory store. Every typed confirmation shows
  the chain head's short code (first 8 hex of the last record's sha256) and the phrase includes it, e.g.
  `BEGIN merge 3f1c09ab`, `CLOSE merge PASS 3f1c09ab`.
- **Lock and STOP.** `begin` and `close` hold an exclusive lock on the run directory from start to finish (a second
  one refuses `RUN_LOCKED`). A FAIL writes the STOP file, then a chained STOP record, then the FAIL record. STOP
  (the chained record, or a plain STOP file) is re-checked immediately before every record: nothing is begun and
  nothing is closed PASS while either exists. Deleting the plain file does not clear a chained STOP.
- **Exit codes.** `begin` exits 0 when the step is begun (or PASSes), 2 when it FAILs or is refused; `close` exits 0
  on PASS, 2 on FAIL or refusal; `status` exits 2 when the run is stopped or the chain is invalid. A refused close
  leaves the step open (fix the evidence, close again); a malformed baseline export is such a refusal. Any other
  error after a step is begun (a writer timeout, Ctrl-C, SIGTERM or SIGHUP to the runner included, also while
  `close` verifies the run: round 4) closes it FAIL and writes STOP. No tracebacks (round 4: also for a gate5 module
  that cannot be loaded at start); refusal text is escaped (no newline or control character reaches the terminal)
  and never repeats evidence text, run-directory entry names or manifest text.
- **Writer.** secret-provision needs `--evidence` `{"environment_staged_changes": 0, "captured_at": "<instant>"}`
  (D04; `captured_at` since R7-Q1, applied in round 9: one canonical instant after the run's last record, at most 30
  minutes old) and a private binding. Since R6-Q1 (applied in round 9) its begin also writes the one-time key-store
  latch for this Railway target: a second begin in any run refuses `ONE_TIME_STEP_ALREADY_STARTED`.
  The runner re-hashes `provision_operator.py` and `credential_plan.py` against the manifest, then starts
  `python -I -B -c <bootstrap>`, which reads both files once, checks their sha256 again and runs those exact bytes.
  The writer runs in its own process group (the terminal's foreground group, for its hidden prompts). On SIGTERM,
  SIGHUP or SIGINT, or at the 1 h timeout, the runner kills the writer's whole group and writes FAIL and STOP. The
  writer dies with its runner (Linux: `PR_SET_PDEATHSIG`; macOS: parent-pid check every 0.5 s), and on its own
  SIGTERM it kills its in-flight `railway` call's process group before stopping, so no write lands after FAIL.
  If the runner itself is SIGKILLed, no STOP can be written: the step stays UNKNOWN and writer-state.json blocks a
  rerun. The writer's confirmation flags must be typed in full. Its PASS record keeps the sha256 of
  writer-state.json and its sorted names (at least one name); secret-commit compares against those.
- **Code and data read once.** The runner process reads every gate5 code and data file once into memory; the
  manifest hashes, the decisions, the phase templates (release images, topology, capacity profile), the writer
  re-hash and the modules the runner executes all come from those bytes. The writer bootstrap is a separate process:
  it reads `provision_operator.py` and `credential_plan.py` once more and checks them against the manifest.
  `sitting_runner.py` hashes its own source when it starts and compares it with the plan's and the manifest's pinned
  hash. (A runner file replaced BEFORE launch runs as the attacker wrote it; this self-check cannot defend against
  that, only an external check of the checkout can.)
- **Inputs.** Plan, evidence, writer state and binding are size-checked before they are read (regular files only);
  JSON must be an object without duplicate keys, NaN or Infinity (also by overflow, e.g. `1e999`); NUL, control,
  zero-width, every Unicode Bidi_Control (U+061C included), lone surrogate and tag characters refuse; service
  names, variable names and paths must match their grammar. Evidence and writer-state.json are secret-scanned in
  every decoded string and in the raw text outside string literals (one linear pass); only keys ending in `sha256`,
  `digest` or `Digest` (64 hex, or `sha256:` + 64 hex), `image` (`<ref>@sha256:<64 hex>`) and
  `commitHash`/`deployment_commit`/`branch_head_commit`/`main_merge_commit`/`reviewed_head_commit` (40 hex) may
  carry long hex, plus the public production commit under any key (also inside text); `sha256:<hex>` under any other key refuses (round 4). Every Unicode format character
  (category Cf, e.g. U+00AD) refuses too. writer-state.json is capped at 256 000 bytes and 1000 names, and no record
  larger than the record limit is ever written (`RECORD_TOO_LARGE`). The frozen plan is not secret-scanned (it holds
  IDs and digests); it is character-checked and bound by sha256.
- **No re-closing in a continuation run (R3-Q3, Andre 2026-12-20).** Evidence single use stays strict across runs:
  a separately approved continuation run cannot re-close a step whose evidence (canonical JSON) was already used,
  and in particular cannot rerun secret-provision. Earlier steps are not re-closed in a continuation run.
- **Time bounds.** `begin closed-configuration` and (round 4) its PASS close refuse `BASELINE_STALE` if the baseline
  PASS is more than 6 hours old [Round 18: the latest full comparison, i.e. the new-resources PASS]. [Round 11b: there is NO fresh-run recovery once production-branch-repoint has passed
  (its readback is single-use evidence): stop and contact the coordinator. Sitting 1 is one session, see round 11b.]
  schedule-activation also refuses a first due
  that is already past (`FIRST_DUE_IN_PAST`).

Close evidence per step (names and status only):

[Round 20: which KEYS each file has is in the table "Evidence files, key by key" (Round 20, below), written from the runner's own checks
and compared with them by a test. This table explains what they mean.]

| Step | Evidence the runner checks |
|---|---|
| baseline | (round 10b: captured after `begin baseline`, at most 30 minutes old) the raw baseline export: IDs equal the frozen target (round 4: each owner volume's `mountedOn.serviceId` equals that owner's bound service ID), names/domains/TCP proxies/source repo-branch-image per service equal the plan, captured within 2 h; the runner also checks that the 126 image source files (the Compliance Dockerfile and the files it copies into the image; IMAGE_SOURCE_COUNT) in this checkout match their f5fa44b6 sha256 (the image filesystem is not inspected) |
| decisions | none; no OPEN/RECOMMENDED entry. Round 9: every entry is printed (id, status, blocks, fp). Round 10: Andre types the fp of EVERY entry, whatever its status; zero entries refuse `DECISIONS_EMPTY`; the note names every entry with its status and what each unresolved one still blocks (today DEFERRED D14, D16: admission). In an admission run, no entry may still block admission (`ADMISSION_BLOCKED_BY_DECISIONS:<ids>`, before anything is begun) |
| production-branch-repoint | begin (round 20): the file of the four images as they run now, `services` with `deployment_commit`, `image_sha256`, `deployment_id`, `deployment_created_at`, `deployment_status` per service, `ledger_log_path` and `captured_at`. close: `services` (`source_repo`, `source_branch`, `branch_head_commit`, the row of the deployment that runs now, and `before`, the row of the one that ran when the file of the begin was read), `ledger`, `unrelated_staged_changes`, `captured_at`; both digests of a service must be equal; where they are not the ones of the begin file, the close asks (round 21) |
| merge | `services` (four: repo, branch `production`, full commit, image digest = repoint), `result` PASS, `checked` |
| new-resources | [Round 12, path A: ADOPT] a production export captured after this begin, on exactly the plan's target (every service and volume id, attachments), adopted volumes at the plan's path/size/region, client-portal empty (D01). Replaces the round-3 'new UUIDs' rule |
| closed-configuration, owner-limits, control-activation, owner-activation:* | `staged_services` exactly the frozen phase's services (one owner per activation), `unrelated_staged_changes` 0, `readback_matches_frozen_plan` true, `captured_at` (round 17: on every staged readback). closed-configuration also `backup_first_due_utc_seconds` = 11:00 UTC on the day after the America/Los_Angeles date of this close (D12; recorded). [Round 30, repaired images] Every owner-activation also `supervisor_logs` with that owner; control-activation also `supervisor_logs` (coordinator, observer, five owners), `through_the_coordinator` 200, `seo_capabilities_by_env` with the four kill switches (D16) and `alert_delivery_receipt_id`: see "What the activations close on". `captured_at` after the begin, at most 30 minutes old (`HEALTH_NOT_FRESH`) |
| secret-commit | begin: Compliance guard plus `production_export` (round 17). close: `captured_at`, `live_variable_names` with `live_names_captured_at` (rounds 18, 19), `staged_names` exactly the names the secret-provision PASS recorded (writer-state.json must still have the recorded sha256), `staged_services` their services, readback of the four as for merge |
| compliance-commission | begin: commission guard. close: the COMMISSIONED_CLOSED object exactly as `compliance_commission.py` prints it (`passes`: existing_store false then true, same proposal id; `log_sha256`) plus `start_command_readback: null` (D11 restored) and `start_command_captured_at` (round 19), and `after_the_one_shot` (round 28): the deployment made by emptying the start command: `deployment_id`, `deployment_created_at`, `start_command` null as its own page shows it, `log_ends_at` config.load, `captured_at` |
| ledger-switch | staged ledger and compliance, `captured_at`, plus `compliance_variable_names` (after the commit) with its own `compliance_names_captured_at` (round 17): exactly closed-configuration's Compliance variables, the writer's Compliance names (secret-provision record) and the commission URL minus `LEDGER_SERVICE_URL`; every `RAILWAY_*` name is ignored on both sides; an empty or partial readback refuses (round 4) |
| routing | staged routing services (`captured_at`) plus readback of detection, orchestrator, stripe-gateway as for merge, and the ledger as `{"source": "image", "image_sha256": <owner image digest set at ledger-switch>, "deployment_id": <UUID>, "deployment_created_at": <instant>, "captured_at": <instant>}` (round 19: five fields; every row's `deployment_id` new, see rounds 8 and 9) |
| capacity | a sitting run also: `end_state_export`, a full export taken after this begin (rounds 19, 20), and `portal_health_read_from`, the address in the browser when the portal's health is read once more, `https://<domain>/health` (round 24). `measured_at` (one canonical instant) and five stores with `source_bytes`, `source_files` and `available_bytes`, all as `capacity_report.py` reads them; nothing 0 in bytes or files; result `TODAY_BELOW_THE_LIMITS_GROWTH_NOT_MEASURED` (N24: no growth; a refusal names every store and its reason, and says what to do). Round 10: `measured_at` after capacity's UNKNOWN record, at most 30 minutes old, at most 60 s ahead (`CAPACITY_NOT_FRESH`). Round 11: `capacity_report.py` inside the runner allows the same 60 s ahead (on its own, the command allows none and refuses `FRESH_MEASUREMENT_REQUIRED`); a `measured_at` more than 60 s ahead refuses `CAPACITY_FRESH_MEASUREMENT_REQUIRED` |
| schedule-activation | cron `0 11 * * *`, launch `1`, first due equal to the value recorded at closed-configuration (D12; the observer arms it at its first start, so the clock at this close is not used); `captured_at` (round 17); [Round 31] the last line of the coordinator's log OPEN, open true, `OPENED` or `FOUND_OPEN`; the export at least 13 minutes after the trigger's deployment, that log after the export |
| crash-notification | (round 17) `{"service": "backup-trigger", "deployment_id": <UUID, not recorded before in this run>, "deployment_created_at": <instant after begin (round 19)>, "deployment_status": "CRASHED", "crashed_at": <instant after begin>, "matching_email_received": true, "captured_at": <instant>}` |
| backup-proof, schedule-removal, portal, admission | attestation `result` PASS with exactly the step's named checks, taken from its action text (each action split at `; `, admission's at `, `; order free; a missing, extra or other check refuses `ATTESTATION_CHECKS_NOT_STEP`; R4-Q4, Andre 2026-12-21). The runner still records the operator's typing, not a probe |

```sh
python3 -I -B -P deploy/gate5/sitting_runner.py init   --run /absolute/private/run-dir --plan /absolute/private/frozen-plan.json
python3 -I -B -P deploy/gate5/sitting_runner.py begin baseline --run /absolute/private/run-dir --plan /absolute/private/frozen-plan.json
python3 -I -B -P deploy/gate5/sitting_runner.py close baseline --result PASS --evidence /absolute/private/baseline.json --run /absolute/private/run-dir --plan /absolute/private/frozen-plan.json
python3 -I -B -P deploy/gate5/sitting_runner.py status --run /absolute/private/run-dir
```

Every gate5 file changed: re-freeze from a fresh baseline and start a new run directory. Open questions for Andre are
in the coordinator's questions file (railway.ts Ledger end state needs a main deploy-config test change).

## Sitting runner round 4: commit protocol and launch isolation (2026-12-20, DRAFT; Andre "Redesign it then")

Red team #3 (c006fc94) broke the round-3 chain end and the launch. Exactly what changed (not run against Railway):

- **Launch.** Only `python3 -I -B -P deploy/gate5/sitting_runner.py ...` (and the same flags for `freeze_plan.py`;
  the writer is launched by the runner under `-I -B`). On Python 3.11+ `-I` already implies `-P`, so `-I -B` is
  accepted too (the guard checks the isolated, safe-path and no-bytecode flags, not the spelling); a launch without
  `-I` or `-B` refuses `LAUNCH_NOT_ISOLATED` before an import that a file next to the runner could shadow. Python
  3.11 or newer is needed. Run from a clean
  checkout: any entry under `deploy/gate5/` that is not one of the listed files refuses `CODE_UNLISTED:<name>`.
- **Intent then commit.** For every record the key-store head (number, sha256, status) is written FIRST, then the
  record file. A crash or a key-store/disk failure in between leaves an anchored intent without its record; the run
  then loads as STOPPED (`status` shows `UNCOMMITTED_TAIL:...`, exit 2), never as something to repair, so the step
  cannot be closed PASS in that run. A refused `close` committed nothing. A STOP/FAIL anchor is retried
  while the 30 seconds of the halt last (unlock the keychain if it prompts); if the key store still refuses, the STOP record is written unanchored next
  to the plain STOP file and the refusal says `STOP_NOT_ANCHORED`: treat the run as stopped. Residual: in that
  case only, someone who deletes BOTH the plain STOP file and that record before the next runner call could resume
  the run; nothing on disk can prevent that without the key store.
- **Signals.** TERM, HUP and INT are blocked for the whole `begin`/`close` and delivered only at the typed
  confirmation and while the writer runs; a signal at any other moment is acted on at the next decision point. Once
  a step is begun, any signal or error ends it FAIL + STOP. A signal that arrives after a transition is committed
  does not undo it.
- **Run-directory anchor.** The key store also holds, per run directory, its run id and manifest sha256 (created
  once). A removed run directory refuses `RUN_DIR_MISSING`; [Round 21: any other directory in its place, also an empty one,
  refuses `RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY...` and leaves no mark;] `init` or a first `begin` in an anchored
  directory refuses. Every new run needs a new directory.
- **status** takes a shared lock: it never reports INVALID because a write is in progress; if a `begin`/`close` holds
  the directory longer than 3 s (e.g. at its typed confirmation) it reports `BUSY` and exits 3.
- **Writer state** is written atomically (temp file, fsync, rename) by `provision_operator.py`; a crash can leave a
  `.tmp-writer-*` file; [Round 23] it stops and refuses nothing: leave it where it is.
  Its CLI child exits at once if the writer is already gone.
- **Writer target and binding (R4-Q1, Andre 2026-12-21).** Before `begin secret-provision` records anything, the
  writer's hard-coded target (project and environment) must be the run's bound target
  (`WRITER_TARGET_NOT_RUN_TARGET`), and the binding must pass the writer's own validator (`BINDING_INVALID`), name
  every existing service by its bound ID (`BINDING_NOT_RUN_TARGET`) and the new roles by the IDs new-resources
  recorded (`BINDING_NOT_NEW_RESOURCES`). new-resources now records those IDs in its PASS record.
- **STOP_NOT_ANCHORED lock (R4-Q2, Andre 2026-12-21).** After `STOP_NOT_ANCHORED` every command except `status`
  refuses (`STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST`); `status` reports it. Once the keychain works again, run
  `python3 -I -B -P deploy/gate5/sitting_runner.py stop --run <run-dir>` [Round 22: no plan is needed]: it anchors the STOP (typed
  confirmation `STOP <head>`), chains a STOP record if missing and closes any begun step FAIL; [Round 23] it exits 0 when the run is stopped and nothing is left to write.
  Only then is the halt key-store backed. `stop` also chains a plain STOP file that has no STOP record.

### Days before the freeze: Compliance [Round 23]

The freeze records the latest deployment of Compliance, and from then on the guard needs a row for it that says `config.load`. So settle it before you freeze, not in the sitting:
1. On Railway, look at the latest deployment of Compliance: its status and the last lines of its log. CRASHED: nothing to do. SUCCESS or SLEEPING [Round 25]: it is up, so it went past
   config.load: do not freeze, do not stop, delete or deploy anything, contact the coordinator. SKIPPED or NEEDS_APPROVAL: Railway did not start it: go to 2. FAILED or REMOVED: if its log ends at
   config.load, write `"log_ends_at": "config.load"` beside `status` in Compliance's `latestDeployment`, in the export you freeze from and in every later one that still shows this deployment.
2. If its log ends anywhere else, or Railway shows it no more: deploy Compliance once more, before you freeze. First see that nothing is staged on it, that `COMPLIANCE_LEGAL_URL` and
   `COMPLIANCE_SERVICE_TOKEN` are not among its variables, that `RAILWAY_RUN_UID` is 0 and `BACKUP_LAUNCH_ENABLED` is 0 or not there, that its image is the one the plan names, and that its
   restart policy is NEVER. Change none of these: deploy what is there. If one of them is not so, do not deploy: contact the coordinator.
3. The new deployment must end at config.load: without its service token Compliance ends there, before it opens its store (the last line of its log says that `COMPLIANCE_SERVICE_TOKEN` is not set).
   A last line of `zbm-entrypoint: REFUSING TO START` or `maintenance launcher:` is another place: it ended before config.load. If it ends elsewhere or stays up [Round 26]: the same as in 1:
   do not freeze, do not stop, delete or deploy anything, contact the coordinator.
4. Then take the export and freeze. A deployment of the same image with the same variables changes nothing else in the plan: only the id and the time of the deployment. After a freeze, look
   again: a newer deployment is no fault, but the same question is asked of it.

### Dry run on the sitting Mac (R4-Q3, mandatory, before the first real begin)

About 5 minutes, with a throwaway run directory under `~/.codex/private/` and a throwaway frozen plan:
0. [Round 28] `railway --version`, in the same terminal, prints exactly `railway 5.71.0`. No other version is taken, also no newer one. `init` of a sitting, and the begins of production-branch-repoint and closed-configuration, ask it
   themselves and name both versions (`RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION`, `RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER`). If you cannot install that version, contact the coordinator before you begin.
1. `python3 --version` is 3.11 or newer, and `python3 -I -B -P deploy/gate5/sitting_runner.py` prints HOLD (an older
   Python refuses `-P`).
2. Create a NEW, EMPTY directory with mode 0700 under `~/.codex/private/` and run `status` on it BEFORE `init`: it
   must report chain `VALID`, exit 0 (the key store answered "not found", `security` exit status 44). Exit 2 with
   `INVALID:KEYSTORE_READ_FAILED` means the keychain refused (e.g. exit status 36, locked): fix that first. (A path
   that does not exist cannot tell the two apart: it refuses `RUN_DIR_MODE_0700` either way.) Then `init` on that
   directory succeeds (keychain items are created through `security -i`).
3. `begin baseline`, then Ctrl-C at the typed confirmation: refused `INTERRUPTED_NOTHING_BEGUN`, nothing begun;
   `begin baseline` again and confirm; `close baseline --result FAIL`; `status` shows stopped and exit 2.
4. (Round 19) In Railway, open one deployment of each of the four repo services: find where the deployment's own CREATION time is
   shown, to the second, and write down where. Every readback needs it as `deployment_created_at` (an export shows the same instant
   as `latestDeployment.at`; check that the two agree). If Railway shows only "x minutes ago", or no seconds, stop: the
   readbacks cannot be filled in. Also check that `stop` prints its first line at once, on the throwaway
   run: `python3 -I -B -P deploy/gate5/sitting_runner.py stop --run <throwaway run dir>` (without `--run` it only prints how it
   is used).
   (Round 20) Ask for the export of production the sitting will use and look at `latestDeployment` of every service: it needs
   `id`, `at` and `status`. If the export has no status, or another key name for it, stop: the freeze refuses
   `BASELINE_FIELD_MISSING:service.latestDeployment.status`, and nothing later can do without it. Write down the word shown for: a
   service that runs; the cron service backup-trigger between two runs; a deployment that crashed; one that is building; a removed
   one; a sleeping one. Every word must be in the list "Deployment status" of Round 20; another one refuses by name.
   (Round 23) The word for a Compliance that stops at config.load cannot be learned here: it is known only at its first real deployment, in closed-configuration (CRASHED or FAILED; see "What you
   will see at Compliance").
   Find for one deployment of each of the four repo services its full 40-character commit and its image digest: the begin of the
   repoint needs both.
   (Round 22) Check the clock of the Mac against the network (System Settings, "Set time and date automatically" is on; then compare it with
   https://time.gov or a phone): every rule "later than" of the sitting compares this clock with Railway's. If it is off by more than a second, set it
   before `init`. Find out where Railway shows the time of a commit of the environment WITH its seconds.
   (Round 26) Look only: stage nothing, commit nothing and press no deploy, redeploy or rollback button in production. Write down the exact words: (a) the entry of one earlier commit in the activity of the
   environment: an id, a time with seconds, the services, the deployments it started? (b) one deployment that came from it: does it say why it was made (commit, redeploy, rollback, push), and by whom?
   (c) which of the words Redeploy, Rollback, Restart stand in the menu of that deployment and of an older one? Show all of it to the coordinator.
   (Round 32) Look only: mark three lines of the log of one deployment and copy them. Does a time stand before each, and in which form? Is the oldest or the newest first? Show the three lines to the coordinator.
   (Round 26) On the throwaway run, never on the real one: lock the keychain (Keychain Access, Lock) and give `status`: does macOS open a window for the password, once or again and again? Write down whether that window took the keyboard.
   (Round 23) Andre looks up in the password manager how many characters the real B2 key id and the real B2 application key have, and shows the values to nobody. The
   writer takes a key id of at least 10 and an application key of at least 20 characters. If one of his is shorter, stop and tell the coordinator: the writer would
   refuse the right value. Write the two numbers down: at secret-provision the screen says how many characters it read.
5. Delete the throwaway run directory and its keychain items (`zbm-gate5-sitting.*` for that run id and directory).

### Approved operating notes (R4-Q5, R4-Q6, Andre 2026-12-21)

- Do not start the closed-configuration close near LA midnight: the first due is fixed by the America/Los_Angeles
  date of that close; a value staged before 00:00 is refused at a close after 00:00 (fail closed: re-stage).
- (a) Any crash, signal or key-store/disk failure inside a record write leaves the run STOPPED (no repair, no
  re-anchoring): a new run directory and a separately approved continuation are needed.
- (b) Every new run needs a new run directory; a used directory is anchored for good.
- (c) `status` exits 3 with chain `BUSY` while a begin/close holds the run directory (e.g. at its confirmation).
- (d) `freeze_plan.INPUTS` lists the seven `deploy/gate5/*.md` files: editing any of them requires a re-freeze.
- (e) A stray `.ruff_cache/` or `__pycache__/` (or any other unlisted entry) under `deploy/gate5/` refuses the sitting
  (`CODE_UNLISTED`): run from a clean checkout.

## Sitting runner round 5 (2026-12-21, DRAFT; Andre 09:13 PT "I will go with all recommendations that you have here")

Red team #4 (91ac2a14). What changed (not run against Railway):

- **Check, confirm, check again.** The typed confirmation has no time limit, so after it every check runs again at
  the commit instant: `BASELINE_STALE` (begin and close of closed-configuration), the D12 first due (recomputed for
  the LA date of the commit; a value staged for the previous day refuses `FIRST_DUE_INVALID`), freshness windows,
  the writer target and binding, and every evidence verifier. A different outcome refuses and leaves the step open.
  A signal that arrives after the confirmation, up to and during the head anchor, ends the step FAIL + STOP on
  every PASS path (operator close, decisions, the writer's PASS).
- **Writer launch.** Immediately before the writer starts: a 0.3 s settle window, then the run must not be stopped
  (chained STOP, plain STOP file, stop marker), the key-store head must still be this process's last record, and no
  signal may be pending; otherwise FAIL + STOP and no launch. While the writer runs, a plain STOP file ends it within
  0.1 s (its group is killed, FAIL + STOP).
- **Evidence registry.** Evidence is checked before the record and claimed only AFTER the record is committed: a
  refused or crashed close never burns evidence (the same capture can close the step on retry). The registry
  (`~/.codex/private/.gate5-evidence-used/`) is a chain anchored in the key store: deleting or rolling it back
  refuses every command `EVIDENCE_REGISTRY_MISSING`. (Round 6b replaces the old repair-at-next-command rule: a claim
  that cannot be written after the commit halts the run at once; see the round-6b section.)
  Key-store paths (run directory, registry) are NFC-normalised and case-folded (APFS spells one directory many ways).
- **Double fault.** If neither a STOP file, a STOP record nor an anchor can be written (key store down AND run
  directory read-only), a marker under `~/.codex/private/.gate5-stops/` keeps the operator's FAIL: every command but
  `status` refuses until `stop` succeeds [Round 18: the marker is now written FIRST, for every stop; see Round 18]. If even that marker cannot be
  written, the refusal ends `NOTHING_DURABLE_TREAT_RUN_AS_STOPPED`: neither the disk nor the key store took this stop, so a later command may not know of it. Give no further
  command on this run, whatever else the refusal says: not now, not after a restart, and not when the disk or the keychain works again. Call the coordinator.
- **Closed schemas.** The baseline export has a closed key set at every level the runner reads (top, environment,
  project, volumes, services, config, source); an unknown key refuses `BASELINE_UNKNOWN_KEY`. (Round 6 corrects the
  round-5 wording: the provider setting objects were still open then; they are closed now, see the round-6
  section.) freeze_plan and the runner share this check (named refusals, no crash).
- **Merge.** Close evidence also needs merge's exact named checks, `main_merge_commit` and `reviewed_head_commit`
  (40 hex). The runner asks the local checkout's git: both commits exist, the merge commit descends from the lane
  base 87e98a58 and contains the reviewed head (ancestor, or a squash with the same tree). Limit: offline it cannot
  prove the commit is the remote main's tip; that is the operator's readback. Fetch main before the close, or it
  refuses `MERGE_COMMIT_UNVERIFIABLE`.
- **Guard.** A fatal Compliance guard fact (`railway_config_apply_used` true, a deployment past `config.load`) stops
  the run even if the rest of the evidence is malformed. [Round 25, Andre 2026-12-25 08:06 PT: only after you typed the phrase that is asked for; Round 26: only for a file in its form; see "The Compliance guard".] (Round 8: also when the evidence is not even strict JSON,
  see the round-8 section.)
- **Capacity.** An all-zero measurement refuses `CAPACITY_EMPTY_MEASUREMENT`. [Round 8: any store with zero or
  unknown growth refuses `CAPACITY_HOLD`, see below.] [N24: no growth any more; the refusal names the empty stores.]
- **Governance (Andre 2026-12-21 09:22 PT; decisions confirmed by name 10:45 PT).** rollout_manifest: Claude's review
  is advisory; Andre approves the exact wiring diff and CI. Every RESOLVED entry of `open_decisions.json` carries
  `founder_approval`; freeze_plan and the runner refuse a RESOLVED entry without it
  (`DECISIONS_FOUNDER_APPROVAL_MISSING`). [Round 8: its form became a list of founder-ledger ids. REPLACED in round
  9: no `founder_approval` field exists any more (a row carrying one refuses `DECISIONS_SCHEMA`); Andre types the
  fingerprint of EVERY entry, whatever its status (round 10), at the decisions step, see the round-9 section.] The 14
  RESOLVED decisions (D01-D13, D15) carry the 2026-12-21 10:45 PT confirmation (D07 also its 2026-12-11 one); each
  keeps its existing conditions (D09: recovery steps and cost still need Andre's yes at the sitting; D10: only the
  exact seed hash). D14 and D16 stay DEFERRED. A `FOUNDER_CONFIRMATION_REQUIRED` entry blocks the steps it lists,
  like DEFERRED.

## Round 6 (2026-12-21, Andre approved 12:44 PT: "Yes to both")

### Threat model (founder-approved)

Andre's own macOS user account is TRUSTED. The runner is built to survive honest operator mistakes (wrong input, a
mistyped or misremembered value, running a command twice), crashes (SIGKILL from power loss or OOM, Ctrl-C), key-store
or disk outages, bad or unexpected provider/Railway data, the operator's own STOP file arriving at any moment, and
plain bugs. It is NOT built to resist these, which are ACCEPTED LIMITS:

- a malicious program running as Andre that edits files under his HOME (run records, writer-state.json, the evidence
  registry, approval logs);
- changing HOME or the environment between commands;
- killing processes at chosen instants;
- racing writes into the private root (`~/.codex/private`).

So: run nothing else as Andre during the sitting; keep HOME and the environment unchanged; one terminal per run.

Accepted limit (R6-Q2, Andre approved 2026-12-21 19:21 PT): `writer-state.json` is not signed. The secret-provision
PASS record (HMAC'd) keeps its sha256 and names, and secret-commit compares the file with them, but a program
running as Andre could rewrite the file before that PASS is recorded. This is the same-user tamper case above, not
defended.

### What changed

- **One STOP function.** Every STOP decision (fail_step, a fatal guard fact at begin, close FAIL, a signal, a STOP file
  seen while a record is written) goes through one function [Round 18: the local marker and the STOP file now come first, then the latch]: the run's key-store STOP latch, then the plain
  STOP file, then the chained STOP record (and FAIL of a begun step). The latch alone stops the run (status shows it; round 17:
  `stop_latch`, and a latch status cannot read is shown as UNREADABLE with a non-zero exit).
  If both the latch and the file fail, the double-fault marker is written and every command but `status` refuses until
  `stop` succeeds; if nothing durable can be written the refusal says `NOTHING_DURABLE_TREAT_RUN_AS_STOPPED`.
- **STOP during a transition.** A begin or close that sees a STOP file appear while its record is written now exits
  non-zero (`RUN_STOPPED_DURING_RECORD`): it never prints "perform actions" or PASS, and the step is FAIL (round 6b:
  a PASS record that was being written is revoked by a FAIL record after the STOP record).
- **Guard evidence (secret-commit, compliance-commission).** Parsed strictly first: any schema or type failure is fatal
  (`GUARD_EVIDENCE_MALFORMED`, STOP), like `railway_config_apply_used` true. Only the JSON boolean `false` passes.
  Fix a malformed export BEFORE `begin`: the run stops on it. [Round 22, Q-b, Andre 2026-12-24 13:51 PT: a wrong shape is refused and ends nothing;
  see "The Compliance guard" under Round 22.]
- **Merge.** Freeze with `--reviewed-head <40 hex>`: the plan pins the reviewed lane head, and the merge evidence must
  name exactly it (`MERGE_REVIEWED_HEAD_NOT_PLAN`; a plan without it refuses `MERGE_REVIEWED_HEAD_NOT_PINNED`;
  round 8: such a plan is refused much earlier, see below).
  `main_merge_commit` must be on the fetched `origin/main` first-parent line after 87e98a58, not the reviewed head,
  and be the commit that brought the lane in: its first parent does not contain the reviewed head; it contains it (a
  merge) or has its tree (a squash). `git fetch origin main` first, or it refuses `MERGE_COMMIT_UNVERIFIABLE`.
  Accepted residual: that the fetched main is the remote's current tip (the operator's readback).
- **Baseline.** Provider objects are closed to the keys the freeze/runner read: `config.deploy` only
  `restartPolicyType`/`startCommand`; `config.build`, `latestDeployment`, `tracing` and the service `environment`
  empty (or absent). Strip them from the export. Every `variableNames` entry must be a variable name
  (`BASELINE_VARIABLE_NAME`). Round 6b tightens values and timestamps further (see below). [Superseded for deploy
  keys, `latestDeployment` and `config.build`: see Round 14 "Export shape" and Round 15.]
- **How the writer ended** [Round 22]. Its state file decides, not its exit status: `COMPLETE_HOLD` with as many names as it announced closes the step PASS also when the writer was
  killed or ran out of time, if nothing of it is left and the file reads the same twice. A STOP file or a signal (Ctrl-C) while it runs ends the run all the same. A damaged
  state file refuses; `status` says what to do. `WRITER_STATE_NOT_ON_DISK`: give the same close again.
  Tested with the real writer and a stand-in for Railway: started a second time after a whole or a half-finished run, it stops before its first write, because names it wrote are there.
- **What must run first** [Round 22]. The begin screen names the services each step needs (`these_must_run_before_you_act`). compliance-commission refuses unless its export shows
  the ledger running; right before you commit the one-shot, look at the ledger's health yourself: running is not healthy, and the one-shot can be started only once.
- **While the one-shot is staged, no Deploy and no Redeploy** [Round 29]. The button Deploy commits everything that is staged, so it would start the one-shot before `begin compliance-commission` has recorded it, and it
  runs only once. Bring the ledger and Compliance in order first, then stage, then give the begin. If that begin refuses and its lines ask for a new deployment: discard the staged changes, look that nothing is staged,
  repair, look again, stage again, make both files new. Every refusal of that begin says so in its first line (`before_anything_else`).
- **One export at every close, and one rule** [Round 30]. From production-branch-repoint to portal every close takes two files: `--evidence <the file of the step>` and `--production-export <export>`: a full export of production, made with the
  same command every time, after the last deployment of the step has come to its end. (closed-configuration and capacity carry it inside their own file; new-resources is an export.) The runner reads from it, for every service the step
  changes: it has a new deployment (`NOT_DEPLOYED`, `NOT_DEPLOYED_SINCE`: the change is saved, but no deployment runs it), and it runs (`SERVICE_NOT_RUNNING`, `SERVICE_NOT_RUNNING_YET`). A deployment that the evidence file names must be the
  newest one there (`THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT`). Nobody types a status word for it any more. The repoint may deploy nothing; the merge must not.
  Some services cannot run yet, and then `CRASHED` is right (`FAILED` too where Railway has a health check for them; the PASS says that this is no proof that they work): coordinator and observer until control-activation; Compliance until its
  owner activation; backup-trigger until schedule-activation; Legal and Finance from secret-commit until their owner activation; SEO from secret-commit until routing. At closed-configuration Legal, Finance and SEO still run: one that ended there has
  failed. Not known yet: the word that Railway shows for backup-trigger at schedule-activation, where it ends at once when nothing is due; if the close refuses that word, change nothing and contact the coordinator. A service that the step did not change and that does not run is named in the PASS (`LOOK at these`), and refuses if the next
  step needs it.
- **What the activations close on** [Round 30, repaired images]. An activated owner has a supervisor and stays shut: its application starts at control-activation, when the coordinator opens all five. Until then no caller gets an
  answer, and that is right. `/health` answers 200 for a shut owner and for a coordinator that never opens: it proves nothing, and neither does the word SUCCESS.
  The proof is Railway's log. Open the newest deployment of the service, its log, search `ZBM_BACKUP`, and copy every such line from the start on, the oldest first, whole and with the time that Railway shows before it, into `lines`; `deployment_id` and `deployment_created_at` are those of that deployment,
  `captured_at` [Round 31] is when you read that log. A new deployment has a new log: lines of the one before are refused (`SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:<service>`).
  [Round 32] Lines that are not in their order, or begin in the middle: `SUPERVISOR_LOG_ORDER:<service>`. If Railway shows the newest line first, turn the order round. A `REFUSED` line stays in its log also after a later good start: only a new deployment ends that.
  [Round 33] The time before a line is read to the end or refused (`SUPERVISOR_LOG_TIME:<service>`). Good: `2026-12-28T10:00:02.123456789Z` or `2026-12-28 02:00:02 -08:00`. Not good: a time without its zone; add none by hand. If Railway shows no zone, copy
  every line of that log without what stands before `ZBM_BACKUP`, all of them alike. The step closes then too, but its note says NOT PROVEN for that service: nobody saw that the lines are in their order and of this deployment. So prefer the lines with their times.
  The lines hold no secret.
  - Owner-activation: the last line says phase CLOSED, fenced false, reason NEW. `"phase": "REFUSED"`: it did not start, the reason stands there; repair and Deploy again, that is allowed in this step.
  - Control-activation: the last line of the coordinator says OPEN with open true and the reason `OPENED` or `FOUND_OPEN`. [Round 31] No other reason counts, also not beside open true: `STAYS_SHUT_...`, `WAITS_FOR_AN_OWNER` and `WAITS_FOR_AN_APPLICATION` can
    stand there with open true. [Round 32] When all is well again the coordinator writes `FOUND_OPEN` by itself within a few seconds; if it does not come, `repair reopen` writes the word `OPENED`. The last line of each owner says OPEN with fenced false and the reason `PUBLISH`, `EARLIER_RUN` or `EARLIER_RUN_LEFT_IN_ORDER`.
    [Round 5 of the programs] `NO_BACKUP_CAN_BEGIN_<reason>`: all are open, but the first backup would not come (`NO_BACKUP_CAN_BEGIN`). `..._CONTROL_OUTCOME_UNAVAILABLE` comes in every sitting, right after the first start of the coordinator, because the observer
    does not run yet: go on and deploy the observer, and within a minute the line `FOUND_OPEN` follows. `..._ITS_SCHEDULED_WORK_IS_UNDER_WAY`: wait up to eight minutes. Any other reason: a mail `NO_BACKUP_POSSIBLE` comes after 15 minutes and says what to do.
    [Round 6 of the programs] `ALL_ARE_OPENED_BUT_ONE_HAS_NOT_SAID_SO_YET`: nothing is wrong yet, all stay open; wait up to five minutes for `FOUND_OPEN`. The last line of the coordinator always says how it stands now. The observer refuses to start with
    `THE_FIRST_DUE_IS_TOO_FAR_AHEAD` if its first due is more than two days ahead: then its variable is wrong, or a clock. It refuses with `THE_OBSERVER_IS_ARMED_FOR_ANOTHER_FIRST_DUE` if an earlier start, as in a sitting that was broken off after control-activation, armed its volume for another
    number (`OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE`): that number stays on the volume. Delete nothing, change nothing, contact the coordinator of this project.
    [Round 7 of the programs] A line can hold `cause` as well: free text for the log, no word that anybody judges; copy it with the line. `member` can name several services with commas between them, and the line is written anew when these names change:
    only the newest line counts. The last line is judged as before.
    The observer has a line ARMED with the recorded first due, and after it the test alert, ACCEPTED twice, and the last alert of all is ACCEPTED twice too. If not: take the next number.
  - [Round 31] **Read the log of the coordinator last of all** (`COORDINATOR_LOG_NOT_READ_LAST`), [Round 32] also after the export of the same close, with the seconds in `captured_at`: an owner that is lost after its own log was read is told only there.
  - The request through the coordinator, in the container of seo (`railway ssh`; nobody has tried yet whether that session has the variables of the service):

    ```sh
    /usr/local/bin/python3 -I -B -c "import os,json,http.client;e=os.environ;c=http.client.HTTPConnection('coordinator.railway.internal',27001,timeout=20);c.request('GET','/seo/v1/status',headers={'Authorization':'Bearer '+e['SEO_SERVICE_TOKEN'],'X-SEO-Caller-Token':json.loads(e['SEO_CALLER_TOKENS'])['dashboard'],'X-Andre-Approval-Token':e['SEO_ANDRE_APPROVAL_TOKEN']});a=c.getresponse();print(a.status,json.loads(a.read())['kill_switches']['capabilities_by_env'])"
    ```

    It prints the status and the switched-off functions, no secret.
  - The test alert, in the container of the observer: `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py test-alert 1`. The same number never makes a second test; at most eight numbers in all.
    [Round 31] Without an answer of the provider the observer tries the same mail again by itself for an hour, so `UNKNOWN` can become `ACCEPTED`: give the same number again after some minutes, and copy the log only then.
    [Round 37] That holds within one hour of the first try. Later, or if you are not sure, look at the mail provider and take the next number: after the hour the same number sends nothing any more and keeps its old word.
    A ninth number is refused (`SCHEDULE_OUTBOX_EVIDENCE_REFUSED`): all eight of this volume are used. Give no further command and contact the coordinator of this project.
    [Round 32] After a new deployment of the observer take the next number: one that was accepted before writes no line any more.
  - End every ssh session afterwards: while one is open in an owner, its supervisor is not alone and the coordinator does not open that owner again (`ANOTHER_PROCESS_IN_ITS_CONTAINER_...`).
  - [Round 32] A refusal that ends with `CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST` (`THE_VOLUMES_DO_NOT_FIT_TOGETHER_...`, `THE_VOLUME_IS_NOT_OF_THE_LAST_REOPENING_...`): a volume of another moment is mounted. Give no further command.
    `BACKUP_REFUSED_<word>` with `stage` and `due` says why a backup did not come; it can stand among the others. `WAITS_FOR_AN_APPLICATION`: one application does not answer, or Compliance works by its timetable: wait eight minutes, then deploy that service once more (first as below: before you deploy).
    [Round 37] `WAITS_FOR_AN_OWNER`: the service in `member` does not answer the coordinator. If a mail names it after 15 minutes: deploy it again, then `repair reopen`.
  - **Before you deploy an owner or the coordinator once the five were opened** [Round 36], look at the last line in the log of the coordinator. `BACKUP_BEGINS`, `REOPEN_BY_...`, [Round 37] `NO_ANSWER_FOR_15_MINUTES_WHILE_...`
    or `OPENED_BUT_NOT_YET_WRITTEN` there: a backup or a reopening still goes on, and a deployment would break it. Wait until the last line is none of these: when it has ended the coordinator says how it stands. That holds for every order to deploy again in this checklist, in the runner and in the mails. A mail that says NOT NOW means the same.
    Beside the log you can ask, in the container of the coordinator: `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair inspect`. It only reads. `"under_way":null`: nothing goes on. Otherwise its word says what goes on, also the
    repair of a copy, which writes no line in the log: wait until it is null. If the two do not agree, or the command gets no answer although the coordinator runs, deploy nothing and contact the coordinator of this project. End the ssh session afterwards.
    [Round 37] The same answer says under `next_due` when the next backup is due. Less than an hour away: wait until that backup has ended. `null`: the coordinator has not heard it from the observer yet.
  - [Round 37] `NO_ANSWER_FOR_15_MINUTES_WHILE_<work>`, with a mail `LOCKED`: all five are shut for a backup or a reopening, and the service in `member` does not answer. It goes on by itself. Look in Railway whether that service runs; restart or replace nothing else, and give no command, also not `repair reopen`.
    `OPENED_BUT_NOT_YET_WRITTEN`: all five are open, only the file of the coordinator does not say so yet; it writes it by itself. Neither closes a step: wait for a line with phase OPEN and the reason `OPENED` or `FOUND_OPEN`; if none comes within five minutes, `repair reopen`.
    [Round 38] After `OPENED_BUT_NOT_YET_WRITTEN` a line `OPENED` with phase PUBLISHING can come first; `FOUND_OPEN` with phase OPEN follows by itself within a few seconds and counts.
  - [Round 38] `THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME`, `THIS_RESTORED_STORE_IS_NOT_PROVED_...`, `THIS_VOLUME_HOLDS_A_RECOVERY_THAT_IS_NOT_OVER_...`: a volume of a recovery is mounted. They belong in no sitting: give no command, deploy nothing, set back no start command and press no Rollback at the coordinator. Contact the coordinator of this project; the way on is in docs/runbooks/cold-backup.md (recovery).
  - [Round 39] `THIS_SERVICE_HOLDS_ITS_OWN_STORE_AND_IS_STARTED_IN_THE_WRONG_MODE`, `THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_...`: a variable is set that belongs in no sitting (`BACKUP_RECOVERY_MODE`, or `FIN_`, `LEGAL_` or `COMPLIANCE_RECONCILE_MODE`). `WOULD_VOID`: that service would not start again (see the mail of that name). Give no command and approve no list; contact the coordinator of this project. Nothing is lost.
  - `WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS` or `NO_BACKUP_CAN_BEGIN_PROGRAMS_OF_DIFFERENT_VERSIONS`: the services do not all run programs of the same commit. The mail names the ones to deploy again; nothing opens and no backup begins before.
  - Later, every new deployment of an owner shuts all five for a moment; the coordinator opens them by itself, at most three times an hour. A stop can take up to 40 seconds. So one after another.
  - **When the five stay shut** (STAYS_SHUT_ in the log of the coordinator, or a mail `ZBM backup: LOCKED` that names a command): `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen` in the container of the coordinator.
    It is the one way out. It asks all five first, so a refusal shuts nobody, and it can be given again. Exit 0: all five are open. Otherwise the line before says why:
    `OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST`, or another word that ends with `DEPLOY_IT_AGAIN_FIRST`, with a member: deploy that service once more (each of them, if several are named), then `repair reopen`. `..._TRY_AGAIN_IN_A_FEW_MINUTES`: do that. A line with `comes_first` and a command `repair end-backup cold-...`: a backup had broken off; that command writes down for good
    how far it came, so contact the coordinator of this project before you give it. Any other word: change nothing, contact him. It stays shut until the cause is repaired. The old commands `resume-originals`, `resume-sealed`, `finish-advance` and `rearm-idle` are gone.
  - Lines that may stand among the others and are no fault: `INTERRUPTED_WRITE_PUT_ASIDE` (a write was cut off; the file itself counts), `ALERTS_GO_ON`. A coordinator that says it stays shut until `repair reopen`. `ALERTS_REFUSED_` without
    `ALERTS_GO_ON` after it: the observer cannot send, and control-activation does not close.
  - [Round 31] `ALERTS_REFUSED_` comes every minute while it lasts; after ten minutes the observer ends itself.
  - Folders `leftovers` and `given-up` and the files beside them in a control folder: delete nothing. They hold what was put aside.
  - **The trigger** ends at once when nothing is due. If the coordinator does not answer it, or the business is shut at the due, it asks every 15 seconds for up to ten minutes and then ends with an error. So at schedule-activation
    [Round 31] take the export 13 minutes after its deployment was made (`THE_TRIGGER_MAY_STILL_ASK` names the time). It ends well also when the business is shut: that the business is open is shown by the log of the coordinator, read [Round 32]
    when those 13 minutes are over and the export is taken, and given as `supervisor_logs`. Its exits: 0, nothing is due or the backup was begun; 2, coordinator or observer did not answer for ten minutes; 3, no backup can begin
    (`BACKUP_TRIGGER_DUE_IS_BLOCKED <word>`; the word says why: change nothing, contact the coordinator of this project). [Round 5 of the programs] A sitting by night, whose first due is up to 28 hours ahead, waits for nothing: before a first backup the trigger ends well over a due that is up to two days ahead. The plan gives it the restart policy NEVER (D09): Railway does not start it again after 2 or 3, only its cron does, the next day at 11:00 UTC. The close accepts neither: a trigger that shows CRASHED is refused.
    [Round 34] The same `supervisor_logs` holds the log of the observer too: only it tells what is wrong although all are open. The order is: the export, then the log of the observer (`OBSERVER_LOG_OLDER_THAN_THE_EXPORT`), then that of the coordinator, last of all. A trouble without its line `OVER` is refused as at control-activation. A new test alert is asked for only if the observer was started anew since its last one (`NO_MAIL_SINCE_ITS_LAST_START`) or its last mail was not accepted; otherwise the one of control-activation counts. A due that found the business shut is missed: the observer says so by mail 15 minutes after it, and the next day counts.
- **The place of the last good backup** [Round 43]. After the first good backup (backup-proof), and after every later change of the plan, Andre copies the line that begins with `"selection":` from the newest mail `BACKUP DONE`, whole, into the password
  manager, beside the password of the backup: a recovery needs both, and it takes that line as it stands. It holds no secret, only where the backup stands and its digests. Without the mail: the first entry of `/volume/control/last-good-three.json` of the coordinator, from its `{` to its `}`.
  Not `last-good.json`: the recovery refuses that file. Every later good backup sends its own mail; the copy still names the backup that it was made of, as long as that one is kept in B2.
- **No real client and no real payment before the first mail `BACKUP DONE`.** Until all five services were once backed up completely and read back, there is nothing to recover from. Keep that mail, and the newest one after it: it names the place of the backup, and a recovery needs it.
- **Which mails come in a normal sitting** [Round 31]. A mail of this list, at its step, is right. Every other one is a reason to look, always: none of them comes for nothing.
  - From the observer, subject `ZBM backup: ...`, each to andre@ and hello@ (the same inbox, so everything comes twice):
    `TEST` at control-activation, when you give the command test-alert. It is the only one before the first due.
    `OPENED_BY_ITSELF` on the day after, if a service was deployed once more after control-activation: for your information.
    An honest first backup brings no mail at all, however long it takes. At backup-proof that no mail came does not show that the backup ended: that is shown by the log of the coordinator (below, before you deploy).
  - Not expected, so look at once: `LOCKED` (something is shut; the mail names the command), `NOT_HEARD` (the coordinator has not reported for 15 minutes; it comes also if the observer runs before the coordinator, so keep the order of the step; a coordinator that runs is left alone), `NOT_SETTLED` (a backup, a reopening or a repair takes longer than all its own limits together, which the programs count themselves, never more than 12 hours; or the coordinator does not come to an end for 15 minutes: contact the coordinator of this project, start nothing anew before),
    `OVERDUE` (a backup was begun and has not ended, and the coordinator has not been at it for 15 minutes, or it is over its limits: contact the coordinator of this project),
    `STORAGE` and `URGENT STORAGE` (a service has used half, or 80 %, of what a backup allows, or its copy took that much of the time that it may take; the business stays open; no client before the storage release, contact the coordinator of this project), `DAMAGED`, `NO_ANSWER` (one service; the mail
    names it and what to do), `START AT RISK` (a deployment or restart may not come up again: deploy only what cannot wait, contact the coordinator of this project), `NO_BACKUP_POSSIBLE` (the business is open, the next backup cannot begin; the mail names the reason and one command),
    `WOULD NOT START AGAIN` (Finance, Legal or Compliance works, but its next start would refuse, because the Ledger was away in the middle of a write: deploy and restart nothing, contact the coordinator of this project), `NEW MONEY IS HELD`, `BOOKS AND STRIPE DIFFER`, `NOBODY COMPARES`, `RECOVERY IS OVER` (all four only after a recovery), `BOOKS NOT COMPARED`, `PAGES WAIT FOR YOUR WORD`, `INVOICES TO LOOK AT`, `NEW MONEY IS NOT HELD`, `PAGES ARE OPEN`, `PAID TWICE`, `RECOVERY HAS BEGUN`, `SETTLED BY YOUR WORD`, `THE DOOR IS NOT TOLD`, `THE BUSINESS WAITS FOR YOU`, `LOOK AT THESE INVOICES`, `NO PAYMENT PAGES`, `WHO WAITS FOR US` (these too only in or after a recovery), `A COPY IS BAD`, `A LOOK FAILS`, `A PART WAS NOT UNDERSTOOD`, `BOTH COPIES ARE BAD`, `NOBODY KNOWS`, `OLDER VOLUME` (put in no other volume, start nothing anew, contact the coordinator of this project), `BACKUP DONE` (good: one after each complete backup, with the place where it stands: keep it),
    `MISSING_TRIGGER` (the due came and no backup was begun: schedule-activation was not done in time, or the business was shut), `BACKUP_FAILED`, `ARCHIVE_FULL`, `LOCATOR`.
    [Round 33] If one of these came before control-activation is closed, do first what the mail says. The close reads it in the log of the observer and refuses (`THE_OBSERVER_TOLD_A_TROUBLE:<word of the subject>`); another test alert does not end it.
    [Round 5 of the programs] The log says when it is over: a line with `"reason": "OVER"` and the same `event`. Wait for that line, then copy the log. A new deployment of the observer does not hide anything: it writes a line `TROUBLE` for all that still stands.
    [Round 36] `NO_MAIL_SINCE_ITS_LAST_START`: the observer has started anew (a line ARMED with no mail after it) and has not proved since then that its mails arrive. That holds at control-activation and at schedule-activation. Give the test alert
    with the next number, wait for ACCEPTED twice, make the file new. If it was not started anew after control-activation, its test alert of then counts and nothing more is asked. One volume takes eight test numbers in all, over every start.
    [Round 35] `THE_LAST_MAIL_DID_NOT_REACH_YOU`: the provider did not take the last mail for both addresses, or none has gone out about something that stands. Read in the log what it was about, look at the provider, give the test alert with the next number.
    Only a store, a copy or a start at half of its limit (`"level": "HALF"`) may stand: the step closes, and its note names it. No client then before the storage release, and contact the coordinator of this project.
  - From Railway, that a deployment crashed. While the plan itself does not let a program run yet, each deployment of it may bring one: coordinator, observer and backup-trigger until control-activation (backup-trigger until schedule-activation), Compliance until its owner
    activation, Legal and Finance from secret-commit until their owner activation, SEO from secret-commit until routing. At crash-notification exactly one, of backup-trigger: that is the one you confirm. From control-activation on every other one is not expected.
    Whether Railway mails each of them has not been tried.
- **The way back behind ledger-switch** [Round 29]. A FAIL at routing, owner-limits or an owner activation shows `the_whole_way_back`: the rollbacks from that step back to ledger-switch, in their order. After the rollback of routing the
  callers look for the Ledger at port 8090, and it answers there only after the rollback of ledger-switch. From control-activation on: the step's own rollback only, then the coordinator.
- **Services that never had a deployment** [Round 29]. closed-configuration needs a new deployment of coordinator, observer and backup-trigger. If one never had any and nothing is staged for it, nobody has tried whether Railway deploys it.
  The begin names such services (`may_have_nothing_to_deploy`) before the phrase. Look at it days before the sitting.
- **A "no" to the by-hand question at a begin** [Round 29] is written down as a finding of a begin (`the_step_was`: not begun). It does not keep a later run out of a step that starts only once; one of a close does.
- **Writer step closed by hand.** `close secret-provision --result PASS` with no writer-state.json at all is FAIL +
  STOP (`WRITER_STATE_ABSENT`), never PASS. [Round 22: it only refuses, `WRITER_STATE_MISSING`. Round 27: put nothing in its place, and contact the coordinator before you close FAIL. The runner cannot tell whether the writer was released.]
- **Evidence registry.** One marker with no key-store anchor yet no longer wedges the run; `stop` works whatever
  state the registry is in; the registry lock waits at most 5 s (`EVIDENCE_REGISTRY_BUSY`; before the record the step
  stays open: retry; after the record see round 6b).
- **control-activation.** Begin and close refuse unless the recorded first due is at least 60 minutes ahead
  (`FIRST_DUE_IN_PAST`, `FIRST_DUE_TOO_SOON`): the observer arms it at its first start and it cannot change later.
- **URL credentials.** Any userinfo in `scheme://...@host` refuses (`user:password@`, `:password@`, `token@`), with a
  linear check (the round-5 regex was quadratic on long strings).
- **Decisions.** Every `blocks` entry must be a runner step name or prefix (`DECISIONS_BLOCKS_NOT_A_STEP`); an exact
  name such as `owner-activation:seo` blocks that step. [Founder quotes: replaced in round 8 by the founder
  approval ledger, see below.]
- **compliance_commission.py** refused abbreviated flags in round 6; round 6b withdrew this (see below).

### Not in this round (waiting on Andre: R6-Q1, R6-Q2 in the questions file)

[Round 9: R6-Q1 APPLIED (Andre approved 2026-12-21 19:21 PT); R6-Q2 decided as an ACCEPTED LIMIT, see the threat
model above.]

- The one-time key-store latch for secret-provision and compliance-commission, and the writer-state HMAC, both need
  an edit to the main test `test_writer_step_argv_and_proof`; they are prepared but not applied. Until then the writer
  is protected across runs only by the evidence registry (same private root), and writer-state.json is not
  authenticated (both reachable only by changing HOME or by a same-user program: accepted limits above).

## Round 6b (2026-12-21, within Andre's 12:44 PT round-6 approval)

The threat model above is unchanged. These close the honest-failure cases red team #6 found.

- **Evidence never crashes a command.** An instant outside the date range refuses `EVIDENCE_TIMESTAMP_INVALID`; any
  other unexpected error in close evidence refuses `EVIDENCE_MALFORMED` and leaves the step open (fix the file, close
  again). Guard evidence (secret-commit, compliance-commission) is read and its fatal facts checked FIRST; a fatal
  fact, a schema failure or any unexpected error in it stops the run (`GUARD_EVIDENCE_MALFORMED`). [Round 22, Q-b, Andre 2026-12-24 13:51 PT: only a
  fatal fact, or bytes that are no text.]
- **One timestamp spelling.** Every instant in evidence (the baseline's `captured_at` included) must be written
  `YYYY-MM-DDTHH:MM:SS[.ffffff]` plus `Z` or `+HH:MM`. Any other spelling Python reads as an instant (hour-only
  offset, comma decimal, basic format, space separator) refuses `EVIDENCE_TIMESTAMP_NOT_CANONICAL` /
  `CAPTURED_AT_NOT_CANONICAL`.
- **Evidence registry.** Markers are written like records (temporary file, fsync, link), so a crash or
  a full disk never leaves a torn marker. ANY failure to claim evidence after its record is committed (full disk,
  registry busy, key-store refusal, evidence claimed by another run) halts the run through the one STOP function, and a
  PASS just written is revoked (FAIL). An unreadable or broken registry is a STOP condition: `status` shows
  `"registry": "BROKEN:..."` (round 19: with `stopped: "UNKNOWN"`, exit 2), and the next begin or close of a run stops that run
  (`EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED`; Round 22: no more, it only refuses while it lasts). `stop` still works. Run `stop`, then investigate the registry. (Round 7:
  now true for EVERY run and every break, see below.)
- **An observed STOP is durable.** When begin or close sees the plain STOP file, the run is halted (key-store latch,
  STOP record, every open step FAIL) before the command refuses, so deleting the STOP file afterwards changes nothing.
- **Writer and STOP.** After the runner TERMs the writer (operator STOP), the writer starts no new `railway` call.
  Residual: a call already started (forked) when the signal lands is not guaranteed to be killed on macOS (no parent-
  death signal). Check the variable state after any STOP during secret-provision.
- **Baseline values.** Every baseline value has an exact type and allowed set: `staged` false everywhere,
  `isEphemeral` false, volume mounts `{mountPath: "/data"}` (optional `backupSchedules` of DAILY/WEEKLY/MONTHLY),
  service volumes `{id, mountPath: "/data"}`, `domains` exactly `{serviceDomains, customDomains}` of host names,
  `tcpProxies` items `{domain, proxyPort, applicationPort}`, `limitations` plain text without `=`/`@`/quotes
  (round 7: the single quote too; a non-owner `startCommand` has the same grammar),
  `sharedVariableNames` variable names, names/states/regions/repos/branches/images by grammar, `restartPolicyType` one
  of ON_FAILURE/ALWAYS/NEVER. Shape your export to this; anything else refuses `BASELINE_VALUE:<field>`,
  `BASELINE_STAGED` or `BASELINE_EPHEMERAL`.
- **Commit spelling.** production-branch-repoint evidence must give the full 40-hex production commit.
- **schedule-activation** has the same 60-minute first-due margin as control-activation, at begin (before and after
  the confirmation) and at close.
- **Founder quotes.** [Replaced in round 7, see below: the 6b rule counted any quoted text on a line naming Andre.]
- **Image source.** The baseline close compares, byte for byte (one digest), EVERY file the Compliance Dockerfile copies
  into the image at f5fa44b6, plus the Dockerfile: src/ and seed/, the commission script, the entrypoint, the
  requirements lock and the maintenance package (126 files; the vendored restic binary is pinned by the Dockerfile
  itself). Any added, removed or changed file refuses `IMAGE_SOURCE_DRIFT`. Use a clean checkout. To make this hold,
  `deploy/gate5/compliance_commission.py` is back to its f5fa44b6 bytes (the image runs those): its round-6
  `allow_abbrev=False` is withdrawn and needs a new image to come back. Type every commission flag in full.
- **Residual: Compliance Ledger deadline.** The commission's Ledger client (image code in services/compliance-py)
  applies a 5 s timeout per read, not a total deadline: a Ledger that drips bytes can hold the one-shot open. Not
  changed: the client is image code, and compliance_commission.py (which builds it) must stay byte-identical to
  the image. If COMMISSIONED_CLOSED has not printed within a few minutes, stop Compliance and STOP the run.

## Round 7 (2026-12-21, coordinator brief round 7; red team #7 of 3135403d)

The threat model above is unchanged. What changed, exactly as the code does it (not run against Railway):

- **Founder quotes (redesigned).** [REPLACED in round 8: no quote text is matched any more; see the founder approval
  ledger below. Kept for history.] A founder quote is ONLY the double-quoted text right after an attribution at the
  start of a line: `Andre: "..."` or `Andre (<note>): "..."` (for example `Andre (voice, verbatim): "..."`). Only
  spaces or tabs may come before `Andre`; `Andre` is a whole word (`Andrea:` is not it); the note has no parentheses
  or double quotes; only the first quote after the colon counts, and it must be on that line. A quote that ends in
  `?` is a question, never an approval. Nothing else counts: text before the attribution on the line (so
  `Asked: "..." Andre: "..."` counts nothing), questions, recommendations, `Reading:`/`Asked:` lines, headings.
  A decision's `founder_approval.quote` must EQUAL one counted quote (whitespace collapsed), never a part of one.
  Approval dates must be on or after 2026-07-01 and not after now. Sources not present on the machine are still
  only reported (accepted residual). The two real approval logs must be written in this form: see the round-7 notes
  for the lines that do not meet it yet.
- **Broken registry = STOP, for every run.** Every `begin`/`close` (not `status`, not `stop`) verifies the shared
  evidence registry under its lock, whether or not the run used evidence yet, right after the run itself is loaded
  (the open-decisions gate of `begin` stays first). Any refusal except `EVIDENCE_REGISTRY_BUSY` (an unreadable or
  torn marker, a missing, rolled-back or invalid anchor, a conflict, a `KEYSTORE_*` refusal, an OS error) halts the
  run (latch, STOP file, STOP record, FAIL of every open step) and refuses `EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED`. [Round 22: damage ends no run any more, see "Damage".]
  The same holds for the check just before a record that uses evidence. `status` reads the registry under the same
  lock (so another run's claim is never seen half done); any break, `KEYSTORE_*` included, shows `BROKEN:...` with
  `stopped: true` and exit 2; a lock still held after 5 s shows `"registry": "BUSY"` (exit 3: run status again).
- **Crash leftovers.** A stray `.tmp-<32 hex>` (a record or marker write killed before its link) or
  `.tmp-writer-<16 hex>` (a killed writer checkpoint; [Round 23] this one refuses and stops nothing any more) in the run directory makes the run load as STOPPED:
  `status` shows `UNCOMMITTED_TAIL:INTENT_WITHOUT_RECORD` (the head moved) or `UNCOMMITTED_TAIL:UNCOMMITTED_WRITE` [Round 22: not any more: such a file refuses, `RUN_DIR_UNEXPECTED_ENTRY`],
  `stopped: true`, exit 2. `stop` works with the file present: latch, STOP file, a chained STOP record (written over
  an anchored intent whose record never landed) and FAIL of the open step. Any other unexpected entry still refuses
  `RUN_DIR_UNEXPECTED_ENTRY`.
- **Binding bytes.** After the typed confirmation of `begin secret-provision` the runner validates the binding and
  hashes the exact bytes it validated; the sha256 goes into the step's UNKNOWN record (`facts.binding_sha256`) and to
  the writer as `--binding-sha256`. The writer hashes the bytes it reads and refuses `BINDING_SHA_MISMATCH` before
  any `railway` call (it then exits 2 and the runner closes the step FAIL + STOP). `writer_binding.py` refuses
  `NEW_IDS_OVERLAP_BASELINE` if new_ids name an existing (baseline-pinned) role. [Round 12, path A: replaced by
  `NEW_IDS_NOT_ADOPTED`: new_ids must equal the baseline's ids for the 5 adopted roles.]
- **Merge proof: still on main.** The merge commit must be an ancestor of the fetched main's tip, and for every path
  the reviewed lane changed against its base (`git merge-base <reviewed> 87e98a58`), main's tip must hold exactly the
  reviewed head's file (or lack it where the lane deleted it): a later revert refuses `MERGE_REVERTED_ON_MAIN`. A
  true merge (two or more parents) must have exactly two, the second being the reviewed head
  (`MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD`); a squash must have the reviewed head's tree. Fetch main right before
  the merge close.
- **Readbacks carry a deployment id and a capture time.** Each production readback row (merge, secret-commit,
  routing) is `{source_repo, source_branch, deployment_commit, image_sha256, deployment_id, captured_at}`:
  `deployment_id` is the Railway deployment's UUID; `captured_at` (canonical spelling) must be after the step's
  UNKNOWN record, at most 30 minutes old and not more than 60 s in the future (`READBACK_NOT_FRESH`). Each PASS
  records its rows' deployment ids. Per step, from its action text: merge redeploys nothing (a squash on main; the
  four services follow the production branch), so it only records; secret-commit ("record new rollback deployment
  IDs") and routing ("Redeploy CURRENT deployments") redeploy, so a row set equal to one an earlier readback step
  recorded refuses `READBACK_REPLAYED:<step>`. [Round 8: replaced by a per-service rule, see below.] Take every
  readback fresh after the step's own actions.
- **Guard pre-checks are fresh.** The Compliance guard and commission guard evidence carry `captured_at` (canonical):
  after the run's last record (the previous step's close), at most 30 minutes old, not more than 60 s ahead
  (`GUARD_NOT_FRESH`, the step is not begun). A guard without a valid `captured_at` is malformed guard evidence
  (fatal, STOP). (Round 8: "valid" includes a real date-time: `2026-02-30T10:00:00Z` is malformed, hence fatal.)
- **NOT done, needs Andre (R7-Q1): zero-staged freshness.** [APPLIED in round 9: secret-provision's evidence is
  exactly `{"environment_staged_changes": 0, "captured_at": <instant>}`, captured after the last record and within
  30 minutes.] secret-provision's `{"environment_staged_changes": 0}`
  still has no capture time: adding `captured_at` there changes the fixture of the main test
  `test_sitting_runner.Runner.test_writer_step_argv_and_proof`. The patch is prepared, not applied.
- **Timestamps.** Every string in evidence that Python reads as an aware instant must be written in the canonical
  grammar, whatever its length (no length limit any more); capacity `measured_at` must match it too
  (`CAPACITY_MEASURED_AT_NOT_CANONICAL`).
- **Image source.** A `__pycache__` entry, a symlinked directory or an empty directory under the image source
  directories refuses `IMAGE_SOURCE_DRIFT:PYCACHE` / `:SYMLINKED_DIR` / `:EMPTY_DIR` (Docker's COPY would copy them).
- **Small items.** The writer accepts only the whole `railway --version` output `railway 5.71.0` (one trailing
  newline at most). Commission `log_records` at most 16 (a fresh seed commission with the f5fa44b6 code writes 2,
  then 3). Report delivery lowercases the recipient's domain and drops one trailing dot before the single-send
  identity and the wire `to`.

## Round 8 (2026-12-21, coordinator brief round 8; red team #8 of 246926d0)

The threat model above is unchanged. What changed, exactly as the code does it (not run against Railway or a real
keychain; the founder ledger was tested with synthetic files only):

- **Founder approval ledger (redesign; replaces every quote rule above).** [REPLACED in round 9 by the typed
  fingerprint confirmation; the ledger code and file reference are gone. Kept for history.] No quote text, date or note file is read
  any more. The only source of founder authority is the append-only JSON-lines file
  `/home/claude/notes/founder-approvals.jsonl`, written only by the coordinator after Andre confirms. Each line is
  exactly `{"id": "FA-YYYYMMDD-HHMM-n", "at": "<canonical instant>", "quote": "<Andre verbatim>", "covers":
  ["D01-...", ...], "channel": "voice"|"text"}`. A RESOLVED decision's `founder_approval` is a non-empty list of
  distinct `{"ledger_id": "FA-..."}` (D01-D13 and D15: `FA-20261221-1045-1`; D07 also `FA-20261211-2035-1`). Where
  the ledger file is present, every named id must exist in it (`DECISIONS_FOUNDER_LEDGER_ID_UNKNOWN:<decision>`) and
  its entry must list the decision id in `covers` (`DECISIONS_FOUNDER_LEDGER_NOT_COVERED:<decision>`); nothing else
  counts. The ledger parses strictly or refuses as a whole (`FOUNDER_LEDGER_*`, so every freeze and begin refuses):
  at most 1,000,000 bytes, UTF-8, LF line ends only and a final LF (a torn last line refuses), no empty line, no bad
  or control character in a line or in a decoded string, each line one JSON object with exactly those five keys (no
  duplicate key, no NaN), ids unique, the id's `YYYYMMDD-HHMM` equal to the date and hh:mm of `at` as written, `at`
  in the canonical grammar (`YYYY-MM-DDTHH:MM:SS[.ffffff]` plus `Z` or `+HH:MM`), a real date-time between
  2026-07-01 and now, `quote` 12 to 4000 characters, `covers` a non-empty list of distinct decision ids, `channel`
  `voice` or `text`. A symlink or a non-regular file refuses `FOUNDER_LEDGER_UNREADABLE`. Where the file is absent
  (for example on the sitting Mac), the ledger check is skipped: the decisions step's note says
  `founder ledger not present on this machine: founder approval check SKIPPED` and freeze_plan prints
  `"founder_ledger": "ABSENT_CHECK_SKIPPED"` (documented residual, as in round 5).
- **Unpinned plan.** `freeze_plan.py` refuses `REVIEWED_HEAD_REQUIRED` without `--reviewed-head <40 hex>` (nothing
  written). The runner refuses `PLAN_REVIEWED_HEAD_NOT_PINNED` for a plan without `reviewed_head_commit` at `init`
  and at `begin` of decisions, production-branch-repoint and merge, so no production write can happen with such a
  plan. [Round 9: R8-Q1 applied: the plan loader refuses an unpinned plan for every command.]
- **Production readback per service (redesign).** Each step must show a NEW deployment for every service it
  (re)deploys, decided from its action text: merge none (record only); secret-commit every repo-sourced service in
  its staged set (the services the writer's names are on); routing detection, orchestrator, stripe-gateway and the
  Ledger. "New" means the row's `deployment_id` was never recorded for that same service by any earlier step of the
  run (`READBACK_REPLAYED:<service>:<earlier step>`; round 9: never recorded for ANY service). A service the step
  does not redeploy may keep its earlier id (round 9: only its own). In
  every readback the deployment ids are distinct across services (`READBACK_DEPLOYMENT_IDS_NOT_DISTINCT`). Routing's
  Ledger row is now `{source: "image", image_sha256: <owner digest>, deployment_id, captured_at}`, fresh like the
  others; the routing PASS records the Ledger's id too. The PASS notes name exactly the services whose new deployment
  ids were checked.
- **Capacity.** Any store whose `one_client_growth_bytes` is 0 or null refuses `CAPACITY_HOLD` (admission stays
  closed); a store with `source_bytes` 0 still refuses `CAPACITY_EMPTY_MEASUREMENT`. [N24, Andre 2026-12-24: replaced. Before opening there
  is no client, so growth is not asked for and a growth in the file is refused, `CAPACITY_HOLD:<store>:GROWTH_IS_NOT_MEASURED_HERE`.]
- **Guard fatal facts in malformed evidence.** At begin of secret-commit and compliance-commission, guard evidence that
  strict JSON parsing refuses (duplicate key, bad character, NaN, invalid UTF-8, truncated) is still scanned for the
  fatal facts: leniently parsed for this check only (every occurrence of a key), or as raw text if even that fails. A
  `railway_config_apply_used` that is not the JSON `false`, a `stopped_at` other than `config.load` or a
  `deployment_status` other than CRASHED/FAILED/REMOVED halts the run (`RAILWAY_CONFIG_APPLY_USED` /
  `COMPLIANCE_STARTED_PAST_CONFIG_LOAD`). Without a fatal fact the strict refusal stays a plain refusal (run open).
  A guard `captured_at` of the right shape that is not a real instant is malformed: fatal.
  [Round 25, Andre 2026-12-25 08:06 PT: only after you typed the phrase that is asked for; see "The Compliance guard".]
  [Round 22, approved by Andre 2026-12-24] A guard whose ONLY fault is a Compliance deployment that is still starting (`deployment_status` BUILDING, DEPLOYING,
  INITIALIZING, QUEUED or WAITING; `stopped_at` is `""`, it stopped nowhere yet) refuses plainly, `COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN`: nothing is
  begun and the run goes on. Wait until it has crashed at `config.load`, then read the guard and the export again. [Round 26: a damaged or wrongly formed file is scanned for nothing any more, it
  is refused. Which row is good, waits, is asked back or is no row: the table in "The Compliance guard".]
- **`stop` completes a half-written halt.** If a halt wrote the STOP record but not the FAIL of an open step (full
  disk, crash, power loss between them), `stop` writes the missing FAIL (also over an anchored FAIL intent whose
  record never landed), then removes crash-leftover temporary files of the runner's own name pattern
  (`.tmp-<32 hex>`, `.tmp-writer-<16 hex>`); `status` then shows the chain VALID and `stopped: true`. A failed halt
  names the write that failed: `...:STOP_RECORD_UNWRITTEN:<error>` or `...:FAIL_RECORD_UNWRITTEN:<step>:<error>`.
- **begin reports a committed PASS.** decisions and secret-provision close inside `begin`; an error after their PASS
  record is committed refuses `PASS_COMMITTED_THEN_<error type>` (exit 2), as `close` does. The step is PASS.
- **Typed confirmation.** A line the terminal cannot decode is `NOT_APPROVED`: the step stays open. [Round 27] Any answer but the exact words counts as no. A "no" is never wrong: if something on the screen is not as it
  should be, or if you are not sure, change nothing on Railway and contact the coordinator.
- **freeze_plan reads its inputs once.** The plan's phases, decisions and `input_sha256` pins come from one read of
  each gate5 file.
- **Small items.** The writer reads `railway` CLI stdout in a stream and refuses past 2,000,000 bytes before holding
  more (the call's group is killed). Report delivery: the recipient's local part is case-folded too (founder
  default; RFC 5321 would allow a case-sensitive local part), must be a dot-atom, and the domain must match
  freeze_plan's host-name grammar with a letter in the last label. `writer_binding.py` writes no bytecode and
  refuses a non-object or deeply nested input with `BINDING_REFUSED` (exit 2). An ISO week-date instant
  (`2026-W51-1T10:00:00Z`) in evidence refuses `EVIDENCE_TIMESTAMP_NOT_CANONICAL`.
- **Still not done, needs Andre:** R6-Q1 (latch), R7-Q1 (zero-staged freshness), R8-Q1 (unpinned plan refused by
  the plan loader); R6-Q2 (writer-state HMAC) as before. [Round 9: R6-Q1, R7-Q1 and R8-Q1 applied; R6-Q2 an
  accepted limit.]

## Round 9 (2026-12-21, coordinator brief round 9; red team #9 of dc96dca0; Andre's approvals 19:21-19:22 PT)

The threat model above is unchanged (R6-Q2 is now listed there as an accepted limit). What changed, exactly as the
code does it (not run against Railway or a real keychain):

- **Founder approval is typed at the sitting (REDESIGN C, R9-Q1).** The coordinator ledger and every
  `founder_approval` field are gone; nothing written by Claude unlocks a step. At `begin decisions`, after the
  `BEGIN decisions <head>` confirmation, the runner prints EVERY entry of `open_decisions.json`: `id`, `status`,
  `blocks` and `fp`, where `fp` is the first 8 hex digits of the sha256 of the entry's canonical JSON (the whole
  entry: keys sorted, separators `,` and `:`, ASCII escapes, one trailing newline). Andre must check the whole printed
  list, including what each entry blocks and the entries that are NOT resolved, before typing. Then, one prompt per
  RESOLVED entry in file order, Andre types that entry's fp on the sitting Mac (a real terminal is required:
  `TERMINAL_REQUIRED`; a line the terminal cannot decode, end of input, or any wrong fp is `NOT_APPROVED`: nothing is
  recorded and the step stays not begun). Any change to an entry (status, blocks, question, resolution, decided_by)
  changes its fp. A PASS `close decisions` by hand (after a crash left the step UNKNOWN) asks for every fp again.
  [Round 10: one prompt per entry WHATEVER its status, not only RESOLVED ones; see the round-10 section.]
- **The decision set is pinned.** The decisions PASS record (HMAC'd) stores the typed fps (`founder_typed_fp`), the
  sha256 of the canonical whole decisions object and every entry's `[id, status, blocks]` in file order. [Round 10,
  wording corrected (rt-inquisitor C2): a change to open_decisions.json on disk refuses
  `CODE_DRIFT:open_decisions.json` at the next `begin`/`close`, from `init` on (the file is in the run manifest's code
  list, verified first). `DECISIONS_CHANGED` is a second check after the decisions PASS: every later `begin` and
  `close` recomputes the set from the plan-pinned bytes (the file's sha256 must also equal the plan's `input_sha256`)
  and refuses `DECISIONS_CHANGED` if it differs from the recorded one; with the manifest check first, it fires only
  if those pins disagree.] The decisions note names every entry that is not RESOLVED, by status, with the steps it
  blocks.
- **One parser and one rule set for the decisions file (freeze and runner).** Strict JSON (UTF-8, no duplicate key,
  no NaN/Infinity, no bad character, depth limit; `DECISIONS_<reason>`); closed keys: top level `decisions` plus
  optional `schema`, `status`, `rule`; each entry `id`, `status`, `blocks` plus optional `question`, `resolution`,
  `decided_by` (an entry with any other key, e.g. the old `founder_approval`, refuses `DECISIONS_SCHEMA`); ids unique
  (`DECISIONS_DUPLICATE_ID:<id>`); `blocks` distinct real step names or prefixes; a DEFERRED or
  FOUNDER_CONFIRMATION_REQUIRED entry with empty `blocks` refuses `DECISIONS_BLOCKS_EMPTY:<id>`. freeze_plan and the
  decisions step also require the id grammar `Dnn-words` (`DECISIONS_ID:<id>`). A decisions file the runner would
  refuse is never frozen. freeze_plan no longer prints a `founder_ledger` field.
- **Approved main-test changes applied (R6-Q1, R7-Q1, R8-Q1).** R6-Q1: secret-provision and compliance-commission
  can start at most once per Railway target in any run: a key-store item keyed by step, project id and environment
  id is written after the UNKNOWN record and before the action (a failure to write it is FAIL + STOP) [Round 18: written
  before the record; a failure begins nothing]; a second begin
  refuses `ONE_TIME_STEP_ALREADY_STARTED` before anything is begun. R7-Q1: see the round-7 item above. R8-Q1: the
  plan loader refuses an unpinned plan (`PLAN_REVIEWED_HEAD_NOT_PINNED`) for every command.
- **Readback ids across services.** A service the step (re)deploys must show a `deployment_id` never recorded for ANY
  service at any earlier step (`READBACK_REPLAYED:<service>:<earlier step>`); a service that keeps its id may keep
  only its OWN earlier id (`READBACK_ID_OF_OTHER_SERVICE:<service>:<other service>`); ids stay distinct within one
  readback.
- **Guard evidence: anything that could hide a fatal fact halts.** At begin of secret-commit and
  compliance-commission the whole guard evaluation (strict parse, fatal scan, lenient parse, raw scan, shape check,
  reading the evidence identity) is wrapped: any unexpected error halts (`GUARD_EVIDENCE_MALFORMED`) [Round 20 and Q-b: a plain refusal]. For evidence
  that strict JSON refuses, the fatal scan decodes UTF-8, else UTF-32 or UTF-16 with a byte-order mark; bytes that
  decode under none of them, or text holding a NUL (UTF-16/32 without a byte-order mark), halt with the fatal fact
  they show or `GUARD_EVIDENCE_UNDECODABLE`. A `stopped_at` or `deployment_status` that is not a string (a list, an
  object) is fatal. In a file cut off at its end only an exact prefix of an allowed value is spared (`false`,
  `"config.load"`, `"CRASHED"`, `"FAILED"`, `"REMOVED"`); `"SUCCESS`, `"RUNNING` or `"BUILDIN` at the end halt. Text
  that does not parse even leniently and holds a backslash-u escape halts (an escaped key would hide). File-level
  refusals before reading (missing, not a regular file, too large) and strict refusals whose text cannot carry a
  fatal fact leave the run open. [Round 10: "cannot carry a fatal fact" now means: names no guard key at all; see the
  round-10 section.] [Round 22, Q-b, Andre 2026-12-24 13:51 PT: a value of another type, one of a deployment that is starting and one a line end cuts off
  halt nothing; the file is refused, see "The Compliance guard" under Round 22.] [Round 25, Andre 2026-12-25 08:06 PT: nothing in a guard file ends the run by itself: only after you typed the phrase that is asked for, and a file that is no text never does; see "The Compliance guard".] [Round 26: such a file is refused before anything of it is looked at, shown or asked about.]
- **`stop` finishes a revoke that could not be written.** A halt that revokes a PASS now names it in the STOP record
  (`facts.revoke`). `stop` FAILs every step whose latest record is a PASS that a chained STOP record names, or whose
  evidence the cross-run registry does not show claimed by this run and step with the marker covered by the
  registry's key-store anchor (a marker one past the anchor is a claim that did not complete; when the registry cannot be read: only
  the last PASS-with-evidence before any STOP/FAIL). Note: a crash between a PASS commit and its claim gives the same
  picture, so `stop` revokes that PASS too. `stop` then re-claims the evidence of every committed record (best effort;
  its output says `evidence_claims`) and prints the revoked steps.
- **STOP written at the seq of a lost intent.** If a live record's intent was anchored, its link failed and the key
  store went down with it, the halt's STOP record lands unanchored at the SAME seq. It now loads as an unanchored STOP
  (the run is stopped; `status` shows it); `stop` anchors it and writes the FAILs (before: `CHAIN_HEAD_MISMATCH` for
  ever).
- **Report mailbox.** The domain's last label must contain a letter (`client@example.1-2` refuses).
- **Residual (documented):** a STOP file seen while a PASS record was written, where neither the STOP record nor the
  revoking FAIL could be written and the evidence claim succeeded, leaves no durable trace of the revoke: `stop` then
  keeps that PASS.

### Round 9b (R9-Q2, coordinator 2026-12-21)

- **The full decision text is on screen.** Before the summary listing and the prompts, `begin decisions` (and a PASS
  `close decisions` by hand) prints every entry in full: id, status, the steps it blocks, then its whole `question`,
  `resolution` and `decided_by` text (wrapped at 100 columns, line breaks only at spaces), then `fp:`. Read each
  block before typing; the fp is computed over exactly those characters (plus id, status and blocks). [Round 10
  (rt-gremlin, rt-nemesis, rt-inquisitor C10): that sentence was not exact (trailing spaces and an empty text were not
  visible; a word longer than the width made a 148-column line). Replaced by the framed screen and text form rule in
  the round-10 section.]
- **Text is printable ASCII only.** `question`, `resolution` and `decided_by` may hold only characters 0x20-0x7e
  (no control character, tab, newline, bidi, zero-width or other non-ASCII character); otherwise freeze_plan and the
  runner refuse `DECISIONS_TEXT_CHARACTER:<id>`. Only grammar-checked ids are printed (`DECISIONS_ID:<id>`).

## Round 10 (2026-12-21, coordinator brief round 10; red team #10 of 3fa06c7a; Andre approved 20:28 PT "I approve all of the recommendations")

What changed, exactly as the code does it (not run against Railway or a real keychain). The threat model is unchanged.

### Two run kinds: the sitting run and the admission run

The runner still knows all 25 steps (`STEPS`), but a run has a KIND, fixed by its frozen plan (`kind` in the plan)
and recorded in the run manifest (schema `gate5-run-manifest-v4`: `kind`, `sitting1`). A plan of one kind never
opens a run of the other (`PLAN_KIND_NOT_RUN_KIND`).

- **Sitting run (sitting 1), `freeze_plan --kind sitting` (the default; `--reviewed-head` required).** Every step
  but admission, in the usual order: 24 steps. When all 24 are PASS the run is `SITTING1_COMPLETE`: the close that
  completes it prints `"run": "SITTING1_COMPLETE"` and `status` shows `"run": "SITTING1_COMPLETE"`. Nothing more can
  be begun in it; `begin admission` refuses `ADMISSION_NOT_IN_SITTING1:USE_AN_ADMISSION_RUN` (before any decisions
  check). D14/D16 (which block only admission) do not affect sitting 1. Everything else of the one-time latch,
  evidence registry and STOP design is unchanged.
- **Admission run, `freeze_plan --kind admission` (no `--reviewed-head`: `REVIEWED_HEAD_NOT_FOR_ADMISSION`).** Frozen
  from a fresh export of production AFTER sitting 1: the 7 existing services plus the 5 new ones (compliance,
  coordinator, observer, backup-trigger, client-portal) and the 4 owner volumes plus the 3 new ones
  (`EXISTING_SERVICE_SET` / `VOLUME_OWNERS` otherwise); same closed schema and value rules as the sitting baseline
  (the owner start-command check D03 is for the sitting plan only). [Round 12: the sitting plan is now frozen from the
  same 12/7 production; the admission export must also show each admin role on its plan start command.] The plan pins its own inputs, the then-current
  `open_decisions.json` included; it has no phases. Created only by
  `sitting_runner.py init --run <new empty private run dir> --plan <admission plan> --sitting1 <sitting-1 run dir>`
  (`begin` on an uninitialised admission run refuses `ADMISSION_RUN_INIT_REQUIRED`; a sitting plan refuses
  `--sitting1`: `SITTING1_ONLY_FOR_ADMISSION_RUN`). At init, at EVERY later `begin` and `close --result PASS`, and
  (round 11) again at every PASS or UNKNOWN record AFTER the typed confirmations (not at `close --result FAIL` or
  `stop`, which must always work; see round 11 below) the sitting-1 run is read under its shared lock and verified: its manifest HMAC and whole record
  chain (HMACs, links, key-store anchors) verify; kind sitting (`SITTING1_NOT_A_SITTING_RUN`); chain committed, no
  STOP record, no STOP file, no stop marker, no key-store STOP latch (`SITTING1_STOPPED`); all 24 steps PASS
  (`SITTING1_NOT_COMPLETE`); the same Railway target: project, environment, the ids of the 7 existing services and 4
  owner volumes, and for the new ones the ids its new-resources step recorded (`SITTING1_TARGET_MISMATCH`; round 12:
  sitting 1's own target already holds all 12 and 7, and the recorded ids are the adopted ones). The
  manifest binds the sitting-1 run directory, run id, directory anchor id and final chain head (seq and sha256); any
  later difference refuses `SITTING1_CHANGED`. It is not a continuation: no one-time step is in it, and nothing in
  it writes to production (admission's own attestation aside).
  Steps, each needing the one before: `baseline` (the fresh export, checked against the admission plan like the
  sitting baseline, AND captured after this step's UNKNOWN record, at most 30 minutes old: `BASELINE_NOT_FRESH`),
  `decisions` (Andre types the fp of EVERY entry of the then-current file; before anything is begun, and again at the
  PASS, no entry may still block admission: `ADMISSION_BLOCKED_BY_DECISIONS:<ids>`), `capacity` (measured after its
  begin, see below), `admission` (the existing attestation, explicit founder GO included; round 11b: plus `admission_run_id`). When all four are PASS,
  `status` shows `"run": "ADMISSION_RUN_COMPLETE"`.

```sh
python3 -I -B -P deploy/gate5/freeze_plan.py /absolute/private/post-sitting-baseline.json /absolute/private/admission-plan.json --kind admission --sitting1 /absolute/private/run-dir
python3 -I -B -P deploy/gate5/sitting_runner.py init --run /absolute/private/admission-run --plan /absolute/private/admission-plan.json --sitting1 /absolute/private/run-dir
python3 -I -B -P deploy/gate5/sitting_runner.py begin baseline --run /absolute/private/admission-run --plan /absolute/private/admission-plan.json
```

### Fixes

- **Every decision is typed (B1; rt-counterfeit vacuous-success-condition:1859).** At the decisions step (both run
  kinds) Andre types the fp of EVERY entry, one prompt each in file order, whatever its status (the prompt names the
  status). A file with zero entries refuses `DECISIONS_EMPTY` (freeze and runner). The note names every entry with
  its status, and what each unresolved one still blocks; the record's `founder_typed_fp` holds every entry.
- **Framed decision screen (B2; rt-puppeteer untrusted-content-unseparated:1659; rt-gremlin, rt-nemesis :1660;
  rt-inquisitor C10).** Each entry prints as: a line of 100 `=`; `decision <id>`; `status <status>`; `blocks:` and
  the blocked steps; for each of question, resolution, decided_by present: `<field>:` and its text; `fp: <fp>`. Every
  line that comes from the file's text or the blocks list starts with `  | `, which no header line does, and no line
  is longer than 100 columns. freeze_plan and the runner refuse a text (`DECISIONS_TEXT_FORM:<id>:<field>`) that is
  empty, has a leading, trailing or double space, holds a word longer than 96 characters, or contains (any letter
  case) `fp:`, a run of three `=`, `decision ` at its start or after a space, or `question:`, `resolution:`,
  `decided_by:`. So the screen shows each text exactly: the field's `  | ` lines, prefix removed, joined with one space
  each, are the field's text. The fp is the first 8 hex digits of sha256 of the canonical JSON of the WHOLE entry
  (id, status, blocks and these texts). The live file already complies (no entry, hence no fp, changed).
- **Capacity fresh (B3; rt-revenant stale-state-accepted:1889).** `measured_at` must be after capacity's UNKNOWN
  record, at most 30 minutes before now and at most 60 s ahead (`CAPACITY_NOT_FRESH`; checked after the HOLD checks).
  [Round 11: more than 60 s ahead is refused earlier by capacity_report (`CAPACITY_FRESH_MEASUREMENT_REQUIRED`); up to
  60 s ahead passes both checks.]
- **Baseline captured after begin (B4; rt-revenant stale-state-accepted:2217).** In both run kinds the export's
  `captured_at` must be after the baseline step's UNKNOWN record, at most 30 minutes before now and at most 60 s
  ahead (fresh_capture: `BASELINE_NOT_FRESH`), besides the 2-hour age check (which now allows the same 60 s of
  clock skew). So a new run never checks production as it was before an earlier run's writes. Round 10b: applied to
  the sitting run with R10-Q1 (Andre approved 2026-12-21 21:26 PT); take the export AFTER `begin baseline`.
- **freeze_plan refusals escaped (B5; rt-gremlin malformed-input-accepted:547).** `FREEZE_REFUSED:` text goes
  through the same escaping as the runner (`safe_text`: no newline, carriage return or other non-printable character
  reaches the terminal).
- **Health readbacks fresh (B7; rt-revenant stale-state-accepted:1932, info).** owner-activation for ledger, legal,
  compliance, finance and control-activation close evidence now carries `captured_at` (after the step's UNKNOWN
  record, 30 minutes: `HEALTH_NOT_FRESH`): those fields are a point-in-time readback taken after the step's deploy. [Round 30: the logs of the supervisors took their place.]
  owner-activation:seo too (round 10b, R10-Q2, Andre approved 2026-12-21 21:26 PT).
  The COMMISSIONED_CLOSED object is NOT given a capture time: it is the output of the one-shot commission program
  itself (the action, latched once per target by R6-Q1), not a readback of a state that could be read earlier; its
  `start_command_readback: null` is a readback, but a capture time there would also change main test
  `test_evidence_verifiers` (not proposed).
- **Guard: a named guard key in unparsable evidence halts (rt-inquisitor C6 guard_single_quoted).** When guard
  evidence does not parse strictly and no fatal fact is read from it, but its decoded text names ANY guard key
  (`captured_at`, `compliance_deployments`, `compliance_variable_names`, `deployment_status`,
  `railway_config_apply_used`, `staged_on_compliance`, `stopped_at`, `unrelated_staged_changes`) in any quoting,
  letter case or separator (compared lower-cased with everything but letters and digits removed), the run halts
  (`GUARD_EVIDENCE_MALFORMED`). Only unparsable text that names no guard key (and file-level refusals before reading)
  leaves the run open. [Round 19: `captured_at` and `unrelated_staged_changes` no longer count: exports and readbacks have them.]
  [Round 22, Q-b, Andre 2026-12-24 13:51 PT: a guard key in damaged text ends nothing by itself; a fatal fact that can be read there does.] [Round 26: nothing in damaged text ends or asks anything: it is refused; see "The Compliance guard".]
- **Wording.** decisions: `CODE_DRIFT:open_decisions.json` vs `DECISIONS_CHANGED` (see the bracket in round 9); the
  freeze command now shows `--reviewed-head`; the secret-provision example shows `captured_at`; the R6-Q1 one-time
  latch is described in the Writer bullet.

### Round 10b (Andre approved R10-Q1 and R10-Q2, typed, 2026-12-21 21:26 PT)

Both prepared patches applied unchanged (main test `test_sitting_runner.py`: `test_baseline_pass_prints_no_ids` closes
a copy of its export captured after begin; `test_seo_activation_requires_kill_switch` begins owner-activation:seo
first and gives its evidence `captured_at`). Operator consequence: export the baseline after `begin baseline`, and
make every readback after the begin of its step, then close within 30 minutes. [Round 30: that test still gives the old form of the file, straight to the check; no close takes it.]

### Round 11 (brief gate5-runner2-round11.md; red team #11)

- **Sitting-1 binding at commit (rt-revenant, rt-blackout, rt-splitsecond).** Every PASS or UNKNOWN record of an
  admission run (the begin of each step, the PASS of `decisions` inside its begin, the PASS of every close) reads and
  verifies the sitting-1 run again, AFTER every typed confirmation, and holds sitting 1's shared run lock from that
  check through the record's link. A stopped, changed, incomplete, unreadable or foreign sitting 1 refuses there,
  before anything is anchored (`SITTING1_STOPPED`, `SITTING1_CHANGED`, ...); a close leaves its step open, and the
  PASS of `decisions` inside its begin ends that step FAIL + STOP like any error after its UNKNOWN record. While the
  lock is held, `stop` on sitting 1 cannot take sitting 1's lock (it waits up to 1 s, then refuses `RUN_LOCKED`: run
  it again); if a command on sitting 1 holds sitting 1's lock longer than the
  wait (3 s), the admission command refuses `SITTING1_LOCKED` (nothing recorded; retry). Residual: a plain STOP file written into the sitting-1
  directory in the instant between that check and the link (no lock covers creating a file) is seen by the next
  command, not by this record.
- **Order and unreadable sitting 1 (rt-blackout info).** `begin` and `close --result PASS` of an admission run make
  their own STOP file durable (halt) BEFORE they read sitting 1. A sitting-1 run directory that cannot be read
  (OSError) refuses `SITTING1_UNREADABLE`; `close --result FAIL` and `stop` of the admission run do not read sitting 1.
- **status of an admission run (rt-counterfeit info).** `status` also reads and verifies the sitting-1 binding
  (read-only, under sitting 1's shared lock) and shows `"sitting1": "VALID"`, `"BINDING_BROKEN:<code>"` (then
  `stopped: true`, no `run` line, exit 2) or `"BUSY"` (sitting 1 locked longer than the wait: exit 3, retry).
- **Legal heartbeat (railway.md step E.2; rt-counterfeit high).** The documented start command reads Legal's
  top-level `status` only (the first key of legal's compact `/health` JSON), never a nested `status` (`link_tags`),
  and the top-level `warnings` list at the end of the body. Test: devtools/gate5_tests/test_gate5_runner2_round11.py
  runs the exact documented command with a fake curl against bodies built by legal-py's own `LegalService.health()`.
- **Small.** capacity_report inside the runner allows 60 s ahead (see the round-10 capacity bullet);
  canonical_instant zero-pads the year; a guard key written with JSON escapes (`\u005f`) counts as named
  (`GUARD_EVIDENCE_MALFORMED` when it does not parse strictly; [Round 22, Q-b, Andre 2026-12-24 13:51 PT: no longer]); decision ids at most 40 characters and 5 words after
  `Dnn` (`DECISIONS_ID:<id>`); stale text corrected.

### Round 11b (Andre approved PENDING A and B, typed, 2026-12-22 00:02 PT, "Yes")

- **Sitting 1 is one session (D12 updated).** Sitting 1 runs in one continuous session, starting in the morning,
  from baseline through schedule-activation, with short breaks only: no part 1, no later session. D12's resolution
  text is Andre's 2026-12-22 text (status, question and blocks unchanged; decided_by adds "; updated Andre
  2026-12-22"), so D12's fp changed from `086fbcf5` to `c85de027`: Andre types the new one at the decisions step.
- **No fresh-run recovery.** If `BASELINE_STALE` appears (more than 6 hours between the baseline PASS and
  closed-configuration), there is no fresh-run recovery once production-branch-repoint has passed (its readback is
  single-use evidence): stop and contact the coordinator. The runner's closed-configuration action text says so.
- **Deadline.** Control-activation and schedule-activation must finish by 60 minutes before the recorded first due:
  02:00 PST (03:00 PDT) on the next Los Angeles morning. The closed-configuration PASS prints
  `control_schedule_activation_deadline` (`utc` and `america_los_angeles`, e.g. `2026-12-22T10:00:00Z` /
  `2026-12-22 02:00 PST`), and `status` of a sitting run shows it once closed-configuration is PASS. After it,
  control-activation refuses `FIRST_DUE_TOO_SOON` / `FIRST_DUE_IN_PAST` and no runner path finishes Gate 5.
- **One admission attestation per admission run (B).** Any number of admission runs may bind one sitting 1. `begin
  admission` prints `admission_run_id` (the admission run's id); the admission close evidence must carry it:
  `{"result": "PASS", "checked": [...], "admission_run_id": "<that id>"}` (`ADMISSION_RUN_ID_REQUIRED`,
  `ADMISSION_RUN_ID_NOT_THIS_RUN`). Each admission run's attestation is then its own evidence, so a marker left by a
  failed claim in one admission run never blocks the next one.

### Round 12 (brief gate5-runner2-round12.md; Andre approved "the true fix" 00:46 PT and path A 00:51 PT)

Built this round (no main-test change needed):
- **One export model (B1; rt-gremlin validation-inconsistent:freeze_plan.py:313).** freeze_plan and the runner's
  baseline check read the export only through `freeze_plan.export_model`. Every view the export repeats must agree:
  a non-empty `environment.services` lists exactly `services[]` (ids and names); a volume's `mountedOn` names a
  service of the export with that id (`VOLUME_ATTACHMENT`); each service's `config.volumeMounts`, its `volumes` list
  and the `environment.volumes` mounted on it are the same ids at the same paths. Otherwise
  `BASELINE_INCONSISTENT:<what>`. [R12-Q3, Andre approved 2026-12-22 04:32 PT: `environment.services` is REQUIRED
  and must list exactly `services[]`; an empty or missing list refuses.]
- **Expectations from the plan (B2; rt-nemesis business-logic-abuse:freeze_plan.py:324).** Mount paths come from
  topology_plan.json (`/volume` for coordinator and observer, `/data` for the rest). The admin start commands come
  from the same contract that phase_templates stages (`/opt/venv/bin/python -I -B
  /opt/zbm-maintenance/admin_launcher.py <role>`). In an admission export, each admin role must run exactly its
  plan command (`START_COMMAND_NOT_PLAN:<role>`), and each volume must be at its plan path (`VOLUME_FACTS:<owner>`).
  Optional deploy settings seen in production are accepted with exact types: `healthcheckPath`, `requiredMountPath`,
  `drainingSeconds`, `overlapSeconds`, `cpu`, `memoryBytes`.
- **finance data dir (true fix).** closed-configuration now stages `FIN_DATA_DIR=/data/finance`, the name finance-py
  reads. Before, phase_templates staged `FINANCE_DATA_DIR`, which nothing reads; production has that inert name since
  Nov 22.
- **status** prints `run` only when the registry is VALID and, for an admission run, the sitting-1 binding is VALID.
- **SITTING1_LOCKED at the decisions PASS inside begin** is a plain refusal
  (`SITTING1_LOCKED:decisions_LEFT_OPEN:RETRY_WITH_CLOSE_PASS`): decisions stays UNKNOWN, and
  `close decisions --result PASS` asks for the fps again.
- **BASELINE_STALE** now refuses with `BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY`.
- **Heartbeat (railway.md E.2):** if compliance's or finance's `/health` reports `"log_write_fault":true`, neither
  ping is sent.

Path A (built after R12-Q1, approved 01:42 PT, and R12-Q2, approved 01:49 PT, both main-test fixture edits):
- **Sitting plan from production as it is.** Both kinds freeze from all 12 services and 7 volumes. Every service and
  volume id is pinned in the plan; the only open slots are the first due, the portal digest and the portal domain.
  The sitting kind keeps D03 (no owner start command). An admin role's start command may be absent or exactly the
  plan's.
- **new-resources = ADOPT.** Nothing is created, deleted or staged. After `begin new-resources`, export production
  (the same export as the baseline) and close with that export. It must show:
  - every service and volume id equal to the plan's, and every volume attached to its role (`ADOPT_NOT_PLAN_TARGET`);
  - volumes at the plan's mount paths, 5000 MB, us-west2;
  - client-portal empty (D01: `ADOPT_PORTAL_NOT_EMPTY`);
  - no staged changes.
  The adopted ids are recorded and read by the writer binding check and by the admission binding.
- **closed-configuration = CONVERGE.**
  - `begin` needs a fresh production export (after the last record). It prints `pre_check` = `converge diff`: per role
    the source image if it differs, the readable settings that differ (start command, restart policy, draining,
    overlap), every target variable (all staged again: the Nov 22 staging is not trusted), and `delete`: data-path
    variables the target does not set (today finance `FINANCE_DATA_DIR`). [Round 17 correction (five attackers :2287,
    :2535): `delete` was every name not in the expected state, and other drift was not shown. Now the table is the full
    comparison's own differences, and any difference the frozen operations do not remove refuses; see Round 17.]
  - Stage exactly that diff; commit.
  - The close evidence adds `converged_export`, a fresh export after the commit. Every role must match the target (no
    source or setting difference, every target variable name present, no retired name), else
    `CONVERGE_INCOMPLETE:<role>:<what>`.
  - The D12 first due is recomputed for THIS close.
  - BASELINE_STALE (6 h) is checked first, at begin and before and after the close confirmation.
- **Writer binding:** writer_binding's new-role ids must equal the baseline's (`NEW_IDS_NOT_ADOPTED`).
- **Steps from secret-provision on:** unchanged.

### Round 13 (brief gate5-runner2-round13.md; Andre "true fix" 00:46 PT and path A 00:51 PT; DRAFT)

**The four backup and alert secrets: where they are entered (the one place).** At `begin secret-provision`, the
writer asks for each of these that production does not have, and creates it:
- coordinator `BACKUP_RESTIC_PASSWORD` (32 to 128 characters), `BACKUP_B2_KEY_ID` (at least 10), `BACKUP_B2_APPLICATION_KEY` (at least 20)
  (each is also copied to ledger, legal, compliance, finance and seo);
- observer `BACKUP_RESEND_API_KEY` (at least 32 characters).

How to enter them:
- Type each from the password manager, twice, at the hidden prompt `<service>.<NAME> NEW value from the password
  manager (hidden)`. Do not enter them anywhere else: not in the Railway dashboard before the sitting, and not in a
  chat.
- [Round 23] After the first of the two entries the screen says how many characters were read. Compare that number with the length of the value in
  the password manager: a copy can be cut, or carry a character nobody sees, and then both entries are wrong in the same way. If the numbers differ, press
  Enter at the second prompt without typing anything: the value is asked again. The two lower limits for B2 are no format: Backblaze documents no length (examples in its API documents, read by the coordinator on 2026-12-24: 25 and 12 characters for the id, 27 for the key).
- Printable characters only, no spaces. If the two entries differ or the length or a character is wrong, the writer
  says so (naming the variable, never the value) and asks again, up to 3 tries. Nothing is written before every
  value is known. A third failure ends the writer in its preflight, before READY: nothing is recorded, no
  writer-state.json is written, the one-time latch stays free, begin refuses `WRITER_PREFLIGHT_NOTHING_BEGUN:2`, and
  the step can be begun again. The same 3 tries apply to an existing Sealed value the writer asks for.
  [Round 15 correction (rt-inquisitor claim-falsified:1090): this line said a third failure took the one-time latch;
  that stopped being true with R14-Q1.]
  [Round 14 correction (rt-inquisitor claim-falsified:1088): in round 13 an existing Sealed value was asked again only
  when its two entries differed or it was empty, not for a wrong format. Since round 14 every entry, Sealed ones
  included, is checked for its format and against the other known values at the prompt, and asked again.]
- `begin` lists the names it will ask for under `writer_will_ask_for`. Have the password manager open for exactly
  those. [Round 15 (rt-nemesis/rt-inquisitor :1095): `writer_will_ask_for` now lists EVERY value the writer could ask
  for: the new values, marked `(new)`, and every existing credential it may be unable to read back because it is
  Sealed. Each one was confirmed held at production-branch-repoint (Round 15 below). The writer may ask for fewer:
  only the existing values it really cannot read.] [Round 14 correction (claim-falsified:1089): that list holds only the four operator-entered values; an
  existing Sealed value was asked for without being listed. Since round 14 the writer prints
  `writer_will_ask_for (complete): ...` (every prompt, names only) before its first prompt.]
- Evidence, records, `writer-state.json` and the output carry names only.
- If production already holds one of them (on coordinator or on an owner copy), the writer reuses it and does not
  create it. If that value is Sealed (unreadable), the writer asks for the existing value instead (`<service>.<NAME>
  existing value (hidden)`), as before.

This is option A, chosen by the coordinator after Andre's 05:39 PT "Fix all issues with the absolute best fix".

**Detection's ledger token is not created by Gate 5 (D-c).** `detection.DETECTION_LEDGER_TOKEN` and its
`detection-py` grant are created only by railway.md "Revenue Recovery: connecting a real store" (steps 6 and 7).
- If production has the token, the writer preserves it and its grant.
- If it does not (true on Dec 22), the writer writes nothing for it.
- A `detection-py` grant without the token refuses in the writer, before any write.

**secret-provision has no dead end.** Before the UNKNOWN record and the one-time latch, `begin` runs every refusal the
writer can make from names alone (`WRITER_PRECHECK:<what>`); nothing is consumed by such a refusal. Values-level
refusals (a malformed caller map or ledger grant, a wrongly typed value after 3 tries) are made by the writer in its
preflight, before READY: nothing is recorded and the latch stays free. Only a refusal after GO (the full re-read
before the first write shows a change, or a write fails) ends the step FAIL with the latch taken. [Round 15 correction
(rt-inquisitor claim-falsified:1115): this paragraph said values-level refusals came after the latch; that stopped
being true with R14-Q1.]

**new-resources (ADOPT) and closed-configuration (CONVERGE) compare everything.** [Round 14 correction (rt-inquisitor
claim-falsified:1109, rt-counterfeit/rt-gremlin high): in round 13 this was not true: volume backup schedules,
service and volume state, shared variables and a portal deployment were not compared. See Round 14 below for what is
compared now.] The close evidence must equal the plan's full expected state of all 12 services and 7 volumes;
[Round 16: the fields compared are exactly the generated "Comparison rules" in Round 16 (no hand-written list)]; client-portal empty, deploy settings included.

Refusals: `ADOPT_INCOMPLETE:<what>`, `CONVERGE_INCOMPLETE:<what>`, and `ADOPT_PORTAL_NOT_EMPTY`.

**The closed-configuration close evidence adds two things.**
- `converged_values`: a read-only readback of exactly the non-secret variables the phase sets, per role. They must be
  the plan's values, and observer's `BACKUP_FIRST_DUE_UTC_SECONDS` must be the recorded first due.
- `converged_export`: taken after the commit. It must be more than 60 s after the begin record and must not be the
  begin export (`CONVERGED_NOT_AFTER_BEGIN`, `CONVERGED_SAME_AS_BEGIN`).

`begin closed-configuration` prints the differences as a table: `service | field | current | target`. [Round 17: exactly
the comparison's differences, and only those the frozen plan removes; anything else refuses `CONVERGE_BEGIN_DRIFT:<what>`.]

**Other changes.**
- Every service's deploy settings are pinned at the baseline (`BASELINE_DEPLOY_DRIFT:<service>`).
- An admin role's start command is absent or exactly the plan's.
- The frozen plan has no create operation: `new-resources-adopt` replaces `new-empty-resources`.
- Exports may carry `latestDeployment {id, at}` and `host:port` service domains. [Superseded by Round 16 "Export
  shape": every field is explicit, null is the one spelling of none, and inside the deploy block an unset key is
  omitted (a null there refuses).]
- The writer binding reads its inventory through the one export model. It accepts the ADOPT export as the adopted
  ids.
- A claim conflict between runs is named `EVIDENCE_CLAIMED_BY_ANOTHER_RUN_STOPPED` [Round 22: `EVIDENCE_REGISTRY_CONFLICT`, and it only refuses].
- BASELINE_STALE is checked first at the closed-configuration close.

**Not changed.** D01's text still says "Create the client-portal service EMPTY in new-resources". Under path A it is
adopted. Rewording it changes D01's fp, so that is left to Andre. [Round 14: reworded with Andre's approval; see
below.]

**To confirm at the dry run.** The export's `latestDeployment` key names are taken from the coordinator's transcription
of the Dec 22 pull (`id`, `at`). If the real export uses other names (for example `createdAt`), freeze refuses
`BASELINE_UNKNOWN_KEY`; nothing is consumed.

### Round 14 (brief gate5-runner2-round14.md; Andre approved all RT14 recommendations and the D01 rewording, 07:09 PT; DRAFT)

**D01 (founder-approved text).** Resolution: "client-portal already exists; it must stay EMPTY (no source,
variables, domain or settings), confirmed at new-resources." decided_by: "Andre, 2026-11-07; updated Andre
2026-12-22". **D01's fp changes from `8ea73083` to `b50b1a14`**: type the new one at the decisions step.

**What new-resources (ADOPT), closed-configuration (CONVERGE) and the baseline step compare.** [Round 16: the fields compared are exactly the generated "Comparison rules" in Round 16 (no hand-written list);
the round-14 hand-written list and its "things NOT compared" are removed.] No staged change may remain anywhere;
client-portal must be empty, with no deployment.

**Export values.**
- A variable name listed twice refuses.
- Every deploy setting is checked for its type and value. The accepted settings are: the ones the plan stages,
  `requiredMountPath`, Railway's documented deploy fields (the objects `multiRegionConfig` and `limitOverride`
  included), and two keys production shows that the documented schema does not list (`useLegacyStacker`, `runtime`).
  `registryCredentials` is never accepted. [Round 15 correction (rt-inquisitor claim-falsified:1181, info): this line
  said "documented scalar deploy settings"; the accepted documented fields include two objects.]
- `latestDeployment` is null (no deployment) or exactly `{id, at}`, with `at` a real instant. [Round 16 correction:
  this line accepted absent and `{}` too; both refuse now.]
- The cron schedule is a valid 5-field expression.
- A domain port has one spelling (no leading zero).

**closed-configuration.**
- The frozen plan now deletes the retired name (finance `FINANCE_DATA_DIR`), so following the plan exactly converges.
- `begin` records the roles that have a source, setting or delete difference. The staged services must include
  those roles and stay within the phase's 7. A role whose only change is a value may be staged or not.
- Produce `converged_values` after the commit with the read-only helper:
  `python3 -I -B deploy/gate5/converged_values_readback.py --plan <frozen plan> --out ~/.codex/private/<name>.json`.
  - It reads each role with the writer's CLI contract and keeps only the plan's non-secret names.
  - It writes a 0600 file and prints a count only.
  - Limit: the CLI lists every variable of a service, so other values pass through the helper's memory and are
    dropped.
- `converged_values` carries `captured_at`, which must be after the begin and more than 60 s after it.

**secret-provision (built).**
- Every hidden entry is checked at the prompt and asked again (3 tries):
  - its format, Sealed values included;
  - a Sealed value must equal any readable copy of the same credential;
  - a new value must differ from every other known value.
- The writer prints `writer_will_ask_for (complete)` before its first prompt.
- `begin` prints `writer_budget`: the most writes, the most CLI calls, the assumed seconds per call and the timeout.
  The assumed 5 s per `railway` call is to be measured at the dry run.

**secret-provision: latch after the writer's preflight (R14-Q1, Andre's named yes 08:35 PT; main-test edit to
test_sitting_runner.test_writer_step_argv_and_proof).**
- `begin secret-provision` needs the **inventory export** as `--evidence`. This is the production export the binding
  was built from (`writer_binding.py`), captured after the closed-configuration PASS, at most 30 minutes old, with
  nothing staged anywhere. Its variable names must equal the binding's, service by service
  (`BINDING_NOT_INVENTORY:<service>`, `INVENTORY_NOT_FRESH`). It replaces the typed
  `{"environment_staged_changes": 0}`.
- The writer starts before anything is recorded and runs its read-only preflight: every read, every names check,
  every hidden entry and the plan. Then it reports READY. Only then does the runner record the step (UNKNOWN, with
  the binding sha and the planned number of writes) and take the one-time latch [Round 18: the latch first].
- If the writer stops before READY (a refusal, a third wrong entry, Ctrl-C, a name that appeared in production after
  the binding), begin refuses `WRITER_PREFLIGHT_NOTHING_BEGUN:<rc>`. Nothing is recorded, no latch, no
  writer-state.json. Build a fresh inventory and binding and begin again.
- After GO, a refusal or a stop still ends the step FAIL with the latch taken. Two cases: the full re-read before
  the first write shows a change, or a write fails.
- [Round 23] Between READY and the record the runner asks the writer twice whether it still lives: right before the latch, and right before the
  record, after whatever the keychain asks for. If the writer has ended (Ctrl-C reaches it, not the runner) or does not answer within 5 seconds
  (Ctrl-Z), begin refuses `WRITER_PREFLIGHT_NOTHING_BEGUN:IT_ENDED_BEFORE_ITS_START` or `:IT_DOES_NOT_ANSWER`: no value is written, the step is not begun.
  Give the same command again IN THIS RUN: the latch may be taken by then, and it holds this run only. For a new inventory export, make the binding again too.

**secret-provision: fewer writer calls (R14-Q2, same yes; main-test edits to test_provision_operator and
test_provision_operator_qualification).**
- Around each write the writer reads only the written service.
- One full re-read of every service comes before the first write, and one at the end. A change to another service is
  caught at the end at the latest, and ends the run UNKNOWN.
- Worst case, shown at begin as `writer_budget`: at most 66 writes and 235 `railway` calls (1 version + 3x12 reads
  + 3 per write). For today's production names: 47 writes, 1 + 36 + 141 = 178 calls (before R14-Q2: about 1199).
- The timeout is 1800 s for the hidden entries + 235 calls x 5 s + 600 s = 3575 s. Time one `railway variable list
  --json` call at the dry run; if it averages more than 5 s, the timeout must grow. [Round 15: this timeout now runs
  only until READY; the write phase gets its own deadline from GO; see Round 15.]

**Export shape (Railway read-only check 2026-12-22 08:40 PT; replaces the round-6 "Baseline" line on deploy keys).**
Build each export from Railway's service config as it is, with exactly these changes:
- `config.deploy` keeps every key Railway reports. The runner accepts and pins: `startCommand`, `healthcheckPath`,
  `healthcheckTimeout`, `restartPolicyType`, `restartPolicyMaxRetries`, `cronSchedule`, `requiredMountPath`,
  `drainingSeconds`, `overlapSeconds`, `preDeployCommand`, `preDeployTimeoutSeconds`, `sleepApplication`,
  `ipv6EgressEnabled`, `useLegacyStacker`, `runtime`, `multiRegionConfig` and `limitOverride` (`{"containers":
  {"cpu", "memoryBytes"}}`, as Railway reports it; there is no flat `cpu`/`memoryBytes`).
- `registryCredentials` never goes into an export (it carries a password); it refuses.
- Strip `tracing` and the service `environment`. Keep `config.build` AS REPORTED (Round 16, below; build blocks are no
  longer stripped and are compared in full). [Round 16 correction (rt-counterfeit :2467, rt-inquisitor :1356): this
  line said to strip every build block but the portal's default one.]
- Domains: `networking.serviceDomains {"<host>": {"port": N}}` becomes `domains.serviceDomains ["<host>:N"]`.
- volumeMounts: each entry exactly `{"mountPath": ...}` (Railway shows nothing else; backup schedules are not in
  the export model at all since Round 16).
- [Round 16 correction (rt-gremlin :614): "unset keys are omitted, never null" held only inside the deploy, build and
  source blocks. Every other field is stated explicitly, and its "none" is null; see Round 16 "Export shape".]
- The latest deployment: see Round 16 "Export shape" (explicit on every service; null when Railway shows "none").

The empty client-portal carries Railway's platform settings (`useLegacyStacker`, `ipv6EgressEnabled`, `runtime`,
`multiRegionConfig`). They are pinned unchanged, and do not count as settings for D01's "EMPTY". Any other deploy
key on the portal refuses `ADOPT_PORTAL_NOT_EMPTY`. [Round 15: and each of them must be Railway's default; see
Round 15.]

**Admission runs: six-hour rule (Andre 2026-12-22 08:36 PT).** `begin admission` and `close admission` refuse when
the admission run's baseline PASS (`ADMISSION_BASELINE_STALE:RERUN_AS_A_NEW_ADMISSION_RUN`) or capacity PASS
(`ADMISSION_CAPACITY_STALE:...`) is more than 6 hours old. This is checked before and after the typed
confirmation. Start a new admission run to continue.

**D07 (text corrected, Andre 2026-12-22 08:37 PT).** The resolution now states exactly what the runner checks at the
repoint, merge, secret-commit and routing, deployment ids included. **D07's fp changes from `860d1db6` to
`1ce4f2e5`**: type the new one at the decisions step, with D01's `b50b1a14`.

### Round 15 (brief gate5-runner2-round15.md; founder go-ahead 2026-12-22 13:26 PT; DRAFT)

**D07: one clause rewritten (no change of meaning), verified against the code.**
- secret-commit: "each of the four that the commit staged must show a deployment id not recorded at any earlier
  step" (secret_commit_check, new_deployments).
- The Ledger at the repoint: "a restart policy read back before and after that equals the frozen plan's (none when
  the frozen deploy settings have none), and the operator's readback that no other setting changed (an empty list)"
  (ledger_unchanged).
- **D07's fp changes from `1ce4f2e5` to `f391adba`**: type the new one at the decisions step.
- **D01's text is unchanged; its fp stays `b50b1a14`.**

**Custody of every value the writer could ask for (rt-nemesis unowned-surface:241; coordinator 13:26 PT).**
- `begin production-branch-repoint` is the first step that cannot be undone. It prints `custody_check`:
  - every existing credential the writer could ask for at secret-provision (the runner cannot see which are Sealed, so
    every existing one is listed);
  - the new backup and alert values.
- The list comes from `credential_plan.writer_asks`, the same function the writer's preflight uses.
- Then it asks, one value at a time: type `HELD <service>.<NAME> <chain head>` only if you hold a copy in the
  password manager. Anything else refuses `CUSTODY_NOT_CONFIRMED:<service>.<NAME>`, and nothing is begun.
- The confirmed list is recorded in the step's UNKNOWN record. `begin secret-provision` refuses
  `CUSTODY_NOT_CONFIRMED` if the writer could ask for a value that is not on it.
- On production's shape of 2026-12-22 the list has 24 names: 20 existing and the 4 new values. Some names are copies
  of another credential that the writer requires to be equal (for example finance `FIN_LEGAL_TOKEN` holds legal's
  `LEGAL_SERVICE_TOKEN`). A copy of the source value covers them.
- No rotation or replacement path for a missing copy exists. It is on hold with the founder.

**Hidden entries: ONE rulebook (rt-gremlin :220/:222).**
- Each hidden entry is checked at its own prompt with exactly plan()'s rules (`credential_plan.rules`) on every value
  known so far, and asked again on any refusal or format error, up to 3 tries.
  - LEDGER_CALLERS must be non-empty, with one grant per caller and the exact grant.
  - A ledger token's digest must have its exact grant.
  - A value must equal its other copies and differ from every other credential.
- Caller maps and LEDGER_CALLERS are asked first.
- If the values the writer can read already break a rule, it refuses before the first prompt.

**latestDeployment (rt-counterfeit high :2417).** [Superseded by Round 16: latestDeployment is stated on every
service (null when Railway shows "none"), so "reported or not" no longer exists for it; the client-portal's "no
deployment" is always compared. The round-15 bullets on absent-versus-null and on three things not compared are
removed.]

**secret-provision: the inventory must be the converged state (rt-revenant :2366).** `begin secret-provision` refuses
`INVENTORY_NOT_CONVERGED:<what>` unless the inventory export equals the state the closed-configuration PASS proved, in
the full comparison model: source, build, deploy settings, names, domains, TCP proxies, mounts, state, volumes and
environment. This is checked before READY and the latch, and again after the confirmation.

**Writer deadlines (rt-blackout :3654).**
- `timeout_seconds` (3575 s) runs from the launch to READY: the preflight and the hidden entries.
- When the runner answers GO, the write phase gets its own deadline: (24 + 3 x planned writes) calls x 5 s + 600 s.
  For today's 47 writes that is 1425 s; the most is 1710 s (66 writes). `begin` prints it as
  `write_phase_seconds_at_most`.
- READY after the preflight deadline refuses `WRITER_TIMEOUT` before anything is recorded.
- [Round 16, rt-splitsecond side note] If the write-phase deadline fires during the final full re-read, after every
  write has landed, the step still ends FAIL + STOP (the runner cannot tell that the writes are complete). Follow the
  step's rollback text: reconcile the names against writer-state.json and the fresh remote names; never re-run.

**Known limit, not a check (rt-splitsecond lost-update:292).** The Railway CLI has no compare-and-set. If anyone else
sets one of the names the writer writes, between the writer's read of that service and its write, the writer's value
overwrites theirs without notice. A change to any other name is detected by the reads and ends the run UNKNOWN. So,
while the writer runs, change NO variable of these services in the dashboard or with another CLI. The writer prints
this warning before READY.

**client-portal: Railway defaults only (rt-inquisitor :15).**
- At new-resources each platform setting the portal carries must be Railway's default: `useLegacyStacker` false,
  `ipv6EgressEnabled` false, `runtime` "V2", `multiRegionConfig` {"us-west2": {"numReplicas": 1}}.
- Its build block must be empty or exactly `{"builder": "RAILPACK", "buildEnvironment": "V3"}` (the live portal,
  read-only addendum).
- Anything else refuses `ADOPT_PORTAL_NOT_EMPTY`.
- Every service's build block is compared and pinned unchanged.

**Other changes.**
- The repoint's Ledger restart policy: `restart_policy_before` and `restart_policy_after` must equal the frozen
  Ledger deploy block's `restartPolicyType`. They are null when it has none; the live Ledger has none, so type null.
- secret-commit and merge texts now say what is read back. The runner checks the deployment ids, not only the
  commit; "not deployment ID" is gone from the step text and from the frozen plan's gate text.
- control-activation: an `alert_delivery_receipt_id` that is already a string in this run's records refuses
  `ALERT_RECEIPT_REUSED`. The id is recorded. That the alert was delivered stays the operator's readback.
- converged_values_readback.py:
  - reads only on the writer's AUTHORIZED_TARGET (`NOT_THE_AUTHORIZED_TARGET`);
  - checks each read's project, environment and service ids and names;
  - writes its file atomically (temp file, fsync, link, never overwriting: `OUT_EXISTS`).
- writer_binding.py prints every provider-derived string through safe_text. An unexpected error is a named refusal
  (`BINDING_REFUSED: unexpected <type>`), never a traceback.
  [Round 23] The binding is at its final name complete or not at all. `THIS_DISK_DID_NOT_TAKE_THE_BINDING:<error>` is the disk: make room and give the same command
  again. `INPUT_NOT_READ:<which>` and `INPUT_IS_NO_JSON:<which>` name the input (original, new_ids or inventory). `OUT_EXISTS`: give another name.
- A `captured_at` at the end of the calendar refuses `CAPTURED_AT_NOT_CANONICAL` (was an unnamed OverflowError).

**Accepted limit, stated plainly (rt-counterfeit :2218, info).** `converged_values` and the converged export are
produced by the operator's own tools (the read-only helper and the export). The runner checks their content, target,
timing and single use, not that they came from Railway. An edited file can still pass, as with every
operator-supplied readback.

### Round 16 (brief gate5-runner2-round16.md; Andre's standing direction "Fix all issues with the absolute best fix"; DRAFT)

**Export shape (authoritative; supersedes the Round 14 and Round 15 export-shape lines).** Build every export (the
baseline, the ADOPT export, the closed-configuration begin and converged exports, the inventory export, the admission
baseline) from Railway's describe output with every field the export model keeps stated EXPLICITLY. A missing key
refuses `BASELINE_FIELD_MISSING:<path>` (the field is named). The one spelling of "none" or "not reported" is `null`.
- Per service: `service {id, name, state}`, `config {source, build, deploy, volumeMounts}`, `variableNames`,
  `stagedChanges`, `domains {serviceDomains, customDomains}`, `tcpProxies`, `latestDeployment`, `volumes`.
- `config.source`: Railway's source object (`repo`/`branch`/`image`, unset keys omitted), or `null` when the service
  has no source (the client-portal).
- `config.build`: Railway's build object AS REPORTED (builder, buildEnvironment, dockerfilePath, watchPatterns,
  buildCommand, nixpacksConfigPath, nixpacksVersion, railpackVersion; unset keys omitted; `{}` when Railway shows no
  build key). Do not strip it: builds are compared in full with the frozen baseline. `nixpacksPlan` refuses.
- `config.deploy`: Railway's deploy object as reported, unset keys omitted (a `null` refuses). `registryCredentials`
  never goes into an export.
- `config.volumeMounts`: each entry exactly `{"mountPath": ...}`.
- `latestDeployment`: on every service. Railway's connector shows it only as text: `Latest deployment: <uuid> [STATUS]
  · <ISO timestamp>` is written `{"id": "<uuid>", "at": "<the timestamp in the runner's one canonical spelling>"}`;
  `Latest deployment: none` is written `null`. `{}` refuses.
- Fields the r14 facts file does not show Railway reporting are still stated, as `null` (not reported) unless the
  describe output shows a value: `service.state`, volume `name` and `state`, environment `region`, `buckets`,
  `sharedVariableNames`, project `workspaceName`, environment `isEphemeral` (`false` or `null`; `true` refuses). Which
  of them Railway actually shows is a Mac dry-run item.
- The client-portal build must be `{}` or exactly `{"builder": "RAILPACK", "buildEnvironment": "V3"}`; any other build
  block refuses `ADOPT_PORTAL_NOT_EMPTY` at new-resources (the documented code: since Round 16 the schema accepts
  every documented build block, so the ADOPT check is the one that refuses). [Round 17: and already at freeze and at the
  baseline, `BASELINE_PORTAL_NOT_EMPTY`.]

**Comparison rules (generated).** The runner compares with one table (`FIELD_SPECS`); every PASS note is generated
from what the comparison actually compared: it names each field compared (with how many services or volumes) and each
field not compared (with how many and why). The lines between the markers below are exactly
`sitting_runner.comparison_rules_text()` (a test pins it):

<!-- comparison-rules:begin -->
- service: source, build, deploy, variableNames, domains, tcpProxies, mounts: always compared with the expected state
- volume: id, serviceId, mountPath, sizeMB, region: always compared with the expected state
- may be null (not reported): service.state, volume.name, volume.state, environment.region, environment.buckets, environment.sharedVariableNames, environment.workspaceName, environment.isEphemeral: compared when both sides report a value; refused (<entity>:<field>-reported) when only one side does; when both are null: not compared, and the PASS note says so (not reported by the export (null on both sides))
- service.latestDeployment: changes with every deploy (compared only for client-portal in a sitting run: null)
- stagedChanges, stagedChangeCount: never compared: any staged change refuses before the comparison
- backup schedules: not in any export (the connector never shows them); never compared
<!-- comparison-rules:end -->

**Reporting on every export.** The closed-configuration begin export is checked for reporting too: a nullable field
reported on one side only refuses before the table [Round 17: as `CONVERGE_BEGIN_DRIFT:<what>-reported`, with every other
unplanned difference].

**Decision fingerprints.** No decision text changed in Round 16: D01 stays `b50b1a14`, D07 stays `f391adba`.

**Small changes.**
- converged_values_readback.py prints refusals through safe_text, reads the plan bounded (fstat; at most the limit
  plus one byte), and reads only a target that is exactly the 12 services.
- `ALERT_RECEIPT_REUSED` compares the receipt id with the string values recorded in this run (never a facts key),
  case-insensitively.
  [Round 23] It also refuses a piece of an id, digest, commit or chain head of this run (from 7 characters on), with or without a word before it (`deployment:<id>`), or a value that contains one.

### Round 17 (brief gate5-runner2-round17.md; DRAFT)

**closed-configuration begin.** The begin export is compared in full with the state the phase must reach. The only
differences allowed are those the frozen plan's own closed-configuration operations remove. Anything else refuses
`CONVERGE_BEGIN_DRIFT:<what>` and nothing is begun: a field the plan does not touch, a service outside the phase, a
variable nobody planned to delete. The table shows one row per difference; DELETE appears only for the frozen delete
operations. Checked again after the typed confirmation.

**What a PASS note says.** Every note about an export (the baseline and the admission baseline included) is generated from
the comparison. It ends with the export's own `authority` and `limitations` (at most 16), quoted: they are the export's words, not the
runner's. `close ... PASS` prints the note
(`pass_will_record`) before you type the confirmation: read it. [Round 22: and the facts the record will hold, one a line (`will_be_recorded`), at the begin
too: deployment ids and times, main's tip, the time a health was read.] [Round 23] The record also holds these, which get no such line. Fingerprints of files: `evidence_parts`, `binding_sha256`,
`writer_state_sha256`, `decisions_sha256`. What you answered row by row: `decisions`, `founder_typed_fp`, `custody_confirmed`. The ids of new-resources, never printed: `services`, `volumes`. The
end state, compared with the plan: `end_state`. And of secret-provision `planned_writes` (how many names; printed once the step is begun) and `completed_names` (the names the writer wrote). Every note then says who vouches for the evidence
(`source: ...`): the runner never reads Railway itself.

**When evidence was captured.** Every readback of production carries `captured_at`: the instant of the readback, after the
step's begin and at most 30 minutes old. For a staged step it is the readback AFTER the commit; if it gets too old, read
back again. New keys: `captured_at` on every staged readback, the repoint, the schedule readback and the crash;
`compliance_names_captured_at` at ledger-switch; `service`, `deployment_id` and `crashed_at` for the crash. Two kinds have
no capture time and their notes say so: the commissioning output (image-pinned one-shot) and attestations (your statement).
`converged_values_readback.py` stamps the time before its first read.

**An export is used once.** An export inside other evidence (`converged_export`, `production_export`) is registered as used
on its own. The writer's inventory export must be taken more than 60 s after the closed-configuration PASS
(`INVENTORY_NOT_AFTER_LAST_RECORD`), and `production_export` more than 60 s after the writer's PASS.

**secret-commit begin needs a production export** (Round 18: as its own file, `--production-export`): a full export taken after the writer.
It must equal the closed-configuration state plus exactly the names the writer recorded; anything else refuses
`SECRET_COMMIT_DRIFT:<what>` before the commit, and you can begin again with a new export. If Railway shows the writer's
names as staged changes, list ALL of them as plain names in their services' `stagedChanges` (also a name that existed
before, such as LEDGER_CALLERS); some but not all, or any other staged change, refuses.
[Round 25] `variableNames` holds only what is live. A name the writer made that is live and staged again refuses `SECRET_COMMIT_STAGED_OVER_LIVE:<names>`: never stage anything over the
writer's values, nobody has the generated ones.
Which of the two Railway shows is a Mac dry-run item.

**The writer's inventory during long typing.** The export must be at most 30 minutes old at begin. While you type it may
age up to the printed budget (30 minutes + 3575 s, shown as `inventory_export_max_age_seconds_at_ready`); past that,
`INVENTORY_EXPIRED_AT_READY` and nothing is begun.

**Checked earlier.** The client-portal must be EMPTY already at the freeze and the baseline
(`BASELINE_PORTAL_NOT_EMPTY`). The baseline also refuses a plan whose operations leave a difference in sources, settings
or variable NAMES (`PLAN_DOES_NOT_CONVERGE:<what>`); that check does not look at variable values (Round 18: the
rehearsal does). `begin production-branch-repoint` refuses `NOT_READY:<step>:<code>` before anything is typed:
fetch origin/main and the reviewed head into this checkout first (a full, not shallow, clone).

**STOP.** A STOP file that any command sees, at any moment, stops the run for good, also if the file is deleted later. A
STOP file in a run directory that has no run yet makes that directory unusable (`RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY`).
`status` shows `stop_latch`: NOT_SET, SET, UNREADABLE (exit 2), or NOT_READ (no run in the directory yet, or
nothing says which run it is: there is no latch to ask for). [Round 23] A busy run's latch is asked for like any other. When a refused command already completed the stop,
`stop` answers 0 and says `nothing_left_to_write` [Round 23; it refused `NOTHING_TO_ANCHOR`]. [Round 22: on a run that is not stopped, `stop` stops it, after the typed `STOP <head>`.]

**Exports.** One credential filter covers every string of an export, at the freeze and in the runner
(`BASELINE_MAY_CONTAIN_SECRET`). Build commands follow the start command's rule: no `=`, `@`, quotes, braces or `&`. A
service without a source is `null`, never `{}`; `isEphemeral` is exactly `false` or `null`; at most 2048 names per service.

**Accepted.** The alert receipt is checked against this run only; that it is new to the provider is your readback.

**Decision fingerprints.** No decision text changed in Round 17: D01 stays `b50b1a14`, D07 stays `f391adba`.

### Round 18 (brief gate5-runner2-round18.md; DRAFT)

**The rehearsal.** `freeze_plan.py` and `begin production-branch-repoint` run every later step in memory first: the evidence
an honest operator would give, built from the frozen plan and local git, goes through each step's own begin and close checks.
A refusal is `NOT_READY:<step>:<code>`: no plan is written, or nothing is begun and nothing has to be typed. It writes
nothing, and asks Railway nothing. Its only questions go to the local git repository; a checkout that git would have to complete
from the network (a partial or shallow clone) refuses `MERGE_COMMIT_UNVERIFIABLE`. A green rehearsal says that the plan, this checkout and the known rules fit
together. It does not say that production will do what the plan expects.

**Before the repoint.**
- Fetch origin/main and the reviewed head (full clone). The lane must NOT be merged yet (`MERGE_ALREADY_ON_MAIN`), and main
  must not have a commit the reviewed head lacks (`MAIN_MOVED_NOT_IN_REVIEWED_HEAD`: bring main into the lane, review again,
  freeze again). From this begin until the merge, nobody merges anything else to main: the runner cannot prevent it, and a
  moved main cannot be repaired in this sitting.
- The merge you close with must be newer than main was at this begin (`MERGE_DONE_BEFORE_REPOINT`).
- Begin at most 3 h 30 min after the baseline PASS (`BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD`; take a new baseline in a new run: a run takes only one. `status` says it too, under `too_late` [Round 26], and [Round 27] `begin decisions` refuses it already).
  That is the 6 hours between two full comparisons minus an allowance of 2 h 30 min: repoint 60 min, merge 60 min,
  new-resources 30 min.
- closed-configuration's 6 hours count from the latest full comparison of production: the new-resources PASS (decision of
  the round 18 brief). The admission run keeps its own rule.

**What the rehearsal cannot know.** These refusals can still come after the repoint:
- PRODUCTION: only production can show it after the step (what the operator reads back or copies)
- PEOPLE: the merge as it will really be made, and every statement of the operator
- CLOCK: when a readback is taken and how long people take. This includes the first due: control-activation and
  schedule-activation must be done one hour before it. Late in the Los Angeles evening little time is left; close
  closed-configuration after midnight there instead, if its 6 hours allow it. The rehearsal's own clock runs in short steps
  and does not show this
- FORM: a mistake in the operator's file: a plain refusal, corrected and given again
- GUARD FILE: the Compliance guard file has a wrong shape, or is the guard of the other step: a plain refusal, corrected and given again (round 22, Q-b)
- BEFORE: refused by the read-only baseline step, or by every command that loads the run or the plan
- ORDER: records of this run that every begin and close writes; the rehearsal writes them in the same order
- ADMISSION: the separate admission run, after sitting 1
- LOAD: what every command checks when it loads the run, the plan, the code, the key store and the evidence registry
- COMMAND: how the command was typed: an option missing or too many, another file, a wrong confirmation: plain refusals
- WRITER: what only the running writer program can show
- STOPPED: the run is stopped, or an error in the middle of a step stops it
- REHEARSAL: the rehearsal's own answers

**STOP.** Any command that sees a STOP file, `status` included, first writes a marker under
`~/.codex/private/.gate5-stops/`, before it takes a lock or asks the keychain. From then on the run is stopped, also if the
file is deleted, the command is killed, the run is busy or the keychain hangs. A typed FAIL or `stop` writes the marker as
soon as you confirm. The key-store latch and the STOP and FAIL records follow; the key store gets at most 30 seconds for them
(a whole `stop` command: at most 60 seconds of key-store time, your typing not counted). If they are missing, `stop` completes them. [Round 20: a place that cannot be looked at (any answer but "it is not there") is no answer: the command refuses `STOP_FILE_UNREADABLE...TRY_AGAIN` and `status` says UNKNOWN; a STOP file that is there counts whatever is in it.] Nothing removes the marker.
`status` shows `stop_held_by`, every layer that holds the stop: STOP_FILE, MARKER (MARKER_OF_THIS_PATH when nothing
proves which run is there: it does not go with a directory that is moved), CHAIN, KEY_STORE, SITTING1, and
`NOTHING_DURABLE_TREAT_RUN_AS_STOPPED` (the disk refuses: use this run no more, whatever a later command says). A stopped run exits 2, also while busy.
A mistyped or interrupted `stop`, or a begin or close that names a step this run does not have, records the stop against the
open step, else the last recorded step (Round 18b). The record log stays readable and `stop` can be given again.

**One-time steps.** The one-time latch is now written before the step's record. So no kill can leave a started step that another
run does not see. If the begin is killed or the key store fails in between, begin the step again in the SAME run. A run that
is stopped between the two keeps the latch: no other run can do that step then; contact the coordinator.

**secret-commit.** Two files at begin: `--evidence <guard>` and `--production-export <export>`. A mistake in the export is a
plain refusal; a guard that says what must not be is asked back and stops the run only if you type that it is so (Round 25); any other one that is not clean is refused. At close add `live_variable_names`: for every service the
writer wrote to, all its variable names in production after the commit. A name does not prove its value: that the services
start with the values is shown only by the later steps.

**Two files, one production** [Round 21]. begin secret-commit AND begin compliance-commission take the guard (`--evidence`) and a full export
(`--production-export`). Both must show the same Compliance: the status of the deployment in the export is that of a row of the guard, and the
names are the same (names listed as staged may be left out of the guard). `GUARD_AND_EXPORT_DISAGREE:<status|names>:READ_BOTH_AGAIN` shows both values
and begins nothing: wait until no deployment of Compliance is on its way, then take both again, one right after the other. The export of
compliance-commission is taken after the secret-commit PASS, best before you stage the one-shot; if LEDGER_SERVICE_URL is staged already, list
that name in `stagedChanges` (names only; the staged start command is in the guard). `COMMISSION_DRIFT:<what>` names a difference to the state
after secret-commit. [Round 25] The freeze and every export of a sitting before Compliance's owner activation refuse a Compliance that Railway calls SUCCESS or SLEEPING:
`COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN`: it must stop at config.load until routing gives it the Legal URL. If it stays up, contact the
coordinator. [Round 23] Every export the runner takes refuses a Compliance that is still BUILDING, DEPLOYING, INITIALIZING, QUEUED, WAITING or
REMOVING, `COMPLIANCE_HAS_NOT_ENDED_ITS_START:<status>:WAIT_AND_EXPORT_AGAIN`: nothing is recorded. Do not deploy it again meanwhile. Look at it on Railway until the status changes no more (before
routing: CRASHED, its log ends at config.load), then export again. That takes minutes, not hours (not measured yet); after 30 minutes with the same status contact the coordinator.
**What you will see at Compliance** [Round 23]: it runs a ready image, nothing is built; it has no health check and is not restarted (restart policy NEVER). It starts, its log ends at config.load, the
process ends: by Railway's documents that is CRASHED. If the image cannot be pulled it never starts: FAILED, and there is no log of ours. Until the begin of compliance-commission every full export (the
one the plan is frozen from too) with a Compliance that is SKIPPED or NEEDS_APPROVAL (Railway never started it: no `log_ends_at` helps [Round 25]), FAILED or REMOVED refuses `COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:<status>:LOOK_AT_ITS_LOG`; nothing is recorded. Open its log. It ends at config.load: write
`"log_ends_at": "config.load"` beside `status` in Compliance's `latestDeployment` (optional, only there) and give the file again. No log of ours: deploy it once more and export again. Any other
place refuses too, whatever the status: contact the coordinator. Nobody has seen yet which word Railway shows for a stop at config.load: write it down at the first deployment.

**Text that looks like a credential** (`Bearer` or `Basic` and a value of 8 or more characters with a digit, a capital or a sign in it, a JSON web token,
`--password X`, `-p X`, `-pX` when X has a digit or a capital, `curl -u name:X`, `ghp_...`,
`github_pat_...`, `AKIA...`, `ASIA...`) refuses in exports and in
evidence. [Round 20: what is NOT recognised: a password of digits only after `-p` or `-u` (`mysql -p48213`, `curl -u 4821:9931`), one that
begins with a slash or a dot (`-p /Secret99x`, `-p.Secret99`, `curl -u name:/Secret9`: ports, paths and files look the same), and any
value without one of these forms around it. The check is a net for slips, no proof: read every free text before you give it.] A limitation has no `;`, `:` or `|`.

**Confirmed values (Andre, 2026-12-23).** BACKUP_ALERT_FROM is andre@zbestmedia.com; the portal's healthcheckTimeout is 120;
the coordinator address is `http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001`.

**Decision fingerprints.** No decision text changed in Round 18: D01 stays `b50b1a14`, D07 stays `f391adba`.

### Round 19 (brief gate5-runner2-round19.md; DRAFT)

**A deployment has a creation time.** Every readback row (repoint, merge, secret-commit, routing, crash) carries
`deployment_id` AND `deployment_created_at`: the instant Railway shows for that deployment itself, not the instant you read it.
- A service this step must redeploy (secret-commit: the repo services the writer wrote to; routing: all four; crash: the
  target): a deployment id this run was never shown, created after this step's begin. Not newer: `READBACK_REPLAYED`,
  `DEPLOYMENT_NOT_AFTER_BEGIN`. There is no allowance for clock differences: a refusal costs one more redeploy.
- Every other service: the deployment seen last, or a NEWER one the run was never shown. Railway or a person can redeploy a service at
  any time; that never blocks the sitting. The note shown before your confirmation names it: `<service> was redeployed since <step>,
  not by this step`. Find out who or what did it before you confirm. An earlier deployment (`DEPLOYMENT_NOT_THE_ONE_SEEN_LAST`) or an
  unknown one that is not newer (`DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST`) refuses: redeploy that service and read back again.
  If a rebuild changed its image, redeploy the recorded deployment (same image) and read back again. [Round 20: an export follows
  the same rule: an earlier deployment, one that is not newer, or none where there was one refuses there too; a newer one is listed in
  its note, `redeployed since <step>: ...`.]
- An id that is a service, volume, project, environment or receipt of this run is refused as a deployment (`ID_IS_A_..._ID`).
- secret-commit also needs `live_names_captured_at`; compliance-commission `start_command_captured_at` and `after_the_one_shot.captured_at` [Round 28]; its guard must list
  EVERY variable name Compliance has (without `RAILWAY_...`), not only the Legal ones (`COMMISSION_GUARD_COMPLIANCE_NAMES`).
- Where Railway shows the creation time: a Mac dry-run item (see the dry run, item 4). It was not confirmed on Railway.

**Stopped.** [Round 20: the closed list is in "What ends a run".] A run is stopped by a STOP file, a marker, the key-store latch, a STOP
record, a crash that left a write half done and, for an admission run, by a sitting 1
that is stopped. [Round 22: not by damage.] Not by a file, a key store or a sitting 1 that could not be read. Whoever sees
it first, `status` and a mistyped `stop` too, writes the markers before answering: one for the directory's path, one for the
run id, so that renaming the directory loses nothing. Deleting the leftover later changes nothing.
- `status` answers `stopped`: true, false or "UNKNOWN" (the key store, the registry or the directory gave no answer; ask again). [Round 23: or "NOT_FOR_EVERY_RUN", see
  "Whose stop it is" under Round 22.]
  Exit 2 for true and UNKNOWN, also while busy; exit 3 only for busy and not stopped.
- Not a stop: a locked keychain, a foreign file in the run directory (`.DS_Store`: remove it), a renamed directory (contact the coordinator).
- "perform actions", PASS and INITIALISED are printed only after the command's last look. A STOP that lands before that turns a
  PASS just recorded into FAIL.
- `stop` prints a line before it asks the keychain anything.

**Guard and export files.** What a file is, is decided by its keys, never by a word in it.
- Guard slot (`--evidence` of secret-commit and compliance-commission): JSON without any guard key (the export, a readback, another
  file) is a plain refusal, `THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE`: nothing is begun, give the right file. JSON with a guard
  key is judged as the guard: a fatal fact or a wrong shape stops the run. Text that is not valid JSON stops the run if it has a
  key of the guard's own as a key [Round 20: a quoted name followed by a colon, escapes decoded; not a word in a value or in running text; Round 21: a quote too many or too few in front hides none] (a
  guard cut short does) or is not text in any encoding; otherwise it is a plain refusal (an export cut
  short: `captured_at` and `unrelated_staged_changes`, which other files have too, do not count).
  [Round 22, Q-b, Andre 2026-12-24 13:51 PT: only a fatal fact, or bytes that are no text, stops the run; Round 25: only your typed phrase does; Round 26: only for a file in its form. `deployment_status` does not count either: a
  readback has it for other services. See "The Compliance guard" under Round 22.]
- Export slot: a guard there is a plain refusal (`THE_EXPORT_FILE_IS_GUARD_EVIDENCE`).

**Sitting 1 ends with proof of its end state** (approved by Andre 2026-12-23). The capacity close of a sitting run also needs
`end_state_export`: a full export taken after the capacity begin. It must equal what the frozen plan leaves
(`END_STATE_NOT_THE_PLANS:<what>`). The portal image, which no plan knows, is
taken from it by its form only (digest-pinned) and shown to you. It is recorded in the run. [Round 24] The portal's domain, which no plan knows either
(one `<host>:8480` service domain), must be the host its health was read from: open `https://<domain>/health` in a browser once more and copy the address from the address
bar into `portal_health_read_from`. Another host refuses `PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ` and shows both; nothing is closed, correct the file and close again.
The runner opens no page itself: an address typed off the export instead of copied from the browser proves nothing.

**Every service must run at the admission run too** [Round 21]. The freeze of the admission plan and the baseline of its run judge the deployments as
the sitting does: each id and creation time belongs to that service, none is gone or older than the one sitting 1 recorded, and Railway
calls each service running (`SERVICE_NOT_RUNNING`, `SERVICE_NOT_RUNNING_YET`, `DEPLOYMENT_GONE`,
`DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST`). The way out: redeploy the service, look at its health, take a new export; at the baseline no new
freeze is needed. The word Railway shows for backup-trigger, a cron service, between two runs is a dry-run item.
Accepted limit: **the baseline export is the last look.** A service that dies after the baseline's close is seen by no later step of the
admission run (decisions, capacity and admission read no export). Look at all services yourself right before the GO.

**The admission run compares production with that record.** Freeze its plan with `--sitting1 <sitting-1 run dir>`; `init` refuses
another one. Any difference since sitting 1 refuses `ADMISSION_UNNAMED_CHANGE` and prints the entry
`{"service", "field", "value"}`. It passes only if a RESOLVED decision in open_decisions.json has exactly that entry in
`admission_changes`; the decision text Andre reads and its fingerprint cover it. Then freeze again. [Round 22: a deploy
setting that production no longer has is the field `deploy:<key>:removed` with the value `true`.] A value the export does not
report cannot be approved. Changes that pass, and deployment ids that differ, are shown before the typed confirmation. No exception is
recorded today: a new SEO image (D16) needs its own decision. An export shows variable NAMES only: a changed VALUE (the SEO
kill switch) is not seen by any export comparison; it is read back at control-activation.

**Freeze and repoint.** The reviewed head must hold exactly the gate5 files this checkout runs (`REVIEWED_HEAD_HAS_OTHER_CODE:<file>`).
The merge, squash or two-parent, must have exactly the reviewed head's tree, and its first parent must not have it (round 22: a later commit that
changed nothing refuses `MERGE_COMMIT_CHANGED_NOTHING`; a second squash after a revert passes). A `writer-state.json` already in the run directory
refuses at the repoint.

**Between the repoint and the merge nobody pushes to main.** Right before you merge, `git fetch origin main` and check that its tip is
still the one of the repoint. Use "Squash and merge", never "Create a merge commit". If somebody did push: revert that push on main
first, then squash. If you squashed on top of it already (`MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD`): revert both on main, squash again.
A merge commit made on a moved main cannot be repaired in this run.

**Decision fingerprints.** No decision text changed in Round 19: D01 stays `b50b1a14`, D07 stays `f391adba`.

### Round 20 (brief gate5-runner2-round20.md; DRAFT)

**What ends a run.** One closed table in the runner (`ENDS`), one function that ends a run, and nothing else:
- a person said stop: a STOP file, a marker, the latch or a STOP record; the typed `stop`; a typed FAIL; TERM, HUP or Ctrl-C while a step is
  begun; a stopped sitting 1 (admission run)
- evidence that was read says something fatal, and you typed that it is so (Round 25): the two guard facts [a file that is no text no longer; Round 22, Q-b: a guard of a wrong
  shape no longer]
- a change that cannot be taken back was started and its outcome is not known: a record announced in the key store that did not land, a
  writer that was released and did not finish
- [Round 22: damage is not on this list any more, see "Damage" below.]

"Could not read", "busy", "locked", "timed out" and "could not print" never end a run. They refuse, with what to do: `NOT_DONE:...:TRY_AGAIN`,
`EVIDENCE_REGISTRY_UNREADABLE`, `KEYSTORE_READ_FAILED`: unlock the keychain or free the disk, and give the same command again.

**Damage** [Round 22]. A file of the run (the manifest, a record), the registry of used evidence or an item in the key store that is missing or is not what the runner wrote,
another directory at the run's path, or a sitting 1 in such a state, ends nothing. Every command refuses by name for as long as it lasts, says which file, and leaves no mark:
`status` shows chain `INVALID:<code>`, `stopped: "UNKNOWN"` and `repair`. Every damaged or missing file is named at once. Only the exact bytes let the run go on: the key store holds the
sha256 of its last record; a copy of the whole directory under its name is not the directory (`RUN_DIR_NOT_BOUND_TO_MANIFEST`).
**[Round 27] Put nothing back and take nothing away**: not in the run directory, not in `.gate5-evidence-used`, not in the keychain, and no copy of them. Look on Railway what was done last, change nothing there,
and contact the coordinator with the screen (his page: docs/deploy/gate5-coordinator-page.md). Neither the runner nor this list ever asks for anything of the three: which copy is the newest cannot be proven on this Mac, and with an older one a step that
starts once would start twice. Never delete a file of the run: a record that the key store does not know yet is the run's own.
- **What may stop a run for good** is only what is proven to be about this very run: (a) your own word (a STOP file, `stop`, a typed FAIL, Ctrl-C) for the run that the key store names
  for this path; (b) the key store's own words; (c) a STOP or FAIL record with this run's signature, or the bytes of the last announced record left behind unfinished (`.new-...`: a crash
  inside a record write, R4-Q6 a); (d) what the running command itself did or read. A file name, a file of another run, or a file that cannot be read stops nothing.
- **The last record is missing** (`RECORD_MISSING`; R22-Q1, Andre 2026-12-24 08:54 PT): without such leftover bytes nothing is ended; no command goes on without the exact file.
- **After a stop that says `STOP_NOT_ANCHORED`**: give `stop` or `status` again as soon as the keychain answers, BEFORE anything is restored (but if it also says
  `NOTHING_DURABLE_TREAT_RUN_AS_STOPPED`: no command at all, call the coordinator). **Limit:** when neither the key store nor the disk takes a stop, only its record in the run directory
  holds it. If the run's key is then missing from the keychain, `status` says UNKNOWN and nothing begins; but if that record is lost in the meantime and the key comes back, nothing remembers
  the stop. That is why no command may be given on such a run. **Limit:** a stop the key store never took, and
  that no command looked at afterwards, is lost if the run directory and `.gate5-stops` are BOTH put back to an older state together. **Limit:** a STOP file in a renamed run directory that is
  removed by hand before the key store could say which run it is (`status` then says `MARKER_OF_THIS_PATH`) does not hold the run once the directory is back at its own place.
- **Whose stop it is** [Round 23]. A directory can stand for two runs: the one whose PLACE it stands at, and the one whose OWN directory it is (you exchanged two run directories, or moved
  one to the name of another). A STOP file or a `stop` there stops BOTH; the question of `stop` names both first. If only one is to stop: contact the coordinator before you answer.
  `stop_held_for` names each run (the first 8 characters of its id) with what holds it. `stopped: "NOT_FOR_EVERY_RUN"`, or `stop` with exit status 3, means: a run here is not held.
  `not_stopped` names it; `could_not_be_asked` says that nobody knows yet: leave the STOP file in the directory, go on with no run in it, and give `stop` again when the key store answers.
- **A copy of a run directory** (another disk, a backup under another name) is not the run. `stop` there refuses `THIS_IS_A_COPY_OF_A_RUN_DIRECTORY:NO_RUN_WAS_STOPPED` and names the run's own
  directory: give `stop` there, also when that directory is gone.
- **Before you restore the keychain, or the whole Mac, from a backup: stop, and look on Railway first** whether the credential writer or the one-shot of Compliance ran. Begin nothing before
  the coordinator answered. The runner refuses `ONE_TIME_LATCH_LOST:<step>` when a step that runs once per project was begun and the key store forgot it, and
  `ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE:<step>` when its record is gone: there is no way around either. [Round 26] This is judged first, whatever
  else is wrong with the registry. [Round 27] Before such a step takes its latch, the runner also looks through every directory below `~/.codex/private`: a record of the step there, for the same production, refuses
  `ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY` and names the run and the directory; a directory that cannot be read, or a damaged record, refuses `ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY`.
  The time and a stop are asked once more in that same moment, after the hidden entries of the credential writer: a run that is stopped or can no longer be completed never takes the latch.
  A step whose begin was cut off right after the latch is **reserved**: `status` says `reserved_for_this_run` and whether it can still begin there. If that run is stopped or too late, the step can begin in NO run any more: coordinator.
  Another run that asks for the step is told what the first run's own `status` says, with its directory; copies of that directory are named as copies.
  **Limit:** if the registry of used evidence AND the keychain are both older and no record of the step is left below that directory, nothing on this Mac remembers the step; only Railway does.
- **Limits that cannot be seen.** Somebody renames the leftover `.new-...` bytes into the place of the record before any command looked: the run goes on with that exact record (a one-time step
  stays begun and never starts again). The runner is killed in the instant between the record's file and the removal of its `.new-...` bytes, and that file is lost before the next command: it
  reads as a crash.
- **The practice run** uses the same registry and the same keychain as the sitting. It only begins and fails `baseline`, which uses no evidence and is no one-time step, so it leaves nothing that
  blocks the sitting. Never practise `secret-provision` or `compliance-commission` on the sitting Mac: the project's one start would be used up.
- **The copy after every step** [Round 27; the runner reminds you of it after every PASS]. After `init`, after every PASS, and after a begin of secret-provision or compliance-commission, before the next command. Only when no command runs.
  Once, at the start of the sitting: connect a second disk and type `COPIES=/Volumes/<name of the disk>/gate5-copies` and `RUN=<the run directory>`. The place must NOT be below `~/.codex/private`.
  Then every time, with the name of the step in place of `<step>`:

  ```
  R="$(cd "$RUN" && pwd -P)"; E=~/.codex/private/.gate5-evidence-used; C="$COPIES/$(date +%Y%m%d-%H%M%S)-<step>"
  mkdir -p "$C" && cp -Rp "$R" "$C"/ && { [ ! -d "$E" ] || cp -Rp "$E" "$C"/; } && diff -r "$R" "$C/${R##*/}" && { [ ! -d "$E" ] || diff -r "$E" "$C/${E##*/}"; } && echo COPY IS GOOD || echo NO GOOD COPY
  ```

  [Round 28] The last line must be `COPY IS GOOD`: every file was read back and compared. `NO GOOD COPY`: look whether the second disk is connected and has room, and copy again; give the runner no command before that. A second time
  the same: contact the coordinator. Never write into an older copy, never delete one before the coordinator says
  that the sitting is over, and never put one back yourself. They hold no secret values, but names and digests of production: the disk stays with Andre. Without these copies the coordinator has only Railway and the
  screens to find out how far a damaged run came. What he does then: docs/deploy/gate5-coordinator-page.md.
- **The plan.** `init` keeps the plan as `plan.json` in the run directory: if your plan
  file is gone, begin and close say `PLAN_UNREADABLE` and name that copy.
- **`stop` works when nothing else does** (its one limit: "When `stop` cannot work", below): without the plan, with damaged files, with items missing from the key store, with another directory in the run's place. When no record can be written it asks for
  `STOP <first 8 characters of the run id>` and says what holds the stop. Also when a file cannot be opened or the directory is away. When the key store gives no answer it asks for
  `STOP <first 8 characters of the path's own code>` and puts the STOP file and the marker of this path. While another command runs in the directory it puts the STOP beside it: that
  command halts before its next record, before the writer gets its go-ahead and before it says that something may be done; then give `stop` again, which writes the records.
  [Round 27] **If the disk is full, `stop` does not end a credential writer that is ALREADY running** (`held_by` names only `KEY_STORE`): press Ctrl-C in the writer's own terminal. Every other command sees the stop
  before its next record. While the disk is full no record can be written: make room on this Mac and give `stop` again until it answers 0; the stop holds already. Exit status: **0** stopped, and its records stand. **3** your STOP is in place, but [Round 26] something failed after
  your phrase or no record can be written (`next` says what to do; with damaged files another `stop` changes nothing), or a run could not be asked (`could_not_be_asked` says what to do), or
  another command was running: go to its terminal, wait until it has ended (close nothing, type nothing more there), then give the same `stop` again until it answers 0; or
  the key store gave no answer in time [Round 23]: the stop holds, its records are not written: unlock the keychain and give `stop` again. **2** refused: this `stop`
  stopped nothing: read the line and give it again.
- **When `stop` cannot work** [Round 23]: when neither the key store nor the directory says which run it is. So: the key store gives no answer or was reset, AND the directory is away, or its mode is not 0700;
  or the key store was reset AND the manifest is gone or another directory stands there. Then `stop` refuses (exit 2: `RUN_DIR_MODE_0700`, `RUN_NOT_INITIALISED`, `RUN_DIR_NOT_EMPTY`) and nothing is
  stopped. No other command goes on either. Unlock the keychain, connect the disk the directory is on, or `chmod 700` the directory; give no other command, and give `stop` again. [Round 27] With nothing at the path and a silent keychain it says both
  (`RUN_DIR_MISSING:AND_THE_KEY_STORE_GAVE_NO_ANSWER`). If none of the three is the matter: give no further command on this run, lay nothing there, and call the coordinator.
- **While a command waits for an answer, leave the run directory where it is.** If it is moved, the command refuses; no record ever goes into another directory.
- **After a keychain reset** (or on another Mac) `init` refuses `EVIDENCE_REGISTRY_UNANCHORED:NOTHING_WAS_WRITTEN`: the record of the one-time steps was in that keychain too. [Round 27] The
  runner offers no way out of it: change nothing, look on Railway what was done last, and contact the coordinator.

**What `status` says about an open secret-provision** [Round 21]. The writer ran to its end: close PASS. The writer did NOT finish (its state file has
another word than COMPLETE_HOLD): some values may be written; close FAIL, contact the coordinator. The state file cannot be read now: free the disk, `status` again.

**`ID_IS_A_RECEIPT_ID:deployment:<service>`** [Round 21]. A deployment's id was given as the receipt of the test alert. The screen of control-activation shows the
receipt before you confirm: compare it with the alert mail. If it happened: redeploy that service (same configuration) and take the export again.

**What counts as a key of the guard in a damaged file** [Round 21]. A quoted name followed by a colon, wherever a key can stand (at the start, behind a brace, a comma,
another quote, a number, true, false, null). A quote too many or too few directly in front of the name hides nothing. The word inside a sentence is no key.
[Round 23] Words in front of it can still hide it when the file is damaged: a sender's initials (`AL> `), line numbers, `<br>`, `&gt;`, typographic quotes, in a mail
with an apostrophe before the guard and one after it (`Here's`, `That's`). Then the refusal is plain (`EVIDENCE_MALFORMED`) and nothing is begun. So a plain refusal of a damaged guard does not say that Compliance is well: read it again on Railway.

**A step that is begun, and nothing was shown.** A refusal that starts with `STEP_IS_BEGUN_THEN_` came after the step's record: do not begin
it again (`STEP_ALREADY_BEGUN_NO_RETRY`). `status` shows `open_step`: its actions, its rollback and what comes next.
`PASS_COMMITTED_THEN_` means the PASS stands.

**How a run can still be lost** (a new run directory and the coordinator are needed; after the repoint there is no fresh-run recovery):
<!-- lost runs: begin -->
1. A kill, Ctrl-C, TERM, HUP, a power cut or a full disk in the instant between a record's key-store head and its file: the bytes of the
   record are then left under a name that begins with `.new-`. (Without them a file is missing: nothing is ended, row 7.) A kill in the
   instant after the file is in place leaves the same bytes too: if that file is then lost before the next command, it reads as such a
   crash.
2. The key store takes that head, does not say so, and does not show it when asked four more times over 3.5 seconds (all within 30 seconds).
3. secret-provision: anything that ends the writer after GO before it is done; or, between its last answer before the record and GO (one
   write to the key store and a few milliseconds), the end of the writer, a kill, a run directory or a key store that cannot be looked at
   for 2 seconds, or a removal of the prepared bytes or a directory sync that fails four times in 3.5 seconds. The writer starts once per
   project, whatever happened (R6-Q1).
4. compliance-commission: the one-shot was started and did not print COMMISSIONED_CLOSED (the Ledger did not answer, the service was
   stopped). Its store is no longer empty, so it refuses `EMPTY_STORE_REQUIRED` for ever. Do NOT run it again, and a Redeploy or a Restart
   of that deployment IS running it again: close FAIL and contact the coordinator. Before you start it: the Ledger runs and is healthy.
5. Ctrl-C, TERM or HUP while a step is begun, also at the typed question of a close: close the terminal only when no command runs.
6. Compliance ran past config.load, or `railway config apply` was used, and you typed that it is so. The guard file alone ends nothing: what
   it says is recorded (`guard-doubt-<n>.json`), shown and asked back; any other answer refuses, and a wrong file is corrected.
7. A file of the run (the manifest, a record), its directory (`RUN_DIR_MISSING`), the registry of used evidence or an item of the run in the
   key store (`KEYSTORE_ITEM_MISSING`: the keychain was reset, or this is another Mac or another user: then go to the first) is damaged or
   gone. Nothing is ended by it: every command refuses. Put nothing back and take nothing away, and contact the coordinator: only with the
   exact files can the run go on. `stop` stops the run all the same.
8. control-activation or schedule-activation is not closed 60 minutes before the first due (11:00 UTC on the day after closed-configuration,
   Los Angeles date): both must be closed by 10:00 UTC, 02:00 in Los Angeles in winter, 03:00 in summer. The wait after a command that ran
   while the Mac's clock was ahead (`CLOCK_IS_BEHIND_THE_LAST_RECORD`) can bring this about, and row 9 too: the screen says what it leaves.
   From then on secret-provision and compliance-commission, which start only once, are not begun any more in this run, every other begin
   says that the run cannot be completed, and `status` shows `too_late`.
9. More than 6 hours pass between the last full comparison (baseline, then new-resources) and closed-configuration.
10. The keychain, or the Mac, is put back from a backup after secret-provision or compliance-commission was begun (`ONE_TIME_LATCH_LOST`),
   or the record of that step is gone (`ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE`; also when a begin that was cut off before its record
   left no prepared bytes): the step can never start again, in any run. Look on Railway first, then contact the coordinator. The runner
   itself never removes those bytes (`.new-...`) while the step has no record, also not after a disk that gave no answer; do not remove them
   either.
11. A command is killed while the keychain waits for an answer, the same command is given again and passes, and only then does the first
   one's write reach the keychain (`CHAIN_HEAD_MISMATCH`, "it names another writing"). The files are right, the key store is not, and the
   runner never corrects it. So, after a kill: if macOS still asks for the keychain password, press Cancel there before you give any
   command.
12. At capacity a store holds: too large, too many files, or not enough free space for a backup (`CAPACITY_HOLD:<store>:<reason>`). Nothing
   is ended, but the step cannot be closed as long as it is so, and there is no way out for you: a volume that was enlarged refuses every
   later export of the plan (`VOLUME_FACTS`, 5000 MB) and cannot be made smaller again. The freeze cannot see it: an export shows the size
   of a volume, not how full it is. So look at the free space of the five volumes on Railway before the freeze.
<!-- lost runs: end -->

While production-branch-repoint is only begun there is a way back: see "The way back while the repoint is only begun" below.

**Which services must run a step's change.** A setting or a name that is only staged does nothing. The runner asks for a deployment it did
not know before the step, created after the step's begin:

| Shown at | Services |
|---|---|
| closed-configuration close (`converged_export`) | all seven services of the phase, also one that is not in `staged_services` [Round 23], with the status Railway shows (Compliance may show CRASHED: it stops at config.load by design here). If Railway deployed nothing for a service because no value of it changed: [Round 28] open its newest deployment first, the begin screen (`about_the_new_deployments`) says when a Redeploy is right and when to contact the coordinator |
| the close of every other step that changes a service (`--production-export`) [Round 30] | every service the step changes; the repoint: none has to be new; crash-notification: backup-trigger, CRASHED |
| capacity close (`end_state_export`) | EVERY service: a deployment created after the last step that changed it [Round 21: after the COMMIT that step's close gave, `committed_at`; schedule-activation: after its readback], and running |

[Round 28] ledger-switch and owner-limits are committed WITH Deploy: only that brings the owner image and the limits alive. [Round 30] Their closes show it in the export. routing deploys the Ledger once more (a Redeploy of the one that ledger-switch made), the owner activations deploy the owners again. An honest sitting needs no extra
redeploy at the end, if each step that says "deploy" was deployed after its begin. After crash-notification backup-trigger is down:
schedule-activation tells you to press Deploy for its staged changes (never Redeploy: that repeats the crash if a start command made it), and its close asks for that deployment (`trigger_runs`). If the capacity close names a service: deploy it once more (Redeploy on the row of its newest deployment: it takes today's variables and that deployment's own start command,
so look at that command first), look at its health again, take a fresh export, close again. No earlier step is judged again. A redeploy at that point changes none of what they recorded: the
backup proof is about stored data, the crash email was received, the observer keeps its first due on its volume (to be confirmed
on Railway). The runner does not check the health of a service redeployed there: that is your look.

**`committed_at`: when you committed** [Round 21]. A deployment made before the commit does not run the change, although it is newer than the begin. So
the close files of closed-configuration, secret-commit, compliance-commission [Round 22], routing, the five owner-activations, control-activation and portal also hold
`committed_at`: the clock time just BEFORE you approved the LAST commit of the step, with the seconds and the time zone
(`2026-12-24T14:05:30-08:00`; a blank for the T, UTC for Z and a missing colon are read too). **Note it before you click**: the begin screen and
`status` of the open step remind you. If you did not note it, look at the activity of the production environment on Railway (dry-run item: where
exactly that time is shown). `COMMITTED_AT_REQUIRED`, `COMMITTED_AT_NOT_READ`, `COMMITTED_AT_NOT_AFTER_THE_BEGIN` and `COMMITTED_AT_AFTER_THE_READBACK`
leave the step open: correct the file. `DEPLOYMENT_NOT_AFTER_THE_COMMIT:<service>` and `NOT_DEPLOYED_SINCE` mean: deploy that service once more,
then read back again. Order in every one of these steps: note the time, commit, deploy, read back. At schedule-activation: read
back, wait two minutes (the clock of the Mac may be ahead), deploy backup-trigger, wait 13 minutes, export, read the log of the coordinator.
[Round 22] More about this time:
- **With the seconds** (`COMMITTED_AT_NEEDS_THE_SECONDS`): a deployment of the same minute can be older than the commit. [Round 27] Look again: the activity of the
  production environment on Railway has the time of that commit; open the entry to see the seconds. If you find none, do not make them up: contact the coordinator.
- [Round 25] **Never from the list of deployments**: a deployment is made after the commit it comes from. A time that is the creation time of a deployment in the same file refuses
  `COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:<service>`; nothing has to be deployed for it. The files of compliance-commission and portal show no
  deployment (the export beside them does), that of routing shows some: there the runner cannot see it. [Round 27] So it shows the time before the question of EVERY close with a commit, names the services whose deployments the file does not show, and asks you to look. At capacity the export shows the creation times: a
  `committed_at` that is one of them (to the second) counts for nothing there; the begin of the step counts, nothing has to be deployed for it, and the screen names the services to look at.
  [Round 27] It does not matter for which service the time was typed: each is compared with the deployments of ALL services, those in the file and those any earlier step showed.
  [Round 26] Times are compared to the second when one of the two has no fraction. In a close file that shows a deployment of the very same second the runner names the service and asks: a quick commit
  can be like that, a copied time too.
- [Round 28] **What a button on Railway starts** (practice project, 2026-12-25). *Deploy* of staged changes: the settings as they stand, variables and start command, also those saved earlier. *Redeploy*, also of an old
  deployment: today's variables, but the start command of the deployment it repeats. *Restart*: neither, the same deployment as it was. *Rollback*: the old variables AND the old start command. After a Redeploy or a Rollback the
  settings of the service, and so every export, go on showing the new ones. **The only place that shows what runs is the page of that one deployment: Deployments, View logs, Details, Configuration, Deploy, Start command.**
  So a changed start command comes alive only by Deploy of the staged change, never by Redeploy. For images, limits and the cron on a Redeploy nobody knows it yet: contact the coordinator before you rely on it.
- [Round 28] **Three closes ask for the start command that really runs**, copied from the page of that one deployment: compliance-commission (`after_the_one_shot`), closed-configuration (`own_start_commands`: coordinator, observer,
  backup-trigger) and schedule-activation (`trigger_runs`). `START_COMMAND_NOT_THE_PLANS:<service>`: the settings may be right, that deployment is not. Do not press Redeploy, it repeats the same command.
- [Round 28] **The Ledger's way back at ledger-switch: Railway's Rollback button first** (practice project, line 10: old variables AND old start command at once; its window says the build too, so no new build is expected; an image was
  not tried). Press Rollback on the recorded legacy deployment, look at the page of the new deployment and that the Ledger answers. The settings go on showing the NEW values until you put them back: do that next, and commit it without
  deploying (Alt + Deploy), so that a later Deploy does not bring them again. Only if Railway offers no Rollback there: put the same things back and compare, then Deploy.
- [Round 28] **Any other rollback after a commit: first the variables, then Deploy.** A Redeploy of the old deployment takes the NEW variables: the legacy Ledger would start with PORT 27001 and nobody would reach it. Keep the compared staged
  diff of closed-configuration, ledger-switch and owner-limits: for a rollback put source, settings and variables of the touched services back to the old side of it. The rollback of the step names
  them.
- [Round 28, D11 as Andre approved it on 2026-12-25] **compliance-commission deploys twice.** First Deploy: the one-shot, once. Then stage the start command back to none and press Deploy again: Compliance ends at config.load, that is
  right. Without the second Deploy the newest deployment stays the one-shot, and any later Redeploy or Restart runs it again. The close asks for the second one (`after_the_one_shot`): `COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT`,
  `COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN` and `COMMISSION_COMPLIANCE_ENDED_ELSEWHERE` say what to do. Later, if anything asks for one more deployment of Compliance, open its newest deployment first: if it shows
  `compliance_commission.py`, do not redeploy and do not restart it, contact the coordinator.
- [Round 26] **After a commit, until capacity is closed: no rollback, and no deploy or redeploy by hand**, but where the runner or this checklist asks for one, and never of an older
  deployment. [Round 27] Only a step's own `rollback` orders an older one: those of the repoint, merge, secret-commit and, if nothing was changed for the crash, crash-notification: there only the old image
  is wanted; and ledger-switch, by the button Rollback: there the old variables are wanted too. [Round 28] Every other rollback first puts the variables and settings back, then presses Deploy: next paragraphs. A rollback brings back the old image AND the old variables as a new deployment. Do not commit without deploying (Alt + Deploy, Alt+Shift+Enter), but where a step
  says so. What each button starts: next paragraph.
  **Not seen by the runner:** exports show the settings of a service, not those its process was started with. Of detection, orchestrator, stripe-gateway and backup-trigger nothing in the sitting shows it. No file shows that, so it is asked at the close of every step that orders a commit or a deployment [Round 28: also production-branch-repoint, ledger-switch, owner-limits, crash-notification and schedule-activation], and at capacity.
  [Round 27] It is a question of its own, before the CLOSE question. Only if you know that nothing was done by hand, type the words it asks for. If something was done, or if you do not know, type anything else (not Ctrl-C):
  the close refuses `HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR`, that is written down like a doubt (`guard-doubt-<n>.json`, kind HAND_DEPLOYMENT; `status` and every later begin and close show it), and the step
  stays open. Write down what was done, on which service and when; change nothing on Railway; call the coordinator.
  **Limit:** a rollback that you do not know of is not seen.
- **Several commits in one step.** One time is always enough: the time of the last commit; then every service has to be deployed after it. If you commit service by
  service and deploy each after its own commit, note the time of each and give `"committed_at": {"coordinator": "...", "observer": "..."}`: a time for every
  staged service and no other (`COMMITTED_AT_SERVICES`). Each deployment is then compared with its own commit. [Round 23] Not at compliance-commission and portal: their
  files list no staged services, so they take one time only, and their screens offer nothing else.
- **Nothing staged at secret-commit.** If the export at its begin shows no staged change, the names are live already: there is no commit, and `committed_at` is left out. The
  begin screen says so.
- **Read everything after the last commit**: every `captured_at` in the file, the converged values, the live names, the start command of the commissioning and the deployment after it too.
  `COMMITTED_AT_AFTER_THE_READBACK` names the readback that is older (`read_before_the_commit`).
- A refusal because of the deployments names ALL services to deploy once more (`deploy_once_more`, with the reason of each under `why`), and all that are only starting
  (`wait_for`), not one after the other [Round 23: also a deployment shown before, an older one, one that is gone, and a service that is down].
- The note of capacity names services deployed again after their health was read at their activation: look at them once more.

**Deployment status.** Every export must show `status` for every deployment, from the first one on (the freeze refuses
`BASELINE_FIELD_MISSING:service.latestDeployment.status`). Known words: SUCCESS; SLEEPING (running only where app sleeping is on);
BUILDING, DEPLOYING, INITIALIZING, QUEUED, WAITING, REMOVING (`SERVICE_NOT_RUNNING_YET`: wait and export again); FAILED, CRASHED, REMOVED,
SKIPPED, NEEDS_APPROVAL (`SERVICE_NOT_RUNNING`: redeploy and export again). Any other word refuses by name,
`DEPLOYMENT_STATUS_NOT_KNOWN:<service>:"<word>":ASK_THE_COORDINATOR`. What Railway really shows for each case is a dry-run item (item 4); it was not seen yet.

**No deployment is later than the export that shows it** (`BASELINE_DEPLOYMENT_AFTER_THE_EXPORT`): take the export again.

**The four images before the repoint.** `begin production-branch-repoint` needs `--evidence <file>`:
`{"captured_at": <instant>, "ledger_log_path": <LEDGER_LOG_PATH as the service ledger has it now>, "services": {"detection":
{"deployment_commit": <40 characters>, "image_sha256": <64 characters>, "deployment_id": <UUID>, "deployment_created_at": <instant>,
"deployment_status": <Railway's word>}, "ledger": ..., "orchestrator": ..., "stripe-gateway": ...}}`. Take each row from the page of its own
service, of the deployment that RUNS (a newer one can have failed: `IMAGES_BEFORE_NOT_RUNNING`). Two equal digests refuse
(`IMAGE_DIGEST_OF_TWO_SERVICES`: each of the four has its own Dockerfile), and so does the image of any other service
(`IMAGE_DIGEST_OF_ANOTHER_SERVICE:<service>:<whose it is>`; the portal's image is asked the same at the close of capacity). The screen
shows each digest with its service: compare it with Railway before you confirm.

**The Ledger's path** [Round 21]. `ledger_log_path` must be the value ledger-switch will set, at the begin and at the close
(`LEDGER_LOG_PATH_NOT_THE_PLANS`; the screen shows both). With another one the new Ledger would open a new, empty file. Look at it before the
sitting: if production has another path, the topology file must change and a new plan be frozen.

**The file of the begin is a claim** [Round 21; it replaces `images_again`]. The close says for itself, per service, what runs now and, under `before`,
the deployment that ran when you read the file of the begin (`deployment_id`, `deployment_created_at`, `deployment_commit`, `image_sha256`). Read `before` on Railway
again (open the earlier deployment); do not copy it from the file of the begin. Where it differs from that file or from the baseline export, the close asks,
service by service:
- the DIGEST differs: the screen hides the last 12 characters of both. Either the file of the begin was copied wrong, or the image was CHANGED: both look
  the same here. Open that deployment on Railway, and type the last 12 characters of its digest. If they are not those of your close file, the close refuses
  (`REPLACEMENT_NOT_CONFIRMED:<service>`) and the step stays open: correct the close file. If the image really changed, the right file says
  so (`REPOINT_IMAGE_CHANGED`): redeploy the deployment that ran before, and read back again.
- only the id or the creation time differs: type `REPLACE <service> <chain head>`.
The record keeps what was replaced and how it was confirmed. A digest that is wrong in the same way in both files is not noticed, and merge then
refuses for good.
[Round 22, 23] `BEFORE_WAS_MADE_AFTER_THE_BEGIN:<service>`: the deployment under `before` was created after the file of the begin was read, so it cannot be the one that ran then:
something was deployed since, by the change or by Railway, perhaps before you typed BEGIN. Change nothing on Railway between that file and BEGIN. Give the earlier one. If its image is another one than the image of now, redeploy that earlier deployment and read back again. A deployment id that the file of the begin gave to
another service is asked at the terminal, and both services are named.

**The way back while the repoint is only begun** [Round 21, tested]. As long as production-branch-repoint has not PASSED, the run can be given up: put the
source branch back (the rollback of the step), redeploy, then a new run in a new directory with a new baseline export. The old run may be closed FAIL or left as it
is. After the PASS there is no fresh-run recovery, as before.

**One wrong copy in a file, seen later.** The other values a later file is compared with are a deployment's id and its creation time
(`DEPLOYMENT_CREATED_AT_CHANGED:<service>`, `DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:<service>`). First look whether the NEW file is wrong. If
an earlier file was, the way out is one more deployment of that service (redeploy its current one: same image, same settings), then the
files again.

**Evidence is claimed before the record.** A close that is refused after that keeps the evidence for this run and this step: give the same
command again. No other step or run can use it. A claim whose step was then closed with other evidence harms nothing.

**Also.**
- On a Mac every file and record of a sitting is written through to the disk itself (`F_FULLFSYNC`), not only to the drive's cache. A whole
  sitting does this about 350 times.
- `provision_operator.py --apply` typed by hand refuses (`WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY`).
- `CLOCK_IS_BEHIND_THE_LAST_RECORD` [Round 22: at every begin and close]: `WAIT_<n>_SECONDS_AND_TRY_AGAIN`, or, from two minutes on,
  `IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT`. Nothing is begun or closed by such a refusal. [Round 23] The runner cannot know which
  clock was wrong, the one now or the one that wrote the last record. Compare the Mac with https://time.gov or a phone:
  - They differ: the clock of the Mac is wrong. Turn on "Set time and date automatically" and give the same command again.
  - They agree: the Mac was ahead when the last record was written. NEVER set it to another time than the network's: what Railway shows would then be
    older than your steps, and they could not be closed. Wait until the time the screen names (`wait_until`), then give the same command again. What
    was read, committed or deployed before that time counts as older: read it again then; the close says what to deploy once more. The screen also says what the
    wait leaves of the 6 hours and of the hour before the first due. If nothing is left, this run is lost (list "How a run can still be lost").
- [Round 22] `CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN`: `crashed_at` is later than `captured_at`. Read the same crash again; no second one is needed.
- [Round 22] `GUARD_AND_EXPORT_DISAGREE:GUARD_OLDER_THAN_THE_DEPLOYMENT:READ_BOTH_AGAIN`: Compliance was deployed after the guard was read. Read the guard, then the export.
- [Round 22] What the export of the FREEZE showed counts as seen: a rollback made between the freeze and the baseline refuses
  (`DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST`): deploy that service once more, or freeze again. An admission plan is frozen from an export made after the last record of sitting 1
  (`BASELINE_NOT_AFTER_SITTING_1:EXPORT_AGAIN`), and knows every id sitting 1 recorded.
- A run directory is bound by its path and inode. A restart changes neither. A restored backup is another directory: `status` says what
  every command will say, `RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR`. [Round 21: looking at such a
  directory never ends the run, whatever it holds: a backup, another run, nothing. Only a STOP file in it counts: it cannot be told from a
  person's stop.]
- `INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY`: nothing was begun; make a new directory.
- An entry of `admission_changes` that could never pass (a volume's id, service, path, size or region; mounts; the start command of
  coordinator, observer or backup-trigger; isEphemeral) refuses where it is written: `NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK`. Put
  production back as sitting 1 left it. Whether a grown volume may be approved is a question for Andre.
- A guard file that begins with a byte-order mark: `EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE`, nothing begun.

**Evidence files, key by key** (written by `devtools/gate5_tests/evidence_table.py` from what the runner accepts; a test compares them):

<!-- evidence table: begin -->
| Step | File | Keys |
|---|---|---|
| baseline | close `--evidence` | a full export |
| production-branch-repoint | begin `--evidence` | `captured_at`, `ledger_log_path`, `services`: detection, ledger, orchestrator, stripe-gateway (`deployment_commit`, `deployment_created_at`, `deployment_id`, `deployment_status`, `image_sha256`) |
| production-branch-repoint | close `--evidence` | `captured_at`, `ledger` (`ledger_log_path`, `restart_policy_after`, `restart_policy_before`, `settings_changed`, `variable_names`, `volume_id`, `volume_mount_path`), `services`: detection, ledger, orchestrator, stripe-gateway (`before` (`deployment_commit`, `deployment_created_at`, `deployment_id`, `image_sha256`), `branch_head_commit`, `deployment_commit`, `deployment_created_at`, `deployment_id`, `image_sha256`, `source_branch`, `source_repo`), `unrelated_staged_changes` |
| production-branch-repoint | close `--production-export` | a full export |
| merge | close `--evidence` | `checked`, `main_merge_commit`, `result`, `reviewed_head_commit`, `services`: detection, ledger, orchestrator, stripe-gateway (`captured_at`, `deployment_commit`, `deployment_created_at`, `deployment_id`, `image_sha256`, `source_branch`, `source_repo`) |
| merge | close `--production-export` | a full export |
| new-resources | close `--evidence` | a full export |
| closed-configuration | begin `--evidence` | a full export |
| closed-configuration | close `--evidence` | `backup_first_due_utc_seconds`, `captured_at`, `committed_at`, `converged_export` (a full export), `converged_values` (`captured_at`, `roles` (by service: name and value)), `own_start_commands` (`captured_at`, `services`: backup-trigger, coordinator, observer (`deployment_id`, `start_command`)), `readback_matches_frozen_plan`, `staged_services`, `unrelated_staged_changes` |
| secret-provision | begin `--evidence` | a full export |
| secret-commit | begin `--evidence` | `captured_at`, `compliance_deployments` (a list; each row: `deployment_status`, `stopped_at`), `compliance_variable_names`, `railway_config_apply_used` |
| secret-commit | begin `--production-export` | a full export |
| secret-commit | close `--evidence` | `captured_at`, `committed_at`, `live_names_captured_at`, `live_variable_names` (by service: names), `readback_matches_frozen_plan`, `services`: detection, ledger, orchestrator, stripe-gateway (`captured_at`, `deployment_commit`, `deployment_created_at`, `deployment_id`, `image_sha256`, `source_branch`, `source_repo`), `staged_names`, `staged_services`, `unrelated_staged_changes` |
| secret-commit | close `--production-export` | a full export |
| compliance-commission | begin `--evidence` | `captured_at`, `compliance_deployments` (a list; each row: `deployment_status`, `stopped_at`), `compliance_variable_names`, `railway_config_apply_used`, `staged_on_compliance` (`LEDGER_SERVICE_URL`, `start_command`), `unrelated_staged_changes` |
| compliance-commission | begin `--production-export` | a full export |
| compliance-commission | close `--evidence` | `after_the_one_shot` (`captured_at`, `deployment_created_at`, `deployment_id`, `log_ends_at`, `start_command`), `committed_at`, `listener_started`, `log_sha256`, `passes` (a list; each row: `existing_store`, `log_records`, `proposal_id`), `scheduler_started`, `seed_approved`, `seed_sha256`, `start_command_captured_at`, `start_command_readback`, `state` |
| compliance-commission | close `--production-export` | a full export |
| ledger-switch | close `--evidence` | `captured_at`, `compliance_names_captured_at`, `compliance_variable_names`, `readback_matches_frozen_plan`, `staged_services`, `unrelated_staged_changes` |
| ledger-switch | close `--production-export` | a full export |
| routing | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `services`: detection, orchestrator, stripe-gateway (`captured_at`, `deployment_commit`, `deployment_created_at`, `deployment_id`, `image_sha256`, `source_branch`, `source_repo`); ledger (`captured_at`, `deployment_created_at`, `deployment_id`, `image_sha256`, `source`), `staged_services`, `unrelated_staged_changes` |
| routing | close `--production-export` | a full export |
| owner-limits | close `--evidence` | `captured_at`, `readback_matches_frozen_plan`, `staged_services`, `unrelated_staged_changes` |
| owner-limits | close `--production-export` | a full export |
| owner-activation:ledger | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `staged_services`, `supervisor_logs` (`ledger` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `unrelated_staged_changes` |
| owner-activation:ledger | close `--production-export` | a full export |
| owner-activation:legal | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `staged_services`, `supervisor_logs` (`legal` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `unrelated_staged_changes` |
| owner-activation:legal | close `--production-export` | a full export |
| owner-activation:compliance | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `staged_services`, `supervisor_logs` (`compliance` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `unrelated_staged_changes` |
| owner-activation:compliance | close `--production-export` | a full export |
| owner-activation:finance | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `staged_services`, `supervisor_logs` (`finance` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `unrelated_staged_changes` |
| owner-activation:finance | close `--production-export` | a full export |
| owner-activation:seo | close `--evidence` | `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `staged_services`, `supervisor_logs` (`seo` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `unrelated_staged_changes` |
| owner-activation:seo | close `--production-export` | a full export |
| control-activation | close `--evidence` | `alert_delivery_receipt_id`, `captured_at`, `committed_at`, `readback_matches_frozen_plan`, `seo_capabilities_by_env`, `staged_services`, `supervisor_logs` (`compliance` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `coordinator` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `finance` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `ledger` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `legal` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `observer` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `seo` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `through_the_coordinator`, `unrelated_staged_changes` |
| control-activation | close `--production-export` | a full export |
| crash-notification | close `--evidence` | `captured_at`, `crashed_at`, `deployment_created_at`, `deployment_id`, `deployment_status`, `matching_email_received`, `service` |
| crash-notification | close `--production-export` | a full export |
| schedule-activation | close `--evidence` | `captured_at`, `cron`, `first_due_utc_seconds`, `supervisor_logs` (`coordinator` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`), `observer` (`captured_at`, `deployment_created_at`, `deployment_id`, `lines`)), `trigger_launch_enabled`, `trigger_runs` (`captured_at`, `deployment_created_at`, `deployment_id`, `start_command`) |
| schedule-activation | close `--production-export` | a full export |
| backup-proof | close `--evidence` | `checked`, `result` |
| schedule-removal | close `--evidence` | `checked`, `result` |
| portal | close `--evidence` | `checked`, `committed_at`, `result` |
| portal | close `--production-export` | a full export |
| capacity | close `--evidence` | `end_state_export` (a full export), `measured_at`, `portal_health_read_from`, `stores` (by owner: `available_bytes`, `source_bytes`, `source_files`) |
| baseline (admission run) | close `--evidence` | a full export |
| capacity (admission run) | close `--evidence` | `measured_at`, `stores` (by owner: `available_bytes`, `source_bytes`, `source_files`) |
| admission (admission run) | close `--evidence` | `admission_run_id`, `checked`, `result` |
<!-- evidence table: end -->

**What a refusal shows (round 24).** The last line has the code. A line before it that begins with `{"how":` says in words what to do next. A file that is too old
(`..._NOT_FRESH`) also says what is too old, how old it is and how old it may be. At such a refusal nothing was begun or closed: only the reading is done again.
[Round 25] Every refusal of a command has that line [Round 27: also a program that was started wrongly, was interrupted while it loaded (`INTERRUPTED_WHILE_THE_PROGRAM_LOADED`: give the command again) or lacks a file (`CODE_FILE_MISSING`: coordinator)], or one that begins with another word and says the same (`next`, `the_step_is_begun`, `the_step_is_closed`). Not a word of the command itself that is mistyped
(the program then shows how it is used). The line `{"this_command":` says what your command did, and only that line does: "it recorded nothing", what it wrote although no step came of it [Round 26], "the step IS begun", "the step IS closed PASS", or
"the run is stopped". It is missing where the runner could not prove it: then give `status`. If the step IS begun or closed, never give the same command again, whatever else stands there: `status` says what
comes next. A refusal that says that the disk or the keychain gave NO ANSWER is no damage: give the same command again, move nothing and put nothing back.
`status` of a stopped run shows `stopped_because`: what the STOP record says the cause was.
`capacity_report.py` takes the file with the measurement alone, or the close file of the step; a file it cannot use (a link, another encoding, a byte order mark, damaged) is refused with the same word as the runner's and with what to do.

**What the runner does not see (declared in round 24).**
- A kill of the runner after FAIL is typed and before its first marker is written loses that answer: the step is still open. Give the same close with FAIL again.
- The same confirmation phrase typed for the same question a second time is accepted: it proves that somebody typed it, not that he looked again.
- `alert_delivery_receipt_id` is your word: a value this run knows is refused, but an id of something else that the run has never seen (a new deployment, for example) passes.

**An example of every file** is in `docs/deploy/gate5-examples/`: `<step>.begin.json`, `<step>.production-export.json` or `<step>.close.json`, and
`full-export.json` for every full export. `guard-words-for-stopped_at.json` is no example of a file: it lists the four words of the Compliance guard [Round 26]. They are written by the same tool; a test gives each of them, with the ids, digests and times of that
sitting put in, to the real begin and close. The ids and digests in them are numbered (`...0001`): never copy one into a real file.

**The Compliance guard** (the `--evidence` file of `begin secret-commit` and `begin compliance-commission`; Q-b, Andre 2026-12-24 13:51 PT). The rows of `compliance_deployments` take
exactly `deployment_status` and `stopped_at`, both text, as in `secret-commit.begin.json`.
- [Round 26] **The file is read once and judged in this order:** size, plain UTF-8 text (no byte order mark), nothing that looks like a password or key, its form, then its rows. A file that
  fails one of the first four is refused (`EVIDENCE_TOO_LARGE`, `EVIDENCE_NOT_UTF8`, `EVIDENCE_HAS_A_BYTE_ORDER_MARK`, `EVIDENCE_MAY_CONTAIN_SECRET`, `EVIDENCE_...`,
  `GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN`): it is not shown, not kept, and you are asked nothing about it. The refusal names each fault, a row and a key by its
  number. **Nobody has judged such a file:** look on Railway yourself whether Compliance ran past config.load. Such a file, and a row with a word that is not accepted, leaves a record
  `guard-doubt-<n>.json` of the kind UNJUDGED: when, which step, which row or why, and the file's sha256; no text of the file. `status` and every later begin show it, also after a corrected file.
  [Andre 2026-12-25 13:56 PT: a damaged or wrongly formed guard file is refused and recorded UNJUDGED, not asked about; it changes in this point his Q-b of 2026-12-24 13:51 PT and his rule of 2026-12-25 08:06 PT.]
  One record for the same file and step, at most 200 in a run (then the refusal says that it was not recorded). [Round 27] **Which files leave one:** every file that was read and that nobody could judge: no JSON, no
  plain UTF-8, a byte order mark, an empty file, a picture, an export that is cut off or has such a mark, something like a password in it, the guard of the other step, a wrong form (also more than 1000 rows), a word that is
  not accepted. **Which leave none:** whole JSON without any key of the guard (the right export given in the wrong place), a file of the runner itself, one that is too large or could not be opened, a row that only has to wait.
  What such a file states all the same (a Railway config apply, a row past config.load) is named on the screen and kept in the record only if the file is whole JSON in plain UTF-8 (a wrong form, more than 1000 rows, a word that is not accepted, something like a password in it). [Round 28] **Of a file that cannot be read as that (a comma is missing, cut off, a byte order mark, UTF-16, one wrong character, a picture, empty) nothing is named and nothing of what it said is kept**, only that there was such a file: look on Railway yourself whether Compliance ran past config.load. The guard of the other step refuses `THIS_IS_THE_GUARD_OF_<step>:...`.
- [Round 26] **Did Compliance run past config.load? Then write exactly `past config.load`. If you do not know, look at its log on Railway. If you still cannot tell, call the coordinator.**
  `stopped_at` takes exactly four words (`deployment_status`: the word Railway shows): `past config.load` (its log goes further: that must not be), `""` (Railway still works on it),
  `never started` (no process of ours ever ran; Andre 2026-12-25 08:06 PT, for NEEDS_APPROVAL 10:51 PT), `config.load` (its log ends there). No other word, such as `listener`, is taken for one of them. What the runner makes of a row:

  | `deployment_status` | `config.load` | `never started` | `""` | `past config.load` |
  |---|---|---|---|---|
  | CRASHED | good | not a row | not a row | asked back |
  | FAILED, REMOVED | good | good | not a row | asked back |
  | SKIPPED, NEEDS_APPROVAL | not a row | good | not a row | asked back |
  | BUILDING, DEPLOYING, INITIALIZING, QUEUED, WAITING, REMOVING | wait | wait | wait | asked back |
  | SUCCESS, SLEEPING | wait | not a row | wait | asked back |

  [Andre 2026-12-25 13:56 PT; it changes his Q-f of 2026-12-24 07:09 PT: SUCCESS, SLEEPING and REMOVING beside `config.load` or `""` wait; they are no longer asked back as what must not be.]
  Not a row, and any other word, also in other letters or with a blank (`Crashed`, `config load`): `GUARD_EVIDENCE_MALFORMED:...`, with the accepted words. Wait:
  `COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN`: right after a deployment Railway shows such a word for a few minutes. Look again in 5 minutes. Still SUCCESS or SLEEPING after 15 minutes:
  do not look again, contact the coordinator, whatever its log says [Round 27]; if it goes further than config.load the row says `past config.load`. Still another of these words after 15 minutes: the same.
- [Round 25, Andre 2026-12-25 08:06 PT; Round 26] **Only you end the run by it.** If a row says `past config.load`, or `railway_config_apply_used` is true, the runner records that doubt
  (`guard-doubt-<n>.json`, never removed), shows the rows it is about first and how many are left out, and asks once, for both facts together. `COMPLIANCE RAN PAST CONFIG.LOAD` or
  `RAILWAY CONFIG APPLY WAS USED` counts only for a fact that the file states, and only if you saw it on Railway: then the run is stopped for good. No step needs the phrase. Any other answer, also a
  phrase that is not exact, and no terminal refuse `THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED`; Ctrl-C refuses `INTERRUPTED_NOTHING_BEGUN`. If the file was wrong, give a new
  one. If it is as the file says, or you are not sure: change nothing on Railway, leave the step as it is and contact the coordinator.
- [Round 26, 27] `status` shows every doubt of the run whole, an admission run also those of its sitting 1. Every later begin and close shows them before its own screen, one line each, the newest five, and how many more there
  are. A guard that was read before a doubted one refuses `GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN`. [Round 28] **A doubt counts from the moment the runner wrote it down**, whatever time stands in
  the doubted file. So after every refusal that leaves a record, read the guard on Railway once more, write the time of that reading, and save a new file: the old file with its fault corrected is refused as older, and so is a file
  that was saved on this Mac before the other one was given. If the clock of the Mac was ahead then: `GUARD_OLDER_THAN_A_DOUBT:THE_CLOCK_WAS_AHEAD`, once. The runner writes the time down (kind CLOCK_WAS_AHEAD). See that the clock is right (set automatically), read the guard and the export again, and give the same begin with the new files: only a guard that was read after that time counts. `GUARD_OLDER_THAN_A_DOUBT:NOT_KNOWN_WHICH_CAME_FIRST` [Round 28]: the clock was changed and the guard was read in the half hour before the other file was given: wait until the time that the line names is over, then read again. If the clock is not right, or if it says `CLOCK_WAS_AHEAD:NOT_WRITTEN_DOWN:CONTACT_THE_COORDINATOR`: contact the coordinator. If the doubt cannot be written (a full disk), the refusal says what the file states and asks nothing.
- [Round 27] **The guard and the export beside it are compared in both facts:** the status word of the latest deployment, and where it ended (`log_ends_at` in the export, `stopped_at` in the guard). One says `config.load`
  and the other `never started`: `GUARD_AND_EXPORT_DISAGREE:place:READ_BOTH_AGAIN`. **Limits:** a row of the guard names no deployment, so with two rows of the same status word the runner cannot see which of them is the latest.
  Text pasted among `compliance_variable_names` that looks like a name of a variable (capitals, digits, `_`) is shown on the screen, in quotes, and kept nowhere: never paste a value there.
- [Round 23] One row for EVERY deployment of Compliance, not only the latest: at least as many rows as the freeze, this run's records and the export beside the guard
  show different ones. Fewer refuses `GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:<rows>_OF_<known>`, names them, and nothing is begun. A deployment that was
  replaced has `deployment_status` REMOVED, and `stopped_at` `config.load` if its log ends there. One that Railway does not list any more: REMOVED, and `stopped_at` as you read it when it was
  the latest. **If the log of a deployment of Compliance ends elsewhere, or nobody knows where it stopped: give no guard, type nothing, leave the step as it is and contact the
  coordinator.** Nothing is lost by waiting. [Round 26: no row ends the run by itself; see the table above.]

**Decision fingerprints.** No decision text changed in Round 20: D01 stays `b50b1a14`, D07 stays `f391adba`.
