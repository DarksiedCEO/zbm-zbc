# Contract: reading a store of real size

Owner: `services/detection-py/src/store_connector/` (`progress.py`, `shopify_client.py`, `service.py`). Tests:
`tests/test_long_reads.py`, `tests/test_store_measure.py`, in front of a store that costs points and time
(`tests/_metered_shopify.py`). Written Dec 24 2026 after red team round 2, L21: a store with about 1,000 ordinary orders
in 60 days could never be read, because everything fetched was dropped at the deadline and every try began at page one.

## What the caller sees

`POST /stores/sync {client_id}` is one **step** of a read. Path, body and the 200 are what they were.

| answer | meaning | what to do |
|---|---|---|
| 200 | the read is complete, the snapshot stands | scan |
| 409 `STORE_READ_NOT_FINISHED`, `progress: {orders_read, orders_expected, seconds_left}` | the step's time was up; every page is kept | ask again at once; it costs no read of the day. `seconds_left`: what is left of asking, by what this store's orders cost so far, without the pauses between steps. For the audit both are there from the first step; both are null while Shopify does not say how many orders there are (without the audit's switches: until the second step) |
| `STORE_UNAVAILABLE`, `STORE_THROTTLED`, `STORE_AUTH_REFUSED`, `STORE_SHOP_UNAVAILABLE`, `STORE_READS_DISABLED`, `LEDGER_COMPLETION_UNRECORDED` | as before; pages already read are kept | as before; the next sync goes on from there |
| `STORE_DEADLINE_EXCEEDED` | a whole step brought no page | as before |

`GET /stores/{client_id}/status` has `read_open: {orders_read, orders_expected, seconds_left, opened_at, steps}` while a read is open.

A step is free when the step before it brought pages. Otherwise it is one of the day's reads. So a read that gets
nowhere ends at the daily limit, and one that goes on ends at its limits (`max_orders`, `max_cost_points`, both for the
whole read, both settings of the connection: at most 10,000 and 1,000,000).

## What a read is

- It speaks for the moment it was **opened** (`taken_at`). Orders placed later are not in it.
- Pages come newest first, after the last kept cursor. If Shopify does not take an old cursor any more, the read goes on
  by date; the second of the last order is included, so that none beside it is lost, and exact repeats are taken out.
- An order's state is the one on the day its page came. A read of several steps therefore ends with one look at every order
  that **changed since it was opened** (`updated_at`). The changed order is a second copy: `order-identity.md` decides
  which counts, or leaves the order out. `coverage.window.over_time` says it: `{steps, opened_at, finished_at,
  changes: all | part | not_seen, changes_looked_at}`; absent for a read in one step.
- `read_orders` alone sees 60 days back from **now**. The oldest hours of the window leave while a long read goes on, so
  `requested_start` moves with them.

## What is kept, and for how long

Only the fields the queries name. No customer id: a digest under a random key of this read stands for it. A read belongs to
its registration (shop, credential reference, approval, switches, query text); under another one it is deleted, never
taken up. Deleted: when the snapshot stands, when the client is no longer registered, when it brought no page for half of
`snapshot_max_age_hours` (12 h by default). **A read that goes on is never thrown away for its age** (Dec 25 2026, red team
SIP-2: with many big stores read in turn, each step came too late and none ever ended). It ends at its limits of orders and
points. A snapshot of several steps may be kept for `snapshot_max_age_hours` from the moment the read ended, because it may
take longer than that; `taken_at` stays the moment it was opened. Whoever asks for many reads should finish few at a time:
the steps of one store are what `seconds_left` counts, the wait behind the others is not in it.

It lives in process memory; a restart loses it, and the next sync begins again. With `RR_STORE_PROGRESS_DIR` (a private
folder) **and** `RR_STORE_PROGRESS_KEY_FILE` (64 hex characters) a sealed copy of each page is on disk too and a restart
loses nothing. **Do not set them**: ADR 0020 says snapshots are never on disk, and that stands (decided Dec 24
2026). A restart begins the read again.

## What the scan gets

One scan request takes 1,000 records of a kind, and a scan writes one event for each finding. So a read of over 1,000
orders is judged in the reader first, by the checks' own code (`store_connector/hand_over.py`): `orders` holds the 500
stacked orders with the largest amounts, `payments` the records of the first 500 purchases never paid (approvals that can
still be captured first, then the newest). The account of each question says what the others come to (`kept_back`,
`not_listed` in `check-account.md`), so the totals are those of the whole store and only the lists are short; the page says so.
Unpaid orders with a later paid one stay named one by one, those not handed over in `coverage.orders_paid_later`. Should
even that not fit the snapshot's 7 MB, half as many are listed, and so on. **With the audit's switches on, no number of
orders, codes or unpaid orders ends a read any more.** Without them (main's switches) over 1,000 is still
`STORE_SNAPSHOT_TOO_LARGE`. The refund, revenue and shipping checks, which are not part of the audit, need every order at
once and are NOT COVERED above 1,000 records.

If Shopify does not say how orders were paid (`paymentGatewayNames` refused), every paid order is handed over as
`payment_method_not_read` and gets no dollar figure; `order_fields_refused` and `orders_without_figure` say why.

## Before anybody pays

`POST /stores/measure {client_id}` -> 200 `{client_id, orders_in_window, exact, limit, readable: yes | no | unknown,
reason, read_seconds, steps, checks, missing}`. One small count; when the size fits, up to ten orders spread over the
window, ten products, one collection and the menus are asked for with the read's own queries, and dropped. So what Shopify
refuses to this credential, it refuses here.
The rules before the call are the sync's (kill switch,
registration, Compliance's ALLOW, ledger first), 24 a day for a client. **`unknown` is never a yes**; its reason is one of
the sync's words, or `COUNT_NOT_EXACT`. `no`: `AUDIT_CHECKS_OFF` (next paragraph),
`MORE_ORDERS_THAN_LIMIT`, `MORE_POINTS_THAN_LIMIT`,
`MORE_TIME_THAN_LIMIT` (the read would be older than half of `snapshot_max_age_hours` before its end, and begin again),
`PAYMENT_METHODS_REFUSED` (the missing right: to read `Order.paymentGatewayNames`, how an order was paid; without it no
amount can be given), `STORE_QUERY_TOO_COSTLY`, `STORE_CURRENCY_UNSUPPORTED`, `STORE_SHOP_MISMATCH`,
`NOTHING_TO_AUDIT` (next paragraph but one). Time and points are estimates. No order counts as less than 40 points; what
Shopify charges for the ten orders, with half as much again, counts when it is more, so a store with long orders is priced
by its own. Ten orders do not prove the price of all: a few very long ones between them can still cut a read
(`cost_budget`), and the report says so.

**Nothing to judge is a no** (red team CF-1). Every question of the report needs something to look at: an order of the window
that is neither a test nor cancelled, a product, and a menu link (any link: a menu that leads only to pages is judged and
said to be). `missing` names what is not there: `orders`, `products`, `menus`, in this order; it is `[]` in every other
answer. With more than ten orders, "none" means none of the ten looked at. It is about the store and not about us: the order
ends without money, and the client is told what is missing.

**One bad record never loses the store** (red team GRE-1). Orders, products and collections are read one by one when a page
is not what we expect: one that cannot be read is left out, counted and told on the page. When more than half of a list
cannot be read the answer is `STORE_RESPONSE_INVALID`. `measure` and the paid read use the same code for it; `measure` sees
only what it looks at, so a store whose later records are mostly unreadable still gets a yes, and its read is refused.

**A yes means a report.** The report needs `discount-misuse-v1`, `failed-payments-v1` and `broken-store-flows-v1`. The last
two are off by default: `RR_STORE_PAYMENT_CHECKS_ENABLED=1`, and `RR_STORE_CATALOG_READS_ENABLED=1` with
`"catalog_reads": true` in the client's connection. While one of them is off, the store is not asked and the answer is `no`
with `AUDIT_CHECKS_OFF`: our setup, not the client's store. `checks` names those that are on; a yes always has all three.
Should one go off after the yes, `/stores/sync` answers the caller `audit_desk` 503 `AUDIT_CHECKS_OFF` and reads nothing,
until it is on again; other callers read as before. Tests: `tests/test_every_yes_ends_in_a_report.py`,
`tests/test_store_measure.py`, `tests/test_one_bad_record.py`.

## Whose matter "not connected" is

`NOT_CONNECTED` of status, sync and snapshot has a second field, `because` (in `status` beside `reason`, else in `detail`):
`CONNECTIONS_NOT_CONFIGURED`, this service has no connections file, for every client at once: ours to mend, Andre is told and
no client is; `CLIENT_NOT_REGISTERED`, there is a file and this client is not in it. `measure` answers `unknown` with the
reason `CONNECTIONS_NOT_CONFIGURED` or `NOT_CONNECTED`.

## Why pages and not bulk operations

A bulk query is started by a mutation, and we promise to refuse everything but reading; its result lies on another host
under a signed address; it is finished some time later; nested lists are limited. The points it saves are not our
bottleneck: 10,000 orders take about half an hour, at one page after another.

## To be checked against Shopify's docs or a real shop

- `updated_at:>=` and `created_at:<=` in the orders search, two terms side by side meaning both. If the first is not
  known, Shopify may answer with every order: the look then stops at a quarter of the read and says `part`.
- That a cursor still works minutes or hours later, and which error an old one gives (any error that is not about points,
  access or the shop counts as "not known any more").
- `ordersCount(query:, limit:)`: fields, price, and that `read_orders` is enough.
- That orders with the same second keep one order in the list.
- The price of a field, the bucket size, the time of one answer.
