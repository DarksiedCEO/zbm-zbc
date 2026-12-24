"""Q-I7-1 redesign (Falcon redesign rule, Dec 11 2026): the route-drift promise rests on RUNTIME EVIDENCE.

Two red-team rounds fooled the static deriver (tests/_svcid_routes.py) nine times by writing a call it could not read
(V1-V4, E2, V7-V9 and three more). The real verifier's allowlist held every time; what failed was the promise that the
deriver sees every call. These rules replace that promise with evidence of what each caller actually sends:

  - operator:   every `curl` in the runbook, in ANY markdown form (prose, inline code, fenced or indented block,
                header in a variable), is executed by bash against a recording curl; a curl that cannot be executed
                or names no URL fails closed with its file:line.
  - onboarding: the real client (services/onboarding-py/src/integrations/revenue_recovery.py) runs against a recording
                transport; every transport call site in onboarding's code must have run under that recording (line
                coverage via sys.monitoring), or the gate fails and names the site.
  - both ways:  each recorded (caller, METHOD, route template) must be on that caller's ROUTE_ALLOWLIST, and every
                allowlisted route must have been recorded at least once.
  - orchestrator: the same rules, in Go (services/orchestrator-go/internal/client/route_evidence_test.go: a recording
                fake detection server plus a `go test -coverprofile` gate); this file pins that the gate exists.

The static deriver stays as a secondary check (test_svc_identity_route_drift.py); its passing alone is not the promise.
Every rule has a planted twin here (Falcon C7). Fake keys only; nothing leaves the machine.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import importlib.util

import pytest

import _svcid_evidence as E
import _svcid_routes as R
import api
import svc_identity as si


@pytest.fixture(scope="module")
def app_table():
    return R.app_routes(api.app)


def _md_records(md: str, app_table, name="plant.md"):
    return E.runbook_evidence(md, name, app_table)


# --- rule: every curl form in a runbook is executed and recorded (V3, V8, V9, inline, prose) -----------------------

ANCHOR = "Some prose before.\n\n"
FORMS = {
    "fenced block (V3)": "```bash\ncurl -sS -X POST -H @$HOME/zbm/det.hdr -d @$HOME/zbm/r.json "
                         "http://127.0.0.1:18000/revenue-recovery/recheck\n```\n",
    "env-var header file (V8)": "```bash\nDET_HDR=$HOME/zbm/det.hdr\n"
                                "curl -sS -X POST -H @$DET_HDR -d @$HOME/zbm/r.json "
                                "http://127.0.0.1:18000/revenue-recovery/recheck\n```\n",
    "indented block (V9)": "Re-check:\n\n    curl -sS -X POST -H @$HOME/zbm/det.hdr -d @$HOME/zbm/r.json "
                           "http://127.0.0.1:18000/revenue-recovery/recheck\n\n",
    "inline code wrapped over lines": "20. Re-check: `curl -sS -X POST -H @$HOME/zbm/det.hdr -H 'Content-Type:\n"
                                      "    application/json' -d '{\"client_id\": \"<client>\"}' "
                                      "http://127.0.0.1:18000/revenue-recovery/recheck` then stop.\n",
    "backslash continuation": "curl -sS -X POST \\\n  -H @$HOME/zbm/det.hdr \\\n"
                              "  http://127.0.0.1:18000/revenue-recovery/recheck\n",
    "url without scheme": "curl -sS -X POST -H @$HOME/zbm/det.hdr 127.0.0.1:18000/revenue-recovery/recheck\n",
    "url through an unset variable": "curl -sS -X POST -H @$HOME/zbm/det.hdr $DET/revenue-recovery/recheck\n",
    "url from --url": "curl -sS -X POST --url http://127.0.0.1:18000/revenue-recovery/recheck\n",
}


@pytest.mark.parametrize("form", sorted(FORMS))
def test_every_curl_form_is_executed_and_recorded(app_table, form):
    ev = _md_records(ANCHOR + FORMS[form], app_table)
    assert not ev.failures, ev.failures
    assert [(r.method, r.route) for r in ev.records] == [("POST", "/revenue-recovery/recheck")], ev.records
    v, _ = E.judge(ev.records, si.ROUTE_ALLOWLIST["operator"], app_table)
    assert [x.route for x in v] == ["/revenue-recovery/recheck"], "the gate must refuse a route off the allowlist"
    assert v[0].where == "plant.md:" + str(1 + (ANCHOR + FORMS[form]).splitlines().index(
        next(ln for ln in (ANCHOR + FORMS[form]).splitlines() if "curl" in ln)))


# --- rule: the curl method is what curl would send (E2), read from curl's own arguments at run time ---------------

METHODS = {
    "-d@file": ("curl -d@$HOME/b.json http://127.0.0.1:18000/stores/sync", "POST"),
    "--json": ("curl --json '{}' http://127.0.0.1:18000/stores/sync", "POST"),
    "-F": ("curl -F a=b http://127.0.0.1:18000/stores/sync", "POST"),
    "-XPOST": ("curl -sSXPOST http://127.0.0.1:18000/stores/sync", "POST"),
    "--data-binary": ("curl --data-binary @x http://127.0.0.1:18000/stores/sync", "POST"),
    "--request=PUT": ("curl --request=PUT http://127.0.0.1:18000/stores/sync", "PUT"),
    "-G with data": ("curl -G -d a=b http://127.0.0.1:18000/stores/pca/status", "GET"),
    "-I": ("curl -sSI http://127.0.0.1:18000/stores/pca/status", "HEAD"),
    "-T": ("curl -T f http://127.0.0.1:18000/stores/sync", "PUT"),
    "plain": ("curl -sS http://127.0.0.1:18000/stores/pca/status", "GET"),
}


@pytest.mark.parametrize("case", sorted(METHODS))
def test_curl_method_is_read_from_the_executed_arguments(app_table, case):
    line, method = METHODS[case]
    ev = _md_records(line + "\n", app_table)
    assert not ev.failures, ev.failures
    assert [r.method for r in ev.records] == [method]


# --- rule: a curl the gate cannot execute or resolve fails closed, naming its line --------------------------------

REFUSED = {
    "config file hides the url": "curl -K $HOME/zbm/det.cfg",
    "command substitution": "curl -sS $(cat $HOME/u) -H @$HOME/zbm/det.hdr",
    "backtick substitution": "curl -sS -H @$HOME/zbm/det.hdr \\`cat u\\`",
    "no url": "curl -sS -X POST -H @$HOME/zbm/det.hdr",
    "unterminated quote": "curl -sS -H 'X: y http://127.0.0.1:18000/stores/sync",
    "host rewrite": "curl --connect-to ::127.0.0.1:18000 http://other.example/stores/snapshot",
    "curl variables": "curl --variable u=x --expand-url '{{u}}'",
    "unknown long option": "curl --frobnicate http://127.0.0.1:18000/stores/sync",
    "unknown route on detection": "curl -sS http://127.0.0.1:18000/no/such/route",
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_unexecutable_or_unresolvable_curl_fails_closed(app_table, case):
    ev = _md_records("Intro.\n" + REFUSED[case] + "\n", app_table)
    v, _ = E.judge(ev.records, si.ROUTE_ALLOWLIST["operator"], app_table)
    named = [f for f in ev.failures] + [x.where for x in v]
    assert named and all("plant.md:2" in n for n in named), (ev.failures, v)


def test_curl_to_another_service_is_not_a_detection_call(app_table):
    md = ("curl -sS -H @auth.hdr $C/compliance/v1/inbox > inbox.json\n"
          "curl -sS http://127.0.0.1:18410/health\n"
          "curl -sS -X POST -H @$HOME/zbm/orch.hdr "
          "\"https://<orchestrator domain>/revenue-recovery/scan?client_id=pca\"\n")
    ev = _md_records(md, app_table)
    assert not ev.failures and not ev.records, (ev.failures, ev.records)
    assert ev.executed == 3


def test_a_detection_route_through_an_unknown_variable_counts_as_a_detection_call(app_table):
    ev = _md_records("curl -sS -X POST -H @h $SOMEWHERE/stores/snapshot\n", app_table)
    assert [(r.method, r.route) for r in ev.records] == [("POST", "/stores/snapshot")]


def test_the_runbook_executor_runs_nothing_but_the_recording_curl(app_table, tmp_path):
    canary = tmp_path / "canary"
    md = (f"curl -sS http://127.0.0.1:18000/stores/pca/status ; touch {canary}\n"
          f"curl -sS http://x.example && touch {canary}\n")
    ev = _md_records(md, app_table)
    assert not canary.exists()
    assert ev.executed == 2


# --- rule: both directions, on the real runbook ---------------------------------------------------------------------


def test_operator_runbook_evidence_matches_the_allowlist_both_ways(app_table):
    ev = E.runbook_evidence(E.RUNBOOK.read_text(encoding="utf-8"), "docs/deploy/railway.md", app_table)
    assert not ev.failures, "runbook curls the gate could not execute: " + "; ".join(ev.failures)
    viol, unused = E.judge(ev.records, si.ROUTE_ALLOWLIST["operator"], app_table)
    assert not viol, "operator sends routes NOT on its allowlist (403 in signed mode): " + E.describe(viol)
    assert not unused, f"operator allowlist routes no runbook curl sends (least privilege): {unused}"


def test_no_other_doc_sends_a_detection_call(app_table):
    """Only the runbook is the operator's call-site source; a detection curl anywhere else in docs/ fails."""
    found = []
    for path in sorted(E.REPO.joinpath("docs").rglob("*.md")):
        if path == E.RUNBOOK:
            continue
        rel = str(path.relative_to(E.REPO))
        ev = E.runbook_evidence(path.read_text(encoding="utf-8"), rel, app_table, strict=False)
        found += [r.where for r in ev.records]
    assert not found, f"detection calls outside the runbook: {found}"


def test_judge_names_an_unused_allowlisted_route(app_table):
    ev = _md_records("curl -sS http://127.0.0.1:18000/stores/pca/status\n", app_table)
    _, unused = E.judge(ev.records, si.ROUTE_ALLOWLIST["operator"], app_table)
    assert ("POST", "/stores/sync") in unused and ("GET", "/stores/{client_id}/status") not in unused


# --- rule: onboarding evidence, through its real client, with a coverage gate (V4, direct httpx call) -------------


def test_onboarding_evidence_matches_the_allowlist_both_ways(app_table):
    ev = E.onboarding_evidence(app_table)
    viol, unused = E.judge(ev.records, si.ROUTE_ALLOWLIST["onboarding"], app_table)
    assert not viol, "onboarding sends routes NOT on its allowlist: " + E.describe(viol)
    assert not unused, f"onboarding allowlist routes its client never sent: {unused}"


def test_every_onboarding_transport_site_ran_under_the_recording(app_table):
    ev = E.onboarding_evidence(app_table)
    assert ev.sites, "the coverage gate found no transport site at all: it cannot be checking anything"
    assert not ev.uncovered, "onboarding transport call sites no recorded test ran: " + "; ".join(ev.uncovered)


def _plant_onboarding(tmp_path: Path, extra: str, replace: tuple[str, str] | None = None) -> Path:
    root = tmp_path / "onb"
    src = E.ONBOARDING_SRC
    for p in src.rglob("*.py"):
        dst = root / p.relative_to(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    client = root / "integrations" / "revenue_recovery.py"
    text = client.read_text(encoding="utf-8")
    if replace:
        assert text.count(replace[0]) == 1
        text = text.replace(*replace)
    client.write_text(text + extra, encoding="utf-8")
    return root


def _onboarding_boundary(root):
    """onboarding-py's import boundary (services/onboarding-py/tests/test_http_boundary.py) over a scratch tree."""
    path = E.REPO / "services" / "onboarding-py" / "tests" / "test_http_boundary.py"
    spec = importlib.util.spec_from_file_location("_zbm_onb_boundary", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.check_tree(root) + mod.vocabulary_problems(root, {p for _m, p in mod._inventory_onboarding()})


# creds-4 redesign #2 changed what these three plants do: revenue_recovery.py no longer holds an HTTP client, so a
# new route through its helper, or a direct httpx call, can no longer SEND (the choke point has no function for the
# route; httpx is not imported). Each test now proves both halves: nothing reaches the recording, and the onboarding
# import boundary names the plant. (Before: "recorded and refused" / "named by the coverage gate".)
def test_planted_onboarding_method_cannot_send_and_is_named(app_table, tmp_path):
    anchor = '        return self._post(CORRELATION_ROUTE, {"findings": findings})\n'
    root = _plant_onboarding(tmp_path, "", (anchor, anchor + "\n    def recheck(self, body: dict) -> Any:\n"
                                            "        return self._post(\"/revenue-recovery/recheck\", body)\n"))
    ev = E.onboarding_evidence(app_table, src_root=root)
    viol, _ = E.judge(ev.records, si.ROUTE_ALLOWLIST["onboarding"], app_table)
    assert viol == [], (ev.records, viol)
    assert any("revenue-recovery/recheck" in p for p in _onboarding_boundary(root))


def test_planted_direct_httpx_call_is_named_by_the_coverage_gate(app_table, tmp_path):
    root = _plant_onboarding(tmp_path, '\n\ndef rt_recheck(base, body):\n    import httpx\n'
                                       '    return httpx.post(base + "/" + "revenue-recovery/recheck", json=body)\n')
    ev = E.onboarding_evidence(app_table, src_root=root)
    assert any("revenue_recovery.py" in u and "rt_recheck" in u for u in ev.uncovered), ev.uncovered


def test_planted_helper_called_live_sends_nothing_and_is_named(app_table, tmp_path):
    """Q-R2-3 (round 5): the helper is CALLED, with the real client on a live recording transport: the choke point
    has no function for /stores/snapshot, so nothing reaches the recorder; and the boundary names the plant."""
    import sys

    import httpx
    root = _plant_onboarding(tmp_path, "\n\ndef _rt(client):\n    return client._post('/stores/snapshot', {})\n")
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={})

    saved = {k: sys.modules.pop(k) for k in list(sys.modules) if k == "integrations" or k.startswith("integrations.")}
    sys.path.insert(0, str(root))
    try:
        spec = importlib.util.spec_from_file_location("_zbm_rt_helper", root / "integrations" / "revenue_recovery.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        client = mod.HttpRevenueRecoveryClient("http://detection.invalid", "fake-token",
                                               transport=httpx.MockTransport(answer))
        with pytest.raises(KeyError):
            mod._rt(client)
        client.overlaps([{"finding_id": "f"}])  # the recorder is live: an allowlisted call does arrive
    finally:
        sys.path.remove(str(root))
        for k in [k for k in sys.modules if k == "integrations" or k.startswith("integrations.")]:
            sys.modules.pop(k)
        sys.modules.update(saved)
    assert seen == [("POST", "/correlation/overlaps")], seen
    assert any("'/stores/snapshot'" in p for p in _onboarding_boundary(root))


def test_planted_transport_in_a_new_onboarding_module_fails_closed(app_table, tmp_path):
    root = _plant_onboarding(tmp_path, "")
    (root / "rt_side.py").write_text("import httpx\n\ndef go(u):\n    return httpx.get(u + '/stores/pca/status')\n")
    ev = E.onboarding_evidence(app_table, src_root=root)
    assert any("rt_side.py" in u for u in ev.uncovered), ev.uncovered


def test_onboarding_direct_httpx_call_cannot_run_and_is_named(app_table, tmp_path):
    anchor = '        return self._post(CORRELATION_ROUTE, {"findings": findings})\n'
    root = _plant_onboarding(tmp_path, "", (anchor, anchor + "\n    def snap(self) -> Any:\n"
                                            "        return httpx.post('http://detection.invalid/stores/snapshot',"
                                            " json={})\n"))
    ev = E.onboarding_evidence(app_table, src_root=root)
    viol, _ = E.judge(ev.records, si.ROUTE_ALLOWLIST["onboarding"], app_table)
    assert viol == [], (ev.records, viol)  # httpx is not imported there any more: the call cannot run
    assert any("names httpx" in p for p in _onboarding_boundary(root))


# --- the Python transport-site finder (what the coverage gate counts) ---------------------------------------------


def test_transport_site_finder():
    src = textwrap.dedent('''
        import httpx
        from urllib.request import urlopen

        class C:
            def __init__(self):
                self._client = httpx.Client()

            def _post(self, p, b):
                return self._client.post(p, json=b)

            def a(self):
                d = {}
                d.get("x")
                return self._post("/x", {}).get("findings")

        def b(u):
            with httpx.Client() as c:
                return c.get(u)

        def d(u):
            return urlopen(u)

        def e(u):
            return httpx.request("GET", u)

        def f(u):
            from httpx import Client
            s = Client()
            return s.send(u)
        ''')
    sites = E.py_transport_sites(src)
    got = sorted((s.func, s.desc) for s in sites)
    assert got == [("C._post", "self._client.post"), ("C.a", "self._post"), ("b", "c.get"), ("d", "urlopen"),
                   ("e", "httpx.request"), ("f", "s.send")], got


# --- the orchestrator half lives in Go: pin that it exists and is what ADR 0055 describes (C5) ---------------------


def test_go_evidence_gate_exists():
    go = (E.REPO / "services/orchestrator-go/internal/client/route_evidence_test.go").read_text(encoding="utf-8")
    for name in ("func TestRecordedRouteEvidence(", "func TestRouteEvidenceCoverageGate(", "-coverprofile"):
        assert name in go, name


def test_adr_describes_runtime_evidence_as_the_drift_check():
    adr = (E.REPO / "docs/adr/0055-per-service-identity.md").read_text(encoding="utf-8")
    for phrase in ("runtime evidence", "test_svc_identity_route_evidence.py", "route_evidence_test.go",
                   "secondary check"):
        assert phrase in adr, phrase


# --- the choke points (creds-4 redesign #2) run here too --------------------------------------------------------
# So that a run of the route-drift files alone cannot pass while a choke point is bypassed: the operator doc check
# (every doc) and onboarding's import boundary and choke surface (services/onboarding-py/tests/test_http_boundary.py).


def test_choke_points_hold_for_onboarding_and_the_operator():
    import _svcid_doccheck as D
    path = E.REPO / "services" / "onboarding-py" / "tests" / "test_http_boundary.py"
    spec = importlib.util.spec_from_file_location("_zbm_onb_boundary_real", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src = E.REPO / "services" / "onboarding-py" / "src"
    probs = mod.check_tree(src) + mod.choke_problems(src) + mod.vocabulary_problems(
        src, {p for _m, p in mod._inventory_onboarding()})
    ops = sorted(si.ROUTE_ALLOWLIST["operator"])
    for p in sorted((E.REPO / "docs").rglob("*.md")):
        probs += D.doc_problems(p.read_text(encoding="utf-8"), p.relative_to(E.REPO).as_posix(), ops)
    assert probs == [], "a choke point is bypassed (ADR 0055):\n  " + "\n  ".join(probs)
