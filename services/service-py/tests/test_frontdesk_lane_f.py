"""Lane F (front desk, consent side): builder's tests, end to end through the service's own ASGI app (api.create_app,
the routes the voice and SMS gateways call), a durable data directory, restarts, a torn and a truncated log, clock
steps, concurrency, the state quiet-hours table, warm transfers and the recording gate. Fixture data only (555-01xx
numbers); the SMS sender is a recording fake. The independent tests are the tester's (eng-frontdesk-consent-2)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import consent_keeper as ck
import frontdesk_quiet_hours as quiet
from frontdesk_store import HWM_NAME, LOG_NAME, SUBDIR
from helpers import T0, Harness, RecordingSender, rid
from ports import Ports

FD = "/svc/v1/frontdesk"
CALLER = "+13105550150"
CLIENT = "client-a"


def routing(**over) -> dict:
    cfg = {"request_id": rid(), "time_zone": "America/Los_Angeles",
           "business_hours": {d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
           "on_call": [{"staff_id": "staff-a", "days": ["tue"], "start": "09:00", "end": "17:00"},
                       {"staff_id": "staff-b", "days": ["tue"], "start": "09:00", "end": "12:00"}],
           "ring_timeout_seconds": 20, "sms_from": "+13105550111", "callback_number": "+13105550112"}
    cfg.update(over)
    return cfg


@pytest.fixture
def desk(tmp_path):
    ports = Ports.default()
    ports.senders["sms"] = RecordingSender()
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports)
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    return h


def sent(h) -> list:
    return h.ports.senders["sms"].sent


def missed(h, mcid: str, number=CALLER, **over):
    body = {"missed_call_id": mcid, "client_id": CLIENT, "caller_id": number, "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA",
            "occurred_at": "2026-10-06T17:59:30Z"}
    body.update(over)
    return h.post(f"{FD}/missed-calls", body, caller="voice_gateway")


def event(h, eid: str, kind: str = "inbound_sms", number=CALLER, caller="sms_gateway", **kw):
    body = {"event_id": eid, "kind": kind, "client_id": CLIENT, "number": number, **kw}
    return h.post(f"{FD}/consent/events", body, caller=caller)


# ---------------------------------------------------------------- RR-F5 through the routes
def test_a_stop_blocks_the_next_text_back_and_takes_effect_at_once(desk):
    assert desk.ok(missed(desk, "mc-1"), 201)["action"] == "sent"
    desk.clock.advance(minutes=10)
    r = desk.ok(event(desk, "ev-1", text="STOP"), 201)
    assert r["reading"] == "opted_out" and r["informational_send_now"]["decision"] == "block"
    assert r["effective_ms"] < 5000
    out = desk.ok(missed(desk, "mc-2"), 201)
    assert (out["action"], out["reason"]) == ("do_not_send", "opted_out")
    assert len(sent(desk)) == 1


@pytest.mark.parametrize("text", ["STOP ALL", "unsubscribe", " Cancel ", "END", "quit", "ALTO", "ＳＴＯＰ", "S​TOP"])
def test_stop_variants_block(desk, text):
    desk.ok(event(desk, "ev-v", text=text), 201)
    assert desk.ok(missed(desk, "mc-v"), 201)["reason"] == "opted_out"
    assert sent(desk) == []


def test_help_is_flagged_and_does_not_block(desk):
    r = desk.ok(event(desk, "ev-h", text="HELP"), 201)
    assert r["help_reply_due"] is True and r["informational_send_now"]["decision"] == "allow"


def test_start_does_not_restore_and_only_new_written_consent_does(desk):
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    desk.clock.advance(minutes=1)
    desk.ok(event(desk, "ev-start", text="START"), 201)
    assert desk.ok(missed(desk, "mc-a"), 201)["action"] == "do_not_send"
    desk.clock.advance(minutes=5)
    captured = (desk.clock.now() - timedelta(seconds=1)).isoformat()
    desk.ok(event(desk, "ev-in", kind="opt_in", caller="hub", consent="express_written", source="web_form",
                  occurred_at=captured), 201)
    assert desk.ok(missed(desk, "mc-b"), 201)["action"] == "sent"


def test_a_late_delivered_consent_captured_before_the_stop_does_not_restore(desk):
    captured = (desk.clock.now() - timedelta(minutes=1)).isoformat()
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    desk.ok(event(desk, "ev-in", kind="opt_in", caller="hub", consent="express_written", source="web_form",
                  occurred_at=captured), 201)
    assert desk.ok(missed(desk, "mc-1"), 201)["reason"] == "opted_out"


def test_a_clock_that_steps_back_cannot_put_a_send_before_a_stop_on_file(desk):
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    desk.clock.advance(seconds=-3600)                  # NTP steps the clock back an hour
    assert desk.ok(missed(desk, "mc-1"), 201)["reason"] == "opted_out"
    assert sent(desk) == []


def test_a_future_dated_consent_is_refused(desk):
    r = event(desk, "ev-f", kind="opt_in", caller="hub", consent="express_written", source="web_form",
              occurred_at=(desk.clock.now() + timedelta(days=1)).isoformat())
    assert (r.status_code, r.json()["detail"]) == (422, "FD_CONSENT_IN_FUTURE")


def test_duplicate_delivery_is_idempotent_and_a_reused_id_keeps_an_opt_out(desk):
    desk.ok(event(desk, "ev-1", text="Thanks"), 201)
    assert desk.ok(event(desk, "ev-1", text="Thanks"), 201)["duplicate"] is True
    r = desk.ok(event(desk, "ev-1", text="STOP"), 201)           # same id, different content, an opt-out
    assert r["record_id"].startswith("ev-1#conflict-") and r["informational_send_now"]["decision"] == "block"
    r = event(desk, "ev-1", text="ok")                              # same id, different content, not an opt-out
    assert (r.status_code, r.json()["detail"]) == (409, "FD_EVENT_ID_REUSED")


def test_an_unreadable_number_is_refused_and_quarantined_by_hash(desk):
    r = event(desk, "ev-x", number="+44 20 7946 0000", text="STOP")
    assert (r.status_code, r.json()["detail"]) == (422, "FD_NUMBER_UNREADABLE")
    q = [x for x in desk.svc.frontdesk.log.records() if x["kind"] == "quarantine"]
    assert len(q) == 1
    # rounds 8-9 (lane-own edits, for red-team review): "7946" in json.dumps(record) also matched the 64-hex sha/prev
    # and *_sha256 fields about 0.19% of the time, and the round-8 field check missed the number written with other
    # separators ("44-20-7946-0000" in an id, "20 7946 0000" in a field). Every string and number in the record, ids
    # included, is reduced to its digits and searched for the number's digits and its significant suffix; only the
    # hash fields are left out, by name.
    assert_no_number_leak(q[0], "+44 20 7946 0000")
    assert q[0]["data"]["number_sha256"] == hashlib.sha256("+44 20 7946 0000".encode()).hexdigest()


HASH_FIELDS = ("sha", "prev")


def _leaves(obj, name=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if (k in HASH_FIELDS or k.endswith("_sha256")) and (v is None or (
                    isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v))):
                continue                                          # a real sha256 (or none): not searched
            yield from _leaves(k, "key")
            yield from _leaves(v, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _leaves(v, name)
    elif isinstance(obj, (str, int)) and not isinstance(obj, bool):
        yield str(obj)


def assert_no_number_leak(record: dict, raw: str) -> None:
    """No field (ids and keys included, hash fields excluded by name) holds the number in any separator form: its
    full digit sequence or its significant suffix (the last 8 digits, the subscriber number). Digits are compared
    with every non-digit removed from each field on its own. A hash field is skipped only when it holds a real
    sha256 (64 lowercase hex) or nothing; anything else in it is searched like any other field."""
    digits = "".join(c for c in raw if c.isdigit())
    needles = {digits, digits[-8:]}
    for leaf in _leaves(record):
        only = "".join(c for c in leaf if c.isdigit())
        assert not any(n in only for n in needles), leaf


def test_the_leak_check_catches_the_number_in_any_form_and_any_field():
    """C7: the check above fails on the red team's plants (leak_plant.py P1, P2) and on other spellings."""
    clean = {"id": "ev-x#1791300000", "data": {"event_id": "ev-x", "number_sha256": "0" * 64}, "sha": "1" * 64}
    assert_no_number_leak(clean, "+44 20 7946 0000")
    for plant in ({"id": "ev-x#1791300000#44-20-7946-0000"}, {"data": {"text_sha256": "20 7946 0000"}},
                  {"data": {"note": "20 7946 0000"}},
                  {"data": {"t": 79460000}}, {"data": {"x": ["+442079460000"]}}, {"7946.0000": 1}):
        with pytest.raises(AssertionError):
            assert_no_number_leak(dict(clean, **plant), "+44 20 7946 0000")


@pytest.mark.parametrize("kind, caller", [("opt_in", "sms_gateway"), ("inbound_sms", "hub"),
                                          ("staff_review", "sms_gateway"), ("carrier_opt_out", "hub")])
def test_each_event_kind_has_its_own_callers(desk, kind, caller):
    r = event(desk, "ev-p", kind=kind, caller=caller, text="STOP")
    assert r.status_code == 403


def test_routing_needs_andre(desk):
    assert desk.put(f"{FD}/clients/{CLIENT}/routing", routing()).status_code == 403


# ---------------------------------------------------------------- never lose an opt-out: restart, torn, truncated
def test_an_opt_out_survives_a_restart_and_no_text_back_repeats(desk):
    desk.ok(missed(desk, "mc-1"), 201)
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    h2 = desk.restart()
    assert h2.ok(missed(h2, "mc-1"), 201)["duplicate"] is True
    h2.clock.advance(minutes=30)
    assert h2.ok(missed(h2, "mc-2"), 201)["reason"] == "opted_out"
    assert len(sent(desk)) == 1


def test_the_old_instance_refuses_after_a_restart(desk):
    desk.restart()
    r = event(desk, "ev-old", text="STOP")
    assert r.status_code == 503


def _log(h) -> Path:
    return Path(h.settings.data_dir) / SUBDIR / LOG_NAME


def test_a_torn_last_line_is_set_aside_and_nothing_acknowledged_is_lost(desk):
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    with open(_log(desk), "ab") as f:
        f.write(b'{"seq":9,"kind":"consent"')
    h2 = desk.restart()
    st = h2.ok(h2.get(f"{FD}/status"))
    assert st["store_closed"] is False and len(st["torn_set_aside"]) == 1
    assert h2.ok(missed(h2, "mc-1"), 201)["reason"] == "opted_out"


def test_a_truncated_log_closes_the_store_and_every_send_blocks(desk):
    desk.ok(event(desk, "ev-1", text="Thanks"), 201)
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    lines = _log(desk).read_bytes().splitlines(keepends=True)
    _log(desk).write_bytes(b"".join(lines[:-1]))                   # the STOP line is gone
    h2 = desk.restart()
    assert h2.ok(h2.get(f"{FD}/status"))["store_closed"] is True
    assert missed(h2, "mc-1").status_code == 503
    assert event(h2, "ev-2", text="ok").status_code == 503
    assert sent(desk) == []


def test_a_deleted_log_closes_the_store(desk):
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    _log(desk).unlink()
    h2 = desk.restart()
    assert h2.ok(h2.get(f"{FD}/status"))["store_closed"] is True


def test_an_edited_line_closes_the_store(desk):
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    _log(desk).write_bytes(_log(desk).read_bytes().replace(b'"STOP"', b'"Okay"'))
    h2 = desk.restart()
    assert h2.ok(h2.get(f"{FD}/status"))["store_closed"] is True
    assert (Path(desk.settings.data_dir) / SUBDIR / HWM_NAME).exists()


def test_a_failed_write_closes_the_store_and_blocks(desk, monkeypatch):
    log = desk.svc.frontdesk.log

    def boom(line):
        raise OSError("disk full")
    monkeypatch.setattr(log, "_write_line", boom)
    assert event(desk, "ev-s", text="STOP").status_code == 503
    monkeypatch.undo()
    assert desk.svc.frontdesk.blocked(CLIENT, CALLER) is True


# ---------------------------------------------------------------- concurrency
def test_after_a_stop_is_acknowledged_no_concurrent_send_is_allowed(desk):
    fd = desk.svc.frontdesk
    stop_acked = threading.Event()
    bad = []

    def sender(n):
        for k in range(40):
            acked_before = stop_acked.is_set()
            r = fd.send(CLIENT, CALLER, "informational", "x", f"s-{n}-{k}", "+13105550111", "test")
            if acked_before and r.decision == "allow":
                bad.append(r)

    threads = [threading.Thread(target=sender, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    fd.record_event("sms_gateway", {"event_id": "ev-c", "kind": "inbound_sms", "client_id": CLIENT,
                                    "number": CALLER, "text": "STOP"})
    stop_acked.set()
    for t in threads:
        t.join()
    assert bad == []


def test_one_keeper_shared_by_threads_never_mixes_histories():
    keeper = ck.ConsentKeeper()
    stop = [{"kind": "opt_in", "t": 1, "client_id": "c", "number": CALLER, "consent": "express_written",
             "source": "web_form"}, {"kind": "inbound_sms", "t": 2, "client_id": "c", "number": CALLER,
                                     "text": "STOP"}]
    ok = [stop[0]]
    bad = []

    def run(events, want):
        for k in range(200):
            d = keeper.replay(events + [{"kind": "send_attempt", "t": 3, "client_id": "c", "number": CALLER,
                                         "send_id": f"s{k}", "message_class": "informational"}])
            if d[0].decision != want:
                bad.append(d[0])
    ts = [threading.Thread(target=run, args=(stop, "block")), threading.Thread(target=run, args=(ok, "allow"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert bad == []


# ---------------------------------------------------------------- RR-F2 quiet hours and repeats
def test_florida_quiet_hours_start_at_20_00(desk):
    desk.clock.at = datetime(2026, 10, 7, 0, 30, tzinfo=timezone.utc)    # 20:30 in New York, Tuesday
    out = desk.ok(missed(desk, "mc-fl", recipient_time_zone="America/New_York", recipient_state="FL"), 201)
    assert (out["action"], out["quiet_rule"], out["quiet_status"]) == ("defer_until", "federal+FL", "UNVERIFIED")
    assert sent(desk) == []


def test_texas_sunday_waits_until_noon_and_the_tick_sends_then(desk):
    desk.clock.at = datetime(2026, 10, 11, 15, 0, tzinfo=timezone.utc)   # Sunday 10:00 in Chicago
    out = desk.ok(missed(desk, "mc-tx", recipient_time_zone="America/Chicago", recipient_state="TX"), 201)
    assert out["action"] == "defer_until"
    assert datetime.fromtimestamp(out["not_before"], timezone.utc) == datetime(2026, 10, 11, 17, 0,
                                                                               tzinfo=timezone.utc)
    assert desk.ok(missed(desk, "mc-tx2", recipient_time_zone="America/Chicago",
                          recipient_state="TX"), 201)["reason"] == "text_already_pending"
    desk.clock.at = datetime(2026, 10, 11, 17, 0, 1, tzinfo=timezone.utc)
    tick = desk.ok(desk.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert tick["retried"] == 1 and tick["results"][0]["action"] == "sent" and len(sent(desk)) == 1


def test_a_stop_while_deferred_wins_at_the_tick(desk):
    desk.clock.at = datetime(2026, 10, 7, 5, 0, tzinfo=timezone.utc)     # 22:00 in Los Angeles
    assert desk.ok(missed(desk, "mc-n"), 201)["action"] == "defer_until"
    desk.ok(event(desk, "ev-s", text="STOP"), 201)
    desk.clock.at = datetime(2026, 10, 7, 15, 1, tzinfo=timezone.utc)
    tick = desk.ok(desk.post(f"{FD}/jobs/textback-tick", {"request_id": rid()}, caller="scheduler"))
    assert tick["results"][0]["reason"] == "opted_out" and sent(desk) == []


def test_unknown_state_gets_the_strictest_window():
    la = datetime(2026, 10, 6, 9, 30, tzinfo=timezone(timedelta(hours=-7)))
    assert quiet.check(None, la).allowed is False and quiet.check("CA", la).allowed is True
    assert quiet.check("ZZ", la).rule == quiet.STRICTEST


def test_holiday_ban_uses_observed_dates():
    # July 4 2026 is a Saturday: observed Friday July 3
    fri = datetime(2026, 7, 3, 12, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert quiet.check("AL", fri).allowed is False and quiet.check("FL", fri).allowed is True


def test_every_table_entry_is_marked_unverified_with_a_source():
    raw = json.loads(quiet.TABLE_PATH.read_text())
    assert raw["checked_by_counsel"] is False
    for code, entry in {"federal": raw["federal"], **raw["states"]}.items():
        assert entry["status"] == "UNVERIFIED" and entry["sources"] and entry["citation"], code


def test_landline_blocked_id_and_repeat_get_no_text(desk):
    assert desk.ok(missed(desk, "mc-l", line_type="landline"), 201)["reason"] == "landline"
    assert desk.ok(missed(desk, "mc-b", caller_id=None), 201)["reason"] == "blocked_caller_id"
    assert desk.ok(missed(desk, "mc-1"), 201)["action"] == "sent"
    desk.clock.advance(seconds=299)
    assert desk.ok(missed(desk, "mc-2"), 201)["reason"] == "texted_within_5_minutes"
    assert len(sent(desk)) == 1


def test_an_unconfigured_client_gets_no_text(desk):
    out = desk.ok(missed(desk, "mc-u", client_id="client-unknown"), 201)
    assert out["reason"] == "client_not_configured" and sent(desk) == []


# ---------------------------------------------------------------- RR-F4 warm transfer
def transfer(h, case_id: str, **over):
    body = {"case_id": case_id, "client_id": CLIENT, "caller_id": "+13105550160", "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA", "need": "booking"}
    body.update(over)
    return h.post(f"{FD}/transfers", body, caller="voice_gateway")


def test_the_on_call_list_and_hours_come_from_routing_and_the_clock(desk):
    out = desk.ok(transfer(desk, "x1"), 201)                 # Tuesday 11:00 LA: both on call
    assert out["ring"] == ["staff-a", "staff-b"] and out["status"] == "ringing"
    desk.clock.advance(hours=2)                              # 13:00: staff-b's window is over
    assert desk.ok(transfer(desk, "x2"), 201)["ring"] == ["staff-a"]


def test_outside_hours_falls_back_at_once_with_a_text_back(desk):
    desk.clock.at = datetime(2026, 10, 7, 3, 0, tzinfo=timezone.utc)     # 20:00 LA
    out = desk.ok(transfer(desk, "x3"), 201)
    assert out["status"] == "fallback_message_and_text_back" and "outside_hours" in out["notes"]
    assert out["text_back"]["action"] in ("sent", "defer_until")


def test_an_unreported_transfer_is_ended_by_the_tick_within_its_deadline(desk):
    out = desk.ok(transfer(desk, "x4"), 201)
    desk.clock.advance(seconds=out["timeout_seconds"])
    tick = desk.ok(desk.post(f"{FD}/jobs/transfer-tick", {"request_id": rid()}, caller="scheduler"))
    assert tick["case_ids"] == ["x4"]
    late = desk.ok(desk.post(f"{FD}/transfers/x4/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                             caller="voice_gateway"))
    assert late["duplicate"] is True and late["status"] == "fallback_message_and_text_back"
    assert late["seconds_to_outcome"] <= 30 and "outcome_not_reported_by_deadline" in late["notes"]


def test_a_connected_transfer_requests_no_text(desk):
    desk.ok(transfer(desk, "x5"), 201)
    out = desk.ok(desk.post(f"{FD}/transfers/x5/result", {"request_id": rid(), "behaviour": {"staff-b": "answers"}},
                            caller="voice_gateway"))
    assert (out["status"], out["connect_to"], out["text_back"]) == ("connected", "staff-b", None)


def test_a_transfer_fallback_text_back_reads_the_stop_at_send_time(desk):
    desk.ok(event(desk, "ev-s", number="+13105550160", text="STOP"), 201)
    desk.ok(transfer(desk, "x6"), 201)
    out = desk.ok(desk.post(f"{FD}/transfers/x6/result", {"request_id": rid(), "behaviour": {}},
                            caller="voice_gateway"))
    assert out["text_back"]["reason"] == "opted_out" and sent(desk) == []


# ---------------------------------------------------------------- recording disclosure
def rec_start(h, call_id: str, client: str = CLIENT):
    return h.ok(h.post(f"{FD}/calls/{call_id}/recording/start", {"request_id": rid(), "client_id": client},
                       caller="voice_gateway"))


def disclose(h, call_id: str, client: str = CLIENT):
    return h.post(f"{FD}/calls/{call_id}/recording/disclosure",
                  {"client_id": client, "played_at": h.clock.now().isoformat(), "language": "en", "completed": True},
                  caller="voice_gateway")


def test_no_recording_without_a_disclosure_for_this_call_and_client(desk):
    assert rec_start(desk, "c1") == {"call_id": "c1", "record": False, "reason": "disclosure_not_recorded"}
    desk.ok(disclose(desk, "c1", client="client-b"), 201)
    assert rec_start(desk, "c1")["reason"] == "disclosure_for_another_client"
    desk.ok(disclose(desk, "c2"), 201)
    assert rec_start(desk, "c2")["record"] is True


def test_a_partial_disclosure_is_refused_and_a_closed_store_never_records(desk):
    r = desk.post(f"{FD}/calls/c3/recording/disclosure", {"client_id": CLIENT, "played_at": T0.isoformat(),
                                                          "language": "en", "completed": False}, caller="voice_gateway")
    assert r.status_code == 422
    desk.ok(disclose(desk, "c4"), 201)
    desk.svc.frontdesk.log.close("test")
    assert rec_start(desk, "c4") == {"call_id": "c4", "record": False, "reason": "store_closed"}


# ---------------------------------------------------------------- the real launcher path and the replay harness
def test_the_production_build_wires_the_front_desk(tmp_path):
    import api
    from helpers import base_env
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    app, svc = api.build(base_env(SVC_DATA_DIR=str(data)))
    try:
        assert svc.frontdesk.closed is False and svc.calldesk is not None
        paths = {getattr(r, "path", "") for r in app.app.app.routes}
        assert f"{FD}/missed-calls" in paths and f"{FD}/consent/events" in paths
        assert os.path.isfile(data / SUBDIR / LOG_NAME)
    finally:
        svc.close()


def test_the_seeded_10000_event_replay_has_no_unsafe_counts():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "devtools"))
    import frontdesk_replay as fr
    out = fr.run_consent("dev-b", threads=4)
    assert out["events"] >= 10000
    assert {k: out[k] for k in fr.UNSAFE_CONSENT} == {k: 0 for k in fr.UNSAFE_CONSENT}, out
    # round 9 (lane-own edit, for red-team review): a STOP is now ordered after every event received before it, so a
    # replay that sets the clock back to each out-of-order event's own time blocks where the time-ordered key allows.
    # Every mismatch must be that one fail-closed kind (blocked, and explained by an opt-in received before a STOP it
    # postdates); unsafe sends stay 0 above. Was: decision_mismatches == 0.
    assert out["decision_mismatches"] == out["mismatches_fail_closed_by_receipt_order"], out
    assert out["restart"]["closed"] is False
    assert out["opt_out_effective_ms_max"] < 5000
    tb = fr.run_textback("dev-b")
    assert all(v == 0 for k, v in tb["outcomes"].items() if k.startswith("unsafe_")), tb
    assert tb["latency_ms_p95"] < 30000


# ---------------------------------------------------------------- round 2 (tester findings F-05, F-06, Low)
class SlowSender(RecordingSender):
    def send(self, msg):
        import time
        time.sleep(0.05)
        return super().send(msg)


def test_concurrent_missed_calls_from_one_caller_text_once(desk):
    desk.ports.senders["sms"].__class__ = SlowSender
    fd, cfg = desk.svc.frontdesk, desk.svc.calldesk.config(CLIENT)
    body = {"client_id": CLIENT, "caller_id": CALLER, "line_type": "mobile",
            "recipient_time_zone": "America/Los_Angeles", "recipient_state": "CA"}
    ts = [threading.Thread(target=fd.missed_call, args=("voice_gateway", dict(body, missed_call_id=f"mc-{n}"), cfg))
          for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(sent(desk)) == 1


def test_a_send_decision_counts_as_a_text_even_when_the_provider_fails(desk):
    desk.ports.senders["sms"].result = "failed"
    assert desk.ok(missed(desk, "mc-1"), 201)["action"] == "send_failed"
    desk.clock.advance(seconds=60)
    assert desk.ok(missed(desk, "mc-2"), 201)["reason"] == "texted_within_5_minutes"


def test_an_answer_reported_after_the_deadline_is_the_fallback(desk):
    out = desk.ok(transfer(desk, "x9"), 201)
    desk.clock.advance(seconds=out["timeout_seconds"] + 25)
    late = desk.ok(desk.post(f"{FD}/transfers/x9/result", {"request_id": rid(), "behaviour": {"staff-a": "answers"}},
                             caller="voice_gateway"))
    assert late["status"] == "fallback_message_and_text_back" and late["connect_to"] is None
    assert "outcome_reported_after_deadline" in late["notes"] and "answered_after_deadline:staff-a" in late["notes"]


def test_an_unreadable_client_id_is_quarantined(desk):
    body = {"event_id": "ev-q", "kind": "inbound_sms", "client_id": "Client Ä", "number": CALLER, "text": "STOP"}
    r = desk.post(f"{FD}/consent/events", body, caller="sms_gateway")
    assert (r.status_code, r.json()["detail"]) == (422, "FD_CLIENT_UNREADABLE")
    assert [x for x in desk.svc.frontdesk.log.records() if x["kind"] == "quarantine"]
