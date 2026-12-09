"""Lane N tester (eng-leak-12): with RR_STORE_SHIPPING_FEE_CHECKS_ENABLED off (unset or any value but the on value),
the orders query SENT to Shopify and the snapshot served by /stores/snapshot are byte-identical to main at 87e98a58.

Written from the spec, not from the builder's code. Each probe runs in a fresh interpreter, so a switch read at
import time and a switch read per call are both covered. The main values are pinned (sha256 of the query and of the
snapshot body for a fixed fake store), and when the base commit is in the local object store the same probe is also
run against main's own source tree, extracted with ``git archive``. Fake data only; no network.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

SWITCH = "RR_STORE_SHIPPING_FEE_CHECKS_ENABLED"
BASE = "87e98a58"
TESTS = Path(__file__).resolve().parent
SERVICE = TESTS.parent
REPO = SERVICE.parents[1]

# main @ 87e98a58: store_connector.shopify_models.ORDERS_QUERY
MAIN_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"
MAIN_QUERY = (
    "query RrOrders($first: Int!, $after: String, $q: String!) { orders(first: $first, after: $after, query: $q, "
    "sortKey: CREATED_AT, reverse: true) { pageInfo { hasNextPage endCursor } nodes { legacyResourceId createdAt "
    "cancelledAt test currencyCode displayFinancialStatus edited totalRefundedSet { shopMoney { amount currencyCode "
    "} } totalDiscountsSet { shopMoney { amount currencyCode } } discountApplications(first: 10) { pageInfo { "
    "hasNextPage } nodes { __typename index allocationMethod targetSelection targetType value { __typename ... on "
    "MoneyV2 { amount currencyCode } ... on PricingPercentageValue { percentage } } ... on DiscountCodeApplication { "
    "code } } } lineItems(first: 50) { pageInfo { hasNextPage } nodes { sku quantity currentQuantity "
    "originalUnitPriceSet { shopMoney { amount currencyCode } } discountAllocations { allocatedAmountSet { shopMoney "
    "{ amount currencyCode } } discountApplication { index } } } } } } }"
)
# main @ 87e98a58: the /stores/snapshot body for _fixed_store() (computed on the base tree, Dec 9 2026)
MAIN_SNAPSHOT_SHA256 = "96e29433af9ef19f06ab623f5717b14caf6b499ccfa84124ff7787066963bbaa"


def _fixed_nodes() -> list:
    """A fixed, deterministic fake store: plain, stacked-code, refunded, partially refunded, edited, test,
    cancelled and shipping-discount orders. Only fields main's query asks for (main's models forbid others)."""
    from _store_fakes import NOW, code_app, money, order
    from datetime import timedelta
    nodes = [order(1, codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5.00")]),
             order(2), order(3, status="PARTIALLY_REFUNDED", refunded="25.00"),
             order(4, refunded="10.00"), order(5, edited=True), order(6, test=True), order(7, cancelled=True),
             order(8, codes=[code_app("FREESHIP", pct=100.0, target="SHIPPING_LINE")]),
             order(9, lines=[{"sku": "A", "quantity": 3, "currentQuantity": 1,
                              "originalUnitPriceSet": money("20.00")}], status="PARTIALLY_REFUNDED",
                   refunded="40.00"),
             order(10, status="REFUNDED", refunded="100.00")]
    for i, n in enumerate(nodes):
        n["createdAt"] = (NOW - timedelta(days=i + 1)).isoformat().replace("+00:00", "Z")
    return nodes


def _probe(out_path: str, with_rules: str) -> None:
    """Run one sync and one snapshot read through the real HTTP app (TestClient) and write what was sent and
    served. Called in a fresh interpreter by the tests below. The app's own module-level ``STORE`` is used: it is
    built from the process environment by the production code path; only its outside world (Shopify transport,
    clock, ledger, Compliance answer, connections file) is replaced by fakes, so the switch is read exactly as in
    production, at import or per call."""
    import tempfile

    import conftest  # noqa: F401  (sets the test service token before api is imported)
    from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_secret
    from store_connector import service as service_mod

    tmp = tempfile.mkdtemp(prefix="lane-n-off-")
    nodes = _fixed_nodes()
    if os.environ.get(SWITCH) == "1" and with_rules == "1":    # both switches on: answer the extra selections
        for n in nodes:
            n.update({"presentmentCurrencyCode": "USD",
                      "totalPriceSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"},
                                        "presentmentMoney": {"amount": "100.00", "currencyCode": "USD"}},
                      "shippingLines": {"pageInfo": {"hasNextPage": False}, "nodes": []}})
    fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN})
    c = conn("acme", "acme-store", write_secret(tmp, "a", TOKEN))
    if with_rules == "1":
        c["shipping_fee_rules"] = {"free_shipping_threshold_usd": "75.00",
                                   "paid_rate_floors": [{"code": "standard", "floor_usd": "5.00"}]}
    p = os.path.join(tmp, "connections.json")
    with open(p, "w") as f:
        json.dump({"version": 1, "connections": [c]}, f)
    os.chmod(p, 0o600)
    clock = Clock()
    original_init = service_mod.StoreService.__init__

    ledger = MemoryLedger()

    def init_with_fakes(self, **kw):
        kw.update(connections_file=p, ledger=ledger, transport=fake.transport, monotonic=clock.monotonic,
                  sleep=clock.sleep, now=lambda: NOW, compliance=AllowCompliance())
        original_init(self, **kw)

    service_mod.StoreService.__init__ = init_with_fakes
    from fastapi.testclient import TestClient

    import api
    from conftest import TEST_SERVICE_TOKEN

    auth = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
    client = TestClient(api.app)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=auth)
    result = {"sync_status": r.status_code, "sync_body": r.text}
    s = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=auth)
    result["snapshot_status"] = s.status_code
    result["snapshot_sha256"] = hashlib.sha256(s.content).hexdigest()
    result["snapshot_len"] = len(s.content)
    result["snapshot_keys"] = sorted(json.loads(s.content)) if s.status_code == 200 else []
    done = [e for e in ledger.events if e["event_type"] == "rr_store_read_completed"]
    result["ledger_completed_keys"] = sorted(done[0]["payload"]) if done else []
    result["queries_sent"] = sorted({b["query"] for b in fake.graphql_bodies})
    from store_connector import shopify_models as m
    result["orders_query_constant"] = m.ORDERS_QUERY
    with open(out_path, "w") as f:
        json.dump(result, f)


def _run_probe(tmp_path, env_value, *, src: Path = SERVICE / "src", with_rules: str = "0") -> dict:
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    if env_value is not None:
        env[SWITCH] = env_value
    env["PYTHONPATH"] = f"{src}{os.pathsep}{TESTS}"
    out = tmp_path / f"probe-{abs(hash((str(env_value), str(src), with_rules)))}.json"
    code = f"import test_lane_n_switch_off as t; t._probe({str(out)!r}, {with_rules!r})"
    proc = subprocess.run([sys.executable, "-c", code], env=env, cwd=str(tmp_path), capture_output=True, text=True,
                          timeout=180, check=False)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(out.read_text())


OFF_VALUES = [None, "", "0", "false", "off", "no", "true", "yes", "on", "2", "01"]


@pytest.mark.parametrize("value", OFF_VALUES)
def test_switch_off_query_sent_and_constant_are_mains(tmp_path, value):
    """Default OFF: unset, empty, 0, and every value other than the documented on value ("1")."""
    got = _run_probe(tmp_path, value)
    assert got["sync_status"] == 200, got["sync_body"]
    assert got["orders_query_constant"] == MAIN_QUERY
    assert hashlib.sha256(got["orders_query_constant"].encode()).hexdigest() == MAIN_QUERY_SHA256
    from store_connector import shopify_models as m
    assert got["queries_sent"] == sorted({m.PREFLIGHT_QUERY, MAIN_QUERY}), got["queries_sent"]


def test_switch_on_is_really_read_by_the_probe(tmp_path):
    """Control: the probe is not vacuous. With the switch on, the shipping-fee query is sent and the snapshot
    differs from main's (so the OFF tests above would see a leak of the ON path)."""
    got = _run_probe(tmp_path, "1", with_rules="1")
    assert got["sync_status"] == 200, got["sync_body"]
    assert MAIN_QUERY not in got["queries_sent"]
    assert got["snapshot_sha256"] != MAIN_SNAPSHOT_SHA256
    assert "shipping_fee" in got["snapshot_keys"]


def test_env_switch_on_but_no_rules_for_the_client_is_mains_bytes(tmp_path):
    """The second switch (builder head 80631f3): no configured rule for the client, nothing changes for it."""
    got = _run_probe(tmp_path, "1", with_rules="0")
    assert got["sync_status"] == 200, got["sync_body"]
    assert MAIN_QUERY in got["queries_sent"] and got["orders_query_constant"] == MAIN_QUERY
    assert got["snapshot_sha256"] == MAIN_SNAPSHOT_SHA256
    assert got["ledger_completed_keys"] == MAIN_LEDGER_COMPLETED_KEYS


@pytest.mark.parametrize("value", [None, "0"])
def test_switch_off_snapshot_bytes_are_mains(tmp_path, value):
    got = _run_probe(tmp_path, value)
    assert got["snapshot_status"] == 200
    assert got["snapshot_sha256"] == MAIN_SNAPSHOT_SHA256, got


MAIN_LEDGER_COMPLETED_KEYS = sorted([
    "sync_id", "client_id", "platform", "shop", "api_version", "credential_kind", "approval_ref", "requested_at",
    "snapshot_id", "snapshot_sha256", "orders_read", "orders_analysed", "requests", "pages", "cost_points",
    "throttle_waits", "granted_scopes", "truncated_by"])


@pytest.mark.parametrize("value", [None, "0"])
def test_switch_off_ledger_completion_payload_has_mains_fields(tmp_path, value):
    got = _run_probe(tmp_path, value)
    assert got["ledger_completed_keys"] == MAIN_LEDGER_COMPLETED_KEYS


def test_switch_off_with_rules_configured_snapshot_bytes_are_mains(tmp_path):
    """Rules written into the client's connection entry change nothing while the switch is off."""
    got = _run_probe(tmp_path, None, with_rules="1")
    assert got["sync_status"] == 200, got["sync_body"]
    assert got["snapshot_sha256"] == MAIN_SNAPSHOT_SHA256
    assert got["queries_sent"][-1] == MAIN_QUERY or MAIN_QUERY in got["queries_sent"]


def _main_src(tmp_path) -> Path | None:
    if shutil.which("git") is None:
        return None
    try:
        tar = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", BASE, "services/detection-py/src"],
                             capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if tar.returncode != 0 or not tar.stdout:
        return None
    dest = tmp_path / "main"
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as tf:
        tf.extractall(dest, filter="data")
    return dest / "services" / "detection-py" / "src"


def test_switch_off_matches_mains_own_tree_byte_for_byte(tmp_path):
    """Same probe on main's own source (git archive of 87e98a58) and on this branch, switch unset."""
    main_src = _main_src(tmp_path)
    if main_src is None:
        pytest.skip("base commit 87e98a58 not in this clone (shallow runner); the pinned hashes still apply")
    want = _run_probe(tmp_path, None, src=main_src)
    got = _run_probe(tmp_path, None)
    assert want["orders_query_constant"] == MAIN_QUERY and want["snapshot_sha256"] == MAIN_SNAPSHOT_SHA256
    for k in ("sync_status", "snapshot_status", "snapshot_sha256", "snapshot_len", "queries_sent",
              "orders_query_constant", "ledger_completed_keys"):
        assert got[k] == want[k], k
