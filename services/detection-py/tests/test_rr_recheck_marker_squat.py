"""Lane C re-check: a void marker id held outside rr_recheck (AEGIS rt-blackout, Dec 11 2026, on 106dbb0).

ledger-rust event ids are global across departments (persistence.rs ``append_event``: one ``event_index``), and the
plain marker id ``rrc.<key40>.void`` is computable from the request ids. A writer of another department that holds it
first makes the ledger answer 409 for it forever, and this department never reads the holder. Before the fix,
``_mark_voids`` returned on that 409, the record stayed first in the queue, so no other void was ever marked, and an
older build (which learns void only from a marker) replayed a void result as ``fixed`` with an estimate.

Now: a record whose marker is not written goes to the back of the queue; a 409 whose holder a read of rr_recheck does
not show is re-recorded under ``rrc.<key40>.void.<32 hex random>``; a request makes at most VOID_MARKS_PER_REQUEST
marker writes in total. Also here: kill tests for rt-mutagen m11 (drain rate), m15 (the marker payload's rule text)
and m16 (a non-strict supersession that is not read back is not sent again).

The stand-in (tests/_ledger_standin.py) looks event ids up across departments, as ledger-rust does. Fake data only."""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
import rr_recheck_ledger as rl
from _ledger_standin import StandinLedger
from conftest import TEST_SERVICE_TOKEN
from store_connector.ledger import LedgerConflict, LedgerNotRecorded, LedgerUnreadable, payload_sha256
from test_lane_c_mutation_kills import (
    PAYLOAD_SHA,
    ListLedger,
    hexkey,
    process as hook_process,
    result_entry,
    run as run4,
    s1_body,
    s2_body,
    void_pair,
)
from test_rr_recheck_void_markers import unmarked_loser
from test_rr_recheck_race import VOIDED, process, run

PATH = "/revenue-recovery/recheck"
RANDOM_ID = re.compile(r"rrc\.([0-9a-f]{40})\.void\.[0-9a-f]{32}")
# The marker payload's rule, as a literal: a change to rr_recheck.VOID_RULE changes the payload hash on the ledger.
RULE_TEXT = ("A re-check result recorded under a fix id or snapshot id whose first record in ledger order has other "
             "content is void: it binds nothing, is in no history, is never replayed and carries no figure.")


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


def squat(led: StandinLedger, event_id: str) -> None:
    """A writer scoped to another department (rr_store) takes ``event_id`` first."""
    assert led.append({"event_id": event_id, "department": "rr_store", "event_type": "rr_store_note",
                       "actor": "detection_py", "subject_id": "squat-1", "payload_sha256": "cd" * 32,
                       "summary": "held"}) == 201


def loser_key(y: Callable[[str], dict]) -> str:
    return rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(y("snap-b")))[:40]


def marker_calls(led: StandinLedger) -> list[tuple[int, str]]:
    return [(c["code"], c["event_id"]) for c in led.calls if ".void" in c["event_id"]]


# ------------------------------------------------------------------ the break, through the real route
def test_the_route_records_a_squatted_marker_under_a_random_id_and_once(led, monkeypatch):
    # the plain id is held in rr_store BEFORE the void exists (it is computable from the request ids)
    from test_rr_recheck_race import h1_bodies
    _x, y = h1_bodies()
    k = loser_key(y)
    squat(led, rl.void_event_id(k))
    x, y, _p1 = unmarked_loser(led)
    client = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    monkeypatch.setattr(api, "RECHECK", process(led))
    r = client.post(PATH, json=x("snap-a"))                      # a replay of the winner: same answer as ever
    assert r.status_code == 200 and r.json()["status"] == "not_fixed"
    (marker,) = led.events(VOIDED)
    assert marker["department"] == "rr_recheck" and RANDOM_ID.fullmatch(marker["event_id"]).group(1) == k
    assert marker["summary"] == "rrc2v fix s=snap-b"
    calls = marker_calls(led)
    assert calls == [(201, rl.void_event_id(k)),                    # the squat itself, in rr_store
                     (409, rl.void_event_id(k)), (201, marker["event_id"])]
    # the void is still refused, by this process and after a restart, and nothing more is written
    r = client.post(PATH, json=y("snap-b"))
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "FIX_ID_CONFLICT"
    monkeypatch.setattr(api, "RECHECK", process(led))
    r = client.post(PATH, json=y("snap-b"))
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "FIX_ID_CONFLICT"
    r = client.post(PATH, json=x("snap-a"))
    assert r.status_code == 200 and r.json()["status"] == "not_fixed"
    assert marker_calls(led) == calls
    assert api.RECHECK._index.unmarked == {}


def test_a_squatted_marker_id_never_blocks_the_next_void(led):
    """Two void results, the first one's plain marker id held in rr_store: both are marked by one request."""
    from test_rr_recheck_race import h1_bodies
    x, y = h1_bodies()
    k = loser_key(y)
    squat(led, rl.void_event_id(k))
    unmarked_loser(led)
    # a second void, on another fix id: y2 races x2
    x2 = lambda sid: _with_fix(x(sid), "fix-cart-flow-5")           # noqa: E731
    y2 = lambda sid: _with_fix(y(sid), "fix-cart-flow-5")           # noqa: E731
    p1, p2 = process(led), process(led)
    p2.ledger.down = (VOIDED,)
    p2.ledger.after_read = lambda: run(p1, x2("snap-c"))
    assert run(p2, y2("snap-d"))[:2] == (409, "FIX_ID_CONFLICT")
    k2 = rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(y2("snap-d")))[:40]
    assert [e["event_id"] for e in led.events(VOIDED) if k2 in e["event_id"]] == []    # B: no marker yet
    p4 = process(led)
    assert run(p4, x("snap-a"))[:2] == (200, "not_fixed")
    ids = sorted(e["event_id"] for e in led.events(VOIDED))
    assert rl.void_event_id(k2) in ids and len(ids) == 2
    assert any(RANDOM_ID.fullmatch(i) and i.startswith(f"rrc.{k}.void.") for i in ids)
    assert p4._index.unmarked == {}


def _with_fix(body: dict, fix_id: str) -> dict:
    body["fix"]["fix_id"] = fix_id
    return body


# ------------------------------------------------------------------ in-process doubles for the queue rules
class SquatLedger(ListLedger):
    """ListLedger with ids held outside rr_recheck (``foreign``: a predicate on the id; LedgerConflict, never read
    back), ids whose write is not recorded (``down``), and one-shot hooks run before a write (``before``)."""

    def __init__(self) -> None:
        super().__init__()
        self.foreign: Callable[[str], bool] = lambda event_id: False
        self.down: Callable[[str], bool] = lambda event_id: False
        self.before: dict[str, Callable[[], None]] = {}

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        hook = self.before.pop(event_id, None)
        if hook is not None:
            hook()
        if self.down(event_id):
            self.calls.append((event_id, False))
            raise LedgerNotRecorded("down")
        if self.foreign(event_id):
            self.calls.append((event_id, False))
            raise LedgerConflict("held in another department")
        super().record(event_id, event_type, subject_id, payload, summary)


def voids(led: ListLedger, n: int) -> list[str]:
    """``n`` void results with no marker (each a winner and a loser on its own fix key); the losers' keys in order."""
    keys = []
    for i in range(n):
        a = result_entry(0, 7000 + 2 * i, client="c" * 16, fix_key=hexkey("vk", i, 16), fix_content="1" * 32,
                         sid=f"snap-w{i}")
        b = result_entry(0, 7001 + 2 * i, client="c" * 16, fix_key=hexkey("vk", i, 16), fix_content="2" * 32,
                         sid=f"snap-l{i}")
        for e in (a, b):
            led.append({k: e[k] for k in ("event_id", "event_type", "subject_id", "payload_sha256", "summary")})
        keys.append(hexkey("key", 7001 + 2 * i, 40))
    return keys


def void_writes(led: ListLedger) -> list[str]:
    return [c[0] for c in led.calls if ".void" in c[0]]


def test_m11_one_request_marks_every_missing_void_up_to_the_cap_and_the_rest_next():
    led = SquatLedger()
    keys = voids(led, 20)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(k) for k in keys[:16]]
    assert list(svc._index.unmarked) == keys[16:]
    assert run4(svc, s1_body())[:2] == (200, "fixed")              # a replay marks the other 4
    assert void_writes(led) == [rl.void_event_id(k) for k in keys]
    assert svc._index.unmarked == {}
    assert run4(svc, s1_body())[0] == 200
    assert len(void_writes(led)) == 20


def test_two_unmarked_voids_are_both_marked_by_one_request():
    led = SquatLedger()
    keys = voids(led, 2)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(k) for k in keys] and svc._index.unmarked == {}


@pytest.mark.parametrize("path", ["new", "void-key", "admission-refusal", "replay"])
def test_the_cap_holds_per_request_in_total_whatever_the_answer(path):
    """rt-siphon: run() marks once; _new / the void paths no longer mark first (up to 32 writes per request before).
    A backlog of 41 void results; each kind of request makes exactly 16 marker writes."""
    led = SquatLedger()
    if path == "void-key":
        _void_s1(led)                                  # S1's own result is void (another fix content came first)
    voids(led, 40)
    svc = rr_recheck.RecheckService(ledger=led)
    if path == "void-key":
        assert run4(svc, s1_body())[:2] == (409, "FIX_ID_CONFLICT")
    elif path == "new":
        assert run4(svc, s1_body())[:3][:2] == (200, "fixed")
    else:
        assert run4(svc, s1_body())[:2] == (200, "fixed")
        led.calls.clear()
        if path == "replay":
            assert run4(svc, s1_body())[:2] == (200, "fixed")
        else:
            other = s2_body()
            other["fix"]["applied_at"] = "2026-03-02T00:00:00Z"      # the same fix id, other content
            assert run4(svc, other)[:2] == (409, "FIX_ID_CONFLICT")
    assert len(void_writes(led)) == rr_recheck.VOID_MARKS_PER_REQUEST == 16


def _void_s1(led: ListLedger) -> None:
    """Put on ``led``: another fix content under S1's fix key, then S1's real result event (void: ``fix``)."""
    ids = rr_recheck._Ids.of(rr_recheck.RecheckRequest.model_validate(s1_body()))
    first = result_entry(0, 6001, client=ids.client, fix_key=ids.fix_key, fix_content="3" * 32, sid="snap-first")
    led.append({k: first[k] for k in ("event_id", "event_type", "subject_id", "payload_sha256", "summary")})
    own = ListLedger()
    assert run4(rr_recheck.RecheckService(ledger=own), s1_body())[:2] == (200, "fixed")
    (entry,) = own.entries
    assert entry["event_id"] == rl.result_event_id(ids.key40)
    led.append({k: entry[k] for k in ("event_id", "event_type", "subject_id", "payload_sha256", "summary")})


def test_a_squatted_plain_id_costs_two_writes_of_the_same_cap():
    led = SquatLedger()
    keys = voids(led, 20)
    led.foreign = lambda event_id: event_id == rl.void_event_id(keys[0])
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    writes = void_writes(led)
    assert len(writes) == 16
    assert writes[0] == rl.void_event_id(keys[0]) and RANDOM_ID.fullmatch(writes[1])
    assert writes[1].startswith(f"rrc.{keys[0]}.void.")
    assert writes[2:] == [rl.void_event_id(k) for k in keys[1:15]]
    assert keys[0] not in svc._index.unmarked and list(svc._index.unmarked) == keys[15:]


def test_the_random_ids_differ_per_attempt_and_a_held_one_is_skipped_not_fatal():
    """Both the plain and the random id refused as held: the record goes to the back; the others are marked."""
    led = SquatLedger()
    keys = voids(led, 3)
    led.foreign = lambda event_id: event_id.startswith(f"rrc.{keys[0]}.void")
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    writes = void_writes(led)
    assert writes[0] == rl.void_event_id(keys[0]) and RANDOM_ID.fullmatch(writes[1])
    assert writes[2:] == [rl.void_event_id(k) for k in keys[1:]]
    assert list(svc._index.unmarked) == [keys[0]]
    assert run4(svc, s1_body())[0] == 200
    again = void_writes(led)[4:]
    assert again[0] == rl.void_event_id(keys[0]) and RANDOM_ID.fullmatch(again[1]) and again[1] != writes[1]
    led.foreign = lambda event_id: event_id == rl.void_event_id(keys[0])
    assert run4(svc, s1_body())[0] == 200
    assert svc._index.unmarked == {}


def test_a_marker_the_ledger_did_not_record_goes_to_the_back_and_stops_the_request():
    led = SquatLedger()
    keys = voids(led, 3)
    led.down = lambda event_id: event_id == rl.void_event_id(keys[0])
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200                       # best effort: the answer stands
    assert void_writes(led) == [rl.void_event_id(keys[0])]      # not recorded: the ledger is not taking writes
    assert list(svc._index.unmarked) == [keys[1], keys[2], keys[0]]
    assert run4(svc, s1_body())[0] == 200                       # the next request starts with the others
    assert void_writes(led)[1:] == [rl.void_event_id(keys[1]), rl.void_event_id(keys[2]), rl.void_event_id(keys[0])]
    assert list(svc._index.unmarked) == [keys[0]]
    led.down = lambda event_id: False
    assert run4(svc, s1_body())[0] == 200
    assert svc._index.unmarked == {}


def test_a_marker_not_read_back_goes_to_the_back_and_stops_the_request():
    led = SquatLedger()
    keys = voids(led, 2)
    svc = rr_recheck.RecheckService(ledger=led)
    real = led.read_events
    state = {"fail": False}

    def read(after_seq, limit):
        if state["fail"]:
            raise LedgerUnreadable("down")
        return real(after_seq, limit)
    led.read_events = read
    led.before[rl.void_event_id(keys[0])] = lambda: state.update(fail=True)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(keys[0])]
    assert list(svc._index.unmarked) == [keys[1], keys[0]]
    state["fail"] = False
    assert run4(svc, s1_body())[0] == 200
    assert svc._index.unmarked == {}
    assert void_writes(led)[1:] == [rl.void_event_id(keys[1])]   # keys[0]'s marker was recorded: read back now


def test_a_conflict_whose_re_read_fails_goes_to_the_back_and_stops():
    led = SquatLedger()
    keys = voids(led, 2)
    led.foreign = lambda event_id: event_id == rl.void_event_id(keys[0])
    svc = rr_recheck.RecheckService(ledger=led)
    real = led.read_events
    state = {"fail": False}

    def read(after_seq, limit):
        if state["fail"]:
            raise LedgerUnreadable("down")
        return real(after_seq, limit)
    led.read_events = read
    led.before[rl.void_event_id(keys[0])] = lambda: state.update(fail=True)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(keys[0])]       # no random id without a read of rr_recheck
    assert list(svc._index.unmarked) == [keys[1], keys[0]]


def test_a_conflict_held_by_this_records_own_marker_writes_no_random_id():
    """The plain id is taken, a moment before our write, by this record's marker in rr_recheck with other payload
    (another build's rule text): the re-read marks the record; no random marker is written."""
    led = SquatLedger()
    (k,) = voids(led, 1)
    other = {"event_id": rl.void_event_id(k), "event_type": rl.EVENT_VOIDED, "subject_id": "rrf1-" + "0" * 40,
             "payload_sha256": "e" * 64, "summary": "rrc2v fix s=snap-l0"}
    led.before[rl.void_event_id(k)] = lambda: led.append(other)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(k)]
    assert svc._index.unmarked == {} and svc._index.records[k].void_marked is True


def test_a_squat_on_the_last_unit_of_the_cap_leaves_the_record_for_the_next_request():
    led = SquatLedger()
    keys = voids(led, 17)
    led.foreign = lambda event_id: event_id == rl.void_event_id(keys[15])
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    writes = void_writes(led)
    assert writes == [rl.void_event_id(k) for k in keys[:16]]     # the 16th write is the squatted plain id
    assert list(svc._index.unmarked) == [keys[16], keys[15]]
    assert run4(svc, s1_body())[0] == 200
    writes = void_writes(led)[16:]
    assert writes[:2] == [rl.void_event_id(keys[16]), rl.void_event_id(keys[15])] and RANDOM_ID.fullmatch(writes[2])
    assert svc._index.unmarked == {}


def test_a_record_marked_meanwhile_is_skipped_without_a_write():
    """A record in this request's batch that an earlier marker's read-back shows marked costs no write."""
    led = SquatLedger()
    keys = voids(led, 2)
    second = {"event_id": rl.void_event_id(keys[1]), "event_type": rl.EVENT_VOIDED, "subject_id": "rrf1-" + "0" * 40,
              "payload_sha256": "e" * 64, "summary": "rrc2v fix s=snap-l1"}
    led.before[rl.void_event_id(keys[0])] = lambda: led.append(second)      # another process marks keys[1]
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(keys[0])]
    assert svc._index.unmarked == {}


# ------------------------------------------------------------------ m15: the marker payload, pinned
def test_m15_the_marker_payload_is_pinned_rule_text_included():
    led = ListLedger()
    for e in void_pair(0)[:2]:
        led.append({k: e[k] for k in ("event_id", "event_type", "subject_id", "payload_sha256", "summary")})
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    k = hexkey("key", 9002, 40)
    (marker,) = [e for e in led.entries if e["event_type"] == rl.EVENT_VOIDED]
    expected = {"agent_id": "rr-recheck-v1", "recheck_id": "rrc-" + k[:32], "finding_id": "rrf1-" + "0" * 40,
                "snapshot_id": "snap-v2", "voided_event_id": f"rrc.{k}.result", "voided_payload_sha256": PAYLOAD_SHA,
                "lost_binding": "fix", "rule": RULE_TEXT}
    assert marker["event_id"] == f"rrc.{k}.void" and marker["summary"] == "rrc2v fix s=snap-v2"
    assert marker["payload_sha256"] == payload_sha256(expected)
    assert rr_recheck.VOID_RULE == RULE_TEXT


# ------------------------------------------------------------------ m16: a non-strict supersession not read back
def test_m16_a_supersession_not_read_back_after_a_new_result_is_sent_once(led):
    p = hook_process(led)
    assert run4(p, s2_body())[:2] == (200, "not_fixed")
    p = hook_process(led)
    k2 = rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(s2_body()))[:40]
    v2 = rl.version_event_id(k2, 2)
    real = p.ledger.read_events

    def unreadable(after_seq, limit):
        raise LedgerUnreadable("down")
    p.ledger.after[v2] = lambda: setattr(p.ledger, "read_events", unreadable)
    status, what, _result, replayed = run4(p, s1_body())
    assert (status, what, replayed) == (200, "fixed", False)       # S1 is recorded: its answer stands
    assert [c["code"] for c in led.calls if c["event_id"] == v2] == [201]
    p.ledger.read_events = real
    status, what, result, _ = run4(p, s2_body())                   # S2's replay reads v2 back and answers it
    assert (status, what, result["supersession"]["version"]) == (200, "recurred", 2)
    assert [c["code"] for c in led.calls if c["event_id"] == v2] == [201]


# ------------------------------------------------------------------ the reader: plain and random marker ids
def test_the_reader_takes_a_random_marker_id_and_a_second_marker():
    idx = rl.Index()
    a, b, marker = void_pair(0)
    k = hexkey("key", 9002, 40)
    idx.apply_entry(a)
    idx.apply_entry(b)
    idx.apply_entry({**marker, "event_id": f"rrc.{k}.void.{'0a' * 16}"})
    assert idx.records[k].void_marked is True and idx.unmarked == {}
    idx.apply_entry({**marker, "seq": 3})                                   # the plain id too: one more marker
    assert idx.records[k].void_marked is True and idx.cursor == 3


@pytest.mark.parametrize("suffix", [".void.", ".void." + "0" * 31, ".void." + "0" * 33, ".void." + "A" * 32,
                                    ".void.x" + "0" * 31, ".voidx", ".void" + "0" * 32])
def test_the_reader_refuses_any_other_marker_id(suffix):
    idx = rl.Index()
    a, b, marker = void_pair(0)
    idx.apply_entry(a)
    idx.apply_entry(b)
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry({**marker, "event_id": f"rrc.{hexkey('key', 9002, 40)}{suffix}"})


def test_void_event_id_with_and_without_a_nonce():
    k = "a" * 40
    assert rl.void_event_id(k) == f"rrc.{k}.void"
    assert rl.void_event_id(k, "0f" * 16) == f"rrc.{k}.void.{'0f' * 16}"
    assert len(rl.void_event_id(k, "0f" * 16)) <= 128                     # store_connector.ledger _EVENT_ID
    for bad in ("", "0f" * 15, "0f" * 17, "0F" * 16, "g" * 32):
        with pytest.raises(ValueError):
            rl.void_event_id(k, bad)


def test_index_defer_moves_only_an_unmarked_record_to_the_back():
    idx = rl.Index()
    idx.unmarked = {"a": 1, "b": 2, "c": 3}
    idx.defer("a")
    assert list(idx.unmarked) == ["b", "c", "a"]
    idx.defer("zz")
    assert list(idx.unmarked) == ["b", "c", "a"]


# ------------------------------------------------------------------ service-section survivors of run 48848879389
def test_the_loop_goes_on_after_a_record_marked_meanwhile():
    """(rr_recheck.py ``continue  # marked since``) the record after it is still marked in the same request."""
    led = SquatLedger()
    keys = voids(led, 3)
    second = {"event_id": rl.void_event_id(keys[1]), "event_type": rl.EVENT_VOIDED, "subject_id": "rrf1-" + "0" * 40,
              "payload_sha256": "e" * 64, "summary": "rrc2v fix s=snap-l1"}
    led.before[rl.void_event_id(keys[0])] = lambda: led.append(second)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(keys[0]), rl.void_event_id(keys[2])]
    assert svc._index.unmarked == {}


def test_the_loop_goes_on_after_a_conflict_held_by_the_records_own_marker():
    """(rr_recheck.py ``continue  # the holder is this record's marker``) the next void is still marked."""
    led = SquatLedger()
    keys = voids(led, 2)
    other = {"event_id": rl.void_event_id(keys[0]), "event_type": rl.EVENT_VOIDED, "subject_id": "rrf1-" + "0" * 40,
             "payload_sha256": "e" * 64, "summary": "rrc2v fix s=snap-l0"}
    led.before[rl.void_event_id(keys[0])] = lambda: led.append(other)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[0] == 200
    assert void_writes(led) == [rl.void_event_id(k) for k in keys] and svc._index.unmarked == {}


class DropLedger(ListLedger):
    """Answers every write as recorded; ``drop`` keeps it off the entries, ``other_payload`` stores another hash."""

    def __init__(self, mode: str) -> None:
        super().__init__()
        self.mode = mode

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        self.calls.append((event_id, True))
        if self.mode == "other_payload":
            self.append({"event_id": event_id, "event_type": event_type, "subject_id": subject_id,
                         "payload_sha256": "ab" * 32, "summary": summary})


@pytest.mark.parametrize("mode", ["drop", "other_payload"])
def test_a_result_the_ledger_confirms_but_does_not_hold_is_never_answered(mode):
    """(rr_recheck.py _new read-back) a 'recorded' answer is not enough: the result must be read back with this
    payload, else 503 and nothing cached or answered."""
    led = DropLedger(mode)
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s1_body())[:2] == (503, "LEDGER_UNAVAILABLE")
    assert svc._cache == {}
    assert run4(svc, s1_body())[:2] == ((503, "LEDGER_UNAVAILABLE") if mode == "drop"
                                        else (409, "RECHECK_RESULT_CONFLICT"))


SUPERSEDE_RULE_TEXT = ("A re-check's status is computed against the full ordered history of its finding and fix. A "
                       "stored result that an earlier-dated fixed re-check, recorded later, changes is superseded by "
                       "this event; the original event stays on the ledger unchanged.")


def test_the_supersession_payload_is_pinned():
    led = ListLedger()
    svc = rr_recheck.RecheckService(ledger=led)
    assert run4(svc, s2_body())[:2] == (200, "not_fixed")
    assert run4(svc, s1_body())[:2] == (200, "fixed")
    k2 = rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(s2_body()))[:40]
    original = next(e for e in led.entries if e["event_id"] == rl.result_event_id(k2))
    (sup,) = [e for e in led.entries if e["event_type"] == rl.EVENT_SUPERSEDED]
    expected = {"agent_id": "rr-recheck-v1", "recheck_id": "rrc-" + k2[:32], "finding_id": original["subject_id"],
                "snapshot_id": "snap-s2", "version": 2, "original_event_id": f"rrc.{k2}.result",
                "supersedes_event_id": f"rrc.{k2}.result", "superseded_payload_sha256": original["payload_sha256"],
                "status": "recurred", "reason": "leak_back_after_fixed_recheck",
                "recurred_after_snapshot_id": "snap-s1", "rule": SUPERSEDE_RULE_TEXT}
    assert sup["event_id"] == f"rrc.{k2}.v2" and sup["payload_sha256"] == payload_sha256(expected)
    assert rr_recheck.SUPERSEDE_RULE == SUPERSEDE_RULE_TEXT


def test_ids_are_frozen_and_the_service_repr_shows_no_result():
    import dataclasses
    ids = rr_recheck._Ids.of(rr_recheck.RecheckRequest.model_validate(s1_body()))
    with pytest.raises(dataclasses.FrozenInstanceError):
        ids.key40 = "0" * 40
    svc = rr_recheck.RecheckService(ledger=ListLedger())
    assert run4(svc, s1_body())[:2] == (200, "fixed")
    assert svc._cache and '"recovered"' not in repr(svc) and ids.key40 not in repr(svc)


def test_a_refusal_message_is_bounded_to_300_printable_characters():
    assert rr_recheck._bounded("x" * 400) == "x" * 300
    assert rr_recheck._bounded("aé\nb") == "a??b"


def test_a_third_version_names_the_original_event_and_the_one_it_supersedes(led):
    """(rr_recheck.py _supersede ``rec.versions[0]``) v3's payload names the original result, not v2."""
    from test_lane_c_mutation_kills import _inject, _pending_s2, finding_json
    _pending_s2(led)
    p = hook_process(led)
    k2 = rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(s2_body()))[:40]
    p.ledger.before[rl.version_event_id(k2, 2)] = _inject(led, 2, "not_fixed", "M")
    assert run4(p, s1_body())[:2] == (200, "fixed")
    v3 = next(e for e in led.events(rl.EVENT_SUPERSEDED) if e["event_id"] == rl.version_event_id(k2, 3))
    expected = {"agent_id": "rr-recheck-v1", "recheck_id": "rrc-" + k2[:32], "finding_id": finding_json()["finding_id"],
                "snapshot_id": "snap-s2", "version": 3, "original_event_id": f"rrc.{k2}.result",
                "supersedes_event_id": f"rrc.{k2}.v2", "superseded_payload_sha256": payload_sha256({"injected": 2}),
                "status": "recurred", "reason": "leak_back_after_fixed_recheck",
                "recurred_after_snapshot_id": "snap-s1", "rule": SUPERSEDE_RULE_TEXT}
    assert v3["payload_sha256"] == payload_sha256(expected)
