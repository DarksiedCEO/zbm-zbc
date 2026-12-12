# Revenue Recovery findings — acme-store.myshopify.com

Client `acme` · scan `11111111111111111111111111111111` · as of 2026-10-24T12:00:00+00:00 · store snapshot `snap-f2850725715a5980378d38ba` (Shopify Admin API 2026-10)

## How to read this report

- **OBSERVED** figures are read off your store's own order records with exact arithmetic. They are the only figures we quote as facts.
- **est.** figures are ESTIMATED: observed inputs plus an assumption we state next to them. They hold only if that assumption holds, and we do not quote them as facts.
- **MODELED** figures (marked est.) come from a statistical model; they have their own column and projection and are never added to observed or estimated figures.
- **No dollar figure** means we found the gap but the data cannot support an amount.
- There is no overall score and no grand total: figures of different kinds are never added together, and an order flagged by two checks is marked, not counted twice.

## What we looked at

- Window read: every order created from 2026-08-25T12:00:00+00:00 to the snapshot (60 days; lookback asked: 60 days).
- Orders found in the window are dated 2026-09-27T11:00:00+00:00 to 2026-10-24T01:00:00+00:00.
- 59 orders read; 59 analysed; 0 left out (below).

## Checks run

| Check | Covered by this store's data | Findings | Observed in window | Estimated in window | Modeled in window |
|---|---|---|---|---|---|
| Stacked discount codes | yes | 21 | $12.34 | est. $95.00 | — |
| Affiliate commission on coupon-driven orders | NOT COVERED — affiliate clicks and commission rates are not in Shopify order data; no affiliate source is connected | — | — | — | — |
| Abandoned carts without a recovery flow | NOT COVERED — abandoned checkouts are not read: they hold customer contact details, and whether a recovery message was sent is not in the order data | — | — | — | — |
| Subscription renewals never triggered | NOT COVERED — subscription contracts are not read | — | — | — | — |
| Orders invisible to server-side attribution | NOT COVERED — no server-side tracking source is connected | — | — | — | — |
| Cross-channel attribution gaps | NOT COVERED — no marketing-touchpoint source is connected | — | — | — | — |
| Platform integration gaps | NOT COVERED — no platform-connection status source is connected | — | — | — | — |
| Contract pricing drift | NOT COVERED — no contract or invoice source is connected | — | — | — | — |

A check marked NOT COVERED had no data from this source: it found nothing because it could not look, not because there is nothing there.

## Findings

### Stacked discount codes — order `shopify-order-5003`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.
- Also flagged by another check: do not add the two figures together.

### Stacked discount codes — order `shopify-order-5006`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5009`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5012`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5015`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5018`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5021`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5024`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5027`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5030`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5033`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5036`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5039`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5042`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5045`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5048`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5051`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5054`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `shopify-order-5057`

- **est. $5.00** · evidence ESTIMATED · labels attributed/medium
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `gid-observed-1`

- **$12.34** · evidence OBSERVED · labels attributed/medium · quotable
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

### Stacked discount codes — order `gid-unknown-1`

- **no dollar figure** · evidence UNKNOWN
- 2 discount codes on one order (SAVE10, VIP5). The store recorded $15.00 of discount from them; the most valuable code alone would have given at most $10.00, so $5.00 was given beyond one code. Assumption, not an observed breach: this counts as a leak only if the store intends at most one code per order. Shopify combines codes only when each discount's combination setting allows it, so the store's own settings permitted this stack.
- How: Sum of the discount the store recorded for each stacked code on this order (Shopify's per-line discount allocations), minus the most the single most valuable code could have given alone on the full subtotal. Only orders whose discounts are all codes, with no refund and no reduced line, are analysed. Exact cents. ESTIMATED: a leak only under the assumed one-code-per-order policy, which the store's settings did not enforce.

## Projections (ESTIMATED — not findings)

- Stacked discount codes: **est. $75.07 a year** ($12.34 observed in the 60-day window read (every order in it was read) x 365/60). Assumes the store keeps the same order volume, the same codes and the same stacking rate for a year; nothing in the data shows that it will. Orders left out of the analysis (listed above) are not in the base. Confidence: low.

- Stacked discount codes: **est. $577.92 a year** (est. $95.00 (ESTIMATED findings) in the 60-day window read (every order in it was read) x 365/60). Assumes the store keeps the same order volume, the same codes and the same stacking rate for a year; nothing in the data shows that it will. Orders left out of the analysis (listed above) are not in the base; and the assumption stated on each finding holds (that the store intends at most one discount code per order). Confidence: low.

## Your customers' data

- none collected: no customer, name, email, phone, address or IP was requested. Orders are identified by their Shopify order ID only.
- The read was read-only: the connection had no write access, and we refuse any credential that has it.

## Evidence

- Scan recorded on ZBM's tamper-evident ledger (3 events; chain verified), tied to the store read by snapshot `snap-f2850725715a5980378d38ba`.
