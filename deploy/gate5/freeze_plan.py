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
import argparse, datetime as dt, hashlib, importlib.util, json, math, os, re, stat, unicodedata  # noqa: E402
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

_sibling('credential_plan')
phase_templates = _sibling('phase_templates')

EXISTING = ('detection', 'finance', 'ledger', 'legal', 'orchestrator', 'seo', 'stripe-gateway')
OWNERS = ('finance', 'ledger', 'legal', 'seo')
NEW = ('backup-trigger', 'client-portal', 'compliance', 'coordinator', 'observer')
NEW_VOLUMES = ('compliance', 'coordinator', 'observer')
# Round 10 (two-sitting split, Andre approved 2026-12-21 20:28 PT): a plan is frozen for one run KIND. 'sitting':
# every step but admission, from the pre-sitting baseline (the 7 existing services). 'admission': the short admission
# run (baseline, decisions, capacity, admission), from a baseline of production AFTER sitting 1 (the 7 existing plus
# the 5 new services; the 4 owner volumes plus the 3 new ones). An admission plan pins its own inputs (the then-current
# open_decisions.json included) and carries no reviewed head (it has no merge step).
KINDS = ('sitting', 'admission')
KIND_SERVICES = {'sitting': EXISTING, 'admission': tuple(sorted(EXISTING + NEW))}
KIND_VOLUMES = {'sitting': OWNERS, 'admission': tuple(sorted(OWNERS + NEW_VOLUMES))}
# Code-owned list of EVERY .py, .json and .mjs file under deploy/gate5: the frozen plan pins each one's sha256 and
# the sitting runner's run manifest pins the same list. A file on disk that is not listed here refuses at the sitting.
# Round 4: EVERY entry under deploy/gate5 (documentation included); the runner enumerates the directory recursively
# and refuses any entry that is not one of these regular files (a directory such as __pycache__ included).
INPUTS = ('apply_plan.mjs', 'approved_decisions.json', 'binding_README.md', 'binding_proposal.py', 'binding_sdk.mjs',
          'capacity_profile.json', 'capacity_report.py', 'compliance_README.md', 'compliance_commission.py',
          'credential_plan.py', 'freeze_plan.py', 'open_decisions.json', 'phase_templates.py', 'project_assembly.mjs',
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
# config.deploy to restartPolicyType and startCommand (strings or null); config.build, latestDeployment, tracing
# and the service's environment to nothing (empty objects, or absent). Every variableNames entry must match the
# variable-name grammar. So no value (variable or other) has anywhere to go in a baseline.
TOP_KEYS = ({'captured_at', 'environment', 'services'}, {'schema', 'authority', 'limitations'})
ENV_KEYS = ({'project', 'environment', 'volumes'}, {'staged', 'region', 'services', 'buckets', 'sharedVariableNames'})
PROJECT_KEYS = ({'id', 'name'}, {'workspaceName'})
ENVIRONMENT_KEYS = ({'id', 'name'}, {'isEphemeral'})
VOLUME_KEYS = ({'id', 'mountedOn', 'region', 'sizeMB', 'stagedChangeCount'}, {'name', 'state'})
MOUNTED_KEYS = ({'serviceId', 'serviceName', 'mountPath'}, set())
SERVICE_KEYS = ({'service', 'config', 'variableNames', 'stagedChanges', 'domains', 'tcpProxies'},
                {'environment', 'staged', 'volumes', 'latestDeployment', 'tracing'})
SERVICE_ID_KEYS = ({'id', 'name'}, {'state'})
CONFIG_KEYS = (set(), {'source', 'build', 'deploy', 'volumeMounts'})
SOURCE_KEYS = (set(), {'repo', 'branch', 'image'})
OPEN_OBJECTS = ('environment', 'latestDeployment', 'tracing')  # closed to no keys (round 6)
DEPLOY_KEYS = (set(), {'restartPolicyType', 'startCommand'})
EMPTY_KEYS = (set(), set())

def closed(obj, keys, code='BASELINE_SCHEMA'):
    required, optional = keys
    need(type(obj) is dict and required <= set(obj), code)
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
DECISION_ROW_KEYS = (frozenset({'id', 'status', 'blocks'}), frozenset({'question', 'resolution', 'decided_by'}))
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
                raise Refused('DECISIONS_TEXT_CHARACTER:' + rid.encode('ascii', 'backslashreplace').decode()[:40])
            if type(v) is str and not decision_text_form_ok(v):
                rid = r.get('id') if type(r.get('id')) is str else '?'
                raise Refused('DECISIONS_TEXT_FORM:' + rid.encode('ascii', 'backslashreplace').decode()[:40] + ':' + k)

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
    for r in rows:
        need(type(r) is dict and required <= set(r) <= required | optional
             and type(r['id']) is str and 1 <= len(r['id']) <= DECISION_ID_MAX and r['status'] in DECISION_STATUSES
             and type(r['blocks']) is list
             and all(type(r[k]) is str and len(r[k]) <= DECISION_TEXT_MAX for k in optional if k in r),
             'DECISIONS_SCHEMA')
    check_decision_texts(obj)
    seen = set()
    for r in rows:
        need(r['id'] not in seen, 'DECISIONS_DUPLICATE_ID:' + r['id'][:40])
        seen.add(r['id'])
        need(all(type(b) is str and b in BLOCK_NAMES for b in r['blocks']) and len(set(r['blocks'])) == len(r['blocks']),
             'DECISIONS_BLOCKS_NOT_A_STEP:' + r['id'][:40])
        need(r['status'] not in LISTED_BLOCKERS or r['blocks'], 'DECISIONS_BLOCKS_EMPTY:' + r['id'][:40])
    return rows

def check_decision_ids(rows):
    """Round 9: every id follows the decision id grammar (Dnn-words). Applied by freeze and by the runner's decisions
    step (not by open_blockers, so an ad-hoc test row still reports what it blocks). Round 11: at most
    DECISION_ID_GRAMMAR_MAX characters and DECISION_ID_WORDS_MAX words after Dnn."""
    for r in rows:
        need(DECISION_ID.fullmatch(r['id']) is not None and len(r['id']) <= DECISION_ID_GRAMMAR_MAX
             and r['id'].count('-') <= DECISION_ID_WORDS_MAX, 'DECISIONS_ID:' + r['id'][:40])
    return rows

# Round 6b: every baseline VALUE has an exact type and an allowed set or grammar (third round on this: strict).
CANONICAL_INSTANT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})')
HOSTNAME = re.compile(r'(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+')
SERVICE_NAME = re.compile('[a-z][a-z0-9-]{0,63}')
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._'-]{0,63}")
STATE = re.compile('[A-Za-z_]{1,32}')
REPO_NAME = re.compile(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}')
BRANCH = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,127}')
IMAGE = re.compile(r'[a-z0-9][a-z0-9._/:@-]{0,254}')
LIMITATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ,.;:()_/-]{0,299}")  # no '=', '@', quotes (round 7: nor ') or braces
# Round 7: a non-owner service's startCommand (strings only) has the same plain grammar as a limitation; a real
# start command with '=', '@', quotes or braces refuses at freeze (fails closed: hand the founder the readback).
START_COMMAND = LIMITATION
RESTART_POLICIES = ('ON_FAILURE', 'ALWAYS', 'NEVER')
BACKUP_SCHEDULES = ('DAILY', 'WEEKLY', 'MONTHLY')
REGIONS = re.compile('[a-z]{2,10}-[a-z]{2,12}[0-9]{0,2}')

def _str(v, pattern):
    return type(v) is str and pattern.fullmatch(v) is not None

def _port(v):
    return type(v) is int and 1 <= v <= 65535

def check_baseline_values(b):
    """Round 6b: values of the closed schema (after check_baseline_shape's keys and container types)."""
    need(b.get('schema', 1) == 1 and type(b.get('schema', 1)) is int, 'BASELINE_VALUE:schema')
    need(_str(b['captured_at'], CANONICAL_INSTANT), 'CAPTURED_AT_NOT_CANONICAL')
    need('authority' not in b or _str(b['authority'], LABEL), 'BASELINE_VALUE:authority')
    need(type(b.get('limitations', [])) is list and all(_str(x, LIMITATION) for x in b.get('limitations', [])),
         'BASELINE_VALUE:limitations')
    env = b['environment']
    need(env.get('staged', False) is False, 'BASELINE_STAGED')
    need('region' not in env or _str(env['region'], REGIONS), 'BASELINE_VALUE:region')
    need(all(type(x) is dict and set(x) == {'id', 'name'} and uuid_ok(x['id']) and _str(x['name'], SERVICE_NAME)
             for x in env.get('services', [])), 'BASELINE_VALUE:environment.services')
    need(all(type(x) is dict and set(x) == {'id', 'name'} and uuid_ok(x['id']) and _str(x['name'], LABEL)
             for x in env.get('buckets', [])), 'BASELINE_VALUE:buckets')
    need(all(_str(n, VARIABLE_NAME) for n in env.get('sharedVariableNames', [])), 'BASELINE_VARIABLE_NAME')
    need('workspaceName' not in env['project'] or _str(env['project']['workspaceName'], LABEL),
         'BASELINE_VALUE:workspaceName')
    need(env['environment'].get('isEphemeral', False) is False, 'BASELINE_EPHEMERAL')
    for v in env['volumes']:
        need(_str(v.get('name', 'x'), LABEL) and _str(v.get('state', 'x'), STATE) and type(v['sizeMB']) is int
             and type(v['stagedChangeCount']) is int and _str(v['region'], REGIONS), 'BASELINE_VALUE:volume')
        m = v['mountedOn']
        need(uuid_ok(m['serviceId']) and _str(m['serviceName'], SERVICE_NAME) and m['mountPath'] == '/data',
             'BASELINE_VALUE:mountedOn')
    for s in b['services']:
        need(s.get('staged', False) is False, 'BASELINE_STAGED')
        need(_str(s['service']['name'], SERVICE_NAME) and _str(s['service'].get('state', 'x'), STATE),
             'BASELINE_VALUE:service')
        cfg = s['config']
        src = cfg.get('source') or {}
        need(all(type(src.get(k)) in (str, type(None)) for k in SOURCE_KEYS[1])
             and (src.get('repo') is None or _str(src['repo'], REPO_NAME))
             and (src.get('branch') is None or _str(src['branch'], BRANCH))
             and (src.get('image') is None or _str(src['image'], IMAGE)), 'BASELINE_VALUE:source')
        dep = cfg.get('deploy') or {}
        need(dep.get('restartPolicyType') in (None, *RESTART_POLICIES), 'BASELINE_VALUE:restartPolicyType')
        need(dep.get('startCommand') is None or _str(dep['startCommand'], START_COMMAND), 'BASELINE_VALUE:startCommand')
        for vid, m in (cfg.get('volumeMounts') or {}).items():
            need(uuid_ok(vid) and type(m) is dict and set(m) <= {'mountPath', 'backupSchedules'}
                 and m.get('mountPath') == '/data'
                 and (type(m.get('backupSchedules', [])) is list
                      and all(x in BACKUP_SCHEDULES for x in m.get('backupSchedules', []))),
                 'BASELINE_VALUE:volumeMounts')
        need(all(type(x) is dict and set(x) == {'id', 'mountPath'} and uuid_ok(x['id']) and x['mountPath'] == '/data'
                 for x in s.get('volumes', [])), 'BASELINE_VALUE:volumes')
        d = s['domains']
        need(set(d) == {'serviceDomains', 'customDomains'}
             and all(type(d[k]) is list and all(_str(h, HOSTNAME) for h in d[k]) for k in d), 'BASELINE_VALUE:domains')
        need(all(type(x) is dict and set(x) == {'domain', 'proxyPort', 'applicationPort'} and _str(x['domain'], HOSTNAME)
                 and _port(x['proxyPort']) and _port(x['applicationPort']) for x in s['tcpProxies']),
             'BASELINE_VALUE:tcpProxies')

def check_baseline_shape(b):
    """The closed schema above, with types, before any value is used (named refusals only, never a crash)."""
    closed(b, TOP_KEYS)
    env = closed(b['environment'], ENV_KEYS)
    closed(env['project'], PROJECT_KEYS)
    closed(env['environment'], ENVIRONMENT_KEYS)
    need(type(env['volumes']) is list and type(b['services']) is list, 'BASELINE_SCHEMA')
    for k in ('services', 'buckets', 'sharedVariableNames'):
        need(type(env.get(k, [])) is list, 'BASELINE_SCHEMA')
    need(all(type(n) is str for n in env.get('sharedVariableNames', [])), 'BASELINE_SCHEMA')
    for v in env['volumes']:
        closed(v, VOLUME_KEYS)
        m = closed(v['mountedOn'], MOUNTED_KEYS)
        need(all(type(m[k]) is str for k in MOUNTED_KEYS[0]), 'BASELINE_SCHEMA')
    for s in b['services']:
        closed(s, SERVICE_KEYS)
        closed(s['service'], SERVICE_ID_KEYS)
        need(type(s['service']['name']) is str, 'BASELINE_SCHEMA')
        cfg = closed(s['config'], CONFIG_KEYS)
        need(all(type(cfg.get(k)) in (dict, type(None)) for k in CONFIG_KEYS[1]), 'BASELINE_SCHEMA')
        closed(cfg.get('source') or {}, SOURCE_KEYS)
        need(all(type(x) is dict for x in (cfg.get('volumeMounts') or {}).values()), 'BASELINE_SCHEMA')
        need(all(type(s.get(k, {})) is dict for k in OPEN_OBJECTS) and type(s['domains']) is dict
             and type(s['tcpProxies']) is list and type(s.get('volumes', [])) is list, 'BASELINE_SCHEMA')
        for k in OPEN_OBJECTS:
            closed(s.get(k, {}), EMPTY_KEYS)
        closed(cfg.get('build') or {}, EMPTY_KEYS)
        dep = closed(cfg.get('deploy') or {}, DEPLOY_KEYS)
        need(all(type(v) in (str, type(None)) for v in dep.values()), 'BASELINE_SCHEMA')
        need(type(s['variableNames']) is list
             and all(type(n) is str and VARIABLE_NAME.fullmatch(n) for n in s['variableNames']),
             'BASELINE_VARIABLE_NAME')
    check_baseline_values(b)

def check_baseline(b, kind='sitting'):
    """kind 'sitting': the pre-sitting production (EXISTING services, OWNERS volumes, no owner start command, D03);
    kind 'admission' (round 10): production after sitting 1 (EXISTING + NEW services, OWNERS + NEW_VOLUMES volumes).
    Same closed schema and values for both."""
    need(kind in KINDS, 'KIND')
    need(type(b) is dict and type(b.get('environment')) is dict and type(b.get('services')) is list, 'BASELINE_SCHEMA')
    check_baseline_shape(b)
    try:
        captured = dt.datetime.fromisoformat(b['captured_at'].replace('Z', '+00:00'))
    except (KeyError, AttributeError, TypeError, ValueError):
        raise Refused('CAPTURED_AT') from None
    need(captured.tzinfo is not None, 'CAPTURED_AT')
    env = b['environment']
    need(type(env.get('project')) is dict and type(env.get('environment')) is dict
         and type(env.get('volumes')) is list, 'BASELINE_SCHEMA')
    need(env['project'].get('name') == 'zbm-zbc' and env['environment'].get('name') == 'production', 'TARGET_NAMES')
    need(uuid_ok(env['project'].get('id')) and uuid_ok(env['environment'].get('id')), 'TARGET_IDS')
    for s in b['services']:
        need(type(s) is dict and type(s.get('service')) is dict and type(s.get('config')) is dict
             and type(s.get('variableNames')) is list and all(type(n) is str for n in s['variableNames'])
             and type(s.get('stagedChanges')) is list and type(s['config'].get('deploy') or {}) is dict
             and type(s['config'].get('source') or {}) is dict and type(s['config'].get('volumeMounts') or {}) is dict,
             'BASELINE_SCHEMA')
        need(uuid_ok(s['service'].get('id')), 'SERVICE_IDS')
    need(all(type(s['service'].get('name')) is str for s in b['services']), 'BASELINE_SCHEMA')
    names = sorted(s['service']['name'] for s in b['services'])
    need(names == sorted(KIND_SERVICES[kind]), 'EXISTING_SERVICE_SET')
    need(all(s['stagedChanges'] == [] for s in b['services']), 'STAGED_CHANGES_PRESENT')
    need(all(type(v) is dict and type(v.get('mountedOn')) is dict and uuid_ok(v.get('id')) for v in env['volumes']),
         'BASELINE_SCHEMA')
    need(all(v.get('stagedChangeCount') == 0 and type(v.get('stagedChangeCount')) is int for v in env['volumes']),
         'STAGED_VOLUME_CHANGES')
    for s in b['services']:
        # D03: an inherited start command would survive the image switch; stop instead.
        if kind == 'sitting' and s['service']['name'] in OWNERS:
            need('startCommand' not in (s['config'].get('deploy') or {}), 'OWNER_START_COMMAND_PRESENT:' + s['service']['name'])
    owners = [v['mountedOn'].get('serviceName') for v in env['volumes']]
    # Exactly one volume per owner: a second volume mounted on an owner must not silently replace the first.
    need(len(owners) == len(set(owners)) and sorted(owners) == sorted(KIND_VOLUMES[kind]), 'VOLUME_OWNERS')
    vols = {v['mountedOn']['serviceName']: v for v in env['volumes']}
    need(len({v['id'] for v in env['volumes']}) == len(env['volumes']), 'VOLUME_IDS')
    for name, v in vols.items():
        need(v.get('region') == 'us-west2' and v.get('sizeMB') == 5000 and type(v.get('sizeMB')) is int
             and v['mountedOn'].get('mountPath') == '/data', 'VOLUME_FACTS:' + name)
    return vols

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
        raise Refused('BASELINE_MALFORMED') from None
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

def freeze(baseline_raw, reviewed_head=None, inputs=None, kind='sitting'):
    """reviewed_head (round 6): the exact lane head the review approved (40 hex); pinned in the plan as
    reviewed_head_commit, and the merge step accepts only that commit. Round 8: the CLI (main) refuses
    REVIEWED_HEAD_REQUIRED without it, and the sitting runner refuses an unpinned plan before its first production
    write (see sitting_runner.plan_pinned). inputs (round 8): the gate5 files' bytes, read once (read_inputs).
    kind (round 10): 'sitting' or 'admission' (see KINDS); an admission plan has no reviewed head."""
    need(kind in KINDS, 'KIND')
    need(kind == 'sitting' or reviewed_head is None, 'REVIEWED_HEAD_NOT_FOR_ADMISSION')
    need(reviewed_head is None or (type(reviewed_head) is str and COMMIT.fullmatch(reviewed_head) is not None),
         'REVIEWED_HEAD_COMMIT')
    inputs = read_inputs() if inputs is None else inputs
    need(type(inputs) is dict and set(inputs) == set(INPUTS) and all(type(v) is bytes for v in inputs.values()),
         'INPUTS')
    b = decode_baseline(baseline_raw)
    check_plan_values(b, 'BASELINE')
    vols = check_baseline(b, kind)
    env = b['environment']
    ids = {s['service']['name']: s['service']['id'] for s in b['services']}
    need(all(uuid_ok(i) for i in ids.values()) and len(set(ids.values())) == len(ids), 'SERVICE_IDS')
    # Round 4: each owner volume is attached to that owner's service id (mountedOn.serviceId), not only by name.
    need(all(v['mountedOn'].get('serviceId') == ids.get(name) for name, v in vols.items()), 'VOLUME_ATTACHMENT')
    fill = {'<production-project-id>': env['project']['id'], '<production-environment-id>': env['environment']['id'],
            **{f'<service-id:{n}>': i for n, i in ids.items()}}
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
    for s in b['services']:
        name = s['service']['name']
        mounts = s['config'].get('volumeMounts') or {}
        source = s['config'].get('source') or {}
        preserve[name] = {
            'variableNames': sorted(s['variableNames']), 'domains': s['domains'], 'tcpProxies': s['tcpProxies'],
            'volume': vols.get(name), 'source': s['config'].get('source'),
            # D07: what each service deploys from, compared again at the baseline step. Auto-deploy is not
            # observable here; the production branch replaces the old 'auto-deploy off' assumption.
            'source_repo': source.get('repo'), 'source_branch': source.get('branch'),
            'source_image': source.get('image'),
            'schedule_observation': 'EXPOSED' if any('backupSchedules' in m for m in mounts.values()) else 'UNKNOWN_NOT_EMPTY',
            'restart_policy_observation': (s['config'].get('deploy') or {}).get('restartPolicyType') or 'UNKNOWN'}
    if kind == 'admission':
        # Round 10: the admission run checks a fresh baseline against this one and runs no phase: no phases.
        return dict(
            schema='gate5-frozen-plan-v1', status='HOLD', executable=False, provider_calls=0, kind='admission',
            baseline_sha256=sha(baseline_raw.encode()), baseline_captured_at=b['captured_at'],
            input_sha256={n: sha(inputs[n]) for n in INPUTS},
            target={'project_id': env['project']['id'], 'environment_id': env['environment']['id'], 'services': ids,
                    'volumes': {n: v['id'] for n, v in vols.items()}},
            open_decisions=[d['id'] for d in decision_rows if d['status'] != 'RESOLVED'],
            preserve=preserve, reviewed_head_commit=None)
    return dict(
        schema='gate5-frozen-plan-v1', status='HOLD', executable=False, provider_calls=0, kind='sitting',
        baseline_sha256=sha(baseline_raw.encode()), baseline_captured_at=b['captured_at'],
        input_sha256={n: sha(inputs[n]) for n in INPUTS},
        # The exact target the sitting must act on; the runner binds the run to it and compares the baseline to it.
        target={'project_id': env['project']['id'], 'environment_id': env['environment']['id'], 'services': ids,
                'volumes': {n: v['id'] for n, v in vols.items()}},
        open_decisions=[d['id'] for d in decision_rows if d['status'] != 'RESOLVED'],
        remaining_slots=remaining, preserve=preserve, untouched_services=sorted(set(EXISTING) - set(OWNERS)),
        production_branch=plan['production_branch'], reviewed_head_commit=reviewed_head,
        phases=plan['phases'], prerequisites=plan['prerequisites'], commit_rule=plan['commit_rule'],
        preservation=plan['preservation'], approved_decisions=plan['approved_decisions'])

def read_baseline(path):
    """Regular file only; size checked before reading; UTF-8."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    except OSError:
        raise Refused('BASELINE_UNREADABLE') from None
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_size <= BASELINE_LIMIT, 'BASELINE_TOO_LARGE')
        chunks, left = [], BASELINE_LIMIT + 1
        while left > 0:
            chunk = os.read(fd, min(left, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk); left -= len(chunk)
        data = b''.join(chunks)
        need(len(data) <= BASELINE_LIMIT, 'BASELINE_TOO_LARGE')
    finally:
        os.close(fd)
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused('BASELINE_NOT_UTF8') from None

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument('baseline'); ap.add_argument('out')
    ap.add_argument('--reviewed-head', help='REQUIRED for --kind sitting: the 40-hex lane head the review approved '
                    '(pinned for the merge step); refused for --kind admission')
    ap.add_argument('--kind', choices=KINDS, default='sitting', help='sitting (default) or admission (round 10)')
    a = ap.parse_args(argv)
    out = Path(a.out)
    need(out.is_absolute() and str(out.resolve()).startswith(str(Path.home() / '.codex' / 'private') + '/'), 'OUT_MUST_BE_PRIVATE')
    # Round 8 (rt-nemesis business-logic-abuse:693): an unpinned plan is never written (a refusal, so the exit is the
    # documented FREEZE_REFUSED / 2).
    need(a.kind == 'admission' or a.reviewed_head is not None, 'REVIEWED_HEAD_REQUIRED')
    frozen = freeze(read_baseline(a.baseline), a.reviewed_head, kind=a.kind)
    check_plan_values(frozen, 'PLAN')
    data = (json.dumps(frozen, indent=1, sort_keys=True) + '\n').encode()
    need(not out.exists() and not out.is_symlink(), 'OUT_EXISTS')
    # tmp (O_EXCL) + fsync + link: the plan appears at its final path complete or not at all (a full disk leaves no
    # torn plan there), and link() never replaces an existing file.
    tmp = out.parent / ('.tmp-freeze-' + os.urandom(8).hex())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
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
        os.fsync(dfd)
    finally:
        os.close(dfd)
    print(json.dumps({'status': frozen['status'], 'kind': frozen['kind'], 'plan_sha256': sha(data),
                      'phases': [p['name'] for p in frozen.get('phases', [])],
                      'remaining_slots': len(frozen.get('remaining_slots', [])),
                      'open_decisions': frozen['open_decisions']}))
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Refused as e:
        # Round 10 (B5; rt-gremlin malformed-input-accepted:547): escaped like the sitting runner's refusals (safe_text):
        # no newline, carriage return, escape or other non-printable character from a file reaches the terminal.
        print('FREEZE_REFUSED: ' + safe_text(e)[:300], file=sys.stderr); raise SystemExit(2)
    except BaseException as e:  # noqa: BLE001 - no traceback paths
        print('FREEZE_REFUSED: unexpected ' + type(e).__name__, file=sys.stderr); raise SystemExit(2)
