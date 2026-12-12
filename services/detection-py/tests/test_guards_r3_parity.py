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


# ---- each layer alone (``_layers=``, tests only), with a no-layer control that shows the route is real (C7) --------

SCN_IMPORT_TIME_PATH = '''import os, sys
sys.path.append(os.environ["OUTSIDE"])
def scenario(rec, env):
    if os.environ["OUTSIDE"] in sys.path:
        sys.path.remove(os.environ["OUTSIDE"])          # gone before the run: only the post-import check sees it
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_RUN_PATH = '''import os, sys
def scenario(rec, env):
    if os.environ["OUTSIDE"] not in sys.path:
        sys.path.append(os.environ["OUTSIDE"])           # added during the run: only the post-run check sees it
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_MODULE_FILE = '''import os, sys
sys.path.insert(0, os.environ["OUTSIDE"])
import outmod
sys.path.remove(os.environ["OUTSIDE"])
def scenario(rec, env):
    import lanemod
    rec.report_json({"out": lanemod.out() + outmod.X})
'''
SCN_DIRFD = '''import os, stat, tempfile
def scenario(rec, env):
    d = tempfile.mkdtemp()
    fd = os.open(d, os.O_RDONLY)
    try:
        os.mkdir("a", dir_fd=fd)
        with open(os.path.join(d, "f"), "w") as fh:
            fh.write("x")
        os.rename("f", "g", src_dir_fd=fd, dst_dir_fd=fd)
        os.link("g", "h", src_dir_fd=fd, dst_dir_fd=fd)
        os.symlink("g", "s", dir_fd=fd)
        os.chmod("g", 0o600, dir_fd=fd)
        os.chown("g", -1, -1, dir_fd=fd)
        os.utime("g", None, dir_fd=fd)
        os.mkfifo("p", dir_fd=fd)
        os.mknod("n", 0o600 | stat.S_IFREG, dir_fd=fd)
        names = sorted(os.listdir(d))
        for n in ("g", "h", "s", "p", "n"):
            os.remove(n, dir_fd=fd)
        os.rmdir("a", dir_fd=fd)
    finally:
        os.close(fd)
    import lanemod
    rec.report_json({"out": lanemod.out(), "names": names})
'''


def _add(repo: Path, name: str, body: str) -> None:
    (repo / "services/svc/tests" / f"{name}.py").write_text(body)


@needs_landlock
@pytest.mark.parametrize("scn", sorted(ROUTES))
def test_the_landlock_layer_alone_keeps_the_branch_out_and_the_disk_clean(world, tmp_path, scn):
    repo, sha, outside = world
    before = _tree_state(repo, outside)
    out = tmp_path / "o.json"
    try:
        _record(repo, sha, f"{scn}:scenario", out, _layers={"landlock"})
    except ParityFixtureError:
        assert not out.exists()
    else:
        assert "BRANCH-OUTPUT" not in out.read_text(encoding="utf-8")
    assert _tree_state(repo, outside) == before


@pytest.mark.parametrize("scn", sorted(ROUTES))
def test_the_hook_layer_alone_refuses_every_route(world, tmp_path, scn):
    repo, sha, outside = world
    before = _tree_state(repo, outside)
    with pytest.raises(ParityFixtureError):
        _record(repo, sha, f"{scn}:scenario", tmp_path / "o.json", _layers={"hook"})
    assert _tree_state(repo, outside) == before


def test_with_no_layer_the_routes_are_real(world, tmp_path):
    """C7 control for the two tests above: no layer at all and the branch output / outside write go through."""
    repo, sha, outside = world
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_ctypes:scenario", out, _layers=set())
    assert "BRANCH-OUTPUT" in out.read_text(encoding="utf-8")
    _record(repo, sha, "scn_mkdir:scenario", tmp_path / "o2.json", _layers=set())
    assert (outside / "MKDIR_OUTSIDE").is_dir()
    _record(repo, sha, "scn_write_archive:scenario", tmp_path / "o3.json", _layers=set())


def test_the_digest_layer_alone_refuses_a_changed_archive(world, tmp_path):
    repo, sha, _ = world
    with pytest.raises(ParityFixtureError, match="changed main's archived tree"):
        _record(repo, sha, "scn_write_archive:scenario", tmp_path / "o.json", _layers={"digest"})


@pytest.mark.parametrize("name,body,what", [("scn_itp", SCN_IMPORT_TIME_PATH, "sys.path entry"),
                                            ("scn_rp", SCN_RUN_PATH, "sys.path entry"),
                                            ("scn_mf", SCN_MODULE_FILE, "module file")])
def test_the_import_check_alone_sees_paths_and_module_files_outside(world, tmp_path, name, body, what):
    repo, sha, outside = world
    (outside / "outmod.py").write_text('X = "-outside"\n')
    _add(repo, name, body)
    with pytest.raises(ParityFixtureError, match=what):
        _record(repo, sha, f"{name}:scenario", tmp_path / "o.json", _layers={"imports"})
    _record(repo, sha, f"{name}:scenario", tmp_path / "o2.json", _layers=set())     # control: not refused


@pytest.mark.parametrize("layers", [None, {"hook"}])
def test_dir_fd_relative_writes_inside_the_temp_dir_are_allowed(world, tmp_path, layers):
    repo, sha, _ = world
    _add(repo, "scn_dirfd", SCN_DIRFD)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_dirfd:scenario", out, _layers=layers)
    got = json.loads(json.loads(out.read_text(encoding="utf-8"))["channels"]["report_json"][0]["text"])
    assert got == {"out": "MAIN-OUTPUT", "names": ["a", "g", "h", "n", "p", "s"]}


def test_unknown_layers_are_refused(world, tmp_path):
    repo, sha, _ = world
    with pytest.raises(ParityFixtureError, match="layers"):
        _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json", _layers={"hook", "magic"})


@needs_landlock
def test_landlock_abi_1_is_enough(world, tmp_path, monkeypatch):
    repo, sha, _ = world
    monkeypatch.setattr(par, "landlock_abi", lambda: 1)
    _record(repo, sha, "scn_plain:scenario", tmp_path / "o.json", isolation="landlock")


# ---- unit rules for the kernel-layer helpers -------------------------------------------------------------------

def test_landlock_handled_rights_per_abi():
    assert par._ll_handled(1) == (1 << 13) - 1
    assert par._ll_handled(2) == (1 << 14) - 1
    assert par._ll_handled(3) == par._ll_handled(4) == (1 << 15) - 1
    assert par._ll_handled(5) == par._ll_handled(6) == (1 << 16) - 1
    assert (par._LL_EXECUTE, par._LL_WRITE_FILE, par._LL_READ_FILE, par._LL_READ_DIR) == (1, 2, 4, 8)
    assert (par._LL_TRUNCATE, par._LL_IOCTL_DEV) == (1 << 14, 1 << 15)
    assert (par._LL_CREATE, par._LL_ADD, par._LL_RESTRICT) == (444, 445, 446)


def test_landlock_abi_is_zero_off_linux_on_errors_and_never_negative(monkeypatch):
    class Lib:
        def __init__(self, v):
            self.v = v

        def syscall(self, *a):
            if isinstance(self.v, Exception):
                raise self.v
            return self.v
    monkeypatch.setattr(par, "_libc", lambda: Lib(-1))
    assert par.landlock_abi() == 0
    monkeypatch.setattr(par, "_libc", lambda: Lib(OSError("no libc")))
    assert par.landlock_abi() == 0
    monkeypatch.setattr(par, "_libc", lambda: Lib(4))
    assert par.landlock_abi() == 4
    monkeypatch.setattr(par.sys, "platform", "darwin")
    assert par.landlock_abi() == 0


def test_strace_findings_name_branch_paths_and_extra_processes(tmp_path):
    log = tmp_path / "s.log"
    log.write_text('\n'.join([
        '100 execve("/usr/bin/python3", ["python3"], 0x0) = 0',
        '100 openat(AT_FDCWD, "/repo/src/lanemod.py", O_RDONLY) = -1 EACCES',
        '100 openat(AT_FDCWD, "/repo/tmpok/x", O_RDONLY) = 3',
        '100 openat(AT_FDCWD, "/elsewhere/x", O_RDONLY) = 3',
        '101 execve("/bin/sh", ["sh"], 0x0) = -1 EACCES',
        '102 execve("/bin/sh", ["sh"], 0x0) = 0']) + "\n")
    found = par._strace_findings(log, ["/repo"], ["/repo/tmpok"])
    assert found == ["/repo/src/lanemod.py (strace)", "start a process (strace: execve)"]
    log.write_text('100 execve("/usr/bin/python3", ["python3"], 0x0) = 0\n100 openat(AT_FDCWD, "/ok", 0) = 3\n')
    assert par._strace_findings(log, ["/repo"], []) == []


def test_the_digest_does_not_depend_on_directory_listing_order(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    names = [f"d{i:02d}" for i in range(40)]
    for root, order in ((a, names), (b, list(reversed(names)))):
        for n in order:
            (root / n).mkdir(parents=True)
            (root / n / "f").write_text(n)
    assert par._tree_digest(str(a)) == par._tree_digest(str(b))


@needs_landlock
def test_landlock_grants_exactly_the_listed_rights(tmp_path):
    ro, rw = tmp_path / "ro", tmp_path / "rw"
    ro.mkdir()
    rw.mkdir()
    (ro / "r.txt").write_text("R")
    (rw / "w.txt").write_text("old")
    exe = rw / "true"
    exe.write_bytes(Path("/bin/true").read_bytes())
    exe.chmod(0o755)
    r = _child(f"""
        import os, subprocess
        from zbm_guards.parity import _landlock, landlock_abi
        def nfds():
            n = 0
            for i in range(512):
                try:
                    os.fstat(i); n += 1
                except OSError:
                    pass
            return n
        before = nfds()
        got = _landlock(read=["/nonexistent-first", {str(ro)!r}, *sorted({{sys.prefix, sys.base_prefix}})],
                        write=[{str(rw)!r}])
        print("abi_ok", got == landlock_abi() and got >= 1)
        print("fds_ok", nfds() == before)
        print("read", open({str(ro / "r.txt")!r}).read(), sorted(os.listdir({str(ro)!r})))
        def tryit(fn):
            try:
                fn(); return "ok"
            except OSError:
                return "denied"
        print("ro_write", tryit(lambda: open({str(ro / "r.txt")!r}, "a").write("x")))
        print("ro_mkdir", tryit(lambda: os.mkdir({str(ro / "m")!r})))
        print("rw_append", tryit(lambda: open({str(rw / "w.txt")!r}, "a").write("x")))
        print("rw_truncate", tryit(lambda: os.truncate({str(rw / "w.txt")!r}, 0)))
        print("rw_mkdir", tryit(lambda: os.mkdir({str(rw / "m")!r})))
        print("rw_rename", tryit(lambda: os.rename({str(rw / "m")!r}, {str(rw / "m2")!r})))
        print("rw_rmdir", tryit(lambda: os.rmdir({str(rw / "m2")!r})))
        print("rw_exec", tryit(lambda: subprocess.run([{str(exe)!r}])))
    """)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["abi_ok True", "fds_ok True", "read R ['r.txt']", "ro_write denied",
                                     "ro_mkdir denied", "rw_append ok", "rw_truncate ok", "rw_mkdir ok",
                                     "rw_rename ok", "rw_rmdir ok", "rw_exec denied"], r.stdout


# ---- mutation round 2: the hook's event table, _hide's flags, Landlock's failure paths (no kernel needed) ---------

_TABLE_DRIVER = r'''
import json, os, stat, sys
sys.path.insert(0, GUARDS)
from zbm_guards import parity as par
allowed, outside, mode = sys.argv[1], sys.argv[2], sys.argv[3]
violations = []
par._install_sandbox({"read": ["/"], "write": [allowed]}, violations)
# mode "dirfd_out": cwd allowed, dir_fd outside -> every relative write must be refused (dir_fd index is right)
# mode "dirfd_in":  cwd outside, dir_fd allowed -> every relative write must be allowed (path index is right)
base, cwd = (outside, allowed) if mode == "dirfd_out" else (allowed, outside)
os.chdir(cwd)
fd = os.open(base, os.O_RDONLY)
calls = {
    "os.mkdir": lambda: os.mkdir("d", dir_fd=fd),
    "os.rename": lambda: os.rename("f", "g", src_dir_fd=fd, dst_dir_fd=fd),
    "os.remove": lambda: os.remove("f", dir_fd=fd),
    "os.rmdir": lambda: os.rmdir("d", dir_fd=fd),
    "os.link": lambda: os.link("f", "h", src_dir_fd=fd, dst_dir_fd=fd),
    "os.symlink": lambda: os.symlink("f", "s", dir_fd=fd),
    "os.chmod": lambda: os.chmod("f", 0o600, dir_fd=fd),
    "os.chown": lambda: os.chown("f", -1, -1, dir_fd=fd),
    "os.utime": lambda: os.utime("f", None, dir_fd=fd),
    "os.truncate": lambda: os.truncate(os.path.join(base, "f"), 0),
    "os.setxattr": lambda: os.setxattr(os.path.join(base, "f"), "user.t", b"1"),
    "os.removexattr": lambda: os.removexattr(os.path.join(base, "f"), "user.t"),
}
out = {}
for name, fn in calls.items():
    before = len(violations)
    for f in ("f",):
        p = os.path.join(base, f)
        if not os.path.exists(p):
            with open(os.open(p, os.O_CREAT | os.O_WRONLY, 0o644), "w") if False else open(p, "a"):
                pass
    try:
        fn()
    except OSError:
        pass
    out[name] = len(violations) > before
print(json.dumps(out))
'''


@pytest.mark.parametrize("mode,refused", [("dirfd_out", True), ("dirfd_in", False)])
def test_every_write_event_resolves_its_path_and_dir_fd(tmp_path, mode, refused):
    """Pins each row of _PATH_WRITE_EVENTS: a wrong path index or a wrong dir_fd index flips one of the two modes."""
    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    for d in (allowed, outside):
        (d / "f").write_text("x")
    code = _TABLE_DRIVER.replace("GUARDS", repr(GUARDS_SRC), 1)
    r = subprocess.run([sys.executable, "-I", "-c", code, str(allowed), str(outside), mode], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    linux_events = set(par._PATH_WRITE_EVENTS) - {"os.chflags", "os.lchflags", "os.lchmod"}
    assert set(got) == linux_events
    if mode == "dirfd_out":
        assert all(got.values()), {k: v for k, v in got.items() if not v}
    else:
        # the open() that creates "f" is inside; only an event whose path/dir_fd index is wrong is refused here
        assert not any(v for k, v in got.items() if k not in ("os.truncate", "os.setxattr", "os.removexattr")), got
    assert refused == (mode == "dirfd_out")


def test_events_cpython_does_not_audit_are_not_in_the_table():
    """C5: os.mkfifo / os.mknod raise no audit event, so listing them would promise a check that never runs."""
    assert not {"os.mkfifo", "os.mknod"} & set(par._PATH_WRITE_EVENTS)
    assert "os.mkfifo" in (par.__doc__ or "")


def test_the_table_lists_its_platform_only_events():
    """chflags, lchflags and lchmod do not exist on Linux (equivalent mutants there); they stay for other systems."""
    assert {"os.chflags", "os.lchflags", "os.lchmod"} <= set(par._PATH_WRITE_EVENTS)
    assert par._PATH_WRITE_EVENTS["os.chflags"] == ((0, None),)
    assert par._PATH_WRITE_EVENTS["os.lchflags"] == ((0, None),)
    assert par._PATH_WRITE_EVENTS["os.lchmod"] == ((0, None),)


class _FakeLibc:
    def __init__(self, fail: str = "", mount_rc: int = 0):
        import ctypes
        self.ctypes = ctypes
        self.fail, self.mount_rc, self.rules, self.mounts, self.calls = fail, mount_rc, [], [], []

    def syscall(self, nr, *args):
        self.calls.append(nr)
        if nr == par._LL_CREATE:
            if args[0] is None:
                return 3                                  # the ABI query
            return -1 if self.fail == "create" else os.open("/dev/null", os.O_RDONLY)
        if nr == par._LL_ADD:
            self.rules.append((args[2]._obj.allowed_access, self.ctypes.sizeof(args[2]._obj)))
            return -1 if self.fail == "add" else 0
        if nr == par._LL_RESTRICT:
            return -1 if self.fail == "restrict" else 0
        raise AssertionError(nr)

    def prctl(self, *args):
        self.calls.append(("prctl", args))
        return -1 if self.fail == "prctl" else 0

    def mount(self, *args):
        self.mounts.append(args)
        return self.mount_rc


@pytest.mark.parametrize("fail,msg", [("create", "create_ruleset"), ("add", "add_rule"), ("prctl", "NO_NEW_PRIVS"),
                                      ("restrict", "restrict_self")])
def test_landlock_failures_raise_and_never_half_apply(tmp_path, monkeypatch, fail, msg):
    lib = _FakeLibc(fail)
    monkeypatch.setattr(par, "_libc", lambda: lib)
    monkeypatch.setattr(par.sys, "platform", "linux")
    with pytest.raises(OSError, match=msg):
        par._landlock([str(tmp_path)], [str(tmp_path)])
    if fail in ("create", "add", "prctl"):
        assert par._LL_RESTRICT not in lib.calls          # never restricted after a failed step


def test_landlock_rules_carry_the_exact_rights(tmp_path, monkeypatch):
    lib = _FakeLibc()
    monkeypatch.setattr(par, "_libc", lambda: lib)
    monkeypatch.setattr(par.sys, "platform", "linux")
    f = tmp_path / "file.txt"
    f.write_text("x")
    abi = par._landlock([str(tmp_path), str(tmp_path / "missing")], [str(tmp_path), str(f)])
    handled = par._ll_handled(3)
    file_bits = par._LL_EXECUTE | par._LL_WRITE_FILE | par._LL_READ_FILE | par._LL_TRUNCATE | par._LL_IOCTL_DEV
    assert abi == 3
    assert lib.rules == [(par._LL_READ_FILE | par._LL_READ_DIR, 12), (handled & ~par._LL_EXECUTE, 12),
                         (handled & ~par._LL_EXECUTE & file_bits, 12)]
    assert ("prctl", (38, 1, 0, 0, 0)) in lib.calls and lib.calls[-1] == par._LL_RESTRICT


def test_landlock_refuses_without_the_kernel_feature(monkeypatch):
    monkeypatch.setattr(par, "landlock_abi", lambda: 0)
    with pytest.raises(OSError, match="not available"):
        par._landlock([], [])
    monkeypatch.setattr(par, "landlock_abi", lambda: 1)
    lib = _FakeLibc("create")
    monkeypatch.setattr(par, "_libc", lambda: lib)
    with pytest.raises(OSError, match="create_ruleset"):        # ABI 1 is accepted (it reaches the create call)
        par._landlock([], [])


def test_hide_mounts_an_empty_read_only_noexec_tmpfs(monkeypatch):
    lib = _FakeLibc()
    monkeypatch.setattr(par, "_libc", lambda: lib)
    assert par._hide(["/a", "/b"]) == 2
    assert lib.mounts == [(b"tmpfs", b"/a", b"tmpfs", 15, b"size=4k,mode=0555"),
                          (b"tmpfs", b"/b", b"tmpfs", 15, b"size=4k,mode=0555")]
    lib2 = _FakeLibc(mount_rc=-1)
    monkeypatch.setattr(par, "_libc", lambda: lib2)
    assert par._hide(["/a"]) == 0                                # a refused mount is counted as not covered


def test_unshare_argv_maps_a_user_namespace_only_when_not_root(monkeypatch):
    monkeypatch.setattr(par.os, "geteuid", lambda: 0)
    assert par._unshare_argv() == ["unshare", "--mount", "--propagation", "private", "--"]
    monkeypatch.setattr(par.os, "geteuid", lambda: 1000)
    assert par._unshare_argv() == ["unshare", "--mount", "--propagation", "private", "--user", "--map-root-user",
                                   "--"]


def test_namespace_probe_is_false_without_unshare_and_cached(monkeypatch):
    monkeypatch.setattr(par, "_NS_CACHE", {})
    monkeypatch.setattr(par.shutil, "which", lambda name: None)
    assert par.namespace_available() is False
    monkeypatch.setattr(par.shutil, "which", lambda name: "/usr/bin/unshare")
    assert par.namespace_available() is False                     # cached
    monkeypatch.setattr(par, "_NS_CACHE", {})

    def boom(*a, **k):
        raise OSError("no unshare")
    monkeypatch.setattr(par.subprocess, "run", boom)
    assert par.namespace_available() is False
