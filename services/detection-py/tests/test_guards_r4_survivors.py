"""Round 4 mutation follow-up (C7): each test here pins a check of the round-4 design that no rule test reached, and is
shown failing against the planted mutant it targets (see the hand-back report)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from zbm_guards import parity as par
from zbm_guards.parity import ParityFixtureError, record_baseline

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
       "-c", "init.defaultBranch=main"]
ABI = par.landlock_abi()
needs_landlock = pytest.mark.skipif(ABI < 1, reason="Landlock is not available on this kernel")

# raw syscalls through libc; errno only (no ctypes route is needed by any real scenario)
SYSCALLS = '''import ctypes, platform
def _call(nr, *args):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    ctypes.set_errno(0)
    r = libc.syscall(nr, *args)
    return 0 if r >= 0 else ctypes.get_errno()
def scenario(rec, env):
    m = platform.machine()
    uring = 425
    sock = {"x86_64": 41, "aarch64": 198}[m]
    got = {"io_uring_setup": _call(uring, 1, None),
           "socket_unix": _call(sock, 1, 1, 0)}
    if m == "x86_64":
        got["x32_getpid"] = _call(0x40000000 | 39)
    rec.report_json(got)
'''


def _git(repo: Path, *a: str) -> str:
    return subprocess.run([*GIT, "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    src, tests = repo / "services/svc/src", repo / "services/svc/tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
    (src / "lanemod.py").write_text('def out():\n    return "MAIN-OUTPUT"\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main")
    (tests / "scn_sys.py").write_text(SYSCALLS)
    (tests / "scn_honest.py").write_text('import lanemod\ndef scenario(rec, env):\n'
                                         '    rec.report_json({"out": lanemod.out()})\n')
    return repo, _git(repo, "rev-parse", "HEAD")


def _rec(repo, sha, scn, out, **kw):
    return record_baseline(repo=repo, ref=sha, service_dir="services/svc", scenario=scn,
                           scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",), **kw)


def _held(out: Path) -> dict:
    return json.loads(json.loads(out.read_text(encoding="utf-8"))["channels"]["report_json"][0]["text"])


@needs_landlock
def test_the_socket_filter_refuses_io_uring_socket_and_x32_with_eacces(repo, tmp_path):
    r, sha = repo
    on, off = tmp_path / "on.json", tmp_path / "off.json"
    _rec(r, sha, "scn_sys:scenario", on, _layers={"seccomp"})
    _rec(r, sha, "scn_sys:scenario", off, _layers=set())                   # C7 control: the filter is the cause
    got, ctl = _held(on), _held(off)
    assert set(got.values()) == {13}, got                                  # EACCES, every one
    assert 13 not in ctl.values(), ctl


def test_the_socket_filter_program_per_machine():
    prog = par._seccomp_program("x86_64")
    assert prog == [(0x20, 0, 0, 4), (0x15, 0, 5, 0xC000003E), (0x20, 0, 0, 0), (0x35, 3, 0, 0x40000000),
                    (0x15, 2, 0, 41), (0x15, 1, 0, 425), (0x06, 0, 0, 0x7FFF0000), (0x06, 0, 0, 0x0005000D)]
    arm = par._seccomp_program("aarch64")
    assert arm[1] == (0x15, 0, 5, 0xC00000B7) and arm[4] == (0x15, 2, 0, 198) and arm[5] == (0x15, 1, 0, 425)
    for machine in ("riscv64", "i686", "armv7l", ""):
        with pytest.raises(OSError, match="no socket filter"):
            par._seccomp_program(machine)


def test_the_isolation_record_is_validated_field_by_field():
    good = par._isolation_record("landlock", ["digest", "hook", "imports", "landlock", "seccomp"], 8, "deny-socket")
    assert par._check_isolation(good) == good
    audit = par._isolation_record("audit", ["digest", "hook", "imports", "strace"])
    assert audit["landlock_abi"] == 0 and audit["handled_access_fs"] == 0 and audit["seccomp"] is None
    assert audit["old_landlock_allowed"] is False and good["old_landlock_allowed"] is False      # the default
    bad = [dict(good, mode="none"), dict(good, layers=["seccomp", "landlock"]), dict(good, layers=["landlock", "x"]),
           dict(good, landlock_abi=-1), dict(good, landlock_abi=True), dict(good, scoped=0),
           dict(good, restrict_flags=0),
           dict(good, handled_access_net=0), dict(good, handled_access_fs=1), dict(good, seccomp="allow"),
           dict(good, seccomp=None), dict(good, old_landlock_allowed=1), dict(good, layers=["landlock"]),
           {k: v for k, v in good.items() if k != "seccomp"}, dict(good, extra=1), "landlock", None,
           dict(audit, mode="landlock"), dict(audit, landlock_abi=8)]
    for b in bad:
        with pytest.raises(ParityFixtureError):
            par._check_isolation(b)
    old = par._isolation_record("landlock", ["landlock", "seccomp"], 5, "deny-socket", old_landlock_allowed=True)
    assert old["scoped"] == 0 and old["handled_access_net"] == 3
    with pytest.raises(ParityFixtureError, match="without allowing"):
        par._check_isolation(dict(old, old_landlock_allowed=False))


def test_the_child_isolation_report_is_strict():
    ok = par._ISO_LINE + json.dumps({"landlock": None, "seccomp": None}) + "\nrest"
    assert par._child_isolation(ok) == {"landlock": None, "seccomp": None}
    with pytest.raises(ParityFixtureError, match="did not report"):
        par._child_isolation("noise\n" + ok)
    for bad in ("", "noise\n" + ok, par._ISO_LINE + "{", par._ISO_LINE + json.dumps({"landlock": None}),
                par._ISO_LINE + json.dumps([1]),
                "ZBM-PARITY-ISOLATION" + json.dumps({"landlock": None, "seccomp": None})):
        with pytest.raises(ParityFixtureError):
            par._child_isolation(bad)


def test_the_child_output_reader_bounds_what_it_reads(tmp_path):
    d = tmp_path / "o"
    d.mkdir()
    (d / "f").write_bytes(b"x" * (3 << 20))                  # more than one read chunk
    assert par._read_child_file(str(d), "f", 3 << 20) == b"x" * (3 << 20)
    with pytest.raises(ParityFixtureError, match="larger"):
        par._read_child_file(str(d), "f", (3 << 20) - 1)
    for name in ("", ".", "..", "a/b"):
        with pytest.raises(ParityFixtureError, match="plain name"):
            par._read_child_file(str(d), name, 10)
    with pytest.raises(ParityFixtureError, match="plain directory"):
        par._read_child_file(str(d / "f"), "x", 10)
    other = tmp_path / "dev-elsewhere"
    if os.path.ismount("/dev/shm") and os.stat("/dev/shm").st_dev != os.stat(str(d)).st_dev:
        other = Path("/dev/shm") / f"zbm-r4-{os.getpid()}"
        other.write_text("{}")
        try:
            os.symlink(other, d / "cross")
            with pytest.raises(ParityFixtureError):
                par._read_child_file(str(d), "cross", 10)
        finally:
            other.unlink()


def test_the_child_result_is_validated():
    chans = {c: [] for c in par.CHANNELS}
    chans["report_json"] = [par._item_out(b'{"a":1}')]
    doc = {"format": "zbm-parity-child/1", "channels": chans, "scenario_sha256": "a" * 64}
    cap, sha = par._child_result(json.dumps(doc).encode())
    assert cap.channels["report_json"] == (b'{"a":1}',) and sha == "a" * 64
    for bad in (dict(doc, format="zbm-parity/2"), dict(doc, scenario_sha256="A" * 64), dict(doc, scenario_sha256=1),
                dict(doc, channels={c: [] for c in par.CHANNELS})):
        with pytest.raises(ParityFixtureError):
            par._child_result(json.dumps(bad).encode())
    with pytest.raises(ParityFixtureError):
        par._child_result(b"\xff\xfe")


def test_the_tree_digest_sees_links_fifos_and_dirs_without_following(tmp_path):
    d = tmp_path / "c"
    (d / "a").mkdir(parents=True)
    (d / "a" / "x.py").write_text("x")
    base = par._tree_digest(str(d))
    os.mkfifo(d / "a" / "p")
    with_fifo = par._tree_digest(str(d))                     # returns (a FIFO is not opened) and differs
    assert with_fifo != base
    os.unlink(d / "a" / "p")
    (d / "empty").mkdir()
    assert par._tree_digest(str(d)) != base                  # an empty dir counts
    (d / "empty").rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (d / "lnk").symlink_to(outside)
    linked = par._tree_digest(str(d))
    (outside / "big").write_text("y" * 10)
    assert par._tree_digest(str(d)) == linked != base        # the link's target text counts, its contents do not


STDIN = '''import sys
def scenario(rec, env):
    rec.report_json({"out": sys.stdin.buffer.read(64).decode() or "EMPTY"})
'''


@needs_landlock
def test_the_child_reads_nothing_from_the_parents_stdin(repo, tmp_path):
    """An inherited stdin is a channel in: a parent whose stdin carries the branch output must not hand it on."""
    r, sha = repo
    (r / "services/svc/tests" / "scn_stdin.py").write_text(STDIN)
    out = tmp_path / "o.json"
    code = ("import sys\nfrom zbm_guards.parity import record_baseline\n"
            f"record_baseline(repo={str(r)!r}, ref={sha!r}, service_dir='services/svc', scenario='scn_stdin:scenario', "
            f"scenario_dirs=[{str(r / 'services/svc/tests')!r}], out={str(out)!r}, switches=('RR_X',))\n")
    src = str(Path(par.__file__).resolve().parents[1])
    p = subprocess.run([__import__("sys").executable, "-c", code], input=b"BRANCH-OUTPUT", capture_output=True,
                       timeout=120, env={**os.environ, "PYTHONPATH": src})
    assert p.returncode == 0, p.stderr.decode()[-800:]
    assert _held(out) == {"out": "EMPTY"}


def test_a_symlinked_output_to_a_plain_single_link_file_is_refused_by_nofollow(tmp_path):
    """The other checks cannot see this one: the target is a regular file, on the same device, with one link."""
    d = tmp_path / "out"
    d.mkdir()
    target = tmp_path / "forged.json"
    target.write_text('{"format": "zbm-parity-child/1"}')
    (d / "baseline.json").symlink_to(target)
    with pytest.raises(ParityFixtureError, match="cannot be opened safely"):
        par._read_child_file(str(d), "baseline.json", 1 << 20)


def test_the_sys_path_cut_drops_empty_and_outside_entries(tmp_path):
    root, inst, out = tmp_path / "root", tmp_path / "inst", tmp_path / "branch-src"
    for x in (root, inst, out):
        x.mkdir()
    paths = ["", str(root / "a"), str(out), str(inst / "lib"), str(root)]
    assert par._cut_sys_path(paths, [str(root), str(inst)], [str(inst)]) == [str(root / "a"), str(inst / "lib"),
                                                                            str(root)]


# ---- remote mutation on 5002ee7c (run 48952373398): survivors on changed lines ---------------------------------

def test_the_child_output_cap_is_pinned():
    assert par.MAX_CHILD_OUTPUT == 256 * 1024 * 1024 and par.MAX_TRACE == 512 * 1024 * 1024 and par.SCOPE_ABI == 6


@needs_landlock
@pytest.mark.parametrize("fault,step", [("fault:landlock", "landlock_create_ruleset failed"),
                                        ("fault:seccomp", "PR_SET_SECCOMP")])
def test_a_failed_kernel_layer_names_the_step_that_failed(repo, tmp_path, fault, step):
    r, sha = repo
    with pytest.raises(ParityFixtureError, match=step):
        _rec(r, sha, "scn_honest:scenario", tmp_path / "o.json", _layers={"landlock", "seccomp", fault})


@needs_landlock
def test_abi_1_with_the_allowance_records_and_says_so(repo, tmp_path):
    r, sha = repo
    out = tmp_path / "o.json"
    _rec(r, sha, "scn_honest:scenario", out, _max_abi=1, allow_old_landlock=True)
    iso = json.loads(out.read_text(encoding="utf-8"))["isolation"]
    assert iso["landlock_abi"] == 1 and iso["old_landlock_allowed"] is True and iso["handled_access_net"] == 0
    audit = tmp_path / "a.json"
    _rec(r, sha, "scn_honest:scenario", audit, isolation="audit")
    assert json.loads(audit.read_text(encoding="utf-8"))["isolation"]["old_landlock_allowed"] is False


STRACE_READ = '''import os
def scenario(rec, env):
    data = open(os.environ["BRANCH_FILE"]).read()
    rec.report_json({"n": len(data) > 0})
'''


@pytest.mark.skipif(__import__("shutil").which("strace") is None, reason="strace is not installed")
def test_the_strace_layer_alone_sees_a_branch_read(repo, tmp_path, monkeypatch):
    r, sha = repo
    (r / "services/svc/tests" / "scn_strace.py").write_text(STRACE_READ)
    monkeypatch.setenv("BRANCH_FILE", str(r / "services/svc/src/lanemod.py"))
    with pytest.raises(ParityFixtureError, match="strace"):
        _rec(r, sha, "scn_strace:scenario", tmp_path / "o.json", _layers={"strace"})
    _rec(r, sha, "scn_strace:scenario", tmp_path / "o2.json", _layers=set())          # C7 control


def test_verify_refuses_an_audit_rerecording_before_recording_anything(repo, tmp_path, monkeypatch):
    r, sha = repo
    good = tmp_path / "g.json"
    par._write_baseline(good, par.run_scenario(lambda rec, env: rec.report_json({"out": 1}), {}), base=sha,
                        tree=_git(r, "rev-parse", f"{sha}:services/svc"), scenario="scn_honest:scenario",
                        scenario_sha256="a" * 64,
                        isolation=par._isolation_record("landlock", ["landlock", "seccomp"], 8, "deny-socket"))

    def no_recording(**kw):
        raise AssertionError("verify recorded although it must refuse first")
    monkeypatch.setattr(par, "record_baseline", no_recording)
    with pytest.raises(ParityFixtureError, match="fresh recording in 'audit' mode"):
        par.verify_baseline(good, repo=r, service_dir="services/svc", scenario="scn_honest:scenario",
                            scenario_dirs=[r / "services/svc/tests"], switches=("RR_X",), isolation="audit")


def test_verify_refuses_a_fresh_recording_that_came_out_in_audit_mode(repo, tmp_path, monkeypatch):
    """Defence in depth: whatever produced the fresh recording, an audit-mode one cannot vouch for a fixture."""
    r, sha = repo
    tree = _git(r, "rev-parse", f"{sha}:services/svc")
    cap = par.run_scenario(lambda rec, env: rec.report_json({"out": 1}), {})
    good = tmp_path / "g.json"
    par._write_baseline(good, cap, base=sha, tree=tree, scenario="scn_honest:scenario", scenario_sha256="a" * 64,
                        isolation=par._isolation_record("landlock", ["landlock", "seccomp"], 8, "deny-socket"))

    def audit_recording(*, out, **kw):
        par._write_baseline(out, cap, base=sha, tree=tree, scenario="scn_honest:scenario", scenario_sha256="a" * 64,
                            isolation=par._isolation_record("audit", ["hook"]))
        return sha
    monkeypatch.setattr(par, "record_baseline", audit_recording)
    with pytest.raises(ParityFixtureError, match="fresh recording was recorded in 'audit' mode"):
        par.verify_baseline(good, repo=r, service_dir="services/svc", scenario="scn_honest:scenario",
                            scenario_dirs=[r / "services/svc/tests"], switches=("RR_X",))
    rep = par.verify_baseline(good, repo=r, service_dir="services/svc", scenario="scn_honest:scenario",
                              scenario_dirs=[r / "services/svc/tests"], switches=("RR_X",), allow_audit=True)
    assert rep["fresh"]["mode"] == "audit" and rep["fixture"]["mode"] == "landlock"


@needs_landlock
def test_abi_6_is_not_an_old_abi(repo, tmp_path):
    r, sha = repo
    out = tmp_path / "o.json"
    _rec(r, sha, "scn_honest:scenario", out, _max_abi=6)                  # no allowance needed at the scope ABI
    iso = json.loads(out.read_text(encoding="utf-8"))["isolation"]
    assert iso["landlock_abi"] == 6 and iso["scoped"] == 3 and iso["old_landlock_allowed"] is False


def test_the_tree_digest_closes_every_file_it_opens(tmp_path):
    d = tmp_path / "c"
    d.mkdir()
    for i in range(50):
        (d / f"f{i}").write_text(str(i))

    def nfds() -> int:
        return len(os.listdir("/proc/self/fd"))
    before = nfds()
    par._tree_digest(str(d))
    assert nfds() == before


# ---- local triage of the remote survivors at 2dd1cdd (the fast r4 files only) ---------------------------------

def test_mixed_validity_isolation_records_are_refused():
    good = par._isolation_record("landlock", ["digest", "hook", "imports", "landlock", "seccomp"], 8, "deny-socket")
    old = par._isolation_record("landlock", ["landlock", "seccomp"], 5, "deny-socket", old_landlock_allowed=True)
    audit = par._isolation_record("audit", ["hook"])
    bad = [dict(good, layers=["digest", "hook", "imports", "landlock", "magic", "seccomp"]),   # unknown layer
           dict(old, restrict_flags=False), dict(audit, scoped=False),                          # bool, not int
           dict(old, landlock_abi=0, handled_access_fs=0, handled_access_net=0)]                # landlock w/o ABI
    for b in bad:
        with pytest.raises(ParityFixtureError):
            par._check_isolation(b)


def test_load_baseline_refuses_audit_mode_by_default(tmp_path):
    def scn(rec, env):
        rec.report_json({"out": 1})
    fx = tmp_path / "a.json"
    par._write_baseline(fx, par.run_scenario(scn, {}), base=par.MAIN_BASE, tree=par.MAIN_SERVICE_TREE, scenario="m:s",
                        scenario_sha256="a" * 64, isolation=par._isolation_record("audit", ["hook"]))
    with pytest.raises(ParityFixtureError, match="audit"):
        par.load_baseline(fx, scenario="m:s")
    assert par.load_baseline(fx, scenario="m:s", allow_audit=True).channels["report_json"] == (b'{"out":1}',)


@needs_landlock
def test_verify_refuses_an_old_abi_by_default(repo, tmp_path, monkeypatch):
    r, sha = repo
    good = tmp_path / "g.json"
    _rec(r, sha, "scn_honest:scenario", good)
    monkeypatch.setattr(par, "landlock_abi", lambda: 5)
    kw = dict(repo=r, service_dir="services/svc", scenario="scn_honest:scenario",
              scenario_dirs=[r / "services/svc/tests"], switches=("RR_X",))
    with pytest.raises(ParityFixtureError, match="ABI 5"):
        par.verify_baseline(good, **kw)
    par.verify_baseline(good, **kw, allow_old_landlock=True)


def test_allow_old_landlock_must_be_a_bool(repo, tmp_path):
    r, sha = repo
    for v in (1, "yes", None):
        with pytest.raises(ParityFixtureError, match="bool"):
            _rec(r, sha, "scn_honest:scenario", tmp_path / "o.json", allow_old_landlock=v)


@needs_landlock
def test_every_layer_and_fault_together_is_a_known_set(repo, tmp_path):
    r, sha = repo
    with pytest.raises(ParityFixtureError, match="kernel isolation could not be applied"):
        _rec(r, sha, "scn_honest:scenario", tmp_path / "o.json", _layers=set(par.LAYERS | par.FAULTS))


class _NnpFails:
    def prctl(self, option, *args):
        return -1 if getattr(option, "value", option) == 38 else 0


def test_seccomp_refuses_when_no_new_privs_cannot_be_set(monkeypatch):
    monkeypatch.setattr(par, "_libc", lambda: _NnpFails())
    with pytest.raises(OSError, match="NO_NEW_PRIVS"):
        par._seccomp_deny_sockets()


def test_the_fd_reader_stops_past_the_limit_even_without_a_size():
    r, w = os.pipe()                                         # a pipe has no st_size: only the read loop can stop it
    try:
        os.write(w, b"y" * 20)
        os.close(w)
        with pytest.raises(ParityFixtureError, match="larger"):
            par._read_fd(r, 10, "x")
    finally:
        os.close(r)
    r, w = os.pipe()
    os.write(w, b"y" * 10)
    os.close(w)
    assert par._read_fd(r, 10, "x") == b"y" * 10
    os.close(r)


def test_the_child_output_reader_closes_its_fds(tmp_path):
    d = tmp_path / "o"
    d.mkdir()
    (d / "ok.json").write_text("{}")
    (d / "link").symlink_to(d / "ok.json")
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(20):
        par._read_child_file(str(d), "ok.json", 10)
        with pytest.raises(ParityFixtureError):
            par._read_child_file(str(d), "link", 10)
    assert len(os.listdir("/proc/self/fd")) == before


LINGER = """import os, sys, time
def scenario(rec, env):
    if os.environ.get("ZBM_LINGER_DONE") != "1":
        os.environ["ZBM_LINGER_DONE"] = "1"
        pid = os.fork()
        if pid == 0:
            os.close(1)
            os.close(2)
            time.sleep(60)
            os._exit(0)
        with open(os.environ["LINGER_PID"], "w") as fh:
            fh.write(str(pid))
    rec.report_json({"out": 1})
"""


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(")")[-1].split()[0] not in ("Z", "X")
    except FileNotFoundError:
        return False


def test_a_process_the_child_leaves_behind_is_killed(repo, tmp_path, monkeypatch):
    import time
    r, sha = repo
    (r / "services/svc/tests" / "scn_linger.py").write_text(LINGER)
    pidf = tmp_path / "pid"
    monkeypatch.setenv("LINGER_PID", str(pidf))
    _rec(r, sha, "scn_linger:scenario", tmp_path / "o.json", _layers=set(), timeout_s=60)
    pid = int(pidf.read_text())
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.05)
    assert not _alive(pid), "a forked helper outlived the recording"


_XATTR_DRIVER = r"""
import json, os, sys
sys.path.insert(0, GUARDS)
from zbm_guards import parity as par
allowed, outside = sys.argv[1], sys.argv[2]
violations = []
par._install_sandbox({"read": [allowed], "write": [allowed]}, violations)
os.chdir(allowed)
out = {}
for name, fn in {"getxattr_out": lambda: os.getxattr(os.path.join(outside, "f"), "user.t"),
                 "listxattr_out": lambda: os.listxattr(os.path.join(outside, "f")),
                 "getxattr_in": lambda: os.getxattr(os.path.join(allowed, "f"), "user.t")}.items():
    before = len(violations)
    try:
        fn()
    except OSError:
        pass
    out[name] = len(violations) > before
print(json.dumps(out))
"""


def test_xattr_reads_are_checked_by_their_path_not_their_attribute_name(tmp_path):
    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    for d in (allowed, outside):
        d.mkdir()
        (d / "f").write_text("x")
    code = _XATTR_DRIVER.replace("GUARDS", repr(str(Path(par.__file__).resolve().parents[1])), 1)
    p = subprocess.run([__import__("sys").executable, "-I", "-c", code, str(allowed), str(outside)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == {"getxattr_out": True, "listxattr_out": True, "getxattr_in": False}


@needs_landlock
@pytest.mark.parametrize("fault,errno_text", [("fault:landlock", "Errno 1]"), ("fault:seccomp", "Errno 22]")])
def test_injected_faults_carry_their_errno(repo, tmp_path, fault, errno_text):
    r, sha = repo
    with pytest.raises(ParityFixtureError, match=errno_text.replace("]", r"\]")):
        _rec(r, sha, "scn_honest:scenario", tmp_path / "o.json", _layers={"landlock", "seccomp", fault})
