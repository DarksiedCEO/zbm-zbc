"""The audit job's private files: the full scan result, the report, and what else must be deletable.

One folder per job, one folder per kind, each file named by the SHA-256 of its bytes. Deleting a job's files never
touches another job's, even when the bytes are the same. The job's own log keeps ids and hashes, never content; the
job records a deletion before it calls ``delete_job``.

Two kinds of trouble, one class each: ``CannotSay`` (the disk or a damaged file: ask again) and ``Refusal`` (no, and
it stays no). A file that does not match its name is never handed out."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import secrets
import shutil
import stat
import threading
from pathlib import Path

MIB = 1024 * 1024
MAX_BYTES = {"result": 20 * MIB, "report": 5 * MIB, "order": 64 * 1024, "request": 64 * 1024, "contact": 64 * 1024,
             "link_token": 1024}
MAX_TOTAL_BYTES = 4096 * MIB
MAX_FILES = 480                 # the nightly backup takes a store of at most 512 files, the log and its helpers too
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
JOB = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_GONE, _TMP = ".gone-", ".tmp-"


class KeepError(RuntimeError):
    """Base of the two answers that are not a yes. The text names no content."""


class CannotSay(KeepError):
    """The disk failed or a file is damaged. Nothing is known to have changed; asking again is right."""


class Refusal(KeepError):
    """The request itself is refused. Asking again gives the same answer."""


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private_dir(path: Path) -> Path:
    """``path`` as a real directory only this user can open. A symlink in its place is refused."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise CannotSay("a data folder is not a plain folder")
    os.chmod(path, 0o700)
    return path


def _remove(path: Path) -> None:
    """A folder with all that is in it. A link in its place goes itself; what it leads to is not ours."""
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def _kept(folder: Path) -> list[Path]:
    """Every file below, never through a link."""
    if folder.is_symlink():
        raise CannotSay("a job's folder is not a plain folder")
    return [p for p in folder.rglob("*") if p.is_symlink() or not p.is_dir()]


def write_private(path: Path, data: bytes) -> None:
    """All of ``data`` under ``path``, or nothing: written aside, synced, then renamed. Raises OSError."""
    tmp = path.parent / f"{_TMP}{secrets.token_hex(8)}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    _fsync_dir(path.parent)


def read_private(path: Path, limit: int) -> bytes | None:
    """The file's bytes, or None when there is none. A link, a folder or a file over ``limit`` is ``CannotSay``."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CannotSay(f"a kept file could not be opened ({type(exc).__name__})") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        os.close(fd)
        raise CannotSay("a kept file is not what was written")
    with os.fdopen(fd, "rb") as fh:
        try:
            return fh.read(limit + 1)
        except OSError as exc:
            raise CannotSay(f"a kept file could not be read ({type(exc).__name__})") from None


class KeptFiles:
    """One instance per data folder: a second one, in this process or another, is refused at the start."""

    def __init__(self, root: str | os.PathLike, max_total_bytes: int = MAX_TOTAL_BYTES,
                 max_files: int | None = None):
        self._mutex = threading.RLock()
        self._max_total, self._max_files = max_total_bytes, max_files
        self._lock_fd: int | None = None
        try:
            self.root = private_dir(Path(root))
            fd = os.open(self.root / "kept.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                raise CannotSay("another process or instance holds this data folder") from None
            self._lock_fd = fd
            self._files = private_dir(self.root / "jobs")
            self._total = self._sweep()
        except OSError as exc:
            self.close()
            raise CannotSay(f"the data folder cannot be used ({type(exc).__name__})") from None

    def close(self) -> None:
        with self._mutex:
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None

    def _open(self) -> None:
        if self._lock_fd is None:
            raise CannotSay("this store is closed")

    def _sweep(self) -> int:
        """Finish what a crash left (a half-written file, a half-deleted job) and count the bytes kept."""
        total = 0
        for job in list(self._files.iterdir()):
            if job.name.startswith(_GONE):
                try:
                    _remove(job)
                except OSError:
                    pass                                    # ``jobs`` still names it
                continue
            if job.is_symlink():
                continue                                    # nothing of it is read, and a delete takes the link away
            for path in list(job.rglob("*")):
                if path.name.startswith(_TMP):
                    path.unlink()
                elif not path.is_dir():
                    total += path.lstat().st_size
        return total

    def _path(self, job: str, kind: str, sha: str) -> Path:
        if not isinstance(job, str) or not JOB.match(job) or kind not in MAX_BYTES or not isinstance(sha, str) \
                or not SHA256.match(sha):
            raise Refusal("not a job, a kind and a SHA-256")
        return self._files / job / kind / sha

    def put(self, job: str, kind: str, data: bytes) -> str:
        """Keep ``data``; returns its SHA-256. The same again is no second file."""
        if not isinstance(data, bytes) or not data:
            raise Refusal("nothing to keep")
        sha = hashlib.sha256(data).hexdigest()
        path = self._path(job, kind, sha)
        if len(data) > MAX_BYTES[kind]:
            raise Refusal(f"a {kind} is larger than {MAX_BYTES[kind]} bytes")
        with self._mutex:
            self._open()
            old = 0
            try:
                if read_private(path, MAX_BYTES[kind]) == data:
                    _fsync_dir(path.parent)
                    return sha
                old = path.lstat().st_size if path.is_file() and not path.is_symlink() else 0
            except CannotSay:
                pass                                # damaged: the good bytes are in hand and replace it
            except OSError as exc:
                raise CannotSay(f"a kept file could not be read ({type(exc).__name__})") from None
            if self._total - old + len(data) > self._max_total:
                raise CannotSay("the data folder is at its limit; delete finished jobs first")
            if self._max_files is not None and not old:
                if sum(1 for p in self._files.rglob("*") if not p.is_dir()) >= self._max_files:
                    raise CannotSay("the data folder holds as many files as it may; delete finished jobs first")
            try:
                private_dir(path.parent.parent)
                private_dir(path.parent)
                write_private(path, data)
                _fsync_dir(path.parent.parent)
                _fsync_dir(self._files)
            except OSError as exc:
                raise CannotSay(f"a file could not be kept ({type(exc).__name__})") from None
            self._total += len(data) - old
            return sha

    def get(self, job: str, kind: str, sha256: str) -> bytes | None:
        """The bytes this SHA-256 names, None when they are not (or no longer) kept."""
        path = self._path(job, kind, sha256)
        with self._mutex:
            self._open()
            data = read_private(path, MAX_BYTES[kind])
        if data is not None and hashlib.sha256(data).hexdigest() != sha256:
            raise CannotSay("a kept file does not match its name")
        return data

    def delete_job(self, job: str) -> bool:
        """Delete every file of one job; True when there were any. After it returns none of them can be read, and a
        crash in the middle cannot bring one back."""
        folder = self._path(job, "result", "0" * 64).parent.parent
        with self._mutex:
            self._open()
            gone = self._files / f"{_GONE}{job}-{secrets.token_hex(8)}"
            try:
                before = [p for p in self._files.iterdir() if self._job_of(p) == job and p != folder]
                for old in before:                          # an earlier delete that did not finish
                    _remove(old)
                os.rename(folder, gone)
            except FileNotFoundError:
                return bool(before)
            except OSError as exc:
                raise CannotSay(f"a job's files could not be deleted ({type(exc).__name__})") from None
            try:
                _fsync_dir(self._files)
                self._total -= 0 if gone.is_symlink() else sum(p.lstat().st_size for p in _kept(gone))
                _remove(gone)
                _fsync_dir(self._files)
            except OSError as exc:
                raise CannotSay(f"a job's files are being deleted ({type(exc).__name__})") from None
            return True

    @staticmethod
    def _job_of(path: Path) -> str:
        name = path.name
        return name[len(_GONE):-17] if name.startswith(_GONE) else name

    def jobs(self) -> set[str]:
        """Every job of which anything is left on the disk, also a folder whose deletion did not finish. This is a look
        at the disk, not a memory of what was done."""
        with self._mutex:
            self._open()
            try:
                return {self._job_of(p) for p in self._files.iterdir()}
            except OSError as exc:
                raise CannotSay(f"the data folder cannot be read ({type(exc).__name__})") from None

    def left(self, job: str) -> set[tuple[str, str]]:
        """What is on the disk of one job: (kind, name). A deletion that did not finish counts as kind ``gone``."""
        self._path(job, "result", "0" * 64)
        with self._mutex:
            self._open()
            try:
                out = {("gone", p.name) for p in self._files.iterdir() if p.name.startswith(_GONE)
                       and self._job_of(p) == job}
                folder = self._files / job
                if folder.is_symlink():
                    return out | {("link", job)}
                return out | {(p.parent.name, p.name) for p in _kept(folder)}
            except OSError as exc:
                raise CannotSay(f"a job's files cannot be listed ({type(exc).__name__})") from None

    def trim_job(self, job: str, kind: str, sha256: str) -> None:
        """Delete everything of the job but this one file."""
        keep = self._path(job, kind, sha256)
        with self._mutex:
            self._open()
            try:
                for old in [p for p in self._files.iterdir() if p.name.startswith(_GONE) and self._job_of(p) == job]:
                    _remove(old)
                folder = self._files / job
                for path in _kept(folder) if folder.is_symlink() or folder.exists() else []:
                    if path != keep:
                        size = path.lstat().st_size
                        path.unlink()
                        self._total -= size
                        _fsync_dir(path.parent)
            except OSError as exc:
                raise CannotSay(f"a job's files are being deleted ({type(exc).__name__})") from None
