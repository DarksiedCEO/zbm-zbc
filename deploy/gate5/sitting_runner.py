#!/usr/bin/env python3
"""Gate 5 sitting runner — guarded, dormant by default. Do not run before the sitting.

Every sitting step is begun once and closed once, each behind a typed approval
on a terminal. 'begin' durably records UNKNOWN before anything happens; a step
can never be begun again. A FAIL close writes STOP, which refuses every later
action until a newly approved run directory is prepared. There is no retry.

This runner makes no provider calls. Live actions are performed by the operator
under separate approval; the runner checks their names-only evidence offline.
The only Railway-touching path it can start is the reviewed provision_operator.py,
which prompts for secrets itself. Output is step names, service names and status.
"""
import argparse, datetime as dt, json, os, re, subprocess, sys
import posixpath
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import freeze_plan, capacity_report

PRIVATE_ROOT = Path.home() / '.codex' / 'private'
DECISIONS = ROOT / 'open_decisions.json'
OWNER_ORDER = ('ledger', 'legal', 'compliance', 'finance', 'seo')
SECRETISH = re.compile(r'[0-9a-fA-F]{32,}|(sk|rk|pk|whsec|re)_[A-Za-z0-9_]{8,}|-----BEGIN|\$\{\{')
# Public digests are allowed only as values of keys ending in sha256, or as sha256:<hex>.
DIGEST = re.compile(r'"[a-z_]*sha256"\s*:\s*"[0-9a-f]{64}"|sha256:[0-9a-f]{64}')
SEED_SHA256 = 'bc6d371aa2703a231e03180b1c09907fc25a20dc09f44cdeb5a82f854df070f5'
# D16: owner-activation:seo must show these engaged by env in authenticated /seo/v1/status.
SEO_KILLED = frozenset({'audit', 'fetch', 'render', 'ai_probe'})
pt = freeze_plan.phase_templates
# D07: the four repo-sourced services read back exactly this source and commit (short SHA: a full SHA
# would trip SECRETISH, and the operator copies the 7-character form Railway shows).
PRODUCTION_READBACK = {'source_branch': pt.PRODUCTION_BRANCH, 'deployment_commit': pt.PRODUCTION_COMMIT}
HEX64 = re.compile('^[0-9a-f]{64}$')
# compliance_README.md one-shot command, joined to one line (a test pins it to the README block).
COMMISSION_ONE_SHOT = ('/usr/local/bin/zbm-entrypoint --port-var COMPLIANCE_PORT --state-dir-var COMPLIANCE_DATA_DIR '
                       '-- '
                       '/opt/venv/bin/python -B /app/deploy/gate5/compliance_commission.py --store /data/compliance '
                       '--execute --confirm-empty-store --confirm-ingress-closed --ledger-phase legacy-pre-supervisor')
# Until commissioning, a normal Compliance start must stop in config.load, before the flock: the Legal triple is
# incomplete (tokens written, COMPLIANCE_LEGAL_URL only at routing). Keep it that way and prove it.
LEGAL_TOKENS = ('COMPLIANCE_LEGAL_TOKEN', 'COMPLIANCE_LEGAL_CALLER_TOKEN')
GUARD_KEYS = frozenset({'compliance_deployments', 'compliance_variable_names', 'railway_config_apply_used'})
STAGED_KEYS = frozenset({'staged_services', 'unrelated_staged_changes', 'readback_matches_frozen_plan'})
REPOINT_FIELDS = frozenset({'source_repo', 'source_branch', 'branch_head_commit', 'deployment_commit',
                            'image_before_sha256', 'image_after_sha256'})
LEDGER_FIELDS = frozenset({'volume_id', 'volume_mount_path', 'ledger_log_path', 'variable_names',
                           'restart_policy_before', 'restart_policy_after', 'settings_changed'})
STOPPED_STATUSES = frozenset({'CRASHED', 'FAILED', 'REMOVED'})
# A pre-check finding that the store may already be dirty, or that the IaC was applied, ends the run.
GUARD_FATAL = frozenset({'COMPLIANCE_STARTED_PAST_CONFIG_LOAD', 'RAILWAY_CONFIG_APPLY_USED'})
# Sitting-start check: these must match main in the f5fa44b6 Compliance image (git blobs match; image filesystem
# not checked offline).
IMAGE_SOURCE_FILES = ('services/compliance-py/src/config.py', 'services/compliance-py/src/store.py',
                      'services/compliance-py/src/api.py', 'services/compliance-py/Dockerfile',
                      'deploy/docker/zbm-entrypoint.sh')
FORBIDDEN_DURING_SITTING = ('railway config apply', 'accept-deploy beyond the current step\'s reviewed staged diff',
                            'deploying detection, ledger, orchestrator or stripe-gateway from main')

class Refused(ValueError):
    pass

def need(ok, code):
    if not ok:
        raise Refused(code)

def step(name, kind, needs, actions, rollback, evidence=None, pre=None):
    # pre: evidence checked at 'begin', before anything is recorded; a refusal begins nothing.
    return dict(name=name, kind=kind, needs=tuple(needs), actions=tuple(actions), rollback=rollback, evidence=evidence,
                pre=pre)

STEPS = [
    step('baseline', 'operator', [], ['Read-only inventory of zbm-zbc/production: services, volumes, variable names, domains, staged changes, latest deployments, backup schedules',
        'Confirm environment created after 2025-10-16 and rollback deployments still redeployable',
        'Read back each service\'s source repo/branch/image; it must equal the frozen plan (D07); detection, ledger, '
        'orchestrator and stripe-gateway deploy commit 569b029; no start command on the four owners (D03); schedules '
        'UNKNOWN stay untouched (D13)',
        'Never run railway config apply (.railway/railway.ts) during the sitting: it would reshape Compliance and '
        're-source services',
        'Sitting-start image check: the pinned Compliance image (f5fa44b6) matches main for '
        + ', '.join(IMAGE_SOURCE_FILES)],
        'None: read-only.', 'baseline'),
    step('decisions', 'local', ['baseline'], ['Every open_decisions.json entry RESOLVED; frozen plan inputs unchanged'],
        'None.', 'decisions'),
    step('production-branch-repoint', 'operator', ['decisions'], ['Branch production exists on DarksiedCEO/zbm-zbc '
                                                                  'with head 569b029 (D07)',
        'Stage source branch=production for detection, ledger, orchestrator, stripe-gateway only; nothing else '
        'staged; approve; commit',
        'If the commit started a new build, redeploy each service\'s recorded pre-repoint deployment (same image)',
        'Read back per service: branch production, branch head and deployment commit 569b029, image digest unchanged; '
        'Ledger: same volume at /data, LEDGER_LOG_PATH under /data, variable names, restart policy and all other '
        'settings unchanged; record new rollback deployment IDs'],
        'Stage source branch back to its frozen value for the affected service; redeploy its recorded pre-repoint '
        'deployment; read back commit 569b029.', 'repoint'),
    step('merge', 'operator', ['production-branch-repoint'], ['Approve exact reviewed head and CI; squash merge: main '
                                                              'no longer reaches the four production-branch services '
                                                              '(D07)',
        'Read back by commit: detection, ledger, orchestrator, stripe-gateway still deploy production@569b029'],
        'Revert commit on main; redeploy the recorded post-repoint deployment of any service that left '
        'production@569b029.', 'production_readback'),
    step('new-resources', 'operator', ['merge'], ['Staged create: compliance, coordinator, observer, backup-trigger and EMPTY client-portal services (D01: no source, domain or variables); compliance/coordinator/observer volumes (us-west2, 5000 MB)',
        'Review staged diff contains only these; separate approval; commit'],
        'Delete only the newly created empty services/volumes, after founder inspection. Never touch existing volumes.', 'new_ids'),
    step('closed-configuration', 'operator', ['new-resources'], ['Stage per-role source/settings/disabled variables (BACKUP_LAUNCH_ENABLED=0); Ledger is NOT staged (D06)',
        'Compare staged diff to frozen plan; separate approval; commit'],
        'Discard staged changes; redeploy recorded rollback deployments for touched owners.', 'staged'),
    step('secret-provision', 'writer', ['closed-configuration'], ['Precondition: zero staged changes environment-wide (D04)',
        'provision_operator.py --apply with four confirmations; hidden input on this terminal only'],
        'Reconcile names-only state against fresh remote names; never rerun; prepare separately approved continuation.', 'writer_state'),
    step('secret-commit', 'operator', ['secret-provision'], ['Begin needs Compliance guard evidence: every Compliance '
                                                             'deployment stopped at config.load; COMPLIANCE_LEGAL_URL '
                                                             'absent and both Legal tokens present; no railway config '
                                                             'apply',
        'Staged diff contains exactly the writer names from writer-state.json and nothing else (D04); approve; commit',
        'Read back by commit, not deployment ID: legacy Ledger, orchestrator, stripe-gateway and detection deploy '
        'production@569b029 (D06, D07); record new rollback deployment IDs; zero staged changes remain'],
        'Do not discard: writes are durable. Reconcile names against writer-state.json; redeploy recorded rollback '
        'deployments if a build changed.', 'secret_commit', 'compliance_guard'),
    step('compliance-commission', 'operator', ['secret-commit'], [
        'Before begin, staged only (not committed): on Compliance, LEDGER_SERVICE_URL=' + pt.COMMISSION_LEDGER_URL
        + ' and start command = the exact compliance_README one-shot; begin refuses unless the staged readback shows '
        'both and nothing else, plus the Compliance guard',
        'Legacy Ledger runs production@569b029 with the committed compliance-py grant; redeploy its CURRENT '
        'deployment only if the commit did not restart it (D06)',
        'Compliance: commit the staged one-shot and URL; deploy once (restart NEVER); capture COMMISSIONED_CLOSED '
        'output; stage start command back to none; commit without deploying (D11). LEDGER_SERVICE_URL stays until '
        'ledger-switch',
        'Evidence is the COMMISSIONED_CLOSED output line only; Railway deployment status is never proof'],
        'Stop Compliance; leave store untouched for inspection; legacy Ledger unchanged.', 'commission',
        'commission_guard'),
    step('ledger-switch', 'operator', ['compliance-commission'], ['Review the still-staged Ledger owner change and '
                                                                  'the removal of LEDGER_SERVICE_URL from Compliance '
                                                                  'against frozen plan; separate approval; commit'],
        'Redeploy recorded legacy Ledger rollback deployment.', 'staged'),
    step('routing', 'operator', ['ledger-switch'], ['Staged routing phase is the only URL writer (D02); existing public domains stay (D08); compare the raw staged diff, not CLI list output (D05); approve; commit',
        'Redeploy CURRENT deployments of orchestrator, stripe-gateway, detection (production@569b029); never rebuild '
        'from main; read back branch production and deployment commit 569b029 (D07)'],
        'Restore recorded URL names to their pre-sitting references; redeploy affected services.', 'staged'),
    step('owner-limits', 'operator', ['routing'], ['Stage approved limits on ledger, legal, finance, seo; read back effective byte limits; approve; commit'],
        'Restore pre-sitting limit settings (recorded at baseline as UNKNOWN unless exposed).', 'staged'),
    *[step('owner-activation:' + o, 'operator', ['owner-limits'] if i == 0 else ['owner-activation:' + OWNER_ORDER[i - 1]],
           [f'Set BACKUP_LAUNCH_ENABLED=1 on {o}; deploy; native health and control authentication pass before next owner']
           + (['D16: authenticated /seo/v1/status kill_switches.capabilities_by_env includes audit, fetch, render, ai_probe'] if o == 'seo' else []),
           f'Set BACKUP_LAUNCH_ENABLED=0 on {o}; redeploy; stop activation order.',
           'seo_activation' if o == 'seo' else 'staged') for i, o in enumerate(OWNER_ORDER)],
    step('control-activation', 'operator', ['owner-activation:seo'], ['Enable coordinator, then observer and alerts; authenticated control health; alert delivery receipt'],
        'Disable observer alerts and coordinator launch; redeploy.', 'staged'),
    step('crash-notification', 'operator', ['control-activation'], ['Founder confirms effective notification settings; approved synthetic crash on approved target; matching email received'],
        'Redeploy the recorded healthy deployment of the crash target.', 'crash'),
    step('schedule-activation', 'operator', ['crash-notification'], ['Set trigger launch, cron 0 11 * * *, observer first due; read back all three'],
        'Clear trigger cron and set BACKUP_LAUNCH_ENABLED=0 on backup-trigger.', 'schedule'),
    step('backup-proof', 'operator', ['schedule-activation'], ['All-five seal/verify/restart/reopen; B2 snapshots and catalog; restore to approved empty isolated targets; reconcile; delete targets; report cost'],
        'Keep platform backup schedules; delete only approved restore targets; preservation repository untouched.', 'attest'),
    step('schedule-removal', 'operator', ['backup-proof'], ['Separately approved removal of platform backupSchedules on the four owner volumes; read back'],
        'Re-add the recorded schedules if readback differs.', 'attest'),
    step('portal', 'operator', ['schedule-removal'], ['Packages-only session: publish approved portal image; verify digest and anonymous pull; logout',
        'Approved service/domain/cost; settings before first deploy; public health; acceptance flow'],
        'Remove portal domain and service after founder inspection; package deletion only with founder approval.', 'attest'),
    # Capacity gates only admission: it needs measured one-client growth, which exists only after
    # the portal is live. A HOLD leaves the step unclosed and admission closed; nothing else waits on it.
    step('capacity', 'local', ['portal'], ['Run capacity_report on fresh all-five source sizes and measured one-client growth; begin only with that evidence in hand'],
        'None: read-only. Admission stays closed.', 'capacity'),
    step('admission', 'operator', ['capacity'], ['Alert inbox evidence, operator-run report, live Stripe configuration, SOW 4.1 price, capacity report, explicit founder GO'],
        'Admission stays closed.', 'attest'),
]
BY_NAME = {s['name']: s for s in STEPS}

def run_dir(path):
    p = Path(path)
    need(p.is_absolute() and str(p.resolve()).startswith(str(PRIVATE_ROOT.resolve()) + '/'), 'RUN_DIR_MUST_BE_PRIVATE')
    need(p.is_dir() and (p.stat().st_mode & 0o077) == 0, 'RUN_DIR_MODE_0700')
    return p

def record(d, name):
    f = d / (name.replace(':', '_') + '.json')
    return json.loads(f.read_text()) if f.exists() else None

def write_new(f, obj):
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview((json.dumps(obj, sort_keys=True) + '\n').encode())
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    parent = os.open(f.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)

def confirm(phrase):
    need(sys.stdin.isatty(), 'TERMINAL_REQUIRED')
    need(input(f'Type exactly "{phrase}" to continue: ') == phrase, 'NOT_APPROVED')

def open_blockers(name):
    decisions = json.loads(DECISIONS.read_text())['decisions']
    # DEFERRED never blocks starting the sitting, only the steps it lists.
    return sorted(d['id'] for d in decisions if d['status'] != 'RESOLVED' and (name.split(':')[0] in d['blocks']
                  or (name == 'decisions' and d['status'] != 'DEFERRED')))

def status(d):
    stop = (d / 'STOP').exists()
    return {'stopped': stop, 'steps': [{'step': s['name'], 'status': (record(d, s['name']) or {}).get('status', 'NOT_STARTED')} for s in STEPS]}

def load_evidence(path):
    raw = Path(path).read_text()
    need(len(raw) <= 2_000_000 and not SECRETISH.search(DIGEST.sub('', raw)), 'EVIDENCE_MAY_CONTAIN_SECRET')
    return json.loads(raw)

def verify(kind, ev, d, frozen):
    if kind == 'decisions':
        blockers = open_blockers('decisions')
        need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
        for n, h in frozen['input_sha256'].items():
            need(freeze_plan.sha((ROOT / n).read_bytes()) == h, 'INPUT_DRIFT:' + n)
        return 'all decisions resolved; inputs match frozen plan'
    if kind == 'writer_state':
        f = d / 'writer-state.json'
        need(f.exists() and json.loads(f.read_text()).get('status') == 'COMPLETE_HOLD', 'WRITER_NOT_COMPLETE')
        return 'writer COMPLETE_HOLD'
    if kind == 'baseline':
        freeze_plan.check_baseline(ev)
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(ev['captured_at'].replace('Z', '+00:00'))
        need(dt.timedelta(0) <= age <= dt.timedelta(hours=2), 'BASELINE_NOT_FRESH')
        for s in ev['services']:
            p = frozen['preserve'][s['service']['name']]
            need(sorted(s['variableNames']) == p['variableNames'] and s['domains'] == p['domains'], 'BASELINE_DRIFT:' + s['service']['name'])
            src = s['config'].get('source') or {}
            seen = (src.get('repo'), src.get('branch'), src.get('image'))
            need(seen == (p.get('source_repo'), p.get('source_branch'), p.get('source_image')),
                 'BASELINE_SOURCE_DRIFT:' + s['service']['name'])
        return 'baseline matches frozen plan'
    if kind == 'capacity':
        result = capacity_report.report(ev, dt.datetime.now(dt.timezone.utc))
        need(result['status'] == 'CAPACITY_ONLY_PASS', 'CAPACITY_HOLD')
        return 'capacity below manual threshold for all five stores'
    if kind == 'new_ids':
        uuid = freeze_plan.UUID
        need(set(ev) == {'services', 'volumes'} and set(ev['services']) == {'compliance', 'coordinator', 'observer', 'backup-trigger', 'client-portal'}
             and set(ev['volumes']) == {'compliance', 'coordinator', 'observer'}, 'NEW_ID_SCHEMA')
        ids = list(ev['services'].values()) + list(ev['volumes'].values())
        need(all(type(i) is str and uuid.match(i) for i in ids) and len(set(ids)) == len(ids), 'NEW_IDS_INVALID')
        return 'new identities recorded (names only shown)'
    if kind == 'staged':
        need(set(ev) == {'staged_services', 'unrelated_staged_changes', 'readback_matches_frozen_plan'}, 'STAGED_SCHEMA')
        need(ev['unrelated_staged_changes'] == 0 and ev['readback_matches_frozen_plan'] is True, 'STAGED_MISMATCH')
        return 'staged/committed services: ' + ','.join(sorted(ev['staged_services']))
    if kind == 'seo_activation':
        staged = {k: v for k, v in ev.items() if k != 'seo_capabilities_by_env'}
        need(set(ev) == {'staged_services', 'unrelated_staged_changes', 'readback_matches_frozen_plan', 'seo_capabilities_by_env'}, 'STAGED_SCHEMA')
        need(type(ev['seo_capabilities_by_env']) is list and SEO_KILLED <= set(ev['seo_capabilities_by_env']), 'SEO_KILL_SWITCH_NOT_ENGAGED')
        return verify('staged', staged, d, frozen) + '; seo audits killed by env (D16)'
    if kind == 'commission':
        need('deployment_status' not in ev, 'DEPLOYMENT_STATUS_IS_NOT_PROOF')
        need(ev.get('state') == 'COMMISSIONED_CLOSED' and ev.get('seed_sha256') == SEED_SHA256
             and ev.get('seed_approved') is False and ev.get('listener_started') is False
             and ev.get('scheduler_started') is False, 'COMMISSION_NOT_CLOSED')
        return 'compliance commissioned closed; seed not approved'
    if kind == 'crash':
        need(ev.get('deployment_status') == 'CRASHED' and ev.get('matching_email_received') is True, 'CRASH_EMAIL_NOT_PROVEN')
        return 'crash email received; OOM and child-failure delivery remain unproven'
    if kind == 'schedule':
        need(ev.get('cron') == '0 11 * * *' and ev.get('trigger_launch_enabled') == '1', 'SCHEDULE_READBACK')
        due = ev.get('first_due_utc_seconds')
        need(type(due) is int and due > dt.datetime.now(dt.timezone.utc).timestamp() and due % 86400 == 39600, 'FIRST_DUE_INVALID')
        return 'schedule read back; first due in the future at 11:00 UTC'
    if kind == 'repoint':
        need(isinstance(ev, dict) and set(ev) == {'services', 'ledger', 'unrelated_staged_changes'}
             and type(ev['unrelated_staged_changes']) is int, 'REPOINT_SCHEMA')
        need(isinstance(ev['services'], dict) and set(ev['services']) == set(pt.REPO_SOURCED), 'REPOINT_SERVICE_SET')
        for name, r in sorted(ev['services'].items()):
            need(isinstance(r, dict) and set(r) == REPOINT_FIELDS, 'REPOINT_SCHEMA:' + name)
            need(r['source_repo'] == pt.REPO and r['source_branch'] == pt.PRODUCTION_BRANCH, 'REPOINT_SOURCE:' + name)
            need(r['branch_head_commit'] == r['deployment_commit'] == pt.PRODUCTION_COMMIT, 'REPOINT_COMMIT:' + name)
            before, after = r['image_before_sha256'], r['image_after_sha256']
            need(type(before) is str and HEX64.match(before) is not None and before == after,
                 'REPOINT_IMAGE_CHANGED:' + name)
        need(ev['unrelated_staged_changes'] == 0, 'REPOINT_STAGED_MISMATCH')
        ledger_unchanged(ev['ledger'], frozen['preserve']['ledger'])
        return 'repointed to production@' + pt.PRODUCTION_COMMIT + ', same image: ' + ','.join(sorted(ev['services']))
    if kind == 'production_readback':
        need(isinstance(ev, dict) and set(ev) in ({'services'}, {'services', 'result', 'checked'}), 'READBACK_SCHEMA')
        note = verify('attest', {k: ev[k] for k in ('result', 'checked')}, d, frozen) + '; ' if 'result' in ev else ''
        production_readback(ev['services'])
        return note + 'production@' + pt.PRODUCTION_COMMIT + ' read back: ' + ','.join(sorted(ev['services']))
    if kind == 'secret_commit':
        need(isinstance(ev, dict) and set(ev) == STAGED_KEYS | {'services'}, 'SECRET_COMMIT_SCHEMA')
        note = verify('staged', {k: v for k, v in ev.items() if k != 'services'}, d, frozen)
        production_readback(ev['services'])
        return note + '; production@' + pt.PRODUCTION_COMMIT + ' read back by commit'
    if kind == 'compliance_guard':
        need(isinstance(ev, dict) and set(ev) == GUARD_KEYS, 'GUARD_SCHEMA')
        return compliance_guard(ev)
    if kind == 'commission_guard':
        need(isinstance(ev, dict) and set(ev) == GUARD_KEYS | {'staged_on_compliance', 'unrelated_staged_changes'}
             and type(ev['unrelated_staged_changes']) is int and isinstance(ev['staged_on_compliance'], dict),
             'COMMISSION_STAGED_SCHEMA')
        note = compliance_guard({k: ev[k] for k in GUARD_KEYS})
        staged = ev['staged_on_compliance']
        need(staged.get('LEDGER_SERVICE_URL') == pt.COMMISSION_LEDGER_URL, 'COMMISSION_LEDGER_URL_NOT_STAGED')
        need(staged.get('start_command') == COMMISSION_ONE_SHOT, 'COMMISSION_START_COMMAND_NOT_STAGED')
        need(set(staged) == {'LEDGER_SERVICE_URL', 'start_command'} and ev['unrelated_staged_changes'] == 0,
             'COMMISSION_STAGED_MISMATCH')
        return note + '; legacy Ledger URL and one-shot staged on Compliance, nothing else'
    if kind == 'attest':
        need(set(ev) == {'result', 'checked'} and ev['result'] == 'PASS' and type(ev['checked']) is list and ev['checked'], 'ATTESTATION_INCOMPLETE')
        return 'operator attested ' + str(len(ev['checked'])) + ' checks'
    raise Refused('UNKNOWN_EVIDENCE_KIND')

def production_readback(services):
    need(isinstance(services, dict) and set(services) == set(pt.REPO_SOURCED), 'READBACK_SERVICE_SET')
    for name, r in sorted(services.items()):
        need(r == PRODUCTION_READBACK, 'READBACK_NOT_PRODUCTION_' + pt.PRODUCTION_COMMIT + ':' + name)

def ledger_unchanged(led, p):
    """The Ledger holds the permanent records on /data: the repoint changes its source branch and nothing else."""
    need(isinstance(led, dict) and set(led) == LEDGER_FIELDS, 'LEDGER_SCHEMA')
    vol = p.get('volume') or {}
    need(type(led['volume_id']) is str and led['volume_id'] == vol.get('id')
         and led['volume_mount_path'] == (vol.get('mountedOn') or {}).get('mountPath') == '/data',
         'LEDGER_VOLUME_CHANGED')
    need(type(led['variable_names']) is list and sorted(led['variable_names']) == p['variableNames'],
         'LEDGER_VARIABLES_CHANGED')
    need('LEDGER_LOG_PATH' in p['variableNames'], 'LEDGER_LOG_PATH_ABSENT')
    path = led['ledger_log_path']
    need(type(path) is str and path.startswith('/data/') and posixpath.normpath(path) == path,
         'LEDGER_LOG_PATH_NOT_ON_VOLUME')
    before, after = led['restart_policy_before'], led['restart_policy_after']
    need(type(before) is str and before and before == after and p['restart_policy_observation'] in ('UNKNOWN', before)
         and led['settings_changed'] == [] and type(led['settings_changed']) is list, 'LEDGER_SETTINGS_CHANGED')

def compliance_guard(ev):
    deps, names = ev['compliance_deployments'], ev['compliance_variable_names']
    applied = ev['railway_config_apply_used']
    need(type(applied) is bool and type(deps) is list and type(names) is list and all(type(n) is str for n in names),
         'GUARD_SCHEMA')
    need(all(isinstance(x, dict) and set(x) == {'deployment_status', 'stopped_at'}
             and all(type(v) is str for v in x.values()) for x in deps), 'GUARD_SCHEMA')
    need(applied is False, 'RAILWAY_CONFIG_APPLY_USED')
    need(all(x['stopped_at'] == 'config.load' and x['deployment_status'] in STOPPED_STATUSES for x in deps),
         'COMPLIANCE_STARTED_PAST_CONFIG_LOAD')
    need('COMPLIANCE_LEGAL_URL' not in names, 'COMPLIANCE_LEGAL_URL_PRESENT')
    need(all(n in names for n in LEGAL_TOKENS), 'COMPLIANCE_LEGAL_TOKENS_ABSENT')
    return (f'compliance guard: {len(deps)} deployment(s), each stopped at config.load; Legal triple incomplete; '
            'no config apply')

def begin(d, name, frozen_path, binding=None, evidence=None):
    need(not (d / 'STOP').exists(), 'RUN_STOPPED')
    s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
    need(record(d, name) is None, 'STEP_ALREADY_BEGUN_NO_RETRY')
    need(all((record(d, n) or {}).get('status') == 'PASS' for n in s['needs']), 'PREVIOUS_STEP_NOT_PASS')
    blockers = open_blockers(name)
    need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
    frozen = json.loads(Path(frozen_path).read_text())
    need(frozen['schema'] == 'gate5-frozen-plan-v1' and frozen['status'] == 'HOLD', 'FROZEN_PLAN')
    pre = None
    if s['pre']:
        need(evidence is not None, 'PRE_EVIDENCE_REQUIRED')
        try:
            pre = verify(s['pre'], load_evidence(evidence), d, frozen)
        except Refused as e:
            if str(e) in GUARD_FATAL:
                write_new(d / 'STOP', {'stopped_at': name, 'reason': str(e)})
            raise
    else:
        need(evidence is None, 'STEP_TAKES_NO_PRE_EVIDENCE')
    print(json.dumps({'step': name, 'actions': s['actions'], 'rollback': s['rollback'], 'pre_check': pre,
                      'forbidden_during_sitting': list(FORBIDDEN_DURING_SITTING)}, indent=1))
    confirm('BEGIN ' + name)
    write_new(d / (name.replace(':', '_') + '.json'),
              {'step': name, 'status': 'UNKNOWN', **({'pre_check': pre} if pre else {})})
    if name == 'decisions':
        return close(d, name, 'PASS', None, frozen_path, confirmed=True)
    if s['kind'] == 'writer':
        need(binding and str(Path(binding).resolve()).startswith(str(PRIVATE_ROOT.resolve()) + '/'), 'BINDING_MUST_BE_PRIVATE')
        args = [sys.executable, '-I', '-B', str(ROOT / 'provision_operator.py'), '--apply', '--binding', binding, '--state', str(d / 'writer-state.json'),
                *['--confirm-' + f for f in ('exclusive-sitting', 'production-branch-pinned', 'manual-sealing',
                                             'presence-manifest-current')]]
        rc = subprocess.run(args, timeout=3600).returncode  # inherits this terminal for hidden prompts
        return close(d, name, 'PASS' if rc == 0 else 'FAIL', None, frozen_path, confirmed=True)
    print(json.dumps({'step': name, 'status': 'UNKNOWN', 'next': 'perform actions, then close with evidence'}))
    return 'UNKNOWN'

def close(d, name, result, evidence, frozen_path, confirmed=False):
    s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
    rec = record(d, name); need(rec is not None and rec['status'] == 'UNKNOWN', 'STEP_NOT_OPEN')
    need(result in ('PASS', 'FAIL'), 'RESULT')
    note = None
    if result == 'PASS' and s['evidence']:
        frozen = json.loads(Path(frozen_path).read_text())
        if s['evidence'] in ('decisions', 'writer_state'):
            note = verify(s['evidence'], None, d, frozen)
        else:
            need(evidence is not None, 'EVIDENCE_REQUIRED')
            note = verify(s['evidence'], load_evidence(evidence), d, frozen)
    if not confirmed:
        confirm(f'CLOSE {name} {result}')
    write_new(d / (name.replace(':', '_') + '.closed.json'), {'step': name, 'status': result, 'note': note})
    f = d / (name.replace(':', '_') + '.json')
    tmp = f.with_suffix('.tmp'); write_new(tmp, {'step': name, 'status': result}); os.replace(tmp, f)
    if result == 'FAIL':
        write_new(d / 'STOP', {'stopped_at': name})
        print(json.dumps({'step': name, 'status': 'FAIL', 'stop': True, 'rollback': s['rollback']}, indent=1))
    else:
        print(json.dumps({'step': name, 'status': 'PASS', 'note': note}))
    return result

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd')
    for c in ('status', 'begin', 'close'):
        p = sub.add_parser(c); p.add_argument('--run', required=True)
        if c != 'status':
            p.add_argument('step'); p.add_argument('--plan', required=True)
        if c == 'begin':
            p.add_argument('--binding')
            p.add_argument('--evidence', help='pre-check evidence, only for steps that need it')
        if c == 'close':
            p.add_argument('--result', required=True); p.add_argument('--evidence')
    a = ap.parse_args(argv)
    if a.cmd is None:
        print('HOLD: sitting runner is dormant. Steps: ' + ', '.join(s['name'] for s in STEPS)); return 0
    d = run_dir(a.run)
    if a.cmd == 'status':
        print(json.dumps(status(d), indent=1)); return 0
    if a.cmd == 'begin':
        begin(d, a.step, a.plan, a.binding, a.evidence)
        return 0
    return 0 if close(d, a.step, a.result, a.evidence, a.plan) == 'PASS' else 2

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Refused as e:
        print('SITTING_REFUSED: ' + str(e), file=sys.stderr); raise SystemExit(2)
    except (OSError, ValueError, KeyError, TypeError):
        print('SITTING_REFUSED: unreadable input or record; no retry', file=sys.stderr); raise SystemExit(2)
