"""Lane F round 7 rules (written before the fix), from the red team on fe72737:
- ids: the ``tb-`` send-id / idempotency-key space belongs to the text-back alone; a repeated send id counts as a
  delivery only for the same client and number; a missed-call id re-delivered with another caller is refused and
  recorded (fd6_matrix.py ids a, b, c).
- blackout: a legacy ``send_failed`` record in a transfer's slot is settled, not owed forever (legacy_send_failed.py).
- latency: a STOP never waits on a whole transfer tick; a STOP that is arriving fences every send to the number; a
  STOP that cannot be filed fails closed.
- the contract's bound on threads left by a hung adapter is pinned.
Fake numbers only; no network."""

from __future__ import annotations

import threading
import time

import pytest

from frontdesk import FrontDesk, FrontDeskError, consent_key
from frontdesk_fakes import DedupingProvider, SimulatedCrash, wait_until
from test_frontdesk_lane_f_send_contract import CLIENT, FROM, NUM, VClock, World, caller

NUM2 = "+13105550147"


def _deliveries_to(provider, num: str) -> list:
    return [m for m in provider.deliveries if m.to == num]


def _missed(w: World, mcid: str, num: str = NUM) -> dict:
    return w.fd.missed_call("voice_gateway", dict(caller(), caller_id=num, client_id=CLIENT, missed_call_id=mcid),
                            w.cd.config(CLIENT))


def _kinds(fd, kind: str) -> list:
    return [r["data"] for r in fd.log.records() if r["kind"] == kind]


# ------------------------------------------------------------------- ids (a): the tb- send-id space is reserved
@pytest.mark.parametrize("send_id", ["tb-mc-9-1", "tb-", "tb-anything"])
def test_a_direct_send_may_not_use_the_text_back_send_id_space(tmp_path, send_id):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        w.fd.send(CLIENT, NUM2, "informational", "other", send_id, FROM, "other_dept")
    assert (e.value.status, e.value.code) == (422, "FD_ID_RESERVED")
    assert _kinds(w.fd, "send_decision") == [] and w.provider.deliveries == []


def test_ids_a_the_missed_caller_gets_their_text_back_after_a_refused_tb_send_id(tmp_path):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError):
        w.fd.send(CLIENT, NUM2, "informational", "promo", "tb-mc-9-1", FROM, "other_dept")
    out = _missed(w, "mc-9")
    assert out["action"] == "sent" and out["send"]["result"] == "sent"
    assert len(_deliveries_to(w.provider, NUM)) == 1


# ------------------------------------------------------------------- ids (b): the tb- key space is reserved
@pytest.mark.parametrize("key", ["tb-mc-8", "tb-x-1"])
def test_a_direct_send_may_not_use_the_text_back_key_space(tmp_path, key):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        w.fd.send(CLIENT, NUM2, "informational", "other", "d-1", FROM, "other_dept", idempotency_key=key)
    assert (e.value.status, e.value.code) == (422, "FD_ID_RESERVED")
    assert _kinds(w.fd, "send_decision") == [] and w.provider.submits == []


def test_ids_b_a_direct_send_id_equal_to_a_text_back_key_never_absorbs_the_text_back(tmp_path):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError):
        w.fd.send(CLIENT, NUM2, "informational", "other", "tb-mc-8", FROM, "other_dept")
    out = _missed(w, "mc-8")
    assert out["action"] == "sent"
    assert len(_deliveries_to(w.provider, NUM)) == 1


def test_a_direct_send_outside_the_reserved_space_still_sends(tmp_path):
    w = World(tmp_path, DedupingProvider())
    for sid in ("t-b-1", "xtb-1", "TB-1", "tbx-1"):
        assert w.fd.send(CLIENT, NUM, "informational", "hi", sid, FROM, "p").decision in ("allow", "block")
    assert w.fd.send(CLIENT, NUM2, "informational", "hi", "ok-1", FROM, "p").result == "sent"


# ------------------------------------------------------------------- a repeated send id: same client and number only
def test_a_send_id_repeated_for_another_number_is_refused_never_a_duplicate_sent(tmp_path):
    w = World(tmp_path, DedupingProvider())
    assert w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p").result == "sent"
    again = w.fd.send(CLIENT, NUM2, "informational", "hi", "d-1", FROM, "p")
    assert (again.decision, again.reason, again.result) == ("block", "send_id_reused", "id_conflict")
    same = w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p")
    assert same.result == "duplicate:sent"                               # the same number: still its duplicate
    assert len(w.provider.deliveries) == 1


def test_a_send_id_repeated_for_another_client_is_refused(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p")
    again = w.fd.send("client-b", NUM, "informational", "hi", "d-1", FROM, "p")
    assert again.result == "id_conflict"


# ------------------------------------------------------------------- ids (c): re-delivery with another caller
def _crash_at_s5(w: World, mcid: str) -> None:
    real = w.fd._send_deliver

    def deliver_then_die(h):
        real(h)
        raise SimulatedCrash("S5")
    w.fd._send_deliver = deliver_then_die
    with pytest.raises(SimulatedCrash):
        _missed(w, mcid)
    w.start()                                                            # restart over the same data directory


def test_ids_c_a_missed_call_redelivered_with_another_caller_is_refused_and_recorded(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _crash_at_s5(w, "mc-1")
    assert _kinds(w.fd, "textback") == []                                # the crash left no text-back record
    with pytest.raises(FrontDeskError) as e:
        _missed(w, "mc-1", NUM2)
    assert (e.value.status, e.value.code) == (409, "FD_TEXTBACK_ID_TAKEN")
    assert _deliveries_to(w.provider, NUM2) == []
    [c] = _kinds(w.fd, "textback_conflict")
    assert c["missed_call_id"] == "mc-1" and NUM2 not in str(c)          # recorded by hash, never the raw number
    assert _kinds(w.fd, "textback") == []                                # nothing recorded as sent for NUM2
    assert w.fd.status()["textback_conflicts"] == 1
    # the same caller re-delivered: its recorded "sent" is read back (one delivery, never twice)
    out = _missed(w, "mc-1", NUM)
    assert out["action"] == "sent" and out["send"]["result"] == "duplicate:sent"
    assert len(w.provider.deliveries) == 1
    w.start()
    assert w.fd.status()["textback_conflicts"] == 1                      # durable


def test_a_missed_call_redelivered_with_another_caller_after_its_record_is_refused(tmp_path):
    w = World(tmp_path, DedupingProvider())
    assert _missed(w, "mc-1")["action"] == "sent"
    for _ in range(2):                                                   # recorded once, refused every time
        with pytest.raises(FrontDeskError) as e:
            _missed(w, "mc-1", NUM2)
        assert e.value.code == "FD_TEXTBACK_ID_TAKEN"
    assert len(_kinds(w.fd, "textback_conflict")) == 1
    assert _missed(w, "mc-1")["duplicate"] is True                       # the same caller: the record, as before
    assert len(w.provider.deliveries) == 1


def test_a_redelivery_with_an_unreadable_caller_for_a_sent_text_back_is_refused(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _missed(w, "mc-1")
    with pytest.raises(FrontDeskError) as e:
        _missed(w, "mc-1", "not a number")
    assert e.value.code == "FD_TEXTBACK_ID_TAKEN"


def test_a_textback_counts_duplicate_sent_only_for_its_own_number(tmp_path, monkeypatch):
    """Belt and braces (planted bug check): even if the send path answered duplicate:sent for another number, the
    text-back does not record it as sent."""
    w = World(tmp_path, DedupingProvider())
    w.fd.send(CLIENT, NUM2, "informational", "x", "d-9", FROM, "p")
    from frontdesk import SendResult
    monkeypatch.setattr(w.fd, "_send_decide", lambda *a, **k: SendResult("d-9", "allow", None, "duplicate:sent"))
    out = _missed(w, "mc-3")
    assert out["action"] != "sent"


# ------------------------------------------------------------------- blackout: legacy send_failed slot is settled
def _legacy_failed_slot(w: World, case_id: str) -> None:
    """A gateway text-back that took a transfer's slot and FAILED at the provider, as the a0fda92 code wrote it (no
    owner key)."""
    w.fd._append("textback", f"xfer-{case_id}#1", {
        "missed_call_id": f"xfer-{case_id}", "client_id": CLIENT, "number": "+13105550152", "attempt": 1, "t": 1,
        "action": "send_failed", "reason": "failed", "call": {"caller_id": "+13105550152"},
        "send": {"send_id": f"tb-xfer-{case_id}-1", "decision": "allow", "reason": None, "result": "failed"}})


@pytest.mark.parametrize("restart", [False, True])
def test_a_fallback_whose_slot_holds_a_legacy_send_failed_is_settled_once(tmp_path, restart):
    w = World(tmp_path, DedupingProvider())
    _legacy_failed_slot(w, "c1")
    w.prepare("fallback")
    if restart:
        w.start()
    first = w.cd.transfer_tick()
    assert first["errors"] == [{"case_id": "c1", "step": "text_back", "code": "FD_TEXTBACK_ID_TAKEN"}]
    assert first["settled"] == ["c1"]
    for _ in range(5):
        w.clock.advance(61)
        later = w.cd.transfer_tick()
        assert later["errors"] == [] and "settled" not in later
    assert w.cd._fallback_due == set() and w.provider.deliveries == []
    [s] = _kinds(w.fd, "fallback_settled")
    assert (s["case_id"], s["reason"]) == ("c1", "FD_TEXTBACK_ID_TAKEN")
    assert w.cd._view("c1", False)["text_back_settled"] == "FD_TEXTBACK_ID_TAKEN"
    w.start()
    assert w.cd._fallback_due == set() and w.cd.transfer_tick()["errors"] == []
    assert w.fd.status()["fallbacks_settled"] == 1


def test_an_own_send_failed_fallback_is_still_retried_after_its_backoff(tmp_path):
    w = World(tmp_path, DedupingProvider(answer="failed"))
    w.prepare("fallback")
    w.cd.transfer_tick()
    assert w.cd._fallback_due == {"c1"}
    w.provider.answer = "sent"
    w.clock.advance(31)
    out = w.cd.transfer_tick()
    assert out["text_backs"] == ["c1"] and _kinds(w.fd, "fallback_settled") == []
    assert len(w.provider.deliveries) == 1


# ------------------------------------------------------------------- latency: STOP vs a 400-transfer tick
def test_a_stop_never_waits_on_a_whole_transfer_tick(tmp_path):
    w = World(tmp_path, DedupingProvider())
    for i in range(400):
        w.cd.transfer_start("voice_gateway", dict(caller(), caller_id=NUM2, case_id=f"k{i}", client_id=CLIENT))
    w.clock.advance(21)
    real, outcomes = w.fd.log.append, []

    def slow_append(kind, rid, at, data):                                # an fsync of 5 ms per outcome
        if kind == "transfer_outcome":
            outcomes.append(rid)
            time.sleep(0.005)
        return real(kind, rid, at, data)
    w.fd.log.append = slow_append
    tick = threading.Thread(target=w.cd.transfer_tick, daemon=True)
    tick.start()
    wait_until(lambda: len(outcomes) >= 5, what="the tick is ending transfers")
    t0 = time.monotonic()
    w.event("stop-1", "STOP")
    waited = time.monotonic() - t0
    in_tick = len(outcomes) < 400
    tick.join(30)
    assert in_tick, "the STOP was filed after the tick had finished: nothing measured"
    assert waited < 0.25, f"STOP waited {waited:.3f} s on the transfer tick"
    assert w.fd.blocked(CLIENT, NUM)
    assert len(_kinds(w.fd, "transfer_outcome")) == 400


def test_the_tick_still_ends_each_late_transfer_once_under_one_clock_rule(tmp_path):
    w = World(tmp_path, DedupingProvider())
    for i in range(3):
        w.cd.transfer_start("voice_gateway", dict(caller(), case_id=f"k{i}", client_id=CLIENT))
    w.clock.advance(21)
    first = w.cd.transfer_tick()
    assert first["ended"] == 3 and w.cd.transfer_tick()["ended"] == 0
    assert len(_kinds(w.fd, "transfer_outcome")) == 3


def test_the_tick_skips_a_transfer_reported_between_its_scan_and_its_record(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.cd.transfer_start("voice_gateway", dict(caller(), case_id="k0", client_id=CLIENT))
    w.cd.transfer_start("voice_gateway", dict(caller(), case_id="k1", client_id=CLIENT))
    w.clock.advance(21)
    real = w.cd._record_outcome
    calls = []

    def record(case_id, *a):
        if not calls:                                                    # k1 is reported while k0 is recorded
            calls.append(case_id)
            w.cd.transfer_result("voice_gateway", "k1", {"behaviour": {}})
        return real(case_id, *a)
    w.cd._record_outcome = record
    out = w.cd.transfer_tick()
    assert out["case_ids"] == ["k0"]
    assert len(_kinds(w.fd, "transfer_outcome")) == 2


# ------------------------------------------------------------------- the opt-out-arriving mark
def test_no_send_passes_the_fence_while_a_stop_is_arriving(tmp_path):
    w = World(tmp_path, DedupingProvider())
    at_fence, go = threading.Event(), threading.Event()
    w.provider.hooks["S2"] = lambda: (at_fence.set(), go.wait(10))
    box = {}
    sender = threading.Thread(target=lambda: box.update(r=w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM,
                                                                    "p")), daemon=True)
    sender.start()
    assert at_fence.wait(10)
    hold, release = threading.Event(), threading.Event()

    def holder():                                                        # something long holds the number's lock
        with w.fd.key_lock(consent_key(CLIENT, NUM)):
            hold.set()
            release.wait(10)
    threading.Thread(target=holder, daemon=True).start()
    assert hold.wait(10)
    stop = threading.Thread(target=lambda: w.event("stop-1", "STOP"), daemon=True)
    stop.start()
    wait_until(lambda: w.fd.opt_out_arriving(CLIENT, NUM), what="the STOP is marked arriving")
    assert not [e for e in _kinds(w.fd, "consent") if e["event"]["kind"] == "inbound_sms"]    # not on file yet
    go.set()
    sender.join(10)
    assert box["r"].result == "withdrawn" and w.provider.deliveries == []
    release.set()
    stop.join(10)
    assert not w.fd.opt_out_arriving(CLIENT, NUM) and w.fd.blocked(CLIENT, NUM)


def test_the_final_check_refuses_while_a_stop_is_arriving(tmp_path):
    w = World(tmp_path, DedupingProvider())
    real = w.fd._send_deliver
    box = {}

    def deliver(h):                                                      # S1: decided allow, not yet dispatched
        with w.fd._arriving(consent_key(CLIENT, NUM)):
            box["r"] = real(h)
        return box["r"]
    w.fd._send_deliver = deliver
    r = w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p")
    assert r.result == "withdrawn" and w.provider.deliveries == []
    assert _kinds(w.fd, "send_dispatch") == []


def test_a_decision_made_while_a_stop_is_arriving_blocks(tmp_path):
    w = World(tmp_path, DedupingProvider())
    with w.fd._arriving(consent_key(CLIENT, NUM)):
        r = w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p")
        assert w.fd.blocked(CLIENT, NUM)
    assert (r.decision, r.reason, r.result) == ("block", "opt_out_arriving", "not_attempted")
    assert not w.fd.blocked(CLIENT, NUM)                                 # the mark is gone once the STOP is done
    assert w.fd.send(CLIENT, NUM2, "informational", "hi", "d-2", FROM, "p").result == "sent"   # other numbers free


@pytest.mark.parametrize("text", ["HELP", "ok thanks"])
def test_a_non_suppressive_event_never_sets_the_mark(tmp_path, text, monkeypatch):
    w = World(tmp_path, DedupingProvider())
    seen = []
    real = w.fd._store_event
    monkeypatch.setattr(w.fd, "_store_event", lambda *a: (seen.append(w.fd.opt_out_arriving(CLIENT, NUM)),
                                                          real(*a))[1])
    w.event("e-1", text)
    assert seen == [False]


@pytest.mark.parametrize("err", [FrontDeskError(503, "FD_STORE_CLOSED"), FrontDeskError(409, "FD_EVENT_ID_REUSED"),
                                 RuntimeError("boom")])
def test_a_stop_that_cannot_be_filed_fails_closed(tmp_path, monkeypatch, err):
    w = World(tmp_path, DedupingProvider())
    monkeypatch.setattr(w.fd, "_store_event", lambda *a: (_ for _ in ()).throw(err))
    with pytest.raises(type(err)):
        w.event("stop-1", "STOP")
    assert w.fd.opt_out_arriving(CLIENT, NUM) and w.fd.blocked(CLIENT, NUM)
    r = w.fd.send(CLIENT, NUM, "informational", "hi", "d-1", FROM, "p")
    assert r.result == "not_attempted" and w.provider.deliveries == []
    assert _missed(w, "mc-1")["action"] == "do_not_send"
    assert w.fd.status()["opt_outs_unfiled"] == 1
    monkeypatch.undo()
    w.event("stop-1", "STOP")                                            # the gateway retries; it is filed
    assert not w.fd.opt_out_arriving(CLIENT, NUM) and w.fd.status()["opt_outs_unfiled"] == 0
    assert w.fd.blocked(CLIENT, NUM)                                     # now blocked by the STOP on file


def test_a_failed_help_leaves_no_mark(tmp_path, monkeypatch):
    w = World(tmp_path, DedupingProvider())
    monkeypatch.setattr(w.fd, "_store_event", lambda *a: (_ for _ in ()).throw(FrontDeskError(503, "X")))
    with pytest.raises(FrontDeskError):
        w.event("e-1", "HELP")
    assert not w.fd.opt_out_arriving(CLIENT, NUM) and w.fd.status()["opt_outs_unfiled"] == 0


def test_the_mark_counts_overlapping_stops(tmp_path):
    w = World(tmp_path, DedupingProvider())
    with w.fd._arriving(consent_key(CLIENT, NUM)):
        with w.fd._arriving(consent_key(CLIENT, NUM)):
            pass
        assert w.fd.opt_out_arriving(CLIENT, NUM)
    assert not w.fd.opt_out_arriving(CLIENT, NUM)


# ------------------------------------------------------------------- contract section 4: hung adapter threads
def test_a_hung_adapter_leaves_one_thread_per_send_until_it_returns(tmp_path):
    class Hung(DedupingProvider):
        def __init__(self) -> None:
            super().__init__()
            self.release = threading.Event()

        def send_once(self, msg, key, fence):
            self.release.wait(30)
            return super().send_once(msg, key, fence)
    p = Hung()
    fd = FrontDesk(str(tmp_path / "d"), VClock(), p, send_deadline=0.05)

    def live() -> int:
        return sum(1 for t in threading.enumerate() if t.name == "frontdesk-send" and t.is_alive())
    base = live()
    results = [fd.send(CLIENT, f"+1310555014{i}", "informational", "x", f"h-{i}", FROM, "p").result for i in range(3)]
    assert results == ["unknown"] * 3
    assert live() - base == 3                                            # exactly one per hung send, no more
    p.release.set()
    wait_until(lambda: live() == base, what="the hung adapter threads end once the adapter returns")


# ------------------------------------------------------------------- the tick's yield is a signal, bounded
def test_the_yield_returns_at_once_when_no_opt_out_is_arriving(tmp_path):
    w = World(tmp_path, DedupingProvider())
    t0 = time.monotonic()
    assert w.fd.yield_to_opt_outs(1) is True
    assert time.monotonic() - t0 < 0.5


def test_the_yield_wakes_when_the_opt_out_is_filed_and_is_bounded(tmp_path):
    w = World(tmp_path, DedupingProvider())
    done, box = threading.Event(), {}
    with w.fd._arriving(consent_key(CLIENT, NUM)):
        threading.Thread(target=lambda: (box.update(r=w.fd.yield_to_opt_outs(5)), done.set()), daemon=True).start()
        assert not done.wait(0.2)                                        # waits while the opt-out is arriving
    assert done.wait(2) and box["r"] is True                             # woken by the signal, well before 5 s
    with w.fd._arriving(consent_key(CLIENT, NUM)):
        t0 = time.monotonic()
        assert w.fd.yield_to_opt_outs(1) is False                        # never past its ceiling
        assert 0.9 < time.monotonic() - t0 < 3


def test_an_unfiled_opt_out_never_stalls_the_tick(tmp_path, monkeypatch):
    w = World(tmp_path, DedupingProvider())
    monkeypatch.setattr(w.fd, "_store_event", lambda *a: (_ for _ in ()).throw(FrontDeskError(503, "X")))
    with pytest.raises(FrontDeskError):
        w.event("stop-1", "STOP")
    t0 = time.monotonic()
    assert w.fd.yield_to_opt_outs(1) is True
    assert time.monotonic() - t0 < 0.5
