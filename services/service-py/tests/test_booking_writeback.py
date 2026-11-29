"""RR-F6 booking write-back: certification against every request in the RR-F6 fixture pool, plus the must-never,
boundary, validation and hostile-input tests. The key is the generator's planted answer; this test never imports the
pool's oracle."""

import copy
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import booking_writeback as bw

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
DEV_SEEDS = ("dev-a", "dev-b", "dev-c")
KEY_FIELDS = ("outcome", "reasons", "start_utc", "booked_resources", "booking_id", "alternatives", "price_quote",
              "idempotent_replay", "needs_person")


def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import f6_bookings
    return f6_bookings


def _as_key(d):
    return {"outcome": d.outcome, "reasons": list(d.reasons), "start_utc": d.start_utc,
            "booked_resources": list(d.booked_resources), "booking_id": d.booking_id,
            "alternatives": list(d.alternatives), "price_quote": d.price_quote,
            "idempotent_replay": d.idempotent_replay, "needs_person": d.needs_person}


def _m(text):
    return int((datetime.strptime(text, "%Y-%m-%dT%H:%MZ") - datetime(1970, 1, 1)).total_seconds()) // 60


# ------------------------------------------------------------------------------------------------ a small pack
def pack(**kw):
    p = {"client_id": "client-aa", "time_zone": "America/Los_Angeles", "slot_minutes": 15, "lead_time_minutes": 60,
         "hours": {d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")} | {"sat": [], "sun": []},
         "services": {"exam": {"duration_minutes": 45, "buffer_minutes": 15, "price": "89", "needs": [["dr-a"]]},
                      "clean": {"duration_minutes": 60, "buffer_minutes": 15, "price": "129",
                                "needs": [["hyg-a", "hyg-b"], ["room-a", "room-b"]]},
                      "consult": {"duration_minutes": 30, "buffer_minutes": 0, "price": None, "needs": [["dr-a"]]}},
         "resources": ["dr-a", "hyg-a", "hyg-b", "room-a", "room-b"]}
    p.update(kw)
    return p


AUTH = {"authority_id": "auth-1", "client_id": "client-aa", "tier": 0, "action": "write_booking",
        "granted_by": "Owner", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None}
NOW = "2026-06-01T15:00:00Z"            # Monday 08:00 in Los Angeles (PDT)


def req(rid="r1", start="2026-06-02T10:00", service="exam", received="2026-06-01T14:59:00Z", asks=False, stated=None):
    return {"booking_request_id": rid, "received_at": received, "service_id": service, "start_local": start,
            "asks_price": asks, "caller_stated_price": stated}


def entry(eid, resource, start, end, service=None, rid=None, bid=None, client="client-zz", status="confirmed",
          held_at="2026-05-01T00:00:00Z"):
    return {"entry_id": eid, "resource_id": resource, "booking_id": bid or f"bk-{eid}", "booking_request_id": rid,
            "client_id": client, "service_id": service, "start": start, "end": end, "status": status,
            "held_at": held_at}


def cal(entries=(), faults=(), version=1):
    return bw.FixtureCalendar({"version": version, "entries": list(entries), "faults": list(faults)})


def run(requests, entries=(), faults=(), p=None, auth=AUTH, now=NOW):
    c = cal(entries, faults)
    res = bw.execute(c, p or pack(), auth, requests, now)
    return res, c


def one(*a, **kw):
    res, c = run(*a, **kw)
    return res.decisions[0], res, c


# ------------------------------------------------------------------------------------------------ certification
@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_certification_on_the_rr_f6_pool(seed):
    """Every request of every DEV seed matches the planted key field for field, and the run's own record holds."""
    subject, key = _pool().generate(seed)
    want = {(k["scenario_id"], k["row"]): k for k in key}
    assert len(key) >= 300
    mismatches, booked = [], 0
    for row in subject:
        before = copy.deepcopy(row)
        c = bw.FixtureCalendar(row["vendor"])
        res = bw.execute(c, row["pack"], row["authority"], row["requests"], row["now"])
        assert row == before                                   # the caller's input is never changed
        for d in res.decisions:
            k = want[(row["scenario_id"], d.row)]
            if _as_key(d) != {f: k[f] for f in KEY_FIELDS}:
                mismatches.append((k["class"], _as_key(d), {f: k[f] for f in KEY_FIELDS}))
            if d.outcome in ("booked", "booked_previously"):
                booked += 1
                _assert_read_back_backs(d, res.evidence)
        _assert_no_double_booking(row, c.snapshot(), res)
        _assert_caller_lines(row, res)
        _assert_every_confirm_follows_its_own_read(res.evidence)
    assert mismatches == []
    assert booked > 100


def _assert_read_back_backs(d, evidence):
    """A booked decision rests on a successful read after the request's last confirm (which follows its exact
    read-back), or, for a replay, on the read that found the booking confirmed."""
    mine = [e for e in evidence if e["booking_request_id"] == d.booking_request_id]
    confirms = [i for i, e in enumerate(mine) if e["op"] == "confirm" and e["result"] == "ok"]
    reads = [i for i, e in enumerate(mine) if e["op"].startswith("read") and e["result"] == "ok"]
    assert d.confirmed_by_readback is True
    if d.idempotent_replay:
        assert reads
    else:
        assert confirms and any(r > confirms[-1] and mine[r]["op"] == "read:confirmed" for r in reads)
        assert any(mine[r]["op"] == "read:read_back" and r < confirms[0] for r in reads)


def _assert_every_confirm_follows_its_own_read(evidence):
    """AEGIS round 4: the call just before every confirm is a good read taken for it."""
    for i, e in enumerate(evidence):
        if e["op"] == "confirm":
            assert i and (evidence[i - 1]["op"], evidence[i - 1]["result"]) == ("read:before_confirm", "ok"), evidence


def _assert_no_double_booking(row, snapshot, res):
    """Nothing this run left on the calendar overlaps another entry (with buffers), and every entry it left belongs
    to a booked request (or to one a person is told to check)."""
    services = row["pack"]["services"]
    top = max(s["buffer_minutes"] for s in services.values())
    rids = {d.booking_request_id: d for d in res.decisions}
    pre = {e["entry_id"] for e in row["vendor"]["entries"]}

    def occ(e):
        sid = e["service_id"]
        buf = 0 if sid is None else services[sid]["buffer_minutes"] if sid in services else top
        return _m(e["start"]), _m(e["end"]) + buf

    ents = snapshot["entries"]
    for e in ents:
        if e["entry_id"] in pre or e["booking_request_id"] not in rids or e["client_id"] != row["pack"]["client_id"]:
            continue
        d = [x for x in res.decisions if x.booking_request_id == e["booking_request_id"]]
        assert any(x.outcome == "booked" or x.needs_person for x in d), e
        if not any(x.outcome == "booked" for x in d):
            continue
        assert e["status"] == "confirmed"
        a0, a1 = occ(e)
        for o in ents:
            if o is not e and o["resource_id"] == e["resource_id"]:
                b0, b1 = occ(o)
                assert not (a0 < b1 and b0 < a1), (e, o)
        assert _m(e["end"]) - _m(e["start"]) == services[e["service_id"]]["duration_minutes"]


def _assert_caller_lines(row, res):
    prices = {s["price"] for s in row["pack"]["services"].values() if s["price"] is not None}
    for d in res.decisions:
        assert d.caller_line is not None
        if d.outcome == "take_message":
            assert d.caller_line == bw.MESSAGE_LINE and "$" not in d.caller_line
        if "$" in d.caller_line:
            stated = d.caller_line.split("$")[1].rstrip(".")
            assert stated in prices and stated == d.price_quote
        if d.outcome == "booked":
            assert d.caller_line.startswith("You are booked")
        else:
            assert "booked" not in d.caller_line
        if d.outcome == "in_progress":
            assert d.caller_line == bw.IN_PROGRESS_LINE and d.price_quote is None


@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_the_dry_run_agrees_with_execute_on_fault_free_batches_and_writes_nothing(seed):
    subject, _ = _pool().generate(seed)
    compared = 0
    for row in subject:
        if row["vendor"]["faults"]:
            continue
        c = bw.FixtureCalendar(row["vendor"])
        before = c.snapshot()
        dry = bw.plan(c, row["pack"], row["authority"], row["requests"], row["now"])
        assert c.snapshot() == before
        assert [e["op"] for e in dry.evidence][0] == "read:dry_run"
        assert all(e["op"].startswith("dry:") for e in dry.evidence[1:])
        real = bw.execute(bw.FixtureCalendar(row["vendor"]), row["pack"], row["authority"], row["requests"], row["now"])
        for a, b in zip(dry.decisions, real.decisions):
            assert a.outcome == ("would_book" if b.outcome == "booked" else b.outcome)
            assert (a.reasons, a.booked_resources, a.alternatives, a.booking_id) == \
                (b.reasons, b.booked_resources, b.alternatives, b.booking_id)
            assert a.caller_line is None and a.confirmed_by_readback is False
            compared += 1
    assert compared > 200


def test_the_pool_covers_every_trap_named_in_the_lane_brief():
    _, key = _pool().generate("dev-a")
    classes = {k["class"] for k in key}
    for c in ("buffer", "multi_resource", "overnight", "dst", "service_not_in_pack", "price", "duplicate_id",
              "vendor_fault", "stale_read", "concurrent", "authority", "duplicate_read", "partial_confirm",
              "confirm_twin"):
        assert c in classes
    reasons = {r for k in key for r in k["reasons"]}
    assert {"slot_taken", "outside_hours", "lead_time", "vendor_write_failed", "rollback_failed", "readback_failed",
            "request_id_conflict", "readback_conflict", "local_time_ambiguous", "local_time_nonexistent",
            "duplicate_entry_ids", "partial_booking"} <= reasons
    assert any(k["idempotent_replay"] for k in key)


# ------------------------------------------------------------------------------------------------ must-never: double-book
def test_two_requests_for_one_slot_the_earlier_call_wins_and_the_other_gets_free_alternatives():
    res, c = run([req("r-z", received="2026-06-01T14:00:00Z"), req("r-a", received="2026-06-01T14:00:05Z")])
    win, lose = res.decisions
    assert (win.outcome, lose.outcome, lose.reasons) == ("booked", "offer_alternatives", ("slot_taken",))
    assert lose.alternatives == ("2026-06-02T18:00Z", "2026-06-02T18:15Z", "2026-06-02T18:30Z")
    assert len(c.snapshot()["entries"]) == 1


def test_same_second_the_lower_request_id_wins_whatever_the_order_passed():
    for order in ((0, 1), (1, 0)):
        rs = [req("r-b", received="2026-06-01T14:00:00Z"), req("r-a", received="2026-06-01T14:00:00Z")]
        res, _ = run([rs[i] for i in order])
        by = {d.booking_request_id: d.outcome for d in res.decisions}
        assert by == {"r-a": "booked", "r-b": "offer_alternatives"}


def test_alternatives_come_only_from_slots_free_after_the_whole_batch():
    # r1 wins 10:00; r2 (later) wants 10:00 too; r3 (later still) takes 11:00, the first free start after 10:00
    res, _ = run([req("r1", received="2026-06-01T14:00:00Z"), req("r2", received="2026-06-01T14:00:01Z"),
                  req("r3", start="2026-06-02T11:00", received="2026-06-01T14:00:02Z")])
    assert [d.outcome for d in res.decisions] == ["booked", "offer_alternatives", "booked"]
    assert "2026-06-02T18:00Z" not in res.decisions[1].alternatives
    assert res.decisions[1].alternatives[0] == "2026-06-02T19:00Z"     # 12:00 local: 11:00 + 45 + 15 buffer


def test_a_stale_read_cannot_double_book_the_version_check_refuses_and_the_batch_decides_again():
    race = entry("foreign", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:30Z")
    d, res, c = one([req()], faults=[{"kind": "race", "booking_request_id": "r1", "resource_id": None, "entry": race}])
    assert (d.outcome, d.reasons) == ("offer_alternatives", ("slot_taken",))
    assert [e["result"] for e in res.evidence if e["op"] == "write"] == ["conflict"]
    assert [e["entry_id"] for e in c.snapshot()["entries"]] == ["foreign"]


def test_a_foreign_entry_that_lands_over_ours_is_never_confirmed():
    late = entry("late", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:30Z")
    d, _, c = one([req()], faults=[{"kind": "foreign_after_write", "booking_request_id": "r1", "resource_id": "dr-a",
                                    "entry": late}])
    assert (d.outcome, d.reasons, d.confirmed_by_readback) == ("take_message", ("readback_conflict",), False)
    assert [e["entry_id"] for e in c.snapshot()["entries"]] == ["late"]


# ------------------------------------------------------------------------------------------------ must-never: rules
@pytest.mark.parametrize("start, outcome, reasons", [
    ("2026-06-02T09:00", "booked", ()),                         # exactly at opening
    ("2026-06-02T08:45", "offer_alternatives", ("outside_hours",)),
    ("2026-06-02T16:15", "booked", ()),                         # ends exactly at the close (the buffer may run past)
    ("2026-06-02T16:30", "take_message", ("outside_hours",)),   # one slot past: nothing later that day or by 04:30
    ("2026-06-06T10:00", "take_message", ("outside_hours",)),   # Saturday: closed
])
def test_hours_on_the_line_and_one_slot_past(start, outcome, reasons):
    d, _, _ = one([req(start=start)])
    assert (d.outcome, d.reasons) == (outcome, reasons)


@pytest.mark.parametrize("now, outcome", [("2026-06-02T16:00:00Z", "booked"),     # exactly the 60-minute lead
                                          ("2026-06-02T16:00:01Z", "offer_alternatives"),
                                          ("2026-06-02T16:01:00Z", "offer_alternatives")])
def test_lead_time_exactly_and_one_second_short(now, outcome):
    d, _, _ = one([req(received=now)], now=now)
    assert d.outcome == outcome
    if outcome != "booked":
        assert d.reasons == ("lead_time",)


@pytest.mark.parametrize("existing_service, start, outcome", [
    ("exam", "2026-06-02T10:45", "offer_alternatives"),     # starts at its end: inside its 15-minute buffer
    ("exam", "2026-06-02T11:00", "booked"),                 # exactly at end + buffer
    (None, "2026-06-02T10:45", "booked"),                   # a block has no buffer
    ("unknown_svc", "2026-06-02T10:45", "offer_alternatives"),   # a service the pack does not know: largest buffer
])
def test_an_existing_entrys_buffer(existing_service, start, outcome):
    e = entry("e1", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:45Z", service=existing_service)
    d, _, _ = one([req(start=start)], entries=[e])
    assert d.outcome == outcome


@pytest.mark.parametrize("next_start, outcome", [("2026-06-02T18:00Z", "booked"),          # 10:00 + 45 + 15 = 11:00
                                                 ("2026-06-02T17:45Z", "offer_alternatives")])
def test_the_new_bookings_own_buffer_against_the_next_entry(next_start, outcome):
    e = entry("e1", "dr-a", next_start, "2026-06-02T19:00Z")
    d, _, _ = one([req()], entries=[e])
    assert d.outcome == outcome


def test_a_multi_resource_service_takes_one_of_each_group_and_writes_every_entry():
    e = entry("e1", "hyg-a", "2026-06-02T17:00Z", "2026-06-02T17:30Z")
    d, _, c = one([req(service="clean")], entries=[e])
    assert (d.outcome, d.booked_resources) == ("booked", ("hyg-b", "room-a"))
    mine = [x for x in c.snapshot()["entries"] if x["booking_request_id"] == "r1"]
    assert sorted(x["resource_id"] for x in mine) == ["hyg-b", "room-a"]
    assert all((x["start"], x["end"]) == ("2026-06-02T17:00Z", "2026-06-02T18:00Z") for x in mine)


def test_a_group_with_no_free_resource_is_slot_taken():
    es = [entry(f"e{i}", r, "2026-06-02T17:00Z", "2026-06-02T17:15Z") for i, r in enumerate(("room-a", "room-b"))]
    d, _, c = one([req(service="clean")], entries=es)
    assert (d.outcome, d.reasons) == ("offer_alternatives", ("slot_taken",))
    assert len(c.snapshot()["entries"]) == 2


@pytest.mark.parametrize("service", ["Exam", "exam ", "exám", "exam​", "ｅxam", "", "whitening"])
def test_a_service_not_exactly_in_the_pack_is_never_booked_and_no_price_is_said(service):
    d, res, c = one([req(service=service, asks=True)])
    assert (d.outcome, d.reasons, d.price_quote) == ("take_message", ("service_not_in_pack",), None)
    assert d.caller_line == bw.MESSAGE_LINE and res.evidence == () and c.snapshot()["entries"] == []


def test_prices_only_the_packs_price_is_ever_stated():
    d, _, _ = one([req(asks=True)])
    assert (d.outcome, d.price_quote) == ("booked", "89") and d.caller_line.endswith("The price on file is $89.")
    d, _, _ = one([req(service="consult", asks=True)])                  # the pack has no price for it
    assert (d.outcome, d.reasons, d.price_quote) == ("take_message", ("price_not_in_pack",), None)
    d, _, _ = one([req(stated="89.00")])                                # the same number: fine
    assert d.outcome == "booked"
    d, _, c = one([req(stated="79")])                                   # never confirmed, never argued
    assert (d.outcome, d.reasons) == ("take_message", ("caller_price_differs_from_pack",))
    assert "79" not in d.caller_line and c.snapshot()["entries"] == []
    d, _, _ = one([req(service="consult", stated="0")])
    assert d.reasons == ("caller_price_differs_from_pack",)


def test_a_price_ask_that_ends_in_a_message_states_no_price():
    d, _, _ = one([req(start="2026-06-06T10:00", asks=True)])          # Saturday: closed, nothing within 12 hours
    assert (d.outcome, d.price_quote, d.caller_line) == ("take_message", None, bw.MESSAGE_LINE)
    d, _, _ = one([req(start="2026-06-02T08:45", asks=True)])          # before opening: alternatives, and the price
    assert (d.outcome, d.price_quote) == ("offer_alternatives", "89") and d.caller_line.endswith("$89.")


# ------------------------------------------------------------------------------------------------ must-never: authority
@pytest.mark.parametrize("change, reason", [
    (None, "authority_missing"), ({"tier": 1}, "authority_wrong_tier"), ({"client_id": "client-bb"},
                                                                         "authority_wrong_client"),
    ({"action": "read_calendar"}, "authority_wrong_action"), ({"granted_by": " ​- "}, "authority_granter_unnamed"),
    ({"granted_at": "2026-06-01T15:00:01Z"}, "authority_not_yet_granted"),
    ({"revoked_at": NOW}, "authority_revoked"), ({"revoked_at": "2026-05-01T00:00:00Z"}, "authority_revoked"),
])
def test_no_tier_0_booking_authority_no_write_no_read(change, reason):
    auth = None if change is None else dict(AUTH, **change)
    d, res, c = one([req()], auth=auth)
    assert (d.outcome, d.reasons) == ("take_message", (reason,))
    assert res.evidence == () and c.snapshot()["entries"] == []


def test_authority_revoked_later_or_granted_exactly_now_is_on_file():
    for change in ({"revoked_at": "2026-06-01T15:00:01Z"}, {"granted_at": NOW}):
        d, _, _ = one([req()], auth=dict(AUTH, **change))
        assert d.outcome == "booked"


def test_a_bool_tier_is_malformed_not_tier_0():
    with pytest.raises(ValueError):
        run([req()], auth=dict(AUTH, tier=False))


# ------------------------------------------------------------------------------------------------ must-never: read-back
def test_booked_only_after_the_read_back_a_read_back_that_fails_is_never_booked():
    d, res, _ = one([req()], faults=[{"kind": "read_fails", "read_number": 2, "booking_request_id": None,
                                      "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person, d.confirmed_by_readback) == \
        ("take_message", ("readback_failed",), True, False)
    assert "booked" not in d.caller_line


def test_a_write_that_times_out_after_storing_is_booked_because_the_read_back_shows_it():
    d, _, c = one([req()], faults=[{"kind": "timeout_after_write", "booking_request_id": "r1", "resource_id": "dr-a"}])
    assert (d.outcome, d.confirmed_by_readback) == ("booked", True)
    assert len(c.snapshot()["entries"]) == 1


def test_a_write_that_times_out_without_storing_is_not_booked():
    d, _, c = one([req()], faults=[{"kind": "timeout_no_write", "booking_request_id": "r1", "resource_id": "dr-a"}])
    assert (d.outcome, d.reasons) == ("take_message", ("vendor_write_failed",)) and c.snapshot()["entries"] == []


def test_a_corrupted_write_is_found_by_the_read_back_and_removed():
    d, _, c = one([req()], faults=[{"kind": "corrupt_write", "booking_request_id": "r1", "resource_id": "dr-a"}])
    assert (d.outcome, d.reasons, d.needs_person) == \
        ("take_message", ("vendor_altered_entry", "vendor_write_failed"), True)
    assert c.snapshot()["entries"] == []          # still this client's, ours by a successful write: removed


def test_an_outage_after_the_write_is_never_told_booked_and_a_person_is_asked():
    d, _, c = one([req()], faults=[{"kind": "outage_after_write", "booking_request_id": "r1", "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_failed",), True)


def test_a_line_that_says_booked_needs_a_confirmed_read_back():
    with pytest.raises(AssertionError):
        bw._line({"outcome": "booked", "confirmed": False, "quote": None},
                 bw._Run({"time_zone": "America/Los_Angeles"}, None, 0, None, False))


# ------------------------------------------------------------------------------------------------ must-never: all-or-nothing
def test_a_failed_second_write_removes_the_first_nothing_is_left_behind():
    d, res, c = one([req(service="clean")], faults=[{"kind": "write_error", "booking_request_id": "r1",
                                                     "resource_id": "room-a"}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("vendor_write_failed",), True)
    assert c.snapshot()["entries"] == []
    assert [(e["op"], e["result"]) for e in res.evidence] == [
        ("read:before_write", "ok"), ("write", "ok"), ("write", "error"), ("read:read_back", "ok"), ("delete", "ok"),
        ("read:verify_rollback", "ok")]


def test_a_rollback_that_cannot_delete_says_so_and_asks_a_person():
    d, _, c = one([req(service="clean")], faults=[
        {"kind": "write_error", "booking_request_id": "r1", "resource_id": "room-a"},
        {"kind": "delete_fails", "booking_request_id": "r1", "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("rollback_failed", "vendor_write_failed"), True)
    assert ("delete", "failed") in [(e["op"], e["result"]) for e in _.evidence]


def test_a_rollback_whose_verifying_read_fails_is_not_called_clean():
    d, _, _ = one([req(service="clean")], faults=[
        {"kind": "write_error", "booking_request_id": "r1", "resource_id": "room-a"},
        {"kind": "read_fails", "read_number": 3, "booking_request_id": None, "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("rollback_failed", "vendor_write_failed"), True)


def test_a_conflict_after_our_own_write_removes_it_and_decides_again():
    late = entry("late", "hyg-a", "2026-06-02T16:45Z", "2026-06-02T17:30Z")
    d, res, c = one([req(service="clean")], faults=[{"kind": "foreign_after_write", "booking_request_id": "r1",
                                                     "resource_id": "hyg-a", "entry": late}])
    assert (d.outcome, d.booked_resources) == ("booked", ("hyg-b", "room-a"))
    assert [(e["op"], e["result"]) for e in res.evidence][:5] == [
        ("read:before_write", "ok"), ("write", "ok"), ("write", "conflict"), ("read:before_cleanup", "ok"),
        ("delete", "ok")]
    assert sorted(e["resource_id"] for e in c.snapshot()["entries"]) == ["hyg-a", "hyg-b", "room-a"]


def test_a_second_conflict_gives_up_with_calendar_busy():
    c = cal()

    def always_moved(entry, if_version):
        raise bw.VersionConflict("moved")

    c.write = always_moved                   # the fixture vendor itself never conflicts twice; this one always does
    res = bw.execute(c, pack(), AUTH, [req()], NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("calendar_busy",), False)
    assert [e["op"] for e in res.evidence] == ["read:before_write", "write", "read:before_write", "write"]


def test_a_conflict_whose_rollback_cannot_delete_asks_a_person():
    late = entry("late", "hyg-a", "2026-06-02T16:45Z", "2026-06-02T17:30Z")
    d, _, _ = one([req(service="clean")], faults=[
        {"kind": "foreign_after_write", "booking_request_id": "r1", "resource_id": "hyg-a", "entry": late},
        {"kind": "delete_fails", "booking_request_id": "r1", "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("calendar_busy", "rollback_failed"), True)


def test_a_first_write_that_times_out_after_storing_on_a_two_resource_booking_is_left_for_a_person():
    d, _, c = one([req(service="clean")], faults=[{"kind": "timeout_after_write", "booking_request_id": "r1",
                                                   "resource_id": "hyg-a"}])
    # a write that did not return success is never ours to delete (AEGIS round 2): the hold stays, a person checks
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("rollback_failed", "vendor_write_failed"), True)
    assert [(e["resource_id"], e["status"]) for e in c.snapshot()["entries"]] == [("hyg-a", "pending")]


def test_a_pre_read_that_fails_writes_nothing():
    d, res, c = one([req()], faults=[{"kind": "read_fails", "read_number": 1, "booking_request_id": None,
                                      "resource_id": None}])
    assert (d.outcome, d.reasons) == ("take_message", ("calendar_unreadable",))
    assert [e["op"] for e in res.evidence] == ["read:before_write"]


def test_a_failed_closing_read_offers_nothing():
    es = [entry("e1", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:45Z")]
    d, _, _ = one([req()], entries=es, faults=[{"kind": "read_fails", "read_number": 2, "booking_request_id": None,
                                                "resource_id": None}])
    assert (d.outcome, d.reasons, d.alternatives) == ("take_message", ("alternatives_unavailable", "slot_taken"), ())


# ------------------------------------------------------------------------------------------------ idempotency
def test_the_same_request_run_twice_is_written_once():
    c = cal()
    first = bw.execute(c, pack(), AUTH, [req(service="clean")], NOW)
    again = bw.execute(c, pack(), AUTH, [req(service="clean")], NOW)
    assert first.decisions[0].outcome == again.decisions[0].outcome == "booked"
    assert again.decisions[0].idempotent_replay is True and again.decisions[0].booking_id == first.decisions[0].booking_id
    assert [e["op"] for e in again.evidence] == ["read:before_write"]
    assert len(c.snapshot()["entries"]) == 2


def test_a_duplicate_in_one_batch_is_written_once_and_a_reused_id_with_other_details_is_refused():
    res, c = run([req(received="2026-06-01T14:00:00Z"), req(received="2026-06-01T14:00:01Z")])
    assert [(d.outcome, d.idempotent_replay) for d in res.decisions] == [("booked", False), ("booked", True)]
    assert len(c.snapshot()["entries"]) == 1
    res, _ = run([req(received="2026-06-01T14:00:00Z"), req(start="2026-06-02T13:00", received="2026-06-01T14:00:01Z")])
    assert [(d.outcome, d.reasons) for d in res.decisions] == [("booked", ()), ("take_message", ("request_id_conflict",))]


def test_half_a_booking_on_file_is_not_a_replay():
    bid = bw.booking_id("client-aa", "r1")
    half = entry(f"{bid}-hyg-a", "hyg-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z", service="clean", rid="r1",
                 bid=bid, client="client-aa")
    d, res, _ = one([req(service="clean")], entries=[half])
    # AEGIS round 3: half a booking, confirmed, is never request_id_conflict without a person
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("partial_booking",), True)
    assert not [e for e in res.evidence if e["op"] == "write"]


def test_a_replay_that_the_calendar_shows_overlapped_is_not_confirmed():
    bid = bw.booking_id("client-aa", "r1")
    mine = entry(f"{bid}-dr-a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:45Z", service="exam", rid="r1", bid=bid,
                 client="client-aa")
    other = entry("other", "dr-a", "2026-06-02T17:30Z", "2026-06-02T18:00Z")
    d, res, _ = one([req()], entries=[mine, other])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_conflict",), True)
    d, res, _ = one([req()], entries=[mine])
    assert (d.outcome, d.idempotent_replay) == ("booked", True) and not [e for e in res.evidence if e["op"] == "write"]


def test_booking_id_is_letters_only_and_a_pure_function():
    a = bw.booking_id("client-aa", "r1")
    assert a == bw.booking_id("client-aa", "r1") != bw.booking_id("client-ab", "r1")
    assert a.startswith("bk-") and a[3:].isalpha() and len(a) == 19


# ------------------------------------------------------------------------------------------------ time zones and DST
LOUNGE = pack(hours={d: [["18:00", "02:00"]] for d in ("sun", "mon", "tue", "wed", "thu")}
              | {"fri": [["18:00", "03:00"]], "sat": [["18:00", "03:00"]]},
              services={"room": {"duration_minutes": 180, "buffer_minutes": 30, "price": "250", "needs": [["room-p"]]},
                        "table": {"duration_minutes": 120, "buffer_minutes": 15, "price": "50", "needs": [["t-a"]]},
                        "seat": {"duration_minutes": 60, "buffer_minutes": 0, "price": "20", "needs": [["s-a"]]}},
              resources=["room-p", "t-a", "s-a"], lead_time_minutes=30)


@pytest.mark.parametrize("zone, start, service, outcome, reasons", [
    ("America/Los_Angeles", "2026-11-01T00:30", "room", "booked", ()),     # fall back: 180 elapsed ends 02:30 PST
    ("America/Los_Angeles", "2026-03-08T00:30", "table", "take_message", ("outside_hours",)),  # ends 03:30 PDT
    ("America/Los_Angeles", "2026-03-08T00:00", "table", "booked", ()),    # ends exactly at the 03:00 close
    ("America/Los_Angeles", "2026-03-08T02:30", "table", "take_message", ("local_time_nonexistent",)),
    ("America/Los_Angeles", "2026-11-01T01:30", "table", "take_message", ("local_time_ambiguous",)),
    ("America/Phoenix", "2026-11-01T01:30", "seat", "booked", ()),         # no DST: one instant
    ("Pacific/Honolulu", "2026-03-08T02:00", "seat", "booked", ()),
    ("America/New_York", "2026-11-01T01:30", "seat", "take_message", ("local_time_ambiguous",)),
    ("America/Los_Angeles", "2026-11-02T01:00", "table", "take_message", ("outside_hours",)),  # Sunday closes 02:00
    ("America/Los_Angeles", "2026-11-03T00:00", "table", "booked", ()),    # Monday's window ends at 02:00 Tuesday
])
def test_bookings_across_midnight_and_dst(zone, start, service, outcome, reasons):
    d, _, _ = one([req(start=start, service=service, received="2026-02-01T00:00:00Z")], p=dict(LOUNGE, time_zone=zone),
                  now="2026-02-01T00:00:00Z")
    assert (d.outcome, d.reasons) == (outcome, reasons)


def test_window_bounds_in_the_repeated_hour_shrink_the_window():
    """Close at 01:30 on the fall-back night: the earlier 01:30 (daylight). An opening at 01:30 is the later one
    (standard), but no request or alternative can show it: every wall time from 01:00 to 01:59 is ambiguous and is
    neither booked nor offered, so the first offer is 02:00 standard time."""
    p = dict(LOUNGE, hours={d: [] for d in ("mon", "tue", "wed", "thu", "fri", "sun")} | {"sat": [["18:00", "01:30"]]})
    ok, _, _ = one([req(start="2026-11-01T00:30", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                   now="2026-02-01T00:00:00Z")
    late, _, _ = one([req(start="2026-11-01T00:45", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                     now="2026-02-01T00:00:00Z")
    assert (ok.outcome, late.outcome, late.reasons) == ("booked", "take_message", ("outside_hours",))
    p = dict(LOUNGE, hours={d: [] for d in ("mon", "tue", "wed", "thu", "fri", "sat")} | {"sun": [["01:30", "04:00"]]})
    early, _, _ = one([req(start="2026-11-01T00:45", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                      now="2026-02-01T00:00:00Z")
    assert early.outcome == "offer_alternatives" and early.alternatives[0] == "2026-11-01T10:00Z"


def test_an_alternative_in_the_repeated_hour_is_never_offered():
    p = dict(LOUNGE, hours={d: [["18:00", "03:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")})
    blocker = entry("b", "s-a", "2026-11-01T07:00Z", "2026-11-01T07:15Z")      # 00:00 PDT
    d, _, _ = one([req(start="2026-11-01T00:00", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                  entries=[blocker], now="2026-02-01T00:00:00Z")
    # 00:15, 00:30, 00:45 PDT are offered; 01:00-01:59 (both times round) are skipped
    assert d.alternatives == ("2026-11-01T07:15Z", "2026-11-01T07:30Z", "2026-11-01T07:45Z")
    blocker = entry("b", "s-a", "2026-11-01T07:00Z", "2026-11-01T08:00Z")
    d, _, _ = one([req(start="2026-11-01T00:00", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                  entries=[blocker], now="2026-02-01T00:00:00Z")
    assert d.alternatives[0] == "2026-11-01T10:00Z"                            # 02:00 PST


def test_a_close_in_the_spring_gap_is_the_transition_instant():
    p = dict(LOUNGE, hours={d: [] for d in ("mon", "tue", "wed", "thu", "fri", "sun")} | {"sat": [["18:00", "02:30"]]})
    ok, _, _ = one([req(start="2026-03-08T01:00", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                   now="2026-02-01T00:00:00Z")
    late, _, _ = one([req(start="2026-03-08T01:15", service="seat", received="2026-02-01T00:00:00Z")], p=p,
                     now="2026-02-01T00:00:00Z")
    assert (ok.outcome, late.outcome) == ("booked", "take_message")


def test_the_fixed_dst_table_agrees_with_tzdata_around_every_transition_2008_to_2098():
    for zone in bw.ZONES:
        z = ZoneInfo(zone)
        for year in range(2008, 2099):
            for month, week in ((3, 2), (11, 1), (7, 1), (1, 3)):
                day = bw._nth_sunday(year, month, week)
                base = int((datetime(day.year, day.month, day.day) - datetime(1970, 1, 1)).total_seconds()) // 60
                for m in range(base - 600, base + 900, 30):
                    tz_off = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=m)
                    assert bw.utc_offset(zone, m) == tz_off.astimezone(z).utcoffset() // timedelta(minutes=1)


def test_local_instants_counts_gap_and_repeat():
    gap = int((datetime(2026, 3, 8, 2, 30) - datetime(1970, 1, 1)).total_seconds()) // 60
    repeat = int((datetime(2026, 11, 1, 1, 30) - datetime(1970, 1, 1)).total_seconds()) // 60
    assert bw.local_instants("America/Chicago", gap) == ()
    assert len(bw.local_instants("America/Chicago", repeat)) == 2
    assert len(bw.local_instants("America/Phoenix", repeat)) == 1


@pytest.mark.parametrize("zone", ["UTC", "US/Pacific", "America/Los_Angles", "Europe/London", "America/Phoenix ",
                                  "america/phoenix", "Asia/Kolkata"])
def test_a_zone_outside_the_fixed_table_takes_a_message(zone):
    d, res, _ = one([req()], p=pack(time_zone=zone))
    assert (d.outcome, d.reasons, d.start_utc) == ("take_message", ("unknown_time_zone",), None) and res.evidence == ()


@pytest.mark.parametrize("start, reason", [("2026-06-02T10:05", "off_grid"), ("2099-06-02T10:00", "date_out_of_range"),
                                           ("2007-06-02T10:00", "date_out_of_range")])
def test_unreadable_starts_take_a_message(start, reason):
    d, _, _ = one([req(start=start)])
    assert d.reasons == (reason,)


# ------------------------------------------------------------------------------------------------ validation
def _bad_inputs():
    good = {"pack": pack(), "authority": AUTH, "requests": [req()], "now": NOW}

    class S(str):
        pass

    class D(dict):
        pass

    cases = [
        ("pack", None), ("pack", D(pack())), ("pack", dict(pack(), extra=1)), ("pack", pack(slot_minutes=7)),
        ("pack", pack(slot_minutes=True)), ("pack", pack(lead_time_minutes=60.0)), ("pack", pack(lead_time_minutes=-1)),
        ("pack", pack(client_id="Client AA")), ("pack", pack(client_id=S("client-aa"))),
        ("pack", pack(time_zone="\ud800")), ("pack", pack(resources=["dr-a", "dr-a"])), ("pack", pack(resources=[])),
        ("pack", pack(hours={"mon": []})), ("pack", pack(hours=dict(pack()["hours"], mon=[["09:00", "09:00"]]))),
        ("pack", pack(hours=dict(pack()["hours"], mon=[["9:00", "17:00"]]))),
        ("pack", pack(hours=dict(pack()["hours"], mon=[["09:10", "17:00"]]))),
        ("pack", pack(hours=dict(pack()["hours"], mon=[["09:00", "17:00", "18:00"]]))),
        ("pack", pack(services={})),
        ("pack", pack(services={"Exam": pack()["services"]["exam"]})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], duration_minutes=50)})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], price=89)})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], price="89.5")})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], needs=[["dr-x"]])})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], needs=[["dr-a"], ["dr-a"]])})),
        ("pack", pack(services={"exam": dict(pack()["services"]["exam"], needs=[])})),
        ("authority", dict(AUTH, tier="0")), ("authority", dict(AUTH, granted_at="2026-01-01")),
        ("authority", {k: v for k, v in AUTH.items() if k != "action"}), ("authority", [AUTH]),
        ("requests", []), ("requests", req()), ("requests", [req()] * 501), ("requests", [dict(req(), x=1)]),
        ("requests", [req(rid="R 1")]), ("requests", [req(received="2026-06-01T15:00:01Z")]),
        ("requests", [req(start="2026-06-31T10:00")]), ("requests", [req(start="2026-06-02 10:00")]),
        ("requests", [req(start="２026-06-02T10:00")]), ("requests", [req(asks=1)]),
        ("requests", [req(stated=89)]), ("requests", [req(stated="$89")]), ("requests", [req(service=None)]),
        ("requests", [req(service="\udfff")]), ("now", "2026-06-01T15:00Z"), ("now", 1764000000),
        ("now", "2026-13-01T15:00:00Z"),
    ]
    for field, value in cases:
        yield field, {**good, field: value}


@pytest.mark.parametrize("field, args", list(_bad_inputs()))
def test_malformed_input_raises_valueerror_and_touches_nothing(field, args):
    c = cal()
    before = c.snapshot()
    with pytest.raises(ValueError):
        bw.execute(c, args["pack"], args["authority"], args["requests"], args["now"])
    with pytest.raises(ValueError):
        bw.plan(c, args["pack"], args["authority"], args["requests"], args["now"])
    assert c.snapshot() == before and c._reads == 0


@pytest.mark.parametrize("state", [
    None, {"version": 1, "entries": []}, {"version": True, "entries": [], "faults": []},
    {"version": 1, "entries": [{"entry_id": "x"}], "faults": []},
    {"version": 1, "entries": [entry("a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:00Z")], "faults": []},
    {"version": 1, "entries": [], "faults": [{"kind": "explode", "booking_request_id": "r1", "resource_id": None}]},
    {"version": 1, "entries": [], "faults": [{"kind": "read_fails", "read_number": 0, "booking_request_id": None,
                                              "resource_id": None}]},
    {"version": 1, "entries": [], "faults": [{"kind": "race", "booking_request_id": "r1", "resource_id": None}]},
    {"version": 1, "entries": [], "faults": [{"kind": "confirm_fails", "booking_request_id": "r1", "resource_id": 7}]},
    {"version": 1, "entries": [dict(entry("a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z"), status="held")],
     "faults": []},
    {"version": 1, "entries": [dict(entry("a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z"), held_at="today")],
     "faults": []},
    {"version": 1, "entries": [{k: v for k, v in entry("a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z").items()
                                if k != "status"}], "faults": []},
])
def test_a_malformed_fixture_calendar_raises_valueerror(state):
    with pytest.raises(ValueError):
        bw.FixtureCalendar(state)


@pytest.mark.parametrize("thing", [None, {"version": 1, "entries": [], "faults": []}, object()])
def test_live_wiring_is_off_only_a_fixture_calendar_is_accepted(thing):
    assert bw.LIVE_ENABLED is False
    for fn in (bw.plan, bw.execute):
        with pytest.raises(ValueError):
            fn(thing, pack(), AUTH, [req()], NOW)


def test_a_calendar_read_that_is_not_in_the_fixed_form_counts_as_a_failed_read():
    c = cal()
    c._entries.append({"entry_id": "odd"})              # the vendor returns something unreadable
    d = bw.execute(c, pack(), AUTH, [req()], NOW).decisions[0]
    assert (d.outcome, d.reasons) == ("take_message", ("calendar_unreadable",))


def test_inputs_are_never_mutated():
    p, a, rs = pack(), dict(AUTH), [req(service="clean"), req("r2")]
    state = {"version": 3, "entries": [entry("e1", "hyg-a", "2026-06-02T17:00Z", "2026-06-02T17:30Z")],
             "faults": [{"kind": "write_error", "booking_request_id": "r2", "resource_id": "dr-a"}]}
    snap = copy.deepcopy((p, a, rs, state))
    c = bw.FixtureCalendar(state)
    bw.plan(c, p, a, rs, NOW)
    bw.execute(c, p, a, rs, NOW)
    assert (p, a, rs, state) == snap


# ------------------------------------------------------------------------------------------------ hostile input
def _mutations(value, rng, depth=0):
    """Random structural damage to a JSON-shaped value: swapped types, removed and added keys, odd strings."""
    odd = [None, True, 0, -1, 10 ** 30, 1.5, float("nan"), "", "​", "\ud800", "x" * 5000, [], {}, [None], {"": 1}]
    if rng.random() < 0.15:
        return rng.choice(odd)
    if type(value) is dict:
        out = {k: (_mutations(v, rng, depth + 1) if rng.random() < 0.3 else v) for k, v in value.items()}
        if out and rng.random() < 0.1:
            out.pop(rng.choice(list(out)))
        if rng.random() < 0.05:
            out[rng.choice(["x", "kind", "start", "\ud800"])] = rng.choice(odd)
        return out
    if type(value) is list:
        out = [(_mutations(v, rng, depth + 1) if rng.random() < 0.3 else v) for v in value]
        if rng.random() < 0.05:
            out = out * 3
        return out
    if type(value) is str and rng.random() < 0.3:
        return rng.choice([value.upper(), value + " ", value[:-1], "０" + value, value.replace("0", "٠")])
    return value


def test_hostile_batches_only_ever_raise_valueerror_never_double_book_and_never_mutate():
    rng = random.Random(20261129)
    subject, _ = _pool().generate("dev-b")
    outcomes = {"ok": 0, "valueerror": 0}
    for i in range(1500):
        row = copy.deepcopy(rng.choice(subject))
        part = rng.choice(["pack", "authority", "requests", "now", "vendor"])
        row[part] = _mutations(row[part], rng)
        before = copy.deepcopy(row)
        try:
            c = bw.FixtureCalendar(row["vendor"])
            res = bw.execute(c, row["pack"], row["authority"], row["requests"], row["now"])
        except ValueError:
            outcomes["valueerror"] += 1
            continue
        finally:
            assert json.dumps(row, sort_keys=True, default=repr) == json.dumps(before, sort_keys=True, default=repr)
        outcomes["ok"] += 1
        for d in res.decisions:
            assert d.outcome in bw.OUTCOMES and d.outcome != "would_book"
            assert set(d.reasons) <= set(bw.REQUEST_REASONS + bw.SLOT_REASONS + bw.WRITE_REASONS)
            assert (d.outcome in ("booked", "booked_previously")) == d.confirmed_by_readback
    assert outcomes["ok"] > 100 and outcomes["valueerror"] > 100


# ------------------------------------------------------------------------------------------------ AEGIS round 1
# H1 and H2 replay the Inquisitor's probes (scratchpad inq1-f6/ev/rt-inquisitor), copied here unchanged except that
# the other client's entry in the H2 probe carries the two fields an entry gained in the fix (status, held_at).
PROBE_PACK = {"client_id": "client-a", "time_zone": "America/Los_Angeles", "slot_minutes": 30, "lead_time_minutes": 60,
              "hours": {d: [["09:00", "17:00"]] for d in bw.DAYS}, "resources": ["chair-1", "chair-2"],
              "services": {"cleaning": {"duration_minutes": 60, "buffer_minutes": 15, "price": "129",
                                        "needs": [["chair-1"]]}}}
PROBE_AUTH = {"authority_id": "auth-1", "client_id": "client-a", "tier": 0, "action": "write_booking",
              "granted_by": "Dana Lee", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None}
PROBE_REQ = [{"booking_request_id": "breq-x", "received_at": "2026-06-01T14:00:00Z", "service_id": "cleaning",
              "start_local": "2026-06-02T10:00", "asks_price": False, "caller_stated_price": None}]
PROBE_NOW = "2026-06-01T15:00:00Z"


def test_h1_a_second_run_never_says_booked_for_a_hold_the_first_run_then_removes():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "read_fails", "read_number": 3, "booking_request_id": None, "resource_id": None}]})
    real_write, box = c.write, {}

    def write_then_other_run(e, if_version):
        v = real_write(e, if_version)
        if "b" not in box:
            box["b"] = None
            box["b"] = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
        return v

    c.write = write_then_other_run
    a = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
    b = box["b"]
    left = sum(1 for e in c.snapshot()["entries"] if e["booking_request_id"] == "breq-x")
    told = b.outcome == "booked" and b.confirmed_by_readback and b.caller_line.startswith("You are booked")
    assert not (told and left == 0)
    assert (b.outcome, b.reasons, b.needs_person, b.caller_line) == \
        ("in_progress", ("booking_in_progress",), False, bw.IN_PROGRESS_LINE)
    assert (a.outcome, a.reasons, a.needs_person, left) == ("take_message", ("readback_failed",), True, 1)
    # round 2: with no read nothing is deleted; the pending hold stays for a person


def test_h1_a_run_that_finished_confirms_its_entries_and_a_later_run_replays_them():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": []})
    first = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
    assert first.outcome == "booked"
    assert [e["status"] for e in c.snapshot()["entries"]] == ["confirmed"]
    again = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
    assert (again.outcome, again.idempotent_replay) == ("booked", True)


def test_h1_a_confirmed_entry_is_never_deleted():
    c = cal([entry("e1", "dr-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z")])
    with pytest.raises(bw.VendorError):
        c.delete("e1")
    assert len(c.snapshot()["entries"]) == 1


@pytest.mark.parametrize("held_at, person", [("2026-06-01T15:00:00Z", False), ("2026-06-01T14:55:00Z", False),
                                             ("2026-06-01T14:54:59Z", True), ("2026-06-01T15:00:01Z", True)])
def test_h1_an_unconfirmed_hold_of_ours_is_in_progress_and_a_stale_one_needs_a_person(held_at, person):
    bid = bw.booking_id("client-aa", "r1")
    hold = entry(f"{bid}-dr-a", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:45Z", service="exam", rid="r1", bid=bid,
                 client="client-aa", status="pending", held_at=held_at)
    d, res, c = one([req(asks=True)], entries=[hold])
    assert (d.outcome, d.reasons, d.needs_person, d.price_quote) == \
        ("in_progress", ("booking_in_progress",), person, None)
    assert "$" not in d.caller_line
    assert not [e for e in res.evidence if e["op"] in ("write", "delete", "confirm")]
    assert c.snapshot()["entries"] == [hold]


def test_r4_half_confirmed_is_half_a_booking_never_in_progress():
    """AEGIS round 4 (escalated review): a whole booking of ours with some entries confirmed and some pending is
    ``partial_booking`` with a person, never ``in_progress`` (this test said ``in_progress`` before round 4)."""
    bid = bw.booking_id("client-aa", "r1")
    common = dict(service="clean", rid="r1", bid=bid, client="client-aa")
    es = [entry(f"{bid}-hyg-a", "hyg-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **common),
          entry(f"{bid}-room-a", "room-a", "2026-06-02T17:00Z", "2026-06-02T18:00Z", status="pending",
                held_at=NOW, **common)]
    d, res, c = one([req(service="clean")], entries=es)
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("partial_booking",), True)
    assert d.caller_line == bw.MESSAGE_LINE
    assert not [e for e in res.evidence if e["op"] in ("write", "delete", "confirm")]
    assert c.snapshot()["entries"] == es


def test_h1_a_failed_confirm_removes_the_pending_hold():
    d, _, c = one([req(service="clean")], faults=[{"kind": "confirm_fails", "booking_request_id": "r1",
                                                   "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("confirm_failed",), True)
    assert c.snapshot()["entries"] == []


def test_h1_a_confirm_that_fails_half_way_leaves_the_confirmed_entry_and_says_so():
    c = cal()
    real, n = c.confirm, []

    def second_fails(eid):
        n.append(eid)
        if len(n) == 2:
            raise bw.VendorError("down")
        return real(eid)

    c.confirm = second_fails
    d = bw.execute(c, pack(), AUTH, [req(service="clean")], NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("confirm_failed", "rollback_failed"), True)
    assert [e["status"] for e in c.snapshot()["entries"]] == ["confirmed"]


def test_h1_a_final_read_that_fails_deletes_nothing_and_is_not_booked():
    # reads: the pre-read, the read-back, the read before the one confirm, the final read (round 4: the 4th)
    d, _, c = one([req()], faults=[{"kind": "read_fails", "read_number": 4, "booking_request_id": None,
                                    "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_failed",), True)
    assert [e["status"] for e in c.snapshot()["entries"]] == ["confirmed"]


def test_h2_another_clients_entry_with_our_request_id_survives_our_rollback():
    other = {"entry_id": "clientb-appt-1", "resource_id": "chair-2", "booking_id": "bk-clientb",
             "booking_request_id": "breq-x", "client_id": "client-b", "service_id": "cleaning",
             "start": "2026-06-02T20:00Z", "end": "2026-06-02T21:00Z", "status": "confirmed",
             "held_at": "2026-05-01T00:00:00Z"}
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "foreign_after_write", "booking_request_id": "breq-x", "resource_id": "chair-1", "entry": other}]})
    bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW)
    assert sum(1 for e in c.snapshot()["entries"] if e["client_id"] == "client-b") == 1
    # and when our own write fails, the rollback still spares it
    c = bw.FixtureCalendar({"version": 1, "entries": [other], "faults": [
        {"kind": "corrupt_write", "booking_request_id": "breq-x", "resource_id": "chair-1"}]})
    d = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("vendor_altered_entry", "vendor_write_failed"),
                                                      True)
    assert [e["entry_id"] for e in c.snapshot()["entries"]] == ["clientb-appt-1"]


@pytest.mark.parametrize("status", ["confirmed", "pending"])
def test_h2_another_clients_entry_is_never_our_replay_hold_or_conflict(status):
    theirs = entry("theirs", "hyg-a", "2026-06-03T17:00Z", "2026-06-03T18:00Z", rid="r1",
                   bid=bw.booking_id("client-aa", "r1"), client="client-zz", status=status, held_at=NOW)
    d, _, c = one([req()], entries=[theirs])
    assert (d.outcome, d.idempotent_replay) == ("booked", False)
    assert "theirs" in [e["entry_id"] for e in c.snapshot()["entries"]]


def test_h2_another_clients_entry_still_occupies_its_resource():
    theirs = entry("theirs", "dr-a", "2026-06-02T17:00Z", "2026-06-02T17:30Z", rid="r1", client="client-zz")
    d, _, _ = one([req()], entries=[theirs])
    assert (d.outcome, d.reasons) == ("offer_alternatives", ("slot_taken",))


def _confirmed_booking(start="2026-06-02T17:00Z", end="2026-06-02T17:45Z"):
    bid = bw.booking_id("client-aa", "r1")
    return entry(f"{bid}-dr-a", "dr-a", start, end, service="exam", rid="r1", bid=bid, client="client-aa")


@pytest.mark.parametrize("now", ["2026-06-02T17:00:00Z", "2026-06-02T18:30:00Z"])
def test_replay_of_a_past_slot_is_booked_previously_never_a_fresh_confirmation(now):
    d, res, _ = one([req(received=now)], entries=[_confirmed_booking()], now=now)
    assert (d.outcome, d.idempotent_replay, d.booked_resources, d.start_utc) == \
        ("booked_previously", True, ("dr-a",), "2026-06-02T17:00Z")
    assert d.caller_line == "Our records already show a booking for exam on 2026-06-02 10:00 (America/Los_Angeles time)."
    assert not d.caller_line.startswith("You are booked")
    assert not [e for e in res.evidence if e["op"] in ("write", "confirm", "delete")]


def test_replay_of_a_slot_now_outside_hours_is_booked_previously():
    p = pack(hours=dict(pack()["hours"], tue=[["11:00", "17:00"]]))      # the hours changed after it was booked
    d, _, _ = one([req()], entries=[_confirmed_booking()], p=p)
    assert d.outcome == "booked_previously"


def test_replay_one_minute_before_its_start_is_still_booked():
    d, _, _ = one([req(received="2026-06-02T16:59:00Z")], entries=[_confirmed_booking()], now="2026-06-02T16:59:00Z")
    assert d.outcome == "booked"


@pytest.mark.parametrize("name", ["ㅤ", "ー", "ـ", "ᅟᅠ", "ﾠ ​", "ーー"])
def test_a_granter_of_only_blank_or_modifier_letters_is_unnamed(name):
    d, res, _ = one([req()], auth=dict(AUTH, granted_by=name))
    assert (d.outcome, d.reasons) == ("take_message", ("authority_granter_unnamed",)) and res.evidence == ()


# ------------------------------------------------------------------------------------------------ AEGIS round 2
# The Inquisitor's round-2 probes (scratchpad inq2-f6/ev/rt-inquisitor), copied unchanged into test form.
PROBE1_PACK = dict(PROBE_PACK, resources=["chair-1"])


def test_r2_readback_failed_never_deletes_another_clients_entry_under_our_planned_id():
    eid = bw.booking_id("client-a", "breq-x") + "-chair-1"
    other = {"entry_id": eid, "resource_id": "chair-2", "booking_id": "bk-clientb", "booking_request_id": "breq-b7",
             "client_id": "client-b", "service_id": "cleaning", "start": "2026-06-03T20:00Z", "end": "2026-06-03T21:00Z",
             "status": "pending", "held_at": PROBE_NOW}
    c = bw.FixtureCalendar({"version": 1, "entries": [other], "faults": [
        {"kind": "read_fails", "read_number": 2, "booking_request_id": None, "resource_id": None}]})
    res = bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW)
    d = res.decisions[0]
    left = sum(1 for e in c.snapshot()["entries"] if e["client_id"] == "client-b")
    dels = [x for x in res.evidence if x["op"] == "delete" and x["result"] == "ok"]
    assert not (left == 0 and dels)
    assert (d.outcome, d.reasons, d.needs_person, left) == ("take_message", ("entry_id_collision",), True, 1)
    assert [x["op"] for x in res.evidence] == ["read:before_write"]       # nothing written, nothing deleted


def test_r2_a_write_refused_because_the_id_exists_is_a_collision_never_ours():
    eid = bw.booking_id("client-aa", "r1") + "-room-a"
    taken = entry(eid, "room-b", "2026-06-05T17:00Z", "2026-06-05T18:00Z", status="pending", held_at=NOW)
    c = cal()
    real, calls = c.write, []

    def taken_before_our_second_write(e, v):
        calls.append(e["entry_id"])
        if len(calls) == 2:
            c._entries.append(dict(taken))       # an unconditional writer: the version does not move
        return real(e, v)

    c.write = taken_before_our_second_write
    res = bw.execute(c, pack(), AUTH, [req(service="clean")], NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("entry_id_collision",), True)
    assert ("write", "collision") in [(e["op"], e["result"]) for e in res.evidence]
    assert [e["entry_id"] for e in c.snapshot()["entries"]] == [eid]       # ours removed, theirs untouched


def test_r2_no_read_no_delete_after_a_failed_read_back():
    d, res, c = one([req()], faults=[{"kind": "read_fails", "read_number": 2, "booking_request_id": None,
                                      "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_failed",), True)
    assert not [e for e in res.evidence if e["op"] == "delete"]
    assert [e["status"] for e in c.snapshot()["entries"]] == ["pending"]


def test_r2_an_overlap_that_lands_after_the_read_back_is_never_booked():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": []})
    real = c.confirm

    def confirm_after_foreign(eid):
        c._entries.append({"entry_id": "intruder", "resource_id": "chair-1", "booking_id": "bk-q",
                           "booking_request_id": "breq-q", "client_id": "client-b", "service_id": "cleaning",
                           "start": "2026-06-02T17:00Z", "end": "2026-06-02T18:00Z", "status": "pending",
                           "held_at": PROBE_NOW})
        c._version += 1
        return real(eid)

    c.confirm = confirm_after_foreign
    d = bw.execute(c, PROBE1_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW).decisions[0]
    on = [e for e in c.snapshot()["entries"] if e["resource_id"] == "chair-1" and e["start"] == "2026-06-02T17:00Z"]
    assert not (d.outcome == "booked" and len(on) >= 2 and not d.needs_person)
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_conflict",), True)
    assert "booked" not in d.caller_line


def test_r2_the_fixture_fault_for_a_late_overlap():
    late = entry("late", "dr-a", "2026-06-02T17:15Z", "2026-06-02T17:45Z", status="pending", held_at=NOW)
    d, _, _ = one([req()], faults=[{"kind": "foreign_before_confirm", "booking_request_id": "r1", "resource_id": None,
                                    "entry": late}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_conflict",), True)
    elsewhere = dict(late, start="2026-06-05T17:15Z", end="2026-06-05T17:45Z")
    d, _, _ = one([req()], faults=[{"kind": "foreign_before_confirm", "booking_request_id": "r1", "resource_id": None,
                                    "entry": elsewhere}])
    assert d.outcome == "booked"


def test_r2_an_entry_the_vendor_rewrote_to_another_client_is_still_ours_and_never_silently_left():
    d, res, c = one([req()], faults=[{"kind": "client_altered", "booking_request_id": "r1", "resource_id": "dr-a",
                                      "client_id": "client-zz"}])
    assert (d.outcome, d.needs_person) == ("take_message", True)
    assert set(d.reasons) == {"vendor_altered_entry", "vendor_write_failed", "rollback_failed"}
    assert not [e for e in res.evidence if e["op"] == "delete"]           # no longer looks ours: not deleted
    assert [e["client_id"] for e in c.snapshot()["entries"]] == ["client-zz"]


def test_r2_the_rollback_r2_probe_keeps_the_other_clients_booking():
    other = {"entry_id": "clientb-appt-1", "resource_id": "chair-2", "booking_id": "bk-clientb",
             "booking_request_id": "breq-x", "client_id": "client-b", "service_id": "cleaning",
             "start": "2026-06-02T20:00Z", "end": "2026-06-02T21:00Z", "status": "pending",
             "held_at": "2026-06-01T15:00:00Z"}
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "foreign_after_write", "booking_request_id": "breq-x", "resource_id": "chair-1", "entry": other}]})
    bw.execute(c, PROBE_PACK, PROBE_AUTH, PROBE_REQ, PROBE_NOW)
    assert sum(1 for e in c.snapshot()["entries"] if e["client_id"] == "client-b") == 1


def test_r2_a_confirm_the_vendor_reports_but_did_not_apply_is_never_booked():
    c = cal()
    c.confirm = lambda entry_id: c._version + 1          # says yes, changes nothing
    d = bw.execute(c, pack(), AUTH, [req()], NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_failed",), True)
    assert [e["status"] for e in c.snapshot()["entries"]] == ["pending"]


def test_r2_a_clean_up_whose_read_fails_deletes_nothing():
    late = entry("late", "hyg-a", "2026-06-02T16:45Z", "2026-06-02T17:30Z")
    d, res, c = one([req(service="clean")], faults=[
        {"kind": "foreign_after_write", "booking_request_id": "r1", "resource_id": "hyg-a", "entry": late},
        {"kind": "read_fails", "read_number": 2, "booking_request_id": None, "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("calendar_busy", "rollback_failed"), True)
    assert not [e for e in res.evidence if e["op"] == "delete"]
    assert sorted(e["entry_id"] for e in c.snapshot()["entries"]) == sorted(["late", f"{bw.booking_id('client-aa', 'r1')}-hyg-a"])


# ------------------------------------------------------------------------------------------------ AEGIS round 3
# The Inquisitor's round-3 probes (scratchpad inq3-f6/ev/rt-inquisitor), copied into test form; their common_f6
# pack, authority, request and entry helpers are reproduced here as R3_*.
R3_NOW = "2026-06-01T15:00:00Z"
R3_AUTH = {"authority_id": "auth-1", "client_id": "client-a", "tier": 0, "action": "write_booking",
           "granted_by": "Dana Lee", "granted_at": "2026-01-01T00:00:00Z", "revoked_at": None}


def r3_pack(resources=("chair-1", "chair-2"), needs=(("chair-1",),)):
    return {"client_id": "client-a", "time_zone": "America/Los_Angeles", "slot_minutes": 30, "lead_time_minutes": 60,
            "hours": {d: [["09:00", "17:00"]] for d in bw.DAYS}, "resources": list(resources),
            "services": {"cleaning": {"duration_minutes": 60, "buffer_minutes": 15, "price": "129",
                                      "needs": [list(g) for g in needs]}}}


def r3_req(rid="breq-x", start="2026-06-02T10:00", received="2026-06-01T14:00:00Z"):
    return {"booking_request_id": rid, "received_at": received, "service_id": "cleaning", "start_local": start,
            "asks_price": False, "caller_stated_price": None}


def r3_entry(eid, res, start, end, client="client-b", bid="bk-clientb", rid="breq-b7", status="pending"):
    return {"entry_id": eid, "resource_id": res, "booking_id": bid, "booking_request_id": rid, "client_id": client,
            "service_id": "cleaning", "start": start, "end": end, "status": status, "held_at": R3_NOW}


R3_EID = bw.booking_id("client-a", "breq-x") + "-chair-1"


def _r3_twin_cleanup():
    twin = r3_entry(R3_EID, "chair-2", "2026-06-03T20:00Z", "2026-06-03T21:00Z")
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "foreign_after_write", "booking_request_id": "breq-x", "resource_id": "chair-1", "entry": twin}]})
    res = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW)
    return res.decisions[0], res, c


def test_r3_dup_id_cleanup_never_deletes_the_twin():
    d, res, c = _r3_twin_cleanup()
    left_b = sum(1 for e in c.snapshot()["entries"] if e["client_id"] == "client-b")
    dels = [x for x in res.evidence if x["op"] == "delete" and x["result"] == "ok"]
    assert not (left_b == 0 and dels)                                     # the probe's CLAIM_FALSIFIED condition
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("duplicate_entry_ids", "readback_failed"), True)
    assert not [x for x in res.evidence if x["op"] in ("delete", "confirm")]
    assert ("read:read_back", "duplicate_entry_ids") in [(x["op"], x["result"]) for x in res.evidence]
    assert sorted(e["client_id"] for e in c.snapshot()["entries"]) == ["client-a", "client-b"]


def _r3_twin_replay():
    twin = r3_entry(R3_EID, "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z")
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "race", "booking_request_id": "breq-s", "resource_id": None, "entry": twin}]})
    d1 = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    r2 = bw.execute(c, r3_pack(), R3_AUTH, [r3_req("breq-s", "2026-06-02T14:00", "2026-06-01T13:00:00Z"), r3_req()],
                    R3_NOW)
    return d1, r2, c


def test_r3_a_replay_never_ignores_a_twin_that_overlaps_it():
    d1, r2, c = _r3_twin_replay()
    s, x = r2.decisions
    assert d1.outcome == "booked"
    at = [e for e in c.snapshot()["entries"] if e["resource_id"] == "chair-1" and e["start"] == "2026-06-02T17:00Z"]
    assert not (x.outcome == "booked" and x.caller_line.startswith("You are booked") and len(at) >= 2)
    assert (x.outcome, x.reasons, x.needs_person, x.idempotent_replay) == \
        ("take_message", ("calendar_unreadable", "duplicate_entry_ids"), True, False)
    assert (s.outcome, s.reasons, s.needs_person) == ("take_message", ("calendar_unreadable", "duplicate_entry_ids"),
                                                      True)


def test_r3_with_duplicate_detection_off_the_replay_overlap_still_refuses(monkeypatch):
    """Rule 2 stands on its own: only an entry proven ours by the full client-scoped predicate is left out of the
    replay's overlap check, so the twin (same entry id, another client) still counts."""
    monkeypatch.setattr(bw, "_duplicate_ids", lambda entries: False)
    _, r2, _ = _r3_twin_replay()
    x = r2.decisions[1]
    assert (x.outcome, x.reasons, x.needs_person) == ("take_message", ("readback_conflict",), True)


def test_r3_with_duplicate_detection_off_no_delete_is_issued_for_an_id_shown_twice(monkeypatch):
    """Rule 3 stands on its own: a delete goes only to an entry the read just before it showed exactly once."""
    monkeypatch.setattr(bw, "_duplicate_ids", lambda entries: False)
    d, res, c = _r3_twin_cleanup()
    assert not [x for x in res.evidence if x["op"] == "delete"]
    assert d.needs_person and "rollback_failed" in d.reasons and d.outcome == "take_message"
    assert sorted(e["client_id"] for e in c.snapshot()["entries"]) == ["client-a", "client-b"]


def test_r3_with_duplicate_detection_off_the_final_read_overlap_ignores_ids_alone(monkeypatch):
    monkeypatch.setattr(bw, "_duplicate_ids", lambda entries: False)
    twin = r3_entry(R3_EID, "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z")
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "foreign_before_confirm", "booking_request_id": "breq-x", "resource_id": None, "entry": twin}]})
    d = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert d.outcome != "booked" and d.needs_person


def test_r3_the_proven_ours_predicate_needs_client_request_and_entry_id():
    run_ = bw._Run(bw._read_pack(r3_pack()), None, 0, None, False)
    bid = bw.booking_id("client-a", "breq-x")
    mine = r3_entry(R3_EID, "chair-1", "a", "b", client="client-a", bid=bid, rid="breq-x")
    assert run_._proven_ours(mine, "breq-x", bid, {R3_EID})
    assert not run_._proven_ours(dict(mine, client_id="client-b"), "breq-x", bid, {R3_EID})
    assert not run_._proven_ours(dict(mine, booking_id="bk-z", booking_request_id="breq-y"), "breq-x", bid, {R3_EID})
    assert not run_._proven_ours(mine, "breq-x", bid, {"other"})


def test_r3_every_overlap_check_counts_an_entry_under_our_id_that_is_not_ours():
    """Unit check of the rule (the end-to-end paths also refuse such an entry for being under an id we wrote)."""
    run_ = bw._Run(bw._read_pack(r3_pack()), None, 0, None, False)
    svc = run_.p["services"]["cleaning"]
    bid = bw.booking_id("client-a", "breq-x")
    start, end = _m("2026-06-02T17:00Z"), _m("2026-06-02T18:00Z")
    ours = r3_entry(R3_EID, "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", client="client-a", bid=bid,
                    rid="breq-x")
    twin = r3_entry(R3_EID, "chair-1", "2026-06-02T17:30Z", "2026-06-02T18:30Z")
    assert run_._overlapped([ours, twin], [ours], ["chair-1"], svc, start, end, "breq-x", bid)
    assert not run_._overlapped([ours], [ours], ["chair-1"], svc, start, end, "breq-x", bid)


def test_r3_a_replay_counts_a_twin_of_its_entry_id_without_the_duplicate_check(monkeypatch):
    monkeypatch.setattr(bw, "_duplicate_ids", lambda entries: False)
    bid = bw.booking_id("client-a", "breq-x")
    ours = r3_entry(R3_EID, "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", client="client-a", bid=bid,
                    rid="breq-x", status="confirmed")
    twin = r3_entry(R3_EID, "chair-1", "2026-06-02T17:30Z", "2026-06-02T18:30Z", status="confirmed")
    d = bw.execute(bw.FixtureCalendar({"version": 1, "entries": [ours, twin], "faults": []}), r3_pack(), R3_AUTH,
                   [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_conflict",), True)


def _twins(resource="chair-2", start="2026-06-05T17:00Z", end="2026-06-05T18:00Z"):
    return [r3_entry("dupe", resource, start, end, status="confirmed"),
            r3_entry("dupe", resource, "2026-06-06T17:00Z", "2026-06-06T18:00Z", status="confirmed")]


def test_r3_a_calendar_state_with_duplicate_ids_is_accepted_and_every_read_of_it_fails():
    c = bw.FixtureCalendar({"version": 1, "entries": _twins(), "faults": []})
    res = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("calendar_unreadable", "duplicate_entry_ids"),
                                                      True)
    assert [(x["op"], x["result"]) for x in res.evidence] == [("read:before_write", "duplicate_entry_ids")]
    assert "booked" not in d.caller_line and d.caller_line == bw.MESSAGE_LINE


def test_r3_the_dry_run_fails_closed_on_duplicate_ids_too():
    c = bw.FixtureCalendar({"version": 1, "entries": _twins(), "faults": []})
    d = bw.plan(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("calendar_unreadable", "duplicate_entry_ids"),
                                                      True)
    assert c.snapshot()["entries"] == _twins()


def test_r3_the_final_read_with_duplicate_ids_is_never_booked_and_deletes_nothing():
    c = bw.FixtureCalendar({"version": 1, "entries": _twins()[:1], "faults": [
        {"kind": "foreign_before_confirm", "booking_request_id": "breq-x", "resource_id": None,
         "entry": _twins()[1]}]})
    res = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("duplicate_entry_ids", "readback_failed"), True)
    assert not [x for x in res.evidence if x["op"] == "delete"]
    assert [e["status"] for e in c.snapshot()["entries"] if e["client_id"] == "client-a"] == ["confirmed"]


def test_r3_a_clean_up_read_with_duplicate_ids_deletes_nothing():
    p = r3_pack(("chair-1", "room-1", "room-2"), (("chair-1",), ("room-1",)))
    twin = r3_entry(R3_EID, "room-2", "2026-06-03T20:00Z", "2026-06-03T21:00Z")
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [   # the twin also moves the version: a conflict
        {"kind": "foreign_after_write", "booking_request_id": "breq-x", "resource_id": "chair-1", "entry": twin}]})
    res = bw.execute(c, p, R3_AUTH, [r3_req()], R3_NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == \
        ("take_message", ("calendar_busy", "duplicate_entry_ids", "rollback_failed"), True)
    assert not [x for x in res.evidence if x["op"] == "delete"]
    assert sorted(e["client_id"] for e in c.snapshot()["entries"]) == ["client-a", "client-b"]


def test_r3_a_verifying_read_with_duplicate_ids_is_not_clean():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "corrupt_write", "booking_request_id": "breq-x", "resource_id": "chair-1"}]})
    real = c.delete

    def delete_then_twins(eid):
        real(eid)
        c._entries.extend(_twins())

    c.delete = delete_then_twins
    d = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.needs_person) == ("take_message", True)
    assert {"duplicate_entry_ids", "rollback_failed", "vendor_write_failed"} <= set(d.reasons)


def test_r3_a_closing_read_with_duplicate_ids_offers_nothing_and_asks_a_person():
    block = r3_entry("blk", "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", status="confirmed")
    c = bw.FixtureCalendar({"version": 1, "entries": [block], "faults": []})
    real, n = c.read, [0]

    def second_read_has_twins():
        n[0] += 1
        if n[0] == 2:
            c._entries.extend(_twins())
        return real()

    c.read = second_read_has_twins
    d = bw.execute(c, r3_pack(), R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person, d.alternatives) == \
        ("take_message", ("alternatives_unavailable", "duplicate_entry_ids", "slot_taken"), True, ())


R3_TWO = r3_pack(("chair-1", "room-1"), (("chair-1",), ("room-1",)))


def test_r3_partial_confirm_probe_a_retry_finds_half_a_booking_and_asks_a_person():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": []})
    real, n = c.confirm, [0]

    def flaky(eid):
        n[0] += 1
        if n[0] == 2:
            raise bw.VendorError("second confirm fails")
        return real(eid)

    c.confirm = flaky
    d = bw.execute(c, R3_TWO, R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("confirm_failed", "rollback_failed"), True)
    assert [(e["resource_id"], e["status"]) for e in c.snapshot()["entries"]] == [("chair-1", "confirmed")]
    d2 = bw.execute(c, R3_TWO, R3_AUTH, [r3_req()], "2026-06-01T15:10:00Z").decisions[0]
    assert not (d.outcome == "booked" or not d.needs_person or d2.outcome == "booked")
    assert (d2.outcome, d2.reasons, d2.needs_person) == ("take_message", ("partial_booking",), True)


def test_r3_the_per_resource_confirm_fault_and_the_clean_up_reads_again_after_confirms():
    fault = {"kind": "confirm_fails", "booking_request_id": "breq-x", "resource_id": "room-1"}
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [fault]})
    res = bw.execute(c, R3_TWO, R3_AUTH, [r3_req(), r3_req(received="2026-06-01T14:00:30Z")], R3_NOW)
    a, b = res.decisions
    assert (a.outcome, a.reasons, a.needs_person) == ("take_message", ("confirm_failed", "rollback_failed"), True)
    assert (b.outcome, b.reasons, b.needs_person) == ("take_message", ("partial_booking",), True)
    ops = [(x["op"], x["result"]) for x in res.evidence]
    i = ops.index(("confirm", "failed"))
    assert ops[i + 1] == ("read:before_cleanup", "ok")
    assert ("delete", "failed") not in ops                              # the confirmed entry is not even tried
    assert [(e["resource_id"], e["status"]) for e in c.snapshot()["entries"]] == [("chair-1", "confirmed")]
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [dict(fault, resource_id="chair-1")]})
    d = bw.execute(c, R3_TWO, R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("confirm_failed",), True)
    assert c.snapshot()["entries"] == []


@pytest.mark.parametrize("change", ["service", "time", "bid", "extra"])
def test_r3_confirmed_entries_of_ours_that_are_not_one_whole_booking_are_partial(change):
    bid = bw.booking_id("client-a", "breq-x")
    base = dict(client="client-a", bid=bid, rid="breq-x", status="confirmed")
    es = [r3_entry(f"{bid}-chair-1", "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **base),
          r3_entry(f"{bid}-room-1", "room-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **base)]
    if change == "service":
        es[1]["service_id"] = "massage"
    elif change == "time":
        es[1]["end"] = "2026-06-02T18:30Z"
    elif change == "bid":
        es[1]["booking_id"] = "bk-other"
    else:
        es.append(r3_entry(f"{bid}-room-2", "room-2", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **base))
    p = r3_pack(("chair-1", "room-1", "room-2"), (("chair-1",), ("room-1", "room-2")))
    d = bw.execute(bw.FixtureCalendar({"version": 1, "entries": es, "faults": []}), p, R3_AUTH, [r3_req()],
                   R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("partial_booking",), True)


def test_r3_a_whole_confirmed_booking_of_ours_at_another_time_is_the_plain_id_conflict():
    bid = bw.booking_id("client-a", "breq-x")
    base = dict(client="client-a", bid=bid, rid="breq-x", status="confirmed")
    es = [r3_entry(f"{bid}-chair-1", "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **base),
          r3_entry(f"{bid}-room-1", "room-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", **base)]
    d = bw.execute(bw.FixtureCalendar({"version": 1, "entries": es, "faults": []}), R3_TWO, R3_AUTH,
                   [r3_req(start="2026-06-02T11:00")], R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("request_id_conflict",), False)


# ------------------------------------------------------------------------------------------------ AEGIS round 4
# The Inquisitor's round-4 probes (scratchpad inq4-f6/ev/rt-inquisitor), copied into test form: the probe's own
# marker condition is asserted false, then the decision is pinned.
R4_PACK = r3_pack(("chair-1", "room-1", "room-2"), (("chair-1",), ("room-1",)))
R4_TWIN_ID = bw.booking_id("client-a", "breq-x") + "-room-1"


def _r4_confirm_twin(twin_resource="room-2", twin_id=R4_TWIN_ID, status="pending", start="2026-06-03T20:00Z",
                     end="2026-06-03T21:00Z"):
    twin = dict(r3_entry(twin_id, twin_resource, start, end, status=status), held_at=R3_NOW)
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "foreign_before_confirm", "booking_request_id": "breq-x", "resource_id": None, "entry": twin}]})
    res = bw.execute(c, R4_PACK, R3_AUTH, [r3_req()], R3_NOW)
    return res.decisions[0], res, c


def test_r4_confirm_twin_probe_a_twin_arriving_before_the_second_confirm_is_never_confirmed():
    d, res, c = _r4_confirm_twin()
    b = [e for e in c.snapshot()["entries"] if e["client_id"] == "client-b"]
    on_twin = sum(1 for x in res.evidence if x["op"] == "confirm" and x["entry_id"] == R4_TWIN_ID and x["result"] == "ok")
    assert not (b and b[0]["status"] == "confirmed" and on_twin)          # the probe's CONFIRM_ALTERED_FOREIGN_TWIN
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("duplicate_entry_ids", "readback_failed"), True)
    assert not d.confirmed_by_readback and d.caller_line == bw.MESSAGE_LINE
    assert [(x["op"], x["result"]) for x in res.evidence][-2:] == [("confirm", "ok"),
                                                                    ("read:before_confirm", "duplicate_entry_ids")]
    assert not [x for x in res.evidence if x["op"] == "delete"]           # no read, no delete
    assert b == [dict(r3_entry(R4_TWIN_ID, "room-2", "2026-06-03T20:00Z", "2026-06-03T21:00Z"), held_at=R3_NOW)]
    mine = sorted((e["resource_id"], e["status"]) for e in c.snapshot()["entries"] if e["client_id"] == "client-a")
    assert mine == [("chair-1", "confirmed"), ("room-1", "pending")]
    retry = bw.execute(c, R4_PACK, R3_AUTH, [r3_req()], "2026-06-01T15:02:00Z").decisions[0]
    assert retry.outcome == "take_message" and retry.needs_person


@pytest.mark.parametrize("kw", [dict(twin_resource="room-1", status="confirmed", start="2026-06-02T17:00Z",
                                     end="2026-06-02T18:00Z"),
                                dict(twin_id=bw.booking_id("client-a", "breq-x") + "-chair-1")])
def test_r4_a_twin_over_our_slot_or_of_the_entry_just_confirmed_stops_the_confirms(kw):
    d, res, c = _r4_confirm_twin(**kw)
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("duplicate_entry_ids", "readback_failed"), True)
    assert [x["entry_id"][-7:] for x in res.evidence if x["op"] == "confirm"] == ["chair-1"]
    assert [e["status"] for e in c.snapshot()["entries"] if e["client_id"] == "client-b"] == [kw.get("status", "pending")]


def test_r4_with_duplicate_detection_off_a_confirm_still_needs_its_target_shown_exactly_once(monkeypatch):
    """The check before each confirm stands on its own: a target id shown twice is never confirmed."""
    monkeypatch.setattr(bw, "_duplicate_ids", lambda entries: False)
    d, res, c = _r4_confirm_twin()
    assert d.outcome == "take_message" and d.needs_person and "readback_conflict" in d.reasons
    assert not [x for x in res.evidence if x["op"] == "confirm" and x["entry_id"] == R4_TWIN_ID]
    assert not [x for x in res.evidence if x["op"] == "delete" and x["entry_id"] == R4_TWIN_ID]
    assert [e["status"] for e in c.snapshot()["entries"] if e["client_id"] == "client-b"] == ["pending"]


def _r4_between_confirms(change):
    """A two-resource booking; after the first confirm, ``change`` alters what the vendor holds under the second
    entry id (the vendor's own doing, between our confirms)."""
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": []})
    real = c.confirm

    def confirm(eid):
        out = real(eid)
        if eid.endswith("-chair-1"):
            change(c._entries)
        return out

    c.confirm = confirm
    res = bw.execute(c, R4_PACK, R3_AUTH, [r3_req()], R3_NOW)
    return res.decisions[0], res, c


def _r4_set(field, value):
    def change(entries):
        for e in entries:
            if e["entry_id"] == R4_TWIN_ID:
                e[field] = value
    return change


@pytest.mark.parametrize("name,change,reasons", [
    ("not this client's", _r4_set("client_id", "client-b"), ("readback_conflict", "rollback_failed",
                                                            "vendor_altered_entry")),
    ("not this request", _r4_set("booking_request_id", "breq-z"), None),
    ("moved", _r4_set("start", "2026-06-02T17:30Z"), ("readback_conflict", "rollback_failed", "vendor_altered_entry")),
    ("already confirmed", _r4_set("status", "confirmed"), ("readback_conflict", "rollback_failed")),
    ("gone", lambda es: es.remove(next(e for e in es if e["entry_id"] == R4_TWIN_ID)),
     ("readback_conflict", "rollback_failed")),
])
def test_r4_a_target_not_shown_once_as_ours_unchanged_and_pending_is_never_confirmed(name, change, reasons):
    d, res, c = _r4_between_confirms(change)
    assert d.outcome == "take_message" and d.needs_person and not d.confirmed_by_readback
    assert "readback_conflict" in d.reasons
    if reasons is not None:
        assert d.reasons == reasons
    assert [x["entry_id"][-7:] for x in res.evidence if x["op"] == "confirm"] == ["chair-1"]


def test_r4_a_pending_target_unchanged_is_confirmed_and_booked():
    d, res, c = _r4_between_confirms(lambda es: None)
    assert d.outcome == "booked"
    ops = [x["op"] for x in res.evidence]
    assert ops.count("read:before_confirm") == ops.count("confirm") == 2


def test_r4_a_read_before_a_confirm_that_fails_confirms_and_deletes_nothing_more():
    # reads: 1 pre-read, 2 read-back, 3 before the first confirm, 4 before the second
    d, res, c = one([req(service="clean")], faults=[{"kind": "read_fails", "read_number": 4, "booking_request_id": None,
                                                     "resource_id": None}])
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_failed",), True)
    assert [x["op"] for x in res.evidence].count("confirm") == 1
    assert not [x for x in res.evidence if x["op"] == "delete"]
    assert sorted(e["status"] for e in c.snapshot()["entries"]) == ["confirmed", "pending"]


def test_r4_half_confirmed_retry_probe_is_partial_booking_with_a_person():
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": [
        {"kind": "confirm_fails", "booking_request_id": "breq-x", "resource_id": "room-1"},
        {"kind": "delete_fails", "booking_request_id": "breq-x", "resource_id": None}]})
    d1 = bw.execute(c, R3_TWO, R3_AUTH, [r3_req()], R3_NOW).decisions[0]
    st = sorted((e["resource_id"], e["status"]) for e in c.snapshot()["entries"])
    assert (d1.outcome, d1.reasons, d1.needs_person) == ("take_message", ("confirm_failed", "rollback_failed"), True)
    assert st == [("chair-1", "confirmed"), ("room-1", "pending")]
    d2 = bw.execute(c, R3_TWO, R3_AUTH, [r3_req()], "2026-06-01T15:02:00Z").decisions[0]
    assert not ("partial_booking" not in d2.reasons and not d2.needs_person)   # the probe's HALF_CONFIRMED marker
    assert (d2.outcome, d2.reasons, d2.needs_person) == ("take_message", ("partial_booking",), True)
    assert d2.caller_line == bw.MESSAGE_LINE


@pytest.mark.parametrize("held_at", [R3_NOW, "2026-06-01T14:00:00Z", "2026-06-01T16:00:00Z"])
def test_r4_any_mix_of_confirmed_and_pending_entries_of_ours_is_partial_whatever_the_hold_age(held_at):
    bid = bw.booking_id("client-a", "breq-x")
    base = dict(client="client-a", bid=bid, rid="breq-x")
    es = [r3_entry(f"{bid}-chair-1", "chair-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", status="pending", **base),
          r3_entry(f"{bid}-room-1", "room-1", "2026-06-02T17:00Z", "2026-06-02T18:00Z", status="confirmed", **base)]
    es[0]["held_at"] = held_at
    for batch in ([r3_req()], [r3_req(), r3_req(received="2026-06-01T14:00:30Z")]):
        res = bw.execute(bw.FixtureCalendar({"version": 1, "entries": es, "faults": []}), R3_TWO, R3_AUTH, batch,
                         R3_NOW)
        for d in res.decisions:
            assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("partial_booking",), True)
    d = bw.plan(bw.FixtureCalendar({"version": 1, "entries": es, "faults": []}), R3_TWO, R3_AUTH, [r3_req()],
                R3_NOW).decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("partial_booking",), True)


def test_r4_a_first_target_changed_before_any_confirm_is_cleaned_up_from_that_read():
    """The vendor moves our first entry between the read-back and the read before the first confirm: nothing is
    confirmed, and the clean-up from that read removes both pending holds (a verifying read shows none left)."""
    c = bw.FixtureCalendar({"version": 1, "entries": [], "faults": []})
    real, n = c.read, [0]
    first_id = bw.booking_id("client-a", "breq-x") + "-chair-1"

    def read():
        n[0] += 1
        if n[0] == 3:
            for e in c._entries:
                if e["entry_id"] == first_id:
                    e["start"] = "2026-06-02T17:30Z"
        return real()

    c.read = read
    res = bw.execute(c, R4_PACK, R3_AUTH, [r3_req()], R3_NOW)
    d = res.decisions[0]
    assert (d.outcome, d.reasons, d.needs_person) == ("take_message", ("readback_conflict", "vendor_altered_entry"), True)
    assert not [x for x in res.evidence if x["op"] == "confirm"]
    assert [x["result"] for x in res.evidence if x["op"] == "delete"] == ["ok", "ok"]
    assert c.snapshot()["entries"] == []
