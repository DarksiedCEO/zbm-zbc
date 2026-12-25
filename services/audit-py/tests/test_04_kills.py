"""Acceptance tests 3 (kill at every write and every call), 4 (every answer lost once), 6 (random lives)."""

import json
import os
import random
import threading
from datetime import datetime, timedelta

import pytest
import states as st
from book import Book
from clock import FixedClock, iso, parse_iso
from errors import Refused, Unavailable
from plain import plain as from_plain
from plain import tagged
from standins import door, tokens, tap, correct, Killed, World, order
from test_03_walks import STRAIGHT, mails


def life(w, product="store_audit", ending=None):
    """One order from the first call to the deletion, with a restart from the disk after every kill. ``ending``: what
    happens in RELEASE instead of the release."""
    desk = None
    for _ in range(40):
        try:
            desk = w.desk()
            job = desk.take(order(product=product))
            if ending:
                w.walk(desk, job, to="RELEASE")
                j = desk.book.jobs[job]
                if j.state == "RELEASE" and w.invoice(desk, job)["taken_back"] == "none":
                    w.take_back(w.invoice(desk, job), ending)
            w.walk(desk, job)
            return desk, job
        except (Killed, Unavailable):
            pass
        finally:
            if desk:
                desk.close()
    raise AssertionError("never came to an end")


def the_same_end(w, desk, job, product="store_audit"):
    assert w.states_of(desk, job) == STRAIGHT and desk.book.jobs[job].wiped
    assert w.wrong == [] and len(w.invoices) == 1 and len(set(w.live)) == 1
    assert [i["pages"] for i in w.invoices.values()] == [1]
    assert len(mails(w, "payment_page")) == 1 and len(mails(w, "report_is_ready")) == 1
    # a link that this process did not publish in one go is ended unsent, and a new one is made: at most once here
    late = [r for r in desk.log.records if r["kind"] == "link_ended" and r["data"]["why"] == "LATE"]
    assert desk.book.jobs[job].links == 1 + len(late) <= 2
    assert [door(desk, t) for t in tokens(w)] == ["ended"] and w.kept == {}
    assert len([e for e in w.events if e.startswith("aj.")]) == len(STRAIGHT) - 1
    assert len(w.site_runs) == (1 if product == "site_audit" else 0)


@pytest.mark.parametrize("product", ["store_audit", "site_audit"])
def test_3_killed_at_every_write_and_every_call(tmp_path, product):
    plain = World(tmp_path / "plain")
    the_same_end(plain, *life(plain, product), product)
    names = list(plain.points)
    assert {
        "before write_pending",
        "after append_prepared",
        "after ledger.record",
        "after finance.draft",
        "after mail.send",
        "after files.delete_job",
    } <= set(names)
    for i in range(1, len(names) + 1):
        w = World(tmp_path / str(i))
        w.kill_at = i
        desk, job = life(w, product)
        assert len(w.points) >= i, names[i - 1]
        try:
            the_same_end(w, desk, job, product)
        except AssertionError as exc:
            raise AssertionError(f"killed at {i}: {names[i - 1]}") from exc


@pytest.mark.parametrize("how,end", [("refunded", "REFUNDED"), ("charged_back", "CHARGED_BACK")])
def test_3_killed_at_every_point_of_a_life_that_ends_with_the_money_back(tmp_path, how, end):
    plain = World(tmp_path / "plain")
    desk, job = life(plain, ending=how)
    assert desk.book.jobs[job].state == end
    for i in range(1, len(plain.points) + 1):
        w = World(tmp_path / str(i))
        w.kill_at = i
        desk, job = life(w, ending=how)
        assert (desk.book.jobs[job].state, w.live, w.wrong, w.kept, len(w.invoices)) == (end, [], [], {}, 1), (
            plain.points[i - 1]
        )


def test_3_real_processes_that_really_die(tmp_path):
    """The same with ``os._exit`` in a child, at every tenth place: nothing of Python's own clean-up runs."""
    plain = World(tmp_path / "plain")
    life(plain)
    for i in range(3, len(plain.points), len(plain.points) // 12):
        folder = tmp_path / f"p{i}"
        pid = os.fork()
        if pid == 0:
            w = World(folder)
            w.kill_at, w.die = i, lambda name: _leave(folder, w)
            life(w)
            os._exit(1)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
        w = World(folder)
        w.__dict__.update(from_plain(json.loads((folder / "world").read_text())))
        w.clock = FixedClock(parse_iso(w.__dict__.pop("time")))
        the_same_end(w, *life(w))


def _leave(folder, w):
    keep = {k: v for k, v in w.__dict__.items() if k not in ("die", "kill_at", "clock", "ledger_off", "settings")}
    (folder / "world").write_text(json.dumps(tagged({**keep, "time": iso(w.clock.now())})))
    os._exit(9)


CALLS = [
    "ledger.record",
    "legal.accepted",
    "compliance.request",
    "compliance.read",
    "finance.draft",
    "finance.page",
    "finance.status",
    "files.put",
    "files.delete_job",
    "mail.send",
]


@pytest.mark.parametrize(
    "product,own",
    [
        ("store_audit", ["detection.status", "detection.sync", "orchestrator.scan", "detection.report"]),
        ("site_audit", ["seo.domain", "seo.audit", "seo.document"]),
    ],
)
@pytest.mark.parametrize("fault", ["lost", "silent"])
def test_4_each_call_loses_its_answer_or_fails_once_and_twice(tmp_path, product, own, fault):
    for name in CALLS + own:
        for times in (1, 2):
            w = World(tmp_path / f"{name}{times}")
            w.faults[name] = [fault] * times
            desk, job = life(w, product)
            try:
                the_same_end(w, desk, job, product)
            except AssertionError as exc:
                raise AssertionError(f"{name} {fault} {times}") from exc


def test_4_every_single_answer_is_lost_once(tmp_path):
    """Not only the first call of a kind: the n-th call of each kind, for every n of the walk."""
    plain = World(tmp_path / "plain")
    life(plain)
    for name in ("ledger.record", "finance.status", "compliance.read", "files.put", "mail.send"):
        for n in range(plain.count[name]):
            w = World(tmp_path / f"{name}-{n}")
            w.faults[name] = [""] * n + ["lost"]
            desk, job = life(w)
            the_same_end(w, desk, job)


LOCAL = ("ledger.record", "files.put", "files.delete_job", "files.trim_job")
FAULTY = CALLS + [
    "files.trim_job",
    "finance.find",
    "finance.replace",
    "finance.close",
    "detection.status",
    "detection.sync",
    "orchestrator.scan",
    "detection.report",
    "seo.audit",
    "seo.document",
]


def random_life(tmp_path, seed):
    r = random.Random(seed)
    w = World(tmp_path / str(seed))
    desk = w.desk()
    clients = ["shop-1", "shop-2"]
    jobs: list[str] = []
    since: dict[str, datetime] = {}  # job -> the true time at which it was delivered, or came to its end
    for turn in range(150):
        for name in FAULTY:
            if r.random() < 0.04:
                w.faults[name] = [r.choice(["silent", "lost", "lost"] + (["no NOT_NOW"] if name not in LOCAL else []))]
        try:
            if r.random() < 0.10:
                w.kill_at = len(w.points) + r.randint(1, 25)
            if r.random() < 0.15 and len(jobs) < 8:
                n = len(jobs)
                job = desk.take(
                    order(
                        f"order-{seed}-{n:04}",
                        client=r.choice(clients),
                        product=r.choice(["store_audit", "site_audit"]),
                    )
                )
                jobs += [] if job in jobs else [job]
            for job in jobs:
                j = desk.book.jobs[job]
                if r.random() < 0.6:
                    w.people(desk, job)
                inv = w.invoices.get(j.invoice or "")
                x = r.random()
                if x < 0.02:
                    desk.cancel(job)
                elif x < 0.04 and not j.ended:
                    what = "continue" if j.hold and r.random() < 0.5 else r.choice(["stop", "reject"])
                    if what == "stop" and j.state in ("CLOSING", "REFUND_DUE"):
                        what = "close"  # a second stop changes nothing
                    more = {"sha256": j.report_sha} if what == "reject" else {}
                    tap(desk, what, job, j.n, reason="A_GOOD_REASON", **more)
                elif x < 0.12 and inv and inv["money_seen"] and inv["taken_back"] != "full":
                    r.choice(
                        [
                            lambda: inv.update(dispute="open"),
                            lambda: inv.update(dispute="won"),
                            lambda: inv.update(held=True),
                            lambda: inv.update(held=False),
                            lambda: w.take_back(inv),
                            lambda: w.take_back(inv, "charged_back"),
                            lambda: w.take_back(inv, amount="10.00"),
                        ]
                    )()
                elif x < 0.14:
                    w.allow[j.client] = not w.allow.get(j.client, False)
                elif x < 0.15 and not j.ended:
                    correct(desk, job, j.n, f"new{turn}@example.com", "TYPING_ERROR")
                elif x < 0.16:
                    w.killed_jobs ^= {job}
                elif j.hold and x < 0.4:
                    tap(desk, "continue", job, j.n)
                elif x > 0.98 and j.finding:
                    tap(desk, "seen", job, j.n)
            if r.random() < 0.04:  # the wall clock jumps; time itself does not
                w.clock.at += timedelta(minutes=r.choice([-(10**6), -30, 30, 60 * 24 * 100, 10**6]))
            elif r.random() < 0.5:
                w.clock.at = w.clock.true + timedelta(seconds=r.randint(-120, 120))
            desk.tick()
        except Killed:
            w.kill_at = None
            desk.close()
            try:
                desk = w.desk()
            except Unavailable:
                desk = _start(w)
        except (Refused, Unavailable):
            pass
        check(w, desk, since)
        w.clock.advance(minutes=r.choice([1, 30, 61, 61, 61, 61, 60 * 24, 60 * 24 * 3, 60 * 24 * 9]))
    w.kill_at = None
    w.faults.clear()
    w.clock.at = w.clock.true
    desk.close()
    desk = _start(w)
    again = Book()
    for rec in desk.log.records:
        again.apply(rec)
    assert again.jobs == desk.book.jobs
    check(w, desk)
    return w, desk


def _start(w):
    desk = w.desk()
    for _ in range(50):
        if desk.journal.checked:
            return desk
        desk.tick()
    raise AssertionError("does not start")


# what health may honestly say in a life with a silent ledger and turns without a tick
HONEST = ("NOT_CHECKED_YET", "CLOCK_UNSURE", "A_LOOK_IS_OVERDUE", "WORKER_STANDS", "NOTHING_LANDS")


def check(w, desk, since=None):
    health = desk.health()  # a start with a silent ledger is honest: it does nothing and says so
    assert health["errors"] == {} and health["why"] in (None, *HONEST), health
    assert w.wrong == []
    open_ = [j.client for j in desk.book.jobs.values() if j.open]
    assert len(open_) == len(set(open_))
    delivered = {job for job, _ in w.live}
    aside = json.loads(desk.log.read_pending() or b"{}")
    if since is not None and aside.get("kind") == "moved" and aside["data"]["to"] in (st.DELIVERED, *st.ENDS):
        since.setdefault(aside["data"]["job"], w.clock.true)  # it ends now, though its line may land days later
    for j in desk.book.jobs.values():
        inv = w.invoices.get(j.invoice or "")
        if j.ended and inv and inv["money_seen"] and inv["taken_back"] != "full" and j.id not in delivered:
            moved = [r["data"] for r in desk.log.records if r["kind"] == "moved" and r["data"]["job"] == j.id]
            assert j.state == st.CLOSED_BY_ANDRE and moved[-1]["event"] == "close"
        if j.state == st.DONE:
            assert j.id in delivered
        if j.wiped:
            assert not [k for k in w.kept if k[0] == j.id]
        elif j.trimmed:
            assert {k[1] for k in w.kept if k[0] == j.id} <= {"report"}
        if since is not None and (j.delivered or j.ended):
            # from the move's own moment: with a silent ledger its line can wait for days until the job shows it
            began = since.setdefault(j.id, datetime.fromisoformat(w.decided[f"{j.id}:{j.n}"]))
            if j.trimmed or j.wiped:  # nothing goes early, whatever the wall clock said
                assert w.clock.true - began >= timedelta(days=89), j.id
    if desk.journal.checked and desk.worker.time.sure:
        for token in tokens(w):
            j, live = desk.links.job_of(token)
            fresh = j.link.expires_at > w.clock.now()
            assert door(desk, token) == ("live" if live and fresh else "not now" if live else "ended")
            assert not (live and j.stopped)


@pytest.mark.parametrize("block", range(6))
def test_6_random_lives(tmp_path, block):
    ends: set[str] = set()
    for seed in range(block * 25, block * 25 + 25):
        w, desk = random_life(tmp_path, seed)
        ends |= {j.state for j in desk.book.jobs.values() if j.ended}
        desk.close()
    assert len(ends) >= 4  # the lives are not all the same


@pytest.mark.parametrize("seed", [81, 2039, 2140])
def test_6_random_lives_that_were_red_once(tmp_path, seed):
    """81: a job ended while the time was not sure, and its next look broke (5670f891; test_18 has it as a walk of its
    own). 2039, 2140: a move waited nine days for a silent ledger, and this file counted the keeping time from the day it
    was seen, not from the move."""
    random_life(tmp_path, seed)[1].close()


def test_6_every_open_job_of_a_random_life_can_still_be_ended_by_people(tmp_path):
    """No programmer needed: when the faults stop, everybody does his part and Andre says continue or stop, every job
    ends."""
    for seed in (*range(1000, 1030), 3244):  # 3244: an address corrected between the keeping day and the next look
        w, desk = random_life(tmp_path, seed)
        w.killed_jobs.clear()
        w.allow = {"shop-1": True, "shop-2": True}
        for _ in range(60):
            for j in list(desk.book.jobs.values()):
                inv = w.invoices.get(j.invoice or "")
                if inv:
                    inv["held"] = False
                    inv["dispute"] = "won" if inv["dispute"] == "open" else inv["dispute"]
                if j.finding:
                    tap(desk, "seen", j.id, j.n)
                if j.state == st.REFUND_DUE and inv["taken_back"] != "full":
                    w.take_back(inv)
                elif j.ended and "INVOICE_IS_TO_BE_VOIDED" in desk.view(j.id)["waits_for"]:
                    inv.update(status="void", page="ended")
                elif j.hold == "PARTLY_TAKEN_BACK":
                    tap(desk, "stop", j.id, j.n, reason="PARTLY_BACK")
                elif j.hold:
                    tap(desk, "continue", j.id, j.n)
                w.people(desk, j.id)
            desk.tick()
            w.clock.advance(days=4)
        left = [(j.state, j.hold, j.hold_detail, j.silent) for j in desk.book.jobs.values() if not j.at_rest]
        assert left == [], seed
        desk.close()


def test_3_killed_at_every_point_of_a_correction_after_delivery(tmp_path):
    def corrected(w):
        for _ in range(10):
            desk = None
            try:
                desk = w.desk()
                job = desk.take(order())
                j = w.walk(desk, job, to="DELIVERED") if desk.book.jobs[job].open else desk.book.jobs[job]
                if not j.addresses and j.state == "DELIVERED":
                    w.start = w.start or len(w.points)
                    correct(desk, job, j.n, "right@example.com", "TYPING_ERROR")
                w.walk(desk, job, to="DELIVERED") if desk.book.jobs[job].open else None
                desk.tick()
                if desk.book.jobs[job].state == "DELIVERED" and not desk.book.jobs[job].send_again:
                    return desk, job
            except (Killed, Unavailable):
                pass
            finally:
                if desk:
                    desk.close()
        raise AssertionError("never delivered")

    plain = World(tmp_path / "plain")
    plain.start = 0
    corrected(plain)
    assert len(plain.points) > plain.start + 20
    for i in range(plain.start + 1, len(plain.points) + 1):
        w = World(tmp_path / str(i))
        w.start, w.kill_at = 0, i
        done, _ = corrected(w)
        to = [b["to"] for b in mails(w, "report_is_ready")]
        live = [t for t in tokens(w) if door(done, t) == "live"]
        where = f"{i}: {plain.points[i - 1]}"
        assert to[1:] == ["right@example.com"] and len(live) == 1 and w.wrong == [], where
        assert live == [mails(w, "report_is_ready")[1]["token"]], where


@pytest.mark.parametrize("seed", range(6))
def test_6_andre_and_the_worker_at_the_same_time(tmp_path, seed):
    """The worker runs in its own thread while people act. Whatever the order: no error, no act lost, and nothing goes
    out
    after an accepted stop."""
    r = random.Random(seed)
    w = World(tmp_path / str(seed))
    desk = w.desk()
    jobs = [desk.take(order(f"order-{seed}-{n:04}", client=f"shop-{n}")) for n in range(4)]
    done, wrong, stopped = threading.Event(), [], {}

    def work():
        while not done.is_set():
            try:
                desk.tick()
            except BaseException as exc:  # noqa: BLE001 - the test looks at it
                wrong.append(repr(exc))
                return

    t = threading.Thread(target=work)
    t.start()
    try:
        for turn in range(400):
            job = r.choice(jobs)
            j = desk.book.jobs[job]
            try:
                if r.random() < 0.02 and not j.stopped and j.state != "DELIVERED":
                    tap(desk, "stop", job, j.n, reason="A_GOOD_REASON")
                    stopped[job] = (len([x for x in w.live if x[0] == job]), len(w.sent))
                else:
                    w.people(desk, job)
            except Refused:
                pass  # the screen was old: the worker was quicker
            w.clock.advance(minutes=r.choice([1, 11, 61]))
    finally:
        done.set()
        t.join(30)
    assert wrong == [] and not t.is_alive() and desk.health()["errors"] == {} and w.wrong == []
    for job, (live, _) in stopped.items():
        j = desk.book.jobs[job]
        assert j.stopped and not j.link_lives and len([x for x in w.live if x[0] == job]) == live
    assert desk.log.verify()
    desk.close()
    w.desk().close()
