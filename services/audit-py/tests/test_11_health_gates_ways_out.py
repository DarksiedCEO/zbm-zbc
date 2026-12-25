"""Round 2, health, gates asked again, access, order ids (PLAN-2 parts 7 and 8) and condition G4: every wait has an
end that a person sees. Rows A9, A10, A14, A16, A17, A19, A20 and A33."""

import re
from pathlib import Path

import pytest
import states as st
from errors import Refused, Unavailable
from standins import FACTS, World, order, tap
from store import StoreWriteError
from test_03_walks import STRAIGHT, at, mails, run
from ways_out import HOLDS, WAITS, act, way

SRC = Path(__file__).resolve().parents[1] / "src"
DAY = 60 * 24


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


# ---- A17: health says whether something moves
@pytest.mark.parametrize("how", ["silent ledger", "full disk", "nobody ticks", "a call that never ends"])
def test_a17_health_is_red_within_90_minutes_when_nothing_moves(w, how):
    desk, job = at(w, "CONTRACT")
    desk.tick()
    assert desk.health()["ok"]
    if how == "silent ledger":
        w.always["ledger.record"] = "silent"
    elif how == "full disk":

        def full(line):
            raise StoreWriteError("no space left")

        desk.log.write_pending = full
    elif how == "a call that never ends":
        desk.worker.busy = True
    red = None
    for minute in range(0, 180, 5):
        if how in ("silent ledger", "full disk"):
            desk.tick()
        if not desk.health()["ok"]:
            red = minute
            break
        w.clock.advance(minutes=5)
    assert red is not None and red <= 95, desk.health()
    assert desk.health()["why"] in ("NOTHING_LANDS", "WORKER_STANDS", "A_LOOK_IS_OVERDUE")


def test_health_is_green_through_a_quiet_month(w):
    desk, job = at(w, "PAYMENT")
    for _ in range(24 * 6 * 5):
        desk.tick()
        assert desk.health()["ok"], desk.health()
        w.clock.advance(minutes=10)


# ---- A10: the contract is asked again
def test_a10_nothing_is_billed_on_a_contract_that_ended(w):
    desk, job = at(w, "INVOICE")
    w.accept(desk, job, in_force=False)
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert w.invoices == {} and (j.hold, j.hold_detail) == ("INVOICE_REFUSED", "NOT_IN_FORCE")
    w.docs["shop-1"]["sows"] = []
    run(w, desk, times=2)
    assert w.invoices == {} and j.hold_detail == "CONTRACT_GONE"
    w.accept(desk, job)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


@pytest.mark.parametrize(
    "change,detail",
    [
        ({"in_force": False}, None),
        ({"acceptance_id": "acc-other"}, "ACCEPTANCE_GONE"),
        ({"doc_sha256": "b" * 64}, "ACCEPTANCE_CHANGED"),
        ({"version": "4.0"}, "ACCEPTANCE_CHANGED"),
        (None, "ACCEPTANCE_GONE"),
    ],
)
def test_a10_before_the_delivery_a_retired_document_goes_on_and_a_missing_acceptance_holds(w, change, detail):
    desk, job = at(w, "DELIVERY")
    if change is None:
        w.docs.clear()
    else:
        w.accept(desk, job, **change)
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    if detail is None:
        assert j.state == "DELIVERED"
        return
    assert (j.state, j.hold, j.hold_detail) == ("DELIVERY", "DELIVERY_REFUSED", detail) and w.live == []
    w.accept(desk, job)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


# ---- A20: each question to Compliance has its own id
def test_a20_a_new_question_has_a_new_id_and_a_lost_one_is_repeated_within_its_window(w):
    desk, job = at(w, "CLEARANCE")
    ids, real = [], desk.near.compliance.request

    def request(rid, client, facts):
        ids.append((rid, w.clock.now()))
        return real(rid, client, facts)

    desk.near.compliance.request = request
    w.faults["compliance.request"] = ["silent", "silent"]
    desk.tick()
    w.clock.advance(minutes=2)
    desk.tick()
    w.clock.advance(minutes=20)
    desk.tick()
    assert ids[0][0] == ids[1][0] != ids[2][0]
    run(w, desk, minutes=30, times=48)
    first = {}
    for rid, when in ids:
        assert (when - first.setdefault(rid, when)).total_seconds() < 15 * 60
    assert 20 <= len(first) <= 28
    w.allow["shop-1"] = True
    run(w, desk, minutes=61, times=2)
    assert desk.book.jobs[job].state not in ("CLEARANCE",)


def test_a20_a_refused_question_does_not_close_the_gate(w):
    desk, job = at(w, "CLEARANCE")
    w.faults["compliance.request"] = ["no REQUEST_ID_USED"]
    desk.tick()
    assert desk.book.jobs[job].hold_detail == "REQUEST_ID_USED"
    w.allow["shop-1"] = True
    tap(desk, "continue", job, desk.book.jobs[job].n)
    desk.tick()
    assert desk.book.jobs[job].state != "CLEARANCE"


# ---- A14, A19: access
@pytest.mark.parametrize("reason", ["CONNECTIONS_UNREADABLE", "KILL_SWITCH", "", "a sentence of somebody"])
def test_a19_cannot_tell_is_not_gone(w, reason):
    desk, job = at(w, "DELIVERED")
    w.connected["shop-1"] = reason or "x"
    run(w, desk, minutes=DAY, times=100)
    j = desk.book.jobs[job]
    assert j.state == "DELIVERED" and j.silent == "audit" and "PROVIDER_SILENT" in j.alerts
    w.connected["shop-1"] = False
    run(w, desk, minutes=DAY, times=5)
    assert j.state == "DONE" and j.at_rest


@pytest.mark.parametrize("site_first", [True, False])
def test_a14_a_site_job_does_not_hide_that_the_store_is_still_connected(w, site_first):
    desk, store = at(w, "DELIVERED")
    site = desk.take(order("order-0002", product="site_audit"))
    if site_first:
        tap(desk, "stop", site, desk.book.jobs[site].n)
    w.connected["shop-1"] = True
    run(w, desk, times=2)
    if not site_first:
        assert desk.book.jobs[site].open  # and still the store's own alert comes at once
    assert "ACCESS_IS_TO_BE_REMOVED" in desk.book.jobs[store].alerts
    run(w, desk, minutes=DAY, times=100)
    j = desk.book.jobs[store]
    assert "ACCESS_IS_TO_BE_REMOVED" in j.alerts and not j.at_rest
    w.connected["shop-1"] = False
    run(w, desk, minutes=DAY, times=100)
    assert j.at_rest


def test_the_duty_passes_to_the_next_job_that_reads_the_same_store(w):
    desk, first = at(w, "DELIVERED")
    second = desk.take(order("order-0002"))
    w.connected["shop-1"] = True
    run(w, desk, times=3)
    assert "ACCESS_IS_TO_BE_REMOVED" not in desk.book.jobs[first].alerts
    tap(desk, "stop", second, desk.book.jobs[second].n)
    run(w, desk, times=3)
    assert "ACCESS_IS_TO_BE_REMOVED" in desk.book.jobs[second].alerts
    assert desk.book.jobs[second].state == "CLOSING"


# ---- A9, A16: orders
def test_a9_an_order_id_of_another_client_is_refused_also_after_the_wipe(w):
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job)
    assert desk.book.jobs[job].wiped and desk.take(order()) == job and desk.view(job)["state"] == "DONE"
    for other in ({"client": "shop-2"}, {"product": "site_audit"}):
        with pytest.raises(Refused, match="ORDER_ID_USED"):
            desk.take(order(**other))


def test_a16_refused_orders_are_counted_and_told_once_a_day(w):
    desk = w.desk()
    desk.take(order())
    for i in range(30):
        with pytest.raises(Refused, match="OPEN_JOB"):
            desk.take(order(f"order-1{i:03}"))
    with pytest.raises(Refused, match="ORDER_FORM"):
        desk.take({"nonsense": 1})
    with pytest.raises(Refused, match="STATEMENT"):
        desk.take(order("order-2000", client="shop-9", facts={**FACTS, "flags": {}}))
    desk.tick()
    counted = {r["data"]["reason"]: r["data"]["count"] for r in desk.log.records if r["kind"] == "orders_refused"}
    assert counted == {"CLIENT_HAS_AN_OPEN_JOB": 30, "CLIENT_STATEMENT_MISSING": 1}
    assert [r["data"]["code"] for r in desk.log.records if r["kind"] == "desk_alert"] == ["ORDERS_REFUSED"]


# ---- G4: every wait has an end
def test_every_hold_and_every_cause_of_waiting_has_its_way_out():
    held = {o.code for row in st.TABLE.values() for o in row.values() if isinstance(o, st.Hold)}
    assert held == set(HOLDS)
    said = set(re.findall(r'_alert\((?:j, )?"([A-Z_]+)"', (SRC / "worker.py").read_text()))
    said |= set(re.findall(r'_alert\(j, "([A-Z_]+)"', (SRC / "pay_link.py").read_text()))
    assert said - set(HOLDS) <= set(WAITS)
    assert all(way(c).needs and way(c).again for c in [*HOLDS, *WAITS, "SOMETHING_NEW"])
    assert {s for s in st.STATES if act(s) is None} == {st.DELIVERED}


def _all_silent(w):
    for name in ("legal.accepted", "compliance.read", "compliance.request", "finance.draft", "finance.page"):
        w.always[name] = "silent"
    for name in ("finance.status", "finance.find", "finance.replace", "finance.close", "detection.status", "detection.sync"):
        w.always[name] = "silent"
    for name in ("orchestrator.scan", "detection.report", "mail.send"):
        w.always[name] = "silent"


def _damaged(w, desk):
    """Every kept file is damaged: it cannot be read, and it can still be deleted."""
    from ports import Silent

    def get(*a):
        raise Silent("FILE_SILENT")

    desk.near.files.get = get


TROUBLE = {
    "kill switch": lambda w, desk, job: w.killed_jobs.add(job),
    "nobody answers": lambda w, desk, job: _all_silent(w),
    "nobody knows": lambda w, desk, job: w.always.update({"finance.status": "no X", "finance.find": "no X"}),
    "everybody refuses": lambda w, desk, job: w.always.update(
        {n: "no X" for n in w.count if "ledger" not in n and "files" not in n}
    ),
    "no ALLOW": lambda w, desk, job: w.allow.update({"shop-1": False}),
    "damaged files": lambda w, desk, job: _damaged(w, desk),
    "wrong clock": lambda w, desk, job: setattr(w.clock, "at", w.clock.at.replace(year=2031)),
    "money unclear": lambda w, desk, job: [
        i.update(says={"state": "unclear", "deliver_ok": False}) for i in w.invoices.values()
    ],
    "money disputed": lambda w, desk, job: [i.update(dispute="open") for i in w.invoices.values()],
    "money held": lambda w, desk, job: [i.update(held=True) for i in w.invoices.values()],
    "still connected": lambda w, desk, job: w.connected.update({"shop-1": True}),
}


@pytest.mark.parametrize("state", [s for s in st.STATES if s != st.DELIVERED])
@pytest.mark.parametrize("trouble", TROUBLE)
def test_g4_andre_ends_every_job_in_every_state_whatever_the_trouble(w, state, trouble):
    """Nothing gets better by itself any more. The act that the screen names brings the job to an end."""
    start = {"CLOSING": "PAYMENT", "REFUND_DUE": "RELEASE"}.get(state, state)
    desk, job = at(w, start)
    j = desk.book.jobs[job]
    if start != state:
        run(w, desk)
        tap(desk, "stop", job, j.n)
        desk.tick()
    assert j.state == state
    TROUBLE[trouble](w, desk, job)
    for _ in range(3):
        desk.tick()
        w.clock.advance(hours=13)
    if j.state == st.DELIVERED:
        assert trouble == "still connected"  # no trouble for a delivery
        return
    live = len(w.live)
    for _ in range(3):
        if not j.ended:
            named = desk.view(job)["ends_with"]
            what = "close" if j.state in ("CLOSING", "REFUND_DUE") else "stop"
            assert named.startswith(what)
            tap(desk, what, job, j.n, reason="I_TAKE_IT_ON_ME")
            desk.tick()
    assert j.state in ("CLOSED_BY_ANDRE", "CLOSED_UNPAID", "REFUNDED") and len(w.live) == live
    assert desk.take(order("order-0002")) and mails(w, "report_is_ready") == []  # the client can order again


@pytest.mark.parametrize("trouble", ["nobody answers", "nobody knows", "money unclear", "damaged files", "no ALLOW"])
def test_g4_a_delivered_job_ends_on_its_last_day_whatever_the_trouble(w, trouble):
    desk, job = at(w, "DELIVERED")
    TROUBLE[trouble](w, desk, job)
    run(w, desk, minutes=DAY, times=200)
    j = desk.book.jobs[job]
    assert j.state == "DONE" and w.kept == {}


def test_a33_a_lost_draft_and_a_damaged_request_file(w):
    desk, job = at(w, "INVOICE")
    w.faults["finance.draft"] = ["lost"]
    desk.tick()
    _damaged(w, desk)
    j = desk.book.jobs[job]
    tap(desk, "stop", job, j.n)
    run(w, desk, times=3)
    assert j.state == "CLOSING" and j.invoice == "inv-1"  # found by asking, without the file
    w.people(desk, job)
    run(w, desk, times=2)
    assert j.state == "CLOSED_UNPAID"


def test_a_job_andre_closed_before_finance_knew_is_still_asked_about(w):
    desk, job = at(w, "INVOICE")
    w.faults["finance.draft"] = ["lost"]
    desk.tick()
    w.always["finance.find"] = "silent"
    j = desk.book.jobs[job]
    tap(desk, "stop", job, j.n)
    desk.tick()
    with pytest.raises(Refused, match="REASON_NEEDED"):
        tap(desk, "close", job, j.n)
    tap(desk, "close", job, j.n, reason="I_TAKE_IT_ON_ME")
    desk.tick()
    assert j.state == "CLOSED_BY_ANDRE" and j.invoice is None
    w.always.clear()
    run(w, desk, minutes=DAY, times=2)
    assert j.invoice == "inv-1"
    w.pay(w.invoices["inv-1"])
    run(w, desk, minutes=DAY, times=3)
    assert j.finding and "MONEY_MOVED_AFTER_THE_END" in j.alerts


def test_an_act_while_the_disk_is_full_is_not_accepted_and_nothing_goes_out(w):
    desk, job = at(w, "DELIVERY")

    def full(line):
        raise StoreWriteError("no space left")

    desk.log.write_pending = full
    with pytest.raises(Unavailable):
        tap(desk, "stop", job, desk.book.jobs[job].n)
    run_ticks = [desk.tick() for _ in range(3)]
    assert run_ticks and w.live == [] and mails(w, "report_is_ready") == []
