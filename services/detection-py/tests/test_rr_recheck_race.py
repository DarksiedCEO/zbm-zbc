"""Lane C re-check: bindings come from ledger order only (AEGIS Revenant round 2, H1 and H2, Dec 9 2026).

Two processes racing on one NEW fix id (H1) or snapshot id (H2) with different content can both be recorded. The
first in ledger order binds; the later one is void for every process and every restart: its caller gets the 409,
never its figures, it is in no history, it is never replayed, and a void marker names it on the ledger. The race is
made deterministic by a hook that runs the other process's whole request between this process's ledger read and its
write. Each ``RecheckService`` is one process memory over the real HttpLedger and the ledger-rust stand-in
(tests/_ledger_standin.py); a new service object is a restart. Fake data only."""

from __future__ import annotations

from collections.abc import Callable

import pytest

import rr_recheck
import rr_recheck_ledger as rl
from _ledger_standin import StandinLedger
from _recheck_fx import (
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
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded
from test_rr_recheck_restart import lifetime

VOIDED = "rr_recheck_voided"             # a literal, so the tests read the same on a build without the constant
FIXED = BEFORE_ORDERS + [RECOVERED_CART, POST_COMPLETED]


class HookLedger(HttpLedger):
    """The HttpLedger api.py builds, with a one-shot hook after a read (latency between read and write) and event
    types whose writes fail as not recorded (a process that stops before it writes them)."""

    def __init__(self, ledger: StandinLedger) -> None:
        super().__init__(ledger.url, Secret(open(ledger.token_file).read()), department=rr_recheck.DEPARTMENT)
        self.after_read: Callable[[], None] | None = None
        self.down: tuple = ()

    def read_events(self, after_seq: int | None, limit: int) -> list:
        page = super().read_events(after_seq, limit)
        if self.after_read is not None:
            hook, self.after_read = self.after_read, None
            hook()
        return page

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        if event_type in self.down:
            raise LedgerNotRecorded("down")
        super().record(event_id, event_type, subject_id, payload, summary)


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


def process(ledger: StandinLedger) -> rr_recheck.RecheckService:
    """One process memory (a new one is a restart)."""
    return rr_recheck.RecheckService(ledger=HookLedger(ledger))


def run(svc: rr_recheck.RecheckService, body: dict) -> tuple:
    """(status, reason or result status, result or None) as the route would answer."""
    try:
        result, _ = svc.run(rr_recheck.RecheckRequest.model_validate(body))
    except rr_recheck.RecheckError as e:
        return e.http_status, e.reason, None
    return 200, result["status"], result


def figures(result: dict | None) -> list:
    return [] if result is None else [v["figure"] for v in result["recovered"].values() if v["figure"] is not None]


# ---------------------------------------------------------------- H1: a new fix id
def h1_bodies() -> tuple:
    f = finding_json()
    late = order("ord-4001", "2026-05-05T08:00:00Z", "abandoned_cart", attempted=True, price="70.00")
    orders = FIXED + [UNRECOVERED_CART, late]

    def x(sid: str) -> dict:                  # the fix as applied: the leak is still there
        return request(f, fix(f), snapshot(sid, S2_TAKEN, orders), pricing=PRICING)

    def y(sid: str) -> dict:                  # the same fix id, applied_at rewritten: "fixed", with a figure
        return request(f, fix(f, applied_at="2026-05-02T00:00:00Z"), snapshot(sid, S2_TAKEN, orders),
                       pricing=PRICING)
    return x, y


def test_h1_the_loser_of_a_race_on_a_new_fix_id_is_void_everywhere_and_never_a_figure(led):
    x, y = h1_bodies()
    p1, p2 = process(led), process(led)
    out = {}
    p2.ledger.after_read = lambda: out.setdefault("p1", run(p1, x("snap-a")))
    out["p2"] = run(p2, y("snap-b"))
    results = led.events(rl.EVENT_RESULT)
    assert [e["summary"].split()[-1] for e in results] == ["s=snap-a", "s=snap-b"]   # both were recorded
    assert out["p1"][:2] == (200, "not_fixed")
    assert out["p2"][:2] == (409, "FIX_ID_CONFLICT") and figures(out["p2"][2]) == []
    (void,) = led.events(VOIDED)
    assert void["event_id"] == results[1]["event_id"].replace(".result", ".void")
    assert void["summary"] == "rrc2v fix s=snap-b"
    # sequential, every process agrees with the first in ledger order
    assert run(p2, y("snap-c"))[:2] == (409, "FIX_ID_CONFLICT")
    assert run(p1, y("snap-d"))[:2] == (409, "FIX_ID_CONFLICT")
    assert run(p2, x("snap-e"))[:2] == (200, "not_fixed")
    p3 = process(led)
    assert run(p3, y("snap-b"))[:2] == (409, "FIX_ID_CONFLICT")          # the void record is never replayed
    assert run(p3, y("snap-f"))[:2] == (409, "FIX_ID_CONFLICT")
    assert run(p3, x("snap-a"))[:2] == (200, "not_fixed")
    assert len(led.events(VOIDED)) == 1 and 409 not in [c["code"] for c in led.calls]


def test_h1_a_void_record_is_in_no_history(led):
    """The loser said fixed on Apr 10; were it in the history, the May 1 cart would count as recurred after it."""
    f = finding_json()
    p1, p2 = process(led), process(led)
    loser = request(f, fix(f, plan_steps=["Another plan."]), snapshot("snap-s1", S1_TAKEN, FIXED))
    winner = request(f, fix(f), snapshot("snap-w", S2_TAKEN, FIXED + [UNRECOVERED_CART]))
    out = {}
    p2.ledger.after_read = lambda: out.setdefault("p1", run(p1, winner))
    out["p2"] = run(p2, loser)
    assert out["p1"][:2] == (200, "not_fixed") and out["p2"][:2] == (409, "FIX_ID_CONFLICT")
    later = request(f, fix(f), snapshot("snap-s3", "2026-05-20T12:00:00Z", FIXED + [UNRECOVERED_CART]))
    status, what, res = run(p2, later)
    assert (status, what, res["recurred_after_snapshot_id"]) == (200, "not_fixed", None)
    status, what, res = run(process(led), later)                       # a restart replays the same answer
    assert (status, what, res["recurred_after_snapshot_id"]) == (200, "not_fixed", None)


# ---------------------------------------------------------------- H2: a new snapshot id
def h2_body(fix_id: str, extra_cart: bool) -> dict:
    f = finding_json()
    orders = FIXED + ([order("ord-3500", "2026-04-08T09:00:00Z", "abandoned_cart", price="41.00")]
                      if extra_cart else [])
    return request(f, fix(f, fix_id=fix_id), snapshot("snap-z", S1_TAKEN, orders), pricing=PRICING)


def test_h2_the_loser_of_a_race_on_a_new_snapshot_id_is_void_everywhere(led):
    p1, p2 = process(led), process(led)
    out = {}
    p2.ledger.after_read = lambda: out.setdefault("p1", run(p1, h2_body("fix-cart-flow-1", False)))
    out["p2"] = run(p2, h2_body("fix-cart-flow-2", True))
    assert out["p1"][:2] == (200, "fixed")
    assert out["p2"][:2] == (409, "SNAPSHOT_ID_CONFLICT")
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v snapshot s=snap-z"]
    assert run(p2, h2_body("fix-cart-flow-3", True))[:2] == (409, "SNAPSHOT_ID_CONFLICT")
    assert run(p2, h2_body("fix-cart-flow-4", False))[:2] == (200, "fixed")
    assert run(p1, h2_body("fix-cart-flow-5", True))[:2] == (409, "SNAPSHOT_ID_CONFLICT")
    p3 = process(led)
    assert run(p3, h2_body("fix-cart-flow-2", True))[:2] == (409, "SNAPSHOT_ID_CONFLICT")
    assert run(p3, h2_body("fix-cart-flow-6", True))[:2] == (409, "SNAPSHOT_ID_CONFLICT")


# ---------------------------------------------------------------- a loser that stopped before its marker
def test_a_void_with_no_marker_is_derived_by_a_restart_which_records_the_marker(led):
    x, y = h1_bodies()
    p1, p2 = process(led), process(led)
    p2.ledger.down = (VOIDED,)                # P2 stops before its void marker reaches the ledger
    p2.ledger.after_read = lambda: run(p1, x("snap-a"))
    assert run(p2, y("snap-b"))[:2] == (409, "FIX_ID_CONFLICT")
    assert led.events(VOIDED) == []
    p3 = process(led)
    assert run(p3, y("snap-b"))[:2] == (409, "FIX_ID_CONFLICT")
    assert [e["summary"] for e in led.events(VOIDED)] == ["rrc2v fix s=snap-b"]
    assert run(process(led), y("snap-b"))[:2] == (409, "FIX_ID_CONFLICT")   # a marker read back changes nothing


# ---------------------------------------------------------------- the index: ledger order alone decides
def _entry(seq: int, key: str, fix_content: str, snap: str, sid: str) -> dict:
    facts = rl.Facts(key * 40, "rrf1-" + "0" * 40, "c" * 16, "f" * 16, fix_content * 32, snap * 32, "e" * 32,
                     rl.decode_time("1a2b3c4d5e"), None, sid)
    return {"kind": "event", "seq": seq, "department": "rr_recheck", "event_type": rl.EVENT_RESULT,
            "event_id": rl.result_event_id(facts.key40), "subject_id": facts.subject_id, "payload_sha256": "b" * 64,
            "summary": rl.result_summary(facts, "fixed", "-", "-")}


@pytest.mark.parametrize("order_", [("1", "2"), ("2", "1")])
def test_the_first_in_ledger_order_binds_whatever_the_content(order_):
    a, b = (_entry(0, order_[0], order_[0], "a", "snap-1"), _entry(1, order_[1], order_[1], "a", "snap-2"))
    idx = rl.Index()
    idx.apply_entry(a)
    idx.apply_entry(b)
    assert idx.fix_content["f" * 16] == order_[0] * 32
    assert idx.records[order_[0] * 40].void is None and idx.records[order_[1] * 40].void == "fix"
    assert [r.facts.key40 for r in idx.pair_records("f" * 16)] == [order_[0] * 40]


def test_a_void_marker_on_a_valid_record_is_unreadable():
    idx = rl.Index()
    idx.apply_entry(_entry(0, "1", "1", "a", "snap-1"))
    marker = {"kind": "event", "seq": 1, "department": "rr_recheck", "event_type": VOIDED,
              "event_id": "rrc." + "1" * 40 + ".void", "subject_id": "rrf1-" + "0" * 40, "payload_sha256": "b" * 64,
              "summary": "rrc2v fix s=snap-1"}
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(marker)


# ---------------------------------------------------------------- info items
def test_an_unconfirmed_write_does_not_claim_nothing_was_stored():
    led = StandinLedger(faults=2)              # recorded, then the answer is lost (twice: the client retries once)
    try:
        f = finding_json()
        req = rr_recheck.RecheckRequest.model_validate(request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED)))
        with pytest.raises(rr_recheck.RecheckError) as err:
            process(led).run(req)
        assert (err.value.http_status, err.value.reason) == (503, "LEDGER_UNAVAILABLE")
        assert len(led.events()) == 1                                  # it WAS recorded
        assert "nothing was stored" not in err.value.message and "may be recorded" in err.value.message
        assert run(process(led), request(f, fix(f), snapshot("snap-s1", S1_TAKEN, FIXED)))[:2] == (200, "fixed")
    finally:
        led.stop()


def test_a_time_with_no_utc_instant_is_422_through_the_route(led):
    f = finding_json()
    body = request(f, fix(f), snapshot("snap-y1", "0001-01-01T00:30:00+01:00", []))
    (r,) = lifetime(led, [body])
    assert r[0] == 422 and led.events() == [] and led.calls == []
