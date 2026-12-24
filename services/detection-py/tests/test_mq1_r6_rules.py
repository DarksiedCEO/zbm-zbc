"""MQ-1 round 6 rules (money lane, Dec 12 2026; Falcon doctrine: rules before code). Written against the red team
on f55fe574 (rt-gremlin / rt-inquisitor p91, p96; review items R-1, R-3).

  I1 strict ints (C8, H-1): every int leaf of every route model is the one shared type zbm_schema.money.ExactInt,
     and refuses a JSON float (even an integral one: 1e0, 1.0, 1.999999999999999e16), a JSON string and a bool, in
     JSON and Python mode. pydantic's lax int kept the double's binary value of 1.999999999999999e16
     (19,999,999,999,999,992) while MQ-1 approved the token (its shortest repr is the token): +$0.10 per order on
     the affiliate route at a $0.05 price and a 100% rate.
  I2 no over-claim end to end (C8): that body is a coded 422 on every orders route; the same quantity written as
     an integer is claimed at exactly price x quantity, never more (randomised over many orders).
  B1 strict bools (C1, R-1): every bool leaf of every route model is zbm_schema.money.ExactBool and refuses a JSON
     number (0, 1, 1.0, 1e0) and a string ("true"). pydantic's lax bool read 1e0 as True, so a bool was a numeric
     leaf the cap did not count (a legal batch was refused with suspect_number_limit).
  C1 the cap counts what the schema accepts (R-1, R-3): for every route, an empirical count (each leaf probed with
     JSON numbers that carry an exponent, nothing assumed about its type) equals request_limits.max_number_values,
     and the largest is api.MAX_SUSPECT_NUMBERS == zm.DEFAULT_MAX_SUSPECT_NUMBERS.
  C2 legal bodies pass (C8 over-refusal): the largest legal orders batch with every leaf that accepts a JSON number
     written with an exponent is answered 200; one more suspect number is refused with suspect_number_limit.
"""
from __future__ import annotations

import json
import random
import types
import typing
from decimal import Decimal

import annotated_types
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError, create_model

from conftest import TEST_SERVICE_TOKEN  # noqa: F401  (sets ZBM_SERVICE_TOKEN before api reads it)
import api
import request_limits
from zbm_schema import limits as L
from zbm_schema import money as zm

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}", "Content-Type": "application/json"}
ORDER_ROUTES = [p for p, m in api.ROUTE_REQUEST_MODELS.items() if m is api.OrdersRequest]
AFFILIATE = "/agents/affiliate-coupon-extension/detect"
# JSON numbers that carry an exponent (the scanner's "suspect" numbers): each satisfies every bound of every numeric
# field in the schema (quantity > 0, rates 0..100, a Unix time for a datetime), so a leaf that accepts JSON numbers
# accepts at least one of them.
EXPONENT_TOKENS = ("1e0", "1E+1", "1.7648e9", "0e0")


def _client() -> TestClient:
    return TestClient(api.app, raise_server_exceptions=False)


# ---- the walk: every leaf of every route model, nothing assumed about which types matter ----------------------------
def _flat(meta):
    for m in meta:
        if hasattr(m, "metadata") and not isinstance(m, annotated_types.BaseMetadata):
            yield from _flat(m.metadata)
        else:
            yield m


def _leaves(tp, meta=(), path="", out=None):
    """(path, annotation, metadata, multiplicity) for every non-model, non-list leaf under `tp`."""
    out = [] if out is None else out
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        base, *extra = typing.get_args(tp)
        return _leaves(base, (*meta, *extra), path, out)
    if origin in (typing.Union, types.UnionType):
        for a in typing.get_args(tp):
            if a is not type(None):
                _leaves(a, meta, path, out)
        return out
    if origin is list:
        n = min(m.max_length for m in _flat(meta) if getattr(m, "max_length", None) is not None)
        inner = _leaves(typing.get_args(tp)[0], (), path + "[]")
        out.extend((p, a, m, k * n, o) for p, a, m, k, o in inner)
        return out
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        for name, f in tp.model_fields.items():
            _leaves(f.annotation, tuple(f.metadata), f"{tp.__name__}.{name}", out)
        return out
    out.append((path, tp, tuple(_flat(meta)), 1, path.rsplit(".", 1)[0].rstrip("[]")))
    return out


def _probe(ann, meta):
    """A one-field model with the leaf's own type, strictness and validators. Its numeric bounds are left out (added at
    the integration-8 merge: some rule fields start at 14, so a refusal of 1.0 there would only prove the bound)."""
    meta = tuple(m for m in meta if not isinstance(m, (annotated_types.Ge, annotated_types.Gt, annotated_types.Le,
                                                      annotated_types.Lt)))
    return create_model("Probe", x=(typing.Annotated[(ann, *meta)] if meta else ann, ...))


def _accepts_json(ann, meta, token: str) -> bool:
    try:
        _probe(ann, meta).model_validate_json('{"x": %s}' % token)
        return True
    except ValidationError:
        return False


def _route_leaves():
    seen, out = set(), []
    for model in api.ROUTE_REQUEST_MODELS.values():
        for path, ann, meta, _, _ in _leaves(model):
            if path not in seen:
                seen.add(path)
                out.append((path, ann, meta))
    return out


def _raw_annotation(path: str) -> str:
    """The field's annotation as written in the source (the modules use `from __future__ import annotations`)."""
    owner, name = path.split(".")
    for model in api.ROUTE_REQUEST_MODELS.values():
        for m in _models_under(model):
            if m.__name__ == owner:
                for klass in m.__mro__:
                    if name in getattr(klass, "__annotations__", {}):
                        return str(klass.__annotations__[name])
    raise AssertionError(path)


def _models_under(tp, seen=None):
    seen = set() if seen is None else seen
    origin = typing.get_origin(tp)
    if origin is not None:
        for a in typing.get_args(tp):
            yield from _models_under(a, seen)
        return
    if isinstance(tp, type) and issubclass(tp, BaseModel) and tp not in seen:
        seen.add(tp)
        yield tp
        for f in tp.model_fields.values():
            yield from _models_under(f.annotation, seen)
            for m in f.metadata:
                yield from _models_under(m, seen)


INT_LEAVES = [(p, a, m) for p, a, m in _route_leaves() if a is int]
BOOL_LEAVES = [(p, a, m) for p, a, m in _route_leaves() if a is bool]


# ---- I1 strict ints --------------------------------------------------------------------------------------------------
def test_i1_the_walk_finds_the_known_int_leaves():
    known = {"OrderLineItem.quantity", "AffiliateAttribution.attribution_window_hours",
             "ChannelTouchpoint.touchpoint_sequence", "Subscription.renewal_interval_days"}
    assert known <= {p for p, _, _ in INT_LEAVES}


@pytest.mark.parametrize("path,ann,meta", INT_LEAVES, ids=[p for p, _, _ in INT_LEAVES])
def test_i1_every_route_int_leaf_is_exact_int(path, ann, meta):
    assert "ExactInt" in _raw_annotation(path), f"{path} must be declared with the shared zbm_schema.money.ExactInt"


@pytest.mark.parametrize("path,ann,meta", INT_LEAVES, ids=[p for p, _, _ in INT_LEAVES])
@pytest.mark.parametrize("token", ["1e0", "1.0", "1E+1", "2.0", "1.999999999999999e16", "48.0", '"1"', '"48"', "true"])
def test_i1_every_route_int_leaf_refuses_a_float_a_string_and_a_bool_from_json(path, ann, meta, token):
    model = _probe(ann, meta)
    model.model_validate_json('{"x": 1}')                     # the integer itself is accepted
    with pytest.raises(ValidationError):
        model.model_validate_json('{"x": %s}' % token)


@pytest.mark.parametrize("path,ann,meta", INT_LEAVES, ids=[p for p, _, _ in INT_LEAVES])
@pytest.mark.parametrize("value", [1.0, 2.0, "1", True, Decimal("1")])
def test_i1_every_route_int_leaf_refuses_a_non_int_in_python_mode(path, ann, meta, value):
    model = _probe(ann, meta)
    assert model(x=1).x == 1
    with pytest.raises(ValidationError):
        model(x=value)


def test_i1_exact_int_is_one_shared_strict_type():
    M = create_model("M", q=(zm.ExactInt, ...))
    assert M.model_validate_json('{"q": 7}').q == 7
    for tok in ("7.0", "7e0", '"7"', "false"):
        with pytest.raises(ValidationError):
            M.model_validate_json('{"q": %s}' % tok)


# ---- I2 no over-claim end to end -------------------------------------------------------------------------------------
P91_TOKEN = "1.999999999999999e16"            # exactly 19,999,999,999,999,990; the double is ...992


def _affiliate_order(i: int, qty: str, price: str = "0.05") -> dict:
    return {"order_id": f"o-{i}", "customer_id": "c-1", "placed_at": "2026-12-01T00:00:00Z", "status": "paid",
            "line_items": [{"sku": "A", "unit_price_usd": price, "quantity": "__Q%d__" % i}], "discounts": [],
            "affiliate": {"affiliate_id": "a1", "commission_rate_percent": 100,
                          "click_timestamp": "2026-10-01T00:00:00Z", "order_timestamp": "2026-12-01T00:00:00Z",
                          "attribution_window_hours": 1},
            "source_platform": "shopify", "recovery_attempted": False, "_q": qty}


def _body(orders: list[dict]) -> bytes:
    text = json.dumps({"client_id": "acme", "orders": [{k: v for k, v in o.items() if k != "_q"} for o in orders]})
    for i, o in enumerate(orders):
        text = text.replace('"__Q%d__"' % i, o["_q"])
    return text.encode()


@pytest.mark.parametrize("route", ORDER_ROUTES)
def test_i2_the_p91_body_is_a_coded_422_on_every_orders_route(route):
    r = _client().post(route, content=_body([_affiliate_order(i, P91_TOKEN) for i in range(3)]), headers=AUTH)
    assert r.status_code == 422, r.text[:300]
    assert r.json()["detail"][0]["type"] == "int_type" and P91_TOKEN not in r.text and "19999999999999992" not in r.text


def test_i2_the_same_quantity_as_an_integer_is_claimed_exactly():
    r = _client().post(AFFILIATE, content=_body([_affiliate_order(i, "19999999999999990") for i in range(3)]),
                       headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    found = r.json()
    findings = found.get("findings", found) if isinstance(found, dict) else found
    assert len(findings) == 3
    for f in findings:
        assert Decimal(f["recoverable_value"]["amount_usd"]) == Decimal("999999999999999.50")


def test_i2_randomised_no_dollar_figure_exceeds_price_times_quantity():
    """Random large quantities, prices and rates; integral-float spellings are refused, integer spellings are claimed
    at no more than rate x price x quantity (exact, to the cent)."""
    rng = random.Random(20261212)
    client = _client()
    for _ in range(12):
        orders, exact = [], {}
        for i in range(40):
            price = (Decimal(rng.randint(1, 99)) / 100).quantize(Decimal("0.01"))
            qty = rng.randint(1, min(10 ** rng.randint(1, 17) - 1, int(Decimal("999999999999999") / price)))
            rate = rng.choice([1, 10, 25, 50, 100])
            o = _affiliate_order(i, str(qty), str(price))
            o["affiliate"]["commission_rate_percent"] = rate
            orders.append(o)
            exact[f"o-{i}"] = (price * qty * rate / 100).quantize(Decimal("0.01"), rounding="ROUND_CEILING")
        r = client.post(AFFILIATE, content=_body(orders), headers=AUTH)
        assert r.status_code == 200, r.text[:300]
        found = r.json()
        for f in found.get("findings", found) if isinstance(found, dict) else found:
            if f.get("recoverable_value"):
                assert Decimal(f["recoverable_value"]["amount_usd"]) <= exact[f["entity_id"]]
        k = rng.randrange(40)
        q = orders[k]["_q"]
        spelled = rng.choice([f"{q}.0", f"{q}e0", f"{int(q) * 10}e-1", f'"{q}"'])
        orders[k] = dict(orders[k], _q=spelled)
        r = client.post(AFFILIATE, content=_body(orders), headers=AUTH)
        assert r.status_code == 422, (spelled, r.text[:200])


# ---- B1 strict bools -------------------------------------------------------------------------------------------------
def test_b1_the_walk_finds_the_known_bool_leaves():
    assert {"Order.recovery_attempted", "ServerSideAttributionEvent.pixel_attributed",
            "ServerSideAttributionEvent.server_confirmed", "ChannelTouchpoint.is_paid_channel",
            "ChannelTouchpoint.is_credited_conversion_channel", "PlatformConnectionStatus.client_reports_using_it",
            "PlatformConnectionStatus.integration_connected"} <= {p for p, _, _ in BOOL_LEAVES}


@pytest.mark.parametrize("path,ann,meta", BOOL_LEAVES, ids=[p for p, _, _ in BOOL_LEAVES])
def test_b1_every_route_bool_leaf_is_exact_bool(path, ann, meta):
    assert "ExactBool" in _raw_annotation(path), f"{path} must be declared with the shared zbm_schema.money.ExactBool"


@pytest.mark.parametrize("path,ann,meta", BOOL_LEAVES, ids=[p for p, _, _ in BOOL_LEAVES])
@pytest.mark.parametrize("token", ["0", "1", "1.0", "0.0", "1e0", "0e0", '"true"', '"false"', '"1"', '"yes"'])
def test_b1_every_route_bool_leaf_refuses_a_number_and_a_string(path, ann, meta, token):
    model = _probe(ann, meta)
    assert model.model_validate_json('{"x": true}').x is True and model.model_validate_json('{"x": false}').x is False
    with pytest.raises(ValidationError):
        model.model_validate_json('{"x": %s}' % token)
    with pytest.raises(ValidationError):
        model(x=json.loads(token))


def test_b1_a_numeric_recovery_flag_is_refused_over_http():
    order = {"order_id": "o1", "customer_id": "c1", "placed_at": "2026-12-01T00:00:00Z", "status": "abandoned_cart",
             "line_items": [{"sku": "A", "unit_price_usd": "10.00", "quantity": 1}], "source_platform": "shopify",
             "recovery_attempted": "__B__"}
    for tok, code in (("0", 422), ("1e0", 422), ('"false"', 422), ("false", 200)):
        body = json.dumps({"client_id": "acme", "orders": [order]}).replace('"__B__"', tok)
        r = _client().post("/agents/abandoned-cart-coverage/detect", content=body, headers=AUTH)
        assert r.status_code == code, (tok, r.text[:200])


# ---- C1 the cap counts what the schema accepts -----------------------------------------------------------------------
def _empirical_count(model) -> int:
    """JSON numbers with an exponent a legal instance of `model` can hold: each leaf is PROBED (a one-field model with
    the leaf's own annotation and constraints is fed every EXPONENT_TOKENS token); no type is assumed to count."""
    return sum(k for _, ann, meta, k, _ in _leaves(model)
               if any(_accepts_json(ann, meta, t) for t in EXPONENT_TOKENS))


@pytest.mark.parametrize("route", list(api.ROUTE_REQUEST_MODELS))
def test_c1_the_cap_counts_every_leaf_that_accepts_a_json_number(route):
    model = api.ROUTE_REQUEST_MODELS[route]
    assert request_limits.max_number_values(model) == _empirical_count(model)


def test_c1_the_cap_is_the_largest_route_count():
    expected = max(_empirical_count(m) for m in api.ROUTE_REQUEST_MODELS.values())
    assert api.MAX_SUSPECT_NUMBERS == expected == zm.DEFAULT_MAX_SUSPECT_NUMBERS
    lim = L
    assert expected == api.MAX_BATCH_ITEMS * (1 + lim.MAX_DISCOUNTS_PER_ORDER + 3)   # placed_at, rates, 2 timestamps


def test_c1_the_probe_sees_numbers_where_they_are_accepted():
    """The empirical count is not vacuous: a lax int, a lax bool, a float and a datetime each count; a strict int, a
    strict bool, a str and money do not."""
    from datetime import datetime
    from pydantic import AwareDatetime, Field

    class Leaf(BaseModel):
        a: float
        b: int = Field(ge=0, le=10)
        c: bool = False
        d: AwareDatetime
        e: datetime | None = None
        f: zm.ExactInt = Field(ge=0, le=10)
        g: zm.ExactBool = False
        h: str = ""
        i: zm.Money = None
    assert _empirical_count(Leaf) == 5 == request_limits.max_number_values(Leaf)


# ---- C2 legal bodies pass --------------------------------------------------------------------------------------------
def _max_batch(extra: str = "") -> bytes:
    item = {"sku": "A", "unit_price_usd": "1.00", "quantity": 1}
    order = {"order_id": "o-__N__", "customer_id": "c-1", "placed_at": "__TS__", "status": "paid",
             "line_items": [item] * L.MAX_LINE_ITEMS_PER_ORDER,
             "discounts": [{"code": "D%d" % k, "percent_off": "__R__"} for k in range(L.MAX_DISCOUNTS_PER_ORDER)],
             "affiliate": {"affiliate_id": "a1", "commission_rate_percent": "__R__", "click_timestamp": "__TS__",
                           "order_timestamp": "__TS__", "attribution_window_hours": 48},
             "source_platform": "shopify", "recovery_attempted": False}
    one = json.dumps(order).replace('"__R__"', "1.25e1").replace('"__TS__"', "1.7648e9")
    orders = ", ".join(one.replace("__N__", str(n)) for n in range(api.MAX_BATCH_ITEMS))
    return ('{"client_id": "acme", "orders": [%s]%s}' % (orders, extra)).encode()


def test_c2_the_largest_legal_batch_with_every_number_suspect_is_accepted_and_one_more_is_refused():
    body = _max_batch()
    api.OrdersRequest.model_validate_json(body)
    assert body.count(b"e1") + body.count(b"e9") == api.MAX_SUSPECT_NUMBERS
    zm.refuse_inexact_json_numbers(body, api.MAX_SUSPECT_NUMBERS, True)
    r = _client().post("/agents/discount-misuse/detect", content=body, headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    r = _client().post("/agents/discount-misuse/detect", content=_max_batch(', "zz": 1e0'), headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "suspect_number_limit"
