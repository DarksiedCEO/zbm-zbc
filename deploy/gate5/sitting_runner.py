#!/usr/bin/env python3
"""Gate 5 sitting runner — guarded, dormant by default. Do not run before the sitting.

Every sitting step is begun once and closed once, each behind a typed approval
on a terminal. A run directory is bound once (manifest.json, written O_EXCL by
'init' or the first 'begin') to one run id, the sha256 of the exact frozen-plan
bytes, the sha256 of every file under deploy/gate5 the plan was frozen from, the
frozen target IDs and the directory itself. Every begin and close re-verifies all
of that. Each step transition is one atomic record in a hash chain bound to the
run and plan; a record copied from another run, edited, reordered or removed
refuses. Evidence is single-use. An exclusive lock on the run directory is held
across a whole begin or close; STOP is re-checked under it before every record.
A FAIL writes STOP, which refuses every later PASS until a newly approved run
directory is prepared. There is no retry.

This runner makes no provider calls. Live actions are performed by the operator
under separate approval; the runner checks their names-only evidence offline.
The only Railway-touching path it can start is the reviewed provision_operator.py,
re-hashed against the manifest immediately before launch, which prompts for
secrets itself. Output is step names, service names and status.
"""
import argparse, datetime as dt, errno, fcntl, hashlib, json, os, re, stat, subprocess, sys, uuid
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
# D07: the production branch head, in full. Readbacks after the repoint (merge, secret-commit, routing) must show
# this exact 40-hex commit; it is public and is the only 40-hex string the secret filter lets through.
PRODUCTION_COMMIT_FULL = '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a'
assert PRODUCTION_COMMIT_FULL.startswith(pt.PRODUCTION_COMMIT)
HEX64 = re.compile('[0-9a-f]{64}')
SERVICE_NAME = re.compile('[a-z][a-z0-9-]{0,63}')
VARIABLE_NAME = re.compile('[A-Z][A-Z0-9_]{0,127}')
WRITER_NAME = re.compile('[a-z][a-z0-9-]{0,63}\\.[A-Z][A-Z0-9_]{0,127}')
LEDGER_PATH = re.compile('/data/[A-Za-z0-9._/-]{1,255}')
# NUL, other C0/C1 controls (tab, newline and carriage return excepted), zero-width, bidi and BOM characters are
# refused anywhere in plan or evidence; names, variables and paths must also match their own grammar.
BAD_CHARS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]')
PLAN_LIMIT = 4_000_000
EVIDENCE_LIMIT = 2_000_000
RECORD_LIMIT = 1_000_000
CODE_LIMIT = 4_000_000
WRITER_TIMEOUT_SECONDS = 3600
LA = 'America/Los_Angeles'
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
READBACK_FIELDS = frozenset({'source_repo', 'source_branch', 'deployment_commit', 'image_sha256'})
LEDGER_FIELDS = frozenset({'volume_id', 'volume_mount_path', 'ledger_log_path', 'variable_names',
                           'restart_policy_before', 'restart_policy_after', 'settings_changed'})
STOPPED_STATUSES = frozenset({'CRASHED', 'FAILED', 'REMOVED'})
# A pre-check finding that the store may already be dirty, or that the IaC was applied, ends the run.
GUARD_FATAL = frozenset({'COMPLIANCE_STARTED_PAST_CONFIG_LOAD', 'RAILWAY_CONFIG_APPLY_USED'})
# Sitting-start image source check, enforced at baseline close: these files in the checkout the runner runs from
# must be byte-identical to their f5fa44b6 versions (the pinned Compliance image's source commit). The image
# filesystem itself is not inspected offline.
IMAGE_SOURCE_FILES = ('services/compliance-py/src/config.py', 'services/compliance-py/src/store.py',
                      'services/compliance-py/src/api.py', 'services/compliance-py/Dockerfile',
                      'deploy/docker/zbm-entrypoint.sh')
# sha256 of each file above at f5fa44b6, in the same order (public file digests).
IMAGE_SOURCE_SHA256 = dict(zip(IMAGE_SOURCE_FILES, (
    '771e273e31656c233da60a377ab14976b8bff90f50257d99ef2671bfb405e1c9',
    'eaca5234cbda289c3bbc6bd725ffc474e1f38c067d54b936ebafced03a7b0d69',
    'b6aeb5c1f8acee523b8ccdd5bea0ceb6c6b75b084d66feaa9c952299b1e2f5ab',
    '838ed6a5f76d217a3f31e900a5eb152cea815ccbaa08a6117f450fc5e73ebfec',
    '1dcb288f475cf6c734527e62bafafad00c72851864680e894354408388309657')))
REPO_ROOT = ROOT.parent.parent
FORBIDDEN_DURING_SITTING = ('railway config apply', 'accept-deploy beyond the current step\'s reviewed staged diff',
                            'deploying detection, ledger, orchestrator or stripe-gateway from main')
MANIFEST = 'manifest.json'
RECORD_FILE = re.compile(r'rec-([0-9]{4})\.json')
RUN_DIR_FIXED = frozenset({MANIFEST, 'STOP', 'writer-state.json', 'evidence'})
MANIFEST_SCHEMA = 'gate5-run-manifest-v2'
RECORD_SCHEMA = 'gate5-run-record-v2'
RECORD_KEYS = frozenset({'schema', 'run_id', 'plan_sha256', 'code_sha256', 'seq', 'step', 'status', 'evidence_sha256',
                         'note', 'facts', 'at', 'prev_record_sha256'})
MANIFEST_KEYS = frozenset({'schema', 'run_id', 'created_at', 'run_dir', 'run_dir_dev', 'run_dir_ino', 'plan_sha256',
                           'code', 'target'})
ZERO = '0' * 64
# The writer is started by a tiny bootstrap under `python -I -B`: -I ignores PYTHON* variables, the user site and
# the current directory; -B writes no bytecode. The bootstrap reads provision_operator.py and credential_plan.py
# ONCE, checks each against the sha256 the runner passes (the run manifest's), loads credential_plan from those
# exact bytes and executes provision_operator from those exact bytes. Nothing is imported from disk by path.
WRITER_BOOTSTRAP = (
    "import hashlib,sys,types\n"
    "d,ws,cs=sys.argv[1:4]\n"
    "def load(n,h):\n"
    " p=d+'/'+n\n"
    " with open(p,'rb') as f:b=f.read(4000001)\n"
    " if len(b)>4000000 or hashlib.sha256(b).hexdigest()!=h:\n"
    "  sys.stderr.write('STOP: writer code does not match the run manifest; rollout HOLD.\\n');raise SystemExit(2)\n"
    " return p,b\n"
    "cp,cb=load('credential_plan.py',cs)\n"
    "wp,wb=load('provision_operator.py',ws)\n"
    "m=types.ModuleType('credential_plan');m.__file__=cp\n"
    "sys.modules['credential_plan']=m\n"
    "exec(compile(cb,cp,'exec'),m.__dict__)\n"
    "sys.argv=[wp]+sys.argv[4:]\n"
    "g={'__name__':'__main__','__file__':wp,'__builtins__':__builtins__}\n"
    "exec(compile(wb,wp,'exec'),g)\n")
WRITER_FLAGS = ('exclusive-sitting', 'production-branch-pinned', 'manual-sealing', 'presence-manifest-current')

class Refused(ValueError):
    pass

def need(ok, code):
    if not ok:
        raise Refused(code)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canonical(obj):
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode()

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
        'Close evidence is the raw baseline export: project, environment, service and volume IDs must equal the '
        'frozen plan\'s; variable names, domains and source repo/branch/image per service must equal it; captured '
        'within 2 hours',
        'Sitting-start image source check (runner, at close): in this checkout '
        + ', '.join(IMAGE_SOURCE_FILES) + ' are byte-identical to their f5fa44b6 versions (sha256 pinned in the '
        'runner); the image filesystem itself is not inspected'],
        'None: read-only.', 'baseline'),
    step('decisions', 'local', ['baseline'], ['No open_decisions.json entry is OPEN or RECOMMENDED; DEFERRED entries do not block this step but still block '
                                              'every step they list (named in the closing note); frozen plan bytes, '
                                              'code manifest and inputs unchanged'],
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
        'Read back by commit: detection, ledger, orchestrator, stripe-gateway still deploy DarksiedCEO/zbm-zbc '
        'production@' + PRODUCTION_COMMIT_FULL + ' with the image digest recorded at the repoint; operator '
        'attestation result PASS'],
        'Revert commit on main; redeploy the recorded post-repoint deployment of any service that left '
        'production@569b029.', 'production_readback'),
    step('new-resources', 'operator', ['merge'], ['Staged create: compliance, coordinator, observer, backup-trigger and EMPTY client-portal services (D01: no source, domain or variables); compliance/coordinator/observer volumes (us-west2, 5000 MB)',
        'Review staged diff contains only these; separate approval; commit'],
        'Delete only the newly created empty services/volumes, after founder inspection. Never touch existing volumes.', 'new_ids'),
    step('closed-configuration', 'operator', ['new-resources'], ['Stage per-role source/settings/disabled variables (BACKUP_LAUNCH_ENABLED=0); Ledger is NOT staged (D06)',
        'Compare staged diff to frozen plan; separate approval; commit'],
        'Discard staged changes; redeploy recorded rollback deployments for touched owners.', 'staged'),
    step('secret-provision', 'writer', ['closed-configuration'], ['Begin needs evidence of zero staged changes environment-wide (D04)',
        'provision_operator.py --apply with four confirmations; hidden input on this terminal only'],
        'Reconcile names-only state against fresh remote names; never rerun; prepare separately approved continuation.', 'writer_state',
        'zero_staged'),
    step('secret-commit', 'operator', ['secret-provision'], ['Begin needs Compliance guard evidence: every Compliance '
                                                             'deployment stopped at config.load; COMPLIANCE_LEGAL_URL '
                                                             'absent and both Legal tokens present; no railway config '
                                                             'apply',
        'Staged diff contains exactly the writer names from writer-state.json and nothing else (D04); approve; commit; '
        'close evidence lists those staged names and the runner compares them with writer-state.json',
        'Read back by commit, not deployment ID: legacy Ledger, orchestrator, stripe-gateway and detection deploy '
        'DarksiedCEO/zbm-zbc production@' + PRODUCTION_COMMIT_FULL + ' with the repoint image digest (D06, D07); '
        'record new rollback deployment IDs; zero staged changes remain'],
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
                                                                  'against frozen plan; separate approval; commit',
        'Close evidence: staged services exactly ledger and compliance, plus the names-only Compliance variable '
        'readback after the commit; LEDGER_SERVICE_URL must be absent'],
        'Redeploy recorded legacy Ledger rollback deployment.', 'ledger_switch'),
    step('routing', 'operator', ['ledger-switch'], ['Staged routing phase is the only URL writer (D02); existing public domains stay (D08); compare the raw staged diff, not CLI list output (D05); approve; commit',
        'Redeploy CURRENT deployments of orchestrator, stripe-gateway, detection (production@569b029); never rebuild '
        'from main; read back repo DarksiedCEO/zbm-zbc, branch production, deployment commit '
        + PRODUCTION_COMMIT_FULL + ' and the image digest recorded at the repoint (D07)',
        'Read back the Ledger: image-sourced, digest equal to the owner image the ledger-switch phase set'],
        'Restore recorded URL names to their pre-sitting references; redeploy affected services.', 'routing'),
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
    step('schedule-activation', 'operator', ['crash-notification'], ['Set trigger launch, cron 0 11 * * *, observer first due; read back all three; first due must be exactly 11:00 '
        'UTC on the calendar day after the America/Los_Angeles date at close (D12)'],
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
STEP_INDEX = {s['name']: i for i, s in enumerate(STEPS)}

# ------------------------------------------------------------------------------------------------ bounded input
def bounded_read(path, limit, code):
    """Regular file only, size checked by fstat BEFORE reading, then at most limit+1 bytes read."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    except (OSError, TypeError, ValueError):
        raise Refused(code + '_UNREADABLE') from None
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode), code + '_NOT_A_REGULAR_FILE')
        need(st.st_size <= limit, code + '_TOO_LARGE')
        chunks, left = [], limit + 1
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b); left -= len(b)
        data = b''.join(chunks)
        need(len(data) <= limit, code + '_TOO_LARGE')
        return data
    except OSError:
        raise Refused(code + '_UNREADABLE') from None
    finally:
        os.close(fd)

def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, 'DUPLICATE_KEY')
        out[k] = v
    return out

def _no_constants(name):
    raise Refused('NON_FINITE_NUMBER')

def strict_json(data, code):
    """UTF-8 JSON object; duplicate keys, NaN/Infinity, bad characters and deep nesting refuse."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused(code + '_NOT_UTF8') from None
    try:
        obj = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_no_constants)
    except Refused as e:
        raise Refused(code + '_' + str(e)) from None
    except (ValueError, RecursionError, MemoryError):
        raise Refused(code + '_MALFORMED') from None
    need(type(obj) is dict, code + '_NOT_AN_OBJECT')
    for s in strings(obj):
        need(not BAD_CHARS.search(s), code + '_BAD_CHARACTER')
    return text, obj

def strings(obj, depth=0):
    """Every key and string value of decoded JSON (iterative bound on depth)."""
    stack = [(obj, 0)]
    while stack:
        o, d = stack.pop()
        need(d <= 64, 'JSON_TOO_DEEP')
        if type(o) is str:
            yield o
        elif type(o) is dict:
            for k, v in o.items():
                yield k
                stack.append((v, d + 1))
        elif type(o) is list:
            stack.extend((v, d + 1) for v in o)

def _allowed_digest(key, value):
    return ((key.endswith('sha256') and HEX64.fullmatch(value) is not None)
            or re.fullmatch('sha256:[0-9a-f]{64}', value) is not None or value == PRODUCTION_COMMIT_FULL)

def secret_scan(text, obj, code='EVIDENCE_MAY_CONTAIN_SECRET'):
    """Raw text (public digests removed) AND every decoded string: \\u escapes cannot hide a secret."""
    need(not SECRETISH.search(DIGEST.sub('', text).replace(PRODUCTION_COMMIT_FULL, '')), code)
    stack = [(None, obj)]
    while stack:
        key, o = stack.pop()
        if type(o) is dict:
            for k, v in o.items():
                need(not SECRETISH.search(k), code)
                stack.append((k, v))
        elif type(o) is list:
            stack.extend((key, v) for v in o)
        elif type(o) is str and not (key is not None and _allowed_digest(key, o)):
            need(not SECRETISH.search(o), code)

def load_evidence(path):
    """Returns (decoded object, sha256 of the exact bytes)."""
    data = bounded_read(path, EVIDENCE_LIMIT, 'EVIDENCE')
    text, obj = strict_json(data, 'EVIDENCE')
    secret_scan(text, obj)
    return obj, sha(data)

def is_int(x):
    return type(x) is int

def name_list(x, pattern, code):
    need(type(x) is list and all(type(n) is str and pattern.fullmatch(n) for n in x) and len(x) == len(set(x)), code)
    return x

# ------------------------------------------------------------------------------------------------ code and plan
def code_file(name):
    return DECISIONS if name == 'open_decisions.json' else ROOT / name

def code_manifest():
    """sha256 of every listed file under deploy/gate5. The list is code-owned (freeze_plan.INPUTS); an unlisted
    executable or data file on disk refuses, so the list cannot silently miss a new file."""
    listed = set(freeze_plan.INPUTS)
    need(listed and len(listed) == len(freeze_plan.INPUTS), 'CODE_LIST_INVALID')
    on_disk = {p.name for p in ROOT.iterdir() if p.suffix in ('.py', '.json', '.mjs')}
    need(on_disk <= listed, 'UNLISTED_CODE_FILE:' + ','.join(sorted(on_disk - listed)))
    return {n: sha(bounded_read(code_file(n), CODE_LIMIT, 'CODE_FILE')) for n in sorted(listed)}

def load_plan(path):
    data = bounded_read(path, PLAN_LIMIT, 'PLAN')
    # The plan is our own freeze output (IDs, digests, the image commit): bounded, strict and character-checked,
    # then bound by sha256; it is not secret-scanned (its 40/64-hex digests are expected).
    _, frozen = strict_json(data, 'PLAN')
    need(frozen.get('schema') == 'gate5-frozen-plan-v1' and frozen.get('status') == 'HOLD'
         and frozen.get('executable') is False, 'FROZEN_PLAN')
    pres = frozen.get('preserve')
    need(type(pres) is dict and set(pres) == set(freeze_plan.EXISTING)
         and all(type(v) is dict and type(v.get('variableNames')) is list for v in pres.values()), 'FROZEN_PLAN')
    return frozen, sha(data)

def plan_target(frozen):
    t = frozen.get('target')
    uuid_ok = lambda v: type(v) is str and freeze_plan.UUID.fullmatch(v) is not None
    need(type(t) is dict and set(t) == {'project_id', 'environment_id', 'services', 'volumes'}, 'PLAN_TARGET')
    need(uuid_ok(t['project_id']) and uuid_ok(t['environment_id']), 'PLAN_TARGET')
    need(type(t['services']) is dict and set(t['services']) == set(freeze_plan.EXISTING)
         and all(uuid_ok(v) for v in t['services'].values()), 'PLAN_TARGET')
    need(type(t['volumes']) is dict and set(t['volumes']) == set(freeze_plan.OWNERS)
         and all(uuid_ok(v) for v in t['volumes'].values()), 'PLAN_TARGET')
    return t

def check_inputs(frozen, code):
    """The plan's input map must name exactly freeze_plan.INPUTS (code-owned) and match the code on disk."""
    inputs = frozen.get('input_sha256')
    need(type(inputs) is dict and set(inputs) == set(freeze_plan.INPUTS), 'PLAN_INPUT_SET')
    for n in sorted(inputs):
        need(inputs[n] == code[n], 'INPUT_DRIFT:' + n)

# ------------------------------------------------------------------------------------------------ run directory
def run_dir(path):
    p = Path(path)
    need(p.is_absolute(), 'RUN_DIR_MUST_BE_PRIVATE')
    r = p.resolve()
    need(str(r).startswith(str(PRIVATE_ROOT.resolve()) + '/'), 'RUN_DIR_MUST_BE_PRIVATE')
    need(r.is_dir() and not p.is_symlink() and (r.stat().st_mode & 0o077) == 0, 'RUN_DIR_MODE_0700')
    return r

class RunLock:
    """Exclusive, non-blocking flock on the run directory for a whole begin or close."""
    def __init__(self, d):
        self.d = d
    def __enter__(self):
        self.fd = os.open(self.d, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            os.close(self.fd)
            if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise Refused('RUN_LOCKED') from None
            raise
        return self
    def __exit__(self, *exc):
        os.close(self.fd)
        return False

def fsync_dir(p):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def write_new(f, obj):
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview((json.dumps(obj, sort_keys=True) + '\n').encode())
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    fsync_dir(f.parent)

def write_atomic(f, data):
    """tmp (O_EXCL) + fsync + os.replace + directory fsync; a crash leaves the old state or the new one, never a
    partial record (an orphan .tmp-* file is ignored)."""
    need(not f.exists(), 'RECORD_EXISTS')
    tmp = f.parent / ('.tmp-' + uuid.uuid4().hex)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, f)
    fsync_dir(f.parent)

def entries(d):
    names = []
    for e in os.listdir(d):
        if e.startswith('.tmp-'):
            continue
        need(e in RUN_DIR_FIXED or RECORD_FILE.fullmatch(e), 'RUN_DIR_UNEXPECTED_ENTRY:' + e[:64].encode(
            'ascii', 'backslashreplace').decode())
        names.append(e)
    return names

def load_manifest(d):
    f = d / MANIFEST
    if not f.exists():
        return None, None
    data = bounded_read(f, RECORD_LIMIT, 'MANIFEST')
    _, m = strict_json(data, 'MANIFEST')
    need(set(m) == MANIFEST_KEYS and m['schema'] == MANIFEST_SCHEMA and type(m['run_id']) is str
         and type(m['code']) is dict and type(m['target']) is dict, 'MANIFEST_SCHEMA')
    return m, sha(data)

def verify_binding(d, m, plan_sha, frozen, code):
    """Every begin and close: same directory, same plan bytes, same code, same inputs, same target."""
    st = d.stat()
    need(m['run_dir'] == str(d) and m['run_dir_dev'] == st.st_dev and m['run_dir_ino'] == st.st_ino,
         'RUN_DIR_NOT_BOUND_TO_MANIFEST')
    need(m['plan_sha256'] == plan_sha, 'PLAN_NOT_BOUND_TO_RUN')
    need(m['code'] == code, 'CODE_DRIFT:' + ','.join(sorted(n for n in set(m['code']) | set(code)
                                                           if m['code'].get(n) != code.get(n))))
    check_inputs(frozen, code)
    need(plan_target(frozen) == m['target'], 'PLAN_TARGET_NOT_BOUND_TO_RUN')

def create_manifest(d, plan_sha, frozen, code):
    need(not entries(d), 'RUN_DIR_NOT_EMPTY')
    st = d.stat()
    m = {'schema': MANIFEST_SCHEMA, 'run_id': str(uuid.uuid4()),
         'created_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'run_dir': str(d), 'run_dir_dev': st.st_dev,
         'run_dir_ino': st.st_ino, 'plan_sha256': plan_sha, 'code': code, 'target': plan_target(frozen)}
    data = canonical(m)
    # tmp + fsync + link: the manifest appears complete or not at all, and link() never replaces an existing one.
    tmp = d / ('.tmp-' + uuid.uuid4().hex)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.link(tmp, d / MANIFEST)
    except FileExistsError:
        raise Refused('RUN_ALREADY_INITIALISED') from None
    finally:
        os.unlink(tmp)
    fsync_dir(d)
    return m, sha(data)

def load_chain(d, m, m_sha):
    """Verify the whole record chain: contiguous, linked by sha256, bound to this run and plan, legal
    transitions (UNKNOWN once, then exactly one PASS or FAIL), evidence never reused."""
    names = entries(d)
    recs = sorted(n for n in names if RECORD_FILE.fullmatch(n))
    if m is None:
        need(not recs and MANIFEST not in names, 'RUN_DIR_NOT_EMPTY')
        return []
    chain, prev, used, state = [], m_sha, set(), {}
    for i, n in enumerate(recs, 1):
        need(n == 'rec-%04d.json' % i, 'CHAIN_GAP')
        data = bounded_read(d / n, RECORD_LIMIT, 'RECORD')
        _, r = strict_json(data, 'RECORD')
        need(set(r) == RECORD_KEYS and r['schema'] == RECORD_SCHEMA and r['seq'] == i and is_int(r['seq']),
             'RECORD_SCHEMA')
        need(r['run_id'] == m['run_id'] and r['plan_sha256'] == m['plan_sha256']
             and r['code_sha256'] == sha(canonical(m['code'])), 'RECORD_NOT_BOUND_TO_RUN')
        need(r['prev_record_sha256'] == prev, 'CHAIN_BROKEN')
        need(r['step'] in BY_NAME and r['status'] in ('UNKNOWN', 'PASS', 'FAIL'), 'RECORD_SCHEMA')
        before = state.get(r['step'])
        need((before is None and r['status'] == 'UNKNOWN') or (before == 'UNKNOWN' and r['status'] != 'UNKNOWN'),
             'RECORD_TRANSITION')
        ev = r['evidence_sha256']
        if ev is not None:
            need(type(ev) is str and HEX64.fullmatch(ev) is not None and ev not in used, 'EVIDENCE_REUSED_IN_CHAIN')
            used.add(ev)
        state[r['step']] = r['status']
        chain.append(r)
        prev = sha(data)
    return chain

def chain_state(chain):
    out = {}
    for r in chain:
        out[r['step']] = r['status']
    return out

def chain_facts(chain, name):
    for r in chain:
        if r['step'] == name and r['status'] == 'PASS':
            return r['facts']
    return None

class Run:
    """A verified view of a bound run directory (taken under the lock)."""
    def __init__(self, d, m, m_sha, chain):
        self.d, self.m, self.m_sha, self.chain = d, m, m_sha, chain
    def status(self, name):
        return chain_state(self.chain).get(name)
    def append(self, name, status, evidence_sha=None, note=None, facts=None):
        # STOP is re-checked under the lock immediately before every record: no PASS (and no new begin) under STOP.
        if status != 'FAIL':
            need(not (self.d / 'STOP').exists(), 'RUN_STOPPED')
        if evidence_sha is not None:
            need(all(r['evidence_sha256'] != evidence_sha for r in self.chain), 'EVIDENCE_ALREADY_USED')
            claim_evidence(evidence_sha, self.m['run_id'], name)
        prev = sha(bounded_read(self.d / ('rec-%04d.json' % len(self.chain)), RECORD_LIMIT, 'RECORD')) \
            if self.chain else self.m_sha
        r = {'schema': RECORD_SCHEMA, 'run_id': self.m['run_id'], 'plan_sha256': self.m['plan_sha256'],
             'code_sha256': sha(canonical(self.m['code'])), 'seq': len(self.chain) + 1, 'step': name,
             'status': status, 'evidence_sha256': evidence_sha, 'note': note, 'facts': facts,
             'at': dt.datetime.now(dt.timezone.utc).isoformat(), 'prev_record_sha256': prev}
        write_atomic(self.d / ('rec-%04d.json' % r['seq']), canonical(r))
        self.chain.append(r)
        return r

def claim_evidence(evidence_sha, run_id, name):
    """Single use across runs: an O_EXCL marker per evidence sha256 under the private root."""
    reg = PRIVATE_ROOT.resolve() / '.gate5-evidence-used'
    try:
        os.mkdir(reg, 0o700)
    except FileExistsError:
        pass
    need(reg.is_dir() and not reg.is_symlink(), 'EVIDENCE_REGISTRY')
    try:
        write_new(reg / evidence_sha, {'run_id': run_id, 'step': name})
    except FileExistsError:
        raise Refused('EVIDENCE_ALREADY_USED') from None

def open_run(d, plan_path, create=False):
    """Load and verify everything bound to the run. create=True allows an empty directory with no manifest."""
    frozen, plan_sha = load_plan(plan_path)
    code = code_manifest()
    m, m_sha = load_manifest(d)
    if m is None:
        need(create, 'RUN_NOT_INITIALISED')
        check_inputs(frozen, code)
        plan_target(frozen)
        load_chain(d, None, None)
        return None, frozen, plan_sha, code
    verify_binding(d, m, plan_sha, frozen, code)
    return Run(d, m, m_sha, load_chain(d, m, m_sha)), frozen, plan_sha, code

def record(d, name):
    """Latest status of a step from the verified chain ({'step', 'status'}), or None if never begun."""
    m, m_sha = load_manifest(d)
    st = chain_state(load_chain(d, m, m_sha)).get(name)
    return None if st is None else {'step': name, 'status': st}

def write_stop(d, name, reason):
    try:
        write_new(d / 'STOP', {'stopped_at': name, 'reason': reason})
    except FileExistsError:
        pass

def confirm(phrase):
    need(sys.stdin.isatty(), 'TERMINAL_REQUIRED')
    try:
        typed = input(f'Type exactly "{phrase}" to continue: ')
    except EOFError:
        raise Refused('NOT_APPROVED') from None
    need(typed == phrase, 'NOT_APPROVED')

def decisions():
    data = bounded_read(DECISIONS, CODE_LIMIT, 'DECISIONS')
    _, obj = strict_json(data, 'DECISIONS')
    rows = obj.get('decisions')
    need(type(rows) is list and all(type(r) is dict and type(r.get('id')) is str and type(r.get('status')) is str
                                    and type(r.get('blocks')) is list for r in rows), 'DECISIONS_SCHEMA')
    return rows

def open_blockers(name):
    # DEFERRED never blocks starting the sitting, only the steps it lists.
    return sorted(d['id'] for d in decisions() if d['status'] != 'RESOLVED' and (name.split(':')[0] in d['blocks']
                  or (name == 'decisions' and d['status'] != 'DEFERRED')))

def status(d):
    stop = (d / 'STOP').exists()
    try:
        m, m_sha = load_manifest(d)
        chain = load_chain(d, m, m_sha)
        state, chain_ok = chain_state(chain), 'VALID'
    except Refused as e:
        state, chain_ok = {}, 'INVALID:' + str(e)
    return {'stopped': stop, 'chain': chain_ok,
            'steps': [{'step': s['name'], 'status': state.get(s['name'], 'NOT_STARTED')} for s in STEPS]}

# ------------------------------------------------------------------------------------------------ expected sets
def phase_roles():
    """Service roles each phase touches, derived from phase_templates (pinned by the code manifest)."""
    out = {}
    for p in pt.templates()['phases']:
        roles = set()
        for o in p.get('operations', []):
            a = o['arguments']
            m = re.fullmatch(r'<service-id:([a-z-]+)>', a.get('serviceId', ''))
            roles.add(m.group(1) if m else a.get('name'))
        out[p['name']] = roles
    return out

def expected_staged(step_name):
    roles = phase_roles()
    if step_name.startswith('owner-activation:'):
        o = step_name.split(':', 1)[1]
        need(o in roles['owner-activation'], 'STAGED_STEP_UNKNOWN')
        return {o}
    phase = {'closed-configuration': 'closed-configuration', 'ledger-switch': 'ledger-switch', 'routing': 'routing',
             'owner-limits': 'owner-limits', 'control-activation': 'control-activation'}.get(step_name)
    need(phase is not None, 'STAGED_STEP_REQUIRED')
    return roles[phase]

# ------------------------------------------------------------------------------------------------ verifiers
def staged_check(ev, step_name, extra=frozenset()):
    need(type(ev) is dict and set(ev) == STAGED_KEYS | set(extra), 'STAGED_SCHEMA')
    staged = name_list(ev['staged_services'], SERVICE_NAME, 'STAGED_SCHEMA')
    need(is_int(ev['unrelated_staged_changes']) and type(ev['readback_matches_frozen_plan']) is bool,
         'STAGED_SCHEMA')
    need(ev['unrelated_staged_changes'] == 0 and ev['readback_matches_frozen_plan'] is True, 'STAGED_MISMATCH')
    need(set(staged) == expected_staged(step_name), 'STAGED_SERVICES_NOT_FROZEN_PHASE')
    return 'staged/committed services: ' + ','.join(sorted(staged))

def first_due_for(now):
    """D12: 11:00 UTC on the calendar day after the America/Los_Angeles date at close time."""
    try:
        from zoneinfo import ZoneInfo
        la_date = now.astimezone(ZoneInfo(LA)).date()
    except Exception:
        raise Refused('TZDATA_UNAVAILABLE') from None
    nxt = la_date + dt.timedelta(days=1)
    return int(dt.datetime(nxt.year, nxt.month, nxt.day, 11, tzinfo=dt.timezone.utc).timestamp())

def image_source_check():
    for f in IMAGE_SOURCE_FILES:
        need(sha(bounded_read(REPO_ROOT / f, CODE_LIMIT, 'IMAGE_SOURCE')) == IMAGE_SOURCE_SHA256[f],
             'IMAGE_SOURCE_DRIFT:' + f)

def run_of(d, ctx):
    if ctx is not None:
        return ctx
    m, m_sha = load_manifest(d)
    return Run(d, m, m_sha, load_chain(d, m, m_sha)) if m is not None else Run(d, None, None, [])

def verify(kind, ev, d, frozen, step=None, ctx=None, evidence_sha=None, now=None):
    """Check names-only evidence for one evidence kind. Returns (note) or raises Refused. Facts a later step must
    match are left in VERIFY_FACTS (see verify_facts)."""
    return verify_facts(kind, ev, d, frozen, step, ctx, evidence_sha, now)[0]

def verify_facts(kind, ev, d, frozen, step=None, ctx=None, evidence_sha=None, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    if kind == 'decisions':
        blockers = open_blockers('decisions')
        need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
        check_inputs(frozen, code_manifest())
        deferred = sorted(r['id'] for r in decisions() if r['status'] == 'DEFERRED')
        return ('no OPEN or RECOMMENDED decisions; DEFERRED (still block the steps they list): '
                + (','.join(deferred) or 'none') + '; frozen inputs match'), None
    if kind == 'writer_state':
        return writer_state_check(d)[0], None
    if kind == 'zero_staged':
        need(type(ev) is dict and set(ev) == {'environment_staged_changes'}
             and is_int(ev['environment_staged_changes']), 'ZERO_STAGED_SCHEMA')
        need(ev['environment_staged_changes'] == 0, 'STAGED_CHANGES_PRESENT')
        return 'zero staged changes environment-wide (D04)', None
    if kind == 'baseline':
        return baseline_check(ev, frozen, evidence_sha, now), None
    if kind == 'capacity':
        need(type(ev) is dict, 'CAPACITY_SCHEMA')
        try:
            result = capacity_report.report(ev, now)
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            raise Refused('CAPACITY_' + (str(e) if isinstance(e, ValueError) else 'SCHEMA')[:64]) from None
        need(result['status'] == 'CAPACITY_ONLY_PASS', 'CAPACITY_HOLD')
        return 'capacity below manual threshold for all five stores', None
    if kind == 'new_ids':
        uid = freeze_plan.UUID
        need(type(ev) is dict and set(ev) == {'services', 'volumes'} and type(ev['services']) is dict
             and type(ev['volumes']) is dict
             and set(ev['services']) == {'compliance', 'coordinator', 'observer', 'backup-trigger', 'client-portal'}
             and set(ev['volumes']) == {'compliance', 'coordinator', 'observer'}, 'NEW_ID_SCHEMA')
        ids = list(ev['services'].values()) + list(ev['volumes'].values())
        need(all(type(i) is str and uid.fullmatch(i) for i in ids) and len(set(ids)) == len(ids), 'NEW_IDS_INVALID')
        known = set(plan_target(frozen)['services'].values()) | set(plan_target(frozen)['volumes'].values())
        need(not known & set(ids), 'NEW_IDS_INVALID')
        return 'new identities recorded (names only shown)', None
    if kind == 'staged':
        return staged_check(ev, step), None
    if kind == 'seo_activation':
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'seo_capabilities_by_env'}, 'STAGED_SCHEMA')
        caps = ev['seo_capabilities_by_env']
        need(type(caps) is list and all(type(c) is str for c in caps) and SEO_KILLED <= set(caps),
             'SEO_KILL_SWITCH_NOT_ENGAGED')
        note = staged_check({k: v for k, v in ev.items() if k != 'seo_capabilities_by_env'}, 'owner-activation:seo')
        return note + '; seo audits killed by env (D16)', None
    if kind == 'ledger_switch':
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'compliance_variable_names'}, 'STAGED_SCHEMA')
        note = staged_check({k: v for k, v in ev.items() if k != 'compliance_variable_names'}, 'ledger-switch')
        names = name_list(ev['compliance_variable_names'], VARIABLE_NAME, 'LEDGER_SWITCH_SCHEMA')
        need('LEDGER_SERVICE_URL' not in names, 'COMMISSION_LEDGER_URL_STILL_ON_COMPLIANCE')
        return note + '; LEDGER_SERVICE_URL absent on Compliance (names-only readback)', None
    if kind == 'routing':
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'services'}, 'STAGED_SCHEMA')
        note = staged_check({k: v for k, v in ev.items() if k != 'services'}, 'routing')
        services = ev['services']
        need(type(services) is dict and set(services) == set(ROUTING_REDEPLOYED) | {'ledger'}, 'READBACK_SERVICE_SET')
        production_readback({k: v for k, v in services.items() if k != 'ledger'}, run_of(d, ctx), ROUTING_REDEPLOYED)
        led = services['ledger']
        need(type(led) is dict and set(led) == {'source', 'image_sha256'} and led['source'] == 'image'
             and led['image_sha256'] == ledger_owner_digest(), 'READBACK_LEDGER_NOT_OWNER_IMAGE')
        return (note + '; ' + ','.join(ROUTING_REDEPLOYED) + ' read back production@' + PRODUCTION_COMMIT_FULL
                + '; ledger on the owner image set at ledger-switch'), None
    if kind == 'commission':
        need(type(ev) is dict, 'COMMISSION_NOT_CLOSED')
        need('deployment_status' not in ev, 'DEPLOYMENT_STATUS_IS_NOT_PROOF')
        need(ev.get('state') == 'COMMISSIONED_CLOSED' and ev.get('seed_sha256') == SEED_SHA256
             and ev.get('seed_approved') is False and ev.get('listener_started') is False
             and ev.get('scheduler_started') is False, 'COMMISSION_NOT_CLOSED')
        return 'compliance commissioned closed; seed not approved', None
    if kind == 'crash':
        need(type(ev) is dict and set(ev) == {'deployment_status', 'matching_email_received'}
             and ev['deployment_status'] == 'CRASHED' and ev['matching_email_received'] is True,
             'CRASH_EMAIL_NOT_PROVEN')
        return 'crash email received; OOM and child-failure delivery remain unproven', None
    if kind == 'schedule':
        need(type(ev) is dict and set(ev) == {'cron', 'trigger_launch_enabled', 'first_due_utc_seconds'},
             'SCHEDULE_READBACK')
        need(ev['cron'] == '0 11 * * *' and ev['trigger_launch_enabled'] == '1', 'SCHEDULE_READBACK')
        due = ev['first_due_utc_seconds']
        need(is_int(due) and due == first_due_for(now) and due > now.timestamp(), 'FIRST_DUE_INVALID')
        return 'schedule read back; first due 11:00 UTC the day after the Los Angeles close date (D12)', None
    if kind == 'repoint':
        return repoint_check(ev, frozen)
    if kind == 'production_readback':
        need(type(ev) is dict and set(ev) == {'services', 'result', 'checked'}, 'READBACK_SCHEMA')
        note = attest({k: ev[k] for k in ('result', 'checked')})
        production_readback(ev['services'], run_of(d, ctx), pt.REPO_SOURCED)
        return note + '; production@' + PRODUCTION_COMMIT_FULL + ' read back: ' + ','.join(sorted(ev['services'])), None
    if kind == 'secret_commit':
        return secret_commit_check(ev, d, ctx), None
    if kind == 'compliance_guard':
        need(type(ev) is dict and set(ev) == GUARD_KEYS, 'GUARD_SCHEMA')
        return compliance_guard(ev), None
    if kind == 'commission_guard':
        need(type(ev) is dict and set(ev) == GUARD_KEYS | {'staged_on_compliance', 'unrelated_staged_changes'}
             and is_int(ev['unrelated_staged_changes']) and type(ev['staged_on_compliance']) is dict,
             'COMMISSION_STAGED_SCHEMA')
        note = compliance_guard({k: ev[k] for k in GUARD_KEYS})
        staged = ev['staged_on_compliance']
        need(staged.get('LEDGER_SERVICE_URL') == pt.COMMISSION_LEDGER_URL, 'COMMISSION_LEDGER_URL_NOT_STAGED')
        need(staged.get('start_command') == COMMISSION_ONE_SHOT, 'COMMISSION_START_COMMAND_NOT_STAGED')
        need(set(staged) == {'LEDGER_SERVICE_URL', 'start_command'} and ev['unrelated_staged_changes'] == 0,
             'COMMISSION_STAGED_MISMATCH')
        return note + '; legacy Ledger URL and one-shot staged on Compliance, nothing else', None
    if kind == 'attest':
        return attest(ev), None
    raise Refused('UNKNOWN_EVIDENCE_KIND')

# Routing redeploys these three (D07); the Ledger is image-sourced after ledger-switch (see questions file).
ROUTING_REDEPLOYED = ('detection', 'orchestrator', 'stripe-gateway')
# Q3 (Andre, 2026-12-20): routing also reads back the Ledger, which ledger-switch moved to the owner image.

def ledger_owner_digest():
    """sha256 digest of the image the ledger-switch phase sets on the Ledger (phase_templates, pinned by the manifest)."""
    phase = next(p for p in pt.templates()['phases'] if p['name'] == 'ledger-switch')
    images = [o['arguments'].get('image') for o in phase['operations'] if o['tool'] == 'connect_service_source'
              and o['arguments'].get('serviceId') == '<service-id:ledger>']
    need(len(images) == 1 and type(images[0]) is str and re.fullmatch(r'[^@\s]+@sha256:[0-9a-f]{64}', images[0]),
         'LEDGER_OWNER_IMAGE_NOT_IN_PLAN')
    return images[0].rsplit(':', 1)[1]

def attest(ev):
    need(type(ev) is dict and set(ev) == {'result', 'checked'} and ev['result'] == 'PASS'
         and type(ev['checked']) is list and ev['checked']
         and all(type(c) is str and 0 < len(c) <= 200 and c.strip() == c for c in ev['checked'])
         and len(set(ev['checked'])) == len(ev['checked']), 'ATTESTATION_INCOMPLETE')
    return 'operator attested ' + str(len(ev['checked'])) + ' checks'

def baseline_check(ev, frozen, evidence_sha, now):
    need(type(ev) is dict, 'BASELINE_SCHEMA')
    try:
        freeze_plan.check_baseline(ev)
    except freeze_plan.Refused as e:
        raise Refused(str(e)) from None
    except (KeyError, TypeError, AttributeError, ValueError):
        raise Refused('BASELINE_SCHEMA') from None
    captured = dt.datetime.fromisoformat(ev['captured_at'].replace('Z', '+00:00'))
    need(captured.tzinfo is not None, 'BASELINE_NOT_FRESH')
    age = now - captured
    need(dt.timedelta(0) <= age <= dt.timedelta(hours=2), 'BASELINE_NOT_FRESH')
    target = plan_target(frozen)
    env = ev['environment']
    need(env['project']['id'] == target['project_id'] and env['environment']['id'] == target['environment_id'],
         'BASELINE_TARGET_NOT_FROZEN')
    for v in env['volumes']:
        need(target['volumes'].get(v['mountedOn']['serviceName']) == v['id'], 'BASELINE_VOLUME_ID_DRIFT')
    for s in ev['services']:
        n = s['service']['name']
        need(target['services'].get(n) == s['service']['id'], 'BASELINE_SERVICE_ID_DRIFT:' + n)
        p = frozen['preserve'][n]
        need(sorted(s['variableNames']) == p['variableNames'] and s['domains'] == p['domains'], 'BASELINE_DRIFT:' + n)
        src = s['config'].get('source') or {}
        need(type(src) is dict, 'BASELINE_SCHEMA')
        seen = (src.get('repo'), src.get('branch'), src.get('image'))
        need(seen == (p.get('source_repo'), p.get('source_branch'), p.get('source_image')),
             'BASELINE_SOURCE_DRIFT:' + n)
    image_source_check()
    same = evidence_sha is not None and evidence_sha == frozen.get('baseline_sha256')
    return ('baseline matches frozen plan (IDs, names, sources' + ('; same bytes as frozen' if same else '')
            + '); image source files match f5fa44b6')

def repoint_check(ev, frozen):
    need(type(ev) is dict and set(ev) == {'services', 'ledger', 'unrelated_staged_changes'}
         and is_int(ev['unrelated_staged_changes']), 'REPOINT_SCHEMA')
    need(type(ev['services']) is dict and set(ev['services']) == set(pt.REPO_SOURCED), 'REPOINT_SERVICE_SET')
    images = {}
    for name, r in sorted(ev['services'].items()):
        need(type(r) is dict and set(r) == REPOINT_FIELDS and all(type(v) is str for v in r.values()),
             'REPOINT_SCHEMA:' + name)
        need(r['source_repo'] == pt.REPO and r['source_branch'] == pt.PRODUCTION_BRANCH, 'REPOINT_SOURCE:' + name)
        need(r['branch_head_commit'] in (pt.PRODUCTION_COMMIT, PRODUCTION_COMMIT_FULL)
             and r['deployment_commit'] in (pt.PRODUCTION_COMMIT, PRODUCTION_COMMIT_FULL), 'REPOINT_COMMIT:' + name)
        before, after = r['image_before_sha256'], r['image_after_sha256']
        need(HEX64.fullmatch(before) is not None and before == after, 'REPOINT_IMAGE_CHANGED:' + name)
        images[name] = after
    need(ev['unrelated_staged_changes'] == 0, 'REPOINT_STAGED_MISMATCH')
    ledger_unchanged(ev['ledger'], frozen['preserve']['ledger'])
    return ('repointed to production@' + pt.PRODUCTION_COMMIT + ', same image: ' + ','.join(sorted(ev['services'])),
            {'images': images})

def production_readback(services, run, names):
    need(type(services) is dict and set(services) == set(names), 'READBACK_SERVICE_SET')
    images = (chain_facts(run.chain, 'production-branch-repoint') or {}).get('images')
    need(type(images) is dict, 'REPOINT_IMAGES_NOT_RECORDED')
    for name, r in sorted(services.items()):
        need(type(r) is dict and set(r) == READBACK_FIELDS, 'READBACK_SCHEMA:' + name)
        need(r['source_repo'] == pt.REPO and r['source_branch'] == pt.PRODUCTION_BRANCH
             and r['deployment_commit'] == PRODUCTION_COMMIT_FULL,
             'READBACK_NOT_PRODUCTION_' + pt.PRODUCTION_COMMIT + ':' + name)
        need(type(r['image_sha256']) is str and r['image_sha256'] == images.get(name),
             'READBACK_IMAGE_NOT_REPOINT_IMAGE:' + name)

def writer_state_check(d):
    f = d / 'writer-state.json'
    need(f.exists(), 'WRITER_NOT_COMPLETE')
    _, st = strict_json(bounded_read(f, RECORD_LIMIT, 'WRITER_STATE'), 'WRITER_STATE')
    need(st.get('status') == 'COMPLETE_HOLD', 'WRITER_NOT_COMPLETE')
    names = name_list(st.get('completed_names'), WRITER_NAME, 'WRITER_STATE_SCHEMA')
    return 'writer COMPLETE_HOLD', names

def secret_commit_check(ev, d, ctx):
    need(type(ev) is dict and set(ev) == STAGED_KEYS | {'staged_names', 'services'}, 'SECRET_COMMIT_SCHEMA')
    _, written = writer_state_check(d)
    staged_names = name_list(ev['staged_names'], WRITER_NAME, 'SECRET_COMMIT_SCHEMA')
    need(sorted(staged_names) == sorted(written), 'SECRET_COMMIT_NAMES_NOT_WRITER_STATE')
    staged = name_list(ev['staged_services'], SERVICE_NAME, 'SECRET_COMMIT_SCHEMA')
    need(is_int(ev['unrelated_staged_changes']) and type(ev['readback_matches_frozen_plan']) is bool,
         'SECRET_COMMIT_SCHEMA')
    need(ev['unrelated_staged_changes'] == 0 and ev['readback_matches_frozen_plan'] is True, 'STAGED_MISMATCH')
    need(set(staged) == {n.split('.', 1)[0] for n in written}, 'SECRET_COMMIT_SERVICES_NOT_WRITER_STATE')
    production_readback(ev['services'], run_of(d, ctx), pt.REPO_SOURCED)
    return (str(len(written)) + ' writer names committed, exactly writer-state.json; production@'
            + PRODUCTION_COMMIT_FULL + ' read back by commit')

def ledger_unchanged(led, p):
    """The Ledger holds the permanent records on /data: the repoint changes its source branch and nothing else."""
    need(type(led) is dict and set(led) == LEDGER_FIELDS, 'LEDGER_SCHEMA')
    vol = p.get('volume') or {}
    need(type(led['volume_id']) is str and led['volume_id'] == vol.get('id')
         and led['volume_mount_path'] == (vol.get('mountedOn') or {}).get('mountPath') == '/data',
         'LEDGER_VOLUME_CHANGED')
    need(type(led['variable_names']) is list and all(type(n) is str for n in led['variable_names'])
         and sorted(led['variable_names']) == p['variableNames'], 'LEDGER_VARIABLES_CHANGED')
    need('LEDGER_LOG_PATH' in p['variableNames'], 'LEDGER_LOG_PATH_ABSENT')
    path = led['ledger_log_path']
    need(type(path) is str and LEDGER_PATH.fullmatch(path) is not None and posixpath.normpath(path) == path,
         'LEDGER_LOG_PATH_NOT_ON_VOLUME')
    before, after = led['restart_policy_before'], led['restart_policy_after']
    need(type(before) is str and before and before == after and p['restart_policy_observation'] in ('UNKNOWN', before)
         and type(led['settings_changed']) is list and led['settings_changed'] == [], 'LEDGER_SETTINGS_CHANGED')

def compliance_guard(ev):
    deps, names = ev['compliance_deployments'], ev['compliance_variable_names']
    applied = ev['railway_config_apply_used']
    need(type(applied) is bool and type(deps) is list and type(names) is list
         and all(type(n) is str and VARIABLE_NAME.fullmatch(n) for n in names) and len(names) == len(set(names)),
         'GUARD_SCHEMA')
    need(all(type(x) is dict and set(x) == {'deployment_status', 'stopped_at'}
             and all(type(v) is str for v in x.values()) for x in deps), 'GUARD_SCHEMA')
    need(applied is False, 'RAILWAY_CONFIG_APPLY_USED')
    need(all(x['stopped_at'] == 'config.load' and x['deployment_status'] in STOPPED_STATUSES for x in deps),
         'COMPLIANCE_STARTED_PAST_CONFIG_LOAD')
    need('COMPLIANCE_LEGAL_URL' not in names, 'COMPLIANCE_LEGAL_URL_PRESENT')
    need(all(n in names for n in LEGAL_TOKENS), 'COMPLIANCE_LEGAL_TOKENS_ABSENT')
    return (f'compliance guard: {len(deps)} deployment(s), each stopped at config.load; Legal triple incomplete; '
            'no config apply')

# ------------------------------------------------------------------------------------------------ transitions
def fail_step(run, name, reason):
    """STOP first, then the FAIL record: a crash between them leaves STOP (fail closed), never a PASS path."""
    write_stop(run.d, name, reason)
    if run.status(name) == 'UNKNOWN':
        run.append(name, 'FAIL', note=reason[:200])

def init(d, plan_path):
    with RunLock(d):
        run, frozen, plan_sha, code = open_run(d, plan_path, create=True)
        need(run is None, 'RUN_ALREADY_INITIALISED')
        m, _ = create_manifest(d, plan_sha, frozen, code)
    print(json.dumps({'run': 'INITIALISED', 'steps': len(STEPS)}))
    return m['run_id']

def begin(d, name, frozen_path, binding=None, evidence=None):
    with RunLock(d):
        return _begin(d, name, frozen_path, binding, evidence)

def _begin(d, name, frozen_path, binding, evidence):
    need(not (d / 'STOP').exists(), 'RUN_STOPPED')
    s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
    m, m_sha = load_manifest(d)
    chain = load_chain(d, m, m_sha) if m is not None else load_chain(d, None, None)
    state = chain_state(chain)
    need(name not in state, 'STEP_ALREADY_BEGUN_NO_RETRY')
    need(all(state.get(n) == 'PASS' for n in s['needs']), 'PREVIOUS_STEP_NOT_PASS')
    blockers = open_blockers(name)
    need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
    run, frozen, plan_sha, code = open_run(d, frozen_path, create=True)
    pre, pre_sha, pre_ev = None, None, None
    if s['pre']:
        need(evidence is not None, 'PRE_EVIDENCE_REQUIRED')
        pre_ev, pre_sha = load_evidence(evidence)
        try:
            pre = verify(s['pre'], pre_ev, d, frozen, step=name, ctx=run, evidence_sha=pre_sha)
        except Refused as e:
            if str(e) in GUARD_FATAL:
                write_stop(d, name, str(e))
            raise
    else:
        need(evidence is None, 'STEP_TAKES_NO_PRE_EVIDENCE')
    if s['kind'] == 'writer':
        need(binding is not None, 'BINDING_REQUIRED')
        b = Path(binding)
        need(b.is_absolute() and str(b.resolve()).startswith(str(PRIVATE_ROOT.resolve()) + '/') and b.is_file()
             and not b.is_symlink(), 'BINDING_MUST_BE_PRIVATE')
        need(not (d / 'writer-state.json').exists(), 'WRITER_STATE_ALREADY_PRESENT')
    print(json.dumps({'step': name, 'actions': s['actions'], 'rollback': s['rollback'], 'pre_check': pre,
                      'forbidden_during_sitting': list(FORBIDDEN_DURING_SITTING)}, indent=1))
    confirm('BEGIN ' + name)
    if run is None:
        m, m_sha = create_manifest(d, plan_sha, frozen, code)
        run = Run(d, m, m_sha, [])
    run.append(name, 'UNKNOWN', evidence_sha=pre_sha, note=pre)
    # From here the step is begun: ANY exception closes it FAIL and writes STOP under this same lock.
    try:
        if name == 'decisions':
            return _close_locked(run, frozen, name, 'PASS', None, confirmed=True)
        if s['kind'] == 'writer':
            return _run_writer(run, frozen, name, str(Path(binding).resolve()))
    except BaseException as e:
        fail_step(run, name, 'EXCEPTION:' + type(e).__name__)
        raise Refused('STEP_FAILED_STOPPED:' + name + ':' + type(e).__name__) from None
    print(json.dumps({'step': name, 'status': 'UNKNOWN', 'next': 'perform actions, then close with evidence'}))
    return 'UNKNOWN'

def writer_argv(run, binding):
    for n in ('provision_operator.py', 'credential_plan.py'):
        need(sha(bounded_read(ROOT / n, CODE_LIMIT, 'CODE_FILE')) == run.m['code'][n], 'WRITER_CODE_DRIFT:' + n)
    return [sys.executable, '-I', '-B', '-c', WRITER_BOOTSTRAP, str(ROOT), run.m['code']['provision_operator.py'],
            run.m['code']['credential_plan.py'], '--apply', '--binding', binding,
            '--state', str(run.d / 'writer-state.json'), *['--confirm-' + f for f in WRITER_FLAGS]]

def _run_writer(run, frozen, name, binding):
    args = writer_argv(run, binding)
    rc = subprocess.run(args, timeout=WRITER_TIMEOUT_SECONDS).returncode  # inherits this terminal for hidden prompts
    if rc != 0:
        return _close_locked(run, frozen, name, 'FAIL', None, confirmed=True, reason='WRITER_EXIT_' + str(rc))
    try:
        writer_state_check(run.d)
    except Refused as e:
        return _close_locked(run, frozen, name, 'FAIL', None, confirmed=True, reason=str(e))
    return _close_locked(run, frozen, name, 'PASS', None, confirmed=True)

def close(d, name, result, evidence, frozen_path, confirmed=False):
    with RunLock(d):
        s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
        run, frozen, _, _ = open_run(d, frozen_path)
        need(run.status(name) == 'UNKNOWN', 'STEP_NOT_OPEN')
        need(result in ('PASS', 'FAIL'), 'RESULT')
        if result == 'PASS':
            need(not (d / 'STOP').exists(), 'RUN_STOPPED')
        try:
            return _close_locked(run, frozen, name, result, evidence, confirmed)
        except Refused:
            raise  # a refused close leaves the step open: fix the evidence and close again
        except BaseException as e:
            fail_step(run, name, 'EXCEPTION:' + type(e).__name__)
            raise Refused('STEP_FAILED_STOPPED:' + name + ':' + type(e).__name__) from None

def _close_locked(run, frozen, name, result, evidence, confirmed, reason=None):
    s = BY_NAME[name]
    note, facts, ev_sha = reason, None, None
    if result == 'PASS' and s['evidence']:
        if s['evidence'] in ('decisions', 'writer_state'):
            need(evidence is None, 'STEP_TAKES_NO_EVIDENCE')
            note, facts = verify_facts(s['evidence'], None, run.d, frozen, step=name, ctx=run)
        else:
            need(evidence is not None, 'EVIDENCE_REQUIRED')
            ev, ev_sha = load_evidence(evidence)
            note, facts = verify_facts(s['evidence'], ev, run.d, frozen, step=name, ctx=run, evidence_sha=ev_sha)
    if not confirmed:
        confirm(f'CLOSE {name} {result}')
    if result == 'FAIL':
        fail_step(run, name, note or 'OPERATOR_FAIL')
        print(json.dumps({'step': name, 'status': 'FAIL', 'stop': True, 'rollback': s['rollback']}, indent=1))
    else:
        run.append(name, 'PASS', evidence_sha=ev_sha, note=note, facts=facts)
        print(json.dumps({'step': name, 'status': 'PASS', 'note': note}))
    return result

EXIT = {'PASS': 0, 'UNKNOWN': 0, 'FAIL': 2}

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = ap.add_subparsers(dest='cmd')
    for c in ('status', 'init', 'begin', 'close'):
        p = sub.add_parser(c, allow_abbrev=False); p.add_argument('--run', required=True)
        if c == 'init':
            p.add_argument('--plan', required=True)
        if c in ('begin', 'close'):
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
    if a.cmd == 'init':
        init(d, a.plan); return 0
    if a.cmd == 'begin':
        return EXIT[begin(d, a.step, a.plan, a.binding, a.evidence)]
    return EXIT[close(d, a.step, a.result, a.evidence, a.plan)]

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Refused as e:
        print('SITTING_REFUSED: ' + str(e), file=sys.stderr); raise SystemExit(2)
    except BaseException as e:  # noqa: BLE001 - no traceback paths, ever
        print('SITTING_REFUSED: unexpected ' + type(e).__name__ + '; no retry', file=sys.stderr)
        raise SystemExit(2)
