# ADR 0062: a recovery for any number of payments, and four rules for reopening

**Status: accepted. Andre Love, 2026-12-25, 10:02 PT, by name for the four rules below.** The code is built and proven off
production only. Brought into the images of the first release on 2026-12-28, without the larger storage that was planned beside it.

## Why

A restore proves that the stores are the bytes that were sealed. It cannot prove that the money at Stripe is still what these
books say. The comparison before this one knew one client and one payment, from Stripe's events, which Stripe keeps for 30 days.
With a second client, or after a month, the services could not have been opened again.

## Decision

The recovery compares Finance's journal with Stripe's own list of every movement of money (balance transactions), whole,
whatever its age. If the lists are not whole, if a booking is not at Stripe, or if something is booked twice, everything stays closed.

The four rules:

1. **The services open again while something is still missing in our books, with new money on hold.** What already happened can
   be booked. No invoice, no payment page and no payout is started.
2. **The hold is not lifted while a payment is missing.** Only Andre lifts it, by the digest of one check that is at most an
   hour old and finds nothing missing.
3. **Differences from before the loss do not keep the business closed for ever, if they are named exactly.** Andre opens on the
   digest of exactly these lines; any other difference refuses.
4. **Up to a day of decisions can be lost unseen** (a hold, a stop, an acceptance, an invoice, an approval), with one backup a
   night. No provider knows them. The report says from when to when.

## What follows from them (not decided by name)

- The hold begins with every recovery, also when nothing is missing: the yes covers the time of rule 4.
- A disagreement is only this: money in our books that Stripe does not have, or has with another sum. What Finance's own checks find
  sound is not judged once more: which flow, which account on the other side, whose invoice.
- Finance's own bookings are found by its keys. Refunds have the running total as their key, so what the books hold of one
  payment is compared as a sum. An entry by hand (a correction on 1060) is laid against what is missing by its amount, and named.
- A booking twice, or a broken chain of Finance's log or journal: this copy proves nothing, and there is no digest that opens it.
- The comparison goes by the thing and its state at Stripe (2026-12-28): what Finance books later by itself, above all a payout until it arrives, is on its way and never missing. An entry by hand counts with its reversals as one sum, and never for a
  younger movement. What is missing, on its way and in disagreement has to explain the whole difference of the balances.
- For each missing movement one way is named, never two: its event as long as that can come, a correction only after that. The yes does not end the comparison: for 31 days it is made once a day, and a difference is told.
- The recovery writes nothing at Stripe, also not a payment page (2026-12-28).
- The line (2027-01-01; Andre's yes in chat, to "every invoice from before it needs one command from you before that client can pay online, and new invoices go through on their own"). An invoice that stood in Finance's log before the yes gets a payment page, a void, a cancel or
  a rejection only by a word of his, one word for one use within an hour (`recovery page`, `recovery void`), for good. While something of it is here or can still come there is no page, for Finance's page asks for the whole sum. What is made after the yes needs no word.
  While a payment, or a page that can still be paid, stands at Stripe without an invoice in Finance, no page is made for anybody, until he has said whose it is (`recovery settled`); all that was made until that word is then from before. Nothing that a comparison finds ever
  opens the door, except one: a lost page of which Stripe itself says by name that it is expired and was never paid. All else only adds to what shuts. Finance's owner keeps the record of it, twice; what it cannot read counts as "all by word", never as "there was no recovery". None of this refuses the yes.
- A watch that cannot look says so, and only a comparison ends it. A yes is a word about one Finance and its log, and Finance's own supervisor checks both.
- That Stripe keeps balance transactions listed for good: no such promise was found. If one were gone, the sum would not be the
  balance, and nothing opens. A run with Stripe TEST keys has to show the rest.

## Where

`deploy/docker/maintenance/cold/recovery_books.py`, `money_hold.py`, `money_line.py`, `release.py`, `after_recovery.py`, `recovery_controller.py`, `recovery_service.py`; the
steps are in `docs/runbooks/cold-backup.md`; the proof is `devtools/cold_tests/test_every_day_of_a_business.py`.
