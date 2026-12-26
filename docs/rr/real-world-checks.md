# Revenue Recovery: real-world checks to add

Status: **requirements, nothing built.** Asked for by Andre, Dec 25 2026. Source: a hand review of one live Shopify
store (its owner is not named here: this repository is public) and the first read of the sandbox store
`ra4p-patbtc-gs.myshopify.com` with the connector's own catalog queries.

Why: the reviewed store had real faults, the first two of them serious, and none of today's checks looks for them.
By hand no product was priced at zero or unbuyable, so a scan would probably have come back nearly empty.

## Part 1: new checks

Access scopes below are **unverified**: confirm each on shopify.dev first. A new scope needs an ADR 0020 amendment and
Andre's approval. All checks stay read-only.

| Id | Check | Fires when | Reads | Severity | Must not fire when |
|---|---|---|---|---|---|
| RW-1 | Main web address does not open | the address customers would type (the root domain and `www`) fails over HTTPS: certificate expired, not yet valid or for another name, no answer, or it does not lead to the store | an outside HTTPS request; no Shopify access | Critical | one failed try: repeat it later before reporting |
| RW-2 | Payouts paused | the payment account cannot pay out (for example, no bank account set up) | the store's payment account state (new scope) | Critical | the store does not use Shopify Payments: say NOT COVERED |
| RW-3 | "New" menu link leads to old stock | a menu title means new ("New In", "New Arrivals") and no product in the linked collection was published in the last 180 days (proposed) | menu titles, collection members, `publishedAt` | Medium | the collection cannot be read to its end |
| RW-4 | Products share one name | 3 or more live products have the same title after trimming and case folding (proposed) | product titles | Medium | the products are drafts or archived |
| RW-5 | Chargebacks lost, order still open | a dispute was lost and its order still shows as unfulfilled | disputes and order status (new scope) | High if recent; otherwise a note | the dispute is still open |

RW-1 needs no store access, so it can also run on a prospect's site before a sale, on any platform. Its fetcher takes an
address from outside: it needs the same request-forgery protection as the other fetchers.

No dollar figure for RW-1 to RW-4 (they show no money that moved). RW-5 may state the disputed amount as recorded.

## Part 2: defects the sandbox read showed

Read Dec 25 2026: 21 products, 6 collections, 5 menus. Detector and grader at `9684a5cd`. The queries ran through a
Shopify connector and not through ZBM's own client, so sign-in, scopes, paging and the ledger are **not** proven by it.

| Id | Severity | What happened | Wanted |
|---|---|---|---|
| RW-D1 | High | The store is password-protected. Shopify then returns `onlineStoreUrl` null for **every** product, also those published to the Online Store. The connector takes null as "not published": 3 working menu links were reported dead (false), and 4 planted faults were missed (2 sold out, 2 at $0.00). | Read whether the storefront is locked (`onlineStore.passwordProtection.enabled` answered `true` here). When locked, refuse or mark the checks NOT COVERED and say why. Never report. |
| RW-D2 | Medium | Deleting a product through the Admin API **removed** the menu item that named it. The planted `menu_item_to_deleted_product` fault cannot be made this way (assumption 4 of `wiring-lane-d.md` is false). | Change the plan and the manifest; find out whether the fault can exist on a real store before it is sold as a check. |
| RW-D3 | Low | The Online Store publication's `catalog.title` is `Channel Catalog <n> for Online Store`, not `Online Store` (assumption 2 of `wiring-lane-d.md`). | Find the publication by its channel handle. |
| RW-D4 | Medium | A product that needs a selling plan and has none is reported by Shopify as `availableForSale: true`. The current check cannot see it. | Read `requiresSellingPlan` and `sellingPlanGroupsCount`. |

Score of the 8 faults that could be planted (the ninth is RW-D2):

| Read | Found | Missed, should be found | Missed by design | False alarms |
|---|---|---|---|---|
| as Shopify answered (locked store) | 1 | 4 | 3 | 3 |
| same data, product addresses filled in as on an open store (**simulated**) | 5 | 0 | 3 | 0 |

## Done means

1. RW-D1 is fixed first: a test with a locked store gives no finding and a stated reason.
2. Each new check has a planted fault, a look-alike that must not fire, and a mutation test.
3. The sandbox read is repeated through ZBM's own client.
4. One live, open store with sales is read before a client pays.
