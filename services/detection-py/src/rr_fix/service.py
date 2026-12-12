"""The Revenue Recovery fixer's actions: plans, approvals, applied-by-human records and the audit trail (Lane B).

Nothing here writes to a store or calls one. The only outbound calls are the evidence ledger's (department ``rr_fix``):
the record of each state change, and the read of its own events (``HttpLedger.read_events``, ledger-rust
``GET /ledger/entries``). Plans are built from the client's HELD store snapshot (``StoreService.snapshot``).

The ledger is the system of record (AEGIS Revenant fix round 1, Dec 9 2026; ``rr_fix.state``). Before every action the
service reads the rr_fix events it has not seen yet (off every lock), then, under the client's lock, applies them; its
own records go through the same function once the ledger confirms them. So the guards (a finding's current plan, the
applied-and-not-undone guard, applied step keys, approval and re-selection counts, voided approvals) survive a restart
and hold across processes. A plan's content is rebuilt from the held snapshot (or, for an undo, from its parent) and
accepted only when its id and every recorded payload hash match the ledger's. Cannot read the ledger: 503
LEDGER_UNAVAILABLE, nothing changes. A ledger entry this build cannot read or that contradicts itself: 503
LEDGER_STATE_INVALID for the client it names (for every client when it names none).

One deadline per request (AEGIS rt-blackout on integration-7, Dec 11 2026, H1/R2; class C3): every public action
has ONE overall deadline, ``REQUEST_DEADLINE_S`` (10 s, the ledger client's own per-call deadline), that covers the
catch-up read, waiting for the client's lock, the record and its read-back. Every ledger call gets only what is left
(``HttpLedger`` ``budget``); a client lock that does not come free in what is left is 503 FIX_BUSY at once, so a
queued request never waits behind another's ledger wait; the catch-up stops at ``MAX_CATCHUP_PAGES`` pages or at the
deadline with 503 LEDGER_READ_INCOMPLETE (what was read is kept, never a truncated answer). So every request, the
same client's concurrent ones included, answers within one deadline plus its own CPU work (detector runs, folding),
never N x 10 s. Concurrent catch-ups read independently (no single-flight): a single-flight reader would let one
stalled connection hold every request (rt-splitsecond sx1, pinned by test_rr_fix_round7 R7c); their duplicate reads
are bounded by the deadline and the page cap per request, and the merge skips entries another reader merged.

Actions, each under the client's own lock (clients never wait on each other):

- ``create_plan(client, finding_id, choices)``: the held snapshot must reproduce the finding; builds the plan
  (``rr_fix.plan``), records ``rr_fix_plan_created``. The same request again is a replay. Same plan idempotency key
  with a different body: PLAN_KEY_CONFLICT. A new plan for a finding SUPERSEDES its current plan; a live approval of
  that plan is voided first (``rr_fix_approval_voided``). A finding whose plan was applied and not undone refuses a new
  plan (FINDING_HAS_APPLIED_PLAN). Asking again for a superseded plan RE-SELECTS it (``rr_fix_plan_reselected``).
  Asking again for an undone plan is PLAN_UNDONE: an undone plan is final (see "Undone" below).
- ``approve(client, plan_id, plan_sha256, approver, token)``: deny by default. The token first; then the plan must hash
  to ``plan_sha256`` and match the store NOW, before anything else (a replayed approval included): a fix plan must be
  exactly what the live held snapshot builds with the same choices (every option's precondition, the touched objects,
  the finding: PLAN_STALE / FINDING_GONE otherwise); an undo plan's changed fields must be at its recorded values.
  Then the same approver again is a replay, another is APPROVAL_CONFLICT; the plan must be ``ready`` with no change
  already applied under another plan.
- ``record_applied(...)``: a person says they applied the approved plan. Needs the token, the live approval of exactly
  this hash, the plan's step keys, a sane ``applied_at``, and a held snapshot that shows either the plan's pre-change
  store (the approval check again) or every change already in place (the person's change, synced): anything else is
  PLAN_STALE. The answer carries ``recheck_fix`` (Lane C's ``FixRecord``).
- ``plan_undo(client, plan_id)``: the exact reverse plan of an applied fix plan (``rr_fix_undo_planned``).

Undone (AEGIS rt-counterfeit, Dec 11 2026): a fix plan whose undo was recorded applied is final. Create (the same
request), approve and applied of it are 409 PLAN_UNDONE, before any store check or replay, and write nothing; its view
keeps the applied record as history but carries no ``recheck_fix`` (nothing it changed is in place). The undo request
for it still answers the undo plan. Another automatable option for the finding is a new plan, as usual.

Record-first, then read back (AEGIS Revenant fix round 2): ledger-rust has no conditional append, so after every
write the service reads the ledger up to and including its own event and answers from the fold (``rr_fix.state``),
which judges each event against the events BEFORE it in seq order. An event that lost a race (another process's event
landed first and made it invalid) is inert: the action answers 409 with the fold's reason and ``ledger_event``, never
success. So the applied record a person sees confirmed is exactly the one the fold accepts, in every process and after
every restart. A write whose answer is lost (or refused 409 because the event id is taken) is read back the same way:
the same event is the answer; another event under that id is folded and the action decided again against it.

Undo (``approve`` and ``record_applied`` of an undo plan) also runs the whole broken-store-flow detector on the live
held snapshot with and without the undo: a finding only the undone store has, other than the fix's own finding, is
409 UNDO_WOULD_BREAK listing each one (``would_break``).

Store errors (``StoreError`` from the held-snapshot read) propagate unchanged; api.py answers them with the store
connector's own code on every fixer route, GET included.

Disclosed limits: after a restart a plan whose content the held snapshot can no longer rebuild (the store moved) is
PLAN_STALE for every action, ``get`` included; caps per client and in all (FIX_STORE_FULL); approvals do not expire;
the approval token is one shared secret (rr_fix.gate).
"""

from __future__ import annotations

import contextlib
import json
import math
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol, TypeVar

from agents import broken_store_flows as bsf
from store_connector.ledger import Ledger, LedgerNotRecorded, LedgerUnreadable, call_within, takes_budget
from zbm_schema import Finding
from zbm_schema.catalog import StoreCatalog

from . import plan as P
from . import state as S
from .errors import FixError
from .gate import ApprovalGate

DEPARTMENT = S.DEPARTMENT
MAX_PLANS_PER_CLIENT = 10_000
MAX_PLANS = 50_000
CLOCK_SKEW = timedelta(seconds=60)
READ_PAGE = 1000
REQUEST_DEADLINE_S = 10.0       # one request's overall deadline: catch-up, lock wait, record and read-back
MAX_CATCHUP_PAGES = 120         # pages one request's catch-up reads at most (as rr_recheck's MAX_SYNC_PAGES)
STATES = ("draft", "ready", "approved", "applied", "undone", "superseded")
T = TypeVar("T")


class SnapshotSource(Protocol):
    """What the fixer needs from the store connector: the held snapshot's JSON (no outbound call)."""

    def snapshot(self, client_id: str) -> bytes: ...


class _Moved(Exception):
    """The ledger holds another event under the id this action wrote: decide again against it."""


class _Unreadable:
    """A pending marker: the ledger holds an rr_fix entry of this client that this build cannot read."""

    __slots__ = ()


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _applied_iso(applied_at: datetime) -> str:
    """A person's ``applied_at`` as ledger text. Its UTC form outside datetime's range (year 1..9999) is
    APPLIED_AT_OUT_OF_RANGE (422), never an OverflowError (AEGIS rt-gremlin, Dec 11 2026; the route's model refuses
    it first, this guards every other caller)."""
    try:
        return _iso(applied_at)
    except (OverflowError, ValueError):
        raise FixError("APPLIED_AT_OUT_OF_RANGE") from None


class FixPlanService:
    """Plans, approvals, applied records and undo for broken-store-flow findings. Thread-safe per client."""

    def __init__(self, *, store: SnapshotSource, ledger: Ledger, gate: ApprovalGate,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 max_per_client: int = MAX_PLANS_PER_CLIENT, max_total: int = MAX_PLANS,
                 deadline_s: float | None = None) -> None:
        d = REQUEST_DEADLINE_S if deadline_s is None else deadline_s
        if type(d) not in (int, float) or not math.isfinite(d) or d <= 0:
            raise ValueError("deadline_s must be a finite number of seconds above 0")
        self._deadline_s = float(d)
        self._req = threading.local()                # this thread's request: its deadline (monotonic end)
        self._store = store
        self._ledger = ledger
        self._gate = gate
        self._now = now
        self._max_client = max_per_client
        self._max_total = max_total
        self._guard = threading.Lock()
        self._clients: dict[str, S.Client] = {}
        self._total = 0
        self._sync_lock = threading.Lock()
        self._cursor: int | None = None              # seq of the last rr_fix ledger entry read
        self._pending: dict[str, list[S.Event | _Unreadable]] = {}  # client id -> entries read, not yet folded

    def __repr__(self) -> str:
        return f"FixPlanService(gate={self._gate!r})"

    # ---- one deadline per request ---------------------------------------------------------------------------------
    @contextlib.contextmanager
    def _request(self):
        """This thread's request deadline: set by the outermost call, shared by every nested one."""
        if getattr(self._req, "end", None) is not None:
            yield
            return
        self._req.end = time.monotonic() + self._deadline_s
        try:
            yield
        finally:
            self._req.end = None

    def _left(self) -> float:
        """Seconds left on this thread's request deadline (inside ``_request``)."""
        return self._req.end - time.monotonic()

    # ---- the ledger: read, apply, write --------------------------------------------------------------------------
    def _catch_up(self) -> None:
        """Read every rr_fix event after the cursor into ``_pending`` (fail closed), within the request's deadline.

        The ledger is read OFF every lock (AEGIS rt-blackout, Dec 11 2026: one client's slow ledger read held every
        other client; integration-7 H1: and the same client's queued requests): each page is read from where this reader
        is, checked for seq order on its own, and only then merged under ``_sync_lock``, which skips what another reader
        already merged (the ledger is append-only, so an entry's seq names it). Each page gets only what is left of the
        request's deadline and, with a client that cuts a page at its budget, is started only with at least as much time
        left as the last page took (a page cut at the deadline is wasted); past the deadline or ``MAX_CATCHUP_PAGES``
        pages: 503 LEDGER_READ_INCOMPLETE with what was read kept (never a truncated read taken as the end)."""
        with self._request():
            self._read_to_end()

    def _read_to_end(self) -> None:
        with self._sync_lock:
            after = self._cursor
        cuts = takes_budget(self._ledger.read_events)
        pages, last = 0, 0.0
        while True:
            left = self._left()
            if pages >= MAX_CATCHUP_PAGES or left <= 0 or left < last:
                raise FixError("LEDGER_READ_INCOMPLETE")
            started = time.monotonic()
            try:
                page = call_within(self._ledger.read_events, left, after, READ_PAGE)
            except (LedgerUnreadable, ValueError):
                raise FixError("LEDGER_UNAVAILABLE") from None
            pages += 1
            last = time.monotonic() - started if cuts else 0.0
            parsed = []
            for raw in page:
                item, client_id, seq = self._parse(raw)
                if after is not None and seq <= after:          # the ledger answered out of seq order
                    raise FixError("LEDGER_STATE_INVALID")
                parsed.append((item, client_id, seq))
                after = seq
            with self._sync_lock:
                for item, client_id, seq in parsed:
                    if self._cursor is None or seq > self._cursor:  # not merged yet by another reader
                        self._pending.setdefault(client_id, []).append(item)
                        self._cursor = seq
            if len(page) < READ_PAGE:
                return

    @staticmethod
    def _parse(raw: object) -> tuple[S.Event | _Unreadable, str, int]:
        """One rr_fix entry: (event or unreadable marker, its client, its seq). An entry that names no well-formed
        client and seq fails closed for every client: LEDGER_STATE_INVALID."""
        try:
            ev = S.parse_entry(raw)
            return ev, ev.client_id, ev.seq
        except S.LedgerStateError:
            named = S.unreadable_client(raw)
            if named is None:
                raise FixError("LEDGER_STATE_INVALID") from None
            return _Unreadable(), named[0], named[1]

    def _apply(self, st: S.Client, ev: S.Event | _Unreadable) -> None:
        if isinstance(ev, _Unreadable):
            st.broken = True
            raise FixError("LEDGER_STATE_INVALID")
        try:
            new = S.apply_event(st, ev)
            e = st.plans.get(ev.plan_id)
            if e is not None and e.plan is not None:
                S.verify(e)
        except S.LedgerStateError:
            st.broken = True
            raise FixError("LEDGER_STATE_INVALID") from None
        if new and ev.step == "created" and ev.event_id not in st.inert:
            with self._guard:
                self._total += 1

    def _drain(self, st: S.Client, client_id: str) -> None:
        with self._sync_lock:
            events = self._pending.pop(client_id, [])
        for ev in events:
            self._apply(st, ev)

    def _write(self, st: S.Client, client_id: str, plan_id: str, step: str, n: int, summary: str,
               payload: dict) -> None:
        """Record one event, then read the ledger back up to and including it and answer from the fold.

        The ledger has no conditional append: another process may have written between this action's catch-up and
        this write, so only the event's position decides. The event folded inert (another event before it decided
        otherwise): FixError with the fold's reason and the event (``ledger_event``), never a success. A lost or
        refused answer is read back the same way: the same event is the answer; another event under that id is
        _Moved (decide again against it); no event: LEDGER_UNAVAILABLE."""
        ev = S.make(client_id, plan_id, step, n, summary, payload, _iso(self._now()))
        left = self._left()
        if left <= 0:                                   # no time left on the request: nothing is written
            raise FixError("LEDGER_UNAVAILABLE")
        with contextlib.suppress(LedgerNotRecorded):    # recorded or not: the read-back below decides
            call_within(self._ledger.record, left, ev.event_id, ev.event_type, client_id, payload, summary)
        self._catch_up()
        self._drain(st, client_id)
        have = st.seen.get(ev.event_id)
        if have is None:
            raise FixError("LEDGER_UNAVAILABLE")
        if (have.event_type, have.summary, have.payload_sha256) != (ev.event_type, ev.summary, ev.payload_sha256):
            raise _Moved()
        inert = st.inert.get(ev.event_id)
        if inert is not None:
            raise FixError(inert.reason, {"ledger_event": inert.as_dict()})

    def _locked(self, st: S.Client, client_id: str, action: Callable[[], T]) -> T:
        """Run ``action`` under the client's lock on state caught up with the ledger; once more if it moved.

        The catch-up runs BEFORE the lock (integration-7 H1): it reads up to at least every entry the ledger held when
        this request began, so the state drained under the lock is at least that current; anything later is judged
        by the record-then-read-back fold (an action decided on older state is inert: 409, never a success). The lock
        is waited for only for what is left of the request's deadline (FIX_BUSY at once past it), and is held across
        ledger calls only within that deadline."""
        with self._request():
            if st.broken:
                raise FixError("LEDGER_STATE_INVALID")
            self._catch_up()
            if not st.lock.acquire(timeout=max(0.0, self._left())):
                raise FixError("FIX_BUSY")
            try:
                for attempt in (1, 2):
                    if st.broken:
                        raise FixError("LEDGER_STATE_INVALID")
                    if attempt == 2:
                        self._catch_up()
                    self._drain(st, client_id)
                    try:
                        return action()
                    except _Moved:
                        if attempt == 2:
                            raise FixError("LEDGER_STATE_INVALID") from None
                raise FixError("LEDGER_STATE_INVALID")
            finally:
                st.lock.release()

    # ---- plumbing ------------------------------------------------------------------------------------------------
    def _client(self, client_id: str) -> S.Client:
        """The client's state, created. Called by ``create_plan`` after the held snapshot was read, or when the
        ledger holds events for the client: a client id with neither never leaves state behind."""
        with self._guard:
            return self._clients.setdefault(client_id, S.Client())

    def _existing(self, client_id: str) -> S.Client:
        """The client's state (from the ledger after a restart), or PLAN_NOT_FOUND."""
        with self._guard:
            st = self._clients.get(client_id)
        if st is not None:
            return st
        self._catch_up()
        # Pending first, then the clients (AEGIS rt-splitsecond sx1, Dec 11 2026): the catch-up read is off the locks,
        # so a concurrent first request may have created this client and drained its pending events meanwhile. _drain
        # pops pending entries only for a client _client already created, so a client absent from both is unknown.
        with self._sync_lock:
            known = client_id in self._pending
        if not known:
            with self._guard:
                st = self._clients.get(client_id)
            if st is None:
                raise FixError("PLAN_NOT_FOUND")
            return st
        return self._client(client_id)

    def _reserve(self, st: S.Client) -> None:
        with self._guard:
            if len(st.plans) >= self._max_client or self._total >= self._max_total:
                raise FixError("FIX_STORE_FULL")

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

    def _attach(self, st: S.Client, e: S.Entry, plan: dict, snapshot_id: str | None) -> None:
        """Give a ledger-known plan its content: the same id, and every recorded payload hash recomputes."""
        if plan["plan_id"] != e.plan_id:
            raise FixError("PLAN_STALE")
        e.plan, e.source_snapshot_id = plan, snapshot_id
        try:
            S.verify(e)
        except S.LedgerStateError:
            e.plan = None
            st.broken = True
            raise FixError("LEDGER_STATE_INVALID") from None

    def _restore(self, st: S.Client, client_id: str, e: S.Entry) -> None:
        """Rebuild a plan's content: a fix plan from the held snapshot with its recorded choice, an undo plan from
        its parent. The store moved so far that it builds another plan: PLAN_STALE."""
        if e.kind == "undo":
            parent = self._entry(st, client_id, e.parent)
            self._attach(st, e, P.build_undo_plan(parent.plan), parent.source_snapshot_id)
            return
        catalog, snapshot_id = self._catalog(client_id)
        finding = self._finding(catalog, client_id, e.finding_id)
        if finding is None:
            raise FixError("PLAN_STALE")
        try:
            plan = P.build_fix_plan(finding, catalog, e.choices)
        except P.PlanInputError:
            raise FixError("PLAN_STALE") from None
        self._attach(st, e, plan, snapshot_id)

    def _entry(self, st: S.Client, client_id: str, plan_id: str, plan_sha256: str | None = None) -> S.Entry:
        e = st.plans.get(plan_id)
        if e is None:
            raise FixError("PLAN_NOT_FOUND")
        if e.plan is None:
            self._restore(st, client_id, e)
        if plan_sha256 is not None and (plan_sha256 != e.plan["plan_sha256"] or not P.is_sealed(e.plan)):
            raise FixError("PLAN_HASH_MISMATCH")
        return e

    @staticmethod
    def _view(st: S.Client, e: S.Entry) -> dict:
        last = e.approvals[-1] if e.approvals else None
        view = {"plan": e.plan, "state": S.state_of(st, e), "source_snapshot_id": e.source_snapshot_id,
                "approval": S.approval_view(e, last) if last else None, "approval_void": e.approval_void,
                "voided_approvals": [S.approval_view(e, a) for a in e.approvals[:-1]],
                "applied": S.applied_view(e) if e.applied else None,
                "inert_events": [i.as_dict() for i in e.inert],
                "audit": [a for a in st.audit if a["plan_id"] == e.plan_id]}
        if e.applied is not None and not e.undone:  # an undone fix has nothing in place for the re-check to confirm
            a = e.applied
            view["recheck_fix"] = {"fix_id": e.plan_id, "finding_id": e.finding_id, "mode": "dry_run",
                                   "plan_steps": P.human_steps(e.plan), "applied_by_human": True,
                                   "applied_by": a.applied_by, "applied_at": a.applied_at}
        return view

    # ---- the store check -----------------------------------------------------------------------------------------
    def _matches(self, client_id: str, catalog: StoreCatalog, plan: dict) -> None:
        """The live snapshot still yields exactly this plan (fix: rebuilt with the same choices and equal, so every
        option's precondition, every touched object and the finding are re-checked; undo: the changed fields are at
        the recorded values, and the undo breaks nothing else). FINDING_GONE / PLAN_STALE / UNDO_WOULD_BREAK
        otherwise."""
        if plan["kind"] != "fix":
            if P.stale_changes(plan, catalog):
                raise FixError("PLAN_STALE")
            self._undo_safe(client_id, catalog, plan, in_place=False)
            return
        finding = self._finding(catalog, client_id, plan["finding_id"])
        if finding is None:
            raise FixError("FINDING_GONE")
        try:
            again = P.build_fix_plan(finding, catalog, plan["choices"])
        except P.PlanInputError:
            raise FixError("PLAN_STALE") from None
        if again != plan:
            raise FixError("PLAN_STALE")

    def _check_store_now(self, client_id: str, plan: dict) -> None:
        """The approval-time store check, on the held snapshot."""
        catalog, _ = self._catalog(client_id)
        self._matches(client_id, catalog, plan)

    def _check_store_at_applied(self, client_id: str, plan: dict) -> None:
        """At applied: the held snapshot is the plan's pre-change store, or shows every change in place."""
        catalog, _ = self._catalog(client_id)
        try:
            self._matches(client_id, catalog, plan)
            return
        except FixError as e:
            if e.code not in ("FINDING_GONE", "PLAN_STALE"):
                raise
        if P.changes_not_in_place(plan, catalog):
            raise FixError("PLAN_STALE")
        if plan["kind"] == "undo":
            self._undo_safe(client_id, catalog, plan, in_place=True)

    @staticmethod
    def _undo_safe(client_id: str, catalog: StoreCatalog, plan: dict, *, in_place: bool) -> None:
        """An undo must not create a broken-store-flow finding that the store does not have without it.

        The whole detector runs on the live held snapshot twice: as the store is without the undo and as it is with
        it (``in_place``: the snapshot already shows the undo, so "without" is simulated; otherwise "with" is). Every
        finding only the "with" store has, other than the fix's own finding (which an undo brings back by design), is
        listed in UNDO_WOULD_BREAK. A store changed since the fix (e.g. a new menu link to the product the fix made
        live) is judged as it is NOW, not as the fix plan's snapshot recorded it."""
        if in_place:
            without, with_undo = P.with_change_values(catalog, plan, "current_value"), catalog
        else:
            without, with_undo = catalog, P.with_change_values(catalog, plan, "proposed_value")
        had = {(f.methodology_id, f.entity_id) for f in bsf.detect([without], client_id=client_id)}
        own = (plan["methodology_id"], P.finding_entity(plan))
        new = sorted({(f.methodology_id, f.entity_id) for f in bsf.detect([with_undo], client_id=client_id)
                      if f.finding_id != plan["finding_id"]} - had - {own})
        if new:
            raise FixError("UNDO_WOULD_BREAK",
                           {"would_break": [{"finding_kind": m, "entity_id": e} for m, e in new]})

    # ---- create ----------------------------------------------------------------------------------------------
    def create_plan(self, client_id: str, finding_id: str, choices: dict[str, str]) -> tuple[dict, bool]:
        """A fix plan for one finding the held snapshot reproduces. Returns (view, replayed)."""
        with self._request():
            self._catalog(client_id)            # refuses an unknown or catalog-less client before any state exists
            st = self._client(client_id)
            return self._locked(st, client_id, lambda: self._create(st, client_id, finding_id, choices))

    def _create(self, st: S.Client, client_id: str, finding_id: str, choices: dict[str, str]) -> tuple[dict, bool]:
        catalog, snapshot_id = self._catalog(client_id)
        finding = self._finding(catalog, client_id, finding_id)
        if finding is None:
            raise FixError("FINDING_NOT_IN_SNAPSHOT")
        try:
            plan = P.build_fix_plan(finding, catalog, choices)
        except P.PlanInputError as e:
            raise FixError(e.code) from None
        existing = st.plans.get(st.keys.get(plan["idempotency_key"], ""))
        if existing is not None:
            if existing.plan_id != plan["plan_id"]:
                raise FixError("PLAN_KEY_CONFLICT")
            if existing.plan is None:
                self._attach(st, existing, plan, snapshot_id)
            if existing.undone:
                raise FixError("PLAN_UNDONE")
            if S.state_of(st, existing) != "superseded":
                return self._view(st, existing), True
        current = st.plans.get(st.current_fix.get(finding_id, ""))
        if current is not None and S.state_of(st, current) == "applied":
            raise FixError("FINDING_HAS_APPLIED_PLAN")
        voided = current is not None and S.state_of(st, current) == "approved"
        if voided:
            last = current.approvals[-1]
            self._write(st, client_id, current.plan_id, "voided", last.n,
                        f"rrx2 voided n={last.n} by={plan['plan_id']}",
                        S.void_payload(current.plan_id, last, plan["plan_id"]))
        try:
            if existing is not None:
                n = existing.next_n("reselected")
                self._write(st, client_id, existing.plan_id, "reselected", n, f"rrx2 reselected n={n}",
                            S.reselect_payload(existing.plan, n))
                existing.source_snapshot_id = snapshot_id
                return self._view(st, existing), False
            return self._view(st, self._store_plan(st, client_id, plan, snapshot_id)), False
        except FixError as e:
            if voided and e.code == "LEDGER_UNAVAILABLE":
                raise FixError("PLAN_NOT_STORED_APPROVAL_VOIDED") from None
            raise

    def _store_plan(self, st: S.Client, client_id: str, plan: dict, snapshot_id: str | None) -> S.Entry:
        """Record a new plan, then give the ledger's entry its content."""
        self._reserve(st)
        self._write(st, client_id, plan["plan_id"], "created", 0, S.created_summary(plan), S.created_payload(plan))
        e = st.plans[plan["plan_id"]]
        if e.plan is None:
            self._attach(st, e, plan, snapshot_id)
        return e

    # ---- approve ---------------------------------------------------------------------------------------------
    def approve(self, client_id: str, plan_id: str, plan_sha256: str, approver: str,
                token: str | None) -> tuple[dict, bool]:
        """Approve a ready plan for exactly ``plan_sha256``. Returns (view, replayed)."""
        self._gate.verify(token)
        with self._request():
            st = self._existing(client_id)
            return self._locked(st, client_id, lambda: self._approve(st, client_id, plan_id, plan_sha256, approver))

    def _approve(self, st: S.Client, client_id: str, plan_id: str, plan_sha256: str,
                 approver: str) -> tuple[dict, bool]:
        e = self._entry(st, client_id, plan_id, plan_sha256)
        if e.undone:                                 # final: never a replayed "yes" (AEGIS rt-counterfeit, Dec 11)
            raise FixError("PLAN_UNDONE")
        self._check_store_now(client_id, e.plan)     # before the replay branch: a replay is not a stale "yes"
        live = e.live_approval
        if live is not None:
            if live.approver == approver:
                return self._view(st, e), True
            raise FixError("APPROVAL_CONFLICT")
        state = S.state_of(st, e)
        if state == "draft":
            raise FixError("PLAN_NOT_APPROVABLE")
        if state != "ready":
            raise FixError("PLAN_STATE")
        keys = [s["idempotency_key"] for s in P.change_steps(e.plan)]
        if any(k in st.steps and st.steps[k][1] != plan_id for k in keys):
            raise FixError("STEP_ALREADY_APPLIED")
        n = e.next_n("approved")                     # after every approval event on the ledger: part of the id
        at = _iso(self._now())
        self._write(st, client_id, plan_id, "approved", n, f"rrx2 approved n={n} by={approver} at={at}",
                    S.approval_record(e.plan, approver, at, n))
        return self._view(st, e), False

    # ---- applied by a person -------------------------------------------------------------------------------
    def _check_applied(self, st: S.Client, e: S.Entry, step_keys: list[str], applied_at: datetime) -> None:
        a = e.live_approval
        if S.state_of(st, e) != "approved" or a is None or not P.is_sealed(e.plan):
            raise FixError("APPROVAL_VOID" if e.approval_void else "PLAN_STATE")
        if sorted(step_keys) != sorted(s["idempotency_key"] for s in P.change_steps(e.plan)):
            raise FixError("APPLIED_STEPS_MISMATCH")
        if applied_at.tzinfo is None or applied_at > self._now() + CLOCK_SKEW:
            raise FixError("APPLIED_AT_IN_FUTURE")
        approved = datetime.strptime(a.at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if applied_at.replace(microsecond=0) < approved:
            raise FixError("APPLIED_BEFORE_APPROVAL")

    def record_applied(self, client_id: str, plan_id: str, plan_sha256: str, step_keys: list[str], applied_by: str,
                       applied_at: datetime, token: str | None) -> tuple[dict, bool]:
        """Record that a person applied an approved plan. Returns (view with ``recheck_fix``, replayed)."""
        self._gate.verify(token)
        with self._request():
            st = self._existing(client_id)
            return self._locked(st, client_id, lambda: self._record_applied(
                st, client_id, plan_id, plan_sha256, step_keys, applied_by, applied_at))

    def _record_applied(self, st: S.Client, client_id: str, plan_id: str, plan_sha256: str, step_keys: list[str],
                        applied_by: str, applied_at: datetime) -> tuple[dict, bool]:
        e = self._entry(st, client_id, plan_id, plan_sha256)
        if e.undone:
            raise FixError("PLAN_UNDONE")
        at = _applied_iso(applied_at)
        body_sha = S.applied_body_sha(plan_id, applied_by, at)
        if e.applied is not None:
            same = S.applied_body_sha(plan_id, e.applied.applied_by, e.applied.applied_at) == body_sha
            if same and sorted(step_keys) == e.applied.step_keys:
                return self._view(st, e), True
            raise FixError("STEP_KEY_CONFLICT")
        self._check_applied(st, e, step_keys, applied_at)
        self._check_store_at_applied(client_id, e.plan)
        if any(k in st.steps for k in step_keys):       # held keys belong to applied, not-undone plans: never this one
            raise FixError("STEP_ALREADY_APPLIED")
        live = e.live_approval                        # the claim binds THIS approval (the fold checks it is live)
        n = e.next_n("applied")                      # after every applied event on the ledger, inert ones included
        self._write(st, client_id, plan_id, "applied", n,
                    f"rrx2 applied n={n} ap={live.n} by={applied_by} at={at} sk={','.join(sorted(step_keys))}",
                    S.applied_record(e.plan, S.approval_view(e, live)["approval_id"], applied_by, at, step_keys))
        return self._view(st, e), False

    # ---- undo ------------------------------------------------------------------------------------------------
    def plan_undo(self, client_id: str, plan_id: str) -> tuple[dict, bool]:
        """The exact reverse plan of an applied fix plan. Returns (view, replayed)."""
        with self._request():
            st = self._existing(client_id)
            return self._locked(st, client_id, lambda: self._undo(st, client_id, plan_id))

    def _undo(self, st: S.Client, client_id: str, plan_id: str) -> tuple[dict, bool]:
        e = self._entry(st, client_id, plan_id)
        state = S.state_of(st, e)
        if e.kind != "fix" or state not in ("applied", "undone"):
            raise FixError("PLAN_STATE")
        undo = P.build_undo_plan(e.plan)
        existing = st.plans.get(st.keys.get(undo["idempotency_key"], ""))
        if existing is not None:
            if existing.plan_id != undo["plan_id"]:
                raise FixError("PLAN_KEY_CONFLICT")
            if existing.plan is None:
                self._attach(st, existing, undo, e.source_snapshot_id)
            return self._view(st, existing), True
        if state != "applied":
            raise FixError("PLAN_STATE")
        return self._view(st, self._store_plan(st, client_id, undo, e.source_snapshot_id)), False

    # ---- read ------------------------------------------------------------------------------------------------
    def get(self, client_id: str, plan_id: str) -> dict:
        """The plan, its state, approval, applied record and audit entries. Reads the store only to rebuild a plan's
        content after a restart."""
        with self._request():
            st = self._existing(client_id)
            return self._locked(st, client_id, lambda: self._view(st, self._entry(st, client_id, plan_id)))
