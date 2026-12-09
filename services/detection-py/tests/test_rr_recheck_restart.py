"""Lane C re-check: durable guards, history and replays across real process restarts (AEGIS rt-revenant, Dec 9 2026).

Each ``lifetime`` is a separate Python process that imports ``api`` (RECHECK built from the environment, the real
HttpLedger over loopback) and posts to ``POST /revenue-recovery/recheck``; the ledger is a localhost stand-in that
follows ledger-rust's event and entries contract (tests/_ledger_standin.py). The in-process tests drive
``RecheckService`` with the same HttpLedger and stand-in; a new service object is a new process memory. Every probe of
the AEGIS replay attacker (a to f) has a regression here. Fake data only."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

import rr_recheck
import rr_recheck_ledger as rl
from _ledger_standin import StandinLedger
from _recheck_fx import (
    APPLIED_AT,
    BEFORE_ORDERS,
    POST_COMPLETED,
    PRICING,
    RECOVERED_CART,
    S1_TAKEN,
    S2_TAKEN,
    UNRECOVERED_CART,
    finding_json,
    fix,
    order,
    request,
    snapshot,
)
from conftest import TEST_SERVICE_TOKEN
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerConflict, LedgerNotRecorded, LedgerUnreadable

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXED = BEFORE_ORDERS + [RECOVERED_CART, POST_COMPLETED]


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


def lifetime(ledger: StandinLedger, bodies: list) -> list:
    """One detection-py process: post each body in order; [(status, json, Idempotent-Replay)]."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_URL", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(ROOT, "src"), HERE]), ZBM_SERVICE_TOKEN=TEST_SERVICE_TOKEN,
               DETECTION_LEDGER_URL=ledger.url, DETECTION_LEDGER_TOKEN_FILE=ledger.token_file, NO_PROXY="*")
    p = subprocess.run([sys.executable, os.path.join(HERE, "_recheck_child.py")], input=json.dumps(bodies),
                       capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
    assert p.returncode == 0, p.stderr[-3000:]
    return [tuple(x) for x in json.loads(p.stdout.strip().splitlines()[-1])]


def service(ledger: StandinLedger) -> rr_recheck.RecheckService:
    """A fresh process memory over the stand-in (the HttpLedger api.py builds)."""
    return rr_recheck.RecheckService(ledger=HttpLedger(ledger.url, Secret(open(ledger.token_file).read()),
                                                       department=rr_recheck.DEPARTMENT))


def run(svc: rr_recheck.RecheckService, body: dict) -> tuple:
    """(status, result or detail, replayed) as the route would answer."""
    try:
        result, replayed = svc.run(rr_recheck.RecheckRequest.model_validate(body))
    except rr_recheck.RecheckError as e:
        return e.http_status, e.detail(), None
    return 200, result, replayed


def s1_body(**extra) -> dict:
    f = finding_json()
    return request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED), **extra)


def s2_body(**extra) -> dict:
    f = finding_json()
    return request(f, fix(f), snapshot("snap-s2", S2_TAKEN, FIXED + [UNRECOVERED_CART]), **extra)


def codes(ledger: StandinLedger) -> list:
    return [c["code"] for c in ledger.calls]


# ---------------------------------------------------------------- probe a: a fix id is bound to its content
def test_a_fix_id_resent_with_a_moved_applied_at_is_409_and_never_a_figure(led):
    f = finding_json()
    late = order("ord-4001", "2026-05-05T08:00:00Z", "abandoned_cart", attempted=True, price="70.00")
    orders = FIXED + [UNRECOVERED_CART, late]
    first = request(f, fix(f), snapshot("snap-a", S2_TAKEN, orders), pricing=PRICING)
    again = request(f, fix(f, applied_at="2026-05-02T00:00:00Z"), snapshot("snap-b", S2_TAKEN, orders),
                    pricing=PRICING)
    r1, r2 = lifetime(led, [first, again])
    assert (r1[0], r1[1]["status"]) == (200, "not_fixed")
    assert (r2[0], r2[1]["detail"]["reason"]) == (409, "FIX_ID_CONFLICT")
    assert [e["summary"].split()[1] for e in led.events()] == ["not_fixed"]


@pytest.mark.parametrize("change", [
    lambda x: x.update(applied_at="2026-03-06T11:00:00Z"),
    lambda x: x.update(plan_steps=["Something else."]),
    lambda x: x.update(applied_by="op-0002"),
])
def test_any_other_fix_content_under_a_seen_fix_id_is_409(led, change):
    svc = service(led)
    assert run(svc, s1_body())[0] == 200
    body = s2_body()
    change(body["fix"])
    status, detail, _ = run(svc, body)
    assert (status, detail["reason"]) == (409, "FIX_ID_CONFLICT")
    status, detail, _ = run(service(led), body)                     # and after a restart
    assert (status, detail["reason"]) == (409, "FIX_ID_CONFLICT")
    assert len(led.events()) == 1


def test_the_same_fix_content_with_another_offset_is_the_same_fix(led):
    svc = service(led)
    assert run(svc, s1_body())[0] == 200
    body = s2_body()
    body["fix"]["applied_at"] = "2026-03-06T12:00:00+02:00"          # = APPLIED_AT
    assert run(svc, body)[1]["status"] == "recurred"


# ---------------------------------------------------------------- probe b: the guards survive a restart
def test_b_fix_and_snapshot_guards_hold_across_a_real_restart(led):
    f1 = finding_json()
    f2 = dict(f1)
    from zbm_schema import compute_finding_id
    f2["entity_id"] = "ord-1003"
    f2["finding_id"] = compute_finding_id(f1["client_id"], f1["agent_id"], "order", "ord-1003", None)
    base = request(f1, fix(f1), snapshot("snap-s1", S1_TAKEN, FIXED))
    fix_reuse = request(f2, fix(f2), snapshot("snap-s3", S1_TAKEN, FIXED))
    snap_reuse = request(f1, fix(f1, fix_id="fix-cart-flow-2"), snapshot("snap-s1", S1_TAKEN, FIXED + [
        order("ord-3500", "2026-04-08T09:00:00Z", "abandoned_cart", price="41.00")]))
    life1 = lifetime(led, [base, fix_reuse, snap_reuse])
    life2 = lifetime(led, [fix_reuse, snap_reuse, base])
    assert [(s, b.get("status") or b["detail"]["reason"]) for s, b, _ in life1] == [
        (200, "fixed"), (409, "FIX_ID_CONFLICT"), (409, "SNAPSHOT_ID_CONFLICT")]
    assert [(s, b.get("status") or b["detail"]["reason"], rep) for s, b, rep in life2] == [
        (409, "FIX_ID_CONFLICT", None), (409, "SNAPSHOT_ID_CONFLICT", None), (200, "fixed", "true")]
    assert len(led.events()) == 1 and codes(led) == [201]


# ---------------------------------------------------------------- probe c: a recurred replay after a restart
def test_c_identical_replay_of_a_recurred_recheck_after_a_restart_is_the_stored_result(led):
    s1, s2 = s1_body(), s2_body()
    life1 = lifetime(led, [s1, s2, s2])
    life2 = lifetime(led, [s2, s2, s1, s2])
    assert [(r[1]["status"], r[2]) for r in life1] == [("fixed", "false"), ("recurred", "false"),
                                                       ("recurred", "true")]
    assert [(r[0], r[1]["status"], r[2]) for r in life2] == [(200, "recurred", "true")] * 2 + [
        (200, "fixed", "true"), (200, "recurred", "true")]
    assert life2[0][1] == life1[1][1]                       # byte-for-byte the stored result
    assert codes(led) == [201, 201] and len(led.events()) == 2


def test_a_replay_whose_ledger_result_differs_is_409_never_503(led):
    svc = service(led)
    body = s1_body()
    assert run(svc, body)[0] == 200
    # the ledger's event for this re-check now names a result this request does not produce
    with led.lock:
        led.entries[0]["payload_sha256"] = "0" * 64
    status, detail, _ = run(service(led), body)
    assert (status, detail["reason"]) == (409, "RECHECK_RESULT_CONFLICT")


def test_a_ledger_409_on_write_is_read_back_not_a_503():
    class Conflicting:
        def record(self, *args):
            raise LedgerConflict("held")
    svc = rr_recheck.RecheckService(ledger=Conflicting())
    status, detail, _ = run(svc, s1_body())
    assert (status, detail["reason"]) == (409, "RECHECK_RESULT_CONFLICT")


# ---------------------------------------------------------------- probe d: arrival order does not change the answer
def test_d_out_of_order_resolves_as_in_order_and_supersedes_explicitly(led):
    s1, s2 = s1_body(), s2_body()
    s3 = request(finding_json(), fix(finding_json()),
                 snapshot("snap-s3", "2026-05-20T12:00:00Z", FIXED + [UNRECOVERED_CART]))
    in_order = StandinLedger()
    try:
        io = lifetime(in_order, [s1, s2])
    finally:
        in_order.stop()
    ooo = lifetime(led, [s2, s1, s2, s3])
    assert [r[1]["status"] for r in io] == ["fixed", "recurred"]
    assert [(r[1]["status"], r[2]) for r in ooo] == [("not_fixed", "false"), ("fixed", "false"),
                                                     ("recurred", "true"), ("recurred", "false")]
    replay = ooo[2][1]
    for k in ("status", "reason", "recurred_after_snapshot_id"):
        assert replay[k] == io[1][1][k]
    original, sup = led.events(rl.EVENT_RESULT)[0], led.events(rl.EVENT_SUPERSEDED)
    assert original["summary"].split()[1] == "not_fixed"            # the original is never rewritten
    (v2,) = sup
    assert v2["event_id"] == original["event_id"].replace(".result", ".v2")
    assert replay["supersession"]["event_id"] == v2["event_id"]
    assert replay["supersession"]["original_event_id"] == original["event_id"]
    # and the same after a restart, with no new write
    before = len(led.calls)
    (again,) = lifetime(led, [s2])
    assert (again[1]["status"], again[2]) == ("recurred", "true") and len(led.calls) == before


def test_a_late_fixed_snapshot_between_two_moves_a_recurrence_and_supersedes_again(led):
    svc = service(led)
    f = finding_json()
    late_cart = order("ord-3600", "2026-04-20T09:00:00Z", "abandoned_cart", price="22.00")
    s3 = request(f, fix(f), snapshot("snap-s3", S2_TAKEN, FIXED + [late_cart]))
    assert run(svc, s1_body())[1]["status"] == "fixed"
    assert run(svc, s3)[1]["status"] == "recurred"                  # cart after S1 (Apr 10)
    mid = request(f, fix(f), snapshot("snap-mid", "2026-04-25T12:00:00Z", FIXED))
    assert run(svc, mid)[1]["status"] == "fixed"                    # a fixed re-check after the cart, recorded late
    status, out, rep = run(service(led), s3)
    assert (status, out["status"], out["reason"], rep) == (200, "not_fixed", "leak_missed_by_earlier_recheck", True)
    assert [e["summary"].split()[1] for e in led.events(rl.EVENT_SUPERSEDED)] == ["not_fixed"]


# ---------------------------------------------------------------- probe e: a partial write resolves on retry
def test_e_a_recorded_write_whose_answer_was_lost_is_found_by_the_retry():
    led = StandinLedger(faults=2)
    try:
        rs = lifetime(led, [s2_body(), s1_body(), s2_body(), s2_body()])
    finally:
        led.stop()
    assert (rs[0][0], rs[0][1]["detail"]["reason"]) == (503, "LEDGER_UNAVAILABLE")
    assert [(r[0], r[1]["status"], r[2]) for r in rs[1:]] == [(200, "fixed", "false"), (200, "recurred", "true"),
                                                             (200, "recurred", "true")]
    assert 409 not in codes(led)


# ---------------------------------------------------------------- probe f: what held still holds
def test_f_held_replays_still_hold(led):
    f = finding_json()
    s1 = s1_body(pricing=PRICING)
    other_body = copy.deepcopy(s1)
    other_body["fix"]["plan_steps"] = ["Something else."]
    new_detected = copy.deepcopy(s1)
    new_detected["finding"]["detected_at"] = "2026-03-02T00:00:00Z"
    offset = copy.deepcopy(s1)
    offset["snapshot"]["taken_at"] = "2026-04-10T14:00:00+02:00"
    at_fix = request(f, fix(f), snapshot("snap-atfix", APPLIED_AT, BEFORE_ORDERS), pricing=PRICING)
    late = order("ord-3600", "2026-04-05T09:00:00Z", "abandoned_cart", price="22.00")
    s2_late = request(f, fix(f), snapshot("snap-s2late", "2026-05-16T12:00:00Z", FIXED + [late]))
    g = finding_json(client_id="client-rc-other")
    oc = request(g, fix(g), snapshot("snap-s1", S1_TAKEN, FIXED))
    rs = lifetime(led, [s1, s1, s2_body(), s1, other_body, new_detected, offset, at_fix, s2_late, oc])
    assert rs[1][2] == "true" and rs[1][1] == rs[0][1]
    assert rs[3][2] == "true" and rs[3][1]["status"] == "fixed"
    assert (rs[4][0], rs[4][1]["detail"]["reason"]) == (409, "RECHECK_KEY_CONFLICT")
    assert rs[5][2] == "true"
    assert (rs[6][0], rs[6][2]) == (200, "true") and rs[6][1] == rs[0][1]   # same instant, other offset: a replay
    assert rs[7][1]["status"] == "inconclusive" and all(v["figure"] is None for v in rs[7][1]["recovered"].values())
    assert rs[8][1]["status"] == "not_fixed"
    assert rs[9][0] == 200 and len({c["event_id"] for c in led.calls}) == len(led.events())


def test_a_snapshot_beyond_now_plus_skew_is_refused(led):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    f = finding_json()
    body = request(f, fix(f), snapshot("snap-f", (now + timedelta(seconds=75)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       FIXED))
    (r,) = lifetime(led, [body])
    assert r[0] == 422 and led.events() == []


# ---------------------------------------------------------------- fail closed
def test_a_ledger_that_cannot_be_read_refuses_before_anything_is_written():
    led = StandinLedger(readable=False)
    try:
        status, detail, _ = run(service(led), s1_body())
    finally:
        led.stop()
    assert (status, detail["reason"]) == (503, "LEDGER_UNAVAILABLE") and led.calls == []


def test_an_rr_recheck_entry_this_build_cannot_read_fails_closed(led):
    led.append({"event_id": "rrc." + "a" * 40 + ".result", "department": "rr_recheck",
                "event_type": "rr_recheck_recorded", "actor": "detection_py", "subject_id": "rrf1-" + "0" * 40,
                "payload_sha256": "b" * 64, "summary": "rrc fixed finding=x fix=y snap=z"})
    status, detail, _ = run(service(led), s1_body())
    assert (status, detail["reason"]) == (503, "LEDGER_STATE_UNREADABLE") and len(led.calls) == 1


def test_reads_page_through_the_whole_department(led, monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = service(led)
    f = finding_json()
    for n in range(3):
        assert run(svc, request(f, fix(f), snapshot(f"snap-p{n}", S1_TAKEN, FIXED)))[0] == 200
    fresh = service(led)
    assert run(fresh, request(f, fix(f), snapshot("snap-p1", S1_TAKEN, FIXED)))[2] is True
    assert len(fresh._index.records) == 3


# ---------------------------------------------------------------- the client and the summary codec
def test_http_ledger_reads_with_ledger_rusts_query_and_maps_409(led):
    client = HttpLedger(led.url, Secret(open(led.token_file).read()), department="rr_recheck")
    body = dict(event_id="e.1", event_type="t_one", subject_id="s1", payload={"a": 1}, summary="one")
    client.record(**body)
    with pytest.raises(LedgerConflict):
        client.record(**{**body, "summary": "two"})
    with pytest.raises(LedgerNotRecorded):
        client.record(**{**body, "summary": "two"})
    assert [e["seq"] for e in client.read_events(None, 10)] == [0]
    assert client.read_events(0, 10) == []
    assert HttpLedger(led.url, Secret(open(led.token_file).read()), department="rr_store").read_events(None, 5) == []
    with pytest.raises(LedgerUnreadable):
        HttpLedger(led.url, Secret("wrong-token-wrong-token-wrong-tok")).read_events(None, 5)


def test_the_longest_summary_fits_the_ledger_and_round_trips():
    t = datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)
    facts = rl.Facts("f" * 40, "rrf1-" + "0" * 40, "c" * 16, "d" * 16, "e" * 32, "a" * 32, "b" * 32, t, t, "S" * 64)
    text = rl.result_summary(facts, "inconclusive", "-", "-")
    assert len(rl.result_summary(facts, "recurred", "B", "1" * 12)) <= 280
    back, version = rl.parse_result(rl.result_event_id(facts.key40), facts.subject_id, text, "9" * 64)
    assert back == facts and version.decision() == ("inconclusive", "-", "-")
    early = datetime(1, 1, 1, tzinfo=timezone.utc)
    assert rl.decode_time(rl.encode_time(early)) == early
    odd = datetime(2026, 4, 10, 14, 0, 0, 123456, tzinfo=timezone(timedelta(hours=2)))
    assert rl.decode_time(rl.encode_time(odd)) == odd


@pytest.mark.parametrize("summary", [
    "rrc2 fixed c=" + "c" * 16 + " f=" + "d" * 16 + "." + "e" * 32 + " v=" + "a" * 32 + " q=" + "b" * 32
    + " t=1 e=1 r=B a=" + "1" * 12 + " s=snap",                        # fixed with a recurrence decision
    "rrc2 recurred c=" + "c" * 16 + " f=" + "d" * 16 + "." + "e" * 32 + " v=" + "a" * 32 + " q=" + "b" * 32
    + " t=1 e=? r=B a=" + "1" * 12 + " s=snap",                        # recurred with no evidence time
])
def test_a_self_contradicting_summary_is_refused(summary):
    with pytest.raises(rl.LedgerStateError):
        rl.parse_result("rrc." + "f" * 40 + ".result", "rrf1-x", summary, "9" * 64)
