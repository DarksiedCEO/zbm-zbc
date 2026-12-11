"""Lane F round 6 rules (written before the fix): the AEGIS mutation survivors on 7c84485 as behaviour tests, the
409-forever case settled and disclosed, and the non-production sender's half of the send contract
(docs/rr/contracts/frontdesk-send.md section 7). Fake numbers only (555-01xx); no provider, no network."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

import pytest

from frontdesk import FrontDesk, FrontDeskError, _LockTable
from frontdesk_fakes import DedupingProvider, PlainProvider, wait_until
from nonprod_sender import NonProdFileSender
from ports import Outbound
from test_frontdesk_lane_f_send_contract import CLIENT, FROM, NUM, VClock, World, caller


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
        w.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="xfer-c9",
                                               transfer_case_id="c9"), cfg)
    assert (exc.value.status, exc.value.code) == (422, "FD_ID_RESERVED")
    out = w.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="mc-s",
                                                 transfer_case_id="c9"), cfg)
    assert out["action"] == "sent"
    [rec] = [r["data"] for r in w.fd.log.records() if r["kind"] == "textback"]
    assert "transfer_case_id" not in rec
    assert w.provider.deliveries and len(w.provider.deliveries) == 1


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
