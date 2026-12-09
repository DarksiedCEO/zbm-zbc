"""Revenue Recovery fixer (Lane B): dry-run change plans for broken-store-flow findings, a human approval gate,
idempotency keys, exact undo plans and a record-first audit trail. Executes nothing (ADR 0020: no write access).

Modules: ``plan`` (pure plan and undo builders), ``service`` (actions: plans, approval, applied-by-human records),
``state`` (the ledger-backed state: rr_fix event summaries and the fold that judges each event in ledger order),
``gate`` (the approval token), ``errors`` (closed reason codes). Routes: api.py ``/revenue-recovery/fix-plans*``.
Wiring map: docs/rr/wiring-lane-b.md.
"""

LIVE_ENABLED = False
