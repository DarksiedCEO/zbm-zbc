"""
The front desk's consent side, wired (Lane F, RR-F1b): consent events in, the ONE send path, and the missed-call
text-back. Every decision is read from the front-desk log (frontdesk_store.FrontDeskLog) at the moment it is made;
nothing here keeps a copy of anyone's consent outside that log and its in-process index (rebuilt from the log at
start, updated under the same lock as each append).

WHO a consent fact belongs to is one ``ConsentKey`` (client and number in canonical form), built only by
``consent_key``; every lock, mark, history read, decision, final check and fence takes it (``CONSENT_STORE_FUNCS``),
never raw strings, so no spelling of a person escapes their STOP. An opt-out that could not be filed is remembered by
event identity (``_mark_unfiled`` / ``_clear_unfiled``), so a re-delivered old STOP never clears a newer one's mark.

Fail closed, everywhere:
- A consent event is acknowledged only after it is durable. An event the keeper cannot read is refused (422); a
  refused opt-out from a number that cannot be read is kept in quarantine (by hash) so it is never silently gone.
- A different event under an id already held is refused (409), EXCEPT an opt-out (a STOP reading, a carrier opt-out,
  a reassignment): it is kept under a derived id, because keeping it can only block more.
- Every send goes through ``send`` (contract: docs/rr/contracts/frontdesk-send.md). Under the number's lock the
  keeper replays that (client, number) history plus this send attempt and the decision is written; only an
  ``allow`` goes on. A send id is used once. Then, again under the number's lock and with no network call inside
  it, the final check: if a consent event landed after the decision the send is decided again (``withdrawn`` unless
  still allowed), and if it may go, its ``send_dispatch`` record is written and it is marked in flight. The provider
  is called after that lock is let go (a stalled provider never delays a STOP's acknowledgement), with the send's
  idempotency key and a fence: the adapter reads the fence as its last step before submitting, and the fence
  answers False once a STOP is on file for the number (or the log is closed, or the send is no longer in flight).
  So no message is submitted once a STOP is on file before the provider call begins; the only window left is from
  the fence's last True answer to the provider's acceptance (the contract, section 4, says why it cannot be
  smaller). A sender without ``send_once`` is fenced by the front desk right before ``send(msg)``. The call has an
  overall deadline (``send_deadline``): past it the result is ``unknown`` and the fence answers False. A provider
  answer counts only when it is exactly one of SENDER_ANSWERS (or "fenced" from ``send_once``), a plain str;
  anything else is "failed".
- A closed log, a keeper that raises, a sender that raises: no send.
- Event times: an opt-in counts from OPT_IN_SKEW_SECONDS before when it was captured (``occurred_at``, never in
  the future); every other event, and every send, counts from when the front desk received or made it, stamped per
  number never earlier than the latest time on file for it (``stamp``): every event's own time and the time it was
  received, opt-ins included. So a STOP is ordered after every event received before it whatever the clock does (a
  clock that steps back cannot put a STOP before an opt-in already on file, or a send before an opt-out); a
  late-delivered opt-in never outranks a STOP received after its capture; and nothing a caller supplies can date an
  event ahead of a STOP. Cost, fail closed: after a step back, new written consent restores texting only once its
  capture time passes the latest time on file. Cost, fail closed: a STOP delivered late, after a
  newer written consent, still blocks.

Nothing here writes legal wording: the text-back's words are textback.message (unchanged); the HELP reply is NOT
sent (its wording is a counsel item for Andre); a HELP is recorded and flagged ``help_reply_due``.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterator, Optional

import channels
import consent_keeper as ck
import frontdesk_quiet_hours as quiet
import textback
from frontdesk_store import Appended, FrontDeskLog, IdConflict, StoreClosed
from ports import Outbound

STATE_KINDS = ("opt_in", "inbound_sms", "carrier_opt_out", "number_reassigned", "staff_review")
SUPPRESSIVE = ("carrier_opt_out", "number_reassigned")
# who may record which consent event (deny by default)
EVENT_CALLERS = {"opt_in": ("hub", "onboarding"), "inbound_sms": ("sms_gateway",),
                 "carrier_opt_out": ("sms_gateway", "compliance_38"),
                 "number_reassigned": ("sms_gateway", "compliance_38"), "staff_review": ("dashboard",)}
HELP_WORDS = frozenset({"help", "info", "ayuda"})
# A written consent counts from OPT_IN_SKEW_SECONDS before the capture time its source reports, so a source whose
# clock runs up to this much fast can never date a consent after a STOP it actually preceded (Lane F finding F-02).
# A real new consent given within this window after a STOP does not restore texting (fail closed).
OPT_IN_SKEW_SECONDS = 60
# The text-back id space has two owners that must never meet. A transfer that fell back owns ``TRANSFER_TEXTBACK_PREFIX
# + case_id`` (derived here, by the call desk); the voice gateway owns every other missed_call_id. The gateway may not
# use the reserved prefix (refused at its one entry, ``missed_call``), and a fallback text-back is recognised by the
# ``transfer_case_id`` the call desk writes into its record, never by the shape of the id: a gateway record can never be
# read as a transfer's, and a transfer's slot can never be taken by a gateway call (rt-labyrinth).
TRANSFER_TEXTBACK_PREFIX = "xfer-"
# The text-back's send ids (``tb-<missed_call_id>-<attempt>``) and its idempotency key (``tb-<missed_call_id>``) live in
# a space only the text-back may use: a direct ``send`` whose send id or key starts with it is refused 422
# FD_ID_RESERVED, so no other send can stand in for (or be deduplicated against) a missed caller's text-back.
TEXTBACK_SEND_PREFIX = "tb-"
# the provider's answer is accepted only when it is exactly one of these plain strings (rt-blackout); a send_once
# adapter may also answer "fenced" (it read the fence as False and submitted nothing)
SENDER_ANSWERS = ("sent", "failed", "not_wired")
FENCED = "fenced"
# the front desk's overall deadline on one provider call; past it the result is "unknown" and the fence says False
SEND_DEADLINE_SECONDS = 10                         # seconds (an int: no float literal in src)
# a send result from which nobody can tell whether the provider delivered (a resend is safe only if it deduplicates)
UNKNOWN_OUTCOMES = ("unknown", "duplicate:unknown")
# results that prove nothing reached the person: an earlier attempt with one of these never counts as a text
UNDELIVERED = ("failed", "not_wired", "withdrawn", "not_dispatched")


def transfer_textback_id(case_id: str) -> str:
    """The missed_call_id of transfer ``case_id``'s fallback text-back (the one place it is derived)."""
    return TRANSFER_TEXTBACK_PREFIX + case_id


def textback_send_id(mcid: str, attempt: int) -> str:
    """The send id of attempt ``attempt`` of text-back ``mcid`` (used once, ever)."""
    return f"{TEXTBACK_SEND_PREFIX}{mcid}-{attempt}"


def textback_key(mcid: str) -> str:
    """The provider idempotency key of text-back ``mcid``: the same for every attempt, so a deduplicating adapter
    delivers it at most once whatever happened to an earlier attempt (rt-revenant)."""
    return f"{TEXTBACK_SEND_PREFIX}{mcid}"


class FrontDeskError(Exception):
    """A refusal with a stable code and HTTP status; never carries record content."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class ConsentKey:
    """WHO a consent fact belongs to: one client business and one number, both in canonical form (the client id
    trimmed and case-folded by ``consent_keeper.normalise_client``, the number as ``consent_keeper.normalise_number``
    writes it). Built through the constructor, it refuses anything not already in that form (ValueError; TypeError
    for non-strings), so two spellings that the normalisers read as one person are one key. Reflection
    (``object.__new__``, pickle, ``object.__setattr__``) can bypass the check; nothing in the front desk does that.
    "One person" is only as exact as the normalisers: see consent_keeper.normalise_number on 10- and 11-digit input.
    Build one from raw input only with ``consent_key``."""

    client: str
    number: str

    def __post_init__(self) -> None:
        if type(self.client) is not str or type(self.number) is not str:
            raise TypeError("a ConsentKey holds two plain strings; build it with consent_key()")
        try:
            canonical = ck.normalise_client(self.client) == self.client
        except ValueError:
            canonical = False
        if not canonical or ck.normalise_number(self.number) != self.number:
            raise ValueError("a ConsentKey is canonical; build it from raw input with consent_key()")


def consent_key(client: object, number: object) -> ConsentKey:
    """The one way raw input becomes a consent key. Unreadable input fails closed: 422 FD_CLIENT_UNREADABLE (checked
    first) or 422 FD_NUMBER_UNREADABLE."""
    try:
        c = ck.normalise_client(client)               # type: ignore[arg-type]
    except ValueError:
        raise FrontDeskError(422, "FD_CLIENT_UNREADABLE") from None
    n = ck.normalise_number(number)
    if n is None:
        raise FrontDeskError(422, "FD_NUMBER_UNREADABLE")
    return ConsentKey(c, n)


def _record_key(d: Optional[dict]) -> Optional[ConsentKey]:
    """The key of a record on file, read canonically (send records written before round 8 hold the caller's raw
    spelling), or None when it has no readable client and number."""
    if d is None:
        return None
    try:
        return consent_key(d.get("client_id"), d.get("number"))
    except FrontDeskError:
        return None


def _need_key(key: object) -> ConsentKey:
    """Every consent-store function's first step: a ConsentKey, or TypeError (never a raw tuple or string)."""
    if type(key) is not ConsentKey:
        raise TypeError("a consent-store function takes a ConsentKey, never raw strings")
    return key


class _KeyIndex(dict):
    """A consent index (history, stamps, texts, pending text-backs, opt-out marks). Item reads and writes through
    ``[]``, ``in``, ``del``, ``get``, ``setdefault`` and ``pop`` (the only ones the front desk uses) raise TypeError
    for anything but a ConsentKey. Other dict entry points (the constructor, ``update``, ``dict.__setitem__``) are
    not guarded; nothing in the front desk calls them."""

    def __getitem__(self, key):
        return super().__getitem__(_need_key(key))

    def __setitem__(self, key, value) -> None:
        super().__setitem__(_need_key(key), value)

    def __delitem__(self, key) -> None:
        super().__delitem__(_need_key(key))

    def __contains__(self, key) -> bool:
        return super().__contains__(_need_key(key))

    def get(self, key, default=None):
        return super().get(_need_key(key), default)

    def setdefault(self, key, default=None):
        return super().setdefault(_need_key(key), default)

    def pop(self, key, *default):
        return super().pop(_need_key(key), *default)


# The longest reply text the front desk accepts (the route's own cap is this constant). A consent record carrying it,
# written as ASCII JSON (12 bytes per astral character), always fits one log line (frontdesk_store.MAX_LINE_BYTES):
# a STOP the route accepts is always filed. Longer text from an in-process caller is refused 422 FD_EVENT_TOO_LARGE
# and quarantined (by hash).
MAX_TEXT_CHARS = 10_000

# Every FrontDesk method that reads or writes consent state, and the indexes it lives in. Each takes a ConsentKey as
# its first argument; a raw value raises TypeError, from ``_need_key`` (key_lock, _decide) or from the _KeyIndex the
# method reads first (every other one). tests/test_frontdesk_lane_f_round8.py checks the signatures, the run-time
# refusal and every call site in src, routes, api and the replay devtool (AST).
CONSENT_STORE_FUNCS = ("key_lock", "stamp", "_arriving", "_marked", "_receipt_order", "_mark_unfiled",
                       "_clear_unfiled", "_history", "_decide", "_state", "_count_text", "_since_last_text")
CONSENT_INDEXES = ("_events", "_watermark", "_texts", "_pending", "_arriving_n", "_unfiled")


@dataclass(frozen=True)
class SendResult:
    """One send's outcome: the keeper's decision and what the sender said (``sent``, ``failed``, ``not_wired``,
    ``not_attempted`` on a block, ``duplicate`` when the send id was already decided)."""

    send_id: str
    decision: str
    reason: Optional[str]
    result: str


def epoch(dt: datetime) -> int:
    """Whole seconds since the epoch, UTC."""
    return int(dt.astimezone(timezone.utc).timestamp())


@contextmanager
def _nothing() -> Iterator[None]:
    yield


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


class _LockTable:
    """Re-entrant locks by key that exist only while someone holds or waits for them (rt-siphon: one lock object per
    caller or missed call kept forever). Taking ``hold(key)`` registers the holder before it waits, under the table's
    own leaf mutex, and the last holder to leave removes the entry; so two holders of one key always share one lock,
    and a finished text-back or a quiet number leaves nothing behind."""

    def __init__(self) -> None:
        self._mu = threading.Lock()                       # leaf: never held while waiting for anything else
        self._held: dict = {}                             # key -> [RLock, holders and waiters]

    @contextmanager
    def hold(self, key) -> Iterator[None]:
        with self._mu:
            entry = self._held.get(key)
            if entry is None:
                entry = self._held[key] = [threading.RLock(), 0]
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._mu:
                entry[1] -= 1
                if entry[1] == 0:
                    del self._held[key]

    def __len__(self) -> int:
        with self._mu:
            return len(self._held)


@dataclass(frozen=True)
class _Handoff:
    """A send decided ``allow`` and on file, not yet handed to the provider."""

    send_id: str
    key: ConsentKey
    message_class: str
    sender_number: str
    text: str
    reason: Optional[str]
    events_seen: int
    idempotency_key: str


def _check_owner(mcid: str, transfer_case_id: Optional[str]) -> None:
    """A text-back id must belong to its requester: a transfer's is exactly its derived id, any other is never in the
    transfers' reserved space. Anything else is a programming error, refused before anything is read or written."""
    if transfer_case_id is None:
        if mcid.startswith(TRANSFER_TEXTBACK_PREFIX):
            raise FrontDeskError(422, "FD_ID_RESERVED")
    elif mcid != transfer_textback_id(transfer_case_id):
        raise FrontDeskError(422, "FD_ID_RESERVED")


def _check_held_owner(held: dict, transfer_case_id: Optional[str]) -> None:
    """A record already under the id must be the same owner's (a log written before the reservation could hold a
    gateway record in a transfer's slot): never answer one owner's text-back with another's record."""
    if held.get("transfer_case_id") != transfer_case_id:
        raise FrontDeskError(409, "FD_TEXTBACK_ID_TAKEN")


class FrontDesk:
    """Consent events, the one send path, and the missed-call text-back, all over one FrontDeskLog."""

    def __init__(self, data_dir: Optional[str], clock, sender, owner_closed: Callable[[], bool] = lambda: False,
                 send_deadline: float = SEND_DEADLINE_SECONDS):
        self.log = FrontDeskLog(data_dir)
        self.clock = clock
        self.sender = sender
        self.send_deadline = send_deadline
        self._owner_closed = owner_closed
        self._lock = threading.RLock()
        self._key_locks = _LockTable()                     # per ConsentKey
        self._events: _KeyIndex = _KeyIndex()              # ConsentKey -> [(record id, consent event)]
        self._sends: dict[str, dict] = {}
        self._results: dict[str, dict] = {}
        self._dispatched: set[str] = set()                 # send ids whose send_dispatch is on file
        self._delivering: set[str] = set()                 # send ids decided allow here, delivery step not finished
        self._inflight: dict[str, object] = {}             # send id -> token of the fence that may still say True
        self._settled_fallbacks = 0
        self._textback_conflicts = 0
        # opt-outs on their way in, per ConsentKey: set by ``record_event`` before it takes any lock, under its own
        # leaf mutex, and read by the decision, the final check and the fence, which refuse while it is set.
        self._arriving_mu = threading.Lock()              # leaf: never held while waiting for anything else
        self._arriving_cv = threading.Condition(self._arriving_mu)   # signalled when no opt-out is arriving
        self._arriving_n: _KeyIndex = _KeyIndex()          # ConsentKey -> opt-outs being filed now
        # opt-outs that could not be filed, by identity: ConsentKey -> {event id: (receipt order, event fields sha)}.
        # The key stays marked (every send refused) until a STOP at least as new as the newest unfiled one is filed
        # (``_clear_unfiled``). Receipt order is a counter taken under the person's lock when an opt-out first arrives;
        # a re-delivery of an event id still unfiled keeps its first number. So it is NOT the log's seq: an unfiled
        # event re-delivered and filed later keeps an order earlier than records filed in between. Never a clock
        # reading. In memory only: a restart drops it (accepted).
        self._unfiled: _KeyIndex = _KeyIndex()
        self._receipts = 0
        # per ConsentKey: send id -> when it counts as a text (its allow decision, or its delivery)
        self._texts: _KeyIndex = _KeyIndex()
        self._textbacks: dict[str, dict] = {}
        # per missed_call_id: serialises every check-then-write of that text-back, with or without a readable number
        self._textback_locks = _LockTable()
        self._pending: _KeyIndex = _KeyIndex()             # ConsentKey -> missed_call_id deferred
        # per ConsentKey: the latest time stamped by this service on a received event or a send. Every later receipt
        # or send is stamped no earlier, so a clock that steps back can never put a send before an opt-out already on
        # file (Lane F finding F-02)
        self._watermark: _KeyIndex = _KeyIndex()
        self.listeners: list[Callable[[dict], None]] = []
        self.rebuild()

    # ------------------------------------------------------------------ index
    def rebuild(self) -> None:
        """Rebuild the index from the log (start). A closed log leaves it empty: every send blocks."""
        with self._lock:
            try:
                records = self.log.records()
            except StoreClosed:
                return
            for rec in records:
                self._index(rec)

    def _index(self, rec: dict) -> None:
        kind, d = rec["kind"], rec["data"]
        if kind == "consent":
            e = d["event"]
            key = _record_key(e)                                 # filed canonical (record_event)
            if key is None:                                      # never written so; if it were: nothing is decided
                self.log.close("a consent record on file has no readable client and number")
                return
            self._events.setdefault(key, []).append((rec["id"], e))
            # every event, opt-ins included, holds the watermark at least at when it was received (an opt-in's own
            # time is its capture time less the skew, always earlier): a later STOP is stamped after it whatever the
            # clock does (round 9, rt-revenant clock_back)
            seen_at = max(e["t"], d.get("received_t", e["t"]))
            self._watermark[key] = max(self._watermark.get(key, seen_at), seen_at)
        elif kind == "send_decision":
            self._sends[d["send_id"]] = d
            key = _record_key(d)
            if key is not None:
                self._watermark[key] = max(self._watermark.get(key, d["t"]), d["t"])
            if key is not None and d["decision"] == "allow":
                # an allowed send counts as a text from the moment it is decided, whatever the provider later says,
                # so a racing or retried missed call never texts the number again inside 5 minutes (finding F-05)
                self._count_text(key, d["send_id"], d["t"])
        elif kind == "send_dispatch":
            self._dispatched.add(d["send_id"])
        elif kind == "fallback_settled":
            self._settled_fallbacks += 1
        elif kind == "textback_conflict":
            self._textback_conflicts += 1
        elif kind == "send_result":
            self._results[d["send_id"]] = d
            key = _record_key(d)
            if key is not None and d["result"] == "sent":
                self._count_text(key, d["send_id"], d["t"])
        elif kind == "textback":
            self._textbacks[d["missed_call_id"]] = d
            key = _record_key(d)
            if key is not None and d["action"] == "defer_until":
                self._pending[key] = d["missed_call_id"]
            elif key is not None and self._pending.get(key) == d["missed_call_id"]:
                del self._pending[key]
        for listener in self.listeners:
            listener(rec)

    def _count_text(self, key: ConsentKey, send_id: str, t: int) -> None:
        texts = self._texts.setdefault(key, {})
        texts[send_id] = max(texts.get(send_id, t), t)

    def _append(self, kind: str, rid: str, data: dict, at: Optional[int] = None):
        """Append and index under the lock; StoreClosed when the owner closed or the log cannot be written. ``at``
        is the record's time when the caller already read the clock for it (one reading per decision); else now."""
        with self._lock:
            if self._owner_closed():
                self.log.close("the service instance that owns the front-desk log was closed")
            out = self.log.append(kind, rid, epoch(self.clock.now()) if at is None else at, data)
            if not out.duplicate:
                self._index(out.record)
            return out

    def stamp(self, key: ConsentKey) -> int:
        """The time to stamp a receipt or a send for this person: the clock, never earlier than the latest stamp
        already on file for them."""
        now = epoch(self.clock.now())
        with self._lock:
            return max(now, self._watermark.get(key, now))         # a _KeyIndex: a raw key raises TypeError

    def key_lock(self, key: ConsentKey):
        """The lock (a context manager) that serialises every check, send decision, text-back decision and consent
        write for one person (one ConsentKey). Re-entrant. It is never held across the provider call, so a STOP is
        acknowledged without waiting for a stalled provider (rt-blackout)."""
        return self._key_locks.hold(_need_key(key))

    def textback_lock(self, mcid: str):
        """The lock (a context manager) that serialises one text-back (one missed_call_id): its "already held?"
        check, its send and its record write happen under it, whether or not the caller's number is readable. Lock
        order: text-back, then number, then the front-desk lock."""
        return self._textback_locks.hold(mcid)

    @property
    def closed(self) -> bool:
        """True when nothing may be decided (the log is closed or its owner is)."""
        return self.log.closed or self._owner_closed()

    # ------------------------------------------------------------------ consent events
    def record_event(self, actor: str, body: dict) -> dict:
        """Record one consent event (validated by the route's model). Returns the event id, whether it was a
        duplicate, how long it took to take effect (ms) and the number's state for an informational send now."""
        started = time.monotonic()
        kind = body["kind"]
        if actor not in EVENT_CALLERS.get(kind, ()):
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        now = epoch(self.clock.now())
        try:
            key = consent_key(body["client_id"], body.get("number"))
        except FrontDeskError:
            self._quarantine(actor, body, now)           # an unreadable client or number is kept too, by hash
            raise
        event = self._event(kind, body, key, now)
        try:
            ck.ConsentKeeper._validate(event, 0)
        except ValueError:
            raise FrontDeskError(422, "FD_EVENT_UNREADABLE") from None
        data = {"event": event, "event_id": body["event_id"], "actor": actor, "received_t": now}
        suppressive = self._suppressive(event)
        with self._arriving(key) if suppressive else _nothing():
            with self.key_lock(key):
                if kind != "opt_in":
                    event["t"] = data["stamped_t"] = self.stamp(key)
                order = self._receipt_order(key, body["event_id"]) if suppressive else None
                try:
                    if len(event.get("text") or "") > MAX_TEXT_CHARS:
                        raise FrontDeskError(422, "FD_EVENT_TOO_LARGE")
                    out = self._store_event(body["event_id"], event, data)
                except BaseException as exc:
                    if suppressive:                      # not on file: every send to the person stays refused
                        self._mark_unfiled(key, body["event_id"], order, self._fields_sha(data))
                    if isinstance(exc, FrontDeskError) and exc.code == "FD_EVENT_TOO_LARGE":
                        self._quarantine(actor, body, now)   # kept by hash, never silently gone
                    raise
                if suppressive and not out.duplicate:    # a duplicate of a filed event clears nothing
                    self._clear_unfiled(key, body["event_id"], order, self._fields_sha(data),
                                        self._definitive(event))
                # the log's answer (this event included), not the arriving mark this request itself set
                state = self._state(key, "informational", self.stamp(key), mark=False)
        reading = ck.opt_out_reading(event["text"]) if kind == "inbound_sms" else None
        return {"event_id": body["event_id"], "duplicate": out.duplicate, "record_id": out.record["id"],
                "effective_ms": round((time.monotonic() - started) * 1000, 3),
                "reading": reading, "help_reply_due": kind == "inbound_sms" and self._is_help(event["text"]),
                "informational_send_now": state}

    @contextmanager
    def _arriving(self, key: ConsentKey) -> Iterator[None]:
        """Mark an opt-out for ``key`` as arriving for the duration (counted, so overlapping ones nest)."""
        with self._arriving_mu:
            self._arriving_n[key] = self._arriving_n.get(key, 0) + 1
        try:
            yield
        finally:
            with self._arriving_mu:
                self._arriving_n[key] -= 1
                if self._arriving_n[key] == 0:
                    del self._arriving_n[key]
                if not self._arriving_n:
                    self._arriving_cv.notify_all()

    def _marked(self, key: ConsentKey) -> bool:
        """True while an opt-out for ``key`` is being filed, or one could not be filed (fail closed)."""
        with self._arriving_mu:
            return key in self._arriving_n or bool(self._unfiled.get(key))

    def opt_out_arriving(self, client: str, number: str) -> bool:
        """True while an opt-out for this person (any spelling) is being filed, or one could not be filed; True for
        input that is not a readable client and number (fail closed)."""
        try:
            key = consent_key(client, number)
        except FrontDeskError:
            return True
        return self._marked(key)

    def _receipt_order(self, key: ConsentKey, event_id: str) -> int:
        """The receipt order of an opt-out being filed (caller holds the person's lock): an event id already unfiled
        for ``key`` keeps the place it was first received in; any other event is the newest."""
        with self._arriving_mu:
            held = (self._unfiled.get(key) or {}).get(event_id)
            if held is not None:
                return held[0]
            self._receipts += 1
            return self._receipts

    def _mark_unfiled(self, key: ConsentKey, event_id: str, order: int, fields: str) -> None:
        """An opt-out for ``key`` could not be filed: remember which one (fail closed until ``_clear_unfiled``)."""
        with self._arriving_mu:
            self._unfiled.setdefault(key, {})[event_id] = (order, fields)

    def _clear_unfiled(self, key: ConsentKey, event_id: str, order: int, fields: str, definitive: bool) -> None:
        """A suppressive event for ``key`` was just filed (never a duplicate). Its own unfiled entry goes when the same
        event (same id and fields) is now on file; every entry goes when it is an opt-out no review can clear and it is
        at least as new as the newest unfiled one. Anything else clears nothing."""
        with self._arriving_mu:
            entries = self._unfiled.get(key)
            if not entries:
                return
            newest = max(o for o, _f in entries.values())
            own = entries.get(event_id)
            if own is not None and own[1] == fields:
                del entries[event_id]
            if definitive and order >= newest:
                entries.clear()
            if not entries:
                del self._unfiled[key]

    def yield_to_opt_outs(self, timeout: int) -> bool:
        """Wait (at most ``timeout`` seconds, on a signal, no polling) until no opt-out is being filed; True when
        none is. Called with no other lock held, so the opt-out gets the locks it needs first."""
        with self._arriving_cv:
            return self._arriving_cv.wait_for(lambda: not self._arriving_n, timeout)

    @staticmethod
    def _client(raw: str) -> str:
        try:
            return ck.normalise_client(raw)
        except ValueError:
            raise FrontDeskError(422, "FD_CLIENT_UNREADABLE") from None

    def _event(self, kind: str, body: dict, key: ConsentKey, now: int) -> dict:
        event = {"kind": kind, "t": now, "client_id": key.client, "number": key.number}
        if kind == "opt_in":
            captured = body.get("occurred_at")
            if not isinstance(captured, datetime):
                raise FrontDeskError(422, "FD_EVENT_UNREADABLE")
            t = epoch(captured)
            if t > now:
                raise FrontDeskError(422, "FD_CONSENT_IN_FUTURE")
            event.update(t=t - OPT_IN_SKEW_SECONDS, consent=body.get("consent"), source=body.get("source"))
        elif kind == "inbound_sms":
            event["text"] = body.get("text")
        elif kind == "staff_review":
            event.update(reviewer=body.get("reviewer"), ruling=body.get("ruling"), seen=body.get("seen"))
        return {k: v for k, v in event.items() if v is not None}

    def _store_event(self, event_id: str, event: dict, data: dict):
        try:
            return self._append_event(event_id, data)
        except IdConflict:
            if not self._suppressive(event):
                raise FrontDeskError(409, "FD_EVENT_ID_REUSED") from None
        # an opt-out under a reused id is kept under a derived id: keeping it can only block more. The id is derived
        # from the event's own fields, so the same opt-out delivered again lands on the same record
        derived = f"{event_id}#conflict-{self._fields_sha(data)[:16]}"
        try:
            return self._append_event(derived, dict(data, conflicted_id=event_id))
        except IdConflict:
            raise FrontDeskError(409, "FD_EVENT_ID_REUSED") from None

    def _append_event(self, rid: str, data: dict):
        """Append a consent record, or return the one held under ``rid`` when it is the same event delivered again
        (the same sender and the same event fields; the service's own receipt stamps are not compared). Raises
        IdConflict for a different event under the id, FrontDeskError 503 when the store is closed."""
        try:
            try:
                return self._append("consent", rid, data)
            except IdConflict:
                held = self.log.get("consent", rid)
                if held is not None and self._event_fields(held["data"]) == self._event_fields(data):
                    return Appended(held, True)
                raise
        except StoreClosed:
            raise FrontDeskError(503, "FD_STORE_CLOSED") from None
        except ValueError:
            raise FrontDeskError(422, "FD_EVENT_TOO_LARGE") from None   # the log refused the record's size

    @staticmethod
    def _event_fields(data: dict) -> dict:
        """What a redelivery must repeat to be the same consent event: the sender and the event's own fields. The
        event time is the sender's only for an opt-in (its capture time); on every other kind the service stamps it
        on receipt, so it is left out, as are ``received_t`` and ``stamped_t``."""
        event = dict(data["event"])
        if event.get("kind") != "opt_in":
            event.pop("t", None)
        return {"actor": data.get("actor"), "event": event}

    @classmethod
    def _fields_sha(cls, data: dict) -> str:
        return _hash(json.dumps(cls._event_fields(data), sort_keys=True))

    @staticmethod
    def _definitive(event: dict) -> bool:
        """For a suppressive event (``_suppressive``, the only caller's precondition): is it a STOP on file? A carrier
        opt-out, a reassignment and a reviewer's opt_out ruling are; a reply is only when read as ``opted_out``. A reply
        held for a person (``unrecognised_reply``, which a review clears) or a likely opt-out (``possible_opt_out``) is
        not: it never clears another event's unfiled mark (fail closed)."""
        return event["kind"] != "inbound_sms" or ck.opt_out_reading(event["text"]) == "opted_out"

    @staticmethod
    def _suppressive(event: dict) -> bool:
        if event["kind"] in SUPPRESSIVE:
            return True
        if event["kind"] == "inbound_sms":
            return ck.opt_out_reading(event["text"]) is not None
        return event["kind"] == "staff_review" and event.get("ruling") == "opt_out"

    @staticmethod
    def _is_help(text: str) -> bool:
        return " ".join(channels.normalise(text).split()) in HELP_WORDS

    def _quarantine(self, actor: str, body: dict, now: int) -> None:
        """Keep a refused event's shape (never the raw number or text) so an unreadable opt-out is not lost."""
        raw = body.get("number")
        data = {"event_id": body.get("event_id"), "kind": body.get("kind"), "actor": actor, "received_t": now,
                "number_sha256": _hash(raw) if isinstance(raw, str) else None,
                "client_sha256": _hash(body["client_id"]) if isinstance(body.get("client_id"), str) else None,
                "text_sha256": _hash(body["text"]) if isinstance(body.get("text"), str) else None}
        try:
            self._append("quarantine", f"{body.get('event_id')}#{now}", data)
        except (StoreClosed, IdConflict, ValueError):
            pass                                         # the 422 still tells the gateway to keep the event

    # ------------------------------------------------------------------ the one consent check
    def _history(self, key: ConsentKey) -> list:
        """The person's consent events on file, oldest first, as (record id, event) pairs (a copy)."""
        with self._lock:
            return list(self._events.get(key, ()))

    def _state(self, key: ConsentKey, message_class: str, t: int, mark: bool = True) -> dict:
        """The keeper's answer for a would-be send now: {"decision", "reason"}. Never raises."""
        d = self._decide(key, message_class, "probe", t, mark)
        return {"decision": d[0], "reason": d[1]}

    def _decide(self, key: ConsentKey, message_class: str, send_id: str,
                t: int, mark: bool = True) -> tuple[str, Optional[str], list[str]]:
        """(decision, reason, evidence record ids) from the log as it stands, and ``block`` while an opt-out for the
        person is arriving (``mark``; only a STOP's own receipt reads past it). Fails closed on anything."""
        _need_key(key)
        if self.closed:
            return "block", "store_closed", []
        if mark and self._marked(key):
            return "block", "opt_out_arriving", []
        history = self._history(key)
        events = [e for _rid, e in history] + [{"kind": "send_attempt", "t": t, "client_id": key.client,
                                                "number": key.number, "send_id": send_id,
                                                "message_class": message_class}]
        try:
            out = ck.ConsentKeeper().replay(events)
        except Exception:                                 # an unreadable history never sends
            return "block", "consent_unknown", []
        if len(out) != 1:
            return "block", "consent_unknown", []
        d = out[0]
        ids = [history[i][0] for i in d.evidence if i < len(history)]
        return d.decision, d.reason, ids

    def blocked(self, client: str, number: str, message_class: str = "informational") -> bool:
        """True unless the keeper allows a send of this class to this person (any spelling) right now (read from the
        log); True for input that is not a readable client and number (fail closed)."""
        try:
            key = consent_key(client, number)
        except FrontDeskError:
            return True
        return self._decide(key, message_class, "probe", self.stamp(key))[0] != "allow"

    def consent_view(self, client_id: str, number: str) -> dict:
        """The record a reviewer reads: the state for each class and the unread replies (dashboard, compliance).
        Unreadable input: 422 (consent_key)."""
        key = consent_key(client_id, number)
        t = self.stamp(key)
        events = [e for _rid, e in self._history(key)]
        unread: tuple = ()
        if not self.closed:
            keeper = ck.ConsentKeeper()
            try:
                keeper.replay(events)
                unread = keeper.unread_replies(key.client, key.number)
            except ValueError:
                unread = ()
        return {"client_id": key.client, "number": key.number, "store_closed": self.closed,
                "informational": self._state(key, "informational", t),
                "marketing": self._state(key, "marketing", t),
                "unread_replies": [{"t": u[0], "text": u[1]} for u in unread], "events": len(events)}

    # ------------------------------------------------------------------ the one send path
    def send(self, client: str, number: str, message_class: str, text: str, send_id: str, sender_number: str,
             purpose: str, idempotency_key: Optional[str] = None) -> SendResult:
        """Check, record, and only then send. A send id already decided is never sent again.

        Steps (docs/rr/contracts/frontdesk-send.md, section 2): the decision is made and written under the number's
        lock (the order every consent event and every other send for the number is serialised in). The final check
        and the dispatch record follow under that lock, with no network call inside it. The provider is called after
        the lock is let go, so a STOP is never kept waiting by a slow or stalled provider (rt-blackout); the provider
        gets ``idempotency_key`` (default: the send id) and a fence it reads as its last step before submitting, so a
        STOP on file before that read stops the message (``withdrawn``). An allow counts as a text from its decision
        on (F-05), whatever the provider later says."""
        idem = send_id if idempotency_key is None else idempotency_key
        if not isinstance(send_id, str) or not isinstance(idem, str):
            raise FrontDeskError(422, "FD_ID_RESERVED")      # no usable id: refused
        if not send_id.strip() or not idem.strip():
            raise FrontDeskError(422, "FD_ID_UNREADABLE")    # an empty id names no message: refused, never a 500
        if send_id.startswith(TEXTBACK_SEND_PREFIX) or idem.startswith(TEXTBACK_SEND_PREFIX):
            raise FrontDeskError(422, "FD_ID_RESERVED")      # the text-back's space: refused
        key = consent_key(client, number)                    # WHO: one key for every spelling, or 422
        out = self._send_decide(key, message_class, text, send_id, sender_number, purpose, idem)
        if isinstance(out, SendResult):
            return out
        return self._send_deliver(out)

    def _send_decide(self, key: ConsentKey, message_class: str, text: str, send_id: str,
                     sender_number: str, purpose: str, idempotency_key: str):
        """Under the person's lock: a SendResult when nothing goes to the provider, else a _Handoff."""
        with self.key_lock(key):
            with self._lock:
                prior = self._sends.get(send_id)
                events_seen = len(self._history(key))
                outcome = self._send_outcome(send_id) if prior is not None else None
            if prior is not None:
                if _record_key(prior) != key:
                    # a send id is one message to one person: another client's or number's repeat is never its
                    # duplicate (a "duplicate:sent" here would claim a delivery that never reached this number)
                    return SendResult(send_id, "block", "send_id_reused", "id_conflict")
                return SendResult(send_id, prior["decision"], prior["reason"], "duplicate:" + outcome)
            t = self.stamp(key)
            decision, reason, evidence = self._decide(key, message_class, send_id, t)
            # dispatch_recorded: this decision's send_dispatch (if any) is on file before its provider call, so a
            # missing dispatch after a restart proves the provider was never called (older decisions lack the flag)
            record = {"send_id": send_id, "client_id": key.client, "number": key.number,
                      "message_class": message_class,
                      "purpose": purpose, "decision": decision, "reason": reason, "evidence": evidence, "t": t,
                      "text_sha256": _hash(text), "dispatch_recorded": True}
            try:
                self._append("send_decision", send_id, record)
            except (StoreClosed, IdConflict):
                return SendResult(send_id, "block", "store_closed", "not_attempted")
            if decision != "allow":
                return SendResult(send_id, decision, reason, "not_attempted")
            with self._lock:
                self._delivering.add(send_id)
            return _Handoff(send_id, key, message_class, sender_number, text, reason, events_seen,
                            idempotency_key)

    def _send_outcome(self, send_id: str) -> str:
        """What is known of a decided send (caller holds the front-desk lock): its recorded result; ``in_progress``
        while this process is still delivering it; ``unknown`` when it was dispatched (or decided by older code) and
        no result is on file; ``not_dispatched`` when its decision promises a dispatch record and there is none, so
        the provider was never called."""
        res = self._results.get(send_id)
        if res is not None:
            return res["result"]
        if send_id in self._delivering:
            return "in_progress"
        if send_id in self._dispatched or self._sends.get(send_id, {}).get("dispatch_recorded") is not True:
            return "unknown"
        return "not_dispatched"

    @property
    def dedupes(self) -> bool:
        """True when the sender is a ``send_once`` adapter (it promises to deduplicate on the idempotency key)."""
        return callable(getattr(self.sender, "send_once", None))

    def resend_safe(self, send_id: str) -> bool:
        """May a later attempt of the same message be sent although ``send_id``'s outcome is unknown? Only when that
        send was dispatched with its idempotency key and the sender deduplicates on it."""
        with self._lock:
            return send_id in self._dispatched and self.dedupes

    def _send_deliver(self, h: _Handoff) -> SendResult:
        """The final check, the dispatch record, the provider call (no lock held across it) and its result."""
        try:
            result = self._dispatch_and_call(h)
            try:
                self._append("send_result", h.send_id, {"send_id": h.send_id, "client_id": h.key.client,
                                                        "number": h.key.number, "result": result,
                                                        "t": epoch(self.clock.now())})
            except (StoreClosed, IdConflict):
                pass      # the decision (and dispatch) are on file; the result is unknown to the log; never resent
        finally:
            with self._lock:
                self._delivering.discard(h.send_id)
        return SendResult(h.send_id, "allow", h.reason, result)

    def _dispatch_and_call(self, h: _Handoff) -> str:
        if getattr(self.sender, "wired", False) is not True:          # a bool True, nothing else counts (C1)
            return "not_wired"
        # built before the final check: after it, nothing but the lock release lies between the check and the call
        msg = Outbound(message_id=h.send_id, brand="zbm", channel="sms", to=h.key.number, sender=h.sender_number,
                       subject=None, text=h.text)
        with self.key_lock(h.key):
            seen = len(self._history(h.key))
            if self._marked(h.key):
                return "withdrawn"                    # an opt-out is on its way in: not sent
            if seen != h.events_seen and self._decide(h.key, h.message_class, h.send_id,
                                                      self.stamp(h.key))[0] != "allow":
                return "withdrawn"                    # a consent event landed after the decision: not sent
            try:
                self._append("send_dispatch", h.send_id, {"send_id": h.send_id, "client_id": h.key.client,
                                                          "number": h.key.number,
                                                          "idempotency_key": h.idempotency_key,
                                                          "t": epoch(self.clock.now())})
            except (StoreClosed, IdConflict):
                return "not_dispatched"
            token = object()
            with self._lock:
                self._inflight[h.send_id] = token
        try:
            return self._call_sender(h, msg, self._fence(h, seen, token))
        finally:
            with self._lock:
                self._inflight.pop(h.send_id, None)

    def _fence(self, h: _Handoff, seen: int, token: object) -> Callable[[], bool]:
        """The fence for one in-flight send: True only while the send is in flight under this token, the log is
        open, and the number's consent still allows it, read from the log as it stands at the call (a STOP is on
        file once it is indexed under the front-desk lock, which this read takes). Takes no number lock."""
        def live() -> bool:
            with self._lock:
                return self._inflight.get(h.send_id) is token

        def fence() -> bool:
            with self._lock:
                ok = self._inflight.get(h.send_id) is token
                changed = len(self._history(h.key)) != seen
            if not ok or self.closed or self._marked(h.key):
                return False
            if not changed:
                return True
            allowed = self._decide(h.key, h.message_class, h.send_id, self.stamp(h.key))[0] == "allow"
            return allowed and live()
        return fence

    def _call_sender(self, h: _Handoff, msg: Outbound, fence: Callable[[], bool]) -> str:
        """One provider call with an overall deadline (C3). The call runs on its own thread; the caller waits at most
        ``send_deadline`` and then answers ``unknown`` (the in-flight mark is dropped, so the fence says False to a
        provider that gets there later). A send_once adapter reads the fence itself; a plain sender is fenced here,
        as the last step before ``send``. A crash inside the provider (a BaseException) is re-raised here."""
        once = getattr(self.sender, "send_once", None)
        box: dict = {}

        def call() -> None:
            try:
                if callable(once):
                    box["out"] = once(msg, h.idempotency_key, fence)
                    box["once"] = True
                elif fence():
                    box["out"] = self.sender.send(msg)
                else:
                    box["withdrawn"] = True
            except Exception:
                box["out"] = "failed"
            except BaseException as exc:                  # a dying process: the caller dies with it
                box["crash"] = exc

        worker = threading.Thread(target=call, name="frontdesk-send", daemon=True)
        worker.start()
        worker.join(self.send_deadline)
        if worker.is_alive():
            return "unknown"
        if "crash" in box:
            raise box["crash"]
        if box.get("withdrawn"):
            return "withdrawn"
        out = box.get("out")
        # exactly a plain str and one of the known answers: an object that compares equal to anything, a str
        # subclass, "SENT", None: all "failed" (never written to the log as given)
        if type(out) is str:
            if out == FENCED and box.get("once"):
                return "withdrawn"
            if out in SENDER_ANSWERS:
                return out
        return "failed"

    # ------------------------------------------------------------------ RR-F2 missed-call text-back
    def missed_call(self, actor: str, body: dict, client_cfg: Optional[dict]) -> dict:
        """Decide and (when allowed now) send the one text-back for a missed call. Idempotent on missed_call_id."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        # the owner key is the call desk's alone: a gateway body never carries one (the route's model forbids extra
        # fields; it is dropped here too, so no other entry can smuggle one in). Without an owner, an id in the
        # transfers' reserved space is refused 422 FD_ID_RESERVED (``_check_owner``, rt-labyrinth)
        return self.textback_request({k: v for k, v in body.items() if k != "transfer_case_id"}, client_cfg)

    def textback_request(self, body: dict, client_cfg: Optional[dict]) -> dict:
        """The text-back for a missed call, or for a transfer that fell back: then the call desk puts the case in
        ``body["transfer_case_id"]`` and the id must be ``transfer_textback_id(case)``. Callers already checked."""
        started = time.monotonic()
        mcid = body["missed_call_id"]
        client = self._client(body["client_id"])
        transfer_case_id = body.get("transfer_case_id")
        _check_owner(mcid, transfer_case_id)
        out = self._textback_attempt(client, mcid, body, client_cfg, attempt=1, transfer_case_id=transfer_case_id)
        if not out["duplicate"]:
            out["latency_ms"] = round((time.monotonic() - started) * 1000, 3)
        return out

    def textback_retry(self, body: dict, client_cfg: Optional[dict], attempt: int) -> dict:
        """Attempt ``attempt`` (2, 3, ...) of a text-back whose attempt ``attempt - 1`` is on file as
        ``send_failed``: consent, the repeat rule and quiet hours are all read again now, and the attempt is recorded
        under its own id (``<missed_call_id>#<attempt>``). Anything else on file (a later attempt, another action)
        is answered from the record as a duplicate. The caller (the transfer tick) owns the bound and the backoff."""
        mcid = body["missed_call_id"]
        client = self._client(body["client_id"])
        transfer_case_id = body.get("transfer_case_id")
        _check_owner(mcid, transfer_case_id)
        with self.textback_lock(mcid):
            with self._lock:
                held = self._textbacks.get(mcid)
            if held is None:
                return self._textback_attempt(client, mcid, body, client_cfg, 1, transfer_case_id)
            _check_held_owner(held, transfer_case_id)
            if held["action"] != "send_failed" or held["attempt"] != attempt - 1:
                return dict(self._public_textback(held), duplicate=True)
            return self._textback_attempt(client, mcid, body, client_cfg, attempt, transfer_case_id)

    def _textback_attempt(self, client: str, mcid: str, body: dict, cfg: Optional[dict], attempt: int,
                          transfer_case_id: Optional[str] = None) -> dict:
        """One text-back attempt. The text-back's own lock is held from the "already held?" check to the record
        (across the provider call too), so two requests for one missed_call_id (a gateway retry, a transfer result
        and a tick) decide once, even with no readable number. With a readable caller the number's lock is held from
        the first read (pending, last text, consent) to the send decision, so concurrent missed calls from one caller
        text at most once (F-05: an allowed send counts as a text from its decision); it is let go before the
        provider is called, so a STOP never waits on the provider."""
        key = self._caller_key(client, body.get("caller_id"))
        with self.textback_lock(mcid):
            with self._lock:
                held = self._textbacks.get(mcid)
            if held is not None:
                _check_held_owner(held, transfer_case_id)
                self._check_same_caller(mcid, client, key, held)
                if held["attempt"] >= attempt:
                    return dict(self._public_textback(held), duplicate=True)
            with self._lock:
                prior = self._sends.get(textback_send_id(mcid, attempt))
            if prior is not None:
                self._check_same_caller(mcid, client, key, prior)
            if key is None:
                step = self._textback_decide(client, None, mcid, body, cfg, attempt, transfer_case_id)
            else:
                with self.key_lock(key):
                    step = self._textback_decide(client, key, mcid, body, cfg, attempt, transfer_case_id)
            if isinstance(step, dict):
                return step                                  # decided and recorded without a send
            base, pending = step
            sent = pending if isinstance(pending, SendResult) else self._send_deliver(pending)
            base["send"] = {"send_id": sent.send_id, "decision": sent.decision, "reason": sent.reason,
                            "result": sent.result}
            # a send whose "sent" is already on file (read back after a restart) is this attempt's answer: sent,
            # never "failed" (which would be retried: a second delivery)
            delivered = sent.result == "sent" or (sent.result == "duplicate:sent" and self._same_caller(
                client, key, self._sends.get(sent.send_id)))
            action = "sent" if delivered else "send_refused" if sent.decision != "allow" else "send_failed"
            return self._textback_record(base, action, sent.reason or sent.result)

    @staticmethod
    def _caller_key(client: str, caller_id: object) -> Optional[ConsentKey]:
        """The caller's key, or None when the caller id is not a readable number (the text-back records that)."""
        try:
            return consent_key(client, caller_id)
        except FrontDeskError:
            return None

    @staticmethod
    def _same_caller(client: str, key: Optional[ConsentKey], d: Optional[dict]) -> bool:
        """``d`` (a text-back or send record) is for this caller: the same person, or, for an unreadable caller, the
        same client with no number on file."""
        if d is None or d.get("client_id") != client:
            return False
        return d.get("number") is None if key is None else _record_key(d) == key

    def _check_same_caller(self, mcid: str, client: str, key: Optional[ConsentKey], held: dict) -> None:
        """A missed-call id is one call from one caller: a re-delivery with another client or caller (readable or
        not) is refused 409 and the conflict recorded (by hash, never the raw number); it is never answered with,
        or counted as, the first caller's text-back."""
        if self._same_caller(client, key, held):
            return
        data = {"missed_call_id": mcid, "client_id": client,
                "number_sha256": _hash(key.number) if key is not None else None}
        try:
            self._append("textback_conflict", f"{mcid}#conflict-{_hash(json.dumps(data, sort_keys=True))[:16]}",
                         data)
        except (StoreClosed, IdConflict):
            pass                                          # already recorded (or the log is closed): still refused
        raise FrontDeskError(409, "FD_TEXTBACK_ID_TAKEN")

    def _textback_decide(self, client: str, key: Optional[ConsentKey], mcid: str, body: dict, cfg: Optional[dict],
                         attempt: int, transfer_case_id: Optional[str]):
        """Everything up to the send decision (under the caller's locks). Returns the recorded public text-back when
        nothing is to be sent, else ``(base record, SendResult or _Handoff)``."""
        now_dt = self.clock.now()
        now = epoch(now_dt)
        base = {"missed_call_id": mcid, "client_id": client, "number": key.number if key else None,
                "attempt": attempt, "t": now,
                "call": {k: body.get(k) for k in ("caller_id", "line_type", "recipient_time_zone",
                                                  "recipient_state", "spanish")}}
        if transfer_case_id is not None:
            base["transfer_case_id"] = transfer_case_id
        if cfg is None or not cfg.get("sms_from"):
            return self._textback_record(base, "do_not_send", "client_not_configured")
        if key is not None:
            with self._lock:
                pending = self._pending.get(key)
            if pending is not None and pending != mcid:
                return self._textback_record(base, "do_not_send", "text_already_pending")
        # this attempt's own send id never counts against itself: re-run after a restart, its earlier decision comes
        # back through the send path as ``duplicate:<outcome>`` and is recorded as what it was
        exclude = self._own_undelivered_sends(mcid, attempt) | {textback_send_id(mcid, attempt)}
        since = None if key is None else self._since_last_text(key, now, exclude)
        record = {"missed_call_id": mcid, "caller_id": body.get("caller_id"), "line_type": body.get("line_type"),
                  "recipient_time_zone": body.get("recipient_time_zone"), "seconds_since_last_text_to_number": since}
        d = textback.decide(record, now=now_dt, opted_out=lambda n: self.blocked(client, n),
                            callback_number=cfg.get("callback_number"), spanish=body.get("spanish") is True)
        if d.action == "do_not_send":
            return self._textback_record(base, "do_not_send", d.reason)
        local = now_dt.astimezone(channels.zone(body["recipient_time_zone"]))
        q = quiet.check(body.get("recipient_state"), local, textback.SEND_DEADLINE_SECONDS)
        base["quiet_rule"], base["quiet_status"] = q.rule, q.status
        if d.action == "defer_until_0800" or not q.allowed:
            if q.next_allowed is None:
                return self._textback_record(base, "do_not_send", "no_window_within_14_days")
            return self._textback_record(dict(base, not_before=epoch(q.next_allowed)), "defer_until", "quiet_hours")
        assert key is not None                       # textback.decide never sends to an unreadable caller id
        return base, self._send_decide(key, "informational", d.text, textback_send_id(mcid, attempt),
                                       cfg["sms_from"], "textback", textback_key(mcid))

    def _own_undelivered_sends(self, mcid: str, attempt: int) -> frozenset[str]:
        """The send ids of this text-back's earlier attempts that cannot have reached the person a second time if
        this attempt goes: their outcome is on file as not delivered (UNDELIVERED, or a decision whose dispatch
        never happened), or it is unknown but was dispatched under this text-back's key to a deduplicating sender
        (the provider delivers the key at most once). Only those are left out of the repeat rule for a retry; any
        other allowed send still counts as a text (F-05, fail closed)."""
        ids = [textback_send_id(mcid, k) for k in range(1, attempt)]
        dedupes = self.dedupes
        with self._lock:
            return frozenset(i for i in ids if i in self._sends and (
                self._send_outcome(i) in UNDELIVERED
                or (self._send_outcome(i) in ("unknown",) and dedupes and i in self._dispatched)))

    def _since_last_text(self, key: ConsentKey, now: int, exclude: frozenset[str] = frozenset()) -> Optional[int]:
        with self._lock:
            times = [t for sid, t in self._texts.get(key, {}).items() if sid not in exclude]
        return None if not times else max(0, now - max(times))

    def _textback_record(self, base: dict, action: str, reason: str) -> dict:
        data = dict(base, action=action, reason=reason)
        rid = f"{base['missed_call_id']}#{base['attempt']}"
        try:
            self._append("textback", rid, data)
        except StoreClosed:
            raise FrontDeskError(503, "FD_STORE_CLOSED") from None
        except IdConflict:
            # the id is the text-back and its attempt, never a clock reading: a record already under it for the same
            # text-back (same client and number) is that attempt's answer, so it is returned, not refused
            held = self._held_textback(rid)
            if held is None or any(held.get(k) != data.get(k) for k in ("missed_call_id", "client_id", "number",
                                                                          "attempt", "transfer_case_id")):
                raise FrontDeskError(409, "FD_EVENT_ID_REUSED") from None
            return dict(self._public_textback(held), duplicate=True)
        return self._public_textback(data)

    def _held_textback(self, rid: str) -> Optional[dict]:
        try:
            rec = self.log.get("textback", rid)
        except StoreClosed:
            raise FrontDeskError(503, "FD_STORE_CLOSED") from None
        return None if rec is None else rec["data"]

    @staticmethod
    def _public_textback(d: dict) -> dict:
        return {"missed_call_id": d["missed_call_id"], "action": d["action"], "reason": d["reason"],
                "attempt": d["attempt"], "not_before": d.get("not_before"), "send": d.get("send"),
                "quiet_rule": d.get("quiet_rule"), "quiet_status": d.get("quiet_status"), "duplicate": False}

    def textback_tick(self, configs: Callable[[str], Optional[dict]]) -> dict:
        """Retry every deferred text-back that is due: consent, the repeat rule and quiet hours are read again."""
        now = epoch(self.clock.now())
        with self._lock:
            due = [d for d in self._textbacks.values() if d["action"] == "defer_until" and d["not_before"] <= now]
        out, errors = [], []
        for d in due:
            # each deferred text-back stands on its own: one that fails is reported and stays deferred (its record is
            # unchanged), and the rest still run
            try:
                body = dict(d["call"], client_id=d["client_id"], missed_call_id=d["missed_call_id"])
                out.append(self._textback_attempt(d["client_id"], d["missed_call_id"], body,
                                                  configs(d["client_id"]), d["attempt"] + 1,
                                                  d.get("transfer_case_id")))
            except FrontDeskError as exc:
                errors.append({"missed_call_id": d["missed_call_id"], "code": exc.code})
            except Exception:
                errors.append({"missed_call_id": d["missed_call_id"], "code": "FD_INTERNAL_ERROR"})
        return {"retried": len(out), "results": out, "errors": errors}

    def _unfiled_count(self) -> int:
        """How many opt-out events are not on file (fail-closed marks held in memory)."""
        with self._arriving_mu:
            return sum(len(entries) for entries in self._unfiled.values())

    def status(self) -> dict:
        """Counts only: never record content."""
        with self._lock:
            return {"store_closed": self.closed, "problem": self.log.problem, "records": len(self.log),
                    "numbers": len(self._events), "sends": len(self._sends),
                    "deferred_textbacks": sum(1 for d in self._textbacks.values() if d["action"] == "defer_until"),
                    "fallbacks_settled": self._settled_fallbacks,
                    "textback_conflicts": self._textback_conflicts,
                    "opt_outs_unfiled": self._unfiled_count(),
                    "torn_set_aside": list(self.log.torn_set_aside)}
