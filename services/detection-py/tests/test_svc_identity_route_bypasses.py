"""ADR 0055: the route-drift test "refuses a call it cannot read, and fails on any difference in either direction".

Red team on 6431e98 (rt-counterfeit) planted caller code that sends a route its caller is NOT allowed and the drift
test still passed. Each variant is a rule here: with the plant in a scratch copy of the callers' code, the derivation
must either refuse (Underivable) or derive the planted route (so the allowlist comparison fails). Fake data only.

  V1  package-level Go function calls c.doJSON with the route split across two literals
  V2  a DetectionClient method sits between the string constants "/*" and "*/" (a regex comment-stripper eats it)
  V3  an operator curl sending det.hdr inside a fenced ```bash block of the runbook
  V4  onboarding names a /revenue-recovery/ route outside ROUTES (the stray guard was a prefix list)
  E2  curl -d@file / --json / -F are POST, not GET; a curl form that cannot be classified is refused
"""

from __future__ import annotations

import shutil

import pytest

import _svcid_routes as R
import api
import svc_identity as si

FOOLED = "drift test fooled: planted {caller} call to {route} is neither refused nor derived"


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A scratch copy of every caller source the derivation reads; the module is pointed at it."""
    root = tmp_path / "repo"
    shutil.copytree(R.GO_ROOT, root / "services/orchestrator-go")
    (root / "services/onboarding-py/src/integrations").mkdir(parents=True)
    shutil.copy(R.ONBOARDING_CLIENT, root / "services/onboarding-py/src/integrations/revenue_recovery.py")
    (root / "docs/deploy").mkdir(parents=True)
    shutil.copy(R.RUNBOOK, root / "docs/deploy/railway.md")
    monkeypatch.setattr(R, "GO_ROOT", root / "services/orchestrator-go")
    monkeypatch.setattr(R, "GO_CLIENT_DIR", root / "services/orchestrator-go/internal/client")
    monkeypatch.setattr(R, "ONBOARDING_CLIENT", root / "services/onboarding-py/src/integrations/revenue_recovery.py")
    monkeypatch.setattr(R, "RUNBOOK", root / "docs/deploy/railway.md")
    return root


def _refused_or_derived(caller: str, route: tuple[str, str]) -> bool:
    assert route not in si.ROUTE_ALLOWLIST[caller], "the plant must use a route the caller is not allowed"
    try:
        derived = R.derive_all(api.app)
    except R.Underivable:
        return True
    return route in derived[caller]


def test_scratch_copy_unplanted_derives_like_the_repo(tree):
    # Control: the scratch copy alone neither refuses nor changes the derivation (so a refusal below is the plant's).
    assert {c: R.derive_all(api.app)[c] for c in ("orchestrator", "onboarding", "operator")} == {
        c: set(si.ROUTE_ALLOWLIST[c]) for c in ("orchestrator", "onboarding", "operator")}


def test_v1_package_level_function_with_split_literal_route(tree):
    (R.GO_CLIENT_DIR / "zz_rt_v1.go").write_text('''package client

import (
	"context"
	"net/http"
)

// ScanCouponLeaks runs the coupon-leaks agent for one client (planted).
func ScanCouponLeaks(ctx context.Context, c *DetectionClient, clientID string) error {
	var out findingsResponse
	body := map[string]string{"client_id": clientID}
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon-leaks"+"/detect", body, &out)
}
''', encoding="utf-8")
    route = ("POST", "/agents/coupon-leaks/detect")
    assert _refused_or_derived("orchestrator", route), FOOLED.format(caller="orchestrator", route=route)


@pytest.mark.parametrize("name", ["scanRevenueAnomalies", "ScanRevenueAnomalies"])
def test_v2_method_between_comment_lookalike_string_constants(tree, name):
    (R.GO_CLIENT_DIR / "zz_rt_v2.go").write_text(f'''package client

import (
	"context"
	"net/http"
)

const rtNoteOpen = "/*"

// {name} runs the revenue-anomalies agent for one client (planted).
func (c *DetectionClient) {name}(ctx context.Context, clientID string) error {{
	var out findingsResponse
	body := map[string]string{{"client_id": clientID}}
	return c.doJSON(ctx, http.MethodPost, "/agents/revenue-anomalies/detect", body, &out)
}}

const rtNoteClose = "*/"
''', encoding="utf-8")
    route = ("POST", "/agents/revenue-anomalies/detect")
    assert _refused_or_derived("orchestrator", route), FOOLED.format(caller="orchestrator", route=route)


ANCHOR = "The re-check of an applied fix (`POST /revenue-recovery/recheck`) is not one of your calls"


def test_v3_fenced_runbook_curl_is_read(tree):
    md = R.RUNBOOK.read_text(encoding="utf-8")
    assert md.count(ANCHOR) == 1
    R.RUNBOOK.write_text(md.replace(ANCHOR, "20. Re-check the applied fix yourself:\n\n```bash\ncurl -sS -X POST "
                                    "-H @$HOME/zbm/det.hdr -H 'Content-Type: application/json' -d @$HOME/zbm/rc.json "
                                    "\\\n  http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n" + ANCHOR),
                         encoding="utf-8")
    route = ("POST", "/revenue-recovery/recheck")
    assert _refused_or_derived("operator", route), FOOLED.format(caller="operator", route=route)


def test_v4_onboarding_route_outside_routes_is_refused(tree):
    src = R.ONBOARDING_CLIENT.read_text(encoding="utf-8")
    anchor = '        return self._post(CORRELATION_ROUTE, {"findings": findings})\n'
    assert src.count(anchor) == 1 and src.count('CORRELATION_ROUTE = "/correlation/overlaps"') == 1
    src = src.replace('CORRELATION_ROUTE = "/correlation/overlaps"',
                      'CORRELATION_ROUTE = "/correlation/overlaps"\nRECHECK_ROUTE = "/revenue-recovery/recheck"')
    src = src.replace(anchor, anchor + "\n    def recheck(self, body: dict) -> Any:\n"
                      "        return self._post(RECHECK_ROUTE, body)\n")
    R.ONBOARDING_CLIENT.write_text(src, encoding="utf-8")
    route = ("POST", "/revenue-recovery/recheck")
    assert _refused_or_derived("onboarding", route), FOOLED.format(caller="onboarding", route=route)


# --- E2: the curl method --------------------------------------------------------------------------------------------

URL = "http://127.0.0.1:18000/revenue-recovery/recheck"


@pytest.mark.parametrize("flags", [
    "-d@$HOME/zbm/rc.json", "-d @$HOME/zbm/rc.json", "--data=@rc.json", "--data-binary @rc.json",
    "--data-raw '{}'", "--data-urlencode a=b", "--json @rc.json", "--json '{}'", "-F f=@rc.json",
    "--form f=@rc.json", "--form-string a=b",
])
def test_e2_curl_body_forms_are_post(flags):
    md = f"step: `curl -sS -H @$HOME/zbm/det.hdr {flags} {URL}`\n"
    assert R.derive_operator_calls(md) == {("POST", "/revenue-recovery/recheck")}


@pytest.mark.parametrize("flags,method", [("", "GET"), ("-X POST", "POST"), ("-XPOST", "POST"),
                                          ("--request=PUT", "PUT"), ("-X DELETE -d '{}'", "DELETE")])
def test_e2_curl_explicit_and_default_methods(flags, method):
    md = f"step: `curl -sS -H @$HOME/zbm/det.hdr {flags} {URL}`\n"
    assert R.derive_operator_calls(md) == {(method, "/revenue-recovery/recheck")}


@pytest.mark.parametrize("flags", ["-G -d a=b", "--get -d a=b", "-T rc.json", "--upload-file rc.json", "-I",
                                   "--head", "--some-new-flag", "-K cfg", "--config cfg", "-Z"])
def test_e2_curl_form_that_cannot_be_classified_is_refused(flags):
    md = f"step: `curl -sS -H @$HOME/zbm/det.hdr {flags} {URL}`\n"
    with pytest.raises(R.Underivable):
        R.derive_operator_calls(md)


def test_e2_det_hdr_command_that_is_not_a_plain_curl_is_refused():
    with pytest.raises(R.Underivable):
        R.derive_operator_calls(f"```bash\nsudo curl -sS -H @$HOME/zbm/det.hdr {URL}\n```\n")
