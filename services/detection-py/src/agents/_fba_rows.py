"""Reading the FBA reimbursement input file (Lane P, docs/rr/fba-reimbursement.md "Accepted file") and turning it
into canonical events.

1. ``read_reports`` turns the request's text cells (``zbm_schema.fba.FbaRow``) into typed records, one report at a
   time, and decides whether each report is usable. A report is usable only when it has a header, every one of its
   rows was read, no two different rows share one record id, and the number of rows received is the number its
   header declares. Anything else makes it partial: the rules that need it are NOT COVERED, with the reason, and
   never shown as clean.
2. ``canonical_events`` (round 5, Dec 11 2026; red team H1-H3 on 7354ffd, coordinator: STRUCTURAL) runs once, before
   any rule, and is the ONLY owner of deduplication and netting. Rows that may be one event (alike in content; record
   id, order id and FNSKU are not part of a reimbursement's identity; dates that could be one instant) become one
   event that keeps every row as a copy; every reversal is attached to its canonical payment. Round 6 (Dec 12; red
   team F1-F3 on 4b7188b): a payment with a reversal where the payment or a reversal is a merge of more than one row
   is ambiguous (money and units unknown, never a figure). The rules receive only the ``Events`` object, which holds
   report views and events and no reference to the reads or their rows.

Pure functions; no I/O. Money is Decimal (two decimals at most), counts are ints, times are timezone-aware.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from enum import Enum

from zbm_schema.fba import FbaReport, FbaReportCounts, FbaReportHeader, FbaRow, RecordedValueBasis
from zbm_schema.limits import ID_PATTERN
from zbm_schema.money import MAX_MONEY, money_context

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
    date_only: bool  # the date cell held a calendar date only (no time, no offset)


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
    date_only: bool


@dataclass(frozen=True)
class CustomerReturn:
    """``quantity`` units of ``sku`` of order ``order_id`` received back at Amazon."""

    record_id: str
    at: datetime
    order_id: str
    sku: str
    quantity: int
    date_only: bool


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
    date_only: bool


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


def _is_date_only(value: str) -> bool:
    return bool(_DATE_ONLY.fullmatch(value))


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
    date = _cell(row, "date")
    return Adjustment(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(date),
                      fnsku=_ident(_cell(row, "fnsku"), "fnsku"), sku=_opt(row, "sku"), quantity=quantity,
                      kind=kind, date_only=_is_date_only(date))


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
    date = _cell(row, "date")
    return Reimbursement(
        record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(date), date_only=_is_date_only(date),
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
    date = _cell(row, "date")
    return CustomerReturn(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(date),
                          order_id=_ident(_cell(row, "amazon_order_id"), "amazon_order_id"),
                          sku=_cell(row, "sku"), quantity=quantity, date_only=_is_date_only(date))


def _refund(row: FbaRow) -> Refund:
    quantity = _count(_cell(row, "quantity"), "quantity")
    if quantity < 1:
        raise RowError("quantity must be at least 1")
    date = _cell(row, "date")
    return Refund(record_id=_ident(_cell(row, "record_id"), "record_id"), at=_when(date),
                  order_id=_ident(_cell(row, "amazon_order_id"), "amazon_order_id"), sku=_cell(row, "sku"),
                  quantity=quantity, amount=_amount(_cell(row, "amount"), "amount"),
                  usd=_cell(row, "currency").upper() == "USD", date_only=_is_date_only(date))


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


# ---- canonical events (round 5): the one owner of deduplication and netting ----------------------------------------

DAY = timedelta(days=1)
EARLIEST_OFFSET = timedelta(hours=14)  # UTC+14:00, the easternmost offset in use
LATEST_OFFSET = timedelta(hours=12)    # UTC-12:00, the westernmost
CENT = Decimal("0.01")


def span(record) -> tuple[datetime, datetime]:
    """The instants a row's date may stand for, as [start, end). A date-time in UTC stands for its whole UTC calendar
    date (the C8 rule: copies on one UTC date are one event, whatever the time of day). A date-only cell D may be D in
    any offset from -12:00 to +14:00: from D 00:00 at +14:00 to D+1 00:00 at -12:00. A date-time with another offset
    ("local") may be a wall-clock time whose offset an export got wrong, so it also covers that wall-clock time read
    in any offset. Two rows whose spans overlap may be one event."""
    at = record.at
    if record.date_only:
        return at - EARLIEST_OFFSET, at + DAY + LATEST_OFFSET
    day = at.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = day, day + DAY
    if at.utcoffset():
        wall = at.replace(tzinfo=timezone.utc)
        start, end = min(start, wall - EARLIEST_OFFSET), max(end, wall + LATEST_OFFSET)
    return start, end


@dataclass(frozen=True)
class Event:
    """One canonical event and every row the file holds for it (its copies), lowest record id first."""

    copies: tuple

    @property
    def first(self):
        """The copy with the lowest record id: the one a finding names."""
        return self.copies[0]


@dataclass(frozen=True)
class Payment(Event):
    """One canonical reimbursement (not a reversal) after every reversal attached to it: what Amazon kept paid.

    ``money_known`` is False when a reversal of it is in another currency, a reversal of it was itself reversed, or
    its reversals take back more units, more money, or more money per cash unit than it paid: what Amazon kept paid
    is then not known, and ``amount`` is never used as money."""

    cash: int
    inventory: int
    amount: Decimal | None = None  # None when the money is not known
    money_known: bool = True
    # Round 6 (red team F1-F3 on 4b7188b): it has a reversal AND it or one of its reversals is a merge of more than
    # one row. Which row a reversal took back from is then unknown, so its money AND units are unknown for every rule:
    # the FNSKUs, orders and reimbursement it touches are not judged (``reversal_merge_ambiguous``).
    ambiguous: bool = False

    @property
    def units(self) -> int:
        """Cash and inventory units kept, together."""
        return self.cash + self.inventory

    def cash_unit_amount(self) -> Decimal | None:
        """The USD amount per cash unit this payment documents, rounded down: what it paid per unit. A consistent
        reversal takes back at most that much per unit, so what Amazon kept per unit is never lower. None when no
        USD cash unit is kept or the money is not known."""
        if not self.first.usd or not self.money_known or self.cash < 1:
            return None
        with money_context():
            return (self.first.amount / self.first.quantity_cash).quantize(CENT, rounding=ROUND_DOWN)


@dataclass(frozen=True)
class ReportView:
    """What a rule may know about one report: whether it is usable, why, its header and the counter of rows left out
    (shared with the coverage note). No rows: the rules reach rows only through canonical events (round 6)."""

    usable: bool
    why: str
    header: FbaReportHeader | None
    left_out: Counter


@dataclass
class Events:
    """Every canonical event of the file, by kind (a kind whose report is not usable is empty), and a view of each
    report. The rules receive only this object, which holds no reference to the raw rows or the reads (round 6:
    the guarantee comes from the types; a spelling check of the source was bypassed four ways)."""

    reports: dict[FbaReport, ReportView]
    losses: list[Event] = field(default_factory=list)
    founds: list[Event] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    refunds: list[Event] = field(default_factory=list)
    returns: list[Event] = field(default_factory=list)
    values: dict[str, SkuValue] = field(default_factory=dict)


def _group(records: list, key) -> list[tuple]:
    """Rows alike under ``key`` whose spans overlap (directly or through other rows) as one tuple of copies, lowest
    record id first. Never depends on row order."""
    buckets: dict[tuple, list] = defaultdict(list)
    for r in records:
        buckets[key(r)].append(r)
    groups = []
    for members in buckets.values():
        current: list = []
        end = None
        for r in sorted(members, key=lambda m: (*span(m), m.record_id)):
            start, stop = span(r)
            if current and start >= end:
                groups.append(current)
                current = []
            end = stop if not current else max(end, stop)
            current.append(r)
        groups.append(current)
    ordered = (tuple(sorted(g, key=lambda m: m.record_id)) for g in groups)
    return sorted(ordered, key=lambda g: min(m.record_id for m in g))


def _resolve(r: Reimbursement, by_id: dict[str, Reimbursement]) -> tuple[Reimbursement | None, int]:
    """The original (non-reversal) row a reversal leads back to through ``original_id`` links, and how many links (1:
    it reverses the original itself). None when a link leaves the file or the links loop. The walk is bounded by the
    number of rows and never visits a row twice (red-team triage, ``seen.add`` deleted: a 2-cycle hung)."""
    depth, seen = 1, {r.record_id}
    current = by_id.get(r.original_id)
    while current is not None and current.original_id is not None:
        if current.record_id in seen or depth > len(by_id):
            return None, depth
        seen.add(current.record_id)
        depth += 1
        current = by_id.get(current.original_id)
    return current, depth


def _copies(counts: Counter, name: str, copies: tuple) -> None:
    """Counts every copy after the first as a possible duplicate (no key at all when there is none)."""
    if len(copies) > 1:
        counts[name] += len(copies) - 1


def _payment_key(r: Reimbursement) -> tuple:
    """What two copies of one payment share: SKU under ``sku_key``, cash and inventory units, amount, currency. Record
    id, FNSKU, order id, reason and date are not part of it (C8, review round 4; the date is compared by span)."""
    return sku_key(r.sku) if r.sku is not None else None, r.quantity_cash, r.quantity_inventory, r.amount, r.currency


def _net(payment: tuple, reversals: list[tuple], deep: list[Reimbursement], counts: Counter) -> Payment:
    """One canonical payment after its canonical reversals (each counted once, whatever number of copies)."""
    paid, *_ = payment
    if deep:
        # A reversal of a reversal is not interpreted (AEGIS round 2): the money is unknown, and units are an upper
        # bound of every reading: the payment's, plus every row further down a chain (as if each re-paid). More units
        # reimbursed can only hide a finding.
        cash = paid.quantity_cash + sum(x.quantity_cash for x in deep)
        inventory = paid.quantity_inventory + sum(x.quantity_inventory for x in deep)
        return Payment(copies=payment, cash=cash, inventory=inventory, money_known=False)
    taken = [first for first, *_ in reversals]
    cash = paid.quantity_cash - sum(x.quantity_cash for x in taken)
    inventory = paid.quantity_inventory - sum(x.quantity_inventory for x in taken)
    foreign = sum(1 for x in taken if x.currency != paid.currency)
    with money_context():
        money = sum((x.amount for x in taken), Decimal(0))
        per_unit_over = money * paid.quantity_cash > paid.amount * (paid.quantity_cash - cash)
    if cash < 0 or inventory < 0 or (not foreign and (money > paid.amount or per_unit_over)):
        # Review R1 (fail closed): reversals that take back more units, more money, or more money per cash unit than
        # the payment paid say the file is inconsistent. They never raise a figure: units count as if they were
        # absent (more reimbursed only hides), and the money is unknown (no P1 amount, no P3 figure).
        counts["reversal_exceeds_original"] += 1
        return Payment(copies=payment, cash=paid.quantity_cash, inventory=paid.quantity_inventory,
                       money_known=False)
    if foreign:
        counts["reversal_currency_differs"] += foreign
        return Payment(copies=payment, cash=cash, inventory=inventory, money_known=False)
    with money_context():
        amount = paid.amount - money
    return Payment(copies=payment, cash=cash, inventory=inventory, amount=amount)


def _payments(records: list[Reimbursement], counts: Counter) -> list[Payment]:
    """Canonical payments, each net of the canonical reversals attached to it."""
    groups = _group([r for r in records if r.original_id is None], _payment_key)
    canon = {r.record_id: i for i, g in enumerate(groups) for r in g}
    by_id = {r.record_id: r for r in records}
    root_of: dict[str, int] = {}
    deep: dict[int, list[Reimbursement]] = defaultdict(list)
    for r in records:
        if r.original_id is None:
            continue
        root, depth = _resolve(r, by_id)
        if root is None:
            counts["reversal_without_original"] += 1
        elif depth == 1:
            root_of[r.record_id] = canon[root.record_id]
        else:
            deep[canon[root.record_id]].append(r)
            counts["reversal_of_reversal"] += 1
    reversals: dict[int, list[tuple]] = defaultdict(list)
    direct = [by_id[rid] for rid in root_of]
    for g in _group(direct, lambda x: (root_of[x.record_id], x.quantity_cash, x.quantity_inventory, x.amount,
                                       x.currency)):
        first, *_ = g
        reversals[root_of[first.record_id]].append(g)
        _copies(counts, "possible_duplicate_reversal", g)
    for g in groups:
        _copies(counts, "possible_duplicate_reimbursement", g)
    out = []
    for i, g in enumerate(groups):
        # (A reversal of a reversal always leads back through a direct reversal, so ``reversals[i]`` covers chains.)
        if reversals[i] and (len(g) > 1 or any(len(v) > 1 for v in reversals[i])):
            # Round 6 (fail closed): a reversal meets a merge. Round 5 netted it once against the merged payment, so
            # in P1/P2 it took units back from every copy (F1), and alike reversals netted once raised P3 (F2, F3).
            # No reading is picked: the payment's money and units are unknown, and it never contributes a figure.
            counts["reversal_merge_ambiguous"] += 1
            paid, *_ = g
            out.append(Payment(copies=g, cash=paid.quantity_cash, inventory=paid.quantity_inventory,
                               money_known=False, ambiguous=True))
        else:
            out.append(_net(g, reversals[i], deep[i], counts))
    return out


def canonical_events(reads: dict[FbaReport, ReportRead]) -> Events:
    """Every usable report's rows as canonical events (the only reader of ``ReportRead.records`` besides the reader
    itself). Copies are counted in each report's ``left_out`` as possible duplicates where a rule counts the event
    once (losses, payments, reversals, refunds); found records and returns keep every copy (they only subtract)."""
    events = Events(reports={k: ReportView(usable=v.usable, why=v.why, header=v.header, left_out=v.left_out)
                             for k, v in reads.items()})
    adjustments = reads[FbaReport.INVENTORY_ADJUSTMENTS]
    if adjustments.usable:
        losses = [a for a in adjustments.records if a.kind in (AdjustmentKind.LOST_WAREHOUSE,
                                                               AdjustmentKind.DAMAGED_WAREHOUSE)]
        events.losses = [Event(g) for g in _group(losses, lambda a: (sku_key(a.fnsku), a.quantity, a.kind))]
        for e in events.losses:
            _copies(adjustments.left_out, "possible_duplicate_loss", e.copies)
        founds = [a for a in adjustments.records if a.kind is AdjustmentKind.FOUND]
        events.founds = [Event(g) for g in _group(founds, lambda a: (sku_key(a.fnsku), a.quantity))]
    reimbursements = reads[FbaReport.REIMBURSEMENTS]
    if reimbursements.usable:
        events.payments = _payments(reimbursements.records, reimbursements.left_out)
    refunds = reads[FbaReport.REFUNDS]
    if refunds.usable:
        events.refunds = [Event(g) for g in _group(refunds.records, lambda r: (r.order_id, sku_key(r.sku), r.quantity,
                                                                               r.amount, r.usd))]
        for e in events.refunds:
            _copies(refunds.left_out, "possible_duplicate_refund", e.copies)
    returns = reads[FbaReport.CUSTOMER_RETURNS]
    if returns.usable:
        events.returns = [Event(g) for g in _group(returns.records, lambda r: (r.order_id, sku_key(r.sku),
                                                                               r.quantity))]
    values = reads[FbaReport.SKU_VALUES]
    if values.usable:
        events.values = {sku_key(v.sku): v for v in values.records}
    return events


def report_counts(read: ReportRead) -> FbaReportCounts:
    """One report's counts for the coverage note."""
    h: FbaReportHeader | None = read.header
    return FbaReportCounts(
        declared=h.row_count if h else None, received=read.received,
        read=read.received - len(read.refused), usable=read.usable, why=read.why,
        period_start=h.period_start if h else None, period_end=h.period_end if h else None,
        left_out=dict(sorted(read.left_out.items())))
