"""Rule tests for the integration-7 follow-up (branch claude/rr-int7-followup-1-20261212), written before the code
(Falcon rule 1). Fake data only.

1. C4/C5 switch-off parity: with every RR switch off the client report JSON and Markdown are byte-for-byte main's
   (87e98a58). Main's tree is not in the CI clone, so main's output is vendored: tests/fixtures/
   rr_report_main_switch_off.{json,md} were rendered by main's own rr_report.py from tests/fixtures/
   rr_report_scan_switch_off.json (a scan through the real store path with every switch unset). Main's key set is
   also pinned below.
2. One entity-type predicate in rr_report: a falsy or unknown entity type is refused with a code.
3. ClaimsUnavailable is handled by the coupon route only; any other route that raises it answers Lane M's closed 503.
4. Lane L follow-up: (b) void entries + format version, (c) one deadline per report() request, (d) a refused request
   leaves no claim, (e) the size bound counts only claim entries and loading is near-linear, (f) the interleaved-sync
   kill test for coupon_claims ``continue`` (MUT169). Item 4a (re-capping after refunds) is parked for Andre.
"""

from __future__ import annotations

import json
import random
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import rr_report
from _coupon_ledger import MemoryLedger
from agents import coupon_claims as cc
from agents import coupon_leaks as cl
from zbm_schema.catalog import CATALOG_GAP_SPECS
from zbm_schema.coupons import CouponLeakRules, CouponUse

FIX = Path(__file__).resolve().parent / "fixtures"
# main 87e98a58 rr_report._build_scan_report's return keys, in order
MAIN_KEYS = ["report_version", "client_id", "shop", "scan_id", "as_of", "data_source", "snapshot_id", "api_version",
             "window", "window_days", "window_basis", "counts", "agents", "findings", "projections",
             "overlapping_entities", "evidence_counts", "customer_data", "ledger"]
MAIN_ROW_KEYS = ["finding_id", "agent_id", "entity_id", "evidence_class", "amount_usd", "classification",
                 "confidence", "cause", "methodology", "quotable", "also_claimed_by_another_agent"]


def _scan() -> dict:
    return json.loads((FIX / "rr_report_scan_switch_off.json").read_text())


# ------------------------------------------------------------------------------------------------ 1. parity (C4/C5)

def test_switch_off_report_json_is_byte_for_byte_mains():
    rep = rr_report.build_report(_scan())
    assert list(rep) == MAIN_KEYS
    assert json.dumps(rep, indent=1) + "\n" == (FIX / "rr_report_main_switch_off.json").read_text()


def test_switch_off_report_markdown_is_byte_for_byte_mains():
    rep = rr_report.build_report(_scan())
    assert rr_report.render_markdown(rep) == (FIX / "rr_report_main_switch_off.md").read_text()


def test_switch_off_rows_keep_mains_keys():
    rep = rr_report.build_report(_scan())
    assert rep["findings"] and all(list(r) == MAIN_ROW_KEYS for r in rep["findings"])


LANE_KEYS = [("catalog", "catalog_counts", {k: 0 for k in CATALOG_GAP_SPECS}),
             ("refunds", "refund_counts", {"orders_checked": 3, "orders_refunded": 1}),
             ("revenue", "revenue_counts", {"orders_recorded": 3}),
             ("shipping_fee", "shipping_fee_counts", {"orders_checked": 3}),
             ("payments", "payment_counts", {"orders_checked": 3})]


@pytest.mark.parametrize("cov_key,rep_key,value", LANE_KEYS)
def test_each_lane_count_key_appears_only_with_its_own_lane(cov_key, rep_key, value):
    """The connector writes a lane's coverage key only when that lane's switch is on (store_connector/service.py):
    the report's key for that lane follows it, and no other lane's key appears."""
    s = _scan()
    s["store_coverage"][cov_key] = value
    rep = rr_report.build_report(s)
    assert rep[rep_key] == value
    others = {rk for _c, rk, _v in LANE_KEYS} - {rep_key}
    assert not others & set(rep)
    assert [k for k in rep if k != rep_key] == MAIN_KEYS


# ------------------------------------------------------------------------------------------------ 2. entity type

@pytest.mark.parametrize("et", ["", False, 0, [], {}, "ORDER", 1, True])
def test_a_falsy_or_unknown_entity_type_is_refused_with_a_code(et):
    s = _scan()
    s["findings"][0]["entity_type"] = et
    with pytest.raises(rr_report.ReportInputError) as e:
        rr_report.build_report(s)
    assert e.value.code == "REPORT_ENTITY_TYPE_INVALID"


@pytest.mark.parametrize("et", ["absent", None, "order"])
def test_an_order_entity_type_keeps_mains_row(et):
    s = _scan()
    if et == "absent":
        s["findings"][0].pop("entity_type", None)
    else:
        s["findings"][0]["entity_type"] = et
    row = rr_report.build_report(s)["findings"][0]
    assert list(row) == MAIN_ROW_KEYS


def test_a_non_order_entity_type_keeps_its_lanes_keys():
    s = _scan()
    s["findings"][0]["entity_type"] = "discount_code"
    s["findings"][0]["period_label"] = "2026-10-01"
    row = rr_report.build_report(s)["findings"][0]
    assert row["entity_type"] == "discount_code" and row["period_label"] == "2026-10-01"


# ------------------------------------------------------------------------------------------------ 3. route errors

def _client():
    from fastapi.testclient import TestClient

    import api
    from conftest import TEST_SERVICE_TOKEN
    return api, TestClient(api.app, raise_server_exceptions=False), {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}


def _order():
    return {"order_id": "o-1", "customer_id": "c1", "placed_at": "2026-10-01T12:00:00+00:00", "status": "completed",
            "line_items": [], "source_platform": "shopify"}


def test_another_route_raising_claims_unavailable_answers_the_closed_503_not_500(monkeypatch):
    api, c, auth = _client()
    from agents import discount_misuse

    def raiser(*a, **k):
        raise cc.ClaimsUnavailable("COUPON_LEDGER_UNREADABLE", "planted")
    monkeypatch.setattr(discount_misuse, "detect", raiser)
    r = c.post("/agents/discount-misuse/detect", json={"client_id": "acme", "orders": [_order()]}, headers=auth)
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert isinstance(detail, list) and detail and all(d["type"] == "agent_internal_error" for d in detail)
    assert "COUPON_" not in r.text and "planted" not in r.text


@pytest.mark.parametrize("code", ["COUPON_LEDGER_UNREADABLE", "COUPON_LEDGER_DEADLINE", "COUPON_CLAIM_NOT_RECORDED",
                                  "COUPON_LEDGER_STATE_UNREADABLE", "COUPON_LEDGER_TOO_LARGE"])
def test_the_coupon_route_keeps_its_coded_503(monkeypatch, code):
    api, c, auth = _client()

    class Refusing:
        def report(self, *a, **k):
            raise cc.ClaimsUnavailable(code, "x")
    monkeypatch.setattr(api, "coupon_claim_book", lambda: Refusing())
    uses, as_of = _surge("LEAK")
    r = c.post("/agents/coupon-leaks/detect", json=_body(uses, as_of), headers=auth)
    assert r.status_code == 503
    assert r.json() == {"detail": {"reason": code, "message": api.COUPON_REFUSAL_MESSAGE}}


def test_a_non_lane_l_error_in_the_coupon_report_is_the_closed_503(monkeypatch):
    api, c, auth = _client()

    class Boom:
        def report(self, *a, **k):
            raise RuntimeError("internal")
    monkeypatch.setattr(api, "coupon_claim_book", lambda: Boom())
    uses, as_of = _surge("LEAK")
    r = c.post("/agents/coupon-leaks/detect", json=_body(uses, as_of), headers=auth)
    assert r.status_code == 503 and all(d["type"] == "agent_internal_error" for d in r.json()["detail"])


# ------------------------------------------------------------------------------------------------ coupon helpers

def _surge(code: str, order_prefix: str = "o") -> tuple[list[CouponUse], datetime]:
    """One code: a use every other day for 80 days, and 6 a day on days 16..20 before the read, each $10.00."""
    as_of = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    out, n = [], 0
    for d in range(0, 80, 2):
        if 15 < d <= 20:
            continue
        n += 1
        out.append(CouponUse(order_id=f"{order_prefix}{n}", code=code, placed_at=as_of - timedelta(days=d),
                             sole_code_discount_usd=Decimal("10.00")))
    for d in range(16, 21):
        for s in range(6):
            n += 1
            out.append(CouponUse(order_id=f"{order_prefix}{n}", code=code,
                                 placed_at=as_of - timedelta(days=d, minutes=s + 1),
                                 sole_code_discount_usd=Decimal("10.00")))
    return out, as_of


def _body(uses, as_of) -> dict:
    return {"client_id": "acme", "as_of": as_of.isoformat(), "coupon_uses": [u.model_dump(mode="json") for u in uses]}


def _raw(led: MemoryLedger, **fields) -> dict:
    """Append a raw entry to the fake ledger (as another writer would), with the next seq."""
    e = {"seq": len(led.entries), "kind": "event", "department": "rr_store", "actor": "detection_py", **fields}
    led.entries.append(e)
    return e


def _claim_entry(led: MemoryLedger, claim: cc.Claim) -> dict:
    return _raw(led, event_id=claim.event_id(), event_type=cc.EVENT_TYPE, subject_id=claim.finding_id,
                summary=claim.summary())


def _poison(led: MemoryLedger) -> dict:
    return _raw(led, event_id="rrcc1-" + "a" * 48, event_type=cc.EVENT_TYPE, subject_id="rrf1-" + "b" * 40,
                summary="ll1 this is not a claim")


def _void_entry(led: MemoryLedger, target: dict, operator: str = "op-andre", reason: str = "UNPARSEABLE_ENTRY"):
    v = cc.Void(target_seq=target["seq"], target_event_id=target["event_id"], reason=reason, operator=operator)
    return _raw(led, event_id=v.event_id(), event_type=cc.VOID_EVENT_TYPE, subject_id=v.subject_id(),
                summary=v.summary())


# ------------------------------------------------------------------------------------------------ 4b. void + version

def test_a_future_claim_format_is_refused_with_its_own_code():
    led = MemoryLedger()
    _raw(led, event_id="rrcc2-" + "c" * 48, event_type=cc.EVENT_TYPE, subject_id="rrf1-" + "d" * 40,
         summary="ll2 " + "e" * 40 + " some future fields")
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).sync()
    assert e.value.code == "COUPON_LEDGER_FORMAT_UNSUPPORTED"


def test_a_future_void_format_is_refused_with_its_own_code():
    led = MemoryLedger()
    _raw(led, event_id="rrcv2-" + "c" * 48, event_type=cc.VOID_EVENT_TYPE, subject_id="seq-1",
         summary="llv2 anything")
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, honour_voids=True).sync()
    assert e.value.code == "COUPON_LEDGER_FORMAT_UNSUPPORTED"


def test_a_poison_entry_still_refuses_without_an_honoured_void():
    uses, as_of = _surge("LEAK")
    led = MemoryLedger()
    p = _poison(led)
    _void_entry(led, p)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE" and led.records == 0


def test_a_void_entry_is_refused_while_voids_are_not_authorised():
    """Who may write void entries is parked for Andre: until then a void on the ledger is refused, never honoured."""
    led = MemoryLedger()
    _void_entry(led, {"seq": 0, "event_id": "rrcc1-" + "a" * 48})
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).sync()
    assert e.value.code == "COUPON_VOID_NOT_AUTHORISED"


def test_an_honoured_void_lets_the_book_pass_the_poison_entry_with_an_audit_trail():
    uses, as_of = _surge("LEAK")
    led = MemoryLedger()
    p = _poison(led)
    v = _void_entry(led, p, operator="op-andre")
    book = cc.ClaimBook(led, honour_voids=True)
    out = book.report(uses, client_id="acme", as_of=as_of)
    assert len(out) == 1 and out[0].recoverable_value is not None
    assert book.voids() == [{"void_seq": v["seq"], "target_seq": p["seq"], "target_event_id": p["event_id"],
                             "reason": "UNPARSEABLE_ENTRY", "operator": "op-andre"}]


def test_claims_after_a_poison_entry_wait_for_its_void_and_keep_ledger_order():
    """A claim written after the poison entry is held, not applied, until the void comes; then it is applied in
    ledger order, so the cap is exactly the one a book without the poison entry computes."""
    led, clean = MemoryLedger(), MemoryLedger()
    a = cc.Claim(scope="1" * 40, finding_id="rrf1-" + "1" * 40, lo=date(2026, 10, 1), hi=date(2026, 10, 5),
                 rec_cents=10_000, cents=8_000)
    b = cc.Claim(scope="1" * 40, finding_id="rrf1-" + "2" * 40, lo=date(2026, 10, 3), hi=date(2026, 10, 9),
                 rec_cents=10_000, cents=9_000)
    p = _poison(led)
    ea, eb = _claim_entry(led, a), _claim_entry(led, b)
    book = cc.ClaimBook(led, honour_voids=True)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        book.sync()                                       # the poison entry has no void yet: nothing applied
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"
    assert book.effective(a.event_id()) is None and book.effective(b.event_id()) is None
    _void_entry(led, p)
    book.sync()                                           # the same book recovers once the void is on the ledger
    _claim_entry(clean, a), _claim_entry(clean, b)
    ref = cc.ClaimBook(clean)
    ref.sync()
    assert (book.effective(a.event_id()), book.effective(b.event_id())) == \
           (ref.effective(a.event_id()), ref.effective(b.event_id())) == (8_000, 2_000)
    assert ea["seq"] < eb["seq"]


def test_a_void_of_a_readable_claim_is_refused():
    """A void can never lift a cap: it may target only an entry the book could not read."""
    led = MemoryLedger()
    a = cc.Claim(scope="1" * 40, finding_id="rrf1-" + "1" * 40, lo=date(2026, 10, 1), hi=date(2026, 10, 5),
                 rec_cents=10_000, cents=8_000)
    ea = _claim_entry(led, a)
    _void_entry(led, ea)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, honour_voids=True).sync()
    assert e.value.code == "COUPON_VOID_INVALID"


@pytest.mark.parametrize("change", ["seq", "event_id"])
def test_a_void_that_names_the_wrong_entry_is_refused(change):
    led = MemoryLedger()
    p = _poison(led)
    target = dict(p, seq=p["seq"] + 7) if change == "seq" else dict(p, event_id="rrcc1-" + "9" * 48)
    _void_entry(led, target)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, honour_voids=True).sync()
    assert e.value.code == "COUPON_VOID_INVALID"


def test_a_future_format_claim_cannot_be_voided():
    led = MemoryLedger()
    f = _raw(led, event_id="rrcc2-" + "c" * 48, event_type=cc.EVENT_TYPE, subject_id="rrf1-" + "d" * 40,
             summary="ll2 future")
    _void_entry(led, f)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, honour_voids=True).sync()
    assert e.value.code == "COUPON_LEDGER_FORMAT_UNSUPPORTED"


def test_a_void_entry_the_book_cannot_parse_is_refused():
    led = MemoryLedger()
    _poison(led)
    _raw(led, event_id="rrcv1-" + "0" * 48, event_type=cc.VOID_EVENT_TYPE, subject_id="seq-0", summary="llv1 junk")
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, honour_voids=True).sync()
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


def test_the_void_command_prints_the_event_and_refuses_to_write(capsys):
    import importlib.util
    path = Path(__file__).resolve().parents[1] / "devtools" / "coupon_claim_void.py"
    spec = importlib.util.spec_from_file_location("coupon_claim_void", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    args = ["--target-seq", "4", "--target-event-id", "rrcc1-" + "a" * 48, "--operator", "op-andre",
            "--reason", "UNPARSEABLE_ENTRY"]
    assert mod.main(args) == 0
    ev = json.loads(capsys.readouterr().out)
    v = cc.Void(target_seq=4, target_event_id="rrcc1-" + "a" * 48, reason="UNPARSEABLE_ENTRY", operator="op-andre")
    assert ev == {"event_id": v.event_id(), "event_type": cc.VOID_EVENT_TYPE, "subject_id": v.subject_id(),
                  "summary": v.summary(), "payload": {"summary": v.summary()}}
    assert mod.main(args + ["--write"]) == 2
    assert "parked" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ 4c. one deadline

class _BudgetLedger(MemoryLedger):
    """A ledger client that takes ``budget`` (like HttpLedger) on a fake clock: every call costs ``cost`` seconds,
    and a call with less budget than that is cut at its budget (LedgerUnreadable)."""

    def __init__(self, cost: float):
        super().__init__()
        self.now, self.cost, self.budgets = 0.0, cost, []

    def _spend(self, budget):
        self.budgets.append(budget)
        if budget is not None and budget < self.cost:
            self.now += max(budget, 0.0)
            from store_connector.ledger import LedgerUnreadable
            raise LedgerUnreadable("cut at the caller's budget")
        self.now += self.cost

    def read_events(self, after_seq, limit, budget=None):
        self._spend(budget)
        return super().read_events(after_seq, limit)

    def record(self, event_id, event_type, subject_id, payload, summary, budget=None):
        self._spend(budget)
        return super().record(event_id, event_type, subject_id, payload, summary)


def test_one_deadline_covers_the_whole_report_request():
    """rt-blackout R3: sync, record and the second sync share ONE 20 s deadline. Each call costs 8 s: the second sync
    gets only the 4 s left, so the request is refused at the deadline instead of answering at 24 s."""
    uses, as_of = _surge("LEAK")
    led = _BudgetLedger(cost=8.0)
    book = cc.ClaimBook(led, deadline_s=20.0, clock=lambda: led.now)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        book.report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_DEADLINE"
    assert led.now <= 20.0
    assert led.budgets[0] == pytest.approx(20.0) and led.budgets[1] == pytest.approx(12.0)
    assert led.budgets[2] == pytest.approx(4.0)


def test_a_request_inside_its_deadline_reports_and_passes_shrinking_budgets():
    uses, as_of = _surge("LEAK")
    led = _BudgetLedger(cost=5.0)
    book = cc.ClaimBook(led, deadline_s=20.0, clock=lambda: led.now)
    out = book.report(uses, client_id="acme", as_of=as_of)
    assert len(out) == 1 and led.now == 15.0
    assert led.budgets == [pytest.approx(20.0), pytest.approx(15.0), pytest.approx(10.0)]


def test_a_second_request_gets_its_own_deadline():
    """The deadline is per request (thread-local), never left over from an earlier request on the same thread."""
    uses, as_of = _surge("LEAK")
    led = _BudgetLedger(cost=5.0)
    book = cc.ClaimBook(led, deadline_s=20.0, clock=lambda: led.now)
    book.report(uses, client_id="acme", as_of=as_of)
    led.budgets.clear()
    book.report(uses, client_id="acme", as_of=as_of)      # already claimed: sync, sync (no record)
    assert led.budgets == [pytest.approx(20.0), pytest.approx(15.0)]


def test_the_http_ledger_takes_a_budget():
    from store_connector.ledger import HttpLedger, takes_budget
    assert takes_budget(HttpLedger.read_events) and takes_budget(HttpLedger.record)


# ------------------------------------------------------------------------------------------------ 4d. 422 leaves none

def test_a_request_refused_with_422_records_no_claim(monkeypatch):
    """rt-revenant R4: LEAK7 is valid, OTHER2 has two different records for one order (422). Nothing is recorded."""
    api, c, auth = _client()
    from _coupon_ledger import use_memory_claim_book
    led = use_memory_claim_book(monkeypatch, api)
    good, as_of = _surge("LEAK7")
    bad = [CouponUse(order_id="dup1", code="OTHER2", placed_at=as_of - timedelta(days=1),
                     sole_code_discount_usd=Decimal("1.00")),
           CouponUse(order_id="dup1", code="OTHER2", placed_at=as_of - timedelta(days=1),
                     sole_code_discount_usd=Decimal("2.00"))]
    r = c.post("/agents/coupon-leaks/detect", json=_body(good + bad, as_of), headers=auth)
    assert r.status_code == 422
    assert led.entries == [] and led.records == 0
    r2 = c.post("/agents/coupon-leaks/detect", json=_body(good, as_of), headers=auth)     # nothing was left behind
    assert r2.status_code == 200
    f = r2.json()["findings"]
    assert len(f) == 1 and f[0]["recoverable_value"] is not None


def test_findings_keep_the_request_order_of_codes(monkeypatch):
    """One claim-book call for the whole request: findings still come out per code group, in request order."""
    api, c, auth = _client()
    from _coupon_ledger import use_memory_claim_book
    use_memory_claim_book(monkeypatch, api)
    zz, as_of = _surge("ZZZ9", "z")
    aa, _ = _surge("AAA1", "a")
    r = c.post("/agents/coupon-leaks/detect", json=_body(zz + aa, as_of), headers=auth)
    assert r.status_code == 200
    ids = [f["entity_id"] for f in r.json()["findings"]]
    keys = frozenset({"zzz9", "aaa1"})
    want = cl.entity_ids_for(keys)
    assert ids == [want["zzz9"], want["aaa1"]]


# ------------------------------------------------------------------------------------------------ 4e. bound + speed

def test_the_size_bound_counts_only_claim_entries():
    """rt-siphon: store-sync events cost the book nothing to hold, so they never use up the bound."""
    led = MemoryLedger()
    for i in range(7):
        led.record(f"s{i}", "rr_store_sync_completed", "acme", {}, "sync")
    cc.ClaimBook(led, page=3, max_entries=6).sync()
    for i in range(7):
        _claim_entry(led, cc.Claim(scope="2" * 40, finding_id=f"rrf1-{i:040x}", lo=date(2026, 10, 1),
                                   hi=date(2026, 10, 1), rec_cents=100, cents=1))
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, page=3, max_entries=6).sync()
    assert e.value.code == "COUPON_LEDGER_TOO_LARGE"


def _naive_effs(claims: list[cc.Claim]) -> list[int]:
    """The rule of docs/rr/coupon-leaks.md section 6, written out directly (quadratic), for comparison."""
    held: list[tuple[cc.Claim, int]] = []
    out = []
    for c in claims:
        best: dict[str, int] = {}
        for h, e in held:
            if h.scope == c.scope and h.finding_id != c.finding_id and h.lo <= c.hi and c.lo <= h.hi:
                best[h.finding_id] = max(best.get(h.finding_id, 0), e)
        eff = max(0, min(c.cents, c.rec_cents - sum(best.values())))
        held.append((c, eff))
        out.append(eff)
    return out


@pytest.mark.parametrize("seed", range(60))
def test_the_indexed_book_computes_exactly_the_rule(seed):
    rnd = random.Random(seed)
    scopes = ["3" * 40, "4" * 40]
    ids = [f"rrf1-{i:040x}" for i in range(rnd.randint(1, 8))]
    claims = []
    for _ in range(rnd.randint(1, 60)):
        lo = date(2026, 10, 1) + timedelta(days=rnd.randint(0, 20))
        hi = lo + timedelta(days=rnd.randint(0, 6))
        rec = rnd.choice([0, 1, 50, 500, 1000, 5000])
        claims.append(cc.Claim(scope=rnd.choice(scopes), finding_id=rnd.choice(ids), lo=lo, hi=hi, rec_cents=rec,
                               cents=rnd.randint(0, rec + 300)))
    led = MemoryLedger()
    seen = set()
    order = []
    for c in claims:
        if c.event_id() in seen:
            continue
        seen.add(c.event_id())
        _claim_entry(led, c)
        order.append(c)
    book = cc.ClaimBook(led, page=rnd.choice([1, 3, 10_000]))
    book.sync()
    assert [book.effective(c.event_id()) for c in order] == _naive_effs(order)


def test_loading_many_claims_of_one_code_is_near_linear():
    """rt-siphon shape (one scope, 30,000 claims, spans up to 9 days over 300 days): the quadratic book took 12.6 s
    for 20,000 on an idle box; the indexed book loads 30,000 well inside 10 s."""
    scope = "5" * 40
    entries = []
    for seq in range(30_000):
        lo = date(2026, 1, 1) + timedelta(days=seq % 300)
        c = cc.Claim(scope=scope, finding_id=f"rrf1-{seq:040x}", lo=lo, hi=lo + timedelta(days=seq % 9),
                     rec_cents=10_000 + seq % 777, cents=5_000 + seq % 333)
        entries.append({"seq": seq, "kind": "event", "event_id": c.event_id(), "department": "rr_store",
                        "event_type": cc.EVENT_TYPE, "actor": "detection_py", "subject_id": c.finding_id,
                        "summary": c.summary()})

    class Lazy:
        def read_events(self, after, limit):
            s = 0 if after is None else after + 1
            return entries[s:s + limit]

    book = cc.ClaimBook(Lazy(), deadline_s=600.0)
    t = time.monotonic()
    book.sync()
    assert time.monotonic() - t < 10.0


# ------------------------------------------------------------------------------------------------ 4f. MUT169

def test_an_interleaved_sync_of_one_book_still_applies_the_requests_own_claim():
    """rt-mutagen MUT169 (coupon_claims ``continue`` -> ``break`` where a sync skips entries another sync already
    applied): thread B reads page [2] and holds it; thread A records its claim (seq 3) and reads [2, 3]; B applies 2;
    A applies [2, 3] and must still apply 3 and report. With ``break`` A stops at 2 and answers 503."""
    b_read, a_read2, go_b, go_a = (threading.Event() for _ in range(4))
    result: dict = {}

    class GateLedger:
        def __init__(self):
            self.rows, self.lock, self.calls, self.b_thread = [], threading.Lock(), {}, None

        def _append(self, row):
            self.rows.append(dict(row, seq=len(self.rows)))

        def store_event(self, n):
            self._append({"kind": "event", "event_id": f"rrs.s{n}.completed", "department": "rr_store",
                          "event_type": "rr_store_read_completed", "actor": "detection_py", "subject_id": "acme",
                          "summary": f"rrs1 completed n={n}"})

        def read_events(self, after, limit):
            name = threading.current_thread().name
            with self.lock:
                self.calls[name] = self.calls.get(name, 0) + 1
                n = self.calls[name]
                page = [dict(r) for r in self.rows if after is None or r["seq"] > after][:limit]
            if name == "B" and n == 1:
                b_read.set()
                go_b.wait(10)
            if name == "A" and n == 2:
                a_read2.set()
                go_a.wait(10)
            return page

        def record(self, event_id, event_type, subject_id, payload, summary):
            with self.lock:
                self.store_event(2)
            self.b_thread = threading.Thread(target=sync_b, name="B")
            self.b_thread.start()
            b_read.wait(10)
            with self.lock:
                self._append({"kind": "event", "event_id": event_id, "department": "rr_store",
                              "event_type": event_type, "actor": "detection_py", "subject_id": subject_id,
                              "summary": summary})

    led = GateLedger()
    led.store_event(0)
    led.store_event(1)
    book = cc.ClaimBook(led)

    def sync_b():
        try:
            book.sync()
            result["B"] = "SYNCED"
        except cc.ClaimsUnavailable as e:
            result["B"] = e.code

    def report_a():
        t0 = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
        uses = [CouponUse(order_id=f"b{d}", placed_at=t0 + timedelta(days=d), code="RACE1",
                          sole_code_discount_usd=Decimal("10.00")) for d in range(0, 40, 4)]
        uses += [CouponUse(order_id=f"s{i}", placed_at=t0 + timedelta(days=40, minutes=i), code="RACE1",
                           sole_code_discount_usd=Decimal("10.00")) for i in range(30)]
        rules = CouponLeakRules(min_baseline_days=7, min_surge_uses=4, min_rate_multiple=2)
        try:
            out = book.report(uses, client_id="acme", as_of=t0 + timedelta(days=40, hours=10), rules=rules)
            result["A"] = [str(f.recoverable_value.amount_usd) for f in out]
        except cc.ClaimsUnavailable as e:
            result["A"] = e.code

    ta = threading.Thread(target=report_a, name="A")
    ta.start()
    assert a_read2.wait(10)
    go_b.set()
    led.b_thread.join(10)
    go_a.set()
    ta.join(10)
    assert result == {"A": ["297.50"], "B": "SYNCED"}
