"""The one promise of POST /stores/measure: after a yes there is a report. Measure, the read, the checks and the
client's report route, for every setting of the switches and for stores that lack something. Fake data only."""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _audit_world import DEAD, EMPTY, Page
from _metered_shopify import GOODS, sales
from _report_html_fx import scan_held
from conftest import TEST_SERVICE_TOKEN
from store_connector.accounts import AUDIT_CHECKS
from test_long_reads import desk as orders_only
from test_store_measure import CHECKS, RIGHTS, desk, refuse
from test_svc_identity import load_api, signed_headers
from test_typed_link import item

ENV = ("payment_checks_enabled", "catalog_reads_enabled")
OTHERS = ("refund_checks_enabled", "coupon_checks_enabled", "revenue_anomaly_checks_enabled",
          "payment_customer_matching_enabled")


def http_of(d, monkeypatch) -> TestClient:
    monkeypatch.setattr(api, "STORE", d.service)
    return TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})


def report(http: TestClient, scan: dict):
    raw = json.dumps(scan).encode()
    return http.post("/revenue-recovery/report", json={
        "client_id": "acme", "result_b64": base64.b64encode(raw).decode(),
        "result_sha256": hashlib.sha256(raw).hexdigest()})


def bought(d, http) -> Page:
    """The client has paid: the store is read to its end and the report is made."""
    d.read()
    r = report(http, scan_held(http, "acme"))
    assert r.status_code == 200, r.text
    page = Page(r.content)
    assert not [k for k, line in page.checks.items() if line.startswith("Not checked.") or "There were no" in line], \
        page.checks
    return page


def test_what_measure_asks_for_is_what_the_report_shows():
    assert list(AUDIT_CHECKS) == CHECKS and set(CHECKS) == set(rr_report.FIRST_REPORT_AGENTS)


@pytest.mark.parametrize(("payments", "catalog", "connection"), itertools.product((False, True), repeat=3))
def test_no_yes_while_a_check_of_the_audit_is_off(tmp_path, monkeypatch, payments, catalog, connection):
    d = orders_only(tmp_path, sales(60), catalog=GOODS, granted=RIGHTS if catalog and connection else ("read_orders",),
                    switches=dict(zip(ENV, (payments, catalog), strict=True)))
    d.register(catalog_reads=connection)
    d.restart()
    http = http_of(d, monkeypatch)
    said = http.post("/stores/measure", json={"client_id": "acme"}).json()
    on = [CHECKS[0], *[CHECKS[1]] * payments, *[CHECKS[2]] * (catalog and connection)]
    assert said["checks"] == on
    if on == CHECKS:
        assert (said["readable"], said["reason"]) == ("yes", None)
        bought(d, http)
        return
    assert (said["readable"], said["reason"], said["orders_in_window"]) == ("no", "AUDIT_CHECKS_OFF", None)
    assert d.shopify.points == 0 and d.ledger.events == []                       # nobody was asked
    d.read()                                                      # this is why: what was sold is not there
    r = report(http, scan_held(http, "acme"))
    assert r.status_code == 422 or "Not checked." in r.text


@pytest.mark.parametrize("others", [c for n in range(len(OTHERS) + 1) for c in itertools.combinations(OTHERS, n)],
                         ids=lambda c: "+".join(x.split("_")[0] + x.split("_")[1] for x in c) or "none")
def test_a_check_that_is_not_part_of_the_audit_takes_no_report_away(tmp_path, monkeypatch, others):
    d = desk(tmp_path, sales(60), switches=dict.fromkeys(others, True))
    http = http_of(d, monkeypatch)
    assert d.service.measure("acme")["readable"] == "yes"
    bought(d, http)


ONE = sales(1)[0]
STORES = {
    "ordinary": (sales(130), None), "over a thousand orders": (sales(1_100), None),
    "nothing unpaid, no codes": ([replace(s, state="PAID", codes=0) for s in sales(30)], None),
    "all unpaid": ([replace(s, state="PENDING") for s in sales(30)], None),
    "all refunded": ([replace(s, state="REFUNDED", refunded="40.00") for s in sales(30)], None),
    "one order": ([ONE], None),
    **{f"Shopify refuses {f}": (sales(60), f) for f in (
        "isGiftCard", "variant {", "updatedAt", " url", "ianaTimezone")}}


def test_a_store_that_gets_no_yes_would_have_got_a_page_that_judged_nothing(tmp_path, monkeypatch):
    """Red team CF-1, replayed: an empty store. The report of such a read says no at the release, and measure
    now says it before anybody pays."""
    d = desk(tmp_path, [], switches={"sync_deadline_s": 120.0}, catalog=dict.fromkeys(GOODS, []))
    http = http_of(d, monkeypatch)
    said = http.post("/stores/measure", json={"client_id": "acme"}).json()
    assert (said["readable"], said["reason"], said["missing"]) == (
        "no", "NOTHING_TO_AUDIT", ["orders", "products", "menus"])
    d.read()
    r = report(http, scan_held(http, "acme"))
    assert r.headers["x-report-complete"] == "no"
    assert all("There were no" in line for line in Page(r.content).checks.values())


@pytest.mark.parametrize("name", STORES)
def test_every_store_that_gets_a_yes_gets_its_report(tmp_path, monkeypatch, name):
    orders, refused = STORES[name]
    d = desk(tmp_path, orders, budget={"max_orders": 2_000, "max_cost_points": 100_000}, cheap=True,
             switches={"sync_deadline_s": 120.0})
    if refused:
        d.shopify.before = refuse(refused)
    http = http_of(d, monkeypatch)
    said = d.service.measure("acme")
    assert (said["readable"], said["checks"]) == ("yes", CHECKS), said
    bought(d, http)


def test_a_switch_that_goes_off_after_the_yes_stops_the_paid_read_and_not_the_report(tmp_path, monkeypatch):
    """The audit job's read is refused before it costs anything, with a word that is ours; when the switch is on again
    the same order is read and reported. Any other caller reads as before."""
    keys = {"audit_desk": "ab" * 32, "operator": "cd" * 32, "orchestrator": "ef" * 32}
    mod = load_api(monkeypatch, "on", {c: [{"kid": f"{c[:4]}-a", "key": k}] for c, k in keys.items()})
    http = TestClient(mod.app)
    d = desk(tmp_path, sales(20), switches={"sync_deadline_s": 120.0})
    d.switches["payment_checks_enabled"] = False
    d.restart()
    mod.STORE = d.service
    body = b'{"client_id":"acme"}'

    def sync(caller):
        return http.post("/stores/sync", content=body, headers=signed_headers(
            caller, f"{caller[:4]}-a", keys[caller], "POST", "/stores/sync", body))
    r = sync("audit_desk")
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "AUDIT_CHECKS_OFF"
    assert d.shopify.points == 0 and d.ledger.events == []
    assert sync("operator").status_code == 200
    d.switches["payment_checks_enabled"] = True
    d.restart()
    mod.STORE = d.service
    assert sync("audit_desk").status_code == 200


# ---- from the address a merchant typed to the sentence his client page has for it ---------------------------------

SHOP = "https://acme-store.myshopify.com"
LIVE = [{"legacyResourceId": "1", "handle": "mug", "status": "ACTIVE",
         "onlineStoreUrl": "https://www.acme.com/products/mug", "variants": {
             "pageInfo": {"hasNextPage": False}, "nodes": [{"legacyResourceId": "11", "availableForSale": True,
                                                            "price": "9.00", "inventoryPolicy": "DENY"}]}},
        {"legacyResourceId": "2", "handle": "old-mug", "status": "DRAFT", "onlineStoreUrl": None, "variants": {
            "pageInfo": {"hasNextPage": False}, "nodes": [{"legacyResourceId": "12", "availableForSale": True,
                                                           "price": "9.00", "inventoryPolicy": "DENY"}]}}]
LISTS = [{"legacyResourceId": "5", "handle": "sale", "productsCount": {"count": 0, "precision": "EXACT"}}]


def page_with(tmp_path, monkeypatch, url, **more) -> Page:
    d = desk(tmp_path, sales(20), switches={"sync_deadline_s": 120.0}, catalog={
        "products": LIVE, "collections": LISTS, "menus": [{"handle": "main", "items": [item(1, "HTTP", url)]}]}, **more)
    http = http_of(d, monkeypatch)
    assert d.service.measure("acme")["readable"] == "yes"
    return bought(d, http)


@pytest.mark.parametrize(("url", "dead", "empty"), [
    ("https://www.acme.com/products/mug?variant=11", "Nothing found in 1 of 1 menu link", "Nothing found in 1 of 1"),
    ("/products/old-mug", "We could judge 1 of 1 menu link to a product or collection. Found 1.",
     "Nothing found in 1 of 1"),
    (f"{SHOP}/collections/sale", "Nothing found in 1 of 1", "Found 1."),
    ("/products/gone", "Links typed in as the address of a product or collection we did not find in your store", None),
    ("https://jane:doe@www.acme.com/products/mug",
     "Links typed in as an address, where we cannot tell if they lead to a product or collection: 1.", None),
    ("https://instagram.com/acme", "Your menus also have 1 link to another page", None),
    ("/pages/about", "Your menus also have 1 link to another page", None)])
def test_a_typed_address_ends_as_its_sentence_on_the_page(tmp_path, monkeypatch, url, dead, empty):
    page = page_with(tmp_path, monkeypatch, url)
    assert dead in page.checks[DEAD], page.checks[DEAD]
    if empty:
        assert empty in page.checks[EMPTY], page.checks[EMPTY]
    assert not any(piece in page.text for piece in ("jane", "instagram", "variant=11", "http"))


def test_when_shopify_refuses_the_addresses_the_page_says_why_the_links_are_not_judged(tmp_path, monkeypatch):
    page = page_with(tmp_path, monkeypatch, "/products/old-mug", before=refuse(" url"))
    assert "where we cannot tell if they lead to a product or collection: 1." in page.checks[DEAD]
    assert "Shopify did not tell us the addresses of the menu links that were typed in." in page.text
