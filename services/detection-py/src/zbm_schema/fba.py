"""Input file for the Amazon FBA reimbursement check (Lane P, docs/rr/fba-reimbursement.md).

There is no Amazon connector (none is in the repo, and no live call is allowed). The check reads a FILE the merchant
exports from Amazon Seller Central and converts to this shape: one list of ``rows``, each tagged with the report it
came from, plus one ``reports`` header per report saying which period it covers and how many rows it has. The mapping
from Seller Central's own column names to these cells is written down in the spec and is **unverified: needs a docs
check** (no web tonight).

Rows are deliberately lenient: every cell is bounded TEXT, as it is in the exported report, and the agent parses each
row itself (``agents.fba_reimbursement``). A row that cannot be read does not fail the request: it is counted, and
the report it belongs to is then partial, so every rule that needs that report is NOT COVERED with the reason. Only
the envelope is strict: an unknown key (a column such as a buyer's name or a customer comment) is a 422, so no
customer field can enter (ADR 0020 S11 applies the same rule to the Shopify connector).

Every field has a limit, so ``request_limits`` can size the route's body.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from zbm_schema.money import Money

MAX_FBA_ROWS = 1000             # api.MAX_BATCH_ITEMS: one request's rows, every report together
MAX_DECLARED_ROWS = 10_000_000  # what a header may DECLARE (a larger export is then partial, never cut silently)
MAX_RULE_DAYS = 3660
ID_CELL_CHARS = 64
DATE_CELL_CHARS = 40
NUMBER_CELL_CHARS = 24
REASON_CELL_CHARS = 40
CURRENCY_CELL_CHARS = 8
# A report period must lie in these years (red team rt-gremlin, Dec 11 2026: a period in year 0001 made the rules'
# date arithmetic overflow into a 500). Amazon FBA exports are well inside them; anything outside is a 422.
EARLIEST_PERIOD = datetime(2000, 1, 1, tzinfo=timezone.utc)
LATEST_PERIOD = datetime(2100, 1, 1, tzinfo=timezone.utc)

IdCell = Annotated[str, StringConstraints(max_length=ID_CELL_CHARS)]
DateCell = Annotated[str, StringConstraints(max_length=DATE_CELL_CHARS)]
NumberCell = Annotated[str, StringConstraints(max_length=NUMBER_CELL_CHARS)]
ReasonCell = Annotated[str, StringConstraints(max_length=REASON_CELL_CHARS)]
CurrencyCell = Annotated[str, StringConstraints(max_length=CURRENCY_CELL_CHARS)]


class FbaReport(str, Enum):
    """Which export a row came from. Seller Central report names are in the spec (unverified: needs a docs check)."""

    INVENTORY_ADJUSTMENTS = "inventory_adjustments"
    REIMBURSEMENTS = "reimbursements"
    CUSTOMER_RETURNS = "customer_returns"
    REFUNDS = "refunds"
    SKU_VALUES = "sku_values"


class RecordedValueBasis(str, Enum):
    """What a merchant's recorded unit value of a SKU is (``sku_values`` rows, ``reason`` cell)."""

    MANUFACTURING_COST = "manufacturing_cost"
    REPLACEMENT_COST = "replacement_cost"
    SALE_PRICE = "sale_price"
    OTHER = "other"


class FbaReportHeader(BaseModel):
    """One report of the file: the period it covers and how many rows the export had.

    ``row_count`` is what the export said it held, so a file cut short (a failed export, a copy that lost its tail, or
    an export larger than one request) is caught: rows received != rows declared makes the report partial."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    report: FbaReport
    period_start: AwareDatetime
    period_end: AwareDatetime
    row_count: int = Field(ge=0, le=MAX_DECLARED_ROWS)

    @model_validator(mode="after")
    def _period_in_order(self) -> FbaReportHeader:
        if self.period_start < EARLIEST_PERIOD:
            raise ValueError("period_start must be on or after 2000-01-01T00:00:00Z")
        if self.period_end >= LATEST_PERIOD:
            raise ValueError("period_end must be before 2100-01-01T00:00:00Z")
        if self.period_end <= self.period_start:
            raise ValueError("period_end must be after period_start")
        return self


class FbaRow(BaseModel):
    """One row of one report, as text cells. Which cells a report needs, and how each is read, is in the spec
    ("Accepted file"). A cell a report does not use must be absent; anything else is refused when the row is read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    report: FbaReport
    record_id: IdCell | None = None
    date: DateCell | None = None
    fnsku: IdCell | None = None
    sku: IdCell | None = None
    amazon_order_id: IdCell | None = None
    quantity: NumberCell | None = None
    quantity_cash: NumberCell | None = None
    quantity_inventory: NumberCell | None = None
    amount: NumberCell | None = None
    currency: CurrencyCell | None = None
    reason: ReasonCell | None = None
    original_reimbursement_id: IdCell | None = None

    @field_validator("record_id", "fnsku", "sku", "amazon_order_id", "original_reimbursement_id")
    @classmethod
    def _id_is_not_an_email(cls, value: str | None, info: ValidationInfo) -> str | None:
        """AEGIS round 1 FBA-T7 (order id) and round 2 T7 residual (every id cell): no Amazon or seller id this
        file uses has an "@"; a cell holding one has the shape of an e-mail address (customer data) and is refused
        with a 422 naming the field, never echoing the value, so it can never reach a finding's entity id or text.
        Only the "@" is refused here: any other non-identifier text makes the row unreadable (``_fba_rows``), so
        the route's worst-case body (``request_limits``) is unchanged."""
        if value is not None and "@" in value:
            raise ValueError(f"{info.field_name} must be an identifier, not an e-mail address")
        return value


class FbaReimbursementRules(BaseModel):
    """The check's waiting periods and thresholds (the spec gives the reason for each default; the Amazon policy
    periods they stand for are unverified: needs a docs check)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # P1: a unit lost or damaged less than this many days before the files end is not judged (Amazon may still find
    # or reimburse it).
    lost_wait_days: int = Field(default=30, ge=1, le=MAX_RULE_DAYS)
    # P2: a refund less than this many days before the files end is not judged (the customer may still return it).
    refund_return_wait_days: int = Field(default=45, ge=1, le=MAX_RULE_DAYS)
    # P2: a return can be received BEFORE its refund; a refund is judged only if the returns report starts at least
    # this many days before it.
    return_before_refund_days: int = Field(default=30, ge=0, le=MAX_RULE_DAYS)
    # P3: a reimbursement is flagged only when it is below the recorded value by at least this much.
    min_shortfall_usd: Money = Decimal("1.00")
    # P3: which recorded-value bases are compared with what Amazon paid. Sale price is left out by default: it holds
    # the merchant's margin, which Amazon's reimbursement policy may not pay (question Q-P3).
    value_bases: list[RecordedValueBasis] = Field(
        default_factory=lambda: [RecordedValueBasis.MANUFACTURING_COST, RecordedValueBasis.REPLACEMENT_COST],
        min_length=1, max_length=len(RecordedValueBasis))


class FbaCheckCoverage(BaseModel):
    """Whether one rule ran, and why not when it did not."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    covered: bool
    why: str


class FbaReportCounts(BaseModel):
    """What was received and read of one report. Counts only: no row content."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    declared: int | None
    received: int
    read: int
    usable: bool
    why: str
    period_start: datetime | None
    period_end: datetime | None
    left_out: dict[str, int]


class FbaCoverage(BaseModel):
    """The coverage note of one run: the check as a whole (``covered`` is true when at least one rule ran), each
    rule, and each report."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_id: str
    # The tenant the file was read for (AEGIS round 1, FBA-T2): rr_report refuses an answer of another client even
    # when it holds no finding (its rules, periods and row counts are that client's).
    client_id: str
    covered: bool
    why: str
    checks: dict[str, FbaCheckCoverage]
    reports: dict[str, FbaReportCounts]
