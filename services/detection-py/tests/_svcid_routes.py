"""Derive, from the callers' own code, every detection-py route each svcid caller calls (ADR 0055, Q-I7-1).

svc_identity.ROUTE_ALLOWLIST is security policy fixed in code and "derived from the call sites". This module does the
deriving, so a test can hold the allowlist to the call sites exactly, in both directions:
  - a route a caller calls that its allowlist lacks would be a 403 the moment signed mode is on (Q-I7-1);
  - a route on an allowlist that its caller no longer calls is privilege nobody uses (least privilege).

Sources (read as text, never run). Since creds-4 redesign #2 each caller has ONE choke point that alone may send to
detection-py (enforced on imports by internal/boundary and onboarding's test_http_boundary.py, and by the operator
doc check); this module derives the routes from those choke points and is a secondary check:
  orchestrator  services/orchestrator-go/internal/detectioncall/*.go (non-test): every transport call of the choke
                point's route methods
  onboarding    services/onboarding-py/src/integrations/revenue_recovery.py: ROUTES + CORRELATION_ROUTE, all POST,
                which must equal integrations/detection_call.py ROUTES
  operator      docs/deploy/railway.md devtools/det-call lines (and any curl command that sends ~/zbm/det.hdr)

Go source is read through a real lexer (go_lex: comments, strings, raw strings, runes), never a comment regex.
Fail closed: a request whose route cannot be read off as a literal (literal-only concatenations are folded), any
route-shaped string constant in orchestrator-go or revenue_recovery.py that is not a recognised call-site literal (or,
in Go, listed in NOT_DETECTION_CALLS with its reason), a call to a route detection-py does not serve, a curl option
whose effect on the method is unknown, or a runbook with no operator curl line, is an Underivable error, never a
silent empty set.

The committed inventory docs/security/service-identity-routes.json is rendered from these derivations;
orchestrator-go's own tests read it (internal/client/route_inventory_test.go, cmd/orchestrator/svcid_scan_e2e_test.go).
Re-render after a call site changes (from services/detection-py):
    PYTHONPATH=src:tests python3 tests/_svcid_routes.py --write
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import sys
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
# The choke point (ADR 0055, creds-4 redesign #2): the only package of orchestrator-go that may send HTTP
# (internal/boundary). Its route methods are the orchestrator's call sites.
GO_CLIENT_DIR = REPO / "services" / "orchestrator-go" / "internal" / "detectioncall"
GO_ROOT = REPO / "services" / "orchestrator-go"
ONBOARDING_CLIENT = REPO / "services" / "onboarding-py" / "src" / "integrations" / "revenue_recovery.py"
# onboarding's choke point: the only module that may send to detection-py (tests/test_http_boundary.py there).
ONBOARDING_CHOKE = REPO / "services" / "onboarding-py" / "src" / "integrations" / "detection_call.py"
# The audit job's one client of detection-py. Its branch (claude/rr-auditjob-1-20261224) is not merged everywhere yet:
# where the file is missing, AUDIT_AHEAD stands for its calls, read from it at 55274499 on Dec 24 2026.
AUDIT_CLIENT = REPO / "services" / "audit-py" / "src" / "net_detection.py"
AUDIT_AHEAD = frozenset({("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync"), ("POST", "/stores/measure"),
                         ("POST", "/revenue-recovery/report")})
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

_FUNC_RE = re.compile(r"^func (?:\((\w+) \*?(\w+)(?:\[[^\]]*\])?\) )?(\w+)(?:\[[^\]]*\])?\(", re.M)
# A transport helper takes the method and the path as parameters and builds the request itself (doJSON, Lane W's
# rrCall): its callers name the route, so the route is read at each call of it.
_TRANSPORT_SIG_RE = re.compile(
    r"^func \(\w+ \*DetectionClient\) (\w+)\(\s*\w+ context\.Context,\s*method,\s*path string", re.M)
_DETECT_ORDERS_RE = re.compile(r'\.detectOrders\(\s*\w+,\s*"(/[^"]*)"')
_NEWREQ_RE = re.compile(r"http\.NewRequest(?:WithContext)?\(\s*(?:\w+,\s*)?http\.Method(\w+),"
                        r"\s*\w+\.baseURL\s*\+\s*(\w+)")
_CONST_RE = re.compile(r'\bconst (\w+) = "(/[^"]*)"')
_LITERAL_RE = re.compile(r'"(/[^"\s]*)"')
_STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"\Z')
PLACEHOLDER = "{}"  # one path segment whose value is only known at run time (matches a {param} of the route)


def go_lex(src: str) -> list[tuple[str, str]]:
    """Go source as (kind, text) tokens: "comment", "str" (interpreted "..."), "raw" (`...`), "rune" ('.') or "code".

    A real lexer (the Go spec's comment, string and rune rules), never a regex over the whole text: "/*" inside a
    string is a string, and a // inside a string is not a comment. An unterminated token is Underivable."""
    out: list[tuple[str, str]] = []
    i, n, start = 0, len(src), 0

    def flush(end: int) -> None:
        if end > start:
            out.append(("code", src[start:end]))

    while i < n:
        ch = src[i]
        two = src[i:i + 2]
        if two in ("//", "/*"):
            flush(i)
            end = src.find("\n", i) if two == "//" else src.find("*/", i + 2)
            if end < 0:
                if two == "/*":
                    raise Underivable("unterminated /* comment in Go source")
                end = n
            elif two == "/*":
                end += 2
            out.append(("comment", src[i:end]))
            i = start = end
            continue
        if ch in "\"'`":
            flush(i)
            j = i + 1
            while True:
                if j >= n or (ch != "`" and src[j] == "\n"):
                    raise Underivable(f"unterminated Go {ch} literal")
                if ch != "`" and src[j] == "\\":
                    j += 2
                    continue
                if src[j] == ch:
                    break
                j += 1
            out.append(({"\"": "str", "`": "raw", "'": "rune"}[ch], src[i:j + 1]))
            i = start = j + 1
            continue
        i += 1
    flush(n)
    return out


def _strip_go_comments(src: str) -> str:
    """The source with every comment blanked (a newline kept for each one it held); strings untouched."""
    return "".join(("\n" * t.count("\n") or " ") if k == "comment" else t for k, t in go_lex(src))


def _go_string_value(kind: str, text: str) -> str:
    if kind == "raw":
        return text[1:-1].replace("\r", "")
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError) as exc:
        raise Underivable(f"cannot read Go string literal {text[:40]}") from exc


def go_string_constants(src: str) -> list[str]:
    """Every string constant in the source, with literal-only concatenations ("a" + "b" + `c`) folded into one."""
    toks = [t for t in go_lex(src) if t[0] != "comment"]
    out: list[str] = []
    i = 0
    while i < len(toks):
        kind, text = toks[i]
        if kind not in ("str", "raw"):
            i += 1
            continue
        value = _go_string_value(kind, text)
        while (i + 2 < len(toks) and toks[i + 1][0] == "code" and toks[i + 1][1].strip() == "+"
               and toks[i + 2][0] in ("str", "raw")):
            value += _go_string_value(*toks[i + 2])
            i += 2
        out.append(value)
        i += 1
    return out


def go_funcs(src: str) -> list[tuple[str, str, str]]:
    """(receiver type or "", name, body) for every top-level func or method; gofmt closes each with '}' in column 0."""
    out = []
    for m in _FUNC_RE.finditer(src):
        eol = src.find("\n", m.start())
        line = src[m.start():eol if eol >= 0 else len(src)]
        code = "".join(t for k, t in go_lex(line) if k == "code")
        if line.rstrip().endswith("}") and code.count("{") == code.count("}") > 0:
            out.append((m.group(2) or "", m.group(3), line))  # a one-line func: gofmt keeps it on one line
            continue
        end = re.compile(r"^}\s*$", re.M).search(src, m.end())
        if end is None:
            raise Underivable(f"cannot find the end of func {m.group(3)}")
        out.append((m.group(2) or "", m.group(3), src[m.start():end.end()]))
    return out


def _go_arg(text: str, i: int) -> str:
    """The Go expression starting at text[i], up to the next top-level ',' or ')' (strings and parens respected)."""
    depth, j, quote = 0, i, False
    while j < len(text):
        ch = text[j]
        if quote:
            if ch == "\\":
                j += 1
            elif ch == '"':
                quote = False
        elif ch == '"':
            quote = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        j += 1
    return text[i:j].strip()


def _split_plus(expr: str) -> list[str]:
    parts, depth, quote, cur = [], 0, False, ""
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            if ch == "\\":
                cur += ch + expr[i + 1]
                i += 2
                continue
            if ch == '"':
                quote = False
        elif ch == '"':
            quote = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "+" and depth == 0:
            parts.append(cur.strip())
            cur = ""
            i += 1
            continue
        cur += ch
        i += 1
    parts.append(cur.strip())
    return parts


def resolve_path(expr: str, body: str, fn: str, name: str) -> tuple[str, list[str]]:
    """A route expression as a concrete path (run-time operands as PLACEHOLDER, query dropped) and its literal parts.

    Accepted: "/lit"; a name bound in the method by `const name = "/lit"` or one `name := <expr>`; a concatenation whose
    first operand is a literal starting with "/" (e.g. "/fix-plans/" + planID + "?client_id=" + q). Else Underivable."""
    expr = expr.strip()
    if re.fullmatch(r"[A-Za-z_]\w*", expr):
        consts = dict(_CONST_RE.findall(body))
        if expr in consts:
            return consts[expr], [consts[expr]]
        binds = re.findall(rf"\b{expr}\s*:=\s*([^\n]+)", body)
        if len(binds) != 1:
            raise Underivable(f"{name}: DetectionClient.{fn} sends the route in {expr!r}, which is not one literal "
                              "binding in the method")
        return resolve_path(binds[0], body, fn, name)
    parts = _split_plus(expr)
    first = _STRING_RE.match(parts[0])
    if first is None or not first.group(1).startswith("/"):
        raise Underivable(f"{name}: DetectionClient.{fn} sends a route that does not start with a literal: {expr[:60]}")
    path, literals = "", []
    for part in parts:
        lit = _STRING_RE.match(part)
        if lit:
            literals.append(lit.group(1))
            path += lit.group(1)
        else:
            path += PLACEHOLDER
        if "?" in path:
            break
    return path.split("?", 1)[0], literals


def derive_go_calls(sources: dict[str, str], recognised: set[str] | None = None) -> set[Route]:
    """Every (METHOD, concrete path) a *DetectionClient method requests, from non-test Go sources {name: text}.

    Recognised call shapes: c.<transport>(ctx, http.MethodX, <route>, ...) where <transport> is any DetectionClient
    method declared (ctx context.Context, method, path string, ...) (doJSON; Lane W's rrCall) and <route> is read by
    resolve_path; c.detectOrders(ctx, "/literal", ...) (POST, checked against detectOrders' own body);
    http.NewRequestWithContext(ctx, http.MethodX, c.baseURL+name, ...) with `const name = "/literal"` in the same
    method. Any other request in a DetectionClient method is Underivable. `recognised` (if given) receives every
    route literal used at a recognised call."""
    calls: set[Route] = set()
    recognised = recognised if recognised is not None else set()
    helper_method = None
    stripped = {name: _strip_go_comments(raw) for name, raw in sorted(sources.items())}
    transports = {m.group(1) for src in stripped.values() for m in _TRANSPORT_SIG_RE.finditer(src)}
    if not transports:
        raise Underivable("no DetectionClient transport (ctx, method, path string) found")
    call_re = re.compile(r"\.(" + "|".join(sorted(transports)) + r")\(\s*\w+,\s*http\.Method(\w+),\s*")
    tokens = [f".{t}(" for t in sorted(transports)] + [".detectOrders("]
    newreq_tokens = ["http.NewRequest(", "http.NewRequestWithContext("]
    value_re = re.compile(r"\.(" + "|".join(sorted(transports | {"detectOrders"})) + r")\b(?!\()")
    for name, src in stripped.items():
        if value_re.search(src):
            raise Underivable(f"{name}: a transport is used as a method value; call it directly with a literal route")
        file_requests = sum(src.count(t) for t in tokens)
        file_found = 0
        for recv, fn, body in go_funcs(src):
            # Every func and method is read (a package-level helper that calls c.doJSON is a call site too, V1);
            # only DetectionClient methods may also build a raw http.NewRequest to c.baseURL.
            if recv == "DetectionClient" and fn in transports:
                # GO-E (round 5): the choke point builds the URL as c.requestURL(path) (a validated url.URL).
                if not re.search(r"\.baseURL\s*\+\s*path\b|\.requestURL\(\s*path\s*\)", body):
                    raise Underivable(f"{name}: transport {fn} does not build its URL from baseURL+path")
                file_requests -= sum(body.count(t) for t in tokens)
                continue  # the transport itself: takes the path as a parameter
            if recv == "DetectionClient" and fn == "detectOrders":
                if not re.search(r"\.doJSON\(\s*\w+,\s*http\.MethodPost,\s*path\b", body):
                    raise Underivable(f"{name}: detectOrders no longer posts its path through doJSON")
                helper_method = "POST"
                file_requests -= sum(body.count(t) for t in tokens)
                continue
            found = 0
            for m in call_re.finditer(body):
                path, lits = resolve_path(_go_arg(body, m.end()), body, fn, name)
                if recv == "LedgerClient":
                    # LedgerClient sends through its own base *DetectionClient pointed at the ledger service, never
                    # at detection-py: such a site must say so (l.base.doJSON) and name a /ledger/ route.
                    if not body[:m.start()].endswith(".base") or not path.startswith("/ledger/"):
                        raise Underivable(f"{name}: LedgerClient.{fn} sends {path!r} not as l.base -> /ledger/...")
                else:
                    calls.add((m.group(2).upper(), path))
                recognised.update(lits)
                found += 1
            for m in _DETECT_ORDERS_RE.finditer(body):
                calls.add(("DETECT_ORDERS", m.group(1)))
                recognised.add(m.group(1))
                found += 1
            requests = sum(body.count(t) for t in tokens)
            if recv == "DetectionClient":
                consts = dict(_CONST_RE.findall(body))
                for m in _NEWREQ_RE.finditer(body):
                    if m.group(2) not in consts:
                        raise Underivable(f"{name}: {fn} builds a request from {m.group(2)}, not a const route")
                    calls.add((m.group(1).upper(), consts[m.group(2)]))
                    recognised.add(consts[m.group(2)])
                    found += 1
                requests += sum(body.count(t) for t in newreq_tokens)
                if ".httpClient.Do(" in body and not _NEWREQ_RE.search(body):
                    raise Underivable(f"{name}: DetectionClient.{fn} sends a request this check cannot read")
            if requests != found:
                raise Underivable(f"{name}: {recv + '.' if recv else ''}{fn} makes {requests} request(s) but only "
                                  f"{found} have a readable route; write the route as a literal (or const) in the call")
            file_found += sum(body.count(t) for t in tokens)
        if file_requests != file_found:
            raise Underivable(f"{name}: {file_requests - file_found} transport call(s) outside any top-level func "
                              "this check can read")
    if any(m == "DETECT_ORDERS" for m, _ in calls):
        if helper_method is None:
            raise Underivable("detectOrders is called but its definition was not found")
        calls = {(helper_method if m == "DETECT_ORDERS" else m, p) for m, p in calls}
    return calls


def go_sources(root: Path | None = None) -> dict[str, str]:
    root = GO_CLIENT_DIR if root is None else root
    files = {p.name: p.read_text(encoding="utf-8")
             for p in sorted(root.glob("*.go")) if not p.name.endswith("_test.go")}
    if not files:
        raise Underivable(f"no Go sources under {root}")
    return files


# Route-shaped string constants in orchestrator-go's non-test code that are NOT a request to detection-py, each with
# why. Every other route-shaped constant must be a literal of a recognised call site (V4: no prefix list to slip past).
NOT_DETECTION_CALLS = {
    ("cmd/orchestrator/main.go", "/health"): "orchestrator-go's own health route (it serves it)",
    ("cmd/stripe-gateway/main.go", "/health"): "stripe-gateway's own health route (it serves it)",
    ("cmd/stripe-gateway/main.go", "/fin/v1/stripe/events"): "stripe-gateway's own webhook route (it serves it)",
    ("internal/client/ledger.go", "/ledger/events"): "LedgerClient request to ledger-rust (l.base), not detection-py",
    ("internal/client/ledger.go", "/ledger/verify"): "LedgerClient request to ledger-rust (l.base), not detection-py",
    ("internal/client/ledger.go", "/ledger/entries"): "LedgerClient request to ledger-rust (l.base), not detection-py",
    ("internal/client/ledger.go", "/ledger/head"): "LedgerClient request to ledger-rust (l.base), not detection-py",
}
_ROUTE_SHAPED_RE = re.compile(r"/[A-Za-z0-9_{.-]")


def stray_detection_literals(go_root: Path, recognised: set[str], routes: Iterable[Route] = ()) -> list[str]:
    """Route-shaped string constants (literal-only concatenations folded, comments lexed out) anywhere in
    orchestrator-go's non-test Go code that are neither a recognised call-site literal nor listed in
    NOT_DETECTION_CALLS: a request built some other way, which the derivation would miss. `routes` is unused (kept for
    callers); the guard no longer depends on which routes detection-py serves today."""
    recognised = set(recognised)
    for sub in ("detectioncall", "client"):  # the literals of every recognised call site in this tree
        client_dir = go_root / "internal" / sub
        if client_dir.is_dir() and any(_TRANSPORT_SIG_RE.search(_strip_go_comments(t))
                                       for t in go_sources(client_dir).values()):
            derive_go_calls(go_sources(client_dir), recognised)
    out = []
    for p in sorted(go_root.rglob("*.go")):
        if p.name.endswith("_test.go"):
            continue
        rel = p.relative_to(go_root).as_posix()
        for lit in go_string_constants(p.read_text(encoding="utf-8")):
            if not _ROUTE_SHAPED_RE.match(lit) or lit in recognised or (rel, lit) in NOT_DETECTION_CALLS:
                continue
            out.append(f"{rel}: {lit}")
    return out


def orchestrator_routes(app_table: dict[Route, bool]) -> tuple[set[Route], set[Route]]:
    """(authed routes, public routes) orchestrator-go calls, as detection-py route templates."""
    recognised: set[str] = set()
    calls = derive_go_calls(go_sources(), recognised)
    stray = stray_detection_literals(GO_ROOT, recognised | {p for _, p in calls}, app_table)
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
    # Since creds-4 redesign #2 the module sends nothing itself (integrations/detection_call.py does); a verb
    # called on self._client other than post is still refused here.
    verbs = set(re.findall(r"self\._client\.(\w+)\(", src))
    if not verbs <= {"post"}:
        raise Underivable(f"onboarding-py revenue_recovery.py: client verbs {sorted(verbs)}, expected only post")
    paths = {p for group in values["ROUTES"].values() for p, _field in group} | {values["CORRELATION_ROUTE"]}
    # Every route-shaped string constant in the module (f-string pieces included) must be one of those routes (V4).
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    stray = {c for c in consts if _ROUTE_SHAPED_RE.match(c)} - paths
    if stray:
        raise Underivable(f"onboarding-py revenue_recovery.py names routes outside ROUTES: {sorted(stray)}")
    return {("POST", p) for p in paths}


def onboarding_choke_routes(src: str) -> set[Route]:
    """(METHOD, route) of every function of onboarding's choke point (detection_call.ROUTES, a literal)."""
    for node in ast.parse(src).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
        if isinstance(target, ast.Name) and target.id == "ROUTES" and node.value is not None:
            return {(m, p) for m, p, _name in ast.literal_eval(node.value)}
    raise Underivable("onboarding-py detection_call.py: ROUTES not found as a literal")


def onboarding_routes(app_table: dict[Route, bool]) -> set[Route]:
    calls = derive_onboarding_calls(ONBOARDING_CLIENT.read_text(encoding="utf-8"))
    choke = onboarding_choke_routes(ONBOARDING_CHOKE.read_text(encoding="utf-8"))
    if calls != choke:
        raise Underivable(f"onboarding-py: revenue_recovery.py routes and detection_call.ROUTES differ: "
                          f"{sorted(calls ^ choke)}")
    authed, public = _split(calls, app_table, "onboarding-py")
    if public:
        raise Underivable(f"onboarding-py calls public routes {sorted(public)}: list them in the inventory")
    return authed


# --- audit-py ----------------------------------------------------------------------------------------------------


def derive_audit_calls(src: str) -> set[Route]:
    """(METHOD, path) of every ``self._ask("METHOD", "path", ...)``; a name inside an f-string path becomes ``x``. Every
    route-shaped text of the module must be such a path, and ``_ask`` the only sender."""
    calls, seen = set(), set()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_ask"):
            continue
        method, path = (node.args + [None, None])[:2]
        if isinstance(path, ast.JoinedStr):
            seen |= {p.value for p in path.values if isinstance(p, ast.Constant)}
            text = "".join(p.value if isinstance(p, ast.Constant) else "x" for p in path.values)
        else:
            text = getattr(path, "value", None)
        if not isinstance(getattr(method, "value", None), str) or not isinstance(text, str):
            raise Underivable("audit-py net_detection.py: an _ask whose method or path is no literal")
        seen.add(text)
        calls.add((method.value, text))
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    stray = {c for c in consts if _ROUTE_SHAPED_RE.match(c)} - seen
    if stray or len(re.findall(r"self\._net\.ask\(", src)) != 1 or not calls:
        raise Underivable(f"audit-py net_detection.py: calls outside _ask, or none: {sorted(stray)}")
    return calls


def audit_routes(app_table: dict[Route, bool]) -> set[Route]:
    calls = derive_audit_calls(AUDIT_CLIENT.read_text(encoding="utf-8")) if AUDIT_CLIENT.exists() else set(AUDIT_AHEAD)
    authed, public = _split(calls, app_table, "audit-py")
    if public:
        raise Underivable(f"audit-py calls public routes {sorted(public)}: list them in the inventory")
    return authed


# --- operator (runbook) ------------------------------------------------------------------------------------------


# curl options the runbook may use, by what they take and what they mean for the method. Anything else is refused.
_CURL_BOOL = set("sSfLvk") | {"--silent", "--show-error", "--fail", "--location", "--verbose", "--insecure"}
_CURL_ARG = {"-H", "--header", "-o", "--output", "-w", "--write-out", "-m", "--max-time", "--connect-timeout"}
_CURL_BODY = {"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii", "--json", "-F",
              "--form", "--form-string"}
_CURL_METHOD = {"-X", "--request"}


def _curl_method_and_path(cmd: str) -> Route:
    """(METHOD, path) of one curl command; Underivable for any option or shape this check cannot classify (E2)."""
    try:
        argv = shlex.split(cmd)
    except ValueError as exc:
        raise Underivable(f"runbook curl cannot be split: {cmd[:80]}") from exc
    if not argv or argv[0] != "curl":
        raise Underivable(f"runbook command sending {OPERATOR_HEADER_FILE} is not a plain curl: {cmd[:80]}")
    explicit, body, urls = None, False, []
    i = 1
    while i < len(argv):
        tok = argv[i]
        opt, val = tok, None
        if tok.startswith("--") and "=" in tok:
            opt, val = tok.split("=", 1)
        elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
            if set(tok[1:]) <= _CURL_BOOL:
                i += 1
                continue
            opt, val = tok[:2], tok[2:]  # attached short value: -XPOST, -d@file, -H@file
        if not tok.startswith("-"):
            urls.append(tok)
        elif opt in _CURL_BOOL or (len(opt) == 2 and opt[1] in _CURL_BOOL and val is None):
            if val is not None:
                raise Underivable(f"runbook curl option {opt} takes no value: {cmd[:80]}")
        elif opt in _CURL_ARG | _CURL_BODY | _CURL_METHOD:
            if val is None:
                i += 1
                if i >= len(argv):
                    raise Underivable(f"runbook curl option {opt} has no value: {cmd[:80]}")
                val = argv[i]
            if opt in _CURL_BODY:
                body = True
            elif opt in _CURL_METHOD:
                explicit = val.upper()
        else:
            raise Underivable(f"runbook curl option {opt} cannot be classified (method unknown): {cmd[:80]}")
        i += 1
    if len(urls) != 1:
        raise Underivable(f"runbook curl with {OPERATOR_HEADER_FILE} must name exactly one URL: {cmd[:80]}")
    url = re.fullmatch(r"https?://[^/\s'\"]+(/\S*)", urls[0])
    if url is None:
        raise Underivable(f"runbook curl with {OPERATOR_HEADER_FILE} has no URL: {cmd[:80]}")
    if explicit is not None and not re.fullmatch(r"[A-Z]+", explicit):
        raise Underivable(f"runbook curl method {explicit!r} cannot be read: {cmd[:80]}")
    return (explicit or ("POST" if body else "GET"), url.group(1))


def _markdown_commands(markdown: str) -> list[str]:
    """Inline code spans outside fenced blocks, plus every command line of every fenced block (\\-continuations
    joined, a leading "$ " prompt dropped). An unclosed fence is Underivable."""
    out, prose, block = [], [], None
    for line in markdown.splitlines(keepends=True):
        if re.match(r"[ \t]*(```|~~~)", line):  # list items indent their fences
            if block is None:
                block = []
            else:
                joined = re.sub(r"\\\n", " ", "".join(block))
                out.extend(re.sub(r"^\s*\$\s+", "", ln) for ln in joined.splitlines() if ln.strip())
                block = None
            continue
        (prose if block is None else block).append(line)
    if block is not None:
        raise Underivable("the runbook has an unclosed fenced code block")
    out.extend(re.findall(r"`([^`]+)`", "".join(prose)))
    return out


_DETCALL_RE = re.compile(r"(?<![\w/.-])(?:\./)?devtools/det-call\s+([A-Za-z]+)\s+(\"[^\"]*\"|'[^']*'|[^\s`]+)")


def derive_operator_calls(markdown: str) -> set[Route]:
    """Every devtools/det-call METHOD PATH in the runbook (creds-4 redesign #2: the operator's only way to call
    detection-py), plus any curl command (inline code or fenced block) that sends the detection header file. det-call
    reads that header file, so the runbook must still tell the operator where it is."""
    calls = set()
    for m in _DETCALL_RE.finditer(markdown):
        method, path = m.group(1), m.group(2).strip("\"'").split("?", 1)[0]
        if method not in ("GET", "POST") or not path.startswith("/"):
            raise Underivable(f"runbook det-call line cannot be read: {m.group(0)[:80]}")
        calls.add((method, path))
    if calls and OPERATOR_HEADER_FILE not in markdown:
        raise Underivable(f"the runbook uses devtools/det-call but never says where its header file "
                          f"({OPERATOR_HEADER_FILE}) is")
    for cmd in _markdown_commands(markdown):
        if OPERATOR_HEADER_FILE not in cmd or not re.search(r"\bcurl\b", cmd):
            continue
        calls.add(_curl_method_and_path(" ".join(cmd.split())))
    if not calls:
        raise Underivable(f"no operator det-call or curl line with {OPERATOR_HEADER_FILE} in the runbook")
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
            "audit_desk": audit_routes(table), "public": public}


SOURCES = {
    "orchestrator": "services/orchestrator-go/internal/detectioncall/*.go (the choke point's route methods)",
    "onboarding": "services/onboarding-py/src/integrations/revenue_recovery.py (ROUTES, CORRELATION_ROUTE) = "
                  "detection_call.py ROUTES",
    "operator": "docs/deploy/railway.md (devtools/det-call lines)",
    "audit_desk": "services/audit-py/src/net_detection.py (HttpDetection's calls of _ask)",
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
    for c in SOURCES:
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
