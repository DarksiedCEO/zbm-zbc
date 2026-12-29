"""Round 19, class F: the literal outcome of each behavioural case (behaviour_cases.py) and the table entries it proves: with the
entry the case has this outcome; when the code reads the table without it, another. An entry is (table, path to its container,
kind of container, index), as in table_pins.parts. Written once by a script
from the code as it was on 2026-12-23 (a pin of behaviour: it shows that the entry is enforced and stays so, not that the rule is right). WITHOUT: the entries no case notices, by table, counted; the reasons are in the test."""
CASES = {
    'a commit may stand at|branch_head_commit': ('true', [
        ('sitting_runner.COMMIT_KEYS', (), 'set', 0),]),
    'a commit may stand at|commitHash': ('true', [
        ('sitting_runner.COMMIT_KEYS', (), 'set', 1),]),
    'a commit may stand at|deployment_commit': ('true', [
        ('sitting_runner.COMMIT_KEYS', (), 'set', 2),]),
    'a commit may stand at|main_merge_commit': ('true', [
        ('sitting_runner.COMMIT_KEYS', (), 'set', 3),]),
    'a commit may stand at|reviewed_head_commit': ('true', [
        ('sitting_runner.COMMIT_KEYS', (), 'set', 4),]),
    'backup-proof|attest|as it is': ('ok', [
        ('sitting_runner.STEPS', (20, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (20, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 23), ('sitting_runner.EVIDENCE_KINDS', (23, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (23, 1), 'row', 1), ('sitting_runner.ATTEST_STEPS', (), 'tuple', 1),]),
    'backup-proof|attest|step not named': ('refused:ATTESTATION_STEP_UNKNOWN', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 23),]),
    'baseline|baseline|as it is': ('ok', [
        ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 0), ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 1),
        ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 2), ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 3),
        ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 4), ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 5),
        ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 6), ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 7),
        ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 8), ('sitting_runner.IMAGE_SOURCE_FILES', (), 'tuple', 9),
        ('sitting_runner.IMAGE_SOURCE_DIRS', (), 'tuple', 0), ('sitting_runner.IMAGE_SOURCE_DIRS', (), 'tuple', 1),
        ('sitting_runner.IMAGE_SOURCE_DIRS', (), 'tuple', 2), ('sitting_runner.KINDS', (), 'tuple', 0),
        ('sitting_runner.EXPECTED_STEPS', (), 'tuple', 0), ('sitting_runner.FIELD_SPECS', (0,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (0,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (0,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (0,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (1,), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 0), ('freeze_plan.OWNERS', (), 'tuple', 1), ('freeze_plan.OWNERS', (), 'tuple', 3),
        ('freeze_plan.KINDS', (), 'tuple', 0), ('freeze_plan.KIND_SERVICES', (), 'dict', 0), ('freeze_plan.KIND_VOLUMES', (), 'dict', 0),
        ('freeze_plan.ENV_KEYS', (), 'tuple', 0), ('freeze_plan.ENV_KEYS', (0,), 'set', 0), ('freeze_plan.ENV_KEYS', (0,), 'set', 1),
        ('freeze_plan.ENV_KEYS', (0,), 'set', 2), ('freeze_plan.ENV_KEYS', (0,), 'set', 3), ('freeze_plan.ENV_KEYS', (0,), 'set', 4),
        ('freeze_plan.ENV_KEYS', (0,), 'set', 5), ('freeze_plan.ENV_KEYS', (0,), 'set', 6), ('freeze_plan.PROJECT_KEYS', (0,), 'set', 0),
        ('freeze_plan.PROJECT_KEYS', (0,), 'set', 2), ('freeze_plan.ENVIRONMENT_KEYS', (0,), 'set', 0),
        ('freeze_plan.ENVIRONMENT_KEYS', (0,), 'set', 1), ('freeze_plan.ENVIRONMENT_KEYS', (), 'tuple', 1),
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 0), ('freeze_plan.VOLUME_KEYS', (), 'tuple', 1), ('freeze_plan.MOUNTED_KEYS', (), 'tuple', 0),
        ('freeze_plan.MOUNTED_KEYS', (), 'tuple', 1), ('freeze_plan.SERVICE_ID_KEYS', (0,), 'set', 0), ('freeze_plan.SOURCE_KEYS', (), 'tuple', 0),
        ('freeze_plan.SOURCE_KEYS', (), 'tuple', 1), ('freeze_plan.SOURCE_KEYS', (1,), 'set', 0), ('freeze_plan.SOURCE_KEYS', (1,), 'set', 2),
        ('freeze_plan.LATEST_DEPLOYMENT_KEYS', (), 'tuple', 0), ('freeze_plan.LATEST_DEPLOYMENT_KEYS', (0,), 'set', 0),
        ('freeze_plan.LATEST_DEPLOYMENT_KEYS', (0,), 'set', 1), ('freeze_plan.LATEST_DEPLOYMENT_KEYS', (0,), 'set', 2),
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 0), ('freeze_plan.BUILD_KEYS', (), 'tuple', 0), ('freeze_plan.BUILD_KEYS', (), 'tuple', 1),
        ('freeze_plan.DEPLOY_KEYS', (), 'tuple', 0), ('freeze_plan.DEPLOY_KEYS', (), 'tuple', 1), ('freeze_plan.EMPTY_KEYS', (), 'tuple', 0),
        ('freeze_plan.EMPTY_KEYS', (), 'tuple', 1), ('freeze_plan.BUILD_CHECKS', (), 'dict', 0), ('freeze_plan.BUILD_CHECKS', (), 'dict', 1),
        ('freeze_plan.BUILD_CHECKS', (), 'dict', 2), ('freeze_plan.BUILD_CHECKS', (), 'dict', 4), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 0),
        ('freeze_plan.DEPLOY_CHECKS', (0, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (0, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 3), ('freeze_plan.DEPLOY_CHECKS', (3, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (3, 1), 'tuple', 1), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 4),
        ('freeze_plan.DEPLOY_CHECKS', (4, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (4, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 6), ('freeze_plan.DEPLOY_CHECKS', (6, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (6, 1), 'tuple', 1), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 9),
        ('freeze_plan.DEPLOY_CHECKS', (9, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (9, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 10), ('freeze_plan.DEPLOY_CHECKS', (10, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (10, 1), 'tuple', 1), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 11),
        ('freeze_plan.DEPLOY_CHECKS', (11, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (11, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 12), ('freeze_plan.DEPLOY_CHECKS', (12, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (12, 1), 'tuple', 1), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 13),
        ('freeze_plan.DEPLOY_CHECKS', (13, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (13, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 14), ('freeze_plan.DEPLOY_CHECKS', (14, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (14, 1), 'tuple', 1), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 15),
        ('freeze_plan.DEPLOY_CHECKS', (15, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (15, 1), 'tuple', 1),
        ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 16), ('freeze_plan.DEPLOY_CHECKS', (16, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (16, 1), 'tuple', 1), ('credential_plan.OWNERS', (), 'tuple', 0),
        ('credential_plan.LEDGER', (0, 1), 'tuple', 0), ('credential_plan.LEDGER', (0, 1), 'tuple', 1),
        ('credential_plan.LEDGER', (1, 1), 'tuple', 0), ('credential_plan.LEDGER', (1, 1), 'tuple', 1),
        ('credential_plan.LEDGER', (2, 1), 'tuple', 0), ('credential_plan.LEDGER', (5, 1), 'tuple', 1),]),
    'baseline|baseline|captured_at two hours old': ('refused:BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:backup-trigger', [
        ('freeze_plan.TOP_KEYS', (), 'tuple', 0), ('freeze_plan.TOP_KEYS', (0,), 'set', 0), ('freeze_plan.TOP_KEYS', (0,), 'set', 2),
        ('freeze_plan.TOP_KEYS', (), 'tuple', 1),]),
    'baseline|baseline|step not named': ('ok', [
        ('sitting_runner.FIELD_SPECS', (14,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (14,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (14,), 'tuple', 3), ('sitting_runner.STEP_OF_KIND', (), 'dict', 0),
        ('freeze_plan.PROJECT_KEYS', (), 'tuple', 0), ('freeze_plan.PROJECT_KEYS', (0,), 'set', 1), ('freeze_plan.PROJECT_KEYS', (), 'tuple', 1),
        ('freeze_plan.ENVIRONMENT_KEYS', (), 'tuple', 0), ('freeze_plan.ENVIRONMENT_KEYS', (0,), 'set', 2),
        ('freeze_plan.VOLUME_KEYS', (), 'tuple', 0), ('freeze_plan.VOLUME_KEYS', (0,), 'set', 2), ('freeze_plan.SERVICE_ID_KEYS', (), 'tuple', 0),
        ('freeze_plan.SERVICE_ID_KEYS', (0,), 'set', 1), ('freeze_plan.SERVICE_ID_KEYS', (), 'tuple', 1),]),
    'baseline|baseline|what it says': ('["baseline against the frozen plan (project, environment, service and volume ids equal): equal in every compared field. compared: service.source (12), service.build (12), service.deploy (12), service. ... 249b35659be1647be2041a3fbaf198bebfbe09b837939b5c885520c4af5f5d81', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 0), ('sitting_runner.FIELD_SPECS', (), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 4), ('sitting_runner.FIELD_SPECS', (), 'tuple', 5),
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 6), ('sitting_runner.FIELD_SPECS', (), 'tuple', 7),
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 8), ('sitting_runner.FIELD_SPECS', (), 'tuple', 14),
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 15), ('sitting_runner.EVIDENCE_KINDS', (0, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (0, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (0, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (0, 1, 0, 1, 0), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (0, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (0, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (0, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (0, 1), 'row', 4), ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 0),
        ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 1), ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 2),
        ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 3), ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 4),
        ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 5), ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 6),
        ('freeze_plan.NULLABLE_FIELDS', (), 'tuple', 7), ('freeze_plan.COMPLIANCE_PLACES', (), 'tuple', 0),
        ('freeze_plan.COMPLIANCE_PLACES', (), 'tuple', 1), ('freeze_plan.COMPLIANCE_PLACES', (), 'tuple', 2),
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 0),]),
    'begin shows|admission admission': ('{"actions": ["Alert inbox evidence, operator-run report, live Stripe configuration, SOW 4.1 price, capacity report, explicit founder GO", "Admission run (round 10): bound to the completed sitting-1 run; this step checks production as it is after sitting 1 against the admission plan (frozen with freeze_plan --kind admission). The baseline export of this run is the last look at the services (round 21): every one must run in it; one that dies later is not seen by this run"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Admission stays closed.", "run_kind": "admission", "step": "admission"}', [
        ('sitting_runner.STEPS', (), 'list', 24), ('sitting_runner.STEPS', (24,), 'dict', 0), ('sitting_runner.STEPS', (24,), 'dict', 3),
        ('sitting_runner.STEPS', (24, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (24,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 24),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 3), ('sitting_runner.BY_NAME', (24, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 24),
        ('sitting_runner.MUST_RUN_FIRST', (24, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (24, 1), 'tuple', 1),]),
    'begin shows|admission capacity': ('{"about_the_services": "checked in the export of the close. Once the coordinator has opened the five owners, every new deployment of one of them shuts all five for a moment; then the coordinator opens them by itself, at most three times an hour. So one after another, and after each wait until the log of the coordinator says OPENED. A stop can take 40 seconds. If it says STAYS_SHUT_: one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these", "actions": ["After this begin measure all five stores: source_bytes, source_files, available_bytes; run capacity_report on the file. No client is needed, and no growth is written: the record says that growth is not measured in production", "Close evidence: exactly measured_at and stores (docs/deploy/gate5-examples/admission.capacity.close.json). No end_state_export and no portal_health_read_from: they belong to the sitting, whose end state the baseline of this run has compared already", "Admission run (round 10): bound to the completed sitting-1 run; this step checks production as it is after sitting 1 against the admission plan (frozen with freeze_plan --kind admission). The baseline export of this run is the last look at the services (round 21): every one must run in it; one that dies later is not seen by this run"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "None: read-only. Admission stays closed.", "run_kind": "admission", "step": "capacity", "these_must_run_before_you_act": ["backup-trigger", "client-portal", "compliance", "coordinator", "detection", "finance", "ledger", "legal", "observer", "orchestrator", "seo", "stripe-gateway"]}', [
        ('sitting_runner.CAPACITY_CLOSE', (), 'dict', 1), ('sitting_runner.CAPACITY_CLOSE', (1, 1), 'tuple', 0),
        ('sitting_runner.CAPACITY_CLOSE', (1, 1), 'tuple', 1),]),
    'begin shows|sitting backup-proof': ('{"about_the_services": "a run of the schedule that is missed costs a day. At the due all five must be open: the trigger asks for ten minutes, then the day is missed and a mail says so. During the copy all five are shut, and open again by themselves. If they stay shut, or the mail says that the backup failed: one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these. docs/runbooks/cold-backup.md has the whole way. Folders named leftovers and given-up in a control folder: delete nothing. After the good backup you keep the line selection of the mail BACKUP DONE outside Railway, beside the password: without it nobody finds the backup in B2 when all volumes are lost (how: the checklist)", "actions": ["All-five seal/verify/restart/reopen; B2 snapshots and catalog; restore to approved empty isolated targets; reconcile; delete targets; report cost"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "Keep platform backup schedules; delete only approved restore targets; preservation repository untouched.", "run_kind": "sitting", "step": "backup-proof", "these_must_run_before_you_act": ["ledger", "legal", "compliance", "finance", "seo", "coordinator", "observer", "backup-trigger"]}', [
        ('sitting_runner.STEPS', (), 'list', 20), ('sitting_runner.STEPS', (20,), 'dict', 0), ('sitting_runner.STEPS', (20,), 'dict', 3),
        ('sitting_runner.STEPS', (20,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 20), ('sitting_runner.BY_NAME', (20, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (20, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 20),
        ('sitting_runner.MUST_RUN_FIRST', (20, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 2),
        ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 3), ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 4),
        ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 5), ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 6),
        ('sitting_runner.MUST_RUN_FIRST', (20, 1, 0), 'tuple', 7), ('sitting_runner.MUST_RUN_FIRST', (20, 1), 'tuple', 1),]),
    'begin shows|sitting baseline': ('{"actions": ["Read-only inventory of zbm-zbc/production, every field of the export stated explicitly (round 16: checklist \\"Export shape\\"; null where Railway shows none)", "Confirm environment created after 2025-10-16 and rollback deployments still redeployable", "Read back each service\'s source repo/branch/image; it must equal the frozen plan (D07); detection, ledger, orchestrator and stripe-gateway deploy commit 569b029; no start command on the four owners (D03); schedules UNKNOWN stay untouched (D13)", "Never run railway config apply (.railway/railway.ts) during the sitting: it would reshape Compliance and re-source services", "Close evidence is the raw baseline export: project, environment, service and volume IDs must equal the frozen plan\'s; variable names, domains and source repo/branch/image per service must equal it; captured within 2 hours AND after this begin (round 10b: export after `begin baseline`, close within 30 minutes)", "Sitting-start image source check (runner, at close): in this checkout every file the Compliance Dockerfile copies into the image (services/compliance-py/Dockerfile, deploy/python/requirements.lock.txt, deploy/docker/zbm-entrypoint.sh, deploy/docker/maintenance/launcher.py, deploy/docker/maintenance/backup_config.py, deploy/docker/maintenance/app_env_names.json, deploy/docker/maintenance/cold_config.py, deploy/docker/maintenance/application-prerequisites.json, deploy/docker/maintenance/binary-manifest.json, deploy/gate5/compliance_commission.py, deploy/docker/maintenance/cold, services/compliance-py/src, services/compliance-py/seed) plus the Dockerfile is byte-identical to f5fa44b6 (one digest pinned in the runner; the vendored restic binary is pinned by the Dockerfile); the image filesystem itself is not inspected"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "None: read-only.", "run_kind": "sitting", "step": "baseline"}', [
        ('sitting_runner.FORBIDDEN_DURING_SITTING', (), 'tuple', 0), ('sitting_runner.FORBIDDEN_DURING_SITTING', (), 'tuple', 1),
        ('sitting_runner.FORBIDDEN_DURING_SITTING', (), 'tuple', 2), ('sitting_runner.STEPS', (), 'list', 0),
        ('sitting_runner.STEPS', (0,), 'dict', 0), ('sitting_runner.STEPS', (0,), 'dict', 3), ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 1), ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 2),
        ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 3), ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 4),
        ('sitting_runner.STEPS', (0, 3, 1), 'tuple', 5), ('sitting_runner.STEPS', (0,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 0),
        ('sitting_runner.BY_NAME', (0, 1), 'dict', 3), ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 3), ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 4),
        ('sitting_runner.BY_NAME', (0, 1, 3, 1), 'tuple', 5), ('sitting_runner.BY_NAME', (0, 1), 'dict', 4),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 0), ('sitting_runner.MUST_RUN_FIRST', (0, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (0, 1), 'tuple', 1),]),
    'begin shows|sitting capacity': ('{"about_the_services": "checked in the export of the close. Once the coordinator has opened the five owners, every new deployment of one of them shuts all five for a moment; then the coordinator opens them by itself, at most three times an hour. So one after another, and after each wait until the log of the coordinator says OPENED. A stop can take 40 seconds. If it says STAYS_SHUT_: one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these", "actions": ["After this begin measure all five stores: source_bytes, source_files, available_bytes; run capacity_report on the file. No client is needed, and no growth is written: the record says that growth is not measured in production", "Close evidence: measured_at, stores and (round 19) end_state_export, a full production export taken after this begin: it must equal what the frozen plan leaves; the admission run later compares production with it. portal_health_read_from (round 24): open https://<the portal\'s domain>/health in a browser once more and copy the address from its address bar: the domain in the export must be that one", "The end state must show, for every service, a deployment created after the begin of the last step that changed it (round 20). NOT_DEPLOYED, NOT_DEPLOYED_SINCE, SERVICE_NOT_RUNNING, DEPLOYMENT_GONE or an OLDER deployment names the service. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these. Then deploy it once more (Redeploy on the row of its newest deployment, a removed one too: it takes today\'s variables and that deployment\'s own start command, so look at that command first), look at its health again, take a fresh export and close again; for SERVICE_NOT_RUNNING_YET only wait and export again. SLEEPING counts as running only where app sleeping is on. No earlier step is closed again: what it proved is recorded and compares nothing with the later deployment"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "None: read-only. Admission stays closed.", "run_kind": "sitting", "step": "capacity", "these_must_run_before_you_act": ["backup-trigger", "client-portal", "compliance", "coordinator", "detection", "finance", "ledger", "legal", "observer", "orchestrator", "seo", "stripe-gateway"]}', [
        ('sitting_runner.STEPS', (), 'list', 23), ('sitting_runner.STEPS', (23,), 'dict', 0), ('sitting_runner.STEPS', (23,), 'dict', 3),
        ('sitting_runner.STEPS', (23, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (23, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (23, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (23,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 23),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 3), ('sitting_runner.BY_NAME', (23, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (23, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (23, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 23),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 2),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 3), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 4),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 5), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 6),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 7), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 8),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 9), ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 10),
        ('sitting_runner.MUST_RUN_FIRST', (23, 1, 0), 'tuple', 11), ('sitting_runner.MUST_RUN_FIRST', (23, 1), 'tuple', 1),]),
    'begin shows|sitting closed-configuration': ('{"about_the_new_deployments": "each of these must show, in converged_export, a deployment made after your commit, also one that you do not list in staged_services. Railway may deploy nothing for a service whose values did not change. Then open its newest deployment (Deployments, View logs, Details, Configuration, Deploy, Start command): a Redeploy repeats the start command that this page shows, and nobody knows whether it brings a new image or new limits. coordinator, observer and backup-trigger: never Redeploy a deployment that does not show their start command of the table. If it is missing there, or if there is no deployment at all: contact the coordinator, he says which staged change you press Deploy for. Any other service: Redeploy on the row of its newest deployment, no second commit, if that one has the image of the table; otherwise contact the coordinator too. Compliance stops at config.load by design: its new deployment may be CRASHED", "actions": ["Begin and close refuse if the latest full comparison of production (the new-resources PASS) is more than 6 hours old (BASELINE_STALE). Sitting 1 is one continuous session (D12): after production-branch-repoint there is NO fresh-run recovery (its readback evidence is single-use); if BASELINE_STALE appears, stop and contact the coordinator", "At this PASS the runner prints the deadline for control-activation and schedule-activation (one hour before the first due: 02:00 PST / 03:00 PDT on the next Los Angeles morning); status shows it too", "CONVERGE (round 12-14, path A): begin needs a fresh production export (after the last record); the runner compares it in full with the state the phase must reach. Every difference must be one the frozen plan\'s own closed-configuration operations remove; any other refuses CONVERGE_BEGIN_DRIFT:<what>, nothing begun (round 17). The table shows exactly those differences, one row each (DELETE only for the frozen plan\'s delete operations), then every variable to stage (all again: the Nov 22 staging is not trusted)", "Stage the frozen plan\'s closed-configuration operations: per-role source/settings/disabled variables (BACKUP_LAUNCH_ENABLED=0) and the deletes; Ledger is NOT staged (D06); observer BACKUP_FIRST_DUE_UTC_SECONDS = 11:00 UTC on the day after the America/Los_Angeles date of THIS close (D12; the Nov 22 value is not reused). The staged services must include every role with a difference in the table (recorded at begin)", "Compare staged diff to the printed diff and keep it (its old side is what a rollback puts back); separate approval; press Deploy for the staged changes: only that brings a start command alive, never a Redeploy. Then open the newest deployment of coordinator, observer and backup-trigger, each on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command): it shows what that deployment runs, the settings do not", "Close evidence: the staged readback, own_start_commands (captured_at and, for each of these three, deployment_id and start_command as its own page shows them), the chosen backup_first_due_utc_seconds (checked and recorded), converged_export (a fresh export after the commit, compared with the plan by the one comparison: the PASS note names exactly the fields compared and not compared; checklist \\"Comparison rules\\") and converged_values (written by deploy/gate5/converged_values_readback.py after the commit: the plan\'s non-secret values, read back)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "first_due": {"BACKUP_FIRST_DUE_UTC_SECONDS_of_observer": 1798282800, "how": "if the close comes later than that, the number of the next day is needed: then set it on observer anew, commit and deploy observer before you close", "right_if_you_close_before": "2026-12-26T00:00:00-08:00"}, "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Before the commit: discard the staged changes, nothing else. After it: first put source, settings and variables of the touched services back to the old side of the kept staged diff, compare, then press Deploy for that. Never Redeploy an older deployment instead: it takes the new variables.", "run_kind": "sitting", "step": "closed-configuration", "the_close_wants_a_new_deployment_of": ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"]}', [
        ('sitting_runner.STEPS', (), 'list', 5), ('sitting_runner.STEPS', (5,), 'dict', 0), ('sitting_runner.STEPS', (5,), 'dict', 3),
        ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (5, 3, 1), 'tuple', 5), ('sitting_runner.STEPS', (5,), 'dict', 4),
        ('sitting_runner.BY_NAME', (), 'dict', 5), ('sitting_runner.BY_NAME', (5, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 2), ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 3),
        ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 4), ('sitting_runner.BY_NAME', (5, 1, 3, 1), 'tuple', 5),
        ('sitting_runner.BY_NAME', (5, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 5), ('sitting_runner.MUST_RUN_FIRST', (5, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (5, 1), 'tuple', 1),]),
    'begin shows|sitting compliance-commission': ('{"about_the_services": "checked in the export of this begin. A service that runs is not yet healthy: look at the health of the ledger right before you commit the one-shot. It can be started only once: with the ledger down it is spent for nothing", "actions": ["First of all, while nothing is staged: the legacy Ledger runs production@569b029 with the committed compliance-py grant; redeploy its CURRENT deployment only if the commit did not restart it (D06). Once the one-shot is staged, no Deploy and no Redeploy before the GO of this step", "Before begin, staged only (not committed): on Compliance, LEDGER_SERVICE_URL=http://ledger.railway.internal:8090 and start command = the exact compliance_README one-shot; begin refuses unless the staged readback shows both and nothing else, plus the Compliance guard (its rows as at secret-commit: exactly deployment_status and stopped_at). And, as its own file (--production-export, round 21), a fresh full production export, taken after the secret-commit PASS and right before or after the guard: both must show the same status and the same names of Compliance. Take it before you stage the one-shot, or list the staged name LEDGER_SERVICE_URL in stagedChanges (names only)", "Compliance: press Deploy for the staged one-shot and URL: that commit starts it, once (restart NEVER). Do not press Redeploy or Restart, and deploy nothing a second time. Capture the COMMISSIONED_CLOSED output", "Then stage the start command back to none and press Deploy for that as well (D11). This new deployment runs the normal command and ends at config.load: that is right, the Legal URL comes at routing. Open it on Railway: Deployments, View logs, Details, Configuration, Deploy, Start command: it must show none. That page shows what this deployment runs; the settings of the service do not. LEDGER_SERVICE_URL stays until ledger-switch", "Close evidence is the COMMISSIONED_CLOSED output object exactly as compliance_commission.py prints it (both passes, same proposal id, log_sha256) plus start_command_readback: null (D11 restored) and its start_command_captured_at, read after the last commit of this step, and after_the_one_shot: that second deployment: deployment_id, deployment_created_at (after committed_at), start_command null as its own page shows it, log_ends_at \\"config.load\\", captured_at; and committed_at (round 22: it is null before the one-shot too); Railway deployment status is never proof. The guard\'s Compliance names at begin are the WHOLE list (round 19)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stop Compliance; leave store untouched for inspection; legacy Ledger unchanged.", "run_kind": "sitting", "starts_only_once": "this step can be begun only once for this project, in this run or any other. Once it is begun, nothing gives a second start: not a new run, not `stop`, not a FAIL. If it goes wrong after that, only the coordinator can plan what comes next. If you are not ready to finish it now, do not type the phrase", "step": "compliance-commission", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["ledger"]}', [
        ('sitting_runner.STEPS', (), 'list', 8), ('sitting_runner.STEPS', (8,), 'dict', 0), ('sitting_runner.STEPS', (8,), 'dict', 3),
        ('sitting_runner.STEPS', (8, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (8, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (8, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (8, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (8, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (8,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 8),
        ('sitting_runner.BY_NAME', (8, 1), 'dict', 3), ('sitting_runner.BY_NAME', (8, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (8, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (8, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (8, 1, 3, 1), 'tuple', 3), ('sitting_runner.BY_NAME', (8, 1, 3, 1), 'tuple', 4),
        ('sitting_runner.BY_NAME', (8, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 3),
        ('sitting_runner.MUST_RUN_FIRST', (8, 1, 0), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (8, 1), 'tuple', 1),]),
    'begin shows|sitting control-activation': ('{"about_the_services": "shut, and not fenced by their logs. The coordinator first, then the observer. A first start that opened nothing may be repeated in this step; an owner whose log says fenced true is deployed again before that", "actions": ["Enable coordinator, then observer and alerts; deploy each after this begin (round 20: the end state must show it). The first start of the coordinator opens all five owners: its log must say phase OPEN, open true, reason OPENED or FOUND_OPEN, and the log of each owner must end with phase OPEN, fenced false. While the observer does not run yet, NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE comes after it: that is right then, deploy the observer; within a minute of its start the log of the coordinator ends with FOUND_OPEN, and only that closes the step", "Two ways, and capacity asks for no redeploy after either (round 22): commit both once without deploying, then deploy the coordinator, look at its log, then the observer with its alerts; or commit and deploy the coordinator, look at its log, then commit and deploy the observer with its alerts, and give committed_at for each: {service: time}", "If the coordinator ended before it opened anything: read the reason in its log and put the cause right. An owner whose log says fenced true: deploy that owner once more, first of all. Then deploy the coordinator once more: it begins again by itself. If it ends a second time: change nothing, contact the coordinator of this project. If it stays up and its log stands still at another reason than OPENED or FOUND_OPEN: one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these", "Then one authorized request through the coordinator: GET http://coordinator.railway.internal:27001/seo/v1/status, sent from the container of seo (the command stands in the checklist). It must answer 200, and kill_switches.capabilities_by_env must include audit, fetch, render, ai_probe (D16). End that ssh session afterwards: while one is open an owner is not opened again (ANOTHER_PROCESS_IN_ITS_CONTAINER in the log of the coordinator)", "Then the test alert, in the container of the observer: /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py test-alert 1. It must say ACCEPTED, and both mails (subject \\"ZBM backup: TEST\\") must arrive. PENDING, UNKNOWN or FAILED: the observer tries that mail again by itself for an hour, so within that hour give the same command again after some minutes: that begins nothing new. Later, or if you are not sure: look at the mail provider, then take the next number (eight in all), because after the hour the same number sends nothing any more. The next number also after the observer was deployed again: one that was accepted before writes no line any more. Any other mail of the observer than TEST: do what that mail says first, another test alert does not end it, and the close names it. End that session too", "Close evidence: staged coordinator and observer; supervisor_logs of coordinator, observer and the five owners, each with the deployment_id and deployment_created_at of its newest deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none). Take the export first and read the log of the coordinator after it, last of all: only it says whether an owner was lost meanwhile. Then through_the_coordinator 200 and seo_capabilities_by_env as that request answered; alert_delivery_receipt_id: one of the provider_message_ids of the test alert"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "Stage observer alerts and coordinator launch off, then press Deploy for that. From then on no caller reaches the five: the coordinator is their only address.", "run_kind": "sitting", "step": "control-activation", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["ledger", "legal", "compliance", "finance", "seo"]}', [
        ('sitting_runner.STEPS', (), 'list', 17), ('sitting_runner.STEPS', (17,), 'dict', 0), ('sitting_runner.STEPS', (17,), 'dict', 3),
        ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (17, 3, 1), 'tuple', 5),
        ('sitting_runner.STEPS', (17,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 17), ('sitting_runner.BY_NAME', (17, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 2), ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 3),
        ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 4), ('sitting_runner.BY_NAME', (17, 1, 3, 1), 'tuple', 5),
        ('sitting_runner.BY_NAME', (17, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 8),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 12), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 17),
        ('sitting_runner.MUST_RUN_FIRST', (17, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (17, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (17, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (17, 1, 0), 'tuple', 2),
        ('sitting_runner.MUST_RUN_FIRST', (17, 1, 0), 'tuple', 3), ('sitting_runner.MUST_RUN_FIRST', (17, 1, 0), 'tuple', 4),
        ('sitting_runner.MUST_RUN_FIRST', (17, 1), 'tuple', 1),]),
    'begin shows|sitting crash-notification': ('{"about_the_services": "its alerts; a try that fails is repeated in this step", "actions": ["Founder confirms effective notification settings; approved synthetic crash on the approved target, backup-trigger (D09); matching email received", "Close evidence: service, the crashed deployment_id (not recorded before in this run) and its deployment_created_at (after this begin, round 19: the crash is made with a new deployment), deployment_status CRASHED, crashed_at and captured_at (both after this begin), matching_email_received"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "First put back whatever made the crash (variable, start command or image), then press Deploy for that. Only if nothing on the service was changed for the crash: Redeploy its recorded healthy deployment.", "run_kind": "sitting", "step": "crash-notification", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["observer"]}', [
        ('sitting_runner.STEPS', (), 'list', 18), ('sitting_runner.STEPS', (18,), 'dict', 0), ('sitting_runner.STEPS', (18,), 'dict', 3),
        ('sitting_runner.STEPS', (18, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (18, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (18,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 18), ('sitting_runner.BY_NAME', (18, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (18, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (18, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (18, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 13),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 18), ('sitting_runner.MUST_RUN_FIRST', (18, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (18, 1, 0), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (18, 1), 'tuple', 1),]),
    'begin shows|sitting decisions': ('{"actions": ["No open_decisions.json entry is OPEN or RECOMMENDED; DEFERRED and FOUNDER_CONFIRMATION_REQUIRED entries do not block this step but still block every step they list (named by status in the closing note); frozen plan bytes, code manifest and inputs unchanged", "Founder approval (round 9, round 10): the runner prints EVERY decision (id, status, the steps it blocks, its full text, fp); Andre checks the whole list, then types on this Mac the fp of EVERY decision, whatever its status, one prompt each (zero decisions refuse); the typed fps and the whole decision set are recorded", "Any change to open_decisions.json on disk refuses CODE_DRIFT:open_decisions.json at the next begin/close (the file is in the run manifest, checked first); after the decisions PASS a second check recomputes the set from the pinned bytes and refuses DECISIONS_CHANGED if it differs from the recorded one"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "None.", "run_kind": "sitting", "step": "decisions"}', [
        ('sitting_runner.STEPS', (), 'list', 1), ('sitting_runner.STEPS', (1,), 'dict', 0), ('sitting_runner.STEPS', (1,), 'dict', 3),
        ('sitting_runner.STEPS', (1, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (1, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (1, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (1,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 1),
        ('sitting_runner.BY_NAME', (1, 1), 'dict', 3), ('sitting_runner.BY_NAME', (1, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (1, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (1, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (1, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 1),
        ('sitting_runner.MUST_RUN_FIRST', (1, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (1, 1), 'tuple', 1),]),
    'begin shows|sitting ledger-switch': ('{"actions": ["After COMMISSIONED_CLOSED: stage the Ledger owner change and the removal of LEDGER_SERVICE_URL from Compliance; compare against frozen plan; keep the staged diff, its old side with the values is what a rollback puts back; separate approval; press Deploy for the staged changes, never commit without deploying: only this Deploy starts the owner image, routing repeats it", "Close evidence: staged services exactly ledger and compliance (captured_at), plus the names-only Compliance variable readback after the commit with its own compliance_names_captured_at; LEDGER_SERVICE_URL must be absent. The export of the close must show the new deployment of the Ledger, and that it runs (look at its health too)"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "run_kind": "sitting", "step": "ledger-switch", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands"}', [
        ('sitting_runner.STEPS', (), 'list', 9), ('sitting_runner.STEPS', (9,), 'dict', 0), ('sitting_runner.STEPS', (9,), 'dict', 3),
        ('sitting_runner.STEPS', (9, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (9, 3, 1), 'tuple', 1), ('sitting_runner.STEPS', (9,), 'dict', 4),
        ('sitting_runner.BY_NAME', (), 'dict', 9), ('sitting_runner.BY_NAME', (9, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (9, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (9, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (9, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 4),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 9), ('sitting_runner.MUST_RUN_FIRST', (9, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (9, 1), 'tuple', 1),]),
    'begin shows|sitting merge': ('{"actions": ["Approve exact reviewed head and CI; squash merge: main no longer reaches the four production-branch services (D07)", "Read back: detection, ledger, orchestrator, stripe-gateway still deploy DarksiedCEO/zbm-zbc production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a with the image digest recorded at the repoint; one deployment id per service, all different (an id recorded earlier for another service refuses); each row captured after this begin, at most 30 minutes old; the ids are recorded; each with its deployment_created_at: the deployment the repoint readback showed, or a newer one if something redeployed the service since (it is named, round 19); operator attestation result PASS"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Revert commit on main; redeploy the recorded post-repoint deployment of any service that left production@569b029.", "run_kind": "sitting", "step": "merge", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands"}', [
        ('sitting_runner.STEPS', (), 'list', 3), ('sitting_runner.STEPS', (3,), 'dict', 0), ('sitting_runner.STEPS', (3,), 'dict', 3),
        ('sitting_runner.STEPS', (3,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 3), ('sitting_runner.BY_NAME', (3, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (3, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 1),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 3), ('sitting_runner.MUST_RUN_FIRST', (3, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (3, 1), 'tuple', 1),]),
    'begin shows|sitting new-resources': ('{"actions": ["ADOPT (round 12, path A): the first sitting (Nov 21) already created compliance, coordinator, observer, backup-trigger and the EMPTY client-portal, and the compliance/coordinator/observer volumes. Create nothing, delete nothing, stage nothing", "After this begin, export production (the same export as the baseline) and close with it: every service and volume id must equal the frozen plan\'s; each adopted volume mounted on its role at the plan\'s path (/data compliance, /volume coordinator and observer), us-west2, 5000 MB; client-portal still empty (D01: no source, domain or variables); no staged changes. The adopted ids are recorded for every later step"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "None: read-only.", "run_kind": "sitting", "step": "new-resources"}', [
        ('sitting_runner.STEPS', (), 'list', 4), ('sitting_runner.STEPS', (4,), 'dict', 0), ('sitting_runner.STEPS', (4,), 'dict', 3),
        ('sitting_runner.STEPS', (4, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (4, 3, 1), 'tuple', 1), ('sitting_runner.STEPS', (4,), 'dict', 4),
        ('sitting_runner.BY_NAME', (), 'dict', 4), ('sitting_runner.BY_NAME', (4, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (4, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (4, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (4, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 4),
        ('sitting_runner.MUST_RUN_FIRST', (4, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (4, 1), 'tuple', 1),]),
    'begin shows|sitting owner-activation:compliance': ('{"about_the_services": "their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage BACKUP_LAUNCH_ENABLED=1 on compliance; press Deploy for it (not Redeploy). Now only its supervisor runs; compliance itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. Its /health answers 200 with \\"open\\":false: that proves nothing", "Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member compliance, phase CLOSED, fenced false, reason NEW. Then the next owner. \\"phase\\":\\"REFUSED\\": it did not start; the reason stands in that line. Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator", "Close evidence: staged service compliance only, plus supervisor_logs: compliance with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "run_kind": "sitting", "step": "owner-activation:compliance", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:compliance"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:legal"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:ledger"}, {"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}], "these_must_run_before_you_act": ["ledger", "legal"]}', [
        ('sitting_runner.STEPS', (), 'list', 14), ('sitting_runner.STEPS', (14,), 'dict', 0), ('sitting_runner.STEPS', (14,), 'dict', 3),
        ('sitting_runner.STEPS', (14, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (14, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (14, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (14,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 14),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 3), ('sitting_runner.BY_NAME', (14, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (14, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (14, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 5),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 9), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 14),
        ('sitting_runner.MUST_RUN_FIRST', (14, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (14, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (14, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (14, 1), 'tuple', 1),
        ('sitting_runner.BACK_FROM', (), 'tuple', 4),]),
    'begin shows|sitting owner-activation:finance': ('{"about_the_services": "their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage BACKUP_LAUNCH_ENABLED=1 on finance; press Deploy for it (not Redeploy). Now only its supervisor runs; finance itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. Its /health answers 200 with \\"open\\":false: that proves nothing", "Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member finance, phase CLOSED, fenced false, reason NEW. Then the next owner. \\"phase\\":\\"REFUSED\\": it did not start; the reason stands in that line. Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator", "Close evidence: staged service finance only, plus supervisor_logs: finance with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on finance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "run_kind": "sitting", "step": "owner-activation:finance", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on finance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:finance"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:compliance"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:legal"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:ledger"}, {"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}], "these_must_run_before_you_act": ["ledger", "legal", "compliance"]}', [
        ('sitting_runner.STEPS', (), 'list', 15), ('sitting_runner.STEPS', (15,), 'dict', 0), ('sitting_runner.STEPS', (15,), 'dict', 3),
        ('sitting_runner.STEPS', (15, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (15, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (15, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (15,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 15),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 3), ('sitting_runner.BY_NAME', (15, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (15, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (15, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 6),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 10), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 15),
        ('sitting_runner.MUST_RUN_FIRST', (15, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (15, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (15, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (15, 1, 0), 'tuple', 2),
        ('sitting_runner.MUST_RUN_FIRST', (15, 1), 'tuple', 1), ('sitting_runner.BACK_FROM', (), 'tuple', 5),]),
    'begin shows|sitting owner-activation:ledger': ('{"about_the_services": "their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage BACKUP_LAUNCH_ENABLED=1 on ledger; press Deploy for it (not Redeploy). Now only its supervisor runs; ledger itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. Its /health answers 200 with \\"open\\":false: that proves nothing", "Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member ledger, phase CLOSED, fenced false, reason NEW. Then the next owner. \\"phase\\":\\"REFUSED\\": it did not start; the reason stands in that line. Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator", "Close evidence: staged service ledger only, plus supervisor_logs: ledger with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "run_kind": "sitting", "step": "owner-activation:ledger", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:ledger"}, {"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}]}', [
        ('sitting_runner.STEPS', (), 'list', 12), ('sitting_runner.STEPS', (12,), 'dict', 0), ('sitting_runner.STEPS', (12,), 'dict', 3),
        ('sitting_runner.STEPS', (12, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (12, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (12, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (12,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 12),
        ('sitting_runner.BY_NAME', (12, 1), 'dict', 3), ('sitting_runner.BY_NAME', (12, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (12, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (12, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (12, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 3),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 7), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 12),
        ('sitting_runner.MUST_RUN_FIRST', (12, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (12, 1), 'tuple', 1),
        ('sitting_runner.BACK_FROM', (), 'tuple', 2),]),
    'begin shows|sitting owner-activation:legal': ('{"about_the_services": "their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage BACKUP_LAUNCH_ENABLED=1 on legal; press Deploy for it (not Redeploy). Now only its supervisor runs; legal itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. Its /health answers 200 with \\"open\\":false: that proves nothing", "Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member legal, phase CLOSED, fenced false, reason NEW. Then the next owner. \\"phase\\":\\"REFUSED\\": it did not start; the reason stands in that line. Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator", "Close evidence: staged service legal only, plus supervisor_logs: legal with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "run_kind": "sitting", "step": "owner-activation:legal", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:legal"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:ledger"}, {"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}], "these_must_run_before_you_act": ["ledger"]}', [
        ('sitting_runner.STEPS', (), 'list', 13), ('sitting_runner.STEPS', (13,), 'dict', 0), ('sitting_runner.STEPS', (13,), 'dict', 3),
        ('sitting_runner.STEPS', (13, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (13, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (13, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (13,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 13),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 3), ('sitting_runner.BY_NAME', (13, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (13, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (13, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 4),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 8), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 13),
        ('sitting_runner.MUST_RUN_FIRST', (13, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (13, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (13, 1), 'tuple', 1), ('sitting_runner.BACK_FROM', (), 'tuple', 3),]),
    'begin shows|sitting owner-activation:seo': ('{"about_the_services": "their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage BACKUP_LAUNCH_ENABLED=1 on seo; press Deploy for it (not Redeploy). Now only its supervisor runs; seo itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. Its /health answers 200 with \\"open\\":false: that proves nothing", "Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member seo, phase CLOSED, fenced false, reason NEW. Then the next owner. \\"phase\\":\\"REFUSED\\": it did not start; the reason stands in that line. Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator", "Close evidence: staged service seo only, plus supervisor_logs: seo with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on seo, press Deploy for it; stop activation order. It serves again then, at its own address.", "run_kind": "sitting", "step": "owner-activation:seo", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on seo, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:seo"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on finance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:finance"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:compliance"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop activation order. It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.", "step": "owner-activation:legal"}, {"rollback": "Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop activation order. It serves again then, at its own address.", "step": "owner-activation:ledger"}, {"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}], "these_must_run_before_you_act": ["ledger", "legal", "compliance", "finance"]}', [
        ('sitting_runner.STEPS', (), 'list', 16), ('sitting_runner.STEPS', (16,), 'dict', 0), ('sitting_runner.STEPS', (16,), 'dict', 3),
        ('sitting_runner.STEPS', (16, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (16, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (16, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (16,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 16),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 3), ('sitting_runner.BY_NAME', (16, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (16, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (16, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 7),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 11), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 16),
        ('sitting_runner.MUST_RUN_FIRST', (16, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (16, 1, 0), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (16, 1, 0), 'tuple', 1), ('sitting_runner.MUST_RUN_FIRST', (16, 1, 0), 'tuple', 2),
        ('sitting_runner.MUST_RUN_FIRST', (16, 1, 0), 'tuple', 3), ('sitting_runner.MUST_RUN_FIRST', (16, 1), 'tuple', 1),
        ('sitting_runner.BACK_FROM', (), 'tuple', 6),]),
    'begin shows|sitting owner-limits': ('{"about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Stage approved limits on ledger, legal, finance, seo; the operator reads back effective byte limits (not checked by the runner: close evidence is the staged-services readback); approve; press Deploy for the staged limits, never commit without deploying: nobody knows whether a later Redeploy brings limits"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "run_kind": "sitting", "step": "owner-limits", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.", "step": "owner-limits"}, {"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}]}', [
        ('sitting_runner.STEPS', (), 'list', 11), ('sitting_runner.STEPS', (11,), 'dict', 0), ('sitting_runner.STEPS', (11,), 'dict', 3),
        ('sitting_runner.STEPS', (11, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (11,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 11),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 3), ('sitting_runner.BY_NAME', (11, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 6),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 11), ('sitting_runner.MUST_RUN_FIRST', (11, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (11, 1), 'tuple', 1), ('sitting_runner.BACK_FROM', (), 'tuple', 1),]),
    'begin shows|sitting portal': ('{"actions": ["Packages-only session: publish approved portal image; verify digest and anonymous pull; logout", "Approved service/domain/cost; settings before first deploy; public health; acceptance flow"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "Remove portal domain and service after founder inspection; package deletion only with founder approval.", "run_kind": "sitting", "step": "portal", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["legal", "coordinator"]}', [
        ('sitting_runner.STEPS', (), 'list', 22), ('sitting_runner.STEPS', (22,), 'dict', 0), ('sitting_runner.STEPS', (22,), 'dict', 3),
        ('sitting_runner.STEPS', (22,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 22), ('sitting_runner.BY_NAME', (22, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (22, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 15),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 22), ('sitting_runner.MUST_RUN_FIRST', (22, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (22, 1, 0), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (22, 1, 0), 'tuple', 1),
        ('sitting_runner.MUST_RUN_FIRST', (22, 1), 'tuple', 1),]),
    'begin shows|sitting production-branch-repoint': ('{"about_the_services": "checked from the file of this begin", "actions": ["Branch production exists on DarksiedCEO/zbm-zbc with head 569b029 (D07)", "Custody check (round 15), before this first step that cannot be undone: begin lists every value the writer could ask for at secret-provision (the new backup/alert values and every existing credential: the runner cannot see which are Sealed) and asks, one by one, HELD <name> <chain head>: you hold a copy in the password manager. Anything else refuses CUSTODY_NOT_CONFIRMED and nothing is begun", "Before begin (round 20): the image digest each of the four services runs now, with its deployment_commit (all 40 characters), deployment_id and deployment_created_at, in a file of its own (begin --evidence); take each digest from the page of that service, with its deployment_status (it must be the deployment that RUNS), and the value of LEDGER_LOG_PATH that the service ledger has now (ledger_log_path)", "Stage source branch=production for detection, ledger, orchestrator, stripe-gateway only; nothing else staged; approve; commit", "If the commit started a new build, redeploy each service\'s recorded pre-repoint deployment (same image)", "Read back per service: branch production, branch head and deployment commit 569b029, image digest unchanged; Ledger: same volume at /data, LEDGER_LOG_PATH as ledger-switch sets it, variable names, restart policy and all other settings unchanged; captured_at = the instant of this readback (after this begin, at most 30 minutes old); record new rollback deployment IDs: per service deployment_id and deployment_created_at (round 19: Railway\'s own creation time; either the deployment the baseline export showed or a newer one)", "Per service also `before`: the deployment that ran when you read the file of this begin (id, creation time, commit, image digest), read on Railway once more, not copied from the file of the begin. Where it differs from that file, the close asks about it (round 21): a file copied wrong at the begin is no obstacle, a changed image is", "Begin first rehearses every later step in memory (round 18): the evidence an honest operator would give, built from the frozen plan and local git, goes through each step\'s own begin and close checks. A refusal there is a refusal here, before anything is typed: NOT_READY:<step>:<code>. It also refuses when the baseline PASS is more than 3 h 30 min old (6 h minus 2 h 30 min for the steps up to the next full comparison, new-resources). Fetch main first: the lane must not be merged yet and main must not have moved past the reviewed head. What cannot be known early is listed in the checklist (Round 18)"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Stage source branch back to its frozen value for the affected service; redeploy its recorded pre-repoint deployment; read back commit 569b029.", "run_kind": "sitting", "step": "production-branch-repoint", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["detection", "ledger", "orchestrator", "stripe-gateway"]}', [
        ('sitting_runner.STEPS', (), 'list', 2), ('sitting_runner.STEPS', (2,), 'dict', 0), ('sitting_runner.STEPS', (2,), 'dict', 3),
        ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 5),
        ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 6), ('sitting_runner.STEPS', (2, 3, 1), 'tuple', 7), ('sitting_runner.STEPS', (2,), 'dict', 4),
        ('sitting_runner.BY_NAME', (), 'dict', 2), ('sitting_runner.BY_NAME', (2, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 2), ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 3),
        ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 4), ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 5),
        ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 6), ('sitting_runner.BY_NAME', (2, 1, 3, 1), 'tuple', 7),
        ('sitting_runner.BY_NAME', (2, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 2), ('sitting_runner.MUST_RUN_FIRST', (2, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (2, 1, 0), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (2, 1, 0), 'tuple', 1),
        ('sitting_runner.MUST_RUN_FIRST', (2, 1, 0), 'tuple', 2), ('sitting_runner.MUST_RUN_FIRST', (2, 1, 0), 'tuple', 3),
        ('sitting_runner.MUST_RUN_FIRST', (2, 1), 'tuple', 1),]),
    'begin shows|sitting routing': ('{"about_the_services": "deploy the ledger first and look at its health, then the other three", "about_the_way_back": "to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator", "actions": ["Staged routing phase is the only URL writer (D02); existing public domains stay (D08); compare the raw staged diff, not CLI list output (D05); approve; commit", "First the Ledger, which this step changes nothing on: open its newest deployment. It must be the one that the Deploy of ledger-switch made, with the owner image; then press Redeploy on that row. If it is an older one, press nothing: it would start the legacy Ledger with PORT 27001; contact the coordinator. Look at its health before you go on: the other three ask it", "Read back the Ledger: image-sourced, digest equal to the owner image the ledger-switch phase set", "Then redeploy CURRENT deployments of orchestrator, stripe-gateway, detection (production@569b029); never rebuild from main; read back repo DarksiedCEO/zbm-zbc, branch production, deployment commit 569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a and the image digest recorded at the repoint (D07)", "All four deployments are new: created after this begin (deployment_created_at, round 19), ids never seen before, and all four run (the export of the close shows it)"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "run_kind": "sitting", "step": "routing", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "the_whole_way_back": [{"rollback": "First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back orchestrator, stripe-gateway and detection: production@569b029, never a build from main.", "step": "routing"}, {"rollback": "First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command) and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.", "step": "ledger-switch"}]}', [
        ('sitting_runner.STEPS', (), 'list', 10), ('sitting_runner.STEPS', (10,), 'dict', 0), ('sitting_runner.STEPS', (10,), 'dict', 3),
        ('sitting_runner.STEPS', (10, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (10, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (10, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (10, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (10, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (10,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 10),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 3), ('sitting_runner.BY_NAME', (10, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (10, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (10, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (10, 1, 3, 1), 'tuple', 3), ('sitting_runner.BY_NAME', (10, 1, 3, 1), 'tuple', 4),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 2),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 5), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 10),
        ('sitting_runner.MUST_RUN_FIRST', (10, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (10, 1), 'tuple', 1),
        ('sitting_runner.BACK_FROM', (), 'tuple', 0),]),
    'begin shows|sitting schedule-activation': ('{"about_the_services": "and all five are open: if the coordinator does not answer, the trigger asks for up to ten minutes before it ends", "actions": ["First put back whatever made the crash of the step before. Stage trigger launch and cron 0 11 * * * and do not deploy yet; read back trigger launch, cron and the observer first due; first due must equal the value recorded at closed-configuration (D12: 11:00 UTC on the day after the America/Los_Angeles date of that close); captured_at = the instant of this readback", "Then wait two minutes, because the clock of your Mac may be ahead, and press Deploy for these staged changes (round 20): the latest deployment of backup-trigger is the one that crashed, and a Redeploy would repeat the start command of the crash. The end state must show a deployment created after captured_at (round 21)", "Close evidence: the readback, and trigger_runs: that new deployment on its own page (Deployments, View logs, Details, Configuration, Deploy, Start command): deployment_id, deployment_created_at (after captured_at), start_command as the page shows it, captured_at", "Nothing is due yet, so the trigger ends at once, also when the business is shut. If the coordinator or the observer does not answer, it asks again for up to ten minutes and only then ends with an error (exit 2, or 3 with the reason). So take the export 13 minutes after that deployment was made, not before: the close compares the two times. Railway starts it again only by its cron (restart policy NEVER). If it ended with an error, look at the logs of coordinator and observer: what refused to start or is gone is put right first, then Redeploy backup-trigger. If its log says BACKUP_TRIGGER_DUE_IS_BLOCKED with a word (exit 3), no backup can begin, and the word says why: change nothing, contact the coordinator of this project", "That the business is open is said by the coordinator alone: open its log when the 13 minutes are over and the export is taken. Its last line must say phase OPEN, open true, reason OPENED or FOUND_OPEN. What is wrong although all are open is told by the observer alone: open its log after the export and before that of the coordinator. If it was deployed again since its test alert, give the test alert with the next number first, as in control-activation: only an accepted mail shows that its mails arrive. Close evidence: supervisor_logs of observer and coordinator, each with deployment_id, deployment_created_at, captured_at (when you read it) and lines: every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none). If the coordinator says anything else, one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "Stage the trigger cron cleared and BACKUP_LAUNCH_ENABLED=0 on backup-trigger, then press Deploy for that: without it the running trigger keeps both.", "run_kind": "sitting", "step": "schedule-activation", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands", "these_must_run_before_you_act": ["coordinator", "observer"]}', [
        ('sitting_runner.STEPS', (), 'list', 19), ('sitting_runner.STEPS', (19,), 'dict', 0), ('sitting_runner.STEPS', (19,), 'dict', 3),
        ('sitting_runner.STEPS', (19, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (19, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (19, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (19, 3, 1), 'tuple', 3),
        ('sitting_runner.STEPS', (19, 3, 1), 'tuple', 4), ('sitting_runner.STEPS', (19,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 19),
        ('sitting_runner.BY_NAME', (19, 1), 'dict', 3), ('sitting_runner.BY_NAME', (19, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (19, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (19, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (19, 1, 3, 1), 'tuple', 3), ('sitting_runner.BY_NAME', (19, 1, 3, 1), 'tuple', 4),
        ('sitting_runner.BY_NAME', (19, 1), 'dict', 4), ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 14),
        ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 19), ('sitting_runner.MUST_RUN_FIRST', (19, 1), 'tuple', 0),
        ('sitting_runner.MUST_RUN_FIRST', (19, 1, 0), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (19, 1, 0), 'tuple', 1),
        ('sitting_runner.MUST_RUN_FIRST', (19, 1), 'tuple', 1),]),
    'begin shows|sitting schedule-removal': ('{"actions": ["Separately approved removal of platform backupSchedules on the four owner volumes; read back"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "further_back": "this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator", "pre_check": null, "rollback": "Re-add the recorded schedules if readback differs.", "run_kind": "sitting", "step": "schedule-removal"}', [
        ('sitting_runner.STEPS', (), 'list', 21), ('sitting_runner.STEPS', (21,), 'dict', 0), ('sitting_runner.STEPS', (21,), 'dict', 3),
        ('sitting_runner.STEPS', (21,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 21), ('sitting_runner.BY_NAME', (21, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (21, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 21),
        ('sitting_runner.MUST_RUN_FIRST', (21, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (21, 1), 'tuple', 1),]),
    'begin shows|sitting secret-commit': ('{"actions": ["Begin needs Compliance guard evidence: every Compliance deployment stopped at config.load, one row each with exactly the keys deployment_status and stopped_at (a file of another shape is refused: correct it and begin again); COMPLIANCE_LEGAL_URL absent and both Legal tokens present; no railway config apply. And, as its own file (--production-export, round 18), a fresh full production export, more than 60 s after the writer PASS and right before or after the guard (round 21: both must show the same status and names of Compliance), equal to the closed-configuration state plus exactly the writer\'s names (all in variableNames, or all listed as plain names in stagedChanges if Railway shows them staged)", "Staged diff contains exactly the writer names from writer-state.json and nothing else (D04); approve; commit; close evidence lists those staged names (compared with writer-state.json and with the begin export) and live_variable_names: after the commit, every variable name each written service has in production (names only: they do not prove the values), with its own live_names_captured_at after this begin (round 19)", "Read back (round 15: the runner checks commit AND deployment ids): legacy Ledger, orchestrator, stripe-gateway and detection each show repo DarksiedCEO/zbm-zbc, branch production, deployment commit 569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a, the image digest recorded at the repoint (D06, D07), a deployment id and a captured_at after this begin and at most 30 minutes old; the four ids must differ, an id recorded earlier for another service refuses, and each of the four that this commit staged must show a deployment id not recorded at any earlier step (READBACK_REPLAYED) nor shown by the begin export, created after this begin (deployment_created_at, round 19); a service the commit did not touch shows the deployment seen last, or a newer one (it is named); the ids are recorded; zero staged changes remain"], "before_you_commit": "note the time now, before you approve the last commit of this step: the close file needs it. committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z. Deploy after the commit, not before it. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service", "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Do not discard: writes are durable. Reconcile names against writer-state.json; redeploy recorded rollback deployments if a build changed.", "run_kind": "sitting", "step": "secret-commit", "the_close_takes_two_files": "--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that is right here). The runner reads from it whether every service this step changes was deployed and how it stands"}', [
        ('sitting_runner.STEPS', (), 'list', 7), ('sitting_runner.STEPS', (7,), 'dict', 0), ('sitting_runner.STEPS', (7,), 'dict', 3),
        ('sitting_runner.STEPS', (7, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (7, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (7, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (7,), 'dict', 4), ('sitting_runner.BY_NAME', (), 'dict', 7),
        ('sitting_runner.BY_NAME', (7, 1), 'dict', 3), ('sitting_runner.BY_NAME', (7, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (7, 1, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (7, 1, 3, 1), 'tuple', 2),
        ('sitting_runner.BY_NAME', (7, 1), 'dict', 4), ('sitting_runner.TIME_FOR_EACH_STEPS', (), 'tuple', 1),
        ('sitting_runner.CLOSE_TAKES_AN_EXPORT', (), 'tuple', 2), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 7),
        ('sitting_runner.MUST_RUN_FIRST', (7, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (7, 1), 'tuple', 1),]),
    'begin shows|sitting secret-provision': ('{"actions": ["Begin needs the inventory export (R14-Q1): a fresh production export captured after the closed-configuration PASS, with nothing staged anywhere (D04); the binding (writer_binding.py, built from that same export) must list exactly its variable names per service", "provision_operator.py --apply with four confirmations; hidden input on this terminal only", "R14-Q1: the writer first runs a read-only preflight (reads, every names check, every hidden entry, the plan); nothing is recorded and no one-time latch is taken until it reports READY. If it stops before READY (refusal, a wrong entry three times, Ctrl-C), begin refuses WRITER_PREFLIGHT_NOTHING_BEGUN and the step can be begun again", "Round 13 (option A): when production has none of a backup/alert value, the writer asks for it and creates it: coordinator BACKUP_RESTIC_PASSWORD (32-128 characters), BACKUP_B2_KEY_ID (at least 10), BACKUP_B2_APPLICATION_KEY (at least 20) and observer BACKUP_RESEND_API_KEY (at least 32 characters); begin lists them under writer_will_ask_for. Type each from the password manager, twice, hidden; never paste it anywhere else; evidence carries names only"], "chain_head": "00000000", "forbidden_during_sitting": ["railway config apply", "accept-deploy beyond the current step\'s reviewed staged diff", "deploying detection, ledger, orchestrator or stripe-gateway from main"], "pre_check": null, "rollback": "Reconcile names-only state against fresh remote names; never rerun; prepare separately approved continuation.", "run_kind": "sitting", "starts_only_once": "this step can be begun only once for this project, in this run or any other. Once it is begun, nothing gives a second start: not a new run, not `stop`, not a FAIL. If it goes wrong after that, only the coordinator can plan what comes next. If you are not ready to finish it now, do not type the phrase", "step": "secret-provision"}', [
        ('sitting_runner.STEPS', (), 'list', 6), ('sitting_runner.STEPS', (6,), 'dict', 0), ('sitting_runner.STEPS', (6,), 'dict', 3),
        ('sitting_runner.STEPS', (6, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (6, 3, 1), 'tuple', 1),
        ('sitting_runner.STEPS', (6, 3, 1), 'tuple', 2), ('sitting_runner.STEPS', (6, 3, 1), 'tuple', 3), ('sitting_runner.STEPS', (6,), 'dict', 4),
        ('sitting_runner.BY_NAME', (), 'dict', 6), ('sitting_runner.BY_NAME', (6, 1), 'dict', 3),
        ('sitting_runner.BY_NAME', (6, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (6, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (6, 1, 3, 1), 'tuple', 2), ('sitting_runner.BY_NAME', (6, 1, 3, 1), 'tuple', 3),
        ('sitting_runner.BY_NAME', (6, 1), 'dict', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 6),
        ('sitting_runner.MUST_RUN_FIRST', (6, 1), 'tuple', 0), ('sitting_runner.MUST_RUN_FIRST', (6, 1), 'tuple', 1),]),
    'capacity holds|GROWTH_IS_NOT_MEASURED_HERE': ('refused:CAPACITY_HOLD:legal:GROWTH_IS_NOT_MEASURED_HERE|[{"how": "take one_client_growth_bytes out of the file: there is no client before opening, so nobody can have measured it; close again", "reason": "GROWTH_IS_NOT_MEASURED_HERE", "store": "legal"}]', [
        ('capacity_report.WAYS_OUT', (), 'dict', 3),]),
    'capacity holds|HALF_OF_THE_BYTE_LIMIT_REACHED': ('refused:CAPACITY_HOLD:legal:HALF_OF_THE_BYTE_LIMIT_REACHED|[{"how": "do not raise the limit yourself: the daily backup refuses this store at the limit. Leave the step open, call the coordinator; a higher limit needs Andre and new images", "reason": "HALF_OF_THE_BYTE_LIMIT_REACHED", "store": "legal"}]', [
        ('capacity_report.WAYS_OUT', (), 'dict', 0),]),
    'capacity holds|HALF_OF_THE_FILE_LIMIT_REACHED': ('refused:CAPACITY_HOLD:legal:HALF_OF_THE_FILE_LIMIT_REACHED|[{"how": "the daily backup refuses this store with more than 32 files. Delete nothing. Leave the step open, call the coordinator", "reason": "HALF_OF_THE_FILE_LIMIT_REACHED", "store": "legal"}]', [
        ('capacity_report.WAYS_OUT', (), 'dict', 1),]),
    'capacity holds|NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP': ('refused:CAPACITY_HOLD:legal:NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP|[{"how": "do NOT enlarge the volume: it cannot be made smaller again, and every later export of this plan refuses a volume of another size (VOLUME_FACTS). Delete nothing. Leave the step open, call the coordinator", "reason": "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP", "store": "legal"}]', [
        ('capacity_report.WAYS_OUT', (), 'dict', 2),]),
    'capacity|ALL_FIVE_STORES_REQUIRED': ('refused:CAPACITY_ALL_FIVE_STORES_REQUIRED', [
        ('sitting_runner.CAPACITY_CODES', (), 'set', 0),]),
    'capacity|FRESH_MEASUREMENT_REQUIRED': ('refused:CAPACITY_FRESH_MEASUREMENT_REQUIRED', [
        ('sitting_runner.CAPACITY_CODES', (), 'set', 1),]),
    'capacity|MEASUREMENT_SCHEMA': ('refused:CAPACITY_MEASUREMENT_SCHEMA', [
        ('sitting_runner.CAPACITY_CODES', (), 'set', 2),]),
    'capacity|NONNEGATIVE_BYTE_COUNTS_REQUIRED': ('refused:CAPACITY_NONNEGATIVE_BYTE_COUNTS_REQUIRED', [
        ('sitting_runner.CAPACITY_CODES', (), 'set', 3),]),
    'capacity|STORE_MEASUREMENT_SCHEMA': ('refused:CAPACITY_STORE_MEASUREMENT_SCHEMA', [
        ('sitting_runner.CAPACITY_CODES', (), 'set', 4),]),
    'capacity|capacity|as it is': ('ok', [
        ('sitting_runner.PORTAL_UNKNOWN', (), 'dict', 0), ('sitting_runner.PORTAL_UNKNOWN', (), 'dict', 1),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 17), ('sitting_runner.CAPACITY_MEASURED', (), 'tuple', 0),
        ('sitting_runner.CAPACITY_MEASURED', (), 'tuple', 1), ('sitting_runner.CAPACITY_CLOSE', (), 'dict', 0),
        ('sitting_runner.CAPACITY_CLOSE', (0, 1), 'tuple', 2), ('sitting_runner.CAPACITY_CLOSE', (0, 1), 'tuple', 3),
        ('freeze_plan.KINDS', (), 'tuple', 1), ('freeze_plan.KIND_SERVICES', (), 'dict', 1), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 0),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 1), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 2),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 3), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 4),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 5), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 6),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 7), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 8),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 9), ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 10),
        ('freeze_plan.KIND_SERVICES', (1, 1), 'tuple', 11), ('freeze_plan.KIND_VOLUMES', (), 'dict', 1),
        ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 0), ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 1),
        ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 2), ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 3),
        ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 4), ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 5),
        ('freeze_plan.KIND_VOLUMES', (1, 1), 'tuple', 6), ('freeze_plan.CRON_FIELDS', (0,), 'tuple', 0),
        ('freeze_plan.CRON_FIELDS', (0,), 'tuple', 1), ('freeze_plan.CRON_FIELDS', (1,), 'tuple', 0), ('freeze_plan.CRON_FIELDS', (1,), 'tuple', 1),
        ('freeze_plan.CRON_FIELDS', (2,), 'tuple', 0), ('freeze_plan.CRON_FIELDS', (2,), 'tuple', 1), ('freeze_plan.CRON_FIELDS', (3,), 'tuple', 0),
        ('freeze_plan.CRON_FIELDS', (3,), 'tuple', 1), ('freeze_plan.CRON_FIELDS', (4,), 'tuple', 0), ('freeze_plan.CRON_FIELDS', (4,), 'tuple', 1),
        ('capacity_report.MEMBERS', (), 'set', 0), ('capacity_report.MEMBERS', (), 'set', 1), ('capacity_report.MEMBERS', (), 'set', 2),
        ('capacity_report.MEMBERS', (), 'set', 3), ('capacity_report.MEMBERS', (), 'set', 4),]),
    'capacity|capacity|end_state_export/captured_at two hours old': ('refused:BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:backup-trigger', [
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 6), ('freeze_plan.SERVICE_ID_KEYS', (0,), 'set', 2),]),
    'capacity|capacity|measured_at twenty minutes old, before the step began': ('refused:CAPACITY_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (17, 1, 2, 1), 'tuple', 0),]),
    'capacity|capacity|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 17),]),
    'capacity|capacity|what it says': ('["today\'s bytes, files and free space of all five stores are below the limits (measured after begin); growth is NOT measured in production: there is no client before opening; end state of sitting 1: e ... b980bc2276a62ada5eaa567907372d255c19fcd57de2f5e8642cb4cdd5368177', [
        ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 0), ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 1),
        ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 2), ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 3),
        ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 4), ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 5),
        ('sitting_runner.VOLUME_FIELDS', (), 'tuple', 6), ('sitting_runner.EVIDENCE_KINDS', (17, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (17, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (17, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (17, 1, 0, 1, 0), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (17, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (17, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (17, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (17, 1), 'row', 4), ('sitting_runner.STEP_CHANGES', (), 'dict', 7),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 8), ('sitting_runner.STEP_CHANGES', (), 'dict', 9),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 10), ('sitting_runner.STEP_CHANGES', (), 'dict', 11),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 12), ('sitting_runner.STEP_CHANGES', (), 'dict', 14),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 15), ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 5),
        ('freeze_plan.COMPLIANCE_STATE', (5, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (5, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (5, 1), 'tuple', 2),]),
    'changed last|compliance-commission': ('{"backup-trigger": "secret-commit", "client-portal": "secret-commit", "compliance": "compliance-commission", "coordinator": "secret-commit", "detection": "production-branch-repoint", "finance": "secret-commit", "ledger": "secret-commit", "legal": "secret-commit", "observer": "secret-commit", "orchestrator": "production-branch-repoint", "seo": "secret-commit", "stripe-gateway": "production-branch-repoint"}', [
        ('sitting_runner.STEP_CHANGES', (), 'dict', 3),]),
    'changed last|ledger-switch': ('{"backup-trigger": "secret-commit", "client-portal": "secret-commit", "compliance": "ledger-switch", "coordinator": "secret-commit", "detection": "production-branch-repoint", "finance": "secret-commit", "ledger": "ledger-switch", "legal": "secret-commit", "observer": "secret-commit", "orchestrator": "production-branch-repoint", "seo": "secret-commit", "stripe-gateway": "production-branch-repoint"}', [
        ('sitting_runner.STEP_CHANGES', (), 'dict', 4),]),
    'changed last|owner-limits': ('{"backup-trigger": "secret-commit", "client-portal": "secret-commit", "compliance": "routing", "coordinator": "secret-commit", "detection": "routing", "finance": "owner-limits", "ledger": "owner-limits", "legal": "owner-limits", "observer": "secret-commit", "orchestrator": "routing", "seo": "owner-limits", "stripe-gateway": "routing"}', [
        ('sitting_runner.STEP_CHANGES', (), 'dict', 6),]),
    'changed last|production-branch-repoint': ('{"detection": "production-branch-repoint", "ledger": "production-branch-repoint", "orchestrator": "production-branch-repoint", "stripe-gateway": "production-branch-repoint"}', [
        ('sitting_runner.STEP_CHANGES', (), 'dict', 0),]),
    'closed-configuration|converge|as it is': ('ok', [
        ('sitting_runner.EXPECTED_STEPS', (), 'tuple', 2), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 2),
        ('freeze_plan.SERVICE_KEYS', (), 'tuple', 0), ('freeze_plan.SERVICE_KEYS', (0,), 'set', 0),]),
    'closed-configuration|converge|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 2),]),
    'closed-configuration|converge|what it says': ('["converge: 1 differences, every one removed by a frozen closed-configuration operation (table above); against the state after them: 1 differences (finance:names-extra:\\"FINANCE_DATA_DIR\\":NOT_OUR_WOR ... e28fbba4babaa9f91a6f8d78a5ba19daf8b25d3afabb3da5bb4ce6aee0ad1864', [
        ('sitting_runner.CONVERGE_SETTINGS', (), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (2, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (2, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (2, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (2, 1, 0, 1, 0), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (2, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (2, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (2, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (2, 1), 'row', 4),]),
    'closed-configuration|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 0), ('sitting_runner.STAGED_EXTRA', (), 'dict', 0),
        ('sitting_runner.STAGED_EXTRA', (0, 1), 'set', 0), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 9),
        ('sitting_runner.ADMIN_ROLES', (), 'dict', 0), ('sitting_runner.ADMIN_ROLES', (), 'dict', 1), ('sitting_runner.ADMIN_ROLES', (), 'dict', 2),
        ('freeze_plan.ENV_KEYS', (), 'tuple', 1), ('freeze_plan.ENV_KEYS', (1,), 'set', 0), ('freeze_plan.SERVICE_KEYS', (), 'tuple', 1),
        ('freeze_plan.SERVICE_KEYS', (1,), 'set', 1),]),
    'closed-configuration|staged|captured_at two hours old': ('refused:STAGED_NOT_FRESH', [
        ('sitting_runner.STAGED_KEYS', (), 'set', 0), ('sitting_runner.STAGED_KEYS', (), 'set', 1), ('sitting_runner.STAGED_KEYS', (), 'set', 2),
        ('sitting_runner.STAGED_KEYS', (), 'set', 3), ('sitting_runner.CONVERGED_VALUES_KEYS', (), 'set', 0),
        ('sitting_runner.CONVERGED_VALUES_KEYS', (), 'set', 1), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 2, 1), 'tuple', 0),]),
    'closed-configuration|staged|converged_export/captured_at two hours old': ('refused:BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:backup-trigger', [
        ('sitting_runner.STAGED_EXTRA', (0, 1), 'set', 1),]),
    'closed-configuration|staged|converged_values/captured_at two hours old': ('refused:CONVERGED_VALUES_NOT_FRESH', [
        ('sitting_runner.STAGED_EXTRA', (0, 1), 'set', 2),]),
    'closed-configuration|staged|converged_values/roles|without backup-trigger': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.NEW', (), 'tuple', 0), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 0),]),
    'closed-configuration|staged|converged_values/roles|without compliance': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.NEW_VOLUMES', (), 'tuple', 0), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 2),
        ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 0), ('credential_plan.OWNERS', (), 'tuple', 2), ('credential_plan.OWNERS', (), 'tuple', 4),]),
    'closed-configuration|staged|converged_values/roles|without coordinator': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.NEW', (), 'tuple', 3), ('freeze_plan.NEW_VOLUMES', (), 'tuple', 1), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 3),
        ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 1),]),
    'closed-configuration|staged|converged_values/roles|without finance': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.OWNERS', (), 'tuple', 0), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 5), ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 2),
        ('credential_plan.OWNERS', (), 'tuple', 3),]),
    'closed-configuration|staged|converged_values/roles|without legal': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.OWNERS', (), 'tuple', 2), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 7), ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 4),
        ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 6), ('credential_plan.OWNERS', (), 'tuple', 1),]),
    'closed-configuration|staged|converged_values/roles|without observer': ('refused:CONVERGE_VALUES_SCHEMA', [
        ('freeze_plan.NEW', (), 'tuple', 4), ('freeze_plan.NEW_VOLUMES', (), 'tuple', 2), ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 8),
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 10), ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 5),]),
    'closed-configuration|staged|own_start_commands/captured_at two hours old': ('refused:STAGED_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 2, 1), 'tuple', 2),]),
    'closed-configuration|staged|step not named': ('refused:STAGED_SCHEMA', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 9),]),
    'closed-configuration|staged|what it says': ('["staged/committed services: backup-trigger,compliance,coordinator,finance,legal,observer,seo; the page of the newest deployment shows the plan\'s start command: backup-trigger, coordinator, observer;  ... 86f371e1fd799b20afdf864821d62129399107a80de27876a2b9c2fe0d0dcd97', [
        ('sitting_runner.EVIDENCE_KINDS', (9, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 1), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (9, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (9, 1), 'row', 4),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 1), ('sitting_runner.STEP_CHANGES', (1, 1), 'tuple', 0),
        ('sitting_runner.STEP_CHANGES', (1, 1), 'tuple', 1), ('sitting_runner.STEP_CHANGES', (1, 1), 'tuple', 2),
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 3),]),
    'commission guard|as it is': ('ok', [
        ('sitting_runner.GUARD_KINDS', (), 'dict', 1), ('sitting_runner.GUARD_KINDS', (1, 1), 'set', 0),
        ('sitting_runner.GUARD_KINDS', (1, 1), 'set', 1),]),
    'compare|env buckets differs': ('["environment:buckets"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 17), ('sitting_runner.FIELD_SPECS', (17,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (17,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (17,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (18,), 'tuple', 0),]),
    'compare|env isEphemeral differs': ('["environment:isEphemeral"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 20), ('sitting_runner.FIELD_SPECS', (20,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (20,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (20,), 'tuple', 3),]),
    'compare|env region differs': ('["environment:region"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 16),]),
    'compare|env sharedVariableNames differs': ('["environment:sharedVariableNames"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 18), ('sitting_runner.FIELD_SPECS', (18,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (18,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (18,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (19,), 'tuple', 0),]),
    'compare|env workspaceName differs': ('["environment:workspaceName"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 19), ('sitting_runner.FIELD_SPECS', (19,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (19,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (19,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (20,), 'tuple', 0),]),
    'compare|services build differs': ('["a:build"]', [
        ('sitting_runner.FIELD_SPECS', (1,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (1,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (1,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (2,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (2,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (2,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (2,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (3,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (3,), 'tuple', 2),]),
    'compare|services domains differs': ('["a:domains"]', [
        ('sitting_runner.FIELD_SPECS', (4,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (4,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (4,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (5,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (5,), 'tuple', 2),]),
    'compare|services latestDeployment differs': ('["a:latestDeployment"]', [
        ('sitting_runner.FIELD_SPECS', (8,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (8,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (8,), 'tuple', 3),]),
    'compare|services mounts differs': ('["a:mounts"]', [
        ('sitting_runner.FIELD_SPECS', (6,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (6,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (6,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (7,), 'tuple', 0),]),
    'compare|services state differs': ('["a:state"]', [
        ('sitting_runner.FIELD_SPECS', (7,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (7,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (7,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (8,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (15,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (15,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (15,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (16,), 'tuple', 0),]),
    'compare|services tcpProxies differs': ('["a:tcp"]', [
        ('sitting_runner.FIELD_SPECS', (5,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (5,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (6,), 'tuple', 0),]),
    'compare|services variableNames differs': ('["a:names-missing:A", "a:names-extra:ZZ"]', [
        ('sitting_runner.FIELD_SPECS', (3,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (3,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (4,), 'tuple', 0),]),
    'compare|volumes id differs': ('["volume:o:id"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 9), ('sitting_runner.FIELD_SPECS', (9,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (9,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (9,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (9,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (10,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (11,), 'tuple', 0), ('sitting_runner.FIELD_SPECS', (12,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (13,), 'tuple', 0), ('sitting_runner.FIELD_SPECS', (14,), 'tuple', 0),
        ('sitting_runner.FIELD_SPECS', (15,), 'tuple', 0),]),
    'compare|volumes mountPath differs': ('["volume:o:mountPath"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 11), ('sitting_runner.FIELD_SPECS', (11,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (11,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (11,), 'tuple', 3),]),
    'compare|volumes region differs': ('["volume:o:region"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 13), ('sitting_runner.FIELD_SPECS', (13,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (13,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (13,), 'tuple', 3),
        ('sitting_runner.FIELD_SPECS', (16,), 'tuple', 1), ('sitting_runner.FIELD_SPECS', (16,), 'tuple', 2),
        ('sitting_runner.FIELD_SPECS', (16,), 'tuple', 3), ('sitting_runner.FIELD_SPECS', (17,), 'tuple', 0),]),
    'compare|volumes serviceId differs': ('["volume:o:serviceId"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 10), ('sitting_runner.FIELD_SPECS', (10,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (10,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (10,), 'tuple', 3),]),
    'compare|volumes sizeMB differs': ('["volume:o:sizeMB"]', [
        ('sitting_runner.FIELD_SPECS', (), 'tuple', 12), ('sitting_runner.FIELD_SPECS', (12,), 'tuple', 1),
        ('sitting_runner.FIELD_SPECS', (12,), 'tuple', 2), ('sitting_runner.FIELD_SPECS', (12,), 'tuple', 3),]),
    'compliance shows|BUILDING None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (7, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (7, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (7, 1), 'tuple', 2),]),
    'compliance shows|BUILDING None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 7),]),
    'compliance shows|CRASHED None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (0, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (0, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (0, 1), 'tuple', 2),]),
    'compliance shows|DEPLOYING None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (8, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (8, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (8, 1), 'tuple', 2),]),
    'compliance shows|DEPLOYING None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 8),]),
    'compliance shows|FAILED None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (1, 1), 'tuple', 1), ('freeze_plan.COMPLIANCE_STATE', (1, 1), 'tuple', 2),]),
    'compliance shows|FAILED None secret-commit': ('"place"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 1), ('freeze_plan.COMPLIANCE_STATE', (1, 1), 'tuple', 0),]),
    'compliance shows|INITIALIZING None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (9, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (9, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (9, 1), 'tuple', 2),]),
    'compliance shows|INITIALIZING None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 9),]),
    'compliance shows|NEEDS_APPROVAL None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (4, 1), 'tuple', 1), ('freeze_plan.COMPLIANCE_STATE', (4, 1), 'tuple', 2),]),
    'compliance shows|NEEDS_APPROVAL None secret-commit': ('"place"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 4), ('freeze_plan.COMPLIANCE_STATE', (4, 1), 'tuple', 0),]),
    'compliance shows|QUEUED None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (10, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (10, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (10, 1), 'tuple', 2),]),
    'compliance shows|QUEUED None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 10),]),
    'compliance shows|REMOVED None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (2, 1), 'tuple', 1), ('freeze_plan.COMPLIANCE_STATE', (2, 1), 'tuple', 2),]),
    'compliance shows|REMOVED None secret-commit': ('"place"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 2), ('freeze_plan.COMPLIANCE_STATE', (2, 1), 'tuple', 0),]),
    'compliance shows|REMOVING None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (12, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (12, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (12, 1), 'tuple', 2),]),
    'compliance shows|REMOVING None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 12),]),
    'compliance shows|SKIPPED None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (3, 1), 'tuple', 1), ('freeze_plan.COMPLIANCE_STATE', (3, 1), 'tuple', 2),]),
    'compliance shows|SKIPPED None secret-commit': ('"place"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 3), ('freeze_plan.COMPLIANCE_STATE', (3, 1), 'tuple', 0),]),
    'compliance shows|SLEEPING None compliance-commission': ('"runs"', [
        ('freeze_plan.COMPLIANCE_STATE', (6, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (6, 1), 'tuple', 1),]),
    'compliance shows|SLEEPING None owner-activation:compliance': ('"known"', [
        ('freeze_plan.COMPLIANCE_STATE', (6, 1), 'tuple', 2),]),
    'compliance shows|SLEEPING None secret-commit': ('"runs"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 6),]),
    'compliance shows|WAITING None owner-activation:compliance': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (11, 1), 'tuple', 0), ('freeze_plan.COMPLIANCE_STATE', (11, 1), 'tuple', 1),
        ('freeze_plan.COMPLIANCE_STATE', (11, 1), 'tuple', 2),]),
    'compliance shows|WAITING None secret-commit': ('"wait"', [
        ('freeze_plan.COMPLIANCE_STATE', (), 'dict', 11),]),
    'compliance-commission|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: compliance (CRASHED, which is no proof that ... b404952cfe20b6a834b009fa19074b9d3e4fca01a0857346aeaa3273c504f678', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 5),]),
    'compliance-commission|commission_export|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 22), ('sitting_runner.EVIDENCE_KINDS', (22, 1), 'row', 0),]),
    'compliance-commission|commission_export|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 22),]),
    'compliance-commission|commission_export|what it says': ('["production against the state after secret-commit: equal in every compared field. compared: service.source (12), service.build (12), service.deploy (12), service.variableNames (12), service.domains ( ... d0803cbb64ff577ecc27e1d442293692dd8891ece0018c808132df249faf0160', [
        ('sitting_runner.EVIDENCE_KINDS', (22, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (22, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (22, 1, 0, 1, 0), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (22, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (22, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (22, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (22, 1), 'row', 4), ('sitting_runner.MUST_RUN_FIRST', (), 'dict', 8),
        ('sitting_runner.MUST_RUN_FIRST', (8, 1), 'tuple', 0), ('credential_plan.WITNESS', (), 'dict', 1),
        ('credential_plan.WITNESS', (1, 1), 'tuple', 0), ('credential_plan.WITNESS', (1, 1), 'tuple', 1),]),
    'compliance-commission|commission_guard|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 20), ('sitting_runner.EVIDENCE_KINDS', (20, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (20, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (20, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (20, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (20, 1), 'row', 4),]),
    'compliance-commission|commission_guard|captured_at two hours old': ('refused:GUARD_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (20, 1, 2, 1), 'tuple', 0),]),
    'compliance-commission|commission_guard|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 20),]),
    'compliance-commission|commission_guard||without staged_on_compliance': ('refused:GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN', [
        ('sitting_runner.COMMISSION_GUARD_EXTRA', (), 'set', 0),]),
    'compliance-commission|commission_guard||without unrelated_staged_changes': ('refused:GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN', [
        ('sitting_runner.COMMISSION_GUARD_EXTRA', (), 'set', 1),]),
    'compliance-commission|commission|after_the_one_shot/captured_at from the future': ('refused:COMMISSION_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (14, 1, 2, 1), 'tuple', 1),]),
    'compliance-commission|commission|as it is': ('ok', [
        ('sitting_runner.PASS_KEYS', (), 'set', 0), ('sitting_runner.PASS_KEYS', (), 'set', 1), ('sitting_runner.PASS_KEYS', (), 'set', 2),
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 2), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 14),
        ('sitting_runner.EVIDENCE_KINDS', (14, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (14, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (14, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (14, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (14, 1), 'row', 4), ('sitting_runner.AFTER_THE_ONE_SHOT', (), 'set', 0),
        ('sitting_runner.AFTER_THE_ONE_SHOT', (), 'set', 1), ('sitting_runner.AFTER_THE_ONE_SHOT', (), 'set', 2),
        ('sitting_runner.AFTER_THE_ONE_SHOT', (), 'set', 3), ('sitting_runner.AFTER_THE_ONE_SHOT', (), 'set', 4),]),
    'compliance-commission|commission|start_command_captured_at two hours old': ('refused:COMMISSION_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (14, 1, 2, 1), 'tuple', 0),]),
    'compliance-commission|commission|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 14),]),
    'compliance-commission|commission|what it says': ('["compliance commissioned closed; seed not approved; restart proof consistent; start command back to none; the start command back to none is deployed: Compliance ends at config.load again; log digest  ... c0b75d5f235248d60dd85230df39fe62fde9aed107322da4ee872efecb3e485c', [
        ('sitting_runner.EVIDENCE_KINDS', (14, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (14, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (14, 1, 0, 1, 0), 'tuple', 1),]),
    'compliance-commission|commission||without listener_started': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 0),]),
    'compliance-commission|commission||without log_sha256': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 1),]),
    'compliance-commission|commission||without passes': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 2),]),
    'compliance-commission|commission||without scheduler_started': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 3),]),
    'compliance-commission|commission||without seed_approved': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 4),]),
    'compliance-commission|commission||without seed_sha256': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 5),]),
    'compliance-commission|commission||without state': ('refused:COMMISSION_SCHEMA', [
        ('sitting_runner.COMMISSION_KEYS', (), 'set', 6),]),
    'control-activation|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: coordinator (SUCCESS), observer (SUCCESS);  ... 438bc741ac55f91d405c11db2cfe78d19c4a4b438bb88432af69add6a234b86e', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 14), ('sitting_runner.CANNOT_RUN', (4, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (4, 1), 'tuple', 1), ('sitting_runner.CANNOT_RUN', (5, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (5, 1), 'tuple', 1),]),
    'control-activation|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 9), ('sitting_runner.OWNER_OPEN_WORDS', (), 'tuple', 0),
        ('sitting_runner.COORDINATOR_OPEN_WORDS', (), 'tuple', 0), ('sitting_runner.OBSERVER_LAST_WORDS', (), 'tuple', 0),
        ('sitting_runner.STAGED_EXTRA', (), 'dict', 1), ('sitting_runner.STAGED_EXTRA', (1, 1), 'set', 0),
        ('sitting_runner.STAGED_EXTRA', (1, 1), 'set', 1), ('sitting_runner.STAGED_EXTRA', (1, 1), 'set', 2),
        ('sitting_runner.STAGED_EXTRA', (1, 1), 'set', 3),]),
    'control-activation|staged|seo_capabilities_by_env|without #0': ('refused:SEO_KILL_SWITCH_NOT_ENGAGED', [
        ('sitting_runner.SEO_KILLED', (), 'set', 1),]),
    'control-activation|staged|seo_capabilities_by_env|without #1': ('refused:SEO_KILL_SWITCH_NOT_ENGAGED', [
        ('sitting_runner.SEO_KILLED', (), 'set', 2),]),
    'control-activation|staged|seo_capabilities_by_env|without #2': ('refused:SEO_KILL_SWITCH_NOT_ENGAGED', [
        ('sitting_runner.SEO_KILLED', (), 'set', 3),]),
    'control-activation|staged|seo_capabilities_by_env|without #3': ('refused:SEO_KILL_SWITCH_NOT_ENGAGED', [
        ('sitting_runner.SEO_KILLED', (), 'set', 0),]),
    'control-activation|staged|what it says': ('["staged/committed services: coordinator,observer; the logs say: coordinator and all five owners OPEN, observer armed for the recorded first due, test alert ACCEPTED for both addresses; a request thro ... c4bfa949513752cdec1837ddced36dfe69ee54db1d30cfa22bc5f2cabae6450d', [
        ('sitting_runner.LOG_BEGINS', (), 'dict', 1), ('sitting_runner.LOG_BEGINS', (), 'dict', 2), ('sitting_runner.LOG_FIELDS', (), 'dict', 1),
        ('sitting_runner.LOG_FIELDS', (1, 1), 'tuple', 0), ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 0),
        ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 1), ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 2),
        ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 3), ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 4),
        ('sitting_runner.LOG_FIELDS', (1, 1, 0), 'set', 5), ('sitting_runner.LOG_FIELDS', (), 'dict', 2),
        ('sitting_runner.LOG_FIELDS', (2, 1), 'tuple', 0), ('sitting_runner.LOG_FIELDS', (2, 1, 0), 'set', 0),
        ('sitting_runner.LOG_FIELDS', (2, 1, 0), 'set', 1), ('sitting_runner.LOG_FIELDS', (2, 1, 0), 'set', 2),
        ('sitting_runner.LOG_FIELDS', (2, 1), 'tuple', 2), ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 0),
        ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 1), ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 2),
        ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 3), ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 4),
        ('sitting_runner.LOG_FIELDS', (2, 1, 2), 'set', 5), ('sitting_runner.HEALTH_STEPS', (), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1), 'tuple', 2),
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 2), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (9, 1, 0, 1, 2), 'tuple', 1),]),
    'crash-notification|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: backup-trigger (CRASHED, as this step wants ... 0d0dd27755914635149fcaf03e7856435b36885260ea23c6371e0201d3c0d4e8', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 15),]),
    'crash-notification|crash|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 15), ('sitting_runner.CRASH_KEYS', (), 'set', 0), ('sitting_runner.CRASH_KEYS', (), 'set', 3),
        ('sitting_runner.CRASH_KEYS', (), 'set', 4), ('sitting_runner.CRASH_KEYS', (), 'set', 5),]),
    'crash-notification|crash|captured_at from the future': ('refused:CRASH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (15, 1, 2, 1), 'tuple', 0),]),
    'crash-notification|crash|crashed_at two hours old': ('refused:DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger', [
        ('sitting_runner.CRASH_KEYS', (), 'set', 1),]),
    'crash-notification|crash|deployment_created_at two hours old': ('refused:DEPLOYMENT_NOT_AFTER_BEGIN:backup-trigger', [
        ('sitting_runner.CRASH_KEYS', (), 'set', 2), ('sitting_runner.CRASH_KEYS', (), 'set', 6),]),
    'crash-notification|crash|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 15),]),
    'crash-notification|crash|what it says': ('["synthetic crash of backup-trigger (D09) and its email reported; OOM and child-failure delivery remain unproven; source: the operator\'s statement that the deployment crashed and that the matching email arrived; the runner checks the target, the new deployment id and the times only", {"crash_deployment_id": "<id>", "ids": {"deployment": {"backup-trigger": ["<id>", "<t>"]}}}]', [
        ('sitting_runner.EVIDENCE_KINDS', (15, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (15, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (15, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (15, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (15, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (15, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (15, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (15, 1), 'row', 4),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 13), ('sitting_runner.STEP_CHANGES', (13, 1), 'tuple', 0),
        ('sitting_runner.STEP_CHANGES', (13, 1), 'tuple', 1), ('sitting_runner.STEP_CHANGES', (13, 1), 'tuple', 2),]),
    'credential asks|role coordinator.BACKUP_B2_APPLICATION_KEY nowhere': ('[[["compliance", "COMPLIANCE_CALLER_TOKENS"], ["finance", "FIN_CALLER_TOKENS"], ["ledger", "LEDGER_CALLERS"], ["legal", "LEGAL_CALLER_TOKENS"], ["seo", "SEO_CALLER_TOKENS"], ["backup-trigger", "BACKUP_COORD_TOKEN"], ["client-portal", "PORTAL_EVIDENCE_KEY"], ["client-portal", "PORTAL_LEGAL_CALLER_TOKEN"], ["client-portal", "PORTAL_LEGAL_SERVICE_TOKEN"], ["client-portal", "PORTAL_LINK_TAG_KEY"], ["compliance", "BACKUP_B2_KEY_ID"], ["compliance", "BACKUP_COORD_TOKEN"], ["compliance", "BACKUP_RESTIC_PASSWORD"], ["compliance", "COMPLIANCE_ANDRE_APPROVAL_TOKEN"], ["compliance", "COMPLIANCE_LEGAL_CALLER_TOKEN"], ["compliance", "COMPLIANCE_LEGAL_TOKEN"], ["compliance", "COMPLIANCE_ONBOARDING_CALLER_TOKEN"], ["compliance", "COMPLIANCE_SERVICE_TOKEN"], ["compliance", "LEDGER_SERVICE_TOKEN"], ["coordinator", "BACKUP_B2_KEY_ID"], ["coordinator", "BACKUP_COORD_TOKEN"], ["coordinator", "BACKUP_RESTIC_PASSWORD"], ["detection", "DETECTION_LEDGER_TOKEN"], ["detection", "ZBM_SERVICE_TOKEN"], ["finance", "BACKUP_B2_KEY_ID"], ["finance", "BACKUP_COORD_TOKEN"], ["finance", "BACKUP_RESTIC_PASSWORD"], ["finance", "FIN_COMPLIANCE_CALLER_TOKEN"], ["finance", "FIN_COMPLIANCE_TOKEN"], ["finance", "FIN_LEGAL_CALLER_TOKEN"], ["finance", "FIN_LEGAL_TOKEN"], ["finance", "FIN_ONBOARDING_CALLER_TOKEN"], ["finance", "FIN_SERVICE_TOKEN"], ["finance", "LEDGER_SERVICE_TOKEN"], ["ledger", "BACKUP_B2_KEY_ID"], ["ledger", "BACKUP_COORD_TOKEN"], ["ledger", "BACKUP_RESTIC_PASSWORD"], ["legal", "BACKUP_B2_KEY_ID"], ["legal", "BACKUP_COORD_TOKEN"], ["legal", "BACKUP_RESTIC_PASSWORD"], ["legal", "LEDGER_SERVICE_TOKEN"], ["legal", "LEGAL_COMPLIANCE_CALLER_TOKEN"], ["legal", "LEGAL_COMPLIANCE_TOKEN"], ["legal", "LEGAL_LINK_TAG_KEY"], ["legal", "LEGAL_ONBOARDING_CALLER_TOKEN"], ["legal", "LEGAL_SERVICE_TOKEN"], ["observer", "BACKUP_COORD_TOKEN"], ["observer", "BACKUP_RESEND_API_KEY"], ["orchestrator", "DETECTION_SERVICE_TOKEN"], ["orchestrator", "LEDGER_SERVICE_TOKEN"], ["seo", "BACKUP_B2_KEY_ID"], ["seo", "BACKUP_COORD_TOKEN"], ["seo", "BACKUP_RESTIC_PASSWORD"], ["seo", "LEDGER_SERVICE_TOKEN"], ["seo", "SEO_COMPLIANCE_CALLER_TOKEN"], ["seo", "SEO_COMPLIANCE_TOKEN"], ["seo", "SEO_FINANCE_CALLER_TOKEN"], ["seo", "SEO_FINANCE_TOKEN"], ["stripe-gateway", "STRIPE_GATEWAY_CALLER_TOKEN"], ["stripe-gateway", "STRIPE_GATEWAY_FINANCE_TOKEN"]], [["coordinator", "BACKUP_B2_APPLICATION_KEY"]]]', [
        ('credential_plan.OPERATOR_ENTERED', (1,), 'tuple', 0), ('credential_plan.OPERATOR_ENTERED', (2,), 'tuple', 0),]),
    'credential entry|compliance.LEDGER_SERVICE_TOKEN': ('ok', [
        ('credential_plan.REQUIRED', (22,), 'tuple', 0), ('credential_plan.REQUIRED', (22,), 'tuple', 1),]),
    'credential entry|detection.DETECTION_LEDGER_TOKEN': ('ok', [
        ('credential_plan.REQUIRED', (31,), 'tuple', 1),]),
    'credential names|backup-trigger.BACKUP_B2_APPLICATION_KEY present': ('["forbidden:backup-trigger.BACKUP_B2_APPLICATION_KEY", "trigger-extra:BACKUP_B2_APPLICATION_KEY"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 0), ('credential_plan.FORBIDDEN', (0,), 'tuple', 0), ('credential_plan.FORBIDDEN', (0,), 'tuple', 1),
        ('credential_plan.ROLES', (7,), 'tuple', 1),]),
    'credential names|backup-trigger.BACKUP_B2_KEY_ID present': ('["forbidden:backup-trigger.BACKUP_B2_KEY_ID", "trigger-extra:BACKUP_B2_KEY_ID"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 1), ('credential_plan.FORBIDDEN', (1,), 'tuple', 0), ('credential_plan.FORBIDDEN', (1,), 'tuple', 1),
        ('credential_plan.ROLES', (8,), 'tuple', 1),]),
    'credential names|backup-trigger.BACKUP_RECOVERY_STRIPE_KEY present': ('["forbidden:backup-trigger.BACKUP_RECOVERY_STRIPE_KEY", "trigger-extra:BACKUP_RECOVERY_STRIPE_KEY"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 2), ('credential_plan.FORBIDDEN', (2,), 'tuple', 0), ('credential_plan.FORBIDDEN', (2,), 'tuple', 1),]),
    'credential names|backup-trigger.BACKUP_RESEND_API_KEY present': ('["forbidden:backup-trigger.BACKUP_RESEND_API_KEY", "trigger-extra:BACKUP_RESEND_API_KEY"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 3), ('credential_plan.FORBIDDEN', (3,), 'tuple', 0), ('credential_plan.FORBIDDEN', (3,), 'tuple', 1),
        ('credential_plan.ROLES', (23,), 'tuple', 1),]),
    'credential names|backup-trigger.BACKUP_RESTIC_PASSWORD present': ('["forbidden:backup-trigger.BACKUP_RESTIC_PASSWORD", "trigger-extra:BACKUP_RESTIC_PASSWORD"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 4), ('credential_plan.FORBIDDEN', (4,), 'tuple', 0), ('credential_plan.FORBIDDEN', (4,), 'tuple', 1),
        ('credential_plan.ROLES', (10,), 'tuple', 1), ('credential_plan.ROLES', (11,), 'tuple', 0),]),
    'credential names|backup-trigger.FIN_RAIL_GATEWAY_CALLER_TOKEN present': ('["forbidden:backup-trigger.FIN_RAIL_GATEWAY_CALLER_TOKEN", "trigger-extra:FIN_RAIL_GATEWAY_CALLER_TOKEN"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 5), ('credential_plan.FORBIDDEN', (5,), 'tuple', 0), ('credential_plan.FORBIDDEN', (5,), 'tuple', 1),]),
    'credential names|backup-trigger.FIN_SERVICE_TOKEN present': ('["forbidden:backup-trigger.FIN_SERVICE_TOKEN", "trigger-extra:FIN_SERVICE_TOKEN"]', [
        ('credential_plan.FORBIDDEN', (), 'set', 6), ('credential_plan.FORBIDDEN', (6,), 'tuple', 0), ('credential_plan.FORBIDDEN', (6,), 'tuple', 1),
        ('credential_plan.ROLES', (16,), 'tuple', 1), ('credential_plan.ROLES', (17,), 'tuple', 0),]),
    'credential names|compliance.LEDGER_SERVICE_TOKEN absent': ('[]', [
        ('credential_plan.GENERATED', (6,), 'tuple', 1),]),
    'credential names|detection.DETECTION_LEDGER_TOKEN absent': ('[]', [
        ('credential_plan.PRESERVE_ONLY', (), 'set', 0), ('credential_plan.PRESERVE_ONLY', (0,), 'tuple', 0),
        ('credential_plan.PRESERVE_ONLY', (0,), 'tuple', 1),]),
    'credential names|observer.BACKUP_B2_APPLICATION_KEY present': ('["forbidden:observer.BACKUP_B2_APPLICATION_KEY"]', [
        ('credential_plan.ROLES', (23,), 'tuple', 0),]),
    'credential names|observer.BACKUP_RESEND_API_KEY absent': ('[]', [
        ('credential_plan.OPERATOR_ENTERED', (), 'set', 3), ('credential_plan.OPERATOR_ENTERED', (3,), 'tuple', 0),
        ('credential_plan.OPERATOR_ENTERED', (3,), 'tuple', 1),]),
    'credential names|role coordinator.BACKUP_B2_APPLICATION_KEY nowhere': ('[]', [
        ('credential_plan.OPERATOR_ENTERED', (), 'set', 0), ('credential_plan.OPERATOR_ENTERED', (0,), 'tuple', 0),
        ('credential_plan.OPERATOR_ENTERED', (0,), 'tuple', 1),]),
    'credential names|role coordinator.BACKUP_B2_KEY_ID nowhere': ('[]', [
        ('credential_plan.OPERATOR_ENTERED', (), 'set', 1), ('credential_plan.OPERATOR_ENTERED', (1,), 'tuple', 1),]),
    'credential names|role coordinator.BACKUP_RESTIC_PASSWORD nowhere': ('[]', [
        ('credential_plan.OPERATOR_ENTERED', (), 'set', 2), ('credential_plan.OPERATOR_ENTERED', (2,), 'tuple', 1),]),
    'credential names|seo.LEDGER_SERVICE_TOKEN absent': ('["missing:seo.LEDGER_SERVICE_TOKEN"]', [
        ('credential_plan.ROLES', (), 'set', 25),]),
    'credentials|backup-trigger.BACKUP_COORD_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["backup-trigger.BACKUP_COORD_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (), 'dict', 8), ('credential_plan.DIRECT', (8, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (8, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (8, 1, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (8, 1, 1), 'tuple', 1), ('credential_plan.DIRECT', (8, 1, 2), 'tuple', 1),
        ('credential_plan.DIRECT', (8, 1, 3), 'tuple', 1), ('credential_plan.DIRECT', (8, 1, 4), 'tuple', 1),
        ('credential_plan.DIRECT', (8, 1, 5), 'tuple', 1), ('credential_plan.DIRECT', (8, 1), 'tuple', 6),
        ('credential_plan.DIRECT', (8, 1, 6), 'tuple', 0), ('credential_plan.DIRECT', (8, 1, 6), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 9),
        ('credential_plan.ROLES', (9,), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 11), ('credential_plan.ROLES', (), 'set', 13),
        ('credential_plan.REQUIRED', (0,), 'tuple', 0), ('credential_plan.REQUIRED', (1,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 2),
        ('credential_plan.REQUIRED', (2,), 'tuple', 0), ('credential_plan.REQUIRED', (2,), 'tuple', 1),
        ('credential_plan.REQUIRED', (3,), 'tuple', 0), ('credential_plan.REQUIRED', (4,), 'tuple', 0),
        ('credential_plan.REQUIRED', (5,), 'tuple', 0), ('credential_plan.REQUIRED', (6,), 'tuple', 0),
        ('credential_plan.REQUIRED', (7,), 'tuple', 0), ('credential_plan.REQUIRED', (12,), 'tuple', 0),
        ('credential_plan.REQUIRED', (13,), 'tuple', 0), ('credential_plan.REQUIRED', (14,), 'tuple', 0),
        ('credential_plan.REQUIRED', (14,), 'tuple', 1), ('credential_plan.REQUIRED', (15,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 16),
        ('credential_plan.REQUIRED', (16,), 'tuple', 0), ('credential_plan.REQUIRED', (17,), 'tuple', 0),
        ('credential_plan.REQUIRED', (18,), 'tuple', 0), ('credential_plan.REQUIRED', (19,), 'tuple', 0),
        ('credential_plan.REQUIRED', (20,), 'tuple', 0), ('credential_plan.REQUIRED', (21,), 'tuple', 0),
        ('credential_plan.REQUIRED', (23,), 'tuple', 0), ('credential_plan.REQUIRED', (24,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 25),
        ('credential_plan.REQUIRED', (25,), 'tuple', 0), ('credential_plan.REQUIRED', (25,), 'tuple', 1),
        ('credential_plan.REQUIRED', (26,), 'tuple', 0), ('credential_plan.REQUIRED', (27,), 'tuple', 0),
        ('credential_plan.REQUIRED', (28,), 'tuple', 0), ('credential_plan.REQUIRED', (29,), 'tuple', 0),
        ('credential_plan.REQUIRED', (29,), 'tuple', 1), ('credential_plan.REQUIRED', (30,), 'tuple', 0),
        ('credential_plan.REQUIRED', (32,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 33), ('credential_plan.REQUIRED', (33,), 'tuple', 0),
        ('credential_plan.REQUIRED', (34,), 'tuple', 0), ('credential_plan.REQUIRED', (35,), 'tuple', 0),
        ('credential_plan.REQUIRED', (35,), 'tuple', 1), ('credential_plan.REQUIRED', (36,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 37),
        ('credential_plan.REQUIRED', (37,), 'tuple', 0), ('credential_plan.REQUIRED', (38,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 39),
        ('credential_plan.REQUIRED', (39,), 'tuple', 0), ('credential_plan.REQUIRED', (40,), 'tuple', 0),
        ('credential_plan.REQUIRED', (41,), 'tuple', 0), ('credential_plan.REQUIRED', (42,), 'tuple', 0),
        ('credential_plan.REQUIRED', (43,), 'tuple', 0), ('credential_plan.REQUIRED', (44,), 'tuple', 0),
        ('credential_plan.REQUIRED', (44,), 'tuple', 1), ('credential_plan.REQUIRED', (45,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 46),
        ('credential_plan.REQUIRED', (47,), 'tuple', 1), ('credential_plan.REQUIRED', (48,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 49),
        ('credential_plan.REQUIRED', (50,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 51), ('credential_plan.REQUIRED', (51,), 'tuple', 0),
        ('credential_plan.REQUIRED', (52,), 'tuple', 0), ('credential_plan.REQUIRED', (52,), 'tuple', 1),
        ('credential_plan.REQUIRED', (53,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 54), ('credential_plan.REQUIRED', (54,), 'tuple', 0),
        ('credential_plan.REQUIRED', (54,), 'tuple', 1), ('credential_plan.REQUIRED', (55,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 56),
        ('credential_plan.REQUIRED', (56,), 'tuple', 0), ('credential_plan.REQUIRED', (57,), 'tuple', 0),
        ('credential_plan.REQUIRED', (58,), 'tuple', 0), ('credential_plan.REQUIRED', (59,), 'tuple', 0),
        ('credential_plan.REQUIRED', (60,), 'tuple', 0), ('credential_plan.REQUIRED', (61,), 'tuple', 0),
        ('credential_plan.REQUIRED', (62,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 63), ('credential_plan.REQUIRED', (63,), 'tuple', 0),
        ('credential_plan.REQUIRED', (63,), 'tuple', 1), ('credential_plan.REQUIRED', (64,), 'tuple', 0),
        ('credential_plan.REQUIRED', (65,), 'tuple', 0), ('credential_plan.REQUIRED', (66,), 'tuple', 0),
        ('credential_plan.REQUIRED', (68,), 'tuple', 1), ('credential_plan.REQUIRED', (69,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 71),
        ('credential_plan.REQUIRED', (71,), 'tuple', 1), ('credential_plan.REQUIRED', (72,), 'tuple', 0),
        ('credential_plan.REQUIRED', (73,), 'tuple', 1), ('credential_plan.REQUIRED', (74,), 'tuple', 0),]),
    'credentials|client-portal.PORTAL_EVIDENCE_KEY absent': ('{"generation_needed": ["client-portal.PORTAL_EVIDENCE_KEY"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (), 'set', 0), ('credential_plan.GENERATED', (0,), 'tuple', 0), ('credential_plan.GENERATED', (0,), 'tuple', 1),
        ('credential_plan.DIRECT', (0, 1, 2), 'tuple', 0), ('credential_plan.DIRECT', (1, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (3, 1, 0), 'tuple', 0), ('credential_plan.CALLERS', (2, 1), 'dict', 3), ('credential_plan.ROLES', (), 'set', 0),
        ('credential_plan.ROLES', (0,), 'tuple', 0), ('credential_plan.ROLES', (0,), 'tuple', 1), ('credential_plan.ROLES', (1,), 'tuple', 0),
        ('credential_plan.REQUIRED', (), 'set', 8), ('credential_plan.REQUIRED', (8,), 'tuple', 0), ('credential_plan.REQUIRED', (8,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 9), ('credential_plan.REQUIRED', (9,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 10),
        ('credential_plan.REQUIRED', (10,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 11), ('credential_plan.REQUIRED', (11,), 'tuple', 0),
        ('credential_plan.URLS', (), 'dict', 0), ('credential_plan.URLS', (), 'dict', 4),]),
    'credentials|client-portal.PORTAL_EVIDENCE_KEY another value': ('{"generation_needed": [], "proposed_names": [], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (2, 1, 3, 1), 'tuple', 0), ('credential_plan.ROLES', (), 'set', 1),]),
    'credentials|client-portal.PORTAL_LEGAL_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["client-portal.PORTAL_LEGAL_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (2, 1, 3, 1), 'tuple', 1), ('credential_plan.ROLES', (1,), 'tuple', 1),
        ('credential_plan.ROLES', (2,), 'tuple', 0), ('credential_plan.ROLES', (), 'set', 3), ('credential_plan.REQUIRED', (9,), 'tuple', 1),]),
    'credentials|client-portal.PORTAL_LEGAL_SERVICE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["client-portal.PORTAL_LEGAL_SERVICE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (0, 1), 'tuple', 2), ('credential_plan.DIRECT', (0, 1, 2), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 22),
        ('credential_plan.ROLES', (22,), 'tuple', 1), ('credential_plan.REQUIRED', (10,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 12),
        ('credential_plan.REQUIRED', (60,), 'tuple', 1),]),
    'credentials|client-portal.PORTAL_LINK_TAG_KEY absent': ('{"generation_needed": [], "proposed_names": ["client-portal.PORTAL_LINK_TAG_KEY"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (3, 1), 'tuple', 0), ('credential_plan.DIRECT', (3, 1, 0), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 20),
        ('credential_plan.REQUIRED', (11,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 13),]),
    'credentials|complete': ('{"generation_needed": [], "proposed_names": [], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (), 'set', 4),]),
    'credentials|compliance.BACKUP_B2_APPLICATION_KEY absent': ('{"generation_needed": [], "proposed_names": ["compliance.BACKUP_B2_APPLICATION_KEY"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (), 'dict', 7), ('credential_plan.DIRECT', (7, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (7, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (7, 1, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (7, 1, 1), 'tuple', 1), ('credential_plan.DIRECT', (7, 1), 'tuple', 2),
        ('credential_plan.DIRECT', (7, 1, 2), 'tuple', 0), ('credential_plan.DIRECT', (7, 1, 2), 'tuple', 1),
        ('credential_plan.DIRECT', (7, 1, 3), 'tuple', 0), ('credential_plan.DIRECT', (7, 1, 3), 'tuple', 1),
        ('credential_plan.DIRECT', (7, 1, 4), 'tuple', 0), ('credential_plan.DIRECT', (7, 1, 4), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 7),
        ('credential_plan.REQUIRED', (0,), 'tuple', 1), ('credential_plan.REQUIRED', (12,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 14),
        ('credential_plan.REQUIRED', (), 'set', 23), ('credential_plan.REQUIRED', (23,), 'tuple', 1), ('credential_plan.REQUIRED', (33,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 35), ('credential_plan.REQUIRED', (45,), 'tuple', 1), ('credential_plan.REQUIRED', (46,), 'tuple', 0),
        ('credential_plan.REQUIRED', (), 'set', 47), ('credential_plan.REQUIRED', (50,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 52),
        ('credential_plan.REQUIRED', (61,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 69), ('credential_plan.REQUIRED', (69,), 'tuple', 1),
        ('credential_plan.REQUIRED', (70,), 'tuple', 0),]),
    'credentials|compliance.BACKUP_B2_KEY_ID absent': ('{"generation_needed": [], "proposed_names": ["compliance.BACKUP_B2_KEY_ID"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (), 'dict', 6), ('credential_plan.DIRECT', (6, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (6, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (6, 1, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (6, 1, 1), 'tuple', 1), ('credential_plan.DIRECT', (6, 1), 'tuple', 2),
        ('credential_plan.DIRECT', (6, 1, 2), 'tuple', 0), ('credential_plan.DIRECT', (6, 1, 2), 'tuple', 1),
        ('credential_plan.DIRECT', (6, 1, 3), 'tuple', 0), ('credential_plan.DIRECT', (6, 1, 3), 'tuple', 1),
        ('credential_plan.DIRECT', (6, 1, 4), 'tuple', 0), ('credential_plan.DIRECT', (6, 1, 4), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 8),
        ('credential_plan.REQUIRED', (1,), 'tuple', 1), ('credential_plan.REQUIRED', (3,), 'tuple', 1),
        ('credential_plan.REQUIRED', (13,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 15), ('credential_plan.REQUIRED', (), 'set', 24),
        ('credential_plan.REQUIRED', (24,), 'tuple', 1), ('credential_plan.REQUIRED', (26,), 'tuple', 1),
        ('credential_plan.REQUIRED', (34,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 36), ('credential_plan.REQUIRED', (46,), 'tuple', 1),
        ('credential_plan.REQUIRED', (47,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 48), ('credential_plan.REQUIRED', (51,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 53), ('credential_plan.REQUIRED', (62,), 'tuple', 1), ('credential_plan.REQUIRED', (64,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 70), ('credential_plan.REQUIRED', (70,), 'tuple', 1), ('credential_plan.REQUIRED', (71,), 'tuple', 0),]),
    'credentials|compliance.BACKUP_RESTIC_PASSWORD absent': ('{"generation_needed": [], "proposed_names": ["compliance.BACKUP_RESTIC_PASSWORD"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (), 'dict', 5), ('credential_plan.DIRECT', (5, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (5, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (5, 1, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (5, 1, 1), 'tuple', 1), ('credential_plan.DIRECT', (5, 1), 'tuple', 2),
        ('credential_plan.DIRECT', (5, 1, 2), 'tuple', 1), ('credential_plan.DIRECT', (5, 1, 3), 'tuple', 0),
        ('credential_plan.DIRECT', (5, 1, 3), 'tuple', 1), ('credential_plan.DIRECT', (5, 1, 4), 'tuple', 1),
        ('credential_plan.ROLES', (), 'set', 10), ('credential_plan.REQUIRED', (5,), 'tuple', 1), ('credential_plan.REQUIRED', (15,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 17), ('credential_plan.REQUIRED', (), 'set', 28), ('credential_plan.REQUIRED', (28,), 'tuple', 1),
        ('credential_plan.REQUIRED', (36,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 38), ('credential_plan.REQUIRED', (48,), 'tuple', 1),
        ('credential_plan.REQUIRED', (49,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 50), ('credential_plan.REQUIRED', (53,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 55), ('credential_plan.REQUIRED', (), 'set', 57), ('credential_plan.REQUIRED', (66,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 72), ('credential_plan.REQUIRED', (72,), 'tuple', 1), ('credential_plan.REQUIRED', (73,), 'tuple', 0),]),
    'credentials|compliance.COMPLIANCE_ANDRE_APPROVAL_TOKEN absent': ('{"generation_needed": ["compliance.COMPLIANCE_ANDRE_APPROVAL_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (2,), 'tuple', 1), ('credential_plan.ROLES', (), 'set', 2), ('credential_plan.ROLES', (2,), 'tuple', 1),
        ('credential_plan.ROLES', (3,), 'tuple', 0), ('credential_plan.REQUIRED', (16,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 18),]),
    'credentials|compliance.COMPLIANCE_CALLER_TOKENS absent': ('{"generation_needed": [], "proposed_names": ["compliance.COMPLIANCE_CALLER_TOKENS"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.REQUIRED', (17,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 19),]),
    'credentials|compliance.COMPLIANCE_LEGAL_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["compliance.COMPLIANCE_LEGAL_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (2, 1, 2, 1), 'tuple', 1), ('credential_plan.ROLES', (3,), 'tuple', 1),
        ('credential_plan.ROLES', (4,), 'tuple', 0), ('credential_plan.REQUIRED', (18,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 20),]),
    'credentials|compliance.COMPLIANCE_LEGAL_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["compliance.COMPLIANCE_LEGAL_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (0, 1, 1), 'tuple', 1), ('credential_plan.REQUIRED', (19,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 21),]),
    'credentials|compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (1, 1, 0, 1), 'tuple', 1), ('credential_plan.CALLERS', (1, 1, 1, 1), 'tuple', 0),
        ('credential_plan.CALLERS', (1, 1), 'dict', 2), ('credential_plan.ROLES', (4,), 'tuple', 1), ('credential_plan.ROLES', (5,), 'tuple', 0),
        ('credential_plan.ROLES', (), 'set', 6), ('credential_plan.REQUIRED', (20,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 22),]),
    'credentials|compliance.COMPLIANCE_SERVICE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["compliance.COMPLIANCE_SERVICE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (), 'set', 5), ('credential_plan.ROLES', (5,), 'tuple', 1), ('credential_plan.ROLES', (6,), 'tuple', 0),
        ('credential_plan.REQUIRED', (21,), 'tuple', 1),]),
    'credentials|compliance.LEDGER_SERVICE_TOKEN absent': ('refused:credential preflight refused', [
        ('credential_plan.ROLES', (6,), 'tuple', 1), ('credential_plan.ROLES', (17,), 'tuple', 1), ('credential_plan.ROLES', (18,), 'tuple', 0),
        ('credential_plan.ROLES', (18,), 'tuple', 1), ('credential_plan.ROLES', (19,), 'tuple', 0), ('credential_plan.ROLES', (24,), 'tuple', 1),
        ('credential_plan.ROLES', (25,), 'tuple', 0), ('credential_plan.ROLES', (25,), 'tuple', 1), ('credential_plan.ROLES', (26,), 'tuple', 0),
        ('credential_plan.REQUIRED', (), 'set', 68), ('credential_plan.REQUIRED', (), 'set', 73),]),
    'credentials|coordinator.BACKUP_B2_APPLICATION_KEY absent': ('{"generation_needed": [], "proposed_names": ["coordinator.BACKUP_B2_APPLICATION_KEY"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (7,), 'tuple', 0), ('credential_plan.ROLES', (8,), 'tuple', 0), ('credential_plan.ROLES', (9,), 'tuple', 0),
        ('credential_plan.ROLES', (10,), 'tuple', 0),]),
    'credentials|coordinator.BACKUP_RECOVERY_STRIPE_KEY present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 7), ('credential_plan.FORBIDDEN', (7,), 'tuple', 0), ('credential_plan.FORBIDDEN', (7,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 26),]),
    'credentials|coordinator.BACKUP_RESEND_API_KEY present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 8), ('credential_plan.FORBIDDEN', (8,), 'tuple', 0), ('credential_plan.FORBIDDEN', (8,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 27),]),
    'credentials|coordinator.FIN_RAIL_GATEWAY_CALLER_TOKEN present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 9), ('credential_plan.FORBIDDEN', (9,), 'tuple', 0), ('credential_plan.FORBIDDEN', (9,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 29),]),
    'credentials|coordinator.FIN_SERVICE_TOKEN present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 10), ('credential_plan.FORBIDDEN', (10,), 'tuple', 0),
        ('credential_plan.FORBIDDEN', (10,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 30),]),
    'credentials|detection.DETECTION_LEDGER_TOKEN absent': ('refused:credential preflight refused', [
        ('credential_plan.ROLES', (11,), 'tuple', 1), ('credential_plan.ROLES', (12,), 'tuple', 0),]),
    'credentials|detection.ZBM_SERVICE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["detection.ZBM_SERVICE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (), 'set', 12), ('credential_plan.ROLES', (12,), 'tuple', 1), ('credential_plan.ROLES', (13,), 'tuple', 0),
        ('credential_plan.ROLES', (), 'set', 14), ('credential_plan.REQUIRED', (32,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 34),]),
    'credentials|finance.FIN_CALLER_TOKENS another value': ('refused:credential map refused', [
        ('credential_plan.REQUIRED', (37,), 'tuple', 1),]),
    'credentials|finance.FIN_COMPLIANCE_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_COMPLIANCE_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (1, 1, 1, 1), 'tuple', 1), ('credential_plan.CALLERS', (1, 1, 2, 1), 'tuple', 0),
        ('credential_plan.ROLES', (13,), 'tuple', 1), ('credential_plan.ROLES', (14,), 'tuple', 0), ('credential_plan.ROLES', (), 'set', 15),
        ('credential_plan.REQUIRED', (38,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 40),]),
    'credentials|finance.FIN_COMPLIANCE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_COMPLIANCE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (2, 1, 1), 'tuple', 1), ('credential_plan.DIRECT', (2, 1, 2), 'tuple', 0),
        ('credential_plan.REQUIRED', (39,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 41),]),
    'credentials|finance.FIN_LEGAL_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_LEGAL_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (2, 1, 0, 1), 'tuple', 1), ('credential_plan.CALLERS', (2, 1, 1, 1), 'tuple', 0),
        ('credential_plan.CALLERS', (2, 1), 'dict', 2), ('credential_plan.ROLES', (14,), 'tuple', 1), ('credential_plan.ROLES', (15,), 'tuple', 0),
        ('credential_plan.REQUIRED', (40,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 42),]),
    'credentials|finance.FIN_LEGAL_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_LEGAL_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (0, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (0, 1, 1), 'tuple', 0),
        ('credential_plan.REQUIRED', (41,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 43),]),
    'credentials|finance.FIN_ONBOARDING_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_ONBOARDING_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (0, 1, 2, 1), 'tuple', 1), ('credential_plan.CALLERS', (1, 1), 'dict', 0),
        ('credential_plan.ROLES', (15,), 'tuple', 1), ('credential_plan.ROLES', (16,), 'tuple', 0), ('credential_plan.ROLES', (), 'set', 17),
        ('credential_plan.ROLES', (), 'set', 19), ('credential_plan.REQUIRED', (42,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 44),]),
    'credentials|finance.FIN_SERVICE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["finance.FIN_SERVICE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (), 'set', 16), ('credential_plan.ROLES', (), 'set', 18), ('credential_plan.REQUIRED', (7,), 'tuple', 1),
        ('credential_plan.REQUIRED', (30,), 'tuple', 1), ('credential_plan.REQUIRED', (31,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 32),
        ('credential_plan.REQUIRED', (43,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 45),]),
    'credentials|ledger.LEDGER_CALLERS absent': ('refused:credential preflight refused', [
        ('credential_plan.LEDGER_MAP', (), 'tuple', 1),]),
    'credentials|ledger.LEDGER_CALLERS another value': ('refused:credential map refused', [
        ('credential_plan.REQUIRED', (49,), 'tuple', 1),]),
    'credentials|legal.LEGAL_CALLER_TOKENS another value': ('refused:credential map refused', [
        ('credential_plan.REQUIRED', (55,), 'tuple', 1),]),
    'credentials|legal.LEGAL_COMPLIANCE_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["legal.LEGAL_COMPLIANCE_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (1, 1, 2, 1), 'tuple', 1), ('credential_plan.CALLERS', (1, 1, 3, 1), 'tuple', 0),
        ('credential_plan.ROLES', (19,), 'tuple', 1), ('credential_plan.ROLES', (20,), 'tuple', 0), ('credential_plan.ROLES', (), 'set', 21),
        ('credential_plan.REQUIRED', (56,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 58),]),
    'credentials|legal.LEGAL_COMPLIANCE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["legal.LEGAL_COMPLIANCE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (2, 1, 0), 'tuple', 1), ('credential_plan.DIRECT', (2, 1, 1), 'tuple', 0),
        ('credential_plan.REQUIRED', (57,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 59),]),
    'credentials|legal.LEGAL_LINK_TAG_KEY absent': ('{"generation_needed": [], "proposed_names": ["legal.LEGAL_LINK_TAG_KEY"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.ROLES', (20,), 'tuple', 1), ('credential_plan.ROLES', (21,), 'tuple', 0), ('credential_plan.REQUIRED', (58,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 60),]),
    'credentials|legal.LEGAL_ONBOARDING_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["legal.LEGAL_ONBOARDING_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (2, 1, 1, 1), 'tuple', 1), ('credential_plan.CALLERS', (2, 1, 2, 1), 'tuple', 0),
        ('credential_plan.ROLES', (21,), 'tuple', 1), ('credential_plan.ROLES', (22,), 'tuple', 0), ('credential_plan.REQUIRED', (59,), 'tuple', 1),]),
    'credentials|observer.BACKUP_B2_APPLICATION_KEY present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 11), ('credential_plan.FORBIDDEN', (11,), 'tuple', 0),
        ('credential_plan.FORBIDDEN', (11,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 61),]),
    'credentials|observer.BACKUP_B2_KEY_ID present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 12), ('credential_plan.FORBIDDEN', (12,), 'tuple', 0),
        ('credential_plan.FORBIDDEN', (12,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 62),]),
    'credentials|observer.BACKUP_COORD_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["observer.BACKUP_COORD_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (8, 1), 'tuple', 5), ('credential_plan.DIRECT', (8, 1, 5), 'tuple', 0),
        ('credential_plan.REQUIRED', (), 'set', 65),]),
    'credentials|observer.BACKUP_RECOVERY_STRIPE_KEY present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 13), ('credential_plan.FORBIDDEN', (13,), 'tuple', 0),
        ('credential_plan.FORBIDDEN', (13,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 64),]),
    'credentials|observer.BACKUP_RESEND_API_KEY absent': ('refused:credential preflight refused', [
        ('credential_plan.ROLES', (), 'set', 23),]),
    'credentials|observer.BACKUP_RESEND_API_KEY another value': ('{"generation_needed": [], "proposed_names": [], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.REQUIRED', (4,), 'tuple', 1), ('credential_plan.REQUIRED', (6,), 'tuple', 1),
        ('credential_plan.REQUIRED', (27,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 31), ('credential_plan.REQUIRED', (65,), 'tuple', 1),]),
    'credentials|observer.BACKUP_RESTIC_PASSWORD present': ('refused:credential preflight refused', [
        ('credential_plan.FORBIDDEN', (), 'set', 14), ('credential_plan.FORBIDDEN', (14,), 'tuple', 0),
        ('credential_plan.FORBIDDEN', (14,), 'tuple', 1), ('credential_plan.REQUIRED', (), 'set', 66),]),
    'credentials|orchestrator.DETECTION_SERVICE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["orchestrator.DETECTION_SERVICE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (4, 1), 'tuple', 0), ('credential_plan.DIRECT', (4, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (4, 1, 0), 'tuple', 1), ('credential_plan.LEDGER', (), 'dict', 3), ('credential_plan.LEDGER', (3, 1), 'tuple', 1),
        ('credential_plan.LEDGER', (4, 1), 'tuple', 0), ('credential_plan.LEDGER', (), 'dict', 5), ('credential_plan.ROLES', (), 'set', 24),
        ('credential_plan.ROLES', (24,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 67), ('credential_plan.REQUIRED', (67,), 'tuple', 0),
        ('credential_plan.REQUIRED', (67,), 'tuple', 1), ('credential_plan.REQUIRED', (68,), 'tuple', 0),]),
    'credentials|role client-portal.PORTAL_LEGAL_CALLER_TOKEN nowhere': ('{"generation_needed": ["client-portal.PORTAL_LEGAL_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (), 'set', 1), ('credential_plan.GENERATED', (1,), 'tuple', 0), ('credential_plan.GENERATED', (1,), 'tuple', 1),]),
    'credentials|role compliance.COMPLIANCE_LEGAL_CALLER_TOKEN nowhere': ('{"generation_needed": ["compliance.COMPLIANCE_LEGAL_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (3,), 'tuple', 1),]),
    'credentials|role compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN nowhere': ('{"generation_needed": ["compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (4,), 'tuple', 1),]),
    'credentials|role compliance.COMPLIANCE_SERVICE_TOKEN nowhere': ('{"generation_needed": ["compliance.COMPLIANCE_SERVICE_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (5,), 'tuple', 1),]),
    'credentials|role compliance.LEDGER_SERVICE_TOKEN nowhere': ('{"generation_needed": ["compliance.LEDGER_SERVICE_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.LEDGER', (), 'dict', 2), ('credential_plan.LEDGER', (2, 1), 'tuple', 1), ('credential_plan.LEDGER', (3, 1), 'tuple', 0),
        ('credential_plan.LEDGER', (), 'dict', 4), ('credential_plan.LEDGER', (4, 1), 'tuple', 1), ('credential_plan.LEDGER', (5, 1), 'tuple', 0),]),
    'credentials|role coordinator.BACKUP_COORD_TOKEN nowhere': ('{"generation_needed": ["coordinator.BACKUP_COORD_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (7,), 'tuple', 0), ('credential_plan.GENERATED', (7,), 'tuple', 1),]),
    'credentials|role finance.FIN_COMPLIANCE_CALLER_TOKEN nowhere': ('{"generation_needed": ["finance.FIN_COMPLIANCE_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (8,), 'tuple', 1),]),
    'credentials|role legal.LEGAL_COMPLIANCE_CALLER_TOKEN nowhere': ('{"generation_needed": ["legal.LEGAL_COMPLIANCE_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (9,), 'tuple', 1),]),
    'credentials|role legal.LEGAL_LINK_TAG_KEY nowhere': ('{"generation_needed": ["legal.LEGAL_LINK_TAG_KEY"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (10,), 'tuple', 1),]),
    'credentials|role seo.SEO_COMPLIANCE_CALLER_TOKEN nowhere': ('{"generation_needed": ["seo.SEO_COMPLIANCE_CALLER_TOKEN"], "proposed_names": [], "state": "HOLD_GENERATION_REQUIRED", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.GENERATED', (), 'set', 11), ('credential_plan.GENERATED', (11,), 'tuple', 1),]),
    'credentials|seo.BACKUP_B2_APPLICATION_KEY absent': ('{"generation_needed": [], "proposed_names": ["seo.BACKUP_B2_APPLICATION_KEY"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (7, 1), 'tuple', 4),]),
    'credentials|seo.BACKUP_B2_KEY_ID absent': ('{"generation_needed": [], "proposed_names": ["seo.BACKUP_B2_KEY_ID"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (6, 1), 'tuple', 4),]),
    'credentials|seo.BACKUP_COORD_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["seo.BACKUP_COORD_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (8, 1), 'tuple', 4),]),
    'credentials|seo.BACKUP_RESTIC_PASSWORD absent': ('{"generation_needed": [], "proposed_names": ["seo.BACKUP_RESTIC_PASSWORD"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (5, 1), 'tuple', 4),]),
    'credentials|seo.SEO_CALLER_TOKENS absent': ('refused:credential preflight refused', [
        ('credential_plan.CALLERS', (), 'dict', 3), ('credential_plan.REQUIRED', (), 'set', 74),]),
    'credentials|seo.SEO_CALLER_TOKENS another value': ('refused:credential map refused', [
        ('credential_plan.REQUIRED', (74,), 'tuple', 1), ('credential_plan.REQUIRED', (75,), 'tuple', 0),]),
    'credentials|seo.SEO_COMPLIANCE_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["seo.SEO_COMPLIANCE_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (1, 1), 'dict', 3), ('credential_plan.CALLERS', (1, 1, 3, 1), 'tuple', 1),
        ('credential_plan.CALLERS', (2, 1), 'dict', 0), ('credential_plan.ROLES', (), 'set', 26), ('credential_plan.ROLES', (26,), 'tuple', 1),
        ('credential_plan.ROLES', (27,), 'tuple', 0), ('credential_plan.REQUIRED', (), 'set', 75), ('credential_plan.REQUIRED', (75,), 'tuple', 1),
        ('credential_plan.REQUIRED', (76,), 'tuple', 0),]),
    'credentials|seo.SEO_COMPLIANCE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["seo.SEO_COMPLIANCE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (2, 1), 'tuple', 2), ('credential_plan.DIRECT', (2, 1, 2), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 76), ('credential_plan.REQUIRED', (76,), 'tuple', 1), ('credential_plan.REQUIRED', (77,), 'tuple', 0),]),
    'credentials|seo.SEO_FINANCE_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["seo.SEO_FINANCE_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.CALLERS', (0, 1), 'dict', 1), ('credential_plan.CALLERS', (0, 1, 1, 1), 'tuple', 1),
        ('credential_plan.CALLERS', (0, 1, 2, 1), 'tuple', 0), ('credential_plan.CALLERS', (1, 1, 0, 1), 'tuple', 0),
        ('credential_plan.CALLERS', (1, 1), 'dict', 1), ('credential_plan.ROLES', (), 'set', 27), ('credential_plan.ROLES', (27,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 77), ('credential_plan.REQUIRED', (77,), 'tuple', 1), ('credential_plan.REQUIRED', (78,), 'tuple', 0),]),
    'credentials|seo.SEO_FINANCE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["seo.SEO_FINANCE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (1, 1), 'tuple', 0), ('credential_plan.DIRECT', (1, 1, 0), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 78), ('credential_plan.REQUIRED', (78,), 'tuple', 1),]),
    'credentials|stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (1, 1, 1), 'tuple', 0), ('credential_plan.CALLERS', (0, 1), 'dict', 0),
        ('credential_plan.CALLERS', (0, 1, 0, 1), 'tuple', 0), ('credential_plan.CALLERS', (0, 1, 0, 1), 'tuple', 1),
        ('credential_plan.CALLERS', (0, 1, 1, 1), 'tuple', 0), ('credential_plan.CALLERS', (0, 1), 'dict', 2),
        ('credential_plan.ROLES', (), 'set', 28), ('credential_plan.ROLES', (28,), 'tuple', 0), ('credential_plan.ROLES', (28,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 79), ('credential_plan.REQUIRED', (79,), 'tuple', 0), ('credential_plan.REQUIRED', (79,), 'tuple', 1),
        ('credential_plan.REQUIRED', (), 'set', 80), ('credential_plan.REQUIRED', (80,), 'tuple', 0), ('credential_plan.URLS', (), 'dict', 1),
        ('credential_plan.URLS', (), 'dict', 3), ('credential_plan.URLS', (), 'dict', 5), ('credential_plan.URLS', (), 'dict', 7),
        ('credential_plan.URLS', (), 'dict', 9),]),
    'credentials|stripe-gateway.STRIPE_GATEWAY_FINANCE_TOKEN absent': ('{"generation_needed": [], "proposed_names": ["stripe-gateway.STRIPE_GATEWAY_FINANCE_TOKEN"], "state": "HOLD_NO_WRITER", "url_reference_names": ["client-portal.PORTAL_LEGAL_URL", "compliance.COMPLIANCE_LEGAL_URL", "detection.DETECTION_COMPLIANCE_URL", "detection.DETECTION_LEDGER_URL", "finance.FIN_COMPLIANCE_URL", "legal.LEGAL_COMPLIANCE_URL", "orchestrator.LEDGER_SERVICE_URL", "seo.SEO_COMPLIANCE_URL", "stripe-gateway.STRIPE_GATEWAY_FINANCE_PRIVATE_NAME", "stripe-gateway.STRIPE_GATEWAY_FINANCE_URL"]}', [
        ('credential_plan.DIRECT', (1, 1), 'tuple', 1), ('credential_plan.DIRECT', (1, 1, 1), 'tuple', 1),
        ('credential_plan.REQUIRED', (80,), 'tuple', 1),]),
    'decisions|decisions|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 4), ('freeze_plan.INPUTS', (), 'tuple', 0), ('freeze_plan.INPUTS', (), 'tuple', 1),
        ('freeze_plan.INPUTS', (), 'tuple', 2), ('freeze_plan.INPUTS', (), 'tuple', 3), ('freeze_plan.INPUTS', (), 'tuple', 4),
        ('freeze_plan.INPUTS', (), 'tuple', 5), ('freeze_plan.INPUTS', (), 'tuple', 6), ('freeze_plan.INPUTS', (), 'tuple', 7),
        ('freeze_plan.INPUTS', (), 'tuple', 8), ('freeze_plan.INPUTS', (), 'tuple', 9), ('freeze_plan.INPUTS', (), 'tuple', 10),
        ('freeze_plan.INPUTS', (), 'tuple', 11), ('freeze_plan.INPUTS', (), 'tuple', 12), ('freeze_plan.INPUTS', (), 'tuple', 13),
        ('freeze_plan.INPUTS', (), 'tuple', 14), ('freeze_plan.INPUTS', (), 'tuple', 15), ('freeze_plan.INPUTS', (), 'tuple', 16),
        ('freeze_plan.INPUTS', (), 'tuple', 17), ('freeze_plan.INPUTS', (), 'tuple', 18), ('freeze_plan.INPUTS', (), 'tuple', 19),
        ('freeze_plan.INPUTS', (), 'tuple', 20), ('freeze_plan.INPUTS', (), 'tuple', 21), ('freeze_plan.INPUTS', (), 'tuple', 22),
        ('freeze_plan.INPUTS', (), 'tuple', 23), ('freeze_plan.INPUTS', (), 'tuple', 24), ('freeze_plan.INPUTS', (), 'tuple', 25),
        ('freeze_plan.INPUTS', (), 'tuple', 26), ('freeze_plan.INPUTS', (), 'tuple', 27), ('freeze_plan.INPUTS', (), 'tuple', 28),
        ('freeze_plan.INPUTS', (), 'tuple', 29), ('freeze_plan.INPUTS', (), 'tuple', 30), ('freeze_plan.BLOCK_NAMES', (), 'set', 0),
        ('freeze_plan.BLOCK_NAMES', (), 'set', 4), ('freeze_plan.BLOCK_NAMES', (), 'set', 5), ('freeze_plan.BLOCK_NAMES', (), 'set', 10),
        ('freeze_plan.BLOCK_NAMES', (), 'set', 12), ('freeze_plan.BLOCK_NAMES', (), 'set', 20), ('freeze_plan.BLOCK_NAMES', (), 'set', 21),
        ('freeze_plan.DECISIONS_TOP_KEYS', (0,), 'set', 0), ('freeze_plan.DECISION_ROW_KEYS', (0,), 'set', 1),]),
    'decisions|decisions|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 4),]),
    'decisions|decisions|what it says': ('["all 16 decisions shown; founder typed the fp of every one: D01-portal-before-writer RESOLVED; D02-url-cutover-owner RESOLVED; D03-owner-settings-scope RESOLVED; D04-cli-writes-vs-staged-changes RESO ... f7092339b5116175dc02409a44059f4b00f0b45a7d3cfcfec679926956781975', [
        ('sitting_runner.EVIDENCE_KINDS', (4, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (4, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (4, 1), 'row', 4), ('freeze_plan.DECISIONS_TOP_KEYS', (), 'tuple', 1),
        ('freeze_plan.DECISION_ROW_KEYS', (), 'tuple', 0), ('freeze_plan.DECISION_ROW_KEYS', (0,), 'set', 0),
        ('freeze_plan.DECISION_ROW_KEYS', (0,), 'set', 2), ('freeze_plan.DECISION_ROW_KEYS', (), 'tuple', 1),]),
    'decision|admission change of backup-trigger': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 0),]),
    'decision|admission change of client-portal': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 1),]),
    'decision|admission change of compliance': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 2),]),
    'decision|admission change of coordinator': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 3),]),
    'decision|admission change of detection': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 4),]),
    'decision|admission change of finance': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 5),]),
    'decision|admission change of ledger': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 6),]),
    'decision|admission change of legal': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 7),]),
    'decision|admission change of observer': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 8),]),
    'decision|admission change of orchestrator': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 9),]),
    'decision|admission change of stripe-gateway': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 11),]),
    'decision|admission change of volume:compliance': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 0),]),
    'decision|admission change of volume:coordinator': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 1),]),
    'decision|admission change of volume:finance': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 2),]),
    'decision|admission change of volume:ledger': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 3),]),
    'decision|admission change of volume:legal': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 4),]),
    'decision|admission change of volume:observer': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 5),]),
    'decision|admission change of volume:seo': ('ok', [
        ('freeze_plan.ALL_VOLUMES', (), 'tuple', 6),]),
    'decision|bad text in decided_by': ('refused:DECISIONS_TEXT_CHARACTER:"D01-a":NOT_OUR_WORDS', [
        ('freeze_plan.DECISION_TEXT_FIELDS', (), 'tuple', 2),]),
    'decision|bad text in question': ('refused:DECISIONS_TEXT_CHARACTER:"D01-a":NOT_OUR_WORDS', [
        ('freeze_plan.DECISION_TEXT_FIELDS', (), 'tuple', 0),]),
    'decision|bad text in resolution': ('refused:DECISIONS_TEXT_CHARACTER:"D01-a":NOT_OUR_WORDS', [
        ('freeze_plan.DECISION_TEXT_FIELDS', (), 'tuple', 1),]),
    'decision|blocks backup-proof': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 1),]),
    'decision|blocks baseline': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 2),]),
    'decision|blocks capacity': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 3),]),
    'decision|blocks control-activation': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 6),]),
    'decision|blocks crash-notification': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 7),]),
    'decision|blocks decisions': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 8),]),
    'decision|blocks ledger-switch': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 9),]),
    'decision|blocks new-resources': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 11),]),
    'decision|blocks owner-activation:compliance': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 13),]),
    'decision|blocks owner-activation:finance': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 14),]),
    'decision|blocks owner-activation:ledger': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 15),]),
    'decision|blocks owner-activation:legal': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 16),]),
    'decision|blocks owner-activation:seo': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 17),]),
    'decision|blocks owner-limits': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 18),]),
    'decision|blocks portal': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 19),]),
    'decision|blocks schedule-activation': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 22),]),
    'decision|blocks schedule-removal': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 23),]),
    'decision|blocks secret-commit': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 24),]),
    'decision|blocks secret-provision': ('ok', [
        ('freeze_plan.BLOCK_NAMES', (), 'set', 25),]),
    'decision|status DEFERRED': ('ok', [
        ('freeze_plan.DECISION_STATUSES', (), 'tuple', 1),]),
    'decision|status DEFERRED blocks nothing': ('refused:DECISIONS_BLOCKS_EMPTY:"D01-a":NOT_OUR_WORDS', [
        ('freeze_plan.LISTED_BLOCKERS', (), 'tuple', 0),]),
    'decision|status FOUNDER_CONFIRMATION_REQUIRED': ('ok', [
        ('freeze_plan.DECISION_STATUSES', (), 'tuple', 2),]),
    'decision|status FOUNDER_CONFIRMATION_REQUIRED blocks nothing': ('refused:DECISIONS_BLOCKS_EMPTY:"D01-a":NOT_OUR_WORDS', [
        ('freeze_plan.LISTED_BLOCKERS', (), 'tuple', 1),]),
    'decision|status OPEN': ('ok', [
        ('freeze_plan.DECISION_STATUSES', (), 'tuple', 4),]),
    'decision|status RECOMMENDED': ('ok', [
        ('freeze_plan.DECISION_STATUSES', (), 'tuple', 3),]),
    'decision|status RESOLVED': ('ok', [
        ('freeze_plan.DECISION_STATUSES', (), 'tuple', 0),]),
    'decision|top key rule': ('ok', [
        ('freeze_plan.DECISIONS_TOP_KEYS', (), 'tuple', 0), ('freeze_plan.DECISIONS_TOP_KEYS', (1,), 'set', 0),]),
    'decision|top key schema': ('ok', [
        ('freeze_plan.DECISIONS_TOP_KEYS', (1,), 'set', 1),]),
    'decision|top key status': ('ok', [
        ('freeze_plan.DECISIONS_TOP_KEYS', (1,), 'set', 2),]),
    'decision|with admission_changes': ('ok', [
        ('freeze_plan.ALL_SERVICES', (), 'tuple', 10), ('freeze_plan.DECISION_ROW_KEYS', (1,), 'set', 0),
        ('freeze_plan.ADMISSION_CHANGE_KEYS', (), 'set', 0), ('freeze_plan.ADMISSION_CHANGE_KEYS', (), 'set', 1),
        ('freeze_plan.ADMISSION_CHANGE_KEYS', (), 'set', 2),]),
    'decision|with decided_by': ('ok', [
        ('freeze_plan.DECISION_ROW_KEYS', (1,), 'set', 1),]),
    'decision|with question': ('ok', [
        ('freeze_plan.DECISION_ROW_KEYS', (1,), 'set', 2),]),
    'decision|with resolution': ('ok', [
        ('freeze_plan.DECISION_ROW_KEYS', (1,), 'set', 3),]),
    'ends|COMPLIANCE_STARTED_PAST_CONFIG_LOAD': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 6),]),
    'ends|OPERATOR_FAIL': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 2),]),
    'ends|RAILWAY_CONFIG_APPLY_USED': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 5),]),
    'ends|RECORD_UNCERTAIN': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 7),]),
    'ends|SIGNAL': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 3),]),
    'ends|SITTING1_STOPPED': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 4),]),
    'ends|STOP_COMMAND': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 1),]),
    'ends|STOP_SEEN': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 0),]),
    'ends|WRITER_UNFINISHED': ('refused:ENDED', [
        ('sitting_runner.ENDS', (), 'dict', 8),]),
    'escape|b': ('[8]', [
        ('sitting_runner._JSON_SIMPLE_ESCAPES', (), 'dict', 0),]),
    'escape|f': ('[12]', [
        ('sitting_runner._JSON_SIMPLE_ESCAPES', (), 'dict', 1),]),
    'escape|n': ('[10]', [
        ('sitting_runner._JSON_SIMPLE_ESCAPES', (), 'dict', 2),]),
    'escape|r': ('[13]', [
        ('sitting_runner._JSON_SIMPLE_ESCAPES', (), 'dict', 3),]),
    'escape|t': ('[9]', [
        ('sitting_runner._JSON_SIMPLE_ESCAPES', (), 'dict', 4),]),
    'exit|FAIL': ('2', [
        ('sitting_runner.EXIT', (), 'dict', 2),]),
    'exit|PASS': ('0', [
        ('sitting_runner.EXIT', (), 'dict', 0),]),
    'exit|UNKNOWN': ('0', [
        ('sitting_runner.EXIT', (), 'dict', 1),]),
    'export|authority#0': ('BASELINE_VALUE:authority', [
        ('freeze_plan.TOP_KEYS', (1,), 'set', 0),]),
    'export|build.buildCommand#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 0), ('freeze_plan.BUILD_CHECKS', (), 'dict', 5),]),
    'export|build.buildEnvironment differs#0': ("['detection:build']", [
        ('freeze_plan.DEFAULT_BUILD', (), 'dict', 1),]),
    'export|build.buildEnvironment#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 1),]),
    'export|build.builder differs#0': ("['detection:build']", [
        ('freeze_plan.DEFAULT_BUILD', (), 'dict', 0),]),
    'export|build.builder#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 2),]),
    'export|build.dockerfilePath#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 3),]),
    'export|build.nixpacksConfigPath#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 4), ('freeze_plan.BUILD_CHECKS', (), 'dict', 3),]),
    'export|build.nixpacksVersion#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 5), ('freeze_plan.BUILD_CHECKS', (), 'dict', 6),]),
    'export|build.railpackVersion#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 6), ('freeze_plan.BUILD_CHECKS', (), 'dict', 7),]),
    'export|build.watchPatterns#0': ('BASELINE_VALUE:build', [
        ('freeze_plan.BUILD_KEYS', (1,), 'set', 7),]),
    'export|builder DOCKERFILE': ("['detection:build']", [
        ('freeze_plan.BUILDERS', (), 'tuple', 1),]),
    'export|builder HEROKU': ("['detection:build']", [
        ('freeze_plan.BUILDERS', (), 'tuple', 3),]),
    'export|builder NIXPACKS': ('[]', [
        ('freeze_plan.BUILDERS', (), 'tuple', 0),]),
    'export|builder PAKETO': ("['detection:build']", [
        ('freeze_plan.BUILDERS', (), 'tuple', 4),]),
    'export|builder RAILPACK': ("['detection:build']", [
        ('freeze_plan.BUILDERS', (), 'tuple', 2),]),
    'export|deploy.cronSchedule#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 0), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 8), ('freeze_plan.DEPLOY_CHECKS', (8, 1), 'tuple', 1),]),
    'export|deploy.cronSchedule#6': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.CRON_FIELDS', (), 'tuple', 0), ('freeze_plan.CRON_FIELDS', (), 'tuple', 1),]),
    'export|deploy.cronSchedule#9': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.CRON_FIELDS', (), 'tuple', 2), ('freeze_plan.CRON_FIELDS', (), 'tuple', 3), ('freeze_plan.CRON_FIELDS', (), 'tuple', 4),]),
    'export|deploy.drainingSeconds#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 1),]),
    'export|deploy.healthcheckPath#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 2),]),
    'export|deploy.healthcheckTimeout#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 3),]),
    'export|deploy.ipv6EgressEnabled differs#0': ("['detection:deploy:ipv6EgressEnabled']", [
        ('freeze_plan.PLATFORM_DEFAULTS', (), 'dict', 1),]),
    'export|deploy.ipv6EgressEnabled#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 4),]),
    'export|deploy.limitOverride#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 5),]),
    'export|deploy.multiRegionConfig differs#0': ("['detection:deploy:multiRegionConfig']", [
        ('freeze_plan.PLATFORM_DEFAULTS', (), 'dict', 3), ('freeze_plan.PLATFORM_DEFAULTS', (3, 1, 0, 1), 'dict', 0),]),
    'export|deploy.multiRegionConfig#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 6),]),
    'export|deploy.overlapSeconds#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 7),]),
    'export|deploy.preDeployCommand#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 8), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 1), ('freeze_plan.DEPLOY_CHECKS', (1, 1), 'tuple', 1),]),
    'export|deploy.preDeployTimeoutSeconds#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 9), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 2), ('freeze_plan.DEPLOY_CHECKS', (2, 1), 'tuple', 1),]),
    'export|deploy.requiredMountPath#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 10),]),
    'export|deploy.restartPolicyMaxRetries#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 11), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 7), ('freeze_plan.DEPLOY_CHECKS', (7, 1), 'tuple', 1),]),
    'export|deploy.restartPolicyType#0': ('BASELINE_VALUE:restartPolicyType', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 12),]),
    'export|deploy.runtime differs#0': ("['detection:deploy:runtime']", [
        ('freeze_plan.PLATFORM_DEFAULTS', (), 'dict', 2), ('freeze_plan.PLATFORM_DEFAULTS', (3, 1), 'dict', 0),]),
    'export|deploy.runtime#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 13),]),
    'export|deploy.sleepApplication#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 14), ('freeze_plan.DEPLOY_CHECKS', (), 'dict', 5), ('freeze_plan.DEPLOY_CHECKS', (5, 1), 'tuple', 1),]),
    'export|deploy.startCommand#0': ('BASELINE_VALUE:startCommand', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 15),]),
    'export|deploy.useLegacyStacker differs#0': ("['detection:deploy:useLegacyStacker']", [
        ('freeze_plan.PLATFORM_DEFAULTS', (), 'dict', 0),]),
    'export|deploy.useLegacyStacker#0': ('BASELINE_VALUE:deploy', [
        ('freeze_plan.DEPLOY_KEYS', (1,), 'set', 16),]),
    'export|deployment differs#2': ("['detection:latestDeployment']", [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 9),]),
    'export|image digest#0': ("['legal:source']", [
        ('freeze_plan.SOURCE_KEYS', (1,), 'set', 1),]),
    'export|limitations#0': ('BASELINE_VALUE:limitations', [
        ('freeze_plan.TOP_KEYS', (1,), 'set', 1),]),
    'export|log_ends_at#0': ("['compliance:latestDeployment']", [
        ('freeze_plan.LATEST_DEPLOYMENT_KEYS', (1,), 'set', 0),]),
    'export|missing environment.project#0': ('BASELINE_FIELD_MISSING:environment.project', [
        ('freeze_plan.TOP_KEYS', (0,), 'set', 1),]),
    'export|missing service.config.build#0': ('BASELINE_FIELD_MISSING:service.config.build', [
        ('freeze_plan.CONFIG_KEYS', (0,), 'set', 0),]),
    'export|missing service.config.volumeMounts#0': ('BASELINE_FIELD_MISSING:service.config.volumeMounts', [
        ('freeze_plan.CONFIG_KEYS', (0,), 'set', 3),]),
    'export|missing service.domains#0': ('BASELINE_FIELD_MISSING:service.domains', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 1), ('freeze_plan.SERVICE_KEYS', (0,), 'set', 3),]),
    'export|missing service.latestDeployment#0': ('BASELINE_FIELD_MISSING:service.latestDeployment', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 2),]),
    'export|missing service.stagedChanges#0': ('BASELINE_FIELD_MISSING:service.stagedChanges', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 4),]),
    'export|missing service.tcpProxies#0': ('BASELINE_FIELD_MISSING:service.tcpProxies', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 5),]),
    'export|missing service.variableNames#0': ('BASELINE_FIELD_MISSING:service.variableNames', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 6),]),
    'export|missing service.volumes#0': ('BASELINE_FIELD_MISSING:service.volumes', [
        ('freeze_plan.SERVICE_KEYS', (0,), 'set', 7), ('freeze_plan.SERVICE_KEYS', (1,), 'set', 0), ('freeze_plan.SERVICE_KEYS', (1,), 'set', 2),]),
    'export|missing volume.mountedOn#0': ('BASELINE_FIELD_MISSING:volume.mountedOn', [
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 1),]),
    'export|missing volume.mountedOn.mountPath#0': ('BASELINE_FIELD_MISSING:volume.mountedOn.mountPath', [
        ('freeze_plan.MOUNTED_KEYS', (0,), 'set', 0),]),
    'export|missing volume.mountedOn.serviceId#0': ('BASELINE_FIELD_MISSING:volume.mountedOn.serviceId', [
        ('freeze_plan.MOUNTED_KEYS', (0,), 'set', 1),]),
    'export|missing volume.mountedOn.serviceName#0': ('BASELINE_FIELD_MISSING:volume.mountedOn.serviceName', [
        ('freeze_plan.MOUNTED_KEYS', (0,), 'set', 2),]),
    'export|missing volume.region#0': ('BASELINE_FIELD_MISSING:volume.region', [
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 3),]),
    'export|missing volume.sizeMB#0': ('BASELINE_FIELD_MISSING:volume.sizeMB', [
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 4),]),
    'export|missing volume.stagedChangeCount#0': ('BASELINE_FIELD_MISSING:volume.stagedChangeCount', [
        ('freeze_plan.VOLUME_KEYS', (0,), 'set', 5),]),
    'export|mounts agree#0': ('BASELINE_INCONSISTENT:VOLUME_MOUNTS:legal', [
        ('freeze_plan.DEPLOY_CHECKS', (1, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (2, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (5, 1), 'tuple', 0), ('freeze_plan.DEPLOY_CHECKS', (7, 1), 'tuple', 0),
        ('freeze_plan.DEPLOY_CHECKS', (8, 1), 'tuple', 0),]),
    'export|restart policy ALWAYS': ("['detection:deploy:restartPolicyType']", [
        ('freeze_plan.RESTART_POLICIES', (), 'tuple', 1),]),
    'export|restart policy NEVER': ("['detection:deploy:restartPolicyType']", [
        ('freeze_plan.RESTART_POLICIES', (), 'tuple', 2),]),
    'export|restart policy ON_FAILURE': ('[]', [
        ('freeze_plan.RESTART_POLICIES', (), 'tuple', 0),]),
    'export|schema#0': ('BASELINE_VALUE:schema', [
        ('freeze_plan.TOP_KEYS', (1,), 'set', 2),]),
    'export|unknown service environment#0': ('BASELINE_UNKNOWN_KEY', [
        ('freeze_plan.OPEN_OBJECTS', (), 'tuple', 0),]),
    'export|unknown tracing#0': ('BASELINE_UNKNOWN_KEY', [
        ('freeze_plan.OPEN_OBJECTS', (), 'tuple', 1),]),
    'first due gone|sitting compliance-commission': ('refused:FIRST_DUE_IN_PAST', [
        ('sitting_runner.CLOCK_RULES', (0, 1, 3, 1), 'tuple', 1),]),
    'first due gone|sitting control-activation': ('refused:FIRST_DUE_IN_PAST', [
        ('sitting_runner.CLOCK_RULES', (0, 1, 2, 1), 'tuple', 0),]),
    'first due gone|sitting schedule-activation': ('refused:FIRST_DUE_IN_PAST', [
        ('sitting_runner.CLOCK_RULES', (0, 1, 2, 1), 'tuple', 1),]),
    'first due gone|sitting secret-provision': ('refused:FIRST_DUE_IN_PAST', [
        ('sitting_runner.CLOCK_RULES', (0, 1, 3, 1), 'tuple', 0),]),
    'freeze|sitting': ('"d3b571020dff988d491779f6f48a42c33f4c739729a9ee2e5f20d3061c42d639"', [
        ('freeze_plan.EXISTING', (), 'tuple', 0), ('freeze_plan.EXISTING', (), 'tuple', 4), ('freeze_plan.EXISTING', (), 'tuple', 6),
        ('freeze_plan.ADOPT_PHASE', (), 'dict', 0), ('freeze_plan.ADOPT_PHASE', (), 'dict', 1), ('freeze_plan.ADOPT_PHASE', (), 'dict', 2),
        ('credential_plan.GENERATED', (), 'set', 2), ('credential_plan.GENERATED', (2,), 'tuple', 0), ('credential_plan.GENERATED', (), 'set', 3),
        ('credential_plan.GENERATED', (3,), 'tuple', 0), ('credential_plan.GENERATED', (), 'set', 4), ('credential_plan.GENERATED', (4,), 'tuple', 0),
        ('credential_plan.GENERATED', (), 'set', 5), ('credential_plan.GENERATED', (5,), 'tuple', 0), ('credential_plan.GENERATED', (), 'set', 6),
        ('credential_plan.GENERATED', (6,), 'tuple', 0), ('credential_plan.GENERATED', (), 'set', 7), ('credential_plan.GENERATED', (), 'set', 8),
        ('credential_plan.GENERATED', (8,), 'tuple', 0), ('credential_plan.GENERATED', (), 'set', 9), ('credential_plan.GENERATED', (9,), 'tuple', 0),
        ('credential_plan.GENERATED', (), 'set', 10), ('credential_plan.GENERATED', (10,), 'tuple', 0),
        ('credential_plan.GENERATED', (11,), 'tuple', 0), ('credential_plan.DIRECT', (), 'dict', 0), ('credential_plan.DIRECT', (0, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (0, 1, 0), 'tuple', 0), ('credential_plan.DIRECT', (0, 1), 'tuple', 1), ('credential_plan.DIRECT', (), 'dict', 1),
        ('credential_plan.DIRECT', (), 'dict', 2), ('credential_plan.DIRECT', (2, 1), 'tuple', 0), ('credential_plan.DIRECT', (2, 1, 0), 'tuple', 0),
        ('credential_plan.DIRECT', (2, 1), 'tuple', 1), ('credential_plan.DIRECT', (), 'dict', 3), ('credential_plan.DIRECT', (), 'dict', 4),
        ('credential_plan.DIRECT', (5, 1), 'tuple', 0), ('credential_plan.DIRECT', (5, 1), 'tuple', 1),
        ('credential_plan.DIRECT', (5, 1, 2), 'tuple', 0), ('credential_plan.DIRECT', (5, 1), 'tuple', 3),
        ('credential_plan.DIRECT', (5, 1, 4), 'tuple', 0), ('credential_plan.DIRECT', (6, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (6, 1), 'tuple', 1), ('credential_plan.DIRECT', (6, 1), 'tuple', 3),
        ('credential_plan.DIRECT', (7, 1), 'tuple', 0), ('credential_plan.DIRECT', (7, 1), 'tuple', 1),
        ('credential_plan.DIRECT', (7, 1), 'tuple', 3), ('credential_plan.DIRECT', (8, 1), 'tuple', 0),
        ('credential_plan.DIRECT', (8, 1), 'tuple', 1), ('credential_plan.DIRECT', (8, 1), 'tuple', 2),
        ('credential_plan.DIRECT', (8, 1, 2), 'tuple', 0), ('credential_plan.DIRECT', (8, 1), 'tuple', 3),
        ('credential_plan.DIRECT', (8, 1, 3), 'tuple', 0), ('credential_plan.DIRECT', (8, 1, 4), 'tuple', 0),
        ('credential_plan.CALLERS', (), 'dict', 0), ('credential_plan.CALLERS', (), 'dict', 1), ('credential_plan.CALLERS', (), 'dict', 2),
        ('credential_plan.CALLERS', (2, 1, 0, 1), 'tuple', 0), ('credential_plan.CALLERS', (2, 1), 'dict', 1),
        ('credential_plan.LEDGER', (), 'dict', 0), ('credential_plan.LEDGER', (), 'dict', 1), ('credential_plan.LEDGER_MAP', (), 'tuple', 0),
        ('credential_plan.SINGLE', (), 'set', 0), ('credential_plan.SINGLE', (0,), 'tuple', 0), ('credential_plan.SINGLE', (0,), 'tuple', 1),]),
    'guard row|BUILDING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (2, 1), 'dict', 2),]),
    'guard row|BUILDING|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (2, 1), 'dict', 1),]),
    'guard row|DEPLOYING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (3, 1), 'dict', 2),]),
    'guard row|DEPLOYING|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (3, 1), 'dict', 1),]),
    'guard row|FAILED|never started': ('"CLEAN"', [
        ('sitting_runner.GUARD_TABLE', (9, 1), 'dict', 1),]),
    'guard row|INITIALIZING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (4, 1), 'dict', 2),]),
    'guard row|INITIALIZING|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (4, 1), 'dict', 1),]),
    'guard row|NEEDS_APPROVAL|never started': ('"CLEAN"', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 12), ('sitting_runner.GUARD_TABLE', (12, 1), 'dict', 1),]),
    'guard row|QUEUED|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (5, 1), 'dict', 2),]),
    'guard row|QUEUED|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (5, 1), 'dict', 1),]),
    'guard row|REMOVED|never started': ('"CLEAN"', [
        ('sitting_runner.GUARD_TABLE', (10, 1), 'dict', 1),]),
    'guard row|REMOVING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (7, 1), 'dict', 2),]),
    'guard row|REMOVING|config.load': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 7), ('sitting_runner.GUARD_TABLE', (7, 1), 'dict', 0),]),
    'guard row|REMOVING|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (7, 1), 'dict', 1),]),
    'guard row|SKIPPED|never started': ('"CLEAN"', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 11), ('sitting_runner.GUARD_TABLE', (11, 1), 'dict', 1),]),
    'guard row|SLEEPING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (1, 1), 'dict', 2),]),
    'guard row|SLEEPING|config.load': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 1), ('sitting_runner.GUARD_TABLE', (1, 1), 'dict', 0),]),
    'guard row|SUCCESS|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (0, 1), 'dict', 2),]),
    'guard row|WAITING|': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (6, 1), 'dict', 2),]),
    'guard row|WAITING|never started': ('"WAIT"', [
        ('sitting_runner.GUARD_TABLE', (6, 1), 'dict', 1),]),
    'guard|as it is': ('ok', [
        ('sitting_runner.GUARD_KINDS', (), 'dict', 0),]),
    'guard|deployment BUILDING': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 2), ('sitting_runner.GUARD_TABLE', (2, 1), 'dict', 0),]),
    'guard|deployment DEPLOYING': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 3), ('sitting_runner.GUARD_TABLE', (3, 1), 'dict', 0),]),
    'guard|deployment FAILED': ('ok', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 9), ('sitting_runner.GUARD_TABLE', (9, 1), 'dict', 0),]),
    'guard|deployment INITIALIZING': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 4), ('sitting_runner.GUARD_TABLE', (4, 1), 'dict', 0),]),
    'guard|deployment QUEUED': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 5), ('sitting_runner.GUARD_TABLE', (5, 1), 'dict', 0),]),
    'guard|deployment SUCCESS': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 0), ('sitting_runner.GUARD_TABLE', (0, 1), 'dict', 0),]),
    'guard|deployment WAITING': ('refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [
        ('sitting_runner.GUARD_TABLE', (), 'dict', 6), ('sitting_runner.GUARD_TABLE', (6, 1), 'dict', 0),]),
    'in the run directory|STOP': ('[["STOP"], false]', [
        ('sitting_runner.RUN_DIR_FIXED', (), 'set', 0),]),
    'in the run directory|manifest.json': ('[["manifest.json"], false]', [
        ('sitting_runner.RUN_DIR_FIXED', (), 'set', 1),]),
    'in the run directory|plan.json': ('[["plan.json"], false]', [
        ('sitting_runner.RUN_DIR_FIXED', (), 'set', 2),]),
    'in the run directory|writer-state.json': ('[["writer-state.json"], false]', [
        ('sitting_runner.RUN_DIR_FIXED', (), 'set', 3),]),
    'it is too late|ADMISSION_BASELINE_STALE': ('"ADMISSION_BASELINE_STALE:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 1),]),
    'it is too late|ADMISSION_CAPACITY_STALE': ('"ADMISSION_CAPACITY_STALE:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 2),]),
    'it is too late|BASELINE_STALE': ('"BASELINE_STALE:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 0),]),
    'it is too late|FIRST_DUE_IN_PAST': ('"FIRST_DUE_IN_PAST:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 3),]),
    'it is too late|FIRST_DUE_TOO_SOON': ('"FIRST_DUE_TOO_SOON:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 4),]),
    'it is too late|TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD': ('"TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD:AND_MORE"', [
        ('sitting_runner.TOO_LATE', (), 'tuple', 5),]),
    'latest full comparison|admission': ('2026-12-23 00:01:00+00:00', [
        ('sitting_runner.FULL_COMPARISON_STEPS', (), 'tuple', 0),]),
    'latest full comparison|sitting': ('2026-12-23 00:09:00+00:00', [
        ('sitting_runner.FULL_COMPARISON_STEPS', (), 'tuple', 1),]),
    'ledger-switch|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: compliance (CRASHED, which is no proof that ... 30e95379444c7fd969caaed2eb85695c1adeeb2569da59a749668a73c883eae5', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 6),]),
    'ledger-switch|ledger_switch|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 12), ('sitting_runner.EVIDENCE_KINDS', (12, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (12, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (12, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (12, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (12, 1), 'row', 4),]),
    'ledger-switch|ledger_switch|captured_at two hours old': ('refused:LEDGER_SWITCH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (12, 1, 2, 1), 'tuple', 0),]),
    'ledger-switch|ledger_switch|compliance_names_captured_at two hours old': ('refused:LEDGER_SWITCH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (12, 1, 2, 1), 'tuple', 1),]),
    'ledger-switch|ledger_switch|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 12),]),
    'legal tokens|without COMPLIANCE_LEGAL_CALLER_TOKEN': ('refused:COMPLIANCE_LEGAL_TOKENS_ABSENT', [
        ('sitting_runner.LEGAL_TOKENS', (), 'tuple', 1),]),
    'legal tokens|without COMPLIANCE_LEGAL_TOKEN': ('refused:COMPLIANCE_LEGAL_TOKENS_ABSENT', [
        ('sitting_runner.LEGAL_TOKENS', (), 'tuple', 0),]),
    'manifest|admission': ('ok', [
        ('sitting_runner.KINDS', (), 'tuple', 1),]),
    'manifest|admission without sitting1.dir_id': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.SITTING1_KEYS', (), 'set', 0),]),
    'manifest|admission without sitting1.head_seq': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.SITTING1_KEYS', (), 'set', 1),]),
    'manifest|admission without sitting1.head_sha256': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.SITTING1_KEYS', (), 'set', 2),]),
    'manifest|admission without sitting1.run_dir': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.SITTING1_KEYS', (), 'set', 3),]),
    'manifest|admission without sitting1.run_id': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.SITTING1_KEYS', (), 'set', 4),]),
    'manifest|without code': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 0),]),
    'manifest|without created_at': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 1),]),
    'manifest|without hmac': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 2),]),
    'manifest|without kind': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 3),]),
    'manifest|without plan_sha256': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 4),]),
    'manifest|without run_dir': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 5),]),
    'manifest|without run_dir_dev': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 6),]),
    'manifest|without run_dir_ino': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 7),]),
    'manifest|without run_id': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 8),]),
    'manifest|without schema': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 9),]),
    'manifest|without sitting1': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 10),]),
    'manifest|without target': ('refused:MANIFEST_SCHEMA', [
        ('sitting_runner.MANIFEST_KEYS', (), 'set', 11),]),
    'marks a guard|compliance_deployments': ('true', [
        ('sitting_runner._GUARD_MARKS', (), 'set', 0),]),
    'marks a guard|compliance_variable_names': ('true', [
        ('sitting_runner._GUARD_MARKS', (), 'set', 1),]),
    'marks a guard|railway_config_apply_used': ('true', [
        ('sitting_runner._GUARD_MARKS', (), 'set', 2),]),
    'marks a guard|staged_on_compliance': ('true', [
        ('sitting_runner._GUARD_MARKS', (), 'set', 3),]),
    'marks a guard|stopped_at': ('true', [
        ('sitting_runner._GUARD_MARKS', (), 'set', 4),]),
    'merge|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; same deployment as last seen: backup-trigger, compliance, coordinator, detection, finance, ledger, legal, observer, orch ... b01081b5e85a2fde8e3610cbbe27ed81744c757faff3c7974f4c5af9aa146fb9', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 1),]),
    'merge|production_readback|as it is': ('ok', [
        ('sitting_runner.STEPS', (3, 3, 1), 'tuple', 1), ('sitting_runner.BY_NAME', (3, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 8), ('sitting_runner.ATTEST_STEPS', (), 'tuple', 0),]),
    'merge|production_readback|services/detection/captured_at from the future': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (8, 1, 2, 1), 'tuple', 0),]),
    'merge|production_readback|services/detection/captured_at two hours old': ('refused:DEPLOYMENT_CREATED_AFTER_READBACK:detection', [
        ('sitting_runner.READBACK_FIELDS', (), 'set', 0), ('sitting_runner.READBACK_FIELDS', (), 'set', 1),
        ('sitting_runner.READBACK_FIELDS', (), 'set', 4), ('sitting_runner.READBACK_FIELDS', (), 'set', 5),
        ('sitting_runner.READBACK_FIELDS', (), 'set', 6),]),
    'merge|production_readback|services/detection/deployment_created_at two hours old': ('refused:DEPLOYMENT_CREATED_AT_CHANGED:detection', [
        ('sitting_runner.READBACK_FIELDS', (), 'set', 2),]),
    'merge|production_readback|services/detection|without deployment_id': ('refused:READBACK_SCHEMA:detection', [
        ('sitting_runner.READBACK_FIELDS', (), 'set', 3),]),
    'merge|production_readback|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 8),]),
    'merge|production_readback|what it says': ('["operator attested 8 checks (exactly the step\'s 8 named checks); merge commit is on main\'s first-parent line, its tree is exactly the pinned reviewed head\'s and its first parent\'s is not, and main\'s  ... d96cefebbbef637ca7e63668b7776216f800e934fd4487289c7ac7b81308d8bc', [
        ('sitting_runner.EVIDENCE_KINDS', (8, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (8, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (8, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (8, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (8, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (8, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (8, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (8, 1), 'row', 4),]),
    'merge|production_readback||wrong reviewed_head_commit': ('refused:MERGE_REVIEWED_HEAD_NOT_PLAN', [
        ('sitting_runner.STEPS', (3, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (3, 1, 3, 1), 'tuple', 0),]),
    'must run at|compliance-commission': ('[]', [
        ('sitting_runner.STEP_CHANGES', (3, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (3, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (3, 1), 'tuple', 2),]),
    'must run at|control-activation': ('[]', [
        ('sitting_runner.STEP_CHANGES', (12, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (12, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (12, 1), 'tuple', 2),]),
    'must run at|ledger-switch': ('[]', [
        ('sitting_runner.STEP_CHANGES', (4, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (4, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (4, 1), 'tuple', 2),]),
    'must run at|owner-activation:compliance': ('[]', [
        ('sitting_runner.STEP_CHANGES', (9, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (9, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (9, 1), 'tuple', 2),]),
    'must run at|owner-activation:finance': ('[]', [
        ('sitting_runner.STEP_CHANGES', (10, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (10, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (10, 1), 'tuple', 2),]),
    'must run at|owner-activation:ledger': ('[]', [
        ('sitting_runner.STEP_CHANGES', (7, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (7, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (7, 1), 'tuple', 2),]),
    'must run at|owner-activation:legal': ('[]', [
        ('sitting_runner.STEP_CHANGES', (8, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (8, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (8, 1), 'tuple', 2),]),
    'must run at|owner-activation:seo': ('[]', [
        ('sitting_runner.STEP_CHANGES', (11, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (11, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (11, 1), 'tuple', 2),]),
    'must run at|owner-limits': ('[]', [
        ('sitting_runner.STEP_CHANGES', (6, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (6, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (6, 1), 'tuple', 2),]),
    'must run at|portal': ('[]', [
        ('sitting_runner.STEP_CHANGES', (15, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (15, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (15, 1), 'tuple', 2),]),
    'must run at|production-branch-repoint': ('[]', [
        ('sitting_runner.STEP_CHANGES', (0, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (0, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (0, 1), 'tuple', 2),]),
    'must run at|schedule-activation': ('[]', [
        ('sitting_runner.STEP_CHANGES', (14, 1), 'tuple', 0), ('sitting_runner.STEP_CHANGES', (14, 1), 'tuple', 1),
        ('sitting_runner.STEP_CHANGES', (14, 1), 'tuple', 2),]),
    'named in text|captured_at': ('false', [
        ('sitting_runner.PLACED', (), 'dict', 0), ('sitting_runner.PLACED', (), 'dict', 1),]),
    'needs|sitting backup-proof': ('["schedule-activation"]', [
        ('sitting_runner.STEPS', (20,), 'dict', 2), ('sitting_runner.BY_NAME', (20, 1), 'dict', 2),]),
    'needs|sitting baseline': ('[]', [
        ('sitting_runner.STEPS', (0,), 'dict', 2), ('sitting_runner.BY_NAME', (0, 1), 'dict', 2),]),
    'needs|sitting closed-configuration': ('["new-resources"]', [
        ('sitting_runner.STEPS', (5,), 'dict', 2), ('sitting_runner.BY_NAME', (5, 1), 'dict', 2),]),
    'needs|sitting crash-notification': ('["control-activation"]', [
        ('sitting_runner.STEPS', (18,), 'dict', 2), ('sitting_runner.BY_NAME', (18, 1), 'dict', 2),]),
    'needs|sitting decisions': ('["baseline"]', [
        ('sitting_runner.STEPS', (1,), 'dict', 2), ('sitting_runner.BY_NAME', (1, 1), 'dict', 2),]),
    'needs|sitting owner-activation:ledger': ('["owner-limits"]', [
        ('sitting_runner.STEPS', (12,), 'dict', 2), ('sitting_runner.BY_NAME', (12, 1), 'dict', 2),]),
    'needs|sitting portal': ('["schedule-removal"]', [
        ('sitting_runner.STEPS', (22,), 'dict', 2), ('sitting_runner.BY_NAME', (22, 1), 'dict', 2),]),
    'needs|sitting schedule-activation': ('["crash-notification"]', [
        ('sitting_runner.STEPS', (19,), 'dict', 2), ('sitting_runner.BY_NAME', (19, 1), 'dict', 2),]),
    'needs|sitting schedule-removal': ('["backup-proof"]', [
        ('sitting_runner.STEPS', (21,), 'dict', 2), ('sitting_runner.BY_NAME', (21, 1), 'dict', 2),]),
    'needs|sitting secret-commit': ('["secret-provision"]', [
        ('sitting_runner.STEPS', (7,), 'dict', 2), ('sitting_runner.BY_NAME', (7, 1), 'dict', 2),]),
    'new-resources|adopt|as it is': ('ok', [
        ('sitting_runner.EMPTY_DOMAINS', (), 'dict', 0), ('sitting_runner.EMPTY_DOMAINS', (), 'dict', 1),
        ('sitting_runner.EXPECTED_STEPS', (), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 1),
        ('freeze_plan.CONFIG_KEYS', (), 'tuple', 0), ('freeze_plan.CONFIG_KEYS', (0,), 'set', 1), ('freeze_plan.CONFIG_KEYS', (0,), 'set', 2),
        ('freeze_plan.CONFIG_KEYS', (), 'tuple', 1), ('freeze_plan.PLATFORM_DEPLOY_KEYS', (), 'set', 0),
        ('freeze_plan.PLATFORM_DEPLOY_KEYS', (), 'set', 1), ('freeze_plan.PLATFORM_DEPLOY_KEYS', (), 'set', 2),
        ('freeze_plan.PLATFORM_DEPLOY_KEYS', (), 'set', 3),]),
    'new-resources|adopt|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 1),]),
    'new-resources|adopt|what it says': ('["adopted 5 services and 3 volumes; against the plan\'s state after the repoint: equal in every compared field. compared: service.source (12), service.build (12), service.deploy (12), service.variableN ... 9afba532ec2a25c417d02301e0ea3144266cd395e1a97bafdc04d919274a87ec', [
        ('sitting_runner.EVIDENCE_KINDS', (1, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (1, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (1, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (1, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (1, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (1, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (1, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (1, 1), 'row', 4),
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 2), ('freeze_plan.NEW', (), 'tuple', 1), ('freeze_plan.NEW', (), 'tuple', 2),]),
    'no decision can allow|backup-trigger deploy:startCommand': ('true', [
        ('freeze_plan.ADMIN_ROLES', (), 'tuple', 2),]),
    'no decision can allow|coordinator deploy:startCommand': ('true', [
        ('freeze_plan.ADMIN_ROLES', (), 'tuple', 0),]),
    'no decision can allow|environment id': ('false', [
        ('freeze_plan.ADMISSION_NEVER', (), 'dict', 1),]),
    'no decision can allow|environment isEphemeral': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (1, 1), 'tuple', 0),]),
    'no decision can allow|observer deploy:startCommand': ('true', [
        ('freeze_plan.ADMIN_ROLES', (), 'tuple', 1), ('freeze_plan.ADMISSION_NEVER', (), 'dict', 2), ('freeze_plan.ADMISSION_NEVER', (), 'dict', 3),
        ('freeze_plan.ADMISSION_NEVER', (3, 1), 'tuple', 0),]),
    'no decision can allow|seo mounts': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (2, 1), 'tuple', 0),]),
    'no decision can allow|volume:legal id': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (), 'dict', 0), ('freeze_plan.ADMISSION_NEVER', (0, 1), 'tuple', 0),]),
    'no decision can allow|volume:legal mountPath': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (0, 1), 'tuple', 2),]),
    'no decision can allow|volume:legal region': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (0, 1), 'tuple', 4),]),
    'no decision can allow|volume:legal serviceId': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (0, 1), 'tuple', 1),]),
    'no decision can allow|volume:legal sizeMB': ('true', [
        ('freeze_plan.ADMISSION_NEVER', (0, 1), 'tuple', 3),]),
    'one time|sitting compliance-commission': ('refused:ONE_TIME_STEP_ALREADY_STARTED', [
        ('sitting_runner.ONE_TIME_STEPS', (), 'tuple', 1),]),
    'one time|sitting secret-provision': ('refused:ONE_TIME_STEP_ALREADY_STARTED', [
        ('sitting_runner.ONE_TIME_STEPS', (), 'tuple', 0),]),
    'order|admission admission after all before it': ('ok', [
        ('sitting_runner.ADMISSION_RUN_STEPS', (), 'tuple', 3),]),
    'order|admission baseline after all before it': ('CRASH:KeyError', [
        ('sitting_runner.ADMISSION_RUN_STEPS', (), 'tuple', 0),]),
    'order|admission capacity after all before it': ('ok', [
        ('sitting_runner.ADMISSION_RUN_STEPS', (), 'tuple', 2),]),
    'order|admission decisions after all before it': ('refused:PLAN_REVIEWED_HEAD_NOT_FOR_ADMISSION', [
        ('sitting_runner.ADMISSION_RUN_STEPS', (), 'tuple', 1),]),
    'order|sitting decisions after all before it': ('ok', [
        ('sitting_runner.CLOCK_RULES', (), 'dict', 0), ('sitting_runner.CLOCK_RULES', (0, 1), 'dict', 1),
        ('sitting_runner.CLOCK_RULES', (0, 1), 'dict', 2), ('sitting_runner.CLOCK_RULES', (0, 1), 'dict', 3),]),
    'order|sitting secret-provision after all before it': ('ok', [
        ('sitting_runner.STEP_MINUTES', (), 'dict', 0), ('sitting_runner.STEP_MINUTES', (), 'dict', 1),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 2), ('sitting_runner.STEP_MINUTES', (), 'dict', 3),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 4), ('sitting_runner.STEP_MINUTES', (), 'dict', 5),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 6), ('sitting_runner.STEP_MINUTES', (), 'dict', 7),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 8), ('sitting_runner.STEP_MINUTES', (), 'dict', 9),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 10), ('sitting_runner.STEP_MINUTES', (), 'dict', 11),
        ('sitting_runner.STEP_MINUTES', (), 'dict', 12), ('sitting_runner.STEP_MINUTES', (), 'dict', 13),]),
    'owner-activation:compliance|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: compliance (SUCCESS); redeployed since owne ... 2f513c22b059fed6c18f0760590212d95b03cd9f24acf6ad71318ed1c99d8db0', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 11),]),
    'owner-activation:compliance|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 6), ('sitting_runner.STAGED_EXTRA', (), 'dict', 4),
        ('sitting_runner.STAGED_EXTRA', (4, 1), 'set', 0),]),
    'owner-activation:compliance|staged|captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.HEALTH_STEPS', (), 'tuple', 3),]),
    'owner-activation:finance|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: finance (SUCCESS); redeployed since owner-a ... 0f3e7e75a7404bc8a46cb58e31811970d5b743ed82c0b45972044977554056ec', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 12), ('sitting_runner.CANNOT_RUN', (1, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (1, 1), 'tuple', 1), ('sitting_runner.CANNOT_RUN', (2, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (2, 1), 'tuple', 1),]),
    'owner-activation:finance|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 7), ('sitting_runner.STAGED_EXTRA', (), 'dict', 5),
        ('sitting_runner.STAGED_EXTRA', (5, 1), 'set', 0),]),
    'owner-activation:finance|staged|captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.HEALTH_STEPS', (), 'tuple', 4),]),
    'owner-activation:ledger|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: ledger (SUCCESS); redeployed since owner-li ... d76aa217eb87bdc71dbdbb33f874005df57c799f8c62fd261db4c31d38464882', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 9),]),
    'owner-activation:ledger|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 4), ('sitting_runner.LOG_ROW', (), 'set', 0), ('sitting_runner.LOG_ROW', (), 'set', 1),
        ('sitting_runner.LOG_ROW', (), 'set', 2), ('sitting_runner.LOG_ROW', (), 'set', 3), ('sitting_runner.SHUT_AND_NEW', (), 'tuple', 0),
        ('sitting_runner.STAGED_EXTRA', (), 'dict', 2), ('sitting_runner.STAGED_EXTRA', (2, 1), 'set', 0),]),
    'owner-activation:ledger|staged|captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.HEALTH_STEPS', (), 'tuple', 1),]),
    'owner-activation:ledger|staged|supervisor_logs/ledger/captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (9, 1, 2, 1), 'tuple', 1),]),
    'owner-activation:ledger|staged|what it says': ('["staged/committed services: ledger; the log of its supervisor says CLOSED, not fenced, NEW: it runs and is shut, its application has not started yet (boot 8d7167dd47a5a879358c22a4e3ad76c4, recorded); ... c28b42819ec56baf75fa9d09ec6eba96f3243e9729b89656c746916146499c60', [
        ('sitting_runner.LOG_BEGINS', (), 'dict', 0), ('sitting_runner.LOG_FIELDS', (), 'dict', 0), ('sitting_runner.LOG_FIELDS', (0, 1), 'tuple', 0),
        ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 0), ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 1),
        ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 2), ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 3),
        ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 4), ('sitting_runner.LOG_FIELDS', (0, 1, 0), 'set', 5),]),
    'owner-activation:legal|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: legal (SUCCESS); redeployed since owner-act ... 4babec9fb1773b244be8d160c38280299bd08ae7963ff3b1db63724bb6932f28', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 10), ('sitting_runner.CANNOT_RUN', (0, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (0, 1), 'tuple', 1), ('sitting_runner.CANNOT_RUN', (), 'dict', 3),
        ('sitting_runner.CANNOT_RUN', (3, 1), 'tuple', 0), ('sitting_runner.CANNOT_RUN', (3, 1), 'tuple', 1),]),
    'owner-activation:legal|staged|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 5), ('sitting_runner.STAGED_EXTRA', (), 'dict', 3),
        ('sitting_runner.STAGED_EXTRA', (3, 1), 'set', 0),]),
    'owner-activation:legal|staged|captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.HEALTH_STEPS', (), 'tuple', 2),]),
    'owner-activation:seo|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: seo (SUCCESS); redeployed since owner-activ ... ebe3d456c92ec2957061f7242495a2637dace8d1adb0ab26649c95096c799063', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 13),]),
    'owner-activation:seo|seo_activation|as it is': ('ok', [
        ('sitting_runner.OWNER_LOG_KEYS', (), 'set', 0), ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 8),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 10), ('sitting_runner.EVIDENCE_KINDS', (10, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (10, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (10, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (10, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (10, 1), 'row', 4),]),
    'owner-activation:seo|seo_activation|captured_at from the future': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (10, 1, 2, 1), 'tuple', 0),]),
    'owner-activation:seo|seo_activation|step not named': ('refused:STAGED_SCHEMA', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 10),]),
    'owner-activation:seo|seo_activation|supervisor_logs/seo/captured_at two hours old': ('refused:HEALTH_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (10, 1, 2, 1), 'tuple', 1),]),
    'owner-activation:seo|seo_activation|what it says': ('["staged/committed services: seo; the log of its supervisor says CLOSED, not fenced, NEW: it runs and is shut, its application has not started yet (boot fdee44e60dd42294c45dde89c581866f, recorded); NO ... 3006f0f535770ddbb21d6112b6323b823200f38a7158da6e7a116fb34e80fedf', [
        ('sitting_runner.EVIDENCE_KINDS', (10, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (10, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (10, 1, 0, 1, 0), 'tuple', 1),]),
    'owner-limits|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: finance (SUCCESS), ledger (SUCCESS), legal  ... 09377a03d661b10b3c957e752c06c74b1f9ea581d6dd136efed272d56412741d', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 8),]),
    'portal|attest|as it is': ('ok', [
        ('sitting_runner.STEPS', (22, 3, 1), 'tuple', 0), ('sitting_runner.STEPS', (22, 3, 1), 'tuple', 1),
        ('sitting_runner.BY_NAME', (22, 1, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (22, 1, 3, 1), 'tuple', 1),
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 10), ('sitting_runner.ATTEST_STEPS', (), 'tuple', 3),]),
    'portal|attest|what it says': ('["operator attested 7 checks (exactly the step\'s 7 named checks); committed at <t> by the operator\'s clock; source: the operator\'s statement only: the runner checks that exactly this step\'s named checks are listed, not that they are true", {"committed_at": "<t>"}]', [
        ('sitting_runner.EVIDENCE_KINDS', (23, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (23, 1), 'row', 4),]),
    'portal|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: client-portal (SUCCESS); same deployment as ... e74a91f786240e666b868307353a4a09e1c260af21d91c24bb28d4a2ed22bfba', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 17), ('sitting_runner.CANNOT_RUN', (7, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (7, 1), 'tuple', 1),]),
    'production-branch-repoint|close_export|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 21),]),
    'production-branch-repoint|close_export|step not named': ('refused:CLOSE_EXPORT_STEP_NOT_BEGUN', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 21),]),
    'production-branch-repoint|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: detection (SUCCESS), ledger (SUCCESS), orch ... 34888192a128c86868689011a077c5503ebe63352e4856a46b016b1eb9d0c0bf', [
        ('sitting_runner.EVIDENCE_KINDS', (21, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (21, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (21, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (21, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (21, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (21, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (21, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (21, 1), 'row', 4),
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 0),]),
    'production-branch-repoint|images_before|as it is': ('ok', [
        ('sitting_runner.DEPLOYMENT_ROW', (), 'set', 0), ('sitting_runner.DEPLOYMENT_ROW', (), 'set', 1),
        ('sitting_runner.DEPLOYMENT_ROW', (), 'set', 2), ('sitting_runner.DEPLOYMENT_ROW', (), 'set', 3),
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 6),]),
    'production-branch-repoint|images_before|captured_at from the future': ('refused:IMAGES_BEFORE_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (6, 1, 2, 1), 'tuple', 0),]),
    'production-branch-repoint|images_before|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 6),]),
    'production-branch-repoint|images_before|what it says': ('["images before the repoint, as claimed: detection <sha>, ledger <sha>, orchestrator <sha>, stripe-gateway <sha>; LEDGER_LOG_PATH /data/ledger/ledger.jsonl, as ledger-switch sets it; source: the opera ... dca4c4d094acd4153e955db2801a50467b809ec2c255850a911613a53f34db8c', [
        ('sitting_runner.EVIDENCE_KINDS', (6, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (6, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (6, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (6, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (6, 1), 'row', 4), ('sitting_runner.CLAIMED', (), 'tuple', 0), ('sitting_runner.CLAIMED', (), 'tuple', 1),
        ('sitting_runner.CLAIMED', (), 'tuple', 2),]),
    'production-branch-repoint|repoint|as it is': ('ok', [
        ('sitting_runner.LEDGER_FIELDS', (), 'set', 0), ('sitting_runner.LEDGER_FIELDS', (), 'set', 1),
        ('sitting_runner.LEDGER_FIELDS', (), 'set', 2), ('sitting_runner.LEDGER_FIELDS', (), 'set', 3),
        ('sitting_runner.LEDGER_FIELDS', (), 'set', 4), ('sitting_runner.LEDGER_FIELDS', (), 'set', 5),
        ('sitting_runner.LEDGER_FIELDS', (), 'set', 6), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 7),]),
    'production-branch-repoint|repoint|captured_at from the future': ('refused:REPOINT_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (7, 1, 2, 1), 'tuple', 0),]),
    'production-branch-repoint|repoint|services/detection/deployment_created_at two hours old': ('refused:DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:detection', [
        ('sitting_runner.REPOINT_FIELDS', (), 'set', 0), ('sitting_runner.REPOINT_FIELDS', (), 'set', 1),
        ('sitting_runner.REPOINT_FIELDS', (), 'set', 2), ('sitting_runner.REPOINT_FIELDS', (), 'set', 3),
        ('sitting_runner.REPOINT_FIELDS', (), 'set', 4), ('sitting_runner.REPOINT_FIELDS', (), 'set', 5),
        ('sitting_runner.REPOINT_FIELDS', (), 'set', 6), ('sitting_runner.REPOINT_FIELDS', (), 'set', 7),
        ('phase_templates.REPO_SOURCED', (), 'tuple', 0),]),
    'production-branch-repoint|repoint|services/ledger/deployment_created_at two hours old': ('refused:DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:ledger', [
        ('phase_templates.REPO_SOURCED', (), 'tuple', 1),]),
    'production-branch-repoint|repoint|services/orchestrator/deployment_created_at two hours old': ('refused:DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:orchestrator', [
        ('phase_templates.REPO_SOURCED', (), 'tuple', 2),]),
    'production-branch-repoint|repoint|services/stripe-gateway/deployment_created_at two hours old': ('refused:DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:stripe-gateway', [
        ('phase_templates.REPO_SOURCED', (), 'tuple', 3),]),
    'production-branch-repoint|repoint|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 7),]),
    'production-branch-repoint|repoint|what it says': ('["repointed to production@569b029, per service the same image as the deployment that ran when the file of the begin was read: detection <sha>, ledger <sha>, orchestrator <sha>, stripe-gateway <sha>; L ... 40827b3e44f4af46022f50bb23c065955f60fdc789c7cfbba797fbde64b792c1', [
        ('sitting_runner.EVIDENCE_KINDS', (7, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (7, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (7, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (7, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (7, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (7, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (7, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (7, 1), 'row', 4),]),
    'read by pairs|double': ('["a", "stopped_at"]', [
        ('sitting_runner.QUOTED', (), 'dict', 0),]),
    'read by pairs|single': ('["a", "stopped_at"]', [
        ('sitting_runner.QUOTED', (), 'dict', 1),]),
    'record|admission admission': ('ok', [
        ('sitting_runner.KIND_STEPS', (1, 1), 'tuple', 3),]),
    'record|admission baseline': ('ok', [
        ('sitting_runner.KIND_STEPS', (), 'dict', 1), ('sitting_runner.KIND_STEPS', (1, 1), 'tuple', 0),]),
    'record|admission capacity': ('ok', [
        ('sitting_runner.KIND_STEPS', (1, 1), 'tuple', 2),]),
    'record|admission decisions': ('ok', [
        ('sitting_runner.KIND_STEPS', (1, 1), 'tuple', 1),]),
    'record|sitting backup-proof': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 20),]),
    'record|sitting baseline': ('ok', [
        ('sitting_runner.KIND_STEPS', (), 'dict', 0), ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 0),]),
    'record|sitting capacity': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 23),]),
    'record|sitting closed-configuration': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 5),]),
    'record|sitting compliance-commission': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 8),]),
    'record|sitting control-activation': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 17),]),
    'record|sitting crash-notification': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 18),]),
    'record|sitting decisions': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 1),]),
    'record|sitting ledger-switch': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 9),]),
    'record|sitting merge': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 3),]),
    'record|sitting new-resources': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 4),]),
    'record|sitting owner-activation:compliance': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 14),]),
    'record|sitting owner-activation:finance': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 15),]),
    'record|sitting owner-activation:ledger': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 12),]),
    'record|sitting owner-activation:legal': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 13),]),
    'record|sitting owner-activation:seo': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 16),]),
    'record|sitting owner-limits': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 11),]),
    'record|sitting portal': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 22),]),
    'record|sitting production-branch-repoint': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 2),]),
    'record|sitting routing': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 10),]),
    'record|sitting schedule-activation': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 19),]),
    'record|sitting schedule-removal': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 21),]),
    'record|sitting secret-commit': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 7),]),
    'record|sitting secret-provision': ('ok', [
        ('sitting_runner.KIND_STEPS', (0, 1), 'tuple', 6),]),
    'record|status FAIL': ('ok', [
        ('sitting_runner.RECORD_STATUSES', (), 'tuple', 2),]),
    'record|status PASS': ('ok', [
        ('sitting_runner.RECORD_STATUSES', (), 'tuple', 1),]),
    'record|status STOP': ('ok', [
        ('sitting_runner.RECORD_STATUSES', (), 'tuple', 3),]),
    'record|status UNKNOWN': ('ok', [
        ('sitting_runner.RECORD_STATUSES', (), 'tuple', 0),]),
    'record|without at': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 0),]),
    'record|without code_sha256': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 1),]),
    'record|without evidence_sha256': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 2),]),
    'record|without facts': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 3),]),
    'record|without hmac': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 4),]),
    'record|without note': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 5),]),
    'record|without plan_sha256': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 6),]),
    'record|without prev_record_sha256': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 7),]),
    'record|without run_id': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 8),]),
    'record|without schema': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 9),]),
    'record|without seq': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 10),]),
    'record|without status': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 11),]),
    'record|without step': ('refused:RECORD_SCHEMA', [
        ('sitting_runner.RECORD_KEYS', (), 'set', 12),]),
    'refused after a record landed|PASS': ('["PASS_COMMITTED_THEN_X", [["what_came_after"], ["the_step_is_closed"]]]', [
        ('sitting_runner.LANDED', (), 'dict', 0), ('sitting_runner.SEE_CLOSED', (), 'dict', 0),]),
    'refused after a record landed|UNKNOWN': ('["STEP_IS_BEGUN_THEN_X", [["what_came_after"], ["the_step_is_begun"]]]', [
        ('sitting_runner.LANDED', (), 'dict', 1), ('sitting_runner.SEE_STATUS', (), 'dict', 0),]),
    'registry marker|without n': ('refused:EVIDENCE_REGISTRY_BROKEN', [
        ('sitting_runner.MARKER_KEYS', (), 'set', 0),]),
    'registry marker|without prev': ('refused:EVIDENCE_REGISTRY_BROKEN', [
        ('sitting_runner.MARKER_KEYS', (), 'set', 1),]),
    'registry marker|without run_id': ('refused:EVIDENCE_REGISTRY_BROKEN', [
        ('sitting_runner.MARKER_KEYS', (), 'set', 2),]),
    'registry marker|without step': ('refused:EVIDENCE_REGISTRY_BROKEN', [
        ('sitting_runner.MARKER_KEYS', (), 'set', 3),]),
    'registry says|EVIDENCE_MARKER_BAD_CHARACTER': ('refused:EVIDENCE_MARKER_BAD_CHARACTER|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 14),]),
    'registry says|EVIDENCE_MARKER_DUPLICATE_KEY': ('refused:EVIDENCE_MARKER_DUPLICATE_KEY|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 10),]),
    'registry says|EVIDENCE_MARKER_MALFORMED': ('refused:EVIDENCE_MARKER_MALFORMED|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 9),]),
    'registry says|EVIDENCE_MARKER_NON_FINITE_NUMBER': ('refused:EVIDENCE_MARKER_NON_FINITE_NUMBER|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 11),]),
    'registry says|EVIDENCE_MARKER_NOT_AN_OBJECT': ('refused:EVIDENCE_MARKER_NOT_AN_OBJECT|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 12),]),
    'registry says|EVIDENCE_MARKER_NOT_A_REGULAR_FILE': ('refused:EVIDENCE_MARKER_NOT_A_REGULAR_FILE|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 6),]),
    'registry says|EVIDENCE_MARKER_NOT_UTF8': ('refused:EVIDENCE_MARKER_NOT_UTF8|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 8),]),
    'registry says|EVIDENCE_MARKER_TOO_LARGE': ('refused:EVIDENCE_MARKER_TOO_LARGE|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 7),]),
    'registry says|EVIDENCE_MARKER_TOO_MANY_VALUES': ('refused:EVIDENCE_MARKER_TOO_MANY_VALUES|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 13),]),
    'registry says|EVIDENCE_REGISTRY': ('refused:EVIDENCE_REGISTRY|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 0),]),
    'registry says|EVIDENCE_REGISTRY_ANCHOR_INVALID': ('refused:EVIDENCE_REGISTRY_ANCHOR_INVALID|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 4),]),
    'registry says|EVIDENCE_REGISTRY_BROKEN': ('refused:EVIDENCE_REGISTRY_BROKEN|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 1),]),
    'registry says|EVIDENCE_REGISTRY_MISSING': ('refused:EVIDENCE_REGISTRY_MISSING|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 2),]),
    'registry says|EVIDENCE_REGISTRY_UNANCHORED': ('refused:EVIDENCE_REGISTRY_UNANCHORED|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 3),]),
    'registry says|JSON_TOO_DEEP': ('refused:JSON_TOO_DEEP|says what to do:True', [
        ('sitting_runner.REGISTRY_DAMAGE', (), 'tuple', 5),]),
    'rehearsal|a good plan': ('["baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration", "secret-provision", "secret-commit", "compliance-commission", "ledger-switch", "routing", "owner-limits", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance", "owner-activation:finance", "owner-activation:seo", "control-activation", "crash-notification", "schedule-activation", "backup-proof", "schedule-removal", "portal", "capacity"]', [
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 0), ('sitting_runner.SITTING_STEPS', (), 'tuple', 1),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 2), ('sitting_runner.SITTING_STEPS', (), 'tuple', 3),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 4), ('sitting_runner.SITTING_STEPS', (), 'tuple', 5),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 6), ('sitting_runner.SITTING_STEPS', (), 'tuple', 7),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 8), ('sitting_runner.SITTING_STEPS', (), 'tuple', 9),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 10), ('sitting_runner.SITTING_STEPS', (), 'tuple', 11),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 12), ('sitting_runner.SITTING_STEPS', (), 'tuple', 13),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 14), ('sitting_runner.SITTING_STEPS', (), 'tuple', 15),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 16), ('sitting_runner.SITTING_STEPS', (), 'tuple', 17),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 18), ('sitting_runner.SITTING_STEPS', (), 'tuple', 19),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 20), ('sitting_runner.SITTING_STEPS', (), 'tuple', 21),
        ('sitting_runner.SITTING_STEPS', (), 'tuple', 22), ('sitting_runner.SITTING_STEPS', (), 'tuple', 23),
        ('provision_operator.AUTHORIZED_TARGET', (), 'dict', 0), ('provision_operator.AUTHORIZED_TARGET', (), 'dict', 1),
        ('provision_operator.AUTHORIZED_TARGET', (), 'dict', 2), ('provision_operator.AUTHORIZED_TARGET', (), 'dict', 3),]),
    'routing|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: compliance (CRASHED, which is no proof that ... 15f46c640e99236a1b93b0e1c2ee18b852718913953787f7dce2c1501b834965', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 7),]),
    'routing|routing|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 3), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 13),
        ('sitting_runner.ROUTING_REDEPLOYED', (), 'tuple', 0), ('sitting_runner.LEDGER_READBACK_FIELDS', (), 'set', 0),]),
    'routing|routing|captured_at two hours old': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (13, 1, 2, 1), 'tuple', 0),]),
    'routing|routing|services/detection/captured_at from the future': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (13, 1, 2, 1), 'tuple', 1),]),
    'routing|routing|services/detection/deployment_created_at two hours old': ('refused:DEPLOYMENT_NOT_AFTER_BEGIN:detection', [
        ('sitting_runner.LEDGER_READBACK_FIELDS', (), 'set', 1),]),
    'routing|routing|services/detection|without deployment_id': ('refused:READBACK_SCHEMA:detection', [
        ('sitting_runner.LEDGER_READBACK_FIELDS', (), 'set', 2),]),
    'routing|routing|services/detection|without image_sha256': ('refused:READBACK_SCHEMA:detection', [
        ('sitting_runner.LEDGER_READBACK_FIELDS', (), 'set', 3),]),
    'routing|routing|services/detection|without source_repo': ('refused:READBACK_SCHEMA:detection', [
        ('sitting_runner.LEDGER_READBACK_FIELDS', (), 'set', 4),]),
    'routing|routing|services/orchestrator/deployment_created_at two hours old': ('refused:DEPLOYMENT_NOT_AFTER_BEGIN:orchestrator', [
        ('sitting_runner.ROUTING_REDEPLOYED', (), 'tuple', 1), ('credential_plan.URLS', (), 'dict', 2), ('credential_plan.URLS', (), 'dict', 6),
        ('credential_plan.URLS', (), 'dict', 8),]),
    'routing|routing|services/stripe-gateway/deployment_created_at two hours old': ('refused:DEPLOYMENT_NOT_AFTER_BEGIN:stripe-gateway', [
        ('sitting_runner.ROUTING_REDEPLOYED', (), 'tuple', 2),]),
    'routing|routing|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 13),]),
    'routing|routing|what it says': ('["staged/committed services: compliance,detection,finance,legal,orchestrator,seo,stripe-gateway; detection,orchestrator,stripe-gateway read back production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a (fr ... 265c34145d465c6f451dbca799ffbd2aee09df8ac47273cec1c44923b0db7cbf', [
        ('sitting_runner.EVIDENCE_KINDS', (13, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (13, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (13, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (13, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (13, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (13, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (13, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (13, 1), 'row', 4),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 5), ('sitting_runner.STEP_CHANGES', (5, 1), 'tuple', 0),
        ('sitting_runner.STEP_CHANGES', (5, 1), 'tuple', 1), ('sitting_runner.STEP_CHANGES', (5, 1), 'tuple', 2),
        ('sitting_runner.STEP_CHANGES', (5, 1, 2), 'tuple', 0),]),
    'schedule-activation|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: backup-trigger (SUCCESS); a trigger that is ... 2f66299521af89fe524503fd04622ed23163f09cc0d0fdf8cc5777f61a68175d', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 16), ('sitting_runner.CANNOT_RUN', (6, 1), 'tuple', 0),
        ('sitting_runner.CANNOT_RUN', (6, 1), 'tuple', 1),]),
    'schedule-activation|schedule|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 16), ('sitting_runner.EVIDENCE_KINDS', (16, 1), 'row', 0),
        ('sitting_runner.EVIDENCE_KINDS', (16, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (16, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (16, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (16, 1), 'row', 4),
        ('sitting_runner.SCHEDULE_KEYS', (), 'set', 0), ('sitting_runner.SCHEDULE_KEYS', (), 'set', 1),
        ('sitting_runner.SCHEDULE_KEYS', (), 'set', 2), ('sitting_runner.SCHEDULE_KEYS', (), 'set', 3), ('sitting_runner.TRIGGER_RUNS', (), 'set', 0),
        ('sitting_runner.TRIGGER_RUNS', (), 'set', 1), ('sitting_runner.TRIGGER_RUNS', (), 'set', 2), ('sitting_runner.TRIGGER_RUNS', (), 'set', 3),]),
    'schedule-activation|schedule|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 16),]),
    'schedule-activation|schedule|supervisor_logs/coordinator/captured_at two hours old': ('refused:SCHEDULE_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (16, 1, 2, 1), 'tuple', 2),]),
    'schedule-activation|schedule|trigger_runs/captured_at from the future': ('refused:SCHEDULE_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (16, 1, 2, 1), 'tuple', 1),]),
    'schedule-activation|schedule|what it says': ('["schedule read back; first due equals the value recorded at closed-configuration (D12); deployed after that readback, and its page shows the plan\'s start command; the log of the coordinator, read aft ... f4b60cb043209a30379fb1f215a2af888d413dbc1a777ec48679702fdccdc466', [
        ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1, 0), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1, 0), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1, 1), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (16, 1, 0, 1, 1), 'tuple', 1),]),
    'schedule-removal|attest|as it is': ('ok', [
        ('sitting_runner.STEPS', (21, 3, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (21, 1, 3, 1), 'tuple', 0),
        ('sitting_runner.ATTEST_STEPS', (), 'tuple', 2),]),
    'secret-commit|close_export|what it says': ('["production export of this close: fresh, on the plan\'s target, nothing staged; in the export of this close, deployed by this step and as it must stand now: backup-trigger (SUCCESS), compliance (CRASH ... efe7111c79277a0480f6d7569c3f776161fb7c6e26923d10658c17a4923f88db', [
        ('sitting_runner.NEW_DEPLOYMENT', (), 'dict', 4),]),
    'secret-commit|compliance_guard|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 18), ('sitting_runner.GUARD_TABLE', (), 'dict', 8), ('sitting_runner.GUARD_ROW', (), 'set', 0),
        ('sitting_runner.GUARD_ROW', (), 'set', 1),]),
    'secret-commit|compliance_guard|captured_at two hours old': ('refused:GUARD_NOT_FRESH', [
        ('sitting_runner.GUARD_KEYS', (), 'set', 0), ('sitting_runner.GUARD_KEYS', (), 'set', 1), ('sitting_runner.GUARD_KEYS', (), 'set', 2),
        ('sitting_runner.GUARD_KEYS', (), 'set', 3), ('sitting_runner.EVIDENCE_KINDS', (18, 1, 2, 1), 'tuple', 0),]),
    'secret-commit|compliance_guard|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 18),]),
    'secret-commit|compliance_guard|what it says': ('["compliance guard: 2 deployment(s), each stopped at config.load; Legal triple incomplete; no config apply; source: the operator\'s readback; the runner checks its form, names, flags and capture time, it does not read Railway itself", null]', [
        ('sitting_runner.EVIDENCE_KINDS', (18, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (18, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (18, 1), 'row', 2), ('sitting_runner.EVIDENCE_KINDS', (18, 1), 'row', 3),
        ('sitting_runner.EVIDENCE_KINDS', (18, 1), 'row', 4), ('sitting_runner.GUARD_TABLE', (8, 1), 'dict', 0),
        ('sitting_runner.GUARD_TABLE', (), 'dict', 10), ('sitting_runner.GUARD_TABLE', (10, 1), 'dict', 0),]),
    'secret-commit|secret_commit|as it is': ('ok', [
        ('sitting_runner.COMMITTED_STEPS', (), 'tuple', 1), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 11),]),
    'secret-commit|secret_commit|captured_at two hours old': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (11, 1, 2, 1), 'tuple', 0),]),
    'secret-commit|secret_commit|live_names_captured_at two hours old': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (11, 1, 2, 1), 'tuple', 2),]),
    'secret-commit|secret_commit|live_variable_names|wrong client-portal': ('refused:SECRET_COMMIT_SCHEMA', [
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 1),]),
    'secret-commit|secret_commit|services/detection/captured_at from the future': ('refused:READBACK_NOT_FRESH', [
        ('sitting_runner.EVIDENCE_KINDS', (11, 1, 2, 1), 'tuple', 1),]),
    'secret-commit|secret_commit|services/detection/deployment_created_at two hours old': ('refused:DEPLOYMENT_CREATED_AT_CHANGED:detection', [
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 4),]),
    'secret-commit|secret_commit|services/ledger/deployment_created_at two hours old': ('refused:DEPLOYMENT_NOT_AFTER_BEGIN:ledger', [
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 6), ('freeze_plan.KIND_VOLUMES', (0, 1), 'tuple', 3),]),
    'secret-commit|secret_commit|services/orchestrator/deployment_created_at two hours old': ('refused:DEPLOYMENT_CREATED_AT_CHANGED:orchestrator', [
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 9),]),
    'secret-commit|secret_commit|services/stripe-gateway/deployment_created_at two hours old': ('refused:DEPLOYMENT_CREATED_AT_CHANGED:stripe-gateway', [
        ('freeze_plan.KIND_SERVICES', (0, 1), 'tuple', 11),]),
    'secret-commit|secret_commit|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 11),]),
    'secret-commit|secret_commit|what it says': ('["47 writer names committed, exactly writer-state.json, and read back in production by name (a name does not prove its value); production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a read back (commit, re ... c723017200c13d195559d65f0f1a092387c63e6c0072c8fa6cc95ebf3c59dfdd', [
        ('sitting_runner.EVIDENCE_KINDS', (11, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (11, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (11, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (11, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (11, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (11, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (11, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (11, 1), 'row', 4),
        ('sitting_runner.STEP_CHANGES', (), 'dict', 2), ('sitting_runner.STEP_CHANGES', (2, 1), 'tuple', 0),
        ('sitting_runner.STEP_CHANGES', (2, 1), 'tuple', 1), ('sitting_runner.STEP_CHANGES', (2, 1), 'tuple', 2),]),
    'secret-commit|writer_export|as it is': ('ok', [
        ('sitting_runner.EXPECTED_STEPS', (), 'tuple', 3), ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 19),]),
    'secret-commit|writer_export|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 19),]),
    'secret-commit|writer_export|what it says': ('["production against the state after secret-provision (names only: a name does not prove its value): equal in every compared field. compared: service.source (12), service.build (12), service.deploy (1 ... 8f41290bc90020b22486342e12a8da18d5de73eff34876027ec919e0e7ca298d', [
        ('sitting_runner.EVIDENCE_KINDS', (19, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (19, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (19, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (19, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (19, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (19, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (19, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (19, 1), 'row', 4),]),
    'secret-provision|inventory|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 3),]),
    'secret-provision|inventory|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 3),]),
    'secret-provision|inventory|what it says': ('["inventory export fresh, nothing staged environment-wide (D04); against the closed-configuration state: equal in every compared field. compared: service.source (12), service.build (12), service.deplo ... 8d0f68ef009902140e2d9e6a785dfc1c029e62392d76d1dfac7d962da97f6780', [
        ('sitting_runner.EVIDENCE_KINDS', (3, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (3, 1, 0, 1), 'tuple', 0),
        ('sitting_runner.EVIDENCE_KINDS', (3, 1, 0, 1, 0), 'tuple', 0), ('sitting_runner.EVIDENCE_KINDS', (3, 1, 0, 1, 0), 'tuple', 1),
        ('sitting_runner.EVIDENCE_KINDS', (3, 1), 'row', 1), ('sitting_runner.EVIDENCE_KINDS', (3, 1), 'row', 2),
        ('sitting_runner.EVIDENCE_KINDS', (3, 1), 'row', 3), ('sitting_runner.EVIDENCE_KINDS', (3, 1), 'row', 4),
        ('credential_plan.WITNESS', (), 'dict', 0), ('credential_plan.WITNESS', (0, 1), 'tuple', 0), ('credential_plan.WITNESS', (0, 1), 'tuple', 1),]),
    'secret-provision|writer_state|as it is': ('ok', [
        ('sitting_runner.EVIDENCE_KINDS', (), 'dict', 5),]),
    'secret-provision|writer_state|step not named': ('ok', [
        ('sitting_runner.STEP_OF_KIND', (), 'dict', 5),]),
    'secret-provision|writer_state|what it says': ('["writer COMPLETE_HOLD (47 names); source: the writer\'s own state file in the run directory; production is checked at begin of secret-commit", {"completed_names": ["backup-trigger.BACKUP_COORD_TOKEN", ... 62932951b2094ac29bd3eee87797729bc1f847fe7ff809b6457b27b526bb50dc', [
        ('sitting_runner.EVIDENCE_KINDS', (5, 1), 'row', 0), ('sitting_runner.EVIDENCE_KINDS', (5, 1), 'row', 1),
        ('sitting_runner.EVIDENCE_KINDS', (5, 1), 'row', 4),]),
    'seven hours|admission admission': ('refused:ADMISSION_BASELINE_STALE:RERUN_AS_A_NEW_ADMISSION_RUN', [
        ('sitting_runner.CLOCK_RULES', (1, 1, 1, 1), 'tuple', 0),]),
    'seven hours|admission decisions': ('ok', [
        ('sitting_runner.CLOCK_RULES', (), 'dict', 1), ('sitting_runner.CLOCK_RULES', (1, 1), 'dict', 1),
        ('sitting_runner.CLOCK_RULES', (1, 1), 'dict', 2), ('sitting_runner.CLOCK_RULES', (1, 1), 'dict', 3),]),
    'seven hours|sitting closed-configuration': ('refused:BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY', [
        ('sitting_runner.CLOCK_RULES', (0, 1, 1, 1), 'tuple', 0),]),
    'signals trapped': ('{"SIGHUP": true, "SIGINT": true, "SIGTERM": true}', [
        ('sitting_runner.TRAP', (), 'tuple', 0), ('sitting_runner.TRAP', (), 'tuple', 1), ('sitting_runner.TRAP', (), 'tuple', 2),]),
    'statement|admission': ('ok', [
        ('sitting_runner.ATTEST_STEPS', (), 'tuple', 4),]),
    'step|admission': ('{"evidence": "attest", "kind": "operator", "name": "admission", "needs": ["capacity"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (24,), 'dict', 1), ('sitting_runner.STEPS', (24,), 'dict', 2), ('sitting_runner.STEPS', (24, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (24,), 'dict', 5), ('sitting_runner.STEPS', (24,), 'dict', 6), ('sitting_runner.STEPS', (24,), 'dict', 7),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 0), ('sitting_runner.BY_NAME', (24, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 2), ('sitting_runner.BY_NAME', (24, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 5), ('sitting_runner.BY_NAME', (24, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (24, 1), 'dict', 7),]),
    'step|backup-proof': ('{"evidence": "attest", "kind": "operator", "name": "backup-proof", "needs": ["schedule-activation"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (20,), 'dict', 1), ('sitting_runner.STEPS', (20, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (20,), 'dict', 5),
        ('sitting_runner.STEPS', (20,), 'dict', 6), ('sitting_runner.STEPS', (20,), 'dict', 7), ('sitting_runner.BY_NAME', (20, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (20, 1), 'dict', 1), ('sitting_runner.BY_NAME', (20, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (20, 1), 'dict', 5), ('sitting_runner.BY_NAME', (20, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (20, 1), 'dict', 7),]),
    'step|baseline': ('{"evidence": "baseline", "kind": "operator", "name": "baseline", "needs": [], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (0,), 'dict', 1), ('sitting_runner.STEPS', (0,), 'dict', 5), ('sitting_runner.STEPS', (0,), 'dict', 6),
        ('sitting_runner.STEPS', (0,), 'dict', 7), ('sitting_runner.BY_NAME', (0, 1), 'dict', 0), ('sitting_runner.BY_NAME', (0, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (0, 1), 'dict', 5), ('sitting_runner.BY_NAME', (0, 1), 'dict', 6), ('sitting_runner.BY_NAME', (0, 1), 'dict', 7),]),
    'step|capacity': ('{"evidence": "capacity", "kind": "local", "name": "capacity", "needs": ["portal"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (23,), 'dict', 1), ('sitting_runner.STEPS', (23,), 'dict', 2), ('sitting_runner.STEPS', (23, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (23,), 'dict', 5), ('sitting_runner.STEPS', (23,), 'dict', 6), ('sitting_runner.STEPS', (23,), 'dict', 7),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 0), ('sitting_runner.BY_NAME', (23, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 2), ('sitting_runner.BY_NAME', (23, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 5), ('sitting_runner.BY_NAME', (23, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (23, 1), 'dict', 7),]),
    'step|closed-configuration': ('{"evidence": "staged", "kind": "operator", "name": "closed-configuration", "needs": ["new-resources"], "pre": "converge", "pre_export": null}', [
        ('sitting_runner.STEPS', (5,), 'dict', 1), ('sitting_runner.STEPS', (5, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (5,), 'dict', 5),
        ('sitting_runner.STEPS', (5,), 'dict', 6), ('sitting_runner.STEPS', (5,), 'dict', 7), ('sitting_runner.BY_NAME', (5, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (5, 1), 'dict', 1), ('sitting_runner.BY_NAME', (5, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (5, 1), 'dict', 5), ('sitting_runner.BY_NAME', (5, 1), 'dict', 6), ('sitting_runner.BY_NAME', (5, 1), 'dict', 7),]),
    'step|compliance-commission': ('{"evidence": "commission", "kind": "operator", "name": "compliance-commission", "needs": ["secret-commit"], "pre": "commission_guard", "pre_export": "commission_export"}', [
        ('sitting_runner.STEPS', (8,), 'dict', 1), ('sitting_runner.STEPS', (8,), 'dict', 2), ('sitting_runner.STEPS', (8, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (8,), 'dict', 5), ('sitting_runner.STEPS', (8,), 'dict', 6), ('sitting_runner.STEPS', (8,), 'dict', 7),
        ('sitting_runner.BY_NAME', (8, 1), 'dict', 0), ('sitting_runner.BY_NAME', (8, 1), 'dict', 1), ('sitting_runner.BY_NAME', (8, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (8, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (8, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (8, 1), 'dict', 6), ('sitting_runner.BY_NAME', (8, 1), 'dict', 7),]),
    'step|control-activation': ('{"evidence": "staged", "kind": "operator", "name": "control-activation", "needs": ["owner-activation:seo"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (17,), 'dict', 1), ('sitting_runner.STEPS', (17,), 'dict', 2), ('sitting_runner.STEPS', (17, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (17,), 'dict', 5), ('sitting_runner.STEPS', (17,), 'dict', 6), ('sitting_runner.STEPS', (17,), 'dict', 7),
        ('sitting_runner.BY_NAME', (17, 1), 'dict', 0), ('sitting_runner.BY_NAME', (17, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (17, 1), 'dict', 2), ('sitting_runner.BY_NAME', (17, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (17, 1), 'dict', 5), ('sitting_runner.BY_NAME', (17, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (17, 1), 'dict', 7),]),
    'step|crash-notification': ('{"evidence": "crash", "kind": "operator", "name": "crash-notification", "needs": ["control-activation"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (18,), 'dict', 1), ('sitting_runner.STEPS', (18, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (18,), 'dict', 5),
        ('sitting_runner.STEPS', (18,), 'dict', 6), ('sitting_runner.STEPS', (18,), 'dict', 7), ('sitting_runner.BY_NAME', (18, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (18, 1), 'dict', 1), ('sitting_runner.BY_NAME', (18, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (18, 1), 'dict', 5), ('sitting_runner.BY_NAME', (18, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (18, 1), 'dict', 7),]),
    'step|decisions': ('{"evidence": "decisions", "kind": "local", "name": "decisions", "needs": ["baseline"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (1,), 'dict', 1), ('sitting_runner.STEPS', (1, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (1,), 'dict', 5),
        ('sitting_runner.STEPS', (1,), 'dict', 6), ('sitting_runner.STEPS', (1,), 'dict', 7), ('sitting_runner.BY_NAME', (1, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (1, 1), 'dict', 1), ('sitting_runner.BY_NAME', (1, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (1, 1), 'dict', 5), ('sitting_runner.BY_NAME', (1, 1), 'dict', 6), ('sitting_runner.BY_NAME', (1, 1), 'dict', 7),]),
    'step|ledger-switch': ('{"evidence": "ledger_switch", "kind": "operator", "name": "ledger-switch", "needs": ["compliance-commission"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (9,), 'dict', 1), ('sitting_runner.STEPS', (9,), 'dict', 2), ('sitting_runner.STEPS', (9, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (9,), 'dict', 5), ('sitting_runner.STEPS', (9,), 'dict', 6), ('sitting_runner.STEPS', (9,), 'dict', 7),
        ('sitting_runner.BY_NAME', (9, 1), 'dict', 0), ('sitting_runner.BY_NAME', (9, 1), 'dict', 1), ('sitting_runner.BY_NAME', (9, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (9, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (9, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (9, 1), 'dict', 6), ('sitting_runner.BY_NAME', (9, 1), 'dict', 7),]),
    'step|merge': ('{"evidence": "production_readback", "kind": "operator", "name": "merge", "needs": ["production-branch-repoint"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (3,), 'dict', 1), ('sitting_runner.STEPS', (3,), 'dict', 2), ('sitting_runner.STEPS', (3, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (3,), 'dict', 5), ('sitting_runner.STEPS', (3,), 'dict', 6), ('sitting_runner.STEPS', (3,), 'dict', 7),
        ('sitting_runner.BY_NAME', (3, 1), 'dict', 0), ('sitting_runner.BY_NAME', (3, 1), 'dict', 1), ('sitting_runner.BY_NAME', (3, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (3, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (3, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (3, 1), 'dict', 6), ('sitting_runner.BY_NAME', (3, 1), 'dict', 7),]),
    'step|new-resources': ('{"evidence": "adopt", "kind": "operator", "name": "new-resources", "needs": ["merge"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (4,), 'dict', 1), ('sitting_runner.STEPS', (4,), 'dict', 2), ('sitting_runner.STEPS', (4, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (4,), 'dict', 5), ('sitting_runner.STEPS', (4,), 'dict', 6), ('sitting_runner.STEPS', (4,), 'dict', 7),
        ('sitting_runner.BY_NAME', (4, 1), 'dict', 0), ('sitting_runner.BY_NAME', (4, 1), 'dict', 1), ('sitting_runner.BY_NAME', (4, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (4, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (4, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (4, 1), 'dict', 6), ('sitting_runner.BY_NAME', (4, 1), 'dict', 7),]),
    'step|owner-activation:compliance': ('{"evidence": "staged", "kind": "operator", "name": "owner-activation:compliance", "needs": ["owner-activation:legal"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (14,), 'dict', 1), ('sitting_runner.STEPS', (14,), 'dict', 2), ('sitting_runner.STEPS', (14, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (14,), 'dict', 5), ('sitting_runner.STEPS', (14,), 'dict', 6), ('sitting_runner.STEPS', (14,), 'dict', 7),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 0), ('sitting_runner.BY_NAME', (14, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 2), ('sitting_runner.BY_NAME', (14, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 5), ('sitting_runner.BY_NAME', (14, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (14, 1), 'dict', 7),]),
    'step|owner-activation:finance': ('{"evidence": "staged", "kind": "operator", "name": "owner-activation:finance", "needs": ["owner-activation:compliance"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (15,), 'dict', 1), ('sitting_runner.STEPS', (15,), 'dict', 2), ('sitting_runner.STEPS', (15, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (15,), 'dict', 5), ('sitting_runner.STEPS', (15,), 'dict', 6), ('sitting_runner.STEPS', (15,), 'dict', 7),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 0), ('sitting_runner.BY_NAME', (15, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 2), ('sitting_runner.BY_NAME', (15, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 5), ('sitting_runner.BY_NAME', (15, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (15, 1), 'dict', 7),]),
    'step|owner-activation:ledger': ('{"evidence": "staged", "kind": "operator", "name": "owner-activation:ledger", "needs": ["owner-limits"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (12,), 'dict', 1), ('sitting_runner.STEPS', (12, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (12,), 'dict', 5),
        ('sitting_runner.STEPS', (12,), 'dict', 6), ('sitting_runner.STEPS', (12,), 'dict', 7), ('sitting_runner.BY_NAME', (12, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (12, 1), 'dict', 1), ('sitting_runner.BY_NAME', (12, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (12, 1), 'dict', 5), ('sitting_runner.BY_NAME', (12, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (12, 1), 'dict', 7),]),
    'step|owner-activation:legal': ('{"evidence": "staged", "kind": "operator", "name": "owner-activation:legal", "needs": ["owner-activation:ledger"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (13,), 'dict', 1), ('sitting_runner.STEPS', (13,), 'dict', 2), ('sitting_runner.STEPS', (13, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (13,), 'dict', 5), ('sitting_runner.STEPS', (13,), 'dict', 6), ('sitting_runner.STEPS', (13,), 'dict', 7),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 0), ('sitting_runner.BY_NAME', (13, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 2), ('sitting_runner.BY_NAME', (13, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 5), ('sitting_runner.BY_NAME', (13, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (13, 1), 'dict', 7),]),
    'step|owner-activation:seo': ('{"evidence": "seo_activation", "kind": "operator", "name": "owner-activation:seo", "needs": ["owner-activation:finance"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (16,), 'dict', 1), ('sitting_runner.STEPS', (16,), 'dict', 2), ('sitting_runner.STEPS', (16, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (16,), 'dict', 5), ('sitting_runner.STEPS', (16,), 'dict', 6), ('sitting_runner.STEPS', (16,), 'dict', 7),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 0), ('sitting_runner.BY_NAME', (16, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 2), ('sitting_runner.BY_NAME', (16, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 5), ('sitting_runner.BY_NAME', (16, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (16, 1), 'dict', 7),]),
    'step|owner-limits': ('{"evidence": "staged", "kind": "operator", "name": "owner-limits", "needs": ["routing"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (11,), 'dict', 1), ('sitting_runner.STEPS', (11,), 'dict', 2), ('sitting_runner.STEPS', (11, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (11,), 'dict', 5), ('sitting_runner.STEPS', (11,), 'dict', 6), ('sitting_runner.STEPS', (11,), 'dict', 7),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 0), ('sitting_runner.BY_NAME', (11, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 2), ('sitting_runner.BY_NAME', (11, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 5), ('sitting_runner.BY_NAME', (11, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (11, 1), 'dict', 7),]),
    'step|portal': ('{"evidence": "attest", "kind": "operator", "name": "portal", "needs": ["schedule-removal"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (22,), 'dict', 1), ('sitting_runner.STEPS', (22, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (22,), 'dict', 5),
        ('sitting_runner.STEPS', (22,), 'dict', 6), ('sitting_runner.STEPS', (22,), 'dict', 7), ('sitting_runner.BY_NAME', (22, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (22, 1), 'dict', 1), ('sitting_runner.BY_NAME', (22, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (22, 1), 'dict', 5), ('sitting_runner.BY_NAME', (22, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (22, 1), 'dict', 7),]),
    'step|production-branch-repoint': ('{"evidence": "repoint", "kind": "operator", "name": "production-branch-repoint", "needs": ["decisions"], "pre": "images_before", "pre_export": null}', [
        ('sitting_runner.STEPS', (2,), 'dict', 1), ('sitting_runner.STEPS', (2,), 'dict', 2), ('sitting_runner.STEPS', (2, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (2,), 'dict', 5), ('sitting_runner.STEPS', (2,), 'dict', 6), ('sitting_runner.STEPS', (2,), 'dict', 7),
        ('sitting_runner.BY_NAME', (2, 1), 'dict', 0), ('sitting_runner.BY_NAME', (2, 1), 'dict', 1), ('sitting_runner.BY_NAME', (2, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (2, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (2, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (2, 1), 'dict', 6), ('sitting_runner.BY_NAME', (2, 1), 'dict', 7),]),
    'step|routing': ('{"evidence": "routing", "kind": "operator", "name": "routing", "needs": ["ledger-switch"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (10,), 'dict', 1), ('sitting_runner.STEPS', (10,), 'dict', 2), ('sitting_runner.STEPS', (10, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (10,), 'dict', 5), ('sitting_runner.STEPS', (10,), 'dict', 6), ('sitting_runner.STEPS', (10,), 'dict', 7),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 0), ('sitting_runner.BY_NAME', (10, 1), 'dict', 1),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 2), ('sitting_runner.BY_NAME', (10, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 5), ('sitting_runner.BY_NAME', (10, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (10, 1), 'dict', 7),]),
    'step|schedule-activation': ('{"evidence": "schedule", "kind": "operator", "name": "schedule-activation", "needs": ["crash-notification"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (19,), 'dict', 1), ('sitting_runner.STEPS', (19, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (19,), 'dict', 5),
        ('sitting_runner.STEPS', (19,), 'dict', 6), ('sitting_runner.STEPS', (19,), 'dict', 7), ('sitting_runner.BY_NAME', (19, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (19, 1), 'dict', 1), ('sitting_runner.BY_NAME', (19, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (19, 1), 'dict', 5), ('sitting_runner.BY_NAME', (19, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (19, 1), 'dict', 7),]),
    'step|schedule-removal': ('{"evidence": "attest", "kind": "operator", "name": "schedule-removal", "needs": ["backup-proof"], "pre": null, "pre_export": null}', [
        ('sitting_runner.STEPS', (21,), 'dict', 1), ('sitting_runner.STEPS', (21, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (21,), 'dict', 5),
        ('sitting_runner.STEPS', (21,), 'dict', 6), ('sitting_runner.STEPS', (21,), 'dict', 7), ('sitting_runner.BY_NAME', (21, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (21, 1), 'dict', 1), ('sitting_runner.BY_NAME', (21, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (21, 1), 'dict', 5), ('sitting_runner.BY_NAME', (21, 1), 'dict', 6),
        ('sitting_runner.BY_NAME', (21, 1), 'dict', 7),]),
    'step|secret-commit': ('{"evidence": "secret_commit", "kind": "operator", "name": "secret-commit", "needs": ["secret-provision"], "pre": "compliance_guard", "pre_export": "writer_export"}', [
        ('sitting_runner.STEPS', (7,), 'dict', 1), ('sitting_runner.STEPS', (7, 2, 1), 'tuple', 0), ('sitting_runner.STEPS', (7,), 'dict', 5),
        ('sitting_runner.STEPS', (7,), 'dict', 6), ('sitting_runner.STEPS', (7,), 'dict', 7), ('sitting_runner.BY_NAME', (7, 1), 'dict', 0),
        ('sitting_runner.BY_NAME', (7, 1), 'dict', 1), ('sitting_runner.BY_NAME', (7, 1, 2, 1), 'tuple', 0),
        ('sitting_runner.BY_NAME', (7, 1), 'dict', 5), ('sitting_runner.BY_NAME', (7, 1), 'dict', 6), ('sitting_runner.BY_NAME', (7, 1), 'dict', 7),]),
    'step|secret-provision': ('{"evidence": "writer_state", "kind": "writer", "name": "secret-provision", "needs": ["closed-configuration"], "pre": "inventory", "pre_export": null}', [
        ('sitting_runner.STEPS', (6,), 'dict', 1), ('sitting_runner.STEPS', (6,), 'dict', 2), ('sitting_runner.STEPS', (6, 2, 1), 'tuple', 0),
        ('sitting_runner.STEPS', (6,), 'dict', 5), ('sitting_runner.STEPS', (6,), 'dict', 6), ('sitting_runner.STEPS', (6,), 'dict', 7),
        ('sitting_runner.BY_NAME', (6, 1), 'dict', 0), ('sitting_runner.BY_NAME', (6, 1), 'dict', 1), ('sitting_runner.BY_NAME', (6, 1), 'dict', 2),
        ('sitting_runner.BY_NAME', (6, 1, 2, 1), 'tuple', 0), ('sitting_runner.BY_NAME', (6, 1), 'dict', 5),
        ('sitting_runner.BY_NAME', (6, 1), 'dict', 6), ('sitting_runner.BY_NAME', (6, 1), 'dict', 7),]),
    'target|converge': ('{"backup-trigger": {"image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a", "set": ["BACKUP_LAUNCH_ENABLED"], "settings": {"cpu": 1, "cronSchedule": null, "drainingSeconds": 45, "memoryBytes": 512000000, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py trigger"}, "values": {"BACKUP_LAUNCH_ENABLED": "0"}}, "compliance": {"image": "ghcr.io/darksiedceo/zbm-gate5-compliance@sha256:fee2c2d2793658ac7124d36e80cde981a2e980512f7381c9c9c1bbac9da99a5e", "set": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE", "BACKUP_VOLUME", "COMPLIANCE_DATA_DIR", "PORT", "RAILWAY_RUN_UID"], "settings": {"cpu": 1, "drainingSeconds": 45, "memoryBytes": 512000000, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": null}, "values": {"BACKUP_CAPACITY_POLICY": "{\\"sources\\":{\\"compliance\\":2097152,\\"finance\\":524288,\\"ledger\\":2097152,\\"legal\\":524288,\\"seo\\":524288},\\"version\\":1}", "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "compliance", "BACKUP_RECOVERY_MODE": "0", "BACKUP_VOLUME": "/data", "COMPLIANCE_DATA_DIR": "/data/compliance", "PORT": "27001", "RAILWAY_RUN_UID": "0"}}, "coordinator": {"image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a", "set": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED"], "settings": {"cpu": 1, "drainingSeconds": 45, "memoryBytes": 512000000, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py coordinator"}, "values": {"BACKUP_CAPACITY_POLICY": "{\\"sources\\":{\\"compliance\\":2097152,\\"finance\\":524288,\\"ledger\\":2097152,\\"legal\\":524288,\\"seo\\":524288},\\"version\\":1}", "BACKUP_LAUNCH_ENABLED": "0"}}, "finance": {"image": "ghcr.io/darksiedceo/zbm-gate5-finance@sha256:b7423f8373626b1cadadea83bd9ca0b565e0a2e8b5f99688b87091573989c765", "set": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE", "BACKUP_VOLUME", "FIN_DATA_DIR", "PORT", "RAILWAY_RUN_UID"], "settings": {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": null}, "values": {"BACKUP_CAPACITY_POLICY": "{\\"sources\\":{\\"compliance\\":2097152,\\"finance\\":524288,\\"ledger\\":2097152,\\"legal\\":524288,\\"seo\\":524288},\\"version\\":1}", "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "finance", "BACKUP_RECOVERY_MODE": "0", "BACKUP_VOLUME": "/data", "FIN_DATA_DIR": "/data/finance", "PORT": "27001", "RAILWAY_RUN_UID": "0"}}, "legal": {"image": "ghcr.io/darksiedceo/zbm-gate5-legal@sha256:78e4a776ba6cdd8115ed5dd5aafaf5fe2275de92168c6c0a317a9ea306ced9c4", "set": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE", "BACKUP_VOLUME", "LEGAL_DATA_DIR", "PORT", "RAILWAY_RUN_UID"], "settings": {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": null}, "values": {"BACKUP_CAPACITY_POLICY": "{\\"sources\\":{\\"compliance\\":2097152,\\"finance\\":524288,\\"ledger\\":2097152,\\"legal\\":524288,\\"seo\\":524288},\\"version\\":1}", "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "legal", "BACKUP_RECOVERY_MODE": "0", "BACKUP_VOLUME": "/data", "LEGAL_DATA_DIR": "/data/legal", "PORT": "27001", "RAILWAY_RUN_UID": "0"}}, "observer": {"image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a", "set": ["BACKUP_ALERTS_ENABLED", "BACKUP_ALERT_FROM", "BACKUP_FIRST_DUE_UTC_SECONDS", "BACKUP_LAUNCH_ENABLED"], "settings": {"cpu": 1, "drainingSeconds": 45, "memoryBytes": 512000000, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py observer"}, "values": {"BACKUP_ALERTS_ENABLED": "0", "BACKUP_ALERT_FROM": "andre@zbestmedia.com", "BACKUP_FIRST_DUE_UTC_SECONDS": "<approved-first-due-unix-seconds>", "BACKUP_LAUNCH_ENABLED": "0"}}, "seo": {"image": "ghcr.io/darksiedceo/zbm-gate5-seo@sha256:07c3937978a477d2d8f72e633a6f21053b85178528ef67e0f785d58a7f9300c9", "set": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE", "BACKUP_VOLUME", "PORT", "RAILWAY_RUN_UID", "SEO_DATA_DIR", "SEO_KILLED_CAPABILITIES"], "settings": {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "startCommand": null}, "values": {"BACKUP_CAPACITY_POLICY": "{\\"sources\\":{\\"compliance\\":2097152,\\"finance\\":524288,\\"ledger\\":2097152,\\"legal\\":524288,\\"seo\\":524288},\\"version\\":1}", "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "seo", "BACKUP_RECOVERY_MODE": "0", "BACKUP_VOLUME": "/data", "PORT": "27001", "RAILWAY_RUN_UID": "0", "SEO_DATA_DIR": "/data/seo", "SEO_KILLED_CAPABILITIES": "audit,fetch,render,ai_probe"}}}', [
        ('sitting_runner.CONVERGE_SETTINGS', (), 'tuple', 1), ('sitting_runner.CONVERGE_SETTINGS', (), 'tuple', 2),
        ('sitting_runner.CONVERGE_SETTINGS', (), 'tuple', 3),]),
    'the end state': ('["deployments", "env", "services", "volumes"]', [
        ('sitting_runner.END_STATE_KEYS', (), 'set', 0), ('sitting_runner.END_STATE_KEYS', (), 'set', 1),
        ('sitting_runner.END_STATE_KEYS', (), 'set', 2), ('sitting_runner.END_STATE_KEYS', (), 'set', 3),]),
    'the end state runs|BUILDING': ('refused:SERVICE_NOT_RUNNING_YET:legal:BUILDING:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 2),]),
    'the end state runs|DEPLOYING': ('refused:SERVICE_NOT_RUNNING_YET:legal:DEPLOYING:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 3),]),
    'the end state runs|FAILED': ('refused:SERVICE_NOT_RUNNING:legal:FAILED:REDEPLOY_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 8),]),
    'the end state runs|INITIALIZING': ('refused:SERVICE_NOT_RUNNING_YET:legal:INITIALIZING:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 4),]),
    'the end state runs|NEEDS_APPROVAL': ('refused:SERVICE_NOT_RUNNING:legal:NEEDS_APPROVAL:REDEPLOY_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 12),]),
    'the end state runs|QUEUED': ('refused:SERVICE_NOT_RUNNING_YET:legal:QUEUED:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 5),]),
    'the end state runs|REMOVED': ('refused:SERVICE_NOT_RUNNING:legal:REMOVED:REDEPLOY_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 10),]),
    'the end state runs|REMOVING': ('refused:SERVICE_NOT_RUNNING_YET:legal:REMOVING:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 7),]),
    'the end state runs|SKIPPED': ('refused:SERVICE_NOT_RUNNING:legal:SKIPPED:REDEPLOY_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 11),]),
    'the end state runs|SLEEPING': ('refused:SERVICE_NOT_RUNNING:legal:SLEEPING:REDEPLOY_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 1),]),
    'the end state runs|WAITING': ('refused:SERVICE_NOT_RUNNING_YET:legal:WAITING:WAIT_AND_EXPORT_AGAIN', [
        ('freeze_plan.DEPLOYMENT_STATUSES', (), 'dict', 6),]),
    'the export inside': ('[1, 1]', [
        ('sitting_runner.NESTED_EXPORTS', (), 'dict', 0), ('sitting_runner.NESTED_EXPORTS', (0, 1), 'tuple', 0),
        ('sitting_runner.NESTED_EXPORTS', (), 'dict', 1), ('sitting_runner.NESTED_EXPORTS', (1, 1), 'tuple', 0),]),
    'the full sync is refused with|EINVAL': ('fsync [7]', [
        ('credential_plan.NO_FULL_SYNC', (), 'tuple', 3),]),
    'the full sync is refused with|ENOSYS': ('fsync [7]', [
        ('credential_plan.NO_FULL_SYNC', (), 'tuple', 4),]),
    'the full sync is refused with|ENOTSUP': ('fsync [7]', [
        ('credential_plan.NO_FULL_SYNC', (), 'tuple', 0),]),
    'the full sync is refused with|ENOTTY': ('fsync [7]', [
        ('credential_plan.NO_FULL_SYNC', (), 'tuple', 2),]),
    'the full sync is refused with|EOPNOTSUPP': ('fsync [7]', [
        ('credential_plan.NO_FULL_SYNC', (), 'tuple', 1),]),
    'the guard says|COMPLIANCE_STARTED_PAST_CONFIG_LOAD typed': ('refused:COMPLIANCE_STARTED_PAST_CONFIG_LOAD|asked:COMPLIANCE RAN PAST CONFIG.LOAD|halted:COMPLIANCE_STARTED_PAST_CONFIG_LOAD', [
        ('sitting_runner.DOUBT_PHRASES', (), 'dict', 0),]),
    'the guard says|RAILWAY_CONFIG_APPLY_USED typed': ('refused:RAILWAY_CONFIG_APPLY_USED|asked:RAILWAY CONFIG APPLY WAS USED|halted:RAILWAY_CONFIG_APPLY_USED', [
        ('sitting_runner.DOUBT_PHRASES', (), 'dict', 1),]),
    'unpinned|sitting decisions': ('refused:PLAN_REVIEWED_HEAD_NOT_PINNED', [
        ('sitting_runner.PINNED_PLAN_STEPS', (), 'tuple', 0),]),
    'unpinned|sitting merge': ('refused:PLAN_REVIEWED_HEAD_NOT_PINNED', [
        ('sitting_runner.PINNED_PLAN_STEPS', (), 'tuple', 2),]),
    'unpinned|sitting production-branch-repoint': ('refused:PLAN_REVIEWED_HEAD_NOT_PINNED', [
        ('sitting_runner.PINNED_PLAN_STEPS', (), 'tuple', 1),]),
    'url scheme|+': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 0),]),
    'url scheme|-': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 1),]),
    'url scheme|.': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 2),]),
    'url scheme|0': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 3),]),
    'url scheme|1': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 4),]),
    'url scheme|2': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 5),]),
    'url scheme|3': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 6),]),
    'url scheme|4': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 7),]),
    'url scheme|5': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 8),]),
    'url scheme|6': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 9),]),
    'url scheme|7': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 10),]),
    'url scheme|8': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 11),]),
    'url scheme|9': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 12),]),
    'url scheme|A': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 13),]),
    'url scheme|B': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 14),]),
    'url scheme|C': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 15),]),
    'url scheme|D': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 16),]),
    'url scheme|E': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 17),]),
    'url scheme|F': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 18),]),
    'url scheme|G': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 19),]),
    'url scheme|H': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 20),]),
    'url scheme|I': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 21),]),
    'url scheme|J': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 22),]),
    'url scheme|K': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 23),]),
    'url scheme|L': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 24),]),
    'url scheme|M': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 25),]),
    'url scheme|N': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 26),]),
    'url scheme|O': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 27),]),
    'url scheme|P': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 28),]),
    'url scheme|Q': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 29),]),
    'url scheme|R': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 30),]),
    'url scheme|S': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 31),]),
    'url scheme|T': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 32),]),
    'url scheme|U': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 33),]),
    'url scheme|V': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 34),]),
    'url scheme|W': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 35),]),
    'url scheme|X': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 36),]),
    'url scheme|Y': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 37),]),
    'url scheme|Z': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 38),]),
    'url scheme|a': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 39),]),
    'url scheme|b': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 40),]),
    'url scheme|c': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 41),]),
    'url scheme|d': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 42),]),
    'url scheme|e': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 43),]),
    'url scheme|f': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 44),]),
    'url scheme|g': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 45),]),
    'url scheme|h': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 46),]),
    'url scheme|i': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 47),]),
    'url scheme|j': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 48),]),
    'url scheme|k': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 49),]),
    'url scheme|l': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 50),]),
    'url scheme|m': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 51),]),
    'url scheme|n': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 52),]),
    'url scheme|o': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 53),]),
    'url scheme|p': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 54),]),
    'url scheme|q': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 55),]),
    'url scheme|r': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 56),]),
    'url scheme|s': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 57),]),
    'url scheme|t': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 58),]),
    'url scheme|u': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 59),]),
    'url scheme|v': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 60),]),
    'url scheme|w': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 61),]),
    'url scheme|x': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 62),]),
    'url scheme|y': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 63),]),
    'url scheme|z': ('true', [
        ('freeze_plan.URL_SCHEME_CHARS', (), 'set', 64),]),
    'writer flags': ('["--confirm-exclusive-sitting", "--confirm-production-branch-pinned", "--confirm-manual-sealing", "--confirm-presence-manifest-current"]', [
        ('sitting_runner.WRITER_FLAGS', (), 'tuple', 0), ('sitting_runner.WRITER_FLAGS', (), 'tuple', 1),
        ('sitting_runner.WRITER_FLAGS', (), 'tuple', 2), ('sitting_runner.WRITER_FLAGS', (), 'tuple', 3),]),
}
WITHOUT = {
    'capacity_report.BESIDE_THE_MEASUREMENT': [((), 'set', 0), ((), 'set', 1)],
    'credential_plan.PASTED_NAMES': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3)],
    'credential_plan.PROGRAM_FILES': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3), ((), 'dict', 4), ((), 'dict', 5)],
    'credential_plan.REQUIRED': [((), 'set', 0), ((), 'set', 1), ((), 'set', 3), ((), 'set', 4), ((), 'set', 5), ((), 'set', 6), ((), 'set', 7)],
    'freeze_plan.BUILD_FIELDS': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7)],
    'freeze_plan.BYTE_ORDER_MARK': [((), 'list', 0), ((0,), 'dict', 0)],
    'freeze_plan.DEPLOY_EXCLUDED': [((), 'tuple', 0)],
    'freeze_plan.DEPLOY_FIELDS': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7), ((), 'tuple', 8), ((), 'tuple', 9), ((), 'tuple', 10), ((), 'tuple', 11), ((), 'tuple', 12), ((), 'tuple', 13), ((), 'tuple', 14), ((), 'tuple', 15), ((), 'tuple', 16)],
    'freeze_plan.DEPLOY_OBSERVED': [((), 'tuple', 0), ((), 'tuple', 1)],
    'freeze_plan.EXISTING': [((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 5)],
    'freeze_plan.LATEST_DEPLOYMENT_KEYS': [((), 'tuple', 1)],
    'freeze_plan.STEP_NAMES': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7), ((), 'tuple', 8), ((), 'tuple', 9), ((), 'tuple', 10), ((), 'tuple', 11), ((), 'tuple', 12), ((), 'tuple', 13), ((), 'tuple', 14), ((), 'tuple', 15), ((), 'tuple', 16), ((), 'tuple', 17), ((), 'tuple', 18), ((), 'tuple', 19), ((), 'tuple', 20), ((), 'tuple', 21), ((), 'tuple', 22), ((), 'tuple', 23), ((), 'tuple', 24)],
    'sitting_runner.BY_HAND_STEPS': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7), ((), 'tuple', 8), ((), 'tuple', 9), ((), 'tuple', 10), ((), 'tuple', 11), ((), 'tuple', 12), ((), 'tuple', 13), ((), 'tuple', 14), ((), 'tuple', 15), ((), 'tuple', 16)],
    'sitting_runner.CANNOT_RUN': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 4), ((), 'dict', 5), ((), 'dict', 6), ((), 'dict', 7)],
    'sitting_runner.CAPACITY_CLOSE': [((0, 1), 'tuple', 0), ((0, 1), 'tuple', 1)],
    'sitting_runner.CLOCK_RULES': [((0, 1), 'dict', 0), ((0, 1, 0, 1), 'tuple', 0), ((0, 1, 0, 1), 'tuple', 1), ((0, 1, 0, 1), 'tuple', 2), ((1, 1), 'dict', 0)],
    'sitting_runner.CONTROL_KEYS': [((), 'set', 0), ((), 'set', 1), ((), 'set', 2), ((), 'set', 3)],
    'sitting_runner.COORDINATOR_OPEN_WORDS': [((), 'tuple', 1)],
    'sitting_runner.CRASH_OF_AN_OLD_ONE': [((), 'dict', 0)],
    'sitting_runner.DECLINED': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2)],
    'sitting_runner.DEPLOYS': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3)],
    'sitting_runner.DEPLOY_AGAIN': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7), ((), 'tuple', 8)],
    'sitting_runner.DOUBT_KEYS': [((), 'set', 0), ((), 'set', 1), ((), 'set', 2), ((), 'set', 3), ((), 'set', 4), ((), 'set', 5), ((), 'set', 6), ((), 'set', 7), ((), 'set', 8), ((), 'set', 9), ((), 'set', 10), ((), 'set', 11)],
    'sitting_runner.DOUBT_KINDS': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3)],
    'sitting_runner.DOUBT_LOOK': [((), 'dict', 0), ((), 'dict', 1)],
    'sitting_runner.ENDS': [((0, 1), 'tuple', 0), ((0, 1), 'tuple', 1), ((1, 1), 'tuple', 0), ((1, 1), 'tuple', 1), ((2, 1), 'tuple', 0), ((2, 1), 'tuple', 1), ((3, 1), 'tuple', 0), ((3, 1), 'tuple', 1), ((4, 1), 'tuple', 0), ((4, 1), 'tuple', 1), ((5, 1), 'tuple', 0), ((5, 1), 'tuple', 1), ((6, 1), 'tuple', 0), ((6, 1), 'tuple', 1), ((7, 1), 'tuple', 0), ((7, 1), 'tuple', 1), ((8, 1), 'tuple', 0), ((8, 1), 'tuple', 1)],
    'sitting_runner.EVIDENCE_KINDS': [((0, 1, 2, 1), 'tuple', 0), ((1, 1, 2, 1), 'tuple', 0), ((2, 1, 2, 1), 'tuple', 0), ((3, 1, 2, 1), 'tuple', 0), ((4, 1), 'row', 2), ((4, 1), 'row', 3), ((5, 1), 'row', 2), ((5, 1), 'row', 3), ((9, 1, 2, 1), 'tuple', 3), ((9, 1, 2, 1), 'tuple', 4), ((16, 1, 2, 1), 'tuple', 0), ((17, 1, 2, 1), 'tuple', 1), ((19, 1, 2, 1), 'tuple', 0), ((21, 1, 2, 1), 'tuple', 0), ((22, 1, 2, 1), 'tuple', 0), ((23, 1), 'row', 3)],
    'sitting_runner.EXPORT_AND_NO_GUARD': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3)],
    'sitting_runner.FILLS_UP': [((), 'tuple', 0), ((), 'tuple', 1)],
    'sitting_runner.FOR_INFORMATION': [((), 'tuple', 0), ((), 'tuple', 1)],
    'sitting_runner.FIRST_DUE_STEPS': [((), 'tuple', 0), ((), 'tuple', 1)],
    'sitting_runner.GUARD_KEY_NAMES': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7)],
    'sitting_runner.GUARD_PLACES': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
    'sitting_runner.GUARD_SHARED_KEYS': [((), 'set', 0), ((), 'set', 1), ((), 'set', 2)],
    'sitting_runner.GUARD_TABLE': [((0, 1), 'dict', 1), ((0, 1), 'dict', 3), ((1, 1), 'dict', 1), ((1, 1), 'dict', 3), ((2, 1), 'dict', 3), ((3, 1), 'dict', 3), ((4, 1), 'dict', 3), ((5, 1), 'dict', 3), ((6, 1), 'dict', 3), ((7, 1), 'dict', 3), ((8, 1), 'dict', 1), ((8, 1), 'dict', 2), ((8, 1), 'dict', 3), ((9, 1), 'dict', 2), ((9, 1), 'dict', 3), ((10, 1), 'dict', 2), ((10, 1), 'dict', 3), ((11, 1), 'dict', 0), ((11, 1), 'dict', 2), ((11, 1), 'dict', 3), ((12, 1), 'dict', 0), ((12, 1), 'dict', 2), ((12, 1), 'dict', 3)],
    'sitting_runner.HEALTH_STEPS': [((), 'tuple', 5)],
    'sitting_runner.KEPT_NOWHERE': [((), 'dict', 0)],
    'sitting_runner.LOG_FIELDS': [((0, 1), 'tuple', 1), ((0, 1, 1), 'set', 0), ((0, 1, 1), 'set', 1), ((0, 1, 1), 'set', 2), ((0, 1, 1), 'set', 3), ((0, 1, 1), 'set', 4), ((1, 1), 'tuple', 1), ((1, 1, 1), 'set', 0), ((1, 1, 1), 'set', 1), ((1, 1, 1), 'set', 2), ((1, 1, 1), 'set', 3), ((1, 1, 1), 'set', 4), ((1, 1, 1), 'set', 5), ((1, 1, 1), 'set', 6), ((1, 1), 'tuple', 2), ((1, 1, 2), 'set', 0), ((1, 1, 2), 'set', 1), ((1, 1, 2), 'set', 2), ((1, 1, 2), 'set', 3), ((1, 1, 2), 'set', 4), ((1, 1, 2), 'set', 5), ((1, 1, 2), 'set', 6), ((1, 1, 2), 'set', 7), ((2, 1), 'tuple', 1), ((2, 1, 1), 'set', 0), ((2, 1, 1), 'set', 1), ((2, 1), 'tuple', 3), ((2, 1, 3), 'set', 0), ((2, 1, 3), 'set', 1), ((2, 1, 3), 'set', 2), ((2, 1, 3), 'set', 3), ((2, 1), 'tuple', 4), ((2, 1, 4), 'set', 0), ((2, 1, 4), 'set', 1), ((2, 1, 4), 'set', 2)],
    'sitting_runner.LOG_REFUSED': [((), 'set', 0), ((), 'set', 1), ((), 'set', 2), ((), 'set', 3)],
    'sitting_runner.NEEDS_THE_COMMAND_LINE': [((), 'tuple', 0), ((), 'tuple', 1)],
    'sitting_runner.NEVER_OURS': [((), 'tuple', 0), ((), 'tuple', 1)],
    'sitting_runner.NOT_JUDGED': [((), 'dict', 0)],
    'sitting_runner.OBSERVER_LAST_WORDS': [((), 'tuple', 1)],
    'sitting_runner.ORDERS': [((), 'set', 0), ((), 'set', 1), ((), 'set', 2), ((), 'set', 3), ((), 'set', 4)],
    'sitting_runner.OUR_FILES': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
    'sitting_runner.OWNER_HEALTH_KEYS': [((), 'set', 0), ((), 'set', 1)],
    'sitting_runner.OWNER_OPEN_WORDS': [((), 'tuple', 1), ((), 'tuple', 2)],
    'sitting_runner.OWNER_ORDER': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4)],
    'sitting_runner.OWN_VOLUME': [((), 'dict', 0), ((), 'dict', 1)],
    'sitting_runner.STAGED_EXTRA': [((), 'dict', 6), ((6, 1), 'set', 0)],
    'sitting_runner.STOP_EXIT': [((), 'dict', 0), ((), 'dict', 1)],
    'sitting_runner.TROUBLES': [((), 'dict', 0), ((0, 1), 'tuple', 0), ((0, 1), 'tuple', 1), ((), 'dict', 1), ((1, 1), 'tuple', 0), ((1, 1), 'tuple', 1), ((), 'dict', 2), ((2, 1), 'tuple', 0), ((2, 1), 'tuple', 1), ((), 'dict', 3), ((3, 1), 'tuple', 0), ((3, 1), 'tuple', 1), ((), 'dict', 4), ((4, 1), 'tuple', 0), ((4, 1), 'tuple', 1), ((), 'dict', 5), ((5, 1), 'tuple', 0), ((5, 1), 'tuple', 1), ((), 'dict', 6), ((6, 1), 'tuple', 0), ((6, 1), 'tuple', 1), ((), 'dict', 7), ((7, 1), 'tuple', 0), ((7, 1), 'tuple', 1), ((), 'dict', 8), ((8, 1), 'tuple', 0), ((8, 1), 'tuple', 1), ((), 'dict', 9), ((9, 1), 'tuple', 0), ((9, 1), 'tuple', 1), ((), 'dict', 10), ((10, 1), 'tuple', 0), ((10, 1), 'tuple', 1), ((), 'dict', 11), ((11, 1), 'tuple', 0), ((11, 1), 'tuple', 1), ((), 'dict', 12), ((12, 1), 'tuple', 0), ((12, 1), 'tuple', 1), ((), 'dict', 13), ((13, 1), 'tuple', 0), ((13, 1), 'tuple', 1), ((), 'dict', 14), ((14, 1), 'tuple', 0), ((14, 1), 'tuple', 1), ((), 'dict', 15), ((15, 1), 'tuple', 0), ((15, 1), 'tuple', 1), ((), 'dict', 16), ((16, 1), 'tuple', 0), ((16, 1), 'tuple', 1), ((), 'dict', 17), ((17, 1), 'tuple', 0), ((17, 1), 'tuple', 1), ((), 'dict', 18), ((18, 1), 'tuple', 0), ((18, 1), 'tuple', 1), ((), 'dict', 19), ((19, 1), 'tuple', 0), ((19, 1), 'tuple', 1), ((), 'dict', 20), ((20, 1), 'tuple', 0), ((20, 1), 'tuple', 1), ((), 'dict', 21), ((21, 1), 'tuple', 0), ((21, 1), 'tuple', 1), ((), 'dict', 22), ((22, 1), 'tuple', 0), ((22, 1), 'tuple', 1), ((), 'dict', 23), ((23, 1), 'tuple', 0), ((23, 1), 'tuple', 1), ((), 'dict', 24), ((24, 1), 'tuple', 0), ((24, 1), 'tuple', 1), ((), 'dict', 25), ((25, 1), 'tuple', 0), ((25, 1), 'tuple', 1), ((), 'dict', 26), ((26, 1), 'tuple', 0), ((26, 1), 'tuple', 1), ((), 'dict', 27), ((27, 1), 'tuple', 0), ((27, 1), 'tuple', 1), ((), 'dict', 28), ((28, 1), 'tuple', 0), ((28, 1), 'tuple', 1), ((), 'dict', 29), ((29, 1), 'tuple', 0), ((29, 1), 'tuple', 1), ((), 'dict', 30), ((30, 1), 'tuple', 0), ((30, 1), 'tuple', 1), ((), 'dict', 31), ((31, 1), 'tuple', 0), ((31, 1), 'tuple', 1), ((), 'dict', 32), ((32, 1), 'tuple', 0), ((32, 1), 'tuple', 1), ((), 'dict', 33), ((33, 1), 'tuple', 0), ((33, 1), 'tuple', 1), ((), 'dict', 34), ((34, 1), 'tuple', 0), ((34, 1), 'tuple', 1), ((), 'dict', 35), ((35, 1), 'tuple', 0), ((35, 1), 'tuple', 1), ((), 'dict', 36), ((36, 1), 'tuple', 0), ((36, 1), 'tuple', 1), ((), 'dict', 37), ((37, 1), 'tuple', 0), ((37, 1), 'tuple', 1)],
    'sitting_runner.WHILE_STAGED': [((), 'dict', 0), ((0, 1), 'tuple', 0), ((0, 1), 'tuple', 1), ((), 'dict', 1), ((1, 1), 'tuple', 0), ((1, 1), 'tuple', 1)],
    'sitting_runner._CORE': [((), 'tuple', 0), ((), 'tuple', 1), ((), 'tuple', 2), ((), 'tuple', 3), ((), 'tuple', 4), ((), 'tuple', 5), ((), 'tuple', 6), ((), 'tuple', 7)],
    'sitting_runner._IN_WORK': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
    'sitting_runner._IT_ENDED': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
    'sitting_runner._IT_RUNS': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
    'sitting_runner._NOT_BEGUN': [((), 'dict', 0), ((), 'dict', 1), ((), 'dict', 2), ((), 'dict', 3)],
}
