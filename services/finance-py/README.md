# finance-py — Finance (31)

ZBC's and ZBM's books, ZBC's segregated client deposits, creator payables from V&I certifications, the weekly payout
under maker-checker, clawback netting, tax records, daily reconciliation to zero and the month-end close.
Architecture and every choice the spec left open: `docs/adr/0009-finance-department-architecture.md`.

**Not live.** Rails, bank, tax agent, GL, vault, Clipper Network, People and push are fail-closed stand-ins;
the V&I, Compliance and Legal (37) thin clients and Stripe incoming are unwired unless configured. On day one nothing accrues, activates, issues,
reconciles or pays. The unlock list is in ADR 0009.

## Run

```bash
cd services/finance-py/src
FIN_SERVICE_TOKEN=... FIN_ANDRE_APPROVAL_TOKEN=... \
FIN_CALLER_TOKENS='{"scheduler":"...","creative_production":"...","onboarding":"...","clipper_network":"...",
                    "compliance_38":"...","verification_integrity":"...","rail_gateway":"...","bank_feed":"...",
                    "seo_02":"...","payout_rail_gateway":"..."}' \
LEDGER_SERVICE_URL=http://127.0.0.1:8080 LEDGER_SERVICE_TOKEN=... FIN_DATA_DIR=/var/lib/zbc/finance \
python3 -m api                                   # 127.0.0.1:8410 (FIN_BIND_ADDR, FIN_PORT)
```

Every token ≥ 32 printable ASCII characters and all distinct, or the service refuses to start. Without
`FIN_DATA_DIR` the log is in memory (`/health` says `in_memory: true`) and nothing survives a restart. Options it
cannot honour (a custody model other than `own_deposit`, late fees, a refund fee, a reserve, rail reversals, direct
ACH, any rail/bank/tax/vault/GL/CN wiring) refuse to start. The full list is `src/config.py`;
every variable it reads is also named here (wave 25: 35 were not, `tests/test_env_documented.py` now fails on any):

- Founder-locked, one value accepted (anything else refuses to start): `FIN_REVENUE_MODEL` (`principal`),
  `FIN_CUSTODY_MODEL` (`own_deposit`), `FIN_STRIPE_LOSSES` (`stripe`); `FIN_UNMATCHED_TIN_POLICY` (`block`, or
  `withhold_24`); `FIN_GL` (`qbo`, or `none`; the QBO adapter is a stand-in).
- Not built, so setting them refuses to start: `FIN_RAIL_STRIPE`, `FIN_RAIL_TROLLEY`, `FIN_BANK_FEED`,
  `FIN_TAX_AGENT`, `FIN_VAULT`, `FIN_CN_URL`, `FIN_PEOPLE_URL`, `FIN_PUSH_URL`,
  `FIN_IDENTITY_HMAC_KEY`; `=1` refuses for `FIN_RAIL_REVERSAL_ENABLED`, `FIN_LATE_FEES`;
  `FIN_REFUND_ADMIN_FEE_PCT` and `FIN_RESERVE_PCT` must stay 0. `FIN_RAILS` (`stripe,trolley`) may only name a
  subset of those two.
- Thin clients, each wired only when all three are set (two of three refuses to start): `FIN_VI_URL` /
  `FIN_VI_TOKEN` / `FIN_VI_CALLER_TOKEN`, `FIN_COMPLIANCE_URL` / `FIN_COMPLIANCE_TOKEN` /
  `FIN_COMPLIANCE_CALLER_TOKEN`, and `FIN_LEGAL_URL` / `FIN_LEGAL_TOKEN` (Legal's service token) /
  `FIN_LEGAL_CALLER_TOKEN` (Finance's `finance_31` caller token at Legal). Without Legal, no invoice issues: every
  approval needs Legal to confirm the client's contract is in force, carries the stated hash, is the right entity's,
  and was accepted by that client. Contract versions are Legal's `major.minor` (`"1.1"`). Client ids are 1-100 characters of `[A-Za-z0-9._-]` (they are the client's party reference at Legal).
- Schedule: `FIN_RUN_WEEKDAY` (`FRI`), `FIN_RUN_LOCAL_TIME` (`10:00`), `FIN_RECON_LOCAL_TIME` (`07:00`),
  `FIN_CLOSE_WORKDAYS` (5, 1..10).
- Money limits (money strings): `FIN_LIMIT_PAYEE_RUN` (2500.00), `FIN_LIMIT_PAYEE_30D` (10000.00),
  `FIN_LIMIT_FIRST_PAYOUT` (500.00), `FIN_LIMIT_BATCH_NET` (50000.00), `FIN_LIMIT_BATCH_ITEMS` (500, at most
  500), `FIN_RESTRICTED_BUFFER` (0.00, kept back from what a sweep may move), `FIN_1099NEC_THRESHOLD_2026`
  (2000.00; `FIN_1099NEC_THRESHOLD_2027` … `_2030` optional), `FIN_PAYEE_CHANGE_COOLING_OFF_H` (72, 24..720).
- `FIN_SEED_PATH` (`seed/fin_rules_seed.json`): another file only under the unpinned-seed rule of ADR 0009.
- Server tuning, read once at start by `src/serve.py` (a non-numeric or non-positive value refuses to start): `FIN_REQUEST_HEAD_TIMEOUT_SECONDS` (10), `FIN_KEEP_ALIVE_TIMEOUT_SECONDS` (5), `FIN_LIMIT_CONCURRENCY` (128 open connections, then 503), `FIN_SWITCH_INTERVAL_SECONDS` (0.001; only 0.0001 .. 0.05 starts, checked in force and printed: the check shared by every launcher, `src/launch_guard.py`, fix wave 26b) and `FIN_DRAINS_MAX` (512 concurrent graceful-close drains).

## First steps for Andre

1. `GET /fin/v1/rules` → approve the seed proposal: `POST /fin/v1/rules/decisions` quoting its `content_sha256`.
2. Counsel/CPA memos become rows: amend `FIN-CQ-01` / `FIN-CQ-11` with `status: verified` and
   `parameters.memo_ref`, approve with `acknowledge_weakening: true`.
   Contracts Andre approves at Legal as founder (ADR 0022) clear Legal's side of an invoice; `billing-readiness`
   shows each contract's renewal date under `contract_renewal`. Steps: `docs/deploy/railway.md`, "Founder contract
   approval (ADR 0022)".
3. `POST /fin/v1/controls/FC-05/results` — the token-roster access review (every 90 days).
4. Rate cards: `POST /fin/v1/rate-cards/proposals` then `/decisions`; profiles: `PUT /fin/v1/campaigns/{id}/commercial-profile`.

## The payout week (scheduler + Andre)

`POST /fin/v1/reconciliations/run` (daily) → `POST /fin/v1/payout-runs` (maker; a batch `proposed` with a
`content_sha256`) → Andre `POST /fin/v1/payout-batches/{id}/decision` (checker; above `FIN_DUAL_HUMAN_THRESHOLD` the
second approver sends its OWN request, `POST /fin/v1/payout-batches/{id}/second-approval` with only its token) → scheduler
`POST /fin/v1/treasury/funding` + Andre's funding decision (F4a) → after `FIN_RELEASE_DELAY_H` (12 h) the scheduler
`POST /fin/v1/payout-batches/{id}/release` (every gate re-runs per item) → rail webhooks via `payout_rail_gateway`
(`paid` / `failed` / `returned` / `destination_changed`; `POST /fin/v1/rails/{stripe|trolley}/events`, the only route
that caller reaches, ADR 0023). Andre's token on the release route is refused (403); no
caller token can approve.

## Search & Answer Intelligence (2): one read

`GET /fin/v1/invoices/{id}/status` (caller `seo_02` only): the invoice's status, entity, client id, kind, currency,
paid time and whether anything was refunded or charged back — no amounts, lines or legal references. `seo_02`
reaches no other route but the token-free `GET /health` (403 everywhere else, `tests/test_seo_route_allowlist.py`; ADR 0009 decision 2, ADR 0017
W3-2 / W3-5).

## The audit job (`audit_desk`): six routes

- `POST /fin/v1/invoices`: one line for a SOW the client accepted, at the price Legal reads from it. Andre still issues it.
  **One order is billed once** (`src/svc_orders.py`; every caller): the issued ZBM service
  invoices of one client, for one order and one line code, together never exceed the price Legal reads from the SOW. Andre's
  approval decides, under the lock that also issues. A draft bills nobody and blocks nobody, however many there are; a new draft
  is refused early only if an issued invoice stands in its way. The 409 names that invoice and says what to do. Same
  order = same order number, whatever its spelling; without a number, the same SOW version or acceptance. So instalments and
  other work (another line code) under one SOW are fine, a second full bill is a 409. An invoice of the audit desk is always
  the whole price and stands alone. No readable price: one invoice. Legal silent: the desk gets no draft, nobody gets an
  approval where another invoice could be doubled.
  **No single invoice is higher than the price its client signed** (Andre, Dec 25, 2026): every caller and kind (service, retainer,
  subscription, media buy) whose `legal_ref` is a SOW (`sow`, `sow_*`), at the draft and again under the lock at the approval. To
  bill more the client signs a new SOW. Legal silent: a draft is taken, the approval waits, unless the price was read at the draft.
  Where Legal can name no price nothing is refused for it; `price_check` on the invoice says what is missing: no price in the SOW,
  a kind of agreement Legal shows no price for, an MSA or insertion order. ZBC deposits have no such check. Monthly invoices (retainer, subscription) are not covered.
- `POST /fin/v1/invoices/{id}/stripe-checkout`: the payment page, only for its own invoice, never once money was seen on it.
- `POST /fin/v1/invoices/{id}/stripe-checkout/replace`: the link went to a wrong address: the old page is closed at Stripe
  first, then a new one. `GET /fin/v1/audit-desk/drafts/{request_id}`: did this draft request make an invoice.
- `POST /fin/v1/invoices/{id}/stripe-checkout/close`: the order is over: every open page of the invoice is closed at Stripe,
  nothing else (no void, no refund). `pages` is what Stripe says now, never what was asked: `closed`, `paid`, `being_paid`;
  503: not sure, ask again. The same id asked again closes what is open then. It needs no ALLOW and no SOW in force.
- `GET /fin/v1/audit-desk/money-setup`: our own payment setup, asked before a client gets an invoice: the two addresses
  Stripe sends clients back to (the desk knows the portal and compares), and `events`: `ok`, `never` (none yet, none due),
  `refused` (a page is over for five minutes, no signed event came since it was made, and the last two deliveries or more were not signed
  with `FIN_STRIPE_WEBHOOK_SECRET`; the count is in memory only) or
  `silent` (a payment page ended more than an hour ago and no signed event came since it was made). Asks nobody, writes
  nothing, names no client (`src/svc_money_setup.py`). The hourly job opens a break for Andre (`stripe_events_missing`) at
  `refused` or `silent`; it ends by itself with the next signed event.
- `POST /fin/v1/invoices/{id}/audit-status`, body `{}` (anything else: 422): a POST because it asks Stripe and books what
  Finance had not heard of; repeat it freely, every answer is new. **Act only on `deliver_ok`**.
  True only if exactly the price is here now and nothing is open, held, pending, unread or unclear, AND
  Stripe, asked at that moment, says the same as the journal. `state` says why not: `none`, `on_its_way`, `here`, `part`, `extra`, `disputed`, `gone`, `unclear` (causes in `unclear`;
  a break tells Andre). `stripe`: `ok`, `busy`, `failed`, `disagrees`, `not_needed`. 503 means nobody knows yet, never "no".
  `why` names every reason of a no; a cause that lasts a day (Stripe not readable, a refund pending) opens a break.
  A signed Stripe event is a claim: until an answer asked for after it agrees, there is no yes. After an hour the hourly
  job opens a break with both words (`stripe_event_unread`); the no stays until Stripe agrees, or Andre ends it through
  `POST /fin/v1/breaks/{id}/resolution` with a `reason`. An event that names no payment holds every yes that long.
  `asked_at` is now; `stripe_unchanged_since` since when Stripe says exactly this (null: part of it was not answered).
  `settled` / `settled_after`: no money can move any more without somebody here acting. Counted from the day each movement
  happened (Stripe's or the bank's day; without one, the booking), by its kind and never by who booked it: card payment 540
  days, bank transfer or debit 70, refund 40, any movement of a Stripe dispute and its end 180 (sources in
  `src/svc_audit_desk.py`).
- A dispute Andre opened by hand and closed as `lost` stays `dispute: open` until at least its amount went back since it was
  opened, or until he posts the outcome `settled` with a `reason`.

Where that money stands in the books follows from its sum alone, never from what came first: the client owes the price minus
what is here, anything beyond the price is unapplied, a loss is the client's debt and never our expense. If the entries say
otherwise, Finance moves the difference with `F14`, which never touches cash, names its cause and cannot be reversed. Money
that was taken back twice reads `unclear` (`MORE_WENT_BACK_THAN_CAME`) until the client paid the difference. A payment of
exactly the price that came before the approval counts once Andre approves. An invoice whose own entry was reversed gets no
yes and no page. A bank line Andre reversed by mistake: reverse that reversal, then settle it.
`second_payment_on_its_way` beside a yes: the price is here and another payment of his for it is running; Andre has a break
and must stop or refund that one, and nothing is `settled` meanwhile.

Whose payment it is, the page says on which it was made (Stripe is asked if Finance does not know it yet), never the payment's
metadata. If the two name different invoices, both read `unclear`, nobody gets a page, and Andre refunds it. A payment made on
no page of ours counts for no invoice of the desk; for other callers' invoices it stays as it was. A receipt counts only
within its own company, whatever its memo says.

What is here is computed only from the journal (`src/money_now.py`, `src/svc_money.py`), each movement under its own Stripe
or bank identity. The same account decides for every caller whether an invoice is paid and whether a page may exist.
One movement has one identity, Stripe's transaction or the bank's own reference, and is booked once whoever reports it first:
event, status, bank feed, return or Andre; the second one adds what is missing (a fee, a confirmation). The same reference
with another amount or payment books nothing and opens a break. Two wires of one amount on one day have two references and
stay two; without the bank's own reference nobody can tell them apart, so Andre must use that one.
`POST /fin/v1/receipts/{id}/movements` (Andre only) books ONE movement Finance is missing: a Stripe one only if Stripe shows
it now, a bank one under the hash of the bank's reference. Known already: 200 with `already_booked`. A bank line that counts
for no invoice yet (the client paid a difference back) is given to this payment; a payment whose page and metadata disagree
goes to the page's invoice. Money in by hand is shown as `by_hand` and has a break until the bank feed brings the same line.

It never approves, voids or refunds (403). `src/svc_audit_desk.py`, `tests/test_audit_desk_*.py`. Not deployed: no token for
this caller is set anywhere.

## Voiding an invoice that had a payment page (ADR 0061, needs Andre's approval by name)

`POST /fin/v1/invoices/{id}/void` with `close_pages: true` (Andre only): every page of the invoice is closed at Stripe and read
back. Only if Stripe says of all of them that they are expired and that nobody tried to pay, and nothing else ever happened
to the invoice, it is voided. Paid, tried, held, disputed or refunded: 409. Not sure: 503, nothing voided (a page may be closed
already). Without `close_pages` it is as before: any page refuses.

## Gateway callers: one route each (ADR 0023)

`rail_gateway` (the internet-facing `stripe-gateway`'s caller) reaches exactly `POST /fin/v1/stripe/events`;
`payout_rail_gateway` (payout-rail webhooks; no deployed service holds it yet) reaches exactly
`POST /fin/v1/rails/{stripe|trolley}/events`. Both get the token-free `GET /health` like anyone else and 403
everywhere else (`api.NAMED_ROUTES`, enforced before any route; `tests/test_gateway_route_allowlist.py`). Until ADR
0023 the gateway's token read every route open to any caller (invoices, treasury, breaks, audit export) and could post
payout-rail events (AEGIS A1 M1); on Railway, read `GET /fin/v1/rules` with your `onboarding` token instead.

## Money that comes back, and sweeps (AEGIS round 17, ADR 0009 amendment)

- A client deposit the bank returns (ACH return): `POST /fin/v1/receipts/{receipt_id}/return` (bank_feed or Andre)
  posts F1r. If creators were already accrued against it, a deposit shortfall opens and blocks runs, releases,
  sweeps and refunds until Andre's `POST /fin/v1/treasury/top-ups` names its `shortfall_id`.
- A margin sweep (and funding, top-ups, refund payments) is posted and anchored BEFORE the bank is asked; a bank
  refusal is undone by a recorded reversal; an unknown bank outcome keeps the posting, opens a break and retries with
  the same key. `sweepable` already subtracts sweeps that are proposed, approved or in flight.
- Treasury liabilities are absolute per sub-ledger; reconciliation L4 compares every sub-ledger, not only totals.
- New settings: `FIN_MAX_RATE_PER_1000` (`"1000.00"`), `FIN_MAX_CERTIFIED_VIEWS` (10^12), `FIN_WITHHOLDING_BASIS`
  (`gross`; `gross_minus_netting` only with CPA row FIN-CQ-16 verified).
- `FIN_MAX_INVOICE_TOTAL` (`"250000.00"`, money red team RTM-09): an invoice draft above it is refused with
  `INVOICE_ABOVE_MAXIMUM`.

## Media buys and client receipts (ADR 0009 amendment, Oct 5 2026)

ZBM buys media as principal, prepaid, ACH or wire only; the vendor is paid only from cleared money (FIN-31).
`POST /fin/v1/media-buys` (Andre: client, media type, vendor ref, description, flight, vendor cost, optional
`markup_pct`, `display` breakout|blended, `legal_ref`) → Finance drafts the prepayment invoice → Andre issues it
(`/fin/v1/invoices/{id}/decision`, F12) → the bank feed matches the payment (F11a; buy `prepaid`) → after the hold,
Andre records what he paid the vendor (`POST /fin/v1/media-buys/{id}/vendor-payments`, F12v) → once the vendor is paid
in full and the flight has run, `POST /fin/v1/media-buys/{id}/delivery` posts revenue and cost together (F12r).
`POST /fin/v1/media-buys/{id}/cancel` voids an UNPAID buy (F12c); `GET /fin/v1/media-buys/{id}` reads one.
Every matched payment makes a client receipt; the scheduler sends it with
`POST /fin/v1/client-receipts/{id}/send` (client-mail stand-in: nothing is sent, it stays `pending_send`).
Settings: `FIN_MEDIA_DEFAULT_MARKUP_PCT` (`"15.00"`), `FIN_MEDIA_MAX_MARKUP_PCT` (`"100.00"`, at most `"500.00"`),
`FIN_MEDIA_RELEASE_HOLD_BD` (2 business days, 2..10; founder M11, the business-account ACH dispute window).
Card (founder M10): only on an invoice containing Revenue Recovery or SEO audit services of at most `FIN_CARD_MAX_INVOICE` (`"5000.00"`, which is also
the maximum), never with a surcharge, and only when `FIN_CARD_PREPAYMENTS=1` (default off).

## Stripe: ZBM client payments (ADR 0009 amendment, Oct 5 2026)

Off unless `FIN_STRIPE_INCOMING=1`. ZBM only; ZBC deposits never go through Stripe (custody, FIN-CQ-02).
`POST /fin/v1/invoices/{id}/stripe-checkout` (Andre or `onboarding`) makes a Stripe-hosted payment page for an issued
invoice: ACH always when the invoice allows ACH, a card only when the card rule passes at that moment. It hands back the
open page if one exists; an open page that is no longer right (amount or methods changed) is closed at Stripe first,
and if it cannot be closed no new page is made. `GET` on the same path lists the pages made for an invoice. The
scheduler runs `POST /fin/v1/jobs/stripe-sessions/run` daily: it closes every page whose invoice is no longer issued or
that offers a method the invoice may no longer be paid with.
`POST /fin/v1/stripe/events` (caller `rail_gateway`; in production the `stripe-gateway` binary in `services/orchestrator-go`, which is what Stripe calls) takes `{request_id, payload, signature}`: the webhook's RAW body and
its `Stripe-Signature` header, untouched. Finance verifies the signature, then reads the payment, dispute or payout back
from Stripe and books that (F13/F13f payment and fee into 1060 Stripe balance, F13x a payment that failed afterwards,
F7/F7a/F7l disputes, F13p/F13q payouts to 1010). A 503 means "Stripe could not be read; send it again". Reconciliation
L3 compares 1060 (less payouts in transit) with Stripe's balance.
Settings (all required when on; refuses to start otherwise):
- `FIN_STRIPE_SECRET_KEY_FILE`: absolute path to a file, mode 600, holding a `sk_test_`/`rk_test_` key (or
  `sk_live_`/`rk_live_` with `FIN_STRIPE_LIVE=1`; a restricted `rk_` key needs write on Checkout Sessions and read on
  Checkout Sessions, PaymentIntents, Charges, Refunds, Disputes, Balance transactions, Payouts and Balance). Finance asks
  once for each kind at the start and every hour; a refusal (401, 403) is a break at once and `key_refused` in `/health`:
  until it is put right no paid client gets a yes. Interim until the vault exists.
- `FIN_STRIPE_WEBHOOK_SECRET_FILE`: the endpoint's `whsec_` secret, same file rules.
- `FIN_STRIPE_SUCCESS_URL`, `FIN_STRIPE_CANCEL_URL`: https pages Stripe sends the client back to.
- `FIN_STRIPE_LIVE`: `1` only for live keys.
Webhook events to subscribe (services/finance-py/src/stripe_webhooks.py): `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`,
`checkout.session.expired`, `payment_intent.succeeded`, `payment_intent.payment_failed`,
`charge.failed`, `charge.refunded`, `charge.refund.updated`,
`refund.created`, `refund.updated`, `refund.failed`,
`charge.dispute.created`, `charge.dispute.updated`, `charge.dispute.funds_withdrawn`,
`charge.dispute.funds_reinstated`, `charge.dispute.closed`, `payout.created`,
`payout.updated`, `payout.paid`, `payout.failed`,
`payout.canceled`.

## Reconciling the local log with the ledger

Identical to compliance-py / verification-py. If start-up refuses with a VOIDABLE problem (a commit that failed
after its anchor, a truncated tail, a newer lease from another instance, a version event with no local decision),
restart with `FIN_RECONCILE_MODE=1` (only reads and the reconcile route answer), read `GET /fin/v1/reconcile`
(Andre's token), then `POST /fin/v1/reconcile` with exactly the `head_sha256`, `void_lines` and `void_event_ids` the
plan lists; restart without the flag. FATAL problems (an unanchored local line, a missing cited event, foreign
anchors, an empty log against a ledger that anchors one) cannot be reconciled: restore the data directory.

## Tests

```bash
cd services/finance-py && python3 -m pytest -q          # no network (a socket guard fails any attempt)
LEDGER_BIN=/path/to/ledger-rust/target/release/server python3 devtools/live_run.py --ports 19450,19451,19452,19453
```

The run's work directory (ledger and service logs) is removed when the run ends, passed or failed; set
`LIVE_WORK_DIR=<dir>` to keep it inside `<dir>` (the run prints where; fix wave 26b, C6-2). This script read
`FIN_LIVE_WORKDIR` before (C5-7); that name still works, with a deprecation notice.

Test counts: [`docs/test-counts.md`](../../docs/test-counts.md), generated by CI (no hand-written count here: the
one this line carried went stale, wave 25). Fix 18 (Sep 27, 2026, commit `e3088a2`) added the 59 tests of `tests/test_aegis_r17.py`;
its live run was 33/33 with the review-10 ledger binary, on ports 19550-19553 passed with `--ports` (the default
is 19450-19453, as above).

`devtools/live_server.py` runs the service with the test fakes and a settable clock (devtools only, never
production). `devtools/gen_rules_seed.py` regenerates the seed (its SHA-256 is pinned).

## Test clients (ADR 0028)

A client id starting `zz-test-` is a test client (the client acceptance runbook, step 8): Finance refuses its
billing profile, any invoice draft and any invoice approval (409).


SEO Technical Audit invoices use `seo_audit_services`. Like Revenue Recovery, they may accept cards only with
`FIN_CARD_PREPAYMENTS=1`, up to $5,000 in USD with no surcharge; mixed media or strategy invoices stay ACH/wire.
This code change does not enable the switch or change any deployed Stripe endpoint. The read-only helper
`python devtools/stripe_webhook_events.py` prints the canonical webhook subscription list, including refund events.

### Dormant standalone housekeeping runner

`src/housekeeping_runner.py` is an optional one-shot client, not the Finance server or its scheduler. It is disabled
by default and never opens `FIN_DATA_DIR`. Its `FIN_HOUSEKEEPING_` configuration prefix comprises
`FIN_HOUSEKEEPING_ENABLED` (absent/0 disabled, exactly1 enabled), `FIN_HOUSEKEEPING_ORIGIN` (trusted origin only),
`FIN_HOUSEKEEPING_SERVICE_TOKEN`, `FIN_HOUSEKEEPING_CALLER_TOKEN` (dedicated optional `ops_cron`, distinct from bearer),
and `FIN_HOUSEKEEPING_DEADLINE_SECONDS` (integer1–120, default60). No mapping, secrets, schedule, image entrypoint
or production activation is added here. The caller reaches only POST stripe-sessions/run; scheduler is unchanged.
See [runner procedure](../../docs/runbooks/housekeeping-runner.md) and [ADR0036](../../docs/adr/0036-dormant-housekeeping-runner.md)
for unknown/degraded outcomes, no automatic retries, owned-worker deadline/reaping and separate activation gates.

### Optional ZBM receipt mail

Default `FIN_RECEIPT_MAIL_PROVIDER=disabled` does not read receipt credentials or send mail. Explicit `resend`
requires `FIN_RECEIPT_MAIL_PROFILE_ID`, `FIN_RECEIPT_MAIL_PROFILE_REVISION`, `FIN_RECEIPT_MAIL_FROM`,
`FIN_RECEIPT_RESEND_KEY_FILE`; `FIN_RECEIPT_MAIL_DEADLINE_S` defaults to10 (1–30). Container entrypoint optionally
materializes `FIN_RECEIPT_RESEND_KEY`, including when app mode is disabled. No provider activation is authorized by
this implementation. See [ADR0038](../../docs/adr/0038-receipt-provider-workflow.md) and its runbook. Existing
scheduler send route is retained; `sent` denotes API acceptance only. Legacy attempts require review, never a new
key or guessed sender. Provider ID is private journal evidence. External rollback enforcement remains required.

### Dormant operational observations

`FIN_OPS_OBSERVER_ENABLED` defaults to0; exactly1 enables the observation-only core with the existing claimed
`FIN_DATA_DIR`. `FIN_OPS_HEALTH_URLS` defaults to empty/unconfigured; optional fixed finance/legal/compliance/ledger
aliases identify trusted operator-configured HTTP(S) roots, without credentials/query/fragment. Optional distinct
`ops_alerts` reaches exactly POST /fin/v1/ops/observations/run. No sender, cron, provider or IaC is activated.
Coverage/unknown persistence must be inspected with counts; zero conditions is not complete health. See
[ADR0039](../../docs/adr/0039-dormant-ops-observer.md) and [observer procedure](../../docs/runbooks/ops-observer.md).

### Founder receipt backlog

GET `/fin/v1/client-receipts/backlog` requires the service bearer and Andre approval, with optional strict `limit`
(1..100, default50) and opaque `cursor`. It is a bounded read of recorded client receipts, including unknown states;
authorized success writes nothing. Existing rejected-founder auditing remains. No settings or provider calls are added.
Payment date, creation/elapsed age, legacy sent time and Finance-recorded acceptance-slot time are separate fields.
Acceptance presence is not validation or delivery; no contractual receipt deadline is inferred. Snapshot changes return409;
5,000-record capacity overflow returns503 rather than a partial complete-looking page. See
[receipt backlog runbook](../../docs/runbooks/receipt-backlog.md) and [ADR0040](../../docs/adr/0040-founder-receipt-backlog.md).

### Offline copied-evidence inventory

Standalone `devtools/inventory_copies.py` accepts an explicit owned copies directory and a new report file under an existing owned0700parent.
It reads copied bytes only; no Service/API/ledger/provider startup, replay, financial action or restore permission.
Exit0 means structural inventory, not authenticity/completeness/readiness. See
[offline inventory runbook](../../docs/runbooks/offline-recovery-inventory.md) and
[ADR0041](../../docs/adr/0041-offline-recovery-inventory.md). No new environment or production wiring is added.
