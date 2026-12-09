"""The fixer's durable state: rr_fix ledger events, their machine-readable summaries, and the state they build.

AEGIS Revenant fix round 1 (Dec 9 2026). The evidence ledger (department ``rr_fix``) is the system of record. It keeps
each event's payload SHA-256 and a summary of at most 280 printable ASCII characters, never the payload. Every fact a
later process needs to rebuild the guards is therefore in the summary, in a fixed form (``rrx2``), and every state
change, whether this process wrote it or read it back from the ledger, goes through ONE function (``apply_event``).
Process memory is a cache of what the ledger says.

Event ids (subject: the client id): ``rrx.<plan_id>.created`` | ``.approved.<n>`` | ``.voided.<n>`` |
``.reselected.<n>`` | ``.applied``. Summaries:

    rrx2 created k=<fix|undo> f=<finding_id> o=<option|-> par=<parent plan id|-> ik=<plan idempotency key>
    rrx2 approved n=<n> by=<approver> at=<YYYY-MM-DDTHH:MM:SSZ>
    rrx2 voided n=<n of the voided approval> by=<superseding plan id>
    rrx2 reselected n=<n>
    rrx2 applied by=<applied_by> at=<YYYY-MM-DDTHH:MM:SSZ> sk=<step key>[,<step key>...]

A plan's content is not on the ledger. It is rebuilt (``build_fix_plan`` from the held snapshot with the recorded
choice, or ``build_undo_plan`` from the parent) and accepted only when its id (its content hash) is the ledger's and
every recorded payload hash recomputes from it (``verify``). State is derived, never stored:
undone > applied > superseded (a fix plan that is not its finding's current plan) > approved (the last approval is not
voided) > ready / draft.

An rr_fix entry this build cannot read, or one that contradicts the state before it, is ``LedgerStateError``: the
caller fails closed. Pure: no clock, no network.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from store_connector.ledger import payload_sha256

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
_EVENT_ID = re.compile(rf"rrx\.({_PID})\.(created|applied|(approved|voided|reselected)\.({_N}))")
_SUMMARIES = {
    "created": re.compile(rf"rrx2 created k=(fix|undo) f=(rrf1-[0-9a-f]{{40}}) o=(-|[a-z][a-z0-9_]{{0,39}}) "
                          rf"par=(-|{_PID}) ik=({_KEY})"),
    "approved": re.compile(rf"rrx2 approved n=({_N}) by=({_REF}) at=({_AT})"),
    "voided": re.compile(rf"rrx2 voided n=({_N}) by=({_PID})"),
    "reselected": re.compile(rf"rrx2 reselected n=({_N})"),
    "applied": re.compile(rf"rrx2 applied by=({_REF}) at=({_AT}) sk=({_KEY}(?:,{_KEY}){{0,7}})"),
}
_TYPES = {"approved": EV_APPROVED, "voided": EV_VOIDED, "reselected": EV_RESELECTED, "applied": EV_APPLIED}
_SHA = re.compile(r"[0-9a-f]{64}")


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
    n: int                      # the event id's <n> (0 for created / applied)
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
    if event_type != want or (n is not None and step in ("approved", "voided", "reselected") and fields[0] != n):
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


def make(client_id: str, plan_id: str, step: str, n: int, summary: str, payload: dict, at: str) -> Event:
    """An event this process is about to record (its summary is checked against the format it will be read with)."""
    event_id = f"rrx.{plan_id}.{step}" + (f".{n}" if step in ("approved", "voided", "reselected") else "")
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
    """One approval of a plan, as the ledger holds it."""

    n: int
    approver: str
    at: str
    payload_sha256: str


@dataclass
class Applied:
    """A person's applied claim, as the ledger holds it."""

    applied_by: str
    applied_at: str
    step_keys: list[str]
    payload_sha256: str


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
    approvals: list[Approval] = field(default_factory=list)
    voids: dict[int, tuple[str, str]] = field(default_factory=dict)     # n -> (superseded_by, payload sha)
    reselections: list[str] = field(default_factory=list)               # payload shas, in order
    applied: Applied | None = None
    undone: bool = False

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
        """The last approval was voided."""
        return bool(self.approvals) and self.approvals[-1].n in self.voids

    @property
    def live_approval(self) -> Approval | None:
        """The last approval, unless voided."""
        return None if not self.approvals or self.approval_void else self.approvals[-1]


@dataclass
class Client:
    """One client's state. Not thread-safe on its own: the service holds ``lock`` around every use."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    plans: dict[str, Entry] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)              # plan idempotency key -> plan id
    current_fix: dict[str, str] = field(default_factory=dict)       # finding id -> its current fix plan id
    steps: dict[str, tuple[str, str]] = field(default_factory=dict)  # step key -> (applied body sha, plan id)
    audit: list[dict] = field(default_factory=list)
    seen: dict[str, Event] = field(default_factory=dict)            # event id -> the event applied
    broken: bool = False                                            # a ledger event contradicted this state


def state_of(st: Client, e: Entry) -> str:
    """The plan's state, derived from the ledger's facts."""
    if e.undone:
        return "undone"
    if e.applied is not None:
        return "applied"
    if e.kind == "fix" and st.current_fix.get(e.finding_id) != e.plan_id:
        return "superseded"
    if e.live_approval is not None:
        return "approved"
    return "ready" if e.approvable else "draft"


def _entry(st: Client, ev: Event) -> Entry:
    e = st.plans.get(ev.plan_id)
    if e is None:
        raise LedgerStateError("an rr_fix event names a plan with no created event before it")
    return e


def _created(st: Client, ev: Event) -> bool:
    kind, finding, option, parent, ikey = ev.fields
    if ev.plan_id in st.plans or (kind == "undo") != (parent != "-") or (kind == "undo" and option != "-"):
        raise LedgerStateError("an rr_fix created event repeats a plan or contradicts itself")
    if kind == "undo" and parent not in st.plans:
        raise LedgerStateError("an rr_fix undo plan names a parent plan the ledger does not hold")
    st.plans[ev.plan_id] = Entry(ev.plan_id, kind, finding, None if option == "-" else option,
                                 None if parent == "-" else parent, ikey, ev.payload_sha256)
    st.keys[ikey] = ev.plan_id
    if kind == "fix":
        st.current_fix[finding] = ev.plan_id
    return True


def _approved(st: Client, ev: Event) -> None:
    e = _entry(st, ev)
    if ev.n != len(e.approvals) + 1 or e.applied is not None:
        raise LedgerStateError("an rr_fix approval is out of sequence")
    e.approvals.append(Approval(ev.n, ev.fields[1], ev.fields[2], ev.payload_sha256))


def _voided(st: Client, ev: Event) -> None:
    e = _entry(st, ev)
    if ev.n != len(e.approvals) or ev.n in e.voids:
        raise LedgerStateError("an rr_fix void names no live approval")
    e.voids[ev.n] = (ev.fields[1], ev.payload_sha256)


def _reselected(st: Client, ev: Event) -> None:
    e = _entry(st, ev)
    if e.kind != "fix" or ev.n != len(e.reselections) + 1:
        raise LedgerStateError("an rr_fix re-selection is out of sequence")
    e.reselections.append(ev.payload_sha256)
    st.current_fix[e.finding_id] = e.plan_id


def _applied(st: Client, ev: Event) -> None:
    e = _entry(st, ev)
    if e.applied is not None or e.live_approval is None:
        raise LedgerStateError("an rr_fix applied record has no live approval or repeats one")
    by, at, keys = ev.fields
    e.applied = Applied(by, at, sorted(keys.split(",")), ev.payload_sha256)
    body = applied_body_sha(e.plan_id, by, at)
    for k in e.applied.step_keys:
        st.steps[k] = (body, e.plan_id)
    if e.kind == "undo":
        parent = st.plans[e.parent]
        parent.undone = True
        for k in parent.applied.step_keys if parent.applied else []:
            st.steps.pop(k, None)


_APPLY = {"created": _created, "approved": _approved, "voided": _voided, "reselected": _reselected,
          "applied": _applied}


def apply_event(st: Client, ev: Event) -> bool:
    """Apply one event to the client's state; False when it was already applied (the same event id). An event id
    already applied with other content, or an event that contradicts the state, is LedgerStateError."""
    have = st.seen.get(ev.event_id)
    if have is not None:
        if (have.event_type, have.summary, have.payload_sha256) != (ev.event_type, ev.summary, ev.payload_sha256):
            raise LedgerStateError("an rr_fix event id is on the ledger with other content")
        return False
    _APPLY[ev.step](st, ev)
    st.seen[ev.event_id] = ev
    prev = st.audit[-1]["entry_sha256"] if st.audit else None
    entry = {"seq": len(st.audit) + 1, "event": ev.event_type, "plan_id": ev.plan_id, "at": ev.at,
             "ledger_event_id": ev.event_id, "payload_sha256": ev.payload_sha256, "prev_sha256": prev}
    entry["entry_sha256"] = P.sha256_hex(P.canonical(entry))
    st.audit.append(entry)
    return True


# ---------------------------------------------------------------------------------------------- views of content
def approval_view(e: Entry, a: Approval) -> dict:
    """The approval record of ``a`` (needs the plan's content)."""
    return approval_record(e.plan, a.approver, a.at, a.n)


def applied_view(e: Entry) -> dict:
    """The applied record (needs the plan's content)."""
    a = e.applied
    return applied_record(e.plan, approval_view(e, e.approvals[-1])["approval_id"], a.applied_by, a.applied_at,
                          a.step_keys)


def verify(e: Entry) -> None:
    """Every ledger payload hash of this plan recomputes from its content; LedgerStateError otherwise."""
    plan = e.plan
    want = [(e.created_psha, created_payload(plan))]
    want += [(a.payload_sha256, approval_view(e, a)) for a in e.approvals]
    want += [(sha, void_payload(e.plan_id, e.approvals[n - 1], by)) for n, (by, sha) in e.voids.items()]
    want += [(sha, reselect_payload(plan, n)) for n, sha in enumerate(e.reselections, 1)]
    if e.applied is not None:
        want.append((e.applied.payload_sha256, applied_view(e)))
    if any(sha != payload_sha256(payload) for sha, payload in want):
        raise LedgerStateError("an rr_fix event's payload hash does not match the plan it names")
