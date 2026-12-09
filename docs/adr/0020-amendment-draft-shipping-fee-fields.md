# ADR 0020 amendment (DRAFT) — shipping-line and presentment-currency fields for shipping and FX leaks

Status: **PROPOSED — needs Andre's approval.** Not in force. Written by eng-leak-10 (Lane N), Dec 9 2026. The code
ships **switched off**: until Andre approves this and sets the switch, the connector sends exactly the orders query
approved today (a test pins its SHA-256).

## What changes in ADR 0020

### Section 4 "GraphQL Admin API only, read-only"

A second form of the orders query, `ORDERS_QUERY_SHIPPING_FEE` (`store_connector/shopify_models.py`), sent instead of
`ORDERS_QUERY` only when detection-py runs with `RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1` AND the client's connection
entry configures at least one shipping-fee rule (two switches, both default off). It is today's query with three more
selections on each order:

- `presentmentCurrencyCode`
- `totalPriceSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } }`
- `shippingLines(first: 5) { pageInfo { hasNextPage } nodes { code originalPriceSet { shopMoney { amount
  currencyCode } } discountedPriceSet { shopMoney { amount currencyCode } } } }`

Same variables, session, deadline, cost budget (page size still halves on `MAX_COST_EXCEEDED`), size cap and strict
parsing (`OrderNodeShipFee` forbids any other field). **Not** requested: the shipping line's title, phone, carrier or
tax lines; any address; any transaction or fee.

### Section 4 "Minimum scopes" — unchanged

`read_orders` (required) and `read_all_orders` (optional). These fields are on the `Order` object; no new scope is
asked for. **Unverified: needs a docs check** — the field names and that `read_orders` covers them were not checked
against shopify.dev tonight (no web access overnight). A wrong name or a missing scope fails closed (a GraphQL error
is `STORE_RESPONSE_INVALID` / `STORE_AUTH_REFUSED` for that sync; nothing partial is kept), and only with the switch
on.

### Section 6 "Minimisation" — what is kept

Per order, only with the switch on: the presentment currency code, the order total in shop and presentment currency,
and per shipping line (at most 5) the rate code and its pre-discount and charged price in USD; plus the line totals
the rules need (item value, line discounts, kept item value, units). No person, no address.

### Section 3 "Credentials" — per-client rules

Optional `"shipping_fee_rules"` on a client's entry in `RR_STORE_CONNECTIONS_FILE`: shipping-rate floors, a
free-shipping threshold, reference FX rates (docs/rr/shipping-and-fee-leaks.md). They are the client's own numbers,
written by Andre; they are part of the registration a snapshot is read under, so changing them drops the held
snapshot.

### Section 8 "The scan" — one more agent

`shipping-fee-leaks-v1` runs on a store scan only when the snapshot carries shipping-fee records, i.e. only for a
client with both switches on; it is then listed as covered, with the rules that ran.

## Not in this amendment (separate approval each, all PROPOSED)

- `transactions { gateway amountSet fees }` for the gateway fee-share rule SF-3: the scope of `fees` is unverified.
- A payouts scope for the settled FX amount; `read_shipping` for delivery zones and the store's own free-shipping
  condition. Both are **new scopes**; today any scope beyond `read_orders` / `read_all_orders` is
  `STORE_TOKEN_EXCESS_SCOPE`, and this amendment does not change that.

## What Andre is asked to decide

1. Approve or refuse the three added selections under `read_orders`, after a docs check of the names.
2. Which client(s) get `shipping_fee_rules`, and when the switch is set in deployment.
3. Q-N1 (`/home/claude/briefs/shipfee-questions.md`): the `tests/test_dollar_range.py` expectation, same as Q-A1.
