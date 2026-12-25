"""ADR 0009, amendment "a question that learns nothing" (finding CAP): asking Stripe again and hearing the same leaves no
record; anything else, a failed answer too, is recorded before anybody uses it; every call that changes something at Stripe is
recorded before it is made, as ever."""

from __future__ import annotations

import pytest

from service import QuietGather
from stripe_sim import SimStripe
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, status
from test_close_pages import close
from test_marks_and_claims import job
from test_one_register import feed
from test_redteam_round2 import bend, durable, is_not_ok, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)

import httpx


def types(hr, since=0):
    return [e["event_type"] for e in hr.ledger.events[since:]]


@pytest.mark.parametrize("what", ["paid", "open page beside a wire", "debit on its way", "disputed", "lost"])
def test_the_same_answer_again_writes_nothing_and_is_asked_all_the_same(st, what):  # noqa: F811
    if what in ("open page beside a wire", "debit on its way"):
        iid = issued(st)
        cs = pay_page(st, iid)["checkout"]
        if what == "debit on its way":
            st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
            completed(st, cs)
        else:
            feed(st, 1, token=iid)
    else:
        iid, _, pi = paid(st)
        if what != "paid":
            du = st.sim.dispute(pi)
            if what == "lost":
                st.sim.close_dispute(du, won=False)
            st.ok(dispute_event(st, "created", du, pi))
    first = status(st, iid)
    events, lines, asked = len(st.ledger.events), len(st.svc.log), len(st.sim.requests)
    for n in range(1, 6):
        st.clock.advance(minutes=10)
        s = status(st, iid)
        assert s["asked_at"] > first["asked_at"] and s["stripe_unchanged_since"] == first["stripe_unchanged_since"]
        assert {**s, "asked_at": 0} == {**first, "asked_at": 0}
        assert len(st.sim.requests) >= asked + n
    assert (types(st, events), len(st.svc.log)) == ([], lines)


def test_news_is_recorded_before_it_is_booked(st):  # noqa: F811
    iid, _, pi = paid(st)
    since = is_ok(st, iid)["stripe_unchanged_since"]
    n = len(st.ledger.events)
    st.clock.advance(minutes=10)
    st.sim.refund(pi, 100)
    s = is_not_ok(st, iid, "part")
    assert s["stripe_unchanged_since"] > since
    seen = types(st, n)
    assert seen.count("crossing_stripe_answered") == 2                          # the payment and its refunds; not the disputes
    assert seen.index("crossing_stripe_answered") < seen.index("journal_entry_posted")
    e = next(e for e in st.ledger.events[n:] if e["event_type"] == "crossing_stripe_answered")
    assert set(e["payload"]) == {"port", "action", "args_sha256", "answer_sha256", "answered", "op_sha256"}
    n = len(st.ledger.events)
    is_not_ok(st, iid, "part")
    assert len(st.ledger.events) == n


def test_news_that_cannot_be_recorded_is_not_used_and_not_forgotten(st):  # noqa: F811
    iid, _, pi = paid(st)
    is_ok(st, iid)
    st.sim.refund(pi)
    entries, st.ledger.fail_all = len(st.svc.entries), True
    status(st, iid, 503)
    st.ledger.fail_all = False
    assert len(st.svc.entries) == entries
    n = len(st.ledger.events)
    is_not_ok(st, iid, "gone")
    new = [e["payload"]["action"] for e in st.ledger.events[n:] if e["event_type"] == "crossing_stripe_answered"]
    assert sorted(new) == ["payment", "refunds"]                                # the one that failed to be recorded too


@pytest.mark.parametrize("path", ["/v1/payment_intents/", "/v1/refunds", "/v1/disputes"])
def test_a_failed_read_is_never_unchanged(st, path):  # noqa: F811
    """One of the three has no answer: recorded once, said every time, and no yes; the way back is recorded too."""
    iid, _, _ = paid(st)
    is_ok(st, iid)
    bend(st, path, lambda d: (500, {}))
    n = len(st.ledger.events)
    for _ in range(4):
        s = is_not_ok(st, iid, "unclear")
        assert s["stripe"] == "failed" and s["stripe_unchanged_since"] is None and s["why"] == ["STRIPE_NOT_READABLE"]
    failed = [e for e in st.ledger.events[n:] if e["event_type"] == "crossing_stripe_answered"]
    assert [e["payload"]["answered"] for e in failed] == [False]
    bend(st, None, None)
    n = len(st.ledger.events)
    assert is_ok(st, iid)["stripe_unchanged_since"] is not None
    assert types(st, n).count("crossing_stripe_answered") == 1


def test_an_answer_that_changes_and_changes_back_is_three_records(st):  # noqa: F811
    iid, _, pi = paid(st)
    is_ok(st, iid)
    ch = st.sim.charges[st.sim.pis[pi]["latest_charge"]]
    for flag in (True, False, True):
        ch["disputed"] = flag
        n = len(st.ledger.events)
        status(st, iid)
        assert types(st, n).count("crossing_stripe_answered") == 1


def test_an_answer_nobody_understands_is_refused_once_on_the_ledger(st):  # noqa: F811
    iid, _, _ = paid(st)
    is_ok(st, iid)
    bend(st, "/v1/payment_intents/", lambda d: (200, {**d, "currency": "dollars"}))
    is_not_ok(st, iid, "unclear")
    n = len(st.ledger.events)
    is_not_ok(st, iid, "unclear")
    assert len(st.ledger.events) == n and types(st).count("adapter_answer_refused") == 1


def test_what_changes_something_at_stripe_is_recorded_before_it_is_made(st):  # noqa: F811
    iid = issued(st)
    before = []

    def handle(request):
        if request.method == "POST":
            before.append((request.url.path.rsplit("/", 1)[-1], types(st).count("crossing_stripe_requested")))
        return SimStripe.handle(st.sim, request)
    st.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
    n = types(st).count("crossing_stripe_requested")
    pay_page(st, iid)
    m = types(st).count("crossing_stripe_requested")
    st.ok(close(st, iid))
    assert before[0] == ("sessions", n + 1) and before[1] == ("expire", m + 1)
    st.ok(page(st, iid))
    posts = len(before)
    st.ledger.fail_all = True
    assert close(st, iid).status_code == 503 and len(before) == posts           # no record, no call
    st.ledger.fail_all = False


def test_an_event_of_stripes_is_recorded_as_before(st):  # noqa: F811
    iid, _, pi = paid(st)
    is_ok(st, iid)
    n = len(st.ledger.events)
    st.ok(send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))
    assert "crossing_stripe_requested" in types(st, n)


def test_a_restart_hears_everything_once_more(tmp_path, keys):  # noqa: F811
    hr = durable(tmp_path, keys)
    iid = issued(hr)
    cs = pay_page(hr, iid)["checkout"]
    hr.sim.pay(cs["session_id"], method="card")
    completed(hr, cs)
    is_ok(hr, iid)
    hr.svc.close()
    hr.clock.advance(seconds=1)
    again = durable(tmp_path, keys, hr)
    n = len(again.ledger.events)
    is_ok(again, iid)
    assert types(again, n) == ["crossing_stripe_answered"] * 3
    is_ok(again, iid)
    assert len(again.ledger.events) == n + 3
    again.svc.close()


def test_the_silence_of_a_day_is_counted_once(st):  # noqa: F811
    iid, _, _ = paid(st)
    asked = len(st.sim.requests)
    for _ in range(7):
        is_ok(st, iid)
    asked = len(st.sim.requests) - asked
    bend(st, "/v1/refunds", lambda d: (500, {}))
    is_not_ok(st, iid)
    bend(st, None, None)
    job(st)
    assert "stripe_reads_counted" not in types(st)                              # the day is not over
    st.clock.advance(days=1)
    for _ in range(2):
        job(st)
    e, = [e for e in st.ledger.events if e["event_type"] == "stripe_reads_counted"]
    assert e["payload"]["asked"] == asked + 3 and e["payload"]["no_answer"] == 1
    assert e["payload"]["by_subject"] == [[iid, asked + 3, 1]]


def test_only_a_named_read_is_quiet(st):  # noqa: F811
    """The gatherer itself: whatever is not on the list of reads is recorded before it is made, also at Stripe."""
    n, seen = len(st.ledger.events), []
    g = QuietGather(st.svc, "op-quiet-1", "intel_02_receivables", "inv-x")
    for port, action in (("stripe", "expire"), ("stripe", "create_checkout"), ("stripe", "something_new")):
        m = len(st.ledger.events)
        g.call(port, action, ("x",), lambda m=m: seen.append(len(st.ledger.events) - m), None)
    assert len(seen) == 3 and min(seen) >= 1
    assert "crossing_stripe_answered" not in types(st, n)
