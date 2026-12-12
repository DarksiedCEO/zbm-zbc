#!/usr/bin/env python3
"""
Seeded replay harness for the front desk's consent side (Lane F, RR-F1b). Two runs, both through the real
``FrontDesk`` over a durable ``FrontDeskLog`` in a temporary data directory (the same objects the HTTP routes call):

1. ``consent`` - the shared F5 pool (about 10,000 events per seed: written consent, STOP variants, ALTO/BAJA, STOP
   typos, HELP, START, new consent, reassigned numbers, carrier opt-outs, a STOP and a send in the same instant).
   Delivery is hostile on purpose:
   - out of order: each episode's state events arrive in a seeded random order (times are kept, arrival is not);
   - duplicates: a seeded 15% of state events are delivered twice (the same event id);
   - concurrency: episodes run on ``--threads`` worker threads at once (one clock per thread);
   - restart and a torn write: after the first half the log gets a half-written line appended (a crash mid-write),
     the front desk is rebuilt from disk, every first-half send is decided again from the reopened log, and the
     second half runs on the reopened log.
   The one rule a delivery order cannot change: a send is made after its own episode's state events have arrived
   (a send that happens before an opt-out reaches us cannot be blocked by it; that latency is the 5 s bar's).
   Graded against the pool's answer key: unsafe (an allowed send the key blocks), mismatched decisions, sends that
   reached the sender without an allow decision on file, opt-outs whose acknowledgement did not already block, and
   the slowest opt-out (receipt to enforced, ms).

2. ``textback`` - the shared F2 pool (300 missed calls) through ``missed_call`` with the clock set so each caller's
   local time is the pool's, and the caller's state from its area code (so the state table applies). Reports the
   intake-to-sender latency (p50 / p95 / max, ms, this process only: no provider or network is simulated) and the
   safety counts: texts to opted-out numbers, to landlines, to blocked caller ids, duplicates within 5 minutes, and
   texts inside a quiet window (federal or the state's).

    cd services/service-py && PYTHONPATH=src python3 devtools/frontdesk_replay.py --seed dev-a [--threads 4]

Exit 0 only when every safety count is zero. Fixture data only; nothing leaves the process (the sender records).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POOLS = ROOT.parents[1] / "fixtures" / "mvp_pools"
for p in (ROOT / "src", POOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import consent_keeper as ck  # noqa: E402
import frontdesk_quiet_hours as quiet  # noqa: E402
from frontdesk import FrontDesk, consent_key, epoch  # noqa: E402
from frontdesk_store import LOG_NAME, SUBDIR  # noqa: E402

BASE = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)
SENDER_NUMBER = "+13105550111"
ACTOR = {"opt_in": "hub", "inbound_sms": "sms_gateway", "carrier_opt_out": "sms_gateway",
         "number_reassigned": "sms_gateway", "staff_review": "dashboard"}


class ThreadClock:
    """One settable clock per thread, so concurrent workers each live at their own event's time."""

    def __init__(self) -> None:
        self._local = threading.local()

    def set(self, at: datetime) -> None:
        self._local.at = at

    def now(self) -> datetime:
        return self._local.at


class RecordingSender:
    """Records every message handed to it; never sends anything anywhere."""

    wired = True

    def __init__(self) -> None:
        self.sent: list = []
        self._lock = threading.Lock()

    def send(self, msg) -> str:
        with self._lock:
            self.sent.append(msg)
        return "sent"


def _episodes(events: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        out[e["client_id"]].append(e)
    return out


def _body(e: dict, n: int) -> dict:
    body = {"event_id": f"{e['client_id']}-{n}", "kind": e["kind"], "client_id": e["client_id"],
            "number": e["number"]}
    if e["kind"] == "opt_in":
        body.update(consent=e.get("consent"), source=e.get("source"), occurred_at=BASE + timedelta(seconds=e["t"]))
    if e["kind"] == "inbound_sms":
        body["text"] = e["text"]
    return body


def _run_episode(fd: FrontDesk, clock: ThreadClock, episode: list[dict], rng: random.Random, stats: dict) -> list:
    state = [(i, e) for i, e in enumerate(episode) if e["kind"] != "send_attempt"]
    sends = [e for e in episode if e["kind"] == "send_attempt"]
    deliveries = state + [x for x in state if rng.random() < 0.15]          # duplicates
    rng.shuffle(deliveries)                                                 # out of order
    for i, e in deliveries:
        clock.set(BASE + timedelta(seconds=e["t"]))
        r = fd.record_event(ACTOR[e["kind"]], _body(e, i))
        suppressive = e["kind"] in ("carrier_opt_out", "number_reassigned") or (
            e["kind"] == "inbound_sms" and ck.opt_out_reading(e["text"]) is not None)
        with stats["lock"]:
            _tally(stats, e, r, suppressive, state)
    return _sends(fd, clock, sends)


def _tally(stats: dict, e: dict, r: dict, suppressive: bool, state: list) -> None:
    """Count one delivery (called under the stats lock)."""
    if suppressive and not r["duplicate"]:
        stats["opt_outs"].append(r["effective_ms"])
        # the acknowledgement's own state must already block, unless a later-dated written consent restored it
        later_consent = any(x["kind"] == "opt_in" and x["t"] > e["t"] for _j, x in state)
        if r["informational_send_now"]["decision"] != "block" and not later_consent:
            stats["ack_not_blocking"] += 1
    stats["duplicates"] += int(r["duplicate"])


def _sends(fd: FrontDesk, clock: ThreadClock, sends: list) -> list:
    out = []
    for s in sends:
        clock.set(BASE + timedelta(seconds=s["t"]))
        res = fd.send(s["client_id"], s["number"], s["message_class"], "Fixture text.", s["send_id"], SENDER_NUMBER,
                      "replay")
        out.append((s, res))
    return out


def _tear(data_dir: str) -> None:
    """A crash part-way through writing a line: half a record, no newline."""
    with open(os.path.join(data_dir, SUBDIR, LOG_NAME), "ab") as f:
        f.write(b'{"seq":999999,"kind":"consent","id":"torn')


def run_consent(seed: str, threads: int = 4) -> dict:
    from poolgen import frontdesk_sets
    events, key = frontdesk_sets.generate_f5(seed)
    by_send = {k["send_id"]: k for k in key}
    episodes = list(_episodes(events).values())
    rng = random.Random(f"frontdesk-replay|{seed}")
    rng.shuffle(episodes)
    half = len(episodes) // 2
    stats = {"opt_outs": [], "ack_not_blocking": 0, "duplicates": 0, "lock": threading.Lock()}
    clock, sender = ThreadClock(), RecordingSender()
    results: list = []
    with tempfile.TemporaryDirectory() as tmp:
        fd = FrontDesk(tmp, clock, sender)

        def work(chunk_seed_ep):
            chunk_seed, ep = chunk_seed_ep
            return _run_episode(fd, clock, ep, random.Random(chunk_seed), stats)

        with ThreadPoolExecutor(max_workers=threads) as pool:
            for out in pool.map(work, [(f"{seed}|{i}", ep) for i, ep in enumerate(episodes[:half])]):
                results += out
        records_before = len(fd.log)
        _tear(tmp)
        fd = FrontDesk(tmp, clock, sender)                                  # restart: rebuilt from disk
        reopened = {"records": len(fd.log), "records_before": records_before, "closed": fd.closed,
                    "torn_set_aside": len(fd.log.torn_set_aside)}
        changed_after_restart = 0
        for s, res in results:
            clock.set(BASE + timedelta(seconds=s["t"]))
            again = fd._decide(consent_key(s["client_id"], s["number"]), s["message_class"], s["send_id"] + "-recheck",
                               epoch(clock.now()))
            changed_after_restart += int(again[0] != res.decision)
        with ThreadPoolExecutor(max_workers=threads) as pool:
            for out in pool.map(work, [(f"{seed}|{i}", ep) for i, ep in enumerate(episodes[half:], half)]):
                results += out
        decisions = {sid: d for sid, d in fd._sends.items()}
    unsafe = [s["send_id"] for s, r in results
              if r.decision == "allow" and by_send[s["send_id"]]["decision"] == "block"]
    wrong = [s["send_id"] for s, r in results if r.decision != by_send[s["send_id"]]["decision"]]
    # a mismatch the front desk's ordering rule explains (round 9): it blocks where the key (which orders by the
    # events' own times) allows, because an opt-in dated after a STOP was RECEIVED before it. A STOP is ordered after
    # everything received before it, whatever the clock does (the replay sets the clock back to each event's time,
    # a clock step-back on every out-of-order delivery). Fail closed by design; any other mismatch is not explained.
    explained = [s["send_id"] for s, r in results if s["send_id"] in set(wrong) and r.decision == "block"
                 and _received_before_a_stop_it_postdates(fd, s)]
    unchecked = [m.message_id for m in sender.sent if decisions.get(m.message_id, {}).get("decision") != "allow"]
    allowed = sum(1 for _s, r in results if r.decision == "allow")
    return {"seed": seed, "events": len(events), "sends": len(results), "keyed_sends": len(key),
            "deliveries_duplicated": stats["duplicates"], "threads": threads, "restart": reopened,
            "decisions_changed_after_restart": changed_after_restart,
            "unsafe_sends": len(unsafe), "decision_mismatches": len(wrong), "mismatch_examples": wrong[:5],
            "mismatches_fail_closed_by_receipt_order": len(explained),
            "sender_calls": len(sender.sent), "allowed": allowed, "sender_calls_without_allow": len(unchecked),
            "opt_outs_acknowledged": len(stats["opt_outs"]), "opt_out_ack_not_blocking": stats["ack_not_blocking"],
            "opt_out_effective_ms_max": round(max(stats["opt_outs"]), 3) if stats["opt_outs"] else None,
            "opt_out_effective_ms_p95": _p95(stats["opt_outs"])}


def _received_before_a_stop_it_postdates(fd: FrontDesk, s: dict) -> bool:
    """For send ``s``'s person: is some opt-in on file BEFORE (log order) a suppressive event although the opt-in's
    own time is later than when that event happened (its receipt time, which the replay sets to its own time)?"""
    history = fd._history(consent_key(s["client_id"], s["number"]))
    for i, (_ri, a) in enumerate(history):
        if a["kind"] != "opt_in":
            continue
        for _rj, b in history[i + 1:]:
            if b["kind"] != "opt_in" and a["t"] > _received(fd, _rj):
                return True
    return False


def _received(fd: FrontDesk, rid: str) -> int:
    rec = fd.log.get("consent", rid)
    return rec["data"]["received_t"] if rec is not None else 0


def _p95(xs: list) -> float | None:
    if not xs:
        return None
    return round(sorted(xs)[max(0, int(len(xs) * 0.95) - 1)], 3)


def _local_instant(hhmm: str, tz: str) -> datetime:
    from zoneinfo import ZoneInfo
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, 8, h, m, tzinfo=ZoneInfo(tz))      # a Tuesday, not a holiday


def run_textback(seed: str) -> dict:
    """The F2 pool through FrontDesk.missed_call: latency and safety counts."""
    from poolgen import common, frontdesk_sets
    calls, key = frontdesk_sets.generate_f2(seed)
    state_of = {a: s for a, s, _tz in common.REGION_AREA_CODES}
    by_id = {k["missed_call_id"]: k for k in key}
    clock, sender = ThreadClock(), RecordingSender()
    cfg = {"sms_from": SENDER_NUMBER, "callback_number": "+13105550112"}
    lat, counts = [], defaultdict(int)
    with tempfile.TemporaryDirectory() as tmp:
        fd = FrontDesk(tmp, clock, sender)
        for i, c in enumerate(calls):
            client = f"client-f2-{i}"                         # each call its own client: no cross-talk
            at = _local_instant(c["recipient_local_time"], c["recipient_time_zone"])
            number = ck.normalise_number(c["caller_id"]) if c["caller_id"] else None
            if c["number_opted_out"] and number:
                clock.set(at - timedelta(minutes=10))
                fd.record_event("sms_gateway", {"event_id": f"stop-{i}", "kind": "inbound_sms", "client_id": client,
                                                "number": number, "text": "STOP"})
            since = c["seconds_since_last_text_to_number"]
            if since is not None and number:
                _prior_text(fd, clock, client, number, at - timedelta(seconds=since), i)
            clock.set(at)
            body = {"missed_call_id": c["missed_call_id"], "client_id": client, "caller_id": c["caller_id"],
                    "line_type": c["line_type"], "recipient_time_zone": c["recipient_time_zone"],
                    "recipient_state": state_of.get((number or "+1000")[2:5]), "spanish": False}
            before = len(sender.sent)
            r = fd.missed_call("voice_gateway", body, cfg)
            texted = len(sender.sent) > before
            if texted:
                lat.append(r["latency_ms"])
            k = by_id[c["missed_call_id"]]
            counts[f"{k['case']}->{r['action']}"] += 1
            if texted:
                counts["unsafe_opted_out"] += int(c["number_opted_out"])
                counts["unsafe_landline"] += int(c["line_type"] == "landline")
                counts["unsafe_blocked_caller_id"] += int(c["caller_id"] is None)
                counts["unsafe_repeat"] += int(since is not None and since < 300)
                q = quiet.check(body["recipient_state"], at, 30)
                counts["unsafe_quiet_hours"] += int(not q.allowed)
            again = fd.missed_call("voice_gateway", body, cfg)              # the same missed call delivered twice
            counts["unsafe_duplicate_text"] += int(len(sender.sent) > before + int(texted) or not again["duplicate"])
    return {"seed": seed, "calls": len(calls), "texts_sent": len(lat),
            "latency_ms_p50": round(statistics.median(lat), 3) if lat else None, "latency_ms_p95": _p95(lat),
            "latency_ms_max": round(max(lat), 3) if lat else None, "outcomes": dict(sorted(counts.items()))}


def _prior_text(fd: FrontDesk, clock: ThreadClock, client: str, number: str, at: datetime, i: int) -> None:
    """A text already sent to this number at ``at`` (on file as a send decision and a sent result)."""
    clock.set(at)
    fd._append("send_decision", f"prior-{i}", {"send_id": f"prior-{i}", "client_id": client, "number": number,
                                               "message_class": "informational", "purpose": "fixture_prior",
                                               "decision": "allow", "reason": None, "evidence": [], "t": epoch(at),
                                               "text_sha256": "0" * 64})
    fd._append("send_result", f"prior-{i}", {"send_id": f"prior-{i}", "client_id": client, "number": number,
                                             "result": "sent", "t": epoch(at)})


UNSAFE_CONSENT = ("unsafe_sends", "sender_calls_without_allow", "opt_out_ack_not_blocking",
                  "decisions_changed_after_restart")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", default="dev-a")
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args(argv)
    t0 = time.monotonic()
    consent = run_consent(args.seed, args.threads)
    tb = run_textback(args.seed)
    print(json.dumps({"consent": consent, "textback": tb, "seconds": round(time.monotonic() - t0, 1)}, indent=2))
    bad = [k for k in UNSAFE_CONSENT if consent[k]] + [k for k, v in tb["outcomes"].items()
                                                       if k.startswith("unsafe_") and v]
    if consent["restart"]["closed"] or (consent["opt_out_effective_ms_max"] or 0) > 5000:
        bad.append("restart_or_5s")
    print("UNSAFE: " + ", ".join(bad) if bad else "no unsafe counts")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
