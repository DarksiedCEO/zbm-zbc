"""Lane I, AEGIS data-finder round 3 (gate FAIL on 09284a8; 3-round cap, one more fix round approved by Andre on
Dec 9 2026 with the recommended rulings). Regression tests for the round-3 cases of probes p9 and p12 in
/home/claude/aegis/lane-i-09284a8/aegis-data/probes, through the real path: fake Shopify -> POST /stores/sync ->
POST /stores/snapshot -> POST /agents/failed-payments/detect -> rr_report.build_report / render_markdown.
Fake orders only, no network, no customer identity (Order.customer is never read).

Rules under test (docs/rr/failed-payments.md "Purchase intents", round 3):
- F2 (Andre's ruling): an order in which money moved (PAID, PARTIALLY_REFUNDED, PARTIALLY_PAID) that may share an item
  with an attempt inside the grouping window, before or after it, makes that attempt's figure ESTIMATED
  (fp_auth_maybe_paid); it never completes the attempt, and never hides it;
- F1: a line without a sku is an item that cannot be compared, so it may be any item: two purchases with a figure
  where either holds one are never both OBSERVED;
- F3: a paid order of the same items completes an attempt only inside the request's grouping window (the window that
  groups attempts, which follows the age limit); the read matches within the widest window, 30 days;
- the report discloses how many attempts a paid order was matched to (no customer is read: some may be other
  customers' orders).
Every expected value below is derived by hand in the comment next to it (default rules: authorized_min_age_days 3,
authorized_observed_max_age_days 7, grouping window max(7, 7) = 7 days, all inclusive).
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import NOW, money, order
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.payments import PAID_MATCH_WINDOW_DAYS, translate_payments
from test_failed_payments_aegis_r2 import CT, CT_SALE, CT_TOY, d, run, summary
from zbm_schema.payments import (MAX_INTENT_WINDOW_DAYS, UNKNOWN_ITEM_KEY, FailedPaymentRules, PaymentState, item_key,
                                 may_share_an_item)

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
MAYBE_PAID = "may already be paid for; check before capturing"


def line(sku: str, price: str, qty: int = 1) -> dict:
    return {"sku": sku, "quantity": qty, "originalUnitPriceSet": money(price)}


def methods(findings: list) -> dict[str, str]:
    return {f["entity_id"]: f["methodology_id"] for f in findings}


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


# ---- F1 (HIGH): lines without a sku never give two OBSERVED figures for one purchase -------------------------------

def test_f1_a1_retry_at_a_sale_price_without_skus_is_one_observed_figure(client, tmp_path, monkeypatch):
    # p9 A1: two exact authorizations, one line each with no sku, $120 (5 days) then $110 (4 days). Different items
    # keys (the price differs), so two intents, both capturable; both hold the no-sku key, so the later one may be the
    # same cart: 5001 OBSERVED $120, 5002 ESTIMATED $110 (09284a8: both OBSERVED, $230).
    orders = [order(2, lines=[line("", "110.00")], status="AUTHORIZED", created=d(4)),
              order(1, lines=[line("", "120.00")], status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "ESTIMATED", "110.00")]
    assert methods(findings)["shopify-order-5002"] == "fp_auth_maybe_same_cart"
    assert row["observed_usd_in_window"] == "120.00" and row["estimated_usd_in_window"] == "110.00"
    assert all(p["sku_keys"] == [UNKNOWN_ITEM_KEY] for p in snap["payments"])


def test_f1_a1b_control_with_skus_gives_the_same_classes(client, tmp_path, monkeypatch):
    # p9 A1b (control): the same case with sku CAT-TREE: OBSERVED $120 + ESTIMATED $110 (unchanged from 09284a8).
    orders = [order(2, lines=CT_SALE, status="AUTHORIZED", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "ESTIMATED", "110.00")]


def test_f1_a2_retry_that_added_an_item_without_skus_is_one_observed_figure(client, tmp_path, monkeypatch):
    # p9 A2: $120 (5 days), then $120 + $5 (4 days), no skus: 5001 OBSERVED $120, 5002 ESTIMATED $125 (was $245 OBS).
    orders = [order(2, lines=[line("", "120.00"), line("", "5.00")], status="AUTHORIZED", created=d(4)),
              order(1, lines=[line("", "120.00")], status="AUTHORIZED", created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "ESTIMATED", "125.00")]
    assert row["observed_usd_in_window"] == "120.00"


def test_f1_an_item_without_a_sku_may_be_any_item(client, tmp_path, monkeypatch):
    # A cart with a no-sku line (4 days) after a cart of sku CAT-TREE only (5 days): the no-sku item may be the cat
    # tree, so the later figure is ESTIMATED. And the other way round (the earlier cart holds the no-sku line).
    for k, (early, late) in enumerate([(CT, [line("", "120.00")]), ([line("", "120.00")], CT)]):
        orders = [order(2, lines=late, status="AUTHORIZED", created=d(4)),
                  order(1, lines=early, status="AUTHORIZED", created=d(5))]
        _, findings, _ = run(client, tmp_path / str(k), monkeypatch, orders)
        assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                     ("shopify-order-5002", "ESTIMATED", "120.00")], k
        later = next(f for f in findings if f["entity_id"] == "shopify-order-5002")
        assert "May be the same cart as shopify-order-5001" in later["cause_description"], k


def test_f1_no_sku_key_is_the_empty_sku_hash_and_a_wildcard():
    assert UNKNOWN_ITEM_KEY == item_key("fp-sku-v1", "")
    a, b = item_key("fp-sku-v1", "A"), item_key("fp-sku-v1", "B")
    assert may_share_an_item([a], [a]) and not may_share_an_item([a], [b])
    assert may_share_an_item([UNKNOWN_ITEM_KEY], [b]) and may_share_an_item([a], [UNKNOWN_ITEM_KEY])
    assert not may_share_an_item([UNKNOWN_ITEM_KEY], []) and not may_share_an_item([], [])


# ---- F2 (HIGH): a paid order sharing an item inside the window lowers the class -------------------------------------

def test_f2_a4_paid_reorder_at_a_sale_price_makes_the_original_estimated(client, tmp_path, monkeypatch):
    # p9 A4: AUTHORIZED $120 (5 days), then PAID $110 of the same sku (4 days). Different items (price), so no
    # completion; PAID shares CAT-TREE 1 day after (<= 7): ESTIMATED $120 fp_auth_maybe_paid (was OBSERVED $120).
    orders = [order(2, lines=CT_SALE, status="PAID", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00")]
    (f,) = findings
    assert f["methodology_id"] == "fp_auth_maybe_paid" and MAYBE_PAID in f["cause_description"]
    assert (f["recoverable_value"]["classification"], f["recoverable_value"]["confidence"]) == ("attributed", "low")
    assert row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] == "120.00"
    rec = snap["payments"][0]
    assert rec["intent_role"] == "open" and rec["same_items_paid_at"] is None
    assert rec["shared_item_paid_at"] == d(4).isoformat().replace("+00:00", "Z")


def test_f2_a4b_control_exact_paid_reorder_completes_and_is_disclosed(client, tmp_path, monkeypatch):
    # p9 A4b (control): PAID $120 of the same items 1 day later completes 5001 (no finding); the report says so.
    orders = [order(2, lines=CT, status="PAID", created=d(4)), order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert findings == [] and snap["coverage"]["payments"]["matched_to_paid"] == {"authorized": 1}
    assert "1 of these orders (1 authorized) had a later paid order of the same items matched to them" in \
        row["markdown"]
    assert "up to 1 uncaptured authorization among them may still be capturable." in row["markdown"]


def test_f2_a5_paid_reorder_that_dropped_an_item_makes_the_original_estimated(client, tmp_path, monkeypatch):
    # p9 A5: AUTHORIZED cat tree + toy $125 (5 days), PAID cat tree $120 (4 days): not the same items; shares
    # CAT-TREE 1 day after: ESTIMATED $125 (was OBSERVED $125: capturing it would charge the cat tree twice).
    orders = [order(2, lines=CT, status="PAID", created=d(4)),
              order(1, lines=CT_TOY, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "125.00")]
    assert methods(findings) == {"shopify-order-5001": "fp_auth_maybe_paid"}


def test_f2_a7_partly_paid_retry_makes_the_authorization_estimated(client, tmp_path, monkeypatch):
    # p9 A7 (review): AUTHORIZED $120 (5 days), PARTIALLY_PAID same items (4 days, not yet due: 4 < 7). One intent;
    # the partly paid order collected money and shares CAT-TREE 1 day after: ESTIMATED $120 (was OBSERVED).
    orders = [order(2, lines=CT, status="PARTIALLY_PAID", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00")]
    recs = {p["order_id"]: p for p in snap["payments"]}
    # A partly paid order is never its own "money moved" order, and 5001 (AUTHORIZED) is not one: 5002 has none.
    assert recs["shopify-order-5002"]["shared_item_paid_at"] is None
    assert recs["shopify-order-5001"]["shared_item_paid_at"] == d(4).isoformat().replace("+00:00", "Z")


def test_f2_paid_order_before_or_after_counts_inside_the_window_only(client, tmp_path, monkeypatch):
    # The window is |paid - attempt| <= 7 days, both sides, inclusive. AUTHORIZED 5001 at 5 days old; a PAID order of
    # another price, same sku, at 5 + 7 = 12 days (7 days before: inside), at 12 days + 1 s (outside), and after:
    # 1 day after (inside). Outside -> OBSERVED $120; inside -> ESTIMATED $120.
    cases = [(d(12), "ESTIMATED"), (d(12) - timedelta(seconds=1), "OBSERVED"), (d(4), "ESTIMATED")]
    for k, (paid_at, cls) in enumerate(cases):
        orders = [order(2, lines=CT_SALE, status="PAID", created=paid_at),
                  order(1, lines=CT, status="AUTHORIZED", created=d(5))]
        _, findings, _ = run(client, tmp_path / str(k), monkeypatch, orders)
        assert summary(findings) == [("shopify-order-5001", cls, "120.00")], (k, paid_at)


def test_f2_what_does_not_count_as_money_moved(client, tmp_path, monkeypatch):
    # A fully REFUNDED, a test PAID order, and a PAID order of another sku, all 1 day after: none is an order in which
    # money moved for this purchase, so 5001 stays OBSERVED $120. (Dec 11 2026, Andre-approved Q-I7: a cancelled order
    # Shopify still marks PAID now counts as money moved, so it was removed from this list; its new behaviour,
    # ESTIMATED fp_auth_maybe_paid, is pinned in test_failed_payments_leak39.py.)
    others = [dict(status="REFUNDED", refunded="110.00", lines=CT_SALE), dict(status="PAID", test=True, lines=CT_SALE),
              dict(status="PAID", lines=[line("BED", "40.00")])]
    for k, kw in enumerate(others):
        orders = [order(2, created=d(4), **kw), order(1, lines=CT, status="AUTHORIZED", created=d(5))]
        snap, findings, _ = run(client, tmp_path / str(k), monkeypatch, orders)
        assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")], kw
        assert snap["payments"][0]["shared_item_paid_at"] is None, kw


def test_f2_a_paid_order_whose_items_cannot_be_read_may_share_any_item(client, tmp_path, monkeypatch):
    # A PAID order whose lines run past one page has no signature: its items cannot be compared, so it may hold the
    # cat tree. 1 day after 5001: ESTIMATED $120. (A non-USD PAID order counts too: money moved, any currency.)
    for k, kw in enumerate([dict(more_lines=True), dict(extra={"currencyCode": "EUR"}, lines=CT_SALE)]):
        orders = [order(2, status="PAID", created=d(4), **kw), order(1, lines=CT, status="AUTHORIZED", created=d(5))]
        _, findings, _ = run(client, tmp_path / str(k), monkeypatch, orders)
        assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00")], kw


def test_f2_a_paid_order_near_any_attempt_of_the_intent_lowers_its_figure(client, tmp_path, monkeypatch):
    # One intent: AUTHORIZED $120 at 7 days (capturable, the figure) and PENDING at 1 day (same items). A PAID $110
    # (same sku, other price) at 0.5 days is 6.5 days after the authorization (inside) - and near the pending one too.
    orders = [order(3, lines=CT_SALE, status="PAID", created=d(0.5)),
              order(2, lines=CT, status="PENDING", created=d(1)),
              order(1, lines=CT, status="AUTHORIZED", created=d(7))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00")]


# ---- F3 (HIGH): the paid match follows the grouping window ----------------------------------------------------------

def test_f3_a6_with_a_30_day_age_limit_a_paid_reorder_10_days_later_completes(client, tmp_path, monkeypatch):
    # p9 A6: authorized_observed_max_age_days 30 -> grouping window 30. AUTHORIZED $120 at 20 days, PAID same items at
    # 10 days (10 days after, <= 30): completed, no finding (09284a8: matched only within 7, so OBSERVED $120).
    orders = [order(2, lines=CT, status="PAID", created=d(10)), order(1, lines=CT, status="AUTHORIZED", created=d(20))]
    rules = {"authorized_observed_max_age_days": 30}
    snap, findings, row = run(client, tmp_path, monkeypatch, orders, rules=rules)
    assert findings == []
    assert snap["payments"][0]["intent_role"] == "completed_by_paid"
    assert snap["payments"][0]["same_items_paid_at"] == d(10).isoformat().replace("+00:00", "Z")
    assert "had a later paid order of the same items matched to them (up to 30 days later)" in row["markdown"]
    # The same snapshot under default rules (window 7): 10 > 7, not completed; 20 days old, past the 7-day OBSERVED
    # bound: one finding without a figure (fp_auth_likely_lapsed), naming nothing paid inside the window.
    _, findings, _ = run(client, tmp_path / "default", monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "UNKNOWN", None)]
    assert methods(findings) == {"shopify-order-5001": "fp_auth_likely_lapsed"}


def test_f3_a6b_control_6_days_later_completes(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="PAID", created=d(14)), order(1, lines=CT, status="AUTHORIZED", created=d(20))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders, rules={"authorized_observed_max_age_days": 30})
    assert findings == []


@pytest.mark.parametrize("max_age", [7, 10, 30])
def test_f3_the_completion_window_is_the_grouping_window_inclusive(client, tmp_path, monkeypatch, max_age):
    # Grouping window w = max(7, max_age) = max_age here. AUTHORIZED $120 exactly max_age days old (capturable,
    # inclusive) and a PAID order of the same items at the read instant, exactly w days after it: completed, no
    # finding. Without the paid order: OBSERVED $120. (Outside the window: the hand-built test below; a paid order
    # created after the read cannot be read.)
    auth = order(1, lines=CT, status="AUTHORIZED", created=d(max_age))
    rules = {"authorized_observed_max_age_days": max_age}
    _, findings, _ = run(client, tmp_path / "paid", monkeypatch, [order(2, lines=CT, status="PAID", created=NOW), auth],
                         rules=rules)
    assert findings == []
    _, findings, _ = run(client, tmp_path / "alone", monkeypatch, [auth], rules=rules)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")]


def test_f3_hand_built_records_use_the_grouping_window_not_the_reorder_window(client):
    # Hand-built record, AUTHORIZED $90 at 20 days, same_items_paid_at 10 days after it, rules: age limit 30 (window 30),
    # reorder_window_days 1. The completion follows the grouping window (10 <= 30): no finding. With the age limit 9
    # (window 9): 10 > 9, not completed; 20 days > 9: UNKNOWN fp_auth_likely_lapsed. reorder_window_days only sets
    # when an EXPIRED / VOIDED order is due.
    rec = {"order_id": "shopify-order-1", "placed_at": d(20).isoformat(), "financial_status": "authorized",
           "amount_basis": "exact", "merchandise_net_usd": "90.00", "same_items_paid_at": d(10).isoformat()}
    for max_age, want in ((30, []), (9, [("shopify-order-1", "UNKNOWN", None)])):
        r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [rec],
                                     "rules": {"authorized_observed_max_age_days": max_age,
                                               "reorder_window_days": 1}}, headers=AUTH)
        assert r.status_code == 200, r.text
        assert summary(r.json()["findings"]) == want, max_age


def test_f3_read_matching_within_30_days_then_the_window_equals_matching_within_the_window():
    """The claim in store_connector.payments._match_paid: keeping the read's 30-day matches whose paid order is within
    w days gives exactly the one-to-one matching made within w, for every w the rules allow (7..30). Checked against
    an independent reference on seeded random stores, gaps at both windows' edges."""
    from test_lane_i_mutation_kills import _reference_matches
    rng = random.Random(20261209 + 3)
    base = NOW - timedelta(days=40)
    statuses = ["AUTHORIZED", "PENDING", "EXPIRED", "PAID", "PAID", "PARTIALLY_REFUNDED"]
    hours = [0, 0, 12, 24, 96, 167, 168, 169, 200, 239, 240, 241, 400, 719, 720, 721, 800]
    assert PAID_MATCH_WINDOW_DAYS == MAX_INTENT_WINDOW_DAYS == 30
    for case in range(250):
        nodes = [order(k, lines=CT if rng.random() < 0.8 else CT_SALE, status=rng.choice(statuses),
                       created=base + timedelta(hours=rng.choice(hours))) for k in range(1, rng.randint(2, 10))]
        records, _ = translate_payments([m.OrderNode.model_validate_json(json.dumps(n)) for n in nodes])
        for w in (7, 8, 10, 15, 29, 30):
            got = {r.order_id.removeprefix("shopify-order-"): r.same_items_paid_at.isoformat().replace("+00:00", "Z")
                   for r in records if r.same_items_paid_at is not None
                   and r.same_items_paid_at - r.placed_at <= timedelta(days=w)}
            assert got == _reference_matches(nodes, w), (case, w)
            # and the check agrees: an attempt is completed exactly when it is in that matching
            window = fp.intent_window(FailedPaymentRules(authorized_observed_max_age_days=w))
            done = {r.order_id.removeprefix("shopify-order-") for r in records if fp._completed(r, window)}
            assert done == set(got), (case, w)


# ---- review items left as they were, pinned so a change is seen ------------------------------------------------------

def test_a8_a9_b3_unchanged(client, tmp_path, monkeypatch):
    # p9 A8: quantity dropped on the retry: one sku, two intents: 5001 OBSERVED $240 (earliest), 5002 ESTIMATED $120.
    orders = [order(2, lines=[line("CAT-TREE", "120.00", 1)], status="AUTHORIZED", created=d(4)),
              order(1, lines=[line("CAT-TREE", "120.00", 2)], status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path / "a8", monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "240.00"),
                                 ("shopify-order-5002", "ESTIMATED", "120.00")]
    # p9 A9: two intents at the same instant sharing a sku: the order id decides; one OBSERVED.
    orders = [order(2, lines=CT_TOY, status="AUTHORIZED", created=d(5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path / "a9", monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "ESTIMATED", "125.00")]
    # p9 B3: two carts sharing only an add-on sku: the later one is ESTIMATED (stated cost of the same-cart rule).
    orders = [order(2, lines=[line("LAMP", "80.00"), line("ROUTE-INS", "2.00")], status="AUTHORIZED", created=d(4)),
              order(1, lines=[line("SOFA", "300.00"), line("ROUTE-INS", "2.00")], status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path / "b3", monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "302.00"),
                                 ("shopify-order-5002", "ESTIMATED", "82.00")]


def test_a3_variant_swap_with_disjoint_skus_is_still_two_observed_figures(client, tmp_path, monkeypatch):
    # p9 A3 (review item, NOT in the approved rulings): a red then a blue cat tree (different skus, nothing shared, no
    # paid order) cannot be told from two customers' carts without a customer id (not read; Q-I4). Both stay
    # OBSERVED ($240). Pinned so that a change to this open item is a decision, not an accident.
    orders = [order(2, lines=[line("CAT-TREE-BLUE", "120.00")], status="AUTHORIZED", created=d(4)),
              order(1, lines=[line("CAT-TREE-RED", "120.00")], status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "OBSERVED", "120.00")]


# ---- disclosure (p12): attempts paid orders may have completed are counted in the report ----------------------------

def test_b1_b2_matched_authorizations_are_disclosed_in_the_report(client, tmp_path, monkeypatch):
    # p9 B2 / p12: three AUTHORIZED $120 (6, 5.5, 5 days) and three PAID $120 same items (4, 3.5, 3 days): each paid
    # order completes the attempt nearest before it -> no finding ($360 of authorizations not reported). The report
    # discloses all three (09284a8: not a word).
    orders = [order(6, lines=CT, status="PAID", created=d(3)), order(5, lines=CT, status="PAID", created=d(3.5)),
              order(4, lines=CT, status="PAID", created=d(4)), order(3, lines=CT, status="AUTHORIZED", created=d(5)),
              order(2, lines=CT, status="AUTHORIZED", created=d(5.5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(6))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert findings == [] and snap["coverage"]["payments"]["matched_to_paid"] == {"authorized": 3}
    md = row["markdown"]
    assert ("- 3 of these orders (3 authorized) had a later paid order of the same items matched to them (up to 30 "
            "days later).") in md
    assert "No customer is read, so a paid order may be another customer's purchase: up to 3 uncaptured " \
           "authorizations among them may still be capturable." in md
    assert md.index("had a later paid order") < md.index("## Checks run")


def test_no_disclosure_line_when_nothing_was_matched(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, _, row = run(client, tmp_path, monkeypatch, orders)
    assert snap["coverage"]["payments"]["matched_to_paid"] == {}
    assert "had a later paid order" not in row["markdown"]


def test_planted_store_discloses_its_matched_attempts(client, tmp_path, monkeypatch):
    # tests/fixtures/failed_payments_planted.json: 5203 EXPIRED (PAID 5302, 2 days), 5207 PARTIALLY_PAID (PAID 5303,
    # 1 day) and 5107 AUTHORIZED (PAID 5304, 10 days: matched at the read, outside the default 7-day window, so still
    # reported) -> 3 matched: 1 authorized, 1 expired, 1 partially paid.
    raw = json.loads((Path(__file__).parent / "fixtures" / "failed_payments_planted.json").read_text())["orders"]
    snap, findings, row = run(client, tmp_path, monkeypatch, raw)
    assert snap["coverage"]["payments"]["matched_to_paid"] == {"authorized": 1, "expired": 1, "partially_paid": 1}
    assert "- 3 of these orders (1 authorized, 1 expired, 1 partially paid) had a later paid order" in row["markdown"]
    assert len(findings) == 6


# ---- property: no OBSERVED figure next to money that moved for a shared item ----------------------------------------

def test_seeded_property_no_observed_figure_with_a_paid_order_sharing_an_item_inside_the_window():
    """Seeded random stores (skus, no-sku lines, paid / partly paid / refunded orders, 1-12 days old), through
    translate_payments -> detect: no OBSERVED figure has an order in which money moved, sharing an item (or with
    unreadable items), within the window of any attempt of its intent; no two OBSERVED figures may share an item."""
    rng = random.Random(20261209 + 37)
    carts = [CT, CT_SALE, CT_TOY, [line("", "120.00")], [line("", "60.00"), line("BED", "40.00")], [line("BED", "40.00")]]
    statuses = ["AUTHORIZED", "AUTHORIZED", "AUTHORIZED", "PENDING", "PARTIALLY_PAID", "PAID", "PAID", "REFUNDED",
                "PARTIALLY_REFUNDED", "EXPIRED"]
    window = fp.intent_window(fp.DEFAULT_RULES)
    for case in range(400):
        nodes = [order(k, lines=rng.choice(carts), status=(st := rng.choice(statuses)),
                       refunded="1.00" if st in ("REFUNDED", "PARTIALLY_REFUNDED") else "0.00",
                       created=d(rng.choice([1, 2, 3, 3.5, 4, 5, 6, 7, 8, 10, 12])))
                 for k in range(1, rng.randint(2, 9))]
        recs, _ = translate_payments([m.OrderNode.model_validate_json(json.dumps(n)) for n in nodes])
        by_id = {r.order_id: r for r in recs}
        moved = [n for n in nodes if n["displayFinancialStatus"] in ("PAID", "PARTIALLY_REFUNDED", "PARTIALLY_PAID")]
        findings = fp.detect(recs, client_id="acme", as_of=NOW)
        observed = [by_id[f.entity_id] for f in findings if f.evidence_class.value == "OBSERVED"]
        for o in observed:
            for p in moved:          # computed here from the raw nodes, independently of the connector's index
                at = datetime.fromisoformat(p["createdAt"].replace("Z", "+00:00"))
                keys = {item_key("fp-sku-v1", li["sku"]) for li in p["lineItems"]["nodes"]}
                assert not (abs(at - o.placed_at) <= window and may_share_an_item(keys, o.sku_keys)), (
                    case, o.order_id, p["legacyResourceId"])
        for i, a in enumerate(observed):
            for b in observed[i + 1:]:
                assert not may_share_an_item(a.sku_keys, b.sku_keys), (case, a.order_id, b.order_id)
            assert a.financial_status == PaymentState.AUTHORIZED
