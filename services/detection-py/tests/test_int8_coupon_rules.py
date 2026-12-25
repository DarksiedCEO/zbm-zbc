"""Integration-8 rules for the coupon route and claim book that a planted fault showed no test held. Fake data only."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

import test_int7_followup_rules as f7
from _coupon_ledger import MemoryLedger, use_memory_claim_book
from agents import coupon_claims as cc
from zbm_schema.coupons import CouponUse


def test_a_refused_code_names_its_own_rows_and_no_other(monkeypatch):
    api, client, auth = f7._client()
    use_memory_claim_book(monkeypatch, api)
    good, as_of = f7._surge("GOOD1")
    bad = [CouponUse(order_id="dup1", code="BAD2", placed_at=as_of - timedelta(days=1),
                     sole_code_discount_usd=Decimal(v)) for v in ("1.00", "2.00")]
    r = client.post("/agents/coupon-leaks/detect", json=f7._body(good + bad, as_of), headers=auth)
    assert r.status_code == 422
    assert [e["loc"][2] for e in r.json()["detail"]] == [len(good), len(good) + 1]


def test_a_second_unreadable_entry_is_not_excused_by_the_void_of_the_first():
    led = MemoryLedger()
    f7._void_entry(led, f7._poison(led))
    f7._poison(led)
    book = cc.ClaimBook(led, honour_voids=True)
    for _ in range(2):                                    # and it stays refused on every later read
        with pytest.raises(cc.ClaimsUnavailable) as e:
            book.sync()
        assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"
    assert len(book.voids()) == 1
    f7._void_entry(led, led.entries[2])
    book.sync()
    assert [v["target_seq"] for v in book.voids()] == [0, 2]


def test_the_routes_claim_book_gives_up_before_its_caller_does():
    """orchestrator-go gives one call 10 s (detectioncall/client.go upstreamCallTimeout)."""
    import re
    from pathlib import Path

    import api
    go = Path(__file__).resolve().parents[2] / "orchestrator-go" / "internal" / "detectioncall" / "client.go"
    limit = int(re.search(r"upstreamCallTimeout = (\d+) \* time\.Second", go.read_text(encoding="utf-8")).group(1))
    assert api.COUPON_BOOK_DEADLINE_S < limit
    assert api.coupon_claim_book()._deadline_s == api.COUPON_BOOK_DEADLINE_S


def test_store_events_are_read_once_and_never_counted():
    """The bound counts claims; the cursor still moves past the department's other events, so a shared ledger's store
    reads are fetched once, not again by every request."""
    led = MemoryLedger()
    for i in range(9):
        led.record(f"s{i}", "rr_store_sync_completed", "acme", {}, "sync")
    book = cc.ClaimBook(led, max_entries=1)
    asked = []
    real = led.read_events
    led.read_events = lambda after, limit: asked.append(after) or real(after, limit)
    book.sync()
    book.sync()
    assert asked == [None, 8] and book._entries == 0
