"""Lane F round 9 rules (written before the fix), from the red team on 352ecfb7.
- H-1 (out-of-order, rt-revenant/rt-inquisitor clock_back.py): after the host clock steps back, an opt-in received
  BEFORE a STOP outranked that STOP (opt-ins were left out of the per-number watermark). Rule: a STOP is ordered after
  every event received before it, opt-ins included, whatever the clock does; and a late-delivered opt-in still never
  outranks a STOP received after its capture. Both hold together.
- Oversized STOP (big_stop.py): a STOP the route accepts must always fit one log line and be filed; anything larger
  (in-process callers) is refused with a code and quarantined, never a bare ValueError.
- Line-364 (line364.py K1): a blocked send is not a text; the text-back 60 s later is sent.
Fake 555-01xx numbers only; no network."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest

import frontdesk
import frontdesk_routes
import frontdesk_store
from frontdesk import FrontDeskError
from frontdesk_fakes import DedupingProvider
from test_frontdesk_lane_f_send_contract import CLIENT, FROM, NUM, World, caller

_n = [0]


def _send(w: World):
    _n[0] += 1
    return w.fd.send(CLIENT, NUM, "informational", "reminder", f"r9-{_n[0]}", FROM, "reminders")


def _stop(w: World, eid: str, text: str = "STOP") -> dict:
    return w.fd.record_event("sms_gateway", {"event_id": eid, "kind": "inbound_sms", "client_id": CLIENT,
                                             "number": NUM, "text": text})


def _opt_in(w: World, eid: str, captured) -> dict:
    return w.fd.record_event("hub", {"event_id": eid, "kind": "opt_in", "client_id": CLIENT, "number": NUM,
                                     "consent": "express_written", "source": "web_form", "occurred_at": captured})


def _consents(w: World) -> list:
    return [r["data"] for r in w.fd.log.records() if r["kind"] == "consent"]


# =================================================================== H-1: a STOP after everything received before it
@pytest.mark.parametrize("step_back", [61, 600, 3600, 86400])
def test_a_stop_after_a_clock_step_back_still_outranks_an_opt_in_received_before_it(tmp_path, step_back):
    """clock_back.py: opt-in captured and received now; the clock steps back; the person texts STOP."""
    w = World(tmp_path, DedupingProvider())
    _opt_in(w, "in-1", w.clock.now())
    w.clock.advance(-step_back)
    r = _stop(w, "stop-1")
    assert r["informational_send_now"]["decision"] == "block"
    assert _send(w).result == "not_attempted"
    w.clock.advance(step_back + 30)
    assert _send(w).result == "not_attempted"
    assert w.provider.deliveries == []


@pytest.mark.parametrize("step_back", [600, 86400])
def test_the_stop_ordering_survives_a_restart_after_the_step_back(tmp_path, step_back):
    w = World(tmp_path, DedupingProvider())
    _opt_in(w, "in-1", w.clock.now())
    w.start()                                                   # the watermark is rebuilt from the log
    w.clock.advance(-step_back)
    _stop(w, "stop-1")
    w.start()
    assert _send(w).result == "not_attempted"
    w.clock.advance(step_back + 30)                             # wall time moves on again
    assert _send(w).result == "not_attempted" and w.provider.deliveries == []


def test_a_late_delivered_opt_in_never_outranks_a_stop_received_after_its_capture(tmp_path):
    w = World(tmp_path, DedupingProvider())
    captured = w.clock.now() - timedelta(seconds=1)
    _stop(w, "stop-1")
    w.clock.advance(120)
    _opt_in(w, "in-late", captured)                             # captured before the STOP, delivered after it
    assert _send(w).result == "not_attempted"


def test_a_late_delivered_opt_in_after_a_step_back_never_outranks_the_stop(tmp_path):
    w = World(tmp_path, DedupingProvider())
    captured = w.clock.now() - timedelta(seconds=1)
    w.clock.advance(300)
    _stop(w, "stop-1")
    w.clock.advance(-200)                                       # the clock steps back before the late delivery
    _opt_in(w, "in-late", captured)
    assert _send(w).result == "not_attempted"


def test_new_written_consent_after_a_stop_still_restores(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _stop(w, "stop-1")
    w.clock.advance(300)
    _opt_in(w, "in-new", w.clock.now() - timedelta(seconds=1))
    w.clock.advance(5)
    assert _send(w).result == "sent"


@pytest.mark.parametrize("seed", range(8))
def test_randomised_every_stop_is_ordered_after_every_event_received_before_it(tmp_path, seed):
    """Property, across random clock steps (back up to a day, forward up to 10 minutes) and random event mixes: each
    STOP's time is later than the time of every event on file before it (an opt-in's capture-based time included),
    and a send right after a STOP never goes."""
    rnd = random.Random(seed)
    w = World(tmp_path, DedupingProvider())
    for step in range(60):
        w.clock.advance(rnd.choice((-86400, -3600, -600, -61, -1, 0, 1, 30, 600)))
        if rnd.random() < 0.5:
            try:
                _opt_in(w, f"in-{step}", w.clock.now() - timedelta(seconds=rnd.randint(0, 120)))
            except FrontDeskError as e:
                assert e.code == "FD_CONSENT_IN_FUTURE"
            continue
        before = _consents(w)
        _stop(w, f"stop-{step}")
        stop = _consents(w)[-1]["event"]
        assert all(stop["t"] > d["event"]["t"] for d in before if d["event"]["kind"] == "opt_in"), (seed, step)
        assert all(stop["t"] >= d["event"]["t"] for d in before), (seed, step)
        assert _send(w).result == "not_attempted", (seed, step)
    assert w.provider.deliveries == []


# =================================================================== oversized STOP: filed, or refused with a code
def test_the_route_text_cap_is_the_front_desks_own():
    body = {"event_id": "e-1", "kind": "inbound_sms", "client_id": CLIENT, "number": NUM}
    frontdesk_routes.ConsentEvent.model_validate(dict(body, text="x" * frontdesk.MAX_TEXT_CHARS))
    with pytest.raises(Exception):
        frontdesk_routes.ConsentEvent.model_validate(dict(body, text="x" * (frontdesk.MAX_TEXT_CHARS + 1)))


def test_a_stop_at_the_text_cap_in_the_widest_characters_is_filed_and_survives_a_restart(tmp_path):
    """big_stop.py: 'STOP ' plus astral characters (12 bytes each in the log's ASCII JSON) up to the cap."""
    w = World(tmp_path, DedupingProvider())
    text = "STOP " + "\U0001F600" * (frontdesk.MAX_TEXT_CHARS - 5)
    eid = "e" * 128
    r = _stop(w, eid, text)
    assert r["duplicate"] is False
    out = _stop(w, eid, text[:-1] + "\U0001F601")                # the same id, another STOP: the derived-id path
    assert out["record_id"].startswith(eid + "#conflict-")
    w.start()
    assert _send(w).result == "not_attempted" and w.provider.deliveries == []
    assert len(frontdesk_store.canonical(w.fd.log.records()[-1])) <= frontdesk_store.MAX_LINE_BYTES


def test_a_text_over_the_cap_is_refused_with_a_code_quarantined_and_marked(tmp_path):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        _stop(w, "too-big", "STOP " + "x" * frontdesk.MAX_TEXT_CHARS)
    assert (e.value.status, e.value.code) == (422, "FD_EVENT_TOO_LARGE")
    assert [r for r in w.fd.log.records() if r["kind"] == "quarantine"]
    assert w.fd.status()["opt_outs_unfiled"] == 1 and _send(w).result == "not_attempted"


def test_a_record_the_log_refuses_as_too_large_is_a_coded_refusal_never_a_bare_value_error(tmp_path, monkeypatch):
    w = World(tmp_path, DedupingProvider())
    real = w.fd.log.append

    def refuse(kind, rid, at, data):
        if kind == "consent":
            raise ValueError("record too large")
        return real(kind, rid, at, data)
    monkeypatch.setattr(w.fd.log, "append", refuse)
    with pytest.raises(FrontDeskError) as e:
        _stop(w, "s-1")
    assert (e.value.status, e.value.code) == (422, "FD_EVENT_TOO_LARGE")
    assert w.fd.opt_out_arriving(CLIENT, NUM) and _send(w).result == "not_attempted"


# =================================================================== line 364: a blocked send is not a text
def test_a_blocked_send_never_counts_as_a_text(tmp_path):
    """line364.py K1: a marketing send blocked for no written consent, then a missed call 60 s later: sent."""
    w = World(tmp_path, DedupingProvider())
    s = w.fd.send(CLIENT, NUM, "marketing", "promo", "m-1", FROM, "promo")
    assert s.decision == "block"
    w.clock.advance(60)
    tb = w.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="mc-1"),
                          w.cd.config(CLIENT))
    assert tb["action"] == "sent" and len(w.provider.deliveries) == 1


# =================================================================== the two caps, at their stated values
def test_the_text_cap_is_ten_thousand_characters_at_the_boundary(tmp_path):
    """Contract value: 10000 characters accepted, 10001 refused (in-process; the route reads the same constant)."""
    w = World(tmp_path, DedupingProvider())
    assert _stop(w, "at-cap", "STOP " + "x" * (10_000 - 5))["duplicate"] is False
    with pytest.raises(FrontDeskError) as e:
        _stop(w, "over-cap", "STOP " + "x" * (10_001 - 5))
    assert e.value.code == "FD_EVENT_TOO_LARGE"


def _record_of_line_length(n: int) -> dict:
    """data whose stored line (canonical JSON of the whole record, first record of a fresh log) is n bytes."""
    probe = frontdesk_store.FrontDeskLog(None)
    base = len(frontdesk_store.canonical(probe.append("k", "r", 0, {"p": ""}).record))
    return {"p": "x" * (n - base)}


def test_the_log_line_cap_is_160_kib_at_the_boundary():
    cap = 160 * 1024
    assert frontdesk_store.FrontDeskLog(None).append("k", "r", 0, _record_of_line_length(cap)).duplicate is False
    with pytest.raises(ValueError):
        frontdesk_store.FrontDeskLog(None).append("k", "r", 0, _record_of_line_length(cap + 1))
