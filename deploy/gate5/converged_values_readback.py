#!/usr/bin/env python3
"""Read-only readback for the closed-configuration close (round 14, brief item 2; rt-nemesis unowned-surface:1121,
rt-puppeteer exfil-channel:1121).

After the closed-configuration commit, run on the sitting Mac:

    python3 -I -B deploy/gate5/converged_values_readback.py --plan <frozen plan> --out ~/.codex/private/<file>.json

For each closed-configuration role, it reads the role's variables with the same CLI contract the writer uses
(`railway variable list --project <id> --environment <id> --service <id> --json`, through provision_operator.CLI: own
process group, capped output, `railway --version` must be 5.71.0). It keeps ONLY the names the frozen plan's
closed-configuration set_variables operations set, and refuses if any of those is a credential name. It writes
{captured_at, roles: {role: {name: value}}} to --out (a new file, 0600, under ~/.codex/private) and prints only a count.

Limit, stated plainly: the CLI contract lists every variable of a service. The values of the other variables (secrets
among them) pass through this process's memory and are dropped at once: never kept, printed or written. Whether
Railway CLI 5.71.0 can read one named variable instead is for the dry run.
"""
import sys
if __name__ == '__main__' and not (sys.flags.isolated and getattr(sys.flags, 'safe_path', False)
                                   and sys.flags.dont_write_bytecode):
    sys.stderr.write('STOP: LAUNCH_NOT_ISOLATED; run with python3 -I -B.\n')
    raise SystemExit(2)
import argparse  # noqa: E402
import datetime as dt  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
PRIVATE_ROOT = Path.home() / '.codex' / 'private'
PLAN_LIMIT = 4_000_000
SERVICE_SLOT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


class Refused(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise Refused(code)


def _load(name):
    """provision_operator and credential_plan by explicit path next to this file (never through sys.path)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, str(HERE / (name + '.py')))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)  # round 26 (rt-blackout BLACKOUT-7): never a half-loaded one
        raise
    return module


def plan_names(frozen):
    """{role: (service id, sorted names)} from the frozen plan's closed-configuration set_variables operations.
    Refuses CREDENTIAL_NAME_IN_PLAN if any of them is a credential name."""
    c = _load('credential_plan')
    need(type(frozen) is dict and frozen.get('schema') == 'gate5-frozen-plan-v1' and frozen.get('kind') == 'sitting',
         'PLAN')
    t = frozen.get('target')
    # Round 15 (rt-usurper confused-deputy:106, brief item 6): anchored like the writer: the plan's target must be the
    # writer's hard-coded AUTHORIZED_TARGET (project and environment); any other plan reads nothing.
    auth = _load('provision_operator').AUTHORIZED_TARGET
    need(type(t) is dict and t.get('project_id') == auth['project_id'] and t.get('environment_id') == auth['environment_id'],
         'NOT_THE_AUTHORIZED_TARGET')
    # Round 16 (rt-siphon amplification:94): the target is exactly the fixed 12 services (every service the writer's
    # credential plan names, as provision_operator.validate requires), so the reads are bounded by that set however
    # large a plan file is.
    roles = {s for s, _ in c.REQUIRED | set(c.URLS)}
    need(type(t.get('services')) is dict and set(t['services']) == roles, 'PLAN')
    need(all(type(i) is str and SERVICE_SLOT.fullmatch(i) for i in t['services'].values()), 'PLAN')
    by_id = {i: n for n, i in t['services'].items()}
    phase = [p for p in frozen.get('phases') or [] if p.get('name') == 'closed-configuration']
    need(len(phase) == 1, 'PLAN')
    out = {}
    for o in phase[0]['operations']:
        if o.get('tool') != 'set_variables':
            continue
        sid = o['arguments']['serviceId']
        need(sid in by_id, 'PLAN')
        out.setdefault(by_id[sid], (sid, set()))[1].update(o['arguments']['variables'])
    secret = {n for _, n in c.REQUIRED | set(c.URLS)}
    need(not any(n in secret for _, names in out.values() for n in names), 'CREDENTIAL_NAME_IN_PLAN')
    # Round 22 (rt-puppeteer K21): only names our own templates set in this phase are read. The plan is a file: a name in it that is not
    # ours reads nothing, and no refusal below can end in somebody else's word.
    ours = {}
    for o in next(p for p in _load('phase_templates').templates()['phases'] if p['name'] == 'closed-configuration')['operations']:
        if o['tool'] == 'set_variables':
            role = o['arguments']['serviceId'].removeprefix('<service-id:').removesuffix('>')
            ours.setdefault(role, set()).update(o['arguments']['variables'])
    for r, (_, names) in sorted(out.items()):
        for n in sorted(names - ours.get(r, set())):
            raise Refused('NAME_NOT_IN_OUR_PLAN:' + r + ':' + c.outside(n, 'FREEZE_AGAIN'))
    return {r: (sid, sorted(names)) for r, (sid, names) in sorted(out.items())}


def readback(frozen, read, now=None):
    """{captured_at, roles}: for each role, read(role) and keep only the plan's names (all must be present, as text).
    read(role) returns the service's variables (the CLI's JSON object), checked to be that service's."""
    t = frozen['target']
    plan = plan_names(frozen)  # refuses any plan not on the AUTHORIZED_TARGET before the first read
    auth = _load('provision_operator').AUTHORIZED_TARGET
    # Round 17 (rt-splitsecond readback_straddle): stamped BEFORE the first read, so every value was read at or after
    # captured_at: a readback that starts before the step's begin can never look later than it.
    captured = (now or dt.datetime.now(dt.timezone.utc)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    roles = {}
    for role, (sid, names) in plan.items():
        data = read(role)
        # Round 15: every identity the writer's checked_read checks (ids and names of project, environment, service).
        need(type(data) is dict and data.get('RAILWAY_SERVICE_ID') == sid and data.get('RAILWAY_SERVICE_NAME') == role
             and data.get('RAILWAY_PROJECT_ID') == t['project_id']
             and data.get('RAILWAY_ENVIRONMENT_ID') == t['environment_id']
             and data.get('RAILWAY_PROJECT_NAME') == auth['project_name']
             and data.get('RAILWAY_ENVIRONMENT_NAME') == auth['environment_name'], 'NOT_THE_PLAN_SERVICE:' + role)
        kept = {}
        for n in names:
            v = data.get(n)
            need(type(v) is str, 'VALUE_MISSING:' + role + '.' + n)
            kept[n] = v
        roles[role] = kept
        del data  # nothing else of the service is kept
    return {'captured_at': captured, 'roles': roles}


class ReadOnlyCLI:
    """provision_operator.CLI's hardened call for `variable list` only; no write method exists."""

    def __init__(self, frozen):
        op = _load('provision_operator')
        plan_names(frozen)  # round 15: the AUTHORIZED_TARGET anchor before any CLI object exists
        t = frozen['target']
        self._cli = op.CLI.__new__(op.CLI)  # the call transport without the writer binding's validation
        self._cli.binding = {'project_id': t['project_id'], 'environment_id': t['environment_id'],
                             'services': {n: {'id': i} for n, i in t['services'].items()}}
        self._cli.env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'USER', 'LANG', 'LC_ALL')}

    def version(self):
        try:
            self._cli.version()
        except ValueError as e:
            if not getattr(e, 'more', ()):
                raise
            no = Refused(str(e))  # round 28: both versions
            no.more = e.more
            raise no from None

    def read(self, role):
        return self._cli.read(role)


def write_private(path, obj):
    """Round 15 (rt-blackout partial-write-left:123, info): atomic and never overwriting. The JSON goes to a new temp
    file in the same directory (O_EXCL, 0600), fsync, then a hard link to the final name (refuses OUT_EXISTS if it
    exists), the temp name removed, the directory fsynced. A crash leaves no file at the final name or the complete
    one; never a torn file."""
    p = Path(path)
    root, parent = str(PRIVATE_ROOT.resolve()), str(p.parent.resolve()) if p.is_absolute() else ''
    need(parent == root or parent.startswith(root + '/'), 'OUT_MUST_BE_PRIVATE')
    data = json.dumps(obj, sort_keys=True).encode()
    tmp = p.parent / ('.tmp-converged-' + os.urandom(8).hex())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            _load('credential_plan').to_disk(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, p)
        except FileExistsError:
            raise Refused('OUT_EXISTS') from None
    finally:
        os.unlink(tmp)
    dfd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        _load('credential_plan').to_disk(dfd)
    finally:
        os.close(dfd)


def read_plan(path):
    """Round 16 (rt-siphon unbounded-input:170): a regular file, size checked by fstat, at most PLAN_LIMIT + 1 bytes
    read (a larger file refuses PLAN without being read whole)."""
    # Round 17 (rt-siphon :173): O_NONBLOCK, so a named pipe is refused by the file-type check instead of hanging.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_size <= PLAN_LIMIT, 'PLAN')
        chunks, left = [], PLAN_LIMIT + 1
        while left > 0:
            chunk = os.read(fd, min(left, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    data = b''.join(chunks)
    need(len(data) <= PLAN_LIMIT, 'PLAN')
    return data


def decode_plan(raw):
    """Round 28 (rt-gremlin R27-GREMLIN-5): as strict as the runner and writer_binding."""
    def once(pairs):
        out = {}
        for k, v in pairs:
            need(k not in out, 'PLAN_DUPLICATE_KEY')
            out[k] = v
        return out

    def no_constant(_):
        raise Refused('PLAN_NON_FINITE_NUMBER')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused('PLAN_NOT_UTF8') from None
    need(not text.startswith('\ufeff'), 'PLAN_HAS_A_BYTE_ORDER_MARK')
    try:
        return json.loads(text, object_pairs_hook=once, parse_constant=no_constant)
    except Refused:
        raise
    except (ValueError, RecursionError):
        raise Refused('PLAN_MALFORMED') from None


def safe_text(s):
    """Round 16 (rt-puppeteer info): printable ASCII kept, everything else backslash-escaped."""
    return str(s).encode('unicode_escape').decode('ascii')


def tell(code, more=()):
    """Round 25: the sentence beside a refusal, as the runner's (credential_plan.screen)."""
    try:
        lines = _load('credential_plan').screen('FROZEN_PLAN' if code == 'PLAN' else code, more)
    except Exception:  # noqa: BLE001 - the one file with the sentences gives no answer
        lines = [{'how': 'a file of the program beside this one could not be read. Exchange nothing and give the same command again. If it stays so, look whether the disk is connected; then call the coordinator'}]
    for line in lines:
        print(json.dumps(line), file=sys.stderr)


def main(argv=None):
    ap = _load('credential_plan').Arguments(description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plan', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    code = _load('credential_plan').output_place(a.out, PRIVATE_ROOT)  # round 28: before anything of production is read
    need(code is None, code)
    frozen = decode_plan(read_plan(a.plan))
    cli = ReadOnlyCLI(frozen)
    cli.version()
    out = readback(frozen, cli.read)
    try:
        write_private(a.out, out)
    except OSError as e:
        raise Refused('THIS_DISK_DID_NOT_TAKE_THE_VALUES' + _load('credential_plan').disk_refused(e, a.out)) from None
    print('converged_values: %d values for %d roles written (names only on screen)'
          % (sum(len(v) for v in out['roles'].values()), len(out['roles'])))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Refused as e:
        tell(str(e), getattr(e, 'more', ()))
        print('STOP: ' + safe_text(e), file=sys.stderr)
        raise SystemExit(2)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - never a traceback that could carry a value
        tell('READBACK_NOT_DONE')
        print('STOP: ' + safe_text(type(e).__name__), file=sys.stderr)
        raise SystemExit(2)
