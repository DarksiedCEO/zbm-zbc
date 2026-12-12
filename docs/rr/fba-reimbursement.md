# Amazon FBA reimbursements (`fba-reimbursement-v1`), Lane P, Dec 9 2026

Read-only Revenue Recovery check: units and money Amazon may still owe a merchant that sells through Fulfillment by
Amazon (FBA). Z Best Media sells on Amazon as well as Shopify and TikTok Shop; recover-before-acquire means checking
what is already owed before spending to find new revenue.

**There is no Amazon connector.** None exists in the repo (searched for `amazon`, `fba`, `sp-api`, `seller central`
on base 87e98a58: only comments saying the schema is platform-agnostic), and no live call is allowed. So this check
reads a **file the merchant exports from Amazon Seller Central** and sends to the route. A connector is proposed, not
built: `docs/adr/drafts/PROPOSED-amazon-fba-reimbursement-connector.md`.

Code: `services/detection-py/src/agents/fba_reimbursement.py` (rules), `src/agents/_fba_rows.py` (reading the file),
`src/zbm_schema/fba.py` (the file and rule models). Route: `POST /agents/fba-reimbursement/detect`. Report:
`rr_report.build_report(scan, fba_reimbursement=<route answer>)`, CLI `devtools/rr_report.py SCAN.json --md OUT.md
--fba FBA.json`. Wiring: `docs/rr/wiring-lane-p.md`. Questions: `/home/claude/briefs/fba-questions.md`.

## Switch (default OFF)

`RR_FBA_REIMBURSEMENT_ENABLED=1` on detection-py (exactly `1`; anything else is off). Off, the route still validates
the body and answers 200, but reads no row and returns no finding; its coverage note says **NOT COVERED** ("the FBA
reimbursement check is switched off (RR_FBA_REIMBURSEMENT_ENABLED is not 1)") for the check and each rule. Nothing
else in the service changes: no other route, snapshot, scan or report is touched, and a report built without the
FBA answer is exactly what it was before this lane.

Why the route exists when off (instead of a 404): every POST route must be in the body-limit table, and the existing
test `tests/test_body_limits.py::test_worst_case_legal_batch_is_accepted_on_every_route` posts the worst-case legal
body to every route expecting 200. A 404 when off would fail that test, and its expectation is not ours to change.

## Accepted file (`POST /agents/fba-reimbursement/detect`)

```json
{
  "client_id": "acme",
  "rows":    [ {"report": "inventory_adjustments", "record_id": "...", "date": "2026-09-01", ...}, ... ],
  "reports": [ {"report": "inventory_adjustments", "period_start": "2026-08-01T00:00:00Z",
                "period_end": "2026-11-30T23:59:59Z", "row_count": 8}, ... ],
  "rules":   { "lost_wait_days": 30, ... }
}
```

- `rows`: at most 1,000 (the service's batch cap), every report together. Each row names its `report` and carries
  only the cells that report uses, as **text** (as in the exported TSV). Every cell is bounded.
- `reports`: one header per report: the period the export covers and the number of rows the export held
  (`row_count`, up to 10,000,000). Two headers for one report, a period that ends before it starts, a period that
  starts before 2000-01-01T00:00:00Z or ends at or after 2100-01-01T00:00:00Z, or a period that ends in the future
  (more than 60 s) is a 422. (Red team Dec 11, rt-gremlin: a period in year 0001 overflowed the rules' date
  arithmetic into a 500. Behind the schema, a rule whose window cannot be computed is NOT COVERED, never a crash.)
- **Strict envelope**: an unknown key anywhere (a `customer_comments`, `buyer_name`, `product_name` column, or an
  `as_of`) is a 422 naming it. No customer field can enter (the same rule ADR 0020 S11 sets for the Shopify
  connector). The converter must drop such columns before sending.
- **Lenient rows**: a row that cannot be read does not fail the request. It is counted with a short reason (the row's
  position and what was wrong, never the cell's content), and its report becomes **unusable**.

A report is **usable** only when it has a header, every one of its rows was read, no two different rows share one
record id, two rows of `sku_values` do not give one SKU two values, and the rows received equal the header's
`row_count`. Otherwise every rule that needs it is NOT COVERED, with that reason. An identical row sent twice is
counted once (`left_out.duplicate_row`) and does not make the report unusable.

**Canonical events** (round 5, Dec 11 2026; red team on 7354ffd H1-H3, coordinator: STRUCTURAL, redesign). One
layer, `_fba_rows.canonical_events`, runs once after the file is read and before any rule; it is the only owner of
deduplication and netting, and the rules receive only its events (round 6: the rule functions take the canonical
events object and nothing else; it holds report views (usable, why, header, left-out counter) and events, and no
reference to the raw rows or the reads, so the guarantee comes from the types; `tests/test_lane_p_r6_merge_ambiguity.py`
walks the object graph and checks the signatures, and a source check remains as a second line). Before round 5 the re-keyed-copy rule lived inside P3 only, while netting, P1 and P2 counted every
copy as its own event: a copy of a fully reversed payment escaped the reversal and lent P1 $30.00 a unit (H1; $500
billion at the schema's limits), a copy of a reversal row was netted twice (H2), and one event dated once with its
UTC instant and once with its local date counted twice (H3).

- **Copies.** Rows of one report alike in content may be one event that an export or converter re-keyed; the file
  cannot tell. They become one event that keeps every row as a copy. Content compared: a loss: FNSKU (under the SKU
  key), units, kind (the SKU is not compared); a found record: FNSKU, units; a payment (reimbursement that is not a
  reversal): SKU (under the SKU key), cash and inventory units, amount, currency (**record id, FNSKU, order id and
  reason are not part of a payment's identity**, as review round 4 approved for P3); a reversal: the canonical
  payment it leads to, cash and inventory units, amount, currency; a refund line: order, SKU, units, amount,
  currency; a return: order, SKU, units. The record id is never compared.
- **Dates.** Rows are one event only when their dates may be the same day. A date-time in UTC stands for its whole UTC
  calendar date (as before: copies on one UTC date are one event, whatever the time of day). A **date-only** cell D
  may be D in any offset from -12:00 to +14:00, i.e. any instant from D 00:00 at +14:00 to D+1 00:00 at -12:00. A
  date-time with another offset (**local**) also stands for its wall-clock time read in any such offset (an export
  may have got the offset wrong). Rows whose spans overlap, directly or through other rows, are one event. So a
  date-only day merges with UTC rows of the day before and after it, and with date-only days up to two days away;
  exact UTC instants on two UTC dates never merge.
- **When a merge is used (events with no reversal).** A loss adds to P1 once (and only when every copy is dated in
  the judged window); a refund line adds to P2 once (same window rule); a payment gives P3 at most one figure; every
  copy of a found record and of a return subtracts, and every copy of a payment subtracts the units it paid, each
  under its own FNSKU, order id and SKU. Whatever the rows really are (copies of one event, separate "twin" events,
  or a mix along a chain of merged dates), each merged effect that adds is at most what the rows add one by one, and
  each effect that subtracts is at least what the real events subtract, so for events with no reversal a merge
  never raises a figure (P1's amount per unit is the same for every copy; a merged spelling can only withhold it).
  Chains (A~B~C where A and C would not merge on their own) are kept for these events for the same reason.
- **When it fails closed: a reversal meets a merge** (round 6, red team F1-F3 on 4b7188b, coordinator: STRUCTURAL).
  A reversal turns the direction around: it raises P1 and P2 (units taken back) and lowers P3 (money taken back).
  Round 5 netted a reversal once against the merged payment, so it took units back from every copy (F1: P1 $120.00
  where at most $60.00 was owed; $999,999,997.00 against none at scale; $150.00 through a four-day chain), netted two
  separate alike reversals once (F2: P3 $140.00 for $70.00, and the inconsistent-reversal rule bypassed), and let an
  exact copy of a reversal bridge two reversals (F3: P3 $70.00 on units taken back). Now: when a canonical payment
  has any reversal and the payment or any of its reversals is a merge of more than one row (a chain included), the
  payment is **ambiguous**. No reading is picked: its money and units are unknown for every rule (P1, P2, P3 and the
  consistency check), it is counted once as `reimbursements.left_out.reversal_merge_ambiguous`, and it never
  contributes a figure: no FNSKU any copy names is judged by P1, no order and SKU it reimburses is judged by P2, and
  P3 gives it no figure. Each rule so affected says "PARTLY COVERED: ... (reversal_merge_ambiguous) ..." in its
  reason and the overall reason starts "partly covered". **Cost: lower coverage**: those entities show nothing
  rather than a figure that could be too high. A single-row payment whose reversals are single rows keeps the exact
  netting below; a reversal applies only to the payment it names.
- **Reversals** are attached to the canonical payment they lead to. A reversal of a reversal, a reversal in another
  currency and an inconsistent reversal (of a payment that is not ambiguous) are read as below.
- **Counted**, in each report's `left_out`, every copy after the first where the event counts once:
  `possible_duplicate_loss` (inventory adjustments), `possible_duplicate_reimbursement` and
  `possible_duplicate_reversal` (reimbursements), `possible_duplicate_refund` (refunds). A P3 finding whose payment
  had copies says so in its text.
- **Disclosed limit (accepted under-claim, the same posture as round 4's):** real separate events alike in every
  compared cell, on dates that may be one day, count once: two equal losses of one FNSKU on neighbouring days (in
  date-only files, up to two days apart, and a chain of such days), two genuinely separate payments that match on
  every money cell even when they name different orders or FNSKUs, two equal refund lines (P2 already counts the
  largest single line, so only its text changes). P3 then shows one shortfall where there were two; P1 shows fewer
  lost units. Where a reversal meets a merge, the entities touched show nothing (see above). Rows that differ in
  any compared cell, or whose dates cannot be one day, count separately. Rows that keep **one record id** with
  different cells (other date text included) are still a conflict: the report is unusable and every rule that needs
  it is NOT COVERED.

### Cells per report

Seller Central report and column names below are **from memory, unverified: needs a docs check** (no web tonight).
The converter from the exported TSV to these rows is not built (question Q-P4).

| `report` | Seller Central report (unverified) | Required cells | Optional cells |
|---|---|---|---|
| `inventory_adjustments` | Inventory Adjustments (FBA Inventory) | `record_id` (transaction-item-id), `date` (adjusted-date), `fnsku`, `quantity` (units, >= 1), `reason` | `sku` |
| `reimbursements` | Reimbursements (Payments) | `record_id` (reimbursement-id), `date` (approval-date), `fnsku`, `quantity_cash` (quantity-reimbursed-cash), `quantity_inventory` (quantity-reimbursed-inventory), `amount` (amount-total), `currency` (currency-unit) | `sku`, `amazon_order_id`, `reason`, `original_reimbursement_id` |
| `customer_returns` | FBA Customer Returns | `record_id` (license-plate-number or a row id), `date` (return-date), `amazon_order_id` (order-id), `sku`, `quantity` | `fnsku`, `reason` |
| `refunds` | refund lines of the settlement or transaction report | `record_id` (a unique id per refund line), `date` (posted date), `amazon_order_id`, `sku`, `quantity` (units refunded), `amount` (principal refunded only), `currency` | none |
| `sku_values` | the merchant's own records (not Amazon) | `record_id`, `sku`, `amount` (unit value), `currency`, `reason` (basis) | none |

How each cell is read:

- `date`: `YYYY-MM-DD` (read as 00:00 UTC) or ISO 8601 with an offset (`Z` accepted). A date-time without an offset
  is refused. A date outside its report's period is refused (it means the header and rows disagree). Amazon's time
  zone for date-only cells: unverified.
- Ids (`record_id`, `fnsku`, `amazon_order_id`, `original_reimbursement_id`): the repo's identifier charset
  (`zbm_schema.limits.ID_PATTERN`). `sku`: any text up to 64 characters; shown in finding text as written only when
  it is an identifier, else as `sha256-<16 hex>` (so SKU text never carries a `$` figure, markup or a link).
- An id cell (`record_id`, `fnsku`, `sku`, `amazon_order_id`, `original_reimbursement_id`) holding an `@` (the
  shape of an e-mail address, i.e. customer data) is a **422** naming `rows.<n>.<cell>`, never echoing the value,
  whatever the switch (AEGIS round 1 FBA-T7 for `amazon_order_id`; round 2 T7 residual for every other id cell, so
  an e-mail never reaches a finding's text or entity id). Only the `@` is refused at the envelope; any other
  non-identifier text makes the row unreadable as before (so the route's worst-case body is unchanged). Amazon order
  ids are digits and dashes (`3-7-7`, from memory); no FNSKU, seller SKU or report record id is expected to hold
  an `@` (unverified for seller SKUs, which merchants choose: a seller SKU with an `@` is refused).
- **SKU key** (AEGIS round 1, NEW-7 / FBA-T6): every seller SKU and FNSKU is matched under one key in every rule and
  every report: Unicode NFKC, then case-folded (`_fba_rows.sku_key`; cells are already trimmed). **Whether Amazon
  treats seller SKUs or FNSKUs as case-sensitive is UNVERIFIED (needs a docs check).** The key is used for **units
  and disjointness only**, and can only hide or lower a figure, never make or raise one: a return, found record or
  reimbursement matched under it is subtracted; refund lines under it are never added up (P2); two recorded values
  under one key make `sku_values` ambiguous (P3 NOT COVERED). It never supplies **money** across spellings (AEGIS
  round 2, review `fba_reimbursement.py:263`): P1 uses an amount per unit only when every FNSKU spelling with units
  left has its own USD cash payment (exact spelling), and then the lowest under the key, so the figure is never
  above either reading (one FNSKU, or different ones); otherwise UNKNOWN ("Amazon paid cash in the file only for
  this FNSKU spelled in another letter case"). P3 never uses a recorded value whose SKU is spelled differently from
  the reimbursement's (`left_out.recorded_value_sku_spelled_differently`). A finding names the FNSKU / SKU as first
  written (lowest spelling). Order ids are compared exactly.
- Counts: digits only, up to 9. Amounts: digits with at most two decimals, never negative, at most the money bound.
- `currency`: compared case-insensitively with `USD`. A non-USD row is read (its units still count) but its money is
  never used (`left_out.not_usd` for refunds; `reimbursement_not_usd` for P3).
- `reason` of `inventory_adjustments`: after trimming, lower-casing and turning spaces/dashes into `_`, one of
  `lost_warehouse`, `damaged_warehouse`, `found`, `other`. Anything else refuses the row: an unknown code could be a
  "found" code, and treating it as anything would risk an invented loss. Amazon's own codes (letters such as M, E,
  F, from memory) are mapped by the converter (unverified: needs a docs check).
- `reason` of `reimbursements`: free slug, informational only (no rule depends on it).
- **Reversals** (this file's convention): a `reimbursements` row with `original_reimbursement_id` is a reversal of
  that reimbursement, its quantities and amount being what was taken back, as positive values. How Seller Central
  shows a reversal (negative values? its own reason?) is unverified; the converter must produce this form.
  A reversal's money is netted only in its original's **currency** (code as written, upper-cased): a reversal in
  another currency nets the units only, and makes that reimbursement's money **unknown** (no P3 figure, and no P1
  figure for its FNSKU at all, see P1; counted `left_out.reversal_currency_differs` per canonical reversal and
  `left_out.reimbursement_money_unknown` when P3 leaves it out). AEGIS round 1, FBA-T3 / NEW-1.
- **Inconsistent reversals fail closed** (red team Dec 11, info; review R1, round 5): reversals of one canonical
  payment that together take back more cash units, more inventory units, more money, or **more money per cash unit**
  than the payment paid (taken x paid units > paid amount x units taken) say the file is inconsistent. They never
  raise any figure: the payment's units count **as if those reversals were absent** (more units reimbursed can only
  hide P1 and P2), and its money is **unknown** (counted `left_out.reversal_exceeds_original`; no P1 figure for its
  FNSKU; P3 leaves it out as `reimbursement_money_unknown`, never "kept $0.00"). Chosen over a per-rule clamp because
  it is one rule for every figure: a reversal taking $19.00 a unit back from a $10.00-a-unit payment would otherwise
  raise P3 (it leaves less money kept per unit kept) and P2 (fewer units reimbursed). Before round 5 such a reversal
  that stayed within the totals was netted, and P3 claimed more (red team mode C, 16 seeds).
- **Reversal of a reversal** (AEGIS round 2, review `fba_reimbursement.py:197`): a reversal whose original is itself
  a reversal is **not interpreted** (whether it re-pays or takes back again is unverified). Each such row is counted
  `left_out.reversal_of_reversal` (no longer mislabelled `reversal_without_original`). The money of the chain's
  original becomes **unknown** (no P1 figure for its FNSKU, no P3 figure: `reimbursement_money_unknown`), and its
  units are an upper bound of every reading (round 5): the original's, plus every row further down a chain as if
  it re-paid (direct reversals are not subtracted). More units counted reimbursed can only hide a finding. A chain
  that never reaches an original in the file (or loops) counts each row as `reversal_without_original`; the walk
  along `original_reimbursement_id` links never visits a row twice and is bounded by the number of rows.
- `reason` of `sku_values`: the basis of the value: `manufacturing_cost`, `replacement_cost`, `sale_price`, `other`.

## Overlap analysis (done before building)

Three leaks were asked for; they are built because each can be bounded to money that moved or units the files
document, and because they can be made disjoint:

| Leak | Built? | Why it is disjoint from the others |
|---|---|---|
| P1 lost/damaged in a fulfilment centre, no reimbursement after the window | yes | counts only units with **no** reimbursement and no "found" record (P3 counts units **with** one) |
| P2 refund, return never received, no reimbursement | yes | counts only refunded units not received back and **not** reimbursed against that order; units come from refunds, not from warehouse adjustments (P1) |
| P3 reimbursement below the recorded value | yes | counts only units Amazon **did** reimburse in cash |

Conservative choices that keep them apart (each can only hide a finding, never make one):

- P1 subtracts **every** unit reimbursed for the FNSKU, whatever the reason (a customer-return reimbursement too) and
  every "found" unit at any date, also units reimbursed for a loss outside the judged window.
- P2 subtracts every return received for the order and SKU at any date, and every reimbursement for the order with
  that SKU **or with no SKU**.
- A reversal whose original is not in the file is ignored (the original keeps counting as reimbursed); a reversal of
  a reversal counts an upper bound of units and makes the money unknown; an inconsistent reversal counts units as
  if it were absent and makes the money unknown.

Where they could still touch (recorded, not built around): a unit Amazon records as lost **in the returns flow**
might appear both as a warehouse adjustment and as an unreturned refund; whether Seller Central records it that way
is unverified. The two rules would then value it differently (P1 at the lowest unit amount paid, P2 at the refunded
principal); the report puts them in one check's ESTIMATED column. Question Q-P5.

Other RR lanes: Lane J (refund anomalies) reads Shopify refunds only; an Amazon refund is not in the Shopify store,
so the two never see the same refund. If a merchant fulfils Shopify orders through Amazon (Multi-Channel
Fulfillment), a Shopify refund and an FBA loss could describe one parcel; MCF is out of scope here. Lane N (shipping
and fees) reads Shopify shipping lines; FBA fee overcharges (size tier, weight) are a known FBA leak but not built
(no fee report in the brief, and their arithmetic needs Amazon's fee tables, unverified).

Not built, considered: inbound shipment shortfalls (units shipped vs received; needs the inbound shipment report),
removal orders lost, and the claim deadline (Amazon's window to file a claim; unverified, so no finding is dropped or
marked unrecoverable for age: the finding states the dates instead).

## Rules

Common: a rule runs only when every report it needs is usable. Its window is the **latest start and earliest end**
of those reports' periods, so a reimbursement or return outside what was exported is never assumed absent. The
"files end" date is that earliest end. Findings carry `customer_id` "not-collected" (nothing about a buyer is read).

### P1 `fba_lost_unreimbursed` (entity `fnsku`)

- Needs: `inventory_adjustments`, `reimbursements`.
- Judged: lost or damaged units dated from the window start to (files end - `lost_wait_days`, default **30**; at
  least 1, at most 3,660). If that range is empty, the rule is NOT COVERED ("the files cover N days, less than the
  30-day waiting period"). 30 days stands for the time Amazon takes to find or reimburse a unit on its own
  (unverified: needs a docs check).
- Per FNSKU: left = lost/damaged judged (each canonical loss once, only when every copy is in the window) - found
  (every copy, all dates) - units reimbursed (every copy of every canonical payment, the units it kept net of its
  reversals, all dates, any reason). Flag when left >= 1.
- Figure: left x the **lowest** amount per unit among the USD cash payments of that FNSKU in the file that Amazon
  kept (a payment whose every cash unit was taken back documents none). A payment's amount per unit is what it paid
  per cash unit, rounded down to the cent; a consistent reversal takes back at most that much per unit, so what
  Amazon kept per unit is never lower (AEGIS round 1, FBA-T4, now by construction). **Fail closed** (round 5): when
  the money one payment of the FNSKU kept is unknown (a reversal in another currency, a reversal of a reversal,
  an inconsistent reversal; round 6: inventory-only payments too), that payment may have been the lowest, so the
  lowest is unknown and there is **no figure**, even when another payment is known (before round 5 the others were
  used). A payment whose reversal meets a merge (round 6) makes its FNSKUs not judged at all. **ESTIMATED**, labels
  attributed/low, cause UNCERTAIN. Assumption (in the text): Amazon would pay that again. Never above money that
  moved: the unit amount is Amazon's own lowest kept payment. When Amazon kept no USD cash payment for the FNSKU in
  the file, a payment's money is unknown, or the product is beyond the money bound: **UNKNOWN**, no figure, no
  dollar amount in the text, and the text says which.
- False positives: units reimbursed under another FNSKU, or before the reimbursements report starts; units found
  after the files end; an adjustment code mapped wrongly by the converter.

### P2 `fba_refund_not_returned` (entity `amazon_order`)

- Needs: `refunds`, `customer_returns`, `reimbursements`.
- Judged: USD refunds dated from max(window start, returns report start + `return_before_refund_days`, default
  **30**) to (files end - `refund_return_wait_days`, default **45**). The first bound is there because a customer can
  send an item back **before** the refund: a refund is judged only if the returns report covers 30 days before it.
  45 days stands for the time a customer has to send the item back after a refund (unverified: needs a docs check).
  Empty range: NOT COVERED.
- Per (order, SKU key): left = units refunded (judged) - units received back (all dates) - units reimbursed for
  that order with that SKU or no SKU (net of reversals). Flag the order when any SKU has left >= 1.
- **Units refunded** (AEGIS round 1 FBA-T1; round 2 HIGH `DOUBLE_SPEND fba_reimbursement.py:361`): refund lines of
  one SKU on one order are **never added up**. Units refunded = the **largest single line's quantity**. The file
  cannot tell several lines for one unit (partial refunds, equal or not: two $15.00 parts, thirty $1.00 parts,
  15+15+10) from lines for different units, and how Seller Central writes a partial refund is unverified (Q-P4,
  needs a docs check). Round 1 still added up lines tied at the top amount per unit; one returned unit refunded in
  parts then got a figure (88 of 200 seeded files, worst $30.00); now always none.
  **Documented under-claim (accepted):** when the lines really were different units, units are counted low. Two
  $15.00 lines that were two $15.00 units, one returned: no figure (owed $15.00); neither returned: $15.00 (owed
  $30.00). Under-claiming is allowed; claiming a unit that was not refunded, or was returned, is not.
- Figure: per SKU, units left x the **lowest** amount per unit of any judged refund line, rounded down to the cent
  (one line: principal x left / units, as before); summed over the order's SKUs. Never above what was refunded for
  those units, whichever line they were on. **ESTIMATED**, attributed/low, cause UNCERTAIN. Never above the principal refunded on the order
  (seeded-grid test). Assumption: Amazon reimburses the refunded principal. **UNKNOWN** (no figure, no amount in the
  text) when the principal refunded for those units is $0.00 or the order's sum is beyond the money bound (the text
  says which). Non-USD refunds: not judged, counted. A refund line with no unit is refused when the file is read
  (`quantity must be at least 1`, refunds report partial, P2 NOT COVERED); should one ever reach P2 it is left out
  and counted `refunds.left_out.refund_without_units`, never divided by (C2, Dec 11 mutation hardening).
- **Empty returns report** (AEGIS round 1, FBA-T5): when the `customer_returns` header declares 0 rows and at least
  one refund is judged, P2 still runs but is **partly covered**: its reason and the check's reason say "PARTLY
  COVERED: the customer returns report holds no row ...", the overall reason starts "partly covered" (never "every
  rule ran"), and the client report marks the check "partly". (NOT COVERED was not chosen: existing tests require
  P2 figures for files whose only refunds have no return rows; founder call, see Q-P6.)
- **Returns report of other orders only** (AEGIS round 2, info `fba_reimbursement.py:424`): when refunds are judged
  and **no** return row matches any judged refund (same order and SKU key), the returns report says no more about
  them than an empty one, so P2 is disclosed the same way: "PARTLY COVERED: no row of the customer returns report is
  for a judged refund (same order and SKU) ...", overall "partly covered", report "partly". One matching return row
  is enough for full coverage. The figures are unchanged (honest as "refunded and not seen back").
- False positives: a refund given deliberately without a return (a seller-granted "returnless" refund, which Amazon
  does not reimburse); a return received under another order id; a return still in transit.

### P3 `fba_below_recorded_value` (entity `reimbursement`)

- Needs: `reimbursements`, `sku_values`.
- Per canonical payment (a reimbursement that is not a reversal, its copies counted once; the finding names its
  lowest record id) with cash units kept >= 1, USD, a SKU, and a recorded value of that SKU whose
  basis is in `rules.value_bases` (default **manufacturing_cost, replacement_cost**; sale price left out because it
  holds the merchant's margin, which Amazon's policy may not pay; question Q-P3): shortfall = recorded value x cash
  units kept - money kept. Flag when shortfall >= `min_shortfall_usd` (default **$1.00**; a cent of rounding is not a
  leak). `rules.value_bases` must name at least one basis (an empty list is a 422); rules holding none compare
  nothing, so P3 is then NOT COVERED ("no recorded-value basis to compare"), never covered (C5, Dec 11).
- Figure: the shortfall, exact. **ESTIMATED**, attributed/low, cause NAMED. Assumption: Amazon's policy pays the
  recorded value on that basis. The recorded value is the merchant's, not Amazon's: this is the one figure in this
  check that is not bounded by money Amazon moved, only by the merchant's own documented value (question Q-P3).
- Left out, counted under `reimbursements.left_out`: `reimbursement_not_usd`, `reimbursement_money_unknown`
  (reversed in another currency, a reversal of it reversed, or an inconsistent reversal), `reversal_merge_ambiguous`
  (round 6: a reversal meets a merged row; never a figure, and the check is PARTLY COVERED), `reimbursement_without_sku`, `no_recorded_value`,
  `recorded_value_sku_spelled_differently`, `recorded_value_not_usd`, `value_basis_not_compared`, and
  `beyond_money_range` (recorded value x units above the money bound: never a failed request, never silently
  dropped).

### Dollar figures, all rules

Decimal only; every figure rounded **down** to the cent. Only ESTIMATED and UNKNOWN: nothing in this check is
OBSERVED or quotable (the file is the merchant's export, not read from Amazon, and not on the ledger). The figures of
the three rules are of one class and claim disjoint units, so the report adds them in the check's ESTIMATED column
as it does for every check; nothing is ever added across classes and nothing is projected to a year.

## Coverage note (in the route's answer)

```json
"coverage": {"agent_id": "fba-reimbursement-v1", "client_id": "acme", "covered": true, "why": "partly covered: P2 ...: NOT COVERED (...)",
  "checks":  {"fba_lost_unreimbursed": {"covered": true, "why": "judged units lost or damaged from ... to ..."}, ...},
  "reports": {"refunds": {"declared": 7, "received": 7, "read": 7, "usable": true, "why": "...",
                          "period_start": "...", "period_end": "...", "left_out": {"not_usd": 1}}, ...}}
```

`covered` is true when at least one rule ran; the report then shows "partly — ..." when another did not. When no rule
ran, the check is NOT COVERED with every reason. `client_id` is the tenant the file was read for (also when the switch
is off): `rr_report` refuses an answer whose `client_id` is not the report's client, even with no finding (AEGIS
round 1, FBA-T2).

## In the client report

With the route's answer attached (`build_report(scan, fba_reimbursement=answer)` or the CLI's `--fba`):

- a row "Amazon FBA reimbursements" in "Checks run" (`yes`, `partly — why`, or `NOT COVERED — why`), with the
  ESTIMATED total of its figures and the count without a figure;
- a table of the three rules, each covered or NOT COVERED with its reason;
- under "What we looked at", each report: rows read / received / declared, period, used or NOT USED with the reason,
  and what was left out;
- each finding headed by its entity ("FNSKU", "Amazon order", "Amazon reimbursement") and marked "From the Amazon
  files you exported; not on ZBM's evidence ledger"; none is quotable; no projection;
- under "Evidence", a line saying the FBA findings are not on the ledger and not tied to the snapshot.

`build_report` refuses (ReportInputError) an answer for another client, from another agent, with an OBSERVED or
MODELED finding, a finding from a rule its own note marks NOT COVERED, a coverage note without the three rules or
whose `covered` disagrees with them, a finding listed twice, or a scan whose coverage note already lists the check.

## Known limits

- **Parked for Andre's docs check (round 5, unverified: needs a docs check):** whether real Seller Central exports
  ever re-key a row's id, write local date-only dates, or repeat reversal rows. The canonical layer assumes they may
  (the cost is the under-claim under "Canonical events"); if none of them happens in real exports, the merging
  rules could be narrowed. Not decided here (questions Q-P8, Q-P9 in the lane's question file).
- **Totals are per request** (review R2, round 5). Each request is judged alone; nothing is kept between requests,
  and no cross-request state is built. A file sent as two requests (two "pages", each with its own headers and row
  counts) can give a page a figure the whole file would not (red team `order_pages.py`: a loss in page 1 and the
  reimbursement that settles it in page 2: P1 $50.00 on page 1, $10.00 for the whole file). Finding ids come from
  content: a P1 finding's id from the FNSKU as written (lowest spelling), P2's from the order id, P3's from the lowest
  record id among the payment's copies (`compute_finding_id`), so the same rows in two requests give the same ids
  and downstream can merge them (`tests/test_lane_p_r5_canonical.py`). A copy spelled or keyed differently in each
  page can still give two ids; the totals of two requests must never be added.
- **1,000 rows per request**, every report together (the service's batch cap and the body-limit test's shape). A
  larger export is not cut: its header declares more rows than arrive, so its rules are NOT COVERED with "N rows
  received of the M the export declared". A real FBA seller's quarter can exceed this (question Q-P2).
- The report needs a Shopify store scan to attach to (rr_report is built around one): an Amazon-only merchant cannot
  get a report yet (the PROPOSED ADR covers that).
- The findings are not on the evidence ledger and do not pass through `/correlation/overlaps` (orchestrator-go does
  not run this check; its `ledger_record.go` entity types do not list `amazon_order`, `fnsku` or `reimbursement`).
- `zbm_schema.LeakCategory` gains `fba_reimbursement`, which fails the existing test
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` (question Q-P1; the test is not edited).

- **AEGIS round 1 residuals** (Dec 9 2026; (a) and (d) closed in round 2): (a) ~~equal-part partial refunds are
  read as separate units~~ closed: lines are never added up (under-claim documented under P2); (b) a reimbursement that names no order is not subtracted by P2, so P2 and P3 could both touch one unit if Amazon
  reimburses a customer-return unit without the order id (pre-existing design; whether Seller Central ever omits it
  is unverified); (c) Q-P5 (P1 + P2 on one unit lost in the returns flow) is **not** closed by the SKU key: P1 is
  keyed by FNSKU warehouse adjustments and P2 by order refunds, and nothing in the file links the two; (d) ~~only
  `amazon_order_id` refuses an `@`~~ closed: every id cell does. Q-P6: should an
  empty returns report make P2 NOT COVERED instead of partly covered (and should an empty reimbursements report do
  the same for P2)?

- **AEGIS round 2 open states** (Dec 9 2026, recorded, not fixed): Q-P5 unchanged (P1 $7.00 + P2 $30.00 on a file
  where the lost unit may be the refunded unit; strict-xfail `tests/test_lane_p_aegis_r2.py::test_r2_q_p5_state_recorded`).
  ~~One loss written under two record ids (overlapping, re-keyed exports) is counted twice (P1 $24.00 = 3 x $8.00).~~
  Closed Dec 11 (red team round, C8): such a loss counts once (see "Re-keyed rows");
  `test_r2_rekeyed_duplicate_adjustment_state_recorded` is no longer an xfail.

- **Review round 4** (Dec 11 2026, ground-truth oracle `oracle2.py`, red-team evidence
  `/home/claude/aegis/rt-2026-12-11/lane-p-e20166e/probes/`): mode B on 43696d1 showed P3 1480 and P1 7 figures above
  the money that moved (reproduced exactly). P3: copies that add or change the order id or re-spell the FNSKU were
  separate P3 entities; both cells are now left out of P3's duplicate key (see "Re-keyed rows";
  `test_c8_copies_that_differ_only_in_order_id_or_fnsku_are_one_p3_figure`). P1 (all 7) and the 114 P3 slips the
  original oracle still showed after that fix: an artifact of the oracle's generator, not of the code. Its mode B
  `residual()` re-timed a copy with the date text's first 10 characters after `harmless()` had re-spelled the date as
  the same instant at -07:00 (2026-08-31 became 2026-08-30T17:00:00-07:00, then 2026-08-30T12:00:00Z), so the "copy"
  fell on the previous UTC day, which the documented rule treats as a separate event. Every one of the 7 P1 and 114 P3
  slips had such a copy. The fixed oracle (`oracle2_r4.py`, sha256 c9cffd86...) keeps the copy's UTC date and changes
  only the time of day, which is what mode B claims to vary; it also counts a generated row the schema refuses (a
  currency cell padded past 8 characters, a 422 at the API, pinned by
  `test_a_padded_currency_cell_past_its_limit_is_a_422_never_a_500`) as refused input, not as a detector crash. The
  fixed oracle still finds the round 4 P3 over-claim on 43696d1 (1381) and planted dedupe bugs. ~~**Residual (disclosed,
  not changed):** an export that writes one copy of an event with its local calendar date and another with its UTC
  date puts them on two UTC dates; P1 and P3 then count them as two events.~~ Closed in round 5 (red team H3): such
  dates may be one day, so the rows are one event (see "Canonical events"; the price is the disclosed under-claim
  there).

## Worked example (the planted file)

`services/detection-py/tests/_fba_fixtures.py` `planted()`, worked by hand. Reports Aug 1 - Nov 30 2026 (returns
from Jul 1). P1 judges losses to Oct 31; P2 judges refunds Aug 1 - Oct 16.

- P1 X00FAKE001: 5 lost + 2 damaged, 1 found, 4 reimbursed (R-1001 2 cash $15.00, R-1002 1 cash $8.00, R-1003 1
  inventory) = 2 left. Lowest unit amount: $15.00/2 = $7.50. **est. $15.00**. The "other" adjustment of 10 is
  ignored. X00FAKE002 lost Nov 10: inside the wait, not judged. X00FAKE003 4 lost, never paid: **no figure**.
  X00FAKE004 2 lost, 2 reimbursed: nothing. X00FAKE005 1 lost, R-1005 reversed by R-1006: 1 left, no cash kept:
  **no figure**.
- P2 order ...0001: 2 refunded $30.00, 1 returned: $30.00 x 1/2 = **est. $15.00**. ...0002: reimbursed by R-1007:
  nothing. ...0003: refunded Oct 25, inside the wait. ...0004: MUG $15.00 not returned, CUP refunded $0.00:
  **est. $15.00**. ...0005: GBP, counted `not_usd`. ...0006: $0.00 refunded: **no figure**.
- P3 R-1001: 2 x $9.00 - $15.00 = **est. $3.00**. R-1002: $9.00 - $8.00 = **est. $1.00** (exactly the minimum).
  R-1004: 2 x $9.00 - $20.00 < 0: nothing. R-1007: $25.00 - $20.00 = **est. $5.00**. R-1008: sale-price basis, not
  compared (`value_basis_not_compared`). R-1009: no value (`no_recorded_value`).
- Report row: 9 findings, est. **$54.00**, 3 without a figure. `clean()` gives none.
