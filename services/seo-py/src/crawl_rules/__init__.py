"""Audit rules over the records of one finished crawl. Pure: no network, clock, file or ledger.

    result = judge(pages, links, summary, Client(names=("...",), phones=("...",), places=(...)))

``pages``, ``links`` and ``summary`` are what ``arachne.reader.Reader`` gives for one crawl, unchanged. Bad records raise
``RecordError``. The same records always give the same result. A finding states what was seen, never what it will do for
ranking or sales, and there is no score.
"""

from __future__ import annotations

from crawl_rules.types import (
    RULES, Client, Finding, Looked, NotJudged, Place, Record, RecordError, Records, Result, State,
)

__all__ = ["RULES", "Client", "Finding", "Looked", "NotJudged", "Place", "RecordError", "Result", "State", "judge"]


def judge(pages: Records, links: Records, summary: Record, client: Client) -> Result:
    """Judge one crawl by every rule in ``RULES``."""
    raise NotImplementedError("the interface comes first; the rules follow")
