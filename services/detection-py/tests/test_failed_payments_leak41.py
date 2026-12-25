"""Lane I (failed payments), Dec 11 2026 fix lane eng-leak-41 on 98601ef, from the red team on 6e15f3d
(/home/claude/aegis/rt-2026-12-11/lane-i-6e15f3d):
1. rt-mutagen HIGH x2 (M051, H09; also M049, M052, M005): the customer-matching switch's environment default was pinned
   by no test. Pinned here through StoreService.from_env and the real sync: unset / "" / "0" / "false" / " 1" ... are
   off (the customer query is never sent: request bodies asserted), only exactly "1" is on, and the payment switch off
   keeps customer matching off whatever its own variable says.
2. rt-gremlin: a refused read's StoreError carried the pydantic error (quoting the customer id) as __context__. Nothing
   reachable from what sync raises (cause, context, args, traceback frames of the service, error details) may hold it.
3. rt-blackout: Shopify refusing the customer field (ACCESS_DENIED or any GraphQL error answer, an envelope that does
   not parse, too costly at one order per page) fails the whole store read. Now: the read goes on with the plain query,
   customer matching is NOT COVERED with the reason, the payment records are those of the switch off.
4. Q-I8b: with customers compared, no finding says "no customer is read"; switch off, every byte as before.
Fake data only (example.com, made-up ids), no network.
"""

from __future__ import annotations

import dataclasses
import json
import types
from pathlib import Path

import httpx
import pydantic
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, cost, money, order, plain,
                          write_connections, write_secret)
from agents import failed_payments as fp
from store_connector import payments as sp
from store_connector import shopify_models as m
from store_connector.config import Secret
from store_connector.reasons import StoreError
from store_connector.service import (CUSTOMER_DATA_ID_REFUSED, CUSTOMER_DATA_NONE, PAYMENT_CHECKS_ENV,
                                     PAYMENT_CUSTOMER_MATCHING_ENV, StoreService, payment_customer_matching_enabled)
from store_connector.shopify_client import ShopifySession
from test_failed_payments_leak39 import (AUTH, CA, CB, CT, DIGITS, NO_SKU, ROUTE, CustomerShopify, d, everything_kept,
                                         no_id_anywhere, service, summary)
from test_lane_i_mutation_kills import _check, _long_intent

SRC = str(Path(__file__).resolve().parent.parent / "src")
OTHER = [{"sku": "FILLER", "quantity": 1, "originalUnitPriceSet": money("5.00")}]


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def env_service(tmp_path: Path, fake, env: dict) -> StoreService:
    """StoreService.from_env (the switches come from ``env`` exactly as in production), then the test ports: the fake
    store, a fixed clock, allow-all compliance and an in-memory ledger. No switch is set here."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    tok = write_secret(tmp_path, "t", TOKEN)
    svc = StoreService.from_env({"RR_STORE_CONNECTIONS_FILE": write_connections(tmp_path, [conn("acme", "acme-store",
                                                                                                tok)]), **env})
    svc._transport, svc._mono, svc._sleep, svc._now = fake.transport, Clock().monotonic, Clock().sleep, lambda: NOW
    svc._compliance, svc._ledger = AllowCompliance(), MemoryLedger()
    return svc


def queries(fake) -> list[str]:
    return [plain(b["query"]) for b in fake.graphql_bodies if plain(b["query"]) != m.PREFLIGHT_QUERY]


def two_orders() -> list[dict]:
    return [order(2, lines=CT, status="PAID", created=d(4)), order(1, lines=CT, status="AUTHORIZED", created=d(5))]


# ==== 1. the switch's environment default (M051, H09, M049, M052) =================================================

OFF_VALUES = [None, "", "0", "false", "False", "true", "yes", "on", "01", "1.0", " 1", "1 ", "\t1\n", "１"]


@pytest.mark.parametrize("value", OFF_VALUES, ids=[repr(v) for v in OFF_VALUES])
def test_from_env_customer_matching_is_off_unless_exactly_1_and_the_customer_query_is_never_sent(tmp_path, value):
    """Payment checks on; the customer variable unset or anything but exactly "1" (whitespace included, as the
    docstring says): the customer form is never requested, nothing says customer matching ran, and the snapshot is
    byte-identical to a service built with the constructor's customer default."""
    env = {PAYMENT_CHECKS_ENV: "1"} | ({} if value is None else {PAYMENT_CUSTOMER_MATCHING_ENV: value})
    assert payment_customer_matching_enabled(env) is False
    fake = CustomerShopify(orders=two_orders(), customers={"5001": CA, "5002": CB})
    svc = env_service(tmp_path / "env", fake, env)
    svc.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY]
    assert all("customer" not in json.dumps(b) for b in fake.graphql_bodies)
    status = svc.status("acme")
    assert status["payment_checks"] is True and "payment_customer_matching" not in status
    body = svc.snapshot("acme")
    snap = json.loads(body)
    assert snap["coverage"]["customer_data"] == CUSTOMER_DATA_NONE
    assert snap["coverage"]["agents"][sp.AGENT_ID]["why"] == sp.COVERAGE_WHY
    assert "customer_compared" not in body.decode() and "customer_matching" not in body.decode()
    # the same bytes as the constructor default (payment checks on, customer matching not named)
    ref_fake = CustomerShopify(orders=two_orders(), customers={"5001": CA, "5002": CB})
    ref = service(tmp_path / "ref", ref_fake)
    ref.sync("acme")
    assert body == ref.snapshot("acme")
    assert fake.graphql_bodies == ref_fake.graphql_bodies


def test_from_env_exactly_1_turns_customer_matching_on_and_sends_the_customer_query(tmp_path):
    env = {PAYMENT_CHECKS_ENV: "1", PAYMENT_CUSTOMER_MATCHING_ENV: "1"}
    assert payment_customer_matching_enabled(env) is True
    fake = CustomerShopify(orders=two_orders(), customers={"5001": CA, "5002": CB})
    svc = env_service(tmp_path, fake, env)
    svc.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY_WITH_CUSTOMER]
    assert svc.status("acme")["payment_customer_matching"] is True
    snap = json.loads(svc.snapshot("acme"))
    assert snap["coverage"]["payments"]["customer_compared"] is True
    # a different customer's paid order completes nothing: the attempt stays a record, open
    (rec,) = snap["payments"]
    assert rec["intent_role"] == "open" and rec["customer_compared"] is True
    no_id_anywhere(snap, svc.status("acme"), svc._ledger.events)


@pytest.mark.parametrize("payments", [None, "", "0", "true", " 0"])
def test_from_env_payment_checks_off_keeps_customer_matching_off_whatever_its_variable_says(tmp_path, payments):
    env = {PAYMENT_CUSTOMER_MATCHING_ENV: "1"} | ({} if payments is None else {PAYMENT_CHECKS_ENV: payments})
    fake = CustomerShopify(orders=two_orders(), customers={"5001": CA})
    svc = env_service(tmp_path, fake, env)
    svc.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY]
    status = svc.status("acme")
    assert "payment_checks" not in status and "payment_customer_matching" not in status
    snap = json.loads(svc.snapshot("acme"))
    assert "payments" not in snap and snap["coverage"]["customer_data"] == CUSTOMER_DATA_NONE


def test_the_constructor_defaults_are_payment_checks_off_and_customer_matching_off(tmp_path):
    """M052: StoreService() with neither switch named reads no payment records and never the customer; with only the
    payment checks named, the customer is still not read."""
    tok = write_secret(tmp_path, "t", TOKEN)
    fake = CustomerShopify(orders=two_orders(), customers={"5001": CA})
    kw = dict(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]), ledger=MemoryLedger(),
              transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
              compliance=AllowCompliance())
    bare = StoreService(**kw)
    bare.sync("acme")
    snap = json.loads(bare.snapshot("acme"))
    assert "payments" not in snap and "payments" not in snap["coverage"]
    assert "payment_checks" not in bare.status("acme") and queries(fake) == [m.ORDERS_QUERY]
    done = [e for e in bare._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert "payments" not in done[0]["payload"]
    pay_only = StoreService(**kw, payment_checks_enabled=True)
    pay_only.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY, m.ORDERS_QUERY]
    assert "payment_customer_matching" not in pay_only.status("acme")


def test_report_with_customers_compared_and_no_guest_side_match_claims_no_capturable_authorization(client, tmp_path,
                                                                                                     monkeypatch):
    """M005: the same customer's paid order completed the attempt; no match had a customer missing on one side. The
    disclosure says 0 such matches and never 'up to N uncaptured authorizations ... may still be capturable'."""
    from test_failed_payments_leak39 import run
    _, findings, row, _, _ = run(client, tmp_path, monkeypatch, two_orders(), customers={"5001": CA, "5002": CA},
                                 payment_customer_matching_enabled=True)
    assert findings == []
    md = row["markdown"]
    assert ("0 of these matches had no customer on one side (for example a guest checkout), so their paid order may "
            "be another customer's purchase.") in md
    assert "may still be capturable" not in md


# ==== 2. nothing reachable from a raised StoreError holds customer data ===========================================

def reachable_text(root: object) -> list[str]:
    """Every string reachable from ``root``: an exception's cause, context, args, str/repr and attributes, pydantic
    error details (``errors()``, which quote the input), and the locals of every traceback frame of the service's own
    code (src/), followed through containers, dataclasses, pydantic models and object attributes. Functions, modules,
    classes and the HTTP transport (the fake store itself) are not followed."""
    out: list[str] = []
    seen: set[int] = set()
    stack = [root]
    while stack:
        o = stack.pop()
        if id(o) in seen or o is None or isinstance(o, (bool, int, float)):
            continue
        seen.add(id(o))
        if isinstance(o, str):
            out.append(o)
        elif isinstance(o, (bytes, bytearray)):
            out.append(bytes(o).decode("latin-1"))
        elif isinstance(o, (types.ModuleType, type, types.FunctionType, types.BuiltinFunctionType, types.MethodType,
                            httpx.BaseTransport, httpx.Client)):
            continue
        elif isinstance(o, BaseException):
            stack += [o.__cause__, o.__context__, o.__traceback__, *o.args, str(o), repr(o), getattr(o, "__dict__", {})]
            if isinstance(o, pydantic.ValidationError):
                stack.append(o.errors())
        elif isinstance(o, types.TracebackType):
            stack += [o.tb_next, o.tb_frame]
        elif isinstance(o, types.FrameType):
            if o.f_code.co_filename.startswith(SRC):
                stack.append(dict(o.f_locals))
        elif isinstance(o, dict):
            stack += [*o.keys(), *o.values()]
        elif isinstance(o, (list, tuple, set, frozenset)):
            stack += list(o)
        elif isinstance(o, pydantic.BaseModel):
            stack.append(dict(o.__dict__))
        elif dataclasses.is_dataclass(o):
            stack += [getattr(o, f.name) for f in dataclasses.fields(o)]
        elif hasattr(o, "__dict__"):
            stack.append(dict(vars(o)))
    return out


def assert_no_digits(exc: BaseException) -> None:
    text = reachable_text(exc)
    assert text, "the walk found nothing at all"
    for dg in DIGITS:
        assert not any(dg in t for t in text), dg


def test_the_walk_finds_digits_on_a_chained_pydantic_error():
    """The control: the walk sees an id quoted by a pydantic error chained as __context__ (the 6e15f3d shape)."""
    try:
        try:
            m.CustomerRef.model_validate({"id": DIGITS[0]})
        except pydantic.ValidationError:
            raise StoreError("STORE_RESPONSE_INVALID") from None
    except StoreError as e:
        assert e.__suppress_context__ and e.__context__ is not None
        assert any(DIGITS[0] in t for t in reachable_text(e))


def _broken_node() -> dict:
    o = order(1, lines=CT, status="AUTHORIZED", created=d(5))
    o.pop("edited")           # a required field missing: pydantic quotes the whole node, its valid customer id included
    return o


HOSTILE = {
    "bare-number": ([order(1, lines=CT, status="AUTHORIZED", created=d(5))], {"id": DIGITS[0]}),
    "suffix": ([order(1, lines=CT, status="AUTHORIZED", created=d(5))], {"id": f"gid://shopify/Customer/{DIGITS[0]}x"}),
    "extra-field": ([order(1, lines=CT, status="AUTHORIZED", created=d(5))],
                    {"id": f"gid://shopify/Customer/{DIGITS[0]}", "email": "someone@example.com"}),
    "trailing-newline": ([order(1, lines=CT, status="AUTHORIZED", created=d(5))],
                         {"id": f"gid://shopify/Customer/{DIGITS[0]}\n"}),
    "id-as-number": ([order(1, lines=CT, status="AUTHORIZED", created=d(5))], {"id": int(DIGITS[0])}),
    "valid-id-other-field-broken": ([_broken_node()], CA),
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_nothing_reachable_from_the_error_sync_raises_holds_the_customer_id(tmp_path, case):
    orders, node = HOSTILE[case]
    fake = CustomerShopify(orders=orders, customers={"5001": node})
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    with pytest.raises(StoreError) as ei:
        svc.sync("acme")
    e = ei.value
    assert e.code == "STORE_RESPONSE_INVALID"
    assert e.__cause__ is None and e.__context__ is None
    assert_no_digits(e)
    assert "example.com" not in " ".join(reachable_text(e))
    no_id_anywhere(svc._ledger.events, svc.status("acme"))


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_the_store_clients_own_error_chains_nothing_either(case):
    """Defense in depth: the client raises its StoreError outside the except block, so even before the service makes
    a new one, no pydantic error rides on it."""
    orders, node = HOSTILE[case]
    fake = CustomerShopify(orders=orders, customers={"5001": node})
    s = ShopifySession("acme-store", deadline_s=60, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    with pytest.raises(StoreError) as ei:
        s.read_orders(now=NOW, lookback_days=30, max_orders=100, max_cost_points=1e6, with_customer=True)
    assert ei.value.code == "STORE_RESPONSE_INVALID"
    assert ei.value.__context__ is None and ei.value.__cause__ is None


def test_a_failure_after_the_read_carries_no_frame_holding_the_nodes(tmp_path, monkeypatch):
    """The ids were read fine; translation then fails. The raised error has no frame of the read on its traceback
    (the nodes with ids lived only in the read's own frame)."""
    import store_connector.service as service_mod

    def boom(*_a, **_k):
        raise RuntimeError("translation failed")

    monkeypatch.setattr(service_mod, "translate_payments", boom)
    fake = CustomerShopify(orders=two_orders(), customers={"5001": CA, "5002": CB})
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    with pytest.raises(StoreError) as ei:
        svc.sync("acme")
    assert ei.value.code == "STORE_RESPONSE_INVALID"
    assert ei.value.__context__ is None and ei.value.__cause__ is None
    assert_no_digits(ei.value)


# ==== 3. Shopify refusing the customer field: fall back, NOT COVERED, never a failed read ==========================

def gql_error(code: str | None, *, with_data: bool = False):
    def answer(fake, body):
        err = {"message": "Access denied for customer field."}
        if code is not None:
            err["extensions"] = {"code": code}
        out = {"errors": [err], "extensions": cost()}
        if with_data:   # a partial answer: data with the customer nulled, plus the error
            out["data"] = {"orders": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                      "nodes": [dict(n, customer=None) for n in fake.shops["acme-store"]]}}
        return fake.json(out)
    return answer


REFUSALS = {
    "access-denied": (gql_error("ACCESS_DENIED"), "customer_field_access_denied",
                      "Shopify denied access to the customer field"),
    "access-denied-partial-data": (gql_error("ACCESS_DENIED", with_data=True), "customer_field_access_denied",
                                   "Shopify denied access to the customer field"),
    "unknown-code": (gql_error("UNDEFINED_FIELD"), "customer_field_refused",
                     "Shopify answered the customer field with an error"),
    "no-code": (gql_error(None), "customer_field_refused", "Shopify answered the customer field with an error"),
    "unparsed-envelope": (lambda fake, body: fake.json({"errors": "customer: access denied"}),
                          "customer_field_unparsed",
                          "Shopify's answer to the query with the customer field could not be read"),
    "too-costly": (gql_error("MAX_COST_EXCEEDED"), "customer_query_too_costly",
                   "the query with the customer field was too costly even one order at a time"),
}


class RefusingShopify(CustomerShopify):
    """Answers the customer form with ``answer`` for pages starting at order offset ``from_offset`` or later, at most
    ``times`` times (None: always); everything else as CustomerShopify."""

    def __init__(self, *a, answer, from_offset: int = 0, times: int | None = None, **kw):
        super().__init__(*a, **kw)
        self.answer, self.from_offset, self.times = answer, from_offset, times

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if plain(body.get("query")) == m.ORDERS_QUERY_WITH_CUSTOMER and self.times != 0:
            v = body["variables"]
            if (int(v["after"].split(":")[1]) if v["after"] else 0) >= self.from_offset:
                if self.times is not None:
                    self.times -= 1
                self.requests.append(request)
                self.graphql_bodies.append(body)
                return self.answer(self, body)
        return super().handle(request)


def run_fake(client, tmp_path, monkeypatch, fake, **switches):
    """(snapshot, findings, report markdown, service) through the real routes, with a given fake store."""
    svc = service(tmp_path, fake, **switches)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": snap["coverage"]["taken_at"],
                                 "payments": snap["payments"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    _check(findings)
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": {}, "non_live_data_source": False,
            "ledger_events_created": 0, "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}
    md = rr_report.render_markdown(rr_report.build_report(scan))
    return snap, findings, md, svc


def different_customers_pair() -> tuple[list[dict], dict]:
    """Customer B's paid no-sku order completes customer A's attempt only while customers are NOT compared."""
    return ([order(2, lines=NO_SKU, status="PAID", created=d(4)), order(1, lines=NO_SKU, status="AUTHORIZED",
                                                                        created=d(5))],
            {"5001": CA, "5002": CB})


def texts(findings: list[dict]) -> list[tuple]:
    return sorted((f["entity_id"], f["cause_description"], f["methodology"]) for f in findings)


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_a_refused_customer_field_falls_back_to_the_plain_query_and_marks_customer_matching_not_covered(
        client, tmp_path, monkeypatch, caplog, case):
    import logging
    caplog.set_level(logging.DEBUG)
    answer, reason, why = REFUSALS[case]
    orders, customers = different_customers_pair()
    off_snap, off, off_md, _ = run_fake(client, tmp_path / "off", monkeypatch,
                                        CustomerShopify(orders=orders, customers=customers))
    fake = RefusingShopify(orders=orders, customers=customers, answer=answer)
    snap, findings, md, svc = run_fake(client, tmp_path / "on", monkeypatch, fake,
                                       payment_customer_matching_enabled=True)
    # the read went on with the plain query for the same page, after the customer form was refused
    q = queries(fake)
    # orders-read fix 1 (rt-siphon, Dec 11 2026): after "too costly even one order at a time" the plain form stays at
    # one order per page (the last size accepted: none), so the two orders take two plain pages
    plain_pages = 2 if case == "too-costly" else 1
    assert q[-plain_pages:] == [m.ORDERS_QUERY] * plain_pages
    assert set(q[:-plain_pages]) == {m.ORDERS_QUERY_WITH_CUSTOMER}
    assert [b["variables"]["after"] for b in fake.graphql_bodies if plain(b["query"]) == m.ORDERS_QUERY] == \
        [None, "c:1"][:plain_pages]
    # the check ran exactly as with the switch off: same records, same findings, same words
    assert snap["payments"] == off_snap["payments"] and off == findings == []
    assert all("customer_compared" not in r for r in snap["payments"])
    pc = snap["coverage"]["payments"]
    assert pc["customer_matching_not_covered"] == reason and "customer_compared" not in pc
    assert {k: v for k, v in pc.items() if k != "customer_matching_not_covered"} == off_snap["coverage"]["payments"]
    assert snap["coverage"]["customer_data"] == CUSTOMER_DATA_ID_REFUSED
    assert snap["coverage"]["agents"][sp.AGENT_ID] == {"covered": True, "why": sp.COVERAGE_WHY_CUSTOMER_REFUSED}
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["payments"]["customer_matching_not_covered"] == reason
    assert f"- Customer matching NOT COVERED: {why}, so no customer was compared in this read" in md
    assert "Customer ids were not compared (customer matching NOT COVERED, below)" in md
    assert "Customer matching NOT COVERED" not in off_md
    no_id_anywhere(json.dumps(snap), svc.status("acme"), svc._ledger.events, findings, md, caplog.text)
    assert "Access denied" not in json.dumps(snap) + json.dumps(svc._ledger.events, default=str) + md


def test_a_refusal_on_page_two_drops_the_ids_already_read_and_compares_no_customer(client, tmp_path, monkeypatch):
    """Page 1 came with customer ids (the different-customers pair); page 2's customer form is refused. Page 2 is asked
    again with the plain query, and page 1's ids are not used: the result is the switch-off result."""
    pair, customers = different_customers_pair()
    filler = [order(10 + k, lines=OTHER, status="PAID", created=d(10 + k)) for k in range(m.ORDERS_PAGE_SIZE)]
    orders = pair + filler
    customers = {**customers, **{str(5000 + 10 + k): None for k in range(m.ORDERS_PAGE_SIZE)}}   # guest orders
    off_snap, off, _, _ = run_fake(client, tmp_path / "off", monkeypatch,
                                   CustomerShopify(orders=orders, customers=customers))
    full_on, full_on_findings, _, _ = run_fake(client, tmp_path / "full", monkeypatch,
                                               CustomerShopify(orders=orders, customers=customers),
                                               payment_customer_matching_enabled=True)
    assert off == [] and summary(full_on_findings) == [("shopify-order-5001", "lowered",
                                                        "fp_auth_maybe_paid")]
    fake = RefusingShopify(orders=orders, customers=customers, answer=gql_error("ACCESS_DENIED"),
                           from_offset=m.ORDERS_PAGE_SIZE)
    snap, findings, md, svc = run_fake(client, tmp_path / "on", monkeypatch, fake,
                                       payment_customer_matching_enabled=True)
    assert [(plain(b["query"]) == m.ORDERS_QUERY, b["variables"]["after"]) for b in fake.graphql_bodies
            if plain(b["query"]) != m.PREFLIGHT_QUERY] == [(False, None), (False, f"c:{m.ORDERS_PAGE_SIZE}"),
                                                    (True, f"c:{m.ORDERS_PAGE_SIZE}")]
    assert snap["payments"] == off_snap["payments"] and findings == off == []
    assert snap["coverage"]["payments"]["customer_matching_not_covered"] == "customer_field_access_denied"
    no_id_anywhere(*everything_kept(svc, snap, findings, {"markdown": md}))


@pytest.mark.parametrize("status,code", [(403, "STORE_AUTH_REFUSED"), (401, "STORE_AUTH_REFUSED")])
def test_an_http_refusal_of_the_token_is_not_a_field_refusal(tmp_path, status, code):
    """401/403 refuse the credential, not the field: the read fails as before (the plain query would fail too)."""
    fake = RefusingShopify(orders=two_orders(), customers={"5001": CA},
                           answer=lambda f, b: httpx.Response(status, content=b"{}"))
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    with pytest.raises(StoreError) as ei:
        svc.sync("acme")
    assert ei.value.code == code and queries(fake) == [m.ORDERS_QUERY_WITH_CUSTOMER]


def test_a_shop_inactive_answer_to_the_customer_form_is_the_shops_state_not_a_field_refusal(tmp_path):
    fake = RefusingShopify(orders=two_orders(), customers={"5001": CA}, answer=gql_error("SHOP_INACTIVE"))
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    with pytest.raises(StoreError) as ei:
        svc.sync("acme")
    assert ei.value.code == "STORE_SHOP_UNAVAILABLE" and m.ORDERS_QUERY not in queries(fake)


@pytest.mark.parametrize("code", ["THROTTLED", "INTERNAL_SERVER_ERROR"])
def test_a_passing_throttle_or_server_error_on_the_customer_form_is_retried_not_given_up(tmp_path, code):
    fake = RefusingShopify(orders=two_orders(), customers={"5001": CA, "5002": CB}, answer=gql_error(code), times=1)
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    svc.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY_WITH_CUSTOMER] * 2
    snap = json.loads(svc.snapshot("acme"))
    assert snap["coverage"]["payments"]["customer_compared"] is True
    assert "customer_matching_not_covered" not in snap["coverage"]["payments"]


def test_a_customer_form_too_costly_only_at_full_size_shrinks_the_page_and_keeps_customers(tmp_path):
    fake = RefusingShopify(orders=two_orders(), customers={"5001": CA, "5002": CB},
                           answer=gql_error("MAX_COST_EXCEEDED"), times=1)
    svc = service(tmp_path, fake, payment_customer_matching_enabled=True)
    svc.sync("acme")
    assert queries(fake) == [m.ORDERS_QUERY_WITH_CUSTOMER] * 2
    assert [b["variables"]["first"] for b in fake.graphql_bodies if plain(b["query"]) != m.PREFLIGHT_QUERY] == [
        m.ORDERS_PAGE_SIZE, m.ORDERS_PAGE_SIZE // 2]
    assert json.loads(svc.snapshot("acme"))["coverage"]["payments"]["customer_compared"] is True


def test_the_plain_query_is_never_soft():
    """With the switch off a GraphQL error still fails the read (no fallback exists for the plain form)."""
    from _store_fakes import FakeShopify
    fake = FakeShopify(orders=two_orders(), script=[None, lambda r: FakeShopify().json(
        {"errors": [{"message": "x", "extensions": {"code": "ACCESS_DENIED"}}]})])
    s = ShopifySession("acme-store", deadline_s=60, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    with pytest.raises(StoreError) as ei:
        s.read_orders(now=NOW, lookback_days=30, max_orders=100, max_cost_points=1e6)
    assert ei.value.code == "STORE_AUTH_REFUSED"


# ==== 4. Q-I8b: honest wording in both modes ======================================================================

def test_switch_on_open_authorizations_note_says_ids_are_compared_only_for_paid_matching(client, tmp_path,
                                                                                         monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(5))]
    _, off, _, _ = run_fake(client, tmp_path / "off", monkeypatch,
                            CustomerShopify(orders=orders, customers={"5001": CA, "5002": CB}))
    snap, on, md, _ = run_fake(client, tmp_path / "on", monkeypatch,
                               CustomerShopify(orders=orders, customers={"5001": CA, "5002": CB}),
                               payment_customer_matching_enabled=True)
    assert all(r["customer_compared"] is True for r in snap["payments"])
    (f_off,), (f_on,) = off, on
    assert "2 uncaptured authorizations, possibly different customers (no customer is read)" in f_off[
        "cause_description"]
    assert ("2 uncaptured authorizations, possibly different customers (customer ids are compared only to match paid "
            "orders)") in f_on["cause_description"]
    assert f_on["cause_description"].replace(fp.OPEN_AUTHS_NOTE_CUSTOMER, fp.OPEN_AUTHS_NOTE) == f_off[
        "cause_description"]
    assert "no customer is read" not in json.dumps(on).lower() and "no customer is read" not in md.lower()


def test_switch_on_maybe_paid_methodology_does_not_say_no_customer_is_read(client, tmp_path, monkeypatch):
    orders, customers = different_customers_pair()
    _, findings, md, _ = run_fake(client, tmp_path, monkeypatch, CustomerShopify(orders=orders, customers=customers),
                                  payment_customer_matching_enabled=True)
    (f,) = findings
    assert f["methodology_id"] == "fp_auth_maybe_paid" and f["methodology"] == fp.METHOD_AUTH_MAYBE_PAID_CUSTOMER[1]
    assert "never to clear this, so it cannot be told" in f["methodology"]
    assert "no customer is read" not in json.dumps(findings).lower() and "no customer is read" not in md.lower()


def _hand_records(**flag) -> list[dict]:
    rep = {"order_id": "shopify-order-5001", "placed_at": d(5).isoformat(), "financial_status": "authorized",
           "amount_basis": "exact", "merchandise_net_usd": "120.00", "items_key": "a" * 24, "sku_keys": ["b" * 24],
           "shared_item_paid_at": d(4).isoformat(), **flag}
    other = dict(rep, order_id="shopify-order-5003", placed_at=d(5.5).isoformat(), merchandise_net_usd="80.00")
    return [rep, other]


@pytest.mark.parametrize("flag,customer_text", [({}, False), ({"customer_compared": True}, True)])
def test_the_detect_route_words_follow_the_record_flag(client, flag, customer_text):
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": _hand_records(**flag)},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    (f,) = r.json()["findings"]
    method = fp.METHOD_AUTH_MAYBE_PAID_CUSTOMER if customer_text else fp.METHOD_AUTH_MAYBE_PAID
    note = fp.OPEN_AUTHS_NOTE_CUSTOMER if customer_text else fp.OPEN_AUTHS_NOTE
    assert (f["methodology_id"], f["methodology"]) == method
    assert f"2 uncaptured authorizations, {note}" in f["cause_description"]


@pytest.mark.parametrize("value", [False, "yes", 1.5, None])
def test_the_record_flag_is_true_or_absent(client, value):
    """An explicit null is the same as absent (it is never serialized); false or anything else is refused."""
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(),
                                 "payments": _hand_records(customer_compared=value)}, headers=AUTH)
    assert r.status_code == (200 if value is None else 422), r.text


def test_a_record_without_the_flag_serializes_exactly_as_before():
    from zbm_schema.payments import OrderPaymentState
    rec = OrderPaymentState.model_validate(_hand_records()[0])
    dumped = rec.model_dump(mode="json")
    assert "customer_compared" not in dumped and "customer_compared" not in rec.model_dump_json()
    assert list(dumped) == ["order_id", "placed_at", "financial_status", "amount_basis", "merchandise_net_usd",
                            "same_items_paid_at", "intent_role", "items_key", "sku_keys", "shared_item_paid_at"]
    on = rec.model_copy(update={"customer_compared": True}).model_dump(mode="json")
    assert on == {**dumped, "customer_compared": True}


def test_the_longest_switch_on_text_still_fits_the_limit(client):
    """The worst-case intent (exactly the limit with the switch-off words) with every record flagged: the longer note
    falls back to the count-only form and still fits; the finding passes the hallucination check."""
    recs = [dict(r, customer_compared=True) for r in _long_intent(earlier_id_len=63)]
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": recs}, headers=AUTH)
    assert r.status_code == 200, r.text[:2000]
    findings = r.json()["findings"]
    _check(findings)
    (f,) = [f for f in findings if f["entity_id"] == "rep"]
    assert fp.OPEN_AUTHS_NOTE_CUSTOMER in f["cause_description"] and "no customer is read" not in f["cause_description"]
    assert f["methodology"] == fp.METHOD_AUTH_MAYBE_PAID_CUSTOMER[1]


# ==== 5. mutation kills for store_connector/service.py (remote mutation run on f13c6c7: 0.75 < 0.80) ===============

def _plain_service(tmp_path: Path, fake, **budget) -> StoreService:
    tok = write_secret(tmp_path, "t", TOKEN)
    return StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok, **budget)]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance())


def test_the_snapshot_cap_stays_under_orchestrator_gos_8_mib_response_limit():
    """service.py:71: ADR 0001 "Request limits" caps a detection-py response at 8 MiB; the snapshot is held to 7."""
    import store_connector.service as service_mod
    assert service_mod.MAX_SNAPSHOT_BYTES == 7 * 1024 * 1024


def test_the_snapshot_bytes_are_ascii_even_for_a_non_ascii_discount_code(tmp_path):
    """service.py:122 (ensure_ascii): a store's discount code with a non-ASCII letter is escaped, never sent raw."""
    from _store_fakes import code_app
    fake = CustomerShopify(orders=[order(1, codes=[code_app("CAFÉ10", pct=10.0)], status="PAID", created=d(3))])
    svc = _plain_service(tmp_path, fake)
    svc.sync("acme")
    body = svc.snapshot("acme")
    assert body.isascii() and b"CAF\\u00c910" in body


def test_a_default_sync_id_is_32_hex_characters(tmp_path):
    """service.py:145: the sync id names every ledger record of the read (rrs.<id>.requested / completed)."""
    import re
    svc = _plain_service(tmp_path, CustomerShopify(orders=[order(1)]))
    sync_id = svc.sync("acme")["sync_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", sync_id)
    assert {e["event_id"] for e in svc._ledger.events} >= {f"rrs.{sync_id}.requested", f"rrs.{sync_id}.completed"}


@pytest.mark.parametrize("value,cap", [("16", 16), ("17", 16), ("99", 16), ("15", 15), ("0", 1)])
def test_the_concurrent_sync_cap_from_the_environment_is_1_to_16(value, cap):
    assert StoreService.from_env({"RR_STORE_MAX_CONCURRENT_SYNCS": value}).max_concurrent_syncs == cap


def test_a_daily_budget_of_two_allows_exactly_two_syncs(tmp_path):
    """service.py:297: each sync counts once against the day's budget."""
    svc = _plain_service(tmp_path, CustomerShopify(orders=[order(1)]), syncs_per_day=2)
    svc.sync("acme")
    svc.sync("acme")
    with pytest.raises(StoreError) as ei:
        svc.sync("acme")
    assert ei.value.code == "STORE_BUDGET_EXHAUSTED"
