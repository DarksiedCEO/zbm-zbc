"""Request bodies of the fixer routes (api.py ``/revenue-recovery/fix-plans*``). Strict: unknown fields are refused,
every string has a pattern and a length, every list a length. All four bodies are small (no catalog, no finding
text): the plan route reads the catalog from the client's held store snapshot, so they keep api.py's 64 KiB default
body limit (``SMALL_BODY_ROUTES``).

Operator references (``approver``, ``applied_by``) are reference ids, never a name or an e-mail address (the same
rule as Lane C's ``FixRecord.applied_by``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from zbm_schema.limits import CLIENT_ID_PATTERN, ClientId, FindingRef

PlanId = Annotated[str, StringConstraints(min_length=46, max_length=46, pattern=r"^rrfp1-[0-9a-f]{40}$")]
Sha256Hex = Annotated[str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
StepKey = Annotated[str, StringConstraints(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")]
StepId = Annotated[str, StringConstraints(min_length=2, max_length=3, pattern=r"^s[1-9][0-9]?$")]
OptionId = Annotated[str, StringConstraints(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")]
OperatorRef = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=CLIENT_ID_PATTERN)]
MAX_CHOICES = 8
MAX_STEP_KEYS = 32


def utc_instant(value: datetime) -> datetime:
    """The same instant in UTC. A time whose UTC form leaves datetime's range (year 1..9999, e.g.
    ``0001-01-01T00:00:00+14:00``) is refused here, as a 422 naming the field, never an OverflowError later (AEGIS
    rt-gremlin, Dec 11 2026)."""
    try:
        return value.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError("applied_at is outside the range of times this service can record") from None


UtcInstant = Annotated[AwareDatetime, AfterValidator(utc_instant)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixPlanRequest(_Strict):
    """``finding_id`` -> plan. ``choices`` maps a decision step to an automatable option (empty: the decision plan)."""

    client_id: ClientId
    finding_id: FindingRef
    choices: dict[StepId, OptionId] = Field(default_factory=dict, max_length=MAX_CHOICES)


class FixApproveRequest(_Strict):
    """Approve one plan, naming the exact hash the approver reviewed."""

    client_id: ClientId
    plan_id: PlanId
    plan_sha256: Sha256Hex
    approver: OperatorRef


class FixAppliedRequest(_Strict):
    """A person applied the approved plan in the store's admin at ``applied_at`` (any offset; held as UTC)."""

    client_id: ClientId
    plan_id: PlanId
    plan_sha256: Sha256Hex
    step_keys: list[StepKey] = Field(min_length=1, max_length=MAX_STEP_KEYS)
    applied_by: OperatorRef
    applied_at: UtcInstant


class FixUndoRequest(_Strict):
    """Build the exact reverse plan of an applied fix plan."""

    client_id: ClientId
    plan_id: PlanId
