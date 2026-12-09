# RR-F1b Lane F (front desk, consent side): what main meets and what it does not

Written by eng-frontdesk-consent-1 on 2026-12-08 against base commit 87e98a58, before any change on this branch.
Scope: `services/service-py/src/consent_keeper.py` (RR-F5), `textback.py` (RR-F2), `transfer_router.py` (RR-F4), the
recording disclosure, and opt-out sync. This is a builder's reading, not a certification: the tester
(eng-frontdesk-consent-2) grades independently.

## Evidence runs (base commit, this container)

| Command (from `services/service-py`) | Exit | Result |
|---|---|---|
| `PYTHONPATH=src:tests python3 -m pytest -q -p no:cacheprovider tests/test_consent_keeper.py tests/test_textback.py tests/test_transfer_router.py tests/test_consent_sms.py` | 0 | 717 passed in 5.59 s |
| full suite, `flock /tmp/zbm-suite.lock nice -n 10 env PYTHONPATH=src:tests python3 -m pytest -q -p no:cacheprovider tests` | 0 | 3501 passed in 122.21 s |
| F5 pool probe (`poolgen.frontdesk_sets.generate_f5`, seeds dev-a and f5-cert-1) | 0 | 10,001 events per seed (3,333 opt-in, 2,500 inbound SMS, 3,612 sends, 278 reassigned, 278 carrier opt-outs); one `ConsentKeeper.replay` of the whole pool takes about 0.3 s |
| STOP-variant probe on `consent_keeper.opt_out_reading` | 0 | STOP, stop, " Stop ", STOP ALL, stop all, UNSUBSCRIBE, CANCEL, cancel all, END, End., END ALL, QUIT, "QUIT ", ALTO, alto, baja, fullwidth STOP, S+zero-width-space+TOP, STOP+no-break space, "S T O P", math-bold STOP, superscript stop, sToP, stop+tab+all, "STOP ALL MESSAGES": all `opted_out`. HELP/help/INFO: `None` (changes nothing). START/unstop: `None` (never restores). "arrêt"/"ARRET": `unrecognised_reply` (blocks until a person reviews) |
| text-back probe (`TextBackGate`, `decide`) | 0 | see "RR-F2" below: a second gate (a restart) texts the same `missed_call_id` again; the same gate texts the same `missed_call_id` again 6 minutes later; a Florida caller at 20:30 local and a Texas caller at 10:00 on a Sunday both get `send_now` |
| router probe (`transfer_router.plan`) | 0 | `in_business_hours: True` and `on_call_order: ["a"]` are taken as given: the router never checks hours or the on-call list itself |

The shared-pool certification tests inside those 717 pass: F5 on five seeds (every send decision matches the key; the
only relabelling is the disclosed STOP-typo reason), F2 on its seeds, F4 on six seeds (200 cases each, 0 wrong).

## Wiring on main

`grep -n "import" src/*.py` shows that `consent_keeper`, `textback` and `transfer_router` are imported only by
`caller_brief.py`, `review_queue.py`, `booking_writeback.py` (helpers) and `textback.py` (number reading). No route,
job or scheduler in `api.py` / `service.py` calls them. The README says the same ("Not wired to any route or
provider"). So every bar below that speaks of sends, restarts, timings or "the service" is unmet by construction on
main: the modules are pure functions over records handed to them.

## Bar by bar

### RR-F5 consent / STOP keeper

| Bar | Main | Evidence / gap |
|---|---|---|
| STOP/HELP and common variants honoured | MET in the classifier | probe above; pool episodes `stop_then_send`, `spanish_alto_then_send`, `typo_stop_then_send`, `help_then_send` all graded. HELP is read correctly as "not an opt-out", but nothing answers a HELP (no HELP reply exists anywhere). The HELP reply's wording is a counsel item for Andre; not written here |
| 0 sends to opted-out numbers across a 10,000-event replay | MET for one in-memory replay of the pool in file order | `test_certification_on_the_shared_f5_pool`. Not measured through any store, restart, duplicate delivery or concurrency, because none exists |
| 100% of sends pass a consent check | NOT MET | the keeper decides `send_attempt` records it is handed; nothing forces a send to go through it. No send path exists for the front desk |
| an opt-out takes effect within 5 s | NOT MET (not measurable) | no live store: `replay` rebuilds everything from a list each call; there is no "received at" to "enforced at" path |
| never lose an opt-out: restart | NOT MET | the keeper holds state only in memory (`self._records`, reset on every replay); there is no durable record of an opt-out |
| never lose an opt-out: duplicate events | PARTIAL | a duplicate `send_id` refuses the whole replay (fail closed); duplicate state events are harmless in a replay, but there is no event id, so no idempotent ingestion |
| never lose an opt-out: out-of-order events | MET inside one replay | events are sorted by `t`, state before sends in one instant (the race episode). Who assigns `t` is undefined: a future-dated opt-in handed in by a caller would outrank every STOP |
| never lose an opt-out: concurrent writes | NOT MET (not applicable on main) | no writer exists |

### RR-F2 missed-call text-back

| Bar | Main | Evidence / gap |
|---|---|---|
| never to opted-out numbers | PARTIAL | `decide(opted_out=...)` asks a callable at decision time; without one it trusts the record's own `number_opted_out` flag (a cached copy). Nothing supplies the callable |
| never marketing | MET | one of four fixed informational wordings (`message`), class always `informational` |
| landline / blocked caller id / repeat callers | PARTIAL | landline, blocked and unreadable caller ids: no text. Repeat within 5 min: `TextBackGate` remembers in memory only, so a restart forgets it, and the same `missed_call_id` delivered twice more than 5 minutes apart texts twice (probe). No idempotency on `missed_call_id` |
| quiet hours: federal | MET | 08:00-21:00 recipient-local, with the 30 s deadline inside the window on the clock path |
| quiet hours: state table | NOT MET | no state table exists (probe: Florida 20:30 and Texas Sunday 10:00 both `send_now`) |
| text within 60 s, p95 <= 30 s in simulation | NOT MET (not measured) | `deadline_seconds=30` is a label on the decision; nothing sends, so nothing is timed |

### RR-F4 warm-transfer router

| Bar | Main | Evidence / gap |
|---|---|---|
| connects or falls back within 30 s, 100% | MET as a pure function | `resolve` never raises an `Exception`, caps the ring at 30 s, every path is connected or a fallback; F4 pool 200/200 on six seeds |
| never dropped without a fallback | PARTIAL | true of `resolve`'s output; but nothing drives a live transfer, so a transfer whose outcome never arrives (gateway lost, crash) has no timer that forces the fallback |
| right person on >= 98% of fixture rules | MET | F4 pool: 0 wrong of 200 per seed on six seeds (100%), plus the "twins" test (never outside hours, never off-call) |
| checks on-call list and hours | NOT MET | `plan` trusts `in_business_hours` and `on_call_order` from the case record (probe); no client schedule, no clock |
| fallback text-back honours consent | NOT MET | `text_back_requested=True` is a flag; nothing hands it to RR-F2 or the consent keeper |

### Recording disclosure

| Bar | Main | Evidence / gap |
|---|---|---|
| every recorded call plays the disclosure before recording starts | NOT MET | `voice_brain.py` puts `recording_notice` in the text track's opening line (`_line("recording_notice")`), but there is no recording control at all: nothing says when recording starts or refuses it |
| unknown disclosure state: do not record | NOT MET | as above |

### Opt-out sync

| Bar | Main | Evidence / gap |
|---|---|---|
| one source of truth; text-back and router read it at send time | NOT MET | there is no store; the text-back reads a flag on the record or a callable nobody supplies; the router never reads consent |

Note: `service.py` keeps its own consent registry for ZBM/ZBC's OWN contacts (brand numbers, `POST /svc/v1/inbound/sms`
revokes on a bare STOP). That registry is keyed by brand and contact, not by (client business, number), and is a
different population (our clients, not our clients' callers). Whether the two should ever merge is a question for
Andre (recorded in `/home/claude/briefs/frontdesk-consent-questions.md`); this lane does not touch it.

## Priority order for this branch (from the brief)

1. Opt-out never lost: a durable, append-only, hash-chained front-desk consent log in `SVC_DATA_DIR`, idempotent on
   event id, fsynced before acknowledging, verified on start; a store that cannot be read closes (every send blocked).
2. No send without a consent check: one send path that checks the log under the same lock as the writes, records
   the decision, and only then calls the (non-production) sender.
3. Recording disclosure gate: recording may start only after a recorded disclosure for that call; unknown = no.
4. Transfer fallback: a transfer is opened with a 30 s deadline; a tick forces the fallback on any transfer whose
   outcome did not arrive; every fallback goes to the text-back path (consent read at send time).
5. Quiet hours: a state table as data, with a source note per state, every entry marked UNVERIFIED until counsel
   checks it; an unknown state gets the strictest composite.
6. Timings: a seeded 10,000-event replay harness through the store (restart, duplicates, out-of-order, concurrency)
   and a simulated missed-call run that times intake to (fake) send.
