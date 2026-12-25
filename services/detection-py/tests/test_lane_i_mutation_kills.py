"""Lane I (failed payments): tests that kill the Lane M mutation survivors at 09284a8 (GitHub run 48279385935,
docs/rr/mutation-lane-i.md on claude/rr-mutation-2-20261209; MUT-I-01..14 in failedpay-findings.md).

Tests only: no production code changes (Lane I is at its 3-round AEGIS cap). Every test drives the real path:
fake Shopify -> POST /stores/sync -> POST /stores/snapshot -> POST /agents/failed-payments/detect ->
rr_report.build_report / render_markdown, except the two cause-length tests, which post hand-built records to the
detect route (the store path cannot build a cause that long: its order ids are at most 34 characters).
Fake orders only, no network.

Survivors argued EQUIVALENT (no test can kill them; the reason is in the report and next to the nearest test):
- MUT-I-02 (failed_payments.py:233 `<=` -> `<`): two intents with a figure are never `window` apart. Each figured
  intent's representative is capturable, so its age is in [authorized_min_age_days (>= 1), observed max age]; a
  later intent's start is at or before its representative and an earlier intent's end at or after its own, so
  start - end <= max_age - min_age < max(7, max_age) = window. The comparison is always true.
- MUT-I-09 (payments.py:132 `-1` -> `0`): a paid order's index is never read; only attempts are pushed on the stack
  and only popped attempts' indexes are used. The sort key is (at, flag, key) and never compares the objects.
- One of MUT-I-12 / MUT-I-13 (payments.py:183, the FIRST `stack[-1]` -> `stack[0]`): every stacked attempt is strictly
  older than the paid order being matched (events sort paid-first on equal times), so `stack[k].at < e.at` holds for
  every k. The other (the window test against `stack[-1]`) is killed below.
"""

from __future__ import annotations

import re
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _payment_kind import kind, no_figure_in
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, money, order,
                          write_connections, write_secret)
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.payments import translate_payments
from store_connector.service import StoreService
from zbm_schema import Finding
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
CT = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
CT_SALE = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("110.00")}]
NO_REORDER = "no paid order of the same items was matched to this attempt"

Row = dict[str, Any]


def d(days: float, at: datetime = NOW) -> datetime:
    return at - timedelta(days=days)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def run(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orders: list[dict], *,
        rules: dict | None = None, as_of: datetime = NOW) -> tuple[dict, list[dict], Row]:
    """(snapshot, this agent's findings as JSON, its report row with the markdown) through the real routes."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                       ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: as_of, compliance=AllowCompliance(),
                       payment_checks_enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    body: dict[str, Any] = {"client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]}
    if rules is not None:
        body["rules"] = rules
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    return snap, findings, _report(findings, snap, as_of)


def _check(findings: list[dict]) -> None:
    for f in findings:
        assert hallucination_check(Finding.model_validate(f)) is None
        assert len(f["cause_description"]) <= CAUSE_DESCRIPTION_MAX_CHARS


def _report(findings: list[dict], snap: dict, as_of: datetime) -> Row:
    _check(findings)
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": as_of.isoformat(), "findings": findings, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 0, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == fp.AGENT_ID)
    row["markdown"] = rr_report.render_markdown(rep)
    return row


def summary(findings: list[dict]) -> list[tuple[str, str, str | None, str]]:
    return sorted((f["entity_id"], kind(f),
                   f["methodology_id"]) for f in findings)


def by_id(snap: dict) -> dict[str, dict]:
    return {p["order_id"]: p for p in snap["payments"]}


# ---- MUT-I-01 (failed_payments.py:229): same-cart order follows an intent's FIRST attempt -------------------------

def test_mut_i_01_the_intent_that_started_first_keeps_observed_even_when_it_ended_last(client, tmp_path, monkeypatch):
    """Intent A (CAT-TREE at $120) starts 6 days ago and has a later attempt 3.5 days ago; intent B (CAT-TREE on sale,
    $110, another items key) has one attempt 5 days ago. Sorted by first attempt, A comes first: A keeps OBSERVED
    and B is ESTIMATED "may be the same cart as" A. Sorting by LAST attempt would swap the classes."""
    orders = [order(3, lines=CT, status="PENDING", created=d(3.5)),
              order(2, lines=CT_SALE, status="AUTHORIZED", created=d(5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(6))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    recs = by_id(snap)
    assert recs["shopify-order-5001"]["items_key"] == recs["shopify-order-5003"]["items_key"]
    assert recs["shopify-order-5001"]["items_key"] != recs["shopify-order-5002"]["items_key"]
    assert recs["shopify-order-5001"]["sku_keys"] == recs["shopify-order-5002"]["sku_keys"]
    assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured"),
                                 ("shopify-order-5002", "lowered", "fp_auth_maybe_same_cart")]
    b = next(f for f in findings if f["entity_id"] == "shopify-order-5002")
    assert "May be the same cart as shopify-order-5001 (shares an item)." in b["cause_description"]
    a = next(f for f in findings if f["entity_id"] == "shopify-order-5001")
    assert "same cart" not in a["cause_description"]
    assert no_figure_in(row)


@pytest.mark.parametrize("max_age", [7, 30])
def test_mut_i_02_equivalent_the_widest_figured_gap_is_still_inside_the_window(client, tmp_path, monkeypatch,
                                                                                max_age):
    """MUT-I-02 is equivalent (module docstring). This pins the reason: the oldest and the youngest capturable
    authorizations (age max_age exactly, age authorized_min_age_days exactly) sharing a sku are still marked as
    one cart, so no pair of figured intents can be exactly `window` apart."""
    rules = {"authorized_min_age_days": 1, "authorized_observed_max_age_days": max_age}
    orders = [order(2, lines=CT_SALE, status="AUTHORIZED", created=d(1)),
              order(1, lines=CT, status="AUTHORIZED", created=d(max_age))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders, rules=rules)
    assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured"),
                                 ("shopify-order-5002", "lowered", "fp_auth_maybe_same_cart")]
    gap = (max_age - 1)
    assert gap < fp.intent_window(fp.FailedPaymentRules(**rules)).days


# ---- MUT-I-03 / MUT-I-04 (failed_payments.py:254, :283): cause texts are pinned --------------------------------

def test_mut_i_03_one_uncaptured_authorization_reads_as_one_not_as_possibly_different_customers(client, tmp_path,
                                                                                                monkeypatch):
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    (f,) = findings
    assert f["cause_description"] == (
        f"Payment authorized but never captured (placed 2026-10-19 12:00 UTC, 5 days before the store read); "
        f"{NO_REORDER}. "
        "An authorization lapses after a period the payment provider sets; capturing it before then collects the "
        "payment. No amount is claimed: no money has moved.")
    assert no_figure_in(row)


def test_mut_i_03_one_authorization_among_other_attempts_names_them_but_counts_no_authorizations(client, tmp_path,
                                                                                                  monkeypatch):
    orders = [order(2, lines=CT, status="PENDING", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                        created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    (f,) = findings
    assert f["entity_id"] == "shopify-order-5001"
    assert f["cause_description"].endswith(
        "no money has moved. Also unpaid, with the same items: 5002.")
    assert "uncaptured authorizations" not in f["cause_description"]


@pytest.mark.parametrize("status,days,start,end,method", [
    ("PENDING", 8, "Order still waiting for payment (placed 2026-10-16 12:00 UTC, 8 days before the store read); ",
     "No recoverable amount is claimed.", "fp_pending_unpaid"),
    ("PARTIALLY_PAID", 8, "Order only partly paid (placed 2026-10-16 12:00 UTC, 8 days before the store read); the "
                          "balance "
     "was never collected and ", "The balance is not read from the store, so no amount is claimed.",
     "fp_partial_balance"),
    ("EXPIRED", 8, "Payment authorization expired without being captured (placed 2026-10-16 12:00 UTC, 8 days "
                   "before the "
     "store read); the order was not cancelled and ", "No recoverable amount is claimed.", "fp_auth_expired"),
    ("VOIDED", 8, "Payment authorization voided on an order that was not cancelled (placed 2026-10-16 12:00 UTC, 8 "
                  "days "
     "before the store read); ", "A void is often deliberate, so this needs a look before any action. No "
     "recoverable amount is claimed.", "fp_auth_voided"),
])
def test_mut_i_04_each_unpaid_state_has_its_own_cause_text(client, tmp_path, monkeypatch, status, days, start, end,
                                                            method):
    orders = [order(1, lines=CT, status=status, created=d(days))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    (f,) = findings
    assert f["cause_description"] == f"{start}{NO_REORDER}. {end}"
    assert (kind(f), f["methodology_id"]) == ("none", method)
    assert f["cause_certainty"] == ("uncertain" if status == "VOIDED" else "named")
    assert no_figure_in(row) and row["findings_without_figure"] == 1


# ---- MUT-I-05 / MUT-I-06 (failed_payments.py:326, :327): the cause-length limit, through the detect route -------

KA, KB, SKU = "a" * 24, "b" * 24, "c" * 24
BIG = "999999999999999.99"


def _long_intent(*, earlier_id_len: int, n_open: int = 3, n_done: int = 4) -> list[dict]:
    """Hand-built records (as a snapshot carries them) for the longest cause the check can write: intent A (one
    capturable authorization, sku S) starts first; intent B (sku S, other items) has a capturable authorization at
    MAX_MONEY (the representative), ``n_open`` smaller open authorizations, ``n_done`` authorizations completed by a
    paid order, and two newer pending attempts with 64-character ids (the two ids the long form names). The length
    of A's id tunes the long form to an exact character count. Ten attempts: the most a group holds (round 2)."""
    t0 = NOW - timedelta(days=5)

    def rec(oid: str, at: datetime, status: str = "authorized", amount: str | None = "1.00", key: str = KB,
            **extra: Any) -> dict:
        r = {"order_id": oid, "placed_at": at.isoformat(), "financial_status": status,
             "amount_basis": "exact" if amount else "edited", "items_key": key, "sku_keys": [SKU], **extra}
        if amount:
            r["merchandise_net_usd"] = amount
        return r

    recs = [rec("A" + "0" * (earlier_id_len - 1), NOW - timedelta(days=6), amount="10.00", key=KA),
            rec("rep", t0, amount=BIG)]
    for k in range(1, n_open + n_done + 1):
        at = t0 - timedelta(minutes=k)
        extra = ({"intent_role": "completed_by_paid", "same_items_paid_at": (at + timedelta(hours=1)).isoformat()}
                 if k > n_open else {})
        recs.append(rec(f"x{k}", at, **extra))
    recs.append(rec("N" + "1" * 63, t0 + timedelta(hours=2), status="pending", amount=None))
    recs.append(rec("M" + "2" * 63, t0 + timedelta(hours=1), status="pending", amount=None))
    return recs


def _detect(client: TestClient, payments: list[dict]) -> list[dict]:
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": payments}, headers=AUTH)
    assert r.status_code == 200, r.text[:2000]
    return r.json()["findings"]


def _limit_at_the_long_form(client, monkeypatch, less: int) -> None:
    """Without the amounts the longest cause is under the schema's limit, so the check's own limit is set to the long
    form's length less ``less`` characters: the rule under test is the comparison."""
    (f,) = [f for f in _detect(client, _long_intent(earlier_id_len=64)) if f["entity_id"] == "rep"]
    assert len(f["cause_description"]) < CAUSE_DESCRIPTION_MAX_CHARS and "N111" in f["cause_description"]
    monkeypatch.setattr(fp, "CAUSE_DESCRIPTION_MAX_CHARS", len(f["cause_description"]) - less)


def test_mut_i_05_a_cause_of_exactly_the_limit_keeps_the_long_form_with_the_order_ids(client, monkeypatch):
    _limit_at_the_long_form(client, monkeypatch, 0)
    findings = _detect(client, _long_intent(earlier_id_len=64))
    (f,) = [f for f in findings if f["entity_id"] == "rep"]
    text = f["cause_description"]
    assert len(text) == fp.CAUSE_DESCRIPTION_MAX_CHARS
    assert f"Also unpaid, with the same items: N{'1' * 63}, M{'2' * 63}, x1, x2, x3." in text
    assert f"May be the same cart as A{'0' * 63} (shares an item)." in text
    assert ("4 uncaptured authorizations, possibly different customers (no customer is read); reported "
            "as one purchase.") in text
    assert "A paid order of the same items completed 4 attempt(s) of this purchase" in text
    assert (kind(f), f["methodology_id"]) == ("lowered", "fp_auth_maybe_paid")
    _check(findings)


def test_mut_i_06_one_character_over_the_limit_gives_the_short_form_with_counts_only(client, monkeypatch):
    _limit_at_the_long_form(client, monkeypatch, 1)
    findings = _detect(client, _long_intent(earlier_id_len=64))
    (f,) = [f for f in findings if f["entity_id"] == "rep"]
    text = f["cause_description"]
    assert len(text) < fp.CAUSE_DESCRIPTION_MAX_CHARS
    assert " Also unpaid, with the same items: 5 orders." in text
    assert "May be the same cart as an earlier purchase (shares an item)." in text
    assert "N111" not in text and "M222" not in text and "A000" not in text and "x1" not in text
    assert "; reported as one purchase." in text
    _check(findings)


# ---- MUT-I-07 (payments.py:69): a zero-quantity line never hides the lines after it --------------------------

def test_mut_i_07_lines_after_a_zero_quantity_line_stay_in_the_signature(client, tmp_path, monkeypatch):
    zero_first = [{"sku": "GIFT-WRAP", "quantity": 0, "originalUnitPriceSet": money("3.00")}, *CT]
    orders = [order(2, lines=CT, status="PAID", created=d(4)),
              order(1, lines=zero_first, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    (rec,) = snap["payments"]
    assert rec["order_id"] == "shopify-order-5001" and rec["items_key"] is not None and len(rec["sku_keys"]) == 1
    assert rec["intent_role"] == "completed_by_paid" and rec["same_items_paid_at"] is not None
    assert findings == [] and row["findings"] == 0


def test_mut_i_07_a_zero_quantity_line_on_the_paid_order_does_not_change_its_items(client, tmp_path, monkeypatch):
    zero_first = [{"sku": "GIFT-WRAP", "quantity": 0, "originalUnitPriceSet": money("3.00")}, *CT]
    orders = [order(2, lines=zero_first, status="PAID", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert snap["payments"][0]["intent_role"] == "completed_by_paid"
    assert findings == []


# ---- MUT-I-08 (payments.py:89): an unreadable refunded total names why, never breaks the read ---------------

@pytest.mark.parametrize("refunded", [money("0.001"), money("0.00", "EUR")], ids=["sub-cent", "non-usd"])
def test_mut_i_08_an_unreadable_refunded_total_gives_no_figure_and_the_read_succeeds(client, tmp_path, monkeypatch,
                                                                                     refunded):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(5), extra={"totalRefundedSet": refunded}),
              order(1, lines=CT_SALE, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    recs = by_id(snap)
    assert recs["shopify-order-5002"]["amount_basis"] == "money_format"
    assert recs["shopify-order-5002"]["merchandise_net_usd"] is None
    assert snap["coverage"]["payments"]["without_exact_amount"] == 1
    assert ("shopify-order-5002", "none", "fp_auth_no_exact_amount") in summary(findings)
    assert ("shopify-order-5001", "open", "fp_auth_uncaptured") in summary(findings)


# ---- MUT-I-10 (payments.py:138): attempts at the same instant -----------------------------------------------

@pytest.mark.parametrize("reverse", [False, True], ids=["read-order", "reversed"])
def test_mut_i_10_two_attempts_at_the_same_instant_one_paid_order_matches_the_higher_id(client, tmp_path,
                                                                                       monkeypatch, reverse):
    """Two authorizations of the same items created at the same second, then one paid order: the tie falls back to
    the order id (numeric first: 99999 before 100000), so the paid order completes 100000 whatever the read order,
    and 99999 is reported with an ESTIMATED figure (a paid order completed another attempt)."""
    same = d(5)
    orders = [order(1, lines=CT, status="AUTHORIZED", created=same, extra={"legacyResourceId": "99999"}),
              order(2, lines=CT, status="AUTHORIZED", created=same, extra={"legacyResourceId": "100000"}),
              order(3, lines=CT, status="PAID", created=d(4))]
    if reverse:
        orders.reverse()
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    recs = by_id(snap)
    assert recs["shopify-order-100000"]["intent_role"] == "completed_by_paid"
    assert recs["shopify-order-99999"]["intent_role"] == "open"
    assert summary(findings) == [("shopify-order-99999", "lowered", "fp_auth_maybe_paid")]


def test_mut_i_10_two_paid_orders_at_the_same_instant_complete_two_attempts(client, tmp_path, monkeypatch):
    same = d(3)
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(6)), order(2, lines=CT, status="AUTHORIZED",
                                                                           created=d(5)),
              order(3, lines=CT, status="PAID", created=same), order(4, lines=CT, status="PAID", created=same)]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert {p["order_id"]: p["intent_role"] for p in snap["payments"]} == {
        "shopify-order-5001": "completed_by_paid", "shopify-order-5002": "completed_by_paid"}
    assert findings == []


# ---- MUT-I-11 (payments.py:159): test, cancelled and duplicate paid orders complete nothing -----------------

@pytest.mark.parametrize("paid", [
    [order(3, lines=CT, status="PAID", created=d(4), test=True)],
    [order(3, lines=CT, status="PAID", created=d(4), cancelled=True)],
    [order(3, lines=CT, status="REFUNDED", created=d(4), refunded="120.00"),
     order(3, lines=CT, status="PAID", created=d(4))],
], ids=["test-order", "cancelled", "duplicate-read"])
def test_mut_i_11_a_test_cancelled_or_duplicate_paid_order_completes_no_attempt(client, tmp_path, monkeypatch, paid,
                                                                              request):
    orders = [*paid, order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    (rec,) = snap["payments"]
    if request.node.callspec.id == "duplicate-read":
        # orders-read fix 1 (Dec 11 2026, int7 rt-gremlin F2): the two copies of 5003 disagree (REFUNDED, then PAID),
        # so 5003 is CONFLICTED: no figure from either copy, and its PAID copy may still complete the attempt (it only
        # lowers). "The first copy decides" is gone: an OBSERVED figure here could come from the stale copy.
        assert snap["coverage"]["payments"]["left_out"] == {"order_copies_conflict": 1}
        assert rec["intent_role"] == "completed_by_paid" and findings == []
        return
    assert rec["intent_role"] == "open" and rec["same_items_paid_at"] is None
    if request.node.callspec.id == "cancelled":
        # Dec 11 2026, Andre-approved Q-I7: a cancelled order Shopify still marks PAID completes nothing (MUT-I-11 still
        # killed) but counts as money moved, so the sharing authorization is ESTIMATED, never OBSERVED.
        assert summary(findings) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
        assert no_figure_in(row)
    else:
        assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured")]
        assert no_figure_in(row)


# ---- MUT-I-12 / MUT-I-13 (payments.py:183): the window is measured from the attempt that is matched ----------

def test_mut_i_12_13_two_unmatched_attempts_the_paid_order_completes_the_newest_within_the_window(client, tmp_path,
                                                                                                  monkeypatch):
    """5001 (8 days before the paid order) and 5002 (1 day before it), same items; one paid order 4 days ago.
    It completes 5002, the nearest before it and inside 7 days, even though 5001 is outside the window."""
    orders = [order(3, lines=CT, status="PAID", created=d(4)), order(2, lines=CT, status="AUTHORIZED", created=d(5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(12))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    recs = by_id(snap)
    assert recs["shopify-order-5002"]["intent_role"] == "completed_by_paid"
    assert recs["shopify-order-5002"]["same_items_paid_at"] == d(4).isoformat().replace("+00:00", "Z")
    assert recs["shopify-order-5001"]["intent_role"] == "open"
    # 5001 is 12 days old: past the 7-day OBSERVED bound, reported without a figure, naming the completed attempt
    assert summary(findings) == [("shopify-order-5001", "none", "fp_auth_likely_lapsed")]
    assert "completed 1 other attempt(s)" in findings[0]["cause_description"]


def _attempt_nodes(rng: random.Random, n: int) -> list[dict]:
    statuses = ["AUTHORIZED", "PENDING", "EXPIRED", "PAID", "PAID", "PARTIALLY_REFUNDED"]
    out = []
    for k in range(1, n + 1):
        # AEGIS r3 F3: 719 / 720 / 721 hours are the edges of the read's 30-day match window (167-169: the 7-day one)
        hours = rng.choice([0, 0, 12, 24, 36, 48, 96, 160, 167, 168, 169, 200, 300, 719, 720, 721])
        lines = CT if rng.random() < 0.8 else CT_SALE
        out.append(order(k, lines=lines, status=rng.choice(statuses), created=d(14) + timedelta(hours=hours)))
    return out


def _reference_matches(nodes: list[dict], days: int = 30) -> dict[str, str]:
    """The spec of _match_paid, written independently: in time order (a paid order before an attempt at the same
    instant; ties by numeric order id), each paid order completes the newest still-unmatched attempt of the same
    items created strictly before it, if that attempt is at most ``days`` older; otherwise nothing. AEGIS r3 F3: the
    store read matches within 30 days (the widest grouping window; it was 7), so the reference's default is 30."""
    def at(n: dict) -> datetime:
        return datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00"))

    def sig(n: dict) -> str:
        return n["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["amount"]

    def key(n: dict) -> tuple[int, str]:
        return len(n["legacyResourceId"]), n["legacyResourceId"]

    paid = sorted((n for n in nodes if n["displayFinancialStatus"] in ("PAID", "PARTIALLY_REFUNDED")),
                  key=lambda n: (at(n), key(n)))
    attempts = [n for n in nodes if n["displayFinancialStatus"] not in ("PAID", "PARTIALLY_REFUNDED")]
    matched: dict[str, str] = {}
    for p in paid:
        before = [a for a in attempts if sig(a) == sig(p) and at(a) < at(p) and a["legacyResourceId"] not in matched]
        if not before:
            continue
        newest = max(before, key=lambda a: (at(a), key(a)))
        if at(p) - at(newest) <= timedelta(days=days):
            matched[newest["legacyResourceId"]] = p["createdAt"]
    return matched


def test_mut_i_12_13_paid_matching_agrees_with_an_independent_reference_on_random_stores():
    """Seeded random stores (ties at the same instant, window edges at 167/168/169 hours) through the connector's
    translate_payments, compared with the reference above. Kills the window-from-the-oldest mutant and any
    tie-order or one-to-one regression in _match_paid."""
    rng = random.Random(20261209)
    for case in range(300):
        nodes = _attempt_nodes(rng, rng.randint(2, 9))
        records, _ = translate_payments([m.OrderNode.model_validate_json(json.dumps(n)) for n in nodes])
        got = {r.order_id.removeprefix("shopify-order-"): r.same_items_paid_at.isoformat().replace("+00:00", "Z")
               for r in records if r.same_items_paid_at is not None}
        assert got == _reference_matches(nodes), (case, [(n["legacyResourceId"], n["displayFinancialStatus"],
                                                          n["createdAt"]) for n in nodes])


# ---- MUT-I-14 (payments.py:216): a duplicate in the read never stops the rest of the read ------------------

def test_mut_i_14_orders_after_a_duplicate_are_still_read(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(5)),
              order(2, lines=CT_SALE, status="PENDING", created=d(9)),
              order(3, lines=[{"sku": "BED", "quantity": 1, "originalUnitPriceSet": money("40.00")}],
                    status="AUTHORIZED", created=d(4))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert sorted(by_id(snap)) == ["shopify-order-5001", "shopify-order-5002", "shopify-order-5003"]
    assert snap["coverage"]["payments"]["left_out"] == {"duplicate_in_read": 1}
    assert snap["coverage"]["payments"]["orders_checked"] == 3
    assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured"),
                                 ("shopify-order-5002", "none", "fp_pending_unpaid"),
                                 ("shopify-order-5003", "open", "fp_auth_uncaptured")]
    assert no_figure_in(row)


def test_the_report_row_counts_every_open_authorization_and_adds_no_money(client, tmp_path, monkeypatch):
    """Guard for the tests above: the report counts them all and shows no figure for any."""
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5)),
              order(3, lines=[{"sku": "BED", "quantity": 1, "originalUnitPriceSet": money("40.05")}],
                    status="AUTHORIZED", created=d(4))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert [kind(f) for f in findings] == ["open", "open"]
    assert no_figure_in(row) and row["findings"] == row["findings_without_figure"] == 2


def test_shopifys_own_order_numbers_always_fit_so_every_order_of_a_group_is_named(client):
    """H1: the short form names nobody, so it must never be reached with real ids (up to 20 digits)."""
    recs = _long_intent(earlier_id_len=64, n_open=7, n_done=0)
    for k, r in enumerate(recs):
        r["order_id"] = f"shopify-order-{9 * 10**19 + k}"
        r["customer_compared"] = True
    findings = _detect(client, recs)
    text = max((f["cause_description"] for f in findings), key=len)
    assert len(re.findall(r"9[0-9]{19}", text)) == 10      # 9 more, and A
    assert len(text) < fp.CAUSE_DESCRIPTION_MAX_CHARS
    _check(findings)
