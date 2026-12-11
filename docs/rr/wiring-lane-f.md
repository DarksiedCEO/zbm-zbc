# Wiring map: Lane F, the front desk's consent side (RR-F1b)

Builder: eng-frontdesk-consent-1, branch `claude/rr-frontdesk-consent-1-20261208`. Not certified; the tester
(eng-frontdesk-consent-2) grades it. Nothing here is live: no telephony, SMS or voice provider is chosen, so the
SMS port is `NotWiredSender` in production (result `not_wired`, nothing leaves) and the non-production file outbox
(`nonprod_sender.py`, `SVC_SMS_PROVIDER=nonprod_file` with `SVC_NON_PRODUCTION=1`) in the live-run harness.

## Entrypoint

`services/service-py/src/api.py` `main()` -> `build()` -> `create_app(svc, settings)` -> `install_frontdesk(...)`:
one `FrontDesk` + `CallDesk` per `SupportService` instance, over `SVC_DATA_DIR/frontdesk/` (in memory only when
`SVC_NON_PRODUCTION=1` has no data directory), sending through `svc.ports.senders["sms"]`. Same bearer token,
per-caller tokens (deny by default), body limits and Andre gate as every other route. The service's data-directory
flock makes one process the only writer.

## Routes -> modules -> storage -> next

| Route (caller) | Modules | Storage (records in `frontdesk_log.jsonl`) | Next |
|---|---|---|---|
| `POST /svc/v1/frontdesk/consent/events` (opt_in: hub, onboarding; inbound_sms: sms_gateway; carrier_opt_out, number_reassigned: sms_gateway, compliance_38; staff_review: dashboard) | `frontdesk_routes` -> `FrontDesk.record_event` -> `consent_keeper` (`_validate`, `opt_out_reading`, replay for the state) | `consent` (or `quarantine` for an unreadable number, hashes only) | the response says `help_reply_due` (HELP reply wording: counsel, not sent); every later send reads this record |
| `GET /svc/v1/frontdesk/consent/state` (dashboard, compliance_38) | `FrontDesk.consent_view` | read only | the reviewer's `staff_review` (needs `seen` = `consent_keeper.seen_digest` of the unread replies) |
| `POST /svc/v1/frontdesk/missed-calls` (voice_gateway) | `FrontDesk.missed_call` -> `textback.decide` (consent asked through `FrontDesk.blocked` at that moment) -> `frontdesk_quiet_hours.check` (federal + state table) -> `FrontDesk.send` | `textback`, `send_decision`, `send_dispatch`, `send_result` | SMS port: `send_once(msg, idempotency_key="tb-<missed_call_id>", fence)` when the adapter has it, else `send(msg)` fenced by the front desk; a deferral waits for the tick |
| `POST /svc/v1/frontdesk/jobs/textback-tick` (scheduler) | `FrontDesk.textback_tick` -> the same path, everything read again | `textback` (next attempt) | SMS port |
| `PUT /svc/v1/frontdesk/clients/{client_id}/routing` (dashboard + Andre token) | `CallDesk.set_routing` | `routing` | transfers and text-backs read the latest |
| `POST /svc/v1/frontdesk/transfers` (voice_gateway) | `CallDesk.transfer_start` -> hours and on-call from routing + clock -> `transfer_router.plan`, `whisper_line` | `transfer_open` (deadline <= 30 s) | the gateway rings `ring` for `timeout_seconds`; nobody to ring -> fallback at once |
| `POST /svc/v1/frontdesk/transfers/{case_id}/result` (voice_gateway) | `CallDesk.transfer_result` -> `transfer_router.resolve` | `transfer_outcome` | fallback -> `FrontDesk.textback_request` (`xfer-<case_id>`), consent read at send time |
| `POST /svc/v1/frontdesk/jobs/transfer-tick` (scheduler) | `CallDesk.transfer_tick` | `transfer_outcome` (`outcome_not_reported_by_deadline`), `fallback_settled` (a 409 that can never change; listed once in the tick's `settled`) | fallback text-back as above (key `tb-xfer-<case_id>` for every attempt) |
| `POST /svc/v1/frontdesk/calls/{call_id}/recording/disclosure` (voice_gateway) | `CallDesk.recording_disclosure` | `recording_disclosure` | - |
| `POST /svc/v1/frontdesk/calls/{call_id}/recording/start` (voice_gateway) | `CallDesk.recording_start` | `recording_start` (every answer) | the gateway records only on `record: true` |
| `GET /svc/v1/frontdesk/status` (dashboard) | `FrontDesk.status` | read only (counts, incl. `fallbacks_settled`) | - |

## The one source of truth

`frontdesk_store.FrontDeskLog`: append-only, hash-chained, fsynced before acknowledging, high-water mark after every
append, torn last line set aside at start, any other damage (edit, reorder, truncation, deletion) closes it. A
closed log blocks every send, refuses every event (503, the gateway keeps it) and never allows recording. The text-
back and the transfer fallback never hold a copy of consent: every send goes through `FrontDesk.send`, which takes
the number's lock (the same lock a consent write takes), replays that number's history from the log plus the send
attempt through `consent_keeper.ConsentKeeper`, writes the decision, then (again under that lock, no network) runs
the final check and writes `send_dispatch`, and only then calls the sender with the idempotency key and a fence that
answers False once a STOP is on file. The whole send contract (threat model, every path, every interleaving of
STOP / HELP / tick / crash, the window that remains, the SMS adapter's requirements) is
`docs/rr/contracts/frontdesk-send.md`; `tests/test_frontdesk_lane_f_send_contract.py` checks it row by row.

## Not wired (open)

- No real SMS adapter exists. Whoever wires one must meet `docs/rr/contracts/frontdesk-send.md` section 7
  (`send_once`, the fence as the last step, deduplication on `idempotency_key`, its own deadline under 10 s). The
  non-production file sender (`nonprod_sender.py`) implements `send_once`; its `send` is unchanged.

- `POST /svc/v1/calls` (ZBM/ZBC's own brand line, `service.py`) does not trigger a text-back: its body has no line
  type or zone. Question Q2 for Andre.
- The scheduler that calls the two ticks is not built here; the transfer backstop is only as prompt as the tick
  (run it every second; the gateway itself stops ringing at `deadline_t`).
- `/health` does not yet report the front-desk log (only `/svc/v1/frontdesk/status` does): touching service.py's
  health was left out of this lane.
- The HELP reply and the consent and disclosure wording await counsel (Andre).
- Next department: the Compliance (38) caller can read the consent state; nothing is pushed to it.
