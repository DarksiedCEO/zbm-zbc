# Coupon-code leak tracker (Lane L, `coupon-leaks-v1`)

Read-only. Uses only order fields the store connector already reads (`ORDERS_QUERY`: each order's `createdAt`,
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
    (a new finding id re-claiming the same uses' dollars). Under the default rolling 60-day store read a long
    surge's finding keeps its onset id until about 32 days after onset, then goes silent.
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
  use in the read, so the baselines change between scans and the figure of one finding id moves with them. When
  the onset rolls out of judgement the episode goes silent (above). Residual, measured (eng-leak-36, 300 random
  single surges, daily 60-day reads over 80 days): 6 of 300 still show two ids over overlapping days (was 190),
  all where a block's verdict sits on the rate threshold and the rolling whole-history baseline flips it, or where
  an episode splits in two the same way; never more dollars than recorded (was 5 of 300). Removing it needs a
  fixed-length reference before each block (Lane Q's rule), a change to this spec's baseline: open.
- The partial first day of a code's history counts as a full baseline day (at most one day in 21 or more; the
  4x multiple dwarfs it). Stated, not corrected.
- Shopify field meanings are from ADR 0020 S12-S18 and Lane D's `sandbox_store/plan.py`; nothing new was read from
  shopify.dev tonight (no web tools).
- orchestrator-go does not call this route yet (`docs/rr/wiring-lane-l.md` lists the edits), and its ledger
  allow-list does not know entity type `discount_code`.
- `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` requires the e-commerce agents' classes to
  equal `LeakCategory` exactly, so the new `coupon_leak` category fails it. The test is not edited; the question is
  in `/home/claude/briefs/coupon-questions.md`.
