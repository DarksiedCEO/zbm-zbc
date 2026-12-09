"""Lane B tester (eng-fix-2): a shared world for the test_lane_b_* files. Holds no tests.

Written from the Lane B spec (Andre's decisions Dec 8 22:15; ADR 0020), driven only through the real HTTP app:
two connected fake stores (two tenants), synced through ``/stores/sync``, findings from the real detect route, and
the fixer routes. A "person in the admin" is simulated by ``human_apply`` (it edits the fake store the way a person
would, field by field, from the plan's change data) and a pure dict model (``model_apply``) is used to check that an
undo plan restores the pre-change snapshot exactly. Fake data only; no network (the fake Shopify is an httpx
MockTransport; the ledger is in memory).
"""

from __future__ import annotations

import copy
import json
import socket
from datetime import timedelta
from typing import Any

import httpx
from fastapi.testclient import TestClient

import api
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, TOKEN_B, AllowCompliance, Clock, FakeShopify, MemoryLedger,
                          conn, load_catalog_fixture, order, write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from rr_fix.gate import HEADER, ApprovalGate
from rr_fix.service import FixPlanService
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
APPROVAL_TOKEN = "lane-b-tester-approval-TESTONLY"
BOTH = {**AUTH, HEADER: APPROVAL_TOKEN}
APPROVAL_HEADER = HEADER
SHOPS = {"acme": "acme-store", "beta": "beta-store"}
_DATA_KEYS = ("products", "collections", "menus")


def planted_catalog() -> dict:
    """Lane A's planted catalog fixture, as Shopify node lists (a deep copy each call)."""
    fx = load_catalog_fixture("planted")
    return copy.deepcopy({k: fx[k] for k in _DATA_KEYS})


def sandbox_catalog(store: dict) -> dict:
    """Lane D's generated ``store.json`` in the node shapes the fake Shopify serves (the connector's query shapes):
    variants as a connection, a collection's ``productsCount`` from its product list. A null price (Lane D's planted
    "missing price") becomes 0.00, since Shopify's ``ProductVariant.price`` is non-null."""
    products = []
    for p in store["products"]:
        node = {k: p[k] for k in ("legacyResourceId", "handle", "status", "onlineStoreUrl")}
        node["variants"] = {"pageInfo": {"hasNextPage": False},
                            "nodes": [{"legacyResourceId": v["legacyResourceId"],
                                       "availableForSale": v["availableForSale"],
                                       "price": v["price"] if v["price"] is not None else "0.00",
                                       "inventoryPolicy": v["inventoryPolicy"]} for v in p["variants"]]}
        products.append(node)
    collections = [{"legacyResourceId": c["legacyResourceId"], "handle": c["handle"],
                    "productsCount": {"count": len(c["products"]["nodes"]), "precision": "EXACT"}}
                   for c in store["collections"]]

    def item(i: dict) -> dict:
        return {"id": i["id"], "title": i["title"], "type": i["type"], "resourceId": i["resourceId"],
                "items": [item(x) for x in i.get("items", [])]}

    menus = [{"handle": m["handle"], "items": [item(i) for i in m["items"]]} for m in store["menus"]]
    return {"products": products, "collections": collections, "menus": menus}


class LBWorld:
    """Two tenants (acme, beta), each with its own fake shop, wired into api.py the way production wires them."""

    def __init__(self, tmp_path, monkeypatch, catalogs: dict[str, dict] | None = None,
                 approval_token: str | None = APPROVAL_TOKEN) -> None:
        catalogs = catalogs or {"acme": planted_catalog(), "beta": planted_catalog()}
        self.fake = FakeShopify(shops={SHOPS[c]: [order(1)] for c in SHOPS}, scopes=CATALOG_SCOPES,
                                tokens={"acme-store": TOKEN, "beta-store": TOKEN_B},
                                catalogs={SHOPS[c]: catalogs[c] for c in catalogs})
        conns = []
        for client, tok in (("acme", TOKEN), ("beta", TOKEN_B)):
            c = conn(client, SHOPS[client], write_secret(tmp_path, f"{client}.token", tok), syncs_per_day=24)
            c["catalog_reads"] = True
            conns.append(c)
        self.now = NOW
        self.was_available: dict[str, bool] = {}       # variant availability before a person allowed backorders
        self.store = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                                  transport=self.fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                                  now=lambda: self.now, compliance=AllowCompliance(), catalog_reads_enabled=True)
        self.ledger = MemoryLedger()
        self.fixer = FixPlanService(store=api._HeldSnapshots(), ledger=self.ledger,
                                    gate=ApprovalGate.build(approval_token, TEST_SERVICE_TOKEN), now=lambda: self.now)
        monkeypatch.setattr(api, "STORE", self.store)
        monkeypatch.setattr(api, "FIXER", self.fixer)
        self.http = TestClient(api.app, raise_server_exceptions=False)

    # ---- the real routes --------------------------------------------------------------------------------------
    def sync(self, client: str = "acme") -> None:
        """Sync one store. The clock moves one hour first, so a long test never hits the daily sync budget."""
        self.now += timedelta(hours=1)
        r = self.http.post("/stores/sync", json={"client_id": client}, headers=AUTH)
        assert r.status_code == 200, r.text

    def findings(self, client: str = "acme") -> dict[str, dict]:
        snap = self.http.post("/stores/snapshot", json={"client_id": client}, headers=AUTH)
        assert snap.status_code == 200, snap.text
        r = self.http.post("/agents/broken-store-flows/detect",
                           json={"client_id": client, "catalog": snap.json()["catalog"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        return {f["entity_id"]: f for f in r.json()["findings"]}

    def post(self, path: str, body: dict, headers: dict | None = None) -> httpx.Response:
        return self.http.post(f"/revenue-recovery/fix-plans{path}", json=body, headers=AUTH if headers is None
                              else headers)

    def plan(self, finding_id: str, choices: dict | None = None, client: str = "acme") -> httpx.Response:
        body: dict[str, Any] = {"client_id": client, "finding_id": finding_id}
        if choices:
            body["choices"] = choices
        return self.post("", body)

    def approve(self, plan: dict, approver: str = "op-reviewer-1", client: str = "acme",
                headers: dict | None = None, sha: str | None = None) -> httpx.Response:
        return self.post("/approve", {"client_id": client, "plan_id": plan["plan_id"],
                                      "plan_sha256": sha or plan["plan_sha256"], "approver": approver},
                         BOTH if headers is None else headers)

    def applied(self, plan: dict, by: str = "op-admin-2", at=None, keys: list | None = None, client: str = "acme",
                headers: dict | None = None, sha: str | None = None) -> httpx.Response:
        steps = keys if keys is not None else change_keys(plan)
        return self.post("/applied", {"client_id": client, "plan_id": plan["plan_id"],
                                      "plan_sha256": sha or plan["plan_sha256"], "step_keys": steps,
                                      "applied_by": by, "applied_at": (at or self.now).isoformat()},
                         BOTH if headers is None else headers)

    def undo(self, plan: dict, client: str = "acme") -> httpx.Response:
        return self.post("/undo", {"client_id": client, "plan_id": plan["plan_id"]})

    def get(self, plan_id: str, client: str = "acme") -> httpx.Response:
        return self.http.get(f"/revenue-recovery/fix-plans/{plan_id}", params={"client_id": client}, headers=AUTH)

    # ---- the person in the store's admin --------------------------------------------------------------------
    def human_apply(self, plan: dict, client: str = "acme") -> None:
        """Make every change of ``plan`` in the fake store by hand, checking each field is at its current_value."""
        cat = self.fake.catalogs[SHOPS[client]]
        for step in plan["steps"]:
            for ch in step.get("changes", []):
                _set_node_field(cat, self.was_available, ch["object_type"], ch["object_id"], ch["field"],
                                ch["current_value"], ch["proposed_value"])


def change_keys(plan: dict) -> list[str]:
    """The idempotency keys of a plan's change steps."""
    return [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"]


def _legacy(object_id: str) -> str:
    return object_id.rsplit("-", 1)[1]


def _set_node_field(cat: dict, was_available: dict[str, bool], object_type: str, object_id: str, field: str,
                    current: Any, proposed: Any) -> None:
    """Edit one field in the fake Shopify nodes. Only fields a broken-store-flow fix may touch are known here; any
    other object type or field fails the test (a plan reaching outside its finding's objects)."""
    if object_type == "product":
        node = next(p for p in cat["products"] if p["legacyResourceId"] == _legacy(object_id))
        if field == "status":
            assert node["status"] == current, (object_id, field, node["status"], current)
            node["status"] = proposed
            return
        if field == "online_store_published":
            assert (node["onlineStoreUrl"] is not None) == current, (object_id, field)
            node["onlineStoreUrl"] = f"https://fake.example.com/products/{node['handle']}" if proposed else None
            return
    if object_type == "product_variant":
        for p in cat["products"]:
            for v in p["variants"]["nodes"]:
                if v["legacyResourceId"] == _legacy(object_id) and field == "inventory_policy":
                    assert v["inventoryPolicy"] == current
                    v["inventoryPolicy"] = proposed
                    if proposed == "CONTINUE":
                        was_available.setdefault(object_id, v["availableForSale"])
                        v["availableForSale"] = True
                    else:
                        v["availableForSale"] = was_available.pop(object_id, v["availableForSale"])
                    return
    raise AssertionError(f"a plan changes a field the person-in-the-admin model does not know: "
                         f"{object_type} {object_id} {field}")


def snapshot_states(plan: dict) -> dict[tuple[str, str], dict]:
    """The plan's pre-change snapshot as {(object_type, object_id): state}."""
    return {(o["object_type"], o["object_id"]): copy.deepcopy(o["state"]) for o in plan["snapshot"]["objects"]}


def model_apply(states: dict[tuple[str, str], dict], plan: dict) -> dict[tuple[str, str], dict]:
    """Apply a plan's changes to a dict model of objects; every change must find its object in the model and its
    field at ``current_value``. Variant fields live inside their product's state."""
    out = copy.deepcopy(states)
    for step in plan["steps"]:
        for ch in step.get("changes", []):
            key = (ch["object_type"], ch["object_id"])
            if key in out:
                target = out[key]
            else:
                assert ch["object_type"] == "product_variant", f"change outside the snapshot: {key}"
                target = next(v for (t, _), s in out.items() if t == "product"
                              for v in s.get("variants", []) if v["variant_id"] == ch["object_id"])
            assert ch["field"] in target, f"change of a field the object does not have: {key} {ch['field']}"
            assert target[ch["field"]] == ch["current_value"], (key, ch["field"], target[ch["field"]])
            target[ch["field"]] = ch["proposed_value"]
    return out


def canonical(obj: Any) -> str:
    """Canonical JSON for byte-exact comparisons (tuple keys of a dict model become "type|id")."""
    if isinstance(obj, dict) and any(isinstance(k, tuple) for k in obj):
        obj = {"|".join(k): v for k, v in obj.items()}
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class NetworkTripwire:
    """Every socket connect / create_connection / getaddrinfo raises and is counted."""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def install(self, monkeypatch) -> None:
        def refuse(name: str):
            def _raise(*args, **kwargs):
                self.attempts.append(name)
                raise AssertionError(f"Lane B made a network call ({name})")
            return _raise

        monkeypatch.setattr(socket.socket, "connect", refuse("socket.connect"))
        monkeypatch.setattr(socket.socket, "connect_ex", refuse("socket.connect_ex"))
        monkeypatch.setattr(socket, "create_connection", refuse("socket.create_connection"))
        monkeypatch.setattr(socket, "getaddrinfo", refuse("socket.getaddrinfo"))
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse("httpx.HTTPTransport"))


def synced_world(tmp_path, monkeypatch) -> LBWorld:
    """Both tenants synced from Lane A's planted catalog (each test file wraps this in its ``lbworld`` fixture)."""
    w = LBWorld(tmp_path, monkeypatch)
    w.sync("acme")
    w.sync("beta")
    return w
