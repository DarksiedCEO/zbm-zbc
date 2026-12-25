# ADR 0017 amendment: SEO checks on supplied input

Finished modules that need no fetcher, vendor, key or model are reached through one door. Test counts:
[docs/test-counts.md](../../test-counts.md). Nothing here is in force: the door is shut until Andre releases it.

## Rules

1. `capability:checks` is engaged from the first start; only Andre's recorded release opens it. The global, write and
   tenant switches apply too. There is no new environment variable.
2. A client's check needs Andre's approval, a bound client id and Compliance's current activation, as its audit does.
   It asks for no invoice. **Andre decides** whether checks are billed and at what price.
3. The input is supplied, never fetched. It says who supplied it and the day it was observed (at most 30 days ago).
   Only its SHA-256 is kept.
4. `check_recorded` is on the ledger and the log before the answer leaves. At most 20 checks per tenant in 24 hours.
5. An item that could not be judged is counted and makes the check PARTIAL, or INSUFFICIENT_EVIDENCE when none could.
   An open point about something that is not among the supplied items (Google reports an issue on a product in another
   part of the feed) also makes it PARTIAL, and is named as such. Every field of a module's report is shown or left
   out for a written reason (`tests/test_checks_nothing_lost.py`).
6. The client's own record must hold first-party values for what is compared; an inferred value is refused by name.
7. A client sees results only in a document Andre releases. The document names every kind it does not cover as NOT
   CHECKED, never uses a check that a later one replaced, and promises no ranking.

## Wiring map

| Entrypoint (`/seo/v1/tenants/{tid}`) | Adapter | Module | Stored as | Read by |
|---|---|---|---|---|
| `POST /checks/directory-listings` | `checks/directory_listings.py` | `citation_audit` (L4), `nap` | `check_recorded` | `GET /checks`, `POST /check-reports` |
| `POST /checks/duplicate-listings` | `checks/duplicate_listings.py` | `duplicate_listings` (L5), `nap` | the same | the same |
| `POST /checks/redirects` | `checks/redirects.py` | `redirect_planner` (X4) | the same | the same |
| `POST /checks/review-replies` | `checks/review_replies.py` | `review_responder` (L7) | the same | the same |
| `POST /checks/shopping-feed` | `checks/shopping_feed.py` | `feed_validator` (C1) | the same | the same |
| `POST /checks/ai-crawlers` | `checks/ai_crawlers.py` | `ai_crawler_gate` (C3) | the same | the same |
| `POST /checks/feed-pages` | `checks/feed_pages.py` | `feed_page_check` (C2) | the same | the same |
| `POST /checks/structured-data` | `checks/structured_data.py` | `schema_markup.validate` (X3) | the same | the same |
| `POST /checks/question-answers` | `checks/question_answers.py` | `ask_readiness` (L3), `nap` | the same | the same |
| `POST /checks/profile-posts` | `checks/profile_posts.py` | `gbp_posts.draft_posts` (L2) | the same | the same |

## Per check

**directory-listings.** Compares name, address, phone and open status with the canonical record. The record gained one
optional field, `postal_code`; Z Best Media's own record has none, because Andre never stated one, so its check is
refused until he does. Websites are not compared: the record holds none.

**duplicate-listings.** Judges supplied pairs. A pair in which neither side carries the client's recorded name is not
judged, so a merge is never proposed for somebody else's listings. Nothing is merged or marked from here.

**redirects.** Plans from a supplied crawl. Old and new addresses must be on a host registered to the client, exactly as
an audit's domain must; an old site that is being left behind has to be registered too. An address that looks like
personal data is judged but not kept. No redirect is set: applying one belongs to SEO-X1, which is not connected.

**review-replies.** One vetted wording per review, chosen by stars and kind of business. No reviewer name is accepted and
no word of a review is kept. Every reply waits for the owner; nothing is posted from here.

**shopping-feed.** At most 400 rows, and no more than the service's request limit of 128 KiB: a large feed has to be
checked in parts, and a double id across parts is not seen. A later version for the whole feed has to close that. Without the store's catalog no row reads as clean.

**ai-crawlers.** Judges supplied observations of one registered site, at most 8 paths. A crawler for which robots.txt,
the page itself or the crawler's own answer is missing is not judged. Which crawlers are wanted is the owner's choice
and part of the input.

**feed-pages.** The feed link and the captured page must both be on a registered site, and the capture must be from the
day the check names. Page text is kept only as an extract of at most 300 characters where a field differs.

**structured-data.** Reaches the validator only. The generator stays unreachable: it takes the client's facts from its
caller instead of the canonical record, and there is no reader for what a page shows. Without that, a script that is
not plainly wrong counts as not judged.

**question-answers.** The supplied sentences must already be tagged with their topic; nothing here extracts them, so the
tags are the supplier's reading. Website pages must be on a registered site. It says nothing about what Google's AI
will answer.

**profile-posts.** Drafts only. The module's scheduler and publisher stay unreachable: there is no store that proves an
approval, and no access to a Google Business Profile. The business's local time must be today's, so an ended offer
cannot be drafted.

## A whole crawl comes in

`POST /crawls` with the crawl's summary, `POST /crawls/{uid}/pieces` with numbered gzip pieces of the `pages`, `links` and
`robots` lines, `POST /crawls/{uid}/finish`; `/stop` drops an upload. `crawl_contract.py` reads Arachne's contract `arachne.v2`,
`svc_crawls.py` holds the pieces. Same door and gates as every check. A finished crawl is judged at once and kept as a
check of kind `site-crawl`.

- **Whole or not at all.** Pages, links and robots.txt records must be as many as the summary says, and one bad record
  refuses all. An unknown field is allowed and named.
- **Whose and when.** Every page, sitemap and probe is on a registered site (its `www.` twin counts as the same one), and
  the crawl ended at most 30 days ago and was made for this tenant. If the evidence ledger holds the end of this
  crawl as the summary tells it, that is noted (`on_ledger`); it proves the summary, not each page.
- **Size.** 5,000 pages, 40 MB packed, 200 MB unpacked (counted while unpacking), one open upload and
  four uploads a day per tenant. Over a limit is a refusal, never a shorter crawl.
- **Nothing is left behind.** A crawl can hold names and reviews of real people. The pieces wait in files without a name,
  which the system frees when they are closed or the process is killed. They are closed at finish, stop, refusal, a
  full disk, a failed record, a stop switch, shutdown, and by themselves after two hours. The log and the ledger hold
  hashes and counts.

**Judges.** `crawl_rules.judge` (27 rules) and `crawl_today.judge` (15 rules: what stays with today's audit, robots.txt
and sitemap faults included) give the same form of answer and share no rule. Both say NONE_FOUND only when the crawl was
complete and every item was judged. `crawl_today` leaves two kinds of false alarm of the page audit out: titles and
descriptions of addresses that answered with an error or a redirect, and descriptions of pages kept out of search.

**The document** (`crawl_report.py`) shows every rule with its state, the exact count, the first 20 addresses, and what
the business facts were compared with. Names, numbers and addresses are compared only if the request says that the
business record is complete. **The annex** (`annex_store.py`) has a row for every address the judges name, in numbered CSV
files of 20,000 rows, each with its SHA-256 on the ledger and in the document. They are stored
compressed under the data directory for 90 days, at most 200 MB for one client: beyond that its oldest crawls lose their
files first and the newest never does, while every record and hash stays. They are given to Andre only, under the same switches and Compliance's current word. Quotes and addresses are checked for
personal data before and after shortening; the name of a person cannot be recognised.

**What we did not see is never called clean** (`crawl_unseen.py`, behind the judges, whatever they say). A page that
refused us (any 4xx but 404 and 410) is named as not judged in every rule that reads pages, so none of them ends as "judged
in full". If not one page could be read, no rule may say that the site has nothing of its kind, and the document says so at
its top. Addresses that robots.txt keeps us out of are counted in the document; they do not lower a rule, because search
engines are usually kept out of them too.

**The whole chain is walked in `tests/test_walk_crawl.py`** with the real programs on loopback: Arachne crawls made-up sites
with planted faults and look-alikes, and the document and annex are compared with what was planted. The evidence ledger and
Compliance are stand-ins there, and so is the sender until Arachne has one.

**One crawl cannot stop the service** (`crawl_judge.py`). Every crawl is judged in a child process that may hold 1 GiB
and run for ten minutes. It gets no setting or token, ends with the service, and is ended by a stop switch. A crawl that
needs more is refused (`CRAWL_TOO_HEAVY`), never judged in part. One crawl is judged at a time: another finish gets 503
`CRAWL_JUDGE_BUSY`, its upload stays, and the same request can be sent again. So the container needs 1 GiB above what the
service itself uses. Measured with `devtools/crawl_size.py` on 2026-12-25:

| Crawl | Most memory | Processor time | Annex |
|---|---|---|---|
| 5,000 pages, 490,000 links | 426 MB | 23 s | 495,010 rows, 25 files, 119 MB |
| 5,000 pages of 1,500 words | 694 MB | 17 s | 1 MB |
| 5,000 pages of 500 words | 271 MB | 7 s | 1 MB |
| 1,000 pages of 1,500 words | 158 MB | 4 s | under 1 MB |

**Who calls finish** has to expect 503 `CRAWL_JUDGE_BUSY`: wait a minute and send the same request, with the same
`request_id`, until the upload is two hours old, when it is dropped and has to be sent again. No other 503 may be
repeated that way: after `LEDGER_UNAVAILABLE` or `STORE_UNAVAILABLE` the pieces are gone and the upload reads `interrupted`.
A long finish can outlive the caller's connection; `GET /crawls/{uid}` then says how it ended. Nothing in this
repository calls these routes yet.

| Entrypoint | Module | Stored as | Read by |
|---|---|---|---|
| `POST /crawls/{uid}/finish` | `crawl_judge`, `crawl_contract`, `crawl_rules`, `crawl_today`, `crawl_report` | `crawl_received`, annex files | `GET /checks`, `POST /check-reports`, `GET /crawls/{uid}/annex/{n}` |

## Site audits sold by the audit desk (`svc_site_orders.py`, `site_look.py`, `site_page.py`)

The desk (audit-py) sells the audit, takes the money and lets Andre release the report. This service answers five questions
for it, with the caller token `audit_desk`; Andre's token is not part of any of them.

1. **Ready:** what of ours would stop a paid audit now. Also when the crawler has not asked for work for an hour.
2. **Proof:** the client puts one line in `/.well-known/zbm-site-check.txt`. It is made with this service's secret from client and
   site. An answer from another host after a redirect proves nothing.
3. **Free look:** robots.txt, home page, sitemap, at most twelve requests: yes, no with a reason about the site, or not known.
4. **One crawl for one paid invoice.** Finance and Compliance are asked here, before the order is kept, before its crawl is taken
   and before the page is given. For the crawl of a paid order the upload needs no approval of Andre's: the paid invoice, which he
   issued, stands for it. **This is a proposal; Andre has not decided it.** A second crawl needs the end of the first, five in all.
5. **Page:** the document in the form that the client portal shows. The portal's check stays as it is.

`GET /crawl-orders` lists what the crawler has to read. No crawler asks it yet, so `ready` says no and nothing can be sold.

## Not proven

That a page really said what its record says: the crawl is taken from its supplier. The log says how many records are not
on the evidence ledger.


No check has judged real client data. That a listing was copied correctly from a directory rests on whoever supplied
it.
