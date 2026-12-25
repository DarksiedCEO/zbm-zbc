"""What a store read has fetched so far, kept so that the next step goes on where the last one stopped (red team
round 2, L21: a store with about 1,000 orders could never be read, because every try began at the first page).

An ``OpenRead`` is an append-only list of records: the first opens it (whose store, under which registration, from
when), each later one is a page of one part of the store, or a note. Its state is what those records say and nothing
else, so a read taken up again after a restart is the read that was cut.

- **Bound to the store and the read.** ``binding`` is a hash of the registration (shop, credential reference, approval,
  switches) and of what is asked. A read under another binding is never taken up: it is deleted.
- **No more than the scan needs.** Only the fields the queries name. A customer id (matching switch on) is replaced by a
  digest under a random key of this read before it is kept: the scan only asks whether two are the same.
- **Deleted** when the snapshot stands, when the registration goes or changes, and when it is too old (service.py).
- **Kept in process memory.** With ``FileShelf`` also on disk, so that a restart in the middle of a long read loses
  nothing: each record is sealed (AES-256-GCM) for this client, this file and its place in it. A file that was cut in
  the middle of a record, or changed, counts up to its last good record. A disk that fails costs only that second life:
  the read itself goes on in memory.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import struct
import threading
import zlib
from collections.abc import Callable, Iterable
from datetime import datetime

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import read_secret_file

ORDERS, CHANGES = "orders", "changes"
MAX_RECORD_BYTES = 8 * 1024 * 1024               # one page as kept; an answer is at most 2 MiB
_MAGIC = b"rr-read/1\n"
_KEY = re.compile(r"[0-9a-f]{64}")


class Part:
    """One list of the store (its orders, its products, ...): how far it was read."""

    def __init__(self) -> None:
        self.cursor: str | None = None           # after the last page kept
        self.done = False
        self.cut: str | None = None              # why it ended before the store's end, once done
        self.size: int | None = None             # the page size last accepted
        self.pages = self.nodes = 0
        self.last: str | None = None             # the created time of the last order kept
        self.at: datetime | None = None          # when its last page came in

    def take(self, r: dict) -> None:
        self.cursor, self.done, self.cut, self.size = r["cursor"], r["done"], r["cut"], r["size"]
        self.pages += 1
        self.nodes += len(r["nodes"])
        self.at = datetime.fromisoformat(r["at"])
        if r["nodes"] and "createdAt" in r["nodes"][-1]:
            self.last = r["nodes"][-1]["createdAt"]


class OpenRead:
    def __init__(self, records: list[bytes], keep: Callable[[bytes], None] = lambda _: None):
        """``records``: at least the opening one. ``keep`` is told of every record added from now on."""
        self._records, self._keep = records, keep
        self.head: dict = self._load(records[0])
        self.opened_at = datetime.fromisoformat(self.head["opened_at"])
        self.parts: dict[str, Part] = {}
        self.ids: set[str] = set()               # the orders of the main list
        self.notes: dict = {}
        self.steps = 0
        self.spent = {"cost_points": 0.0, "requests": 0, "pages": 0, "throttle_waits": 0}
        self.fresh = 0                           # pages kept since the last step began
        self.moved_at = self.opened_at           # when the last page came in: what a read's age is counted from
        for raw in records[1:]:
            self._take(self._load(raw))

    @classmethod
    def opening(cls, *, client_id: str, binding: str, read_id: str, opened_at: datetime, facts: dict) -> bytes:
        return cls._dump({"client_id": client_id, "binding": binding, "read_id": read_id, "facts": facts,
                          "opened_at": opened_at.isoformat(), "people": secrets.token_hex(32)})

    @staticmethod
    def _dump(record: dict) -> bytes:
        return zlib.compress(json.dumps(record, separators=(",", ":"), ensure_ascii=True).encode("ascii"), 6)

    @staticmethod
    def _load(raw: bytes) -> dict:
        return json.loads(zlib.decompress(raw))

    def _take(self, r: dict) -> None:
        self.spent = r.get("spent", self.spent)
        self.notes.update(r.get("notes", {}))
        if "step" in r:
            self.steps, self.fresh = self.steps + 1, 0
        if "forget" in r:
            self.parts.pop(r["forget"], None)
        if "part" in r:
            self.fresh += 1
            self.part(r["part"]).take(r)
            self.moved_at = max(self.moved_at, datetime.fromisoformat(r["at"]))
            if r["part"] == ORDERS:
                self.ids.update(n["legacyResourceId"] for n in r["nodes"])

    def _add(self, record: dict) -> None:
        raw = self._dump(record)
        self._records.append(raw)
        self._take(record)
        self._keep(raw)

    def part(self, name: str) -> Part:
        return self.parts.setdefault(name, Part())

    def begin_step(self) -> None:
        self._add({"step": 1})

    def forget(self, part: str) -> None:
        """Read ``part`` again from its beginning."""
        self._add({"forget": part})

    def page(self, part: str, nodes: list[dict], *, cursor: str | None, done: bool, cut: str | None, size: int,
             at: datetime, spent: dict, form: list[str] | None = None, refused: list[str] | None = None) -> None:
        """``refused``: the ids of the records of this page that could not be read ("" when not even the id could)."""
        self._add({"part": part, "nodes": nodes, "cursor": cursor, "done": done, "cut": cut, "size": size,
                   "at": at.isoformat(), "spent": spent, "form": form} | ({"refused": refused} if refused else {}))

    def refused(self, part: str) -> list[str]:
        """The records of ``part`` that could not be read: each id once, "" for each without one."""
        ids = [i for p in self.pages(part) for i in p.get("refused", ())]
        return [*dict.fromkeys(i for i in ids if i), *(i for i in ids if not i)]

    def note(self, spent: dict | None = None, **notes: object) -> None:
        self._add({"notes": notes} | ({"spent": spent} if spent else {}))

    def pages(self, part: str) -> list[dict]:
        """Every page of ``part`` that counts, in the order they came in."""
        out: list[dict] = []
        for raw in self._records[1:]:
            r = self._load(raw)
            if r.get("forget") == part:
                out = []
            elif r.get("part") == part:
                out.append(r)
        return out

    def nobody(self, customer_id: str) -> str:
        """The digest that stands for a customer in this read, in the shape of an id."""
        digest = hmac.digest(bytes.fromhex(self.head["people"]), customer_id.encode(), "sha256")
        return f"gid://shopify/Customer/{int.from_bytes(digest) % 10 ** 19}"


def _name(client_id: str) -> str:
    return hashlib.sha256(client_id.encode()).hexdigest()[:40] + ".read"


class MemoryShelf:
    """The open reads of this process, one for a client at most."""

    def __init__(self) -> None:
        self._reads: dict[str, OpenRead] = {}
        self._lock = threading.Lock()

    def get(self, client_id: str) -> OpenRead | None:
        with self._lock:
            return self._reads.get(client_id)

    def start(self, client_id: str, opening: bytes) -> OpenRead:
        read = OpenRead([opening], self._keeper(client_id, opening))
        with self._lock:
            self._reads[client_id] = read
        return read

    def drop(self, client_id: str) -> None:
        with self._lock:
            self._reads.pop(client_id, None)

    def tidy(self, clients: Iterable[str], than: datetime) -> None:
        """Drops every read of a client that is not among ``clients``,
        and every read that brought no page since ``than``."""
        clients = set(clients)
        with self._lock:
            old = [c for c, r in self._reads.items() if c not in clients or r.moved_at < than]
        for client_id in old:
            self.drop(client_id)

    def _keeper(self, client_id: str, opening: bytes) -> Callable[[bytes], None]:
        return lambda _: None


class FileShelf(MemoryShelf):
    """``MemoryShelf`` with a sealed copy of each open read in ``folder``. One process uses a folder."""

    def __init__(self, folder: str, key: bytes) -> None:
        super().__init__()
        if len(key) != 32:
            raise ValueError("the key for kept reads must be 32 bytes")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("the folder for kept reads must be a real folder that only this user can open")
        self._folder, self._box = folder, AESGCM(key)
        self._looked: set[str] = set()
        self._broken: set[str] = set()

    def _path(self, client_id: str) -> str:
        return os.path.join(self._folder, _name(client_id))

    @staticmethod
    def _place(client_id: str, salt: bytes, n: int) -> bytes:
        return salt + struct.pack(">Q", n) + client_id.encode()

    def get(self, client_id: str) -> OpenRead | None:
        read = super().get(client_id)
        if read is not None or client_id in self._looked:
            return read
        self._looked.add(client_id)
        try:
            salt, records, end = self._open(client_id)
            if not records:
                raise ValueError("nothing usable in it")
            read = OpenRead(records, self._writer(client_id, salt, len(records)))
            if read.head["client_id"] != client_id:
                raise ValueError("another client's")
            os.truncate(self._path(client_id), end)              # whatever follows the last good record
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, zlib.error):
            self.drop(client_id)
            return None
        with self._lock:
            self._reads[client_id] = read
        return read

    def _open(self, client_id: str) -> tuple[bytes, list[bytes], int]:
        """(salt, the good records from the beginning, where the last of them ends)."""
        fd = os.open(self._path(client_id), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            top = f.read(len(_MAGIC) + 16)
            if len(top) != len(_MAGIC) + 16 or not top.startswith(_MAGIC):
                return b"", [], 0
            salt, records, end = top[len(_MAGIC):], [], len(top)
            while len(size := f.read(4)) == 4:
                n = struct.unpack(">I", size)[0]
                sealed = f.read(n) if 28 <= n <= MAX_RECORD_BYTES else b""
                if len(sealed) != n:
                    break
                try:
                    records.append(self._box.decrypt(sealed[:12], sealed[12:],
                                                     self._place(client_id, salt, len(records))))
                except InvalidTag:
                    break
                end += 4 + n
            return salt, records, end

    def _writer(self, client_id: str, salt: bytes, n: int) -> Callable[[bytes], None]:
        count = n

        def keep(raw: bytes) -> None:
            nonlocal count
            if client_id in self._broken:
                return
            nonce = secrets.token_bytes(12)
            sealed = nonce + self._box.encrypt(nonce, raw, self._place(client_id, salt, count))
            count += 1
            try:
                fd = os.open(self._path(client_id), os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
                with os.fdopen(fd, "wb") as f:
                    f.write(struct.pack(">I", len(sealed)) + sealed)
            except OSError:
                self._broken.add(client_id)                      # a gap would end the file there: no second life
                self._unlink(client_id)
        return keep

    def _keeper(self, client_id: str, opening: bytes) -> Callable[[bytes], None]:
        salt = secrets.token_bytes(16)
        self._broken.discard(client_id)
        self._looked.add(client_id)
        self._unlink(client_id)
        try:
            fd = os.open(self._path(client_id), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(_MAGIC + salt)
        except OSError:
            self._broken.add(client_id)
        keep = self._writer(client_id, salt, 0)
        keep(opening)
        return keep

    def _unlink(self, client_id: str) -> None:
        try:
            os.unlink(self._path(client_id))
        except OSError:
            pass

    def drop(self, client_id: str) -> None:
        super().drop(client_id)
        self._looked.add(client_id)
        self._unlink(client_id)

    def tidy(self, clients: Iterable[str], than: datetime) -> None:
        """Also the files of reads nobody asked for since the start of this process: by their last change."""
        clients = set(clients)
        super().tidy(clients, than)
        try:
            names = [n for n in os.listdir(self._folder) if n.endswith(".read")]
        except OSError:
            return
        with self._lock:
            open_now = {_name(c) for c in self._reads}
        known = {_name(c) for c in clients}
        for name in set(names) - open_now:
            path = os.path.join(self._folder, name)
            try:
                if name not in known or os.lstat(path).st_mtime < than.timestamp():
                    os.unlink(path)
            except OSError:
                pass


FOLDER_ENV, KEY_ENV = "RR_STORE_PROGRESS_DIR", "RR_STORE_PROGRESS_KEY_FILE"


def shelf_from_env(env) -> MemoryShelf:
    """Memory, unless both the folder and the key file (64 lower-case hex characters, the ``*_FILE`` rules) are set.
    One without the other, or a key of another form, stops the start: somebody meant to keep reads on disk."""
    folder, key_file = ((env.get(n) or "").strip() for n in (FOLDER_ENV, KEY_ENV))
    if not folder and not key_file:
        return MemoryShelf()
    if not folder or not key_file:
        raise ValueError(f"{FOLDER_ENV} and {KEY_ENV} go together")
    key = read_secret_file(key_file).reveal()
    if not _KEY.fullmatch(key):
        raise ValueError(f"{KEY_ENV} must hold 64 lower-case hex characters")
    return FileShelf(folder, bytes.fromhex(key))
