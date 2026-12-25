"""MQ-1 round 5 rules (money lane, Dec 11 2026; Falcon doctrine: rules before code). Written against
the red team on e6aaff91 (rt-siphon p87/p86, rt-gremlin p80/p84/p81, rt-inquisitor p90, rt-mutagen p85).

  M1 memory (C3, structural): the exact-rate check's peak traced allocation is at most 2x the body on the
     p87 body and every rt-siphon shape, and it does not grow with the body (a full-size body peaks no
     higher than a quarter-size one, plus 1 MiB): extra memory is O(cap), never O(body).
  T1 time (C3, structural): the check takes at most 2x the pydantic model parse of the same body on the
     p64 shape, short ints and 7-digit ints. Two shapes cannot meet 2x on GitHub's runners and are reported, not
     hidden: 17-digit strings (x1.5-x3.3 measured; bar 3.5x) and one huge fraction (pinned to a constant number
     of C passes instead).
  T2 linear: on every hostile shape, valid JSON or not, a full-size body costs at most 8x a quarter-size
     one (4x is linear, 16x quadratic), so no input makes the scan backtrack.
  E1 equivalence: the check gives the same verdict as a json.loads(parse_float=Decimal) reference on
     random bodies (the full 180,000-body run is rt-gremlin p81; this is the in-suite sample).
  H1 strict rates (C8): every float field of every model a route reads refuses a string, in JSON and
     Python mode ("49.9999999999999999" sent as a string was accepted as 50.0, one cent over at MAX_MONEY).
  R1 no 500 (C2): a suspect number Decimal cannot build (0e-99999999999999999999) is a coded 422 that never
     echoes it on the HTTP path, and a ValidationError on the model path; the check raises only
     InexactNumberError.
  R2 legal bodies pass (C8 over-refusal): the cap counts every leaf that accepts a JSON number with a fraction or
     exponent (round 6: found by probing each leaf; float and datetime fields accept 1e0 / 1.7e9, while ints and
     bools are strict and refuse them), so rt-inquisitor p90's batch (with an integer quantity) is accepted.
  K1 survivor 2b42: a suspect token straight after a closing quote is checked (known_json=True).
"""
from __future__ import annotations

import gc
import json
import math
import random
import re
import time
import tracemalloc
import types
import typing
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError, create_model

from conftest import TEST_SERVICE_TOKEN  # noqa: F401  (sets ZBM_SERVICE_TOKEN before api reads it)
import api
import rr_recheck
from zbm_schema import AffiliateAttribution, DiscountApplication
from zbm_schema import money as zm

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}", "Content-Type": "application/json"}
ROUTE = "/agents/discount-misuse/detect"
LIMIT = 36_700_160          # the OrdersRequest route's body limit
HEAD, TAIL = b'{"client_id": "acme", "orders": [], "zz": [', b"]}"


def _fill(item: bytes, size: int = LIMIT, last: bytes | None = None) -> bytes:
    last = last if last is not None else item.rstrip(b",")
    n = (size - len(HEAD) - len(TAIL) - len(last)) // len(item)
    return HEAD + item * n + last + TAIL


def _huge_fraction(size: int = LIMIT) -> bytes:
    return HEAD + b"1." + b"1" * (size - len(HEAD) - len(TAIL) - 4) + TAIL


# rt-siphon p86 shapes plus p87's body (all accepted by api.OrdersRequest: the payload is in an ignored key).
SHAPES = {
    "short_ints": lambda size: _fill(b"1,", size),
    "ints_7": lambda size: _fill(b"1234567,", size),
    "str17_digits": lambda size: _fill(b'"12345678901234567",', size),
    "str4_digits_split": lambda size: _fill(b'"1234",', size),
    "str2_letters_parity": lambda size: _fill(b'"ab",', size),
    "p87_parity_budget_fallback": lambda size: _fill(b'"1e5","","","",', size, last=b'""'),
    "escaped_runs": lambda size: _fill(b'"\\\\\\"1e5",', size),
    "p64_exact_16digit_floats": lambda size: _fill(b"0.5000000000000000,", size),
    "one_huge_fraction": _huge_fraction,
}

# Not JSON (the model refuses them first on every real path), but the function promises linear work on any input.
HOSTILE_INVALID = {
    "unterminated_escaped_quotes": lambda size: b'"' + b'\\"' * ((size - 1) // 2),
    "malformed_long_numbers": lambda size: (b"1" * 999 + b". ") * (size // 1001),
    "minus_runs": lambda size: b"-" * size,
    "dangling_backslashes": lambda size: b'"a\\' * (size // 3),
    "fraction_then_dot": lambda size: b"1." + b"1" * (size - 3) + b".",
}


def _check(raw) -> str:
    try:
        zm.refuse_inexact_json_numbers(raw, api.MAX_SUSPECT_NUMBERS, True)
        return "ok"
    except zm.SuspectNumberLimitError:
        return "limit"
    except zm.InexactNumberError:
        return "inexact"


def _peak(fn) -> int:
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _best(fn, n: int = 3) -> float:
    best = math.inf
    for _ in range(n):
        gc.collect()
        t = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t)
    return best


# ---- M1 memory -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(SHAPES))
def test_m1_peak_memory_is_at_most_twice_the_body_and_does_not_grow_with_it(name):
    full = SHAPES[name](LIMIT)
    api.OrdersRequest.model_validate_json(full)          # a legal-size body the model accepts
    peak_full = _peak(lambda: _check(full))
    assert peak_full <= 2 * len(full), f"{name}: peak {peak_full} > 2 x body {len(full)}"
    quarter = SHAPES[name](LIMIT // 4)
    peak_quarter = _peak(lambda: _check(quarter))
    assert peak_full <= peak_quarter + 2**20, f"{name}: peak grows with the body ({peak_quarter} -> {peak_full})"


@pytest.mark.parametrize("name", sorted(HOSTILE_INVALID))
def test_m1_peak_memory_on_invalid_text_does_not_grow_with_it(name):
    full, quarter = HOSTILE_INVALID[name](LIMIT), HOSTILE_INVALID[name](LIMIT // 4)
    peak_full, peak_quarter = _peak(lambda: _check(full)), _peak(lambda: _check(quarter))
    assert peak_full <= 2 * len(full) and peak_full <= peak_quarter + 2**20, (name, peak_quarter, peak_full)


# ---- T1 / T2 time --------------------------------------------------------------------------------------------------
T1_SHAPES = ["p64_exact_16digit_floats", "short_ints", "str17_digits", "ints_7"]


def _interleaved_best(a, b, n: int = 5) -> tuple[float, float]:
    """Best of n for two functions, measured alternately so a noisy neighbour slows both alike."""
    ta = tb = math.inf
    for _ in range(n):
        ta = min(ta, _best(a, 1))
        tb = min(tb, _best(b, 1))
    return ta, tb


# The 2x target holds on GitHub's runners for three shapes. 17-digit strings does NOT reliably meet it (reported, not
# hidden): pydantic skips an ignored string in ~15 ns while the scanner's per-string step costs ~45 ns, so GitHub runs
# measured x1.5-x3.3 (runs 48945572090 x3.33, 48947540224 pass, 48952831906 x2.99). Its bar is the measured worst
# plus margin, so a regression past it still fails.
T1_BARS = {"p64_exact_16digit_floats": 2.0, "short_ints": 2.0, "ints_7": 2.0, "str17_digits": 3.5}


@pytest.mark.parametrize("name", T1_SHAPES)
def test_t1_check_costs_at_most_twice_the_model_parse(name):
    raw = SHAPES[name](LIMIT)
    parse, check = _interleaved_best(lambda: api.OrdersRequest.model_validate_json(raw), lambda: _check(raw))
    bar = T1_BARS[name]
    assert check <= bar * parse, f"{name}: check {check:.3f}s vs parse {parse:.3f}s (x{check / parse:.2f} > x{bar})"


def test_t1_one_huge_fraction_costs_a_constant_number_of_c_passes():
    """The one shape that cannot meet 2x the parse (round 5, measured and reported, not hidden): pydantic reads a
    36 MB number in ~0.02-0.03 s, while the check must read all its digits to know it is suspect (the capture) and
    once more to read its parts in place: 2 C passes over the digits, ~3.5x the parse on GitHub's runners. The bound
    pinned here is structural: at most 4 single C passes over the same digits (`[0-9.]*+`, the class the scanner
    reads them with), so the cost is a constant number of passes, linear in the number's length."""
    raw = SHAPES["one_huge_fraction"](LIMIT)
    one_pass = re.compile(rb"[0-9.]*+")
    single, check = _interleaved_best(lambda: one_pass.match(raw, len(HEAD)), lambda: _check(raw))
    assert check <= 4 * single, f"check {check:.3f}s vs one C pass {single:.3f}s (x{check / single:.2f})"


@pytest.mark.parametrize("name", sorted(SHAPES) + sorted(HOSTILE_INVALID))
def test_t2_work_is_linear_in_the_body(name):
    make = SHAPES.get(name) or HOSTILE_INVALID[name]
    full, quarter = make(LIMIT), make(LIMIT // 4)
    t_quarter, t_full = _interleaved_best(lambda: _check(quarter), lambda: _check(full), 3)
    assert t_full <= 8 * t_quarter + 0.05, f"{name}: quarter {t_quarter:.3f}s -> full {t_full:.3f}s"


# ---- E1 equivalence ------------------------------------------------------------------------------------------------
_rng = random.Random(20261211)
_POOL = ["1", "0", "-0", "12.5", "49.9999999999999999", "4.99999999999999999e1", "1e2", "1E-5", "-1.5e+3",
         "0.1000000000000000", "0.10000000000000001", "33.333333333333336", "1234567890123456.5", "1e400",
         "-1e-400", "100.00000000000000", "5e-324", "1.0e0", "123456789012345678901234567890", "-0.0", "0e0",
         "1.7976931348623157e308", "1.00000000000000011", "0.000000000000000000000000000000000001e36",
         "100000000000000000000.0", "1000000000000000000000000.5e-5"]
_STR = ['\\', '"', '1', '.', 'e', '-', '5', 'a', ' ', '١', '\n', ':', ',', '[', '{']


def _number() -> str:
    if _rng.random() < 0.6:
        return _rng.choice(_POOL)
    digits = "".join(_rng.choice("0123456789") for _ in range(_rng.randint(1, 22)))
    if len(digits) > 1 and digits[0] == "0":
        digits = "1" + digits[1:]
    p = _rng.randint(0, len(digits))
    tok = digits if p in (0, len(digits)) else digits[:p] + "." + digits[p:]
    if _rng.random() < 0.3:
        tok += _rng.choice("eE") + _rng.choice(["", "-", "+"]) + str(_rng.randint(0, 400))
    return ("-" + tok) if _rng.random() < 0.3 else tok


def _string() -> str:
    s = "".join(_rng.choice(_STR) for _ in range(_rng.randint(0, 12)))
    if _rng.random() < 0.4:
        s += _number() + "\\" * _rng.randint(0, 3) + '"' * _rng.randint(0, 2)
    return json.dumps(s, ensure_ascii=_rng.random() < 0.5)


def _value(depth: int = 0) -> str:
    r = _rng.random()
    if depth > 4 or r < 0.35:
        return _number()
    if r < 0.6:
        return _string()
    if r < 0.8:
        return "[" + ",".join(_value(depth + 1) for _ in range(_rng.randint(0, 5))) + "]"
    return "{" + ",".join(f"{_string()}: {_value(depth + 1)}" for _ in range(_rng.randint(0, 5))) + "}"


def _reference(text: str, cap: int) -> str:
    tokens: list[str] = []
    json.loads(text, parse_float=lambda t: tokens.append(t) or Decimal(t))
    suspect = [t for t in tokens if "e" in t or "E" in t or sum(c.isdigit() for c in t) >= 16]
    if len(suspect) > cap:
        return "limit"
    flagged = [t for t in tokens if not math.isfinite(float(t)) or Decimal(repr(float(t))) != Decimal(t)]
    return "inexact" if flagged else "ok"


def test_e1_verdicts_match_the_json_decimal_reference_on_random_bodies():
    mismatches = []
    for _ in range(3000):
        text = _value()
        cap = _rng.choice([0, 1, 2, 5, 11000])
        want = _reference(text, cap)
        for raw in (text, text.encode("utf-8")):
            try:
                zm.refuse_inexact_json_numbers(raw, cap, True)
                got = "ok"
            except zm.SuspectNumberLimitError:
                got = "limit"
            except zm.InexactNumberError:
                got = "inexact"
            if got != want:
                mismatches.append((text[:120], type(raw).__name__, cap, want, got))
    assert not mismatches, mismatches[:5]


# ---- H1 strict rates -----------------------------------------------------------------------------------------------
def _unwrap(tp):
    """Yield the leaf types under Annotated / Optional / unions / lists."""
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        yield from _unwrap(typing.get_args(tp)[0])
    elif origin in (typing.Union, types.UnionType, list):
        for a in typing.get_args(tp):
            yield from _unwrap(a)
    else:
        yield tp


def _float_fields(model: type[BaseModel], seen: set | None = None) -> list[tuple[type[BaseModel], str]]:
    seen = set() if seen is None else seen
    if model in seen:
        return []
    seen.add(model)
    found = []
    for name, f in model.model_fields.items():
        for leaf in _unwrap(f.annotation):
            if leaf is float:
                found.append((model, name))
            elif isinstance(leaf, type) and issubclass(leaf, BaseModel):
                found.extend(_float_fields(leaf, seen))
    return found


# A minimal valid instance of every model that holds a float field; a new such model must be added here.
_MINIMAL = {
    DiscountApplication: {"code": "SAVE"},
    AffiliateAttribution: {"affiliate_id": "a1", "click_timestamp": "2026-11-30T00:00:00Z",
                           "order_timestamp": "2026-12-01T00:00:00Z", "attribution_window_hours": 48},
}
# The re-check route's subclasses (integration-8 merge): same fields.
_MINIMAL[rr_recheck.StrictDiscount] = _MINIMAL[DiscountApplication]
_MINIMAL[rr_recheck.StrictAffiliate] = _MINIMAL[AffiliateAttribution]


def _all_route_float_fields():
    out = []
    for model in api.ROUTE_REQUEST_MODELS.values():
        for item in _float_fields(model):
            if item not in out:
                out.append(item)
    return out


def test_h1_the_walk_finds_the_known_rate_fields():
    found = {(m.__name__, n) for m, n in _all_route_float_fields()}
    assert {("DiscountApplication", "percent_off"), ("AffiliateAttribution", "commission_rate_percent")} <= found


@pytest.mark.parametrize("model,name", _all_route_float_fields(), ids=lambda x: getattr(x, "__name__", x))
@pytest.mark.parametrize("text", ["12.5", "49.9999999999999999", " 49.9999999999999999", "4.99999999999999999e1"])
def test_h1_every_route_float_field_refuses_a_string(model, name, text):
    assert model in _MINIMAL, f"{model.__name__} holds a float field: add a minimal valid instance to _MINIMAL"
    base = dict(_MINIMAL[model])
    model.model_validate_json(json.dumps({**base, name: 12.5}))          # the number itself is accepted
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps({**base, name: text}))
    with pytest.raises(ValidationError):
        model.model_validate({**base, name: text})


def test_h1_a_string_rate_is_refused_over_http():
    order = {"order_id": "o1", "customer_id": "c1", "placed_at": "2026-12-01T00:00:00Z", "status": "completed",
             "line_items": [{"sku": "A", "unit_price_usd": "999999999999999.99", "quantity": 1}],
             "discounts": [{"code": "HALF", "percent_off": "49.9999999999999999"}], "source_platform": "shopify"}
    r = TestClient(api.app).post(ROUTE, content=json.dumps({"client_id": "acme", "orders": [order]}), headers=AUTH)
    assert r.status_code == 422 and "49.9999999999999999" not in r.text


# ---- R1 no 500 -----------------------------------------------------------------------------------------------------
HUGE_EXPONENTS = ["0e-99999999999999999999", "1e-99999999999999999999", "1.5e-123456789012345678901234567890",
                  "-0.0e99999999999999999999", "1e" + "9" * 5000]


@pytest.mark.parametrize("tok", HUGE_EXPONENTS, ids=lambda t: t[:24])
def test_r1_a_number_decimal_cannot_build_is_a_refusal_never_a_crash(tok):
    body = '{"code": "HALF", "percent_off": %s}' % tok
    for raw in (body, body.encode()):
        for known in (True, False):
            with pytest.raises(zm.InexactNumberError):
                zm.refuse_inexact_json_numbers(raw, 10, known)
    with pytest.raises(ValidationError):
        DiscountApplication.model_validate_json(body)


@pytest.mark.parametrize("tok", HUGE_EXPONENTS[:3], ids=lambda t: t[:24])
def test_r1_http_answers_a_coded_422_without_echoing_the_number(tok):
    order = {"order_id": "o1", "customer_id": "c1", "placed_at": "2026-12-01T00:00:00Z", "status": "completed",
             "line_items": [{"sku": "A", "unit_price_usd": "10.00", "quantity": 1}],
             "discounts": [{"code": "HALF", "percent_off": "__T__"}], "source_platform": "shopify"}
    body = json.dumps({"client_id": "acme", "orders": [order]}).replace('"__T__"', tok)
    r = TestClient(api.app, raise_server_exceptions=False).post(ROUTE, content=body, headers=AUTH)
    assert r.status_code == 422, r.text[:200]
    assert r.json()["detail"][0]["type"] and tok[:12] not in r.text


# ---- R2 legal bodies pass ------------------------------------------------------------------------------------------
def _numeric_leaves(tp, meta=()) -> int:
    """Independent count of the JSON numbers with an exponent a legal body can hold, at list limits. Round 6 (R-3):
    each leaf is PROBED with JSON numbers that carry an exponent (a one-field model with the leaf's own annotation
    and constraints); no leaf type is assumed to count, so a bool or int that accepts 1e0 is counted and a strict
    one is not. (Round 5 hard-coded the code's own type set here, so it could not see the bool leaves.)"""
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        base, *extra = typing.get_args(tp)
        return _numeric_leaves(base, (*meta, *extra))
    if origin in (typing.Union, types.UnionType):
        return max(_numeric_leaves(a, meta) for a in typing.get_args(tp) if a is not type(None))
    if origin is list:
        n = min(m.max_length for m in _meta_flat(meta) if hasattr(m, "max_length") and m.max_length is not None)
        return n * _numeric_leaves(typing.get_args(tp)[0])
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return sum(_numeric_leaves(f.annotation, (f,)) for f in tp.model_fields.values())
    flat = tuple(_meta_flat(meta))
    probe = create_model("Probe", x=(typing.Annotated[(tp, *flat)] if flat else tp, ...))
    for tok in ("1e0", "1E+1", "1.7648e9", "0e0"):
        try:
            probe.model_validate_json('{"x": %s}' % tok)
            return 1
        except ValidationError:
            pass
    return 0


def _meta_flat(meta):
    for m in meta:
        if hasattr(m, "metadata"):
            yield from _meta_flat(m.metadata)
        else:
            yield m


def test_r2_the_cap_counts_every_numeric_leaf_of_every_route():
    expected = max(_numeric_leaves(m) for m in api.ROUTE_REQUEST_MODELS.values())
    assert api.MAX_SUSPECT_NUMBERS == expected == zm.DEFAULT_MAX_SUSPECT_NUMBERS


def _p90_body(quantity: str = "1") -> str:
    order = {"order_id": "o-__N__", "customer_id": "c-1", "placed_at": "2026-12-01T00:00:00Z", "status": "paid",
             "line_items": [{"sku": "A", "unit_price_usd": "100.00", "quantity": "__Q__"}],
             "discounts": [{"code": "D%d" % k, "percent_off": "__R__"} for k in range(10)],
             "affiliate": {"affiliate_id": "a1", "commission_rate_percent": "__R__",
                           "click_timestamp": "2026-11-30T00:00:00Z", "order_timestamp": "2026-12-01T00:00:00Z",
                           "attribution_window_hours": 48},
             "source_platform": "shopify"}
    one = json.dumps(order).replace('"__R__"', "12.500000000000000").replace('"__Q__"', quantity)
    return '{"client_id": "acme", "orders": [%s]}' % ", ".join(one.replace("__N__", str(n)) for n in range(1000))


def test_r2_p90_legal_batch_is_accepted_over_http():
    body = _p90_body()
    api.OrdersRequest.model_validate_json(body)
    r = TestClient(api.app).post(ROUTE, content=body.encode(), headers=AUTH)
    assert r.status_code == 200, r.text[:200]
    # Round 6 (H-1): p90 wrote quantity as 1e0; a quantity is now a strict int, so that body is a coded 422 for the
    # quantity itself (int_type), never the suspect-number cap.
    r = TestClient(api.app).post(ROUTE, content=_p90_body("1e0").encode(), headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "int_type", r.text[:200]


def test_r2_a_legal_batch_with_every_numeric_leaf_suspect_is_accepted():
    """Every leaf that accepts a JSON number (timestamps, rates) written with an exponent, at list limits: the cap must
    admit it. Round 6: ints and bools are strict (ExactInt / ExactBool), so quantity and the window are integers."""
    item = {"sku": "A", "unit_price_usd": "1.00", "quantity": 1}
    order = {"order_id": "o-__N__", "customer_id": "c-1", "placed_at": "__TS__", "status": "paid",
             "line_items": [item] * 50,
             "discounts": [{"code": "D%d" % k, "percent_off": "__R__"} for k in range(10)],
             "affiliate": {"affiliate_id": "a1", "commission_rate_percent": "__R__", "click_timestamp": "__TS__",
                           "order_timestamp": "__TS__", "attribution_window_hours": 48},
             "source_platform": "shopify"}
    one = json.dumps(order).replace('"__R__"', "1.25e1").replace('"__TS__"', "1.7648e9")
    body = '{"client_id": "acme", "orders": [%s]}' % ", ".join(one.replace("__N__", str(n)) for n in range(1000))
    api.OrdersRequest.model_validate_json(body)
    assert _check(body.encode()) == "ok"
    assert _check(body.encode()[:-2] + b', "zz": 1e0}') == "limit"      # one more suspect than any legal body


# ---- K1 survivor 2b42 ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ['"a"49.9999999999999999', b'"a"49.9999999999999999', '"\\""49.9999999999999999'])
def test_k1_a_number_straight_after_a_closing_quote_is_checked(raw):
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(raw, 10, True)


# ---- end to end: every POST /agents/* route that reads orders ------------------------------------------------------
ORDER_ROUTES = [path for path, model in api.ROUTE_REQUEST_MODELS.items() if issubclass(model, api.OrdersRequest)]


def _orders_body(rate: str, field: str) -> bytes:
    order = {"order_id": "o1", "customer_id": "c1", "placed_at": "2026-12-01T00:00:00Z", "status": "completed",
             "line_items": [{"sku": "A", "unit_price_usd": "400.00", "quantity": 1}],
             "discounts": [{"code": "HALF", "percent_off": 10}], "source_platform": "shopify",
             "affiliate": {"affiliate_id": "a1", "commission_rate_percent": 10,
                           "click_timestamp": "2026-11-30T00:00:00Z", "order_timestamp": "2026-12-01T00:00:00Z",
                           "attribution_window_hours": 48}}
    if field == "percent_off":
        order["discounts"][0]["percent_off"] = "__RATE__"
    else:
        order["affiliate"]["commission_rate_percent"] = "__RATE__"
    return json.dumps({"client_id": "acme", "orders": [order]}).replace('"__RATE__"', rate).encode()


@pytest.mark.parametrize("route", ORDER_ROUTES)
@pytest.mark.parametrize("field", ["percent_off", "commission_rate_percent"])
def test_e2e_every_orders_route_keeps_exact_rates_and_refuses_cut_or_string_ones(route, field):
    assert len(ORDER_ROUTES) == 3
    client = TestClient(api.app, raise_server_exceptions=False)
    for rate in ("12.5", "1.25e1", "12.500000000000000"):                  # exact: accepted
        r = client.post(route, content=_orders_body(rate, field), headers=AUTH)
        assert r.status_code == 200, (rate, r.text[:200])
    for rate in ('"12.5"', "49.9999999999999999", '"49.9999999999999999"', "0e-99999999999999999999"):
        r = client.post(route, content=_orders_body(rate, field), headers=AUTH)
        assert r.status_code == 422 and r.json()["detail"][0]["type"], (rate, r.status_code, r.text[:200])
        assert rate.strip('"') not in r.text


# ---- X: the exact check itself, token by token (rules the differential cannot reach often enough) -----------------
@pytest.mark.parametrize("tok,want", [
    ("12.5", 12.5), ("-12.5", -12.5), ("1.5e-3", 0.0015), ("1.5E+3", 1500.0), ("2e-308", 2e-308),
    ("100000000000000000000.0", 1e20), ("0.000000000000000000000000000000000001e36", 1.0),
    ("0.30000000000000004", 0.1 + 0.2), ("33333333333333336e-15", 33.333333333333336),
    ("1e-0000000000001", 0.1), ("1e0000000000", 1.0), ("0e-999999999", 0.0), ("5e-324", 5e-324),
])
def test_x_an_exact_token_returns_its_double(tok, want):
    for raw in (tok, tok.encode()):
        got = zm._exact_token(raw, 0, len(raw))
        assert got == want and type(got) is float, (raw, got)
    assert zm._exact_json_float(tok) == want


def test_x_a_zero_keeps_its_sign():
    assert math.copysign(1, zm._exact_json_float("-0.0e5")) == -1
    assert math.copysign(1, zm._exact_json_float("0e0")) == 1 and zm._exact_json_float("0.000") == 0.0


@pytest.mark.parametrize("tok", [
    "1000000000000000000005.0",        # an 18th+ significant digit in the integer part
    "0.50000000000000000001",          # ... in the fraction
    "12345678901234567.05",            # ... just across the point
    "123456789012345670000000001e-5",  # ... integer part only, with an exponent
    "2e+308", "1e400", "-1e-400",      # out of a double's range
    "0e-1000000000",                   # an exponent of 10 digits
    "0.12345678901234567891",
])
def test_x_an_inexact_token_is_refused(tok):
    for raw in (tok, tok.encode()):
        with pytest.raises(zm.InexactNumberError):
            zm._exact_token(raw, 0, len(raw))


@pytest.mark.parametrize("tok", ["abc", "1.5x", "", "-", "1.", "e5"])
def test_x_text_that_is_not_one_number_is_refused_not_crashed(tok):
    with pytest.raises(zm.InexactNumberError):
        zm._exact_json_float(tok)
    with pytest.raises(zm.InexactNumberError):
        zm._exact_token(tok.encode(), 0, len(tok))


def test_x_a_failing_float_or_decimal_construction_is_a_refusal(monkeypatch):
    from decimal import InvalidOperation

    def broken(*a, **k):
        raise InvalidOperation("planted")
    monkeypatch.setattr(zm, "Decimal", broken)
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(b'[1.5e5]', 10, True)


def test_x_every_suspect_number_is_checked_not_just_the_first():
    for raw in ('[1.5e1, 2.5e1, 49.9999999999999999]', b'{"a": 1.5e1, "b": [2.5e1, 1e400]}'):
        with pytest.raises(zm.InexactNumberError):
            zm.refuse_inexact_json_numbers(raw, 3, True)


class _CountingScan:
    def __init__(self, real):
        self.real, self.suspects = real, 0

    def finditer(self, raw):
        for m in self.real.finditer(raw):
            self.suspects += m.start("suspect") >= 0
            yield m


def test_x_the_scan_stops_at_cap_plus_one_suspect_numbers(monkeypatch):
    counter = _CountingScan(zm._SCAN_BYTES)
    monkeypatch.setattr(zm, "_SCAN_BYTES", counter)
    with pytest.raises(zm.SuspectNumberLimitError):
        zm.refuse_inexact_json_numbers(b"[" + b", ".join([b"1.5e1"] * 50) + b"]", 3, True)
    assert counter.suspects == 4


@pytest.mark.parametrize("value,ok", [(0, True), (100, True), (12.5, True), (-0.5, False), (100.5, False),
                                      (float("nan"), False), (float("inf"), False), (True, False), ("12.5", False)])
def test_x_exact_rate_bounds_and_strictness(value, ok):
    for model, base, name in ((DiscountApplication, {"code": "X"}, "percent_off"),
                              (AffiliateAttribution, _MINIMAL[AffiliateAttribution], "commission_rate_percent")):
        if ok:
            assert getattr(model.model_validate({**base, name: value}), name) == value
        else:
            with pytest.raises(ValidationError):
                model.model_validate({**base, name: value})
    for text in ("NaN", "Infinity", "-0.5", "100.5"):
        with pytest.raises(ValidationError):
            DiscountApplication.model_validate_json('{"code": "X", "percent_off": %s}' % text)
