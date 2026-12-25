# Gate 5 cutover contract — preparation only

No command in this document is permission to deploy. The rollout is HOLD until the exact final source, image digests, offline review, CI, production readback and founder approvals are recorded. `deploy/gate5/topology_plan.json` is a desired-state input contract, not an apply plan. Existing `.railway/railway.ts` does not yet implement the backup topology and must not be applied as a complete cutover.

## Mandatory sitting hard stops

1. **Before any production write:** read the production environment's own `createdAt` and record its exact project/environment identity. It must be later than October 16, 2025. Missing/ambiguous dates or an older environment stop rollout with the IPv4-only wrappers. Repository creation dates and the new throwaway environment are not substitutes.
2. **Steps 4/5, traffic reopening:** after all five stores are locally sealed and verified, restart the applications, verify all-five readiness, then exercise the coordinator's existing publish/reopen operation and prove an authorized business request crosses the front door. Supervisor `/health`, `READY_CLOSED`, or the platform test alone do not prove traffic reopened. Keep new client admission disabled until the full backup/restore gate passes.
3. **Nightly schedule:** set the explicitly approved UTC cron, first-due timestamp and observer cadence; read them back from the exact production trigger/observer. Confirm the launch enablement and absence of unintended schedules. A local proposal or successful submission is not schedule readback or backup completion. Do not apply the partial SDK adapter to remove an unknown existing schedule.
4. **First real B2 backup and restore:** complete the first Railway backup, verify all five remote snapshots and catalog, then restore from B2 alone into separately approved empty targets. Check application recovery, money reconciliation and acceptance replay; prove target deletion and report posted cost with billing lag. Stop/rollback on failure. No clients before this passes.

The accepted November 7 throwaway run proved image pulls, `/data`, networking, native start/stop, encrypted local seal and restart into `READY_CLOSED`. It did not explicitly test forced kill/CAP_KILL, OS PID limits, schedules, traffic reopening or remote upload/restore. No more standalone platform runs are authorized. Owner listeners on 27001/27002 now explicitly use dual-stack sockets; the founder-requested environment-date check remains a sitting hard stop.

## Production image source and platform-backup removal

Production uses **GHCR image sources pinned by immutable digest, built from the exact final reviewed release commit**, with scan evidence and OCI revision labels tied to that commit. Do not mix GitHub branch builds with these images, or reuse qualification tags as production references. The legacy `.railway/railway.ts` GitHub-source definitions are not the cutover source. Record the per-service digest manifest outside the source commit after builds to avoid a self-referential commit hash.

Preserve all existing platform `backupSchedules` through deployment and the first real B2 backup **and B2-only restore**. Only after both pass at the sitting may the separately approved removal set `backupSchedules: []`; read back the result. The partial SDK adapter no longer emits schedule deletion; omission is not proven preservation, so exact preservation binding remains an apply blocker. Legacy empty arrays are never an initial-cutover apply payload. If B2 backup or restore fails, do not remove existing schedules. This does not authorize creating paid platform backups or upgrading plans.

## Fixed decisions

- Preserve the four existing volume identities, region, size and `/data` paths. Do not migrate, replace or clear any existing store.
- No Railway platform backup schedules, Pro upgrade or secret references. Copy matching secret values directly; use references only for non-secret URLs.
- Keep automatic deployment off. Merge alone is not deployment authorization. Stage no production variables before the approved sitting.
- Run the five owners with their existing application entrypoint beneath the approved supervisor wrapper; never bypass secret-file materialization.
- Keep report delivery operator-run. Do not deploy the Gate 4 recovery harness or synthetic fixture injection.
- The first platform cold backup and remote restore are mandatory before client admission. Prior Mac/B2 proof does not establish Railway behavior.

## Deployment sequence to bind in the final manifest

1. Record rollback image/deployment IDs and settings for every affected service; verify preservation snapshot and its password-custody evidence. Keep ingress closed and scheduled trigger disabled. Do not assume that an old image remains available indefinitely.
2. Before switching Ledger to supervision, stop the existing application writers while leaving the existing Ledger available at its legacy private port 8090. Keep ingress closed and the trigger disabled. Provision the approved new Compliance volume and matching Compliance Ledger grant on that existing Ledger; validate the grant in the separately authorized commissioning sitting. Run the packaged one-shot Compliance commissioning command in explicit `legacy-pre-supervisor` phase against the newly empty `/data/compliance` store, then retain its clean close/existing-store reconstruction evidence. This seeds a proposal, not founder approval or client activation. Do not commission through supervised Ledger27001 or dependency27003. On failure retain the partial store and Ledger evidence; never wipe or retry. After successful commissioning, clean-stop Ledger before replacing its deployment. Provision the remaining approved control volumes/observer and bind existing owner volumes at `/data` without migration; supply matched credentials through the reviewed secure provisioner. See `deploy/gate5/compliance_README.md` for the exact dormant image command.
3. Deploy closed owner supervisors, then start/check native applications Ledger → Legal → Compliance → Finance → SEO. Native application health and all-five readiness must be separately proven: coordinator `/health` alone is insufficient.
4. Start coordinator against the five owners and observer. Verify authenticated control paths and dependency relays; reject private DNS/address-family mismatches. Route external departmental consumers through coordinator, not directly to owner/native ports.
5. Deploy gateway and any affected existing external consumers against the approved routes. Keep client admission closed; validate acceptance and payment-webhook refusal/replay handling without introducing a new charge.
6. Arm the approved UTC schedule and first-due timestamp; execute the initial cold backup and restore its B2 snapshots into explicitly approved isolated resources. Check application state, balances, acceptance and hashes; delete temporary resources and capture cost/absence evidence.
7. Complete the separately approved portal step below. Confirm alert delivery, operator report procedure, live billing configuration and SOW price. Open client admission only on a separate founder GO after every preceding gate passes.

These are sequencing requirements, not evidence that the current IaC/provisioner can execute them. Missing initialization, routing, limits or image bindings remain implementation blockers.

## Rollback and failure rules

Before any client data, stop on the first failed service gate. Close ingress, disable the trigger, retain the failure and sealed copies, and restore the recorded application image/configuration only after checking state compatibility. A code rollback does not roll back a volume. Never overwrite a nonempty data path or blindly copy the preservation files onto a running store.

If state compatibility cannot be demonstrated, remain closed and use the supported remote-only restore into an empty approved target. Verify application recovery and reconciliation before switching traffic. Restore/replacement resources, spending, provider effects and production changes require the sitting's explicit scope. No automatic retry beyond that scope.

The preservation repository is excluded from operational repository destinations and deletion commands by the current application guard. This is not provider-side immutability: the scoped credential can still permit manual operations. Preserve the archive independently of rotating operational slots.

## Capacity and cost qualification

The local full-owner S3 diagnostic observed Ledger 214.54 MiB under 256 MiB and other owners 270.44–283.87 MiB under 512 MiB, with no OOM in that run. These are measured test peaks, not approved production limits or monthly average usage. Existing finite capture quotas are Mac-fixture quotas and require explicit production sizing plus runtime integration. Do not silently raise Railway limits.

Official Railway documentation checked during preparation:

- [Container pricing and Hobby billing](https://docs.railway.com/pricing/plans): RAM $10/GB-month, CPU $20/vCPU-month, egress $0.05/GB, storage $0.15/GB-month; Hobby's $5 minimum includes $5 usage. Removed Hobby deployment images have a 72-hour retention policy; bind rollback artifacts before the sitting.
- [Volume limits](https://docs.railway.com/volumes/reference): Hobby defaults to 5 GB per volume and 10 volumes per project; storage includes filesystem overhead. Proposed seven volumes fit the documented count, but actual entitlement and existing project occupancy still need fresh readback.
- [Private networking](https://docs.railway.com/networking/private-networking/how-it-works): environments created after October 16, 2025 have IPv4 and IPv6 DNS; legacy environments are IPv6-only. Check the actual target before relying on IPv4 listeners.

No live account, billing or production refresh is performed by this document. No fixed total bill, unlimited growth, uptime or deployment success is promised.

## Pinned rollout inputs and manual capacity check

`deploy/gate5/release_images.json` pins the six published, scanned `f5fa44b`
images. Coordinator, observer and backup-trigger share the admin digest. The
portal is deliberately unresolved, not silently replaced with an unreviewed
image. Subsequent operator-plan commits do not change these runtime images.
`rollout_manifest.json` orders the required sitting checks; it is HOLD and is
not an API payload. CPU/RAM/PID choices and new-resource costs are separate
from the approved source-byte caps.

Andre approved `capacity_profile.json`: Ledger/Compliance 2 MiB each and
Finance/Legal/SEO 512 KiB each. Its staging/repository envelopes are derived
from the existing runtime policy. No limit is applied by these files.
At the sitting measure what is there TODAY, for all five stores: the bytes and the number of the source files, without the control and backup
directories, and the free bytes of the volume. No client is needed and no growth is written down: before opening there is no client, so nobody
can have measured any (Andre, 2026-12-24).

In each of the five owner services (`railway ssh`; it reads only; not yet tried on Railway), with the service's own name for `legal`:

```sh
python3 -c "import os,pathlib; f=[x for x in pathlib.Path('/data/legal').rglob('*') if x.is_file()]; v=os.statvfs('/data'); print({'source_bytes':sum(x.stat().st_size for x in f),'source_files':len(f),'available_bytes':v.f_bavail*v.f_frsize})"
```

Write the five answers into a private file: `measured_at` (one time with its zone, of the first of the five) and `stores`, with all five names
mapped to `source_bytes`, `source_files` and `available_bytes`. Then:

```sh
python3 -B deploy/gate5/capacity_report.py /absolute/private/capacity-measurement.json
```

The sitting runner asks the same function, so both give the same answer. `TODAY_BELOW_THE_LIMITS_GROWTH_NOT_MEASURED` (exit 0) says what it
says and no more. `HOLD` (exit 2) names every store and the reason, and `ways_out` says what to do:

| Reason | What it means | What you do |
|---|---|---|
| `HALF_OF_THE_BYTE_LIMIT_REACHED` | half of the approved source bytes are in use | leave the step open, call the coordinator; a higher limit needs Andre and new images |
| `HALF_OF_THE_FILE_LIMIT_REACHED` | 256 or more files; the daily backup refuses a store with more than 512 | delete nothing, leave the step open, call the coordinator |
| `NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP` | less free space than one backup needs (stage + repository + control reserve of `capacity_profile.json`, and 2 MiB) | enlarge the volume (Andre approves its cost), measure all five again |
| `GROWTH_IS_NOT_MEASURED_HERE` | the file has a growth in it | take it out |

`EMPTY_MEASUREMENT` names a store with 0 bytes or 0 files: a store that runs is never empty, so measure it again. A measurement older than one
hour refuses. Never raise a limit yourself.

### Growth: a rehearsal before opening, off production

```sh
python3 -B devtools/capacity_rehearsal.py --clients 50
```

It runs the real Legal, client page, Finance, Compliance and SEO on this computer with made-up clients and says so in its first line. It needs
the Python requirements of these services. The ledger's row is `CALCULATED` unless `LEDGER_BIN` names the built program. Numbers measured in
production replace it.

Run of 2026-12-24 (agreement 24 KiB, statement of work 8 KiB, both assumed):

- **3 clients with a clear margin**, with today's caps. Legal is at half of its bytes at client 4 and refused at client 8, SEO at 16, Finance at 33,
  the ledger at 87. Files are no longer the limit: a store is backed up as one archive and may have 512 files, which Legal reaches at client 102.
- **With no client at all** Compliance's own scheduler fills its store to the limit in about two months, and with the audit desk's hourly record
  the ledger in about 39 days.
- "Refused" means: the services stay open and serve clients, and there is NO new backup of any of the five stores until it is resolved.
  Somebody must act at half of a limit.

### Proof of the backup, off production

```sh
python3 -B devtools/backup_proof.py restore
```

Backs up five stores of the size of a year with 50 clients, deletes them, restores them with the restore program of the image and starts the real
services on them. It uses larger caps than the approved ones, for itself only, and a local folder in place of B2. `moments` shows why one store
cannot be backed up apart from the others: no service accepts a ledger of another moment.

No client is kept out because growth was not measured. The limits of the backup stay; they are the coordinator's and Andre's to raise in time.

## Portal sitting step — after backup proof, before client admission

The saved production baseline contains no client-portal service. Claude approved
its standalone build from f5fa44b; publication is pending. The six backup image
pins remain unchanged. Do not publish or create a portal during preparation.

1. Founder supplies one packages-only token through hidden Docker login. Push
   the scanned standalone portal image. On denial stop: the earlier registry
   denial is unexplained, not proof of a corrupt package. Only the founder may
   inspect and explicitly delete the leftover package before a fresh push.
2. Record the registry digest, match it to the scanned image, make the package
   public with approval and verify anonymous linux/amd64 pull. Log Docker out
   and have the founder revoke the token.
3. Obtain explicit approval for the new Railway client-portal service, its
   public web address and incremental monthly cost. Use no backup wrapper or
   data volume; provision matching secrets directly and references only for URLs.
4. Verify public health and the actual contract acceptance flow. Client
   admission stays closed until this passes. No acceptance on a client's behalf.
