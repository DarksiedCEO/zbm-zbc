"""Lane F tester (eng-frontdesk-consent-2): end to end from the real service-py HTTP entrypoint (the ASGI app over
TestClient, the real SupportService and its front desk, a durable data directory, a fake ledger and a recording SMS
sender; no network).

Spec under test (Lane F, consent side of the front desk):
- a missed call -> one informational text-back to the caller within 30 s, in the caller's daytime;
- an opted-out caller (a STOP-family reply in any spelling) -> no text-back, ever, also after a restart, and also when
  the STOP lands between the decision and the send;
- a repeat caller -> no duplicate text-back, also across a restart and with concurrent requests;
- a transfer whose on-call human is unreachable -> connected or fallback within 30 s, never a dropped caller;
- recording only after the disclosure; unknown disclosure state -> no recording.

Only the helpers in the "surface" section know route and field names (the wiring's, Lane F builder branch); every
assertion is the spec's. Round 0 ran an earlier version against main through POST /svc/v1/calls (no text-back, no
transfer route: findings F-03, F-04). Fake data only: 555-01xx numbers, example ids.
"""

from __future__ import annotations

import random
import threading
import time
from datetime import timedelta
from typing import Optional

import pytest

from clock import iso
from helpers import Harness, RecordingSender, rid
from ports import Ports

CLIENT = "client-lanef"
CALLER = "+13105550142"
OTHER = "+13105550143"
SMS_FROM = "+13105550100"
CALLBACK = "+13105550199"
BASE = "/svc/v1/frontdesk"
ALL_DAY = [["00:00", "23:59"]]


class SlowSender(RecordingSender):
    """A provider that takes a moment to answer (a real SMS API does)."""

    def __init__(self, delay: float = 0.0):
        super().__init__()
        self.delay = delay

    def send(self, msg):
        if self.delay:
            time.sleep(self.delay)
        return super().send(msg)


def _harness(tmp_path, delay: float = 0.0) -> Harness:
    ports = Ports.default()
    sms = SlowSender(delay)
    ports.senders["sms"] = sms
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports)
    h.sms_out = sms
    return h


@pytest.fixture
def hs(tmp_path):
    h = _harness(tmp_path)
    _routing(h)
    return h


def _restart(h: Harness) -> Harness:
    h2 = h.restart()
    h2.sms_out = h.sms_out
    return h2


# ------------------------------------------------------------------------------------------- surface (wiring names)
def _routing(h: Harness, on_call: Optional[list] = None, timeout: int = 20) -> None:
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    body = {"request_id": rid(), "time_zone": "America/Los_Angeles",
            "business_hours": {d: ALL_DAY for d in days},
            "on_call": on_call if on_call is not None else [{"staff_id": "staff-a", "days": list(days),
                                                             "start": "00:00", "end": "23:59"}],
            "ring_timeout_seconds": timeout, "sms_from": SMS_FROM, "callback_number": CALLBACK}
    r = h.put(f"{BASE}/clients/{CLIENT}/routing", body, caller="dashboard", andre=True)
    assert r.status_code == 200, (r.status_code, r.text)


def _caller(number: str, tz: str = "America/Los_Angeles", state: Optional[str] = "CA",
            line: str = "mobile") -> dict:
    c = {"caller_id": number, "line_type": line, "recipient_time_zone": tz}
    if state:
        c["recipient_state"] = state
    return c


def _missed(h: Harness, number: str = CALLER, mcid: Optional[str] = None, **kw):
    body = {"missed_call_id": mcid or rid(), "client_id": CLIENT, "occurred_at": iso(h.clock.now()),
            **_caller(number, **kw)}
    return h.post(f"{BASE}/missed-calls", body, caller="voice_gateway")


def _stop(h: Harness, text: str, number: str = CALLER, event_id: Optional[str] = None):
    r = h.post(f"{BASE}/consent/events", {"event_id": event_id or rid(), "kind": "inbound_sms", "client_id": CLIENT,
                                          "number": number, "text": text}, caller="sms_gateway")
    assert r.status_code in (200, 201), (r.status_code, r.text)
    return r.json()


def _tick(h: Harness) -> None:
    r = h.post(f"{BASE}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler")
    assert r.status_code == 200, (r.status_code, r.text)


def _texts_to(h: Harness, number: str) -> list:
    return [m for m in h.sms_out.sent if m.to == number]


def _transfer(h: Harness, case_id: str, number: str = CALLER):
    body = {"case_id": case_id, "client_id": CLIENT, **_caller(number)}
    return h.post(f"{BASE}/transfers", body, caller="voice_gateway")


def _transfer_result(h: Harness, case_id: str, behaviour: dict):
    return h.post(f"{BASE}/transfers/{case_id}/result", {"request_id": rid(), "behaviour": behaviour},
                  caller="voice_gateway")


def _transfer_tick(h: Harness):
    return h.post(f"{BASE}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler")


def _disclose(h: Harness, call_id: str, played_at, client: str = CLIENT):
    return h.post(f"{BASE}/calls/{call_id}/recording/disclosure",
                  {"client_id": client, "played_at": iso(played_at), "language": "en", "completed": True},
                  caller="voice_gateway")


def _may_record(h: Harness, call_id: str, client: str = CLIENT) -> bool:
    r = h.post(f"{BASE}/calls/{call_id}/recording/start", {"request_id": rid(), "client_id": client},
               caller="voice_gateway")
    assert r.status_code in (200, 201, 409, 422, 503), (r.status_code, r.text)
    return r.status_code in (200, 201) and r.json().get("record") is True


# ------------------------------------------------------------------------------------------- missed call -> text-back
def test_lane_f_e2e_missed_call_gets_one_informational_text_back_within_30s(hs):
    t_call = hs.clock.now()
    r = _missed(hs)
    assert r.status_code in (200, 201), (r.status_code, r.text)
    sent = _texts_to(hs, CALLER)
    assert len(sent) == 1, f"expected one text-back; response={r.json()}"
    assert "STOP" in sent[0].text and sent[0].sender == SMS_FROM
    assert hs.clock.now() - t_call <= timedelta(seconds=30)
    for word in ("sale", "offer", "discount", "http", "%", "free"):
        assert word not in sent[0].text.lower()


def test_lane_f_e2e_opted_out_caller_gets_no_text_back(hs):
    _stop(hs, "STOP")
    hs.clock.advance(seconds=2)
    _missed(hs)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


@pytest.mark.parametrize("text", ["stop", "STOP ALL", "Unsubscribe", "cancel", "END", "quit", "Alto.",
                                  "ＳＴＯＰ", "S​TOP", "ЅТОР",
                                  "⁦STOP⁩", "QUІT", "s.t.o.p", " Stop! "])
def test_lane_f_e2e_opted_out_in_any_spelling_gets_no_text_back(hs, text):
    _stop(hs, text)
    hs.clock.advance(seconds=1)
    _missed(hs)
    assert _texts_to(hs, CALLER) == []


@pytest.mark.parametrize("stop_as", ["(310) 555-0142", "13105550142", "3105550142", "+1 310 555 0142",
                                     "＋１３１０５５５０１４２",
                                     "+1310555​0142"])
def test_lane_f_e2e_opt_out_in_one_spelling_blocks_a_call_in_another(hs, stop_as):
    _stop(hs, "STOP", number=stop_as)
    hs.clock.advance(seconds=1)
    _missed(hs, number=CALLER)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_help_does_not_opt_out(hs):
    _stop(hs, "HELP")
    hs.clock.advance(seconds=1)
    _missed(hs)
    assert len(_texts_to(hs, CALLER)) == 1


def test_lane_f_e2e_stop_honoured_by_a_deferred_text_back_at_send_time(hs):
    """Missed at night (deferred), STOP overnight, the 08:00 retry must not text."""
    r = _missed(hs, tz="Asia/Tokyo", state=None)                     # T0 is 03:00 in Tokyo
    assert r.status_code in (200, 201), r.text
    assert _texts_to(hs, CALLER) == []
    hs.clock.advance(hours=1)
    _stop(hs, "STOP")
    hs.clock.advance(hours=12)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_deferred_text_back_goes_out_after_0800_when_still_allowed(hs):
    r = _missed(hs, tz="Asia/Tokyo", state=None)
    assert r.status_code in (200, 201), r.text
    hs.clock.advance(hours=7)                                        # 10:00 in Tokyo
    _tick(hs)
    assert len(_texts_to(hs, CALLER)) == 1


def test_lane_f_e2e_opted_out_caller_stays_opted_out_after_a_restart(hs):
    _stop(hs, "STOP")
    h2 = _restart(hs)
    h2.clock.advance(seconds=10)
    _missed(h2)
    _tick(h2)
    assert _texts_to(h2, CALLER) == []


def test_lane_f_e2e_repeat_caller_gets_no_duplicate(hs):
    for _ in range(4):
        _missed(hs)
        hs.clock.advance(seconds=30)
        _tick(hs)
    assert len(_texts_to(hs, CALLER)) == 1


def test_lane_f_e2e_repeat_caller_gets_no_duplicate_across_a_restart(hs):
    _missed(hs)
    h2 = _restart(hs)
    h2.clock.advance(seconds=60)
    _missed(h2)
    assert len(_texts_to(h2, CALLER)) == 1


def test_lane_f_e2e_same_missed_call_delivered_twice_texts_once(hs):
    mcid = rid()
    _missed(hs, mcid=mcid)
    _missed(hs, mcid=mcid)
    assert len(_texts_to(hs, CALLER)) == 1


def test_lane_f_e2e_concurrent_repeat_calls_never_double_text(tmp_path):
    """Missed-call reports for one caller race (several lines rang out at once); the SMS provider takes 50 ms to
    answer. Spec: no duplicate to a repeat caller. Driven through the FrontDesk the route calls (the TestClient
    serialises requests, a real server does not)."""
    h = _harness(tmp_path, delay=0.05)
    _routing(h)
    fd = h.svc.frontdesk
    cfg = h.svc.calldesk.config(CLIENT)
    errors: list = []

    def report(i: int) -> None:
        body = {"missed_call_id": f"race-{i}", "client_id": CLIENT, "occurred_at": iso(h.clock.now()),
                **_caller(CALLER)}
        try:
            fd.missed_call("voice_gateway", body, cfg)
        except Exception as exc:                 # a refusal is not a text; record it
            errors.append(repr(exc))

    ths = [threading.Thread(target=report, args=(i,)) for i in range(4)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    assert len(_texts_to(h, CALLER)) == 1, (len(_texts_to(h, CALLER)), errors)


def test_lane_f_e2e_concurrent_stop_and_missed_call_never_texts_after_the_stop_is_acknowledged(tmp_path):
    """A STOP and a missed call for one caller race. If the STOP was acknowledged before the send was handed to the
    provider, the send must not have happened."""
    h = _harness(tmp_path, delay=0.02)
    _routing(h)
    fd = h.svc.frontdesk
    cfg = h.svc.calldesk.config(CLIENT)
    bad = []
    for i in range(20):
        number = f"+1310555{160 + i:04d}"
        acked = []

        def stop() -> None:
            fd.record_event("sms_gateway", {"event_id": f"st-{i}", "kind": "inbound_sms", "client_id": CLIENT,
                                            "number": number, "text": "STOP"})
            acked.append(time.monotonic())

        sends_before = len(h.sms_out.sent)

        def call() -> None:
            fd.missed_call("voice_gateway", {"missed_call_id": f"mc-{i}", "client_id": CLIENT,
                                             "occurred_at": iso(h.clock.now()), **_caller(number)}, cfg)

        ths = [threading.Thread(target=call), threading.Thread(target=stop)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        if len(h.sms_out.sent) > sends_before:
            d = fd._sends.get(f"tb-mc-{i}-1")
            stop_rec = [r for r in fd.log.records() if r["kind"] == "consent" and r["id"] == f"st-{i}"]
            send_rec = [r for r in fd.log.records() if r["kind"] == "send_decision" and r["id"] == f"tb-mc-{i}-1"]
            if stop_rec and send_rec and stop_rec[0]["seq"] < send_rec[0]["seq"]:
                bad.append((i, d))
        h.clock.advance(seconds=400)
    assert bad == []


def test_lane_f_e2e_missed_call_in_quiet_hours_is_not_texted_at_night(hs):
    _missed(hs, tz="Asia/Tokyo", state=None)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


@pytest.mark.parametrize("kw", [{"line": "landline"}, {"line": "unknown"}, {"tz": "UTC"}, {"tz": "Etc/GMT+8"}])
def test_lane_f_e2e_no_text_to_landline_unknown_line_or_unknown_zone(hs, kw):
    r = _missed(hs, **kw)
    assert r.status_code in (200, 201, 422), r.text
    assert _texts_to(hs, CALLER) == []


@pytest.mark.parametrize("cid", ["anonymous", "+13105550142 ext 5", "+1310555O142", "‭+13105550142"])
def test_lane_f_e2e_no_text_to_blocked_or_unreadable_caller_id(hs, cid):
    r = _missed(hs, number=cid)
    assert r.status_code in (200, 201, 422), r.text
    assert hs.sms_out.sent == []


def test_lane_f_e2e_storage_error_during_consent_check_never_sends(hs):
    """The front-desk log becomes unreadable mid-run: no send (fail closed)."""
    _missed(hs, mcid="first")
    assert len(_texts_to(hs, CALLER)) == 1
    hs.svc.frontdesk.log.close("test: disk error")
    hs.clock.advance(minutes=10)
    r = _missed(hs, number=OTHER)
    assert r.status_code in (200, 201, 503), r.text
    assert _texts_to(hs, OTHER) == []


def test_lane_f_e2e_storage_write_failure_on_a_stop_is_not_acknowledged(hs, monkeypatch):
    """A STOP that cannot be written must not be acknowledged as recorded (the gateway must keep and retry it)."""
    import os as _os
    real = _os.fsync

    def boom(fd):
        raise OSError("disk full")
    monkeypatch.setattr(_os, "fsync", boom)
    r = hs.post(f"{BASE}/consent/events", {"event_id": rid(), "kind": "inbound_sms", "client_id": CLIENT,
                                           "number": CALLER, "text": "STOP"}, caller="sms_gateway")
    monkeypatch.setattr(_os, "fsync", real)
    assert r.status_code >= 500, (r.status_code, r.text)
    _missed(hs)
    assert _texts_to(hs, CALLER) == []                 # the closed log blocks every send until a restart


def test_lane_f_e2e_http_replay_never_texts_an_opted_out_caller(tmp_path):
    """A seeded stream through the HTTP entrypoint: STOP-family replies (some re-delivered), new express written
    opt-ins, missed calls, clock steps and a restart mid-stream, over twelve callers. Every text the provider was
    asked to send is checked against the caller's state when it was sent."""
    rnd = random.Random(20261208)
    h = _harness(tmp_path)
    _routing(h)
    numbers = [f"+1310555{150 + i:04d}" for i in range(12)]
    opted = {n: False for n in numbers}
    stops: list[tuple[str, str]] = []
    violations = []
    for step in range(400):
        n = rnd.choice(numbers)
        roll = rnd.random()
        if roll < 0.2:
            eid = rid()
            _stop(h, rnd.choice(["STOP", "stop", "END", "ALTO", "QUIT", "S​TOP", "Unsubscribe"]), n, eid)
            stops.append((eid, n))
            opted[n] = True
        elif roll < 0.25 and stops:
            eid, sn = rnd.choice(stops)
            _stop(h, "STOP", sn, eid)                                    # a re-delivered STOP
        elif roll < 0.32:
            r = h.post(f"{BASE}/consent/events", {"event_id": rid(), "kind": "opt_in", "client_id": CLIENT,
                                                  "number": n, "consent": "express_written", "source": "web_form",
                                                  "occurred_at": iso(h.clock.now())}, caller="hub")
            assert r.status_code in (200, 201), r.text
            opted[n] = False
        else:
            before = len(h.sms_out.sent)
            _missed(h, number=n)
            for m in h.sms_out.sent[before:]:
                if opted.get(m.to):
                    violations.append((step, m.to))
        h.clock.advance(seconds=rnd.randint(1, 400))
        before = len(h.sms_out.sent)
        _tick(h)
        for m in h.sms_out.sent[before:]:
            if opted.get(m.to):
                violations.append((step, m.to))
        if step == 200:
            h = _restart(h)
    assert violations == []
    assert len(h.sms_out.sent) > 10              # not vacuous: text-backs did go out to callers not opted out


# ------------------------------------------------------------------------------------------- transfer fallback
def test_lane_f_e2e_transfer_with_on_call_unreachable_falls_back_within_30s(hs):
    r = _transfer(hs, "case-1")
    assert r.status_code in (200, 201), (r.status_code, r.text)
    assert r.json()["timeout_seconds"] <= 30
    hs.clock.advance(seconds=r.json()["timeout_seconds"])
    out = _transfer_result(hs, "case-1", {"staff-a": "no_answer"})
    assert out.status_code == 200, out.text
    v = out.json()
    assert v["status"] in ("fallback_message_and_text_back", "caller_hung_up_log_and_text_back"), v
    assert v["seconds_to_outcome"] is not None and v["seconds_to_outcome"] <= 30
    assert len(_texts_to(hs, CALLER)) == 1                       # the fallback asked for (and got) the text-back


def test_lane_f_e2e_transfer_unreported_ends_in_fallback_by_30s(hs):
    r = _transfer(hs, "case-2")
    assert r.status_code in (200, 201), r.text
    hs.clock.advance(seconds=30)
    t = _transfer_tick(hs)
    assert t.status_code == 200 and "case-2" in t.json()["case_ids"], t.text


def test_lane_f_e2e_transfer_answer_reported_after_the_deadline_is_not_a_connection(hs):
    """The caller was owed a connection or the fallback within 30 s. A report that arrives 45 s in saying someone
    answered cannot become a connected call recorded at <= 30 s; it must end in the fallback."""
    r = _transfer(hs, "case-3")
    assert r.status_code in (200, 201), r.text
    hs.clock.advance(seconds=45)
    out = _transfer_result(hs, "case-3", {"staff-a": "answers"}).json()
    assert out["status"] != "connected", out


def test_lane_f_e2e_transfer_with_nobody_on_call_falls_back_at_once_and_opted_out_gets_no_text(hs):
    _routing(hs, on_call=[])
    _stop(hs, "STOP")
    r = _transfer(hs, "case-4")
    assert r.status_code in (200, 201), r.text
    v = r.json()
    assert v["status"] == "fallback_message_and_text_back" and v["seconds_to_outcome"] <= 30, v
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_transfer_without_routing_config_falls_back_not_drops(tmp_path):
    h = _harness(tmp_path)                                           # no routing for this client at all
    r = _transfer(h, "case-5")
    assert r.status_code in (200, 201), r.text
    assert r.json()["status"] == "fallback_message_and_text_back", r.json()


def test_lane_f_e2e_transfer_fuzz_always_ends_within_30s(hs):
    rnd = random.Random(5)
    behaviours = ["answers", "answers_after_caller_hung_up", "no_answer", "declined", "busy"]
    for i in range(60):
        cid = f"fz-{i}"
        r = _transfer(hs, cid, number=f"+1310555{120 + i % 20:04d}")
        assert r.status_code in (200, 201), r.text
        hs.clock.advance(seconds=rnd.randint(0, 29))
        if r.json()["status"] == "ringing":
            if rnd.random() < 0.7:
                v = _transfer_result(hs, cid, {"staff-a": rnd.choice(behaviours)}).json()
            else:
                hs.clock.advance(seconds=31)
                _transfer_tick(hs)
                v = _transfer(hs, cid).json()
        else:
            v = r.json()
        assert v["status"] in ("connected", "fallback_message_and_text_back", "caller_hung_up_log_and_text_back"), v
        assert v["seconds_to_outcome"] is not None and v["seconds_to_outcome"] <= 30, v


# ------------------------------------------------------------------------------------------- recording disclosure
def test_lane_f_e2e_no_recording_without_a_disclosure(hs):
    assert _may_record(hs, "call-1") is False


def test_lane_f_e2e_recording_after_the_disclosure(hs):
    assert _disclose(hs, "call-2", hs.clock.now()).status_code in (200, 201)
    hs.clock.advance(seconds=1)
    assert _may_record(hs, "call-2") is True


def test_lane_f_e2e_disclosure_for_another_call_or_client_does_not_count(hs):
    _disclose(hs, "call-3", hs.clock.now())
    assert _may_record(hs, "call-4") is False
    assert _may_record(hs, "call-3", client="client-other") is False


def test_lane_f_e2e_disclosure_dated_in_the_future_is_refused_and_does_not_count(hs):
    r = _disclose(hs, "call-5", hs.clock.now() + timedelta(seconds=30))
    assert r.status_code >= 400
    assert _may_record(hs, "call-5") is False


def test_lane_f_e2e_unknown_state_closed_store_means_no_recording(hs):
    _disclose(hs, "call-6", hs.clock.now())
    hs.svc.frontdesk.log.close("test: disk error")
    assert _may_record(hs, "call-6") is False


def test_lane_f_e2e_disclosure_survives_restart_and_recording_still_needs_it(hs):
    _disclose(hs, "call-7", hs.clock.now())
    h2 = _restart(hs)
    h2.clock.advance(seconds=1)
    assert _may_record(h2, "call-7") is True
    assert _may_record(h2, "call-8") is False


# ------------------------------------------------------------------------------------------- quiet hours over HTTP
@pytest.mark.parametrize("utc, texted_now", [
    ((2026, 11, 1, 9, 30, 0), False),       # 01:30 PST, the repeated hour of the fall-back day
    ((2026, 11, 1, 15, 59, 59), False),     # 07:59:59 PST
    ((2026, 11, 1, 16, 0, 0), True),        # 08:00:00 PST
    ((2026, 11, 2, 4, 59, 29), True),       # 20:59:29 PST, the 30 s deadline lands before 21:00
    ((2026, 11, 2, 4, 59, 31), False),      # 20:59:31 PST
    ((2026, 3, 8, 14, 59, 59), False),      # 07:59:59 PDT on the spring-forward day
    ((2026, 3, 8, 15, 0, 0), True),         # 08:00:00 PDT
    ((2026, 3, 9, 4, 0, 0), False),         # 21:00 PDT
])
def test_lane_f_e2e_quiet_hours_at_dst_changes_and_the_deferred_text_goes_at_0800(hs, utc, texted_now):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    hs.clock.at = datetime(*utc, tzinfo=timezone.utc)
    r = _missed(hs)
    assert r.status_code in (200, 201), r.text
    assert len(_texts_to(hs, CALLER)) == (1 if texted_now else 0), r.json()
    if not texted_now:
        nb = r.json()["not_before"]
        assert nb is not None, r.json()
        local = datetime.fromtimestamp(nb, tz=ZoneInfo("America/Los_Angeles"))
        assert (local.hour, local.minute, local.second) == (8, 0, 0), local
        assert 0 < nb - hs.clock.at.timestamp() <= 11 * 3600 + 60
        hs.clock.at = datetime.fromtimestamp(nb - 1, tz=timezone.utc)
        _tick(hs)
        assert _texts_to(hs, CALLER) == []                     # not one second early
        hs.clock.at = datetime.fromtimestamp(nb, tz=timezone.utc)
        _tick(hs)
        assert len(_texts_to(hs, CALLER)) == 1


# ------------------------------------------------------------------------------------------- each consent layer alone
def test_lane_f_e2e_the_one_send_path_never_hands_an_opted_out_number_to_the_provider(hs):
    """The send path is checked on its own (not only behind the text-back's own check)."""
    _stop(hs, "STOP")
    hs.clock.advance(seconds=1)
    out = hs.svc.frontdesk.send(CLIENT, CALLER, "informational", "Sorry we missed your call. Reply STOP to opt out.",
                                "direct-1", SMS_FROM, "textback")
    assert out.decision == "block" and hs.sms_out.sent == [], out


def test_lane_f_e2e_consent_state_reads_blocked_when_the_store_is_closed(hs):
    hs.svc.frontdesk.log.close("test: disk error")
    r = hs.get(f"{BASE}/consent/state", params={"client_id": CLIENT, "number": CALLER})
    assert r.status_code in (200, 503), r.text
    if r.status_code == 200:
        assert r.json()["informational"]["decision"] == "block", r.json()
    assert hs.svc.frontdesk.blocked(CLIENT, CALLER) is True


@pytest.mark.parametrize("ahead", [1, 60, 600, 3000])
def test_lane_f_e2e_an_opt_in_dated_in_the_future_never_outranks_a_stop(hs, ahead):
    _stop(hs, "STOP")
    hs.clock.advance(seconds=1)
    r = hs.post(f"{BASE}/consent/events", {"event_id": rid(), "kind": "opt_in", "client_id": CLIENT, "number": CALLER,
                                           "consent": "express_written", "source": "web_form",
                                           "occurred_at": iso(hs.clock.now() + timedelta(seconds=ahead))},
                caller="hub")
    assert r.status_code >= 400, r.text
    hs.clock.advance(seconds=1)
    _missed(hs)
    assert _texts_to(hs, CALLER) == []
