"""Typed errors; ``reason`` is a code, never anything from a request."""

from __future__ import annotations


class AuditError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Refused(AuditError):
    """The request or act is not possible (now): nothing was recorded."""


class FounderRefused(AuditError):
    """Andre's approval token is missing, wrong or not configured."""


class LookAgain(Exception):
    """Something changed during this look, or before this record: begin again."""


class Unavailable(AuditError):
    """The log or the ledger could not take a record. What was asked may still take effect: ask again."""


class BrokenLog(AuditError):
    """The log cannot be trusted: this service does not start, or stops moving jobs."""
