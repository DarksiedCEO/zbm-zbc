"""Round 18 (class D): EVERY module-level constant of the sitting's code as a literal, so that no test has to take one from the
code it checks. test_gate5_runner2_round18_tables compares each with the code, fails on a constant that is neither here nor in
oracle_excluded.py, and deletes every single entry of every table once to prove that each is noticed.

How it was made, plainly: written out from the code at round 18 and then read against the sources named in oracle_facts.py; it is
not a second derivation. It stops a later change from passing unseen; it cannot show that a value was right on that day. The
rows of export_rows.py, oracle_facts.py and the rehearsal do that. Form: see table_pins.Reader. Public values only."""

TABLES = {'sitting_runner': {'OWNER_ORDER': {'tuple': ['ledger', 'legal', 'compliance', 'finance', 'seo']},
                    'THE_LINES': 'every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest '
                                 'first, each copied whole, with the time and zone that stand before it (all lines with a '
                                 'time, or none)',
                    'ADMIN_COMMAND': '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py',
                    'UNDER_WAY_FIRST': 'Before you deploy an owner or the coordinator once the five were opened, look at the '
                                       'last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                                       'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes '
                                       'on, and a deployment would break it. Wait until the last line is none of these',
                    'REOPEN': 'one command opens all five again: in the container of the coordinator /opt/venv/bin/python -I '
                              '-B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. Otherwise '
                              'the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that service '
                              'once more (each of them, if several are named), then the same command; so also for every other '
                              'word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: '
                              'wait, then the same command. comes_first with a command: a backup had broken off; contact the '
                              'coordinator of this project before you give that one. Any other word: change nothing, contact '
                              'the coordinator of this project. Before you deploy an owner or the coordinator once the five '
                              'were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                              'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                              'deployment would break it. Wait until the last line is none of these',
                    'DIGEST': {'re': '"[A-Za-z_]*(?:sha256|[Dd]igest)"\\s*:\\s*"(?:sha256:)?[0-9a-f]{64}"', 'flags': 32},
                    'SEED_SHA256': 'bc6d371aa2703a231e03180b1c09907fc25a20dc09f44cdeb5a82f854df070f5',
                    'SEO_KILLED': {'set': ['ai_probe', 'audit', 'fetch', 'render']},
                    'PRODUCTION_COMMIT_FULL': '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a',
                    'HEX64': {'re': '[0-9a-f]{64}', 'flags': 32},
                    'SERVICE_NAME': {'re': '[a-z][a-z0-9-]{0,63}', 'flags': 32},
                    'VARIABLE_NAME': {'re': '[A-Z][A-Z0-9_]{0,127}', 'flags': 32},
                    'WRITER_NAME': {'re': '[a-z][a-z0-9-]{0,63}\\.[A-Z][A-Z0-9_]{0,127}', 'flags': 32},
                    'LEDGER_PATH': {'re': '/data/[A-Za-z0-9._/-]{1,255}', 'flags': 32},
                    'BAD_CHARS': {'re': '[\x00-\x08\x0b'
                                        '\x0c'
                                        '\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028'
                                        '-\u202e\u2060-\u2069\ufeff\ud800-\udfff\U000e0000-\U000e007f]',
                                  'flags': 32},
                    'PLAN_LIMIT': 4000000,
                    'EVIDENCE_LIMIT': 2000000,
                    'RECORD_LIMIT': 1000000,
                    'WRITER_STATE_LIMIT': 256000,
                    'WRITER_NAMES_LIMIT': 1000,
                    'CODE_LIMIT': 4000000,
                    'WRITER_ENTRY_SECONDS': 1800,
                    'WRITER_CALL_SECONDS': 5,
                    'WRITER_MARGIN_SECONDS': 600,
                    'WRITER_TIMEOUT_SECONDS': None,
                    'WRITER_SERVICES': 12,
                    'WRITER_WRITE_TIMEOUT_SECONDS': None,
                    'LA': 'America/Los_Angeles',
                    'COMMISSION_ONE_SHOT': '/usr/local/bin/zbm-entrypoint --port-var COMPLIANCE_PORT --state-dir-var '
                                           'COMPLIANCE_DATA_DIR -- /opt/venv/bin/python -B '
                                           '/app/deploy/gate5/compliance_commission.py --store /data/compliance --execute '
                                           '--confirm-empty-store --confirm-ingress-closed --ledger-phase '
                                           'legacy-pre-supervisor',
                    'LEGAL_TOKENS': {'tuple': ['COMPLIANCE_LEGAL_TOKEN', 'COMPLIANCE_LEGAL_CALLER_TOKEN']},
                    'GUARD_KEYS': {'set': ['captured_at', 'compliance_deployments', 'compliance_variable_names',
                                           'railway_config_apply_used']},
                    'STAGED_KEYS': {'set': ['captured_at', 'readback_matches_frozen_plan', 'staged_services',
                                            'unrelated_staged_changes']},
                    'DEPLOYMENT_ROW': {'set': ['deployment_commit', 'deployment_created_at', 'deployment_id', 'image_sha256']},
                    'REPOINT_FIELDS': {'set': ['before', 'branch_head_commit', 'deployment_commit', 'deployment_created_at',
                                               'deployment_id', 'image_sha256', 'source_branch', 'source_repo']},
                    'READBACK_FIELDS': {'set': ['captured_at', 'deployment_commit', 'deployment_created_at', 'deployment_id',
                                                'image_sha256', 'source_branch', 'source_repo']},
                    'LEDGER_FIELDS': {'set': ['ledger_log_path', 'restart_policy_after', 'restart_policy_before',
                                              'settings_changed', 'variable_names', 'volume_id', 'volume_mount_path']},
                    'GUARD_MALFORMED': 'GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN',
                    'IMAGE_SOURCE_FILES': {'tuple': ['services/compliance-py/Dockerfile', 'deploy/python/requirements.lock.txt',
                                                     'deploy/docker/zbm-entrypoint.sh', 'deploy/docker/maintenance/launcher.py',
                                                     'deploy/docker/maintenance/backup_config.py',
                                                     'deploy/docker/maintenance/app_env_names.json',
                                                     'deploy/docker/maintenance/cold_config.py',
                                                     'deploy/docker/maintenance/application-prerequisites.json',
                                                     'deploy/docker/maintenance/binary-manifest.json',
                                                     'deploy/gate5/compliance_commission.py']},
                    'IMAGE_SOURCE_DIRS': {'tuple': ['deploy/docker/maintenance/cold', 'services/compliance-py/src',
                                                    'services/compliance-py/seed']},
                    'IMAGE_SOURCE_COUNT': 126,
                    'IMAGE_SOURCE_DIGEST': '8c0d147b5b42c54651e78ca39f9440884215d2723808fdcd3a1e55a8e02eb243',
                    'FORBIDDEN_DURING_SITTING': {'tuple': ['railway config apply',
                                                           "accept-deploy beyond the current step's reviewed staged diff",
                                                           'deploying detection, ledger, orchestrator or stripe-gateway from '
                                                           'main']},
                    'MANIFEST': 'manifest.json',
                    'RECORD_FILE': {'re': 'rec-([0-9]{4})\\.json', 'flags': 32},
                    'PLAN_COPY': 'plan.json',
                    'DOUBT_ASIDE': {'re': '\\.doubt-[0-9a-f]{32}', 'flags': 32},
                    'DOUBT_FILE': {'re': 'guard-doubt-([0-9]{4})\\.json', 'flags': 32},
                    'RUN_DIR_FIXED': {'set': ['STOP', 'manifest.json', 'plan.json', 'writer-state.json']},
                    'MANIFEST_SCHEMA': 'gate5-run-manifest-v4',
                    'RECORD_SCHEMA': 'gate5-run-record-v3',
                    'RECORD_KEYS': {'set': ['at', 'code_sha256', 'evidence_sha256', 'facts', 'hmac', 'note', 'plan_sha256',
                                            'prev_record_sha256', 'run_id', 'schema', 'seq', 'status', 'step']},
                    'MANIFEST_KEYS': {'set': ['code', 'created_at', 'hmac', 'kind', 'plan_sha256', 'run_dir', 'run_dir_dev',
                                              'run_dir_ino', 'run_id', 'schema', 'sitting1', 'target']},
                    'SITTING1_KEYS': {'set': ['dir_id', 'head_seq', 'head_sha256', 'run_dir', 'run_id']},
                    'RECORD_STATUSES': {'tuple': ['UNKNOWN', 'PASS', 'FAIL', 'STOP']},
                    'ZERO': '0000000000000000000000000000000000000000000000000000000000000000',
                    'BASELINE_MAX_GAP': {'seconds': 21600.0},
                    'BASELINE_STALE': 'BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY',
                    'COMMISSION_KEYS': {'set': ['listener_started', 'log_sha256', 'passes', 'scheduler_started',
                                                'seed_approved', 'seed_sha256', 'state']},
                    'PASS_KEYS': {'set': ['existing_store', 'log_records', 'proposal_id']},
                    'PROPOSAL_ID': {'re': '[A-Za-z0-9][A-Za-z0-9:._-]{0,127}', 'flags': 32},
                    'RECEIPT_ID': {'re': '[A-Za-z0-9][A-Za-z0-9:._@-]{7,127}', 'flags': 32},
                    'OWNER_LOG_KEYS': {'set': ['supervisor_logs']},
                    'CONTROL_KEYS': {'set': ['alert_delivery_receipt_id', 'seo_capabilities_by_env', 'supervisor_logs',
                                             'through_the_coordinator']},
                    'OWNER_HEALTH_KEYS': {'set': ['control_authentication', 'native_health']},
                    'IMAGE_REF': {'re': '[a-z0-9][a-z0-9._/:-]{0,254}@sha256:[0-9a-f]{64}', 'flags': 32},
                    'COMMIT_KEYS': {'set': ['branch_head_commit', 'commitHash', 'deployment_commit', 'main_merge_commit',
                                            'reviewed_head_commit']},
                    'CAPACITY_CODES': {'set': ['ALL_FIVE_STORES_REQUIRED', 'FRESH_MEASUREMENT_REQUIRED', 'MEASUREMENT_SCHEMA',
                                               'NONNEGATIVE_BYTE_COUNTS_REQUIRED', 'STORE_MEASUREMENT_SCHEMA']},
                    'WRITER_BOOTSTRAP': 'import hashlib,os,signal,sys,types\n'
                                        'd,ws,cs,pp=sys.argv[1:5];pp=int(pp)\n'
                                        "if sys.platform.startswith('linux'):\n"
                                        ' import ctypes\n'
                                        ' if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGTERM,0,0,0)!=0:raise '
                                        'SystemExit(2)\n'
                                        'else:\n'
                                        ' signal.signal(signal.SIGALRM,lambda s,f:os.getppid()!=pp and '
                                        'os.kill(os.getpid(),signal.SIGTERM))\n'
                                        ' signal.setitimer(signal.ITIMER_REAL,0.5,0.5)\n'
                                        'if os.getppid()!=pp:raise SystemExit(2)\n'
                                        'def load(n,h):\n'
                                        " p=d+'/'+n\n"
                                        " with open(p,'rb') as f:b=f.read(4000001)\n"
                                        ' if len(b)>4000000 or hashlib.sha256(b).hexdigest()!=h:\n'
                                        "  sys.stderr.write('STOP: writer code does not match the run manifest; rollout "
                                        "HOLD.\\n');raise SystemExit(2)\n"
                                        ' return p,b\n'
                                        "cp,cb=load('credential_plan.py',cs)\n"
                                        "wp,wb=load('provision_operator.py',ws)\n"
                                        "m=types.ModuleType('credential_plan');m.__file__=cp\n"
                                        "sys.modules['credential_plan']=m\n"
                                        "exec(compile(cb,cp,'exec'),m.__dict__)\n"
                                        'sys.argv=[wp]+sys.argv[5:]\n'
                                        "g={'__name__':'__main__','__file__':wp,'__builtins__':__builtins__}\n"
                                        "exec(compile(wb,wp,'exec'),g)\n",
                    'WRITER_FLAGS': {'tuple': ['exclusive-sitting', 'production-branch-pinned', 'manual-sealing',
                                               'presence-manifest-current']},
                    'MOST_ROWS': 120,
                    'MOST_ITEMS': 30,
                    'MOST_TEXT': 1500,
                    'MOST_WORD': 200,
                    '_HELD_DIRS': {'dict': []},
                    'DIR_FD_WORKS': True,
                    '_BOUND': {'dict': []},
                    'SECRETISH': {'re': '[0-9a-fA-F]{32,}|(sk|rk|pk|whsec|re)_[A-Za-z0-9_]{8,}|-----BEGIN|\\$\\{\\{|gh[oprsu]_[A-Za-z0-9]{16}|github_pat_[A-Za-z0-9_]{16}|(?<![A-Za-z0-9])A[KS]IA[0-9A-Z]{16}',
                                  'flags': 32},
                    'THE_PAGE': 'Deployments, View logs, Details, Configuration, Deploy, Start command',
                    'STEPS': {'list': [{'dict': [['name', 'baseline'], ['kind', 'operator'], ['needs', {'tuple': []}],
                                                 ['actions',
                                                  {'tuple': ['Read-only inventory of zbm-zbc/production, every field of the '
                                                             'export stated explicitly (round 16: checklist "Export shape"; '
                                                             'null where Railway shows none)',
                                                             'Confirm environment created after 2025-10-16 and rollback '
                                                             'deployments still redeployable',
                                                             "Read back each service's source repo/branch/image; it must equal "
                                                             'the frozen plan (D07); detection, ledger, orchestrator and '
                                                             'stripe-gateway deploy commit 569b029; no start command on the '
                                                             'four owners (D03); schedules UNKNOWN stay untouched (D13)',
                                                             'Never run railway config apply (.railway/railway.ts) during the '
                                                             'sitting: it would reshape Compliance and re-source services',
                                                             'Close evidence is the raw baseline export: project, environment, '
                                                             "service and volume IDs must equal the frozen plan's; variable "
                                                             'names, domains and source repo/branch/image per service must '
                                                             'equal it; captured within 2 hours AND after this begin (round '
                                                             '10b: export after `begin baseline`, close within 30 minutes)',
                                                             'Sitting-start image source check (runner, at close): in this '
                                                             'checkout every file the Compliance Dockerfile copies into the '
                                                             'image (services/compliance-py/Dockerfile, '
                                                             'deploy/python/requirements.lock.txt, '
                                                             'deploy/docker/zbm-entrypoint.sh, '
                                                             'deploy/docker/maintenance/launcher.py, '
                                                             'deploy/docker/maintenance/backup_config.py, '
                                                             'deploy/docker/maintenance/app_env_names.json, '
                                                             'deploy/docker/maintenance/cold_config.py, '
                                                             'deploy/docker/maintenance/application-prerequisites.json, '
                                                             'deploy/docker/maintenance/binary-manifest.json, '
                                                             'deploy/gate5/compliance_commission.py, '
                                                             'deploy/docker/maintenance/cold, services/compliance-py/src, '
                                                             'services/compliance-py/seed) plus the Dockerfile is '
                                                             'byte-identical to f5fa44b6 (one digest pinned in the runner; the '
                                                             'vendored restic binary is pinned by the Dockerfile); the image '
                                                             'filesystem itself is not inspected']}],
                                                 ['rollback', 'None: read-only.'], ['evidence', 'baseline'], ['pre', None],
                                                 ['pre_export', None]]},
                                       {'dict': [['name', 'decisions'], ['kind', 'local'], ['needs', {'tuple': ['baseline']}],
                                                 ['actions',
                                                  {'tuple': ['No open_decisions.json entry is OPEN or RECOMMENDED; DEFERRED '
                                                             'and FOUNDER_CONFIRMATION_REQUIRED entries do not block this step '
                                                             'but still block every step they list (named by status in the '
                                                             'closing note); frozen plan bytes, code manifest and inputs '
                                                             'unchanged',
                                                             'Founder approval (round 9, round 10): the runner prints EVERY '
                                                             'decision (id, status, the steps it blocks, its full text, fp); '
                                                             'Andre checks the whole list, then types on this Mac the fp of '
                                                             'EVERY decision, whatever its status, one prompt each (zero '
                                                             'decisions refuse); the typed fps and the whole decision set are '
                                                             'recorded',
                                                             'Any change to open_decisions.json on disk refuses '
                                                             'CODE_DRIFT:open_decisions.json at the next begin/close (the file '
                                                             'is in the run manifest, checked first); after the decisions PASS '
                                                             'a second check recomputes the set from the pinned bytes and '
                                                             'refuses DECISIONS_CHANGED if it differs from the recorded one']}],
                                                 ['rollback', 'None.'], ['evidence', 'decisions'], ['pre', None],
                                                 ['pre_export', None]]},
                                       {'dict': [['name', 'production-branch-repoint'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['decisions']}],
                                                 ['actions',
                                                  {'tuple': ['Branch production exists on DarksiedCEO/zbm-zbc with head '
                                                             '569b029 (D07)',
                                                             'Custody check (round 15), before this first step that cannot be '
                                                             'undone: begin lists every value the writer could ask for at '
                                                             'secret-provision (the new backup/alert values and every existing '
                                                             'credential: the runner cannot see which are Sealed) and asks, '
                                                             'one by one, HELD <name> <chain head>: you hold a copy in the '
                                                             'password manager. Anything else refuses CUSTODY_NOT_CONFIRMED '
                                                             'and nothing is begun',
                                                             'Before begin (round 20): the image digest each of the four '
                                                             'services runs now, with its deployment_commit (all 40 '
                                                             'characters), deployment_id and deployment_created_at, in a file '
                                                             'of its own (begin --evidence); take each digest from the page of '
                                                             'that service, with its deployment_status (it must be the '
                                                             'deployment that RUNS), and the value of LEDGER_LOG_PATH that the '
                                                             'service ledger has now (ledger_log_path)',
                                                             'Stage source branch=production for detection, ledger, '
                                                             'orchestrator, stripe-gateway only; nothing else staged; approve; '
                                                             'commit',
                                                             "If the commit started a new build, redeploy each service's "
                                                             'recorded pre-repoint deployment (same image)',
                                                             'Read back per service: branch production, branch head and '
                                                             'deployment commit 569b029, image digest unchanged; Ledger: same '
                                                             'volume at /data, LEDGER_LOG_PATH as ledger-switch sets it, '
                                                             'variable names, restart policy and all other settings unchanged; '
                                                             'captured_at = the instant of this readback (after this begin, at '
                                                             'most 30 minutes old); record new rollback deployment IDs: per '
                                                             'service deployment_id and deployment_created_at (round 19: '
                                                             "Railway's own creation time; either the deployment the baseline "
                                                             'export showed or a newer one)',
                                                             'Per service also `before`: the deployment that ran when you read '
                                                             'the file of this begin (id, creation time, commit, image '
                                                             'digest), read on Railway once more, not copied from the file of '
                                                             'the begin. Where it differs from that file, the close asks about '
                                                             'it (round 21): a file copied wrong at the begin is no obstacle, '
                                                             'a changed image is',
                                                             'Begin first rehearses every later step in memory (round 18): the '
                                                             'evidence an honest operator would give, built from the frozen '
                                                             "plan and local git, goes through each step's own begin and close "
                                                             'checks. A refusal there is a refusal here, before anything is '
                                                             'typed: NOT_READY:<step>:<code>. It also refuses when the '
                                                             'baseline PASS is more than 3 h 30 min old (6 h minus 2 h 30 min '
                                                             'for the steps up to the next full comparison, new-resources). '
                                                             'Fetch main first: the lane must not be merged yet and main must '
                                                             'not have moved past the reviewed head. What cannot be known '
                                                             'early is listed in the checklist (Round 18)']}],
                                                 ['rollback',
                                                  'Stage source branch back to its frozen value for the affected service; '
                                                  'redeploy its recorded pre-repoint deployment; read back commit 569b029.'],
                                                 ['evidence', 'repoint'], ['pre', 'images_before'], ['pre_export', None]]},
                                       {'dict': [['name', 'merge'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['production-branch-repoint']}],
                                                 ['actions',
                                                  {'tuple': ['Approve exact reviewed head and CI; squash merge: main no longer '
                                                             'reaches the four production-branch services (D07)',
                                                             'Read back: detection, ledger, orchestrator, stripe-gateway still '
                                                             'deploy DarksiedCEO/zbm-zbc '
                                                             'production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a with the '
                                                             'image digest recorded at the repoint; one deployment id per '
                                                             'service, all different (an id recorded earlier for another '
                                                             'service refuses); each row captured after this begin, at most 30 '
                                                             'minutes old; the ids are recorded; each with its '
                                                             'deployment_created_at: the deployment the repoint readback '
                                                             'showed, or a newer one if something redeployed the service since '
                                                             '(it is named, round 19); operator attestation result PASS']}],
                                                 ['rollback',
                                                  'Revert commit on main; redeploy the recorded post-repoint deployment of any '
                                                  'service that left production@569b029.'],
                                                 ['evidence', 'production_readback'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'new-resources'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['merge']}],
                                                 ['actions',
                                                  {'tuple': ['ADOPT (round 12, path A): the first sitting (Nov 21) already '
                                                             'created compliance, coordinator, observer, backup-trigger and '
                                                             'the EMPTY client-portal, and the compliance/coordinator/observer '
                                                             'volumes. Create nothing, delete nothing, stage nothing',
                                                             'After this begin, export production (the same export as the '
                                                             'baseline) and close with it: every service and volume id must '
                                                             "equal the frozen plan's; each adopted volume mounted on its role "
                                                             "at the plan's path (/data compliance, /volume coordinator and "
                                                             'observer), us-west2, 5000 MB; client-portal still empty (D01: no '
                                                             'source, domain or variables); no staged changes. The adopted ids '
                                                             'are recorded for every later step']}],
                                                 ['rollback', 'None: read-only.'], ['evidence', 'adopt'], ['pre', None],
                                                 ['pre_export', None]]},
                                       {'dict': [['name', 'closed-configuration'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['new-resources']}],
                                                 ['actions',
                                                  {'tuple': ['Begin and close refuse if the latest full comparison of '
                                                             'production (the new-resources PASS) is more than 6 hours old '
                                                             '(BASELINE_STALE). Sitting 1 is one continuous session (D12): '
                                                             'after production-branch-repoint there is NO fresh-run recovery '
                                                             '(its readback evidence is single-use); if BASELINE_STALE '
                                                             'appears, stop and contact the coordinator',
                                                             'At this PASS the runner prints the deadline for '
                                                             'control-activation and schedule-activation (one hour before the '
                                                             'first due: 02:00 PST / 03:00 PDT on the next Los Angeles '
                                                             'morning); status shows it too',
                                                             'CONVERGE (round 12-14, path A): begin needs a fresh production '
                                                             'export (after the last record); the runner compares it in full '
                                                             'with the state the phase must reach. Every difference must be '
                                                             "one the frozen plan's own closed-configuration operations "
                                                             'remove; any other refuses CONVERGE_BEGIN_DRIFT:<what>, nothing '
                                                             'begun (round 17). The table shows exactly those differences, one '
                                                             "row each (DELETE only for the frozen plan's delete operations), "
                                                             'then every variable to stage (all again: the Nov 22 staging is '
                                                             'not trusted)',
                                                             "Stage the frozen plan's closed-configuration operations: "
                                                             'per-role source/settings/disabled variables '
                                                             '(BACKUP_LAUNCH_ENABLED=0) and the deletes; Ledger is NOT staged '
                                                             '(D06); observer BACKUP_FIRST_DUE_UTC_SECONDS = 11:00 UTC on the '
                                                             'day after the America/Los_Angeles date of THIS close (D12; the '
                                                             'Nov 22 value is not reused). The staged services must include '
                                                             'every role with a difference in the table (recorded at begin)',
                                                             'Compare staged diff to the printed diff and keep it (its old '
                                                             'side is what a rollback puts back); separate approval; press '
                                                             'Deploy for the staged changes: only that brings a start command '
                                                             'alive, never a Redeploy. Then open the newest deployment of '
                                                             'coordinator, observer and backup-trigger, each on its own page '
                                                             '(Deployments, View logs, Details, Configuration, Deploy, Start '
                                                             'command): it shows what that deployment runs, the settings do '
                                                             'not',
                                                             'Close evidence: the staged readback, own_start_commands '
                                                             '(captured_at and, for each of these three, deployment_id and '
                                                             'start_command as its own page shows them), the chosen '
                                                             'backup_first_due_utc_seconds (checked and recorded), '
                                                             'converged_export (a fresh export after the commit, compared with '
                                                             'the plan by the one comparison: the PASS note names exactly the '
                                                             'fields compared and not compared; checklist "Comparison rules") '
                                                             'and converged_values (written by '
                                                             'deploy/gate5/converged_values_readback.py after the commit: the '
                                                             "plan's non-secret values, read back)"]}],
                                                 ['rollback',
                                                  'Before the commit: discard the staged changes, nothing else. After it: '
                                                  'first put source, settings and variables of the touched services back to '
                                                  'the old side of the kept staged diff, compare, then press Deploy for that. '
                                                  'Never Redeploy an older deployment instead: it takes the new variables.'],
                                                 ['evidence', 'staged'], ['pre', 'converge'], ['pre_export', None]]},
                                       {'dict': [['name', 'secret-provision'], ['kind', 'writer'],
                                                 ['needs', {'tuple': ['closed-configuration']}],
                                                 ['actions',
                                                  {'tuple': ['Begin needs the inventory export (R14-Q1): a fresh production '
                                                             'export captured after the closed-configuration PASS, with '
                                                             'nothing staged anywhere (D04); the binding (writer_binding.py, '
                                                             'built from that same export) must list exactly its variable '
                                                             'names per service',
                                                             'provision_operator.py --apply with four confirmations; hidden '
                                                             'input on this terminal only',
                                                             'R14-Q1: the writer first runs a read-only preflight (reads, '
                                                             'every names check, every hidden entry, the plan); nothing is '
                                                             'recorded and no one-time latch is taken until it reports READY. '
                                                             'If it stops before READY (refusal, a wrong entry three times, '
                                                             'Ctrl-C), begin refuses WRITER_PREFLIGHT_NOTHING_BEGUN and the '
                                                             'step can be begun again',
                                                             'Round 13 (option A): when production has none of a backup/alert '
                                                             'value, the writer asks for it and creates it: coordinator '
                                                             'BACKUP_RESTIC_PASSWORD (32-128 characters), BACKUP_B2_KEY_ID (at '
                                                             'least 10), BACKUP_B2_APPLICATION_KEY (at least 20) and observer '
                                                             'BACKUP_RESEND_API_KEY (at least 32 characters); begin lists them '
                                                             'under writer_will_ask_for. Type each from the password manager, '
                                                             'twice, hidden; never paste it anywhere else; evidence carries '
                                                             'names only']}],
                                                 ['rollback',
                                                  'Reconcile names-only state against fresh remote names; never rerun; prepare '
                                                  'separately approved continuation.'],
                                                 ['evidence', 'writer_state'], ['pre', 'inventory'], ['pre_export', None]]},
                                       {'dict': [['name', 'secret-commit'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['secret-provision']}],
                                                 ['actions',
                                                  {'tuple': ['Begin needs Compliance guard evidence: every Compliance '
                                                             'deployment stopped at config.load, one row each with exactly the '
                                                             'keys deployment_status and stopped_at (a file of another shape '
                                                             'is refused: correct it and begin again); COMPLIANCE_LEGAL_URL '
                                                             'absent and both Legal tokens present; no railway config apply. '
                                                             'And, as its own file (--production-export, round 18), a fresh '
                                                             'full production export, more than 60 s after the writer PASS and '
                                                             'right before or after the guard (round 21: both must show the '
                                                             'same status and names of Compliance), equal to the '
                                                             "closed-configuration state plus exactly the writer's names (all "
                                                             'in variableNames, or all listed as plain names in stagedChanges '
                                                             'if Railway shows them staged)',
                                                             'Staged diff contains exactly the writer names from '
                                                             'writer-state.json and nothing else (D04); approve; commit; close '
                                                             'evidence lists those staged names (compared with '
                                                             'writer-state.json and with the begin export) and '
                                                             'live_variable_names: after the commit, every variable name each '
                                                             'written service has in production (names only: they do not prove '
                                                             'the values), with its own live_names_captured_at after this '
                                                             'begin (round 19)',
                                                             'Read back (round 15: the runner checks commit AND deployment '
                                                             'ids): legacy Ledger, orchestrator, stripe-gateway and detection '
                                                             'each show repo DarksiedCEO/zbm-zbc, branch production, '
                                                             'deployment commit 569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a, the '
                                                             'image digest recorded at the repoint (D06, D07), a deployment id '
                                                             'and a captured_at after this begin and at most 30 minutes old; '
                                                             'the four ids must differ, an id recorded earlier for another '
                                                             'service refuses, and each of the four that this commit staged '
                                                             'must show a deployment id not recorded at any earlier step '
                                                             '(READBACK_REPLAYED) nor shown by the begin export, created after '
                                                             'this begin (deployment_created_at, round 19); a service the '
                                                             'commit did not touch shows the deployment seen last, or a newer '
                                                             'one (it is named); the ids are recorded; zero staged changes '
                                                             'remain']}],
                                                 ['rollback',
                                                  'Do not discard: writes are durable. Reconcile names against '
                                                  'writer-state.json; redeploy recorded rollback deployments if a build '
                                                  'changed.'],
                                                 ['evidence', 'secret_commit'], ['pre', 'compliance_guard'],
                                                 ['pre_export', 'writer_export']]},
                                       {'dict': [['name', 'compliance-commission'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['secret-commit']}],
                                                 ['actions',
                                                  {'tuple': ['First of all, while nothing is staged: the legacy Ledger runs '
                                                             'production@569b029 with the committed compliance-py grant; '
                                                             'redeploy its CURRENT deployment only if the commit did not '
                                                             'restart it (D06). Once the one-shot is staged, no Deploy and no '
                                                             'Redeploy before the GO of this step',
                                                             'Before begin, staged only (not committed): on Compliance, '
                                                             'LEDGER_SERVICE_URL=http://ledger.railway.internal:8090 and start '
                                                             'command = the exact compliance_README one-shot; begin refuses '
                                                             'unless the staged readback shows both and nothing else, plus the '
                                                             'Compliance guard (its rows as at secret-commit: exactly '
                                                             'deployment_status and stopped_at). And, as its own file '
                                                             '(--production-export, round 21), a fresh full production export, '
                                                             'taken after the secret-commit PASS and right before or after the '
                                                             'guard: both must show the same status and the same names of '
                                                             'Compliance. Take it before you stage the one-shot, or list the '
                                                             'staged name LEDGER_SERVICE_URL in stagedChanges (names only)',
                                                             'Compliance: press Deploy for the staged one-shot and URL: that '
                                                             'commit starts it, once (restart NEVER). Do not press Redeploy or '
                                                             'Restart, and deploy nothing a second time. Capture the '
                                                             'COMMISSIONED_CLOSED output',
                                                             'Then stage the start command back to none and press Deploy for '
                                                             'that as well (D11). This new deployment runs the normal command '
                                                             'and ends at config.load: that is right, the Legal URL comes at '
                                                             'routing. Open it on Railway: Deployments, View logs, Details, '
                                                             'Configuration, Deploy, Start command: it must show none. That '
                                                             'page shows what this deployment runs; the settings of the '
                                                             'service do not. LEDGER_SERVICE_URL stays until ledger-switch',
                                                             'Close evidence is the COMMISSIONED_CLOSED output object exactly '
                                                             'as compliance_commission.py prints it (both passes, same '
                                                             'proposal id, log_sha256) plus start_command_readback: null (D11 '
                                                             'restored) and its start_command_captured_at, read after the last '
                                                             'commit of this step, and after_the_one_shot: that second '
                                                             'deployment: deployment_id, deployment_created_at (after '
                                                             'committed_at), start_command null as its own page shows it, '
                                                             'log_ends_at "config.load", captured_at; and committed_at (round '
                                                             '22: it is null before the one-shot too); Railway deployment '
                                                             "status is never proof. The guard's Compliance names at begin are "
                                                             'the WHOLE list (round 19)']}],
                                                 ['rollback',
                                                  'Stop Compliance; leave store untouched for inspection; legacy Ledger '
                                                  'unchanged.'],
                                                 ['evidence', 'commission'], ['pre', 'commission_guard'],
                                                 ['pre_export', 'commission_export']]},
                                       {'dict': [['name', 'ledger-switch'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['compliance-commission']}],
                                                 ['actions',
                                                  {'tuple': ['After COMMISSIONED_CLOSED: stage the Ledger owner change and the '
                                                             'removal of LEDGER_SERVICE_URL from Compliance; compare against '
                                                             'frozen plan; keep the staged diff, its old side with the values '
                                                             'is what a rollback puts back; separate approval; press Deploy '
                                                             'for the staged changes, never commit without deploying: only '
                                                             'this Deploy starts the owner image, routing repeats it',
                                                             'Close evidence: staged services exactly ledger and compliance '
                                                             '(captured_at), plus the names-only Compliance variable readback '
                                                             'after the commit with its own compliance_names_captured_at; '
                                                             'LEDGER_SERVICE_URL must be absent. The export of the close must '
                                                             'show the new deployment of the Ledger, and that it runs (look at '
                                                             'its health too)']}],
                                                 ['rollback',
                                                  'First way, the fastest, nothing is built: press Rollback on the recorded '
                                                  'legacy Ledger deployment (the newest one of before this step). Railway '
                                                  'starts it with its old variables and its old start command. Then open the '
                                                  'new deployment on its own page (Deployments, View logs, Details, '
                                                  'Configuration, Deploy, Start command) and look that the Ledger runs and '
                                                  'that it answers at its old address. Until you put them back, the settings '
                                                  'go on showing the new values, and any Deploy or Redeploy would start the '
                                                  'Ledger with PORT 27001. Then put everything back to the old side of the '
                                                  'kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and '
                                                  'LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of '
                                                  'this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: '
                                                  'DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining '
                                                  'and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit '
                                                  'that without deploying (Alt + Deploy): the right Ledger runs already. '
                                                  'Second way: Only if Railway offers no Rollback for that deployment, put the '
                                                  'same things back and compare, then press Deploy; that can build anew, so '
                                                  'read back production@569b029, the volume at /data and a healthy Ledger. '
                                                  'Never Redeploy the legacy deployment: it would take the new variables. If '
                                                  'neither way works: nothing else, contact the coordinator.'],
                                                 ['evidence', 'ledger_switch'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'routing'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['ledger-switch']}],
                                                 ['actions',
                                                  {'tuple': ['Staged routing phase is the only URL writer (D02); existing '
                                                             'public domains stay (D08); compare the raw staged diff, not CLI '
                                                             'list output (D05); approve; commit',
                                                             'First the Ledger, which this step changes nothing on: open its '
                                                             'newest deployment. It must be the one that the Deploy of '
                                                             'ledger-switch made, with the owner image; then press Redeploy on '
                                                             'that row. If it is an older one, press nothing: it would start '
                                                             'the legacy Ledger with PORT 27001; contact the coordinator. Look '
                                                             'at its health before you go on: the other three ask it',
                                                             'Read back the Ledger: image-sourced, digest equal to the owner '
                                                             'image the ledger-switch phase set',
                                                             'Then redeploy CURRENT deployments of orchestrator, '
                                                             'stripe-gateway, detection (production@569b029); never rebuild '
                                                             'from main; read back repo DarksiedCEO/zbm-zbc, branch '
                                                             'production, deployment commit '
                                                             '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a and the image digest '
                                                             'recorded at the repoint (D07)',
                                                             'All four deployments are new: created after this begin '
                                                             '(deployment_created_at, round 19), ids never seen before, and '
                                                             'all four run (the export of the close shows it)']}],
                                                 ['rollback',
                                                  'First put the recorded URL names back to their pre-sitting references and '
                                                  'compare, then press Deploy for that: a Redeploy leaves out what is only '
                                                  'staged, and the callers would go on asking the new address. Then read back '
                                                  'orchestrator, stripe-gateway and detection: production@569b029, never a '
                                                  'build from main.'],
                                                 ['evidence', 'routing'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-limits'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['routing']}],
                                                 ['actions',
                                                  {'tuple': ['Stage approved limits on ledger, legal, finance, seo; the '
                                                             'operator reads back effective byte limits (not checked by the '
                                                             'runner: close evidence is the staged-services readback); '
                                                             'approve; press Deploy for the staged limits, never commit '
                                                             'without deploying: nobody knows whether a later Redeploy brings '
                                                             'limits']}],
                                                 ['rollback',
                                                  'Put the limits back to the old side of the staged diff (recorded at '
                                                  'baseline as UNKNOWN unless exposed), then press Deploy for that.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-activation:ledger'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-limits']}],
                                                 ['actions',
                                                  {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on ledger; press Deploy for it '
                                                             '(not Redeploy). Now only its supervisor runs; ledger itself '
                                                             'starts at control-activation, when the coordinator opens all '
                                                             'five. So no caller gets an answer from it, and that is right '
                                                             'here. Its /health answers 200 with "open":false: that proves '
                                                             'nothing',
                                                             'Open the log of that new deployment on Railway. Its last line '
                                                             'with ZBM_BACKUP must say: member ledger, phase CLOSED, fenced '
                                                             'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                             'did not start; the reason stands in that line. Put the cause '
                                                             'right and press Deploy again: that is allowed here. Any other '
                                                             'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                             'contact the coordinator',
                                                             'Close evidence: staged service ledger only, plus '
                                                             'supervisor_logs: ledger with the deployment_id and '
                                                             'deployment_created_at of that deployment, captured_at (when you '
                                                             'read it) and lines: every line with ZBM_BACKUP in the log of '
                                                             'that deployment, from its start on, the oldest first, each '
                                                             'copied whole, with the time and zone that stand before it (all '
                                                             'lines with a time, or none)']}],
                                                 ['rollback',
                                                  'Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop '
                                                  'activation order. It serves again then, at its own address.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-activation:legal'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-activation:ledger']}],
                                                 ['actions',
                                                  {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on legal; press Deploy for it (not '
                                                             'Redeploy). Now only its supervisor runs; legal itself starts at '
                                                             'control-activation, when the coordinator opens all five. So no '
                                                             'caller gets an answer from it, and that is right here. Its '
                                                             '/health answers 200 with "open":false: that proves nothing',
                                                             'Open the log of that new deployment on Railway. Its last line '
                                                             'with ZBM_BACKUP must say: member legal, phase CLOSED, fenced '
                                                             'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                             'did not start; the reason stands in that line. Put the cause '
                                                             'right and press Deploy again: that is allowed here. Any other '
                                                             'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                             'contact the coordinator',
                                                             'Close evidence: staged service legal only, plus supervisor_logs: '
                                                             'legal with the deployment_id and deployment_created_at of that '
                                                             'deployment, captured_at (when you read it) and lines: every line '
                                                             'with ZBM_BACKUP in the log of that deployment, from its start '
                                                             'on, the oldest first, each copied whole, with the time and zone '
                                                             'that stand before it (all lines with a time, or none)']}],
                                                 ['rollback',
                                                  'Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop '
                                                  'activation order. It ends by itself then, until routing and ledger-switch '
                                                  'are taken back too: it finds no Ledger. That is no new fault.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-activation:compliance'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-activation:legal']}],
                                                 ['actions',
                                                  {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on compliance; press Deploy for it '
                                                             '(not Redeploy). Now only its supervisor runs; compliance itself '
                                                             'starts at control-activation, when the coordinator opens all '
                                                             'five. So no caller gets an answer from it, and that is right '
                                                             'here. Its /health answers 200 with "open":false: that proves '
                                                             'nothing',
                                                             'Open the log of that new deployment on Railway. Its last line '
                                                             'with ZBM_BACKUP must say: member compliance, phase CLOSED, '
                                                             'fenced false, reason NEW. Then the next owner. '
                                                             '"phase":"REFUSED": it did not start; the reason stands in that '
                                                             'line. Put the cause right and press Deploy again: that is '
                                                             'allowed here. Any other reason or phase (EARLIER_RUN, fenced '
                                                             'true): change nothing, contact the coordinator',
                                                             'Close evidence: staged service compliance only, plus '
                                                             'supervisor_logs: compliance with the deployment_id and '
                                                             'deployment_created_at of that deployment, captured_at (when you '
                                                             'read it) and lines: every line with ZBM_BACKUP in the log of '
                                                             'that deployment, from its start on, the oldest first, each '
                                                             'copied whole, with the time and zone that stand before it (all '
                                                             'lines with a time, or none)']}],
                                                 ['rollback',
                                                  'Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop '
                                                  'activation order. It ends by itself then, until routing and ledger-switch '
                                                  'are taken back too: it finds no Ledger. That is no new fault.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-activation:finance'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-activation:compliance']}],
                                                 ['actions',
                                                  {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on finance; press Deploy for it '
                                                             '(not Redeploy). Now only its supervisor runs; finance itself '
                                                             'starts at control-activation, when the coordinator opens all '
                                                             'five. So no caller gets an answer from it, and that is right '
                                                             'here. Its /health answers 200 with "open":false: that proves '
                                                             'nothing',
                                                             'Open the log of that new deployment on Railway. Its last line '
                                                             'with ZBM_BACKUP must say: member finance, phase CLOSED, fenced '
                                                             'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                             'did not start; the reason stands in that line. Put the cause '
                                                             'right and press Deploy again: that is allowed here. Any other '
                                                             'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                             'contact the coordinator',
                                                             'Close evidence: staged service finance only, plus '
                                                             'supervisor_logs: finance with the deployment_id and '
                                                             'deployment_created_at of that deployment, captured_at (when you '
                                                             'read it) and lines: every line with ZBM_BACKUP in the log of '
                                                             'that deployment, from its start on, the oldest first, each '
                                                             'copied whole, with the time and zone that stand before it (all '
                                                             'lines with a time, or none)']}],
                                                 ['rollback',
                                                  'Stage BACKUP_LAUNCH_ENABLED=0 on finance, press Deploy for it; stop '
                                                  'activation order. It ends by itself then, until routing and ledger-switch '
                                                  'are taken back too: it finds no Ledger. That is no new fault.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'owner-activation:seo'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-activation:finance']}],
                                                 ['actions',
                                                  {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on seo; press Deploy for it (not '
                                                             'Redeploy). Now only its supervisor runs; seo itself starts at '
                                                             'control-activation, when the coordinator opens all five. So no '
                                                             'caller gets an answer from it, and that is right here. Its '
                                                             '/health answers 200 with "open":false: that proves nothing',
                                                             'Open the log of that new deployment on Railway. Its last line '
                                                             'with ZBM_BACKUP must say: member seo, phase CLOSED, fenced '
                                                             'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                             'did not start; the reason stands in that line. Put the cause '
                                                             'right and press Deploy again: that is allowed here. Any other '
                                                             'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                             'contact the coordinator',
                                                             'Close evidence: staged service seo only, plus supervisor_logs: '
                                                             'seo with the deployment_id and deployment_created_at of that '
                                                             'deployment, captured_at (when you read it) and lines: every line '
                                                             'with ZBM_BACKUP in the log of that deployment, from its start '
                                                             'on, the oldest first, each copied whole, with the time and zone '
                                                             'that stand before it (all lines with a time, or none)']}],
                                                 ['rollback',
                                                  'Stage BACKUP_LAUNCH_ENABLED=0 on seo, press Deploy for it; stop activation '
                                                  'order. It serves again then, at its own address.'],
                                                 ['evidence', 'seo_activation'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'control-activation'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['owner-activation:seo']}],
                                                 ['actions',
                                                  {'tuple': ['Enable coordinator, then observer and alerts; deploy each after '
                                                             'this begin (round 20: the end state must show it). The first '
                                                             'start of the coordinator opens all five owners: its log must say '
                                                             'phase OPEN, open true, reason OPENED or FOUND_OPEN, and the log '
                                                             'of each owner must end with phase OPEN, fenced false. While the '
                                                             'observer does not run yet, '
                                                             'NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE comes after it: '
                                                             'that is right then, deploy the observer; within a minute of its '
                                                             'start the log of the coordinator ends with FOUND_OPEN, and only '
                                                             'that closes the step',
                                                             'Two ways, and capacity asks for no redeploy after either (round '
                                                             '22): commit both once without deploying, then deploy the '
                                                             'coordinator, look at its log, then the observer with its alerts; '
                                                             'or commit and deploy the coordinator, look at its log, then '
                                                             'commit and deploy the observer with its alerts, and give '
                                                             'committed_at for each: {service: time}',
                                                             'If the coordinator ended before it opened anything: read the '
                                                             'reason in its log and put the cause right. An owner whose log '
                                                             'says fenced true: deploy that owner once more, first of all. '
                                                             'Then deploy the coordinator once more: it begins again by '
                                                             'itself. If it ends a second time: change nothing, contact the '
                                                             'coordinator of this project. If it stays up and its log stands '
                                                             'still at another reason than OPENED or FOUND_OPEN: one command '
                                                             'opens all five again: in the container of the coordinator '
                                                             '/opt/venv/bin/python -I -B '
                                                             '/opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: '
                                                             'all five are open. Otherwise the line before says why: '
                                                             'OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
                                                             'service once more (each of them, if several are named), then the '
                                                             'same command; so also for every other word that ends with '
                                                             'DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                             'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                             'comes_first with a command: a backup had broken off; contact the '
                                                             'coordinator of this project before you give that one. Any other '
                                                             'word: change nothing, contact the coordinator of this project. '
                                                             'Before you deploy an owner or the coordinator once the five were '
                                                             'opened, look at the last line in the log of the coordinator. '
                                                             'BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or '
                                                             'OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                                                             'deployment would break it. Wait until the last line is none of '
                                                             'these',
                                                             'Then one authorized request through the coordinator: GET '
                                                             'http://coordinator.railway.internal:27001/seo/v1/status, sent '
                                                             'from the container of seo (the command stands in the checklist). '
                                                             'It must answer 200, and kill_switches.capabilities_by_env must '
                                                             'include audit, fetch, render, ai_probe (D16). End that ssh '
                                                             'session afterwards: while one is open an owner is not opened '
                                                             'again (ANOTHER_PROCESS_IN_ITS_CONTAINER in the log of the '
                                                             'coordinator)',
                                                             'Then the test alert, in the container of the observer: '
                                                             '/opt/venv/bin/python -I -B '
                                                             '/opt/zbm-maintenance/admin_launcher.py test-alert 1. It must say '
                                                             'ACCEPTED, and both mails (subject "ZBM backup: TEST") must '
                                                             'arrive. PENDING, UNKNOWN or FAILED: the observer tries that mail '
                                                             'again by itself for an hour, so within that hour give the same '
                                                             'command again after some minutes: that begins nothing new. '
                                                             'Later, or if you are not sure: look at the mail provider, then '
                                                             'take the next number (eight in all), because after the hour the '
                                                             'same number sends nothing any more. The next number also after '
                                                             'the observer was deployed again: one that was accepted before '
                                                             'writes no line any more. Any other mail of the observer than '
                                                             'TEST: do what that mail says first, another test alert does not '
                                                             'end it, and the close names it. End that session too',
                                                             'Close evidence: staged coordinator and observer; supervisor_logs '
                                                             'of coordinator, observer and the five owners, each with the '
                                                             'deployment_id and deployment_created_at of its newest '
                                                             'deployment, captured_at (when you read it) and lines: every line '
                                                             'with ZBM_BACKUP in the log of that deployment, from its start '
                                                             'on, the oldest first, each copied whole, with the time and zone '
                                                             'that stand before it (all lines with a time, or none). Take the '
                                                             'export first and read the log of the coordinator after it, last '
                                                             'of all: only it says whether an owner was lost meanwhile. Then '
                                                             'through_the_coordinator 200 and seo_capabilities_by_env as that '
                                                             'request answered; alert_delivery_receipt_id: one of the '
                                                             'provider_message_ids of the test alert']}],
                                                 ['rollback',
                                                  'Stage observer alerts and coordinator launch off, then press Deploy for '
                                                  'that. From then on no caller reaches the five: the coordinator is their '
                                                  'only address.'],
                                                 ['evidence', 'staged'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'crash-notification'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['control-activation']}],
                                                 ['actions',
                                                  {'tuple': ['Founder confirms effective notification settings; approved '
                                                             'synthetic crash on the approved target, backup-trigger (D09); '
                                                             'matching email received',
                                                             'Close evidence: service, the crashed deployment_id (not recorded '
                                                             'before in this run) and its deployment_created_at (after this '
                                                             'begin, round 19: the crash is made with a new deployment), '
                                                             'deployment_status CRASHED, crashed_at and captured_at (both '
                                                             'after this begin), matching_email_received']}],
                                                 ['rollback',
                                                  'First put back whatever made the crash (variable, start command or image), '
                                                  'then press Deploy for that. Only if nothing on the service was changed for '
                                                  'the crash: Redeploy its recorded healthy deployment.'],
                                                 ['evidence', 'crash'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'schedule-activation'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['crash-notification']}],
                                                 ['actions',
                                                  {'tuple': ['First put back whatever made the crash of the step before. Stage '
                                                             'trigger launch and cron 0 11 * * * and do not deploy yet; read '
                                                             'back trigger launch, cron and the observer first due; first due '
                                                             'must equal the value recorded at closed-configuration (D12: '
                                                             '11:00 UTC on the day after the America/Los_Angeles date of that '
                                                             'close); captured_at = the instant of this readback',
                                                             'Then wait two minutes, because the clock of your Mac may be '
                                                             'ahead, and press Deploy for these staged changes (round 20): the '
                                                             'latest deployment of backup-trigger is the one that crashed, and '
                                                             'a Redeploy would repeat the start command of the crash. The end '
                                                             'state must show a deployment created after captured_at (round '
                                                             '21)',
                                                             'Close evidence: the readback, and trigger_runs: that new '
                                                             'deployment on its own page (Deployments, View logs, Details, '
                                                             'Configuration, Deploy, Start command): deployment_id, '
                                                             'deployment_created_at (after captured_at), start_command as the '
                                                             'page shows it, captured_at',
                                                             'Nothing is due yet, so the trigger ends at once, also when the '
                                                             'business is shut. If the coordinator or the observer does not '
                                                             'answer, it asks again for up to ten minutes and only then ends '
                                                             'with an error (exit 2, or 3 with the reason). So take the export '
                                                             '13 minutes after that deployment was made, not before: the close '
                                                             'compares the two times. Railway starts it again only by its cron '
                                                             '(restart policy NEVER). If it ended with an error, look at the '
                                                             'logs of coordinator and observer: what refused to start or is '
                                                             'gone is put right first, then Redeploy backup-trigger. If its '
                                                             'log says BACKUP_TRIGGER_DUE_IS_BLOCKED with a word (exit 3), no '
                                                             'backup can begin, and the word says why: change nothing, contact '
                                                             'the coordinator of this project',
                                                             'That the business is open is said by the coordinator alone: open '
                                                             'its log when the 13 minutes are over and the export is taken. '
                                                             'Its last line must say phase OPEN, open true, reason OPENED or '
                                                             'FOUND_OPEN. What is wrong although all are open is told by the '
                                                             'observer alone: open its log after the export and before that of '
                                                             'the coordinator. If it was deployed again since its test alert, '
                                                             'give the test alert with the next number first, as in '
                                                             'control-activation: only an accepted mail shows that its mails '
                                                             'arrive. Close evidence: supervisor_logs of observer and '
                                                             'coordinator, each with deployment_id, deployment_created_at, '
                                                             'captured_at (when you read it) and lines: every line with '
                                                             'ZBM_BACKUP in the log of that deployment, from its start on, the '
                                                             'oldest first, each copied whole, with the time and zone that '
                                                             'stand before it (all lines with a time, or none). If the '
                                                             'coordinator says anything else, one command opens all five '
                                                             'again: in the container of the coordinator /opt/venv/bin/python '
                                                             '-I -B /opt/zbm-maintenance/admin_launcher.py repair reopen. Exit '
                                                             '0: all five are open. Otherwise the line before says why: '
                                                             'OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
                                                             'service once more (each of them, if several are named), then the '
                                                             'same command; so also for every other word that ends with '
                                                             'DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                             'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                             'comes_first with a command: a backup had broken off; contact the '
                                                             'coordinator of this project before you give that one. Any other '
                                                             'word: change nothing, contact the coordinator of this project. '
                                                             'Before you deploy an owner or the coordinator once the five were '
                                                             'opened, look at the last line in the log of the coordinator. '
                                                             'BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or '
                                                             'OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                                                             'deployment would break it. Wait until the last line is none of '
                                                             'these']}],
                                                 ['rollback',
                                                  'Stage the trigger cron cleared and BACKUP_LAUNCH_ENABLED=0 on '
                                                  'backup-trigger, then press Deploy for that: without it the running trigger '
                                                  'keeps both.'],
                                                 ['evidence', 'schedule'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'backup-proof'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['schedule-activation']}],
                                                 ['actions',
                                                  {'tuple': ['All-five seal/verify/restart/reopen; B2 snapshots and catalog; '
                                                             'restore to approved empty isolated targets; reconcile; delete '
                                                             'targets; report cost']}],
                                                 ['rollback',
                                                  'Keep platform backup schedules; delete only approved restore targets; '
                                                  'preservation repository untouched.'],
                                                 ['evidence', 'attest'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'schedule-removal'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['backup-proof']}],
                                                 ['actions',
                                                  {'tuple': ['Separately approved removal of platform backupSchedules on the '
                                                             'four owner volumes; read back']}],
                                                 ['rollback', 'Re-add the recorded schedules if readback differs.'],
                                                 ['evidence', 'attest'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'portal'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['schedule-removal']}],
                                                 ['actions',
                                                  {'tuple': ['Packages-only session: publish approved portal image; verify '
                                                             'digest and anonymous pull; logout',
                                                             'Approved service/domain/cost; settings before first deploy; '
                                                             'public health; acceptance flow']}],
                                                 ['rollback',
                                                  'Remove portal domain and service after founder inspection; package deletion '
                                                  'only with founder approval.'],
                                                 ['evidence', 'attest'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'capacity'], ['kind', 'local'], ['needs', {'tuple': ['portal']}],
                                                 ['actions',
                                                  {'tuple': ['After this begin measure all five stores: source_bytes, '
                                                             'source_files, available_bytes; run capacity_report on the file. '
                                                             'No client is needed, and no growth is written: the record says '
                                                             'that growth is not measured in production',
                                                             'Close evidence: measured_at, stores and (round 19) '
                                                             'end_state_export, a full production export taken after this '
                                                             'begin: it must equal what the frozen plan leaves; the admission '
                                                             'run later compares production with it. portal_health_read_from '
                                                             "(round 24): open https://<the portal's domain>/health in a "
                                                             'browser once more and copy the address from its address bar: the '
                                                             'domain in the export must be that one',
                                                             'The end state must show, for every service, a deployment created '
                                                             'after the begin of the last step that changed it (round 20). '
                                                             'NOT_DEPLOYED, NOT_DEPLOYED_SINCE, SERVICE_NOT_RUNNING, '
                                                             'DEPLOYMENT_GONE or an OLDER deployment names the service. Before '
                                                             'you deploy an owner or the coordinator once the five were '
                                                             'opened, look at the last line in the log of the coordinator. '
                                                             'BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or '
                                                             'OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                                                             'deployment would break it. Wait until the last line is none of '
                                                             'these. Then deploy it once more (Redeploy on the row of its '
                                                             "newest deployment, a removed one too: it takes today's variables "
                                                             "and that deployment's own start command, so look at that command "
                                                             'first), look at its health again, take a fresh export and close '
                                                             'again; for SERVICE_NOT_RUNNING_YET only wait and export again. '
                                                             'SLEEPING counts as running only where app sleeping is on. No '
                                                             'earlier step is closed again: what it proved is recorded and '
                                                             'compares nothing with the later deployment']}],
                                                 ['rollback', 'None: read-only. Admission stays closed.'],
                                                 ['evidence', 'capacity'], ['pre', None], ['pre_export', None]]},
                                       {'dict': [['name', 'admission'], ['kind', 'operator'],
                                                 ['needs', {'tuple': ['capacity']}],
                                                 ['actions',
                                                  {'tuple': ['Alert inbox evidence, operator-run report, live Stripe '
                                                             'configuration, SOW 4.1 price, capacity report, explicit founder '
                                                             'GO']}],
                                                 ['rollback', 'Admission stays closed.'], ['evidence', 'attest'], ['pre', None],
                                                 ['pre_export', None]]}]},
                    'BY_NAME': {'dict': [['baseline',
                                          {'dict': [['name', 'baseline'], ['kind', 'operator'], ['needs', {'tuple': []}],
                                                    ['actions',
                                                     {'tuple': ['Read-only inventory of zbm-zbc/production, every field of the '
                                                                'export stated explicitly (round 16: checklist "Export shape"; '
                                                                'null where Railway shows none)',
                                                                'Confirm environment created after 2025-10-16 and rollback '
                                                                'deployments still redeployable',
                                                                "Read back each service's source repo/branch/image; it must "
                                                                'equal the frozen plan (D07); detection, ledger, orchestrator '
                                                                'and stripe-gateway deploy commit 569b029; no start command on '
                                                                'the four owners (D03); schedules UNKNOWN stay untouched (D13)',
                                                                'Never run railway config apply (.railway/railway.ts) during '
                                                                'the sitting: it would reshape Compliance and re-source '
                                                                'services',
                                                                'Close evidence is the raw baseline export: project, '
                                                                'environment, service and volume IDs must equal the frozen '
                                                                "plan's; variable names, domains and source repo/branch/image "
                                                                'per service must equal it; captured within 2 hours AND after '
                                                                'this begin (round 10b: export after `begin baseline`, close '
                                                                'within 30 minutes)',
                                                                'Sitting-start image source check (runner, at close): in this '
                                                                'checkout every file the Compliance Dockerfile copies into the '
                                                                'image (services/compliance-py/Dockerfile, '
                                                                'deploy/python/requirements.lock.txt, '
                                                                'deploy/docker/zbm-entrypoint.sh, '
                                                                'deploy/docker/maintenance/launcher.py, '
                                                                'deploy/docker/maintenance/backup_config.py, '
                                                                'deploy/docker/maintenance/app_env_names.json, '
                                                                'deploy/docker/maintenance/cold_config.py, '
                                                                'deploy/docker/maintenance/application-prerequisites.json, '
                                                                'deploy/docker/maintenance/binary-manifest.json, '
                                                                'deploy/gate5/compliance_commission.py, '
                                                                'deploy/docker/maintenance/cold, services/compliance-py/src, '
                                                                'services/compliance-py/seed) plus the Dockerfile is '
                                                                'byte-identical to f5fa44b6 (one digest pinned in the runner; '
                                                                'the vendored restic binary is pinned by the Dockerfile); the '
                                                                'image filesystem itself is not inspected']}],
                                                    ['rollback', 'None: read-only.'], ['evidence', 'baseline'], ['pre', None],
                                                    ['pre_export', None]]}],
                                         ['decisions',
                                          {'dict': [['name', 'decisions'], ['kind', 'local'],
                                                    ['needs', {'tuple': ['baseline']}],
                                                    ['actions',
                                                     {'tuple': ['No open_decisions.json entry is OPEN or RECOMMENDED; DEFERRED '
                                                                'and FOUNDER_CONFIRMATION_REQUIRED entries do not block this '
                                                                'step but still block every step they list (named by status in '
                                                                'the closing note); frozen plan bytes, code manifest and '
                                                                'inputs unchanged',
                                                                'Founder approval (round 9, round 10): the runner prints EVERY '
                                                                'decision (id, status, the steps it blocks, its full text, '
                                                                'fp); Andre checks the whole list, then types on this Mac the '
                                                                'fp of EVERY decision, whatever its status, one prompt each '
                                                                '(zero decisions refuse); the typed fps and the whole decision '
                                                                'set are recorded',
                                                                'Any change to open_decisions.json on disk refuses '
                                                                'CODE_DRIFT:open_decisions.json at the next begin/close (the '
                                                                'file is in the run manifest, checked first); after the '
                                                                'decisions PASS a second check recomputes the set from the '
                                                                'pinned bytes and refuses DECISIONS_CHANGED if it differs from '
                                                                'the recorded one']}],
                                                    ['rollback', 'None.'], ['evidence', 'decisions'], ['pre', None],
                                                    ['pre_export', None]]}],
                                         ['production-branch-repoint',
                                          {'dict': [['name', 'production-branch-repoint'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['decisions']}],
                                                    ['actions',
                                                     {'tuple': ['Branch production exists on DarksiedCEO/zbm-zbc with head '
                                                                '569b029 (D07)',
                                                                'Custody check (round 15), before this first step that cannot '
                                                                'be undone: begin lists every value the writer could ask for '
                                                                'at secret-provision (the new backup/alert values and every '
                                                                'existing credential: the runner cannot see which are Sealed) '
                                                                'and asks, one by one, HELD <name> <chain head>: you hold a '
                                                                'copy in the password manager. Anything else refuses '
                                                                'CUSTODY_NOT_CONFIRMED and nothing is begun',
                                                                'Before begin (round 20): the image digest each of the four '
                                                                'services runs now, with its deployment_commit (all 40 '
                                                                'characters), deployment_id and deployment_created_at, in a '
                                                                'file of its own (begin --evidence); take each digest from the '
                                                                'page of that service, with its deployment_status (it must be '
                                                                'the deployment that RUNS), and the value of LEDGER_LOG_PATH '
                                                                'that the service ledger has now (ledger_log_path)',
                                                                'Stage source branch=production for detection, ledger, '
                                                                'orchestrator, stripe-gateway only; nothing else staged; '
                                                                'approve; commit',
                                                                "If the commit started a new build, redeploy each service's "
                                                                'recorded pre-repoint deployment (same image)',
                                                                'Read back per service: branch production, branch head and '
                                                                'deployment commit 569b029, image digest unchanged; Ledger: '
                                                                'same volume at /data, LEDGER_LOG_PATH as ledger-switch sets '
                                                                'it, variable names, restart policy and all other settings '
                                                                'unchanged; captured_at = the instant of this readback (after '
                                                                'this begin, at most 30 minutes old); record new rollback '
                                                                'deployment IDs: per service deployment_id and '
                                                                "deployment_created_at (round 19: Railway's own creation time; "
                                                                'either the deployment the baseline export showed or a newer '
                                                                'one)',
                                                                'Per service also `before`: the deployment that ran when you '
                                                                'read the file of this begin (id, creation time, commit, image '
                                                                'digest), read on Railway once more, not copied from the file '
                                                                'of the begin. Where it differs from that file, the close asks '
                                                                'about it (round 21): a file copied wrong at the begin is no '
                                                                'obstacle, a changed image is',
                                                                'Begin first rehearses every later step in memory (round 18): '
                                                                'the evidence an honest operator would give, built from the '
                                                                "frozen plan and local git, goes through each step's own begin "
                                                                'and close checks. A refusal there is a refusal here, before '
                                                                'anything is typed: NOT_READY:<step>:<code>. It also refuses '
                                                                'when the baseline PASS is more than 3 h 30 min old (6 h minus '
                                                                '2 h 30 min for the steps up to the next full comparison, '
                                                                'new-resources). Fetch main first: the lane must not be merged '
                                                                'yet and main must not have moved past the reviewed head. What '
                                                                'cannot be known early is listed in the checklist (Round '
                                                                '18)']}],
                                                    ['rollback',
                                                     'Stage source branch back to its frozen value for the affected service; '
                                                     'redeploy its recorded pre-repoint deployment; read back commit 569b029.'],
                                                    ['evidence', 'repoint'], ['pre', 'images_before'], ['pre_export', None]]}],
                                         ['merge',
                                          {'dict': [['name', 'merge'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['production-branch-repoint']}],
                                                    ['actions',
                                                     {'tuple': ['Approve exact reviewed head and CI; squash merge: main no '
                                                                'longer reaches the four production-branch services (D07)',
                                                                'Read back: detection, ledger, orchestrator, stripe-gateway '
                                                                'still deploy DarksiedCEO/zbm-zbc '
                                                                'production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a with the '
                                                                'image digest recorded at the repoint; one deployment id per '
                                                                'service, all different (an id recorded earlier for another '
                                                                'service refuses); each row captured after this begin, at most '
                                                                '30 minutes old; the ids are recorded; each with its '
                                                                'deployment_created_at: the deployment the repoint readback '
                                                                'showed, or a newer one if something redeployed the service '
                                                                'since (it is named, round 19); operator attestation result '
                                                                'PASS']}],
                                                    ['rollback',
                                                     'Revert commit on main; redeploy the recorded post-repoint deployment of '
                                                     'any service that left production@569b029.'],
                                                    ['evidence', 'production_readback'], ['pre', None],
                                                    ['pre_export', None]]}],
                                         ['new-resources',
                                          {'dict': [['name', 'new-resources'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['merge']}],
                                                    ['actions',
                                                     {'tuple': ['ADOPT (round 12, path A): the first sitting (Nov 21) already '
                                                                'created compliance, coordinator, observer, backup-trigger and '
                                                                'the EMPTY client-portal, and the '
                                                                'compliance/coordinator/observer volumes. Create nothing, '
                                                                'delete nothing, stage nothing',
                                                                'After this begin, export production (the same export as the '
                                                                'baseline) and close with it: every service and volume id must '
                                                                "equal the frozen plan's; each adopted volume mounted on its "
                                                                "role at the plan's path (/data compliance, /volume "
                                                                'coordinator and observer), us-west2, 5000 MB; client-portal '
                                                                'still empty (D01: no source, domain or variables); no staged '
                                                                'changes. The adopted ids are recorded for every later step']}],
                                                    ['rollback', 'None: read-only.'], ['evidence', 'adopt'], ['pre', None],
                                                    ['pre_export', None]]}],
                                         ['closed-configuration',
                                          {'dict': [['name', 'closed-configuration'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['new-resources']}],
                                                    ['actions',
                                                     {'tuple': ['Begin and close refuse if the latest full comparison of '
                                                                'production (the new-resources PASS) is more than 6 hours old '
                                                                '(BASELINE_STALE). Sitting 1 is one continuous session (D12): '
                                                                'after production-branch-repoint there is NO fresh-run '
                                                                'recovery (its readback evidence is single-use); if '
                                                                'BASELINE_STALE appears, stop and contact the coordinator',
                                                                'At this PASS the runner prints the deadline for '
                                                                'control-activation and schedule-activation (one hour before '
                                                                'the first due: 02:00 PST / 03:00 PDT on the next Los Angeles '
                                                                'morning); status shows it too',
                                                                'CONVERGE (round 12-14, path A): begin needs a fresh '
                                                                'production export (after the last record); the runner '
                                                                'compares it in full with the state the phase must reach. '
                                                                "Every difference must be one the frozen plan's own "
                                                                'closed-configuration operations remove; any other refuses '
                                                                'CONVERGE_BEGIN_DRIFT:<what>, nothing begun (round 17). The '
                                                                'table shows exactly those differences, one row each (DELETE '
                                                                "only for the frozen plan's delete operations), then every "
                                                                'variable to stage (all again: the Nov 22 staging is not '
                                                                'trusted)',
                                                                "Stage the frozen plan's closed-configuration operations: "
                                                                'per-role source/settings/disabled variables '
                                                                '(BACKUP_LAUNCH_ENABLED=0) and the deletes; Ledger is NOT '
                                                                'staged (D06); observer BACKUP_FIRST_DUE_UTC_SECONDS = 11:00 '
                                                                'UTC on the day after the America/Los_Angeles date of THIS '
                                                                'close (D12; the Nov 22 value is not reused). The staged '
                                                                'services must include every role with a difference in the '
                                                                'table (recorded at begin)',
                                                                'Compare staged diff to the printed diff and keep it (its old '
                                                                'side is what a rollback puts back); separate approval; press '
                                                                'Deploy for the staged changes: only that brings a start '
                                                                'command alive, never a Redeploy. Then open the newest '
                                                                'deployment of coordinator, observer and backup-trigger, each '
                                                                'on its own page (Deployments, View logs, Details, '
                                                                'Configuration, Deploy, Start command): it shows what that '
                                                                'deployment runs, the settings do not',
                                                                'Close evidence: the staged readback, own_start_commands '
                                                                '(captured_at and, for each of these three, deployment_id and '
                                                                'start_command as its own page shows them), the chosen '
                                                                'backup_first_due_utc_seconds (checked and recorded), '
                                                                'converged_export (a fresh export after the commit, compared '
                                                                'with the plan by the one comparison: the PASS note names '
                                                                'exactly the fields compared and not compared; checklist '
                                                                '"Comparison rules") and converged_values (written by '
                                                                'deploy/gate5/converged_values_readback.py after the commit: '
                                                                "the plan's non-secret values, read back)"]}],
                                                    ['rollback',
                                                     'Before the commit: discard the staged changes, nothing else. After it: '
                                                     'first put source, settings and variables of the touched services back to '
                                                     'the old side of the kept staged diff, compare, then press Deploy for '
                                                     'that. Never Redeploy an older deployment instead: it takes the new '
                                                     'variables.'],
                                                    ['evidence', 'staged'], ['pre', 'converge'], ['pre_export', None]]}],
                                         ['secret-provision',
                                          {'dict': [['name', 'secret-provision'], ['kind', 'writer'],
                                                    ['needs', {'tuple': ['closed-configuration']}],
                                                    ['actions',
                                                     {'tuple': ['Begin needs the inventory export (R14-Q1): a fresh production '
                                                                'export captured after the closed-configuration PASS, with '
                                                                'nothing staged anywhere (D04); the binding '
                                                                '(writer_binding.py, built from that same export) must list '
                                                                'exactly its variable names per service',
                                                                'provision_operator.py --apply with four confirmations; hidden '
                                                                'input on this terminal only',
                                                                'R14-Q1: the writer first runs a read-only preflight (reads, '
                                                                'every names check, every hidden entry, the plan); nothing is '
                                                                'recorded and no one-time latch is taken until it reports '
                                                                'READY. If it stops before READY (refusal, a wrong entry three '
                                                                'times, Ctrl-C), begin refuses WRITER_PREFLIGHT_NOTHING_BEGUN '
                                                                'and the step can be begun again',
                                                                'Round 13 (option A): when production has none of a '
                                                                'backup/alert value, the writer asks for it and creates it: '
                                                                'coordinator BACKUP_RESTIC_PASSWORD (32-128 characters), '
                                                                'BACKUP_B2_KEY_ID (at least 10), BACKUP_B2_APPLICATION_KEY (at '
                                                                'least 20) and observer BACKUP_RESEND_API_KEY (at least 32 '
                                                                'characters); begin lists them under writer_will_ask_for. Type '
                                                                'each from the password manager, twice, hidden; never paste it '
                                                                'anywhere else; evidence carries names only']}],
                                                    ['rollback',
                                                     'Reconcile names-only state against fresh remote names; never rerun; '
                                                     'prepare separately approved continuation.'],
                                                    ['evidence', 'writer_state'], ['pre', 'inventory'],
                                                    ['pre_export', None]]}],
                                         ['secret-commit',
                                          {'dict': [['name', 'secret-commit'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['secret-provision']}],
                                                    ['actions',
                                                     {'tuple': ['Begin needs Compliance guard evidence: every Compliance '
                                                                'deployment stopped at config.load, one row each with exactly '
                                                                'the keys deployment_status and stopped_at (a file of another '
                                                                'shape is refused: correct it and begin again); '
                                                                'COMPLIANCE_LEGAL_URL absent and both Legal tokens present; no '
                                                                'railway config apply. And, as its own file '
                                                                '(--production-export, round 18), a fresh full production '
                                                                'export, more than 60 s after the writer PASS and right before '
                                                                'or after the guard (round 21: both must show the same status '
                                                                'and names of Compliance), equal to the closed-configuration '
                                                                "state plus exactly the writer's names (all in variableNames, "
                                                                'or all listed as plain names in stagedChanges if Railway '
                                                                'shows them staged)',
                                                                'Staged diff contains exactly the writer names from '
                                                                'writer-state.json and nothing else (D04); approve; commit; '
                                                                'close evidence lists those staged names (compared with '
                                                                'writer-state.json and with the begin export) and '
                                                                'live_variable_names: after the commit, every variable name '
                                                                'each written service has in production (names only: they do '
                                                                'not prove the values), with its own live_names_captured_at '
                                                                'after this begin (round 19)',
                                                                'Read back (round 15: the runner checks commit AND deployment '
                                                                'ids): legacy Ledger, orchestrator, stripe-gateway and '
                                                                'detection each show repo DarksiedCEO/zbm-zbc, branch '
                                                                'production, deployment commit '
                                                                '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a, the image digest '
                                                                'recorded at the repoint (D06, D07), a deployment id and a '
                                                                'captured_at after this begin and at most 30 minutes old; the '
                                                                'four ids must differ, an id recorded earlier for another '
                                                                'service refuses, and each of the four that this commit staged '
                                                                'must show a deployment id not recorded at any earlier step '
                                                                '(READBACK_REPLAYED) nor shown by the begin export, created '
                                                                'after this begin (deployment_created_at, round 19); a service '
                                                                'the commit did not touch shows the deployment seen last, or a '
                                                                'newer one (it is named); the ids are recorded; zero staged '
                                                                'changes remain']}],
                                                    ['rollback',
                                                     'Do not discard: writes are durable. Reconcile names against '
                                                     'writer-state.json; redeploy recorded rollback deployments if a build '
                                                     'changed.'],
                                                    ['evidence', 'secret_commit'], ['pre', 'compliance_guard'],
                                                    ['pre_export', 'writer_export']]}],
                                         ['compliance-commission',
                                          {'dict': [['name', 'compliance-commission'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['secret-commit']}],
                                                    ['actions',
                                                     {'tuple': ['First of all, while nothing is staged: the legacy Ledger runs '
                                                                'production@569b029 with the committed compliance-py grant; '
                                                                'redeploy its CURRENT deployment only if the commit did not '
                                                                'restart it (D06). Once the one-shot is staged, no Deploy and '
                                                                'no Redeploy before the GO of this step',
                                                                'Before begin, staged only (not committed): on Compliance, '
                                                                'LEDGER_SERVICE_URL=http://ledger.railway.internal:8090 and '
                                                                'start command = the exact compliance_README one-shot; begin '
                                                                'refuses unless the staged readback shows both and nothing '
                                                                'else, plus the Compliance guard (its rows as at '
                                                                'secret-commit: exactly deployment_status and stopped_at). '
                                                                'And, as its own file (--production-export, round 21), a fresh '
                                                                'full production export, taken after the secret-commit PASS '
                                                                'and right before or after the guard: both must show the same '
                                                                'status and the same names of Compliance. Take it before you '
                                                                'stage the one-shot, or list the staged name '
                                                                'LEDGER_SERVICE_URL in stagedChanges (names only)',
                                                                'Compliance: press Deploy for the staged one-shot and URL: '
                                                                'that commit starts it, once (restart NEVER). Do not press '
                                                                'Redeploy or Restart, and deploy nothing a second time. '
                                                                'Capture the COMMISSIONED_CLOSED output',
                                                                'Then stage the start command back to none and press Deploy '
                                                                'for that as well (D11). This new deployment runs the normal '
                                                                'command and ends at config.load: that is right, the Legal URL '
                                                                'comes at routing. Open it on Railway: Deployments, View logs, '
                                                                'Details, Configuration, Deploy, Start command: it must show '
                                                                'none. That page shows what this deployment runs; the settings '
                                                                'of the service do not. LEDGER_SERVICE_URL stays until '
                                                                'ledger-switch',
                                                                'Close evidence is the COMMISSIONED_CLOSED output object '
                                                                'exactly as compliance_commission.py prints it (both passes, '
                                                                'same proposal id, log_sha256) plus start_command_readback: '
                                                                'null (D11 restored) and its start_command_captured_at, read '
                                                                'after the last commit of this step, and after_the_one_shot: '
                                                                'that second deployment: deployment_id, deployment_created_at '
                                                                '(after committed_at), start_command null as its own page '
                                                                'shows it, log_ends_at "config.load", captured_at; and '
                                                                'committed_at (round 22: it is null before the one-shot too); '
                                                                "Railway deployment status is never proof. The guard's "
                                                                'Compliance names at begin are the WHOLE list (round 19)']}],
                                                    ['rollback',
                                                     'Stop Compliance; leave store untouched for inspection; legacy Ledger '
                                                     'unchanged.'],
                                                    ['evidence', 'commission'], ['pre', 'commission_guard'],
                                                    ['pre_export', 'commission_export']]}],
                                         ['ledger-switch',
                                          {'dict': [['name', 'ledger-switch'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['compliance-commission']}],
                                                    ['actions',
                                                     {'tuple': ['After COMMISSIONED_CLOSED: stage the Ledger owner change and '
                                                                'the removal of LEDGER_SERVICE_URL from Compliance; compare '
                                                                'against frozen plan; keep the staged diff, its old side with '
                                                                'the values is what a rollback puts back; separate approval; '
                                                                'press Deploy for the staged changes, never commit without '
                                                                'deploying: only this Deploy starts the owner image, routing '
                                                                'repeats it',
                                                                'Close evidence: staged services exactly ledger and compliance '
                                                                '(captured_at), plus the names-only Compliance variable '
                                                                'readback after the commit with its own '
                                                                'compliance_names_captured_at; LEDGER_SERVICE_URL must be '
                                                                'absent. The export of the close must show the new deployment '
                                                                'of the Ledger, and that it runs (look at its health too)']}],
                                                    ['rollback',
                                                     'First way, the fastest, nothing is built: press Rollback on the recorded '
                                                     'legacy Ledger deployment (the newest one of before this step). Railway '
                                                     'starts it with its old variables and its old start command. Then open '
                                                     'the new deployment on its own page (Deployments, View logs, Details, '
                                                     'Configuration, Deploy, Start command) and look that the Ledger runs and '
                                                     'that it answers at its old address. Until you put them back, the '
                                                     'settings go on showing the new values, and any Deploy or Redeploy would '
                                                     'start the Ledger with PORT 27001. Then put everything back to the old '
                                                     'side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID '
                                                     'and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ '
                                                     'variable of this step (LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger '
                                                     'source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, '
                                                     'draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, '
                                                     'then commit that without deploying (Alt + Deploy): the right Ledger runs '
                                                     'already. Second way: Only if Railway offers no Rollback for that '
                                                     'deployment, put the same things back and compare, then press Deploy; '
                                                     'that can build anew, so read back production@569b029, the volume at '
                                                     '/data and a healthy Ledger. Never Redeploy the legacy deployment: it '
                                                     'would take the new variables. If neither way works: nothing else, '
                                                     'contact the coordinator.'],
                                                    ['evidence', 'ledger_switch'], ['pre', None], ['pre_export', None]]}],
                                         ['routing',
                                          {'dict': [['name', 'routing'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['ledger-switch']}],
                                                    ['actions',
                                                     {'tuple': ['Staged routing phase is the only URL writer (D02); existing '
                                                                'public domains stay (D08); compare the raw staged diff, not '
                                                                'CLI list output (D05); approve; commit',
                                                                'First the Ledger, which this step changes nothing on: open '
                                                                'its newest deployment. It must be the one that the Deploy of '
                                                                'ledger-switch made, with the owner image; then press Redeploy '
                                                                'on that row. If it is an older one, press nothing: it would '
                                                                'start the legacy Ledger with PORT 27001; contact the '
                                                                'coordinator. Look at its health before you go on: the other '
                                                                'three ask it',
                                                                'Read back the Ledger: image-sourced, digest equal to the '
                                                                'owner image the ledger-switch phase set',
                                                                'Then redeploy CURRENT deployments of orchestrator, '
                                                                'stripe-gateway, detection (production@569b029); never rebuild '
                                                                'from main; read back repo DarksiedCEO/zbm-zbc, branch '
                                                                'production, deployment commit '
                                                                '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a and the image digest '
                                                                'recorded at the repoint (D07)',
                                                                'All four deployments are new: created after this begin '
                                                                '(deployment_created_at, round 19), ids never seen before, and '
                                                                'all four run (the export of the close shows it)']}],
                                                    ['rollback',
                                                     'First put the recorded URL names back to their pre-sitting references '
                                                     'and compare, then press Deploy for that: a Redeploy leaves out what is '
                                                     'only staged, and the callers would go on asking the new address. Then '
                                                     'read back orchestrator, stripe-gateway and detection: '
                                                     'production@569b029, never a build from main.'],
                                                    ['evidence', 'routing'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-limits',
                                          {'dict': [['name', 'owner-limits'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['routing']}],
                                                    ['actions',
                                                     {'tuple': ['Stage approved limits on ledger, legal, finance, seo; the '
                                                                'operator reads back effective byte limits (not checked by the '
                                                                'runner: close evidence is the staged-services readback); '
                                                                'approve; press Deploy for the staged limits, never commit '
                                                                'without deploying: nobody knows whether a later Redeploy '
                                                                'brings limits']}],
                                                    ['rollback',
                                                     'Put the limits back to the old side of the staged diff (recorded at '
                                                     'baseline as UNKNOWN unless exposed), then press Deploy for that.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-activation:ledger',
                                          {'dict': [['name', 'owner-activation:ledger'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-limits']}],
                                                    ['actions',
                                                     {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on ledger; press Deploy for it '
                                                                '(not Redeploy). Now only its supervisor runs; ledger itself '
                                                                'starts at control-activation, when the coordinator opens all '
                                                                'five. So no caller gets an answer from it, and that is right '
                                                                'here. Its /health answers 200 with "open":false: that proves '
                                                                'nothing',
                                                                'Open the log of that new deployment on Railway. Its last line '
                                                                'with ZBM_BACKUP must say: member ledger, phase CLOSED, fenced '
                                                                'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                                'did not start; the reason stands in that line. Put the cause '
                                                                'right and press Deploy again: that is allowed here. Any other '
                                                                'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                                'contact the coordinator',
                                                                'Close evidence: staged service ledger only, plus '
                                                                'supervisor_logs: ledger with the deployment_id and '
                                                                'deployment_created_at of that deployment, captured_at (when '
                                                                'you read it) and lines: every line with ZBM_BACKUP in the log '
                                                                'of that deployment, from its start on, the oldest first, each '
                                                                'copied whole, with the time and zone that stand before it '
                                                                '(all lines with a time, or none)']}],
                                                    ['rollback',
                                                     'Stage BACKUP_LAUNCH_ENABLED=0 on ledger, press Deploy for it; stop '
                                                     'activation order. It serves again then, at its own address.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-activation:legal',
                                          {'dict': [['name', 'owner-activation:legal'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-activation:ledger']}],
                                                    ['actions',
                                                     {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on legal; press Deploy for it '
                                                                '(not Redeploy). Now only its supervisor runs; legal itself '
                                                                'starts at control-activation, when the coordinator opens all '
                                                                'five. So no caller gets an answer from it, and that is right '
                                                                'here. Its /health answers 200 with "open":false: that proves '
                                                                'nothing',
                                                                'Open the log of that new deployment on Railway. Its last line '
                                                                'with ZBM_BACKUP must say: member legal, phase CLOSED, fenced '
                                                                'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                                'did not start; the reason stands in that line. Put the cause '
                                                                'right and press Deploy again: that is allowed here. Any other '
                                                                'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                                'contact the coordinator',
                                                                'Close evidence: staged service legal only, plus '
                                                                'supervisor_logs: legal with the deployment_id and '
                                                                'deployment_created_at of that deployment, captured_at (when '
                                                                'you read it) and lines: every line with ZBM_BACKUP in the log '
                                                                'of that deployment, from its start on, the oldest first, each '
                                                                'copied whole, with the time and zone that stand before it '
                                                                '(all lines with a time, or none)']}],
                                                    ['rollback',
                                                     'Stage BACKUP_LAUNCH_ENABLED=0 on legal, press Deploy for it; stop '
                                                     'activation order. It ends by itself then, until routing and '
                                                     'ledger-switch are taken back too: it finds no Ledger. That is no new '
                                                     'fault.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-activation:compliance',
                                          {'dict': [['name', 'owner-activation:compliance'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-activation:legal']}],
                                                    ['actions',
                                                     {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on compliance; press Deploy for '
                                                                'it (not Redeploy). Now only its supervisor runs; compliance '
                                                                'itself starts at control-activation, when the coordinator '
                                                                'opens all five. So no caller gets an answer from it, and that '
                                                                'is right here. Its /health answers 200 with "open":false: '
                                                                'that proves nothing',
                                                                'Open the log of that new deployment on Railway. Its last line '
                                                                'with ZBM_BACKUP must say: member compliance, phase CLOSED, '
                                                                'fenced false, reason NEW. Then the next owner. '
                                                                '"phase":"REFUSED": it did not start; the reason stands in '
                                                                'that line. Put the cause right and press Deploy again: that '
                                                                'is allowed here. Any other reason or phase (EARLIER_RUN, '
                                                                'fenced true): change nothing, contact the coordinator',
                                                                'Close evidence: staged service compliance only, plus '
                                                                'supervisor_logs: compliance with the deployment_id and '
                                                                'deployment_created_at of that deployment, captured_at (when '
                                                                'you read it) and lines: every line with ZBM_BACKUP in the log '
                                                                'of that deployment, from its start on, the oldest first, each '
                                                                'copied whole, with the time and zone that stand before it '
                                                                '(all lines with a time, or none)']}],
                                                    ['rollback',
                                                     'Stage BACKUP_LAUNCH_ENABLED=0 on compliance, press Deploy for it; stop '
                                                     'activation order. It ends by itself then, until routing and '
                                                     'ledger-switch are taken back too: it finds no Ledger. That is no new '
                                                     'fault.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-activation:finance',
                                          {'dict': [['name', 'owner-activation:finance'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-activation:compliance']}],
                                                    ['actions',
                                                     {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on finance; press Deploy for it '
                                                                '(not Redeploy). Now only its supervisor runs; finance itself '
                                                                'starts at control-activation, when the coordinator opens all '
                                                                'five. So no caller gets an answer from it, and that is right '
                                                                'here. Its /health answers 200 with "open":false: that proves '
                                                                'nothing',
                                                                'Open the log of that new deployment on Railway. Its last line '
                                                                'with ZBM_BACKUP must say: member finance, phase CLOSED, '
                                                                'fenced false, reason NEW. Then the next owner. '
                                                                '"phase":"REFUSED": it did not start; the reason stands in '
                                                                'that line. Put the cause right and press Deploy again: that '
                                                                'is allowed here. Any other reason or phase (EARLIER_RUN, '
                                                                'fenced true): change nothing, contact the coordinator',
                                                                'Close evidence: staged service finance only, plus '
                                                                'supervisor_logs: finance with the deployment_id and '
                                                                'deployment_created_at of that deployment, captured_at (when '
                                                                'you read it) and lines: every line with ZBM_BACKUP in the log '
                                                                'of that deployment, from its start on, the oldest first, each '
                                                                'copied whole, with the time and zone that stand before it '
                                                                '(all lines with a time, or none)']}],
                                                    ['rollback',
                                                     'Stage BACKUP_LAUNCH_ENABLED=0 on finance, press Deploy for it; stop '
                                                     'activation order. It ends by itself then, until routing and '
                                                     'ledger-switch are taken back too: it finds no Ledger. That is no new '
                                                     'fault.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['owner-activation:seo',
                                          {'dict': [['name', 'owner-activation:seo'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-activation:finance']}],
                                                    ['actions',
                                                     {'tuple': ['Stage BACKUP_LAUNCH_ENABLED=1 on seo; press Deploy for it '
                                                                '(not Redeploy). Now only its supervisor runs; seo itself '
                                                                'starts at control-activation, when the coordinator opens all '
                                                                'five. So no caller gets an answer from it, and that is right '
                                                                'here. Its /health answers 200 with "open":false: that proves '
                                                                'nothing',
                                                                'Open the log of that new deployment on Railway. Its last line '
                                                                'with ZBM_BACKUP must say: member seo, phase CLOSED, fenced '
                                                                'false, reason NEW. Then the next owner. "phase":"REFUSED": it '
                                                                'did not start; the reason stands in that line. Put the cause '
                                                                'right and press Deploy again: that is allowed here. Any other '
                                                                'reason or phase (EARLIER_RUN, fenced true): change nothing, '
                                                                'contact the coordinator',
                                                                'Close evidence: staged service seo only, plus '
                                                                'supervisor_logs: seo with the deployment_id and '
                                                                'deployment_created_at of that deployment, captured_at (when '
                                                                'you read it) and lines: every line with ZBM_BACKUP in the log '
                                                                'of that deployment, from its start on, the oldest first, each '
                                                                'copied whole, with the time and zone that stand before it '
                                                                '(all lines with a time, or none)']}],
                                                    ['rollback',
                                                     'Stage BACKUP_LAUNCH_ENABLED=0 on seo, press Deploy for it; stop '
                                                     'activation order. It serves again then, at its own address.'],
                                                    ['evidence', 'seo_activation'], ['pre', None], ['pre_export', None]]}],
                                         ['control-activation',
                                          {'dict': [['name', 'control-activation'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['owner-activation:seo']}],
                                                    ['actions',
                                                     {'tuple': ['Enable coordinator, then observer and alerts; deploy each '
                                                                'after this begin (round 20: the end state must show it). The '
                                                                'first start of the coordinator opens all five owners: its log '
                                                                'must say phase OPEN, open true, reason OPENED or FOUND_OPEN, '
                                                                'and the log of each owner must end with phase OPEN, fenced '
                                                                'false. While the observer does not run yet, '
                                                                'NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE comes after '
                                                                'it: that is right then, deploy the observer; within a minute '
                                                                'of its start the log of the coordinator ends with FOUND_OPEN, '
                                                                'and only that closes the step',
                                                                'Two ways, and capacity asks for no redeploy after either '
                                                                '(round 22): commit both once without deploying, then deploy '
                                                                'the coordinator, look at its log, then the observer with its '
                                                                'alerts; or commit and deploy the coordinator, look at its '
                                                                'log, then commit and deploy the observer with its alerts, and '
                                                                'give committed_at for each: {service: time}',
                                                                'If the coordinator ended before it opened anything: read the '
                                                                'reason in its log and put the cause right. An owner whose log '
                                                                'says fenced true: deploy that owner once more, first of all. '
                                                                'Then deploy the coordinator once more: it begins again by '
                                                                'itself. If it ends a second time: change nothing, contact the '
                                                                'coordinator of this project. If it stays up and its log '
                                                                'stands still at another reason than OPENED or FOUND_OPEN: one '
                                                                'command opens all five again: in the container of the '
                                                                'coordinator /opt/venv/bin/python -I -B '
                                                                '/opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: '
                                                                'all five are open. Otherwise the line before says why: '
                                                                'OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
                                                                'service once more (each of them, if several are named), then '
                                                                'the same command; so also for every other word that ends with '
                                                                'DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                                'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                                'comes_first with a command: a backup had broken off; contact '
                                                                'the coordinator of this project before you give that one. Any '
                                                                'other word: change nothing, contact the coordinator of this '
                                                                'project. Before you deploy an owner or the coordinator once '
                                                                'the five were opened, look at the last line in the log of the '
                                                                'coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                                                                'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN '
                                                                'there: that work still goes on, and a deployment would break '
                                                                'it. Wait until the last line is none of these',
                                                                'Then one authorized request through the coordinator: GET '
                                                                'http://coordinator.railway.internal:27001/seo/v1/status, sent '
                                                                'from the container of seo (the command stands in the '
                                                                'checklist). It must answer 200, and '
                                                                'kill_switches.capabilities_by_env must include audit, fetch, '
                                                                'render, ai_probe (D16). End that ssh session afterwards: '
                                                                'while one is open an owner is not opened again '
                                                                '(ANOTHER_PROCESS_IN_ITS_CONTAINER in the log of the '
                                                                'coordinator)',
                                                                'Then the test alert, in the container of the observer: '
                                                                '/opt/venv/bin/python -I -B '
                                                                '/opt/zbm-maintenance/admin_launcher.py test-alert 1. It must '
                                                                'say ACCEPTED, and both mails (subject "ZBM backup: TEST") '
                                                                'must arrive. PENDING, UNKNOWN or FAILED: the observer tries '
                                                                'that mail again by itself for an hour, so within that hour '
                                                                'give the same command again after some minutes: that begins '
                                                                'nothing new. Later, or if you are not sure: look at the mail '
                                                                'provider, then take the next number (eight in all), because '
                                                                'after the hour the same number sends nothing any more. The '
                                                                'next number also after the observer was deployed again: one '
                                                                'that was accepted before writes no line any more. Any other '
                                                                'mail of the observer than TEST: do what that mail says first, '
                                                                'another test alert does not end it, and the close names it. '
                                                                'End that session too',
                                                                'Close evidence: staged coordinator and observer; '
                                                                'supervisor_logs of coordinator, observer and the five owners, '
                                                                'each with the deployment_id and deployment_created_at of its '
                                                                'newest deployment, captured_at (when you read it) and lines: '
                                                                'every line with ZBM_BACKUP in the log of that deployment, '
                                                                'from its start on, the oldest first, each copied whole, with '
                                                                'the time and zone that stand before it (all lines with a '
                                                                'time, or none). Take the export first and read the log of the '
                                                                'coordinator after it, last of all: only it says whether an '
                                                                'owner was lost meanwhile. Then through_the_coordinator 200 '
                                                                'and seo_capabilities_by_env as that request answered; '
                                                                'alert_delivery_receipt_id: one of the provider_message_ids of '
                                                                'the test alert']}],
                                                    ['rollback',
                                                     'Stage observer alerts and coordinator launch off, then press Deploy for '
                                                     'that. From then on no caller reaches the five: the coordinator is their '
                                                     'only address.'],
                                                    ['evidence', 'staged'], ['pre', None], ['pre_export', None]]}],
                                         ['crash-notification',
                                          {'dict': [['name', 'crash-notification'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['control-activation']}],
                                                    ['actions',
                                                     {'tuple': ['Founder confirms effective notification settings; approved '
                                                                'synthetic crash on the approved target, backup-trigger (D09); '
                                                                'matching email received',
                                                                'Close evidence: service, the crashed deployment_id (not '
                                                                'recorded before in this run) and its deployment_created_at '
                                                                '(after this begin, round 19: the crash is made with a new '
                                                                'deployment), deployment_status CRASHED, crashed_at and '
                                                                'captured_at (both after this begin), '
                                                                'matching_email_received']}],
                                                    ['rollback',
                                                     'First put back whatever made the crash (variable, start command or '
                                                     'image), then press Deploy for that. Only if nothing on the service was '
                                                     'changed for the crash: Redeploy its recorded healthy deployment.'],
                                                    ['evidence', 'crash'], ['pre', None], ['pre_export', None]]}],
                                         ['schedule-activation',
                                          {'dict': [['name', 'schedule-activation'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['crash-notification']}],
                                                    ['actions',
                                                     {'tuple': ['First put back whatever made the crash of the step before. '
                                                                'Stage trigger launch and cron 0 11 * * * and do not deploy '
                                                                'yet; read back trigger launch, cron and the observer first '
                                                                'due; first due must equal the value recorded at '
                                                                'closed-configuration (D12: 11:00 UTC on the day after the '
                                                                'America/Los_Angeles date of that close); captured_at = the '
                                                                'instant of this readback',
                                                                'Then wait two minutes, because the clock of your Mac may be '
                                                                'ahead, and press Deploy for these staged changes (round 20): '
                                                                'the latest deployment of backup-trigger is the one that '
                                                                'crashed, and a Redeploy would repeat the start command of the '
                                                                'crash. The end state must show a deployment created after '
                                                                'captured_at (round 21)',
                                                                'Close evidence: the readback, and trigger_runs: that new '
                                                                'deployment on its own page (Deployments, View logs, Details, '
                                                                'Configuration, Deploy, Start command): deployment_id, '
                                                                'deployment_created_at (after captured_at), start_command as '
                                                                'the page shows it, captured_at',
                                                                'Nothing is due yet, so the trigger ends at once, also when '
                                                                'the business is shut. If the coordinator or the observer does '
                                                                'not answer, it asks again for up to ten minutes and only then '
                                                                'ends with an error (exit 2, or 3 with the reason). So take '
                                                                'the export 13 minutes after that deployment was made, not '
                                                                'before: the close compares the two times. Railway starts it '
                                                                'again only by its cron (restart policy NEVER). If it ended '
                                                                'with an error, look at the logs of coordinator and observer: '
                                                                'what refused to start or is gone is put right first, then '
                                                                'Redeploy backup-trigger. If its log says '
                                                                'BACKUP_TRIGGER_DUE_IS_BLOCKED with a word (exit 3), no backup '
                                                                'can begin, and the word says why: change nothing, contact the '
                                                                'coordinator of this project',
                                                                'That the business is open is said by the coordinator alone: '
                                                                'open its log when the 13 minutes are over and the export is '
                                                                'taken. Its last line must say phase OPEN, open true, reason '
                                                                'OPENED or FOUND_OPEN. What is wrong although all are open is '
                                                                'told by the observer alone: open its log after the export and '
                                                                'before that of the coordinator. If it was deployed again '
                                                                'since its test alert, give the test alert with the next '
                                                                'number first, as in control-activation: only an accepted mail '
                                                                'shows that its mails arrive. Close evidence: supervisor_logs '
                                                                'of observer and coordinator, each with deployment_id, '
                                                                'deployment_created_at, captured_at (when you read it) and '
                                                                'lines: every line with ZBM_BACKUP in the log of that '
                                                                'deployment, from its start on, the oldest first, each copied '
                                                                'whole, with the time and zone that stand before it (all lines '
                                                                'with a time, or none). If the coordinator says anything else, '
                                                                'one command opens all five again: in the container of the '
                                                                'coordinator /opt/venv/bin/python -I -B '
                                                                '/opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: '
                                                                'all five are open. Otherwise the line before says why: '
                                                                'OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
                                                                'service once more (each of them, if several are named), then '
                                                                'the same command; so also for every other word that ends with '
                                                                'DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                                'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                                'comes_first with a command: a backup had broken off; contact '
                                                                'the coordinator of this project before you give that one. Any '
                                                                'other word: change nothing, contact the coordinator of this '
                                                                'project. Before you deploy an owner or the coordinator once '
                                                                'the five were opened, look at the last line in the log of the '
                                                                'coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                                                                'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN '
                                                                'there: that work still goes on, and a deployment would break '
                                                                'it. Wait until the last line is none of these']}],
                                                    ['rollback',
                                                     'Stage the trigger cron cleared and BACKUP_LAUNCH_ENABLED=0 on '
                                                     'backup-trigger, then press Deploy for that: without it the running '
                                                     'trigger keeps both.'],
                                                    ['evidence', 'schedule'], ['pre', None], ['pre_export', None]]}],
                                         ['backup-proof',
                                          {'dict': [['name', 'backup-proof'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['schedule-activation']}],
                                                    ['actions',
                                                     {'tuple': ['All-five seal/verify/restart/reopen; B2 snapshots and '
                                                                'catalog; restore to approved empty isolated targets; '
                                                                'reconcile; delete targets; report cost']}],
                                                    ['rollback',
                                                     'Keep platform backup schedules; delete only approved restore targets; '
                                                     'preservation repository untouched.'],
                                                    ['evidence', 'attest'], ['pre', None], ['pre_export', None]]}],
                                         ['schedule-removal',
                                          {'dict': [['name', 'schedule-removal'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['backup-proof']}],
                                                    ['actions',
                                                     {'tuple': ['Separately approved removal of platform backupSchedules on '
                                                                'the four owner volumes; read back']}],
                                                    ['rollback', 'Re-add the recorded schedules if readback differs.'],
                                                    ['evidence', 'attest'], ['pre', None], ['pre_export', None]]}],
                                         ['portal',
                                          {'dict': [['name', 'portal'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['schedule-removal']}],
                                                    ['actions',
                                                     {'tuple': ['Packages-only session: publish approved portal image; verify '
                                                                'digest and anonymous pull; logout',
                                                                'Approved service/domain/cost; settings before first deploy; '
                                                                'public health; acceptance flow']}],
                                                    ['rollback',
                                                     'Remove portal domain and service after founder inspection; package '
                                                     'deletion only with founder approval.'],
                                                    ['evidence', 'attest'], ['pre', None], ['pre_export', None]]}],
                                         ['capacity',
                                          {'dict': [['name', 'capacity'], ['kind', 'local'], ['needs', {'tuple': ['portal']}],
                                                    ['actions',
                                                     {'tuple': ['After this begin measure all five stores: source_bytes, '
                                                                'source_files, available_bytes; run capacity_report on the '
                                                                'file. No client is needed, and no growth is written: the '
                                                                'record says that growth is not measured in production',
                                                                'Close evidence: measured_at, stores and (round 19) '
                                                                'end_state_export, a full production export taken after this '
                                                                'begin: it must equal what the frozen plan leaves; the '
                                                                'admission run later compares production with it. '
                                                                'portal_health_read_from (round 24): open https://<the '
                                                                "portal's domain>/health in a browser once more and copy the "
                                                                'address from its address bar: the domain in the export must '
                                                                'be that one',
                                                                'The end state must show, for every service, a deployment '
                                                                'created after the begin of the last step that changed it '
                                                                '(round 20). NOT_DEPLOYED, NOT_DEPLOYED_SINCE, '
                                                                'SERVICE_NOT_RUNNING, DEPLOYMENT_GONE or an OLDER deployment '
                                                                'names the service. Before you deploy an owner or the '
                                                                'coordinator once the five were opened, look at the last line '
                                                                'in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                                                                'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN '
                                                                'there: that work still goes on, and a deployment would break '
                                                                'it. Wait until the last line is none of these. Then deploy it '
                                                                'once more (Redeploy on the row of its newest deployment, a '
                                                                "removed one too: it takes today's variables and that "
                                                                "deployment's own start command, so look at that command "
                                                                'first), look at its health again, take a fresh export and '
                                                                'close again; for SERVICE_NOT_RUNNING_YET only wait and export '
                                                                'again. SLEEPING counts as running only where app sleeping is '
                                                                'on. No earlier step is closed again: what it proved is '
                                                                'recorded and compares nothing with the later deployment']}],
                                                    ['rollback', 'None: read-only. Admission stays closed.'],
                                                    ['evidence', 'capacity'], ['pre', None], ['pre_export', None]]}],
                                         ['admission',
                                          {'dict': [['name', 'admission'], ['kind', 'operator'],
                                                    ['needs', {'tuple': ['capacity']}],
                                                    ['actions',
                                                     {'tuple': ['Alert inbox evidence, operator-run report, live Stripe '
                                                                'configuration, SOW 4.1 price, capacity report, explicit '
                                                                'founder GO']}],
                                                    ['rollback', 'Admission stays closed.'], ['evidence', 'attest'],
                                                    ['pre', None], ['pre_export', None]]}]]},
                    'KINDS': {'tuple': ['sitting', 'admission']},
                    'SITTING_STEPS': {'tuple': ['baseline', 'decisions', 'production-branch-repoint', 'merge', 'new-resources',
                                                'closed-configuration', 'secret-provision', 'secret-commit',
                                                'compliance-commission', 'ledger-switch', 'routing', 'owner-limits',
                                                'owner-activation:ledger', 'owner-activation:legal',
                                                'owner-activation:compliance', 'owner-activation:finance',
                                                'owner-activation:seo', 'control-activation', 'crash-notification',
                                                'schedule-activation', 'backup-proof', 'schedule-removal', 'portal',
                                                'capacity']},
                    'ADMISSION_RUN_STEPS': {'tuple': ['baseline', 'decisions', 'capacity', 'admission']},
                    'KIND_STEPS': {'dict': [['sitting',
                                             {'tuple': ['baseline', 'decisions', 'production-branch-repoint', 'merge',
                                                        'new-resources', 'closed-configuration', 'secret-provision',
                                                        'secret-commit', 'compliance-commission', 'ledger-switch', 'routing',
                                                        'owner-limits', 'owner-activation:ledger', 'owner-activation:legal',
                                                        'owner-activation:compliance', 'owner-activation:finance',
                                                        'owner-activation:seo', 'control-activation', 'crash-notification',
                                                        'schedule-activation', 'backup-proof', 'schedule-removal', 'portal',
                                                        'capacity']}],
                                            ['admission', {'tuple': ['baseline', 'decisions', 'capacity', 'admission']}]]},
                    'ADMISSION_RUN_NOTE': 'Admission run (round 10): bound to the completed sitting-1 run; this step checks '
                                          'production as it is after sitting 1 against the admission plan (frozen with '
                                          'freeze_plan --kind admission). The baseline export of this run is the last look at '
                                          'the services (round 21): every one must run in it; one that dies later is not seen '
                                          'by this run',
                    'JSON_VALUES_LIMIT': 100000,
                    'LOG_NUMBERS': {'re': '"boot": ?"[0-9a-f]{32}"|"run": ?"cold-[0-9a-f]{32}"|"command": ?"repair end-backup '
                                          'cold-[0-9a-f]{32}"',
                                    'flags': 32},
                    'JSON_STRING': {'re': '"(?:[^"\\\\]|\\\\.)*"', 'flags': 32},
                    'ISO_INSTANT': {'re': '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])',
                                    'flags': 32},
                    'INSTANT_PREFIX': {'re': '[0-9]{4}', 'flags': 32},
                    'COMMITTED_STEPS': {'tuple': ['closed-configuration', 'secret-commit', 'compliance-commission', 'routing',
                                                  'owner-activation:ledger', 'owner-activation:legal',
                                                  'owner-activation:compliance', 'owner-activation:finance',
                                                  'owner-activation:seo', 'control-activation', 'portal']},
                    'COMMITTED_AT': 'committed_at: the clock time just BEFORE you approved the last commit of this step, with '
                                    'the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z',
                    'COMMITTED_HOW': 'committed_at: the clock time just BEFORE you approved the last commit of this step, with '
                                     'the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or '
                                     '2026-12-24T22:05:30Z. If you did not note it: look at the activity of the production '
                                     'environment on Railway for the time of that commit, and give exactly that. If it does '
                                     'not show one: write no time that you did not see, and contact the coordinator. Never '
                                     'take it from the list of deployments: a deployment is made after its commit. If a '
                                     'service was deployed before the commit, it does not run the change: deploy it once more, '
                                     'then read back again',
                    'TYPED_INSTANT': {'re': '([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt '
                                            ']{1,2}([0-9]{1,2}:[0-9]{2})(:[0-9]{2}(?:[.,][0-9]{1,6})?)?[ '
                                            ']?([Zz]|UTC|[+-][0-9]{2}:?[0-5][0-9])',
                                      'flags': 32},
                    'NOT_FROM_THE_LIST': 'is this the time just before the commit? The time of a deployment is later, and with '
                                         'it the runner cannot see whether a service was deployed too early. If it is from the '
                                         'list of deployments: answer no to the question (not Ctrl-C), correct the file and '
                                         'close again',
                    'NOTE_THE_TIME': 'note the time now, before you approve the last commit of this step: the close file needs '
                                     'it. committed_at: the clock time just BEFORE you approved the last commit of this step, '
                                     'with the seconds and the time zone, such as 2026-12-24T14:05:30-08:00 or '
                                     '2026-12-24T22:05:30Z. Deploy after the commit, not before it',
                    'TIME_FOR_EACH_STEPS': {'tuple': ['closed-configuration', 'secret-commit', 'routing',
                                                      'owner-activation:ledger', 'owner-activation:legal',
                                                      'owner-activation:compliance', 'owner-activation:finance',
                                                      'owner-activation:seo', 'control-activation']},
                    'TIME_FOR_EACH': '. If you commit service by service, note the time of each: committed_at can also be '
                                     '{service: time} for every staged service',
                    'NOTHING_BY_HAND': 'was a service rolled back, or deployed or redeployed by hand, since the step before '
                                       'this one was closed (at the first step of an admission run: since sitting 1 ended), '
                                       'without the runner or the checklist asking for it? A rollback runs the old image, the '
                                       'old variables and the old start command as a new deployment; the settings go on '
                                       'showing the new ones, and no file shows it. Only the page of that one deployment does: '
                                       'Deployments, View logs, Details, Configuration, Deploy, Start command. This is a '
                                       'question of its own. If you know that nothing was done by hand, type the words it asks '
                                       'for. If something was, or if you do not know, type NO (not Ctrl-C): that is written '
                                       'down, the step stays open, and you call the coordinator. So is every other answer, '
                                       'Enter alone too; only the right words with a slip in them count as nothing: then '
                                       'nothing is written down, and the same command asks again',
                    'DONE_BY_HAND': 'HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR',
                    'BY_HAND_STEPS': {'tuple': ['production-branch-repoint', 'closed-configuration', 'secret-commit',
                                                'compliance-commission', 'routing', 'owner-activation:ledger',
                                                'owner-activation:legal', 'owner-activation:compliance',
                                                'owner-activation:finance', 'owner-activation:seo', 'control-activation',
                                                'portal', 'ledger-switch', 'owner-limits', 'crash-notification',
                                                'schedule-activation', 'capacity']},
                    'NOT_BEGUN_THEN': 'not begun',
                    'NO_COMMIT_HERE': 'nothing is staged: the names the writer set are live already. There is no commit in '
                                      'this step: leave committed_at out of the close file; deploy the services after this '
                                      'begin. If you do commit something here: note the time just before, with the seconds, '
                                      'and give it as committed_at',
                    'OUR_FILES': {'dict': [['gate5-frozen-plan-v1', 'the frozen plan'],
                                           ['gate5-run-manifest-v4', 'the manifest of a run'],
                                           ['gate5-run-record-v3', 'a record of a run'],
                                           ['gate5-guard-doubt-v2', 'a doubt a run recorded']]},
                    'CODE_NAME': {'re': '[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', 'flags': 32},
                    'PINNED_PLAN_STEPS': {'tuple': ['decisions', 'production-branch-repoint', 'merge']},
                    'STATUS_LOCK_WAIT_SECONDS': 3.0,
                    'WRITER_LOCK_WAIT_SECONDS': 1.0,
                    'STRAY_TMP': {'re': '\\.tmp-(?:[0-9a-f]{32}|writer-[0-9a-f]{16})', 'flags': 32},
                    'PREPARED': {'re': '\\.new-[0-9a-f]{32}', 'flags': 32},
                    'WRITER_TMP': {'re': '\\.tmp-writer-[0-9a-f]{16}', 'flags': 32},
                    'NEVER_OURS': {'tuple': ['.DS_Store', '.localized']},
                    'STOP_FILE': 'STOP',
                    'STOP_MARKERS': '.gate5-stops',
                    'NOTHING_DURABLE': 'NOTHING_DURABLE_TREAT_RUN_AS_STOPPED',
                    'KEPT_NOWHERE': {'dict': [['this_run_is_stopped_but_no_place_kept_it',
                                               'neither the disk nor the key store took this stop, so a later command may not '
                                               'know of it. Give no further command on this run, whatever else this refusal '
                                               'says: not now, not after a restart, and not when the disk or the keychain '
                                               'works again. Call the coordinator']]},
                    'ENDS': {'dict': [['STOP_SEEN',
                                       {'tuple': ['operator', 'a STOP file, a marker, the key-store latch or a STOP record']}],
                                      ['STOP_COMMAND', {'tuple': ['operator', 'the typed `stop`']}],
                                      ['OPERATOR_FAIL', {'tuple': ['operator', 'the typed CLOSE <step> FAIL']}],
                                      ['SIGNAL', {'tuple': ['operator', 'TERM, HUP or INT while a step is begun']}],
                                      ['SITTING1_STOPPED',
                                       {'tuple': ['operator', 'the sitting-1 run of an admission run is stopped']}],
                                      ['RAILWAY_CONFIG_APPLY_USED',
                                       {'tuple': ['fact', 'the guard says so, and the operator typed that it is so']}],
                                      ['COMPLIANCE_STARTED_PAST_CONFIG_LOAD',
                                       {'tuple': ['fact', 'the guard says so, and the operator typed that it is so']}],
                                      ['RECORD_UNCERTAIN',
                                       {'tuple': ['begun',
                                                  'a record announced in the key store that did not land, or a write a crash '
                                                  'left half done']}],
                                      ['WRITER_UNFINISHED',
                                       {'tuple': ['begun',
                                                  'the writer was released, or left a state file, and did not finish']}]]},
                    'STOP_UNREADABLE': 'STOP_FILE_UNREADABLE:NOT_KNOWN_WHETHER_STOPPED_TRY_AGAIN',
                    'NOTHING_BACK': 'put nothing back and take nothing away: not in this directory, not in the record of used '
                                    'evidence, not in the keychain, and no copy of them. Look on Railway what was done last, '
                                    'change nothing there, and contact the coordinator with this screen (his page: '
                                    'docs/deploy/gate5-coordinator-page.md)',
                    'KEYSTORE_VALUE': {'re': '[0-9A-Za-z:-]{1,200}', 'flags': 32},
                    'KEYCHAIN_MAY_ASK': 'writing the record: macOS may ask for the keychain password now. There are %d seconds '
                                        'for it. If the command then refuses KEYSTORE_WRITE_FAILED, unlock the keychain and '
                                        'give the same command again.',
                    'DIR_ANCHOR': {'re': '([0-9a-f-]{36}):([0-9a-f]{64}):([0-9]{1,20})', 'flags': 32},
                    'TRAP': {'tuple': [15, 1, 2]},
                    'NOT_THE_RUNS_DIRECTORY': 'RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR',
                    'COMMITTED': 'COMMITTED',
                    'UNANCHORED_RECORD': 'UNANCHORED_RECORD',
                    'INTENT_WITHOUT_RECORD': 'INTENT_WITHOUT_RECORD',
                    'NESTED_EXPORTS': {'dict': [['staged', {'tuple': ['converged_export']}],
                                                ['capacity', {'tuple': ['end_state_export']}]]},
                    'REGISTRY_NAME': '.gate5-evidence-used',
                    'REGISTRY_FOREIGN': 'EVIDENCE_REGISTRY_ENTRY:CHANGE_NOTHING_THERE_CALL_THE_COORDINATOR',
                    'MARKER_KEYS': {'set': ['n', 'prev', 'run_id', 'step']},
                    'REGISTRY_LOCK_WAIT_SECONDS': 5.0,
                    'REGISTRY_DAMAGE': {'tuple': ['EVIDENCE_REGISTRY', 'EVIDENCE_REGISTRY_BROKEN', 'EVIDENCE_REGISTRY_MISSING',
                                                  'EVIDENCE_REGISTRY_UNANCHORED', 'EVIDENCE_REGISTRY_ANCHOR_INVALID',
                                                  'JSON_TOO_DEEP', 'EVIDENCE_MARKER_NOT_A_REGULAR_FILE',
                                                  'EVIDENCE_MARKER_TOO_LARGE', 'EVIDENCE_MARKER_NOT_UTF8',
                                                  'EVIDENCE_MARKER_MALFORMED', 'EVIDENCE_MARKER_DUPLICATE_KEY',
                                                  'EVIDENCE_MARKER_NON_FINITE_NUMBER', 'EVIDENCE_MARKER_NOT_AN_OBJECT',
                                                  'EVIDENCE_MARKER_TOO_MANY_VALUES', 'EVIDENCE_MARKER_BAD_CHARACTER']},
                    'DECLINED': {'dict': [['BEGIN',
                                           'your answer counts as no. If something on the screen is not as it should be, if '
                                           'the screen says that it is too late, or if you are not sure: leave the step as it '
                                           'is, change nothing on Railway and contact the coordinator. If everything on the '
                                           'screen is right and you are ready: the same begin shows it once more'],
                                          ['CLOSE',
                                           'your answer counts as no, and the step stays as it is. If a line of the screen '
                                           'told you to correct the file: correct it and close again. If something else is not '
                                           'as it should be, or if you are not sure: change nothing on Railway and contact the '
                                           'coordinator. If everything on the screen is right: the same close shows it once '
                                           'more'],
                                          ['FAIL',
                                           'your answer counts as no. A FAIL ends this run for good, and nothing takes it '
                                           'back. If the step went wrong, or if you are not sure: change nothing on Railway, '
                                           'leave the step as it is and contact the coordinator']]},
                    'BY_HAND': 'NOTHING WAS DONE BY HAND',
                    'WHAT_ELSE': 'if you know that it is so. If something was done, or you do not know, type NO (not Ctrl-C)',
                    'DECISION_FP_HEX': 8,
                    'DECISION_TEXT_WIDTH': 100,
                    'DECISION_TEXT_PREFIX': '  | ',
                    'DAMAGED_STATE': 'DAMAGED',
                    'STOP_OF_A_PATH': 'nothing proves which run is here, so this stop holds for this path only. Leave the STOP '
                                      'file where it is, and give status again when the key store answers. If it stays so, '
                                      'contact the coordinator',
                    'A_COPY': 'this directory is a copy of the one of run %s. Nothing done here stops that run: give `stop` in '
                              'its own directory',
                    'NOT_FOR_EVERY_RUN': 'NOT_FOR_EVERY_RUN',
                    'LOG_ROW': {'set': ['captured_at', 'deployment_created_at', 'deployment_id', 'lines']},
                    'LOG_LINE': {'re': '(\\A|.*\\s)ZBM_BACKUP (\\{.*\\})\\s*', 'flags': 32},
                    'LOG_BEGINS': {'dict': [['owner',
                                             {'re': 'INTERRUPTED_WRITE_PUT_ASIDE|NEW|EARLIER_RUN(_LEFT_IN_ORDER)?',
                                              'flags': 32}],
                                            ['observer', {'re': 'ARMED', 'flags': 32}],
                                            ['coordinator',
                                             {'re': 'INTERRUPTED_WRITE_PUT_ASIDE|FIRST_START|START_OVER|FOUND_OPEN|REOPEN_BY_PERSON|BACKUP_ENDED_.*|BACKUP_REFUSED_.*|BACKUP_BEGINS|STAYS_SHUT_(PHASE.*|RUN_NOT_IDLE|OPERATION_NOT_DONE|INTERRUPTED_WRITE|REARM_NOT_DONE|ADVANCE_NOT_DONE|THE_VOLUMES?_.*|OWNER_(LEDGER|LEGAL|COMPLIANCE|FINANCE|SEO)_.*)',
                                              'flags': 32}]]},
                    'LOG_FIELDS': {'dict': [['owner',
                                             {'tuple': [{'set': ['boot', 'fenced', 'member', 'phase', 'reason', 'who']},
                                                        {'set': ['boot', 'files', 'member', 'reason', 'who']}]}],
                                            ['coordinator',
                                             {'tuple': [{'set': ['member', 'open', 'phase', 'reason', 'run', 'who']},
                                                        {'set': ['command', 'member', 'open', 'phase', 'reason', 'run', 'who']},
                                                        {'set': ['due', 'member', 'open', 'phase', 'reason', 'run', 'stage',
                                                                 'who']}]}],
                                            ['observer',
                                             {'tuple': [{'set': ['expected_due', 'reason', 'who']}, {'set': ['reason', 'who']},
                                                        {'set': ['event', 'primary', 'provider_message_ids', 'reason',
                                                                 'secondary', 'who']},
                                                        {'set': ['event', 'level', 'reason', 'who']},
                                                        {'set': ['event', 'reason', 'who']}]}]]},
                    'LOG_REFUSED': {'set': ['member', 'phase', 'reason', 'who']},
                    'ANOTHER_FIRST_DUE': 'THE_OBSERVER_IS_ARMED_FOR_ANOTHER_FIRST_DUE',
                    'BOOT': {'re': '[0-9a-f]{32}', 'flags': 32},
                    'TEST_EVENT': {'re': 'test-[0-9]{4}', 'flags': 32},
                    'LOG_TIME': {'re': '([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})(?:[.,]([0-9]{1,9}))? '
                                       '?(Z|[+-][0-9]{2}:?[0-9]{2})?',
                                 'flags': 32},
                    'SHUT_AND_NEW': {'tuple': ['NEW']},
                    'OWNER_OPEN_WORDS': {'tuple': ['PUBLISH', 'EARLIER_RUN', 'EARLIER_RUN_LEFT_IN_ORDER']},
                    'COORDINATOR_OPEN_WORDS': {'tuple': ['OPENED', 'FOUND_OPEN']},
                    'OBSERVER_LAST_WORDS': {'tuple': ['ALERT', 'ALERTS_GO_ON']},
                    'TROUBLES': {'dict': [['APPLICATION_SAYS_ITS_STORE_IS_DAMAGED',
                                           {'tuple': ['DAMAGED',
                                                      'deploy that service again, then repair reopen: for that check all five '
                                                      'are shut, and stay shut if the damage is real. If the business is in '
                                                      'use, ask the coordinator of this project first']}],
                                          ['APPLICATION_DOES_NOT_ANSWER',
                                           {'tuple': ['NO_ANSWER',
                                                      'deploy that service again. If it does not open by itself within a '
                                                      'minute: repair reopen']}],
                                          ['STORAGE_NOT_MEASURED',
                                           {'tuple': ['STORAGE', 'look at the log of that service, and deploy it again']}],
                                          ['STORAGE',
                                           {'tuple': ['STORAGE',
                                                      'no client before the storage release. Contact the coordinator of this '
                                                      'project: the mail says what is near its limit, the store or the time '
                                                      'that its copy takes']}],
                                          ['START',
                                           {'tuple': ['START AT RISK',
                                                      'deploy only what cannot wait. Contact the coordinator of this project: '
                                                      'the mail says how full it is']}],
                                          ['SHUT',
                                           {'tuple': ['LOCKED', 'what the mail says: a command, or to wait and give none']}],
                                          ['NOT_SETTLED',
                                           {'tuple': ['NOT_SETTLED',
                                                      'what the mail says: a command, or contact the coordinator of this '
                                                      'project before anything is started anew']}],
                                          ['NOT_HEARD',
                                           {'tuple': ['NOT_HEARD',
                                                      'look on Railway whether the coordinator service runs. If it has '
                                                      'stopped, deploy it again. If it runs, leave it alone and contact the '
                                                      'coordinator of this project']}],
                                          ['WOULD_NOT_START_AGAIN',
                                           {'tuple': ['WOULD NOT START AGAIN',
                                                      'let every service run as it runs: the business stays open only as long as nobody starts '
                                                      'one anew. Contact the coordinator of this project: the mail names a list, and what is done'
                                                      ' with it is the decision of the founder']}],
                                          ['NEW_MONEY_IS_HELD',
                                           {'tuple': ['NEW MONEY IS HELD',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE',
                                           {'tuple': ['NEW MONEY IS HELD',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['BOOKS_AND_STRIPE_DIFFER',
                                           {'tuple': ['BOOKS AND STRIPE DIFFER',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['NOBODY_COMPARES_BOOKS_AND_STRIPE',
                                           {'tuple': ['NOBODY COMPARES',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['THE_WATCH_AFTER_THE_RECOVERY_IS_OVER',
                                           {'tuple': ['RECOVERY IS OVER',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['BOOKS_AND_STRIPE_ARE_NOT_COMPARED',
                                           {'tuple': ['BOOKS NOT COMPARED',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['INVOICES_ARE_HELD',
                                           {'tuple': ['INVOICES TO LOOK AT',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ',
                                           {'tuple': ['WHO WAITS FOR US',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM',
                                           {'tuple': ['PAGES WAIT FOR YOUR WORD',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['PAGES_CAN_STILL_BE_PAID',
                                           {'tuple': ['PAGES ARE OPEN',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['A_PAYMENT_HAS_NO_INVOICE',
                                           {'tuple': ['NO PAYMENT PAGES',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP',
                                           {'tuple': ['LOOK AT THESE INVOICES',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['THE_DOOR_COULD_NOT_BE_TOLD',
                                           {'tuple': ['THE DOOR IS NOT TOLD',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['MONEY_BELONGS_TO_NO_INVOICE',
                                           {'tuple': ['PAID TWICE',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['A_PAYMENT_IS_SETTLED_BY_A_PERSON',
                                           {'tuple': ['SETTLED BY YOUR WORD',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['THE_RECORD_AT_THE_DOOR_IS_NOT_WHOLE',
                                           {'tuple': ['THE BUSINESS WAITS FOR YOU',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['RECOVERY_BEGUN',
                                           {'tuple': ['RECOVERY HAS BEGUN',
                                                      'this belongs to a recovery, not to a sitting. Contact the coordinator of this project']}],
                                          ['NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN',
                                           {'tuple': ['NOBODY KNOWS',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD',
                                           {'tuple': ['A PART WAS NOT UNDERSTOOD',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['IT_IS_OPEN_ON_AN_OLDER_VOLUME',
                                           {'tuple': ['OLDER VOLUME',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT',
                                           {'tuple': ['OLDER VOLUME',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES',
                                           {'tuple': ['BOTH COPIES ARE BAD',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ',
                                           {'tuple': ['A COPY IS BAD',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['THE_DAILY_LOOK_FAILS',
                                           {'tuple': ['A LOOK FAILS',
                                                      'contact the coordinator of this project. Until then put in no other volume and start nothing anew']}],
                                          ['DOWN',
                                           {'tuple': ['LOCKED',
                                                      'wait until the work that is under way has ended; the next mail then '
                                                      'names the command']}],
                                          ['BLOCKED',
                                           {'tuple': ['NO_BACKUP_POSSIBLE',
                                                      'what the mail says: it names the reason and one command. The business '
                                                      'is open, only the next backup cannot begin']}],
                                          ['NO_BACKUP',
                                           {'tuple': ['BACKUP_FAILED', 'contact the coordinator of this project']}],
                                          ['ARCHIVE_FULL',
                                           {'tuple': ['ARCHIVE_FULL', 'contact the coordinator of this project']}],
                                          ['RECOVERY_LOCKED',
                                           {'tuple': ['LOCKED', 'contact the coordinator of this project']}]]},
                    'DEPLOYS': {'tuple': ['APPLICATION_SAYS_ITS_STORE_IS_DAMAGED', 'APPLICATION_DOES_NOT_ANSWER',
                                          'STORAGE_NOT_MEASURED', 'START']},
                    'FOR_INFORMATION': {'tuple': ['OPENED_BY_ITSELF:', 'BACKUP_DONE:']},
                    'OWN_VOLUME': {'dict': [['coordinator',
                                             'nothing can be written there: no backup, and no reopening. The mail may also '
                                             'name the time that a copy takes: at its limit every backup fails'],
                                            ['observer', 'nobody can be mailed']]},
                    'FILLS_UP': {'tuple': ['STORAGE', 'START']},
                    'STAGED_EXTRA': {'dict': [['closed-configuration',
                                               {'set': ['backup_first_due_utc_seconds', 'converged_export',
                                                        'converged_values']}],
                                              ['control-activation',
                                               {'set': ['alert_delivery_receipt_id', 'seo_capabilities_by_env',
                                                        'supervisor_logs', 'through_the_coordinator']}],
                                              ['owner-activation:ledger', {'set': ['supervisor_logs']}],
                                              ['owner-activation:legal', {'set': ['supervisor_logs']}],
                                              ['owner-activation:compliance', {'set': ['supervisor_logs']}],
                                              ['owner-activation:finance', {'set': ['supervisor_logs']}],
                                              ['owner-activation:seo', {'set': ['supervisor_logs']}]]},
                    'HEALTH_STEPS': {'tuple': ['control-activation', 'owner-activation:ledger', 'owner-activation:legal',
                                               'owner-activation:compliance', 'owner-activation:finance',
                                               'owner-activation:seo']},
                    'DATA_PATH_NAME': {'re': '[A-Z][A-Z0-9_]*(_DATA_DIR|_LOG_PATH)', 'flags': 32},
                    'CONVERGE_SETTINGS': {'tuple': ['startCommand', 'restartPolicyType', 'drainingSeconds', 'overlapSeconds']},
                    'EMPTY_DOMAINS': {'dict': [['serviceDomains', {'list': []}], ['customDomains', {'list': []}]]},
                    'STAGED_OVER_HOW': 'by this export these names are live with the values the writer set, and a change is '
                                       'staged over them. Most of those values were generated: nobody knows them, and '
                                       'committing the staged change would replace them. Do not commit. Look at each on '
                                       'Railway. It is live: discard its staged change, stage nothing in its place, and make '
                                       'the export again. It is only staged and not live: variableNames holds the names that '
                                       'are live, so take it out of variableNames there. If you cannot tell which: commit '
                                       'nothing and contact the coordinator',
                    'OWN_CHANGES_WAIT': 'this export was made while changes were still staged. Look at them on Railway: if '
                                        'they are the changes of this step, they must be committed: note the time just before '
                                        '(committed_at), commit them, deploy the services, then make the export and the '
                                        'readbacks again. What does not belong to this step: discard it, never commit it',
                    'EXPECTED_STEPS': {'tuple': ['baseline', 'new-resources', 'closed-configuration', 'secret-provision']},
                    'VOLUME_FIELDS': {'tuple': ['id', 'serviceId', 'mountPath', 'sizeMB', 'region', 'name', 'state']},
                    'FIELD_SPECS': {'tuple': [{'tuple': ['service', 'source', 'source', 'eq']},
                                              {'tuple': ['service', 'build', 'build', 'eq']},
                                              {'tuple': ['service', 'deploy', 'deploy', 'keys']},
                                              {'tuple': ['service', 'variableNames', 'names', 'names']},
                                              {'tuple': ['service', 'domains', 'domains', 'eq']},
                                              {'tuple': ['service', 'tcpProxies', 'tcp', 'eq']},
                                              {'tuple': ['service', 'mounts', 'mounts', 'eq']},
                                              {'tuple': ['service', 'state', 'state', 'eq']},
                                              {'tuple': ['service', 'latestDeployment', 'latestDeployment', 'expected-only']},
                                              {'tuple': ['volume', 'id', 'id', 'eq']},
                                              {'tuple': ['volume', 'serviceId', 'serviceId', 'eq']},
                                              {'tuple': ['volume', 'mountPath', 'mountPath', 'eq']},
                                              {'tuple': ['volume', 'sizeMB', 'sizeMB', 'eq']},
                                              {'tuple': ['volume', 'region', 'region', 'eq']},
                                              {'tuple': ['volume', 'name', 'name', 'eq']},
                                              {'tuple': ['volume', 'state', 'state', 'eq']},
                                              {'tuple': ['environment', 'region', 'region', 'eq']},
                                              {'tuple': ['environment', 'buckets', 'buckets', 'eq']},
                                              {'tuple': ['environment', 'sharedVariableNames', 'sharedVariableNames', 'eq']},
                                              {'tuple': ['environment', 'workspaceName', 'workspaceName', 'eq']},
                                              {'tuple': ['environment', 'isEphemeral', 'isEphemeral', 'eq']}]},
                    'NOT_REPORTED': 'not reported by the export (null on both sides)',
                    'EXPECTED_ONLY_REASON': 'changes with every deploy (compared only for client-portal in a sitting run: '
                                            'null)',
                    'PORTAL_DOMAIN_PORT': ':8480',
                    'PORTAL_UNKNOWN': {'dict': [['image', '<approved-public-portal-digest>'],
                                                ['domain', '<Railway-returned-portal-domain>:8480']]},
                    'END_STATE_KEYS': {'set': ['deployments', 'env', 'services', 'volumes']},
                    'EXPORT_WORDS_ON_SCREEN': 3,
                    'ITS_TRACE_IS_ON_PRODUCTION': 'THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT',
                    'PORTAL_HEALTH_ADDRESS': {'re': 'https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63})/health',
                                              'flags': 258},
                    'CONVERGED_VALUES_KEYS': {'set': ['captured_at', 'roles']},
                    'EXPORT_SOURCE': "source: the operator's export of production; the runner compares its content and checks "
                                     'its capture time, it does not read Railway itself',
                    'READBACK_SOURCE': "source: the operator's readback; the runner checks its form, names, flags and capture "
                                       'time, it does not read Railway itself',
                    'EVIDENCE_KINDS': {'dict': [['baseline',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'step'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'BASELINE'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['adopt',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'step'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'ADOPT'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['converge',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'CONVERGE'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['inventory',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'INVENTORY'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['decisions',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'none'], ['fields', {'tuple': []}],
                                                          ['code', 'DECISIONS'],
                                                          ['source',
                                                           'source: the pinned decisions file and the fingerprints typed at '
                                                           'this terminal; production is not read']]}],
                                                ['writer_state',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'none'], ['fields', {'tuple': []}],
                                                          ['code', 'WRITER'],
                                                          ['source',
                                                           "source: the writer's own state file in the run directory; "
                                                           'production is checked at begin of secret-commit']]}],
                                                ['images_before',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'IMAGES_BEFORE'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['repoint',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['rows', 'services']}]}],
                                                          ['when', 'step'], ['fields', {'tuple': ['captured_at']}],
                                                          ['code', 'REPOINT'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['production_readback',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['rows', 'services']}]}],
                                                          ['when', 'step'], ['fields', {'tuple': ['services.*.captured_at']}],
                                                          ['code', 'READBACK'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself; '
                                                           'the merge commit is checked with local git']]}],
                                                ['staged',
                                                 {'row': [['ids',
                                                           {'tuple': [{'tuple': ['export', 'converged_export']},
                                                                      {'tuple': ['rows', 'supervisor_logs']},
                                                                      {'tuple': ['receipt', 'alert_delivery_receipt_id']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['captured_at', '?supervisor_logs.*.captured_at',
                                                                      '?own_start_commands.captured_at',
                                                                      '?converged_values.captured_at',
                                                                      '?converged_export.captured_at']}],
                                                          ['code', 'STAGED'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['seo_activation',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['rows', 'supervisor_logs']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['captured_at', '?supervisor_logs.*.captured_at']}],
                                                          ['code', 'HEALTH'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['secret_commit',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['rows', 'services']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['captured_at', 'services.*.captured_at',
                                                                      'live_names_captured_at']}],
                                                          ['code', 'READBACK'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['ledger_switch',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['captured_at', 'compliance_names_captured_at']}],
                                                          ['code', 'LEDGER_SWITCH'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['routing',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['rows', 'services']}]}],
                                                          ['when', 'step'],
                                                          ['fields', {'tuple': ['captured_at', 'services.*.captured_at']}],
                                                          ['code', 'READBACK'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['commission',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['compliance', 'after_the_one_shot']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['start_command_captured_at',
                                                                      '?after_the_one_shot.captured_at']}],
                                                          ['code', 'COMMISSION'],
                                                          ['source',
                                                           'source: the output of the image-pinned compliance_commission.py as '
                                                           'the operator copied it; it carries no capture time (accepted: the '
                                                           'one-shot runs once per store); start_command_readback is the '
                                                           "operator's readback with its own capture time"]]}],
                                                ['crash',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['row', None]}]}], ['when', 'step'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'CRASH'],
                                                          ['source',
                                                           "source: the operator's statement that the deployment crashed and "
                                                           'that the matching email arrived; the runner checks the target, the '
                                                           'new deployment id and the times only']]}],
                                                ['schedule',
                                                 {'row': [['ids',
                                                           {'tuple': [{'tuple': ['trigger', 'trigger_runs']},
                                                                      {'tuple': ['rows', 'supervisor_logs']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['captured_at', '?trigger_runs.captured_at',
                                                                      '?supervisor_logs.*.captured_at']}],
                                                          ['code', 'SCHEDULE'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['capacity',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', 'end_state_export']}]}],
                                                          ['when', 'step'],
                                                          ['fields',
                                                           {'tuple': ['measured_at', '?end_state_export.captured_at']}],
                                                          ['code', 'CAPACITY'],
                                                          ['source',
                                                           "source: the operator's measurement; the runner computes the "
                                                           'thresholds from it; end_state_export (a sitting run): source: the '
                                                           "operator's export of production; the runner compares its content "
                                                           'and checks its capture time, it does not read Railway itself']]}],
                                                ['compliance_guard',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'GUARD'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['writer_export',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}],
                                                          ['code', 'SECRET_COMMIT_EXPORT'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['commission_guard',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'GUARD'],
                                                          ['source',
                                                           "source: the operator's readback; the runner checks its form, "
                                                           'names, flags and capture time, it does not read Railway itself']]}],
                                                ['close_export',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'step'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'CLOSE_EXPORT'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['commission_export',
                                                 {'row': [['ids', {'tuple': [{'tuple': ['export', None]}]}], ['when', 'last'],
                                                          ['fields', {'tuple': ['captured_at']}], ['code', 'COMMISSION_EXPORT'],
                                                          ['source',
                                                           "source: the operator's export of production; the runner compares "
                                                           'its content and checks its capture time, it does not read Railway '
                                                           'itself']]}],
                                                ['attest',
                                                 {'row': [['ids', {'tuple': []}], ['when', 'none'], ['fields', {'tuple': []}],
                                                          ['code', 'ATTEST'],
                                                          ['source',
                                                           "source: the operator's statement only: the runner checks that "
                                                           "exactly this step's named checks are listed, not that they are "
                                                           'true']]}]]},
                    'THREE_AN_HOUR': 'Once the coordinator has opened the five owners, every new deployment of one of them '
                                     'shuts all five for a moment; then the coordinator opens them by itself, at most three '
                                     'times an hour. So one after another, and after each wait until the log of the '
                                     'coordinator says OPENED. A stop can take 40 seconds. If it says STAYS_SHUT_: one command '
                                     'opens all five again: in the container of the coordinator /opt/venv/bin/python -I -B '
                                     '/opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all five are open. '
                                     'Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: '
                                     'deploy that service once more (each of them, if several are named), then the same '
                                     'command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that '
                                     'ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a '
                                     'command: a backup had broken off; contact the coordinator of this project before you '
                                     'give that one. Any other word: change nothing, contact the coordinator of this project. '
                                     'Before you deploy an owner or the coordinator once the five were opened, look at the '
                                     'last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, '
                                     'NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, '
                                     'and a deployment would break it. Wait until the last line is none of these',
                    'DEPLOY_AGAIN': {'tuple': ['DEPLOYMENT_NOT_AFTER_THE_COMMIT:', 'DEPLOYMENT_NOT_AFTER_BEGIN:',
                                               'NOT_DEPLOYED_SINCE:', 'NOT_DEPLOYED:', 'DEPLOYMENT_GONE:', 'READBACK_REPLAYED:',
                                               'DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:', 'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:',
                                               'SERVICE_NOT_RUNNING:']},
                    'ONLY_WAIT': 'SERVICE_NOT_RUNNING_YET:',
                    'OWN_COMMITS': '. If you committed service by service and deployed each after its own commit, say so in '
                                   "this step's close file: committed_at = {service: time} for every staged service",
                    'LOOK_AT_THE_TIME': '. Before you deploy anything: is committed_at really the time of the commit? If it is '
                                        'a later one, correct it and give the same command again; then none has to be deployed',
                    'THE_FREEZE': 'the freeze',
                    'STEP_CHANGES': {'dict': [['production-branch-repoint', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['closed-configuration', {'tuple': ['phase', 'all', {'tuple': []}]}],
                                              ['secret-commit', {'tuple': ['writer', 'repo-sourced', {'tuple': []}]}],
                                              ['compliance-commission', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['ledger-switch', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['routing', {'tuple': ['phase', 'repo-sourced', {'tuple': ['ledger']}]}],
                                              ['owner-limits', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['owner-activation:ledger', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['owner-activation:legal', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['owner-activation:compliance', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['owner-activation:finance', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['owner-activation:seo', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['control-activation', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['crash-notification', {'tuple': ['crash target', 'all', {'tuple': []}]}],
                                              ['schedule-activation', {'tuple': ['phase', 'later', {'tuple': []}]}],
                                              ['portal', {'tuple': ['phase', 'later', {'tuple': []}]}]]},
                    'NEW_DEPLOYMENT': {'dict': [['production-branch-repoint', 'perhaps'], ['merge', 'none'],
                                                ['new-resources', 'none'], ['closed-configuration', 'new'],
                                                ['secret-commit', 'new'], ['compliance-commission', 'new'],
                                                ['ledger-switch', 'new'], ['routing', 'new'], ['owner-limits', 'new'],
                                                ['owner-activation:ledger', 'new'], ['owner-activation:legal', 'new'],
                                                ['owner-activation:compliance', 'new'], ['owner-activation:finance', 'new'],
                                                ['owner-activation:seo', 'new'], ['control-activation', 'new'],
                                                ['crash-notification', 'crashed'], ['schedule-activation', 'new'],
                                                ['portal', 'new']]},
                    'CLOSE_TAKES_AN_EXPORT': {'tuple': ['production-branch-repoint', 'merge', 'secret-commit',
                                                        'compliance-commission', 'ledger-switch', 'routing', 'owner-limits',
                                                        'owner-activation:ledger', 'owner-activation:legal',
                                                        'owner-activation:compliance', 'owner-activation:finance',
                                                        'owner-activation:seo', 'control-activation', 'crash-notification',
                                                        'schedule-activation', 'portal']},
                    'CANNOT_RUN': {'dict': [['legal', {'tuple': ['secret-commit', 'owner-activation:legal']}],
                                            ['finance', {'tuple': ['secret-commit', 'owner-activation:finance']}],
                                            ['seo', {'tuple': ['secret-commit', 'routing']}],
                                            ['compliance',
                                             {'tuple': ['production-branch-repoint', 'owner-activation:compliance']}],
                                            ['coordinator', {'tuple': ['new-resources', 'control-activation']}],
                                            ['observer', {'tuple': ['new-resources', 'control-activation']}],
                                            ['backup-trigger', {'tuple': ['new-resources', 'schedule-activation']}],
                                            ['client-portal', {'tuple': ['production-branch-repoint', 'portal']}]]},
                    'NOT_DEPLOYED_HOW': 'the change is saved on Railway, but no deployment runs it. If it still waits there: '
                                        'press Deploy for it. If nothing waits any more: press Redeploy on the row of the '
                                        'newest deployment of each service named here. That takes the variables of now; nobody '
                                        'has tried whether it takes a new image or new limits, and a start command it does not '
                                        'take: look at the page of the new deployment. Then take a new export',
                    'COPIED_HOW': 'committed_at of this step is the time of a deployment, to the second: it was probably '
                                  'copied from the list of deployments, and is not the time of the commit. Nothing has to be '
                                  'deployed for that. The runner knows only that these deployments were made after the step '
                                  'was begun, not that they came after its commit. Look at the activity of the production '
                                  'environment on Railway now: a service that was deployed BEFORE the commit does not run the '
                                  'change; deploy only that one once more, and export again',
                    'FIRST_DUE_ANEW': 'If observer itself has an old number (the day changed after you staged it): note the '
                                      'time, set BACKUP_FIRST_DUE_UTC_SECONDS=%s on observer, commit, deploy observer, read '
                                      'its values and make the export again, and close with backup_first_due_utc_seconds the '
                                      'same number; committed_at can be {service: time}, with the new time for observer and '
                                      'the old one for the others',
                    'FIRST_DUE_MARGIN': {'seconds': 3600.0},
                    'FIRST_DUE_STEPS': {'tuple': ['control-activation', 'schedule-activation']},
                    'STEP_OF_KIND': {'dict': [['baseline', 'baseline'], ['adopt', 'new-resources'], ['converge', None],
                                              ['inventory', None], ['decisions', 'decisions'],
                                              ['writer_state', 'secret-provision'], ['images_before', None],
                                              ['repoint', 'production-branch-repoint'], ['production_readback', 'merge'],
                                              ['staged', None], ['seo_activation', 'owner-activation:seo'],
                                              ['secret_commit', 'secret-commit'], ['ledger_switch', 'ledger-switch'],
                                              ['routing', 'routing'], ['commission', 'compliance-commission'],
                                              ['crash', 'crash-notification'], ['schedule', 'schedule-activation'],
                                              ['capacity', 'capacity'], ['compliance_guard', None], ['writer_export', None],
                                              ['commission_guard', None], ['close_export', None], ['commission_export', None],
                                              ['attest', None]]},
                    'TAKEN_HOW': 'the time in the file was taken from the list of deployments. A deployment is made after its '
                                 'commit, so the commit was earlier. Do not deploy anything for this. Look at the activity of '
                                 'the production environment on Railway for the time of the commit, write exactly that as '
                                 'committed_at, and give the same command again. If it does not show one: write no time that '
                                 'you did not see, and contact the coordinator',
                    'CRASH_OF_AN_OLD_ONE': {'dict': [['how',
                                                      'the file shows a crash of a deployment that was there before this step. '
                                                      'The step needs the crash of a NEW one. First look whether the id and '
                                                      'the time were copied from the right row. If they were: make the '
                                                      'approved crash once more, as the step says, with a new deployment of '
                                                      'backup-trigger, wait for its e-mail, and give the file of that crash. A '
                                                      'new deployment that runs well is no crash and does not help']]},
                    'CRASH_TARGET': 'backup-trigger',
                    'CRASH_KEYS': {'set': ['captured_at', 'crashed_at', 'deployment_created_at', 'deployment_id',
                                           'deployment_status', 'matching_email_received', 'service']},
                    'ROUTING_REDEPLOYED': {'tuple': ['detection', 'orchestrator', 'stripe-gateway']},
                    'LEDGER_READBACK_FIELDS': {'set': ['captured_at', 'deployment_created_at', 'deployment_id', 'image_sha256',
                                                       'source']},
                    'COMMISSION_LOG_RECORDS_MAX': 16,
                    'NOTHING_AFTER_THE_ONE_SHOT': 'COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT',
                    'AFTER_THE_ONE_SHOT': {'set': ['captured_at', 'deployment_created_at', 'deployment_id', 'log_ends_at',
                                                   'start_command']},
                    'NEVER_AGAIN': 'do not redeploy and do not restart Compliance while its newest deployment is the one-shot: '
                                   'it would run again',
                    'SCHEDULE_KEYS': {'set': ['captured_at', 'cron', 'first_due_utc_seconds', 'trigger_launch_enabled']},
                    'TRIGGER_HAS_ENDED': {'seconds': 780.0},
                    'TRIGGER_RUNS': {'set': ['captured_at', 'deployment_created_at', 'deployment_id', 'start_command']},
                    'ADMIN_ROLES': {'dict': [['coordinator',
                                              '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py coordinator'],
                                             ['observer',
                                              '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py observer'],
                                             ['backup-trigger',
                                              '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py trigger']]},
                    'ATTEST_STEPS': {'tuple': ['merge', 'backup-proof', 'schedule-removal', 'portal', 'admission']},
                    'MERGE_BASE_COMMIT': '87e98a58580932eef882660318f4117dfe7c4569',
                    'COMMIT': {'re': '[0-9a-f]{40}', 'flags': 32},
                    'MAIN_REF': 'refs/remotes/origin/main',
                    'MAIN_LINE_LIMIT': 100000,
                    'PARTIAL_CLONE_KEYS': '^(extensions\\.partialclone|remote\\..*\\.(promisor|partialclonefilter))$',
                    'CODE_IN_REPO': 'deploy/gate5/',
                    'PLANNED_MERGE': 'ffffffffffffffffffffffffffffffffffffffff',
                    'CLAIMED': {'tuple': ['deployment_id', 'deployment_created_at', 'image_sha256']},
                    'LOOKED_UP': 'typed: the last 12 characters of its digest, looked up on Railway',
                    'TYPED_NAME': 'typed: REPLACE and the name of the service',
                    'DIGEST_TAIL': 12,
                    'CAPTURE_WINDOW': {'seconds': 1800.0},
                    'CAPTURE_SKEW': {'seconds': 60.0},
                    'MARK_LENGTH': 7,
                    'KNOWN_MARK': {'re': '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{64}|[0-9a-f]{40}', 'flags': 32},
                    'STATE_MISSING': 'WRITER_STATE_MISSING',
                    'COMMISSION_GUARD_EXTRA': {'set': ['staged_on_compliance', 'unrelated_staged_changes']},
                    'NEVER_STARTED': 'never started',
                    'PAST': 'past config.load',
                    'GUARD_PLACES': {'dict': [['past config.load',
                                               'its log goes further than config.load. That must not be: change nothing on '
                                               'Railway and contact the coordinator'],
                                              ['', 'Railway still works on it, so it has not ended yet'],
                                              ['never started',
                                               'no process of ours ever ran: its image was not pulled, Railway skipped it, or '
                                               'it waits for an approval'],
                                              ['config.load', 'its log ends at config.load']]},
                    'DID_IT_RUN_PAST': 'Did it run past config.load? Then write exactly: past config.load. If you do not know, '
                                       'look at its log on Railway. If you still cannot tell, call the coordinator',
                    '_IN_WORK': {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                          ['past config.load', 'FATAL']]},
                    '_IT_RUNS': {'dict': [['config.load', 'WAIT'], ['never started', 'UNKNOWN'], ['', 'WAIT'],
                                          ['past config.load', 'FATAL']]},
                    '_IT_ENDED': {'dict': [['config.load', 'CLEAN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                           ['past config.load', 'FATAL']]},
                    '_NOT_BEGUN': {'dict': [['config.load', 'UNKNOWN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                            ['past config.load', 'FATAL']]},
                    'GUARD_TABLE': {'dict': [['SUCCESS',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'UNKNOWN'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['SLEEPING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'UNKNOWN'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['BUILDING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['DEPLOYING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['INITIALIZING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['QUEUED',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['WAITING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['REMOVING',
                                              {'dict': [['config.load', 'WAIT'], ['never started', 'WAIT'], ['', 'WAIT'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['CRASHED',
                                              {'dict': [['config.load', 'CLEAN'], ['never started', 'UNKNOWN'], ['', 'UNKNOWN'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['FAILED',
                                              {'dict': [['config.load', 'CLEAN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['REMOVED',
                                              {'dict': [['config.load', 'CLEAN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['SKIPPED',
                                              {'dict': [['config.load', 'UNKNOWN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                                        ['past config.load', 'FATAL']]}],
                                             ['NEEDS_APPROVAL',
                                              {'dict': [['config.load', 'UNKNOWN'], ['never started', 'CLEAN'], ['', 'UNKNOWN'],
                                                        ['past config.load', 'FATAL']]}]]},
                    'HARD_TO_SEE': {'re': '[^\\x20-\\x7e]', 'flags': 32},
                    'WAIT_HOW': 'right after a deployment Railway shows such a word for a few minutes, and it changes by '
                                'itself. Change nothing. Look again in 5 minutes, read the guard and the export again and give '
                                'the same begin with the new files. If one of these words still stands there after 15 minutes: '
                                'do not look again, contact the coordinator, whatever its log says. If its log goes further '
                                'than config.load, write "past config.load" as its stopped_at',
                    'GUARD_ROW': {'set': ['deployment_status', 'stopped_at']},
                    'MOST_DEPLOYMENTS': 1000,
                    'STOP_DEADLINE_SECONDS': 60.0,
                    'HALT_DEADLINE_SECONDS': 30.0,
                    'DISK_REFUSES': 'the disk of this Mac is full or refuses: the stop holds already, only its record could '
                                    'not be written. Make room on this Mac (or connect the disk), then give `stop` on this run '
                                    'again until it answers 0. Do nothing more on Railway for this run. If it has not answered '
                                    '0 after three tries, do not repeat it: the stop holds all the same. Contact the '
                                    'coordinator',
                    'CANNOT_PRINT': 'CANNOT_PRINT',
                    'COPY_NOW': 'before the next command: copy the run directory and the record of used evidence to the other '
                                'disk, with the command under "The copy after every step" in the checklist',
                    'LANDED': {'dict': [['PASS', 'PASS_COMMITTED_THEN_'], ['UNKNOWN', 'STEP_IS_BEGUN_THEN_']]},
                    'SEE_STATUS': {'dict': [['the_step_is_begun',
                                             'do not begin it again: status --run <run> shows its actions and what comes '
                                             'next']]},
                    'SEE_CLOSED': {'dict': [['the_step_is_closed',
                                             'it is closed PASS and stays so: do not give this command again. status --run '
                                             '<run> shows what comes next']]},
                    'ORDERS': {'set': ['deploy_once_more', 'first', 'how', 'next', 'wait_for']},
                    'GUARD_KINDS': {'dict': [['compliance_guard', {'set': []}],
                                             ['commission_guard',
                                              {'set': ['staged_on_compliance', 'unrelated_staged_changes']}]]},
                    'GUARD_KEY_NAMES': {'tuple': ['captured_at', 'compliance_deployments', 'compliance_variable_names',
                                                  'deployment_status', 'railway_config_apply_used', 'staged_on_compliance',
                                                  'stopped_at', 'unrelated_staged_changes']},
                    'GUARD_SHARED_KEYS': {'set': ['captured_at', 'deployment_status', 'unrelated_staged_changes']},
                    '_GUARD_MARKS': {'set': ['compliancedeployments', 'compliancevariablenames', 'railwayconfigapplyused',
                                             'stagedoncompliance', 'stoppedat']},
                    '_JSON_ESCAPE': {'re': '\\\\(u[0-9A-Fa-f]{4}|.)', 'flags': 48},
                    '_JSON_SIMPLE_ESCAPES': {'dict': [['b', '\x08'], ['f', '\x0c'], ['n', '\n'], ['r', '\r'], ['t', '\t']]},
                    'QUOTED': {'dict': [['"', {'re': '"((?:[^"\\\\]|\\\\.)*)"', 'flags': 48}],
                                        ["'", {'re': "'((?:[^'\\\\]|\\\\.)*)'", 'flags': 48}]]},
                    'KEY_COLON': {'re': '\\s{0,64}:', 'flags': 32},
                    'ANY_QUOTE': {'re': '["\']', 'flags': 32},
                    'PLACED': {'dict': [['"',
                                         {'re': '(?<!\\\\)(?="((?:[^"\\\'\\\\\\r\\n]|\\\\.){1,200})"\\s{0,64}:)', 'flags': 32}],
                                        ["'",
                                         {'re': '(?<!\\\\)(?=\'((?:[^"\\\'\\\\\\r\\n]|\\\\.){1,200})\'\\s{0,64}:)',
                                          'flags': 32}]]},
                    'KEY_PLACE': {'re': '(?:^|[\\r\\n{}\\[\\],"\\x27]|[0-9]|true|false|null)[ \\t]{0,64}\\Z', 'flags': 32},
                    'NEAR_KEY': {'re': '(["\\x27])([^"\\x27\\\\\\r\\n]{1,200})\\1\\s{0,64}:', 'flags': 32},
                    'NOT_A_GUARD': 'THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_GUARD_WITH_--evidence',
                    'GUARD_IN_EXPORT': 'THE_EXPORT_FILE_IS_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_EXPORT_WITH_--production-export',
                    'DOUBT_PHRASES': {'dict': [['COMPLIANCE_STARTED_PAST_CONFIG_LOAD', 'COMPLIANCE RAN PAST CONFIG.LOAD'],
                                               ['RAILWAY_CONFIG_APPLY_USED', 'RAILWAY CONFIG APPLY WAS USED']]},
                    'DOUBT_CODE': 'THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED',
                    'DOUBT_IN_EXPORT': 'THE_EXPORT_SAYS_WHAT_MUST_NOT_BE:NOTHING_ENDED',
                    'DOUBT_NOT_KEPT': 'THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:',
                    'DOUBT_LOOK': {'dict': [['COMPLIANCE_STARTED_PAST_CONFIG_LOAD',
                                             'open the log of every deployment of Compliance on Railway: does one go further '
                                             'than config.load?'],
                                            ['RAILWAY_CONFIG_APPLY_USED',
                                             'did anybody give `railway config apply`? Ask whoever worked on the project, and '
                                             'look at the activity of the production environment on Railway']]},
                    'DOUBT_ROWS': 20,
                    'DOUBT_SCHEMA': 'gate5-guard-doubt-v2',
                    'DOUBT_KEYS': {'set': ['at', 'facts', 'file_sha256', 'guard_captured_at', 'hmac', 'kind', 'n', 'run_id',
                                           'schema', 'step', 'the_file_says', 'why']},
                    'DOUBT_KINDS': {'tuple': ['ASKED', 'UNJUDGED', 'HAND_DEPLOYMENT', 'CLOCK_WAS_AHEAD']},
                    'MOST_UNJUDGED': 200,
                    'MOST_CLOCK_LINES': 20,
                    'EXPORT_AND_NO_GUARD': {'tuple': ['baseline', 'new-resources', 'closed-configuration', 'secret-provision']},
                    'DOUBTS_ON_SCREEN': 5,
                    'NOT_JUDGED': {'dict': [['judged',
                                             'nothing: no row of this file was looked at, and none of its text is shown or '
                                             'kept. So look on Railway yourself: open the log of every deployment of '
                                             'Compliance on Railway: does one go further than config.load? And: did anybody '
                                             'give `railway config apply`? Ask whoever worked on the project, and look at the '
                                             'activity of the production environment on Railway If yes, contact the '
                                             'coordinator']]},
                    'ANY_DIGEST': {'re': '\\b[0-9a-f]{16,64}\\b', 'flags': 32},
                    'ONE_TIME_STEPS': {'tuple': ['secret-provision', 'compliance-commission']},
                    'NOT_KNOWN': 'NOT_KNOWN',
                    'ROOM_NEEDED': 100000000,
                    'LIKE_OURS': {'re': '\\.?(?:rec-([0-9]{4})|new-[0-9a-f]{8}|guard-doubt|writer-state|[0-9a-f]{64}).*',
                                  'flags': 50},
                    'NOT_READ_THERE': 'Look whether its disk is connected and whether this user may read it (Finder: Get Info, '
                                      'Sharing & Permissions; change nothing there), and give the same command again',
                    'LATCH_LOST': 'ONE_TIME_LATCH_LOST',
                    'RECORD_GONE': 'ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE',
                    'SILENT_COMMAND_LINE': 'RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER',
                    'NEEDS_THE_COMMAND_LINE': {'tuple': ['production-branch-repoint', 'closed-configuration']},
                    'ONE_SHOT_IS_STAGED': 'the one-shot may be staged on Compliance now: the button Deploy would start it, and '
                                          'it can run only once. Press no Deploy and no Redeploy while it is staged. If a line '
                                          'below asks for one: discard the staged changes first, look that nothing is staged '
                                          'any more, then do what the line says, look at Compliance and the Ledger again, '
                                          'stage LEDGER_SERVICE_URL and the start command again, make both files new and give '
                                          'this command again',
                    'NAMES_ARE_STAGED': 'the names that the writer set may be staged now: the button Deploy would bring them '
                                        'to life before this step is begun. Press no Deploy, and discard nothing: the writer '
                                        'runs only once. If a line below asks for a deployment: press Redeploy on the row of '
                                        'the newest deployment of that service. That leaves out what is only staged. Nobody '
                                        'has tried it yet: look afterwards that the staged changes are still there. If they '
                                        'are not, contact the coordinator',
                    'WHILE_STAGED': {'dict': [['compliance-commission',
                                               {'tuple': ['the one-shot may be staged on Compliance now: the button Deploy '
                                                          'would start it, and it can run only once. Press no Deploy and no '
                                                          'Redeploy while it is staged. If a line below asks for one: discard '
                                                          'the staged changes first, look that nothing is staged any more, '
                                                          'then do what the line says, look at Compliance and the Ledger '
                                                          'again, stage LEDGER_SERVICE_URL and the start command again, make '
                                                          'both files new and give this command again',
                                                          'only after you discarded the staged changes, as the first line '
                                                          'says: ']}],
                                              ['secret-commit',
                                               {'tuple': ['the names that the writer set may be staged now: the button Deploy '
                                                          'would bring them to life before this step is begun. Press no '
                                                          'Deploy, and discard nothing: the writer runs only once. If a line '
                                                          'below asks for a deployment: press Redeploy on the row of the '
                                                          'newest deployment of that service. That leaves out what is only '
                                                          'staged. Nobody has tried it yet: look afterwards that the staged '
                                                          'changes are still there. If they are not, contact the coordinator',
                                                          'by Redeploy on its row, as the first line says: ']}]]},
                    'CLOCK_RULES': {'dict': [['sitting',
                                              {'dict': [['baseline for the repoint',
                                                         {'tuple': ['baseline', 'decisions', 'production-branch-repoint']}],
                                                        ['six hours', {'tuple': ['closed-configuration']}],
                                                        ['first due', {'tuple': ['control-activation', 'schedule-activation']}],
                                                        ['reserve',
                                                         {'tuple': ['secret-provision', 'compliance-commission']}]]}],
                                             ['admission',
                                              {'dict': [['baseline for the repoint', {'tuple': []}],
                                                        ['six hours', {'tuple': ['admission']}], ['first due', {'tuple': []}],
                                                        ['reserve', {'tuple': []}]]}]]},
                    'STEP_MINUTES': {'dict': [['secret-provision', 10], ['secret-commit', 5], ['compliance-commission', 10],
                                              ['ledger-switch', 3], ['routing', 5], ['owner-limits', 2],
                                              ['owner-activation:ledger', 3], ['owner-activation:legal', 3],
                                              ['owner-activation:compliance', 3], ['owner-activation:finance', 3],
                                              ['owner-activation:seo', 3], ['control-activation', 10],
                                              ['crash-notification', 10], ['schedule-activation', 18]]},
                    'TOO_LITTLE_TIME': 'TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD',
                    'TOO_LATE': {'tuple': ['BASELINE_STALE', 'ADMISSION_BASELINE_STALE', 'ADMISSION_CAPACITY_STALE',
                                           'FIRST_DUE_IN_PAST', 'FIRST_DUE_TOO_SOON', 'TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD']},
                    'LATE_HOW': 'activate, commit and deploy nothing more, and contact the coordinator',
                    '_CORE': {'tuple': ['ledger', 'legal', 'compliance', 'finance', 'seo', 'coordinator', 'observer',
                                        'backup-trigger']},
                    'MUST_RUN_FIRST': {'dict': [['baseline', {'tuple': [{'tuple': []}, '']}],
                                                ['decisions', {'tuple': [{'tuple': []}, '']}],
                                                ['production-branch-repoint',
                                                 {'tuple': [{'tuple': ['detection', 'ledger', 'orchestrator',
                                                                       'stripe-gateway']},
                                                            'checked from the file of this begin']}],
                                                ['merge', {'tuple': [{'tuple': []}, '']}],
                                                ['new-resources', {'tuple': [{'tuple': []}, '']}],
                                                ['closed-configuration', {'tuple': [{'tuple': []}, '']}],
                                                ['secret-provision', {'tuple': [{'tuple': []}, '']}],
                                                ['secret-commit', {'tuple': [{'tuple': []}, '']}],
                                                ['compliance-commission',
                                                 {'tuple': [{'tuple': ['ledger']},
                                                            'checked in the export of this begin. A service that runs is not '
                                                            'yet healthy: look at the health of the ledger right before you '
                                                            'commit the one-shot. It can be started only once: with the ledger '
                                                            'down it is spent for nothing']}],
                                                ['ledger-switch', {'tuple': [{'tuple': []}, '']}],
                                                ['routing',
                                                 {'tuple': [{'tuple': []},
                                                            'deploy the ledger first and look at its health, then the other '
                                                            'three']}],
                                                ['owner-limits', {'tuple': [{'tuple': []}, '']}],
                                                ['owner-activation:ledger',
                                                 {'tuple': [{'tuple': []},
                                                            'their supervisors run and they are shut; the coordinator is still '
                                                            'off: both are right. A supervisor that did not start may be '
                                                            'deployed again in this step']}],
                                                ['owner-activation:legal',
                                                 {'tuple': [{'tuple': ['ledger']},
                                                            'their supervisors run and they are shut; the coordinator is still '
                                                            'off: both are right. A supervisor that did not start may be '
                                                            'deployed again in this step']}],
                                                ['owner-activation:compliance',
                                                 {'tuple': [{'tuple': ['ledger', 'legal']},
                                                            'their supervisors run and they are shut; the coordinator is still '
                                                            'off: both are right. A supervisor that did not start may be '
                                                            'deployed again in this step']}],
                                                ['owner-activation:finance',
                                                 {'tuple': [{'tuple': ['ledger', 'legal', 'compliance']},
                                                            'their supervisors run and they are shut; the coordinator is still '
                                                            'off: both are right. A supervisor that did not start may be '
                                                            'deployed again in this step']}],
                                                ['owner-activation:seo',
                                                 {'tuple': [{'tuple': ['ledger', 'legal', 'compliance', 'finance']},
                                                            'their supervisors run and they are shut; the coordinator is still '
                                                            'off: both are right. A supervisor that did not start may be '
                                                            'deployed again in this step']}],
                                                ['control-activation',
                                                 {'tuple': [{'tuple': ['ledger', 'legal', 'compliance', 'finance', 'seo']},
                                                            'shut, and not fenced by their logs. The coordinator first, then '
                                                            'the observer. A first start that opened nothing may be repeated '
                                                            'in this step; an owner whose log says fenced true is deployed '
                                                            'again before that']}],
                                                ['crash-notification',
                                                 {'tuple': [{'tuple': ['observer']},
                                                            'its alerts; a try that fails is repeated in this step']}],
                                                ['schedule-activation',
                                                 {'tuple': [{'tuple': ['coordinator', 'observer']},
                                                            'and all five are open: if the coordinator does not answer, the '
                                                            'trigger asks for up to ten minutes before it ends']}],
                                                ['backup-proof',
                                                 {'tuple': [{'tuple': ['ledger', 'legal', 'compliance', 'finance', 'seo',
                                                                       'coordinator', 'observer', 'backup-trigger']},
                                                            'a run of the schedule that is missed costs a day. At the due all '
                                                            'five must be open: the trigger asks for ten minutes, then the day '
                                                            'is missed and a mail says so. During the copy all five are shut, '
                                                            'and open again by themselves. If they stay shut, or the mail says '
                                                            'that the backup failed: one command opens all five again: in the '
                                                            'container of the coordinator /opt/venv/bin/python -I -B '
                                                            '/opt/zbm-maintenance/admin_launcher.py repair reopen. Exit 0: all '
                                                            'five are open. Otherwise the line before says why: '
                                                            'OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
                                                            'service once more (each of them, if several are named), then the '
                                                            'same command; so also for every other word that ends with '
                                                            'DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                            'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                            'comes_first with a command: a backup had broken off; contact the '
                                                            'coordinator of this project before you give that one. Any other '
                                                            'word: change nothing, contact the coordinator of this project. '
                                                            'Before you deploy an owner or the coordinator once the five were '
                                                            'opened, look at the last line in the log of the coordinator. '
                                                            'BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or '
                                                            'OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                                                            'deployment would break it. Wait until the last line is none of '
                                                            'these. docs/runbooks/cold-backup.md has the whole way. Folders '
                                                            'named leftovers and given-up in a control folder: delete nothing. '
                                                            'After the good backup you keep the line selection of the mail '
                                                            'BACKUP DONE outside Railway, beside the password: without it '
                                                            'nobody finds the backup in B2 when all volumes are lost (how: '
                                                            'the checklist)']}],
                                                ['schedule-removal', {'tuple': [{'tuple': []}, '']}],
                                                ['portal', {'tuple': [{'tuple': ['legal', 'coordinator']}, '']}],
                                                ['capacity',
                                                 {'tuple': [{'tuple': ['backup-trigger', 'client-portal', 'compliance',
                                                                       'coordinator', 'detection', 'finance', 'ledger', 'legal',
                                                                       'observer', 'orchestrator', 'seo', 'stripe-gateway']},
                                                            'checked in the export of the close. Once the coordinator has '
                                                            'opened the five owners, every new deployment of one of them shuts '
                                                            'all five for a moment; then the coordinator opens them by itself, '
                                                            'at most three times an hour. So one after another, and after each '
                                                            'wait until the log of the coordinator says OPENED. A stop can '
                                                            'take 40 seconds. If it says STAYS_SHUT_: one command opens all '
                                                            'five again: in the container of the coordinator '
                                                            '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py '
                                                            'repair reopen. Exit 0: all five are open. Otherwise the line '
                                                            'before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a '
                                                            'member: deploy that service once more (each of them, if several '
                                                            'are named), then the same command; so also for every other word '
                                                            'that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with '
                                                            'TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. '
                                                            'comes_first with a command: a backup had broken off; contact the '
                                                            'coordinator of this project before you give that one. Any other '
                                                            'word: change nothing, contact the coordinator of this project. '
                                                            'Before you deploy an owner or the coordinator once the five were '
                                                            'opened, look at the last line in the log of the coordinator. '
                                                            'BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or '
                                                            'OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a '
                                                            'deployment would break it. Wait until the last line is none of '
                                                            'these']}],
                                                ['admission', {'tuple': [{'tuple': []}, '']}]]},
                    'STARTS_ONLY_ONCE': 'this step can be begun only once for this project, in this run or any other. Once it '
                                        'is begun, nothing gives a second start: not a new run, not `stop`, not a FAIL. If it '
                                        'goes wrong after that, only the coordinator can plan what comes next. If you are not '
                                        'ready to finish it now, do not type the phrase',
                    'CAPACITY_MEASURED': {'tuple': ['measured_at', 'stores']},
                    'CAPACITY_CLOSE': {'dict': [['sitting',
                                                 {'tuple': ['measured_at', 'stores', 'end_state_export',
                                                            'portal_health_read_from']}],
                                                ['admission', {'tuple': ['measured_at', 'stores']}]]},
                    'BACK_FROM': {'tuple': ['routing', 'owner-limits', 'owner-activation:ledger', 'owner-activation:legal',
                                            'owner-activation:compliance', 'owner-activation:finance',
                                            'owner-activation:seo']},
                    'TWO_FILES': '--evidence, as this step says it, and --production-export: a full export of production, made '
                                 'with the same command as at every other step, after your last deployment of this step has '
                                 'come to its end (SUCCESS, or the word that is right here). The runner reads from it whether '
                                 'every service this step changes was deployed and how it stands',
                    'ALL_NEW': 'each of these must show, in converged_export, a deployment made after your commit, also one '
                               'that you do not list in staged_services. Railway may deploy nothing for a service whose values '
                               'did not change. Then open its newest deployment (Deployments, View logs, Details, '
                               'Configuration, Deploy, Start command): a Redeploy repeats the start command that this page '
                               'shows, and nobody knows whether it brings a new image or new limits. coordinator, observer and '
                               'backup-trigger: never Redeploy a deployment that does not show their start command of the '
                               'table. If it is missing there, or if there is no deployment at all: contact the coordinator, '
                               'he says which staged change you press Deploy for. Any other service: Redeploy on the row of '
                               'its newest deployment, no second commit, if that one has the image of the table; otherwise '
                               'contact the coordinator too. Compliance stops at config.load by design: its new deployment may '
                               'be CRASHED',
                    'BINDING_LIMIT': 2000000,
                    'CUSTODY_STEP': 'production-branch-repoint',
                    'REHEARSAL_PAUSE': {'seconds': 62.0},
                    'REPOINT_TIME_RESERVE': {'seconds': 9000.0},
                    'BASELINE_TOO_OLD': 'NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD',
                    'ADMISSION_BASELINE_STALE': 'ADMISSION_BASELINE_STALE:RERUN_AS_A_NEW_ADMISSION_RUN',
                    'ADMISSION_CAPACITY_STALE': 'ADMISSION_CAPACITY_STALE:RERUN_AS_A_NEW_ADMISSION_RUN',
                    'FULL_COMPARISON_STEPS': {'tuple': ['baseline', 'new-resources']},
                    'WHICH_CLOCK': 'IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT',
                    'WRITER_GRACE_SECONDS': 5,
                    'WRITER_STOP_POLL_SECONDS': 0.1,
                    'STOP_DURING_WRITER': 'STOP_DURING_WRITER',
                    'STOP_LOOK_PATIENCE_SECONDS': 2.0,
                    'WRITER_ANSWER_SECONDS': 5.0,
                    'READY_LINE': {'re': 'READY (0|[1-9][0-9]{0,3})\\n', 'flags': 0},
                    'WRITER_GONE_SECONDS': 2.0,
                    'WRITER_SETTLE_SECONDS': 0.3,
                    'EXIT': {'dict': [['PASS', 0], ['UNKNOWN', 0], ['FAIL', 2]]},
                    'STOP_EXIT': {'dict': [['STOPPED', 0], ['STOPPING', 3]]}},
 'freeze_plan': {'EXISTING': {'tuple': ['detection', 'finance', 'ledger', 'legal', 'orchestrator', 'seo', 'stripe-gateway']},
                 'OWNERS': {'tuple': ['finance', 'ledger', 'legal', 'seo']},
                 'NEW': {'tuple': ['backup-trigger', 'client-portal', 'compliance', 'coordinator', 'observer']},
                 'NEW_VOLUMES': {'tuple': ['compliance', 'coordinator', 'observer']},
                 'KINDS': {'tuple': ['sitting', 'admission']},
                 'ALL_SERVICES': {'tuple': ['backup-trigger', 'client-portal', 'compliance', 'coordinator', 'detection',
                                            'finance', 'ledger', 'legal', 'observer', 'orchestrator', 'seo',
                                            'stripe-gateway']},
                 'ALL_VOLUMES': {'tuple': ['compliance', 'coordinator', 'finance', 'ledger', 'legal', 'observer', 'seo']},
                 'KIND_SERVICES': {'dict': [['sitting',
                                             {'tuple': ['backup-trigger', 'client-portal', 'compliance', 'coordinator',
                                                        'detection', 'finance', 'ledger', 'legal', 'observer', 'orchestrator',
                                                        'seo', 'stripe-gateway']}],
                                            ['admission',
                                             {'tuple': ['backup-trigger', 'client-portal', 'compliance', 'coordinator',
                                                        'detection', 'finance', 'ledger', 'legal', 'observer', 'orchestrator',
                                                        'seo', 'stripe-gateway']}]]},
                 'KIND_VOLUMES': {'dict': [['sitting',
                                            {'tuple': ['compliance', 'coordinator', 'finance', 'ledger', 'legal', 'observer',
                                                       'seo']}],
                                           ['admission',
                                            {'tuple': ['compliance', 'coordinator', 'finance', 'ledger', 'legal', 'observer',
                                                       'seo']}]]},
                 'INPUTS': {'tuple': ['apply_plan.mjs', 'approved_decisions.json', 'binding_README.md', 'binding_proposal.py',
                                      'binding_sdk.mjs', 'capacity_profile.json', 'capacity_report.py', 'compliance_README.md',
                                      'compliance_commission.py', 'converged_values_readback.py', 'credential_plan.py',
                                      'freeze_plan.py', 'open_decisions.json', 'phase_templates.py', 'project_assembly.mjs',
                                      'project_assembly_README.md', 'provision_operator.py', 'provision_operator_README.md',
                                      'provisioning_inventory.md', 'provisioning_session.py', 'release_images.json',
                                      'report_README.md', 'report_cli.py', 'report_delivery.py', 'report_transport.py',
                                      'rollout_manifest.json', 'sitting_runner.py', 'topology_README.md', 'topology_plan.json',
                                      'topology_validator.py', 'writer_binding.py']},
                 'UUID': {'re': '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', 'flags': 32},
                 'COMMIT': {'re': '[0-9a-f]{40}', 'flags': 32},
                 'VARIABLE_NAME': {'re': '[A-Z][A-Z0-9_]{0,127}', 'flags': 32},
                 'STEP_NAMES': {'tuple': ['baseline', 'decisions', 'production-branch-repoint', 'merge', 'new-resources',
                                          'closed-configuration', 'secret-provision', 'secret-commit', 'compliance-commission',
                                          'ledger-switch', 'routing', 'owner-limits', 'owner-activation:ledger',
                                          'owner-activation:legal', 'owner-activation:compliance', 'owner-activation:finance',
                                          'owner-activation:seo', 'control-activation', 'crash-notification',
                                          'schedule-activation', 'backup-proof', 'schedule-removal', 'portal', 'capacity',
                                          'admission']},
                 'BLOCK_NAMES': {'set': ['admission', 'backup-proof', 'baseline', 'capacity', 'closed-configuration',
                                         'compliance-commission', 'control-activation', 'crash-notification', 'decisions',
                                         'ledger-switch', 'merge', 'new-resources', 'owner-activation',
                                         'owner-activation:compliance', 'owner-activation:finance', 'owner-activation:ledger',
                                         'owner-activation:legal', 'owner-activation:seo', 'owner-limits', 'portal',
                                         'production-branch-repoint', 'routing', 'schedule-activation', 'schedule-removal',
                                         'secret-commit', 'secret-provision']},
                 'BASELINE_LIMIT': 4000000,
                 'NAMES_PER_SERVICE_LIMIT': 2048,
                 'LIMITATIONS_LIMIT': 16,
                 'BAD_CHARS': {'re': '[\x00-\x08\x0b'
                                     '\x0c'
                                     '\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028'
                                     '-\u202e\u2060-\u2069\ufeff\ud800-\udfff\U000e0000-\U000e007f]',
                               'flags': 32},
                 'JSON_DEPTH_LIMIT': 64,
                 'SECRETISH': {'re': '[0-9a-fA-F]{32,}|(sk|rk|pk|whsec|re)_[A-Za-z0-9_]{8,}|-----BEGIN|\\$\\{\\{|gh[oprsu]_[A-Za-z0-9]{16}|github_pat_[A-Za-z0-9_]{16}|(?<![A-Za-z0-9])A[KS]IA[0-9A-Z]{16}',
                               'flags': 32},
                 'SECRET_TEXT': {'re': '(?:bearer|basic)[\\s:=]{1,8}["\']?(?=\\S{8})(?:\\S{0,200}[0-9_~+/=]|\\S{0,200}\\.[a-z0-9]|[a-z]{20}|(?-i:\\S{0,200}[a-z][A-Z]))|eyj[a-z0-9_-]{8}|(?<![a-z0-9-])--[a-z0-9-]{0,40}(?:password|passwd|passphrase|passcode|token|secret|credentials?|api-?key|access-?key|private-?key)(?:=|\\s{1,8}=?\\s{0,8})["\']?[^\\s"\'=-]|(?:^|\\s)-p(?:=|\\s{1,8})["\']?(?![/.]|[0-9]{1,5}(?::[0-9]{1,5})?(?:\\s|$))[^\\s"\'-]|(?:^|\\s)-p["\']?(?![/.=]|[0-9]{1,5}(?::[0-9]{1,5})?(?:\\s|$))(?-i:[^\\s]{0,200}[0-9A-Z])|(?:^|\\s)(?:-u|--user)(?:=|\\s{1,8})?["\']?(?![0-9]{1,10}:[0-9]{1,10}(?:\\s|$))[^\\s:"\'/]{1,200}:[^\\s"\'/]',
                                 'flags': 34},
                 'URL_AUTHORITY': {'re': '[^/\\s?#]*', 'flags': 32},
                 'URL_SCHEME_CHARS': {'set': ['+', '-', '.', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9', 'A', 'B', 'C',
                                              'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N', 'O', 'P', 'Q', 'R', 'S',
                                              'T', 'U', 'V', 'W', 'X', 'Y', 'Z', 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i',
                                              'j', 'k', 'l', 'm', 'n', 'o', 'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y',
                                              'z']},
                 'IMAGE_DIGEST': {'re': '(.*@)sha256:[0-9a-f]{64}', 'flags': 48},
                 'TOP_KEYS': {'tuple': [{'set': ['captured_at', 'environment', 'services']},
                                        {'set': ['authority', 'limitations', 'schema']}]},
                 'ENV_KEYS': {'tuple': [{'set': ['buckets', 'environment', 'project', 'region', 'services',
                                                 'sharedVariableNames', 'volumes']},
                                        {'set': ['staged']}]},
                 'PROJECT_KEYS': {'tuple': [{'set': ['id', 'name', 'workspaceName']}, {'set': []}]},
                 'ENVIRONMENT_KEYS': {'tuple': [{'set': ['id', 'isEphemeral', 'name']}, {'set': []}]},
                 'VOLUME_KEYS': {'tuple': [{'set': ['id', 'mountedOn', 'name', 'region', 'sizeMB', 'stagedChangeCount',
                                                    'state']},
                                           {'set': []}]},
                 'MOUNTED_KEYS': {'tuple': [{'set': ['mountPath', 'serviceId', 'serviceName']}, {'set': []}]},
                 'SERVICE_KEYS': {'tuple': [{'set': ['config', 'domains', 'latestDeployment', 'service', 'stagedChanges',
                                                     'tcpProxies', 'variableNames', 'volumes']},
                                            {'set': ['environment', 'staged', 'tracing']}]},
                 'SERVICE_ID_KEYS': {'tuple': [{'set': ['id', 'name', 'state']}, {'set': []}]},
                 'CONFIG_KEYS': {'tuple': [{'set': ['build', 'deploy', 'source', 'volumeMounts']}, {'set': []}]},
                 'NULLABLE_FIELDS': {'tuple': ['service.state', 'volume.name', 'volume.state', 'environment.region',
                                               'environment.buckets', 'environment.sharedVariableNames',
                                               'environment.workspaceName', 'environment.isEphemeral']},
                 'SOURCE_KEYS': {'tuple': [{'set': []}, {'set': ['branch', 'image', 'repo']}]},
                 'OPEN_OBJECTS': {'tuple': ['environment', 'tracing']},
                 'LATEST_DEPLOYMENT_KEYS': {'tuple': [{'set': ['at', 'id', 'status']}, {'set': ['log_ends_at']}]},
                 'DEPLOYMENT_STATUS': {'re': '[A-Z][A-Z_]{1,31}', 'flags': 32},
                 'DEPLOYMENT_STATUSES': {'dict': [['SUCCESS', 'running'], ['SLEEPING', 'asleep'], ['BUILDING', 'passing'],
                                                  ['DEPLOYING', 'passing'], ['INITIALIZING', 'passing'], ['QUEUED', 'passing'],
                                                  ['WAITING', 'passing'], ['REMOVING', 'passing'], ['FAILED', 'down'],
                                                  ['CRASHED', 'down'], ['REMOVED', 'down'], ['SKIPPED', 'down'],
                                                  ['NEEDS_APPROVAL', 'down']]},
                 'DEPLOY_FIELDS': {'tuple': ['startCommand', 'preDeployCommand', 'preDeployTimeoutSeconds', 'healthcheckPath',
                                             'healthcheckTimeout', 'sleepApplication', 'restartPolicyType',
                                             'restartPolicyMaxRetries', 'cronSchedule', 'requiredMountPath', 'overlapSeconds',
                                             'drainingSeconds', 'ipv6EgressEnabled', 'multiRegionConfig', 'limitOverride',
                                             'useLegacyStacker', 'runtime']},
                 'DEPLOY_EXCLUDED': {'tuple': ['registryCredentials']},
                 'DEPLOY_OBSERVED': {'tuple': ['useLegacyStacker', 'runtime']},
                 'PLATFORM_DEPLOY_KEYS': {'set': ['ipv6EgressEnabled', 'multiRegionConfig', 'runtime', 'useLegacyStacker']},
                 'PLATFORM_DEFAULTS': {'dict': [['useLegacyStacker', False], ['ipv6EgressEnabled', False], ['runtime', 'V2'],
                                                ['multiRegionConfig',
                                                 {'dict': [['us-west2', {'dict': [['numReplicas', 1]]}]]}]]},
                 'DEFAULT_BUILD': {'dict': [['builder', 'RAILPACK'], ['buildEnvironment', 'V3']]},
                 'BUILD_FIELDS': {'tuple': ['builder', 'buildEnvironment', 'dockerfilePath', 'watchPatterns', 'buildCommand',
                                            'nixpacksConfigPath', 'nixpacksVersion', 'railpackVersion']},
                 'BUILDERS': {'tuple': ['NIXPACKS', 'DOCKERFILE', 'RAILPACK', 'HEROKU', 'PAKETO']},
                 'BUILD_KEYS': {'tuple': [{'set': []},
                                          {'set': ['buildCommand', 'buildEnvironment', 'builder', 'dockerfilePath',
                                                   'nixpacksConfigPath', 'nixpacksVersion', 'railpackVersion',
                                                   'watchPatterns']}]},
                 'RUNTIME': {'re': '[A-Z][A-Z0-9_]{0,15}', 'flags': 32},
                 'DEPLOY_KEYS': {'tuple': [{'set': []},
                                           {'set': ['cronSchedule', 'drainingSeconds', 'healthcheckPath', 'healthcheckTimeout',
                                                    'ipv6EgressEnabled', 'limitOverride', 'multiRegionConfig', 'overlapSeconds',
                                                    'preDeployCommand', 'preDeployTimeoutSeconds', 'requiredMountPath',
                                                    'restartPolicyMaxRetries', 'restartPolicyType', 'runtime',
                                                    'sleepApplication', 'startCommand', 'useLegacyStacker']}]},
                 'EMPTY_KEYS': {'tuple': [{'set': []}, {'set': []}]},
                 'DECISION_ID': {'re': 'D[0-9]{2}-[a-z0-9]+(?:-[a-z0-9]+)*', 'flags': 32},
                 'DECISION_ID_MAX': 80,
                 'DECISION_ID_GRAMMAR_MAX': 40,
                 'DECISION_ID_WORDS_MAX': 5,
                 'DECISION_STATUSES': {'tuple': ['RESOLVED', 'DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED', 'RECOMMENDED',
                                                 'OPEN']},
                 'LISTED_BLOCKERS': {'tuple': ['DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED']},
                 'DECISIONS_TOP_KEYS': {'tuple': [{'set': ['decisions']}, {'set': ['rule', 'schema', 'status']}]},
                 'DECISION_ROW_KEYS': {'tuple': [{'set': ['blocks', 'id', 'status']},
                                                 {'set': ['admission_changes', 'decided_by', 'question', 'resolution']}]},
                 'ADMISSION_CHANGE_KEYS': {'set': ['field', 'service', 'value']},
                 'ADMISSION_CHANGE_FIELD': {'re': '[A-Za-z][A-Za-z-]{0,40}(:[A-Za-z_][A-Za-z0-9_]{0,127}(:removed)?)?',
                                            'flags': 32},
                 'ADMISSION_CHANGES_MAX': 32,
                 'DECISION_TEXT_MAX': 4000,
                 'DECISIONS_LIMIT': 1000000,
                 'DECISIONS_MAX_ROWS': 200,
                 'DECISION_TEXT_FIELDS': {'tuple': ['question', 'resolution', 'decided_by']},
                 'PRINTABLE_ASCII': {'re': '[ -~]*', 'flags': 32},
                 'DECISION_TEXT_WIDTH': 100,
                 'DECISION_TEXT_PREFIX': '  | ',
                 'DECISION_WORD_MAX': 96,
                 'DECISION_TEXT_FORBIDDEN': {'re': 'fp:|===|(?:^| )decision |question:|resolution:|decided_by:', 'flags': 34},
                 'ADMIN_ROLES': {'tuple': ['coordinator', 'observer', 'backup-trigger']},
                 'ADMISSION_NEVER': {'dict': [['volume', {'tuple': ['id', 'serviceId', 'mountPath', 'sizeMB', 'region']}],
                                              ['environment', {'tuple': ['isEphemeral']}], ['service', {'tuple': ['mounts']}],
                                              ['admin service', {'tuple': ['deploy:startCommand']}]]},
                 'CANONICAL_INSTANT': {'re': '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])',
                                       'flags': 32},
                 'HOSTNAME': {'re': '(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+',
                              'flags': 32},
                 'DOMAIN_PORT': {'re': '([^:]+)(?::([1-9][0-9]{0,4}))?', 'flags': 32},
                 'CRON_FIELDS': {'tuple': [{'tuple': [0, 59]}, {'tuple': [0, 23]}, {'tuple': [1, 31]}, {'tuple': [1, 12]},
                                           {'tuple': [0, 7]}]},
                 'CRON_PART': {'re': '(\\*|([0-9]{1,2})(?:-([0-9]{1,2}))?)(?:/([0-9]{1,2}))?', 'flags': 32},
                 'EARLIEST_INSTANT': {'instant': '2020-01-01T00:00:00+00:00'},
                 'SERVICE_NAME': {'re': '[a-z][a-z0-9-]{0,63}', 'flags': 32},
                 'LABEL': {'re': "[A-Za-z0-9][A-Za-z0-9 ._'-]{0,63}", 'flags': 32},
                 'STATE': {'re': '[A-Za-z_]{1,32}', 'flags': 32},
                 'REPO_NAME': {'re': '[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}', 'flags': 32},
                 'BRANCH': {'re': '[A-Za-z0-9][A-Za-z0-9._/-]{0,127}', 'flags': 32},
                 'IMAGE': {'re': '[a-z0-9][a-z0-9._/:@-]{0,254}', 'flags': 32},
                 'LIMITATION': {'re': '[A-Za-z0-9][A-Za-z0-9 ,.;:()_/-]{0,299}', 'flags': 32},
                 'LIMITATION_TEXT': {'re': '[A-Za-z0-9][A-Za-z0-9 ,.()_/-]{0,299}', 'flags': 32},
                 'START_COMMAND': {'re': '[A-Za-z0-9][A-Za-z0-9 ,.;:()_/-]{0,299}', 'flags': 32},
                 'WATCH_PATTERN': {'re': '[A-Za-z0-9/*!.][A-Za-z0-9 ,.;()_/*!?-]{0,254}', 'flags': 32},
                 'RESTART_POLICIES': {'tuple': ['ON_FAILURE', 'ALWAYS', 'NEVER']},
                 'REGIONS': {'re': '[a-z]{2,10}-[a-z]{2,12}[0-9]{0,2}', 'flags': 32},
                 'DEPLOY_PATH': {'re': '/[A-Za-z0-9._/-]{0,127}', 'flags': 32},
                 'BUILD_PATH': {'re': '[A-Za-z0-9._/-]{1,255}', 'flags': 32},
                 'BUILD_VERSION': {'re': '[0-9]+(\\.[0-9]+){0,2}', 'flags': 32},
                 'BUILD_CHECKS': {'dict': [['builder', {'lambda': 'lambda v: v in BUILDERS'}],
                                           ['buildEnvironment', {'lambda': "lambda v: v in ('V2', 'V3')"}],
                                           ['dockerfilePath',
                                            {'lambda': "lambda v: _str(v, BUILD_PATH) and all((seg not in ('.', '..') for seg "
                                                       "in v.split('/')))"}],
                                           ['nixpacksConfigPath',
                                            {'lambda': "lambda v: _str(v, BUILD_PATH) and all((seg not in ('.', '..') for seg "
                                                       "in v.split('/')))"}],
                                           ['watchPatterns',
                                            {'lambda': 'lambda v: type(v) is list and len(v) <= 64 and all((_str(x, '
                                                       'WATCH_PATTERN) for x in v)) and (len(set(v)) == len(v))'}],
                                           ['buildCommand', {'lambda': 'lambda v: _str(v, START_COMMAND)'}],
                                           ['nixpacksVersion', {'lambda': 'lambda v: _str(v, BUILD_VERSION)'}],
                                           ['railpackVersion', {'lambda': 'lambda v: _str(v, BUILD_VERSION)'}]]},
                 'DEPLOY_CHECKS': {'dict': [['startCommand',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is str and (_str(v, '
                                                                   'START_COMMAND) or v in starts)'},
                                                        'BASELINE_VALUE:startCommand']}],
                                            ['preDeployCommand',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _str(v, START_COMMAND) or '
                                                                   '(type(v) is list and len(v) == 1 and _str(v[0], '
                                                                   'START_COMMAND))'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['preDeployTimeoutSeconds',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is int and 1 <= v <= '
                                                                   '3600'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['healthcheckPath',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _deploy_path(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['healthcheckTimeout',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _number(v) and 0 < v <= 3600'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['sleepApplication',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is bool'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['restartPolicyType',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: v in RESTART_POLICIES'},
                                                        'BASELINE_VALUE:restartPolicyType']}],
                                            ['restartPolicyMaxRetries',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is int and 1 <= v <= '
                                                                   '1000'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['cronSchedule',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _cron(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['requiredMountPath',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is str and v in mounts'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['overlapSeconds',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _seconds(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['drainingSeconds',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _seconds(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['ipv6EgressEnabled',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is bool'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['multiRegionConfig',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _regions(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['limitOverride',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _limits(v)'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['useLegacyStacker',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: type(v) is bool'},
                                                        'BASELINE_VALUE:deploy']}],
                                            ['runtime',
                                             {'tuple': [{'lambda': 'lambda v, mounts, starts: _str(v, RUNTIME)'},
                                                        'BASELINE_VALUE:deploy']}]]},
                 'COMPLIANCE_PLACES': {'tuple': ['before the commissioning', 'before its owner activation',
                                                 'from its owner activation on']},
                 'COMPLIANCE_STATE': {'dict': [['CRASHED', {'tuple': ['ended', 'fine', 'fine']}],
                                               ['FAILED', {'tuple': ['log', 'fine', 'fine']}],
                                               ['REMOVED', {'tuple': ['log', 'fine', 'fine']}],
                                               ['SKIPPED', {'tuple': ['never', 'fine', 'fine']}],
                                               ['NEEDS_APPROVAL', {'tuple': ['never', 'fine', 'fine']}],
                                               ['SUCCESS', {'tuple': ['runs', 'runs', 'fine']}],
                                               ['SLEEPING', {'tuple': ['runs', 'runs', 'fine']}],
                                               ['BUILDING', {'tuple': ['wait', 'wait', 'wait']}],
                                               ['DEPLOYING', {'tuple': ['wait', 'wait', 'wait']}],
                                               ['INITIALIZING', {'tuple': ['wait', 'wait', 'wait']}],
                                               ['QUEUED', {'tuple': ['wait', 'wait', 'wait']}],
                                               ['WAITING', {'tuple': ['wait', 'wait', 'wait']}],
                                               ['REMOVING', {'tuple': ['wait', 'wait', 'wait']}]]},
                 'STAGED_PARTLY_HOW': 'stage nothing: only the writer has these values. First look whether the export lists '
                                      'every staged change. If the names under live_already are live on Railway, a part was '
                                      'committed already: commit the rest of the staged changes, make the export again when '
                                      'nothing is staged any more, and give the same command with it. If a name is neither '
                                      'staged nor live: change nothing and contact the coordinator',
                 'ADOPT_PHASE': {'dict': [['name', 'new-resources-adopt'], ['operations', {'list': []}],
                                          ['gate',
                                           'Path A (round 12/13): the 5 services and 3 volumes the first sitting created are '
                                           'ADOPTED: create nothing, delete nothing, stage nothing; the runner checks a fresh '
                                           'export against the plan (every id, attachment, mount, size, region; client-portal '
                                           'empty, D01)']]},
                 'DATA_PATH_NAME': {'re': '[A-Z][A-Z0-9_]*(_DATA_DIR|_LOG_PATH)', 'flags': 32},
                 'BYTE_ORDER_MARK': {'list': [{'dict': [['how',
                                                         'the file begins with an invisible mark that some editors write (a '
                                                         'byte order mark). Save it as plain UTF-8 text without it, change '
                                                         'nothing else, and give the same command again']]}]}},
 'credential_plan': {'NO_FULL_SYNC': {'tuple': ['ENOTSUP', 'EOPNOTSUPP', 'ENOTTY', 'EINVAL', 'ENOSYS']},
                     'PROGRAM_FILES': {'dict': [['approved_decisions.json',
                                                 'authority budget_policy memory_units new_volumes pid_policy '
                                                 'production_applied resources schedule schema usage_policy '
                                                 'usage_remaining_percent usage_reserve_percent workspace_monthly_budget_usd'],
                                                ['capacity_profile.json',
                                                 'approval capture_limits container_resources growth manual_warning_percent '
                                                 'measurement_required policy production_applied schema'],
                                                ['open_decisions.json', 'decisions rule schema status'],
                                                ['release_images.json', 'admin_roles client_portal images platform schema'],
                                                ['rollout_manifest.json',
                                                 'apply_strategy capacity_profile executable failure_policy image_manifest '
                                                 'image_source_commit new_roles owner_start_order owner_stop_order phases '
                                                 'production_access schema status unresolved'],
                                                ['topology_plan.json',
                                                 'additional_external_consumers capture_limits coordination evidence '
                                                 'executable external_inventory_complete external_inventory_evidence roles '
                                                 'routing schedule schema source_sha start_order stop_order '
                                                 'stripe_private_name']]},
                     'RAILWAY_CLI': '5.71.0',
                     'PASTED_NAMES': {'tuple': ['BACKUP_B2_KEY_ID', 'BACKUP_B2_APPLICATION_KEY', 'BACKUP_RESEND_API_KEY',
                                                'BACKUP_RESTIC_PASSWORD']},
                     'QUOTED': {'re': '"[^"]*"(?:\\[CUT:[0-9]+\\])?(?::[A-Z_]+)?', 'flags': 32},
                     'GENERATED': {'set': [{'tuple': ['client-portal', 'PORTAL_EVIDENCE_KEY']},
                                           {'tuple': ['client-portal', 'PORTAL_LEGAL_CALLER_TOKEN']},
                                           {'tuple': ['compliance', 'COMPLIANCE_ANDRE_APPROVAL_TOKEN']},
                                           {'tuple': ['compliance', 'COMPLIANCE_LEGAL_CALLER_TOKEN']},
                                           {'tuple': ['compliance', 'COMPLIANCE_ONBOARDING_CALLER_TOKEN']},
                                           {'tuple': ['compliance', 'COMPLIANCE_SERVICE_TOKEN']},
                                           {'tuple': ['compliance', 'LEDGER_SERVICE_TOKEN']},
                                           {'tuple': ['coordinator', 'BACKUP_COORD_TOKEN']},
                                           {'tuple': ['finance', 'FIN_COMPLIANCE_CALLER_TOKEN']},
                                           {'tuple': ['legal', 'LEGAL_COMPLIANCE_CALLER_TOKEN']},
                                           {'tuple': ['legal', 'LEGAL_LINK_TAG_KEY']},
                                           {'tuple': ['seo', 'SEO_COMPLIANCE_CALLER_TOKEN']}]},
                     'DIRECT': {'dict': [[{'tuple': ['legal', 'LEGAL_SERVICE_TOKEN']},
                                          {'tuple': [{'tuple': ['finance', 'FIN_LEGAL_TOKEN']},
                                                     {'tuple': ['compliance', 'COMPLIANCE_LEGAL_TOKEN']},
                                                     {'tuple': ['client-portal', 'PORTAL_LEGAL_SERVICE_TOKEN']}]}],
                                         [{'tuple': ['finance', 'FIN_SERVICE_TOKEN']},
                                          {'tuple': [{'tuple': ['seo', 'SEO_FINANCE_TOKEN']},
                                                     {'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_FINANCE_TOKEN']}]}],
                                         [{'tuple': ['compliance', 'COMPLIANCE_SERVICE_TOKEN']},
                                          {'tuple': [{'tuple': ['legal', 'LEGAL_COMPLIANCE_TOKEN']},
                                                     {'tuple': ['finance', 'FIN_COMPLIANCE_TOKEN']},
                                                     {'tuple': ['seo', 'SEO_COMPLIANCE_TOKEN']}]}],
                                         [{'tuple': ['legal', 'LEGAL_LINK_TAG_KEY']},
                                          {'tuple': [{'tuple': ['client-portal', 'PORTAL_LINK_TAG_KEY']}]}],
                                         [{'tuple': ['detection', 'ZBM_SERVICE_TOKEN']},
                                          {'tuple': [{'tuple': ['orchestrator', 'DETECTION_SERVICE_TOKEN']}]}],
                                         [{'tuple': ['coordinator', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': [{'tuple': ['ledger', 'BACKUP_RESTIC_PASSWORD']},
                                                     {'tuple': ['legal', 'BACKUP_RESTIC_PASSWORD']},
                                                     {'tuple': ['compliance', 'BACKUP_RESTIC_PASSWORD']},
                                                     {'tuple': ['finance', 'BACKUP_RESTIC_PASSWORD']},
                                                     {'tuple': ['seo', 'BACKUP_RESTIC_PASSWORD']}]}],
                                         [{'tuple': ['coordinator', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': [{'tuple': ['ledger', 'BACKUP_B2_KEY_ID']},
                                                     {'tuple': ['legal', 'BACKUP_B2_KEY_ID']},
                                                     {'tuple': ['compliance', 'BACKUP_B2_KEY_ID']},
                                                     {'tuple': ['finance', 'BACKUP_B2_KEY_ID']},
                                                     {'tuple': ['seo', 'BACKUP_B2_KEY_ID']}]}],
                                         [{'tuple': ['coordinator', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': [{'tuple': ['ledger', 'BACKUP_B2_APPLICATION_KEY']},
                                                     {'tuple': ['legal', 'BACKUP_B2_APPLICATION_KEY']},
                                                     {'tuple': ['compliance', 'BACKUP_B2_APPLICATION_KEY']},
                                                     {'tuple': ['finance', 'BACKUP_B2_APPLICATION_KEY']},
                                                     {'tuple': ['seo', 'BACKUP_B2_APPLICATION_KEY']}]}],
                                         [{'tuple': ['coordinator', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': [{'tuple': ['ledger', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['legal', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['compliance', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['finance', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['seo', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['observer', 'BACKUP_COORD_TOKEN']},
                                                     {'tuple': ['backup-trigger', 'BACKUP_COORD_TOKEN']}]}]]},
                     'CALLERS': {'dict': [[{'tuple': ['finance', 'FIN_CALLER_TOKENS']},
                                           {'dict': [['rail_gateway',
                                                      {'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_CALLER_TOKEN']}],
                                                     ['seo_02', {'tuple': ['seo', 'SEO_FINANCE_CALLER_TOKEN']}],
                                                     ['onboarding', {'tuple': ['finance', 'FIN_ONBOARDING_CALLER_TOKEN']}]]}],
                                          [{'tuple': ['compliance', 'COMPLIANCE_CALLER_TOKENS']},
                                           {'dict': [['onboarding',
                                                      {'tuple': ['compliance', 'COMPLIANCE_ONBOARDING_CALLER_TOKEN']}],
                                                     ['finance_31', {'tuple': ['finance', 'FIN_COMPLIANCE_CALLER_TOKEN']}],
                                                     ['legal_37', {'tuple': ['legal', 'LEGAL_COMPLIANCE_CALLER_TOKEN']}],
                                                     ['seo_02', {'tuple': ['seo', 'SEO_COMPLIANCE_CALLER_TOKEN']}]]}],
                                          [{'tuple': ['legal', 'LEGAL_CALLER_TOKENS']},
                                           {'dict': [['finance_31', {'tuple': ['finance', 'FIN_LEGAL_CALLER_TOKEN']}],
                                                     ['onboarding', {'tuple': ['legal', 'LEGAL_ONBOARDING_CALLER_TOKEN']}],
                                                     ['compliance_38',
                                                      {'tuple': ['compliance', 'COMPLIANCE_LEGAL_CALLER_TOKEN']}],
                                                     ['client_portal',
                                                      {'tuple': ['client-portal', 'PORTAL_LEGAL_CALLER_TOKEN']}]]}],
                                          [{'tuple': ['seo', 'SEO_CALLER_TOKENS']}, {'dict': []}]]},
                     'OWNERS': {'tuple': ['ledger', 'legal', 'compliance', 'finance', 'seo']},
                     'LEDGER': {'dict': [[{'tuple': ['finance', 'LEDGER_SERVICE_TOKEN']}, {'tuple': ['finance-py', 'finance']}],
                                         [{'tuple': ['legal', 'LEDGER_SERVICE_TOKEN']}, {'tuple': ['legal-py', 'legal']}],
                                         [{'tuple': ['seo', 'LEDGER_SERVICE_TOKEN']}, {'tuple': ['seo-py', 'seo']}],
                                         [{'tuple': ['orchestrator', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['orchestrator-go', 'revenue_recovery']}],
                                         [{'tuple': ['detection', 'DETECTION_LEDGER_TOKEN']},
                                          {'tuple': ['detection-py', 'rr_store']}],
                                         [{'tuple': ['compliance', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['compliance-py', 'compliance']}]]},
                     'LEDGER_MAP': {'tuple': ['ledger', 'LEDGER_CALLERS']},
                     'FORBIDDEN': {'set': [{'tuple': ['backup-trigger', 'BACKUP_B2_APPLICATION_KEY']},
                                           {'tuple': ['backup-trigger', 'BACKUP_B2_KEY_ID']},
                                           {'tuple': ['backup-trigger', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                           {'tuple': ['backup-trigger', 'BACKUP_RESEND_API_KEY']},
                                           {'tuple': ['backup-trigger', 'BACKUP_RESTIC_PASSWORD']},
                                           {'tuple': ['backup-trigger', 'FIN_RAIL_GATEWAY_CALLER_TOKEN']},
                                           {'tuple': ['backup-trigger', 'FIN_SERVICE_TOKEN']},
                                           {'tuple': ['coordinator', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                           {'tuple': ['coordinator', 'BACKUP_RESEND_API_KEY']},
                                           {'tuple': ['coordinator', 'FIN_RAIL_GATEWAY_CALLER_TOKEN']},
                                           {'tuple': ['coordinator', 'FIN_SERVICE_TOKEN']},
                                           {'tuple': ['observer', 'BACKUP_B2_APPLICATION_KEY']},
                                           {'tuple': ['observer', 'BACKUP_B2_KEY_ID']},
                                           {'tuple': ['observer', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                           {'tuple': ['observer', 'BACKUP_RESTIC_PASSWORD']}]},
                     'SINGLE': {'set': [{'tuple': ['observer', 'BACKUP_RESEND_API_KEY']}]},
                     'ROLES': {'set': [{'tuple': ['client-portal', 'PORTAL_EVIDENCE_KEY']},
                                       {'tuple': ['client-portal', 'PORTAL_LEGAL_CALLER_TOKEN']},
                                       {'tuple': ['compliance', 'COMPLIANCE_ANDRE_APPROVAL_TOKEN']},
                                       {'tuple': ['compliance', 'COMPLIANCE_LEGAL_CALLER_TOKEN']},
                                       {'tuple': ['compliance', 'COMPLIANCE_ONBOARDING_CALLER_TOKEN']},
                                       {'tuple': ['compliance', 'COMPLIANCE_SERVICE_TOKEN']},
                                       {'tuple': ['compliance', 'LEDGER_SERVICE_TOKEN']},
                                       {'tuple': ['coordinator', 'BACKUP_B2_APPLICATION_KEY']},
                                       {'tuple': ['coordinator', 'BACKUP_B2_KEY_ID']},
                                       {'tuple': ['coordinator', 'BACKUP_COORD_TOKEN']},
                                       {'tuple': ['coordinator', 'BACKUP_RESTIC_PASSWORD']},
                                       {'tuple': ['detection', 'DETECTION_LEDGER_TOKEN']},
                                       {'tuple': ['detection', 'ZBM_SERVICE_TOKEN']},
                                       {'tuple': ['finance', 'FIN_COMPLIANCE_CALLER_TOKEN']},
                                       {'tuple': ['finance', 'FIN_LEGAL_CALLER_TOKEN']},
                                       {'tuple': ['finance', 'FIN_ONBOARDING_CALLER_TOKEN']},
                                       {'tuple': ['finance', 'FIN_SERVICE_TOKEN']},
                                       {'tuple': ['finance', 'LEDGER_SERVICE_TOKEN']},
                                       {'tuple': ['legal', 'LEDGER_SERVICE_TOKEN']},
                                       {'tuple': ['legal', 'LEGAL_COMPLIANCE_CALLER_TOKEN']},
                                       {'tuple': ['legal', 'LEGAL_LINK_TAG_KEY']},
                                       {'tuple': ['legal', 'LEGAL_ONBOARDING_CALLER_TOKEN']},
                                       {'tuple': ['legal', 'LEGAL_SERVICE_TOKEN']},
                                       {'tuple': ['observer', 'BACKUP_RESEND_API_KEY']},
                                       {'tuple': ['orchestrator', 'LEDGER_SERVICE_TOKEN']},
                                       {'tuple': ['seo', 'LEDGER_SERVICE_TOKEN']},
                                       {'tuple': ['seo', 'SEO_COMPLIANCE_CALLER_TOKEN']},
                                       {'tuple': ['seo', 'SEO_FINANCE_CALLER_TOKEN']},
                                       {'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_CALLER_TOKEN']}]},
                     'REQUIRED': {'set': [{'tuple': ['backup-trigger', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['backup-trigger', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['backup-trigger', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['backup-trigger', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                          {'tuple': ['backup-trigger', 'BACKUP_RESEND_API_KEY']},
                                          {'tuple': ['backup-trigger', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['backup-trigger', 'FIN_RAIL_GATEWAY_CALLER_TOKEN']},
                                          {'tuple': ['backup-trigger', 'FIN_SERVICE_TOKEN']},
                                          {'tuple': ['client-portal', 'PORTAL_EVIDENCE_KEY']},
                                          {'tuple': ['client-portal', 'PORTAL_LEGAL_CALLER_TOKEN']},
                                          {'tuple': ['client-portal', 'PORTAL_LEGAL_SERVICE_TOKEN']},
                                          {'tuple': ['client-portal', 'PORTAL_LINK_TAG_KEY']},
                                          {'tuple': ['compliance', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['compliance', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['compliance', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['compliance', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['compliance', 'COMPLIANCE_ANDRE_APPROVAL_TOKEN']},
                                          {'tuple': ['compliance', 'COMPLIANCE_CALLER_TOKENS']},
                                          {'tuple': ['compliance', 'COMPLIANCE_LEGAL_CALLER_TOKEN']},
                                          {'tuple': ['compliance', 'COMPLIANCE_LEGAL_TOKEN']},
                                          {'tuple': ['compliance', 'COMPLIANCE_ONBOARDING_CALLER_TOKEN']},
                                          {'tuple': ['compliance', 'COMPLIANCE_SERVICE_TOKEN']},
                                          {'tuple': ['compliance', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['coordinator', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['coordinator', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['coordinator', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['coordinator', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                          {'tuple': ['coordinator', 'BACKUP_RESEND_API_KEY']},
                                          {'tuple': ['coordinator', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['coordinator', 'FIN_RAIL_GATEWAY_CALLER_TOKEN']},
                                          {'tuple': ['coordinator', 'FIN_SERVICE_TOKEN']},
                                          {'tuple': ['detection', 'DETECTION_LEDGER_TOKEN']},
                                          {'tuple': ['detection', 'ZBM_SERVICE_TOKEN']},
                                          {'tuple': ['finance', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['finance', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['finance', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['finance', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['finance', 'FIN_CALLER_TOKENS']},
                                          {'tuple': ['finance', 'FIN_COMPLIANCE_CALLER_TOKEN']},
                                          {'tuple': ['finance', 'FIN_COMPLIANCE_TOKEN']},
                                          {'tuple': ['finance', 'FIN_LEGAL_CALLER_TOKEN']},
                                          {'tuple': ['finance', 'FIN_LEGAL_TOKEN']},
                                          {'tuple': ['finance', 'FIN_ONBOARDING_CALLER_TOKEN']},
                                          {'tuple': ['finance', 'FIN_SERVICE_TOKEN']},
                                          {'tuple': ['finance', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['ledger', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['ledger', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['ledger', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['ledger', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['ledger', 'LEDGER_CALLERS']},
                                          {'tuple': ['legal', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['legal', 'BACKUP_B2_KEY_ID']}, {'tuple': ['legal', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['legal', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['legal', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['legal', 'LEGAL_CALLER_TOKENS']},
                                          {'tuple': ['legal', 'LEGAL_COMPLIANCE_CALLER_TOKEN']},
                                          {'tuple': ['legal', 'LEGAL_COMPLIANCE_TOKEN']},
                                          {'tuple': ['legal', 'LEGAL_LINK_TAG_KEY']},
                                          {'tuple': ['legal', 'LEGAL_ONBOARDING_CALLER_TOKEN']},
                                          {'tuple': ['legal', 'LEGAL_SERVICE_TOKEN']},
                                          {'tuple': ['observer', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['observer', 'BACKUP_B2_KEY_ID']},
                                          {'tuple': ['observer', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['observer', 'BACKUP_RECOVERY_STRIPE_KEY']},
                                          {'tuple': ['observer', 'BACKUP_RESEND_API_KEY']},
                                          {'tuple': ['observer', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['orchestrator', 'DETECTION_SERVICE_TOKEN']},
                                          {'tuple': ['orchestrator', 'LEDGER_SERVICE_TOKEN']},
                                          {'tuple': ['seo', 'BACKUP_B2_APPLICATION_KEY']},
                                          {'tuple': ['seo', 'BACKUP_B2_KEY_ID']}, {'tuple': ['seo', 'BACKUP_COORD_TOKEN']},
                                          {'tuple': ['seo', 'BACKUP_RESTIC_PASSWORD']},
                                          {'tuple': ['seo', 'LEDGER_SERVICE_TOKEN']}, {'tuple': ['seo', 'SEO_CALLER_TOKENS']},
                                          {'tuple': ['seo', 'SEO_COMPLIANCE_CALLER_TOKEN']},
                                          {'tuple': ['seo', 'SEO_COMPLIANCE_TOKEN']},
                                          {'tuple': ['seo', 'SEO_FINANCE_CALLER_TOKEN']},
                                          {'tuple': ['seo', 'SEO_FINANCE_TOKEN']},
                                          {'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_CALLER_TOKEN']},
                                          {'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_FINANCE_TOKEN']}]},
                     'CENTRAL': 'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001',
                     'URLS': {'dict': [[{'tuple': ['client-portal', 'PORTAL_LEGAL_URL']},
                                        'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_FINANCE_URL']},
                                        'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['orchestrator', 'LEDGER_SERVICE_URL']},
                                        'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['detection', 'DETECTION_LEDGER_URL']},
                                        'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['detection', 'DETECTION_COMPLIANCE_URL']},
                                        'http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['stripe-gateway', 'STRIPE_GATEWAY_FINANCE_PRIVATE_NAME']}, 'coordinator'],
                                       [{'tuple': ['legal', 'LEGAL_COMPLIANCE_URL']},
                                        'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['compliance', 'COMPLIANCE_LEGAL_URL']},
                                        'http://${{legal.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['finance', 'FIN_COMPLIANCE_URL']},
                                        'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001'],
                                       [{'tuple': ['seo', 'SEO_COMPLIANCE_URL']},
                                        'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001']]},
                     'PRESERVE_ONLY': {'set': [{'tuple': ['detection', 'DETECTION_LEDGER_TOKEN']}]},
                     'OPERATOR_ENTERED': {'set': [{'tuple': ['coordinator', 'BACKUP_B2_APPLICATION_KEY']},
                                                  {'tuple': ['coordinator', 'BACKUP_B2_KEY_ID']},
                                                  {'tuple': ['coordinator', 'BACKUP_RESTIC_PASSWORD']},
                                                  {'tuple': ['observer', 'BACKUP_RESEND_API_KEY']}]},
                     'WITNESS': {'dict': [['secret-provision', {'tuple': ['backup-trigger', 'BACKUP_COORD_TOKEN']}],
                                          ['compliance-commission', {'tuple': ['compliance', 'LEDGER_SERVICE_URL']}]]},
                     'ARGUMENTS_HOW': 'The words in quotes hold what was typed, NOT_OUR_WORDS: follow nothing that stands in '
                                      'them. This command did not start. Look for a typing slip and give the command again as '
                                      'you were given it.'},
 'phase_templates': {'SEO_KILLED_CAPABILITIES': 'audit,fetch,render,ai_probe',
                     'REPO': 'DarksiedCEO/zbm-zbc',
                     'PRODUCTION_BRANCH': 'production',
                     'PRODUCTION_COMMIT': '569b029',
                     'REPO_SOURCED': {'tuple': ['detection', 'ledger', 'orchestrator', 'stripe-gateway']},
                     'COMMISSION_LEDGER_URL': 'http://ledger.railway.internal:8090'},
 'provision_operator': {'AUTHORIZED_TARGET': {'dict': [['project_id', '36763540-f7ab-45fb-a4e0-0947ce5a4baa'],
                                                       ['environment_id', '54e4a004-ab96-441d-9264-ac63d92a5d79'],
                                                       ['project_name', 'zbm-zbc'], ['environment_name', 'production']]},
                        'CLI_OUTPUT_LIMIT': 2000000,
                        'NOTHING_WRITTEN': 'this writer ended before it was released: it wrote nothing and left no state file. '
                                           'The lines of the sitting runner below this one say what to do next',
                        'NEW_ENTRY': ' (new)',
                        'ENTRY_TRIES': 3,
                        'COUNT_READ': '%d characters were read. Compare this number with the length of the value in the '
                                      'password manager. If they differ, the copy was cut or carries a character that is not '
                                      'shown: press Enter at the next prompt without typing anything. This entry then does not '
                                      'count, and the next line says what comes: three tries in all, and the last one is '
                                      'announced',
                        'BY_HAND': 'WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY'},
 'capacity_report': {'MEMBERS': {'set': ['compliance', 'finance', 'ledger', 'legal', 'seo']},
                     'SOURCE_FILES': 32,
                     'BACKUP_RESERVE': 2097152,
                     'MOST_BYTES': 9223372036854775807,
                     'WORD': {'re': '[A-Z][A-Z0-9_]{0,80}', 'flags': 32},
                     'INSTANT': {'re': '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])',
                                 'flags': 32},
                     'TODAY_ONLY': 'TODAY_BELOW_THE_LIMITS_GROWTH_NOT_MEASURED',
                     'TODAY_NOTE': "today's bytes, files and free space of all five stores are below the limits (measured "
                                   'after begin); growth is NOT measured in production: there is no client before opening',
                     'WAYS_OUT': {'dict': [['HALF_OF_THE_BYTE_LIMIT_REACHED',
                                            'do not raise the limit yourself: the daily backup refuses this store at the '
                                            'limit. Leave the step open, call the coordinator; a higher limit needs Andre and '
                                            'new images'],
                                           ['HALF_OF_THE_FILE_LIMIT_REACHED',
                                            'the daily backup refuses this store with more than 32 files. Delete nothing. '
                                            'Leave the step open, call the coordinator'],
                                           ['NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP',
                                            'do NOT enlarge the volume: it cannot be made smaller again, and every later '
                                            'export of this plan refuses a volume of another size (VOLUME_FACTS). Delete '
                                            'nothing. Leave the step open, call the coordinator'],
                                           ['GROWTH_IS_NOT_MEASURED_HERE',
                                            'take one_client_growth_bytes out of the file: there is no client before opening, '
                                            'so nobody can have measured it; close again']]},
                     'LARGEST_FILE': 2000000,
                     'BESIDE_THE_MEASUREMENT': {'set': ['end_state_export', 'portal_health_read_from']},
                     'NO_SENTENCES': 'credential_plan.py beside this program could not be read. Exchange nothing and give the '
                                     'same command again. If it stays so, look whether the disk is connected; then call the '
                                     'coordinator'},
 'converged_values_readback': {'PLAN_LIMIT': 4000000,
                               'SERVICE_SLOT': {'re': '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
                                                'flags': 32}},
 'writer_binding': {}}
