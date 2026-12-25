# Proposal: the audit desk on Railway

A proposal, names only. Nothing here is applied, and `.railway/railway.ts` is unchanged: its owner puts this in after
Andre has said yes. No value of a secret belongs in this file or in that one.

## The entry

```ts
const auditData = volume("audit-data", VOLUME_AS_DEPLOYED);

const audit = withoutPlatformBackups(service("audit", {
  source: source(),
  build: dockerfile("services/audit-py/Dockerfile", ["services/audit-py/**", "deploy/python/**"]),
  deploy: { ...deploy("/health", true), drainingSeconds: 40 },
  volumeMounts: { "/data": auditData },
  env: {
    PORT: "8490",
    AUDIT_BIND_ADDR: "::",
    AUDIT_DATA_DIR: "/data/audit",
    RAILWAY_RUN_UID: "0",
    AUDIT_LEDGER_URL: PRIVATE("ledger", 8090),
    AUDIT_LEDGER_TOKEN: preserve(),
    AUDIT_LEGAL_URL: PRIVATE("legal", 8420),
    AUDIT_LEGAL_TOKEN: preserve(),
    AUDIT_LEGAL_CALLER_TOKEN: preserve(),
    AUDIT_COMPLIANCE_URL: PRIVATE("compliance", 8380),
    AUDIT_COMPLIANCE_TOKEN: preserve(),
    AUDIT_COMPLIANCE_CALLER_TOKEN: preserve(),
    AUDIT_FINANCE_URL: PRIVATE("finance", 8410),
    AUDIT_FINANCE_TOKEN: preserve(),
    AUDIT_FINANCE_CALLER_TOKEN: preserve(),
    AUDIT_DETECTION_URL: PRIVATE("detection", 8000),
    AUDIT_DETECTION_KEY_ID: preserve(),
    AUDIT_DETECTION_KEY: preserve(),
    AUDIT_ORCHESTRATOR_URL: preserve(), // its public https address: its guard refuses callers without the edge
    // on the orchestrator itself: ORCHESTRATOR_DRY_RUN=1, or no store audit gets an invoice (DRY_RUN_OFF)
    AUDIT_ORCHESTRATOR_TOKEN: preserve(),
    AUDIT_MAIL_URL: preserve(),
    AUDIT_MAIL_KEY: preserve(),
    AUDIT_MAIL_FROM: preserve(),
    AUDIT_MAIL_REPLY_TO: preserve(),
    AUDIT_ANDRE_EMAIL: preserve(),
    AUDIT_PORTAL_ORIGIN: preserve(),
    AUDIT_PORTAL_TOKEN: preserve(),
    AUDIT_LINK_KEY: preserve(),
    AUDIT_SERVICE_TOKEN: preserve(),
    AUDIT_ANDRE_APPROVAL_TOKEN: preserve(),
    AUDIT_PRICE_STORE_AUDIT: preserve(),
  },
}));
```

`auditData` and `audit` also go into the list of `resources`. No domain: only the client portal and Andre's tool ask it.

**40 seconds to end** and not 15 as the others: a look that is running gets 20 seconds, and open requests get 5.

**For the backup, when this service is its sixth store:** `AUDIT_STORE_MB` (whole megabytes, under the store's cap
there). Only after a restore: `AUDIT_RESTORED_SET`, the name of the backup (`cold-` and 32 hex characters); the desk
handles each backup once, so it may stay.

**Left out, because the defaults are right:** `AUDIT_LINK_DAYS`, `AUDIT_KEEP_DAYS`, `AUDIT_LAST_DAYS`,
`AUDIT_WARN_DAYS`, `AUDIT_SWITCH_INTERVAL_SECONDS`. `AUDIT_PORT` is set from `PORT` by the entrypoint.
`AUDIT_PRICE_SITE_AUDIT` must not be set: this version refuses it.

**In a sandbox only:** `AUDIT_STRIPE_TEST=1`. Finance has Stripe's test keys there. In production it stays away: then test keys are a
fault (`STRIPE_TEST_KEYS`), and nobody gets an invoice that no real card can pay.

## What the others need for it

| Service | What |
|---|---|
| ledger | an entry for this service in `LEDGER_CALLERS` (`devtools/ledger_callers.py` does not know it yet) |
| legal, compliance, finance | the caller `audit_desk` in `LEGAL_CALLER_TOKENS`, `COMPLIANCE_CALLER_TOKENS`, `FIN_CALLER_TOKENS` |
| detection | the key of `audit_desk` in `DETECTION_SVCID_KEYS`, service identity `dual` or `on`, and every check of the audit switched on |
| client-portal | `PORTAL_REPORT_URL` (this service, port 8490), `PORTAL_REPORT_TOKEN` (equal to `AUDIT_PORTAL_TOKEN`), `PORTAL_REPORT_LINK_KEY` (equal to `AUDIT_LINK_KEY`) |

## What has to change with it, and is not changed here

- `devtools/test_deploy_config.py` and `.github/workflows/ci.yml` (their owner): the service in the tables, the image
  build and the smoke test.
- **The backup.** `deploy/docker/maintenance/backup_config.py` knows exactly five services. This volume holds the desk's
  log and files, and nothing copies them yet. The desk's own side for the backup and for a restore is built; the sixth
  store there is not. The image has the dormant package; `application-prerequisites.json` needs a list `audit`.

## After a loss: orders that may be missing

When all services came back from the same night, an order that came after that night is gone everywhere, also at the
ledger. The desk cannot know it. Its mail says so: `[RESTORED, SAME_NIGHT]`. Before Andre's "recovery yes":

1. In Stripe, list the payments since the time of the backup. In the mailbox, look for orders since then.
2. Compare them with `andre.py list`. Is a client missing, he goes to step 3.
3. Enter his order again, with the same order id if it is known: `andre.py new FILE.json`. The same order id gives the
   same order number, so his documents at Legal fit when they are still there.
4. **Did he pay already? Do not approve the new invoice in Finance: he would be asked to pay twice.** Stop there and
   settle it by hand: either the audit is made for the payment that is in Stripe, or he gets it back.

Not automatic yet: Finance could tell the desk of a payment that belongs to no invoice it knows.

## Andre's tool until the console exists

It is in the image: in a shell on the service, `AUDIT_DESK_URL=http://127.0.0.1:8490 python3
/app/services/audit-py/devtools/andre.py list`. Whoever has that shell can read the service's variables, so it is for
Andre alone.
