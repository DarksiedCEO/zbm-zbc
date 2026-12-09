"""
The front desk's call side (Lane F, RR-F1b): each client's routing (business hours, on-call list, numbers), the
warm transfer (RR-F4) driven against the clock, and the recording-disclosure gate. Everything is recorded in the
front-desk log through ``FrontDesk`` (one source of truth); nothing is dialled or recorded from here: the voice
gateway asks, and does what the answer says.

Rules (fail closed):
- Hours and the on-call list are read from the client's routing record and the clock, never from the request.
  No routing record, an unreadable zone, outside hours or nobody on call: straight to the fallback.
- A transfer is opened with a deadline (ring timeout, at most 30 s). The gateway reports what happened; if it does
  not by the deadline, ``transfer_tick`` ends the transfer in the fallback. Every fallback takes a message (the
  gateway's voicemail) and asks for the text-back, which reads consent from the log at send time (never a copy).
- A reported outcome is final; a second report, or a report after the tick ended the transfer, returns the outcome
  on file (idempotent).
- Recording: ``recording_start`` allows recording only when this call has a recorded, completed disclosure for the
  same client, played no later than now. Anything else (no disclosure, another client's, a closed log, an unreadable
  request): do not record. The disclosure wording belongs to the RR-F1 voice brain (counsel review open for
  Andre); none is written here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import channels
import transfer_router as tr
from frontdesk import FrontDesk, FrontDeskError, epoch
from frontdesk_store import IdConflict, StoreClosed

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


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
        self._disclosures: dict[str, dict] = {}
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
        elif kind == "transfer_outcome":
            self._outcomes[d["case_id"]] = d
        elif kind == "recording_disclosure":
            self._disclosures[d["call_id"]] = d

    def _append(self, kind: str, rid: str, data: dict):
        try:
            return self.fd._append(kind, rid, data)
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

    def _now_rules(self, cfg: dict) -> tuple[bool, list[str]]:
        """(inside business hours, staff on call now in roster order) from the record and the clock."""
        z = channels.zone(cfg["time_zone"])
        if z is None:
            return False, []
        local = self.fd.clock.now().astimezone(z)
        day = WEEKDAYS[local.weekday()]
        in_hours = _inside(cfg["business_hours"].get(day, []), local)
        on_call = [s["staff_id"] for s in cfg["on_call"]
                   if day in s["days"] and _inside([[s["start"], s["end"]]], local)]
        return in_hours, on_call

    # ------------------------------------------------------------------ RR-F4 warm transfer
    def transfer_start(self, actor: str, body: dict) -> dict:
        """Open a transfer: who to ring now, for how long, the whisper line, and the deadline. Idempotent on case_id.
        Nobody to ring ends at once in the fallback."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        case_id = body["case_id"]
        with self.fd._lock:
            held = self._transfers.get(case_id)
        if held is not None:
            return self._view(case_id, duplicate=True)
        client = self.fd._client(body["client_id"])
        cfg = self.config(client)
        in_hours, on_call = self._now_rules(cfg) if cfg else (False, [])
        case = {"case_id": case_id, "in_business_hours": in_hours, "on_call_order": on_call,
                "ring_timeout_seconds": cfg["ring_timeout_seconds"] if cfg else tr.MAX_SECONDS,
                "urgent": body.get("urgent") is True}
        p = tr.plan(case)
        now = epoch(self.fd.clock.now())
        caller = {k: body.get(k) for k in ("caller_id", "line_type", "recipient_time_zone", "recipient_state",
                                           "spanish")}
        data = {"case_id": case_id, "client_id": client, "case": case, "ring": list(p.ring),
                "timeout_seconds": p.timeout_seconds, "reason": p.reason if cfg else "no_routing_config",
                "opened_t": now, "deadline_t": now + p.timeout_seconds, "caller": caller,
                "whisper": tr.whisper_line(None, body.get("need"), urgent=body.get("urgent") is True)}
        self._append("transfer_open", case_id, data)
        if not p.ring:
            self._finish(case_id, {}, note=data["reason"])
        return self._view(case_id, duplicate=False)

    def transfer_result(self, actor: str, case_id: str, body: dict) -> dict:
        """The gateway reports what each rung person did; the router turns it into the outcome (final)."""
        if actor != "voice_gateway":
            raise FrontDeskError(403, "FD_CALLER_NOT_ALLOWED")
        with self.fd._lock:
            opened, done = self._transfers.get(case_id), self._outcomes.get(case_id)
        if opened is None:
            raise FrontDeskError(404, "FD_TRANSFER_NOT_FOUND")
        if done is not None:
            return self._view(case_id, duplicate=True)
        behaviour = body.get("behaviour") or {}
        if epoch(self.fd.clock.now()) > opened["deadline_t"]:
            # past the deadline the caller is owed the fallback: a late answer is logged, never turned into a
            # connection (finding F-06)
            late = sorted(k for k, v in behaviour.items() if v == tr.ANSWERS)
            self._finish(case_id, {}, note="outcome_reported_after_deadline",
                         extra=[f"answered_after_deadline:{k}" for k in late])
        else:
            self._finish(case_id, behaviour, note=None)
        return self._view(case_id, duplicate=False)

    def transfer_tick(self) -> dict:
        """End every open transfer whose deadline has passed without a report: the fallback, never a drop."""
        now = epoch(self.fd.clock.now())
        with self.fd._lock:
            late = [c for c, d in self._transfers.items() if c not in self._outcomes and d["deadline_t"] <= now]
        for case_id in late:
            self._finish(case_id, {}, note="outcome_not_reported_by_deadline")
        return {"ended": len(late), "case_ids": late}

    def _finish(self, case_id: str, behaviour: dict, note: Optional[str], extra: Optional[list] = None) -> None:
        with self.fd._lock:
            opened = self._transfers[case_id]
            if case_id in self._outcomes:
                return
            case = dict(opened["case"], staff_behavior=behaviour)
            o = tr.resolve(case, whisper=opened["whisper"])
            now = epoch(self.fd.clock.now())
            data = {"case_id": case_id, "client_id": opened["client_id"], "path": o.path,
                    "connect_to": o.connect_to, "seconds_to_outcome": min(o.seconds_to_outcome, tr.MAX_SECONDS),
                    "reported_after_seconds": now - opened["opened_t"], "whisper_played": o.whisper_played,
                    "text_back_requested": o.text_back_requested,
                    "notes": list(o.notes) + ([note] if note else []) + list(extra or []), "t": now}
            self._append("transfer_outcome", case_id, data)
        if o.text_back_requested:
            body = dict(opened["caller"], client_id=opened["client_id"], missed_call_id=f"xfer-{case_id}")
            self.fd.textback_request(body, self.config(opened["client_id"]))

    def _view(self, case_id: str, duplicate: bool) -> dict:
        with self.fd._lock:
            d, o = self._transfers[case_id], self._outcomes.get(case_id)
        with self.fd._lock:
            tb = self.fd._textbacks.get(f"xfer-{case_id}")
        return {"case_id": case_id, "duplicate": duplicate, "ring": d["ring"], "timeout_seconds": d["timeout_seconds"],
                "deadline_t": d["deadline_t"], "plan_reason": d["reason"], "whisper": d["whisper"],
                "status": "ringing" if o is None else o["path"], "connect_to": o["connect_to"] if o else None,
                "seconds_to_outcome": o["seconds_to_outcome"] if o else None, "notes": o["notes"] if o else [],
                "text_back": self.fd._public_textback(tb) if tb else None}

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
