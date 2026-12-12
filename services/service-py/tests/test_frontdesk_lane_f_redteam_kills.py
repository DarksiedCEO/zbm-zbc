"""Lane F red team (on a0fda92), mutation round: tests that pin behaviour the lane harness's surviving mutants changed
(remote mutation run 48843921263, seed 1, cap 80). Through the routes where the behaviour is reachable there; the
pure helpers and the defence-in-depth checks the routes cannot reach are called directly. Fixture data only (555-01xx
numbers); the SMS sender is a fake; the clock is injected."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

import frontdesk_calls as fc
import textback
import transfer_router as tr
from clock import FixedClock
from frontdesk import FrontDeskError, consent_key
from helpers import T0, Harness, rid
from ports import Ports

FD = "/svc/v1/frontdesk"
CLIENT = "client-a"
TIMEOUT = 20
ALL = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CALLER_A, CALLER_B = "+13105550161", "+13105550162"
CALLBACK = "+13105550112"


class ScriptedSender:
    wired = True

    def __init__(self, results: list) -> None:
        self.results = list(results)
        self.sent: list = []

    def send(self, msg):
        self.sent.append(msg)
        out = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(out, Exception):
            raise out
        return out


def routing(**over) -> dict:
    cfg = {"request_id": rid(), "time_zone": "America/Los_Angeles",
           "business_hours": {d: [["00:00", "23:59"]] for d in ALL},
           "on_call": [{"staff_id": "staff-a", "days": list(ALL), "start": "00:00", "end": "23:59"}],
           "ring_timeout_seconds": TIMEOUT, "sms_from": "+13105550111", "callback_number": CALLBACK}
    cfg.update(over)
    return cfg


def make(tmp_path, results=("sent",)) -> Harness:
    ports = Ports.default()
    ports.senders["sms"] = ScriptedSender(list(results))
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports, clock=FixedClock(T0))
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    h.clock.at = T0 + timedelta(microseconds=500_000)
    return h


def caller(number) -> dict:
    return {"caller_id": number, "line_type": "mobile", "recipient_time_zone": "America/Los_Angeles",
            "recipient_state": "CA"}


def open_body(case_id: str, number, client=CLIENT, **over) -> dict:
    return dict(caller(number), case_id=case_id, client_id=client, **over)


def missed(h, mcid: str, number, **over):
    body = dict(caller(number), missed_call_id=mcid, client_id=CLIENT, occurred_at=h.clock.now().isoformat())
    body.update(over)
    return h.post(f"{FD}/missed-calls", body, caller="voice_gateway")


def tick(h):
    return h.post(f"{FD}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler")


def records(h, kind: str) -> list[dict]:
    return [r["data"] for r in h.svc.frontdesk.log.records() if r["kind"] == kind]


def event(h, eid: str, kind: str, number=CALLER_A, who="sms_gateway", **kw):
    return h.post(f"{FD}/consent/events", {"event_id": eid, "kind": kind, "client_id": CLIENT, "number": number,
                                           **kw}, caller=who)


# ---------------------------------------------------------------- the one send path and the text-back record
def test_a_provider_that_raises_is_recorded_as_failed(tmp_path):
    h = make(tmp_path, [ConnectionError("provider down")])
    out = h.ok(missed(h, "mc-raise", CALLER_A), 201)
    assert out["action"] == "send_failed" and out["send"]["result"] == "failed" and out["reason"] == "failed"
    assert [r["result"] for r in records(h, "send_result")] == ["failed"]


def test_a_sent_text_back_records_the_providers_answer_as_its_reason(tmp_path):
    h = make(tmp_path)
    out = h.ok(missed(h, "mc-ok", CALLER_A), 201)
    assert (out["action"], out["reason"], out["send"]["reason"]) == ("sent", "sent", None)


def test_a_spanish_caller_gets_the_spanish_text_and_others_the_english(tmp_path):
    h = make(tmp_path)
    h.ok(missed(h, "mc-es", CALLER_A, spanish=True), 201)
    h.ok(missed(h, "mc-en", CALLER_B), 201)
    texts = {m.to: m.text for m in h.ports.senders["sms"].sent}
    assert texts[CALLER_A] == textback.message(None, CALLBACK, True)
    assert texts[CALLER_B] == textback.message(None, CALLBACK, False)


# ---------------------------------------------------------------- textback_retry (the transfer tick's entry)
def retry_body(mcid: str, number=CALLER_A, case=None) -> dict:
    body = dict(caller(number), client_id=CLIENT, missed_call_id=mcid, spanish=False)
    if case is not None:
        body["transfer_case_id"] = case
    return body


def test_a_retry_with_nothing_on_file_is_the_first_attempt(tmp_path):
    h = make(tmp_path)
    fd, cfg = h.svc.frontdesk, h.svc.calldesk.config(CLIENT)
    out = fd.textback_retry(retry_body("mc-r0"), cfg, 2)
    assert (out["action"], out["attempt"], out["send"]["send_id"]) == ("sent", 1, "tb-mc-r0-1")


def test_a_retry_is_answered_from_the_record_unless_it_is_the_next_attempt_after_a_failure(tmp_path):
    h = make(tmp_path, ["sent", "failed", "sent"])
    fd, cfg = h.svc.frontdesk, h.svc.calldesk.config(CLIENT)
    h.ok(missed(h, "mc-r1", CALLER_A), 201)                       # sent
    dup = fd.textback_retry(retry_body("mc-r1"), cfg, 2)
    assert dup["duplicate"] is True and dup["attempt"] == 1 and len(h.ports.senders["sms"].sent) == 1
    h.clock.advance(minutes=10)
    assert h.ok(missed(h, "mc-r2", CALLER_B), 201)["action"] == "send_failed"
    skip = fd.textback_retry(retry_body("mc-r2", CALLER_B), cfg, 3)  # not the next attempt
    assert skip["duplicate"] is True and skip["attempt"] == 1 and len(h.ports.senders["sms"].sent) == 2
    nxt = fd.textback_retry(retry_body("mc-r2", CALLER_B), cfg, 2)
    assert (nxt["action"], nxt["attempt"], nxt["send"]["send_id"]) == ("sent", 2, "tb-mc-r2-2")


def test_a_retry_refuses_a_record_that_is_not_its_owners(tmp_path):
    h = make(tmp_path)
    fd, cfg = h.svc.frontdesk, h.svc.calldesk.config(CLIENT)
    fd._append("textback", "xfer-q#1", {"missed_call_id": "xfer-q", "client_id": CLIENT, "number": CALLER_B,
                                        "attempt": 1, "t": 0, "call": caller(CALLER_B), "action": "send_failed",
                                        "reason": "failed"})
    with pytest.raises(FrontDeskError) as err:
        fd.textback_retry(retry_body("xfer-q", case="q"), cfg, 2)
    assert (err.value.status, err.value.code) == (409, "FD_TEXTBACK_ID_TAKEN")
    for body in (retry_body("xfer-q"), retry_body("xfer-q2", case="q")):           # no owner / not the owner's id
        with pytest.raises(FrontDeskError) as err:
            fd.textback_retry(body, cfg, 2)
        assert (err.value.status, err.value.code) == (422, "FD_ID_RESERVED")
    assert h.ports.senders["sms"].sent == []


# ---------------------------------------------------------------- the deferred tick: each case on its own
@pytest.mark.parametrize("boom, code", [(FrontDeskError(503, "FD_STORE_CLOSED"), "FD_STORE_CLOSED"),
                                        (RuntimeError("boom"), "FD_INTERNAL_ERROR")])
def test_a_deferred_retry_that_fails_stays_deferred_and_pending(tmp_path, monkeypatch, boom, code):
    h = make(tmp_path)
    h.clock.at = datetime(2026, 10, 7, 5, 0, tzinfo=timezone.utc)          # 22:00 in Los Angeles
    assert h.ok(missed(h, "mc-p1", CALLER_A), 201)["action"] == "defer_until"
    assert h.ok(missed(h, "mc-p2", CALLER_B), 201)["action"] == "defer_until"
    h.clock.at = datetime(2026, 10, 7, 17, 1, tzinfo=timezone.utc)
    fd = h.svc.frontdesk
    real = fd._textback_attempt

    def broken(client, mcid, *a, **kw):
        if mcid == "mc-p1":
            raise boom
        return real(client, mcid, *a, **kw)

    monkeypatch.setattr(fd, "_textback_attempt", broken)
    out = h.ok(h.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert out["errors"] == [{"missed_call_id": "mc-p1", "code": code}]
    assert [r["missed_call_id"] for r in out["results"]] == ["mc-p2"]
    assert fd._pending == {consent_key(CLIENT, CALLER_A): "mc-p1"}
    assert h.ok(missed(h, "mc-p3", CALLER_A), 201)["reason"] == "text_already_pending"
    assert h.ok(h.get(f"{FD}/status"))["deferred_textbacks"] == 1


# ---------------------------------------------------------------- the transfer tick and the call desk
def test_one_outcome_that_fails_unexpectedly_never_stops_the_other_late_transfers(tmp_path, monkeypatch):
    h = make(tmp_path)
    for case, n in (("o1", CALLER_A), ("o2", CALLER_B)):
        h.ok(h.post(f"{FD}/transfers", open_body(case, n), caller="voice_gateway"), 201)
    h.clock.advance(seconds=TIMEOUT + 1)
    desk = h.svc.calldesk
    real = desk._record_outcome

    def broken(case_id, *a, **kw):
        if case_id == "o1":
            raise RuntimeError("boom")
        return real(case_id, *a, **kw)

    monkeypatch.setattr(desk, "_record_outcome", broken)
    out = h.ok(tick(h))
    assert out["case_ids"] == ["o2"] and out["text_backs"] == ["o2"]
    assert out["errors"] == [{"case_id": "o1", "step": "outcome", "code": "FD_INTERNAL_ERROR"}]
    monkeypatch.undo()
    assert h.ok(tick(h))["case_ids"] == ["o1"]


def test_a_spent_fallback_budget_leaves_nothing_owed(tmp_path):
    h = make(tmp_path, ["failed"])
    h.ok(h.post(f"{FD}/transfers", open_body("bud", CALLER_A), caller="voice_gateway"), 201)
    h.clock.advance(seconds=TIMEOUT + 1)
    for _ in range(fc.FALLBACK_MAX_SENDS + 2):
        h.ok(tick(h))
        h.clock.advance(minutes=5)
    desk = h.svc.calldesk
    assert len(h.ports.senders["sms"].sent) == fc.FALLBACK_MAX_SENDS
    assert "bud" not in desk._fallback_due and "bud" not in desk._fallback_retry_at
    rebuilt = fc.CallDesk(h.svc.frontdesk)
    assert "bud" not in rebuilt._fallback_due and "bud" not in rebuilt._fallback_retry_at


def test_an_open_transfer_is_answered_once_and_a_repeat_is_a_duplicate(tmp_path):
    h = make(tmp_path)
    first = h.ok(h.post(f"{FD}/transfers", open_body("dup", CALLER_A), caller="voice_gateway"), 201)
    assert first["duplicate"] is False and first["status"] == "ringing" and first["ring"] == ["staff-a"]
    assert records(h, "textback") == [] and h.ports.senders["sms"].sent == []     # nobody texted while ringing
    h.clock.advance(seconds=3)
    again = h.ok(h.post(f"{FD}/transfers", open_body("dup", CALLER_A), caller="voice_gateway"), 201)
    assert again["duplicate"] is True and again["deadline_t"] == first["deadline_t"]
    res = h.ok(h.post(f"{FD}/transfers/dup/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                      caller="voice_gateway"))
    assert res["duplicate"] is False and res["status"] != "ringing"
    res2 = h.ok(h.post(f"{FD}/transfers/dup/result", {"request_id": rid(), "behaviour": {}}, caller="voice_gateway"))
    assert res2["duplicate"] is True and res2["status"] == res["status"]


def test_urgency_is_kept_only_when_it_is_exactly_true(tmp_path):
    h = make(tmp_path)
    u = h.ok(h.post(f"{FD}/transfers", open_body("u1", CALLER_A, urgent=True), caller="voice_gateway"), 201)
    n = h.ok(h.post(f"{FD}/transfers", open_body("u2", CALLER_B), caller="voice_gateway"), 201)
    assert u["whisper"] == tr.whisper_line(None, None, urgent=True) and u["whisper"].startswith("Urgent: ")
    assert n["whisper"] == tr.whisper_line(None, None, urgent=False)
    opened = {d["case_id"]: d["case"] for d in records(h, "transfer_open")}
    assert opened["u1"]["urgent"] is True and opened["u2"]["urgent"] is False


def test_a_client_with_no_routing_is_never_read_as_inside_business_hours(tmp_path):
    h = make(tmp_path)
    out = h.ok(h.post(f"{FD}/transfers", open_body("nr", CALLER_A, client="client-b"), caller="voice_gateway"), 201)
    assert out["plan_reason"] == "no_routing_config" and out["ring"] == []
    [opened] = records(h, "transfer_open")
    assert opened["case"]["in_business_hours"] is False and opened["case"]["on_call_order"] == []


def test_a_closed_store_refuses_a_transfer_with_503(tmp_path):
    h = make(tmp_path)
    h.svc.frontdesk.log.close("test: the disk went away")
    r = h.post(f"{FD}/transfers", open_body("sc", CALLER_A), caller="voice_gateway")
    assert (r.status_code, r.json()["detail"]) == (503, "FD_STORE_CLOSED")


def test_a_routing_zone_that_cannot_be_read_is_refused(tmp_path):
    h = make(tmp_path)
    r = h.put(f"{FD}/clients/{CLIENT}/routing", routing(time_zone="Mars/Olympus_Mons"), andre=True)
    assert (r.status_code, r.json()["detail"]) == (422, "FD_ZONE_UNREADABLE")


def test_only_the_voice_gateway_may_open_or_report_a_transfer_even_off_the_routes(tmp_path):
    h = make(tmp_path)
    desk = h.svc.calldesk
    for call in (lambda: desk.transfer_start("scheduler", open_body("g1", CALLER_A)),
                 lambda: desk.transfer_result("dashboard", "g1", {"behaviour": {}}),
                 lambda: desk.recording_disclosure("dashboard", "call-1", {}),
                 lambda: desk.recording_start("dashboard", "call-1", {})):
        with pytest.raises(FrontDeskError) as err:
            call()
        assert (err.value.status, err.value.code) == (403, "FD_CALLER_NOT_ALLOWED")
    assert records(h, "transfer_open") == []


def test_transfers_recorded_before_microsecond_deadlines_are_read_the_earlier_way():
    assert fc._opened_us({"opened_t": 5, "opened_us": 7}) == 7
    assert fc._opened_us({"opened_t": 5}) == 5 * fc.US
    assert fc.deadline_us({"deadline_t": 100, "deadline_us": 123}) == 123
    assert fc.deadline_us({"deadline_t": 100}) == 100 * fc.US
    assert fc.past_deadline(100 * fc.US, {"deadline_t": 100}) is False
    assert fc.past_deadline(100 * fc.US + 1, {"deadline_t": 100}) is True


@pytest.mark.parametrize("hms, inside", [((8, 59, 59), False), ((9, 0, 0), True), ((16, 59, 59), True),
                                         ((17, 0, 0), False), ((12, 30, 0), True)])
def test_business_hours_windows_are_kept_to_the_second(hms, inside):
    local = datetime(2026, 10, 6, *hms)
    assert fc._inside([["09:00", "17:00"]], local) is inside


def test_a_recording_disclosure_dated_in_the_future_is_refused(tmp_path):
    h = make(tmp_path)
    body = {"client_id": CLIENT, "played_at": (h.clock.now() + timedelta(seconds=5)).isoformat(),
            "language": "en", "completed": True}
    r = h.post(f"{FD}/calls/call-f/recording/disclosure", body, caller="voice_gateway")
    assert (r.status_code, r.json()["detail"]) == (422, "FD_DISCLOSURE_IN_FUTURE")


def test_a_recording_request_id_reused_for_a_different_answer_never_records(tmp_path):
    h = make(tmp_path)
    req = {"request_id": "rq-1", "client_id": CLIENT}
    first = h.ok(h.post(f"{FD}/calls/call-r/recording/start", req, caller="voice_gateway"))
    assert first == {"call_id": "call-r", "record": False, "reason": "disclosure_not_recorded"}
    h.ok(h.post(f"{FD}/calls/call-r/recording/disclosure", {"client_id": CLIENT, "played_at": h.clock.now().isoformat(),
                                                             "language": "en", "completed": True},
                caller="voice_gateway"), 201)
    again = h.ok(h.post(f"{FD}/calls/call-r/recording/start", req, caller="voice_gateway"))
    assert again["record"] is False and again["reason"] == "store_closed"


# ---------------------------------------------------------------- consent events and the reviewer's view
def test_a_refusal_carries_its_code_and_nothing_else():
    exc = FrontDeskError(422, "FD_X")
    assert (str(exc), exc.args, exc.status, exc.code) == ("FD_X", ("FD_X",), 422, "FD_X")


def test_an_opt_in_without_a_capture_time_is_refused(tmp_path):
    h = make(tmp_path)
    r = event(h, "ev-oi", "opt_in", who="hub", consent="written", source="web")
    assert (r.status_code, r.json()["detail"]) == (422, "FD_EVENT_UNREADABLE")


def test_a_staff_review_the_keeper_cannot_read_is_refused(tmp_path):
    h = make(tmp_path)
    r = event(h, "ev-sr0", "staff_review", who="dashboard", ruling="opt_out")              # no reviewer
    assert (r.status_code, r.json()["detail"]) == (422, "FD_EVENT_UNREADABLE")


def test_a_staff_opt_out_ruling_blocks_and_a_reused_not_an_opt_out_id_is_refused(tmp_path):
    h = make(tmp_path)
    r = h.ok(event(h, "ev-sr1", "staff_review", who="dashboard", reviewer="staff-a", ruling="opt_out"), 201)
    assert r["informational_send_now"] == {"decision": "block", "reason": "opted_out"}
    h.ok(event(h, "ev-sr2", "staff_review", number=CALLER_B, who="dashboard", reviewer="staff-a",
               ruling="not_an_opt_out"), 201)
    r2 = event(h, "ev-sr2", "staff_review", number=CALLER_B, who="dashboard", reviewer="staff-b",
               ruling="not_an_opt_out")
    assert (r2.status_code, r2.json()["detail"]) == (409, "FD_EVENT_ID_REUSED")


def test_the_reviewers_view_of_a_number(tmp_path):
    h = make(tmp_path)
    h.ok(event(h, "ev-v1", "inbound_sms", text="what are your hours?"), 201)
    h.ok(event(h, "ev-v2", "inbound_sms", text="STOP"), 201)
    view = h.ok(h.get(f"{FD}/consent/state", params={"client_id": CLIENT, "number": CALLER_A}))
    assert view["client_id"] == CLIENT and view["number"] == CALLER_A and view["store_closed"] is False
    assert view["events"] == 2
    assert view["informational"] == {"decision": "block", "reason": "opted_out"}
    assert view["marketing"]["decision"] == "block"
    bad = h.get(f"{FD}/consent/state", params={"client_id": CLIENT, "number": "not a number"})
    assert (bad.status_code, bad.json()["detail"]) == (422, "FD_NUMBER_UNREADABLE")


def test_status_counts_deferred_text_backs(tmp_path):
    h = make(tmp_path)
    assert h.ok(h.get(f"{FD}/status"))["deferred_textbacks"] == 0
    h.clock.at = datetime(2026, 10, 7, 5, 0, tzinfo=timezone.utc)
    h.ok(missed(h, "mc-st", CALLER_A), 201)
    st = h.ok(h.get(f"{FD}/status"))
    assert st["deferred_textbacks"] == 1 and st["store_closed"] is False


def test_two_missed_calls_from_one_number_never_decide_at_the_same_time(tmp_path, monkeypatch):
    """The number's lock spans every text-back decision for that number (F-05): while one decision is being made, a
    second missed call from the same number waits for it, so the second sees the first's allow and does not text.

    Round 6 (rt-mutagen flake, 18/20 alone): the guarantee is asserted per missed call, never by record order. The
    first call's record is written after its provider call, the second's while the first is with the provider, so
    the order in the log is legitimately either. The second call is held until it is queued on the number's lock
    (a condition, not a timed wait): from there it can only decide after the first has."""
    import threading

    import frontdesk as fdm
    from frontdesk_fakes import wait_until

    h = make(tmp_path)
    fd, cfg = h.svc.frontdesk, h.svc.calldesk.config(CLIENT)
    real = fdm.textback.decide
    active, overlap, first = [0], [], [True]
    lock = threading.Lock()
    body = dict(caller(CALLER_A), client_id=CLIENT, spanish=False)
    key = consent_key(CLIENT, CALLER_A)

    def queued() -> bool:
        with fd._key_locks._mu:
            return fd._key_locks._held.get(key, [None, 0])[1] >= 2

    def watched(*a, **kw):
        with lock:
            active[0] += 1
            if active[0] > 1:
                overlap.append(True)
            is_first, first[0] = first[0], False
        if is_first:
            t = threading.Thread(target=fd.missed_call, args=("voice_gateway", dict(body, missed_call_id="mc-w2"), cfg))
            t.start()
            # the second call must reach the number's lock and wait there; if the lock did not span the decision it
            # would run decide now and be seen as an overlap
            wait_until(lambda: queued() or overlap, what="the second missed call queued on the number's lock")
            first.append(t)
        try:
            return real(*a, **kw)
        finally:
            with lock:
                active[0] -= 1

    monkeypatch.setattr(fdm.textback, "decide", watched)
    out = fd.missed_call("voice_gateway", dict(body, missed_call_id="mc-w1"), cfg)
    first[1].join(10)
    assert not first[1].is_alive()
    assert overlap == [] and out["action"] == "sent"
    assert len(h.ports.senders["sms"].sent) == 1
    by_call = {r["missed_call_id"]: (r["action"], r["reason"]) for r in records(h, "textback")}
    assert by_call == {"mc-w1": ("sent", "sent"), "mc-w2": ("do_not_send", "texted_within_5_minutes")}

# ---------------------------------------------------------------- round 6: the rt-mutagen survivors on 7c84485
# (kept in this file so the red team's own replay, apply_one.py, which runs this file, sees the kills)
from frontdesk import _LockTable  # noqa: E402
from frontdesk_fakes import DedupingProvider, wait_until  # noqa: E402
from test_frontdesk_lane_f_send_contract import World  # noqa: E402
from test_frontdesk_lane_f_send_contract import caller as contract_caller  # noqa: E402


# ------------------------------------------------------------------- survivor frontdesk.py:127 (lock entry deleted)
def test_a_key_lock_never_has_two_holders_when_a_newcomer_arrives_while_a_waiter_waits():
    """A holds the key; B registers and waits; A leaves (B takes the lock); C arrives while B is inside. C must
    wait: deleting the entry while B still holds it would hand C a fresh lock (two holders of one key)."""
    table = _LockTable()
    a_in, a_go, b_in, b_go, c_in = (threading.Event() for _ in range(5))
    inside, peak, mu = [0], [0], threading.Lock()

    def holder(entered, go):
        with table.hold("k"):
            with mu:
                inside[0] += 1
                peak[0] = max(peak[0], inside[0])
            entered.set()
            go.wait(10)
            with mu:
                inside[0] -= 1

    def registered(n):
        with table._mu:
            return table._held.get("k", [None, 0])[1] == n

    ta = threading.Thread(target=holder, args=(a_in, a_go))
    ta.start()
    assert a_in.wait(10)
    tb = threading.Thread(target=holder, args=(b_in, b_go))
    tb.start()
    wait_until(lambda: registered(2), what="B waits on the key")
    a_go.set()
    assert b_in.wait(10)                                     # B is inside, A has left
    tc = threading.Thread(target=holder, args=(c_in, threading.Event()))
    tc.daemon = True
    tc.start()
    wait_until(lambda: c_in.is_set() or registered(2), what="C either entered or queued")
    assert not c_in.is_set(), "C entered the key while B was inside it"
    b_go.set()
    assert c_in.wait(10)
    assert peak[0] == 1


# ------------------------------------------------------------------- survivor frontdesk.py:686 (tick owner None)
def test_a_transfer_fallback_deferred_for_quiet_hours_is_sent_by_the_textback_tick(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.clock.at = datetime(2026, 10, 7, 5, 0, 0, 123456, tzinfo=timezone.utc)     # 22:00 in Los Angeles
    w.prepare("fallback")
    w.cd.transfer_tick()
    [d] = [r["data"] for r in w.fd.log.records() if r["kind"] == "textback"]
    assert (d["action"], d["transfer_case_id"]) == ("defer_until", "c1")
    w.clock.at = datetime.fromtimestamp(d["not_before"], tz=timezone.utc)
    out = w.fd.textback_tick(w.cd.config)
    assert out["errors"] == [] and out["retried"] == 1
    res = out["results"][0]
    assert (res["action"], res["attempt"]) == ("sent", 2)
    assert len(w.provider.deliveries) == 1
    latest = [r["data"] for r in w.fd.log.records() if r["kind"] == "textback"][-1]
    assert latest["transfer_case_id"] == "c1"                      # still the transfer's own record
    assert w.cd._view("c1", False)["text_back"]["action"] == "sent"


# ------------------------------------------------------------------- survivor frontdesk.py:525 (owner-key strip)
def test_the_direct_missed_call_api_drops_a_smuggled_owner_key(tmp_path):
    w = World(tmp_path, DedupingProvider())
    cfg = w.cd.config(CLIENT)
    with pytest.raises(FrontDeskError) as exc:                  # without the strip this would pass as transfer c9's
        w.fd.missed_call("voice_gateway", dict(contract_caller(), client_id=CLIENT, missed_call_id="xfer-c9",
                                               transfer_case_id="c9"), cfg)
    assert (exc.value.status, exc.value.code) == (422, "FD_ID_RESERVED")
    out = w.fd.missed_call("voice_gateway", dict(contract_caller(), client_id=CLIENT, missed_call_id="mc-s",
                                                 transfer_case_id="c9"), cfg)
    assert out["action"] == "sent"
    [rec] = [r["data"] for r in w.fd.log.records() if r["kind"] == "textback"]
    assert "transfer_case_id" not in rec
    assert w.provider.deliveries and len(w.provider.deliveries) == 1


def test_a_text_back_record_id_held_by_another_owner_is_refused_not_answered_as_a_duplicate(tmp_path):
    """rt-mutagen info survivor (frontdesk.py, record-id reuse): a record already under ``<mcid>#<attempt>`` answers
    a write only when it is the same text-back, owner included; a gateway-shaped record in a transfer's slot is 409."""
    w = World(tmp_path, DedupingProvider())
    w.fd._append("textback", "xfer-c1#1", {"missed_call_id": "xfer-c1", "client_id": CLIENT, "number": CALLER_A,
                                           "attempt": 1, "t": 1, "action": "sent", "reason": "sent"})
    base = {"missed_call_id": "xfer-c1", "client_id": CLIENT, "number": CALLER_A, "attempt": 1, "t": 2,
            "transfer_case_id": "c1"}
    with pytest.raises(FrontDeskError) as exc:
        w.fd._textback_record(base, "sent", "sent")
    assert (exc.value.status, exc.value.code) == (409, "FD_EVENT_ID_REUSED")
