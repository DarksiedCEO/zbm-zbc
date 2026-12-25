# Service-to-service credential inventory (Dec 11 2026)

Scope: every place a service-to-service bearer secret that is **shared by more than one caller, or by a caller and a
human operator,** is issued, read, compared or forwarded. Source: the code at base `87e98a58` (read, not run), plus
`deploy/gate5/credential_plan.py` (who holds which value) and `.railway/railway.ts` (what is deployed). Values are
never shown here, only names.

Companion design: `docs/adr/0055-per-service-identity.md`.

## 1. The detection-py shared token (the one this change replaces first)

One value, three names, three holders:

| Name | Service | Role | Where |
|---|---|---|---|
| `ZBM_SERVICE_TOKEN` | detection-py | **compared** (verifier) | `services/detection-py/src/api.py` `_load_required_token` (read at import, fail closed if unset) and `require_auth` (`hmac.compare_digest`, `TypeError` -> 401) |
| `DETECTION_SERVICE_TOKEN` | orchestrator-go | **read + forwarded** as `Authorization: Bearer` | `cmd/orchestrator/main.go` (`main`: required, `checkRef`, passed to `checkInboundToken` so the inbound token must differ); `internal/orchestrator/orchestrator.go` `New` -> `internal/client/client.go` `NewDetectionClient` -> `doJSON` sets the header, **and** `internal/client/store.go` `StoreSnapshot` builds its own request and sets it a second time (both now go through one `authorize`) |
| `DETECTION_SERVICE_TOKEN` | onboarding-py | **read + forwarded** as `Authorization: Bearer` | `services/onboarding-py/src/api.py` (~l.182, only if URL and token both set; else the audit answers 502) -> `src/integrations/revenue_recovery.py` `HttpRevenueRecoveryClient` |
| `Authorization: Bearer <ZBM_SERVICE_TOKEN>` | Andre (operator, curl over an SSH tunnel) | **forwarded** by hand | `docs/deploy/railway.md` "connecting a real store" steps 10-12 (`~/zbm/det.hdr`) |

Issued: by hand (`openssl rand -hex 32`, `docs/deploy/railway.md` l.191); IaC preserves it (`.railway/railway.ts`:
detection `ZBM_SERVICE_TOKEN: preserve()`, orchestrator `DETECTION_SERVICE_TOKEN: preserve()`); gate5 maps
`detection.ZBM_SERVICE_TOKEN -> orchestrator.DETECTION_SERVICE_TOKEN` (`deploy/gate5/credential_plan.py` `DIRECT`).
onboarding-py is not in `railway.ts` or the gate5 plan: it is a holder in code and docs (`services/onboarding-py/README.md`
l.286 tells the operator to paste the same value) but not deployed today.

Other readers (tests/devtools, fake values only): `detection-py/tests/conftest.py`, `test_fix25_test_token.py`,
`test_fix23_switch_interval.py`, `test_fix26b_launcher_guards.py`, `test_request_limits_live.py`,
`detection-py/devtools/live_run.py`, `devtools/railway_smoke.py`, `devtools/warroom/drivers/onboarding_py.py`,
orchestrator `cmd/orchestrator/token_hygiene_test.go`, `main_bind_test.go`.

What the token grants today: **every** detection route except `/health`, to every holder. Nothing records which
holder made a call; rotation means changing the value in all holders at once (no overlap); revocation of one holder
means rotating all.

### Routes each caller actually needs (from the call sites)

| Route | orchestrator-go | onboarding-py | operator |
|---|---|---|---|
| `GET /health` (no auth) | yes (`Health`) | - | - |
| `GET /fixtures/orders` | yes (`FixtureOrders`) | - | - |
| `GET /fixtures/subscriptions` | yes | - | - |
| `GET /fixtures/customers` | **no caller** | - | - |
| `GET /fixtures/tier2/{server-side-events,channel-touchpoints,platform-connections,contract-terms}` | yes (`tier2.go`) | - | - |
| `POST /agents/{affiliate-coupon-extension,discount-misuse,abandoned-cart-coverage,renewal-never-triggered}/detect` | yes | yes | - |
| `POST /agents/{server-side-attribution,cross-channel-attribution,platform-integration,contract-pricing-term-drift}/detect` | yes | yes | - |
| `POST /correlation/overlaps` | yes | yes | - |
| `POST /stores/snapshot` | yes (`store.go` `StoreSnapshot`) | - | - |
| `GET /stores/{client_id}/status` | - | - | yes (runbook step 11) |
| `POST /stores/sync` (the only route that reaches Shopify) | - | - | yes (runbook step 12) |

Least privilege therefore: onboarding never needs fixtures or `/stores/*`; the orchestrator never needs
`/stores/sync`, `/stores/{id}/status` or `/fixtures/customers`; the operator needs only the two store routes.

Added Dec 24 2026, caller `audit_desk` (audit-py `src/net_detection.py`): `GET /stores/{client_id}/status`,
`POST /stores/sync` and `POST /revenue-recovery/report`, nothing else. It never held the shared token.

## 2. Other shared bearers (inventoried, not changed in this slice)

Each service below has a **service bearer** that several callers share, plus (where noted) a per-caller token that
already gives caller identity and a route allowlist. Holders from `deploy/gate5/credential_plan.py`:

| Service bearer | Verifier | Holders (shared value) | Per-caller identity already? |
|---|---|---|---|
| `LEGAL_SERVICE_TOKEN` | legal-py | finance `FIN_LEGAL_TOKEN`, compliance `COMPLIANCE_LEGAL_TOKEN`, client-portal `PORTAL_LEGAL_SERVICE_TOKEN` | yes, `LEGAL_CALLER_TOKENS` (finance_31, onboarding, compliance_38, client_portal) |
| `FIN_SERVICE_TOKEN` | finance-py | seo `SEO_FINANCE_TOKEN`, stripe-gateway `STRIPE_GATEWAY_FINANCE_TOKEN` | yes, `FIN_CALLER_TOKENS` (rail_gateway, seo_02, onboarding) |
| `COMPLIANCE_SERVICE_TOKEN` | compliance-py | legal, finance, seo, detection (`DETECTION_COMPLIANCE_TOKEN`) | yes, `COMPLIANCE_CALLER_TOKENS` (+ detection's `revenue_recovery`) |
| `SVC_SERVICE_TOKEN` | service-py | every `KNOWN_CALLERS` entry (`src/config.py`) | yes, `SVC_CALLER_TOKENS` + `caller(...)` allowlist per route (`src/api.py`) |
| `LEDGER_SERVICE_TOKEN` | ledger-rust | finance, legal, seo, orchestrator, compliance (+ detection `DETECTION_LEDGER_TOKEN`) | optional, `LEDGER_CALLERS_FILE` (sha256(token) -> caller; per-department scoping) |
| `BACKUP_COORD_TOKEN` | backup coordinator | ledger, legal, compliance, finance, seo, observer, backup-trigger | no |

For these, the caller is already identified by its own caller token, so the remaining gaps are: the service bearer
is still one value many holders know; caller tokens are static bearers (no request binding, no replay window, no
overlap rotation, no key id). The ADR's scheme is written to be reused for them service by service; each is a
separate change with its own switch.

## 3. Findings while inventorying (no code change here)

- F-1: `/fixtures/customers` and the fixture routes in general are reachable by every holder of the detection token,
  including onboarding-py, which never calls them.
- F-2: `/stores/sync` (outbound to Shopify) is reachable by the orchestrator and onboarding-py with the same token
  the operator uses. Neither calls it.
- F-3: the operator's curl header file holds the same value the orchestrator holds: a leak from either is a leak of
  both, and rotating the operator's copy breaks the orchestrator.
- F-4: onboarding-py's README tells the operator to copy `ZBM_SERVICE_TOKEN` into a third service that is not in the
  gate5 custody plan, so the plan's "compare all existing copies" step would miss it.
