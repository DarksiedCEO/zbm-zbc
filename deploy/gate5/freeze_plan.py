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
# Round 8 (REDESIGN; rt-puppeteer model-output-as-authority:224, rt-gremlin/rt-inquisitor/rt-puppeteer quote rules):
# free-text quote matching against note files is GONE. The only source of founder authority is an append-only
# JSON-lines ledger written only by the coordinator after Andre confirms. Each line is one JSON object, exactly
#   {"id": "FA-YYYYMMDD-HHMM-n", "at": "<canonical instant>", "quote": "<Andre verbatim>",
#    "covers": ["D01-...", ...], "channel": "voice" | "text"}
# A RESOLVED decision's founder_approval is a non-empty list of {"ledger_id": "<id>"} (one entry per approval; D07
# has two). Each named entry must exist in the ledger and list this decision id in `covers`. Nothing else counts:
# no quote, date or source in open_decisions.json is read. The ledger parses strictly or refuses as a whole
# (see parse_founder_ledger). Where the ledger file is absent (e.g. on the sitting Mac), the check is skipped and the
# runner's decisions note says so (documented residual, unchanged from round 5).
FOUNDER_LEDGER = '/home/claude/notes/founder-approvals.jsonl'
FOUNDER_LEDGER_LIMIT = 1_000_000
FOUNDER_LEDGER_LINES = 10_000
FA_ID = re.compile('FA-([0-9]{8})-([0-9]{4})-([1-9][0-9]{0,3})')
DECISION_ID = re.compile('D[0-9]{2}-[a-z0-9]+(?:-[a-z0-9]+)*')
LEDGER_KEYS = frozenset({'id', 'at', 'quote', 'covers', 'channel'})
LEDGER_CHANNELS = ('voice', 'text')
APPROVAL_KEYS = frozenset({'ledger_id'})
DECISION_STATUSES = ('RESOLVED', 'DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED', 'RECOMMENDED', 'OPEN')
QUOTE_MIN = 12
QUOTE_MAX = 4000
# An approval is dated on or after the start of this work and never in the future.
APPROVAL_EARLIEST = dt.datetime(2026, 7, 1, tzinfo=dt.timezone.utc)

def _words(text):
    return ' '.join(text.split())

def _ledger_pairs(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, 'FOUNDER_LEDGER_DUPLICATE_KEY')
        out[k] = v
    return out

def _ledger_constant(name):
    raise Refused('FOUNDER_LEDGER_NON_FINITE_NUMBER')

def ledger_instant(v, now=None):
    """`at`: the canonical instant grammar (YYYY-MM-DDTHH:MM:SS[.f]Z or +HH:MM), a real date-time, between
    APPROVAL_EARLIEST and now."""
    need(type(v) is str and CANONICAL_INSTANT.fullmatch(v) is not None, 'FOUNDER_LEDGER_AT')
    try:
        t = dt.datetime.fromisoformat(v.replace('Z', '+00:00'))
        ok = t.tzinfo is not None and APPROVAL_EARLIEST <= t <= (now or dt.datetime.now(dt.timezone.utc))
    except (ValueError, OverflowError):
        ok = False
    need(ok, 'FOUNDER_LEDGER_AT')
    return t

def parse_founder_ledger(data, now=None):
    """The ledger bytes -> {id: entry}. Strict as a whole (any refusal refuses every approval): at most
    FOUNDER_LEDGER_LIMIT bytes; UTF-8; lines end with LF only (no CR, the file ends with LF: a torn last line refuses);
    no empty line; no bad character (BAD_CHARS, every Cf, any other control) anywhere in a line, nor in a decoded
    string (a JSON escape such as \\u2028 included); each line one strict
    JSON object (duplicate keys and NaN/Infinity refuse) with exactly the keys id, at, quote, covers, channel; id
    FA-YYYYMMDD-HHMM-n whose date and hh:mm equal `at` as written; ids unique; `at` canonical and between
    2026-07-01 and now; quote a string of 12..4000 characters (whitespace collapsed); covers a non-empty list of
    distinct decision ids; channel voice or text."""
    need(type(data) is bytes and len(data) <= FOUNDER_LEDGER_LIMIT, 'FOUNDER_LEDGER_TOO_LARGE')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused('FOUNDER_LEDGER_NOT_UTF8') from None
    if not text:
        return {}
    need(text.endswith('\n'), 'FOUNDER_LEDGER_TORN_LAST_LINE')
    lines = text[:-1].split('\n')
    need(len(lines) <= FOUNDER_LEDGER_LINES, 'FOUNDER_LEDGER_TOO_LARGE')
    out = {}
    for line in lines:
        need(line != '', 'FOUNDER_LEDGER_EMPTY_LINE')
        need(not bad_text(line) and not any(c < ' ' for c in line), 'FOUNDER_LEDGER_BAD_CHARACTER')
        try:
            e = json.loads(line, object_pairs_hook=_ledger_pairs, parse_constant=_ledger_constant)
        except Refused:
            raise
        except (ValueError, RecursionError):
            raise Refused('FOUNDER_LEDGER_MALFORMED') from None
        need(type(e) is dict and set(e) == LEDGER_KEYS, 'FOUNDER_LEDGER_SCHEMA')
        m = FA_ID.fullmatch(e['id']) if type(e['id']) is str else None
        need(m is not None, 'FOUNDER_LEDGER_ID')
        need(e['id'] not in out, 'FOUNDER_LEDGER_DUPLICATE_ID')
        ledger_instant(e['at'], now)
        need(e['at'][:10].replace('-', '') == m.group(1) and e['at'][11:16].replace(':', '') == m.group(2),
             'FOUNDER_LEDGER_ID_NOT_AT')
        need(type(e['quote']) is str and QUOTE_MIN <= len(_words(e['quote'])) <= QUOTE_MAX, 'FOUNDER_LEDGER_QUOTE')
        covers = e['covers']
        need(type(covers) is list and covers and len(covers) == len(set(map(str, covers)))
             and all(type(x) is str and len(x) <= 80 and DECISION_ID.fullmatch(x) for x in covers),
             'FOUNDER_LEDGER_COVERS')
        need(e['channel'] in LEDGER_CHANNELS, 'FOUNDER_LEDGER_CHANNEL')
        # JSON escapes (\u2028, \u200b...) decode to characters the raw-line check never saw: checked again here.
        need(not any(bad_text(v) or any(c < ' ' for c in v) for v in (e['quote'], *covers)),
             'FOUNDER_LEDGER_BAD_CHARACTER')
        out[e['id']] = e
    return out

def load_founder_ledger(path=None, now=None):
    """The parsed ledger (see parse_founder_ledger), or None if the file is not present on this machine (the check
    is then skipped; documented residual). Read once: a regular file (not a symlink), size checked before reading."""
    path = FOUNDER_LEDGER if path is None else path
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    except FileNotFoundError:
        return None
    except OSError:
        raise Refused('FOUNDER_LEDGER_UNREADABLE') from None
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode), 'FOUNDER_LEDGER_UNREADABLE')
        need(st.st_size <= FOUNDER_LEDGER_LIMIT, 'FOUNDER_LEDGER_TOO_LARGE')
        chunks, left = [], FOUNDER_LEDGER_LIMIT + 1
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b); left -= len(b)
    except OSError:
        raise Refused('FOUNDER_LEDGER_UNREADABLE') from None
    finally:
        os.close(fd)
    return parse_founder_ledger(b''.join(chunks), now)

_READ_LEDGER = object()

def check_decisions_ledger(obj, ledger=_READ_LEDGER, now=None):
    """open_decisions.json: every entry well formed; every `blocks` entry a real step name or step prefix (round 6);
    every RESOLVED entry carries founder_approval, a non-empty list of distinct {"ledger_id": "FA-..."} (round 8).
    With the founder ledger present (read once here unless passed: a parsed ledger, or None for absent), every named entry must exist and list the
    decision id in `covers`. Returns (rows, ledger_checked). Refuses DECISIONS_SCHEMA,
    DECISIONS_BLOCKS_NOT_A_STEP:<id>, DECISIONS_FOUNDER_APPROVAL_MISSING:<id>,
    DECISIONS_FOUNDER_LEDGER_ID_UNKNOWN:<id>, DECISIONS_FOUNDER_LEDGER_NOT_COVERED:<id> or a FOUNDER_LEDGER_* refusal
    of the ledger as a whole."""
    rows = obj.get('decisions') if type(obj) is dict else None
    need(type(rows) is list and all(type(r) is dict and type(r.get('id')) is str and r.get('status') in DECISION_STATUSES
                                    and type(r.get('blocks')) is list for r in rows), 'DECISIONS_SCHEMA')
    for r in rows:
        need(all(type(b) is str and b in BLOCK_NAMES for b in r['blocks']), 'DECISIONS_BLOCKS_NOT_A_STEP:' + r['id'][:40])
    resolved = [r for r in rows if r['status'] == 'RESOLVED']
    for r in resolved:
        fa = r.get('founder_approval')
        need(type(fa) is list and fa and all(type(a) is dict and set(a) == APPROVAL_KEYS and type(a['ledger_id']) is str
                                             and FA_ID.fullmatch(a['ledger_id']) is not None for a in fa)
             and len({a['ledger_id'] for a in fa}) == len(fa), 'DECISIONS_FOUNDER_APPROVAL_MISSING:' + r['id'][:40])
    if ledger is _READ_LEDGER:
        ledger = load_founder_ledger(now=now)
    if ledger is not None:
        for r in resolved:
            for a in r['founder_approval']:
                entry = ledger.get(a['ledger_id'])
                need(entry is not None, 'DECISIONS_FOUNDER_LEDGER_ID_UNKNOWN:' + r['id'][:40])
                need(r['id'] in entry['covers'], 'DECISIONS_FOUNDER_LEDGER_NOT_COVERED:' + r['id'][:40])
    return rows, ledger is not None

def check_decisions(obj, ledger=_READ_LEDGER, now=None):
    """check_decisions_ledger without the ledger flag."""
    return check_decisions_ledger(obj, ledger, now)[0]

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

def check_baseline(b):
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
    need(names == sorted(EXISTING), 'EXISTING_SERVICE_SET')
    need(all(s['stagedChanges'] == [] for s in b['services']), 'STAGED_CHANGES_PRESENT')
    need(all(type(v) is dict and type(v.get('mountedOn')) is dict and uuid_ok(v.get('id')) for v in env['volumes']),
         'BASELINE_SCHEMA')
    need(all(v.get('stagedChangeCount') == 0 and type(v.get('stagedChangeCount')) is int for v in env['volumes']),
         'STAGED_VOLUME_CHANGES')
    for s in b['services']:
        # D03: an inherited start command would survive the image switch; stop instead.
        if s['service']['name'] in OWNERS:
            need('startCommand' not in (s['config'].get('deploy') or {}), 'OWNER_START_COMMAND_PRESENT:' + s['service']['name'])
    owners = [v['mountedOn'].get('serviceName') for v in env['volumes']]
    # Exactly one volume per owner: a second volume mounted on an owner must not silently replace the first.
    need(len(owners) == len(set(owners)) and sorted(owners) == sorted(OWNERS), 'VOLUME_OWNERS')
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

def freeze(baseline_raw, reviewed_head=None, inputs=None):
    """reviewed_head (round 6): the exact lane head the review approved (40 hex); pinned in the plan as
    reviewed_head_commit, and the merge step accepts only that commit. Round 8: the CLI (main) refuses
    REVIEWED_HEAD_REQUIRED without it, and the sitting runner refuses an unpinned plan before its first production
    write (see sitting_runner.plan_pinned). inputs (round 8): the gate5 files' bytes, read once (read_inputs)."""
    need(reviewed_head is None or (type(reviewed_head) is str and COMMIT.fullmatch(reviewed_head) is not None),
         'REVIEWED_HEAD_COMMIT')
    inputs = read_inputs() if inputs is None else inputs
    need(type(inputs) is dict and set(inputs) == set(INPUTS) and all(type(v) is bytes for v in inputs.values()),
         'INPUTS')
    b = decode_baseline(baseline_raw)
    check_plan_values(b, 'BASELINE')
    vols = check_baseline(b)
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
    decisions = json.loads(inputs['open_decisions.json'].decode('utf-8'))
    check_decisions(decisions)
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
    return dict(
        schema='gate5-frozen-plan-v1', status='HOLD', executable=False, provider_calls=0,
        baseline_sha256=sha(baseline_raw.encode()), baseline_captured_at=b['captured_at'],
        input_sha256={n: sha(inputs[n]) for n in INPUTS},
        # The exact target the sitting must act on; the runner binds the run to it and compares the baseline to it.
        target={'project_id': env['project']['id'], 'environment_id': env['environment']['id'], 'services': ids,
                'volumes': {n: v['id'] for n, v in vols.items()}},
        open_decisions=[d['id'] for d in decisions['decisions'] if d['status'] != 'RESOLVED'],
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
    ap.add_argument('--reviewed-head', help='REQUIRED: the 40-hex lane head the review approved (pinned for the merge '
                    'step)')
    a = ap.parse_args(argv)
    out = Path(a.out)
    need(out.is_absolute() and str(out.resolve()).startswith(str(Path.home() / '.codex' / 'private') + '/'), 'OUT_MUST_BE_PRIVATE')
    # Round 8 (rt-nemesis business-logic-abuse:693): an unpinned plan is never written (a refusal, so the exit is the
    # documented FREEZE_REFUSED / 2).
    need(a.reviewed_head is not None, 'REVIEWED_HEAD_REQUIRED')
    frozen = freeze(read_baseline(a.baseline), a.reviewed_head)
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
    print(json.dumps({'status': frozen['status'], 'plan_sha256': sha(data), 'phases': [p['name'] for p in frozen['phases']],
                      'remaining_slots': len(frozen['remaining_slots']), 'open_decisions': frozen['open_decisions'],
                      'founder_ledger': 'CHECKED' if os.path.lexists(FOUNDER_LEDGER) else 'ABSENT_CHECK_SKIPPED'}))
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Refused as e:
        print('FREEZE_REFUSED: ' + str(e), file=sys.stderr); raise SystemExit(2)
    except BaseException as e:  # noqa: BLE001 - no traceback paths
        print('FREEZE_REFUSED: unexpected ' + type(e).__name__, file=sys.stderr); raise SystemExit(2)
