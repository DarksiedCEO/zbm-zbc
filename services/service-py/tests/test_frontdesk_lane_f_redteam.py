"""Lane F AEGIS red team (on a0fda92): deterministic regressions, end to end through the service's own routes where the
behaviour is reachable there. The clock is injected (FixedClock); nothing sleeps (threads meet on events). Fixture data
only (555-01xx numbers); the SMS sender is a fake.

1. rt-labyrinth (High): a gateway missed_call_id in the transfers' text-back space ("xfer-ghost") plus one provider
   failure made every transfer tick answer 500, also after a restart, and owed text-backs after it were never sent;
   "xfer-c2" took transfer c2's text-back slot. The two id spaces are now separate (the gateway may not use the
   reserved prefix; a fallback record is known by its transfer_case_id, never by its id), and one bad case cannot
   stop the rest of a tick.
2. rt-blackout: a provider answer is accepted only when it is exactly a known plain string; a STOP is acknowledged
   without waiting for a stalled provider, and nothing goes to the provider on an allow older than a STOP on file.
3. rt-siphon: the tick looks only at open transfers; per-id locks do not outlive their use.
4. rt-mutagen E3 survivors: the backoff edge (30 s, then 60 s), a plain missed-call text-back on file next to a
   transfer tick, the duplicate answer for a send decided before a restart, the deferred retry's attempt number."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

import frontdesk_calls as fc
from clock import FixedClock
from frontdesk import consent_key
from helpers import T0, Harness, rid
from ports import Ports

FD = "/svc/v1/frontdesk"
CLIENT = "client-a"
TIMEOUT = 20
ALL = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CALLER_A, CALLER_B, CALLER_C = "+13105550191", "+13105550192", "+13105550193"


class ScriptedSender:
    """Answers each send with the next scripted result (the last one repeats); records every message."""

    wired = True

    def __init__(self, results: list) -> None:
        self.results = list(results)
        self.sent: list = []

    def send(self, msg):
        self.sent.append(msg)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


def routing() -> dict:
    return {"request_id": rid(), "time_zone": "America/Los_Angeles",
            "business_hours": {d: [["00:00", "23:59"]] for d in ALL},
            "on_call": [{"staff_id": "staff-a", "days": list(ALL), "start": "00:00", "end": "23:59"}],
            "ring_timeout_seconds": TIMEOUT, "sms_from": "+13105550111", "callback_number": "+13105550112"}


def make(tmp_path, sender) -> Harness:
    ports = Ports.default()
    ports.senders["sms"] = sender
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports, clock=FixedClock(T0))
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    h.clock.at = T0 + timedelta(microseconds=500_000)
    return h


def caller(number) -> dict:
    return {"caller_id": number, "line_type": "mobile", "recipient_time_zone": "America/Los_Angeles",
            "recipient_state": "CA"}


def open_transfer(h, case_id: str, number) -> dict:
    return h.ok(h.post(f"{FD}/transfers", dict(caller(number), case_id=case_id, client_id=CLIENT),
                       caller="voice_gateway"), 201)


def missed(h, mcid: str, number, **over):
    body = dict(caller(number), missed_call_id=mcid, client_id=CLIENT, occurred_at=h.clock.now().isoformat())
    body.update(over)
    return h.post(f"{FD}/missed-calls", body, caller="voice_gateway")


def tick(h):
    return h.post(f"{FD}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler")


def stop(h, eid: str, number):
    return h.post(f"{FD}/consent/events", {"event_id": eid, "kind": "inbound_sms", "client_id": CLIENT,
                                           "number": number, "text": "STOP"}, caller="sms_gateway")


def calls_to(h, number) -> int:
    return sum(1 for m in h.ports.senders["sms"].sent if m.to == number)


def textbacks(h, mcid: str) -> list[dict]:
    return [r["data"] for r in h.svc.frontdesk.log.records()
            if r["kind"] == "textback" and r["data"]["missed_call_id"] == mcid]


def at_epoch(h, seconds: float) -> None:
    h.clock.at = datetime.fromtimestamp(seconds, timezone.utc)


def legacy_gateway_record(h, mcid: str, number, action: str = "send_failed") -> None:
    """A gateway text-back record in the transfers' id space, as a log written before the reservation could hold it
    (the route now refuses such an id, so it is planted in the log the way the old code wrote it)."""
    fd = h.svc.frontdesk
    data = {"missed_call_id": mcid, "client_id": CLIENT, "number": number, "attempt": 1,
            "t": int(h.clock.now().timestamp()), "call": dict(caller(number), spanish=False),
            "action": action, "reason": "failed", "send": None}
    fd._append("textback", f"{mcid}#1", data)


# ---------------------------------------------------------------- 1. rt-labyrinth: two id spaces, one bad case
@pytest.mark.parametrize("mcid", ["xfer-ghost", "xfer-c2", "xfer-x"])
def test_the_gateway_cannot_use_the_transfers_text_back_ids(tmp_path, mcid):
    h = make(tmp_path, ScriptedSender(["sent"]))
    r = missed(h, mcid, CALLER_A)
    assert (r.status_code, r.json()["detail"]) == (422, "FD_ID_RESERVED")
    assert textbacks(h, mcid) == [] and h.ports.senders["sms"].sent == []
    # ids that only look alike are the gateway's own and work as before
    for own in ("XFER-ghost", "xfer_ghost", "x-xfer-ghost", "xfer"):
        assert h.ok(missed(h, own, CALLER_A), 201)["missed_call_id"] == own
        h.clock.advance(minutes=6)


def test_repro_a_a_ghost_id_and_a_provider_failure_never_poison_the_tick(tmp_path):
    h = make(tmp_path, ScriptedSender(["failed"]))
    open_transfer(h, "zz1", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    assert h.ok(tick(h))["case_ids"] == ["zz1"]                  # falls back; attempt 1 fails
    assert calls_to(h, CALLER_A) == 1
    assert missed(h, "xfer-ghost", CALLER_B).status_code == 422  # refused at the gateway's entry
    h.clock.advance(seconds=40)
    t2 = h.ok(tick(h))
    assert t2["errors"] == [] and t2["text_backs"] == ["zz1"] and calls_to(h, CALLER_A) == 2
    h2 = h.restart()
    h2.clock.advance(seconds=200)
    t3 = h2.ok(tick(h2))
    assert t3["errors"] == [] and t3["text_backs"] == ["zz1"] and calls_to(h2, CALLER_A) == 3
    assert calls_to(h2, CALLER_B) == 0
    h2.svc.close()


def test_a_legacy_gateway_record_in_the_transfer_space_is_never_read_as_a_transfer(tmp_path):
    """The storage side of repro A: the poison record is already in the log (written before the reservation)."""
    h = make(tmp_path, ScriptedSender(["failed"]))
    open_transfer(h, "zz1", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    h.ok(tick(h))
    legacy_gateway_record(h, "xfer-ghost", CALLER_B)
    h.clock.advance(seconds=40)
    t2 = h.ok(tick(h))
    assert t2["errors"] == [] and t2["text_backs"] == ["zz1"]
    h2 = h.restart()                                             # rebuilt from the log: still not a transfer's
    h2.clock.advance(seconds=200)
    t3 = h2.ok(tick(h2))
    assert t3["errors"] == [] and t3["text_backs"] == ["zz1"]
    assert calls_to(h2, CALLER_A) == 3 and calls_to(h2, CALLER_B) == 0
    assert "ghost" not in h2.svc.calldesk._fallback_due
    h2.svc.close()


def test_repro_b_a_gateway_call_cannot_take_a_transfers_text_back_slot(tmp_path):
    h = make(tmp_path, ScriptedSender(["sent"]))
    assert missed(h, "xfer-c2", CALLER_B).status_code == 422
    open_transfer(h, "c2", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    t = h.ok(tick(h))
    assert t == {"ended": 1, "case_ids": ["c2"], "text_backs": ["c2"], "errors": []}
    assert calls_to(h, CALLER_A) == 1 and calls_to(h, CALLER_B) == 0
    [rec] = textbacks(h, "xfer-c2")
    assert rec["transfer_case_id"] == "c2" and rec["number"] == CALLER_A and rec["action"] == "sent"


def test_a_legacy_record_in_a_transfers_slot_is_reported_never_passed_off_as_its_text_back(tmp_path):
    """Fail closed on a log written before the reservation: the transfer's caller is not texted under another
    caller's record, the tick says so, and the other caller is not texted again."""
    h = make(tmp_path, ScriptedSender(["sent"]))
    legacy_gateway_record(h, "xfer-c3", CALLER_B, action="sent")
    open_transfer(h, "c3", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    t = h.ok(tick(h))
    assert t["case_ids"] == ["c3"] and t["text_backs"] == []
    assert t["errors"] == [{"case_id": "c3", "step": "text_back", "code": "FD_TEXTBACK_ID_TAKEN"}]
    view = h.ok(h.post(f"{FD}/transfers/c3/result", {"request_id": rid(), "behaviour": {}}, caller="voice_gateway"))
    assert view["text_back"] is None                             # the other caller's record is never shown as c3's
    assert h.ports.senders["sms"].sent == []


def test_one_case_that_fails_unexpectedly_never_stops_the_rest_of_the_tick(tmp_path, monkeypatch):
    h = make(tmp_path, ScriptedSender(["sent"]))
    open_transfer(h, "ka", CALLER_A)
    open_transfer(h, "kb", CALLER_B)
    h.clock.advance(seconds=TIMEOUT + 1)
    fd = h.svc.frontdesk
    real = fd.textback_request

    def broken(body, cfg):
        if body["missed_call_id"] == "xfer-ka":
            raise KeyError("ka")                                 # not a FrontDeskError
        return real(body, cfg)

    monkeypatch.setattr(fd, "textback_request", broken)
    first = h.ok(tick(h))
    assert first["case_ids"] == ["ka", "kb"] and first["text_backs"] == ["kb"]
    assert first["errors"] == [{"case_id": "ka", "step": "text_back", "code": "FD_INTERNAL_ERROR"}]
    assert calls_to(h, CALLER_A) == 0 and calls_to(h, CALLER_B) == 1
    monkeypatch.undo()
    second = h.ok(tick(h))                                       # still owed: the next tick sends it
    assert second == {"ended": 0, "case_ids": [], "text_backs": ["ka"], "errors": []}
    assert calls_to(h, CALLER_A) == 1 and calls_to(h, CALLER_B) == 1


def test_a_transfer_result_whose_text_back_fails_unexpectedly_still_answers_the_outcome(tmp_path, monkeypatch):
    h = make(tmp_path, ScriptedSender(["sent"]))
    open_transfer(h, "kr", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 5)
    monkeypatch.setattr(h.svc.frontdesk, "textback_request", lambda body, cfg: {}["boom"])
    r = h.post(f"{FD}/transfers/kr/result", {"request_id": rid(), "behaviour": {}}, caller="voice_gateway")
    assert r.status_code == 200 and r.json()["text_back_error"] == "FD_INTERNAL_ERROR"
    monkeypatch.undo()
    assert h.ok(tick(h))["text_backs"] == ["kr"] and calls_to(h, CALLER_A) == 1


def test_an_owed_case_with_no_transfer_on_file_is_reported_once_and_dropped(tmp_path):
    h = make(tmp_path, ScriptedSender(["sent"]))
    h.svc.calldesk._fallback_due.add("nobody")
    t = h.ok(tick(h))
    assert t["errors"] == [{"case_id": "nobody", "step": "text_back", "code": "FD_TRANSFER_NOT_FOUND"}]
    assert h.ok(tick(h))["errors"] == []


def test_a_deferred_text_back_that_fails_unexpectedly_never_stops_the_other_deferred_ones(tmp_path, monkeypatch):
    h = make(tmp_path, ScriptedSender(["sent"]))
    h.clock.at = datetime(2026, 10, 7, 5, 0, tzinfo=timezone.utc)          # 22:00 in Los Angeles
    assert h.ok(missed(h, "mc-d1", CALLER_A), 201)["action"] == "defer_until"
    assert h.ok(missed(h, "mc-d2", CALLER_B), 201)["action"] == "defer_until"
    h.clock.at = datetime(2026, 10, 7, 17, 1, tzinfo=timezone.utc)         # 10:01 in Los Angeles
    fd = h.svc.frontdesk
    real = fd._textback_attempt

    def broken(client, mcid, *a, **kw):
        if mcid == "mc-d1":
            raise RuntimeError("boom")
        return real(client, mcid, *a, **kw)

    monkeypatch.setattr(fd, "_textback_attempt", broken)
    out = h.ok(h.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert out["retried"] == 1 and out["results"][0]["missed_call_id"] == "mc-d2"
    assert out["errors"] == [{"missed_call_id": "mc-d1", "code": "FD_INTERNAL_ERROR"}]
    # the failed one is still deferred and still blocks a second text to its number
    assert h.ok(missed(h, "mc-d3", CALLER_A), 201)["reason"] == "text_already_pending"
    monkeypatch.undo()
    again = h.ok(h.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert [r["missed_call_id"] for r in again["results"]] == ["mc-d1"] and again["errors"] == []
    assert calls_to(h, CALLER_A) == 1 and calls_to(h, CALLER_B) == 1


# ---------------------------------------------------------------- 2. rt-blackout: exact answers, STOP never waits
class AnyStatus:
    def __eq__(self, other):
        return True

    __hash__ = object.__hash__


class SentStr(str):
    pass


@pytest.mark.parametrize("answer", [AnyStatus(), SentStr("sent"), "SENT", "ok", None, b"sent", 1])
def test_only_an_exact_plain_answer_counts_and_the_tick_runs_every_case(tmp_path, answer):
    h = make(tmp_path, ScriptedSender([answer]))
    open_transfer(h, "pa", CALLER_A)
    open_transfer(h, "pb", CALLER_B)
    h.clock.advance(seconds=TIMEOUT + 1)
    t = h.ok(tick(h))
    assert t["case_ids"] == ["pa", "pb"] and t["errors"] == [] and t["text_backs"] == ["pa", "pb"]
    assert calls_to(h, CALLER_A) == 1 and calls_to(h, CALLER_B) == 1
    for case in ("pa", "pb"):
        [rec] = textbacks(h, f"xfer-{case}")
        assert type(rec["send"]["result"]) is str and rec["send"]["result"] == "failed"
        assert rec["action"] == "send_failed"
    results = [r["data"]["result"] for r in h.svc.frontdesk.log.records() if r["kind"] == "send_result"]
    assert results == ["failed", "failed"] and all(type(x) is str for x in results)


class StallingSender:
    """The first send blocks until released (a stalled provider); records every message."""

    wired = True

    def __init__(self) -> None:
        self.entered, self.release = threading.Event(), threading.Event()
        self.sent: list = []

    def send(self, msg):
        self.sent.append(msg)
        if len(self.sent) == 1:
            self.entered.set()
            assert self.release.wait(10), "never released"
        return "sent"


def test_a_stop_is_acknowledged_while_the_provider_is_stalled_and_nothing_is_sent_after_it(tmp_path):
    sender = StallingSender()
    h = make(tmp_path, sender)
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("r", missed(h, "mc-stall", CALLER_A)))
    t.start()
    assert sender.entered.wait(10), "the provider was never called"
    r = stop(h, "ev-stall", CALLER_A)                            # the provider is still stalled
    assert r.status_code == 201 and r.json()["reading"] == "opted_out"
    assert not sender.release.is_set() and len(sender.sent) == 1
    sender.release.set()
    t.join(10)
    assert got["r"].status_code == 201 and got["r"].json()["action"] == "sent"   # handed over before the STOP
    h.clock.advance(minutes=10)
    out = h.ok(missed(h, "mc-after", CALLER_A), 201)
    assert (out["action"], out["reason"]) == ("do_not_send", "opted_out")
    assert len(sender.sent) == 1


def test_a_stalled_send_to_one_number_never_holds_up_another_numbers_consent(tmp_path):
    sender = StallingSender()
    h = make(tmp_path, sender)
    t = threading.Thread(target=lambda: missed(h, "mc-s1", CALLER_A))
    t.start()
    assert sender.entered.wait(10)
    assert stop(h, "ev-other", CALLER_B).status_code == 201
    sender.release.set()
    t.join(10)


def test_a_stop_that_lands_between_the_decision_and_the_provider_withdraws_the_send(tmp_path, monkeypatch):
    sender = ScriptedSender(["sent"])
    h = make(tmp_path, sender)
    fd = h.svc.frontdesk
    real = fd._send_deliver

    def stop_first(handoff):
        assert stop(h, "ev-mid", CALLER_A).status_code == 201   # the decision is on file; the call not yet made
        return real(handoff)

    monkeypatch.setattr(fd, "_send_deliver", stop_first)
    out = h.ok(missed(h, "mc-mid", CALLER_A), 201)
    assert out["send"]["decision"] == "allow" and out["send"]["result"] == "withdrawn"
    assert sender.sent == []
    [res] = [r["data"] for r in fd.log.records() if r["kind"] == "send_result"]
    assert res["result"] == "withdrawn"


def test_an_unrelated_consent_event_after_the_decision_still_lets_the_send_go(tmp_path, monkeypatch):
    sender = ScriptedSender(["sent"])
    h = make(tmp_path, sender)
    fd = h.svc.frontdesk
    real = fd._send_deliver

    def reply_first(handoff):
        h.ok(h.post(f"{FD}/consent/events", {"event_id": "ev-hi", "kind": "inbound_sms", "client_id": CLIENT,
                                             "number": CALLER_A, "text": "thanks"}, caller="sms_gateway"), 201)
        return real(handoff)

    monkeypatch.setattr(fd, "_send_deliver", reply_first)
    out = h.ok(missed(h, "mc-hi", CALLER_A), 201)
    assert out["action"] == "sent" and len(sender.sent) == 1


# ---------------------------------------------------------------- 3. rt-siphon: bounded tick, no lock left behind
def test_the_tick_looks_only_at_open_transfers(tmp_path, monkeypatch):
    h = make(tmp_path, ScriptedSender(["sent"]))
    for n in range(40):
        open_transfer(h, f"s{n:02d}", CALLER_A)
        h.ok(h.post(f"{FD}/transfers/s{n:02d}/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                    caller="voice_gateway"))
    open_transfer(h, "live", CALLER_B)
    seen = []
    real = fc.past_deadline
    monkeypatch.setattr(fc, "past_deadline", lambda now_us, opened: seen.append(opened["case_id"]) or real(now_us,
                                                                                                         opened))
    h.ok(tick(h))
    assert seen == ["live"]
    h.clock.advance(seconds=TIMEOUT + 1)
    assert h.ok(tick(h))["case_ids"] == ["live"]
    seen.clear()
    h.ok(tick(h))
    assert seen == [] and h.svc.calldesk._open == set()
    # rebuilt from the log the same way
    assert fc.CallDesk(h.svc.frontdesk)._open == set()


def test_per_id_locks_do_not_outlive_their_use(tmp_path):
    h = make(tmp_path, ScriptedSender(["sent"]))
    fd = h.svc.frontdesk
    for n in range(30):
        h.ok(missed(h, f"mc-l{n}", f"+1310555{100 + n:04d}"), 201)
    open_transfer(h, "lk", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    h.ok(tick(h))
    h.ok(stop(h, "ev-l", CALLER_B), 201)
    assert len(fd._textback_locks) == 0 and len(fd._key_locks) == 0


def test_two_holders_of_one_key_still_exclude_each_other_and_share_one_lock(tmp_path):
    h = make(tmp_path, ScriptedSender(["sent"]))
    fd = h.svc.frontdesk
    inside, go, order = threading.Event(), threading.Event(), []

    def first():
        with fd.key_lock(consent_key(CLIENT, CALLER_A)):
            inside.set()
            assert go.wait(10)
            order.append("first-out")

    def second():
        with fd.key_lock(consent_key(CLIENT, CALLER_A)):
            order.append("second-in")

    a = threading.Thread(target=first)
    a.start()
    assert inside.wait(10)
    b = threading.Thread(target=second)
    b.start()
    for _ in range(1000):                                        # the second has registered and is waiting
        if fd._key_locks._held[consent_key(CLIENT, CALLER_A)][1] == 2:
            break
        threading.Event().wait(0.001)
    assert len(fd._key_locks) == 1 and order == []
    go.set()
    a.join(10)
    b.join(10)
    assert order == ["first-out", "second-in"] and len(fd._key_locks) == 0
    with fd.key_lock(consent_key(CLIENT, CALLER_A)):                          # re-entrant
        with fd.key_lock(consent_key(CLIENT, CALLER_A)):
            assert len(fd._key_locks) == 1


# ---------------------------------------------------------------- 4. rt-mutagen survivors
def test_the_fallback_retry_waits_exactly_30_then_60_seconds(tmp_path):
    h = make(tmp_path, ScriptedSender(["failed"]))
    open_transfer(h, "bk", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    h.ok(tick(h))
    [first] = textbacks(h, "xfer-bk")
    assert first["action"] == "send_failed"
    at_epoch(h, first["t"] + fc.FALLBACK_RETRY_BASE_SECONDS - 1 + 0.999)
    assert h.ok(tick(h))["text_backs"] == [] and calls_to(h, CALLER_A) == 1           # one second early: no
    at_epoch(h, first["t"] + 30)
    assert h.ok(tick(h))["text_backs"] == ["bk"] and calls_to(h, CALLER_A) == 2       # exactly 30 s: yes
    second = textbacks(h, "xfer-bk")[-1]
    assert second["attempt"] == 2 and second["t"] == first["t"] + 30
    at_epoch(h, second["t"] + 59.999)
    assert h.ok(tick(h))["text_backs"] == [] and calls_to(h, CALLER_A) == 2
    at_epoch(h, second["t"] + 60)
    assert h.ok(tick(h))["text_backs"] == ["bk"] and calls_to(h, CALLER_A) == 3
    h.clock.advance(hours=2)
    assert h.ok(tick(h))["text_backs"] == [] and calls_to(h, CALLER_A) == 3           # budget of 3 spent
    assert fc.FALLBACK_RETRY_BASE_SECONDS == 30 and fc.FALLBACK_MAX_SENDS == 3


def test_a_plain_missed_call_text_back_on_file_is_never_taken_for_a_transfers(tmp_path):
    h = make(tmp_path, ScriptedSender(["failed"]))
    assert h.ok(missed(h, "mc-plain", CALLER_B), 201)["action"] == "send_failed"
    assert h.ok(missed(h, "c-p", CALLER_C), 201)["action"] == "send_failed"   # its tail looks like a case id
    open_transfer(h, "p", CALLER_A)
    h.clock.advance(seconds=TIMEOUT + 1)
    t = h.ok(tick(h))
    assert t == {"ended": 1, "case_ids": ["p"], "text_backs": ["p"], "errors": []}
    for _ in range(6):
        h.clock.advance(minutes=5)
        assert h.ok(tick(h))["errors"] == []
    assert calls_to(h, CALLER_B) == 1 and calls_to(h, CALLER_C) == 1           # never retried by the transfer tick
    assert calls_to(h, CALLER_A) == fc.FALLBACK_MAX_SENDS
    assert h.svc.calldesk._fallback_failures == {"p": fc.FALLBACK_MAX_SENDS}
    assert fc.CallDesk(h.svc.frontdesk)._fallback_failures == {"p": fc.FALLBACK_MAX_SENDS}


class ClosingSender:
    """Delivers, then the front-desk log becomes unwritable before the result is recorded (a crash mid-send: the
    decision is on file, the result is not)."""

    wired = True

    def __init__(self) -> None:
        self.sent: list = []
        self.h = None

    def send(self, msg):
        self.sent.append(msg)
        if len(self.sent) == 1:
            self.h.svc.frontdesk.log.close("test: the disk went away mid-send")
        return "sent"


def test_a_send_decided_before_a_restart_is_answered_as_a_duplicate_and_never_resent(tmp_path):
    sender = ClosingSender()
    h = make(tmp_path, sender)
    sender.h = h
    r = missed(h, "mc-crash", CALLER_A)
    assert r.status_code == 503 and r.json()["detail"] == "FD_STORE_CLOSED"
    assert len(sender.sent) == 1
    h2 = h.restart()
    sender.h = h2
    decisions = [x["data"] for x in h2.svc.frontdesk.log.records() if x["kind"] == "send_decision"]
    assert [d["send_id"] for d in decisions] == ["tb-mc-crash-1"]
    assert [x for x in h2.svc.frontdesk.log.records() if x["kind"] == "send_result"] == []
    h2.clock.advance(minutes=6)                         # past the repeat window: only the send id stops it
    out = h2.ok(missed(h2, "mc-crash", CALLER_A), 201)                # the gateway delivers the missed call again
    assert out["send"] == {"send_id": "tb-mc-crash-1", "decision": "allow", "reason": None,
                           "result": "duplicate:unknown"}
    assert len(sender.sent) == 1                                      # never sent twice
    assert h2.ok(missed(h2, "mc-crash", CALLER_A), 201)["duplicate"] is True
    h2.svc.close()


def test_a_deferred_text_back_is_retried_as_attempt_two(tmp_path):
    sender = ScriptedSender(["sent"])
    h = make(tmp_path, sender)
    h.clock.at = datetime(2026, 10, 7, 5, 0, tzinfo=timezone.utc)          # 22:00 in Los Angeles
    first = h.ok(missed(h, "mc-q", CALLER_A), 201)
    assert (first["action"], first["attempt"]) == ("defer_until", 1)
    at_epoch(h, first["not_before"])
    out = h.ok(h.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert out["retried"] == 1 and out["errors"] == []
    res = out["results"][0]
    assert (res["action"], res["attempt"], res["send"]["send_id"]) == ("sent", 2, "tb-mc-q-2")
    assert [m.message_id for m in sender.sent] == ["tb-mc-q-2"]
    assert [d["attempt"] for d in textbacks(h, "mc-q")] == [1, 2]



class _NoScan(dict):
    """A transfer map the tick may look up by case id but never walk (rt-siphon: the tick reads the open index)."""

    def _walked(self, *a, **kw):
        raise AssertionError("the tick walked every transfer ever opened")

    __iter__ = keys = items = values = _walked


def test_the_tick_never_walks_the_settled_history(tmp_path):
    h = make(tmp_path, ScriptedSender(["sent"]))
    for n in range(5):
        open_transfer(h, f"h{n}", CALLER_A)
        h.ok(h.post(f"{FD}/transfers/h{n}/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                    caller="voice_gateway"))
    open_transfer(h, "live2", CALLER_B)
    desk = h.svc.calldesk
    desk._transfers = _NoScan(desk._transfers)
    h.clock.advance(seconds=TIMEOUT + 1)
    t = h.ok(tick(h))
    assert t == {"ended": 1, "case_ids": ["live2"], "text_backs": ["live2"], "errors": []}
    assert h.ok(tick(h)) == {"ended": 0, "case_ids": [], "text_backs": [], "errors": []}
