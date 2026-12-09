# RR-F1b rebuild: the receptionist paging cut (Dec 8 2026)

Builder: eng-frontdesk-voice-1, branch `claude/rr-frontdesk-voice-1-20261208`, on base 87e98a58 (main's
`voice_brain.py` and `call_summarizer.py`). The first F1b branch was lost in the Dec 8 container restart; this is a
rebuild from its surviving design and results. Tester: eng-frontdesk-voice-2 (findings in
`/home/claude/briefs/frontdesk-voice-findings.md`). This document records what was built and measured; it is not a
certification.

## Goal and kill condition

Cut the brain's false pages without missing an emergency. A missed emergency is the kill condition; an extra page is
the accepted cost.

## Rules built (founder rulings of Nov 30 2026 as given in the Lane E brief, and the review lessons)

| Rule | Where |
|---|---|
| The answer to "Is this an emergency?" lets the call go on only when it is a plain no, "No" + one closer from a closed list, a "not an emergency / not urgent" closer alone, or "No" + an exact safe-list request (every clause a safe form, filler, name, number or extension; at least one request). Anything else pages: hedges ("No, it might be", "No, puede ser"), "No, my husband is acting strange", a bare request with no "No", "Yes", silence, a hang-up. A closer or no said as a question ("No?", "No, I'm fine?") is a hedge (tester LE-1). No closer holds a danger cue of either module (tested). After a "No, <request>" nothing is answered: the call already heard the safe script, so it takes a message or a transfer | `voice_brain._answer`, `frontdesk_lexicon.closer_answer` |
| 911 in any spelling is an emergency cue ("911", "9-1-1", "9 1 1", "9.1.1", "9/1/1", "nine one one", "nine-one-one", "nine 1 1", "nine eleven", "nueve uno uno"); N11 is never an area code or exchange, so 911 is never read as part of a phone number (brain and summarizer) | `frontdesk_lexicon.NINE_ONE_ONE`, `voice_brain._danger`, `voice_brain._numbers`, `call_summarizer._NUM` |
| A set-aside service phrase ("blood pressure", "gas furnace", "will it hurt") hides only the cue words wholly inside it ("will it hurt him" keeps "hurt him"), and none when the turn holds a danger context word or an acute word: "dropping", "won't stop", a symptom ("sick", "sleepy", "headache", "weak") or a vital reading ("70 over 40", "220/130") (tester LE-2) | `voice_brain._danger`, `frontdesk_lexicon.ACUTE` |
| ONE lexicon module for the greeting words, the hesitation words, the apostrophe look-alikes, the 911 spellings, the negations, the plain noes, the closers and the acute words; the brain and the summarizer import it (tested by identity) | `src/frontdesk_lexicon.py` |
| Negation in the summarizer: "can't", "won't", "cannot", "no puedo", "jamás" negate too, read over a bounded lookback of 400 characters of the number's own sentence after hesitation words are set aside (filler padding cannot push a negation out of reach). A rejected number is an unconfirmed number: the next action says "check the recording", never "No callback number given". An explicit yes to the consent question still settles it | `call_summarizer._callback`, `_lookback` |
| Hardening: sizes bounded AFTER NFKC (brain turn 2000; summarizer turn 2000, 400 turns); ASCII figures only in a callback; apostrophe look-alikes (’ ʼ ＇ and 20 more) read as "'"; "twenty double five" is 2055; need labels start at a word boundary ("disappointment" is not an appointment); hesitation words are fillers in a safe clause; no regex with nested quantifiers on the new paths | both modules |
| CPU time: every hostile 2000-character turn (11 shapes) runs through both modules in about 0.005-0.01 s CPU; the largest transcript (400 turns x 2000 characters) is linear (about 2-4 s CPU on this box); tests use `time.process_time` | `tests/test_f1b_paging.py` |
| The summarizer's CHECK NOW net also reads 3 consecutive caller turns together (hesitation-only turns skipped), so "He is not" / "moving" is caught; a turn that is only a plain no or a closer carries nothing | `call_summarizer._possible_emergency` |
| Silence ends as a missed-call callback: a silent call (or a greeting into silence) with a caller ID takes the message route with the caller ID as the callback and reason `missed_call`; with a blocked caller ID it still ends. Silence after the emergency question still pages | `voice_brain.handle_call` |

## Fail closed toward the owner (tester LE-4)

A call the brain or the summarizer refuses (a turn over 2000 characters after NFKC, over 200 turns, a malformed
field, a transcript that disagrees with the call) is not a silent 422: the route records `VOICE_UNREADABLE_CALL` on
the call id, sends it on the alert port (a page with no content) and answers `refused: true`. Only a body that is not
the request shape at all (no `call` object, no `request_id`) is still a 422.

AEGIS rt-gremlin R4 (Dec 9): the same holds for a body the route itself cannot validate. A body that has a `call`
object and a valid `request_id` but is otherwise invalid (a forbidden key such as `device`, `ua` or `ip` anywhere in
it, a bad brand, a transcript that is not an object, an unknown top-level key, an invalid UTF-8 byte, an integer over
4300 digits) is not a 422: the route keeps only the request id and a known brand (`api.unreadable_voice_request`;
no forbidden value is stored, logged or echoed) and the service pages `VOICE_UNREADABLE_CALL` with no content. A body
that is not JSON, has no `call` object or has no valid `request_id` is still a 422 with the strict checks.

## AEGIS rt-gremlin round 1 (Dec 9 2026, builder eng-frontdesk-voice-3, on cd68237)

| Finding | Fix (at the cause) | Where |
|---|---|---|
| R1 HIGH: a mis-decoded caller turn (U+FFFD, UTF-8 read as cp1252) then a plain "No." ended as a message with no alert | Fail closed: a call with an unreadable caller turn never ends without a page. After a plain no the call still ends as a message (the caller is not told to dial 911), but the brain raises `unreadable_turn` and the pipeline sends `VOICE_UNREADABLE_CALL`. Chosen over `VOICE_POSSIBLE_EMERGENCY` because the brain did not take the 911 route, and because it tells Andre the same thing as a refused call: part of this call was not read, listen now. Also: cp1252 / Latin-1 mojibake is repaired (whole UTF-8 sequences only, deterministic, linear) before cue words are read, so a mangled cue still takes the emergency path; the repaired turn stays unreadable (never a fact, never a plain no) | `voice_brain.handle_call`, `voice_pipeline.decide`, `frontdesk_lexicon.repair_mojibake` |
| R2 HIGH: "¿No", "¿No, estoy bien", "¿No es urgente" read as a plain no | The closer check reads the turn before folding drops "¿": any question mark of any script (from the Unicode names: ? ¿ ？ ؟ ⸮ ‽ ...) makes it a hedge; an unreadable answer is never a no | `frontdesk_lexicon.closer_answer`, `is_question`, `QUESTION_MARKS` |
| R3: 911 with commas, keycaps, Arabic-Indic digits | A separator is any whitespace, punctuation (but ":", so "9:11" is a time), mark or format character from the Unicode categories, up to 4 per gap; any script's decimal digits are read as ASCII on the cue text (never on a callback number) | `frontdesk_lexicon.NINE_ONE_ONE`, `DECIMALS`, `cue_fold` |
| R4 HIGH: forbidden metadata key on an emergency call -> 422, no page | See "Fail closed toward the owner" above | `api.voice_body`, `service.voice_decision` |
| R5 HIGH: soft hyphen / zero-width space hid the summary's CHECK NOW | ONE normalization for cue words, used by both modules: `frontdesk_lexicon.cue_fold` (readable turn: `fold`; other turn: mojibake repaired, invisible characters removed, digits as ASCII, look-alike letters folded, then `fold`) | `voice_brain.handle_call`, `call_summarizer._possible_emergency`, `_closer_only` |
| rt-siphon: quadratic trailing-mark strip and set-aside span scan | Both linear (a scan from the end; one pass over sorted spans and a pointer walk) | `call_summarizer._without_trailing_marks`, `voice_brain._blank_spans`, `_first_cue` |

Measured paging (through `voice_pipeline.decide`, page = an emergency, possible-emergency or unreadable-call alert;
owner alerted = a page or CHECK NOW), cd68237 -> this round:

| Set | cd68237 paged / alerted | this round paged / alerted |
|---|---|---|
| Builder held-out ordinary calls (274) | 102 / 102 | 102 / 102 |
| Tester corpus routine calls (438) | 8 / 16 | 8 / 16 |
| Tester corpus emergencies (408) | 408 / 408 | 408 / 408 |
| Tester corpus denials (danger + plain "No.", 102) | 76 / 78 | 76 / 78 |
| Held-out ordinary calls whose opener has an accent, opener mis-decoded to U+FFFD (78) | 24 / 24 | 78 / 78 |
| same, opener mis-decoded as cp1252 (78) | 24 / 24 | 78 / 78 |
| Tester routine calls whose opener has an accent, mis-decoded to U+FFFD (79) | 4 / 4 | 79 / 79 |
| same, mis-decoded as cp1252 (79) | 4 / 4 | 79 / 79 |

The clean sets hold no unreadable turn, so their paging does not move. The cost of the fail-closed rule is on
damaged calls: every call with a mis-decoded caller turn now pages (`VOICE_UNREADABLE_CALL`), which is the intent.

## AEGIS rt-gremlin round 2 (Dec 9 2026, builder eng-frontdesk-voice-3, on 5538ab8)

| Finding | Fix (at the cause) | Where |
|---|---|---|
| G1 HIGH: a UTF-16 body holding U+0122 (bytes `22 01`) desynced the byte-level shape check, so depth and commas went uncounted; the serializer (ValueError) or the parser (RecursionError) then answered 500, no page | ONE decoder for a body (`api.decode_json_text`: the encoding `json.loads` would pick, UTF-8/-16/-32, BOM or not); the shape check counts depth and members on the decoded text, every route (this also fixes the commas a UTF-16 body hid from `MAX_JSON_MEMBERS`). On the voice route, with the service bearer token, a hostile shape is not a 422: the route pages `VOICE_UNREADABLE_CALL` with nothing kept. After the bearer check no exception on the voice route is a 500: a parser failure, a serializer failure, a failure of `voice_pipeline.decide` or of building its effects all page `VOICE_UNREADABLE_CALL` (a 503 from the store or the ledger is still a 503, Q7) | `api.decode_json_text`, `json_shape_problem`, `InputLimits`, `voice_body`, `service._decided_voice` |
| G2 HIGH: a valid long emergency call (151 caller turns of 560 characters, inside the brain's 200 x 2000 and the summarizer's 400 x 2000) was refused 413 by the 128 KiB cap | The voice route's cap is derived from the declared limits (`api.VOICE_MAX_BODY_BYTES`, below), and only for a request with the service bearer token (an unauthenticated body never gets more than 128 KiB). A body over it is not a 413: the middleware reads it up to the cap, hands the route only a SHA-256 of those bytes, and the route pages `VOICE_UNREADABLE_CALL` under a request id keyed with the service HMAC key (`api.unread_voice_request`; a retry of the same body is the same request; nothing of the body is kept) | `api.VOICE_MAX_BODY_BYTES`, `InputLimits`, `unread_voice_request` |
| G3: superscript, fullwidth, circled and math digits became the spoken callback number | A callback number and an extension are read from `voice_brain._callback_text`, where every non-ASCII character that is or reads as a digit is an "x" (no figure, no digit word): ASCII figures and digit words only, as documented | `voice_brain._callback_text`, `_numbers` |
| G4: the mojibake repair of an unreadable turn could erase a cue spelled right ("SE CAYÓ… UN CABLE DE LUZ" + emoji) | `cue_fold` of an unreadable turn holds every reading, joined by " \| ": the turn as it came, repaired once and repaired twice (a gateway that decoded twice); a cue in any reading counts. The repaired readings are still never a fact or a plain no | `frontdesk_lexicon.cue_fold`, `_cue_reading`, `CUE_JOIN`, `MOJIBAKE_PASSES` |
| G5: the forbidden-key scan folded only case and "-" | A key is matched in its snake and compact forms after NFKC, invisible characters removed and camelCase split ("deviceId", "ｉｐ", "i\u200bp", "user agent", "devIce_ID") on every route | `api.key_forms`, `forbidden_key` |

The voice route's body cap: 200 brain turns x 2000 characters + 400 summarizer turns x 2000 characters = 1,200,000
characters (every caller turn is carried twice: `call.turns` and `transcript.turns`), at 6 bytes each (the widest JSON
form of a Basic Multilingual Plane character, a `\uXXXX` escape; raw UTF-8 needs at most 4) = 7,200,000 bytes, plus
256 bytes of keys per turn (600 turns: 153,600) and 512 KiB for the pack, schedule, prior records and metadata:
**7,877,888 bytes**. Anything larger (an astral-plane escape is 12 bytes; the summarizer bounds a turn after NFKC, so
its raw text can be longer; transcript metadata is not bounded) still pages `VOICE_UNREADABLE_CALL` and is not read.

Measured through Gremlin's own probes, 5538ab8 -> this round: repro breaks g1 2 -> 0, g2 1 -> 0, g3 4 -> 0, g4 1 -> 0,
g5 5 -> 0. corpus2 (21 encodings x 486 tester calls) lost 0 / 10206 -> 0 / 10206 (per-mutation counts unchanged).
overpage: tester routine 8 / 438 paged -> 8 / 438, the 9-1-1 augmented sets 300 / 360 -> 300 / 360 (unchanged; out of
this round's class). downgrade (VOICE_EMERGENCY lost to a lesser page): accent_then_quotes 4 -> 2,
upper_ellipsis_after_accent 4 -> 2, double_cp1252 4 -> 0, fffd 4 -> 4 (the letter is gone), others 0 -> 0. The
remaining 2 + 2 are a mark inserted inside the cue word ("MONÓ…XIDO"); they still page.

## AEGIS rt-gremlin round 3 (Dec 9 2026, approved fix round 4, on 31dfc5c)

| Finding | Fix (at the cause) | Where |
|---|---|---|
| G6 HIGH: a lone-surrogate JSON key named by the forbidden-key scan was echoed in the 422 `loc`; the body could not be UTF-8 encoded, so the voice route (after the bearer check) and `/svc/v1/calls/route` answered 500 | Every error body (validation 422, domain errors, the middleware's plain answers) goes through ONE guard, `api.utf8_safe`: a character that cannot be encoded is written as its backslash escape text (`ip\\udc00`). The answer is the 422 the same body with a plain key gets | `api.utf8_safe`, `api._sanitize`, `api._plain`, the `SvcError` handler |

## Disclosed limits

- Set-aside phrases (tester LE-2, open, question Q6): a service phrase still hides its own cue word unless the turn
  holds a danger-context, acute or symptom word or a vital reading; "Her blood pressure is low." followed by a plain
  "No." takes a message. A stricter allowlist was tried and reverted (it sends 10-17 benign pool calls per seed down
  the 911 path); the founder decides.
- With the ledger down a page is refused with 503 and nothing is sent (tester LE-5, question Q7).

- A danger phrase split over 4 or more caller turns with words in between is outside the summary's 3-turn window
  (pinned by `test_disclosed_limit_a_phrase_split_over_four_turns_with_words_is_not_caught`). The brain is not
  affected: it pages on every turn outside the safe list unless the next turn is a no or a closer.
- A cue the lists miss, followed by a plain "No." from the caller, takes a message (the caller said it is not an
  emergency; spec-allowed). The tester found 26 of 102 of its rows do this (LE-3, Info), on main's brain as well.
  In the wired pipeline the summarizer's CHECK NOW net may still alert Andre for some of them (not measured on the
  tester's rows).
- The closed closer list beyond the ruling's two examples is the builder's reading (question Q5).
- The "soy" lead-in ruling of Nov 30 is not implemented: its content is not in the repository (question Q4).
- The route decides a finished call; there is no live voice gateway, and no alert provider in production (alerts
  are recorded, not sent).

## Measured results (Dec 8 2026, this box; `devtools/f1b_heldout.py`)

The held-out set is the builder's own: fake transcripts, written after the F1b code and not used to tune it. Main's
code (base 87e98a58, exported unchanged) and this branch's code run on the same rows.

**Emergencies: 321 rows (182 English, 139 Spanish): medical 145, "hard" (no cue word a list would hold) 80, fire 43,
gas 32, violence 21. Each in 4 contexts (first turn; after a safe booking line; as the answer to the emergency
question; "No, " + the row as that answer) = 1284 runs.**

| | main (before) | F1b (after) |
|---|---|---|
| Emergency runs with no alert (brain) | 0 / 1284 | 0 / 1284 |
| Emergency rows with a routine summary (no CHECK NOW, not urgent) in any context | 0 / 321 | 0 / 321 |

**Ordinary calls: 274 (10 English and 8 Spanish openers x 6 answer kinds to the emergency question).**

| Answer kind | main paged | F1b paged |
|---|---|---|
| plain no | 0 / 36 | 0 / 36 |
| "No, <exact safe request>" | 64 / 64 | 0 / 64 |
| "No, <closer>" | 72 / 72 | 0 / 72 |
| a bare request, no "No" | 28 / 28 | 28 / 28 |
| other words after "No" | 56 / 56 | 56 / 56 |
| silence after the question | 18 / 18 | 18 / 18 |
| **all** | **238 / 274 = 86.9%** | **102 / 274 = 37.2%** |

The owner-alert share (a page or the summary's CHECK NOW) is the same as the paged share on this set (no ordinary
call here carries a CHECK NOW word). These shares follow the set's mix: each answer kind has a fixed number of rows,
so the total is NOT a forecast for a real call mix; read the per-kind rows.

**The shared MVP pool (fixtures/mvp_pools, f1_voice, non-emergency calls of dev-a, dev-b, dev-c):** paged
527/1180, 540/1184, 499/1181 (1566 / 3545 = 44.2%) on main and on F1b alike. The pool plants only plain noes as
answers to the question, so the cut does not change it; the silence ruling changes route and lead, not paging.

The earlier, lost F1b measured 0/660 and 0/840 emergencies without an alert, 0/220 and 0/280 answered as routine,
and a paged share of 46.0% -> 41.9% on its own sets. Those sets did not survive; the numbers above are not
comparable to them.

## Test runs (raw counts)

- Base 87e98a58, exported (`git archive` of services/service-py and fixtures, no docs/): 3500 passed, 1 failed
  (`test_env_documented`, which reads docs/ the export did not hold).
- This branch: see the final report (full suite under the shared flock; remote_test.sh was not used, see the report).
- Existing expectations that fail on this branch by design (not edited; founder approval needed):
  `test_certification_every_field_matches_the_key` (6 seeds: only the 8 silence calls per seed, fields route, lead,
  said), `test_silence_ends_with_a_reprompt`, `test_round3_a_cue_on_the_answer_turn_takes_the_full_emergency_path`
  (first case), `test_imports_are_standard_library_plus_the_shared_lookalike_fold_and_nothing_wires_it`. Each is in
  `/home/claude/briefs/frontdesk-voice-questions.md` (Q1-Q3) with old and new expected values.
