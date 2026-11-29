# ADR 0017 — Search & Answer Intelligence (2): SEO / AEO / GEO / LLMO, Wave 1

Status: accepted for build, Oct 9 2026, from the founder-approved merged spec of Oct 6 2026
(`claude/seo-department-merged-spec-2026-10-06.md` in the ZBM/ZBC Backend project). Built on branch
`seo-dept-02-wave1`. **Not in force.** Wave 1 only; eight open flags carry the defaults below, each **pending a
founder decision**.

## Context

The spec defines sixteen single-task agents (Marcus, Delia, Priya, Theo, Naomi, Zara, Callum, Idris, Selene, Roman,
Vesper, Adaeze, Julian, Sable, Osei, Farrah), a canonical loop (observe → verify → diagnose → prioritize → plan →
authorize → execute → recrawl/requery → measure → calibrate → learn), ten capability areas P1–P10, seven shared
primitives, a propagation spine anchored on one canonical entity record, reliability rules for AI answers, an outcome
envelope with evidence classes and decision states, a security model with kill switches, and the build waves. This ADR
records what Wave 1 builds: the read core, machine readability, AI-visibility probes and minimal proof, proven on ZBM's
own properties, then sold as an audit.

## Decisions

1. **One service, `services/seo-py`** (Python; FastAPI, pydantic strict; the locked stack). Ledger department `seo`,
   event ids `seo-<abbr>-<40 hex>`, port 8500, env prefix `SEO_`, `X-SEO-Caller-Token`. The record-first plumbing
   (`store.py` with `DataDirLock`, `close()`, short-write cut-back; `_commit`, integrity, roll-forward, R6-M1
   `GET /seo/v1/audit/evidence`), the API limits, the founder gate, `graceful_close.py` and `launch_guard.py` are
   bizdev-py's (ADR 0016), copied, not reinvented.
2. **Fail closed everywhere.** No ledger → no write. Integrity unverified → no write. A port that is not connected
   answers `NOT_CONNECTED`; it never returns invented data, and selecting one by environment refuses start.
3. **Callers** (`config.KNOWN_CALLERS`): `dashboard` (Andre's console; never Andre by itself), `seo_agent` (the
   agent runtime), `scheduler`, `hub` (a client's read-only view, always with a tenant token), `finance_31` (audit
   status for invoices it issued; no report body), `compliance_38` (evidence, export, integrity).
4. **Outcome envelope** (`envelope.py`), returned by every agent: `outcome` (OK, PARTIAL, NOT_CONNECTED, BLOCKED,
   FAILED, KILLED, QUARANTINED, INSUFFICIENT_EVIDENCE) separate from `findings`; `facts` (what was measured) separate
   from both; `methodology`, `limitations`, `not_connected`. An agent that observed nothing reports no findings.
5. **Evidence classes.** Data: measured, estimated, modeled, inferred, unknown. Effect: observed, attributed,
   incremental, causally supported, financially verified. Every Wave-1 finding's `effect_class` is null: no effect is
   claimed ("credit is not causation").
6. **Decision states:** ACT, TEST, WATCH, DEFER, STOP, DO_NOT_BUILD, DO_NOT_PUBLISH, DO_NOT_SPEND,
   INSUFFICIENT_EVIDENCE. A choice that may be a policy (blocking an AI crawler) is WATCH, never a defect.
7. **Tenants.** `own` (ZBM's properties; the `zbm` tenant is seeded) or `client`. Andre registers each tenant's
   domains; an audit of any other domain is refused `DOMAIN_NOT_AUTHORIZED`. A domain (with its `www.` twin)
   belongs to one tenant only: registering it, or any subdomain or parent of it, to a second tenant is refused
   `DOMAIN_TAKEN`, so a client's site can never be audited free through the own-properties tenant (AEGIS 00cc66b
   M2, 4434eeb N1). Every object names one tenant; a
   tenant-scoped reader asking for another tenant's object gets the same 404 as for a missing one.
8. **Kill switches**, each with its own reason code and test: `global`, `write`, `tenant:<id>`,
   `capability:<fetch|render|ai_probe|audit|entity_write|prompt_sets>`, `provider:<web|openai|anthropic|google|
   perplexity>`. The dashboard or Compliance may engage; only Andre releases. An engage the ledger cannot record takes
   effect at once in memory and is shown as unrecorded. Environment switches (`SEO_KILL_GLOBAL`,
   `SEO_KILLED_CAPABILITIES`, `SEO_KILLED_PROVIDERS`) cannot be released at runtime. A run checks the live switches
   — global, its tenant, `capability:audit`, `write`, and the step's own capability and provider — between steps and
   before every socket operation, so a switch engaged mid-run stops it. If `capability:audit`, `write` or the
   tenant's switch is engaged when the run ends, the completion record is refused: the audit is recorded
   `interrupted` with the switch's reason code (a terminal bookkeeping record, not new work) and the report is
   discarded (AEGIS 00cc66b M3).
9. **Crawled content is data, never an instruction.** Page and answer text is kept only as bounded extracts marked
   `untrusted`; nothing in it can change a decision, a state, a switch or the entity record (tested with injected
   instructions in titles, JSON-LD, llms.txt and provider answers).
10. **Propagation spine, read side.** The canonical entity record holds each field with source, provenance,
    authority, freshness (stale after 180 days unconfirmed) and history. The first record is Andre's own NAP exactly as
    stated: Z Best Media, 5318 East 2nd Street, Long Beach, CA; (562) 248-6617 — nothing he did not state is added.
    The on-site check compares a site's Organization / LocalBusiness JSON-LD and visible phone number with it; the
    record is the authority and is never written from a page.
11. **Primitives.** fetch: http/https only, ports 80 and 443 only (`REFUSED_PORT`); DNS resolved once per hop and
    every address checked (loopback, private, link-local incl. 169.254.169.254, CGNAT, multicast, reserved,
    site-local fec0::/10, the 6to4 relay 192.88.99.0/24, IPv4-mapped / 6to4 / NAT64); the connection made to the
    checked IP with Host and SNI carrying the name (no DNS rebinding); redirects by hand with a cap; the body read
    raw and decoded here incrementally (zlib `max_length` per step against the remaining budget), at most one content
    coding (gzip or deflate; every member of a multi-member gzip body decoded within the same budget, trailing
    non-gzip bytes a `PROTOCOL_ERROR`; stacked or other codings `UNSUPPORTED_ENCODING`; a MemoryError is `RESOURCE_LIMIT`,
    never an exception); one hard overall deadline over connect, TLS, headers and body for every hop, enforced on
    every socket operation by a network backend that also checks the kill switches; robots.txt (RFC 9309) honoured
    for the `ZBM-SEO-Audit` token; always identified. The browser-identity fetch used by access-diff is made only
    where robots.txt allows this service's own crawler, and honours robots.txt for that crawler (AEGIS 00cc66b H1,
    M1, L1-L3). render: a separate port with explicit states (`RAW_OK_RENDER_NOT_CONNECTED`,
    `RAW_OK_RENDER_FAILED`, `JS_DEPENDENT`, …). parse: tolerant stdlib HTML extract plus JSON-LD validation against a
    versioned rule table. diff, access-diff (`BOT_DIFFERENTIAL`), link-diff, change-detect (a failed fetch is
    `TOOL_FAILURE`, never a change).
12. **Ports** (`ports.py`): fetch (connected); render; answer engines openai / anthropic / google / perplexity;
    prompt volume; first-party search_console / bing_webmaster / server_logs / analytics / crm; zero_day;
    orca_publish; clientfix. All but fetch are NOT_CONNECTED in Wave 1. (Search Console: built Oct 24 2026 and
    NOT_CONNECTED until a service-account key is configured; section "Search Console". Wave 4: the Perplexity
    engine has a real adapter, connected only with a key; see W4.)
13. **The audit product.** `POST /seo/v1/tenants/{tid}/audits` runs Selene, Delia, Roman, the entity check, Callum
    and Naomi and stores the report record-first (`audit_requested`; `audit_approved_by_andre` when given;
    `audit_report_recorded` with the report's SHA-256). Own properties need no payment and refuse an invoice id; a
    client audit needs a Finance (31) invoice id as an input (`fin-inv-…`, never looked up) and Andre's approval. A
    run lost to a ledger failure or a dead process is recorded `interrupted` by a job, never completed.
14. **Bot families** are versioned data (`agents/bots.py`) with a source note and an explicit "not complete".
15. **Osei-lite:** malformed inputs (XML with DOCTYPE / ENTITY, malformed XML, oversized bodies, invalid JSON-LD,
    malformed provider answers) are quarantined with reason, size and SHA-256, never parsed further; every observation
    carries an `observed_at` and a refresh-due time from the refresh tiers.
16. **AI-answer reliability** (probe framework): N samples per prompt (at least 3), refusals and errors counted and
    excluded from rates, 95% Wilson intervals and variance, prompt sets versioned and hashed, model versions recorded
    and mixed versions flagged; Callum classes Strength / Opportunity / Mentioned-Not-Cited (plus Absent and
    Insufficient evidence). No single visibility score; Roman's per-engine checklists are labelled heuristic and
    uncalibrated and never combined.
17. **Pricing** (locked by Andre) is a config table only: managed $2,000 / $4,500 / $7,500 per month, above that
    "Contact us"; self-serve $29–500 only after the dashboard launches. Nothing here charges, quotes or invoices.
18. **Log retention.** Raw page bodies and provider answers are never persisted; the log holds ids, codes, hashes,
    the tenants' registered domains and bounded report extracts. The log is append-only and hash-chained, so a
    time-based purge is not possible without a new log epoch (see limitations).

## Founder-pending defaults (the eight open flags)

| # | Flag | Default built | Status |
|---|---|---|---|
| 1 | Perplexity in AI monitoring targets | **Included** (an engine port and a kill switch like the others) | decided: Andre chose Perplexity (go-live plan); adapter built in Wave 4 (W4) |
| 2 | Marcus | Authority intelligence on bought / open data, not an Ahrefs-scale crawler; **not in Wave 1** | founder decision pending |
| 3 | Julian | Bound to hand-off rules; publishing via Dept 28 / Creative; **not in Wave 1** | founder decision pending |
| 4 | Tenant isolation | The existing record-first log + ledger pattern with cross-tenant negative tests; **no Postgres** | founder decision pending |
| 5 | Zero-Day / ORCA Publish | **Ports, NOT_CONNECTED** | founder decision pending |
| 6 | Non-reverting listings | Needs Legal wording; **not in Wave 1** | founder decision pending |
| 7 | Market-superiority claims | **None anywhere** (code, reports, docs) | founder decision pending |
| 8 | GBP API application | **Wave 0, Andre's job** (with Apple Business Connect and Bing Places); no code | founder decision pending |

## What Wave 1 does

Selene (crawlability), Delia (sitemaps, llms.txt), Roman (content structure, heuristic per-engine checklists), the
probe framework for Naomi and Callum, Osei-lite, the canonical entity record with the on-site consistency check, the
audit product, tenants, kill switches, the evidence view.

## What Wave 1 does NOT do

No rendering; no answer-engine, prompt-volume or first-party adapters (so no AI answer is ever fetched in production,
and nothing is paired with traffic, conversions or revenue — the Goodhart pairing waits for first-party data); no
Marcus, Priya, Theo, Zara, Idris, Vesper, Adaeze, Julian, Sable or Farrah; no listing writes (GBP, Apple Business
Connect, Bing Places); no fix execution (Department 28 clientfix); no Stripe or Finance calls; no department-manager
queues, scorecards or agent lifecycle (active → watch → retrain → restricted → retired); no scheduled re-audits;
no live-run script against the real ledger binary (tests use the fake ledger with ledger-rust's contract).

## Security model

Bearer token on every route but `/health`; per-caller tokens compared by digest with no early exit; Andre only
through the dashboard with his own token; tenant tokens only with the hub caller; personal-data keys refused in any
body; request limits before any route; no-store on every answer; one process per data directory (flock) and one
service instance per claim; SSRF-safe fetch; kill switches; crawled content as data. Short-lived, scoped, revocable
credentials for providers are a requirement for whichever adapter is built first; Wave 1 holds none. (Wave 4: Perplexity
offers no scoped or short-lived key; the compensating controls are in W4-5.)

## Limitations (honest)

- Observations come from one network location at one time; a CDN, firewall or geo rule may answer others
  differently. The search-truth drift classes are partly built (change-detect separates tool failure from change);
  model drift and surface drift need the answer-engine and first-party ports.
- Bot access by verified IP range is not observable by changing the User-Agent; access-diff detects UA-based
  differences only.
- The bot family list and the structured-data rule table are this service's versioned data, not complete and not
  any engine's validator.
- llms.txt is an emerging, non-standard convention; it is reported as such and its absence is not a defect.
- Per-engine readiness is an uncalibrated heuristic checklist; it is not a visibility measurement.
- The append-only log cannot purge by age; retention is by minimisation (no bodies stored). A purge needs a new log
  epoch and an ADR.
- (Wave 1/2) The paid-audit flow took an invoice id on trust from the caller; Andre's approval was the control. Wave 3
  (W3-2) verifies it with Finance (31) by default; `SEO_INVOICE_VERIFICATION=trust` keeps the old behaviour.
- Tests run against an in-process fixture server; nothing here has been run against a real public site yet.
- The hard fetch deadline relies on installing a network backend into httpx's connection pool (no public httpx
  parameter exists in 0.28); if a future httpx moves it, the fetcher refuses to run rather than fetch without it.
- Brotli and zstd responses are refused (`UNSUPPORTED_ENCODING`) rather than decoded; the crawler never advertises
  them, but a misconfigured server sending them anyway cannot be read.

## Wave 2 (decision-free parts; built Oct 10 2026 on `seo-dept-02-wave1`)

W2-1. **Crawler access from first-party logs** (P2, Selene's `log_access` task; `agents/logs.py`, `svc_logs.py`).
   A client (hub with its tenant token) or the console uploads an access log for one of the tenant's registered
   domains in base64 chunks that end on a line boundary (Common, Combined or JSON lines; ≤ 90,000 bytes a chunk,
   `SEO_LOG_MAX_BYTES` an ingest). Each chunk is parsed in memory and only its aggregate delta is committed
   record-first, idempotent by request id and sequence. Lines over 8 KiB, invalid UTF-8, malformed lines, bad IPs and
   bad statuses are quarantined and counted. Requests are attributed to bot families by User-Agent token (versioned
   bot list, now `2026-10-10.1` with DNS suffixes). **A User-Agent is a claim:** a hit is `verified` or `spoofed`
   only through the bot-verification port (reverse DNS plus forward-confirm against the operator's documented host
   names: Googlebot, Bingbot, Applebot), which is NOT_CONNECTED unless `SEO_BOT_VERIFY_DNS=1`; everything else stays
   `claimed`. IP-range verification (how OpenAI, Anthropic, Perplexity and Common Crawl identify their crawlers) is a
   NOT_CONNECTED port. The report: per-family volume, status mix, distinct client IPs, verified / spoofed / claimed,
   robots-disallowed hits (today's robots.txt, fetched through the guarded fetcher), and important URLs (the latest
   audit's sitemap sample of that domain) that no search crawler requested — missing, never invented, when there is
   no audit.
W2-2. **Log retention rule** (amended for AEGIS 1472041 H1). Nothing identifying is retained, so the append-only log
   holds nothing that would need shredding: raw lines, raw URL paths, query strings, IPs, IP hashes and User-Agent
   strings never reach the log, the ledger, a report or an error. A path is reduced to a TEMPLATE before anything is
   counted (`agents/logs.template_path`: decoded once; e-mail addresses, UUIDs, numeric ids, long hex / base64 /
   token-like segments and letter-digit mixes replaced by `{email}`, `{uuid}`, `{id}`, `{token}`). Exact paths are
   compared only in memory: against robots.txt and the public sitemap sample, both fixed when the ingest is created
   (counts and sample indices are kept). Distinct client IPs are a HyperLogLog estimate (256 registers of keyed hashes
   under `SEO_LOG_HASH_KEY_FILE`; no hash is kept). An ingest older than `SEO_LOG_RETENTION_DAYS` (default 90) is
   served as totals only (`expired`); from then on only its counts stay in memory — report, templates, sketches,
   robots.txt and sitemap sample are evicted, and replay at start-up compacts expired ingests as it goes instead of
   rebuilding them (AEGIS 4c0a805 T4). Templating (AEGIS 4c0a805 T1) first NFKC-normalises and folds confusable
   at-signs, recognises e-mails in any spelling (`@`, fullwidth / small at-signs, `(at)`, `[at]`, ` at … dot`,
   `%40` after one decode), turns any segment with 7+ digits in total — phone numbers, SSNs, card numbers, whatever
   separates the digits — and short numeric segments that together hold 7+ digits into `{number}`, and replaces the
   stem of any file name with a non-code extension (`{file}.pdf`). Crypto-shredding was not built: with no identifying data retained there is
   nothing to shred, and a homemade cipher on the standard library was judged worse than not storing the data.
   **Bounds** (H2): `SEO_LOG_MAX_OPEN_INGESTS` open ingests per tenant, `SEO_LOG_MAX_INGESTS` ingests and
   `SEO_LOG_TENANT_BYTES` bytes per tenant within a retention period, `SEO_LOG_MAX_BYTES` per ingest; per-ingest state
   is fixed-size (at most 500 templates per family, 256 registers); a finished ingest's robots.txt leaves memory.
   **DNS verifier bounds** (M1): non-globally-routable addresses are never looked up; one shared pool of four workers
   for the process, a lookup submitted only when a worker is free (never queued behind a hung resolver), and a
   process-lifetime lookup cap.
W2-3. **Search-truth drift** (`agents/drift.py`, Osei). Two completed audits of the same tenant and target are
   compared finding by finding; every change gets exactly one class by the first rule whose evidence holds:
   R1 TOOL_FAILURE, R2 MEASUREMENT_ERROR (the ruler moved — bot list, rule table, entity record version, or the prompt
   set — and the thing measured did not), R3 UNKNOWN (the ruler AND the thing changed: a confound, never REAL_CHANGE),
   R4 MODEL_DRIFT, R5 SAMPLING_NOISE, R6 SURFACE_DRIFT, R7 REAL_CHANGE, R8 UNKNOWN (rules version `2026-10-10.2`,
   amended for AEGIS 1472041 M4; the evidence of each rule is in the module docstring). Reports
   now carry per-page content fingerprints, rule versions and the robots.txt hash so the rules have evidence.
W2-4. **Scheduled re-audits.** One audit per schedule per slot, the audit id derived from (schedule, slot): duplicate,
   replayed and post-restart ticks are no-ops and a slot is never run twice; missed slots are not back-filled; each
   schedule's due slot is computed when its turn in the tick comes, after the earlier audits finished (L2). A paying
   client's schedule needs Andre and a Finance (31) invoice id at creation (one invoice id per schedule — see the
   pending default below); resuming a paused client schedule is Andre's. Budget: `SEO_SCHEDULE_BUDGET_RUNS` per tenant
   per `SEO_SCHEDULE_PERIOD_DAYS` window (over-budget slots recorded `BUDGET_EXHAUSTED`). Kill switches leave a due
   slot for the next tick; a switch engaged mid-run interrupts the run. Consecutive completed runs get a recorded drift
   report.
W2-5. **Department manager** (`svc_manager.py`). Work queues per agent (audits running, schedule slots due, open
   log ingests), scorecards computed only from recorded runs (runs, outcomes, findings produced, findings confirmed
   and overturned from recorded drift reports, NOT_CONNECTED and failure rates; null over zero runs), and the
   lifecycle active → watch → retrain → restricted → retired. Moves into or out of `restricted`, and into `retired`
   (terminal), are Andre's alone; each move is recorded with its reason code and the scorecard's SHA-256. A
   restricted or retired agent is refused by the run guard everywhere (AEGIS 1472041 M2/M3): in an audit its outcome
   is `RESTRICTED` with no findings (Osei's data-hygiene step included: the report's `data_hygiene` is then null, while
   the parsers' own fail-closed quarantine still applies); a restricted Selene refuses log ingest creation, chunk
   uploads and parsing, and log reports (403 `AGENT_RESTRICTED`); a restricted Osei refuses drift views and records
   no drift. Scorecards count only recorded agent envelopes; drift reports are counted separately, never as runs.
   An agent move replays before any state check (L1). Restricting is allowed under the write switch.
W2-6. New capability switches `logs` and `schedules`; the run guard of a log ingest checks `logs`, of an audit
   `audit`.

Founder-pending defaults added by Wave 2: (9) a paying client's schedule carries ONE invoice id (the managed-tier
subscription invoice) for all its runs, bounded by the budget cap — per-run invoicing is a founder decision;
(10) the scheduler does not back-fill missed slots; (11) the drift rules (R1–R7) are this service's, versioned, and
not calibrated against any engine.

Wave 2 limitations: the log covers only what the client uploads; a User-Agent claim from a family without DNS
verification can never be confirmed until the IP-range port is built; budget and verification caches reset with the
process (a restarted ingest re-verifies up to its budget); a scheduled slot whose run was interrupted is consumed,
not retried; SURFACE_DRIFT says only that the intervals separated with the same prompts and models, never why; the
department manager's "confirmed" means "persisted in the next run", not "verified by a person".

## Wave 3 (decision-free parts; built Oct 10 2026 on `seo-dept-02-wave1`)

W3-1. **Live run against the real ledger** (`services/seo-py/devtools/live_run.py`, CI job `live-run (seo-py, 3.12 /
   3.13)`). ledger-rust's release binary and `cd src && python3 -m api` as separate processes over real HTTP, durable
   data directory, production mode: NOT_BUILT and missing-key settings refuse start; start-up integrity against the
   real ledger and the seed; a second process on the data directory refuses; tenant, domain, hub-scope, invoice and
   Andre rules over the wire; a kill switch engaged by Compliance (38) holds across a restart until Andre releases
   it; audit reports recorded first with their SHA-256 on the ledger; one scheduled run per slot; the department
   scorecard; the evidence view committed-exactly-once; a truncated log detected; nothing identifying in the clear on
   the ledger; `GET /ledger/verify` valid. **Limitation:** the live run never crawls. CI has no site to crawl and a
   live run must not depend on the internet, so the web provider switch is engaged before the first audit and every
   fetch stops at the guard (which runs before name resolution). The crawler, SSRF guard and parsers are proven only
   against the in-process fixture server and the war room (W3-3), never against a real public site.

W3-2. **Finance (31) invoice verification** (`src/finance_client.py`, `src/svc_invoices.py`). Behind
   `SEO_INVOICE_VERIFICATION`, default `finance` (the safe option); `trust` is the Wave 1/2 behaviour and is shown in
   `/status`. The client calls finance-py's narrow `GET /fin/v1/invoices/{id}/status` (service bearer token + this
   service's own caller token, `X-FIN-Caller-Token`; finance-py gained the caller name `seo_02`, which since AEGIS SEO
   Wave 3 M2 reaches that one route and nothing else; W3-5). Per-attempt timeout
   (`SEO_FINANCE_TIMEOUT_SECONDS`), one overall deadline, at most three attempts and only for connect errors,
   timeouts, 429 and 5xx; no redirects; a 64 KiB body cap; identity encoding only; anything malformed, an answer
   about another invoice, or a 404 that is not Finance's "no such invoice" is UNVERIFIABLE, never "paid". Only the
   facts the verdict needs are kept (id, status, entity, client id, kind, currency, refunded / charged back, paid
   time); amounts, lines and template variables are dropped and never reach the log or the ledger. Andre binds each
   client tenant to its Finance client id (`POST /tenants/{tid}/finance-client`). A client's audit or schedule then
   proceeds only when Finance confirms the invoice is Z Best Media's, this client's, USD, `paid`, with nothing
   refunded or charged back, and the invoice has not paid for another run. The domain, invoice-required and Andre
   checks come first, so nobody but Andre can make this service look an invoice up. DEFINITIVE answers (not found,
   another entity or client, unsupported currency, not paid, refunded) are refused 409 and cannot be overridden;
   UNVERIFIABLE ones (`FINANCE_NOT_CONFIGURED`, `FINANCE_UNAVAILABLE`, `FINANCE_AUTH_REFUSED`,
   `FINANCE_RESPONSE_INVALID`) are refused 503 with `override_allowed: true`, and Andre may override them on the same
   request (which already carries his verified approval) by naming `invoice_override` from a closed set
   (`ANDRE_CONFIRMED_PAYMENT`, `FINANCE_OUTAGE`). A verified invoice is recorded as `invoice_verified`, an override as
   `invoice_verification_overridden_by_andre`, both in the same record-first commit as the request; a refused attempt
   records nothing. Finance is asked outside the service lock and every state rule (idempotency, kill switches,
   reuse) is checked again after the answer. A schedule's invoice is verified when it is created and again before
   every slot: a definitive refusal skips the slot with Finance's reason (recorded); an unverifiable answer leaves the
   slot for the next tick (never overridden at a tick: Andre is not there). Tests: `tests/test_invoice_verification.py`
   (Finance down, timeouts, 5xx, malformed, oversized, encoded, redirected, another invoice's body, wrong tokens,
   wrong tenant, wrong entity, unpaid, refunded, charged back, replay, a concurrent replay during the Finance call, a
   kill switch engaged during it, restart); finance-py's `tests/test_seo_invoice_contract.py` runs this client against
   Finance's real app through an invoice's whole life (draft → issued → paid); the live run (W3-1) runs it against the
   real Finance process.

W3-3. **War room** (ADR 0018; `devtools/warroom/drivers/seo_py.py`, `scenarios/seo-py.json`, CI job `warroom`). The
   war room merged in from `wire-bugfix-wave-2026-10-07` (ebc8403) now gates this department too. The driver wires the
   service's REAL fetcher (production address policy, ports, redirect handling, decoding, deadline) to a fake
   internet inside the sealed worker: a fake DNS (public names; names answering private, mixed, IPv4-mapped, NAT64
   and CGNAT addresses; a rebinding name whose second answer is loopback; the numeric spellings `inet_aton` accepts)
   and an in-process web server that records every request; an internal address that is ever reached answers a
   secret marker. Fifteen scenarios: SSRF targets through redirects, canonical links and robots / sitemap / llms.txt
   (the suite's pinned targets plus names and spellings), odd ports / schemes / credentials, compression bombs and
   odd codings, trickled bodies, giant and malformed files, XML entity quarantine, crawled prompt injection,
   identifiers and hostile content in uploaded logs (leaks judged with the suite's own PII needles through the shared
   lookalike fold, independent of the templater), cross-tenant access by a hub token (a 404 must be byte-identical to
   a missing object's), personal-data keys, kill switches before / during / against crawling, and paid runs against
   a hostile Finance (31). Every invariant is MUST. Seeds 1-3 found three MUST failures, each an audit answering 500
   and left `running` because of what a hostile site served — WR-F008 (a redirect Location httpx cannot parse raised
   `httpx.InvalidURL` out of the fetcher), WR-F009 (an unreadable canonical became `None` and was dereferenced),
   WR-F010 (an invalid IPv6 URL in robots.txt or a sitemap index raised in Delia) — promoted to the replay library
   (`replay/seo-py.json`, R0001-R0015), filed in `findings.md` and fixed: the fetcher refuses such targets
   (REFUSED_URL), the parser counts an unreadable canonical (`CANONICAL_INVALID` finding), the agents read crawled
   URLs through `agents.split_url` / `host_of`, and a run that raises anyway is closed `interrupted` with reason
   `RUN_FAILED` at once (no 500, nothing left running). The war room also showed identifiers disguised with invisible
   characters or letter lookalikes surviving log templating (scored SHOULD then); fixed as well: invisible characters
   are removed before the one decode, and each path segment is judged on the repo's shared lookalike fold (seo-py now
   carries the byte-identical `src/lookalikes.py`, hygiene rule L4), while a segment that is kept is kept as written
   (a real Cyrillic path is not rewritten). Over-minimisation, stated: a non-Latin segment whose fold is 20+ letters
   is now `{token}`.

W3-4. **Not built in Wave 3, and why** (the rest of the unlock list):
   - Department 28 clientfix hand-off: the only Department 28 service in the repository (`services/delivery-py`,
     ADR 0011) is the AEGIS fix engine for this repository's own code; it has no intake for fixes on a client's
     site, so a port would invent its contract. Needs Department 28's design and a founder decision.
   - Console pages: `apps/dashboard-ts` is one page for Revenue Recovery findings; no department has console pages
     and there is no pattern to follow. The evidence views exist on the API (`/audit/evidence`, `/department`,
     `/status`).
   - Answer-engine adapters, Search Console, Bing Webmaster: need provider credentials (and the scoped, short-lived
     credential design the security model requires).
   - A renderer, a prompt-volume source, listing writes (GBP, Apple Business Connect, Bing Places): founder decisions
     pending (which renderer and where it runs; which data source; Legal wording for non-reverting listings, flag 6).
   - Marcus and Julian (flags 2 and 3) and the spec's remaining agents: founder decisions or data sources pending.
   - Andre's approvals through Cybersecurity (22) passkeys: no service has adopted security-py's approval API yet;
     a cross-department change, not this department's alone.

W3-5. **AEGIS SEO Wave 3 review (f9f750d), findings closed.**
   - M1: the Finance lookup's overall deadline now holds within one attempt: the production transport routes every
     socket operation (connect, TLS, read, write) through a deadline backend bounded by the time left, and the body
     loop stops at the deadline (FINANCE_UNAVAILABLE). AEGIS's drip probe (1 byte / 0.4 s, `timeout_s=1`,
     `attempts=1`) now ends at the 1 s deadline. Tested on an injected monotonic clock.
   - M2: finance-py gives `seo_02` exactly one route, the new narrow `GET /fin/v1/invoices/{id}/status` (no amounts,
     lines, descriptions, template variables or legal references; refund and chargeback as flags); a middleware
     refuses `seo_02` everywhere else before any route runs, and `caller()` with no names no longer admits it. The
     client reads only that route and refuses an answer carrying any other field. A test enumerates every finance-py
     route from the app and asserts 403 for `seo_02` on all but that one; other callers' reach is unchanged.
   - M3: an invalid canonical counts for CANONICAL_MULTIPLE (one valid plus one invalid is two), and
     CANONICAL_INVALID is reported whenever any canonical is invalid.
   - L1: after the Finance call the tenant's Finance binding must still be the one the verdict was judged against;
     otherwise the run is refused `TENANT_FINANCE_CLIENT_CHANGED` (at a tick the slot waits for the next tick).
   - L2: RUN_FAILED records the failed step (agent) and a safe location (`module:function:line` of the innermost frame
     in this service's source, plus the exception's type, never its message) in the log line and the ledger evidence.
     A scheduled slot whose run fails is consumed but counted `failed`, not `ran`.
   - L3: a redirect target httpx cannot encode or IDNA-encode (full-width host, `xn--`) is REFUSED_URL, not
     CONNECT_FAILED; nothing is connected to (requests go to checked addresses only).
   - L4: the war room's paid-run scenario is split: Finance cannot answer → MUST 503 with the override offered;
     Finance says no → MUST 409, not overridable; Finance confirms → the run completes and `invoice_verified` is on
     the ledger.

W3-6. **AEGIS SEO Wave 3, round 2 Lows (after the certified c60e1c7 and 73fe3cc).**
   - Host strictness (`primitives/fetch.py`): after IDNA a host is either an IP literal (normalised; an IPv6 zone id
     is refused) or plain LDH labels (`[a-z0-9-]`, 1-63 characters a label, no leading or trailing hyphen, at most
     253 in all); anything else is REFUSED_URL before any resolver call, so a control character
     (`127.0.0.1\x0bevil`; glibc's `inet_aton` reads `0177.0.0.1\x0b` as 127.0.0.1), a Unicode space IDNA maps to an
     ASCII space (U+3000, U+00A0, U+2003, U+205F), an underscore or an empty label never reaches getaddrinfo. A real
     IDN becomes xn-- labels and passes; characters IDNA maps to nothing (a zero-width space) give the same name,
     which then meets the address policy like any other; the legacy-numeric refusal is unchanged. Underscores are
     refused on purpose: they are not host-name characters (RFC 952, RFC 1123 section 2.1), DNS uses them for
     service labels (`_dmarc`, `_sip._tcp`) that are never a web origin, and the rare site published under one gets
     a visible REFUSED_URL rather than a fetch; revisit only if a real client needs it. While normalising literals,
     an IPv6 literal's Host header is now bracketed (`[2606:4700::1]`), as RFC 9110 requires.
   - Finance client DNS (`finance_client.py`): the Finance host is resolved INSIDE the lookup's deadline. getaddrinfo
     runs on its own daemon thread under a slot of one process-wide gate of two; the lookup waits only for the time
     left. With both slots held a lookup is refused at once (never queued), so at most two resolver threads exist,
     whatever the resolver does. A slot is taken before the thread starts and given back exactly once (a guarded
     release in the thread's `finally`, or by the caller when the thread cannot start); a forked child starts with
     every slot free. A late, failed, refused, empty or non-address answer is ConnectTimeout / ConnectError, i.e.
     FINANCE_UNAVAILABLE (fail closed). An IP literal is used without any lookup. The connection goes to the resolved
     addresses in order, each attempt bounded by the time left, and the socket layer is handed only IP literals (a
     test with a getaddrinfo that refuses every name proves no second lookup); httpcore takes Host, TLS SNI and the
     certificate hostname from the URL's origin, not from the connect address, so HTTPS is unchanged (tested: SNI
     and Host stay `finance.internal`). Chosen over requiring an IP literal in `SEO_FINANCE_URL`: it keeps service
     names and DNS-based failover usable and puts the same hard bound on every phase. Residual: a hung system
     resolver keeps its thread and slot until the C library gives up (glibc: `timeout` x `attempts` per name server,
     resolv.conf), and while both slots are held every Finance lookup is FINANCE_UNAVAILABLE; it never holds a lookup
     past its deadline. Daemon threads, so a hung lookup never delays process exit.
   - Finance `/health` for `seo_02`: allowed. `/health` needs no token at all, so refusing it to `seo_02` protected
     nothing; `seo_02` gets exactly the anonymous answer (status, service, rules version and pinning, storage mode,
     entities, reconcile mode and flag, log-fault flag, Stripe-wiring flags; no client, invoice or money data, and a
     test pins that key set). Only `GET /health` is admitted; any other method or spelling, and every other route
     but the invoice status, stays 403.

Founder-pending defaults added by Wave 3: (12) verification is ON by default, so until Finance is wired every paid run
needs Andre's override; (13) one invoice pays for one one-off audit or one schedule (with all its slots), and an
interrupted audit gives its invoice back; (14) any refund or chargeback on the invoice, partial ones included, refuses
the run; (15) Andre may override only an UNVERIFIABLE answer, never a definitive one, and never a reused invoice; (16)
no check of the invoice's amount, kind or line code against what was sold — Finance has no SEO line code and no
per-audit price is set (the locked pricing is managed tiers per month); that is a founder and Finance decision.

War room limitations: the fake web replaces the socket, so what only a socket shows — a HEADER trickled byte by byte,
TLS, a real resolver's behaviour — is proven by the suite's real-socket tests, not by the war room; the chaos is the
library's (no LLM personas, ADR 0018); each case is one short exchange on a fresh harness (no concurrency or load).

Wave 3 limitations: Invoice consumption is known only to this service
(Finance does not learn that an invoice paid for an audit), and it is not enforced in `trust` mode. A one-off audit's
verification is point-in-time: a refund after the run does not touch the recorded audit. The tenant → Finance client
binding is Andre's statement and is not cross-checked with Legal. The live run cannot reach a PAID invoice through
Finance's production entrypoint (its bank feed and Legal are fail-closed stand-ins there); the paid path is proven by
the contract test against Finance's app with its test fakes.

## Search Console (first-party truth) — go-live plan days 4-7, built Oct 24 2026 on `golive-gsc`

**Status: built and tested; NOT_CONNECTED.** No Google credential exists yet. Without
`SEO_GSC_SERVICE_ACCOUNT_FILE` the Search Console port is the old `NotConnectedSource`, every audit's
`search_performance` section answers `GSC_NOT_CONNECTED` with zero requests, and the live run proves at process level
(an audit hook on every name lookup and connect) that nothing leaves 127.0.0.1. Code: `src/gsc_client.py` (the
connector), `src/svc_gsc.py` (binding, budget, record-first read, the audit section), `src/agents/search_performance.py`
(aggregation; Osei's task), `src/agents/drift.py` (SP1-SP4).

GSC-1. **Model.** A client adds this service's Google service account (its `client_email`) as a user of the client's
own Search Console property; this service authenticates as that service account (two-legged JWT bearer flow, no
user consent screen, no refresh token) with the read-only scope and reads aggregate performance for that one property.
Nothing is ever written to Google.

GSC-2. **Google facts this build relies on**, each read on Google's pages on Oct 24 2026 (WebFetch; the Search Console
reference pages came back in a localized rendering, so the numbers and identifiers below were read from it, not
translated prose):

| Fact | Source |
|---|---|
| Token endpoint `POST https://oauth2.googleapis.com/token`, `application/x-www-form-urlencoded`, `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer`, `assertion=<JWT>` | https://developers.google.com/identity/protocols/oauth2/service-account (fetched as https://developers.google.com/accounts/docs/OAuth2ServiceAccount, which serves it) |
| JWT header `alg` RS256 and `typ` JWT required, `kid` optional (the key id); claims `iss` (service-account e-mail), `scope` (space-delimited), `aud` = the token URL, `iat`, `exp` at most one hour after `iat`; `sub` only for domain-wide delegation (not used); signature RSASSA-PKCS1-v1_5 with SHA-256, base64url | same |
| Answer: `access_token`, `token_type` Bearer, `expires_in` (3600 in Google's example), `scope`; errors as `{"error", "error_description"}` with `invalid_grant` (clock skew / exp more than 65 minutes after iat; invalid signature: key deleted, disabled or expired), `unauthorized_client`, `access_denied`, `admin_policy_enforced`, `invalid_client`, `deleted_client`, `disabled_client`, `invalid_scope`, `org_internal` | same |
| Scope `https://www.googleapis.com/auth/webmasters.readonly` accepted by both methods used (the other being `.../auth/webmasters`) | https://developers.google.com/webmaster-tools/v1/searchanalytics/query and https://developers.google.com/webmaster-tools/v1/sites/list |
| `POST https://www.googleapis.com/webmasters/v3/sites/{siteUrl}/searchAnalytics/query`; siteUrl `http://www.example.com/` (URL-prefix) or `sc-domain:example.com` (Domain property) | https://developers.google.com/webmaster-tools/v1/searchanalytics/query; also https://developers.google.com/webmaster-tools/search-console-api-original/v3/searchanalytics/query |
| Request: `startDate` / `endDate` YYYY-MM-DD in Pacific Time, inclusive, required; `dimensions` from country, device, page, query, searchAppearance, date, hour (none = one merged row; a dimension once); `type` default web; `aggregationType` auto (default), byPage, byProperty (not with page grouping or filtering; not for discover / googleNews), byNewsShowcasePanel; `rowLimit` 1-25,000, default 1,000; `startRow` zero-based, default 0, past the end = success with zero rows; `dataState` final (default) / all / hourly_all, case-insensitive | same |
| Response: `rows[]` of `keys[]` (request order), `clicks`, `impressions`, `ctr` (0-1), `position`; `responseAggregationType`; `metadata.first_incomplete_date` / `first_incomplete_hour` only with dataState all / hourly_all, in America/Los_Angeles; sorted by clicks descending (date-grouped: ascending); dates without data omitted; the API "does not guarantee every row" (top rows only) | same |
| Pagination: repeat the query raising `startRow` by the row limit until a response has 0 rows; at most 50,000 rows per day per search type; data typically available after 2-3 days; with page or query dimensions "some data may be dropped" | https://developers.google.com/webmaster-tools/v1/how-tos/all-your-data |
| `GET https://www.googleapis.com/webmasters/v3/sites` -> `{"siteEntry": [{"siteUrl", "permissionLevel"}]}`, permissionLevel siteFullUser, siteOwner, siteRestrictedUser, siteUnverifiedUser | https://developers.google.com/webmaster-tools/v1/sites/list and https://developers.google.com/webmaster-tools/v1/sites |
| Errors `{"error": {"code", "message", "errors": [{"domain", "reason", "message", ...}]}}`; 401 unauthorized / authError / expired; 403 insufficientPermissions, quotaExceeded, rateLimitExceeded, userRateLimitExceeded, accessNotConfigured (API not enabled), forbidden, accountDisabled, ...; 404 notFound; 429 rateLimitExceeded; 500 internalError; 503 backendError | https://developers.google.com/webmaster-tools/v1/errors |
| Quotas: Search Analytics 1,200 QPM per site, 1,200 QPM per user, 40,000 QPM and 30,000,000 QPD per project; short-term (10-minute) and long-term (1-day) load limits, page and query grouping the most expensive, both together the worst; exceeding any quota answers "quota exceeded" (wait 15 minutes for the short-term one) | https://developers.google.com/webmaster-tools/limits |
| CTR = clicks / impressions; position = average position of the topmost result; chart data aggregated by property, table rows by page for Pages; chart and table totals can differ | https://support.google.com/webmasters/answer/7576553 |
| Users need a Google Account; groups cannot be added; Owner / Full / Restricted; the permissions table gives Restricted users the Performance report; at most 100 non-owners per property | https://support.google.com/webmasters/answer/7687615 |
| A service account's e-mail can be added to a verified property as a **delegated owner** ("Provide your service account email as the delegated owner"); the e-mail is the key's `client_email` | https://developers.google.com/search/apis/indexing-api/v3/prereqs |

Not found on the pages read: how far back Search Analytics data goes (the oft-quoted 16 months is from secondary
sources only — UNVERIFIED; the connector asks for at most 90 days, so nothing here depends on it); a Retry-After on
quota errors (honoured when present, capped at 60 s).

GSC-3. **U1 — can a service-account e-mail be added as a USER (Full / Restricted) of a property? UNVERIFIED.** Google's
pages confirm adding a service account as a delegated OWNER (Indexing API prerequisites) and that a user must be a
Google Account, but no page read says a service account may be added as a Full or Restricted user. The connector does
not depend on the level: it reads only when sites.list shows the property at siteOwner, siteFullUser or
siteRestrictedUser (siteUnverifiedUser or absent = `GSC_PROPERTY_NOT_GRANTED`). Andre's first client onboarding
settles U1: if Search Console refuses the e-mail as a user, the fallback Google documents is a delegated owner — more
power than a read needs, so that is a founder decision (pending default 18 below), never automatic.

GSC-4. **The connector** (`gsc_client.py`, standard library + httpx + `cryptography`):
   - Key file: `SEO_GSC_SERVICE_ACCOUNT_FILE`, the *_FILE rules of `config._secret_file_bytes` (absolute path, regular
     file, no symlink, owned by the service user, mode 0600 / 0400, at most 16 KiB). The JSON must be a Google
     service-account key: `type` service_account, a `…iam.gserviceaccount.com` `client_email`, a hex
     `private_key_id`, an RSA private key of at least 2048 bits, and `token_uri` exactly Google's token URL (the
     assertion never goes anywhere else). A bad file refuses start; no error ever quotes it (the JSON parser's and
     cryptography's exceptions are replaced, `from None`). The key lives in `ServiceAccountKey` (`__slots__`, no
     `__dict__`, redacted repr, pickling and copying refused); `Settings.gsc_key` is `repr=False`. The PEM text is
     dropped after parsing (Python cannot zero a string; the key itself is held by OpenSSL through cryptography).
   - Token: a JWT signed per request of a token (`iat` = now, `exp` = now + 3600), cached as `_Secret` (redacted repr,
     never pickled) until `expires_in` minus min(300 s, half its life). A 401 from the API with a cached token drops it
     and retries once with a fresh one; a second 401 is `GSC_AUTH_REFUSED`. Token-endpoint 400 / 401 / 403 is
     `GSC_AUTH_REFUSED` with Google's `error` from the documented closed set (never `error_description`); an `error`
     that is not a string (Google documents a string) is `GSC_PROTOCOL_ERROR` `token_error_shape`.
   - Hard deadline: ONE deadline per read (`SEO_GSC_DEADLINE_SECONDS`, default 60) over the token, the site check and
     every page. Production requests go through Finance's `_DeadlineBackend` (finance_client.py; AEGIS SEO Wave 3 M1
     and round 2): the Google host is resolved on a gated daemon thread inside the deadline (this module's own gate of
     two), the connection is made to the resolved addresses, and every connect, TLS step, read and write is bounded by
     the time left; the body loop checks the deadline too. If httpx stops exposing the pool's network backend, the
     client refuses to call Google (`GSC_NOT_CONNECTED`) rather than call it unbounded. Per-attempt timeout
     `SEO_GSC_TIMEOUT_SECONDS`.
   - Allowlist: `oauth2.googleapis.com` and `www.googleapis.com` (both from the pages above), https, port 443, no
     credentials or fragment in the URL, checked before every request and again in the network backend; redirects are
     never followed (a 3xx is `GSC_PROTOCOL_ERROR`); every resolved address must be globally routable (a private,
     loopback, link-local or mapped answer is refused, never connected to); an address literal is never a Google host.
   - Retries: at most 3 attempts per request and only for connect errors, timeouts, 429, 500 / 502 / 503 / 504 and
     403 rateLimitExceeded / userRateLimitExceeded, with backoff 1 s then 3 s (Retry-After honoured up to 60 s) and
     never past the deadline. 403 quotaExceeded / dailyLimitExceeded is `GSC_RATE_LIMITED` at once (Google: wait).
     A request budget per read (`SEO_GSC_MAX_REQUESTS`, default 30, retries included) -> `GSC_BUDGET_EXHAUSTED`.
     Start-up refuses a budget below what the page caps need when every request succeeds first time — 3 + 2 ·
     min(`SEO_GSC_MAX_PAGES`, ceil(`SEO_GSC_MAX_ROWS` / `SEO_GSC_PAGE_ROWS`)), 23 at the defaults — so a large
     property ends a read `truncated`, not over budget (AEGIS gl-gsc L5); retries draw on the rest.
   - Pagination: page dims `page` and `query` are read in pages of `SEO_GSC_PAGE_ROWS` (default 5,000) from startRow 0,
     stopping at a short or empty page, at `SEO_GSC_MAX_PAGES` (10) pages or `SEO_GSC_MAX_ROWS` (50,000) rows; a cap
     that stops it after a full page sets `truncated: true`. A key repeated within or across pages (the data moved
     between requests) is `GSC_PROTOCOL_ERROR`. The date query is one page (at most window-days rows).
   - Strict parsing: documented top-level fields only; `rows` a list no longer than the rowLimit asked; each row
     `keys` (exactly one string per dimension), `clicks` and `impressions` whole, finite, 0..1e15 (a larger integer
     is refused before any float conversion) and clicks <=
     impressions, `ctr` 0..1, `position` >= 0; dates inside the window; `responseAggregationType` equal to what was
     asked; `metadata` only its two documented keys; identity encoding only (gzip refused), bodies capped (16 KiB
     token, 512 KiB sites, 8 MiB per query page, by Content-Length and on the bytes read). JSON `NaN` is refused.
   - Reason codes and the section outcome: `GSC_NOT_CONNECTED` (NOT_CONNECTED), `GSC_PROPERTY_UNBOUND` (NOT_CONNECTED:
     no binding), `GSC_KILLED` (KILLED), `GSC_AUTH_REFUSED` / `GSC_PROPERTY_NOT_GRANTED` / `GSC_BUDGET_EXHAUSTED`
     (BLOCKED), `GSC_RATE_LIMITED` / `GSC_UNAVAILABLE` / `GSC_PROTOCOL_ERROR` (FAILED); plus `GSC_PROPERTY_INVALID`
     and `GSC_PROPERTY_TAKEN` for bindings. A failed read never fails the audit (no 500; the audit completes with the
     section's outcome and reason). Every membership test on a value from Google checks that it is a string first;
     and if a malformed answer still raises something other than `GscError` (a parser gap), the section is FAILED
     `GSC_PROTOCOL_ERROR` with `error_type` in its facts and only the exception's type logged (AEGIS gl-gsc M1: a
     list `permissionLevel`, an object `error` from the token endpoint and a 400-digit metric used to end the whole
     audit `RUN_FAILED`).

GSC-5. **Tenant binding.** `POST /seo/v1/tenants/{tid}/gsc-property` (Andre's gate: dashboard caller plus his approval
token) binds a tenant to `sc-domain:<domain>` or `http(s)://<domain>/…` where the domain is one of the tenant's own
registered domains or its `www.` twin (`GSC_PROPERTY_INVALID` otherwise); `null` unbinds. A property, or one
overlapping it, belongs to one tenant (`GSC_PROPERTY_TAKEN`; registering the domain itself to a second tenant was
already `DOMAIN_TAKEN`). Recorded as `tenant_gsc_property_set` (the property's SHA-256 on the ledger). A read uses
only the binding in state — no request can name a property — and a binding whose domain the tenant no longer holds is
not read (`GSC_PROPERTY_UNBOUND`). The connector compares sites.list against that one property and never stores or
returns the list (which would show other clients' properties). The hub reaches only its own tenant's audits (the
existing scoping; tested).

GSC-6. **Data, PII, retention, evidence.** Three queries per read, all `type=web`, `dataState=final`, window
`SEO_GSC_WINDOW_DAYS` (28) ending three Pacific-Time days ago: (1) `date` aggregated byProperty — the property totals
by date and, summed, the window totals (CTR recomputed from sums, never averaged; position impression-weighted over
the dates, labelled an approximation); (2) `page` aggregated byPage — each URL reduced to a template by the log
templater (`agents.logs.template_path`: e-mails, UUIDs, numbers, ids, tokens, file names replaced) and then the slug
rule (`search_performance.slug_segment`, AEGIS gl-gsc L1): every segment that is not empty, a placeholder, one plain
word of ASCII letters or such a word with a static extension becomes `{slug}` (`/users/jane-smith/profile` ->
`/users/{slug}/profile`; hyphenated, dotted, underscored, digit-bearing and non-ASCII segments are never kept);
CamelCase segments (`JaneSmith`) are `{slug}` too; literal words are lower-cased and the trailing slash dropped, so
one page is one template; `{offsite}` for a host not the property's; a template that still holds a literal word but
was produced by fewer than 3 distinct PAGES (`TEMPLATE_MIN_URLS`; a page is `page_key`: the path decoded once,
lower-cased, without its trailing slash, host / www / scheme / port / query ignored — AEGIS gl-gsc certification:
counting URL rows let one page reported under www, http and https keep its name) is counted in `{other}`, so no kept
template describes one or two pages
(placeholder-only templates such as `/` or `/{slug}` identify nothing and are kept); at most 200 templates, the rest
(fewest clicks first) in `{other}`; reported as by-page sums that are NOT comparable with property totals; (3) `query` aggregated byProperty — each query classified into `pii_suspect`, `brand`, `question`,
`local`, `commercial`, `other` (versioned `2026-10-24.3`) and dropped. `pii_suspect` is judged first, on the shared
lookalike fold after invisible characters are removed: an e-mail in any spelling, ONE phone-like run of 7+ digits
(digits joined only by phone separators, up to five in a row: space, dot, parentheses, slash, underscore, comma, plus,
the ASCII hyphen, the Unicode hyphens and dashes U+2010..U+2015, the minus sign and the middle dot — `555 010 0199`,
`(555) 010-0199`, `+44 20 7946 0958`, `555/010/0199`, `555–010–0199`, `555 -- 010 -- 0199`; ISO dates such as
`2024-10-24` are taken out first; in a run with two or more year-like groups, 19xx / 20xx, those groups do not
count; AEGIS gl-gsc certification L4 widened the separators and added the date rule), or a word the templater would
replace (a word of digits and separators only is left to the run rule). Digits in different words are never added
up (AEGIS gl-gsc L4: `iphone 15 pro 256gb 2024`, `24/7 plumber 90210` and `covid 19 2020 2021` used to be
`pii_suspect`); a phone number with one year-like group (`555 010 2024`) is still caught, one with two is not. No query text, hash of a query, URL or per-query / per-URL row is stored — a page is
stored only as the template above, which keeps plain one-word path segments (`/pricing`, `/users`) when 3 or more
URLs share the template: dropping beats hashing, since a hash of a low-entropy name or e-mail falls to a dictionary. The query remainder (`unattributed`:
anonymised queries and rows past the caps) is reported, never spread over the classes. Evidence class OBSERVED,
first-party, data class measured, effect class null; `headline_score` is null; the section carries the Goodhart
pairing (revenue NOT_CONNECTED -> decision INSUFFICIENT_EVIDENCE) and produces no findings. Retention: the aggregates
live in the audit report (append-only log; nothing identifying, so nothing to shred, decision 18); after
`SEO_GSC_RETENTION_DAYS` (90) a report's search-performance section is served as window totals only — by the audit
view, by drift (which compares totals only) and by `GET /audit/export` (AEGIS gl-gsc L2: the export used to return
the breakdowns of expired reports).

GSC-7. **Wiring.** Audit: Osei's `search_performance` step runs after Naomi (the run guard first: a restricted Osei is
RESTRICTED); the report gets `search_performance` = {outcome, reason, read_started, section}. **The section's outcome
is not part of the audit's overall outcome** (AEGIS gl-gsc M2): `report.outcome` is the worst outcome over every
other envelope (`svc_audits.overall_outcome`, stated in `report.outcome_rule`), so OK, `provider:gsc` engaged, a spent
read budget or a Google outage leave the overall outcome exactly what it would be without Search Console; the
section keeps its own outcome and reason in its envelope and in `report.search_performance`. Record-first:
`gsc_read_started` (tenant, audit, property SHA-256, window) is committed to the ledger and the log BEFORE any request
leaves (tested: the fake Google sees the event already recorded on its first request); a read that cannot be recorded
is not made (BLOCKED with the ledger's reason); the result's SHA-256 is recorded beside the report as
`gsc_read_recorded`. Osei's drift: `drift.compare` adds `search_performance` with rules `2026-10-24.2` (AEGIS
gl-gsc L3) — SP0 NOT_CONNECTED (either run had no key, no binding, or predates the section: nothing was measured),
SP1 TOOL_FAILURE (either run tried and did not read: KILLED, BLOCKED, FAILED, RESTRICTED), SP2 MEASUREMENT_ERROR
(property, window length, data state, type or rules version moved), SP3 overlapping windows: with `o` of `d` days
shared (`windows_overlap_days`), final data for a shared day is the same in both reads, so the difference of the
totals is exactly new-only days minus old-only days — two Poisson counts over `d - o` days; under "no change" its
variance is estimated as (before + after)·(d - o)/d and the band is 2·sqrt of that (o = 0 gives the plain
2·sqrt(before + after)); with fewer than 7 fresh days (`SP_MIN_FRESH_DAYS`; a daily schedule over a 28-day window has
one) the metric is UNKNOWN, not compared, since a day or two is dominated by day-of-week effects; inside the band
SAMPLING_NOISE, SP4 outside it REAL_CHANGE (observed; no cause claimed). Real counts are over-dispersed relative to
Poisson, so REAL_CHANGE means "outside Poisson noise", not "significant"; and if Google revised a shared day the
revision shows as a difference. Drift uses only what survives retention (property, window, totals, versions), and the
API and the scheduler both compare the retained view, so one pair gets one classification whichever path asks and
whether or not the breakdowns have expired. The decision stays INSUFFICIENT_EVIDENCE whatever the class. The department scorecard
keeps Osei's main card for data hygiene and adds a `search_performance` sub-card. `/status` shows `search_console`
(state, service-account e-mail, scope, hosts, switch, caps, budget, tenants bound, requests made). Kill switch
`provider:gsc` (also `SEO_KILLED_PROVIDERS=gsc`), with global / write / tenant / `capability:audit` as for every step,
checked before the read, before every request and on every socket operation. Budget: `SEO_GSC_READS_PER_DAY` (4) per
tenant in any 24 hours counted from recorded `gsc_read_started` on the injected clock — scheduled re-audits count
too, so a schedule can never exceed it (over budget: BLOCKED `GSC_BUDGET_EXHAUSTED`, no request, the audit still
runs). At the defaults one read costs at most 30 requests, far under Google's per-site 1,200 QPM.

GSC-8. **Dependency.** `cryptography==50.0.1` added to seo-py's requirements for RS256 — the exact pin security-py
already carries (and delivery-py's frozen lock), so no new package or version enters the repository; hand-rolled RSA
on the standard library was not an option. AEGIS gl-gsc (info) suggested 50.0.2: not bumped on this branch, because seo-py alone moving
would put a second cryptography version in the repository; the bump belongs in one change that moves security-py's
pin, regenerates delivery-py's hashed `uv.lock` and reruns all three suites.

GSC-9. **The key on Railway.** *Superseded (2026-10-29): the seo image now passes `--secret-file
SEO_GSC_SERVICE_ACCOUNT_FILE` to deploy/docker/zbm-entrypoint.sh, which writes the plain (not base64) JSON key from the
Railway variable `SEO_GSC_SERVICE_ACCOUNT` to a 0600 file owned by uid 10001 and then runs seo as 10001; unset, no file
and NOT_CONNECTED. Use that (docs/deploy/railway.md, "Connecting Search Console"), not the start command below, which
would bypass the entrypoint (the step that drops seo to uid 10001 on a RAILWAY_RUN_UID=0 service).* The original text: Railway
variables are environment strings, and this service reads the key only from a
file (the *_FILE rules). Store the JSON key base64-encoded in a Railway variable (e.g. `SEO_GSC_SERVICE_ACCOUNT_B64`;
the service never reads it) and make the start command write it to a 0600 file before exec'ing the service:
`sh -c 'umask 077 && mkdir -p /tmp/seo-secrets && printf %s "$SEO_GSC_SERVICE_ACCOUNT_B64" | base64 -d > /tmp/seo-secrets/gsc.json && unset SEO_GSC_SERVICE_ACCOUNT_B64 && SEO_GSC_SERVICE_ACCOUNT_FILE=/tmp/seo-secrets/gsc.json exec python3 -m api'`
(from `services/seo-py/src`). The file is owned by the service user and 0600 (umask), so the start-up checks pass,
and the variable is gone from the service's environment. Railway's own secret-handling features were not checked in
this build; whatever it offers for sensitive variables should be used for this one.

GSC-10. **Andre's steps** (nothing here can be done for him; the connector stays NOT_CONNECTED until step 4):
   1. Google Cloud console: create a project for this (e.g. "zbm-seo-search-console").
   2. APIs & Services -> Library: enable the **Google Search Console API** for that project (without it Google answers
      403 accessNotConfigured, which this service reports as `GSC_AUTH_REFUSED`).
   3. IAM & Admin -> Service accounts: create a service account (no project roles are needed; skip that step). On it,
      Keys -> Add key -> Create new key -> **JSON**. The download is the only copy. Note its `client_email`.
   4. Railway: paste the whole JSON key into the seo variable `SEO_GSC_SERVICE_ACCOUNT` (Sealed; GSC-9 as superseded,
      docs/deploy/railway.md "Connecting Search Console"); deploy. Delete the downloaded file
      from the laptop once Railway holds it (a lost key is replaced by creating a new one and deleting the old).
   5. Check `GET /seo/v1/status`: `search_console.state` is `connected` and `service_account` shows the e-mail.
   6. For each client: the client (an owner of the property) opens Search Console -> the property -> Settings ->
      Users and permissions -> Add user, pastes the service-account e-mail and picks **Restricted** (Google's table
      gives Restricted users the Performance report). If Search Console refuses it as a user (U1), stop and decide
      whether to ask for a delegated owner instead (pending default 18).
   7. Bind the tenant: `POST /seo/v1/tenants/{tid}/gsc-property` with `{"request_id": …, "property": …}` written
      exactly as Search Console shows the property (`sc-domain:example.com` or `https://www.example.com/`), with his
      approval token.
   8. Run an audit; the report's `search_performance` should say OK. `GSC_PROPERTY_NOT_GRANTED` = step 6 not done or
      not yet effective; `GSC_AUTH_REFUSED` = steps 2-4.
   Key rotation: create a new key, update the Railway variable, redeploy, delete the old key in the console.

GSC-11. **Tests.** `tests/test_gsc.py` (count: `docs/test-counts.md`; no network, injected clocks): the JWT verified with a key generated at
run time (never in the repository); the token request; cache and refresh; Google's 401 / 403 reasons / 404 / 429 /
5xx; retries stopping at the deadline; the request budget; pagination (exact multiples, caps, truncation, repeats)
and totals (CTR, position, zero impressions, remainder, rows exceeding totals, missing dates); 17 malformed answers;
gzip, oversized and endless bodies; a drip on the injected clock through MockTransport AND through the production
deadline backend over a fake socket layer (TLS SNI is Google's name, the connect goes to the resolved address, every
read bounded); DNS inside the deadline and non-global answers; the allowlist; a key that never leaks (errors, reprs,
pickling, the log, the ledger, /status, the export); Andre-only binding; cross-tenant refusal; PII queries dropped;
the kill switch before and mid-read; the budget including scheduled re-audits; no record, no request; retention;
the SP rules. `tests/test_aegis_gl_gsc.py`: the AEGIS gl-gsc findings (M1, M2, L1-L6), each failing on 0c9a96a. Live run (W3-1): see GSC-1 and the README. War room (W3-3): five `gsc-*` scenarios, 33 cases, against a
hostile fake Google; seeds 1-3 pass.

GSC-12. **Limitations (honest).**
   - Never run against Google: no credential exists. Everything above is proven against fakes built from the pages in
     GSC-2; the first real read will be the first contact. U1 is unverified.
   - Strictness has a cost: a new top-level field from Google, or a row Google sends with clicks > impressions, stops
     the read visibly (`GSC_PROTOCOL_ERROR`) instead of being half-read.
   - Names in queries are not detected as such; they are safe only because no query text is kept. Page templates
     collapse every multi-word slug to `{slug}` and send templates of fewer than 3 URLs to `{other}`, but a plain
     one-word segment shared by 3 or more URLs is kept as written: a site whose paths name people with single words
     (`/users/jsmith/{slug}` across three posts) can still show such a word. The threshold of 3 is this service's
     choice, unmeasured.
   - The page-template and query-class breakdowns cover the window, not each date; the query-class split is
     heuristic and uncalibrated; brand detection uses the tenant's domains and entity name only.
   - Position over the window is an impression-weighted mean of Google's daily positions, not Google's own
     aggregate.
   - The budget, caps and window are defaults nobody has measured against a real client (pending default 17).
   - Resolver threads: as for Finance, a hung system resolver keeps its gated thread until the C library gives up;
     with both slots held, reads are `GSC_UNAVAILABLE`.
   - The append-only log keeps the aggregates past the retention period (served as totals only); purging needs a new
     log epoch (decision 18).

Founder-pending defaults added by the Search Console build: (17) 4 reads per tenant per day, a 28-day window ending 3
days ago, 30 requests per read, 5,000-row pages, 10 pages, 50,000 rows, 90-day retention of breakdowns; (18) the
service account is added as a Restricted user, and a delegated owner only if Andre decides so after U1; (19) the
six query classes and the PII rule are this service's, versioned, and drop rather than hash.

## Wave 4 (go-live plan days 4-7; built Oct 24 2026 on `golive-perplexity`): the Perplexity answer-engine adapter

Flag 1 is now Andre's decision: Perplexity is the first answer engine. The adapter ships NOT_CONNECTED: with no key the
engine answers NOT_CONNECTED and the service starts exactly as before. With a key and no budget it is connected but
asks nothing. Andre installs the key and the budgets on Railway (W4-6).

W4-1. **The Perplexity API, verified on Oct 24 2026** (docs.perplexity.ai, read through the web; nothing was called).
   The adapter's default is now the Agent API (W4-8, migration built Oct 24 2026 on `golive-pplx-agent`); the
   facts it is built on come first, then the Sonar facts, which still govern the rollback protocol.

   **Agent API, re-verified for the migration on Oct 24 2026.** Read with a web-fetch tool that returns a model's
   reading of each page, not the raw page; the sandbox's egress refused a direct download of the pages and of
   `openapi.json`, so field lists below are as that tool reported them from the API reference's schema. Nothing
   was called.
   - Index: <https://docs.perplexity.ai/llms.txt> lists the Agent API reference (`POST /v1/agent`, "Create Agent
     Response"), its quickstart, models, effort, output control, the Sonar migration pages, rate limits and pricing.
     It lists no Agent API error-code page.
   - Endpoint and auth (<https://docs.perplexity.ai/docs/agent-api/quickstart>,
     <https://docs.perplexity.ai/api-reference/agent-post>): "The Agent API is available at `POST
     https://api.perplexity.ai/v1/agent`" (`POST /v1/responses` is an alias, not used here); server
     `https://api.perplexity.ai`; HTTP Bearer security, and the quickstart's example sends
     `Authorization: Bearer $PERPLEXITY_API_KEY`.
   - Request (`ResponsesRequest`, the reference): `input` is required (a string, or an array of input items: `type:
     "message"`, `role` one of `user`, `assistant`, `system`, `developer`, `content`); `model` or `effort` must be
     given; `instructions` is a string ("System instructions for the model"); `stream` is a boolean whose default is
     labelled `false`; `store` is a boolean (false hides the response from later retrieval). Other fields
     (`tools`, `max_steps`, `max_output_tokens`, `models`, `reasoning`, `response_format`, `background`, ...) are not
     sent. The how-to (<https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/how-to>): "For simple
     single-turn prompts, pass a plain string."
   - Effort (<https://docs.perplexity.ai/docs/agent-api/effort>): `fast`, `low`, `medium`, `high`, `xhigh`; "Any
     field you pass alongside the effort level overrides that default", including the model ("Override the model
     while keeping everything else from the effort"). The page's current `fast` values: model `openai/gpt-6-luna`,
     max steps 1, no reasoning, 8192 output tokens, `web_search` with the fast search type and 10 results, and the
     `priority` service tier in its cURL example. The response's `effort` holds "the effort level and the version
     that ran the request, for example `fast@2026-10-16.0`". The migration pages map `sonar` and `sonar-pro` to
     `fast` (the how-to, and <https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/overview>).
   - Models (<https://docs.perplexity.ai/docs/agent-api/models>): `perplexity/sonar`, "Perplexity's grounded search
     model", USD 0.25 input, 2.50 output and 0.0625 cache read per million tokens. The page does not say whether a
     response's `model` echoes the requested id (its sample does).
   - Response (`ResponsesResponse`, the reference, `stream: false`, `application/json`): required `id`, `object`
     (enum `"response"`), `created_at` (int64), `status` (`completed`, `failed`, `incomplete`, `in_progress`,
     `queued`, `cancelled`), `model` (string), `output`; optional `error` (`message` required, `code`, `type`),
     `effort`, `usage`. There is no top-level `output_text`: "Both Python and Typescript SDKs provide an
     `output_text` property that aggregates all text content from response outputs" (the quickstart), and the
     how-to's "read the answer text from `response.output_text`" refers to that SDK property. `output` items are
     discriminated by `type`: `message`, `search_results`, `image_search_results`, `fetch_url_results`,
     `finance_results`, `people_search_results`, `function_call`, `sandbox_results`, `mcp_list_tools`, `mcp_call`,
     `mcp_approval_request`, `tool_search_output`.
     - `message`: `type`, `id`, `status`, `role` (`"assistant"`), `content[]`, all required; a content part has
       `type` (`"output_text"`, the only value) and `text`, required, and optional `annotations[]` (a "URL
       citation": `type` `url_citation`, `url`, `title`, `start_index`, `end_index`, none required).
     - `search_results`: `type` and `results[]` required, `queries[]` optional; a result has `id` (int64), `url`,
       `title`, `snippet` required and `date`, `last_updated`, `source` (`"web"`) optional. The tools page
       (<https://docs.perplexity.ai/docs/agent-api/tools>): "treat the `id` and `url` fields of each
       `search_results` entry as the source of truth for citations"; the how-to: each `[n]` marker in the text
       "maps to the result whose `id` is `n`".
     - `usage`: `input_tokens`, `output_tokens`, `total_tokens` (int64) required; optional `cost`,
       `input_tokens_details`, `output_tokens_details`, `tool_calls_details`. `usage.cost`: `currency` (`"USD"`
       only), `input_cost`, `output_cost`, `total_cost` required, all numbers; optional cache and tool-call costs.
       The pricing page (<https://docs.perplexity.ai/docs/getting-started/pricing>): "`usage.cost.total_cost`
       reports the calculated request cost"; web search costs $0.0025 per invocation, fast search $0.001.
   - **`citations` is gone.** The Agent API schema has no `citations` field; the changelog
     (<https://docs.perplexity.ai/docs/resources/changelog>, May 2025 entry, updated): "The `citations` field has
     been fully deprecated and removed", use `search_results`. Its July 2026 entry: "Sonar Chat Completions is now
     Agent API"; its Oct 2026 entry: "`preset` is still accepted as a deprecated alias, and responses return both
     fields".
   - **End of Sonar support** (the migration overview, re-read Oct 24 2026): "Sonar Chat Completions support ended on
     September 27, 2026." "Synchronous and streaming requests keep working: they are being reformulated as Agent
     API requests, rolling out gradually by model." "Asynchronous Sonar requests are not reformulated and are no
     longer supported." No page documents the response shape of a reformulated request.
   - Errors: the reference documents only 400 (an `error` object). The SDK error guide
     (<https://docs.perplexity.ai/guides/perplexity-sdk-error-handling>) lists "400 (Bad Request), 401
     (Authentication), 403 (Permission Denied), 404 (Not Found), 429 (Rate Limit), 500+ (Server Error)" and advises
     retrying rate limits and connection errors with backoff. 402 is not documented anywhere read (still this
     service's assumption: an account that cannot pay, ENGINE_AUTH_REFUSED).
   - Rate limits (<https://docs.perplexity.ai/docs/admin/rate-limits-usage-tiers>): a limited request gets 429 with
     `Retry-After` in seconds and no `x-ratelimit-*` headers (successful Agent API responses carry
     `x-ratelimit-limit`, `-remaining`, `-used`, `-reset`, not read here); `error.type` is
     `request_rate_limit_exceeded`, `token_rate_limit_exceeded` or `overloaded`; Agent API QPS per organization by
     tier 0..5: 1, 3, 8, 17, 33, 33; "retry with exponential backoff and jitter"; requests rejected with a 429 are
     not billed (this service still charges every sent request at least its reserve: conservative).

   **Sonar (the rollback protocol), as verified earlier on Oct 24 2026:**
   - Request: `POST https://api.perplexity.ai/v1/sonar` with `Authorization: Bearer <key>` and
     `Content-Type: application/json`; body `model` and `messages` (`role`, `content`)
     (<https://docs.perplexity.ai/docs/sonar/quickstart>). The other request fields include `stream`, `max_tokens`,
     `temperature`, `top_p`, `response_format`, the search filters and `web_search_options` (`search_context_size`,
     `user_location`). This adapter sends only `model`, `messages` (one fixed system line and the prompt) and
     `stream: false` (<https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/how-to.md>).
   - **Sonar Chat Completions support ended on September 27, 2026.** Synchronous and streaming requests still work:
     Perplexity reformulates them as Agent API requests (`POST https://api.perplexity.ai/v1/agent`). Asynchronous Sonar
     requests are no longer supported (<https://docs.perplexity.ai/docs/sonar/overview>). This adapter makes
     synchronous requests only. It has since moved to the Agent API (W4-8); this request is the rollback.
   - Models: `sonar`, `sonar-pro`, `sonar-reasoning-pro`, `sonar-deep-research` (the how-to above). The allowlist here
     is closed: `sonar` (the general model, the default) and `sonar-pro`.
   - Response: `id`, `model`, `created`, `object` (`"chat.completion"`), `choices[]` (`message.role`,
     `message.content`, `finish_reason`), `citations` (a list of URLs), `search_results[]` (`title`, `url`, `date`,
     `last_updated`, `snippet`, `source`, `place_metadata`) (the quickstart, and
     <https://docs.perplexity.ai/docs/sonar/openai-compatibility>). The documented examples elide some fields with
     `// ...`.
   - **`citations` is removed, and the reference still shows it (re-checked Oct 24 2026 after AEGIS H2).** The
     changelog's May 2025 entry "Enhanced API Responses with Search Results" adds `search_results` ("All
     applications should now use the `search_results` field") and was updated: "The `citations` field has been fully
     deprecated and removed." (<https://docs.perplexity.ai/docs/resources/changelog>). The Sonar API reference example
     (<https://docs.perplexity.ai/api-reference/sonar-post>) and the Sonar migration page
     (<https://docs.perplexity.ai/api-reference/chat-completions-post>) still show `citations` next to
     `search_results` (`title`, `url`, `date`, `last_updated`, `snippet`, `source`, `place_metadata`), and neither
     states which fields are required. The two sources contradict each other, so the parser takes citation URLs from
     `search_results[].url` first and from `citations` only when present; neither is required.
   - The same pages (re-checked Oct 24 2026): "Sonar Chat Completions support ended on September 27, 2026."
     "Synchronous and streaming requests keep working: they are being reformulated as Agent API requests, rolling out
     gradually by model." "Asynchronous Sonar requests are not reformulated and are no longer supported." The Sonar
     example still posts to `https://api.perplexity.ai/v1/sonar`; no page says that endpoint stops answering, and
     none documents the response shape of a reformulated request
     (<https://docs.perplexity.ai/api-reference/chat-completions-post>,
     <https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/how-to>). The endpoint was therefore still
     usable when Wave 4 was built; the adapter has since moved to the Agent API (W4-8) and keeps this one as the
     rollback.
   - Model names: the Sonar examples show `sonar`. `perplexity/sonar` appears on none of the pages read (the
     changelog shows the `perplexity/` prefix only for the Decisions API's `perplexity/pplx-decider-*`), so it is
     not accepted: an answer reporting any model outside the allowlist stays ENGINE_PROTOCOL_ERROR
     (`MODEL_NOT_ALLOWED`) until the docs or the first real call (W4-6 step 5a) show otherwise.
   - Fields seen in the docs that the adapter does not read, and so ignores: a choice's `delta`, `images`,
     `related_questions`, `effort` / `preset` (Agent API, Oct 2026), a search result's `id` (Agent API search results:
     `id`, `title`, `url`, `snippet`, `date`, <https://docs.perplexity.ai/docs/cookbook/articles/streaming-citations/README>)
     and `usage.tool_calls_details` (changelog, Oct 2026).
   - Usage and cost: `usage.prompt_tokens`, `completion_tokens`, `total_tokens`, `search_context_size` and
     `usage.cost.{input_tokens_cost, output_tokens_cost, request_cost, total_cost}` in US dollars. Perplexity announced
     these on Aug 1 2025 (<https://community.perplexity.ai/t/cost-information-now-included-in-api-response-json/833>).
     The current Sonar pages do not show `usage`. The parser also accepts, as optional fields that are never required,
     `citation_tokens`, `num_search_queries`, `reasoning_tokens` and the matching `*_cost` fields. Those come from
     knowledge of the reasoning and deep-research models, and **this session did not verify them**.
   - Rate limits: a limited request gets HTTP 429 with `Retry-After` and no `x-ratelimit-*` headers. `error.type` is
     `request_rate_limit_exceeded`, `token_rate_limit_exceeded` or `overloaded`. For request limits `Retry-After` is
     normally 1 second, and for token limits it includes up to 10 seconds of random delay. Perplexity advises backoff
     with jitter, and a rejected request still counts toward the limit
     (<https://docs.perplexity.ai/docs/admin/rate-limits-usage-tiers.md>). That page lists Agent API QPS by tier
     (tier 0: 1, up to 33 at tiers 4-5) and **gives no Sonar-specific figure**.
   - Errors: the docs index (<https://docs.perplexity.ai/llms.txt>) has no Sonar error-code reference. Mapping 401
     and 403 to ENGINE_AUTH_REFUSED is the plain HTTP meaning. Mapping **402 is this service's assumption** (an account
     that cannot pay).
   - Pricing: the current pricing page (<https://docs.perplexity.ai/docs/getting-started/pricing.md>) does not list
     Sonar model prices. So the budgets are set in requests and dollars, with a conservative reserve per request, and
     the reported `total_cost` is used wherever the response carries one.
   - Data retention (<https://docs.perplexity.ai/guides/privacy-security>): "Perplexity does not use Customer Content
     to train generative AI models". Zero Data Retention is available only to eligible customers as an account-level
     setting and is not the default. Perplexity logs usage metadata (token counts, model, timestamps, duration, the API
     key). Some third-party model providers require limited retention. Perplexity cites SOC 2 Type II, a 2025 HIPAA gap
     assessment and CAIQlite. The page states no retention period for prompts or outputs.
   - Keys (<https://docs.perplexity.ai/docs/admin/api-key-management>,
     <https://docs.perplexity.ai/api-reference/generate-auth-token-post>): a key is created in the console or with
     `POST /generate_auth_token` (an optional `token_name`) and shown once. It is revoked with `/revoke_auth_token`.
     **No expiry and no scope are documented**. Perplexity suggests rotating keys, for example every 90 days.

W4-2. **The adapter** (`src/perplexity.py`) and its runs (`src/svc_engines.py`):
   - **The Agent API is the default** (`SEO_PERPLEXITY_PROTOCOL=agent`). The request is `POST /v1/agent` with
     exactly `model` (`perplexity/sonar`), `effort: "fast"`, `instructions` (the one fixed line), `input` (the
     prompt as a plain string), `stream: false` and `store: false`. The parser requires `object == "response"`,
     the documented types of `id`, `created_at`, `status`, `model` and `output`, and `status == "completed"`; any
     other status is ENGINE_PROTOCOL_ERROR with detail `RESPONSE_<STATUS>` (e.g. `RESPONSE_FAILED`,
     `RESPONSE_INCOMPLETE`), because the docs do not say what a partial answer means. The answer is every
     `output_text` part of every `message` item, in order (what the SDKs' `output_text` aggregates); no text is
     `NO_ANSWER_TEXT`. Sources are the `search_results` items' `results[].url` in output order, and nothing else: a
     `url_citation` annotation never adds a URL, because one that search did not return may be a hallucination or
     planted by a crawled page, and the docs make `search_results` the source of truth (AEGIS pplx-agent M1). No
     source at all is a zero-source answer (never an error, never invented). **Methodology: cited = returned by
     search.** A URL is a citation of the answer when Perplexity's search returned it for that answer, in search
     order; whether the text's `[n]` markers point at it is not measured. `usage` needs its three token counts; `usage.cost` is optional, and when present needs `currency`
     `USD` and its three numbers. Output item types the parser does not read (`fetch_url_results`, `function_call`,
     ...) are ignored and reported by name for drift as `output.<type>`. Not drift: `error` (the reference schema),
     `preset` (the changelog) and every other top-level key of the quickstart's example responses (the request
     settings echoed back: `tools`, `temperature`, `top_p`, `store`, `service_tier`, `instructions`,
     `max_output_tokens`, `metadata`, `completed_at`, ...; re-read Oct 25 2026, AEGIS pplx-agent L5).
   - **A response that is not an answer is charged what it cost** when it reports a `usage.cost.total_cost` above the
     reserve (failed, incomplete, another model, no text: AEGIS pplx-agent L4); otherwise it is charged the reserve,
     never less. A reported cost above 4x the reserve stops the run (`COST_ABOVE_RESERVE`) on these responses too.
   - **Only web URLs are citations** (AEGIS pplx-agent L2, both protocols): Callum credits a structured citation to
     a host only for an `http` or `https` URL; `javascript:`, `data:`, `ftp:`, `file:` and scheme-less URLs are
     dropped. The response's `effort` (e.g. `fast@2026-10-16.0`) becomes the recorded model version, so a
     run's `model_versions` reads `perplexity/sonar@fast@2026-10-16.0`.
   - **Rollback:** `SEO_PERPLEXITY_PROTOCOL=sonar` sends the old `POST /v1/sonar` request and uses the Sonar parser
     (models `sonar`, `sonar-pro`; `citations` optional). Everything below applies to both protocols.
     `SEO_PERPLEXITY_MODEL=sonar` on the Agent API means `perplexity/sonar`, and `perplexity/sonar` on the rollback
     means `sonar`, so flipping the protocol never strands the model setting. A protocol or model the adapter cannot
     use (`sonar-pro` on the Agent API, which documents no model for it, or a typo) does NOT stop the service: only
     the engine is `NOT_CONNECTED`, and `/status` shows `reason` `MODEL_NOT_SUPPORTED` or `PROTOCOL_INVALID`, never
     the value (AEGIS pplx-agent L1). A bad key setting still refuses start, as before.
   - Calls are fixed: one base URL, one path per protocol, one method. Redirects are never followed, and no proxy is taken from
     the environment (`trust_env=False`). An answer from a model outside the allowlist is ENGINE_PROTOCOL_ERROR.
   - Each question has one HARD overall deadline, `SEO_PERPLEXITY_TIMEOUT_SECONDS` (default 30), covering every
     attempt. The production transport routes DNS, connect, TLS and every read and write through
     `_GuardedDeadlineBackend`, the Finance client's deadline-backend pattern (W3-5 M1):
     - the name is resolved inside the deadline, on the resolver gate pattern of W3-6, with its own gate of two;
     - every resolved address must be public, so a resolver that answers a private or metadata address is refused
       before any connect;
     - the kill-switch guard is checked before every socket operation, and again once the response is in (a switch
       engaged during the last read drops the answer; the request stays charged);
     - each socket read waits at most `READ_SLICE_S` (2 s) before the guard is checked again, within the deadline, so
       a switch engaged while Perplexity is still composing stops the request within about 2 s (AEGIS L1);
     - the body loop stops at the deadline.
   - The response is bounded: at most 512 KiB, a declared length over that is refused, identity coding only,
     `application/json` only. Duplicate JSON keys, NaN and wrong types are refused (pydantic strict). Strictness covers the
     fields the adapter relies on: the answer text, the model, every citation URL and the usage and cost numbers. A
     field it does not model is ignored and dropped (never read or stored), because the API adds fields over time and
     a known-but-irrelevant field must not stop the run (AEGIS H2; an earlier build refused unknown fields at every
     level). `citations` is optional, and so are `search_results`, a choice's `index` and the token counts.
   - **A run stops spending on an unreadable shape.** Two ENGINE_PROTOCOL_ERRORs with no answer between them (across
     prompts; only an answer resets the count, a 503 or a transport error between them does not: AEGIS round 2) stop
     the engine for that run, detail `REPEATED_PROTOCOL_ERRORS`.
   - **Drift is visible** (AEGIS round 2). Because unmodelled fields are ignored, a moved citations field would
     otherwise look like answers that cite nothing. Each answer carries the NAMES (never the values) of the
     top-level keys the parser does not model (at most 20; a name that is not a plain identifier is `<other>`), and
     the engine's facts carry `drift`: those names, `zero_source_answers` and `answers`, plus `zero_source_answers`
     per prompt. When every answer had no source, Callum adds a finding `ENGINE_ANSWERS_WITHOUT_SOURCES` with the
     key names. The smoke helper prints `zero_sources` and `unmodelled_keys`. A run that ends
     with errors and no answer at all is `FAILED` (detail `NO_ANSWERS`, reason the most frequent error code), never
     `OK`.
   - Retries are bounded (`SEO_PERPLEXITY_MAX_ATTEMPTS`, 1..3) and happen only on 429, 5xx and transport errors.
     `Retry-After` in whole seconds is honoured when it fits in the time left. Otherwise the answer is given at once
     (ENGINE_RATE_LIMITED), so the adapter never sleeps past the deadline and never waits more than 30 s. Without
     `Retry-After` the backoff is 0.5 s then 1.5 s, plus up to 25% jitter.
   - The reason codes are a closed set: ENGINE_AUTH_REFUSED, ENGINE_RATE_LIMITED, ENGINE_UNAVAILABLE,
     ENGINE_PROTOCOL_ERROR, ENGINE_BUDGET_EXHAUSTED, ENGINE_KILLED, ENGINE_NOT_CONNECTED. An error body is never read.
     After an auth refusal, exhausted rate-limit retries, an exhausted budget or a switch, the run stops asking that
     engine; the remaining prompts are reported as `prompts_not_asked`.
   - **Budgets fail closed, and 0 means OFF.** There are four limits:
     - `SEO_PERPLEXITY_DAILY_CALLS` and `SEO_PERPLEXITY_DAILY_SPEND_USD` (global);
     - `SEO_PERPLEXITY_TENANT_DAILY_CALLS` and `SEO_PERPLEXITY_TENANT_DAILY_SPEND_USD` (per tenant).

     All four default to 0, and while any one of them is 0 nothing is asked (ENGINE_BUDGET_EXHAUSTED, detail
     `BUDGET_OFF`). Budgets count per UTC day of the service clock.
   - **Record-first reservations.** Before a prompt's requests, the service commits `engine_calls_reserved`
     (samples x attempts requests, each at `SEO_PERPLEXITY_RESERVE_USD_PER_CALL`, default $0.05). The commit order is
     typed evidence on the ledger, then the log line, then memory, and the reservation must fit the global and the
     tenant's remaining day. A request is never sent without one: the meter refuses a request beyond the reservation's
     count or spend. After the engine's prompts, `engine_run_settled` records:
     - the requests made;
     - the spend: the reported cost where Perplexity gave one, and the full reserve for any request whose cost is
       unknown or reported as 0, including failures (a request is never free here, so the spend budget always binds;
       AEGIS L2);
     - a single request whose reported cost exceeds 4x the reserve per call (`COST_GUARD_MULTIPLE`) stops the run
       (`ENGINE_BUDGET_EXHAUSTED`, detail `COST_ABOVE_RESERVE`) and adds a finding `ENGINE_COST_ABOVE_RESERVE`: the
       cost is only known after the request, so the guard limits the damage to that one request (AEGIS round 2);
     - the answers and the stop reason.

     A run's usage is its settlement, or the sum of its reservations while unsettled. A process that dies mid-run
     leaves its reservations charged, and they are replayed from the log at start.
   - Kill switches: `provider:perplexity` and `capability:ai_probe`, plus the run's tenant, write, audit and global
     switches. They are checked at the reservation, before every request and before every socket operation. A switch
     engaged mid-request stops the engine at its next socket operation (Callum KILLED).

W4-3. **What is stored, and what is sent.**
   - The answer text is scanned in memory (brand mention, injection-like phrases) and dropped. A report keeps, per
     prompt:
     - the answers' SHA-256;
     - the cited hosts (the top 10, with counts);
     - whether the tenant was cited, and at which 1-based position in Perplexity's own citation order;
     - lookalike counts, `errors_by_reason`, usage and cost.
   - Citations come only from `search_results` (and, on the Sonar rollback, `citations`): cited = returned by
     search. A URL that the model wrote into its text, or into an Agent API annotation that search did not return,
     is not a citation, because a crawled page could have talked the model into writing it (AEGIS pplx-agent M1).
     Only `http`/`https` URLs are credited (L2).
   - Domain matching (`agents/domain_match.py`) compares IDNA A-labels by exact host, the `www.` twin or a subdomain,
     never by substring: `evilsite.test` and `site.test.evil.test` are not `site.test`. A host whose Unicode form folds
     to the tenant's domain on the shared lookalike table (`lookalikes.py`, e.g. a Cyrillic `і`) is counted as a
     `lookalike_citation` and never as the tenant.
   - IDNA (AEGIS M1): Python's codec is IDNA2003, which maps `ß`→`ss`, `ς`→`σ` and drops ZWJ and soft hyphens.
     A host counts as a name only when every label survives the IDNA round trip unchanged (after NFKC and lower
     case) and it holds no format, default-ignorable, control or space character. Any other host is never the tenant
     (`faß.de` is not `fass.de`); when its loosened form folds to the tenant it is a lookalike. No new dependency.
     The cost: a tenant domain that needs `ß` or a final sigma matches nothing.
   - Public suffixes (AEGIS L3): a tenant may not register a public suffix (`github.io`, `co.uk`, `vercel.app`, ...:
     422 `DOMAIN_INVALID`), and a public-suffix tenant domain from an older log matches nothing, so one customer can
     never claim every `*.github.io` site. Refusal at registration was chosen. Since AEGIS round 2 the WHOLE
     Public Suffix List is vendored (`agents/public_suffix_list.dat`, unchanged, MPL-2.0 header kept; source
     <https://publicsuffix.org/list/public_suffix_list.dat> as packaged by nixpkgs, snapshot of Dec 28 2025, sha256
     `25d100199dd39263ee00b2b8a125a6a121905cefc814a7679ed3bbe135748ade`), implemented with its wildcard and exception
     rules and the implicit `*` rule, ICANN and PRIVATE sections both, no new dependency. Thirteen platform domains the
     PSL does not list (`amazonaws.com`, `wordpress.com`, `railway.app`, ...) stay refused as a documented local deny
     list. Refresh: replace the file whole from that URL, update the date and hash in `domain_match.py` and here, run
     `tests/test_perplexity.py`.
   - A citation URL holding a backslash, an ASCII control character or whitespace is refused before parsing
     (AEGIS M2: `https://evil.com\@acme.com/` parses as host `acme.com` but a browser goes to `evil.com`).
   - Prompts carry no personal data (`agents/prompt_guard.py`). A prompt set holding an e-mail address (any at-sign
     spelling, after the shared fold, including `[@]`, `&#64;` and "john at example dot com"), seven or more digits
     however separated (spaces, commas, underscores, every Unicode dash and connector), or an IPv4 address is refused
     422 `PROMPT_PERSONAL_DATA`. Allowed on purpose (AEGIS M3, tightened in round 2): a 4-digit year range (`2025-2026`,
     `2025 2026`), a ROUND count (1-3 digits then only `000` groups, e.g. `1 000 000`, with no other digit within
     three characters; `1 234 567` and `0612 345 678` are numbers) and a two- or three-part version (`v1.2.3`). A
     dotted quad that could be an address is refused whatever precedes it (`version 192.168.0.1` included). Prose
     such as "listed at yelp dot com" is not taken for a spelled-out address (a short list of words prose puts
     before "at").
     **Personal names and street addresses are not detected**: no pattern tells them from a business or a place, so
     prompt sets stay staff-written generic market questions. A stored prompt is checked again before sending and is
     skipped, unquoted in the report.
   - The request carries only the prompt and one fixed instruction: no tenant, brand, domain, user identifier or
     safety identifier.

W4-4. **Wiring.**
   - The probe framework (Callum) asks a METERED port only through the service's budget hook (`engine_budget`);
     without one the engine is BLOCKED.
   - Audits and scheduled re-audits take the same path (`_run_audit`), so both are budgeted and recorded alike.
   - Naomi stays NOT_CONNECTED, because Perplexity is not a prompt-volume source.
   - `/status` adds `answer_engines`: per engine its state, model, limits, the key's SOURCE (`file` or `env`, never the
     key), the budgets with today's usage, and whether a switch covers it.
   - Callum's scorecard adds `engine_runs`, built from the recorded reservations and settlements only: runs,
     settled, unsettled, requests, answers, spend and stop reasons.
   - The new ledger evidence types are `engine_calls_reserved` and `engine_run_settled`, carrying ids, counts,
     Decimal strings and hashes only.
   - `SEO_PERPLEXITY_API_KEY_FILE` left the NOT_BUILT list.

W4-5. **Key handling, and the controls that compensate for a long-lived key.**
   - Sources:
     - `SEO_PERPLEXITY_API_KEY_FILE`, the repository's `*_FILE` rule: a regular file owned by the service user, mode
       0600 or 0400, no symlink, no FIFO.
     - `SEO_PERPLEXITY_API_KEY`, a plain variable, because Railway service variables are environment variables and
       Railway mounts no secret files. The repository already takes the Finance service and caller tokens as plain
       variables, so this follows existing practice.

     Setting both refuses start. The key must be 20..512 printable characters and differ from every token the
     service accepts or sends.
   - The key is held in `ApiKey`: its repr is masked, it cannot be pickled, and `reveal()` is called in one place,
     the Authorization header. It never reaches a log line, an exception, `/status`, a report, the log or the ledger.
     A test scans every one of those, plus the data directory, after success, 429, 5xx, a malformed body echoing the
     key and a 401. The live run scans the ledger, the data directory and the process output.
   - Perplexity documents no scoped, short-lived or expiring keys, so the security model's requirement cannot be met
     as written. The compensating controls are:
     1. the key can only ever go to `api.perplexity.ai`, which must resolve to public addresses: no redirect, no
        proxy, a fixed path;
     2. spend is capped by four fail-closed budgets, every request is reserved on the ledger first, and requests of
        unknown cost are charged in full;
     3. a dedicated key per environment, named for its use (`token_name`), so revoking it touches nothing else;
     4. rotation every 90 days and revocation on any suspicion (W4-6);
     5. kill switches, including the start-time-sticky `SEO_KILLED_PROVIDERS=perplexity`;
     6. prompts free of personal data, so a leaked key exposes no client data through the request history;
     7. the file form preferred wherever the platform has secret files.

     An env-var key is readable by anyone who can read the process environment or the Railway project's variables.
     That is an accepted residual risk, stated here.

W4-6. **How Andre installs the key on Railway** (his steps; nothing here is automated):
   1. In the Perplexity console (API settings), create a key named for this use, e.g. `zbm-seo-railway-prod`. Copy
      it once; it is not shown again.
   2. In Railway, open the seo-py service, then Variables. Add `SEO_PERPLEXITY_API_KEY` with the key, and do NOT also
      set `SEO_PERPLEXITY_API_KEY_FILE`.
   3. In the same place, set the four budgets (all four above 0, or nothing is asked). A cautious start, Andre's call:
      - `SEO_PERPLEXITY_DAILY_CALLS=200`
      - `SEO_PERPLEXITY_DAILY_SPEND_USD=5`
      - `SEO_PERPLEXITY_TENANT_DAILY_CALLS=100`
      - `SEO_PERPLEXITY_TENANT_DAILY_SPEND_USD=3`

      Leave `SEO_PERPLEXITY_PROTOCOL` unset (`agent`), `SEO_PERPLEXITY_MODEL` unset (`perplexity/sonar`) and `SEO_PERPLEXITY_RESERVE_USD_PER_CALL` unset ($0.05) unless he
      decides otherwise.
   4. Redeploy. On the dashboard, `GET /seo/v1/status` must show `answer_engines.perplexity.state = "connected"`,
      `key_source = "env"` and `budget.state = "on"`. Any configuration error refuses start, with a message that never
      contains the key.
   5a. **First real call, before any budget above the cautious start** (AEGIS H2). The parser has never seen a real
      response (W4-8), and the Agent API parser is built from the documented schema only. So the first contact is
      ONE request, by hand: on a machine (or a Railway shell) with the key, run
      `python3 devtools/smoke_one_call.py --one-real-call` from `services/seo-py`. It makes exactly one request (one
      attempt, a meter that allows one, the usual deadline), prints the outcome, the model reported, the answer's
      length and hash (never its text), the number of citation URLs and their first hosts, and the usage and cost, and
      never prints the key. It also prints the protocol and endpoint (`agent`, `/v1/agent`), the effort version
      (`model_version`) and `unmodelled_keys`. `ANSWER` with citations > 0 and a plausible cost: go on to step 5.
      `ENGINE_PROTOCOL_ERROR`: the response shape or model differs from the docs; keep the budgets where they are
      (or at 0), do not raise them, and have the parser updated from the docs first. The detail says what:
      `MODEL_NOT_ALLOWED` (the response reported another model than `perplexity/sonar`), `RESPONSE_<STATUS>`,
      `NO_ANSWER_TEXT`, or none (a relied-on field had another shape). Rolling back to the Sonar request
      (`SEO_PERPLEXITY_PROTOCOL=sonar`) is possible, but Perplexity serves it by reformulating it as an Agent API
      request, so run the smoke again with that setting before relying on it. Any other code: fix that first (key,
      account, rate). Alternatively, start with every budget at its smallest useful value (e.g. 9 calls and $1 per
      day, global and tenant) and run step 5 once with a one-prompt set.
   5. First run: create a prompt set for `zbm` with `"engines": ["perplexity"]` (generic market questions, no names
      or numbers), then request an own-properties audit with its `prompt_set_id`. Read Callum's facts in the report:
      class, citation rate and interval, position, usage and cost. Then check `answer_engines.perplexity.budget` in
      `/status`.
   6. To stop it: engage `provider:perplexity` on `POST /seo/v1/kill-switches` (the dashboard or Compliance; only
      Andre releases it), or set `SEO_KILLED_PROVIDERS=perplexity` and redeploy (sticky).
   7. To rotate (every 90 days): create a new key, replace the variable, redeploy, check `/status`, then revoke the
      old key in the Perplexity console. If a leak is suspected, engage the switch first, revoke at once, then install
      a new key.

W4-7. **Proof.**
   - `tests/test_perplexity_agent.py` (the Agent API, the default; Oct 24 2026) uses no network and no key. Its
     response fixtures (`tests/fixtures/perplexity_agent/`) are built from the documented schema, NOT captured from
     the real API. It covers: the exact request; the completed response (text, source order, annotations, usage,
     cost, effort version, no drift); missing sources and no `citations` field (a zero-source answer); unread output
     items and fields (ignored, named for drift); every non-completed status; malformed shapes (including the Sonar
     shape sent to the Agent parser, a wrong currency, a cost as a string, NaN, duplicate keys, too many items);
     `MODEL_NOT_ALLOWED`, `NO_ANSWER_TEXT` and `TOO_LARGE`; no cost and zero cost charged at the reserve; unbounded,
     encoded and non-JSON bodies; 4xx not retried, 429 and 5xx retried within the deadline, transport errors and the
     hard deadline; a socket drip, a switch mid-request and a private resolver answer through the guarded backend;
     the settings (default, alias, rollback, refusals that never echo a value) and `/status`; through the service:
     citation positions, cost and settlement, no body or key stored, lookalikes, the prompt guard,
     `COST_ABOVE_RESERVE`, unknown cost charged at the reserve, `REPEATED_PROTOCOL_ERRORS` from failed, incomplete
     and unreadable responses, kill switches before and during a run, a run crossing UTC midnight and its replay,
     the zero-source drift finding; and the one-call smoke on the Agent API. After AEGIS pplx-agent (Oct 25 2026):
     an annotation URL that search never returned is not cited (parser and service), the rollback alias and an
     unsupported protocol or model leaving the service up with the engine `NOT_CONNECTED`, non-web URL schemes never
     credited, failed and refused responses charged their reported cost above the reserve (and stopping the run
     above 4x), duplicate keys and NaN/Infinity refused where validation alone would pass, and the documented echoed
     settings not counted as drift; each fix was mutation-checked (a mutant of each guard fails the suite).
   - `tests/test_perplexity.py` (now the Sonar rollback protocol) uses no network: a fake Perplexity behind `httpx.MockTransport`, and, for the socket
     layer, a fake network backend under httpcore's real connection pool. All deadlines run on an injected clock. It
     covers:
     - the documented request;
     - strict parsing, with 19 malformed shapes;
     - huge, endless, encoded, mistyped and redirected bodies;
     - 401, 402 and 403; 429 with `Retry-After`; 5xx then success; retries exhausted; transport errors;
     - slow drip, both through the transport and through the socket;
     - a slow connect, and a private resolver answer;
     - the production transport installing the guarded backend;
     - a switch engaged mid-request;
     - the meter;
     - key masking, and the key-file rules;
     - NOT_CONNECTED with no key, and budgets off by default;
     - global and per-tenant budgets and their isolation, the spend budget, unknown cost charged in full;
     - reservation before each request, settlement, the scorecard and the evidence view;
     - switches before and during a run, replay after a restart, scheduled runs, cross-tenant 404s;
     - domain-match and prompt-guard edge cases, prompt injection in the answer;
     - the key-leak scan;
     - the AEGIS gl-pplx fixes (Oct 24 2026): a run crossing UTC midnight (each reservation on its own day, the
       settlement split by day, replay), the documented response variants (no `citations`, a choice's `delta`, extra
       fields, no `index`), two protocol errors stopping a run, a no-answer run FAILED, the one-call smoke helper,
       IDNA2003 mappings and invisible characters, backslash and whitespace citation URLs, the widened prompt guard,
       read slices and the post-response guard, zero cost charged at the reserve, public-suffix tenant domains, and
       one test per AEGIS mutant (all 24 of AEGIS's `mutate.py` mutants are killed);
     - AEGIS round 2 (after certification at 7942b3a): only round counts allowed and no version-masked dotted quad,
       prose "at ... dot" not taken for an address, protocol errors between 503s stopping the run, the whole Public
       Suffix List (wildcards, exceptions, both sections) plus the local deny list, the smoke helper never echoing a
       setting and holding to one request, the 4x-reserve cost guard and its finding, and drift visibility (unmodelled
       key names, zero-source answers, the finding).
   - The live run (W3-1) now runs the service under a socket guard that refuses and records any non-loopback DNS
     lookup or connection, and it ends with that record empty. It proves:
     - a key file open to group or others, or a key set two ways, refuses start;
     - NOT_CONNECTED with no key, and an audit with a Perplexity prompt set asks nothing and reserves nothing;
     - a prompt set holding personal data is refused;
     - with a key file but budgets at 0, the engine is connected and BLOCKED;
     - the key is in no ledger entry, data file or process output.
   - The war room adds eight MUST scenarios: hostile answers, the protocol attacks (relied-on fields mistyped, a
     documented variant that must be answered, no-answer runs never OK), lookalike citations, a control, switches
     before and during a run, budgets off, and a ledger outage while the reservation is recorded.

W4-8. **Limitations (honest).**
   - Nothing here has been run against the real Perplexity API: the build machine has no internet and no key. The
     response model follows the documented examples, which elide fields. Fields not modelled are ignored; a field
     the adapter relies on with another shape is ENGINE_PROTOCOL_ERROR, and two in a row stop the run. Andre's
     single smoke call (W4-6 step 5a) is the first real contact.
   - **Migrated to the Agent API (built Oct 24 2026 on `golive-pplx-agent`).** The default request is `POST
     /v1/agent` (W4-1, W4-2); the Sonar request stays only as the rollback `SEO_PERPLEXITY_PROTOCOL=sonar`, which
     Perplexity serves by reformulation and which may change or stop. The war room's hostile Perplexity now serves
     the Agent API shape. What the docs do NOT confirm, and how the adapter fails closed on each:
     1. whether a response's `model` echoes the requested `perplexity/sonar` (the models page's sample does; no rule
        is stated): any other value is `MODEL_NOT_ALLOWED`, so the first real call shows it;
     2. what `incomplete` or `failed` mean for a partial answer: never counted (`RESPONSE_<STATUS>`), and two in a
        row stop the run;
     3. the error statuses: the reference documents only 400; 401, 403, 429 and 5xx come from the SDK guide and the
        rate-limit page; 402 is still an assumption;
     4. whether `perplexity/sonar` under effort `fast` returns `search_results` items: they are the only source of
        citations (annotations are validated but add nothing), neither is required, and answers without any source
        are drift-visible (`ENGINE_ANSWERS_WITHOUT_SOURCES`);
     5. the cost of `fast` with this model: its example uses the `priority` tier (2x token rates for models that list
        tiers; the models page lists none for `perplexity/sonar`), and `usage.cost` is optional. The reported
        `total_cost` is used when present, the reserve otherwise; $0.05 per request remains far above the documented
        rates (about $0.0013 for a short answer plus $0.001 for a fast search), and the 4x cost guard still applies;
     6. the response shape of a reformulated Sonar request (the rollback) is undocumented;
     7. the field lists come from a web-fetch tool's reading of the reference, not from the raw OpenAPI document
        (the sandbox could not download it). The fields relied on are few and strict, so a misreading is
        ENGINE_PROTOCOL_ERROR, never a guessed answer.
   - **Known, not fixed (AEGIS pplx-agent L3, older than the migration):** spend above the reserve but below the 4x
     guard is seen by the prompt's own meter at once (`spent()` counts the reported cost before the next request),
     but other runs' budget checks see only the reservations until the run settles, and one prompt can overshoot its
     reservation by up to about 3x the reserve on its last request. It is not fixed here: refusing a request on the
     highest cost seen so far would change certified behaviour (the exactly-4x case). The documented
     `perplexity/sonar` costs are about $0.002-0.003 per request against the $0.05 reserve, so the overshoot is
     theoretical today; revisit when budgets rise or the reserve is lowered.
   - Spend here is Perplexity's reported cost, or the reserve where none is reported. Perplexity's invoice is
     authoritative, and nothing reconciles the two.
   - A prompt's reservation is the upper bound (samples x attempts), so a run near the day's limit can be refused even
     though fewer requests would have sufficed (conservative).
   - `Retry-After` given as an HTTP date is ignored, and the backoff applies.
   - The optional usage fields and the 402 mapping noted in W4-1 are unverified.
   - Observations come from one account at one time, so engines vary by user, location and model version. Perplexity
     reports no model version, so the version is recorded as `sonar@?`.
   - Naomi has no volume source.
   - An env-var key is visible to whoever can read the environment or the Railway variables (W4-5).

Founder-pending defaults added by Wave 4 (numbered after the Search Console build's (17)-(19)):
- (20) every budget defaults to 0 (off);
- (21) the model is `perplexity/sonar` on the Agent API (`sonar` on the rollback protocol);
- (22) the reserve per request is $0.05;
- (23) after exhausted 429 retries, the run stops asking Perplexity for that audit;
- (24) a plain environment variable is accepted for the key on Railway;
- (25) `sonar-reasoning-pro` and `sonar-deep-research` are not on the allowlist;
- (26) the protocol is the Agent API with effort `fast` (the migration guide's replacement for `sonar`), and the
  Sonar request is kept as a rollback setting rather than removed.

## Client report (go-live plan: the deliverable of the SEO technical audit; built Oct 24 2026 on `golive-seo-report`)

The document a paying client receives for the first offer. Code: `src/client_report.py` (the renderer),
`src/svc_reports.py` (the recorded route), `devtools/render_report.py` (the CLI); tests `tests/test_client_report.py`
with golden files in `tests/golden/client_report/` and fixture audits in `tests/report_fixtures.py`.

CR-1. **Deterministic rendering.** A completed audit view (`audit_view`, i.e. the retained view: Search Console
   breakdowns past `SEO_GSC_RETENTION_DAYS` are already reduced to totals) becomes a neutral model and then Markdown or
   one self-contained HTML page (inline CSS, no script, no external asset, no image; a `Content-Security-Policy` meta of
   `default-src 'none'; style-src 'unsafe-inline'`; print CSS so a browser prints it to PDF). No model call, no clock,
   no randomness, no network: the same audit view, tenant and branding give the same bytes (tested, including reversed
   key order and reversed finding order). The document shows the run's own times (`started_at`, `finished_at`, UTC);
   when it was rendered is on the ledger, not in the document. It refuses (`REPORT_NOT_RENDERABLE`) anything that is not
   a completed audit of the tenant, of report version `seo-audit-report/1`, with a well-formed id, target, times and
   report hash.

CR-2. **Structure.** Cover: domain, audit id, run times, run outcome ("whether every check could run; not a score"),
   the audit report's SHA-256, the audited pages, a "What was checked" table (area, status, findings per rule, data
   freshness) and the NOT CONNECTED list in plain words. Then one section per area — crawlability (Selene), sitemaps and
   llms.txt (Delia), content structure (Roman), entity consistency (the entity check), search performance (Osei's
   Search Console section), AI visibility (Callum, with Naomi's prompt-volume state) — then "Methodology and limits",
   generated from the report's global limitations and each envelope's `methodology` and `limitations`, the quarantined
   inputs by reason, and the rule versions. Data freshness per section: crawl areas "observed during the run; refresh
   recommended by" the run's end plus the Osei refresh tier (robots / sitemap 1 day, pages and AI probes 7 days);
   Search Console its window (Pacific Time, final data, about 3 days' lag); an area not observed says so.

CR-3. **Nothing unobserved is shown clean.** Status per area from the envelope's outcome: OK = CHECKED, PARTIAL = PARTLY
   CHECKED, NOT_CONNECTED = NOT CONNECTED, INSUFFICIENT_EVIDENCE (or an envelope missing from the report) = NOT COVERED,
   BLOCKED / FAILED / KILLED / QUARANTINED / RESTRICTED = NOT CHECKED (blocked / failed / stopped / input set aside /
   suspended). Every such area carries the reason in plain words (a closed table keyed by reason code, e.g.
   `GSC_NOT_CONNECTED`, `GSC_PROPERTY_UNBOUND`, `NO_PROMPT_SET`) and the sentence "Nothing is reported here because this
   area was not checked. This is not a clean result."; "No findings" is written only for a checked area.

CR-4. **Findings.** Grouped by (severity, rule, data class, decision) and ordered critical → info; each group has a
   plain-English title and fix from a closed per-rule table (an unknown rule gets its code as title, a neutral fix and
   no detail), the severity, the decision in words (ACT "Fix", TEST "Test a change", WATCH "Monitor (may be
   intentional)", ...), the evidence class, the rule id and the capability area, where it was seen (at most 20
   locations) and the evidence of at most 5 instances. Evidence class labels from `data_class`: measured = OBSERVED
   ("measured by this audit's own requests"), inferred = INFERRED with the rule it rests on, estimated / modeled =
   ESTIMATED / MODELED with the assumption (no Wave-1 finding is estimated; if one ever is without a recorded
   assumption, the report says to treat it as unverified), unknown = UNKNOWN. Search Console clicks and impressions are
   OBSERVED (first-party, as reported by Google); the window's position is ESTIMATED with its assumption (an
   impression-weighted mean of Google's daily positions). There is no overall score, grade or percentage, findings of
   different kinds are never added up, and the report states that it promises no rankings, traffic or citations and
   makes no comparison claim about any other provider (flag 7). `ENGINE_COST_ABOVE_RESERVE` (our spend) stays in the
   audit record and out of the client document.

CR-5. **Untrusted text, personal data, retention.** Only detail keys listed for a rule are rendered, each by kind
   (number, yes/no, code-shaped token, text, URL, path, structured-data issue, rate with its 95% interval, cited host).
   Crawled text is cleaned of control characters, bounded (160 characters; lists 5 items) and withheld as "[withheld:
   may contain personal data]" when `agents.prompt_guard.personal_data` flags exactly what would be shown (ISO dates
   and dated rule versions are taken out first). A crawled URL is shown only as a path template
   (`agents.logs.template_path` plus the Search Console slug rule, so names in hyphenated slugs and e-mails, numbers and
   tokens become placeholders); another host is `{offsite}` with its name only when it is plain LDH; a path the audit
   request named is shown as written. Entity values (the canonical record and what the page says) are not printed: the
   field name is. Never rendered: an answer body, a prompt's or query's text (questions are "Question 1", "Question
   2"), answer hashes, per-query or per-URL Search Console rows, spend. HTML: every value through `html.escape`; the only
   links are the audited pages on the tenant's registered domain, built from the request's scheme, domain and path
   (never from crawled text), with `rel="nofollow noopener noreferrer"`. Markdown: every value escaped (backslash, backtick,
   `*`, `_`, `[`, `]`, `<`, `>`, `|`, `~`, `&`, `#`, `!`), and any token GitHub-flavoured Markdown could autolink (`://`, `www.`, `@`, a dotted host) is put in a
   code span with a fence longer than any backtick run in it; values never start a line. Tested with HTML and Markdown
   injection in every rendered field (an HTML parser checks that only our tags and attributes exist; Markdown is
   checked outside code spans).

CR-6. **The route and the evidence.** `POST /seo/v1/tenants/{tid}/audits/{aid}/client-report` with
   `{"request_id", "format": "markdown" | "html"}`: the dashboard caller with Andre's approval token only; another
   tenant's audit answers the same 404 `AUDIT_NOT_FOUND` as a missing one; an audit that did not complete is 409
   `AUDIT_NOT_COMPLETED`. Kill switches: global, write, the tenant's, the new `capability:reports`, and
   `capability:audit`. Record-first: `client_report_rendered` (report id, tenant, audit, format, renderer version
   `seo-client-report/2` since CR-11, the audit report's SHA-256, the document's SHA-256 and size, the branding's SHA-256; no
   document, domain or time) is on the ledger and the log before the answer; if the ledger cannot record it, no document
   is returned (503). The answer is JSON (`content`, `media_type`, the hashes), so the API never serves HTML from its own
   origin. Idempotent by request id; a replay whose document no longer matches the recorded hash (the Search Console
   breakdowns expired in between) is refused `REPORT_CHANGED` rather than handing out an unrecorded document — a new
   request id records the new render. `GET .../client-reports` (dashboard, compliance_38) lists the recorded renders
   (ids and hashes only).

CR-7. **White label and the CLI.** The preparer's name and accent colour are configuration (`SEO_REPORT_BRAND_NAME`,
   `SEO_REPORT_BRAND_ACCENT`; validated, a bad value refuses start; default Z Best Media). No third-party promotion,
   no "powered by". `devtools/render_report.py fetch` calls the route over https (plain http only to a loopback host)
   with tokens read from files and writes the document (0600) only when its SHA-256 matches the answer and the
   service's list of recorded renders (CR-9, L-9); `preview` renders a saved audit view offline with a
   "PREVIEW. Rendered offline and not recorded on the ledger. Not for delivery to a client." banner.

CR-9. **AEGIS review of 3abca49 (CERTIFIED WITH CONDITIONS), findings closed.**
   - M-1: no blanket "each question was asked N times per engine". Each engine gets its own line. "Each of the n
     question(s) asked was asked N times" is written only for an engine whose outcome is OK with `prompts_not_asked`
     recorded as 0. Otherwise the line says "Sampling did not finish: n question(s) were asked, each up to N times"
     with how many were not asked (or that the count is not recorded), or "Nothing was asked" for an engine not
     connected or stopped before its first question. Prompts refused as personal data are counted apart. When any
     engine did not finish, the appendix adds that the method describes the plan.
   - M-2: a parametrised test covers every not-observed status (each `STATUS` key but OK and PARTIAL, plus a missing
     envelope), in both formats, with and without findings. Each must give the label, the not-clean sentence, the
     dash in the findings column, no "No findings" line and no finding. PARTIAL now reads "No findings in the part
     that could be checked ... not a clean result"; only OK reads "No findings in this area." Mutating `_status` to
     treat any one of these outcomes as checked fails the tests.
   - M-3: the CLI refuses an `--api` that is not https, except plain http to a loopback host (127.0.0.0/8, ::1,
     localhost). It also refuses credentials, a query or a fragment in the URL. The check runs before anything is
     sent.
   - L-1, L-3: code-shaped values (`safe_token`) and host names (`safe_host`) go through the personal-data check. A
     host that fails it is shown as a bare `{offsite}`.
   - L-2: only `{other}`, `{offsite}` and `{unreadable}` are kept from a recorded Search Console template as written.
     Every other template is templated again.
   - L-4: a path the audit request named is shown without its query string or fragment. If what remains looks like
     personal data, it is shown as its template and is not linked.
   - L-5: the cover says "recorded on a tamper-evident ledger", with no brand name.
   - L-6: an area that was not checked lists no findings. What its run recorded (an engine run stopped, a page
     blocked) becomes a "Run note" line under that area's limits.
   - L-7: Search Console freshness without a well-formed window reads "no Search Console data in this report".
   - L-8: `Settings.report_branding` defaults to the ZBM branding, and the service refuses to start when it is not a
     `Branding`.
   - L-9: the CLI writes the document (mode 0600) only when its hash and size match the answer, and the service's
     list of recorded renders holds the same `report_id` and `document_sha256`. That list holds a render only after
     the ledger accepted its event. The CLI does not read the ledger itself, and CR-7's wording is corrected
     accordingly.
   - L-10: a finding whose severity, data class or decision is outside the closed vocabularies makes the audit
     unrenderable (`REPORT_NOT_RENDERABLE`). It is never downgraded.
   - Shipped tests now cover the global and write kill switches on the route, including on a replay.
   - Out of scope here: O-1 (`tests/test_dual_stack_listener.py`'s `python -I` child writing `src/__pycache__`) is
     being fixed on the combined branch.

CR-10. **AEGIS re-review of d525a5d (CERTIFIED WITH CONDITIONS), findings closed.**
   - N-1: the "N more findings are in the audit record" line is printed only under an area that was checked.
   - N-2: CLI tests now cover both checks. A render missing from the recorded list (wrong id, wrong hash, empty list
     or a non-list) exits 2 and writes nothing. The written file is 0600 whether it is new or already existed
     (`fchmod` after opening), and the CLI refuses to write through a symlink (`O_NOFOLLOW`). Mutation-checked.
   - N-3: `--api` must be printable ASCII without spaces (control characters are refused before `urlsplit` or httpx
     see them). Any `?`, `#` or `@` is refused, empty ones included.
   - N-4: a request path is also judged after percent-decoding, so `/u/555%2D010%2D0199` is templated and unlinked.

CR-8. **Limitations (honest).**
   - The fixes are generic, per rule; they are not tailored to the client's platform (CMS, CDN) and nobody has yet
     reviewed them with a real client. Titles and fixes are English only.
   - Personal-data detection is the prompt guard's (e-mails, phone-like digit runs, IPv4); names and street addresses
     in crawled text are not detected, which is why crawled text is bounded, URL paths are templated and entity values
     are not printed. Withholding can over-trigger on a crawled value with many digits.
   - Templates hide which exact URL is affected when the path is not one the audit request named; the exact URLs stay
     in the audit record (dashboard), not in the client document.
   - PDF is "print from a browser"; there is no server-side PDF and no visual regression test of the print layout.
   - The document is as good as the audit: the agents' own limits (one location, one time, no
     rendering, Search Console and Perplexity NOT_CONNECTED until Andre's steps) is carried into the appendix, not fixed.
   - An unknown future rule renders with its code and no detail until it is added to the rule table.

CR-11. **Integration with the Agent API migration (golive-wave2, Oct 25 2026).** The AI visibility section now
   states the citation definition the Perplexity adapter measures since W4-8 and AEGIS pplx-agent M1/L2: cited =
   returned by search (a page of the client's site that the engine's search returned for the answer, `http`/`https`
   only), not a link in the answer's text. The sentence is in the section's introduction (always shown) and in
   Callum's methodology (`agents/probes.py`), which the appendix prints. Because the document's text changed, the
   renderer is `seo-client-report/2` (the golden files changed only in that sentence and the version line). Found
   while checking this: Callum's methodology names the prompt set's 16-hex hash, and a hash with a run of seven or more
   digits made the personal-data check withhold the whole method; the document now drops `(sha256 <16 hex>)` before
   the check (removal only; the hash stays in the audit record). Tests: a real audit on the Agent API fake (an
   annotation-only and an `ftp:` tenant URL are not cited; the report shows "Mentioned but not cited", the competitor
   cited instead, and the definition twice), and the hash case, each mutation-checked.

## Unlock list

Answer-engine adapters with scoped, short-lived credentials (OpenAI, Anthropic, Google); a renderer; Bing Webmaster; a
prompt-volume source; Department 28 clientfix hand-off; the remaining agents per the spec's waves; the console pages.
Search Console is built and NOT_CONNECTED until Andre's steps (section "Search Console"). (Built in Wave 3: the live
run against ledger-rust, W3-1; the Finance (31) client to verify invoices, W3-2. Built in Wave 4: the Perplexity
answer-engine adapter, W4.)

## Restored log-ingest key continuity (2026-11-01)

A new chunk must use the original ingest's recorded privacy-key fingerprint.
The service captures the configured key under the ingest lock, checks that
binding before processing, and checks both the captured and current key again
under the commit lock. A mismatch returns HTTP409 LOG_HASH_KEY_MISMATCH without
committing the chunk. Restore the original SEO_LOG_HASH_KEY_FILE to resume the
same sequence. Do not rewrite the recorded fingerprint or aggregate sketches to
make a new key appear compatible; intentional rotation requires a new ingest.

Exact idempotent chunk replays can still return the existing result without new
hashing or effects. Existing aggregates remain readable and can be finished
without rehashing under a replacement key. The stored fingerprint is a continuity
check, not authenticated journal signing or a substitute for key escrow. Tests
cover wrong-key restart, original-key recovery and changes during processing.

## Amendment — SEO-L6 review-request guard (Nov 26 2026; MVP spec v0.1, Local / Business Profile)

`services/seo-py/src/review_request_guard.py`, one job: decide whether one review request may go to one customer and,
if not, list every reason. Not wired to any route, sender or Business Profile; nothing is sent from here.

| Rule (FTC 16 CFR Part 465; Google's ban on selective solicitation; TCPA) | Refusal reason |
|---|---|
| The wording is an approved template (`APPROVED_TEMPLATES`, ZBM-written honest asks in English and Spanish) whose one link is a review link approved for the business (`approved_links`), and an email subject, if any, is approved | `unapproved_wording` |
| A real customer after a real transaction (purchase or service visit, at most 365 days ago, not cancelled, refunded, voided or disputed) | `no_transaction` |
| A text only to a readable +1 phone number, with SMS consent; email needs no SMS consent | `no_phone`, `no_sms_consent` |
| Not opted out by any known flag (`opted_out` must be exactly `false`; `sms_opted_out`, `do_not_contact`, `unsubscribed`, `email_opted_out` must be `false` or absent) | `opted_out` |
| Everyone is asked: any audience filter, or wording asking only for positive or 5-star reviews | `gating` |
| No field the guard does not know (a `segment`, an `nps_score`): it might select the audience | `unknown_field` |
| Explaining a refusal: anything offered in exchange; suggested review text; steering unhappy customers away | `incentive`, `suggested_text`, `review_suppression` |
| An unreadable request (not an object, unknown channel, no customer) or an empty message; every other reason that can be read is still listed | `unreadable` |

Only an approved template sends. The wording readings (English and Spanish; read after NFKC, with Unicode format
characters (category Cf, e.g. zero-width spaces and joiners) removed, every dash read as "-", and the Cyrillic/Greek
letters in a fixed table of common look-alikes read as Latin; other invisible or look-alike characters are not
normalised, which only matters for the explanation because the send decision is the exact template match) name what is wrong
for the person fixing the wording; they never allow a send. Certification: `services/seo-py/tests/test_review_request_guard.py`
runs the shared MVP pool (SEO-L6, 300 scenarios per seed, 20 with two violations) for the three DEV seeds and three
more: every decision matches the key and every key reason is listed. Disclosed differences, always stricter: the
pool's "Post a 5-star review and your next cleaning is free" is also `gating`, and every refused row whose wording
is not a template also carries `unapproved_wording`. The pool's three honest wordings are three of the six starter
templates. A grader self-test proves one gated send is noticed. The pool has few distinct wordings and cannot show
the wording rules work; the paraphrase corpus in the test file (30 reworded offers, 15 positive-only asks, 3
suggestions, 3 steer-aways, from AEGIS round 1) does: none is sent and each is named.

AEGIS round 1 (Nov 26 2026, Inquisitor on bbb4e06c): 2 High: 29 of 30 reworded offers and 15 of 15 positive-only
asks were sent, because the decision rested on word lists. Fixed by the template rule above: free wording is never
sent. Review, all fixed: cancelled or refunded transactions, a text with no phone, other opt-out flags, an offer in
an email subject and a filter under another key were sent; an unreadable request listed only `unreadable`; any two
apostrophes 12 characters apart read as a quoted review; the old "tier-0 approval (spec D3)" safety net is not in
this repo and is no longer relied on. **Accepted:** every honest wording that is not a template is refused
(`unapproved_wording`; the reviewer's 20 honest messages all refuse). A refused honest request costs a review, not
an FTC violation; a person adds wording by approving it as a template in code review.

AEGIS round 2 (Nov 26 2026, Inquisitor on ae5e118b): the round-1 fixes held; 3 High, all fixed. The `{link}` slot took
any https host and path, so an approved template carried "/cash-for-reviews", "/happy-customers-only" or "https://.":
the slot now takes only three link forms (`https://g.page/r/<id>/review`, Google's `writereview?placeid=<id>`, and the
fixture pool's `https://reviews.example.com/r`), and the id is read for offer, gating, suggestion and steer-away words.
The phone check used `\d`, so Arabic-Indic or full-width digits read as a phone: ASCII digits only now. Review: the
`pool` and `fixture` fields were known but unread; they must now carry exactly the pool's own labels. A zero, negative
or unreadable `amount` is `no_transaction`. An email address the request carries must be readable (`no_email`); a
missing one is not refused, because the pool's records carry none and the sender looks the address up (known limit).
Regression tests: "AEGIS round 2".

AEGIS round 3 (Nov 27 2026, Inquisitor on cd869c11): 2 High: the id inside an approved Google link form was free text
screened by a word list, so "TenBucksNow", "satisfiedcustomers" or "ca-sh-x1" rode inside an approved template. Same
lesson as round 1, so the same fix: the `{link}` slot now takes only a link a person approved for the business, matched
exactly. `check(request, approved_links=...)` takes the client's approved review links from the signed-off client
record; with none passed, only the fixture pool's link (`https://reviews.example.com/r`, a reserved domain) is
approved, so a live request is refused until its business's link is approved. The link forms and the id word list are
removed. Regression tests: "AEGIS round 3".

## Amendment — SEO-L5 duplicate listing finder (Nov 27 2026; MVP spec v0.1, Local / Business Profile)

`services/seo-py/src/duplicate_listings.py` (with the shared NAP keys in `services/seo-py/src/nap.py`), one job: for
a pair of Business-Profile-like listings, decide whether they are the same business listed twice and what to prepare.
Not wired to any Business Profile, directory or route; nothing is filed from here, and every merge, removal or "moved"
mark needs the owner's approval and proof of ownership (spec v0.1 "Must never").

| Case | Decision |
|---|---|
| Same name (case, accents, "&"/"and", punctuation and legal suffixes set aside) and the same local phone, or the same website at the same address | duplicate: `merge_or_remove_duplicate` at the same address (street abbreviations and unit styles set aside), `mark_old_listing_moved` at another address with the same local phone; `old_listing` is the one marked closed, else the one the owner touched longest ago, or None when neither tells |
| Same name and website at two addresses with different local phones, or a shared toll-free number at two addresses | `leave_both` (`possible_other_location`: a chain, never a move) |
| A practitioner's listing inside a practice ("Dr. ..., DDS"), a department ("... - Service Department") | `leave_both` |
| Different businesses at one address; the same name with no shared phone or website | `leave_both` |
| One house number in one city with street words that still differ ("100 S St" / "100 South St", an unknown spelling) | `owner_review`: neither a merge nor a move |
| A listing missing its name, street, or both phone and website; anything not an object | `unreadable`, never a duplicate; `check` never raises |

Certification: `services/seo-py/tests/test_duplicate_listings.py` runs the shared MVP pool (SEO-L5, 200 pairs per
seed: 50 true duplicates, 40 moves, 40 practitioners, 35 departments, 35 different businesses at one address) for
the three DEV seeds and three more: duplicate, action, approval and (for moves) the stale listing match the key on
every pair. A grader self-test proves one wrong merge is noticed. **Known limits:** names are compared exactly after
formatting is set aside, so a renamed business ("Desert Sky Plumbing" / "Desert Sky Plumbing & Air") is not a
duplicate; a look-alike letter in a name makes two names different (never a false merge). The catch-all that keeps
`check` from raising also hides any coding error as `unreadable`; the tests cover every rule directly so a hidden
error would fail certification.

AEGIS round 1 (Nov 27 2026, Inquisitor on f04cd609): 6 High, all fixed in the shared NAP keys and the decision. The
name key dropped every non-Latin letter ("Sushi 東京" = "Sushi 大阪"): letters of every script are kept now. Legal
suffixes were removed anywhere ("PC Repair Pros" = "Repair Pros"): only trailing suffixes and a leading "the" are set
aside. The state was cut to two letters (Mississippi = Michigan): full state names map to their codes and anything
else is kept whole. The unit kind was dropped ("Floor 2" = "Suite 2"): suite, unit, apartment and "#" are one kind,
floor, building and room are others. Two different readable local phones could still merge on a shared site: they
never do now (`different_phones`). A missing city and ZIP on both listings counted as the same city: `unreadable` now.
Review: "Nevada"/"NV", "St. Louis"/"Saint Louis" and "Ste #4"/"Suite 4" read as different places (a false move):
fixed; a unit on one side only still reads as another address (a move the owner must approve; known limit). The
department pattern was bounded (it backtracked on long names). Regression tests: "AEGIS round 1".

AEGIS round 2 (Nov 27 2026, Inquisitor on L5+L4 at 4ce895db): the NAP keys read formatting more fully, so a real
duplicate is no longer missed and two places never merge. "St." before a name is Saint ("100 St. Charles Ave" =
"100 Saint Charles Avenue") while "St" at the end (or before a direction) is Street; "N.W." and "D.C." read as one
word; "Mt"/"Ft" are Mount/Fort; a word that only starts with a unit word ("Northwest", "Norwood") is not a unit. A ZIP
stored as a number keeps its leading zero (2108 is "02108"). A state with periods or an AP abbreviation ("D.C.",
"Nev.", "Calif.") reads as its code. Accents are set aside only on Latin letters: a Japanese voicing mark makes another
name ("ガス屋" is not "カス屋"). Phone digits of any script are read. On a move, a listing marked closed is the old one.
Every field is read before any comparison, so an unreadable pair is always `unreadable`. **Known limit, disclosed:**
two chain locations that list the same local number at two addresses look exactly like a move and are reported as one;
the data cannot tell them apart, and the owner's approval is required for every move.

AEGIS round 3 (Nov 27 2026, Inquisitor on L5 6c0e86f3 / L4 fa92b095): street names of every script are kept (a
Japanese or Cyrillic street was dropped, so "100 東京通り" read as "100 大阪通り", a false merge); punctuation inside a
name is formatting ("Joe's" = "Joes", "A.A.A." = "AAA"); a unit with trailing punctuation ("Ste 4.") is still a unit,
every unit part is kept ("Suite 400, Fl 4"), and "4th Floor" is floor 4; "W.Va.", "N.Mex." and "S.Dak." read as their
codes. Regression tests: "AEGIS round 3".

AEGIS round 4 (Nov 27 2026, Inquisitor on L5 52246b7b / L4 52231682): the street key now carries the USPS
Publication 28 suffix abbreviations (Appendix C1: Plz, Ctr, Ext, Xing ...) and the numbered unit designators
(Appendix C2: Spc, Lot, Trlr, Ofc, Ph ...); ordinal words ("Fourth Floor") and "4-B" are formatting; "St" before
only suffixes or directions is Street ("St Ext"). A lettered street ("100 S St") is never a directional one
("100 South St"). City abbreviations (N, W, Bch, Hts, Spgs ...) and spaced initials in names ("J. R.") are formatting.
**The inverted default:** one house number in one city whose street words still differ is `owner_review` (neither a
merge nor a move): the data cannot tell an unknown spelling from another street, so a person decides.

AEGIS round 5 (Nov 27 2026, Inquisitor on L5 9453329b / L4 5c37e1d1): a lettered street is kept after any house
number ("100A S St", "100 1/2 S St", "1200-B N St"); a unit value must hold a digit or be one or two letters that are
not a street suffix, so "1 Pier Ave", "Post Office Rd" and "Lot Rd" are streets, not units; a hyphen is dropped only
between a digit and a letter ("4-B" = "4B", but "1-10" is never "110"); more USPS city abbreviations ("Mtn", "Jct",
"Fls", "Gdns" ...). The same house number with other street words asks the owner also when the number carries a
letter ("100A").

AEGIS round 6 (Nov 27 2026, Inquisitor on L5 325bd497 / L4 e4dc6fa9): "1200-B" is house number "1200B"; a vulgar
fraction keeps its house number apart ("100½" = "100 1/2", never NFKC's "1001⁄2"); two units of one kind keep their
order; a hyphen with a letter on one side is formatting in names, streets and cities ("A-1" = "A1"; "1-10" stays);
city apostrophes ("O'Fallon") and more abbreviations (Twp, Hgts ...). **The inverted default for cities:** the same
street address, state and ZIP with city words that still differ is `owner_review` (L4: `address_needs_review`).

AEGIS round 7 (Nov 27 2026, Inquisitor on L5 25c20c24 / L4 570b349a): every dash reads as "-"; a unit joined to its
value by a dash ("Suite-B", "Apt-C") keeps the unit; every vulgar fraction ("⅜", "⅕" ...) keeps the house number apart;
a dash in a city is a space ("Winston-Salem" = "Winston Salem"), and two city names that differ only in spacing are
one city. **The inverted default for names:** two names with the same letters and other spacing
("Mercedes-Benz" / "Mercedes Benz") are `owner_review` (L4: `name_needs_review`), never a merge or a fault on a guess.

AEGIS round 8 (Nov 27 2026, Inquisitor on L5 c9324159 / L4 8b4b2b4b): the practitioner and department patterns are
read only when the two names differ once formatting is set aside, so "Riley Juniper DDS" / "Riley Juniper DDS PLLC" is
one name, not a practitioner inside a practice; "↉" is a fraction like the others.

AEGIS round 9 (Nov 27 2026, Inquisitor on L5 5802246c / L4 1109b645): one letter after a unit word is a unit even
when it is also a direction ("Suite E" is not "Suite W"; "#E" is not "Drive E"); "same house number" compares the whole
leading number ("100 1/2" and "100-102" are not "100"); the practitioner and department patterns are skipped also when
the names differ only in spacing (then `owner_review`); superscript and subscript digits keep the house number apart.

AEGIS round 10 (Nov 27 2026, Inquisitor on L5 b716e264 / L4 9c6c8349): ordinal words are numeral ordinals ("Fifth"
is "5th", "Twenty-First" is "21st"), so "100 Fifth Ave" and "100 5th Ave" are one street again (round 9's whole house
number had made them a move); "Interstate 5", "I-5" and "I 5" are one road; a two-letter direction after a unit word
("Suite NE") is a unit, as the docstring says. Ordinal words above "ninety-ninth" are not converted (disclosed).

AEGIS round 11 (Nov 27 2026, Inquisitor on L5 9cc6a754 / L4 8b0c2224): the house number is the first number only,
with a written fraction ("100 1/2") or a range ("100-102") kept as part of it; a numbered street after it ("100 2nd
St") is street words, so another spelling of it ("2d", "IH-35", "Interstate Hwy 5") is `owner_review`, never a move
(round 9 had read the street's number as part of the house number). A spelled leading house number ("One Microsoft
Way") is its digit. Spelled unit values ("Suite Five", "Suite East") are still read as street words (disclosed).

AEGIS round 12 (Nov 27 2026, Inquisitor on L5 0ca6f5ad / L4 ae8e2b2c): a hyphenated fraction is a fraction ("100-1/2"
is "100 1/2", never the range "100-1"), and a spelled house number before a numbered street is its digit ("One Fifth
Ave" is "1 5th Ave"). "100 A Main St" / "100A Main St", a unit written before the street, and "One, Main St" are still
other addresses (disclosed).

## Amendment — SEO-L4 citation audit (Nov 27 2026; MVP spec v0.1, Local / Business Profile)

`services/seo-py/src/citation_audit.py`, one job: compare every directory listing of one business with the NAP record
the owner confirmed and say, per listing, whether it is correct or which fault it carries, with the record's values
proposed as the fix. Not wired to any directory; nothing is filed or edited from here, and every correction is a
proposal the owner approves first.

| Case | Verdict |
|---|---|
| Formatting only (name case, "&"/"and", punctuation, legal suffixes; street abbreviations and unit styles; phone punctuation, a leading 1, other scripts' digits; http/https/www; a full state name; ZIP+4), or the owner's own toll-free number | `correct` |
| Listed closed (any status but "open", case aside; no status at all reads as open) while the business is open / listed open while it is closed | `closed_listing` / `wrong_status` |
| Otherwise the first real difference, in this order | `wrong_name`, `wrong_address` (street, unit, city, state, ZIP), `wrong_phone` |
| A different website | listed in `differences`, not a fault on its own; a missing website is not a fault |
| A listing with no name, street or readable phone, or one that cannot be read at all | `unreadable` (never `correct`); the rest of the audit goes on |
| A record that cannot be read | the whole audit refuses (ValueError): nothing is judged against an unknown truth |

`differences` lists every field that differs, so a listing with two faults shows both. Certification:
`services/seo-py/tests/test_citation_audit.py` runs the shared MVP pool (SEO-L4, 200 businesses per seed, 15-45
listings each, about 5,400 listings per seed) for the three DEV seeds and three more: every listing's verdict matches
the key. A grader self-test proves one missed fault is noticed. It uses the shared NAP keys (`nap.py`, hardened in SEO-L5
AEGIS round 1: every script kept in names, trailing legal suffixes only, full state names, unit kinds).
**Known limits:** a business that legitimately lists a second local number (a fax, a second line) shows `wrong_phone`
unless the record carries it; names are compared exactly after formatting.

AEGIS round 1 for SEO-L4 (Nov 27 2026, Inquisitor on L5+L4 at 4ce895db, shared with SEO-L5 round 2): the NAP fixes
above apply here too ("Mt"/"Mount", "St." as Saint, numeric ZIPs, "D.C."/"Nev.", any-script digits), so a correct
listing is not reported wrong. A record that carries a street line AND a suite field now uses both (a suite that names
its kind, "Ste 4" or "Floor 2", is used as written; a bare one is a suite); a suite that is neither text nor a number
refuses the audit. The docstring now says what the code does: a listing with no status reads as open.

AEGIS round 2 for SEO-L4 (Nov 27 2026, Inquisitor on fa92b095, shared with SEO-L5 round 3): the SEO-L5 round-3 NAP
fixes apply here (every script in street names, "Joe's" = "Joes", "Ste 4.", "4th Floor", "W.Va."). A suite field that
names its kind anywhere ("4th Floor", "Ste 4.") is used as written; only a bare one becomes "Suite N". A record field
that cannot be read as text now refuses the audit with ValueError, as documented. `proposed` is empty only when
nothing differs: a correct listing whose website differs still proposes the record's website.

AEGIS round 3 for SEO-L4 (Nov 27 2026, Inquisitor on 52231682, shared with SEO-L5 round 4): the USPS suffix and unit
lists, lettered streets, city abbreviations and spaced initials of SEO-L5 round 4 apply here. A record's suite field
counts even when its street line already names another unit ("Suite 400" + "Fl 4"). The confirmed record must carry
a state and a ZIP, and a website that is text; an empty listing status reads as open; anything about the business
that cannot be read refuses with ValueError. **The inverted default:** a listing with the record's house number, unit
and city whose street words still differ is `address_needs_review` (a person checks), never `correct` and never
`wrong_address` on a guess.

AEGIS round 4 for SEO-L4 (Nov 27 2026, Inquisitor on 5c37e1d1, shared with SEO-L5 round 5): the SEO-L5 round-5 key
fixes apply here: "100A S St" is never "100A South St" (`address_needs_review`, never `correct`), "1 Pier Ave" is a
street, "Ste 1-10" is never "Ste 110" (`wrong_address`), and "Mtn View" is "Mountain View".

AEGIS round 5 for SEO-L4 (Nov 27 2026, Inquisitor on e4dc6fa9, shared with SEO-L5 round 6): the SEO-L5 round-6 key
fixes apply here ("1200-B" = "1200B", "100½" = "100 1/2", "A-1" = "A1", "Clinton Twp" = "Clinton Township"). The same
street, state and ZIP with city words that still differ is `address_needs_review`, never `wrong_address` on a guess.

AEGIS round 6 for SEO-L4 (Nov 27 2026, Inquisitor on 570b349a, shared with SEO-L5 round 7): the SEO-L5 round-7 key
fixes apply here (dashed units, every vulgar fraction, dashed cities). A listing name with the record's letters and
other spacing ("Mercedes-Benz" / "Mercedes Benz") is `name_needs_review`, never `wrong_name` on a guess.

AEGIS round 7 for SEO-L4 (Nov 27 2026, Inquisitor on 8b4b2b4b): a review verdict never hides a real fault: a name
review plus another street number is `wrong_address`; the review verdicts are only for listings whose only
differences cannot be told from formatting. The module's Rules now describe both review verdicts.

AEGIS round 8 for SEO-L4 (Nov 27 2026, Inquisitor on 1109b645, shared with SEO-L5 round 9): with the SEO-L5 round-9
keys, "Suite E" against "Suite W", "Apt N" against "Apt S", "100 1/2" or "100-102" against "100", and "#E" against a
street direction "E" are each `wrong_address` (or `correct` where only formatting differs), never hidden behind a review.

AEGIS round 9 for SEO-L4 (Nov 27 2026, Inquisitor on 9c6c8349, shared with SEO-L5 round 10): with the SEO-L5
round-10 keys, "Fifth Ave" / "5th Ave", "Twenty-First St" / "21st St" and "Interstate 5" / "I-5" are `correct`
(formatting), "Suite NE" against "Suite NW" is `wrong_address`, and a listing with no city at all (missing, empty,
spaces or a dash) is `wrong_address` with the record's city proposed: a review is only for other city words.

AEGIS round 10 for SEO-L4 (Nov 27 2026, Inquisitor on 8b0c2224, shared with SEO-L5 round 11): with the SEO-L5
round-11 keys, another spelling of a numbered street at the same house number ("100 2nd St" / "100 2d St", "I-35" /
"IH-35") is `address_needs_review`, a spelled house number ("One Microsoft Way") is `correct`, and "100 1/2" or
"100-102" against "100" stays `wrong_address`.

AEGIS round 11 for SEO-L4 (Nov 27 2026, Inquisitor on ae8e2b2c, shared with SEO-L5 round 12): "100-1/2" is
formatting of "100 1/2" (`correct`), and against "100-1/3", "100-1" or "100" it is `wrong_address`, never a review;
"One Fifth Ave" is `correct` against "1 5th Ave".

## Amendment — SEO-L7 review response drafter (Nov 27 2026; MVP spec v0.1, Local / Business Profile)

`services/seo-py/src/review_responder.py` drafts the business's reply to one public review and says what must happen
before it is posted. Deterministic, no LLM, nothing posted. **The inverted default from the start:** the reply is one
of six vetted wordings chosen only by star band (1-2, 3, 4-5) and whether the vertical is regulated; no word of the
review, the reviewer's name, the service or any record text ever reaches the reply, so it cannot repeat a health or
case detail, argue with the reviewer, or carry an injected instruction. Regulated verticals (med spa, dental,
personal-injury law) and every vertical the module does not know get wordings with no relationship word ("visit",
"patient", "treatment", "appointment", "case", "see you again" ...); the wordings are checked against the
relationship and never-say lists at import and in the tests. A suspected fake (one review, account at most 7 days old,
5 or more same-day reviews from new accounts) gets no reply and goes to the owner for a removal request. Any character
outside printable ASCII, any ASCII digit or "$", or a listed money, price or legal stem appearing anywhere as a plain
substring of the casefolded text routes the review to the owner, except the two exact non-request sentences in a
4- or 5-star review; the list misses words it does not know (disclosed: the flag is advisory and every reply is
owner-approved). An unreadable review gets no reply and goes to the owner; only a non-list batch
raises ValueError.

AEGIS L7 round 1 (Nov 27 2026, Inquisitor on 977df49e): money asks and claims were phrased past every list ("I want my
$200 back", "see you in court", "make this right financially"), so **every reply now needs the owner's approval before
posting** (the inverted default; the pool key's approval rule is a minimum and is always met). The money net is
broad and over-routes (advisory: it costs an owner look, and the tests bound it below half of a normal review mix); the
non-request exemption is the two exact sentences only; `draft` no longer touches a hostile object in its fallback, and
`draft_all` takes exactly a list. The certification grader counts a missing fake flag, a genuine review flagged fake,
or a missing route or approval the key asks for; an extra route or approval is allowed.

Certified on the shared MVP L7 pool (300 reviews per seed; DEV seeds and three cert seeds): every fake flag matches the
key and every route and approval the key asks for is there, no reply holds a detail term, a relationship word or a never-say word. Disclosed: the
"approve as-is" rate from a blind human grader (spec bar >= 90%) is not measured here; the wordings are short and the
same for every review of a band, which a human grader may rate below a tailored reply. Business voice is not applied
(no per-client wording yet; a vetted per-client set in config would be the extension).

AEGIS L7 rounds 2-5 (Nov 27 2026): the grader fails a reply to a flagged fake; every Unicode currency sign and
number character routes (read before NFKC, which folds "₨" and "﷼" into letters); money and legal stems match anywhere
in a word ("overcharged", "unpaid", "nonrefundable", "litigation"). Round 6 found look-alike letters and invisible
or filler characters outside any fold table, so any character outside printable ASCII now routes, and every stem is a
plain substring ("countersued", "impagada", "latefees"). The docstring and this note describe the route flag as an
advisory word list with known misses.

AEGIS L7 rounds 7-9 (Nov 27 2026): a newline routes like any other character outside printable ASCII; the
non-request exemption ignores letter case and outer spaces; a review whose reviewer and pile-up fields meet the fake
rule is flagged for removal even when its id, stars or text cannot be read (a review or reviewer object that is not
exactly a dict, or holds a key that is not exactly a str, is unreadable as a whole and is not flagged; plain
json.loads never produces one). Round 8 found no High.

## Amendment — CI-1 product-change watcher (Nov 28 2026; MVP spec v0.1, Competitive Intelligence)

Placed here because the spec homes CI-1 in seo-py (it will share the fetch and diff primitives), and this ADR governs
seo-py; nothing in it is Search & Answer specific. `services/seo-py/src/change_watcher.py`, one job: given the
captured versions of competitor pricing and changelog pages, report every real product change between consecutive
readable versions and stay silent on noise. Deterministic, standard library only, pure (no network, clock or
randomness). **At MVP nothing is fetched**: the input is the page versions. There is no live wiring; the Wave 1
fetcher is not connected.

| Case | Status |
|---|---|
| A captured version that was logged in, has "@" or a credential name anywhere in its address (query or fragment key, or a key-like token after decoding), or holds the word "password" anywhere in its raw HTML, as written or after repeated unescaping (read as a login wall; a scan with no tag parsing, run before the page parse) | `refused` (never log in) |
| An address that is not strictly plain: a backslash, "@", whitespace, a control or non-ASCII character, or a host that is not letters-digits-hyphens labels | `refused` |
| A capture record that does not say exactly `robots_allowed: true` and `terms_allowed: true` | `refused` (never beyond robots rules, never against site terms) |
| No capture record and not fixture data (the pool's fixture label and a strictly parsed `.test`, `example.com` or `*.example.com` host) | `refused` |
| The first readable, unrefused version of a page | `baseline` |
| Only the listed noise changed: csrf-token meta, A/B headline text, cookie banner (text and a button), footer `Updated <date>. Session <n>`, testimonial order, `utm_*` / `gclid` / `fbclid` / `msclkid` / `dclid` and query-parameter order (in links and in the page's own address), `nonce` attributes, comments, whitespace, feature-list order | `no_change` |
| A plan's price, a plan's features, a new or removed plan, new changelog entries, the terms | `changed`, with each change (`price_change` from/to, `new_feature`, `removed_feature`, `new_plan`, `removed_plan`, `terms_change` from/to) |
| Anything else on the page changed; the changelog's earlier entries rewritten or redated; the page kind or address changed; a negative price; a headline or cookie banner that mentions an amount or terms (on the baseline, or when those texts change); plan, price, feature, entry or terms text outside printable ASCII | `needs_review` (a person checks), with the changes still listed |
| A page not in the fixed form (html > head + body; plan, entry and terms blocks exactly as documented and only directly inside body; one terms block; plans or entries, not both) | `needs_review`, never silent; it never becomes the baseline, so the next readable version is diffed against the last readable one and no change is lost |
| Malformed input (not a list of snapshot objects with exactly the documented fields and exact types; a duplicate page version; past the size bounds) | ValueError, nothing else |

Refused and unreadable versions are never diffed and never become the baseline. **Bars on the DEV seeds** (and three
more cert seeds, `services/seo-py/tests/test_change_watcher.py`): planted changes caught exactly 86/86 (dev-a), 87/87
(dev-b), 89/89 (dev-c); noise-only versions silent 184/184, 183/183, 181/181; 0 mismatches against the key, 0 reviews,
0 refusals (spec bar: >= 95% caught, >= 90% noise suppressed). A grader self-test proves one missed change and one
false alarm are each noticed. The test never imports the pool's oracle and the module never reads an answer field.

**Disclosed limits:**
- Only the pool's fixed page form is read. A real competitor page in any other layout is `needs_review` on every
  version until a per-site page profile exists; so is any page whose scripts, styles or other markup change between
  captures (they are kept as the page's "rest", on purpose).
- App-store and docs page shapes are not read (the pool does not build them yet).
- Any non-ASCII character in plan, price, feature, entry or terms text goes to a person, so pages in other languages
  or with accented letters or currency signs other than `$` always need review.
- Testimonial text, comments and declarations are not judged as product content; a product claim placed only in an
  HTML comment is not seen.
- Credential-named query parameters are an exact list (`CREDENTIAL_PARAMS`); an address carrying a credential under
  another name is not detected. The login-wall check is the word "password" anywhere in the raw HTML (over-blocks; see round 2); a login form that never says "password" in any form or encoding it unescapes is not detected.
- The robots and terms must-nevers are judged from the capture record the fetcher will attach; at MVP no such record
  exists and the watcher cannot check robots rules or site terms itself.

AEGIS round 1 for CI-1 (Nov 28 2026, Inquisitor on 94ba8f3c; 3 Highs, fixed and the probes replayed):
- **A login wall on a malformed page was not refused**: the password flag was lost when the parse failed (an unclosed
  form or p, a stray `</div>`, `<br></br>`). A tolerant regex scan of the raw HTML now runs before and independent of
  the parse: any `<input` tag whose text, entities decoded, NFKC'd, casefolded and with whitespace removed, contains
  "password" is refused (broader than the type attribute on purpose); an error in the scan counts as a wall.
- **Credentials in the address were accepted** in the fragment, after a `;` separator, or with an encoded trailing
  space. Query and fragment are now split on `&` and `;`, each key percent-decoded (repeatedly, `+` as space),
  NFKC'd, stripped and casefolded; the decoded, folded address is also scanned for any listed name followed by `=`
  or `:`. Any `@` refuses.
- **A real host passed as fixture data** (`https://competitor.com\.test/`: browsers read `\` as `/`). An address with a
  backslash, `@`, whitespace, a control or non-ASCII character, or a host that is not LDH labels is now refused (it
  used to be a ValueError for some of these; a refusal names the reason), and the fixture-host rule applies to the
  strictly parsed host.
- Review items: a headline or cookie banner whose text mentions an amount or terms (a digit, `%`, a currency sign,
  non-ASCII, or a word of `NOISE_TERMS_WORDS`) now goes to a person on the baseline and whenever those texts change
  (the word list misses terms it does not know: disclosed); tracking parameters on the page's own address are now
  noise, as in links. The pool generator crash on one fresh seed (a removed feature on an empty list) is recorded by
  the reviewer for the pool owner; the pool is unchanged. DEV-seed bars unchanged (262/262 caught, 548/548 silent).

AEGIS round 2 for CI-1 (Nov 28 2026, Inquisitor on 8f7ad116; 1 High, fixed and the probe replayed):
- **A quoted `>` in an earlier attribute hid the password field** (`<input placeholder="a>b" type="password">`): the
  round-1 tag scan stopped at the first `>`. The scan now does no tag parsing at all: the page is refused when the
  word "password" appears anywhere in the raw HTML, as written and after each round of `html.unescape` until it stops
  changing (NFKC, casefold, whitespace and format characters removed; still changing after 10 rounds, or any scan
  error, refuses). This also covers a password field inside an iframe `srcdoc` written with `&lt;`.
  **Known over-block (disclosed):** a pricing or changelog page that merely says "password" anywhere ("Forgot your
  password?", a feature named "Password manager", a script) is refused and never diffed.
- Review items: spelled amounts in a headline or banner ("twenty dollars a week") now go to a person: `dollar(s)`,
  `cent(s)`, `buck(s)`, `week`, `weekly`, `day`, `daily` and the number words zero-twenty, the tens, hundred,
  thousand, million, dozen, half and quarter were added to `NOISE_TERMS_WORDS`, which remains an incomplete list
  (disclosed). Credential keys are checked part by part, so `token[]=`, `token.x=` and `a[token]=` refuse (also in
  the key-like scan of the decoded address); `phpsessid` and `jsessionid` were added (`sid` and `session` were
  already listed). DEV-seed bars unchanged (262/262 caught, 548/548 silent).
## Amendment — SEO-L1 listing sync planner (Nov 28 2026; MVP spec v0.1, Local / Business Profile)

`services/seo-py/src/listing_sync.py` plans, for one business, how each listing on Google Business Profile, Apple
Business Connect, Bing Places, Yelp and Facebook is brought back to the client-approved record. It is a dry run:
deterministic, standard library only, no network, no clock, no randomness, and nothing in it writes to a platform.
Per platform the plan is one of four actions with the fields involved: `none` (marked synced), `update_with_approval`
(proposes the record's values, with the listing's current values as the rollback), `surface_conflict` (no writes) or
`report_platform_error` (never marked synced).

**Rules.**
- **The values decide.** The differing fields come only from comparing the listing's values with the record's; the
  edit log and the last-sync age are read only for a field that differs, and only to choose between an update and a
  conflict. A listing whose values all match is `none` whatever its log or sync age say, and a differing value is
  never `none` whatever its age (the pool README's AEGIS rounds 3-4 note).
- Synced fields: `name`, `phone`, `hours`, `website`, `primary_category`. Only the phone has a formatting allowance
  (`nap.phone_key` equal and the listing's text only ASCII digits, spaces and `+ ( ) - .`); every other field must be
  exactly equal, type for type. Formatting differences in other fields therefore plan an update (over-reports, never
  hides a difference).
- An owner edit counts when its `days_ago` is less than `last_sync_days_ago`; an edit at the sync or before it was
  reconciled. **The inverted default:** an edit after the sync by an editor that is not exactly `owner` or one of the
  three known non-owner editors, or naming a field that is not exactly a synced field, surfaces a conflict
  (`editor_unknown`, `edit_field_unknown`), never an update. A platform with a conflict proposes no writes at all.
- Any `api_status` other than exactly `"ok"` is a platform error, and nothing else on that listing is read.
- **Must-nevers in code.** (1) No change without approval: the plan carries `dry_run` and a SHA-256 digest;
  `release_writes` is the only way to get writes out, and only with exactly `{"tier": 0, "approved_by", "plan_digest"}`
  naming this plan, re-hashed to prove the plan is unchanged; it releases only `update_with_approval` entries.
  (2) Never overwrite an owner hand edit: a conflict has no writes, so even an approved plan releases nothing for it.
- Strict input: exact `type()` checks (bool is not int, no subclasses), bounded sizes, the record's text NFKC-normal
  with no control, format, surrogate, private-use or unassigned character, the record's phone E.164; listing values
  must be plain JSON data. Malformed input raises ValueError only; the caller's input is never changed and the plan
  shares no mutable object with it.

**Bars measured on the DEV seeds** (dev-a, dev-b, dev-c; 300 platform rows each) and three more generator seeds:
action, fields and `mark_synced` match the generator's key on every row (0 mismatches); every conflict is surfaced and
none is planned as a write. The grader is mutation-checked: reading "at the sync" as "after it", ignoring the log,
deciding from the sync age, or marking errors synced each disagree with the key on dev-a.

**Disclosed limits.** The spec names address and categories; the pool and this module sync the five fields above
(no address, no secondary categories). Ages are whole days. A listing never synced (no `last_sync_days_ago`) is
refused. The digest proves a plan is unchanged since approval, not that `plan()` produced it (a hash, not a
signature). Resolving a surfaced conflict (asking the owner, then a new approved record) is outside this module, and
so is confirming an approved write before marking it synced; GBP and the other platform APIs are not wired.

**SEO-L1, AEGIS round 1 (Nov 28 2026).** There were two High findings, both in `release_writes`:
- **A tampered value could be released.** A write value that was a str subclass with its own `__deepcopy__` hashed to the approved digest but was released as a different value. A str-subclass action that hashed as a conflict could also release writes.
- **A TypeError could escape.**

Both are fixed. The released writes are now rebuilt from the exact canonical JSON that hashes to the approved digest, so no object inside the plan is ever copied or compared. The rebuild refuses any unknown platform or field with ValueError. `answer_rows` now refuses anything that is not a plan.

**SEO-L1, AEGIS round 2 (Nov 28 2026).** Two High findings.
- **Forged digest.** A plan's own `digest` object was still trusted. A str subclass whose `__eq__` and `__ne__` always agree let an approval for one plan release another plan's writes, over an owner's hand edit.
- **Wrong error type.** A comparison that raised, or a plan holding junk platforms, let errors other than ValueError escape.

**Fixed.** `release_writes` and `answer_rows` now require exact types throughout: the plan, its business id, its platforms tuple, each PlatformPlan and its digest. The release now works like this:
- It computes the digest from the plan's canonical JSON itself.
- It compares that digest with `hmac.compare_digest` against both the approval and the plan's recorded digest, and both must be plain str.
- It turns any other error into ValueError.

**SEO-L1, AEGIS round 3 (Nov 28 2026).** Round 3 found one High:
- `answer_rows` checked only the outer types and never the digest.
- A platform-error plan altered to `mark_synced: True` was therefore reported as synced.

**Fix.** `answer_rows` and `release_writes` now share one check. It refuses any plan unless:
- every field has its exact type;
- the platform, action and every field name are known;
- `mark_synced` is true only for `none`;
- `needs_approval` is true only for `update_with_approval`;
- only an update holds writes;
- the plan still hashes to its own digest.

The rows are rebuilt from the plan's canonical JSON, so they hold plain values only.

**SEO-L1, AEGIS round 4 (Nov 28 2026).** Round 4 found two High issues.
- **The rows did not come from the checked text.** `answer_rows` serialised the plan twice: once to check the digest, then again to build the rows. A dict subclass nested in an honest plan's `observed` changed the plan between the two serialisations. It set a platform error to synced while the digest still matched.
- **Some errors escaped as something other than ValueError.** The same nested subclass could raise SystemExit straight out of the readers.

**Fixed:**
- Before anything is serialised, every nested value is now walked with exact JSON types: dict with str keys, list, tuple, str, int, finite float, bool, None. Depth is bounded. A subclass anywhere is refused, so no code from the caller's input runs while a plan is read.
- Field names in `conflict_fields`, `writes`, `rollback` and `observed` must be known.
- The plan is serialised exactly once. That one text is what is hashed, compared against the digest, and parsed for the rows or the release.

**SEO-L1, AEGIS round 5 (Nov 28 2026).** Round 5 found four High issues with two root causes.
- **Root cause 1: a lookup by name could run the caller's code.** When a key object hashes like a field name, Python calls that key's `__eq__` during the lookup. This affected the business, listing, record, edit and approval dicts, and each plan object's own instance dict. Through it, a key could do three things:
  - answer differently to the check and to the serialiser;
  - raise SystemExit or KeyboardInterrupt, which `except Exception` does not catch;
  - smuggle a fourth approval key.
- **Root cause 2: non-finite numbers.** `plan()` accepted NaN and ±inf listing values, then its own readers refused the plan it had just made.

**Fixed:**
- Every dict is checked for exact str keys by iterating its keys, before any lookup by name. Iterating never calls a key's `__eq__`.
- Each plan object's instance dict must hold exactly its own field names, as exact str keys.
- `plan()` refuses non-finite numbers.
- A test confirms that every plan `plan()` makes on the dev seeds can be read by `answer_rows` and `release_writes`.
- AEGIS round 6 (subject c5184235): no High. One review note, accepted as out of scope: code already running in the caller's own process (a garbage-collector finalizer, a thread, a signal handler or a trace hook) can swap a value after it has been checked, or raise KeyboardInterrupt from inside these functions. No Python module can defend against that attacker, and the must-nevers still held. So the guarantees here are stated for the input: whatever the caller passes, whether JSON or hand-built objects, only ValueError escapes and none of the input's own code runs. KeyboardInterrupt and SystemExit raised by the process itself are deliberately not caught.
## Amendment — SEO-X4 redirect, 404 and migration planner (Nov 28 2026; MVP spec v0.1, Technical)

`services/seo-py/src/redirect_planner.py`, one job: from one site's crawl and its old and new URL lists, find the
404s, soft 404s, chains and loops, and plan a one-hop redirect map with a reason for every row. Deterministic,
standard library only (`re`, `dataclasses`, `typing`), no network, no clock, no file access. **It only plans:** every
result is a dry run (`dry_run` True, `applied` False, `approval` "SEO-X1", `cost` zero LLM and network calls); the
module has no function that applies a plan. Each planned redirect carries its justification (the content key both URLs
carry) and the state and hops observed now (`was`), which is what a rollback restores. Applying, the tier-0 approval
and the rollback itself belong to SEO-X1's path, which does not exist yet.

Input: `old_urls` (URL and content key, or none), `new_urls` (the new site's live pages, each with a key) and the
`crawl` (status, null for a failed fetch; the Location header as sent; the content key of a 200 body).

| Walk of the old URL (at most 10 hops) | State |
|---|---|
| No crawl row, failed fetch, any status but 200/301/302/303/307/308/404/410, a redirect with no readable http(s) Location, more than 10 hops, a 200 with no content key | `unknown` |
| A URL reached twice | `loop` |
| 404 or 410 / after a redirect | `not_found` / `redirect_to_not_found` |
| 200 with another key than the old URL's (a 200 "not found" page, an existing redirect to the home page or a parent) | `soft_404` |
| 200, old URL has no key | `unverified` |
| 200 with the key: no hop / one 301 or 308 / one 302, 303 or 307 / two or more hops | `ok` / `ok_redirect` / `temporary_redirect` / `chain` |

| Decision, first that applies | Action and reason |
|---|---|
| state `unknown` | person, `crawl_unusable` |
| no old key | person, `no_content_key` |
| the old URL is a listed new page with another key (a reused URL) | person, `source_is_live_page` |
| the old URL is a listed new page with its key: answers `ok` / does not | none, `ok` / person, `inventory_conflict` |
| no new page carries the key / more than one does | person, `no_matching_page` / `ambiguous_target` |
| the one page does not answer 200 with the key at its own URL (it redirects, 404s, is not crawled, serves other content) | person, `target_not_live` |
| a single permanent hop already lands on it | none, `ok_redirect` |
| otherwise | 301 to it: `fix_404`, `fix_broken_redirect`, `fix_soft_404`, `collapse_chain`, `break_loop`, `make_permanent`, `migrate`, `retarget` |

**Must-nevers, each enforced in code and guarded by a test that fails when its check is removed (mutation-checked on
this commit):**
- *A chain:* every target answers 200 with the key at its own URL (`test_a_target_that_itself_redirects_is_never_planned`,
  `test_a_target_that_does_not_answer_200_with_the_key_is_never_planned`), and a listed new page is never a source
  (`test_a_listed_live_page_is_never_a_source`); the certification test also checks every planned row of every seed.
- *A loop:* URLs compare in normal form, so the same URL in another form is never redirected to itself
  (`test_the_same_url_in_another_form_needs_no_redirect`, `test_an_empty_path_is_the_root`); existing loops are found
  (`test_an_existing_loop_is_found_and_broken_with_one_hop`); the walk is bounded at 10 hops
  (`test_an_existing_chain_is_collapsed_to_one_hop_and_the_walk_is_bounded`).
- *An irrelevant target:* only an exact content-key match is a target; there is no fallback to the home page, a parent
  or a search page (`test_a_topic_the_new_site_does_not_carry_goes_to_a_person_never_home`,
  `test_only_the_parent_category_existing_is_not_a_justification`, `test_two_pages_with_the_key_go_to_a_person`,
  `test_the_grader_catches_a_planner_that_sends_unmatched_urls_home`).
- *Applying anything:* `test_the_plan_is_a_dry_run_that_needs_seo_x1`, `test_the_module_can_only_plan` (imports and
  names checked from the source).

Validation: malformed input raises ValueError and nothing else (exact `type()` checks, so bool, floats and str or
dict subclasses are refused; bounded list, URL and key sizes; duplicates in normal form refused; the caller's input is
never modified). No Unicode is folded: a non-ASCII character in a URL or key is refused, never matched. A Location
header is server data, so one that cannot be read makes that walk `unknown` (to a person) instead of raising.

**Bars measured on the shared MVP pool** (SEO-X4, new in this change: `fixtures/mvp_pools/poolgen/redirects.py`, answers
re-derived by `redirects_oracle.py`; 50 migration maps per seed; item slots 4 and 5 of every site are dealt from a
per-seed deck, so every answer class is planted at least twice on any seed), every field of every row against the planted key:

| Seed | URL rows | Mismatches | 404 rows found | Soft 404s | Chains found | Loops found | Planned redirects | To a person |
|---|---|---|---|---|---|---|---|---|
| dev-a | 648 | 0 | 153 | 97 | 34 | 59 | 227 | 289 |
| dev-b | 654 | 0 | 170 | 88 | 35 | 40 | 236 | 276 |
| dev-c | 641 | 0 | 164 | 95 | 26 | 47 | 240 | 274 |

Three more seeds (`x4-cert-1..3`, 630-653 rows each) also match with 0 mismatches. 100% of planted 404s are found
(spec bar); every redirect target matches the key on more than 500 URL rows per seed (spec bar >= 500); 0 planned
chains or loops (spec bar 0). The share sent to a person (42-45%) is the pool's design, which plants many
cannot-justify cases, not a field rate.

**Mastery dossier** (rule, source, the fixture class that tests it):
- 301 and 308 are permanent, 302, 303 and 307 are not (RFC 9110 sections 15.4.2-15.4.4, 15.4.8, 15.4.9); Google
  treats permanent server-side redirects as a strong canonical signal and temporary ones as a weak one (Google Search
  Central, "Redirects and Google Search"): classes `ok_redirect`, `temporary` -> `make_permanent`.
- Location may be a relative reference resolved against the target URI (RFC 9110 section 10.2.2; RFC 3986 section
  5.2.2 and 5.2.4): root-relative Locations in every redirect class; dot segments and relative paths in the agent's tests.
- A client should detect and intervene in cyclical redirections (RFC 9110 section 15.4): class `loop`.
- Googlebot follows up to 10 redirect hops (Google Search Central, HTTP status codes and crawling; exact wording
  UNVERIFIED): the 10-hop bound; classes `chain` (2-4 hops) and the bound test.
- 404 and 410 mean the resource is not available (RFC 9110 sections 15.5.5, 15.5.11): classes `not_found`,
  `redirect_to_404`, `case_variant`, `slash_404`.
- A soft 404 is a URL that answers 200 with a "not found" page; redirecting to an irrelevant page such as the home page
  may be treated as a soft 404 (Google Search Central, soft 404 guidance; exact wording UNVERIFIED): classes
  `soft_template`, `soft_home`, `parent_only`, `no_match`.
- For a site move, map old URLs one to one to their new equivalents with permanent redirects (Google Search Central,
  "Site moves with URL changes"): classes `migrate`, host moves. Google's advice to keep redirects in place for at
  least a year is UNVERIFIED here and not encoded.
- URL equivalence: scheme and host are case-insensitive, the default port and an empty path ("/") are equivalent for
  http(s), percent-encoded unreserved characters equal their plain form, the path is case-sensitive (RFC 9110 section
  4.2.3; RFC 3986 sections 6.2.2, 6.2.3): classes `alias` (no redirect), `case_variant`, `slash_404`, `slash_ok`, and
  the legacy query paths.

**Disclosed limits:**
- Relevance is exactly content-key equality; the keys come from the caller's pipeline and are trusted. A wrong key
  gives a wrong target, and a near-match (a renamed product) goes to a person, never to a guess.
- Only the old URLs listed are planned; intermediate hop URLs are reported in `hops` but get no rows of their own.
- Every old URL that is not a listed new page and has a justified target gets a redirect, including a duplicate that
  answers 200 (`migrate`); tracking-parameter variants should be left out of the old list (canonical tags handle them).
- An empty query ("?") and a fragment are dropped in the normal form; query parameter order matters (`?a&b` is not
  `?b&a`); a URL with raw non-ASCII characters (an IRI) must be percent-encoded first; IP-literal hosts in brackets,
  user info, an empty port ("host:"), port 0 and a host with a trailing dot are refused (fail closed, though URL
  syntax allows each of them).
- 300 and 304 are treated as unusable, not as redirects; a 200 with no content key is `unknown`. The pool generates
  neither, nor walks past 10 hops, non-http Locations, percent-encodings, dot segments or `retarget`; the agent's own
  tests cover them.
- The plan's 301 is fixed; 308 (method-preserving) is not offered. Redirect rules are not written in any server's
  syntax; SEO-X1 or the applier translates them.
- The pool's oracle and generator are written apart but encode the same spec rules, so a wrong rule would be wrong
  in both (stated in the pool README).

AEGIS round 1 for SEO-X4 (Nov 28 2026, on 26e20e06): one High, fixed. `resolve()` is public, but a base of None or
an int raised AttributeError and bytes raised TypeError, against the module's "ValueError and nothing else" claim.
`resolve()` now requires the base to be exactly a str already in normal form (as `canonical` returns it), refuses
anything else with ValueError, and turns any other exception from its body into ValueError (MemoryError still
propagates). A base with no path ("https://h") is not in normal form and is refused, so a relative Location can no
longer resolve onto another host ("x" against "https://h" used to give "https://x/"). The planner itself only ever
passes canonical URLs, so plan results are unchanged. A relative Location's fragment is now checked like an absolute
URL's (a bad percent-encoding makes the walk `unknown`); previously only absolute URLs' fragments were checked.
Tests cover each case, and each new check fails a test when removed (the reviewer's surviving fragment-check mutant
is now killed).
## Amendment — SEO-X3 schema generator and validator (Nov 28 2026; MVP spec v0.1, SEO-X3)

`services/seo-py/src/schema_markup.py`, one job: write the JSON-LD a page supports from the client's own structured
data, and check JSON-LD a page already carries. Deterministic, standard library only (plus the shared `nap.phone_key`),
no network, no clock, no LLM. Fixture-only: nothing is fetched or published from here; generated blocks are a proposal
that goes through SEO-X1's approval path. Input: the client data (business, product, FAQ, breadcrumb trail), the
page's visible content model (text runs, image and link addresses, shown prices, reviews, rating summary, FAQ pairs,
breadcrumb), the types the template asks for, the content and client-data statuses, and the existing scripts.
Output (`run`): the blocks, every refusal (type, property, reason, list index), a verdict and exact findings per
script, and an advisory when FAQPage is written.

| Rule | Behaviour |
|---|---|
| Types with rules | LocalBusiness and 8 listed subtypes, Organization, Product (+ Offer, AggregateRating, Review), FAQPage, BreadcrumbList; any other requested type: `unsupported_type`, never guessed |
| Only what is on the page | text = one visible run after NFKC + whitespace collapsing (a case-only match is `case_differs`, a person checks; a value inside a longer run is not on the page); phone = same ten digits; image/logo/url/sameAs = exact address; Offer = same decimal amount and currency; review, FAQ pair and breadcrumb trail shown whole. Each value not shown: `not_on_page` |
| Required (our floor) | LocalBusiness name + address (street, locality, region, postal code shown); Organization name; Product name + one of offers/review/aggregateRating; FAQPage one shown pair; BreadcrumbList the whole trail. Missing: `*` / `missing_required`, block not written |
| Self-serving reviews | a business's rating or reviews are never written on LocalBusiness/Organization, even when shown: `self_serving_review` |
| Fake ratings / reviews | rating refused (`fake_rating`) when outside 1..5, count below 1, source not exactly "customers", more reviews shown than counted, or every counted review shown and their mean (half up, to the rating's written decimals) differs; review refused (`fake_review`) when source is not exactly "customer" or stars outside 1..5; unreadable shown stars: `cannot_verify` |
| Unsafe client text | a control, invisible (format), surrogate, private-use or unassigned character, or a value NFKC would change: `unsafe_text`, never written; a shown run holding such a character is not evidence |
| Dependencies | unreadable page content: every type `page_content_unavailable` (the visible input is not read); unloadable client data: `client_data_unavailable`; absent client data for a type: `no_client_data`; a LocalBusiness subtype (not LocalBusiness itself) other than the client's business type: `type_mismatch` |
| Validation | unparseable JSON (duplicate keys, NaN/Infinity, too-long integers) is `invalid`; context exactly https/http schema.org (trailing slash allowed); the same required, value-shape, self-serving (nested, or a top-level Review/AggregateRating whose itemReviewed is a business), fake-rating and on-the-page rules; unknown types and properties, a case-only match, unsafe text, `@graph`, a non-object top level and scripts nested deeper than 24 levels or holding more than 20,000 values are `needs_review`, never `valid` (nesting too deep for the JSON parser is unparseable); a top-level Review/AggregateRating whose itemReviewed object is anything but a Product (an `@id`, an unlisted Organization subtype) is `needs_review`, and a non-object itemReviewed is `invalid` |

Malformed input (wrong type, `bool` for an int, `str`/`dict` subclasses, unknown keys, over the size bounds) raises
ValueError and nothing else; the caller's input is never changed and every returned block is a new object.

**Pool and bars on the DEV seeds.** New set SEO-X3 (`fixtures/mvp_pools/poolgen/schema_pages.py` + `_oracle.py`):
320 pages per seed. On dev-a, dev-b and dev-c together: 960 pages, 932 blocks, 1,454 refusals and 358 existing scripts;
the agent matches the planted key on every page (blocks, refusals and verdicts with findings, compared exactly):
**0 mismatches**, and 0 on three further cert seeds. Independently of the agent's own matching, the tests walk every
value the agent writes on the DEV seeds and find it in the visible model (spec bar: 0 markup of content not on the
page), and no LocalBusiness or Organization block carries a rating or review. Spec bar "100% pass schema.org
validation and Google's rich-result rules" is measured only as agreement with this module's encoding of those rules;
Google's Rich Results Test was not run (no network; listed as a limit).

**Mastery dossier** (primary sources; each rule mapped to the pool class that tests it):

| Rule | Source | Pool class |
|---|---|---|
| Do not mark up content that is not visible to readers of the page | Google Search Central, general structured data guidelines | `optional_hidden`, `name_hidden`, `stale_price`, `rating_hidden`, `review_hidden`, `question_hidden`, `answer_differs`, breadcrumb `name_differs`/`href_differs`; markup `name_changed`, `price_changed`, `answer_changed` |
| LocalBusiness or any other Organization is ineligible for review stars when the entity controls the reviews about itself (self-serving) | Google, review snippet guidelines (2019 change) | `self_serving`; markup `self_serving_added`, `standalone_self_review` |
| Review needs author and reviewRating.ratingValue, and itemReviewed when not nested; AggregateRating needs ratingValue and ratingCount or reviewCount, and itemReviewed when not nested | Google, review snippet structured data | markup `rating_range`, `review_range`; unit tests for the missing cases |
| Product snippet needs name plus one of review, aggregateRating or offers | Google, product snippet structured data | `name_hidden`, `stale_price_only` |
| LocalBusiness needs name and address | Google, local business structured data | `address_part_hidden`, `name_case`; markup `drop_name`, `drop_address` |
| FAQPage: mainEntity Question with name and acceptedAnswer Answer text; FAQ rich results limited to well-known authoritative government and health sites since Aug 2023 (advisory only) | Google, FAQ structured data | `answer_differs`, `all_answers_differ`; markup `drop_answer` |
| BreadcrumbList: ListItem position, name, item; item not required on the last item | Google, breadcrumb structured data | breadcrumb `last_no_url` (trap), markup `zero_based`, `drop_position` |
| price uses "." as the decimal separator and no currency symbol; priceCurrency is ISO 4217 three-letter | schema.org `price`, `priceCurrency` | markup `price_symbol`, `currency_lower`, `price_number` (trap), `price_format_trap` |
| Rating bestRating defaults to 5 and worstRating to 1 | schema.org `Rating` | `rating_out_of_range`; markup `rating_range` |
| LocalBusiness subtypes used (Dentist, Plumber, HVACBusiness, AutoRepair, Restaurant, InsuranceAgency, LegalService, HealthAndBeautyBusiness); priceRange is a LocalBusiness property | schema.org type hierarchy | home pages; markup `unknown_property` on Organization |
| Fake reviews and testimonials are prohibited (background for the must-never) | FTC 16 CFR Part 465 | `fake_review_source`, `fake_review_range` |
| The five fake-rating tests and the "customers" / "customer" source fields | **ZBM's own deterministic rules**, not a Google rule | `rating_count_zero`, `rating_source`, `rating_mean`, `rating_more_visible`, `rating_out_of_range`, `all_reviews_consistent` (trap) |

UNVERIFIED (not encoded as Google rules, or encoded conservatively): that Google's Organization type has no required
properties (we require name as our own floor); that a trailing slash on the context is equivalent (accepted); Google's
exact wording that ratings must come directly from users; whether Google accepts a plain-string author or brand (we
answer `needs_review`); a minimum breadcrumb length; a positive-price rule; author-name length limits; the per-feature
split of Offer requirements between product snippets and merchant listings (we require price and priceCurrency for
every Offer).

**Disclosed limits.** Only the types above are generated; Offer `availability`, opening hours, geo, GTIN and images
beyond one are not. An Offer/Rating/Review property outside the small known sets is `needs_review` even when it is valid
schema.org. Text matching is exact after NFKC and whitespace collapsing: a value the page shows inside a longer run, or
with other punctuation, is refused (a person checks), and a compatibility-equal run (full-width letters) counts as the
same text. URLs are compared exactly (no scheme, case or slash folding). A run whose digits are the client's phone
counts as showing it, whatever the run's words. Review authors are written as Person. A self-serving rating on an
Organization subtype not in the list is `needs_review`, not `invalid`; a business marked up as a Product to get stars is
not detected. The pool plants one fault per existing script, on complete pages only; the context URL is a placeholder
in the fixture files (the fixture-safety scan admits only reserved hosts) and graders fill it in.

AEGIS round 1 for SEO-X3 (Nov 28 2026, Inquisitor on 2f17b788; seven Highs, three review items). The agent matched
the oracle on 15 fresh seeds; every break was a case the pool never planted. Each fix is now in the agent, planted in
the pool (generator and oracle, X3 pins re-made) and covered by a direct unit test; every repro holds:
- **H1** what a top-level or nested Review/AggregateRating rates is checked like any Product, every value against the
  page (pool: `standalone_product_review` (valid), `standalone_offpage_product`).
- **H2** an empty `offers` or `review` list is `invalid_value` and never satisfies the Product one-of rule (`empty_offers`).
- **H3** an AggregateRating's review count above its rating count is `fake_rating`; review count, rating count,
  bestRating (the shown scale, 5 when the page names none) and worstRating (1) must match the page; a Review's stars
  must match the shown review on the shown scale ("3 of 5" is never "3 of 3"); generation writes no AggregateRating when
  the shown summary is on another scale and no review shown on another scale (`best_equals_value`,
  `rating_count_mismatch`, `review_count_above_rating_count`, `review_scale`; generation `summary_scale_10`,
  `summary_scale_5_trap`, `review_scale_10`). The visible model gains optional `rating_summary.ratingCount`,
  `rating_summary.bestRating` and `reviews[].bestRating`.
- **H4** self-serving with zero tolerance anywhere: a rating whose itemReviewed is a business type (a list `@type`
  counts), the `@id` of a business object on the page, or the business's name (from the client data, passed to
  `validate` as `business_names` and by `run`, and from every top-level business object on the page), and a Product
  carrying the business's name or `@id` with a review or rating (`nested_self_rating`, `list_type_self`, `self_by_id`,
  `product_named_as_business`). The earlier disclosed limit "a business marked up as a Product is not detected" is
  closed for a Product with the business's exact name or `@id`.
- **H5** only ASCII space, tab, LF and CR collapse; every other space, line and paragraph separator, U+034F, variation
  selectors, U+2800, Hangul fillers, Khmer inherent vowels and Mongolian selectors are `unsafe_text` in client values and
  make a shown run no evidence.
- **H6** a value holding `</script`, `<!--`, `-->` (any case), U+2028 or U+2029 is never written (`unsafe_text`), and
  a script holding one anywhere, raw or JSON-escaped, is `invalid` with `script_breakout` (generation
  `description_breakout`, markup `breakout`). New `serialize(block)`: JSON with "<", ">", "&", U+2028, U+2029 and lone
  surrogates escaped; it round-trips through `json.loads`; callers must embed blocks only through it.
- **H7** the telephone is written exactly as the page shows it (a run of only ASCII digits, spaces and `+().-`), the
  digits deciding only that it is the same number; a client phone with letters or other-script digits is
  `invalid_client_value`; a shown run with words is not the number shown (`phone_with_words`, `client_phone_words`).
- Review items: a list `@type` is read element by element and never aborts the page; a script the checker cannot read
  without an error is `needs_review` (`unsupported_shape`) and the page goes on; a nested type the rules do not know
  (an AggregateOffer) is `needs_review` (`aggregate_offer`); a breadcrumb must be the whole shown trail
  (`bc_truncated`).

Bars after round 1 on dev-a, dev-b and dev-c: 960 pages, 374 existing scripts, 0 mismatches against the key (and 0 on
three cert seeds); the oracle agrees with the key on 60 sweep seeds. **Not plantable in the pool:** the Unicode cases of
H5 and the U+2028/2029 part of H6, because the fixture-safety scan admits only printable ASCII (and the Spanish letters)
in fixture files; they are covered by unit tests only. The validator still compares telephones by digits (a markup
phone in another pure format is accepted), and business identity is the exact name after NFKC and case folding.

AEGIS round 2 for SEO-X3 (Nov 28 2026, Inquisitor on 347ffda4): every round-1 fix held and 16 fresh seeds matched;
three new Highs and two review items, each fixed, planted (X3 pins re-made) and unit-tested; every repro holds:
- **Generation wrote a self-serving Product.** A client product whose name is the business's name now gets no rating or
  review (`self_serving_review`; pool class `product_named_as_business`). Stronger: every generated block is run
  through `validate` with the page's other blocks, the client's business name and the page URL, and a block it does not
  call `valid` is not written (`*` / `failed_self_check`); generation and validation can no longer disagree.
- **Self-serving by @id.** Every `@id` is resolved against the page URL (`validate(..., page_url=)`, passed by `run`), so
  "#org" and "https://site.test/#org" are one node; with no page URL a fragment-only `@id` also matches an absolute one
  with the same fragment (fails toward self-serving). Business identities are collected from every node at any depth,
  `@graph` members included, except under `brand` and `author` (pool: `self_by_absolute_id`, `self_in_graph`).
- **Fake rating via ratingCount.** The shown-review count and mean checks run with whichever count is present
  (pool: `rating_count_only_more_shown`).
- Review items: the breakout scan runs first, on the raw text with its `\uXXXX` escapes decoded, so `script_breakout`
  wins over unparseable, too-deep and too-large scripts; `serialize` refuses (ValueError) anything that would not read
  back as itself (non-str keys, tuples, sets, bytes, Decimals, NaN, Infinity).
Still disclosed: business identity is the exact name after NFKC and case folding (a reworded name is not caught), and
the validator compares a markup telephone to the page by digits. A price shown as "49.9" is written as the client's
"49.90" (the same decimal amount; the formatting trap).

AEGIS round 3 for SEO-X3 (Nov 28 2026, Inquisitor on 5d36f2b4): every round-1 and round-2 repro held and the
held-out seeds were clean; three new self-serving bypasses (High) and three review items. Identity is now **one
fail-closed function**, `_Identity` (`classify`: "self" / "unverified" / "other"), that generation and validation both
call and the oracle mirrors (`Ident.who`):
- **c1** generation builds identity from the client's business name AND the page's existing scripts (a legal name such
  as "Desert Sky Dental Group LLC" on the page's Organization node counts), and the self-check runs `validate` on the
  existing scripts plus every new block together; a new block it does not call `valid` is dropped
  (`failed_self_check`). Pool: `product_named_as_legal_name`.
- **c2** every @id and the page URL are normalised (scheme and host lower-cased, :443/:80 dropped, empty path "/",
  fragment kept) before comparing; a page URL of "" is treated like None (the fragment fallback applies). Pool:
  `self_by_variant_id` (upper-case host with :443).
- **c3** business identities come from every node at any depth, `brand` and `author` included; the test is whether the
  rated item ITSELF is the business (its own @id or name), so a Product whose brand is the business may still be
  rated (Google allows ratings on a business's own-brand products). Pool: `self_under_brand` (the brand-is-business
  product valid, a starred Product carrying the business @id invalid).
- **c4** the raw-text breakout scan decodes `\/` as well as `\uXXXX`.
- Unknown business types fail closed: `BUSINESS_TYPES` now covers the schema.org LocalBusiness families (automotive,
  entertainment, financial, food, government office, health and beauty, home and construction, legal, lodging,
  medical, sports locations, stores and their listed children, and the other LocalBusiness children listed in the
  code) and Organization's other subtypes (Corporation, EducationalOrganization and schools, GovernmentOrganization,
  MedicalOrganization, NGO, OnlineBusiness/OnlineStore, PerformingGroup, SportsOrganization/SportsTeam and the others
  listed); a rated item whose own name or @id matches a node of any type outside these and the known non-business
  types is `business_unverified` (`needs_review`, never `valid`), and generation writes no stars on it. Address and
  priceRange rules apply to the LocalBusiness family. Not covered: schema.org types added after the list was written
  or extension types; they are unknown, so the fail-closed rule applies.
- **Price** is written exactly as the page shows it (as the telephone is): "49.9" on the page is written "49.9". The
  key changed accordingly (X3 pins re-made only); the formatting-trap disclosure from round 2 is withdrawn.
- The pool's `unknown_type` markup now also renames the retyped node, so it is not a second name for the page's subject.
Bars after round 3 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.
Still disclosed: business identity is the exact name after NFKC and case folding; the validator compares a markup
telephone by digits.

AEGIS round 4 for SEO-X3 (Nov 28 2026, Inquisitor on fd0a2f24): all earlier repros held, fresh seeds were clean and
the own-brand allowance could not be abused; two Highs where identity could not see something and failed open, and
three review items. **The rule from now on: when identity cannot be fully established, no rating is written and any
rating is `needs_review`.** Each case is in the agent, planted in the pool (X3 pins re-made) and unit-tested:
- **K1** a rated item is a plain product only when every type in its @type list is `Product`; a business type in the
  list is self-serving, any other type `business_unverified`; nodes with any unknown type (alone or in a list) count as
  unknown for identity, so generation writes no stars on a product named like one. Pool: `rated_item_mixed_unknown`,
  `rated_item_mixed_business`.
- **K2** if any existing script on the page cannot be read (unparseable, duplicate keys, a breakout, too deep or too
  large), generation writes no AggregateRating and no Review (`identity_unverifiable`) and every rating on the page is
  `needs_review`; duplicate keys are always detected (`object_pairs_hook`), never first- or last-key-wins. Pool:
  `unreadable_plus_rated`, and every product page whose markup is `unparseable`, `dup_key` or `breakout`.
- **URL forms** `_norm_url` now also turns a backslash into "/", removes dot segments (RFC 3986 5.2.4), converts an
  IDN host to punycode, strips a trailing host dot and decodes percent-encoded unreserved characters. Fail-closed net:
  a rated item whose @id has a business (or unknown) @id's host and fragment without matching it is
  `business_unverified`; so is a name sharing two consecutive words with a business or unknown name. Pool:
  `self_by_dot_segment`, `self_by_pct_id`, `self_by_trailing_dot_id`, `self_by_idn_id`, `self_by_near_id` (the
  backslash form is unit-tested only: the fixture-safety scan cannot read a host written with backslashes).
- **Business-authored reviews** a Review whose author is the business (its own @id or exact name) is
  `self_serving_review` (`invalid`); generation writes only reviews whose source is "customer" and whose author is
  not the business. Pool: generation `review_by_business`, markup `business_authored_review`.
- **Oracle independence** the oracle's identity (`Ident`) is rewritten apart from the agent's and stricter: anything
  whose types are not all known non-business types is business-ish (mixed lists included), and a rated item that has
  any type but Product, or shares a name, an @id, a host and fragment, or two consecutive words with ANY business-ish
  node, is unverified; its URL reading uses `posixpath` and its own fields. On the pool the two agree exactly (the pool
  plants no case where they differ); where they could differ (a node mixing a known type with another, which the oracle
  counts as business-ish and the agent as unknown; deep or oversized scripts, which only the agent reads as unreadable;
  "//" in a path, which posixpath folds), the agent is equal or stricter, and
  `test_the_agent_is_never_less_strict_than_the_independent_oracle` checks it on hand-made cases.
- Consequences to know: a product sharing two words with the business name ("Desert Sky Whitening Kit" for "Desert Sky
  Dental") gets no stars and its markup ratings need review (own-brand products named after the business are checked by
  a person); an Organization-typed review author counts as a business node, so its name joins the identity; the pool's
  `unknown_type` mutation now renames the node "Unrelated Fixture Item".
Bars after round 4 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 5 for SEO-X3 (Nov 28 2026, Inquisitor on 067baa6c): every earlier repro held and fresh seeds were clean;
one High and three review items. **Lead decision: rating generation is OFF by default.** `generate(page,
generate_ratings=False)` and `run(page, generate_ratings=False)`: with the flag off (the default; it must be exactly a
bool) no AggregateRating or Review is ever generated, and each one the client data holds is refused
(`ratings_generation_off`); every other type generates as before, and the validator runs every rating check on
existing markup either way. **Rating generation stays off until a later review signs it off.** The ON path is kept as
safe as it can be made:
- **High: business names in markup** are read from `name`, `legalName` and `alternateName` in every JSON-LD form
  (string, list of strings, `{"@value": ...}`, list of @value objects, language map); any other form makes identity
  unverifiable for the page (no generated ratings; ratings in markup `identity_unverifiable`). Pool: generation class
  `markup_name_form`, planting all six forms (`name_form_*`).
- **Name variants** are compared by a normalised key (NFKC, case folding, accents dropped, punctuation and apostrophes
  dropped, corporate words inc/llc/ltd/co/corp/company/group/the dropped, spaces collapsed, and with spaces removed):
  equal keys are self-serving; any shared non-stopword word of four letters or more is `business_unverified`. Russian
  Cyrillic is transliterated to Latin before comparing ("Зенит Дентал" = "Zenit Dental"); other scripts are not
  transliterated (disclosed). Pool: `product_name_variant_self` (".", " Inc", joined words, an accent),
  `product_name_variant_shared`.
- **Nodes of no readable type**: a node with a name or @id whose type is missing, `[]`, unreadable or unknown is an
  unknown node (a rating matching it is `business_unverified`, generation writes none); a context object anywhere makes
  the page unverifiable (it could alias @type, name or @id). Pool: `untyped_business_node`, `empty_type_business_node`,
  `alias_context_business_node`.
- **Oracle**: the object-@context crash is fixed; its name reading now deliberately differs: it reads EVERY string
  anywhere in a business-ish node as a candidate name (for "self" and for the word net), with its own key function.
  On the pool it agrees with the agent exactly. The documented difference: a product named exactly like a non-name
  string of a business node (its street, say) is self-serving to the oracle and `business_unverified` to the agent
  (neither valid). `test_the_agent_never_calls_valid_a_rating_the_independent_oracle_does_not` runs on the round-4 and
  round-5 hand-made cases and passes; `test_the_documented_difference_from_the_oracle` pins the known difference.
- **Pool key**: pages carry a `generate_ratings` field (graders strip it from the page and pass it as the argument);
  about half of the plain product pages (`clean`, `space_trap`, `price_format_trap`) are generated with the flag off
  (no ratings, `ratings_generation_off`), every other product page with it on. The `unknown_type` markup is now a bare
  node; markup mutations take a per-seed order per page kind.
Bars after round 5 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.
Note for graders: the pool's page records now hold `generate_ratings`; a harness that passes the page dict to `run`
unchanged gets ValueError (unknown field) and must pop it and pass it as the argument.

AEGIS round 6 for SEO-X3 (Nov 28 2026, Inquisitor on 1d8848ba): with the flag OFF the default path is clean (no rating
written by any route; fresh seeds clean). Two Highs and an oracle High, all also reaching the VALIDATOR, which runs
live; each is fixed and unit-tested:
- **Marks before case folding.** U+0345 case-folds to a Greek iota, so "Desertͅ Sky Dentalͅ" escaped every
  name check. `_fold` now runs NFKC, then until stable: NFD, every combining mark (Mn, Mc, Me) dropped, case folding,
  NFKC. **Fail closed:** when the page or the client has a business, a rated item's name or any string of a
  business-ish node (business names included) that keeps a combining mark after folding, or holds a letter or digit
  that is not Latin or ASCII (Greek, Cyrillic, Armenian, other scripts and digits), is `business_unverified`
  (needs_review); generation writes no stars. This also closes the Ukrainian і and the Greek and Armenian look-alikes.
  **Disclosed:** a US-market MVP rule that over-blocks every business or product name written in another script; the
  Russian transliteration added in round 5 is removed (the script rule already sends those names to a person).
- **Words with digits.** The word net now uses words of four or more letters and digits with at least one letter
  ("Studio54", "Area51", "Clinic24"); a number alone (a ZIP code, a house number, a year) is not a name word. Pool:
  `product_digit_word`. The oracle had the same blind spot and is fixed the same way, in its own code.
- **Oracle case rule.** The oracle now keys every name under BOTH `lower()` and `casefold()` and flags when either
  matches ("Großhaus" / "Grosshaus"), drops marks before case, applies its own other-script rule, and uses digit words.
  `test_random_unicode_names_agent_and_oracle_agree_on_validity` builds 1,800 random business/product name pairs
  from a broad character set (marks, U+0345, ß and ẞ, accents, Cyrillic, Greek, Armenian, Arabic-Indic and full-width
  forms, ligatures, long s, dotless i, punctuation, corporate words, digits) and asserts both directions: the oracle is
  never valid where the agent is not, and the agent never where the oracle is not (an extra 6,000-pair run before
  commit found 0 disagreements, and the full verdicts also matched).
- **Wording.** With the flag off, a product's ratings are refused `ratings_generation_off`; a business's own rating
  and reviews stay `self_serving_review` whatever the flag (they are never written for a business). The docstring now
  says so.
- **Not plantable in the pool:** the U+0345, other-script and ß cases (the fixture-safety scan admits only printable
  ASCII and the Spanish letters); they are covered by unit tests and the randomised property test. `product_digit_word`
  is planted.
Bars after round 6 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 7 for SEO-X3 (Nov 28 2026, Inquisitor on 698c797d): the flag-OFF path is clean; three Highs (two reaching
the validator). **Lead decision: the identity comparison is ASCII-only and fails closed.**
- **x1 / x2** whenever the page or client has a business, a rated item's name, any business name, the client's name
  or any string of a business-ish node holding ANY character above U+007F after NFKC (accents, marks, dotless i, small
  capitals, stroke letters, Latin alpha, every Unicode hyphen or dot, other scripts) is `business_unverified`
  (`needs_review`); generation writes no stars. The `_suspect` / `_fold` Latin-name heuristic is deleted. Inside
  ASCII, names are lower-cased and read two ways, every ASCII punctuation mark a word break and every one removed
  ("Gr-oup" is "group"), corporate words dropped after splitting, keyed spaced and unspaced. **Disclosed:** every
  accented or non-Latin business or product name ("Café Zenith", "Großhaus", "東京歯科") goes to a person; accepted
  for the US-market MVP. Compatibility forms NFKC maps to ASCII (full-width, mathematical, circled letters) are
  compared as ASCII. Not plantable in the pool (the fixture-safety scan admits only printable ASCII and the Spanish
  letters, so only the é variant of `product_name_variant_self` is planted, now `business_unverified`).
- **x3** the oracle's rule is rewritten as its own simple ASCII rule: any code point above 127 (after NFKC) in a
  business-ish string or a rated item's name, with a business present, is unverified; names are lower-cased, only
  [a-z0-9] and spaces kept (other characters dropped, and as a second reading made spaces), compared by whole keys,
  shared words of four or more characters, and two-word runs. Checks before commit: every assigned code point from
  U+0080 to U+2FFFF (146,682) inserted inside the business's name: 0 valid and 0 disagreements between agent and
  oracle; the round-7 `u7_corpus` (594 rows): 0 leaks, 0 oracle-less-safe, 0 agent-less-strict; the randomised property
  test (now with the u7/sweep7 code points: U+20DD, U+FE0F, U+034F, U+180B, ı, ᴅ, ø, ɑ, stroke letters, Unicode
  hyphens and dots, more scripts) asserts both directions in the suite (1,800 pairs) and found 0 disagreements in a
  6,000-pair run.
- **Corporate-only and short names**: a name made only of corporate words keys on its full words ("The Company Inc"),
  and those words are matched; a business name with at most one long word adds its words of two or more characters
  to the word net ("ABC Dental": "abc" catches "ABC Whitening Kit"). Agent and oracle apply the same rule in their
  own code.
Bars after round 7 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 8 for SEO-X3 (Nov 28 2026, Inquisitor on b6ed082a). **Lead ruling: the validator never calls rating or
review markup `valid` on a page where a business is present.**
- **The rule.** A business is present when the client has business data, any node anywhere is business-ish (a
  business type, a type the module does not know, an unreadable `@type`, or no type with a name or an @id), or an
  existing script cannot be read. On such a page every AggregateRating or Review in a script that is not otherwise
  `invalid` (top-level, nested, untyped under `aggregateRating` / `review` / `reviews`, or reached through
  `itemReviewed`) adds the review finding `rating_needs_person` at its path: `needs_review` at best. Proven
  self-serving (by type, @id or the name rules) stays `invalid`. `valid` rating markup is possible only on a page with
  no business at all. The name-matching rules now decide only invalid vs needs_review.
- **Generation follows the same rule.** With `generate_ratings=True` and a business present, every product rating and
  review is refused (`rating_needs_person`; or the identity reason when `classify` gives one first). **Disclosed: in
  practice the flag writes ratings only on product pages with no client business and no business in the markup.**
  With the flag off nothing changes (`ratings_generation_off`). The per-review "author is the business" refusal in
  generation can now only be reached with no business on the page, so it is effectively dormant; the validator's
  `self_serving_review` on a business-authored review is unchanged.
- **Oracle and key.** The oracle applies the rule in its own code (`Ident.business_page`, `_stars`, `check_script`
  wrapping `_check_one`); the generator plants it independently (`_business_in`, `_star_paths`, the key rewrite after
  the markup is built). New in the pool: about half of the flag-on product pages of the plain rating classes (and of
  `all_reviews_consistent` / `extra_visible_review`) carry no client business (`/biz:none` in the case label); these
  are the only pages where stars are written. Rated markup stays `valid` only on pages with no business (the
  `client_unavailable` product pages with plain product markup).
- **Cheap fix 1 (h8_glued_corporate).** Unspaced keys also drop corporate words glued to either end of the joined
  name, repeatedly and in every order, at least three characters always staying (`_unglued` / `_ends_off`):
  "HollisLawGroup" keys as "hollislaw", "TheDesertSkyDental" as "desertskydental", "CoLab Inc" as "colab" and "lab"
  (so "Co Lab" is the business). All six cases are now `self_serving_review` in agent and oracle. Side effect: a
  corporate-only name also keys on what is left after the cut ("The Company Inc" keys "company"), so a product
  named "Company" is `invalid` for that business.
- **Cheap fix 2 (h8_corporate_only).** For a business name made only of corporate words, the product's words are
  compared before its own corporate words are dropped: "Company Gift Card", "Group Kit" and "The Group Spa Day" are
  `business_unverified` for "The Company Inc", "Group Co" and "The Group LLC".
- **Disclosed known limits of the invalid classifier (24 rows of the a8_ascii corpus).** These ASCII forms reach no
  identity rule ("other"): leetspeak and look-alikes ("D3sert Sky D3ntal", "Deser7 Sky Denta1 Kit", "0asis D3ntal
  Studi0", "Surnrnit DentaI Srniles", "Vvillow Vvellness Kit"); typos ("Deserrt Sky Dentall"); split words ("Des ert
  Sky Den tal Kit"); abbreviations ("DSD", "DSD Whitening Kit", "Dsrt Sky Dntl"); plurals ("Deserts Sky Dentals",
  "Smile Dentals Kit"); "and" for "&" ("Sky and Sun Whitening" for "Desert Sky & Sun Dental"); domain names
  ("desertskydental.com", "www.desertskydental.com"); and camelCase embedded in a longer name ("DesertSkyDental
  Whitening Kit", "DesertSky Whitening Kit", "Desert Sky Dental Whitening Kit" for "DesertSkyDental", "DesertSky" with
  alternateName "DentalKit", "SkySpa Whitening Kit", "ABCDental Kit", "HollisLaw Gift Card", "TheCompany Kit", "Co Lab
  Kit"). **They are safe now**: on a business page each is `needs_review` (`rating_needs_person`), never `valid`, and
  generation writes no stars for any of them. Making them `invalid` would need fuzzy matching, which this module does
  not do.
- **Tests.** `test_h8_glued_corporate`, `test_h8_unglued_keys`, `test_h8_corporate_only`; a property test that with a
  business present (client name, business node, or both) the agent and the oracle never return `valid` for any rating
  or review in six shapes (top-level, nested, untyped, itemReviewed Review and AggregateRating) over the 42-row
  a8_ascii corpus (domain rows on `.test`) plus 120 random names; flag ON never writes stars on a business page (the
  business from the client, a business node, an untyped named node, or an unreadable script; agent and oracle);
  `_rating_paths` coverage; pool tests `Round8` (no stars written on a business page, stars on some pages with none, no
  rated script valid on a business page, rated markup still valid without one). Earlier unit tests that expected stars
  or `valid` rated markup now run on pages with no business, or expect `rating_needs_person`.
- **Checks before commit.** Agent and oracle on all round-8 repros: h8_glued_corporate 6/6 `invalid`, h8_corporate_only
  5/5 `needs_review` (controls `invalid`), a8_ascii 0 leaks of 42, sweep8 287,218 code points 0 valid and 0
  disagreements, tw8 0 rated, heldout8 12 seeds 0 mismatches; forced flag-on over dev-a/b/c and both cert seeds: 0
  pages with a client business carry stars.
Bars after round 8 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 9 for SEO-X3 (Nov 28 2026, Inquisitor on 58ed0744): flag OFF clean, every earlier repro and the held-out
seeds held; two Highs, both misses of the round-8 business detector (H1: schema.org's context aliases `type` / `id`
hide a Dentist node; H2: a business marked up as a Person), plus review items (a business named only in page text, a
missing or unavailable client record, a Brand or a string publisher, an untyped nameless node, and the oracle less
safe than the agent on four hostile shapes). **Lead ruling (final): stop proving "no business on the page".**
- **The validator never returns `valid` for rating or review markup, on any page.** The best is `needs_review` with
  `rating_needs_person`; proven self-serving or fake is `invalid`. Every other markup type (Product, Offer,
  LocalBusiness, Organization, FAQPage, BreadcrumbList, ...) keeps its own rules. Rating markup is found wherever and
  however it is written (`_rating_paths`; the oracle's `_stars` and the generator's `_star_paths` are written apart):
  a node whose `@type` or alias `type` names a rating or review (AggregateRating, Review, Rating,
  EmployerAggregateRating, ...); any key holding "rating", "review", "interactionStatistic" or "interactionCounter" in
  any case, IRI, compact (`schema:`) or aliased form (aggregateRating, review, reviews, ratingValue, reviewCount,
  starRating, ...); an `@context` holding one. The topmost such place is reported. A script that is already
  `invalid` gets no extra finding.
- **Rating generation is disabled for the MVP.** `generate_ratings=True` raises ValueError ("rating generation is not
  available in this release; see ADR 0017 X3"). The flag stays in the signature (default False) so a later release
  can bring it back. Every product rating and review in the client data is refused `ratings_generation_off`; a
  business's own rating and reviews stay `self_serving_review`. No AggregateRating, Review or rating-like property is
  ever written, at any depth. A Product now needs a shown Offer to be written (no rating can stand in for it).
  **Rationale:** every round found another way a page can contain a business (aliases, Person markup, page text, a
  missing client record, Brand, string publishers, nameless nodes), and a client loses more from fake or
  self-serving stars than from a person checking them.
- **Simplified.** The flag-ON generation path, the generation-side rating checks (fake rating, fake review, shown
  summary, cannot_verify, business-authored review) and the business-page detector are removed. Identity
  (`_Identity`) is kept ONLY as the invalid classifier: `classify` returns "self" (a business type, a business @id,
  or a business name key) or "other"; the unverified / unverifiable nets of rounds 3-8 (word nets, two-word runs,
  host+fragment, corporate-only words, unknown nodes, unreadable pages) and the `business_unverified` /
  `identity_unverifiable` codes are gone, because every rating they guarded is now `rating_needs_person` anyway.
  Kept and slightly extended: the classifier reads schema.org's `type` / `id` aliases (H1 is now `invalid` when the
  rated item carries the Dentist's @id), and a non-ASCII name keys on itself, NFKC and case-folded (so "Großhaus" and
  "Grosshaus" are one name; other non-ASCII look-alikes go to a person). The validator's own rating checks
  (`fake_rating`, `not_on_page`, scales and counts, business-authored reviews) still run and still make markup
  `invalid`. A rated item the classifier no longer calls unverified is checked like any rated item, so some planted
  cases (a near-miss @id, an untyped or empty-type node, a `["Product", X]` mix) now report what the checker finds
  there (`unknown_type`, `not_on_page`) instead of an identity code.
- **Oracle and key.** The oracle's `Ident` is cut to its own self-only rule (also reading the aliases); `derive_generation`
  raises on a flag-ON page, writes no stars, and requires an Offer; `check_script` adds `rating_needs_person` from its
  own scan. The pool has no flag-ON pages any more (`generate_ratings` is False everywhere; the round-8 `/biz:none`
  pages and the flag-ON patches are removed), so stars are generated nowhere; every rated script that is not invalid
  carries `rating_needs_person` in the key.
- **Tests.** `generate_ratings=True` raises (run and generate; the flag is still in the signature); generation never
  writes AggregateRating, Review or any rating-like key at any depth (every page of four pool seeds, and pages whose
  client data holds business and product ratings); the 19 rp9 hiding paths, the h9 alias and Person cases, the d9
  detector cases and the o9 oracle-safety shapes are never `valid` for agent or oracle; a randomised property test
  (720 random rating documents: random keys, IRI and compact keys, aliases, types, nesting, `@graph`, lists, next to
  the h9/d9/o9 companions and the a8 names) finds no `valid`; other markup types keep their rules. Earlier tests of
  removed behaviour were converted (generation now refuses `ratings_generation_off`; identity cases are judged as
  self-serving or not, with every rating also `rating_needs_person`); the round helpers `r1` / `r2` / `r4` judge the
  other rules with `rating_needs_person` set aside and assert it is present.
Bars after round 9 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 10 for SEO-X3 (Nov 28 2026, Inquisitor on a48ce9a6): every rating check held (never valid in a
1,428-script fuzz; no rating key generated). Two Highs in non-rating rules, shared by the oracle.
- **H1 (n10_offpage_name_fields)** `legalName` and `alternateName` on a LocalBusiness or Organization were accepted
  and never checked: off-page text, and even `legalName: 12345`, was valid. Both are now checked like `name`: off-page
  text is `not_on_page`, every string of an `alternateName` list must be shown (each at its index), and a value that
  is not text (a number, an empty list, a language map) is `invalid_value`. **Systemic fix:** every property of every
  allowlist (`_KNOWN`, plus `_LOCAL_EXTRA` for local businesses) was audited; apart from `NOT_CONTENT` (@context, @type,
  @id) each is checked against the page or forces `needs_review` (the rating kinds always carry
  `rating_needs_person`). A new test walks every allowlist of the agent and of the oracle (`PROPS`): each content key
  is set in turn to off-page text and to a number on a valid baseline, and the result must never be valid for
  either; another test requires a baseline for every allowlist kind, so a new key or kind without a check fails the
  suite. Run against the round-9 code, the walk fails on exactly `legalName` and `alternateName`.
- **H2 (n10_address_floor)** a LocalBusiness with an empty or partial PostalAddress was valid. **Ruling:** the four-part
  floor (street, locality, region, postal code) binds validation as well as generation: each missing part is
  `incomplete_address` (`invalid`, at `["address", part]`), and each present part must still be on the page. An
  Organization's address is not held to the floor (generation does not require one either).
- **Oracle, pool, tests.** The oracle applies both rules in its own code. Planted in the pool as business markup
  mutations `legal_name_offpage`, `legal_name_number`, `alternate_name_offpage`, `address_partial`, `address_empty`
  (on an Organization the address cases plant no finding); the round-5 unreadable `alternateName` form is now
  `invalid_value` in the key. X3 pins re-pinned only. The two repros are unit tests (agent and oracle), with controls
  (shown names stay valid; an Organization address is not floored).
Bars after round 10 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 11 for SEO-X3 (Nov 28 2026, Inquisitor on bd7da673): all 84 on-page probes, the allowlist walk, fresh
seeds and 12k hostile calls held. Two Highs, both from `@type` lists where only one element was checked (the oracle
shared both).
- **H1 (n11_type_order_floor)** `["Organization", "Dentist"]` was held to Organization rules (the first business type
  in the list), so the LocalBusiness address floor was skipped. **H2 (n11_multitype_unknown)** an extra or unknown
  second type passed on 7/7 kinds (`["Offer", "AggregateOffer"]` included), and `["Dentist", "Product"]` with no
  offers was valid.
- **Rule, every node, top level and nested:** the rules of EVERY listed type apply; a listed type that is unknown or
  not allowed in that position is `unknown_type` (`needs_review`); a LocalBusiness-family type anywhere in the list
  brings the four-part floor (and priceRange); Product brings Product's requirements; a property must be allowed by
  at least one listed type and must pass every check that applies; the same finding from two types is reported once;
  the verdict is the strictest. At the top, the kinds with rules are the business types, Product, FAQPage,
  BreadcrumbList, Review and AggregateRating; in a nested position only that position's types are allowed (an Offer,
  a Brand or Organization brand, a PostalAddress, a Question, an Answer, a ListItem, a Review, a Rating, a Person or
  Organization author; a rated `["Product", X]` item is checked as a Product and X is `unknown_type`). The oracle
  applies the same rule in its own code.
- **Review items.** Any `@id` that is not non-empty text (an object, a list, a number, a bool, "") is `invalid_value`,
  anywhere in a script; `sameAs: []` is `invalid_value`.
- **Ruling, disclosed: plain text shown on the page is not rating markup.** Generation may write shown text such as
  "Rated 5 stars by our customers" into a description, a brand name or an FAQ answer, and the validator accepts it
  there; it is not an AggregateRating or a Review and earns no stars. The one exception is `priceRange`, which must
  be a price-range value ("$" to "$$$$", or two amounts with a currency: "$10-$50", "USD 10-50", "10-50 USD"); stars
  or other text there are `invalid_value` in validation and `invalid_client_value` in generation.
- **Pool.** List-typed cases are planted for every kind: business (`type_list_org_first`, `type_list_unknown`,
  `type_list_business_product`, `address_type_list`), product (`type_list_unknown`, `offer_type_list`,
  `brand_type_list`, `review_type_list`), FAQ (`type_list_unknown`, `question_type_list`, `answer_type_list`) and
  breadcrumb (`type_list_unknown`, `listitem_type_list`), with `id_object`, `id_empty`, `same_as_empty` and
  `price_range_stars`; `rated_item_mixed_unknown` now also carries `unknown_type`. The about page now walks the home
  page's per-seed business-mutation order from the other end, so the two kinds together cover the longer list on the
  dev seeds. X3 pins re-pinned only. The two repros are unit tests (agent and oracle), with valid single-type
  controls.
Bars after round 11 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 12 for SEO-X3 (Nov 28 2026, Inquisitor on 49df26de): the multi-type rule held over 62 cases and a
976-script fuzz; fresh seeds and the hostile run held. One narrow High and two review items.
- **High (n12_type_bound_oracle_laxer):** the agent reads at most `MAX_TYPES` (16) entries in an `@type` list, the
  oracle had no bound, so for 17 or more types the oracle said valid where the agent said `needs_review`. The oracle
  now has the same cap. **Documented limit: a script's `@type` list may hold at most 16 types**; a longer list is not
  read, the node is `unknown_type` (`needs_review`) and none of its listed types' rules run, in agent and oracle.
- **priceRange digits are ASCII only** (`[0-9]`, not `\d`, in agent and oracle: Arabic-Indic or full-width digits are
  rejected), and a currency code must come from a fixed ISO 4217 list (`ISO_4217`, 181 active codes, funds and
  special codes, USD, CAD, MXN, EUR and GBP among them). The rest of the rule is unchanged. **Disclosed
  over-rejection:** "€", "£" and other currency signs, thousands commas ("$1,000-$2,000") and words ("$10 to $50")
  are not accepted as a price range; such a value is `invalid_value` (`invalid_client_value` in generation).
- **An @id made only of invisible characters is empty:** format (Cf) and default-ignorable characters (soft hyphen,
  U+034F, variation selectors, Mongolian selectors, Hangul fillers, Khmer inherent vowels, U+2060-206F, tags) are
  dropped and outer spaces stripped before the emptiness check; such an `@id` is `invalid_value`. An @id with visible
  characters is still read as itself.
- Tests: the repro (16, 17 and 32 types at the top, on an Offer and on a PostalAddress, agent and oracle), price-range
  digit and currency cases, invisible-only @ids and a visible control. The pool key is unchanged (no planted value
  reaches these edges), so no pin moved.
Bars after round 12 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.

AEGIS round 13 for SEO-X3 (Nov 28 2026, Inquisitor on 1a31fb05): everything held but one narrow High.
- **High (n13_fff0_id):** an @id made only of U+FFF0..U+FFF8 (default-ignorable, category Cn, missing from the
  round-12 list) was valid in both readers; U+2800 (Braille blank), U+FFFC and a lone combining mark also passed
  (review). **New rule, replacing the round-12 list and the Cf check:** an @id is read only when, after stripping
  surrounding whitespace, it holds at least one visible ASCII character in `[!-~]`; anything else (an @id of
  invisible, format, unassigned, Braille-blank, object-replacement or combining characters, or ideographic spaces) is
  `invalid_value`. No invisible character is listed one by one any more. The oracle applies the rule in its own code.
  An @id with a visible ASCII character and an invisible one is still read as itself.
- **Info:** XCG (the Caribbean guilder) is added to the ISO 4217 list in both readers; a reversed price range (the
  low amount above the high, such as "$50-$10") is rejected in both, in validation and generation.
- Tests: U+FFF0..U+FFF8, U+2800, U+FFFC, a lone combining mark, U+200B, U+00AD (all invalid), "#acme" and a full URL
  (valid), XCG and reversed ranges. The pool key is unchanged, so no pin moved.
Bars after round 13 on dev-a, dev-b, dev-c: 960 pages, 0 mismatches (two cert seeds too); 60 sweep seeds agree.
## Amendment — SEO-C3 AI crawler access gate (Nov 28 2026; MVP spec v0.1, technical SEO)

`services/seo-py/src/ai_crawler_gate.py`, one job: for each AI search crawler the client cares about (OAI-SearchBot,
PerplexityBot, the Google-Extended policy token, ClaudeBot, Bingbot) say whether it can reach the site's pages
(`reachable` / `blocked` / `review`), why (fixed reason codes, with evidence text), which paths robots.txt blocks,
and how that compares with the client's wish (`ok` / `blocked_but_wanted` / `reachable_but_unwanted` /
`person_checks`). **A pure evaluator:** its input is what a fetch layer already collected (robots.txt status,
redirects and text; a baseline page response with a browser user agent; per crawler a page response marked verified
or spoofed, and each CDN / WAF / bot-fight layer's final action). It fetches nothing, reads no clock, and never changes
robots.txt or a CDN rule: a fix is a `Handoff` to SEO-X1 whose `requires_approval` (True) and `applied` (False) are not
constructor arguments. Not wired to any fetcher or CDN API; standard library plus `lookalikes` and Wave 1's parser.

| Layer | Case | Result |
|---|---|---|
| robots.txt | not fetched / final 3xx or more than 5 redirects / 429 | review |
| robots.txt | other 4xx / 5xx | every path allowed / every path blocked |
| robots.txt 2xx | over 512,000 bytes, 20,000 lines or 4,096 rules | review |
| robots.txt 2xx | a suspect rule in a group that applies (control, invisible, surrogate or separator character, other whitespace, over 2,000 characters, more than two `*`, a reserved percent escape), or a key that hides a directive | review |
| robots.txt 2xx | a near-miss token ("Claude-Bot") or a malformed value folding to the crawler's letters; a malformed value holding `*`, a look-alike of it or "%2A" ("* all", "*/1.0", NBSP then `*`) for every crawler | review |
| robots.txt 2xx | otherwise | Wave 1 picks the groups (named merged, else `*`); the gate's octet matcher decides per path (encoded length ranks, allow on a tie; review `specificity_ambiguous` when the decoded or as-written count disagrees); a path with a reserved escape is review |
| HTTP | no baseline, or a baseline that is not 2xx | review (nothing else judged) |
| HTTP | no probe / no edge results | review |
| HTTP | edge block or challenge + denied probe (401, 403 or `cf-mitigated: challenge`) | blocked (`<layer>_blocks`) |
| HTTP | edge block + 2xx probe / any other probe status or `cf-mitigated` value | review (conflict / inconclusive) |
| HTTP | no edge block + denied probe | blocked when verified, review when spoofed |

Any block reason makes the verdict `blocked`; otherwise any reason makes it `review`. Google-Extended is judged on
robots.txt only (it sends no requests; a probe or edge entry for it is refused with ValueError).

**Wave 1's parser (`primitives/robots.py`) is reused unchanged.** It differs from RFC 9309 in ways the gate closes
by rewriting the text before the parser reads it, or by routing to review (each has a test that shows Wave 1 alone
answering differently where that is observable): a leading BOM hides the first line; `splitlines` also splits at
U+2028, U+2029, NEL, VT, FF and FS-RS; any other record (Crawl-delay, Sitemap, Host) ends a run of user-agent lines,
against 2.2.4; "%2F" is decoded to "/" and "%2A" becomes a wildcard, against 2.2.2; a user-agent value starting with
"/" is read as `*`; lines past 20,000 and rule values past 2,000 characters are cut silently; there is no 500 KiB
bound; its percent handling (unquote then quote) turns a partial or invalid UTF-8 escape into U+FFFD; and its per-rule
regex backtracks (three `*` on a 2,048-character path took about 9 s, measured here). Since AEGIS round 1 the gate
uses Wave 1's parser for grouping only and matches with its own octet matcher (see below); the earlier claim that
the caps contained the backtracking was wrong and is withdrawn. **Wave 1's fetcher uses the same parser; these gaps apply there too and are reported, not fixed,
by this lane.**

**Mastery dossier** (primary source: RFC 9309, Robots Exclusion Protocol, Sept 2022), rule -> pool class:
2.2.1 groups and case-insensitive product tokens, `*` fallback -> `named_disallow`, `star_disallow_named_allow`,
`case_and_version`, `multi_agent_group`, `googlebot_is_not_extended`; 2.2.1 merged groups -> `merged_groups`;
2.2.2 longest match, allow on a tie, empty disallow, percent-encoding -> `longest_match`, `equal_length_tie`,
`empty_disallow`, `unreserved_escape_rule`, `reserved_escape_rule`, `path_reserved_escape`; 2.2.3 `*` and `$` ->
`wildcard_dollar`, `wildcard_mid`; 2.2.4 other records -> `record_between_agents`; 2.3.1.2 five redirects ->
`robots_redirect`; 2.3.1.3 4xx -> `no_robots_404`; 2.3.1.4 5xx -> `robots_5xx`; 2.5 parse limit -> `over_line_limit`,
`over_rule_limit` (500 KiB at the line in the unit tests); grammar (EOL is CR, LF or CRLF; rules before a group are
not in any group) -> `format_noise`, `separator_in_rule`, `rules_before_agent`. HTTP: RFC 9110 401 / 403 semantics ->
`origin_denied`, `waf_block`, `cdn_block`. Cloudflare's documented `cf-mitigated: challenge` response header ->
`bot_fight_challenge`, `challenge_header_only` (Cloudflare only). **UNVERIFIED** and so not encoded as rules:
whether Google-Extended falls back to a Googlebot group (the gate applies plain RFC matching, so it does not);
whether Bingbot follows an msnbot group; exactly which misspelt or prefixed directives Google accepts (since round
4 every key that looks like a directive is review, a superset); how Google treats a BOM and 429 (the gate drops the BOM and sends 429 to review, stricter than 2.3.1.3).

**Bars measured on the DEV seeds** (pool `poolgen/ai_crawlers.py`, 220 configs and 1,100 crawler verdicts per seed;
spec bar >= 99% on >= 200 configs): dev-a, dev-b, dev-c and three more seeds, 0 mismatches on verdict, finding, reason
codes and blocked paths (6,600 of 6,600); a grader self-test proves one flipped verdict is noticed. The pool's oracle
(`ai_crawlers_oracle.py`, its own RFC reader with a dynamic-programming matcher) agrees with the planted key on the
DEV seeds and a fresh random seed. 27 hand mutations of the gate's guards (each limit, each suspect check, the BOM and
line-end rewrite, the record rewrite, the placeholder, each HTTP rule, the exact-type checks, the error wrapper,
`requires_approval` / `applied`) each fail at least one test. Cost per run: no network and no LLM calls (the report
says so); a whole DEV seed takes well under a second.

**Must-nevers and their tests:** changing robots or CDN rules itself ->
`test_must_never_change_rules_itself_every_fix_is_an_approval_gated_proposal` (every handoff on the three DEV seeds
goes to SEO-X1, needs approval, is not applied; neither can be set by a caller) and
`test_must_never_fetch_or_write_the_module_has_no_io` (an import allowlist and no `open` / `exec` / `urlopen`-style
calls in the module); fetching -> the same plus `test_no_socket_is_touched`; mutating the caller's input ->
`test_the_input_is_never_changed_and_the_answer_is_deterministic`.

**Disclosed limits:** the edge results are taken as reported (the gate does not re-run CDN precedence, so a wrong CDN
trace gives a wrong answer); a spoofed probe that is refused is always review, because a request that only carries a
crawler's name cannot show what the real crawler gets; one robots.txt fetch is used for every crawler (a site that
serves robots.txt differently per user agent is not seen); X-Robots-Tag, meta robots and `noai`-style page directives
are out of scope (they govern use, not access); a look-alike letter in a rule path (a Cyrillic "a" in "/admin") is
matched as the RFC says (no match) and not flagged; the look-alike fold is `lookalikes` (UTS #39 data plus hand
tables), so a confusable outside it is missed; specificity ranks on the encoded length, a reading of RFC 9309 2.2.2 taken
from its text and from memory of Google's robots.cc (UNVERIFIED against that source here); a disagreement with the
decoded or as-written count is review, so some correctly allowed or blocked paths go to a person; the fetch layer must decode robots.txt as UTF-8 with invalid bytes
kept as lone surrogates (as the certification adapter does), or invalid bytes never reach the gate.

AEGIS round 1 for SEO-C3 (Nov 28 2026, on ee373930), two Highs fixed. **High 1, wrong verdicts from Wave 1's
matcher:** a rule ending inside a multi-byte escape (`Disallow: /%E2%82`, `/caf%C3`) was read as reachable for all five
crawlers, because Wave 1's `_norm` decodes to Unicode and turns invalid UTF-8 into U+FFFD; the same cause made `/%FF`
block `/%FE` and `/%C0%AF` block `/%C0%AE`. The gate no longer calls Wave 1's `decide`: rule and path become octets
(an escape of an RFC 3986 unreserved character decoded; every other escape kept as an escaped octet regardless of hex
case; raw non-ASCII as its UTF-8 octets; nothing decoded to Unicode), and the longest-match rules are applied by the
gate. **High 2, super-linear time inside the caps** (4,096 two-star rules took 35.8 s in the review): the new matcher
has no regex: the first `*`-piece must be a prefix, each later piece is found leftmost after the previous one, and with
`$` the last piece must be a suffix at or after that point, about O(rule + path) per rule. Measured here on the
review's worst case (4,096 two-star rules, 241,678 bytes, 8 paths of 256 characters): 0.10 s wall and CPU at
round 1 (corrected in round 8: the reviewer measured 0.11-0.18 s on 9b404a46, and 0.25-0.32 s here with round 8's
second, robots.cc-style reading); 1,024
rules take 0.008 s at 64-character paths and 0.009 s at 255. The two-`*` cap and the reserved-escape review stay as
fail-closed policies, no longer as time guards. Tests: 10 false allows now blocked, 3 false blocks now allowed, a
differential test of the gate's matcher against the oracle's dynamic-programming matcher on 9,000 escape-heavy
rule/path pairs over 6 seeds (0 differences), a CPU-time bound (`time.process_time`, generous 10 s) on the worst
case, and an AST check that the matcher uses no regex. The oracle's matcher was also moved to octets (it compared
`%XX` as text, so `*2F` could match inside `%2F`), and its `cf-mitigated` reading now strips only space and tab, as
the gate does (RFC 9110 OWS). The planted key did not change: the C3 pins were regenerated and are identical, and
the DEV seeds give 0 mismatches. Wave 1's `robots.py` is unchanged; its own fix is a separate lane.

AEGIS round 2 for SEO-C3 (Nov 28 2026, on 1b77f058): passed with no High (the matcher agreed with an independent RFC
reader on 24.6M pairs). Two review-level silent false allows fixed. **Specificity counted characters, not octets:**
`Allow: /%C3` (4 characters) beat `Disallow: /\u00e9\u00e9` (3 characters, 5 octets) on `/%C3%A9%C3%A9`, reachable for
all five crawlers; the gate and the oracle now count each rule's UTF-8 octets as written (allow still wins a tie), and
the reviewer's repro is a test (its case 1 now blocks). *Corrected in round 3:* this note said cases 2 and 3 were
correctly reachable and the limits said the RFC is silent on counting before or after decoding; both were wrong.
2.2.2 normalises before comparison, and on normalised octets the disallow is longer in both cases, so they block. **A malformed `*` user-agent was dropped silently:** `User-agent: * all`, or `*` then a tab, VT or
other characters, gave reachable with no review, though a reader may take it as the global group; any malformed value
starting with `*` is now `robots_ambiguous_user_agent` for every crawler, planted in the pool as
`malformed_star_agent` (4 configs per seed), with tests; `*` stays the global group (round 3: `*/1.0` no
longer does). **Info:** the
oracle's invisible set now equals the gate's (format characters, the Default_Ignorable_Code_Point table, and U+2800
BRAILLE PATTERN BLANK, which the gate now also flags since it renders blank), and the oracle's letter fold drops
accents as the gate's fold does ("\u00e9Disallow" is not a hidden "Disallow"). Re-fuzzed: a test compares the gate's
verdicts with the oracle's on 2,400 random escape-, invisible- and star-heavy robots files, and a one-off run of
50,000 more found 0 differences. Three hand mutations (octet count, the `*` rule, U+2800) each fail a test. The C3
pins were regenerated (both C3 files change with the new scenario; no other set changed); DEV seeds: 0 mismatches.

AEGIS round 3 for SEO-C3 (Nov 28 2026, on 3131789e), one High fixed. **Specificity and matching used different
octets:** round 2 counted the rule's UTF-8 octets as written while matching on normalised octets, so a raw rule lost
to a shorter escaped one: `Disallow: /\u5546\u54c1/\u975e\u516c\u958b` beside `Allow: /%E5%95%86%E5%93%81/`,
`/gr\u00f6\u00dfe/privat` beside `/gr%C3%B6%C3%9Fe/`, and plain `/abc/x` beside `/%61%62%63/` were reachable (25 of
25 false allows in the review's repro). Specificity is now the length of the same normalised octet sequence `octets`
builds for matching (each octet counts 1, whether raw, a decoded unreserved escape or a kept escape; `*` and `$`
count 1 as before), in the gate and the oracle. Equivalent spellings (`/%41` and `/A`, `/%E3%83%84` and the raw
character) now tie and go to allow, which also fixes the round-3 false-block item. The repro shows 0 false allows;
its five cases and 7 equivalent-spelling ties are tests, and the pool plants `mixed_spelling_specificity` (8 configs
per seed: three raw-beats-escaped blocks, three equivalent-spelling ties, in Spanish letters because the shared
fixture scan allows no others in paths; the repro's CJK and German cases are unit tests). Review items: a user-agent value is
stripped of space, tab, VT and FF before it is read, so `\x0b*` and `\x0c*` are the global group (planted as
`ascii_ws_star`); a malformed value holding `*`, a look-alike of it (full-width, asterisk operator, Arabic five-pointed
star, heavy asterisk and others in `STAR_LIKE`) or "%2A" anywhere once invisible characters and whitespace are set
aside, including NBSP, U+3000 or ZWSP before `*` and `*/1.0`, is review for every crawler (`malformed_star_agent` now
draws from 11 such forms); the oracle now uses exactly the gate's look-alike fold and invisible test through a
byte-identical vendored copy of `lookalikes.py` in `poolgen/` (a pool test pins its bytes to seo-py's), which is the
one shared piece besides `common.py`; the reviewer's 8 hand cases are tests. A fresh end-to-end differential over
random raw / escaped rule pairs (rules cut partway through an escape, with `*` and `$`) is a test (4,000 cases) and
ran 100,000 more one-off: 0 differences between gate and oracle. Five hand mutations of the new guards each fail a
test. The C3 pins were regenerated (C3 files only); DEV seeds: 0 mismatches.

AEGIS round 4 for SEO-C3 (Nov 28 2026, on a614538d), one High: a regression from round 3. **History:** round 1
ranked by Wave 1's characters as written; round 2 by UTF-8 octets as written; round 3 by decoded octets (the sequence
used for matching). Each reading gave false allows on the others' cases: round 3 let `Disallow: /\u5546\u54c1/` lose
to `Allow: /*/index.html` (8 decoded octets against 13), though its encoded form is 20. **Now:** the gate ranks on the
canonical ENCODED length, which is what 2.2.2's "percent-encoded prior to comparison" describes and, from memory, how
Google's robots.cc ranks (UNVERIFIED here): an unreserved escape counts 1, every other octet (a kept escape, raw
non-ASCII as UTF-8, a "%" that starts no escape) 3, `*` and `$` 1, allow on a tie. **Ambiguity guard:** the winner is
also computed with the decoded count and the as-written count; when any of the three gives another allow / block
answer for a path, that crawler gets `specificity_ambiguous` (review) for it, never reachable / ok and not a blocked
path. The oracle applies the same three counts and the same guard (its own code: an encoded size from its octet
list, plain loops), so its key expects review there. Round-2 and round-3 notes above are superseded where they
describe the counting. Results: the six cases of inq4 `specificity4.py` are all review (none reachable; that script
counts every non-blocked verdict as a false allow, so it still prints 30 against the guard's review answers); inq3
`specificity3.py` gives review on all five (0 false allows) and inq2 `specificity.py` gives blocked or review on all.
The pool's `mixed_spelling_specificity` (10 per seed) now has blocked, reachable and review rows. Tests: the 15
specificity rows, the six inq4 cases, and a differential test that over random raw / escaped rule pairs the gate is
never reachable when any reading blocks (more than 300 qualifying pairs); gate against oracle, 100,000 mixed-spelling
pairs and 50,000 robots files one-off, 0 differences. **Review item, lenient directives:** a key that is not exact
but whose folded letters equal, start with or are within two edits (Levenshtein) of user-agent, allow or disallow, or
a known key followed by whitespace and no colon (`Disallow /`, `Disallowed:`, `User-agents:`, `Disalow:`,
`Diasllow:`), is `robots_suspect_rule` for every crawler; the reviewer's 36-form grid (26 had been reachable) is a
test, ordinary records (Crawl-delay, Host, Sitemap, Request-rate, Noindex, Clean-param) stay ignored, and the pool
plants `lenient_key` (5 per seed). **Info:** `STAR_LIKE` gains U+2051, U+229B, U+A673, U+273B, U+273D, U+274B,
U+2736, U+20F0 and U+1031F, and "%252A" is star-like. Six hand mutations of the new guards each fail a test. C3 pins
regenerated (C3 files only); DEV seeds: 0 mismatches.

AEGIS round 5 for SEO-C3 (Nov 28 2026, on af05f89d): the specificity ruling held (0 false allows over 61,785 fuzzed
verdicts). One High fixed: **a misspelt key with whitespace for a colon** (`Disalow /private`, `Diasllow\t/private`,
`Disallowed /private`) was reachable for all five crawlers, because the no-colon branch compared the first word's
letters for equality only. The directive-like test (equal, starts with, or within the edit limit) now runs on the
first word of every line that has no colon, cut at whitespace, `=` or a look-alike colon (U+FF1A, U+FE55, U+2236,
U+0589, U+A789); the 14 typo forms, 8 colon stand-ins and the reviewer's lenient-key list are tests (0 silent).
Review items fixed: **line separators** (VT, FF, FS, GS, RS, NEL, U+2028, U+2029) anywhere in the file now send every
crawler to review (`line_separator`), since a `splitlines` reader, Wave 1 among them, sees a directive after one
inside a comment or a Sitemap value; this supersedes round 3's reading of `\x0b*` as `*` (that file is now review).
A test pins the set to exactly the characters `str.splitlines` breaks at besides CR and LF, and 32 separator / host
combinations, including the reviewer's 12 (60 verdicts), are tests; planted as `separator_hides_directive`, and the
scenarios that already carried such a character now expect `line_separator` too. **Ambiguity with want=block:** the
round-4 note promised "never reachable / ok", but a crawler the client wanted blocked, with one path blocked and
another ambiguous, came back blocked / ok; now any `specificity_ambiguous` or `path_ambiguous_encoding` path with
want=block makes the verdict review, unless a whole-site block (robots 5xx, a CDN / WAF / bot-fight block or a
refused verified probe) already covers every path; with want=allow the blocked path still makes it blocked /
blocked_but_wanted. The gate, oracle and generator apply the same rule, with tests. **Over-blocking:** "allow" now
takes one edit, not two (two caught "All", "Low", "Flow", "Slow", "Below", "Hallo", "Ally"); "user-agent" and
"disallow" keep two. Re-measured on the reviewer's 33 ordinary records: 7 still go to review, down from 14:
`Alloy` and `Aallow` (one edit from "allow") and the prefix forms `Allowed-Origins`, `Allow-AI`, `Disallows-list`,
`Disallow-AI-training`, `Useragent-note` (accepted: a key that starts with a directive word costs a person's look,
and is never silently dropped). Gate against oracle over 85,000 fuzzed files and rule pairs (with want=allow and
want=block): 0 differences; five hand mutations of the new guards each fail a test. C3 pins regenerated (C3 files
only); DEV seeds: 0 mismatches.

AEGIS round 6 for SEO-C3 (Nov 28 2026, on cc41ed2a), two Highs in the key detector, fixed. **Typo stems with a
suffix:** Google's parser (robots.cc, as the reviewer recalls it: UNVERIFIED here) reads any key that STARTS WITH
disallow, dissallow, dissalow, disalow, diasllow or disallaw as Disallow, so `Disalowed: /x`, `Dissallowing /x` and
`Disallaw-all: /x` were silently reachable (100 of 106 forms). A key is now directive-like when its folded letters
start with user-agent, allow, disallow or one of the five typo stems; share 4 or more leading letters with one; are
within two edits of user-agent or disallow, or one of allow, as a whole word; or have a first 5-10 letters within
those edits of the directive's first 5-10 letters, whatever follows. "allow" keeps one edit in that last rule too
(two would bring back "Below" and "Hallo"). All 106 forms are tests. **`User_agent:` was a user-agent line** (as Wave 1
reads it); Google's parser, urllib.robotparser and RFC 9309 do not accept it, so there the crawler falls to the `*`
group (20 of 20 false allows). Only the exact key `user-agent`, `allow` or `disallow` (any case) is a directive now;
`user_agent`, `useragent`, `Dis_allow` and other near forms are `robots_suspect_rule` for every crawler. **Review:** a
colon-less line is cut at any Unicode whitespace (`\s`, so NBSP, U+3000, en space and ogham space), "=" or a
look-alike colon (now also U+FE13, U+02D0, U+A4FD, U+0703, U+05C3, U+2982, U+FE30), and its first word is tested
whatever follows, so `Disallow\u00a0/private` and a bare CR between key and value are review. **Oracle
independence:** the oracle's key rule is rewritten separately (this note first called it broader; round 7 measured
it as a strict subset of the gate's, so it is narrower): any key that is not
exactly user-agent / allow / disallow or a known record (sitemap, crawl-delay, host, clean-param, request-rate,
visit-time, noindex) and shares 4 or more leading letters with user-agent, allow, disallow or a Google typo stem
(the stems had to be added: "Dissallow" shares only "dis" with disallow) is review; the gate includes that rule, so
it is at least as broad. Gate and oracle therefore no longer agree exactly on fuzzed files; the exact round-2 fuzz
is replaced by a property test that the gate is never reachable where the oracle reviews or blocks (16,000 verdicts,
0 breaches), and the pool, which plants both Highs (`lenient_key` gains the typo-suffix forms, new
`underscore_agent`, 5 per seed), still matches row for row. The reviewer's repros: `googlekeys6.py` 0 silent of
106, `underscore6.py` 0 false allows, `keyattack6.py` 0 silent of 36, and the multi-reader `diff6.py` 0 false allows
and 0 false oks over 19,418 verdicts (78 and 77 before). Ordinary records re-measured: 8 of 33 go to review (round
5's 7 plus `Disclaimer`, whose first five letters are one edit from disallow's). Five hand mutations of the new
guards each fail a test. C3 pins regenerated (C3 files only); DEV seeds: 0 mismatches.

AEGIS round 7 for SEO-C3 (Nov 28 2026, on 64233083): the key detector held (0 misses over 185,625 forms), 18
modelled readings found 0 false allows, fresh seeds and must-nevers held. **Lead ruling on the reader set:**
Python's `urllib.robotparser` is OUT. It is a known non-conforming library (substring group matching, first-match
rule order, record-end quirks) and nothing shows any of the five target crawlers uses it; the reader set is RFC 9309
plus Google's robots.cc. The gate does not model urllib's matched-length ranking, its dropping of a mid-pattern `$`,
or its ending of a user-agent run at Crawl-delay / Request-rate; those three cases still differ from urllib, by
ruling. Two of its cases are real RFC / Google ambiguities and now fail closed: **a versioned token**
(`User-agent: ClaudeBot/1.0`: the RFC product-token grammar says it is not ClaudeBot's group, Google strips the
version) is `robots_ambiguous_user_agent` for that crawler; **a partial token** (`Claude`, `SearchBot`, `bot`: an
operator often means their crawler) is review for every crawler whose token's letters contain it as a proper part,
when that crawler has no exact group of its own (`Googlebot` is not a part of Google-Extended). Both are planted (the
old `case_and_version` scenario, which expected a block, now expects review; new `partial_agent`, 6 per seed) and
the reviewer's 2 + 3 cases and 9 more from `urllib_agent7.py` are tests (that script: 0 false allows of 110).
**High, a false claim:** the round-6 note and the oracle's comments called the oracle's key rule broader than the
gate's; measured, it is a strict subset (gate only 21,330 forms, oracle only 0). The wording now says narrower and
written separately, the gate at least as broad; a property test asserts that every key the oracle sends to review
the gate sends too (and keeps the "never reachable where the oracle reviews or blocks" check). **Disclosed:** for key
forms the oracle can only catch gate misses inside its own narrower rule; outside it, key detection rests on the
gate's unit tests and the reviewer's form lists. **Over-blocking, accepted:** the reviewer measured 15 of 20 further
common keys going to review (Disclosure, Discount, Dismiss, Display, Disabled, User, Users, Userinfo, Allocation,
Alloc, Disaster, Discuss, Distro, Discord, Disqus), on top of 8 of the 33 ordinary records; not narrowed (a review
costs a person's look; a missed directive is a false allow). Three hand mutations of the new rules each fail a test.
C3 pins regenerated (C3 files only); DEV seeds: 0 mismatches.

AEGIS round 8 for SEO-C3 (Nov 28 2026, on 9b404a46): the two token rules, the must-nevers and 30 fresh seeds held.
One High: against the reviewer's emulation of Google's robots.cc (from memory; it passes 17 of 17 remembered unit
tests), the gate gave 6 false allows and 5 false oks out of 11, because robots.cc compares unreserved escapes
literally (`/%61` does not match `/a`), upper-cases the rule's hex but not the path's, lets `Allow: /x/index.html`
also allow `/x/`, cuts lines at 16,663 bytes and ranks by escaped length. **Lead ruling, the same fail-closed
pattern:** the gate does not switch to robots.cc semantics; robots.cc is one more reading. `rcc_blocked` is the
gate's own robots.cc-style reading, written from that description, not from the emulation's code (UNVERIFIED against
robots.cc itself): rule hex upper-cased, raw non-ASCII written %XX, nothing decoded, the path as given, `*` and `$`,
an allow ending in `/index.htm(l)` also allowing its directory exactly, escaped length ranking, allow on a tie. A
path where it decides otherwise than the gate's RFC verdict is `reader_disagreement`, a per-path review like
`specificity_ambiguous` (so want=block with such a path is review, never blocked / ok); `/robots.txt` stays allowed in
both. **Long lines:** any line over 16,663 UTF-8 bytes is `long_line` for every crawler; that review comes before any
path is judged, so the robots.cc-style reading never needs to model the cut itself. **Review item:** a malformed
user-agent value's leading `[A-Za-z_-]` run (Google's token: `Claude3`, `Claude 3`, `Claude.ai`, `bot2`) falls under
the partial-token rule; this also reaches the earlier invisible / look-alike / invalid-UTF-8 agent cases, whose
leading run (`C`, `Cla`, `G`) is part of other crawlers' tokens, and the pool now plants that. **Product note:** a
reachable Google-Extended result carries a `notes` entry when a Googlebot group of its own blocks paths (Google-
Extended content is gathered by Googlebot's crawl); notes never change a verdict. **Claims fixed:** the code comment
that the encoded reading is "as Google's parser is understood to" rank now says it is what 2.2.2 describes, with
robots.cc checked separately; the round-1 timing figure is corrected above. The oracle applies the same three rules
with its own code (a character-level dynamic-programming matcher for the literal reading, its own escaping, its own
long-line and leading-run checks). Pool: the existing `/%7euser/` against `/~user/home` row is now
`reader_disagreement`; new `robots_cc_differs` (6 per seed: unreserved escape both ways, lower-case hex, the
index.html directory, escaped-length priority) and `long_line` (3 per seed); `partial_agent` gains `Claude3`,
`Claude.ai`, `Claude 3` and `bot2`. Tests: all 11 robotscc8 cases (review, never reachable / ok), the robots.cc
reading on its own, the 16,663-byte boundary, the 53 token values of tokens8 under both `*` fallbacks (covering its 72 ruling misses), the
Googlebot note. The reviewer's scripts now show 0 false allows and 0 false oks in robotscc8 and 0 ruling misses in
tokens8 (72 before). Seven hand mutations of the new rules each fail a test. C3 pins regenerated (C3 files only);
DEV seeds: 0 mismatches.

AEGIS round 9 for SEO-C3 (Nov 28 2026, on f5c482a1): fresh seeds, the must-nevers, the 78-reading grid and the long
exhaustive reruns held. Two Highs, both in the robots.cc-style reading. **Index rule:** robots.cc derives `<dir>/$`
for an allow whose text from its last `/` STARTS WITH `/index.htm` (`index.html$`, `index.html?x`, `index.htm*`,
`index.htmlx`, `index.html.gz`), not only one that ends with `index.htm(l)`; the gate and the oracle used the
narrower rule, giving 45 false oks out of 55 in rcc9_index under want=block. Both now use the starts-with rule (the
derived pattern ranks by its own escaped length, so `/*/index.html$` gives `/*/$` and still loses to `/shop/`).
**/robots.txt exemption:** it matched on decoded octets, so `/%72obots.txt` and the like were exempt from both
readings (20 false allows in rcc9_robotstxt). Only the literal path `/robots.txt` is exempt now; every other
spelling goes through both readings, so `Disallow: /` blocks it and `Disallow: /robots.txt` sends it to
`reader_disagreement` review. **Timing (review, accepted, not optimised):** the reviewer measured 0.70 s CPU
(timing9 worst, 0.696 s, long escaped rules, 499,014 bytes) and 1.61 s CPU on the round-5 timing5 cases with the two
readings of round 8. Tests: all 55 rcc9_index cases (50 review, 5 blocked / ok where robots.cc blocks too), index-rule
edges, all 20 rcc9_robotstxt cases and the disagreement guard on a decoded spelling. Pool: `robots_cc_differs` gains
three index-rule allows and a `/%72obots.txt` case. The reviewer's scripts now show 0 false oks and 0 false allows.
C3 pins regenerated (C3 files only); DEV seeds: 0 mismatches.

