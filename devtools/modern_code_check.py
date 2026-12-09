#!/usr/bin/env python3
"""2026 code harness (Lane G): block outdated, deprecated or unsafe-by-modern-standards code and dependencies.

Standard library only. Python is read with ``ast`` (import aliases resolved, so ``from datetime import datetime as D;
D.utcnow()`` is found); Go and ``go.mod`` are read line by line (no Go parser in the standard library); TOML with
``tomllib``. Every rule states, in ``RULES``, the security or correctness reason it exists.

Modes
  check --base REV   ratchet. Fails (exit 1) on
                     * an error-class finding on a line changed since REV (``git diff REV`` against the working tree,
                       plus untracked files) — new code must be clean, also when it touches an old line; only an
                       allowlist entry carrying ``approved_by`` (a named, signed exception) covers a changed line;
                     * an error-class finding anywhere that the allowlist does not cover (debt that is not recorded);
                     * with ``--strict-allowlist``: an allowlist entry that covers more than exists now (debt was paid:
                       shrink the file with ``report --write-allowlist``), and an entry added since REV without
                       ``approved_by`` (the allowlist may only grow with a named approval).
                     Warning-class findings (M13, M14) are printed for changed lines only and never fail.
  report             the debt list: every finding, with counts per rule and per service. ``--write-allowlist``
                     regenerates devtools/modern_code_allowlist.json from the current error-class findings, keeping
                     the reason and approval of entries that still match.

Output: a failure is printed as ``HYGIENE <rule> <path>:<line>: <detail>`` (the form devtools/ci_annotate.py turns into
a check-run annotation); a warning as ``MODERN-WARN <rule> <path>:<line>: <detail>``. Exit 0 clean, 1 violations,
2 usage or environment error (unresolvable base, missing or malformed allowlist): it fails closed.

Relation to devtools/hygiene_check.py: its rules L1-L5 are test hygiene (wall clock, ports, test counts, shared
files, CI order); none of them is repeated here, and no rule here is repeated there. The acceptance bar's banned
constructs (eval, exec, pickle.loads, shell=True) had no automated check before this file: they are M9-M11 here,
and the allowlist with ``approved_by`` is the "signed allowlist" the bar names.

What this cannot see (stated, not fixed): calls through an object whose type is not resolvable statically
(``session = requests.Session(); session.get(url)``, ``rng = random.Random(); rng.choice(...)``) are not checked for
M4/M8; a call that passes ``**kwargs`` is assumed to carry its timeout; M4 decides "security value" by the name the
value is bound to; Go rules are line patterns; known-vulnerability lookups (pip-audit, cargo audit, npm audit) need
the network and run in CI's audit-* jobs, not here; release dates (M41) are known offline only for packages recorded
in a ``uv.lock`` (its ``upload-time``), so pins elsewhere are counted as "date unknown" in ``report``.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_REPO = Path(__file__).resolve().parents[1]
ALLOWLIST_REL = "devtools/modern_code_allowlist.json"
SNIPPET_MAX = 240
GIT_TIMEOUT_S = 120

ERROR = "error"
WARN = "warn"
INFO = "info"


@dataclass(frozen=True)
class Rule:
    """One rule: its id, its class (error fails, warn and info never do) and the reason it exists."""

    rule_id: str
    severity: str
    why: str


RULES: dict[str, Rule] = {r.rule_id: r for r in (
    Rule("M0-parse", ERROR, "A Python file that does not parse cannot be checked; failing closed keeps an unreadable "
         "file from hiding any other finding."),
    Rule("M1-naive-utc", ERROR, "datetime.utcnow()/utcfromtimestamp() return NAIVE datetimes that every other API "
         "treats as local time, so a UTC instant is silently shifted by the host's offset (expiry, replay windows, "
         "ledger timestamps); deprecated since Python 3.12. Use datetime.now(UTC) / fromtimestamp(ts, UTC)."),
    Rule("M2-get-event-loop", ERROR, "asyncio.get_event_loop() outside a running loop warns on 3.12/3.13 and raises "
         "RuntimeError on 3.14 when no loop is set; it can also hand back a loop no one runs. Use asyncio.run() or, "
         "inside a coroutine, asyncio.get_running_loop()."),
    Rule("M3-removed-module", ERROR, "The module no longer exists on the locked interpreters (distutils, imp, "
         "asyncore, asynchat, smtpd: removed in 3.12; PEP 594's cgi, crypt, telnetlib, pipes and others and lib2to3: "
         "removed in 3.13; pkg_resources: removed in setuptools 82): the import fails at run time, and the code it "
         "guards has had no security fixes since."),
    Rule("M4-insecure-random", ERROR, "The random module is a Mersenne Twister: its output is predictable from 624 "
         "observed values, so a token, id, nonce, salt or secret drawn from it can be guessed. Use secrets "
         "(token_urlsafe, token_hex, choice, randbelow) or uuid.uuid4()."),
    Rule("M5-weak-hash", ERROR, "MD5 and SHA-1 have practical collisions; used for a signature, integrity check, "
         "password or token they can be forged. Use SHA-256 or better, or pass usedforsecurity=False to state the "
         "use is not a security one (also required on FIPS builds)."),
    Rule("M6-unsafe-yaml", ERROR, "yaml.load with the default/Full/Unsafe loader constructs arbitrary Python objects "
         "from the document (remote code execution on untrusted YAML; FullLoader had CVE-2020-1747 and "
         "CVE-2020-14343). Use yaml.safe_load or Loader=yaml.SafeLoader."),
    Rule("M7-tls-unverified", ERROR, "Turning off certificate or host-name verification (verify=False, "
         "ssl._create_unverified_context, CERT_NONE, check_hostname=False) lets anyone on the path read and change "
         "the traffic, credentials included."),
    Rule("M8-no-timeout", ERROR, "A network call without an explicit deadline can hang forever (requests, urlopen, "
         "socket.create_connection, http.client default to no timeout), tying up workers until the service stops "
         "answering; httpx's implicit 5 s is a library default, not a budget the caller chose. timeout=None is the "
         "same as none."),
    Rule("M9-shell", ERROR, "Running a command through a shell (shell=True, os.system, os.popen, subprocess."
         "getoutput, asyncio.create_subprocess_shell) turns any data in the command line into shell syntax: command "
         "injection. Pass an argument list. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M10-eval-exec", ERROR, "eval()/exec() run their argument as code: any reachable data becomes code "
         "execution. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M11-pickle", ERROR, "Unpickling (pickle/_pickle/cPickle/dill load, loads, Unpickler) executes code chosen "
         "by whoever wrote the bytes. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M12-mktemp", ERROR, "tempfile.mktemp() returns a name without creating the file; another process can create "
         "it first (symlink race, CWE-377). Use mkstemp(), NamedTemporaryFile() or mkdtemp()."),
    Rule("M13-typing-alias", WARN, "typing.List/Dict/Tuple/Set/FrozenSet/Type/Deque/DefaultDict are deprecated "
         "aliases since 3.9 (PEP 585) and Optional/Union are superseded by X | None (PEP 604, 3.10). Not a security "
         "issue: a warning on new code only."),
    Rule("M14-float-money", WARN, "Binary floats cannot represent most decimal amounts (0.1 + 0.2 != 0.3), so money "
         "computed in float drifts by cents and does not reconcile with the ledger. Use Decimal or integer cents. "
         "A warning: the name is a heuristic."),
    Rule("M20-go-version", ERROR, "A go.mod `go` directive below 1.22 keeps the pre-1.22 for-loop semantics (one "
         "variable shared by every iteration: closures and goroutines see the last value) and targets toolchains "
         "past Go's security-support window."),
    Rule("M21-go-ioutil", ERROR, "io/ioutil is deprecated since Go 1.16 (its functions forward to io and os); new code "
         "on it is code written against a frozen API that staticcheck (SA1019) already flags."),
    Rule("M22-go-math-rand", ERROR, "math/rand (and math/rand/v2) is not a cryptographic generator: a token, key, "
         "nonce or id drawn from it can be predicted. Use crypto/rand."),
    Rule("M30-rust-edition", ERROR, "A crate below edition 2021 (or with no edition, which means 2015) builds with "
         "obsolete language rules (2018 module paths, pre-2021 closure captures and panic macros). Edition 2021 is "
         "reported as info only: 2024 is current, 2021 is supported."),
    Rule("M40-dep-pin", ERROR, "A dependency that is not pinned to one exact version (==, or a git commit) installs "
         "whatever the index serves on that day: an unreviewed release, a yanked one, or a hijacked one; builds stop "
         "being reproducible and the audit jobs audit something else than what runs."),
    Rule("M41-release-floor", ERROR, "A pinned release older than the configured floor has missed every fix since; "
         "checked only where the release date is known offline (uv.lock upload-time)."),
)}

PY_REMOVED = {
    "distutils": "removed in Python 3.12 (PEP 632); use setuptools / sysconfig / shutil",
    "imp": "removed in Python 3.12; use importlib",
    "asyncore": "removed in Python 3.12; use asyncio",
    "asynchat": "removed in Python 3.12; use asyncio",
    "smtpd": "removed in Python 3.12; use aiosmtpd",
    "pkg_resources": "removed in setuptools 82; use importlib.metadata / importlib.resources",
    "lib2to3": "removed in Python 3.13",
}
for _m in ("aifc", "audioop", "cgi", "cgitb", "chunk", "crypt", "imghdr", "mailcap", "msilib", "nis", "nntplib",
           "ossaudiodev", "pipes", "sndhdr", "spwd", "sunau", "telnetlib", "uu", "xdrlib"):
    PY_REMOVED[_m] = "removed in Python 3.13 (PEP 594)"

RANDOM_FUNCS = {"random", "randint", "randrange", "choice", "choices", "sample", "shuffle", "getrandbits",
                "randbytes", "uniform"}
SECURITY_WORDS = {"token", "tokens", "secret", "secrets", "nonce", "salt", "password", "passwd", "pwd", "otp",
                  "csrf", "key", "keys", "apikey", "session", "sid", "id", "ids", "uuid", "guid", "idempotency",
                  "signature", "sig", "pin", "iv", "challenge", "verifier", "credential", "credentials", "auth"}
WEAK_HASHES = {"md5", "sha1", "md4", "md5-sha1"}
YAML_UNSAFE_FUNCS = {"yaml.unsafe_load", "yaml.unsafe_load_all", "yaml.full_load", "yaml.full_load_all"}
YAML_SAFE_LOADERS = {"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"}
HTTP_VERBS = ("get", "post", "put", "patch", "delete", "head", "options", "request")
# qualified name -> index of the positional timeout argument (None: keyword only)
TIMEOUT_CALLS: dict[str, int | None] = {f"requests.{v}": None for v in HTTP_VERBS}
TIMEOUT_CALLS.update({f"httpx.{v}": None for v in HTTP_VERBS + ("stream",)})
TIMEOUT_CALLS.update({"httpx.Client": None, "httpx.AsyncClient": None, "urllib.request.urlopen": 2,
                      "socket.create_connection": 1, "http.client.HTTPConnection": 2,
                      "http.client.HTTPSConnection": None})
# verify=False is a TLS switch on these modules' calls, or on a client/session method of these names (an object
# whose type is not resolvable); on any other call (``h.contact(email, verify=False)``) it is a domain flag.
HTTP_CLIENT_MODULES = {"requests", "httpx", "aiohttp", "urllib3"}
HTTP_CLIENT_METHODS = set(HTTP_VERBS) | {"stream", "send", "Client", "AsyncClient", "Session", "ClientSession",
                                         "TCPConnector", "PoolManager", "HTTPSConnectionPool"}
SUBPROCESS_FUNCS = {"run", "call", "check_call", "check_output", "Popen"}
ALWAYS_SHELL = {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput",
                "asyncio.create_subprocess_shell"}
PICKLE_MODULES = ("pickle", "_pickle", "cPickle", "dill")
PICKLE_FUNCS = {f"{m}.{f}" for m in PICKLE_MODULES for f in ("load", "loads", "Unpickler")}
TYPING_LEGACY = {"List", "Dict", "Tuple", "Set", "FrozenSet", "Type", "Deque", "DefaultDict", "Optional", "Union"}
MONEY_WORDS = {"amount", "amounts", "price", "prices", "total", "totals", "cents", "dollars"}


@dataclass(frozen=True)
class Finding:
    """One rule hit: the line it starts on and the last line of the construct (a call may span lines)."""

    rule: str
    path: str
    line: int
    end_line: int
    snippet: str
    detail: str

    @property
    def severity(self) -> str:
        """error, warn or info, from the rule (M30 at edition 2021 and M41 'unknown' are emitted as info)."""
        if self.detail.startswith("info: "):
            return INFO
        return RULES[self.rule].severity

    def key(self) -> tuple[str, str, str]:
        """What an allowlist entry matches: rule, path and the stripped text of the first line."""
        return (self.rule, self.path, self.snippet)

    def render(self) -> str:
        """The printed form (failures in the HYGIENE form devtools/ci_annotate.py annotates)."""
        tag = "HYGIENE" if self.severity == ERROR else ("MODERN-WARN" if self.severity == WARN else "MODERN-INFO")
        return f"{tag} {self.rule} {self.path}:{self.line}: {self.detail}"


def snippet_of(lines: list[str], lineno: int) -> str:
    """The stripped text of a 1-based line, cut to SNIPPET_MAX characters (stable allowlist key)."""
    if 1 <= lineno <= len(lines):
        return lines[lineno - 1].strip()[:SNIPPET_MAX]
    return ""


def name_tokens(name: str) -> set[str]:
    """Lower-case words of an identifier: snake_case and camelCase split (``apiKey`` -> {"api", "key", "apikey"})."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    words = [w.lower() for w in re.split(r"[_\W]+", spaced) if w]
    out = set(words)
    out.update(a + b for a, b in zip(words, words[1:]))
    return out


# ================================================================================================== Python (ast)

class _PyVisitor(ast.NodeVisitor):
    """Walks one module, resolving import aliases to dotted names, and collects findings."""

    def __init__(self, path: str, lines: list[str], tree: ast.Module) -> None:
        self.path = path
        self.lines = lines
        self.found: list[Finding] = []
        self.aliases: dict[str, str] = {}
        self.parents: dict[ast.AST, ast.AST] = {}
        self.async_depth = 0
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        self.aliases[a.asname] = a.name
                    else:
                        top = a.name.split(".")[0]
                        self.aliases.setdefault(top, top)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                for a in node.names:
                    self.aliases[a.asname or a.name] = f"{node.module}.{a.name}"

    # ------------------------------------------------------------------------------------------------ helpers
    def add(self, rule: str, node: ast.AST, detail: str) -> None:
        """Record a finding at ``node``."""
        line = getattr(node, "lineno", 1)
        end = getattr(node, "end_lineno", None) or line
        self.found.append(Finding(rule, self.path, line, end, snippet_of(self.lines, line), detail))

    def qual(self, node: ast.AST) -> str | None:
        """Dotted name of a Name/Attribute chain through the import aliases, or None (``D.utcnow`` with ``from
        datetime import datetime as D`` -> ``datetime.datetime.utcnow``). A bare name that is not imported resolves
        to ``builtins.<name>``."""
        parts: list[str] = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return None
        head = self.aliases.get(node.id, f"builtins.{node.id}")
        return ".".join([head, *reversed(parts)])

    # ------------------------------------------------------------------------------------------------ visits
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Track being inside a coroutine (M2 allows get_event_loop() there)."""
        self.async_depth += 1
        self.generic_visit(node)
        self.async_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """A plain def inside a coroutine is not itself run on the loop."""
        saved, self.async_depth = self.async_depth, 0
        self.generic_visit(node)
        self.async_depth = saved

    def visit_Import(self, node: ast.Import) -> None:
        """M3 on ``import x``."""
        for a in node.names:
            top = a.name.split(".")[0]
            if top in PY_REMOVED:
                self.add("M3-removed-module", node, f"import {a.name}: {PY_REMOVED[top]}")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """M3 on ``from x import y``; M13 on ``from typing import List``."""
        if node.level == 0 and node.module:
            top = node.module.split(".")[0]
            if top in PY_REMOVED:
                self.add("M3-removed-module", node, f"from {node.module} import ...: {PY_REMOVED[top]}")
            if node.module == "typing":
                legacy = sorted(a.name for a in node.names if a.name in TYPING_LEGACY)
                if legacy:
                    self.add("M13-typing-alias", node, f"from typing import {', '.join(legacy)}: use builtin "
                             "generics / collections.abc / X | None")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """M7 on references to ssl's unverified context / CERT_NONE; M13 on ``typing.List``."""
        q = self.qual(node)
        if q in ("ssl._create_unverified_context", "ssl.CERT_NONE", "ssl.VerifyMode.CERT_NONE"):
            self.add("M7-tls-unverified", node, f"{q} disables certificate verification")
        elif q and q.startswith("typing.") and q.split(".", 1)[1] in TYPING_LEGACY:
            self.add("M13-typing-alias", node, f"{q}: use builtin generics / collections.abc / X | None")
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        """M7 ``ctx.check_hostname = False``; M14 a float literal bound to a money name."""
        for t in node.targets:
            if isinstance(t, ast.Attribute) and t.attr == "check_hostname" and _is_const(node.value, False):
                self.add("M7-tls-unverified", node, "check_hostname = False disables host-name verification")
        if _is_float_lit(node.value):
            for t in node.targets:
                n = _target_name(t)
                if n and name_tokens(n) & MONEY_WORDS:
                    self.add("M14-float-money", node, f"{n} = float literal: use Decimal or integer cents")
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """M14 ``price: float``."""
        n = _target_name(node.target)
        if n and name_tokens(n) & MONEY_WORDS and isinstance(node.annotation, ast.Name) \
                and node.annotation.id == "float":
            self.add("M14-float-money", node, f"{n}: float: use Decimal or integer cents")
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        """M14 a money parameter annotated ``float``."""
        if name_tokens(node.arg) & MONEY_WORDS and isinstance(node.annotation, ast.Name) \
                and node.annotation.id == "float":
            self.add("M14-float-money", node, f"parameter {node.arg}: float: use Decimal or integer cents")
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        """M14 arithmetic mixing a money name and a float literal."""
        sides = (node.left, node.right)
        if any(_is_float_lit(s) for s in sides):
            for s in sides:
                n = _target_name(s)
                if n and name_tokens(n) & MONEY_WORDS:
                    self.add("M14-float-money", node, f"float arithmetic on {n}: use Decimal or integer cents")
                    break
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Every call-shaped rule."""
        q = self.qual(node.func)
        if q:
            for check in (self._time_and_loop, self._random, self._hash, self._yaml, self._tls, self._timeout,
                          self._shell, self._eval_pickle_tmp, self._float_money_call):
                check(node, q)
        self.generic_visit(node)

    # ------------------------------------------------------------------------------------------------ call rules
    def _time_and_loop(self, node: ast.Call, q: str) -> None:
        if q in ("datetime.datetime.utcnow", "datetime.datetime.utcfromtimestamp"):
            self.add("M1-naive-utc", node, f"{q.rsplit('.', 1)[1]}() returns a naive datetime: use "
                     "datetime.now(UTC) / fromtimestamp(ts, UTC)")
        elif q == "asyncio.get_event_loop" and self.async_depth == 0:
            self.add("M2-get-event-loop", node, "asyncio.get_event_loop() outside a coroutine: use asyncio.run() "
                     "or get_running_loop()")

    def _random(self, node: ast.Call, q: str) -> None:
        mod, _, func = q.rpartition(".")
        if mod != "random" or func not in RANDOM_FUNCS:
            return
        name = self._bound_name(node)
        if name and name_tokens(name) & SECURITY_WORDS:
            self.add("M4-insecure-random", node, f"random.{func}() feeds {name!r}: use secrets / uuid4")

    def _bound_name(self, node: ast.AST) -> str | None:
        """The name the value of ``node`` ends up in: an assignment target, a keyword argument, a dict key, or the
        enclosing function's name for a ``return``. Walks up through expressions only."""
        cur = node
        while True:
            parent = self.parents.get(cur)
            if parent is None:
                return None
            if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
                names = [n for n in (_target_name(t) for t in targets) if n]
                return names[0] if names else None
            if isinstance(parent, ast.keyword):
                return parent.arg
            if isinstance(parent, ast.Dict):
                for k, v in zip(parent.keys, parent.values):
                    if v is cur and isinstance(k, ast.Constant) and isinstance(k.value, str):
                        return k.value
                return None
            if isinstance(parent, ast.Return):
                fn = self.parents.get(parent)
                while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn = self.parents.get(fn)
                return fn.name if fn is not None else None
            if isinstance(parent, ast.stmt):
                return None
            cur = parent

    def _hash(self, node: ast.Call, q: str) -> None:
        algo = None
        if q in ("hashlib.md5", "hashlib.sha1"):
            algo = q.split(".")[1]
        elif q == "hashlib.new" and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str) and node.args[0].value.lower() in WEAK_HASHES:
            algo = node.args[0].value.lower()
        if algo is None:
            return
        if any(k.arg == "usedforsecurity" and _is_const(k.value, False) for k in node.keywords):
            return
        self.add("M5-weak-hash", node, f"{algo} without usedforsecurity=False: use sha256+ or state the non-security "
                 "use")

    def _yaml(self, node: ast.Call, q: str) -> None:
        if q in YAML_UNSAFE_FUNCS:
            self.add("M6-unsafe-yaml", node, f"{q}() constructs arbitrary objects: use yaml.safe_load")
            return
        if q not in ("yaml.load", "yaml.load_all"):
            return
        loader = next((k.value for k in node.keywords if k.arg == "Loader"), None)
        if loader is None and len(node.args) >= 2:
            loader = node.args[1]
        lq = self.qual(loader) if loader is not None else None
        if lq is None or lq.rsplit(".", 1)[-1] not in YAML_SAFE_LOADERS:
            self.add("M6-unsafe-yaml", node, f"{q}() without a safe Loader: use yaml.safe_load / "
                     "Loader=yaml.SafeLoader")

    def _tls(self, node: ast.Call, q: str) -> None:
        mod = q.split(".", 1)[0]
        method = q.rsplit(".", 1)[-1]
        http_call = mod in HTTP_CLIENT_MODULES or method in HTTP_CLIENT_METHODS
        for k in node.keywords:
            if k.arg in ("verify", "verify_ssl") and _is_const(k.value, False) and http_call:
                self.add("M7-tls-unverified", node, f"{k.arg}=False disables certificate verification")
            elif k.arg == "ssl" and _is_const(k.value, False) and q.startswith("aiohttp."):
                self.add("M7-tls-unverified", node, "ssl=False disables certificate verification")

    def _timeout(self, node: ast.Call, q: str) -> None:
        if q not in TIMEOUT_CALLS:
            return
        if any(k.arg is None for k in node.keywords):
            return                                  # **kwargs: cannot tell; stated in the module docstring
        kw = next((k for k in node.keywords if k.arg == "timeout"), None)
        pos = TIMEOUT_CALLS[q]
        if kw is not None:
            if _is_const(kw.value, None):
                self.add("M8-no-timeout", node, f"{q}(timeout=None): no deadline")
            return
        if pos is not None and len(node.args) > pos and not isinstance(node.args[pos], ast.Starred):
            if _is_const(node.args[pos], None):
                self.add("M8-no-timeout", node, f"{q}(..., None): no deadline")
            return
        if pos is not None and any(isinstance(a, ast.Starred) for a in node.args):
            return
        self.add("M8-no-timeout", node, f"{q}() without an explicit timeout")

    def _shell(self, node: ast.Call, q: str) -> None:
        if q in ALWAYS_SHELL:
            self.add("M9-shell", node, f"{q}() runs its command through a shell: pass an argument list")
            return
        mod, _, func = q.rpartition(".")
        if mod != "subprocess" or func not in SUBPROCESS_FUNCS:
            return
        shell = next((k.value for k in node.keywords if k.arg == "shell"), None)
        if shell is not None and not _is_const(shell, False):
            self.add("M9-shell", node, f"subprocess.{func}(shell=...) runs through a shell: pass an argument list")

    def _eval_pickle_tmp(self, node: ast.Call, q: str) -> None:
        if q in ("builtins.eval", "builtins.exec"):
            self.add("M10-eval-exec", node, f"{q.split('.')[1]}() executes its argument as code")
        elif q in PICKLE_FUNCS:
            self.add("M11-pickle", node, f"{q}() executes code chosen by whoever wrote the bytes")
        elif q == "tempfile.mktemp":
            self.add("M12-mktemp", node, "tempfile.mktemp() races: use mkstemp() / NamedTemporaryFile()")

    def _float_money_call(self, node: ast.Call, q: str) -> None:
        if q != "builtins.float" or len(node.args) != 1:
            return
        n = _target_name(node.args[0])
        if n and name_tokens(n) & MONEY_WORDS:
            self.add("M14-float-money", node, f"float({n}): use Decimal or integer cents")


def _is_const(node: ast.AST | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value is value


def _is_float_lit(node: ast.AST) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        node = node.operand
    return isinstance(node, ast.Constant) and type(node.value) is float


def _target_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return node.slice.value
    return None


def check_python(path: str, text: str) -> list[Finding]:
    """All Python findings for one file's text."""
    lines = text.splitlines()
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as e:
        line = e.lineno or 1
        return [Finding("M0-parse", path, line, line, snippet_of(lines, line), f"does not parse: {e.msg}")]
    v = _PyVisitor(path, lines, tree)
    v.visit(tree)
    return v.found


# ================================================================================================== Go

GO_IMPORT_LINE = re.compile(r'^\s*(?:import\s+)?(?:(\w+|\.|_)\s+)?"([^"]+)"\s*(?://.*)?$')
GO_VERSION = re.compile(r"^go\s+(\d+)\.(\d+)(?:\.(\d+))?\s*(?://.*)?$")


def _go_imports(lines: list[str]) -> list[tuple[int, str | None, str]]:
    """(line, alias, path) of every import in a Go file (single and grouped forms)."""
    out: list[tuple[int, str | None, str]] = []
    in_block = False
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        if not in_block and re.match(r"^import\s*\($", s):
            in_block = True
            continue
        if in_block and s.startswith(")"):
            in_block = False
            continue
        if in_block or s.startswith("import "):
            m = GO_IMPORT_LINE.match(s)
            if m:
                out.append((i, m.group(1), m.group(2)))
        elif s.startswith(("func ", "type ", "var ", "const ")):
            break
    return out


def check_go(path: str, text: str) -> list[Finding]:
    """M21 and M22 for one .go file."""
    lines = text.splitlines()
    found: list[Finding] = []
    rand_names: set[str] = set()
    for i, alias, imp in _go_imports(lines):
        if imp == "io/ioutil":
            found.append(Finding("M21-go-ioutil", path, i, i, snippet_of(lines, i),
                                 "io/ioutil is deprecated since Go 1.16: use io and os"))
        elif imp in ("math/rand", "math/rand/v2") and alias not in ("_",):
            rand_names.add(alias or "rand")
    for name in rand_names:
        call = re.compile(rf"(?<![\w.]){re.escape(name)}\.\w+\(")
        for i, raw in enumerate(lines, 1):
            code = raw.split("//", 1)[0]
            if not call.search(code):
                continue
            idents = set()
            for ident in re.findall(r"[A-Za-z_]\w*", code):
                idents |= name_tokens(ident)
            if idents & SECURITY_WORDS:
                found.append(Finding("M22-go-math-rand", path, i, i, snippet_of(lines, i),
                                     "math/rand value used for a security-looking name: use crypto/rand"))
    return found


def check_go_mod(path: str, text: str) -> list[Finding]:
    """M20: the go directive must be 1.22 or newer (and present)."""
    lines = text.splitlines()
    for i, raw in enumerate(lines, 1):
        m = GO_VERSION.match(raw.strip())
        if m:
            if (int(m.group(1)), int(m.group(2))) < (1, 22):
                return [Finding("M20-go-version", path, i, i, snippet_of(lines, i),
                                f"go {m.group(1)}.{m.group(2)} < 1.22")]
            return []
    return [Finding("M20-go-version", path, 1, 1, snippet_of(lines, 1), "no `go` directive (means go 1.16)")]


# ================================================================================================== Rust

def check_cargo_toml(path: str, text: str) -> list[Finding]:
    """M30: edition >= 2021 fails below, 2021 is info, 2024 is clean. A workspace-only manifest is skipped."""
    lines = text.splitlines()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return [Finding("M30-rust-edition", path, 1, 1, snippet_of(lines, 1), f"Cargo.toml does not parse: {e}")]
    pkg = data.get("package")
    if not isinstance(pkg, dict):
        return []
    edition = pkg.get("edition")
    if isinstance(edition, dict) and edition.get("workspace") is True:
        ws = data.get("workspace", {}).get("package", {})
        edition = ws.get("edition") if isinstance(ws, dict) else None
    line = next((i for i, raw in enumerate(lines, 1) if raw.strip().startswith("edition")), 1)
    if edition is None:
        return [Finding("M30-rust-edition", path, line, line, snippet_of(lines, line), "no edition (means 2015)")]
    year = int(edition) if str(edition).isdigit() else 0
    if year < 2021:
        return [Finding("M30-rust-edition", path, line, line, snippet_of(lines, line), f"edition {edition} < 2021")]
    if year < 2024:
        return [Finding("M30-rust-edition", path, line, line, snippet_of(lines, line),
                        f"info: edition {edition} is supported; 2024 is current")]
    return []


# ================================================================================================== dependencies

PEP508_NAME = re.compile(r"^\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(\[[^\]]*\])?\s*(.*)$")
EXACT_SPEC = re.compile(r"^===?\s*([A-Za-z0-9][A-Za-z0-9._+!-]*)$")
GIT_COMMIT_URL = re.compile(r"^@\s*git\+\S+@[0-9a-f]{40}(?:#\S*)?$")
NEVER_MARKER = re.compile(r"""^sys_platform\s*==\s*['"]never['"]$""")


@dataclass(frozen=True)
class Pin:
    """An exactly pinned registry package: where it is pinned and to what."""

    name: str
    version: str
    path: str
    line: int


def canonical(name: str) -> str:
    """PEP 503 normalised project name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def classify_requirement(req: str, git_pinned: set[str] | None = None) -> tuple[str | None, str | None, str]:
    """(name, exact version or None, problem or "") for one PEP 508 requirement string. ``git_pinned`` names
    packages whose source is a git commit elsewhere (pyproject ``[tool.uv.sources]``)."""
    body, _, marker = req.partition(";")
    m = PEP508_NAME.match(body)
    if not m:
        return None, None, f"unreadable requirement {req.strip()!r}"
    name, spec = m.group(1), m.group(3).strip()
    if spec.startswith("@"):
        if GIT_COMMIT_URL.match(spec):
            return name, None, ""
        return name, None, f"{name}: a URL/path requirement not pinned to a 40-hex git commit"
    if not spec:
        if git_pinned and canonical(name) in git_pinned:
            return name, None, ""
        return name, None, f"{name}: no version pin"
    if spec.startswith("(") and spec.endswith(")"):
        spec = spec[1:-1].strip()
    exact = EXACT_SPEC.match(spec)
    if exact and "*" not in spec:
        return name, exact.group(1), ""
    return name, None, f"{name}{spec}: not an exact == pin"


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """requirements.txt lines with ``\\`` continuations joined and comments removed, with their first line."""
    out: list[tuple[int, str]] = []
    buf, start = "", 0
    for i, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"(^|\s)#.*$", "", raw).rstrip()
        if not buf:
            start = i
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        if buf.strip():
            out.append((start, buf.strip()))
        buf = ""
    if buf.strip():
        out.append((start, buf.strip()))
    return out


def check_requirements(path: str, text: str) -> tuple[list[Finding], list[Pin]]:
    """M40 for a requirements*.txt; also returns its exact pins (for M41)."""
    lines = text.splitlines()
    found: list[Finding] = []
    pins: list[Pin] = []
    for ln, logical in _logical_lines(text):
        if logical.startswith(("-e ", "--editable")):
            found.append(Finding("M40-dep-pin", path, ln, ln, snippet_of(lines, ln),
                                 "editable requirement: not a pinned release"))
            continue
        if logical.startswith("-"):
            continue                                # -r / -c / --hash / --index-url ...: not a requirement
        req = re.split(r"\s+--?[a-z]", logical, maxsplit=1)[0]
        name, version, problem = classify_requirement(req)
        if problem:
            found.append(Finding("M40-dep-pin", path, ln, ln, snippet_of(lines, ln), problem))
        elif name and version:
            pins.append(Pin(canonical(name), version, path, ln))
    return found, pins


def _line_of(lines: list[str], needle: str) -> int:
    quoted = (f'"{needle}"', f"'{needle}'")
    return next((i for i, raw in enumerate(lines, 1) if any(q in raw for q in quoted)), 1)


def _pyproject_requirements(data: dict) -> list[tuple[str, str]]:
    """(where, requirement) for every dependency list a pyproject.toml can carry."""
    out: list[tuple[str, str]] = []
    project = data.get("project", {})
    out += [("project.dependencies", r) for r in project.get("dependencies", []) if isinstance(r, str)]
    for extra, reqs in project.get("optional-dependencies", {}).items():
        out += [(f"optional-dependencies.{extra}", r) for r in reqs if isinstance(r, str)]
    for group, reqs in data.get("dependency-groups", {}).items():
        out += [(f"dependency-groups.{group}", r) for r in reqs if isinstance(r, str)]
    out += [("build-system.requires", r) for r in data.get("build-system", {}).get("requires", [])
            if isinstance(r, str)]
    uv = data.get("tool", {}).get("uv", {})
    for key in ("override-dependencies", "constraint-dependencies", "dev-dependencies"):
        for r in uv.get(key, []):
            if isinstance(r, str) and not (key == "override-dependencies"
                                           and NEVER_MARKER.match(r.partition(";")[2].strip())):
                out.append((f"tool.uv.{key}", r))
    return out


def check_pyproject(path: str, text: str) -> tuple[list[Finding], list[Pin]]:
    """M40 for a pyproject.toml (``sys_platform == 'never'`` overrides are exclusions, not dependencies)."""
    lines = text.splitlines()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return [Finding("M40-dep-pin", path, 1, 1, snippet_of(lines, 1), f"pyproject.toml does not parse: {e}")], []
    sources = data.get("tool", {}).get("uv", {}).get("sources", {})
    git_pinned = {canonical(n) for n, s in sources.items()
                  if isinstance(s, dict) and s.get("git") and re.fullmatch(r"[0-9a-f]{40}", str(s.get("rev", "")))}
    found: list[Finding] = []
    pins: list[Pin] = []
    for where, req in _pyproject_requirements(data):
        ln = _line_of(lines, req)
        name, version, problem = classify_requirement(req, git_pinned)
        if problem:
            found.append(Finding("M40-dep-pin", path, ln, ln, snippet_of(lines, ln), f"{where}: {problem}"))
        elif name and version:
            pins.append(Pin(canonical(name), version, path, ln))
    for name, s in sources.items():
        if isinstance(s, dict) and s.get("git") and canonical(name) not in git_pinned:
            ln = _line_of(lines, s["git"])
            found.append(Finding("M40-dep-pin", path, ln, ln, snippet_of(lines, ln),
                                 f"tool.uv.sources.{name}: git source without a 40-hex rev"))
    return found, pins


def uv_lock_dates(path: str, text: str) -> tuple[dict[tuple[str, str], str], list[Pin]]:
    """From a uv.lock: {(name, version): release date YYYY-MM-DD} (earliest upload-time of the version's files)
    and every registry package in it as a Pin."""
    lines = text.splitlines()
    data = tomllib.loads(text)
    starts = {}
    for i in range(len(lines) - 1):
        m = re.fullmatch(r'name = "([^"]+)"', lines[i])
        v = re.fullmatch(r'version = "([^"]+)"', lines[i + 1])
        if m and v:
            starts[(canonical(m.group(1)), v.group(1))] = i + 1
    dates: dict[tuple[str, str], str] = {}
    pins: list[Pin] = []
    for pkg in data.get("package", []):
        src = pkg.get("source", {})
        if "registry" not in src or "version" not in pkg:
            continue
        key = (canonical(pkg["name"]), pkg["version"])
        files = ([pkg["sdist"]] if isinstance(pkg.get("sdist"), dict) else []) + list(pkg.get("wheels", []))
        stamps = sorted(f["upload-time"][:10] for f in files if isinstance(f.get("upload-time"), str))
        if stamps:
            dates[key] = stamps[0]
        pins.append(Pin(key[0], key[1], path, starts.get(key, 1)))
    return dates, pins


def check_release_floor(pins: list[Pin], dates: dict[tuple[str, str], str], floor: str | None,
                        texts: dict[str, list[str]]) -> list[Finding]:
    """M41: an exact pin whose release date (known offline) is before ``floor``; one info finding per file
    counting the pins whose date is not known offline."""
    found: list[Finding] = []
    unknown: Counter = Counter()
    for p in pins:
        date = dates.get((p.name, p.version))
        if date is None:
            unknown[p.path] += 1
            continue
        if floor and date < floor:
            lines = texts.get(p.path, [])
            found.append(Finding("M41-release-floor", p.path, p.line, p.line, snippet_of(lines, p.line),
                                 f"{p.name}=={p.version} released {date}, before the floor {floor}"))
    for path, n in sorted(unknown.items()):
        found.append(Finding("M41-release-floor", path, 1, 1, "", f"info: {n} pin(s) with no offline release date"))
    return found


# ================================================================================================== the tree

def git(repo: Path, *args: str) -> str:
    """Run git in ``repo``; raise SystemExit(2) on failure (fail closed)."""
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=repo, capture_output=True, text=True,
                           timeout=GIT_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"modern_code_check: git {' '.join(args)}: {e}", file=sys.stderr)
        raise SystemExit(2) from e
    if r.returncode != 0:
        print(f"modern_code_check: git {' '.join(args)} failed: {r.stderr.strip()}", file=sys.stderr)
        raise SystemExit(2)
    return r.stdout


def tree_files(repo: Path) -> list[str]:
    """Tracked plus untracked-not-ignored files, repo-relative, sorted."""
    out = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({p for p in out.split("\0") if p and (repo / p).is_file()})


@dataclass
class Scan:
    """Everything one pass over the tree found."""

    findings: list[Finding] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


def scan(repo: Path, floor: str | None) -> Scan:
    """Run every rule over the tree."""
    res = Scan()
    pins: list[Pin] = []
    dates: dict[tuple[str, str], str] = {}
    texts: dict[str, list[str]] = {}
    for rel in tree_files(repo):
        name = rel.rsplit("/", 1)[-1]
        kind = _kind(name)
        if kind is None:
            continue
        try:
            text = (repo / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            res.unreadable.append(rel)
            res.findings.append(Finding("M0-parse", rel, 1, 1, "", f"unreadable: {type(e).__name__}"))
            continue
        texts[rel] = text.splitlines()
        if kind == "py":
            res.findings += check_python(rel, text)
        elif kind == "go":
            res.findings += check_go(rel, text)
        elif kind == "go.mod":
            res.findings += check_go_mod(rel, text)
        elif kind == "cargo":
            res.findings += check_cargo_toml(rel, text)
        elif kind == "uv.lock":
            try:
                d, p = uv_lock_dates(rel, text)
            except tomllib.TOMLDecodeError as e:
                res.findings.append(Finding("M41-release-floor", rel, 1, 1, "", f"uv.lock does not parse: {e}"))
                continue
            dates.update(d)
            pins += p
        else:
            f, p = check_requirements(rel, text) if kind == "req" else check_pyproject(rel, text)
            res.findings += f
            pins += p
    res.findings += check_release_floor(pins, dates, floor, texts)
    res.findings.sort(key=lambda f: (f.path, f.line, f.rule))
    return res


def _kind(name: str) -> str | None:
    if name.endswith(".py"):
        return "py"
    if name.endswith(".go"):
        return "go"
    if name == "go.mod":
        return "go.mod"
    if name == "Cargo.toml":
        return "cargo"
    if name == "uv.lock":
        return "uv.lock"
    if name == "pyproject.toml":
        return "pyproject"
    if re.fullmatch(r"requirements[\w.-]*\.txt", name):
        return "req"
    return None


ALL_LINES = frozenset({-1})


def changed_lines(repo: Path, base: str) -> dict[str, frozenset[int]]:
    """Lines added or changed since ``base`` in the working tree (staged, unstaged and committed), by path;
    untracked files map to ALL_LINES."""
    out: dict[str, set[int]] = {}
    diff = git(repo, "diff", "--no-color", "--no-ext-diff", "--unified=0", "-M", "--src-prefix=a/",
               "--dst-prefix=b/", base, "--")
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            path = target[2:] if target.startswith("b/") else None
            continue
        m = re.match(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if m and path:
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            out.setdefault(path, set()).update(range(start, start + count))
    result = {p: frozenset(s) for p, s in out.items()}
    for p in git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0"):
        if p:
            result[p] = ALL_LINES
    return result


def on_changed(f: Finding, changed: dict[str, frozenset[int]]) -> bool:
    """Whether any line of the finding's construct was added or changed."""
    lines = changed.get(f.path)
    if not lines:
        return False
    return lines is ALL_LINES or any(n in lines for n in range(f.line, f.end_line + 1))


# ================================================================================================== allowlist

ALLOW_DOC = ("Recorded debt for devtools/modern_code_check.py (Lane G, the 2026 code harness). Each entry: rule, "
             "path, contains (the stripped first line of the construct), count (how many such findings are "
             "covered), reason, optional approved_by (a named founder approval: only such an entry covers a line "
             "changed since the base). Generated by `python3 devtools/modern_code_check.py report "
             "--write-allowlist`, which keeps the reason and approval of entries that still match. `check "
             "--strict-allowlist` fails an entry that covers more than exists (debt paid: regenerate to shrink) and "
             "an entry added since the base without approved_by. release_date_floor: M41's floor (YYYY-MM-DD, or "
             "null for off).")


class AllowlistError(Exception):
    """The allowlist is missing or malformed: the check fails closed (exit 2)."""


def load_allowlist(path: Path) -> dict:
    """Read and validate the allowlist."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise AllowlistError(f"{path}: {e}") from e
    return validate_allowlist(data, str(path))


def validate_allowlist(data: object, where: str) -> dict:
    """Every entry must name a known rule, a path, the line text, a positive count and a reason."""
    if not isinstance(data, dict) or not isinstance(data.get("allow"), list):
        raise AllowlistError(f"{where}: top level must be an object with an 'allow' list")
    floor = data.get("release_date_floor")
    if floor is not None and not (isinstance(floor, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", floor)):
        raise AllowlistError(f"{where}: release_date_floor must be YYYY-MM-DD or null")
    for i, e in enumerate(data["allow"]):
        ok = (isinstance(e, dict) and e.get("rule") in RULES and isinstance(e.get("path"), str)
              and isinstance(e.get("contains"), str) and isinstance(e.get("count"), int) and e["count"] >= 1
              and isinstance(e.get("reason"), str) and e["reason"].strip()
              and (e.get("approved_by") is None or (isinstance(e["approved_by"], str) and e["approved_by"].strip())))
        if not ok:
            raise AllowlistError(f"{where}: entry {i} needs rule (known), path, contains, count >= 1, a non-empty "
                                 f"reason and, if present, a non-empty approved_by: {e!r}")
    return data


def _budgets(entries: list[dict]) -> tuple[Counter, set[tuple[str, str, str]]]:
    budget: Counter = Counter()
    approved: set[tuple[str, str, str]] = set()
    for e in entries:
        key = (e["rule"], e["path"], e["contains"])
        budget[key] += e["count"]
        if e.get("approved_by"):
            approved.add(key)
    return budget, approved


def base_allowlist(repo: Path, base: str, allow_path: Path) -> list[dict] | None:
    """The allowlist's entries at ``base`` (None when the file is not in the repo or did not exist there)."""
    try:
        rel = allow_path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None
    r = subprocess.run(["git", "show", f"{base}:{rel}"], cwd=repo, capture_output=True, text=True,
                       timeout=GIT_TIMEOUT_S, check=False)
    if r.returncode != 0:
        return None
    try:
        return validate_allowlist(json.loads(r.stdout), f"{base}:{rel}")["allow"]
    except (json.JSONDecodeError, AllowlistError):
        return []                                    # a malformed base allowlist grants nothing


def default_reason(rule: str, base: str | None) -> str:
    """The reason a generated debt entry carries."""
    at = f" at {base}" if base else ""
    return (f"Pre-existing {rule} debt{at}, recorded by `modern_code_check.py report --write-allowlist` (Lane G "
            "baseline). Not covered once a line of it changes: fix it then.")


def build_allowlist(findings: list[Finding], old: dict, base: str | None, floor: str | None) -> dict:
    """A fresh allowlist covering ``findings`` (errors only), keeping reasons and approvals that still match."""
    keep: dict[tuple[str, str, str], dict] = {}
    for e in old.get("allow", []):
        keep.setdefault((e["rule"], e["path"], e["contains"]), e)
    counts = Counter(f.key() for f in findings if f.severity == ERROR)
    entries = []
    for key in sorted(counts):
        prev = keep.get(key, {})
        entry = {"rule": key[0], "path": key[1], "contains": key[2], "count": counts[key],
                 "reason": prev.get("reason") or default_reason(key[0], base)}
        if prev.get("approved_by"):
            entry["approved_by"] = prev["approved_by"]
        entries.append(entry)
    return {"_doc": ALLOW_DOC, "release_date_floor": floor, "allow": entries}


# ================================================================================================== commands

def service_of(path: str) -> str:
    """The debt bucket of a path: services/<x>, apps/<x>, else its top directory."""
    parts = path.split("/")
    if parts[0] in ("services", "apps", "fixtures", "deploy") and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0] if len(parts) > 1 else "."


def _resolve_base(repo: Path, base: str) -> str:
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"], cwd=repo,
                       capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        print(f"modern_code_check: base {base!r} is not a commit in {repo}; failing closed", file=sys.stderr)
        raise SystemExit(2)
    return r.stdout.strip()


def judge(findings: list[Finding], entries: list[dict],
          changed: dict[str, frozenset[int]]) -> tuple[list[str], list[Finding], Counter]:
    """(failure lines, warnings on changed lines, unused allowlist budget) for ``check``."""
    budget, approved = _budgets(entries)
    failures: list[str] = []
    warnings: list[Finding] = []
    for f in findings:
        if f.severity == WARN:
            if on_changed(f, changed):
                warnings.append(f)
            continue
        if f.severity != ERROR:
            continue
        key = f.key()
        if on_changed(f, changed) and key not in approved:
            failures.append(f"{f.render()} [new or changed since the base; {RULES[f.rule].why}]")
        elif budget[key] > 0:
            budget[key] -= 1
        else:
            failures.append(f"{f.render()} [not in the allowlist; {RULES[f.rule].why}]")
    return failures, warnings, budget


def strict_allowlist_problems(entries: list[dict], unused: Counter, base_entries: list[dict] | None,
                              allow_rel: str) -> list[str]:
    """Stale entries (debt paid) and entries grown since the base without approved_by."""
    out = []
    for key, n in sorted(unused.items()):
        if n > 0:
            out.append(f"HYGIENE M9x-allowlist {allow_rel}: {key[0]} {key[1]} {key[2]!r}: covers {n} more than "
                       "exist; shrink it with `report --write-allowlist`")
    if base_entries is not None:
        before, _ = _budgets(base_entries)
        now, approved = _budgets(entries)
        for key, n in sorted(now.items()):
            if n > before.get(key, 0) and key not in approved:
                out.append(f"HYGIENE M9x-allowlist {allow_rel}: {key[0]} {key[1]} {key[2]!r}: grew from "
                           f"{before.get(key, 0)} to {n} since the base without approved_by")
    return out


def cmd_check(a: argparse.Namespace) -> int:
    """The ratchet (see the module docstring)."""
    repo = Path(a.repo).resolve()
    allow_path = Path(a.allowlist).resolve() if a.allowlist else repo / ALLOWLIST_REL
    try:
        allow = load_allowlist(allow_path)
    except AllowlistError as e:
        print(f"modern_code_check: allowlist: {e}; failing closed", file=sys.stderr)
        return 2
    base = _resolve_base(repo, a.base)
    floor = a.release_floor if a.release_floor is not None else allow.get("release_date_floor")
    res = scan(repo, floor or None)
    changed = changed_lines(repo, base)
    failures, warnings, unused = judge(res.findings, allow["allow"], changed)
    if a.strict_allowlist:
        base_entries = base_allowlist(repo, base, allow_path)
        if base_entries is None:
            print(f"modern_code_check: note: {ALLOWLIST_REL} is not in the base {base[:12]} (or is outside the "
                  "repo): allowlist growth not checked")
        failures += strict_allowlist_problems(allow["allow"], unused, base_entries, ALLOWLIST_REL)
    for w in warnings:
        print(f"{w.render()} [{RULES[w.rule].why}]")
    for line in failures:
        print(line)
    n_changed = sum(1 for _ in changed)
    print(f"modern_code_check check: {len(failures)} violation(s), {len(warnings)} warning(s) on changed lines; "
          f"base {base[:12]}, {n_changed} changed file(s), {len(res.findings)} finding(s) in the tree")
    return 1 if failures else 0


def cmd_report(a: argparse.Namespace) -> int:
    """The debt list, with counts per rule and per service; optionally regenerate the allowlist."""
    repo = Path(a.repo).resolve()
    allow_path = Path(a.allowlist).resolve() if a.allowlist else repo / ALLOWLIST_REL
    old: dict = {}
    if allow_path.exists():
        try:
            old = load_allowlist(allow_path)
        except AllowlistError as e:
            print(f"modern_code_check: allowlist: {e}", file=sys.stderr)
            return 2
    floor = a.release_floor if a.release_floor is not None else old.get("release_date_floor")
    res = scan(repo, floor or None)
    if not a.summary_only:
        for f in res.findings:
            print(f.render())
    by_rule: Counter = Counter((f.severity, f.rule) for f in res.findings)
    by_service: Counter = Counter(service_of(f.path) for f in res.findings if f.severity == ERROR)
    print("modern_code_check report: per rule (class, rule, count)")
    for (sev, rule), n in sorted(by_rule.items(), key=lambda x: (x[0][0], x[0][1])):
        print(f"  {sev:5s} {rule:22s} {n}")
    print("modern_code_check report: error-class findings per service")
    for svc, n in sorted(by_service.items()):
        print(f"  {svc:32s} {n}")
    totals = Counter(f.severity for f in res.findings)
    print(f"modern_code_check report: {totals[ERROR]} error, {totals[WARN]} warning, {totals[INFO]} info")
    if a.write_allowlist:
        base = _resolve_base(repo, a.base)[:8] if a.base else None
        data = build_allowlist(res.findings, old, base, floor or None)
        allow_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"modern_code_check report: wrote {len(data['allow'])} entr(y/ies) to {allow_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: ``check`` and ``report``."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "report"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=str(DEFAULT_REPO), help="repository root to check (default: this checkout)")
        p.add_argument("--allowlist", help=f"allowlist JSON (default: <repo>/{ALLOWLIST_REL})")
        p.add_argument("--release-floor", help="M41 floor YYYY-MM-DD ('' turns it off); default from the allowlist")
    c = sub.choices["check"]
    c.add_argument("--base", required=True, help="commit the ratchet compares with (e.g. 87e98a58)")
    c.add_argument("--strict-allowlist", action="store_true",
                   help="also fail stale entries and entries added since the base without approved_by")
    r = sub.choices["report"]
    r.add_argument("--base", help="commit named in generated reasons")
    r.add_argument("--write-allowlist", action="store_true", help="regenerate the allowlist from the findings")
    r.add_argument("--summary-only", action="store_true", help="print the counts only")
    a = ap.parse_args(argv)
    if a.release_floor and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.release_floor):
        ap.error("--release-floor must be YYYY-MM-DD")
    return cmd_check(a) if a.cmd == "check" else cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())
