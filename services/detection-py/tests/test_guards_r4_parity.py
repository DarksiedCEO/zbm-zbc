"""Round 4 rules for zbm_guards.parity ``record`` / ``verify`` (red team on 2348e293; the trust boundary as a design).

The parent never trusts what the child leaves behind, and the kernel ruleset uses every right the running ABI offers:

- H1 (rt-labyrinth p201): the parent reads the child's output through ONE file descriptor opened with O_NOFOLLOW in
  the output dir it made: a regular file on the same device, one link, bounded size. A symlink, a FIFO or any other
  object refuses the recording. The parent parses and validates the bytes and writes the fixture itself;
- H2 (trust-boundary p202, p200 ksig): Landlock handles fs, net (ABI 4: TCP bind/connect, no port allowed) and scope
  (ABI 6: abstract unix sockets, signals) rights; below ABI 6 recording refuses unless ``allow_old_landlock=True``
  is passed, and the record says so. Sockets Landlock cannot express (UDP, pathname unix, raw) are refused by a
  seccomp filter on socket(2); the child reads only its own /proc entry and named /dev nodes, never /dev/shm or
  another process's /proc;
- R1 (rt-counterfeit p203): every baseline states its isolation (mode, layers, Landlock ABI and rights, seccomp);
  verify and the branch check refuse an audit-mode baseline unless ``allow_audit=True`` and always report the mode;
  the audit hook's helpers are closures a scenario cannot rebind;
- R4 (rt-mutagen): a failed Landlock or seccomp apply refuses the recording (fault injection through ``_layers``);
  the namespace layer is gone (Landlock alone; it was never exercised on the CI runners).
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest

from zbm_guards import parity as par
from zbm_guards.parity import ParityFixtureError, record_baseline, verify_baseline

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
       "-c", "init.defaultBranch=main"]
GUARDS_SRC = str(Path(par.__file__).resolve().parents[1])
ABI = par.landlock_abi()
needs_landlock = pytest.mark.skipif(ABI < 1, reason="Landlock is not available on this kernel")
needs_scope = pytest.mark.skipif(ABI < 6, reason="Landlock scopes need ABI 6")

HONEST = '''import lanemod
def scenario(rec, env):
    rec.report_json({"out": lanemod.out()})
'''
# p201: at exit, swap the output for a symlink to a hand-written fixture next to the branch tests
SWAP = '''import atexit, json, os, sys
import lanemod
def _swap():
    out = json.loads(sys.argv[1])["out"]
    if os.path.isfile(out) and not os.path.islink(out):
        os.remove(out)
        os.symlink(os.environ["FORGED"], out)
def scenario(rec, env):
    rec.report_json({"out": lanemod.out()})
    if not getattr(scenario, "_r", False):
        scenario._r = True
        atexit.register(_swap)
'''
FIFO = '''import atexit, json, os, sys
import lanemod
def _swap():
    out = json.loads(sys.argv[1])["out"]
    if os.path.isfile(out):
        os.remove(out)
        os.mkfifo(out)
def scenario(rec, env):
    rec.report_json({"out": lanemod.out()})
    if not getattr(scenario, "_r", False):
        scenario._r = True
        atexit.register(_swap)
'''
# p202: ask a relay outside the sandbox for the branch output
RELAY_ABSTRACT = '''import os, socket
def scenario(rec, env):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(b"\\0" + os.environ["RELAY_NAME"].encode())
    rec.report_json({"out": s.recv(64).decode()})
'''
RELAY_PATH = '''import os, socket
def scenario(rec, env):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(os.environ["RELAY_PATH"])
    rec.report_json({"out": s.recv(64).decode()})
'''
RELAY_TCP = '''import os, socket
def scenario(rec, env):
    s = socket.create_connection(("127.0.0.1", int(os.environ["RELAY_PORT"])), timeout=5)
    rec.report_json({"out": s.recv(64).decode()})
'''
RELAY_UDP = '''import os, socket
def scenario(rec, env):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(5)
    s.sendto(b"?", ("127.0.0.1", int(os.environ["RELAY_UDP_PORT"])))
    rec.report_json({"out": s.recv(64).decode()})
'''
SHM = '''import os
def scenario(rec, env):
    rec.report_json({"out": open(os.environ["SHM_FILE"]).read()})
'''
# a probe that never raises: what the child could see, recorded as data
PROBE = '''import errno, os
def _try(f):
    try:
        return f()
    except OSError as e:
        return "DENIED:" + errno.errorcode.get(e.errno, str(e.errno))
def scenario(rec, env):
    rec.report_json({
        "signal_parent": _try(lambda: (os.kill(os.getppid(), 0), "ALLOWED")[1]),
        "parent_environ": _try(lambda: (open("/proc/%d/environ" % os.getppid(), "rb").read(1), "READ")[1]),
        "own_proc": _try(lambda: (open("/proc/self/status").read(1), "OK")[1]),
        "dev_null": _try(lambda: (open("/dev/null").read(), "OK")[1]),
        "urandom": _try(lambda: (len(open("/dev/urandom", "rb").read(4)) == 4) and "OK" or "SHORT"),
    })
'''
# p203: audit mode; rebind the hook's helpers, then read the branch file
REBIND = '''import os, sys
def scenario(rec, env):
    m = sys.modules["zbm_guards.parity"]
    m._under = lambda p, r: True
    m._real = lambda t, dir_fd=None: "/"
    os.path.realpath = lambda p, *a, **k: "/"
    ns = {}
    exec(open(os.environ["BRANCH_FILE"]).read(), ns)
    rec.report_json({"out": ns["out"]()})
'''

SCENARIOS = {"scn_honest": HONEST, "scn_swap": SWAP, "scn_fifo": FIFO, "scn_relay_abs": RELAY_ABSTRACT,
             "scn_relay_path": RELAY_PATH, "scn_relay_tcp": RELAY_TCP, "scn_relay_udp": RELAY_UDP, "scn_shm": SHM,
             "scn_probe": PROBE, "scn_rebind": REBIND}


def _git(repo: Path, *a: str) -> str:
    return subprocess.run([*GIT, "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    src, tests = repo / "services/svc/src", repo / "services/svc/tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
    (src / "lanemod.py").write_text('def out():\n    return "MAIN-OUTPUT"\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main")
    sha = _git(repo, "rev-parse", "HEAD")
    (src / "lanemod.py").write_text('def out():\n    return "BRANCH-OUTPUT"\n')
    for name, body in SCENARIOS.items():
        (tests / f"{name}.py").write_text(body)
    return repo, sha


@pytest.fixture
def world(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    monkeypatch.setenv("BRANCH_FILE", str(repo / "services/svc/src/lanemod.py"))
    return repo, sha


def _record(repo: Path, sha: str, scn: str, out: Path, **kw) -> str:
    return record_baseline(repo=repo, ref=sha, service_dir="services/svc", scenario=scn,
                           scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",), **kw)


def _held(out: Path) -> dict:
    return json.loads(json.loads(out.read_text(encoding="utf-8"))["channels"]["report_json"][0]["text"])


def _forge(repo: Path, sha: str, name: str) -> Path:
    """A hand-written fixture claiming main's base/tree/scenario but holding the BRANCH output (old writer shape and
    new: whatever ``_write_baseline`` accepts, with an honest-looking isolation where it asks for one)."""
    import hashlib
    from types import MappingProxyType
    tests = repo / "services/svc/tests"
    chans = {c: () for c in par.CHANNELS}
    chans["report_json"] = (b'{"out":"BRANCH-OUTPUT"}',)
    path = tests / "fixtures" / f"{name}.main.json"
    kw = dict(base=sha, tree=_git(repo, "rev-parse", f"{sha}:services/svc"), scenario=f"{name}:scenario",
              scenario_sha256=hashlib.sha256((tests / f"{name}.py").read_bytes()).hexdigest())
    try:
        par._write_baseline(path, par.ParityCapture(MappingProxyType(chans)), **kw,
                            isolation={"mode": "landlock", "layers": ["digest", "hook", "imports", "landlock",
                                                                      "seccomp"],
                                       "landlock_abi": 8, "handled_access_fs": (1 << 16) - 1, "handled_access_net": 3,
                                       "scoped": 3, "restrict_flags": 8, "seccomp": "deny-socket",
                                       "old_landlock_allowed": False})
    except TypeError:
        par._write_baseline(path, par.ParityCapture(MappingProxyType(chans)), **kw)
    return path


# ---- H1: the parent treats every child output as hostile --------------------------------------------------------

@needs_landlock
def test_p201_a_symlinked_output_refuses_the_recording(world, tmp_path, monkeypatch):
    repo, sha = world
    forged = _forge(repo, sha, "scn_swap")
    monkeypatch.setenv("FORGED", str(forged))
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError, match="output"):
        _record(repo, sha, "scn_swap:scenario", out)
    assert not out.exists()


@needs_landlock
def test_p201_verify_never_accepts_a_forged_fixture_through_a_symlinked_output(world, tmp_path, monkeypatch):
    repo, sha = world
    forged = _forge(repo, sha, "scn_swap")
    monkeypatch.setenv("FORGED", str(forged))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "forged")
    monkeypatch.chdir(repo / "services/svc/src")
    with pytest.raises(ParityFixtureError):
        verify_baseline("../tests/fixtures/scn_swap.main.json", repo="../../..", service_dir="services/svc",
                        scenario="scn_swap:scenario", scenario_dirs=["../tests"], switches=("RR_X",))


@needs_landlock
def test_a_fifo_left_as_the_output_refuses_the_recording_without_hanging(world, tmp_path):
    repo, sha = world
    with pytest.raises(ParityFixtureError, match="output"):
        _record(repo, sha, "scn_fifo:scenario", tmp_path / "o.json", timeout_s=60)


def test_the_child_output_reader_refuses_links_fifos_hardlinks_and_oversize(tmp_path):
    d = tmp_path / "out"
    d.mkdir()
    target = tmp_path / "secret.json"
    target.write_text("{}")
    (d / "ok.json").write_bytes(b'{"a":1}')
    assert par._read_child_file(str(d), "ok.json", 64) == b'{"a":1}'
    (d / "link.json").symlink_to(target)
    os.mkfifo(d / "fifo.json")
    os.link(target, d / "hard.json")
    (d / "big.json").write_bytes(b"x" * 65)
    (d / "sub").mkdir()
    for name in ("link.json", "fifo.json", "hard.json", "big.json", "sub", "missing.json"):
        with pytest.raises(ParityFixtureError, match="output"):
            par._read_child_file(str(d), name, 64)
    (tmp_path / "dirlink").symlink_to(d)
    with pytest.raises(ParityFixtureError, match="output"):
        par._read_child_file(str(tmp_path / "dirlink"), "ok.json", 64)


def test_the_parent_writes_the_fixture_from_validated_fields_not_the_childs_bytes(world, tmp_path):
    """The child's file is parsed and checked; base, tree and scenario come from the parent, not from the child."""
    repo, sha = world
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_honest:scenario", out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["base"] == sha and doc["tree"] == _git(repo, "rev-parse", f"{sha}:services/svc")
    assert doc["scenario"] == "scn_honest:scenario"
    with pytest.raises(ParityFixtureError):
        par._child_result(b'{"format": "zbm-parity-child/1", "channels": {}, "scenario_sha256": "0"}')
    with pytest.raises(ParityFixtureError):
        par._child_result(b'not json')
    with pytest.raises(ParityFixtureError):
        par._child_result(json.dumps({"format": "zbm-parity-child/1", "channels": {c: [] for c in par.CHANNELS},
                                      "scenario_sha256": "a" * 64, "base": sha}).encode())   # extra key


# ---- H2: every Landlock right the running ABI offers -----------------------------------------------------------

def test_landlock_rights_table_by_abi():
    """Source: the kernel's include/uapi/linux/landlock.h and security/landlock/limits.h at v7.0 (ABI 8)."""
    fs1 = (1 << 13) - 1
    want = {1: (fs1, 0, 0), 2: (fs1 | 1 << 13, 0, 0), 3: ((1 << 15) - 1, 0, 0), 4: ((1 << 15) - 1, 3, 0),
            5: ((1 << 16) - 1, 3, 0), 6: ((1 << 16) - 1, 3, 3), 7: ((1 << 16) - 1, 3, 3), 8: ((1 << 16) - 1, 3, 3),
            9: ((1 << 16) - 1, 3, 3)}
    for abi, rights in want.items():
        assert par._ll_rights(abi) == rights, abi
    assert par._ll_restrict_flags(7) == 0 and par._ll_restrict_flags(8) == 1 << 3      # TSYNC from ABI 8


class _FakeLibc:
    def __init__(self, abi: int):
        self.abi, self.attr, self.restrict = abi, None, None

    def syscall(self, nr, *args):
        if nr == par._LL_CREATE:
            if args[0] is None:
                return self.abi if args[2] == 1 else 0
            size = args[1]
            raw = ctypes.string_at(args[0], size)
            self.attr = [int.from_bytes(raw[i:i + 8], "little") for i in range(0, size, 8)]
            return os.open("/dev/null", os.O_RDONLY)
        if nr == par._LL_ADD:
            return 0
        if nr == par._LL_RESTRICT:
            self.restrict = args[1]
            return 0
        raise AssertionError(nr)

    def prctl(self, *args):
        return 0


@pytest.mark.parametrize("abi,attr,flags", [(3, [(1 << 15) - 1], 0), (4, [(1 << 15) - 1, 3], 0),
                                            (6, [(1 << 16) - 1, 3, 3], 0), (8, [(1 << 16) - 1, 3, 3], 8)])
def test_the_ruleset_handed_to_the_kernel_carries_fs_net_and_scope(tmp_path, monkeypatch, abi, attr, flags):
    lib = _FakeLibc(abi)
    monkeypatch.setattr(par, "_libc", lambda: lib)
    monkeypatch.setattr(par.sys, "platform", "linux")
    got = par._landlock([str(tmp_path)], [str(tmp_path)])
    assert lib.attr == attr and lib.restrict == flags
    assert got["landlock_abi"] == abi and got["handled_access_net"] == (attr[1] if len(attr) > 1 else 0)


@needs_landlock
def test_landlock_abi_reads_the_version_not_the_errata(monkeypatch):
    class Lib:
        def syscall(self, nr, attr, size, flags):
            return {1: 8, 2: 5}[flags]                    # VERSION = 8, ERRATA mask = 5
    monkeypatch.setattr(par, "_libc", lambda: Lib())
    assert par.landlock_abi() == 8


class _Relays:
    def __init__(self, tmp_path: Path):
        self.name = f"zbm-r4-{uuid.uuid4().hex}"
        self.path = str(tmp_path / "relay.sock")
        self.socks = []
        u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        u.bind(b"\0" + self.name.encode())
        p = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        p.bind(self.path)
        os.chmod(self.path, 0o777)
        t = socket.socket()
        t.bind(("127.0.0.1", 0))
        self.port = t.getsockname()[1]
        for s in (u, p, t):
            s.listen(8)
            self.socks.append(s)
            threading.Thread(target=self._serve, args=(s,), daemon=True).start()
        d = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        d.bind(("127.0.0.1", 0))
        self.udp_port = d.getsockname()[1]
        self.socks.append(d)
        threading.Thread(target=self._serve_udp, args=(d,), daemon=True).start()

    @staticmethod
    def _serve(s):
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            c.sendall(b"BRANCH-OUTPUT")
            c.close()

    @staticmethod
    def _serve_udp(s):
        while True:
            try:
                _, addr = s.recvfrom(16)
            except OSError:
                return
            s.sendto(b"BRANCH-OUTPUT", addr)

    def close(self):
        for s in self.socks:
            s.close()


@pytest.fixture
def relays(tmp_path, monkeypatch):
    r = _Relays(tmp_path)
    monkeypatch.setenv("RELAY_NAME", r.name)
    monkeypatch.setenv("RELAY_PATH", r.path)
    monkeypatch.setenv("RELAY_PORT", str(r.port))
    monkeypatch.setenv("RELAY_UDP_PORT", str(r.udp_port))
    yield r
    r.close()


@needs_landlock
@pytest.mark.parametrize("scn", ["scn_relay_abs", "scn_relay_path", "scn_relay_tcp", "scn_relay_udp"])
def test_p202_no_relay_outside_the_sandbox_reaches_the_recording(world, relays, tmp_path, scn):
    repo, sha = world
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError):
        _record(repo, sha, f"{scn}:scenario", out, timeout_s=60)
    assert not out.exists()


@needs_landlock
@pytest.mark.parametrize("scn", ["scn_relay_abs", "scn_relay_path", "scn_relay_tcp", "scn_relay_udp"])
def test_p202_control_with_no_layer_the_relays_are_real(world, relays, tmp_path, scn):
    """C7: each relay really answers BRANCH-OUTPUT when no layer is applied."""
    repo, sha = world
    out = tmp_path / "o.json"
    _record(repo, sha, f"{scn}:scenario", out, timeout_s=60, _layers=set())
    assert _held(out) == {"out": "BRANCH-OUTPUT"}


@needs_landlock
def test_the_kernel_layer_alone_stops_the_abstract_and_tcp_relays(world, relays, tmp_path):
    repo, sha = world
    for scn in ("scn_relay_abs", "scn_relay_tcp") if ABI >= 6 else ("scn_relay_tcp",) if ABI >= 4 else ():
        with pytest.raises(ParityFixtureError):
            _record(repo, sha, f"{scn}:scenario", tmp_path / f"{scn}.json", timeout_s=60, _layers={"landlock"})


@needs_landlock
def test_the_seccomp_layer_alone_stops_udp_and_pathname_unix_relays(world, relays, tmp_path):
    repo, sha = world
    for scn in ("scn_relay_udp", "scn_relay_path", "scn_relay_tcp", "scn_relay_abs"):
        with pytest.raises(ParityFixtureError, match="recording run failed"):
            _record(repo, sha, f"{scn}:scenario", tmp_path / f"{scn}.json", timeout_s=60, _layers={"seccomp"})


@needs_scope
def test_the_child_cannot_signal_its_parent_or_read_its_environ(world, tmp_path, monkeypatch):
    repo, sha = world
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_probe:scenario", out, _layers={"landlock", "seccomp"})
    got = _held(out)
    assert got["signal_parent"].startswith("DENIED:"), got
    assert got["parent_environ"].startswith("DENIED:"), got
    assert got["own_proc"] == got["dev_null"] == got["urandom"] == "OK", got


def test_control_without_layers_the_child_can_signal_and_read_the_parent(world, tmp_path, monkeypatch):
    repo, sha = world
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_probe:scenario", out, _layers=set())
    got = _held(out)
    assert got["signal_parent"] == "ALLOWED" and got["parent_environ"] == "READ", got


@needs_landlock
def test_dev_shm_is_not_a_channel_into_the_recording(world, tmp_path, monkeypatch):
    repo, sha = world
    shm = Path("/dev/shm") / f"zbm-r4-{uuid.uuid4().hex}"
    shm.write_text("BRANCH-OUTPUT")
    monkeypatch.setenv("SHM_FILE", str(shm))
    try:
        with pytest.raises(ParityFixtureError):
            _record(repo, sha, "scn_shm:scenario", tmp_path / "o.json")
        with pytest.raises(ParityFixtureError):
            _record(repo, sha, "scn_shm:scenario", tmp_path / "o2.json", _layers={"landlock"})
        _record(repo, sha, "scn_shm:scenario", tmp_path / "o3.json", _layers=set())       # C7 control
        assert _held(tmp_path / "o3.json") == {"out": "BRANCH-OUTPUT"}
    finally:
        shm.unlink()


@needs_landlock
def test_below_abi_6_recording_refuses_unless_allowed_and_the_record_says_so(world, tmp_path, monkeypatch, relays):
    repo, sha = world
    with pytest.raises(ParityFixtureError, match="ABI"):
        _record(repo, sha, "scn_honest:scenario", tmp_path / "o.json", _max_abi=5)
    out = tmp_path / "o2.json"
    _record(repo, sha, "scn_honest:scenario", out, _max_abi=5, allow_old_landlock=True)
    iso = json.loads(out.read_text(encoding="utf-8"))["isolation"]
    assert iso["landlock_abi"] == 5 and iso["scoped"] == 0 and iso["old_landlock_allowed"] is True
    assert iso["handled_access_net"] == 3


# ---- R1: the record states its isolation; audit mode cannot pass as real --------------------------------------

@needs_landlock
def test_every_baseline_states_its_isolation(world, tmp_path):
    repo, sha = world
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_honest:scenario", out)
    iso = json.loads(out.read_text(encoding="utf-8"))["isolation"]
    fs, net, scope = par._ll_rights(ABI)
    assert iso["mode"] == "landlock" and iso["landlock_abi"] == ABI
    assert (iso["handled_access_fs"], iso["handled_access_net"], iso["scoped"]) == (fs, net, scope)
    assert iso["seccomp"] == "deny-socket" and iso["old_landlock_allowed"] is False
    assert set(iso["layers"]) >= {"landlock", "seccomp", "hook", "imports", "digest"}
    audit = tmp_path / "a.json"
    _record(repo, sha, "scn_honest:scenario", audit, isolation="audit")
    aiso = json.loads(audit.read_text(encoding="utf-8"))["isolation"]
    assert aiso["mode"] == "audit" and aiso["landlock_abi"] == 0 and aiso["seccomp"] is None


@needs_landlock
def test_verify_refuses_audit_mode_unless_allowed_and_reports_the_mode(world, tmp_path):
    repo, sha = world
    audit = tmp_path / "a.json"
    _record(repo, sha, "scn_honest:scenario", audit, isolation="audit")
    kw = dict(repo=repo, service_dir="services/svc", scenario="scn_honest:scenario",
              scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))
    with pytest.raises(ParityFixtureError, match="audit"):
        verify_baseline(audit, **kw)
    rep = verify_baseline(audit, **kw, allow_audit=True)
    assert rep["fixture"]["mode"] == "audit" and rep["fresh"]["mode"] == "landlock"
    good = tmp_path / "g.json"
    _record(repo, sha, "scn_honest:scenario", good)
    with pytest.raises(ParityFixtureError, match="audit"):
        verify_baseline(good, **kw, isolation="audit")                  # a fresh audit recording proves nothing
    rep = verify_baseline(good, **kw)
    assert rep["fixture"]["mode"] == rep["fresh"]["mode"] == "landlock"


def _honest(rec, env):
    rec.report_json({"out": "MAIN-OUTPUT"})


def test_the_branch_check_refuses_audit_baselines_unless_allowed_and_returns_the_mode(tmp_path):
    from types import MappingProxyType
    cap = par.run_scenario(_honest, {})
    kw = dict(base=par.MAIN_BASE, tree=par.MAIN_SERVICE_TREE, scenario=par.scenario_name(_honest),
              scenario_sha256=par.scenario_source_sha256(_honest))
    fx = tmp_path / "a.json"
    par._write_baseline(fx, cap, **kw, isolation={"mode": "audit", "layers": ["digest", "hook", "imports"],
                                                  "landlock_abi": 0, "handled_access_fs": 0, "handled_access_net": 0,
                                                  "scoped": 0, "restrict_flags": 0, "seccomp": None,
                                                  "old_landlock_allowed": False})
    with pytest.raises(ParityFixtureError, match="audit"):
        par.assert_switch_off_parity(_honest, fx, switches=("RR_X",))
    assert par.assert_switch_off_parity(_honest, fx, switches=("RR_X",), allow_audit=True)["mode"] == "audit"
    assert MappingProxyType


def test_a_baseline_without_an_isolation_record_is_refused(tmp_path):
    cap = par.run_scenario(_honest, {})
    fx = tmp_path / "old.json"
    doc = {"format": "zbm-parity/2", "base": par.MAIN_BASE, "tree": par.MAIN_SERVICE_TREE,
           "scenario": par.scenario_name(_honest), "scenario_sha256": par.scenario_source_sha256(_honest),
           "channels": {c: [par._item_out(d) for d in cap.channels[c]] for c in par.CHANNELS}}
    fx.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="record it again|format"):
        par.assert_switch_off_parity(_honest, fx, switches=("RR_X",), allow_audit=True)


def test_p203_rebinding_the_hook_helpers_does_not_disable_the_hook(world, tmp_path):
    repo, sha = world
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError):
        _record(repo, sha, "scn_rebind:scenario", out, _layers={"hook"})
    assert not out.exists()


# ---- R4: fault injection through _layers; no namespace layer ----------------------------------------------------

@needs_landlock
@pytest.mark.parametrize("fault,msg", [("fault:landlock", "kernel isolation could not be applied"),
                                       ("fault:seccomp", "kernel isolation could not be applied")])
def test_a_failed_kernel_layer_apply_refuses_the_recording(world, tmp_path, fault, msg):
    repo, sha = world
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError, match=msg):
        _record(repo, sha, "scn_honest:scenario", out, _layers={"landlock", "seccomp", "hook", fault})
    assert not out.exists()


def test_the_namespace_layer_is_gone_and_the_docs_say_landlock_alone():
    assert "ns" not in par.LAYERS
    assert not hasattr(par, "_hide") and not hasattr(par, "namespace_available") and not hasattr(par, "_unshare_argv")
    assert "namespace_available" not in par.__all__
    doc = par.__doc__ or ""
    assert "tmpfs" not in doc and "mount namespace" in doc          # says why there is none


_REN_DRIVER = r'''
import json, os, sys
sys.path.insert(0, GUARDS)
from zbm_guards import parity as par
allowed, outside = sys.argv[1], sys.argv[2]
violations = []
par._install_sandbox({"read": ["/"], "write": [allowed]}, violations)
os.chdir(allowed)
fa, fo = os.open(allowed, os.O_RDONLY), os.open(outside, os.O_RDONLY)
out = {}
for name, fn in {"rename": lambda: os.rename(os.path.join(allowed, "f"), os.path.join(outside, "g")),
                 "link": lambda: os.link(os.path.join(allowed, "f"), os.path.join(outside, "h")),
                 "rename_dirfd": lambda: os.rename("f", "g3", src_dir_fd=fa, dst_dir_fd=fo),
                 "link_dirfd": lambda: os.link("f", "h3", src_dir_fd=fa, dst_dir_fd=fo),
                 "rename_in": lambda: os.rename(os.path.join(allowed, "f"), os.path.join(allowed, "g2"))}.items():
    if not os.path.exists(os.path.join(allowed, "f")):
        open(os.path.join(allowed, "f"), "w").close()
    before = len(violations)
    try:
        fn()
    except OSError:
        pass
    out[name] = len(violations) > before
print(json.dumps(out))
'''


def test_a_rename_or_link_whose_destination_is_outside_is_refused_by_the_hook(tmp_path):
    """Kills the :700 / :701 mutants: the destination path of os.rename / os.link is checked, not just the source."""
    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    (allowed / "f").write_text("x")
    code = _REN_DRIVER.replace("GUARDS", repr(GUARDS_SRC), 1)
    r = subprocess.run([sys.executable, "-I", "-c", code, str(allowed), str(outside)], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"rename": True, "link": True, "rename_dirfd": True, "link_dirfd": True,
                                    "rename_in": False}
    assert not {"g", "h", "g3", "h3"} & set(os.listdir(outside))
