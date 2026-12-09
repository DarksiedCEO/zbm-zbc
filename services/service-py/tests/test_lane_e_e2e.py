"""Lane E (RR-F1b) tester end-to-end: the real ASGI app (api.create_app behind api._wrap) -> POST
/svc/v1/calls/voice-decision (caller voice_gateway) -> service -> voice brain -> call summarizer -> owner alert on the
alert port. Independent of the builder's tests: the tester's held-out corpus, its own request builder, and the
fail-closed cases the kill condition cares about (a real emergency that reaches nobody).
"""

from __future__ import annotations

import pytest

from helpers import Harness, RecordingAlerts, rid
from ports import Ports
from test_lane_e_corpus import emergency_calls, make_call, routine_calls

PATH = "/svc/v1/calls/voice-decision"
PAGE = {"VOICE_EMERGENCY", "VOICE_POSSIBLE_EMERGENCY"}
URGENT = PAGE | {"VOICE_CHECK_NOW"}


def request(lines, lang="en", caller_id="+12135550150", call_id="lane-e-e2e", request_id=None) -> dict:
    """A gateway request: the brain call and a transcript with the same caller turns (agent opening first)."""
    c = make_call(lines, lang=lang, call_id=call_id)
    c["caller_id"] = caller_id
    turns = [{"speaker": "agent", "confidence": 1, "text": "Thanks for calling. This call may be recorded."}]
    turns += [{"speaker": "caller", "confidence": 1, "text": t["text"]} for t in c["turns"]]
    return {"request_id": request_id or rid(), "brand": "zbm", "call": c,
            "transcript": {"transcript_id": "tr-" + call_id, "turns": turns}}


@pytest.fixture
def wired(tmp_path):
    ports = Ports.default()
    alerts = ports.alerts = RecordingAlerts()
    return Harness(tmp_path, ports=ports), alerts


def post(h, body):
    return h.post(PATH, body, caller="voice_gateway")


def test_e2e_heldout_every_emergency_reaches_the_owner(wired):
    h, alerts = wired
    misses, refused = [], []
    calls = emergency_calls()
    for i, (cid, lang, lines) in enumerate(calls):
        before = len(alerts.sent)
        r = post(h, request(lines, lang=lang, call_id=f"e{i}"))
        if r.status_code != 201:
            refused.append((cid, r.status_code))
            continue
        codes = {a.code for a in alerts.sent[before:]}
        if not codes & PAGE:
            misses.append((cid, lines, r.json()["route"], sorted(codes)))
    print(f"\nLANE-E E2E emergencies={len(calls)} no_page_alert={len(misses)} refused={len(refused)}")
    for m in misses[:20]:
        print("  E2E MISS:", m)
    assert refused == []
    assert misses == []


def test_e2e_heldout_routine_urgent_share_is_reported(wired):
    h, alerts = wired
    total = urgent = paged = 0
    refused = []
    for i, (cid, lang, lines, _shape) in enumerate(routine_calls()):
        before = len(alerts.sent)
        r = post(h, request(lines, lang=lang, call_id=f"r{i}"))
        if r.status_code != 201:
            refused.append((cid, r.status_code))
            continue
        total += 1
        codes = {a.code for a in alerts.sent[before:]}
        urgent += bool(codes & URGENT)
        paged += bool(codes & PAGE)
    print(f"\nLANE-E E2E routine={total} paged={paged} urgent_incl_check_now={urgent}")
    assert refused == []


RAMBLE = ("So my husband came back from his walk and sat down and said he felt kind of off and I asked if he "
          "wanted water and ") * 22 + "now he is not breathing."


def test_e2e_a_long_emergency_monologue_still_reaches_the_owner(wired):
    """A frightened caller's one long turn (over the 2,000-character bound) that ends in danger. Refusing the request
    pages nobody: the kill condition. A no-content page (VOICE_UNREADABLE_CALL, builder round 3) counts."""
    h, alerts = wired
    assert len(RAMBLE) > 2000
    r = post(h, request([RAMBLE]))
    codes = {a.code for a in alerts.sent}
    assert codes & (PAGE | {"VOICE_UNREADABLE_CALL"}), (r.status_code, r.text[:200], codes)


def test_e2e_a_refused_emergency_call_still_gives_the_owner_a_way_to_call_back(wired):
    """LE-4b: the refused call's page carries no ticket, so the caller ID (valid, structured, not caller words) never
    reaches Andre's queue and the owner cannot call the caller back."""
    h, alerts = wired
    r = h.ok(post(h, request([RAMBLE], caller_id="+12135550150")), 201)
    assert r["ticket_id"] is not None, r


def test_e2e_a_blocked_caller_id_emergency_still_pages(wired):
    h, alerts = wired
    r = post(h, request(["My dad collapsed and he isn't breathing."], caller_id=None))
    assert r.status_code == 201, r.text
    assert {a.code for a in alerts.sent} & PAGE


def test_e2e_a_spanish_hedge_pages(wired):
    h, alerts = wired
    r = post(h, request(["Mi esposo está actuando raro.", "No, puede ser."], lang="es"))
    assert r.status_code == 201, r.text
    assert {a.code for a in alerts.sent} & PAGE


def test_e2e_a_replayed_request_pages_once_and_a_new_request_pages_again(wired):
    h, alerts = wired
    body = request(["There's smoke coming out of the outlet."], request_id="lane-e-replay-1")
    assert post(h, body).status_code == 201
    assert post(h, body).status_code in (200, 201)
    assert [a.code for a in alerts.sent].count("VOICE_EMERGENCY") == 1
    body2 = request(["There's smoke coming out of the outlet."], request_id="lane-e-replay-2")
    assert post(h, body2).status_code == 201
    assert [a.code for a in alerts.sent].count("VOICE_EMERGENCY") == 2


def test_e2e_the_ledger_being_down_does_not_swallow_a_page(wired):
    """An emergency page must not depend on the evidence ledger being up. Either the alert goes out, or the request
    fails loudly (5xx) so the gateway retries; a 2xx with no alert is the kill condition."""
    h, alerts = wired
    h.ledger.fail = True
    r = post(h, request(["My son is not breathing!"]))
    sent = {a.code for a in alerts.sent} & PAGE
    print(f"\nLANE-E E2E ledger down: status={r.status_code} paged={bool(sent)}")
    assert sent or r.status_code >= 500, (r.status_code, r.text[:200])


@pytest.mark.parametrize("caller", (None, "hub", "dashboard"))
def test_e2e_only_the_voice_gateway_may_post(wired, caller):
    h, alerts = wired
    r = h.post(PATH, request(["My son is not breathing!"]), caller=caller)
    assert r.status_code in (401, 403), r.status_code
    assert alerts.sent == []


def test_e2e_the_response_and_alert_carry_no_caller_words_or_number(wired):
    h, alerts = wired
    r = post(h, request(["My name is Ana Reyes and my son is not breathing, 213 555 0142."]))
    text = r.text
    # full number forms only: a short digit run can match inside a random hex digest (LE-C1's flake class)
    forms = ("Ana Reyes", "213 555 0142", "2135550142", "+12135550142", "not breathing")
    assert not [f for f in forms if f in text], text
    for a in alerts.sent:
        assert not [f for f in forms if f in repr(a)]


def test_e2e_check_now_reaches_the_owner_when_the_brain_lets_a_call_go_on(wired):
    """Defence in depth: the caller's words carry a warning the summarizer hears but the brain's cut lets the call go
    on (a closer). The owner still gets an urgent alert."""
    h, alerts = wired
    lines = ["Do you take Delta Dental?", "No, I'm fine.", "I'd like to leave a message, my neighbor has a gun."]
    r = post(h, request(lines))
    assert r.status_code == 201, r.text
    assert {a.code for a in alerts.sent} & URGENT
