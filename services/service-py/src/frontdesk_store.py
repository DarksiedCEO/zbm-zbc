"""
The front desk's one source of truth (Lane F, RR-F1b): an append-only, hash-chained JSON-lines log of every consent
event, send decision, text-back, transfer and recording record the front desk makes. Stdlib only.

Why its own log: the consent keeper (RR-F5) decides from the whole history of a (client business, number) pair, so
an opt-out must outlive a restart, a duplicate delivery, an out-of-order delivery and concurrent writers. The rules:

- A record is acknowledged only after its whole line (newline included) is written and fsynced. A crash part-way
  leaves a torn last line, which was never acknowledged: at start it is moved aside to ``torn-<n>.bin`` and the file
  is cut back to the last whole line (nothing acknowledged is lost).
- Every line carries ``prev`` (SHA-256 of the previous line's exact bytes, 64 zeros first) and ``sha`` (of its own
  body), in canonical JSON. An edited, reordered, deleted or non-canonical line closes the store at start.
- ``hwm`` (the high-water mark: the last acknowledged sequence number) is written after every append (write to a
  temporary file, fsync, rename, fsync the directory). A log shorter than its high-water mark (a truncated tail, a
  deleted log) closes the store. A log longer than the mark is fine (a crash between the two writes).
- Idempotent on ``(kind, id)``: the same record again is a duplicate (nothing written); a different record under the
  same id raises ``IdConflict`` (the caller decides; the front desk keeps a conflicting opt-out under a derived id).
- A closed store refuses every append and every read through ``records``; the front desk blocks every send then.
- Without a data directory the log is kept in memory: only with ``SVC_NON_PRODUCTION=1`` (config.py refuses a
  production start without ``SVC_DATA_DIR``), tests only.

One process owns the data directory (the service's flock, store.DataDirLock); inside it one ``threading.Lock``
serialises appends.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from typing import Optional

GENESIS = "0" * 64
LOG_NAME = "frontdesk_log.jsonl"
HWM_NAME = "hwm"
SUBDIR = "frontdesk"
# one line holds the largest consent record the front desk accepts (frontdesk.MAX_TEXT_CHARS astral characters at 12
# bytes each in ASCII JSON, about 120 KB, plus its other fields), so a STOP the route accepts is always filed
MAX_LINE_BYTES = 160 * 1024


class StoreClosed(RuntimeError):
    """The log cannot be trusted or written; nothing may be decided from it."""


class IdConflict(RuntimeError):
    """A different record already holds this (kind, id)."""


def canonical(obj: dict) -> bytes:
    """Canonical JSON: sorted keys, no spaces, ASCII only."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Appended:
    """The outcome of one append: the record as stored and whether it was already there."""

    record: dict
    duplicate: bool


class FrontDeskLog:
    """The append-only log. ``records()`` returns every record in order; ``append`` is idempotent on (kind, id)."""

    def __init__(self, data_dir: Optional[str]) -> None:
        self._lock = threading.Lock()
        self._records: list[dict] = []
        self._by_key: dict[tuple[str, str], dict] = {}
        self._prev = GENESIS
        self._problem: Optional[str] = None
        self.dir = os.path.join(data_dir, SUBDIR) if data_dir else None
        self.torn_set_aside: list[str] = []
        if self.dir is not None:
            try:
                self._open()
            except StoreClosed as exc:
                self._problem = str(exc)

    # ------------------------------------------------------------------ state
    @property
    def closed(self) -> bool:
        """True when the log cannot be trusted or written."""
        return self._problem is not None

    @property
    def problem(self) -> Optional[str]:
        """Why the log is closed (a fixed description, never record content), or None."""
        return self._problem

    def close(self, why: str) -> None:
        """Close the log for good (until the next start re-verifies it)."""
        with self._lock:
            self._problem = self._problem or why

    def records(self) -> list[dict]:
        """Every record, oldest first. Raises StoreClosed when the log is closed."""
        with self._lock:
            if self._problem is not None:
                raise StoreClosed(self._problem)
            return list(self._records)

    def get(self, kind: str, rid: str) -> Optional[dict]:
        """The record under (kind, id), or None. Raises StoreClosed when the log is closed."""
        with self._lock:
            if self._problem is not None:
                raise StoreClosed(self._problem)
            return self._by_key.get((kind, rid))

    def __len__(self) -> int:
        return len(self._records)

    # ------------------------------------------------------------------ writing
    def append(self, kind: str, rid: str, at: int, data: dict) -> Appended:
        """Append one record, durably, or return the identical record already held. Raises IdConflict for a
        different record under the same (kind, id) and StoreClosed when the log is closed or the write fails (the
        log then closes: what reached the disk is unknown until the next start re-reads it)."""
        if type(kind) is not str or type(rid) is not str or not kind or not rid or type(at) is not int:
            raise ValueError("kind, id and at are required")
        with self._lock:
            if self._problem is not None:
                raise StoreClosed(self._problem)
            held = self._by_key.get((kind, rid))
            if held is not None:
                if held["at"] == at and held["data"] == data:
                    return Appended(held, True)
                if held["data"] == data:
                    return Appended(held, True)     # the same content delivered again later: still a duplicate
                raise IdConflict(f"{kind}:{rid}")
            body = {"seq": len(self._records) + 1, "kind": kind, "id": rid, "at": at, "data": data,
                    "prev": self._prev}
            rec = dict(body, sha=_sha(canonical(body)))
            line = canonical(rec)
            if len(line) > MAX_LINE_BYTES:
                raise ValueError("record too large")
            if self.dir is not None:
                try:
                    self._write_line(line + b"\n")
                    self._write_hwm(rec["seq"])
                except OSError as exc:
                    self._problem = "front-desk log write failed; the log is closed until a restart re-reads it"
                    raise StoreClosed(self._problem) from exc
            # round-trip through JSON so the record held in memory is exactly what a restart reads back
            stored = json.loads(line)
            self._records.append(stored)
            self._by_key[(kind, rid)] = stored
            self._prev = _sha(line)
            return Appended(stored, False)

    def _path(self, name: str) -> str:
        assert self.dir is not None
        return os.path.join(self.dir, name)

    def _write_line(self, line: bytes) -> None:
        fd = os.open(self._path(LOG_NAME), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            view = memoryview(line)
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise OSError("short write")
                view = view[n:]
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write_hwm(self, seq: int) -> None:
        tmp = self._path(HWM_NAME + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, str(seq).encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self._path(HWM_NAME))
        self._fsync_dir()

    def _fsync_dir(self) -> None:
        dfd = os.open(self.dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    # ------------------------------------------------------------------ start
    def _open(self) -> None:
        assert self.dir is not None
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        if os.path.islink(self.dir):
            raise StoreClosed("front-desk directory is a symbolic link")
        log_path, hwm_path = self._path(LOG_NAME), self._path(HWM_NAME)
        hwm = self._read_hwm(hwm_path)
        if not os.path.exists(log_path):
            if hwm > 0:
                raise StoreClosed("front-desk log is missing but acknowledged records existed")
            self._write_line(b"")       # create it, so a later deletion is caught by the high-water mark
            self._write_hwm(0)
            return
        raw = self._read_all(log_path)
        whole, tail = self._split_torn(raw)
        if tail:
            self._set_aside(tail, whole, log_path)
        self._verify(whole.split(b"\n")[:-1] if whole else [])
        if len(self._records) < hwm:
            raise StoreClosed("front-desk log is shorter than its high-water mark (truncated or replaced)")
        if len(self._records) > hwm:
            self._write_hwm(len(self._records))

    @staticmethod
    def _read_hwm(path: str) -> int:
        if not os.path.exists(path):
            return 0
        with open(path, "rb") as f:
            text = f.read(32)
        if not text.isdigit():
            raise StoreClosed("front-desk high-water mark is unreadable")
        return int(text)

    @staticmethod
    def _read_all(path: str) -> bytes:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            chunks = []
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    break
                chunks.append(b)
            return b"".join(chunks)
        finally:
            os.close(fd)

    @staticmethod
    def _split_torn(raw: bytes) -> tuple[bytes, bytes]:
        """(the whole lines, the torn tail after the last newline)."""
        cut = raw.rfind(b"\n") + 1
        return raw[:cut], raw[cut:]

    def _set_aside(self, tail: bytes, whole: bytes, log_path: str) -> None:
        name = f"torn-{len(whole)}-{_sha(tail)[:16]}.bin"
        fd = os.open(self._path(name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, tail)
            os.fsync(fd)
        finally:
            os.close(fd)
        fd = os.open(log_path, os.O_WRONLY | os.O_NOFOLLOW)
        try:
            os.ftruncate(fd, len(whole))
            os.fsync(fd)
        finally:
            os.close(fd)
        self.torn_set_aside.append(name)

    def _verify(self, lines: list[bytes]) -> None:
        prev = GENESIS
        for i, line in enumerate(lines):
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise StoreClosed(f"front-desk log line {i + 1} is not JSON") from exc
            if not isinstance(rec, dict) or rec.get("prev") != prev or rec.get("seq") != i + 1:
                raise StoreClosed(f"front-desk log chain broken at line {i + 1}")
            body = {k: v for k, v in rec.items() if k != "sha"}
            if rec.get("sha") != _sha(canonical(body)) or canonical(rec) != line:
                raise StoreClosed(f"front-desk log line {i + 1} does not match its own hash")
            key = (rec.get("kind"), rec.get("id"))
            if not all(type(k) is str for k in key) or key in self._by_key:
                raise StoreClosed(f"front-desk log line {i + 1} repeats a record id")
            self._records.append(rec)
            self._by_key[key] = rec
            prev = _sha(line)
        self._prev = prev
