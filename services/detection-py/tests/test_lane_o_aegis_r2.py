"""Lane O (chargeback-leaks-v1), AEGIS round 2 fixes: regressions for probes q2 and q5, from the real entrypoints.

fake Shopify (httpx.MockTransport, no network) -> POST /stores/sync -> POST /stores/snapshot ->
POST /agents/chargeback-leaks/detect -> rr_report.build_report / render_markdown. Fake data only.

  - q2: the check is covered only if at least one non-test order's dispute list was read. None read: NOT COVERED
    (the report row never says "yes" when nothing was judged); some unreadable: "partly"; none unreadable: covered.
  - q5: a dispute id listed more than once is one dispute, deduplicated BEFORE the per-order caps and before odd
    entries are classified; an odd entry costs only itself, never the valid entries on its order.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
from _chargeback_fixtures import detail, dorder, gid, summary
from store_connector.chargebacks import MAX_DISPUTES_PER_ORDER
from test_lane_o_aegis_r1 import _clean, _row, _scan, _service

UNREADABLE_LISTS: tuple[object, ...] = ("MISSING", None, {"nodes": [summary(9701)]}, "LOST")


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _unreadable(o: dict, raw: object) -> dict:
    if raw == "MISSING":
        del o["disputes"]
    else:
        o["disputes"] = raw
    return o


# ==== q2: covered only if at least one dispute list was read ======================================================

def test_q2_every_dispute_list_unreadable_is_not_covered_and_never_a_yes_row(tmp_path, client, monkeypatch):
    """Probe q2: 4 orders, every dispute list unreadable (one, as an object, names a lost uncontested $100)."""
    o = [_unreadable(dorder(n), raw) for n, raw in zip((1, 2, 3, 4), UNREADABLE_LISTS)]
    svc, fake, _ = _service(tmp_path, {"acme-store": o}, {gid(9701): detail(9701, 3, amount="100.00")})
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    c = s["snap"]["coverage"]["disputes"]
    cov = s["snap"]["coverage"]["agents"]["chargeback-leaks-v1"]
    assert (c["orders_dispute_list_read"], c["orders_dispute_list_unreadable"]) == (0, 4)
    assert fake.dispute_batches == [] and s["findings"] == []
    assert cov["covered"] is False and "no dispute was checked" in cov["why"]
    row = _row(s["report"])
    assert row["covered"] is False
    assert "| Chargebacks and disputes | yes |" not in s["md"]
    assert "| Chargebacks and disputes | NOT COVERED — " in s["md"]
    assert "NOT COVERED: the dispute list of 4 orders could not be read" in s["md"]


@pytest.mark.parametrize("unreadable", [0, 1, 3, 4])
def test_q2_matrix_none_some_all_unreadable(tmp_path, client, monkeypatch, unreadable):
    """4 orders, each with one lost uncontested dispute; ``unreadable`` of them have an unreadable list."""
    o = [dorder(n, disputes=[summary(9700 + n)]) for n in (1, 2, 3, 4)]
    for i in range(unreadable):
        _unreadable(o[i], UNREADABLE_LISTS[i])
    d = {gid(9700 + n): detail(9700 + n, n, amount="100.00") for n in (1, 2, 3, 4)}
    svc, _, _ = _service(tmp_path, {"acme-store": o}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    _clean(s["findings"])
    c = s["snap"]["coverage"]["disputes"]
    cov = s["snap"]["coverage"]["agents"]["chargeback-leaks-v1"]
    row = _row(s["report"])
    assert c["orders_dispute_list_read"] == 4 - unreadable
    assert c.get("orders_dispute_list_unreadable", 0) == unreadable
    assert len(s["findings"]) == 4 - unreadable
    if unreadable == 4:                                  # nothing judged: NOT COVERED, never "yes"
        assert cov["covered"] is False and row["covered"] is False
        assert "| Chargebacks and disputes | yes |" not in s["md"]
    elif unreadable:                                     # some judged: covered, "partly", the rest disclosed
        assert cov["covered"] is True and row["covered"] is True
        assert f"partly: the dispute list of {unreadable} orders could not be read" in cov["why"]
        assert f"NOT COVERED: the dispute list of {unreadable} orders could not be read" in s["md"]
        assert f"| Chargebacks and disputes | yes | {4 - unreadable} |" in s["md"]
    else:                                                # all judged: covered, nothing partial
        assert cov["covered"] is True and "partly" not in cov["why"]
        assert "dispute list of" not in s["md"]
        assert "| Chargebacks and disputes | yes | 4 |" in s["md"]


def test_q2_an_unreadable_list_on_a_test_order_alone_does_not_decide_coverage(tmp_path, client, monkeypatch):
    """Test orders are left out: an unreadable list on one is not counted, and a read non-test list keeps cover."""
    o = [dorder(1, disputes=[summary(9701)]), _unreadable(dorder(2, test=True), None)]
    svc, _, _ = _service(tmp_path, {"acme-store": o}, {gid(9701): detail(9701, 1, amount="100.00")})
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    c = s["snap"]["coverage"]["disputes"]
    assert c["orders_dispute_list_read"] == 1 and "orders_dispute_list_unreadable" not in c
    assert s["snap"]["coverage"]["agents"]["chargeback-leaks-v1"]["covered"] is True


# ==== q5: distinct disputes, deduplicated before the caps =========================================================

def _one_order(tmp_path, client, monkeypatch, entries: list) -> dict:
    d = {gid(9300 + i): detail(9300 + i, 1, amount="100.00") for i in range(1, 30)}
    svc, fake, _ = _service(tmp_path, {"acme-store": [dorder(1, disputes=entries)]}, d)
    monkeypatch.setattr(api, "STORE", svc)
    s = _scan(client)
    _clean(s["findings"])
    s["batches"] = fake.dispute_batches
    return s


def _seen_read_unread_left(s: dict) -> tuple:
    c = s["snap"]["coverage"]["disputes"]
    return c["disputes_seen"], c["disputes_read"], c["unread"], c["left_out"]


def test_q5a_one_id_listed_valid_and_odd_is_one_dispute_read(tmp_path, client, monkeypatch):
    odd_copy = {"id": gid(9301), "initiatedAs": "CHARGEBACK", "status": "lost"}
    s = _one_order(tmp_path, client, monkeypatch, [summary(9301), odd_copy])
    assert _seen_read_unread_left(s) == (1, 1, {}, {"listed_twice_on_order": 1})
    assert [f["recoverable_value"]["amount_usd"] for f in s["findings"]] == ["100.00"]
    s2 = _one_order(tmp_path, client, monkeypatch, [odd_copy, summary(9301)])      # order of the copies: same
    assert _seen_read_unread_left(s2) == (1, 1, {}, {"listed_twice_on_order": 1})


@pytest.mark.parametrize("copies", [21, 51, 120])
def test_q5b_d_repeats_never_push_a_real_dispute_over_a_cap(tmp_path, client, monkeypatch, copies):
    s = _one_order(tmp_path, client, monkeypatch, [summary(9301)] * copies)
    assert _seen_read_unread_left(s) == (1, 1, {}, {"listed_twice_on_order": copies - 1})
    assert s["batches"] == [[gid(9301)]]
    assert [f["recoverable_value"]["amount_usd"] for f in s["findings"]] == ["100.00"]
    assert "found 1 disputes on 1 orders in the window and read 1 of them" in s["md"]


def test_q5c_one_odd_entry_never_makes_the_valid_ones_unread(tmp_path, client, monkeypatch):
    entries = [summary(9300 + i) for i in range(1, MAX_DISPUTES_PER_ORDER + 1)] + [{"bad": 1}]
    s = _one_order(tmp_path, client, monkeypatch, entries)
    assert _seen_read_unread_left(s) == (MAX_DISPUTES_PER_ORDER + 1, MAX_DISPUTES_PER_ORDER,
                                         {"summary_unreadable": 1}, {})
    assert "NOT COVERED: 1 disputes could not be read in full" in s["md"]


def test_q5_more_valid_disputes_than_the_cap_stay_unread_and_odd_ones_keep_their_own_reason(tmp_path, client,
                                                                                            monkeypatch):
    entries = [summary(9300 + i) for i in range(1, MAX_DISPUTES_PER_ORDER + 2)] + [{"bad": 1}]
    s = _one_order(tmp_path, client, monkeypatch, entries)
    assert _seen_read_unread_left(s) == (MAX_DISPUTES_PER_ORDER + 2, 0,
                                         {"summary_unreadable": 1, "too_many_on_order": MAX_DISPUTES_PER_ORDER + 1},
                                         {})
    assert s["batches"] == [] and s["findings"] == []


def test_q5_two_odd_copies_of_one_id_are_one_unread_dispute(tmp_path, client, monkeypatch):
    odd = {"id": gid(9301), "initiatedAs": "CHARGEBACK", "status": "lost"}
    s = _one_order(tmp_path, client, monkeypatch, [odd, odd, {"bad": 1}, {"bad": 1}])
    # the id-less entries cannot be told apart, so each is its own unread dispute (never hidden, never merged)
    assert _seen_read_unread_left(s) == (3, 0, {"summary_unreadable": 3}, {"listed_twice_on_order": 1})
