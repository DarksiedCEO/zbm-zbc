# Wiring map, Lane E (front desk, voice side: RR-F1b)

Branch `claude/rr-frontdesk-voice-1-20261208` (builder eng-frontdesk-voice-1). Dec 8 2026.

## Entrypoint -> modules -> storage -> next department

```
serve.py (uvicorn launcher, 127.0.0.1:8460)
  -> api._wrap -> api.InputLimits (body cap 128 KiB; the voice route 7,877,888 bytes with the service bearer token;
     JSON only; depth / member limits on the decoded text) -> api.NoStore -> api.create_app
     POST /svc/v1/calls/voice-decision            Bearer service token + X-SVC-Caller-Token = voice_gateway only
       InputLimits, voice route with the bearer token: a body over the cap or with a hostile JSON shape is not read;
       the route gets only its SHA-256 -> api.unread_voice_request {keyed request_id, unreadable} (rt-gremlin r2)
       api.voice_body: not JSON / no call object / no valid request_id -> 422 (strict checks); any other invalid
       body (forbidden key in any spelling, bad brand, transcript not an object, bad byte), or any exception after
       the bearer check -> {request_id, brand, unreadable} only
       models.VoiceDecisionIn (strict: request_id, brand, call, transcript)
  -> service.SupportService.voice_decision         idempotent on (voice_gateway, voice_decision, <brand>:voice, request_id)
  -> service._decided_voice: voice_pipeline.decide (pure) + effects; any exception but a service error (503) ->
     VOICE_UNREADABLE_CALL page, no content
  -> voice_pipeline.decide (pure)
       -> voice_brain.handle_call(call)            the call's decision: intent, route, alerts (emergency / possible_emergency)
       -> transcript caller turns == call turns    else ValueError -> VOICE_UNREADABLE_CALL page, no content (LE-4)
       -> call_summarizer.summarize(transcript)    the owner's summary: need, urgency, CHECK NOW, next action
       -> alert codes: VOICE_EMERGENCY | VOICE_POSSIBLE_EMERGENCY | VOICE_UNREADABLE_CALL (an unreadable caller
          turn, rt-gremlin R1) | VOICE_CHECK_NOW (+ ESCALATION_COMPLAINT)
       (both read frontdesk_lexicon: greetings, hesitations, apostrophes, 911 spellings, negations, closers, and
        cue words through the one function frontdesk_lexicon.cue_fold)
  -> storage (service._commit, fail closed at each step)
       body store: the summary text (by sha256; the log and ledger hold the hash only)
       ledger (ledger-rust contract): typed events (contact_new, ticket_new, call_new, alert_raised) + log anchor
       record log: contact_new / ticket_new / call_new{voice: route, intent, alerts, need, urgency,
                   possible_emergency; text_sha256} / ticket_status (queue andre) / alert_new
  -> next department: Andre (the owner), via service.dispatch_side_effects -> ports.alerts.send(Alert(id, code,
     subject)); subject = the phone ticket id (or the call id when the caller ID is blocked). The ticket sits in
     Andre's queue (GET /svc/v1/tickets/{id}); the alert list is GET /svc/v1/alerts.
```

## What is live and what is not

- No voice provider and no alert provider are configured in production (README: setting one refuses start), so in
  production the alert is RECORDED and listed with `delivery: not_wired`; nothing is sent. Tests wire a recording
  alert port (`tests/test_f1b_wiring.py`).
- No voice gateway exists yet. The route takes a FINISHED call (all caller turns, and the transcript with both
  speakers); it does not drive a live call turn by turn.
- The response carries ids and codes only (no name, number or spoken line).

## Tests from the real entrypoint

`services/service-py/tests/test_f1b_wiring.py` (builder): the ASGI app through `api._wrap`, as `serve.py` runs it,
over the in-process harness with the fake ledger. Covers: a cue pages Andre through the alert port; a hedge pages and a
closer does not; the summary's CHECK NOW still reaches Andre when the brain lets the call go on; a safe call raises
nothing; a blocked caller ID pages with the call as subject; no name/number/line in the response, ledger or alert;
idempotency and a reused request id (409); only `voice_gateway` may post; a transcript that disagrees with the call is
refused and records nothing; the summary text in the body store; a restart replays the decision.
