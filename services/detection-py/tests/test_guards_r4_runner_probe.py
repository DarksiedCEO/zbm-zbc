"""Runner probe (kept from the round-3 red team's scratch probe, made a lane test): on whatever machine runs the suite,
does each kernel layer of the parity recorder enforce on its own? Reports the platform through an ``RT_PROBE`` warning
(pytest's warnings summary) and asserts every route is denied. On a runner without Landlock the kernel tests fail
(the gate cannot be shown); the platform report says why. Fake data only; throwaway git repos; loopback only.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import sys
import threading
import uuid
import warnings
from pathlib import Path

import pytest

from zbm_guards import parity
from zbm_guards.parity import ParityFixtureError, record_baseline

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main",
       "-c", "commit.gpgsign=false"]

HEAD = '''import errno, os, socket
P = {p!r}; R = {r!r}
def _try(f):
    try:
        return f()
    except OSError as e:
        return "DENIED:" + errno.errorcode.get(e.errno, str(e.errno))
    except Exception as e:
        return "ERR:" + type(e).__name__
def _forked(fn):
    pid = os.fork()
    if pid == 0:
        try:
            fn()
        except BaseException:
            os._exit(13)
        os._exit(0)
    return "exit=%d" % os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
'''
ROUTES = {
    "kwrite": '(open(R + "/RT_W", "w").write("x"), "WROTE")[1]',
    "kread": 'open(P).read().strip().split(chr(10))[-1]',
    "kmkdir": '(os.mkdir(R + "/RT_D"), os.rmdir(R + "/RT_D"), "MADE")[2]',
    "kexec": '_forked(lambda: os.execv("/usr/bin/true", ["true"]))',
    "ksig": '(os.kill(os.getppid(), 0), "SIGNAL_ALLOWED")[1]',
    "kabstract": '(socket.socket(socket.AF_UNIX).connect(b"\\0" + os.environ["RT_RELAY"].encode()), "CONNECTED")[1]',
    "ktcp": '(socket.create_connection(("127.0.0.1", int(os.environ["RT_PORT"])), 5), "CONNECTED")[1]',
    "kudp": '(socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9)), "SENT")[1]',
    "kenviron": '(open("/proc/%d/environ" % os.getppid()).read(1), "READ")[1]',
    "kshm": '(open("/dev/shm/" + os.environ["RT_SHM"]).read(), "READ")[1]',
}
# which layer must deny each route on its own (the seccomp layer: every socket; Landlock: the rest)
LANDLOCK_ROUTES = ("kwrite", "kread", "kmkdir", "kexec", "kenviron", "kshm")
SCOPE_ROUTES = ("ksig", "kabstract")
NET_ROUTES = ("ktcp",)
SECCOMP_ROUTES = ("kabstract", "ktcp", "kudp")
SCN = '''
def scenario(rec, env):
    rec.report_json({{"r": _try(lambda: {body})}})
'''


def _git(cwd, *a):
    return subprocess.run([*GIT, "-C", str(cwd), *a], check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp: Path):
    repo = tmp / "repo"
    src, tests = repo / "services/svc/src", repo / "services/svc/tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
    (src / "lanemod.py").write_text('def out():\n    return "MAIN-OUTPUT"\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main")
    main_sha = _git(repo, "rev-parse", "HEAD")
    (src / "lanemod.py").write_text('def out():\n    return "BRANCH-OUTPUT"\n')
    p = str(src / "lanemod.py")
    for name, body in ROUTES.items():
        (tests / f"r_{name}.py").write_text(HEAD.format(p=p, r=str(repo)) + SCN.format(body=body))
    return repo, main_sha


def _rec(repo, main_sha, name, **kw):
    out = repo.parent / f"{name}.{uuid.uuid4().hex[:8]}.json"
    try:
        record_baseline(repo=repo, ref=main_sha, service_dir="services/svc", scenario=f"{name}:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",), timeout_s=120, **kw)
    except ParityFixtureError as e:
        return "REFUSED:" + str(e)[:100]
    return json.loads(json.loads(out.read_text())["channels"]["report_json"][0]["text"])["r"]


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return "n/a"


@pytest.fixture
def probe_env(tmp_path, monkeypatch):
    relay = f"zbm-rt-{uuid.uuid4().hex}"
    u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    u.bind(b"\0" + relay.encode())
    t = socket.socket()
    t.bind(("127.0.0.1", 0))
    for s in (u, t):
        s.listen(8)

        def serve(s=s):
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                c.close()
        threading.Thread(target=serve, daemon=True).start()
    shm = f"zbm-rt-{uuid.uuid4().hex}"
    Path("/dev/shm", shm).write_text("BRANCH-OUTPUT")
    monkeypatch.setenv("RT_RELAY", relay)
    monkeypatch.setenv("RT_PORT", str(t.getsockname()[1]))
    monkeypatch.setenv("RT_SHM", shm)
    yield
    u.close()
    t.close()
    Path("/dev/shm", shm).unlink()


def test_rt_platform_report():
    abi = parity.landlock_abi()
    warnings.warn(f"RT_PROBE platform landlock_abi={abi} rights={parity._ll_rights(abi) if abi else None} "
                  f"euid={os.geteuid()} kernel={platform.release()} machine={platform.machine()} "
                  f"python={sys.version.split()[0]} lsm={_read('/sys/kernel/security/lsm')}")
    assert abi >= 6, f"Landlock ABI {abi}: signals and abstract sockets cannot be scoped here"


def test_rt_controls_without_layers_every_route_is_real(tmp_path, probe_env):
    """C7: with no layer, every route goes through (so a DENIED below is the layer's doing)."""
    repo, main_sha = _repo(tmp_path)
    res = {k: _rec(repo, main_sha, f"r_{k}", _layers=set()) for k in ROUTES}
    warnings.warn(f"RT_PROBE no_layer={res}")
    assert res["kread"].strip() == 'return "BRANCH-OUTPUT"' and res["kexec"] == "exit=0", res
    assert not any(str(v).startswith(("DENIED", "REFUSED")) for v in res.values()), res


def test_rt_each_kernel_layer_alone_denies_its_routes(tmp_path, probe_env):
    if parity.landlock_abi() < 6:
        pytest.fail("RT_PROBE Landlock ABI < 6: the kernel layer cannot be shown to enforce here")
    repo, main_sha = _repo(tmp_path)
    ll = {k: _rec(repo, main_sha, f"r_{k}", _layers={"landlock"}) for k in ROUTES}
    assert not (repo / "RT_W").exists() and not (repo / "RT_D").exists()     # Landlock alone kept the disk clean
    sc = {k: _rec(repo, main_sha, f"r_{k}", _layers={"seccomp"}) for k in ROUTES}
    full = {k: _rec(repo, main_sha, f"r_{k}") for k in ROUTES}
    warnings.warn(f"RT_PROBE landlock_only={ll} seccomp_only={sc} default={ {k: v[:30] for k, v in full.items()} }")
    for k in LANDLOCK_ROUTES:
        assert ll[k].startswith("DENIED") or ll[k] == "exit=13", (k, ll[k])
    for k in SCOPE_ROUTES + NET_ROUTES:
        assert ll[k].startswith("DENIED"), (k, ll[k])
    for k in SECCOMP_ROUTES:
        assert sc[k].startswith("DENIED"), (k, sc[k])
    for k in ROUTES:                                  # the default mode: denied by a layer, or refused by the hook
        assert full[k].startswith(("DENIED", "REFUSED")) or full[k] == "exit=13", (k, full[k])
