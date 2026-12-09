"""RR-F1b wiring, end to end from the real entrypoint: the ASGI app (api.create_app behind api._wrap, as serve.py
runs it) -> POST /svc/v1/calls/voice-decision (caller voice_gateway) -> service.voice_decision -> voice_pipeline.decide
(voice_brain.handle_call -> call_summarizer.summarize) -> the log, the ledger and the alert port (Andre's alerts).
Builder's tests; the tester writes the independent ones."""

from __future__ import annotations

import copy

import pytest

import voice_pipeline
from helpers import Harness, RecordingAlerts, rid
from ports import Ports
from test_voice_brain import call as brain_call

PATH = "/svc/v1/calls/voice-decision"
AGENT_OPEN = "Thanks for calling Summit Dental (Fixture). This call may be recorded. How can I help?"


def body(*lines, agent_after=(), caller_id="+12135550150", lang="en", request_id=None, **over):
    """A voice-decision request: the brain's call and a transcript carrying the same caller turns."""
    c = brain_call(*lines, lang=lang, caller_id=caller_id, **over)
    turns = [{"speaker": "agent", "confidence": 0.98, "text": AGENT_OPEN}]
    for t in c["turns"]:
        turns.append({"speaker": "caller", "confidence": 0.95, "text": t["text"]})
    turns += [{"speaker": "agent", "confidence": 0.97, "text": a} for a in agent_after]
    return {"request_id": request_id or rid(), "brand": "zbm", "call": c,
            "transcript": {"transcript_id": "tr-" + c["call_id"], "turns": turns}}


@pytest.fixture
def wired(tmp_path):
    ports = Ports.default()
    alerts = ports.alerts = RecordingAlerts()
    return Harness(tmp_path, ports=ports), alerts


def test_an_emergency_cue_pages_andre_through_the_alert_port(wired):
    h, alerts = wired
    r = h.ok(h.post(PATH, body("My husband collapsed and he isn't breathing!"), caller="voice_gateway"), 201)
    assert r["route"] == "emergency_911" and r["alerts"] == ["VOICE_EMERGENCY"] and r["paged"] is True
    assert [a.code for a in alerts.sent] == ["VOICE_EMERGENCY"] and alerts.sent[0].subject == r["ticket_id"]
    assert [a["delivery"] for a in h.ok(h.get("/svc/v1/alerts"))] == ["delivered"]
    t = h.ok(h.get(f"/svc/v1/tickets/{r['ticket_id']}"))
    assert t["queue"] == "andre" and t["channel"] == "phone"
    assert h.ledger.of_type("alert_raised")


def test_a_hedge_after_the_question_pages_and_a_closer_does_not(wired):
    h, alerts = wired
    paged = h.ok(h.post(PATH, body("Are you a bot?", "No, it might be."), caller="voice_gateway"), 201)
    assert paged["alerts"] == ["VOICE_POSSIBLE_EMERGENCY"] and paged["intent"] == "possible_emergency"
    calm = h.ok(h.post(PATH, body("Are you a bot?", "No, I'm fine."), caller="voice_gateway"), 201)
    assert calm["alerts"] == [] and calm["paged"] is False and calm["route"] == "message"
    assert [a.code for a in alerts.sent] == ["VOICE_POSSIBLE_EMERGENCY"]


def test_the_summarys_check_now_still_reaches_andre_when_the_brain_lets_the_call_go_on(wired):
    h, alerts = wired
    # the brain's cut lets "No, <safe request>" go on; a CHECK NOW word earlier in the call still alerts Andre
    r = h.ok(h.post(PATH, body("Where do I keep my EpiPen?", "No, I'd like to book a cleaning."),
                    caller="voice_gateway"), 201)
    assert r["route"] == "message" and r["paged"] is False and r["alerts"] == ["VOICE_CHECK_NOW"], r
    assert [a.code for a in alerts.sent] == ["VOICE_CHECK_NOW"]


def test_a_safe_call_is_answered_and_raises_nothing(wired):
    h, alerts = wired
    r = h.ok(h.post(PATH, body("Hi, how much is a cleaning?"), caller="voice_gateway"), 201)
    assert r["route"] == "end" and r["alerts"] == [] and r["urgency"] == "routine" and not alerts.sent


def test_a_blocked_caller_id_still_pages_with_the_call_as_subject(wired):
    h, alerts = wired
    r = h.ok(h.post(PATH, body("There's smoke in the kitchen.", caller_id=None, caller_state=None),
                    caller="voice_gateway"), 201)
    assert r["ticket_id"] is None and [a.code for a in alerts.sent] == ["VOICE_EMERGENCY"]
    assert alerts.sent[0].subject == r["call_id"]


def test_the_response_and_the_ledger_carry_no_name_number_or_line(wired):
    h, alerts = wired
    b = body("Hi, I'd like to book a cleaning. My name is Ana Reyes, 213 555 0151.")
    r = h.ok(h.post(PATH, b, caller="voice_gateway"), 201)
    blob = repr(r) + repr(h.ledger.events) + repr(alerts.sent)
    assert "Ana" not in blob and "0151" not in blob and "cleaning" not in blob


def test_idempotent_and_a_reused_request_id_with_another_body_is_refused(wired):
    h, alerts = wired
    b = body("Is there a fire?")
    first = h.ok(h.post(PATH, b, caller="voice_gateway"), 201)
    assert h.ok(h.post(PATH, copy.deepcopy(b), caller="voice_gateway"), 201) == first
    assert len(alerts.sent) == 1
    other = body("Hello?", request_id=b["request_id"])
    assert h.post(PATH, other, caller="voice_gateway").status_code == 409


@pytest.mark.parametrize("caller", [None, "hub", "dashboard", "sms_gateway"])
def test_only_the_voice_gateway_may_post_a_call(wired, caller):
    h, alerts = wired
    assert h.post(PATH, body("There's a fire."), caller=caller).status_code in (401, 403)
    assert not alerts.sent


def test_a_call_nobody_can_read_pages_andre_with_no_content(wired):
    """LE-4: a refused call (a transcript that disagrees, a bad speaker label, a bad field, an oversized turn) fails
    closed toward Andre: VOICE_UNREADABLE_CALL on the call id, refused: true, no ticket, no content."""
    h, alerts = wired
    bad = []
    b = body("Hi, how much is a cleaning?")
    b["transcript"]["turns"][1]["text"] = "My house is on fire."
    bad.append(b)
    b = body("Hi, how much is a cleaning?")
    b["transcript"]["turns"][1]["speaker"] = "Caller"
    bad.append(b)
    b = body("Hi, how much is a cleaning?")
    b["call"]["language"] = "fr"
    bad.append(b)
    bad.append(body("My husband sat down and said he felt off and " * 50 + "now he is not breathing."))
    for b in bad:
        r = h.ok(h.post(PATH, b, caller="voice_gateway"), 201)
        assert r["refused"] is True and r["alerts"] == ["VOICE_UNREADABLE_CALL"] and r["ticket_id"] is None
        assert alerts.sent[-1].code == "VOICE_UNREADABLE_CALL" and alerts.sent[-1].subject == r["call_id"]
    assert len(alerts.sent) == len(bad)
    blob = repr(alerts.sent) + repr(h.ledger.events)
    assert "fire" not in blob and "breathing" not in blob


def test_a_body_that_is_not_the_request_shape_is_still_a_422(wired):
    h, alerts = wired
    assert h.post(PATH, {"request_id": rid(), "brand": "zbm", "call": []}, caller="voice_gateway").status_code == 422
    assert not alerts.sent


def test_the_summary_text_is_kept_in_the_body_store_by_hash(wired):
    h, _alerts = wired
    r = h.ok(h.post(PATH, body("Hi, how much is a cleaning?"), caller="voice_gateway"), 201)
    rec = h.svc.calls[r["call_id"]]
    assert rec["voice"]["route"] == "end" and h.svc.bodies.get(rec["text_sha256"]) is not None


def test_a_restart_replays_the_decision(tmp_path):
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"))
    r = h.ok(h.post(PATH, body("There's smoke in the kitchen."), caller="voice_gateway"), 201)
    h2 = h.restart()
    assert h2.svc.calls[r["call_id"]]["voice"]["alerts"] == ["VOICE_EMERGENCY"]
    assert [a["code"] for a in h2.ok(h2.get("/svc/v1/alerts"))] == ["VOICE_EMERGENCY"]


def test_the_pipeline_is_pure_and_names_its_alert_codes():
    b = body("There's smoke in the kitchen.")
    before = copy.deepcopy(b)
    d1 = voice_pipeline.decide(b["call"], b["transcript"])
    d2 = voice_pipeline.decide(b["call"], b["transcript"])
    assert b == before and d1 == d2 and d1.alerts == ("VOICE_EMERGENCY",) and d1.paged and d1.owner_alerted
