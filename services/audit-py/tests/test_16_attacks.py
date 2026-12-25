"""The attacks of the red team's round 1 that were expected to hold (``held.py`` of rt-revenant and rt-splitsecond,
``held_lives`` of rt-nemesis), rebuilt on the present link rule and acts. ``COVERED`` names, for every other script of
that round, the tests that hold its class; a test checks that each name exists."""

import ast
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from errors import BrokenLog, FounderRefused, Refused, Unavailable
from standins import ANDRE, World, order, tap
from test_03_walks import at, mails, run
from test_06_real_parts import RealWorld

HERE = Path(__file__).parent
COVERED = {
    "blackout/clock_deletes_reports": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "blackout/clock_ends_links": ["test_a2_a22_a29_a_clock_jump_during_an_opening_ends_no_link"],
    "blackout/clock_stops_worker": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "blackout/closing_trap": ["test_a33_a_lost_draft_and_a_damaged_request_file"],
    "blackout/dead_link_delivered": ["test_a13_a32_a_link_that_ended_before_its_mail_gets_a_new_one"],
    "blackout/delete_swallowed": ["test_a18_wiped_is_written_only_when_nothing_is_left"],
    "blackout/link_comes_back": ["test_a3_a_backup_of_everything_but_the_log_opens_nothing"],
    "blackout/orphan_order": ["test_a34_an_order_that_was_kept_and_then_not_taken_is_gone_after_an_hour"],
    "blackout/portal_drip": ["test_an_answer_that_drips_ends_at_the_limit_for_the_whole_answer"],
    "blackout/stop_disk_full": ["test_a30_a_stop_on_record_closes_the_link_also_when_nothing_can_be_written_any_more"],
    "blackout/torn_tail": ["test_a31_a_real_process_killed_in_the_middle_of_a_write"],
    "counterfeit/access_gone": ["test_a19_cannot_tell_is_not_gone", "test_only_no_connection_means_no_connection"],
    "counterfeit/compliance_window": [
        "test_a20_a_new_question_has_a_new_id_and_a_lost_one_is_repeated_within_its_window"
    ],
    "counterfeit/dead_link": ["test_the_mail_is_sent_only_when_its_own_link_opens"],
    "counterfeit/false_delete": ["test_a_delete_that_only_says_it_is_done_is_not_believed"],
    "counterfeit/health_ledger": ["test_a17_health_is_red_within_90_minutes_when_nothing_moves"],
    "counterfeit/holds": ["test_6_random_lives", "test_a_scan_that_is_not_ours_is_not_used"],
    "counterfeit/revoke_lie": ["test_a3_a_backup_of_everything_but_the_log_opens_nothing"],
    "counterfeit/site_page": ["test_a21_a_page_the_portal_would_refuse_never_becomes_a_report"],
    "counterfeit/site_unreadable": ["test_a21_a_page_the_portal_would_refuse_never_becomes_a_report"],
    "nemesis/refund_failed": ["test_a11_money_that_comes_back_after_an_end_is_told_each_day_until_andre_has_seen_it"],
    "nemesis/chargeback_won": ["test_a11_money_that_comes_back_after_an_end_is_told_each_day_until_andre_has_seen_it"],
    "nemesis/refund_of_held": ["test_a15_a_refund_is_advised_only_when_the_money_is_free"],
    "nemesis/refund_of_disputed": ["test_a15_a_refund_is_advised_only_when_the_money_is_free"],
    "nemesis/dead_link": ["test_a13_a32_a_link_that_ended_before_its_mail_gets_a_new_one"],
    "nemesis/clock_ahead": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "nemesis/clock_ahead_all": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "nemesis/links_ahead": ["test_a2_a22_a29_a_clock_jump_during_an_opening_ends_no_link"],
    "nemesis/clock_back": ["test_a6_two_seconds_back_before_the_link"],
    "nemesis/access_left": ["test_a14_a_site_job_does_not_hide_that_the_store_is_still_connected"],
    "revenant/p1_release_after_reject": ["test_a5_a_release_sent_again_after_a_reject_is_dead"],
    "revenant/p2_old_continue": ["test_a7_an_old_continue_is_not_for_a_later_refusal"],
    "revenant/p3_restored_links": ["test_a3_a_backup_of_everything_but_the_log_opens_nothing"],
    "revenant/p4_restored_files": ["test_a8_files_of_a_wiped_job_that_come_back_are_gone_after_the_next_start"],
    "revenant/p5_clock_links": ["test_a2_a22_a29_a_clock_jump_during_an_opening_ends_no_link"],
    "revenant/p6_clock_log": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "revenant/p6b_restart": ["test_one_wrong_tick_changes_nothing_and_costs_no_time"],
    "revenant/p7_money_after_close": ["test_a4_closing_ends_on_no_other_word_than_none"],
    "revenant/p8_contract_ended": ["test_a10_nothing_is_billed_on_a_contract_that_ended"],
    "revenant/p9_order_id_reused": ["test_a9_an_order_id_of_another_client_is_refused_also_after_the_wipe"],
    "revenant/p10_small_step_back": ["test_a6_two_seconds_back_before_the_link"],
    "splitsecond/close_during_commit": ["test_a27_close_waits_for_the_record_that_is_being_written"],
    "splitsecond/continue_eaten": ["test_a28_a_continue_during_the_look_is_not_thrown_away"],
    "splitsecond/health_race": ["test_a28_health_and_view_answer_while_orders_come_in"],
    "splitsecond/stop_before_publish": ["test_a28_a_stop_between_the_last_look_and_the_link_stops_the_link"],
    "splitsecond/stop_eaten_by_move": ["test_a25_a_stop_set_aside_by_a_silent_ledger_stops_the_move"],
    "splitsecond/stop_then_silent": ["test_a26_a_stop_during_a_silent_call_does_not_wait_for_the_next_try"],
}


def test_every_named_test_exists():
    files = [*HERE.glob("test_*.py"), *(HERE.parents[1] / "client-portal-py" / "tests").glob("test_*.py")]
    there = {n.name for p in files for n in ast.parse(p.read_text()).body if hasattr(n, "name")}
    assert {t for names in COVERED.values() for t in names} <= there


@pytest.fixture
def real(tmp_path):
    w = RealWorld(tmp_path / "d")
    yield w
    w.close()


def refused(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except (Refused, BrokenLog, Unavailable) as e:
        return str(e)
    return "accepted"


# ---- revenant: old things that come back
def test_an_older_folder_an_older_log_and_no_log_do_not_start(real, tmp_path):
    desk, job = at(real, "DELIVERY")
    real.always["mail.send"] = "lost"
    desk.tick()
    real.close()
    shutil.copytree(real.folder, tmp_path / "old")
    desk = real.desk()
    real.take_back(real.invoice(desk, job), "charged_back")
    real.clock.advance(hours=2)
    desk.tick()
    assert desk.book.jobs[job].state == "CHARGED_BACK"
    real.close()
    shutil.copytree(real.folder, tmp_path / "new")
    shutil.rmtree(real.folder)
    shutil.copytree(tmp_path / "old", real.folder)
    assert "MORE" in refused(real.desk)
    shutil.rmtree(real.folder)
    shutil.copytree(tmp_path / "new", real.folder)
    shutil.copy(tmp_path / "old" / "audit_log.jsonl", real.folder)
    assert "MORE" in refused(real.desk)
    Path(real.folder, "audit_log.jsonl").unlink()
    assert "MORE" in refused(real.desk)


def test_a_line_of_the_past_set_aside_again_does_not_start(real):
    desk = real.desk()
    desk.take(order())
    lines = desk.log.raw_lines()
    desk.tick()
    desk.log.write_pending(lines[0])
    real.close()
    assert "FIT" in refused(real.desk)


def test_an_ended_link_stays_ended_when_the_clock_goes_back_and_after_a_restart(real):
    desk, job = at(real, "DELIVERED")
    (mail,) = mails(real, "report_is_ready")
    assert real.open(mail["token"])[0] == 200
    real.walk(desk, job)
    assert real.open(mail["token"])[0] == 404
    real.clock.advance(minutes=-3)
    assert real.open(mail["token"])[0] == 404
    real.desk()
    assert real.open(mail["token"])[0] == 404


def test_the_order_and_the_cancel_after_the_wipe_change_nothing(real):
    desk, job = at(real, "DELIVERED")
    real.walk(desk, job)
    n = len([r for r in desk.log.records if r["kind"] != "beat"])
    assert desk.take(order()) == job
    for _ in range(2):
        refused(desk.cancel, job)
        desk.tick()
    assert len([r for r in desk.log.records if r["kind"] != "beat"]) == n and len(real.invoices) == 1


def test_an_order_sent_again_while_it_is_unpaid_makes_no_second_page(real):
    desk, job = at(real, "PAYMENT")
    for _ in range(3):
        assert desk.take(order()) == job
        desk.nudge(job)
        desk.tick()
    assert len(mails(real, "payment_page")) == 1 and len(real.invoices) == 1
    desk.cancel(job)
    refused(desk.cancel, job)
    desk.tick()
    real.pay(real.invoice(desk, job))
    run(real, desk, times=2)
    assert desk.book.jobs[job].state == "REFUND_DUE" and mails(real, "report_is_ready") == []


# ---- splitsecond: many at the same moment
def burst(calls):
    gate, out = threading.Barrier(len(calls)), [None] * len(calls)

    def one(i):
        gate.wait()
        try:
            out[i] = ("ok", calls[i]())
        except (Refused, Unavailable) as e:
            out[i] = (type(e).__name__, str(e))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert None not in out  # nobody hangs, and no other error escaped
    return out


@pytest.fixture
def quick():
    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    yield
    sys.setswitchinterval(before)


def test_twenty_orders_at_once_are_one_job(tmp_path, quick):
    for k in range(10):
        w = World(tmp_path / f"same{k}")
        desk = w.desk()
        got = burst([lambda: desk.take(order())] * 20)
        assert {s for s, _ in got} == {"ok"} and len({job for _, job in got}) == 1 == len(desk.book.jobs)
        w = World(tmp_path / f"differ{k}")
        desk = w.desk()
        calls = [lambda i=i: desk.take(order(contact={"email": f"m{i}@example.com"})) for i in range(20)]
        assert sorted(s for s, _ in burst(calls)) == ["Refused"] * 19 + ["ok"] and len(desk.book.jobs) == 1
        w = World(tmp_path / f"client{k}")
        desk = w.desk()
        calls = [lambda i=i: desk.take(order(f"order-{i:04}")) for i in range(20)]
        assert sorted(s for s, _ in burst(calls)) == ["Refused"] * 19 + ["ok"] and len(desk.book.jobs) == 1


def test_a_stop_and_a_release_at_once_never_deliver_after_the_stop(tmp_path, quick):
    for k in range(10):
        w = World(tmp_path / str(k))
        desk, job = at(w, "RELEASE")
        while not desk.book.jobs[job].report_sha:
            desk.tick()
        j = desk.book.jobs[job]
        calls = [lambda: tap(desk, "stop", job, j.n)] * 5
        calls += [lambda: tap(desk, "release", job, j.n, sha256=j.report_sha)] * 5
        got = burst(calls)
        assert [s for s, _ in got].count("ok") >= 1
        if "ok" not in {s for s, _ in got[:5]}:  # a release came first: the stop was for an older screen
            tap(desk, "stop", job, j.n)
        for _ in range(3):
            desk.tick()
        assert desk.book.jobs[job].state == "REFUND_DUE" and w.live == [] and mails(w, "report_is_ready") == []


def test_openings_against_a_stop_none_begins_after_it_and_is_served(tmp_path, quick):
    for k in range(5):
        w = RealWorld(tmp_path / str(k))
        desk, job = at(w, "DELIVERY")
        w.always["mail.send"] = "lost"
        desk.tick()
        token = mails(w, "report_is_ready")[0]["token"]
        stopped, late = threading.Event(), []

        def opening():
            for _ in range(5):
                after = stopped.is_set()
                status = w.open(token)[0]
                if after:
                    late.append(status)

        def stop():
            tap(desk, "stop", job, desk.book.jobs[job].n)
            stopped.set()

        burst([opening] * 9 + [stop])
        assert w.open(token)[0] == 404 and 200 not in late
        w.close()


CHILD = """import sys; sys.path[:0] = sys.argv[2:]
from test_06_real_parts import RealWorld
w = RealWorld(sys.argv[1]); print("READY", flush=True); sys.stdin.readline()
try: w.desk(); print("OPENED", flush=True)
except Exception as e: print(type(e).__name__, flush=True)
sys.stdin.readline()
"""


def test_of_four_processes_that_start_at_once_one_has_the_folder(tmp_path):
    args = [sys.executable, "-B", "-c", CHILD, str(tmp_path / "f"), str(HERE), str(HERE.parent / "src")]
    ps = [subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(4)]
    try:
        assert [p.stdout.readline() for p in ps] == ["READY\n"] * 4
        for p in ps:
            p.stdin.write("\n")
            p.stdin.flush()
        assert sorted(p.stdout.readline() == "OPENED\n" for p in ps) == [False] * 3 + [True]
    finally:
        for p in ps:
            p.communicate("\n", timeout=30)


# ---- nemesis: whole lives that end well
@pytest.mark.parametrize("day, state", [(13, "RELEASE"), (16, "REFUND_DUE")])
def test_paid_a_day_before_and_a_day_after_the_deadline(tmp_path, day, state):
    w = World(tmp_path / "d")
    desk, job = at(w, "PAYMENT")
    for _ in range(day):
        desk.tick()
        w.clock.advance(days=1)
    if day > 14:
        assert desk.book.jobs[job].state == "CLOSING"
    w.pay(w.invoice(desk, job))
    run(w, desk, times=4)
    assert desk.book.jobs[job].state == state and w.live == [] and w.wrong == []


def test_a_client_who_disconnects_after_paying_and_comes_back(tmp_path):
    w = World(tmp_path / "d")
    desk, job = at(w, "AUDIT")
    w.connected["shop-1"], w.always["detection.sync"] = False, "no NOT_CONNECTED"
    for _ in range(21):
        desk.tick()
        w.clock.advance(days=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("AUDIT", "NOT_CONNECTED")
    w.always.clear()
    w.connected["shop-1"] = True
    tap(desk, "continue", job, j.n)
    w.walk(desk, job, to="DELIVERED")
    assert desk.book.jobs[job].state == "DELIVERED" and len(w.invoices) == 1


def test_a_second_order_waits_for_the_first_and_then_has_a_life_of_its_own(tmp_path):
    w = World(tmp_path / "d")
    desk, job = at(w, "PAYMENT")
    assert refused(desk.take, order("order-0002")) != "accepted"
    w.walk(desk, job, to="DELIVERED")
    second = desk.take(order("order-0002"))
    w.walk(desk, second, to="DELIVERED")
    assert second != job and len(w.invoices) == 2 and len(mails(w, "report_is_ready")) == 2 and w.wrong == []


def test_many_orders_while_andre_is_away_three_weeks(tmp_path):
    w = World(tmp_path / "d")
    desk, took = w.desk(), []
    for i in range(60):
        if refused(lambda: took.append(desk.take(order(f"order-{i:04}", client=f"shop-{i}")))) != "accepted":
            break
    assert 10 <= len(took) < 60
    for _ in range(30):
        for job in took:
            if desk.book.jobs[job].state != "RELEASE":
                w.people(desk, job)
        desk.tick()
        w.clock.advance(days=1)
    assert {desk.book.jobs[job].state for job in took} == {"RELEASE"} and w.live == []
    for job in took:
        w.people(desk, job)
    run(w, desk, times=2)
    assert len(w.live) == len(took) == len(mails(w, "report_is_ready")) and w.wrong == []


def test_a_payment_during_a_goodwill_refund_ends_only_by_andre(tmp_path):
    w = World(tmp_path / "d")
    desk, job = at(w, "RELEASE")
    w.take_back(w.invoice(desk, job), amount="75.00")
    run(w, desk, times=3)
    assert desk.book.jobs[job].hold and w.live == []
    tap(desk, "stop", job, desk.book.jobs[job].n)
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "REFUND_DUE"


def test_nobody_but_andre_acts(tmp_path):
    w = World(tmp_path / "d")
    desk, job = at(w, "RELEASE")
    for what in ("release", "stop", "reject"):
        with pytest.raises(FounderRefused):
            tap(desk, what, job, desk.book.jobs[job].n, token=ANDRE[:-1] + "x")
    assert w.live == []
