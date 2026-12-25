"""CO2 of the coordinator: health in an outage of one neighbour. Red means that nothing moves, and a neighbour that did
not answer is not asked again for every other job of the same round."""

import pytest
from ports import Silent
from standins import World, order
from test_03_walks import run


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def many(w, n=18):
    """``n`` clients, each waiting in CLEARANCE: every look asks Legal nothing and Compliance everything."""
    desk = w.desk()
    jobs = [desk.take(order(f"order-{i:04}", client=f"shop-{i}")) for i in range(n)]
    for job in jobs:
        w.walk(desk, job, to="CLEARANCE")
    desk.tick()
    w.clock.advance(hours=1)
    desk.tick()
    w.clock.advance(minutes=59)
    desk.tick()  # nobody is due yet; a minute later all of them are
    w.clock.advance(minutes=1)
    return desk, jobs


def slow(w, desk, seconds, answers, seen):
    """Each question to Compliance takes ``seconds``; health is read meanwhile."""
    read = desk.near.compliance.read

    def ask(real):
        def go(*a):
            for _ in range(seconds):
                w.clock.advance(seconds=1)
            seen.append(desk.health()["why"])
            if not answers:
                raise Silent()
            return real(*a)

        return go

    desk.near.compliance.request = ask(desk.near.compliance.request)
    desk.near.compliance.read = ask(read)
    return seen


def test_a_neighbour_that_is_silent_for_everybody_is_asked_once_in_a_round_and_health_stays_green(w):
    desk, jobs = many(w)
    seen = slow(w, desk, 60, False, [])
    for _ in range(30):
        before = len(seen)
        desk.tick()
        assert len(seen) - before <= 1
        assert desk.health()["ok"], desk.health()
        w.clock.advance(minutes=1)
    assert set(seen) == {None}


def test_in_a_long_outage_every_job_still_comes_to_its_alert_and_goes_on_by_itself(w):
    desk, jobs = many(w)
    ask = desk.near.compliance.request, desk.near.compliance.read
    slow(w, desk, 10, False, [])
    for _ in range(60 * 30):
        desk.tick()
        w.clock.advance(minutes=1)
    assert all("PROVIDER_SILENT" in desk.book.jobs[j].alerts for j in jobs)
    assert all(desk.book.jobs[j].hold == "PROVIDER_SILENT" for j in jobs)
    desk.near.compliance.request, desk.near.compliance.read = ask
    for j in jobs:
        w.allow[desk.book.jobs[j].client] = True
    run(w, desk, times=4)
    assert all(desk.book.jobs[j].state == "ACCESS" for j in jobs)


def test_a_slow_neighbour_that_answers_keeps_health_green(w):
    desk, jobs = many(w)
    seen = slow(w, desk, 50, True, [])
    desk.tick()
    assert len(seen) >= 18 and set(seen) == {None}


def test_one_client_that_always_fails_does_not_starve_the_others(w):
    desk, jobs = many(w, 5)
    request = desk.near.compliance.request

    def broken_for_one(rid, client, facts):
        if client == "shop-0":
            raise Silent()
        return request(rid, client, facts)

    desk.near.compliance.request = broken_for_one
    w.allow.update({f"shop-{i}": True for i in range(5)})
    for _ in range(12):
        desk.tick()
        w.clock.advance(minutes=1)
    assert [desk.book.jobs[j].state for j in jobs] == ["CLEARANCE"] + ["ACCESS"] * 4


def test_who_met_silence_goes_last_in_the_next_round(w):
    desk, jobs = many(w, 5)
    request = desk.near.compliance.request

    def broken_for_one(rid, client, facts):
        if client == "shop-0":
            raise Silent()
        return request(rid, client, facts)

    desk.near.compliance.request = broken_for_one
    w.allow.update({f"shop-{i}": True for i in range(5)})
    desk.tick()
    assert [desk.book.jobs[j].state for j in jobs] == ["CLEARANCE"] * 5
    w.clock.advance(minutes=1)
    desk.tick()
    assert [desk.book.jobs[j].state for j in jobs] == ["CLEARANCE"] + ["ACCESS"] * 4


def test_an_answer_about_one_client_that_cannot_be_read_keeps_nobody_else_waiting(w):
    desk, jobs = many(w, 5)
    read = desk.near.compliance.read
    desk.near.compliance.read = lambda client: {} if client == "shop-0" else read(client)
    w.allow.update({f"shop-{i}": True for i in range(5)})
    desk.tick()
    assert [desk.book.jobs[j].state for j in jobs] == ["CLEARANCE"] + ["ACCESS"] * 4


def test_a_silent_ledger_is_asked_once_in_a_round(w):
    desk, jobs = many(w)
    w.always["ledger.record"] = "silent"
    w.clock.advance(hours=1)
    before = w.count["ledger.record"], w.heard
    assert desk.tick() == 0  # no job is looked at, and none of the other neighbours is asked
    assert (w.count["ledger.record"], w.heard) == (before[0], before[1] + 1)


def test_only_a_standing_worker_asks_for_a_restart(w):
    desk, jobs = many(w, 1)
    assert desk.health()["restart"] is False
    w.clock.advance(minutes=11)
    assert (desk.health()["why"], desk.health()["restart"]) == ("WORKER_STANDS", True)
    desk.tick()
    w.always["ledger.record"] = "silent"
    for _ in range(100):
        w.clock.advance(minutes=1)
        desk.tick()
    assert desk.health()["ok"] is False and desk.health()["restart"] is False
