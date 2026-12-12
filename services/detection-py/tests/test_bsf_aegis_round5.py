"""Lane A, AEGIS red team at 9bef653 (fix round 5 of 5): regressions for broken-store-flows-v1 and the client report.

M051/M052  ``complete = products and collections and menus`` could become ``or`` with no test noticing: a store with
           ONE part cut at its read cap got covered=TRUE and "Broken store flows | yes". Every single truncated part
           (products, collections, menus, menu items) is now pinned to covered=false, the exact reason, and a checks
           table that never says "yes" for it.
M053-M058  the coverage reason text: a cut part is named (and only the cut parts), a clean read has no dangling
           "not checked" tail.
M042       StoreService built without the switch keyword never reads the catalog (default off, pinned).
M043/M044  from_env clamps the sync deadline to 10..600 seconds; M048: cost points keep two decimals.
M004       a finding with an unknown entity type refuses the report; M022: the Findings column shows 0 for a covered
           check with no findings and a dash for a NOT COVERED one; M034: an absent read statistic shows 0.
g02        ``covered`` is a JSON boolean and ``why`` a string for EVERY check (order and catalog): "false", "no", "0",
           0, 1, [false], null are refused (exit 2), never coerced to "yes".
c02        the "or a catalog key is present at all" clause: catalog = [] / {} with no catalog check listed refuses.

Real entrypoints: fake Shopify -> /stores/sync -> /stores/snapshot -> detect route -> devtools/rr_report.py; the
service and report modules for the narrow pins. Fake data only (example.com). No network, no clock.
"""

from __future__ import annotations

import copy
import json
import pathlib
import subprocess
import sys

import httpx
import pytest

import api
import rr_report
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from conftest import TEST_SERVICE_TOKEN
from test_bsf_gremlin_round1 import _coll, _item, _prod, client  # noqa: F401
from zbm_schema.catalog import (MAX_CATALOG_COLLECTIONS, MAX_CATALOG_MENU_ITEMS, MAX_CATALOG_MENUS,
                                MAX_CATALOG_PRODUCTS)

AGENT = "broken-store-flows-v1"
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
CLI = pathlib.Path(__file__).resolve().parents[1] / "devtools" / "rr_report.py"
CLEAN_WHY = "products, variants, collections and navigation menus are read from the store"
CUT_TAIL = (" could not be read to the end (read cap or query-cost budget), so this check did not see the whole "
            "store; any finding listed is real, but no finding does not mean no leak")
CATALOG_QUERIES = (m.PRODUCTS_QUERY, m.COLLECTIONS_QUERY, m.MENUS_QUERY)


def _menu(handle: str, items: list) -> dict:
    return {"handle": handle, "items": items}


def _search_items(first: int, n: int) -> list:
    return [_item(i, "SEARCH", None) for i in range(first, first + n)]


def _complete_shop() -> dict:
    """One of each part, every part read to its end, no gap counter set."""
    return {"products": [_prod(1)], "collections": [_coll(1)], "menus": [_menu("main-menu", _search_items(1, 1))]}


def _cut(part: str) -> dict:
    """A store with exactly ONE part one past its read cap; every other part is complete."""
    shop = _complete_shop()
    if part == "products":
        shop["products"] = [_prod(i) for i in range(1, MAX_CATALOG_PRODUCTS + 2)]
    elif part == "collections":
        shop["collections"] = [_coll(i) for i in range(1, MAX_CATALOG_COLLECTIONS + 2)]
    elif part == "menus":
        shop["menus"] = [_menu(f"m-{i}", []) for i in range(1, MAX_CATALOG_MENUS + 2)]
    elif part == "menu_items":
        n = MAX_CATALOG_MENU_ITEMS + 1
        shop["menus"] = [_menu("big", _search_items(1, 250)), _menu("big2", _search_items(251, 250)),
                         _menu("big3", _search_items(501, n - 500))]
    else:
        raise AssertionError(part)
    return shop


# the name the coverage reason gives the cut part
CUT_NAME = {"products": "products", "collections": "collections", "menus": "navigation menus",
            "menu_items": "navigation menus"}


def _service(tmp_path, fake, *, flag: bool = True, **kw) -> StoreService:
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    if flag:
        c["catalog_reads"] = True
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=kw.pop("ledger", MemoryLedger()),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                        now=lambda: NOW, compliance=AllowCompliance(), **kw)


def _snapshot(tmp_path, shop: dict) -> dict:
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES, catalogs={"acme-store": shop})
    svc = _service(tmp_path, fake, catalog_reads_enabled=True)
    svc.sync("acme")
    return json.loads(svc.snapshot("acme"))


def _scan(client, tmp_path, monkeypatch, shop: dict) -> dict:  # noqa: F811
    """The raw scan body orchestrator-go builds: /stores/sync -> /stores/snapshot -> the detect route."""
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES, catalogs={"acme-store": shop})
    monkeypatch.setattr(api, "STORE", _service(tmp_path, fake, catalog_reads_enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    r = client.post("/agents/broken-store-flows/detect", json={"client_id": "acme", "catalog": snap["catalog"]},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    return {"scan_id": "0" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": r.json()["findings"], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 2, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def _cli(tmp_path, raw: str) -> tuple[int, str]:
    src, md = tmp_path / "scan.json", tmp_path / "out.md"
    md.unlink(missing_ok=True)
    src.write_text(raw, encoding="utf-8")
    rc = subprocess.run([sys.executable, "-I", str(CLI), str(src), "--md", str(md)], capture_output=True, text=True,
                        timeout=120).returncode
    return rc, md.read_text(encoding="utf-8") if md.exists() else ""


def _row(md: str, title: str) -> str:
    return next((line for line in md.splitlines() if line.startswith(f"| {title} |")), "")


# ---- M051/M052/M053/M054/M058: any ONE truncated part means NOT covered, and the reason names it ----------------

@pytest.mark.parametrize("part", ["products", "collections", "menus", "menu_items"])
def test_any_single_truncated_part_is_not_covered_and_named(tmp_path, part):
    snap = _snapshot(tmp_path, _cut(part))
    cat = snap["catalog"]
    flags = {"products": cat["products_complete"], "collections": cat["collections_complete"],
             "menus": cat["menus_complete"]}
    cut_flag = "menus" if part == "menu_items" else part
    # the precondition: exactly one part is cut, the other two are complete
    assert flags == {k: k != cut_flag for k in flags}
    entry = snap["coverage"]["agents"][AGENT]
    assert entry["covered"] is False
    assert entry["why"] == f"the store's {CUT_NAME[part]}{CUT_TAIL}"


def test_two_truncated_parts_are_both_named_in_read_order(tmp_path):
    shop = _cut("products")
    shop["menus"] = _cut("menus")["menus"]
    entry = _snapshot(tmp_path, shop)["coverage"]["agents"][AGENT]
    assert entry["covered"] is False
    assert entry["why"] == f"the store's products, navigation menus{CUT_TAIL}"


# ---- M056: a clean read's reason is exactly the clean sentence -------------------------------------------------

def test_a_clean_read_is_covered_with_the_bare_reason(tmp_path):
    snap = _snapshot(tmp_path, _complete_shop())
    entry = snap["coverage"]["agents"][AGENT]
    assert entry == {"covered": True, "why": CLEAN_WHY}
    assert not any(v for k, v in snap["coverage"]["catalog"].items()
                   if k in rr_report.CATALOG_GAP_SPECS)       # the control: no gap counter is set


# ---- the same rule through the real pipeline: the checks table never says "yes" for a cut part ------------------

@pytest.mark.parametrize("part", ["products", "collections", "menus", "menu_items"])
def test_the_checks_table_never_says_yes_for_a_truncated_part(client, tmp_path, monkeypatch, part):  # noqa: F811
    scan = _scan(client, tmp_path, monkeypatch, _cut(part))
    assert scan["store_coverage"]["agents"][AGENT]["covered"] is False
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0
    row = _row(md, "Broken store flows")
    assert row.startswith("| Broken store flows | NOT COVERED — the store's ")
    assert "| yes |" not in row


def test_the_checks_table_says_yes_for_a_complete_read(client, tmp_path, monkeypatch):  # noqa: F811
    rc, md = _cli(tmp_path, json.dumps(_scan(client, tmp_path, monkeypatch, _complete_shop())))
    assert rc == 0 and _row(md, "Broken store flows").startswith("| Broken store flows | yes |")


# ---- M042: the global switch defaults OFF when the keyword is not given ------------------------------------------

def test_service_default_never_reads_the_catalog(tmp_path):
    # a token holding the catalog scopes is EXCESS with the switch off: refused, and no catalog query is sent
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES)
    svc = _service(tmp_path, fake)                       # no catalog_reads_enabled keyword
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"
    assert not any(b["query"] in CATALOG_QUERIES for b in fake.graphql_bodies)
    assert "catalog_reads" not in svc.status("acme")
    # an order-scope token syncs orders only, with no catalog in the snapshot
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders",))
    svc = _service(tmp_path, fake)
    svc.sync("acme")
    assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    assert "catalog" not in json.loads(svc.snapshot("acme"))


# ---- M043/M044: the sync deadline from the environment is clamped to 10..600 seconds ----------------------------

@pytest.mark.parametrize("raw,want", [("1", 10.0), ("45", 45.0), ("10000", 600.0), ("", 120.0), ("x", 120.0)])
def test_from_env_clamps_the_sync_deadline(raw, want):
    assert StoreService.from_env({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})._deadline == want


# ---- M048: cost points are reported to two decimals, never one -------------------------------------------------

def test_cost_points_keep_two_decimals(tmp_path):
    fake = FakeShopify(orders=[order(1)])
    plain = fake.handle

    def fractional_preflight(request):
        fake.graphql_bodies.pop()                        # plain() records this request again
        r = plain(request)
        body = json.loads(r.content)
        body["extensions"]["cost"]["actualQueryCost"] = 1.125
        return httpx.Response(r.status_code, headers=r.headers, content=json.dumps(body).encode())

    fake.script = [fractional_preflight]
    ledger = MemoryLedger()
    out = _service(tmp_path, fake, flag=False, ledger=ledger).sync("acme")
    # 1.125 (preflight) + 50 (one orders page) = 51.125, reported to exactly two decimals (not 51.1, not 51.125)
    assert out["cost_points"] == 51.12
    assert ledger.events[-1]["payload"]["cost_points"] == 51.12


# ---- the client report: M004, M022, M034 ----------------------------------------------------------------------

def _clean_scan(client, tmp_path, monkeypatch) -> dict:  # noqa: F811
    return _scan(client, tmp_path, monkeypatch, _complete_shop())


def test_unknown_entity_type_refuses_the_report(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _clean_scan(client, tmp_path, monkeypatch)
    scan["findings"].append({"finding_id": "f-x", "client_id": "acme", "agent_id": AGENT,
                             "entity_id": "shopify-product-1", "entity_type": "bogus_kind", "evidence_class": "UNKNOWN",
                             "recoverable_value": None, "cause_description": "c", "methodology": "m"})
    with pytest.raises(rr_report.ReportInputError, match="unknown entity type"):
        rr_report.build_report(copy.deepcopy(scan))
    assert _cli(tmp_path, json.dumps(scan)) == (2, "")
    scan["findings"][-1]["entity_type"] = "product"     # the control: a known entity type renders
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0 and "— product `shopify-product-1`" in md


def test_findings_column_shows_zero_for_covered_and_a_dash_for_not_covered(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _clean_scan(client, tmp_path, monkeypatch)
    assert scan["findings"] == []
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0
    assert _row(md, "Broken store flows").split("|")[3].strip() == "0"
    # an order check the coverage note marks NOT COVERED, with no findings, shows a dash
    not_covered = [a for a, c in scan["store_coverage"]["agents"].items() if not c["covered"]]
    assert not_covered
    title = rr_report.AGENT_TITLES[not_covered[0]]
    assert _row(md, title).split("|")[3].strip() == "—"


def test_findings_column_counts_findings_of_a_not_covered_check(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _scan(client, tmp_path, monkeypatch, _cut("collections"))
    scan["findings"].append({"finding_id": "f-x", "client_id": "acme", "agent_id": AGENT,
                             "entity_id": "shopify-product-1", "entity_type": "product", "evidence_class": "UNKNOWN",
                             "recoverable_value": None, "cause_description": "c", "methodology": "m"})
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0 and _row(md, "Broken store flows").split("|")[3].strip() == "1"


def test_an_absent_read_statistic_shows_zero():
    counts = {"collections_read": 2, "menu_items_read": 3, "menus_read": 1}       # products_read absent
    assert rr_report._catalog_lines(counts)[0] == ("- Catalog read for the store-flow checks: 0 products, 2 "
                                                   "collections, 3 navigation links in 1 menus.")


@pytest.mark.parametrize("value", [None, -1, True, "7"], ids=repr)
def test_a_read_statistic_of_the_wrong_kind_is_refused_not_shown(value):
    counts = {"products_read": value, "collections_read": 2, "menu_items_read": 3, "menus_read": 1}
    with pytest.raises(rr_report.CatalogCountsError):
        rr_report._catalog_lines(counts)


# ---- g02: covered must be a JSON boolean (and why a string) for every check ------------------------------------

BAD_COVERED = ["false", "no", "0", "true", 0, 1, [False], None, {}]


@pytest.mark.parametrize("value", BAD_COVERED, ids=repr)
def test_a_non_boolean_covered_on_the_catalog_check_refuses_the_report(client, tmp_path, monkeypatch, value):  # noqa: F811
    scan = _scan(client, tmp_path, monkeypatch, _cut("products"))
    scan["store_coverage"]["agents"][AGENT]["covered"] = value
    assert _cli(tmp_path, json.dumps(scan)) == (2, "")
    with pytest.raises(rr_report.ReportInputError, match="not a boolean"):
        rr_report.build_report(scan)


@pytest.mark.parametrize("value", BAD_COVERED, ids=repr)
def test_a_non_boolean_covered_on_an_order_check_refuses_the_report(client, tmp_path, monkeypatch, value):  # noqa: F811
    scan = _clean_scan(client, tmp_path, monkeypatch)
    agents = scan["store_coverage"]["agents"]
    order_check = next(a for a in agents if a in rr_report.AGENT_TITLES and agents[a]["covered"] is False)
    agents[order_check]["covered"] = value
    assert _cli(tmp_path, json.dumps(scan)) == (2, "")


@pytest.mark.parametrize("entry", [{"covered": False}, {"covered": False, "why": None}, {"covered": True, "why": 3},
                                   "yes", None, [True, "x"]], ids=repr)
def test_a_check_entry_without_a_boolean_and_a_reason_refuses_the_report(client, tmp_path, monkeypatch, entry):  # noqa: F811
    scan = _scan(client, tmp_path, monkeypatch, _cut("products"))
    scan["store_coverage"]["agents"][AGENT] = entry
    assert _cli(tmp_path, json.dumps(scan)) == (2, "")


@pytest.mark.parametrize("agents", [["discount-misuse-v1"], "x", 5], ids=repr)
def test_a_coverage_note_whose_checks_are_not_an_object_refuses_the_report(client, tmp_path, monkeypatch, agents):  # noqa: F811
    scan = _clean_scan(client, tmp_path, monkeypatch)
    scan["store_coverage"]["agents"] = agents
    with pytest.raises(rr_report.ReportInputError, match="not an object"):
        rr_report.build_report(scan)


def test_real_booleans_still_render_both_ways(client, tmp_path, monkeypatch):  # noqa: F811
    rc, md = _cli(tmp_path, json.dumps(_scan(client, tmp_path, monkeypatch, _cut("products"))))
    assert rc == 0 and _row(md, "Broken store flows").startswith("| Broken store flows | NOT COVERED — ")
    rc, md = _cli(tmp_path, json.dumps(_clean_scan(client, tmp_path, monkeypatch)))
    assert rc == 0 and _row(md, "Broken store flows").startswith("| Broken store flows | yes |")


# ---- c02: a catalog key present at all is held to the counts rule, even with no catalog check listed -------------

def _without_catalog_check(scan: dict) -> dict:
    s = copy.deepcopy(scan)
    del s["store_coverage"]["agents"][AGENT]
    assert not s["findings"]                             # no finding from the removed check
    return s


@pytest.mark.parametrize("value", [[], {}, None, "1"], ids=repr)
def test_a_catalog_key_with_no_catalog_check_listed_must_still_be_valid_counts(client, tmp_path, monkeypatch,  # noqa: F811
                                                                             value):
    s = _without_catalog_check(_clean_scan(client, tmp_path, monkeypatch))
    s["store_coverage"]["catalog"] = value
    assert _cli(tmp_path, json.dumps(s)) == (2, "")
    with pytest.raises(rr_report.ReportInputError, match="catalog counts"):
        rr_report.build_report(s)


def test_no_catalog_key_and_no_catalog_check_renders_an_orders_only_report(client, tmp_path, monkeypatch):  # noqa: F811
    s = _without_catalog_check(_clean_scan(client, tmp_path, monkeypatch))
    del s["store_coverage"]["catalog"]
    rc, md = _cli(tmp_path, json.dumps(s))
    assert rc == 0 and _row(md, "Broken store flows") == "" and "- Catalog read" not in md


@pytest.mark.parametrize("shape", ["list_of_the_counts", "list_of_the_gap_keys"])
def test_a_non_empty_catalog_list_is_refused_as_report_input_not_a_crash(client, tmp_path, monkeypatch, shape):  # noqa: F811
    # build_report's callers catch ReportInputError: a non-empty list must be refused as input, not by a TypeError
    scan = _clean_scan(client, tmp_path, monkeypatch)
    cat = scan["store_coverage"]["catalog"]
    scan["store_coverage"]["catalog"] = [cat] if shape == "list_of_the_counts" else sorted(cat)
    with pytest.raises(rr_report.ReportInputError, match="not an object"):
        rr_report.build_report(copy.deepcopy(scan))
    assert _cli(tmp_path, json.dumps(scan)) == (2, "")
