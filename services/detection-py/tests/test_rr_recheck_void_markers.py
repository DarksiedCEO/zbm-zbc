"""Lane C re-check: a void result's marker is recorded by the next request of this build that reads it, whatever
that request's answer (AEGIS rt-revenant round 3 on a813576, P "void window" and S markers 0/0/16/20).

A void result is derived from ledger order by this build; an older build sharing the ledger learns it only from the
void marker. The marker is best effort: a loser that stops before writing it leaves it to the next reader. Before
this fix only a NEW re-check (or a request for the void key itself) wrote missing markers, so a replay or a refusal
(FIX_ID_CONFLICT / SNAPSHOT_ID_CONFLICT / RECHECK_STORE_FULL from admission) left the window open and an older build
replayed the void result's figure. Now every request that read the ledger records the missing markers (at most
VOID_MARKS_PER_REQUEST) before it answers, and reads each one back.

One ``RecheckService`` is one process memory over the real HttpLedger and the ledger-rust stand-in; a new service
object is a restart. Fake data only."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
from _ledger_standin import StandinLedger
from conftest import TEST_SERVICE_TOKEN
from test_rr_recheck_race import VOIDED, h1_bodies, process, run

PATH = "/revenue-recovery/recheck"


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


def unmarked_loser(led: StandinLedger) -> tuple:
    """A race on a new fix id whose loser (y@snap-b, void 'fix') stops before its void marker reaches the ledger.
    Returns the bodies and the winner's process."""
    x, y = h1_bodies()
    p1, p2 = process(led), process(led)
    p2.ledger.down = (VOIDED,)
    p2.ledger.after_read = lambda: run(p1, x("snap-a"))
    assert run(p2, y("snap-b"))[:2] == (409, "FIX_ID_CONFLICT")
    assert led.events(VOIDED) == []
    return x, y, p1


def marker_writes(led: StandinLedger) -> list[int]:
    return [c["code"] for c in led.calls if c["event_id"].endswith(".void")]


def test_a_replay_records_the_missing_void_marker(led):
    x, _y, _p1 = unmarked_loser(led)
    p4 = process(led)                                         # a restart: the void is derived, the marker missing
    assert run(p4, x("snap-a"))[:2] == (200, "not_fixed")    # a replay of the winner
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]
    assert p4._index.unmarked == {}                          # read back: this process knows it is marked


def test_a_cached_replay_records_the_missing_void_marker(led):
    x, _y, p1 = unmarked_loser(led)
    assert run(p1, x("snap-a"))[:2] == (200, "not_fixed")    # p1 answers from its cache, after reading the ledger
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]


def test_an_admission_refusal_records_the_missing_void_marker(led):
    _x, y, _p1 = unmarked_loser(led)
    p4 = process(led)
    assert run(p4, y("snap-c"))[:2] == (409, "FIX_ID_CONFLICT")   # refused at admission, before any work
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]


def test_a_store_full_refusal_records_the_missing_void_marker(led):
    x, _y, _p1 = unmarked_loser(led)
    p4 = process(led)
    p4.max_records_per_client = 2                             # the winner and the void result fill it
    other = x("snap-o")
    other["fix"]["fix_id"] = "fix-cart-flow-9"
    assert run(p4, other)[:2] == (503, "RECHECK_STORE_FULL")
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]


def test_the_marker_is_written_once_and_a_failed_marker_changes_no_answer(led):
    x, y, _p1 = unmarked_loser(led)
    p4 = process(led)
    p4.ledger.down = (VOIDED,)                                # this process cannot write markers either
    assert run(p4, x("snap-a"))[:2] == (200, "not_fixed")    # best effort: the answer is the same
    assert run(p4, y("snap-c"))[:2] == (409, "FIX_ID_CONFLICT")
    assert led.events(VOIDED) == []
    p4.ledger.down = ()
    for _ in range(3):
        assert run(p4, x("snap-a"))[:2] == (200, "not_fixed")
        assert run(process(led), y("snap-c"))[:2] == (409, "FIX_ID_CONFLICT")
    assert len(led.events(VOIDED)) == 1 and marker_writes(led) == [201]


def test_the_route_replay_records_the_missing_void_marker(led, monkeypatch):
    x, _y, _p1 = unmarked_loser(led)
    monkeypatch.setattr(api, "RECHECK", process(led))
    client = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    r = client.post(PATH, json=x("snap-a"))
    assert r.status_code == 200 and r.json()["status"] == "not_fixed"
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]
