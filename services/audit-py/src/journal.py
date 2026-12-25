"""The job's truth: one log line per change, on the evidence ledger before it is in the log (design sections 2 and 3).

``commit(kind, data, move)``: the exact line is fsynced aside (``pending.line``); the move's own ledger event
(``aj.<job>.<n>``) and the line's anchor are recorded; the line is appended; only then does the state change, by the
same ``apply`` that rebuilds it at start. Every step can be repeated with the same bytes, so a line that was once set
aside is always completed: a crash at any point loses nothing and repeats nothing.

The ledger answers other content under an id it holds with a conflict. So two different "move 7" of a job, or two
different line 40 of this log, can never both exist: a second writer, or a disk from a backup, is stopped by the
ledger itself.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
from typing import Callable

from clock import Timekeeper
from errors import BrokenLog, LookAgain, Unavailable
from ledger import Ledger, LedgerRefused, LedgerSilent, sha
from store import RecordLog, StoreWriteError

ANCHOR = "log_anchor"
MOVE = "audit_job_moved"


def _line_sha(line: bytes) -> str:
    return hashlib.sha256(line).hexdigest()


FORMAT = 2


class Journal:
    def __init__(self, log: RecordLog, ledger: Ledger, apply: Callable[[dict], None], time: Timekeeper):
        self.log, self.ledger, self._apply, self.time = log, ledger, apply, time
        self.lock = threading.RLock()
        self.broken: str | None = None
        self.checked = False  # against the ledger, since this start
        self.landed: float | None = None  # ``counted()``: when a record landed, or could have (``hear``)
        self.wrote: float | None = None  # ``counted()`` of the last record that is in the log
        with self.lock:
            for i, rec in enumerate(log.records):
                if i == 0 and (rec["kind"], rec["data"].get("v")) != ("format", FORMAT):
                    raise BrokenLog("LOG_FORMAT_UNKNOWN")
                apply(rec)

    # ---- writing: the one gate for every record, and so for every effect
    def commit(self, kind: str, data: dict, still: Callable[[], bool] | None = None) -> None:
        """``still`` is asked under the lock, after a line that was set aside is completed: False means that something
        came in between, and nothing is written (``LookAgain``)."""
        with self.lock:
            if not self.checked:
                raise Unavailable("NOT_CHECKED_YET")
            self.settle()
            if still is not None and not still():
                raise LookAgain()
            self._write(kind, data)

    def _write(self, kind: str, data: dict) -> None:
        _, line = self.log.prepare(kind, self.time.stamp(), data)
        try:
            self.log.write_pending(line)
        except StoreWriteError:
            raise Unavailable("LOG_NOT_WRITABLE") from None
        self._complete(line)

    def hear(self) -> bool:
        """A fresh time from the ledger without a record there, and a look whether this disk still takes a line. False:
        the ledger does not say the time. A record that could not land before is completed first, or this raises."""
        with self.lock:
            if not self.checked:
                raise Unavailable("NOT_CHECKED_YET")
            self.settle()
            try:  # a crash between the two leaves a beat set aside, and the next start completes it: no harm
                self.log.write_pending(self.log.prepare("beat", self.time.stamp(), {})[1])
                self.log.clear_pending()
            except StoreWriteError:
                raise Unavailable("LOG_NOT_WRITABLE") from None
            asked = self.time.counted()
            try:
                said = self.ledger.time()
            except LedgerSilent:
                raise Unavailable("LEDGER_SILENT") from None
            if said is None:
                return False
            self.time.heard(said, asked)
            self.landed = self.time.counted()
            return True

    def settle(self) -> bool:
        """Completes a line that was set aside and not finished. True when there was one."""
        with self.lock:
            if self.broken:
                raise BrokenLog(self.broken)
            line = self.log.read_pending()
            if line is None:
                return False
            if self.log.raw_lines()[-1:] == [line]:  # finished but for the removal of the copy
                self._forget_pending()
                return False
            self._complete(line)
            return True

    def _complete(self, line: bytes) -> None:
        try:  # it must be exactly the line this log would write next
            rec = json.loads(line)
            fits = self.log.prepare(rec["kind"], rec["at"], rec["data"])[1] == line
        except (ValueError, KeyError, TypeError):
            fits = False
        if not fits:
            self._break("PENDING_LINE_DOES_NOT_FIT")
        data = rec["data"]
        try:
            if rec["kind"] == "moved":
                self._record(
                    f"aj.{data['job']}.{data['n']}",
                    MOVE,
                    data["job"],
                    sha(data),
                    f"audit job {data['job']} move {data['n']}: {data['from']} to {data['to']}",
                )
            eid, subject, digest = self._anchor(rec["seq"], line)
            self._record(eid, ANCHOR, subject, digest, f"{rec['kind']} #{rec['seq']}")
        except LedgerSilent:
            raise Unavailable("LEDGER_SILENT") from None
        except LedgerRefused:
            self._break("LEDGER_HOLDS_ANOTHER_RECORD")
        try:
            self.log.append_prepared(rec, line)
        except StoreWriteError:
            raise Unavailable("LOG_NOT_WRITABLE") from None
        self.landed = self.wrote = self.time.counted()
        self._apply(json.loads(line))
        self._forget_pending()

    def _record(self, *event: str) -> None:
        asked = self.time.counted()
        written = self.ledger.record(*event)
        if written is not None:
            self.time.heard(written, asked)

    def _forget_pending(self) -> None:
        try:
            self.log.clear_pending()
        except StoreWriteError:
            raise Unavailable("LOG_NOT_WRITABLE") from None

    def _break(self, why: str) -> None:
        self.broken = why
        raise BrokenLog(why)

    def _anchor(self, seq: int, line: bytes) -> tuple[str, str, str]:
        epoch = self.log.epoch or _line_sha(line)[:16]
        return f"aj-log.{epoch}.{seq}", f"log:{epoch}", sha({"seq": seq, "line_sha256": _line_sha(line)})

    # ---- at start, and again until the ledger answers
    def check(self) -> None:
        """The log against the ledger, both ways. Raises BrokenLog when the ledger knows more, or other lines, than
        this disk. Until this was done once, nothing is written and nothing is served."""
        with self.lock:
            self.settle()
            try:
                mine = {e["event_id"]: e for e in self.ledger.entries() if e["event_type"] == ANCHOR}
            except LedgerSilent:
                raise Unavailable("LEDGER_SILENT") from None
            want = {}
            for seq, line in enumerate(self.log.raw_lines(), 1):
                eid, subject, digest = self._anchor(seq, line)
                want[eid] = (subject, digest)
            got = {k: (e["subject_id"], e["payload_sha256"]) for k, e in mine.items()}
            if set(got) - set(want):
                self._break("THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK")
            if got != want:
                self._break("THE_LEDGER_DOES_NOT_KNOW_THIS_LOG")
            if not want:
                self._write("format", {"v": FORMAT, "log": secrets.token_hex(16)})
            self._write("beat", {})  # a fresh time from the ledger, and proof that a record can land
            self.checked = True
