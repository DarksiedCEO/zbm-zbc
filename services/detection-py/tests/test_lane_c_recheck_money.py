"""Lane C tester: money and abuse cases for the re-check route, through the real FastAPI app.

Float inputs, huge values, negative recoveries, currency mismatch, half-cent rounding, no sum across evidence classes,
duplicate submissions (exactly one result), out-of-order snapshots, unauthenticated and wrong-tenant callers.
Written from the spec; the wire shape lives in test_lane_c_contract.py."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import pytest

import test_lane_c_contract as c
from agents import dollar_range

ledger = c.ledger
pytestmark = pytest.mark.usefixtures("ledger")


def _price(body: dict, value, field: str = "unit_price_usd") -> dict:
    body["snapshot"]["orders"][-1]["line_items"][0][field] = value
    return body


def _revenue(lift_per_mille: int) -> dict:
    """RR-P2 input: segment 'web' is the fix's, 'retail'/'wholesale' controls; fix day 2026-07-03."""
    start, fix_day, days = date(2026, 3, 1), date(2026, 7, 3), 163     # through 2026-08-10, before S1
    rows = []
    for seg, base in (("web", 90_000), ("retail", 110_000), ("wholesale", 130_000)):
        for t in range(days):
            d = start + timedelta(days=t)
            wiggle = int.from_bytes(hashlib.sha256(f"lc|{seg}|{t}".encode()).digest()[:4], "big") % 121 - 60
            rev = base * (1000 + wiggle) // 1000
            if seg == "web" and d >= fix_day:
                rev += rev * lift_per_mille // 1000
            rows.append({"segment": seg, "date": d.isoformat(), "revenue_cents": rev, "orders": rev // 4000,
                         "complete": True})
    return {"segments": ["web", "retail", "wholesale"], "fix_segments": ["web"], "daily": rows,
            "other_fixes": [], "promotions": []}


# --- float / JSON-number money ----------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [66.6, 66, 0.1, 1e2])
def test_lane_c_json_number_price_is_refused(value, ledger):
    body = _price(c.scenario("fixed", fix_id="fix-m-float"), value)
    assert c.post(body).status_code == 422
    assert ledger.events == {}


@pytest.mark.parametrize("value", [30, 30.5])
def test_lane_c_json_number_pricing_factor_is_refused(value):
    body = c.scenario("fixed", fix_id="fix-m-pfloat")
    body["pricing"]["finding_numbers"][0]["low"] = value
    assert c.post(body).status_code == 422


@pytest.mark.parametrize("value", [90000.0, 90000.5, True])
def test_lane_c_non_int_revenue_cents_is_refused(value):
    body = c.scenario("fixed", fix_id="fix-m-cents", revenue=_revenue(300))
    body["revenue"]["daily"][0]["revenue_cents"] = value
    assert c.post(body).status_code == 422


@pytest.mark.parametrize("text", ["NaN", "Infinity", "1e3", "66.6", "066.60", " 66.60", "66.60\n", "١٢.٠٠"])
def test_lane_c_non_canonical_money_strings_are_refused(text):
    body = _price(c.scenario("fixed", fix_id="fix-m-str"), text)
    assert c.post(body).status_code == 422


# --- magnitude ----------------------------------------------------------------------------------------------------

def test_lane_c_max_money_price_is_accepted_without_500():
    body = _price(c.scenario("fixed", fix_id="fix-m-max"), "999999999999999.99")
    r = c.post(body)
    assert r.status_code == 200, r.text
    assert c.status_of(r.json()) == "fixed"


@pytest.mark.parametrize("text", ["1000000000000000.00", "1" + "0" * 40 + ".00"])
def test_lane_c_over_bound_price_is_422_not_500(text):
    assert c.post(_price(c.scenario("fixed", fix_id="fix-m-huge"), text)).status_code == 422


def test_lane_c_subtotal_over_bound_is_422_not_500():
    body = _price(c.scenario("fixed", fix_id="fix-m-qty"), "999999999999999.99")
    body["snapshot"]["orders"][-1]["line_items"][0]["quantity"] = 2
    assert c.post(body).status_code == 422


def test_lane_c_huge_pricing_factors_give_canonical_cents_not_500():
    body = c.scenario("fixed", fix_id="fix-m-bigp")
    body["pricing"]["finding_numbers"][0].update(low="99999999.9999", high="99999999.9999")
    r = c.post(body)
    assert r.status_code in (200, 422), r.text
    if r.status_code == 200:
        est = c.figures(r.json())["ESTIMATED"]
        if est is not None:
            c.as_decimal(est["low_usd"])
            c.as_decimal(est["high_usd"])


def test_lane_c_revenue_cents_over_bound_is_422():
    body = c.scenario("fixed", fix_id="fix-m-bigrev", revenue=_revenue(300))
    body["revenue"]["daily"][0]["revenue_cents"] = 10 ** 12 + 1
    assert c.post(body).status_code == 422


# --- negative recoveries ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["-1.00", "-0.00", "-0.01"])
def test_lane_c_negative_price_is_refused(text):
    assert c.post(_price(c.scenario("fixed", fix_id="fix-m-neg"), text)).status_code == 422


def test_lane_c_negative_pricing_factor_is_refused():
    body = c.scenario("fixed", fix_id="fix-m-negp")
    body["pricing"]["finding_numbers"][0]["low"] = "-5"
    assert c.post(body).status_code == 422


def test_lane_c_negative_revenue_cents_is_refused():
    body = c.scenario("fixed", fix_id="fix-m-negrev", revenue=_revenue(300))
    body["revenue"]["daily"][0]["revenue_cents"] = -1
    assert c.post(body).status_code == 422


def test_lane_c_revenue_fell_after_fix_gives_no_negative_figure_and_no_refusal():
    r = c.post(c.scenario("fixed", fix_id="fix-m-drop", revenue=_revenue(-300)))
    assert r.status_code == 200, r.text
    out = r.json()
    assert c.status_of(out) == "fixed"
    modeled = c.recovered(out).get("MODELED", {}).get("figure")
    if modeled is not None:
        assert c.as_decimal(modeled["low_usd"]) > 0
    assert "-" not in "".join(str(v) for v in c.figures(out).values() if v)


def test_lane_c_revenue_rose_after_fix_gives_a_positive_modeled_range():
    r = c.post(c.scenario("fixed", fix_id="fix-m-rise", revenue=_revenue(300)))
    assert r.status_code == 200, r.text
    modeled = c.recovered(r.json())["MODELED"]["figure"]
    assert modeled is not None, c.recovered(r.json())["MODELED"]
    assert Decimal(0) < c.as_decimal(modeled["low_usd"]) < c.as_decimal(modeled["high_usd"])


# --- currency ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["currency", "currency_code", "presentment_currency"])
def test_lane_c_snapshot_order_in_another_currency_is_refused_not_counted_as_usd(field, ledger):
    body = c.scenario("fixed", fix_id="fix-m-ccy")
    for o in body["snapshot"]["orders"]:
        o[field] = "EUR"
    r = c.post(body)
    assert r.status_code in (409, 422), (r.status_code, r.text[:300])
    assert ledger.events == {}


def test_lane_c_unknown_top_level_field_is_refused():
    body = c.scenario("fixed", fix_id="fix-m-extra")
    body["currency"] = "EUR"
    assert c.post(body).status_code == 422


# --- rounding ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["0.005", "10.125", "2.675"])
def test_lane_c_half_cent_price_is_refused_not_rounded(text):
    assert c.post(_price(c.scenario("fixed", fix_id="fix-m-half"), text)).status_code == 422


# RR-P3 takes counts as whole numbers and usd factors to the cent; odd counts x odd cents x its benchmark shares are
# where a half cent can appear inside it. The pipeline must hand on RR-P3's own rounding, unchanged and exact.
@pytest.mark.parametrize("low,high,usd_low,usd_high", [("33", "37", "2.99", "3.01"), ("1", "1", "0.01", "0.03"),
                                                       ("7", "999", "0.05", "9999999.99")])
def test_lane_c_fractional_factors_give_whole_cents_equal_to_rr_p3(low, high, usd_low, usd_high):
    body = c.scenario("fixed", fix_id="fix-m-frac")
    body["pricing"]["finding_numbers"][0].update(low=low, high=high)
    usd = {"name": "recovery_revenue_per_abandoned_cart_usd", "low": usd_low, "high": usd_high}
    body["pricing"]["business_numbers"] = [usd]
    r = c.post(body)
    assert r.status_code == 200, r.text
    est = c.figures(r.json())["ESTIMATED"]
    direct = dollar_range.price({
        "client": {"business_id": c.TENANT, "vertical": "ecommerce", "numbers_consented": True,
                   "numbers": {usd["name"]: {"low": usd_low, "high": usd_high}}},
        "findings": [{"finding_id": body["finding"]["finding_id"], "detector_id": body["finding"]["agent_id"],
                      "leak_class": body["finding"]["leak_category"],
                      "numbers": {"unrecovered_abandoned_carts_per_month": {"low": low, "high": high}}}]})
    (line,) = direct["lines"]
    if line["status"] != "priced":
        assert est is None
        return
    assert est is not None
    assert c.as_decimal(est["low_usd"]) == Decimal(line["low_usd"])
    assert c.as_decimal(est["high_usd"]) == Decimal(line["high_usd"])
    assert c.as_decimal(est["low_usd"]) <= c.as_decimal(est["high_usd"])


# --- never summed across classes ------------------------------------------------------------------------------

def _walk(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield (*path, str(k)), None
            yield from _walk(v, (*path, str(k)))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, (*path, str(i)))
    else:
        yield path, node


def test_lane_c_no_cross_class_total_anywhere_in_the_response():
    r = c.post(c.scenario("fixed", fix_id="fix-m-nosum", revenue=_revenue(300)))
    assert r.status_code == 200, r.text
    out = r.json()
    figs = {k: v for k, v in c.figures(out).items() if v is not None}
    assert len(figs) >= 2, figs                        # two classes with figures, so a sum would be visible
    sums = set()
    for end in ("low_usd", "high_usd"):
        sums.add(str(sum(Decimal(f[end]) for f in figs.values())))
    for path, value in _walk(out):
        words = set(re.split(r"[^a-z]+", path[-1].lower())) if path else set()
        assert not words & {"total", "sum", "combined", "grand", "aggregate"}, path
        assert value not in sums, f"cross-class sum {value} appears at {path}"


# --- idempotency ------------------------------------------------------------------------------------------------

def test_lane_c_duplicate_submission_returns_the_same_result_once(ledger):
    body = c.scenario("fixed", fix_id="fix-m-dup")
    first, second = c.post(body), c.post(body)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
    assert second.headers.get("Idempotent-Replay") == "true"
    assert len(ledger.events) == 1


def test_lane_c_detected_at_restamp_is_the_same_request():
    body = c.scenario("fixed", fix_id="fix-m-restamp")
    r1 = c.post(body)
    again = copy.deepcopy(body)
    again["finding"]["detected_at"] = "2026-06-30T00:00:00Z"
    r2 = c.post(again)
    assert r2.status_code == 200 and r2.json() == r1.json()


def test_lane_c_concurrent_duplicates_give_exactly_one_result(ledger):
    body = c.scenario("fixed", fix_id="fix-m-conc")
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: c.post(body), range(12)))
    oks = [r for r in responses if r.status_code == 200]
    others = [r for r in responses if r.status_code != 200]
    assert oks, [r.text for r in responses]
    assert len({json.dumps(r.json(), sort_keys=True) for r in oks}) == 1
    for r in others:   # a retryable "still running" is not a second result
        assert r.status_code == 409 and r.json()["detail"]["reason"] == "RECHECK_IN_PROGRESS", r.text
    final = c.post(body)
    assert final.status_code == 200 and final.json() == oks[0].json()
    assert len(ledger.events) == 1


def test_lane_c_same_key_different_content_is_refused_and_first_result_stands():
    first = c.scenario("fixed", fix_id="fix-m-confl", snapshot_id="snap-m-confl")
    second = c.scenario("not_fixed", fix_id="fix-m-confl", snapshot_id="snap-m-confl")
    r1 = c.post(first)
    assert r1.status_code == 200, r1.text
    r2 = c.post(second)
    assert r2.status_code == 409, r2.text
    assert c.post(first).json() == r1.json()


def test_lane_c_same_snapshot_id_with_other_content_under_a_new_fix_is_refused():
    r1 = c.post(c.scenario("fixed", fix_id="fix-m-snapA", snapshot_id="snap-m-shared"))
    assert r1.status_code == 200
    r2 = c.post(c.scenario("not_fixed", fix_id="fix-m-snapB", snapshot_id="snap-m-shared"))
    assert r2.status_code == 409, r2.text


# --- time order -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("taken", ["2026-07-01T00:00:00Z", c.FIX_AT, "2026-07-03T09:29:59.999999Z"])
def test_lane_c_snapshot_not_after_fix_is_never_fixed_and_has_no_figure(taken):
    body = c.scenario("fixed", fix_id="fix-m-ooo", taken_at=taken,
                      orders=[o for o in c.BEFORE])
    r = c.post(body)
    if r.status_code == 200:
        out = r.json()
        assert c.status_of(out) not in ("fixed", "recurred"), out
        assert all(v is None for v in c.figures(out).values())
    else:
        assert r.status_code in (409, 422), r.text


def test_lane_c_snapshot_microseconds_after_fix_is_not_a_fixed_proof():
    # applied 09:30:00.5, snapshot 09:30:00.9 with a "recovered" cart placed in between: nothing can have run yet.
    cart = c.order("lc-9001", "2026-07-03T09:30:00.700000Z", "abandoned_cart", attempted=True)
    body = c.scenario("fixed", fix_id="fix-m-micro", applied_at="2026-07-03T09:30:00.500000Z",
                      taken_at="2026-07-03T09:30:00.900000Z", orders=c.BEFORE + [cart])
    r = c.post(body)
    assert r.status_code in (200, 409, 422), r.text
    if r.status_code == 200:
        assert c.status_of(r.json()) != "fixed"


def test_lane_c_order_after_snapshot_time_is_refused():
    late = c.order("lc-late", "2026-08-20T00:00:00Z", "completed")
    body = c.scenario("fixed", fix_id="fix-m-late", orders=c.ORDERS_FIXED + [late])
    assert c.post(body).status_code == 422


def test_lane_c_snapshot_in_the_future_is_refused():
    body = c.scenario("fixed", fix_id="fix-m-future", taken_at="2099-01-12T12:00:00Z")
    assert c.post(body).status_code == 422


def test_lane_c_older_snapshot_arriving_late_is_not_recurred():
    r_fixed = c.post(c.scenario("fixed", fix_id="fix-m-late-arr", snapshot_id="snap-m-s2", taken_at=c.S2_AT))
    assert r_fixed.status_code == 200 and c.status_of(r_fixed.json()) == "fixed"
    # An OLDER snapshot (S1) showing the leak arrives after: the fix was not yet holding then; never "recurred".
    r_old = c.post(c.scenario("not_fixed", fix_id="fix-m-late-arr", snapshot_id="snap-m-s1", taken_at=c.S1_AT))
    assert r_old.status_code == 200, r_old.text
    assert c.status_of(r_old.json()) == "not_fixed"


# --- auth and tenancy -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("client_name", ["anon", "wrong"])
def test_lane_c_unauthenticated_is_401_and_records_nothing(client_name, ledger):
    body = c.scenario("fixed", fix_id="fix-m-anon")
    assert c.post(body, client=getattr(c, client_name)).status_code == 401
    assert ledger.posts == 0
    r = c.post(c.scenario("not_fixed", fix_id="fix-m-anon"))
    assert r.status_code == 200 and c.status_of(r.json()) == "not_fixed"


def test_lane_c_caller_naming_another_tenant_cannot_recheck_its_finding(ledger):
    body = c.scenario("fixed", fix_id="fix-m-xt")
    body["client_id"] = c.OTHER_TENANT                 # the finding still belongs to TENANT
    r = c.post(body)
    assert r.status_code in (403, 404, 422), r.text
    assert ledger.posts == 0


def test_lane_c_other_tenant_history_never_makes_this_tenant_recurred():
    theirs = c.post(c.scenario("fixed", fix_id="fix-m-shared", snapshot_id="snap-m-t-1", client_id=c.OTHER_TENANT))
    assert theirs.status_code == 200 and c.status_of(theirs.json()) == "fixed"
    mine = c.post(c.scenario("recurred_second", fix_id="fix-m-shared", snapshot_id="snap-m-t-2"))
    assert mine.status_code == 200, mine.text
    assert c.status_of(mine.json()) == "not_fixed"
    assert c.OTHER_TENANT not in mine.text


def test_lane_c_other_tenant_may_reuse_ids_without_conflict():
    r1 = c.post(c.scenario("fixed", fix_id="fix-m-reuse", snapshot_id="snap-m-reuse"))
    r2 = c.post(c.scenario("not_fixed", fix_id="fix-m-reuse", snapshot_id="snap-m-reuse", client_id=c.OTHER_TENANT))
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    assert c.status_of(r2.json()) == "not_fixed"


# --- round 2 (after builder df9e38c) ----------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["currency", "currency_code"])
def test_lane_c_line_item_in_another_currency_is_refused_not_counted_as_usd(field, ledger):
    body = c.scenario("fixed", fix_id="fix-m-li-ccy")
    for o in body["snapshot"]["orders"]:
        for li in o["line_items"]:
            li[field] = "EUR"
    r = c.post(body)
    assert r.status_code in (409, 422), (r.status_code, r.text[:300])
    assert ledger.events == {}


def test_lane_c_discount_in_another_currency_is_refused(ledger):
    body = c.scenario("fixed", fix_id="fix-m-disc-ccy")
    body["snapshot"]["orders"][-1]["discounts"] = [{"code": "SAVE5", "amount_off_usd": "5.00", "currency": "EUR"}]
    r = c.post(body)
    assert r.status_code in (409, 422), (r.status_code, r.text[:300])
    assert ledger.events == {}


def test_lane_c_fix_applied_in_the_future_is_refused():
    body = c.scenario("fixed", fix_id="fix-m-fut-fix", applied_at="2099-01-01T00:00:00Z")
    assert c.post(body).status_code == 422


def test_lane_c_cart_that_synced_late_is_not_called_recurred():
    first = c.post(c.scenario("fixed", fix_id="fix-m-sync", snapshot_id="snap-m-sync-1"))
    assert c.status_of(first.json()) == "fixed"
    # S2 holds an unrecovered cart placed BEFORE S1 was taken (it reached the store late): S1 missed it.
    late_cart = c.order("lc-4001", "2026-08-06T10:00:00Z", "abandoned_cart", price="15.15")
    r = c.post(c.scenario("recurred_second", fix_id="fix-m-sync", snapshot_id="snap-m-sync-2",
                          orders=c.ORDERS_FIXED + [late_cart]))
    assert r.status_code == 200, r.text
    assert c.status_of(r.json()) != "recurred"
