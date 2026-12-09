# Chargeback and dispute leaks: Revenue Recovery check `chargeback-leaks-v1` (Lane O)

Status: built on branch `claude/rr-leak-17-20261209` (base 87e98a58), **off by default**. Two switches, both needed:
`RR_STORE_DISPUTE_CHECKS_ENABLED=1` on detection-py AND `"dispute_reads": true` on the client's connection entry.
Read-only. It needs a **new scope, `read_shopify_payments_disputes` (PROPOSED)** and two new query forms: see
`docs/adr/0020-amendment-draft-dispute-reads.md`. Wiring: `docs/rr/wiring-lane-o.md`.

Scope note. ADR 0001 "Scope boundary — Tier 3 excluded" lists a "Chargeback & Dispute" agent under Tier 3, gated
behind a Definition-of-Ready pass and evidence of real client demand. The Dec 9 coordinator brief puts it in the leak
lane, so it is built, switched off; whether it ships is Andre's call (Q-O2).

## Overlap analysis (done first; only what is new is built)

| Existing / planned | What it covers | Overlap with this check | Decision |
|---|---|---|---|
| `refund-anomalies-v1` (Lane J, branch `claude/rr-leak-15-20261208`, not in base 87e98a58) | refunds from `totalRefundedSet` / refund records: over-refunds, refund patterns | A chargeback is not a refund in Shopify's order data (unverified: needs a docs check whether a lost chargeback moves `totalRefundedSet`). The one shared case is an order that is refunded AND has a lost chargeback | Built here as CB-2 (the possible double loss), with **no figure** (AEGIS round 1). If Lane J flags the same ORDER, the two findings share the correlation key and the report marks them "do not add". **Open (Q-O9):** Lane J also emits SKU- and discount-code-level figures built from the same refund money; those do not share the order key, so they are NOT marked "do not add" against this check. Not changed here (Lane J untouched); an integration question for the merge |
| `failed-payments-v1` (Lane I, branch `claude/rr-leak-13-20261208`) | orders whose payment never completed | None: a dispute is on a captured payment | Nothing shared |
| `shipping-fee-leaks-v1` (Lane N) | shipping charged below floor, FX | None | Nothing shared |
| `discount-misuse-v1` (main) | stacked codes | Only by sharing an order (a stacked-code order later disputed): different money | Correlation flags the order; figures are never added (tested: planted order 5014) |
| ADR 0001 Tier 3 "Chargeback & Dispute" | planned, never scoped | This is it | Q-O2 |
| ADR 0009 Finance F7/F7l | ZBM's own Stripe disputes (ZBM as merchant) | Different subject: Finance books ZBM's disputes; this reads a client's store | Nothing shared |
| ADR 0020 order fields | `totalRefundedSet`, line items | Reused: whether CB-2 applies (no figure), SKUs for the repeat pattern | Reused, not re-read |

What is new: the dispute summaries on orders, the dispute details, and whether a fulfilment carries tracking.

## What is read (both switches on)

| Field (Admin GraphQL, 2026-10; unverified: needs a docs check) | Used for |
|---|---|
| `Order.disputes { id initiatedAs status }` | which orders have disputes; the GIDs to read |
| `Order.fulfillments(first: 5) { trackingInfo(first: 1) { number } }` | `tracked` / `untracked` / `unfulfilled` / `unknown`; the number is dropped at once |
| `ShopifyPaymentsDispute { id legacyResourceId status type initiatedAt evidenceDueBy evidenceSentOn finalizedOn amount reasonDetails { reason } order { legacyResourceId } }` | the record (via `nodes(ids:)`) |
| `Order.totalRefundedSet`, `lineItems.sku` (already read) | whether CB-2 applies (a refund above zero; never a figure); the repeated-SKU count |

The disputes read are those on **orders created in the read window** (default 60 days; `read_all_orders` for more).
A dispute usually arrives weeks after the order, so a short window misses disputes on older orders; the report says
so on every run.

## The record (`zbm_schema/chargebacks.py`, `DisputeRecord`)

`order_id`, `dispute_id` (`shopify-dispute-<id>`), `kind` (chargeback | inquiry), `status` (needs_response,
under_review, charge_refunded, accepted, won, lost), `reason` (Shopify's reason, unknown values -> `other`),
`amount_usd` (exact cents, null when not USD), `initiated_at`, `evidence_due_by`, `evidence_sent_on`, `finalized_on`
(dates, strict `YYYY-MM-DD`), `order_refunded_usd`, `fulfilment`. Nothing about a person. Extra fields are refused.

Left out and counted (`coverage.disputes.left_out`): disputes on test orders; a second copy of an order in one read.
Unread and disclosed (`coverage.disputes.unread`, report NOT COVERED line): `read_failed`, `over_cap` (more than 250
per sync), `too_many_on_order` (more than 20 readable disputes on one order, any number: the order page is never refused for
it; odd entries do not count toward the 20),
`id_not_readable`, `not_returned` (null or another type from `nodes`), `order_mismatch` (the dispute names another
order, or none), `unknown_value` (status, type or date the connector does not know), `schema_refused`,
`summary_unreadable` (an `Order.disputes` entry in a form the connector does not know: an unknown status text such as
`LOST_V2`, a missing or extra field, not an object). An order whose `disputes` field is missing or not a list is
counted in `coverage.disputes.orders_dispute_list_unreadable` and printed as NOT COVERED; the lists read are counted
in `orders_dispute_list_read` (test orders in neither).

**One odd order never fails the sync** (AEGIS round 1, CB-T2). The two Lane O order fields are parsed leniently into
value-free summaries (`shopify_models.OrderDisputes`, `OrderFulfilments`): the odd value is dropped at parse time and
never echoed; every order is kept; only that order's disputes are disclosed as not covered. The tracking number is
reduced to `tracked` / `untracked` / `unfulfilled` / `unknown` inside the order model, whatever its length (a
non-blank number is `tracked`; a fulfilment list in an unknown form is `unknown`). An odd field that main itself reads
still refuses the page exactly as on main. A dispute listed twice on one order is one dispute: one record, counted
once in `disputes_seen` / `disputes_read`, the repeat counted in `left_out.listed_twice_on_order` (CB-T5). Repeats
are dropped by id at parse time, before any cap and before odd entries are classified; when one copy is readable
and another is not, the readable copy is kept (AEGIS round 2).

## Rules (deterministic; `as_of` = the snapshot's `coverage.taken_at`; one finding per order at most)

An order's disputes are judged together. A rule whose dispute has a USD amount wins over one that has none (CB-3,
then CB-1); otherwise the first rule that applies decides the finding; every other dispute on the
order is named in the cause ("not counted again"; two ids, then a count). Disputes initiated after `as_of` are ignored.

| Rule (`methodology_id`) | Fires when (on the order's disputes) | Evidence | Figure | Labels |
|---|---|---|---|---|
| CB-3 `cb_inr_untracked` | a **chargeback** for `product_not_received` is `lost` and the order's fulfilments carry no tracking number (`untracked`; not `unknown` or `unfulfilled`), evidence sent or not | ESTIMATED | the largest such lost amount | attributed / low |
| CB-1 `cb_lost_uncontested` | a **chargeback** is `lost` and no evidence was ever sent | ESTIMATED | the largest such lost amount | attributed / low |
| `cb_lost_no_amount` | CB-3 or CB-1 applies but no such dispute has an amount in readable USD | UNKNOWN | none | — |
| CB-2 `cb_refunded_and_lost` | no rule above; a **chargeback** is `lost` and the order's recorded refund is above zero | UNKNOWN | **none** (see "CB-2 rule" below) | — |
| CB-4 `cb_response_overdue` | no rule above; a dispute (either kind) `needs_response`, no evidence sent, due date before `as_of`'s UTC date | UNKNOWN | none | — |
| CB-5 `cb_response_due` | the same, due date on or after it (or none) | UNKNOWN | none | — |

No finding: `won`, `under_review`, `accepted`, `charge_refunded`; a lost chargeback that was contested, tracked and not
refunded; a lost **inquiry** (an inquiry takes no money back; unverified: needs a docs check); a dispute with evidence
sent and still open. Cause certainty is always NAMED. Every finding: `leak_category` `chargeback_dispute`, entity
`order`, `customer_id` `not-collected`, no period label.

### CB-2 rule: no figure unless the refund is tied to the disputed money (AEGIS round 1, CB-T1 / CB-T3)

"Paid back twice" is money that moved twice. The check reads only the order's refund TOTAL; it does not read refund
line items, the refunded transaction, or the disputed charge's transaction. So it cannot tell (a) a refund for the
same charge (a real double payment), (b) a refund for another item on the order (nothing paid twice: AEGIS p1, a
$50.00 figure on $0.00 paid twice), or (c) the lost chargeback's own debit recorded in the refund total (unverified
Shopify semantics: AEGIS p2, $500.00 on a store that answered every dispute). Therefore:

- CB-2 **never carries a dollar figure** in v1 (UNKNOWN). Its cause says why: "the refund is not tied to the disputed
  charge (refund line items and the disputed transaction are not read), so it may be for another item."
- CB-2 is reported only when neither CB-3 nor CB-1 applies on the order. A lost chargeback with no
  evidence sent (CB-1) or item-not-received shipped untracked (CB-3) on the same order is the order's finding, with
  its figure; the possible double payment is named in that cause without a figure. Figures are still one dispute's
  amount, never summed.
- Which evidence would allow a CB-2 figure is **Q-O5, open for Andre** (e.g. refund line items matched to the
  disputed charge's transaction, or a refund transaction whose parent is the disputed charge). Until then: no figure.

### Money rules (Andre's, and what AEGIS caught in Lanes I, J and N)

- **Never above money that moved.** Only a LOST chargeback carries a figure: its disputed amount was taken back. An
  open dispute's money is not counted (the outcome is not decided, and whether funds were withheld is not read).
- **Never a sum.** One figure per order: the largest qualifying dispute, so an inquiry that became a chargeback, or
  two disputes of one charge, are never counted twice (Lane I "one cart" lesson). Two genuinely separate lost
  chargebacks on one order are under-counted; the cause gives the count.
- **Refunded orders get no double-payment figure** (AEGIS round 1): CB-2 is UNKNOWN (see above). A refunded order
  is never scored at its full value, and a refund never creates a figure.
- **No per-line attribution** (Lane J lesson): a dispute is on an order, not a line. The repeated-SKU pattern is a
  count of disputed orders with no dollar figure.
- **ESTIMATED, not OBSERVED.** The lost amount is read off the record, but calling it a leak assumes a response, a
  tracking number or a refund check would have changed the outcome: that is a stated assumption (ADR 0020 section 8's
  reasoning for discount-misuse). Q-O3 asks whether Andre wants CB-1's figure OBSERVED instead.
- **No projection.** Each figure is the most an action could have saved, so `x 365 / window days` would grow an
  assumption into revenue. The report shows the Estimated column only.
- **A failed or partial read is never clean.** Details read failed: the check is NOT COVERED with the reason. Some
  disputes unread: the check is covered, its `why` says "partly", and the report prints "NOT COVERED: N disputes
  could not be read in full (reasons); any leak among them is not in the findings." No non-test order's dispute
  list could be read: the check is NOT COVERED (nothing was judged, so the report row never says "yes"); some lists
  unreadable: covered, "partly" (AEGIS round 2).

### Patterns (coverage, not findings; no dollar figure)

- `repeat_skus`: up to 10 SKUs that appear on 3 or more disputed orders in the read (any kind or status; unread
  disputes count, since the order's dispute summary is enough), with the count; `repeat_skus_more` beyond 10. SKUs
  longer than 64 characters and lines past one page are not counted.
- `inr_untracked`: item-not-received disputes on orders shipped without tracking (any status).
- `dispute_fees: "not_read"`: always; the report says no fee is in any figure.

## False positives and negatives, and how each is handled

| Case | Handling |
|---|---|
| Merchant refunded BEFORE the dispute, bank still ruled for the customer | CB-2, no figure: the double payment is named, not priced (under-statement accepted; Q-O5) |
| Merchant refunded AFTER losing (goodwill) | still CB-2, no figure |
| Partial refund for one item, chargeback for another | CB-2 says "may have been" with no figure and says why (AEGIS p1); Q-O5 |
| A lost chargeback recorded in the order's refund total (unverified) | CB-2 with no figure on every such order (AEGIS p2): a "may have been" line, never a dollar claim |
| Lost uncontested AND a refund on the order | CB-1 with its figure; the refund named without a figure (AEGIS p3) |
| Fraud chargeback (stolen card) lost uncontested | CB-1: evidence rarely wins fraud cases; the cause says it is the most a response could have saved |
| Tracking added after the dispute | the read shows `tracked`: CB-3 does not fire (false negative accepted) |
| Fulfilled by a third party that adds tracking elsewhere | `untracked` in Shopify: CB-3 may fire; stated assumption |
| More than 5 fulfilments, none tracked in the first 5 | `unknown`: CB-3 does not fire |
| Due date time zone | compared with `as_of`'s UTC date (`as_of.astimezone(UTC).date()`), whatever `as_of`'s offset (AEGIS round 1, CB-T4); a dispute due "today" is `cb_response_due`. The due date's own zone is unverified: needs a docs check |
| Dispute on an order older than the window | not read; the report says so |
| Store not on Shopify Payments | no dispute objects: no records, check covered with 0 disputes read (the report line says "found 0 disputes") |

## Needs a read-scope or query change (PROPOSED, not built)

| Signal | Field(s) | Scope | What it would add |
|---|---|---|---|
| Dispute fees | balance transactions of type dispute fee | `read_shopify_payments_payouts` (recalled) | an OBSERVED fee figure per lost dispute |
| What evidence was sent | `ShopifyPaymentsDisputeEvidence` | `read_shopify_payments_dispute_evidences` (recalled) | weak-response detection |
| Disputes on older orders | top-level disputes query by `initiated_at` | `read_shopify_payments_disputes` | full coverage regardless of the order window |
| Card network reason code | `reasonDetails.networkReasonCode` | same | finer reason grouping (not needed now; left out to keep the record small) |

Every field and scope name above is from memory: **unverified: needs a docs check**.

## Tests

AEGIS round 1 (Dec 9 2026): `services/detection-py/tests/test_lane_o_aegis_r1.py` holds one regression per fix and
per AEGIS probe (p1..p11), each through `/stores/sync -> /stores/snapshot -> /agents/chargeback-leaks/detect ->
rr_report` with the fake Shopify.

`services/detection-py/tests/test_chargeback_leaks.py` (48): every rule and its edges, permutation-stable choice,
400 random orders (no figure above the largest lost amount, CB-2 never above the refund, hallucination check clean,
input-order independent), switch-off byte parity against a main-built service for all three off combinations (sync
answer, snapshot bytes, status, ledger events, queries sent), scopes in both modes, unread reasons (9 cases), caps,
failed read (NOT COVERED end to end), kill switch, no-dispute store, fulfilment states, registration drop,
planted and clean stores through `/stores/sync -> /stores/snapshot -> detect -> /correlation/overlaps -> rr_report`,
route auth and 422s. `services/orchestrator-go/cmd/orchestrator/store_disputes_scan_test.go` (3): the scan route runs
the agent with the records unchanged, records the findings, refuses malformed disputes with nothing written, and does
not run the agent without disputes.
