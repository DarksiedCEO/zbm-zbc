"""The annex files of judged crawls: private files under the data directory, named by hash in the log and on the ledger.

They hold addresses and short quotes of the client's own site, checked for personal data before they are written. A file
is given out only if its text still has the recorded hash. Files go after ``KEEP_DAYS``; a client's oldest go earlier
when its files are together larger than ``CLIENT_MAX``; and files without a record (the process ended between writing and
recording) go at the next start."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import zlib
from collections.abc import Iterable
from pathlib import Path

KEEP_DAYS = 90
CLIENT_MAX = 200 * 1024 ** 2                # as stored; the newest crawl stays whatever its size
FOLDER = "crawl-annex"


def write(folder: Path, files: Iterable[tuple[bytes, int]]) -> list[dict]:
    """[{file, rows, bytes, sha256}]: size and hash of the text, which is stored compressed. Whoever asked removes the
    folder if this fails or ends midway (``drop``)."""
    out = []
    folder.mkdir(mode=0o700, parents=True)
    for n, (data, rows) in enumerate(files, 1):
        fd = os.open(folder / f"{n:03}.csv.gz", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(zlib.compress(data, 6, wbits=31))
            f.flush()
            os.fsync(f.fileno())
        out.append({"file": n, "rows": rows, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return out


class AnnexStore:
    def __init__(self, data_dir: str | None):
        self._own = tempfile.mkdtemp(prefix="seo-annex-") if data_dir is None else None      # non-production only
        self.root = Path(data_dir or self._own) / FOLDER

    def read(self, uid: str, told: dict) -> bytes | None:
        """None when the file is gone; ValueError when it is not the recorded one."""
        try:
            packed = (self.root / uid / f"{told['file']:03}.csv.gz").read_bytes()
        except OSError:
            return None
        try:
            data = zlib.decompressobj(wbits=31).decompress(packed, told["bytes"] + 1)    # never more than recorded
        except zlib.error:
            data = b""
        if hashlib.sha256(data).hexdigest() != told["sha256"]:
            raise ValueError("the annex file changed")
        return data

    def size(self, uid: str) -> int:
        try:
            return sum(f.stat().st_size for f in (self.root / uid).iterdir())
        except OSError:
            return 0                                        # no folder: nothing is stored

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
