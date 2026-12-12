"""
The front desk's call side (Lane F, RR-F1b): each client's routing (business hours, on-call list, numbers), the
warm transfer (RR-F4) driven against the clock, and the recording-disclosure gate. Everything is recorded in the
front-desk log through ``FrontDesk`` (one source of truth); nothing is dialled or recorded from here: the voice
gateway asks, and does what the answer says.

Rules (fail closed):
- Hours and the on-call list are read from the client's routing record and the clock, never from the request.
  No routing record, an unreadable zone, outside hours or nobody on call: straight to the fallback.
- A transfer is opened with a deadline (ring timeout, at most 30 s), kept to the microsecond: the ring window is
  ``[opened, opened + timeout)`` and ``deadline_t`` is its last in-time instant. The gateway reports what happened;
  if it does not by the deadline, ``transfer_tick`` ends the transfer in the fallback. Both paths judge by one rule
  (``past_deadline``), from one clock reading taken under the front-desk lock in which the outcome is recorded.
  Every fallback takes a message (the gateway's voicemail) and asks for the text-back, which reads consent from the
  log at send time (never a copy); a text-back that fails stays owed and the next tick retries it: one that raised
  (nothing on file) is asked for again, and one the provider failed (``send_failed`` on file) is attempted again,
  each attempt under its own record id with consent read afresh, at most FALLBACK_MAX_SENDS sends with a doubling
  backoff from FALLBACK_RETRY_BASE_SECONDS. The bound and the backoff are checked again under the text-back's own
  lock, against what is on file, right before the attempt: a tick's "owed" list is only a candidate list, so
  overlapping ticks cannot spend more than the budget or skip a backoff. A transfer request whose outcome is on file
  is answered from the record; a text-back that could not be asked for then is reported in ``text_back_error`` and
  left owed.
- A fallback text-back's id is ``frontdesk.transfer_textback_id(case_id)``, in a space the voice gateway may not use,
  and its record carries ``transfer_case_id``: only such a record is read as a transfer's (never by the id's shape),
  and only for a transfer that is on file (rt-labyrinth).
- The tick is bounded by what is live: it looks only at open transfers (an index, not every transfer ever opened)
  and at owed text-backs (rt-siphon). Each case stands on its own: one that fails, for any reason, is reported in
  ``errors`` and the rest still run; a case that can never be sent (no transfer on file) is dropped from the owed
  list and reported.
- Never retried forever (docs/rr/contracts/frontdesk-send.md, section 6): a fallback whose text-back id is held by
  another owner's record answers 409 on every attempt, so the first 409 writes a durable ``fallback_settled`` record
  (the case leaves the owed list for good, the tick that settles it reports the error once and lists the case in
  ``settled``, the view shows ``text_back_settled``, the status counts it). A transient error (503, an unexpected
  exception) stays owed.
- Never delivered twice: an attempt whose outcome is unknown (dispatched, no result: a crash or the front desk's
  send deadline) is attempted again only when the sender deduplicates on the text-back's idempotency key
  (``FrontDesk.resend_safe``); with any other sender it is settled as it stands (at most once, maybe never).
- A reported outcome is final; a second report, or a report after the tick ended the transfer, returns the outcome
  on file (idempotent).
- Recording: ``recording_start`` allows recording only when this call has a recorded, completed disclosure for the
  same client, played no later than now. Anything else (no disclosure, another client's, a closed log, an unreadable
  request): do not record. The disclosure wording belongs to the RR-F1 voice brain (counsel review open for
  Andre); none is written here.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import channels
import transfer_router as tr
from frontdesk import (TRANSFER_TEXTBACK_PREFIX, UNKNOWN_OUTCOMES, FrontDesk, FrontDeskError, epoch,
                       transfer_textback_id)
from frontdesk_store import IdConflict, StoreClosed

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
US = 1_000_000                       # microseconds per second: deadlines are kept at the clock's full resolution
XFER_PREFIX = TRANSFER_TEXTBACK_PREFIX   # a fallback text-back's missed_call_id is transfer_textback_id(case_id)
FALLBACK_MAX_SENDS = 3               # provider-failed fallback text-back: at most this many send attempts in all
FALLBACK_RETRY_BASE_SECONDS = 30     # wait after the n-th failed send: base * 2 ** (n - 1)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
OPT_OUT_YIELD_SECONDS = 1             # longest the tick waits, per transfer, for an opt-out being filed


class FallbackSettled(FrontDeskError):
    """A fallback text-back refused for good (409): the case is settled on file and never asked for again."""


def instant_us(dt: datetime) -> int:
    """Microseconds since the epoch, UTC, exactly (a datetime's full resolution; no float rounding)."""
    return (dt.astimezone(timezone.utc) - _EPOCH) // timedelta(microseconds=1)


def _opened_us(opened: dict) -> int:
    if "opened_us" in opened:
        return opened["opened_us"]
    return int(opened["opened_t"]) * US          # a transfer opened before deadlines kept microseconds


def deadline_us(opened: dict) -> int:
    """The last instant (microseconds) at which a report is in time. The ring window is ``[opened, opened +
    timeout)``, so this is ``opened + timeout`` less one microsecond. A transfer opened before deadlines kept
    microseconds carries only a whole-second ``deadline_t``; it is read as ending at the start of that second (the
    earlier of the two old readings, so the caller gets the fallback sooner, never later)."""
    if "deadline_us" in opened:
        return opened["deadline_us"]
    return int(opened["deadline_t"]) * US


def past_deadline(now_us: int, opened: dict) -> bool:
    """The one boundary rule for a transfer, used by ``transfer_result`` and ``transfer_tick`` alike: late exactly
    when now is after the deadline. At the deadline itself a report is in time and the tick does not end it."""
    return now_us > deadline_us(opened)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _inside(windows: list, local: datetime) -> bool:
    secs = local.hour * 3600 + local.minute * 60 + local.second
    return any(_minutes(w[0]) * 60 <= secs < _minutes(w[1]) * 60 for w in windows)


class CallDesk:
    """Routing records, warm transfers and the recording gate over a FrontDesk's log."""

    def __init__(self, fd: FrontDesk) -> None:
        self.fd = fd
        self._routing: dict[str, dict] = {}
        self._transfers: dict[str, dict] = {}
        self._outcomes: dict[str, dict] = {}
        self._open: set[str] = set()                      # transfers with no outcome yet: all the tick looks at
        self._disclosures: dict[str, dict] = {}
        # transfers whose fallback asked for a text-back that has no text-back record yet (rebuilt from the log at
        # start, so a text-back a failure or a restart left unsent is retried by the next tick)
        self._fallback_due: set[str] = set()
        self._fallback_failures: dict[str, int] = {}      # case -> fallback sends the provider failed
        self._fallback_retry_at: dict[str, int] = {}      # case -> epoch second from which the next try is due
        self._settled: dict[str, dict] = {}               # case -> its fallback_settled record (never owed again)
        with fd._lock:
            try:
                for rec in fd.log.records():
                    self._on_record(rec)
            except StoreClosed:
                pass
            fd.listeners.append(self._on_record)

    def _on_record(self, rec: dict) -> None:
        kind, d = rec["kind"], rec["data"]
        if kind == "routing":
            self._routing[d["client_id"]] = d["config"]
        elif kind == "transfer_open":
            self._transfers[d["case_id"]] = d
            if d["case_id"] not in self._outcomes:
                self._open.add(d["case_id"])
        elif kind == "transfer_outcome":
            self._outcomes[d["case_id"]] = d
            self._open.discard(d["case_id"])
            if d.get("text_back_requested"):
                self._fallback_due.add(d["case_id"])
        elif kind == "textback" and self._is_fallback(d):
            self._on_fallback_textback(d["transfer_case_id"], d)
        elif kind == "fallback_settled":
            self._settled[d["case_id"]] = d
            self._fallback_due.discard(d["case_id"])
            self._fallback_retry_at.pop(d["case_id"], None)
        elif kind == "recording_disclosure":
            self._disclosures[d["call_id"]] = d

    def _is_fallback(self, d: dict) -> bool:
        """A transfer's text-back record: written by this desk (``transfer_case_id``), under that case's id, for a
        transfer on file. A gateway record never is, whatever its id looks like."""
        case_id = d.get("transfer_case_id")
        return (isinstance(case_id, str) and case_id in self._transfers
                and d.get("missed_call_id") == transfer_textback_id(case_id))

    def _on_fallback_textback(self, case_id: str, d: dict) -> None:
        """A fallback text-back attempt is on file. A provider failure keeps it owed (with a backoff) until
        FALLBACK_MAX_SENDS sends have failed; any other answer (sent, refused, not to be sent, deferred to the
        text-back tick) settles it."""
        send = d.get("send") or {}
        if d.get("action") == "send_failed" and send.get("result") in UNKNOWN_OUTCOMES and not self.fd.resend_safe(
                send.get("send_id", "")):
            pass          # the provider may have it and cannot deduplicate a resend: settled as it stands
        elif d.get("action") == "send_failed":
            failures = self._fallback_failures.get(case_id, 0) + 1
            self._fallback_failures[case_id] = failures
            if failures < FALLBACK_MAX_SENDS:
                self._fallback_due.add(case_id)
                self._fallback_retry_at[case_id] = int(d["t"]) + FALLBACK_RETRY_BASE_SECONDS * 2 ** (failures - 1)
                return
        self._fallback_due.discard(case_id)
        self._fallback_retry_at.pop(case_id, None)

    def _append(self, kind: str, rid: str, data: dict, at: Optional[int] = None):
        try:
            return self.fd._append(kind, rid, data, at=at)
        except StoreClosed:
            raise FrontDeskError(503, "FD_STORE_CLOSED") from None
        except IdConflict:
            raise FrontDeskError(409, "FD_EVENT_ID_REUSED") from None

    # ------------------------------------------------------------------ routing
    def config(self, client_id: str) -> Optional[dict]:
        """The client's latest routing record, or None."""
        with self.fd._lock:
            return self._routing.get(client_id)

    def set_routing(self, client_id: str, body: dict) -> dict:
        """Andre sets a client's routing (validated by the route's model). Idempotent on request_id."""
        client = self.fd._client(client_id)
        if channels.zone(body["time_zone"]) is None or "/" not in body["time_zone"]:
            raise FrontDeskError(422, "FD_ZONE_UNREADABLE")
        cfg = {k: body[k] for k in ("time_zone", "business_hours", "on_call", "ring_timeout_seconds", "sms_from",
                                    "callback_number")}
        out = self._append("routing", f"{client}#{body['request_id']}", {"client_id": client, "config": cfg})
        return {"client_id": client, "duplicate": out.duplicate, "seq": out.record["seq"]}

    def _now_rules(self, cfg: dict, now_dt: datetime) -> tuple[bool, list[str]]:
        """(inside business hours, staff on call at ``now_dt`` in roster order) from the record and that reading."""
        z = channels.zone(cfg["time_zone"])
        if z is None:
            return False, []
        local = now_dt.astimezone(z)
        day = WEEKDAYS[local.weekday()]
        in_hours = _inside(cfg["business_hours"].get(day, []), local)
        on_call = [s["staff_id"] for s in cfg["on_call"]
                   if day in s["days"] and _inside([[s["start"], s["end"]]], local)]
        return in_hours, on_call

    # ------------------------------------------------------------------ RR-F4 warm transfer
    def transfer_start(self, actor: str, body: dict) -> dict:
        """Open a transfer: who to ring now, for how long, the whisper line, and the deadline. Idempotent on case_id.
        Nobody to ring ends at once in the fallback. The clock is read once, under the front-desk lock, for the
        hours, the on-call list, the opening time and the deadline (a retried open in the same burst is a duplicate,
        never a conflict)."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        case_id = body["case_id"]
        client = self.fd._client(body["client_id"])
        with self.fd._lock:
            if case_id in self._transfers:
                return self._view(case_id, duplicate=True)
            now_dt = self.fd.clock.now()
            cfg = self._routing.get(client)
            in_hours, on_call = self._now_rules(cfg, now_dt) if cfg else (False, [])
            case = {"case_id": case_id, "in_business_hours": in_hours, "on_call_order": on_call,
                    "ring_timeout_seconds": cfg["ring_timeout_seconds"] if cfg else tr.MAX_SECONDS,
                    "urgent": body.get("urgent") is True}
            p = tr.plan(case)
            opened_us = instant_us(now_dt)
            deadline_us = opened_us + p.timeout_seconds * US - 1
            caller = {k: body.get(k) for k in ("caller_id", "line_type", "recipient_time_zone", "recipient_state",
                                               "spanish")}
            data = {"case_id": case_id, "client_id": client, "case": case, "ring": list(p.ring),
                    "timeout_seconds": p.timeout_seconds, "reason": p.reason if cfg else "no_routing_config",
                    "opened_us": opened_us, "deadline_us": deadline_us,
                    "opened_t": opened_us / US, "deadline_t": deadline_us / US, "caller": caller,
                    "whisper": tr.whisper_line(None, body.get("need"), urgent=body.get("urgent") is True)}
            self._append("transfer_open", case_id, data, at=epoch(now_dt))
            fallback = False
            if not p.ring:
                fallback = self._record_outcome(case_id, {}, data["reason"], None, now_dt)
        return self._view(case_id, duplicate=False, text_back_error=self._first_textback(fallback, case_id))

    def transfer_result(self, actor: str, case_id: str, body: dict) -> dict:
        """The gateway reports what each rung person did; the router turns it into the outcome (final).

        The clock is read once, inside the front-desk lock, and that one reading both decides in time or late
        (``past_deadline``, the rule the tick uses) and stamps the outcome recorded under the same lock: nothing can
        end the transfer between the decision and the record, and no later reading can stamp it (finding F-06)."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        behaviour = body.get("behaviour") or {}
        with self.fd._lock:
            opened = self._transfers.get(case_id)
            if opened is None:
                raise FrontDeskError(404, "FD_TRANSFER_NOT_FOUND")
            if case_id in self._outcomes:
                return self._view(case_id, duplicate=True)
            now_dt = self.fd.clock.now()
            if past_deadline(instant_us(now_dt), opened):
                # past the deadline the caller is owed the fallback: a late answer is logged, never turned into a
                # connection (finding F-06)
                late = sorted(k for k, v in behaviour.items() if v == tr.ANSWERS)
                fallback = self._record_outcome(case_id, {}, "outcome_reported_after_deadline",
                                                [f"answered_after_deadline:{k}" for k in late], now_dt)
            else:
                fallback = self._record_outcome(case_id, behaviour, None, None, now_dt)
        return self._view(case_id, duplicate=False, text_back_error=self._first_textback(fallback, case_id))

    def _first_textback(self, fallback: bool, case_id: str) -> Optional[str]:
        """Ask for the fallback's text-back once the outcome is on file. The outcome stands either way, so a
        text-back that cannot be asked for now is not an error to the gateway: its code is returned (the text-back
        stays owed and the next tick retries it)."""
        if not fallback:
            return None
        try:
            self._fallback_textback(case_id)
        except FrontDeskError as exc:
            return exc.code
        except Exception:
            return "FD_INTERNAL_ERROR"
        return None

    def transfer_tick(self) -> dict:
        """End every open transfer whose deadline has passed without a report: the fallback, never a drop. Then
        send every fallback text-back still owed (this tick's, and any an earlier failure left unsent).

        Each late transfer is judged and recorded under its own hold of the front-desk lock (never one hold across
        the list, so a STOP waits on at most one outcome append): the clock is read once inside it, and that reading
        both judges it by ``past_deadline`` (the rule ``transfer_result`` uses) and stamps its outcome. Each transfer
        and each text-back stands on its own: one that fails is reported and left for the next tick, and the rest
        still run."""
        ended: list[str] = []
        errors: list[dict] = []
        with self.fd._lock:
            now_us = instant_us(self.fd.clock.now())
            late = sorted(c for c in self._open if past_deadline(now_us, self._transfers[c]))
        for case_id in late:
            # one transfer's step never decides whether the next runs: the loop has no early exit, and every
            # failure is recorded in ``errors`` by ``_end_late`` itself
            code = self._end_late(case_id)
            if code is True:
                ended.append(case_id)
            elif code:
                errors.append({"case_id": case_id, "step": "outcome", "code": code})
        with self.fd._lock:
            now_s = epoch(self.fd.clock.now())
            owed = sorted(c for c in self._fallback_due if self._fallback_retry_at.get(c, now_s) <= now_s)
        sent, settled = [], []
        for case_id in owed:
            try:
                if self._fallback_textback(case_id, retry=True) is None:
                    continue          # another tick spent the attempt (or its backoff restarted): nothing sent
            except FrontDeskError as exc:
                errors.append({"case_id": case_id, "step": "text_back", "code": exc.code})
                if isinstance(exc, FallbackSettled):
                    settled.append(case_id)
                continue
            except Exception:
                # one case's unexpected failure never stops the rest of the tick; it stays owed (bounded by the
                # send budget once anything reaches the provider) and is reported every tick it fails
                errors.append({"case_id": case_id, "step": "text_back", "code": "FD_INTERNAL_ERROR"})
                continue
            sent.append(case_id)
        out = {"ended": len(ended), "case_ids": ended, "text_backs": sent, "errors": errors}
        if settled:
            out["settled"] = settled          # reported by the tick that settles them, once (never owed again)
        return out

    def _end_late(self, case_id: str):
        """End one late transfer in the fallback. True when this call ended it; None when there was nothing to end
        (reported, or ended by another tick, since the scan; or not late by a fresh reading: the clock stepped back);
        else the error code (the transfer stays open and the next tick tries again).

        A lock is not fair: an opt-out being filed gets the front-desk lock before this transfer (at most
        OPT_OUT_YIELD_SECONDS). The front-desk lock is then taken for this transfer alone (one outcome append, one
        fsync), never across the whole list: a STOP waits on at most one of these, not on the tick (rt-splitsecond).
        Under it the transfer is judged again from a fresh clock reading, the one that stamps its outcome (F-06)."""
        self.fd.yield_to_opt_outs(OPT_OUT_YIELD_SECONDS)
        try:
            with self.fd._lock:
                now_dt = self.fd.clock.now()
                if case_id not in self._open or not past_deadline(instant_us(now_dt), self._transfers[case_id]):
                    return None
                self._record_outcome(case_id, {}, "outcome_not_reported_by_deadline", None, now_dt)
        except FrontDeskError as exc:
            return exc.code
        except Exception:
            return "FD_INTERNAL_ERROR"
        return True

    def _record_outcome(self, case_id: str, behaviour: dict, note: Optional[str], extra: Optional[list],
                        now_dt: datetime) -> bool:
        """Record the outcome decided at ``now_dt`` (the caller's one clock reading, taken under the front-desk lock,
        which the caller still holds). Returns whether the outcome owes the caller a text-back."""
        opened = self._transfers[case_id]
        case = dict(opened["case"], staff_behavior=behaviour)
        o = tr.resolve(case, whisper=opened["whisper"])
        now_us = instant_us(now_dt)
        data = {"case_id": case_id, "client_id": opened["client_id"], "path": o.path,
                "connect_to": o.connect_to, "seconds_to_outcome": min(o.seconds_to_outcome, tr.MAX_SECONDS),
                "reported_after_seconds": (now_us - _opened_us(opened)) / US, "whisper_played": o.whisper_played,
                "text_back_requested": o.text_back_requested,
                "notes": list(o.notes) + ([note] if note else []) + list(extra or []),
                "t": now_us / US, "t_us": now_us}
        self._append("transfer_outcome", case_id, data, at=epoch(now_dt))
        return o.text_back_requested

    def _fallback_textback(self, case_id: str, retry: bool = False) -> dict | None:
        """Ask for the fallback's text-back (idempotent on the transfer: ``xfer-<case_id>``). Never called with the
        front-desk lock held: the text-back takes its own lock and the number's first. A failure raises and leaves
        the text-back owed, so the next tick tries it again. With ``retry`` (the tick, once the backoff is over) a
        text-back whose last attempt the provider failed is attempted again under the next attempt number.

        The retry decision (budget left? backoff over?) and the attempt are one step under the text-back's lock,
        which every attempt for this missed_call_id takes: the tick's owed list was read earlier and may be stale,
        so the record on file decides. Returns None when, on file, no attempt is due now (the budget is spent or the
        backoff after the latest failure has not run out)."""
        mcid = transfer_textback_id(case_id)
        with self.fd.textback_lock(mcid):
            with self.fd._lock:
                opened = self._transfers.get(case_id)
                if opened is None:                            # nothing to text: never owed again
                    self._fallback_due.discard(case_id)
                    self._fallback_retry_at.pop(case_id, None)
                    raise FrontDeskError(404, "FD_TRANSFER_NOT_FOUND")
                cfg = self._routing.get(opened["client_id"])
                held = self.fd._textbacks.get(mcid)
                failures = self._fallback_failures.get(case_id, 0)
                due_at = self._fallback_retry_at.get(case_id)
                now_s = epoch(self.fd.clock.now())
            body = dict(opened["caller"], client_id=opened["client_id"], missed_call_id=mcid, transfer_case_id=case_id)
            try:
                # only this transfer's own failed attempt is retried here; a record another owner holds in the slot
                # (a legacy gateway send_failed has no owner key and no backoff) goes to textback_request, which
                # answers 409 and so settles the case once, as for any other foreign record (contract section 6)
                if (retry and held is not None and held["action"] == "send_failed"
                        and held.get("transfer_case_id") == case_id):
                    if failures >= FALLBACK_MAX_SENDS or due_at is None or now_s < due_at:
                        return None
                    return self.fd.textback_retry(body, cfg, held["attempt"] + 1)
                return self.fd.textback_request(body, cfg)
            except FrontDeskError as exc:
                if exc.status == 409 and self._settle(case_id, opened["client_id"], exc.code):
                    raise FallbackSettled(exc.status, exc.code) from None
                raise

    def _settle(self, case_id: str, client_id: str, code: str) -> bool:
        """Write the case's ``fallback_settled`` record (the 409 can never change); False when it cannot be written
        (the case then stays owed and the next tick tries again)."""
        try:
            self._append("fallback_settled", case_id, {"case_id": case_id, "client_id": client_id, "reason": code,
                                                      "t": epoch(self.fd.clock.now())})
        except FrontDeskError:
            return False
        return True

    def _view(self, case_id: str, duplicate: bool, text_back_error: Optional[str] = None) -> dict:
        with self.fd._lock:
            d, o = self._transfers[case_id], self._outcomes.get(case_id)
        with self.fd._lock:
            tb = self.fd._textbacks.get(transfer_textback_id(case_id))
        if tb is not None and tb.get("transfer_case_id") != case_id:
            tb = None                                         # not this transfer's record: never shown as its own
        view = {"case_id": case_id, "duplicate": duplicate, "ring": d["ring"], "timeout_seconds": d["timeout_seconds"],
                "deadline_t": d["deadline_t"], "plan_reason": d["reason"], "whisper": d["whisper"],
                "status": "ringing" if o is None else o["path"], "connect_to": o["connect_to"] if o else None,
                "seconds_to_outcome": o["seconds_to_outcome"] if o else None, "notes": o["notes"] if o else [],
                "text_back": self.fd._public_textback(tb) if tb else None}
        with self.fd._lock:
            settled = self._settled.get(case_id)
        if settled is not None:
            view["text_back_settled"] = settled["reason"]
        if text_back_error is not None:
            view["text_back_error"] = text_back_error
        return view

    # ------------------------------------------------------------------ recording disclosure
    def recording_disclosure(self, actor: str, call_id: str, body: dict) -> dict:
        """The gateway reports that the recording disclosure was played in full on this call."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        client = self.fd._client(body["client_id"])
        played = epoch(body["played_at"])
        if played > epoch(self.fd.clock.now()):
            raise FrontDeskError(422, "FD_DISCLOSURE_IN_FUTURE")
        data = {"call_id": call_id, "client_id": client, "played_t": played, "language": body["language"]}
        out = self._append("recording_disclosure", call_id, data)
        return {"call_id": call_id, "duplicate": out.duplicate}

    def recording_start(self, actor: str, call_id: str, body: dict) -> dict:
        """May recording start on this call now? Recorded either way. Unknown disclosure state: do not record."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        client = self.fd._client(body["client_id"])
        now = epoch(self.fd.clock.now())
        reason = None
        if self.fd.closed:
            reason = "store_closed"
        else:
            with self.fd._lock:
                d = self._disclosures.get(call_id)
            if d is None:
                reason = "disclosure_not_recorded"
            elif d["client_id"] != client:
                reason = "disclosure_for_another_client"
            elif d["played_t"] > now:
                reason = "disclosure_after_start"
        data = {"call_id": call_id, "client_id": client, "record": reason is None, "reason": reason, "t": now}
        try:
            out = self.fd._append("recording_start", f"{call_id}#{body['request_id']}", data)
            data = out.record["data"]
        except (StoreClosed, IdConflict):
            data = dict(data, record=False, reason=data["reason"] or "store_closed")
        return {"call_id": call_id, "record": data["record"], "reason": data["reason"]}
