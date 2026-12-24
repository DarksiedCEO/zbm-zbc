# The client's report: from a scan result to a private link (2026-12-24)

```
orchestrator-go POST /revenue-recovery/scan  (exists; not changed)
   | the exact answer bytes
audit-py  KeptFiles.put(job, "result", bytes)                       src/kept_files.py
   | {client_id, result_b64, result_sha256}
detection-py POST /revenue-recovery/report                          src/api.py
   -> rr_report_html.html_from_bytes -> rr_report.build_report      src/rr_report_html.py, src/rr_report.py
   | text/html, X-Report-SHA256, X-Report-Version
audit-py  KeptFiles.put(job, "report", page) ... Andre releases this SHA-256 (the job, not here)
audit-py  ReportLinks.mint / publish / revoke / status              src/report_links.py
audit-py  POST /audit/v1/portal/reports/open                        src/report_desk.py, private, portal's token
   |
client-portal-py GET /report/{token}                                src/app.py, src/report_client.py
   | the same bytes, under the portal's own headers
the client's browser
```

By hand: `python3 services/detection-py/devtools/rr_report.py SCAN.json --html OUT.html [--sample]`.

**Not wired here.** The caller `audit_desk` in detection's allowlist (`src/svc_identity.py`): it comes with the job's real
client, because the list holds only what a caller's code calls. With signed identity on, the route refuses everyone until
then; with it off (the default) the service token opens it. Also not here: the job that calls these parts (`services/audit-py`, another lane), the notice to the client, the
deployment settings, the backup of audit-py's folder.

| Rule | Where it holds |
|---|---|
| Same result and same `X-Report-Version`: same bytes | no clock or random value in the renderer; lists sorted |
| No amount above money that moved, as far as the report decides | no grand total, no yearly projection, failed payments never in dollars. A detector's own figure is shown as it came |
| What was not checked is said | first screen and its own section; "nothing found" only for a check that ran |
| Store text is data | escaped, hidden and direction characters made visible, own CSP in the page, element allowlist at the portal |
| One scan result at most 20 MiB, one report at most 5 MiB | request limit, `KeptFiles`, renderer, portal |
| A link ends once | expiry and revocation are on disk before they are answered; a clock that runs back revives nothing |
| Deleting a job deletes its result and report for good | one folder per job, renamed away first, finished at the next start |
| The portal keeps nothing | no disk, no cached report; only that a link has ended is remembered, 15 minutes |

**A product's name** in the report comes from its web address: the store read holds no product titles
(`zbm_schema/catalog.py`). Titles need a new field in the catalog query and in the snapshot.

**Opened** means the page was handed out. A mail program that follows links counts too.
