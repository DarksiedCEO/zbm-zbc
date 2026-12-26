#!/usr/bin/env python3
"""Freeze the filled NON-secret rollout plan. Offline; no provider calls.

Reads the private names/settings-only baseline, fills existing-service IDs into
the phase templates and writes the result to a NEW private file (mode 0600).
New-role IDs, first-due time, portal digest and portal domain stay as slots.
Prints names and status only; never IDs. The output is a review artifact, not
an API payload, and stays outside this public repository.
"""
import sys
# Launch isolation (round 4): `python3 -I -B -P deploy/gate5/freeze_plan.py ...` only; refused before any import that
# could be shadowed by a file next to this one (sys is built in).
if __name__ == '__main__' and not (sys.flags.isolated and getattr(sys.flags, 'safe_path', False)
                                   and sys.flags.dont_write_bytecode):
    sys.stderr.write('FREEZE_REFUSED: LAUNCH_NOT_ISOLATED (launch: python3 -I -B -P deploy/gate5/freeze_plan.py)\n')
    raise SystemExit(2)
import datetime as dt, hashlib, importlib.util, json, math, os, re, shlex, stat, unicodedata  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent

def _sibling(name):
    """A gate5 module this file needs, never through sys.path (round 4: no sys.path.insert): the one the sitting
    runner injected from its hashed snapshot if present, else deploy/gate5/<name>.py loaded by explicit path."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, str(ROOT / (name + '.py')))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

credential_plan = _sibling('credential_plan')
phase_templates = _sibling('phase_templates')

EXISTING = ('detection', 'finance', 'ledger', 'legal', 'orchestrator', 'seo', 'stripe-gateway')
OWNERS = ('finance', 'ledger', 'legal', 'seo')
NEW = ('backup-trigger', 'client-portal', 'compliance', 'coordinator', 'observer')
NEW_VOLUMES = ('compliance', 'coordinator', 'observer')
# Round 10 (two-sitting split, Andre approved 2026-12-21 20:28 PT): a plan is frozen for one run KIND. 'sitting':
# every step but admission, from production as it is (round 12: all 12 services, see ALL_SERVICES). 'admission': the short admission
# run (baseline, decisions, capacity, admission), from a baseline of production AFTER sitting 1 (the 7 existing plus
# the 5 new services; the 4 owner volumes plus the 3 new ones). An admission plan pins its own inputs (the then-current
# open_decisions.json included) and carries no reviewed head (it has no merge step).
KINDS = ('sitting', 'admission')
# Round 12 (path A, Andre approved 00:51 PT; R12-Q1 01:42 PT): production already holds every role (the Nov 21/22
# first sitting created the 5 new services and 3 new volumes and staged closed-configuration once). So BOTH kinds are
# frozen from the full 12-service / 7-volume production: sitting 1 creates nothing (new-resources ADOPTS the 5+3,
# closed-configuration CONVERGES them to the plan). The kinds differ only in what they check (D03 and the admin start
# commands, see check_baseline) and in what the plan carries (an admission plan has no phases).
ALL_SERVICES = tuple(sorted(EXISTING + NEW))
ALL_VOLUMES = tuple(sorted(OWNERS + NEW_VOLUMES))
KIND_SERVICES = {'sitting': ALL_SERVICES, 'admission': ALL_SERVICES}
KIND_VOLUMES = {'sitting': ALL_VOLUMES, 'admission': ALL_VOLUMES}
# Code-owned list of EVERY .py, .json and .mjs file under deploy/gate5: the frozen plan pins each one's sha256 and
# the sitting runner's run manifest pins the same list. A file on disk that is not listed here refuses at the sitting.
# Round 4: EVERY entry under deploy/gate5 (documentation included); the runner enumerates the directory recursively
# and refuses any entry that is not one of these regular files (a directory such as __pycache__ included).
INPUTS = ('apply_plan.mjs', 'approved_decisions.json', 'binding_README.md', 'binding_proposal.py', 'binding_sdk.mjs',
          'capacity_profile.json', 'capacity_report.py', 'compliance_README.md', 'compliance_commission.py',
          'converged_values_readback.py', 'credential_plan.py', 'freeze_plan.py', 'open_decisions.json', 'phase_templates.py', 'project_assembly.mjs',
          'project_assembly_README.md', 'provision_operator.py', 'provision_operator_README.md',
          'provisioning_inventory.md', 'provisioning_session.py', 'release_images.json', 'report_README.md',
          'report_cli.py', 'report_delivery.py', 'report_transport.py', 'rollout_manifest.json', 'sitting_runner.py',
          'topology_README.md', 'topology_plan.json', 'topology_validator.py', 'writer_binding.py')
UUID = re.compile('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')  # always used with fullmatch
COMMIT = re.compile('[0-9a-f]{40}')
VARIABLE_NAME = re.compile('[A-Z][A-Z0-9_]{0,127}')  # same grammar as sitting_runner.VARIABLE_NAME
# Round 6 (decision `blocks`): the sitting runner's step names, in order (a test pins this equal to
# sitting_runner.STEPS). A `blocks` entry is a full step name or the prefix before ':'.
STEP_NAMES = ('baseline', 'decisions', 'production-branch-repoint', 'merge', 'new-resources', 'closed-configuration',
              'secret-provision', 'secret-commit', 'compliance-commission', 'ledger-switch', 'routing', 'owner-limits',
              'owner-activation:ledger', 'owner-activation:legal', 'owner-activation:compliance',
              'owner-activation:finance', 'owner-activation:seo', 'control-activation', 'crash-notification',
              'schedule-activation', 'backup-proof', 'schedule-removal', 'portal', 'capacity', 'admission')
BLOCK_NAMES = frozenset(STEP_NAMES) | frozenset(n.split(':', 1)[0] for n in STEP_NAMES)
BASELINE_LIMIT = 4_000_000
NAMES_PER_SERVICE_LIMIT = 2048  # round 17 (rt-siphon :2228): the writer's own cap (provision_operator.validate)
LIMITATIONS_LIMIT = 16  # round 17: the export's own disclaimers are shown and recorded in full, so they are few
# Same refusal set as sitting_runner.BAD_CHARS: C0/C1 controls (tab, newline, CR excepted), every Unicode Bidi_Control
# (U+061C, U+200E/F, U+202A-E, U+2066-9), zero-width, line/paragraph separators, BOM, lone surrogates and tag
# characters. A plan the runner would refuse is never written.
BAD_CHARS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069'
                       '\ufeff\ud800-\udfff\U000e0000-\U000e007f]')
JSON_DEPTH_LIMIT = 64  # sitting_runner.leaves refuses deeper JSON

def bad_text(s):
    """Same rule as sitting_runner.bad_text: BAD_CHARS plus every Unicode format (Cf) character."""
    return BAD_CHARS.search(s) is not None or (not s.isascii() and any(unicodedata.category(c) == 'Cf' for c in s))

def check_plan_values(obj, code):
    """A plan the runner would refuse is never written (round 4): no bad character, no non-finite number, no JSON
    deeper than the runner reads."""
    stack = [(obj, 0)]
    while stack:
        o, depth = stack.pop()
        need(depth <= JSON_DEPTH_LIMIT, code + '_TOO_DEEP')
        if type(o) is dict:
            for k, v in o.items():
                need(not bad_text(k), code + '_BAD_CHARACTER')
                stack.append((v, depth + 1))
        elif type(o) is list:
            stack.extend((v, depth + 1) for v in o)
        elif type(o) is str:
            need(not bad_text(o), code + '_BAD_CHARACTER')
        elif type(o) is float:
            need(math.isfinite(o), code + '_NON_FINITE_NUMBER')

# Round 17 (class G; rt-gremlin secret-exposed build.buildCommand/watchPatterns): the ONE credential filter, used by the
# freeze on every string of an export and by the sitting runner on every string of its evidence (secretish).
SECRETISH = re.compile(r'[0-9a-fA-F]{32,}|(sk|rk|pk|whsec|re)_[A-Za-z0-9_]{8,}|-----BEGIN|\$\{\{'
                       r'|gh[oprsu]_[A-Za-z0-9]{16}|github_pat_[A-Za-z0-9_]{16}|(?<![A-Za-z0-9])A[KS]IA[0-9A-Z]{16}')  # round 19
# Round 18 (class F; coordinator probe): credentials written as text. (1) an authorization value: Bearer or Basic, then 8 or
# more characters that are not a plain word (a digit, one of _~+/=, an inner dot, a capital
# inside, or 20 letters); (2) a JSON web token
# anywhere; (3) a command-line flag whose name ENDS in a credential word, followed by a value (--password X, --db-token=X);
# (4) -p <value> unless the value is a path or a port (mkdir -p /data, -p 8080:80); round 19: attached too (-pS3cret),
# when it holds a digit or a capital (-path and -print are plain words); (5) round 19: -u or --user <name>:<password>, unless
# both are numbers (a container's uid:gid). A flag that names a variable or a file
# (--port-var NAME, --token-file /x) is none of these. Every repeat is bounded: linear on any input.
SECRET_TEXT = re.compile(
    r"""(?:bearer|basic)[\s:=]{1,8}["']?(?=\S{8})(?:\S{0,200}[0-9_~+/=]|\S{0,200}\.[a-z0-9]|[a-z]{20}|(?-i:\S{0,200}[a-z][A-Z]))"""
    r"""|eyj[a-z0-9_-]{8}"""
    r"""|(?<![a-z0-9-])--[a-z0-9-]{0,40}(?:password|passwd|passphrase|passcode|token|secret|credentials?|api-?key|access-?key|private-?key)"""
    r"""(?:=|\s{1,8}=?\s{0,8})["']?[^\s"'=-]"""
    r"""|(?:^|\s)-p(?:=|\s{1,8})["']?(?![/.]|[0-9]{1,5}(?::[0-9]{1,5})?(?:\s|$))[^\s"'-]"""
    r"""|(?:^|\s)-p["']?(?![/.=]|[0-9]{1,5}(?::[0-9]{1,5})?(?:\s|$))(?-i:[^\s]{0,200}[0-9A-Z])"""
    r"""|(?:^|\s)(?:-u|--user)(?:=|\s{1,8})?["']?(?![0-9]{1,10}:[0-9]{1,10}(?:\s|$))[^\s:"'/]{1,200}:[^\s"'/]""", re.I)
# Credentials embedded in a URL (linear): ANY userinfo in a scheme://authority (user:password@, :password@, token@).
URL_AUTHORITY = re.compile(r'[^/\s?#]*')
URL_SCHEME_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-')

def url_credential(s):
    """True if s holds scheme://<userinfo>@host anywhere. Linear: each authority ends at the next '/', so the
    authorities scanned after successive '://' never overlap."""
    i = s.find('://')
    while i != -1:
        if i > 0 and s[i - 1] in URL_SCHEME_CHARS and '@' in URL_AUTHORITY.match(s, i + 3).group():
            return True
        i = s.find('://', i + 3)
    return False

def secretish(s):
    return SECRETISH.search(s) is not None or SECRET_TEXT.search(s) is not None or url_credential(s)

IMAGE_DIGEST = re.compile('(.*@)sha256:[0-9a-f]{64}', re.S)

def credential_free(o, code='BASELINE_MAY_CONTAIN_SECRET'):
    """Round 17: every key and string of an export (any depth). The only long hex allowed is one image digest, at the
    end of a value under the key 'image'."""
    stack = [(None, o)]
    while stack:
        key, v = stack.pop()
        if type(v) is dict:
            for k, x in v.items():
                need(not secretish(k), code)
                stack.append((k, x))
        elif type(v) is list:
            stack.extend((key, x) for x in v)
        elif type(v) is str:
            # Round 18 (rt-mutagen freeze_plan.py:145): the digest is what the pattern matched, never a counted length;
            # the '@' stays, so userinfo in front of it is still seen.
            digest = IMAGE_DIGEST.fullmatch(v) if key == 'image' else None
            need(not secretish(v if digest is None else digest.group(1)), code)

class Refused(ValueError):
    pass

def need(ok, code):
    if not ok:
        raise Refused(code)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def safe_text(s):
    """Terminal-safe (same rule as sitting_runner.safe_text): printable ASCII kept, everything else (newline,
    carriage return, controls, non-ASCII) backslash-escaped."""
    return str(s).encode('unicode_escape').decode('ascii')

def uuid_ok(v):
    return type(v) is str and UUID.fullmatch(v) is not None

# Round 5: the baseline export has a CLOSED schema at every level the plan or the runner reads (an unknown key
# refuses). Round 6: the provider's setting objects are closed too, to the keys the freeze or the runner reads:
# config.deploy to DEPLOY_FIELDS, config.build to BUILD_FIELDS, latestDeployment to {id, at} or null; tracing and the
# service's environment to nothing (empty objects, or absent). Every variableNames entry must match the variable-name
# grammar. Round 17 (rt-gremlin :130): an export does have free-text fields (start, pre-deploy and build commands, watch
# patterns, limitations, labels, image and repo names), so every string in it passes ONE credential filter
# (credential_free) and the command-like fields also pass free_text (no '=', '@', quotes or braces: no NAME=value).
TOP_KEYS = ({'captured_at', 'environment', 'services'}, {'schema', 'authority', 'limitations'})
# Round 12 (R12-Q3): environment.services is REQUIRED (the real export lists every service there; export_model then
# requires it to equal services[]).
# Round 16 (REDESIGN A; rt-inquisitor claim-falsified:sitting_runner.py:2209, rt-gremlin encoding-confusion:614): an
# export states EVERY field the export model keeps, explicitly: a missing key refuses BASELINE_FIELD_MISSING:<path>.
# The one spelling of "none" / "not reported" is null. NULLABLE fields (Railway's describe output is not confirmed to
# show them: r14 facts file) may be null = not reported; the runner compares them only when both sides report a value
# and refuses when only one side does. Inside the config.source, config.build and config.deploy blocks Railway omits
# unset keys: there an unset key is omitted (a null refuses).
ENV_KEYS = ({'project', 'environment', 'volumes', 'services', 'region', 'buckets', 'sharedVariableNames'}, {'staged'})
PROJECT_KEYS = ({'id', 'name', 'workspaceName'}, set())
ENVIRONMENT_KEYS = ({'id', 'name', 'isEphemeral'}, set())
VOLUME_KEYS = ({'id', 'mountedOn', 'region', 'sizeMB', 'stagedChangeCount', 'name', 'state'}, set())
MOUNTED_KEYS = ({'serviceId', 'serviceName', 'mountPath'}, set())
SERVICE_KEYS = ({'service', 'config', 'variableNames', 'stagedChanges', 'domains', 'tcpProxies', 'latestDeployment',
                 'volumes'}, {'environment', 'staged', 'tracing'})
SERVICE_ID_KEYS = ({'id', 'name', 'state'}, set())
CONFIG_KEYS = ({'source', 'build', 'deploy', 'volumeMounts'}, set())
# The nullable fields (null = not reported), by path; the runner's FIELD_SPECS reads this list.
NULLABLE_FIELDS = ('service.state', 'volume.name', 'volume.state', 'environment.region', 'environment.buckets',
                   'environment.sharedVariableNames', 'environment.workspaceName', 'environment.isEphemeral')
SOURCE_KEYS = (set(), {'repo', 'branch', 'image'})
OPEN_OBJECTS = ('environment', 'tracing')  # closed to no keys (round 6)
# Round 13 (rt-inquisitor/rt-counterfeit/rt-gremlin real shape): Railway reports a service's latest deployment as
# {id, at}; accepted exactly so (or absent, or {}), typed, and never compared (it changes with every deploy).
# Round 20 (H5): and status, the word Railway shows. The end of the sitting needs it, so the baseline must show it already: a format
# that a later step needs is never first demanded after the repoint.
LATEST_DEPLOYMENT_KEYS = ({'id', 'at', 'status'}, {'log_ends_at'})  # log_ends_at (round 23): only on compliance, read by the operator in its log: compliance_unfit
DEPLOYMENT_STATUS = re.compile('[A-Z][A-Z_]{1,31}')
# Round 20: every status this runner knows (Railway's list), and what it means for a service that has to run at the end. Any other word
# refuses by name in every export, so already at the freeze and the baseline. asleep: running only where sleepApplication is on.
DEPLOYMENT_STATUSES = {
    'SUCCESS': 'running', 'SLEEPING': 'asleep',
    'BUILDING': 'passing', 'DEPLOYING': 'passing', 'INITIALIZING': 'passing', 'QUEUED': 'passing', 'WAITING': 'passing', 'REMOVING': 'passing',
    'FAILED': 'down', 'CRASHED': 'down', 'REMOVED': 'down', 'SKIPPED': 'down', 'NEEDS_APPROVAL': 'down'}
# Round 14 (rt-nemesis unowned-surface:phase_templates.py:164; brief item 1; the coordinator's read-only Railway check
# 2026-12-22 08:40 PT, r14/live-railway-readonly-20261222b.md): the deploy settings an export may carry are DERIVED,
# not hand-picked: every update_service argument phase_templates stages (its 'limits' as Railway reports them:
# limitOverride.containers {cpu, memoryBytes}), Railway's documented deploy fields
# (deploy/platform_probe/input-contract/environment.schema.json), and the platform fields production shows that the
# schema does not document (useLegacyStacker, runtime). Excluded: registryCredentials (it carries a password). A test
# recomputes this derivation. Each key has an exact value check (DEPLOY_CHECKS, below); a null value is the same as an
# absent key (Railway omits unset keys; it never sent null in the checks).
DEPLOY_FIELDS = ('startCommand', 'preDeployCommand', 'preDeployTimeoutSeconds', 'healthcheckPath', 'healthcheckTimeout',
                 'sleepApplication', 'restartPolicyType', 'restartPolicyMaxRetries', 'cronSchedule', 'requiredMountPath',
                 'overlapSeconds', 'drainingSeconds', 'ipv6EgressEnabled', 'multiRegionConfig', 'limitOverride',
                 'useLegacyStacker', 'runtime')
DEPLOY_EXCLUDED = ('registryCredentials',)
DEPLOY_OBSERVED = ('useLegacyStacker', 'runtime')  # in production, not in the documented schema
# Platform settings every Railway service carries (the empty client-portal too); pinned unchanged, but never counted
# as a setting someone made (D01: the portal stays EMPTY of source, variables, domains and settings).
PLATFORM_DEPLOY_KEYS = frozenset({'useLegacyStacker', 'ipv6EgressEnabled', 'runtime', 'multiRegionConfig'})
# Round 15 (rt-inquisitor claim-falsified:open_decisions.json:15, brief item 11; facts addendum sha256 1028a5aa…,
# client-portal read-only): the platform settings an EMPTY service carries are exactly Railway's defaults (the live
# portal, like legal). A portal with any other value of one of them is not EMPTY (D01).
PLATFORM_DEFAULTS = {'useLegacyStacker': False, 'ipv6EgressEnabled': False, 'runtime': 'V2',
                     'multiRegionConfig': {'us-west2': {'numReplicas': 1}}}
# Round 15 (same addendum): the live client-portal also reports a build block, Railway's default one. An EMPTY portal
# (portal_empty) has no build block or exactly this one. Every other service's block is kept as reported (Round 16,
# BUILD_FIELDS below) and compared in full.
DEFAULT_BUILD = {'builder': 'RAILPACK', 'buildEnvironment': 'V3'}
# Round 16 (REDESIGN A item 2; rt-counterfeit vacuous-success-condition:2467): build blocks are kept AS REPORTED and
# compared in full. The accepted keys are Railway's documented build fields
# (deploy/platform_probe/input-contract/environment.schema.json), each with its type and value check; nixpacksPlan
# (a free-form object) refuses; registryCredentials is a deploy key and refuses there. Unset keys are omitted.
BUILD_FIELDS = ('builder', 'buildEnvironment', 'dockerfilePath', 'watchPatterns', 'buildCommand', 'nixpacksConfigPath',
                'nixpacksVersion', 'railpackVersion')
BUILDERS = ('NIXPACKS', 'DOCKERFILE', 'RAILPACK', 'HEROKU', 'PAKETO')
BUILD_KEYS = (set(), set(BUILD_FIELDS))
RUNTIME = re.compile('[A-Z][A-Z0-9_]{0,15}')
DEPLOY_KEYS = (set(), set(DEPLOY_FIELDS))
EMPTY_KEYS = (set(), set())

def closed(obj, keys, code='BASELINE_SCHEMA', where=None):
    """Round 16: a missing required key refuses BASELINE_FIELD_MISSING:<where>.<key> (the field named)."""
    required, optional = keys
    need(type(obj) is dict, code)
    missing = sorted(required - set(obj))
    need(not missing, 'BASELINE_FIELD_MISSING:' + ((where + '.') if where else '') + (missing[0] if missing else ''))
    need(set(obj) <= required | optional, 'BASELINE_UNKNOWN_KEY')
    return obj

# Governance (round 5, Andre 2026-12-21 09:22 PT and 10:45 PT): a RESOLVED decision is only resolved with the
# founder's own approval; a Claude review is advisory only.
# Round 9 (REDESIGN C, R9-Q1 approved by Andre 2026-12-21 19:21 PT): the founder approval of the decision set is
# typed by Andre on the sitting Mac at the runner's `decisions` step (see sitting_runner.confirm_decisions): every
# row is printed with its fingerprint and Andre types the fingerprint of EVERY row, whatever its status (round 10,
# B1; round 9 asked only for RESOLVED rows). No coordinator-written
# text (no ledger, no quote, no founder_approval field) unlocks anything; the round-8 founder ledger is gone.
# open_decisions.json is parsed by parse_decisions (one strict parser, used by this freeze AND by the runner) and
# checked by check_decisions (one rule set, used by both). A plan is never frozen from a decisions file a later
# step would refuse: freeze also applies the id grammar (check_decision_ids) that the runner's decisions step applies.
DECISION_ID = re.compile('D[0-9]{2}-[a-z0-9]+(?:-[a-z0-9]+)*')
DECISION_ID_MAX = 80
# Round 11 (rt-puppeteer untrusted-content-unseparated:1752): the id is printed unframed in the decision header and
# the typing prompt, so the id grammar also caps it: at most 40 characters and at most 5 words after Dnn (the longest
# real id, D04-cli-writes-vs-staged-changes, is 32 characters and 5 words). A sentence-like id refuses DECISIONS_ID.
DECISION_ID_GRAMMAR_MAX = 40
DECISION_ID_WORDS_MAX = 5
DECISION_STATUSES = ('RESOLVED', 'DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED', 'RECOMMENDED', 'OPEN')
# DEFERRED and FOUNDER_CONFIRMATION_REQUIRED block only the steps they list, so an empty list would block nothing.
LISTED_BLOCKERS = ('DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED')
DECISIONS_TOP_KEYS = (frozenset({'decisions'}), frozenset({'schema', 'status', 'rule'}))
DECISION_ROW_KEYS = (frozenset({'id', 'status', 'blocks'}), frozenset({'question', 'resolution', 'decided_by', 'admission_changes'}))
# Round 19 (class D): a decision may name the changes to production since sitting 1 that the admission run accepts: which service
# (or volume:<owner>, or environment), which field (the comparison's own label) and exactly which new value. Only a RESOLVED
# row counts (sitting_runner.approved_changes); it is part of the row, so of the fingerprint Andre types.
ADMISSION_CHANGE_KEYS = frozenset({'service', 'field', 'value'})
ADMISSION_CHANGE_FIELD = re.compile(r'[A-Za-z][A-Za-z-]{0,40}(:[A-Za-z_][A-Za-z0-9_]{0,127}(:removed)?)?')  # round 20: every variable name (128)
ADMISSION_CHANGES_MAX = 32
DECISION_TEXT_MAX = 4000
DECISIONS_LIMIT = 1_000_000
DECISIONS_MAX_ROWS = 200

def _decisions_pairs(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, 'DECISIONS_DUPLICATE_KEY')
        out[k] = v
    return out

def _decisions_constant(name):
    raise Refused('DECISIONS_NON_FINITE_NUMBER')

# Round 9b (R9-Q2): the text fields are printed in full at the decisions confirmation, so they are printable ASCII
# only (0x20-0x7e: no control, tab, newline, bidi, zero-width or other non-ASCII character): the screen shows exactly
# the characters that are hashed into the fingerprint.
DECISION_TEXT_FIELDS = ('question', 'resolution', 'decided_by')
PRINTABLE_ASCII = re.compile('[ -~]*')
# Round 10 (B2, Andre approved 2026-12-21 20:28 PT; rt-puppeteer untrusted-content-unseparated:1659, rt-gremlin and
# rt-nemesis encoding-confusion:1660, rt-inquisitor C10): the runner prints every text line as '  | ' + a run of the
# text, wrapped at spaces to at most DECISION_TEXT_WIDTH columns. So that the screen shows the text exactly (joining
# a field's printed runs with one space each gives back the field) and the text cannot imitate the screen's own lines,
# a text is refused (DECISIONS_TEXT_FORM:<id>:<field>) when it is empty, has a leading, trailing or double space,
# holds a word longer than DECISION_WORD_MAX (a line would exceed the width), or contains, in any letter case,
# 'fp:', a run of three or more '=', 'decision ' at its start or after a space, or one of the labels 'question:',
# 'resolution:', 'decided_by:'.
DECISION_TEXT_WIDTH = 100
DECISION_TEXT_PREFIX = '  | '
DECISION_WORD_MAX = DECISION_TEXT_WIDTH - len(DECISION_TEXT_PREFIX)
DECISION_TEXT_FORBIDDEN = re.compile(r'fp:|===|(?:^| )decision |question:|resolution:|decided_by:', re.IGNORECASE)

def decision_text_form_ok(v):
    return (v != '' and v == v.strip(' ') and '  ' not in v and max(len(w) for w in v.split(' ')) <= DECISION_WORD_MAX
            and DECISION_TEXT_FORBIDDEN.search(v) is None)

def check_decision_texts(obj):
    """DECISIONS_TEXT_CHARACTER:<id> for a row whose question/resolution/decided_by is a string with any character
    outside printable ASCII; DECISIONS_TEXT_FORM:<id>:<field> for one that breaks the round-10 form rule above. Rows or
    fields of the wrong shape are left to check_decisions."""
    rows = obj.get('decisions') if type(obj) is dict else None
    for r in rows if type(rows) is list else ():
        if type(r) is not dict:
            continue
        for k in DECISION_TEXT_FIELDS:
            v = r.get(k)
            if type(v) is str and PRINTABLE_ASCII.fullmatch(v) is None:
                rid = r.get('id') if type(r.get('id')) is str else '?'
                raise Refused('DECISIONS_TEXT_CHARACTER:' + credential_plan.outside(rid))
            if type(v) is str and not decision_text_form_ok(v):
                rid = r.get('id') if type(r.get('id')) is str else '?'
                raise Refused('DECISIONS_TEXT_FORM:' + credential_plan.outside(rid) + ':' + k)

def parse_decisions(data):
    """open_decisions.json bytes -> the decoded object. The ONE strict parser (freeze and runner): at most
    DECISIONS_LIMIT bytes; UTF-8; duplicate keys, NaN/Infinity (also by overflow), bad characters (bad_text) in any
    key or string and nesting deeper than JSON_DEPTH_LIMIT refuse; the top level is an object."""
    need(type(data) is bytes and len(data) <= DECISIONS_LIMIT, 'DECISIONS_TOO_LARGE')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused('DECISIONS_NOT_UTF8') from None
    try:
        obj = json.loads(text, object_pairs_hook=_decisions_pairs, parse_constant=_decisions_constant)
    except Refused:
        raise
    except (ValueError, RecursionError, MemoryError):
        raise Refused('DECISIONS_MALFORMED') from None
    need(type(obj) is dict, 'DECISIONS_NOT_AN_OBJECT')
    check_decision_texts(obj)  # round 9b: before the general character check, so the refusal names the row
    check_plan_values(obj, 'DECISIONS')  # bad character, non-finite number, depth
    return obj

def check_decisions(obj):
    """open_decisions.json (decoded) -> its rows. Shared by freeze and runner (round 9): closed top-level keys
    (decisions; optional schema, status, rule); 1..DECISIONS_MAX_ROWS rows, each a closed object: id (a string of at
    most DECISION_ID_MAX characters, ids unique), status one of DECISION_STATUSES, blocks a list of distinct real
    step names or step prefixes (round 6); optional question, resolution, decided_by (strings of at most
    DECISION_TEXT_MAX characters). A DEFERRED or FOUNDER_CONFIRMATION_REQUIRED row must block at least one step
    (round 9: it blocks only what it lists). Refuses DECISIONS_SCHEMA, DECISIONS_DUPLICATE_ID:<id>,
    DECISIONS_BLOCKS_NOT_A_STEP:<id> or DECISIONS_BLOCKS_EMPTY:<id>."""
    need(type(obj) is dict and DECISIONS_TOP_KEYS[0] <= set(obj) <= DECISIONS_TOP_KEYS[0] | DECISIONS_TOP_KEYS[1]
         and all(type(obj[k]) is str for k in DECISIONS_TOP_KEYS[1] if k in obj), 'DECISIONS_SCHEMA')
    rows = obj['decisions']
    need(type(rows) is list, 'DECISIONS_SCHEMA')
    need(len(rows) > 0, 'DECISIONS_EMPTY')  # round 10 (B1): nothing to confirm is never a confirmation
    need(len(rows) <= DECISIONS_MAX_ROWS, 'DECISIONS_SCHEMA')
    required, optional = DECISION_ROW_KEYS
    named = set()
    for r in rows:
        need(type(r) is dict and required <= set(r) <= required | optional
             and type(r['id']) is str and 1 <= len(r['id']) <= DECISION_ID_MAX and r['status'] in DECISION_STATUSES
             and type(r['blocks']) is list
             and all(type(r[k]) is str and len(r[k]) <= DECISION_TEXT_MAX for k in DECISION_TEXT_FIELDS if k in r),
             'DECISIONS_SCHEMA')
        check_admission_changes(r, named)
    check_decision_texts(obj)
    seen = set()
    for r in rows:
        need(r['id'] not in seen, 'DECISIONS_DUPLICATE_ID:' + credential_plan.outside(r['id']))
        seen.add(r['id'])
        need(all(type(b) is str and b in BLOCK_NAMES for b in r['blocks']) and len(set(r['blocks'])) == len(r['blocks']),
             'DECISIONS_BLOCKS_NOT_A_STEP:' + credential_plan.outside(r['id']))
        need(r['status'] not in LISTED_BLOCKERS or r['blocks'], 'DECISIONS_BLOCKS_EMPTY:' + credential_plan.outside(r['id']))
    return rows

# Round 20 (rt-gremlin approved_refused): what every export must show whatever a decision says (check_baseline): an entry for one of
# these could never pass, so it is refused where it is written. The way out is another one: put it back as the plan has it.
ADMIN_ROLES = ('coordinator', 'observer', 'backup-trigger')
ADMISSION_NEVER = {'volume': ('id', 'serviceId', 'mountPath', 'sizeMB', 'region'), 'environment': ('isEphemeral',), 'service': ('mounts',),
                   'admin service': ('deploy:startCommand',)}

def never_passes(service, field):
    scope = 'volume' if service.startswith('volume:') else 'environment' if service == 'environment' else 'service'
    field = field.removesuffix(':removed')  # round 22: a deploy setting that is gone
    return field in ADMISSION_NEVER[scope] or (service in ADMIN_ROLES and field in ADMISSION_NEVER['admin service'])

def check_admission_changes(r, named):
    """Round 19: the optional admission_changes of one decision row: a list of {service, field, value}; no change named twice in the
    whole file (named collects them); a value is stated (null is no value) and is no credential."""
    if 'admission_changes' not in r:
        return
    changes, code = r['admission_changes'], 'DECISIONS_ADMISSION_CHANGES:' + credential_plan.outside(r['id'])
    need(type(changes) is list and 1 <= len(changes) <= ADMISSION_CHANGES_MAX, code)
    places = {*ALL_SERVICES, *('volume:' + v for v in ALL_VOLUMES), 'environment'}
    for c in changes:
        need(type(c) is dict and set(c) == ADMISSION_CHANGE_KEYS and type(c['service']) is str and c['service'] in places
             and type(c['field']) is str and ADMISSION_CHANGE_FIELD.fullmatch(c['field']) is not None and c['value'] is not None
             and len(json.dumps(c['value'])) <= DECISION_TEXT_MAX, code)
        need(not any(PRINTABLE_ASCII.fullmatch(s) is None or secretish(IMAGE_DIGEST.sub(r'\1', s)) for s in texts_of(c['value'])), code)
        need((c['service'], c['field']) not in named, code + ':NAMED_TWICE')
        named.add((c['service'], c['field']))
        need(not never_passes(c['service'], c['field']), code + ':NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK:' + c['service'] + ':' + credential_plan.outside(c['field']))

def texts_of(v):
    """Every string (keys too) of a JSON value."""
    if type(v) is dict:
        return [*v, *(s for x in v.values() for s in texts_of(x))]
    return [s for x in v for s in texts_of(x)] if type(v) is list else [v] if type(v) is str else []

def check_decision_ids(rows):
    """Round 9: every id follows the decision id grammar (Dnn-words). Applied by freeze and by the runner's decisions
    step (not by open_blockers, so an ad-hoc test row still reports what it blocks). Round 11: at most
    DECISION_ID_GRAMMAR_MAX characters and DECISION_ID_WORDS_MAX words after Dnn."""
    for r in rows:
        need(DECISION_ID.fullmatch(r['id']) is not None and len(r['id']) <= DECISION_ID_GRAMMAR_MAX
             and r['id'].count('-') <= DECISION_ID_WORDS_MAX, 'DECISIONS_ID:' + credential_plan.outside(r['id']))
    return rows

# Round 6b: every baseline VALUE has an exact type and an allowed set or grammar (third round on this: strict).
CANONICAL_INSTANT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])')
HOSTNAME = re.compile(r'(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+')
# Round 13: Railway lists a service domain with its target port ('<host>:8080'); a domain is a hostname, optionally
# ':<port>' (1..65535), nothing else.
# Round 14 (rt-gremlin malformed-input-accepted:439): one spelling of a port (no leading zero).
DOMAIN_PORT = re.compile(r'([^:]+)(?::([1-9][0-9]{0,4}))?')
CRON_FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
CRON_PART = re.compile(r'(\*|([0-9]{1,2})(?:-([0-9]{1,2}))?)(?:/([0-9]{1,2}))?')

def _cron(v):
    """Round 14: a 5-field cron expression; each field a comma list of '*', 'n', 'a-b', each optionally '/step',
    every number inside its field's range (minute 0-59, hour 0-23, day 1-31, month 1-12, weekday 0-7), a <= b, step
    1..range."""
    if type(v) is not str or len(v) > 100:
        return False
    fields = v.split(' ')
    if len(fields) != 5:
        return False
    for tok, (lo, hi) in zip(fields, CRON_FIELDS):
        for part in tok.split(','):
            m = CRON_PART.fullmatch(part)
            if m is None:
                return False
            if m.group(2) is not None:
                a = int(m.group(2))
                b = int(m.group(3)) if m.group(3) is not None else a
                if not lo <= a <= b <= hi:
                    return False
            if m.group(4) is not None and not 1 <= int(m.group(4)) <= hi:
                return False
    return True

EARLIEST_INSTANT = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)

def _instant(v, latest=None):
    """Round 14 (rt-gremlin :404): a canonical instant that is a real date and time, not before 2020-01-01 and (when
    given) not after `latest`."""
    if not _str(v, CANONICAL_INSTANT):
        return False
    try:
        t = dt.datetime.fromisoformat(v.replace('Z', '+00:00'))
    except ValueError:
        return False
    return EARLIEST_INSTANT <= t and (latest is None or t <= latest)

def _domain(v):
    m = DOMAIN_PORT.fullmatch(v) if type(v) is str else None
    return (m is not None and HOSTNAME.fullmatch(m.group(1)) is not None
            and (m.group(2) is None or 1 <= int(m.group(2)) <= 65535))
SERVICE_NAME = re.compile('[a-z][a-z0-9-]{0,63}')

def service_text(name):
    """Round 22, rule 35: a service's name in a refusal made before the set of services is judged: one that is not ours is quoted."""
    return name if name in ALL_SERVICES else credential_plan.outside(name)

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._'-]{0,63}")
STATE = re.compile('[A-Za-z_]{1,32}')
REPO_NAME = re.compile(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}')
BRANCH = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,127}')
IMAGE = re.compile(r'[a-z0-9][a-z0-9._/:@-]{0,254}')
LIMITATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ,.;:()_/-]{0,299}")  # no '=', '@', quotes (round 7: nor ') or braces
# Round 18 (rt-puppeteer forged_source): a limitation is quoted in the PASS note, so it has no ';', ':' or '|' either: it
# cannot imitate a label or a second statement of the runner. (A start command keeps the grammar above.)
LIMITATION_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ,.()_/-]{0,299}")
# Round 7: a non-owner service's startCommand (strings only) has the same plain grammar as a limitation; a real
# start command with '=', '@', quotes or braces refuses at freeze (fails closed: hand the founder the readback).
START_COMMAND = LIMITATION
# Round 17 (class G): one grammar for every command-like free-text field (startCommand, preDeployCommand, buildCommand):
# LIMITATION's (no '=', '@', quotes or braces). A watch pattern additionally may hold '*', '!' and '?' and start with
# '/', '*', '!' or '.'. A real build command that needs '=' or '&' refuses at freeze (fails closed: hand the founder it).
WATCH_PATTERN = re.compile(r'[A-Za-z0-9/*!.][A-Za-z0-9 ,.;()_/*!?-]{0,254}')
RESTART_POLICIES = ('ON_FAILURE', 'ALWAYS', 'NEVER')
REGIONS = re.compile('[a-z]{2,10}-[a-z]{2,12}[0-9]{0,2}')

def _str(v, pattern):
    return type(v) is str and pattern.fullmatch(v) is not None

def _port(v):
    return type(v) is int and 1 <= v <= 65535

def plan_expect(topology=None):
    """Round 12 (B2; rt-nemesis business-logic-abuse:324): what the plan itself says production carries, derived from
    topology_plan.json (the bytes the plan pins; read from disk only when none are given), never from hand lists:
    mount: role -> its volume's mount path (contract.mount: /data for the owners, /volume for coordinator and observer);
    start_command: admin role -> the exact start command phase_templates stages (shlex.join of contract.entrypoint;
    the owners keep their image entrypoint, D03, and have none)."""
    if topology is None:
        topology = json.loads((ROOT / 'topology_plan.json').read_text())
    roles = topology['roles']
    mount = {r: row['contract']['mount'] for r, row in roles.items() if row['contract']['mount']}
    start = {r: shlex.join(row['contract']['entrypoint']) for r, row in roles.items() if r not in credential_plan.OWNERS}
    need(set(mount) == set(OWNERS) | set(NEW_VOLUMES) and set(start) == set(NEW) - {'client-portal', 'compliance'},
         'PLAN_TOPOLOGY')
    return {'mount': mount, 'start_command': start}

DEPLOY_PATH = re.compile(r'/[A-Za-z0-9._/-]{0,127}')

def _deploy_path(v):
    return _str(v, DEPLOY_PATH) and all(seg not in ('.', '..') for seg in v.split('/'))

def _number(v):
    return type(v) in (int, float)  # every caller also bounds it (NaN and infinity fail the bounds)

def _seconds(v):
    return type(v) is int and 0 <= v <= 3600

# Round 14: one exact check per DEPLOY_FIELDS key (value after null == absent), with its refusal code.
BUILD_PATH = re.compile(r'[A-Za-z0-9._/-]{1,255}')
BUILD_VERSION = re.compile(r'[0-9]+(\.[0-9]+){0,2}')
BUILD_CHECKS = {
    'builder': lambda v: v in BUILDERS,
    'buildEnvironment': lambda v: v in ('V2', 'V3'),
    'dockerfilePath': lambda v: _str(v, BUILD_PATH) and all(seg not in ('.', '..') for seg in v.split('/')),
    'nixpacksConfigPath': lambda v: _str(v, BUILD_PATH) and all(seg not in ('.', '..') for seg in v.split('/')),
    # Round 17: the element type is checked before the set is built (an unhashable item is a named refusal).
    'watchPatterns': lambda v: (type(v) is list and len(v) <= 64 and all(_str(x, WATCH_PATTERN) for x in v)
                                and len(set(v)) == len(v)),
    'buildCommand': lambda v: _str(v, START_COMMAND),
    'nixpacksVersion': lambda v: _str(v, BUILD_VERSION),
    'railpackVersion': lambda v: _str(v, BUILD_VERSION),
}

DEPLOY_CHECKS = {
    'startCommand': (lambda v, mounts, starts: type(v) is str and (_str(v, START_COMMAND) or v in starts),
                     'BASELINE_VALUE:startCommand'),
    'preDeployCommand': (lambda v, mounts, starts: _str(v, START_COMMAND)
                         or (type(v) is list and len(v) == 1 and _str(v[0], START_COMMAND)), 'BASELINE_VALUE:deploy'),
    'preDeployTimeoutSeconds': (lambda v, mounts, starts: type(v) is int and 1 <= v <= 3600, 'BASELINE_VALUE:deploy'),
    'healthcheckPath': (lambda v, mounts, starts: _deploy_path(v), 'BASELINE_VALUE:deploy'),
    'healthcheckTimeout': (lambda v, mounts, starts: _number(v) and 0 < v <= 3600, 'BASELINE_VALUE:deploy'),
    'sleepApplication': (lambda v, mounts, starts: type(v) is bool, 'BASELINE_VALUE:deploy'),
    'restartPolicyType': (lambda v, mounts, starts: v in RESTART_POLICIES, 'BASELINE_VALUE:restartPolicyType'),
    'restartPolicyMaxRetries': (lambda v, mounts, starts: type(v) is int and 1 <= v <= 1000, 'BASELINE_VALUE:deploy'),
    'cronSchedule': (lambda v, mounts, starts: _cron(v), 'BASELINE_VALUE:deploy'),
    'requiredMountPath': (lambda v, mounts, starts: type(v) is str and v in mounts, 'BASELINE_VALUE:deploy'),
    'overlapSeconds': (lambda v, mounts, starts: _seconds(v), 'BASELINE_VALUE:deploy'),
    'drainingSeconds': (lambda v, mounts, starts: _seconds(v), 'BASELINE_VALUE:deploy'),
    'ipv6EgressEnabled': (lambda v, mounts, starts: type(v) is bool, 'BASELINE_VALUE:deploy'),
    'multiRegionConfig': (lambda v, mounts, starts: _regions(v), 'BASELINE_VALUE:deploy'),
    'limitOverride': (lambda v, mounts, starts: _limits(v), 'BASELINE_VALUE:deploy'),
    'useLegacyStacker': (lambda v, mounts, starts: type(v) is bool, 'BASELINE_VALUE:deploy'),
    'runtime': (lambda v, mounts, starts: _str(v, RUNTIME), 'BASELINE_VALUE:deploy'),
}

def _regions(v):
    """multiRegionConfig: {region: {numReplicas: 1..16}}, 1 to 8 regions."""
    return (type(v) is dict and 1 <= len(v) <= 8
            and all(_str(r, REGIONS) and type(x) is dict and set(x) == {'numReplicas'} and type(x['numReplicas']) is int
                    and 1 <= x['numReplicas'] <= 16 for r, x in v.items()))

def _limits(v):
    """limitOverride: {containers: {cpu?, memoryBytes?}} with cpu a number 0 < cpu <= 32 and memoryBytes an int
    0 < memoryBytes <= 2**40."""
    if type(v) is not dict or set(v) != {'containers'} or type(v['containers']) is not dict:
        return False
    c = v['containers']
    return (bool(c) and set(c) <= {'cpu', 'memoryBytes'}
            and ('cpu' not in c or (_number(c['cpu']) and 0 < c['cpu'] <= 32))
            and ('memoryBytes' not in c or (type(c['memoryBytes']) is int and 0 < c['memoryBytes'] <= 2 ** 40)))

def deploy_model(dep):
    """The model's deploy view: set keys only (null == absent), with limitOverride.containers read as cpu and
    memoryBytes (the names the plan's targets use)."""
    d = deploy_set(dep)
    lo = d.pop('limitOverride', None)
    if lo:
        d.update(lo['containers'])
    return d

def deploy_set(dep):
    """The deploy settings that are set: a null value is the same as an absent key (round 13/14)."""
    return {k: v for k, v in (dep or {}).items() if v is not None}

def check_baseline_values(b, expect, staged=None):
    """Round 6b: values of the closed schema (after check_baseline_shape's keys and container types). Round 12 (B2):
    a mount path is one of the plan's mount paths, and a start command is plain LIMITATION text or exactly one of the
    plan's admin start commands (which start with '/' and so are not LIMITATION text)."""
    credential_free(b)  # round 17: first, so no later refusal or plan ever carries one
    mounts = set(expect['mount'].values())
    starts = set(expect['start_command'].values())
    need(b.get('schema', 1) == 1 and type(b.get('schema', 1)) is int, 'BASELINE_VALUE:schema')
    need(_instant(b['captured_at']), 'CAPTURED_AT_NOT_CANONICAL')
    # Round 20 (rt-nemesis future_at, rt-revenant p1): a deployment an export shows was made before the export was taken. No allowance:
    # a time after it would make every true deployment of that service look older for the rest of the sitting.
    latest = dt.datetime.fromisoformat(b['captured_at'].replace('Z', '+00:00'))
    need(latest.year < 9999, 'CAPTURED_AT_NOT_CANONICAL')  # round 15 (rt-gremlin crash-on-input:465): the end of the calendar
    need('authority' not in b or _str(b['authority'], LABEL), 'BASELINE_VALUE:authority')
    need(type(b.get('limitations', [])) is list and len(b.get('limitations', [])) <= LIMITATIONS_LIMIT and all(_str(x, LIMITATION_TEXT) for x in b.get('limitations', [])),
         'BASELINE_VALUE:limitations')
    env = b['environment']
    if staged is None:
        need(env.get('staged', False) is False, 'BASELINE_STAGED')
    else:
        # Round 18 (class C): the closed form of a staged export: plain names, exact flags that agree with the lists.
        for s in b['services']:
            names = s['stagedChanges']
            need(all(_str(n, VARIABLE_NAME) for n in names) and len(set(names)) == len(names), 'BASELINE_VALUE:stagedChanges')
            need(type(s.get('staged', False)) is bool, 'BASELINE_VALUE:staged')
            need(all(str(s['service']['name']) + '.' + n in staged for n in names), 'STAGED_CHANGES_PRESENT')
        need(type(env.get('staged', False)) is bool, 'BASELINE_VALUE:staged')
        some = any(s['stagedChanges'] for s in b['services'])
        need(some or env.get('staged', False) is False, 'BASELINE_STAGED')
        need('staged' not in env or env['staged'] is some, 'BASELINE_INCONSISTENT:STAGED')
        for s in b['services']:
            need('staged' not in s or s['staged'] is bool(s['stagedChanges']), 'BASELINE_INCONSISTENT:STAGED')
    need(env['region'] is None or _str(env['region'], REGIONS), 'BASELINE_VALUE:region')
    need(all(type(x) is dict and set(x) == {'id', 'name'} and uuid_ok(x['id']) and _str(x['name'], SERVICE_NAME)
             for x in env.get('services', [])), 'BASELINE_VALUE:environment.services')
    need(all(type(x) is dict and set(x) == {'id', 'name'} and uuid_ok(x['id']) and _str(x['name'], LABEL)
             for x in env['buckets'] or []), 'BASELINE_VALUE:buckets')
    need(all(_str(n, VARIABLE_NAME) for n in env['sharedVariableNames'] or []), 'BASELINE_VARIABLE_NAME')
    need(len(set(env['sharedVariableNames'] or [])) == len(env['sharedVariableNames'] or []),
         'BASELINE_VARIABLE_NAME_DUPLICATE')
    need(len({x['id'] for x in env['buckets'] or []}) == len(env['buckets'] or []), 'BASELINE_VALUE:buckets')
    need(env['project']['workspaceName'] is None or _str(env['project']['workspaceName'], LABEL),
         'BASELINE_VALUE:workspaceName')
    need(env['environment']['isEphemeral'] is None or env['environment']['isEphemeral'] is False,
         'BASELINE_EPHEMERAL')  # round 16/17: exactly false, or null (not reported); true, 0 and 0.0 refuse
    for v in env['volumes']:
        need((v['name'] is None or _str(v['name'], LABEL)) and (v['state'] is None or _str(v['state'], STATE))
             and type(v['sizeMB']) is int
             and type(v['stagedChangeCount']) is int and _str(v['region'], REGIONS), 'BASELINE_VALUE:volume')
        m = v['mountedOn']
        need(uuid_ok(m['serviceId']) and _str(m['serviceName'], SERVICE_NAME) and m['mountPath'] in mounts,
             'BASELINE_VALUE:mountedOn')
    for s in b['services']:
        need(staged is not None or s.get('staged', False) is False, 'BASELINE_STAGED')
        need(_str(s['service']['name'], SERVICE_NAME)
             and (s['service']['state'] is None or _str(s['service']['state'], STATE)), 'BASELINE_VALUE:service')
        cfg = s['config']
        src = cfg['source'] or {}
        need(cfg['source'] != {}, 'BASELINE_VALUE:source')  # round 17: "no source" has one spelling, null
        need(all(type(v) is str for v in src.values())  # round 16: an unset source key is omitted, never null
             and (src.get('repo') is None or _str(src['repo'], REPO_NAME))
             and (src.get('branch') is None or _str(src['branch'], BRANCH))
             and (src.get('image') is None or _str(src['image'], IMAGE)), 'BASELINE_VALUE:source')
        # Round 14: every set deploy key (null == absent, numeric keys too) passes its own exact check.
        for k, v in sorted(cfg['deploy'].items()):
            check, code = DEPLOY_CHECKS[k]
            need(check(v, mounts, starts), code)  # round 16: unset is omitted; no check accepts a null
        for k, v in sorted(cfg['build'].items()):
            need(BUILD_CHECKS[k](v), 'BASELINE_VALUE:build')
        # Round 16: a mount is exactly {mountPath}: Railway's connector never shows backup schedules (r14 facts file),
        # so they are not in the export model at all (and not claimed compared anywhere).
        for vid, m in cfg['volumeMounts'].items():
            need(uuid_ok(vid) and set(m) == {'mountPath'}
                 and type(m['mountPath']) is str and m['mountPath'] in mounts, 'BASELINE_VALUE:volumeMounts')
        need(all(type(x) is dict and set(x) == {'id', 'mountPath'} and uuid_ok(x['id']) and type(x['mountPath']) is str
                 and x['mountPath'] in mounts for x in s['volumes']), 'BASELINE_VALUE:volumes')
        ld = s['latestDeployment']
        need(ld is None or (uuid_ok(ld.get('id')) and _instant(ld.get('at')) and _str(ld.get('status'), DEPLOYMENT_STATUS)),
             'BASELINE_VALUE:latestDeployment')
        need(ld is None or ld['status'] in DEPLOYMENT_STATUSES, 'DEPLOYMENT_STATUS_NOT_KNOWN:' + service_text(s['service']['name']) + ':'
             + json.dumps(ld and ld['status']) + ':ASK_THE_COORDINATOR')  # round 21 (J15): a word of the export's is quoted and never the last: it is no advice
        need(ld is None or _instant(ld['at'], latest), 'BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:' + service_text(s['service']['name']))
        d = s['domains']
        need(set(d) == {'serviceDomains', 'customDomains'}
             and all(type(d[k]) is list and all(_domain(h) for h in d[k]) for k in d), 'BASELINE_VALUE:domains')
        need(all(type(x) is dict and set(x) == {'domain', 'proxyPort', 'applicationPort'} and _str(x['domain'], HOSTNAME)
                 and _port(x['proxyPort']) and _port(x['applicationPort']) for x in s['tcpProxies']),
             'BASELINE_VALUE:tcpProxies')

def check_baseline_shape(b, expect, staged=None):
    """The closed schema above, with types, before any value is used (named refusals only, never a crash). Round 16:
    every model field present (BASELINE_FIELD_MISSING:<path>); nullable fields null or typed; blocks objects."""
    closed(b, TOP_KEYS)
    env = closed(b['environment'], ENV_KEYS, where='environment')
    closed(env['project'], PROJECT_KEYS, where='environment.project')
    closed(env['environment'], ENVIRONMENT_KEYS, where='environment.environment')
    need(type(env['volumes']) is list and type(env['services']) is list,
         'BASELINE_SCHEMA')
    for k in ('buckets', 'sharedVariableNames'):
        need(env[k] is None or type(env[k]) is list, 'BASELINE_SCHEMA')
    need(all(type(n) is str for n in env['sharedVariableNames'] or []), 'BASELINE_SCHEMA')
    for v in env['volumes']:
        closed(v, VOLUME_KEYS, where='volume')
        m = closed(v['mountedOn'], MOUNTED_KEYS, where='volume.mountedOn')
        need(all(type(m[k]) is str for k in MOUNTED_KEYS[0]), 'BASELINE_SCHEMA')
    for s in b['services']:
        closed(s, SERVICE_KEYS, where='service')
        closed(s['service'], SERVICE_ID_KEYS, where='service.service')
        need(type(s['service']['name']) is str and type(s['service']['id']) is str, 'BASELINE_SCHEMA')
        cfg = closed(s['config'], CONFIG_KEYS, where='service.config')
        # Round 16: source is an object or null (no source); build, deploy and volumeMounts are objects.
        need(type(cfg['source']) in (dict, type(None)) and all(type(cfg[k]) is dict
                                                             for k in ('build', 'deploy', 'volumeMounts')),
             'BASELINE_SCHEMA')
        closed(cfg['source'] or {}, SOURCE_KEYS)
        need(all(type(x) is dict for x in cfg['volumeMounts'].values()), 'BASELINE_SCHEMA')
        need(type(s['domains']) is dict
             and type(s['tcpProxies']) is list and type(s['volumes']) is list, 'BASELINE_SCHEMA')
        for k in OPEN_OBJECTS:
            closed(s.get(k, {}), EMPTY_KEYS)
        # Round 16: latestDeployment is null (no deployment) or exactly {id, at, status}; {} and any other value refuse.
        ld = s['latestDeployment']
        need(type(ld) is not dict or set(ld) != {'id', 'at'}, 'BASELINE_FIELD_MISSING:service.latestDeployment.status')
        # Round 25 (rt-gremlin next_step): the one field the operator writes into the export himself has its own word: "change nothing by hand" is no way out of it.
        need(not (type(ld) is dict and s['service'].get('name') == 'compliance') or _str(ld.get('log_ends_at', 'x'), LABEL), 'BASELINE_VALUE:latestDeployment.log_ends_at')
        need(ld is None or (type(ld) is dict and set(ld) - (LATEST_DEPLOYMENT_KEYS[1] if s['service'].get('name') == 'compliance' else set()) == LATEST_DEPLOYMENT_KEYS[0]),
             'BASELINE_VALUE:latestDeployment')
        closed(cfg['build'], BUILD_KEYS)
        closed(cfg['deploy'], DEPLOY_KEYS)
        need(type(s['variableNames']) is list
             and all(type(n) is str and VARIABLE_NAME.fullmatch(n) for n in s['variableNames']),
             'BASELINE_VARIABLE_NAME')
        need(len(s['variableNames']) <= NAMES_PER_SERVICE_LIMIT, 'BASELINE_VARIABLE_NAMES_TOO_MANY')
        # Round 14: a name listed twice is malformed provider data; names are then exact sets.
        need(len(set(s['variableNames'])) == len(s['variableNames']), 'BASELINE_VARIABLE_NAME_DUPLICATE')
        need(type(s['stagedChanges']) is list, 'BASELINE_SCHEMA')
    check_baseline_values(b, expect, staged)

def in_no_order(xs):
    """Round 19 (rt-gremlin list_order): a list whose order Railway does not promise, in one order and without repeats."""
    return [json.loads(k) for k in sorted({json.dumps(x, sort_keys=True) for x in xs})]

def build_view(build):
    """The build block as compared. watchPatterns has no order, unless a pattern starts with '!': like in a .gitignore, a
    later pattern then overrides an earlier one, and the order has meaning."""
    w = build.get('watchPatterns')
    return dict(build) if w is None or any(x.startswith('!') for x in w) else {**build, 'watchPatterns': in_no_order(w)}

def export_model(b):
    """Round 12 (B1, the ONE export model; rt-gremlin validation-inconsistent:freeze_plan.py:313): the shape-checked
    export parsed once into {project, environment, captured_at, services: {name: {id, source, deploy, variableNames,
    domains, tcpProxies, stagedChanges, mounts: {volume id: path}}}, volumes: {owner name: {id, serviceId, mountPath,
    sizeMB, region, stagedChangeCount, raw}}}. Every view the export repeats must agree, or BASELINE_INCONSISTENT:<what>:
    service names unique (EXISTING_SERVICE_SET) and ids unique (SERVICE_IDS); environment.services (required, R12-Q3) lists exactly services[] (id, name); a volume's
    mountedOn names a service of the export (VOLUME_ATTACHMENT if its serviceId is not that service's id); one volume
    per owner (VOLUME_OWNERS), volume ids unique (VOLUME_IDS); each service's config.volumeMounts, its volumes list and
    the environment.volumes mounted on it are the same ids at the same paths. freeze_plan and the sitting runner read
    the export only through this model."""
    env = b['environment']
    services = {}
    for s in b['services']:
        n = s['service']['name']
        need(n not in services, 'EXISTING_SERVICE_SET')  # a name twice is a wrong service set
        cfg = s['config']
        mounts = {vid: m['mountPath'] for vid, m in cfg['volumeMounts'].items()}
        listed = {x['id']: x['mountPath'] for x in s['volumes']}
        need(len(listed) == len(s['volumes']) and listed == mounts, 'BASELINE_INCONSISTENT:VOLUME_MOUNTS:' + n)
        services[n] = {'id': s['service']['id'], 'source': dict(cfg['source'] or {}),
                       'deploy': deploy_model(cfg['deploy']),
                       'build': build_view(cfg['build']),  # round 16: the whole block, as reported
                       'variableNames': sorted(s['variableNames']),
                       'domains': {k: in_no_order(v) for k, v in s['domains'].items()},
                       'tcpProxies': in_no_order(s['tcpProxies']), 'stagedChanges': s['stagedChanges'],
                       'mounts': mounts,
                       'state': s['service']['state'],  # round 16: null = not reported
                       'latestDeployment': s['latestDeployment']}  # round 16: null = no deployment
    by_id = {v['id']: n for n, v in services.items()}
    need(len(by_id) == len(services), 'SERVICE_IDS')
    # R12-Q3: environment.services is required (ENV_KEYS) and must list exactly services[] (an empty list refuses).
    need(sorted((x['id'], x['name']) for x in env['services']) == sorted((v['id'], n) for n, v in services.items()),
         'BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES')
    volumes = {}
    for v in env['volumes']:
        m = v['mountedOn']
        owner = m['serviceName']
        need(owner in services, 'BASELINE_INCONSISTENT:VOLUME_OWNER_NOT_A_SERVICE')
        need(m['serviceId'] == services[owner]['id'], 'VOLUME_ATTACHMENT')
        need(owner not in volumes, 'VOLUME_OWNERS')
        volumes[owner] = {'id': v['id'], 'serviceId': m['serviceId'], 'mountPath': m['mountPath'],
                          'sizeMB': v['sizeMB'], 'region': v['region'], 'stagedChangeCount': v['stagedChangeCount'],
                          'name': v['name'], 'state': v['state'], 'raw': v}
    need(len({v['id'] for v in volumes.values()}) == len(volumes), 'VOLUME_IDS')
    for n, s in services.items():
        want = {v['id']: v['mountPath'] for o, v in volumes.items() if o == n}
        need(s['mounts'] == want, 'BASELINE_INCONSISTENT:VOLUME_MOUNTS:' + n)
    # Round 14: the environment-level facts, normalised (absent list = [], absent value = None).
    # Round 16: the environment-level facts exactly as stated (null = not reported; lists sorted).
    env_facts = {'region': env['region'], 'workspaceName': env['project']['workspaceName'],
                 'isEphemeral': env['environment']['isEphemeral'],
                 'buckets': None if env['buckets'] is None else sorted([x['id'], x['name']] for x in env['buckets']),
                 'sharedVariableNames': None if env['sharedVariableNames'] is None
                 else sorted(env['sharedVariableNames'])}
    return {'project': dict(env['project']), 'environment': dict(env['environment']), 'captured_at': b['captured_at'],
            'services': services, 'volumes': volumes, 'env': env_facts}

def portal_empty(s, names=()):
    """D01, one rule (round 17): a service of the export model with no source, variables (after secret-provision: exactly
    the writer's own `names`, which it writes to the empty portal), domains, TCP proxies, mounts or deployment; each platform setting present is Railway's default; the build block is absent or Railway's default."""
    return (not s['source'] and s['variableNames'] == sorted(names) and s['tcpProxies'] == [] and not any(s['domains'].values())
            and not s['mounts'] and s['latestDeployment'] is None and s['build'] in ({}, DEFAULT_BUILD)
            and all(k in PLATFORM_DEFAULTS and v == PLATFORM_DEFAULTS[k] for k, v in s['deploy'].items()))

def check_baseline(b, kind='sitting', topology=None, portal_names=(), staged=None):
    """Round 12 (path A): both kinds are production with all 12 services and 7 volumes (ALL_SERVICES, ALL_VOLUMES).
    kind 'sitting': production before sitting 1 continues (no owner start command, D03; an admin role's start command
    absent or exactly the plan's); kind 'admission' (round 10): production after sitting 1 (each admin role runs
    exactly the plan's start command). Same closed schema and values for both. Round 12: every check reads the ONE export model (export_model), and the
    expectations come from the plan (plan_expect over topology_plan.json; the runner passes the bytes it pinned).
    staged (round 18; only begin of secret-commit gives it): the 'service.NAME' strings that may be listed in
    stagedChanges; in the model they are then variableNames too, and stagedChanges keeps the export's own list.
    Returns the model."""
    need(kind in KINDS, 'KIND')
    expect = plan_expect(topology)
    need(type(b) is dict and type(b.get('environment')) is dict and type(b.get('services')) is list, 'BASELINE_SCHEMA')
    check_baseline_shape(b, expect, staged)
    env = b['environment']
    need(env['project'].get('name') == 'zbm-zbc' and env['environment'].get('name') == 'production', 'TARGET_NAMES')
    need(uuid_ok(env['project'].get('id')) and uuid_ok(env['environment'].get('id')), 'TARGET_IDS')
    need(all(uuid_ok(s['service']['id']) for s in b['services']), 'SERVICE_IDS')
    need(all(uuid_ok(v['id']) for v in env['volumes']), 'BASELINE_SCHEMA')
    model = export_model(b)
    services, volumes = model['services'], model['volumes']
    need(sorted(services) == sorted(KIND_SERVICES[kind]), 'EXISTING_SERVICE_SET')
    if staged is None:
        need(all(s['stagedChanges'] == [] for s in services.values()), 'STAGED_CHANGES_PRESENT')
    else:
        # Round 18: the writer's names are committed as one staged change (D04): all of them are staged, or none is.
        have = {n + '.' + x for n, s in services.items() for x in s['stagedChanges']}
        live = {n + '.' + x for n, s in services.items() for x in s['variableNames']}
        # Round 25 (rt-inquisitor INQ-3): most values of the writer were generated by it: nobody has them, so nobody can stage them again.
        gone = sorted(set(staged) - have)
        if have and gone:
            raise with_lines(Refused('STAGED_INCOMPLETE:' + credential_plan.shortened(','.join(gone), 200)), [
                {'live_already': [x for x in gone if x in live], 'neither_staged_nor_live': [x for x in gone if x not in live], 'how': STAGED_PARTLY_HOW}])
    for s in services.values():
        s['variableNames'] = sorted(set(s['variableNames']) | set(s['stagedChanges']))
    need(all(v['stagedChangeCount'] == 0 for v in volumes.values()), 'STAGED_VOLUME_CHANGES')
    for name, s in services.items():
        start = s['deploy'].get('startCommand')
        # D03: an inherited start command would survive the image switch; stop instead.
        if kind == 'sitting' and name in OWNERS:
            need('startCommand' not in s['deploy'], 'OWNER_START_COMMAND_PRESENT:' + name)
        # Round 12 (B2): after sitting 1 the admin roles run exactly the plan's start command. Round 13 (rt-inquisitor
        # claim-falsified:1050, rt-labyrinth substitution-accepted:513): before it, absent or exactly the plan's.
        if name in expect['start_command']:
            need(start == expect['start_command'][name] or (kind == 'sitting' and start is None),
                 'START_COMMAND_NOT_PLAN:' + name)
        need(start not in expect['start_command'].values() or expect['start_command'].get(name) == start,
             'START_COMMAND_NOT_PLAN:' + name)
    # Exactly one volume per owner: a second volume mounted on an owner must not silently replace the first.
    need(sorted(volumes) == sorted(KIND_VOLUMES[kind]), 'VOLUME_OWNERS')
    for name, v in volumes.items():
        need(v['region'] == 'us-west2' and v['sizeMB'] == 5000 and v['mountPath'] == expect['mount'][name],
             'VOLUME_FACTS:' + name)
    # Round 17 (class C, "check early"; rt-inquisitor p_portal_late): the portal is EMPTY (D01) in EVERY export of a
    # sitting run, so a non-empty one refuses at freeze and at baseline, not first after production-branch-repoint.
    need(kind == 'admission' or portal_empty(services['client-portal'], portal_names), 'BASELINE_PORTAL_NOT_EMPTY')
    return model

def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, 'BASELINE_DUPLICATE_KEY')
        out[k] = v
    return out

def _no_constants(name):
    raise Refused('BASELINE_NON_FINITE_NUMBER')

def decode_baseline(raw):
    need(type(raw) is str and len(raw) <= BASELINE_LIMIT, 'BASELINE_TOO_LARGE')
    try:
        b = json.loads(raw, object_pairs_hook=_no_dupes, parse_constant=_no_constants)
    except (ValueError, RecursionError) as e:
        if isinstance(e, Refused):
            raise
        no = Refused('BASELINE_MALFORMED')
        no.more = BYTE_ORDER_MARK if raw.startswith('\ufeff') else ()
        raise no from None
    need(type(b) is dict, 'BASELINE_SCHEMA')
    return b

def read_inputs():
    """Round 8 (rt-splitsecond toctou-window:441): every gate5 input file read ONCE, as bytes; the plan's phases,
    its decisions and its input_sha256 pins are all derived from these same bytes."""
    out = {}
    for n in INPUTS:
        with open(ROOT / n, 'rb') as f:
            out[n] = f.read()
    return out

def freeze(baseline_raw, reviewed_head=None, inputs=None, kind='sitting', sitting1=None):
    """reviewed_head (round 6): the exact lane head the review approved (40 hex); pinned in the plan as
    reviewed_head_commit, and the merge step accepts only that commit. Round 8: the CLI (main) refuses
    REVIEWED_HEAD_REQUIRED without it, and the sitting runner refuses an unpinned plan before its first production
    write (see sitting_runner.plan_pinned). inputs (round 8): the gate5 files' bytes, read once (read_inputs).
    kind (round 10): 'sitting' or 'admission' (see KINDS); an admission plan has no reviewed head. sitting1 (round 19): of an
    admission plan, a function of its target: {binding, end_state} of the verified sitting-1 run
    (sitting_runner.sitting1_for_plan), pinned in the plan; production is compared with that end state, not with itself."""
    need(kind in KINDS, 'KIND')
    need(kind == 'sitting' or reviewed_head is None, 'REVIEWED_HEAD_NOT_FOR_ADMISSION')
    need(reviewed_head is None or (type(reviewed_head) is str and COMMIT.fullmatch(reviewed_head) is not None),
         'REVIEWED_HEAD_COMMIT')
    inputs = read_inputs() if inputs is None else inputs
    need(type(inputs) is dict and set(inputs) == set(INPUTS) and all(type(v) is bytes for v in inputs.values()),
         'INPUTS')
    b = decode_baseline(baseline_raw)
    check_plan_values(b, 'BASELINE')
    for step in credential_plan.WITNESS if kind == 'sitting' else ():  # round 28: a plan made after a one-time step would take its trace for what always stood there
        shown = credential_plan.witness_in(b, step)
        if shown is not None:
            raise with_lines(Refused('THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT:' + step), [
                {'this_export_shows': shown, 'what_it_means': 'only ' + step + ' puts it there. It was started on this production already and must not start again: no new sitting can be planned from here',
                 'how': 'change nothing on Railway and contact the coordinator (his page: docs/deploy/gate5-coordinator-page.md)'}])
    model = check_baseline(b, kind, json.loads(inputs['topology_plan.json'].decode('utf-8')))
    if kind == 'sitting':  # round 23: what this export shows, the run knows from its first step on
        ld = next(s['latestDeployment'] for s in b['services'] if s['service']['name'] == 'compliance')
        no = compliance_unfit(ld, freezing=True)
        if no is not None:
            e = Refused('COMPLIANCE_HAS_NOT_ENDED_ITS_START:' + ld['status'] + ':WAIT_AND_EXPORT_AGAIN' if no[0] == 'wait' else
                        'COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN' if no[0] == 'runs' else
                        'COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:' + ld['status'] + ':LOOK_AT_ITS_LOG')
            e.more = no[1]
            raise e
    env = model
    ids = {n: s['id'] for n, s in model['services'].items()}
    # Round 4: each owner volume is attached to that owner's service id (mountedOn.serviceId), not only by name
    # (round 12: export_model refuses VOLUME_ATTACHMENT).
    vols = {n: v['raw'] for n, v in model['volumes'].items()}
    fill = {'<production-project-id>': env['project']['id'], '<production-environment-id>': env['environment']['id'],
            **{f'<service-id:{n}>': i for n, i in ids.items()},
            # Round 12 (path A): the adopted volumes' ids are known at freeze too.
            **{f'<volume-id:{n}>': model['volumes'][n]['id'] for n in NEW_VOLUMES}}
    text = json.dumps(phase_templates.templates(read_text=lambda name: inputs[name].decode('utf-8')), sort_keys=True)
    for slot, value in fill.items():
        text = text.replace(json.dumps(slot), json.dumps(value))
    plan = json.loads(text)
    remaining = sorted(set(re.findall(r'<[^<>"]+>', text)))
    allowed = {f'<service-id:{n}>' for n in NEW} | {f'<volume-id:{n}>' for n in ('compliance', 'coordinator', 'observer')} | {
        '<approved-first-due-unix-seconds>', '<approved-public-portal-digest>', '<Railway-returned-portal-domain>'}
    need(set(remaining) <= allowed, 'UNEXPECTED_SLOT')
    # Round 9 (rt-gremlin validation-inconsistent:499): the runner's own strict parser and rules, plus the id grammar
    # its decisions step applies: a decisions file the runner would refuse is never frozen.
    decisions = parse_decisions(inputs['open_decisions.json'])
    decision_rows = check_decision_ids(check_decisions(decisions))
    preserve = {}
    raw_source = {x['service']['name']: x['config'].get('source') for x in b['services']}
    raw_mounts = {x['service']['name']: x['config'].get('volumeMounts') or {} for x in b['services']}
    for name, s in sorted(model['services'].items()):
        mounts = raw_mounts[name]
        source = s['source']
        preserve[name] = {
            'variableNames': s['variableNames'], 'domains': s['domains'], 'tcpProxies': s['tcpProxies'],
            'deploy': s['deploy'],  # round 13: every deploy setting pinned (None == absent)
            'state': s['state'], 'build': s['build'],  # round 14-16
            'volume': vols.get(name), 'source': raw_source[name],
            # D07: what each service deploys from, compared again at the baseline step. Auto-deploy is not
            # observable here; the production branch replaces the old 'auto-deploy off' assumption.
            'source_repo': source.get('repo'), 'source_branch': source.get('branch'),
            'source_image': source.get('image'),
            # Round 16: an export carries no backup schedules (the connector never shows them): always UNKNOWN.
            'schedule_observation': 'UNKNOWN_NOT_EMPTY',
            'restart_policy_observation': s['deploy'].get('restartPolicyType') or 'UNKNOWN'}
    if kind == 'admission':
        need(sitting1 is not None, 'SITTING1_REQUIRED')
        target = {'project_id': env['project']['id'], 'environment_id': env['environment']['id'], 'services': ids,
                  'volumes': {n: v['id'] for n, v in vols.items()}}
        # Round 10: the admission run checks a fresh baseline against this one and runs no phase: no phases.
        return dict(
            schema='gate5-frozen-plan-v1', status='HOLD', executable=False, provider_calls=0, kind='admission',
            baseline_sha256=sha(baseline_raw.encode()), baseline_captured_at=b['captured_at'],
            input_sha256={n: sha(inputs[n]) for n in INPUTS},
            target=target, sitting1=sitting1(target), seen_at_freeze=seen_at_freeze(b),
            open_decisions=[d['id'] for d in decision_rows if d['status'] != 'RESOLVED'],
            preserve=preserve, preserve_env=model['env'], reviewed_head_commit=None)
    return dict(
        schema='gate5-frozen-plan-v1', status='HOLD', executable=False, provider_calls=0, kind='sitting',
        baseline_sha256=sha(baseline_raw.encode()), baseline_captured_at=b['captured_at'],
        input_sha256={n: sha(inputs[n]) for n in INPUTS},
        # The exact target the sitting must act on; the runner binds the run to it and compares the baseline to it.
        target={'project_id': env['project']['id'], 'environment_id': env['environment']['id'], 'services': ids,
                'volumes': {n: v['id'] for n, v in vols.items()}},
        seen_at_freeze=seen_at_freeze(b),
        open_decisions=[d['id'] for d in decision_rows if d['status'] != 'RESOLVED'],
        remaining_slots=remaining, preserve=preserve, preserve_env=model['env'],
        untouched_services=sorted(set(EXISTING) - set(OWNERS)),
        production_branch=plan['production_branch'], reviewed_head_commit=reviewed_head,
        phases=retire_phases(adopt_phases(plan['phases']), model), prerequisites=plan['prerequisites'], commit_rule=plan['commit_rule'],
        preservation=plan['preservation'], approved_decisions=plan['approved_decisions'])

# Round 25 (rt-counterfeit CF1, rt-revenant REV-2/3, rt-gremlin GREMLIN-2): what a latest deployment of Compliance means at every reading of an export, by the word Railway shows and the place
# in the run. ONE table, used by the freeze and by every export of a run (sitting_runner.compliance_may_be_known); a word that is not in it is no word of Railway's (DEPLOYMENT_STATUSES).
#   log: it may be known only if its log ends at config.load. CRASHED says by itself that a process of ours ran and ended: only another place in the file speaks against it. never: the guard
#   takes no row with this word, whatever its log says. runs: it is up, so it went past config.load. wait: not decided yet. fine: no guard is asked for this deployment any more.
COMPLIANCE_PLACES = ('before the commissioning', 'before its owner activation', 'from its owner activation on')
COMPLIANCE_STATE = {
    'CRASHED': ('ended', 'fine', 'fine'), 'FAILED': ('log', 'fine', 'fine'), 'REMOVED': ('log', 'fine', 'fine'),
    'SKIPPED': ('never', 'fine', 'fine'), 'NEEDS_APPROVAL': ('never', 'fine', 'fine'),
    'SUCCESS': ('runs', 'runs', 'fine'), 'SLEEPING': ('runs', 'runs', 'fine'),
    'BUILDING': ('wait', 'wait', 'wait'), 'DEPLOYING': ('wait', 'wait', 'wait'), 'INITIALIZING': ('wait', 'wait', 'wait'),
    'QUEUED': ('wait', 'wait', 'wait'), 'WAITING': ('wait', 'wait', 'wait'), 'REMOVING': ('wait', 'wait', 'wait')}

def place_shown(ends):
    """What a file says of the place where a log ended, for a screen. Round 27 (rt-gremlin GREMLIN-2): only the accepted word; a log line that was pasted there can hold a login."""
    return ends if ends in (None, 'config.load') else 'a text of %d characters that is not shown' % len(ends)

def compliance_unfit(ld, place=COMPLIANCE_PLACES[0], freezing=False):
    """None, or ('wait', 'runs' or 'place', lines): why this latest deployment of Compliance is not to be made known here (COMPLIANCE_STATE). Round 23 (after N15): the guard needs a row for every deployment of
    Compliance the run knows, and the only one it takes says that it stopped at config.load: one no true row could be written for is made known by no file, not by the freeze either."""
    if ld is None:
        return None
    word, ends = ld['status'], ld.get('log_ends_at')
    means = COMPLIANCE_STATE[word][COMPLIANCE_PLACES.index(place)]
    if ends is not None and word in ('SUCCESS', 'SLEEPING') and means != 'runs':  # round 28 (rt-gremlin R27-GREMLIN-2): it is up, and its log has an end
        return 'both', [
            {'compliance_deployment': ld['id'], 'status': word, 'your_file_says_its_log_ends_at': place_shown(ends), 'how': 'Railway says that Compliance is up, and this file says that its log ended: only one can be right. Look at both on Railway '
             'again. It runs: leave log_ends_at out of the file and give the same command again. It does not run: change nothing on Railway and contact the coordinator'}]
    if means == 'fine' or (means == 'ended' and ends in (None, 'config.load')) or (means == 'log' and ends == 'config.load'):
        return None
    if means == 'wait':
        return 'wait', [
            {'wait_for': ['compliance'], 'how': 'Do not deploy Compliance again while it starts. Look at this deployment on Railway until its status '
             'changes no more: before routing it ends at config.load (CRASHED, by Railway\'s documents); from its owner activation on it stays SUCCESS. Then export again. It runs a ready image: '
             'that takes minutes, not hours (not measured for this project). Still the same status after 30 minutes: contact the coordinator'}]
    if means == 'runs':
        return 'runs', [
            {'compliance_deployment': ld['id'], 'status': word, 'how': 'Railway says that Compliance is up. Until its owner activation it must end at config.load by '
             'itself. Right after a deployment this word can stand there for a moment: look again after a few minutes, and export again when the status is CRASHED. It stays ' + word + ': '
             + ('do not freeze; ' if freezing else '') + 'do not stop, delete or deploy anything, and contact the coordinator: it may have written to its store'}]
    if means == 'never':
        return 'place', [
            {'compliance_deployment': ld['id'], 'your_file_says_its_log_ends_at': place_shown(ends), 'how': '' + word + ' is a deployment that Railway did not start: it cannot have ended at '
             'config.load, and no log_ends_at makes it right. Look on Railway why. ' + (
             'Then deploy Compliance once more before you freeze; it must end at config.load. The checklist says what to look at before that ("Days before the freeze: Compliance")' if freezing else
             'Then deploy Compliance once more, wait until it has ended at config.load, and export again. The same word again: contact the coordinator')}]
    if ends is not None and ends.strip().casefold() == 'past config.load':  # round 28 (rt-gremlin R27-GREMLIN-1): the fatal words come before how to write the good ones
        return 'place', [{'compliance_deployment': ld['id'], 'your_file_says': 'its log goes further than config.load', 'how': 'that must not be. Look at its log on Railway once more. It is so, or you are not sure: change nothing on Railway and '
                          'contact the coordinator. Only if you saw that the word was wrong: correct the file and give the same command again'}]
    return 'place', [
        {'compliance_deployment': ld['id'], 'your_file_says_its_log_ends_at': place_shown(ends), 'how': 'Open the log of this deployment on Railway. It ends at config.load: '
         'write "log_ends_at": "config.load" beside its status in latestDeployment, and give the file again. ' + (
         'It does not, or Railway shows its log no more: deploy Compliance once more before you freeze; it must end at config.load. The checklist says what to look at before that ("Days before the '
         'freeze: Compliance")' if freezing else 'There is no log of ours (its image was not pulled, it never started): deploy Compliance once more, wait until it has ended at config.load, and '
         'export again; in the guard the row of this one says stopped_at "never started". Its log ends anywhere else, or it fails again: contact the coordinator')}]

def with_lines(e, lines):
    e.more = lines
    return e

STAGED_PARTLY_HOW = ('stage nothing: only the writer has these values. First look whether the export lists every staged change. If the names under live_already are live on Railway, a part was committed '
                     'already: commit the rest of the staged changes, make the export again when nothing is staged any more, and give the same command with it. If a name is neither staged nor live: change '
                     'nothing and contact the coordinator')

def seen_at_freeze(b):
    """Round 22 (K4): {service: [deployment id, creation time]} the export showed: the run does not accept an older one later."""
    return {s['service']['name']: [s['latestDeployment']['id'], s['latestDeployment']['at']] for s in b['services'] if s['latestDeployment'] is not None}

ADOPT_PHASE = {'name': 'new-resources-adopt', 'operations': [],
               'gate': 'Path A (round 12/13): the 5 services and 3 volumes the first sitting created are ADOPTED: '
                       'create nothing, delete nothing, stage nothing; the runner checks a fresh export against the '
                       'plan (every id, attachment, mount, size, region; client-portal empty, D01)'}

def adopt_phases(phases):
    """Round 13 (rt-inquisitor claim-falsified:1052): the frozen sitting plan carries no create operation. The
    template's 'new-empty-resources' phase (its create_service/create_volume operations stay in phase_templates as the
    spec of what must exist) is replaced by the operation-less adopt phase."""
    need([p['name'] for p in phases].count('new-empty-resources') == 1, 'PLAN_TEMPLATE')
    return [ADOPT_PHASE if p['name'] == 'new-empty-resources' else p for p in phases]

# Round 14 (rt-counterfeit out-of-class:2091; brief item 2): ONE rule for a retired data-path variable, used by the
# frozen plan (delete operations) and by the runner (expected_after): a *_DATA_DIR / *_LOG_PATH name on a
# closed-configuration role that the phase does not set.
DATA_PATH_NAME = re.compile(r'[A-Z][A-Z0-9_]*(_DATA_DIR|_LOG_PATH)')

def phase_set_names(phase):
    """{service id or slot: set of names the phase's set_variables operations set}."""
    out = {}
    for o in phase['operations']:
        if o['tool'] == 'set_variables':
            out.setdefault(o['arguments']['serviceId'], set()).update(o['arguments']['variables'])
    return out

def retired_names(names, target_set):
    return sorted(n for n in names if DATA_PATH_NAME.fullmatch(n) and n not in target_set)

def retire_phases(phases, model):
    """Round 14: the frozen closed-configuration phase also deletes the retired names the baseline holds (today
    finance FINANCE_DATA_DIR), one staged delete_variables operation per service, so following the plan exactly
    converges."""
    out = []
    by_id = {s['id']: s for s in model['services'].values()}
    for p in phases:
        if p['name'] == 'closed-configuration':
            p = dict(p, operations=list(p['operations']))
            env_args = next(o['arguments'] for o in p['operations'] if o['tool'] == 'set_variables')
            for sid, target in sorted(phase_set_names(p).items()):
                gone = retired_names(by_id[sid]['variableNames'], target)
                if gone:
                    p['operations'].append({'tool': 'delete_variables', 'arguments': {
                        'projectId': env_args['projectId'], 'environmentId': env_args['environmentId'],
                        'serviceId': sid, 'names': gone, 'staged': True, 'skipDeploys': True}})
        out.append(p)
    return out

BYTE_ORDER_MARK = [{'how': 'the file begins with an invisible mark that some editors write (a byte order mark). Save it as plain UTF-8 text without it, change nothing else, and give the same command again'}]

def out_place(out):
    """Round 25 (rt-gremlin next_step): a slip in the output path is said as one, before any work (round 28: credential_plan.output_place, the one rule of the side programs)."""
    code = credential_plan.output_place(out, Path.home() / '.codex' / 'private')
    need(code is None, code)

def read_ordinary(path, limit, code):
    """The bytes of an ordinary file. Its kind and size are looked at BEFORE anything is read. A refusal begins with `code`; an OSError comes as it is."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode), code + '_NOT_A_REGULAR_FILE')
        need(st.st_size <= limit, code + '_TOO_LARGE')
        chunks, left = [], limit + 1
        while left > 0:
            chunk = os.read(fd, min(left, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk); left -= len(chunk)
        need(left > 0, code + '_TOO_LARGE')
        return b''.join(chunks)
    finally:
        os.close(fd)

def read_baseline(path):
    """Regular file only; size checked before reading; UTF-8."""
    try:
        return read_ordinary(path, BASELINE_LIMIT, 'BASELINE').decode('utf-8')
    except OSError:
        raise Refused('BASELINE_UNREADABLE') from None
    except UnicodeDecodeError:
        raise Refused('BASELINE_NOT_UTF8') from None

def rehearsed(frozen):
    """Round 18 (class A): a sitting plan is written only if every step of the sitting passes the runner's own rehearsal
    on it (sitting_runner.rehearse: in memory, nothing written, no key store). An admission plan has no step that cannot
    be undone and is not rehearsed."""
    if frozen['kind'] != 'sitting':
        return 'NOT_FOR_ADMISSION'
    sitting_runner = _sibling('sitting_runner')  # here, not at the top: the runner itself loads this module
    try:
        return sitting_runner.rehearse_at_freeze(frozen)
    except sitting_runner.Refused as e:
        raise Refused(str(e)) from None

def since_sitting1(raw, frozen):
    """Round 19: what an admission plan's baseline shows changed since sitting 1 (sitting_runner.changes_since): every change
    named by a RESOLVED decision, or a refusal that prints the entry to record; and every service runs. [] for a sitting plan."""
    if frozen['kind'] != 'admission':
        return []
    return _sibling('sitting_runner').since_sitting1(raw, frozen)

def write_once(out, data, prefix):
    """tmp (O_EXCL) + fsync + link: the file appears at its final path complete or not at all (a full disk leaves no torn file there), and link() never replaces an
    existing one (OUT_EXISTS). Then the directory is synced. Round 23: the plan's and the writer binding's (writer_binding.py)."""
    tmp = out.parent / (prefix + os.urandom(8).hex())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            credential_plan.to_disk(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, out)
        except FileExistsError:
            raise Refused('OUT_EXISTS') from None
    finally:
        os.unlink(tmp)
    dfd = os.open(out.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        credential_plan.to_disk(dfd)
    finally:
        os.close(dfd)

def main(argv=None):
    ap = credential_plan.Arguments(description=__doc__, allow_abbrev=False)
    ap.add_argument('baseline'); ap.add_argument('out')
    ap.add_argument('--reviewed-head', help='REQUIRED for --kind sitting: the 40-hex lane head the review approved '
                    '(pinned for the merge step); refused for --kind admission')
    ap.add_argument('--kind', choices=KINDS, default='sitting', help='sitting (default) or admission (round 10)')
    ap.add_argument('--sitting1', help='REQUIRED for --kind admission (round 19): the completed sitting-1 run directory')
    a = ap.parse_args(argv)
    out = Path(a.out)
    out_place(out)
    # Round 8 (rt-nemesis business-logic-abuse:693): an unpinned plan is never written (a refusal, so the exit is the
    # documented FREEZE_REFUSED / 2).
    need(a.kind == 'admission' or a.reviewed_head is not None, 'REVIEWED_HEAD_REQUIRED')
    need((a.sitting1 is not None) == (a.kind == 'admission'), 'SITTING1_REQUIRED' if a.kind == 'admission' else 'SITTING1_ONLY_FOR_ADMISSION')
    raw = read_baseline(a.baseline)
    try:
        frozen = freeze(raw, a.reviewed_head, kind=a.kind, sitting1=None if a.sitting1 is None else (
            lambda target: _sibling('sitting_runner').sitting1_for_plan(a.sitting1, target)))
        since = since_sitting1(raw, frozen)
    except Refused:
        raise
    except ValueError as e:  # the sitting runner's own Refused (it holds its own copy of this module)
        told = Refused(str(e))
        told.more = getattr(e, 'more', ())
        raise told from None
    check_plan_values(frozen, 'PLAN')
    data = (json.dumps(frozen, indent=1, sort_keys=True) + '\n').encode()
    rehearsal = rehearsed(frozen)
    need(not out.exists() and not out.is_symlink(), 'OUT_EXISTS')
    try:
        write_once(out, data, '.tmp-freeze-')
    except OSError as e:
        raise Refused('THIS_DISK_DID_NOT_TAKE_THE_PLAN' + credential_plan.disk_refused(e, out)) from None
    print(json.dumps({'status': frozen['status'], 'kind': frozen['kind'], 'plan_sha256': sha(data),
                      'phases': [p['name'] for p in frozen.get('phases', [])],
                      'remaining_slots': len(frozen.get('remaining_slots', [])),
                      'open_decisions': frozen['open_decisions'], 'rehearsal': rehearsal,
                      **({'since_sitting1': since} if frozen['kind'] == 'admission' else {})}))
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Refused as e:
        # Round 10 (B5; rt-gremlin malformed-input-accepted:547): escaped like the sitting runner's refusals (safe_text):
        # no newline, carriage return, escape or other non-printable character from a file reaches the terminal.
        for line in credential_plan.screen(str(e), getattr(e, 'more', ())):
            print(json.dumps(line), file=sys.stderr)
        print('FREEZE_REFUSED: ' + credential_plan.shortened(safe_text(e), 300), file=sys.stderr); raise SystemExit(2)
    except BaseException as e:  # noqa: BLE001 - no traceback paths
        for line in credential_plan.screen('PLAN_NOT_MADE', ()):
            print(json.dumps(line), file=sys.stderr)
        print('FREEZE_REFUSED: unexpected ' + type(e).__name__, file=sys.stderr); raise SystemExit(2)
