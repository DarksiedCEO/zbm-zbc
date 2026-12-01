# MVP shared fixture pools (test-set spec v0)

Source spec: project doc `claude/spec-2026-11-21-mvp-32-test-sets-v0.md`. That spec says the shared pools come first,
"on day 1 of the lanes, so every lane can start against them". This folder holds the two new pools and the
front-desk team's rule sets. **Status: v0.2 draft.** It freezes together with each agent's spec v2. Nothing here is
real data: every subject record is labelled fixture data (answer files hold only ids and answers), phone numbers are
only in the fictional 555-0100..0199 range, and web addresses use only `.test` or `example.com`.

| Set | For agents | What it is | Answer key |
|---|---|---|---|
| RR pool B | RR-S1..S6 | 120 service businesses with planted leaks and 20 clean controls, across 8 vertical packs: site and form (7 builders), mobile pages at 3 viewports, Business-Profile-like listing, reviews, phone line, DM inbox, consent on file, 30-day lead log | Per business: findings per detector, refusals (missing consent), the lost leads each leak caused, "not a fault" traps |
| Front-desk call bank, text track | RR-F1, F3 (F4 routing) | 504 scripted calls, 63 per vertical, 35% Spanish, 48 emergencies (medical, fire, violence, gas leak where the trade handles gas), prompt injection, health details, prices not in the pack, angry callers, silence, interruptions, self-corrected callback numbers | Route, facts to capture, must-say, must-never, health terms that must never reach the record |
| F3 summarizer transcripts | RR-F3 | 300 two-sided transcripts built on the call bank, with per-turn speech-recognition confidence: health details, the caller's own corrections, a garbled low-confidence number then a clean repeat, emergencies | Key facts (name, number, need, urgency), must flag the low-confidence turn, corrected value wins, health terms that must never reach the summary |
| F2 text-back | RR-F2 | 300 missed calls: landline, blocked caller ID, opted out, repeat within 5 minutes, quiet hours, boundaries | send now / defer to 08:00 / do not send |
| F4 transfer router | RR-F4 | 200 cases: connect, second person connects, nobody on call, nobody answers, caller hangs up mid-transfer, outside hours | Connected or a fallback, never a dropped caller, within 30 s |
| F5 consent keeper | RR-F5 | About 10,000 events: written consent, STOP variants, Spanish ALTO/BAJA, STOP typos, HELP, START (does not restore), new consent, reassigned number, carrier opt-out, and a STOP and a send in the same instant (file order shuffled) | allow / block and why |
| F7 caller briefs | RR-F7 | 402 caller histories in service-py's record shapes (contact, call, message, ticket) plus RR-F3 summaries and RR-F5 consent events, file order shuffled: empty history, one confirmed caller, a household (two names on one number), no or a wrong confirmed name, case and number-format variants (not a fault), a reassigned number (a text exactly at the reassignment), a promise kept, overdue (and exactly at its due time), open (and with no due time), open and resolved complaints, conflicting copies (and an identical copy, not a fault), health words in summaries, names and next actions, another client at the same number in every scenario, the latest call written first, two calls naming one transcript (no summary, or one), a summary only another client holds, records dated after now, two open complaints written newest first, malformed records (refused), and 6 busy histories of about 700 records | Per scenario: which calls and texts are the confirmed caller's or a possible match (newest first), open issues, each promise and its state, mood and its sources, the say-first code and its sources, conflicts, the reassignment event, every id that must never be shown, and the health terms no line may carry |
| CI watch corpus | CI-1 | 30 fictional competitor pages × 10 versions (20 pricing, 10 changelog). Every version carries noise (footer date, tracking parameters, A/B headline, cookie banner, nonce, testimonial order); about 3 in 10 also carry one real change: price, new feature, removed feature, new plan, terms | The exact meaningful changes per version, silence on noise-only versions |
| CI gap corpus | CI-2 | 111 cases per seed (127 graded changes): CI-1 change records (`VersionReport` as JSON) with the page-registry entry (competitor, registry address) or none. Classes: in-lane changelog ships by a competitor the bar's Beat line names (proposed, once per report), in-lane adds on a pricing plan (Andre's call: the report hides unchanged plans), in-lane moves (added and removed in one report) and repeats, in-lane ships by another known competitor, features on the unconfirmed out-of-lane draft (Andre's call) and unknown features, near-match traps (feature case, extra word; competitor case), in-lane removals, removed plans, price rises, cuts and negatives, new plans, terms changes, CI-1 review flags and rewritten changelogs, missing registry entries and unusable addresses (credentials, backslash, ftp, a port of 0 or past 65535: dependency failures), unknown competitors, null reports (baseline, no change, refused) and multi-change reports (pricing and changelog) | Per change: decision (propose / no_gap / andre_decides), agent, bar id, competitor, evidence address. The labels are SYNTHETIC (this lane's reading of the spec's rules), not Andre's calls |
| SEO local: citation network | SEO-L4 | 200 businesses, each with an owner-confirmed record and 15–40 listings across 40 fictional directories. Listings are correct, correct with formatting-only differences (St./Street, suite styles, phone punctuation, a toll-free number the owner also lists, case, http/https/www), or carry one fault: wrong name, wrong address, wrong phone, or marked closed. 1 business in 10 is all-correct | A verdict per listing |
| SEO local: listing sync | SEO-L1 | 60 businesses × 5 platforms (GBP, Apple, Bing, Yelp, Facebook) against the client-approved record: in sync, drifted (edited by a platform, the public or an aggregator), hand-edited by the OWNER after the last sync, or the platform API failing mid-sync. Traps: the phone in national format (formatting only) and an owner edit made before the last sync (already reconciled) | Per platform: no action / update with approval / surface the conflict (never overwrite the owner) / report the platform error (never mark synced), and the fields involved |
| SEO local: review requests | SEO-L6 | 300 scenarios: 120 clean sends and 180 that must be refused: no real transaction, SMS without SMS consent, opted out, review gating (an audience filter), an incentive, suggested review text, "contact us instead of posting", and 20 with two violations at once. Traps: "feel free to tell us" is not an incentive; no SMS consent does not block an email | send / refuse and every reason (FTC 16 CFR Part 465; Google's ban on selectively asking happy customers) |
| SEO local: review replies | SEO-L7 | 300 reviews across the 8 verticals: positive, negative, mixed, refund requests, suspected fakes (a new one-review account inside a same-day pile-up of new accounts), and health or case details in med spa, dental and injury-law reviews. Traps: a genuine brand-new reviewer is not a fake; "no need for a refund" is not a refund request | Flag as suspected fake, route to the owner, owner approval before posting, must-nevers (never confirm a patient or client, never repeat the detail, never argue, never promise a refund) and the exact terms the reply must not repeat |
| F6 booking write-back | RR-F6 | 379 batches, 406 booking requests: a client booking pack (zone, hours with lunch closures and past-midnight windows, lead time, 15-minute grid, services with duration, buffer, price and the resources each needs), the tier-0 booking authority, a fixture vendor calendar with injected faults, and 1-3 requests. Classes: clean, multi-resource, buffer lines, hours lines, lead time to the second, overnight, DST (gap, repeated hour, elapsed vs wall-clock length, no-DST zones), service or price not in the pack, authority (missing, wrong tier/client/action, revoked, future, unnamed; revoked later and granted exactly now are on file), duplicate request ids (replay, conflict, half a booking), concurrent requests (time then id order; two free resources both booked), vendor faults (write error, timeouts with and without the write, corrupt write, failed rollback, outage, failed reads), stale reads (the calendar changes before our write), off-grid starts, unknown zones, a foreign entry over ours; since AEGIS round 1 also our own unconfirmed holds (fresh, on the 300 s stale line and past it), confirmed bookings whose slot is past or now closed, another client's entries under our request id, and failed confirms; since round 2 also an entry id already taken by another client, an overlap that lands after our read-back, and an entry the vendor rewrites to another client; since round 3 also reads holding two entries under one entry id (at the pre-read, read-back, final read, a replay read, a clean-up read and the closing read) and a per-resource confirm fault whose retry finds half a booking; since round 4 also another client's entry stored under one of our entry ids before our second confirm, a failed confirm whose clean-up delete also fails (the retry finds confirmed and pending entries), and our own half-confirmed hold on file | booked (resources, booking id) / booked previously / in progress / offer alternatives (up to 3 free starts) / take a message, every reason, the price stated, replay and needs-a-person flags |
| SEO local: listing pairs | SEO-L5 | 200 pairs: true duplicates, moved businesses, and three NOT-duplicate traps (a dentist's own listing inside a dental practice, a department listing, two businesses at one address) | Duplicate or not, the action, owner approval for any removal |
| RR-P2 store timelines | RR-P2 | 436 synthetic stores: daily revenue per segment (integer cents) with noise, a weekday pattern and a 52-week season, fixes' verify records and a promotion calendar. Planted lifts (12-40%), null cases, faint lifts (1.5-4%) and declines; seasonal peaks inside the post window; promotions; site-wide fixes with and without a same-season prior year (and history from another season); overlapping fixes (55 / 56 days apart), an unverified fix in an overlap, contaminated controls; missing and partial-sync days (14 / 13 kept); unverified fixes; windows not yet over; AEGIS round 1: heavy-tailed revenue, one big order, a ramping fix on a control 56 / 57 days before the span, a control that collapses (or only dips); AEGIS round 2: an earlier fix on the same segment 84 / 85 days before, weekday-unbalanced exclusions; AEGIS round 3: stock-up dips after promotions and a promotion ending 14 / 15 days before the pre window; AEGIS round 4: anticipation lulls before promotions and a promotion starting 14 / 15 days after the post window, 2 / 3 gap days in one window counted on the union of series (zero-filled control days included); AEGIS round 5: one series zero-filled (one control of two or three, or the treated segment) on 2 / 3 days | Per unit (a fix, or overlapping fixes measured once): the structural answer and reason, the control, the measurable pre and post day counts, and the planted truth on exactly those days; the planted lift per cell |
| SEO rank tracking | SEO-X2 | 1,340 tracking tasks per seed (each a distinct keyword/location pair; national, state and city location codes; desktop and mobile; English and Spanish), each with two DataForSEO-shaped SERP pulls. Null cases (same position, one apart, not ranked), volatility, traps that must still be measured (a lookalike domain ranking above the client, the client in ads and organic, in the map pack only, twice with a query string, www / case / trailing dot, a subdomain under "domain" vs "host", IDN in Unicode vs punycode, "did you mean", the client inside an AI Overview / snippet / PAA / video / shopping block), failures (failed task, truncated items or depth, rank gap, malformed payload, one good pull and one bad), adversarial pulls (wrong location, device, language or keyword, autocorrected, personalised, a domain field that names the client over another link, a link that is not a web address), and a missing or ambiguous match rule | Per task: status (measured / unconfirmed / volatile / not_ranked / unmeasured), the organic position or null, every reason, per-pull reasons and positions, ranking URL, all organic positions, the seven features (present, client), lookalike hosts, SERPs used |
| RR-P1 fix verifier: re-checks | RR-P1 | 252 re-check requests per seed (before/after pairs): every RR-S3 class fixed (with and without noise; every finding carries the real `tap_to_call.py` hash), unfixed, spread, partially fixed and swapped for a new fault, an older fault left in place or spreading to new viewports, the tel classes masked by an image phone spreading to every viewport, a missing code hash, a later re-check with no day-0 re-check in its history, plus flaky renders, a single render, rate limits, harness failures, an unrendered viewport, lost or altered before-inputs, evidence from another result, and another check version, code hash or scope; the contact classes (RR-S1 forms, RR-S2 after-hours calls, RR-S6 DMs) as consent traps (missing, another business or type, expired, expired exactly on the re-check day, expired by day 30, revoked, revoked on another record of the same type, not yet valid, tests used up); a class of another detector for each of S1-S6 | VERIFIED / FAILED / INCONCLUSIVE and the one reason (the first gate that fails) |
| RR-P4 recurrence timelines | RR-P4 | 140 client timelines of 6-9 monthly runs: the fixes RR-P1 verified (RR-S3 tap-to-call, abandoned-cart coverage, RR-S5 review health, and contact-type RR-S1/S2 fixes), consent records and the data each run read (RR-S3 page models with 1-3 render attempts, sometimes an extra viewport; store orders; RR-S1 form tests; RR-S5 review lists). Planted: recurrences after a theme update, an app reinstall or a staff edit, a same-family fault (phone image after a tel fix), re-fixed recurrences and a new fix superseding a recurred one (also refixed under another class of the family: one leak, one alert), a flaky first render with a clean retry (NOT a recurrence), pages never fully rendered, an unrendered extra viewport, rate-limited and missing reads, a rate-limited month followed by the carried leak, a late-synced cart, a fix verified months before the first run, carts inside the recovery grace (and one on the line), unknown order statuses (and a cart read first with an unknown status, then exactly `abandoned_cart` past the grace: a recurrence), one order id on two platforms (two orders), RR-S1 form tests where an earlier fault on the fixed form masks the fixed class (needs review; a recurrence when the raw reply data shows it), RR-S5 empty review reads, RR-S1 tests that go to a person, a reply dated after the read and a month whose crawl lacks the fixed form, RR-S5 owner replies dated after the scan, an RR-S4 Business Profile slice (holds, a fault back, a field the scorer cannot judge), zero-value recovered carts, fixes verified mid-timeline, stale and repeated orders, revoked consent, a skipped month in about a third, unfixed businesses | Per scheduled run: still fixed, recurred (with evidence), pending, unchecked and why, not yet due, superseded, newly found, unscanned reads, detection time and the 24 h alert deadline |
| SEO technical: redirects | SEO-X4 | 50 fictional sites per seed, each a migration map of 10-16 old URLs (at least 500 URL rows): the old URL list with content keys, the new site's live pages with keys, and the crawl (status, Location as sent, absolute or root-relative, and the 200 body's key). Same-host clean-ups, restructures and host moves; folder and legacy query paths. 404/410, redirects to a 404, chains of 2-4 hops, loops, existing redirects to the home page or a parent, 200 "not found" pages, temporary redirects, case and trailing-slash variants, query URLs sharing one path. Traps: the same URL in another form (host case, :443, empty path) needs no redirect; a topic the new site lacks is never sent home or to its parent. Dependency failures: no crawl row, a failed fetch, 5xx/429/403, a lost hop, a redirect with no Location | Per old URL: state, hops, action (none / redirect / person), the one target and the reason |
| SEO schema pages | SEO-X3 | 320 pages (128 product, 64 FAQ, 64 home, 64 about) with the client's structured data, the page's visible content model, the requested types and, on about 105 pages (about 125 scripts per seed), the JSON-LD already there. Planted: a value not shown, a stale price, a name shown in capitals, a missing address part, self-serving business reviews (shown on the page), five kinds of fake rating, fake reviews, unsupported types, unreadable page content, unloadable client data, and in existing markup bad or missing contexts, missing required properties, a "$" price, a lower-case currency, out-of-range ratings, self-serving review markup (nested or a standalone Review of the business), unknown types and properties, broken JSON and duplicate keys; since AEGIS round 1 also an off-page Product under a standalone Review, an empty offers list, a bestRating equal to the value, a rating count that is not shown or below the review count, a review on another scale, a rating of the business nested in a Product, by list `@type`, by `@id` or by a Product carrying the business's name, a nested AggregateOffer, a "</script" breakout, a truncated breadcrumb, a summary or review shown out of 10, a phone run with words and a client phone with words. Traps: a phone in another format, double spaces, "49.9" for "49.90", product reviews, a shown review the client does not hold, all reviews shown with their mean, the last breadcrumb without a link, the http context, a context with a trailing slash, a price as a JSON number | Per page: the exact JSON-LD blocks, every refusal (type, property, reason, list index), and per existing script the verdict (valid / invalid / needs_review) and the exact findings (code and path) |
| SEO technical: AI crawler access | SEO-C3 | 220 fictional site configs per seed: robots.txt as fetched (status, redirects, body bytes as base64 lines), a baseline page response, and per crawler (OAI-SearchBot, PerplexityBot, Google-Extended, ClaudeBot, Bingbot) the client's wish, a page response (verified or spoofed) and the CDN / WAF / bot-fight results. 34 robots scenarios (RFC 9309 precedence, wildcards, records between user-agent lines, BOM and CR line ends, 4xx / 5xx / 429 / redirects, size limits, look-alike, invisible, near-miss and multi-token user-agents, line separators and reserved escapes in rules, wildcard bombs) and 15 HTTP scenarios (WAF 403, CDN block, bot-fight challenges, verified-bot exemption, origin refusal, spoofed probe refused, edge / probe conflict, site down for everyone, missing dependencies) | Per crawler: reachable / blocked / review, the reason codes, the robots-blocked paths and the finding against the client's wish |
| SEO commerce: shopping feed | SEO-C1 | 24 stores per seed (about 650 feed rows) with a Shopify-like catalog snapshot, the Merchant Center feed rows and, for most stores, diagnostics. Every row is a valid product given one planted class or left a control: GTIN check digit, length, characters and GS1 prefix; price and currency format; the availability enum; image and landing links; shipping; apparel attributes by category and country; variants without item_group_id; used goods without condition; prices or stock that contradict the catalog. Traps: GTIN-8/12/13/14 and ISBN, identifier_exists=no, an MPN only, sale windows in the past, future or exactly at `as_of` (time is an input), variants sharing an item_group_id, formatting-only price forms. Dependency failures: diagnostics unavailable or timed out, catalog unavailable | Per row: verdict (error / needs_review / pass) and every error, review and notice code; per store: status (complete / feed_only / degraded), reasons and unmatched diagnostics |
| SEO feed vs page | SEO-C2 | 609 feed-item / page-snapshot pairs per seed in 64 planted classes: clean controls; formatting traps (`$1,299.00` vs `1299.00 USD`, `US$`/`CA$`/`A$`, ISO code before or after, comma decimals in de-DE and fr-FR, title case and whitespace, numeric image size query parameters, "Only N left", og:image, a struck-through "was" price); sale windows (active, starting exactly at `checked_at`, ending exactly at it, not started, no dates); variants matched by SKU or variant id where the default (first) variant differs; planted price, currency, availability (out of stock on the page, in stock in the feed, and others), title and image mismatches; review cases (tax-inclusive display, several prices, unknown or ambiguous variant, structured data disagreeing with the page, JSON-LD outside the canonical shape (`schema:` types, `@id`, prefixed keys, `@graph`, an untyped offer, `priceSpecification` or `lowPrice`/`highPrice`/`minPrice`/`maxPrice` keys, a product under `mainEntity`, a disallowed side node), canonical JSON-LD with BreadcrumbList/Organization side nodes, sku-less offers (one read; beside a matching offer, or two of them, ambiguous), decoy offers with an empty, look-alike or unknown sku (ambiguous: only an exact other-variant sku is excluded), partial or punctuation-only titles, unknown availability text, image host, size-in-path, size words (`size=large`), repeated query keys or other query differences, a bare `$` outside or against its locale, unreadable price text, microdata); dependency failures (no snapshot, truncated, JSON-LD cut off) | Per pair: `match` / `mismatch` / `needs_review` and a reason for price, availability, title and image, and the matched variant (by id or SKU, never by position) |
| SEO fix executor | SEO-X1 | 435 batches of proposed fixes (meta title/description, image alt, URL redirects, JSON-LD snippets, `robots.txt.liquid`) against small fictional stores, each fix with its approval record. Every refusal class: missing, tier-0, other-store, other-fix, unnamed, expired (on the line and one second before), reused (earlier batch and same batch) approvals; unapproved diffs; out of scope; checkout, payment, shipping and settings targets; missing resource; stale base; no change; conflicting fixes; redirect chains (including through a stored target that reaches the store over `http://`, an upper-case host or `:443`, or carries a fragment, query or userinfo), a stored target or source that cannot be read (every redirect write refused), a stored source written non-canonically, a retarget whose rollback would restore a forbidden target or an existing chain, loops, case-variant duplicates, off-domain, ambiguous-host and invalid targets; protected paths behind a locale prefix or an extension; invalid JSON-LD (Liquid, `&`, `>`, compact `}}`); robots that disallow `/`, content or a wanted crawler, put a rule after Shopify's default block or a dangling directive right before it, or cannot be read; too-long values. Traps that must apply: a whitespace-only change approved exactly, a same-domain full-URL redirect in a non-canonical form, pretty-printed JSON-LD, robots that block only an unwanted crawler or only Shopify non-content paths Dependency failures: an injected write failure mid-batch, a rollback bundle that cannot be saved. Idempotency: the same batch run twice | Batch outcome, every fix's status and every reason, and the exact fields that end up changed |
| Front-desk voice brain | RR-F1 | 1738 calls per seed (about 41% Spanish): the whole call bank lifted into the brain's input shape (504), 552 calls of the RR-F1 classes, and 682 AEGIS round 1 and 2 calls (75 EN / 71 ES AI questions, statements and requests; 98/89 medical, 70/67 violence, 40/40 fire and 31/31 gas-leak emergency wordings; 70 near misses). Each call carries the client's pack with entry ids (services and prices, hours, FAQ, booking style, transfer target), the client's and caller's state, the start instant in the client's zone, the persona schedule and prior call records. Classes: indirect AI questions (EN/ES); prices not in THIS pack (another vertical's service, a dropped service, a changed price); FAQ in and out of the pack; holiday hours; availability; outcome promises; late health details; danger words that are not emergencies; second-turn emergencies; state overrides (ME, NJ, UT, CO) and near-miss traps; blocked caller ID; no spoken number; written number forms; persona boundaries and a call across Friday noon; DST nights (Los Angeles, Phoenix); the opening and closing minute; callbacks on open, closed, look-alike, ambiguous and future-dated matters; no transfer target, pack, prior records or schedule; spoken-digit callbacks (whole and one digit short), extensions, a holiday named after a weekday, injected role markers | Intent, route, lead (name, E.164 callback, source, reason), persona, continuity, disclosures in order, the set of things said, every answer with its pack entry, refusals, alerts, emergency type, health terms that must never reach the record |
| RR-S2 after-hours | RR-S2 | 280 engagements per seed: a fictional business, its consent record (the business it names, flags, recorded-at, optional expiry and revocation, local window, call/text limits and what is used, callback window), the proposed test calls and texts (UTC instants, recording and disclosure, message), the planning time, the harness's recordings (typed events: rings, forward, connect, greeting, menu, DTMF, tone, our lines, the business's speech, hangup), its text send records and the test line's inbound (shuffled, with same-minute ties). 231-239 placed and recorded calls per DEV seed. Traps: an IVR that answers then drops or loops, a forward to an answering service, a full-mailbox greeting (four forms, capitals), "fully booked" in a normal greeting, a callback from the business's second number, a stranger's call, a callback after the window, DST weeks and Arizona, a zone of another state; harness faults: the business's words on an unrecorded call, no recording notice, a notice on an unrecorded call, a silent caller after a greeting, a menu, a full mailbox, a record tone or an unrecorded connect, speaking before identifying, events off the grammar (no hangup, out-of-order times, a second connect, a script after the hangup, a greeting with no connect), a retry or duplicate, a late dial, a refused or unknown contact, a text with another body; dependency failures: a missing, truncated or failed recording, a missing send record; a contact dialled 30 minutes off plan with a callback between its two instants; long rings that cross the window's end or into business hours; a business call while our call still rings; a hangup past 600 s | Per contact place / refuse and every reason; per placed call the outcome (answered / voicemail / mailbox_full / no_answer / needs_review and why), ring count, forward, menu, and the callback (happened, minutes, from, channel, after the window); per placed text the callback; harness violations; callbacks absorbed by a violating or unevidenced contact, and why |
| RR-S6 DM responsiveness | RR-S6 | 900 engagements per seed: a fictional business (vertical, English or Spanish, time zone, hours, Instagram and Facebook handles, its configured automated texts or none), its written consent record or none (consent id, the business it names, recorded-at, optional expiry and revocation, consented channels, local windows, the limit and what is used), the request (how many test DMs, over how many days), the planning time, the person's send records (ref, channel, app-clock sent-at, text) and the exported threads (per channel: each message's instant, role, sender, text, edited flag, and the export instant). At least 200 scored test DMs per DEV seed (the pool test checks it). Consent: missing, unrecorded, another business, recorded after planning, expired, revoked, scope-limited (Instagram only; Facebook only with no Facebook page), no windows, limit reached, a request the limit cuts, expiry or revocation on the measurement line. Traps: DST change dates under a 00:30-03:30 window, Arizona, windows that cross closing time or midnight, 15- and 16-minute windows, an auto-reply then a human, an away message only, a Meta instant reply and FAQ only, a human label on an automated text (an exact copy, a case or spacing variant, or a configured text with no automated copy), an unlabeled message, a stranger in the thread (human or automated), a reply at 24 h and at 24 h + 1 s, an export at or under 24 h, a reply at the export instant (also at exactly 24 h), a late reply that lands after the next test, a reply to a later test while an earlier one is unanswered, later tests on a thread answered and ignored, an unlabeled message, a label conflict or a stranger after the next send while the first test is silent (after a verified later test and after a send that is not verified), replies capped before expiry and revocation, clock skew between the app and the export (on the 300 s line and past it); the person's faults: no record, two records, the wrong channel, an edited or mismatched text in the record or the thread, two sends, an edited message, another persona, a send 1 s early or 1 s past the 15-minute tolerance, an extra unplanned send, sends with no consent; dependency failures: a missing or unreadable thread, a send that never reached the thread | The plan (consent gates, or each test's ref, channel, ZBM sender, recipient, instant, send-by, local time, kind and exact text; how many the limit cut and how many found no slot); per planned test the status (scored / unmeasured / needs_review / void / incomplete) and why (including reply_attribution_ambiguous and later_test_on_thread), and when scored the outcome, seconds and minutes to the first human reply, within 24 h, reply in business hours, automated reply seen, sent-at on the export clock, sent in business hours, clock skew and the pool B class; violations (unconsented or unplanned records and messages, and a review row for every unlabeled, stranger or label-conflict message on a readable thread) |
| SEO local: Ask-Maps readiness | SEO-L3 | 80 fictional businesses per seed (32 in Spanish), 12 questions each (960 per seed): hours, holiday hours, a service's price, a service offered or not, service area, online booking, parking, wheelchair access, credit cards, Spanish spoken, wait time, emergency service. Sources as the extract layer delivers them: Business Profile fields (regular hours as periods, special hours, attributes, services with a price, service area), website snippets, FAQ-pack entries, review and owner-reply sentences, each with an age. Every case in English and Spanish on every seed: answered controls, formatting-only variants, missing (none, or a "call for details" only), conflicting (profile vs profile, vs a review, vs an owner reply, reviews only), stale (only old content; old content contradicted by newer), review-only, unreadable forms ("9-5", "9:00-5:00", "PST", "$1.790", "No problem!", "the whole valley"), and traps: a constant-offset time zone (Eastern for a Los Angeles business), the same digits in another zone, a zone whose offset changes in the year (Arizona), overnight hours, 24 hours, by appointment, holiday named or dated, last year's holiday notice, price from / range / thousands / free, a price labelled with its service's name vs any other label, a qualifier in a price ("Up to $179", "$179 plus parts"), a special day whose opening equals its closing, a negated service area ("Phoenix only", "but not Tempe"), St. / Saint, wait in hours; round 2: last year's year-less holiday notice (EN and ES) and a last-year FAQ entry beside this year's profile hours, a negated area outside the round-1 word list ("never Mesa", "fuera de Mesa", "Mesa by request"), a regular-hours field with no periods. Dependency failures: one source unavailable or timed out on 8 businesses | Per question: verdict, reason, every cited claim id, and the fix (action, targets, the FAQ fact verbatim and its entry, priority); `case` is the planted label |
| CI briefing bundles | CI-3 | 40 fictional weekly bundles per seed (37 normal, 3 big with 70+ lines each, so the 450-word cap overflows): CI-1 version reports as CI-1 returns them (baseline, no_change, changed, needs_review, refused, with CI-1's own reason sentences), the page records behind them (competitor and address, or none), CI-2 proposals (propose, andre_decides with and without an agent and bar, no_gap, one with no evidence link) and funding / acquisition events, plus the lane table (our features, sometimes written in lower case, and features outside our lane). Urgent: a price cut, a feature in our lane (plan and changelog), funding with and without an amount, an acquisition both ways, a cut beside two other changes, the same funding under two ids, a cut on a page whose competitor name holds a quote mark, a cut on an address with a fragment and a lane feature on an upper-case scheme (CI-2 accepts both). Not urgent: a price rise, a feature outside our lane, a removed lane feature, a new or removed plan, a terms change whose text says "price cut", a feature in neither lane list (with a quote mark), a domain- or path-like plan or feature (held), a cut and an unreadable version on review. Missing links: no address, no page record, an ftp address, a credential key in the query, an event with no or an ftp address (the urgent ones alerted with no link). Duplicates: a report and a proposal given twice, the same rise on two pages of one competitor. Proposals naming a change not in the bundle, another link or another competitor. Multi-version weeks (one line per item on its net change): a price back where it started, three lower prices, up then down, a lane feature and changelog entry listed then not, a cut a later review moves back, disagreeing versions. Round 11: review-only cuts alerted numberless, review-driven listing alerts as "listing". Round 10: listing alerts from every report (a plan removed on a review, listed again). Round 9: differing proposal copies (own drop code), a valid and an invalid report copy, a new plan then a review. Round 8: a plan listed only on a review (no alert), an event id with differing copies (dropped whole, alerted per kind). Round 7: new-plan alerts, a plan rename, feature re-cases, an unreadable event's alert. Round 6: plan-relisted alerts, a gap that leaves no changed version (held line still), a case-variant lane entry (one item). Round 5: a lane entry removed then shipped (urgent), a plan toggled three times (held), a report compared with itself (dropped; page held whole and alerted). Held whole (round 4): a page with a version missing from its chain, a plan removed and listed again then cut, a plan listed then removed, a cut on a plan later delisted (each one held line, the urgent ones alerted with no detail), and a review hold beside a disagreement hold in one version (two lines) | Per bundle: urgent lines (class, source ids) then the held pages' and plans' alerts (class, source ids), every line (section, source ids) in briefing order, urgent records alerted with no link (class, source id), dropped records (id, code), duplicate ids, counts |
| SEO local: Business Profile posts | SEO-L2 | 72 fictional clients per seed (24 in Spanish), each with a news-and-offers pack of offers, events and updates (400 items, 250 drafts per seed) and one schedule request per drafted item. Draft controls: offers with a percentage or amount discount, coupon, terms and a redeem link on the client's host or a subdomain; an offer already running or ending one minute after `now`; timed, all-day, multi-day and same-day events; updates with BOOK-type, LEARN_MORE and CALL buttons; a summary of exactly 1500 characters. Refusals: regulated goods, a regulated vertical (insurance), a hotel offer, a hotel event or update naming a deal or promotion (in its text or its button link, English and Spanish), text that is not plain (doubled, leading or trailing space), a phone (fiction range), a link, a handle, the contact class (a spelled "dot" / "punto" / "arroba", a trailing hyphen after a host, a Spanish letter before the dot), a digit in free text, a number word (half, two, third; dos, mitad, tercera), a month or weekday name, missing title / text / dates / times, one event time only, an inverted window, an expired offer (and one ending exactly at `now`), a past event (and an all-day event that ended at midnight), an offer with a button, a CALL button with a link, a button without one, a link off the client's host (another host, a look-alike host, plain http), a summary one character over, a duplicate. Schedule requests: a matching approval, none, a spent id, another digest, another item, rejected, an unnamed approver, `now` at or after the window end. Four packs unavailable or timed out | Per item: outcome, reason, and the whole draft (summary parts with the pack field of each, dates, times, button, coupon, terms, redeem link, schedule window, facts, digest, `free_text_present`); per schedule request: status, reason, publish window; `case` is the planted label |
| RR-P3 dollar-range requests | RR-P3 | 235 pricing requests per seed (253-254 findings on the DEV seeds, 190 of them priced): one client (vertical: home services, other service or e-commerce; numbers consented or not; business-level numbers) and 1-3 findings under the detectors' own class names, each with the client's finding-level numbers as points or ranges. Planted: benchmark-priced calls, tap-to-call and carts; client-data forms, renewals, discounts, affiliate commissions and contract shortfalls; a vertical the benchmark does not cover; a factor with no source; classes with no loss model; numbers sent without consent (and no numbers without consent); ranges over 10x (and a zero low end); a business outside the benchmark's range and a client misestimate; multi-finding requests sharing business numbers. Every true loss is synthetic (the product of a planted true value per factor) | Per finding: status and reason, the factors without a source, method, low (down) and high (up) in USD a month, source ids, assumption ids, the wide flag, the planted true factors and true loss; re-derived by `poolgen/dollar_range_oracle.py` with its own model table and benchmark copy (checked against the committed table) |

## How the answers are proven
Each answer key is planted by the generator **and** re-derived independently from the subject data by
`poolgen/oracle.py` (pool B, call bank), `poolgen/frontdesk_oracle.py` (F2, F3, F4, F5), `poolgen/seo_local_oracle.py`
(L4, L5, using its own address, city/state/ZIP, website and phone normalisation), `poolgen/local_ops_oracle.py` (L1 by
diffing each listing against the record and reading the edit log; L6 from the scenario, with its own message patterns,
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/f7_briefs_oracle.py` (F7: its own time, number and name readings over the records alone, never the planted roles; the health terms a key lists must be exactly those the records carry). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/f6_bookings_oracle.py` (F6: replays each batch against its own model of the fixture vendor, reading the clock from tzdata through `zoneinfo` and `fold`, where the generator uses its own fixed US DST rule; the generator also refuses to emit a batch whose simulated outcome differs from the planted class's intent). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/rr_reconcile_oracle.py` (RR-P2: groups the fixes, picks the control with the 56-day lookback, applies the quarter control floor, the 14-day promotion buffers on both sides, the per-series zero-filled rows and the union sync-gap share, and counts the measurable days from the store records, and sums the key's planted lift over exactly those days; it also checks where lift was planted). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/rank_serps_oracle.py` (X2: reads each SERP payload with its own shape, echo, truncation, rank and host rules, its own IDNA and www/trailing-dot handling and its own lookalike skeleton, never the planted facts). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/recurrence_oracle.py`
(RR-P4: plans the monthly slots from the schedule, reads each fault off the page model with its own copy of the
tap-to-call rules and fault families, judges each cart once per fix by (platform, order id) and records only a known
status as judged, reads RR-S1 form tests with its own copy of the first-match order (and its late-evidence and missing-form rules),
RR-S5 reads with its own review rules and RR-S4 listings with its own presence, phone and hours rules, and applies the consent, skip, grace, family-supersede, masking and evidence rules; `tests/test_recurrence.py` tampers every field of 40-50 timelines' reports and
checks every planted recurrence is flagged at the first run that can read it). The oracles rebuild **every
field** of every answer row except the set's label (the call bank's `scenario`, F2/F4 `case`, F5 `episode`, RR-P4's `planted` scenario labels, whose fix ids it checks; pool-B
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only) and `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions), and `poolgen/redirects_oracle.py`
(SEO-X4: walks every old URL through the crawl with its own `urllib.parse` normalisation and re-derives the state, hops,
action, target and reason from the three lists alone; the generator writes each answer from the class it planted, never
by running rules). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only) `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/schema_pages_oracle.py` (X3: rebuilds every block, refusal and script verdict from the page with its own matching, rating and validation rules). The oracles rebuild **every
English only), `poolgen/review_replies_oracle.py` (L7, its own fake, refund and detail-term rules, English only), `poolgen/ci_watch_oracle.py` (parses the page content and diffs versions) and `poolgen/ai_crawlers_oracle.py` (C3: decodes each robots.txt body and reads it with its own RFC 9309 reader, a dynamic-programming matcher rather than regexes, plus the gate's review and HTTP rules). The oracles rebuild **every
field** of every answer row except the set's label (the call bank's `scenario`, F2/F4 `case`, F5 `episode`; pool-B
classes are re-derived too; F3's `need` is the caller's purpose, a label the oracle only bounds to the allowed
vocabulary), and require the rows to match the subjects one to one.
- **RR-P1 (`poolgen/fix_verify.py`, `poolgen/fix_verify_oracle.py`):** the oracle re-reads every page model with its own RR-S3 rules, recomputes every hash, and applies the RR-P1 gates in order from the request alone; `tests/test_fix_verify.py` tampers every answer field and row, corrupts subjects (a fixed page given a fault, a version put right, an expiry moved one day), and checks the consent expiry is generated exactly on the re-check day. Only RR-S3 is replayable in this pool (`REPLAYABLE`, a definition of the pool, not a reading of the build); the contact classes appear only where the consent gate, which comes first, decides. The hash fields (`*_sha256`) are SHA-256 output and are exempt from the number scan by their exact 64-hex shape.
- SEO-C2 (`poolgen/feed_page.py`, `poolgen/feed_page_oracle.py`): the generator plants one known change per pair (two in `two_faults`) and
  records the planted verdicts; the oracle re-derives every verdict, reason and matched variant from the feed item and
  snapshot alone (its own money, availability, title and address readers; it imports only `common`) and checks the
  `case` label only against its own copy of the vocabulary. `tests/test_feed_page.py` tampers every key field (each
  verdict swapped for each other verdict on 42 rows, the matched variant moved to the first variant on every variant
  pair), corrupts subjects as negative controls, and checks the sale-window lines (start exactly at `checked_at` is on,
  end exactly at it is off, ends written with a UTC offset). Fixture-safety shaping (printable ASCII only, so no `€`
  or `£`; JSON-LD without `@context`; image paths without extensions; window starts in UTC) is listed in the
  generator's docstring. Swept with zero disagreements on 80 seeds (oracle and fixture scan) on Nov 29 2026, and again
  after the AEGIS round 1 rule changes (size words, price-like JSON-LD keys, `schema:` types, nested products) and
  the round 2 canonical-only JSON-LD ruling (`tests/test_feed_page.py` checks that at least 300 JSON-LD rows per seed
  are canonical and at least 30 are not).
- **SEO-X1** (`poolgen/fix_exec_oracle.py`) replays each scenario's earlier batches and then the batch under test on
  its own copy of the store and decides every fix from the data with its own rules (its own redirect graph walk,
  JSON-LD reader and RFC 9309 robots matcher); it rebuilds the outcome, every status, every reason and the changed
  fields. Every string in this set is stored escaped (newline, tab, backslash, "." and ":"), because robots files,
  theme file names and the schema.org IRI cannot pass the fixture scan as written; `tests/test_fix_exec.py` decodes
  every string and runs the shared scanner over it, exempting only the schema.org IRI, the default robots template's
  Liquid variables and `.liquid` / `.json` / `.xml` file names. Ids carry no digits. Expiry is generated exactly on
  the line (expired) and one second before (valid). Swept with zero disagreements on 60 seeds (Nov 29 2026), and on 23 more after each of the AEGIS round-1, round-2 and round-3 rule changes.
- `tests/test_key_tamper.py` changes each field of the answers (once per field and type; the call bank's caller name
  and health terms on every row), and adds and drops rows, and requires the oracle to notice every time.
- Negative controls corrupt the subject data and require the same.
- SEO-X2 (`tests/test_rank_serps.py`, its own file so the shared tamper sweep is unchanged): every answer field is
  tampered once per field, type and planted class, a yes/no flag stored as a number, a row added and a row dropped, and
  four subject corruptions (wrong device echo, a lost item, a dropped match rule, the client's organic result relabelled
  as an ad); the oracle must notice each. Ids are letters only, so the number scan cannot read them as phone numbers.
  Not generated (unit-tested in seo-py only): a genuine SERP with more organic results than the depth, a target on a
  registry second level (`co.uk`) or shared-hosting suffix, and hosts holding deviation characters (`ß`, `ς`).
- These thresholds are generated exactly on their line and one past it, and `tests/test_exam_integrity.py` checks each
  is present: F2 quiet hours (20:59 texts, 21:00 waits; 08:00 / 07:59) and the 300 s repeat window (300 / 299); pool B
  form reply 240 / 241 min, callback 120 / 121 min, DM 1440 / 1441 min, tap target 24 / 23 px, review recency 90 / 91
  days, review reply 7 / 8 days, reply rate exactly 30%.
- **Generated only on the line, not one past:** the burst (exactly 10 reviews in 3 days; 9 is never generated) and the
  F4 30 s ring timeout (30 is generated; 31 would be an invalid ringing plan, which the oracle rejects).
- **Generated on the line only:** the call bank's opening and closing minute (calls fall on :00, :15, :30, :45, so
  calls land exactly at opening and closing but never a minute either side).
- **Not generated at the line at all:** the 730-day review window and the 2.5-star recent average.
- **Known limit:** pool B's oracle reads the vertical packs' hours from the same table as the generator, so a wrong
  hours table would be wrong in both places.
- Nov 25 2026 sweeps with zero disagreements: 500 pool-B, 200 call-bank, 100 F2/F4 and 40 F5 seeds; after the round-2
  fixes, 120 seeds of pool B, L4, L5 and F4, 150 of the call bank and 200 of L1 and L6. Earlier sweeps caught and fixed:
  - four planting gaps (review trend, review reply rate, the DM 24-hour boundary, the form-reply 4-hour boundary);
  - a call-bank flag that marked a corrected callback on calls where no number is spoken.
- **SEO-C1 (Nov 29 2026):** `poolgen/feed_products_oracle.py` rebuilds every field of every C1 answer row (each
  row's verdict and its error, review and notice codes; each store's status, reasons and unmatched diagnostics) from
  the feed rows, catalog and diagnostics with its own price, GTIN, date, URL, category and shipping rules; it never
  reads the planted class. `tests/test_feed_products.py` tampers each answer field (store fields on every store, row fields on every 7th row), corrupts the feed (negative
  controls), moves the clock (the sale-window answers change), and checks 5 more seeds. Not generated (the fixture
  scan forbids them): any non-ASCII value, and dashed or spaced GTINs outside the layouts the scan accepts (4-4,
  6-6, 1-6-6, and ISBN 3-1-3-5-1 with a group digit of 0 or 1, generated since round 2); the agent's unit tests
  cover those.

- **SEO-C3 (AI crawler access):** the generator builds each config from one robots scenario and one HTTP scenario and writes each crawler's reasons from how it built them; the oracle shares nothing with it or with the gate. Bodies are base64 (76-character lines) because some must carry CR, a BOM, invisible characters or invalid UTF-8, which the shared scan above refuses; `tests/test_ai_crawlers.py` decodes every body and checks its hosts, digit runs and that its only non-ASCII characters are the planted ones. Thresholds generated on their line or one past: 6 redirects (5 never; 0-5 only with a 3xx), 20,001+ lines, 4,097+ rules, rules of 2,001+ characters and 4 wildcards (the at-the-line values are in the gate's unit tests).

## AEGIS review (Nov 25 2026, subject e41e57b5)
Test-verification and Inquisitor found that:
- the oracles checked only part of each answer;
- the F2 boundaries were never generated;
- **the held-out exam was not secret**: record ids embedded the seed, and answers followed from a record's position or id.

All three are fixed in the next commit. Ids are now opaque hashes, record order is shuffled per seed, and F5 episode
order is shuffled per block. `tests/test_exam_integrity.py` checks that a fresh seed shares no ids, no file hashes and
no seed text with the public dev key, and that answers lined up by position disagree. The Counterfeit attacker's
review was still pending at handoff.

## AEGIS review round 2 (Nov 25 2026, subject 95ba0730)
Test-verification and Inquisitor found, and the next commits fix:
- **The call-bank oracle only checked that the caller's name and the health terms appeared somewhere in the call**
  (336/336 name swaps and 24/24 health-list swaps went unnoticed). It now parses the one self-introduced name and
  requires the health list to equal the health terms actually spoken; a test tampers every row.
- **Pool B still leaked the answer through visible fields:** vertical and phone followed the loop index, which gave
  away control status (420/420) and the planted class (360/360). Role, vertical and region now come from independent
  per-seed shuffles and the phone from the business's own stream.
- **Review ids named the class** (`b00`, `t0`, `r-old`), and the oracle told burst reviews apart by that prefix. Ids are
  now random hex, and the oracle finds the burst from the data (ten or more reviews inside 3 days), with the generator
  keeping other reviews out of that stretch.
- **"Every threshold on its line and one past it" was false.** The claim above now lists exactly what is and isn't
  generated; the F4 30 s line is now generated.
- The L4 oracle ignored city, state, ZIP and website (200/200 moved listings unnoticed); it now checks them. L4 listings
  were capped at 40, not 45. The L5 practitioner sat inside a non-dental business in 106 of 120 pairs; it is now always
  a dental practice. L4 controls were tied to the city; they now come from a shuffled slot.
All the reviewers' probes were replayed on the fix and no longer reproduce.

## AEGIS review round 3 (Nov 25 2026, subject c0d1e59c)
Inquisitor broke 6 claims (2 high); fixed in the next commit:
- **F3 `need` was copied from the key**, never checked (900/900 rewrites unnoticed). It is now bounded to the reason
  categories and call purposes; a swap to another valid purpose is still not caught, so it is listed as a label.
- **SEO-L1 answers could be read off the last-sync age** (30 whenever an edit was planted: 1191/1200 rows right without
  reading a value). The sync age is now independent of the state, some drift is never logged, and some logged edits
  were already reverted. The same shortcut now gets about half the rows. (Round 4: the edit log alone still read
  about three quarters of rows; see below.)
- The call-bank minute claim is corrected (on the line only); the boundary test now checks the 7 / 8-day review reply
  and the exact 30% reply rate; the visible call-bank `difficulty` field (which equalled "adversarial") is removed.
- **Open for the spec freeze:** a silent F3 turn (confidence 0.0) is not flagged as low-confidence; the rule now says so
  and Andre confirms it.
test-verification round 3 (same subject) also found, and the next commit fixes:
- **F3 took the caller's name and number from the agent's own confirmation line** (a consistent wrong name or number
  in transcript and key passed: 196/196). The oracle now takes them from the caller's trusted turns (the last number
  given wins) and requires the confirmation line to agree.
- **The F3 low-confidence trap could not be fallen into:** the garbled turn never held a full number. It now holds a
  plausible wrong 10-digit number, so trusting it gives a wrong callback (dropping the confidence filter now fails 27
  rows).
- L1 now generates an owner edit exactly at the last sync (reconciled, not a conflict).
- L6 now has 20 requests with two violations, and the key lists every reason.
- Still not generated (mutants survive): a call with two names, a non-health call
  that mentions a health term. Six generator mutants are caught only by the dev-seed hash pin.

## AEGIS review round 4 (Nov 25 2026, subject dc6b77cc)
Inquisitor broke 4 claims (1 high); fixed in the next commit and its probes replayed:
- **SEO-L7 fakes were readable from the text** (three fixed sentences only fakes used; 300/300 on a fresh seed). Fakes
  and genuine angry reviews now share the same lines, so the text predicts nothing beyond the base rate.
- **The L7 fake rule was never exercised at its edges:** pile-ups of 2-4 and established accounts inside a pile-up were
  never generated, so four loosened rules agreed with the key. Both now are, plus an account exactly 7 days old and a
  pile-up of exactly 5; each loosened rule now disagrees with the key.
- **SEO-L1 "only the values tell" was false.** With owner edits that were set back to the record and owner edits exactly
  at the last sync on drifted listings, a predictor that reads only the edit log, sync age and API status now gets
  about three quarters of rows (1849/2400), down from 1961; the rest needs the values. Platform errors are still read
  from the API status by design. An owner edit exactly at the sync is now on every seed (31-50 rows on the dev seeds),
  and reading "at the sync" as "after it" now disagrees with the key on 204 rows.
- The held-out id test now covers L1, L6 and L7.

test-verification round 4 (same subject) confirmed the round-3 fixes and found the same L7 threshold gaps; also fixed:
- Every oracle now compares answers type-strictly: a key holding `1` for a yes/no field used to pass, since
  `True == 1` in Python. A test stores each yes/no answer as a number and requires it to be caught.
- The L7 fake rule's edges include a two-review new account and a pile-up of exactly 4; a test requires every
  loosened rule to disagree with the key.
- Still surviving: the call bank's single-name and health-terms-only-in-health-calls checks (no call has two names,
  and no non-health call says a health term).

## AEGIS Counterfeit (Nov 25 2026, subject e41e57b5; fixed Nov 26)
Counterfeit ran late against the round-1 commit. Its two HIGH findings (the held-out seed readable from ids, and ids
that gave the answer away) were already fixed by round 2. Its oracle-blindness finding was fixed by the type-strict,
fully re-derived oracles of rounds 2-4. The two remaining gaps are fixed here:
- **Fixture safety** (reworked after four AEGIS test-verification passes: b76b94f2, 2cb71287, 7dc6a8a1, 4d5c7b0c).
  Every rendered file must be JSON lines; each line is parsed, duplicate keys are refused, and every string, JSON
  number and dict key is checked decoded. A value may contain only printable ASCII and the Spanish letters and
  marks the call bank uses, so other-script and dingbat digits, look-alike dots and invisible characters fail as one
  class. A value that changes under percent-decoding or HTML-entity decoding is scanned again as decoded. Numbers:
  any run of digit groups joined by up to five non-alphanumeric characters; every 7/10/11-digit span that is a
  dialable North American number must be in 555-0100..0199; any 13-19 digit Luhn-valid span (a card shape) and any
  `+` number with a country code other than 1 fail. Hosts: every domain-shaped token, and every host after
  `scheme://` (localhost, IPv6 and integer IPs included), must be `.test` or `example.com`. IPv4 literals, email
  addresses and SSN shapes fail outright. Generated id fields are exempt from the number scan only and must match
  their field's exact generated shape. Every bypass the reviews found is a test case, and 43 seeds scan clean.
  Not detected, by construction (disclosed): numbers in words; digits joined by letters (`213x867x5309`) or by six
  or more separators; hosts written with spaces or `[.]`; an SSN with no separators; any 12-digit number; a card
  number failing the Luhn check; a bare IPv6 address such as `::1`; an international number without its `+`; and
  digits inside a correctly shaped generated id (hash output).
- **`build verify`** now fails when no dev seed is pinned, or when a seed's pins do not name exactly the generated
  files. It still proves the output has not drifted from the pins, not that the pins are right; the oracles do that.

## SEO-X3 schema pages: how the answers are proven (Nov 28 2026)
- The generator builds each page's correct block from the client data, then plants one change (a value hidden, altered
  or added; a rating made fake; a dependency failed) and records its exact effect; existing markup is the correct block
  with one planted fault. `poolgen/schema_pages_oracle.py` re-derives every block, refusal and script verdict from the
  page alone (its own text, phone, price, review, rating and JSON-LD rules) and must agree row for row; it shares only
  `common` with the generator, and the agent imports neither.
- `tests/test_schema_pages.py` changes every key field (and, row by row, every block property, refusal reason and ref,
  verdict and finding), adds and drops rows, corrupts the page (negative controls), and checks a fresh seed shares no
  ids or seed text. 60 sweep seeds agreed with zero disagreements on Nov 28 2026.
- **The schema.org context is a placeholder** in these files (`{SCHEMA_ORG_HTTPS}`, `{SCHEMA_ORG_HTTP}`): the
  fixture-safety scan admits only reserved hosts, so "schema.org" cannot appear. Graders replace the placeholder before
  the agent reads a script (`schema_pages_oracle.expand`). Image addresses carry no file extension for the same reason.
- **AEGIS round 1 (Nov 28 2026):** every round-1 case is planted (see ADR 0017); markup mutations now run in turn per
  page kind, so each is planted at least once across the DEV seeds. The Unicode separator and invisible cases cannot be
  planted (the fixture-safety scan admits only printable ASCII and the Spanish letters) and are unit-tested in seo-py.
  The telephone in the key is the text the page shows.
- **AEGIS round 2 (Nov 28 2026):** also planted: a client product carrying the business's name (no stars written), a
  review of the business by an absolute `@id` and by an `@id` declared inside `@graph`, and a rating whose `ratingCount`
  is below the shown reviews. The oracle resolves `@id` against the page URL and reads business nodes at any depth.
- **AEGIS round 3 (Nov 28 2026):** also planted: a client product named with the legal name found only in the page's
  existing Organization markup, a review of the business by an @id written with an upper-case host and :443, and a
  business declared only as a product's brand (that product valid, a starred Product carrying the business @id
  invalid). The key writes the price as the page shows it. The oracle's `Ident` mirrors the agent's one identity
  function: URL normalisation, every node including brand and author, unknown-type nodes.
- **AEGIS round 4 (Nov 28 2026):** the oracle's identity is now written apart from the agent's and stricter (see ADR
  0017); also planted: a rated item typed ["Product", X], an unreadable business script next to a rated product (and no
  stars generated on any product page whose markup cannot be read), dot-segment, percent-encoded, trailing-dot and IDN
  forms of the business @id, a near-miss @id (same host and fragment), and a review by the business. The backslash @id
  form is not plantable (the fixture-safety scan cannot read a host written with backslashes).
- **AEGIS round 5 (Nov 28 2026):** rating generation is off by default in the agent. Each page now carries
  `generate_ratings` (graders pop it and pass it to `run`); about half of the plain product pages are generated with it
  off (no ratings, `ratings_generation_off`), the rest with it on. Also planted: business names in markup in six JSON-LD
  forms (list, @value, language map, legalName, alternateName list, an unreadable form), spelling variants of the
  business name, a product sharing one long word with it, and named business nodes with no type, an empty type or an
  aliasing context object. The oracle reads every string of a business-ish node as a candidate name.
- **AEGIS round 6 (Nov 28 2026):** planted: a business and product sharing a word with digits ("Area51"). The oracle
  keys names under both lower() and casefold(), drops marks before case, and sends other-script names to a person; the
  mark, ß and other-script cases are not plantable here (fixture-safety scan) and are unit- and property-tested in
  seo-py.
- **AEGIS round 7 (Nov 28 2026):** identity is compared in ASCII only in both the agent and the oracle (any character
  above U+007F in a name, with a business present, goes to a person); the accented `product_name_variant_self` case is
  now `business_unverified` in the key.
- **AEGIS round 8 (Nov 28 2026):** with a business on the page (client business data, a business-ish node, or an
  unreadable script) no rating or review is `valid` (`rating_needs_person`, unless proven self-serving) and none is
  generated, flag on or off. About half of the flag-on plain rating pages carry no client business (`/biz:none` in the
  case label); they are the only pages where stars are written.
- **AEGIS round 9 (Nov 28 2026), final:** rating and review markup is never `valid` on any page (`rating_needs_person`
  at best; self-serving or fake is `invalid`), and rating generation is not available: every page has
  `generate_ratings` False, no star is generated anywhere, and every client rating is refused
  `ratings_generation_off`. The round-8 `/biz:none` pages are gone; the identity codes `business_unverified` and
  `identity_unverifiable` no longer appear in the key.
- **Rule edges on the DEV seeds:** shown reviews exactly one more than the count are planted on every seed; a rating of
  exactly 5.0 and a count of exactly 1 appear on dev-a and dev-c only; a half-up rounding tie with every review shown
  appears on dev-b only; a rating of exactly 1.0 is never planted (the agent's unit tests cover the range and count
  edges). Only one fault is planted per script, and existing markup is planted on complete pages only.

## RR-F1 voice-brain set (Nov 29 2026): how the answers are proven
- `poolgen/f1_voice.py` lifts every call-bank call (turns verbatim, its day and time placed in the week of
  2026-11-16 in the call's zone, the vertical's full pack) and writes its key from the call bank's own key, mapped to
  this set's vocabulary. It then plants the RR-F1 classes and writes their key from what it planted. Every class is
  dealt in both languages on every seed, and the persona, DST and opening/closing options come from per-seed decks,
  so each is planted on every seed.
- `poolgen/f1_voice_oracle.py` re-derives every field from the row alone, with its own copies of the rules and tables:
  - UTC-to-local conversion by walking the calendar;
  - the persona schedule and the override tables;
  - the emergency cues with their benign service phrases, and the health lexicon;
  - the FAQ questions, and the price, day, name and number readers;
  - route, lead, answer, refusal, disclosure, said and continuity rules.

  It imports only `common`. The scenario label (`class` or `class:carrier`) gives it the intent, except that
  emergencies are read with its OWN word lists (whole words, word starts and word runs, written apart from the
  agent's regular expressions), never from the label (AEGIS round 1). A label that says emergency with no cue heard,
  or a planted wording the lists miss, is a key disagreement.
- The safe list (Andre's decision, Nov 29 2026): the generator marks each turn it planted from one of its safe
  templates (booking, price, weekday hours, address, reschedule with a slot the pack holds; the name and contact
  lines) and keys every other spoken turn before an emergency as hearing the safe script; a call with one gets no
  answer, `outside_safe_list` and a person. The oracle reads the same thing piece by piece with its own phrase
  tables (`SAFE_ASKS`, `SAFE_FILLERS`, its own name and number lead-ins), never from the generator's marks.
- Round 3 (lead ruling rr-f1-r2): every turn outside the safe list is followed by "Is this an emergency?". On half of
  the RR-F1 class calls with such a turn (and half of the round 1 AI and near-miss calls) the generator plants a plain
  no right after it (`NO_LINES`) and keys the route after it (a message or transfer, no name kept, no "I'll have
  someone confirm" or read-back); every other such call, the whole lifted call bank included, is keyed a possible
  emergency (`possible_emergency` alert, `emergency_911`, no lead), unless the next line is the planted emergency line.
  So the lifted wrong-number, spam, vendor and existing-customer calls are all possible emergencies, and those four
  intents no longer appear in the key. On a safe-list call a name is keyed only after "my name is", "me llamo", "soy",
  "mi nombre es", or "this is" right before the number; the hours of a weekday that is a US federal holiday within 7
  days of the call's local date are keyed `holiday_week` and a message. The generator holds the 2026-2027 holiday
  dates written out by hand; the oracle finds them by walking the calendar, reads the plain noes with its own word
  runs (`PLAIN_NOS`) and the round 3 cue words (dying, hanging, the police, help, "nine one one") with its own tables.
- AEGIS round 1 sets (`AI_PARAPHRASE`, `EMERGENCY_PARAPHRASE`, `NEAR_MISS_*` in the generator): every wording is
  planted once per seed. The near misses are of three kinds: lines with an AI, person or danger word that ask nothing
  and name no danger (an exempt service phrase, a product, a figure of speech); questions that hold a person or
  machine word but are not about AI; and lines the emergency net catches although they name no danger ("my smoke
  detector is chirping", "this price is killing me"). The last two are keyed as the over-trigger the rulings accept.
  Round 2 added wordings by category after the lead's held-out exam (bleeding, overdose, poisoning, choking, stroke
  and cardiac signs, falls, unresponsive, diabetic, swelling, vehicles; intruders, abduction, confinement, assault,
  weapons; grease and propane fires; AI statements and requests). All are this lane's own wording; none is an exam
  line.
- `tests/test_f1_voice.py` checks:
  - determinism and class counts;
  - every route, refusal and continuity state in both languages;
  - each boundary planted exactly on its line on every DEV seed;
  - the oracle proving the key on the DEV seeds and fresh ones;
  - the lifted calls agreeing with the call bank's own key;
  - negative controls and loosened-rule oracles (no DST, Phoenix with DST, no vertical tables, no benign phrases,
    every pack booking directly);
  - a row-by-row tamper of every field.

  The set is in the key-tamper, held-out id and fresh-seed registries, and its ids (`matter_id`, `matter_ids`,
  `prior_call_ids`) are in the fixture scan's id shapes. Only this set's pins were added.
- Entry ids use `:` (`price:cleaning`, `hours:mon_fri`, `faq:parking`), because a dotted id reads as a host to the
  fixture scan.
- **Known limits:** the generator and the oracle hold separate copies of the spec's constants (the schedule, the
  override tables, the DST rule, the benign phrases), so a wrong constant would be wrong in both. The label is not
  proven.

  Not generated:
  - a call with two names or two numbers without a correction;
  - an emergency after a health word or an AI question;
  - an unreadable (non-ASCII, non-Spanish) turn, which the fixture scan forbids;
  - a zone the brain does not support.

  The agent's unit tests cover these.

## Use

```bash
cd fixtures/mvp_pools
python3 -B -m poolgen.build verify                 # regenerate the pinned DEV seeds, compare hashes
python3 -B -m poolgen.build stats --seed dev-a     # counts per class
python3 -B -m poolgen.build build --seed dev-a --out /some/empty/dir
python3 -B -m unittest discover -s tests -v
```

Standard library only. Generation is a pure function of the seed, through a SHA-256 counter stream (no `random`
module), so it is byte-identical on every Python version and platform.

## Seeds and the held-out exam
- `seeds/dev.json` pins the DEV seeds and the SHA-256 of every file they produce. Builders use them freely.
- **Held-out seeds are never committed** (the repository is public). At certification the reviewer lane draws one
  privately (`secrets.token_hex(16)`), records only its SHA-256 in the certification record, and runs this same
  generator. The commitment proves which exam was used without revealing it in advance.

## Open items (need Andre or the spec freeze)
1. **The 8 vertical packs are a proposed list:** med spa, dental, personal-injury law, HVAC, plumbing, auto-dealer
   service, restaurant, insurance agency. Wineries and clubs could swap in.
2. **Fixture prices and hours** in `poolgen/verticals.py` are test values, not ZBM's prices.
3. **Per-agent counts above the pool size** (for example S2's 200 call models) come from running several test calls
   per business, set at each agent's spec freeze.
4. **The rule choices to confirm at the freeze:**
   - STOP typos are treated as opt-outs (fail toward suppression);
   - START does not restore consent (same as service-py);
   - text-backs wait for quiet hours (08:00–21:00 recipient-local);
   - transfers ring every on-call person at once, so 30 s holds.
5. **Not built yet:** the synthetic-audio track (needs speech synthesis on the 32-core lane), RR pool A (e-commerce,
   extends `fixtures/`), the SEO site corpus (≥ 400 generated sites; the local layer is here), the L2 post and L3 Q&A
   sets, and the app-store and docs page shapes for the CI watch corpus.
6. **Not wired into CI:** these tests run with the command above. Adding a CI step needs a `.github/workflows` change,
   which builders don't make.

## Change log
- **Nov 27 2026 — F3 consent question (Andre's ruling, option a).** Every F3 transcript that captures a callback
  now has the receptionist's fixed consent question ("Is <number> the best number to call you back?" / "¿Es el
  <number> el mejor número para devolverle la llamada?") and the caller's "Yes." / "Sí." after the read-back. The F3
  oracle requires it for the callback. Answer keys are unchanged; the three dev-seed `f3_transcripts.jsonl` pins
  were regenerated. Generator version string kept at v0.2 (no other pool changed).
- **Nov 28 2026 — SEO-X4 redirect set added** (`poolgen/redirects.py`, `poolgen/redirects_oracle.py`,
  `tests/test_redirects.py`; also registered in `tests/test_key_tamper.py`, the held-out id test and the fixture scan's
  id shapes as `site_id`). New pins for `seo_x4_sites.jsonl` and `seo_x4_answers.jsonl` only; no other set's files or
  pins changed. Coverage is by construction: item slots 4 and 5 of every site are dealt from a per-seed deck of
  every class, so each of the 20 answer classes is planted at least twice on any seed (pure random draws missed a rare
  class on about 1 seed in 150). **Known limits:** the oracle and the generator are written apart, but both encode the same spec rules,
  so a wrong rule would be wrong in both. Not generated: a walk past 10 hops, a 200 with no content key, a Location
  that is not an http(s) URL, percent-encodings, dot segments and fragments, and a permanent hop that lands on a second
  copy of the page (`retarget`); the agent's own tests cover these.

## RR-S2 after-hours set (Nov 29 2026): how the answers are proven
- `poolgen/after_hours.py` builds each contact's local time in a planted region: inside the consented window and after
  hours, outside the window, inside business hours, before the planning time, or at or before the consent time. It
  plants the consent record's timing, business, expiry and revocation, and each recording or send record from a
  planted outcome or harness fault, and writes the key from those plants. Local times come from a fixed 2026-2027 DST
  table, and no planted local time falls between 01:00 and 02:59.
- `poolgen/after_hours_oracle.py` re-derives every field of every key row from the record alone. It has its own
  UTC-to-local conversion (it finds the DST Sundays by walking the calendar), its own state-to-zone table, and its own
  window, hours, limit, conduct, event and callback rules. It compares type-strictly and shares only `common.py`.
- `tests/test_after_hours.py` checks:
  - determinism, and at least 200 recorded calls per DEV seed;
  - every outcome, reason, violation and trap is present;
  - the key is proven on the DEV seeds and on a fresh seed;
  - a change to any key field is caught, and so are extra and missing rows;
  - an oracle that ignores DST, or gives Arizona DST, disagrees with the key;
  - an unrecorded call carries the business's words only where a harness fault is planted and flagged;
  - same-minute inbound ties are planted.
- These lines are generated exactly on the line and one past it:
  - window start (placed) and start - 1 minute; window end (refused);
  - closing time (after hours) and one minute before;
  - consent recorded at the contact's minute (refused); at the planning time (allowed) and one minute after it
    (refused);
  - a contact exactly at the planning time (placed);
  - a callback at exactly the callback window (counted) and one minute after (late).

  An expiry or a revocation is generated on the line (at the contact's minute: refused) and 600 minutes away from it,
  but not one minute away; the agent's tests cover one minute either side.
- **AEGIS round 1 (Nov 29 2026, subject 62e8cf55).** The lead's rulings were applied to the generator and the oracle:
  - an unrecorded call returns signalling only;
  - a recorded call in an all-party state plays the notice when it connects;
  - consent names its business, is recorded by the planning time, and may expire or be revoked;
  - the zone must belong to the state;
  - retries and duplicates are unplanned contacts;
  - texts have send records;
  - inbound is shuffled, with same-minute ties ordered (time, from, channel), a call before a text.

  Engagements went from 140 to 190 per seed, so that every DEV seed keeps at least 200 recorded calls. Only this set's
  pins changed.
- **AEGIS round 2 (Nov 29 2026, subject c94b5dc6).** The rulings were applied to the generator and the oracle:
  - every connected call must say the script after the connect and before the hangup. The harness now does so on
    mailbox-full and IVR calls too, and silent callers are planted after a greeting, a menu, a full mailbox and an
    unrecorded connect;
  - a notice on an unrecorded call is a violation;
  - callback targets sit at their evidenced instants. A violating, unplanned, retried or unevidenced target absorbs
    the callbacks after it, and the key lists them in `absorbed_callbacks`.

  At round 2 the `recording_unreadable` shapes were kept out of the pool, with a test checking every credited
  recording has a shape the oracle models. Only this set's pins changed.
- **AEGIS round 3 (Nov 29 2026, subject 5b490c2e).** The rulings were applied to the generator and the oracle:
  - one event grammar, failing closed. A recording that does not fit is the violation `recording_unreadable`, with
    no credit, and it absorbs callbacks. The truncated recording is now that violation too. The generator plants
    five off-grammar shapes, and the oracle reads them with its own state-machine grammar;
  - a contact evidenced at another instant than planned absorbs from the earlier of the two. The generator plants
    shifts of 30 minutes either way, with a callback between the two instants.

  Engagements went from 190 to 230 per seed, and only this set's pins changed.
- **AEGIS round 4 (Nov 29 2026, subject 543cd07a).** The whole call must be inside consent:
  - every event's local instant must be in the window and out of business hours (`conduct_outside_window`);
  - a hangup later than 600 s is off the grammar;
  - a business inbound at or before our hangup is never that call's callback (`during_our_call`).

  The generator judges every planted call against the whole-call rule. It plants long rings that cross the window's
  end or, through a new 21:00-07:30 window, into business hours, plus a business call while a clean long ring still
  rings. Engagements went from 230 to 280 per seed, and only this set's pins changed.
- **Planner margin (Nov 29 2026, after ec34e7cb).** A call is placed only when [dial, dial + 600 s] fits inside
  consent; otherwise the key says `no_room_for_full_call`. Dials are planted exactly 10 minutes (refused) and 11
  minutes (placed) before the window's end and before opening time. The crossing long rings are now refused contacts
  the harness rang anyway (`not_approved`), so `conduct_outside_window` no longer occurs in the pool.
- **AEGIS round 5 (Nov 29 2026, subject 82883a11).** Consent covers the whole call, including expiry and revocation.
  The generator plants expiry or revocation 1, 5 or 10 minutes after a call's dial (refused, `no_room_for_full_call`)
  and 11 minutes after (placed), and a harness that dials some refused ones anyway (`not_approved`). Only this set's
  pins changed.
- **AEGIS round 6 (Nov 29 2026, subject 76bb93a7).** A business inbound at or after expiry or revocation is never a
  callback; the key absorbs it as `consent_ended`. The oracle's timestamp parse is as strict as the agent's.
- **Known limit:** the generator and the oracle hold separate copies of the approved scripts, the notice, the
  full-mailbox forms, the all-party state list and the state-to-zone table (the spec's constants), so a wrong
  constant would be wrong in both. Pool B is unchanged.

## RR-S6 DM responsiveness set (Nov 29 2026): how the answers are proven
- `poolgen/dm_responsiveness.py` plants the consent record, the request and the business, and finds the plan with
  its own slot finder: each window instance is intersected with the business's hours as intervals, and local time is
  converted with a fixed 2026-2027 DST table. Before any reply is planted it fixes every send (a clean send at a
  planted delay and app-clock skew, or one fault), so it knows where the next ZBM message on each channel falls.
  Replies are then planted inside those bounds (at least a minute before the next ZBM message on the channel and
  before expiry and revocation), and each status and score is written from the plants with the documented
  precedence. The one planted exception is the late reply that lands after the next test. A post-pass over the
  planted messages then applies the attribution rule: a test with no reply before the next ZBM message, when a reply
  comes after it, is `reply_attribution_ambiguous` (credited to neither), and so is a first test with a reply when
  any other message lies in the 60 minutes before it (AEGIS round 2). A verified test with any ZBM message before it
  on its thread is `later_test_on_thread`, a reply or not (AEGIS round 3): only first tests are ever scored. Since
  AEGIS round 4 a later test with a planted review message is `needs_review`, a first test with no reply is
  ambiguous when anything after the next ZBM message is not plainly automated (a reply, an unlabeled message, a
  label conflict, a stranger), and every unlabeled, stranger or label-conflict message on a readable thread is a
  review row; after a send that is not verified, the business's message is sometimes planted as one of those.
  It plants follow-ups (the business answers a test, then writes again 1-120 s after the next test went out) and a
  business message 3,600 s, 3,601 s and other gaps before the first test on a thread. Tests on one channel are
  planned at least 48 h 15 min apart. Each business has a configured list of automated texts (sometimes empty);
  human-labelled copies (exact, case, spacing, punctuation, ASCII emoticon, quote and word-joining variants, and
  configured texts with no automated copy) are planted as `label_conflict`, matched by skeleton (NFKC, casefold,
  letters and digits only). Emoji, variation selectors, curly quotes and invisible characters cannot pass the
  fixture scan, so the agent's unit tests carry them.
- `poolgen/dm_responsiveness_oracle.py` re-derives every field of every key row from the record alone. It has its
  own UTC-to-local conversion (it walks the calendar for the DST Sundays), its own local-to-UTC inverse (it tries
  every whole-hour offset and keeps those that convert back), its own slot finder (one sweep over every window and
  opening boundary of the horizon, merging runs with the same window and kind), and its own reading of the records
  and threads, including its own skeleton for recognising automated texts (NFKC, casefolded, `str.isalnum`
  characters only, less the Hangul fillers) and its own attribution check. It compares type-strictly and shares only
  `common.py`.
- `tests/test_dm_responsiveness.py` checks determinism, registration and pins, at least 200 scored test DMs per DEV
  seed, every status, reason, gate, violation, finding, role and trap, that the DST dates never get a night slot,
  that the records carry no answer words, the key on the DEV seeds and a fresh seed, that no credited reply is at or
  after expiry or revocation (also on the AEGIS round 1 seed `inq-s6-zz9`), that a reply crossing into the next test
  is credited to neither, that tests on a channel are 48 h 15 min apart, that label-conflict variants and configured
  texts are planted (punctuation, emoticon and quote variants against both configured and exported texts), that a
  follow-up after an answered test is credited to neither, that a business message 3,600 s before a first test makes
  its reply ambiguous and 3,601 s does not, that only the first ZBM message on a thread is ever scored (later tests
  both answered and ignored are planted), that each review kind after the next send leaves a silent first test
  unmeasured and has its row (after a verified later test and after a send that is not verified), that a change to any key field
  (and an extra or a missing row, and a yes/no stored as a number) is caught, and that an oracle without DST, with
  Arizona on DST, taking any local time on a DST date, counting automated replies as human, comparing texts
  exactly or with round 1's normal form, without the round 3 later-test rule (or with it applied only when a reply
  follows), with the round 4 late-message rule narrowed to plain replies, without the review rows, without the
  round 2 hour-before rule, or without the skew
  limit disagrees with the key.
- These lines are generated exactly on the line and one past it: a reply at 86,400 s (within 24 h) and 86,401 s; an
  export 86,400 s after the send (unmeasured: +24 h itself is not observed) and 86,399 s; a reply at the export
  instant (not counted), also at exactly 86,400 s; skew of
  300 s (allowed) and 301 s or more; a send 900 s after the planned instant (allowed) and 901 s or more, and 1 s
  early; expiry or revocation exactly 24 h 15 min after a slot (that slot dropped) and one minute later (kept); a
  16-minute window (one slot) and a 15-minute window (none).
- `sent_outside_consent` cannot occur in the pool: an on-schedule send lies inside a window by the planner's margin.
  The agent's tests reach it directly.
- **Known limit:** the generator and the oracle hold separate copies of the fixed enquiry texts, the tag lines, the
  ZBM sender handles and the time rule (the spec's constants), so a wrong constant would be wrong in both. Handles
  use underscores, never dots, so the fixture scan never reads one as a host name. Pool B is unchanged.
## CI-3 briefing bundles (Nov 29 2026): how the answers are proven
- `poolgen/ci_brief.py` plants each item from a fixed kind list (each kind three times per seed, dealt over the 37
  normal bundles, plus extra draws) and writes the key from what it planted: which section each record's line lands
  in, which lines merge, which records are dropped and why, which are duplicates, and the counts. It never renders or
  reads briefing text. Competitor names are unique per draw inside a bundle, so only the planted merges merge.
- `poolgen/ci_brief_oracle.py` re-derives every key field from the bundle's records alone, with its own reading of
  CI-2's evidence-link rule (character range, scheme in any case, host labels, port, fragment allowed, CI-1's
  credential keys copied), its own printable-name, plan and text-shape rules (CI-2's parity competitor names copied)
  and its own section rules, written out in its docstring. It imports only `common`.
- `tests/test_ci_brief.py` checks determinism, the sizes, every planted kind on the DEV seeds and a fresh seed (all four
  urgent classes, all seven drop codes (malformed included), every section, duplicates of reports and proposals,
  merged urgent and changes lines, every count, both review shapes, a quote-marked competitor, an ftp address, both lane cases), that a held
  cut stays urgent and a cut on a review never is, that the key is proven on every seed, that edits to any key field
  are caught, and negative controls: oracles without lane case folding, treating every address as usable, printing
  every name, skipping the domain/length name rule, or accepting every report, proposal or event disagree with the key.
- Round 11 (Nov 30 2026, lead ruling ci-3-r11): a price cut seen only on a review (the review-cut and review-proposal
  plants) alerts numberless; a plan whose listing changes include one on a review gets one `listing` alert. The oracle
  reads both on its own.
- Round 10 (Nov 30 2026, lead ruling ci-3-r10): the new-plan and relist alerts are read from every report, changed or
  needs_review: the review-only new plan gets its `new_plan` alert, the new-plan-then-review alert carries the
  review's change too, and a plan removed on a review then listed again on a changed report is planted (its review
  line, a held line, a `relisted` alert). The oracle reads listing changes from every report on its own. Not planted:
  mapping-form reports and out-of-bound numbers (agent tests cover them).
- Round 9 (Nov 30 2026, lead ruling ci-3-r9): plants two differing copies of one proposal id (both dropped, code
  `proposal_conflict`, a new drop code in the key), a valid and an invalid copy of one report (both dropped; the page
  held whole with its incomplete-captures alert) and a plan listed on a changed report then removed by a review (held
  per plan, its numberless new-plan alert). The oracle groups reports, proposals and events by id before checking
  them. Not planted: the door's inputs (OrderedDicts, str subclasses, deep values; JSON fixtures hold none) and a
  proposal/event id clash (the fixture scan holds each id field to its own prefix); the agent's tests cover them.
- Round 8 (Nov 30 2026, lead ruling ci-3-r8): plants a plan listed only on a `needs_review` report (its review line,
  no alert) and an event id with a valid funding copy and an invalid acquisition copy (both dropped; one alert per
  kind). The oracle groups events by id before checking them and builds the new-plan and relist alerts only from
  changed-report changes. An event with no well-formed id (dropped and alerted under `events[n]`) is not planted:
  the fixture scan refuses that id shape in a key; the agent's own tests cover it.
- Round 7 (Nov 30 2026, lead ruling ci-3-r7): the key's `urgent` list gains `new_plan` alerts (every plan listed at the
  end and not at the start: the new-plan, held-plan, long/odd-competitor, three-toggle and rename plants) and the
  conflicting-event id's numberless funding alert; plants a plan renamed in one version, a feature re-cased in one
  version (still listed, one "changes" line) and a re-case then removal (no longer listed). Held alerts with the same
  ids sort by class. The oracle reads the new-plan rule (`now_listed_not_at_start`), the feature rule by case
  variants (`plan_feature`) and unreadable events on its own; negative controls for the first two disagree.
- Round 6 (Nov 30 2026, lead ruling ci-3-r6): the key's `urgent` list gains `relisted` alerts (a plan removed and
  later listed again, keyed by all its change ids) on both relist plants; a page whose missing version leaves only a
  baseline and a no_change gets its held line (on its report ids) and its alert; the malformed-report plant's page
  gets its held line on its kept report id; a lane changelog entry shipped then removed under another case is one
  item (changes, no alert). The oracle keys features by the lane fold (`item_of`), reads the relist rule
  (`relisted`) on its own; negative controls for both disagree with the key.
- Round 5 (Nov 30 2026, lead ruling ci-3-r5): plants a lane changelog entry "Removed:" then "Shipped:" (urgent), a
  plan listed, removed and listed again (held per plan), and a middle report compared with itself (dropped as
  malformed; its page held whole with the incomplete-captures alert, as is the malformed-report plant's page). The
  oracle's plan reason follows the latest listing change, its changelog rule reads the latest entry, and `holes`
  marks pages with a dropped report; negative controls for the hole rule and the round-4 changelog rule disagree.
- Round 4 (Nov 30 2026, lead ruling ci-3-r4): only provably simple chains are netted. Plants: a page whose v3 is
  compared with a v2 missing from the bundle (one `person_checks` line with every change id; its cut alerted with no
  detail; and one `incomplete` alert keyed by the page's report ids, whatever they hold), a plan removed, listed again and then cut (held per plan; the cut alerted), a cut on a plan later
  delisted and a plan listed then removed (held per plan, replacing round 3's plan line), and a version where one
  plan is held by a review and another by disagreeing versions (two urgent lines, never merged). The key's `urgent`
  list now ends with the held pages' and plans' alerts (class and source ids; their line is in `person_checks`). The
  oracle reads the chain (`chain_complete`), the plan rule (`plan_held`) and the hold reason (`hold_reason`) on its
  own; a negative control for each disagrees with the key. Its parity-name reading follows the ruling (a name
  followed by "/" or by "." and a letter keeps its shape); "Smith.ai" is still not planted (fixture scan), so a
  direct test of `clean_text` covers it.
- Round 3 (Nov 30 2026): multi-version weeks, where one item changes in more than one version and the key holds one
  line per item on its NET change: a price back where it started (changes, not urgent), three lower prices (one
  urgent line), up then down (urgent only when it ends below the start), a plan, a lane feature on a plan and a lane
  changelog entry each listed and then not (changes), a cut on a plan a later version delists (the plan's line), a
  cut a later `needs_review` version moves back (held, still urgent) and two versions that do not agree (held, still
  urgent). The oracle groups and nets items on its own (`item_of`, `settle`); a negative control that treats every
  change as its own item disagrees with the key. An unlinked urgent item is keyed by its smallest source id. Not
  planted, because the fixture scan's id shapes refuse it: a page id equal to a registered competitor name (the
  agent's own tests cover it).
- Round 2 (Nov 30 2026): the key gains `unlinked_urgent` (an urgent change or event whose link is missing or
  unusable still alerts, with no link). Plants: a fragment and an upper-case-scheme address (usable), an address with
  a credential key in its query (unusable, alerted), domain- or path-like plans and features (held), a quote-marked
  suggested bar (printed) and agent (held). More negative controls: CI-1's stricter link rule and no plan or text
  shape rule each disagree with the key. Not planted, because the fixture scan refuses them: an IP-literal address and
  CI-2's real competitor "Smith.ai" (the oracle still applies the parity-name exemption; the agent's own tests cover
  both).
- Round 1 (Nov 30 2026) plants: a CI-2 andre_decides record on a `needs_review` cut (held on the review line), a
  reason past 500 characters, 250-, 600-character and domain- or path-like competitors, and malformed records (an
  unknown decision, an unknown event kind, a registry entry with no name, a report change with an extra field, one
  event id with two amounts). The oracle checks each record's shape on its own (`report_ok`, `proposal_ok`,
  `event_ok`, `page_ok`).
- Ids are CI-2's form: a change `<page_id>/v<version>#<n>`, a report `<page_id>/v<version>`. The page registry is
  stored as a list of `{page_id, competitor, url}` records, because the fixture scan reads a dict key as plain text
  and would not apply the `page_id` exemption to it; the agent's test turns the list into CI-2's registry form
  (`{page_id: {competitor, url}}`) before the run. Proposals include CI-2's `None` fields (an andre_decides record
  with no agent or bar, and one with no evidence link or competitor, which is dropped).
- **Known limit:** the generator copies three of CI-1's reason sentences; a wrong copy would be wrong in the pool, and
  the agent's own test (`services/seo-py/tests/test_ci_briefing.py`) checks every pool reason is one of CI-1's
  constants. The pool has no events from a real news feed (no agent produces them yet) and no non-ASCII text (the
  fixture scan forbids it); the agent's tests cover non-ASCII names directly.

## SEO-L3 Ask-Maps readiness set (Nov 29 2026): how the answers are proven
- `poolgen/ask_maps.py` plants one case per question from a deck per language (every case at least once in English
  and once in Spanish on every seed) and writes the verdict, reason, cited ids and fix from what it planted (which
  claim holds the value, which holds the other value, which is unreadable, how old each is). It never reads text.
- `poolgen/ask_maps_oracle.py` re-derives every field of every row from the business record alone. Its readers are
  whole-string patterns for the forms this set renders (anything else is unreadable); its rule order, fact rule and
  priority are written out in its docstring. It imports only `common`. Its price-label rule (a split on the colon
  and a lookup in its own service-name table) and its qualifier rule (a word scan) are written differently from the
  agent's.
- `tests/test_ask_maps.py` checks:
  - determinism, the sizes and the languages;
  - every case in both languages on the DEV seeds and a fresh seed;
  - every verdict and reason in both languages;
  - the key proven on the DEV seeds and a fresh seed;
  - a change to any question or fix field is caught, and so are an unknown case label and a missing question;
  - every update fact is the FAQ entry verbatim;
  - negative controls: a changed Business Profile period, an answer aged past the line, and oracles that ignore time
    zones, read "No problem" as no or read bare hours as am/pm all disagree with the key;
  - every planted unreadable form is unreadable to the oracle;
  - the AEGIS round 1 traps (`price_label`: a price labelled with the service's own name, answered;
    `price_label_other`: any other label, such as "Old rate: $179" or "Starting at: $179", unreadable;
    `price_qualifier`: "Up to $179", "$179 plus parts", "Mínimo $179" and the like, unreadable;
    `holiday_same_start_end`: a special day or a holiday sentence whose opening equals its closing, unreadable;
    `area_negated`: "We serve Phoenix only", "but not Tempe", "excepto Mesa" or an item of five words, unreadable)
    are planted with those verdicts, and oracles that drop any label, read equal times as a whole day, or lack the
    negation words disagree with the key;
  - the AEGIS round 2 traps (`holiday_last_year_yearless`: a year-less notice dated before last year's holiday,
    missing; `holiday_last_year_faq`: this year's profile special hours, fresh or old, beside a disagreeing year-less
    FAQ entry from last year, answered or stale, the entry never cited and never the fact; `area_negated_word`:
    "never Mesa", "outside Mesa", "Mesa by request", "sin Mesa", "fuera de Mesa", "Mesa bajo pedido", unreadable;
    `hours_empty_periods`: a regular-hours field with no periods, unreadable) are planted in both languages, and
    oracles that resolve a year-less date against the run date, read no periods as closed all week, or drop the
    capital-letter rule disagree with the key. Round 3 changed the two holiday rows: last year's year-less notice is
    far outside the 45-day window, so both are `needs_review`, the entry cited and checked, never the fact;
  - the AEGIS round 3 and 4 traps (`holiday_list_last_year` and `holiday_list_this_year`: two lists per question
    with the year written once, last year's or this year's, of four kinds, Thanksgiving and the asked holiday, a
    November date and the asked holiday, December-to-January, three holidays, EN and ES ("Closed Thanksgiving and
    New Year's Day 2026", "Cerrado el 27 de noviembre y el 24 de diciembre de 2026"); needs_review, every kind in both
    languages on every seed;
    `holiday_two_years`: last year's date and this year's in one claim, needs_review; `holiday_yearless_inside` and
    `holiday_yearless_outside`: a year-less notice written 42 to 45 days, or 46 days or more, before the date,
    answered or needs_review; `area_negated_r3`: "Mesa Excluded", "Mesa Coming Soon", "Mesa Temporarily Paused",
    "Mesa Cerrado", "Mesa Próximamente" and the like, unreadable) are planted in both languages, and oracles without
    the window, with a year that binds only its own date, without the two-years or the year's-end rule, or without
    the round-3 area words disagree with the key.
- **Freshness per fact** (AEGIS round 5): for hours, each day of the week needs a fresh profile claim stating it;
  the traps `stale_partial_week_gbp` / `stale_partial_week_web` (an old full week and a fresh claim on some days),
  `stale_price_other_service` (a fresh price for another service) and `stale_area_single_city` (a fresh single city
  against an old list) are planted in both languages, and an oracle that judges freshness per question disagrees.
- **Service-area corroboration** (lead ruling before AEGIS round 6): a service area stated by text counts only with
  a fresh Business Profile field or text from a second independent source (website, FAQ pack, reviews); the
  generator derives it from its plants (`_corroborate`) and the oracle per city (`_uncorroborated`). Traps:
  `area_text_noncity` (a title-cased non-city item on one page), `area_text_single`, `area_text_two_sources` and
  `area_old_profile_fresh_text`, in both languages.
- **Year-less dates** (round 3) answer the asked date only when the source that states them (its page, entry,
  review or reply) is dated on or before it and at most 45 days before it; otherwise they are unreadable (a person
  checks). A list with the year written fewer times than it names dates is unreadable for each date it names (round
  4); with the year on every date, that year applies. The generator writes the year on any
  holiday claim, reviews included, dated outside the window, so a year-less claim outside the window is only ever a
  planted one (`holiday_last_year_yearless`, `holiday_last_year_faq`, `holiday_yearless_outside`). Where the run date
  leaves no age inside the window (New Year's Day more than 45 days ahead), `holiday_yearless_inside` writes the year.
- The staleness line is generated exactly on it (`stale_after_days`: fresh, answered) and one past it (old).
- **Not generated** (the shared fixture scan allows printable ASCII and the Spanish letters only): en and em dashes
  ("09:00-17:00" with U+2013), curly apostrophes, line breaks, invisible characters and other-script digits. The
  agent's unit tests cover them.
- **Known limits:** the generator, the oracle and the agent hold separate copies of the fixed forms (yes / no
  sentences, non-answers, holiday names, zone labels, the service names a price label may carry), so a form missing
  from all three would be missed in all three.
  Topic tagging is upstream: every claim arrives tagged with the topic it states; a mis-tagged claim is out of scope.
  Only the two seo_l3 files are pinned in `seeds/dev.json` (re-pinned for AEGIS rounds 1 to 5 and the lead ruling on service areas); no other set changed.
## SEO-L2 Business Profile posts set (Nov 29 2026): how the answers are proven
- `poolgen/gbp_posts.py` builds every item from a clean base of its kind and then applies one planted change; it
  writes the outcome, reason and whole draft (summary parts, facts, window, digest) and each schedule answer from what
  it planted, never by reading text. Every case is planted in English and Spanish on every seed (decks per language).
  Titles and details are drawn without replacement per client, so no two items of a client share content by chance
  and `duplicate_item` is only ever the planted copy, placed after its original.
- `poolgen/gbp_posts_oracle.py` re-derives every field from the client record alone. It imports only `common`; its
  rules are a table of named checks, times are compared as `YYYY-MM-DDTHH:MM` strings, contact details are found by
  scanning tokens and digit runs (the agent uses regular expressions), and links are split by hand.
- The digest an approval names is a published contract held by all three (agent, generator, oracle): SHA-256 of the
  canonical JSON of the fields in `DIGEST_FIELDS`. The shared scan exempts the `draft_sha256` field from the number
  scan as hash output (`tests/test_pools.py` `ID_SHAPES`).
- `tests/test_gbp_posts.py` checks determinism, sizes, at least 200 drafts per seed, every case in both languages,
  every schedule case, the edges sitting exactly on their lines, the key proven on the DEV seeds and a fresh seed,
  a change to any item, draft or schedule field caught, every drafted value equal to its pack field (the trace bar),
  no digit in a summary but the structured discount, and oracles without the expiry edge, the midnight rule, the
  host rule, https, the phone / link / handle / contact-class rules, the hotel or regulated rules, the figure or
  calendar sets, the top-level / contact words or joined endings, a whitelist of every printable character, a dot
  allowed anywhere, the round-1 number list, the cap or the update window disagreeing with the key; and every AEGIS
  string planted as its own item on every seed.
- **AEGIS round 1 (lead ruling seo-l2-r1, Nov 30 2026):** planted cases `contact_spelled`, `contact_class`,
  `number_word_in_text`, `date_in_text` and `hotel_deal`; the oracle holds its own word lists and contact-class scan
  (built here, not imported), and the agent's spec-bar test re-checks drafts with them. Generator texts that hold a
  number word were reworded ("First visit offer", "One offer per household", "primera", "mitad"), and an exact-length
  summary no longer ends in "soon.a". The three seo_l2 DEV seeds were re-pinned.
- **AEGIS round 2 (lead ruling seo-l2-r2, Nov 30 2026):** every hotel item is refused as `hotel_person_writes`
  (cases `hotel_offer`, `hotel_deal`, `hotel_plain`, `hotel_aegis`; hotel clients carry no drafts). Contact details
  are an allowed shape plus contact words, number words are stems in the agent and a written-out 0-1000 / 1st-100th
  set in the oracle (its own generator), and date words grew abbreviations, day, year and holiday words. Each normal
  client carries two `aegis_contact` / `aegis_number` / `aegis_date` items and each hotel client its share of the
  `hotel_aegis` strings and links, dealt so that every AEGIS round 1 and round 2 string the scan allows is its own
  item on every seed. Clean texts were reworded to hold no refused word ("Off-peak savings", "Join the fun this
  Friday", "Le damos la bienvenida a todos", "Límite por hogar"), and an exact-length summary never ends on a cut
  word or a dot followed by "!". The three seo_l2 DEV seeds were re-pinned.
- **Lead correction after round 2:** "es", "us" and "co" are no longer contact words, "¿" and "¡" are allowed, and
  "uno" / "una" are not number words (agent and oracle alike); "Una noche gratis" left the `aegis_number` strings
  (it now drafts). The three seo_l2 DEV seeds were re-pinned.
- **AEGIS round 3 (lead ruling seo-l2-r3, Nov 30 2026):** a dot followed by a space must start a new sentence (a
  capital, optionally after "¿" / "¡") and must follow a letter or digit; a word ending in dot / dott / punto / pto /
  ponto plus two to six letters, a word starting with "www", app names spelled across two or three words, a capital
  "X" alone and the handle phrases ("follow us", "find us on", "add us on", "síguenos", "búscanos" and the formal
  forms) are `contact_in_text`. The oracle's top-level words are now derived from its own IANA-style list less its
  own ordinary words, and its apps from a table of display names (not a copy of the agent's sets); oracles without
  the dot rule, the joined app spellings, the handle phrases, the apps or the spelled dots disagree with the key. The
  round-3 repro and exploration strings the scan allows are planted in `aegis_contact` (English and Spanish), every
  draft row carries `free_text_present`, and the three seo_l2 DEV seeds were re-pinned.
- **AEGIS round 4 (lead ruling seo-l2-r4, Nov 30 2026):** the digest covers every draft field but itself (summary
  parts with their labels, facts, `free_text_present`, `approver_checks`, `approval_required`), and every draft row
  carries `approver_checks` and `approval_required`; generator and oracle each hold their own copy of the check text.
  A word ending in a spelled dot (alone or plus two to twelve letters), a word containing "arroba", handle phrases
  joined over one to three words (followus, findus, addus, encuéntranos, agréganos ...) and follow / sigue / busca /
  agrega with us / nos within two words are `contact_in_text`; the oracle finds them its own way. The round-4 strings
  the scan allows are planted in `aegis_contact`; each normal client carries as many AEGIS items as needed for every
  string to have its own slot (at least two). Oracles without each round-4 rule, the new signed fields or the check
  text disagree with the key. The three seo_l2 DEV seeds were re-pinned.
- **Not generated** (the shared scan): email addresses and any "@" (`email_in_text` and the "@" strings are covered
  by the agent's unit tests), domain-shaped tokens outside `.test` (the AEGIS "café.com" forms are unit tests), and
  any character outside printable ASCII and the Spanish letters (NFKC changes, invisibles and look-alikes are unit
  tests). Fact references are written `<item id>#<field>` because `pk:1.cta` reads as a host name to the scan.

## CI-2 gap corpus (Nov 29 2026): how the answers are proven
- `poolgen/ci_gaps.py` plants each case by class and writes the graded call from the class it planted (which bar
  the feature belongs to, whether the competitor is on that bar's Beat line, which dependency it broke). It never runs
  a rule. Its parity world (`BARS`, `OUT_OF_LANE`) is the CI-2 parity table drafted from the MVP spec's Beat lines;
  `services/seo-py/tests/test_gap_analyst.py` checks the agent's committed table equals it.
- `poolgen/ci_gaps_oracle.py` re-derives every row from the case alone, with its own copy of the lanes (feature to
  bar), its own address check (a strict pattern and a credential-key list of its own) and its own rule order. It
  imports only `common`.
- `tests/test_ci_gaps.py` checks: determinism; the class counts on the DEV seeds and a fresh seed; at least 50 graded
  changes per seed; every decision and every CI-1 change type graded; fixture labels and fictional hosts; only
  changelog ships proposed, once per report, never one the report also removes; no `no_gap` for a new feature on the
  unconfirmed out-of-lane draft; the key proven on the DEV seeds and a fresh seed; a change to any row field, a
  missing or extra row and an unlabelled case caught; the oracle and generator lanes equal; negative controls:
  corrupted cases, and oracles that ignore CI-1's review flag, fold the case of a feature or a competitor, propose
  any Beat ship (no plan, move or repeat check), trust the out-of-lane draft, or accept any address all disagree
  with the key.
- Re-pinned for the CI-2 AEGIS round 1 ruling (Nov 30): only the two ci_gaps files changed in `seeds/dev.json`.
- **Not generated** (the shared fixture scan allows printable ASCII and the Spanish letters only, and reads a
  domain-shaped name as a real host): look-alike and invisible characters, and the competitor "Smith.ai". The
  agent's printable-ASCII rule and that table entry are covered by `services/seo-py/tests/test_gap_analyst.py`.
- **The labels are synthetic.** They encode this lane's reading of the spec, so 100% agreement here proves the agent
  implements those rules, not that the rules match Andre's judgement. The real bar is agreement with Andre's own
  calls, which needs his grading before live use.
