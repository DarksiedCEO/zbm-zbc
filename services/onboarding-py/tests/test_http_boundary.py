"""onboarding-py's HTTP import boundary (ADR 0055, creds-4 redesign #2): one module owns detection-py HTTP.

A LINT (defence in depth), not the guarantee: a static reading of Python cannot prove no code reaches the network
(round 4: getattr(os, "system"), inspect.getclosurevars, logging.handlers.HTTPHandler). The guarantee is
detection-py's verifier allowlist per caller identity. What follows is what the lint checks.

By construction, not by observation: src/integrations/detection_call.py is the only module that may send HTTP to
detection-py. It holds its httpx client inside a closure and exposes one typed function per route of onboarding's
entry in docs/security/service-identity-routes.json (TestChokeSurface). Every other module is judged on what it
imports and names, never on what ran, so an error path, an alias of the client or a function nobody called
(red-team P1, P2, X3, V4) cannot hide a request:

  - imports come from a positive list (ALLOWED_IMPORTS); any other library (httpx, requests, urllib.request,
    http.client, socket, ssl, aiohttp, subprocess, ctypes, importlib ...) is refused, star imports too;
  - a name or attribute that is an HTTP/process library (``httpx``, ``requests``, ``socket`` ...) is refused even
    without an import (``rr.httpx.post``, a bare ``httpx.post`` that relies on another module's import);
  - dynamic import and reflection primitives (``__import__``, ``eval``, ``exec``, ``compile``, ``importlib``,
    ``sys.modules``, ``globals()``, a ``getattr`` whose name is not a string literal, and the dunder attributes that
    reach a closure, a frame or a module: ``__closure__``, ``__globals__``, ``__self__``, ``__func__`` ...);
  - ``os.system``/``os.popen``/``os.exec*``/``os.spawn*``; a call of an HTTP verb attribute (``.post``, ``.put``,
    ``.request``, ``.stream``, ``.send``, ``.urlopen``...); reading ``._client`` off anything but ``self``.
Exceptions are listed by module with their reason (EXEMPT). No environment variable skips any of this.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
from pathlib import Path

import pytest

ONB = Path(__file__).resolve().parents[1]
SRC = ONB / "src"
REPO = ONB.parents[1]
INVENTORY = REPO / "docs" / "security" / "service-identity-routes.json"
CHOKE = "integrations/detection_call.py"

ALLOWED_IMPORTS = {
    "__future__", "abc", "base64", "binascii", "bisect", "collections", "contextlib", "contextvars", "copy",
    "dataclasses", "datetime", "decimal", "enum", "fcntl", "fractions", "functools", "hashlib", "heapq", "hmac",
    "inspect", "itertools", "json", "logging", "math", "numbers", "operator", "os", "pydantic", "random", "re",
    "secrets", "signal", "stat", "statistics", "string", "struct", "sys", "textwrap", "threading", "time", "typing",
    "unicodedata", "urllib.parse", "uuid", "warnings", "zoneinfo",
}

# module (relative to src) -> (kind, extra imports it may use, reason)
EXEMPT = {
    CHOKE: ("choke", {"httpx"}, "the choke point: one typed function per onboarding route of the inventory"),
    "ledger.py": ("outbound", {"httpx"}, "ledger-rust client (another service; never detection-py)"),
    "integrations/compliance38.py": ("outbound", {"httpx"}, "compliance service client (never detection-py)"),
    "api.py": ("server", {"asyncio", "fastapi", "fastapi.exceptions", "fastapi.responses"}, "serves the API"),
    "serve.py": ("server", {"uvicorn", "uvicorn.protocols.http.h11_impl"}, "runs the uvicorn server"),
    "graceful_close.py": ("server", {"asyncio"}, "closes server connections gracefully (uvicorn protocol)"),
    "service.py": ("dynamic", {"importlib", "pkgutil"},
                   "loads the intelligence modules by name; every import_module argument must start 'intelligences.'"),
    "intelligences/__init__.py": ("dynamic", {"importlib"},
                                  "loads the intelligence modules by name; argument must start 'intelligences.'"),
}
# Modules whose reflection (a getattr with a computed name) is reviewed: the name is never data from a request.
REFLECTION_REVIEWED = {
    "graceful_close.py": "proxies uvicorn protocol attributes by name",
    "statelog.py": "walks pydantic/dataclass fields by their declared names",
    "api.py": "exposes the service's own public methods by name",
    "onboarding_schema/__init__.py": "reads a model's own declared fields by name",
}

FORBIDDEN_NAMES = {"httpx", "requests", "urllib3", "aiohttp", "socket", "ssl", "subprocess", "ctypes", "importlib",
                   "__import__", "__builtins__", "builtins", "pkgutil", "runpy", "urlopen", "http", "pycurl",
                   "websockets", "websocket", "asyncio", "multiprocessing", "pty", "telnetlib", "ftplib", "smtplib"}
DANGEROUS_DUNDERS = {"__closure__", "__globals__", "__code__", "__self__", "__func__", "__builtins__", "__import__",
                     "__subclasses__", "__bases__", "__mro__", "__loader__", "__spec__", "__getattribute__",
                     "__reduce__", "__reduce_ex__", "__wrapped__", "cell_contents", "f_globals", "f_locals", "f_back",
                     "f_builtins", "gi_frame", "cr_frame", "ag_frame", "tb_frame", "__class__"}
REFLECTION_CALLS = {"eval", "exec", "compile", "globals", "vars", "locals", "__import__", "breakpoint"}
# put/send/head/delete/get are left out: queues, stores and dicts use those names. A client to call them on still
# needs a forbidden import, name or ._client, which the other rules refuse.
HTTP_VERBS = {"post", "patch", "request", "stream", "urlopen", "options", "build_request", "send_request"}
OS_PROCESS = {"system", "popen", "startfile", "fork", "forkpty", "posix_spawn", "posix_spawnp", "kill"} | {
    f"exec{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")} | {
    f"spawn{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}


def _modules(src: Path) -> dict[str, ast.Module]:
    out = {}
    for p in sorted(src.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(src).as_posix()
        out[rel] = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
    return out


def _local_tops(src: Path) -> set[str]:
    return {p.stem for p in src.glob("*.py")} | {p.name for p in src.iterdir() if p.is_dir() and
                                                  (p / "__init__.py").exists()}


def _allowed_import(name: str, extra: set[str], local: set[str]) -> bool:
    top = name.split(".")[0]
    if top in local:
        return True
    return name in ALLOWED_IMPORTS or name in extra or (top in ALLOWED_IMPORTS and top != "urllib")


def check_tree(src: Path) -> list[str]:
    """Every boundary problem in the onboarding source tree at src, as 'module:line: what'."""
    probs: list[str] = []
    local = _local_tops(src)
    for rel, tree in _modules(src).items():
        kind, extra, _why = EXEMPT.get(rel, ("default", set(), ""))
        if kind in ("choke", "outbound"):
            continue  # the choke point is pinned by TestChokeSurface; outbound exceptions are recorded in ADR 0055
        os_aliases, sys_aliases = {"os"}, {"sys"}

        def bad(node: ast.AST, what: str, rel: str = rel) -> None:
            probs.append(f"{rel}:{getattr(node, 'lineno', 0)}: {what}")

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if not _allowed_import(a.name, extra, local):
                        bad(node, f"imports {a.name} (only {CHOKE} may send to detection-py)")
                    if a.name == "os":
                        os_aliases.add(a.asname or "os")
                    if a.name == "sys":
                        sys_aliases.add(a.asname or "sys")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level == 0 and not _allowed_import(mod, extra, local):
                    bad(node, f"imports from {mod} (only {CHOKE} may send to detection-py)")
                for a in node.names:
                    if a.name == "*":
                        bad(node, f"star import from {mod or '.'}")
                    local_mod = node.level > 0 or mod.split(".")[0] in local
                    if (a.name in FORBIDDEN_NAMES and not local_mod) or a.name in OS_PROCESS or (
                            mod == "sys" and a.name == "modules"):
                        bad(node, f"imports the name {a.name} from {mod or '.'}")
            elif isinstance(node, ast.Name):
                if node.id in FORBIDDEN_NAMES and node.id not in extra:
                    bad(node, f"names {node.id}")
            elif isinstance(node, ast.Attribute):
                if node.attr in FORBIDDEN_NAMES and node.attr not in extra:
                    bad(node, f"reaches the attribute {node.attr}")
                if node.attr in DANGEROUS_DUNDERS:
                    bad(node, f"reaches {node.attr} (a closure, frame, class or module behind a value)")
                if node.attr == "_client" and not (isinstance(node.value, ast.Name) and node.value.id == "self"):
                    bad(node, "reads ._client off another object")
                base = node.value
                if isinstance(base, ast.Name) and base.id in os_aliases and node.attr in OS_PROCESS:
                    bad(node, f"os.{node.attr} starts a process")
                if (isinstance(base, ast.Name) and base.id in sys_aliases and node.attr == "modules"
                        and kind != "dynamic"):
                    bad(node, "sys.modules reaches any imported module")
            elif isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in REFLECTION_CALLS and not (
                        fn.id == "vars" and rel in REFLECTION_REVIEWED):
                    bad(node, f"calls {fn.id}()")
                if isinstance(fn, ast.Name) and fn.id in ("getattr", "setattr", "hasattr", "delattr"):
                    name = node.args[1] if len(node.args) > 1 else None
                    if isinstance(name, ast.Constant) and isinstance(name.value, str):
                        if name.value in DANGEROUS_DUNDERS or name.value in FORBIDDEN_NAMES or name.value == "_client":
                            bad(node, f"{fn.id}(..., {name.value!r})")
                    elif rel not in REFLECTION_REVIEWED:
                        bad(node, f"{fn.id} with a computed name (reflection outside the reviewed modules)")
                if isinstance(fn, ast.Attribute) and fn.attr in HTTP_VERBS and kind != "server":
                    bad(node, f"calls .{fn.attr}(...) (an HTTP verb; only {CHOKE} sends)")
                if isinstance(fn, ast.Attribute) and fn.attr == "import_module":
                    arg = node.args[0] if node.args else None
                    ok = (kind == "dynamic" and isinstance(arg, ast.JoinedStr) and arg.values and
                          isinstance(arg.values[0], ast.Constant) and
                          str(arg.values[0].value).startswith("intelligences."))
                    if not ok:
                        bad(node, "import_module with an argument that is not f'intelligences.<name>'")
    return sorted(probs)


ROUTE_SHAPED = re.compile(r"/?(agents|correlation|revenue-recovery|stores|fixtures|ledger)/")


def vocabulary_problems(src: Path, choke_routes: set[str]) -> list[str]:
    """revenue_recovery.py (the detection-facing module) may name no detection route the choke point lacks."""
    probs = []
    rel = "integrations/revenue_recovery.py"
    tree = ast.parse((src / rel).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and ROUTE_SHAPED.match(node.value):
            route = node.value if node.value.startswith("/") else "/" + node.value
            if route not in choke_routes:
                probs.append(f"{rel}:{node.lineno}: names {node.value!r}, which has no function in {CHOKE}")
    return probs


def _inventory_onboarding() -> set[tuple[str, str]]:
    doc = json.loads(INVENTORY.read_text(encoding="utf-8"))
    return {tuple(r) for r in doc["callers"]["onboarding"]["routes"]}


def route_function_name(method: str, path: str) -> str:
    return method.lower() + "_" + re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_")


def choke_problems(src: Path) -> list[str]:
    """The choke module: ROUTES is a literal equal to the inventory; httpx only inside DetectionCall.__init__; the
    class has __slots__ = the route function names and no other method; nothing else at module level sends."""
    probs: list[str] = []
    path = src / CHOKE
    if not path.exists():
        return [f"{CHOKE} is missing"]
    tree = ast.parse(path.read_text(encoding="utf-8"))
    routes = None
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(tgt, ast.Name) and tgt.id == "ROUTES":
                routes = ast.literal_eval(node.value)
    if routes is None:
        return [f"{CHOKE}: ROUTES is not a literal"]
    want = _inventory_onboarding()
    got = {(m, p) for m, p, _n in routes}
    if got != want:
        probs.append(f"{CHOKE}: ROUTES {sorted(got ^ want)} differ from the inventory's onboarding entry")
    for m, p, n in routes:
        if n != route_function_name(m, p):
            probs.append(f"{CHOKE}: {m} {p} is named {n}, want {route_function_name(m, p)}")
        if m != "POST":
            probs.append(f"{CHOKE}: {m} {p}: the choke point sends POST only (extend it, and this rule, first)")
    allowed_top = {"ROUTES", "DetectionUnreachable", "DetectionReply", "_bind", "_make_choke"}
    for node in tree.body:
        name = getattr(node, "name", None)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and name not in allowed_top:
            probs.append(f"{CHOKE}:{node.lineno}: {name} is not on the choke point's fixed surface")
        if isinstance(node, ast.FunctionDef) and name == "_bind":
            if "httpx" in ast.unparse(node) or len(node.body) != 2:
                probs.append(f"{CHOKE}: _bind must only close over send and the route")
    # PY-D (round 5): the class is built at import from frozen values; the module-level names it is built from are
    # never read again. Exactly: FROZEN_ROUTES = MappingProxyType(...) and DetectionCall = _make_choke(FROZEN_ROUTES,
    # httpx.Client, httpx.HTTPError, DetectionReply, DetectionUnreachable, _bind).
    assigns = {t.id: n for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign))
               for t in ([n.target] if isinstance(n, ast.AnnAssign) else n.targets) if isinstance(t, ast.Name)}
    frozen = assigns.get("FROZEN_ROUTES")
    if frozen is None or not (isinstance(frozen.value, ast.Call) and ast.unparse(frozen.value.func) ==
                              "MappingProxyType"):
        probs.append(f"{CHOKE}: FROZEN_ROUTES must be a MappingProxyType built at import")
    made = assigns.get("DetectionCall")
    want_made = ("_make_choke(FROZEN_ROUTES, httpx.Client, httpx.HTTPError, DetectionReply, DetectionUnreachable, "
                 "_bind)")
    if made is None or ast.unparse(made.value) != want_made:
        probs.append(f"{CHOKE}: DetectionCall must be {want_made}")
    make = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_make_choke"), None)
    cls = None if make is None else next((n for n in ast.walk(make) if isinstance(n, ast.ClassDef)), None)
    if cls is None or cls.name != "DetectionCall":
        probs.append(f"{CHOKE}: _make_choke must define DetectionCall")
    else:
        methods = [b.name for b in cls.body if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if methods != ["__init__"]:
            probs.append(f"{CHOKE}: DetectionCall defines {methods}; only __init__ (route functions are slots)")
        if not any(isinstance(b, ast.Assign) and
                   any(isinstance(t, ast.Name) and t.id == "__slots__" for t in b.targets) for b in cls.body):
            probs.append(f"{CHOKE}: DetectionCall needs __slots__ (no attribute but the route functions)")
        posts = sum(1 for n in ast.walk(cls) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and
                    n.func.attr == "post")
        if posts != 1:
            probs.append(f"{CHOKE}: DetectionCall must hold exactly one client.post call ({posts})")
        # Inside the factory, no module global is read but the factory's own parameters and builtins.
        params = {a.arg for a in make.args.args}
        local = params | {n.id for n in ast.walk(make) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {
            a.arg for n in ast.walk(make) if isinstance(n, (ast.FunctionDef, ast.Lambda)) for a in n.args.args} | {
            "DetectionCall", "tuple", "type", "object", "Any", "Optional", "str", "float", "dict"} | {
            n.name for n in ast.walk(make) if isinstance(n, (ast.FunctionDef, ast.ExceptHandler)) and n.name}
        for n in ast.walk(make):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in local:
                probs.append(f"{CHOKE}:{n.lineno}: _make_choke reads the module global {n.id} (freeze it as a "
                             "parameter)")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "httpx":
            if node.attr not in ("Client", "HTTPError"):
                probs.append(f"{CHOKE}:{node.lineno}: httpx.{node.attr} (only Client and HTTPError)")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in HTTP_VERBS - {
                "post"}:
            probs.append(f"{CHOKE}:{node.lineno}: .{node.func.attr}(...) in the choke point (POST only)")
    uses = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "httpx")
    imports = sum(1 for n in tree.body if isinstance(n, ast.Import) and any(a.name == "httpx" for a in n.names))
    if uses != 2 or imports != 1:
        probs.append(f"{CHOKE}: httpx must be imported once and used only in the DetectionCall = _make_choke(...) "
                     f"line ({uses} use(s), {imports} import(s))")
    return probs


# --- the rules on the real tree ------------------------------------------------------------------------------------


def test_onboarding_http_boundary():
    probs = check_tree(SRC)
    assert probs == [], "onboarding HTTP boundary (ADR 0055): only " + CHOKE + " may send to detection-py:\n  " + \
        "\n  ".join(probs)


def test_choke_surface_equals_the_inventory():
    probs = choke_problems(SRC)
    assert probs == [], "\n  ".join(probs)


def test_revenue_recovery_names_only_routes_the_choke_point_has():
    routes = {p for _m, p in _inventory_onboarding()}
    assert vocabulary_problems(SRC, routes) == []


def test_exemptions_exist_and_have_reasons():
    for rel, (_kind, _extra, why) in EXEMPT.items():
        assert (SRC / rel).exists() and why, rel
    for rel, why in REFLECTION_REVIEWED.items():
        assert (SRC / rel).exists() and why, rel


# --- C7: every red-team shape, planted, is named -------------------------------------------------------------------

ANCHOR = "    def overlaps(self, findings: list[dict]) -> dict[str, list[dict]]:\n"
PLANTS = {
    # rt-counterfeit round 3, verbatim (plant3.py)
    "P1": ('    def detect_or_recheck(self, body: dict) -> Any:\n'
           '        return self._post("/agents/discount-misuse/detect", body).get("findings") or '
           'self._client.post("revenue-recovery/recheck", json=body).json()\n\n'),
    "P2": ('    def detect_or_recheck(self, body: dict) -> Any:\n'
           '        try:\n            return self._post("/agents/discount-misuse/detect", body)\n'
           '        except RevenueRecoveryError:\n            c = self._client\n'
           '            return c.post("revenue-recovery/recheck", json=body).json()\n\n'),
    "X3": ('    def recheck(self, body: dict) -> Any:\n'
           '        return httpx.post(str(self._client.base_url) + "/" + "revenue-recovery/recheck", '
           'json=body).json()\n\n'),
    # round 1 (old_plant.py V4): a new route through the module's own helper
    "V4": ('    def recheck(self, body: dict) -> Any:\n'
           '        return self._post("/revenue-recovery/recheck", body)\n\n'),
    # shapes aimed at the boundary itself
    "import-httpx": ("    def r(self, b):\n        import httpx as h\n"
                     "        return h.Client().post('http://d/x', json=b)\n\n"),
    "requests": "    def r(self, b):\n        import requests\n        return requests.post('http://d/x', json=b)\n\n",
    "urllib": ("    def r(self, b):\n        from urllib.request import urlopen\n"
               "        return urlopen('http://d/revenue-recovery/recheck')\n\n"),
    "http-client": "    def r(self, b):\n        import http.client as hc\n        return hc.HTTPConnection('d')\n\n",
    "socket": "    def r(self, b):\n        import socket\n        return socket.create_connection(('d', 8000))\n\n",
    "subprocess-curl": ("    def r(self, b):\n        import subprocess\n"
                        "        return subprocess.run(['curl', '-X', 'POST', 'http://d/x'])\n\n"),
    "os-system": "    def r(self, b):\n        import os as o\n        return o.system('curl -X POST http://d/x')\n\n",
    "dunder-import": "    def r(self, b):\n        return __import__('ht' + 'tpx').post('http://d/x')\n\n",
    "importlib": ("    def r(self, b):\n        import importlib as il\n"
                  "        return il.import_module('ht' + 'tpx').post('http://d/x')\n\n"),
    "sys-modules": ("    def r(self, b):\n        import sys\n"
                    "        return sys.modules['ledger'].httpx.post('http://d/x')\n\n"),
    "via-exempt-module": "    def r(self, b):\n        import ledger\n        return ledger.httpx.post('http://d/x')\n\n",
    "exempt-client-attr": ("    def r(self, b, led):\n        c = led._client\n"
                           "        return c.post('/revenue-recovery/recheck', json=b)\n\n"),
    "closure": ("    def r(self, b):\n        fn = self._client.post_correlation_overlaps\n"
                "        return fn.__closure__[0].cell_contents('/revenue-recovery/recheck', b)\n\n"),
    "getattr-computed": "    def r(self, b, n):\n        return getattr(self._client, n)(b)\n\n",
    "getattr-dunder": "    def r(self, b, f):\n        return getattr(f, '__globals__')['httpx']\n\n",
    "eval": "    def r(self, b):\n        return eval('__imp' + 'ort__(\"httpx\")')\n\n",
    "star-import": None,  # module-level, below
    "asyncio-stream": ("    def r(self, b):\n        import asyncio\n"
                       "        return asyncio.open_connection('d', 8000)\n\n"),
}


@pytest.mark.parametrize("name", sorted(PLANTS))
def test_every_planted_variant_is_named(tmp_path, name):
    src = tmp_path / "src"
    shutil.copytree(SRC, src, ignore=shutil.ignore_patterns("__pycache__"))
    rr = src / "integrations" / "revenue_recovery.py"
    text = rr.read_text(encoding="utf-8")
    if name == "star-import":
        text = "from ledger import *  # planted\n" + text
    else:
        assert text.count(ANCHOR) == 1
        text = text.replace(ANCHOR, PLANTS[name] + ANCHOR)
    rr.write_text(text, encoding="utf-8")
    probs = check_tree(src) + vocabulary_problems(src, {p for _m, p in _inventory_onboarding()})
    named = [p for p in probs if p.startswith("integrations/revenue_recovery.py:")]
    assert named, f"planted {name} was NOT named by the onboarding boundary: {probs}"
    print(f"BOUNDARY_CAUGHT {name}: {named[0]}")


def test_a_new_module_with_its_own_client_is_named(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(SRC, src, ignore=shutil.ignore_patterns("__pycache__"))
    (src / "integrations" / "sneaky.py").write_text("import httpx\n\ndef go():\n    httpx.post('http://d/x')\n")
    assert any(p.startswith("integrations/sneaky.py:") for p in check_tree(src))


CHOKE_PLANTS = {
    "extra-route": lambda s: s.replace('ROUTES: tuple[tuple[str, str, str], ...] = (\n',
                                       'ROUTES: tuple[tuple[str, str, str], ...] = (\n    ("POST", '
                                       '"/revenue-recovery/recheck", "post_revenue_recovery_recheck"),\n'),
    "generic-send-method": lambda s: s.replace("        def __init__(self, base_url",
                                               "        def send(self, path, body):\n            return None\n\n"
                                               "        def __init__(self, base_url"),
    "reads-module-routes": lambda s: s.replace("    paths = tuple(", "    _r = ROUTES\n    paths = tuple("),
    "module-level-client": lambda s: s + "\n\ndef leak(u):\n    return httpx.Client().post(u)\n",
    "wrong-verb": lambda s: s.replace("client.post(", "client.request('POST', "),
}


@pytest.mark.parametrize("name", sorted(CHOKE_PLANTS))
def test_every_choke_plant_is_named(tmp_path, name):
    src = tmp_path / "src"
    shutil.copytree(SRC, src, ignore=shutil.ignore_patterns("__pycache__"))
    p = src / CHOKE
    before = p.read_text(encoding="utf-8")
    after = CHOKE_PLANTS[name](before)
    assert after != before, f"plant {name} did not apply"
    p.write_text(after, encoding="utf-8")
    assert choke_problems(src), f"choke plant {name} was NOT named"
