# Revenue Recovery: the client report has no receiver (open seam, founder decision)

Wiring Lane W, Dec 9 2026 (branch `claude/rr-wiring-1-20261208`). Lane H's open seam 6 ("Delivery: nothing sends the
report anywhere"). This lane was asked to wire the report to the next department through that department's real API,
or, if no receiver exists, to say exactly what is missing. **No receiver exists. Nothing was invented. Who owns the
receiver is a founder decision.**

## What the report is today

`services/detection-py/src/rr_report.py` `build_report(scan, rechecks=None)` and `render_markdown(report)`, reached
only through the CLI `services/detection-py/devtools/rr_report.py SCAN.json --md OUT.md [--json OUT.json]
[--rechecks RECHECKS.json]`. Output: two local files. No route serves it, no service receives it, nothing records on
the ledger that a report was made or handed to anyone.

## Where a receiver was looked for (all read on this branch, base e3f8e43)

| Candidate | What it is | Report intake? |
|---|---|---|
| `services/delivery-py` (Client Delivery & Operations, 28) | `POST /dlv/v1/fix-runs` takes an AEGIS findings document and runs the code-fix engine in sandboxed containers (README, `src/zbm_delivery/api.py`); its `/report` route is the report OF a fix run | No: a code-delivery service |
| `services/client-portal-py` (ADR 0028) | The client acceptance page for Legal's MSA/SOW: `/accept/...`, `/health`, `/robots.txt`; stateless, every record is Legal's | No |
| `services/service-py` (Customer Service 30 + Client Success 29) | `SVC_RESULTS_URL`: "the results-trend client (Revenue Recovery / detection metrics) is not wired yet" (`src/config.py`); `ports.results.trend(account_id)` feeds the health score (`src/health.py`; NotWired = unknown) | No: a PULL port for one trend signal, itself unwired |
| `services/onboarding-py` | Client onboarding intelligences and state | No |
| `services/seo-py` `src/svc_reports.py` | SEO's own client report of an SEO audit, rendered and recorded inside seo-py | No: SEO-internal |
| `apps/dashboard-ts` | Reads `GET /revenue-recovery/findings` from orchestrator-go | No: reads recorded findings, not the report |
| `fulfillment-py`, `finance-py`, `compliance-py`, `legal-py` and the rest | grep for report / deliverable / revenue_recovery intake | None found |

## What is missing

1. A **receiver**: a route in some department that accepts a Revenue Recovery client report for one client, records
   it (record-first, on the ledger) and makes it available to the client.
2. A **sender**: the call from detection-py (or orchestrator-go) to that route, with the receiver's auth.
3. A **format decision**: the structured report (`report_version: rr-client-report-1`), the Markdown, or both.
4. A **client-facing channel**: service-py has no email/SMS/chat provider chosen (its README); client-portal-py is
   scoped to legal acceptance by ADR 0028.

## Contract the receiver would need

`POST <receiver>/.../rr-reports` (service and path: founder decision). Service bearer token plus a caller identity
scoped to Revenue Recovery (deny by default). Idempotent on `report_id` (same body: 200 replay; different body under
the same id: 409). Strict body, unknown fields refused.

| Field | Type | From |
|---|---|---|
| `report_id` | `rrr1-` + 40 hex: SHA-256 of the canonical report JSON | sender |
| `report_version` | `"rr-client-report-1"` | `build_report` |
| `client_id` | tenant id `[A-Za-z0-9][A-Za-z0-9._:-]{0,63}`; must be within the caller's permitted tenants | report |
| `scan_id`, `as_of`, `data_source` (`shopify:<snapshot_id>`), `snapshot_id` | as the scan recorded them | report |
| `ledger` | `{scan_events, verified: true}`; a report of a chain that did not verify is never sent (L-3) | report |
| `agents` | every check with `covered` and its reason; a NOT COVERED check is never shown as clean | report |
| `findings[]` | `finding_id`, `agent_id`, `entity_type`, `entity_id`, `evidence_class`, `amount_usd` (string or null), `classification`, `confidence`, `cause`, `methodology`, `quotable`, `also_claimed_by_another_agent` | report |
| `evidence_counts` | number of findings per evidence class (OBSERVED, ESTIMATED, MODELED, UNKNOWN): counts, never dollars | report |
| `projections[]` | one per check and evidence class, ESTIMATED by construction, each with its assumption | report |
| `rechecks[]` (optional) | `recheck_id`, `finding_id`, `fix_id`, `status`, `reason`, `snapshot_id`, `snapshot_taken_at`, `applied_by` (operator reference), `applied_at`, `recovered[]` one entry per class (OBSERVED, ESTIMATED, MODELED, UNKNOWN) with `figure` or null and the reason | `build_rechecks` |
| `markdown` (optional) | the rendering, UTF-8, size-capped | `render_markdown` |

Rules the receiver must keep (ADR 0001 decision 3; AEGIS M1/M2/N4; the rr_report docstring):

- **Evidence classes stay separate.** No field, view or message adds OBSERVED, ESTIMATED and MODELED figures together.
- **No totals.** No headline score, grand total or "recovered so far" sum; a body carrying a `total` key at any depth
  is refused (rr_report already refuses one in a re-check result).
- **UNKNOWN never gets a figure.** Only OBSERVED figures are quotable; ESTIMATED reads "est." with its assumption.
- **No fixture data to a client.** A report whose `data_source` is not `shopify:<snapshot>` is refused.
- **No customer data.** The report carries none (`customer_data` note); the receiver adds none.
- **Tenant binding.** `client_id` is checked against the caller's scope, never trusted from the body alone.
- **Record-first.** The receipt is on the ledger before it is acknowledged; a refused ledger write is a 503 and
  nothing is stored.

## Which department should own it (FOUNDER DECISION)

Options for Andre; this lane does not choose:

1. **Client Success (29) in service-py.** It owns each client's relationship and health score, and its `results` port
   already expects Revenue Recovery data. Needs an intake route and, to reach the client, one of its unchosen
   outbound providers.
2. **client-portal-py**, extended beyond ADR 0028's acceptance scope to show reports to clients (an ADR change: today
   it is stateless and every record is Legal's).
3. **Andre sends it by hand** from the CLI's files, with the hand-off recorded on the ledger by a small route. Closest
   to today; least new surface.

Until one is chosen, the report stops at the CLI's files (`devtools/rr_report.py`), as Lane H documented.
