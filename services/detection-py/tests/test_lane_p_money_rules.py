"""Lane P (fba-reimbursement-v1) money rules, written as tests BEFORE any code change (Falcon doctrine, Dec 11 2026).

C8 (money over-claim): no P1, P2 or P3 figure, in any one scan or across a sequence of scans, exceeds the money the
files show moved (P2: refunded principal, never two refund lines of one SKU added up) or recorded (P1: units lost x
the most Amazon paid per unit for that FNSKU; P3: the merchant's recorded unit value x the cash units Amazon paid).
The sequence: sliding windows over one seeded world of rows, each window scanned plain, repeated, with every row
sent twice, and shuffled. Finding ids carry no period, so across scans one entity keeps one id: the most any scan
said for an id is held against the whole world's money for that entity.

Behaviour kills (eng-mutation-9's Lane P run, GitHub 48297999797 at 3c25f95):
  MUT-P-12 a reimbursement row with money and no cash unit is refused (else a P3 figure rises $10.00 -> $20.00);
  MUT-P-30 return_before_refund_days below 0 is refused (else a refund before the returns window gets a false P2);
  C2 a 0-unit refund line and an unknown value basis are refused or left out with a stated reason, never a crash;
  C5 an empty list of value bases is never reported as a covered P3.

Fake data only: FNSKUs X00MR..., orders 111-0000000-8NNNNNN, SKUs TST-...; no real ASIN, seller, order or person.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal

import pytest
from fastapi.testclient import TestClient

import api
from agents import _fba_rows as rows_mod
from agents import fba_reimbursement as fba
from agents._fba_rows import Refund, ReportRead, sku_key
from conftest import TEST_SERVICE_TOKEN
from zbm_schema import MAX_MONEY
from zbm_schema.fba import FbaReimbursementRules, FbaReport, FbaReportHeader, FbaRow, RecordedValueBasis

ROUTE = "/agents/fba-reimbursement/detect"
http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
KINDS = tuple(k.value for k in FbaReport)
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW
START, END, RET_START = "2026-08-01T00:00:00Z", "2026-11-30T23:59:59Z", "2026-07-01T00:00:00Z"
CENT = Decimal("0.01")
DEFAULT_BASES = {RecordedValueBasis.MANUFACTURING_COST.value, RecordedValueBasis.REPLACEMENT_COST.value}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


# ---- row builders (route payloads) ----------------------------------------------------------------------------------

def oid(n: int) -> str:
    return f"111-0000000-8{n:06d}"


def lost(rid: str, fnsku: str, qty: int, date: str = "2026-09-01", reason: str = "lost_warehouse") -> dict:
    return {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
            "reason": reason}


def paid(rid: str, fnsku: str, cash: int | str, inv: int | str, amount: str, *, sku: str | None = "TST-A",
         order: str | None = None, original: str | None = None, currency: str = "USD",
         date: str = "2026-09-05") -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency}
    for key, val in (("sku", sku), ("amazon_order_id", order), ("original_reimbursement_id", original)):
        if val is not None:
            row[key] = val
    return row


def refunded(rid: str, order: str, sku: str, qty: int | str, amount: str, date: str = "2026-09-01",
             currency: str = "USD") -> dict:
    return {"report": "refunds", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty), "amount": amount, "currency": currency}


def returned(rid: str, order: str, sku: str, qty: int, date: str = "2026-09-10") -> dict:
    return {"report": "customer_returns", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty)}


def worth(rid: str, sku: str, amount: str, basis: str = "replacement_cost", currency: str = "USD") -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": currency,
            "reason": basis}


def payload(rows: list[dict], rules: dict | None = None, **periods: tuple[str, str]) -> dict:
    reports = []
    for k in KINDS:
        start, end = periods.get(k, (RET_START if k == "customer_returns" else START, END))
        reports.append({"report": k, "period_start": start, "period_end": end,
                        "row_count": sum(1 for r in rows if r["report"] == k)})
    body = {"client_id": "acme", "rows": rows, "reports": reports}
    if rules is not None:
        body["rules"] = rules
    return body


def post(rows: list[dict], rules: dict | None = None, **periods: tuple[str, str]) -> dict:
    r = http.post(ROUTE, json=payload(rows, rules, **periods))
    assert r.status_code == 200, r.text[:600]
    return r.json()


def figures(answer: dict, method: str) -> dict[str, str | None]:
    return {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd")
            for f in answer["findings"] if f["methodology_id"] == method}


# ---- the seeded world -----------------------------------------------------------------------------------------------

D0 = datetime(2026, 3, 1, tzinfo=timezone.utc)
WORLD_DAYS = 270
WINDOW_DAYS = 150
STEP_DAYS = 30


def _day(n: int) -> str:
    return (D0 + timedelta(days=n)).date().isoformat()


def _cents(rng: random.Random, lo: int, hi: int) -> str:
    return f"{Decimal(rng.randint(lo, hi)) / 100:.2f}"


def world(seed: int, *, hostile: bool = False) -> list[dict]:
    """Rows of every report over ~9 months: losses, finds, reimbursements with reversals (some in another currency,
    some reversed again), refunds in several lines per SKU (partial refunds), returns before and after refunds,
    recorded values on every basis, and occasional FNSKU and SKU spellings that differ only in letter case.
    ``hostile`` adds one reimbursement row with money and no cash unit (MUT-P-12's row), dated inside a window."""
    rng = random.Random(seed)
    n = 0

    def rid(prefix: str) -> str:
        nonlocal n
        n += 1
        return f"{prefix}-{seed}-{n}"

    skus = [f"TST-{c}" for c in "ABCD"[: rng.randint(1, 4)]]
    fnskus = {f"X00MR{i}": rng.choice(skus) for i in range(rng.randint(1, 4))}
    if rng.random() < 0.2:  # a spelling that differs only in letter case
        some = rng.choice(sorted(fnskus))
        fnskus[some.lower()] = fnskus[some]
    out: list[dict] = []
    for _ in range(rng.randint(1, 12)):
        f = rng.choice(sorted(fnskus))
        reason = rng.choices(["lost_warehouse", "damaged_warehouse", "found", "other"], [55, 20, 15, 10])[0]
        out.append(lost(rid("a"), f, rng.randint(1, 4), _day(rng.randint(0, WORLD_DAYS)), reason))
    orders: list[tuple[str, str, int]] = []
    for o in range(rng.randint(0, 6)):
        order = oid(seed * 10 + o)
        for sku in rng.sample(skus, rng.randint(1, len(skus))):
            when = rng.randint(0, WORLD_DAYS)
            for _ in range(rng.choice([1, 1, 2, 3])):
                out.append(refunded(rid("f"), order, sku, rng.randint(1, 3),
                                    "0.00" if rng.random() < 0.08 else _cents(rng, 1, 6000),
                                    _day(min(WORLD_DAYS, when + rng.randint(0, 5))),
                                    "USD" if rng.random() < 0.9 else "GBP"))
            orders.append((order, sku, when))
            if rng.random() < 0.5:
                out.append(returned(rid("r"), order, sku if rng.random() < 0.85 else sku.lower(), rng.randint(1, 3),
                                    _day(max(0, min(WORLD_DAYS, when + rng.randint(-20, 20))))))
    if rng.random() < 0.3:
        out.append(returned(rid("r"), oid(9_999_00 + seed % 99), skus[0], 1, _day(rng.randint(0, WORLD_DAYS))))
    for _ in range(rng.randint(0, 7)):
        f = rng.choice(sorted(fnskus))
        cash, inv = rng.randint(0, 3), rng.randint(0, 2)
        if cash + inv == 0:
            cash = 1
        amount = _cents(rng, 1, 5000) if cash else "0.00"
        currency = "USD" if rng.random() < 0.9 else "CAD"
        order, sku = None, (fnskus[f] if rng.random() < 0.9 else None)
        if orders and rng.random() < 0.3:
            order, sku, _when = rng.choice(orders)
            sku = sku if rng.random() < 0.8 else None
        when = rng.randint(0, WORLD_DAYS)
        original = rid("T")
        out.append(paid(original, f, cash, inv, amount, sku=sku, order=order, currency=currency, date=_day(when)))
        if rng.random() < 0.3:
            r_cash, r_inv = rng.randint(0, cash), rng.randint(0, inv)
            if r_cash + r_inv == 0:
                r_cash, r_inv = (1, 0) if cash else (0, 1)
            r_amount = "0.00"
            if r_cash:
                top = int(Decimal(amount) * 100)
                r_amount = _cents(rng, 0, top + (500 if rng.random() < 0.1 else 0))
            r_currency = currency if rng.random() < 0.9 else ("JPY" if currency == "USD" else "USD")
            reversal = rid("T")
            r_when = min(WORLD_DAYS, when + rng.randint(0, 30))
            out.append(paid(reversal, f, r_cash, r_inv, r_amount, sku=sku, order=order, original=original,
                            currency=r_currency, date=_day(r_when)))
            if rng.random() < 0.15:
                out.append(paid(rid("T"), f, r_cash, r_inv, r_amount, sku=sku, order=order, original=reversal,
                                currency=r_currency, date=_day(min(WORLD_DAYS, r_when + 3))))
    for sku in skus:
        if rng.random() < 0.85:
            basis = rng.choice([b.value for b in RecordedValueBasis])
            spelled = sku.lower() if rng.random() < 0.2 else sku   # a recorded value under another letter case
            out.append(worth(rid("v"), spelled, _cents(rng, 100, 8000), basis, "USD" if rng.random() < 0.9 else "EUR"))
    if hostile:
        f = rng.choice(sorted(fnskus))
        out.append(paid(rid("T"), f, 0, 1, "10.00", sku=fnskus[f], date=_day(rng.randint(0, WORLD_DAYS - 1))))
    return out


def windows() -> list[tuple[datetime, datetime]]:
    out = []
    k = 0
    while k * STEP_DAYS + WINDOW_DAYS <= WORLD_DAYS + 1:
        start = D0 + timedelta(days=k * STEP_DAYS)
        out.append((start, start + timedelta(days=WINDOW_DAYS) - timedelta(seconds=1)))
        k += 1
    return out


def _at(row: dict) -> datetime:
    return datetime.fromisoformat(row["date"]).replace(tzinfo=timezone.utc)


def scan_rows(all_rows: list[dict], start: datetime, end: datetime) -> list[dict]:
    """The rows one export of this window holds (returns from 30 days earlier; recorded values have no date)."""
    ret_start = start - timedelta(days=30)
    out = []
    for r in all_rows:
        if r["report"] == "sku_values":
            out.append(r)
        elif r["report"] == "customer_returns":
            if ret_start <= _at(r) <= end:
                out.append(r)
        elif start <= _at(r) <= end:
            out.append(r)
    return out


def run(rows: list[dict], start: datetime, end: datetime, rules: FbaReimbursementRules | None = None):
    ret_start = start - timedelta(days=30)
    headers = [FbaReportHeader(report=k, period_start=ret_start if k == "customer_returns" else start,
                               period_end=end, row_count=sum(1 for r in rows if r["report"] == k)) for k in KINDS]
    return fba.detect([FbaRow(**r) for r in rows], client_id="acme", headers=headers,
                      rules=rules or FbaReimbursementRules())


def _floor(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_DOWN)


# ---- the money oracle: bounds from the rows, never from the agent ----------------------------------------------------

def p1_bound_paid(rows: list[dict], key: str) -> Decimal | None:
    """Across a sequence: units lost or damaged under this FNSKU key x the most Amazon ever paid per cash unit for it
    (USD originals). Loose on purpose: another window may hold a cheaper payment that this one never saw."""
    units = sum(int(r["quantity"]) for r in rows if r["report"] == "inventory_adjustments"
                and r["reason"] in ("lost_warehouse", "damaged_warehouse") and sku_key(r["fnsku"]) == key)
    per_unit = [_floor(Decimal(r["amount"]) / int(r["quantity_cash"])) for r in rows
                if r["report"] == "reimbursements" and "original_reimbursement_id" not in r
                and r["currency"] == "USD" and int(r["quantity_cash"]) >= 1 and sku_key(r["fnsku"]) == key]
    return units * max(per_unit) if per_unit else None


def oracle_nets(rows: list[dict]) -> dict[str, tuple[dict, int, Decimal, bool]]:
    """Each original reimbursement after the reversals that name it, worked from the rows alone: (row, cash units
    kept, money kept, money known). Money is unknown when a reversal is in another currency, a reversal of it is
    itself reversed, or a reversal takes back more than it paid (units or money)."""
    reims = {r["record_id"]: r for r in rows if r["report"] == "reimbursements"}

    def root(r: dict) -> tuple[dict | None, int]:
        depth, seen, cur = 1, {r["record_id"]}, reims.get(r["original_reimbursement_id"])
        while cur is not None and "original_reimbursement_id" in cur and cur["record_id"] not in seen:
            seen.add(cur["record_id"])
            depth += 1
            cur = reims.get(cur["original_reimbursement_id"])
        return (None, depth) if cur is None or "original_reimbursement_id" in cur else (cur, depth)

    direct: dict[str, list[dict]] = defaultdict(list)
    deep: set[str] = set()
    for r in reims.values():
        if "original_reimbursement_id" in r:
            o, depth = root(r)
            if o is not None and depth == 1:
                direct[o["record_id"]].append(r)
            elif o is not None:
                deep.add(o["record_id"])
    out = {}
    for rid, o in reims.items():
        if "original_reimbursement_id" in o:
            continue
        rev = direct.get(rid, [])
        cash = int(o["quantity_cash"]) - sum(int(x["quantity_cash"]) for x in rev)
        inv = int(o["quantity_inventory"]) - sum(int(x["quantity_inventory"]) for x in rev)
        same = all(x["currency"].upper() == o["currency"].upper() for x in rev)
        amount = Decimal(o["amount"]) - sum((Decimal(x["amount"]) for x in rev), Decimal(0)) if same else Decimal(0)
        known = rid not in deep and same and cash >= 0 and inv >= 0 and amount >= 0
        out[rid] = (o, cash, amount, known)
    return out


def p1_bound(rows: list[dict], key: str) -> Decimal | None:
    """In one scan: units lost or damaged under this FNSKU key x the LOWEST amount per cash unit Amazon kept paid for
    it (each the lower of before and after its reversals; USD, money known, a cash unit kept)."""
    units = sum(int(r["quantity"]) for r in rows if r["report"] == "inventory_adjustments"
                and r["reason"] in ("lost_warehouse", "damaged_warehouse") and sku_key(r["fnsku"]) == key)
    per_unit = [min(_floor(Decimal(o["amount"]) / int(o["quantity_cash"])), _floor(amount / cash))
                for o, cash, amount, known in oracle_nets(rows).values()
                if known and cash >= 1 and o["currency"].upper() == "USD" and sku_key(o["fnsku"]) == key]
    return units * min(per_unit) if per_unit else None


def p2_bound(rows: list[dict], order: str) -> Decimal:
    """Per SKU key of the order, the largest single USD refund line's money (lines are never added up)."""
    top: dict[str, Decimal] = defaultdict(Decimal)
    for r in rows:
        if r["report"] == "refunds" and r["amazon_order_id"] == order and r["currency"] == "USD":
            k = sku_key(r["sku"])
            top[k] = max(top[k], Decimal(r["amount"]))
    return sum(top.values(), Decimal(0))


def p2_fully_returned(rows: list[dict], order: str) -> bool:
    """Every SKU of the order received back at least as many units as its largest refund line."""
    most: Counter = Counter()
    back: Counter = Counter()
    for r in rows:
        if r.get("amazon_order_id") != order:
            continue
        if r["report"] == "refunds":
            k = sku_key(r["sku"])
            most[k] = max(most[k], int(r["quantity"]))
        elif r["report"] == "customer_returns":
            back[sku_key(r["sku"])] += int(r["quantity"])
    return bool(most) and all(back[k] >= q for k, q in most.items())


def _recorded_value(rows: list[dict], r: dict) -> Decimal | None:
    if r["currency"].upper() != "USD" or "sku" not in r or "original_reimbursement_id" in r:
        return None
    values = [v for v in rows if v["report"] == "sku_values" and v["sku"] == r["sku"] and v["currency"] == "USD"
              and v["reason"] in DEFAULT_BASES]
    return Decimal(values[0]["amount"]) if len(values) == 1 else None


def p3_bound_recorded(rows: list[dict], record_id: str) -> Decimal | None:
    """Across a sequence: the merchant's recorded unit value (exact SKU spelling, compared basis, USD) x the cash
    units Amazon paid (money recorded)."""
    (r,) = [x for x in rows if x["report"] == "reimbursements" and x["record_id"] == record_id]
    value = _recorded_value(rows, r)
    return None if value is None else value * int(r["quantity_cash"])


def p3_bound(rows: list[dict], record_id: str) -> Decimal | None:
    """In one scan: recorded value x the cash units Amazon KEPT reimbursed, minus the money it kept (net of
    reversals; money known)."""
    o, cash, amount, known = oracle_nets(rows)[record_id]
    value = _recorded_value(rows, o)
    if value is None or not known or cash < 1:
        return None
    return value * cash - amount


def normalized(rows: list[dict]) -> list[dict]:
    """The rows as the reader reads them: cells trimmed, reasons as slugs, currencies upper-cased (so the oracle
    judges any converter's spelling, not only this file's generator)."""
    out = []
    for r in rows:
        r = {k: v.strip() if isinstance(v, str) and k != "report" else v for k, v in r.items()}
        if "reason" in r and r["report"] in ("inventory_adjustments", "sku_values"):
            r["reason"] = rows_mod._slug(r["reason"])
        if "currency" in r:
            r["currency"] = r["currency"].upper()
        out.append(r)
    return out


def check_scan(rows: list[dict], findings) -> list[str]:
    """Every violation of C8 in one scan (empty when the money rule holds)."""
    rows = normalized(rows)
    bad = []
    for f in findings:
        amount = f.recoverable_value.amount_usd if f.recoverable_value else None
        if amount is None:
            continue
        if amount <= 0 or amount > MAX_MONEY or amount != amount.quantize(CENT):
            bad.append(f"{f.methodology_id} {f.entity_id}: {amount} is not a cent figure in range")
        if f.methodology_id == P1:
            bound = p1_bound(rows, sku_key(f.entity_id))
        elif f.methodology_id == P2:
            bound = p2_bound(rows, f.entity_id)
            if p2_fully_returned(rows, f.entity_id):
                bad.append(f"P2 {f.entity_id}: ${amount} for an order whose units all came back")
        else:
            bound = p3_bound(rows, f.entity_id)
        if bound is None or amount > bound:
            bad.append(f"{f.methodology_id} {f.entity_id}: ${amount} above the money moved or recorded ({bound})")
    return bad


def _key(findings) -> dict[str, tuple[str, str | None]]:
    return {f.finding_id: (f.methodology_id, str(f.recoverable_value.amount_usd) if f.recoverable_value else None)
            for f in findings}


SEEDS = range(90)


@pytest.mark.parametrize("seed", SEEDS)
def test_c8_no_figure_exceeds_money_in_any_scan_or_across_the_sequence(seed):
    everything = world(seed)
    ledger: dict[str, tuple[str, str, Decimal]] = {}   # finding id -> (method, entity, most any scan said)
    violations = []
    for start, end in windows():
        rows = scan_rows(everything, start, end)
        findings, coverage = run(rows, start, end)
        violations += [f"window {start.date()}: {v}" for v in check_scan(rows, findings)]
        # Repeated file, every row twice, rows shuffled: the same findings, the same figures, the same ids.
        assert _key(run(rows, start, end)[0]) == _key(findings)
        assert _key(run(rows + rows, start, end)[0]) == _key(findings)
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        assert _key(run(shuffled, start, end)[0]) == _key(findings)
        for f in findings:
            if f.recoverable_value is None:
                continue
            prior = ledger.get(f.finding_id)
            amount = f.recoverable_value.amount_usd
            if prior is None or amount > prior[2]:
                ledger[f.finding_id] = (f.methodology_id, f.entity_id, amount)
    # Across the sequence: one id is one entity; the most any scan said is held against the whole world's money.
    everything = normalized(everything)
    p1_by_key: dict[str, Decimal] = defaultdict(Decimal)
    for method, entity, amount in ledger.values():
        if method == P1:
            p1_by_key[sku_key(entity)] += amount
        elif method == P2:
            if amount > p2_bound(everything, entity):
                violations.append(f"sequence P2 {entity}: ${amount} > {p2_bound(everything, entity)}")
        else:
            bound = p3_bound_recorded(everything, entity)
            if bound is None or amount > bound:
                violations.append(f"sequence P3 {entity}: ${amount} > {bound}")
    for key, amount in p1_by_key.items():
        bound = p1_bound_paid(everything, key)
        if bound is None or amount > bound:
            violations.append(f"sequence P1 {key}: ${amount} over every id of the key > {bound}")
    usd_refunded = sum((Decimal(r["amount"]) for r in everything if r["report"] == "refunds"
                        and r["currency"] == "USD"), Decimal(0))
    p2_total = sum((a for m, _e, a in ledger.values() if m == P2), Decimal(0))
    if p2_total > usd_refunded:
        violations.append(f"sequence P2 total ${p2_total} > USD refunded ${usd_refunded}")
    assert violations == []


@pytest.mark.parametrize("seed", range(30))
def test_c8_a_money_row_with_no_cash_unit_never_lends_a_figure(seed):
    """MUT-P-12 across a sequence: the hostile row makes the reimbursements report partial in every window that
    holds it, so no rule that needs that report shows a figure or says covered."""
    everything = world(seed, hostile=True)
    held = 0
    for start, end in windows():
        rows = scan_rows(everything, start, end)
        if not any(r["report"] == "reimbursements" and r["quantity_cash"] == "0" and r["amount"] != "0.00"
                   for r in rows):
            continue
        held += 1
        findings, coverage = run(rows, start, end)
        assert findings == []
        assert coverage.reports["reimbursements"].usable is False
        assert "money reimbursed for no cash unit" in coverage.reports["reimbursements"].why
        assert not any(c.covered for c in coverage.checks.values())
    assert held >= 1


# ---- MUT-P-12: a money row with no cash unit is refused (P3 would rise $10.00 -> $20.00) ----------------------------

def _p3_rows() -> list[dict]:
    return [paid("T-1", "X00MR12", 2, 0, "18.00"), worth("v-1", "TST-A", "14.00")]


def test_mut_p12_control_p3_is_ten_dollars_without_the_row(on):
    answer = post(_p3_rows())
    assert figures(answer, P3) == {"T-1": "10.00"}                 # 2 x $14.00 - $18.00
    assert answer["coverage"]["checks"][P3]["covered"] is True


def test_mut_p12_a_money_only_reversal_is_refused_and_p3_is_not_covered(on):
    answer = post(_p3_rows() + [paid("T-2", "X00MR12", 0, 1, "10.00", original="T-1")])
    assert figures(answer, P3) == {}                                # never $20.00
    reimb = answer["coverage"]["reports"]["reimbursements"]
    assert reimb["usable"] is False and reimb["read"] == 1 and reimb["received"] == 2
    assert reimb["why"] == "1 of 2 reimbursements rows could not be read (row 2: money reimbursed for no cash unit)"
    p3 = answer["coverage"]["checks"][P3]
    assert p3["covered"] is False and "money reimbursed for no cash unit" in p3["why"]


def test_mut_p12_an_original_with_money_and_no_cash_unit_is_refused(on):
    answer = post([paid("T-9", "X00MR12", 0, 2, "0.01"), worth("v-1", "TST-A", "14.00")])
    assert answer["findings"] == []
    assert "row 0: money reimbursed for no cash unit" in answer["coverage"]["reports"]["reimbursements"]["why"]


def test_mut_p12_zero_money_with_no_cash_unit_is_read(on):
    answer = post([lost("a-1", "X00MR12", 1), paid("T-1", "X00MR12", 0, 1, "0.00")])
    assert answer["coverage"]["reports"]["reimbursements"]["usable"] is True
    assert answer["findings"] == [] and answer["coverage"]["why"] == "every rule ran"


# ---- MUT-P-30: return_before_refund_days below 0 is refused ---------------------------------------------------------

@pytest.mark.parametrize("days", [-1, -30])
def test_mut_p30_a_negative_return_window_is_a_422(on, days):
    r = http.post(ROUTE, json=payload([refunded("f-1", oid(1), "TST-A", 1, "30.00")],
                                      {"return_before_refund_days": days}))
    assert r.status_code == 422 and "return_before_refund_days" in r.text


def test_mut_p30_zero_days_judges_only_refunds_inside_the_returns_report(on):
    # The returns report starts Sep 1. A refund on Aug 31 (its unit came back before Sep 1, outside the file) must not
    # be judged with 0 days: no false P2. One on Sep 1 is judged.
    rows = [refunded("f-1", oid(1), "TST-A", 1, "30.00", date="2026-08-31T12:00:00Z"),
            refunded("f-2", oid(2), "TST-A", 1, "20.00", date="2026-09-01T00:00:00Z")]
    answer = post(rows, {"return_before_refund_days": 0},
                  customer_returns=("2026-09-01T00:00:00Z", END))
    assert figures(answer, P2) == {oid(2): "20.00"}
    assert "judged refunds from 2026-09-01" in answer["coverage"]["checks"][P2]["why"]


# ---- C2: a 0-unit refund line never crashes (DivisionByZero) --------------------------------------------------------

def test_c2_a_zero_unit_refund_line_is_refused_with_its_reason_not_a_500(on):
    answer = post([refunded("f-1", oid(1), "TST-A", 0, "30.00"), refunded("f-2", oid(2), "TST-A", 1, "30.00")])
    refunds = answer["coverage"]["reports"]["refunds"]
    assert refunds["usable"] is False
    assert refunds["why"] == "1 of 2 refunds rows could not be read (row 0: quantity must be at least 1)"
    assert answer["coverage"]["checks"][P2]["covered"] is False and figures(answer, P2) == {}


def _read(kind: FbaReport, records: list, *, start: str = START, rows: int | None = None) -> ReportRead:
    header = FbaReportHeader(report=kind, period_start=start, period_end=END,
                             row_count=len(records) if rows is None else rows)
    return ReportRead(report=kind, header=header, received=header.row_count, records=list(records))


def _reads(refunds: list[Refund]) -> dict[FbaReport, ReportRead]:
    reads = {k: _read(k, []) for k in FbaReport}
    reads[FbaReport.CUSTOMER_RETURNS] = _read(FbaReport.CUSTOMER_RETURNS, [], start=RET_START)
    reads[FbaReport.REFUNDS] = _read(FbaReport.REFUNDS, refunds)
    return reads


def _refund(rid: str, qty: int, amount: str, order: str = oid(1)) -> Refund:
    return Refund(record_id=rid, at=datetime(2026, 9, 1, tzinfo=timezone.utc), order_id=order, sku="TST-A",
                  quantity=qty, amount=Decimal(amount), usd=True, date_only=False)


def test_c2_a_zero_unit_refund_record_reaching_p2_is_left_out_with_a_count():
    """Defence behind the reader: should a 0-unit line ever reach P2 (a parser change, a new converter), it is left
    out and counted, never divided by."""
    reads = _reads([_refund("f-1", 0, "30.00"), _refund("f-2", 1, "12.00")])
    result = fba.refund_not_returned(reads, rows_mod.canonical_events(reads), "acme", FbaReimbursementRules())
    assert [f.recoverable_value.amount_usd for f in result.findings] == [Decimal("12.00")]
    assert reads[FbaReport.REFUNDS].left_out == Counter({"refund_without_units": 1})


def test_c2_only_zero_unit_refund_records_make_no_finding():
    reads = _reads([_refund("f-1", 0, "30.00", oid(7))])
    result = fba.refund_not_returned(reads, rows_mod.canonical_events(reads), "acme", FbaReimbursementRules())
    assert result.findings == [] and reads[FbaReport.REFUNDS].left_out["refund_without_units"] == 1


# ---- C2: an unknown value basis never crashes (UnboundLocalError) ---------------------------------------------------

@pytest.mark.parametrize("basis", ["market_value", "list price", "", "  "])
def test_c2_an_unknown_value_basis_is_refused_with_its_reason_not_a_500(on, basis):
    answer = post([paid("T-1", "X00MR12", 2, 0, "18.00"), worth("v-1", "TST-A", "14.00", basis=basis)])
    values = answer["coverage"]["reports"]["sku_values"]
    assert values["usable"] is False
    assert values["why"] == "1 of 1 sku values rows could not be read (row 1: reason is not a recorded-value basis)"
    assert answer["coverage"]["checks"][P3]["covered"] is False and figures(answer, P3) == {}


def test_c2_the_value_basis_reader_raises_a_row_error_never_another_exception():
    row = FbaRow(**worth("v-1", "TST-A", "14.00", basis="market_value"))
    with pytest.raises(rows_mod.RowError, match="^reason is not a recorded-value basis$"):
        rows_mod._sku_value(row)


@pytest.mark.parametrize("basis", [b.value for b in RecordedValueBasis])
def test_c2_every_known_basis_is_read(basis):
    value = rows_mod._sku_value(FbaRow(**worth("v-1", "TST-A", "14.00", basis=basis.upper().replace("_", " "))))
    assert value.basis is RecordedValueBasis(basis) and value.value == Decimal("14.00") and value.usd is True


# ---- C5: an empty comparison is never reported as covered -----------------------------------------------------------

def test_c5_empty_value_bases_is_a_422(on):
    r = http.post(ROUTE, json=payload(_p3_rows(), {"value_bases": []}))
    assert r.status_code == 422 and "value_bases" in r.text


def test_c5_empty_value_bases_reaching_p3_is_not_covered():
    """Defence behind the schema: rules built without validation and holding no basis compare nothing, so P3 says
    NOT COVERED with that reason, never "compared with recorded values ()"."""
    rules = FbaReimbursementRules.model_construct(**{**FbaReimbursementRules().model_dump(), "value_bases": []})
    rows = _p3_rows()
    start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)
    findings, coverage = run(rows, start, end, rules)
    assert [f for f in findings if f.methodology_id == P3] == []
    assert coverage.checks[P3].covered is False
    assert coverage.checks[P3].why == "no recorded-value basis to compare: rules.value_bases is empty"
    assert coverage.why != "every rule ran" and "P3" in coverage.why


def test_c5_one_basis_is_covered_and_names_it(on):
    answer = post(_p3_rows(), {"value_bases": ["replacement_cost"]})
    assert answer["coverage"]["checks"][P3] == {"covered": True,
                                                "why": "compared with recorded values (replacement_cost)"}
    assert figures(answer, P3) == {"T-1": "10.00"}
