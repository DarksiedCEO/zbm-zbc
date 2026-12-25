"""The real clients of detection-py and orchestrator-go against their answers (tests/store_programs.py)."""

import json
from datetime import timedelta

import httpx
import pytest
from net_detection import NO, SILENT, WAIT, HttpDetection
from net_orchestrator import HttpOrchestrator
from plugs import StoreAudit
from ports import SCAN_SETUP, SCAN_SILENT, No, NotYet, Silent
from standins import World, order, page, tap
from store_programs import KEY, KID, OPERATOR, REASONS, DetectionProgram, OrchestratorProgram
from test_03_walks import STRAIGHT, mails
from ways_out import WAITS

SHOP = "shop.1-a"


def clients(d, o=None):
    detection = HttpDetection("http://detection.example", KID, KEY, d.transport())
    return detection, HttpOrchestrator(
        "https://orchestrator.example", OPERATOR, (o or OrchestratorProgram(d)).transport()
    )


@pytest.fixture
def d():
    out = DetectionProgram()
    out.stores[SHOP] = None
    return out


def test_a_store_is_read_scanned_and_shown(d):
    plug = StoreAudit(*clients(d))
    assert plug.check_access(SHOP) and not plug.access_gone(SHOP) and plug.access_gone("shop-9")
    r = plug.run(SHOP, "aj-1", 7)
    assert (r.client_id, r.try_no, r.source) == (SHOP, 7, {"scan_id": "scan-1", "snapshot_id": "snap-1"})
    assert r.data.endswith(b"\n") and json.loads(r.data)["scan_id"] == "scan-1"  # the exact bytes
    assert plug.document(SHOP, r.data) == b"<!doctype html><p>report</p>"
    assert d.seen[0] == ("GET", "/stores/shop.1-a/status")


def test_every_reason_of_detection_has_one_meaning():
    assert set(REASONS) == set(WAIT) | NO | SILENT
    assert len(REASONS) == len(WAIT) + len(NO) + len(SILENT)


@pytest.mark.parametrize("reason", REASONS)
@pytest.mark.parametrize("which", ["sync", "scan"])
def test_a_reason_means_the_same_from_both_programs(d, reason, which):
    detection, orchestrator = clients(d)
    d.stores[SHOP] = "snap-0"
    d.reason = reason
    with pytest.raises((No, NotYet, Silent)) as e:
        (detection.sync if which == "sync" else orchestrator.scan)(SHOP)
    kind = NotYet if reason in WAIT else No if reason in NO else Silent
    assert type(e.value) is kind and e.value.code == reason
    if kind is NotYet:
        assert timedelta(minutes=2) <= e.value.wait <= timedelta(hours=6)


def test_only_no_connection_means_no_connection(d):
    plug = StoreAudit(*clients(d))
    d.reason = "STORE_CONFIG_INVALID"
    for ask in (plug.check_access, plug.access_gone):
        with pytest.raises(Silent) as e:
            ask(SHOP)
        assert e.value.code == "STORE_CONFIG_INVALID"


def test_a_scan_that_runs_for_somebody_else_is_waited_for(d):
    o = OrchestratorProgram(d)
    o.busy = True
    with pytest.raises(NotYet) as e:
        clients(d, o)[1].scan(SHOP)
    assert (e.value.code, e.value.alert) == ("SCAN_IN_PROGRESS", False)


@pytest.mark.parametrize(
    "more, kind, why",
    [
        ({"client_id": "shop-2"}, No, "WRONG_CLIENT"),
        ({"store_snapshot_id": "snap-9"}, Silent, "ANOTHER_SNAPSHOT"),
        ({"store_snapshot_id": None}, Silent, "UNREADABLE"),
        ({"ledger_verify": {"valid": False}}, No, "SCAN_NOT_ON_LEDGER"),
        ({"ledger_verify": {"valid": "true"}}, No, "SCAN_NOT_ON_LEDGER"),
        ({"ledger_verify": None}, No, "SCAN_NOT_ON_LEDGER"),
        ({"non_live_data_source": True}, No, "NOT_A_STORES_DATA"),
        ({"tenant_defaulted": True}, No, "NOT_A_STORES_DATA"),
    ],
)
def test_a_scan_that_is_not_ours_is_not_used(d, more, kind, why):
    o = OrchestratorProgram(d)
    o.more = more
    with pytest.raises(kind) as e:
        StoreAudit(*clients(d, o)).run(SHOP, "aj-1", 0)
    assert e.value.code == why


def answers(status, **kw):
    return httpx.MockTransport(lambda req: httpx.Response(status, **kw))


@pytest.mark.parametrize(
    "status, why",
    [
        (401, "DETECTION_ANSWERS_401"),
        (403, "DETECTION_ANSWERS_403"),
        (503, "NO_ANSWER"),
        (500, "NO_ANSWER"),
        (302, "NO_ANSWER"),
        (404, "DETECTION_ANSWERS_404"),
    ],
)
@pytest.mark.parametrize(
    "body", [b"", b"[]", b'{"detail": "words"}', b'{"detail": {"reason": 5}}', b'{"detail": {"reason": "a b"}}']
)
def test_an_answer_without_a_reason_is_never_a_no(status, why, body):
    d = HttpDetection("http://detection.example", KID, KEY, answers(status, content=body))
    for ask in (d.status, d.sync, lambda c: d.report(c, b"{}")):
        with pytest.raises(Silent) as e:
            ask(SHOP)
        assert e.value.code == why


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_a_wrong_setting_whatever_word_stands_in_it(status):
    said = answers(status, json={"detail": {"reason": "STORE_CURRENCY_UNSUPPORTED"}})
    with pytest.raises(Silent, match=f"DETECTION_ANSWERS_{status}"):
        HttpDetection("http://detection.example", KID, KEY, said).sync(SHOP)


def test_an_unknown_reason_is_not_a_no():
    d = HttpDetection("http://detection.example", KID, KEY, answers(409, json={"detail": {"reason": "NEW_CODE"}}))
    with pytest.raises(Silent, match="NEW_CODE"):
        d.sync(SHOP)


@pytest.mark.parametrize(
    "status, kind, why",
    [
        (400, No, "SCAN_REFUSED"),
        (422, No, "SCAN_REFUSED"),
        (401, Silent, "ORCHESTRATOR_ANSWERS_401"),
        (403, Silent, "ORCHESTRATOR_ANSWERS_403"),
        (429, Silent, "ORCHESTRATOR_ANSWERS_429"),
        (502, Silent, "NO_ANSWER"),
    ],
)
def test_the_orchestrators_other_answers(status, kind, why):
    o = HttpOrchestrator("https://orchestrator.example", OPERATOR, answers(status, json={"error": "words"}))
    with pytest.raises(kind) as e:
        o.scan(SHOP)
    assert e.value.code == why


def test_the_fixture_shop_is_no_client():
    said = {"error": "fixture scans are disabled", "reason": "FIXTURE_SCAN_DISABLED"}
    with pytest.raises(No, match="FIXTURE_SCAN_DISABLED"):
        HttpOrchestrator("https://orchestrator.example", OPERATOR, answers(403, json=said)).scan("fixture-pool")


@pytest.mark.parametrize("reason", ["REPORT_REFUSED", "RESULT_HASH_MISMATCH", "RESULT_NOT_READABLE"])
def test_a_refused_report_is_a_no_and_a_changed_page_is_no_answer(reason):
    d = HttpDetection("http://detection.example", KID, KEY, answers(422, json={"detail": {"reason": reason}}))
    with pytest.raises(No, match=reason):
        d.report(SHOP, b"{}")
    d = HttpDetection(
        "http://d.example", KID, KEY, answers(200, content=b"page", headers={"X-Report-SHA256": "0" * 64})
    )
    with pytest.raises(Silent, match="UNREADABLE"):
        d.report(SHOP, b"{}")


def test_a_result_that_is_too_large_is_a_no_and_not_an_outage(monkeypatch):
    monkeypatch.setattr("net_orchestrator.RESULT_MAX", 10)
    with pytest.raises(No, match="RESULT_TOO_LARGE"):
        HttpOrchestrator("https://o.example", OPERATOR, answers(200, content=b"x" * 11)).scan(SHOP)
    d = HttpDetection("http://d.example", KID, KEY, answers(413, content=b""))
    with pytest.raises(No, match="RESULT_TOO_LARGE"):
        d.report(SHOP, b"{}")


@pytest.mark.parametrize("kid, key", [("", KEY), (KID, ""), (KID, "AB" * 32), (KID, "5a" * 31), ("a\nb", KEY)])
def test_a_wrong_key_refuses_the_start_without_showing_it(kid, key):
    with pytest.raises(ValueError) as e:
        HttpDetection("http://detection.example", kid, key)
    assert not key or key not in str(e.value)
    assert KEY not in repr(vars(HttpDetection("http://detection.example", KID, KEY)))


class StoreWorld(World):
    """The whole job on the two real clients."""

    def __init__(self, folder):
        super().__init__(folder)
        self.detection = DetectionProgram(lambda raw: page("report"))
        self.orchestrator = OrchestratorProgram(self.detection)

    def desk(self):
        out = super().desk()
        out.near.audits["store_audit"] = StoreAudit(*clients(self.detection, self.orchestrator))
        self.detection.stores.setdefault("shop-1", None)
        return out


def test_the_whole_job_over_the_real_clients(tmp_path):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="DELIVERED")
    assert (
        w.states_of(desk, job) == STRAIGHT[: len(w.states_of(desk, job))] and desk.book.jobs[job].state == "DELIVERED"
    )
    assert (w.detection.syncs, w.orchestrator.scans) == (1, 1)


@pytest.mark.parametrize(
    "reason, most", [("STORE_BUDGET_EXHAUSTED", 5), ("STORE_READS_DISABLED", 25), ("AUDIT_CHECKS_OFF", 25)]
)
def test_a_wait_asks_seldom_is_no_hold_and_goes_on_by_itself(tmp_path, reason, most):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="AUDIT")
    w.detection.reason, w.detection.seen = reason, []
    for _ in range(3 * 24):
        w.clock.advance(minutes=20)
        desk.tick()
    j = desk.book.jobs[job]
    asked = [s for s in w.detection.seen if s[1] == "/stores/sync"]
    assert (j.state, j.hold) == ("AUDIT", None) and 3 < len(asked) <= most
    assert desk.view(job)["waits_for"] == [reason] and reason in j.alerts
    w.detection.reason = None
    w.clock.advance(hours=7)
    w.walk(desk, job, to="DELIVERED")
    assert desk.book.jobs[job].state == "DELIVERED" and w.orchestrator.scans == 1


def test_a_read_that_runs_already_is_waited_for_without_a_word_to_andre(tmp_path):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="AUDIT")
    w.detection.reason = "STORE_SYNC_IN_PROGRESS"
    for _ in range(5):  # within the hour; what comes after it: test_30
        desk.tick()
        w.clock.advance(minutes=11)
    j = desk.book.jobs[job]
    assert (j.state, j.hold) == ("AUDIT", None) and not j.alerts.get("STORE_SYNC_IN_PROGRESS")


def test_a_trouble_of_the_store_that_stays_is_asked_again_and_the_order_goes_on_by_itself(tmp_path):
    """It held after three reads until Andre said ``continue`` (red team, BLK-2). Nobody refused anything: his shop, or
    detection, gave no answer. So it is asked for as long as that lasts, at most hourly, and Andre hears which one."""
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="AUDIT")
    w.detection.reason, w.detection.seen = "STORE_UNAVAILABLE", []
    for _ in range(20):
        w.clock.advance(minutes=61)
        desk.tick()
    asked = [s for s in w.detection.seen if s[1] == "/stores/sync"]
    j = desk.book.jobs[job]
    assert 15 <= len(asked) <= 20 and j.silent == "detection" and "PROVIDER_SILENT" in j.alerts and j.hold is None
    w.detection.reason = None
    w.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED" and w.orchestrator.scans == 1


def test_every_wait_has_a_way_out():
    assert {*WAIT, "SCAN_IN_PROGRESS"} <= set(WAITS)


def test_audits_that_were_begun_and_interrupted_are_counted(tmp_path):
    w = World(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order(product="site_audit"))
    w.walk(desk, job, to="AUDIT")
    asked = []

    def interrupted(request_id, client):
        asked.append(request_id)
        return {"client_id": client, "audit_id": "site-1", "status": "interrupted"}

    desk.near.audits["site_audit"].seo.audit = interrupted
    for _ in range(12):
        desk.tick()
        w.clock.advance(minutes=61)
    assert desk.book.jobs[job].hold_detail == "TOO_MANY_TRIES" and len(set(asked)) == len(asked) == 3


# ---- big stores: measured before the invoice, read in steps
def at_access(tmp_path):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="ACCESS")
    return w, desk, job


def test_a_store_that_cannot_be_read_ends_before_the_invoice_and_the_client_is_told_once(tmp_path):
    w, desk, job = at_access(tmp_path)
    w.detection.size = {"readable": "no", "orders_in_window": 1001, "reason": "MORE_ORDERS_THAN_LIMIT"}
    w.faults["mail.send"] = ["lost"]
    w.walk(desk, job, to="CLOSING")
    del w.detection.stores["shop-1"]  # the client's access is given back
    w.walk(desk, job)
    j = desk.book.jobs[job]
    assert j.state == "CLOSED_UNPAID" and w.invoices == {} and "STORE_CANNOT_BE_READ" in j.alerts
    assert len(mails(w, "store_cannot_be_audited")) == 1


@pytest.mark.parametrize("how", ["unknown", "silent", "refused", "nonsense", "no number"])
def test_no_invoice_before_the_word_yes(tmp_path, how):
    w, desk, job = at_access(tmp_path)
    d = w.detection
    if how in ("silent", "refused"):
        d.reason = {"silent": "STORE_UNAVAILABLE", "refused": "STORE_AUTH_REFUSED"}[how]
    else:
        d.size = {"unknown": {"readable": "unknown", "reason": "COUNT_NOT_EXACT"}, "nonsense": {"readable": True}}.get(
            how, {"orders_in_window": None}
        )
    for _ in range(12):
        desk.tick()
        w.clock.advance(minutes=30)
    asked = sum(p == "/stores/measure" for _, p in d.seen)
    assert desk.book.jobs[job].state == "ACCESS" and w.invoices == {} and 1 <= asked <= 8
    d.reason, d.size = None, {}
    w.clock.advance(hours=7)
    w.walk(desk, job, to="DELIVERED")
    assert desk.book.jobs[job].state == "DELIVERED"


def test_a_big_store_is_read_in_steps_two_minutes_apart_and_no_step_is_a_try(tmp_path):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="AUDIT")
    w.detection.reason, w.detection.seen = "STORE_READ_NOT_FINISHED", []
    for _ in range(40):
        desk.tick()
        w.clock.advance(minutes=1)
    j = desk.book.jobs[job]
    steps = len(w.detection.seen)
    assert (j.state, j.hold) == ("AUDIT", None) and 18 <= steps <= 21 and "STORE_READ_NOT_FINISHED" not in j.alerts
    w.detection.reason = None
    for _ in range(3):
        desk.tick()
        w.clock.advance(minutes=1)
    assert desk.book.jobs[job].result_sha and w.orchestrator.scans == 1


def test_a_read_that_never_ends_comes_to_andre(tmp_path, monkeypatch):
    monkeypatch.setattr("worker.WAITS_A_DAY", 20)
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="AUDIT")
    w.detection.reason, w.detection.seen = "STORE_READ_NOT_FINISHED", []
    for _ in range(60):
        desk.tick()
        w.clock.advance(minutes=2)
    assert desk.book.jobs[job].hold_detail == "TOO_MANY_TRIES" and len(w.detection.seen) == 20


# ---- what measure says, and who hears of it
def measured(w, desk, **size):
    w.detection.size = size
    desk.tick()


@pytest.mark.parametrize(
    "reason, orders",
    [
        ("MORE_ORDERS_THAN_LIMIT", 1001),
        ("MORE_POINTS_THAN_LIMIT", 900),
        ("MORE_TIME_THAN_LIMIT", 900),
        ("STORE_QUERY_TOO_COSTLY", None),
        ("STORE_CURRENCY_UNSUPPORTED", None),
    ],
)
def test_a_no_about_the_store_itself_ends_the_order_also_without_a_number(tmp_path, reason, orders):
    w, desk, job = at_access(tmp_path)
    measured(w, desk, readable="no", reason=reason, orders_in_window=orders)
    j = desk.book.jobs[job]
    assert j.state in ("CLOSING", "CLOSED_UNPAID") and desk.worker.why_not(j) == reason and w.invoices == {}
    assert len(mails(w, "store_cannot_be_audited")) == 1


def test_a_yes_without_a_number_is_no_yes(tmp_path):
    w, desk, job = at_access(tmp_path)
    measured(w, desk, readable="yes", orders_in_window=None)
    assert desk.book.jobs[job].state == "ACCESS" and desk.book.jobs[job].silent == "audit"


@pytest.mark.parametrize("right", ["STORE_SCOPE_MISSING", "PAYMENT_METHODS_REFUSED"])
@pytest.mark.parametrize("readable", ["no", "unknown"])
def test_a_missing_right_waits_for_the_client_who_is_reminded_and_goes_on_when_it_is_there(tmp_path, readable, right):
    w, desk, job = at_access(tmp_path)
    measured(w, desk, readable=readable, reason=right, orders_in_window=None)
    j = desk.book.jobs[job]
    assert j.state == "ACCESS" and right in j.alerts and w.invoices == {}
    for _ in range(4 * 24):
        w.clock.advance(hours=1)
        desk.tick()
    assert desk.view(job)["waits_for"] == [right] and len(mails(w, "reminder_access")) == 2
    w.detection.size = {}
    w.clock.advance(hours=7)
    desk.tick()
    assert j.state != "ACCESS" and mails(w, "store_cannot_be_audited") == []


def test_a_key_of_another_shop_is_our_matter_and_the_client_hears_nothing(tmp_path):
    w, desk, job = at_access(tmp_path)
    measured(w, desk, readable="no", reason="STORE_SHOP_MISMATCH", orders_in_window=None)
    for _ in range(20 * 4):
        w.clock.advance(hours=6)
        desk.tick()
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("ACCESS", "STORE_SHOP_MISMATCH")
    assert mails(w, "store_cannot_be_audited") == mails(w, "reminder_access") == []


@pytest.mark.parametrize("reason", ["COUNT_NOT_EXACT", "COMPLIANCE_NOT_ACTIVATED", "STORE_AUTH_REFUSED", "A_NEW_WORD"])
def test_the_reason_of_an_unknown_stands_in_the_view_and_in_the_alert(tmp_path, reason):
    w, desk, job = at_access(tmp_path)
    measured(w, desk, readable="unknown", reason=reason, orders_in_window=None)
    assert desk.view(job)["waits_for"] == [reason] and reason in desk.book.jobs[job].alerts


@pytest.mark.parametrize("where", ["status", "measure", "checks off", "no word about the checks"])
def test_our_own_missing_setup_is_never_the_clients_fault(tmp_path, where):
    """No reminder, no "connect your store", and his fourteen days do not run."""
    w, desk, job = at_access(tmp_path)
    if where == "status":
        del w.detection.stores["shop-1"]
        w.detection.because = "CONNECTIONS_NOT_CONFIGURED"
    elif where == "measure":
        w.detection.size = {"readable": "unknown", "reason": "NOT_CONNECTED", "because": "CONNECTIONS_NOT_CONFIGURED"}
    elif where == "checks off":
        w.detection.size = {"readable": "no", "reason": "AUDIT_CHECKS_OFF", "orders_in_window": None}
    else:
        w.detection.size = {"checks": None}  # a yes of an older detection
    word = "AUDIT_CHECKS_OFF" if "checks" in where else "CONNECTIONS_NOT_CONFIGURED"
    for _ in range(16 * 24 * 3):
        desk.tick()
        w.clock.advance(minutes=20)
    j = desk.book.jobs[job]
    assert j.state == "ACCESS" and mails(w, "reminder_access") == []
    assert sum(r["kind"] == "held" for r in desk.log.records) <= 2  # one hold that stands, not one an hour
    desk.tick()
    w.clock.advance(minutes=5)
    desk.nudge(job)  # a look before the hour is over changes nothing
    desk.tick()
    assert j.hold == "ACCESS_REFUSED"
    assert word in (j.hold_detail, *desk.view(job)["waits_for"])
    w.detection.stores["shop-1"], w.detection.because, w.detection.size = None, None, {}
    w.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED"


def test_a_client_who_is_not_registered_is_reminded_as_before(tmp_path):
    w, desk, job = at_access(tmp_path)
    del w.detection.stores["shop-1"]
    w.detection.because = "CLIENT_NOT_REGISTERED"
    for _ in range(4 * 4):
        desk.tick()
        w.clock.advance(hours=6)
    assert desk.book.jobs[job].hold is None and len(mails(w, "reminder_access")) == 2


def test_our_missing_setup_is_no_sign_that_the_access_is_given_back(d):
    plug = StoreAudit(*clients(d))
    d.because = "CONNECTIONS_NOT_CONFIGURED"
    with pytest.raises(Silent, match="CONNECTIONS_NOT_CONFIGURED"):
        plug.access_gone("shop-9")
    with pytest.raises(NotYet, match="CONNECTIONS_NOT_CONFIGURED"):
        clients(d)[0].sync("shop-9")


CHECKS = ["discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"]


@pytest.mark.parametrize("on", [None, ",".join(CHECKS), [], CHECKS[:2], CHECKS[1:], CHECKS[::2], [*CHECKS[:2], 5], {}])
def test_a_yes_that_does_not_name_every_check_of_the_audit_is_no_yes(d, on):
    d.size = {"checks": on}
    with pytest.raises(NotYet, match="AUDIT_CHECKS_OFF"):
        StoreAudit(*clients(d)).measure(SHOP)
    d.size = {"checks": ["another", *reversed(CHECKS)]}
    assert StoreAudit(*clients(d)).measure(SHOP)["readable"] == "yes"


# ---- a yes ages: measured again right before the invoice is asked for
def held_before_the_invoice(tmp_path):
    """Measured yes, and then Legal is silent for a day before the draft."""
    w, desk, job = at_access(tmp_path)
    look, legal = desk.near.legal.accepted, []

    def later(client):
        legal.append(1)
        if len(legal) <= 6:
            raise Silent()
        return look(client)

    desk.near.legal.accepted = later
    desk.tick()
    assert desk.book.jobs[job].state == "INVOICE" and w.invoices == {}
    return w, desk, job


def asked(w):
    return sum(p == "/stores/measure" for _, p in w.detection.seen)


def test_a_fresh_yes_is_not_asked_again_and_an_old_one_is(tmp_path):
    w, desk, job = at_access(tmp_path)
    desk.tick()
    assert len(w.invoices) == 1 and asked(w) == 1
    w, desk, job = held_before_the_invoice(tmp_path / "2")
    for _ in range(30):
        w.clock.advance(hours=1)
        desk.tick()
    assert len(w.invoices) == 1 and asked(w) == 2


@pytest.mark.parametrize(
    "size, state, mail",
    [
        (
            {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001},
            "CLOSED_UNPAID",
            "store_cannot_be_audited",
        ),
        ({"readable": "no", "reason": "PAYMENT_METHODS_REFUSED"}, "INVOICE", "reminder_access"),
        ({"readable": "no", "reason": "AUDIT_CHECKS_OFF", "orders_in_window": None}, "INVOICE", None),
        ({"readable": "unknown", "reason": "COUNT_NOT_EXACT"}, "INVOICE", None),
    ],
)
def test_a_store_that_grew_meanwhile_gets_no_invoice(tmp_path, size, state, mail):
    w, desk, job = held_before_the_invoice(tmp_path)
    w.detection.size = size
    for _ in range(40):
        w.clock.advance(hours=1)
        desk.tick()
        if desk.book.jobs[job].state == "CLOSING":
            w.detection.stores.pop("shop-1", None)
    assert w.invoices == {} and desk.book.jobs[job].state == state
    assert {b["kind"] for b in w.sent.values() if b["kind"] in ("store_cannot_be_audited", "reminder_access")} == (
        {mail} if mail else set()
    )
    if state == "INVOICE":
        w.detection.size = {}
        w.clock.advance(hours=7)
        desk.tick()
        assert len(w.invoices) == 1


def test_a_draft_that_is_on_its_way_is_not_held_up_by_the_store(tmp_path):
    w, desk, job = at_access(tmp_path)
    w.faults["finance.draft"] = ["lost"]
    desk.tick()
    assert len(w.invoices) == 1 and desk.book.jobs[job].invoice is None
    w.detection.size = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001}
    w.clock.advance(hours=1)
    desk.tick()
    assert desk.book.jobs[job].invoice == "inv-1" and asked(w) == 1


@pytest.mark.parametrize("fault", ["STORE_UNAVAILABLE", None])
def test_a_question_about_the_store_is_never_taken_for_a_draft(tmp_path, fault):
    """Its key stands beside the draft's. An unanswered one must not keep a stopped order open, and an answered one must
    not give the draft another request id."""
    w, desk, job = held_before_the_invoice(tmp_path)
    w.detection.reason = fault
    for _ in range(14):
        w.clock.advance(hours=1)
        desk.tick()
    j = desk.book.jobs[job]
    assert any(k.startswith("INVOICE:0:measure") for k in j.calls)
    if fault:
        tap(desk, "stop", job, j.n)
        desk.tick()
        assert "INVOICE_NOT_KNOWN" not in j.alerts and w.count.get("finance.find", 0) == 0
    else:
        assert list(w.by_request) == [f"{job}:invoice:0"]


# ---- the dry run: would a scan run through? Asked before every new invoice
SILENCES = sorted(SCAN_SILENT)


def setup_wrong(w, word):
    """Each fault as it would come: at the door of the orchestrator, or as its own word."""
    o = w.orchestrator
    if word == "ORCHESTRATOR_REFUSED":
        o.token = "another"
    elif word == "ORCHESTRATOR_NOT_BY_THE_EDGE":
        o.by_the_edge = False
    elif word == "DRY_RUN_OFF":
        o.dry_run_on = False
    else:
        o.wrong = [word]


def setup_right(w):
    o = w.orchestrator
    o.token, o.by_the_edge, o.dry_run_on, o.wrong = OPERATOR, True, True, []


@pytest.mark.parametrize("word", sorted(SCAN_SETUP))
def test_no_invoice_while_a_scan_could_not_run(tmp_path, word):
    """Wrong signing key, wrong ledger token, not through the edge ...: found before the money. It is our fault: Andre
    hears its name once, the client nothing, and his fourteen days do not run."""
    w, desk, job = at_access(tmp_path)
    setup_wrong(w, word)
    for _ in range(16 * 24):
        desk.tick()
        w.clock.advance(hours=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail, w.invoices) == ("INVOICE", "INVOICE_REFUSED", word, {})
    told = [r["data"]["code"] for r in desk.log.records if r["kind"] == "alert"]
    assert told.count(word) == 1 and "INVOICE_REFUSED" not in told
    desk.nudge(job)
    desk.tick()
    ways = desk.view(job)["ways_out"]
    assert ways["INVOICE_REFUSED"] == ways[word] == {"needs": WAITS[word].needs, "looks_again": WAITS[word].again}
    held = [r["data"]["detail"] for r in desk.log.records if r["kind"] == "held"]
    assert held.count(word) == 1 and held[-1] == word
    assert [b["kind"] for b in w.sent.values() if b["kind"] != "for_andre"] == []
    setup_right(w)
    w.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED" and w.orchestrator.scans == 1


def test_andre_hears_all_that_is_wrong_at_once_and_a_new_fault_by_its_own_name(tmp_path):
    w, desk, job = at_access(tmp_path)
    w.orchestrator.wrong = ["LEDGER_SILENT", "LEDGER_REFUSED", "DETECTION_REFUSED"]
    desk.tick()
    j = desk.book.jobs[job]
    assert {"LEDGER_REFUSED", "DETECTION_REFUSED"} <= set(j.alerts) and j.hold_detail == "LEDGER_REFUSED"
    w.orchestrator.wrong = ["DETECTION_ROUTE_REFUSED"]
    w.clock.advance(hours=2)
    desk.tick()
    assert "DETECTION_ROUTE_REFUSED" in j.alerts and w.invoices == {}


@pytest.mark.parametrize("word", SILENCES)
def test_a_neighbour_that_gives_the_scanner_no_answer_is_a_silence_with_its_name(tmp_path, word):
    w, desk, job = at_access(tmp_path)
    w.orchestrator.wrong = [word]
    desk.tick()
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.silent, w.invoices) == ("INVOICE", None, SCAN_SILENT[word], {})
    w.clock.advance(minutes=2)
    w.orchestrator.wrong = []
    desk.tick()
    assert len(w.invoices) == 1


def test_the_dry_run_is_asked_before_each_new_invoice_and_never_from_memory(tmp_path):
    w, desk, job = held_before_the_invoice(tmp_path)
    assert w.orchestrator.dry_runs == 0
    w.orchestrator.wrong = ["DETECTION_REFUSED"]
    for _ in range(9):
        w.clock.advance(hours=1)
        desk.tick()
    asked_before = w.orchestrator.dry_runs
    assert asked_before >= 2 and w.invoices == {} and asked(w) == 1  # the store is not asked for nothing
    w.orchestrator.wrong = []
    w.clock.advance(hours=1)
    desk.tick()
    assert len(w.invoices) == 1 and w.orchestrator.dry_runs == asked_before + 1 and asked(w) == 2
    w.orchestrator.wrong = ["DETECTION_REFUSED"]  # there is an invoice now: the button asks, and gives no page
    w.walk(desk, job, to="AUDIT", turns=8)
    assert desk.book.jobs[job].state == "PAYMENT" and w.count.get("finance.page", 0) == 0
    w.orchestrator.wrong = []
    w.walk(desk, job, to="AUDIT")
    assert desk.book.jobs[job].state == "AUDIT" and len(w.invoices) == 1


@pytest.mark.parametrize(
    "status, body, why",
    [
        (200, {"ready": True, "wrong": ["LEDGER_REFUSED"]}, "UNREADABLE"),
        (200, {"ready": False, "wrong": []}, "UNREADABLE"),
        (200, {"ready": 1, "wrong": []}, "UNREADABLE"),
        (200, {"ready": True}, "UNREADABLE"),
        (200, {"ready": False, "wrong": ["A_NEW_WORD"]}, "UNREADABLE"),
        (200, {"ready": False, "wrong": [["LEDGER_REFUSED"]]}, "UNREADABLE"),
        (200, [], "UNREADABLE"),
        (400, {}, "ORCHESTRATOR_ANSWERS_400"),
        (429, {}, "ORCHESTRATOR_ANSWERS_429"),
        (502, {}, "NO_ANSWER"),
        (302, {}, "NO_ANSWER"),
    ],
)
def test_only_a_clear_answer_of_the_dry_run_counts(status, body, why):
    o = HttpOrchestrator("https://orchestrator.example", OPERATOR, answers(status, json=body))
    with pytest.raises(Silent) as e:
        o.dry_run()
    assert e.value.code == why


def test_an_orchestrator_from_before_the_dry_run_is_no_yes():
    o = HttpOrchestrator("https://orchestrator.example", OPERATOR, answers(404, content=b"404 page not found\n"))
    assert o.dry_run() == ["DRY_RUN_OFF"]
    host = answers(404, json={"code": 404, "message": "Application not found"})  # in front of one that starts anew
    with pytest.raises(Silent, match="ORCHESTRATOR_ANSWERS_404"):
        HttpOrchestrator("https://orchestrator.example", OPERATOR, host).dry_run()
