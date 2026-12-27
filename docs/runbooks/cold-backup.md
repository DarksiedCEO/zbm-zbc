# Cold backup: first-client rollout boundary

This package is disabled by default. Merging code does not activate backups or authorize deployment. Activation requires a separately approved platform rehearsal, measured sizing/costs, actual alert delivery and supervised remote restore. Normal application Docker images remain non-root; the optional supervisor wrapper is explicit and must be built from the exact approved base image digest.

## Fixed sequence

Close ingress with503 and Retry-After. Stop the fixed application writers normally and acquire exclusive store locks. Capture and verify all five encrypted local repositories. Restart existing stores behind readiness checks, then reopen. Upload immutable sealed copies after reopening; verify each exact remote snapshot and the complete catalog before removing any local copy. Upload failure retains the copies, alerts, marks the backup failed, and leaves recovered business admission open.

The five members are Ledger, Finance, Legal, Compliance and SEO. The fixed B2 bucket is zbm-zbc-backups-20261101 in us-west-004; member repositories and the catalog use restic/. A single existing scoped B2 key is used. No SSH credential, Railway login token or B2 master key is consumed by the backup runtime.

## Roles and custody

Each owner stays alive inside its own container and accesses its own single volume. Its fixed child runs uid/gid10001 with capabilities removed, a dedicated process group and a filtered environment. Existing application secrets are materialized by the existing entrypoint; backup credentials are never passed into application children. The coordinator runs the all-five sequence. The observer retains schedule completion, missed-run and bounded alert state on its own persistent volume. A Railway scheduled trigger submits only the current due identity; it does not export data and has no B2/Restic/Resend credentials.

`BACKUP_LAUNCH_ENABLED` defaults to0. `BACKUP_RECOVERY_MODE` also defaults to0; only explicit1 selects fresh-volume member recovery before normal owner startup. A retained or nonempty original store is never overwritten by recovery. Explicit owner configuration includes `BACKUP_MEMBER`, `BACKUP_VOLUME=/volume`, dedicated `BACKUP_COORD_TOKEN`, `BACKUP_RESTIC_PASSWORD`, `BACKUP_B2_KEY_ID` and `BACKUP_B2_APPLICATION_KEY`. Applications retain their own distinct authentication settings. The coordinator has the same dedicated coordination token and scoped backup credentials. The observer has the coordination token, `BACKUP_FIRST_DUE_UTC_SECONDS`, explicit `BACKUP_ALERTS_ENABLED=1`, `BACKUP_ALERT_FROM` on zbestmedia.com and `BACKUP_RESEND_API_KEY`. The trigger receives only coordination authorization. Values must never appear in argv, chat or source control.

andre@zbestmedia.com is the primary alert destination. hello@zbestmedia.com is a same-inbox copy, not an independent fallback. A provider-accepted message is not proof that a human received it; the supervised sitting must observe actual inbox delivery.

## Finite incidents and recovery

Four fixed incident archive slots retain the original evidence. They are never evicted automatically. When full, stop further maintenance that requires an archive and queue the existing full-capacity alert. Unknown ownership or an interrupted repair remains closed and requires supported exact-backup recovery; there is no generic reset, force-unlock or supplied healthy flag. An upload-only failure after successful reopen is different: keep business open and preserve its sealed copies.

**When the business is shut, or a backup has failed:** give `repair reopen`. It asks all five services for everything it can check before it shuts one, so a refusal shuts nobody, and it says why. If it prints `{"comes_first":"repair end-backup cold-..."}`, give exactly that command and then `repair reopen` again: a copy had been begun, and `end-backup` writes down for good how far it came at every service and which uploads are in doubt. It never counts them as good and never touches the last good backup. The day counts as not backed up, and the mail says so. If `reopen` names services that are fenced, deploy all of them again first.

**Known limit:** if an application does not start during a reopening, all five are shut until its cause is repaired. The log and the mail name it. After the repair one `repair reopen` opens all five, however often it broke before.

**Who tells a person:** the observer mails every state in which something is not right, at once and then every day until it is over, and it tries again until the mail provider has taken the mail. The mail names the service and the command. If the observer or the coordinator is gone, backup-trigger ends with a failure every day and Railway reports that. A day without a complete backup is told every day, also while an older failed backup blocks the next one.

**When the backup cannot begin although everything is open** (`NO_BACKUP_POSSIBLE`): the mail comes after 15 minutes and then every day, and it names the reason and one command. The business is open; only the next backup is blocked. Give that one command.

**When a deployment would not come up again** (`START AT RISK` in the subject): the measure of the store against what every service must be able to read and check while it starts is over half. Call the coordinator of this project, and deploy only what cannot wait. Over the limit `reopen` is refused before anything is shut; but Railway does not ask, and a deployment then shuts all five.

**When the Compliance schedule is working** (`WAITS_FOR_AN_APPLICATION`, `ITS_SCHEDULED_WORK_IS_UNDER_WAY`): a reopening or a backup waits for the end of that run, up to eight minutes, before it shuts anything. Do not deploy that service in the meantime. If a mail names it, the run has lasted far too long: deploy Compliance again, then `repair reopen`. `ITS_TIMETABLE_DOES_NOT_ANSWER`: deploy Compliance again, then `repair reopen`.

**When a store fills up:** once an hour each service says how full it is. From half of what a backup allows a mail comes every day (`STORAGE`), from 80 % with `URGENT` in the subject. Then no more clients until the storage release is in; call the coordinator of this project. Over the limit there is no backup of any service, but all services stay open, and a deployment or `repair reopen` works as always.

**When an application hangs or says that its store is damaged** (`NO_ANSWER`, `DAMAGED`): nothing is shut for it. Deploy that one service again, then `repair reopen` if it does not open by itself. Its new start checks the store in full.

**When a refusal ends with CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST:** a volume of another moment is mounted. Give no further command. The way back is the newer volume, or all six volumes of one moment together, or the full recovery below. There is no command that accepts the loss.

**Limits that are known:** a damage on the disk that the application has not noticed is found only after the five are shut, by the full check of the next opening. A store that jumps over its limit in the last seconds before the copy (one large document is enough) leaves the five shut: `repair end-backup RUN`, then `repair reopen`. Before both commands, end any open `railway ssh` session.

**The place of the last good backup** stands in `control/last-good.json` on the coordinator's volume. The data restore below needs exactly this locator. Keep a copy of the file outside Railway after the first good backup and after each change of the plan; with the volume it would be lost.

Two commands are enough for every state that a shut business or a failed backup can be in: `reopen` and `end-backup`. The other supported commands (`retry-upload`, `finish-cleanup`, `recover-catalog`, `finish-repaired-run`) inspect authenticated current state, bind the original incident and are limited to their exact retained evidence; they are only for finishing a copy that is already in B2 so that it counts as a good backup. The old commands `rearm-idle`, `resume-originals`, `resume-sealed` and `finish-advance` are gone: `reopen` does what the first three did, and the last step of a good backup ends by itself. A failed command is not permission to hand-edit journals.

The existing maintenance image also supports an operator job on the same private network: `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair COMMAND`, where COMMAND is one of the exact supported commands above (or `inspect`, `reopen`, `end-backup RUN`). It uses only the dedicated coordination token already supplied to that role and the fixed `coordinator.railway.internal:27002` destination. Provider credentials on this operator role are refused, except for `reopen`, `end-backup` and `test-alert`, which may be typed inside the container of the coordinator or the observer and use only the token. It performs the command's own evidence checks and exits; it does not depend on SSH, a Railway access token, an arbitrary URL or a forced state edit. Running or configuring this job in production still requires the founder's approval. The direct localhost repair CLI is for a process already on the coordinator host, not a claim that a Mac can reach Railway private networking.


The fixed data restore consumes an exact retained catalog locator from outside the failed store, scoped credentials through bounded stdin, and fresh empty isolated destinations. It never guesses latest, overwrites originals, or uses local sealed copies as a substitute for remote retrieval. DATA_RESTORED_CLOSED is not permission to reopen. Application integrity, acceptance identity, interrupted SEO recovery and authoritative post-cutoff payment/refund reconciliation must finish first. Missing provider redeliveries or incomplete evidence keeps admission closed. No webhook signatures are fabricated to replay historical events.

## Explicit fresh-volume recovery entry

The existing maintenance image exposes a persistent `admin_launcher.py recover` role, enabled only with the approved root supervisor profile and an existing `/volume` mount. It receives the dedicated `BACKUP_COORD_TOKEN`, existing scoped B2 credentials and Restic password through protected service variables. Recovery also needs `BACKUP_RECOVERY_STRIPE_KEY` for authoritative payment verification and the existing matching `FIN_SERVICE_TOKEN` and `FIN_RAIL_GATEWAY_CALLER_TOKEN` for the original gateway operation. These are explicit copies for the same verification/delivery purpose, not references to sealed variables or new provider accounts. No secret is supplied in argv, a recovery request, or a file.

The separate supported command is `admin_launcher.py recover-trigger`. It has only the coordination token and `BACKUP_RECOVERY_REQUEST`, a nonsecret JSON object with exactly `kind: recover`, `selection` and `scope`. Selection contains the exact retained catalog locator and cutoff annotation; scope names the account, invoice, client, session, payment_intent, acceptance, tenant, audit and TEST/LIVE mode. It submits once to the fixed private coordinator and polls the exact request digest for at most fifteen minutes. An ambiguous response does not repeat recovery effects. The trigger exits successfully only on a matching OPEN result; an unavailable or locked service refuses.

Each application owner must be explicitly booted with `BACKUP_RECOVERY_MODE=1` and its own fresh empty volume. That owner retrieves only its own selected remote member using its existing scoped backup credentials. The persistent coordinator compares all five catalog/manifest receipts before starting applications; no container mounts another service's volume. Its immutable selection is saved before recovery effects. Restart with an existing selection stays LOCKED and alerts rather than automatically resuming an uncertain effect.

While closed, the fixed intake accepts only the original authenticated gateway envelope on the existing Finance Stripe-event path. Native Finance still verifies the original Stripe signature and commits the event. Pending delivery receives503; only exact native completion permits acknowledgment. All other business requests remain closed until the complete application/provider proof. Signed redelivery availability must be demonstrated during the supervised provider rehearsal; this package never manufactures signatures.

The persistent role continues owning ingress and coordination after recovery. Stopping it closes admission. A fresh maintenance namespace avoids reusing the recovered catalog's backup set. Original incident volumes stay untouched. Observer schedule custody must be established explicitly on the recovery targets; an unresolved old observer incident is not erased or represented as a successful backup. Resumed daily scheduling after disaster recovery remains a separate integration check until demonstrated.

This is a recovery procedure, not an automatic rollout toggle. Missing catalog, incomplete member, unsupported payment-history interval or unavailable signed provider replay keeps admission closed. A synthetic local provider is not proof of live B2, Stripe or inbox operation.

## Bounds and deferred proof

The current profile is a measured first-client local envelope, not a general production quota or SLA. Source, repository, control-directory and incident limits fail closed; filesystem/free-space checks do not replace platform capacity proof. Mac limit adjustments do not authorize Railway changes. Preserve an exact last-good catalog and cold application keys outside the lost store. Restore must refuse insufficient capacity, missing keys or unavailable/corrupt remote data.

A current-size run and a day-30-sized dataset are not thirty daily backups. The platform rehearsal must prove volume topology, signal delivery, sole ingress, fresh-owner restart, installed trigger/alerts, actual memory usage and complete removal of the rehearsal environment. Weekly founder Caps & Alerts checks plus Backblaze75%/100% email alerts remain the accepted spend-control check; there is no automated master-key polling. All caps stay0, Event Notifications stay disabled, and no card is added by this code.

## First-client recovery envelope

The recovery command requires an explicit TEST or LIVE profile consistent with the supplied provider key, authenticated account and native Finance configuration. Local validation uses synthetic providers only. It derives the reconciliation interval from the authenticated Checkout Session creation time, never from a caller's later backup-cutoff annotation. It refuses a session outside the bounded29-day provider-history envelope. This is not a universal multi-month payment recovery claim; the founder must review this operating restriction before launch, and a broader recovery method is required before relying on older sessions.

Completed audit recovery requires hash-bound report receipts. Safely terminal interrupted work must be proved by native application state; a caller-supplied healthy flag, ambiguous running work, missing evidence or invented completed report cannot open admission. No automatic rebilling or new paid audit is part of repair.
