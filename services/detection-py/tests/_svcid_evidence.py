"""Runtime evidence for the route-drift promise (ADR 0055, creds-4 redesign, Dec 11 2026).

What each caller ACTUALLY sends, recorded through its real code, judged against svc_identity.ROUTE_ALLOWLIST both ways:

  operator    every `curl` occurrence in the runbook, whatever its markdown form, is cut out and executed by bash with
              a recording `curl` as the only program on PATH. curl's own argv gives the method and URL. A curl that
              cannot be executed, uses a curl feature that hides or rewrites the target (-K, --connect-to, variables,
              command substitution) or names no URL is a FAILURE naming file:line, never skipped.
  onboarding  the real client module runs against an httpx.MockTransport that records every request; any httpx
              request that escapes to a real transport is recorded too (and refused). Line coverage of every
              transport call site in onboarding's code (sys.monitoring, stdlib) must show each site ran; an unrun site
              is a FAILURE naming file:line and function.

coverage.py is not in detection-py's pinned requirements, so line coverage uses sys.monitoring (Python 3.12+), the
interface coverage.py itself builds on. The orchestrator half is in Go (internal/client/route_evidence_test.go).
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import urlsplit

import _svcid_routes as R

REPO = R.REPO
RUNBOOK = R.RUNBOOK
ONBOARDING_SRC = REPO / "services" / "onboarding-py" / "src"
ONBOARDING_CLIENT_REL = Path("integrations") / "revenue_recovery.py"

Route = tuple[str, str]


@dataclass(frozen=True)
class Record:
    caller: str
    method: str
    route: str  # the detection-py route template, or the raw path when it reaches no route
    where: str  # file:line of the call site that sent it


@dataclass
class Evidence:
    records: list[Record] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    executed: int = 0  # curl occurrences executed (runbook)
    sites: list[str] = field(default_factory=list)  # transport call sites found (onboarding)
    uncovered: list[str] = field(default_factory=list)


def _public(app_table: Mapping[Route, bool]) -> set[Route]:
    return {r for r, authed in app_table.items() if not authed}


def judge(records: Iterable[Record], allowed: Iterable[Route], app_table: Mapping[Route, bool]):
    """(violations, unused): records whose (METHOD, template) is neither allowed nor public; allowed routes no record
    exercised."""
    allowed = set(allowed)
    public = _public(app_table)
    viol, seen = [], set()
    for r in records:
        key = (r.method, r.route)
        seen.add(key)
        if key not in allowed and key not in public:
            viol.append(r)
    return viol, sorted(allowed - seen)


def describe(viol: Iterable[Record]) -> str:
    return "; ".join(f"{r.method} {r.route} at {r.where}" for r in viol)


def _template(method: str, path: str, app_table: Mapping[Route, bool]) -> str:
    hit = R.to_template(method, path or "/", app_table)
    return hit[1] if hit else (path.split("?", 1)[0] or "/")


def _is_detection_route(path: str, app_table: Mapping[Route, bool]) -> bool:
    path = path.split("?", 1)[0]
    return any(authed and R._template_re(t).match(path) for (_, t), authed in app_table.items())


# --- operator: execute every curl in a runbook ------------------------------------------------------------------

_CURL_AT = re.compile(r"(?<![\w/.@$-])curl(?=[ \t])")
_PLACEHOLDER = re.compile(r"<([A-Za-z][^<>\n`]{0,80})>")
# $(...) may stay (PATH holds only the recording curl, so `$(shasum ...)` runs nothing); a program named by path,
# or a process substitution, is refused before bash sees it.
_UNSAFE_SUBST = re.compile(r"\$\(\s*[~./\\]|[<>]\(|\$\(\s*(?:exec|command|builtin|eval|source|\.)\b")
_VAR = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
DETECTION_PORT = 18000  # the operator's tunnel to detection (runbook "connecting a real store", step 10)
SHIM_SEP = "\x1e"

# curl options. Value-taking options consume the next argument; options that hide or rewrite the target fail closed.
_SHORT_VALUE = set("HdoweXuAFTbcrxUEmCyYztQPDK")
_SHORT_FLAG = set("sSfLvkIGiNq0123456#gjlnpRZ")
_LONG_VALUE = {
    "header", "data", "data-raw", "data-binary", "data-urlencode", "data-ascii", "json", "form", "form-string",
    "output", "write-out", "max-time", "connect-timeout", "request", "user", "user-agent", "referer", "upload-file",
    "cookie", "cookie-jar", "range", "proxy", "proxy-user", "cert", "key", "cacert", "capath", "retry", "retry-delay",
    "retry-max-time", "max-filesize", "limit-rate", "interface", "dns-servers", "oauth2-bearer", "url-query",
    "speed-time", "speed-limit", "keepalive-time", "max-redirs", "trace", "trace-ascii", "stderr", "dump-header",
    "aws-sigv4", "cert-type", "key-type", "pass", "netrc-file", "expect100-timeout", "happy-eyeballs-timeout-ms",
    "url",
}
_LONG_FLAG = {
    "silent", "show-error", "fail", "fail-with-body", "location", "verbose", "insecure", "head", "get", "include",
    "compressed", "http1.1", "http2", "no-buffer", "globoff", "ipv4", "ipv6", "fail-early", "no-progress-meter",
    "progress-bar", "remote-name", "remote-header-name", "create-dirs", "netrc", "netrc-optional", "raw", "tr-encoding",
    "disable", "no-keepalive", "path-as-is", "show-headers",
}
_REFUSED = {"config", "next", "connect-to", "resolve", "request-target", "variable", "parallel", "unix-socket",
            "abstract-unix-socket", "proxy-header", "preproxy", "socks5", "socks5-hostname", "socks4"}
_BODY = {"data", "data-raw", "data-binary", "data-urlencode", "data-ascii", "json", "form", "form-string"}
_SHORT_BODY = set("dF")


class CurlRefused(ValueError):
    pass


def curl_requests(argv: list[str]) -> list[tuple[str, str]]:
    """(METHOD, URL) for each request this curl argv sends, as curl decides it."""
    method = None
    head = get = upload = body = False
    urls: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        i += 1
        if a == "--" or not a.startswith("-") or a == "-":
            urls.extend(argv[i:] if a == "--" else [a])
            if a == "--":
                break
            continue
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name.startswith("expand-") or name in _REFUSED:
                raise CurlRefused(f"curl --{name} hides or rewrites the request target")
            if name in _LONG_VALUE:
                if not eq:
                    if i >= len(argv):
                        raise CurlRefused(f"curl --{name} without a value")
                    val = argv[i]
                    i += 1
                if name == "request":
                    method = val
                elif name == "url":
                    urls.append(val)
                elif name == "upload-file":
                    upload = True
                elif name in _BODY:
                    body = True
                continue
            if name in _LONG_FLAG or name.startswith("no-"):
                head |= name == "head"
                get |= name == "get"
                continue
            raise CurlRefused(f"curl --{name} is an option this gate does not know")
        j = 1
        while j < len(a):
            ch = a[j]
            j += 1
            if ch in _SHORT_FLAG:
                head |= ch == "I"
                get |= ch == "G"
                continue
            if ch in _SHORT_VALUE:
                if ch == "K":
                    raise CurlRefused("curl -K reads its arguments (and the URL) from a file")
                val = a[j:]
                if not val:
                    if i >= len(argv):
                        raise CurlRefused(f"curl -{ch} without a value")
                    val = argv[i]
                    i += 1
                if ch == "X":
                    method = val
                elif ch == "T":
                    upload = True
                elif ch in _SHORT_BODY:
                    body = True
                break
            if ch == ":":
                raise CurlRefused("curl -: (next) is not supported by this gate")
            raise CurlRefused(f"curl -{ch} is an option this gate does not know")
    if not urls:
        raise CurlRefused("curl names no URL")
    if method is None:
        method = "HEAD" if head else "GET" if get else "PUT" if upload else "POST" if body else "GET"
    return [(method.upper(), u) for u in urls]


def _cut(text: str, i: int, inline: bool) -> tuple[str, bool]:
    """The shell command that starts at text[i] (`curl`): up to an unquoted control operator, redirection, comment or
    end of line (backslash-newline continues; inside an inline code span a newline is a space). (command, quote_open)"""
    out: list[str] = []
    quote = None
    j = i
    while j < len(text):
        ch = text[j]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and j + 1 < len(text):
                out.append(ch)
                j += 1
                ch = text[j]
            out.append(ch)
            j += 1
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "\\" and text[j + 1:j + 2] == "\n":
            out.append(" ")
            j += 2
            continue
        elif ch == "\n":
            if not inline:
                break
            ch = " "
        elif ch in "|;&<>)`":
            break
        elif ch == "#" and out and out[-1].isspace():
            break
        out.append(ch)
        j += 1
    return "".join(out).strip(), quote is not None


def curl_occurrences(markdown: str) -> list[tuple[int, str, bool]]:
    """(line number, command, quote_open) for every `curl ` in the text, in any markdown context."""
    found = []
    # <placeholders> become one word first (they never span lines, so line numbers hold), else `<` would cut the
    # command as a redirection.
    markdown = _PLACEHOLDER.sub(lambda p: re.sub(r"[^a-z0-9._-]+", "-", p.group(1).lower()), markdown)
    for m in _CURL_AT.finditer(markdown):
        i = m.start()
        line = markdown.count("\n", 0, i) + 1
        inline = i > 0 and markdown[i - 1] == "`"
        text = markdown
        if inline:  # an inline code span ends at the next backtick, wherever it is
            end = markdown.find("`", i)
            text = markdown[:end if end != -1 else len(markdown)]
        cmd, open_quote = _cut(text, i, inline)
        found.append((line, cmd, open_quote))
    return found


_SHIM = ("#!/bin/bash\nfor a in \"$@\"; do printf '%s\\x1f' \"$a\" >> \"$ZBM_SHIM_LOG\"; done\n"
         "printf '\\x1e' >> \"$ZBM_SHIM_LOG\"\n")


def _run(cmd: str, work: Path) -> list[list[str]]:
    """Execute one command with bash. The ONLY program on PATH is the recording curl; no profile, no rc, no globbing,
    a fixed small environment, an operator HOME under the scratch dir. Each unset $VAR is a sentinel host."""
    shim = work / "bin"
    if not shim.exists():
        shim.mkdir()
        (shim / "curl").write_text(_SHIM)
        (shim / "curl").chmod(0o700)
    log = work / "curl.log"
    log.write_text("")
    env = {"PATH": str(shim), "HOME": str(work / "home"), "ZBM_SHIM_LOG": str(log), "LC_ALL": "C"}
    for name in set(_VAR.findall(cmd)) - set(env):
        env[name] = f"var-{name.lower()}.invalid"
    subprocess.run(["/bin/bash", "--noprofile", "--norc", "-f", "-c", cmd], cwd=work, env=env,
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
    raw = log.read_text()
    return [call.split("\x1f")[:-1] for call in raw.split(SHIM_SEP)[:-1]]


def _target(url: str) -> tuple[str, int | None, str]:
    if "://" not in url:
        url = "http://" + url
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        port = -1
    return (u.hostname or ""), port, (u.path or "/") + (("?" + u.query) if u.query else "")


def _bound_for_detection(host: str, port: int | None, path: str, app_table) -> bool:
    if port == DETECTION_PORT or "detection" in host:
        return True
    # A detection route reached through a variable the runbook sets elsewhere counts as a detection call.
    return host.startswith("var-") and _is_detection_route(path, app_table)


def runbook_evidence(markdown: str, name: str, app_table: Mapping[Route, bool], strict: bool = True) -> Evidence:
    """Execute every curl in `markdown`; records are the operator's detection calls. strict=False keeps only records
    (other docs: a curl the gate cannot run there is not the operator's call site, but a detection call is)."""
    ev = Evidence()
    with tempfile.TemporaryDirectory(prefix="zbm-curl-") as tmp:
        work = Path(tmp)
        (work / "home").mkdir()
        for line, cmd, open_quote in curl_occurrences(markdown):
            where = f"{name}:{line}"
            ev.executed += 1
            if open_quote:
                ev.failures.append(f"{where}: unterminated quote in `{cmd[:80]}`")
                continue
            if _UNSAFE_SUBST.search(cmd):
                ev.failures.append(f"{where}: a substitution that runs a program by path or a process substitution "
                                   f"in a curl line: `{cmd[:80]}`")
                continue
            calls = _run(cmd, work)
            if not calls:
                ev.failures.append(f"{where}: bash did not run curl: `{cmd[:80]}`")
                continue
            for argv in calls:
                try:
                    reqs = curl_requests(argv)
                except CurlRefused as exc:
                    ev.failures.append(f"{where}: {exc}")
                    continue
                for method, url in reqs:
                    host, port, path = _target(url)
                    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", host) or port == -1:
                        ev.failures.append(f"{where}: curl URL {url[:60]!r} names no host this gate can judge")
                        continue
                    if _bound_for_detection(host, port, path, app_table):
                        ev.records.append(Record("operator", method, _template(method, path, app_table), where))
        for line, args in detcall_occurrences(markdown):
            where = f"{name}:{line}"
            ev.executed += 1
            reqs = _run_detcall(args, work)
            if not reqs:
                ev.failures.append(f"{where}: devtools/det-call sent nothing: {' '.join(args)[:80]}")
            for method, url in reqs:
                host, port, path = _target(url)
                if _bound_for_detection(host, port, path, app_table):
                    ev.records.append(Record("operator", method, _template(method, path, app_table), where))
    if not strict:
        ev.failures = []
    return ev


# --- operator: devtools/det-call, executed for real under the recording curl (creds-4 redesign #2) ---------------

DETCALL = REPO / "devtools" / "det-call"
_DETCALL_AT = re.compile(r"(?<![\w/.-])(?:\./)?devtools/det-call(?=\s)")


def detcall_occurrences(markdown: str) -> list[tuple[int, list[str]]]:
    """Every devtools/det-call invocation (inline code spans joined across their line wrap, fenced lines), as
    (line, argv after the program)."""
    out = []
    for m in _DETCALL_AT.finditer(markdown):
        line = markdown.count("\n", 0, m.start()) + 1
        before = markdown[:m.start()]
        inline = before.count("`") % 2 == 1
        rest = markdown[m.end():]
        end = rest.find("`") if inline else rest.find("\n")
        text = " ".join(rest[:end if end != -1 else len(rest)].split())
        try:
            out.append((line, shlex.split(text)))
        except ValueError:
            out.append((line, ["<unterminated quote>"]))
    return out


def _run_detcall(args: list[str], work: Path) -> list[tuple[str, str]]:
    """Run devtools/det-call for real (it runs /usr/bin/curl -q with a scrubbed environment since round 5) against a
    local recorder posing as detection-py through DET_CALL_BASE; the (METHOD, URL) requests the recorder received."""
    import http.server
    import threading

    seen: list[tuple[str, str]] = []

    class Recorder(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            seen.append((self.command, f"http://127.0.0.1:{DETECTION_PORT}{self.path}"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
        do_GET = do_POST = _answer

        def log_message(self, *a):
            pass

    # The operator's files, as the runbook tells the operator to create them (fake values); $HOME expanded as a shell
    # would. A file the command names that the runbook never describes is created empty-JSON too.
    home = work / "home"
    (home / "zbm").mkdir(parents=True, exist_ok=True)
    (home / "zbm" / "det.hdr").write_text("Authorization: Bearer fake-evidence-token\n")
    args = [a.replace("$HOME", str(home)).replace("~/", str(home) + "/") for a in args]
    for a in args:
        f = Path(a.lstrip("@"))
        if str(f).startswith(str(home)) and not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("X-Evidence: fake\n" if f.suffix == ".hdr" else "{}")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(work / "home"), "LC_ALL": "C",
           "DET_CALL_BASE": f"http://127.0.0.1:{srv.server_address[1]}"}
    try:
        subprocess.run([sys.executable, "-I", str(DETCALL), *args], cwd=work, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=20, check=False)
    finally:
        srv.shutdown()
        srv.server_close()
    return seen


# --- onboarding: the real client under a recording transport, with line coverage ------------------------------

_HTTP_MODULES = {"httpx", "requests", "urllib.request", "http.client", "aiohttp", "urllib3"}
_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "send", "stream", "urlopen"}
_CLIENT_CTORS = {"Client", "AsyncClient", "Session", "PoolManager", "HTTPConnection", "HTTPSConnection",
                 "ClientSession"}


@dataclass(frozen=True)
class Site:
    line: int
    end_line: int
    func: str
    desc: str


def py_transport_sites(src: str) -> list[Site]:
    """Every call in `src` that can send an HTTP request: an HTTP library function (httpx.post, urlopen, ...), a verb
    on an object built from an HTTP client constructor (self._client.post), or a call to a function of this module
    that contains one (self._post) - to a fixpoint."""
    tree = ast.parse(src)
    mods: set[str] = set()
    funcs: set[str] = set()
    ctors: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in _HTTP_MODULES or a.name.split(".")[0] in {"httpx", "requests", "aiohttp", "urllib3"}:
                    mods.add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom) and node.module in _HTTP_MODULES:
            for a in node.names:
                if a.name in _VERBS:
                    funcs.add(a.asname or a.name)
                elif a.name in _CLIENT_CTORS:
                    ctors.add(a.asname or a.name)
    clients: set[str] = set()

    def is_ctor(v: ast.AST) -> bool:
        if not isinstance(v, ast.Call):
            return False
        if isinstance(v.func, ast.Name):
            return v.func.id in ctors
        return isinstance(v.func, ast.Attribute) and v.func.attr in _CLIENT_CTORS and ast.unparse(v.func.value) in mods

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and is_ctor(node.value):
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                clients.add(ast.unparse(t))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if is_ctor(item.context_expr) and item.optional_vars is not None:
                    clients.add(ast.unparse(item.optional_vars))

    owners: list[tuple[ast.AST, str]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owners.append((child, prefix + child.name))
                walk(child, prefix + child.name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(tree, "")

    def direct(call: ast.Call) -> str | None:
        f = call.func
        if isinstance(f, ast.Name) and f.id in funcs:
            return f.id
        if isinstance(f, ast.Attribute) and f.attr in _VERBS:
            recv = ast.unparse(f.value)
            if recv in mods or recv in clients:
                return f"{recv}.{f.attr}"
        return None

    def own_calls(fn: ast.AST) -> list[ast.Call]:
        out = []
        stack = list(ast.iter_child_nodes(fn))
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(n, ast.Call):
                out.append(n)
            stack.extend(ast.iter_child_nodes(n))
        return out

    owner_calls = [(qual, own_calls(fn)) for fn, qual in owners]
    module_calls = [n for n in own_calls(tree)]
    helpers: set[str] = set()
    changed = True
    while changed:
        changed = False
        for qual, calls in owner_calls:
            short = qual.rsplit(".", 1)[-1]
            if short in helpers:
                continue
            if any(direct(c) or _helper_call(c, helpers) for c in calls):
                helpers.add(short)
                changed = True
    sites = []
    for qual, calls in owner_calls + [("<module>", module_calls)]:
        for c in calls:
            desc = direct(c) or _helper_call(c, helpers)
            if desc:
                sites.append(Site(c.lineno, c.end_lineno or c.lineno, qual, desc))
    return sorted(set(sites), key=lambda s: (s.line, s.func, s.desc))


def _helper_call(call: ast.Call, helpers: set[str]) -> str | None:
    f = call.func
    if isinstance(f, ast.Name) and f.id in helpers:
        return f.id
    if isinstance(f, ast.Attribute) and f.attr in helpers:
        return ast.unparse(f)
    return None


class LineRecorder:
    """Lines executed in the given files, via sys.monitoring (stdlib). Use as a context manager."""

    def __init__(self, files: Iterable[Path]):
        self.files = {str(Path(f).resolve()) for f in files}
        self.lines: dict[str, set[int]] = {f: set() for f in self.files}
        self.tool = None

    def _line(self, code, line):
        f = code.co_filename
        if f in self.lines:
            self.lines[f].add(line)
        return sys.monitoring.DISABLE

    def __enter__(self):
        mon = sys.monitoring
        for tool in (mon.COVERAGE_ID, 3, 4):
            try:
                mon.use_tool_id(tool, "zbm-route-evidence")
            except ValueError:
                continue
            self.tool = tool
            break
        if self.tool is None:
            raise RuntimeError("no free sys.monitoring tool id for the coverage gate")
        mon.register_callback(self.tool, mon.events.LINE, self._line)
        mon.set_events(self.tool, mon.events.LINE)
        mon.restart_events()
        return self

    def __exit__(self, *exc):
        mon = sys.monitoring
        mon.set_events(self.tool, 0)
        mon.register_callback(self.tool, mon.events.LINE, None)
        mon.free_tool_id(self.tool)
        mon.restart_events()
        return False


# Transport functions in onboarding that send to OTHER services, never detection-py. Keyed by (file, function); any
# other transport site in onboarding's code must run under the recording, or the gate fails.
NOT_DETECTION = {
    ("ledger.py", "HttpLedgerClient.record_event"): "ledger-rust (onboarding's ledger writes)",
    ("ledger.py", "HttpLedgerClient.entries"): "ledger-rust (onboarding's ledger reads)",
    ("ledger.py", "HttpLedgerClient._get_list"): "ledger-rust (onboarding's ledger reads)",
    ("integrations/compliance38.py", "HttpComplianceDepartment.rule"): "compliance-py (rule lookups)",
    ("integrations/compliance38.py", "_exchange"): "compliance-py (its one transport)",
}


def _onboarding_sites(src_root: Path) -> dict[Path, list[Site]]:
    out = {}
    for p in sorted(src_root.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        sites = py_transport_sites(p.read_text(encoding="utf-8"))
        if sites:
            out[p] = sites
    return out


def _not_detection(rel: str, func: str) -> bool:
    return (rel, func) in NOT_DETECTION


def onboarding_evidence(app_table: Mapping[Route, bool], src_root: Path = ONBOARDING_SRC) -> Evidence:
    import httpx

    ev = Evidence()
    client_path = (src_root / ONBOARDING_CLIENT_REL).resolve()
    sites = _onboarding_sites(src_root)
    seen: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path.startswith("/agents/"):
            return httpx.Response(200, json={"findings": [{"finding_id": "f-1", "agent": "x"}]})
        return httpx.Response(200, json={})

    real_handle = httpx.HTTPTransport.handle_request

    def escaped(self, request):  # a client that built its own transport: recorded, and never sent
        seen.append((request.method, request.url.path))
        raise httpx.ConnectError("route-evidence gate: real network refused", request=request)

    name = f"_zbm_onb_rr_{abs(hash(str(client_path)))}"
    spec = importlib.util.spec_from_file_location(name, client_path)
    mod = importlib.util.module_from_spec(spec)
    httpx.HTTPTransport.handle_request = escaped
    # The client imports its choke point (integrations.detection_call, creds-4 redesign #2) from src_root: load that
    # tree's copy, never a cached one, and restore whatever was imported before.
    saved = {k: sys.modules.pop(k) for k in list(sys.modules) if k == "integrations" or k.startswith("integrations.")}
    sys.path.insert(0, str(src_root))
    try:
        with LineRecorder(sites) as rec:
            spec.loader.exec_module(mod)
            client = mod.HttpRevenueRecoveryClient("http://detection.invalid", "fake-token",
                                                   transport=httpx.MockTransport(answer))
            client.detect({kind: [{"id": f"{kind}-1"}] for kind in mod.ROUTES})
            client.overlaps([{"finding_id": "f-1"}])
            # Every other public method of the client, found by introspection, with one placeholder per parameter.
            for attr, fn in inspect.getmembers(client, inspect.ismethod):
                if attr.startswith("_") or attr in ("detect", "overlaps"):
                    continue
                params = [p for p in inspect.signature(fn).parameters.values()
                          if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
                try:
                    fn(*({"client_id": "acme"} for _ in params))
                except Exception:  # noqa: BLE001 - only which request was sent matters here
                    pass
    finally:
        httpx.HTTPTransport.handle_request = real_handle
        sys.modules.pop(name, None)
        sys.path.remove(str(src_root))
        for k in [k for k in sys.modules if k == "integrations" or k.startswith("integrations.")]:
            sys.modules.pop(k)
        sys.modules.update(saved)
    rel_client = str(ONBOARDING_CLIENT_REL)
    for method, path in seen:
        ev.records.append(Record("onboarding", method, _template(method, path, app_table), rel_client))
    for p, ss in sites.items():
        rel = str(p.relative_to(src_root))
        ran = rec.lines.get(str(p.resolve()), set())
        for s in ss:
            label = f"{rel}:{s.line} {s.func}: {s.desc}"
            ev.sites.append(label)
            if _not_detection(rel, s.func):
                continue
            if not any(n in ran for n in range(s.line, s.end_line + 1)):
                ev.uncovered.append(label)
    return ev
