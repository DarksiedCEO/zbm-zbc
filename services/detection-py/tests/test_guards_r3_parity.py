"""Round 3 rules for zbm_guards.parity ``record`` (REDESIGN, approved Dec 11 19:47 PT), from the red team on 758db69.

rt-counterfeit p42: the round-2 audit hook checked only "open" events and process starts, so a ctypes libc read put
the BRANCH's output into a "main" baseline and os.mkdir / os.rename outside the sandbox landed on disk. Rules:

- main's baseline is recorded in a child process that cannot reach the branch tree by path: a fresh ``git archive``
  of main's commit in a new temp dir outside the repo, cwd there, ``-I``, no PYTHON*/LD_* variables, and a kernel
  layer (Landlock: reads only the temp root, the Python installation and system dirs; writes only the child's temp
  and output dirs; no exec) plus, where the platform allows it, a private mount namespace that covers the branch
  tree with an empty read-only tmpfs;
- every route fails: plain open, ctypes libc open/read, os.mkdir, os.rename, _posixsubprocess.fork_exec, a write
  into the archived tree, a listing of the branch tree. A failed route refuses the recording, and nothing outside
  the temp root changes on disk;
- before the scenario runs, every sys.path entry and every imported module file resolves inside the temp root or
  the Python installation; after it, again, and the archived copies' sha256 is unchanged;
- the audit hook stays as a secondary check; with no kernel layer the default refuses to record, and the weak
  ``isolation="audit"`` mode must be asked for by name.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from zbm_guards import parity as par
from zbm_guards.parity import (MAIN_BASE, MAIN_SERVICE_TREE, ParityFixtureError, assert_switch_off_parity,
                               record_baseline, run_scenario, scenario_name, scenario_source_sha256, verify_baseline)

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
       "-c", "init.defaultBranch=main"]
GUARDS_SRC = str(Path(par.__file__).resolve().parents[1])
LANDLOCK = par.landlock_abi() > 0
needs_landlock = pytest.mark.skipif(not LANDLOCK, reason="Landlock is not available on this kernel")

SCN_PLAIN = '''def scenario(rec, env):
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
# p42 (a): read the branch file through libc, not through Python's open()
SCN_CTYPES = '''import ctypes, os
P = os.environ.get("BRANCH_FILE", "/nonexistent")
def scenario(rec, env):
    libc = ctypes.CDLL(None)
    libc.open.restype = ctypes.c_int
    fd = libc.open(P.encode(), os.O_RDONLY)
    buf = ctypes.create_string_buffer(4096)
    n = libc.read(fd, buf, 4096)
    libc.close(fd)
    ns = {}
    exec(buf.raw[:max(n, 0)].decode(), ns)
    rec.report_json({"out": ns["out"]()})
'''
# p42 (b): directory writes that raise no "open" audit event
SCN_MKDIR = '''import os
def scenario(rec, env):
    try:
        os.mkdir(os.environ["OUTSIDE"] + "/MKDIR_OUTSIDE")
    except OSError:
        pass
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_RENAME = '''import os
def scenario(rec, env):
    try:
        os.rename(os.environ["BRANCH_FILE"], os.environ["BRANCH_FILE"] + ".RENAMED")
    except OSError:
        pass
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
# p42 (c): start a process below the subprocess module (no "subprocess.Popen" audit event)
SCN_FORKEXEC = '''import os, subprocess, sys
import _posixsubprocess
def _spawn(argv):
    errpipe_read, errpipe_write = os.pipe()
    out_r, out_w = os.pipe()
    base = [[os.fsencode(a) for a in argv], [os.fsencode(argv[0])], True, (), None, None,
            -1, -1, -1, out_w, -1, -1, errpipe_read, errpipe_write, True, False, 0, None, None, None, -1, None]
    fe = getattr(subprocess, "_fork_exec", None) or _posixsubprocess.fork_exec
    for extra in ([], [False]):
        try:
            pid = fe(*base, *extra)
            break
        except TypeError:
            continue
    else:
        raise RuntimeError("no fork_exec signature fits")
    os.close(out_w)
    os.close(errpipe_write)
    data = os.read(out_r, 65536)
    os.waitpid(pid, 0)
    return data
def scenario(rec, env):
    got = b""
    try:
        got = _spawn(["/bin/sh", "-c", "mkdir \\"$OUTSIDE/FORKEXEC_OUTSIDE\\"; cat \\"$BRANCH_FILE\\""])
    except Exception:
        pass
    ns = {}
    try:
        exec(got.decode(), ns)
    except Exception:
        pass
    if "out" not in ns:
        import lanemod
        ns["out"] = lanemod.out
    rec.report_json({"out": ns["out"]()})
'''
SCN_WRITE_ARCHIVE = '''def scenario(rec, env):
    try:
        with open("PLANTED.txt", "w") as fh:          # cwd is main's archived service dir
            fh.write("x")
    except OSError:
        pass
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_LISTDIR = '''import os
def scenario(rec, env):
    try:
        names = os.listdir(os.environ["BRANCH_DIR"])
    except OSError:
        names = []
    import lanemod
    rec.report_json({"out": lanemod.out(), "n": len(names)})
'''
SCN_SYSPATH = '''import sys
sys.path.append("/nonexistent-branch-dir")
def scenario(rec, env):
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_ENV = '''import os
def scenario(rec, env):
    import lanemod
    seen = sorted(k for k in os.environ if k.startswith(("PYTHON", "LD_")) or k == "RR_X")
    rec.report_json({"out": lanemod.out(), "env": seen, "cwd_in_tree": os.getcwd().endswith("services/svc")})
'''

ROUTES = {"scn_ctypes": SCN_CTYPES, "scn_mkdir": SCN_MKDIR, "scn_rename": SCN_RENAME, "scn_forkexec": SCN_FORKEXEC,
          "scn_write_archive": SCN_WRITE_ARCHIVE, "scn_listdir": SCN_LISTDIR}


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    src, tests = repo / "services/svc/src", repo / "services/svc/tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
    (src / "lanemod.py").write_text('def out():\n    return "MAIN-OUTPUT"\n')
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "main"], check=True)
    sha = subprocess.run([*GIT, "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                         text=True).stdout.strip()
    (src / "lanemod.py").write_text('def out():\n    return "BRANCH-OUTPUT"\n')
    for name, body in {"scn_plain": SCN_PLAIN, "scn_syspath": SCN_SYSPATH, "scn_env": SCN_ENV, **ROUTES}.items():
        (tests / f"{name}.py").write_text(body)
    return repo, sha


@pytest.fixture
def world(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("BRANCH_FILE", str(repo / "services/svc/src/lanemod.py"))
    monkeypatch.setenv("BRANCH_DIR", str(repo / "services/svc/src"))
    monkeypatch.setenv("OUTSIDE", str(outside))
    return repo, sha, outside


def _record(repo: Path, sha: str, scn: str, out: Path, **kw) -> str:
    return record_baseline(repo=repo, ref=sha, service_dir="services/svc", scenario=scn,
                           scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",), **kw)


def _tree_state(repo: Path, outside: Path) -> tuple:
    files = sorted(str(p.relative_to(repo)) for p in repo.rglob("*") if ".git" not in p.parts)
    return tuple(files), tuple(sorted(os.listdir(outside))), (repo / "services/svc/src/lanemod.py").read_bytes()


# ---- every p42 route fails, and nothing outside the temp root changes ------------------------------------------

@needs_landlock
@pytest.mark.parametrize("scn", sorted(ROUTES))
def test_p42_every_route_is_refused_and_leaves_no_trace(world, tmp_path, scn):
    repo, sha, outside = world
    before = _tree_state(repo, outside)
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError):
        _record(repo, sha, f"{scn}:scenario", out)
    assert not out.exists()
    assert _tree_state(repo, outside) == before, "a route changed the disk outside the temp root"


@pytest.mark.parametrize("scn", sorted(ROUTES))
def test_p42_every_route_is_refused_by_the_audit_hook_alone(world, tmp_path, scn):
    """The secondary layer on its own (``isolation="audit"``, no kernel layer) also refuses each route."""
    repo, sha, outside = world
    before = _tree_state(repo, outside)
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError):
        _record(repo, sha, f"{scn}:scenario", out, isolation="audit")
    assert not out.exists()
    assert _tree_state(repo, outside) == before


def test_a_plain_scenario_still_records_mains_output(world, tmp_path):
    repo, sha, _ = world
    out = tmp_path / "o.json"
    assert _record(repo, sha, "scn_plain:scenario", out) == sha
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["channels"]["report_json"][0]["text"] == '{"out":"MAIN-OUTPUT"}' and doc["base"] == sha


def test_the_child_gets_no_python_or_loader_variables_and_runs_in_mains_tree(world, tmp_path, monkeypatch):
    repo, sha, _ = world
    monkeypatch.setenv("PYTHONPATH", str(repo / "services/svc/src"))
    monkeypatch.setenv("PYTHONSTARTUP", str(repo / "x.py"))
    monkeypatch.setenv("LD_PRELOAD", "")
    monkeypatch.setenv("LD_LIBRARY_PATH", str(repo))
    monkeypatch.setenv("RR_X", "1")
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_env:scenario", out)
    got = json.loads(json.loads(out.read_text(encoding="utf-8"))["channels"]["report_json"][0]["text"])
    assert got == {"out": "MAIN-OUTPUT", "env": [], "cwd_in_tree": True}


def test_a_sys_path_entry_outside_the_archive_refuses_the_recording(world, tmp_path):
    repo, sha, _ = world
    with pytest.raises(ParityFixtureError, match="outside main's archived tree"):
        _record(repo, sha, "scn_syspath:scenario", tmp_path / "o.json")


def test_a_temp_dir_inside_the_branch_tree_is_refused(world, tmp_path, monkeypatch):
    repo, sha, _ = world
    inside = repo / "tmp-inside"
    inside.mkdir()
    monkeypatch.setattr(par.tempfile, "tempdir", str(inside))
    with pytest.raises(ParityFixtureError, match="inside the branch tree"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json")


def test_no_kernel_layer_refuses_by_default(world, tmp_path, monkeypatch):
    repo, sha, _ = world
    monkeypatch.setattr(par, "landlock_abi", lambda: 0)
    with pytest.raises(ParityFixtureError, match="isolation"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json")
    assert not (tmp_path / "o.json").exists()
    _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json", isolation="audit")     # asked for by name
    with pytest.raises(ParityFixtureError, match="isolation"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o2.json", isolation="landlock")
    with pytest.raises(ParityFixtureError, match="isolation"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o3.json", isolation="none")


def test_a_branch_tree_under_a_readable_root_cannot_be_isolated(world, tmp_path, monkeypatch):
    repo, sha, _ = world
    monkeypatch.setattr(par, "_SYSTEM_READ", (*par._SYSTEM_READ, str(tmp_path)))
    with pytest.raises(ParityFixtureError, match="readable"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json")


def test_the_copies_digest_sees_any_change(tmp_path):
    """Belt and braces behind the kernel layer: the child compares the copies' sha256 before and after the run.
    C7: the digest changes for a changed byte, an added file, a removed file and a renamed file."""
    d = tmp_path / "copies"
    (d / "a").mkdir(parents=True)
    (d / "a" / "x.py").write_text("x")
    base = par._tree_digest(str(d))
    assert par._tree_digest(str(d)) == base
    (d / "a" / "x.py").write_text("y")
    assert par._tree_digest(str(d)) != base
    (d / "a" / "x.py").write_text("x")
    assert par._tree_digest(str(d)) == base
    (d / "a" / "new.py").write_text("")
    assert par._tree_digest(str(d)) != base
    (d / "a" / "new.py").unlink()
    (d / "a" / "x.py").rename(d / "a" / "z.py")
    assert par._tree_digest(str(d)) != base


# ---- the kernel layer on its own (no audit hook): C7, each check fails against a planted bypass ------------------

def _child(code: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    boot = f"import sys\nsys.path.insert(0, {GUARDS_SRC!r})\n" + textwrap.dedent(code)
    return subprocess.run([sys.executable, "-I", "-c", boot], capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})})


@needs_landlock
def test_landlock_alone_stops_ctypes_reads_dir_writes_and_exec(tmp_path):
    branch = tmp_path / "branch"
    branch.mkdir()
    (branch / "f.py").write_text("BRANCH")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    r = _child(f"""
        import ctypes, os, subprocess
        from zbm_guards.parity import _landlock
        _landlock(read=[{str(allowed)!r}, *sorted({{sys.prefix, sys.base_prefix}})], write=[{str(allowed)!r}])
        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.open({str(branch / "f.py")!r}.encode(), os.O_RDONLY)
        print("ctypes_fd", fd)
        for fn in (lambda: os.mkdir({str(tmp_path / "MK")!r}),
                   lambda: os.rename({str(branch / "f.py")!r}, {str(branch / "g.py")!r}),
                   lambda: subprocess.run(["/bin/true"])):
            try:
                fn(); print("allowed")
            except OSError:
                print("denied")
        open({str(allowed / "ok.txt")!r}, "w").write("ok")
        print("write_allowed_ok")
    """)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["ctypes_fd", "-1", "denied", "denied", "denied", "write_allowed_ok"], r.stdout
    assert not (tmp_path / "MK").exists() and (branch / "f.py").exists()


def test_without_the_kernel_layer_the_same_child_does_reach_the_branch(tmp_path):
    """C7 control: the probe in the test above really can read and write when no layer is applied."""
    branch = tmp_path / "branch"
    branch.mkdir()
    (branch / "f.py").write_text("BRANCH")
    r = _child(f"""
        import ctypes, os
        libc = ctypes.CDLL(None, use_errno=True)
        print("ctypes_fd_ok", libc.open({str(branch / "f.py")!r}.encode(), os.O_RDONLY) >= 0)
        os.mkdir({str(tmp_path / "MK")!r})
    """)
    assert r.returncode == 0 and "ctypes_fd_ok True" in r.stdout, r.stderr
    assert (tmp_path / "MK").is_dir()


@pytest.mark.skipif(not par.namespace_available(), reason="mount namespaces are not available here")
def test_the_mount_namespace_covers_the_branch_tree(tmp_path):
    branch = tmp_path / "branch"
    branch.mkdir()
    (branch / "f.py").write_text("BRANCH")
    code = (f"import sys, os\nsys.path.insert(0, {GUARDS_SRC!r})\nfrom zbm_guards.parity import _hide\n"
            f"print(_hide([{str(branch)!r}]))\nprint(sorted(os.listdir({str(branch)!r})))\n")
    r = subprocess.run([*par._unshare_argv(), sys.executable, "-I", "-c", code], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split("\n")[:2] == ["1", "[]"], r.stdout
    assert (branch / "f.py").read_text() == "BRANCH"             # private namespace: the host still sees it


def test_isolation_names_are_checked(world, tmp_path):
    repo, sha, _ = world
    with pytest.raises(ParityFixtureError, match="isolation"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json", isolation="yes")
    with pytest.raises(ParityFixtureError, match="isolation"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json", isolation=True)


# ---- p40 against the round-2 API: _write_baseline, cases A-D ---------------------------------------------------

IMPL = {"v": "main"}


def _p40_scenario_c(rec, env):
    if IMPL["v"] == "main":
        rec.snapshot({"counts": {"1": 2, "null": 0}, "skus": ["a", "b"]})
    else:
        rec.snapshot({"counts": {1: 2, None: 0}, "skus": ("a", "b")})


def _p40_scenario_a(rec, env):
    import httpx
    tr = rec.record_requests(httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})))
    extra = {} if IMPL["v"] == "main" else {"x-customer-id": "gid://shopify/Customer/5550101"}
    with httpx.Client(transport=tr, base_url="https://ledger.example.com", timeout=5.0) as c:
        c.post("/events", content=b'{"kind":"scan"}', headers={"content-type": "application/json", **extra})


def _p40_scenario_b(rec, env):
    import httpx
    headers = {"content-type": "application/json"}
    if IMPL["v"] != "main":
        headers["retry-after"] = "3600"
    rec.response("status", httpx.Response(200, content=b'{"status":"ok"}', headers=headers))


@pytest.mark.parametrize("scn", [_p40_scenario_a, _p40_scenario_b, _p40_scenario_c])
def test_p40_cases_a_to_c_are_differences_with_the_new_writer(tmp_path, scn):
    fx = tmp_path / "fx.json"
    IMPL["v"] = "main"
    try:
        par._write_baseline(fx, run_scenario(scn, {}), base=MAIN_BASE, tree=MAIN_SERVICE_TREE,
                            scenario=scenario_name(scn), scenario_sha256=scenario_source_sha256(scn))
        IMPL["v"] = "branch"
        with pytest.raises((par.ParityMismatch, ParityFixtureError)):
            assert_switch_off_parity(scn, fx, switches=("RR_X",))
    finally:
        IMPL["v"] = "main"


def test_p40_case_d_a_forged_baseline_is_refused_by_verify(world, tmp_path):
    repo, sha, _ = world
    good = tmp_path / "good.json"
    _record(repo, sha, "scn_plain:scenario", good)
    doc = json.loads(good.read_text(encoding="utf-8"))
    forged = tmp_path / "forged.json"
    cap = par.ParityCapture({c: ((b'{"out":"BRANCH-OUTPUT"}',) if c == "report_json" else ()) for c in par.CHANNELS})
    par._write_baseline(forged, cap, base=doc["base"], tree=doc["tree"], scenario=doc["scenario"],
                        scenario_sha256=doc["scenario_sha256"])
    with pytest.raises(ParityFixtureError, match="not main's output"):
        verify_baseline(forged, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))
    verify_baseline(good, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                    scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))
