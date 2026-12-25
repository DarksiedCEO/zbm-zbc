"""The private link to one report: published once, ends by itself, can be taken back, and says when it was opened.

A link is one small file named by the SHA-256 of its token. The token itself is never written here; the job keeps it
as a file of kind ``link_token`` until the notice is sent. An ended link never opens again: not by a clock that runs
backwards, not by publishing the same token again. One live link per job.

"Opened" means the page was handed out. A mail program that looks at links by itself counts too, so it is not proof
that the client read the report."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import link_tag
from kept_files import JOB, SHA256, CannotSay, KeptFiles, Refusal, private_dir, read_private, write_private

MAX_LIFE = timedelta(days=90)
_NAME = re.compile(r"[0-9a-f]{64}\.json\Z")
_MAX_RECORD = 4096


@dataclass(frozen=True)
class Link:
    job: str
    report_sha256: str
    published_at: str
    expires_at: str
    ended: str | None = None                    # "expired" | "revoked"
    ended_at: str | None = None
    opened: int = 0
    first_opened_at: str | None = None
    last_opened_at: str | None = None


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _when(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("no offset")
    return t


class ReportLinks:
    def __init__(self, files: KeptFiles, tag_key: bytes,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        if len(tag_key) < 32:
            raise ValueError("the link key must be at least 32 bytes")
        self._files, self._key, self._clock = files, tag_key, now
        self._mutex = threading.RLock()
        self._links: dict[str, Link] = {}
        self._latest = datetime.min.replace(tzinfo=timezone.utc)
        try:
            self._dir = private_dir(files.root / "links")
            for path in list(self._dir.iterdir()):
                if not _NAME.match(path.name):
                    path.unlink()                   # a half-written record: it never took effect
                    continue
                self._links[path.stem] = self._load(path)
        except OSError as exc:
            raise CannotSay(f"the links cannot be read ({type(exc).__name__})") from None

    def _load(self, path: Path) -> Link:
        try:
            link = Link(**json.loads(read_private(path, _MAX_RECORD) or b""))
            times = [_when(t) for t in (link.published_at, link.expires_at, link.ended_at, link.first_opened_at,
                                        link.last_opened_at) if t is not None]
            if not JOB.match(link.job) or not SHA256.match(link.report_sha256) or link.opened < 0 \
                    or link.ended not in (None, "expired", "revoked"):
                raise ValueError("not a link record")
        except (ValueError, TypeError, AttributeError):
            raise CannotSay("a link record is damaged") from None
        self._latest = max(self._latest, *(t for i, t in enumerate(times) if i != 1))      # all but expires_at
        return link

    def _now(self) -> datetime:
        self._latest = max(self._latest, self._clock())
        return self._latest

    def _save(self, name: str, link: Link) -> Link:
        try:
            write_private(self._dir / f"{name}.json", json.dumps(asdict(link), sort_keys=True).encode())
        except OSError as exc:
            raise CannotSay(f"a link could not be recorded ({type(exc).__name__})") from None
        self._links[name] = link
        return link

    def _name(self, token: str) -> str | None:
        return hashlib.sha256(token.encode("ascii")).hexdigest() if link_tag.valid(token, self._key) else None

    def _live(self, name: str) -> Link | None:
        """The link as of now: one whose time is over is recorded as ended first."""
        link = self._links.get(name)
        if link and not link.ended and self._now() >= _when(link.expires_at):
            link = self._save(name, replace(link, ended="expired", ended_at=_iso(self._now())))
        return link

    def mint(self) -> str:
        """A new token. Keep it (kind ``link_token``) before publishing it."""
        return link_tag.mint(self._key)

    def publish(self, token: str, job: str, report_sha256: str, expires_at: datetime) -> Link:
        """Make the link live. The same call again is the same link."""
        name = self._name(token)
        if name is None:
            raise Refusal("not a token of this service")
        if expires_at.tzinfo is None:
            raise Refusal("the end of the link has no time zone")
        with self._mutex:
            now, have = self._now(), self._live(name)
            if have:
                if (have.job, have.report_sha256, have.expires_at) != (job, report_sha256, _iso(expires_at)):
                    raise Refusal("this token already names another report, job or end")
                if have.ended:
                    raise Refusal("this link has ended")
                return have
            if not now < expires_at <= now + MAX_LIFE:
                raise Refusal(f"a link lives at most {MAX_LIFE.days} days and ends in the future")
            if any(k.job == job and not k.ended for k in map(self._live, list(self._links)) if k):
                raise Refusal("this job already has a live link; revoke it first")
            if self._files.get(job, "report", report_sha256) is None:
                raise Refusal("this report is not kept")
            return self._save(name, Link(job, report_sha256, _iso(now), _iso(expires_at)))

    def revoke(self, job: str) -> bool:
        """End the job's live link; True when there was one."""
        with self._mutex:
            done = False
            for name in [n for n, k in self._links.items() if k.job == job]:
                link = self._live(name)
                if link and not link.ended:
                    self._save(name, replace(link, ended="revoked", ended_at=_iso(self._now())))
                    done = True
            return done

    def status(self, job: str) -> list[Link]:
        """Every link of the job, the oldest first."""
        with self._mutex:
            links = [self._live(n) for n in list(self._links) if self._links[n].job == job]
            return sorted((k for k in links if k), key=lambda k: (k.published_at, k.expires_at))

    def forget(self, job: str) -> int:
        """Remove the job's ended links (with ``KeptFiles.delete_job``, at the end of the keeping time)."""
        with self._mutex:
            names = [n for n in list(self._links) if self._links[n].job == job]
            if any(not k.ended for k in map(self._live, names) if k):
                raise Refusal("a live link is revoked before it is forgotten")
            for name in names:
                try:
                    os.unlink(self._dir / f"{name}.json")
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    raise CannotSay(f"a link could not be removed ({type(exc).__name__})") from None
                del self._links[name]
            return len(names)

    def open(self, token: str, *, count: bool = True) -> tuple[bytes, Link] | Link | None:
        """(report, link) for a live link; the ``Link`` alone for one that has ended; None for an unknown token.
        The first opening is on disk before the page is handed out; a later one that cannot be written is not worth
        a closed door."""
        name = self._name(token)
        if name is None:
            return None
        with self._mutex:
            link = self._live(name)
            if link is None or link.ended:
                return link
            page = self._files.get(link.job, "report", link.report_sha256)
            if page is None:
                raise CannotSay("the report of a live link is not kept")
            if count:
                now = _iso(self._now())
                try:
                    link = self._save(name, replace(link, opened=link.opened + 1, last_opened_at=now,
                                                    first_opened_at=link.first_opened_at or now))
                except CannotSay:
                    if not link.opened:
                        raise
            return page, link
