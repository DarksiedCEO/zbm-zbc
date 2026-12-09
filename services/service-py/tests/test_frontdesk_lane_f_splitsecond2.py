"""Lane F AEGIS rt-splitsecond round 2 (on 89ccabb): deterministic regressions. The clock is injected (FixedClock);
nothing sleeps (threads meet on events). Fixture data only (555-01xx numbers); the SMS sender is a fake.

1. race-exploited: the fallback text-back for a caller with no readable caller id skipped the per-number lock, so a
   transfer result and a tick could both pass "already held?", read the clock in different seconds and collide in
   the store: 409 FD_EVENT_ID_REUSED out of a transfer result whose outcome was already on file. Same unlocked path:
   two deliveries of one missed call with no caller id.
2. A fallback text-back the provider failed was never retried (any "xfer-" record settled it). It now stays owed,
   with a bound and a backoff, and every retry reads consent again."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

import frontdesk as fdm
import frontdesk_calls as fc
from clock import FixedClock
from frontdesk import FrontDeskError, epoch
from helpers import T0, Harness, rid
from ports import Ports

FD = "/svc/v1/frontdesk"
CLIENT = "client-a"
TIMEOUT = 20
NUMBER = "+13105550181"


class ScriptedSender:
    """Answers each send with the next scripted result (the last one repeats); records every message."""

    wired = True

    def __init__(self, results: list[str]) -> None:
        self.results = list(results)
        self.sent: list = []

    def send(self, msg) -> str:
        self.sent.append(msg)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


def routing() -> dict:
    return {"request_id": rid(), "time_zone": "America/Los_Angeles",
            "business_hours": {d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
            "on_call": [{"staff_id": "staff-a", "days": ["tue"], "start": "09:00", "end": "17:00"}],
            "ring_timeout_seconds": TIMEOUT, "sms_from": "+13105550111", "callback_number": "+13105550112"}


def make_desk(tmp_path, sender) -> Harness:
    ports = Ports.default()
    ports.senders["sms"] = sender
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports, clock=FixedClock(T0))
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    h.clock.at = T0 + timedelta(microseconds=500_000)       # half a second in: a 1 s step crosses a second boundary
    return h


@pytest.fixture
def desk(tmp_path):
    return make_desk(tmp_path, ScriptedSender(["sent"]))


def open_transfer(h, case_id: str, number) -> dict:
    body = {"case_id": case_id, "client_id": CLIENT, "caller_id": number, "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA", "need": "booking"}
    return h.ok(h.post(f"{FD}/transfers", body, caller="voice_gateway"), 201)


def report(h, case_id: str) -> dict:
    return h.ok(h.post(f"{FD}/transfers/{case_id}/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                       caller="voice_gateway"))


def tick(h) -> dict:
    return h.ok(h.post(f"{FD}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler"))


def textback_records(h, mcid: str) -> list[dict]:
    return [r for r in h.svc.frontdesk.log.records() if r["kind"] == "textback" and r["data"]["missed_call_id"] == mcid]


def second_caller_meets_first(h, monkeypatch, second) -> dict:
    """While the first text-back decision is being made (inside textback.decide), run ``second`` on another thread
    until it reaches the text-back's lock, then move the clock one second on (the readings straddle a second) and
    let the first finish. Returns what the second thread got."""
    fd = h.svc.frontdesk
    real_decide, real_lock = fdm.textback.decide, fd.textback_lock
    at_lock, got, first = threading.Event(), {}, [True]

    def lock_seen(mcid: str):
        if threading.current_thread().name == "second":
            at_lock.set()
        return real_lock(mcid)

    def run_second() -> None:
        try:
            got["out"] = second()
        except FrontDeskError as exc:
            got["err"] = (exc.status, exc.code)

    def slow_decide(*a, **kw):
        if first[0]:
            first[0] = False
            got["thread"] = threading.Thread(target=run_second, name="second")
            got["thread"].start()
            assert at_lock.wait(10), "the second request never reached the text-back lock"
            h.clock.advance(seconds=1)
        return real_decide(*a, **kw)

    monkeypatch.setattr(fd, "textback_lock", lock_seen)
    monkeypatch.setattr(fdm.textback, "decide", slow_decide)
    return got


# ---------------------------------------------------------------- 1. no readable caller id: one decision, no 409
def test_a_late_result_and_a_tick_racing_on_an_anonymous_fallback_never_answer_an_error(desk, monkeypatch):
    open_transfer(desk, "an1", None)
    desk.clock.advance(seconds=TIMEOUT + 5)                  # the report is late: the fallback is owed
    got = second_caller_meets_first(desk, monkeypatch, lambda: desk.svc.calldesk.transfer_tick())
    view = report(desk, "an1")                               # a 200 from the record, never a 409
    got["thread"].join(10)
    assert view["status"] == "fallback_message_and_text_back" and "text_back_error" not in view
    assert view["text_back"]["reason"] == "blocked_caller_id"
    assert "err" not in got and got["out"]["errors"] == []
    recs = textback_records(desk, "xfer-an1")
    assert [r["id"] for r in recs] == ["xfer-an1#1"]          # decided once
    assert desk.ports.senders["sms"].sent == []


def test_two_deliveries_of_an_anonymous_missed_call_straddling_a_second_decide_once(desk, monkeypatch):
    body = {"missed_call_id": "mc-anon", "client_id": CLIENT, "caller_id": None, "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA", "spanish": False}
    fd, cfg = desk.svc.frontdesk, desk.svc.calldesk.config(CLIENT)
    got = second_caller_meets_first(desk, monkeypatch, lambda: fd.missed_call("voice_gateway", dict(body), cfg))
    first = fd.missed_call("voice_gateway", dict(body), cfg)
    got["thread"].join(10)
    assert "err" not in got
    assert first["duplicate"] is False and got["out"]["duplicate"] is True
    assert got["out"]["reason"] == first["reason"] == "blocked_caller_id"
    assert [r["id"] for r in textback_records(desk, "mc-anon")] == ["mc-anon#1"]


def test_a_record_already_held_for_the_same_text_back_is_returned_not_refused(desk):
    """The store's IdConflict for one text-back attempt (a reading a second later) answers from the record."""
    fd = desk.svc.frontdesk
    now = epoch(desk.clock.now())
    base = {"missed_call_id": "mc-held", "client_id": CLIENT, "number": None, "attempt": 1, "t": now, "call": {}}
    first = fd._textback_record(dict(base), "do_not_send", "blocked_caller_id")
    again = fd._textback_record(dict(base, t=now + 1), "do_not_send", "blocked_caller_id")
    assert first["duplicate"] is False and again["duplicate"] is True and again["reason"] == "blocked_caller_id"
    with pytest.raises(FrontDeskError) as err:                # another text-back under the id is still refused
        fd._textback_record(dict(base, client_id="client-b"), "do_not_send", "blocked_caller_id")
    assert (err.value.status, err.value.code) == (409, "FD_EVENT_ID_REUSED")
    assert len(textback_records(desk, "mc-held")) == 1


def test_a_text_back_that_cannot_be_asked_for_leaves_the_recorded_outcome_answered(desk, monkeypatch):
    open_transfer(desk, "an2", NUMBER)
    desk.clock.advance(seconds=TIMEOUT + 5)
    fd = desk.svc.frontdesk

    def down(body, cfg):
        raise FrontDeskError(503, "FD_STORE_CLOSED")

    monkeypatch.setattr(fd, "textback_request", down)
    view = report(desk, "an2")
    assert view["status"] == "fallback_message_and_text_back" and view["text_back_error"] == "FD_STORE_CLOSED"
    monkeypatch.undo()
    assert tick(desk)["text_backs"] == ["an2"]                # still owed: the next tick sends it
    assert len(desk.ports.senders["sms"].sent) == 1


# ---------------------------------------------------------------- 2. provider-failed fallback: bounded retry
def late_fallback(h, case_id: str) -> dict:
    open_transfer(h, case_id, NUMBER)
    h.clock.advance(seconds=TIMEOUT + 5)
    return tick(h)


def test_a_fallback_that_fails_once_then_succeeds_delivers_exactly_one_text(tmp_path):
    h = make_desk(tmp_path, ScriptedSender(["failed", "sent"]))
    first = late_fallback(h, "rf1")
    assert first["text_backs"] == ["rf1"] and first["errors"] == []
    assert tick(h)["text_backs"] == []                        # inside the backoff: not yet
    h.clock.advance(seconds=fc.FALLBACK_RETRY_BASE_SECONDS)
    assert tick(h)["text_backs"] == ["rf1"]
    for _ in range(4):                                        # settled: never again
        h.clock.advance(seconds=600)
        assert tick(h)["text_backs"] == []
    recs = textback_records(h, "xfer-rf1")
    assert [(r["id"], r["data"]["action"]) for r in recs] == [("xfer-rf1#1", "send_failed"), ("xfer-rf1#2", "sent")]
    sender = h.ports.senders["sms"]
    assert len(sender.sent) == 2 and [m.message_id for m in sender.sent] == ["tb-xfer-rf1-1", "tb-xfer-rf1-2"]
    assert report(h, "rf1")["text_back"]["action"] == "sent"  # the gateway's view is the latest attempt


def test_a_fallback_that_always_fails_stops_at_the_bound(tmp_path):
    h = make_desk(tmp_path, ScriptedSender(["failed"]))
    late_fallback(h, "rf2")
    for _ in range(10):
        h.clock.advance(seconds=3600)
        tick(h)
    recs = textback_records(h, "xfer-rf2")
    assert [r["id"] for r in recs] == [f"xfer-rf2#{n}" for n in range(1, fc.FALLBACK_MAX_SENDS + 1)]
    assert all(r["data"]["action"] == "send_failed" for r in recs)
    assert len(h.ports.senders["sms"].sent) == fc.FALLBACK_MAX_SENDS


def test_the_backoff_doubles_after_each_failure(tmp_path):
    h = make_desk(tmp_path, ScriptedSender(["failed"]))
    late_fallback(h, "rf3")
    base = fc.FALLBACK_RETRY_BASE_SECONDS
    h.clock.advance(seconds=base - 1)
    assert tick(h)["text_backs"] == []
    h.clock.advance(seconds=1)
    assert tick(h)["text_backs"] == ["rf3"]                   # attempt 2 at +base
    h.clock.advance(seconds=2 * base - 1)
    assert tick(h)["text_backs"] == []
    h.clock.advance(seconds=1)
    assert tick(h)["text_backs"] == ["rf3"]                   # attempt 3 at +2 * base
    assert len(h.ports.senders["sms"].sent) == 3


def test_a_retry_never_texts_someone_who_opted_out_after_the_failure(tmp_path):
    h = make_desk(tmp_path, ScriptedSender(["failed", "sent"]))
    late_fallback(h, "rf4")
    h.ok(h.post(f"{FD}/consent/events", {"event_id": "stop-rf4", "kind": "inbound_sms", "client_id": CLIENT,
                                         "number": NUMBER, "text": "STOP"}, caller="sms_gateway"), 201)
    h.clock.advance(seconds=fc.FALLBACK_RETRY_BASE_SECONDS)
    tick(h)
    recs = textback_records(h, "xfer-rf4")
    assert [r["id"] for r in recs] == ["xfer-rf4#1", "xfer-rf4#2"]
    assert recs[1]["data"]["action"] == "do_not_send" and recs[1]["data"]["reason"] == "opted_out"
    assert len(h.ports.senders["sms"].sent) == 1              # only the failed first attempt reached the sender
    h.clock.advance(seconds=3600)
    assert tick(h)["text_backs"] == []                        # a refusal settles it


def test_an_owed_retry_and_its_count_survive_a_restart(tmp_path):
    h = make_desk(tmp_path, ScriptedSender(["failed"]))
    late_fallback(h, "rf5")
    h.clock.advance(seconds=fc.FALLBACK_RETRY_BASE_SECONDS)
    tick(h)                                                   # two failures on file
    rebuilt = fc.CallDesk(h.svc.frontdesk)                    # a new call desk reads the failures from the log
    h.clock.advance(seconds=3600)
    assert rebuilt.transfer_tick()["text_backs"] == ["rf5"]
    h.clock.advance(seconds=3600)
    assert rebuilt.transfer_tick()["text_backs"] == []        # the bound counts the attempts made before the restart
    assert len(h.ports.senders["sms"].sent) == fc.FALLBACK_MAX_SENDS


def test_a_gateway_redelivery_after_a_failed_send_is_answered_from_the_record(tmp_path):
    """Only the tick retries; a second report never sends again."""
    h = make_desk(tmp_path, ScriptedSender(["failed", "sent"]))
    late_fallback(h, "rf6")
    h.clock.advance(seconds=3600)
    view = report(h, "rf6")
    assert view["duplicate"] is True and view["text_back"]["action"] == "send_failed"
    assert len(h.ports.senders["sms"].sent) == 1


def test_another_texts_allowed_send_still_counts_for_the_repeat_rule_on_a_retry(tmp_path):
    """Only this text-back's own provider-failed sends are left out of the 5-minute rule."""
    h = make_desk(tmp_path, ScriptedSender(["failed", "sent"]))
    late_fallback(h, "rf7")
    h.clock.advance(seconds=301)                              # out of the window of the failed attempt's decision
    mc = {"missed_call_id": "mc-other", "client_id": CLIENT, "caller_id": NUMBER, "line_type": "mobile",
          "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA",
          "occurred_at": h.clock.now().isoformat()}
    assert h.ok(h.post(f"{FD}/missed-calls", mc, caller="voice_gateway"), 201)["action"] == "sent"
    assert tick(h)["text_backs"] == ["rf7"]                   # the retry is due, but a text just went out
    last = textback_records(h, "xfer-rf7")[-1]["data"]
    assert last["action"] == "do_not_send" and last["reason"] == "texted_within_5_minutes"
    assert len(h.ports.senders["sms"].sent) == 2
