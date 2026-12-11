"""Lane W wiring-5 (Dec 11 2026), AEGIS rt-siphon E2: a fix-plan read (``FixPlanService.get``) took the plan's audit
entries by scanning the client's WHOLE audit chain under the client's lock, so every plan read cost O(chain) and the
orchestrator's re-check step reads one plan per applied fix per run. The entries now come from a per-plan index kept
next to the chain; the answer must be exactly what the scan gave (same entries, same order). Fake data only."""

from __future__ import annotations

from conftest import TEST_SERVICE_TOKEN
from _store_fakes import MemoryLedger
from rr_fix.gate import ApprovalGate
from rr_fix.service import FixPlanService, _Entry


class _NoStore:
    def snapshot(self, client_id: str) -> bytes:  # pragma: no cover - never called by these reads
        raise AssertionError("a plan read must not read the store")


class _NoScan(list):
    """An audit chain that refuses to be iterated: a plan read that still scans the chain fails."""

    def __iter__(self):
        raise AssertionError("the plan read scanned the client's whole audit chain")


def _service() -> FixPlanService:
    return FixPlanService(store=_NoStore(), ledger=MemoryLedger(),
                          gate=ApprovalGate.build("approval-TESTONLY-not-a-secret", TEST_SERVICE_TOKEN))


def _plan_id(i: int) -> str:
    return "rrfp1-" + f"{i:040x}"


def test_plan_read_audit_is_exactly_the_plans_chain_entries_in_order():
    svc = _service()
    st = svc._client("acme")
    pids = [_plan_id(i) for i in range(5)]
    for pid in pids:
        st.plans[pid] = _Entry(plan={"plan_id": pid}, state="ready", source_snapshot_id="snap-1")
    for n in range(40):                       # interleaved records of the five plans
        pid = pids[(n * 3) % len(pids)]
        svc._record(st, "acme", pid, f"step.{n}", "rr_fix_plan_created", {"n": n}, f"rrx1 n={n}")
    st.plans[_plan_id(99)] = _Entry(plan={"plan_id": _plan_id(99)}, state="draft", source_snapshot_id="snap-1")
    for pid in pids + [_plan_id(99)]:
        want = [a for a in st.audit if a["plan_id"] == pid]       # the definition the scan implemented
        got = svc.get("acme", pid)["audit"]
        assert got == want
        assert [a["seq"] for a in got] == sorted(a["seq"] for a in got)
    assert svc.get("acme", _plan_id(99))["audit"] == []
    # the answer is a new list: a caller changing it does not change the service's chain or index
    svc.get("acme", pids[0])["audit"].clear()
    assert svc.get("acme", pids[0])["audit"] == [a for a in st.audit if a["plan_id"] == pids[0]]


def test_plan_read_does_not_scan_the_whole_chain():
    svc = _service()
    st = svc._client("acme")
    pid, other = _plan_id(1), _plan_id(2)
    for p in (pid, other):
        st.plans[p] = _Entry(plan={"plan_id": p}, state="ready", source_snapshot_id="snap-1")
    for n in range(200):
        svc._record(st, "acme", other if n % 10 else pid, f"s.{n}", "rr_fix_plan_created", {"n": n}, f"rrx1 n={n}")
    expected = [a for a in st.audit if a["plan_id"] == pid]
    st.audit = _NoScan(st.audit)
    assert svc.get("acme", pid)["audit"] == expected
    assert len(expected) == 20
