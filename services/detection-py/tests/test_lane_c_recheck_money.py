"""Lane C tester: money and abuse cases for the re-check route, through the real FastAPI app.

Float inputs, huge values, negative recoveries, currency mismatch, half-cent rounding, no sum across evidence classes,
duplicate submissions (exactly one result), out-of-order snapshots, unauthenticated and wrong-tenant callers.
Written from the spec; the wire shape lives in test_lane_c_contract.py."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

import test_lane_c_contract as c


def _ids(tag: str) -> dict[str, str]:
    return {"fix_id": f"fix-m-{tag}", "snapshot_id": f"snap-m-{tag}"}


# --- float / JSON-number money ----------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [120.0, 120, 0.1, 1e2])
def test_lane_c_json_number_money_is_refused(value):
    body = c.scenario("fixed", **_ids(f"float-{value}"), before={"OBSERVED": value, "ESTIMATED": "1.00",
                                                                 "UNKNOWN": None})
    r = c.post(body)
    assert r.status_code == 422, r.text


def test_lane_c_json_number_in_snapshot_is_refused():
    body = c.scenario("fixed", **_ids("float-snap"), after={"OBSERVED": 0.0, "ESTIMATED": "0.00", "UNKNOWN": None})
    assert c.post(body).status_code == 422


@pytest.mark.parametrize("text", ["NaN", "Infinity", "1e3", "12.3", "012.30", " 1.00", "1.00\n", "١٢.٠٠"])
def test_lane_c_non_canonical_money_strings_are_refused(text):
    body = c.scenario("fixed", **_ids(f"str-{abs(hash(text))}"),
                      before={"OBSERVED": text, "ESTIMATED": "1.00", "UNKNOWN": None})
    assert c.post(body).status_code == 422


# --- magnitude ----------------------------------------------------------------------------------------------------

def test_lane_c_max_money_is_exact_not_rounded():
    big = "999999999999999.99"
    body = c.scenario("fixed", **_ids("max"), before={"OBSERVED": big, "ESTIMATED": big, "UNKNOWN": None})
    r = c.post(body)
    assert r.status_code == 200, r.text
    rec = c.recovered(r.json())
    assert c.as_decimal(rec["OBSERVED"]) == Decimal(big)
    assert c.as_decimal(rec["ESTIMATED"]) == Decimal(big)


@pytest.mark.parametrize("text", ["1000000000000000.00", "1" + "0" * 40 + ".00"])
def test_lane_c_over_bound_money_is_422_not_500(text):
    body = c.scenario("fixed", **_ids(f"huge-{len(text)}"), before={"OBSERVED": text, "ESTIMATED": "1.00",
                                                                     "UNKNOWN": None})
    assert c.post(body).status_code == 422


# --- negative recoveries ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["-1.00", "-0.00", "-0.01"])
def test_lane_c_negative_money_input_is_refused(text):
    body = c.scenario("fixed", **_ids(f"neg-{text}"), before={"OBSERVED": text, "ESTIMATED": "1.00",
                                                              "UNKNOWN": None})
    assert c.post(body).status_code == 422


def test_lane_c_leak_grew_after_fix_never_reports_negative_or_fixed():
    body = c.scenario("not_fixed", **_ids("grew"), before={"OBSERVED": "10.00", "ESTIMATED": "5.00", "UNKNOWN": None},
                      after={"OBSERVED": "50.00", "ESTIMATED": "9.00", "UNKNOWN": None})
    r = c.post(body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert c.status_of(out) != "fixed"
    for cls in ("OBSERVED", "ESTIMATED"):
        value = c.as_decimal(c.recovered(out)[cls])
        assert value is None or value >= 0, (cls, value)
    assert "-" not in json.dumps(c.recovered(out))


# --- currency ----------------------------------------------------------------------------------------------------

def test_lane_c_currency_mismatch_is_refused_not_converted():
    body = c.scenario("fixed", **_ids("ccy"), currency="USD", snap_currency="EUR")
    r = c.post(body)
    assert r.status_code in (409, 422), r.text


def test_lane_c_unknown_currency_code_is_refused():
    body = c.scenario("fixed", **_ids("ccy-bad"), currency="usd ", snap_currency="usd ")
    assert c.post(body).status_code == 422


# --- rounding ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["0.005", "10.125", "2.675"])
def test_lane_c_half_cent_input_is_refused_not_rounded(text):
    body = c.scenario("fixed", **_ids(f"half-{text}"), before={"OBSERVED": text, "ESTIMATED": "1.00",
                                                               "UNKNOWN": None})
    assert c.post(body).status_code == 422


def test_lane_c_cent_arithmetic_is_exact_where_float_would_drift():
    # 0.30 - 0.20 = 0.10 exactly; in binary float it is 0.09999999999999998.
    body = c.scenario("fixed", **_ids("exact"), before={"OBSERVED": "0.30", "ESTIMATED": "0.30", "UNKNOWN": None},
                      after={"OBSERVED": "0.20", "ESTIMATED": "0.00", "UNKNOWN": None})
    r = c.post(body)
    assert r.status_code == 200, r.text
    rec = c.recovered(r.json())
    assert c.as_decimal(rec["OBSERVED"]) <= Decimal("0.10")
    assert rec["OBSERVED"] in ("0.10", "0.00") or rec["OBSERVED"] is None
    assert "0.0999" not in r.text


# --- never summed across classes ------------------------------------------------------------------------------

def _walk(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, (*path, str(k)))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, (*path, str(i)))
    else:
        yield path, node


def test_lane_c_no_cross_class_total_anywhere_in_the_response():
    body = c.scenario("fixed", **_ids("nosum"), before={"OBSERVED": "100.00", "ESTIMATED": "23.00", "UNKNOWN": None})
    r = c.post(body)
    assert r.status_code == 200, r.text
    out = r.json()
    for path, value in _walk(out):
        lowered = "/".join(path).lower()
        assert not any(w in lowered for w in ("total", "sum", "combined", "grand")), path
        assert value != "123.00", f"cross-class sum appears at {path}"


# --- idempotency ------------------------------------------------------------------------------------------------

def test_lane_c_duplicate_submission_returns_the_same_result():
    body = c.scenario("fixed", **_ids("dup"))
    first = c.post(body)
    second = c.post(body)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()


def test_lane_c_concurrent_duplicates_give_exactly_one_result():
    body = c.scenario("fixed", **_ids("dup-conc"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: c.post(body), range(12)))
    assert {r.status_code for r in responses} == {200}
    assert len({json.dumps(r.json(), sort_keys=True) for r in responses}) == 1


def test_lane_c_same_key_different_snapshot_content_is_refused():
    first = c.scenario("fixed", **_ids("dup-conflict"))
    second = c.scenario("not_fixed", **_ids("dup-conflict"))
    r1 = c.post(first)
    assert r1.status_code == 200, r1.text
    r2 = c.post(second)
    assert r2.status_code in (409, 422), r2.text
    # And the first result still stands.
    assert c.post(first).json() == r1.json()


def test_lane_c_new_snapshot_id_is_a_new_result():
    a = c.post(c.scenario("fixed", **_ids("snap-a")))
    b = c.post(c.scenario("not_fixed", fix_id="fix-m-snap-a", snapshot_id="snap-m-snap-b"))
    assert a.status_code == 200 and b.status_code == 200
    assert c.status_of(a.json()) == "fixed"
    assert c.status_of(b.json()) != "fixed"


# --- time order -----------------------------------------------------------------------------------------------

def test_lane_c_snapshot_older_than_fix_is_refused():
    body = c.scenario("fixed", **_ids("ooo"), fix_at="2026-11-15T12:00:00Z", snap_at="2026-11-01T12:00:00Z")
    r = c.post(body)
    assert r.status_code in (409, 422), r.text


def test_lane_c_snapshot_at_the_fix_instant_is_not_a_fixed_proof():
    body = c.scenario("fixed", **_ids("same-instant"), fix_at=c.FIX_AT, snap_at=c.FIX_AT)
    r = c.post(body)
    assert r.status_code in (409, 422) or c.status_of(r.json()) != "fixed", r.text


def test_lane_c_snapshot_in_the_future_is_refused():
    body = c.scenario("fixed", **_ids("future"), snap_at="2099-01-01T00:00:00Z")
    assert c.post(body).status_code == 422


# --- auth and tenancy -------------------------------------------------------------------------------------------

def test_lane_c_missing_token_is_401():
    assert c.post(c.scenario("fixed", **_ids("anon")), client=c.anon).status_code == 401


def test_lane_c_wrong_token_is_401():
    assert c.post(c.scenario("fixed", **_ids("wrongtok")), client=c.wrong).status_code == 401


def test_lane_c_unauthenticated_call_records_nothing():
    body = c.scenario("fixed", **_ids("anon-then-auth"))
    assert c.post(body, client=c.anon).status_code == 401
    # The authenticated first call must be computed fresh: a conflicting body under the same key is still accepted.
    alt = c.scenario("not_fixed", **_ids("anon-then-auth"))
    r = c.post(alt)
    assert r.status_code == 200, r.text
    assert c.status_of(r.json()) != "fixed"


def test_lane_c_other_tenant_cannot_read_or_reuse_a_result():
    mine = c.scenario("fixed", **_ids("tenant"))
    r1 = c.post(mine)
    assert r1.status_code == 200, r1.text
    theirs = c.scenario("fixed", **_ids("tenant"), client_id=c.OTHER_TENANT)
    r2 = c.post(theirs)
    # Either refused, or computed as the other tenant's own result -- never this tenant's stored record.
    if r2.status_code == 200:
        assert c.OTHER_TENANT in r2.text
        assert c.TENANT not in r2.text
    else:
        assert r2.status_code in (403, 404, 409, 422), r2.text
