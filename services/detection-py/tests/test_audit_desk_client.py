"""audit-py's real clients (``net_detection.py``) against this service's REAL app, signed identity on: every reason, and
each answer the job reads. The answers that audit-py's own tests use (``audit-py/tests/store_programs.py``) are
compared with the real ones here, so they cannot be kinder. Store, ledger and Compliance: the fakes of these tests."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api as shared
import svc_identity
from _counting_shopify import CountingShopify
from _metered_shopify import GOODS
from _report_html_fx import make_scan
from _store_fakes import (
    NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, order, write_connections, write_secret)
from store_connector import reasons
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from test_svc_identity import load_api

AUDIT = Path(__file__).resolve().parents[2] / "audit-py"
sys.path += [str(AUDIT / "src"), str(AUDIT / "tests")]

import store_programs as sp  # noqa: E402
from net_detection import NO, SILENT, WAIT, HttpDetection  # noqa: E402
from plugs import AUDIT_CHECKS, StoreAudit  # noqa: E402
from ports import No, NotYet, Silent  # noqa: E402

BASE = "http://detection.example"
ROUTES = {("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync"), ("POST", "/stores/measure"),
          ("POST", "/revenue-recovery/report")}


RIGHTS = ("read_orders", "read_products", "read_online_store_navigation")
# as an audit needs it: all three checks of the client's report are on
SWITCHES = {"payment_checks_enabled": True, "catalog_reads_enabled": True}
# the reader of big stores (claude/rr-read1000-1-20261224): where its file is, every test below must pass, none may skip
READER = importlib.util.find_spec("store_connector.accounts") is not None


def shop_of(folder, secret, **budget) -> dict:
    return {**conn("shop.1-a", "acme-store", write_secret(folder, secret, TOKEN), **budget), "catalog_reads": True}


def a_shop(orders) -> CountingShopify:
    return CountingShopify(orders=orders, scopes=RIGHTS, catalogs={"acme-store": GOODS})


@pytest.fixture
def api(monkeypatch, tmp_path):
    out = load_api(monkeypatch, "on", {"audit_desk": [{"kid": sp.KID, "key": sp.KEY}],
                                       "orchestrator": [{"kid": "orch-a", "key": "ef" * 32}]})   # no yes without a scan
    connections = write_connections(tmp_path, [shop_of(tmp_path, "t")])
    out.STORE = StoreService(connections_file=connections, ledger=MemoryLedger(), now=lambda: NOW,
                             transport=a_shop([order(1)]).transport, monotonic=Clock().monotonic,
                             sleep=Clock().sleep, compliance=AllowCompliance(), **SWITCHES)
    return out


def real(api, key=sp.KEY, **more):
    return HttpDetection(BASE, sp.KID, key, TestClient(api.app, raise_server_exceptions=False)._transport, **more)


def outcome(fn, *args):
    try:
        return "yes", fn(*args)
    except (No, NotYet, Silent) as e:
        return type(e).__name__, e.code


def shape(body: dict, fields: dict) -> bool:
    return all(isinstance(body[k], t) for k, t in fields.items())


def test_the_job_may_call_these_four_routes_and_no_other():
    """``/stores/measure`` comes with claude/rr-read1000-1-20261224, its place in the list too: an allowed route must
    exist (test_svc_identity.py)."""
    there = {(m, r.path) for r in shared.app.routes for m in getattr(r, "methods", ()) or ()}
    assert svc_identity.ROUTE_ALLOWLIST["audit_desk"] == (
        ROUTES if READER else ROUTES & there) and len(ROUTES - there) <= (0 if READER else 1)


def test_the_reasons_written_down_are_the_real_ones():
    ahead = sp.AHEAD - set(reasons.REASONS)            # empty once the engineer of the big stores is merged
    assert {k: v for k, v in sp.REASONS.items() if k not in ahead} == {k: v[0] for k, v in reasons.REASONS.items()}
    assert set(reasons.REASONS) | ahead == set(WAIT) | NO | SILENT


def test_a_connected_store_is_read(api):
    d, p = real(api), sp.DetectionProgram()
    p.stores["shop.1-a"] = None
    q = HttpDetection(BASE, sp.KID, sp.KEY, p.transport())
    for client in ("shop.1-a", "shop-9"):
        got, want = d.status(client), q.status(client)
        assert shape(got, sp.STATUS_FIELDS) and shape(want, sp.STATUS_FIELDS)
        assert [got[k] for k in ("client_id", "connected", "reason", "kill_switch")] == [
            want[k] for k in ("client_id", "connected", "reason", "kill_switch")]
        assert outcome(d.sync, client)[0] == outcome(q.sync, client)[0]
    got = d.sync("shop.1-a")
    assert got["client_id"] == "shop.1-a" and d.status("shop.1-a")["snapshot_id"] == got["snapshot_id"]


@pytest.mark.parametrize("reason", reasons.REASONS)
def test_every_real_refusal_of_a_read_has_the_written_meaning(api, monkeypatch, reason):
    def refuse(client, **how):
        raise StoreError(reason)

    monkeypatch.setattr(api.STORE, "sync", refuse)
    p = sp.DetectionProgram()
    p.reason = reason
    got = outcome(real(api).sync, "shop.1-a")
    assert got == outcome(HttpDetection(BASE, sp.KID, sp.KEY, p.transport()).sync, "shop.1-a") and got[1] == reason


def test_the_real_kill_switch_a_used_up_day_and_a_stopped_ledger(api, monkeypatch):
    d = real(api)
    for _ in range(4):
        d.sync("shop.1-a")
    assert outcome(d.sync, "shop.1-a") == ("NotYet", "STORE_BUDGET_EXHAUSTED")
    monkeypatch.setattr(api.STORE, "_now", lambda: NOW.replace(day=NOW.day + 1))
    api.STORE._ledger.fail_types = ("rr_store_read_requested",)
    assert outcome(d.sync, "shop.1-a") == ("Silent", "LEDGER_UNAVAILABLE")
    monkeypatch.setattr(api.STORE, "killed", lambda: True)
    assert outcome(d.sync, "shop.1-a") == ("NotYet", "STORE_READS_DISABLED")
    assert d.status("shop.1-a")["connected"] is True


def test_the_report_of_a_real_scan_result(api, tmp_path, monkeypatch):
    scan = make_scan(tmp_path, monkeypatch.setattr)
    raw, client = json.dumps(scan).encode(), scan["client_id"]
    d = real(api)
    page = d.report(client, raw)
    assert page.startswith(b"<!doctype html>") and d.report(client, raw) == page
    assert outcome(d.report, "shop-9", raw) == ("No", "REPORT_REFUSED")
    spoilt = json.dumps({**scan, "ledger_verify": {"valid": False}}).encode()
    assert outcome(d.report, client, spoilt) == ("No", "REPORT_REFUSED")
    assert outcome(d.report, client, b"\xff") == ("No", "REPORT_REFUSED")


def test_a_wrong_key_an_old_clock_and_a_repeated_request_are_refused(api):
    assert outcome(real(api, key="ab" * 32).status, "shop.1-a") == ("Silent", "DETECTION_ANSWERS_401")
    assert outcome(real(api, now=lambda: 1_000_000_000).status, "shop.1-a") == ("Silent", "DETECTION_ANSWERS_401")
    seen = []
    d = real(api)
    d._net._client.event_hooks["request"].append(seen.append)
    assert d.status("shop.1-a")["connected"]
    again = TestClient(api.app).get(seen[0].url.path, headers=dict(seen[0].headers))
    assert again.status_code == 401
    assert hashlib.sha256(sp.KEY.encode()).hexdigest() not in repr(seen) and sp.KEY not in repr(seen[0].headers)


def test_another_route_is_refused_for_this_caller(api):
    d = real(api)
    for path in ("/stores/snapshot", "/agents/discount-misuse/detect"):
        with pytest.raises(Silent, match="DETECTION_ANSWERS_403"):
            d._ask("POST", path, body={"client_id": "shop.1-a"}, limit=5)


needs_measure = pytest.mark.skipif(not READER,
                                   reason="the route comes with claude/rr-read1000-1-20261224")


@needs_measure
def test_the_real_measure_says_what_the_job_reads(api):
    plug = StoreAudit(real(api), None)
    said = real(api).measure("shop.1-a")
    assert set(said["checks"]) == AUDIT_CHECKS and type(said["read_seconds"]) is int
    assert outcome(plug.measure, "shop.1-a") == (
        "yes", {"readable": "yes", "orders": 1, "reason": "", "read_seconds": said["read_seconds"]})
    assert outcome(plug.measure, "shop-9") == ("NotYet", "NOT_CONNECTED")


@needs_measure
@pytest.mark.parametrize("change, want", [
    ({"currency": "EUR"}, ("yes", {"readable": "no", "orders": None, "reason": "STORE_CURRENCY_UNSUPPORTED"})),
    ({"tokens": {"acme-store": "another"}}, ("NotYet", "STORE_AUTH_REFUSED")),
    ({"scopes": []}, ("NotYet", "STORE_SCOPE_MISSING"))])
def test_the_real_no_and_the_real_unknown(api, change, want):
    fake = a_shop([order(1)])
    for k, v in change.items():
        setattr(fake, k, v)
    api.STORE._transport = fake.transport
    assert outcome(StoreAudit(real(api), None).measure, "shop.1-a") == want


@needs_measure
def test_a_real_store_above_its_limit_ends_the_order(api, tmp_path):
    shop = shop_of(tmp_path, "t2", max_orders=2)
    api.STORE._connections_file = write_connections(tmp_path, [shop], "small.json")
    api.STORE._transport = a_shop([order(n) for n in (3, 2, 1)]).transport
    got = StoreAudit(real(api), None).measure("shop.1-a")
    assert (got["readable"], got["reason"]) == ("no", "MORE_ORDERS_THAN_LIMIT")


@needs_measure
@pytest.mark.parametrize("switch", ["_payments_enabled", "_catalog_enabled"])
def test_a_real_switch_that_is_off_is_ours_before_and_after_the_payment(api, switch):
    setattr(api.STORE, switch, False)
    assert outcome(StoreAudit(real(api), None).measure, "shop.1-a") == ("NotYet", "AUDIT_CHECKS_OFF")
    assert outcome(real(api).sync, "shop.1-a") == ("NotYet", "AUDIT_CHECKS_OFF")
    setattr(api.STORE, switch, True)
    assert real(api).sync("shop.1-a")["client_id"] == "shop.1-a"
