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
  (`row_count`, up to 10,000,000). Two headers for one report, a period that ends before it starts, or a period that
  ends in the future (more than 60 s) is a 422.
- **Strict envelope**: an unknown key anywhere (a `customer_comments`, `buyer_name`, `product_name` column, or an
  `as_of`) is a 422 naming it. No customer field can enter (the same rule ADR 0020 S11 sets for the Shopify
  connector). The converter must drop such columns before sending.
- **Lenient rows**: a row that cannot be read does not fail the request. It is counted with a short reason (the row's
  position and what was wrong, never the cell's content), and its report becomes **unusable**.

A report is **usable** only when it has a header, every one of its rows was read, no two different rows share one
record id, two rows of `sku_values` do not give one SKU two values, and the rows received equal the header's
`row_count`. Otherwise every rule that needs it is NOT COVERED, with that reason. An identical row sent twice is
counted once (`left_out.duplicate_row`) and does not make the report unusable.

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
- A reversal whose original is not in the file is ignored (the original keeps counting as reimbursed).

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
- Per FNSKU: left = lost/damaged judged - found (all dates) - units reimbursed (cash + inventory, net of reversals,
  all dates, any reason). Flag when left >= 1.
- Figure: left x the **lowest** amount per unit Amazon kept paid in cash for that FNSKU in the file (each net
  reimbursement's amount / cash units, rounded down to the cent; USD only). **ESTIMATED**, labels attributed/low,
  cause UNCERTAIN. Assumption (in the text): Amazon would pay that again. Never above money that moved: the unit
  amount is Amazon's own lowest payment. When Amazon paid no cash for the FNSKU in the file (or every payment was
  reversed), or the product is beyond the money bound: **UNKNOWN**, no figure, no dollar amount in the text, and the
  text says which.
- False positives: units reimbursed under another FNSKU, or before the reimbursements report starts; units found
  after the files end; an adjustment code mapped wrongly by the converter.

### P2 `fba_refund_not_returned` (entity `amazon_order`)

- Needs: `refunds`, `customer_returns`, `reimbursements`.
- Judged: USD refunds dated from max(window start, returns report start + `return_before_refund_days`, default
  **30**) to (files end - `refund_return_wait_days`, default **45**). The first bound is there because a customer can
  send an item back **before** the refund: a refund is judged only if the returns report covers 30 days before it.
  45 days stands for the time a customer has to send the item back after a refund (unverified: needs a docs check).
  Empty range: NOT COVERED.
- Per (order, SKU): left = units refunded (judged) - units received back (all dates) - units reimbursed for that
  order with that SKU or no SKU (net of reversals). Flag the order when any SKU has left >= 1.
- Figure: per SKU, principal refunded (judged rows) x left / units refunded, rounded down to the cent; summed over
  the order's SKUs. **ESTIMATED**, attributed/low, cause UNCERTAIN. Never above the principal refunded on the order
  (seeded-grid test). Assumption: Amazon reimburses the refunded principal. **UNKNOWN** (no figure, no amount in the
  text) when the principal refunded for those units is $0.00 or the order's sum is beyond the money bound (the text
  says which). Non-USD refunds: not judged, counted.
- False positives: a refund given deliberately without a return (a seller-granted "returnless" refund, which Amazon
  does not reimburse); a return received under another order id; a return still in transit.

### P3 `fba_below_recorded_value` (entity `reimbursement`)

- Needs: `reimbursements`, `sku_values`.
- Per reimbursement (not a reversal) with cash units kept >= 1, USD, a SKU, and a recorded value of that SKU whose
  basis is in `rules.value_bases` (default **manufacturing_cost, replacement_cost**; sale price left out because it
  holds the merchant's margin, which Amazon's policy may not pay; question Q-P3): shortfall = recorded value x cash
  units kept - money kept. Flag when shortfall >= `min_shortfall_usd` (default **$1.00**; a cent of rounding is not a
  leak).
- Figure: the shortfall, exact. **ESTIMATED**, attributed/low, cause NAMED. Assumption: Amazon's policy pays the
  recorded value on that basis. The recorded value is the merchant's, not Amazon's: this is the one figure in this
  check that is not bounded by money Amazon moved, only by the merchant's own documented value (question Q-P3).
- Left out, counted under `reimbursements.left_out`: `reimbursement_not_usd`, `reimbursement_without_sku`,
  `no_recorded_value`, `recorded_value_not_usd`, `value_basis_not_compared`, and `beyond_money_range` (recorded
  value x units above the money bound: never a failed request, never silently dropped).

### Dollar figures, all rules

Decimal only; every figure rounded **down** to the cent. Only ESTIMATED and UNKNOWN: nothing in this check is
OBSERVED or quotable (the file is the merchant's export, not read from Amazon, and not on the ledger). The figures of
the three rules are of one class and claim disjoint units, so the report adds them in the check's ESTIMATED column
as it does for every check; nothing is ever added across classes and nothing is projected to a year.

## Coverage note (in the route's answer)

```json
"coverage": {"agent_id": "fba-reimbursement-v1", "covered": true, "why": "partly covered: P2 ...: NOT COVERED (...)",
  "checks":  {"fba_lost_unreimbursed": {"covered": true, "why": "judged units lost or damaged from ... to ..."}, ...},
  "reports": {"refunds": {"declared": 7, "received": 7, "read": 7, "usable": true, "why": "...",
                          "period_start": "...", "period_end": "...", "left_out": {"not_usd": 1}}, ...}}
```

`covered` is true when at least one rule ran; the report then shows "partly — ..." when another did not. When no rule
ran, the check is NOT COVERED with every reason.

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

- **1,000 rows per request**, every report together (the service's batch cap and the body-limit test's shape). A
  larger export is not cut: its header declares more rows than arrive, so its rules are NOT COVERED with "N rows
  received of the M the export declared". A real FBA seller's quarter can exceed this (question Q-P2).
- The report needs a Shopify store scan to attach to (rr_report is built around one): an Amazon-only merchant cannot
  get a report yet (the PROPOSED ADR covers that).
- The findings are not on the evidence ledger and do not pass through `/correlation/overlaps` (orchestrator-go does
  not run this check; its `ledger_record.go` entity types do not list `amazon_order`, `fnsku` or `reimbursement`).
- `zbm_schema.LeakCategory` gains `fba_reimbursement`, which fails the existing test
  `tests/test_dollar_range.py::test_class_names_are_the_detectors_own` (question Q-P1; the test is not edited).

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
