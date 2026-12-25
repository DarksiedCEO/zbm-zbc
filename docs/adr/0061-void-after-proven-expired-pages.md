# ADR 0061: founder void of a service invoice whose payment pages are proven expired

**Status: draft (Dec 24, 2026). It gives Andre a power he does not have today, so it needs his approval by name before any merge.
It is one commit of its own and can be left out.** Amends ADR 0034.

## Why

ADR 0034 refuses to void an invoice that ever had a Checkout page: a page could still bring money. Since then an order is billed
once (`services/finance-py/src/svc_orders.py`). Together the two make a dead end: a page was made, nobody paid, the SOW is
corrected, and neither the old invoice can be voided nor the new one drafted.

## Decision

`POST /fin/v1/invoices/{invoice_id}/void` takes `close_pages` (default false). False: ADR 0034 word for word, also its test
`test_any_checkout_history_refuses`. True, in this order, in one Stripe turn:

1. A page request whose answer was lost is cleared up first. Not possible: 503.
2. Everything ADR 0034 asks for must hold, the pages aside: no receipt, dispute, refund, hold, adjustment, one exact original
   entry, no later correction that could touch it, no open unknown Checkout payment. Else 409, and no page is touched.
3. Every open page is closed at Stripe.
4. **Every** page the invoice ever had is read back from Stripe, whatever our record says. All must be `expired` with no payment
   attached. `complete`, or a payment attached to an expired page (somebody tried): 409. No clear answer: 503.
5. No Stripe event that may be about this invoice is still unread. Else 409.
6. Under the lock that commits, 2 is checked once more; then the same F11v entry as in ADR 0034.

## What follows

- 503 or 409 after step 3 leaves pages closed and the invoice issued: harmless, a new page can be made.
- An expired page cannot be completed by a customer (Stripe's documentation, checked by the coordinator on Dec 24, 2026). Not
  tried against a real Stripe account.
- A bank transfer that still comes for a voided invoice is booked as money that counts for nothing, as in ADR 0034.
- The void is still no legal act, sends nothing and moves no money. The corrected SOW is then billed under the same order number.
