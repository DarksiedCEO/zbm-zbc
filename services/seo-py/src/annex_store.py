"""The annex files of judged crawls: private files under the data directory, named by hash in the log and on the ledger.

They hold addresses and short quotes of the client's own site, checked for personal data before they are written. A file
is given out only if it still has the recorded hash. Files go after ``KEEP_DAYS``, and files without a record (the
process ended between writing and recording) go at the next start."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

KEEP_DAYS = 90
FOLDER = "crawl-annex"


class AnnexStore:
    def __init__(self, data_dir: str | None):
        self._own = tempfile.mkdtemp(prefix="seo-annex-") if data_dir is None else None      # non-production only
        self.root = Path(data_dir or self._own) / FOLDER

    def write(self, uid: str, files: Iterable[tuple[bytes, int]]) -> list[dict]:
        """All or nothing: [{file, rows, bytes, sha256}]."""
        folder, out = self.root / uid, []
        try:
            folder.mkdir(mode=0o700, parents=True)
            for n, (data, rows) in enumerate(files, 1):
                fd = os.open(folder / f"{n:03}.csv", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                out.append({"file": n, "rows": rows, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        except BaseException:
            self.drop(uid)
            raise
        return out

    def read(self, uid: str, told: dict) -> bytes | None:
        """None when the file is gone; ValueError when it is not the recorded one."""
        try:
            data = (self.root / uid / f"{told['file']:03}.csv").read_bytes()
        except OSError:
            return None
        if hashlib.sha256(data).hexdigest() != told["sha256"]:
            raise ValueError("the annex file changed")
        return data

    def drop(self, uid: str) -> None:
        shutil.rmtree(self.root / uid, ignore_errors=True)

    def keep_only(self, uids: set[str]) -> None:
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if folder.name not in uids:
                    self.drop(folder.name)

    def close(self) -> None:
        if self._own:
            shutil.rmtree(self._own, ignore_errors=True)
