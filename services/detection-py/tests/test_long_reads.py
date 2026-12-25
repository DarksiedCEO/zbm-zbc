"""Stores of real size (red team round 2, L21): a read goes over as many syncs as it takes, nothing fetched is thrown
away, no order is read twice or lost, and what changed meanwhile is handled. In front of a store that costs what the
real one costs, as far as we know it (_metered_shopify.py); the clock is made up. Fake data only."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

import api
from _metered_shopify import NOW, Desk, Metered, Sale, sales
from _store_fakes import CATALOG_SCOPES, Clock, load_catalog_fixture
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.config import HARD_MAX_ORDERS
from store_connector.progress import FileShelf, shelf_from_env
from store_connector.shopify_client import ShopifySession

NOT_YET = "STORE_READ_NOT_FINISHED"
BIG = {"max_orders": HARD_MAX_ORDERS, "max_cost_points": 400_000}
KEY = bytes(range(32))


def desk(tmp_path, orders, *, budget=None, wait=0.0, folder=None, switches=None, **shop):
    """Steps of 20 s, about 115 orders each, so that few orders make a long read."""
    switches = {"sync_deadline_s": 20.0} | (switches or {})
    if folder is not None:
        switches["shelf"] = FileShelf(str(folder), KEY)
    return Desk(tmp_path, Metered(orders, Clock(), **shop), budget=budget, wait=wait, **switches)


def counted(snap):
    return {q["question"]: q for a in snap["accounts"].values() for q in a}


# ---- the size -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("n", "steps"), [(100, 1), (1_000, 2)])
def test_an_ordinary_store_is_read_with_the_default_settings(tmp_path, n, steps):
    d = desk(tmp_path, sales(n), switches={"sync_deadline_s": 120.0})
    got = d.read()
    assert d.answers == [NOT_YET] * (steps - 1) + ["read"]
    assert got["orders_read"] == n and got["truncated_by"] is None
    # each step may lose the one page that was on its way at the deadline, no more
    assert len(d.shopify.given) - len(set(d.shopify.given)) <= 2 * (steps - 1)
    assert set(d.shopify.given) == {str(5000 + s.n) for s in d.shopify.orders}
    assert d.shopify.throttled == 0
    snap = d.snapshot()
    assert counted(snap)["unpaid_orders"]["read"] == n
    assert len(snap["payments"]) == n // 25


def test_over_a_thousand_orders_are_handed_over_within_the_scans_limits(tmp_path):
    """10,000 are read by ``python tests/_metered_shopify.py``: too slow for every run."""
    n = 1_500
    orders = [replace(s, codes=1) if s.n % 7 == 3 and not s.codes else s for s in sales(n, stacked=100)]
    d = desk(tmp_path, orders, budget=BIG, cheap=True)
    got = d.read()
    assert got["orders_read"] == n and got["truncated_by"] is None and d.answers.count("read") == 1
    assert len(d.shopify.given) - len(set(d.shopify.given)) <= 10 * len(d.answers)
    snap = d.snapshot()
    stacked = counted(snap)["stacked_codes"]
    want = sum(s.state == "PAID" and s.codes == 2 for s in d.shopify.orders)
    paid = sum(s.state == "PAID" for s in d.shopify.orders)
    assert len(snap["orders"]) == want and all(len(o["discounts"]) == 2 for o in snap["orders"])
    assert stacked["read"] == n and stacked["looked_at"] == paid
    assert stacked["kept_back"] == [{"word": "under_two_codes", "n": paid - want}]
    assert len(snap["payments"]) == n // 25
    assert len(d.service.snapshot("acme")) < 7 * 1024 * 1024


def test_the_checks_take_what_a_read_over_a_thousand_orders_hands_over(tmp_path):
    """As orchestrator-go sends it: each check gets its records and its open account, unread."""
    d = desk(tmp_path, sales(1_200, stacked=100), budget=BIG, cheap=True)
    d.read()
    snap = d.snapshot()
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    r = http.post("/agents/discount-misuse/detect", json={
        "client_id": "acme", "orders": snap["orders"], "accounts": snap["accounts"]["discount-misuse-v1"]})
    assert r.status_code == 200, r.text
    (account,) = r.json()["accounts"]
    assert account["found"] == len(r.json()["findings"]) == len(snap["orders"]) == 12
    assert account["read"] == 1_200 and account["looked_at"] == 1_200 - 48
    r = http.post("/agents/failed-payments/detect", json={
        "client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"],
        "accounts": snap["accounts"]["failed-payments-v1"]})
    assert r.status_code == 200, r.text
    (account,) = r.json()["accounts"]
    assert account["read"] == 1_200 and account["found"] + sum(x["n"] for x in account["left_out"]) == 48


@pytest.mark.parametrize("kind", ["stacked", "unpaid"])
def test_more_records_than_a_scan_takes_are_handed_over_in_part_and_told_in_full(tmp_path, kind):
    """The totals are proven in test_many_findings.py."""
    orders = [Sale(s.n, s.created, "PAID" if kind == "stacked" else "PENDING", 2 if kind == "stacked" else 0, 1)
              for s in sales(1_001)]
    d = desk(tmp_path, orders, budget=BIG, cheap=True)
    d.read()
    snap = d.snapshot()
    account = counted(snap)["stacked_codes" if kind == "stacked" else "unpaid_orders"]
    given = snap["orders" if kind == "stacked" else "payments"]
    left = sum(x["n"] for x in account["left_out"])
    assert len(given) == 500 and account["not_listed"]["found"] == 1_001 - 500 - left


@pytest.mark.parametrize(("free", "sizes"), [(None, {2}), (900, {2}), (700, {1}), (450, {1})])
def test_a_shop_whose_points_others_use_too_is_read_with_smaller_pages(tmp_path, free, sizes):
    """A page of two orders must find 862 points free, one of one 431 (and then costs under 40)."""
    d = desk(tmp_path, sales(120), shared=free, switches={"sync_deadline_s": 120.0})
    assert d.read()["orders_read"] == 120
    assert {v["first"] for _, v in d.shopify.asked} == sizes
    assert d.shopify.throttled <= 3 and d.shopify.clock.t - 1_000 < 60


def test_too_few_points_for_one_order_is_still_a_refusal(tmp_path):
    d = desk(tmp_path, sales(5), shared=300, switches={"sync_deadline_s": 120.0})
    assert d.step() is None and d.answers == ["STORE_THROTTLED"]


def test_points_that_are_short_once_are_waited_for_and_only_twice_in_a_row_make_the_page_smaller():
    clock = Clock()
    session = ShopifySession("acme-store", deadline_s=120.0, monotonic=clock.monotonic, sleep=clock.sleep)

    def after(free):
        return session._pace(m.Cost(requestedQueryCost=862.0, actualQueryCost=40.0, throttleStatus=m.ThrottleStatus(
            maximumAvailable=2000.0, currentlyAvailable=free, restoreRate=100.0)), 2, 2)
    assert [after(free) for free in (700.0, 2000.0, 700.0, 700.0)] == [2, 2, 2, 1]
    assert [round(s, 2) for s in clock.sleeps] == [1.62, 1.62]


def test_pages_grow_again_when_the_points_are_back(tmp_path):
    d = desk(tmp_path, sales(200), shared=700, switches={"sync_deadline_s": 120.0},
             events=[(30, lambda s: setattr(s, "shared", None))])
    assert d.read()["orders_read"] == 200
    asked = [v["first"] for _, v in d.shopify.asked]
    assert asked[0] == 1 and asked[-1] == 2


# ---- the read goes on where it stopped ------------------------------------------------------------------------------

def test_the_answer_says_how_far_it_is_and_the_status_too(tmp_path):
    d = desk(tmp_path, sales(200), switches={"catalog_reads_enabled": True}, granted=CATALOG_SCOPES)
    d.register(catalog_reads=True)
    d.restart()
    with pytest.raises(Exception) as e:
        d.service.sync("acme", for_audit=True)
    assert e.value.code == NOT_YET and e.value.http_status == 409
    first = e.value.detail()["progress"]
    assert first["orders_expected"] == 200 and 50 < first["orders_read"] < 200        # already after the first step
    assert 0.25 * (200 - first["orders_read"]) <= first["seconds_left"] <= 60
    open_ = d.service.status("acme")["read_open"]
    assert open_ == {**first, "opened_at": NOW.isoformat(), "steps": 1}
    d.read()
    assert "read_open" not in d.service.status("acme")


def test_a_step_goes_on_after_the_last_page_and_never_at_the_first(tmp_path):
    d = desk(tmp_path, sales(300), budget=BIG)
    d.read()
    assert sum(v["after"] is None for q, v in d.shopify.asked if "updated_at" not in v["q"]) == 1
    assert d.answers.count(NOT_YET) >= 2


def test_steps_of_one_read_cost_one_read_of_the_day_and_an_empty_step_costs_its_own(tmp_path):
    d = desk(tmp_path, sales(420), budget={**BIG, "syncs_per_day": 1})
    d.read()
    assert d.answers.count(NOT_YET) >= 3
    assert d.step() is None and d.answers[-1] == "STORE_BUDGET_EXHAUSTED"

    silent = desk(tmp_path, sales(200), budget={"syncs_per_day": 2})
    silent.step()
    silent.shopify.before = lambda *_: httpx.Response(503)
    assert [silent.step() or silent.answers[-1] for _ in range(3)] == [
        "STORE_UNAVAILABLE", "STORE_UNAVAILABLE", "STORE_BUDGET_EXHAUSTED"]
    silent.shopify.before = None
    assert silent.service.status("acme")["read_open"]["orders_read"] > 50


@pytest.mark.parametrize(("answer", "code"), [(httpx.Response(503), "STORE_UNAVAILABLE"),
                                              (httpx.Response(401), "STORE_AUTH_REFUSED"),
                                              (httpx.Response(200, content=b"<html>"), "STORE_RESPONSE_INVALID")])
def test_a_store_that_fails_in_the_middle_keeps_its_pages(tmp_path, answer, code):
    d = desk(tmp_path, sales(160))
    d.shopify.before = lambda s, q, v: answer if len(s.asked) > 30 else None
    assert d.step() is None and d.answers == [code]
    d.shopify.before = None
    assert d.read()["orders_read"] == 160
    assert len(d.shopify.given) == len(set(d.shopify.given)) == 160


def test_an_answer_that_stays_bad_ends_the_read(tmp_path):
    d = desk(tmp_path, sales(160))
    d.shopify.before = lambda s, q, v: httpx.Response(200, content=b"<html>") if len(s.asked) > 30 else None
    d.step()
    assert d.service.status("acme")["read_open"]
    d.step()
    assert d.answers == ["STORE_RESPONSE_INVALID"] * 2 and "read_open" not in d.service.status("acme")


def test_a_cursor_that_shopify_forgot_goes_on_by_date_and_loses_nothing_at_the_edge(tmp_path):
    """Six orders share each second, so the cut falls inside a second."""
    orders = [Sale(k, (NOW - timedelta(minutes=80 * (k // 6))).replace(microsecond=0)) for k in range(1, 201)]
    d = desk(tmp_path, orders, cursor_life=5.0, wait=60.0)
    got = d.read()
    assert got["orders_read"] == 200 and got["orders_excluded"] == {}
    assert any("created_at:<=" in v["q"] for _, v in d.shopify.asked)
    assert set(d.shopify.given) == {str(5000 + k) for k in range(1, 201)}


def test_the_limits_are_for_the_whole_read(tmp_path):
    d = desk(tmp_path, sales(400), budget={"max_orders": 180})
    got = d.read()
    assert got["orders_read"] == 180 and got["truncated_by"] == "max_orders" and len(d.answers) > 1
    d = desk(tmp_path, sales(400), budget={"max_orders": 5_000, "max_cost_points": 4_000})
    got = d.read()
    assert got["truncated_by"] == "cost_budget" and 4_000 <= got["cost_points"] < 4_100
    assert got["orders_read"] < 400


def big_catalog() -> dict:
    catalog = load_catalog_fixture("clean")
    catalog = {k: catalog[k] for k in ("products", "collections", "menus")}
    one = json.dumps(catalog["products"][0])
    catalog["products"] = [{**json.loads(one), "legacyResourceId": str(9_000_000 + i), "handle": f"thing-{i}"}
                           for i in range(400)]
    for i, p in enumerate(catalog["products"]):
        for k, v in enumerate(p["variants"]["nodes"]):
            v["legacyResourceId"] = str(7_000_000 + 100 * i + k)
    return catalog


def test_the_catalog_of_a_big_store_goes_on_too(tmp_path):
    d = desk(tmp_path, sales(150), catalog=big_catalog(), granted=CATALOG_SCOPES,
             switches={"catalog_reads_enabled": True}, latency=0.31)
    d.register(catalog_reads=True)
    got = d.read()
    assert got["orders_read"] == 150 and len(d.answers) > 1
    assert got["catalog"]["products_read"] == 400 and got["catalog"]["products_truncated_by"] is None


def test_a_forgotten_catalog_cursor_begins_that_list_again_and_keeps_the_orders(tmp_path):
    d = desk(tmp_path, sales(30), catalog=big_catalog(), granted=CATALOG_SCOPES,
             switches={"catalog_reads_enabled": True, "sync_deadline_s": 10.0})
    d.register(catalog_reads=True)
    assert d.step() is None
    forgotten, refused = d.service._shelf.get("acme").parts["products"].cursor, []

    def refuse(shop, query, v):
        if refused or v.get("after") != forgotten:
            return None                          # the list, read again, comes past the same place with a new cursor
        refused.append(1)
        return shop._error(None, 100)
    d.shopify.before = refuse
    read = d.service._shelf.get("acme")
    got = d.step() or d.read()
    assert forgotten and refused and any("forget" in read._load(raw) for raw in read._records)
    ids = [n["legacyResourceId"] for p in read.pages("products") for n in p["nodes"]]
    assert len(ids) == len(set(ids)) == 400
    assert got["catalog"]["products_read"] == 400
    assert len(d.shopify.given) == 30


# ---- what happens to the store meanwhile ----------------------------------------------------------------------------

def test_what_changed_while_we_read_is_looked_at_and_new_orders_are_not_mixed_in(tmp_path):
    events = [(70, lambda s: s.refund(1)), (71, lambda s: s.change(25, state="PAID")),
              (72, lambda s: s.place(Sale(50_000, NOW))), (73, lambda s: s.refund(190))]
    d = desk(tmp_path, sales(200, stacked=1, unpaid=25), events=events, wait=60.0, budget=BIG)
    got = d.read()
    snap = d.snapshot()
    read = {o["order_id"] for o in snap["orders"]}
    assert got["orders_read"] == 202                              # two came with a second copy, 5001 and 5025
    assert counted(snap)["stacked_codes"]["read"] == counted(snap)["unpaid_orders"]["read"] == 200
    assert "shopify-order-5001" not in read                      # read as paid, given back before we were done
    assert "shopify-order-5190" not in read                      # given back before we came to it
    assert "shopify-order-5025" not in {p["order_id"] for p in snap["payments"]}
    assert "shopify-order-55000" not in read
    assert snap["coverage"]["taken_at"] == NOW.isoformat()
    over = snap["coverage"]["window"]["over_time"]
    assert over["changes"] == "all" and over["steps"] == len(d.answers)
    assert over["opened_at"] == NOW.isoformat() < over["changes_looked_at"]


def test_a_change_beyond_the_cut_of_the_read_brings_no_order_in(tmp_path):
    d = desk(tmp_path, sales(400), events=[(35, lambda s: s.refund(300))], budget={"max_orders": 180}, wait=30.0)
    assert d.read()["orders_read"] == 180
    assert "5300" in d.shopify.given and counted(d.snapshot())["stacked_codes"]["read"] == 180


def test_when_the_look_at_changes_is_refused_the_note_says_so(tmp_path):
    d = desk(tmp_path, sales(200))
    d.shopify.before = lambda s, q, v: s._error(None, 100) if "updated_at" in v.get("q", "") else None
    assert d.read()["orders_read"] == 200
    snap = d.snapshot()
    assert snap["coverage"]["window"]["over_time"]["changes"] == "not_seen"
    assert "order_fields_refused" not in snap["coverage"]


def test_a_filter_that_shopify_ignores_is_no_second_whole_read(tmp_path):
    class Deaf(Metered):
        def _found(self, q):
            return super()._found(q.partition(" updated_at")[0])
    d = Desk(tmp_path, Deaf(sales(400), Clock()), budget=BIG, sync_deadline_s=20.0)
    got = d.read()
    assert got["orders_read"] == 400 and got["orders_excluded"].get("duplicate_in_read") is None
    assert len(d.shopify.given) < 400 + 270
    assert d.snapshot()["coverage"]["window"]["over_time"]["changes"] == "part"


def test_the_window_moves_with_what_the_credential_can_see(tmp_path):
    """read_orders sees 60 days back from now, not from when we began: the last hours of the window are gone by then."""
    d = desk(tmp_path, sales(300, days=59.99), wait=1_800.0, budget=BIG)
    d.read()
    window = d.snapshot()["coverage"]["window"]
    end = window["over_time"]["finished_at"]
    assert window["requested_start"] > (NOW - timedelta(days=60)).isoformat()
    assert window["requested_start"][:16] == (d.shopify.now.fromisoformat(end) - timedelta(days=60)).isoformat()[:16]

    all_ = desk(tmp_path, sales(300, days=59.99), wait=1_800.0, budget=BIG,
                granted=("read_all_orders", "read_orders"))
    assert all_.read()["orders_read"] == 300
    assert all_.snapshot()["coverage"]["window"]["requested_start"] == (NOW - timedelta(days=60)).isoformat()


def test_a_read_in_one_step_is_as_it_was(tmp_path):
    d = desk(tmp_path, sales(100))
    d.read()
    assert "over_time" not in d.snapshot()["coverage"]["window"]
    assert not any("updated_at" in v["q"] for _, v in d.shopify.asked)


# ---- whose read it is, and when it goes -----------------------------------------------------------------------------

def test_a_read_belongs_to_its_registration(tmp_path):
    d = desk(tmp_path, sales(200))
    d.step()
    d.register(approval={**d.entry["approval"], "approval_ref": "andre-approval-2"})
    assert "read_open" not in d.service.status("acme")
    d.read()
    assert sum(v["after"] is None for _, v in d.shopify.asked if "updated_at" not in v["q"]) == 2


@pytest.mark.parametrize("pause_h", [0.9, 23.5])
def test_a_read_that_brings_pages_is_never_thrown_away_for_its_age(tmp_path, pause_h):
    """Red team SIP-2: many clients paid at once, so each store waits long for its next step."""
    hours = 1 if pause_h < 1 else 24
    d = desk(tmp_path, sales(700, days=45), budget={"snapshot_max_age_hours": hours}, wait=pause_h * 3600)
    assert d.read()["orders_read"] == 700
    assert len(d.answers) * pause_h > hours                             # it took longer than a snapshot is kept
    firsts = [v for _, v in d.shopify.asked if v["after"] is None and "updated_at" not in v["q"]]
    assert len([v for v in firsts if "created_at:<=" not in v["q"]]) == 1
    assert d.snapshot()["coverage"]["window"]["over_time"]["steps"] == len(d.answers)
    d.shopify.clock.t += (hours - 0.1) * 3600                           # its life begins when it is there
    d.snapshot()
    d.shopify.clock.t += 0.2 * 3600
    with pytest.raises(Exception) as e:
        d.snapshot()
    assert e.value.code == "SNAPSHOT_STALE"


def test_a_read_of_one_step_is_kept_from_the_moment_it_speaks_for(tmp_path):
    d = desk(tmp_path, sales(100), switches={"sync_deadline_s": 120.0}, budget={"snapshot_max_age_hours": 1})
    began = d.shopify.clock.t
    d.read()
    d.shopify.clock.t = began + 3601
    with pytest.raises(Exception):
        d.snapshot()


def test_a_read_that_stands_still_goes(tmp_path):
    """Tries that bring no page do not keep it alive."""
    d = desk(tmp_path, sales(300), budget={"snapshot_max_age_hours": 1, "syncs_per_day": 24})
    d.step()
    d.shopify.before = lambda *_: httpx.Response(503)
    for _ in range(3):
        d.shopify.clock.t += 1300
        d.step()
    assert "read_open" not in d.service.status("acme")


def test_raising_a_limit_does_not_start_the_read_again(tmp_path):
    d = desk(tmp_path, sales(300))
    d.step()
    d.register(budget=BIG)
    assert d.read()["orders_read"] == 300
    assert sum(v["after"] is None for _, v in d.shopify.asked if "updated_at" not in v["q"]) == 1


@pytest.mark.parametrize("how", ["finished", "removed", "too old", "removed and nobody asks"])
def test_the_pages_are_deleted(tmp_path, how):
    folder = tmp_path / "kept"
    d = desk(tmp_path, sales(200), folder=folder)
    d.step()
    assert len(os.listdir(folder)) == 1
    if how == "finished":
        d.read()
    elif how == "too old":
        d.shopify.clock.t += 24 * 3600 + 60
        assert "read_open" not in d.service.status("acme")
    else:
        other = {**d.entry, "client_id": "other", "shop": "other-store"}
        d.folder.joinpath("connections.json").write_text(json.dumps({"version": 1, "connections": [other]}))
        if how == "removed":
            assert d.service.status("acme")["reason"] == "NOT_CONNECTED"
        else:
            with pytest.raises(Exception):
                d.service.sync("other")
    assert os.listdir(folder) == []


# ---- a second life after a restart ----------------------------------------------------------------------------------

def test_a_restart_in_the_middle_loses_nothing(tmp_path):
    folder = tmp_path / "kept"
    d = desk(tmp_path, sales(200), folder=folder)
    d.step()
    kept = d.service.status("acme")["read_open"]["orders_read"]
    d.switches["shelf"] = FileShelf(str(folder), KEY)
    d.restart()
    assert d.service.status("acme")["read_open"]["orders_read"] == kept
    assert d.read()["orders_read"] == 200
    assert len(d.shopify.given) <= 200 + 6


def test_pages_of_two_reads_cannot_be_mixed(tmp_path):
    """The same page, sealed with the same key, does not open in another read's file or in another place of its own."""
    folder = tmp_path / "kept"
    d = desk(tmp_path, sales(200), folder=folder)
    d.step()
    (name,) = os.listdir(folder)
    raw, top = (folder / name).read_bytes(), len(b"rr-read/1\n") + 16
    first = 4 + int.from_bytes(raw[top:top + 4])
    second = 4 + int.from_bytes(raw[top + first:top + first + 4])
    one, two, rest = raw[top:top + first], raw[top + first:top + first + second], raw[top + first + second:]
    for forged in (raw[:top] + one + rest, raw[:top] + one + two + two + rest, raw[:top - 1] + b"x" + raw[top:]):
        (folder / name).write_bytes(forged)
        read = FileShelf(str(folder), KEY).get("acme")
        assert read is None or not read.ids


@pytest.mark.parametrize("harm", ["cut", "changed", "other key", "other client", "emptied"])
def test_a_harmed_file_counts_up_to_its_last_good_page_and_never_beyond(tmp_path, harm):
    folder = tmp_path / "kept"
    d = desk(tmp_path, sales(200), folder=folder)
    d.step()
    kept = d.service.status("acme")["read_open"]["orders_read"]
    (name,) = os.listdir(folder)
    path, key = folder / name, KEY
    raw = path.read_bytes()
    if harm == "cut":
        path.write_bytes(raw[:-7])
    elif harm == "changed":
        half = len(raw) // 2
        path.write_bytes(raw[:half] + bytes([raw[half] ^ 1]) + raw[half + 1:])
    elif harm == "other key":
        key = bytes(32)
    elif harm == "emptied":
        path.write_bytes(b"")
    shelf = FileShelf(str(folder), key)
    if harm == "other client":
        from store_connector.progress import _name
        os.rename(path, folder / _name("other"))
        assert shelf.get("other") is None and os.listdir(folder) == []
        return
    d.switches["shelf"] = shelf
    d.restart()
    again = d.service.status("acme").get("read_open", {"orders_read": 0})["orders_read"]
    assert again < kept and (again > 0) is (harm in ("cut", "changed"))
    d.step()                                                      # what is kept from now on outlives a restart too
    more = d.service._shelf.get("acme")
    if more is not None:
        assert len(FileShelf(str(folder), key).get("acme").ids) == len(more.ids) > again
    assert d.read()["orders_read"] == 200                       # and it goes on, or begins again


def test_a_disk_that_fails_costs_only_the_second_life(tmp_path, monkeypatch):
    folder = tmp_path / "kept"
    d = desk(tmp_path, sales(200), folder=folder)
    real, calls = os.open, []

    def full(path, flags, *a, **kw):
        if str(folder) in str(path) and flags & os.O_APPEND:
            calls.append(path)
            if len(calls) > 20:
                raise OSError(28, "no space")
        return real(path, flags, *a, **kw)
    monkeypatch.setattr(os, "open", full)
    assert d.read()["orders_read"] == 200
    assert os.listdir(folder) == [] and len(calls) == 21


def test_nothing_readable_is_on_the_disk_and_no_customer_id_anywhere(tmp_path):
    folder = tmp_path / "kept"
    person = "gid://shopify/Customer/5550100555"
    orders = [Sale(s.n, s.created, s.state, 2, customer=person) for s in sales(200)]
    d = desk(tmp_path, orders, folder=folder, switches={"payment_customer_matching_enabled": True})
    d.step()
    (name,) = os.listdir(folder)
    raw = (folder / name).read_bytes()
    assert b"SAVE10" not in raw and b"acme" not in raw and (folder / name).stat().st_mode & 0o077 == 0
    read = d.service._shelf.get("acme")
    pages = json.dumps(read.pages("orders"))
    told = "5550100555" in pages                                  # pytest explains long texts for ever
    assert "SAVE10" in pages and not told
    assert len({n["customer"]["id"] for p in read.pages("orders") for n in p["nodes"]}) == 1
    d.read()
    assert d.snapshot()["coverage"]["payments"]["customer_compared"] is True


def test_the_folder_and_the_key_go_together_and_must_be_private(tmp_path):
    key = tmp_path / "key"
    key.write_text("ab" * 32)
    key.chmod(0o600)
    folder = tmp_path / "f"
    both = {"RR_STORE_PROGRESS_DIR": str(folder), "RR_STORE_PROGRESS_KEY_FILE": str(key)}
    assert type(shelf_from_env({})).__name__ == "MemoryShelf"
    assert isinstance(shelf_from_env(both), FileShelf)
    for name in both:
        with pytest.raises(ValueError):
            shelf_from_env({name: both[name]})
    folder.chmod(0o755)
    with pytest.raises(ValueError):
        shelf_from_env(both)
    key.write_text("short-but-readable")
    folder.chmod(0o700)
    with pytest.raises(ValueError):
        shelf_from_env(both)
