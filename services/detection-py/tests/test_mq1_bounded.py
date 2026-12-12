"""MQ-1 bounded work (money lane round 4, rt-siphon p64).

Rules, written before the fix:
  B1 cap from the schema: the most suspect numbers (JSON floats a double may cut: an exponent, or 16+ digits) a
     LEGAL request body can hold is the count of float fields its schema admits at its list limits. For every route
     that is OrdersRequest: MAX_BATCH_ITEMS orders x (MAX_DISCOUNTS_PER_ORDER percent_off + 1 affiliate
     commission_rate_percent) = 1,000 x 11 = 11,000.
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


@pytest.fixture(params=["parity", "parity-budget-0", "strip", "strip-joined"])
def scan_path(request, monkeypatch):
    """Run a test through every scan path: quote parity, parity giving up at once, removing strings first (pieces
    scanned one by one), and removing strings first with the pieces joined into one text."""
    monkeypatch.setattr(zm, "_prefer_parity", lambda raw, quote, many: request.param.startswith("parity"))
    if request.param == "parity-budget-0":
        monkeypatch.setattr(zm, "_PARITY_SCAN_FACTOR", 0)
    if request.param == "strip-joined":
        monkeypatch.setattr(zm, "_FEW_QUOTES", 0)
    return request.param


# ---- B1 ------------------------------------------------------------------------------------------------------------

def test_cap_is_derived_from_the_schema_list_limits():
    assert request_limits.max_float_values(api.OrdersRequest) == api.MAX_BATCH_ITEMS * (
        zm_limits().MAX_DISCOUNTS_PER_ORDER + 1) == 11_000
    assert api.MAX_SUSPECT_NUMBERS == max(request_limits.max_float_values(m)
                                          for m in api.ROUTE_REQUEST_MODELS.values()) == 11_000
    assert zm.DEFAULT_MAX_SUSPECT_NUMBERS == api.MAX_SUSPECT_NUMBERS


def zm_limits():
    from zbm_schema import limits
    return limits


def test_float_counter_counts_lists_optionals_and_nesting():
    from typing import Optional
    from pydantic import BaseModel, Field

    class Leaf(BaseModel):
        a: float
        b: Optional[float] = None
        c: int = Field(ge=0, le=10)

    class Root(BaseModel):
        x: float | None = None
        leaves: list[Leaf] = Field(max_length=7)
        one: Leaf
    assert request_limits.max_float_values(Leaf) == 2
    assert request_limits.max_float_values(Root) == 1 + 7 * 2 + 2


# ---- B2 ------------------------------------------------------------------------------------------------------------

def _body(n_suspect: int, token: str = EXACT_SUSPECT) -> str:
    return '{"client_id": "acme", "orders": [], "zz": [%s]}' % ", ".join([token] * n_suspect)


def test_a_body_at_the_cap_is_accepted_and_one_more_is_refused_function(scan_path):
    zm.refuse_inexact_json_numbers(_body(11_000))
    zm.refuse_inexact_json_numbers(_body(11_000).encode())
    with pytest.raises(zm.SuspectNumberLimitError) as e:
        zm.refuse_inexact_json_numbers(_body(11_001).encode())
    assert e.value.code == "suspect_number_limit"
    assert isinstance(e.value, zm.InexactNumberError)
    zm.refuse_inexact_json_numbers(_body(12, "12.5") + " " * 10)  # short floats are never suspect
    zm.refuse_inexact_json_numbers('{"zz": [%s]}' % ", ".join(["12.5"] * 50_000))


def test_a_body_at_the_cap_is_accepted_and_one_more_is_refused_http(client):
    ok = client.post(ROUTE, content=_body(11_000), headers=AUTH)
    assert ok.status_code == 200, ok.text
    r = client.post(ROUTE, content=_body(11_001), headers=AUTH)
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
    real = zm._exact_json_float
    monkeypatch.setattr(zm, "_exact_json_float", lambda t: calls.append(t) or real(t))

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


def test_the_cheaper_scan_is_chosen_by_quotes_against_digits(monkeypatch):
    def pp(raw, quote):
        return zm._prefer_parity(raw, quote, len(zm._quote_positions(raw, quote, zm._FEW_QUOTES)) > zm._FEW_QUOTES)
    assert zm._quote_positions(b'a"b"c"', b'"', 1) == [1, 3]               # stops after limit + 1
    assert zm._quote_positions(b'a"b"c"', b'"', 5) == [1, 3, 5]
    assert zm._quote_positions('xyz', '"', 5) == []
    assert pp(b'["a", "b"]' * 10_000, b'"') is False     # 40,000 quotes: few, strip is cheap
    assert pp('["a", "b", "c"]' * 16_667, '"') is True    # 100,002 quotes, no digits
    assert pp(b'"a"' * 50_000, b'"') is False            # exactly 100,000: few
    assert pp(b'"a"' * 50_001, b'"') is True
    monkeypatch.setattr(zm, "_FEW_QUOTES", 0)
    assert pp(b'["a", "b", 1.5]', b'"') is True          # 6 quotes > 2 digits
    assert pp('["a", "b", 1.5]', '"') is True
    assert pp(b'["12345", 1.5]', b'"') is False          # 2 quotes < 7 digits
    assert pp(b'["ab", 1]', b'"') is True                # 2 > 1
    assert pp(b'["a", 12]', b'"') is False               # 2 == 2: strip
    assert pp('["\u00e9\u00e9", 1]', '"') is True


def test_many_digit_strings_switch_to_one_strip_pass(monkeypatch):
    monkeypatch.setattr(zm, "_prefer_parity", lambda raw, quote, many: True)
    """Parity pass budget: past 4 x (cap + 1) matches it stops and strips the strings once (still exact)."""
    seen = []
    real = zm._exact_json_float
    monkeypatch.setattr(zm, "_exact_json_float", lambda t: seen.append(t) or real(t))
    s = '{"ids": [%s], "r": %s}' % (", ".join(['"%s"' % ("1" * 20)] * 100), INEXACT)
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(s, max_suspect=3)      # budget 16 < 101 matches -> strip pass
    assert seen == [INEXACT]
    seen.clear()
    zm.refuse_inexact_json_numbers(s.replace(INEXACT, EXACT_SUSPECT), max_suspect=3)
    assert seen == [EXACT_SUSPECT]
    assert zm._suspects_outside_strings(b'"a" 1.5e5 "b" 2.5e5 3.5e5', zm._SUSPECT_BYTES, b'"', b" ", 1) == \
        [b"1.5e5", b"2.5e5"]
    monkeypatch.setattr(zm, "_PARITY_SCAN_FACTOR", 1)
    assert zm._suspects_outside_strings(b'"1.5e5" "2.5e5" 3.5e5 "4e1" 5e1', zm._SUSPECT_BYTES, b'"', b" ", 1) == \
        [b"3.5e5", b"5e1"]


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


def test_the_gap_scan_stops_at_an_unterminated_string_and_reads_the_last_gap():
    f = zm._suspects_outside_strings
    assert f(b'1.5e5 "abc 2.5e5', zm._SUSPECT_BYTES, b'"', b" ", 9) == [b"1.5e5"]
    assert f(b'"a" 1.5e5 "b" 2.5e5', zm._SUSPECT_BYTES, b'"', b" ", 9) == [b"1.5e5", b"2.5e5"]
    assert f('"1.5e5"', zm._SUSPECT_TEXT, '"', " ", 9) == []
    assert f('2.5e5', zm._SUSPECT_TEXT, '"', " ", 9) == ["2.5e5"]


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


def test_the_many_quotes_switch_is_strictly_above_the_limit(monkeypatch):
    seen = []
    monkeypatch.setattr(zm, "_FEW_QUOTES", 2)
    monkeypatch.setattr(zm, "_prefer_parity", lambda raw, quote, many: seen.append(many) or False)
    zm.refuse_inexact_json_numbers(b'{"a": 1.5e5}')                    # 2 quotes: few
    zm.refuse_inexact_json_numbers(b'{"a": 1.5e5, "b": 1}')            # 4 quotes: many
    assert seen == [False, True]


def test_float_counter_reads_annotated_fields():
    from typing import Annotated
    from pydantic import BaseModel, Field

    class A(BaseModel):          # pydantic strips a top-level Annotated; a nested one reaches the counter as is
        r: Annotated[float, Field(ge=0)]
        rs: list[Annotated[float, Field(ge=0)]] = Field(max_length=3)
        o: Annotated[float, Field(ge=0)] | None = None
    assert request_limits.max_float_values(A) == 1 + 3 + 1


def test_exact_float_returns_the_double():
    assert zm._exact_json_float("12.5") == 12.5 and zm._exact_json_float("0.30000000000000004") == 0.1 + 0.2


def test_the_few_quotes_limit_is_100000(monkeypatch):
    seen = []
    monkeypatch.setattr(zm, "_prefer_parity", lambda raw, quote, many: seen.append(many) or False)
    for n in (100_000, 100_001):
        zm.refuse_inexact_json_numbers(b'"' * n + b" 1.5e5")
    assert seen == [False, True]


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


@pytest.mark.parametrize("path", ["gap", "joined"])
def test_the_scan_returns_exactly_cap_plus_one_and_stops(path, monkeypatch):
    calls = []
    real = zm.islice
    monkeypatch.setattr(zm, "islice", lambda it, n: calls.append(n) or real(it, n))
    if path == "joined":
        monkeypatch.setattr(zm, "_FEW_QUOTES", 0)
    text = b'1.5e1 "a" 2.5e1 "b" 3.5e1 "c" 4.5e1 "d" 5.5e1'
    assert zm._suspects_outside_strings(text, zm._SUSPECT_BYTES, b'"', b" ", 1) == [b"1.5e1", b"2.5e1"]
    assert calls == ([2, 1] if path == "gap" else [2])   # the gap scan stops after the second gap


@pytest.mark.parametrize("in_string,falls_back", [(8, False), (9, True)])
def test_the_parity_budget_is_four_per_allowed_token(in_string, falls_back, monkeypatch):
    """max_suspect=1 -> budget 4 x 2 = 8 matches: 8 in-string matches are classified in place; a 9th falls back."""
    calls = []
    real = zm.islice
    monkeypatch.setattr(zm, "islice", lambda it, n: calls.append(n) or real(it, n))
    monkeypatch.setattr(zm, "_prefer_parity", lambda raw, quote, many: True)
    text = b"[" + b", ".join([b'"1.5e1"'] * in_string) + b"]"
    assert zm._suspects_outside_strings(text, zm._SUSPECT_BYTES, b'"', b" ", 1) == []
    assert bool(calls) is falls_back
