"""K6 (red team P6, P42): an activation request that another request has overtaken never turns the newer REFUSE into an
ALLOW, for any caller, however its first try ended and however long ago it was."""

from __future__ import annotations

import hashlib
import itertools
import json

import pytest

from fakes import FakeLedgerClient
from helpers import Harness, passing_ports
from test_audit_desk_activation import ASK, ask, attest, facts, harness, read
from test_service_area_gate import MSA

CLIENT = "acme-1"
WRONG = [{**MSA, "doc_id": "sow"}]                                              # facts that are always refused


def rule(h, request_id, client=CLIENT, code=200, **over):
    """Onboarding's own way to the same gate: it names the search itself."""
    newest = max(h.svc.attestations.values(), key=lambda a: a["recorded_at"])["attestation_id"]
    f = facts(sanctions_attestation_id=newest, **over)
    r = h.post("/compliance/v1/rule", {"request_id": request_id, "subject_id": client, "lane": "client", "facts": f},
               caller="onboarding")
    assert r.status_code == code, r.text
    return r.json()


def current(h):
    return h.svc.activation_status(CLIENT)["decision"]


def cut_off(h, event_type, **body):
    """A first try that got as far as the ledger and no further."""
    h.ledger.fail_on_type = event_type
    assert h.post(ASK, body, caller="audit_desk").status_code == 503
    h.ledger.fail_on_type = None


@pytest.mark.parametrize("stopped_at", ["local_log_appended", "activation_ruling"])
@pytest.mark.parametrize("searched_first", [True, False])
def test_a_request_whose_first_try_was_cut_off_is_older_than_what_was_ruled_since(stopped_at, searched_first):
    """The ledger answers 409 to the second try when the state has moved, and 200 when it has not."""
    h = harness()
    if searched_first:
        attest(h, CLIENT)
    cut_off(h, stopped_at, request_id="r1", client_id=CLIENT, facts=facts())
    h.clock.advance(minutes=20)
    assert ask(h, request_id="r2", legal_documents=WRONG)["allowed"] is False
    if not searched_first:
        attest(h, CLIENT)
    for _ in range(3):
        out = ask(h, request_id="r1")
        assert (out["allowed"], out["superseded"], read(h)["decision"]) == (False, True, "REFUSE")
        h.clock.advance(minutes=20)
    assert ask(h, request_id="r3")["allowed"] is True and read(h)["decision"] == "ALLOW"


def test_the_cut_off_ruling_alone_is_trace_enough():
    h = harness()
    attest(h, CLIENT)
    cut_off(h, "local_log_appended", request_id="r1", client_id=CLIENT, facts=facts())
    h.ledger.events = [e for e in h.ledger.events if not e["event_type"].startswith("crossing_")]
    assert ask(h, request_id="r2", legal_documents=WRONG)["allowed"] is False
    out = ask(h, request_id="r1")
    assert out["superseded"] is True and read(h)["decision"] == "REFUSE"
    sent = hashlib.sha256(json.dumps(facts(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert (out["request_id"], out["facts_sha256"]) == ("r1", sent)              # of what was asked, not of what was filled in


def test_a_cut_off_request_stays_the_older_one_whatever_is_ruled_on_it_later():
    h = harness()
    attest(h, CLIENT)
    cut_off(h, "local_log_appended", request_id="r1", client_id=CLIENT, facts=facts())
    assert ask(h, request_id="r2", legal_documents=WRONG)["allowed"] is False
    assert ask(h, request_id="r1")["allowed"] is False
    h.svc.attestations.clear()                                                  # the search no longer counts
    assert ask(h, request_id="r1")["allowed"] is False
    attest(h, CLIENT)
    assert ask(h, request_id="r1")["allowed"] is False and read(h)["decision"] == "REFUSE"


def test_a_cut_off_first_try_counts_when_nothing_else_was_ruled():
    h = harness()
    attest(h, CLIENT)
    cut_off(h, "local_log_appended", request_id="r1", client_id=CLIENT, facts=facts())
    out = ask(h, request_id="r1")
    assert out["allowed"] is True and out["superseded"] is False and read(h)["decision"] == "ALLOW"


def test_the_red_teams_order():
    """old_ruling.py: refused by the ledger first, allowed, a newer refusal, and the old request a third time."""
    h = harness()
    cut_off(h, "local_log_appended", request_id="r1", client_id=CLIENT, facts=facts())
    attest(h, CLIENT)
    assert ask(h, request_id="r1")["allowed"] is True
    h.clock.advance(minutes=20)
    assert ask(h, request_id="r2", legal_documents=WRONG)["allowed"] is False
    attest(h, CLIENT)
    out = ask(h, request_id="r1")
    assert out["allowed"] is False and out["superseded"] is True and read(h)["decision"] == "REFUSE"


def yes_then_overtaken(h):
    attest(h, CLIENT)
    first = rule(h, "o1")
    assert first["allowed"] is True and first["superseded"] is False
    assert ask(h, request_id="r2", legal_documents=WRONG)["allowed"] is False


def test_the_same_yes_asked_again_after_a_newer_no_reads_no():
    h = harness()
    yes_then_overtaken(h)
    out = rule(h, "o1")
    assert out["allowed"] is False and out["superseded"] is True
    assert [u["code"] for u in out["unmet"]] == ["request_superseded"]
    assert len(out["unmet_lines"]) == 1 and "request_superseded" in out["unmet_lines"][0]
    assert current(h) == "REFUSE"


def judged(h, outcome, request_id):
    """onboarding asks; the control C-11 decides the outcome without changing the request."""
    state = h.svc.control_state["C-11"]
    was = dict(state)
    if outcome == "no":
        state["last_result"] = "fail"
    try:
        return rule(h, request_id)
    finally:
        h.svc.control_state["C-11"] = was


def test_an_old_no_counts_and_the_yes_after_it_does_not():
    h = harness()
    attest(h, CLIENT)
    assert judged(h, "yes", "o1")["allowed"] and judged(h, "yes", "o2")["allowed"]
    assert judged(h, "no", "o1")["allowed"] is False and current(h) == "REFUSE"  # an old no still counts
    stored = len(h.svc.rulings)
    out = judged(h, "yes", "o1")
    assert out["allowed"] is False and out["superseded"] is True and current(h) == "REFUSE"
    assert len(h.svc.rulings) == stored + 1 and h.svc.rulings[out["ruling_id"]]["superseded"] is True
    got = h.get(f"/compliance/v1/rulings/{out['ruling_id']}", caller="onboarding").json()
    assert got["allowed"] is False and got["superseded"] is True
    assert judged(h, "yes", "o2")["allowed"] is False                           # o1's no came after o2 was asked
    assert judged(h, "yes", "o3")["allowed"] is True and current(h) == "ALLOW"


def test_the_last_ruling_that_counted_overtakes_all_the_others():
    h = harness()
    attest(h, CLIENT)
    for who in ("o1", "o2", "o3"):
        assert judged(h, "yes", who)["allowed"] is True
    assert judged(h, "no", "o1")["allowed"] is False
    assert judged(h, "yes", "o3")["allowed"] is False and current(h) == "REFUSE"


def test_every_order_of_two_requests():
    """After a no, only that request itself or a new one may say yes, and the request only if no other was ruled on."""
    h = harness()
    attest(h, CLIENT)
    for steps in itertools.product([("o1", "yes"), ("o1", "no"), ("o2", "yes"), ("o2", "no")], repeat=4):
        if steps[0][0] != "o1":                                                 # the same story with the names swapped
            continue
        for store in (h.svc.rulings, h.svc.requests, h.svc.latest_activation, h.svc.activation_turns, h.svc.idem):
            store.clear()
        h.svc.recorder.client = FakeLedgerClient()
        first, counted, now, last = {}, [], "REFUSE", {}
        for n, (who, outcome) in enumerate(steps, 1):
            old = who in first and any(o != who and at > first[who] for o, at in counted)
            changed = last.get(who) != outcome
            first.setdefault(who, n)
            out = judged(h, outcome, who)
            if changed and (outcome == "no" or not old):
                counted.append((who, n))
                now = "ALLOW" if outcome == "yes" else "REFUSE"
            last[who] = outcome
            assert current(h) == now, (steps, n)
            assert out["allowed"] is (outcome == "yes" and now == "ALLOW"), (steps, n)


def test_the_same_id_for_another_client_is_refused_also_after_eviction():
    h = harness()
    attest(h, CLIENT)
    attest(h, "globex-2")
    ask(h, request_id="r1")
    rule(h, "o1")
    for _ in range(2):
        ask(h, client="globex-2", request_id="r1", code=409)
        rule(h, "o1", client="globex-2", code=409)
        h.svc.idem.clear()
    r = h.post("/compliance/v1/jurisdictions/resolve", {"request_id": "o1", "declared_country": "US"}, caller="onboarding")
    assert r.status_code in (409, 422)
    assert ("client", "globex-2") not in h.svc.latest_activation


def test_an_old_request_of_onboarding_is_still_refused_after_15_minutes_once_evicted():
    h = harness()
    yes_then_overtaken(h)
    h.clock.advance(minutes=20)
    h.svc.idem.clear()
    rule(h, "o1", code=409)
    assert current(h) == "REFUSE"


def test_a_restart_remembers_all_of_it(tmp_path):
    clock = harness().clock
    h = Harness(data_dir=str(tmp_path / "d"), clock=clock, ports=passing_ports(clock))
    h.approve_seed()
    h.run_controls()
    attest(h, CLIENT)
    judged(h, "yes", "o1")
    judged(h, "no", "o2")
    judged(h, "no", "o1")
    sup = judged(h, "yes", "o1")
    state = (h.svc.requests, h.svc.latest_activation, h.svc.activation_turns)
    again = Harness(data_dir=str(tmp_path / "d"), ledger=h.ledger, clock=h.clock)
    assert (again.svc.requests, again.svc.latest_activation, again.svc.activation_turns) == state
    assert again.svc.rulings[sup["ruling_id"]]["superseded"] is True and current(again) == "REFUSE"


def test_a_line_from_before_the_new_fields_reads_as_before():
    h = harness()
    attest(h, CLIENT)
    ask(h, request_id="r1")
    r = dict(next(iter(h.svc.rulings.values())))
    for k in ("superseded", "first_try_lost", "request_sha256", "first_used_at"):
        r.pop(k)
    for store in (h.svc.rulings, h.svc.requests, h.svc.latest_activation, h.svc.activation_turns, h.svc.idem):
        store.clear()
    h.svc._apply("ruling", r)
    assert current(h) == "ALLOW" and h.svc.ruling_view(r)["superseded"] is False
    ask(h, client="globex-2", request_id="r1", code=409)
    assert ask(h, request_id="r1")["allowed"] is True


def test_the_ledger_client_tells_a_new_event_from_one_it_held():
    import httpx
    from ledger import HttpLedgerClient, Recorder
    for status, held in ((201, False), (200, True)):
        client = HttpLedgerClient("http://ledger.test", "t", transport=httpx.MockTransport(
            lambda q, s=status: httpx.Response(s, json={})))
        rec = Recorder(client)
        rec.record("cmp-a-1", "x", "a", "s", {}, "s")
        assert rec.held is held
