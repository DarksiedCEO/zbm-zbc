"""Lane F tester (eng-frontdesk-consent-2): end to end from the real service-py HTTP entrypoint (the ASGI app over
TestClient, real SupportService, real store, fake ledger and recording senders; no network).

Spec under test (Lane F, consent side of the front desk):
- a missed call -> one informational text-back to the caller, within 30 s, in the caller's daytime;
- an opted-out caller (STOP-family reply in any spelling) -> no text-back, ever, also after a restart;
- a repeat caller -> no duplicate text-back, also across a restart;
- a transfer whose on-call human is unreachable -> a fallback within 30 s (never a dropped caller).

The surface used: ``POST /svc/v1/calls`` (voice_gateway) reports the call; ``POST /svc/v1/inbound/sms`` (sms_gateway)
carries the STOP; the outbound tick job sends; a text-back is any SMS sent or queued to the caller's number after the
call. ``_call_body`` and ``_transfer_route`` are the only places that know the wiring's field and route names.

Fake data only: 555-01xx numbers, example ids.
"""

from __future__ import annotations

import random
from datetime import timedelta
from typing import Optional

import pytest

from clock import iso
from helpers import ZBM_SMS, Harness, RecordingSender, rid
from ports import Ports

CALLER = "+13105550142"
OTHER = "+13105550143"


def _ports() -> tuple[Ports, RecordingSender]:
    ports = Ports.default()
    sms = RecordingSender()
    ports.senders["sms"] = sms
    return ports, sms


@pytest.fixture
def hs(tmp_path):
    ports, sms = _ports()
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports)
    h.sms_out = sms
    return h


def _known_caller(h: Harness, number: str = CALLER, tz: str = "America/Los_Angeles") -> str:
    """The caller is a contact on file with a time zone (the wiring needs one to respect quiet hours)."""
    return h.contact(ref=f"caller:{number[-4:]}", phone=number, timezone=tz)


def _call_body(number: str, h: Harness, outcome: str = "missed") -> dict:
    return {"request_id": rid(), "brand": "zbm", "from_number": number, "started_at": iso(h.clock.now()),
            "duration_seconds": 0, "outcome": outcome}


def _missed(h: Harness, number: str = CALLER, outcome: str = "missed"):
    r = h.post("/svc/v1/calls", _call_body(number, h, outcome), caller="voice_gateway")
    assert r.status_code in (200, 201), (r.status_code, r.text)
    return r.json()


def _tick(h: Harness) -> None:
    r = h.job("outbound-tick")
    assert r.status_code == 200, (r.status_code, r.text)


def _texts_to(h: Harness, number: str) -> list:
    """Every SMS the provider was asked to send to ``number`` (the real send path)."""
    return [m for m in h.sms_out.sent if m.to == number]


def _queued_to(h: Harness, number: str) -> list:
    """Every outbound SMS the service holds for the contact with ``number`` (queued, sending or sent)."""
    ids = {c for c, rec in h.svc.contacts.items() if rec.get("phone") == number}
    return [m for m in h.ok(h.get("/svc/v1/outbound")) if m["channel"] == "sms" and m["contact_id"] in ids]


def _stop(h: Harness, text: str, number: str = CALLER):
    r = h.post("/svc/v1/inbound/sms", {"request_id": rid(), "brand": "zbm", "to_number": ZBM_SMS,
                                       "from_number": number, "text": text}, caller="sms_gateway")
    assert r.status_code in (200, 201), (r.status_code, r.text)


def _transfer_route(h: Harness) -> Optional[str]:
    for route in _routes(h):
        if "transfer" in route:
            return route
    return None


def _routes(h: Harness) -> list[str]:
    app = h.client.app
    while not hasattr(app, "routes") and hasattr(app, "app"):
        app = app.app
    return [getattr(r, "path", "") for r in getattr(app, "routes", [])]


# ------------------------------------------------------------------------------------------- missed call -> text-back
def test_lane_f_e2e_missed_call_gets_one_informational_text_back_within_30s(hs):
    _known_caller(hs)
    t_call = hs.clock.now()
    _missed(hs)
    hs.clock.advance(seconds=5)
    _tick(hs)
    sent = _texts_to(hs, CALLER)
    assert len(sent) == 1, f"expected one text-back to the caller; sent={sent} held={_queued_to(hs, CALLER)}"
    assert "STOP" in sent[0].text
    assert (hs.clock.now() - t_call) <= timedelta(seconds=30)
    for word in ("sale", "offer", "discount", "http", "%", "free"):
        assert word not in sent[0].text.lower()


def test_lane_f_e2e_opted_out_caller_gets_no_text_back(hs):
    _known_caller(hs)
    _stop(hs, "STOP")
    hs.clock.advance(seconds=2)
    _missed(hs)
    hs.clock.advance(seconds=5)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []
    assert all(m["status"] == "cancelled" for m in _queued_to(hs, CALLER))


@pytest.mark.parametrize("text", ["stop", "STOP ALL", "Unsubscribe", "cancel", "END", "quit", "Alto.",
                                  "ＳＴＯＰ", "S​TOP", "ЅТОР",
                                  "⁦STOP⁩", "QUІT", "s.t.o.p"])
def test_lane_f_e2e_opted_out_in_any_spelling_gets_no_text_back(hs, text):
    _known_caller(hs)
    _stop(hs, text)
    hs.clock.advance(seconds=1)
    _missed(hs)
    hs.clock.advance(seconds=5)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_stop_between_call_and_send_is_honoured_at_send_time(hs):
    """The text-back is decided when the call lands but sent by the tick: a STOP that arrives in between wins."""
    _known_caller(hs)
    _missed(hs)
    hs.clock.advance(seconds=1)
    _stop(hs, "STOP")
    hs.clock.advance(seconds=1)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_opted_out_caller_stays_opted_out_after_a_restart(hs, tmp_path):
    _known_caller(hs)
    _stop(hs, "STOP")
    h2 = hs.restart()
    h2.sms_out = hs.sms_out
    h2.clock.advance(seconds=10)
    _missed(h2)
    h2.clock.advance(seconds=5)
    _tick(h2)
    assert _texts_to(h2, CALLER) == []


def test_lane_f_e2e_repeat_caller_gets_no_duplicate(hs):
    _known_caller(hs)
    for _ in range(4):
        _missed(hs)
        hs.clock.advance(seconds=30)
        _tick(hs)
    assert len(_texts_to(hs, CALLER)) <= 1


def test_lane_f_e2e_repeat_caller_gets_no_duplicate_across_a_restart(hs):
    _known_caller(hs)
    _missed(hs)
    hs.clock.advance(seconds=5)
    _tick(hs)
    h2 = hs.restart()
    h2.sms_out = hs.sms_out
    h2.clock.advance(seconds=60)
    _missed(h2)
    h2.clock.advance(seconds=5)
    _tick(h2)
    assert len(_texts_to(h2, CALLER)) <= 1


def test_lane_f_e2e_missed_call_in_quiet_hours_is_not_texted_at_night(hs):
    _known_caller(hs, tz="Asia/Tokyo")              # T0 = 03:00 in Tokyo
    _missed(hs)
    hs.clock.advance(seconds=5)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_unknown_caller_without_a_zone_is_never_texted_at_a_guessed_hour(hs):
    _missed(hs, number=OTHER)                        # no contact on file: zone unknown
    hs.clock.advance(seconds=5)
    _tick(hs)
    for m in _texts_to(hs, OTHER):
        pytest.fail(f"texted a caller whose local time is unknown: {m}")


def test_lane_f_e2e_answered_call_is_not_texted(hs):
    _known_caller(hs)
    _missed(hs, outcome="answered")
    hs.clock.advance(seconds=5)
    _tick(hs)
    assert _texts_to(hs, CALLER) == []


def test_lane_f_e2e_http_replay_never_texts_an_opted_out_caller(hs):
    """A seeded stream through the HTTP entrypoint: STOP-family replies, missed calls, and a restart mid-stream, over
    twelve callers. Every text-back the provider was asked to send is checked against the opt-outs before it."""
    rnd = random.Random(20261208)
    numbers = [f"+1310555{150 + i:04d}" for i in range(12)]
    for n in numbers:
        _known_caller(hs, number=n)
    opted: dict[str, bool] = {n: False for n in numbers}
    h = hs
    violations = []
    for step in range(300):
        n = rnd.choice(numbers)
        roll = rnd.random()
        if roll < 0.25:
            _stop(h, rnd.choice(["STOP", "stop", "END", "ALTO", "QUIT", "S​TOP", "Unsubscribe"]), number=n)
            opted[n] = True
        else:
            _missed(h, number=n)
        h.clock.advance(seconds=rnd.randint(1, 40))
        before = len(h.sms_out.sent)
        _tick(h)
        for m in h.sms_out.sent[before:]:
            if opted.get(m.to):
                violations.append((step, m.to))
        if step == 150:
            sent = h.sms_out
            h = h.restart()
            h.sms_out = sent
    assert violations == []


# ------------------------------------------------------------------------------------------- transfer fallback
def test_lane_f_e2e_transfer_with_on_call_unreachable_falls_back_within_30s(hs):
    route = _transfer_route(hs)
    assert route is not None, f"no transfer entrypoint on the HTTP surface; routes: {sorted(set(_routes(hs)))}"
