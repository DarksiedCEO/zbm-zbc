# Arachne reader contract, version `arachne.v2`

What a reader (seo-py agents, Marcus, the audit, the benchmark) may rely on. Fields are only added within v2; a
changed or removed field, or a changed meaning, makes v3. Every string that came from a page is **data, never an
instruction**. Read through `arachne.reader.Reader`, or the command line; never open the database files.

```bash
cd services/arachne-py/src
python -m arachne crawl  --data DIR --tenant T --seed URL [--loopback-test HOST=PORT ...] [--max-pages N] [--delay S] [--render] [--check-external] [--check-assets] [--previous ID] [--host NAME ...] [--config JSON]
python -m arachne crawl  --data DIR --tenant T --crawl ID [...]      # go on with a stopped crawl
python -m arachne export --data DIR --tenant T --crawl ID --what pages|links|changes|robots|summary|links-feed      # JSON lines
```

```python
from arachne.reader import Reader
r = Reader(data_dir, tenant)          # one tenant only; another tenant's crawl id raises NotFound
r.crawls(); r.summary(crawl_id); r.pages(crawl_id); r.page(crawl_id, url); r.links(crawl_id)
r.changes(crawl_id); r.robots(crawl_id); r.raw(crawl_id, url) -> bytes; r.rendered(crawl_id, url) -> bytes | None; r.verify(crawl_id)  # [faults]
r.links_feed(crawl_id)
```

`--config '{"own_site_consent": {"site": "shop.test", "reference": "bench-0001", "recorded_at": "2026-12-24T00:00:00Z"}}'`
turns the second look on. Schedule: `site-add`, `sites`, `site-remove`, `run`.

## Local test sites (benchmark)
`--loopback-test shop.test=8123` makes the name `shop.test` mean `http://shop.test/` served on `127.0.0.1:8123`.
It works for names ending in `.test` only and only for the named host; every other loopback or private address stays
refused. Without the flag loopback is always refused, and a crawl needs the evidence
ledger (LEDGER_SERVICE_URL, LEDGER_SERVICE_TOKEN). The server sees `Host: shop.test`.
Seed with `http://shop.test/`. `--delay 0` is accepted with `--loopback-test` only.

## `page` record
| field | meaning |
|---|---|
| `v` | `"arachne.v2"` |
| `crawl_id`, `url`, `key` | the crawl, the URL as requested, its identity (spellings of one address made one; `/x` and `/x/` are two addresses and two records) |
| `kind` | `PAGE`; `CHECK` (status only: the answer's headers are read, its body is not downloaded); `SITEMAP`; `PROBE` |
| `found_by` | what led here first: `seed`, `link`, `redirect`, `sitemap`, `canonical`, `hreflang`, `form`, `asset`, `probe`. Not `link` = no page read so far links to it; use the `link` records to be sure |
| `state` | `DONE` (an answer is stored), `FAILED` (no answer after all tries), `SKIPPED` (never requested), `QUEUED` (not reached) |
| `reason` | for FAILED: a fetch state (`TIMEOUT`, `REFUSED_ADDRESS`, `TOO_LARGE`, ...). For SKIPPED: `ROBOTS`, `DEPTH`, `TRAP_REPEAT`, `TRAP_CHAIN`, `TRAP_SAME`, `TRAP_PATTERN`, `HOPS`, `SCRIPT_ONLY` (another site's address that only a script put on the page: never requested) |
| `status` | HTTP status of the last answer; can also be set on FAILED |
| `outcome` | `FETCHED`, `NOT_MODIFIED` (304), `CARRIED` (sitemap says unchanged, no request sent) |
| `fetched_at`, `checked_at` | when these bytes were received (a 304 or carried page keeps the old time); when we last asked the site or its sitemap |
| `ttfb_ms`, `ms`, `wire_bytes` | milliseconds to the answer's headers (a slow server); milliseconds to its last byte (a slow server or a huge page); body bytes on the wire |
| `body_bytes` | size of the stored body, unpacked: what a browser has to read; null when no body is stored |
| `headers` | the kept response headers, lower case |
| `redirect_to` | absolute target of a 3xx, else null. Each hop is its own record |
| `redirect_chain`, `redirect_loop` | URLs followed from here; true if they come back |
| `depth`, `found_on`, `in_sitemap` | clicks from the seed; URL of the page that led here first; listed in a sitemap (also set when `state` is SKIPPED, so `ROBOTS` + `in_sitemap` = listed but forbidden) |
| `lastmod` | the date the sitemap gives, as written, else null |
| `raw_sha256`, `rendered_sha256` | hash of the stored bytes; `r.raw()` / `r.rendered()` return them |
| `render` | `NOT_NEEDED` (no script, or its template was sampled and shows nothing more), `NEEDED_OK` (something is there only after scripts ran: use `rendered_extract`), `SAMPLED_SAME`, `FAILED` (the source is all we have), `NOT_RUN` (rendering was off) |
| `render_reach` | what the page's scripts asked for and did not get: `{refused: [{host, kind, reason, count}], refused_total, content_may_be_missing, basis}`; null when nothing was rendered. `reason`: `host` (not the site, not named in the server's HTML or not on the data list), `tracker`, `method` (not GET), `not_loaded` (pictures, fonts, streams, workers, popups), `address_too_long`, `too_many`, `frame`, `navigation`, `address`, `status_403` and the like (it was asked for and answered with an error other than 404 or 410), `not_a_script` (a web page came where a script was asked for), or a fetch state in small letters (`blocked_by_robots`, ...). `basis`: `PAGE`, or `SAMPLES` when this page was not rendered because samples of its template showed nothing more, and one of those lacked something |
| `absence_judgeable` | false: do not say that something is missing from this page, say **not judged**. It is false when scripts were not run, or ran without something that could have brought content. What **is** there can always be judged |
| `text_dropped` | the text of this page was dropped because later crawls had not seen it for a while: `extract` is null, the hashes stay, and nothing may be said about its content |
| `soft_404` | the page looks like the site's answer to an address that cannot exist |
| `duplicate_of` | first URL of this crawl with the same visible text, else null |
| `extract` | below; null when the answer is not HTML |
| `rendered_extract` | same shape, from the rendered page, or null |
| `second_look` | the page as a plain browser is served it: `{state, signals, status}`; `state` is `SAME`, `DIFFERENT`, `FAILED` or `NOT_CHECKED` (with `why`; `NOT_CHOSEN`: not in the sample). Only a page with `SAME` was found to be the same: "none found" speaks for the pages looked at, `summary.second_look` counts them |
| `sitemap` | on `SITEMAP` records: `{well_formed, error, type, urls, children, truncated}`; type `urlset`, `index`, `text`, `none` |
| `anchored` | its batch is on the evidence ledger |

## `extract`
`title`, `titles` (all), `description`, `descriptions` (all), `lang`, `robots_meta` {name: [directives]},
`x_robots` [directives], `canonicals` [absolute] (tag and Link header), `canonicals_invalid`, `canonicals_in_body`, `hreflang` [{hreflang, href}],
`headings` [{level, text, alt}] (`text` = words only; `alt` = alt text of images inside it, so an h1 that is only a logo has `text` "" and an `alt`), `links` [{url, text, alt, rel, nofollow, kind, place}] (kind `a`, `area`, `iframe`, `refresh`; http(s) only; `alt` = alt text of
images inside the link; `place` = `content`, `navigation`, `header`, `footer`, `sidebar`, `comment`, `unknown`, from
landmarks only),
`links_total` (counted even past the cap of 20,000), `links_unreadable`, `links_other` (javascript:, sms: and
the like), `tel` [{href, number, text, place}] (`number` = digits with a leading +, "" for an empty `tel:`; `text` = the words shown), `mailto_count`,
`images` [{url, alt}] (alt null = attribute missing, "" = empty), `images_total`, `scripts`, `script_hosts` (hosts named as the source of a script), `assets` [url]
(every file the page's HTML names besides `images`: style sheets, script sources, `srcset` of `img` and `source`, and `url()` and
`@import` in `style` attributes and `<style>` elements; not what a style sheet file names in its turn; at most 5,000),
`assets_total` (how many it names, counted past that limit),
`forms` [{action, action_kind, method, fields:[{name, type}], password,
submit_buttons, submit_buttons_disabled, onsubmit, check}] (`onsubmit` = the attribute's text, at most 500 characters, null when there is none) (buttons that submit this form, standing in it or naming it by `form=`;
0 is a fact about the markup: a script, or the Enter key in a text field, may still send it) (never sent; `action_kind` is `http`, `same_page`, `javascript`, `mailto` or `other`, and `action` is kept as written when it is not a web address), `jsonld` (certified rule table's result),
`jsonld_raw_count`, `nap` {phones, addresses, names}, each [{value, source, place}] (`place` as for links, or `structured_data`): every one as it stands on the page, unjudged. Sources
`jsonld`, `tel`, `microdata`, `text` (North American numbers and US addresses only) and for names also `site_name`
(og:site_name), `copyright`, `beside_address`; a name that only stands in a sentence is not found.
`offers` [{item, name, price, lowPrice, highPrice, currency, period, availability, source}] (from JSON-LD and microdata,
as written; the page's claim), `blocks` [{kind, heading_path, row, column, place, text}] (the visible text in page order;
kind `text`, `heading`, `list_item`, `table_cell`, `button`; `heading_path` = the headings it stands under), `meta_refresh` {seconds, url},
`viewport`, `page_date` (`article:published_time` or the first `<time datetime>`, as written, else null), `text` (visible, at most 200,000 characters), `text_length`, `words`, `text_sha256`, `encoding`,
`encoding_source` (`bom`, `header`, `meta`, `default`), `replaced_chars`, `indexable`, `index_blockers` (`NOINDEX_META`, `NOINDEX_HEADER`, `CANONICAL_ELSEWHERE`; from the page alone, not its status), `errors`.
Mail addresses are counted, not kept.

**Targets that get a status record of their own:** canonical and hreflang targets (on the site as PAGE, elsewhere as
CHECK), and the bare action address of a GET form on the site (as CHECK). `forms[].check` is
`{state, status, why}`: `CHECKED`, or `NOT_CHECKED` with `why` = `POST` (only sending it would tell), `OTHER_HOST`,
`UNSAFE_NAME` (logout, delete, unsubscribe and the like), `NOT_HTTP`, or `NOT_REACHED`. No form field is ever sent.

**Pace.** One request at a time per host and at least one second between two, or the robots.txt crawl-delay if that is
longer. On a client's own site a faster pace can be agreed with him (`agreed_pace` in the crawl's configuration, told to
the evidence ledger); his crawl-delay still holds.

**Main text in the second look.** `second_look.main_text` is null, or `{differs, basis, words_crawler, words_browser,
similarity, only_crawler, only_browser}`: the page's main text as our crawler was served it beside what a plain browser
got. `differs` is strict: one block of text more, less or changed. `similarity` is the share of words the two have in
common, 0 to 1; `only_crawler` and `only_browser` show up to 10 blocks each, 200 characters long. `basis`: `LANDMARK`
(`main`, `article`), or `REST` when one of the two marks no main part (all outside navigation, header, footer, sidebar and
comments). A page can differ from itself from one minute to the next, so `differs` alone is no proof of a page for bots.
Both sides are the HTML as sent: on a page with `render` `NEEDED_OK` the text a script writes was **not** compared.
`state` is judged as before, without these words: `SAME` does not say that the main text is the same.

**Second look.** A sample: of each template the first two pages met, then one in twenty drawn by the crawl's random
number (a site cannot know which), at most ten a template and 200 a crawl. `summary.second_look` {templates,
templates_chosen, pages_chosen, pages_looked_at} says how far it reaches. Only on a client's own site, with his consent recorded in the crawl's configuration (and so on the
evidence ledger); the identity is a plain browser's, never a search engine's. Everywhere else `NOT_CHECKED`, why
`NO_CONSENT`. A site that recognises search engines by address cannot be caught this way: `SAME` does not exclude it.

## `link` record
`{v, crawl_id, from, to, to_key, text, alt, rel, nofollow, kind, place, in_source, internal, to_status, to_state}`; one per
link per page. Links of a rendered page are those of the rendered page; `in_source` is false for one that only a script
put there.

## Source and rendered page, kept apart
`raw_sha256`, `r.raw()` and `extract` are always and only what the server sent. `rendered_sha256`, `r.rendered()` and
`rendered_extract` are always and only what Chrome held after the page's scripts ran; both null when it was not rendered.
`soft_404` and `duplicate_of` rest on the rendered page when `render` is `NEEDED_OK` and on the source in every other
case. A `change` compares rendered with rendered when both crawls rendered the page, otherwise source with source, never
one with the other; when only one of them has the rendered page and it was needed, equal sources give `UNSEEN`. `depth` and `found_on` follow the links of both. A finding must say which of the two it read.

## `change` record (against the crawl it continued)
`{v, crawl_id, previous_crawl_id, url, change, certain, fields, before_status, after_status}`; `certain` is false for
NEW when the crawl before was not complete. `change` is one of
`NEW`, `GONE` (was 2xx, now 404/410), `REMOVED` (no longer found, not requested), `CHANGED` (named `fields`),
`STATUS`, `UNCHANGED`, `UNSEEN` (we could not look: **no claim about the page**).

## The links feed (Marcus): `Reader.links_feed(crawl_id)`, form `arachne-links/1`
One object: `contract`, `crawl_id`, `finished_at`, `complete`, `pages`, `target_checks`. Its text is
services/seo-py/src/marcus/sources.py, with these rulings from this side:
- `links_complete` is true only if every link was kept, the page was read without error, a page whose template needs
  rendering was rendered, and nothing that could have brought content was refused to its scripts.
- `complete` false (budget, stop): a page that is absent says nothing.
- `final_url` is the end of the redirect chain; a chain that leaves the site, loops or was not finished gives no record.
- `target_checks` states: `ok` (2xx, also behind a redirect that does not end on a home page), `not_found` (404, 410),
  `no_such_host`, `unclear` (everything else). Filled only for a crawl with `check_external`.
- `listings`: JSON-LD businesses with an address only, `status` always null. An empty list is not "no listings".

## `robots` record: each robots.txt the crawl went by, one per reading (a file read again after its hour is a new record)
`{v, crawl_id, origin, host, url, final_url, status, state, fetched_at, text, text_length, text_sha256, text_truncated}`.
`state`: `READ` (rules in `text`), `ABSENT` (a 3xx or 4xx answer: no rules), `REFUSED` (429 or 5xx: nothing on that host
is crawled), or a fetch state such as `TIMEOUT`, `TOO_LARGE` (over 500 KiB, not read). `text` is what was received, read
as UTF-8 without its byte order mark, null unless `READ`, at most 100,000 characters; when it is longer,
`text_truncated` is true, and `text_length` and `text_sha256` are those of the whole text.

## `summary`
`tenant`; `last_root` and `rows`: the values of the ledger's `crawl_finished` event for this crawl (`last_root` null
when the crawl ran without the ledger); `records` {pages, links, changes, robots}: how many lines each export has, so
that a cut one is recognised. Before the crawl has ended these still grow.
`state` (`RUNNING`, `COMPLETE`, `BUDGET` + `stopped_by`, `KILLED`, `HOST_REFUSING`, `WAITING_LEDGER`, `REFUSED`), `complete`
(true only if nothing is left QUEUED and nothing was dropped), `counts` by state, `skipped` by reason, `failed` by
reason, `closed_patterns` [{pattern, read, left_out}] (addresses made by one rule that led only to more of the same; a page
missing from such a pattern says nothing), `urls_dropped`, `requests`, `requests_by_purpose`, `wire_bytes`, `renders`, `repeated_after_crash`,
`soft_404_site`, `lastmod_trusted`, `per_1000_pages` {requests, wire_bytes, renders, seconds}.
**Absence is a finding only when `complete` is true.**

## Permission, and how long pages are kept
A site is crawled only as the client's own (`own_site_consent` {site, reference, recorded_at}) or on a recorded basis
(`site_basis` {site, reference, recorded_at, listed_by, terms_read_at}); every host of the crawl must be that site or
part of it. Otherwise the crawl is `REFUSED`, `stopped_by` `NO_BASIS`, and nothing is sent. Names in `.test` need neither.
`summary.basis` is `OWN_SITE`, `RECORDED_BASIS`, `LOCAL_TEST` or null.

Ninety days (a setting) after the last crawl of a site, all its pages are deleted, in every crawl. Reading them then
raises `Deleted`; `summary.pages_deleted_at` is set and the counts of pages are null, not 0. `verify` still checks the
hashes against the roots.

A second setting, off by default, is for sites that are crawled again and again: page texts that none of the site's last N
complete crawls (2 or more) has seen are dropped, told to the ledger as `texts_dropped`. The older crawls' records stay,
with `text_dropped`; `links` and `links_feed` of a crawl that lost a text raise `Deleted`, `changes` say `UNSEEN` where a
text is needed; `summary.texts_dropped` counts the pages. robots.txt texts are not dropped by it.

## What a page's scripts may load
Scripts: from the site, from hosts that the HTML the server sent names as the source of a script, and from
`render_script_hosts` (a setting, empty; a tracker's host such as www.googletagmanager.com can be put there). Data (fetch, XHR):
from the site, and from `render_data_hosts` (a setting, empty). Nothing else, and a redirect counts by its target. To
hosts beside the site at most 20 requests a page and 300 a crawl, with at most 300 characters of path and query.

## On the evidence ledger
Department `arachne`, actor `arachne`, event ids `arachne-...`: `crawl_started`, `crawl_batch`, `crawl_finished` (subject:
the crawl) and `pages_deleted`. Before Dec 25, 2026 the drafts said `seo`; no real ledger ever got them.

## Changes
- `second_look.main_text`, `forms[].submit_buttons`, `submit_buttons_disabled`: added on Dec 25, 2026 (second branch).
- `status_...` and `not_a_script` in `render_reach.refused`: added on Dec 25, 2026 (second branch). Pages whose script or
  data request was answered 401, 403 or the like are no longer `absence_judgeable`.
- `text_dropped`, `summary.texts_dropped`, `render_script_hosts`: added on Dec 25, 2026.
- `render_reach`, `absence_judgeable`, `script_hosts`, `SCRIPT_ONLY`, `REFUSED`, `summary.basis`, `pages_deleted_at`, `summary.second_look`,
  `summary.render_starts` (how often Chrome was started): added on
  Dec 24, 2026. **`links_complete` became stricter** with them; no other field changed its meaning.
- `links[].place` and `alt`, `links_feed`, `checked_at`, `lastmod`, `page_date`, `links_other`, the pace, `closed_patterns`, `TRAP_PATTERN`, `links[].in_source`, `blocks`, `offers`,
  the `robots` record,
  `tenant`, `last_root`, `rows` and `records` in the summary, `nap[].place` and more name sources, `tel[].place`: added on Dec 24
  after v2 was announced; nothing announced was changed or removed.
- **v2** (Dec 24, 2026, before any code read v1; from the benchmark engineer's eight gaps): records for canonical,
  hreflang and GET-form targets, `found_by`; `forms[].action_kind` and `check`; `tel` is now a list of objects;
  `second_look`; `sitemap`; `headings[].alt`; `ttfb_ms`; `in_sitemap` stated for skipped pages; `TRAP_SAME`.

## Sending a finished crawl to seo-py
`python -m arachne run ... --send-to URL` sends every finished crawl by itself; `python -m arachne send --data DIR --tenant T
--crawl ID --to URL [--again]` sends one. **Off unless a URL is given.** `ARACHNE_SEO_TOKEN` (seo-py's service token) and
`ARACHNE_SEO_CALLER_TOKEN` (caller `seo_agent`) come from the environment. https only, except on this machine or the private network.

- **What goes:** the summary and all `page`, `link` and `robots` records. Not the pages' own bytes: seo-py has no route for them.
- **Which crawls:** `COMPLETE`, no address dropped, of a client's own site (`own_site_consent`; or a local `.test` site). An
  unfinished crawl and a competitor's are never sent. Of a site met for the first time only the newest crawl goes, then every later one, oldest first.
- **Once:** the crawl is packed first and kept (`parcel`) until it has arrived. Every go asks seo-py what it has of this crawl and
  goes on from there. An upload that broke off is sent again as a new one, at most 6 times. seo-py takes four a day per client.
- **For a client** Andre opens the upload (dashboard, with `export --what summary`); the sender finds it and fills it. It never holds his approval.
- **Waits and tries again:** a busy judge, no answer, 5xx (a minute), the daily limit (an hour). **Waits, and Andre is told once:** seo-py lets no crawl
  of this client in (tokens, approval, Compliance, stop switch), or a day without a step forward. **Ends, and Andre is told once:** seo-py refuses this crawl.
- **Told** means: a sentence in plain words, kept (`python -m arachne notices --data DIR --tenant T`), on stderr, and as `crawl_not_sent` on the evidence
  ledger. Arachne sends no mail.

The command's last line is `{"upload_id", "status": "received"|"refused"|"waiting", "reason", "check_id"}`; exit 0 received, 3 refused
for good (`--again` tries once more), 4 not now, 2 the address or a token is missing or wrong.
