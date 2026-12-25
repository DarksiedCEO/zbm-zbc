"""Our own payment setup, asked before a client gets an invoice: the two addresses Stripe sends him back to, and whether
Stripe's signed events reach us (svc_money_setup.py). Through the real routes and a simulated Stripe."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from helpers import Harness
from test_audit_desk_requests import issued, pay_page, st  # noqa: F401  (st: a fixture)
from test_audit_desk_status import completed
from test_marks_and_claims import job
from test_stripe_incoming import CANCEL, SUCCESS, keys, make, send  # noqa: F401  (keys: a fixture)

PATH = "/fin/v1/audit-desk/money-setup"


def setup(hr) -> dict:
    return hr.ok(hr.get(PATH, caller="audit_desk"))


def wrong(hr):
    body = {"id": "cs_test_1", "object": "checkout.session"}
    return send(hr, "checkout.session.completed", body, secret="whsec_other")


def second_page(hr, hours: int) -> None:
    """Another open page, made now."""
    now, rec = hr.clock.now(), next(iter(hr.svc.db["stripe_sessions"].values()))
    rec = {k: v for k, v in rec.items() if k != "expired_at"}
    hr.svc.db["stripe_sessions"]["cs_test_second"] = {
        **rec, "session_id": "cs_test_second", "status": "open", "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=hours)).isoformat()}


def test_it_states_the_two_addresses_and_no_secret(st):  # noqa: F811
    said = setup(st)
    assert (said["success_url"], said["cancel_url"]) == (SUCCESS, CANCEL)
    assert (said["stripe_incoming"], said["livemode"]) == (True, False)
    assert (said["events"], said["events_last_at"]) == ("never", None)
    assert not any(w in json.dumps(said) for w in ("whsec", "sk_", "acme"))
    before = repr(st.svc.db)
    setup(st)
    assert repr(st.svc.db) == before                                          # nothing is written


def test_without_stripe_it_says_so():
    said = setup(Harness().ready())
    assert (said["stripe_incoming"], said["events"], said["success_url"]) == (False, None, None)


def test_only_the_audit_desk_may_ask(st):  # noqa: F811
    for caller in ("onboarding", "scheduler", "seo_02", "rail_gateway", None):
        assert st.get(PATH, caller=caller).status_code in (401, 403), caller


def test_a_signed_event_is_ok_and_a_wrong_secret_shows_with_the_first_payment(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.clock.advance(hours=23, minutes=6)                                   # over; the desk looks, and Stripe says paid
    st.ok(st.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk"))
    assert wrong(st).status_code == 409 and setup(st)["events"] == "never"  # one can be a late delivery
    assert wrong(st).status_code == 409 and setup(st)["events"] == "refused"
    completed(st, cs)                                                       # the secret is mended, Stripe repeats
    said = setup(st)
    assert said["events"] == "ok" and said["events_last_at"] is not None


def test_a_stranger_with_bad_signatures_stops_nothing(st):  # noqa: F811
    for _ in range(5):
        wrong(st)
    assert setup(st)["events"] == "never"
    cs = pay_page(st, issued(st))["checkout"]
    wrong(st)
    assert setup(st)["events"] == "never"                                   # a page is open: no event is due
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    for _ in range(5):
        wrong(st)
    assert setup(st)["events"] == "ok"                                      # its event came


def test_a_secret_changed_at_stripe_and_not_here_shows_when_the_next_page_is_over(st):  # noqa: F811
    first = pay_page(st, issued(st))["checkout"]
    st.sim.pay(first["session_id"], method="card")
    completed(st, first)
    st.clock.advance(hours=1)
    second_page(st, 23)
    wrong(st), wrong(st)
    st.clock.advance(hours=22)
    assert setup(st)["events"] == "ok"
    st.clock.advance(hours=1, minutes=6)
    assert setup(st)["events"] == "refused"


@pytest.mark.parametrize("closed_by_us", [False, True])
def test_a_page_that_ended_without_any_event_means_that_none_arrives(st, closed_by_us):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    if closed_by_us:
        inv = st.svc.db["invoices"][iid]
        st.svc.db["invoices"][iid] = {**inv, "status": "void"}
        assert st.svc.job_stripe_sessions("j1")["closed"] == 1
    else:
        st.clock.advance(hours=23)
    st.clock.advance(minutes=59)
    assert setup(st)["events"] == "never"
    st.clock.advance(minutes=2)
    assert setup(st)["events"] == "silent"
    sid = next(iter(st.svc.db["stripe_sessions"]))
    st.ok(send(st, "checkout.session.expired", {"id": sid, "object": "checkout.session"}))
    assert setup(st)["events"] == "ok"


def test_an_event_from_before_the_page_does_not_speak_for_it(st):  # noqa: F811
    first = pay_page(st, issued(st))["checkout"]
    st.sim.pay(first["session_id"], method="card")
    completed(st, first)
    st.clock.advance(hours=30)
    assert setup(st)["events"] == "ok"                                      # its page had its event
    second_page(st, 0)
    st.clock.advance(hours=2)
    assert setup(st)["events"] == "silent"


def test_a_restart_remembers_the_last_event(st):  # noqa: F811
    cs = pay_page(st, issued(st))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    last = setup(st)["events_last_at"]
    del st.svc.__dict__["_event_heard_at"]
    st.clock.advance(hours=48)
    assert (setup(st)["events"], setup(st)["events_last_at"]) == ("ok", last)


def test_an_event_that_waits_for_stripe_counts_as_heard(st):  # noqa: F811
    cs = pay_page(st, issued(st))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.sim.fail_next = [500] * 9
    r = send(st, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    assert r.status_code == 503 and setup(st)["events"] == "ok"


def told(hr, status="open"):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == "stripe_events_missing" and b["status"] == status]


def test_andre_hears_of_it_from_the_hourly_job_once_and_it_ends_by_itself(st):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    job(st)
    assert not told(st)
    st.clock.advance(hours=24, minutes=1)
    job(st)
    b, = told(st)
    assert b["owner"] == "andre" and b["word"] == "silent" and "webhook endpoint" in b["note"]
    lines = len(st.svc.log)
    st.svc.check_stripe_events()
    assert len(st.svc.log) == lines                                         # once
    wrong(st), wrong(st)
    st.svc.check_stripe_events()
    assert [b["word"] for b in told(st)] == ["refused"] and "FIN_STRIPE_WEBHOOK_SECRET" in told(st)[0]["note"]
    assert not any(w in json.dumps(told(st)) for w in ("whsec", iid, "acme"))
    sid = next(iter(st.svc.db["stripe_sessions"]))
    st.ok(send(st, "checkout.session.expired", {"id": sid, "object": "checkout.session"}))
    job(st)
    assert not told(st) and len(told(st, "resolved")) == 1


def test_no_break_where_stripe_is_not_wired():
    hr = Harness().ready()
    hr.svc.check_stripe_events()
    assert not told(hr)


@pytest.mark.parametrize("ended", ["closed", "paid"])
def test_a_stranger_beside_a_page_that_has_just_ended_stops_nothing(st, ended):  # noqa: F811
    """Stripe's event is on its way for some seconds: the word would close every open page at once."""
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    for _ in range(3):
        wrong(st)
    if ended == "closed":
        st.ok(st.post(f"/fin/v1/invoices/{iid}/stripe-checkout/close", {"request_id": "c1"}, caller="audit_desk"))
    else:                                                                   # seen at Stripe before its event came
        page = st.svc.db["stripe_sessions"][cs["session_id"]]
        st.svc.db["stripe_sessions"][cs["session_id"]] = {**page, "status": "complete"}
    assert next(iter(st.svc.db["stripe_sessions"].values()))["status"] != "open"
    assert setup(st)["events"] == "never"
    st.clock.advance(minutes=4)
    assert setup(st)["events"] == "never"
    st.clock.advance(minutes=2)
    assert setup(st)["events"] == "refused"
