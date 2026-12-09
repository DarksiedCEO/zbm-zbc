# ADR 0020 amendment (DRAFT) — dispute reads for the chargeback-leaks check (Lane O)

Status: **PROPOSED — needs Andre's approval.** Not in force. Written by eng-leak-17 (Lane O), Dec 9 2026. The code
ships **switched off**: until Andre approves this, sets the environment switch AND marks a connection, the connector
sends exactly the orders query approved today (a test pins its SHA-256), accepts exactly today's scopes, and the
snapshot, status and ledger payload are byte-identical to main (tested).

Rules and figures: `docs/rr/chargeback-leaks.md`. Wiring: `docs/rr/wiring-lane-o.md`.

## What changes in ADR 0020

### Section 3 "Credentials" — a per-connection flag

Optional `"dispute_reads": true` on a client's entry in `RR_STORE_CONNECTIONS_FILE` (default false). It takes effect
only when detection-py also runs with `RR_STORE_DISPUTE_CHECKS_ENABLED=1` (exactly `"1"`; anything else is off). With
the environment switch on, the flag is part of the registration a snapshot is read under: changing it drops the held
snapshot (`NOT_SYNCED`).

### Section 4 "Minimum scopes" — one new scope, PROPOSED

With both switches on for a connection, the token must hold `read_orders` (+ optional `read_all_orders`) **and**
`read_shopify_payments_disputes`; without it the sync is `STORE_SCOPE_MISSING` before any order is read. Any `write_`
scope is still `STORE_TOKEN_HAS_WRITE_SCOPE`, any other scope still `STORE_TOKEN_EXCESS_SCOPE`. With either switch off,
`read_shopify_payments_disputes` is an excess scope exactly as on main.

**Unverified: needs a docs check** — the scope's exact handle, that it covers `ShopifyPaymentsDispute` through
`nodes(ids:)`, and whether a merchant's Dev Dashboard app can be granted it without Shopify review (S10 covers
`read_all_orders` only). Shopify Payments disputes exist only for stores on Shopify Payments; a store on another
gateway has no dispute objects here (the check then finds nothing, and the report says what it read).

### Section 4 "GraphQL Admin API only, read-only" — two query forms

1. `ORDERS_QUERY_DISPUTES` (`store_connector/shopify_models.py`), sent INSTEAD of `ORDERS_QUERY` only with both
   switches on. It is today's query with two more selections on each order:
   - `disputes { id initiatedAs status }` (Order.disputes, a list of OrderDisputeSummary)
   - `fulfillments(first: 5) { trackingInfo(first: 1) { number } }`
   Same variables, session, deadline, cost budget, page halving, size cap and strict parsing (`OrderNodeDisputes`
   forbids any other field; at most 50 dispute summaries per order or the answer is refused).
2. `DISPUTES_QUERY` — `nodes(ids: $ids) { __typename ... on ShopifyPaymentsDispute { id legacyResourceId status type
   initiatedAt evidenceDueBy evidenceSentOn finalizedOn amount { amount currencyCode } reasonDetails { reason } order {
   legacyResourceId } } }`, sent only when an order read carries a dispute, with the dispute GIDs those orders named,
   50 ids per request (halved on `MAX_COST_EXCEEDED`), at most 250 per sync, inside the same deadline and cost budget.
   Variables only; a GID must match `gid://shopify/ShopifyPaymentsDispute/<digits>` or it is never sent.

**Unverified: needs a docs check** (no web access on Dec 9 2026): every field name above; that `OrderDisputeSummary.id`
is the `ShopifyPaymentsDispute` GID; that `evidenceDueBy`, `evidenceSentOn` and `finalizedOn` are `Date` values
(`YYYY-MM-DD`) and in which time zone; the `DisputeStatus` / `DisputeType` / `ShopifyPaymentsDisputeReason` values;
that `Order.fulfillments` takes `first`. Every one fails closed: a wrong field or type makes the answer invalid; in the
orders query that fails the sync (only with the switch on), in the disputes query it marks the check NOT COVERED.

### How a failure is handled (new)

The disputes are read after the orders. A refusal of the disputes query (scope, throttling past the limit, an invalid
answer, the deadline, the cost budget) does **not** fail the sync: the orders snapshot is kept for the other checks,
the chargeback check is NOT COVERED with the reason code, and the completion record on the ledger carries that code.
The kill switch still stops the whole sync. A dispute that cannot be read in full (not returned, naming another order,
an unknown status/type/date, over a cap, refused by the record model) is counted under `unread` with its reason and the
client report prints a NOT COVERED line with the count: never a silent drop.

### Section 6 "Minimisation" — what is kept

Per dispute (only with both switches on): the order id, `shopify-dispute-<id>`, type, status, reason code, amount in
USD (none if another currency), initiated time, the three dates, the order's recorded refund total in USD, and one of
`tracked` / `untracked` / `unfulfilled` / `unknown`. **Not kept:** the tracking number (read only to learn whether one
exists, then dropped; a test checks it is in neither the snapshot nor the ledger), any evidence text, the network
reason code, any card or customer data (none is requested). Coverage counts per status and kind, the unread reasons,
and up to 10 SKUs that appear on 3 or more disputed orders (SKU text in the snapshot only; the ledger gets counts).

Is a tracking number protected customer data? It is not one of ADR 0020 S11's Level 2 fields, but a carrier lookup can
reveal a delivery city. It is requested, not kept; whether to request it at all is question Q-O4.

### Section 8 "The scan" — one more agent

`chargeback-leaks-v1` runs on a store scan only when the snapshot carries dispute records (orchestrator-go
`RunFullScan`, one request, `as_of` = the snapshot's `taken_at`). Its figures are ESTIMATED (attributed / low), shown
in the Estimated column, never projected to a year.

## Not in this amendment (separate approval each, PROPOSED only, not built)

- **Dispute fees** (the fixed fee per chargeback): they are balance transactions, not on the dispute object as far as
  recalled — likely `shopifyPaymentsAccount { balanceTransactions }` under `read_shopify_payments_payouts` (or
  similar). Unverified: needs a docs check. Until then no fee is in any figure, and the report says so.
- **Evidence detail** (`ShopifyPaymentsDisputeEvidence`: what was submitted): would tell a weak response from a strong
  one; not needed for the built rules.
- **Disputes on orders older than the read window**: needs either a longer lookback (`read_all_orders`) or a top-level
  disputes query filtered by `initiated_at` (argument syntax unverified).
- **Gateways other than Shopify Payments** (PayPal, Stripe direct): their disputes are not in Shopify's dispute objects.

## What Andre is asked to decide

1. Approve or refuse the new scope `read_shopify_payments_disputes` and the two query forms, after a docs check.
2. Which client(s) get `"dispute_reads": true`, and when `RR_STORE_DISPUTE_CHECKS_ENABLED=1` is set in deployment.
3. The questions in `/home/claude/briefs/chargeback-questions.md` (Q-O1 .. Q-O6).
