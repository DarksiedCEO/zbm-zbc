# Mutation check: Lane F (front desk consent side), builder head a2aeaec + tester tests from 267a547

Run by Lane M (eng-mutation-1) with `devtools/mutation_harness.py` on Dec 9 2026, read-only, in a temporary
detached worktree of `claude/rr-frontdesk-consent-1-20261208` at `a2aeaec` (the builder's head when the Lane F
run began), removed afterwards. On the coordinator's instruction the Lane F tester's three test files were copied in
unchanged from `claude/rr-frontdesk-consent-2-20261208` at `267a547`: `tests/test_lane_f_e2e_http.py`,
`tests/test_lane_f_failclosed.py`, `tests/test_lane_f_replay.py`. No lane code or test was changed or committed.
A survivor is a planted defect that every selected test still passes with: a test gap or an equivalent mutant. Lane
M lists them; the lane decides which is which.

## How it was run

- Tests: `tests/test_frontdesk_lane_f.py tests/test_lane_f_e2e_http.py tests/test_lane_f_failclosed.py
  tests/test_lane_f_replay.py tests/test_consent_keeper.py tests/test_textback.py tests/test_review_queue.py
  tests/test_caller_brief.py tests/test_transfer_router.py`, as `python -m pytest -q -x -p no:cacheprovider
  --tb=line ...` from `services/service-py`, `PYTHONPATH=src:tests`, venv from `requirements.txt`.
- Deselected (they fail without a mutant on a2aeaec: open finding F-02 / question Q5, waiting on a ruling):
  `test_lane_f_failclosed.py::test_lane_f_skew_send_stamped_before_an_opt_out_already_received_is_blocked` and
  `test_lane_f_failclosed.py::test_lane_f_skew_stop_stamped_in_the_future_still_blocks_now`. The baseline with these
  two deselected exits 0 (1,466 tests in the selection before deselection).
- Copied into the private tree: `services/service-py` and `fixtures`. `--seed 1`, `--timeout 480` s, `nice -n 10`,
  `/tmp/zbm-suite.lock` held per mutant only. Killed codes 1 and 2.
- frontdesk.py: run locally on the shared box, 40 of 254 (seeded sample); it waited 2,263 s for the lock in total.
- consent_keeper.py: the local run (cap 25) was cut off by the 2-hour limit after 14 mutants and is superseded.
  It was re-run on GitHub's free runners through the Lane CI mutation mode (`MUTATION=... remote_test.sh`,
  harness pinned at 304f569, run 48295333287): cap 40 of 312, seed 1, 10 shards, per-mutant timeout
  max(60 s, 5 x baseline), the same tests and deselects. All 10 shards finished and agree on the target and the
  selection. To do that, the commit under test was a throwaway branch `claude/rr-mutation-1-f-20261209` @
  `724d95b`: a2aeaec plus the three tester files, copied unchanged. It is not for merge.

## Raw counts

| module | target sha256 (12) | generated | run | killed | survived | timeout | error | score* |
|---|---|---|---|---|---|---|---|---|
| src/frontdesk.py | 75c475d5264b | 254 | 40 | 31 | 9 | 0 | 0 | 0.78 |
| src/consent_keeper.py | f78a19a05044 | 312 | 40 | 27 | 13 | 0 | 0 | 0.68 |

*score = (killed + timeout) / (killed + timeout + survived). Target files were unchanged after each run.

## Survivors

### src/frontdesk.py (new file in this lane: every line is a lane line)

| line | operator | mutant | note |
|---|---|---|---|
| 52 | const-tweak | `OPT_IN_SKEW_SECONDS = 60` -> 59 | the F-02 skew allowance is not tested at its edge (a consent 60 s before vs 59 s) |
| 208 | const-tweak | `round(..., 3)` -> 4 on `effective_ms` | timing precision; likely harmless, list as equivalent with a reason or pin it |
| 224 | raise-remove | `raise FrontDeskError(422, "FD_EVENT_UNREADABLE")` (opt-in without a datetime `occurred_at`) -> `pass` | no test sends an opt-in without a readable `occurred_at` and checks the 422 |
| 253 | return-falsy | `_suppressive`: `staff_review` with ruling `opt_out` -> `False` | a reused event id carrying a staff-review opt-out ruling is not tested to be kept (under the derived id); opt-out evidence path, worth a test |
| 294 | const-tweak | evidence ids `history[i][0]` -> `history[i][1]` | the evidence ids returned with a send decision are not checked |
| 320 | const-tweak | `unread_replies` `"text": u[1]` -> `u[0]` | consent view's unread reply text is not checked |
| 366 | const-tweak | missed_call caller refusal `403` -> `402` | the wrong-caller refusal status code is not pinned at this method |
| 379 | const-tweak | `round(..., 3)` -> 2 on textback `effective_ms` | timing precision; as line 208 |
| 421 | return-falsy | `no_window_within_14_days` record -> `{}` | the "no quiet-hours window within 14 days" outcome is not tested |

### src/consent_keeper.py (lane lines: 51-55, 65, 343-345, 387-389, 393-398; no survivor is on a lane line)

| line | operator | mutant | note |
|---|---|---|---|
| 75 | const-tweak | `T_LIMIT = 10 ** 18` -> `9 ** 18` | the event-time bound is not tested at its edge |
| 76 | const-tweak | `_ORDER["opt_in"] 0` -> -1 | same-instant ordering of an opt-in vs a staff review is not pinned |
| 76 | const-tweak | `_ORDER["carrier_opt_out"] 2` -> 3 | a carrier opt-out at the same instant as a send could sort level with the send: the same-instant order between suppression and a send is not pinned (relevant to F-02) |
| 76 | const-tweak | `_ORDER["number_reassigned"] 2` -> 3 | as above for a reassigned number |
| 77 | const-tweak | `_ORDER["send_attempt"] 3` -> 2 | a send at the same instant as a carrier opt-out or a reassignment is not tested to come after them |
| 77 | const-tweak | `_ORDER["send_attempt"] 3` -> 4 | probably equivalent (only the relative order matters) |
| 167 | bool-flip | `_strip_invisible`: variation-selector ranges `or` -> `and` | no test hides an opt-out word behind a variation selector (U+FE00-FE0F, U+E0100-E01EF) |
| 170 | const-tweak | `_STRENGTH["unrecognised_reply"] 1` -> 2 | relative strength of reasons is only partly pinned |
| 171 | const-tweak | `_STRENGTH["opted_out"] 5` -> 6 | ties opted_out with carrier_opt_out; which reason is reported when both hold is not pinned |
| 295 | const-tweak | `_within_one_edit`: `a[diff[1]] == b[diff[0]]` -> `b[diff[-1]]` | breaks the transposition case, so a swapped-letter STOP ("sotp", "stpo") is no longer a possible opt-out, and no test fails |
| 303 | cmp-flip | `2 < len(key) < 6` -> `<= 6` | equivalent: a key one edit from "stop" has at most 5 characters |
| 373 | raise-remove | opt_in with a non-text `consent` is no longer refused | no test sends `consent` as a number or object |
| 465 | const-tweak | `rec.carrier_blocked = True` -> False on carrier_opt_out | the flag can be left unset with no test failing; `_suppress` still blocks, so check what carrier_blocked guards (e.g. START not restoring after a carrier opt-out) |

The superseded local partial (14 mutants of a cap-25 sample, a different selection) survived on lines 76, 77, 167,
170, 295 and others of the same kind. It adds nothing that the run above does not already show.

## Reproduce

```bash
python3 devtools/mutation_harness.py run --root <checkout at a2aeaec with the 3 tester files copied in> \
  --copy services/service-py --copy fixtures --target services/service-py/src/frontdesk.py \
  --workdir services/service-py --test-cmd "<venv>/bin/python -m pytest -q -x -p no:cacheprovider --tb=line \
  <the 9 test files above> --deselect <the 2 skew node ids>" --env PYTHONPATH=src:tests --timeout 480 \
  --max-mutants 40 --seed 1 --report out.json --summary out.txt
```
