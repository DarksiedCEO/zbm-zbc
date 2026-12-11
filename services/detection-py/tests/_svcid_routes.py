"""Derive, from the callers' own code, every detection-py route each svcid caller calls (ADR 0055, Q-I7-1).

svc_identity.ROUTE_ALLOWLIST is security policy fixed in code and "derived from the call sites". This module does the
deriving, so a test can hold the allowlist to the call sites exactly, in both directions:
  - a route a caller calls that its allowlist lacks would be a 403 the moment signed mode is on (Q-I7-1);
  - a route on an allowlist that its caller no longer calls is privilege nobody uses (least privilege).

Sources (read as text, never run):
  orchestrator  services/orchestrator-go/internal/client/*.go (non-test): every request a *DetectionClient method makes
  onboarding    services/onboarding-py/src/integrations/revenue_recovery.py: ROUTES + CORRELATION_ROUTE, all POST
  operator      docs/deploy/runbook curl lines that send the detection header file (~/zbm/det.hdr)

Fail closed: a request whose route cannot be read off as a literal, a detection route named anywhere in
orchestrator-go outside a recognised call site, a call to a route detection-py does not serve, or a runbook with no
operator curl line, is an Underivable error, never a silent empty set.

The committed inventory docs/security/service-identity-routes.json is rendered from these derivations;
orchestrator-go's own tests read it (internal/client/route_inventory_test.go, cmd/orchestrator/svcid_scan_e2e_test.go).
Re-render after a call site changes (from services/detection-py):
    PYTHONPATH=src:tests python3 tests/_svcid_routes.py --write
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
GO_CLIENT_DIR = REPO / "services" / "orchestrator-go" / "internal" / "client"
GO_ROOT = REPO / "services" / "orchestrator-go"
ONBOARDING_CLIENT = REPO / "services" / "onboarding-py" / "src" / "integrations" / "revenue_recovery.py"
RUNBOOK = REPO / "docs" / "deploy" / "railway.md"
INVENTORY = REPO / "docs" / "security" / "service-identity-routes.json"
OPERATOR_HEADER_FILE = "det.hdr"

Route = tuple[str, str]  # (METHOD, detection-py route template)


class Underivable(AssertionError):
    """The call sites could not be read with certainty: the drift check refuses instead of guessing."""


# --- detection-py's own route table ------------------------------------------------------------------------------


def app_routes(app) -> dict[Route, bool]:
    """(METHOD, template) -> True when the route needs a service credential (has the require_auth dependency)."""
    out: dict[Route, bool] = {}
    for r in app.routes:
        methods = getattr(r, "methods", None)
        dependant = getattr(r, "dependant", None)
        if not methods or dependant is None:
            continue
        authed = any(getattr(d.call, "__name__", "") in ("require_auth", "require_service_identity")
                     for d in dependant.dependencies)
        for m in methods:
            out[(m.upper(), r.path)] = authed
    return out


def _template_re(template: str) -> re.Pattern:
    parts = re.split(r"(\{[^/{}]+\})", template)
    return re.compile("".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts) + r"\Z")


def to_template(method: str, path: str, routes: Iterable[Route]) -> Route | None:
    """The app route a concrete (method, path) reaches; a static template wins over a parameterised one."""
    path = path.split("?", 1)[0]
    hits = sorted((t for m, t in routes if m == method and _template_re(t).match(path)), key=lambda t: t.count("{"))
    return (method, hits[0]) if hits else None


# --- orchestrator-go ---------------------------------------------------------------------------------------------

_FUNC_RE = re.compile(r"^func \((\w+) \*?(\w+)\) (\w+)\(", re.M)
_CALL_TOKENS = (".doJSON(", ".detectOrders(", "http.NewRequest(", "http.NewRequestWithContext(", ".httpClient.Do(")
_DOJSON_RE = re.compile(r'\.doJSON\(\s*\w+,\s*http\.Method(\w+),\s*"(/[^"]*)"')
_DETECT_ORDERS_RE = re.compile(r'\.detectOrders\(\s*\w+,\s*"(/[^"]*)"')
_NEWREQ_RE = re.compile(r"http\.NewRequest(?:WithContext)?\(\s*(?:\w+,\s*)?http\.Method(\w+),"
                        r"\s*\w+\.baseURL\s*\+\s*(\w+)")
_CONST_RE = re.compile(r'\bconst (\w+) = "(/[^"]*)"')
_LITERAL_RE = re.compile(r'"(/[^"\s]*)"')


def _strip_go_comments(src: str) -> str:
    """Line comments out (route-shaped text in a comment is not a call). No route literal contains //."""
    return re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", src, flags=re.S))


def go_funcs(src: str) -> list[tuple[str, str, str]]:
    """(receiver type, method name, body) for every top-level method; gofmt closes each with '}' in column 0."""
    out = []
    for m in _FUNC_RE.finditer(src):
        end = re.compile(r"^}\s*$", re.M).search(src, m.end())
        if end is None:
            raise Underivable(f"cannot find the end of func {m.group(3)}")
        out.append((m.group(2), m.group(3), src[m.start():end.end()]))
    return out


def derive_go_calls(sources: dict[str, str]) -> set[Route]:
    """Every (METHOD, concrete path) a *DetectionClient method requests, from non-test Go sources {name: text}.

    Recognised call shapes: c.doJSON(ctx, http.MethodX, "/literal", ...); c.detectOrders(ctx, "/literal", ...) (POST,
    checked against detectOrders' own body); http.NewRequestWithContext(ctx, http.MethodX, c.baseURL+name, ...) with
    `const name = "/literal"` in the same method. Any other request in a DetectionClient method is Underivable."""
    calls: set[Route] = set()
    helper_method = None
    for name, raw in sorted(sources.items()):
        src = _strip_go_comments(raw)
        for recv, fn, body in go_funcs(src):
            if recv != "DetectionClient":
                continue
            if fn == "doJSON":
                continue  # the transport itself: takes the path as a parameter
            if fn == "detectOrders":
                if not re.search(r"\.doJSON\(\s*\w+,\s*http\.MethodPost,\s*path\b", body):
                    raise Underivable(f"{name}: detectOrders no longer posts its path through doJSON")
                helper_method = "POST"
                continue
            found = 0
            for m in _DOJSON_RE.finditer(body):
                calls.add((m.group(1).upper(), m.group(2)))
                found += 1
            for m in _DETECT_ORDERS_RE.finditer(body):
                calls.add(("DETECT_ORDERS", m.group(1)))
                found += 1
            consts = dict(_CONST_RE.findall(body))
            for m in _NEWREQ_RE.finditer(body):
                if m.group(2) not in consts:
                    raise Underivable(f"{name}: {fn} builds a request from {m.group(2)}, which is not a const route")
                calls.add((m.group(1).upper(), consts[m.group(2)]))
                found += 1
            requests = sum(body.count(t) for t in _CALL_TOKENS if t != ".httpClient.Do(")
            if requests != found:
                raise Underivable(f"{name}: DetectionClient.{fn} makes {requests} request(s) but only {found} have a "
                                  "literal route; write the route as a literal (or a const) in the call")
            if ".httpClient.Do(" in body and not _NEWREQ_RE.search(body):
                raise Underivable(f"{name}: DetectionClient.{fn} sends a request this check cannot read")
    if any(m == "DETECT_ORDERS" for m, _ in calls):
        if helper_method is None:
            raise Underivable("detectOrders is called but its definition was not found")
        calls = {(helper_method if m == "DETECT_ORDERS" else m, p) for m, p in calls}
    return calls


def go_sources(root: Path = GO_CLIENT_DIR) -> dict[str, str]:
    files = {p.name: p.read_text(encoding="utf-8")
             for p in sorted(root.glob("*.go")) if not p.name.endswith("_test.go")}
    if not files:
        raise Underivable(f"no Go sources under {root}")
    return files


def stray_detection_literals(go_root: Path, recognised: set[str], routes: Iterable[Route]) -> list[str]:
    """Route literals anywhere in orchestrator-go's non-test Go code that name a detection-py route but are not a
    recognised DetectionClient call site: a request built some other way, which the derivation would miss."""
    templates = sorted({t for _, t in routes})
    out = []
    for p in sorted(go_root.rglob("*.go")):
        if p.name.endswith("_test.go"):
            continue
        for lit in _LITERAL_RE.findall(_strip_go_comments(p.read_text(encoding="utf-8"))):
            if lit in recognised:
                continue
            if any(_template_re(t).match(lit) for t in templates):
                out.append(f"{p.relative_to(go_root)}: {lit}")
    return out


def orchestrator_routes(app_table: dict[Route, bool]) -> tuple[set[Route], set[Route]]:
    """(authed routes, public routes) orchestrator-go calls, as detection-py route templates."""
    calls = derive_go_calls(go_sources())
    stray = stray_detection_literals(GO_ROOT, {p for _, p in calls}, app_table)
    if stray:
        raise Underivable("detection routes named outside a recognised DetectionClient call: " + "; ".join(stray))
    return _split(calls, app_table, "orchestrator-go")


def _split(calls: set[Route], app_table: dict[Route, bool], who: str) -> tuple[set[Route], set[Route]]:
    authed, public = set(), set()
    for method, path in calls:
        t = to_template(method, path, app_table)
        if t is None:
            raise Underivable(f"{who} calls {method} {path}, which detection-py does not serve")
        (authed if app_table[t] else public).add(t)
    return authed, public


# --- onboarding-py -----------------------------------------------------------------------------------------------


def derive_onboarding_calls(src: str) -> set[Route]:
    """ROUTES values + CORRELATION_ROUTE; the client posts every one (it has no other HTTP verb)."""
    tree = ast.parse(src)
    values: dict[str, object] = {}
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
        if isinstance(target, ast.Name) and target.id in ("ROUTES", "CORRELATION_ROUTE") and node.value is not None:
            values[target.id] = ast.literal_eval(node.value)
    if set(values) != {"ROUTES", "CORRELATION_ROUTE"}:
        raise Underivable("onboarding-py revenue_recovery.py: ROUTES / CORRELATION_ROUTE not found as literals")
    verbs = set(re.findall(r"self\._client\.(\w+)\(", src))
    if verbs != {"post"}:
        raise Underivable(f"onboarding-py revenue_recovery.py: client verbs {sorted(verbs)}, expected only post")
    paths = {p for group in values["ROUTES"].values() for p, _field in group} | {values["CORRELATION_ROUTE"]}
    stray = {lit for lit in re.findall(r"[\"'](/(?:agents|fixtures|stores|correlation)[^\"']*)[\"']", src)} - paths
    if stray:
        raise Underivable(f"onboarding-py revenue_recovery.py names routes outside ROUTES: {sorted(stray)}")
    return {("POST", p) for p in paths}


def onboarding_routes(app_table: dict[Route, bool]) -> set[Route]:
    authed, public = _split(derive_onboarding_calls(ONBOARDING_CLIENT.read_text(encoding="utf-8")), app_table,
                            "onboarding-py")
    if public:
        raise Underivable(f"onboarding-py calls public routes {sorted(public)}: list them in the inventory")
    return authed


# --- operator (runbook) ------------------------------------------------------------------------------------------


def derive_operator_calls(markdown: str) -> set[Route]:
    """Every inline-code curl command in the runbook that sends the detection header file."""
    calls = set()
    for cmd in re.findall(r"`(curl [^`]*)`", markdown):
        if OPERATOR_HEADER_FILE not in cmd:
            continue
        cmd = " ".join(cmd.split())
        url = re.search(r"https?://[^/\s'\"]+(/[^\s'\"]*)", cmd)
        if url is None:
            raise Underivable(f"runbook curl with {OPERATOR_HEADER_FILE} has no URL: {cmd[:80]}")
        verb = re.search(r"(?:-X|--request)\s+([A-Za-z]+)", cmd)
        method = verb.group(1).upper() if verb else ("POST" if re.search(r"\s(-d|--data\S*)\s", cmd) else "GET")
        calls.add((method, url.group(1)))
    if not calls:
        raise Underivable(f"no operator curl line with {OPERATOR_HEADER_FILE} in the runbook")
    return calls


def operator_routes(app_table: dict[Route, bool]) -> set[Route]:
    authed, public = _split(derive_operator_calls(RUNBOOK.read_text(encoding="utf-8")), app_table, "operator runbook")
    if public:
        raise Underivable(f"the operator runbook calls public routes {sorted(public)}")
    return authed


# --- comparison and the rendered inventory -----------------------------------------------------------------------


def drift(called: set[Route], allowed: Iterable[Route]) -> tuple[list[Route], list[Route]]:
    """(missing: called but not allowed -> 403 in signed mode, unused: allowed but never called -> excess privilege)."""
    allowed = set(allowed)
    return sorted(called - allowed), sorted(allowed - called)


def derive_all(app) -> dict:
    table = app_routes(app)
    orch, public = orchestrator_routes(table)
    return {"orchestrator": orch, "onboarding": onboarding_routes(table), "operator": operator_routes(table),
            "public": public}


SOURCES = {
    "orchestrator": "services/orchestrator-go/internal/client/*.go (DetectionClient methods)",
    "onboarding": "services/onboarding-py/src/integrations/revenue_recovery.py (ROUTES, CORRELATION_ROUTE)",
    "operator": f"docs/deploy/railway.md (curl lines sending ~/zbm/{OPERATOR_HEADER_FILE})",
}


ABOUT = ("Generated by services/detection-py/tests/_svcid_routes.py from the callers' code; do not edit by hand. "
         "svc_identity.ROUTE_ALLOWLIST must equal 'callers' exactly (ADR 0055; "
         "tests/test_svc_identity_route_drift.py). 'public' routes need no credential.")


def _routes_json(routes: set[Route], indent: str) -> str:
    rows = [indent + " " + json.dumps(list(r)) for r in sorted(routes)]
    return "[\n" + ",\n".join(rows) + "\n" + indent + "]" if rows else "[]"


def render(derived: dict) -> str:
    """JSON, one route per line (reviewable diffs); json.loads of it is the plain document."""
    callers = []
    for c in ("orchestrator", "onboarding", "operator"):
        callers.append(f'  {json.dumps(c)}: {{\n   "derived_from": {json.dumps(SOURCES[c])},\n'
                       f'   "routes": {_routes_json(derived[c], "   ")}\n  }}')
    return ("{\n"
            f' "about": {json.dumps(ABOUT)},\n'
            ' "audience": "detection-py",\n'
            ' "callers": {\n' + ",\n".join(callers) + "\n },\n"
            f' "public": {_routes_json(derived["public"], " ")}\n'
            "}\n")


def load_inventory(path: Path = INVENTORY) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {c: {tuple(r) for r in v["routes"]} for c, v in doc["callers"].items()} | {
        "public": {tuple(r) for r in doc["public"]}}


if __name__ == "__main__":
    import api  # noqa: E402  (needs PYTHONPATH=src:tests and ZBM_SERVICE_TOKEN, like the suite)

    text = render(derive_all(api.app))
    if sys.argv[1:] == ["--write"]:
        INVENTORY.write_text(text, encoding="utf-8")
        print(f"wrote {INVENTORY.relative_to(REPO)}")
    elif INVENTORY.read_text(encoding="utf-8") != text:
        print(f"{INVENTORY.relative_to(REPO)} is out of date; re-run with --write")
        sys.exit(1)
    else:
        print("inventory current")
