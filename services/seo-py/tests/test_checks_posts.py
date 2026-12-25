"""The profile-posts check end to end: the client's own words, the owner's approval, nothing posted."""

from __future__ import annotations

import pytest

from checks_support import found, opened, report, run, supplied

KIND = "profile-posts"
OFFER = {"kind": "offer", "regulated": "none", "title": "Winter special", "details": "Book a visit with our team.",
         "start": "2026-10-01", "start_time": "09:00", "end": "2026-10-20", "end_time": "18:00"}


def body(over: dict | None = None, **items) -> dict:
    return supplied(**({"domain": "acme.test", "language": "en", "vertical": "hvac", "local_time": "2026-10-09T10:00",
                        "item_ids": list(items), "items": list(items.values())} | (over or {})))


@pytest.fixture
def o(hd):
    return opened(hd)


def test_items_become_drafts_or_a_reason(o):
    got = o.ok(run(o, KIND, body(
        good=OFFER | {"discount": {"percent": 15}, "coupon_code": "SAVE15", "terms": "Limit per household.",
                      "redeem_url": "https://acme.test/offer"},
        ended=OFFER | {"end": "2026-10-05"}, call=OFFER | {"details": "Call 202 555 0100 now."})), 201)
    assert found(got) == {"good": "post_drafted", "ended": "not_drafted", "call": "not_drafted"}
    by_ref = {f["ref"]: f for f in got["result"]["findings"]}
    assert by_ref["good"]["detail"]["text"] == "15% off. Book a visit with our team."
    assert by_ref["good"]["detail"]["show_until"] == "2026-10-20T18:00"
    assert (by_ref["ended"]["detail"]["why"], by_ref["call"]["detail"]["why"]) == ("offer expired", "phone in text")
    assert all(f["needs_person"] for f in by_ref.values())
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "SAVE15" in doc and "Nothing was posted." in doc and "Before you approve a post" in doc


def test_a_backdated_clock_cannot_revive_an_offer(o):
    o.refused(run(o, KIND, body({"local_time": "2026-10-04T10:00"}, ended=OFFER | {"end": "2026-10-05"})), 422,
              "CHECK_INPUT_INVALID")


def test_a_link_or_site_that_is_not_the_clients_is_not_used(o):
    o.refused(run(o, KIND, body({"domain": "globex.test"}, a=OFFER)), 403, "DOMAIN_NOT_AUTHORIZED")
    got = o.ok(run(o, KIND, body(a=OFFER | {"redeem_url": "https://globex.test/offer"})), 201)
    assert got["result"]["findings"][0]["detail"] == {"why": "link offsite"}


@pytest.mark.parametrize("over", [{"item_ids": ["a", "b"]}, {"items": [OFFER | {"id": "x"}]},
                                  {"items": [{"kind": "gift"}]}])
def test_malformed_packs_are_refused(o, over):
    o.refused(run(o, KIND, body(over, a=OFFER)), 422, "CHECK_INPUT_INVALID")
