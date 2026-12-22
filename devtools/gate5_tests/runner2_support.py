"""Shared offline helpers for the Gate 5 sitting-runner tests (no TestCase here). Synthetic data only."""
import datetime as _dt
import os
import uuid as _uuid

import sitting_runner as sr

IMAGE = 'a' * 64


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


def chain_pass(run_dir, plan_path, *names, images=None, facts=None):
    """Record a legitimate begun-and-passed history for `names` in a bound run (creating the manifest if needed).

    This stands in for earlier steps a test does not exercise; it goes through the runner's own chained, HMAC'd,
    run-bound record writer, so the result is indistinguishable from a real history of this run and nothing else.
    """
    facts = dict(facts or {})
    run, frozen, plan_sha, code = sr.open_run(run_dir, plan_path, create=True)
    if run is None:
        m, m_sha = sr.create_manifest(run_dir, plan_sha, frozen, code)
        run = sr.Run(run_dir, m, m_sha, [])
    for n in names:
        run.append(n, 'UNKNOWN')
        f = facts.get(n)
        if n == 'production-branch-repoint' and f is None:
            f = {'images': images or {s: IMAGE for s in sr.pt.REPO_SOURCED}}
        if n == 'decisions' and f is None:
            f = decisions_facts()  # round 9: what a real decisions PASS records (DECISIONS_CHANGED reads it)
        run.append(n, 'PASS', facts=f)
    return run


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


def chain_begin(run_dir, plan_path, *names):
    """Round 7: leave `names` begun (an UNKNOWN record each) in a bound run, for tests that call a close verifier
    directly: a point-in-time readback must be captured after its step's UNKNOWN record."""
    run, _, _, _ = sr.open_run(run_dir, plan_path)
    for n in names:
        run.append(n, 'UNKNOWN')
    return run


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
    refuses a writer whose target is not the run's)."""
    baseline["environment"]["project"]["id"] = sr.provision_operator.AUTHORIZED_TARGET["project_id"]
    baseline["environment"]["environment"]["id"] = sr.provision_operator.AUTHORIZED_TARGET["environment_id"]
    return baseline


def binding_for(baseline, new_ids=None):
    """A valid synthetic writer binding for the run frozen from `baseline` (existing ids from it; new roles from
    new_ids, else fresh UUIDs), as the runner validates it before begin (R4-Q1)."""
    import uuid
    roles = sorted({s for s, n in sr.credential_plan.REQUIRED | set(sr.credential_plan.URLS)})
    ids = {s["service"]["name"]: s["service"]["id"] for s in baseline["services"]}
    ids.update((new_ids or {}).get("services", {}))
    return {**sr.provision_operator.AUTHORIZED_TARGET,
            "services": {r: {"id": ids.get(r) or str(uuid.uuid4()), "complete_names": True, "names": []}
                         for r in roles}}


def att(step, run_dir=None):
    """R4-Q4: the exact named attestation for an attestation step (its action text split into checks). Round 11b: the
    admission attestation also names its admission run (admission_run_id, the run id of run_dir's manifest)."""
    ev = {"result": "PASS", "checked": list(sr.attest_checks(step))}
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
    git("commit", "-qam", "lane")
    reviewed = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    (path / "f").write_text("lane\n")
    git("commit", "-qam", "squash")
    squash = git("rev-parse", "HEAD")
    # Round 7: the later main commit touches another file, so main's tip still holds the lane's change (a revert of
    # f is MERGE_REVERTED_ON_MAIN, tested separately).
    (path / "g").write_text("other\n")
    git("add", "g"); git("commit", "-qm", "unrelated")
    unrelated = git("rev-parse", "HEAD")
    return path, base, reviewed, squash, unrelated


_MERGE_FIXTURE = []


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


def merge_patches():
    """Patches pointing the runner's merge proof at the fixture repo and its base commit (start them in setUp)."""
    from unittest.mock import patch
    repo, base, _, _, _ = merge_fixture()
    # Round 6: the fixture's local main stands for the fetched origin/main.
    return [patch.object(sr, "GIT_REPO", repo, create=True), patch.object(sr, "MERGE_BASE_COMMIT", base, create=True),
            patch.object(sr, "MAIN_REF", "refs/heads/main", create=True)]


def reviewed_head():
    """Round 6: the fixture's reviewed lane head, pinned in test plans (freeze_plan.freeze(raw, reviewed_head()))."""
    return merge_fixture()[2]


def merge_evidence(services):
    """Round 5 merge close evidence: the readback, merge's exact named checks and the fixture's squash commit."""
    _, _, reviewed, squash, _ = merge_fixture()
    return {"services": services, "result": "PASS", "checked": list(sr.attest_checks("merge")),
            "main_merge_commit": squash, "reviewed_head_commit": reviewed}


def captured_at(ahead=20):
    """Round 7: a canonical captured_at for point-in-time readbacks. Fixtures are built before the step's begin (or
    before its predecessor's close) in many tests, so they are stamped `ahead` seconds from now: after those records
    and inside the runner's 60 s clock-skew allowance (sr.CAPTURE_SKEW)."""
    t = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=ahead)
    return t.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def begun_before(step, instant):
    """R10-Q1 (round 10b): a stand-in run context for a verifier called directly: `step` begun (an UNKNOWN record) one
    second before `instant` (the evidence's capture time), so the evidence is captured after the step's begin."""
    import types
    t = _dt.datetime.fromisoformat(instant.replace('Z', '+00:00')) - _dt.timedelta(seconds=1)
    return types.SimpleNamespace(chain=[{'step': step, 'status': 'UNKNOWN', 'at': t.isoformat()}])


def deployment_id():
    """Round 7: a fresh synthetic Railway deployment id (UUID) per readback row."""
    return str(_uuid.uuid4())
