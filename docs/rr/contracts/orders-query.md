# Contract: the ONE composed Shopify orders query

Decision: Andre, Dec 9 2026 (claude/decision-2026-12-09-rr-round-approvals.md): one shared orders query for Lanes N,
O, R, S and J, with each lane's fields present only while that lane's switch is on. It replaces the per-lane query
variants.

Code: `services/detection-py/src/store_connector/orders_query.py` (the composer),
`shopify_models.orders_form` (the response model of each wired form), and `shopify_client.ShopifySession.read_orders`
(the only sender). Tests: `services/detection-py/tests/test_orders_query_composer.py` checks this document against the
code. Each group, switch, selection key, open item and cost row below must appear here exactly as the code has it.

Status: built on `claude/rr-orders-query-1-20261211`, based on integration-7 @ 37c45bc; round-2 fixes on
`claude/rr-orders-query-2-20261211` (red teams at b8a0137 and d2c7f71). Not merged. The field names
are UNVERIFIED against Shopify's docs (see "Open items"). Nothing here was checked on the web (no web tools on Dec 11
2026).

## What the composer promises

1. **One text per set of groups.** `compose(groups)` is main's `ORDERS_QUERY` with each enabled selection spliced in
   right after its anchor. The anchors are found in main's text, and each must occur exactly once (checked when the
   module is imported). Selections go in the one fixed order of `SELECTIONS`. The bytes therefore depend only on
   which groups are on, never on the order they were added to the set or on repeats (tested over every permutation
   of every subset, with duplicates, each built into a set).
2. **All switches off = main, byte for byte.** `compose(frozenset())` is main's `ORDERS_QUERY` (sha256
   `d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4`). The raw request bodies of a whole sync with
   every switch off are main's too: preflight plus two orders pages, joined by a newline, sha256
   `66df2b79aee604aa497dc7ed6560ca31b3e38d310b8978f90f7d28b52f802a08`. That value was computed by running main's own
   tree (`git archive 87e98a58`). This also holds when a switch is on but the switch it depends on is off: customer
   matching without the payment checks, or Lane N without a configured rule.
3. **The variants it replaced are reproduced exactly.** `ORDERS_QUERY_SHIPPING_FEE`, `ORDERS_QUERY_WITH_CUSTOMER` and
   `ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER` are now `compose(...)` results, with the same bytes as the hand-written
   constants at 37c45bc (each sha256 pinned). The response classes are unchanged too, so every lane's parsing and
   `isinstance` checks behave as before.
4. **Each group adds only its own fields.** For every subset, the order-node and line-node field names are main's,
   in main's order, plus exactly the enabled groups' fields. No field is selected twice at any level.
5. **A wider selection replaces a narrower one of the same field.** Lane J's `totalPriceSet { shopMoney }` is left out
   when Lane N's `totalPriceSet { shopMoney presentmentMoney }` is on (`subsumed_by`). The response then carries the
   wider bag, and a lane model built for both must accept it.
6. **No customer field unless the customer switch is on.** Only the `customer_id` group's text names the customer, and
   only as `customer { id }` with no arguments. Every other `FORBIDDEN_FIELDS` name is absent from every combination.
7. **Refusals, never guesses (C1).** `compose` / `selections_for` / `orders_form` / `group_set` accept ONLY an exact
   `set` or `frozenset` of group names. Anything else is a `TypeError`: a mapping (it would be read by its keys, so
   `{"customer_id": False}` meant customer ON; round 2, rt-gremlin G1), a list, tuple, iterator, generator, set
   subclass, string, bytes or non-iterable. A non-`str` member is a `TypeError` and an unknown group name a
   `ValueError`. `groups_for_switches` and `read_orders` refuse any switch value that is not a real `bool`
   (`"false"`, `0`, `1`, `None`, `""`). `orders_form` refuses a combination containing a group that is not wired on
   this branch (`LookupError`), instead of inventing a model for it.
8. **Switches are checked where they enter (C1, round 2).** `StoreService(...)` refuses, with a `TypeError` naming
   the switch, any of its switches (`disabled`, `catalog_reads_enabled`, `refund_checks_enabled`,
   `coupon_checks_enabled`, `revenue_anomaly_checks_enabled`, `shipping_fee_checks_enabled`,
   `payment_checks_enabled`, `payment_customer_matching_enabled`) that is not a real `bool`. So a non-bool can never
   reach a sync, where it used to be reported as `STORE_RESPONSE_INVALID` (rt-gremlin G2), and `"0"` / `"false"` can
   never send `customer { id }` (rt-gremlin G3). The customer field is decided from those checked booleans only. The
   check is local; it moves to `zbm_guards.strict_bool` when `claude/rr-guards-1-20261211` merges.
9. **The registry is read-only in-process (C7, round 2).** `GROUPS`, `SELECTIONS`, `ANCHORS`, `OPEN_ITEMS`,
   `_ANCHOR_AT` and `shopify_models._ORDERS_MODELS` are `MappingProxyType`s: an item write or delete raises
   `TypeError` and there is no `update` / `clear` / `pop` (rt-counterfeit C1: they were plain dicts; `_ANCHOR_AT`,
   the splice offsets `compose` uses, round 3). In `orders_query`, every member is a `str`, an `int` (the offsets
   in `_ANCHOR_AT`) or a frozen dataclass whose fields are `str`, `int`, `bool` and `tuple` values; the members of
   `_ORDERS_MODELS` are response model classes. Rebinding a module attribute is still possible in Python; no code
   does it.

## Which lane needs which fields, and which switch turns them on

| group | lane | switches (all must be on) | selections (key: text added) | wired here | on refusal |
|---|---|---|---|---|---|
| `customer_id` | I (payments) and J (refunds): same-customer matching | Lane I: `RR_STORE_PAYMENT_CHECKS_ENABLED` and `RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED`. Lane J: `RR_STORE_REFUND_CHECKS_ENABLED` and `RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED` | `customer_id.customer`: `customer { id }` after `displayFinancialStatus` | yes (Lane I) | soft: dropped, the page is asked again without it, and the lane's customer matching is NOT COVERED |
| `refunds` | J (refund anomalies, RQ-4) | `RR_STORE_REFUND_CHECKS_ENABLED` | `refunds.totalPriceSet`: `totalPriceSet { shopMoney }` (subsumed by `shipping_fee.totalPriceSet`). `refunds.refunds`: `refunds(first: 5) { refundLineItems(first: 25) {...} orderAdjustments(first: 10) {...} }`. `refunds.lineItemId`: `id` on each line item | **no**: declared from Lane J's head d8dbb47, which is not merged here | soft (Lane J's design): dropped, plain form, refund check NOT COVERED |
| `shipping_fee` | N (shipping and fee leaks) | `RR_STORE_SHIPPING_FEE_CHECKS_ENABLED` and at least one configured shipping-fee rule for the client | `shipping_fee.presentmentCurrencyCode`, `shipping_fee.totalPriceSet` (`shopMoney` and `presentmentMoney`), `shipping_fee.shippingLines` (`first: 5`; `code`, `originalPriceSet`, `discountedPriceSet`) | yes | hard: a refusal fails the read closed (as before) |

| `line_variant` | the client's audit (L7: the same item is the same variant, never the same SKU) | `RR_STORE_PAYMENT_CHECKS_ENABLED` or `RR_STORE_CATALOG_READS_ENABLED` (with the connection's `catalog_reads`) | `line_variant.variant`: `variant { legacyResourceId }` on each line item | yes | soft: no order is matched with another by its items |
| `line_gift_card` | the client's audit (L14) | `RR_STORE_PAYMENT_CHECKS_ENABLED` or `RR_STORE_CATALOG_READS_ENABLED` | `line_gift_card.isGiftCard`: `isGiftCard` on each line item | yes | soft: an order with two or more codes is left out, and counted |
| `order_changed` | the client's audit (L8) | `RR_STORE_PAYMENT_CHECKS_ENABLED` or `RR_STORE_CATALOG_READS_ENABLED` | `order_changed.updatedAt`: `updatedAt` after `createdAt` | yes | soft: copies of an order that differ are left out of every check |

| `order_gateways` | the client's audit (L19) | `RR_STORE_PAYMENT_CHECKS_ENABLED` or `RR_STORE_CATALOG_READS_ENABLED` | `order_gateways.paymentGatewayNames`: `paymentGatewayNames` after `updatedAt`'s place | yes | soft: we cannot tell an order paid with a gift card from one paid with money; the coverage note names the field |

**Which field did Shopify refuse?** It does not say in a form we may trust, so the client tries: the refused page is asked
again without one soft group, then without two, and so on (`orders_query.narrower`), and the first form Shopify accepts is
used from there on. No field is lost for another's sake. There is one such search in a read: once a field was given up,
a later error is no refusal of a field and fails the read (H5). A refusal costs one request and no points. What was given up is
`customer_form_refused` (with the reason) and `fields_refused`; the coverage note then has `order_fields_refused`.

Lanes O, R and S have no group yet (not built). Lane I's payment checks and Lanes C, E and L read main's fields; with the payment or the catalog checks on, the
four audit groups come with them.

The customer id is used for matching only. It is read-only, never appears in findings, reports, logs or the ledger in
readable form, and sits behind its own switch, which is off by default (day brief Dec 11). One `customer_id` group
serves both lanes. A lane may compare customers only when its OWN customer switch is on. If Lane J's switch alone puts
the id in the answer, Lane I must not use it, and the reverse also holds. Today only Lane I is wired. Lane J's merge
must keep this rule (open item OQ-SHARE).

## Cost limits

Only one cost fact is checked in the repo: ADR 0020 S6, "A single query may not exceed a cost of 1,000 points". The
client starts at 10 orders per page and halves on `MAX_COST_EXCEEDED`, down to 1. A form that is too costly at one
order per page fails the read (hard groups) or drops the group (soft groups).

The table is an ESTIMATE by `tests/_gql_cost.py` (open item **OQ-COST**): scalar 0; object 1 + children; a field with
`first: N` costs 2 + N x one item; a list without `first` counts as one object. The test computes every row and checks
it against this table, so the numbers cannot drift from the code.

| groups on | wired | est. cost, 1 order | est. cost, 10 orders | largest page size within 1,000 |
|---|---|---|---|---|
| `(none)` | yes | 381 | 3792 | 2 |
| `customer_id` | yes | 382 | 3802 | 2 |
| `line_variant` | yes | 431 | 4292 | 2 |
| `refunds` | no | 1060 | 10582 | 0 |
| `shipping_fee` | yes | 411 | 4092 | 2 |
| `customer_id+line_variant` | yes | 432 | 4302 | 2 |
| `customer_id+refunds` | no | 1061 | 10592 | 0 |
| `customer_id+shipping_fee` | yes | 412 | 4102 | 2 |
| `line_variant+refunds` | no | 1110 | 11082 | 0 |
| `line_variant+shipping_fee` | yes | 461 | 4592 | 2 |
| `refunds+shipping_fee` | no | 1088 | 10862 | 0 |
| `customer_id+line_variant+refunds` | no | 1111 | 11092 | 0 |
| `customer_id+line_variant+shipping_fee` | yes | 462 | 4602 | 2 |
| `customer_id+refunds+shipping_fee` | no | 1089 | 10872 | 0 |
| `line_variant+refunds+shipping_fee` | no | 1138 | 11362 | 0 |
| `customer_id+line_variant+refunds+shipping_fee` | no | 1139 | 11372 | 0 |

`line_gift_card`, `order_changed` and `order_gateways` are one plain field each: the estimator prices them at 0, so they are not in the
table.

Rules the tests enforce:
- every WIRED combination fits 1,000 points at page size 1;
- a group may be marked wired only if EVERY combination containing it fits at page size 1;
- adding any group raises the cost, but for the three plain fields, which must add exactly 0 (none can hide in another's
  budget).

What the estimate says, if the rule is right (both need the docs check):
- **Lane J's refund group does not fit even one order per page** (about 1,060 points; `refunds(first: 5)` x
  `refundLineItems(first: 25)` is about 510 of them). Wired as it is, every page would come back `MAX_COST_EXCEEDED`.
  J would then fall back to `refund_query_too_costly` on every sync, and the refund check would never be covered.
  Lane J's own D6 / D14 assumed it fits. Smaller nested caps (for example `refunds(first: 3)` x
  `refundLineItems(first: 10)`) would need Lane J's and Andre's decision, because they change what J can see (open
  item **OQ-J-COST**).
- **Main's own query is estimated at 3,792 points at the starting page size of 10.** Each sync's first orders page
  would then be refused and halved to 5 (about 1,897, refused again) and then 2 (760). That is two wasted requests
  per sync. This was already true on main and is not changed here: changing the page size changes main's request
  bodies (open item **OQ-PAGE**).

## How a lane adds fields later (O, R, S, and J at its merge)

1. Add the lane's selections to `_SELECTION_LIST` in `orders_query.py`. Give each a key `<group>.<field>`, an anchor,
   its exact text (ending in one space), its level and field, and the open items for any name not checked against
   Shopify's docs. Put each selection where the fixed order should place it. Never edit main's `ORDERS_QUERY` text,
   and never place a selection in the middle of an existing one. If the place needed has no anchor yet, add an anchor
   whose needle occurs exactly once in main's text.
2. If the field is already selected by another group, add the narrower selection with `subsumed_by` set to the wider
   one, or widen the shared selection. Never select the same field twice.
3. Add a `FieldGroup`: lane, every environment switch that must be on, the selection keys, `wired=False`, and `soft`.
   Soft means a refusal drops the group and the lane is NOT COVERED. Hard means a refusal fails the read.
   Any number of wired groups may be soft: `orders_query.narrower` gives them up one at a time (since Dec 24 2026).
   `refunds` has its place in that order already.
4. Add the group to `groups_for_switches` as a keyword-only `bool` with default `False`, so existing callers send
   exactly what they did.
5. Write the response node model (`extra="forbid"`) for every wired combination that includes the group, and add
   those combinations to `shopify_models._ORDERS_MODELS`. Where groups overlap, the model must accept the wider
   selection.
6. Set `wired=True` only when the cost test passes for every combination with the group. Then add the lane's
   switch-off parity test and update this document's tables. The contract test fails until the tables match.
7. Customer data: no group except `customer_id` may name the customer or any `FORBIDDEN_FIELDS` name. The test fails
   if one does.

Merging Lane J (head d8dbb47, owned by another engineer, still changing):
- `compose({"refunds"})` reproduces J's `ORDERS_QUERY_REFUNDS` byte for byte (sha256
  `acf5599395e2a97c8aad83a051dbe554e396a0fd3f0ade2d06f0172be75f37b9`, pinned).
- J's `ORDERS_QUERY_REFUNDS_CUSTOMER` puts `customer { id }` at the start of the order node. The composer has one
  place for it, after `displayFinancialStatus` (Lane I's place, already on this base). The same fields are selected
  but the bytes differ. J's tests compare against its constant, which at merge becomes `compose({"refunds",
  "customer_id"})` (open item **OQ-J-POS**).
- J defines its own `CUSTOMER_ID_SELECTION` (same text) and `CustomerRef` (no `repr=False`). At merge, keep this
  base's (`repr=False` hides the id), and replace J's `ORDERS_QUERY_REFUNDS*` constants and its form selection in
  `read_orders` with `orders_form`.

## Open items (unverified: needs a docs check; not guessed)

- **OQ-N**: Lane N field names and `read_orders` coverage: `presentmentCurrencyCode`,
  `totalPriceSet.presentmentMoney`, `shippingLines(first:) { code originalPriceSet discountedPriceSet }`
  (docs/adr/0020-amendment-draft-shipping-fee-fields.md).
- **D1**: `Order.refunds(first: Int)` is a plain list taking `first`.
- **D2**: `Order.totalPriceSet`: name and meaning (Lanes J and N).
- **D3**: `Refund.refundLineItems(first:)` and `RefundLineItem.subtotalSet`.
- **D4**: `RefundLineItem.lineItem { id }` and `LineItem.id`, gid format.
- **D5**: scope and protected-data level of `Order.refunds` / `RefundLineItem`.
- **D6**: query cost of refunds x refund lines per order (see OQ-J-COST: the estimate says it does not fit).
- **D8**: where a kept restocking fee / refund discrepancy is recorded.
- **D9**: `Refund.orderAdjustments(first:)` and `OrderAdjustment.amountSet`.
- **D10**: whether `OrderAdjustment.amountSet` includes tax.
- **D11**: `Order.customer { id }`: name, nullability, gid format.
- **D12**: scope and protected customer data level for `Order.customer.id` (if `read_customers` is required, the
  connector refuses that scope today, and the scope change is Andre's decision).
- **D13**: whether a merged or deleted customer keeps the same id across orders.
- **D14**: query cost of `orderAdjustments(first: 10)` and `customer { id }` per order.
- **D15**: `Order.updatedAt`: name, and that it moves on a payment, a refund and an edit.
- **D16**: `LineItem.variant { legacyResourceId }`: name, null for a deleted or custom item, whether it needs
  `read_products`.
- **D17**: `LineItem.isGiftCard`: name.
- **D18**: `Order.paymentGatewayNames`: which names a gift card and store credit have there.
- **OQ-COST**: Shopify's per-field requested-cost rule. The table above is an estimate.
- **OQ-COST-DA**: the estimator counts the unbounded `LineItem.discountAllocations` list (no `first:`) as ONE object
  (`UNBOUNDED_LIST_FACTOR = 1`). This assumption is load-bearing: if Shopify sizes it as 5 or more objects, main's own
  query is estimated at over 1,000 points at one order per page (rt-siphon, b8a0137), and every sync would end
  `STORE_QUERY_TOO_COSTLY`, switches off included. It needs a real Cost-Debug run against a development store
  (Shopify's per-field cost breakdown on request; the exact header name is unverified: needs a docs check), not an
  estimate. Main's page size and request bodies are unchanged.

D1 to D6 and D8 to D14 are copied from Lane J's amendment at d8dbb47
(docs/adr/0020-amendment-2026-12-09-refund-lines-and-order-total.md), where they are open. The other items are
questions for Andre or for Lane J, not docs checks:
- **OQ-SHARE**: one `customer_id` group serves Lanes I and J. When J is wired, `read_orders` must hand the id only to
  the lane whose own customer switch is on.
- **OQ-J-COST**: Lane J's nested caps do not fit the estimated cap. This needs J's and Andre's decision.
- **OQ-J-POS**: Lane J's customer-form bytes change at merge (same fields, different position).
- **OQ-PAGE**: main's starting page size of 10 is estimated to be refused at every sync. Changing it changes main's
  request bodies and needs Andre's approval.

## What each side refuses

- The composer refuses unknown groups, non-name input and any text a caller supplies. It never interpolates a
  variable value.
- `orders_form` refuses an unwired group.
- The client refuses non-boolean switches, and `StoreService` refuses them at construction.
- A lane must not read a field it did not switch on. With its switch off, the parsed nodes do not even carry it,
  because the models forbid extra fields.
