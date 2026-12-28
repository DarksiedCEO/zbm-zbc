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

**Where a command is typed:** in the container of the coordinator (or of the observer): `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair inspect`, and in the same way `repair reopen` and `repair end-backup RUN`. Every mail that names one of them ends with the whole line. `inspect` only reads.

**When a mail says `NO_ANSWER_FOR_15_MINUTES_WHILE_...`:** give no command and deploy nothing. Look in Railway whether the service that is named runs; the work goes on by itself as soon as it answers.

**When the business is shut, or a backup has failed:** give `repair reopen`. It asks all five services for everything it can check before it shuts one, so a refusal shuts nobody, and it says why. If it prints `{"comes_first":"repair end-backup cold-..."}`, give exactly that command and then `repair reopen` again: a copy had been begun, and `end-backup` writes down for good how far it came at every service and which uploads are in doubt. It never counts them as good and never touches the last good backup. The day counts as not backed up, and the mail says so. If `reopen` names services that are fenced, deploy all of them again first.

**Known limit:** if an application does not start during a reopening, all five are shut until its cause is repaired. The log and the mail name it. After the repair one `repair reopen` opens all five, however often it broke before.

**Who tells a person:** the observer mails every state in which something is not right, at once and then every day until it is over, and it tries again until the mail provider has taken the mail. The mail names the service and the command. If the observer or the coordinator is gone, backup-trigger ends with a failure every day and Railway reports that. A day without a complete backup is told every day, also while an older failed backup blocks the next one.

**When the backup cannot begin although everything is open** (`NO_BACKUP_POSSIBLE`): the mail comes after 15 minutes and then every day, and it names the reason and one command. The business is open; only the next backup is blocked. Give that one command.

**When a deployment would not come up again** (`START AT RISK` in the subject): the measure of the store against what every service must be able to read and check while it starts is over half. Call the coordinator of this project, and deploy only what cannot wait. Over the limit `reopen` is refused before anything is shut; but Railway does not ask, and a deployment then shuts all five.

**When the Compliance schedule is working** (`WAITS_FOR_AN_APPLICATION`, `ITS_SCHEDULED_WORK_IS_UNDER_WAY`): a reopening or a backup waits for the end of that run, up to eight minutes, before it shuts anything. Do not deploy that service in the meantime. If a mail names it, the run has lasted far too long: deploy Compliance again, then `repair reopen`. `ITS_TIMETABLE_DOES_NOT_ANSWER`: deploy Compliance again, then `repair reopen`.

**When SEO has an audit under way:** a backup waits for it, up to eight minutes, while all are open. An audit that lasts longer is not waited for any more, because a night without a backup is worse: the stop ends it, in at most forty seconds, and all open again as usual. A reopening and a deployment of SEO do not wait at all. The log of SEO then says `ITS_AUDIT_WAS_INTERRUPTED`, and SEO itself shows the audit as `interrupted` (`running_elsewhere_or_interrupted` if the Ledger was away at that moment). Nothing of it is charged twice: run it once more with the same invoice. So deploy SEO when no audit is under way (`audits_running` in its status). An ordinary audit takes less than a minute or two; by its own limits one of ten pages may last about 17 minutes if the site answers nothing in time, and longer if answer engines are asked.

**When a store fills up:** once an hour each service says how full it is. From half of what a backup allows a mail comes every day (`STORAGE`), from 80 % with `URGENT` in the subject. Then no more clients until the storage release is in; call the coordinator of this project. Over the limit there is no backup of any service, but all services stay open, and a deployment or `repair reopen` works as always.

**When an application hangs or says that its store is damaged** (`NO_ANSWER`, `DAMAGED`): nothing is shut for it. Deploy that one service again, then `repair reopen` if it does not open by itself. Its new start checks the store in full.

**A release of the coordinator and the services:** build all of them from one commit. Look with `repair inspect` in the container of the coordinator that `under_way` is null and that `next_due` is more than an hour away. Deploy the observer, then the coordinator, then the five services at once. As long as two of them are of different versions no backup and no reopening begins, and nobody is shut for one: `PROGRAMS_OF_DIFFERENT_VERSIONS`. A service that was deployed stays shut until the last one is there; then all five open by themselves. After 15 minutes a mail names what is still to be deployed.

**Before you deploy anything:** `repair inspect`, typed in the container of the coordinator, says under `under_way` whether a backup, a reopening or a repair goes on. A deployment would break it. A mail that says NOT NOW was written while something was under way: wait for its end. Do not deploy the role `recover` or a service between `recover-trigger` and the end of the recovery: that ends this try, and it begins again from the start. Once the recovery is over it is a coordinator like any other.

**When something is said to go on for longer than all its limits allow** (`NOT_SETTLED` with BACKUP_WAITS, BACKUP_HAS_ALL_SHUT, BACKUP_COPIES, REOPENING, REPAIR_OF_A_COPY or RECOVERY_RUNNING): deploy nothing and call the coordinator of this project, who reads the log first.

**When a refusal ends with CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST:** a volume of another moment is mounted. Give no further command. The way back is the newer volume, or all six volumes of one moment together, or the full recovery below. There is no command that accepts the loss.

**Limits that are known:** a damage on the disk that the application has not noticed is found only after the five are shut, by the full check of the next opening. A store that jumps over its limit in the last seconds before the copy (one large document is enough) leaves the five shut: `repair end-backup RUN`, then `repair reopen`. Before both commands, end any open `railway ssh` session.

**The place of the last good backup** stands in `control/last-good.json` on the coordinator's volume. The data restore below needs exactly this locator. Keep a copy of the file outside Railway after the first good backup and after each change of the plan; with the volume it would be lost.

Two commands are enough for every state that a shut business or a failed backup can be in: `reopen` and `end-backup`. The other supported commands (`retry-upload`, `finish-cleanup`, `recover-catalog`, `finish-repaired-run`) inspect authenticated current state, bind the original incident and are limited to their exact retained evidence; they are only for finishing a copy that is already in B2 so that it counts as a good backup. The old commands `rearm-idle`, `resume-originals`, `resume-sealed` and `finish-advance` are gone: `reopen` does what the first three did, and the last step of a good backup ends by itself. A failed command is not permission to hand-edit journals.

The existing maintenance image also supports an operator job on the same private network: `/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair COMMAND`, where COMMAND is one of the exact supported commands above (or `inspect`, `reopen`, `end-backup RUN`). It uses only the dedicated coordination token already supplied to that role and the fixed `coordinator.railway.internal:27002` destination. Provider credentials on this operator role are refused, except for `inspect`, `reopen`, `end-backup` and `test-alert`, which may be typed inside the container of the coordinator or the observer and use only the token. It performs the command's own evidence checks and exits; it does not depend on SSH, a Railway access token, an arbitrary URL or a forced state edit. Running or configuring this job in production still requires the founder's approval. The direct localhost repair CLI is for a process already on the coordinator host, not a claim that a Mac can reach Railway private networking.


The fixed data restore consumes an exact retained catalog locator from outside the failed store, scoped credentials through bounded stdin, and fresh empty isolated destinations. It never guesses latest, overwrites originals, or uses local sealed copies as a substitute for remote retrieval. DATA_RESTORED_CLOSED is not permission to reopen. Application integrity, acceptance identity and the comparison of Finance's books with Stripe must finish first. Incomplete evidence keeps admission closed.

## Explicit fresh-volume recovery entry

The existing maintenance image exposes a persistent `admin_launcher.py recover` role, enabled only with the approved root supervisor profile and an existing `/volume` mount. It receives the dedicated `BACKUP_COORD_TOKEN`, existing scoped B2 credentials and Restic password through protected service variables. Recovery also needs `BACKUP_RECOVERY_STRIPE_KEY`, a key that may read Account, Balance, Balance transactions, Charges, Refunds, Disputes and Payouts (a restricted key is enough; nothing but reading is ever asked). No token of Finance is needed any more. No secret is supplied in argv, a recovery request, or a file.

The separate supported command is `admin_launcher.py recover-trigger`. It has only the coordination token and `BACKUP_RECOVERY_REQUEST`, a nonsecret JSON object with exactly `kind: recover`, `selection` and `scope`. Selection contains the exact retained catalog locator and cutoff annotation; scope names the Stripe account, the mode, and `accepted`: `{"account":"acct_...","mode":"LIVE","accepted":"none"}`. Nobody types anything about a client. It submits once to the fixed private coordinator and polls the exact request digest for at most two hours. A lost answer is asked for again; the same request once more begins nothing twice. An outage of up to five minutes between the programs, or of Stripe, does not end a recovery. The trigger exits successfully only on a matching OPEN result; otherwise its output says `state`, `why`, `tries` and `command`.

**Every recovery needs SIX new empty volumes:** one for each of the five services and one for the role `recover`. This holds for a second disaster too: the volume of a role whose recovery is over takes no other one. Keep `last-good.json` from the old volume of the coordinator first. If a volume is not new, `recover-trigger` answers `NO_RECOVERY_HERE` or names the service.

Each application owner must be explicitly booted with `BACKUP_RECOVERY_MODE=1` and its own fresh empty volume. That owner retrieves only its own selected remote member using its existing scoped backup credentials. The persistent coordinator compares all five catalog/manifest receipts before starting applications; no container mounts another service's volume. Its immutable selection is saved before recovery effects. Before each try it asks everything that can be asked without changing anything: all five services there, of one version and waiting on a volume that is empty or holds only a broken try of the same copy, the catalog in B2 readable and the one that is meant, the Stripe key, its account and mode, and whether Stripe's lists are whole. A no leaves the role waiting: the output of `recover-trigger` (`state` WAIT, `why` with the word and the service), the log and after 15 minutes a mail name it. Put it right and give the same trigger again.

**A recovery can be tried again until it has opened.** Whatever stops it before the first service is opened (no answer, a time limit, a failed write, a deployment, an ended program): the answer of `recover-trigger`, the log and a mail say what broke, that nothing was opened and how many tries there were. Put right what is named and give the same `recover-trigger` again, with the same `BACKUP_RECOVERY_REQUEST`, or with a corrected one if the account or the mode was mistyped; `why` names it. The copy (`locator`) has to stay the same. Nothing begins a second try by itself. It begins from the start on the same volumes, and every check runs again. New volumes are not needed for that.

| `state` | What it means | What to do |
|---|---|---|
| WAIT | Nothing was opened. `why` names what broke and the service | put it right, then the same `recover-trigger` |
| CHECKS, RUNNING | It works, for two hours at most | wait, deploy nothing |
| REOPEN | Everything is proved and written down. The opening itself broke off, some services may be open | `repair reopen` in the container of the coordinator |
| OPEN | Over. All five are open, new money is held | New money after a recovery, below |
| LOCKED | `BOOKS_AND_STRIPE_DISAGREE`: the books hold money that Stripe does not have, or has with another sum. Every other word: this copy proves nothing (a broken chain, a booking twice) | the same request is refused from now on. For a disagreement see Books and Stripe disagree, below. Otherwise take the catalog entry before this one, with six new empty volumes. `THE_VOLUME_OF_ANOTHER_COORDINATOR` is no request at all: the role `recover` was deployed on the volume of a coordinator in use. Nothing was changed there; give the service the start command of the coordinator back and deploy it again |
| NO_RECOVERY_HERE | An ordinary coordinator stands here, or a recovery that is over | see six new volumes, above |

**Until a recovery is over, only the role `recover` belongs in the place of the coordinator.** (This is about a recovery that has begun. A role that was deployed on the volume of a coordinator in use, above, has begun none.) Do not set back its start command and do not use Railway's Rollback there. The ordinary coordinator refuses to start on that volume (`THIS_VOLUME_HOLDS_A_RECOVERY_THAT_IS_NOT_OVER_USE_THE_ROLE_RECOVER`), and with any other volume the five services refuse to start, to check and to open (`THIS_RESTORED_STORE_IS_NOT_PROVED_...`) as long as they have no proof. Once all five have it, which is a moment before the recovery is over, an ordinary coordinator and `repair reopen` can open them: they are proved. If only one of them says it after the recovery is over, its volume is an older one: put back the one that it had then. Deploy the role `recover` on its own volume again and give the same trigger: nothing was lost.

For the next try a service empties its own volume, but only if the volume itself says that a restore of exactly this copy has filled it and that its service was never opened. Every other volume is refused and left as it is, with one of these words: `THIS_VOLUME_HOLDS_A_STORE_OF_NO_RESTORE` (an original store, for example: a wrong volume is mounted), `THIS_VOLUME_HOLDS_THE_RESTORE_OF_ANOTHER_COPY`, `THIS_SERVICE_WAS_OPENED_AFTER_ITS_RESTORE` (the recovery is over there: do not try to begin it again, contact the coordinator of this project), `A_CONTROL_FILE_OF_THIS_VOLUME_IS_MISSING_OR_UNREADABLE` (that service needs a new empty volume, if it was never opened). `ITS_PROGRAM_DOES_NOT_END_DEPLOY_IT_AGAIN_FIRST`: deploy that service again, then the trigger. Never delete anything on such a volume by hand. A volume whose restore was cut off does not start as an ordinary service (`BACKUP_RECOVERY_MODE=0` is refused there).

While closed, the intake answers everything but its own `/health` with 503. Stripe sends its events again by itself, at growing intervals that can last hours. No event is needed for a recovery.

The persistent role continues owning ingress and coordination after recovery. While it is stopped admission is closed. A fresh maintenance namespace avoids reusing the recovered catalog's backup set. Original incident volumes stay untouched. Observer schedule custody must be established explicitly on the recovery targets; an unresolved old observer incident is not erased or represented as a successful backup.

**When the recovery is over** (`recover-trigger` has ended well): each volume knows it. Any of the six may be deployed or restart like before the disaster: the role `recover` goes on as the ordinary coordinator, a service with `BACKUP_RECOVERY_MODE=1` starts as an ordinary service, all open again by the ordinary rules, and the daily backups go on. The variables may stay, or be set back (`BACKUP_RECOVERY_MODE=0`, and, **after the yes to new money**, the ordinary start command of the coordinator with its own variables): both work. Only the role `recover` has the key of Stripe, and without it nobody can compare; the hold itself does not depend on it. `recover-trigger` is not given again; it would be refused. With an observer that was kept from before the disaster, a restart before the first new backup needs one `repair reopen`. This was walked with the real programs and their stand-ins for the platform, B2 and Stripe, not yet on Railway.

This is a recovery procedure, not an automatic rollout toggle. Missing catalog, incomplete member, or a Stripe list that is not whole keeps admission closed. A synthetic local provider is not proof of live B2, Stripe or inbox operation.

**A service that says it is started in the wrong mode** (`THIS_SERVICE_HOLDS_ITS_OWN_STORE_AND_IS_STARTED_IN_THE_WRONG_MODE`): `BACKUP_RECOVERY_MODE` is 1, and its original store is on its volume. Nothing is lost. Set the variable to 0 and deploy that service again; no recovery, and no other volume. Only `THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME` says that the service has looked and that nothing is there. A new volume on which an ordinary service was started once by mistake counts as empty.

## A service that would not start again

If the Ledger goes away in the middle of one write of Finance, Legal or Compliance, it holds something that the service never did. The service works on, but it would refuse its next start, and a nightly backup, a release and a reopening all start it again. So each is asked
while all are open: every hour, just before a backup and before a reopening. Then nobody is shut. The backup of that night is refused with `THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED`, and a mail (`WOULD NOT START AGAIN`) comes every day
until it is ended. Finance often ends it by itself, when Stripe sends the event again; then the mail stops. **Look for that mail, or at `would_not_start_again` in `repair inspect`: only `WOULD_START_AGAIN` with a recent `last_answer` is a yes; `NOBODY_HAS_ASKED_YET` and `COULD_NOT_BE_ASKED` (the Ledger was away) say nothing, so wait ten minutes and look again, before you deploy one of these services:** a deployment cannot be asked, and it would shut all five.

1. The log of the service has a line `WOULD_VOID`: how many entries of the Ledger it would declare void, their names, and `approve`, the name of exactly this list. The mail names it too. One write that was cut off is a handful of events and at most one of its own lines (`lines`). **More lines than one: the name begins with `ask-first-`. Do not approve it.** Then the volume of the service is older than the Ledger, and the services themselves would declare real work void; contact the coordinator of this project. **This is Andre's decision**: the entries are declared void with his approval token. If in doubt, contact the
   coordinator of this project.
2. Set `FIN_RECONCILE_MODE`, `LEGAL_RECONCILE_MODE` or `COMPLIANCE_RECONCILE_MODE` of that service to the name, and deploy it. Its log says `HAS_VOIDED`, and all open again by themselves. If the list has changed meanwhile, it voids nothing, shows the new one and stays shut
   (`THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT`): set the new name and deploy it once more, then `repair reopen`.
3. Take the variable away again. As long as it is there, the service starts twice each time, and nothing else.

This is a rule of the program, by Andre's word of 2026-12-28: the supervisor uses his approval token of Finance, Legal and Compliance to declare something void only if the name in the variable is the name of the list that the service has just shown. A list that has changed meanwhile is shown anew and not voided. The services
show the list to that token only, so the supervisor also reads the list with it; reading changes nothing.

If the service was started before anybody saw it (a deployment, or a recovery with a backup from before this rule), it stands at `NATIVE_CHILD_NOT_READY`, and its last log in the container says `RECONCILE_MODE=1`: set the variable to `1` and deploy it, then `repair reopen` (in a recovery: the same
`recover-trigger`). It shows the list and stops; go on with step 2.

`THE_SERVICE_CANNOT_BE_RECONCILED_WITH_THE_LEDGER_RESTORE_A_BACKUP`: its store contradicts the Ledger in another way. Contact the coordinator of this project. SEO needs no approval: if it was killed in the middle of a write, its supervisor starts it once in the way in which it settles that by itself
(`ITS_CUT_OFF_WRITE_IS_SETTLED`). This was walked with the four real applications and the real Ledger, not with the supervisor in its container.

## Bounds and deferred proof

The current profile is a measured first-client local envelope, not a general production quota or SLA. Source, repository, control-directory and incident limits fail closed; filesystem/free-space checks do not replace platform capacity proof. Mac limit adjustments do not authorize Railway changes. Preserve an exact last-good catalog and cold application keys outside the lost store. Restore must refuse insufficient capacity, missing keys or unavailable/corrupt remote data.

A current-size run and a day-30-sized dataset are not thirty daily backups. The platform rehearsal must prove volume topology, signal delivery, sole ingress, fresh-owner restart, installed trigger/alerts, actual memory usage and complete removal of the rehearsal environment. Weekly founder Caps & Alerts checks plus Backblaze75%/100% email alerts remain the accepted spend-control check; there is no automated master-key polling. All caps stay0, Event Notifications stay disabled, and no card is added by this code.

## New money after a recovery

The four rules behind this are Andre's (ADR 0062, 2026-12-25). A recovery is for any number of clients and payments, of any age. It lays Finance's journal against Stripe's own list of every movement of money
(balance transactions), whole. Events are not read: Stripe forgets them after 30 days. Stripe documents that balance transactions do not change and add up to the balance, not that they stay listed for good; if one were gone, the sum would not be
the balance and nothing opens (`THE_LISTS_OF_STRIPE_DO_NOT_ADD_UP_TO_ITS_BALANCE`).

All five services open, also while something is missing in the books. **New money stays held after every recovery, until Andre says yes:** Finance starts no invoice, no payment page and no payout, and says so with 503. Reading goes on, Stripe's events, bank
lines and corrections are booked, and a page that was opened before can be paid. The hold survives restarts, the nightly backup and `repair reopen`. A mail reminds every day (`NEW MONEY IS HELD`) and names the next step with its digest.

In the container of the coordinator (there stands the role `recover`), or from a job on the private network with the coordination token:

1. `admin_launcher.py recovery report`: `next` says what comes next. Under `missing` stands each movement of Stripe that the books lack, with what to do about it (`do`). Under `stands` and `business`: holds, open disputes, breaks, audits that were interrupted. `not_known_here`: since when decisions
   can be lost that no provider knows (a hold, a stop, an acceptance, an invoice, an approval). **Money that came by bank in that time is not at Stripe either:** its invoice is open again, and the client could be asked a second time.
   Look at the statement of the bank first, and enter its lines again. **The yes covers exactly that time; look at it before you give it.**
2. Do what stands at each line, and nothing else. **First the event:** as long as Stripe can send it again, the line says so, and then nothing is booked by hand; if both come, the money is in the books twice. A correction on account 1060 only where the line says it: Finance has heard of it and does not book it,
   or no event brings it any more. The recovery itself books nothing. **What stands under `on_its_way` is not missing: wait, and book nothing.** Stripe takes a payout off its balance when it is made, and Finance books it when it arrives, days later.
3. `admin_launcher.py recovery check` compares again. It ends with a digest (`yes_to`). Exit 3: nothing was compared (`check` says why), and what is printed is older; give it again. If `next` says THE BOOKS AND STRIPE DISAGREE, there is something in the books that Stripe does not have, most often an entry by hand
   whose event came later: take the entry back by a correction that reverses it, then check again.
4. `admin_launcher.py recovery yes DIGEST`: only for the latest check, at most an hour old, with nothing missing. New money is free again. If nothing was missing from the start, the way is only `recovery check`, then this.

**After the yes leave the start command `recover` for 31 days.** Once a day the service compares books and Stripe again, and only reads: Stripe keeps an event for 30 days, and so long somebody can have it sent again after it was booked by hand. If they differ at two looks, 15 minutes apart, a mail comes every day
(`BOOKS AND STRIPE DIFFER`): `recovery report` names what, a reversal of the entry by hand ends it, then `recovery check`. Nobody is shut and no money is held by it. When it is over a mail says so: give the service the start command of the coordinator back, and take `BACKUP_RECOVERY_STRIPE_KEY` away.
A volume of Finance from before the yes that is put back holds new money again: `recovery check`, then `recovery yes`.

**The key** (`BACKUP_RECOVERY_STRIPE_KEY`) is a restricted key that may only read: Account, Balance, Balance transactions, Charges, Refunds, Disputes, **Payouts**. If one right is missing, nothing is restored and the refusal names it (`payouts 403`).

Whoever holds the coordination token can say yes; that is Andre's own Railway account, and nothing else asks who it is.

What does not end by itself: a payout below zero (Stripe takes back from the bank what its balance lacks) and Stripe's own monthly fee; Finance books neither, and Andre books them by correction. A refund that failed and was made again with the same sum:
today's Finance never books the second one, also by correction; the report says that Finance has heard of it. A movement whose event Stripe no longer sends, after about 30 days: by correction. An entry by hand and its reversals are one sum. It is laid against a missing movement of exactly that sum that is not younger than itself, and `by_hand` names which; if another one would have done too, `could_also_be` and
`perhaps_booked_by` name both. The report has the whole difference of the two balances (`explained`): missing, on its way, and disagreement add up to it, or there is no report and no yes. One entry for several movements is recognised only where no event brings them, or where all belong to one payment or dispute;
the search ends at 20,000 sums (about 14 different movements), so book larger ones apart.
Movements from before Finance wrote its first line (an earlier business on the same Stripe account) are one thing that is missing, however many they are: `older than Finance`, with the sum of the one entry by hand that ends it. If they add up to nothing, nothing is missing.

**Books and Stripe disagree.** `BOOKS_AND_STRIPE_DISAGREE` leaves everything closed: the books hold money that Stripe does not have, or has with another sum. `recovery report` names each line. If Andre opens on exactly these lines, give `recover-trigger` again with
`"accepted":"DIGEST"`, the digest that `command` names; the volumes stay. Any other difference refuses again.

`A_LIST_OF_STRIPE_IS_SHORT_ASK_AGAIN`: Stripe gave a list without the object of one of its own movements. That says nothing about the books and nothing about this copy: give the same `recover-trigger` again later. Take no other copy for it.

A client of whom Legal does not hold the acceptance any more, although money came for the invoice (`LEGAL_DOES_NOT_HOLD_THE_ACCEPTANCE_OF_A_PAID_INVOICE`), keeps everything closed: take the catalog entry before this one. Everything else about contracts, audits and holds is only told in the report. No audit is run
again and nobody is billed again by a recovery. The proof of all this is `devtools/cold_tests/test_every_day_of_a_business.py`, with the real applications and a simulator of Stripe; real Stripe, B2 and Railway are still to be shown.
