"""Fake Shopify order nodes for the coupon-leak check (docs/rr/coupon-leaks.md). Fake data only: no real shop, code,
customer or amount. Day offsets count back from the UTC day of ``_store_fakes.NOW`` (2026-10-24, index 0).

``planted_store()`` holds every case the check must find, next to cases it must leave alone; ``EXPECTED_PLANTED`` is
what the check should report for it. ``clean_store()`` holds only normal code use: zero findings."""

from __future__ import annotations

from datetime import datetime, timedelta

from _store_fakes import NOW, code_app, order

DAY0 = NOW.replace(hour=0, minute=0, second=0, microsecond=0)


class _Builder:
    """Numbers orders in creation order so every order id is unique and stable."""

    def __init__(self) -> None:
        self.n = 0
        self.nodes: list[dict] = []

    def at(self, day: int, slot: int) -> datetime:
        """A time on UTC day ``day`` back from NOW's day; ``slot`` spreads orders across the day."""
        when = DAY0 - timedelta(days=day) + timedelta(hours=1, minutes=7 * slot)
        return min(when, NOW - timedelta(minutes=1))

    def add(self, day: int, slot: int, codes: list, **kw) -> None:
        self.n += 1
        self.nodes.append(order(self.n, codes=codes, created=self.at(day, slot), **kw))


def _pct(code: str, pct: float) -> dict:
    return code_app(code, pct=pct)


def _steady(b: _Builder, code: str, days: range, per_day: int = 1) -> None:
    for day in days:
        for slot in range(per_day):
            b.add(day, slot, [_pct(code, 10.0)])


def planted_store() -> list[dict]:
    """Nodes newest first, as Shopify returns them (sortKey CREATED_AT, reverse)."""
    b = _Builder()
    # LEAKED20: one use every other day on days 8..42 (18 uses), then 5 a day on days 1..6 (30 uses). Two surge
    # orders stack EXTRA5 (a discount-misuse case): they count as uses but carry no sole-code amount.
    for day in range(8, 43, 2):
        b.add(day, 0, [_pct("LEAKED20", 20.0)])
    for day in range(1, 7):
        for slot in range(5):
            codes = [_pct("LEAKED20", 20.0)]
            if day == 3 and slot < 2:
                codes.append(code_app("EXTRA5", amount="5.00"))
            b.add(day, slot + 1, codes)
    # Not uses (left out and counted): a test order, a cancelled one and a voided one in the surge days.
    b.add(2, 9, [_pct("LEAKED20", 20.0)], test=True)
    b.add(2, 10, [_pct("LEAKED20", 20.0)], cancelled=True)
    b.add(2, 11, [_pct("LEAKED20", 20.0)], status="VOIDED")
    # revive: 6 earlier uses on days 30..50, then 24 on days 2..8, typed three ways, all refunded later: a break
    # with no exact sole-code amount, so a finding with no dollar figure.
    for day in (50, 46, 42, 38, 34, 30):
        b.add(day, 2, [_pct("revive", 15.0)])
    spellings = ("REVIVE", "Revive", "revive")
    for i in range(24):
        b.add(2 + i % 7, 3 + i // 7, [_pct(spellings[i % 3], 15.0)], status="REFUNDED", refunded="85.00")
    # Controls in the same store: a steady code and a brand-new code launched with a burst (no baseline).
    _steady(b, "WELCOME10", range(0, 45))
    for i in range(25):
        b.add(i % 5, 6 + i // 5, [_pct("Launch50", 50.0)])
    return sorted(b.nodes, key=lambda n: n["createdAt"], reverse=True)


# entity id -> what the check reports (evidence class, dollar figure, period label = first day of the block)
EXPECTED_PLANTED = {
    "LEAKED20": {"evidence_class": "ESTIMATED", "amount_usd": "494.66", "period_label": "2026-10-18"},
    "REVIVE": {"evidence_class": "UNKNOWN", "amount_usd": None, "period_label": "2026-10-16"},
}


def clean_store() -> list[dict]:
    """Normal code use only: steady codes, a slow ramp, and a launch burst with no history."""
    b = _Builder()
    _steady(b, "WELCOME10", range(0, 55))
    _steady(b, "SUMMER15", range(0, 40), per_day=2)
    for day in range(0, 50):
        if day % 3 == 0 or day < 10:            # a code that got a little busier recently (under 4x)
            b.add(day, 5, [_pct("FRIENDS5", 5.0)])
    for i in range(25):
        b.add(i % 5, 6 + i // 5, [_pct("NEWDROP", 30.0)])
    return sorted(b.nodes, key=lambda n: n["createdAt"], reverse=True)
