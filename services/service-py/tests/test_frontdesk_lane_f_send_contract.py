"""Lane F round 6: the rules of docs/rr/contracts/frontdesk-send.md as tests, written before the fix.

A deterministic interleaving harness. Each send path (direct, gateway text-back, transfer fallback) is driven on the
test's thread and parked at one of its steps S0..S5 by an event-free hook (the hook simply runs the injected actor
before the path continues); the actor is STOP, HELP, a concurrent tick, or a crash followed by a restart and the
path's own recovery. STOP and HELP run on a second thread and must be acknowledged while the send is still parked
(G3 at every step). A concurrent tick is started while the send is parked and, on the fallback path, is waited for
until it is blocked on the text-back's lock (a condition, not a sleep). No ordering here depends on timing.

Hook points: S0 before the path starts (STOP/HELP/tick) or at the decision's entry (crash); S1 and S5 around the
front desk's delivery step (its ``_send_deliver``, an instance attribute); S2, S3, S4 inside the fake provider
(tests/frontdesk_fakes.py). For a sender with only ``send`` there is no fence inside the sender, so its S2 hook is
the entry to ``send`` (after the front desk's own last fence read); its on-file state at S2 and S3 is the same.

The expected deliveries come from ``expected()`` below; the contract's matrix block must list exactly the same, so
the document and the tests cannot drift apart. Fake numbers only (555-01xx); no provider, no network."""

from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from frontdesk import FrontDesk
from frontdesk_calls import CallDesk
from frontdesk_fakes import DedupingProvider, PlainProvider, SimulatedCrash, StalledProvider, wait_until

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rr" / "contracts" / "frontdesk-send.md"
ALL = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CLIENT, NUM, FROM, CB = "client-a", "+13105550142", "+13105550111", "+13105550112"
POINTS = ("S0", "S1", "S2", "S3", "S4", "S5")
PATHS = ("direct", "gateway", "fallback")
ACTORS = ("STOP", "HELP", "tick", "crash-dedupe", "crash-plain")
BEFORE_CALL = ("S0", "S1", "S2")           # the provider call has not begun (the fence has not said True)


def expected(path: str, actor: str, point: str) -> int:
    """Deliveries the contract promises for one interleaving (section 5)."""
    if actor == "STOP":
        return 0 if point in BEFORE_CALL else 1
    if actor in ("HELP", "tick"):
        return 1
    if point in ("S0", "S4", "S5"):
        return 1
    if path != "fallback":
        return 0                               # the send id is spent; never twice
    if point == "S1":
        return 1                               # no dispatch on file: the next attempt is provably safe
    return 1 if actor == "crash-dedupe" else 0  # dispatched, outcome unknown: only a deduplicating adapter retries


CASES = [(p, a, s) for p in PATHS for a in ACTORS for s in POINTS]


# ---------------------------------------------------------------------------------------------------------- set-up
class VClock:
    def __init__(self) -> None:
        self.at, self._l = datetime(2026, 10, 6, 18, 0, 0, 123456, tzinfo=timezone.utc), threading.Lock()  # 11:00 LA

    def now(self):
        with self._l:
            return self.at

    def today(self):
        return self.now().date()

    def advance(self, seconds: float) -> None:
        with self._l:
            self.at += timedelta(seconds=seconds)


def routing() -> dict:
    return {"request_id": "r1", "time_zone": "America/Los_Angeles",
            "business_hours": {d: [["00:00", "23:59"]] for d in ALL},
            "on_call": [{"staff_id": "staff-a", "days": list(ALL), "start": "00:00", "end": "23:59"}],
            "ring_timeout_seconds": 20, "sms_from": FROM, "callback_number": CB}


def caller() -> dict:
    return {"caller_id": NUM, "line_type": "mobile", "recipient_time_zone": "America/Los_Angeles",
            "recipient_state": "CA", "spanish": False}


class World:
    """One front desk + call desk over a data directory, and the provider (the outside system)."""

    def __init__(self, tmp: Path, provider) -> None:
        self.dir, self.provider, self.clock = str(tmp / "data"), provider, VClock()
        self.start()
        self.cd.set_routing(CLIENT, routing())

    def start(self) -> None:
        self.fd = FrontDesk(self.dir, self.clock, self.provider)
        self.cd = CallDesk(self.fd)

    def event(self, eid: str, text: str) -> dict:
        return self.fd.record_event("sms_gateway", {"event_id": eid, "kind": "inbound_sms", "client_id": CLIENT,
                                                    "number": NUM, "text": text})

    # the three paths and their own recovery
    def prepare(self, path: str) -> None:
        if path == "fallback":
            self.cd.transfer_start("voice_gateway", dict(caller(), case_id="c1", client_id=CLIENT))
            self.clock.advance(21)

    def run(self, path: str) -> None:
        if path == "direct":
            self.fd.send(CLIENT, NUM, "informational", "hello", "s-1", FROM, "contract-test")
        elif path == "gateway":
            self.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="mc-1"),
                                self.cd.config(CLIENT))
        else:
            self.cd.transfer_tick()

    def recover(self, path: str, late: bool = False) -> None:
        if late:
            self.clock.advance(400)              # the restart comes after the 5-minute repeat window
        if path == "fallback":
            for _ in range(8):
                self.clock.advance(61)
                self.cd.transfer_tick()
        else:
            self.run(path)                       # the caller repeats the send id / the gateway re-delivers

    def textback_mcid(self, path: str) -> str:
        return "xfer-c1" if path == "fallback" else "mc-1"


def on_thread(fn):
    box: dict = {}

    def run():
        try:
            box["out"] = fn()
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            box["exc"] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


def file_now(w: World, eid: str, text: str) -> None:
    """File a consent event on a second thread; it must be acknowledged while the send stays parked (G3)."""
    t, box = on_thread(lambda: w.event(eid, text))
    t.join(10)
    assert not t.is_alive(), f"{text} was not acknowledged while the send was parked (G3)"
    assert "exc" not in box, box.get("exc")
    assert box["out"]["duplicate"] is False


def install(w: World, point: str, action) -> None:
    """Run ``action`` once when the send reaches ``point`` (S1..S5)."""
    if point in ("S2", "S3", "S4"):
        w.provider.hooks[point] = action
        return
    real = w.fd._send_deliver

    def deliver(h):
        if point == "S1":
            action()
            return real(h)
        out = real(h)
        action()
        return out
    w.fd._send_deliver = deliver


def crash() -> None:
    raise SimulatedCrash("the process died here")


def run_case(tmp: Path, path: str, actor: str, point: str, late: bool = False) -> tuple[World, int]:
    provider = PlainProvider() if actor == "crash-plain" else DedupingProvider()
    w = World(tmp, provider)
    w.prepare(path)
    tick_thread = None

    if actor in ("STOP", "HELP"):
        text = "STOP" if actor == "STOP" else "HELP"
        if point == "S0":
            file_now(w, "ev-1", text)
        else:
            install(w, point, lambda: file_now(w, "ev-1", text))
    elif actor == "tick":
        def concurrent_tick():
            nonlocal tick_thread
            w.fd.textback_tick(w.cd.config)                      # nothing deferred: completes at once
            tick_thread, _ = on_thread(w.cd.transfer_tick)
            if path == "fallback":                               # it must queue on the text-back's lock
                key = w.textback_mcid(path)
                wait_until(lambda: w.fd._textback_locks._held.get(key, [None, 0])[1] >= 2,
                           what="the concurrent tick queued on the text-back's lock")
            else:
                tick_thread.join(10)
                assert not tick_thread.is_alive()
        if point == "S0":                                        # the other tick runs first, to completion
            w.fd.textback_tick(w.cd.config)
            w.cd.transfer_tick()
        else:
            install(w, point, concurrent_tick)
    else:  # crash at the point, then restart and recover
        if point == "S0":
            real = w.fd._send_decide

            def decide_then_die(*a, **kw):
                crash()
                return real(*a, **kw)
            w.fd._send_decide = decide_then_die
        else:
            install(w, point, crash)

    if actor.startswith("crash"):
        with pytest.raises(SimulatedCrash):
            w.run(path)
        w.start()                                                 # restart over the same directory and provider
        w.recover(path, late)
    else:
        w.run(path)
        if tick_thread is not None:
            tick_thread.join(10)
            assert not tick_thread.is_alive()
        if path == "fallback":                                    # later ticks never add a delivery
            for _ in range(6):
                w.clock.advance(61)
                w.cd.transfer_tick()
    return w, len(w.provider.deliveries)


# ---------------------------------------------------------------------------------------------------------- matrix
@pytest.mark.parametrize("path,actor,point", CASES, ids=[f"{p}/{a}@{s}" for p, a, s in CASES])
def test_every_interleaving_keeps_its_guarantee(tmp_path, path, actor, point):
    if actor.startswith("crash"):                                 # restart at once, and after the repeat window
        late_w, late_n = run_case(tmp_path / "late", path, actor, point, late=True)
        assert late_n == expected(path, actor, point), "restart after 400 s"
        decided = [r["data"]["send_id"] for r in late_w.fd.log.records() if r["kind"] == "send_decision"]
        assert len(decided) == len(set(decided)), "a send id was decided twice"
    w, deliveries = run_case(tmp_path / "now", path, actor, point)
    assert deliveries == expected(path, actor, point)
    if actor == "STOP":
        assert w.fd.blocked(CLIENT, NUM), "a send after the STOP must be blocked"
    if actor.startswith("crash"):
        decided = [r["data"]["send_id"] for r in w.fd.log.records() if r["kind"] == "send_decision"]
        assert len(decided) == len(set(decided)), "a send id was decided twice"


def test_the_contract_lists_exactly_the_cases_the_harness_runs():
    text = CONTRACT.read_text(encoding="utf-8")
    block = text.split("<!-- matrix:start -->", 1)[1].split("<!-- matrix:end -->", 1)[0]
    listed = {}
    for line in block.strip().splitlines():
        m = re.fullmatch(r"(\w+)/([\w-]+)@(S\d) = (\d)", line.strip())
        assert m, f"unreadable matrix line: {line!r}"
        listed[(m[1], m[2], m[3])] = int(m[4])
    assert listed == {(p, a, s): expected(p, a, s) for p, a, s in CASES}


# ---------------------------------------------------------------------------------------------------------- pairs
PAIRS = [(p, stop_at, help_at, order) for p in PATHS for stop_at in POINTS for help_at in POINTS
         for order in ((("STOP", "HELP"), ("HELP", "STOP")) if stop_at == help_at else (("STOP", "HELP"),))]


@pytest.mark.parametrize("path,stop_at,help_at,order", PAIRS,
                         ids=[f"{p}/STOP@{s}+HELP@{h}/{'-'.join(o)}" for p, s, h, o in PAIRS])
def test_stop_and_help_together_at_every_pair_of_steps(tmp_path, path, stop_at, help_at, order):
    """STOP at one step and HELP at another (every ordered pair, both orders when they share a step): 0 deliveries
    exactly when the STOP lands before the provider call begins."""
    w = World(tmp_path, DedupingProvider())
    w.prepare(path)
    actions: dict[str, list] = {}
    events = [("STOP", stop_at), ("HELP", help_at)]
    if stop_at == help_at and order == ("HELP", "STOP"):
        events.reverse()
    for n, (text, point) in enumerate(events):
        actions.setdefault(point, []).append((f"ev-{n}", text))
    for point, todo in actions.items():
        def act(todo=todo):
            for eid, text in todo:
                file_now(w, eid, text)
        if point == "S0":
            act()
        else:
            install(w, point, act)                                # hooks at different steps chain
    w.run(path)
    if path == "fallback":
        for _ in range(6):
            w.clock.advance(61)
            w.cd.transfer_tick()
    assert len(w.provider.deliveries) == (0 if stop_at in BEFORE_CALL else 1)
    assert w.fd.blocked(CLIENT, NUM)


def test_the_pair_set_is_exhaustive_over_its_stated_orderings():
    """Every (STOP step, HELP step) on every path, and both orders where they share a step: 3 x (36 + 6) = 126."""
    assert len(set(PAIRS)) == len(PAIRS) == len(PATHS) * (len(POINTS) ** 2 + len(POINTS))
    for p in PATHS:
        for s in POINTS:
            assert (p, s, s, ("HELP", "STOP")) in PAIRS and (p, s, s, ("STOP", "HELP")) in PAIRS


# ---------------------------------------------------------------------------------------------------------- G3
@pytest.mark.parametrize("path", PATHS)
def test_a_stop_is_acknowledged_at_once_while_the_provider_is_stalled(tmp_path, path):
    """Keep the round-5 gain: with the provider stalled inside the call, a STOP for the same number is on file and
    acknowledged before the stall is released, and it takes effect at once."""
    provider = StalledProvider()
    w = World(tmp_path, provider)
    w.prepare(path)
    sending, _ = on_thread(lambda: w.run(path))
    assert provider.stalled.wait(10), "the provider was never called"
    t, box = on_thread(lambda: w.event("ev-stall", "STOP"))
    t.join(5)
    assert not t.is_alive() and not provider.release.is_set(), "the STOP waited on the stalled provider"
    assert box["out"]["informational_send_now"]["decision"] == "block"
    assert box["out"]["effective_ms"] < 2000
    provider.release.set()
    sending.join(10)
    assert not sending.is_alive()


def test_the_front_desk_stops_waiting_at_its_deadline_and_a_late_provider_is_fenced_out(tmp_path):
    """C3: an overall deadline on the provider call. Past it the result is ``unknown`` and the fence answers False,
    so a provider that wakes up later submits nothing."""
    provider = StalledProvider()
    provider.hooks["S2"] = lambda: provider.release.wait(30)     # stall BEFORE the fence this time
    provider.hooks.pop("S3")
    fd = FrontDesk(str(tmp_path / "data"), VClock(), provider, send_deadline=0.3)
    out = fd.send(CLIENT, NUM, "informational", "hello", "s-late", FROM, "contract-test")
    assert (out.decision, out.result) == ("allow", "unknown")
    [res] = [r["data"] for r in fd.log.records() if r["kind"] == "send_result"]
    assert res["result"] == "unknown"
    provider.release.set()
    wait_until(lambda: provider.fence_answers, what="the late provider read its fence")
    assert provider.fence_answers == [False] and provider.deliveries == []


# ---------------------------------------------------------------------------------------------------------- G2
def test_a_fallback_the_provider_took_before_a_crash_is_delivered_once_after_restart(tmp_path):
    """rt-revenant (death_after_call): the provider accepted attempt 1, the process died before the result; after the
    restart the fallback's retry carries the same idempotency key and the provider absorbs it."""
    w, deliveries = run_case(tmp_path, "fallback", "crash-dedupe", "S4", late=True)
    assert deliveries == 1
    keys = {k for _mid, k in w.provider.submits}
    assert keys == {"tb-xfer-c1"}, keys                           # every attempt under one key
    assert len(w.provider.submits) == 2                           # the retry reached the provider and was absorbed


def test_every_provider_call_carries_its_dispatch_on_file_first(tmp_path):
    seen = []
    provider = DedupingProvider()
    w = World(tmp_path, provider)

    def check():
        recs = w.fd.log.records()
        seen.append(([r["kind"] for r in recs if r["data"].get("send_id") == "s-1"]))
    provider.hooks["S2"] = check
    w.run("direct")
    assert seen == [["send_decision", "send_dispatch"]]
    [disp] = [r["data"] for r in w.fd.log.records() if r["kind"] == "send_dispatch"]
    assert disp["idempotency_key"] == "s-1" and disp["send_id"] == "s-1"


def test_a_sender_whose_wired_flag_is_not_the_bool_true_is_never_called(tmp_path):
    """C1: a truthy non-bool ("false", 1) is not True."""
    for flag in ("false", 1, "yes"):
        provider = DedupingProvider()
        provider.wired = flag
        fd = FrontDesk(str(tmp_path / f"d{abs(hash(str(flag)))}"), VClock(), provider)
        out = fd.send(CLIENT, NUM, "informational", "hello", "s-w", FROM, "contract-test")
        assert out.result == "not_wired" and provider.submits == []


def test_with_no_actor_every_path_delivers_exactly_once():
    """The harness is not vacuous: with nothing injected each path delivers exactly once, through the log on disk."""
    import tempfile

    for path in PATHS:
        with tempfile.TemporaryDirectory() as d:
            w = World(Path(d), DedupingProvider())
            w.prepare(path)
            w.run(path)
            assert len(w.provider.deliveries) == 1, path
            assert os.path.exists(os.path.join(d, "data", "frontdesk"))
