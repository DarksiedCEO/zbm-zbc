"""The private link to one report, as the log tells it. There is no second list of links: a link is live if and only
if the job's records say so, at this moment. What ends a link ends it here at once, also when nothing can be written
any more: Andre's stop, a move away from the delivery, a new address, a new try, an expiry.

The log holds the SHA-256 of a token. The token itself is in the job's file of the message it is sent with.
"Opened" means that the page was handed out. A mail program that looks at links by itself counts too, so it is no
proof that the client read the report."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

import link_tag
from book import Book, Job
from clock import ClockUnsure
from journal import Journal
from ports import Files, No, Silent


class CannotSay(Exception):
    """Not now: the log is not checked yet, the time is not sure, or the disk does not answer. Never "it has ended"."""


@dataclass(frozen=True)
class Ended:
    """The link was live once and will not come back."""


def token_sha(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class ReportLinks:
    def __init__(self, book: Book, journal: Journal, files: Files, key: bytes):
        if len(key) < 32:
            raise ValueError("the link key must be at least 32 bytes")
        self._book, self._journal, self._files, self._key = book, journal, files, key
        self.opened: set[str] = set()  # jobs whose first opening is not in the log yet: the worker writes it

    def mint(self) -> str:
        return link_tag.mint(self._key)

    def made_here(self, token: str) -> bool:
        return link_tag.valid(token, self._key)

    def seal(self, text: str) -> str:
        """For the log: tells whether two private texts are the same, and nothing else."""
        return hmac.new(self._key, b"seal\x1f" + text.encode(), hashlib.sha256).hexdigest()

    def job_of(self, token: str) -> tuple[Job, bool] | None:
        """The job of a token this service made and published, and whether this link is live by the records."""
        if not self.made_here(token):
            return None
        found = self._book.tokens.get(token_sha(token))
        if found is None:
            return None
        job = self._book.jobs[found]
        return job, job.link is not None and job.link.token_sha256 == token_sha(token) and job.link_lives

    def open(self, token: str, *, count: bool = True) -> tuple[bytes, str] | Ended | None:
        """(report, its sha256) for a live link; ``Ended``; None for a token nobody knows."""
        with self._journal.lock:
            if self._journal.broken or not self._journal.checked:
                raise CannotSay("the log is not checked")
            found = self.job_of(token)
            if found is None:
                return None
            job, live = found
            if not live:
                return Ended()
            try:
                if self._journal.time.now() >= job.link.expires_at:
                    raise CannotSay("the end of the link is being recorded")
            except ClockUnsure:
                raise CannotSay("the time is not sure") from None
            sha256 = job.link.report_sha256
        try:
            page = self._files.get(job.id, "report", sha256)
        except (No, Silent):
            raise CannotSay("the report cannot be read") from None
        with self._journal.lock:
            if not self.job_of(token)[1]:  # it ended while the file was read
                return Ended()
            if count and not job.link.opened:
                self.opened.add(job.id)
        return page, sha256
