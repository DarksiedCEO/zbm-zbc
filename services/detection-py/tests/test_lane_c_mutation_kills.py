"""Lane C re-check: tests that kill the mutation survivors of Lane M's run 48277620260 (head a813576), Dec 9 2026.

Each test names the MUT-C entry it kills (docs/rr/mutation-lane-c.md on claude/rr-mutation-2-20261209 and
/home/claude/briefs/recheck-findings.md). Tests drive the real entrypoints where they can: ``POST
/revenue-recovery/recheck`` on the detection-py app, ``RecheckService.run`` over the real ``HttpLedger`` and the
ledger-rust stand-in (tests/_ledger_standin.py), or the ledger codec (``rr_recheck_ledger``) as a reader of ledger
entries. Two in-process doubles keep the bulk tests fast: ``ListLedger`` follows the same event and entries contract as
the stand-in without HTTP, and ``ReentrantLedger`` (no ``read_events``, like the tests' memory ledger) runs a second
request inside a write to make an in-flight overlap deterministic.

Equivalent mutants (no test can kill them; reasons in the tests marked ``equivalent``):
- MUT-C-06 NumberText ``min_length`` 1 -> 0: PLAIN_DECIMAL_PATTERN needs at least one digit, so "" is refused anyway.
- MUT-C-23 SUMMARY_MAX 280 -> 279: a text that fully matches ``_RESULT_SUMMARY`` is at most 276 characters, and a
  real time encodes in at most 12 base-36 digits (270 at most), so the length test never decides.

Fake data only: example ids, no person, no real store. No network beyond the stand-in on 127.0.0.1."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
import rr_recheck
import rr_recheck_ledger as rl
from _ledger_standin import StandinLedger
from _recheck_fx import (
    BEFORE_ORDERS,
    CLIENT,
    OTHER_CLIENT,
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
    revenue,
    snapshot,
)
from _store_fakes import MemoryLedger as _StoreMemoryLedger
from conftest import TEST_SERVICE_TOKEN
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerConflict, LedgerNotRecorded, payload_sha256

PATH = "/revenue-recovery/recheck"
FIXED = BEFORE_ORDERS + [RECOVERED_CART, POST_COMPLETED]
PAYLOAD_SHA = "9" * 64


# ------------------------------------------------------------------ doubles and helpers
class MemoryLedger(_StoreMemoryLedger):
    """The tests' memory ledger with department=rr_recheck.DEPARTMENT, as api.py builds the re-check's real client
    (``ledger_from_env(department=rr_recheck.DEPARTMENT)``). Where the shared fake reads back (``read_events``, added
    by Lane B), its entries then carry the re-check's department; here it cannot read and nothing changes
    (integration-5 finding X1)."""

    def __init__(self, fail_types: tuple = (), department: str = rr_recheck.DEPARTMENT) -> None:
        # integration-7: integration-6 (94168ed) passes department=rr_recheck.DEPARTMENT at each call site; Lane C
        # (a69f86b) makes it this class's default. Both kept: same department either way.
        super().__init__(fail_types, department)


class ListLedger:
    """ledger-rust's event and entries contract in process (as tests/_ledger_standin.py, without HTTP): the same
    event id with the same content is accepted again, with other content it is LedgerConflict; ``read_events`` gives
    entries with seq > after_seq, in seq order, of department rr_recheck. ``calls`` logs every write (event id, new)
    and ``reads`` every read's limit."""

    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.calls: list[tuple[str, bool]] = []
        self.reads: list[int] = []

    def record(self, event_id: str, event_type: str, subject_id: str, payload: dict, summary: str) -> None:
        body = {"event_id": event_id, "event_type": event_type, "subject_id": subject_id,
                "payload_sha256": payload_sha256(payload), "summary": summary}
        have = next((e for e in self.entries if e["event_id"] == event_id), None)
        self.calls.append((event_id, have is None))
        if have is None:
            self.append(body)
        elif any(have[k] != body[k] for k in body):
            raise LedgerConflict("the ledger holds this event id with other content")

    def append(self, body: dict) -> None:
        """Store one rr_recheck event as the next seq (what another process's write leaves on the ledger)."""
        self.entries.append({"kind": "event", "seq": len(self.entries), "department": rr_recheck.DEPARTMENT,
                             "actor": "detection_py", **body})

    def read_events(self, after_seq: int | None, limit: int) -> list[dict]:
        self.reads.append(limit)
        start = 0 if after_seq is None else after_seq + 1
        return [dict(e) for e in self.entries[start:start + limit]]


class ReentrantLedger(MemoryLedger):
    """The tests' memory ledger (no ``read_events``: the service learns its own writes in the order written) with a
    one-shot hook that runs inside the write of one event type, before the event is stored: another request of the
    same process overlapping this one."""

    def __init__(self) -> None:
        super().__init__(department=rr_recheck.DEPARTMENT)
        self.during: dict[str, Callable[[], None]] = {}

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        hook = self.during.pop(event_type, None)
        if hook is not None:
            hook()
        super().record(event_id, event_type, subject_id, payload, summary)


class HookLedger(HttpLedger):
    """The HttpLedger api.py builds, over the stand-in, with one-shot hooks: ``after_read`` (latency between a read
    and the next write), ``before`` / ``after`` keyed by event id (another process writes first / right after), and
    event types whose writes fail as not recorded (``down``)."""

    def __init__(self, ledger: StandinLedger) -> None:
        super().__init__(ledger.url, Secret(open(ledger.token_file).read()), department=rr_recheck.DEPARTMENT)
        self.after_read: Callable[[], None] | None = None
        self.before: dict[str, Callable[[], None]] = {}
        self.after: dict[str, Callable[[], None]] = {}
        self.down: tuple[str, ...] = ()

    def read_events(self, after_seq: int | None, limit: int) -> list:
        page = super().read_events(after_seq, limit)
        if self.after_read is not None:
            hook, self.after_read = self.after_read, None
            hook()
        return page

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        if event_type in self.down:
            raise LedgerNotRecorded("down")
        hook = self.before.pop(event_id, None)
        if hook is not None:
            hook()
        super().record(event_id, event_type, subject_id, payload, summary)
        hook = self.after.pop(event_id, None)
        if hook is not None:
            hook()


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


@pytest.fixture()
def client():
    return TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})


def process(ledger: StandinLedger) -> rr_recheck.RecheckService:
    """One process memory over the stand-in (a new one is a restart)."""
    return rr_recheck.RecheckService(ledger=HookLedger(ledger))


def raw(ledger: StandinLedger) -> HttpLedger:
    """Another process's plain ledger client (writes what that process would write)."""
    return HttpLedger(ledger.url, Secret(open(ledger.token_file).read()), department=rr_recheck.DEPARTMENT)


def run(svc: rr_recheck.RecheckService, body: dict) -> tuple:
    """(status, result status or refusal reason, result or None, replayed) as the route would answer."""
    try:
        result, replayed = svc.run(rr_recheck.RecheckRequest.model_validate(body))
    except rr_recheck.RecheckError as e:
        return e.http_status, e.reason, None, None
    return 200, result["status"], result, replayed


def body_at(sid: str, taken: str, orders: list, **over: object) -> dict:
    f = finding_json()
    return request(f, fix(f, **over), snapshot(sid, taken, orders))


def s1_body() -> dict:
    return body_at("snap-s1", S1_TAKEN, FIXED)


def s2_body() -> dict:
    return body_at("snap-s2", S2_TAKEN, FIXED + [UNRECOVERED_CART])


def key40(body: dict) -> str:
    return rr_recheck.recheck_key(rr_recheck.RecheckRequest.model_validate(body))[:40]


def hexkey(tag: str, n: int, width: int) -> str:
    return rl.sha([tag, n])[:width]


def result_entry(seq: int, n: int, *, client: str, fix_key: str | None = None, fix_content: str | None = None,
                 snap_content: str | None = None, sid: str | None = None, status: str = "fixed",
                 event_type: str = rl.EVENT_RESULT) -> dict:
    """A well-formed rr_recheck result entry (as ``GET /ledger/entries`` gives it), unique by ``n``."""
    facts = rl.Facts(hexkey("key", n, 40), "rrf1-" + "0" * 40, client, fix_key or hexkey("fk", n, 16),
                     fix_content or hexkey("fc", n, 32), snap_content or hexkey("sc", n, 32), hexkey("rq", n, 32),
                     datetime(2026, 4, 10, 12, tzinfo=timezone.utc), None, sid or f"snap-bulk-{n}")
    return {"kind": "event", "seq": seq, "department": "rr_recheck", "event_type": event_type,
            "event_id": rl.result_event_id(facts.key40), "subject_id": facts.subject_id,
            "payload_sha256": PAYLOAD_SHA, "summary": rl.result_summary(facts, status, "-", "-")}


def present_entry(seq: int, n: int) -> dict:
    """A ``not_fixed`` (P) result entry: a record a supersession can follow."""
    facts = rl.Facts(hexkey("key", n, 40), "rrf1-" + "0" * 40, "c" * 16, hexkey("fk", n, 16), hexkey("fc", n, 32),
                     hexkey("sc", n, 32), hexkey("rq", n, 32), datetime(2026, 5, 15, 12, tzinfo=timezone.utc),
                     datetime(2026, 5, 1, 20, tzinfo=timezone.utc), f"snap-p-{n}")
    return {"kind": "event", "seq": seq, "department": "rr_recheck", "event_type": rl.EVENT_RESULT,
            "event_id": rl.result_event_id(facts.key40), "subject_id": facts.subject_id,
            "payload_sha256": PAYLOAD_SHA, "summary": rl.result_summary(facts, "not_fixed", "P", "-")}


def supersede_entry(seq: int, n: int, version: int, summary: str, *, payload: str = PAYLOAD_SHA) -> dict:
    return {"kind": "event", "seq": seq, "department": "rr_recheck", "event_type": rl.EVENT_SUPERSEDED,
            "event_id": rl.version_event_id(hexkey("key", n, 40), version), "subject_id": "rrf1-" + "0" * 40,
            "payload_sha256": payload, "summary": summary}


def void_pair(first_seq: int) -> list[dict]:
    """Two result entries racing on one fix key with other content (the second is void) and its void marker."""
    a = result_entry(first_seq, 9001, client="c" * 16, fix_key="f" * 16, fix_content="1" * 32, sid="snap-v1")
    b = result_entry(first_seq + 1, 9002, client="c" * 16, fix_key="f" * 16, fix_content="2" * 32, sid="snap-v2")
    marker = {"kind": "event", "seq": first_seq + 2, "department": "rr_recheck", "event_type": rl.EVENT_VOIDED,
              "event_id": rl.void_event_id(hexkey("key", 9002, 40)), "subject_id": "rrf1-" + "0" * 40,
              "payload_sha256": PAYLOAD_SHA, "summary": rl.void_summary("fix", "snap-v2")}
    return [a, b, marker]


def ledger_body(entry: dict) -> dict:
    return {k: entry[k] for k in ("event_id", "event_type", "subject_id", "payload_sha256", "summary")}


# ------------------------------------------------------------------ limit edges (request models)
def test_plan_steps_32_is_taken_and_33_is_refused_at_the_route(client, monkeypatch):
    monkeypatch.setattr(api, "RECHECK",
                        rr_recheck.RecheckService(ledger=MemoryLedger(department=rr_recheck.DEPARTMENT)))
    steps = [f"Step {i}: check the recovery e-mail setting." for i in range(rr_recheck.MAX_PLAN_STEPS + 1)]
    at_cap = body_at("snap-s1", S1_TAKEN, FIXED, plan_steps=steps[:32])
    over = body_at("snap-s1", S1_TAKEN, FIXED, plan_steps=steps)
    assert len(at_cap["fix"]["plan_steps"]) == 32 and len(over["fix"]["plan_steps"]) == 33
    assert client.post(PATH, json=over).status_code == 422
    assert client.post(PATH, json=at_cap).status_code == 200


def test_plan_step_chars_500_is_taken_and_501_is_refused():
    ok = body_at("snap-s1", S1_TAKEN, FIXED, plan_steps=["x" * 500])
    rr_recheck.RecheckRequest.model_validate(ok)
    with pytest.raises(ValidationError):
        rr_recheck.RecheckRequest.model_validate(body_at("snap-s1", S1_TAKEN, FIXED, plan_steps=["x" * 501]))


def _orders(n: int) -> list[dict]:
    return [order(f"ord-{9000 + i}", "2026-04-01T08:00:00Z", "completed", price="10.00") for i in range(n)]


def test_mut_c_01_snapshot_orders_500_is_taken_and_501_is_refused():
    rr_recheck.RecheckRequest.model_validate(body_at("snap-big", S1_TAKEN, _orders(500)))
    with pytest.raises(ValidationError):
        rr_recheck.RecheckRequest.model_validate(body_at("snap-big", S1_TAKEN, _orders(501)))


def _rows(n: int) -> list[dict]:
    return [{"segment": "web", "date": "2026-01-05", "revenue_cents": 1, "orders": 1, "complete": True}] * n


def test_mut_c_02_daily_rows_8000_is_taken_and_8001_is_refused():
    base = revenue()
    rr_recheck.RevenueInput.model_validate({**base, "daily": _rows(8000)})
    with pytest.raises(ValidationError):
        rr_recheck.RevenueInput.model_validate({**base, "daily": _rows(8001)})


def _other_fixes(n: int) -> list[dict]:
    return [{"fix_id": f"fix-other-{i}", "verify_status": "VERIFIED", "fixed_on": "2026-02-01", "segments": ["retail"]}
            for i in range(n)]


def test_mut_c_03_other_fixes_63_is_taken_and_64_is_refused():
    """RR-P2 takes 64 fixes; this fix is one of them, so a request may carry 63 others."""
    base = revenue()
    rr_recheck.RevenueInput.model_validate({**base, "other_fixes": _other_fixes(63)})
    with pytest.raises(ValidationError):
        rr_recheck.RevenueInput.model_validate({**base, "other_fixes": _other_fixes(64)})


def test_numbers_segments_and_promotions_caps():
    num = [{"name": f"factor_{i}", "low": "1", "high": "2"} for i in range(33)]
    rr_recheck.PricingInput.model_validate({**PRICING, "business_numbers": num[:32]})
    with pytest.raises(ValidationError):
        rr_recheck.PricingInput.model_validate({**PRICING, "business_numbers": num})
    segs = [f"seg-{i}" for i in range(17)]
    rr_recheck.RevenueInput.model_validate({**revenue(), "segments": segs[:16]})
    with pytest.raises(ValidationError):
        rr_recheck.RevenueInput.model_validate({**revenue(), "segments": segs})
    promos = [{"promo_id": f"p-{i}", "start": "2026-02-01", "end": "2026-02-02", "segments": ["web"]}
              for i in range(rr_recheck.MAX_PROMOTIONS + 1)]
    rr_recheck.RevenueInput.model_validate({**revenue(), "promotions": promos[:-1]})
    with pytest.raises(ValidationError):
        rr_recheck.RevenueInput.model_validate({**revenue(), "promotions": promos})


@pytest.mark.parametrize("text,ok", [("0", True), ("12345678.1234", True), ("", False), ("123456789", False)])
def test_mut_c_06_equivalent_number_text_needs_a_digit_whatever_min_length_says(text, ok):
    """MUT-C-06 is EQUIVALENT: PLAIN_DECIMAL_PATTERN refuses "" by itself (this test passes with the mutant)."""
    row = {"name": "factor_a", "low": text, "high": "1"}
    if ok:
        rr_recheck.NumberRange.model_validate(row)
    else:
        with pytest.raises(ValidationError):
            rr_recheck.NumberRange.model_validate(row)


def test_mut_c_07_a_parsed_request_cannot_be_changed_after_its_ids_are_taken():
    """Every id and hash is computed from the parsed request; a model that could be changed afterwards could be filed
    under one content and evaluated as another."""
    req = rr_recheck.RecheckRequest.model_validate(s1_body())
    with pytest.raises(ValidationError):
        req.client_id = OTHER_CLIENT
    with pytest.raises(ValidationError):
        req.fix.applied_at = datetime(2026, 4, 9, tzinfo=timezone.utc)
    with pytest.raises(ValidationError):
        req.snapshot.snapshot_id = "snap-other"


def test_mut_c_08_an_order_placed_at_the_snapshot_instant_is_in_the_snapshot(client, monkeypatch):
    monkeypatch.setattr(api, "RECHECK",
                        rr_recheck.RecheckService(ledger=MemoryLedger(department=rr_recheck.DEPARTMENT)))
    edge = {**POST_COMPLETED, "order_id": "ord-2003", "placed_at": S1_TAKEN}
    r = client.post(PATH, json=body_at("snap-s1", S1_TAKEN, FIXED + [edge]))
    assert r.status_code == 200, r.text
    assert r.json()["snapshot"]["orders"] == len(FIXED) + 1
    late = {**edge, "placed_at": "2026-04-10T12:00:01Z"}
    assert client.post(PATH, json=body_at("snap-s9", S1_TAKEN, FIXED + [late])).status_code == 422


def _one_segment() -> dict:
    rv = revenue()
    return {**rv, "segments": ["web"], "daily": [d for d in rv["daily"] if d["segment"] == "web"]}


def test_mut_c_09_and_12_a_single_segment_store_is_taken_and_modeled_says_why_no_figure(client, monkeypatch):
    """A store with one segment has no same-dates control: RR-P2 leaves the unit unmeasured, and MODELED says so
    with the unit's status and reason (never a figure, never a missing entry)."""
    monkeypatch.setattr(api, "RECHECK",
                        rr_recheck.RecheckService(ledger=MemoryLedger(department=rr_recheck.DEPARTMENT)))
    r = client.post(PATH, json={**body_at("snap-s2", S2_TAKEN, FIXED), "revenue": _one_segment()})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "fixed"
    mod = out["recovered"]["MODELED"]
    assert mod["figure"] is None and mod["reason"] == "unmeasured:no_same_season_control"
    assert mod["unit_id"].startswith("rru1-")
    assert out["recovered"]["UNKNOWN"]["classes"] == ["OBSERVED", "ESTIMATED", "MODELED"]


def test_mut_c_10_a_changed_price_under_one_snapshot_id_is_other_content(client, monkeypatch):
    """Prices are Decimal in the parsed request; they must count in the request and snapshot hashes."""
    mem = MemoryLedger(department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))
    body = s1_body()
    assert client.post(PATH, json=body).status_code == 200
    repriced = copy.deepcopy(body)
    repriced["snapshot"]["orders"][0]["line_items"][0]["unit_price_usd"] = "49.00"
    r = client.post(PATH, json=repriced)
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "RECHECK_KEY_CONFLICT"
    a = rr_recheck.RecheckRequest.model_validate(body)
    b = rr_recheck.RecheckRequest.model_validate(repriced)
    assert rr_recheck.snapshot_sha256(a.snapshot) != rr_recheck.snapshot_sha256(b.snapshot)
    assert len(mem.events) == 1


def test_mut_c_11_a_snapshot_on_day_29_reads_at_the_slot_of_day_28(client, monkeypatch):
    """Applied on the 28th after noon, snapshot on the 29th at noon: the monitor's slot is the 28th at noon, before
    the fix was live, so the fix is not due yet."""
    monkeypatch.setattr(api, "RECHECK",
                        rr_recheck.RecheckService(ledger=MemoryLedger(department=rr_recheck.DEPARTMENT)))
    cart = {**RECOVERED_CART, "placed_at": "2026-03-28T20:00:00Z"}
    body = body_at("snap-d29", "2026-03-29T12:00:00Z", FIXED[:3] + [cart], applied_at="2026-03-28T13:00:00Z")
    out = client.post(PATH, json=body).json()
    assert (out["status"], out["reason"]) == ("inconclusive", "fix_not_due_at_snapshot")
    assert out["redetection"]["method"] is None


def test_mut_c_13_evaluate_returns_the_result_document():
    req = rr_recheck.RecheckRequest.model_validate(s1_body())
    out = rr_recheck.evaluate(req)
    assert isinstance(out, dict) and (out["status"], out["reason"]) == ("fixed", "leak_absent_flow_exercised")
    assert out == rr_recheck.evaluate(req, ())


def test_mut_c_14_the_result_says_a_person_applied_the_fix(client, monkeypatch):
    monkeypatch.setattr(api, "RECHECK",
                        rr_recheck.RecheckService(ledger=MemoryLedger(department=rr_recheck.DEPARTMENT)))
    out = client.post(PATH, json=s1_body()).json()
    assert out["fix"]["applied_by_human"] is True and out["fix"]["mode"] == "dry_run"


# ------------------------------------------------------------------ capacity and paging
def test_mut_c_04_05_the_default_client_cap_is_ten_thousand_records():
    """9,999 of this client's re-checks on the ledger: the default service takes one more, then refuses."""
    led = ListLedger()
    mine = rl.sha(["client", CLIENT])[:16]
    for n in range(9_999):
        led.append(ledger_body(result_entry(n, n, client=mine)))
    svc = rr_recheck.RecheckService(ledger=led)
    assert svc.max_records_per_client == 10_000
    assert run(svc, s1_body())[:2] == (200, "fixed")
    assert run(svc, s2_body())[:2] == (503, "RECHECK_STORE_FULL")
    assert run(svc, s1_body())[3] is True                           # a replay is never refused by the cap


def test_mut_c_31_each_result_counts_once_toward_its_clients_cap(client, monkeypatch):
    mem = MemoryLedger(department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem, max_records_per_client=2))
    assert client.post(PATH, json=s1_body()).status_code == 200
    assert client.post(PATH, json=s2_body()).status_code == 200
    r = client.post(PATH, json=body_at("snap-s3", "2026-05-20T12:00:00Z", FIXED))
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "RECHECK_STORE_FULL"


def test_the_global_cap_refuses_new_rechecks_of_every_client():
    led = ListLedger()
    for n in range(3):
        led.append(ledger_body(result_entry(n, n, client="a" * 16)))
    svc = rr_recheck.RecheckService(ledger=led, max_records=4)
    assert run(svc, s1_body())[0] == 200
    assert run(svc, s2_body())[:2] == (503, "RECHECK_STORE_FULL")


def test_mut_c_15_a_department_under_one_page_is_read_in_one_request():
    """READ_PAGE is ledger-rust's default page (1,000): 999 entries are one read, a read-back is one more."""
    led = ListLedger()
    for n in range(999):
        led.append(ledger_body(result_entry(n, n, client="a" * 16)))
    assert run(rr_recheck.RecheckService(ledger=led), s1_body())[:2] == (200, "fixed")
    assert led.reads == [1000, 1000]


def test_a_department_of_exactly_one_page_reads_the_next_empty_page():
    led = ListLedger()
    for n in range(1000):
        led.append(ledger_body(result_entry(n, n, client="a" * 16)))
    svc = rr_recheck.RecheckService(ledger=led)
    assert run(svc, s1_body())[0] == 200
    assert len(svc._index.records) == 1001 and len(led.reads) == 3


# ------------------------------------------------------------------ in-flight snapshot id conflicts
def _snap_z(fix_id: str, extra: bool) -> dict:
    orders = FIXED + ([order("ord-3500", "2026-04-08T09:00:00Z", "abandoned_cart", price="41.00")] if extra else [])
    return body_at("snap-z", S1_TAKEN, orders, fix_id=fix_id)


def test_mut_c_16_a_snapshot_id_in_flight_with_other_content_is_409():
    led = ReentrantLedger()
    svc = rr_recheck.RecheckService(ledger=led)
    out: dict = {}
    led.during[rr_recheck.EVENT_TYPE] = lambda: out.setdefault("b", run(svc, _snap_z("fix-cart-flow-2", True)))
    assert run(svc, _snap_z("fix-cart-flow-1", False))[:2] == (200, "fixed")
    assert out["b"][:2] == (409, "SNAPSHOT_ID_CONFLICT")
    assert len(led.events) == 1 and svc._reserved == {}


def test_mut_c_16_a_snapshot_id_in_flight_with_the_same_content_is_taken():
    led = ReentrantLedger()
    svc = rr_recheck.RecheckService(ledger=led)
    out: dict = {}
    led.during[rr_recheck.EVENT_TYPE] = lambda: out.setdefault("b", run(svc, _snap_z("fix-cart-flow-2", False)))
    assert run(svc, _snap_z("fix-cart-flow-1", False))[:2] == (200, "fixed")
    assert out["b"][:2] == (200, "fixed")
    assert len(led.events) == 2 and svc._reserved == {}


def test_the_same_pair_in_flight_is_409_in_progress():
    led = ReentrantLedger()
    svc = rr_recheck.RecheckService(ledger=led)
    out: dict = {}
    led.during[rr_recheck.EVENT_TYPE] = lambda: out.setdefault("b", run(svc, s2_body()))
    assert run(svc, s1_body())[:2] == (200, "fixed")
    assert out["b"][:2] == (409, "RECHECK_IN_PROGRESS")
    assert run(svc, s2_body())[:2] == (200, "recurred")             # released: the pair runs again


# ------------------------------------------------------------------ conflicts on write and read-back
def test_mut_c_17_a_write_conflict_reads_the_ledger_and_replays_the_other_process_result(led):
    """P2 reads an empty ledger; P1 then records S1 (fixed) and S2 (recurred after S1). P2, with no history, computes
    S2 as not_fixed: its write is a 409. It must read the ledger again and answer P1's result as the replay."""
    p1, p2 = process(led), process(led)
    seen: list = []
    p2.ledger.after_read = lambda: seen.extend([run(p1, s1_body()), run(p1, s2_body())])
    status, what, result, replayed = run(p2, s2_body())
    assert [r[:2] for r in seen] == [(200, "fixed"), (200, "recurred")]
    assert (status, what, replayed) == (200, "recurred", True)
    assert result == seen[1][2]
    assert 409 in [c["code"] for c in led.calls] and len(led.events(rl.EVENT_RESULT)) == 2


def test_a_write_conflict_with_another_request_under_the_key_is_a_key_conflict(led):
    p1, p2 = process(led), process(led)
    other = s2_body()
    other["pricing"] = PRICING
    p2.ledger.after_read = lambda: run(p1, other)
    assert run(p2, s2_body())[:2] == (409, "RECHECK_KEY_CONFLICT")


def test_mut_c_18_a_result_superseded_before_it_is_read_back_is_still_this_requests_result(led):
    """P2 records S2 (not_fixed); before P2 reads it back, P1 records an earlier fixed S1 and supersedes S2 (v2).
    P2's read-back finds its own original (version 1) and answers it; a replay answers the current version."""
    p1, p2 = process(led), process(led)
    s2 = s2_body()
    p2.ledger.after[rl.result_event_id(key40(s2))] = lambda: run(p1, s1_body())
    status, what, result, replayed = run(p2, s2)
    assert (status, what, replayed) == (200, "not_fixed", False)
    assert [e["summary"].split()[1] for e in led.events(rl.EVENT_SUPERSEDED)] == ["recurred"]
    again = run(p2, s2)
    assert (again[0], again[1], again[3]) == (200, "recurred", True)
    assert again[2]["supersession"]["version"] == 2


def test_mut_c_19_a_failed_supersession_after_a_new_result_does_not_refuse_it(client, monkeypatch):
    """S2 (not_fixed) then S1 (fixed, earlier, recorded later): S1 is recorded, so its answer stands even when the
    supersession of S2 cannot be recorded; S2's replay then needs it (503), and once the ledger takes it, recurred."""
    mem = MemoryLedger(fail_types=(rl.EVENT_SUPERSEDED,), department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))
    assert client.post(PATH, json=s2_body()).json()["status"] == "not_fixed"
    r = client.post(PATH, json=s1_body())
    assert r.status_code == 200 and r.json()["status"] == "fixed" and r.headers["Idempotent-Replay"] == "false"
    r = client.post(PATH, json=s2_body())
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "LEDGER_UNAVAILABLE"
    mem.fail_types = ()
    r = client.post(PATH, json=s2_body())
    assert r.status_code == 200 and r.json()["status"] == "recurred"
    assert r.json()["supersession"]["version"] == 2


def test_mut_c_20_an_entry_that_contradicts_the_index_on_read_back_is_503(client, monkeypatch):
    """Fault injection: the path is reachable only when the index refuses an entry this process just wrote (with a
    ledger client that cannot read). The refusal is 503 LEDGER_STATE_UNREADABLE, as on a read."""
    mem = MemoryLedger(department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))

    def refuse(self: rl.Index, entry: object) -> None:
        raise rl.LedgerStateError("injected")
    monkeypatch.setattr(rl.Index, "apply_entry", refuse)
    r = client.post(PATH, json=s1_body())
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "LEDGER_STATE_UNREADABLE"
    assert len(mem.events) == 1


def _pending_s2(led: StandinLedger) -> None:
    """S2 not_fixed, then S1 fixed with the supersession of S2 lost: S2 waits for its supersession."""
    p = process(led)
    assert run(p, s2_body())[:2] == (200, "not_fixed")
    p.ledger.down = (rl.EVENT_SUPERSEDED,)
    assert run(p, s1_body())[:2] == (200, "fixed")
    assert led.events(rl.EVENT_SUPERSEDED) == []


def _inject(led: StandinLedger, version: int, status: str, code: str) -> Callable[[], None]:
    """Another process writes version ``version`` of S2 first, with another decision."""
    k = key40(s2_body())

    def write() -> None:
        raw(led).record(rl.version_event_id(k, version), rl.EVENT_SUPERSEDED, finding_json()["finding_id"],
                        {"injected": version}, rl.supersede_summary(version, status, code, "-"))
    return write


def test_mut_c_21_a_supersession_conflict_is_read_back_and_retried_once(led):
    _pending_s2(led)
    p = process(led)
    k = key40(s2_body())
    p.ledger.before[rl.version_event_id(k, 2)] = _inject(led, 2, "not_fixed", "M")
    status, what, _, replayed = run(p, s1_body())
    assert (status, what, replayed) == (200, "fixed", True)
    assert [e["summary"].split()[1] for e in led.events(rl.EVENT_SUPERSEDED)] == ["not_fixed", "recurred"]
    status, what, result, _ = run(p, s2_body())
    assert (status, what, result["supersession"]["version"]) == (200, "recurred", 3)


def test_mut_c_22_a_second_supersession_conflict_refuses_a_strict_replay(led):
    _pending_s2(led)
    p = process(led)
    k = key40(s2_body())
    p.ledger.before[rl.version_event_id(k, 2)] = _inject(led, 2, "not_fixed", "M")
    p.ledger.before[rl.version_event_id(k, 3)] = _inject(led, 3, "not_fixed", "U")
    assert run(p, s1_body())[:2] == (409, "RECHECK_RESULT_CONFLICT")
    status, what, result, _ = run(process(led), s1_body())          # the next request reconciles and answers
    assert (status, what) == (200, "fixed")
    assert [e["summary"].split()[1] for e in led.events(rl.EVENT_SUPERSEDED)] == ["not_fixed", "not_fixed",
                                                                                  "recurred"]


# ------------------------------------------------------------------ malformed ledger entries
_GOOD = result_entry(0, 1, client="c" * 16)


@pytest.mark.parametrize("change", [
    pytest.param(lambda e: e.update(kind="anchor"), id="mut-c-28-not-an-event"),
    pytest.param(lambda e: e.update(department="rr_store"), id="mut-c-29-other-department"),
    pytest.param(lambda e: e.update(summary=7), id="mut-c-29-non-string-field"),
    pytest.param(lambda e: e.update(event_type="rr_recheck_other"), id="unknown-event-type"),
    pytest.param(lambda e: e.update(seq="0"), id="seq-not-an-int"),
    pytest.param(lambda e: e.update(payload_sha256="B" * 64), id="payload-hash-not-lower-hex"),
])
def test_a_malformed_entry_is_refused_by_the_index(change):
    entry = copy.deepcopy(_GOOD)
    change(entry)
    idx = rl.Index()
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(entry)
    assert idx.records == {} and idx.cursor is None


@pytest.mark.parametrize("change", [
    pytest.param(lambda e: e.update(kind="anchor"), id="mut-c-28"),
    pytest.param(lambda e: e.update(department="rr_store"), id="mut-c-29"),
])
def test_a_malformed_entry_on_the_ledger_fails_the_service_closed(change):
    led = ListLedger()
    entry = copy.deepcopy(_GOOD)
    change(entry)
    led.entries.append(entry)
    assert run(rr_recheck.RecheckService(ledger=led), s1_body())[:2] == (503, "LEDGER_STATE_UNREADABLE")
    assert led.calls == []


def test_entries_out_of_seq_order_are_refused():
    idx = rl.Index()
    idx.apply_entry(result_entry(5, 1, client="c" * 16))
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(result_entry(5, 2, client="c" * 16))
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(result_entry(4, 3, client="c" * 16))


@pytest.mark.parametrize("version,summary,payload", [
    pytest.param(2, "rrc2s recurred n=2 r=B a=" + "1" * 12, "B" * 64, id="mut-c-26-payload-hash"),
    pytest.param(2, "rrc2s recurred n=3 r=B a=" + "1" * 12, PAYLOAD_SHA, id="id-and-summary-disagree"),
    pytest.param(2, "rrc2s recurred n=2 r=B a=-", PAYLOAD_SHA, id="mut-c-27-recurred-with-no-after"),
    pytest.param(2, "rrc2s not_fixed n=2 r=B a=-", PAYLOAD_SHA, id="mut-c-27-not-fixed-coded-back"),
    pytest.param(2, "rrc2s not_fixed n=2 r=U a=" + "1" * 12, PAYLOAD_SHA, id="mut-c-27-not-fixed-with-after"),
    pytest.param(1, "rrc2s not_fixed n=1 r=M a=-", PAYLOAD_SHA, id="version-one-is-not-a-supersession"),
    pytest.param(3, "rrc2s not_fixed n=3 r=M a=-", PAYLOAD_SHA, id="mut-c-34-skips-a-version"),
])
def test_a_supersession_this_build_cannot_read_is_refused(version, summary, payload):
    idx = rl.Index()
    idx.apply_entry(present_entry(0, 1))
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(supersede_entry(1, 1, version, summary, payload=payload))
    assert len(idx.records[hexkey("key", 1, 40)].versions) == 1


def test_mut_c_34_a_supersession_of_an_unknown_or_settled_record_is_refused():
    idx = rl.Index()
    with pytest.raises(rl.LedgerStateError):                     # no such record
        idx.apply_entry(supersede_entry(0, 1, 2, "rrc2s not_fixed n=2 r=M a=-"))
    idx.apply_entry(result_entry(0, 2, client="c" * 16))          # a fixed record is never superseded
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry(supersede_entry(1, 2, 2, "rrc2s not_fixed n=2 r=M a=-"))
    idx.apply_entry(present_entry(2, 3))
    idx.apply_entry(supersede_entry(3, 3, 2, "rrc2s not_fixed n=2 r=M a=-"))
    idx.apply_entry(supersede_entry(4, 3, 3, "rrc2s recurred n=3 r=B a=" + "1" * 12))
    assert [v.status for v in idx.records[hexkey("key", 3, 40)].versions] == ["not_fixed", "not_fixed", "recurred"]


def test_a_malformed_supersession_on_the_ledger_fails_the_service_closed():
    led = ListLedger()
    led.entries.append(present_entry(0, 1))
    led.entries.append(supersede_entry(1, 1, 2, "rrc2s recurred n=2 r=B a=-"))
    assert run(rr_recheck.RecheckService(ledger=led), s1_body())[:2] == (503, "LEDGER_STATE_UNREADABLE")
    assert led.calls == []


def test_mut_c_30_an_entry_read_again_is_applied_once():
    """The same event (id and content) read again (a cursor replay) changes nothing; with other content it stops."""
    idx = rl.Index()
    first = result_entry(0, 1, client="c" * 16)
    idx.apply_entry(first)
    idx.apply_entry({**first, "seq": 1})
    assert len(idx.records) == 1 and idx.per_client == {"c" * 16: 1} and idx.cursor == 1
    idx.apply_entry(present_entry(2, 2))
    sup = supersede_entry(3, 2, 2, "rrc2s not_fixed n=2 r=M a=-")
    idx.apply_entry(sup)
    idx.apply_entry({**sup, "seq": 4})
    assert len(idx.records[hexkey("key", 2, 40)].versions) == 2
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry({**first, "seq": 5, "payload_sha256": "8" * 64})


# ------------------------------------------------------------------ result summary contract
def _facts(**over: object) -> rl.Facts:
    base = dict(key40="f" * 40, subject_id="rrf1-" + "0" * 40, client="c" * 16, fix_key="d" * 16,
                fix_content="e" * 32, snapshot_content="a" * 32, request="b" * 32,
                taken_at=datetime(2026, 4, 10, 12, tzinfo=timezone.utc), evidence_at=None, snapshot_id="snap-s1")
    base.update(over)
    return rl.Facts(**base)


@pytest.mark.parametrize("over,status,code,after", [
    pytest.param({"client": "C" * 16}, "fixed", "-", "-", id="client-not-lower-hex"),
    pytest.param({"snapshot_id": "snap s1"}, "fixed", "-", "-", id="snapshot-id-with-a-space"),
    pytest.param({"snapshot_id": "S" * 65}, "fixed", "-", "-", id="snapshot-id-too-long"),
    pytest.param({}, "fixed", "Q", "-", id="unknown-code"),
    pytest.param({}, "settled", "-", "-", id="unknown-status"),
])
def test_mut_c_24_25_a_summary_outside_the_contract_is_never_written(over, status, code, after):
    with pytest.raises(rl.LedgerStateError):
        rl.result_summary(_facts(**over), status, code, after)


def test_mut_c_23_equivalent_no_summary_in_the_contract_reaches_280_characters():
    """MUT-C-23 is EQUIVALENT: every text ``_RESULT_SUMMARY`` fully matches is at most 276 characters, and the longest
    summary of real facts (year 9999, a 64-character snapshot id) is 270; the length test never decides."""
    widest = ("rrc2 inconclusive c=" + "c" * 16 + " f=" + "d" * 16 + "." + "e" * 32 + " v=" + "a" * 32 + " q="
              + "b" * 32 + " t=" + "z" * 13 + " e=" + "z" * 13 + " r=B a=" + "1" * 12 + " s=" + "S" * 64)
    assert rl._RESULT_SUMMARY.fullmatch(widest) and len(widest) == 276 < rl.SUMMARY_MAX - 1
    t = datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)
    longest = rl.result_summary(_facts(taken_at=t, evidence_at=t, snapshot_id="S" * 64), "recurred", "B", "1" * 12)
    assert len(longest) == 270 and len(rl.encode_time(t)) == 12


# ------------------------------------------------------------------ void-marker bookkeeping
def test_mut_c_32_33_a_void_marker_read_from_the_ledger_marks_the_record_once():
    idx = rl.Index()
    a, b, marker = void_pair(0)
    idx.apply_entry(a)
    idx.apply_entry(b)
    loser = idx.records[hexkey("key", 9002, 40)]
    assert (loser.void, loser.void_marked) == ("fix", False) and list(idx.unmarked) == [loser.facts.key40]
    idx.apply_entry(marker)
    assert loser.void_marked is True and idx.unmarked == {}
    idx.apply_entry({**marker, "seq": 3})                          # read again: no change
    assert loser.void_marked is True and idx.unmarked == {} and idx.cursor == 3


def test_mut_c_33_a_void_already_marked_on_the_ledger_is_not_marked_again():
    """A restart reads a void record and its marker; a new request records its own result and no second marker."""
    led = ListLedger()
    for e in void_pair(0):
        led.append(ledger_body(e))
    svc = rr_recheck.RecheckService(ledger=led)
    assert run(svc, s1_body())[:2] == (200, "fixed")
    marker_id = rl.void_event_id(hexkey("key", 9002, 40))
    assert [c for c in led.calls if c[0] == marker_id] == []
    assert led.calls == [(rl.result_event_id(key40(s1_body())), True)]


def test_a_void_with_no_marker_is_marked_by_the_next_request_once():
    led = ListLedger()
    for e in void_pair(0)[:2]:
        led.append(ledger_body(e))
    svc = rr_recheck.RecheckService(ledger=led)
    assert run(svc, s1_body())[0] == 200
    assert run(svc, s2_body())[0] == 200
    marker_id = rl.void_event_id(hexkey("key", 9002, 40))
    assert [c for c in led.calls if c[0] == marker_id] == [(marker_id, True)]
    assert svc._index.records[hexkey("key", 9002, 40)].void_marked is True


@pytest.mark.parametrize("summary", [
    pytest.param(lambda: rl.void_summary("snapshot", "snap-v2"), id="other-binding"),
    pytest.param(lambda: rl.void_summary("fix", "snap-v9"), id="other-snapshot-id"),
])
def test_a_void_marker_that_does_not_match_the_derived_void_is_refused(summary):
    idx = rl.Index()
    a, b, marker = void_pair(0)
    idx.apply_entry(a)
    idx.apply_entry(b)
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry({**marker, "summary": summary()})
    assert idx.records[hexkey("key", 9002, 40)].void_marked is False


def test_a_void_marker_before_its_result_is_refused():
    idx = rl.Index()
    marker = void_pair(0)[2]
    with pytest.raises(rl.LedgerStateError):
        idx.apply_entry({**marker, "seq": 0})


def test_void_records_count_toward_the_client_and_are_in_no_history():
    idx = rl.Index()
    a, b, _ = void_pair(0)
    idx.apply_entry(a)
    idx.apply_entry(b)
    assert idx.per_client == {"c" * 16: 2}
    assert [r.facts.snapshot_id for r in idx.pair_records("f" * 16)] == ["snap-v1"]


def test_results_round_trip_through_the_ledger_summary_and_payload_hash():
    led = ListLedger()
    svc = rr_recheck.RecheckService(ledger=led)
    _, _, result, _ = run(svc, s1_body())
    (entry,) = led.entries
    assert entry["payload_sha256"] == payload_sha256(result)
    assert json.loads(json.dumps(result)) == result
