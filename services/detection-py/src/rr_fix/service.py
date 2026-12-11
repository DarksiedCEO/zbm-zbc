"""The Revenue Recovery fixer's state: plans, approvals, applied-by-human records and the audit trail (Lane B).

Nothing here writes to a store or calls one. The only outbound call is the evidence-ledger record (department
``rr_fix``). Plans are built from the client's HELD store snapshot (``StoreService.snapshot``: no outbound call).

Actions, each under the client's own lock (clients never wait on each other):

- ``create_plan(client, finding_id, choices)``: reads the held snapshot's catalog, re-runs the broken-store-flows
  detector on it and requires it to produce ``finding_id`` (a plan is never built for a finding the store does not
  show), builds the plan (``rr_fix.plan``), records ``rr_fix_plan_created`` and stores it. The same request again is a
  replay (the stored plan, ``replayed``). Same plan idempotency key with a different body: PLAN_KEY_CONFLICT. A new plan
  for a finding whose current plan differs SUPERSEDES it: the old plan's approval, if any, is voided first
  (``rr_fix_approval_voided``); a finding whose plan was applied and not undone refuses a new plan
  (FINDING_HAS_APPLIED_PLAN). Asking again for a plan a later one superseded RE-SELECTS it
  (``rr_fix_plan_reselected``): current again, ``ready``, needing a fresh approval. Only this action creates
  per-client state, and only after the client's held snapshot was read.
- ``approve(client, plan_id, plan_sha256, approver, token)``: deny by default. The approval token
  (``rr_fix.gate``) first; then the plan must exist for this client, hash to ``plan_sha256``, be ``ready`` (no open
  decision, at least one change), have no change already recorded as applied under another plan, and match the
  store NOW: the held snapshot must still produce the finding (fix plans) and show every changed field at the plan's
  recorded current value (PLAN_STALE otherwise). The approval record holds the approver reference, the server's time
  and the plan hash. Approving again with the same approver is a replay; another approver is APPROVAL_CONFLICT.
- ``record_applied(client, plan_id, plan_sha256, step_keys, applied_by, applied_at, token)``: a person says they
  applied the approved plan in the store's admin. Needs the approval token, a valid (not voided) approval of exactly
  this hash, ``step_keys`` equal to the plan's change-step keys, ``applied_at`` not before the approval and not in
  the future. Per step key, the same body again is a replay; another body is STEP_KEY_CONFLICT. The answer carries
  ``recheck_fix``: the fix record Lane C's ``POST /revenue-recovery/recheck`` takes.
- ``plan_undo(client, plan_id)``: for an applied fix plan, the exact reverse plan (``build_undo_plan``), stored as its
  own plan (``rr_fix_undo_planned``), approved and recorded applied the same way. Its approval needs a snapshot taken
  after the fix (the fields at their post-fix values). Recording it applied marks the fix plan ``undone``.

Record-first: every state change is recorded on the ledger BEFORE it is stored; a record the ledger refuses is
LEDGER_UNAVAILABLE and nothing changes. Each record also goes on the client's in-process audit chain (append-only,
each entry hashing the one before). Ledger payloads and audit entries hold ids, hashes, operator references and
times: never store text (titles, handles) or a token. The ledger keeps only the payload's SHA-256 and the summary.

Disclosed limits: plans, approvals and the audit chain live in process memory (lost on restart; the ledger keeps the
hashes); capped per client and in all, with no eviction (FIX_STORE_FULL). Approvals do not expire. The approval token
is one shared secret, not a per-person signature (rr_fix.gate).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

from agents import broken_store_flows as bsf
from store_connector.ledger import Ledger, LedgerNotRecorded, payload_sha256
from zbm_schema import Finding
from zbm_schema.catalog import StoreCatalog

from . import plan as P
from .errors import FixError
from .gate import ApprovalGate

DEPARTMENT = "rr_fix"
MAX_PLANS_PER_CLIENT = 10_000
MAX_PLANS = 50_000
CLOCK_SKEW = timedelta(seconds=60)
STATES = ("draft", "ready", "approved", "applied", "undone", "superseded")


class SnapshotSource(Protocol):
    """What the fixer needs from the store connector: the held snapshot's JSON (no outbound call)."""

    def snapshot(self, client_id: str) -> bytes: ...


@dataclass
class _Entry:
    plan: dict
    state: str
    source_snapshot_id: str
    approval: dict | None = None
    approval_void: bool = False
    applied: dict | None = None
    voided_approvals: list[dict] = field(default_factory=list)   # earlier approvals, voided (history)
    reselections: int = 0

    @property
    def approvals_made(self) -> int:
        return len(self.voided_approvals) + (1 if self.approval is not None else 0)


@dataclass
class _Client:
    lock: threading.Lock = field(default_factory=threading.Lock)
    plans: dict[str, _Entry] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)            # plan idempotency key -> plan id
    current_fix: dict[str, str] = field(default_factory=dict)     # finding id -> its current fix plan id
    steps: dict[str, tuple[str, str]] = field(default_factory=dict)   # step key -> (body sha, plan id) applied
    audit: list[dict] = field(default_factory=list)
    # plan id -> that plan's audit entries, in chain order (the same dicts as ``audit``; appended together in
    # ``_record`` only), so a plan read never scans the client's whole chain under its lock (AEGIS rt-siphon E2)
    audit_by_plan: dict[str, list[dict]] = field(default_factory=dict)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


class FixPlanService:
    """Plans, approvals, applied records and undo for broken-store-flow findings. Thread-safe per client."""

    def __init__(self, *, store: SnapshotSource, ledger: Ledger, gate: ApprovalGate,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 max_per_client: int = MAX_PLANS_PER_CLIENT, max_total: int = MAX_PLANS) -> None:
        self._store = store
        self._ledger = ledger
        self._gate = gate
        self._now = now
        self._max_client = max_per_client
        self._max_total = max_total
        self._guard = threading.Lock()
        self._clients: dict[str, _Client] = {}
        self._total = 0

    def __repr__(self) -> str:
        return f"FixPlanService(gate={self._gate!r})"

    # ---- plumbing ------------------------------------------------------------------------------------------
    def _client(self, client_id: str) -> _Client:
        """The client's state, created. Only ``create_plan`` calls this, and only after the client's held snapshot
        was read, so a client id with no store never leaves state behind."""
        with self._guard:
            return self._clients.setdefault(client_id, _Client())

    def _existing(self, client_id: str) -> _Client:
        """The client's state, or PLAN_NOT_FOUND (never created here: unknown ids must not grow memory)."""
        with self._guard:
            st = self._clients.get(client_id)
        if st is None:
            raise FixError("PLAN_NOT_FOUND")
        return st

    def _reserve(self, st: _Client) -> None:
        with self._guard:
            if len(st.plans) >= self._max_client or self._total >= self._max_total:
                raise FixError("FIX_STORE_FULL")
            self._total += 1

    def _release(self) -> None:
        with self._guard:
            self._total -= 1

    def _record(self, st: _Client, client_id: str, plan_id: str, step: str, event_type: str, payload: dict,
                summary: str) -> None:
        """Record on the ledger first, then append to the client's audit chain."""
        event_id = f"rrx.{plan_id}.{step}"
        try:
            self._ledger.record(event_id, event_type, client_id, payload, summary[:280])
        except LedgerNotRecorded:
            raise FixError("LEDGER_UNAVAILABLE") from None
        prev = st.audit[-1]["entry_sha256"] if st.audit else None
        entry = {"seq": len(st.audit) + 1, "event": event_type, "plan_id": plan_id, "at": _iso(self._now()),
                 "ledger_event_id": event_id, "payload_sha256": payload_sha256(payload), "prev_sha256": prev}
        entry["entry_sha256"] = P.sha256_hex(P.canonical(entry))
        st.audit.append(entry)
        st.audit_by_plan.setdefault(plan_id, []).append(entry)

    def _catalog(self, client_id: str) -> tuple[StoreCatalog, str]:
        """The held snapshot's catalog and snapshot id. StoreError (from the connector) propagates unchanged."""
        raw = self._store.snapshot(client_id)
        try:
            snap = json.loads(raw)
            if type(snap) is not dict or snap.get("client_id") != client_id or snap.get("catalog") is None:
                raise ValueError("no catalog for this client")
            catalog = StoreCatalog.model_validate_json(P.canonical(snap["catalog"]))
        except ValueError:                      # json and pydantic errors are ValueErrors: refused, never a 500
            raise FixError("SNAPSHOT_HAS_NO_CATALOG") from None
        return catalog, str(snap.get("snapshot_id"))

    @staticmethod
    def _finding(catalog: StoreCatalog, client_id: str, finding_id: str) -> Finding | None:
        return next((f for f in bsf.detect([catalog], client_id=client_id) if f.finding_id == finding_id), None)

    def _entry(self, st: _Client, plan_id: str, plan_sha256: str | None = None) -> _Entry:
        entry = st.plans.get(plan_id)
        if entry is None:
            raise FixError("PLAN_NOT_FOUND")
        if plan_sha256 is not None and (plan_sha256 != entry.plan["plan_sha256"] or not P.is_sealed(entry.plan)):
            raise FixError("PLAN_HASH_MISMATCH")
        return entry

    @staticmethod
    def _view(st: _Client, entry: _Entry) -> dict:
        pid = entry.plan["plan_id"]
        return {"plan": entry.plan, "state": entry.state, "source_snapshot_id": entry.source_snapshot_id,
                "approval": entry.approval, "approval_void": entry.approval_void,
                "voided_approvals": list(entry.voided_approvals), "applied": entry.applied,
                "audit": list(st.audit_by_plan.get(pid, ()))}

    def _store_plan(self, st: _Client, plan: dict, snapshot_id: str, event_type: str) -> _Entry:
        """Record, then store, a new plan (the caller checked its key is free)."""
        self._reserve(st)
        pid = plan["plan_id"]
        payload = {"plan_id": pid, "plan_sha256": plan["plan_sha256"], "client_id": plan["client_id"],
                   "finding_id": plan["finding_id"], "kind": plan["kind"], "case": plan["case"],
                   "parent_plan_id": plan["parent_plan_id"], "idempotency_key": plan["idempotency_key"],
                   "snapshot_sha256": plan["snapshot"]["sha256"], "source_snapshot_id": snapshot_id,
                   "step_keys": [s["idempotency_key"] for s in P.change_steps(plan)], "executes": False}
        opened = sum(1 for s in plan["steps"] if s["kind"] == "decision")
        try:
            self._record(st, plan["client_id"], pid, "created", event_type, payload,
                         f"rrx1 {plan['kind']} planned client={plan['client_id']} plan={pid} "
                         f"finding={plan['finding_id']} case={plan['case']} steps={len(plan['steps'])} "
                         f"open_decisions={opened} executes=0")
        except FixError:
            self._release()
            raise
        entry = _Entry(plan=plan, state="ready" if plan["approvable"] else "draft", source_snapshot_id=snapshot_id)
        st.plans[pid] = entry
        st.keys[plan["idempotency_key"]] = pid
        return entry

    def _void(self, st: _Client, entry: _Entry, superseded_by: str) -> None:
        """Supersede a plan; an approval it holds is voided, on the ledger first."""
        if entry.approval is not None and not entry.approval_void:
            pid = entry.plan["plan_id"]
            self._record(st, entry.plan["client_id"], pid, f"voided.{entry.approvals_made}", "rr_fix_approval_voided",
                         {"plan_id": pid, "approval_id": entry.approval["approval_id"],
                          "superseded_by": superseded_by, "reason": "superseded"},
                         f"rrx1 approval voided client={entry.plan['client_id']} plan={pid} by={superseded_by}")
            entry.approval_void = True
        entry.state = "superseded"

    # ---- create ----------------------------------------------------------------------------------------------
    def create_plan(self, client_id: str, finding_id: str, choices: dict[str, str]) -> tuple[dict, bool]:
        """A fix plan for one finding the held snapshot reproduces. Returns (view, replayed)."""
        self._catalog(client_id)                # refuses an unknown or catalog-less client before any state exists
        st = self._client(client_id)
        with st.lock:
            catalog, snapshot_id = self._catalog(client_id)
            finding = self._finding(catalog, client_id, finding_id)
            if finding is None:
                raise FixError("FINDING_NOT_IN_SNAPSHOT")
            try:
                plan = P.build_fix_plan(finding, catalog, choices)
            except P.PlanInputError as e:
                raise FixError(e.code) from None
            existing = st.keys.get(plan["idempotency_key"])
            if existing is not None and st.plans[existing].plan != plan:
                raise FixError("PLAN_KEY_CONFLICT")
            if existing is not None and st.plans[existing].state != "superseded":
                return self._view(st, st.plans[existing]), True
            current_id = st.current_fix.get(finding_id)
            current = st.plans.get(current_id) if current_id else None
            if current is not None and current.state == "applied":
                raise FixError("FINDING_HAS_APPLIED_PLAN")
            if current is not None and current.state in ("draft", "ready", "approved"):
                self._void(st, current, plan["plan_id"])
            if existing is not None:
                entry = self._reselect(st, st.plans[existing], snapshot_id)
            else:
                entry = self._store_plan(st, plan, snapshot_id, "rr_fix_plan_created")
            st.current_fix[finding_id] = plan["plan_id"]
            return self._view(st, entry), False

    def _reselect(self, st: _Client, entry: _Entry, snapshot_id: str) -> _Entry:
        """The reviewer went back to a plan a later one superseded: it is current again and needs a fresh approval
        (its earlier approval stays void, in ``voided_approvals``)."""
        plan = entry.plan
        n = entry.reselections + 1
        self._record(st, plan["client_id"], plan["plan_id"], f"reselected.{n}", "rr_fix_plan_reselected",
                     {"plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "source_snapshot_id": snapshot_id,
                      "reselection": n},
                     f"rrx1 reselected client={plan['client_id']} plan={plan['plan_id']} n={n}")
        entry.reselections, entry.source_snapshot_id = n, snapshot_id
        entry.state = "ready" if plan["approvable"] else "draft"
        return entry

    # ---- approve ---------------------------------------------------------------------------------------------
    def _check_store_now(self, client_id: str, plan: dict) -> None:
        catalog, _ = self._catalog(client_id)
        if plan["kind"] == "fix":
            finding = self._finding(catalog, client_id, plan["finding_id"])
            if finding is None:
                raise FixError("FINDING_GONE")
            if P.finding_sha256(finding) != plan["finding_sha256"]:
                raise FixError("PLAN_STALE")
        if P.stale_changes(plan, catalog):
            raise FixError("PLAN_STALE")

    def approve(self, client_id: str, plan_id: str, plan_sha256: str, approver: str,
                token: str | None) -> tuple[dict, bool]:
        """Approve a ready plan for exactly ``plan_sha256``. Returns (view, replayed)."""
        self._gate.verify(token)
        st = self._existing(client_id)
        with st.lock:
            entry = self._entry(st, plan_id, plan_sha256)
            if entry.approval is not None and not entry.approval_void:
                if entry.approval["approver"] == approver:
                    return self._view(st, entry), True
                raise FixError("APPROVAL_CONFLICT")
            if entry.state == "draft":
                raise FixError("PLAN_NOT_APPROVABLE")
            if entry.state != "ready":
                raise FixError("PLAN_STATE")
            plan = entry.plan
            keys = [s["idempotency_key"] for s in P.change_steps(plan)]
            if any(k in st.steps and st.steps[k][1] != plan_id for k in keys):
                raise FixError("STEP_ALREADY_APPLIED")
            self._check_store_now(client_id, plan)
            approved_at = _iso(self._now())
            seq = entry.approvals_made + 1      # the plan's n-th approval: part of the id, so no two are alike
            approval = {"approval_id": "rrfa1-" + P.sha256_hex(P.canonical(
                            {"plan_sha256": plan_sha256, "approver": approver, "approved_at": approved_at,
                             "seq": seq}))[:40],
                        "plan_id": plan_id, "plan_sha256": plan_sha256, "client_id": client_id,
                        "approver": approver, "approved_at": approved_at, "seq": seq}
            self._record(st, client_id, plan_id, f"approved.{seq}", "rr_fix_plan_approved",
                         approval, f"rrx1 approved client={client_id} plan={plan_id} approver={approver} "
                                   f"at={approved_at}")
            if entry.approval is not None:
                entry.voided_approvals.append(entry.approval)
            entry.approval, entry.approval_void, entry.state = approval, False, "approved"
            return self._view(st, entry), False

    # ---- applied by a person -------------------------------------------------------------------------------
    def _check_applied(self, entry: _Entry, step_keys: list[str], applied_at: datetime) -> None:
        a = entry.approval
        if (entry.state != "approved" or a is None or entry.approval_void
                or a["plan_sha256"] != entry.plan["plan_sha256"] or not P.is_sealed(entry.plan)):
            raise FixError("APPROVAL_VOID" if entry.approval_void else "PLAN_STATE")
        if sorted(step_keys) != sorted(s["idempotency_key"] for s in P.change_steps(entry.plan)):
            raise FixError("APPLIED_STEPS_MISMATCH")
        if applied_at.tzinfo is None or applied_at > self._now() + CLOCK_SKEW:
            raise FixError("APPLIED_AT_IN_FUTURE")
        approved = datetime.strptime(a["approved_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if applied_at.replace(microsecond=0) < approved:
            raise FixError("APPLIED_BEFORE_APPROVAL")

    def record_applied(self, client_id: str, plan_id: str, plan_sha256: str, step_keys: list[str], applied_by: str,
                       applied_at: datetime, token: str | None) -> tuple[dict, bool]:
        """Record that a person applied an approved plan. Returns (view with ``recheck_fix``, replayed)."""
        self._gate.verify(token)
        st = self._existing(client_id)
        with st.lock:
            entry = self._entry(st, plan_id, plan_sha256)
            body = {"plan_id": plan_id, "applied_by": applied_by, "applied_at": _iso(applied_at)}
            body_sha = P.sha256_hex(P.canonical(body))
            if entry.applied is not None:
                if entry.applied["body_sha256"] == body_sha and sorted(step_keys) == entry.applied["step_keys"]:
                    return self._applied_view(st, entry), True
                raise FixError("STEP_KEY_CONFLICT")
            self._check_applied(entry, step_keys, applied_at)
            for k in step_keys:
                prior = st.steps.get(k)
                if prior is not None and prior[1] != plan_id:
                    raise FixError("STEP_ALREADY_APPLIED")
                if prior is not None and prior[0] != body_sha:
                    raise FixError("STEP_KEY_CONFLICT")
            record = {**body, "plan_sha256": plan_sha256, "approval_id": entry.approval["approval_id"],
                      "step_keys": sorted(step_keys), "body_sha256": body_sha}
            self._record(st, client_id, plan_id, "applied", "rr_fix_plan_applied_by_human", record,
                         f"rrx1 applied by human client={client_id} plan={plan_id} kind={entry.plan['kind']} "
                         f"by={applied_by} at={body['applied_at']} steps={len(step_keys)}")
            entry.applied, entry.state = record, "applied"
            for k in step_keys:
                st.steps[k] = (body_sha, plan_id)
            if entry.plan["kind"] == "undo":
                parent = st.plans[entry.plan["parent_plan_id"]]
                parent.state = "undone"
                for s in P.change_steps(parent.plan):
                    st.steps.pop(s["idempotency_key"], None)
            return self._applied_view(st, entry), False

    def _applied_view(self, st: _Client, entry: _Entry) -> dict:
        a = entry.applied
        recheck = {"fix_id": entry.plan["plan_id"], "finding_id": entry.plan["finding_id"], "mode": "dry_run",
                   "plan_steps": P.human_steps(entry.plan), "applied_by_human": True,
                   "applied_by": a["applied_by"], "applied_at": a["applied_at"]}
        return {**self._view(st, entry), "recheck_fix": recheck}

    # ---- undo ------------------------------------------------------------------------------------------------
    def plan_undo(self, client_id: str, plan_id: str) -> tuple[dict, bool]:
        """The exact reverse plan of an applied fix plan. Returns (view, replayed)."""
        st = self._existing(client_id)
        with st.lock:
            entry = self._entry(st, plan_id)
            if entry.plan["kind"] != "fix" or entry.state not in ("applied", "undone"):
                raise FixError("PLAN_STATE")
            undo = P.build_undo_plan(entry.plan)
            existing = st.keys.get(undo["idempotency_key"])
            if existing is not None:
                if st.plans[existing].plan != undo:
                    raise FixError("PLAN_KEY_CONFLICT")
                return self._view(st, st.plans[existing]), True
            if entry.state != "applied":
                raise FixError("PLAN_STATE")
            new = self._store_plan(st, undo, entry.source_snapshot_id, "rr_fix_undo_planned")
            return self._view(st, new), False

    # ---- read ------------------------------------------------------------------------------------------------
    def get(self, client_id: str, plan_id: str) -> dict:
        """The plan, its state, approval, applied record and audit entries. Never reads the store."""
        st = self._existing(client_id)
        with st.lock:
            entry = self._entry(st, plan_id)
            return self._applied_view(st, entry) if entry.applied else self._view(st, entry)
