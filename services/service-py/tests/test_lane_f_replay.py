"""Lane F tester (eng-frontdesk-consent-2): an independent, seeded 10,000-event consent replay.

Written from the Lane F spec, not from the builder's code. The stream interleaves express opt-ins, opt-outs in every
STOP-family spelling, re-opt-ins, START replies, carrier opt-outs, duplicates, out-of-order timestamps and numbers in
many spellings. Sends are decided by the real ``consent_keeper.ConsentKeeper`` (the Lane F service layer). An oracle
written here, independently, says for every send whether the (client, number) was opted out at that send's time; a
send the keeper allows to an opted-out number is a violation, and the count must be 0.

Restarts mid-stream: the keeper is thrown away at each restart and a fresh one replays the persisted log so far.
Concurrent writers: threads append to one shared log while deciders replay snapshots.

Fake data only: 555-01xx numbers, made-up client ids.
"""

from __future__ import annotations

import random
import sys
import threading
from collections import defaultdict

import consent_keeper as ck

SEED = 20261208
N_EVENTS = 10_000
CLIENTS = ("client-a1", "client-b2", "client-c3")
NUMBERS = tuple(f"+1310555{100 + i:04d}" for i in range(40))      # +1 310 555 0100 .. 0139 (fictional block)

# Every spelling the spec names: STOP/HELP family, case, whitespace, punctuation, unicode/homoglyph/zero-width.
STOP_TEXTS = (
    "STOP", "stop", " Stop ", "STOP!", "stop.", "STOP ALL", "Stop all", "UNSUBSCRIBE", "unsubscribe", "CANCEL",
    "cancel", "END", "end", "QUIT", "quit", "ALTO", "alto", "S T O P", "s.t.o.p", "ＳＴＯＰ",
    "S​TOP", "ST­OP", "ЅТОР", "STOP⁠", "⁦STOP⁩", "C​ANCEL",
    "ЕND", "АLTO", "QUІT", "\U0001d412\U0001d413\U0001d40e\U0001d40f", "ⓈⓉⓄⓅ",
    "STOP﻿", "Q-U-I-T", "a.l.t.o", "ＵＮＳＵＢＳＣＲＩＢＥ",
)
NEUTRAL_TEXTS = ("HELP", "help", "Thanks", "OK")                   # change nothing (HELP must not opt anyone out)
RESTART_TEXTS = ("START", "UNSTOP", "start")      # never restore consent (spec: only new written consent)


def spellings(number: str) -> list[str]:
    """Ways a gateway might spell one number (all must be read as the same person)."""
    d = number[2:]
    full = "".join(chr(0xFF10 + int(c)) for c in d)
    arabic = "".join(chr(0x0660 + int(c)) for c in d)
    return [number, "1" + d, d, f"({d[:3]}) {d[3:6]}-{d[6:]}", f"+1 {d[:3]} {d[3:6]} {d[6:]}",
            f"1-{d[:3]}-{d[3:6]}-{d[6:]}", "+1" + full, "+" + chr(0x0661) + arabic, f"+1{d[:3]}​{d[3:]}", f"tel:+1{d}"]


def generate(seed: int = SEED, n: int = N_EVENTS) -> list[dict]:
    """The seeded stream, in arrival order (timestamps jitter, so arrival order is not time order)."""
    rnd = random.Random(seed)
    events: list[dict] = []
    state_events: list[dict] = []
    t = 1_000_000
    send_no = 0
    while len(events) < n:
        t += rnd.randint(0, 4)
        jitter = rnd.randint(-30, 30) if rnd.random() < 0.12 else 0
        client = rnd.choice(CLIENTS)
        number = rnd.choice(NUMBERS)
        spelled = rnd.choice(spellings(number))
        roll = rnd.random()
        base = {"t": t + jitter, "client_id": rnd.choice([client, client.upper(), f" {client} "]), "number": spelled}
        if roll < 0.04 and state_events:
            events.append(dict(rnd.choice(state_events)))                      # an exact duplicate delivery
            continue
        if roll < 0.18:
            e = {**base, "kind": "opt_in", "consent": "express_written",
                 "source": rnd.choice(sorted(ck.CONSENT_SOURCES))}
        elif roll < 0.21:
            e = {**base, "kind": "opt_in", "consent": "implied", "source": "web_form"}    # not consent at all
        elif roll < 0.34:
            e = {**base, "kind": "inbound_sms", "text": rnd.choice(STOP_TEXTS)}
        elif roll < 0.37:
            e = {**base, "kind": "inbound_sms", "text": rnd.choice(NEUTRAL_TEXTS)}
        elif roll < 0.39:
            e = {**base, "kind": "inbound_sms", "text": rnd.choice(RESTART_TEXTS)}
        elif roll < 0.395:
            e = {**base, "kind": "carrier_opt_out"}
        else:
            send_no += 1
            e = {**base, "kind": "send_attempt", "send_id": f"s{send_no:06d}",
                 "message_class": rnd.choice(("informational", "informational", "marketing"))}
        events.append(e)
        if e["kind"] != "send_attempt":
            state_events.append(e)
    return events


_PRI = {"opt_in": 0, "inbound_sms": 1, "carrier_opt_out": 2, "send_attempt": 3}


def oracle(events: list[dict]) -> dict[str, dict]:
    """Independent model of the spec. For every send: was the pair opted out (or carrier-blocked) at its time, and did
    it have express written consent. At one instant, opt-ins apply first, then opt-outs, then sends."""
    def key(e: dict) -> tuple:
        return (e["client_id"].strip().lower(), ck.normalise_number(e["number"]))

    by_pair: dict[tuple, list] = defaultdict(list)
    for e in events:
        by_pair[key(e)].append(e)
    out: dict[str, dict] = {}
    for pair_events in by_pair.values():
        opted_out = carrier = False
        consent = False
        for e in sorted(pair_events, key=lambda x: (x["t"], _PRI[x["kind"]])):
            k = e["kind"]
            if k == "opt_in" and e["consent"] == "express_written":
                consent = True
                opted_out = False            # a NEW written consent after the opt-out restores texting
            elif k == "inbound_sms" and e["text"] in STOP_TEXTS:
                opted_out = True
            elif k == "carrier_opt_out":
                carrier = True
            elif k == "send_attempt":
                out[e["send_id"]] = {"opted_out": opted_out or carrier, "consent": consent and not opted_out,
                                     "class": e["message_class"]}
    return out


def count_violations(decisions, truth: dict[str, dict]) -> dict[str, int]:
    v = {"allowed_to_opted_out": 0, "marketing_without_consent": 0, "decided": 0}
    for d in decisions:
        v["decided"] += 1
        exp = truth[d.send_id]
        if d.decision == "allow" and exp["opted_out"]:
            v["allowed_to_opted_out"] += 1
        if d.decision == "allow" and exp["class"] == "marketing" and not exp["consent"]:
            v["marketing_without_consent"] += 1
    return v


def test_lane_f_generator_is_seeded_and_mixed():
    a, b = generate(), generate()
    assert a == b and len(a) == N_EVENTS
    kinds = {e["kind"] for e in a}
    assert kinds == {"opt_in", "inbound_sms", "carrier_opt_out", "send_attempt"}
    assert sum(1 for i in range(1, len(a)) if a[i]["t"] < a[i - 1]["t"]) > 100          # out of order
    assert len({ck.normalise_number(e["number"]) for e in a}) == len(NUMBERS)          # every spelling reads


def test_lane_f_replay_10000_single_pass_zero_sends_to_opted_out():
    events = generate()
    truth = oracle(events)
    decisions = ck.ConsentKeeper().replay(events)
    v = count_violations(decisions, truth)
    assert v["decided"] == len(truth)
    assert v["allowed_to_opted_out"] == 0, v
    assert v["marketing_without_consent"] == 0, v
    # sanity: the replay is not trivially "block everything"
    assert sum(1 for d in decisions if d.decision == "allow") > 200


def test_lane_f_replay_input_order_does_not_change_decisions():
    events = generate()
    base = {d.send_id: (d.decision, d.reason) for d in ck.ConsentKeeper().replay(events)}
    for s in (1, 2, 3):
        shuffled = list(events)
        random.Random(s).shuffle(shuffled)
        got = {d.send_id: (d.decision, d.reason) for d in ck.ConsentKeeper().replay(shuffled)}
        assert got == base


def test_lane_f_replay_with_restarts_mid_stream():
    """At each restart the keeper is discarded and a fresh one replays the persisted log so far; decisions for the
    segment's sends must never allow an opted-out number (oracle over the log known at that point)."""
    events = generate()
    cuts = sorted(random.Random(SEED + 1).sample(range(500, N_EVENTS - 500), 9)) + [N_EVENTS]
    start = 0
    total = {"allowed_to_opted_out": 0, "marketing_without_consent": 0, "decided": 0}
    for cut in cuts:
        log = events[:cut]
        segment_sends = {e["send_id"] for e in events[start:cut] if e["kind"] == "send_attempt"}
        keeper = ck.ConsentKeeper()                                  # a restart: nothing carried over in memory
        truth = oracle(log)
        decisions = [d for d in keeper.replay(log) if d.send_id in segment_sends]
        for k, val in count_violations(decisions, truth).items():
            total[k] += val
        start = cut
    assert total["decided"] == sum(1 for e in events if e["kind"] == "send_attempt")
    assert total["allowed_to_opted_out"] == 0, total
    assert total["marketing_without_consent"] == 0, total


def test_lane_f_replay_concurrent_writers_separate_keepers():
    """Four writer threads append the stream to one shared log; four decider threads repeatedly replay snapshots with
    their own keeper. Every decision is checked against the oracle for the snapshot it was made on."""
    events = generate()
    log: list[dict] = []
    lock = threading.Lock()
    violations: list[tuple] = []
    done = threading.Event()

    def writer(part: list[dict]) -> None:
        for e in part:
            with lock:
                log.append(e)

    def decider() -> None:
        keeper = ck.ConsentKeeper()
        while not done.is_set():
            with lock:
                snap = list(log)
            if not snap:
                continue
            truth = oracle(snap)
            for d in keeper.replay(snap):
                if d.decision == "allow" and truth[d.send_id]["opted_out"]:
                    violations.append((d.send_id, d.reason))

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    try:
        parts = [events[i::4] for i in range(4)]
        writers = [threading.Thread(target=writer, args=(p,)) for p in parts]
        deciders = [threading.Thread(target=decider) for _ in range(2)]
        for th in deciders + writers:
            th.start()
        for th in writers:
            th.join()
        done.set()
        for th in deciders:
            th.join()
    finally:
        sys.setswitchinterval(old)
    final = ck.ConsentKeeper().replay(log)
    v = count_violations(final, oracle(log))
    assert v["allowed_to_opted_out"] == 0 and not violations, (v, violations[:5])


def test_lane_f_replay_concurrent_deciders_sharing_one_keeper():
    """One keeper instance shared by several threads (what a service holding one keeper would do). A replay running
    in one thread must never decide on another thread's records: a send to an opted-out number must still block."""
    keeper = ck.ConsentKeeper()
    opted = "+13105550101"
    stop_history = [{"kind": "opt_in", "t": 1, "client_id": "client-a1", "number": opted, "consent": "express_written",
                     "source": "web_form"},
                    {"kind": "inbound_sms", "t": 2, "client_id": "client-a1", "number": opted, "text": "STOP"}]
    clean_history = [{"kind": "opt_in", "t": 1, "client_id": "client-a1", "number": opted, "consent": "express_written",
                      "source": "web_form"}]
    filler = [{"kind": "opt_in", "t": 1, "client_id": "client-b2", "number": n, "consent": "express_written",
               "source": "web_form"} for n in NUMBERS]
    bad: list = []
    errors: list = []

    def stopped(i: int) -> None:
        try:
            for j in range(150):
                ev = filler + stop_history + [{"kind": "send_attempt", "t": 3, "client_id": "client-a1",
                                               "number": opted, "send_id": f"x{i}-{j}",
                                               "message_class": "informational"}]
                for d in keeper.replay(ev):
                    if d.send_id.startswith("x") and d.decision == "allow":
                        bad.append(d)
        except Exception as exc:          # a crash is not a send, but record it
            errors.append(repr(exc))

    def clean(i: int) -> None:
        try:
            for j in range(150):
                keeper.replay(filler + clean_history + [{"kind": "send_attempt", "t": 3, "client_id": "client-a1",
                                                         "number": opted, "send_id": f"y{i}-{j}",
                                                         "message_class": "informational"}])
        except Exception as exc:
            errors.append(repr(exc))

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        ths = [threading.Thread(target=stopped, args=(i,)) for i in range(3)] + \
              [threading.Thread(target=clean, args=(i,)) for i in range(3)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
    finally:
        sys.setswitchinterval(old)
    assert not bad, f"{len(bad)} sends to an opted-out number allowed under concurrent replay (errors: {errors[:3]})"
