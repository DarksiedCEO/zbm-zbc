"""An in-memory evidence ledger for the coupon-leak claim book (docs/rr/coupon-leaks.md section 6).

It behaves like ledger-rust for what the claim book uses: ``record`` appends an event with the next seq (the same
event id with the same content is the ledger's 200 and appends nothing; other content is its 409), and
``read_events(after_seq, limit)`` returns the department's entries with seq > after_seq, in seq order. Like the
real ledger it keeps only the payload's SHA-256 and the summary. Fake data only."""

from __future__ import annotations

from store_connector.ledger import LedgerConflict, LedgerNotRecorded, LedgerUnreadable, payload_sha256


class MemoryLedger:
    def __init__(self, department: str = "rr_store") -> None:
        self.department = department
        self.entries: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.fail_read = False
        self.fail_record = False
        self.reads = 0
        self.records = 0

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        self.records += 1
        if self.fail_record:
            raise LedgerNotRecorded("the ledger did not record the event")
        sha = payload_sha256(payload)
        had = self.by_id.get(event_id)
        if had is not None:
            if (had["event_type"], had["subject_id"], had["payload_sha256"], had["summary"]) != (
                    event_type, subject_id, sha, summary):
                raise LedgerConflict("the ledger holds this event id with other content")
            return
        entry = {"seq": len(self.entries), "kind": "event", "event_id": event_id, "department": self.department,
                 "event_type": event_type, "actor": "detection_py", "subject_id": subject_id,
                 "payload_sha256": sha, "summary": summary}
        self.entries.append(entry)
        self.by_id[event_id] = entry

    def read_events(self, after_seq, limit) -> list:
        self.reads += 1
        if self.fail_read:
            raise LedgerUnreadable("the ledger's entries could not be read")
        start = 0 if after_seq is None else after_seq + 1
        return [dict(e) for e in self.entries[start:start + limit]]


class RecordOnlyLedger:
    """A ledger client that cannot read (main's store ledger client): the claim book must refuse to report."""

    def __init__(self) -> None:
        self.records = 0

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        self.records += 1


def use_memory_claim_book(monkeypatch, api_module) -> "MemoryLedger":
    """Route tests: the coupon route's claim book on one in-memory ledger for the whole test (repeated reads in one
    test see each other's claims, as in production). Returns the ledger."""
    from agents.coupon_claims import ClaimBook

    led = MemoryLedger()
    book = ClaimBook(led)
    monkeypatch.setattr(api_module, "coupon_claim_book", lambda: book)
    return led
