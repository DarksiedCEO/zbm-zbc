"""Acceptance tests 2 (walks), 5 (repeats, late events), 8 (refunded reads ``issued``), 10 (no approval), 11 (old
taps), 12 (wrong client), and the limits of an order."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest
import states as st
from errors import FounderRefused, Refused, Unavailable
from standins import door, tokens, tap, correct, about_jobs, ANDRE, FACTS, World, order, private_texts

SRC = Path(__file__).resolve().parents[1] / "src"
STRAIGHT = [
    "TAKEN",
    "CONTRACT",
    "CLEARANCE",
    "ACCESS",
    "INVOICE",
    "PAYMENT",
    "AUDIT",
    "DOCUMENT",
    "RELEASE",
    "DELIVERY",
    "DELIVERED",
    "DONE",
]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def at(w, state, product="store_audit"):
    desk = w.desk()
    job = desk.take(order(product=product))
    assert w.walk(desk, job, to=state).state == state
    return desk, job


def run(w, desk, minutes=61, times=1):
    for _ in range(times):
        desk.tick()
        assert desk.health()["ok"], desk.health()
        w.clock.advance(minutes=minutes)


def mails(w, kind):
    return [b for b in w.sent.values() if b["kind"] == kind]


@pytest.mark.parametrize("product", ["store_audit", "site_audit"])
def test_2_an_honest_order_is_delivered_and_ends(w, product):
    desk = w.desk()
    job = desk.take(order(product=product))
    j = w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and j.wiped
    assert w.wrong == [] and len(w.live) == 1 and len(w.invoices) == 1
    assert len(mails(w, "payment_page")) == 1 and len(mails(w, "report_is_ready")) == 1
    assert not [k for k in w.kept if k[0] == job] and [door(desk, t) for t in tokens(w)] == ["ended"]
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert [p for p in private_texts(w) if p in text] == []
    assert ANDRE not in repr((w.requests, w.by_request, w.sent, w.kept))
    desk.close()
    w.desk().close()  # the log still verifies after the deletion


def test_2_the_other_two_states_and_all_five_ends(tmp_path):
    seen, ends = set(), set()

    def life(name, state, then):
        w = World(tmp_path / name)
        desk, job = at(w, state)
        then(w, desk, job)
        w.walk(desk, job)
        seen.update(w.states_of(desk, job))
        ends.add(desk.book.jobs[job].state)
        assert w.wrong == [] and not [k for k in w.kept if k[0] == job]

    life("done", "DELIVERED", lambda w, d, j: None)
    life("unpaid", "PAYMENT", lambda w, d, j: d.cancel(j))
    life("refunded", "RELEASE", lambda w, d, j: w.take_back(w.invoice(d, j)))
    life("charged", "RELEASE", lambda w, d, j: w.take_back(w.invoice(d, j), "charged_back"))

    def twice(w, d, j):
        tap(d, "stop", j, d.book.jobs[j].n, reason="CLIENT_IN_TROUBLE")
        d.tick()
        with pytest.raises(Refused, match="ALREADY_STOPPED"):
            tap(d, "stop", j, d.book.jobs[j].n, reason="MONEY_MAY_NOT_GO_BACK")
        with pytest.raises(Refused, match="REASON_NEEDED"):
            tap(d, "close", j, d.book.jobs[j].n)
        tap(d, "close", j, d.book.jobs[j].n, reason="MONEY_MAY_NOT_GO_BACK")

    life("closed", "RELEASE", twice)
    assert seen == set(st.STATES) | set(st.ENDS) and ends == set(st.ENDS)


@pytest.mark.parametrize("state", st.STATES[1:11])
def test_5_repeated_and_late_events_make_no_extra_move(w, state):
    desk, job = at(w, state)
    if state in ("PAYMENT", "INVOICE"):
        run(w, desk)
    n = desk.book.jobs[job].n
    for _ in range(4):
        desk.nudge(job)
        assert desk.take(order()) == job  # the order page sends the same order again
        desk.nudge(job)
        if state not in ("AUDIT", "DOCUMENT", "DELIVERY"):  # these need nobody and go on by themselves
            desk.tick()
            assert desk.book.jobs[job].n == n
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and len(w.invoices) == len(w.live) == 1 and w.count["detection.sync"] == 1
    assert len(mails(w, "payment_page")) == len(mails(w, "report_is_ready")) == 1


def test_5_events_after_an_end_change_nothing(w):
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job)
    size = about_jobs(desk)
    desk.nudge(job)
    desk.cancel(job)
    assert desk.take(order()) == job
    run(w, desk, times=5)
    with pytest.raises(Refused):
        tap(desk, "stop", job, desk.book.jobs[job].n)
    assert about_jobs(desk) == size


def test_8_a_refunded_invoice_reads_issued_again_and_no_second_page_is_made(w):
    desk, job = at(w, "AUDIT")
    pages = w.count["finance.page"]
    w.take_back(w.invoice(desk, job))
    assert w.invoice(desk, job)["status"] == "issued"
    run(w, desk, times=5)
    assert desk.book.jobs[job].state == "REFUNDED" and w.count["finance.page"] == pages and w.live == []


def test_8_money_seen_never_goes_back(w):
    """Finance says once that money was seen, then forgets it: the job does not ask for payment again, and does not
    end unpaid."""
    desk, job = at(w, "PAYMENT")
    inv = w.invoice(desk, job)
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    inv.update(money_seen=True)
    run(w, desk)
    inv.update(money_seen=False, page="ended")
    pages = w.count["finance.page"]
    run(w, desk, minutes=60 * 24, times=20)
    j = desk.book.jobs[job]
    assert w.press(desk, job) == ("ended", None)
    assert j.money_seen and j.state == "PAYMENT" and w.count["finance.page"] == pages
    desk.cancel(job)
    run(w, desk)
    assert desk.book.jobs[job].state == "PAYMENT"
    tap(desk, "stop", job, j.n)
    run(w, desk)
    assert desk.book.jobs[job].state == "REFUND_DUE"


def test_cancelled_but_paid_on_the_open_page(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    desk.cancel(job)
    desk.tick()
    assert desk.book.jobs[job].state == "CLOSING"
    w.pay(w.invoice(desk, job))
    w.connected["shop-1"] = False
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "REFUND_DUE" and w.live == []
    w.take_back(w.invoice(desk, job))
    run(w, desk)
    assert desk.book.jobs[job].state == "REFUNDED"


@pytest.mark.parametrize(
    "change,hold",
    [
        ({"dispute": "open"}, "DISPUTE_OPEN"),
        ({"held": True}, "MONEY_HELD"),
        ({"refunded": "10.00", "taken_back": "part"}, "PART_OF_THE_MONEY"),
        ({"dispute": "lost"}, "MONEY_UNCLEAR"),
    ],
)
@pytest.mark.parametrize("state", ["AUDIT", "DOCUMENT", "RELEASE", "DELIVERY"])
def test_trouble_with_the_money_stops_everything_and_continue_does_not_help(w, state, change, hold):
    desk, job = at(w, state)
    if state == "RELEASE":
        run(w, desk)
        tap(desk, "release", job, desk.book.jobs[job].n, sha256=desk.book.jobs[job].report_sha)
    w.invoice(desk, job).update(change)
    before = {k: v for k, v in w.count.items() if k not in ("ledger.record", "finance.status")}
    for _ in range(3):
        run(w, desk, minutes=60 * 24)
        tap(desk, "continue", job, desk.book.jobs[job].n)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == (state, hold) and w.live == []
    assert {k: v for k, v in w.count.items() if k not in ("ledger.record", "finance.status")} == before
    w.invoice(desk, job).update(dispute="won", held=False, refunded="0.00", taken_back="none")
    w.walk(desk, job)
    assert w.wrong == [] and w.states_of(desk, job) == STRAIGHT


@pytest.mark.parametrize("state", ["ACCESS", "INVOICE", "PAYMENT", "AUDIT", "DOCUMENT", "RELEASE", "DELIVERY"])
@pytest.mark.parametrize("gate", ["allow", "kill"])
def test_10_continue_does_not_replace_a_gate_that_says_no(w, state, gate):
    desk, job = at(w, state)
    if state == "RELEASE":
        run(w, desk)
        tap(desk, "release", job, desk.book.jobs[job].n, sha256=desk.book.jobs[job].report_sha)
    if gate == "allow":
        w.allow["shop-1"] = False
    else:
        w.killed_jobs.add(job)
    reads = ("ledger.record", "finance.status", "compliance.read")
    before = {k: v for k, v in w.count.items() if k not in reads}
    for _ in range(4):
        run(w, desk, minutes=60 * 24 * 6)
        tap(desk, "continue", job, desk.book.jobs[job].n)
    j = desk.book.jobs[job]
    assert (j.state, j.hold) == (state, "NOT_ALLOWED" if gate == "allow" else "KILL_SWITCH")
    assert {k: v for k, v in w.count.items() if k not in reads} == before
    w.allow["shop-1"] = True
    w.killed_jobs.clear()
    desk.nudge(job)
    desk.tick()  # 24 days on hold do not count for a deadline
    assert desk.book.jobs[job].state != "CLOSING"
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and w.wrong == []


@pytest.mark.parametrize(
    "state,product,alert",
    [
        ("INVOICE", "store_audit", "INVOICE_NEEDS_ANDRE"),
        ("AUDIT", "site_audit", "NEEDS_ANDRE"),
        ("DOCUMENT", "site_audit", "NEEDS_ANDRE"),
        ("RELEASE", "store_audit", "REPORT_NEEDS_ANDRE"),
    ],
)
def test_10_a_gate_that_needs_andre_is_waited_for_and_it_stands_in_the_view_every_day(w, state, product, alert):
    desk, job = at(w, state, product)
    run(w, desk, minutes=60 * 24, times=40)
    with pytest.raises(Refused, match="ANOTHER_HOLD"):  # there is no hold: nothing to continue
        tap(desk, "continue", job, desk.book.jobs[job].n)
    for _ in range(5):
        run(w, desk, minutes=60 * 24)
        assert alert in desk.view(job)["waits_for"]
    assert desk.book.jobs[job].state == state and w.live == []
    owed = [r for r in desk.log.records if r["kind"] == "alert" and r["data"]["code"] == alert]
    assert len(owed) == 1  # one record: a day on which nothing changed writes nothing (finding CAP)


def test_10_no_source_line_carries_andres_token_to_another_service():
    """His token is read in one place (founder.py) and compared there. No port, plug or worker line knows a token of
    his, no outside call has a parameter for one, and no file here reads a setting."""
    allowed = {"founder.py", "desk.py", "errors.py", "assemble.py"}
    # the program's start reads the settings and hands his token to the gate and to nothing else; his own routes read
    # it out of a request. The launch files are the same in every service and speak to nobody.
    allowed |= {"config.py", "serve.py", "andre_desk.py"}
    launch = {"startup_profile.py", "dual_stack.py", "graceful_close.py", "launch_guard.py", "http_limits.py"}
    start = (SRC / "serve.py").read_text()
    assert (
        start.count("AUDIT_ANDRE_APPROVAL_TOKEN") == 2 and 'FounderGate.build(s["AUDIT_ANDRE_APPROVAL_TOKEN"]' in start
    )
    assert "net" not in {
        m.module for m in ast.walk(ast.parse((SRC / "andre_desk.py").read_text())) if hasattr(m, "module")
    }
    banned_imports = {"os.environ", "httpx", "requests", "urllib", "http", "socket", "subprocess", "aiohttp"}
    for path in sorted(SRC.glob("*.py")):
        text = path.read_text()
        tree = ast.parse(text)
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        from_ = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        names |= {m.split(".")[0] for m in from_ - {"urllib.parse"}}  # that one only takes an address apart
        if path.name in launch:
            continue
        # net.py speaks to the others, and the net_ files say what; nobody else can
        assert not names & (banned_imports - ({"httpx"} if path.name.startswith("net") else set())), path.name
        assert path.name in launch | {"config.py"} or ("environ" not in text and "getenv" not in text), path.name
        if path.name not in allowed:
            words = {
                getattr(n, "id", None) or getattr(n, "attr", None) or getattr(n, "arg", None) or ""
                for n in ast.walk(tree)
            }
            words |= {
                n.value
                for n in ast.walk(tree)
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and "\n" not in n.value
            }
            assert not [
                x
                for x in words
                if isinstance(x, str)
                and (
                    "approval" in x.lower()
                    or "founder" in x.lower().replace("foundererror", "")
                    and x != "FileNotFoundError"
                )
            ], path.name
    desk = ast.parse((SRC / "desk.py").read_text())
    uses = [ast.unparse(n) for n in ast.walk(desk) if isinstance(n, ast.Call) and "token" in ast.unparse(n)]
    assert {u for u in uses if not u.startswith("secrets.")} <= {"self.founder.verify(token)"} | {
        u for u in uses if "secrets.token_hex" in u
    }


@pytest.mark.parametrize(
    "token,why", [(None, "REQUIRED"), ("", "REQUIRED"), ("wrong", "INVALID"), ("\u00e9", "INVALID")]
)
def test_andres_acts_need_his_token(w, token, why):
    desk, job = at(w, "CONTRACT")
    size = about_jobs(desk)
    for what in ("continue", "stop", "release", "reject"):
        with pytest.raises(FounderRefused, match=why):
            tap(desk, what, job, 1, token=token)
    assert about_jobs(desk) == size


def test_11_old_taps_do_nothing(w):
    desk, job = at(w, "RELEASE")
    j = desk.book.jobs[job]
    first, n = j.report_sha, j.n
    size = about_jobs(desk)
    for move, digest, why in (
        (n - 1, first, "OLD_MOVE"),
        (n + 1, first, "OLD_MOVE"),
        (n, "0" * 64, "ANOTHER"),
        (n, None, "ANOTHER"),
        (True, first, "ACT_FORM"),
    ):
        with pytest.raises(Refused, match=why):
            tap(desk, "release", job, move, sha256=digest)
    assert about_jobs(desk) == size
    tap(desk, "reject", job, n, sha256=first, reason="WRONG_NUMBERS")
    desk.tick()
    j = desk.book.jobs[job]
    assert j.state == "RELEASE" and j.report_sha != first and j.n == n + 3
    with pytest.raises(Refused, match="OLD_MOVE"):
        tap(desk, "release", job, n, sha256=first)
    with pytest.raises(Refused, match="ANOTHER"):
        tap(desk, "release", job, j.n, sha256=first)
    tap(desk, "reject", job, j.n, sha256=j.report_sha)
    desk.tick()
    with pytest.raises(Refused, match="TWICE"):
        tap(desk, "reject", job, j.n, sha256=j.report_sha)
    tap(desk, "stop", job, j.n)
    with pytest.raises(Refused, match="ALREADY_STOPPED"):
        tap(desk, "release", job, j.n, sha256=j.report_sha)
    desk.tick()
    assert desk.book.jobs[job].state == "REFUND_DUE" and w.live == []


def test_11_a_word_that_comes_in_during_a_look_stops_the_next_effect(w):
    desk, job = at(w, "DELIVERY")
    j = desk.book.jobs[job]
    real, taps = w.step, [1]

    def step(name, effect, silent=None):
        if name == "compliance.read" and taps:
            taps.clear()
            tap(desk, "stop", job, j.n)
        return real(name, effect, *([silent] if silent else []))

    w.step = step
    desk.tick()
    assert j.state == "REFUND_DUE" and w.live == [] and mails(w, "report_is_ready") == []


@pytest.mark.parametrize("where", ["contract", "invoice", "result", "access", "allow"])
@pytest.mark.parametrize("product", ["store_audit", "site_audit"])
def test_12_an_answer_about_another_client_stops_the_job(w, where, product):
    state = {"contract": "CONTRACT", "invoice": "PAYMENT", "result": "AUDIT", "access": "ACCESS", "allow": "ACCESS"}[
        where
    ]
    desk, job = at(w, state, product)
    if where == "contract":
        w.accept(desk, job)
        w.docs["shop-1"]["client_id"] = "shop-2"
    elif where == "invoice":
        w.pay(w.invoice(desk, job))
        w.invoice(desk, job)["client_id"] = "shop-2"
    elif where == "result":
        w.site_started.add("shop-1")
        w.scan_client = "shop-2"
    else:
        name = "read" if where == "allow" else {"store_audit": "status", "site_audit": "domain"}[product]
        near = (
            desk.near.compliance
            if where == "allow"
            else getattr(desk.near.audits[product], {"store_audit": "detection", "site_audit": "seo"}[product])
        )
        real = getattr(near, name)
        setattr(near, name, lambda c: {**real(c), "client_id": "shop-2", "connected": True})
    run(w, desk, times=4)
    j = desk.book.jobs[job]
    assert j.state == state and j.hold and j.hold_detail == "WRONG_CLIENT" and w.live == []


@pytest.mark.parametrize(
    "more,why",
    [
        ({"price": "749.99"}, "WRONG_PRICE"),
        ({"price": None}, "WRONG_PRICE"),
        ({"currency": "EUR"}, "WRONG_PRICE"),
        ({"doc_id": "sow_seo_audit"}, "WRONG_DOCUMENT"),
        ({"msa_version": "4.0"}, "WRONG_DOCUMENT"),
        ({"in_force": False}, "NOT_IN_FORCE"),
    ],
)
def test_a_contract_that_is_not_this_order_holds_until_it_fits(w, more, why):
    desk, job = at(w, "CONTRACT")
    w.accept(desk, job, **more)
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("CONTRACT", "CONTRACT_DOES_NOT_FIT", why)
    w.accept(desk, job)
    run(w, desk)
    assert j.state != "CONTRACT" and j.hold != "CONTRACT_DOES_NOT_FIT"


def test_a_sow_of_another_order_is_not_ours(w):
    desk, job = at(w, "CONTRACT")
    w.accept(desk, job, sow_number="AJ-000000000000")
    run(w, desk)
    assert desk.book.jobs[job].state == "CONTRACT" and desk.book.jobs[job].hold is None


@pytest.mark.parametrize("change", [{"total": "749.00"}, {"legal_ref": None}, {"content_sha256": "b" * 64}])
def test_an_invoice_that_is_not_the_order_is_never_put_before_the_client(w, change):
    desk, job = at(w, "INVOICE")
    run(w, desk)
    w.invoice(desk, job).update(status="issued", **change)
    run(w, desk, times=3)
    assert desk.book.jobs[job].hold == "INVOICE_REFUSED" and "finance.page" not in w.count


def test_a_void_invoice_needs_andre_and_then_a_new_draft(w):
    desk, job = at(w, "INVOICE")
    run(w, desk)
    w.invoice(desk, job)["status"] = "void"
    run(w, desk, times=3)
    assert desk.book.jobs[job].hold_detail == "INVOICE_VOID" and len(w.invoices) == 1
    tap(desk, "continue", job, desk.book.jobs[job].n)
    run(w, desk)
    assert len(w.invoices) == 2
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and len(w.invoices) == 2


@pytest.mark.parametrize(
    "state,name,hold",
    [
        ("INVOICE", "finance.draft", "INVOICE_REFUSED"),
        ("PAYMENT", "finance.page", "PAGE_REFUSED"),
        ("AUDIT", "detection.sync", "AUDIT_CANNOT"),
        ("DOCUMENT", "detection.report", "REPORT_REFUSED"),
        ("DELIVERY", "mail.send", "DELIVERY_REFUSED"),
    ],
)
def test_a_refusal_is_not_tried_again_until_andre_says_so(w, state, name, hold):
    desk, job = at(w, state)
    w.faults[name] = ["no REFUSED_THERE"]
    before = w.count.get(name, 0)
    if state == "PAYMENT":  # there the client asks, not the worker
        desk.tick()
        assert w.press(desk, job) == w.press(desk, job) == ("not_now", None)
    run(w, desk, times=6)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == (state, hold, "REFUSED_THERE") and w.count[name] == before + 1
    tap(desk, "continue", job, j.n)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and w.wrong == []


def test_a_silent_provider_alert_after_an_hour_hold_after_a_day_and_on_by_itself(w):
    desk, job = at(w, "INVOICE")
    w.always["finance.draft"] = "silent"
    desk.tick()
    asked = [w.count["finance.draft"]]
    for minutes in (1, 5, 15, 60, 60):
        w.clock.advance(minutes=minutes)
        desk.tick()
        asked.append(w.count["finance.draft"])
    assert asked == [asked[0] + i for i in range(6)]
    assert "PROVIDER_SILENT" in desk.book.jobs[job].alerts and desk.book.jobs[job].hold is None
    run(w, desk, times=25)
    assert desk.book.jobs[job].hold == "PROVIDER_SILENT"
    more = w.count["finance.draft"]
    run(w, desk, times=3)
    assert w.count["finance.draft"] == more + 3 and w.invoices == {}
    w.always.clear()
    w.walk(desk, job)
    assert len(w.invoices) == 1 and w.states_of(desk, job) == STRAIGHT


def test_three_store_reads_in_a_day_then_a_hold(w):
    desk, job = at(w, "AUDIT")
    w.other_sync = True
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert w.count["detection.sync"] == 3 and (j.hold, j.hold_detail) == ("AUDIT_CANNOT", "TOO_MANY_TRIES")
    run(w, desk, minutes=60 * 24, times=3)
    assert w.count["detection.sync"] == 3
    w.other_sync = False
    tap(desk, "continue", job, j.n)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


def test_the_answer_of_an_earlier_try_is_dropped(w):
    desk, job = at(w, "AUDIT", "site_audit")
    w.site_started.add("shop-1")
    w.late_try = 77
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "AUDIT" and desk.book.jobs[job].result_sha is None
    w.late_try = None
    run(w, desk)
    assert desk.book.jobs[job].state != "AUDIT"


def test_a_mail_whose_fate_is_unknown_for_23_hours_is_not_sent_again_by_itself(w):
    desk, job = at(w, "DELIVERY")
    w.always["mail.send"] = "lost"
    for _ in range(30):
        run(w, desk)
    j, sent = desk.book.jobs[job], w.count["mail.send"]
    assert (j.hold, j.hold_detail) == ("DELIVERY_REFUSED", "OUTCOME_UNKNOWN") and len(mails(w, "report_is_ready")) == 1
    w.always.clear()
    run(w, desk, times=5)
    assert w.count["mail.send"] == sent and j.state == "DELIVERY"


@pytest.mark.parametrize("state", ["CONTRACT", "ACCESS", "PAYMENT"])
def test_a_client_who_does_nothing_is_reminded_and_the_job_closes_after_14_days(w, state):
    desk, job = at(w, state)
    run(w, desk, minutes=60 * 24, times=13)
    assert desk.book.jobs[job].state == state
    if state != "PAYMENT":
        assert len(mails(w, "reminder_" + state.lower())) == (2 if state == "CONTRACT" else 3)
    run(w, desk, minutes=60 * 24, times=3)
    assert desk.book.jobs[job].state in ("CLOSING", "CLOSED_UNPAID")


def test_a_bank_payment_on_its_way_is_waited_for(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    w.invoice(desk, job)["page"] = "being_paid"
    run(w, desk, minutes=60 * 24, times=20)
    assert desk.book.jobs[job].state == "PAYMENT" and len(mails(w, "payment_page")) == 1
    w.pay(w.invoice(desk, job))
    run(w, desk)
    assert desk.book.jobs[job].state not in ("PAYMENT", "CLOSING")


def test_an_ended_page_is_replaced_by_one_new_page_when_the_client_asks_and_the_link_stays(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    w.invoice(desk, job)["page"] = "ended"
    run(w, desk, times=3)
    assert w.invoice(desk, job)["pages"] == 1 and len(mails(w, "payment_page")) == 1
    assert w.press(desk, job)[0] == "page" and w.invoice(desk, job)["pages"] == 2


def test_a_dispute_after_delivery_stops_the_deletion(w):
    desk, job = at(w, "DELIVERED")
    w.connected["shop-1"] = False
    w.invoice(desk, job)["dispute"] = "open"
    run(w, desk, minutes=60 * 24 * 40, times=5)
    assert desk.book.jobs[job].state == "DELIVERED" and [k for k in w.kept if k[0] == job]
    w.invoice(desk, job)["dispute"] = "won"
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "DONE" and not [k for k in w.kept if k[0] == job]


def test_money_taken_back_during_delivery_ends_the_link(w):
    desk, job = at(w, "DELIVERY")
    w.always["mail.send"] = "lost"
    run(w, desk)
    assert [door(desk, t) for t in tokens(w)] == ["live"]
    w.take_back(w.invoice(desk, job), "charged_back")
    run(w, desk)
    assert desk.book.jobs[job].state == "CHARGED_BACK" and [door(desk, t) for t in tokens(w)] == ["ended"]


def test_a_closing_job_waits_for_the_void_the_page_and_the_access(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    inv = w.invoice(desk, job)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    good = {"status": "void", "page": "ended"}
    w.always["finance.close"] = "silent"  # nobody says that the open page is closed
    for bad, connected in (
        ({"status": "issued", "page": "none"}, False),  # it never had a page: Finance lets Andre void it
        ({"page": "open"}, False),
        ({"page": "being_paid"}, False),
        ({}, True),
    ):
        inv.update({**good, **bad})
        w.connected["shop-1"] = connected
        run(w, desk, times=2)
        assert desk.book.jobs[job].state == "CLOSING", bad
    assert "ACCESS_IS_TO_BE_REMOVED" in desk.book.jobs[job].alerts
    w.connected["shop-1"] = False
    run(w, desk)
    assert desk.book.jobs[job].state == "CLOSED_UNPAID"


def test_a_refund_is_never_suggested_without_allow(w):
    desk, job = at(w, "RELEASE")
    tap(desk, "stop", job, desk.book.jobs[job].n)
    w.allow["shop-1"] = False
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.state == "REFUND_DUE" and "REFUND_IS_DUE" not in j.alerts and "NOT_ALLOWED" in j.alerts


@pytest.mark.parametrize(
    "bad,why",
    [
        ({"price": "749.00"}, "FIXED_PRICE"),
        ({"product": "other"}, "NOT_SOLD"),
        ({"client_id": "../x"}, "FORM"),
        ({"contact": {"email": "no address"}}, "FORM"),
        ({"contact": {}}, "FORM"),
        ({"extra": 1}, "FORM"),
        ({"price": 750}, "FORM"),
        ({"order_id": "x"}, "FORM"),
        ({"facts": {**FACTS, "x": "y" * 60_000}}, "FORM"),
        ({"facts": {**FACTS, "x": {1}}}, "FORM"),
        ({"facts": {**FACTS, "flags": {}}}, "STATEMENT_MISSING"),
        ({"facts": {**FACTS, "claims": {"health": None}}}, "STATEMENT_MISSING"),
        ({"facts": {k: v for k, v in FACTS.items() if k != "flags"}}, "STATEMENT_MISSING"),
        ({"facts": {**FACTS, "country": None}}, "STATEMENT_MISSING"),
        ({"facts": {"legal_documents": []}}, "FORM"),
        ({"facts": {"sanctions_attestation_id": "x"}}, "FORM"),
    ],
)
def test_1_an_order_that_is_not_valid_is_not_taken(w, bad, why):
    desk = w.desk()
    with pytest.raises(Refused, match=why):
        desk.take({**order(), **bad})
    assert about_jobs(desk) == 0 and w.kept == {}


def test_one_open_job_per_client_and_one_job_per_order(w):
    desk = w.desk()
    job = desk.take(order())
    assert desk.take(order()) == job
    with pytest.raises(Refused, match="ORDER_ID_USED"):
        desk.take(order(facts={**FACTS, "country": "DE"}))
    with pytest.raises(Refused, match="OPEN_JOB"):
        desk.take(order("order-0002"))
    for i in range(19):
        desk.take(order(f"order-1{i:03}", client=f"shop-x{i}"))
    with pytest.raises(Refused, match="TOO_MANY"):
        desk.take(order("order-2000", client="shop-y"))


def test_two_jobs_do_not_mix(w):
    desk = w.desk()
    a, b = desk.take(order()), desk.take(order("order-0002", client="shop-2", product="site_audit"))
    for _ in range(40):
        for job in (a, b):
            w.turn(desk, job, 600)
    for job in (a, b):
        assert w.states_of(desk, job)[:11] == STRAIGHT[:11]
    assert w.wrong == [] and {i["client_id"] for i in w.invoices.values()} == {"shop-1", "shop-2"}


def test_an_error_nobody_expected_in_one_job_does_not_stop_the_other(w):
    desk = w.desk()
    a, b = desk.take(order()), desk.take(order("order-0002", client="shop-2"))
    desk.tick()
    w.accept(desk, a)
    w.accept(desk, b)
    real = desk.near.legal.accepted

    def accepted(client):
        if client == "shop-1":
            raise ZeroDivisionError("text that must stay here")
        return real(client)

    desk.near.legal.accepted = accepted
    w.clock.advance(hours=2)
    desk.tick()
    assert (desk.book.jobs[a].state, desk.book.jobs[b].state) == ("CONTRACT", "CLEARANCE")
    assert not desk.health()["ok"] and desk.health()["errors"] == {a: "ZeroDivisionError"}
    desk.near.legal.accepted = real
    w.clock.advance(hours=2)
    desk.tick()
    assert desk.book.jobs[a].state == "CLEARANCE" and desk.health()["ok"]


def test_two_providers_that_are_silent_in_turn_are_one_silence(w):
    desk, job = at(w, "INVOICE")
    for i in range(30):
        w.always = {"finance.draft" if i % 2 else "compliance.read": "silent"}
        run(w, desk)
    assert [r for r in desk.log.records if r["kind"] == "held" and r["data"]["code"] == "PROVIDER_SILENT"]


def test_legal_without_its_pinned_rules_is_no_answer(w):
    desk, job = at(w, "CONTRACT")
    w.accept(desk, job)
    w.docs["shop-1"]["rules_pinned"] = False
    run(w, desk, times=3)
    assert (desk.book.jobs[job].state, desk.book.jobs[job].silent) == ("CONTRACT", "legal")


@pytest.mark.parametrize("state", ["PAYMENT", "AUDIT", "DOCUMENT", "RELEASE", "DELIVERY"])
def test_a_second_payment_holds_the_job_until_it_is_settled(w, state):
    desk, job = at(w, state)
    if state == "PAYMENT":
        w.pay(w.invoice(desk, job))
    inv = w.invoice(desk, job)
    inv["unapplied"] = "750.00"
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == (state, "PARTLY_TAKEN_BACK", "EXTRA_MONEY_IS_WITH_US") and w.live == []
    inv["unapplied"] = "0.00"
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


def test_a_second_payment_found_after_delivery_keeps_the_job_from_ending(w):
    desk, job = at(w, "DELIVERED")
    inv = w.invoice(desk, job)
    inv["unapplied"] = "750.00"
    w.connected["shop-1"] = False
    run(w, desk, minutes=60 * 24 * 40, times=5)
    assert desk.book.jobs[job].state == "DELIVERED" and "EXTRA_MONEY_IS_WITH_US" in desk.book.jobs[job].alerts
    inv["unapplied"] = "0.00"
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "DONE"


@pytest.mark.parametrize("state", ["AUDIT", "DOCUMENT", "RELEASE", "DELIVERY"])
def test_an_invoice_no_longer_paid_in_full_stops_the_job(w, state):
    desk, job = at(w, state)
    w.invoice(desk, job).update(paid_in_full=False, status="issued")
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == (state, "FINANCE_DOES_NOT_SAY_YES") and w.live == []


@pytest.mark.parametrize("change", ["dispute", "unpaid", "extra", "allow", "kill", "silent"])
def test_what_changes_during_the_look_itself_still_stops_the_link(w, change):
    """Everything is fine when the look begins. It changes while the link's token is being kept."""
    desk, job = at(w, "DELIVERY")
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    real = desk.worker._save

    def save(jb, body):
        if change == "allow":
            w.allow["shop-1"] = False
        elif change == "kill":
            w.killed_jobs.add(job)
        elif change == "silent":
            w.always["finance.status"] = "silent"
        else:
            inv.update(
                {"dispute": {"dispute": "open"}, "unpaid": {"paid_in_full": False}, "extra": {"unapplied": "1.00"}}[
                    change
                ]
            )
        return real(jb, body)

    desk.worker._save = save
    run(w, desk, times=2)
    assert j.state == "DELIVERY" and w.live == [] and w.wrong == [] and mails(w, "report_is_ready") == []
    assert bool(j.hold) is (change != "silent")


def test_all_of_one_payment_back_and_a_second_one_still_here_is_not_refunded(w):
    desk, job = at(w, "RELEASE")
    inv = w.invoice(desk, job)
    w.take_back(inv)
    inv["unapplied"] = "750.00"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    run(w, desk, times=3)
    assert desk.book.jobs[job].state == "REFUND_DUE"
    inv["unapplied"] = "0.00"
    run(w, desk)
    assert desk.book.jobs[job].state == "REFUNDED"


def test_11_a_stop_during_the_look_that_would_release_is_not_lost(w):
    desk, job = at(w, "RELEASE")
    j = desk.book.jobs[job]
    tap(desk, "release", job, j.n, sha256=j.report_sha)
    real = desk.near.compliance.read

    def read(client):
        desk.near.compliance.read = real
        tap(desk, "stop", job, j.n)
        return real(client)

    desk.near.compliance.read = read
    desk.tick()
    assert w.states_of(desk, job)[-2:] == ["RELEASE", "REFUND_DUE"] and w.live == []


@pytest.mark.parametrize("then", ["continue", "stop"])
def test_an_invoice_made_by_a_call_that_later_looked_refused_is_found_again(w, then):
    desk, job = at(w, "INVOICE")
    w.faults["finance.draft"] = ["lost", "no REFUSED_THERE"]
    real = desk.near.finance.find

    def not_there_yet(request_id):  # it is asked before each new try; the first call arrives only after that
        desk.near.finance.find = real
        return {**real(request_id), "found": False}

    desk.near.finance.find = not_there_yet
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.hold_detail == "REFUSED_THERE" and j.invoice is None and len(w.invoices) == 1
    tap(desk, then, job, j.n)
    run(w, desk)
    assert j.invoice == "inv-1" and len(w.invoices) == 1 and j.state == ("INVOICE" if then == "continue" else "CLOSING")
    w.walk(desk, job)
    assert j.state == ("DONE" if then == "continue" else "CLOSED_UNPAID") and w.wrong == []


@pytest.mark.parametrize("value", [False, None, "true"])
def test_a_scan_that_is_not_on_the_ledger_is_never_used(w, value):
    desk, job = at(w, "AUDIT")
    w.scan_on_ledger = value
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail, j.result_sha) == ("AUDIT", "SCAN_NOT_ON_LEDGER", None)


GONE = object()


@pytest.mark.parametrize(
    "says",
    [
        {"deliver_ok": GONE},
        {"deliver_ok": None},
        {"deliver_ok": "true"},
        {"deliver_ok": 1},
        {"state": GONE},
        {"state": "fine"},
        {"state": "gone"},
        {"dispute": "open"},
        {"dispute": "lost"},
        {"held": GONE},
        {"held": True},
        {"money_seen": GONE},
        {"page": "?"},
    ],
)
@pytest.mark.parametrize("state", ["PAYMENT", "DELIVERY"])
def test_only_a_readable_yes_of_finance_is_a_yes(w, state, says):
    """The rest of the answer still says that all is well, ``deliver_ok`` too where it is not the changed field."""
    desk, job = at(w, state)
    inv = w.invoice(desk, job)
    w.pay(inv)
    good = w.finance_says(inv)
    assert good["deliver_ok"] is True
    real = w.finance_says
    w.finance_says = lambda i: {k: v for k, v in {**real(i), **says}.items() if v is not GONE}
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert j.state == state and j.hold == "PROVIDER_SILENT" and w.live == []
    w.finance_says = real
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and w.wrong == []


@pytest.mark.parametrize("state", ["PAYMENT", "DELIVERED", "CLOSING", "REFUND_DUE"])
def test_unclear_money_never_ends_a_job_and_andre_hears_of_it(w, state):
    start = {"CLOSING": "PAYMENT", "REFUND_DUE": "RELEASE"}.get(state, state)
    desk, job = at(w, start)
    if start != state:
        run(w, desk)
        tap(desk, "stop", job, desk.book.jobs[job].n)
        desk.tick()
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    if state == "CLOSING":
        inv.update(status="void", page="ended")
    w.connected["shop-1"] = False
    inv["says"] = {"state": "unclear", "deliver_ok": False}
    run(w, desk, minutes=60 * 24 * 30, times=5)
    assert j.state == state and "MONEY_UNCLEAR" in j.alerts


def test_money_on_its_way_is_waited_for_past_the_deadline(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    w.invoice(desk, job)["says"] = {"state": "on_its_way", "page": "ended"}
    pages = w.count["finance.page"]
    run(w, desk, minutes=60 * 24, times=20)
    assert desk.book.jobs[job].state == "PAYMENT" and w.count["finance.page"] == pages


def test_the_answer_to_the_request_at_compliance_decides_nothing(w):
    """An old request id can repeat an old yes there. Only the read counts."""
    desk, job = at(w, "CLEARANCE")
    desk.near.compliance.request = lambda *a: {"allowed": True, "decision": "ALLOW", "ruling_id": "old"}
    run(w, desk, times=3)
    assert (desk.book.jobs[job].state, desk.book.jobs[job].hold) == ("CLEARANCE", "NOT_ALLOWED")


def test_an_order_that_is_already_billed_is_final_for_this_draft(w):
    desk, job = at(w, "INVOICE")
    w.always["finance.draft"] = "no ORDER_ALREADY_BILLED"
    run(w, desk, minutes=60 * 24, times=5)
    j = desk.book.jobs[job]
    assert w.count["finance.draft"] == 1 and j.hold_detail == "ORDER_ALREADY_BILLED"
    assert len([r for r in desk.log.records if r["kind"] == "alert" and r["data"]["code"] == "INVOICE_REFUSED"]) == 1


@pytest.mark.parametrize(
    "says",
    [{"current": False}, {"seed_pinned": False}, {"ruling_id": None}, {"ruling_id": ""}, {"decision": "REFUSE"}],
)
def test_allow_needs_every_part_of_compliances_answer(w, says):
    desk, job = at(w, "DELIVERY")
    real = desk.near.compliance.read
    desk.near.compliance.read = lambda client: {**real(client), **says}
    run(w, desk, times=3)
    assert (desk.book.jobs[job].state, desk.book.jobs[job].hold) == ("DELIVERY", "NOT_ALLOWED") and w.live == []


def test_12_the_job_itself_checks_whose_result_a_plug_hands_over(w):
    desk, job = at(w, "AUDIT")
    plug = desk.near.audits["store_audit"]
    real = plug.run
    plug.run = lambda *a: replace(real(*a), client_id="shop-2")
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail, j.result_sha) == ("AUDIT", "WRONG_CLIENT", None)


def test_11_a_stop_while_the_store_is_being_read_is_not_lost_by_the_move(w):
    desk, job = at(w, "AUDIT")
    j, plug = desk.book.jobs[job], desk.near.audits["store_audit"]
    real = plug.run

    def run_and_stop(*a):
        plug.run = real
        out = real(*a)
        tap(desk, "stop", job, j.n)
        return out

    plug.run = run_and_stop
    desk.tick()
    assert w.states_of(desk, job)[-2:] == ["AUDIT", "REFUND_DUE"]


def test_11_a_stop_while_the_intent_is_written_stops_the_call(w):
    desk, job = at(w, "INVOICE")
    j, real = desk.book.jobs[job], desk.journal.commit

    def commit(kind, data, still=None):
        real(kind, data, still)
        if kind == "intended":
            desk.journal.commit = real
            tap(desk, "stop", job, j.n)

    desk.journal.commit = commit
    desk.tick()
    assert j.state == "CLOSING" and w.invoices == {} and "finance.draft" not in w.count


def test_the_price_is_here_but_finance_does_not_say_yes(w):
    """For example a refund that is still pending: the job stays in PAYMENT and Andre hears of it."""
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    inv, pages = w.invoice(desk, job), w.count["finance.page"]
    w.pay(inv)
    inv["says"] = {"deliver_ok": False}
    run(w, desk, minutes=60 * 24, times=20)
    j = desk.book.jobs[job]
    assert j.state == "PAYMENT" and "PAYMENT_NOT_COMPLETE" in j.alerts and w.count["finance.page"] == pages
    del inv["says"]
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


def _outside(w):
    """How often anybody outside was asked for something that changes his world."""
    reads = ("ledger.record", "finance.status", "finance.find", "compliance.read", "detection.status", "seo.domain")
    return {k: v for k, v in w.count.items() if k not in reads}


def test_a_stop_takes_hold_at_once_while_finance_is_silent(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    w.always["finance.status"] = "silent"
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert j.hold == "PROVIDER_SILENT"
    tap(desk, "stop", job, j.n)
    assert desk.view(job)["stopped"] is True
    before = _outside(w)
    desk.tick()
    assert j.state == "CLOSING" and desk.view(job)["waits_for"] == ["finance"]
    run(w, desk, minutes=60 * 24, times=5)
    desk.close()
    desk = w.desk()
    desk.tick()
    seen = desk.view(job)
    assert (seen["state"], seen["stopped"], seen["waits_for"]) == ("CLOSING", True, ["finance"])
    assert _outside(w) == before
    w.always.clear()
    w.pay(w.invoice(desk, job))  # he had paid meanwhile
    run(w, desk, times=3)
    assert desk.book.jobs[job].state == "REFUND_DUE" and w.live == []


@pytest.mark.parametrize("state", st.STATES[:10])
def test_a_stop_takes_hold_in_every_state_while_every_neighbour_is_silent(w, state):
    desk, job = at(w, state)
    for name in ("legal.accepted", "compliance.read", "compliance.request", "finance.draft", "finance.page"):
        w.always[name] = "silent"
    for name in ("finance.status", "finance.find", "detection.status", "detection.sync", "orchestrator.scan"):
        w.always[name] = "silent"
    w.always["detection.report"] = w.always["mail.send"] = "silent"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    before = _outside(w)
    run(w, desk, times=5)
    seen = desk.view(job)
    assert seen["state"] == ("CLOSING" if state in st.STATES[:6] else "REFUND_DUE") and seen["stopped"]
    assert _outside(w) == before


def test_a_stop_the_ledger_did_not_answer_still_stops_a_repeated_call(w):
    """The stop is on the disk, not yet on the ledger. The mail that is tried again must not go out before it."""
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["silent"]
    desk.tick()
    j, real = desk.book.jobs[job], desk.near.compliance.read

    def read(client):
        desk.near.compliance.read = real
        w.faults["ledger.record"] = ["silent"]
        with pytest.raises(Unavailable):
            tap(desk, "stop", job, j.n)
        return real(client)

    desk.near.compliance.read = read
    w.clock.advance(hours=1)
    desk.tick()
    assert mails(w, "report_is_ready") == [] and j.state == "REFUND_DUE"


def test_the_view_shows_who_is_waited_for_and_nothing_private(w):
    desk, job = at(w, "INVOICE")
    run(w, desk)
    seen = desk.view(job)
    assert (seen["state"], seen["move"], seen["stopped"], seen["hold"]) == ("INVOICE", 4, False, None)
    assert seen["waits_for"] == ["INVOICE_NEEDS_ANDRE"]
    assert not [p for p in private_texts(w) if p in repr(seen)]
    with pytest.raises(Refused):
        desk.view("aj-none")


def _stopped_after_a_lost_draft(w, faults):
    desk, job = at(w, "INVOICE")
    w.faults["finance.draft"] = list(faults)
    run(w, desk, times=len(faults))
    tap(desk, "stop", job, desk.book.jobs[job].n)
    w.connected["shop-1"] = False
    return desk, job, w.count["finance.draft"]


@pytest.mark.parametrize("faults", [["lost"], ["silent"], ["silent", "no REFUSED_THERE"], ["lost", "no REFUSED_THERE"]])
def test_a_closing_job_asks_whether_an_invoice_exists_and_never_drafts_one(w, faults):
    desk, job, drafts = _stopped_after_a_lost_draft(w, faults)
    made = faults[0] == "lost"
    desk.tick()
    w.clock.advance(minutes=30)
    desk.nudge(job)
    desk.tick()
    assert desk.book.jobs[job].state == "CLOSING"  # a "no" is not believed at once: the call may still be on its way
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert w.count["finance.draft"] == drafts and len(w.invoices) == made
    assert j.state == ("CLOSING" if made else "CLOSED_UNPAID") and j.invoice == ("inv-1" if made else None)
    if made:
        w.invoices["inv-1"]["status"] = "void"
        run(w, desk)
        assert j.state == "CLOSED_UNPAID"


@pytest.mark.parametrize("says", ["no NOT_BUILT", "silent", {"found": None}, {"found": True}, {"request_id": "x"}])
def test_without_an_answer_whether_an_invoice_exists_the_job_holds_and_andre_hears(w, says):
    desk, job, drafts = _stopped_after_a_lost_draft(w, ["silent"])
    if isinstance(says, str):
        w.always["finance.find"] = says
    else:
        real = desk.near.finance.find
        desk.near.finance.find = lambda rid: {**real(rid), **says}
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert j.state == "CLOSING" and j.hold and w.count["finance.draft"] == drafts
    assert "INVOICE_NOT_KNOWN" in j.alerts and "INVOICE_NOT_KNOWN" in desk.view(job)["waits_for"] + list(j.alerts)


RIGHT = "right.person@example.com"


def test_a_corrected_address_before_anything_was_sent(w):
    desk, job = at(w, "CONTRACT")
    correct(desk, job, 1, RIGHT, "CLIENT_CALLED")
    size = about_jobs(desk)
    correct(desk, job, 1, RIGHT, "CLIENT_CALLED", number=1)  # the same tap once more
    with pytest.raises(Refused, match="SAME_ADDRESS"):
        correct(desk, job, 1, RIGHT, "CLIENT_CALLED")
    assert about_jobs(desk) == size and desk.view(job)["address_corrected"] == 1
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and {b["to"] for b in w.sent.values()} == {RIGHT}
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert RIGHT not in text and "CLIENT_CALLED" in text


@pytest.mark.parametrize("restart", [False, True])
def test_a_refused_address_is_corrected_and_the_report_goes_out_once_to_the_right_one(w, restart):
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["no ADDRESS_REFUSED"]
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.hold == "DELIVERY_REFUSED"
    old = j.link.token_sha256
    correct(desk, job, j.n, RIGHT, "TYPING_ERROR")
    if restart:
        desk.close()
        desk = w.desk()
    desk.tick()
    (mail,) = mails(w, "report_is_ready")
    assert (
        desk.book.jobs[job].state == "DELIVERED"
        and mail["to"] == RIGHT
        and desk.book.jobs[job].link.token_sha256 != old
    )
    assert door(desk, mail["token"]) == "live" and desk.book.jobs[job].links == 2 and w.wrong == []


def test_a_report_that_went_to_a_wrong_address_gets_a_new_link_after_all_gates(w):
    desk, job = at(w, "DELIVERED")
    (first,) = mails(w, "report_is_ready")
    w.allow["shop-1"] = False
    n = desk.book.jobs[job].n
    correct(desk, job, n, RIGHT, "TYPING_ERROR")
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert door(desk, first["token"]) == "ended" and j.links == 1  # ended at once, although ALLOW is gone
    assert (j.state, j.hold) == ("DELIVERY", "NOT_ALLOWED")
    w.allow["shop-1"] = True
    run(w, desk)
    second = mails(w, "report_is_ready")[1]
    assert j.state == "DELIVERED" and second["to"] == RIGHT and door(desk, second["token"]) == "live"
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT[:11] + ["DELIVERY", "DELIVERED", "DONE"] and w.wrong == []


@pytest.mark.parametrize("built", [True, False])
def test_a_page_that_went_to_a_wrong_address_is_replaced_before_the_right_one_gets_a_mail(w, built):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    assert w.press(desk, job)[0] == "page"
    correct(desk, job, desk.book.jobs[job].n, RIGHT, "TYPING_ERROR")
    if not built:
        w.always["finance.replace"] = "no NO_SUCH_CALL"
    run(w, desk, times=3)
    j, sent = desk.book.jobs[job], mails(w, "payment_page")
    assert "ADDRESS_NEEDS_NEW_PAGE" in j.alerts
    if built:
        assert [b["to"] for b in sent][1:] == [RIGHT] and w.invoice(desk, job)["pages"] == 2
        assert sent[0]["token"] != sent[1]["token"] and w.count["finance.replace"] == 1
    else:
        assert len(sent) == 1 and (j.hold, j.hold_detail) == ("PAGE_REFUSED", "NO_SUCH_CALL")


def test_what_a_correction_of_the_address_refuses(w):
    desk, job = at(w, "ACCESS")
    n, size = desk.book.jobs[job].n, about_jobs(desk)
    for token, move, email, reason, why in (
        ("wrong", n, RIGHT, "TYPING_ERROR", "INVALID"),
        (ANDRE, n - 1, RIGHT, "TYPING_ERROR", "OLD_MOVE"),
        (ANDRE, n, "nobody", "TYPING_ERROR", "ADDRESS_FORM"),
        (ANDRE, n, RIGHT, "his private words", "ACT_FORM"),
    ):
        with pytest.raises((Refused, FounderRefused), match=why):
            correct(desk, job, move, email, reason, token=token)
    assert about_jobs(desk) == size
    tap(desk, "stop", job, n)
    with pytest.raises(Refused, match="STOPPED"):
        correct(desk, job, n, RIGHT, "TYPING_ERROR")
    desk.tick()
    with pytest.raises(Refused, match="THIS_STATE"):
        correct(desk, job, desk.book.jobs[job].n, RIGHT, "TYPING_ERROR")


def test_a_correction_after_delivery_beside_a_new_order_of_the_same_client(w):
    desk, job = at(w, "DELIVERED")
    other = desk.take(order("order-0002"))
    correct(desk, job, desk.book.jobs[job].n, RIGHT, "TYPING_ERROR")
    with pytest.raises(Refused, match="OPEN_JOB"):
        desk.take(order("order-0003"))
    desk.tick()
    assert desk.book.jobs[job].state == "DELIVERED" and mails(w, "report_is_ready")[-1]["to"] == RIGHT
    w.walk(desk, other, to="DELIVERED")
    assert w.wrong == [] and len(w.live) == 3
