# ADR 0024 — Compliance (38) deployed as the hard gate, with the US service area

Status: **WIP, not merged** (branch `feat/compliance-gate-deploy` from `golive-next-2026-10-30` `8d20e83`). Founder
decisions of Oct 30, 2026, approved by Andre for this build. Amends ADR 0006 (Compliance architecture), ADR 0009
(Finance), ADR 0017 (SEO) and ADR 0020 (Revenue Recovery store connector). Nothing here has been applied to Railway.

### Local detection integration verification

The detection live harness uses an authenticated loopback Compliance protocol fixture (`devtools/live_compliance.py`)
with runtime-generated credentials. An ALLOW first lets the registered-client scenario reach its original
record-first `LEDGER_UNAVAILABLE` and missing-snapshot `NOT_SYNCED` checks. The same client is then refused, expired,
and unavailable; sync, snapshot and the orchestrator scan must refuse each time without writing a ledger entry or
contacting a store. Invalid detection authentication must make no socket attempt. The socket audit has a positive
control and permits only the exact fixture and probe ports, including for loopback destinations.

This fixture verifies the HTTP integration contract, not Compliance's rule engine or a real Shopify store. Run the
usual detection `devtools/live_run.py` with the local ledger binary and the repository-pinned Go toolchain; no
operator token or provider connection is needed. Compliance's own live harness separately exercises its real
rule/register behavior. Production adapters and service-area decisions are unchanged.

## Context

The AEGIS review of Oct 30, 2026 ("is Compliance (38) enforced across the go-live flow?") found compliance-py built
but not enforced: not deployed, no Dockerfile, and no go-live service asking it anything (findings C1, C2). Activation,
invoicing and store reads ran with no jurisdiction or sanctions check; Finance's thin client hard-coded the
jurisdiction and sanctions reads as unavailable (M1); the register's 10 platform rows expired on Oct 26 and 23
guidance rows expire on Dec 25 with nothing scheduled to notice (H2); the suite never ran on today's date (M3).

Andre's decisions (Oct 30, 2026):

1. **Service area.** ZBM and ZBC do business only with clients located in a US jurisdiction: the 50 states, the
   District of Columbia, Puerto Rico, Guam, the US Virgin Islands, American Samoa and the Northern Mariana Islands
   (founder update of 12:51 the same day, which widened the morning's 50 states + DC + PR + GU). The US Minor Outlying
   Islands (uninhabited) are left out: the model does not need them for completeness. Everything else is refused
   because it is not the US (Canada, the UK, France, the EU, every other country). Plus OFAC: refuse anyone on the
   SDN/consolidated lists.
2. Compliance deployed on Railway as a **private** service, with its volume (daily backups), ledger connection and
   tokens declared but never stored; a daily scheduled job; gates closed until C-11 has passed.
3. **Gates, fail closed.** Client activation for SEO paid audits and Revenue Recovery store connections needs a current
   Compliance activation decision (jurisdiction in the area, sanctions screening recorded, legal documents current);
   Finance invoice approval/issuance and billing readiness need it too; payouts stay blocked.
4. The client's jurisdiction is recorded at activation; rule expiry is reported, never silently extended; a
   per-jurisdiction sales report flags 75% of each economic-nexus threshold (memo MEMO-FIN-CQ-11-2026-10-30).
5. **Re-screen every 90 days** (founder decision of Oct 30, 2026, 16:04): a client's activation stays current for 90
   days after its recorded OFAC search (HR-14 `rescreen_after_days`); after that the client is re-screened and
   re-activated before it is served again.

## Decisions

### 1. The allowed set is one reviewed rule parameter (seed v2)

`HR-05 parameters.operate` lists the allowed codes one by one: `US-AL` … `US-WY` (50), `US-DC`, `US-PR`, `US-GU`,
`US-VI`, `US-AS`, `US-MP`, and `PR`, `GU`, `VI`, `AS`, `MP` (a territory may be declared either way; Compliance reports
it by its own two-letter code). `US` itself is not in the list, so a subdivision is never admitted by its country
prefix (`US-UM` is refused although `US-CA` is operate); a bare `US` person still needs a state
(`region_required`). A campaign *target* may be the bare country `US` (`HR-05 parameters.target_countries`), meaning the
allowed states. The service area is the United States only: every place outside it is refused because it is not the
US (`HR-07 parameters.unlisted: refuse`), not by any further choice. As defence in depth, `HR-07 parameters.refuse`
also lists the places under OFAC comprehensive sanctions (US-OFAC-04): Cuba, Iran, North Korea, Crimea and Sevastopol
`UA-43`/`UA-40`, the so-called DNR/LNR `UA-14`/`UA-09`, and Zaporizhzhia `UA-23` and Kherson `UA-65` under
US-OFAC-04's "other occupied regions" reading. HR-07's text names each code and gives that sanctions basis (AEGIS F-13,
r2 N-7; founder decision of Oct 30, 2026, 16:04). The resolver ignores the parameters of a `superseded` row.

Changing the area is a register amendment of HR-05 that only Andre approves (test:
`test_payout_for_foreign_and_entity_payees` adds `GB` by an approved amendment). The area applies to every lane:
clients, ZBC brands, campaign targets **and creators** (clippers). That is the fail-closed reading of "everything else
is refused"; ZBC payouts are blocked anyway. A creator in any of the five territories is not a foreign payee.

**Seed v2 instead of an amendment proposal.** The register's only path to a rule in force is Andre's approval of a
proposal; the seed is the first proposal, and it has never been approved on any deployment (Compliance was never
deployed). So the decisions are written into the seed itself (`seed_version: 2`, generated Oct 30, 2026) and its new
SHA-256 is pinned (`config.PINNED_SEED_SHA256`, `service.SPEC_SEED_SHA256`, test H.29); `source_report` records seed
v1's hash (`4e3821d0…584d`), and v1 stays in git. Andre still approves it, as one decision, before anything is in
force. Built from v1 by `services/compliance-py/devtools/make_seed_v2.py` (row changes only; it reproduces the
pinned file byte for byte):

- **HR-05, HR-07** rewritten as above (`verified_at` 2026-10-30, `effective_date` null: in force from the approval).
- **17 rows superseded, unchanged otherwise, with a note** ("Superseded Oct 30, 2026: outside the US service
  area (HR-05, founder decision). Kept for history."): HR-06 (the EU kit), EU-GDPR-27, EU-AIACT-50, EU-EAA,
  FR-LOI-2023-451, IT-AGCOM, ES-RD444, ES-LABEL, DE-UWG-5A, NL-CVDM, IE-LABEL, UK-HIDDEN-ADS, CA-COMPBUREAU,
  CA-QC-LAW25, CQ-05, CQ-06, CQ-14. They described serving those markets; nothing is deleted. Kept as they were: rows
  about recipients or outreach (HR-08 no cold outbound to Canada, CA-CASL) and CQ-07 (it still blocks a marketplace
  flag).
- **HR-14** (house rule, activation, lanes `client`, `zbc_brand`): Andre's OFAC search recorded, no match, SDN and
  Consolidated, no older than `max_age_days` (30); an activation stays current for `rescreen_after_days` (90, Andre's
  decision 5 above). Like
  every house rule it has no `source_url` (the OFAC pages are `additional_sources`), so Andre can amend it.
- **HR-15** (house rule, activation, lane `client`): Legal (37) confirms each `required_doc_ids` (`client_msa`)
  version the client accepted is Legal's current version with the same hash, and the acceptance is this client's
  (`party_ref client:<id>`, the reference Finance uses) with sufficient evidence.
- **US-SALESTAX-NEXUS** (guidance, `control` gate only, **unverified**: the threshold table is a vendor's): the
  thresholds as parameters with their sources — default `$100,000.00`; California `$500,000.00` (CDTFA); Hawaii,
  Nevada, Puerto Rico also 200 transactions; alert ratio `0.75`. Other states' own thresholds are not individually
  verified (stated in the row). Finance's report has three windows: the trailing 12 months, the calendar year and the
  previous calendar year (AEGIS F-11), and flags on any of them. Guam, the US Virgin Islands, American Samoa and the Northern Mariana Islands get **no
  number**: no verifiable threshold source was found for them, so `parameters.check_before_first_client` records
  "local gross receipts/business tax — check before first client" and Finance's report shows that check (and flags the
  territory) instead of a ratio.

HR-14 and HR-15 take effect on 2026-10-30 (`effective_date`), the decision date: the suite's older scenarios, pinned to
Sep 26, keep testing the engine as it stood, and every new test runs on or after Oct 30.

### 2. Sanctions: a recorded search, not an API

No vetted offline OFAC list exists in the repository and an unvetted external API is not called. Andre searches OFAC's
Sanctions List Search and records it: `POST /compliance/v1/sanctions/attestations` (his token only; body: subject,
lane, `searched_at`, `list_version`, `lists`, `tool: ofac_sanctions_list_search`, `result`, `evidence_sha256` of the
saved screenshot/export, `searched_name_sha256` — never the name). It is recorded on the ledger first
(`sanctions_attestation_recorded`). A `potential_match` or `match` opens a hold that the API cannot release (refuse on
any hit; never investigate around it). The activation fact `sanctions_attestation_id` names the record; HR-14's check
(`client_sanctions_attested`) refuses a missing, foreign, stale, future-dated, partial-list or non-clean record, and a
record made for another lane (a ZBC brand search does not activate a ZBM client; AEGIS F-7).

The record is Andre's assertion (AEGIS F-8): `evidence_sha256` is the hash of a file the service never receives. Keep
the saved export or screenshot itself where it can be checked against the hash later (the founder's evidence folder or
Legal's document store); a `searched_at` may be up to `max_age_days` old, which only shortens the activation.

### 3. Legal wired to Compliance

`legal_client.HttpLegal37` (Compliance → Legal, caller `compliance_38`) reads `GET /legal/v1/documents/{id}/current`
(Legal's section E.1 answer) and `GET /legal/v1/acceptances/{id}` (now open to `compliance_38` in legal-py). Wired only
when the three `COMPLIANCE_LEGAL_*` settings are set (a partial set refuses the start); otherwise `NotBuiltLegal37`
answers unavailable and every client activation is refused. Bounded (10 s total, one retry on a transport error or
5xx, 256 KiB cap, no redirects); a Legal on an unpinned seed is unavailable.

### 4. The client activation status (what the other departments read)

`GET /compliance/v1/clients/{client_id}/activation[?lane=client]` (callers `finance_31`, `seo_02`, `revenue_recovery` —
detection-py — and `onboarding`, or Andre's token; any other caller 403, AEGIS F-9; read-only; reasons and sanctions
ground only to Finance and Andre, section 4a) answers
`{decision: ALLOW|REFUSE, current, ruling_id, jurisdiction, valid_until, reasons, seed_pinned, ...}`. **ALLOW only when
all hold now**: the latest activation ruling for the client allowed it; every rule it evaluated is still `verified` in
the register in force (an expired rule is never extended: on Dec 25, US-OFAC-04 turns every client to REFUSE until it
is re-verified) **and says what it said then**: the ruling records a fingerprint of each rule it relied on (id,
jurisdiction, obligation, gates, applies_when, check, parameters, effective_date; for HR-05 and HR-07 everything
but `parameters`, which the live area check below covers, AEGIS r2 N-1) and any approved amendment of one of
them refuses until the client is re-activated, while a re-verification (`verified_at`/`expires_at` only) does not; the
client's recorded jurisdiction and campaign targets are `operate` under the service area **in force now** (HR-05
`operate`, HR-07 `refuse`), checked on every call independently of the fingerprints (AEGIS F-1: a client in a state
removed from HR-05, or in a region added to HR-07, is refused at once); the register gained no activation rule since
the ruling; no control blocking activation is red (C-11;
C-04 blocks creators only, ADR 0006 choice 8); no hold is open on the client; its OFAC search is within
`rescreen_after_days`, for this lane. `jurisdiction` is the recorded code (`US-CA`, `US-DC`; `PR`, `GU`, `VI`, `AS`, `MP` however declared).

HR-15 (the client's documents) is checked at activation, not on every status call (AEGIS F-6): the status is a
read-only path that writes nothing to the ledger, while every call to Legal is a recorded crossing (record first), and
asking Legal on each status read would make Legal's availability a condition of every invoice, SEO run and store read.
A superseded MSA or an acceptance found insufficient therefore takes effect when the client is next activated (at the
latest at the 90-day re-screen); when Legal publishes a new MSA version that must bind existing clients, re-activate
them (the gate then asks Legal).

Callers treat anything but `decision == ALLOW`, `current == true`, `seed_pinned == true` with a ruling id and a
jurisdiction as a refusal, and an unreachable or malformed answer as unavailable (refused too):

| Caller | Where | Refusal |
|---|---|---|
| finance-py (`finance_31`) | invoice approval (`decide_invoice`, approve only), billing readiness, every Stripe checkout request, before the idempotent replay and before an open page is handed back; on a REFUSE every open page of the client is expired at Stripe, and the hourly `stripe-sessions` job closes the open pages of any client now refused (an outage closes nothing) (AEGIS F-5); Compliance is read again after a page is made, and anything but ALLOW (an outage included) expires that page and refuses (AEGIS r3 N-9); a Stripe payment is booked after a fresh read: when the client is refused, or Compliance is unreachable, it is booked as received but the invoice is `held_compliance` (`refused` / `unverified`): no client receipt, no media vendor payment, `held: true` in the invoice status seo reads (`INVOICE_HELD`), a `compliance_hold` / `compliance_unverified` break for Andre (AEGIS r3 N-9, r4 R4-1). The hourly job re-asks Compliance for unverified holds (ALLOW releases, REFUSE converts to refused). A hold is released only by `POST /fin/v1/invoices/{id}/compliance-hold/release`: `refund` with an F7r refund entry of that payment's receipt, after the payment entry in the journal, the refunds covering the held amount; or `compliance_allow` with a current ALLOW read at that moment (a receipt only if nothing was refunded); the generic break resolution refuses these breaks (R4-2, r5 R5-1). **A hold grounded in sanctions** (Compliance's `sanctions_grounded`: an open sanctions_match hold, or the client's place on HR-07's sanctions list) is never released by a refund or an ALLOW: OFAC's blocking rules apply (report within 10 business days, 31 CFR 501.603 / 501.604), and only `ofac_authorization` releases it, with the SHA-256 and kind of the OFAC document: a license, an unblocking report filed under 501.603(b)(3) for a false positive (OFAC FAQ 1196), or a Compliance Release (501.806) (r5 C1, r6 N5). The marker is computed even when the latest ruling refused (every activation ruling records the place and targets), an absent or malformed flag counts as sanctions, the hourly job upgrades any held client's hold when Compliance now says sanctions (never downgrades), a refund release re-reads Compliance, a later hold inherits the marker, and no checkout is made on a held invoice (r6 N1-N4). A blocked payment leaves with `ofac_authorization` and a license, an unblocking report, a Compliance Release or a `delisting` notice; every sanctions hold is BLOCKED by default. Compliance names the ground (`sanctions_ground`: `match`, an OFAC list match, or `place`, a sanctioned place or target; match wins) and Finance keeps it on the hold, sticky; an unknown ground counts as `match`. Only a `place` hold, with OFAC's written guidance that the funds be rejected (hashed, kind `ofac_guidance`), may leave with `ofac_rejected_return`: refunded to the sender (proven like a refund) and the 501.604 rejected-transaction report hashed; never a `match` (r7, r8). Each program's regulations decide blocked vs rejected (e.g. Cuba, 31 CFR 515.201 and 515.205: blocked). Only Andre's token sees the marker, the reason, the notes and the OFAC details, on the invoice and breaks reads and on `/fin/v1/audit/export` and `/fin/v1/audit/evidence`; other callers see `held`, a generic break, a generic `compliance_hold_event` with neutral event ids, and Compliance refusals as "compliance hold" in billing readiness and checkout (r6, r7 V1, r8). The job re-reads Compliance for each hold just before releasing it (R5-3); a second hold on the same invoice closes the first one's break (R5-2). These breaks are outside FC-02: the hold is enforced on the client's own invoice, so one client's hold does not freeze every payout (INFO-3) | `COMPLIANCE_NOT_ACTIVATED` / `DEPENDENCY_UNAVAILABLE:compliance_38`, both rule FIN-08 ("an absent, stale or stand-in input fails its gate"; no Finance seed change) |
| seo-py (`seo_02`) | a client tenant's paid audit, its schedule, every scheduled slot, every client report; before the invoice check; **no override** | `COMPLIANCE_NOT_ACTIVATED` 409; `COMPLIANCE_NOT_CONFIGURED` / `_UNAVAILABLE` / `_AUTH_REFUSED` / `_RESPONSE_INVALID` 503 (a slot waits) |
| detection-py (`revenue_recovery`) | every store sync and every snapshot handed to the scan path | `COMPLIANCE_NOT_ACTIVATED` 409 / `COMPLIANCE_UNAVAILABLE` 503, no store call made |

The client id is the one Finance, Legal and Compliance share (SEO: the tenant's `finance_client_id`, which must now be
bound for every client run in either invoice mode; detection: the connection's `client_id`). Finance records the
jurisdiction and ruling id on every invoice it issues. Payouts stay blocked (their V&I, OFAC provider and rail gates are
unchanged). SEO's own-properties tenants (`kind` not `client`) run without the activation check: only Andre registers
tenants and their domains, and a domain (its `www.` twin, its subdomains and parents) belongs to one tenant only
(`DOMAIN_TAKEN`, AEGIS M2/N1), so a domain already on a client tenant cannot be put on an own tenant; registering a
client's site only on an own tenant would be Andre's own act (AEGIS F-10). Finance's `sanctions_status` and `jurisdiction` reads now call `GET /compliance/v1/sanctions/status` and
`POST /compliance/v1/jurisdictions/resolve` instead of a hard-coded "unavailable" (finding M1).

### 4a. Every path that moves a client's money, and who sees why (money red team and AEGIS r9, Oct 30-31 2026)

- **Money in, by any path (RTM-01).** A bank statement line (wire, ACH), Andre's application of an unapplied receipt
  and a ZBC campaign deposit ask Compliance like a Stripe payment does: for a client not on a current ALLOW (or when
  Compliance cannot answer) the cash is booked as received but held (`matched_held_compliance` /
  `matched_held_unverified`): no client receipt, no campaign funded, the same `held_compliance` and break as Stripe.
  A deposit hold released on a current ALLOW funds the campaign then. A bank-path hold has no refund release (a wire
  return is not built): it leaves with `compliance_allow` or an OFAC ground only.
- **Money out (R9-1, R10-1).** Every route that sends a client's money out, spends it or commits it asks Compliance
  at that moment, outside the lock: a media vendor payment (`record_vendor_payment`); a campaign deposit refund
  (proposal, Andre's approval, re-payment, and every transfer attempt, retries included); and every step that pays
  creators from a brand's deposit: the creator accrual (`payout-handoffs` and the accrual job), the payout run, Andre's
  approval and the second approval, the rail funding (proposal, Andre's decision and every execution attempt) and the
  release. Each asks about the brand whose deposit the payable draws on. A refusal, an unreachable Compliance, or any
  open hold on one of the client's invoices refuses (the accrual stays pending and is retried; the run and the release
  exclude the item); on a sanctions ground Andre's approval and funding decision show him an OFAC warning (his token
  only; others read "compliance hold"). `tests/test_money_out_invariant_r10.py` classifies every state-changing Finance
  route (money out, money in, not client money) and fails when one that moves, commits or applies a client's money
  does not reach the activation check, or when a new route is not classified. The hourly `stripe-sessions` job also
  asks about every client with a funded campaign and opens a durable founder alert when one is no longer allowed
  (AEGIS r11 R11-4, below).
- **Unapplied money of a refused client (R10-4).** Money that names a client (a bank line's invoice token with the
  wrong amount or for a paid invoice; a Stripe payment whose metadata names an invoice) is booked as unapplied cash
  and, while Compliance does not ALLOW the client, held like a matched payment: the receipt carries the hold (its
  sanctions ground included) and a Compliance break; the answer is `unapplied_held_compliance` /
  `unapplied_held_unverified`, the same for any refusal. A Dashboard refund or a bank return of held money (matched or
  unapplied) is an OFAC-held refund for Andre: the hold's break and the refund's own break go high severity with a
  note naming the rejected-transaction path (the open break is Andre's alert). A held invoice refunded at Stripe stays paid-held
  until Andre releases the hold on the refund (RTM-05); a failed refund rewrites the hold's note.
- **Stripe edge cases.** A refund that later fails at Stripe (an ACH refund returned: `amount_refunded` goes down) is
  booked back (F7r reversed, once per cumulative total) with a `stripe_refund_reversed` break; `refund.*` events are read
  back like `charge.refunded` (RTM-02). Checkout pins `adaptive_pricing[enabled]=false` and the read-back refuses a
  page with it on; a payment in another currency is booked as unapplied cash with a `stripe_currency_mismatch` break
  and answered 2xx, never retried into a loop (RTM-03). A dispute larger than its charge opens a
  `stripe_dispute_anomaly` break and books nothing (RTM-08). An invoice above `FIN_MAX_INVOICE_TOTAL` (250,000.00) is
  refused (RTM-09).
- **A refund of a held payment made at Stripe** (RTM-05, R9-2) is booked as it happened, the hold stays (a sanctions
  hold is never released by it), and the hold's own break is marked: high severity and an OFAC note (report it,
  contact Stripe) on a sanctions ground, a "release with basis refund" note otherwise.
- **Nothing a non-Andre reader sees tells a sanctions hold apart (R9-2).** Every hold event id has one prefix and shape
  (`fin-hold-<40 hex>`: opened, upgraded, released, refunded); the hourly job reports one `holds_changed` count; a
  compliance break's leg, note, note hash and severity are generic outside Andre's token. The leak test compares, with
  and without a sanctions upgrade, the id prefixes and shapes, the break legs, the key shape of every exported record
  and break row, and the job summary keys. A hold that changes state still adds one generic hold event; the same
  happens when an unverified hold is converted or a second payment supersedes a hold. AEGIS r10 R10-2: the job also
  re-reads sanctions-match holds, and every refused hold it re-reads writes what an upgrade writes (the invoice, its
  break and one hold event), so a plain refusal, an upgrade and a match from the start give the same job summary,
  exported lines, generic evidence and `/integrity` to a non-Andre reader. The job's hold part runs whether or not
  Stripe incoming is on (bank-path holds, R10-6), and a held deposit released on an ALLOW funds its campaign only while
  its receipt is still matched (R10-5).
- **The rejected exit re-reads Compliance (R9-3).** `ofac_rejected_return` asks Compliance at release time: a refusal
  that now rests on a sanctions match upgrades the hold to `match` and refuses; no answer refuses.
  `GET /fin/v1/invoices/{id}/compliance-hold` (Andre's token only, read-only) shows the stored ground, Compliance's
  answer now, the merged ground and `rejected_return_possible`, to read immediately before refunding at Stripe.
- **Compliance's own answer (R9-4).** `GET /compliance/v1/clients/{id}/activation` gives the reasons and the sanctions
  ground to `finance_31` (the money gate, which shows them only to Andre) and to Andre's token. `seo_02`,
  `revenue_recovery` and `onboarding` need only the decision: a refusal reads "the client is not activated (the reasons
  go to Andre)" with `sanctions_grounded` and `sanctions_ground` null, the same for every reason. AEGIS r10 R10-3:
  `ruling_id`, `evaluated_at`, `jurisdiction` and `valid_until` are null too, so every refusal is byte-identical;
  `GET /compliance/v1/holds` is Andre's in full and `finance_31`'s as generic `compliance_hold` rows (other callers
  403); `/audit/export` and `/audit/evidence` are Andre's only; an activation ruling answered to a caller
  (`/rule`, `/gates/activation`, `/rulings/{id}`) shows its screening (HR-14) and hold items as one generic
  `andre_review` item.
- **Rule expiry early warning (RTM-06).** Compliance's readiness lists `expiry_warnings` (rules expiring within 30, 14
  and 7 days, and those a client's activation relies on), prints a WARNING line at each start and run, and `/health`
  carries `rules_expiring`; Finance's billing readiness shows Andre `compliance_rule_expiry`.
- **Identity before body (RTM-11).** compliance-py's routes and Finance's second payout approval check the caller and
  Andre's token before they validate the body, so an unauthenticated caller learns nothing from validation errors.
- **The gateway (RTM-10).** stripe-gateway forwards the event as JSON without HTML-escaping (`<`, `>`, `&` stay one
  byte), refuses a body that is not JSON, and its forward limit always fits the largest valid body.
- **Acceptances (RTM-13, legal-py).** The onboarding token records a standard form's acceptance for a client only with
  an invitation Andre issued for that client (`POST /legal/v1/acceptance-invitations`, valid 14 days); otherwise
  `ACCEPTANCE_NOT_INVITED`. AEGIS r10 R10-L1/L2/L3: an `invitation_id` from any caller must be that invitation (this
  party, document and version, unused, unexpired), else 409 with nothing written; only the onboarding path records a
  `client:*` acceptance (`hub` and `clipper_network` are refused); the commit refuses an update of a record that does
  not exist, and a replay quarantines (and `/health` flags) a record it cannot apply instead of refusing to start.
  **Superseded for clients by ADR 0028 (2026-10-31):** no caller records a `client:*` acceptance on this route, the
  onboarding token included; only the client acceptance page does, from a single-use link Andre creates.

### 4b. AEGIS r11 (Oct 31 2026): held unapplied money, founder alerts, audit reads, deviations

- **Held unapplied money (R11-1, R11-2).** Money held on a receipt is applied to no invoice: `receipts/{id}/apply`
  refuses it, asks Compliance about the receipt's SOURCE client as well as the target invoice's (money from a client it
  does not ALLOW now is not moved onto another client's books), and never resolves a Compliance break; the generic
  break resolution refuses any break of held money. Receipt holds count in `/health` `compliance_holds_open`, the hourly
  job re-reads them like invoice holds (release an unverified one on ALLOW, convert, upgrade the ground), and Andre
  releases one with `POST /fin/v1/receipts/{id}/compliance-hold/release` on the invoice release's bases and OFAC
  document kinds.
- **Finance's audit reads are Andre's (R11-3).** `GET /fin/v1/audit/evidence` and `/fin/v1/audit/export` answer Andre's
  token only, as Compliance's do: a row's `rk`, event id and payload hash let any reader recompute a hold event's real
  type. No department calls them (finance's live_run reads with Andre's token); a test asks with every caller identity.
- **Durable founder alerts (R11-4); integration point with ADR 0027.** No in-process push is relied on (`ports.push`
  is `NotBuiltPush` in production). Every condition Andre must act on is an open, persisted break recorded with the
  state change that caused it, carrying ids and categories only: a held payment or held unapplied money (its
  `compliance_hold` / `compliance_unverified` break; a refund or bank return of held money marks it high severity),
  and a client whose money ZBC holds and whom Compliance no longer allows (AEGIS r12 R12-2: derived from balances
  and holds, never campaign status: an unspent deposit in 2010, a refund owed in 2050, an open refund, held unapplied
  money or a held payment; an open, high-severity `compliance_hold` break, `kind: founder_alert`, `category:
  compliance_hold`, `subject: client:<id>`, a random id; closed by the hourly job on a current ALLOW or once ZBC holds
  none of the client's money; an unanswered Compliance changes nothing; AEGIS r13 R13-6: if it comes back, the same
  record re-opens, so the dispatcher sees the same condition return). AEGIS r12 R12-1: while open it is re-written on
  every hourly run whatever its ground, so a sanctions upgrade writes the same log lines as a plain refusal;
  non-Andre break reads show it as a generic compliance break with no client, note, severity or `checked_at` (AEGIS
  r13 R13-1/R13-5: every non-Andre row of a Compliance leg or a held refund is built from an allow-list of fields,
  `SHARED_BREAK_FIELDS`, so a field added later stays Andre's until reviewed), and
  `GET /fin/v1/integrity` gives non-Andre callers the verdict only (`status`, `checked_at`), no counters. The founder-alert dispatcher of ADR 0027 (fix wave C,
  `feat/ops-alerts-offboarding-2026-10-31`) reads open breaks of the Compliance legs as its `compliance_hold`
  category and high-severity breaks as `finance_high_break`; delivery is recorded only by that dispatcher, never by
  the break. `compliance_holds_open` (held invoices, held unapplied money, open founder alerts) keeps the heartbeat
  check red meanwhile.
- **Holds re-read under the lock (R11-5, R12-3).** Finance's own holds of the client (invoices and unapplied money)
  are read again under the lock at the accrual, the payout run, Andre's approval, the release, every rail funding
  execution, every refund payment attempt and every vendor payment, so a hold Finance booked while a step gathered its
  inputs stops it. **Accepted residual (low):** a change of Compliance's own answer after a step read it and before
  that step moves money is not seen by that step; for the release and for a refund payment there is no later step.
  Compliance's answers change through Andre's own HR-14 attestation or the re-screen job, not through adversary timing,
  and the window is the step's own gather (seconds).
- **Legal replay (R11-6).** A log line whose caller was answered with a failure is never applied on replay (quarantined
  whole); Andre reviews and acknowledges the quarantine (`GET /legal/v1/replay-quarantine`, `POST
  .../acknowledgements`), and legal's `/health` is in the heartbeat check. AEGIS r12 R12-6 / r13 R13-7: a line whose
  apply fails is rolled back in memory from a snapshot taken before the line is written. AEGIS r13 R13-3: while an
  optional caller token (`compliance_38`) is unset, legal's `/health` answers `"status": "warning"` with
  `warnings: ["optional_caller_unset:compliance_38"]`, so the heartbeat's configuration ping stays red until runbook
  step D is done (since ADR 0028's rebase review RB-L1 the alive-and-holds ping treats a warning made only of
  `optional_caller_unset:*` as alive, so an unset token never silences the hold alarm);
  a route another configured caller may use still answers 403 to a wrong token (503 only where no configured caller
  could call it).
- **The route invariant (R11-7)** discovers routes from the live app and runs each money route's behavioural proof
  (the refused client's money does not move; source and target client for an applied receipt).
- **Deviations from the AEGIS r10 fix text (accepted by AEGIS r11 unless noted):**
  1. *No campaign pause on a sanctions refusal.* Every step that spends or commits the deposit asks Compliance at that
     moment and re-reads Finance's own holds under the lock; a pause would be a second, visible state needing its own
     un-pause. The profile keeps reading `funded`; the founder alert says why nothing moves.
  2. *No payee re-screen at Andre's approval or at funding.* The payee's OFAC screen is re-read at the payout run and
     again at the release, before anything leaves; funding moves money only between ZBC's own accounts (restricted
     cash to the rail).
  3. *A refund stuck as `approved`.* When Compliance refuses the client between Andre's approval and the payment, the
     payment is `refused_at_execution`: nothing posted, nothing sent, the deposit kept in 2050. Andre recovers it with
     `POST /fin/v1/refunds/{id}/cancel` (a reason, hashed): F6 is reversed (2050 back to 2010) and the scheduler
     proposes a new refund once the client is allowed again (runbook step G).
  4. *Unapplied holds re-checked.* Shipped in r10 without re-checks; since r11 they are re-read hourly, counted in
     `/health`, releasable by Andre and never applied while held (R11-1, R11-2).

### 5. Readiness: which rules are expired and what they block

`GET /compliance/v1/readiness` (any caller) and the lines printed at every start and after every scheduled run list:
the register version and whether the seed is pinned; what closes every gate (`register_not_in_force`, a red control);
each expired row with its expiry date and gates; and the set of rows a plain US web client's activation runs through
(lane `client`, platform `web`, a US state, no flag), with what blocks it now and when each of its rows expires. On the
seed v2 approved on Oct 30: 10 expired (all platform rows plus US-STRIPE-KYC), none blocks a US web client; that set is
HR-03, HR-05, HR-07, HR-08, HR-14, HR-15, US-FTC-465-07 (expires 2027-03-25) and US-OFAC-04 (expires 2026-12-25).
A TikTok or X client is refused by its expired platform rows, as before.

### 6. The scheduler is in process

`scheduler.Scheduler` runs inside compliance-py when `COMPLIANCE_SCHEDULER_ENABLED=1`: internal controls at start and
every `COMPLIANCE_SCHEDULER_INTERVAL_SECONDS` (default 6 h, inside C-11's 24 h SLA), the Change Watcher every 24 h when
`COMPLIANCE_WATCHER_ENABLED=1`. Same service calls as the `scheduler` caller's routes, recorded first; a failed run is
printed and retried on the next 60 s tick (not at the next interval). Any other error in a tick is caught, recorded
and printed: the thread does not die of an exception (AEGIS F-4). `/health` carries the scheduler's liveness (`alive`,
last successful controls and watcher runs, `last_error` with the error class only, AEGIS r2 N-8) and answers **503** when the thread is dead or the last
successful controls run (or the start) is older than two intervals. Two failure kinds, two responses:

- **The thread is dead** (it ended without `stop()`; only something `except Exception` does not catch can end it): it
  prints `compliance scheduler: scheduler thread stopped unexpectedly (...)` and `api.main`'s hook ends the process with
  exit code 1 (`os._exit`), so Railway's ON_FAILURE policy restarts compliance (at most 10 times), and the new
  process's first tick re-runs the controls.
- **Controls fail or are stale** (ledger down, a 409 during a watcher cycle) while the thread is alive: no exit, since
  a restart would not fix the cause and would loop. The thread retries every 60 s, C-11 closes every gate after 24 h
  without a successful run (fail closed), and `/health` answers 503.

Railway runs the healthcheck only when a deployment starts, so the 503 needs a monitor (runbook: a private check on
the internal network that pings an outside heartbeat monitor only while `/health` is 200). Why not a Railway cron service: a second service would need its own image,
healthcheck exemption and a `scheduler` token held somewhere; in process there is no token to leak. C-11 still blocks
every gate until it has passed once (it is `never_run` until the first run) and whenever it is older than 24 h.

**One record per run, not per control (Dec 24 2026, the daily backup's size limit).** Every run writes one
`control_run_recorded` event and one local line, ledger first (ADR 0006 point 4); no `last_passed_at` moves without it,
so every gate still rests on a run the ledger shows. It names every internal control: `recorded_in_full` (result, detail
or status differ from last time: the control has its own `control_result` record in the same run, as before) or
`unchanged`, with the result and the local log line of its last full record. `answers_sha256` is the SHA-256 of all full
answers `{control id: {result, detail, by}}` as JSON with sorted keys, no spaces, ASCII only. The full answers of an
unchanged run are not kept again: they stand, word for word, at the named lines. The question to the sanctions provider
is still recorded first in every run; its list version is recorded when it changes. A run that is cut off has no run
record and passes nothing it did not record. Old logs, and logs that mix both forms, are read as they are.

### 7. Deployment

`services/compliance-py/Dockerfile` (the legal-py pattern: pinned digest, hash-locked wheels, uid 10001,
`zbm-entrypoint --port-var COMPLIANCE_PORT --state-dir-var COMPLIANCE_DATA_DIR`). `.railway/railway.ts`: service
`compliance` (no domain), volume `compliance-data` (`VOLUME_AS_DEPLOYED`, daily backups, `requiredMountPath /data`),
every secret `preserve()` or a reference, `COMPLIANCE_CALLER_TOKENS` interpolated from each caller's own variable
(`onboarding` is Andre-held; no `scheduler`), the Legal wiring, and the callers' `*_COMPLIANCE_*` variables on finance,
seo, detection (token files through the entrypoint) and legal. The ledger caller `compliance-py` writes `compliance`
(`devtools/ledger_callers.py`); its C-11 calls `GET /ledger/verify`, open to every caller, and `GET /ledger/entries`,
scoped to its department (ledger-rust M4), which is all `assess_log` reads.

Evaluated with the pinned SDK (railway 3.13.1) against the base commit: 2 resources added (`service.compliance`,
`volume.compliance-data`), 0 removed; on existing services only variables added, and one literal changed
(`LEGAL_CALLER_TOKENS` gains `compliance_38`). The plan Andre runs must show the same: no destroy.

## Consequences

- Day one: every client activation, invoice approval, Stripe page, SEO client run and store read is refused until
  Andre approves seed v2, the scheduler has run C-11, and the client is activated. That is the intent.
- A register change that adds an activation rule, or amends one a client's ruling relied on, turns that client's status
  to REFUSE until re-activated; re-verifying an existing rule does not. Every client's activation relies on HR-03,
  HR-05, HR-07, HR-08, HR-14, HR-15, US-FTC-465-07 and US-OFAC-04, so such an amendment refuses **every** client at once
  (re-activation needs a new OFAC search for any client whose last one is over 30 days old), and the hourly job then
  closes their open Stripe pages. The exception: an amendment of only HR-05's or HR-07's `parameters` (the service
  area) refuses exactly the clients it takes out; a widening or a re-ordering refuses nobody.
- Finance's sweep is bounded (AEGIS r2 N-4): a refused checkout closes at most 25 of the client's pages per request
  (the rest are reported "not attempted (cap)", AEGIS r3 N-13), and the job reads Compliance for at most 25 clients per
  run (rotating) outside the Stripe turn. The rotation cursor is
  in memory, so after a restart it starts again from the first client.
- On 2026-12-25 every client turns REFUSE unless US-OFAC-04 has been re-verified and approved (runbook checklist).
- The EU-kit and local-label mechanics stay in the engine but no seed v2 row reaches them; their tests now exercise the
  label functions directly and assert the refusal at the gate.

## Not done / open

- No accessibility provider and no sanctions provider: site publish (HR-09) and creator payouts stay refused (H3).
- Guam's business privilege tax and the gross receipts/business taxes of the US Virgin Islands, American Samoa and the
  Northern Mariana Islands are not researched; `US-SALESTAX-NEXUS` is unverified.
- After a refund of a held payment the invoice is `issued` again with the amount owed on paper: finance-py has no
  void or credit note for an issued invoice. Adding one is an accounting decision (a new journal flow), left open.
- A wire or ACH payment held by Compliance cannot be returned through Finance (no wire-return flow): it leaves with
  `compliance_allow` or an OFAC ground; a non-sanctions refusal you want to return needs a manual bank return and
  your accountant until such a flow exists.
- The ledger head is not anchored outside the service (money red team RTM-07), and there is no client mail adapter for
  the notices of RTM-12; both stay open.
- Finance has no email path for Andre (its client mail sends client receipts only), so an open hold is signalled
  through finance's `/health` (`compliance_holds_open`, a count) and the private heartbeat check of the runbook, which
  stops pinging while any hold is open; a daily manual check is the fallback (AEGIS r5 C2).
- Deploy seo-py before or with finance-py: the older seo parser refuses the new `held` field (AEGIS r5 C3).
- No monitor polls compliance's `/health` yet (compliance has no public domain; the runbook's private check plus
  heartbeat is Andre's step). Railway does not restart a running service on a 503; only the dead-thread exit restarts.
- The images were not built and the smoke was not run here (no Docker daemon); `railway config plan` was not run (no
  Railway access). Both are in Andre's steps.

### Finance dependency retry identity

The bounded Finance thin-client retry keeps the original request separate from the response payload. A transient connection failure or server error must retry the same method, URL and body, including a jurisdiction request ID; GET retries remain bodyless. The existing attempt limit and shared deadline remain unchanged. Permanent HTTP refusals are not retried, and a recovered REFUSE response never becomes ALLOW. Regression controls use an owned mock transport and cover recovery, repeated unavailability and permanent refusal.
