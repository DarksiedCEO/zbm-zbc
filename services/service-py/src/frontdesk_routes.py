"""
HTTP routes for the front desk's consent side (Lane F, RR-F1b), installed by api.create_app on the service's own
app: the same bearer token, the same per-caller tokens (deny by default), the same body limits. Every route with a
side effect names who may call it and is idempotent on a natural id (event_id, missed_call_id, case_id, call_id
plus request_id, client routing plus request_id).

| Route | Caller | Purpose |
|---|---|---|
| POST /svc/v1/frontdesk/consent/events | per kind (EVENT_CALLERS) | opt-in, inbound text, opt-out, review |
| GET /svc/v1/frontdesk/consent/state | dashboard, compliance_38 | a number's state and unread replies |
| POST /svc/v1/frontdesk/missed-calls | voice_gateway | RR-F2: decide and send the text-back |
| POST /svc/v1/frontdesk/jobs/textback-tick | scheduler | retry deferred text-backs that are due |
| PUT /svc/v1/frontdesk/clients/{client_id}/routing | dashboard + Andre's token | hours, on-call list, numbers |
| POST /svc/v1/frontdesk/transfers | voice_gateway | RR-F4: open a warm transfer |
| POST /svc/v1/frontdesk/transfers/{case_id}/result | voice_gateway | what each rung person did |
| POST /svc/v1/frontdesk/jobs/transfer-tick | scheduler | end unreported transfers in the fallback |
| POST /svc/v1/frontdesk/calls/{call_id}/recording/disclosure | voice_gateway | the disclosure was played |
| POST /svc/v1/frontdesk/calls/{call_id}/recording/start | voice_gateway | may recording start now |
| GET /svc/v1/frontdesk/status | dashboard | counts and whether the log is open |

Consent events are parsed leniently (unknown fields dropped, no forbidden-key scan), as the service's inbound SMS
route is: a gateway field must never get an opt-out refused.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Callable, Literal, Optional

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError, model_validator

import models as m
from clock import parse_iso
from frontdesk import MAX_TEXT_CHARS, FrontDesk, FrontDeskError
from frontdesk_calls import CallDesk

ClientId = Annotated[StrictStr, Field(min_length=1, max_length=128)]
RawNumber = Annotated[StrictStr, Field(min_length=1, max_length=64)]
HHMM = Annotated[StrictStr, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
State = Annotated[StrictStr, Field(pattern=r"^[A-Z]{2}$")]
LineType = Literal["mobile", "voip", "landline", "unknown"]
_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class Lenient(BaseModel):
    """Unknown fields are dropped, types are strict."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


class ConsentEvent(Lenient):
    event_id: m.Id
    kind: Literal["opt_in", "inbound_sms", "carrier_opt_out", "number_reassigned", "staff_review"]
    client_id: ClientId
    number: RawNumber
    text: Optional[Annotated[StrictStr, Field(max_length=MAX_TEXT_CHARS)]] = None
    occurred_at: Optional[m.Timestamp] = None
    consent: Optional[Annotated[StrictStr, Field(max_length=40)]] = None
    source: Optional[Annotated[StrictStr, Field(max_length=40)]] = None
    reviewer: Optional[Annotated[StrictStr, Field(max_length=80)]] = None
    ruling: Optional[Literal["not_an_opt_out", "opt_out"]] = None
    seen: Optional[Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]] = None


class Caller(m.Strict):
    caller_id: Optional[RawNumber] = None
    line_type: LineType = "unknown"
    recipient_time_zone: Optional[m.Tz] = None
    recipient_state: Optional[State] = None
    spanish: StrictBool = False


class MissedCall(Caller):
    missed_call_id: m.Id
    client_id: ClientId
    occurred_at: m.Timestamp


class OnCall(m.Strict):
    staff_id: m.Id
    days: Annotated[list[m.Day], Field(min_length=1, max_length=7)]
    start: HHMM
    end: HHMM

    @model_validator(mode="after")
    def _order(self):
        if not self.start < self.end:
            raise ValueError("an on-call window must start before it ends (split one that crosses midnight)")
        return self


class Routing(m.Strict):
    request_id: m.Id
    time_zone: m.Tz
    business_hours: dict[m.Day, Annotated[list[Annotated[list[HHMM], Field(min_length=2, max_length=2)]],
                                          Field(max_length=6)]]
    on_call: Annotated[list[OnCall], Field(max_length=50)]
    ring_timeout_seconds: Annotated[StrictInt, Field(ge=1, le=30)]
    sms_from: m.Phone
    callback_number: m.Phone

    @model_validator(mode="after")
    def _windows(self):
        for windows in self.business_hours.values():
            if any(not w[0] < w[1] for w in windows):
                raise ValueError("a business-hours window must start before it ends")
        return self


class TransferOpen(Caller):
    case_id: m.Id
    client_id: ClientId
    need: Optional[Annotated[StrictStr, Field(max_length=40)]] = None
    urgent: StrictBool = False


class TransferResult(m.Strict):
    request_id: m.Id
    behaviour: Annotated[dict[m.Id, Literal["answers", "answers_after_caller_hung_up", "no_answer", "declined",
                                            "busy"]], Field(max_length=50)]


class Disclosure(m.Strict):
    client_id: ClientId
    played_at: m.Timestamp
    language: Literal["en", "es"]
    completed: Literal[True]


class StartRecordingBody(m.Strict):
    request_id: m.Id
    client_id: ClientId


def _validated(model: type[BaseModel], payload: Any) -> dict:
    try:
        return model.model_validate(payload if isinstance(payload, dict) else {}).model_dump()
    except ValidationError as exc:
        raise RequestValidationError([{**e, "loc": ("body", *e.get("loc", ()))}
                                      for e in exc.errors(include_url=False, include_input=False)]) from None


def _path_id(value: str) -> str:
    if not _ID.fullmatch(value):
        raise FrontDeskError(422, "FD_ID_UNREADABLE")
    return value


def install(app: FastAPI, fd: FrontDesk, desk: CallDesk, auth: list, caller: Callable, andre: Callable,
            strict_body: Callable) -> None:
    """Add the front-desk routes to the service's app."""

    @app.exception_handler(FrontDeskError)
    def _fd_error(_: Request, exc: FrontDeskError):
        return JSONResponse(status_code=exc.status, content={"detail": exc.code})

    base = "/svc/v1/frontdesk"
    any_event_caller = caller("sms_gateway", "hub", "onboarding", "compliance_38", "dashboard")

    @app.post(base + "/consent/events", dependencies=auth, status_code=201)
    def consent_event(payload: Any = Body(default=None), who: str = Depends(any_event_caller)) -> dict:
        body = _validated(ConsentEvent, payload)
        if body.get("occurred_at") is not None:
            body["occurred_at"] = parse_iso(body["occurred_at"])
        return fd.record_event(who, body)

    @app.get(base + "/consent/state", dependencies=auth)
    def consent_state(client_id: str = Query(max_length=128), number: str = Query(max_length=64),
                      who: str = Depends(caller("dashboard", "compliance_38"))) -> dict:
        return fd.consent_view(client_id, number)

    @app.post(base + "/missed-calls", dependencies=auth, status_code=201)
    def missed_call(req: dict = Depends(strict_body(MissedCall)), who: str = Depends(caller("voice_gateway"))):
        cfg = desk.config(fd._client(req["client_id"]))
        return fd.missed_call(who, req, cfg)

    @app.post(base + "/jobs/textback-tick", dependencies=auth)
    def textback_tick(req: dict = Depends(strict_body(m.RequestOnly)), who: str = Depends(caller("scheduler"))):
        return fd.textback_tick(desk.config)

    @app.put(base + "/clients/{client_id}/routing", dependencies=auth)
    def routing(client_id: str, req: dict = Depends(strict_body(Routing)), who: str = Depends(andre)) -> dict:
        return desk.set_routing(client_id, req)

    @app.post(base + "/transfers", dependencies=auth, status_code=201)
    def transfer_open(req: dict = Depends(strict_body(TransferOpen)), who: str = Depends(caller("voice_gateway"))):
        return desk.transfer_start(who, req)

    @app.post(base + "/transfers/{case_id}/result", dependencies=auth)
    def transfer_result(case_id: str, req: dict = Depends(strict_body(TransferResult)),
                        who: str = Depends(caller("voice_gateway"))) -> dict:
        return desk.transfer_result(who, _path_id(case_id), req)

    @app.post(base + "/jobs/transfer-tick", dependencies=auth)
    def transfer_tick(req: dict = Depends(strict_body(m.RequestOnly)), who: str = Depends(caller("scheduler"))):
        return desk.transfer_tick()

    @app.post(base + "/calls/{call_id}/recording/disclosure", dependencies=auth, status_code=201)
    def disclosure(call_id: str, req: dict = Depends(strict_body(Disclosure)),
                   who: str = Depends(caller("voice_gateway"))) -> dict:
        body = dict(req, played_at=parse_iso(req["played_at"]))
        return desk.recording_disclosure(who, _path_id(call_id), body)

    @app.post(base + "/calls/{call_id}/recording/start", dependencies=auth)
    def recording_start(call_id: str, req: dict = Depends(strict_body(StartRecordingBody)),
                        who: str = Depends(caller("voice_gateway"))) -> dict:
        return desk.recording_start(who, _path_id(call_id), req)

    @app.get(base + "/status", dependencies=auth)
    def status(who: str = Depends(caller("dashboard"))) -> dict:
        return fd.status()
