"""Lane F round 3 (AEGIS rt-splitsecond on a2aeaec): deterministic regressions for the two warm-transfer races and the
two out-of-class items, through the service's own routes where a route exists. The clock is injected (FixedClock);
nothing sleeps. Fixture data only (555-01xx numbers); the SMS sender is a recording fake.

- race-exploited: at the deadline instant the tick and an in-time report were both entitled to decide.
- toctou-window: the report decided with one clock reading and stamped with another.
- (a) one fallback text-back that raised stopped the tick and was never retried.
- (b) an opt-in redelivered under the same event_id a second later was refused as a reused id."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

import frontdesk_calls as fc
import transfer_router as tr
from clock import FixedClock
from frontdesk import FrontDeskError, epoch
from helpers import T0, Harness, RecordingSender, rid
from ports import Ports

FD = "/svc/v1/frontdesk"
CLIENT = "client-a"
CALLER = "+13105550150"
TIMEOUT = 20
OPENED = T0 + timedelta(microseconds=750_000)          # a sub-second opening: the old code floored it to T0
LAST_IN_TIME = OPENED + timedelta(seconds=TIMEOUT) - timedelta(microseconds=1)
FIRST_LATE = OPENED + timedelta(seconds=TIMEOUT)


def routing() -> dict:
    return {"request_id": rid(), "time_zone": "America/Los_Angeles",
            "business_hours": {d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
            "on_call": [{"staff_id": "staff-a", "days": ["tue"], "start": "09:00", "end": "17:00"}],
            "ring_timeout_seconds": TIMEOUT, "sms_from": "+13105550111", "callback_number": "+13105550112"}


@pytest.fixture
def desk(tmp_path):
    ports = Ports.default()
    ports.senders["sms"] = RecordingSender()
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports, clock=FixedClock(T0))
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    h.clock.at = OPENED
    return h


def texts_to(h, number: str) -> list:
    return [m for m in h.ports.senders["sms"].sent if m.to == number]


def open_transfer(h, case_id: str, number: str = "+13105550160") -> dict:
    body = {"case_id": case_id, "client_id": CLIENT, "caller_id": number, "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA", "need": "booking"}
    return h.ok(h.post(f"{FD}/transfers", body, caller="voice_gateway"), 201)


def report(h, case_id: str, behaviour: dict) -> dict:
    return h.ok(h.post(f"{FD}/transfers/{case_id}/result", {"request_id": rid(), "behaviour": behaviour},
                       caller="voice_gateway"))


def tick(h) -> dict:
    return h.ok(h.post(f"{FD}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler"))


def outcome_record(h, case_id: str) -> dict:
    out = [r for r in h.svc.frontdesk.log.records() if r["kind"] == "transfer_outcome" and r["id"] == case_id]
    assert len(out) == 1, out
    return out[0]


# ---------------------------------------------------------------- race-exploited: one boundary rule, full resolution
def test_the_deadline_is_kept_at_full_clock_resolution(desk):
    out = open_transfer(desk, "x1")
    assert out["deadline_t"] == pytest.approx(LAST_IN_TIME.timestamp(), abs=1e-6)
    opened = desk.svc.calldesk._transfers["x1"]
    assert opened["deadline_us"] - opened["opened_us"] == TIMEOUT * 1_000_000 - 1


@pytest.mark.parametrize("first", ["tick", "report"])
def test_an_in_time_answer_at_the_deadline_instant_connects_whichever_path_runs_first(desk, first):
    open_transfer(desk, "x2")
    desk.clock.at = LAST_IN_TIME
    if first == "tick":
        assert tick(desk)["case_ids"] == []
    out = report(desk, "x2", {"staff-a": "answers"})
    if first == "report":
        assert tick(desk)["case_ids"] == []
    assert (out["status"], out["connect_to"], out["text_back"]) == ("connected", "staff-a", None)
    assert texts_to(desk, "+13105550160") == []


def test_the_tick_never_ends_a_transfer_before_its_full_resolution_deadline(desk):
    open_transfer(desk, "x3")
    desk.clock.at = T0 + timedelta(seconds=TIMEOUT)          # the old floored deadline: 0.75 s too early
    assert tick(desk)["case_ids"] == []
    desk.clock.at = FIRST_LATE
    t = tick(desk)
    assert t["case_ids"] == ["x3"] and t["text_backs"] == ["x3"] and t["errors"] == []
    assert len(texts_to(desk, "+13105550160")) == 1


def test_a_report_at_the_first_instant_after_the_deadline_is_the_fallback(desk):
    open_transfer(desk, "x4")
    desk.clock.at = FIRST_LATE
    out = report(desk, "x4", {"staff-a": "answers"})
    assert out["status"] == "fallback_message_and_text_back" and out["connect_to"] is None
    assert "outcome_reported_after_deadline" in out["notes"] and "answered_after_deadline:staff-a" in out["notes"]


def test_concurrent_tick_and_in_time_report_at_the_deadline_always_connect(desk):
    """Any interleaving: both paths judge by the same rule under the lock that records, so the answer stands."""
    calldesk = desk.svc.calldesk
    for n in range(20):
        case_id = f"b{n}"
        desk.clock.at = OPENED + timedelta(minutes=n)
        open_transfer(desk, case_id, number=f"+1310555{200 + n:04d}")
        desk.clock.at = LAST_IN_TIME + timedelta(minutes=n)
        barrier = threading.Barrier(2)
        errors: list = []

        def run(fn, *args):
            barrier.wait()
            try:
                fn(*args)
            except Exception as exc:    # collected and asserted below
                errors.append(repr(exc))

        ts = [threading.Thread(target=run, args=(calldesk.transfer_tick,)),
              threading.Thread(target=run, args=(calldesk.transfer_result, "voice_gateway", case_id,
                                                 {"request_id": rid(), "behaviour": {"staff-a": "answers"}}))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert errors == []
        assert outcome_record(desk, case_id)["data"]["path"] == "connected"
    assert desk.ports.senders["sms"].sent == []


# ---------------------------------------------------------------- toctou-window: one reading decides and stamps
@pytest.mark.parametrize("at, path", [(LAST_IN_TIME, "connected"), (FIRST_LATE, "fallback_message_and_text_back")])
def test_the_outcome_is_decided_and_stamped_from_one_clock_reading(desk, monkeypatch, at, path):
    """Time passes while the outcome is being worked out (the probe's widened window, made deterministic): the
    record carries the reading that decided it, so 'connected' is never stamped after the deadline."""
    open_transfer(desk, "x5")
    desk.clock.at = at
    real = tr.resolve

    def slow_resolve(case, behaviour=None, whisper=None):
        desk.clock.advance(seconds=1)
        return real(case, behaviour, whisper)

    monkeypatch.setattr(tr, "resolve", slow_resolve)
    report(desk, "x5", {"staff-a": "answers"})
    rec = outcome_record(desk, "x5")
    deadline_us = desk.svc.calldesk._transfers["x5"]["deadline_us"]
    assert rec["data"]["path"] == path
    assert rec["data"]["t_us"] == fc.instant_us(at) and rec["at"] == epoch(at)
    assert (rec["data"]["t_us"] <= deadline_us) == (path == "connected")


def test_every_recorded_connection_is_stamped_no_later_than_its_deadline(desk):
    for n, offset_us in enumerate((-2, -1, 0, 1, 2)):
        case_id = f"s{n}"
        desk.clock.at = OPENED + timedelta(minutes=n)
        open_transfer(desk, case_id, number=f"+1310555{300 + n:04d}")
        desk.clock.at = FIRST_LATE + timedelta(minutes=n, microseconds=offset_us)
        report(desk, case_id, {"staff-a": "answers"})
        d = outcome_record(desk, case_id)["data"]
        late = d["t_us"] > desk.svc.calldesk._transfers[case_id]["deadline_us"]
        assert late == (offset_us >= 0) and (d["path"] == "connected") == (not late)


# ---------------------------------------------------------------- (a) each fallback text-back on its own, retried
def test_a_failing_fallback_text_back_never_skips_the_rest_and_is_retried(desk, monkeypatch):
    open_transfer(desk, "xa", number="+13105550171")
    open_transfer(desk, "xb", number="+13105550172")
    desk.clock.at = FIRST_LATE
    fd = desk.svc.frontdesk
    real = fd.textback_request
    failures = {"xfer-xa": 1}

    def flaky(body, cfg):
        if failures.get(body["missed_call_id"], 0) > 0:
            failures[body["missed_call_id"]] -= 1
            raise FrontDeskError(503, "FD_STORE_CLOSED")
        return real(body, cfg)

    monkeypatch.setattr(fd, "textback_request", flaky)
    first = tick(desk)
    assert first["case_ids"] == ["xa", "xb"] and first["text_backs"] == ["xb"]
    assert first["errors"] == [{"case_id": "xa", "step": "text_back", "code": "FD_STORE_CLOSED"}]
    assert len(texts_to(desk, "+13105550172")) == 1 and texts_to(desk, "+13105550171") == []
    second = tick(desk)
    assert second == {"ended": 0, "case_ids": [], "text_backs": ["xa"], "errors": []}
    assert len(texts_to(desk, "+13105550171")) == 1
    assert tick(desk)["text_backs"] == []                    # nothing owed any more; no second text
    assert len(desk.ports.senders["sms"].sent) == 2


def test_an_owed_fallback_text_back_survives_a_restart(desk, monkeypatch):
    open_transfer(desk, "xr", number="+13105550173")
    desk.clock.at = FIRST_LATE
    fd = desk.svc.frontdesk

    def down(body, cfg):
        raise FrontDeskError(503, "FD_STORE_CLOSED")

    monkeypatch.setattr(fd, "textback_request", down)
    assert tick(desk)["errors"] == [{"case_id": "xr", "step": "text_back", "code": "FD_STORE_CLOSED"}]
    monkeypatch.undo()
    rebuilt = fc.CallDesk(fd)                                 # a new call desk reads the owed text-back from the log
    assert rebuilt.transfer_tick()["text_backs"] == ["xr"]
    assert len(texts_to(desk, "+13105550173")) == 1


# ---------------------------------------------------------------- (b) a true duplicate is idempotent
def consent(h, eid: str, **kw):
    body = {"event_id": eid, "client_id": CLIENT, "number": CALLER, **kw}
    return h.post(f"{FD}/consent/events", body, caller="hub" if kw.get("kind") == "opt_in" else "sms_gateway")


def test_an_opt_in_redelivered_a_second_later_is_a_duplicate(desk):
    captured = (desk.clock.now() - timedelta(seconds=5)).isoformat()
    opt_in = {"kind": "opt_in", "consent": "express_written", "source": "web_form", "occurred_at": captured}
    first = desk.ok(consent(desk, "ev-in", **opt_in), 201)
    desk.clock.advance(seconds=1)
    again = desk.ok(consent(desk, "ev-in", **opt_in), 201)
    assert again["duplicate"] is True and again["record_id"] == first["record_id"] == "ev-in"
    other = consent(desk, "ev-in", **dict(opt_in, source="paper_form"))
    assert (other.status_code, other.json()["detail"]) == (409, "FD_EVENT_ID_REUSED")


def test_a_reply_redelivered_later_is_a_duplicate_and_a_reused_id_still_keeps_an_opt_out(desk):
    desk.ok(consent(desk, "ev-1", kind="inbound_sms", text="Thanks"), 201)
    desk.clock.advance(seconds=1)
    assert desk.ok(consent(desk, "ev-1", kind="inbound_sms", text="Thanks"), 201)["duplicate"] is True
    stop = desk.ok(consent(desk, "ev-1", kind="inbound_sms", text="STOP"), 201)
    assert stop["record_id"].startswith("ev-1#conflict-") and stop["duplicate"] is False
    desk.clock.advance(seconds=1)
    again = desk.ok(consent(desk, "ev-1", kind="inbound_sms", text="STOP"), 201)
    assert (again["record_id"], again["duplicate"]) == (stop["record_id"], True)
    assert again["informational_send_now"]["decision"] == "block"
    r = consent(desk, "ev-1", kind="inbound_sms", text="ok")
    assert (r.status_code, r.json()["detail"]) == (409, "FD_EVENT_ID_REUSED")


def test_the_same_event_from_another_sender_is_not_a_duplicate(desk):
    desk.ok(consent(desk, "ev-c", kind="carrier_opt_out"), 201)
    body = {"event_id": "ev-c", "kind": "carrier_opt_out", "client_id": CLIENT, "number": CALLER}
    r = desk.ok(desk.post(f"{FD}/consent/events", body, caller="compliance_38"), 201)
    assert r["duplicate"] is False and r["record_id"].startswith("ev-c#conflict-")   # kept: it can only block more


def test_utc_reading_helper_is_exact():
    at = datetime(2026, 10, 6, 18, 0, 19, 999_999, tzinfo=timezone.utc)
    assert fc.instant_us(at) == epoch(at) * 1_000_000 + 999_999
