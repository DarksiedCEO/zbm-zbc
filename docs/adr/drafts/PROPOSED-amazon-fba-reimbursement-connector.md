# ADR draft — Revenue Recovery on Amazon: a read-only FBA reimbursement connector

Status: **PROPOSED, not accepted, nothing built.** For Andre's decision. Written by Lane P (eng-leak-18, Dec 9 2026)
alongside the file-based check `fba-reimbursement-v1` (`docs/rr/fba-reimbursement.md`). Unnumbered on purpose: the
ADR number is assigned when (if) it is accepted, so it cannot collide with another lane's draft.

**Every Amazon fact below is from memory and unverified: needs a docs check** (no web tonight). Nothing in this draft
may be built until each fact marked U is checked on Amazon's own developer documentation, the way ADR 0020 checked
every Shopify fact (S1-S18) before its connector was written.

## Context

- Z Best Media sells on Amazon (with Shopify and TikTok Shop). ADR 0001 decision 5 keeps `zbm_schema`
  platform-agnostic, and ADR 0020 built the only per-platform translation layer, for Shopify. No Amazon code exists.
- Lane P built the detection side over a file the merchant exports from Seller Central. That works without any
  credential, but it depends on a person exporting five reports, converting them, and keeping them complete; a
  report cut short is caught (NOT COVERED) but not fixed.
- A connector would read the same reports itself, on a schedule, record-first on the ledger, as ADR 0020 does for
  Shopify.

## Facts the design would rest on (all U = unverified)

| Id | Fact to check | Why it matters |
|---|---|---|
| U1 | The Selling Partner API (SP-API) Reports API can create and download the FBA reports the check reads: inventory adjustments, reimbursements, FBA customer returns, and settlement / transaction data for refunds; their report type names and columns. | The connector would request these instead of a person exporting them. |
| U2 | Authorization: a private (self-authorized) SP-API application for the merchant's own seller account vs. a public application authorized by each client through Seller Central; Login with Amazon refresh tokens and access-token lifetime; whether AWS IAM request signing is still required. | Decides how a credential is held (ADR 0020 section 3 pattern: secret references only, `*_FILE`, mode 0600). |
| U3 | Which SP-API roles the reports need (for example a finance/accounting role and an inventory/FBA role) and whether any of them grants **write** access. | The connector must refuse any credential that can write (ADR 0020's read-only rule). |
| U4 | Whether any of these reports carries buyer data (name, address, e-mail, customer comments) and whether a restricted-data token is needed for any column. | Restricted / personal data stays out (ADR 0020 S11 analogue): the connector selects only the columns in the spec and drops the rest before anything is stored. |
| U5 | Rate limits and quotas of report creation and download; report generation latency; how long a report document URL lives. | Budget and scheduling, as ADR 0020 S6-S9 did for Shopify. |
| U6 | Amazon's current FBA reimbursement policy: the time Amazon takes before reimbursing a lost or damaged unit on its own; the window a seller has to file a claim; the time a customer has to return an item after a refund; the basis on which a unit is valued (manufacturing cost, replacement cost, sale price). | The check's defaults (30 / 45 / 30 days, value bases) stand for these; today they are assumptions (questions Q-P3, Q-P6). |
| U7 | How the reimbursements report shows a reversal (negative quantities and amounts, a reason, or an original-reimbursement column). | The file format's reversal convention would become the connector's translation. |
| U8 | Marketplaces and currencies: one seller account, several marketplaces; currency per report. | The check reads USD money only. |

## Decision (proposed)

1. **Where**: a read-only connector in detection-py (`src/amazon_connector/`), mirroring `store_connector/`: a
   `POST /amazon/sync {client_id}` route (the only one that may call out, only after every gate), an in-memory
   snapshot of the five reports' rows in the `zbm_schema.fba` shape, and a `POST /amazon/snapshot` route that never
   calls out. The detection route and rules (`fba-reimbursement-v1`) stay unchanged: the connector produces exactly
   the rows and headers the route already accepts, so the file path and the connector path are tested by the same
   rules.
2. **Credentials**: the ADR 0020 pattern: `RR_AMAZON_CONNECTIONS_FILE`, written by Andre when he approves a client,
   each entry carrying `approval: {approved_by: "andre", approved_on, approval_ref}` and secret **references** only;
   a credential that can write is refused at preflight (U3).
3. **Record-first ledger events**: `rr_amazon_read_requested` before any call, `rr_amazon_read_completed` with
   counts per report (no row content), as `rr_store_read_*` today.
4. **Default OFF**: no client is connected until Andre registers one; a kill switch and a per-client budget as in
   ADR 0020 sections 5-6.
5. **orchestrator-go**: a scan of a client with an Amazon snapshot calls `/agents/fba-reimbursement/detect` once with
   the snapshot's rows; `ledger_record.go` `entityTypes` gains `amazon_order`, `fnsku`, `reimbursement`; the findings
   are then on the ledger and the report stops marking them "not on the ledger". An Amazon-only client gets a scan
   (and a report) without a Shopify store.
6. **Completeness**: the connector knows each report's row count from the downloaded document, so a short download
   is the same NOT COVERED it is for a file today.

## Not decided here (for Andre)

- Whether to build the connector at all, or keep the exported-file path (cheaper, no credential, but manual).
- Private application for ZBM's own seller account first (Z Best Media's own stores) vs. public application
  for client accounts (an Amazon review, unverified U2).
- Whether filing reimbursement claims (a WRITE action through Seller Central cases) is ever in scope. This draft is
  read-only; a claim filer would need its own ADR, the graduation path of ADR 0001 decision 1, and Andre's approval.

## Consequences

- One more credential type held by detection-py, with the same handling as Shopify's.
- The file path stays as the fallback and as the test harness of the rules.
- Until accepted: nothing changes; `fba-reimbursement-v1` runs only on exported files, behind its switch.
