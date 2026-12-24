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
        "each with its deployment_created_at: the deployment the repoint readback showed, or a newer one if something redeployed the service since (it is named, round 19)",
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
    "service.latestDeployment: changes with every deploy (compared only for client-portal in a sitting run: null)",
    "stagedChanges, stagedChangeCount: never compared: any staged change refuses before the comparison",
    "backup schedules: not in any export (the connector never shows them); never compared",
]

# ============================================================================================== round 17 (class F)
# EVERYTHING the plan writes to production, phase by phase, written out by hand: [tool, role, arguments]. The arguments
# every operation carries (project, environment, service id, staged, skipDeploys) are in OPERATION_COMMON / SKIP_DEPLOYS.
# test_gate5_runner2_round17_oracle pins phase_templates and the frozen plan to this and proves, by changing every single
# value of the plan, that none is unpinned. Sources, checked by hand on 2026-12-22 (paths in the repository):
#   images               release_images.json, equal to the live images in the Dec 22 facts file (legal, finance, seo, compliance,
#                        admin roles); ledger and admin digests: release_images.json only
#   *_DATA_DIR/_LOG_PATH services/{ledger-rust,legal-py,finance-py}/Dockerfile ENV, docs/deploy/railway.md rows, and
#                        deploy/docker/maintenance/cold_config.py (exact member source: BACKUP_VOLUME + "/" + member)
#   PORT 27001           cold_config.py ("external ingress must use27001"); BACKUP_VOLUME /data: cold_config.py
#   RAILWAY_RUN_UID 0    docs/deploy/railway.md; BACKUP_MEMBER, RECOVERY_MODE 0, LAUNCH_ENABLED 0: docs/runbooks/cold-backup.md
#   BACKUP_CAPACITY_POLICY capacity_profile.json (approved caps) in the canonical form of cold/capacity_policy.py parse()
#   start commands       deploy/docker/maintenance/Dockerfile ENTRYPOINT + the role argument of cold/admin_entrypoint.py
#   limits               approved_decisions.json resources (256 MB ledger, 512 MB python, 1 vCPU); region/size new_volumes
#   draining 45, overlap 0, restart NEVER: D03, D09; the same values are live on legal, compliance and the admin roles
#   SEO_KILLED_CAPABILITIES D16, names in services/seo-py/README.md
#   cron                 D12 / approved_decisions.json: 0 11 * * *
#   URLs                 provisioning_inventory.md "URL and routing inventory" (coordinator intake 27001; owner 27001)
#   LEDGER 8090          deploy/gate5/compliance_README.md (fixed 8090 while legacy)
#   portal               services/client-portal-py/README.md (names, x-real-ip, 1 hop, America/Los_Angeles, port 8480),
#                        checklist "Portal template" (IPv6 bind, /health)
# Confirmed by Andre (round 18 brief, decision (b), 2026-12-23): BACKUP_ALERT_FROM andre@zbestmedia.com, the portal's
# healthcheckTimeout 120, and the reference form http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001.
OPERATION_COMMON = {"projectId": "<production-project-id>", "environmentId": "<production-environment-id>", "staged": True}
SKIP_DEPLOYS = ["set_variables", "delete_variables"]
UNSTAGED = ["generate_domain"]  # the domain tool has no staged form: it acts at once (portal step, approved separately)

OPERATIONS = {
    "production-branch-repoint": [
        ["connect_service_source", "detection", {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}],
        ["connect_service_source", "ledger", {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}],
        ["connect_service_source", "orchestrator", {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}],
        ["connect_service_source", "stripe-gateway", {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}],
    ],
    "new-empty-resources": [
        ["create_service", None, {"name": "compliance"}],
        ["create_volume", "compliance", {"name": "compliance-data", "mountPath": "/data", "region": "us-west2", "sizeMB": 5000}],
        ["create_service", None, {"name": "coordinator"}],
        ["create_volume", "coordinator", {"name": "coordinator-data", "mountPath": "/volume", "region": "us-west2",
                                          "sizeMB": 5000}],
        ["create_service", None, {"name": "observer"}],
        ["create_volume", "observer", {"name": "observer-data", "mountPath": "/volume", "region": "us-west2", "sizeMB": 5000}],
        ["create_service", None, {"name": "backup-trigger"}],
        ["create_service", None, {"name": "client-portal"}],
    ],
    "closed-configuration": [
        ["connect_service_source", "legal", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-legal@sha256:78e4a776ba6cdd8115ed5dd5aafaf5fe2275de92168c6c0a317a9ea306ced9c4"}],
        ["update_service", "legal", {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER"}],
        ["set_variables", "legal", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "legal", "BACKUP_VOLUME": "/data", "BACKUP_RECOVERY_MODE": "0",
            "PORT": "27001", "RAILWAY_RUN_UID": "0", "LEGAL_DATA_DIR": "/data/legal",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["connect_service_source", "compliance", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-compliance@sha256:fee2c2d2793658ac7124d36e80cde981a2e980512f7381c9c9c1bbac9da99a5e"}],
        ["update_service", "compliance", {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER",
                                          "limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["set_variables", "compliance", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "compliance", "BACKUP_VOLUME": "/data", "BACKUP_RECOVERY_MODE": "0",
            "PORT": "27001", "RAILWAY_RUN_UID": "0", "COMPLIANCE_DATA_DIR": "/data/compliance",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["connect_service_source", "finance", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-finance@sha256:b7423f8373626b1cadadea83bd9ca0b565e0a2e8b5f99688b87091573989c765"}],
        ["update_service", "finance", {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER"}],
        ["set_variables", "finance", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "finance", "BACKUP_VOLUME": "/data", "BACKUP_RECOVERY_MODE": "0",
            "PORT": "27001", "RAILWAY_RUN_UID": "0", "FIN_DATA_DIR": "/data/finance",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["connect_service_source", "seo", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-seo@sha256:07c3937978a477d2d8f72e633a6f21053b85178528ef67e0f785d58a7f9300c9"}],
        ["update_service", "seo", {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER"}],
        ["set_variables", "seo", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "seo", "BACKUP_VOLUME": "/data", "BACKUP_RECOVERY_MODE": "0",
            "PORT": "27001", "RAILWAY_RUN_UID": "0", "SEO_DATA_DIR": "/data/seo",
            "SEO_KILLED_CAPABILITIES": "audit,fetch,render,ai_probe",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["connect_service_source", "coordinator", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a"}],
        ["update_service", "coordinator", {
            "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py coordinator",
            "drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["set_variables", "coordinator", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["connect_service_source", "observer", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a"}],
        ["update_service", "observer", {
            "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py observer",
            "drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["set_variables", "observer", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_ALERTS_ENABLED": "0", "BACKUP_ALERT_FROM": "andre@zbestmedia.com",
            "BACKUP_FIRST_DUE_UTC_SECONDS": "<approved-first-due-unix-seconds>"}}],
        ["connect_service_source", "backup-trigger", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-admin@sha256:f9cd97f88f168a90b848499d7f978448c1d7904202f68e163df0e62d2496f76a"}],
        ["update_service", "backup-trigger", {
            "startCommand": "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py trigger",
            "drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER", "limits": {"memoryGB": 0.512, "vCPUs": 1},
            "cronSchedule": None}],
        ["set_variables", "backup-trigger", {"variables": {"BACKUP_LAUNCH_ENABLED": "0"}}],
    ],
    "secret-commit": [],
    "compliance-commission": [
        ["set_variables", "compliance", {"variables": {"LEDGER_SERVICE_URL": "http://ledger.railway.internal:8090"}}]],
    "ledger-switch": [
        ["connect_service_source", "ledger", {
            "image": "ghcr.io/darksiedceo/zbm-gate5-ledger@sha256:61bd908be485600b06aa2b54bdeb12521eedda9571dea0c10d9fa1379ed00f89"}],
        ["update_service", "ledger", {"drainingSeconds": 45, "overlapSeconds": 0, "restartPolicyType": "NEVER"}],
        ["set_variables", "ledger", {"variables": {
            "BACKUP_LAUNCH_ENABLED": "0", "BACKUP_MEMBER": "ledger", "BACKUP_VOLUME": "/data", "BACKUP_RECOVERY_MODE": "0",
            "PORT": "27001", "RAILWAY_RUN_UID": "0", "LEDGER_LOG_PATH": "/data/ledger/ledger.jsonl",
            "BACKUP_CAPACITY_POLICY": '{"sources":{"compliance":2097152,"finance":524288,"ledger":2097152,"legal":524288,"seo":524288},"version":1}'}}],
        ["delete_variables", "compliance", {"names": ["LEDGER_SERVICE_URL"]}],
    ],
    "routing": [
        ["set_variables", "compliance", {"variables": {"COMPLIANCE_LEGAL_URL": "http://${{legal.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "detection", {"variables": {
            "DETECTION_COMPLIANCE_URL": "http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "detection", {"variables": {
            "DETECTION_LEDGER_URL": "http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "finance", {"variables": {"FIN_COMPLIANCE_URL": "http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "legal", {"variables": {"LEGAL_COMPLIANCE_URL": "http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "orchestrator", {"variables": {
            "LEDGER_SERVICE_URL": "http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "seo", {"variables": {"SEO_COMPLIANCE_URL": "http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["set_variables", "stripe-gateway", {"variables": {"STRIPE_GATEWAY_FINANCE_PRIVATE_NAME": "coordinator"}}],
        ["set_variables", "stripe-gateway", {"variables": {
            "STRIPE_GATEWAY_FINANCE_URL": "http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
    ],
    "owner-limits": [
        ["update_service", "ledger", {"limits": {"memoryGB": 0.256, "vCPUs": 1}}],
        ["update_service", "legal", {"limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["update_service", "finance", {"limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["update_service", "seo", {"limits": {"memoryGB": 0.512, "vCPUs": 1}}],
    ],
    "owner-activation": [
        ["set_variables", "ledger", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["set_variables", "legal", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["set_variables", "compliance", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["set_variables", "finance", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["set_variables", "seo", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
    ],
    "control-activation": [
        ["set_variables", "coordinator", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["set_variables", "observer", {"variables": {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_ALERTS_ENABLED": "1"}}],
    ],
    "schedule-activation": [
        ["set_variables", "backup-trigger", {"variables": {"BACKUP_LAUNCH_ENABLED": "1"}}],
        ["update_service", "backup-trigger", {"cronSchedule": "0 11 * * *"}],
    ],
    "backup-proof": [],
    "portal": [
        ["connect_service_source", "client-portal", {"image": "<approved-public-portal-digest>"}],
        ["set_variables", "client-portal", {"variables": {
            "PORT": "8480", "PORTAL_PORT": "8480", "PORTAL_BIND_ADDR": "::",
            "PORTAL_PUBLIC_ORIGIN": "https://<Railway-returned-portal-domain>", "PORTAL_DISPLAY_TZ": "America/Los_Angeles",
            "PORTAL_CLIENT_IP_HEADER": "x-real-ip", "PORTAL_TRUSTED_PROXY_HOPS": "1"}}],
        ["update_service", "client-portal", {"healthcheckPath": "/health", "healthcheckTimeout": 120,
                                             "limits": {"memoryGB": 0.512, "vCPUs": 1}}],
        ["set_variables", "client-portal", {"variables": {
            "PORTAL_LEGAL_URL": "http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001"}}],
        ["generate_domain", "client-portal", {"targetPort": 8480}],
    ],
}

# The one operation the freeze adds on production's shape: the retired finance data path (inert: finance-py reads
# FIN_DATA_DIR, services/finance-py/src/config.py).
FROZEN_DELETE = ["delete_variables", "finance", {"names": ["FINANCE_DATA_DIR"]}]

# What the writer creates or copies (names; values never appear anywhere). Sources: docs/deploy/railway.md "## Secrets",
# deploy/gate5/provisioning_inventory.md (matched credentials; backup and alert distribution; what each role must not hold).
SECRET_MANIFEST = {
    "generate_once_if_absent": [
        "client-portal.PORTAL_EVIDENCE_KEY", "client-portal.PORTAL_LEGAL_CALLER_TOKEN",
        "compliance.COMPLIANCE_ANDRE_APPROVAL_TOKEN", "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN",
        "compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN", "compliance.COMPLIANCE_SERVICE_TOKEN",
        "compliance.LEDGER_SERVICE_TOKEN", "coordinator.BACKUP_COORD_TOKEN", "finance.FIN_COMPLIANCE_CALLER_TOKEN",
        "legal.LEGAL_COMPLIANCE_CALLER_TOKEN", "legal.LEGAL_LINK_TAG_KEY", "seo.SEO_COMPLIANCE_CALLER_TOKEN"],
    "direct_copies": {
        "legal.LEGAL_SERVICE_TOKEN": ["finance.FIN_LEGAL_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN",
                                      "client-portal.PORTAL_LEGAL_SERVICE_TOKEN"],
        "finance.FIN_SERVICE_TOKEN": ["seo.SEO_FINANCE_TOKEN", "stripe-gateway.STRIPE_GATEWAY_FINANCE_TOKEN"],
        "compliance.COMPLIANCE_SERVICE_TOKEN": ["legal.LEGAL_COMPLIANCE_TOKEN", "finance.FIN_COMPLIANCE_TOKEN",
                                                "seo.SEO_COMPLIANCE_TOKEN"],
        "legal.LEGAL_LINK_TAG_KEY": ["client-portal.PORTAL_LINK_TAG_KEY"],
        "detection.ZBM_SERVICE_TOKEN": ["orchestrator.DETECTION_SERVICE_TOKEN"],
        "coordinator.BACKUP_RESTIC_PASSWORD": ["ledger.BACKUP_RESTIC_PASSWORD", "legal.BACKUP_RESTIC_PASSWORD",
                                               "compliance.BACKUP_RESTIC_PASSWORD", "finance.BACKUP_RESTIC_PASSWORD",
                                               "seo.BACKUP_RESTIC_PASSWORD"],
        "coordinator.BACKUP_B2_KEY_ID": ["ledger.BACKUP_B2_KEY_ID", "legal.BACKUP_B2_KEY_ID", "compliance.BACKUP_B2_KEY_ID",
                                         "finance.BACKUP_B2_KEY_ID", "seo.BACKUP_B2_KEY_ID"],
        "coordinator.BACKUP_B2_APPLICATION_KEY": [
            "ledger.BACKUP_B2_APPLICATION_KEY", "legal.BACKUP_B2_APPLICATION_KEY", "compliance.BACKUP_B2_APPLICATION_KEY",
            "finance.BACKUP_B2_APPLICATION_KEY", "seo.BACKUP_B2_APPLICATION_KEY"],
        "coordinator.BACKUP_COORD_TOKEN": [
            "ledger.BACKUP_COORD_TOKEN", "legal.BACKUP_COORD_TOKEN", "compliance.BACKUP_COORD_TOKEN",
            "finance.BACKUP_COORD_TOKEN", "seo.BACKUP_COORD_TOKEN", "observer.BACKUP_COORD_TOKEN",
            "backup-trigger.BACKUP_COORD_TOKEN"]},
    "caller_maps": {
        "finance.FIN_CALLER_TOKENS": {"rail_gateway": "stripe-gateway.STRIPE_GATEWAY_CALLER_TOKEN",
                                      "seo_02": "seo.SEO_FINANCE_CALLER_TOKEN",
                                      "onboarding": "finance.FIN_ONBOARDING_CALLER_TOKEN"},
        "compliance.COMPLIANCE_CALLER_TOKENS": {
            "onboarding": "compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN", "finance_31": "finance.FIN_COMPLIANCE_CALLER_TOKEN",
            "legal_37": "legal.LEGAL_COMPLIANCE_CALLER_TOKEN", "seo_02": "seo.SEO_COMPLIANCE_CALLER_TOKEN"},
        "legal.LEGAL_CALLER_TOKENS": {
            "finance_31": "finance.FIN_LEGAL_CALLER_TOKEN", "onboarding": "legal.LEGAL_ONBOARDING_CALLER_TOKEN",
            "compliance_38": "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN",
            "client_portal": "client-portal.PORTAL_LEGAL_CALLER_TOKEN"},
        "seo.SEO_CALLER_TOKENS": {}},
    "ledger_callers": {
        "finance.LEDGER_SERVICE_TOKEN": {"caller": "finance-py", "departments": ["finance"], "scope": "write"},
        "legal.LEDGER_SERVICE_TOKEN": {"caller": "legal-py", "departments": ["legal"], "scope": "write"},
        "seo.LEDGER_SERVICE_TOKEN": {"caller": "seo-py", "departments": ["seo"], "scope": "write"},
        "orchestrator.LEDGER_SERVICE_TOKEN": {"caller": "orchestrator-go", "departments": ["revenue_recovery"],
                                              "scope": "write"},
        "detection.DETECTION_LEDGER_TOKEN": {"caller": "detection-py", "departments": ["rr_store"], "scope": "write"},
        "compliance.LEDGER_SERVICE_TOKEN": {"caller": "compliance-py", "departments": ["compliance"], "scope": "write"}},
    "ledger_map_destination": "ledger.LEDGER_CALLERS",
    "ledger_map_key": "sha256 of in-memory credential",
    "single_inputs": ["observer.BACKUP_RESEND_API_KEY"],
    "forbidden": [
        "backup-trigger.BACKUP_B2_APPLICATION_KEY", "backup-trigger.BACKUP_B2_KEY_ID",
        "backup-trigger.BACKUP_RECOVERY_STRIPE_KEY", "backup-trigger.BACKUP_RESEND_API_KEY",
        "backup-trigger.BACKUP_RESTIC_PASSWORD", "backup-trigger.FIN_RAIL_GATEWAY_CALLER_TOKEN",
        "backup-trigger.FIN_SERVICE_TOKEN", "coordinator.BACKUP_RECOVERY_STRIPE_KEY", "coordinator.BACKUP_RESEND_API_KEY",
        "coordinator.FIN_RAIL_GATEWAY_CALLER_TOKEN", "coordinator.FIN_SERVICE_TOKEN", "observer.BACKUP_B2_APPLICATION_KEY",
        "observer.BACKUP_B2_KEY_ID", "observer.BACKUP_RECOVERY_STRIPE_KEY", "observer.BACKUP_RESTIC_PASSWORD"],
}

# Constants of the runner that decide what is staged or accepted in production. Sources: D07 (commit), D10 (seed), D09
# (crash target), D16 (kill switches), compliance_README.md step 3 (the one-shot), checklist round 12 (R12 limits form).
RUNNER_CONSTANTS = {
    "PRODUCTION_COMMIT_FULL": "569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a",
    "SEED_SHA256": "bc6d371aa2703a231e03180b1c09907fc25a20dc09f44cdeb5a82f854df070f5",
    "CRASH_TARGET": "backup-trigger",
    "COMMISSION_ONE_SHOT": "/usr/local/bin/zbm-entrypoint --port-var COMPLIANCE_PORT --state-dir-var COMPLIANCE_DATA_DIR -- /opt/venv/bin/python -B /app/deploy/gate5/compliance_commission.py --store /data/compliance --execute --confirm-empty-store --confirm-ingress-closed --ledger-phase legacy-pre-supervisor",
}
SEO_KILLED = ["ai_probe", "audit", "fetch", "render"]
PRODUCTION_BRANCH_FACTS = {"repo": "DarksiedCEO/zbm-zbc", "branch": "production", "commit": "569b029",
                           "services": ["detection", "ledger", "orchestrator", "stripe-gateway"]}

# The deploy settings an export shows for the converged roles (limits as Railway reports them: memoryGB x 10^9 bytes).
CONVERGED_LIMITS = {"compliance": [1, 512000000], "coordinator": [1, 512000000], "observer": [1, 512000000],
                    "backup-trigger": [1, 512000000]}

# Round 18: the guard evidence's closed key set (secret-commit; compliance-commission adds two).
GUARD_KEYS = ("compliance_deployments", "compliance_variable_names", "railway_config_apply_used", "captured_at")

# Round 18: the names the writer creates on production's shape (docs/deploy/provisioning_inventory.md: every GENERATED role and
# its copies, the four operator-entered values and their copies, the caller maps that gain a caller). LEDGER_CALLERS gains
# compliance-py. Compared with what the real writer wrote in the whole-sitting test.
REHEARSED_WRITES = (
    "backup-trigger.BACKUP_COORD_TOKEN", "client-portal.PORTAL_EVIDENCE_KEY",
    "client-portal.PORTAL_LEGAL_CALLER_TOKEN", "client-portal.PORTAL_LEGAL_SERVICE_TOKEN",
    "client-portal.PORTAL_LINK_TAG_KEY", "compliance.BACKUP_B2_APPLICATION_KEY", "compliance.BACKUP_B2_KEY_ID",
    "compliance.BACKUP_COORD_TOKEN", "compliance.BACKUP_RESTIC_PASSWORD",
    "compliance.COMPLIANCE_ANDRE_APPROVAL_TOKEN", "compliance.COMPLIANCE_CALLER_TOKENS",
    "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN",
    "compliance.COMPLIANCE_ONBOARDING_CALLER_TOKEN", "compliance.COMPLIANCE_SERVICE_TOKEN",
    "compliance.LEDGER_SERVICE_TOKEN", "coordinator.BACKUP_B2_APPLICATION_KEY", "coordinator.BACKUP_B2_KEY_ID",
    "coordinator.BACKUP_COORD_TOKEN", "coordinator.BACKUP_RESTIC_PASSWORD", "finance.BACKUP_B2_APPLICATION_KEY",
    "finance.BACKUP_B2_KEY_ID", "finance.BACKUP_COORD_TOKEN", "finance.BACKUP_RESTIC_PASSWORD",
    "finance.FIN_COMPLIANCE_CALLER_TOKEN", "finance.FIN_COMPLIANCE_TOKEN", "ledger.BACKUP_B2_APPLICATION_KEY",
    "ledger.BACKUP_B2_KEY_ID", "ledger.BACKUP_COORD_TOKEN", "ledger.BACKUP_RESTIC_PASSWORD", "ledger.LEDGER_CALLERS",
    "legal.BACKUP_B2_APPLICATION_KEY", "legal.BACKUP_B2_KEY_ID", "legal.BACKUP_COORD_TOKEN",
    "legal.BACKUP_RESTIC_PASSWORD", "legal.LEGAL_CALLER_TOKENS", "legal.LEGAL_COMPLIANCE_CALLER_TOKEN",
    "legal.LEGAL_COMPLIANCE_TOKEN", "legal.LEGAL_LINK_TAG_KEY", "observer.BACKUP_COORD_TOKEN",
    "observer.BACKUP_RESEND_API_KEY", "seo.BACKUP_B2_APPLICATION_KEY", "seo.BACKUP_B2_KEY_ID",
    "seo.BACKUP_COORD_TOKEN", "seo.BACKUP_RESTIC_PASSWORD", "seo.SEO_COMPLIANCE_CALLER_TOKEN",
    "seo.SEO_COMPLIANCE_TOKEN",)
