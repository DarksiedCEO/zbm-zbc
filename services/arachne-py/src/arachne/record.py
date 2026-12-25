"""Arachne's own name on the evidence ledger. The client is the certified one, carried unchanged (ledger.py), but its
Recorder and its ids say "seo": Arachne's events would stand in that department's evidence as begun and never done."""

from __future__ import annotations

import ledger

DEPARTMENT = "arachne"


def event_id(kind: str, *parts: object) -> str:
    """The same operation gives the same id, so a repeated record is recognised."""
    return DEPARTMENT + ledger.derived_id(kind, *parts).removeprefix(ledger.DEPARTMENT)


class Recorder(ledger.Recorder):
    def record(self, event_id: str, event_type: str, actor: str, subject_id: str, payload: dict, summary: str) -> str:
        clean = ledger.clean_summary(summary)
        problems = ledger.event_field_problems(event_id, DEPARTMENT, event_type, actor, subject_id, clean)
        if problems:
            raise ledger.LedgerNotRecorded(f"ledger event would be refused: {', '.join(problems)}")
        self.client.record_event(event_id=event_id, department=DEPARTMENT, event_type=event_type, actor=actor,
                                 subject_id=subject_id, payload=payload, summary=clean)
        return event_id
