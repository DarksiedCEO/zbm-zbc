"""Q-I7-1 / Falcon C6: svc_identity.ROUTE_ALLOWLIST equals, per caller, exactly the routes that caller's code calls.

The allowlist is security policy fixed in code (ADR 0055). It was derived from main's call sites by hand, and drifted:
orchestrator-go on the integration branch calls four store-agent routes the orchestrator was not allowed, so a signed
scan would have been refused 403. These rules make that class fail a test instead:

  - missing: a route a caller calls but is not allowed  -> 403 in signed mode           (test fails)
  - unused:  a route a caller is allowed but never calls -> privilege nobody uses        (test fails)
  - the committed inventory (docs/security/service-identity-routes.json, read by orchestrator-go's tests) is the
    rendering of the current call sites, byte for byte                                 (test fails when stale)

Derivation and its fail-closed rules: tests/_svcid_routes.py. Every check has a planted-bug twin below (Falcon C7).
"""

from __future__ import annotations

import json
import secrets
import time

import pytest
from fastapi.testclient import TestClient

import _svcid_routes as R
import api
import svc_identity as si
from test_svc_identity import load_api, signed_headers

CALLERS = ("orchestrator", "onboarding", "operator", "audit_desk")
Q_I7_1 = frozenset(("POST", f"/agents/{n}/detect")
                   for n in ("broken-store-flows", "failed-payments", "refund-anomalies", "shipping-fee-leaks"))


@pytest.fixture(scope="module")
def derived() -> dict:
    return R.derive_all(api.app)


def _explain(caller: str, missing: list, unused: list) -> str:
    return (f"{caller}: allowlist drifted from its call sites. Called but NOT allowed (403 in signed mode): "
            f"{missing}. Allowed but never called (least privilege): {unused}. Fix svc_identity.ROUTE_ALLOWLIST, "
            "then re-render the inventory (tests/_svcid_routes.py --write) and update ADR 0055 + the inventory doc.")


# --- the rule ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("caller", CALLERS)
def test_allowlist_equals_the_callers_call_sites(derived, caller):
    missing, unused = R.drift(derived[caller], si.ROUTE_ALLOWLIST[caller])
    assert not missing and not unused, _explain(caller, missing, unused)


def test_every_caller_with_keys_has_a_derivation():
    # A new caller in the table without a call-site source would never be checked.
    assert tuple(si.ROUTE_ALLOWLIST) == CALLERS == tuple(R.SOURCES)


def test_committed_inventory_is_the_rendering_of_the_call_sites(derived):
    text = R.INVENTORY.read_text(encoding="utf-8")
    assert text == R.render(derived), "stale: PYTHONPATH=src:tests python3 tests/_svcid_routes.py --write"
    doc = json.loads(text)
    assert set(doc["callers"]) == set(CALLERS) and doc["audience"] == si.AUDIENCE


def test_inventory_equals_allowlist_for_every_caller():
    inv = R.load_inventory()
    for caller in CALLERS:
        assert inv[caller] == set(si.ROUTE_ALLOWLIST[caller]), caller


def test_public_routes_need_no_credential_and_are_on_no_allowlist(derived):
    assert derived["public"] == {("GET", "/health")}
    table = R.app_routes(api.app)
    for r in derived["public"]:
        assert table[r] is False
        assert all(r not in si.ROUTE_ALLOWLIST[c] for c in CALLERS)


def test_every_allowlisted_route_needs_a_credential():
    table = R.app_routes(api.app)
    for caller in CALLERS:
        for r in si.ROUTE_ALLOWLIST[caller]:
            assert table.get(r) is True, (caller, r)


def test_q_i7_1_store_agent_routes_are_the_orchestrators_only():
    assert Q_I7_1 <= si.ROUTE_ALLOWLIST["orchestrator"]
    assert not Q_I7_1 & si.ROUTE_ALLOWLIST["onboarding"]
    assert not Q_I7_1 & si.ROUTE_ALLOWLIST["operator"]


def test_docs_name_every_orchestrator_route():
    # C5: the human inventory (section 1 table) and ADR 0055 say what the code allows.
    doc = (R.REPO / "docs" / "security" / "service-identity-inventory.md").read_text(encoding="utf-8")
    adr = (R.REPO / "docs" / "adr" / "0055-per-service-identity.md").read_text(encoding="utf-8")
    for _m, path in Q_I7_1:
        name = path.split("/")[2]
        assert name in doc, name
        assert name in adr, name
    assert "service-identity-routes.json" in doc and "service-identity-routes.json" in adr


# --- the checks can fail (Falcon C7): planted bugs ---------------------------------------------------------------

GO_OK = '''package client

func (c *DetectionClient) doJSON(ctx context.Context, method, path string, body any, out any) error {
	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, nil)
	_, _ = c.httpClient.Do(req)
	return err
}

func (c *DetectionClient) detectOrders(ctx context.Context, path, clientID string, orders []Order) ([]Finding, error) {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, path, ordersRequest{ClientID: clientID}, &out)
	return out.Findings, err
}

func (c *DetectionClient) A(ctx context.Context) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/orders", nil, nil)
}

func (c *DetectionClient) B(ctx context.Context, id string) ([]Finding, error) {
	return c.detectOrders(ctx, "/agents/discount-misuse/detect", id, nil) // "/stores/sync" in a comment is no call
}

func (c *DetectionClient) S(ctx context.Context) error {
	const path = "/stores/snapshot"
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+path, nil)
	_, _ = c.httpClient.Do(req)
	return err
}
'''
GO_OK_ROUTES = {("GET", "/fixtures/orders"), ("POST", "/agents/discount-misuse/detect"), ("POST", "/stores/snapshot")}


def test_planted_parser_reads_every_recognised_call_shape():
    assert R.derive_go_calls({"x.go": GO_OK}) == GO_OK_ROUTES


def test_planted_new_go_call_is_reported_missing():
    planted = GO_OK + ('\nfunc (c *DetectionClient) N(ctx context.Context) error {\n'
                       '\treturn c.doJSON(ctx, http.MethodPost, "/agents/refund-anomalies/detect", nil, nil)\n}\n')
    called = R.derive_go_calls({"x.go": planted})
    missing, unused = R.drift(called, GO_OK_ROUTES)
    assert missing == [("POST", "/agents/refund-anomalies/detect")] and unused == []


def test_planted_removed_go_call_is_reported_unused():
    start = GO_OK.index("func (c *DetectionClient) B(")
    planted = GO_OK[:start] + GO_OK[GO_OK.index("func (c *DetectionClient) S("):]
    missing, unused = R.drift(R.derive_go_calls({"x.go": planted}), GO_OK_ROUTES)
    assert missing == [] and unused == [("POST", "/agents/discount-misuse/detect")]


@pytest.mark.parametrize("planted", [
    GO_OK.replace('"/fixtures/orders"', "route"),                               # a doJSON path that is a variable
    GO_OK.replace('c.baseURL+path', 'c.baseURL+other'),                          # NewRequest from a non-const
    GO_OK.replace('const path = "/stores/snapshot"', 'path := pick()'),         # path no longer a const
    GO_OK.replace("http.MethodPost, path,", "http.MethodGet, path,"),           # detectOrders' verb changed
    GO_OK + '\nfunc (c *DetectionClient) R(ctx context.Context) {\n\t_, _ = c.httpClient.Do(build())\n}\n',
    GO_OK.replace("method, c.baseURL+path, nil)", "method, other, nil)", 1),  # transport not baseURL+path
    GO_OK.replace('"/fixtures/orders", nil', 'prefix + "/orders", nil'),         # concatenation not literal-first
])
def test_planted_unreadable_go_call_refuses(planted):
    with pytest.raises(R.Underivable):
        R.derive_go_calls({"x.go": planted})


def test_planted_detection_literal_outside_a_call_site_refuses(tmp_path):
    (tmp_path / "other.go").write_text('package x\n\nvar p = "/agents/coupon-leaks/detect"\n', encoding="utf-8")
    (tmp_path / "ok_test.go").write_text('package x\n\nvar q = "/stores/sync"\n', encoding="utf-8")  # tests ignored
    stray = R.stray_detection_literals(tmp_path, set(), R.app_routes(api.app))
    assert stray == ["other.go: /agents/coupon-leaks/detect"]


def test_real_orchestrator_tree_has_no_stray_detection_literal(derived):
    calls = R.derive_go_calls(R.go_sources())
    assert R.stray_detection_literals(R.GO_ROOT, {p for _, p in calls}, R.app_routes(api.app)) == []


def test_planted_go_call_to_a_route_detection_does_not_serve_refuses():
    with pytest.raises(R.Underivable):
        R._split({("POST", "/agents/no-such-agent/detect")}, R.app_routes(api.app), "planted")


def test_planted_onboarding_changes_are_seen():
    src = R.ONBOARDING_CLIENT.read_text(encoding="utf-8")
    base = R.derive_onboarding_calls(src)
    assert ("POST", "/correlation/overlaps") in base and len(base) == 9
    head = "ROUTES: dict[str, list[tuple[str, str]]] = {\n"
    assert src.count(head) == 1
    widened = src.replace(head, head + '    "x": [("/agents/failed-payments/detect", "payments")],\n')
    assert R.drift(R.derive_onboarding_calls(widened), base)[0] == [("POST", "/agents/failed-payments/detect")]
    with pytest.raises(R.Underivable):  # a second verb
        R.derive_onboarding_calls(src + "\nself._client.get('/fixtures/orders')\n")
    with pytest.raises(R.Underivable):  # a route literal outside ROUTES
        R.derive_onboarding_calls(src + "\nX = '/stores/sync'\n")


def test_planted_runbook_changes_are_seen():
    md = R.RUNBOOK.read_text(encoding="utf-8")
    assert {("GET", "/stores/pca/status"), ("POST", "/stores/sync")} <= R.derive_operator_calls(md)
    extra = md + "\n`curl -sS -H @$HOME/zbm/det.hdr -X POST http://127.0.0.1:18000/stores/snapshot`\n"
    assert ("POST", "/stores/snapshot") in R.derive_operator_calls(extra)
    with pytest.raises(R.Underivable):
        R.derive_operator_calls(md.replace("det.hdr", "other.hdr"))


@pytest.mark.parametrize("caller", CALLERS)
def test_planted_allowlist_drift_is_reported_both_ways(derived, caller):
    allowed = set(si.ROUTE_ALLOWLIST[caller])
    dropped = sorted(allowed)[0]
    assert R.drift(derived[caller], allowed - {dropped}) == ([dropped], [])
    extra = ("POST", "/stores/sync") if caller not in ("operator", "audit_desk") else ("GET", "/fixtures/orders")
    assert R.drift(derived[caller], allowed | {extra}) == ([], [extra])


# --- exact pins (C7-01): widening or narrowing any caller fails here too, even if code and call sites move together

PINNED = {
    "orchestrator": {
        ("GET", "/fixtures/orders"), ("GET", "/fixtures/subscriptions"), ("GET", "/fixtures/tier2/channel-touchpoints"),
        ("GET", "/fixtures/tier2/contract-terms"), ("GET", "/fixtures/tier2/platform-connections"),
        ("GET", "/fixtures/tier2/server-side-events"), ("POST", "/stores/snapshot"), ("POST", "/correlation/overlaps"),
        *(("POST", f"/agents/{n}/detect") for n in (
            "abandoned-cart-coverage", "affiliate-coupon-extension", "contract-pricing-term-drift",
            "cross-channel-attribution", "discount-misuse", "platform-integration", "renewal-never-triggered",
            "server-side-attribution", "broken-store-flows", "failed-payments", "refund-anomalies",
            "shipping-fee-leaks", "coupon-leaks", "revenue-anomalies")),
    },
    "onboarding": {
        ("POST", "/correlation/overlaps"),
        *(("POST", f"/agents/{n}/detect") for n in (
            "abandoned-cart-coverage", "affiliate-coupon-extension", "contract-pricing-term-drift",
            "cross-channel-attribution", "discount-misuse", "platform-integration", "renewal-never-triggered",
            "server-side-attribution")),
    },
    "operator": {
        ("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync"),
        ("POST", "/revenue-recovery/fix-plans"), ("POST", "/revenue-recovery/fix-plans/approve"),
        ("POST", "/revenue-recovery/fix-plans/applied"), ("POST", "/revenue-recovery/fix-plans/undo"),
        ("GET", "/revenue-recovery/fix-plans/{plan_id}"),
    },
    "audit_desk": {
        ("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync"), ("POST", "/stores/measure"),
        ("POST", "/revenue-recovery/report"),
    },
}
FIX_PLAN_ROUTES = {r for r in PINNED["operator"] if "fix-plans" in r[1]}


@pytest.mark.parametrize("caller", CALLERS)
def test_allowlist_is_pinned_exactly(caller):
    got = set(si.ROUTE_ALLOWLIST[caller])
    assert got == PINNED[caller], {"added": sorted(got - PINNED[caller]), "removed": sorted(PINNED[caller] - got)}


def test_no_route_is_held_by_no_caller_by_accident():
    # Every authed route either has a caller or is listed here as having none (so a new route is a decision).
    # /revenue-recovery/recheck: Lane W's orchestrator will call it (open item C6-04), nobody does today.
    no_caller = {("GET", "/fixtures/customers"), ("POST", "/revenue-recovery/recheck")}
    held = set().union(*(set(si.ROUTE_ALLOWLIST[c]) for c in CALLERS))
    authed = {r for r, a in R.app_routes(api.app).items() if a}
    assert authed - held == no_caller, sorted(authed - held)


# --- C6-04 hook: Lane W's re-check calls, in W's own shape, are derived and reported until allowlisted -----------

GO_W_SHAPE = GO_OK + '''
func (c *DetectionClient) rrCall(ctx context.Context, method, path string, body any) (int, []byte, error) {
	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, nil)
	_, _ = c.httpClient.Do(req)
	return 0, nil, err
}

func (c *DetectionClient) FixPlan(ctx context.Context, clientID, planID string) error {
	path := "/revenue-recovery/fix-plans/" + planID + "?client_id=" + url.QueryEscape(clientID)
	_, _, err := c.rrCall(ctx, http.MethodGet, path, nil)
	return err
}

func (c *DetectionClient) Recheck(ctx context.Context, req RecheckRequest) error {
	const path = "/revenue-recovery/recheck"
	_, _, err := c.rrCall(ctx, http.MethodPost, path, req)
	return err
}
'''
W_ROUTES = {("GET", "/revenue-recovery/fix-plans/{plan_id}"), ("POST", "/revenue-recovery/recheck")}


def test_c6_04_lane_w_shaped_calls_are_derived_and_reported_until_allowlisted():
    rec: set[str] = set()
    calls = R.derive_go_calls({"x.go": GO_W_SHAPE}, rec)
    authed, public = R._split(calls, R.app_routes(api.app), "lane-w-shape")
    assert W_ROUTES <= authed and not public
    assert {"/revenue-recovery/fix-plans/", "/revenue-recovery/recheck"} <= rec
    allowed = set(si.ROUTE_ALLOWLIST["orchestrator"])
    missing, _ = R.drift(authed | GO_OK_ROUTES, allowed | GO_OK_ROUTES)
    assert missing == sorted(W_ROUTES - allowed)  # today both: the merge with W fails the drift test until decided


# --- C6-03: the human fix-plan path is the operator's, and only the operator's ------------------------------------

# --- the four routes in signed mode, real detection-py app (the r2/r3 rt-usurper matrix, as tests) --------------

CATALOG = json.loads(
    '{"products_complete":true,"collections_complete":true,"menus_complete":true,'
    '"products":[{"product_id":"shopify-product-1002","handle":"summer-hat","status":"ACTIVE",'
    '"online_store_published":true,"variants_complete":true,"variants":[{"variant_id":"shopify-variant-2003",'
    '"available_for_sale":false,"price_usd":"30.00","inventory_policy":"DENY"}]}],"collections":[],'
    '"menu_items":[{"menu_item_id":"shopify-menu-item-4006","menu_handle":"main-menu","title":"Limited Drop",'
    '"type":"PRODUCT","depth":1,"target_id":"shopify-product-9999"}]}')
REFUNDS = json.loads(
    '[{"order_id":"shopify-order-5151","placed_at":"2026-10-18T05:00:00Z","financial_status":"refunded",'
    '"cancelled":false,"edited":false,"refunded_usd":"140.00","lines_complete":true,"lines":[{"sku":"GIFT-BOX",'
    '"quantity":1,"current_quantity":0,"unit_price_usd":"40.00"}],"codes_complete":true,"codes":[]}]')
SHIPPING = json.loads(
    '[{"order_id":"shopify-order-5101","placed_at":"2026-10-20T05:00:00Z","financial_status":"paid",'
    '"cancelled":false,"edited":false,"refunded_usd":"0.00","lines_complete":true,"item_value_usd":"40.00",'
    '"line_discounts_usd":"0.00","kept_item_value_usd":"40.00","units_ordered":1,"units_kept":1,'
    '"shipping_complete":true,"shipping_lines":[{"code":"standard-ground","original_usd":"0.00",'
    '"charged_usd":"0.00"}],"presentment_currency":"USD","total_shop_usd":"40.00","total_presentment":"40.00"}]')
PAYMENTS = json.loads(
    '[{"order_id":"shopify-order-5101","placed_at":"2026-10-19T12:00:00Z","financial_status":"authorized",'
    '"amount_basis":"exact","merchandise_net_usd":"90.00","same_items_paid_at":null}]')
# The bodies exactly as orchestrator-go's DetectionClient builds them (client.go request structs).
BODIES = {
    "/agents/broken-store-flows/detect": {"client_id": "acme", "catalog": CATALOG},
    "/agents/refund-anomalies/detect": {"client_id": "acme", "refunds": REFUNDS},
    "/agents/shipping-fee-leaks/detect": {"client_id": "acme", "shipping_fee": SHIPPING,
                                          "rules": {"paid_rate_floors": [{"code": "standard-ground",
                                                                          "floor_usd": "7.99"}]}},
    "/agents/failed-payments/detect": {"client_id": "acme", "as_of": "2026-10-24T12:00:00+00:00",
                                       "payments": PAYMENTS},
}
assert {("POST", p) for p in BODIES} == Q_I7_1


@pytest.fixture
def signed_on(monkeypatch):
    keys = {c: secrets.token_hex(32) for c in CALLERS}
    mod = load_api(monkeypatch, "on", {c: [{"kid": f"{c[:4]}-a", "key": k}] for c, k in keys.items()})
    return TestClient(mod.app), {c: (f"{c[:4]}-a", k) for c, k in keys.items()}


def _send(client, ck, caller, path, body: bytes, **kw):
    kid, key = ck[caller]
    return client.post(path, content=body, headers=signed_headers(caller, kid, key, "POST", path, body, **kw))


@pytest.mark.parametrize("path", sorted(BODIES))
def test_orchestrator_signed_call_on_each_new_route_is_200(signed_on, path):
    client, ck = signed_on
    r = _send(client, ck, "orchestrator", path, json.dumps(BODIES[path]).encode())
    assert r.status_code == 200, r.text
    assert isinstance(r.json()["findings"], list)


@pytest.mark.parametrize("caller", ["onboarding", "operator"])
@pytest.mark.parametrize("path", sorted(BODIES))
def test_wrong_caller_on_each_new_route_is_403(signed_on, caller, path):
    client, ck = signed_on
    r = _send(client, ck, caller, path, json.dumps(BODIES[path]).encode())
    assert r.status_code == 403 and r.json() == {"detail": si.PUBLIC_403}


AUDIT_ONLY = ("/stores/measure", "/revenue-recovery/report")


@pytest.mark.parametrize("path", AUDIT_ONLY)
def test_only_the_audit_job_may_measure_a_store_and_make_a_report(signed_on, path):
    client, ck = signed_on
    body = b'{"client_id":"acme"}'
    for caller in CALLERS:
        r = _send(client, ck, caller, path, body)
        if caller == "audit_desk":                 # let in: measure answers, the report route misses the result
            assert r.status_code == (200 if path == "/stores/measure" else 422), r.text
        else:
            assert r.status_code == 403 and r.json() == {"detail": si.PUBLIC_403}, caller
    kid, key = ck["audit_desk"]
    unsigned = client.post(path, content=body, headers=signed_headers("audit_desk", kid, "0" * 64, "POST", path, body))
    assert unsigned.status_code == 401


@pytest.mark.parametrize("path", ["/stores/snapshot", "/agents/discount-misuse/detect", "/revenue-recovery/recheck",
                                  "/revenue-recovery/fix-plans"])
def test_the_audit_job_may_nothing_else(signed_on, path):
    client, ck = signed_on
    r = _send(client, ck, "audit_desk", path, b'{"client_id":"acme"}')
    assert r.status_code == 403 and r.json() == {"detail": si.PUBLIC_403}


AUDIT_OK = '''
class HttpDetection:
    def _ask(self, method, path, **more):
        return self._net.ask(method, path, **more)

    def status(self, client):
        return self._ask("GET", f"/stores/{client}/status", limit=1)

    def measure(self, client):
        return self._ask("POST", "/stores/measure", body={}, limit=1)
'''


def test_the_audit_jobs_calls_are_read_or_refused_never_guessed():
    assert R.derive_audit_calls(AUDIT_OK) == {("GET", "/stores/x/status"), ("POST", "/stores/measure")}
    for bad in (AUDIT_OK.replace('"/stores/measure"', "path"), AUDIT_OK + "\nELSE = '/stores/sync'\n",
                AUDIT_OK + "\n    def raw(self):\n        return self._net.ask('POST', self.p)\n", "x = 1"):
        with pytest.raises(R.Underivable):
            R.derive_audit_calls(bad)


@pytest.mark.parametrize("path", sorted(BODIES))
def test_missing_or_invalid_signature_on_each_new_route_is_401(signed_on, path):
    client, ck = signed_on
    body = json.dumps(BODIES[path]).encode()
    kid, key = ck["orchestrator"]
    good = signed_headers("orchestrator", kid, key, "POST", path, body)
    variants = {
        "no headers": {"Content-Type": "application/json"},
        "no signature": {k: v for k, v in good.items() if k != "X-ZBM-Signature"},
        "wrong key": signed_headers("orchestrator", kid, secrets.token_hex(32), "POST", path, body),
        "body changed": good,  # signed over `body`, sent with one byte more
        "other route signed": signed_headers("orchestrator", kid, key, "POST", "/agents/discount-misuse/detect", body),
        "stale": signed_headers("orchestrator", kid, key, "POST", path, body, ts=int(time.time()) - 10_000),
        "bare legacy bearer": {"Authorization": "Bearer test-shared-secret-do-not-use-in-production"},
    }
    for name, h in variants.items():
        sent = body + b" " if name == "body changed" else body
        r = client.post(path, content=sent, headers=h)
        assert r.status_code == 401, (name, r.status_code, r.text)
        assert r.json() == {"detail": si.PUBLIC_401}, name


@pytest.mark.parametrize("path", sorted(BODIES))
def test_replay_on_each_new_route_is_401(signed_on, path):
    client, ck = signed_on
    body = json.dumps(BODIES[path]).encode()
    kid, key = ck["orchestrator"]
    h = signed_headers("orchestrator", kid, key, "POST", path, body)
    assert client.post(path, content=body, headers=h).status_code == 200
    again = client.post(path, content=body, headers=h)
    assert again.status_code == 401 and again.json() == {"detail": si.PUBLIC_401}


def test_denied_new_route_consumes_no_nonce(signed_on):
    # Step 5 runs before step 6: onboarding's denied attempt must not burn a nonce the orchestrator then uses.
    client, ck = signed_on
    path = "/agents/failed-payments/detect"
    body = json.dumps(BODIES[path]).encode()
    nonce = secrets.token_hex(16)
    assert _send(client, ck, "onboarding", path, body, nonce=nonce).status_code == 403
    assert _send(client, ck, "orchestrator", path, body, nonce=nonce).status_code == 200


FIX_BODIES = {
    ("POST", "/revenue-recovery/fix-plans"): {"client_id": "acme", "finding_id": "rrf1-" + "0" * 40},
    ("POST", "/revenue-recovery/fix-plans/approve"): {"client_id": "acme", "plan_id": "p-1", "plan_sha256": "0" * 64,
                                                      "approver": "op-1"},
    ("POST", "/revenue-recovery/fix-plans/applied"): {"client_id": "acme", "plan_id": "p-1", "plan_sha256": "0" * 64,
                                                      "step_keys": ["s1"], "applied_by": "op-1",
                                                      "applied_at": "2026-12-01T12:00:00Z"},
    ("POST", "/revenue-recovery/fix-plans/undo"): {"client_id": "acme", "plan_id": "p-1"},
    ("GET", "/revenue-recovery/fix-plans/{plan_id}"): None,
}
assert set(FIX_BODIES) == FIX_PLAN_ROUTES


def _fix_call(client, ck, caller, method, template):
    path = template.replace("{plan_id}", "p-1") + ("?client_id=acme" if method == "GET" else "")
    body = json.dumps(FIX_BODIES[(method, template)]).encode() if method == "POST" else b""
    kid, key = ck[caller]
    return client.request(method, path, content=body or None,
                          headers=signed_headers(caller, kid, key, method, path, body))


@pytest.mark.parametrize("route", sorted(FIX_PLAN_ROUTES))
def test_c6_03_operator_signed_passes_identity_on_each_fix_plan_route(signed_on, route):
    client, ck = signed_on
    r = _fix_call(client, ck, "operator", *route)
    # The route's own answer (no plan, no snapshot, no approval token: 4xx from rr_fix), never the identity layer's.
    assert r.json() not in ({"detail": si.PUBLIC_401}, {"detail": si.PUBLIC_403}), (route, r.status_code, r.text)
    assert r.status_code < 500, (route, r.status_code, r.text)


@pytest.mark.parametrize("caller", ["orchestrator", "onboarding"])
@pytest.mark.parametrize("route", sorted(FIX_PLAN_ROUTES))
def test_c6_03_other_callers_are_refused_the_fix_plan_routes(signed_on, caller, route):
    client, ck = signed_on
    r = _fix_call(client, ck, caller, *route)
    assert r.status_code == 403 and r.json() == {"detail": si.PUBLIC_403}
