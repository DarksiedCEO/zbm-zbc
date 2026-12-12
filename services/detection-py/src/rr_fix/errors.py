"""Closed reason codes for the Revenue Recovery fixer (Lane B). Each code has one HTTP status and one fixed message.

Messages never carry store text, request text, a token or a path: only the code's own words. A caller branches on
``code``; ``message`` is for a person reading the answer. Two answers add ids next to them (``EXTRA_KEYS``): an
action whose own ledger event turned out inert (``ledger_event``: the event id, its seq and the reason) and an undo
that would break the store (``would_break``: finding kind and store object id of each new finding).
"""

from __future__ import annotations

REASONS: dict[str, tuple[int, str]] = {
    "SNAPSHOT_HAS_NO_CATALOG": (409, "the client's held store snapshot has no catalog (catalog reads are off or "
                                     "the read did not include it): no broken-store-flow finding can be planned"),
    "FINDING_NOT_IN_SNAPSHOT": (404, "the held store snapshot does not produce this finding (wrong id, another "
                                     "detector, or the store changed): a plan is built only for a finding the "
                                     "detector reproduces"),
    "FINDING_GONE": (409, "the finding is no longer produced by the held store snapshot: there is nothing to fix"),
    "CHOICE_UNKNOWN_STEP": (422, "a choice names a step the plan does not have"),
    "CHOICE_UNKNOWN_OPTION": (422, "a choice names an option the step does not offer"),
    "CHOICE_NOT_AUTOMATABLE": (422, "the chosen option is a manual one: a person does it in the store's admin and "
                                    "the re-check confirms it; there is no change for a plan to carry"),
    "PLAN_NOT_FOUND": (404, "no fix plan with this id for this client"),
    "PLAN_KEY_CONFLICT": (409, "a plan with the same idempotency key already exists with a different body"),
    "FINDING_HAS_APPLIED_PLAN": (409, "a fix plan for this finding was already applied by a person and not undone"),
    "PLAN_NOT_APPROVABLE": (409, "the plan has an open human decision or no change: choose an automatable option "
                                 "first (a new plan), or do the manual option by hand"),
    "PLAN_STATE": (409, "the plan is not in a state that allows this action"),
    "PLAN_STALE": (409, "the store's current values of the fields this plan changes are not the plan's recorded "
                        "values (sync the store, then plan again or, for an undo, sync after the fix was applied)"),
    "PLAN_HASH_MISMATCH": (409, "plan_sha256 is not the hash of the plan as stored"),
    "APPROVAL_CONFLICT": (409, "the plan is already approved by another approver"),
    "APPROVAL_VOID": (409, "the plan's approval was voided (a newer plan for the same finding, or the plan no longer "
                           "hashes to what was approved)"),
    "APPROVAL_NOT_CONFIGURED": (503, "the fix-approval token is not configured (or equals the service token): "
                                     "approvals and applied records are impossible until it is set"),
    "APPROVAL_TOKEN_REQUIRED": (401, "the X-Andre-Approval-Token header is required for this action"),
    "APPROVAL_TOKEN_INVALID": (403, "the approval token is not valid"),
    "APPLIED_STEPS_MISMATCH": (422, "step_keys must be exactly the plan's change-step idempotency keys"),
    "APPLIED_BEFORE_APPROVAL": (422, "applied_at is earlier than the plan's approval"),
    "APPLIED_AT_IN_FUTURE": (422, "applied_at is later than now plus 60 seconds of clock skew"),
    "APPLIED_AT_OUT_OF_RANGE": (422, "applied_at, converted to UTC, is outside the range of times this service can "
                                     "record"),
    "STEP_ALREADY_APPLIED": (409, "a change in this plan was already recorded as applied under another plan"),
    "STEP_KEY_CONFLICT": (409, "a step idempotency key is already recorded with a different body"),
    "LEDGER_UNAVAILABLE": (503, "the evidence ledger did not record the event, or could not be read: nothing was "
                                "stored"),
    "LEDGER_STATE_INVALID": (503, "the evidence ledger holds an rr_fix event of this client that this build cannot "
                                  "read, or that contradicts itself or the plan content it names: nothing was "
                                  "stored"),
    "PLAN_NOT_STORED_APPROVAL_VOIDED": (503, "the earlier plan's approval was voided (recorded on the ledger), then "
                                             "the ledger did not record the new plan: the new plan was not stored; "
                                             "retry it"),
    "FIX_BUSY": (503, "another request for this client still holds it (it is waiting on the evidence ledger) and "
                      "this request's deadline ran out before it could start: nothing was stored; retry"),
    "LEDGER_READ_INCOMPLETE": (503, "the evidence ledger was not read to its end within this request's deadline or "
                                    "page cap (what was read is kept, so a retry continues from there): nothing was "
                                    "stored; retry"),
    "FIX_STORE_FULL": (503, "the fix-plan store is full for this client or this process"),
    "PLAN_UNDONE": (409, "the plan was applied and then undone: an undone plan is final and cannot be planned again, "
                         "approved or recorded as applied (choose another option for the finding, or see "
                         "docs/rr/wiring-lane-b.md on re-applying a fix after its undo)"),
    "UNDO_WOULD_BREAK": (409, "undoing this fix would create broken-store-flow findings the store does not have now "
                              "(listed in would_break): repair or remove those first, sync, then approve or record "
                              "the undo again"),
}

# Extra fields an answer's ``detail`` may carry next to the code and message. Their values are ids and reason codes
# built by the fixer, never store text or request text.
EXTRA_KEYS = frozenset({"ledger_event", "would_break"})


class FixError(Exception):
    """A refused fixer action, with a closed reason code (``REASONS``)."""

    def __init__(self, code: str, extra: dict | None = None) -> None:
        if code not in REASONS:
            raise ValueError(f"unknown fixer reason code {code!r}")
        if extra and not set(extra) <= EXTRA_KEYS:
            raise ValueError("unknown fixer answer field")
        super().__init__(code)
        self.code = code
        self.extra = dict(extra or {})

    @property
    def http_status(self) -> int:
        """The HTTP status this code is answered with."""
        return REASONS[self.code][0]

    def detail(self) -> dict:
        """The answer body's ``detail``: the code, its fixed message, and any ``EXTRA_KEYS`` fields."""
        return {"code": self.code, "message": REASONS[self.code][1], **self.extra}
