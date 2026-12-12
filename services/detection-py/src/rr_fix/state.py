"""The fixer's durable state: rr_fix ledger events, their machine-readable summaries, and the state they build.

AEGIS Revenant fix rounds 1 and 2 (Dec 9 2026). The evidence ledger (department ``rr_fix``) is the system of
record. It keeps each event's payload SHA-256 and a summary of at most 280 printable ASCII characters, never the
payload. Every fact a later process needs to rebuild the guards is therefore in the summary, in a fixed form
(``rrx2``), and every state change, whether this process wrote it or read it back from the ledger, goes through ONE
function (``apply_event``), in ledger order.
Process memory is a cache of what the ledger says.

Event ids (subject: the client id): ``rrx.<plan_id>.created`` | ``.approved.<n>`` | ``.voided.<n>`` |
``.reselected.<n>`` | ``.applied.<n>``. Summaries:

    rrx2 created k=<fix|undo> f=<finding_id> o=<option|-> par=<parent plan id|-> ik=<plan idempotency key>
    rrx2 approved n=<n> by=<approver> at=<YYYY-MM-DDTHH:MM:SSZ>
    rrx2 voided n=<n of the voided approval> by=<superseding plan id>
    rrx2 reselected n=<n>
    rrx2 applied n=<n> ap=<n of the approval it was made under> by=<applied_by> at=<YYYY-MM-DDTHH:MM:SSZ>
         sk=<step key>[,<step key>...]

Applied claims are numbered like approvals (AEGIS Revenant round 3, fix round 5, Dec 9 2026): an inert applied event
never holds the id a later, valid claim needs. Each names the approval it was made under (``ap``), and the payload
binds that approval's id.

Ledger order is the only truth (AEGIS Revenant fix round 2, Dec 9 2026). ledger-rust has no conditional append, so
two processes can each check the state, then write, and their events land in either order. The fold therefore judges
every event against the state produced by the events BEFORE it in seq order, never against what its writer believed:

- created (fix): the plan is known; it becomes its finding's current plan unless the finding's current plan is applied
  and not undone (then it is inert: FINDING_HAS_APPLIED_PLAN, and only a later re-selection can make it current).
  created (undo): only for a parent that is applied and not undone.
- approved: only for a plan that is ``ready`` at that position (current, approvable, no live approval).
- voided: only the plan's live approval, and only while the plan is not applied.
- reselected: only a superseded fix plan whose finding is not locked by an applied plan.
- applied: only a plan that is ``approved`` at that position UNDER THE APPROVAL THE CLAIM NAMES (``ap`` is the live
  approval there; a claim made under an approval that was voided or ended before it landed is inert APPROVAL_VOID,
  even when the plan was approved again since), whose step keys no other applied plan holds.
- A plan that stops being current loses its live approval (``Entry.ended``) even when no ``voided`` event was written
  (a racing supersede): an approval is for a current plan only and never comes back with a re-selection.

An event invalid at its position is INERT: kept in ``Client.inert`` and on its plan with a reason code, shown in the
plan view and the audit trail, and without any effect. It is never fatal for the client. Every process and every
restart folds the same events in the same order, so all of them agree; the writer of an event reads the ledger back
up to and including its own event and answers from this fold (rr_fix.service), so the applied record a person sees
confirmed is exactly the one the fold accepts.

A plan's content is not on the ledger. It is rebuilt (``build_fix_plan`` from the held snapshot with the recorded
choice, or ``build_undo_plan`` from the parent) and accepted only when its id (its content hash) is the ledger's and
every accepted payload hash recomputes from it (``verify``). State is derived, never stored:
undone > applied > superseded (a fix plan that is not its finding's current plan) > approved (the last accepted
approval is not voided or ended) > ready / draft.

An rr_fix entry this build cannot read, or one that contradicts itself, is ``LedgerStateError``: the caller fails
closed for the client that entry names (``unreadable_client``), or for every client when it names none. Pure: no
clock, no network.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from store_connector.ledger import payload_sha256
from zbm_schema.limits import ID_MAX_CHARS

from . import plan as P

DEPARTMENT = "rr_fix"
SUMMARY_MAX = 280
EV_CREATED = "rr_fix_plan_created"
EV_UNDO = "rr_fix_undo_planned"
EV_APPROVED = "rr_fix_plan_approved"
EV_VOIDED = "rr_fix_approval_voided"
EV_RESELECTED = "rr_fix_plan_reselected"
EV_APPLIED = "rr_fix_plan_applied_by_human"
_N = r"[1-9][0-9]{0,5}"
_PID = r"rrfp1-[0-9a-f]{40}"
_REF = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}"
_AT = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
_KEY = r"[0-9a-f]{32}"
_EVENT_ID = re.compile(rf"rrx\.({_PID})\.(created|(approved|voided|reselected|applied)\.({_N}))")
_SUMMARIES = {
    "created": re.compile(rf"rrx2 created k=(fix|undo) f=(rrf1-[0-9a-f]{{40}}) o=(-|[a-z][a-z0-9_]{{0,39}}) "
                          rf"par=(-|{_PID}) ik=({_KEY})"),
    "approved": re.compile(rf"rrx2 approved n=({_N}) by=({_REF}) at=({_AT})"),
    "voided": re.compile(rf"rrx2 voided n=({_N}) by=({_PID})"),
    "reselected": re.compile(rf"rrx2 reselected n=({_N})"),
    "applied": re.compile(rf"rrx2 applied n=({_N}) ap=({_N}) by=({_REF}) at=({_AT}) sk=({_KEY}(?:,{_KEY}){{0,7}})"),
}
_TYPES = {"approved": EV_APPROVED, "voided": EV_VOIDED, "reselected": EV_RESELECTED, "applied": EV_APPLIED}
_SHA = re.compile(r"[0-9a-f]{64}")
_CLIENT = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._:-]{{0,{ID_MAX_CHARS - 1}}}")      # zbm_schema ClientId


class LedgerStateError(Exception):
    """An rr_fix ledger entry this build cannot read, or one that contradicts what was already read."""


@dataclass(frozen=True)
class Event:
    """One rr_fix event: what is (or will be) on the ledger, parsed. ``fields`` are the summary's values."""

    event_id: str
    event_type: str
    client_id: str
    plan_id: str
    step: str                   # created / approved / voided / reselected / applied
    n: int                      # the event id's <n> (0 for created)
    summary: str
    payload_sha256: str
    fields: tuple
    at: str                     # when it was recorded (the ledger's recorded_at, or this process's clock)
    seq: int | None = None      # the ledger's seq (None: written by this process, not read back yet)


def parse(event_id: str, event_type: str, client_id: str, summary: str, payload_sha: str, at: str,
          seq: int | None = None) -> Event:
    """An event from its ledger fields, or LedgerStateError."""
    m_id = _EVENT_ID.fullmatch(event_id)
    if m_id is None or not _SHA.fullmatch(payload_sha) or len(summary) > SUMMARY_MAX:
        raise LedgerStateError("an rr_fix event is not in a format this build reads")
    pid, step, n = m_id.group(1), m_id.group(3) or m_id.group(2), m_id.group(4)
    m = _SUMMARIES[step].fullmatch(summary)
    if m is None:
        raise LedgerStateError("an rr_fix event summary is not in a format this build reads")
    fields = m.groups()
    want = (EV_CREATED if fields[0] == "fix" else EV_UNDO) if step == "created" else _TYPES[step]
    if event_type != want or (n is not None and fields[0] != n):
        raise LedgerStateError("an rr_fix event's type, id and summary disagree")
    return Event(event_id, event_type, client_id, pid, step, int(n) if n else 0, summary, payload_sha, fields, at,
                 seq)


def parse_entry(entry: object) -> Event:
    """One ``GET /ledger/entries`` entry of department rr_fix, or LedgerStateError."""
    if not isinstance(entry, dict) or entry.get("kind") != "event" or entry.get("department") != DEPARTMENT:
        raise LedgerStateError("an rr_fix ledger entry is not an rr_fix event")
    seq = entry.get("seq")
    keys = ("event_id", "event_type", "subject_id", "summary", "payload_sha256", "recorded_at")
    values = [entry.get(k) for k in keys]
    if type(seq) is not int or seq < 0 or not all(isinstance(v, str) for v in values):
        raise LedgerStateError("an rr_fix ledger entry is malformed")
    event_id, event_type, client_id, summary, payload_sha, at = values
    return parse(event_id, event_type, client_id, summary, payload_sha, at, seq)


def unreadable_client(entry: object) -> tuple[str, int] | None:
    """For an rr_fix entry ``parse_entry`` refused: (client id, seq) when the entry still names a well-formed client
    and seq, so the failure is that client's alone; None when it does not (the caller fails closed for everyone)."""
    if not isinstance(entry, dict) or entry.get("department") != DEPARTMENT:
        return None
    client, seq = entry.get("subject_id"), entry.get("seq")
    if type(seq) is not int or seq < 0 or not isinstance(client, str) or not _CLIENT.fullmatch(client):
        return None
    return client, seq


def make(client_id: str, plan_id: str, step: str, n: int, summary: str, payload: dict, at: str) -> Event:
    """An event this process is about to record (its summary is checked against the format it will be read with)."""
    event_id = f"rrx.{plan_id}.{step}" + ("" if step == "created" else f".{n}")
    kind_undo = step == "created" and " k=undo " in summary
    event_type = EV_UNDO if kind_undo else (EV_CREATED if step == "created" else _TYPES[step])
    try:
        return parse(event_id, event_type, client_id, summary, payload_sha256(payload), at)
    except LedgerStateError:
        raise ValueError("an rr_fix summary does not fit its own format") from None


# ---------------------------------------------------------------------------------------------- summaries
def created_summary(plan: dict) -> str:
    """The created event's summary for a fix or undo plan."""
    choice = plan["choices"].get("s1") or "-"
    return (f"rrx2 created k={plan['kind']} f={plan['finding_id']} o={choice} par={plan['parent_plan_id'] or '-'} "
            f"ik={plan['idempotency_key']}")


def created_payload(plan: dict) -> dict:
    """The created event's payload: the plan's identity only (no snapshot id: a retry after a re-sync must be the
    same event, so the ledger answers 200, not 409)."""
    return {"plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "client_id": plan["client_id"],
            "finding_id": plan["finding_id"], "kind": plan["kind"], "case": plan["case"],
            "parent_plan_id": plan["parent_plan_id"], "idempotency_key": plan["idempotency_key"],
            "snapshot_sha256": plan["snapshot"]["sha256"],
            "step_keys": [s["idempotency_key"] for s in P.change_steps(plan)], "executes": False}


def approval_record(plan: dict, approver: str, approved_at: str, seq: int) -> dict:
    """The approval record (also the approved event's payload). ``seq`` is part of the id (F-B3)."""
    digest = P.sha256_hex(P.canonical({"plan_sha256": plan["plan_sha256"], "approver": approver,
                                       "approved_at": approved_at, "seq": seq}))
    return {"approval_id": "rrfa1-" + digest[:40], "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
            "client_id": plan["client_id"], "approver": approver, "approved_at": approved_at, "seq": seq}


def void_payload(plan_id: str, approval: "Approval", superseded_by: str) -> dict:
    """The voided event's payload: the voided approval by its ledger facts (n, approver, time), so a process that
    could not rebuild the plan's content can still void it."""
    return {"plan_id": plan_id, "approval_seq": approval.n, "approver": approval.approver,
            "approved_at": approval.at, "superseded_by": superseded_by, "reason": "superseded"}


def reselect_payload(plan: dict, n: int) -> dict:
    """The reselected event's payload (no snapshot id, for the same reason as ``created_payload``)."""
    return {"plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "reselection": n}


def applied_body_sha(plan_id: str, applied_by: str, applied_at: str) -> str:
    """The hash of an applied claim's body: the same body again is a replay, another is STEP_KEY_CONFLICT."""
    return P.sha256_hex(P.canonical({"plan_id": plan_id, "applied_by": applied_by, "applied_at": applied_at}))


def applied_record(plan: dict, approval_id: str, applied_by: str, applied_at: str, step_keys: list[str]) -> dict:
    """The applied record (also the applied event's payload)."""
    return {"plan_id": plan["plan_id"], "applied_by": applied_by, "applied_at": applied_at,
            "plan_sha256": plan["plan_sha256"], "approval_id": approval_id, "step_keys": sorted(step_keys),
            "body_sha256": applied_body_sha(plan["plan_id"], applied_by, applied_at)}


# ---------------------------------------------------------------------------------------------- state
@dataclass
class Approval:
    """One accepted approval of a plan, as the ledger holds it."""

    n: int
    approver: str
    at: str
    payload_sha256: str


@dataclass
class Applied:
    """A person's accepted applied claim, as the ledger holds it."""

    applied_by: str
    applied_at: str
    step_keys: list[str]
    payload_sha256: str
    approval_n: int             # the approval it was made under (the live approval at its ledger position)


@dataclass(frozen=True)
class Inert:
    """An event the ledger holds that was invalid at its position: recorded, shown, and without effect."""

    event_id: str
    step: str
    seq: int | None
    reason: str                 # a fixer reason code (rr_fix.errors.REASONS)

    def as_dict(self) -> dict:
        """The inert event as the plan view and an inert write's answer show it."""
        return {"ledger_event_id": self.event_id, "step": self.step, "seq": self.seq, "reason": self.reason,
                "effect": "none"}


@dataclass
class Entry:
    """One plan: the ledger's facts, and its content once rebuilt (``plan``; None until then)."""

    plan_id: str
    kind: str
    finding_id: str
    option: str | None
    parent: str | None
    ikey: str
    created_psha: str
    plan: dict | None = None
    source_snapshot_id: str | None = None
    approvals: list[Approval] = field(default_factory=list)            # accepted, in ledger order
    voids: dict[int, tuple[str, str]] = field(default_factory=dict)     # n -> (superseded_by, payload sha)
    ended: set[int] = field(default_factory=set)                        # approvals ended by another plan going current
    reselections: dict[int, str] = field(default_factory=dict)          # accepted: n -> payload sha
    last_n: dict[str, int] = field(default_factory=dict)                # step -> highest n on the ledger (inert too)
    applied: Applied | None = None
    undone: bool = False
    inert: list[Inert] = field(default_factory=list)

    @property
    def choices(self) -> dict[str, str]:
        """The plan's choices (a fix plan has at most one: s1)."""
        return {"s1": self.option} if self.option else {}

    @property
    def approvable(self) -> bool:
        """An undo plan, or a fix plan with an automatable choice (a change step, no open decision)."""
        return self.kind == "undo" or self.option is not None

    @property
    def approval_void(self) -> bool:
        """The last accepted approval was voided, or ended when another plan for the finding became current."""
        return bool(self.approvals) and (self.approvals[-1].n in self.voids or self.approvals[-1].n in self.ended)

    @property
    def live_approval(self) -> Approval | None:
        """The last accepted approval, unless voided or ended."""
        return None if not self.approvals or self.approval_void else self.approvals[-1]

    def next_n(self, step: str) -> int:
        """The n of this plan's next ``approved`` / ``reselected`` / ``applied`` event: after every one on the
        ledger, inert ones included, so a new event never reuses an event id."""
        return self.last_n.get(step, 0) + 1

    def approval(self, n: int) -> Approval:
        """The accepted approval number ``n``."""
        return next(a for a in self.approvals if a.n == n)


@dataclass
class Client:
    """One client's state. Not thread-safe on its own: the service holds ``lock`` around every use."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    plans: dict[str, Entry] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)              # plan idempotency key -> plan id
    current_fix: dict[str, str] = field(default_factory=dict)       # finding id -> its current fix plan id
    steps: dict[str, tuple[str, str]] = field(default_factory=dict)  # step key -> (applied body sha, plan id)
    audit: list[dict] = field(default_factory=list)
    seen: dict[str, Event] = field(default_factory=dict)            # event id -> the event folded
    inert: dict[str, Inert] = field(default_factory=dict)           # event id -> why it has no effect
    broken: bool = False                                            # an rr_fix entry of this client is unreadable


def state_of(st: Client, e: Entry) -> str:
    """The plan's state, derived from the ledger's accepted facts."""
    if e.undone:
        return "undone"
    if e.applied is not None:
        return "applied"
    if e.kind == "fix" and st.current_fix.get(e.finding_id) != e.plan_id:
        return "superseded"
    if e.live_approval is not None:
        return "approved"
    return "ready" if e.approvable else "draft"


def finding_locked(st: Client, finding_id: str) -> bool:
    """The finding's current fix plan was applied and not undone: nothing else may become current."""
    cur = st.plans.get(st.current_fix.get(finding_id, ""))
    return cur is not None and cur.applied is not None and not cur.undone


def _go_current(st: Client, e: Entry) -> None:
    """``e`` becomes its finding's current plan; the previous current plan's live approval ends with it (an approval
    is for a current plan only, so it can never come back with a later re-selection)."""
    old = st.plans.get(st.current_fix.get(e.finding_id, ""))
    if old is not None and old is not e and old.applied is None:
        live = old.live_approval
        if live is not None:
            old.ended.add(live.n)
    st.current_fix[e.finding_id] = e.plan_id


# Each fold step judges ONE event against the state the events before it (in ledger order) produced. It returns None
# when the event takes effect, or the reason code it has none (it is inert). A step raises LedgerStateError only for
# an event that contradicts itself (its own fields disagree): an unreadable event, not an ordering question.
def _created(st: Client, ev: Event) -> str | None:
    kind, finding, option, parent, ikey = ev.fields
    if (kind == "undo") != (parent != "-") or (kind == "undo" and option != "-"):
        raise LedgerStateError("an rr_fix created event contradicts itself")
    if ev.plan_id in st.plans:
        return "PLAN_STATE"
    if st.keys.get(ikey, ev.plan_id) != ev.plan_id:
        return "PLAN_KEY_CONFLICT"
    if kind == "undo":
        p = st.plans.get(parent)
        if p is None or p.kind != "fix" or p.finding_id != finding:
            return "PLAN_NOT_FOUND"
        if p.applied is None or p.undone:
            return "PLAN_STATE"
    e = Entry(ev.plan_id, kind, finding, None if option == "-" else option, None if parent == "-" else parent, ikey,
              ev.payload_sha256)
    st.plans[ev.plan_id] = e
    st.keys[ikey] = ev.plan_id
    if kind == "fix":
        if finding_locked(st, finding):          # known (a later re-selection may make it current), never current
            return "FINDING_HAS_APPLIED_PLAN"
        _go_current(st, e)
    return None


def _approved(st: Client, ev: Event) -> str | None:
    e = st.plans.get(ev.plan_id)
    if e is None:
        return "PLAN_NOT_FOUND"
    if ev.n <= e.last_n.get("approved", 0):
        return "PLAN_STATE"
    e.last_n["approved"] = ev.n
    state = state_of(st, e)
    if state != "ready":
        return {"draft": "PLAN_NOT_APPROVABLE", "approved": "APPROVAL_CONFLICT"}.get(state, "PLAN_STATE")
    e.approvals.append(Approval(ev.n, ev.fields[1], ev.fields[2], ev.payload_sha256))
    return None


def _voided(st: Client, ev: Event) -> str | None:
    e = st.plans.get(ev.plan_id)
    if e is None:
        return "PLAN_NOT_FOUND"
    if e.applied is not None or e.undone:
        return "FINDING_HAS_APPLIED_PLAN"
    live = e.live_approval
    if live is None or live.n != ev.n:
        return "APPROVAL_VOID"
    e.voids[ev.n] = (ev.fields[1], ev.payload_sha256)
    return None


def _reselected(st: Client, ev: Event) -> str | None:
    e = st.plans.get(ev.plan_id)
    if e is None:
        return "PLAN_NOT_FOUND"
    if e.kind != "fix" or ev.n <= e.last_n.get("reselected", 0):
        return "PLAN_STATE"
    e.last_n["reselected"] = ev.n
    if state_of(st, e) != "superseded":
        return "PLAN_STATE"
    if finding_locked(st, e.finding_id):
        return "FINDING_HAS_APPLIED_PLAN"
    e.reselections[ev.n] = ev.payload_sha256
    _go_current(st, e)
    return None


def _applied(st: Client, ev: Event) -> str | None:
    e = st.plans.get(ev.plan_id)
    if e is None:
        return "PLAN_NOT_FOUND"
    if ev.n <= e.last_n.get("applied", 0):
        return "PLAN_STATE"
    e.last_n["applied"] = ev.n
    if state_of(st, e) != "approved":
        return "APPROVAL_VOID" if e.approval_void else "PLAN_STATE"
    _, ap, by, at, keys = ev.fields
    if e.live_approval.n != int(ap):            # made under an approval that is not the live one here
        return "APPROVAL_VOID"
    step_keys = sorted(keys.split(","))
    if any(k in st.steps and st.steps[k][1] != e.plan_id for k in step_keys):
        return "STEP_ALREADY_APPLIED"
    parent = st.plans.get(e.parent or "")
    if e.kind == "undo" and (parent is None or parent.applied is None or parent.undone):
        return "PLAN_STATE"
    e.applied = Applied(by, at, step_keys, ev.payload_sha256, int(ap))
    body = applied_body_sha(e.plan_id, by, at)
    for k in step_keys:
        st.steps[k] = (body, e.plan_id)
    if parent is not None and e.kind == "undo":
        parent.undone = True
        for k in parent.applied.step_keys:
            st.steps.pop(k, None)
    return None


_FOLD = {"created": _created, "approved": _approved, "voided": _voided, "reselected": _reselected,
         "applied": _applied}


def apply_event(st: Client, ev: Event) -> bool:
    """Fold one event into the client's state, judged against the state the events before it produced; False when it
    was already folded (the same event id). An event that is invalid at its position is inert: kept in ``st.inert``
    (and on its plan) with the reason, and changes nothing else. An event id already folded with other content, or an
    event that contradicts itself, is LedgerStateError."""
    have = st.seen.get(ev.event_id)
    if have is not None:
        if (have.event_type, have.summary, have.payload_sha256) != (ev.event_type, ev.summary, ev.payload_sha256):
            raise LedgerStateError("an rr_fix event id is on the ledger with other content")
        return False
    reason = _FOLD[ev.step](st, ev)
    st.seen[ev.event_id] = ev
    if reason is not None:
        inert = Inert(ev.event_id, ev.step, ev.seq, reason)
        st.inert[ev.event_id] = inert
        e = st.plans.get(ev.plan_id)
        if e is not None:
            e.inert.append(inert)
    prev = st.audit[-1]["entry_sha256"] if st.audit else None
    entry = {"seq": len(st.audit) + 1, "event": ev.event_type, "plan_id": ev.plan_id, "at": ev.at,
             "ledger_event_id": ev.event_id, "payload_sha256": ev.payload_sha256, "prev_sha256": prev}
    if reason is not None:
        entry["inert_reason"] = reason
    entry["entry_sha256"] = P.sha256_hex(P.canonical(entry))
    st.audit.append(entry)
    return True


# ---------------------------------------------------------------------------------------------- views of content
def approval_view(e: Entry, a: Approval) -> dict:
    """The approval record of ``a`` (needs the plan's content)."""
    return approval_record(e.plan, a.approver, a.at, a.n)


def applied_view(e: Entry) -> dict:
    """The applied record (needs the plan's content), bound to the approval the claim names."""
    a = e.applied
    return applied_record(e.plan, approval_view(e, e.approval(a.approval_n))["approval_id"], a.applied_by,
                          a.applied_at, a.step_keys)


def verify(e: Entry) -> None:
    """Every accepted ledger payload hash of this plan recomputes from its content; LedgerStateError otherwise.
    Inert events change nothing, so their payloads are not part of the plan's record."""
    plan = e.plan
    want = [(e.created_psha, created_payload(plan))]
    want += [(a.payload_sha256, approval_view(e, a)) for a in e.approvals]
    want += [(sha, void_payload(e.plan_id, e.approval(n), by)) for n, (by, sha) in e.voids.items()]
    want += [(sha, reselect_payload(plan, n)) for n, sha in e.reselections.items()]
    if e.applied is not None:
        want.append((e.applied.payload_sha256, applied_view(e)))
    if any(sha != payload_sha256(payload) for sha, payload in want):
        raise LedgerStateError("an rr_fix event's payload hash does not match the plan it names")
