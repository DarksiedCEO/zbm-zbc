"""MQ-1 bounded work (money lane round 4, rt-siphon p64).

Rules, written before the fix:
  B1 cap from the schema: the most suspect numbers (JSON numbers with a fraction or exponent that a double may
     cut: an exponent, or 16+ digits) a LEGAL request body can hold is the count of numeric fields its schema admits
     at its list limits. Round 5 (rt-inquisitor p90): int, float and datetime fields all accept such a number
     (quantity 1e0), so all count. Round 6 (H-1, R-1): every int and bool leaf of a route is strict (ExactInt /
     ExactBool) and refuses one, so only float and datetime leaves count. For every route that is OrdersRequest:
     MAX_BATCH_ITEMS orders x (placed_at + 10 percent_off + affiliate rate, 2 timestamps) = 1,000 x 14 = 14,000.
  B2 a body at the cap is checked exactly and accepted; one more suspect number is refused with a coded 422
     (type "suspect_number_limit"), and the 422 never echoes the input.
  B3 bounded work: the exact check runs on at most cap tokens, whatever the body holds; no Python callback per
     number, no json.loads of the body.
  B4 strings never hide numbers and never count: escaped quotes and backslashes in keys or values are handled.
  B5 exactness is unchanged: every inexact rate is still refused, every exact rate still kept.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_SERVICE_TOKEN  # noqa: F401  (sets ZBM_SERVICE_TOKEN before api reads it)
import api
import request_limits
from zbm_schema import money as zm

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}", "Content-Type": "application/json"}
EXACT_SUSPECT = "0.30000000000000004"      # repr(0.1 + 0.2): 17 digits, exactly a double -> suspect, kept
INEXACT = "49.9999999999999999"            # a double cuts it to 50.0
ROUTE = "/agents/discount-misuse/detect"


@pytest.fixture
def client():
    return TestClient(api.app)


@pytest.fixture
def scan_path():
    """Round 4 ran these tests through four scan paths (quote parity, parity budget, strip, strip-joined). Round 5
    has one single-pass scanner and no other path (tests/test_mq1_r5_rules.py), so the fixture is that one path."""
    return "single-pass"


CAP = 14_000


# ---- B1 ------------------------------------------------------------------------------------------------------------

def test_cap_is_derived_from_the_schema_list_limits():
    lim = zm_limits()
    assert request_limits.max_number_values(api.OrdersRequest) == api.MAX_BATCH_ITEMS * (
        1 + lim.MAX_DISCOUNTS_PER_ORDER + 3) == CAP
    assert api.MAX_SUSPECT_NUMBERS == max(request_limits.max_number_values(m)
                                          for m in api.ROUTE_REQUEST_MODELS.values()) == CAP
    assert zm.DEFAULT_MAX_SUSPECT_NUMBERS == api.MAX_SUSPECT_NUMBERS


def zm_limits():
    from zbm_schema import limits
    return limits


def test_number_counter_counts_lists_optionals_and_nesting():
    from datetime import datetime
    from typing import Optional
    from pydantic import AwareDatetime, BaseModel, Field

    class Leaf(BaseModel):
        a: float
        b: Optional[float] = None
        c: int = Field(ge=0, le=10)
        d: AwareDatetime
        e: Optional[datetime] = None
        f: bool = False                 # round 6: a lax bool accepts 1e0 (True), so it counts
        g: str = ""                     # str and money refuse a JSON number: never counted
        h: zm.Money = None
        i: zm.ExactInt = Field(ge=0, le=10)    # strict int and bool refuse a JSON number: never counted
        j: zm.ExactBool = False

    class Root(BaseModel):
        x: float | None = None
        leaves: list[Leaf] = Field(max_length=7)
        one: Leaf
    assert request_limits.max_number_values(Leaf) == 6
    assert request_limits.max_number_values(Root) == 1 + 7 * 6 + 6


# ---- B2 ------------------------------------------------------------------------------------------------------------

def _body(n_suspect: int, token: str = EXACT_SUSPECT) -> str:
    return '{"client_id": "acme", "orders": [], "zz": [%s]}' % ", ".join([token] * n_suspect)


def test_a_body_at_the_cap_is_accepted_and_one_more_is_refused_function(scan_path):
    zm.refuse_inexact_json_numbers(_body(CAP))
    zm.refuse_inexact_json_numbers(_body(CAP).encode())
    with pytest.raises(zm.SuspectNumberLimitError) as e:
        zm.refuse_inexact_json_numbers(_body(CAP + 1).encode())
    assert e.value.code == "suspect_number_limit"
    assert isinstance(e.value, zm.InexactNumberError)
    zm.refuse_inexact_json_numbers(_body(12, "12.5") + " " * 10)  # short floats are never suspect
    zm.refuse_inexact_json_numbers('{"zz": [%s]}' % ", ".join(["12.5"] * 50_000))


def test_a_body_at_the_cap_is_accepted_and_one_more_is_refused_http(client):
    ok = client.post(ROUTE, content=_body(CAP), headers=AUTH)
    assert ok.status_code == 200, ok.text
    r = client.post(ROUTE, content=_body(CAP + 1), headers=AUTH)
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "suspect_number_limit"
    assert "0.3000" not in r.text
    inexact = client.post(ROUTE, content=_body(1, INEXACT), headers=AUTH)
    assert inexact.status_code == 422 and inexact.json()["detail"][0]["type"] == "value_error"


def test_a_legal_max_batch_whose_every_rate_is_suspect_is_accepted():
    order = {"order_id": "o-__N__", "customer_id": "c-1", "placed_at": "2026-12-01T00:00:00Z", "status": "paid",
             "line_items": [{"sku": "A", "unit_price_usd": "100.00", "quantity": 1}],
             "discounts": [{"code": "D%d" % k, "percent_off": "__R__"} for k in range(10)],
             "affiliate": {"affiliate_id": "a1", "commission_rate_percent": "__R__",
                           "click_timestamp": "2026-11-30T00:00:00Z", "order_timestamp": "2026-12-01T00:00:00Z",
                           "attribution_window_hours": 48},
             "source_platform": "shopify"}
    one = json.dumps(order).replace('"__R__"', EXACT_SUSPECT)
    text = '{"client_id": "acme", "orders": [%s]}' % ", ".join(one.replace("__N__", str(n)) for n in range(1000))
    assert text.count(EXACT_SUSPECT) == 11_000
    req = api.OrdersRequest.model_validate_json(text)      # the schema admits it ...
    assert req.orders[999].discounts[9].percent_off == 0.1 + 0.2
    zm.refuse_inexact_json_numbers(text, max_suspect=api.MAX_SUSPECT_NUMBERS)   # ... and so does MQ-1


# ---- B3 ------------------------------------------------------------------------------------------------------------

def test_work_is_bounded_by_the_cap(monkeypatch):
    calls = []
    real = zm._exact_number
    monkeypatch.setattr(zm, "_exact_number", lambda *a: calls.append(a) or real(*a))

    def no_parse(*a, **k):
        raise AssertionError("the body was parsed with json.loads")
    monkeypatch.setattr(zm.json, "loads", no_parse)
    with pytest.raises(zm.SuspectNumberLimitError):
        zm.refuse_inexact_json_numbers(_body(200_000).encode(), max_suspect=500)
    assert len(calls) <= 500
    calls.clear()
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(_body(3, INEXACT).encode())
    assert 1 <= len(calls) <= 3


def test_numbers_inside_strings_never_count_toward_the_cap(scan_path):
    s = '{"zz": [%s], "r": %s}' % (", ".join(['"%s"' % EXACT_SUSPECT] * 300), EXACT_SUSPECT)
    zm.refuse_inexact_json_numbers(s, max_suspect=1)
    with pytest.raises(zm.SuspectNumberLimitError):
        zm.refuse_inexact_json_numbers(s.replace('"%s"' % EXACT_SUSPECT, EXACT_SUSPECT, 2), max_suspect=1)


# ---- B4 ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    r'{"a\"": 49.9999999999999999}',                       # escaped quote in a key
    r'{"k": "x\\", "r": 49.9999999999999999}',              # escaped backslash closes the string
    r'{"k": "x\\\\\"", "r": 49.9999999999999999}',          # \\ \\ \" then the real close
    '{"k": "\\u0022", "r": [1, 49.9999999999999999]}',            # an escaped quote spelled \\u0022
    '{"k": "a", "b": "c", "r": -49.9999999999999999}',
    '{"r":49.9999999999999999}',
    '[49.9999999999999999]',
    '{"r": 4.99999999999999999e1}',
    '{"r": 1e400}',
    '{"r": [1, 2, 1E-400]}',
])
def test_strings_never_hide_an_inexact_number(text, scan_path):
    json.loads(text)  # each is valid JSON
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(text)
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(text.encode())


@pytest.mark.parametrize("text", [
    r'{"k": "\" 49.9999999999999999 \"", "r": 12.5}',
    r'{"k": "x\\\" 49.9999999999999999", "r": 1}',
    '{"k": "49.9999999999999999e5", "id": "123e4567-e89b-12d3"}',
    '{"n": 12345678901234567890123, "m": -99999999999999999}',   # integers are never checked (int fields keep them)
    '{"r": 0.1000000000000000, "s": 1.25e1, "t": 1e-05}',
])
def test_strings_and_integers_and_exact_rates_are_never_refused(text, scan_path):
    json.loads(text)
    zm.refuse_inexact_json_numbers(text)
    zm.refuse_inexact_json_numbers(text.encode())


def test_invalid_json_is_left_to_the_model_even_over_the_cap(scan_path):
    zm.refuse_inexact_json_numbers(b"not json " + b", ".join([INEXACT.encode()] * 20), max_suspect=5)
    zm.refuse_inexact_json_numbers('{"r": 49.9999999999999999,}')       # trailing comma: the model refuses it


def test_the_fast_path_never_skips_a_number_the_exact_check_refuses():
    """Property (as probe p61's prefilter section): over random number spellings, every token the exact check
    refuses is matched by the suspect pattern, and every refused token is refused by the full function."""
    import random
    rng = random.Random(4)
    for _ in range(20_000):
        nd = rng.randint(1, 22)
        digits = rng.choice("123456789") + "".join(rng.choice("0123456789") for _ in range(nd - 1))
        p = rng.randint(1, nd)
        tok = digits if p == nd else digits[:p] + "." + digits[p:]
        if rng.random() < 0.3:
            tok += rng.choice("eE") + rng.choice(["", "-", "+"]) + str(rng.randint(0, 400))
        if rng.random() < 0.3:
            tok = "-" + tok
        if "." not in tok and "e" not in tok.lower():
            continue
        try:
            zm._exact_json_float(tok)
            inexact = False
        except zm.InexactNumberError:
            inexact = True
        text = '{"a": [1, %s]}' % tok
        if inexact:
            assert zm._SUSPECT_TEXT.search(text) and zm._SUSPECT_TEXT.search(text).group() == tok, tok
            with pytest.raises(zm.InexactNumberError):
                zm.refuse_inexact_json_numbers(text)


def test_the_scan_stops_at_an_unterminated_string_and_reads_between_strings():
    def suspects(raw, cap=9):
        try:
            zm.refuse_inexact_json_numbers(raw, cap, True)
            return "ok"
        except zm.SuspectNumberLimitError:
            return "limit"
    assert suspects(b'1.5e5 "abc 2.5e5', 1) == "ok"                 # after an unterminated string nothing counts
    assert suspects(b'"a" 1.5e5 "b" 2.5e5', 1) == "limit"           # numbers between strings count
    assert suspects('"1.5e5"', 0) == "ok" and suspects('2.5e5', 0) == "limit"


def test_known_json_skips_the_second_parse_on_the_http_path_and_the_model_path(client, monkeypatch):
    """C5 for the commit claim 'no second parse': the model already parsed the text, so MQ-1 never calls from_json."""
    def no_second_parse(*a, **k):
        raise AssertionError("the body was parsed a second time")
    monkeypatch.setattr(zm, "from_json", no_second_parse)
    r = client.post(ROUTE, content=_body(1, INEXACT), headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "value_error"
    from pydantic import ValidationError
    from zbm_schema import DiscountApplication
    with pytest.raises(ValidationError):
        DiscountApplication.model_validate_json('{"code": "X", "percent_off": %s}' % INEXACT)


def test_number_counter_reads_annotated_fields():
    from typing import Annotated
    from pydantic import BaseModel, Field

    class A(BaseModel):          # pydantic strips a top-level Annotated; a nested one reaches the counter as is
        r: Annotated[float, Field(ge=0)]
        rs: list[Annotated[float, Field(ge=0)]] = Field(max_length=3)
        o: Annotated[float, Field(ge=0)] | None = None
    assert request_limits.max_number_values(A) == 1 + 3 + 1


def test_exact_float_returns_the_double():
    assert zm._exact_json_float("12.5") == 12.5 and zm._exact_json_float("0.30000000000000004") == 0.1 + 0.2


@pytest.mark.parametrize("text", ["49.9999999999999999", "1e400", "-1E-400", " 49.9999999999999999"])
def test_a_top_level_number_is_checked(text, scan_path):
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(text)
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(text.encode())


def test_nan_elsewhere_does_not_skip_the_check():
    """The model reads NaN (pydantic accepts it in JSON), so the validity check must too."""
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers('{"zz": NaN, "r": 49.9999999999999999}')
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(b'[Infinity, -Infinity, 1e400]')


def test_the_scan_stops_at_cap_plus_one_and_checks_none(monkeypatch):
    calls = []
    real = zm._exact_number
    monkeypatch.setattr(zm, "_exact_number", lambda *a: calls.append(a) or real(*a))
    text = b'1.5e1 "a" 2.5e1 "b" 3.5e1 "c" 4.5e1 "d" 49.9999999999999999'
    with pytest.raises(zm.SuspectNumberLimitError):
        zm.refuse_inexact_json_numbers(text, 1, True)
    assert calls == []                                               # refused before any number is checked
    zm.refuse_inexact_json_numbers(text.rsplit(b' "d" ', 1)[0], 4, True)   # exactly the cap: all 4 checked, kept
    assert len(calls) == 4
