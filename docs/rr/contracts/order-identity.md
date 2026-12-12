# Contract: order identity within one orders read

Owner: `services/detection-py/src/store_connector/order_view.py`. Consumers: every RR check of the store sync
(`store_connector/service.py`). Written Dec 11 2026 (orders-read fix 1) for the int7 orders red team on 7585e14
(rt-gremlin: shipping fee $28.89 for four orders a later copy showed refunded in full; failed payments OBSERVED $90 for
an order a later copy showed PAID). Tests: `services/detection-py/tests/test_orders_read_identity.py`.

The money rule (Andre: airtight): no figure exceeds money that actually moved. A paged read is not a transaction, so
the same order can come back on a later page (a duplicate across pages, a cursor reset partway) with copies that
disagree. A figure from the stale copy breaks the rule; an under-claim in that direction is the accepted posture.

## What the view promises

1. **One group per Shopify order id** (`legacyResourceId`), across every page of one read.
2. **Identical copies collapse to one**, at the first copy's position. The number of extra copies is `duplicates`, and
   every RR check's `left_out.duplicate_in_read` counts them (the name each check already used).
3. **Copies that differ in any field both carry are CONFLICTED.** Any field: money, state, dates, lines, discounts,
   the customer. A field only one copy carries is a field one form of the query selected and the other did not (the
   customer form given up between pages), never a difference. A conflicted order is not in `orders`; `conflicted`
   holds every copy, and every RR check's `left_out.order_copies_conflict` counts the orders.
4. **Main is untouched.** Main's `translate` keeps main's first-copy rule (`tests/test_store_connector.py` pins it) and
   never sees the view. With every switch off the view is not even built, so the sync's output is main's byte for byte.

## What each RR check does with a conflicted order

| check | per-order or cross-order | conflicted order |
|---|---|---|
| shipping-fee-leaks-v1 (Lane N) | per order (SF-2's pattern count can only fall) | no record, no figure; counted |
| failed-payments-v1 (Lane I) | cross-order, lowering only | no record, no figure; each copy may still LOWER others: a copy in which money moved may share an item, a completed copy may complete an attempt of its items |
| refund-anomalies-v1 (Lane J) | cross-order (rates against the rest of the store) | check NOT COVERED for the read, no records |
| coupon-leaks-v1 (Lane L) | cross-order (a code's own earlier rate) | check NOT COVERED for the read, no records |
| revenue-anomalies-v1 (Lane M) | cross-order (day totals against a baseline) | check NOT COVERED for the read, no records, no day judged |

Why the cross-order checks fail closed: leaving an order out of a baseline or a rate can RAISE another order's figure,
and keeping either copy may keep the stale one. The coverage reason starts `not checked for this read
(order_copies_conflict)`.

## What each side refuses

- The view refuses anything but a list or tuple of parsed order nodes (TypeError; never a partial view).
- The service never hands `read.orders` (the raw pages) to an RR translator (a spy test and a static AST test).
- No check takes a figure from either copy of a conflicted order (seeded random reads are checked against every way
  of resolving the conflict: shipping fee per order, failed payments' OBSERVED total).

## Known residual

- failed-payments-v1: leaving a conflicted attempt out of a retry chain can split one purchase intent into two. The
  later one is then marked "may be the same cart" by the check's existing rule and is ESTIMATED; the OBSERVED total
  never grows (checked by the random test). Each figure stays an amount the store recorded for that attempt.
- Main's own checks (discount and order agents fed by `translate`) still use main's first-copy rule (open item for a
  main change; not made here: main is read-only).
