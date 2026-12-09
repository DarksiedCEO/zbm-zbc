# Mutation check: Lane E (front desk voice, RR-F1b), builder head cd68237

Run by Lane M (eng-mutation-1) with `devtools/mutation_harness.py` on Dec 8-9 2026, read-only, in a temporary
detached worktree of `claude/rr-frontdesk-voice-1-20261208` at `cd68237` (removed afterwards). No lane code or test
was changed. A survivor is a planted defect that every selected test still passes with: either a test gap or an
equivalent mutant. Survivors are listed for the lane to judge; Lane M does not mark any as equivalent.

## How it was run

- Tests (the service's tests that import the three modules, builder branch only):
  `tests/test_voice_brain.py tests/test_call_summarizer.py tests/test_f1b_paging.py tests/test_f1b_wiring.py
  tests/test_caller_brief.py`, run as `python -m pytest -q -x -p no:cacheprovider --tb=line ...` from
  `services/service-py` with `PYTHONPATH=src:tests`, in a venv built from `services/service-py/requirements.txt`.
- Deselected (they fail on cd68237 without any mutant; recorded by the lane as founder questions in
  frontdesk-voice-questions.md, old expectations kept): `test_certification_every_field_matches_the_key` (6
  cases), `test_silence_ends_with_a_reprompt`,
  `test_imports_are_standard_library_plus_the_shared_lookalike_fold_and_nothing_wires_it`,
  `test_round3_a_cue_on_the_answer_turn_takes_the_full_emergency_path`. The baseline with these deselected exits 0.
- Copied into the harness's private tree: `services/service-py` and `fixtures` (tests read `fixtures/mvp_pools`).
- `--seed 1`, `--timeout 420` s per mutant, `nice -n 10`, `/tmp/zbm-suite.lock` held per mutant only.
- Caps: lexicon 40 (all of its 40 mutants), voice_brain 40 of 1,020, call_summarizer 30 of 495. The two large
  modules are a seeded SAMPLE: their scores are estimates, not a census. The Lane E tester's own files
  (test_lane_e_*.py on the -2 branch) were not part of the selection.
- Killed codes 1 and 2 (pytest test failure, collection error). Other exits are "error".

## Raw counts

| module | target sha256 (12) | generated | run | killed | survived | timeout | error | score* |
|---|---|---|---|---|---|---|---|---|
| src/frontdesk_lexicon.py | e29db147e483 | 40 | 40 | 33 | 6 | 0 | 1 | 0.85 |
| src/voice_brain.py | bbbbf9f26166 | 1020 | 40 | 29 | 11 | 0 | 0 | 0.73 |
| src/call_summarizer.py | 3231e4bd3f7f | 495 | 30 | 22 | 8 | 0 | 0 | 0.73 |

*score = (killed + timeout) / (killed + timeout + survived). Baselines: 77 s, 86 s, 59 s. Target files were
unchanged after every run (sha256 checked before and after).

The one error (lexicon:42 `fold` returns None) is pytest exit 4: the conftest import chain crashes at
voice_brain.py:381 while building GREETING_ONLY. The defect is caught (nothing can load), only through an exit code
the harness does not count as a kill by default.

## Survivors

"Lane line" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code; the lane
decides whether each is a gap or equivalent.

### src/frontdesk_lexicon.py (new file in this lane: every line is a lane line)

| line | operator | mutant | note |
|---|---|---|---|
| 79 | const-tweak | `NEGATION_LOOKBACK = 400` -> 399 | lookback boundary untested (used by call_summarizer:359) |
| 79 | const-tweak | 400 -> 401 | same |
| 113 | const-tweak | `return True, ""` -> `return False, ""` | voice_brain._answer reads `has_no` only after `closer_answer` already took a bare "no": likely equivalent through today's one caller; `split_no_lead` has no direct contract test |
| 115 | const-tweak | `plain[len(lead) + 1:]` -> `+ 0` | caller uses `rest` only for truthiness; likely equivalent through today's caller |
| 115 | const-tweak | `+ 1` -> `+ 2` | drops the remainder's first character; only a one-character remainder would notice |
| 116 | const-tweak | `return False, plain` -> `return True, plain` | `has_no` is redundant with `_NO_LEAD_RAW` in voice_brain._answer, so the lexicon's own "no lead" answer is never checked |

### src/voice_brain.py (sample of 40; no survivor is on a lane line)

| line | operator | mutant | note |
|---|---|---|---|
| 145 | const-tweak | `MAX_ITEMS = 64` -> 65 | bound untested at its edge |
| 158 | const-tweak | `range(0x20, 0x7F)` -> `range(0x20, 128)` | admits DEL (0x7F) as a readable character: no test sends a control character at the top of the range |
| 402 | const-tweak | `"triple": 3` (es) -> 4 | Spanish "triple" digit repeat untested |
| 543 | loop-flip | `break` -> `continue` in `_safe_requests` | last matching form wins instead of first; equivalent only if forms never overlap |
| 614 | return-none | `_copy` of a dict returns None | `CallRecord.as_dict()["continuity"]` can be None and no test notices |
| 836 | const-tweak | `words = 0` -> 1 in `_numbers` | word-count start of a spoken number untested |
| 846 | const-tweak | `after_tens = False` -> True for a figure token | untested |
| 904 | const-tweak | `hours=2 - std - 1` -> `1 - std - 1` | DST end hour boundary untested |
| 1253 | const-tweak | `len(days) == 1` -> `len(days) == 0` (hours intent) | every hours question then adds the `fact_not_in_pack` refusal and no test fails: the hours-answer path's refusal set is not pinned |
| 1292 | const-tweak | `n != nums[-1][0]` -> `n != nums[-0][0]` | a second number is compared with the FIRST number heard instead of the last; untested |
| 1293 | const-tweak | `if i else 0` -> `if i else 1` | first character of the turn excluded; near-equivalent |

### src/call_summarizer.py (sample of 30; lane lines marked L)

| line | operator | mutant | note |
|---|---|---|---|
| 69 L | const-tweak | `MAX_TURNS = 400` -> 401 | bound untested at its edge |
| 375 | const-tweak | `m.start() - 60` -> `- 59` | rejected-number lookback boundary untested |
| 494 L | const-tweak | `sorted(lex.HESITATIONS, ..., reverse=True)` -> `reverse=False` | longest-first alternation order untested |
| 544 | const-tweak | `x[m.end(1):]` -> `x[m.end(0):]` | text after the name group vs after the whole match; untested |
| 574 L | const-tweak | `len(text) <= 2 * keep` -> `3 * keep` | `_edges` cut point untested |
| 677 | cmp-flip | `c >= LOW_CONFIDENCE` -> `c > LOW_CONFIDENCE` | a 911 reading at exactly 0.6 confidence is untested |
| 701 | const-tweak | `if callback != consent[0]` -> `consent[1]` | the `callback_from_consent_question` note is then added on every consent callback, also when the callback already equals the consent number; no test fails |
| 728 | cmp-flip | `need in ("spam_call", ...)` -> `need not in (...)` | the "could not be heard clearly; review the recording" action for spam / wrong number / silence / unclear calls is not pinned by any test |

## Reproduce

```bash
python3 devtools/mutation_harness.py run --root <checkout at cd68237> --copy services/service-py --copy fixtures \
  --target services/service-py/src/call_summarizer.py --workdir services/service-py \
  --test-cmd "<venv>/bin/python -m pytest -q -x -p no:cacheprovider --tb=line tests/test_voice_brain.py \
  tests/test_call_summarizer.py tests/test_f1b_paging.py tests/test_f1b_wiring.py tests/test_caller_brief.py \
  --deselect <the 4 node ids above>" --env PYTHONPATH=src:tests --timeout 420 --max-mutants 30 --seed 1 \
  --report out.json --summary out.txt
```

Same seed, same source and same caps give the same mutants in the same order with the same ids.
