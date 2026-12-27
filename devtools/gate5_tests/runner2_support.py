"""Shared offline helpers for the Gate 5 sitting-runner tests (no TestCase here). Synthetic data only."""
import copy
import datetime as _dt
import functools
import json as _json
import os
import re as _re
import types as _types
import uuid as _uuid
from pathlib import Path

import leak_guard  # noqa: F401  round 19b: every test leaves the process as it found it
import sitting_runner as sr

# TEST ONLY, until the images of option B are built: the pin in sitting_runner.py still names the source of today's images (f5fa44b6), and the repaired source stands in this tree. The runner itself refuses every baseline here
# (IMAGE_SOURCE_DRIFT), and that is right; the tests of everything else take the tree's own digest. To be taken out with the new pin: test_gate5_runner2_round30_activation.py turns red then.
REAL_IMAGE_PIN = (sr.IMAGE_SOURCE_COUNT, sr.IMAGE_SOURCE_DIGEST)


def pin_of_this_tree():
    files = sr.image_source_files()
    return len(files), sr.sha(sr.canonical({f: sr.sha((sr.REPO_ROOT / f).read_bytes()) for f in files}))


try:
    sr.IMAGE_SOURCE_COUNT, sr.IMAGE_SOURCE_DIGEST = pin_of_this_tree()
except sr.Refused:  # a tree of a test that holds only a part of the sources
    pass
# The clock of a raw test stands almost still, and no test waits 13 minutes. honest_operator.py has a clock of its own and puts the real value back; test_gate5_runner2_round31_words.py asks for the times.
TRIGGER_HAS_ENDED, sr.TRIGGER_HAS_ENDED = sr.TRIGGER_HAS_ENDED, _dt.timedelta(0)
# And a raw test has the real clock. One that runs over midnight in Los Angeles would write down the first due of one day and close on the next (GitHub, 2026-12-27 08:00 UTC): so for two hours the day is the one that it will be at their end.
_STARTED, FIRST_DUE_FOR = _dt.datetime.now(_dt.timezone.utc), sr.first_due_for
_ENDS = _STARTED + _dt.timedelta(hours=2)


def one_day(now=None):
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return _ENDS if _STARTED <= now < _ENDS else now


sr.first_due_for = lambda now: FIRST_DUE_FOR(one_day(now))
from table_pins import K  # round 18: every constant of the code as a pinned literal
import oracle_facts as O  # round 16 (REDESIGN B): the literal oracle (imports nothing)
from sentence_meanings import meaning  # round 25: what the sentence of each code must mean (imports nothing)

# Round 20: the four repo-sourced services run four different images (one Dockerfile each).
IMAGES = {n: '%064x' % (0xa1b2c3 * (i + 7) ** 9) for i, n in enumerate(('detection', 'ledger', 'orchestrator', 'stripe-gateway'))}


def fixture_patches():
    """Round 19b: the real pauses a test need not sit through (each has its own test at its real value or with a counted clock:
    test_gate5_runner2_leaks.TheSettleWindow)."""
    from unittest.mock import patch
    # Durability on disk cannot be seen by a test: the call is made (tests that fail or count it patch it themselves), a bad descriptor
    # still fails, and the disk is not waited for (250,000 calls).
    # Round 21: the pauses between the looks for a head and between the tries of a sync (their real values: round21_looks).
    return [patch.object(sr.Run, "LOOK_AGAIN_SECONDS", (0, 0, 0)), patch.object(sr.Run, "SYNC_RETRY_SECONDS", (0, 0, 0)),
            patch.object(sr, "WRITER_SETTLE_SECONDS", 0.01), patch.object(sr, "railway_version", lambda: "railway 5.71.0\n"), patch.object(os, "fsync", lambda fd: os.fstat(fd) and None)]


def shown(label):
    """Round 22: a label of the comparison as a refusal shows it: the name of a variable somebody gave production stands quoted."""
    ours, mark, name = label.partition("names-extra:")
    return ours + mark + '"%s":NOT_OUR_WORDS' % name if mark else label


def restart(case):
    """Round 19b: a fresh fixture inside one test, the only way to get one (test_gate5_runner2_leaks): everything the old one started
    is stopped first. setUp() alone, or after only one of the other two, leaves patches started for every later test."""
    case.tearDown()
    case.doCleanups()
    case.setUp()


def once_made(case, prepare, runs=None):
    """prepare() for a test that needs the same run hundreds of times: made by the runner's own writer the first time, then put back as it
    was: the files of case.run (or of each directory that runs() names; the same directory: a run is bound to its inode), of the registry and of the markers, and the key store."""
    made, runs = {}, runs or (lambda: [case.run])

    def places():
        return [*runs(), case.root / sr.REGISTRY_NAME, case.root / sr.STOP_MARKERS]

    def bound():
        return [(p, os.stat(p).st_ino) for p in runs()]

    def go():
        if not made:
            prepare()
            made.update(files={p: {f.name: (f.read_bytes(), f.stat().st_mode & 0o777) for f in p.iterdir()} if p.exists() else None for p in places()}, bound=bound(), ks=copy.deepcopy(vars(case.ks)))
            return
        assert bound() == made["bound"]
        for p, files in made["files"].items():
            for f in p.iterdir() if p.exists() else ():
                f.unlink()
            if files is None:
                if p.exists():
                    p.rmdir()
                continue
            p.mkdir(mode=0o700, exist_ok=True)
            for n, (data, mode) in files.items():
                with open(os.open(p / n, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    f.write(data)
                    os.fchmod(f.fileno(), mode)  # round 23 (rt-counterfeit shadow): put back as it was, not only its bytes
        vars(case.ks).clear()
        vars(case.ks).update(copy.deepcopy(made["ks"]))
    return go


def disk(**calls):
    """patch.multiple(os, ...) for a test's stand-ins of os.open, link, lstat, stat, unlink and listdir. The runner reaches the entries of a locked run
    directory by name and descriptor (sr.at); the stand-in gets the whole path, as every other caller of these gives it."""
    from unittest.mock import patch

    def whole(p, fd):
        return p if fd is None else os.path.join(next(d for (_, d), fds in sr._HELD_DIRS.items() if fd in fds), os.fspath(p))

    def one(f):
        return lambda p, *a, dir_fd=None, **k: f(whole(p, dir_fd), *a, **k)

    def two(f):
        return lambda a, b, *, src_dir_fd=None, dst_dir_fd=None, **k: f(whole(a, src_dir_fd), whole(b, dst_dir_fd), **k)
    return patch.multiple(os, **{n: two(f) if n in ("link", "replace") else f if n in ("fsync", "listdir", "mkdir") else one(f) for n, f in calls.items()})


class MemoryKeyStore:
    """In-memory stand-in for the macOS keychain backend (tests only; never used by the runner unless injected).
    Keys are random per test process and never written anywhere."""

    def __init__(self):
        self.keys, self.heads, self.dirs, self.registry = {}, {}, {}, {}

    def create_key(self, run_id):
        if run_id in self.keys:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.keys[run_id] = os.urandom(32)
        return self.keys[run_id]

    def get_key(self, run_id):
        if run_id not in self.keys:
            raise sr.Refused('KEYSTORE_ITEM_MISSING')
        return self.keys[run_id]

    def set_head(self, run_id, head):
        self.heads[run_id] = head

    def get_head(self, run_id):
        if run_id not in self.heads:
            raise sr.Refused('KEYSTORE_ITEM_MISSING')
        return self.heads[run_id]

    def get_dir(self, dir_id):
        return self.dirs.get(dir_id)

    def create_dir(self, dir_id, value):
        if dir_id in self.dirs:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.dirs[dir_id] = value

    def get_registry(self, rid):
        return getattr(self, 'registry', {}).get(rid)

    def set_registry(self, rid, value):
        if not hasattr(self, 'registry'):
            self.registry = {}
        self.registry[rid] = value

    def get_stop(self, run_id):
        return getattr(self, 'stops', {}).get(run_id)

    def set_stop(self, run_id):
        if not hasattr(self, 'stops'):
            self.stops = {}
        self.stops[run_id] = 'STOP'

    def get_onetime(self, lid):
        return getattr(self, 'onetime', {}).get(lid)

    def create_onetime(self, lid, value):
        if not hasattr(self, 'onetime'):
            self.onetime = {}
        if lid in self.onetime:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.onetime[lid] = value


# Round 16 (REDESIGN B item 3; rt-revenant out-of-class:runner2_support.py:89): what a real production-branch-repoint
# begin records, from the LITERAL oracle, by the fixture shape the baseline names in its `authority` field.
CUSTODY_BY_SHAPE = {"synthetic": O.CUSTODY_PRECHECK, "live-shape-fixture": O.CUSTODY_LIVE_EXISTING + O.CUSTODY_LIVE_NEW,
                    "synthetic-fake": O.CUSTODY_FAKE}


def custody_for(frozen, extra=()):
    """The literal custody list for the run frozen from a fixture baseline (by its authority tag), plus `extra`
    literal names a test added to production; None for an unknown shape (secret-provision then refuses)."""
    import json
    raw = _RAW_BASELINES.get(frozen.get("baseline_sha256"))
    shape = json.loads(raw).get("authority") if raw else None
    base = CUSTODY_BY_SHAPE.get(shape)
    return None if base is None else list(base) + [x for x in extra if x not in base]


# Round 19 (class A): the deployments the four repo-sourced services run after the repoint (one constant set per process). The raw
# baseline's own, when it shows one: the repoint starts no new build there.
REPO_SERVICES = ("detection", "ledger", "orchestrator", "stripe-gateway")
RUNNING = {n: [str(_uuid.uuid4()), "2026-12-0%dT08:00:00.000Z" % (i + 1)] for i, n in enumerate(REPO_SERVICES)}


def running(frozen=None):
    """{service: [deployment id, created]} as production runs them after the repoint of `frozen` (else the newest plan)."""
    import json
    frozen = frozen or next((f for f in reversed(_FROZEN) if f.get("kind") == "sitting"), None)
    raw = _RAW_BASELINES.get(frozen["baseline_sha256"]) if frozen else None
    shown = {x["service"]["name"]: x["latestDeployment"] for x in json.loads(raw)["services"]} if raw else {}
    return {n: [shown[n]["id"], shown[n]["at"]] if shown.get(n) else list(RUNNING[n]) for n in REPO_SERVICES}


_LAST_RUN = []  # [run directory, frozen plan] of the newest history a test recorded


SHORT_GUARD_NAMES = ["COMPLIANCE_DATA_DIR", "COMPLIANCE_LEGAL_CALLER_TOKEN", "COMPLIANCE_LEGAL_TOKEN", "COMPLIANCE_SERVICE_TOKEN", "PORT"]


def guard_names(run_dir=None, frozen=None):
    """Compliance's whole list of names after the writer, for a run (else the one a test recorded last): the independent
    converged export plus the names the secret-provision record lists."""
    if run_dir is None:
        run_dir, frozen = _LAST_RUN
    names = next(x["variableNames"] for x in independent_export(frozen, converged=True)["services"] if x["service"]["name"] == "compliance")
    return sorted(set(names) | set(recorded_writer_names(run_dir).get("compliance", [])))


def chain_pass(run_dir, plan_path, *names, images=None, facts=None, custody_extra=()):
    """Record a legitimate begun-and-passed history for `names` in a bound run (creating the manifest if needed).

    This stands in for earlier steps a test does not exercise; it goes through the runner's own chained, HMAC'd,
    run-bound record writer, so the result is indistinguishable from a real history of this run and nothing else.
    """
    facts = dict(facts or {})
    run, frozen, plan_sha, code = sr.open_run(run_dir, plan_path, create=True)
    _LAST_RUN[:] = [run_dir, frozen]
    own_latches(run, frozen, names)
    if run is None:
        m, m_sha = sr.create_manifest(run_dir, plan_sha, frozen, code)
        run = sr.Run(run_dir, m, m_sha, [])
        own_latches(run, frozen, names)
    for n in names:
        # Round 15/16: a real production-branch-repoint begin records the values confirmed held: the literal list.
        held = custody_for(frozen, custody_extra) if n == 'production-branch-repoint' else None
        # Round 18: and main's tip as fetched then (the lane is not merged yet: the lane's base).
        run.append(n, 'UNKNOWN', facts={**({'custody_confirmed': held} if held is not None else {}), 'images_claimed': claimed(frozen, images),
                                        'images_captured_at': captured_at(), 'ledger_log_path': LEDGER_LOG, 'main_tip': str(sr.MERGE_BASE_COMMIT)} if n == 'production-branch-repoint' else None)
        f = facts.get(n)
        if n == 'production-branch-repoint' and f is None:
            f = {'images': images or dict(IMAGES)}
        if n == 'production-branch-repoint' and 'ids' not in f:
            f = {**f, 'ids': {'deployment': running(frozen)}}  # round 19: what the repoint readback showed
        if n == 'baseline' and f is None and frozen.get('kind') == 'sitting':
            f = {'ids': {'deployment': running(frozen)}}  # round 19: what the baseline export showed
        if n == 'capacity' and f is None and frozen.get('kind') == 'sitting':
            f = {'end_state': fixture_end_state(frozen)}  # round 19: what sitting 1's last step records
        if (n in COMMITTED or n == 'schedule-activation') and frozen.get('kind') == 'sitting' and 'committed_at' not in (f or {}):
            at = _dt.datetime.fromisoformat(run.chain[-1]['at']) + _dt.timedelta(microseconds=1)  # round 21: what those closes record
            f = {**(f or {}), 'committed_at': at.strftime('%Y-%m-%dT%H:%M:%S.%fZ')}
        if n == 'decisions' and f is None:
            f = decisions_facts()  # round 9: what a real decisions PASS records (DECISIONS_CHANGED reads it)
        run.append(n, 'PASS', facts=f)
    return run


LEDGER_LOG = '/data/ledger/ledger.jsonl'  # what ledger-switch sets (docs/deploy/railway.md)
PRODUCTION = '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a'


def claimed(frozen, images=None):
    """What a real begin of production-branch-repoint records: the claims of its file."""
    return {n: {'deployment_id': i, 'deployment_created_at': at, 'image_sha256': (images or IMAGES)[n]} for n, (i, at) in running(frozen).items()}


def repoint_row(n, i, at, image=None, before=None):
    """One service of the close file of the repoint: what runs now, and what ran at the begin (the same, unless `before` is given)."""
    row = {'deployment_commit': PRODUCTION, 'image_sha256': image or IMAGES[n], 'deployment_id': i, 'deployment_created_at': at}
    return {**row, 'source_repo': 'DarksiedCEO/zbm-zbc', 'source_branch': 'production', 'branch_head_commit': PRODUCTION, 'before': before or dict(row)}


def images_before(frozen=None, **change):
    """Round 20: the evidence of begin production-branch-repoint: the images the four services run, taken before it."""
    return {"captured_at": captured_at(), "ledger_log_path": LEDGER_LOG, "services": {n: {
        "deployment_commit": PRODUCTION, "image_sha256": change.get(n.replace("-", "_"), IMAGES[n]), "deployment_id": i, "deployment_created_at": at,
        "deployment_status": "SUCCESS"} for n, (i, at) in running(frozen).items()}}


def deployed_now(b, names, just_before=False):
    """Round 20: the named services of an export run a deployment made now (never later than the export), or just before the export."""
    at = _dt.datetime.fromisoformat(b["captured_at"].replace("Z", "+00:00")) - _dt.timedelta(milliseconds=1)
    at = at if just_before else min(sr.dt.datetime.now(sr.dt.timezone.utc), at)
    for x in b["services"]:
        if x["service"]["name"] in names:
            x["latestDeployment"] = {"id": str(_uuid.uuid4()), "at": at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "status": "SUCCESS"}


def recaptured(b, at):
    """Round 20: the same production, exported at another time: no deployment it shows is later than that."""
    b = {**b, "captured_at": at, "services": [dict(x) for x in b["services"]]}
    when = _dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
    for x in b["services"]:
        ld = x["latestDeployment"]
        if ld and _dt.datetime.fromisoformat(ld["at"].replace("Z", "+00:00")) > when:
            x["latestDeployment"] = {**ld, "at": at}
    return b


def fixture_end_state(frozen):
    """Round 19: the end state a fixture's sitting 1 recorded: its frozen baseline with the admin roles' start commands (the
    production round 10's post_sitting_baseline gives the admission run). What a REAL close records is tested apart (round19_end)."""
    import copy
    import json
    b = copy.deepcopy(json.loads(_RAW_BASELINES[frozen["baseline_sha256"]]))
    for s in b["services"]:
        start = sr.freeze_plan.plan_expect()["start_command"].get(s["service"]["name"])
        if start:
            s["config"]["deploy"] = {**(s["config"].get("deploy") or {}), "startCommand": start}
    return sr.comparable(sr.freeze_plan.check_baseline(b, "admission"))


def sitting1_of(run_dir):
    """Round 19: what freeze_plan --sitting1 <run dir> pins; for a run that is not a complete sitting 1 (or does not fit): what the
    plan of a complete one would pin, so that init, not the fixture, refuses it."""
    def given(target):
        try:
            return sr.sitting1_for_plan(str(run_dir), target)
        except sr.Refused:
            return {"binding": {"run_dir": str(run_dir)}, "ids": [], "ended_at": "2026-01-01T00:00:00Z", "end_state": {k: {} for k in ("services", "volumes", "env", "deployments")}}
    return given


def own_sitting1(raw):
    """Round 19: the sitting-1 part of an admission plan for tests of the freeze alone: a run that recorded exactly this production."""
    import json
    return lambda target: {"binding": {"run_dir": "/nowhere"}, "ids": [], "ended_at": "2026-01-01T00:00:00Z", "end_state": sr.comparable(sr.freeze_plan.check_baseline(json.loads(raw), "admission"))}


def decisions_facts():
    """Round 9: the facts a real decisions PASS records for the current open_decisions.json snapshot (the decision
    set and the fingerprint typed for every RESOLVED row). None on a runner without the round-9 decisions step (so
    the same helpers run against an older revision)."""
    if not hasattr(sr, 'decisions_obj'):
        return None
    obj, rows = sr.decisions_obj()
    round9 = not hasattr(sr, 'step_needs')  # round 10 (B1): the fp of EVERY row is typed (round 9: RESOLVED only)
    return {**sr.decision_set(obj, rows),
            'founder_typed_fp': dict(sorted((r['id'], sr.decision_fp(r)) for r in rows
                                            if not round9 or r['status'] == 'RESOLVED'))}


def fingerprint_typist(log=None):
    """Round 9 test seam for sr.read_fingerprint: types the right fp for each RESOLVED row of the current snapshot
    (the founder reading the printed list); log, if given, collects the ids asked for."""
    def typed(row_id, row_status=None):  # round 10: the prompt also names the row's status
        if log is not None:
            log.append(row_id)
        return {r['id']: sr.decision_fp(r) for r in sr.decisions()}[row_id]
    return typed


def stop_marker(root, run_dir, by_id=False):
    """Round 18 (by_id: round 19, the one named by the run id): the literal path of a run directory's stop marker (this module's own derivation, not the runner's)."""
    import hashlib
    import unicodedata
    if by_id:
        import json
        return root.resolve() / ".gate5-stops" / ("run-" + json.loads((run_dir / "manifest.json").read_text())["run_id"])
    name = unicodedata.normalize("NFC", str(run_dir.resolve())).casefold().encode()
    return root.resolve() / ".gate5-stops" / hashlib.sha256(name).hexdigest()


def own_latches(run, frozen, names):
    """Round 18: a real history that began a one-time step holds its key-store latch with this run's id. A fixture key store
    shared by several runs of one test stands for a separate Railway target each time, so the latch is simply this run's."""
    if run is None:
        return
    for n in ("secret-provision", "compliance-commission"):
        if n in names:
            if not hasattr(run.ks, "onetime"):
                run.ks.onetime = {}
            t = run.m["target"]
            import hashlib
            run.ks.onetime[hashlib.sha256((n + ":" + t["project_id"] + ":" + t["environment_id"]).encode()).hexdigest()] = run.m["run_id"]


def chain_begin(run_dir, plan_path, *names):
    """Round 7: leave `names` begun (an UNKNOWN record each) in a bound run, for tests that call a close verifier
    directly: a point-in-time readback must be captured after its step's UNKNOWN record."""
    run, frozen, _, _ = sr.open_run(run_dir, plan_path)
    own_latches(run, frozen, names)
    for n in names:
        run.append(n, 'UNKNOWN', facts=begin_facts(n, frozen, run))
    return run


def begin_facts(name, frozen, run):
    """Round 14: what `begin` records for `name`: closed-configuration records the converge roles (the roles whose
    diff from the plan target has a source, setting or delete row). Round 15 (FALCON rule; rt-mutagen M11
    runner2_support.py:133): computed by this module alone (independent_converge_roles), never by the runner's
    converge_roles / converge_begin."""
    if name == 'production-branch-repoint':
        return {'images_claimed': claimed(frozen), 'images_captured_at': captured_at(), 'ledger_log_path': LEDGER_LOG, 'main_tip': str(sr.MERGE_BASE_COMMIT)}  # round 21
    if name == 'secret-provision':
        return {'planned_writes': 1}  # round 21: what the writer announced with READY
    if name != 'closed-configuration' or not hasattr(sr, 'converge_roles'):
        return None
    return {'converge_roles': independent_converge_roles(frozen)}


def independent_converge_roles(frozen):
    """Round 15: the closed-configuration roles whose source, deploy settings or variable names (a delete) differ
    between the independent ADOPT-state export and the independent converged export (both built from the raw baseline
    by this module's own code). A role whose only change is a value set is not one of them."""
    before = {x["service"]["name"]: x for x in independent_export(frozen)["services"]}
    after = {x["service"]["name"]: x for x in independent_export(frozen, converged=True)["services"]}
    roles = O.CONVERGE_PHASE_ROLES
    out = []
    for r in sorted(roles):
        b, a = before[r], after[r]
        src = lambda x: {k: v for k, v in (x["config"].get("source") or {}).items() if v is not None}  # noqa: E731
        dep = lambda x: {k: v for k, v in (x["config"].get("deploy") or {}).items() if v is not None}  # noqa: E731
        if src(b) != src(a) or dep(b) != dep(a) or set(b["variableNames"]) - set(a["variableNames"]):
            out.append(r)
    return out


class FileKeyStore:
    """A key store real processes share: one file an item (create-only and replace are atomic, like keychain items)."""

    def __init__(self, d):
        self.d = d
        d.mkdir(mode=0o700, exist_ok=True)

    def _get(self, n):
        try:
            return (self.d / n).read_text()
        except FileNotFoundError:
            return None

    def _must(self, n):
        v = self._get(n)
        if v is None:
            raise sr.Refused('KEYSTORE_ITEM_MISSING')
        return v

    def _put(self, n, v, new=False):
        t = self.d / ('tmp-%d-%s' % (os.getpid(), os.urandom(4).hex()))
        t.write_text(v)
        try:
            os.link(t, self.d / n) if new else os.replace(t, self.d / n)
        except FileExistsError:
            raise sr.Refused('KEYSTORE_WRITE_FAILED') from None
        finally:
            t.unlink(missing_ok=True)

    def create_key(self, r):
        self._put('key.' + r, os.urandom(32).hex(), True)
        return self.get_key(r)

    def get_key(self, r):
        return bytes.fromhex(self._must('key.' + r))

    def set_head(self, r, h):
        self._put('head.' + r, h)

    def get_head(self, r):
        return self._must('head.' + r)

    def get_dir(self, i):
        return self._get('dir.' + i)

    def create_dir(self, i, v):
        self._put('dir.' + i, v, True)

    def get_registry(self, i):
        return self._get('reg.' + i)

    def set_registry(self, i, v):
        self._put('reg.' + i, v)

    def get_stop(self, r):
        return self._get('stop.' + r)

    def set_stop(self, r):
        self._put('stop.' + r, 'STOP')

    def get_onetime(self, i):
        return self._get('once.' + i)

    def create_onetime(self, i, v):
        self._put('once.' + i, v, True)


class PipeKeyStore:
    """Key store for a child process in a test: keys and heads arrive on an inherited pipe (never argv, env or
    disk) and every change goes back to the parent on a second pipe, so the parent can verify the chain after the
    child exits (or is killed)."""

    def __init__(self, rfd, wfd):
        chunks = []
        while True:
            b = os.read(rfd, 65536)
            if not b:
                break
            chunks.append(b)
        os.close(rfd)
        import json
        data = json.loads(b''.join(chunks).decode())
        self.dirs = data.pop('__dirs__', {})
        self.registry = data.pop('__registry__', {})
        self.stops = data.pop('__stops__', {})
        self.onetime = data.pop('__onetime__', {})
        self.keys = {k: bytes.fromhex(v[0]) for k, v in data.items()}
        self.heads = {k: v[1] for k, v in data.items()}
        self.wfd = wfd

    def _send(self, *parts):
        os.write(self.wfd, (' '.join(parts) + '\n').encode())

    def create_key(self, run_id):
        if run_id in self.keys:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.keys[run_id] = os.urandom(32)
        self._send('K', run_id, self.keys[run_id].hex())
        return self.keys[run_id]

    def get_key(self, run_id):
        if run_id not in self.keys:
            raise sr.Refused('KEYSTORE_ITEM_MISSING')
        return self.keys[run_id]

    def set_head(self, run_id, head):
        self.heads[run_id] = head
        self._send('H', run_id, head)

    def get_head(self, run_id):
        if run_id not in self.heads:
            raise sr.Refused('KEYSTORE_ITEM_MISSING')
        return self.heads[run_id]

    def get_dir(self, dir_id):
        return self.dirs.get(dir_id)

    def create_dir(self, dir_id, value):
        if dir_id in self.dirs:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.dirs[dir_id] = value
        self._send('D', dir_id, value)

    def get_registry(self, rid):
        return self.registry.get(rid)

    def set_registry(self, rid, value):
        self.registry[rid] = value
        self._send('R', rid, value)

    def get_stop(self, run_id):
        return self.stops.get(run_id)

    def set_stop(self, run_id):
        self.stops[run_id] = 'STOP'
        self._send('S', run_id, 'STOP')

    def get_onetime(self, lid):
        return self.onetime.get(lid)

    def create_onetime(self, lid, value):
        if lid in self.onetime:
            raise sr.Refused('KEYSTORE_WRITE_FAILED')
        self.onetime[lid] = value
        self._send('O', lid, value)


def share_keystore(store):
    """Parent side for PipeKeyStore: returns (fds to pass to the child, collect). Call collect() after the child is
    gone: it closes the parent's ends and applies the child's key/head changes to `store`."""
    import json
    r1, w1 = os.pipe()
    state = {k: [v.hex(), store.heads.get(k, '')] for k, v in store.keys.items()}
    state['__dirs__'] = dict(getattr(store, 'dirs', {}))
    state['__registry__'] = dict(getattr(store, 'registry', {}))
    state['__stops__'] = dict(getattr(store, 'stops', {}))
    state['__onetime__'] = dict(getattr(store, 'onetime', {}))
    os.write(w1, json.dumps(state).encode())
    os.close(w1)
    r2, w2 = os.pipe()

    def collect():
        os.close(r1) if _is_open(r1) else None
        os.close(w2) if _is_open(w2) else None
        chunks = []
        while True:
            b = os.read(r2, 65536)
            if not b:
                break
            chunks.append(b)
        os.close(r2)
        for line in b''.join(chunks).decode().splitlines():
            kind, run_id, value = line.split(' ')
            if kind == 'K':
                store.keys[run_id] = bytes.fromhex(value)
            elif kind == 'D':
                store.dirs[run_id] = value
            elif kind == 'R':
                store.registry[run_id] = value
            elif kind == 'O':
                if not hasattr(store, 'onetime'):
                    store.onetime = {}
                store.onetime[run_id] = value
            elif kind == 'S':
                if not hasattr(store, 'stops'):
                    store.stops = {}
                store.stops[run_id] = value
            else:
                store.heads[run_id] = value

    def close_parent_ends():
        for fd in (r1, w2):
            if _is_open(fd):
                os.close(fd)
    collect.close_parent_ends = close_parent_ends
    return (r1, w2), collect


def _is_open(fd):
    try:
        os.fstat(fd)
        return True
    except OSError:
        return False


CHILD_PRELUDE = r"""
import os, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import sitting_runner as sr
from runner2_support import PipeKeyStore
from pathlib import Path
sr.KEYSTORE = PipeKeyStore(int(sys.argv[3]), int(sys.argv[4]))
sr.PRIVATE_ROOT = Path(sys.argv[5]); sr.confirm = lambda p: None
"""


def authorized(baseline):
    """R4-Q1: the synthetic baseline with the writer's AUTHORIZED_TARGET project and environment ids (the runner
    refuses a writer whose target is not the run's). Round 15 (secret-provision's inventory must equal the converged
    state, brief item 2): production as the writer finds it is production as the baseline froze it plus the
    closed-configuration phase, so the baseline itself carries the credential names a writer binding needs
    (precheck_names) and the EMPTY client-portal (D01: no source, no variables)."""
    baseline["environment"]["project"]["id"] = K.provision_operator.AUTHORIZED_TARGET["project_id"]
    baseline["environment"]["environment"]["id"] = K.provision_operator.AUTHORIZED_TARGET["environment_id"]
    names = precheck_names()
    for s in baseline["services"]:
        n = s["service"]["name"]
        if s.get("latestDeployment") == {}:
            s["latestDeployment"] = None  # round 16: null is the one spelling of "no deployment"
        s["variableNames"] = sorted(set(s["variableNames"]) | names.get(n, set()))
        if n == "client-portal":
            s["config"]["source"] = None
            s["variableNames"] = []
        if n in REPO_SERVICES and s["latestDeployment"] is None:
            s["latestDeployment"] = {"id": RUNNING[n][0], "at": RUNNING[n][1], "status": "SUCCESS"}  # round 19: these four run today
        if n == "backup-trigger":  # the trigger holds only its coordinator token (names_precheck: trigger-extra)
            s["variableNames"] = sorted(names.get(n, set()))
    return baseline


def binding_for(baseline, new_ids=None):
    """A valid synthetic writer binding for the run frozen from `baseline` (existing ids from it; new roles from
    new_ids, else fresh UUIDs), as the runner validates it before begin (R4-Q1)."""
    import uuid
    roles = sorted({s for s, n in K.credential_plan.REQUIRED | set(K.credential_plan.URLS)})
    ids = {s["service"]["name"]: s["service"]["id"] for s in baseline["services"]}
    ids.update((new_ids or {}).get("services", {}))
    names = precheck_names()
    frozen = _frozen_for(ids)
    if frozen is not None:
        # Round 15: the names production has after closed-configuration (independent_export, converged): the
        # binding lists exactly the inventory export's names, and that export must equal the converged state.
        names = {x["service"]["name"]: set(x["variableNames"])
                 for x in independent_export(frozen, converged=True)["services"]}
    return {**sr.provision_operator.AUTHORIZED_TARGET,
            "services": {r: {"id": ids.get(r) or str(uuid.uuid4()), "complete_names": True,
                             "names": sorted(names.get(r, ()))} for r in roles}}


def precheck_names():
    """Round 13/16: the smallest names-only manifest the names precheck accepts (every non-generated role's own slot,
    every caller map, LEDGER_CALLERS), per service: the LITERAL oracle list (no call into the code under test)."""
    return {s: set(ns) for s, ns in O.PRECHECK_NAMES.items()}


def att(step, run_dir=None):
    """R4-Q4: the exact named attestation for an attestation step (its action text split into checks). Round 11b: the
    admission attestation also names its admission run (admission_run_id, the run id of run_dir's manifest)."""
    ev = {"result": "PASS", "checked": named_checks(step)}
    if run_dir is not None:
        ev["admission_run_id"] = sr.load_manifest(run_dir)[0]["run_id"]
    return ev


def fresh_registry(store, root):
    """Test helper for 'a separate sitting': remove the private root's evidence registry AND its key-store anchor
    together (deleting only the directory now refuses EVIDENCE_REGISTRY_MISSING, as it must)."""
    import shutil
    shutil.rmtree(root / ".gate5-evidence-used", ignore_errors=True)
    getattr(store, "registry", {}).clear()


def git_repo(path):
    """A tiny local git repository (offline) for the merge proof: base -> reviewed lane head -> a squash merge with
    the reviewed tree. Returns (repo path, base, reviewed, squash, unrelated) commit ids."""
    import subprocess
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "HOME": str(path), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

    def git(*a):
        return subprocess.run(["git", "-C", str(path), *a], capture_output=True, text=True, env=env,
                              check=True).stdout.strip()
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main")
    (path / "f").write_text("base\n")
    git("add", "f"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "lane")
    (path / "f").write_text("lane\n")
    # Round 19: the reviewed head holds the code that runs (REVIEWED_HEAD_HAS_OTHER_CODE otherwise).
    import shutil
    (path / "deploy/gate5").mkdir(parents=True)
    for n in K.freeze_plan.INPUTS:
        shutil.copyfile(os.path.join(os.path.dirname(sr.__file__), n), path / "deploy/gate5" / n)
    git("add", "-A")
    git("commit", "-qm", "lane")
    reviewed = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    git("merge", "-q", "--squash", "lane")
    git("commit", "-qm", "squash")
    squash = git("rev-parse", "HEAD")
    # Round 7: the later main commit touches another file, so main's tip still holds the lane's change (a revert of
    # f is MERGE_REVERTED_ON_MAIN, tested separately).
    (path / "g").write_text("other\n")
    git("add", "g"); git("commit", "-qm", "unrelated")
    unrelated = git("rev-parse", "HEAD")
    return path, base, reviewed, squash, unrelated


_MERGE_FIXTURE = []
_BEFORE = []


def merge_fixture():
    """One shared offline git fixture per test process (removed at exit)."""
    if not _MERGE_FIXTURE:
        import atexit
        import shutil
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp(prefix="g5-merge-git-"))
        atexit.register(shutil.rmtree, d, True)
        _MERGE_FIXTURE.append(git_repo(d / "repo"))
    return _MERGE_FIXTURE[0]


def before_the_merge():
    """Round 18: a `with` block in which the fixture's fetched main is the lane's base: the state a real sitting is in when
    production-branch-repoint begins (the runner refuses MERGE_ALREADY_ON_MAIN otherwise). After it, main holds the merge."""
    import contextlib
    repo, base, _, _, merged = merge_fixture()

    def main_is(commit):  # what `git update-ref refs/heads/main` writes (the branch is a loose ref)
        (repo / ".git/refs/heads/main").write_text(commit + "\n")

    @contextlib.contextmanager
    def block():
        if _BEFORE:  # inside another such block: main is the base already
            yield
            return
        main_is(base)
        _BEFORE.append(1)
        try:
            yield
        finally:
            _BEFORE.clear()
            main_is(merged)
    return block()


_GIT_ANSWERS = {}
_REAL_GIT, _REAL_RUN_TOOL, _REAL_RUN = getattr(sr, "_git", None), getattr(sr, "run_tool", None), __import__("subprocess").run


def git_once(*args):
    """sr._git, asked once per question while the fixture repository is as it was: a commit never changes, and everything a commit does
    not fix (each ref, HEAD, the config, a shallow or packed state) is part of the question. Any other repository, and a test that
    replaces run_tool or subprocess.run, gets the real call. The suite asked git 15000 times for a few hundred answers."""
    repo = merge_fixture()[0]
    if str(sr.GIT_REPO) != str(repo) or sr.run_tool is not _REAL_RUN_TOOL or sr.subprocess.run is not _REAL_RUN or sr._DEADLINE[0] is not None:
        return _REAL_GIT(*args)
    at = repo / ".git"
    state = [p.read_bytes() if p.is_file() else None for p in (at / "HEAD", at / "config", at / "shallow", at / "packed-refs", at / "info/grafts")]
    state += [(str(p), p.read_bytes()) for p in sorted((at / "refs").rglob("*")) if p.is_file()]
    key = (args, repr(state))
    if key not in _GIT_ANSWERS:
        _GIT_ANSWERS[key] = _REAL_GIT(*args)
    return _GIT_ANSWERS[key]


_PARSED = {}
_REAL_JSON = getattr(sr, "strict_json", None)


def parsed_once():
    """For a test that gives hundreds of commands: the same bytes are parsed and checked once (strict_json is a function of its bytes and
    its code alone); each caller gets an object of its own. The files are read each time as ever. A refusal is not kept."""
    import json
    from unittest.mock import patch

    def once(data, code):
        key = (bytes(data), code)
        if key not in _PARSED:
            text = _REAL_JSON(data, code)[0]
            if len(_PARSED) > 5000:
                _PARSED.clear()
            _PARSED[key] = text
        return _PARSED[key], json.loads(_PARSED[key])
    return patch.object(sr, "strict_json", once)


def merge_patches():
    """Patches pointing the runner's merge proof at the fixture repo and its base commit (start them in setUp)."""
    from unittest.mock import patch
    repo, base, _, _, _ = merge_fixture()
    # Round 6: the fixture's local main stands for the fetched origin/main.
    return [patch.object(sr, "GIT_REPO", repo, create=True), patch.object(sr, "MERGE_BASE_COMMIT", base, create=True),
            patch.object(sr, "MAIN_REF", "refs/heads/main", create=True), patch.object(sr, "_git", git_once, create=True)]


def reviewed_head():
    """Round 6: the fixture's reviewed lane head, pinned in test plans (freeze_plan.freeze(raw, reviewed_head()))."""
    return merge_fixture()[2]


def merge_evidence(services):
    """Round 5 merge close evidence: the readback, merge's exact named checks and the fixture's squash commit."""
    _, _, reviewed, squash, _ = merge_fixture()
    return {"services": services, "result": "PASS", "checked": named_checks("merge"),
            "main_merge_commit": squash, "reviewed_head_commit": reviewed}


def captured_at(ahead=20):
    """Round 7: a canonical captured_at for point-in-time readbacks. Fixtures are built before the step's begin (or
    before its predecessor's close) in many tests, so they are stamped `ahead` seconds from now: after those records
    and inside the runner's 60 s clock-skew allowance (sr.CAPTURE_SKEW)."""
    t = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=ahead)
    return t.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def crash_evidence(**changes):
    """Round 17: crash-notification's close evidence: the approved target (D09), a new deployment id, a crash after the
    begin and a readback after the crash."""
    return {"service": "backup-trigger", "deployment_id": deployment_id(), "deployment_created_at": captured_at(10), "deployment_status": "CRASHED",
            "crashed_at": captured_at(15), "matching_email_received": True, "captured_at": captured_at(20), **changes}


def own_clock(case):
    """Round 23 (N29, rt-counterfeit): from here to its end the test has a clock of its own: a millisecond on at each look, and as long as each time.sleep lasts. What the host needs in
    between does not count, so a file made early in the test does not grow old on a slow host (GUARD_OLDER_THAN_THE_DEPLOYMENT, COMMISSION_NOT_FRESH). Returns [now], which the test may set."""
    import time
    from unittest.mock import patch
    clock, sleep = [_dt.datetime.now(_dt.timezone.utc)], time.sleep

    class Clock(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            clock[0] += _dt.timedelta(milliseconds=1)
            return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

    def slept(seconds):
        clock[0] += _dt.timedelta(seconds=seconds)
        sleep(seconds)
    case.enterContext(patch.object(_dt, "datetime", Clock))
    case.enterContext(patch.object(time, "sleep", slept))
    return clock


def after_record():
    """Round 17: a captured_at more than CAPTURE_SKEW (60 s) after every record written so far and still inside the
    runner's 60 s allowance ahead of now. Both limits are exact, so any wait longer than what the stamp stays below 60 s is enough:
    it waits 0.05 s, then stamps 59.97 s ahead (round 19b: it was 0.6 s, 3 minutes of the suite)."""
    import time
    time.sleep(0.05)
    return captured_at(59.97)


def recorded_writer_names(run_dir):
    """{service: [names]} that the secret-provision PASS record on disk lists."""
    import json
    names = {}
    for f in sorted(run_dir.glob("rec-*.json")):
        r = json.loads(f.read_text())
        if r["step"] == "secret-provision" and r["status"] == "PASS":
            for x in (r["facts"] or {}).get("completed_names", []):
                names.setdefault(x.split(".", 1)[0], []).append(x.split(".", 1)[1])
    return names


def live_names(frozen, run_dir):
    """Round 18: secret-commit's live_variable_names, from the independent converged export plus the recorded names."""
    written = recorded_writer_names(run_dir)
    return {x["service"]["name"]: sorted(set(x["variableNames"]) | set(written[x["service"]["name"]]))
            for x in independent_export(frozen, converged=True)["services"] if x["service"]["name"] in written}


def commit_guard(frozen, guard, run_dir, staged=False):
    """Round 17: secret-commit's begin evidence: the guard plus production_export = the independent converged export with
    the writer's recorded names added (staged=True: listed as staged changes instead, the other form D04 allows)."""
    names = recorded_writer_names(run_dir)
    e = independent_export(frozen, converged=True, captured=after_record())
    for x in e["services"]:
        new = list(names.get(x["service"]["name"], []))  # round 18: staged = ALL of them, an overwritten name too
        if staged and new:
            x["stagedChanges"], x["staged"] = new, True
            e["environment"]["staged"] = True
        else:
            x["variableNames"] = sorted(set(x["variableNames"]) | set(new))
    # compliance's COMPLIANCE_CALLER_TOKENS and LEDGER_CALLERS may exist already: names are a set either way
    compliance_stopped(e)
    return {**guard, "production_export": e}


def compliance_stopped(e, status="CRASHED"):
    """Round 21: before its commissioning Compliance stops at config.load: that is what an export shows, and what the guard shows beside it."""
    x = next(x for x in e["services"] if x["service"]["name"] == "compliance")
    x["latestDeployment"] = {**(x["latestDeployment"] or {"id": str(_uuid.uuid4()), "at": e["captured_at"]}), "status": status}
    return e


def commission_export(frozen, run_dir):
    """Round 21: the production export of begin compliance-commission: secret-commit's, after the commit."""
    e, newest = commit_guard(frozen, {}, run_dir)["production_export"], {}
    m, sha = sr.load_manifest(run_dir)
    for r in sr._load_chain(run_dir, m, sha):
        for n, (i, at) in ((r["facts"] or {}).get("ids") or {}).get("deployment", {}).items():
            newest[n] = max(newest.get(n, ("", "")), (at, i), key=lambda x: x[0] and _dt.datetime.fromisoformat(x[0].replace("Z", "+00:00")).timestamp() or 0)
    for x in e["services"]:
        at, i = newest.get(x["service"]["name"], ("", ""))
        if i:
            x["latestDeployment"] = {"id": i, "at": at, "status": "SUCCESS"}
    return compliance_stopped(e)


def begun_before(step, instant):
    """R10-Q1 (round 10b): a stand-in run context for a verifier called directly: `step` begun (an UNKNOWN record) one
    second before `instant` (the evidence's capture time), so the evidence is captured after the step's begin."""
    import types
    t = _dt.datetime.fromisoformat(instant.replace('Z', '+00:00')) - _dt.timedelta(seconds=1)
    return types.SimpleNamespace(m=None, chain=[{'step': step, 'status': 'UNKNOWN', 'at': t.isoformat(), 'facts': None}])


def deployment_id():
    """Round 7: a fresh synthetic Railway deployment id (UUID) per readback row."""
    return str(_uuid.uuid4())


# ------------------------------------------------------------------------------------------------ round 12 (B3)
# The real shape of production, from the coordinator's read-only pull of 2026-12-22 (names, sources, mounts, start
# commands, deploy settings and variable NAMES; no values): /home/claude/notes/gate5-runner2/r12/
# live-production-configs-20261222.json (sha256 94cd21fb...) and live-production-describe-20261222.txt (23add2c4...).
# Written here in the runner's export schema. Service and volume ids are FRESH per call (never the live ones); the
# project and environment ids are the writer's AUTHORIZED_TARGET (which are the live ones).
_ADMIN = "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a"
_IMAGE = {
    "legal": "ghcr.io/darksiedceo/zbm-gate5-legal@sha256:78e4a776ba6cdd8115ed5dd5aafaf5fe2275de92168c6c0a317a9ea306ced9c4",
    "finance": "ghcr.io/darksiedceo/zbm-gate5-finance@sha256:b7423f8373626b1cadadea83bd9ca0b565e0a2e8b5f99688b87091573989c765",
    "seo": "ghcr.io/darksiedceo/zbm-gate5-seo@sha256:07c3937978a477d2d8f72e633a6f21053b85178528ef67e0f785d58a7f9300c9",
    "compliance": "ghcr.io/darksiedceo/zbm-gate5-compliance@sha256:fee2c2d2793658ac7124d36e80cde981a2e980512f7381c9c9c1bbac9da99a5e",
    "ledger": "ghcr.io/darksiedceo/zbm-gate5-ledger@sha256:61bd908be485600b06aa2b54bdeb12521eedda9571dea0c10d9fa1379ed00f89",
    "coordinator": _ADMIN, "observer": _ADMIN, "backup-trigger": _ADMIN}
# Round 14 (read-only Railway check 2026-12-22 08:40 PT, r14/live-railway-readonly-20261222b.md): cpu and memory are
# reported as limitOverride.containers; healthcheckTimeout 120 is live on legal, finance, seo, ledger, orchestrator,
# detection and stripe-gateway; the platform settings (useLegacyStacker, ipv6EgressEnabled, runtime, multiRegionConfig)
# were seen on legal, ledger and the empty client-portal; config.build is stripped from the export (checklist).
_LIMITS = {"limitOverride": {"containers": {"cpu": 1, "memoryBytes": 512000000}}}
_BUILD = {"legal": {"builder": "DOCKERFILE", "buildEnvironment": "V3", "dockerfilePath": "services/legal-py/Dockerfile",
                    "watchPatterns": ["services/legal-py/**"]},
          "client-portal": {"builder": "RAILPACK", "buildEnvironment": "V3"}}
_PLATFORM = {"useLegacyStacker": False, "ipv6EgressEnabled": False, "runtime": "V2",
             "multiRegionConfig": {"us-west2": {"numReplicas": 1}}}
_ADMIN_DEPLOY = {**_LIMITS, "restartPolicyType": "NEVER", "drainingSeconds": 45, "overlapSeconds": 0}
_OWNER_DEPLOY = {"healthcheckPath": "/health", "healthcheckTimeout": 120, "restartPolicyType": "NEVER",
                 "requiredMountPath": "/data", "drainingSeconds": 45, "overlapSeconds": 0}
_LIVE_NAMES = {
    "coordinator": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED"],
    "backup-trigger": ["BACKUP_LAUNCH_ENABLED"],
    "observer": ["BACKUP_ALERTS_ENABLED", "BACKUP_ALERT_FROM", "BACKUP_FIRST_DUE_UTC_SECONDS", "BACKUP_LAUNCH_ENABLED"],
    "compliance": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE",
                   "BACKUP_VOLUME", "COMPLIANCE_DATA_DIR", "PORT", "RAILWAY_RUN_UID"],
    "client-portal": [],
    "legal": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE",
              "BACKUP_VOLUME", "LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL", "LEGAL_ANDRE_APPROVAL_TOKEN",
              "LEGAL_BIND_ADDR", "LEGAL_CALLER_TOKENS", "LEGAL_DATA_DIR", "LEGAL_ONBOARDING_CALLER_TOKEN",
              "LEGAL_SERVICE_TOKEN", "PORT", "RAILWAY_RUN_UID"],
    "finance": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE",
                "BACKUP_VOLUME", "FINANCE_DATA_DIR", "FIN_ANDRE_APPROVAL_TOKEN", "FIN_BIND_ADDR", "FIN_CALLER_TOKENS",
                "FIN_DATA_DIR", "FIN_LEGAL_CALLER_TOKEN", "FIN_LEGAL_TOKEN", "FIN_LEGAL_URL",
                "FIN_ONBOARDING_CALLER_TOKEN", "FIN_SERVICE_TOKEN", "FIN_STRIPE_CANCEL_URL", "FIN_STRIPE_INCOMING",
                "FIN_STRIPE_LIVE", "FIN_STRIPE_SECRET_KEY", "FIN_STRIPE_SUCCESS_URL", "FIN_STRIPE_WEBHOOK_SECRET",
                "LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL", "PORT", "RAILWAY_RUN_UID"],
    "seo": ["BACKUP_CAPACITY_POLICY", "BACKUP_LAUNCH_ENABLED", "BACKUP_MEMBER", "BACKUP_RECOVERY_MODE",
            "BACKUP_VOLUME", "LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL", "PORT", "RAILWAY_RUN_UID",
            "SEO_ANDRE_APPROVAL_TOKEN", "SEO_BIND_ADDR", "SEO_CALLER_TOKENS", "SEO_DATA_DIR",
            "SEO_FINANCE_CALLER_TOKEN", "SEO_FINANCE_TOKEN", "SEO_FINANCE_URL", "SEO_KILLED_CAPABILITIES",
            "SEO_LOG_HASH_KEY", "SEO_SERVICE_TOKEN"],
    "ledger": ["LEDGER_BIND_ADDR", "LEDGER_CALLERS", "LEDGER_LOG_PATH", "PORT", "RAILWAY_RUN_UID"],
    "orchestrator": ["DETECTION_SERVICE_TOKEN", "DETECTION_SERVICE_URL", "LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL",
                     "ORCHESTRATOR_BIND_ADDR", "ORCHESTRATOR_SERVICE_TOKEN", "PORT"],
    "detection": ["DETECTION_BIND_ADDR", "DETECTION_LEDGER_URL", "PORT", "RAILWAY_RUN_UID", "ZBM_SERVICE_TOKEN"],
    "stripe-gateway": ["PORT", "STRIPE_GATEWAY_ALLOW_RAILWAY_PRIVATE_HTTP", "STRIPE_GATEWAY_BIND_ADDR",
                       "STRIPE_GATEWAY_CALLER_TOKEN", "STRIPE_GATEWAY_FINANCE_PRIVATE_NAME",
                       "STRIPE_GATEWAY_FINANCE_TOKEN", "STRIPE_GATEWAY_FINANCE_URL"]}
# Round 13 (corrected pull): Railway lists these domains with their target port, and reports the latest
# deployment {id, at} of the 7 deployed services (ids and times as pulled; not secrets).
_DOMAINS = {"orchestrator": ["orchestrator-production-70bd.up.railway.app:8080"],
            "stripe-gateway": ["stripe-gateway-production-30cf.up.railway.app:8470"]}
_LATEST = {"legal": ("1bd830f9-b2c2-4dde-88f1-30ecd47433d9", "2026-11-22T16:40:05.724Z"),
           "finance": ("711bbcf0-38da-4e53-b6a7-fd1f4d1da7f9", "2026-11-22T16:40:05.746Z"),
           "seo": ("88fe422a-3180-48f7-86b4-04ca4927b6a0", "2026-11-22T16:40:05.742Z"),
           "ledger": ("891ac8cb-78f6-4ccb-9137-060c0c2a3d5c", "2026-11-01T03:07:31.582Z"),
           "orchestrator": ("a326756a-e519-4bd5-af08-15e6040d824a", "2026-11-01T03:07:31.540Z"),
           "detection": ("f1721fd7-492c-429f-869f-f66f2e9fe42e", "2026-11-01T03:07:31.524Z"),
           "stripe-gateway": ("b76358b1-50c9-44bf-9e7c-67c26c72bac6", "2026-11-01T03:07:31.626Z")}


def live_shape_export(kind="sitting", captured=None, ids=None):
    """Round 12 (B3): an export in the runner's schema with production's real shape.
    kind 'sitting': production as pulled on 2026-12-22: 12 services and 7 volumes, sitting 1 stopped before
      secret-provision; the four repo-sourced services still on DarksiedCEO/zbm-zbc@main; compliance on its image with
      no start command; legal/finance/seo on their pinned images.
    kind 'admission': the same production as sitting 1 leaves it (repo services on branch production, the Ledger on
      its owner image after ledger-switch, the portal on an image), names unchanged (a fixture, not a prediction of
      the post-writer names).
    Ids: fresh uuids per call; project/environment: AUTHORIZED_TARGET. Returns (export, ids) with ids =
    {'services': {name: id}, 'volumes': {owner: id}}."""
    import copy
    import uuid
    import freeze_plan as fp
    expect = fp.plan_expect()
    names = sorted(fp.EXISTING + fp.NEW)
    # ids (optional): {'services': {name: id}, 'volumes': {owner: id}}, e.g. a frozen plan's target (the export of
    # the same production after sitting 1); fresh uuids otherwise.
    sids = dict(ids["services"]) if ids else {n: str(uuid.uuid4()) for n in names}
    vids = dict(ids["volumes"]) if ids else {n: str(uuid.uuid4()) for n in sorted(K.freeze_plan.OWNERS + K.freeze_plan.NEW_VOLUMES)}
    volumes, services = [], []
    for n in sorted(vids):
        # Round 16: volume name and state are not in the r14 facts file (not reported): null.
        volumes.append({"id": vids[n], "name": None, "state": None, "region": "us-west2", "sizeMB": 5000,
                        "mountedOn": {"serviceId": sids[n], "serviceName": n, "mountPath": expect["mount"][n]},
                        "stagedChangeCount": 0})
    for n in names:
        if n in ("ledger", "orchestrator", "detection", "stripe-gateway"):
            source = {"repo": "DarksiedCEO/zbm-zbc", "branch": "main" if kind == "sitting" else "production"}
            if n == "ledger" and kind == "admission":
                source = {"image": _IMAGE["ledger"]}
            deploy = {"healthcheckPath": "/health", "healthcheckTimeout": 120, "drainingSeconds": 15}
            if n == "ledger":
                deploy.update(requiredMountPath="/data", runtime="V2",
                              multiRegionConfig={"us-west2": {"numReplicas": 1}})
        elif n == "client-portal":
            source = None if kind == "sitting" else {"image": "ghcr.io/darksiedceo/zbm-portal@sha256:" + "d" * 64}
            deploy = dict(_PLATFORM) if kind == "sitting" else {**_PLATFORM, "healthcheckPath": "/health"}
        else:
            source = {"image": _IMAGE[n]}
            deploy = copy.deepcopy(_ADMIN_DEPLOY if n in expect["start_command"] or n == "compliance"
                                   else _OWNER_DEPLOY)
            if n in expect["start_command"]:
                deploy["startCommand"] = expect["start_command"][n]
            if n == "legal":
                deploy.update(_PLATFORM)
        vol = [{"id": vids[n], "mountPath": expect["mount"][n]}] if n in vids else []
        # Round 16: every field explicit. Service state is not in the r14 facts file: null (not reported). Build
        # blocks as reported: legal's DOCKERFILE block (facts: builder, watchPatterns, buildEnvironment V3,
        # dockerfilePath; the path and pattern values here are fixture values), the portal's RAILPACK/V3 (addendum);
        # the others are not in the facts file ({} in this fixture: a Mac dry-run item).
        build = dict(_BUILD.get(n, {}))
        services.append({"service": {"id": sids[n], "name": n, "state": None}, "staged": False,
                         "config": {"source": source, "deploy": deploy, "build": build,
                                    "volumeMounts": {v["id"]: {"mountPath": v["mountPath"]} for v in vol}},
                         "stagedChanges": [], "variableNames": list(_LIVE_NAMES[n]), "volumes": vol,
                         "domains": {"serviceDomains": list(_DOMAINS.get(n, [])), "customDomains": []},
                         "tcpProxies": [],
                         "latestDeployment": ({"id": _LATEST[n][0], "at": _LATEST[n][1], "status": "SUCCESS"} if n in _LATEST else None)})
    export = {"schema": 1, "captured_at": captured or captured_at(), "authority": "live-shape-fixture",
              # Round 16: the environment-level facts are not in the r14 facts file: null (not reported).
              "environment": {"project": {"id": K.provision_operator.AUTHORIZED_TARGET["project_id"],
                                          "name": "zbm-zbc", "workspaceName": None},
                              "environment": {"id": K.provision_operator.AUTHORIZED_TARGET["environment_id"],
                                              "name": "production", "isEphemeral": None},
                              "staged": False, "region": None,
                              "services": [{"id": sids[n], "name": n} for n in names], "volumes": volumes,
                              "buckets": None, "sharedVariableNames": None},
              "services": services, "limitations": []}
    return export, {"services": sids, "volumes": vids}


# Round 14 (rt-mutagen M39/M42 high, rt-counterfeit vacuous-success-condition:runner2_support:542; brief item 1): the
# test "production" exports are built INDEPENDENTLY of the runner's expected_after: from the RAW baseline export the
# plan was frozen from, with the plan's documented changes applied to the raw JSON by this builder's own code. The raw
# baseline is found by its sha256 (the frozen plan's baseline_sha256): a transparent recorder around
# freeze_plan.freeze keeps every raw baseline a test freezes (it calls the real freeze and returns its result as is).
_RAW_BASELINES = {}
_FROZEN = []  # every sitting plan frozen in this process, newest last (binding_for finds its run's plan by ids)


def _frozen_for(ids):
    """The newest sitting plan frozen in this process whose target service ids are `ids`' (None if none)."""
    for f in reversed(_FROZEN):
        t = f.get("target") or {}
        if f.get("kind") == "sitting" and t.get("services") and all(ids.get(n) == i for n, i in t["services"].items()):
            return f
    return None


def _record(module):
    """Wrap module.freeze (the test-imported freeze_plan and the runner's snapshot copy are two module objects)."""
    real = module.freeze
    if getattr(real, "_records_raw", False):
        return

    def freeze(baseline_raw, *args, **kwargs):
        out = real(baseline_raw, *args, **kwargs)
        _RAW_BASELINES[out["baseline_sha256"]] = baseline_raw
        _FROZEN.append(out)
        return out
    freeze._records_raw = True
    module.freeze = freeze


import freeze_plan as _fp  # noqa: E402  (deploy/gate5 is on sys.path: sitting_runner was imported above)
_record(_fp)
_record(sr.freeze_plan)

# The documented post-repoint source of the four repo-sourced services (docs/deploy/railway.md, checklist): literal
# here on purpose (not read from the runner or phase_templates).
REPOINT_SERVICES = ("detection", "ledger", "orchestrator", "stripe-gateway")
REPOINT_SOURCE = {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}
_IDS_ONLY = ("projectId", "environmentId", "serviceId", "staged", "skipDeploys")


def _apply_oracle(by_name, operations):
    """oracle_facts operations applied to the raw export JSON, by this module's own code."""
    for tool, role, a in operations:
        o = {"tool": tool}
        x = by_name[role]
        cfg = x["config"]
        if o["tool"] == "connect_service_source":
            cfg["source"] = {"image": a["image"]}
        elif o["tool"] == "update_service":
            dep = cfg.get("deploy") or {}
            for k, v in a.items():
                if k in _IDS_ONLY:
                    continue
                if k == "limits":
                    dep["limitOverride"] = {"containers": {"cpu": v["vCPUs"],
                                                           "memoryBytes": int(round(v["memoryGB"] * 10 ** 9))}}
                elif v is None:
                    dep.pop(k, None)
                else:
                    dep[k] = v
            cfg["deploy"] = dep
        elif o["tool"] == "set_variables":
            x["variableNames"] = sorted(set(x["variableNames"]) | set(a["variables"]))
        elif o["tool"] == "delete_variables":
            x["variableNames"] = sorted(set(x["variableNames"]) - set(a["names"]))
        elif o["tool"] == "generate_domain":
            x["domains"] = {"serviceDomains": ["portal-example.up.railway.app:%d" % a["targetPort"]], "customDomains": []}
        else:
            raise AssertionError("independent_export: unknown operation " + o["tool"])


def independent_export(frozen, converged=False, captured=None, repointed=True):
    """Production as the plan says it is after production-branch-repoint (repointed) and, when converged, after the
    closed-configuration commit: the raw baseline export with (1) the four repo services' source set to
    DarksiedCEO/zbm-zbc@production, (2) the oracle's closed-configuration operations applied to the raw JSON
    (connect_service_source: source = {image}; update_service: each setting set, a null setting removed, limits as
    Railway reports them: limitOverride.containers {cpu = vCPUs, memoryBytes = memoryGB * 10**9}; set_variables: names added; delete_variables:
    names removed), (3) nothing staged. Never calls the runner's expected_after, compare or export model."""
    import copy
    import json
    raw = _RAW_BASELINES.get(frozen["baseline_sha256"])
    assert raw is not None, "independent_export: the plan's raw baseline was not frozen in this process"
    b = copy.deepcopy(json.loads(raw))
    b["captured_at"] = captured or captured_at()
    if repointed:
        for x in b["services"]:
            if x["service"]["name"] in REPOINT_SERVICES:
                x["config"]["source"] = dict(REPOINT_SOURCE)
                i, at = running(frozen)[x["service"]["name"]]
                x["latestDeployment"] = {"id": i, "at": at, "status": "SUCCESS"}
    if converged:
        by_name = {x["service"]["name"]: x for x in b["services"]}
        # Round 17 (class F): the operations are oracle_facts' literals, never the plan's own (so a wrong value in the
        # plan gives an export the runner refuses), plus the one documented delete where the baseline has the name.
        _apply_oracle(by_name, (*O.OPERATIONS["closed-configuration"], O.FROZEN_DELETE))
        deployed_now(b, O.CONVERGE_PHASE_ROLES)
        compliance_stopped(b)
    for x in b["services"]:
        x["stagedChanges"] = []
        x["staged"] = False
    b["environment"]["staged"] = False
    for v in b["environment"]["volumes"]:
        v["stagedChangeCount"] = 0
    return b


WRITER_FACTS = {"secret-provision": {"completed_names": sorted(O.REHEARSED_WRITES), "writer_state_sha256": "0" * 64}}
PORTAL_IMAGE = "ghcr.io/darksiedceo/zbm-portal@sha256:" + "d" * 64


def live_proof(frozen, run_dir):
    """Round 19: what a secret-commit close states about the names in production, read now. A test asks for it by name: nothing
    completes an evidence object behind a test's back."""
    return {"live_variable_names": live_names(frozen, run_dir), "live_names_captured_at": captured_at()}


def end_export(frozen, run_dir, captured=None):
    """Round 19 (class D): production as all of sitting 1 leaves it: the independent converged export, the names the writer
    recorded, then every later phase of the oracle's literals, with a published portal image and a domain as Railway gives one."""
    b = independent_export(frozen, converged=True, captured=captured)
    by_name = {x["service"]["name"]: x for x in b["services"]}
    for role, names in recorded_writer_names(run_dir).items():
        by_name[role]["variableNames"] = sorted(set(by_name[role]["variableNames"]) | set(names))
    phases = list(O.OPERATIONS)
    for ph in phases[phases.index("closed-configuration") + 1:]:
        _apply_oracle(by_name, O.OPERATIONS[ph])
    portal = by_name["client-portal"]
    assert portal["config"]["source"] == {"image": "<approved-public-portal-digest>"}
    portal["config"]["source"] = {"image": PORTAL_IMAGE}
    deployed_now(b, list(by_name), just_before=True)  # round 20 (H5): every service was changed by some step, and deployed after it
    return b


def plan_export(frozen, converged=False, captured=None, repointed=True):
    """Round 14: the independent export (independent_export); the round-12/13 name is kept for its many callers."""
    return independent_export(frozen, converged=converged, captured=captured, repointed=repointed)


def _converged_later(frozen):
    return plan_export(frozen, converged=True, captured=after_record())


def plan_values(due):
    """The closed-configuration phase's non-secret values: the literals of oracle_facts.OPERATIONS (round 17, class F:
    never phase_templates, so a wrong value in the plan is a failure here, not a new expectation)."""
    out = {}
    for tool, role, args in O.OPERATIONS["closed-configuration"]:
        values = args.get("variables", {}) if tool == "set_variables" else {}
        out.setdefault(role, {}).update({n: (str(due) if v == "<approved-first-due-unix-seconds>" else v)
                                         for n, v in values.items()})
    return out


def converged_values(due, captured=None):
    """Round 13/14: the converged_values_readback.py output: {captured_at, roles: {role: {name: value}}}."""
    return {"captured_at": captured or captured_at(59.5), "roles": plan_values(due)}


def closed_configuration_close(frozen, due, converged=None):
    """Round 12-14: the closed-configuration close evidence: staged readback (all 7 phase roles staged: a superset of
    the recorded converge roles), the D12 first due, converged_export and converged_values (both captured more than
    CAPTURE_SKEW after the begin record: stamped 59.5 s ahead, built >= 0.6 s after the begin)."""
    exp = converged if converged is not None else _converged_later(frozen)
    return {"staged_services": phase_roles(frozen, "closed-configuration"), "unrelated_staged_changes": 0,
            "readback_matches_frozen_plan": True, "captured_at": exp["captured_at"], "backup_first_due_utc_seconds": due,
            "converged_export": exp, "converged_values": converged_values(due, captured=exp["captured_at"])}


def _data(path):
    from pathlib import Path
    return Path(path).read_bytes()


def _text(path):
    from pathlib import Path
    return Path(path).read_bytes().decode("utf-8", "surrogateescape")


NEVER_REPLACED = [{"deployment_status": "CRASHED", "stopped_at": "config.load"}]  # the guard of a Compliance that was deployed once


def with_every_row(argv, frozen_path, write):
    """Round 23 (N15): the guard as the checklist asks for it: the latest deployment of Compliance, and one row REMOVED, stopped at config.load, for each
    that was replaced. How many there were is counted here from the files: the plan (what the freeze saw), the records of the run and the export beside
    the guard. Only a guard with exactly the row of the latest is completed: one a test wrote in another way goes to the runner as it is."""
    import json
    from pathlib import Path
    if argv[:2] not in (["begin", "secret-commit"], ["begin", "compliance-commission"]) or not {"--evidence", "--production-export", "--run"} <= set(argv):
        return argv
    i = argv.index("--evidence") + 1
    try:
        g, export, plan = (json.loads(_text(x)) for x in (argv[i], argv[argv.index("--production-export") + 1], frozen_path))
        if type(g) is not dict or g.get("compliance_deployments") != NEVER_REPLACED:
            return argv
        shown = [((json.loads(_text(f))["facts"] or {}).get("ids") or {}).get("deployment", {}).get("compliance") for f in sorted(Path(argv[argv.index("--run") + 1]).glob("rec-*.json"))]
        ids = {x[0].casefold() for x in [plan["seen_at_freeze"].get("compliance"), *shown] if x}
        latest = next(x["latestDeployment"] for x in export["services"] if x["service"]["name"] == "compliance")["id"].casefold()
    except (ValueError, OSError, KeyError, TypeError, StopIteration):  # a file or a run the test broke: the runner says so itself
        return argv
    gone = [{"deployment_status": "REMOVED", "stopped_at": "config.load"} for _ in ids - {latest}]
    return argv[:i] + [write({**g, "compliance_deployments": NEVER_REPLACED + gone})] + argv[i + 1:] if gone else argv


def types_the_phrase():
    """Round 25 (the guard rule): at a question that names a phrase, a person types exactly that phrase. Without it a test has no terminal, and nothing is typed."""
    import re
    from unittest.mock import patch
    return patch.object(sr, "ask", lambda prompt: re.search('Type exactly "([^"]+)"', prompt).group(1))


def with_portal_health(ev):
    """The close file of a sitting's capacity with portal_health_read_from: the domain its own export shows. For the fixtures that build such a file; no helper completes a close."""
    if type(ev) is not dict or "end_state_export" not in ev or "portal_health_read_from" in ev:
        return ev
    portal = next((s for s in ev["end_state_export"].get("services", []) if s["service"]["name"] == "client-portal"), None)
    shown = ((portal or {}).get("domains") or {}).get("serviceDomains") or ["portal-example.up.railway.app:8480"]  # an export without one is refused for that
    return {**ev, "portal_health_read_from": "https://" + str(shown[0]).split(":")[0] + "/health"}


def and_every_row(build):
    """build's arguments of a begin, its guard with a row for every deployment of Compliance."""
    return lambda argv, frozen_path, write: with_every_row(build(argv, frozen_path, write), frozen_path, write)


@and_every_row
def with_converge_evidence(argv, frozen_path, write):
    """Round 12 test seam for the lane Base classes' call(): `begin closed-configuration` without --evidence gets the
    CONVERGE pre-evidence it now needs: a production export on the plan's target, stamped 20 s after the runner's own
    clock (sr.dt, so a test's fake clock is honoured: after the run's last record, inside the 60 s skew). write(obj)
    returns the evidence file path. A test that passes its own --evidence is left alone."""
    import json
    if argv[:2] == ["begin", "closed-configuration"] and "--evidence" not in argv and hasattr(sr, "converge_begin"):
        frozen = json.loads(_text(frozen_path))
        now = sr.dt.datetime.now(sr.dt.timezone.utc) + sr.dt.timedelta(seconds=20)  # the runner's clock seam (tests patch sr.dt)
        argv = argv + ["--evidence", write(plan_export(frozen, captured=now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")))]
    if argv[:2] == ["begin", "production-branch-repoint"] and "--evidence" not in argv:
        # Round 20 (H4): the images the four services run before the step. A test of the missing file calls sr.main itself.
        now = sr.dt.datetime.now(sr.dt.timezone.utc) + sr.dt.timedelta(seconds=20)
        frozen = json.loads(_text(frozen_path))
        if frozen.get("kind") == "sitting":
            argv = argv + ["--evidence", write({**images_before(frozen), "captured_at": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")})]
    if argv[:2] == ["begin", "compliance-commission"] and "--evidence" in argv and "--run" in argv and "--production-export" not in argv:
        from pathlib import Path
        try:
            argv = argv + ["--production-export", write(commission_export(json.loads(_text(frozen_path)), Path(argv[argv.index("--run") + 1])))]
        except Exception:  # noqa: BLE001 - a run or a plan the test broke: the runner says so itself
            pass
    if argv[:2] == ["begin", "compliance-commission"] and "--evidence" in argv and "--run" in argv:
        # Round 19: the guard as the tests build it lists five names; the real one lists all Compliance has at that point.
        i = argv.index("--evidence") + 1
        from pathlib import Path
        try:
            g = json.loads(_data(argv[i]))
        except (ValueError, OSError):
            return argv
        if type(g) is dict and g.get("compliance_variable_names") == SHORT_GUARD_NAMES:
            whole = guard_names(Path(argv[argv.index("--run") + 1]), json.loads(_text(frozen_path)))
            return argv[:i] + [write({**g, "compliance_variable_names": whole})] + argv[i + 1:]
    if argv[:2] == ["begin", "secret-commit"] and "--evidence" in argv and "--run" in argv:
        from pathlib import Path
        i = argv.index("--evidence") + 1  # round 21: the guard shows the whole list of names, as the export beside it does
        try:
            g = sr.strict_json(_data(argv[i]), "EVIDENCE")[1]
            if type(g) is dict and g.get("compliance_variable_names") == SHORT_GUARD_NAMES:
                argv = argv[:i] + [write({**g, "compliance_variable_names": guard_names(Path(argv[argv.index("--run") + 1]), json.loads(_text(frozen_path)))})] + argv[i + 1:]
        except Exception:  # noqa: BLE001 - a file or a run the test broke: the runner says so itself
            pass
    if argv[:2] == ["begin", "secret-commit"] and "--evidence" in argv:
        # Round 17/18: a test that gives exactly the well-formed guard gets the production export begin needs, as its own
        # file; a test's own {guard fields, production_export} object is given as the two files it stands for.
        i = argv.index("--evidence") + 1
        try:
            g = sr.strict_json(_data(argv[i]), "EVIDENCE")[1]  # malformed guards stay as the test wrote them
        except (ValueError, OSError):
            return argv
        if type(g) is dict and set(g) == set(O.GUARD_KEYS) | {"production_export"} and "--production-export" not in argv:
            return argv[:i] + [write({k: v for k, v in g.items() if k != "production_export"}), "--production-export",
                               write(g["production_export"])] + argv[i + 1:]
        if type(g) is dict and set(g) == set(O.GUARD_KEYS) and "--production-export" not in argv:
            from pathlib import Path
            run_dir = Path(argv[argv.index("--run") + 1]) if "--run" in argv else None
            if run_dir is None:
                return argv
            export = commit_guard(json.loads(_text(frozen_path)), g, run_dir)["production_export"]
            argv = argv[:i + 1] + ["--production-export", write(export)] + argv[i + 1:]
    if argv[:1] == ["close"] and argv[1] in COMMITTED and "--evidence" in argv and "--run" in argv and "FAIL" not in argv:
        # Round 21 (B2): when the operator committed: here right after the begin, before anything the evidence shows was deployed.
        from pathlib import Path
        i = argv.index("--evidence") + 1
        try:
            ev, run_dir = sr.strict_json(_data(argv[i]), "EVIDENCE")[1], Path(argv[argv.index("--run") + 1])
            m, sha = sr.load_manifest(run_dir)
            begun = [r["at"] for r in sr._load_chain(run_dir, m, sha) if (r["step"], r["status"]) == (argv[1], "UNKNOWN")]
        except Exception:  # noqa: BLE001 - a file or a run the test broke: the runner says so itself
            return argv
        if begun and type(ev) is dict and "committed_at" not in ev:
            at = _dt.datetime.fromisoformat(begun[-1]) + _dt.timedelta(microseconds=1)
            stamp = lambda n: (at + _dt.timedelta(microseconds=n)).astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # noqa: E731
            ev = {**ev, "committed_at": stamp(0)}
            if argv[1] == "compliance-commission" and "passes" in ev:  # round 28 (D11): the deployment that empties the start command
                ev = {"after_the_one_shot": {"deployment_id": deployment_id(), "deployment_created_at": stamp(1), "start_command": None, "log_ends_at": "config.load", "captured_at": captured_at()}, **ev}
            if argv[1] == "closed-configuration" and "converged_export" in ev and "own_start_commands" not in ev:
                ev = with_own_start_commands(ev)
            argv = argv[:i] + [write(ev)] + argv[i + 1:]
    if argv[:2] == ["close", "schedule-activation"] and "--evidence" in argv and "FAIL" not in argv:
        i = argv.index("--evidence") + 1
        try:
            ev = sr.strict_json(_data(argv[i]), "EVIDENCE")[1]
            if set(ev) == {"cron", "trigger_launch_enabled", "first_due_utc_seconds", "captured_at"}:
                runs = trigger_runs(ev)
                all_logs = activation_logs(due=ev["first_due_utc_seconds"])
                logs = {n: {**all_logs[n], "captured_at": captured_at(), **opened_by(argv, n)} for n in ("observer", "coordinator")}
                argv = argv[:i] + [write({**ev, "trigger_runs": runs, "supervisor_logs": logs})] + argv[i + 1:]
        except Exception:  # noqa: BLE001 - a file the test broke: the runner says so itself
            return argv
    if argv[:1] == ["close"] and argv[1] in TWO_FILES and "--evidence" in argv and "--run" in argv and "--production-export" not in argv and "FAIL" not in argv:
        try:
            ev = sr.strict_json(_data(argv[argv.index("--evidence") + 1]), "EVIDENCE")[1]
            argv = [*argv, "--production-export", write(close_export(_json.loads(_text(frozen_path)), argv[argv.index("--run") + 1], argv[1], ev))]
            if "coordinator" in (ev.get("supervisor_logs") or {}):  # read after the export (round 32)
                for n in ("observer", "coordinator") if argv[1] == "schedule-activation" else ("coordinator",):
                    ev["supervisor_logs"][n]["captured_at"] = captured_at()
                argv[argv.index("--evidence") + 1] = write(ev)
        except Exception:  # noqa: BLE001 - a file or a run the test broke: the runner says so itself
            return argv
    return argv


# Round 30, by hand: the closes that take a production export of their own.
TWO_FILES = ("production-branch-repoint", "merge", "secret-commit", "compliance-commission", "ledger-switch", "routing", "owner-limits", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance",
             "owner-activation:finance", "owner-activation:seo", "control-activation", "crash-notification", "schedule-activation", "portal")


def activation_logs(owner=None, due=None, receipt="receipt-synthetic-0001"):
    """Option B: supervisor_logs of an owner-activation (owner), or of control-activation: what the repaired images write when all is well. Each row a new deployment."""
    import json
    at, names = captured_at(), (owner,) if owner else ("coordinator", "observer", "ledger", "legal", "compliance", "finance", "seo")
    words = {"coordinator": [{"member": None, "open": False, "phase": "INITIALIZING", "reason": "FIRST_START", "run": "cold-" + "0" * 32, "who": "coordinator"},
                             {"member": None, "open": True, "phase": "OPEN", "reason": "OPENED", "run": "cold-" + "0" * 32, "who": "coordinator"}],
             "observer": [{"expected_due": due, "reason": "ARMED", "who": "observer"},
                          {"event": "test-0001", "primary": "ACCEPTED", "provider_message_ids": [receipt, receipt + "-second"], "reason": "ALERT", "secondary": "ACCEPTED", "who": "observer"}]}
    out = {}
    for n in names:
        i = deployment_id()
        shut = {"boot": sr.sha((n + i).encode())[:32], "fenced": False, "member": n, "phase": "CLOSED", "reason": "NEW", "who": "owner"}
        lines = words.get(n) or [shut, *([] if owner else [{**shut, "phase": "OPEN", "reason": "PUBLISH"}])]
        out[n] = {"deployment_id": i, "deployment_created_at": at, "captured_at": captured_at(), "lines": ["ZBM_BACKUP " + json.dumps(x, sort_keys=True) for x in lines]}
    if "coordinator" in out:  # the last one that is read
        out["coordinator"]["captured_at"] = captured_at()
    return out


def opened_by(argv, name):
    """The deployment of the coordinator or the observer that the run was shown at control-activation: nobody deployed it since."""
    from pathlib import Path
    d = Path(argv[argv.index("--run") + 1])
    facts = [r["facts"] for r in sr._load_chain(d, *sr.load_manifest(d)) if (r["step"], r["status"]) == ("control-activation", "PASS")]
    i, at = facts[-1]["ids"]["deployment"][name][:2]
    return {"deployment_id": i, "deployment_created_at": at}


def with_receipt(ev, receipt):
    """The file of control-activation with another receipt, in the log of the observer too."""
    import copy
    import json
    ev = {**copy.deepcopy(ev), "alert_delivery_receipt_id": receipt}
    lines = ev["supervisor_logs"]["observer"]["lines"]
    lines[-1] = "ZBM_BACKUP " + json.dumps({**json.loads(lines[-1].split(" ", 1)[1]), "provider_message_ids": [receipt, "second"]}, sort_keys=True)
    return ev


def close_export(frozen, run_dir, step, ev, begun=None):
    """Production right after the step, as an honest export shows it: what the evidence file names, a new deployment of every other service the step changes, and of the rest the one the run was shown last."""
    from pathlib import Path
    run_dir = Path(run_dir)
    m, sha = sr.load_manifest(run_dir)
    chain = sr._load_chain(run_dir, m, sha)
    e = plan_export(frozen, captured=captured_at()) if step in ("production-branch-repoint", "merge") else commission_export(frozen, run_dir)
    run = _types.SimpleNamespace(m=m, chain=chain)
    since = _dt.datetime.fromisoformat(begun or [r["at"] for r in chain if (r["step"], r["status"]) == (step, "UNKNOWN")][-1])  # begun: for a file whose form alone is asked, in a run where the step is not begun
    times = ev.get("committed_at")
    times = max([_dt.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (times.values() if type(times) is dict else [times] if times else [])], default=since)
    shown_last = lambda ld: _dt.datetime.fromisoformat(ld["at"].replace("Z", "+00:00")) if ld else since  # noqa: E731 - the files of a test can be stamped a little ahead
    new = lambda ld: {"id": deployment_id(), "at": (max(times, since, shown_last(ld)) + _dt.timedelta(microseconds=2)).astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "status": "SUCCESS"}  # noqa: E731
    rows = {n: r for n, r in (ev.get("services") or {}).items()} if type(ev.get("services")) is dict else {}
    rows |= ev.get("supervisor_logs") or {}
    rows |= {"compliance": ev["after_the_one_shot"]} if "after_the_one_shot" in ev else {"backup-trigger": ev["trigger_runs"]} if "trigger_runs" in ev else {"backup-trigger": ev} if step == "crash-notification" else {}
    for n, shown in sr.deployments_seen(sr.known_before(frozen, run)).items():  # what this run saw last still stands there
        i, at, _ = max(shown, key=lambda x: _dt.datetime.fromisoformat(x[1].replace("Z", "+00:00")))
        next(s for s in e["services"] if s["service"]["name"] == n)["latestDeployment"] = {"id": i, "at": at, "status": "SUCCESS"}
    changed = sr.services_changed(frozen, run, step) if step not in ("production-branch-repoint", "merge", "crash-notification") else set()
    for s in e["services"]:
        n = s["service"]["name"]
        if n == "client-portal" and step == "portal":
            s["config"]["source"], s["latestDeployment"] = {"image": "example/portal@sha256:" + "5" * 64}, new(s["latestDeployment"])
        elif n in rows:
            s["latestDeployment"] = {"id": rows[n]["deployment_id"], "at": rows[n]["deployment_created_at"], "status": "CRASHED" if step == "crash-notification" else "SUCCESS"}
        elif n in changed and n != "client-portal":
            s["latestDeployment"] = new(s["latestDeployment"])
    compliance = next(s for s in e["services"] if s["service"]["name"] == "compliance")["latestDeployment"]
    if compliance is not None:
        runs = step in ("owner-activation:compliance", "owner-activation:finance", "owner-activation:seo", "control-activation", "crash-notification", "schedule-activation", "portal")
        compliance["status"] = "SUCCESS" if runs else "CRASHED"
    return {**e, "captured_at": captured_at()}


# By hand, from the frozen phase closed-configuration.
ADMIN_COMMANDS = {n: "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py " + word for n, word in (("coordinator", "coordinator"), ("observer", "observer"), ("backup-trigger", "trigger"))}


def with_own_start_commands(ev):
    """Round 28 (item 51): what the page of the newest deployment of each admin role shows, for a close file that a test built before this was asked for."""
    newest = {s["service"]["name"]: (s["latestDeployment"] or {}).get("id") for s in ev["converged_export"]["services"]}
    return {**ev, "own_start_commands": {"captured_at": ev["converged_export"]["captured_at"],
                                         "services": {n: {"deployment_id": newest[n], "start_command": c} for n, c in ADMIN_COMMANDS.items()}}}


def trigger_runs(ev):
    """The deployment that takes cron and launch over: made just after the readback of the file."""
    at = _dt.datetime.fromisoformat(ev["captured_at"].replace("Z", "+00:00"))
    stamp = lambda n: (at + _dt.timedelta(microseconds=n)).astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # noqa: E731
    return {"deployment_id": deployment_id(), "deployment_created_at": stamp(1), "start_command": ADMIN_COMMANDS["backup-trigger"], "captured_at": stamp(2)}


COMMITTED = ("closed-configuration", "secret-commit", "compliance-commission", "routing", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance",
             "owner-activation:finance", "owner-activation:seo", "control-activation", "portal")


def writer_pipes(case):
    """Round 20: the writer's main refuses unless it was started with the runner's two open pipes: the arguments that name two."""
    import os
    fds = [*os.pipe(), *os.pipe()]
    for fd in fds:
        case.addCleanup(os.close, fd)
    return ["--ready-fd", str(fds[1]), "--go-fd", str(fds[2])]


def begun_at(run_dir, plan_path, name):
    """Round 12: every step before `name` PASS (chain_pass) and `name` begun (its UNKNOWN record)."""
    names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
    chain_pass(run_dir, plan_path, *names[:names.index(name)])
    return chain_begin(run_dir, plan_path, name)


def inventory_export(frozen, binding=None, captured=None):
    """R14-Q1: secret-provision's pre-evidence: production after closed-configuration (independent_export,
    converged), nothing staged, with each service's variable names exactly the binding's when one is given (round 15:
    else the converged names, which binding_for lists for a frozen run), captured now."""
    e = independent_export(frozen, converged=True, captured=captured or after_record())  # round 17: > last record + 60 s
    if binding is None:
        return e  # round 15: the converged names themselves (binding_for lists these for a frozen run)
    names = {r: sorted(row["names"]) for r, row in binding["services"].items()}
    for x in e["services"]:
        x["variableNames"] = list(names.get(x["service"]["name"], []))
    return e


def began(fake, writes=1):
    """R14-Q1 test seam: a fake writer launch that first reports READY (the runner records UNKNOWN and takes the
    latch: on_ready), then behaves as `fake(args, timeout)` did before R14-Q1."""
    def run(args, timeout, on_ready=None):
        if on_ready is not None:
            on_ready(writes)
        return fake(args, timeout)
    return run


def adopt_fake_names(case, f, head=None):
    """Round 15 (secret-provision's inventory must equal the converged state, brief item 2): a test that drives the
    writer with the main suite's Fake production (test_provision_operator.Fake) must freeze its plan from a baseline
    that already carries Fake's names, since production at secret-provision is the baseline plus the
    closed-configuration phase. client-portal stays EMPTY (D01): its names and values are removed from Fake (the
    writer then generates its roles). The plan is frozen again and written to case.plan (call before any history);
    Fake's binding then lists exactly the converged names (independent_export). Returns f."""
    import json
    portal = "client-portal"
    f.binding["services"][portal]["names"] = []
    f.data[portal] = {k: v for k, v in f.data[portal].items() if k.startswith("RAILWAY_")}
    names = {r: set(row["names"]) for r, row in f.binding["services"].items()}
    for s in case.baseline["services"]:
        n = s["service"]["name"]
        if n != portal:
            s["variableNames"] = sorted(set(s["variableNames"]) | names.get(n, set()))
    case.baseline["authority"] = "synthetic-fake"  # round 16: the literal custody list for this shape (oracle)
    case.frozen = _fp.freeze(json.dumps(case.baseline), head or reviewed_head())
    case.plan.write_text(json.dumps(case.frozen))
    conv = {x["service"]["name"]: sorted(x["variableNames"])
            for x in independent_export(case.frozen, converged=True)["services"]}
    for r, row in f.binding["services"].items():
        row["names"] = conv.get(r, [])
    for role, values in plan_values(1798023600).items():  # the phase's non-secret values, as production holds them
        for n, v in values.items():
            f.data[role].setdefault(n, v)
    return f


def named_checks(step):
    """Round 16 (REDESIGN B): an attestation's named checks: the LITERAL oracle copy of the printed step text."""
    return list(O.NAMED_CHECKS.get(step, ()))  # a non-attestation step has none (callers may build it eagerly)


def phase_roles(frozen, phase_name):
    """Round 16 (REDESIGN B): the roles the closed-configuration phase operates on: the LITERAL oracle list."""
    assert phase_name == "closed-configuration"
    return list(O.CONVERGE_PHASE_ROLES)


# ---- round 25: what stands on the screen, checked wherever a refusal leaves a command, in whatever test of the suite
SAYS_IT_AGAIN = _re.compile(r"(?:same|this) (?:begin|close|command)(?: \w+)? again|give the same (?:begin|command)", _re.I)
DOES_NOT_KNOW = _re.compile(r"[Nn]othing (?:was|is|has been) (?:begun|closed|written|recorded|stopped|done|lost)|[Nn]o step was begun|recorded as (?:failed|closed|begun)")
RESTORES = _re.compile(r"damaged|put (?:it|them|the (?:exact|whole|original)|back)", _re.I)
INVENTED = _re.compile(r"[A-Z]|[a-z ]+|KILLED_HERE")  # a refusal a test makes up; no code of ours is one letter or a word in small letters
ALONE = [True]  # a test with several processes on one run sets it to False: what is new on the disk may then be another one's
SEEN = os.environ.get("GATE5_SEEN_CODES")  # a file outside the checkout: every code that reached a screen is written there, one a line, over all processes of a run of the suite


def records_of(run):
    """[(name, status)] of the records on the disk, whoever reads them."""
    out = []
    for f in sorted(Path(run).glob("rec-*.json")) if run is not None else ():
        try:
            out.append((f.name, _json.loads(f.read_text())["status"]))
        except (ValueError, OSError, KeyError, TypeError):
            out.append((f.name, "?"))
    return out


def beside_records(run):
    """What a command can write beside its records (round 26, INQ-2, CF4): the doubt files of the run, the claims of its evidence, and its one-time latches."""
    if run is None:
        return set()
    out = {f.name for f in Path(run).glob("guard-doubt-*.json")}
    try:
        run_id = _json.loads((Path(run) / "manifest.json").read_text())["run_id"]
        for f in sr.registry_dir().iterdir() if sr.registry_dir().is_dir() else ():
            if not f.name.startswith(".") and run_id in f.read_text():
                out.add("claim " + f.name)
    except (ValueError, OSError, KeyError, TypeError):
        return out
    return out | {"latch " + k for k, v in getattr(sr.KEYSTORE, "onetime", {}).items() if v == run_id}


def on_the_screen(e, before, after, more=frozenset()):
    """The rules for every refusal that is printed. None, or what is wrong. before, after: records_of the run. more: what is new beside its records."""
    code, c = str(e), sr.credential_plan
    word = code.split(":")[0]
    lines = c.screen(code, getattr(e, "more", ()), getattr(e, "stands", None))
    if INVENTED.fullmatch(word):
        return None
    if SEEN:
        with open(SEEN, "a") as f:
            f.write(word + "\n")
    if any(x.get("how") == c.HOW_NONE for x in lines):
        return "no sentence for " + code
    empty = [k for x in lines for k in c.HOW_KEYS & set(x) if not x[k] or (k in ("how", "next") and (type(x[k]) is not str or len(x[k].split()) < 4))]
    if empty:
        return "%s has a line that is to say what to do, and says nothing: %s" % (code, sorted(empty))
    of_the_table = [x["how"] for x in lines if "how" in x and x not in list(getattr(e, "more", ()))]
    if of_the_table and not all(w in of_the_table[0] for w in meaning(code) or ()):
        return "%s has another sentence than the one it must have (%s): %s" % (code, meaning(code), of_the_table[0])
    stands = next((x["this_command"] for x in lines if "this_command" in x), None)
    words = " ".join(_json.dumps(v) for x in lines for k, v in x.items() if k != "this_command")
    if DOES_NOT_KNOW.search(words):
        return "%s says what the command did: %s" % (code, words)
    if word.startswith(tuple(c.LANDED)) and SAYS_IT_AGAIN.search(words.replace("do not give this command again", "")):
        return "%s is behind a record and says to give the command again: %s" % (code, words)
    if sr.no_answer(word) and RESTORES.search(words):
        return "%s is no answer and speaks of damage: %s" % (code, words)
    if ALONE[0] and stands == c.STANDS["nothing"] and [x for x in after if x not in before and x[1] in ("UNKNOWN", "PASS")]:
        return "%s says that nothing was recorded, and %s are new" % (code, [x for x in after if x not in before])
    if ALONE[0] and stands == c.STANDS["nothing"] and more:
        return "%s says that nothing was recorded, and %s are new" % (code, sorted(more))
    if stands in (c.STANDS["begun"], c.STANDS["closed"]) and ALONE[0] and before == after:
        return "%s says that the step is begun or closed, and no record is new" % code
    return None


def _watched(command, run_of_call):
    @functools.wraps(command)
    def go(*a, **k):
        run = run_of_call(*a, **k)
        before, beside = records_of(run), beside_records(run)
        try:
            return command(*a, **k)
        except sr.Refused as e:
            wrong = on_the_screen(e, before, records_of(run), beside_records(run) - beside)
            if wrong:
                raise AssertionError(wrong) from e
            raise
    return go


def _run_in(argv=None):
    argv = list(argv or ())
    return argv[argv.index("--run") + 1] if "--run" in argv[:-1] else None


sr.main = _watched(sr.main, _run_in)
