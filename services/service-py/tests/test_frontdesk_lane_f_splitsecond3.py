"""Lane F AEGIS rt-splitsecond round 3 (on 118ee9b): overlapping transfer ticks vs the fallback text-back budget.

The tick read its "owed" list (bound and backoff) under the front-desk lock, released it, and only then attempted
each text-back, numbering the attempt from whatever was on file by then. A tick whose list was taken before another
tick recorded a failure still attempted the next number: a 4th (5th, 6th) provider send past FALLBACK_MAX_SENDS, or
attempt n+1 in the same second as attempt n's failure (no backoff). The bound and the backoff are now checked again,
against the record on file, under the text-back's own lock, in the same step as the attempt.

Fixture data only (555-01xx numbers); the SMS sender is a fake that never sends anything. Threads meet on events
(the gated cases are deterministic); the barrier case releases 20 ticks at once, several waves."""

from __future__ import annotations

import collections
import threading

import frontdesk_calls as fc
from test_frontdesk_lane_f_splitsecond2 import CLIENT, FD, TIMEOUT, make_desk, open_transfer, textback_records, tick

N_TICKS = 20


class GatedFailingSender:
    """Answers every send "failed"; counts sends per number; a gate (per number) may hold a send."""

    wired = True

    def __init__(self) -> None:
        self.calls: collections.Counter = collections.Counter()
        self.gates: dict = {}
        self._l = threading.Lock()

    def send(self, msg) -> str:
        with self._l:
            self.calls[msg.to] += 1
        gate = self.gates.get(msg.to)
        if gate is not None:
            gate()
        return "failed"


def attempts(h, case_id: str) -> list[tuple[int, str, int]]:
    return sorted((r["data"]["attempt"], r["data"]["action"], r["data"]["t"])
                  for r in textback_records(h, f"xfer-{case_id}"))


def overlapping_ticks(h, prior_failures: int) -> GatedFailingSender:
    """Case b has ``prior_failures`` failed sends and is due. Tick EARLY (owed: [b]) is inside b's next send when
    case a's deadline passes and tick LATE takes its owed list ([a, b]); LATE's send for a waits until EARLY has
    recorded b's failure, so LATE reaches b with a stale list and a newer attempt on file."""
    sender: GatedFailingSender = h.ports.senders["sms"]
    nb, na = "+13105550183", "+13105550184"
    open_transfer(h, "b", nb)
    h.clock.advance(seconds=TIMEOUT + 1)
    tick(h)                                                   # b falls back; attempt 1 fails
    for _ in range(prior_failures - 1):
        h.clock.advance(seconds=fc.FALLBACK_RETRY_BASE_SECONDS + 1)
        tick(h)
    h.clock.advance(seconds=200)                              # b's backoff is over: b is due
    open_transfer(h, "a", na)
    in_b_send, late_listed, early_done = threading.Event(), threading.Event(), threading.Event()

    def gate_b() -> None:                                     # EARLY's send for b
        in_b_send.set()
        assert late_listed.wait(10)

    def gate_a() -> None:                                     # LATE's send for a, after LATE took its owed list
        late_listed.set()
        assert early_done.wait(10)

    calldesk, out = h.svc.calldesk, {}

    def early() -> None:
        out["early"] = calldesk.transfer_tick()
        early_done.set()

    sender.gates[nb] = gate_b
    te = threading.Thread(target=early)
    te.start()
    assert in_b_send.wait(10)
    sender.gates[na] = gate_a
    h.clock.advance(seconds=TIMEOUT + 1)                      # a's deadline passes while EARLY is in b's send
    tl = threading.Thread(target=lambda: out.setdefault("late", calldesk.transfer_tick()))
    tl.start()
    te.join(10)
    tl.join(10)
    assert not te.is_alive() and not tl.is_alive()
    sender.gates.clear()
    assert out["early"]["errors"] == [] and out["late"]["errors"] == []
    return sender


def test_overlapping_ticks_never_send_past_the_fallback_budget(tmp_path):
    h = make_desk(tmp_path, GatedFailingSender())
    sender = overlapping_ticks(h, prior_failures=fc.FALLBACK_MAX_SENDS - 1)
    assert sender.calls["+13105550183"] == fc.FALLBACK_MAX_SENDS
    assert [a[:2] for a in attempts(h, "b")] == [(n, "send_failed") for n in range(1, fc.FALLBACK_MAX_SENDS + 1)]
    for _ in range(5):                                        # spent: no later tick sends again
        h.clock.advance(seconds=3600)
        assert "b" not in tick(h)["text_backs"]
    assert sender.calls["+13105550183"] == fc.FALLBACK_MAX_SENDS


def test_overlapping_ticks_never_skip_the_backoff(tmp_path):
    h = make_desk(tmp_path, GatedFailingSender())
    sender = overlapping_ticks(h, prior_failures=1)
    att = attempts(h, "b")
    assert [a[:2] for a in att] == [(1, "send_failed"), (2, "send_failed")]   # LATE found b inside its backoff
    assert sender.calls["+13105550183"] == 2
    h.clock.advance(seconds=2 * fc.FALLBACK_RETRY_BASE_SECONDS - 1 - (TIMEOUT + 1))
    assert "b" not in tick(h)["text_backs"]                   # still inside the 60 s after attempt 2's failure
    h.clock.advance(seconds=1)
    assert tick(h)["text_backs"] == ["b"]                     # due now, and sent exactly once
    att = attempts(h, "b")
    assert att[2][2] - att[1][2] == 2 * fc.FALLBACK_RETRY_BASE_SECONDS
    assert sender.calls["+13105550183"] == fc.FALLBACK_MAX_SENDS


def ticks_at_once(h, n: int = N_TICKS) -> list[dict]:
    barrier, out = threading.Barrier(n), []
    calldesk = h.svc.calldesk

    def one() -> None:
        barrier.wait(10)
        out.append(calldesk.transfer_tick())

    ts = [threading.Thread(target=one) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert len(out) == n
    return out


def test_twenty_ticks_at_once_keep_every_fallback_within_budget_and_backoff(tmp_path):
    h = make_desk(tmp_path, GatedFailingSender())
    numbers = {f"c{i}": f"+131055501{60 + i}" for i in range(6)}
    for case_id, number in numbers.items():
        open_transfer(h, case_id, number)
    h.clock.advance(seconds=TIMEOUT + 1)
    tick(h)                                                   # every case falls back; attempt 1 fails
    for _ in range(4):                                        # each wave: every backoff is over, 20 ticks at once
        h.clock.advance(seconds=1000)
        for _ in range(3):
            assert all(r["errors"] == [] for r in ticks_at_once(h))
    sender: GatedFailingSender = h.ports.senders["sms"]
    for case_id, number in numbers.items():
        assert sender.calls[number] == fc.FALLBACK_MAX_SENDS, (case_id, sender.calls)
        att = attempts(h, case_id)
        assert [a[:2] for a in att] == [(n, "send_failed") for n in range(1, fc.FALLBACK_MAX_SENDS + 1)]
        for k, ((n1, _a1, t1), (_n2, _a2, t2)) in enumerate(zip(att, att[1:]), start=1):
            assert t2 - t1 >= fc.FALLBACK_RETRY_BASE_SECONDS * 2 ** (k - 1), (case_id, att)


def test_twenty_ticks_at_once_never_text_someone_who_opted_out(tmp_path):
    h = make_desk(tmp_path, GatedFailingSender())
    number = "+13105550185"
    open_transfer(h, "s1", number)
    h.clock.advance(seconds=TIMEOUT + 1)
    tick(h)                                                   # attempt 1 fails: a retry is owed
    h.ok(h.post(f"{FD}/consent/events", {"event_id": "stop-s1", "kind": "inbound_sms", "client_id": CLIENT,
                                         "number": number, "text": "STOP"}, caller="sms_gateway"), 201)
    h.clock.advance(seconds=3600)
    ticks_at_once(h)
    assert h.ports.senders["sms"].calls[number] == 1          # only the failed first attempt reached the sender
    att = attempts(h, "s1")
    assert [a[:2] for a in att] == [(1, "send_failed"), (2, "do_not_send")]
    assert textback_records(h, "xfer-s1")[-1]["data"]["reason"] == "opted_out"
