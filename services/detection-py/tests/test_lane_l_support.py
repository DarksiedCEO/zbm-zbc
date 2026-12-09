"""Lane L tester (eng-leak-11) support: an independent reading of the coupon-leak spec, and fake-data builders.

Written from the spec in the Lane L brief, not from the builder's code. No test functions live here (pytest collects
nothing); the test_lane_l_* files import it. Fake data only: no real shop, code, customer or amount.

Spec as tested (Lane L brief, Dec 8 2026):
- codes grouped case-insensitively, counted per UTC day;
- a 7-day block breaks when it has >= 20 uses AND runs >= 4x the code's own rate over >= 21 earlier days that hold
  >= 5 uses (exact integers: k * d >= 4 * b * 7);
- one finding per code; figure = recorded sole-code amounts in the block x the excess share, floored to the cent.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from itertools import count

from _store_fakes import NOW, code_app, money, order
from zbm_schema.coupons import CouponUse

DAY0 = NOW.replace(hour=0, minute=0, second=0, microsecond=0)        # 2026-10-24T00:00Z, day index 0
WINDOW, MIN_SURGE, MIN_DAYS, MIN_BASE_USES, MULTIPLE = 7, 20, 21, 5, 4
_SEQ = count(1)


def at(day: int, *, hour: int = 1, minute: int = 0, second: int = 0) -> datetime:
    """A UTC time on day ``day`` back from DAY0."""
    return DAY0 - timedelta(days=day) + timedelta(hours=hour, minutes=minute, seconds=second)


def use(code: str, day: int, *, amount: str | None = "10.00", hour: int = 1, oid: str | None = None) -> CouponUse:
    """One code use (a CouponUse record, as the snapshot carries it)."""
    return CouponUse(order_id=oid or f"ll11-order-{next(_SEQ)}", code=code, placed_at=at(day, hour=hour),
                     sole_code_discount_usd=Decimal(amount) if amount is not None else None)


def uses_by_day(code: str, per_day: dict[int, int], *, amount: str | None = "10.00") -> list[CouponUse]:
    """{day: n} -> n uses on each day, spread over hours 1..11 (all before NOW, 12:00 on day 0)."""
    out: list[CouponUse] = []
    for day, n in per_day.items():
        out += [use(code, day, amount=amount, hour=1 + i % 11) for i in range(n)]
    return out


def spread(total: int, days: range) -> dict[int, int]:
    """``total`` uses spread as evenly as possible over ``days`` (earlier entries of ``days`` get the remainder)."""
    days = list(days)
    out = {d: total // len(days) for d in days}
    for d in days[: total % len(days)]:
        out[d] += 1
    return {d: n for d, n in out.items() if n}


def oracle_breaks(records: list[CouponUse], as_of: datetime) -> dict[str, list[tuple[date, int, int, int]]]:
    """Spec oracle: {lower-cased stripped code: [(block start day, k, b, d) for every breaking block]}.

    Brute force over every 7-day block ending on or before the as-of UTC day; baseline = every day from the code's
    first use day up to the day before the block. Same (order, code) pair counted once."""
    as_of_day = as_of.astimezone(timezone.utc).date()
    per_code: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    seen: set[tuple[str, str]] = set()
    for r in records:
        key = r.code.strip().lower()
        if not key or r.placed_at > as_of or (r.order_id, key) in seen:
            continue
        seen.add((r.order_id, key))
        per_code[key][r.placed_at.astimezone(timezone.utc).date()] += 1
    out: dict[str, list[tuple[date, int, int, int]]] = {}
    for key, days in per_code.items():
        first = min(days)
        hits = []
        end = as_of_day
        while end - timedelta(days=WINDOW - 1) > first:
            start = end - timedelta(days=WINDOW - 1)
            k = sum(n for dd, n in days.items() if start <= dd <= end)
            b = sum(n for dd, n in days.items() if dd < start)
            d = (start - first).days
            if k >= MIN_SURGE and d >= MIN_DAYS and b >= MIN_BASE_USES and k * d >= MULTIPLE * b * WINDOW:
                hits.append((start, k, b, d))
            end -= timedelta(days=1)
        if hits:
            out[key] = hits
    return out


def floor_figure(recorded: list[Decimal], k: int, b: int, d: int) -> Decimal | None:
    """Spec figure with exact fractions: sum(recorded) x (k*d - b*W)/(k*d), floored to the cent; None under 1 cent."""
    share = Fraction(k * d - b * WINDOW, k * d)
    cents = Fraction(int(sum(recorded, Decimal(0)) * 100)) * share
    whole = cents.numerator // cents.denominator
    return None if whole <= 0 else Decimal(whole) / 100


# ---- fake Shopify order nodes -------------------------------------------------------------------------------

class Nodes:
    """Fake Shopify order nodes numbered in creation order (unique legacy ids from 7000 up)."""

    def __init__(self) -> None:
        self.n = 0
        self.nodes: list[dict] = []

    def add(self, created: datetime, codes: list, *, price: str = "80.00", **kw) -> dict:
        self.n += 1
        lines = [{"sku": f"LL11-{self.n}", "quantity": 1, "originalUnitPriceSet": money(price)}]
        node = order(2000 + self.n, codes=codes, created=min(created, NOW - timedelta(seconds=1)), lines=lines, **kw)
        self.nodes.append(node)
        return node

    def newest_first(self) -> list[dict]:
        return sorted(self.nodes, key=lambda n: n["createdAt"], reverse=True)


def pct(code: str, p: float = 25.0) -> dict:
    return code_app(code, pct=p)


def flat(code: str, amount: str) -> dict:
    return code_app(code, amount=amount)


# Planted store (as_of = NOW, 2026-10-24T12:00Z). FLASHLEAK: 10 uses on days 8, 11, ..., 35 (first use day 35), then
# 5 a day on days 1..7 (35 uses), none on day 0. The biggest break is the block of days 1..7 (2026-10-17..23):
# k = 35, b = 10, d = 28 (days 8..35), share above the earlier rate = (35*28 - 10*7)/(35*28) = 13/14.
# Of the 35 surge uses: 3 stack BONUS5 (uses, no dollars), 2 are refunded (uses, no exact amount), 1 is a EUR order
# (a use, no USD amount), 1 is a sole 25% code on $33.33 (Shopify records $8.33), 28 are sole 25% on $80 ($20.00).
# Recorded sole-code dollars = 28 x 20.00 + 8.33 = $568.33 -> 56833 x 13/14 = 52773.5 cents -> floor $527.73.
FLASH_PERIOD = "2026-10-17"
FLASH_FIGURE = Decimal("527.73")
FLASH_K, FLASH_B, FLASH_D = 35, 10, 28
FLASH_STACKED_ORDER_IDS: list[str] = []


def planted_nodes() -> list[dict]:
    """The planted store: FLASHLEAK must be found; EVERYDAY (steady) and NEWLAUNCH (no history) must not."""
    nb = Nodes()
    FLASH_STACKED_ORDER_IDS.clear()
    for day in range(8, 36, 3):
        nb.add(at(day, hour=9), [pct("FLASHLEAK")])
    slot = 0
    dup: dict = {}
    for day in range(1, 8):
        for i in range(5):
            slot += 1
            when = at(day, hour=2 + i)
            if slot <= 3:
                node = nb.add(when, [pct("FLASHLEAK"), flat("BONUS5", "5.00")])
                FLASH_STACKED_ORDER_IDS.append(f"shopify-order-{node['legacyResourceId']}")
            elif slot <= 5:
                nb.add(when, [pct("FlashLeak")], status="REFUNDED", refunded="60.00")
            elif slot == 6:
                nb.add(when, [pct("flashleak")], extra={"currencyCode": "EUR"})
            elif slot == 7:
                nb.add(when, [pct("FLASHLEAK")], price="33.33")
            else:
                node = nb.add(when, [pct("FLASHLEAK")])
                dup = dup if slot > 8 else node
    # Not uses: a test order, a cancelled order and a voided order inside the surge block.
    nb.add(at(3, hour=20), [pct("FLASHLEAK")], test=True)
    nb.add(at(3, hour=21), [pct("FLASHLEAK")], cancelled=True)
    nb.add(at(3, hour=22), [pct("FLASHLEAK")], status="VOIDED")
    for day in range(0, 60):
        nb.add(at(day, hour=11), [pct("EVERYDAY", 10.0)])
    for i in range(30):
        nb.add(at(i % 5, hour=12 + i // 5), [pct("NEWLAUNCH", 40.0)])
    # The same order read twice (a page overlap): it must count once.
    return nb.newest_first() + [dict(dup)]


def steady_nodes() -> list[dict]:
    """Normal use only: three steady codes at different volumes, one with weekend bumps under 4x."""
    nb = Nodes()
    for day in range(0, 70):
        nb.add(at(day, hour=1), [pct("STEADY1", 10.0)])
        for i in range(3):
            nb.add(at(day, hour=2 + i), [pct("STEADY3", 15.0)])
        bump = 3 if day % 7 in (0, 1) else 1
        for i in range(bump):
            nb.add(at(day, hour=6 + i), [pct("WEEKEND", 20.0)])
    return nb.newest_first()


def single_promotion_nodes() -> list[dict]:
    """A store running one promotion: PROMO at 3 a day for 40 days, then 8 a day for 20 days (2.67x, under 4x),
    plus a launch-day burst on its first two days (no earlier history, so no baseline)."""
    nb = Nodes()
    for day in range(0, 62):
        n = 8 if day < 20 else (25 if day >= 60 else 3)
        for i in range(n):
            nb.add(at(day, hour=i % 23, minute=i // 23), [pct("PROMO", 20.0)])
    return nb.newest_first()
