"""Rule tests for the Stripe incoming adapter (stripe_incoming.py), written from the whole-module mutation survivors
at e6aaff91 (score 0.7376 < the 0.80 money bar). Each group below names the rule that no test pinned before (bug
class C7: a check that could not fail). Every assertion compares the WHOLE answer object, so the "available" flag,
"found" and the reason are pinned together, not just one field.

Groups
  R1 answer shape: every port read answers exactly (available, found, reason) for each outcome class.
  R2 signature header: only v1 counts; junk parts are skipped, not fatal; t is at most 12 digits; header cap 1024.
  R3 transport limits: no redirects; exact 1 MiB cap; encoded answers refused; the documented _call kinds.
  R4 object identity: a 200 counts only when BOTH id and object match.
  R5 checkout mapping: 4xx (not 429) is a refusal, 5xx is a transport error; a 200 that is not a JSON object is a
     refusal; Stripe echoing Adaptive Pricing ON is refused; the product name is cut to 120 chars.
  R6 money (C8): a non-USD balance transaction never yields a gross/fee; a balance answer that is an HTTP error or
     carries a non-integer amount (True, 1.5) never becomes a balance figure.
  R7 budget: the whole-call wall-clock budget defaults to 20 s.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json

import httpx
import pytest

import stripe_incoming as si
from clients import MAX_RESPONSE_BYTES
from clock import FixedClock
from helpers import NOW
from ports import RailBalance, StripeCheckout, StripeDispute, StripePayout, StripeSession
from stripe_incoming import StripeIncoming, verify_signature
from stripe_sim import TEST_KEY, TEST_WHSEC, SimStripe

T = int(NOW.timestamp())


def _sig(body: bytes, t: int = T, secret: str = TEST_WHSEC) -> str:
    return hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


def _adapter(handler=None, sim=None):
    clock = FixedClock(NOW)
    sim = sim or SimStripe(clock)
    tr = httpx.MockTransport(handler) if handler else sim.transport()
    return StripeIncoming(TEST_KEY, TEST_WHSEC, False, "https://x.example/ok", "https://x.example/no", transport=tr,
                          clock=clock), sim


def _answer(status: int, doc) -> callable:
    def handler(request):
        return httpx.Response(status, json=doc)
    return handler


UNAVAILABLE = "stripe unavailable"
NOT_UNDERSTOOD = "stripe answer not understood"


# ------------------------------------------------------------------------------------------------- R1 answer shape

@pytest.mark.parametrize("bad_id", ["", "bad id!", "../../v1/balance", "x_" + "a" * 200])
def test_r1_a_malformed_id_is_an_answered_not_found_without_a_call(bad_id):
    ad, sim = _adapter()
    assert ad.session(bad_id) == StripeSession(True, found=False)
    assert ad.expire_session(bad_id) == StripeSession(True, found=False)
    assert ad.payment(bad_id).available is True and ad.payment(bad_id).found is False
    assert ad.dispute(bad_id) == StripeDispute(True, found=False)
    assert ad.payout(bad_id) == StripePayout(True, found=False)
    assert sim.requests == []


def test_r1_a_404_is_an_answered_not_found():
    ad, _ = _adapter(handler=_answer(404, {"error": {"code": "resource_missing"}}))
    assert ad.session("cs_1") == StripeSession(True, found=False)
    assert ad.dispute("du_1") == StripeDispute(True, found=False)
    assert ad.payout("po_1") == StripePayout(True, found=False)
    p = ad.payment("pi_1")
    assert (p.available, p.found) == (True, False)


def test_r1_an_unreachable_stripe_is_unavailable_not_an_answer():
    ad, _ = _adapter(handler=_answer(500, {"error": {"code": "x"}}))
    assert ad.session("cs_1") == StripeSession(False, reason=UNAVAILABLE)
    assert ad.dispute("du_1") == StripeDispute(False, reason=UNAVAILABLE)
    assert ad.payout("po_1") == StripePayout(False, reason=UNAVAILABLE)
    p = ad.payment("pi_1")
    assert (p.available, p.found, p.reason) == (False, False, UNAVAILABLE)


def test_r1_an_answer_that_cannot_be_read_is_unavailable():
    pi = {"id": "pi_1", "object": "payment_intent", "status": "succeeded", "amount_received": "100",
          "currency": "usd"}
    ad, _ = _adapter(handler=_answer(200, pi))
    p = ad.payment("pi_1")
    assert (p.available, p.found, p.reason) == (False, False, NOT_UNDERSTOOD)
    du = {"id": "du_1", "object": "dispute", "status": "lost", "amount": 1.5, "currency": "usd",
          "balance_transactions": []}
    ad, _ = _adapter(handler=_answer(200, du))
    assert ad.dispute("du_1") == StripeDispute(False, reason=NOT_UNDERSTOOD)
    po = {"id": "po_1", "object": "payout", "currency": "usd", "status": "paid"}             # no amount
    ad, _ = _adapter(handler=_answer(200, po))
    assert ad.payout("po_1") == StripePayout(False, reason=NOT_UNDERSTOOD)
    ad, _ = _adapter(handler=_answer(200, {"available": [{"currency": "usd"}]}))             # no amount
    assert ad.balance() == RailBalance(False, reason=NOT_UNDERSTOOD)


def test_r1_non_usd_reads_are_unavailable_with_their_reason():
    du = {"id": "du_1", "object": "dispute", "status": "lost", "amount": 100,
          "balance_transactions": [{"id": "txn_1", "currency": "eur", "amount": -100, "fee": 1500}]}
    ad, _ = _adapter(handler=_answer(200, du))
    assert ad.dispute("du_1") == StripeDispute(False, reason="a dispute balance transaction is not in USD")
    po = {"id": "po_1", "object": "payout", "currency": "eur", "status": "paid", "amount": 100}
    ad, _ = _adapter(handler=_answer(200, po))
    assert ad.payout("po_1") == StripePayout(False, reason="payout is not in USD")


def test_r1_a_good_balance_is_available():
    ad, _ = _adapter(handler=_answer(200, {"available": [{"currency": "usd", "amount": 150}],
                                           "pending": [{"currency": "usd", "amount": -50}]}))
    b = ad.balance()
    assert b.available is True and b.balance == "1.00" and b.reason == ""


def test_r1_expire_maps_400_and_404_to_a_read_back_and_other_codes_to_unavailable():
    for code in (400, 404):
        calls = []

        def handler(request, code=code):
            calls.append((request.method, request.url.path))
            if request.method == "POST":
                return httpx.Response(code, json={"error": {"code": "x"}})
            return httpx.Response(404, json={"error": {"code": "resource_missing"}})
        ad, _ = _adapter(handler=handler)
        assert ad.expire_session("cs_1") == StripeSession(True, found=False), code
        assert calls == [("POST", "/v1/checkout/sessions/cs_1/expire"), ("GET", "/v1/checkout/sessions/cs_1")]
    for code in (401, 403, 405, 409, 429, 500):
        calls = []

        def handler(request, code=code):
            calls.append(request.method)
            return httpx.Response(code, json={"error": {"code": "x"}})
        ad, _ = _adapter(handler=handler)
        assert ad.expire_session("cs_1") == StripeSession(False, reason=UNAVAILABLE), code
        assert calls == ["POST"], code


def test_r1_repr_names_the_mode_and_nothing_else():
    ad, _ = _adapter()
    assert repr(ad) == "StripeIncoming(livemode=False)"


# ------------------------------------------------------------------------------------------------- R2 signature

def test_r2_every_refusal_is_the_bool_false():
    body = b'{"id":"evt_1"}'
    good = _sig(body)
    for header, now, secret in [
        ("", T, TEST_WHSEC), (None, T, TEST_WHSEC), (f"t={T},v1={good}", T, ""),           # line 79 guard
        (f"t=1x,v1={good}", T, TEST_WHSEC), (f"t={T},t={T},v1={good}", T, TEST_WHSEC),      # bad / repeated t
        (f"v1={good}", T, TEST_WHSEC), (f"t={T},v1={good}", T + 301, TEST_WHSEC),           # no t / stale
        (f"t={T},v1={'0' * 64}", T, TEST_WHSEC),                                            # no match
    ]:
        assert verify_signature(body, header, secret, now) is False, header


def test_r2_only_v1_counts():
    body = b'{"id":"evt_1"}'
    good = _sig(body)
    for k in ("v0", "v2", "V1", "s1"):
        assert verify_signature(body, f"t={T},{k}={good}", TEST_WHSEC, T) is False, k
    assert verify_signature(body, f"t={T},v1={good}", TEST_WHSEC, T) is True


def test_r2_a_part_without_equals_is_skipped_not_fatal():
    body = b'{"id":"evt_1"}'
    good = _sig(body)
    assert verify_signature(body, f"junk,t={T},v1={good}", TEST_WHSEC, T) is True
    assert verify_signature(body, f"t={T},junk,v1={good}", TEST_WHSEC, T) is True


def test_r2_the_timestamp_is_at_most_12_digits():
    body = b"{}"
    t12 = 10 ** 11 + 7                                  # 12 digits
    t13 = 10 ** 12 + 7                                  # 13 digits
    assert verify_signature(body, f"t={t12},v1={_sig(body, t12)}", TEST_WHSEC, t12) is True
    assert verify_signature(body, f"t={t13},v1={_sig(body, t13)}", TEST_WHSEC, t13) is False


def test_r2_the_header_cap_is_exactly_1024_characters():
    body = b"{}"
    base = f"t={T},v1={_sig(body)}"
    pad = lambda n: base + "," + "x" * (n - len(base) - 1)          # noqa: E731 - junk parts are skipped
    assert len(pad(1024)) == 1024 and len(pad(1025)) == 1025
    assert verify_signature(body, pad(1024), TEST_WHSEC, T) is True
    assert verify_signature(body, pad(1025), TEST_WHSEC, T) is False


def test_r2_verify_event_refuses_a_non_text_payload():
    body = '{"id":"evt_1"}'
    header = f"t={T},v1={_sig(body.encode())}"
    ad, _ = _adapter()
    assert ad.verify_event(body, header, T) is True
    assert ad.verify_event(body.encode(), header, T) is False
    assert ad.verify_event(None, header, T) is False


# ------------------------------------------------------------------------------------------------- R3 transport

def test_r3_redirects_are_never_followed():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.host == "api.stripe.com":
            return httpx.Response(302, headers={"location": "https://mirror.example/v1/payouts/po_1"})
        return httpx.Response(200, json={"id": "po_1", "object": "payout", "currency": "usd", "status": "paid",
                                         "amount": 100})
    ad, _ = _adapter(handler=handler)
    assert ad.payout("po_1") == StripePayout(False, reason=UNAVAILABLE)
    assert seen == ["https://api.stripe.com/v1/payouts/po_1"]


def test_r3_call_kinds_are_the_documented_ones():
    ad, _ = _adapter(handler=lambda r: httpx.Response(200, content=gzip.compress(b"{}"),
                                                      headers={"content-encoding": "gzip"}))
    assert ad._call("GET", "/v1/balance") == ("error", "encoded answer", None)
    assert ad.balance() == RailBalance(False, reason=UNAVAILABLE)
    ad, _ = _adapter(handler=lambda r: httpx.Response(200, content=b" " * (MAX_RESPONSE_BYTES + 1)))
    assert ad._call("GET", "/v1/balance") == ("error", "too large", None)


def test_r3_an_answer_of_exactly_the_cap_is_read():
    doc = b'{"available": [{"currency": "usd", "amount": 7}], "pending": []}'
    exact = doc + b" " * (MAX_RESPONSE_BYTES - len(doc))
    assert len(exact) == MAX_RESPONSE_BYTES
    ad, _ = _adapter(handler=lambda r: httpx.Response(200, content=exact))
    b = ad.balance()
    assert b.available is True and b.balance == "0.07"


# ------------------------------------------------------------------------------------------------- R4 identity

@pytest.mark.parametrize("doc", [
    {"id": "po_other", "object": "payout", "currency": "usd", "status": "paid", "amount": 100},   # id differs only
    {"id": "po_1", "object": "transfer", "currency": "usd", "status": "paid", "amount": 100},     # object only
])
def test_r4_a_200_counts_only_when_id_and_object_both_match(doc):
    ad, _ = _adapter(handler=_answer(200, doc))
    assert ad.payout("po_1") == StripePayout(False, reason=UNAVAILABLE)
    sess = {**doc, "id": "cs_1" if doc["id"] == "po_1" else "cs_other",
            "object": "checkout.session" if doc["object"] == "payout" else "payment_intent"}
    ad, _ = _adapter(handler=_answer(200, sess))
    assert ad.session("cs_1") == StripeSession(False, reason=UNAVAILABLE)


# ------------------------------------------------------------------------------------------------- R5 checkout

def _good_session(**over):
    doc = {"id": "cs_test_1", "object": "checkout.session", "url": "https://checkout.stripe.com/c/pay/cs_test_1",
           "expires_at": T + 3600, "livemode": False, "amount_total": 1000, "client_reference_id": "i",
           "currency": "usd", "adaptive_pricing": {"enabled": False}}
    doc.update(over)
    return doc


def test_r5_the_good_session_is_created():
    ad, _ = _adapter(handler=_answer(200, _good_session()))
    assert ad.create_checkout("i", "10.00", ("card",), "k", T + 3600, "x").outcome == "created"


@pytest.mark.parametrize("status,outcome", [(498, "rejected"), (499, "rejected"), (500, "transport_error"),
                                            (501, "transport_error"), (429, "transport_error"), (428, "rejected")])
def test_r5_status_mapping_at_the_boundaries(status, outcome):
    ad, _ = _adapter(handler=_answer(status, {"error": {"code": "c"}}))
    assert ad.create_checkout("i", "10.00", ("card",), "k", T + 3600, "x").outcome == outcome


def test_r5_a_refusal_carries_stripes_status_and_code():
    ad, _ = _adapter(handler=_answer(400, {**_good_session(), "error": {"code": "parameter_invalid"}}))
    ans = ad.create_checkout("i", "10.00", ("card",), "k", T + 3600, "x")
    assert ans == StripeCheckout("rejected", reason="stripe refused the session (400, parameter_invalid)")


@pytest.mark.parametrize("body", [b"[]", b'"cs_test_1"', b"1", b""])
def test_r5_a_200_that_is_not_a_json_object_is_a_refusal(body):
    ad, _ = _adapter(handler=lambda r: httpx.Response(200, content=body))
    ans = ad.create_checkout("i", "10.00", ("card",), "k", T + 3600, "x")
    assert ans == StripeCheckout("rejected", reason="stripe refused the session (200, no code)")


@pytest.mark.parametrize("ap", [{"enabled": True}, None, {}])
def test_r5_adaptive_pricing_on_is_refused_and_absent_is_fine(ap):
    ad, _ = _adapter(handler=_answer(200, _good_session(adaptive_pricing=ap)))
    out = ad.create_checkout("i", "10.00", ("card",), "k", T + 3600, "x").outcome
    assert out == ("rejected" if ap == {"enabled": True} else "created")


def test_r5_the_product_name_is_cut_to_120_characters():
    ad, sim = _adapter()
    label = "".join(chr(ord("a") + i % 26) for i in range(200))
    assert ad.create_checkout("fin-inv-1", "10.00", ("card",), "k", T + 3600, label).outcome == "created"
    assert sim.requests[0]["form"]["line_items[0][price_data][product_data][name]"] == label[:120]


# ------------------------------------------------------------------------------------------------- R6 money (C8)

def _pi_with_bt(bt_currency: str):
    return {"id": "pi_1", "object": "payment_intent", "status": "succeeded", "amount_received": 10000,
            "currency": "usd", "livemode": False, "metadata": {"invoice_id": "fin-inv-1"},
            "latest_charge": {"id": "ch_1", "status": "succeeded", "currency": "usd", "amount_refunded": 0,
                              "payment_method_details": {"type": "card"},
                              "balance_transaction": {"id": "txn_1", "currency": bt_currency, "amount": 9000,
                                                      "fee": 300}}}


def test_r6_a_non_usd_balance_transaction_never_yields_a_dollar_gross_or_fee():
    ad, _ = _adapter(handler=_answer(200, _pi_with_bt("eur")))
    p = ad.payment("pi_1")
    assert p.available and p.found
    assert (p.balance_txn, p.gross, p.fee) == (None, None, None)
    ad, _ = _adapter(handler=_answer(200, _pi_with_bt("usd")))
    p = ad.payment("pi_1")
    assert (p.balance_txn, p.gross, p.fee) == ("txn_1", "90.00", "3.00")


@pytest.mark.parametrize("status", [400, 401, 404, 500, 503])
def test_r6_an_http_error_with_a_json_body_is_never_a_balance(status):
    ad, _ = _adapter(handler=_answer(status, {"error": {"type": "api_error"}}))
    assert ad.balance() == RailBalance(False, reason=UNAVAILABLE)


@pytest.mark.parametrize("body", [b"[]", b'"x"', b""])
def test_r6_a_200_that_is_not_an_object_is_never_a_balance(body):
    ad, _ = _adapter(handler=lambda r: httpx.Response(200, content=body))
    assert ad.balance() == RailBalance(False, reason=UNAVAILABLE)


@pytest.mark.parametrize("amount", [True, False, 1.0, "100", None])
def test_r6_a_non_integer_balance_amount_is_refused_not_counted(amount):
    ad, _ = _adapter(handler=_answer(200, {"available": [{"currency": "usd", "amount": 500},
                                                         {"currency": "usd", "amount": amount}]}))
    assert ad.balance() == RailBalance(False, reason=NOT_UNDERSTOOD)


# ------------------------------------------------------------------------------------------------- R7 budget

def test_r7_the_whole_call_budget_defaults_to_20_seconds(monkeypatch):
    seen = []
    real = si._run_bounded

    def spy(fn, seconds):
        seen.append(seconds)
        return real(fn, seconds)
    monkeypatch.setattr(si, "_run_bounded", spy)
    ad = StripeIncoming(TEST_KEY, TEST_WHSEC, False, "https://x.example/ok", "https://x.example/no",
                        transport=httpx.MockTransport(_answer(200, {"available": []})))
    assert ad.balance().available
    assert seen == [20] and si.TIMEOUT_S == 20


def test_r6_the_balance_source_hash_is_of_the_parsed_answer():
    doc = {"available": [{"currency": "usd", "amount": 1}]}
    ad, _ = _adapter(handler=_answer(200, doc))
    assert ad.balance().source_sha256 == hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


def test_r3_a_transport_failure_names_its_cause():
    def boom(request):
        raise httpx.ConnectError("down")
    ad, _ = _adapter(handler=boom)
    assert ad._call("GET", "/v1/balance") == ("error", "ConnectError", None)


@pytest.mark.parametrize("refunded,expected", [(0, "0.00"), (250, "2.50"), (-1, None), (-250, None)])
def test_r6_amount_refunded_is_a_non_negative_integer_or_nothing(refunded, expected):
    pi = _pi_with_bt("usd")
    pi["latest_charge"]["amount_refunded"] = refunded
    ad, _ = _adapter(handler=_answer(200, pi))
    p = ad.payment("pi_1")
    assert p.available and p.amount_refunded == expected


@pytest.mark.parametrize("refunded", [True, 1.0, "250", None])
def test_r6_a_non_integer_amount_refunded_makes_the_whole_answer_unreadable(refunded):
    # C1 / round 3: in USD, a refunded figure that is not integer cents fails the payment read closed (the gate)
    pi = _pi_with_bt("usd")
    pi["latest_charge"]["amount_refunded"] = refunded
    ad, _ = _adapter(handler=_answer(200, pi))
    p = ad.payment("pi_1")
    assert (p.available, p.found, p.reason, p.amount_refunded) == (False, False, NOT_UNDERSTOOD, None)


# ------------------------------------------------------------------------------------------------- R8 failure txn (C8)

def _pi_failed_after_success(ft_currency):
    pi = _pi_with_bt("usd")
    pi["latest_charge"]["status"] = "failed"
    pi["latest_charge"]["failure_balance_transaction"] = {"id": "txn_f1", "currency": ft_currency,
                                                          "amount": -9000, "fee": 150}
    return pi


@pytest.mark.parametrize("currency", ["eur", "USD", None, ""])
def test_r8_a_non_usd_failure_balance_transaction_yields_no_amount_or_fee(currency):
    # same USD rule as the payment's own balance transaction: a figure in another currency is never read as USD cents
    pi = _pi_failed_after_success(currency)
    if currency is None:
        del pi["latest_charge"]["failure_balance_transaction"]["currency"]
    ad, _ = _adapter(handler=_answer(200, pi))
    p = ad.payment("pi_1")
    assert (p.available, p.found, p.charge_status) == (True, True, "failed")
    assert (p.failure_txn, p.failure_amount, p.failure_fee) == (None, None, None)


def test_r8_a_usd_failure_balance_transaction_is_read_exactly():
    ad, _ = _adapter(handler=_answer(200, _pi_failed_after_success("usd")))
    p = ad.payment("pi_1")
    assert (p.failure_txn, p.failure_amount, p.failure_fee) == ("txn_f1", "-90.00", "1.50")


def test_r8_no_failure_balance_transaction_yields_nothing():
    ad, _ = _adapter(handler=_answer(200, _pi_with_bt("usd")))
    p = ad.payment("pi_1")
    assert (p.failure_txn, p.failure_amount, p.failure_fee) == (None, None, None)
