"""ADR 0024 section 6, one record per run of the internal controls: what changed in full, the rest named with where its full
answer stands. Every gate rests on a run the ledger shows, and a rebuild gives the same state as before."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest

from controls import INTERNAL_CONTROLS
from helpers import Harness, passing_ports, rid
from intelligences import i05_control_monitor
from test_service_area_gate import harness

RUN = "control_run_recorded"


def lines(h, kind=None):
    return [r for r in h.svc.log.iter_records() if kind in (None, r["kind"])]


def run(h, code=200):
    r = h.post("/compliance/v1/controls/internal/run", {"request_id": rid("run")}, caller="scheduler")
    assert r.status_code == code, r.text
    return r.json()


def state(h):
    keys = ("last_result", "last_tested_at", "last_passed_at", "by", "detail", "evidence")
    return {c: {k: s[k] for k in keys} for c, s in h.svc.control_state.items()}, h.svc.controls_view()


def on_disk(tmp_path):
    clock = harness().clock
    h = Harness(data_dir=str(tmp_path / "d"), clock=clock, ports=passing_ports(clock))
    h.approve_seed()
    return h


def reopen(h, tmp_path):
    return Harness(data_dir=str(tmp_path / "d"), ledger=h.ledger, clock=h.clock, ports=h.ports)


def test_a_run_that_finds_the_same_writes_one_line_that_names_every_control():
    h = harness()
    n, before = len(h.ledger.events), len(lines(h))
    h.clock.advance(hours=6)
    out = run(h)
    assert [e["event_type"] for e in h.ledger.events[n:]] == ["crossing_sanctions_provider_requested", RUN,
                                                             "local_log_appended"]
    new = lines(h)[before:]
    assert [r["kind"] for r in new] == ["control_run"]
    rec = new[0]["data"]["record"]
    assert set(rec["unchanged"]) == set(INTERNAL_CONTROLS) and rec["recorded_in_full"] == []
    full = {r["seq"]: r["data"]["record"] for r in lines(h, "control_result")}
    for cid, u in rec["unchanged"].items():
        assert full[u["full_line"]]["control_id"] == cid
        assert (full[u["full_line"]]["result"], full[u["full_line"]]["detail"]) == \
            (u["result"], out["results"][cid]["detail"])
    answers = {c: {k: full[u["full_line"]][k] for k in ("result", "detail", "by")} for c, u in rec["unchanged"].items()}
    text = json.dumps(answers, sort_keys=True, separators=(",", ":"))
    assert rec["answers_sha256"] == hashlib.sha256(text.encode("ascii")).hexdigest()
    assert h.svc.control_state["C-11"]["last_passed_at"] == rec["tested_at"]
    ev = h.ledger.events[-2]["payload"]
    assert {k: ev[k] for k in rec} == rec                                        # the ledger's hash covers all of it


def test_only_the_control_that_changed_is_recorded_in_full():
    h = harness()
    h.clock.advance(hours=6)
    h.ledger.verify_ok = False
    run(h)
    rec = lines(h, "control_run")[-1]["data"]["record"]
    assert rec["recorded_in_full"] == ["C-11"] and "C-11" not in rec["unchanged"]
    assert set(rec["unchanged"]) | {"C-11"} == set(INTERNAL_CONTROLS)
    assert h.svc.control_view("C-11")["status"] == "red"
    count = len(lines(h, "control_result"))
    run(h)                                                                      # still failing, word for word: no second full one
    assert len(lines(h, "control_result")) == count and h.svc.control_view("C-11")["status"] == "red"


def test_another_word_in_the_answer_is_a_full_record(monkeypatch):
    h = harness()
    monkeypatch.setattr(i05_control_monitor, "test_c17", lambda: (False, "another reason"))
    run(h)
    assert lines(h, "control_run")[-1]["data"]["record"]["recorded_in_full"] == ["C-17"]
    assert h.svc.control_state["C-17"]["detail"] == "another reason"


def test_a_control_that_turns_green_again_after_a_silence_is_recorded_in_full():
    h = harness()
    h.clock.advance(hours=30)
    assert h.svc.control_view("C-11")["reason"] == "sla_expired"
    n = len(h.ledger.events)
    run(h)
    assert "C-11" in lines(h, "control_run")[-1]["data"]["record"]["recorded_in_full"]
    assert "control:C-11" in [e["subject_id"] for e in h.ledger.events[n:] if e["event_type"] == "control_status_changed"]


@pytest.mark.parametrize("event_type", [RUN, "local_log_appended", "crossing_sanctions_provider_requested"])
def test_a_run_that_was_cut_off_moves_nothing(event_type):
    h = harness()
    was = state(h)[0]
    h.clock.advance(hours=6)
    h.ledger.fail_on_type = event_type
    run(h, 503)
    h.ledger.fail_on_type = None
    assert state(h)[0] == was
    h.clock.advance(hours=19)                                                   # 25 h after the last run that is on record
    assert h.svc.control_view("C-11")["status"] == "red"


def test_a_control_without_a_full_record_or_an_answer_cannot_hide(monkeypatch):
    h = harness()
    del h.svc.control_state["C-05"]                                             # as a control that is new
    run(h)
    assert lines(h, "control_run")[-1]["data"]["record"]["recorded_in_full"] == ["C-05"]
    n, was = len(lines(h, "control_run")), state(h)[0]
    h.clock.advance(hours=1)
    monkeypatch.setattr(i05_control_monitor, "test_c15", lambda *a: None)       # did not answer
    with pytest.raises(TypeError):
        h.svc.run_internal_controls(rid("run"))
    assert len(lines(h, "control_run")) == n and state(h)[0] == was


def test_a_run_record_that_speaks_of_another_answer_passes_nothing():
    h = harness()
    rec = {"tested_at": "2026-10-30T23:00:00Z", "answers_sha256": "0" * 64, "recorded_in_full": [],
           "unchanged": {"C-11": {"result": "pass", "full_line": h.svc.control_state["C-11"]["full_line"] + 1}}}
    h.svc._apply("control_run", rec, 99)
    assert h.svc.control_view("C-11")["reason"] == "never_run"


def test_the_provider_list_is_recorded_when_it_changes_and_asked_for_in_every_run():
    h = harness()
    count = len(lines(h, "sanctions_list"))
    run(h)
    assert len(lines(h, "sanctions_list")) == count
    h.ports.sanctions.list_version = "L2"
    run(h)
    assert len(lines(h, "sanctions_list")) == count + 1 and h.svc.sanctions_list["list_version"] == "L2"
    assert h.svc.log.verify()


# each step: hours that pass, the ledger's answer, the provider's
STORY = [(0, True, "L1"), (6, True, "L1"), (6, False, "L1"), (6, False, "L1"), (6, True, None), (30, True, "L2"),
         (1, True, "L2"), (6, True, "L2")]


@pytest.mark.parametrize("old_until", [0, 3, len(STORY)])
def test_state_and_rebuild_are_the_same_as_with_a_record_per_control(tmp_path, monkeypatch, old_until):
    """``old_until``: the first runs write as before this change, so the log mixes both forms."""
    from service import ComplianceService
    a, b = on_disk(tmp_path / "a"), on_disk(tmp_path / "b")
    same = ComplianceService._same_answer
    step = 0
    monkeypatch.setattr(ComplianceService, "_same_answer",
                        lambda self, *x: self is not b.svc and step >= old_until and same(self, *x))
    commit = ComplianceService._commit

    def as_before(self, kind, *x, **k):
        if kind == "control_run" and (self is b.svc or step < old_until):
            return None                                                         # the old form had no run record
        return commit(self, kind, *x, **k)

    monkeypatch.setattr(ComplianceService, "_commit", as_before)
    for step, (hours, ledger_ok, version) in enumerate(STORY):
        for h in (a, b):
            h.clock.advance(hours=hours)
            h.ledger.verify_ok, h.ports.sanctions.list_version = ledger_ok, version
            run(h)
        assert state(a) == state(b), step
    a.ledger.verify_ok = True
    again = reopen(a, tmp_path / "a")
    assert state(again) == state(a) and again.svc.control_state == a.svc.control_state
    late = b.clock.at + timedelta(hours=23)
    for h in (a, b, again):
        h.clock.at = late
    assert state(again)[1] == state(b)[1]


def test_a_run_retried_after_the_clock_moved_is_recorded_once_and_is_no_lasting_409():
    from test_sweep_c import _fail_once
    h = harness()
    st = _fail_once(h, lambda t: t == "local_log_appended", kind="control_run")
    body = {"request_id": "sched-fixed"}
    assert h.post("/compliance/v1/controls/internal/run", body, caller="scheduler").status_code == 503 and st["n"] == 1
    h.clock.advance(minutes=1)
    count = len(lines(h, "control_run"))
    for _ in range(2):
        assert h.post("/compliance/v1/controls/internal/run", body, caller="scheduler").status_code == 200
    assert len(lines(h, "control_run")) == count + 1
    assert run(h)["results"]["C-11"]["result"] == "pass"
