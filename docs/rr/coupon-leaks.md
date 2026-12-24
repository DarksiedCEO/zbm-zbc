# Coupon-code leak tracker (Lane L, `coupon-leaks-v1`)

Reads the store read-only; the detect route records one claim per priced finding on the evidence ledger (section 6).
Uses only order fields the store connector already reads (`ORDERS_QUERY`: each order's `createdAt`,
financial status, test/cancelled flags, `discountApplications` with each code, and the per-line
`discountAllocations`). No new scope, no new query field (ADR 0020 sections 4 and 6). Switch:
`RR_STORE_COUPON_CHECKS_ENABLED=1` on detection-py; default off, and off the snapshot is byte-for-byte what it was.
Wiring: `docs/rr/wiring-lane-l.md`.

## 1. What already exists, and what is new

Read before building: `services/detection-py/src/agents/discount_misuse.py`,
`services/detection-py/src/agents/affiliate_coupon_extension.py`, their tests, ADR 0001 ("Evidence class and
methodology", the Oct 6 2026 fix-wave table rows for both agents), ADR 0020 sections 6 and 8 (H-1, S13-S18), and
`store_connector/translate.py`.

| Candidate | `discount-misuse-v1` | `affiliate-coupon-extension-v1` | What the connector's data allows | Built here? |
|---|---|---|---|---|
| Codes stacking where that should not be possible | **Already caught.** Flags every order with 2+ codes; figure = what the stack gave beyond the single best code (recorded per-code amounts when Shopify recorded them), ESTIMATED under an assumed one-code policy. | no | same order data | **No** — a second detector would duplicate it. |
| A code leaked beyond its audience, shown by a **first-time-customer surge** | no (per order, no history) | no (affiliate click windows only; Shopify order data has no affiliate source, so it is NOT COVERED for stores) | **Not possible.** The connector never reads a customer (ADR 0020 S11 minimisation); every order's `customer_id` is `not-collected`. Telling first-time from repeat buyers needs customer data. | **No** — needs a data change outside this lane's rules. |
| A code leaked beyond its audience, shown by a **usage-velocity break** | no: it looks at one order at a time and never counts a code across orders | no | Yes: every code application and its order's `createdAt` are already read. | **Yes** — the one genuinely new check. |
| A code used **beyond its cap** | no | no | **Not possible.** A code's usage limit lives on the discount itself (`read_discounts` scope), which the connector does not have and may not ask for (ADR 0020 section 4). The velocity break above is the only cap-like signal in order data. | **No** |
| An **expired-looking code still redeeming** | no | no | **Not possible to tell "expired".** Start/end dates live on the discount (`read_discounts`), not on the order. A code that is quiet and then busy again is visible, but that is also a returning seasonal code; without the end date it is not evidence of expiry. A revival with enough earlier use shows up as a velocity break; a revival with no earlier use is not flagged. | **No** (recorded as a limit, not built). |
| **One code dominating** discount dollars | no | no | Computable (sum of recorded allocations per code). | **No** — a store running one promotion normally has one dominant code. Concentration alone carries no leak and no defensible dollar figure, so it would be noise in a client report. |

Result: one new check, the usage-velocity break. Everything else in the candidate list is already caught
(stacking) or cannot be told from the data the connector is allowed to read.

## 2. The rule (velocity break per code)

Input: one `CouponUse` record per (order, code) the snapshot carries (`zbm_schema/coupons.py`), the snapshot's
`taken_at` as `as_of`, and the rule thresholds (`CouponLeakRules`, defaults below).

- Codes are grouped case-insensitively, simple case variants only (`zbm_schema.coupons.code_key`): outer whitespace
  stripped, then each character lower-cased only when it and its lower case are a one-to-one case pair ('S'/'s',
  fullwidth 'Ｓ'/'ｓ', Cyrillic, Greek). No `casefold()` (it merges 'ß' with 'ss') and no NFC (it maps KELVIN SIGN
  U+212A to 'K'): a look-alike code must never land on a real code's history (LL11-F4). Full-width, Cyrillic, 'ß',
  Kelvin, Ohm, dotless 'ı' and dotted 'İ' stay separate codes. Whether Shopify compares codes the same way is
  unverified (needs a docs check; question Q-L3); splitting is the safe side.
- One order counts once per code: rows of one order whose codes differ only in case are one use (their times must
  agree; the recorded amount is kept only when every row carries the same one, else the use adds no dollars). Two
  different rows for one order and one exact code text are refused (422), as before (LL11-F3).
- Days are UTC calendar days. The day of `as_of` is the last day (partial).
- Uses after `as_of`, or more than 400 days before it (`MAX_HISTORY_DAYS`; no store read reaches back that far),
  are ignored.
- For every block of `surge_window_days` consecutive days, the **baseline** is every day of that code's history
  before the block, from the day of its first use in the read. A block is assessed only when the baseline is at
  least `min_baseline_days` long and holds at least `min_baseline_uses` uses (a new code being launched has no
  baseline and is never flagged).
- With `k` uses in the block, `b` uses over `d` baseline days and window `W`: the block **breaks** when
  `k >= min_surge_uses` and `k * d >= min_rate_multiple * b * W` (exact integer arithmetic: the block ran at least
  that multiple of the code's own earlier daily rate).
- **Surge episodes (LL11-F1).** One finding per code per contiguous surge episode, never one per block or per day:
  - Breaking blocks are grouped oldest first; a breaking block that starts at most `surge_window_days` days after
    the previous breaking block belongs to the same episode. **An episode ends** once a full window of consecutive
    block start days (7 by default) passes with no breaking block; a later break starts a new episode.
  - **Onset** = the oldest *hot* day of the episode's oldest breaking block, where a day is hot when its own count
    is at least `min_rate_multiple` times the daily rate before that block (`count * d0 >= multiple * b0`) and at
    least `min_surge_uses / surge_window_days` (surge pace: a lone use in a sparse history is never hot). One always
    exists (the block averages that much on at least one day).
  - **The read's start (LL11-F5).** A block is judged only with `min_baseline_days` and `min_baseline_uses` before
    it in the read, so the days older than every judged block's reach cannot show a breaking block. If one of the
    `surge_window_days` days just before the onset is such a day and may itself be hot (surge pace, and at least
    half the multiple against the reference rate, since its own reference is not in the read), the surge may have
    begun before the read can judge it and the episode is **not reported**: never re-labelled under a later day
    (a new finding id re-claiming the same uses' dollars). The guard is `_silenced` in `agents/coupon_leaks.py`;
    its rules are pinned at their boundaries in `tests/test_lane_l_guard_rules.py`.
  - **One id per surge across reads (C8, eng-leak-45, replaces the earlier disclosed limit).** Each scan is a fresh
    store read, and two reads of one code that start on different days can give different onsets over the same
    days (the Dec 11 red team: an earlier-onset re-claim when the reference rate drops as old days leave the read,
    and residual double ids where a block's verdict flips or an episode splits). The detector keeps no state, so
    an episode is reported only when **no read of the code that starts at or after this read's start reports, or
    could report once newer days arrive, a different onset over any of the episode's days** (`_certified`):
    - this read replays the same decomposition (`_decompose`, the same guard) for every later start it could
      have had: every time-ordered suffix of its uses, so a read that starts part-way through a day is covered;
    - for blocks newer data can still change (the block holding the partial as-of day, and later days) it assumes
      the worst: the newest run may grow down to the as-of day, and a new run may open on the oldest day of such
      a block that is hot already, or on the as-of day, unless the LL11-F5 guard would keep that run out, judged
      with the reach that later read would have (whether a block is judged depends only on older days, so a later
      read judges those newer blocks too);
    - any such onset other than this episode's over any of its days withholds the episode.

    Why this holds by construction: take any two reads that report different ids for one code. The one with the
    earlier start holds every use the other read holds on the days they share (and newer data never moves an
    onset found at a given start: it only adds blocks at the new end). So it replayed the other read's start
    and saw that onset over its own days, or saw that newer data could still create it, and withheld its own
    episode. Newer data can change a read at a fixed start only through blocks holding the partial as-of day or
    later days, and through the reach when the read judges no block yet; both are taken at their worst. Hence
    ids never share a day. Each figure is at most the recorded sole-code dollars of its own episode's uses (the
    excess share is at most 1). So for any ids, the sum of their latest figures, and the sum
    of their largest figures, is at most the dollars recorded on the union of their days. The rule is
    `tests/test_lane_l_c8_money_rule.py`, run across 30/60/90/365-day, truncated 40-60-day, random-time-of-day
    and shuffled-order reads, single surges, two surges and mixed amounts.

    Load: each replayed read of a code is decomposed once and checked against every episode still open, so a
    request costs at most one decomposition per distinct use time plus one per code (pinned by
    `test_c3_each_replayed_read_is_decomposed_once_however_many_episodes`). An episode stops being checked once the
    replayed read's first use is newer than `end + min_baseline_days` days back (`end` = the episode's newest day,
    as a day index): such a read can report, or open later, only onsets at least `min_baseline_days` after its
    first use, so none on the episode's days. Measured (`siphon2.py`, eng-leak-45, head 6f04584, one code, window
    1 / 7 baseline days): 802 uses with 131 episodes 0.198 s; 600 uses with 196 episodes 0.186 s (19.6 s before
    the replays were shared).

    No fixed-length reference is used (that would change this spec's baseline). The cost is that an episode is
    withheld while some later-start read could give its days another id. Most often this is a surge still
    running at the as-of day, where a shorter read could later open the as-of day as a new id. It comes back
    under the same id once no such read exists, and a ledger keeping the latest record per id keeps what it had.
    Example (the LL11-F5 profile, `ll11_f5_replay.py` of the Dec 11 red team, on eng-leak-45's head): one id,
    2026-10-20, reported on scans 1-6 and 12-33, withheld on scans 0 and 7-11, silent from scan 34 (the onset has
    rolled out of judgement); output `IDS ['2026-10-20'] LEDGER_TOTAL 670.90 ... LL11F5_HELD`.
  - The episode runs from the onset to the later of (onset + `surge_window_days` - 1) and its last hot day,
    capped at the as-of day. `period_label` = the onset day (`YYYY-MM-DD`), so the finding id stays the same on
    every later scan while the surge goes on: everything the onset depends on lies wholly before the newest block.
  - The figure is **recomputed for the whole episode** on every scan (each use counted once, never summed across
    days or blocks), so a re-scan updates the same finding instead of adding one. When a surge lasts so long that
    its newest blocks stop breaking (their own baseline now holds the surge days), the episode stops growing and the
    finding stays as it was.

Defaults: `surge_window_days` 7, `min_baseline_days` 21, `min_baseline_uses` 5, `min_surge_uses` 20,
`min_rate_multiple` 4. All are request fields with bounds (422 outside them).

What counts as a use: a code application on an order that is not a test, not cancelled, and whose financial status
is PAID, PARTIALLY_PAID, PARTIALLY_REFUNDED, REFUNDED, AUTHORIZED or PENDING (the code was accepted at checkout).
VOIDED, EXPIRED and unknown statuses are left out and counted.

## 3. The figure (ESTIMATED, never summed with another class)

- Finding: entity `discount_code`, entity id derived from the grouping key itself with no lossy step: the key
  upper-cased when the **key** is plain ASCII and fits an id (one-to-one: an ASCII key holds no upper-case letter),
  else `code-sha256-<24 hex of the key>`. Decided on the key, never on its upper case ('ınvıte'.upper() is plain
  `INVITE`: LL11-F2). The route passes every code key of the request to each per-code call; if two keys' ids would
  still collide, both findings are kept with the longest hash that fits an id (and, past that, the key's rank
  appended), never a 422 for the request; leak category `coupon_leak`; cause certainty **UNCERTAIN** always — a code posted on a
  coupon site and a campaign the store sent itself look the same in order data, and the cause says so.
- Dollar figure: the discount Shopify **recorded** for this code (sum of line `discountAllocations`) on the block's
  uses that are **the only discount on a fully attributable order** (the orders `translate()` analyses: paid, not
  refunded or edited, allocations add up to `totalDiscountsSet`), times the share of the block above the code's
  earlier rate, `(k*d - b*L) / (k*d)`, rounded **down** to the cent, where `k` uses fall in the episode's `L` days
  and `b` uses in the `d` days from the code's first use to the day before the onset. Exact `Decimal` / integer
  arithmetic.
- Stacked orders count as uses but add nothing to the figure: their dollars are already in `discount-misuse-v1`'s
  figure, and the two must never be added for the same dollars.
- Labels: ESTIMATED, `attributed` / `low`. The assumption is stated in the finding: the uses above the earlier rate
  came from outside the audience the code was meant for, and those buyers would otherwise have paid full price. The
  data cannot confirm either half. Never OBSERVED, never quotable.
- No use in the block has an exact recorded amount, or the figure rounds to $0.00: the finding stays, with evidence
  UNKNOWN and no dollar figure (and no `$` in the text).
- The report shows the figure in the ESTIMATED column only and **never projects it to a year**: a surge is an event,
  not a rate.

## 4. Snapshot records and coverage

`store_connector/coupons.py` `translate_coupon_uses(nodes, orders)` builds the records from the same read, only when
the switch is on. Coverage gains `coupon_uses` counts (`uses`, `codes`, `uses_with_exact_amount`, `left_out` by
reason) and `coupon-leaks-v1` as covered. When the read holds more code uses than one detect request takes (1,000),
no records are sent and the check is listed NOT COVERED with that reason: a cut history would invent surges.
A truncated read (oldest orders not read) is fine: each code's baseline starts at its first use inside what was read.

## 5. Known limits (not tested, or not testable here)

- A store's own email or ad campaign looks like a leak. That is why the cause is UNCERTAIN and the figure LOW.
- A code mostly used on stacked orders gets a small or no figure: deliberate, to avoid counting the same dollars
  twice.
- A store read whose window rolls forward (the oldest orders drop out of each day's read) moves each code's first
  use in the read, so the baselines change between scans and the figure of one finding id moves with them (each
  figure stays within the recorded dollars of its own episode's uses). The cross-read check (section 2) removes two
  ids over the same days for reads of one rolling history, but NOT when data arrives late (back-fill): the Dec 11
  red team's own oracle still finds two ids over overlapping days on 11 of 150 seeds (`own_oracle.py 0 150`, DOUBLE
  11). Their dollars are capped by the evidence ledger (section 6), so the sum never exceeds what was recorded
  (OVER 0 through the claim book). The table below is the earlier measurement, which replaced the limit disclosed
  and ruled on before (eng-leak-36: "6 of 300
  still show two ids over overlapping days ... never more dollars than recorded (was 5 of 300)"; the Dec 11 red
  team showed that line understated both the rate and the money). Measured on eng-leak-45's head with the Dec 11
  red team's own harness, unchanged (`rolling_fuzz.py`, sha256 8aa8a49d...; same profiles and seed counts as the
  red team's table; per seed: one code, daily scans, each a fresh read; DOUBLE = two ids over overlapping days,
  OVER = their largest figures summed above the sole-code dollars recorded on the union of their days, OVER_LAST =
  the same with their latest figures):

  | Profile (read, seeds) | c82f4da (red team, `runs/fuzz-*-c82f4da.txt`) DOUBLE / OVER / OVER_LAST | head 6f04584 DOUBLE / OVER / OVER_LAST | head seeds with findings |
  |---|---|---|---|
  | single surge, $10, 60-day, 0-2999 | 82 / 78 / 29 | 0 / 0 / 0 | 2635 (c82f4da 2648) |
  | mixed amounts, 60-day, 0-2999 | 62 / 62 / 16 | 0 / 0 / 0 | 2648 (2652) |
  | two surges, 60-day, 0-1999 | 401 / 400 / 356 | 0 / 0 / 0 | 1901 (1904) |
  | mixed, 90-day, 0-999 | 70 / 67 / 16 | 0 / 0 / 0 | 886 (886) |
  | mixed, truncated 40-60-day, 0-999 | 16 / 16 / 4 | 0 / 0 / 0 | 878 (881) |
  | mixed, 30-day, 0-999 | 0 / 0 / 0 | 0 / 0 / 0 | 804 (808) |
  | mixed, 365-day, 0-599 | 0 / 0 / 0 | 0 / 0 / 0 (six 100-seed runs) | 537 (546) |

  Command (from `services/detection-py`): `python -I -B rolling_fuzz.py . <from> <to> <read days or var> <fixer|mixed|two>`;
  each row is its `RESULT` line (e.g. head, single surge: `RESULT fixer read 60 seeds 0 3000 {'DOUBLE': 0, 'OVER': 0,
  'OVER_LAST': 0, 'SAMESCAN': 0, 'SINGLE': 0, 'with_findings': 2635}`). SINGLE (one id above its own days) is 0 in
  every row on both commits. The red team's 300-seed rows are subsets of these (per-seed deterministic).

  The cost, measured with `coverage.py` (eng-leak-45; same generator and scans), c82f4da against head:

  | Profile (seeds 0-299) | c82f4da: seeds with a finding / scans with a finding (of 39768) | head 6f04584 | scans |
  |---|---|---|---|
  | single surge, $10, 60-day | 273 / 9234 | 271 / 7798 | -15.6% |
  | mixed amounts, 60-day | 279 / 9437 | 279 / 7937 | -15.9% |
  | two surges, 60-day | 287 / 11044 | 287 / 9165 | -17.0% |
  | mixed, 90-day | 280 / 17840 | 280 / 15027 | -15.8% |
  | mixed, truncated 40-60-day | 279 / 6640 | 277 / 5569 | -16.1% |
  | mixed, 30-day | 256 / 1077 | 254 / 715 | -33.6% |

  Command: `python -I -B coverage.py <detection-py dir> <mode> <read> 0 300` (output e.g. `COVERAGE fixer r60 seeds
  0-300 seeds_with_findings=271 scans_with_findings=7798 scans=39768`). Surges are still found (seed counts within
  two of c82f4da's), but on 16-17% fewer scans (34% under 30-day reads; the cause
  of that larger drop was not measured).

  A surge is withheld on scans where a later-start read could give its days another id, mostly while it is still
  running at the as-of day; it comes back under the same id.
- The partial first day of a code's history counts as a full baseline day (at most one day in 21 or more; the
  4x multiple dwarfs it). Stated, not corrected.
- Shopify field meanings are from ADR 0020 S12-S18 and Lane D's `sandbox_store/plan.py`; nothing new was read from
  shopify.dev tonight (no web tools).
- orchestrator-go does not call this route yet (`docs/rr/wiring-lane-l.md` lists the edits), and its ledger
  allow-list does not know entity type `discount_code`.
- `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` requires the e-commerce agents' classes to
  equal `LeakCategory` exactly, so the new `coupon_leak` category fails it. The test is not edited; the question is
  in `/home/claude/briefs/coupon-questions.md`.

## 6. Claims capped by the evidence ledger (C8 by construction; redesign approved Dec 11 2026 20:17 PT)

Why: `detect` is stateless. A read with late-arriving (back-filled) uses, a read that starts earlier, or one cut
part-way through a day can give one surge two onsets, so two finding ids, each with a figure from the same days'
dollars. No per-read check can know what another read claimed; C8 failed twice that way (AEGIS
rt-2026-12-11/lane-l-888b276: `backfill_repro.py 21` over_by=$356.72; `own_oracle.py` OVER on 11 of 150 seeds).

The route reports only through `agents/coupon_claims.py` `ClaimBook.report`:

1. `coupon_leaks.episodes()` finds the episodes (the same ones `detect` turns into findings).
2. The book reads every entry of department `rr_store` after the last one it holds (`HttpLedger.read_events`, pages
   of 10,000, one overall deadline of 20 s checked before each page, so a page already in flight can overrun it by
   its own two 5 s tries; at most 1,000,000 entries held). Entries of event type `rr_coupon_claim`
   are claims; the department's other events (store syncs) are skipped.
3. For each priced finding it records a claim (`ll1 <scope> <finding id> <first day> <last day> <recorded cents>
   <figure cents>`; scope = 40 hex of SHA-256 over client id and code key, so no code text or client name is on the
   ledger; the event id is derived from the summary, so the same claim made again is the ledger's idempotent 200).
4. It reads again and reports each finding with its **effective** figure. Per scope, in ledger order:
   `eff = max(0, min(figure, recorded cents on its days - sum over every other finding id of the largest effective
   figure of that id's earlier claims overlapping those days))`. Every reader computes the same value from the same
   ledger prefix, so a writer racing another is capped by ledger order.
5. A finding left with its whole figure is byte-for-byte `detect`'s. A smaller figure keeps the id and period and
   says "Capped: part of the discount recorded on these days is already claimed by an earlier finding of this code"
   (methodology `coupon_velocity_capped`); nothing left gives no dollar figure (`coupon_velocity_claimed`).

Why it holds (proof in the module docstring, induction on ledger order): for any set of claims with distinct ids,
the sum of their effective figures is at most the recorded dollars on the union of their days. A read's recorded
cents are at most what Shopify recorded on those days, so for any group of ids and any arrival order the largest
figure each id was ever reported with sums to no more than the dollars recorded on their days.

Fail closed: ledger not configured or unreadable, an entry that is not a well-formed claim of this department, a
claim the ledger did not record, the overall deadline, or the size bound: HTTP 503
`{"detail": {"reason": "COUPON_LEDGER_UNREADABLE" | "COUPON_LEDGER_STATE_UNREADABLE" | "COUPON_CLAIM_NOT_RECORDED" |
"COUPON_LEDGER_DEADLINE" | "COUPON_LEDGER_TOO_LARGE", "message": ...}}` and no findings at all. A request with no
surge needs no ledger and answers 200 with no findings.

Kept: the LL11-F5 guard and the cross-read certification (section 2). Tests show C8 holds with the certification
switched off (`test_c8_holds_by_the_ledger_cap_alone_without_the_replay_certification`); it was not removed tonight
because its removal re-pins many lane tests (it also keeps a second id from appearing on most rolling reads).

Measured (eng-leak-45; Dec 11 red team's `own_oracle.py`, unchanged, seeds 0-149, default rules):

| Commit / path | ids | DOUBLE | OVER | OVER_SINGLE |
|---|---|---|---|---|
| c82f4da, `detect` | 333 | 52 | 52 | 0 |
| 888b276, `detect` | 278 | 11 | 11 | 0 |
| this head, `detect` alone (unchanged; not the reporting path) | 278 | 11 | 11 | 0 |
| this head, through `ClaimBook` (the route's path) | 278 | 11 | **0** | 0 |

Not wired: department `rr_store` is detection-py's one write grant (`devtools/ledger_callers.py`); whether that grant
may read its own department through `GET /ledger/entries?department=rr_store` in the deployed ledger is the same
open item as Lane C's `read_events` (same file content). orchestrator-go does not call the route yet.

**Format, recovery and time (integration 8).** The number after `ll` is the entry's format; another format is refused
with `COUPON_LEDGER_FORMAT_UNSUPPORTED` and cannot be voided. A claim entry that cannot be read blocks the book
(`COUPON_LEDGER_STATE_UNREADABLE`). The way out is a void entry, `llv1 <seq> <event id> UNPARSEABLE_ENTRY <operator>`,
that names exactly that entry; it can never name a readable claim, so it never lifts a cap. **It is off:** who may write
one is not decided, the book refuses any void it finds (`COUPON_VOID_NOT_AUTHORISED`), and
`devtools/coupon_claim_void.py` only prints the entry. One deadline covers a whole request: both ledger reads and every
record. All records of a request are checked before the first claim, so a request refused with 422 leaves none.
