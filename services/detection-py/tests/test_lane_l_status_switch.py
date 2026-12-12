"""Integration-5 X2: with the coupon switch off, ``StoreService.status`` has exactly main's keys (Lane L had added
``coupon_checks: false``); with it on, ``coupon_checks: true`` is added. Through the route as well. Fake data only."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
from _coupon_store import planted_store
from conftest import TEST_SERVICE_TOKEN
from test_coupon_leaks import _service

MAIN_STATUS_KEYS = {"client_id", "data_source", "kill_switch", "connected", "reason", "shop", "credential_kind",
                    "budget", "snapshot_id", "snapshot_taken_at"}        # store_connector/service.py at main 87e98a5


@pytest.mark.parametrize("enabled", [None, False])
def test_switch_off_status_has_mains_keys(tmp_path, enabled):
    off = _service(tmp_path, planted_store(), enabled=enabled)
    assert set(off.status("acme")) == MAIN_STATUS_KEYS
    off.sync("acme")
    assert set(off.status("acme")) == MAIN_STATUS_KEYS


def test_switch_on_status_names_the_switch(tmp_path):
    on = _service(tmp_path, planted_store(), enabled=True)
    on.sync("acme")
    status = on.status("acme")
    assert set(status) == MAIN_STATUS_KEYS | {"coupon_checks"} and status["coupon_checks"] is True


def test_status_route_with_the_switch_off_has_mains_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, planted_store(), enabled=False))
    client = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    r = client.get("/stores/acme/status")
    assert r.status_code == 200, r.text
    assert set(r.json()) == MAIN_STATUS_KEYS
