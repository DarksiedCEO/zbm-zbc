# Contract: the front desk's send path (Lane F, consent / STOP / text-back / transfer fallback)

Owner: Lane F (`services/service-py/src/frontdesk.py`, `frontdesk_calls.py`). Counterparties: the SMS adapter behind
`ports.senders["sms"]` (none chosen yet: production is `NotWiredSender`; non-production is `nonprod_sender`), the
SMS gateway (STOP / HELP / carrier opt-outs in), the voice gateway (missed calls, transfers), the scheduler (ticks).
Round 6 (final), written before the code it describes. `tests/test_frontdesk_lane_f_send_contract.py` checks this
file: the interleaving matrix below is parsed by that test and must match the cases it runs, row for row.

Words used exactly:
- **On file**: a record is appended to the front-desk log (fsynced, high-water mark written) and indexed under the
  front-desk lock. A STOP is acknowledged (HTTP 201) only after it is on file.
- **Decision**: the `send_decision` record (allow / block), written under the number's lock.
- **Dispatch**: the `send_dispatch` record, written under the number's lock right after the final consent check
  passes. It marks the send in flight. No provider call is ever made for a send id without its dispatch on file.
- **Fence**: a callable the front desk hands to the adapter with each in-flight send. It answers, from the log as it
  stands at that instant, "may this message still be submitted?" It is False once a STOP (or any event that turns
  the decision to block) is on file for that number, once the log is closed, and once the send is no longer in flight
  (finished, or past the front desk's send deadline).
- **The provider call begins** when the fence last returns True (for a `send_once` adapter, inside the adapter, as its
  last step before submitting; for an adapter with only `send`, in the front desk, as the last statement before
  `send(msg)`).
- **Delivery**: the provider accepted the message for the person. At most one per idempotency key is the goal.

## 1. Threat model (consent / STOP)

Asset: a person's opt-out. The legal and trust failure is a text sent after they said STOP. Secondary assets: at most
one text-back per missed call or failed transfer, a STOP acknowledged fast whatever the provider is doing, and an
owed text-back that is eventually sent or visibly settled (never silently lost, never retried forever).

| Actor / fault | What it can do | Defence (where) |
|---|---|---|
| The person (STOP, HELP, ALTO...) via carrier -> SMS gateway | opt out at any instant, including mid-send | STOP is on file before it is acknowledged; every send reads consent at decision, again at the final check, and again at the fence (sections 3-4) |
| Carrier opt-out, number reassignment, staff opt-out ruling | same effect as STOP | same path (`SUPPRESSIVE`, keeper replay) |
| A stalled, slow or failing provider | hold a send for a long time; answer oddly | no number lock held across the call (STOP never waits); the front desk's own send deadline (`SEND_DEADLINE_SECONDS`); only an exact plain-str answer counts, anything else is `failed` |
| A provider that took the message, then the process died | resend after restart = double text | idempotency key on every call; a `send_once` adapter must deduplicate on it; a sender without `send_once` never has an unknown outcome resent |
| Crash / restart at any step | lose or repeat state | every step is a durable record before the next step begins; restart rebuilds from the log (section 5) |
| Overlapping ticks, gateway retries, transfer result + tick | decide one text-back twice | the text-back's own lock (per `missed_call_id`) plus the number's lock; the send id is used once; the fallback budget is checked under the text-back lock |
| Clock stepping back, caller-supplied times | date a send before a STOP, or a STOP before an opt-in received earlier | every receipt and send is stamped by the front desk, never earlier than the latest time on file for the number: every event's own time and its receipt time, opt-ins included (round 9) |
| Voice gateway ids in the transfers' space (`xfer-`) | steal or mask a transfer's text-back | refused 422 `FD_ID_RESERVED`; fallback records carry `transfer_case_id`; a slot held by another owner settles the case (409, section 6) instead of retrying forever |
| Direct send ids or keys in the text-back's space (`tb-`) | stand in for, or be deduplicated against, a missed caller's text-back (recorded sent, 0 deliveries) | `send` refuses 422 `FD_ID_RESERVED`; a repeated send id counts as a duplicate only for the same client and number (else `id_conflict`); a missed-call id re-delivered with another caller is refused 409 `FD_TEXTBACK_ID_TAKEN` and recorded (`textback_conflict`, by hash) |
| Hostile or unreadable input | crash a route, smuggle the owner key | strict route models; `missed_call` drops `transfer_case_id`; refusals are 4xx/503 with a code, never a 500 |

Out of scope, stated so nobody assumes it: a STOP the person has sent that has not yet reached this service (it is in
the carrier or the gateway) cannot be honoured by anything here; two service processes on one data directory (the
data-directory lock forbids it); a real adapter's network behaviour (none exists; section 7 is its requirement list).

## 2. Send paths

All three end in the same two functions, `FrontDesk._send_decide` and `FrontDesk._send_deliver`:

| Path | Entry | Send id | Idempotency key | Locks held across the provider call |
|---|---|---|---|---|
| **direct** | `FrontDesk.send(...)` (any department that texts a front-desk number) | the caller's `send_id` (used once, ever) | the `send_id` | none |
| **gateway text-back** | `POST /frontdesk/missed-calls` -> `missed_call` -> `textback_request` -> `_textback_attempt`; deferred ones by `textback_tick` | `tb-<missed_call_id>-<attempt>` | `tb-<missed_call_id>` (shared by every attempt) | that text-back's own lock (per `missed_call_id`; no STOP or other number takes it) |
| **transfer fallback** | `transfer_result` / `transfer_start` (nobody to ring) / `transfer_tick` -> `CallDesk._fallback_textback` -> `textback_request` or `textback_retry` | `tb-xfer-<case_id>-<attempt>` | `tb-xfer-<case_id>` | the fallback text-back's own lock |

The steps of one send, and the record that is on file after each:

| Step | What happens | Lock | On file after it |
|---|---|---|---|
| S0 | before the decision (text-back: pending / repeat / quiet-hours checks) | number | - |
| decide | keeper replays the number's history + this attempt; decision written | number | `send_decision` |
| S1 | between the decision and delivery (the number's lock is let go) | - | `send_decision` |
| final check + dispatch | if any consent event landed since the decision, decide again; if still allowed, write `send_dispatch` and register the send in flight; else `withdrawn` | number | `send_dispatch` (or `send_result: withdrawn`) |
| S2 | the adapter has the message; it has not yet called the fence | - | `send_dispatch` |
| fence | the adapter's last step before submitting: `fence()` | front-desk lock (no I/O) | - |
| S3 | the fence said True; the submit is on its way to the provider | - | `send_dispatch` |
| accept | the provider accepts (a delivery) | - | - (outside the log) |
| S4 | the provider accepted; the front desk has not recorded it | - | `send_dispatch` |
| result | the provider's answer is recorded | - | `send_result` |
| S5 | after the result, before the text-back record (text-back paths) | text-back | `send_result` |

## 3. The guarantees

- **G1 (STOP)**: no message is submitted once a STOP is on file before the provider call begins. Proof obligation: a
  STOP that is on file before the fence's last True answer makes that answer False.
- **G2 (at most one delivery)**: per send id, at most one provider call, across crash and restart at every step (the
  decision is on file before the call; a decided send id is never decided again). Per idempotency key, at most one
  delivery when the adapter honours the key (section 7). When the sender has no `send_once`, an attempt whose outcome
  is unknown (dispatched, no result) is never resent: at most one delivery, at the cost of possibly none.
- **G0 (identity, round 8)**: every consent fact and every send is keyed by ONE canonical consent key
  (`frontdesk.ConsentKey`: the client id trimmed and case-folded, the number in E.164), built only by
  `frontdesk.consent_key`; any spelling of one person is one key (decision, lock, mark, history, final check, fence,
  send id identity, the number handed to the provider). Unreadable input is refused: 422 `FD_CLIENT_UNREADABLE` /
  `FD_NUMBER_UNREADABLE` (a yes/no query such as `blocked` answers True). Every consent-store function takes a key,
  never raw strings (checked by signature, at run time, and by an AST scan of every call site). "One person" is only
  as exact as the normaliser: a 10-digit number, or an 11-digit one starting with 1, is assumed to be +1 (North
  American), so a number from another country written without its country code can share a key with a US number,
  and an opt-in from one person can restore texting for the other. Which numbers count as US is parked for Andre
  (round 9, R4); the rule is unchanged until he decides.
- **G3 (STOP latency)**: a STOP is acknowledged without waiting on the provider. No lock a STOP takes (the number's,
  the front-desk lock) is ever held across a provider call or the front desk's send deadline. Before it takes any
  lock, a STOP (any opt-out) marks its consent key as "opt-out arriving" (an in-memory mark under its own leaf
  mutex); while the mark is set the decision blocks (`opt_out_arriving`), the final check answers `withdrawn` and the
  fence answers False. An opt-out that cannot be filed (any error) is remembered by identity (its event id, its
  receipt order, a hash of its fields) and keeps the key marked (fail closed; status `opt_outs_unfiled` counts the
  unfiled opt-out events). The mark clears only when, for that key, the same event is filed (that event's entry), or
  a STOP no review can clear (a carrier opt-out, a reassignment, a reviewer's opt_out ruling, a reply read as
  `opted_out`) at least as new as the newest unfiled one is filed (every entry). A duplicate of an event already on
  file clears nothing; a reply held for a person (`unrecognised_reply`, `possible_opt_out`) clears no other event's
  entry. Receipt order is a counter taken under the key's lock when an opt-out first arrives; a re-delivery of an
  event id still unfiled keeps its first number. It is therefore not the log's seq: an unfiled event re-delivered
  and filed later keeps an order earlier than records filed in between (safe: it can only make the mark harder to
  clear). Never a clock reading. The mark lives in memory only: it holds until cleared as above or the process
  restarts. After a restart the mark is gone and that STOP is not on
  file, so what restores the block is the gateway's retry of the STOP (it was answered with an error, so it retries);
  until then the number is not blocked by it. Accepted for now (coordinator, Dec 11 2026). The longest a STOP can wait: the work already holding
  the number's lock (one send decision, one final check, or one text-back decision: a keeper replay and one append,
  an fsync), then one append holding the front-desk lock. The transfer tick takes the front-desk lock per transfer
  (one outcome append each), never across its list, and before each transfer yields to an opt-out being filed, because a lock alone is not fair: it waits on a signal the
  filer gives when its mark clears (no polling), at most OPT_OUT_YIELD_SECONDS = 1 s per transfer. An unfiled
  opt-out never holds the tick.
- **G4 (liveness, fallback only)**: an owed transfer fallback is sent, refused by consent, deferred, or settled with a
  stated reason within FALLBACK_MAX_SENDS attempts; it is never retried forever. A fallback whose text-back id is held
  by another owner (409) is settled at once, durably, and disclosed (section 6).
- **G5 (HELP)**: a HELP or an opt-in landing at any step never withdraws a send: the final check and the fence
  decide again and still allow. An ordinary free-text reply is different: landing at S1 or S2 it DOES withdraw the
  send (the keeper's re-decision holds sends while a reply is unread), which is the safe side: the person wrote
  back, so no automatic text goes on top of it. At S3 and later it does not stop the message (section 4's window).

## 4. The window that remains, and why it cannot go lower

For a `send_once` adapter the only window is **from the fence's last True answer to the provider's acceptance**:
one submit request in flight, bounded by the adapter's own deadline and by the front desk's send deadline (a submit
that reaches its fence after the deadline is fenced out). A STOP that lands on file inside that window does not stop
that one message; it is acknowledged at once and blocks every later send.

For a sender with only `send(msg)` (the non-production file sender's legacy method; the test fakes) the window is
from the front desk's last fence read, the statement before `send(msg)`, to the provider's acceptance: the whole
provider call.

A provider call that outlives the send deadline is answered `unknown` and its fence answers False, but its worker
thread runs until the adapter returns: at most one thread per such send, alive no longer than the adapter's own call
(the front desk does not cap their number; an adapter that never returns keeps its thread for the process's life).

It cannot be made smaller from this side, because:
1. The provider is another system. Once the submit has left, nothing here can recall it, and SMS cannot be unsent.
   The fence read and the provider's acceptance cannot be one atomic step unless the provider takes part in this log
   (a distributed transaction no SMS provider offers).
2. Holding the number's lock across the call would close the window to STOPs arriving through this service, but it
   makes every STOP wait on the provider (the rt-blackout finding fixed in round 5: 3.01 s -> 0.00 s under a 3 s
   stall). G3 forbids it.
3. The only further narrowing is provider-side: submit with a hold or scheduled send time and cancel it on STOP.
   That adds a hold delay to every text-back and depends on a provider cancel API (unverified: needs a docs check).
   Not built; listed for Andre.
4. A STOP still travelling through the carrier and the gateway is a wider real-world window than this one, and no
   code here can see it.

## 5. Interleavings and the exact guarantee for each

Actors injected at each step of each path: **STOP** (an `inbound_sms` "STOP" from the SMS gateway), **HELP**,
**tick** (a `transfer_tick` and a `textback_tick` started concurrently; they may finish after the send), **crash**
(the process dies at that step: nothing after it runs; then a restart over the same data directory and the same
provider, followed by the path's own recovery: the direct caller repeats the same send id, the gateway re-delivers
the missed call, the scheduler ticks the transfer desk every 61 s eight times). Crash is run against a `send_once`
adapter that deduplicates (`crash-dedupe`) and against a sender with only `send` (`crash-plain`), and every crash
row is run twice with the same expectation: the restart at once, and the restart 400 s later (past the 5-minute
repeat rule, which otherwise hides a resend).

STOP and HELP are filed on a second thread while the send is parked at the step, and must be acknowledged while it
is still parked (G3 at every step). For STOP at S0 the STOP is filed before the path starts; for crash at S0 the
process dies after the text-back's locks are taken and before the decision.

Expectations, in deliveries counted by the provider over the whole run (including recovery):
- STOP before the provider call begins (S0, S1, S2): **0**. At S3 (the remaining window, section 4), S4, S5: **1**,
  and a send to the number after the run is blocked.
- HELP at any step: **1** (G5). tick at any step: **1** (never 2).
- crash at S0: the recovery sends it: **1**. crash at S1 (decision, no dispatch): the send id is spent; direct and
  gateway **0** (fail closed: never twice), the fallback's next attempt is provably safe (no dispatch on file):
  **1**. crash at S2, S3 (dispatched, provider has nothing): direct and gateway **0**; fallback **1** with a
  deduplicating adapter, **0** with a plain sender (unknown outcome is never resent). crash at S4 (provider has it):
  **1** everywhere (a deduplicating adapter absorbs the fallback's retry; a plain sender is not retried). crash at S5
  (result on file): **1** everywhere (a recorded `sent` is read back as sent, never retried).

The machine-checked matrix (the test generates its cases from the same axes and compares this block line by line):

<!-- matrix:start -->
direct/STOP@S0 = 0
direct/STOP@S1 = 0
direct/STOP@S2 = 0
direct/STOP@S3 = 1
direct/STOP@S4 = 1
direct/STOP@S5 = 1
direct/HELP@S0 = 1
direct/HELP@S1 = 1
direct/HELP@S2 = 1
direct/HELP@S3 = 1
direct/HELP@S4 = 1
direct/HELP@S5 = 1
direct/tick@S0 = 1
direct/tick@S1 = 1
direct/tick@S2 = 1
direct/tick@S3 = 1
direct/tick@S4 = 1
direct/tick@S5 = 1
direct/crash-dedupe@S0 = 1
direct/crash-dedupe@S1 = 0
direct/crash-dedupe@S2 = 0
direct/crash-dedupe@S3 = 0
direct/crash-dedupe@S4 = 1
direct/crash-dedupe@S5 = 1
direct/crash-plain@S0 = 1
direct/crash-plain@S1 = 0
direct/crash-plain@S2 = 0
direct/crash-plain@S3 = 0
direct/crash-plain@S4 = 1
direct/crash-plain@S5 = 1
gateway/STOP@S0 = 0
gateway/STOP@S1 = 0
gateway/STOP@S2 = 0
gateway/STOP@S3 = 1
gateway/STOP@S4 = 1
gateway/STOP@S5 = 1
gateway/HELP@S0 = 1
gateway/HELP@S1 = 1
gateway/HELP@S2 = 1
gateway/HELP@S3 = 1
gateway/HELP@S4 = 1
gateway/HELP@S5 = 1
gateway/tick@S0 = 1
gateway/tick@S1 = 1
gateway/tick@S2 = 1
gateway/tick@S3 = 1
gateway/tick@S4 = 1
gateway/tick@S5 = 1
gateway/crash-dedupe@S0 = 1
gateway/crash-dedupe@S1 = 0
gateway/crash-dedupe@S2 = 0
gateway/crash-dedupe@S3 = 0
gateway/crash-dedupe@S4 = 1
gateway/crash-dedupe@S5 = 1
gateway/crash-plain@S0 = 1
gateway/crash-plain@S1 = 0
gateway/crash-plain@S2 = 0
gateway/crash-plain@S3 = 0
gateway/crash-plain@S4 = 1
gateway/crash-plain@S5 = 1
fallback/STOP@S0 = 0
fallback/STOP@S1 = 0
fallback/STOP@S2 = 0
fallback/STOP@S3 = 1
fallback/STOP@S4 = 1
fallback/STOP@S5 = 1
fallback/HELP@S0 = 1
fallback/HELP@S1 = 1
fallback/HELP@S2 = 1
fallback/HELP@S3 = 1
fallback/HELP@S4 = 1
fallback/HELP@S5 = 1
fallback/tick@S0 = 1
fallback/tick@S1 = 1
fallback/tick@S2 = 1
fallback/tick@S3 = 1
fallback/tick@S4 = 1
fallback/tick@S5 = 1
fallback/crash-dedupe@S0 = 1
fallback/crash-dedupe@S1 = 1
fallback/crash-dedupe@S2 = 1
fallback/crash-dedupe@S3 = 1
fallback/crash-dedupe@S4 = 1
fallback/crash-dedupe@S5 = 1
fallback/crash-plain@S0 = 1
fallback/crash-plain@S1 = 1
fallback/crash-plain@S2 = 0
fallback/crash-plain@S3 = 0
fallback/crash-plain@S4 = 1
fallback/crash-plain@S5 = 1
<!-- matrix:end -->

Pairs: STOP and HELP are also injected together at every ordered pair of steps (i <= j, both orders when i = j) on
every path: deliveries are 0 exactly when the STOP lands at S0-S2, else 1.

## 6. Settled, not retried forever (409)

A transfer fallback whose text-back id is held by a record of another owner (a log written before the id spaces
were separated, or a record under the id that is not this attempt's) gets 409 (`FD_TEXTBACK_ID_TAKEN` or
`FD_EVENT_ID_REUSED`) on every attempt; nothing can ever change that. The first such answer writes a durable
`fallback_settled` record (`case_id`, `reason` = the code): the case leaves the owed list for good (also after a
restart), the tick that settles it reports the error once and lists the case in `settled` (a key present only on
that tick), the transfer's view carries
`text_back_settled`, and `/frontdesk/status` counts `fallbacks_settled`. Cost, disclosed: such a caller gets no
text-back from the fallback. Other errors (store closed 503, an unexpected exception) are transient: the case stays
owed and is reported every tick (bounded by the owed list, never by history).

## 7. What each side promises and refuses

**The front desk promises**: every provider call is for a send id whose decision and dispatch are on file; it passes
`idempotency_key` (stable across restarts and across a text-back's attempts) and a `fence`; it holds no consent lock
across the call; it records the answer; it never resends a send id; it never resends an unknown outcome to a sender
that cannot deduplicate; it stops waiting after `SEND_DEADLINE_SECONDS` (default 10 s), records `unknown`, and from
then on the fence answers False. **It refuses**: answers other than the exact plain strings below (recorded
`failed`); a sender whose `wired` is anything but the bool True (nothing sent, `not_wired`).

**A real SMS adapter must** (requirements for whoever wires one; none is verified against a real provider here):
1. Implement `send_once(msg, idempotency_key, fence) -> str` alongside `send(msg)`.
2. Call `fence()` as its last step before submitting, after building the request, after any rate-limit wait, and
   before every internal retry; on False submit nothing and answer `"fenced"`.
3. Deduplicate on `idempotency_key` for accepted messages: a second submit under a key the provider already accepted
   delivers nothing and answers `"sent"`. A failed (not accepted) submit must not poison the key. If the provider
   has no native idempotency (unverified: needs a docs check for whichever provider is chosen; many SMS APIs do
   not offer one), the adapter must keep its own durable key -> provider-message-id map, written before it answers,
   and look it up before submitting; if it cannot, it must not implement `send_once` (the front desk then treats it
   as a plain sender: at most once, possibly none, after a crash).
4. Answer exactly one of `"sent"`, `"failed"`, `"fenced"`, `"not_wired"` (a plain `str`); raise for anything else.
5. Have its own overall deadline shorter than `SEND_DEADLINE_SECONDS`.
6. Never log the message text or the number in a form a reader can use.

**The front desk refuses to promise**: anything inside the window of section 4; a text-back after a crash between
decision and dispatch on the direct and gateway paths (the send id is spent, fail closed); delivery receipts (a
provider `sent` means accepted, not handset-delivered).

## 8. Records and results (for readers of the log)

Records: `send_decision` (now with `dispatch_recorded: true`, meaning its dispatch, if any, is on file),
`send_dispatch` (`send_id`, `client_id`, `number`, `idempotency_key`, `t`), `send_result`, `fallback_settled`.
`send_result.result` is one of `sent`, `failed`, `not_wired`, `withdrawn` (stopped at the final check or the fence),
`unknown` (the front desk's send deadline passed), `not_dispatched` (the dispatch could not be written; nothing sent).
A repeated send id answers `duplicate:<result>`, or `duplicate:not_dispatched` (decision on file, dispatch not:
provably never sent) or `duplicate:unknown` (dispatched, no result). A decision written before this round carries no
`dispatch_recorded` and a missing dispatch reads as `unknown` (never as provably unsent). A text-back attempt whose
send answered `sent` or `duplicate:sent` is recorded `sent`; `send_failed` means "not confirmed sent" (the send's
own answer is in the record's `send.result`; the call desk reads that, never the reason text).
