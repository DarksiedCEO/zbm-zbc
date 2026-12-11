"""Lane F round 6 rules (written before the fix): the 409-forever case settled and disclosed, records read back after
a restart, and the non-production sender's half of the send contract (docs/rr/contracts/frontdesk-send.md section 7).
The round-6 survivor kills live in test_frontdesk_lane_f_redteam_kills.py. Fake numbers only; no network."""

from __future__ import annotations

import json
import pytest

from frontdesk import FrontDesk, FrontDeskError
from frontdesk_fakes import DedupingProvider, PlainProvider
from nonprod_sender import NonProdFileSender
from ports import Outbound
from test_frontdesk_lane_f_send_contract import CLIENT, FROM, NUM, VClock, World


# ------------------------------------------------------------------- blackout: 409 forever -> settled, disclosed
def _legacy_slot(w: World, case_id: str) -> None:
    """A text-back record under a transfer's id with no owner key (a log written before the id spaces split)."""
    w.fd._append("textback", f"xfer-{case_id}#1", {
        "missed_call_id": f"xfer-{case_id}", "client_id": CLIENT, "number": NUM, "attempt": 1, "t": 1,
        "action": "sent", "reason": "sent", "call": {"caller_id": NUM}})


def test_a_fallback_whose_text_back_id_is_held_by_another_owner_is_settled_once_and_disclosed(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _legacy_slot(w, "c1")
    w.prepare("fallback")
    first = w.cd.transfer_tick()
    assert first["errors"] == [{"case_id": "c1", "step": "text_back", "code": "FD_TEXTBACK_ID_TAKEN"}]
    assert first["settled"] == ["c1"]
    for _ in range(5):
        w.clock.advance(61)
        later = w.cd.transfer_tick()
        assert later["errors"] == [] and "settled" not in later    # reported once, never retried again
    assert w.cd._fallback_due == set() and w.provider.deliveries == []
    [s] = [r["data"] for r in w.fd.log.records() if r["kind"] == "fallback_settled"]
    assert (s["case_id"], s["reason"]) == ("c1", "FD_TEXTBACK_ID_TAKEN")
    assert w.cd._view("c1", False)["text_back_settled"] == "FD_TEXTBACK_ID_TAKEN"
    assert w.fd.status()["fallbacks_settled"] == 1
    w.start()                                                       # durable: a restart does not re-owe it
    assert w.cd._fallback_due == set()
    assert w.cd.transfer_tick()["errors"] == []
    assert w.fd.status()["fallbacks_settled"] == 1


def test_a_transient_text_back_error_is_not_settled(tmp_path, monkeypatch):
    w = World(tmp_path, DedupingProvider())
    w.prepare("fallback")
    monkeypatch.setattr(w.fd, "textback_request", lambda *a, **k: (_ for _ in ()).throw(FrontDeskError(503, "X")))
    for _ in range(3):
        out = w.cd.transfer_tick()
        assert out["errors"] == [{"case_id": "c1", "step": "text_back", "code": "X"}]
        w.clock.advance(61)
    assert w.cd._fallback_due == {"c1"}
    assert [r for r in w.fd.log.records() if r["kind"] == "fallback_settled"] == []


# ------------------------------------------------------------------- records read back after a restart
def test_a_decision_written_before_dispatch_records_existed_reads_as_unknown(tmp_path):
    """A send_decision without ``dispatch_recorded`` (older code) and no result: never claimed provably unsent."""
    w = World(tmp_path, DedupingProvider())
    w.fd._append("send_decision", "s-old", {"send_id": "s-old", "client_id": CLIENT, "number": NUM,
                                            "message_class": "informational", "purpose": "x", "decision": "allow",
                                            "reason": None, "evidence": [], "t": 1, "text_sha256": "0" * 64})
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-old", FROM, "t")
    assert out.result == "duplicate:unknown" and w.provider.submits == []


def test_a_new_decision_with_no_dispatch_reads_as_provably_not_sent(tmp_path, monkeypatch):
    w = World(tmp_path, DedupingProvider())

    def die(*a, **k):
        raise RuntimeError("the delivery step never ran")
    monkeypatch.setattr(w.fd, "_send_deliver", die)
    with pytest.raises(RuntimeError):
        w.fd.send(CLIENT, NUM, "informational", "hello", "s-n", FROM, "t")
    w.start()
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-n", FROM, "t")
    assert out.result == "duplicate:not_dispatched" and w.provider.submits == []


def test_a_plain_sender_answer_outside_its_set_is_failed(tmp_path):
    class Odd(PlainProvider):
        def send(self, msg):
            super().send(msg)
            return "fenced"                                   # only a send_once adapter may answer this
    fd = FrontDesk(str(tmp_path / "d"), VClock(), Odd())
    assert fd.send(CLIENT, NUM, "informational", "hi", "s-o", FROM, "t").result == "failed"


# ------------------------------------------------------------------- the non-production sender honours the contract
def _msg(mid="tb-mc-1-1") -> Outbound:
    return Outbound(message_id=mid, brand="zbm", channel="sms", to=NUM, sender=FROM, subject=None, text="hi")


def test_the_nonprod_sender_deduplicates_on_the_key_across_instances(tmp_path):
    path = str(tmp_path / "outbox.jsonl")
    assert NonProdFileSender(path).send_once(_msg("tb-mc-1-1"), "tb-mc-1", lambda: True) == "sent"
    assert NonProdFileSender(path).send_once(_msg("tb-mc-1-2"), "tb-mc-1", lambda: True) == "sent"   # a restart
    lines = [json.loads(x) for x in open(path, encoding="utf-8")]
    assert [x["message_id"] for x in lines] == ["tb-mc-1-1"] and lines[0]["idempotency_key"] == "tb-mc-1"


def test_the_nonprod_sender_reads_the_fence_last_and_writes_nothing_when_fenced(tmp_path):
    path = str(tmp_path / "outbox.jsonl")
    seen = []

    def fence():
        seen.append("fence")
        return False
    assert NonProdFileSender(path).send_once(_msg(), "k", fence) == "fenced"
    assert seen == ["fence"]
    assert not (tmp_path / "outbox.jsonl").exists() or (tmp_path / "outbox.jsonl").read_text() == ""


def test_the_nonprod_sender_legacy_send_line_is_unchanged(tmp_path):
    """Switch-off parity for the service's outbound tick: ``send`` writes exactly the line it wrote before."""
    path = str(tmp_path / "outbox.jsonl")
    assert NonProdFileSender(path).send(_msg("m-1")) == "sent"
    assert open(path, encoding="utf-8").read() == json.dumps(
        {"message_id": "m-1", "brand": "zbm", "channel": "sms", "to": NUM, "sender": FROM, "text": "hi"},
        sort_keys=True) + "\n"


def test_the_front_desk_sends_through_the_nonprod_sender_once_per_key(tmp_path):
    path = str(tmp_path / "outbox.jsonl")
    fd = FrontDesk(str(tmp_path / "d"), VClock(), NonProdFileSender(path))
    assert fd.send(CLIENT, NUM, "informational", "hi", "s-np", FROM, "t").result == "sent"
    assert [json.loads(x)["idempotency_key"] for x in open(path, encoding="utf-8")] == ["s-np"]


def test_the_nonprod_outbox_is_created_owner_only_by_send_once(tmp_path):
    path = tmp_path / "outbox.jsonl"
    assert NonProdFileSender(str(path)).send_once(_msg(), "k-mode", lambda: True) == "sent"
    assert path.stat().st_mode & 0o777 == 0o600


def _flock_waiter_on(path) -> bool:
    """True when /proc/locks shows a process blocked waiting for a FLOCK on ``path`` (Linux)."""
    import os

    ino = os.stat(path).st_ino
    with open("/proc/locks", encoding="ascii") as f:
        return any("->" in line and "FLOCK" in line and line.split()[-3].endswith(f":{ino}") for line in f)


def test_two_send_once_calls_with_one_key_never_both_write(tmp_path):
    """The look-up and the write are one step under the outbox lock: while one caller sits at its fence (looked up,
    not yet written), a second caller with the same key waits on the lock; it then finds the first's line and writes
    nothing. Deterministic: the first caller holds at its fence until the second is seen blocked on the lock in
    /proc/locks, or has reached its own fence (which only a missing lock allows)."""
    import threading

    from frontdesk_fakes import wait_until

    path = str(tmp_path / "outbox.jsonl")
    open(path, "w").close()
    second_at_fence, answers = threading.Event(), {}

    def second_fence():
        second_at_fence.set()
        return True

    def second():
        answers["b"] = NonProdFileSender(path).send_once(_msg("tb-mc-1-2"), "tb-mc-1", second_fence)

    t = threading.Thread(target=second, daemon=True)

    def first_fence():
        t.start()
        wait_until(lambda: second_at_fence.is_set() or _flock_waiter_on(path),
                   what="the second caller blocked on the outbox lock or at its fence")
        return True

    answers["a"] = NonProdFileSender(path).send_once(_msg("tb-mc-1-1"), "tb-mc-1", first_fence)
    t.join(10)
    assert answers == {"a": "sent", "b": "sent"}
    assert not second_at_fence.is_set(), "the second caller passed the look-up before the first had written"
    assert [json.loads(x)["message_id"] for x in open(path, encoding="utf-8")] == ["tb-mc-1-1"]


# ------------------------------------------------------------------- the send path's own states, observed directly
def _results(fd) -> list:
    return [r["data"]["result"] for r in fd.log.records() if r["kind"] == "send_result"]


def test_the_default_provider_deadline_is_the_contracts_ten_seconds(tmp_path):
    import frontdesk

    assert frontdesk.SEND_DEADLINE_SECONDS == 10 and type(frontdesk.SEND_DEADLINE_SECONDS) is int
    assert FrontDesk(str(tmp_path / "d"), VClock(), DedupingProvider()).send_deadline == 10


def test_a_send_id_repeated_while_its_first_delivery_is_in_flight_is_answered_in_progress(tmp_path):
    w = World(tmp_path, DedupingProvider())
    seen = {}
    w.provider.hooks["S2"] = lambda: seen.setdefault(
        "dup", w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t").result)
    assert w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t").result == "sent"
    assert seen["dup"] == "duplicate:in_progress"
    assert w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t").result == "duplicate:sent"


def test_a_delivery_whose_result_cannot_be_written_reads_as_unknown_not_in_progress(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.provider.hooks["S4"] = lambda: w.fd.log.close("test: the disk went away after the provider accepted")
    assert w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t").result == "sent"
    assert w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t").result == "duplicate:unknown"
    assert len(w.provider.deliveries) == 1


def test_a_stop_at_the_fence_is_recorded_withdrawn_not_failed(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.provider.hooks["S2"] = lambda: w.event("ev-s2", "STOP")
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t")
    assert out.result == "withdrawn" and _results(w.fd) == ["withdrawn"]
    assert w.provider.fence_answers == [False] and w.provider.deliveries == []


def test_the_fence_says_false_once_the_log_is_closed(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.provider.hooks["S2"] = lambda: w.fd.log.close("test: closed between dispatch and fence")
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t")
    assert out.result == "withdrawn" and w.provider.fence_answers == [False] and w.provider.deliveries == []


def test_the_fence_rechecks_flight_after_deciding_again(tmp_path, monkeypatch):
    """A consent event changed the history, so the fence decides again; if the send leaves flight meanwhile (the
    front desk's deadline passed) the fence must still say False."""
    w = World(tmp_path, DedupingProvider())
    real = w.fd._decide
    calls = []

    def decide(*a, **k):
        calls.append(a[3])
        if len(calls) == 2:                                     # 1: the decision; 2: the fence's own re-decision
            w.fd._inflight.clear()                              # what the deadline does
        return real(*a, **k)

    def help_then_patch():
        w.event("ev-help", "HELP")
        monkeypatch.setattr(w.fd, "_decide", decide)
    w.provider.hooks["S2"] = help_then_patch
    calls.append("s-1")                                         # the decision already happened before the patch
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t")
    assert w.provider.fence_answers == [False] and out.result == "withdrawn" and w.provider.deliveries == []


def test_a_plain_sender_is_fenced_by_the_front_desk_right_before_send(tmp_path, monkeypatch):
    provider = PlainProvider()
    w = World(tmp_path, provider)
    real = w.fd._fence

    def fence_after_a_stop(h, seen, token):
        inner = real(h, seen, token)

        def fence():
            w.event("ev-late", "STOP")                          # lands after the final check, before send()
            return inner()
        return fence
    monkeypatch.setattr(w.fd, "_fence", fence_after_a_stop)
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t")
    assert out.result == "withdrawn" and provider.deliveries == [] and _results(w.fd) == ["withdrawn"]


def test_the_nonprod_sender_fsyncs_the_line_it_wrote_before_answering_sent(tmp_path, monkeypatch):
    """Durability, as ``send`` does: the accepted line is fsynced before "sent" is answered."""
    import nonprod_sender

    synced = []
    real = nonprod_sender.os.fsync
    monkeypatch.setattr(nonprod_sender.os, "fsync", lambda fd: synced.append(fd) or real(fd))
    path = str(tmp_path / "outbox.jsonl")
    assert NonProdFileSender(path).send_once(_msg(), "k-sync", lambda: True) == "sent"
    assert len(synced) == 1
    assert NonProdFileSender(path).send_once(_msg(), "k-sync", lambda: True) == "sent"   # dedupe: nothing written
    assert len(synced) == 1


def test_a_dispatch_that_cannot_be_written_is_not_dispatched_and_never_reaches_the_provider(tmp_path):
    w = World(tmp_path, DedupingProvider())
    real = w.fd._send_deliver

    def close_then_deliver(h):
        w.fd.log.close("test: the disk went away between the decision and the dispatch")
        return real(h)
    w.fd._send_deliver = close_then_deliver
    out = w.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "t")
    assert (out.decision, out.result) == ("allow", "not_dispatched")
    assert w.provider.submits == []
