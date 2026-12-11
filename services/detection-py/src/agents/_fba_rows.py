"""Reading the FBA reimbursement input file (Lane P, docs/rr/fba-reimbursement.md "Accepted file").

Turns the request's text cells (``zbm_schema.fba.FbaRow``) into typed records, one report at a time, and decides
whether each report is usable. A report is usable only when it has a header, every one of its rows was read, no two
different rows share one record id, and the number of rows received is the number its header declares. Anything
else makes it partial: the rules that need it are NOT COVERED, with the reason, and never shown as clean.

Pure functions; no I/O. Money is Decimal (two decimals at most), counts are ints, times are timezone-aware.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from zbm_schema.fba import FbaReport, FbaReportHeader, FbaRow, RecordedValueBasis
from zbm_schema.limits import ID_PATTERN
from zbm_schema.money import MAX_MONEY

_ID = re.compile(ID_PATTERN)
_DATE_ONLY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
_COUNT = re.compile(r"[0-9]{1,9}", re.ASCII)
_AMOUNT = re.compile(r"[0-9]{1,15}(\.[0-9]{1,2})?", re.ASCII)
_SLUG_SEPARATORS = re.compile(r"[\s-]+")
CELLS = ("record_id", "date", "fnsku", "sku", "amazon_order_id", "quantity", "quantity_cash", "quantity_inventory",
         "amount", "currency", "reason", "original_reimbursement_id")
MAX_REASONS_SHOWN = 3


def sku_key(text: str) -> str:
    """The one key every SKU-like text (seller SKU and FNSKU) is matched under for UNITS and disjointness, in every
    rule and every report (AEGIS round 1, NEW-7 / FBA-T6): Unicode NFKC, then case-folded (cells are already
    trimmed). Whether Amazon treats SKUs or FNSKUs as case-sensitive is UNVERIFIED (needs a docs check). A match
    under this key can only hide or lower a figure, never make or raise one: a return, found record or
    reimbursement matched under it is subtracted; several refund lines under it are never added up (P2 counts the
    largest single line); two recorded values under one key make the value report ambiguous (P3 NOT COVERED). It
    never supplies MONEY across spellings (AEGIS round 2, ...:263): P1 takes an amount per unit only from
    reimbursements whose FNSKU is spelled exactly as the units left (``fba_reimbursement._exact_unit``), and P3 never
    uses a recorded value whose SKU is spelled differently from the reimbursement's
    (``recorded_value_sku_spelled_differently``)."""
    return unicodedata.normalize("NFKC", text).casefold()


class AdjustmentKind(str, Enum):
    """What an inventory adjustment row records (``reason`` cell, normalized). Seller Central's own codes are
    mapped to these by whoever converts the export (spec, unverified: needs a docs check)."""

    LOST_WAREHOUSE = "lost_warehouse"
    DAMAGED_WAREHOUSE = "damaged_warehouse"
    FOUND = "found"
    OTHER = "other"


REQUIRED: dict[FbaReport, frozenset[str]] = {
    FbaReport.INVENTORY_ADJUSTMENTS: frozenset({"record_id", "date", "fnsku", "quantity", "reason"}),
    FbaReport.REIMBURSEMENTS: frozenset({"record_id", "date", "fnsku", "quantity_cash", "quantity_inventory",
                                         "amount", "currency"}),
    FbaReport.CUSTOMER_RETURNS: frozenset({"record_id", "date", "amazon_order_id", "sku", "quantity"}),
    FbaReport.REFUNDS: frozenset({"record_id", "date", "amazon_order_id", "sku", "quantity", "amount", "currency"}),
    FbaReport.SKU_VALUES: frozenset({"record_id", "sku", "amount", "currency", "reason"}),
}
OPTIONAL: dict[FbaReport, frozenset[str]] = {
    FbaReport.INVENTORY_ADJUSTMENTS: frozenset({"sku"}),
    FbaReport.REIMBURSEMENTS: frozenset({"sku", "amazon_order_id", "reason", "original_reimbursement_id"}),
    FbaReport.CUSTOMER_RETURNS: frozenset({"fnsku", "reason"}),
    FbaReport.REFUNDS: frozenset(),
    FbaReport.SKU_VALUES: frozenset(),
}


class RowError(ValueError):
    """A row that cannot be read. The message is a short label (never the cell's content)."""


@dataclass(frozen=True)
class Adjustment:
    """An inventory adjustment: ``quantity`` units of ``fnsku`` lost, damaged, found again, or other."""

    record_id: str
    at: datetime
    fnsku: str
    sku: str | None
    quantity: int
    kind: AdjustmentKind


@dataclass(frozen=True)
class Reimbursement:
    """One reimbursement row. A row with ``original_id`` is a reversal of that reimbursement, its cells giving the
    units and money taken back (as positive amounts)."""

    record_id: str
    at: datetime
    fnsku: str
    sku: str | None
    order_id: str | None
    reason: str | None
    quantity_cash: int
    quantity_inventory: int
    amount: Decimal
    usd: bool
    original_id: str | None
    currency: str  # the currency code as written (upper case): a reversal is netted only in the same currency


@dataclass(frozen=True)
class CustomerReturn:
    """``quantity`` units of ``sku`` of order ``order_id`` received back at Amazon."""

    record_id: str
    at: datetime
    order_id: str
    sku: str
    quantity: int


@dataclass(frozen=True)
class Refund:
    """A customer refund: ``quantity`` units of ``sku`` of order ``order_id``, ``amount`` principal refunded."""

    record_id: str
    at: datetime
    order_id: str
    sku: str
    quantity: int
    amount: Decimal
    usd: bool


@dataclass(frozen=True)
class SkuValue:
    """The merchant's own recorded value of one unit of ``sku``, and what that value is."""

    record_id: str
    sku: str
    value: Decimal
    usd: bool
    basis: RecordedValueBasis


@dataclass
class ReportRead:
    """One report as received: its header, its records (first copy of each id), and whether it is usable."""

    report: FbaReport
    header: FbaReportHeader | None
    received: int = 0
    records: list = field(default_factory=list)
    refused: list[tuple[int, str]] = field(default_factory=list)
    left_out: Counter = field(default_factory=Counter)
    conflicts: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """True when every row the export declared arrived, was read, and no record id is ambiguous."""
        return (self.header is not None and not self.refused and not self.conflicts
                and self.received == self.header.row_count)

    @property
    def why(self) -> str:
        """Why the report is not usable (short, counts and row positions only), or that it is."""
        name = self.report.value.replace("_", " ")
        if self.header is None:
            return (f"no {name} report header in the file" if not self.received
                    else f"{self.received} {name} rows came without a report header")
        if self.refused:
            shown = "; ".join(f"row {i}: {why}" for i, why in self.refused[:MAX_REASONS_SHOWN])
            more = len(self.refused) - MAX_REASONS_SHOWN
            return (f"{len(self.refused)} of {self.received} {name} rows could not be read ({shown}"
                    f"{f'; and {more} more' if more > 0 else ''})")
        if self.conflicts:
            return f"{len(self.conflicts)} {name} record ids are used by two different rows"
        if self.received != self.header.row_count:
            return f"{self.received} {name} rows received of the {self.header.row_count} the export declared"
        return f"{name}: all {self.received} rows read"


def _cell(row: FbaRow, name: str) -> str:
    value = getattr(row, name)
    if value is None or not value.strip():
        raise RowError(f"missing {name}")
    return value.strip()


def _opt(row: FbaRow, name: str) -> str | None:
    value = getattr(row, name)
    return value.strip() if value is not None and value.strip() else None


def _ident(value: str | None, name: str) -> str | None:
    if value is not None and not _ID.fullmatch(value):
        raise RowError(f"{name} is not an identifier")
    return value


def _count(value: str, name: str) -> int:
    if not _COUNT.fullmatch(value):
        raise RowError(f"{name} is not a whole number of units")
    return int(value)


def _amount(value: str, name: str) -> Decimal:
    if not _AMOUNT.fullmatch(value):
        raise RowError(f"{name} is not an amount with at most two decimals")
    amount = Decimal(value)
    if amount > MAX_MONEY:
        raise RowError(f"{name} is beyond the money range")
    return amount


def _when(value: str) -> datetime:
    if _DATE_ONLY.fullmatch(value):
        try:
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        except ValueError:
            raise RowError("date is not a calendar date") from None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise RowError("date is not ISO 8601") from None
    if at.tzinfo is None or at.utcoffset() is None:
        raise RowError("date has no UTC offset")
    return at


def _slug(value: str) -> str:
    return _SLUG_SEPARATORS.sub("_", value.strip()).lower()


def _check_cells(row: FbaRow) -> None:
    allowed = REQUIRED[row.report] | OPTIONAL[row.report]
    for name in CELLS:
        if getattr(row, name) is not None and name not in allowed:
            raise RowError(f"cell {name} is not used by this report")


def _adjustment(row: FbaRow) -> Adjustment:
    try:
        kind = AdjustmentKind(_slug(_cell(row, "reason")))
    except ValueError:
        raise RowError("reason is not lost_warehouse, damaged_warehouse, found or other") from None
    quantity = _count(_cell(row, "quantity"), "quantity")
    if quantity < 1:
        raise RowError("quantity must be at least 1")
    return Adjustment(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(_cell(row, "date")),
                      fnsku=_ident(_cell(row, "fnsku"), "fnsku"), sku=_opt(row, "sku"), quantity=quantity,
                      kind=kind)


def _reimbursement(row: FbaRow) -> Reimbursement:
    cash = _count(_cell(row, "quantity_cash"), "quantity_cash")
    inventory = _count(_cell(row, "quantity_inventory"), "quantity_inventory")
    amount = _amount(_cell(row, "amount"), "amount")
    if cash + inventory < 1:
        raise RowError("no unit reimbursed")
    if amount > 0 and cash == 0:
        raise RowError("money reimbursed for no cash unit")
    reason = _opt(row, "reason")
    currency = _cell(row, "currency").upper()
    return Reimbursement(
        record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(_cell(row, "date")),
        fnsku=_ident(_cell(row, "fnsku"), "fnsku"), sku=_opt(row, "sku"),
        order_id=_ident(_opt(row, "amazon_order_id"), "amazon_order_id"),
        reason=_slug(reason) if reason else None, quantity_cash=cash, quantity_inventory=inventory, amount=amount,
        usd=currency == "USD", currency=currency,
        original_id=_ident(_opt(row, "original_reimbursement_id"), "original_reimbursement_id"))


def _customer_return(row: FbaRow) -> CustomerReturn:
    quantity = _count(_cell(row, "quantity"), "quantity")
    if quantity < 1:
        raise RowError("quantity must be at least 1")
    _ident(_opt(row, "fnsku"), "fnsku")
    return CustomerReturn(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(_cell(row, "date")),
                          order_id=_ident(_cell(row, "amazon_order_id"), "amazon_order_id"),
                          sku=_cell(row, "sku"), quantity=quantity)


def _refund(row: FbaRow) -> Refund:
    quantity = _count(_cell(row, "quantity"), "quantity")
    if quantity < 1:
        raise RowError("quantity must be at least 1")
    return Refund(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(_cell(row, "date")),
                  order_id=_ident(_cell(row, "amazon_order_id"), "amazon_order_id"), sku=_cell(row, "sku"),
                  quantity=quantity, amount=_amount(_cell(row, "amount"), "amount"),
                  usd=_cell(row, "currency").upper() == "USD")


def _basis(row: FbaRow) -> RecordedValueBasis:
    """The recorded-value basis of a ``sku_values`` row, or a RowError (C2, Lane P mutation run MUT-P-18: the basis
    is returned from here, never left unbound in the caller, so no reading of this cell can escape as another
    exception and a 500)."""
    try:
        return RecordedValueBasis(_slug(_cell(row, "reason")))
    except ValueError:
        raise RowError("reason is not a recorded-value basis") from None


def _sku_value(row: FbaRow) -> SkuValue:
    basis = _basis(row)
    value = _amount(_cell(row, "amount"), "amount")
    if value <= 0:
        raise RowError("recorded value must be above zero")
    return SkuValue(record_id=_ident(_cell(row, "record_id"), "record_id"), sku=_cell(row, "sku"), value=value,
                    usd=_cell(row, "currency").upper() == "USD", basis=basis)


_PARSERS = {
    FbaReport.INVENTORY_ADJUSTMENTS: _adjustment,
    FbaReport.REIMBURSEMENTS: _reimbursement,
    FbaReport.CUSTOMER_RETURNS: _customer_return,
    FbaReport.REFUNDS: _refund,
    FbaReport.SKU_VALUES: _sku_value,
}


def _in_period(record: object, header: FbaReportHeader) -> bool:
    at = getattr(record, "at", None)
    return at is None or header.period_start <= at <= header.period_end


def read_reports(rows: list[FbaRow], headers: list[FbaReportHeader]) -> dict[FbaReport, ReportRead]:
    """Every report of the file, read. ``rows`` keep their request positions in refusal reasons."""
    by_report = {h.report: h for h in headers}
    reads = {kind: ReportRead(report=kind, header=by_report.get(kind)) for kind in FbaReport}
    first: dict[tuple[FbaReport, str], FbaRow] = {}
    for index, row in enumerate(rows):
        read = reads[row.report]
        read.received += 1
        try:
            _check_cells(row)
            record = _PARSERS[row.report](row)
        except RowError as err:
            read.refused.append((index, str(err)))
            continue
        if read.header is not None and not _in_period(record, read.header):
            read.refused.append((index, "date is outside the report's period"))
            continue
        key = (row.report, record.record_id)
        prior = first.get(key)
        if prior is None:
            first[key] = row
            read.records.append(record)
        elif prior == row:
            read.left_out["duplicate_row"] += 1
        else:
            read.conflicts.append(record.record_id)
    _sku_value_conflicts(reads[FbaReport.SKU_VALUES])
    return reads


def _sku_value_conflicts(read: ReportRead) -> None:
    """Two recorded values for one SKU (under ``sku_key``) make the value report ambiguous: it is not used at all."""
    seen: dict[str, SkuValue] = {}
    for value in read.records:
        prior = seen.setdefault(sku_key(value.sku), value)
        if (prior.value, prior.usd, prior.basis) != (value.value, value.usd, value.basis):
            read.conflicts.append(value.record_id)
