# Revenue Recovery, integration 8: what is merged and how a scan runs now

Branch `claude/rr-int8-1-20261224`, from integration-7 `c5ccda52`. Made-up data only; no real store, ledger or client.

| # | Merged | Conflicts | What was decided |
|---|---|---|---|
| 1 | orders-read fix `ad4e2b2e` | none | one owner of order identity per read |
| 2 | exact numbers `020199b1` (= `f55fe574` + round 6 rule tests) | imports in `api.py`, `rr_report.py` | the round 6 code was missing and is written here: `ExactInt`, `ExactBool` on every request model; the number cap asks the schema (14,000) |
| 3 | creds-4 `0696dc30` | none | the orchestrator's allowlist, one choke point per caller |
| 4 | follow-up rule tests `b2370751` | none | the code is written here |
| 5 | lane D `07e3f710` (HTML report, kept files, private link, portal page) | `devtools/rr_report.py` | both flags kept; the page renders from `first_report` |
| - | Lane J `527ad3b7` | 5 files, two designs of the orders read (Q-I7-2) | **not merged** |

## Entry point to ledger

```
POST /revenue-recovery/scan (orchestrator-go cmd/orchestrator)
  -> client.StoreSnapshot: POST /stores/snapshot; decides from the coverage note which checks can run
  -> eight order and fixture checks
  -> broken-store-flows, refund-anomalies, shipping-fee-leaks, failed-payments: when their records are there
  -> revenue-anomalies (new): covered AND revenue_orders there; sent with taken_at, complete_from, store_timezone
  -> coupon-leaks (new, last): covered AND coupon_uses there; detection-py records a claim on the ledger (rr_store)
  -> correlation -> honestCoverage -> ledger events (started, findings, completed) -> the scan result
rr_report.build_report (every check) or rr_report.first_report (the first client audit) -> Markdown, JSON
```

- A check marked covered whose records are missing is not run and is passed on as NOT COVERED.
- A check marked covered without `taken_at`, or for revenue without `complete_from` and `store_timezone`, refuses the
  snapshot before any check runs. Not covered: it is not called.
- Any check that fails fails the scan, and the scan writes nothing. A coupon claim recorded before that stays; the same
  records asked again give the same claim and the same figure, so a retry is safe. It can only lower a later figure.
- The coupon route's ledger deadline is 8 s, under the 10 s the orchestrator gives one call.

## The first client audit (`rr_report.first_report`, `devtools/rr_report.py --first`)

Stacked discounts and broken store flows as found; failed payments as a count, with no dollar figure in any field or
sentence; every other check listed as "not part of this first audit"; no yearly projection.

## A dollar figure never exceeds money that moved (`zbm_schema/money_moved.py`)

One module holds the rule; every check that prices an order asks it (`tests/test_money_moved.py` fails when one does
not, and drives them all with every payment state and with random stores).

| Order | Figure |
|---|---|
| **any state but the ones below**, a word nobody knows included (partly paid, authorized, pending, expired, voided, no state given) | none, in any check |
| paid in full (`paid`; `completed` from sources that are not Shopify) | stacked discounts and coupon uses: at most what the customer paid for the items; shipping: at most the money kept |
| partly or fully refunded | refunds: at most the money refunded; shipping: at most the money kept; not in the discount check |

The rule names the states that may have a figure; it does not list the ones that may not. The refunded states may have
one only in a check that holds its figure to the refund. A word Shopify adds later fails the whole store read first
(`shopify_models.FinancialStatus` is a closed list), but the rule does not rely on that.

The read counts the orders of the first row (`coverage.orders_without_figure`), and the Markdown and HTML reports say how
many there are and why. The store connector still hands partly paid orders to the discount check (main pins that): the
finding stays, without a figure.

## Proof

`services/detection-py/devtools/joint_scan.py --orchestrator BINARY` runs both real programs together over HTTP with
signed requests. Stand-ins: Shopify, Compliance, the ledger. pytest does not run it (no Go toolchain there).

## Not proven

A real Shopify store, the real ledger-rust binary in the joint run, a container, load, two replicas. Every store switch
is still off by default and none is set in `.railway/railway.ts`.
