"""Typed errors; ``reason`` is a code, never anything from a request."""

from __future__ import annotations

from plain_words import refusal


class AuditError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

    @property
    def sentence(self) -> str:
        """For Andre: he reads no codes."""
        return refusal(self.reason)


class Refused(AuditError):
    """The request or act is not possible (now): nothing was recorded."""


class FounderRefused(AuditError):
    """Andre's approval token is missing, wrong or not configured."""

    @property
    def sentence(self) -> str:
        if self.reason == "ANDRE_NOT_CONFIGURED":
            return "Your sign-in is not set up on the audit desk yet. Nothing was done."
        return "Only you can do this, and it did not come with your sign-in. Nothing was done."


class LookAgain(Exception):
    """Something changed during this look, or before this record: begin again."""


class Unavailable(AuditError):
    """The log or the ledger could not take a record. What was asked may still take effect: ask again."""


class BrokenLog(AuditError):
    """The log cannot be trusted: this service does not start, or stops moving jobs."""
