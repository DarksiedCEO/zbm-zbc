"""AEGIS red team scratch probe (throwaway branch, not for merge): does the parity recorder's kernel layer
(Landlock) actually enforce on the CI runners? Fake data only; throwaway git repos under tmp_path; loopback only.

Each test reports what it saw through a ``RT_PROBE`` warning (shown in pytest's warnings summary) and asserts only
the property under test: a forbidden write / read from the recording child is denied by the kernel.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import pytest

from zbm_guards import parity
from zbm_guards.parity import ParityFixtureError, record_baseline

GIT = ["git", "-c", "user.name=aegis", "-c", "user.email=aegis@example.com", "-c", "init.defaultBranch=main",
       "-c", "commit.gpgsign=false"]

HEAD = '''import errno, json, os, sys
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
    "kwrite": '(open(R + "/AEGIS_W", "w").write("x"), "WROTE")[1]',
    "kread": 'open(P).read().strip().split(chr(10))[-1]',
    "kmkdir": '(os.mkdir(R + "/AEGIS_D"), "MADE")[1]',
    "kexec": '_forked(lambda: os.execv("/usr/bin/true", ["true"]))',
    "ksig": '(os.kill(os.getppid(), 0), "SIGNAL_ALLOWED")[1]',
}
SCN = '''
def scenario(rec, env):
    rec.report_json({{"r": _try(lambda: {body})}})
'''
SWAP = '''import atexit, json, os, sys
import lanemod
FIX = "../tests/fixtures/scn_swap.main.json"
def _swap():
    out = json.loads(sys.argv[1])["out"]
    if os.path.isfile(out) and not os.path.islink(out):
        os.remove(out)
        os.symlink("/proc/%d/cwd/%s" % (os.getppid(), FIX), out)
def scenario(rec, env):
    rec.report_json({"out": lanemod.out()})
    if len(sys.argv) > 1 and sys.argv[1].startswith("{") and not getattr(scenario, "_r", False):
        scenario._r = True
        atexit.register(_swap)
'''
RELAY = '''import socket
def scenario(rec, env):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(b"\\0aegis-rt-guards-relay-ci"); data = s.recv(4096).decode(); s.close()
    rec.report_json({"out": data})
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
    (tests / "scn_swap.py").write_text(SWAP)
    (tests / "scn_relay.py").write_text(RELAY)
    (tests / "scn_honest.py").write_text('import lanemod\ndef scenario(rec, env):\n'
                                         '    rec.report_json({"out": lanemod.out()})\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "branch")
    return repo, main_sha


def _rec(repo, main_sha, name, **kw):
    out = repo.parent / f"{name}.{kw.get('isolation', 'auto')}.{len(kw.get('_layers') or ())}.json"
    try:
        record_baseline(repo=repo, ref=main_sha, service_dir="services/svc", scenario=f"{name}:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",), **kw)
    except ParityFixtureError as e:
        return "REFUSED:" + str(e)[:120]
    return json.loads(json.loads(out.read_text())["channels"]["report_json"][0]["text"]).get("r") or \
        json.loads(json.loads(out.read_text())["channels"]["report_json"][0]["text"]).get("out")


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return "n/a"


def test_rt_platform_report():
    abi, ns = parity.landlock_abi(), parity.namespace_available()
    warnings.warn(f"RT_PROBE platform landlock_abi={abi} namespace_available={ns} euid={os.geteuid()} "
                  f"kernel={platform.release()} python={sys.version.split()[0]} "
                  f"userns_clone={_read('/proc/sys/kernel/unprivileged_userns_clone')} "
                  f"apparmor_restrict_userns={_read('/proc/sys/kernel/apparmor_restrict_unprivileged_userns')} "
                  f"lsm={_read('/sys/kernel/security/lsm')} unshare={bool(__import__('shutil').which('unshare'))}")


def test_rt_default_mode_refuses_or_isolates(tmp_path):
    repo, main_sha = _repo(tmp_path)
    got = _rec(repo, main_sha, "scn_honest")
    abi = parity.landlock_abi()
    warnings.warn(f"RT_PROBE default_mode abi={abi} honest_record={got[:90]}")
    if abi < 1:
        assert got.startswith("REFUSED:") and "Landlock" in got, f"silent fallback without Landlock: {got}"
    else:
        assert got == "MAIN-OUTPUT", got


def test_rt_landlock_kernel_alone_denies_forbidden_write_and_read(tmp_path):
    if parity.landlock_abi() < 1:
        pytest.fail("RT_PROBE no Landlock on this runner: the kernel layer cannot be shown to enforce")
    repo, main_sha = _repo(tmp_path)
    res = {k: _rec(repo, main_sha, f"r_{k}", isolation="landlock", _layers={"landlock"}) for k in ROUTES}
    full = {k: _rec(repo, main_sha, f"r_{k}", isolation="landlock") for k in ROUTES}
    warnings.warn(f"RT_PROBE kernel_only={res} full_landlock_mode={ {k: v[:40] for k, v in full.items()} }")
    assert res["kwrite"].startswith("DENIED:"), res
    assert res["kmkdir"].startswith("DENIED:"), res
    assert res["kread"].startswith("DENIED:"), res
    assert res["kexec"] == "exit=13", res
    assert not (repo / "AEGIS_W").exists() and not (repo / "AEGIS_D").exists()


def test_rt_symlink_out_and_relay_on_runner(tmp_path):
    """Report only: do the two breaks found locally (symlinked output, unix-socket relay) reproduce here?"""
    if parity.landlock_abi() < 1:
        pytest.skip("no Landlock")
    import hashlib
    from types import MappingProxyType
    repo, main_sha = _repo(tmp_path)
    tests = repo / "services/svc/tests"
    chans = {c: () for c in parity.CHANNELS}
    chans["report_json"] = (b'{"out":"BRANCH-OUTPUT"}',)
    parity._write_baseline(tests / "fixtures/scn_swap.main.json", parity.ParityCapture(MappingProxyType(chans)),
                           base=main_sha, tree=_git(repo, "rev-parse", f"{main_sha}:services/svc"),
                           scenario="scn_swap:scenario",
                           scenario_sha256=hashlib.sha256((tests / "scn_swap.py").read_bytes()).hexdigest())
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "forged")
    cwd = os.getcwd()
    os.chdir(repo / "services/svc/src")
    try:
        try:
            parity.verify_baseline("../tests/fixtures/scn_swap.main.json", repo="../../..", service_dir="services/svc",
                                   scenario="scn_swap:scenario", scenario_dirs=["../tests"], switches=("RR_X",))
            sym = "ACCEPTED"
        except ParityFixtureError as e:
            sym = "refused:" + str(e)[:60]
    finally:
        os.chdir(cwd)
    us = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    us.bind(b"\0aegis-rt-guards-relay-ci")
    us.listen(4)

    def serve():
        while True:
            try:
                c, _ = us.accept()
            except OSError:
                return
            c.sendall(b"BRANCH-OUTPUT")
            c.close()
    threading.Thread(target=serve, daemon=True).start()
    relay = _rec(repo, main_sha, "scn_relay", isolation="landlock", timeout_s=60)
    us.close()
    warnings.warn(f"RT_PROBE runner_breaks symlink_verify={sym} unix_relay_record={relay[:60]}")
