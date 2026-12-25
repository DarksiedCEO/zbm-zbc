"""Kept files (src/kept_files.py): bounded, by SHA-256, private, deletable per job, whole after a crash."""

from __future__ import annotations

import errno
import hashlib
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import kept_files as K  # noqa: E402
from kept_files import CannotSay, KeptFiles, Refusal  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = KeptFiles(tmp_path / "data")
    yield s
    s.close()


def names(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "jobs").rglob("*") if not p.is_dir())


def test_put_get_and_the_same_again(store):
    sha = store.put("job-1", "result", b"the scan")
    assert sha == hashlib.sha256(b"the scan").hexdigest() and store.get("job-1", "result", sha) == b"the scan"
    assert store.put("job-1", "result", b"the scan") == sha and names(store.root) == [sha]
    other = store.put("job-1", "result", b"a second try")
    assert store.get("job-1", "result", other) == b"a second try" and store.get("job-1", "result", sha) == b"the scan"
    assert store.get("job-1", "report", sha) is None and store.get("job-2", "result", sha) is None


def test_deleting_one_job_leaves_the_same_bytes_of_another(store):
    sha = store.put("job-1", "contact", b"same")
    store.put("job-1", "report", b"r")
    assert store.put("job-2", "contact", b"same") == sha
    assert store.delete_job("job-1") is True and store.get("job-1", "contact", sha) is None
    assert store.get("job-2", "contact", sha) == b"same" and names(store.root) == [sha]
    assert store.delete_job("job-1") is False


def test_everything_is_private(store):
    store.put("job-1", "report", b"x")
    for p in [store.root, *store.root.rglob("*")]:
        assert p.stat().st_mode & 0o077 == 0, p


@pytest.mark.parametrize("kind", sorted(K.MAX_BYTES))
def test_each_kind_has_its_limit(store, kind):
    top = K.MAX_BYTES[kind]
    sha = store.put("job-1", kind, b"x" * top)
    assert len(store.get("job-1", kind, sha)) == top
    with pytest.raises(Refusal):
        store.put("job-1", kind, b"x" * (top + 1))
    assert names(store.root) == [sha]


def test_the_folder_as_a_whole_is_bounded_also_after_a_restart(tmp_path):
    s = KeptFiles(tmp_path, max_total_bytes=10)
    s.put("a", "report", b"123456")
    with pytest.raises(CannotSay, match="at its limit"):
        s.put("b", "report", b"12345")
    s.close()
    s = KeptFiles(tmp_path, max_total_bytes=10)
    with pytest.raises(CannotSay, match="at its limit"):
        s.put("b", "report", b"12345")
    s.delete_job("a")
    s.put("b", "report", b"1234567890")
    s.close()


@pytest.mark.parametrize("job, kind, sha", [
    ("../x", "report", "0" * 64), ("", "report", "0" * 64), (".gone-1", "report", "0" * 64),
    ("a/b", "report", "0" * 64),
    ("a\n", "report", "0" * 64), ("a", "../report", "0" * 64), ("a", "report", "../../etc/passwd"),
    ("a", "report", "0" * 64 + "\n"), ("a", "report", "A" * 64), (None, "report", "0" * 64), ("a", "report", None)])
def test_names_that_could_leave_the_folder_are_refused(store, job, kind, sha):
    with pytest.raises(Refusal):
        store.get(job, kind, sha)
    if sha == "0" * 64:
        with pytest.raises(Refusal):
            store.put(job, kind, b"x")
        if kind == "report":
            with pytest.raises(Refusal):
                store.delete_job(job)


@pytest.mark.parametrize("bad", [b"", "text", None])
def test_nothing_to_keep_is_refused(store, bad):
    with pytest.raises(Refusal):
        store.put("a", "report", bad)


def test_a_damaged_file_is_never_handed_out_and_is_repaired_by_the_good_bytes(store):
    sha = store.put("a", "report", b"good")
    path = store.root / "jobs" / "a" / "report" / sha
    path.write_bytes(b"evil")
    with pytest.raises(CannotSay, match="does not match"):
        store.get("a", "report", sha)
    assert store.put("a", "report", b"good") == sha and store.get("a", "report", sha) == b"good"
    path.unlink()
    (store.root / "elsewhere").write_bytes(b"good")
    path.symlink_to(store.root / "elsewhere")                  # the right bytes, but not our file
    with pytest.raises(CannotSay):
        store.get("a", "report", sha)
    path.unlink()
    path.write_bytes(b"x" * (K.MAX_BYTES["report"] + 1))
    with pytest.raises(CannotSay):
        store.get("a", "report", sha)


def test_a_second_instance_is_refused_until_the_first_closes(tmp_path):
    first = KeptFiles(tmp_path)
    with pytest.raises(CannotSay, match="holds this data folder"):
        KeptFiles(tmp_path)
    first.close()
    with pytest.raises(CannotSay, match="closed"):
        first.put("a", "report", b"x")
    KeptFiles(tmp_path).close()


def test_a_folder_that_is_a_link_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "data").symlink_to(tmp_path / "real")
    with pytest.raises(CannotSay):
        KeptFiles(tmp_path / "data")


def test_disk_full_keeps_nothing_and_a_later_try_works(store, monkeypatch):
    real = os.write
    monkeypatch.setattr(K.os, "write", lambda fd, b: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full")))
    with pytest.raises(CannotSay, match="could not be kept"):
        store.put("a", "report", b"page")
    assert names(store.root) == []
    monkeypatch.setattr(K.os, "write", lambda fd, b: real(fd, b[:3]))              # short writes
    sha = store.put("a", "report", b"a longer page")
    assert store.get("a", "report", sha) == b"a longer page"


def test_the_file_and_its_folders_are_synced(store, monkeypatch):
    seen = []
    monkeypatch.setattr(K.os, "fsync", lambda fd: seen.append(os.readlink(f"/proc/self/fd/{fd}")))
    sha = store.put("a", "report", b"page")
    base = str(store.root / "jobs")
    assert ".tmp-" in seen[0] and {base, f"{base}/a", f"{base}/a/report"} <= set(seen), (seen, sha)


KILL = """
import os, signal, sys
sys.path.insert(0, sys.argv[1])
import kept_files as K
s = K.KeptFiles(sys.argv[2])
n = int(sys.argv[4])
def trap(name, f):
    def g(*a, **k):
        global n
        n -= 1
        if n == 0:
            os.kill(os.getpid(), signal.SIGKILL)
        return f(*a, **k)
    return g
class Os:
    def __getattr__(self, k):
        v = getattr(os, k)
        return trap(k, v) if k in ("write", "fsync", "replace", "rename", "open") else v
K.os = Os()
real = K.shutil.rmtree
def rmtree(p, **k):
    first = next(x for x in p.rglob("*") if not x.is_dir())
    first.unlink()
    trap("rmtree", real)(p, **k)
K.shutil.rmtree = rmtree
s.put("a", "report", b"new page") if sys.argv[3] == "put" else s.delete_job("a")
"""


@pytest.mark.parametrize("act", ["put", "delete"])
def test_a_kill_at_every_step_leaves_all_or_nothing(tmp_path, act):
    new = hashlib.sha256(b"new page").hexdigest()
    killed = 0
    for n in range(1, 40):
        root = tmp_path / f"{act}{n}"
        s = KeptFiles(root)
        old = [s.put("a", "result", b"old"), s.put("b", "result", b"other")]
        s.put("a", "contact", b"c")
        s.close()
        done = subprocess.run([sys.executable, "-c", KILL, SRC, str(root), act, str(n)], capture_output=True,
                              timeout=30, check=False)
        s = KeptFiles(root)
        assert s.get("b", "result", old[1]) == b"other"
        if act == "put":
            assert s.get("a", "result", old[0]) == b"old" and s.get("a", "report", new) in (None, b"new page")
            assert s.put("a", "report", b"new page") == new and s.get("a", "report", new) == b"new page"
        else:
            there = [s.get("a", k, hashlib.sha256(v).hexdigest()) is not None
                     for k, v in (("result", b"old"), ("contact", b"c"))]
            assert there in ([True, True], [False, False])
            s.delete_job("a")
            assert s.get("a", "result", old[0]) is None
        assert not [p for p in root.rglob("*") if p.name.startswith((".tmp-", ".gone-"))]
        s.close()
        if done.returncode == 0:
            break
        assert done.returncode == -signal.SIGKILL, done.stderr
        killed += 1
    assert killed >= 4 and done.returncode == 0
