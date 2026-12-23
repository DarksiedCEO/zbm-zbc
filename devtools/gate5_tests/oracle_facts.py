"""Round 16 (REDESIGN B; brief item B1/B2): the LITERAL test oracle. Every expected value a Gate 5 test compares the
runner's answer with comes from here, written out by hand from the real facts, never computed by the code under test.

Rules (enforced by test_gate5_runner2_round16.OracleIsolation):
- this file has no import statement of any kind, no __import__, importlib, exec, eval, open or compile, and no call;
- every top-level statement is NAME = <literal> (ast.literal_eval accepts the value);
- importing it in a fresh `python3 -I` interpreter leaves no deploy/gate5 module in sys.modules.

Sources:
- CUSTODY_LIVE_*: production's credential names on 2026-12-22 (the Dec 22 pull; runner2_support._LIVE_NAMES fixture
  copies it), every existing credential the writer could ask for (all may be Sealed), caller maps and LEDGER_CALLERS
  first, then by service and name; the four operator-entered values production does not have (round 13 option A).
- CUSTODY_PRECHECK / CUSTODY_FAKE: the same list for the two synthetic shapes the suite also uses (the precheck names on
  every service; the main suite's Fake production without its client-portal names).
- NAMED_CHECKS: each attestation step's checks as printed by the runner (its action text split at "; ", admission's
  at ", "), copied here.
- CONVERGE_ROLES_LIVE: the closed-configuration roles with a source, setting or delete difference on production's
  shape (finance: the retired FINANCE_DATA_DIR delete).
- CONVERGE_PHASE_ROLES: the roles the closed-configuration phase operates on.
- LEDGER_GRANTS: docs/deploy/railway.md "## Secrets" (caller and department per ledger token), scope write.
- D01_FP / D07_FP: the fingerprints Andre types (round 14 / round 15 texts).
- COMPARISON_RULES: the checklist's Round 16 "Comparison rules" lines.
"""

CUSTODY_LIVE_EXISTING = [
    "finance.FIN_CALLER_TOKENS",
    "ledger.LEDGER_CALLERS",
    "legal.LEGAL_CALLER_TOKENS",
    "seo.SEO_CALLER_TOKENS",
    "detection.ZBM_SERVICE_TOKEN",
    "finance.FIN_LEGAL_CALLER_TOKEN",
    "finance.FIN_LEGAL_TOKEN",
    "finance.FIN_ONBOARDING_CALLER_TOKEN",
    "finance.FIN_SERVICE_TOKEN",
    "finance.LEDGER_SERVICE_TOKEN",
    "legal.LEDGER_SERVICE_TOKEN",
    "legal.LEGAL_ONBOARDING_CALLER_TOKEN",
    "legal.LEGAL_SERVICE_TOKEN",
    "orchestrator.DETECTION_SERVICE_TOKEN",
    "orchestrator.LEDGER_SERVICE_TOKEN",
    "seo.LEDGER_SERVICE_TOKEN",
    "seo.SEO_FINANCE_CALLER_TOKEN",
    "seo.SEO_FINANCE_TOKEN",
    "stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN",
    "stripe-gateway.STRIPE_GATEWAY_FINANCE_TOKEN",
]

CUSTODY_LIVE_NEW = [
    "coordinator.BACKUP_B2_APPLICATION_KEY",
    "coordinator.BACKUP_B2_KEY_ID",
    "coordinator.BACKUP_RESTIC_PASSWORD",
    "observer.BACKUP_RESEND_API_KEY",
]

CUSTODY_PRECHECK = [
    "compliance.COMPLIANCE_CALLER_TOKENS",
    "finance.FIN_CALLER_TOKENS",
    "ledger.LEDGER_CALLERS",
    "legal.LEGAL_CALLER_TOKENS",
    "seo.SEO_CALLER_TOKENS",
    "coordinator.BACKUP_B2_APPLICATION_KEY",
    "coordinator.BACKUP_B2_KEY_ID",
    "coordinator.BACKUP_RESTIC_PASSWORD",
    "detection.DETECTION_LEDGER_TOKEN",
    "detection.ZBM_SERVICE_TOKEN",
    "finance.FIN_LEGAL_CALLER_TOKEN",
    "finance.FIN_ONBOARDING_CALLER_TOKEN",
    "finance.FIN_SERVICE_TOKEN",
    "finance.LEDGER_SERVICE_TOKEN",
    "legal.LEDGER_SERVICE_TOKEN",
    "legal.LEGAL_ONBOARDING_CALLER_TOKEN",
    "legal.LEGAL_SERVICE_TOKEN",
    "observer.BACKUP_RESEND_API_KEY",
    "orchestrator.LEDGER_SERVICE_TOKEN",
    "seo.LEDGER_SERVICE_TOKEN",
    "seo.SEO_FINANCE_CALLER_TOKEN",
    "stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN",
]

CUSTODY_FAKE = [
    "compliance.COMPLIANCE_CALLER_TOKENS",
    "finance.FIN_CALLER_TOKENS",
    "ledger.LEDGER_CALLERS",
    "legal.LEGAL_CALLER_TOKENS",
    "seo.SEO_CALLER_TOKENS",
    "compliance.COMPLIANCE_ANDRE_APPROVAL_TOKEN",
    "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN",
    "compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN",
    "compliance.COMPLIANCE_SERVICE_TOKEN",
    "compliance.LEDGER_SERVICE_TOKEN",
    "coordinator.BACKUP_B2_APPLICATION_KEY",
    "coordinator.BACKUP_B2_KEY_ID",
    "coordinator.BACKUP_COORD_TOKEN",
    "coordinator.BACKUP_RESTIC_PASSWORD",
    "detection.DETECTION_LEDGER_TOKEN",
    "detection.ZBM_SERVICE_TOKEN",
    "finance.FIN_COMPLIANCE_CALLER_TOKEN",
    "finance.FIN_LEGAL_CALLER_TOKEN",
    "finance.FIN_ONBOARDING_CALLER_TOKEN",
    "finance.FIN_SERVICE_TOKEN",
    "finance.LEDGER_SERVICE_TOKEN",
    "legal.LEDGER_SERVICE_TOKEN",
    "legal.LEGAL_COMPLIANCE_CALLER_TOKEN",
    "legal.LEGAL_LINK_TAG_KEY",
    "legal.LEGAL_ONBOARDING_CALLER_TOKEN",
    "legal.LEGAL_SERVICE_TOKEN",
    "observer.BACKUP_RESEND_API_KEY",
    "orchestrator.LEDGER_SERVICE_TOKEN",
    "seo.LEDGER_SERVICE_TOKEN",
    "seo.SEO_COMPLIANCE_CALLER_TOKEN",
    "seo.SEO_FINANCE_CALLER_TOKEN",
    "stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN",
]

PRECHECK_NAMES = {
    "compliance": ["COMPLIANCE_CALLER_TOKENS"],
    "coordinator": ["BACKUP_B2_APPLICATION_KEY", "BACKUP_B2_KEY_ID", "BACKUP_RESTIC_PASSWORD"],
    "detection": ["DETECTION_LEDGER_TOKEN", "ZBM_SERVICE_TOKEN"],
    "finance": ["FIN_CALLER_TOKENS", "FIN_LEGAL_CALLER_TOKEN", "FIN_ONBOARDING_CALLER_TOKEN", "FIN_SERVICE_TOKEN", "LEDGER_SERVICE_TOKEN"],
    "ledger": ["LEDGER_CALLERS"],
    "legal": ["LEDGER_SERVICE_TOKEN", "LEGAL_CALLER_TOKENS", "LEGAL_ONBOARDING_CALLER_TOKEN", "LEGAL_SERVICE_TOKEN"],
    "observer": ["BACKUP_RESEND_API_KEY"],
    "orchestrator": ["LEDGER_SERVICE_TOKEN"],
    "seo": ["LEDGER_SERVICE_TOKEN", "SEO_CALLER_TOKENS", "SEO_FINANCE_CALLER_TOKEN"],
    "stripe-gateway": ["STRIPE_GATEWAY_CALLER_TOKEN"],
}

NAMED_CHECKS = {
    "merge": [
        "Approve exact reviewed head and CI",
        "squash merge: main no longer reaches the four production-branch services (D07)",
        "Read back: detection, ledger, orchestrator, stripe-gateway still deploy DarksiedCEO/zbm-zbc production@569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a with the image digest recorded at the repoint",
        "one deployment id per service, all different (an id recorded earlier for another service refuses)",
        "each row captured after this begin, at most 30 minutes old",
        "the ids are recorded",
        "operator attestation result PASS",
    ],
    "backup-proof": [
        "All-five seal/verify/restart/reopen",
        "B2 snapshots and catalog",
        "restore to approved empty isolated targets",
        "reconcile",
        "delete targets",
        "report cost",
    ],
    "schedule-removal": [
        "Separately approved removal of platform backupSchedules on the four owner volumes",
        "read back",
    ],
    "portal": [
        "Packages-only session: publish approved portal image",
        "verify digest and anonymous pull",
        "logout",
        "Approved service/domain/cost",
        "settings before first deploy",
        "public health",
        "acceptance flow",
    ],
    "admission": [
        "Alert inbox evidence",
        "operator-run report",
        "live Stripe configuration",
        "SOW 4.1 price",
        "capacity report",
        "explicit founder GO",
    ],
}

CONVERGE_ROLES_LIVE = ["finance"]

CONVERGE_PHASE_ROLES = ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"]

LEDGER_GRANTS = {
    "compliance.LEDGER_SERVICE_TOKEN": {"caller": "compliance-py", "departments": ["compliance"], "scope": "write"},
    "detection.DETECTION_LEDGER_TOKEN": {"caller": "detection-py", "departments": ["rr_store"], "scope": "write"},
    "finance.LEDGER_SERVICE_TOKEN": {"caller": "finance-py", "departments": ["finance"], "scope": "write"},
    "legal.LEDGER_SERVICE_TOKEN": {"caller": "legal-py", "departments": ["legal"], "scope": "write"},
    "orchestrator.LEDGER_SERVICE_TOKEN": {"caller": "orchestrator-go", "departments": ["revenue_recovery"], "scope": "write"},
    "seo.LEDGER_SERVICE_TOKEN": {"caller": "seo-py", "departments": ["seo"], "scope": "write"},
}

D01_FP = "b50b1a14"

D07_FP = "f391adba"

COMPARISON_RULES = [
    "service: source, build, deploy, variableNames, domains, tcpProxies, mounts: always compared with the expected state",
    "volume: id, serviceId, mountPath, sizeMB, region: always compared with the expected state",
    "may be null (not reported): service.state, volume.name, volume.state, environment.region, environment.buckets, environment.sharedVariableNames, environment.workspaceName, environment.isEphemeral: compared when both sides report a value; refused (<entity>:<field>-reported) when only one side does; when both are null: not compared, and the PASS note says so (not reported by the export (null on both sides))",
    "service.latestDeployment: changes with every deploy (compared only for client-portal after the baseline step: null)",
    "stagedChanges, stagedChangeCount: never compared: any staged change refuses before the comparison",
    "backup schedules: not in any export (the connector never shows them); never compared",
]
