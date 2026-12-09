"""
The front desk's consent side, wired (Lane F, RR-F1b): consent events in, the ONE send path, and the missed-call
text-back. Every decision is read from the front-desk log (frontdesk_store.FrontDeskLog) at the moment it is made;
nothing here keeps a copy of anyone's consent outside that log and its in-process index (rebuilt from the log at
start, updated under the same lock as each append).

Fail closed, everywhere:
- A consent event is acknowledged only after it is durable. An event the keeper cannot read is refused (422); a
  refused opt-out from a number that cannot be read is kept in quarantine (by hash) so it is never silently gone.
- A different event under an id already held is refused (409), EXCEPT an opt-out (a STOP reading, a carrier opt-out,
  a reassignment): it is kept under a derived id, because keeping it can only block more.
- Every send goes through ``send``: under the number's lock, the keeper replays that (client, number) history plus
  this send attempt, the decision is written, and only an ``allow`` reaches the sender. A send id is used once.
- A closed log, a keeper that raises, a sender that raises: no send.
- Event times: an opt-in counts from OPT_IN_SKEW_SECONDS before when it was captured (``occurred_at``, never in
  the future); every other event, and every send, counts from when the front desk received or made it, stamped per
  number never earlier than the last stamp on file (``stamp``). A late-delivered opt-in therefore never outranks a
  STOP received after its capture, nothing a caller supplies can date an event ahead of a STOP, and a clock that
  steps back cannot put a send before an opt-out already on file. Cost, fail closed: a STOP delivered late, after a
  newer written consent, still blocks.

Nothing here writes legal wording: the text-back's words are textback.message (unchanged); the HELP reply is NOT
sent (its wording is a counsel item for Andre); a HELP is recorded and flagged ``help_reply_due``.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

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


class FrontDeskError(Exception):
    """A refusal with a stable code and HTTP status; never carries record content."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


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


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


class FrontDesk:
    """Consent events, the one send path, and the missed-call text-back, all over one FrontDeskLog."""

    def __init__(self, data_dir: Optional[str], clock, sender, owner_closed: Callable[[], bool] = lambda: False):
        self.log = FrontDeskLog(data_dir)
        self.clock = clock
        self.sender = sender
        self._owner_closed = owner_closed
        self._lock = threading.RLock()
        self._key_locks: dict[tuple[str, str], threading.RLock] = {}
        self._events: dict[tuple[str, str], list[tuple[str, dict]]] = {}
        self._sends: dict[str, dict] = {}
        self._results: dict[str, dict] = {}
        # per (client, number): send id -> when it counts as a text (its allow decision, or its delivery)
        self._texts: dict[tuple[str, str], dict[str, int]] = {}
        self._textbacks: dict[str, dict] = {}
        # per missed_call_id: serialises every check-then-write of that text-back, with or without a readable number
        self._textback_locks: dict[str, threading.RLock] = {}
        self._pending: dict[tuple[str, str], str] = {}     # (client, number) -> missed_call_id deferred
        # per (client, number): the latest time stamped by this service on a received event or a send. Every later
        # receipt or send is stamped no earlier, so a clock that steps back can never put a send before an opt-out
        # already on file (Lane F finding F-02)
        self._watermark: dict[tuple[str, str], int] = {}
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
            key = (e["client_id"], e["number"])
            self._events.setdefault(key, []).append((rec["id"], e))
            if e["kind"] != "opt_in":
                self._watermark[key] = max(self._watermark.get(key, e["t"]), e["t"])
        elif kind == "send_decision":
            self._sends[d["send_id"]] = d
            key = (d["client_id"], d["number"])
            self._watermark[key] = max(self._watermark.get(key, d["t"]), d["t"])
            if d["decision"] == "allow":
                # an allowed send counts as a text from the moment it is decided, whatever the provider later says,
                # so a racing or retried missed call never texts the number again inside 5 minutes (finding F-05)
                self._count_text(key, d["send_id"], d["t"])
        elif kind == "send_result":
            self._results[d["send_id"]] = d
            if d["result"] == "sent":
                self._count_text((d["client_id"], d["number"]), d["send_id"], d["t"])
        elif kind == "textback":
            self._textbacks[d["missed_call_id"]] = d
            key = (d["client_id"], d.get("number") or "")
            if d["action"] == "defer_until" and d.get("number"):
                self._pending[key] = d["missed_call_id"]
            elif self._pending.get(key) == d["missed_call_id"]:
                del self._pending[key]
        for listener in self.listeners:
            listener(rec)

    def _count_text(self, key: tuple[str, str], send_id: str, t: int) -> None:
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

    def stamp(self, client: str, number: str) -> int:
        """The time to stamp a receipt or a send for this number: the clock, never earlier than the latest stamp
        already on file for it."""
        now = epoch(self.clock.now())
        with self._lock:
            return max(now, self._watermark.get((client, number), now))

    def key_lock(self, client: str, number: str) -> threading.RLock:
        """The lock that serialises every check, send, text-back decision and consent write for one (client,
        number). Re-entrant: a text-back holds it across its whole read-decide-send, and the send takes it again."""
        with self._lock:
            return self._key_locks.setdefault((client, number), threading.RLock())

    def textback_lock(self, mcid: str) -> threading.RLock:
        """The lock that serialises one text-back (one missed_call_id): its "already held?" check and its record
        write happen under it, whether or not the caller's number is readable. Lock order: text-back, then number,
        then the front-desk lock."""
        with self._lock:
            return self._textback_locks.setdefault(mcid, threading.RLock())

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
            client = self._client(body["client_id"])
        except FrontDeskError:
            self._quarantine(actor, body, now)           # an unreadable client id is kept too, by hash
            raise
        number = ck.normalise_number(body.get("number"))
        if number is None:
            self._quarantine(actor, body, now)
            raise FrontDeskError(422, "FD_NUMBER_UNREADABLE")
        event = self._event(kind, body, client, number, now)
        try:
            ck.ConsentKeeper._validate(event, 0)
        except ValueError:
            raise FrontDeskError(422, "FD_EVENT_UNREADABLE") from None
        data = {"event": event, "event_id": body["event_id"], "actor": actor, "received_t": now}
        with self.key_lock(client, number):
            if kind != "opt_in":
                event["t"] = data["stamped_t"] = self.stamp(client, number)
            out = self._store_event(body["event_id"], event, data)
            state = self._state(client, number, "informational", self.stamp(client, number))
        reading = ck.opt_out_reading(event["text"]) if kind == "inbound_sms" else None
        return {"event_id": body["event_id"], "duplicate": out.duplicate, "record_id": out.record["id"],
                "effective_ms": round((time.monotonic() - started) * 1000, 3),
                "reading": reading, "help_reply_due": kind == "inbound_sms" and self._is_help(event["text"]),
                "informational_send_now": state}

    @staticmethod
    def _client(raw: str) -> str:
        try:
            return ck.normalise_client(raw)
        except ValueError:
            raise FrontDeskError(422, "FD_CLIENT_UNREADABLE") from None

    def _event(self, kind: str, body: dict, client: str, number: str, now: int) -> dict:
        event = {"kind": kind, "t": now, "client_id": client, "number": number}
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
        derived = f"{event_id}#conflict-{_hash(json.dumps(self._event_fields(data), sort_keys=True))[:16]}"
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

    @staticmethod
    def _event_fields(data: dict) -> dict:
        """What a redelivery must repeat to be the same consent event: the sender and the event's own fields. The
        event time is the sender's only for an opt-in (its capture time); on every other kind the service stamps it
        on receipt, so it is left out, as are ``received_t`` and ``stamped_t``."""
        event = dict(data["event"])
        if event.get("kind") != "opt_in":
            event.pop("t", None)
        return {"actor": data.get("actor"), "event": event}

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
    def _state(self, client: str, number: str, message_class: str, t: int) -> dict:
        """The keeper's answer for a would-be send now: {"decision", "reason"}. Never raises."""
        d = self._decide(client, number, message_class, "probe", t)
        return {"decision": d[0], "reason": d[1]}

    def _decide(self, client: str, number: str, message_class: str, send_id: str,
                t: int) -> tuple[str, Optional[str], list[str]]:
        """(decision, reason, evidence record ids) from the log as it stands. Fails closed on anything."""
        if self.closed:
            return "block", "store_closed", []
        with self._lock:
            history = list(self._events.get((client, number), ()))
        events = [e for _rid, e in history] + [{"kind": "send_attempt", "t": t, "client_id": client,
                                                "number": number, "send_id": send_id,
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
        """True unless the keeper allows a send of this class to this number right now (read from the log)."""
        return self._decide(client, number, message_class, "probe", self.stamp(client, number))[0] != "allow"

    def consent_view(self, client_id: str, number: str) -> dict:
        """The record a reviewer reads: the state for each class and the unread replies (dashboard, compliance)."""
        client, n = self._client(client_id), ck.normalise_number(number)
        if n is None:
            raise FrontDeskError(422, "FD_NUMBER_UNREADABLE")
        t = self.stamp(client, n)
        with self._lock:
            events = [e for _rid, e in self._events.get((client, n), ())]
        unread: tuple = ()
        if not self.closed:
            keeper = ck.ConsentKeeper()
            try:
                keeper.replay(events)
                unread = keeper.unread_replies(client, n)
            except ValueError:
                unread = ()
        return {"client_id": client, "number": n, "store_closed": self.closed,
                "informational": self._state(client, n, "informational", t),
                "marketing": self._state(client, n, "marketing", t),
                "unread_replies": [{"t": u[0], "text": u[1]} for u in unread], "events": len(events)}

    # ------------------------------------------------------------------ the one send path
    def send(self, client: str, number: str, message_class: str, text: str, send_id: str, sender_number: str,
             purpose: str) -> SendResult:
        """Check, record, and only then send. A send id already decided is never sent again."""
        with self.key_lock(client, number):
            with self._lock:
                prior = self._sends.get(send_id)
            if prior is not None:
                res = self._results.get(send_id, {}).get("result", "unknown")
                return SendResult(send_id, prior["decision"], prior["reason"], "duplicate:" + res)
            t = self.stamp(client, number)
            decision, reason, evidence = self._decide(client, number, message_class, send_id, t)
            record = {"send_id": send_id, "client_id": client, "number": number, "message_class": message_class,
                      "purpose": purpose, "decision": decision, "reason": reason, "evidence": evidence, "t": t,
                      "text_sha256": _hash(text)}
            try:
                self._append("send_decision", send_id, record)
            except (StoreClosed, IdConflict):
                return SendResult(send_id, "block", "store_closed", "not_attempted")
            if decision != "allow":
                return SendResult(send_id, decision, reason, "not_attempted")
            result = self._call_sender(send_id, number, sender_number, text)
            try:
                self._append("send_result", send_id, {"send_id": send_id, "client_id": client, "number": number,
                                                      "result": result, "t": epoch(self.clock.now())})
            except (StoreClosed, IdConflict):
                pass          # the decision is on file; the result is unknown to the log, and nothing is resent
            return SendResult(send_id, decision, reason, result)

    def _call_sender(self, send_id: str, number: str, sender_number: str, text: str) -> str:
        if not getattr(self.sender, "wired", False):
            return "not_wired"
        msg = Outbound(message_id=send_id, brand="zbm", channel="sms", to=number, sender=sender_number,
                       subject=None, text=text)
        try:
            out = self.sender.send(msg)
        except Exception:
            return "failed"
        return out if out in ("sent", "failed", "not_wired") else "failed"

    # ------------------------------------------------------------------ RR-F2 missed-call text-back
    def missed_call(self, actor: str, body: dict, client_cfg: Optional[dict]) -> dict:
        """Decide and (when allowed now) send the one text-back for a missed call. Idempotent on missed_call_id."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        return self.textback_request(body, client_cfg)

    def textback_request(self, body: dict, client_cfg: Optional[dict]) -> dict:
        """The text-back for a missed call or a transfer that fell back (callers already checked)."""
        started = time.monotonic()
        mcid = body["missed_call_id"]
        client = self._client(body["client_id"])
        out = self._textback_attempt(client, mcid, body, client_cfg, attempt=1)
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
        with self.textback_lock(mcid):
            with self._lock:
                held = self._textbacks.get(mcid)
            if held is None:
                return self._textback_attempt(client, mcid, body, client_cfg, attempt=1)
            if held["action"] != "send_failed" or held["attempt"] != attempt - 1:
                return dict(self._public_textback(held), duplicate=True)
            return self._textback_attempt(client, mcid, body, client_cfg, attempt)

    def _textback_attempt(self, client: str, mcid: str, body: dict, cfg: Optional[dict], attempt: int) -> dict:
        """One text-back attempt. The text-back's own lock is held from the "already held?" check to the record, so
        two requests for one missed_call_id (a gateway retry, a transfer result and a tick) decide once, even with no
        readable number. With a readable caller the number's lock is held too, from the first read (pending, last
        text, consent) to the send, so concurrent missed calls from one caller text at most once (F-05)."""
        number = ck.normalise_number(body.get("caller_id"))
        with self.textback_lock(mcid):
            with self._lock:
                held = self._textbacks.get(mcid)
            if held is not None and held["attempt"] >= attempt:
                return dict(self._public_textback(held), duplicate=True)
            if number is None:
                return self._textback_unlocked(client, mcid, body, cfg, attempt)
            with self.key_lock(client, number):
                return self._textback_unlocked(client, mcid, body, cfg, attempt)

    def _textback_unlocked(self, client: str, mcid: str, body: dict, cfg: Optional[dict], attempt: int) -> dict:
        now_dt = self.clock.now()
        now = epoch(now_dt)
        number = ck.normalise_number(body.get("caller_id"))
        base = {"missed_call_id": mcid, "client_id": client, "number": number, "attempt": attempt, "t": now,
                "call": {k: body.get(k) for k in ("caller_id", "line_type", "recipient_time_zone",
                                                  "recipient_state", "spanish")}}
        if cfg is None or not cfg.get("sms_from"):
            return self._textback_record(base, "do_not_send", "client_not_configured")
        if number is not None:
            with self._lock:
                pending = self._pending.get((client, number))
            if pending is not None and pending != mcid:
                return self._textback_record(base, "do_not_send", "text_already_pending")
        since = self._since_last_text(client, number, now, self._own_failed_sends(mcid, attempt))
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
        sent = self.send(client, number, "informational", d.text, f"tb-{mcid}-{attempt}", cfg["sms_from"],
                         "textback")
        base["send"] = {"send_id": sent.send_id, "decision": sent.decision, "reason": sent.reason,
                        "result": sent.result}
        action = "sent" if sent.result == "sent" else "send_refused" if sent.decision != "allow" else "send_failed"
        return self._textback_record(base, action, sent.reason or sent.result)

    def _own_failed_sends(self, mcid: str, attempt: int) -> frozenset[str]:
        """The send ids of this text-back's earlier attempts whose provider result is on file as not delivered
        (``failed`` or ``not_wired``). Only those are left out of the repeat rule for a retry: an allowed send whose
        result is unknown still counts as a text (F-05, fail closed)."""
        ids = (f"tb-{mcid}-{k}" for k in range(1, attempt))
        with self._lock:
            return frozenset(i for i in ids if self._results.get(i, {}).get("result") in ("failed", "not_wired"))

    def _since_last_text(self, client: str, number: Optional[str], now: int,
                         exclude: frozenset[str] = frozenset()) -> Optional[int]:
        if number is None:
            return None
        with self._lock:
            times = [t for sid, t in self._texts.get((client, number), {}).items() if sid not in exclude]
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
                                                                          "attempt")):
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
        out = []
        for d in due:
            body = dict(d["call"], client_id=d["client_id"], missed_call_id=d["missed_call_id"])
            with self._lock:
                self._pending.pop((d["client_id"], d.get("number") or ""), None)
            out.append(self._textback_attempt(d["client_id"], d["missed_call_id"], body,
                                              configs(d["client_id"]), d["attempt"] + 1))
        return {"retried": len(out), "results": out}

    def status(self) -> dict:
        """Counts only: never record content."""
        with self._lock:
            return {"store_closed": self.closed, "problem": self.log.problem, "records": len(self.log),
                    "numbers": len(self._events), "sends": len(self._sends),
                    "deferred_textbacks": sum(1 for d in self._textbacks.values() if d["action"] == "defer_until"),
                    "torn_set_aside": list(self.log.torn_set_aside)}
