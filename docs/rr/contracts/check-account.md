# Contract: what a check judged (the account)

Owner: `services/detection-py/src/zbm_schema/account.py`. Tests: `tests/test_check_account.py`,
`tests/test_page_tells_the_truth.py` (against an independent count), `orchestrator-go/cmd/orchestrator/store_accounts_scan_test.go`.
Written Dec 24 2026 after red team round 2 (L1 to L5, L10, L15): the page said "found nothing wrong" of orders nobody
had looked at, because findings travel and the work behind them did not.

`{question, read, looked_at, left_out: [{word, n}], rules: [{word, value}], cut_by, paid_later, found, listed, not_covered}`

- `read = looked_at + everything left out + not_covered`. An account that breaks this cannot be built, by anyone.
- `found` counts in the unit of the question (unpaid orders, not groups); `listed` is the number of findings.
- `paid_later`: the ids of the orders left out under that word, all of them (but see `not_listed`), so the page can name each.
- `kept_back: [{word, n}]` (stacked codes only, words `under_two_codes`, `nothing_beyond_one_code`): orders the reader looked at itself and did not hand
  over, because they cannot be a finding. They are part of `looked_at`, not of `left_out`. The check demands
  `looked_at = handed over + kept back + not listed`, exactly. The page counts them as judged.
- `not_listed: {found, with_amount, estimated_usd, paid_later}` (stacked codes and unpaid orders, a read of over 1,000
  orders only): what the reader found with the check's own code and does not hand over, because the list is bounded
  (`store-read.md`). `found` is part of `looked_at`, and the check adds it to its own `found`; the report adds
  `estimated_usd` to the check's total. `paid_later` is a number: the ids are in the coverage note, `orders_paid_later`,
  and the report refuses a scan where they are not all there.
- `not_covered` (the two questions about menu links only): links that lead to no product and no collection, and the store
  says so: every menu item type but `PRODUCT`, `COLLECTION` and `HTTP`, and a typed address (`HTTP`) with the reader's
  word `outside` or `own_other`. Neither judged nor "not judged": the 90 % is of the rest, and one sentence gives their
  number. A menu with only such links has nothing to check, which is enough. Any other typed address stays "not judged":
  it can hide a dead product (L4).
- `leads_to` / `leads_to_handle` (on a menu item of the catalog, type `HTTP` only, absent when the reader does not say):
  `outside`, `own_product` or `own_collection` with the handle, `own_other`, `unknown`. Never the address. A handle the
  store has makes the item the link it is (`StoreCatalog.resolved`); one it does not have is "not judged"
  (`typed_not_found`), no finding, because Shopify can send an old address on to a new page.
- `cut_by`: the read ended before the end of the store. How much lies beyond is unknown.

| step | who | what |
|---|---|---|
| open | store reader (`store_connector/accounts.py`) | what was read; what it had to leave out; `cut_by`. Snapshot field `accounts: {check: [...]}`, only when the payment or the catalog switch is on |
| carry | orchestrator-go | passes a check its own list as `accounts` in the detect request, unread; an answer without them is an error |
| close | the check | what it could not judge; `found`, `listed`. Answer field `accounts`. Not its own, or not fitting the records: 422, no findings |
| keep | orchestrator-go | all closed accounts as `accounts` in the scan result, unchanged |
| say | `rr_report.scan_accounts`, `rr_report_html` | refuses a result without accounts, or whose accounts do not fit the checks that ran and their findings. Every sentence about a check comes from its account |

The page: nothing judged = "Could not check". Nothing found with less than 90 % judged, or a cut read = "This is not an
all-clear". Only when all six questions are above that does it say "a real result". `X-Report-Complete: yes | partly |
no` says the same for the person who releases the report.

The open form (`OpenAccount`) has no `paid_later`, `found`, `listed` or `not_covered`, so a request cannot carry a finished account.

## Questions

| question | check | on the page | counts |
|---|---|---|---|
| `stacked_codes` | discount-misuse-v1 | Discount codes used together | orders |
| `unpaid_orders` | failed-payments-v1 | Payments that never completed | orders |
| `dead_links` | broken-store-flows-v1 | Menu links that lead nowhere | menu links to products and collections |
| `empty_collections` | broken-store-flows-v1 | Menu links to empty collections | menu links to products and collections |
| `unbuyable_products` | broken-store-flows-v1 | Products shoppers can open but not buy | products |
| `free_items` | broken-store-flows-v1 | Items on sale for $0.00 | products |

## Why something was left out (the one list)

| word | sentence |
|---|---|
| `test_order` | Test orders |
| `cancelled` | Cancelled orders |
| `not_paid` | Orders whose payment has not come in |
| `refunded` | Orders with a refund |
| `money_unreadable` | Orders not in US dollars, or with an amount we could not read |
| `too_long` | Orders with too many items or discounts to read in full |
| `changed_later` | Orders changed after they were placed |
| `other_discount` | Orders with an automatic or manual discount, where we cannot tell what each code gave |
| `shipping_code` | Orders with a discount code for shipping |
| `some_items_code` | Orders with a discount code that counts for some items only, or for each item |
| `odd_code` | Orders with a discount code that gives nothing, or that we could not read |
| `sums_differ` | Orders whose discounts do not add up to the total your store shows |
| `gift_card_line` | Orders with a gift card in the basket, where we cannot tell what the codes counted for |
| `record_unreadable` | Orders with a record we could not read |
| `copies_disagree` | Orders that Shopify gave us in two different versions |
| `too_new_approved` | Too new to judge, because the payment was approved less than {n} days before our check |
| `too_new_waiting` | Too new to judge, because the order was placed less than {n} days before our check |
| `paid_later` | Unpaid orders we do not list as a finding, because a later paid order has the same items (check them, their numbers are in the full list) |
| `typed_address` | Links typed in as an address, where we cannot tell if they lead to a product or collection |
| `typed_not_found` | Links typed in as the address of a product or collection we did not find in your store (open them, to see where they lead) |
| `target_unreadable` | Links whose target we could not read |
| `link_unreadable` | Links with a record we could not read |
| `lists_cut` | Links we could not compare, because we did not read all your products and collections |
| `no_product_count` | Links to a collection for which Shopify gave us no exact number of products |
| `many_versions` | Products with more versions than we read |
| `no_versions` | Products that came without any version |
| `product_unreadable` | Products with a record we could not read |

## Why a read ended early

| word | sentence |
|---|---|
| `max_orders` | Your store has more orders than we read in one audit, so we did not read all of them |
| `max_items` | Your store has more of them than we read in one audit, so we did not read all of them |
| `cost_budget` | We reached our own limit for how much we ask Shopify in one audit, so we did not read all of them |
| `max_pages` | We reached our own limit for one audit, so we did not read all of them |
| `menu_too_long` | One of your menus was too long, or came in a form we could not read, so we did not read all of them |

A new reason needs its word and its sentence here and in the module first: without them the sync or the check fails, it
never reaches the page as an internal name.
