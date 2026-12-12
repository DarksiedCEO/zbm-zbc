#!/usr/bin/env python3
"""Preflight: the falcon pre-check (falcon doctrine, section 3) as a deterministic, zero-trust script.

    python3 devtools/preflight.py --lane <lane> [--out DIR] [--only KINDS] [--require-parity]

The caller supplies only the lane name. Everything else comes from git objects and pinned tools:

  main      The trust anchor is the commit ``git ls-remote MAIN_URL refs/heads/main`` names (never a local ref). It
            must be present in the clone. From it the gate reads the lane manifest (LANES_FILE), the money
            classification (BARS_FILE) and the non-production allow-list (SCOPE_FILE).
  base      The lane's base in main's lane manifest; a lane not listed there uses the merge-base of main and HEAD.
            ``--base`` is only an assertion: any other commit is refused.
  head      HEAD of the repository, as committed. Every check runs on a fresh temporary worktree of it.
  lane      docs/rr/<lane>/ in the head commit: lane.json (tests per module, parity), equivalents.json,
            repros.json, claims.json and the planted patches. Never the working tree.
  scope     Every changed .py file is production, except a file main's allow-list names (exact path, with a reason)
            and, outside any src/ directory, a file named test_*.py, *_test.py or conftest.py. Under src/ there
            are no name or directory exceptions. A changed non-Python file under src/ that main does not list makes
            the report incomplete (it cannot be mutation-tested).
  tools     The mutation harness and the 2026 code harness are git objects at pinned commits with sha256 pins; ruff
            and gitleaks are absolute paths with sha256 pins. No override flags, no PATH lookup. A missing or
            different tool means that part did not run and the report is incomplete.

Checks (docs/rr/preflight.md has the file formats):

  mutation  Every changed production module: Lane M's harness on the changed lines, seed 1, cap 40, bar 0.80 for
            money modules (anything main does not list as other) and 0.70 for the rest. Each listed equivalent needs
            a written reason and an input command; the gate runs it on the original and on the mutant, and any
            observable difference refuses the equivalent. Equivalents must stay strictly below half the survivors.
  lint      ruff (the brief's rules), the 2026 code harness (``check --base <base> --strict-allowlist``), gitleaks on
            the lane's commits and on the head tree.
  repro     Each red-team repro (files pinned by sha256) runs on a head tree; it must exit with its declared code and
            print no break marker. A repro is only a check: it never exempts anything from mutation.
  claims    Each claim's command must give its expected output; its proof is a committed planted patch that changes
            only lines inside the claim's declared target (function or line range) of one production file, adds or
            removes no file, and makes the same command fail.
  parity    ``pytest -m switch_off_parity`` in each changed service (or the paths lane.json declares).

Output: <out>/preflight-report.json and .md (deterministic; temporary paths shown as <tree>/<work>). Exit code: 0 all
checks ran and pass; 2 usage/config error (nothing judged); otherwise the OR of mutation 4, lint 8, repro 16,
claims 32, parity 64, and 128 when the report is incomplete. 1 means the script itself crashed.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import fcntl
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path, PurePosixPath

REPORT_SCHEMA = "zbm-preflight-report/2"
BARS_SCHEMA = "zbm-preflight-bars/1"
SCOPE_SCHEMA = "zbm-preflight-scope/1"
LANES_SCHEMA = "zbm-preflight-lanes/1"
BARS_FILE = "devtools/preflight_money_modules.json"
SCOPE_FILE = "devtools/preflight_scope.json"
LANES_FILE = "devtools/preflight_lanes.json"
MAIN_URL = "https://github.com/DarksiedCEO/zbm-zbc"
MAIN_REF = "refs/heads/main"
LANE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
# Lane M's mutation harness: the pin Lane CI's mutate job uses (tools/lane-ci/lanes.yml).
HARNESS_COMMIT = "304f569bc4cccfb02edf47791059c293fe07e9d6"
HARNESS_SHA256 = "f19a13908868b3f4807c944e677f6fa052f23d77caf3fb790ce5c576af801fae"
# Lane G harness-4: the pin Lane CI's lane-code-harness job uses ("2026 code harness").
CODE_HARNESS_COMMIT = "225c80faf5b51002b934618e0517d9224f0eb4ec"
CODE_HARNESS_FILES = {
    "modern_code_check.py": "e98fe3e007c716037eca22912c0e477b9abe895d67f23ec7f9b33bba1065c7da",
    "modern_code_core.py": "9f2e4d7ee081d842450d8086ec9ac660a63362adf2b6a55c05ade81f0c5d136f",
    "modern_code_guard.py": "8a5b90d782c7225848d0b461ce39c76abe34ad0c970b063bebf7d00d9350a17f",
    "modern_code_supply.py": "a0eb36b14ac8d07861f469d8474dbd8d4cd5ee8baf7c2f4980710111e403402f",
    "modern_code_allowlist.json": "de3df6826d0ebe0ef82b04ad431fe6de3545ff33e2885e2f08c9df638ce57b85",
    "modern_code_approvers.json": "11837f21c1c0ed44da181a935bed3e6a376dd5ee0fdb0f2605bf7970d1012b38",
    "release_dates.json": "25c7a31ba3b55d9f0683fc44185f5b94dc492233f1b2feb53bf04832a57ee0a4",
}
CODE_HARNESS_TRUST_INPUTS = ("modern_code_approvers.json", "release_dates.json")
# ruff 0.15.11 (the brief's version) and gitleaks: absolute paths, sha256-pinned.
RUFF_PATH = "/root/.cache/uv/archive-v0/_QTrXlUMsbXwIKi6/bin/ruff"
RUFF_SHA256 = "949fa39b5486c3df2656a34cc9fdd09cf88fb77bf305a141676b70220f45de89"
GITLEAKS_PATH = "/home/claude/tools/gitleaks/gitleaks"
GITLEAKS_SHA256 = "88f91962aa2f93ac6ab281d553b9e125f5197bbbce38f9f2437f7299c32e5509"
RUFF_ARGS = ("check", "--select", "E,F,W", "--ignore", "E741", "--line-length", "120")
BAR_MONEY = 0.80
BAR_OTHER = 0.70
MUTATION_SEED = 1
MUTATION_CAP = 40
PARITY_MARKER = "switch_off_parity"
DEFAULT_LOCK = "/tmp/zbm-suite.lock"
KINDS = ("mutation", "lint", "repro", "claims", "parity")
EXIT_BITS = {"mutation": 4, "lint": 8, "repro": 16, "claims": 32, "parity": 64}
EXIT_USAGE = 2
EXIT_INCOMPLETE = 128
MIN_REASON_CHARS = 20
PLACEHOLDER_REASONS = frozenset({"equivalent", "todo", "tbd", "n/a", "na", "none", "same", "-"})
GIT_TIMEOUT_S = 120
TOOL_TIMEOUT_S = 900
OUTPUT_TAIL_CHARS = 2000
MIN_MUTANT_TIMEOUT_S = 60      # a timed-out mutant counts as detected: the per-mutant timeout cannot be squeezed
TIMEOUT_BASELINE_FACTOR = 3    # ... and must be at least 3x the baseline run when any mutant timed out
REPRO_DIR = ".aegis-repro"
SERVICE_SRC = re.compile(r"^(services/[a-z0-9-]+-py)/(src/.+\.py)$")
SERVICE_DIR = re.compile(r"^(services/[a-z0-9-]+-py)/")
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA64 = re.compile(r"[0-9a-f]{64}")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TIMING = re.compile(r" in [0-9.]+s( \([0-9:]+\))?")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PATCH_REFUSED_LINES = ("new file", "deleted file", "rename ", "copy ", "old mode", "new mode", "similarity",
                       "Binary files", "GIT binary patch")


class UsageError(Exception):
    """Bad arguments, configuration or input files: nothing is judged (exit 2)."""


class LockTimeout(Exception):
    """The shared suite lock was not obtained within --lock-timeout."""


# ------------------------------------------------------------------------------------------------ small helpers


def strict_bool(value: object, name: str) -> bool:
    """C1: only a real boolean is a boolean ("false", 0, "", None are refused, never coerced)."""
    if value is True or value is False:
        return value
    raise UsageError(f"{name} must be true or false (a JSON boolean), got {value!r}")


def strict_int(value: object, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise UsageError(f"{name} must be an integer in {lo}..{hi}, got {value!r}")
    return value


def str_list(value: object, name: str, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value) \
            or (not value and not allow_empty):
        raise UsageError(f"{name} must be a {'' if allow_empty else 'non-empty '}list of non-empty strings")
    return list(value)


def only_keys(obj: dict, allowed: set[str], name: str) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise UsageError(f"{name}: unknown keys {unknown} (allowed: {sorted(allowed)})")


def as_object(data: object, name: str) -> dict:
    if not isinstance(data, dict):
        raise UsageError(f"{name}: expected an object")
    return data


def reason_of(value: object, name: str) -> str:
    if not isinstance(value, str) or len(value.strip()) < MIN_REASON_CHARS \
            or value.strip().lower() in PLACEHOLDER_REASONS:
        raise UsageError(f"{name} needs a written reason of at least {MIN_REASON_CHARS} characters")
    return value.strip()


def as_argv(value: object, name: str) -> list[str]:
    if isinstance(value, str) and value.strip():
        return shlex.split(value)
    return str_list(value, name)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def progress(message: str) -> None:
    """Progress on stderr only (the report stays deterministic)."""
    print(f"preflight: {message}", file=sys.stderr, flush=True)


def tail(text: str) -> str:
    return text[-OUTPUT_TAIL_CHARS:]


# ------------------------------------------------------------------------------------------------ main's manifests


@dataclass
class Bars:
    money: list[tuple[str, str]]
    other: list[tuple[str, str]]


def parse_bars(data: object, path: str) -> Bars:
    """Main's module classification. Bars are fixed in code; the file only says which modules are money."""
    data = as_object(data, path)
    only_keys(data, {"schema", "notes", "money", "other"}, path)
    if data.get("schema") != BARS_SCHEMA:
        raise UsageError(f"{path}: schema must be {BARS_SCHEMA!r}")
    out: dict[str, list[tuple[str, str]]] = {}
    for key in ("money", "other"):
        entries = data.get(key)
        if not isinstance(entries, list):
            raise UsageError(f"{path}: {key} must be a list")
        rows = []
        for i, e in enumerate(entries):
            e = as_object(e, f"{path}: {key}[{i}]")
            only_keys(e, {"path", "reason"}, f"{path}: {key}[{i}]")
            p, reason = e.get("path"), e.get("reason")
            if not isinstance(p, str) or not p.strip() or not isinstance(reason, str) or len(reason.strip()) < 10:
                raise UsageError(f"{path}: {key}[{i}] needs a path and a written reason")
            rows.append((p.strip(), reason.strip()))
        out[key] = rows
    return Bars(money=out["money"], other=out["other"])


def classify(bars: Bars, module: str) -> tuple[str, float, str]:
    """(kind, bar, why). A money match wins over an 'other' match; a module listed nowhere is money."""
    for pattern, _ in bars.money:
        if fnmatch.fnmatchcase(module, pattern):
            return "money", BAR_MONEY, f"listed as money ({pattern})"
    for pattern, _ in bars.other:
        if fnmatch.fnmatchcase(module, pattern):
            return "other", BAR_OTHER, f"listed as not money ({pattern})"
    return "money", BAR_MONEY, "unlisted: defaults to money"


def parse_scope(data: object, path: str) -> dict[str, str]:
    """Main's non-production allow-list: exact paths (no globs), each with a written reason."""
    data = as_object(data, path)
    only_keys(data, {"schema", "notes", "non_production"}, path)
    if data.get("schema") != SCOPE_SCHEMA:
        raise UsageError(f"{path}: schema must be {SCOPE_SCHEMA!r}")
    entries = data.get("non_production")
    if not isinstance(entries, list):
        raise UsageError(f"{path}: non_production must be a list")
    out = {}
    for i, e in enumerate(entries):
        e = as_object(e, f"{path}: non_production[{i}]")
        only_keys(e, {"path", "reason"}, f"{path}: non_production[{i}]")
        p = e.get("path")
        if not isinstance(p, str) or not p or any(c in p for c in "*?[]"):
            raise UsageError(f"{path}: non_production[{i}] needs an exact path (no globs)")
        out[p] = reason_of(e.get("reason"), f"{path}: non_production[{i}] ({p})")
    return out


def parse_lanes(data: object, path: str) -> dict[str, str]:
    """Main's lane manifest: {lane: base commit}."""
    data = as_object(data, path)
    only_keys(data, {"schema", "notes", "lanes"}, path)
    if data.get("schema") != LANES_SCHEMA:
        raise UsageError(f"{path}: schema must be {LANES_SCHEMA!r}")
    lanes = data.get("lanes")
    if not isinstance(lanes, dict):
        raise UsageError(f"{path}: lanes must map lane names to objects")
    out = {}
    for name, e in lanes.items():
        e = as_object(e, f"{path}: lanes[{name}]")
        only_keys(e, {"base", "reason"}, f"{path}: lanes[{name}]")
        if not LANE_RE.fullmatch(name) or not isinstance(e.get("base"), str) or not SHA40.fullmatch(e["base"]):
            raise UsageError(f"{path}: lanes[{name}] needs a lane name and a 40-hex base commit")
        reason_of(e.get("reason"), f"{path}: lanes[{name}]")
        out[name] = e["base"]
    return out


def is_test_name(name: str) -> bool:
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py") or name == "conftest.py"


def is_production(path: str, scope: dict[str, str]) -> bool:
    """A changed .py file is production unless main's allow-list names it, or it is a test-named file outside src/."""
    parts = PurePosixPath(path).parts
    if path in scope or not path.endswith(".py"):
        return False
    return "src" in parts[:-1] or not is_test_name(parts[-1])


# ------------------------------------------------------------------------------------------------ diffs and patches


def merge_ranges(ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for lo, hi in sorted(ranges):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def parse_changed_lines(diff: str) -> dict[str, list[tuple[int, int]]]:
    """New-side line ranges per file of a ``--unified=0`` diff. A pure deletion marks the line it follows (line 1
    at the top), so code next to removed code is still mutated."""
    found: dict[str, list[tuple[int, int]]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[4:].split("\t", 1)[0]
            current = name[2:] if name.startswith("b/") else None
            continue
        m = HUNK.match(line)
        if m and current is not None:
            start, count = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            found.setdefault(current, []).append((start, start + count - 1) if count else (max(start, 1),) * 2)
    return {k: merge_ranges(v) for k, v in found.items()}


def patch_path(raw: str, prefix: str) -> str | None:
    name = raw.split("\t", 1)[0].rstrip()
    return None if name == "/dev/null" else name[len(prefix):] if name.startswith(prefix) else name


def patch_files(patch: str) -> list[tuple[str | None, str | None]]:
    """(old path, new path) per file of a unified diff; None for /dev/null."""
    lines = patch.splitlines()
    return [(patch_path(lines[i][4:], "a/"), patch_path(lines[i + 1][4:], "b/"))
            for i in range(len(lines) - 1) if lines[i].startswith("--- ") and lines[i + 1].startswith("+++ ")]


def patch_old_lines(patch: str) -> list[int]:
    """Old-side lines a patch touches: each removed line, and for an added line the old line it follows."""
    touched: set[int] = set()
    pos = 0
    for line in patch.splitlines():
        m = HUNK.match(line)
        if m:
            pos = int(m.group(1)) + (1 if m.group(2) == "0" else 0)
        elif line.startswith("-") and not line.startswith("--- "):
            touched.add(pos)
            pos += 1
        elif line.startswith("+") and not line.startswith("+++ "):
            touched.add(pos - 1)
        elif line.startswith(" "):
            pos += 1
    return sorted(touched)


def function_span(source: str, qualname: str) -> tuple[int, int] | None:
    """(first line incl. decorators, last line) of a function or method by its dotted qualified name."""
    def walk(body: list[ast.stmt], prefix: str) -> tuple[int, int] | None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                if name == qualname and not isinstance(node, ast.ClassDef):
                    return min([node.lineno, *(d.lineno for d in node.decorator_list)]), node.end_lineno
                hit = walk(node.body, name + ".")
                if hit:
                    return hit
        return None
    return walk(ast.parse(source).body, "")


# ------------------------------------------------------------------------------------------------ git


# Every git call: replace refs ignored (a local `git replace` cannot swap main's objects), no hooks.
GIT_ENV = {"GIT_NO_REPLACE_OBJECTS": "1"}
GIT_OPTS = ("-c", "core.quotepath=off", "-c", "core.hooksPath=/dev/null")


def git(repo: Path, *args: str, check: bool = True) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *GIT_OPTS, *args], capture_output=True, text=True,
                              timeout=GIT_TIMEOUT_S, stdin=subprocess.DEVNULL, env=os.environ | GIT_ENV)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UsageError(f"git {' '.join(args)}: {exc}") from exc
    if check and proc.returncode != 0:
        raise UsageError(f"git {' '.join(args)} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout


def resolve(repo: Path, ref: str) -> str:
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip()
    if not SHA40.fullmatch(out):
        raise UsageError(f"{ref!r} is not a commit in {repo}")
    return out


def show(repo: Path, rev: str, path: str) -> bytes | None:
    """A file's bytes in a commit (never the working tree); None when the commit has no such file."""
    proc = subprocess.run(["git", "-C", str(repo), *GIT_OPTS, "cat-file", "blob", f"{rev}:{path}"],
                          capture_output=True, timeout=GIT_TIMEOUT_S, stdin=subprocess.DEVNULL,
                          env=os.environ | GIT_ENV)
    return proc.stdout if proc.returncode == 0 else None


def show_json(repo: Path, rev: str, path: str) -> object:
    data = show(repo, rev, path)
    if data is None:
        return None
    try:
        return json.loads(data)
    except ValueError as exc:
        raise UsageError(f"{path} at {rev[:12]}: invalid JSON: {exc}") from exc


def remote_main(repo: Path, work: Path) -> str:
    """The commit main names on the remote (run outside the repo, so its config cannot redirect the URL)."""
    try:
        proc = subprocess.run(["git", "ls-remote", MAIN_URL, MAIN_REF], capture_output=True, text=True, cwd=work,
                              timeout=GIT_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UsageError(f"git ls-remote {MAIN_URL}: {exc}") from exc
    sha = proc.stdout.split("\t", 1)[0].strip()
    if proc.returncode != 0 or not SHA40.fullmatch(sha):
        raise UsageError(f"cannot read main from {MAIN_URL}: {proc.stderr.strip()[-300:] or 'no main branch'}")
    if git(repo, "cat-file", "-t", sha, check=False).strip() != "commit":
        raise UsageError(f"main is {sha[:12]} on the remote but that commit is not in this clone: "
                         "git fetch origin main")
    return sha


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    """Paths that exist at head and differ from base (added, modified, renamed or copied)."""
    parts = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", base, head).split("\0")
    out, i = [], 0
    while i < len(parts) and parts[i]:
        status = parts[i]
        if status[0] in "RC":
            out.append(parts[i + 2])
            i += 3
            continue
        if status[0] != "D":
            out.append(parts[i + 1])
        i += 2
    return sorted(out)


# ------------------------------------------------------------------------------------------------ running commands


class SuiteLock:
    """Exclusive flock on the shared suite lock with a bounded wait (blocking + alarm on the main thread, polling
    elsewhere)."""

    def __init__(self, path: str, timeout: float) -> None:
        self.path, self.timeout, self.fd = path, timeout, None

    def __enter__(self) -> "SuiteLock":
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o666)
        try:
            self._acquire()
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise
        return self

    def _acquire(self) -> None:
        message = f"waited over {self.timeout:g} s for the suite lock {self.path}"
        if threading.current_thread() is not threading.main_thread():
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise LockTimeout(message) from None
                    time.sleep(0.2)

        def on_alarm(signum: int, frame: object) -> None:
            raise LockTimeout(message)

        previous = signal.signal(signal.SIGALRM, on_alarm)
        signal.setitimer(signal.ITIMER_REAL, self.timeout)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def __exit__(self, *exc: object) -> None:
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)
        self.fd = None


@dataclass
class Result:
    exit_code: int | None
    output: str
    timed_out: bool = False
    error: str = ""          # could not start, or the lock was not obtained


@dataclass
class Runner:
    lock: str
    lock_timeout: float
    nice: int
    sanitize: list[tuple[str, str]] = field(default_factory=list)
    held: bool = False       # --lock-scope run: the suite lock is already held for the whole run

    def clean(self, text: str) -> str:
        text = ANSI.sub("", text)
        for real, label in self.sanitize:
            text = text.replace(real, label)
        return text

    def run(self, argv: Sequence[str], cwd: Path, timeout: float, env: dict[str, str] | None = None,
            locked: bool = True) -> Result:
        """Run one command (no shell) in its own process group with an overall deadline; under the suite lock and
        nice when ``locked``. Never raises for the command's own failure."""
        full = list(argv)
        if locked and self.nice:
            full = ["nice", "-n", str(self.nice), *full]
        e = dict(os.environ) | (env or {}) | {"PYTHONDONTWRITEBYTECODE": "1"}
        lock_cm = SuiteLock(self.lock, self.lock_timeout) if locked and not self.held else contextlib.nullcontext()
        try:
            with lock_cm:
                return self._spawn(full, cwd, timeout, e)
        except LockTimeout as exc:
            return Result(None, "", error=str(exc))

    def _spawn(self, argv: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> Result:
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            return Result(None, "", error=f"cannot run {Path(argv[0]).name!r}: {exc.strerror or exc}")
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate(timeout=30)
            return Result(None, out.decode("utf-8", "replace"), timed_out=True)
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate(timeout=30)
            raise
        return Result(proc.returncode, out.decode("utf-8", "replace"))


# ------------------------------------------------------------------------------------------------ lane inputs


def parse_equivalents(data: object, path: str) -> dict[str, dict[str, dict]]:
    """{module: {mutant id: {reason, inputs}}}; every entry needs a written reason and an input command."""
    entries = data.get("equivalents") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsageError(f"{path}: expected {{\"equivalents\": [{{\"module\", \"id\", \"reason\", \"inputs\"}}]}}")
    out: dict[str, dict[str, dict]] = {}
    for i, e in enumerate(entries):
        e = as_object(e, f"{path}: equivalents[{i}]")
        only_keys(e, {"module", "id", "reason", "inputs"}, f"{path}: equivalents[{i}]")
        module, mid = e.get("module"), e.get("id")
        if not isinstance(module, str) or not module or not isinstance(mid, str) or not mid:
            raise UsageError(f"{path}: equivalents[{i}] needs a module and an id")
        if mid in out.get(module, {}):
            raise UsageError(f"{path}: equivalent {mid} of {module} is listed twice")
        out.setdefault(module, {})[mid] = {"reason": reason_of(e.get("reason"), f"{path}: equivalent {mid}"),
                                           "inputs": as_argv(e.get("inputs"), f"{path}: equivalent {mid}: inputs")}
    return out


@dataclass
class ModuleSpec:
    tests: list[str]
    workdir: str
    copy: list[str]
    env: dict[str, str]
    deselect: list[str]
    timeout: int
    deadline: int


@dataclass
class Lane:
    mutation: dict[str, dict]
    parity_paths: list[str] | None
    parity_require: bool
    parity_timeout: int


def parse_lane(data: object, path: str) -> Lane:
    data = as_object(data, path)
    only_keys(data, {"mutation", "parity", "notes"}, path)
    mutation = data.get("mutation", {})
    if not isinstance(mutation, dict) or not all(isinstance(v, dict) for v in mutation.values()):
        raise UsageError(f"{path}: mutation must map module paths to objects")
    for module, entry in mutation.items():
        only_keys(entry, {"tests", "workdir", "copy", "env", "deselect", "timeout", "deadline"},
                  f"{path}: mutation[{module}]")
    parity = as_object(data.get("parity", {}), f"{path}: parity")
    only_keys(parity, {"paths", "require", "timeout"}, f"{path}: parity")
    paths = str_list(parity["paths"], f"{path}: parity.paths") if "paths" in parity else None
    require = strict_bool(parity["require"], f"{path}: parity.require") if "require" in parity else False
    return Lane(mutation, paths, require, strict_int(parity.get("timeout", 1800), f"{path}: parity.timeout", 10, 14400))


def module_spec(module: str, entry: dict | None) -> ModuleSpec:
    """Defaults: a service module runs in its service dir with PYTHONPATH=src:tests and copies that service; any
    other module runs from the repo root and copies its own directory. Tests are never defaulted."""
    if not entry or not entry.get("tests"):
        raise UsageError(f"{module}: no tests mapped in the lane file (mutation.{module}.tests)")
    m = SERVICE_SRC.match(module)
    if m:
        workdir, copy, env = m.group(1), [m.group(1)], {"PYTHONPATH": "src:tests"}
    else:
        workdir, copy, env = ".", [str(PurePosixPath(module).parent)], {}
    name = f"mutation[{module}]"
    env_in = entry.get("env", env)
    if not isinstance(env_in, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env_in.items()):
        raise UsageError(f"{name}.env must map strings to strings")
    workdir_in = entry.get("workdir", workdir)
    if not isinstance(workdir_in, str) or not workdir_in:
        raise UsageError(f"{name}.workdir must be a path")
    return ModuleSpec(
        tests=str_list(entry["tests"], f"{name}.tests"), workdir=workdir_in,
        copy=str_list(entry.get("copy", copy), f"{name}.copy"), env=dict(env_in),
        deselect=str_list(entry.get("deselect", []), f"{name}.deselect", allow_empty=True),
        timeout=strict_int(entry.get("timeout", 300), f"{name}.timeout", MIN_MUTANT_TIMEOUT_S, 7200),
        deadline=strict_int(entry.get("deadline", 7200), f"{name}.deadline", 30, 86400),
    )


def validate_expect(expect: object, cid: str) -> dict:
    expect = as_object(expect, f"claim {cid}: expect")
    only_keys(expect, {"exit", "stdout", "contains", "regex"}, f"claim {cid}: expect")
    strict_int(expect.get("exit", 0), f"claim {cid}: expect.exit", 0, 255)
    if not any(k in expect for k in ("stdout", "contains", "regex")):
        raise UsageError(f"claim {cid}: expect needs an expected output (stdout, contains or regex)")
    if "stdout" in expect and not isinstance(expect["stdout"], str):
        raise UsageError(f"claim {cid}: expect.stdout must be a string")
    if "contains" in expect:
        str_list(expect["contains"], f"claim {cid}: expect.contains")
    if "regex" in expect:
        try:
            re.compile(expect["regex"])
        except (re.error, TypeError) as exc:
            raise UsageError(f"claim {cid}: expect.regex: {exc}") from exc
    return expect


def check_expect(expect: dict, exit_code: int | None, output: str) -> tuple[bool, str]:
    """(holds, why not). Output is compared with CRLF folded and surrounding whitespace stripped."""
    text = output.replace("\r\n", "\n")
    want_exit = expect.get("exit", 0)
    if exit_code != want_exit:
        return False, f"exit {exit_code}, expected {want_exit}"
    if "stdout" in expect and text.strip() != expect["stdout"].strip():
        return False, "output differs from expect.stdout"
    missing = [s for s in expect.get("contains", []) if s not in text]
    if missing:
        return False, f"output lacks {missing}"
    if "regex" in expect and not re.search(expect["regex"], text, re.MULTILINE):
        return False, "output does not match expect.regex"
    return True, ""


def parse_repros(data: object, path: str) -> list[dict]:
    entries = data.get("repros") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise UsageError(f"{path}: expected a non-empty {{\"repros\": [...]}}")
    seen, out = set(), []
    for i, e in enumerate(entries):
        e = as_object(e, f"{path}: repros[{i}]")
        only_keys(e, {"id", "finding", "files", "cmd", "marker", "expect_exit", "timeout"}, f"{path}: repros[{i}]")
        rid = e.get("id")
        if not isinstance(rid, str) or not rid or rid in seen:
            raise UsageError(f"{path}: repros[{i}] needs a unique id")
        seen.add(rid)
        marker = e.get("marker")
        if not isinstance(marker, str) or not marker.strip():
            raise UsageError(f"{path}: repro {rid}: marker must be a non-empty string")
        files = e.get("files")
        if not isinstance(files, list):
            raise UsageError(f"{path}: repro {rid}: files must be a list")
        pinned = []
        for f in files:
            f = as_object(f, f"{path}: repro {rid}: files")
            only_keys(f, {"path", "sha256", "as"}, f"{path}: repro {rid}: files")
            src, digest, rel = f.get("path"), f.get("sha256"), f.get("as")
            if not isinstance(src, str) or not src.startswith("/") or not isinstance(digest, str) \
                    or not SHA64.fullmatch(digest) or not isinstance(rel, str) or not rel \
                    or rel.startswith("/") or ".." in PurePosixPath(rel).parts:
                raise UsageError(f"{path}: repro {rid}: each file needs an absolute path, a sha256 and a relative 'as'")
            pinned.append({"path": src, "sha256": digest, "as": rel})
        out.append({"id": rid, "files": pinned, "cmd": as_argv(e.get("cmd"), f"repro {rid}: cmd"), "marker": marker,
                    "expect_exit": strict_int(e.get("expect_exit"), f"repro {rid}: expect_exit", 0, 255),
                    "timeout": strict_int(e.get("timeout", 600), f"repro {rid}: timeout", 1, 7200)})
    return out


def parse_claims(data: object, path: str) -> list[dict]:
    entries = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsageError(f"{path}: expected {{\"claims\": [...]}}")
    seen, out = set(), []
    for i, e in enumerate(entries):
        e = as_object(e, f"{path}: claims[{i}]")
        only_keys(e, {"id", "cmd", "expect", "can_fail", "timeout", "text", "target"}, f"{path}: claims[{i}]")
        cid = e.get("id")
        if not isinstance(cid, str) or not cid or cid in seen:
            raise UsageError(f"{path}: claims[{i}] needs a unique id")
        seen.add(cid)
        target = as_object(e.get("target"), f"claim {cid}: target")
        only_keys(target, {"path", "function", "lines"}, f"claim {cid}: target")
        lines = target.get("lines")
        if not isinstance(target.get("path"), str) or ("function" in target) == ("lines" in target) or \
                ("function" in target and not isinstance(target["function"], str)) or \
                (lines is not None and not (isinstance(lines, list) and len(lines) == 2
                                            and 1 <= strict_int(lines[0], "lo", 1, 10**7)
                                            <= strict_int(lines[1], "hi", 1, 10**7))):
            raise UsageError(f"claim {cid}: target needs a path and either a function or lines [lo, hi]")
        proof = as_object(e.get("can_fail"), f"claim {cid}: can_fail")
        only_keys(proof, {"planted"}, f"claim {cid}: can_fail (the proof always runs the claim's own command "
                                      "against a planted patch)")
        if not isinstance(proof.get("planted"), str) or not proof["planted"]:
            raise UsageError(f"claim {cid}: can_fail.planted must be a path in the head commit")
        out.append({"id": cid, "cmd": as_argv(e.get("cmd"), f"claim {cid}: cmd"),
                    "expect": validate_expect(e.get("expect"), cid), "target": target, "planted": proof["planted"],
                    "timeout": strict_int(e.get("timeout", 600), f"claim {cid}: timeout", 1, 7200)})
    return out


# ------------------------------------------------------------------------------------------------ scoring


def score_module(report: dict, harness_exit: int, bar: float) -> dict:
    """Raw score (listed equivalents counted as survivors) and the score with equivalents removed (held to the
    bar). Any harness failure, incomplete run, changed target or errored mutant fails the module; equivalents must
    be strictly fewer than half of the survivors."""
    c = {k: int(report.get("counts", {}).get(k, 0)) for k in ("killed", "survived", "timeout", "error",
                                                                 "equivalent")}
    detected = c["killed"] + c["timeout"]
    judged = detected + c["survived"]
    raw = round(detected / (judged + c["equivalent"]), 4) if judged + c["equivalent"] else None
    adjusted = round(detected / judged, 4) if judged else None
    reasons = []
    if harness_exit != 0:
        listed = "; ".join(report.get("failures") or []) or "see output"
        reasons.append(f"mutation harness exit {harness_exit}: {listed}")
    if not report.get("complete", False):
        reasons.append("the harness report is incomplete")
    if not report.get("target_unchanged", False):
        reasons.append("the target changed during the run")
    if c["error"]:
        reasons.append(f"{c['error']} mutant(s) ended in error (the test command crashed): investigate")
    if judged and Fraction(detected, judged) < Fraction(str(bar)):
        reasons.append(f"score without equivalents {adjusted} is below the bar {bar}")
    if c["equivalent"] and not judged:
        reasons.append("every mutant on the changed lines is listed as equivalent")
    if c["equivalent"] and c["equivalent"] * 2 >= c["equivalent"] + c["survived"]:
        reasons.append(f"{c['equivalent']} of {c['equivalent'] + c['survived']} survivors are listed as equivalent "
                       "(half or more)")
    survivors = [{k: r.get(k) for k in ("id", "line", "operator", "original", "replacement", "status")}
                 for r in report.get("results", [])
                 if r.get("status") != "killed" and not (r.get("marked_equivalent") and r.get("status") == "survived")]
    status = "fail" if reasons else ("no-mutants" if adjusted is None else "pass")
    return {"counts": c, "score_raw": raw, "score_without_equivalents": adjusted, "bar": bar, "status": status,
            "reasons": reasons, "not_killed": survivors}


def exit_code_for(failed_kinds: Sequence[str]) -> int:
    code = 0
    for k in set(failed_kinds):
        code |= EXIT_BITS[k]
    return code


# ------------------------------------------------------------------------------------------------ context


@dataclass
class Ctx:
    args: argparse.Namespace
    repo: Path
    lane_name: str
    main: str
    base: str
    base_source: str
    head: str
    kinds: list[str]
    files: list[str]
    lines: dict[str, list[tuple[int, int]]]
    bars: Bars
    scope: dict[str, str]
    lane: Lane | None
    equivalents: dict[str, dict[str, dict]]
    repros: list[dict] | None
    claims: list[dict] | None
    runner: Runner
    work: Path
    harness: Path | None = None
    code_harness: Path | None = None
    tools: dict[str, str | None] = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)
    trees: list[Path] = field(default_factory=list)


@contextlib.contextmanager
def head_tree(ctx: Ctx, name: str) -> Iterator[Path]:
    """A fresh detached worktree of the head commit, removed afterwards."""
    path = ctx.work / name
    git(ctx.repo, "worktree", "add", "--detach", "--quiet", str(path), ctx.head)
    ctx.trees.append(path)
    ctx.runner.sanitize.insert(0, (str(path), "<tree>"))
    try:
        yield path
    finally:
        remove_tree(ctx, path)


def remove_tree(ctx: Ctx, path: Path) -> None:
    git(ctx.repo, "worktree", "remove", "--force", str(path), check=False)
    shutil.rmtree(path, ignore_errors=True)
    git(ctx.repo, "worktree", "prune", check=False)
    if path in ctx.trees:
        ctx.trees.remove(path)


def pinned_tool(ctx: Ctx, name: str, path: str, digest: str) -> str | None:
    """An absolute path whose bytes match the pin, or None (that part does not run; the report is incomplete)."""
    p = Path(path)
    if p.is_absolute() and p.is_file() and sha256_bytes(p.read_bytes()) == digest:
        return path
    ctx.incomplete.append(f"{name}: {path} is missing or differs from its sha256 pin {digest[:12]}")
    return None


def resolve_harness(ctx: Ctx) -> None:
    data = show(ctx.repo, HARNESS_COMMIT, "devtools/mutation_harness.py")
    if data is None or sha256_bytes(data) != HARNESS_SHA256:
        ctx.incomplete.append(f"mutation harness at {HARNESS_COMMIT[:7]} is missing or differs from its sha256 pin "
                              f"(git fetch origin {HARNESS_COMMIT})")
        return
    ctx.harness = ctx.work / "mutation_harness.py"
    ctx.harness.write_bytes(data)


def resolve_code_harness(ctx: Ctx) -> None:
    d = ctx.work / "code-harness"
    d.mkdir()
    for name, digest in CODE_HARNESS_FILES.items():
        data = show(ctx.repo, CODE_HARNESS_COMMIT, f"devtools/{name}")
        if data is None or sha256_bytes(data) != digest:
            ctx.incomplete.append(f"code harness: devtools/{name} at {CODE_HARNESS_COMMIT[:7]} is missing or differs "
                                  "from its sha256 pin")
            return
        (d / name).write_bytes(data)
    ctx.code_harness = d


def lane_input(repo: Path, head: str, lane: str, name: str, parse: object) -> object:
    path = f"docs/rr/{lane}/{name}"
    data = show_json(repo, head, path)
    return None if data is None else parse(data, path)


def prepare(args: argparse.Namespace, work: Path) -> Ctx:
    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        raise UsageError(f"--repo {args.repo} is not a git checkout")
    if not LANE_RE.fullmatch(args.lane):
        raise UsageError(f"--lane {args.lane!r}: lane names are lowercase letters, digits and dashes")
    kinds = list(KINDS)
    incomplete = []
    if args.only is not None:
        kinds = [k.strip() for k in args.only.split(",") if k.strip()]
        if not kinds or any(k not in KINDS for k in kinds):
            raise UsageError(f"--only {args.only!r}: known kinds are {list(KINDS)}")
        incomplete.append(f"--only {','.join(kinds)}: the other checks did not run")
    head = resolve(repo, "HEAD")
    main = remote_main(repo, work)
    lanes = parse_lanes(show_json(repo, main, LANES_FILE) or {"schema": LANES_SCHEMA, "lanes": {}}, LANES_FILE)
    if args.lane in lanes:
        base, source = lanes[args.lane], f"{LANES_FILE} on main"
        if git(repo, "cat-file", "-t", base, check=False).strip() != "commit" or \
                git(repo, "merge-base", base, head, check=False).strip() != base:
            raise UsageError(f"lane {args.lane}: main's base {base[:12]} is not an ancestor of HEAD {head[:12]}")
    else:
        base, source = git(repo, "merge-base", main, head).strip(), "merge-base with main"
    if args.base is not None and resolve(repo, args.base) != base:
        raise UsageError(f"--base {args.base} is not lane {args.lane}'s base {base[:12]} ({source}): refused")
    files = changed_files(repo, base, head)
    py = [f for f in files if f.endswith(".py")]
    diff = git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--text", "--unified=0", "-M", base, head,
               "--", *py) if py else ""
    bars_data = show_json(repo, main, BARS_FILE)
    scope_data = show_json(repo, main, SCOPE_FILE)
    ctx = Ctx(args=args, repo=repo, lane_name=args.lane, main=main, base=base, base_source=source, head=head,
              kinds=kinds, files=files, lines=parse_changed_lines(diff),
              bars=parse_bars(bars_data, BARS_FILE) if bars_data is not None else Bars([], []),
              scope=parse_scope(scope_data, SCOPE_FILE) if scope_data is not None else {},
              lane=lane_input(repo, head, args.lane, "lane.json", parse_lane),
              equivalents=lane_input(repo, head, args.lane, "equivalents.json", parse_equivalents) or {},
              repros=lane_input(repo, head, args.lane, "repros.json", parse_repros),
              claims=lane_input(repo, head, args.lane, "claims.json", parse_claims),
              runner=Runner(args.lock, args.lock_timeout, args.nice, [(str(work), "<work>"), (args.lock, "<lock>")]),
              work=work, incomplete=incomplete)
    for f in files:
        if "src" in PurePosixPath(f).parts[:-1] and not f.endswith(".py") and f not in ctx.scope:
            ctx.incomplete.append(f"{f}: a production file under src/ that mutation cannot test (main's "
                                  f"{SCOPE_FILE} does not list it)")
    if "mutation" in kinds:
        resolve_harness(ctx)
    if "lint" in kinds:
        resolve_code_harness(ctx)
        ctx.tools = {"ruff": pinned_tool(ctx, "ruff", RUFF_PATH, RUFF_SHA256),
                     "gitleaks": pinned_tool(ctx, "gitleaks", GITLEAKS_PATH, GITLEAKS_SHA256)}
    return ctx


# ------------------------------------------------------------------------------------------------ mutation


def production_modules(ctx: Ctx) -> list[str]:
    return [f for f in ctx.files if is_production(f, ctx.scope)]


def check_mutation(ctx: Ctx) -> dict:
    modules = production_modules(ctx)
    reasons = [f"equivalents listed for {m}, which this diff has not changed"
               for m in sorted(ctx.equivalents) if m not in modules]
    result: dict = {"status": "pass", "modules": {}, "reasons": reasons, "seed": MUTATION_SEED,
                    "cap_per_module": MUTATION_CAP, "harness": {"commit": HARNESS_COMMIT, "sha256": HARNESS_SHA256}}
    if modules and ctx.harness is None:
        reasons.append("the pinned mutation harness is not available: nothing was mutated")
    elif modules:
        with head_tree(ctx, "tree-mutation") as tree:
            for module in modules:
                result["modules"][module] = run_local_mutation(ctx, tree, module)
    bad = sorted(m for m, r in result["modules"].items() if r["status"] == "fail")
    reasons += [f"{m}: {'; '.join(result['modules'][m]['reasons'])}" for m in bad]
    if reasons:
        result["status"] = "fail"
    return result


def load_harness_module(path: Path) -> object:
    spec = importlib.util.spec_from_file_location("preflight_pinned_harness", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def check_equivalents(ctx: Ctx, tree: Path, module: str, listed: dict[str, dict]) -> tuple[dict, list, list]:
    """Differential check: each listed equivalent's input command runs on the original and on the mutant (built with
    the pinned harness's own generate/apply_mutant); any difference in exit code or output refuses it."""
    accepted, rows, reasons = {}, [], []
    harness = load_harness_module(ctx.harness)
    source = (tree / module).read_bytes()
    by_id = {m.id: m for m in harness.generate(source, module).mutants}
    for mid, entry in sorted(listed.items()):
        mutant = by_id.get(mid)
        if mutant is None:
            reasons.append(f"equivalent {mid} is not a mutant of {module} at head")
            continue
        with head_tree(ctx, "tree-equivalent") as mtree:
            (mtree / module).write_bytes(harness.apply_mutant(source, mutant))
            runs = [ctx.runner.run(entry["inputs"], cwd=t, timeout=TOOL_TIMEOUT_S) for t in (tree, mtree)]
        seen = [(r.exit_code, ctx.runner.clean(TIMING.sub("", r.output)), r.error, r.timed_out) for r in runs]
        if any(s[2] or s[3] for s in seen):
            reasons.append(f"equivalent {mid}: the differential input command did not run to completion")
        elif seen[0] != seen[1]:
            reasons.append(f"equivalent {mid}: observable difference between original and mutant on its inputs "
                           f"(exit {seen[0][0]} vs {seen[1][0]}): not equivalent")
        else:
            accepted[mid] = entry["reason"]
            rows.append({"id": mid, "reason": entry["reason"], "differential": "no observable difference",
                         "inputs": [ctx.runner.clean(a) for a in entry["inputs"]]})
    return accepted, rows, reasons


def neutral_probe(ctx: Ctx, module: str, spec: ModuleSpec, test_cmd: list[str]) -> str | None:
    """The mapped tests must pass when the target only gains an unused name (a name the commit cannot predict).
    Tests that fail on that react to the source text (a hash, a snapshot), not to behaviour: their kills prove
    nothing, so the module fails."""
    name = "_preflight_neutral_" + sha256_bytes(f"{ctx.head}:{module}".encode())[:12]
    with head_tree(ctx, "tree-neutral") as tree:
        target = tree / module
        target.write_bytes(target.read_bytes() + f"\n\n{name} = None  # preflight: behaviour-neutral probe\n".encode())
        r = ctx.runner.run(test_cmd, cwd=tree / spec.workdir, timeout=spec.timeout, env=spec.env)
    if r.exit_code == 0:
        return None
    why = r.error or ("timed out" if r.timed_out else f"exit {r.exit_code}")
    return (f"the mapped tests fail ({why}) when the target only gains an unused name: they react to the source "
            "text, not to behaviour, so their kills prove nothing")


def run_local_mutation(ctx: Ctx, tree: Path, module: str) -> dict:
    kind, bar, why = classify(ctx.bars, module)
    lines = ctx.lines.get(module, [])
    rec: dict = {"mode": "local", "kind": kind, "bar": bar, "bar_reason": why, "lines": [list(r) for r in lines]}
    try:
        if ctx.lane is None:
            raise UsageError(f"docs/rr/{ctx.lane_name}/lane.json is not in the head commit")
        spec = module_spec(module, ctx.lane.mutation.get(module))
    except UsageError as exc:
        rec.update(status="fail", reasons=[str(exc)])
        return rec
    out = ctx.work / "mutation" / re.sub(r"[^A-Za-z0-9]+", "_", module)
    out.mkdir(parents=True, exist_ok=True)
    accepted, rec["equivalents"], eq_reasons = check_equivalents(ctx, tree, module, ctx.equivalents.get(module, {}))
    test_cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--tb=line", *spec.tests,
                *(f"--deselect={d}" for d in spec.deselect)]
    argv = [sys.executable, "-I", str(ctx.harness), "run", "--root", str(tree)]
    for c in spec.copy:
        argv += ["--copy", c]
    argv += ["--target", module, "--workdir", spec.workdir, "--test-cmd", shlex.join(test_cmd)]
    for k, v in sorted(spec.env.items()):
        argv += ["--env", f"{k}={v}"]
    # run scope: preflight already holds the shared lock, so the harness gets a private lock and cannot wait for itself
    harness_lock = str(out / "private.lock") if ctx.runner.held else ctx.runner.lock
    argv += ["--timeout", str(spec.timeout), "--max-mutants", str(MUTATION_CAP), "--seed", str(MUTATION_SEED),
             "--lock", harness_lock, "--lock-timeout", f"{ctx.runner.lock_timeout:g}",
             "--nice", str(ctx.runner.nice), "--report", str(out / "report.json"),
             "--summary", str(out / "summary.txt")]
    for lo, hi in lines:
        argv += ["--lines", f"{lo}-{hi}"]
    if accepted:
        eq_file = out / "equivalents.json"
        eq_file.write_text(json.dumps({"equivalents": [{"id": i, "reason": r} for i, r in sorted(accepted.items())]}),
                           encoding="utf-8")
        argv += ["--equivalents", str(eq_file)]
    rec["harness_argv"] = [ctx.runner.clean(a) for a in argv]
    neutral = neutral_probe(ctx, module, spec, test_cmd)
    if neutral:
        rec.update(status="fail", reasons=[neutral, *eq_reasons])
        return rec
    progress(f"mutation: {module} ({kind}, bar {bar}), lines {lines}")
    res = ctx.runner.run(argv, cwd=tree, timeout=spec.deadline, locked=False)
    report_path = out / "report.json"
    if res.timed_out or res.error or not report_path.is_file():
        why_not = res.error or (f"overall deadline {spec.deadline} s exceeded" if res.timed_out
                                else f"harness exit {res.exit_code}, no report")
        rec.update(status="fail", reasons=[why_not, *eq_reasons], output_tail=ctx.runner.clean(tail(res.output)))
        return rec
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rec.update(score_module(report, res.exit_code, bar))
    rec["reasons"] += eq_reasons
    rec["reasons"] += [f"equivalent {r['id']} was {r['status']}" for r in report.get("results", [])
                       if r.get("marked_equivalent") and r.get("status") != "survived"]
    if report.get("seed") != MUTATION_SEED or report.get("max_mutants") != MUTATION_CAP:
        rec["reasons"].append("the harness did not run with seed 1 / cap 40")
    baseline = (report.get("baseline") or {}).get("seconds")
    if rec["counts"]["timeout"] and not (isinstance(baseline, (int, float))
                                         and baseline * TIMEOUT_BASELINE_FACTOR <= spec.timeout):
        rec["reasons"].append(f"{rec['counts']['timeout']} mutant(s) timed out with a per-mutant timeout of "
                              f"{spec.timeout} s, under {TIMEOUT_BASELINE_FACTOR}x the baseline run ({baseline} s): "
                              "timeouts would count as kills")
    if rec["reasons"]:
        rec["status"] = "fail"
        rec["output_tail"] = ctx.runner.clean(tail(res.output))
    return rec


# ------------------------------------------------------------------------------------------------ lint


def check_lint(ctx: Ctx) -> dict:
    res: dict = {}
    py = [f for f in ctx.files if f.endswith(".py")]
    with head_tree(ctx, "tree-lint") as tree:
        ruff = ctx.tools.get("ruff")
        if ruff is None:
            res["ruff"] = {"status": "not run", "detail": "the pinned ruff is not available"}
        elif py:
            r = ctx.runner.run([ruff, *RUFF_ARGS, *py], cwd=tree, timeout=TOOL_TIMEOUT_S, locked=False)
            res["ruff"] = tool_status(ctx, r, f"ruff {' '.join(RUFF_ARGS)} <{len(py)} changed .py files>")
        else:
            res["ruff"] = {"status": "pass", "detail": "no Python file changed"}
        res["code_harness"] = run_code_harness(ctx, tree)
        res["gitleaks"] = run_gitleaks(ctx, tree)
    failed = [k for k in ("ruff", "code_harness", "gitleaks") if res[k]["status"] == "fail"]
    res["status"] = "fail" if failed else "pass"
    res["reasons"] = [f"{k}: {res[k].get('detail', '')}".strip() for k in failed]
    return res


def tool_status(ctx: Ctx, r: Result, command: str) -> dict:
    if r.error or r.timed_out:
        return {"status": "fail", "command": command, "detail": r.error or "timed out"}
    if r.exit_code == 0:
        return {"status": "pass", "command": command}
    detail = "findings" if r.exit_code == 1 else f"could not run (exit {r.exit_code})"
    return {"status": "fail", "command": command, "detail": detail, "output_tail": ctx.runner.clean(tail(r.output))}


def run_code_harness(ctx: Ctx, tree: Path) -> dict:
    """As Lane CI's lane-code-harness job: pinned trust inputs installed only where the lane has none; a lane copy
    that differs from the pin fails."""
    d = ctx.code_harness
    if d is None:
        return {"status": "not run", "detail": "the pinned code harness is not available"}
    problems = []
    for name in CODE_HARNESS_TRUST_INPUTS:
        pinned, lane = d / name, tree / "devtools" / name
        if lane.is_symlink():
            problems.append(f"devtools/{name} is a symlink")
        elif lane.exists():
            if lane.read_bytes() != pinned.read_bytes():
                problems.append(f"devtools/{name} differs from the pinned harness copy")
        else:
            lane.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pinned, lane)
    if problems:
        return {"status": "fail", "detail": "; ".join(problems)}
    env = {k: v for k, v in os.environ.items() if k != "MODERN_CODE_CI"} | {"PYTHONDONTWRITEBYTECODE": "1"}
    argv = [sys.executable, "-I", str(d / "modern_code_check.py"), "check", "--repo", str(tree), "--allowlist",
            str(d / "modern_code_allowlist.json"), "--base", ctx.base, "--strict-allowlist"]
    r = ctx.runner._spawn(argv, tree, TOOL_TIMEOUT_S, env)
    return tool_status(ctx, r, f"modern_code_check.py check --base {ctx.base[:12]} --strict-allowlist "
                               f"(pin {CODE_HARNESS_COMMIT[:7]})")


def run_gitleaks(ctx: Ctx, tree: Path) -> dict:
    gl = ctx.tools.get("gitleaks")
    if gl is None:
        return {"status": "not run", "detail": "the pinned gitleaks is not available"}
    cfg = ["--config", str(tree / ".gitleaks.toml")] if (tree / ".gitleaks.toml").is_file() else []
    flags = ["--no-banner", "--redact", "--exit-code", "1", *cfg]
    r = ctx.runner.run([gl, "git", *flags, f"--log-opts={ctx.base}..{ctx.head}", str(ctx.repo)], cwd=tree,
                       timeout=TOOL_TIMEOUT_S, locked=False)
    s = tool_status(ctx, r, f"gitleaks git --log-opts={ctx.base[:12]}..{ctx.head[:12]}")
    if s["status"] != "pass":
        return s
    r = ctx.runner.run([gl, "dir", *flags, str(tree)], cwd=tree, timeout=TOOL_TIMEOUT_S, locked=False)
    s = tool_status(ctx, r, "gitleaks dir <head tree>")
    return s if s["status"] != "pass" else {"status": "pass", "command": "gitleaks git (commits) + dir (head tree)"}


# ------------------------------------------------------------------------------------------------ repro, claims


def check_repro(ctx: Ctx) -> dict:
    if ctx.repros is None:
        return {"status": "not provided", "repros": [], "reasons": []}
    rows = []
    for e in ctx.repros:
        row = {"id": e["id"], "marker": e["marker"], "expect_exit": e["expect_exit"], "exit_code": None}
        rows.append(row)
        for f in e["files"]:
            p = Path(f["path"])
            if not p.is_file():
                row["status"] = f"missing file {f['path']}"
            elif sha256_bytes(p.read_bytes()) != f["sha256"]:
                row["status"] = f"sha256 of {f['path']} differs from the pin"
        if "status" in row:
            continue
        with head_tree(ctx, f"tree-repro-{len(rows)}") as tree:
            for f in e["files"]:
                dest = tree / REPRO_DIR / f["as"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f["path"], dest)
            r = ctx.runner.run(e["cmd"], cwd=tree, timeout=e["timeout"])
        row["exit_code"] = r.exit_code
        if r.error:
            row.update(status="could not run", detail=r.error)
        elif r.timed_out:
            row["status"] = "timeout"
        elif e["marker"] in r.output:
            row["status"] = "marker present"
        elif r.exit_code != e["expect_exit"]:
            row["status"] = "unexpected exit"
        else:
            row["status"] = "gone"
        if row["status"] != "gone":
            row["output_tail"] = ctx.runner.clean(tail(r.output))
    bad = [r for r in rows if r["status"] != "gone"]
    return {"status": "fail" if bad else "pass", "repros": rows,
            "reasons": [f"repro {r['id']}: {r['status']}" for r in bad]}


def check_claims(ctx: Ctx) -> dict:
    if ctx.claims is None:
        return {"status": "not provided", "claims": [], "reasons": []}
    rows = []
    with head_tree(ctx, "tree-claims") as tree:
        for c in ctx.claims:
            row: dict = {"id": c["id"], "cmd": [ctx.runner.clean(a) for a in c["cmd"]], "target": c["target"]}
            r = ctx.runner.run(c["cmd"], cwd=tree, timeout=c["timeout"])
            holds, why = (False, r.error or "timed out") if (r.error or r.timed_out) else \
                check_expect(c["expect"], r.exit_code, r.output)
            row["claim"] = "holds" if holds else f"does not hold: {why}"
            if not holds:
                row["output_tail"] = ctx.runner.clean(tail(r.output))
            row["proof"] = run_proof(ctx, c)
            row["status"] = "pass" if holds and row["proof"]["status"] == "fails as required" else "fail"
            rows.append(row)
    bad = [r for r in rows if r["status"] != "pass"]
    return {"status": "fail" if bad else "pass", "claims": rows,
            "reasons": [f"claim {r['id']}: {r['claim']}; can_fail: {r['proof']['status']}" for r in bad]}


def proof_refusal(ctx: Ctx, claim: dict, patch: str) -> str | None:
    """Why a planted patch is not a proof of this claim, or None: it must change only lines inside the claim's target
    (a function or line range of one production file at head), and add, delete or rename nothing."""
    target = claim["target"]
    path = target["path"]
    if not is_production(path, ctx.scope):
        return f"target {path} is not production code: refused"
    files = patch_files(patch)
    if not files or any(old is None or new is None or old != new for old, new in files) or \
            any(line.startswith(PATCH_REFUSED_LINES) for line in patch.splitlines()):
        return "planted patch adds, deletes or renames files (or changes modes): refused"
    others = sorted({old for old, _ in files if old != path})
    if others:
        return f"planted patch touches {others}, not only the target {path}: refused"
    source = show(ctx.repo, ctx.head, path)
    if source is None:
        return f"target {path} is not in the head commit"
    span = function_span(source.decode("utf-8", "replace"), target["function"]) if "function" in target \
        else tuple(target["lines"])
    if span is None:
        return f"no function {target['function']} in {path}"
    outside = [n for n in patch_old_lines(patch) if not span[0] <= n <= span[1]]
    if outside:
        return f"planted patch changes lines {outside} outside the target {path}:{span[0]}-{span[1]}: refused"
    return None


def run_proof(ctx: Ctx, claim: dict) -> dict:
    info = {"planted": claim["planted"]}
    data = show(ctx.repo, ctx.head, claim["planted"])
    if data is None:
        return info | {"status": f"planted patch {claim['planted']} is not in the head commit"}
    refusal = proof_refusal(ctx, claim, data.decode("utf-8", "replace"))
    if refusal:
        return info | {"status": refusal}
    patch_file = ctx.work / f"planted-{re.sub(r'[^A-Za-z0-9]+', '_', claim['id'])}.patch"
    patch_file.write_bytes(data)
    with head_tree(ctx, "tree-planted") as planted:
        chk = ctx.runner.run(["git", "apply", "--check", str(patch_file)], cwd=planted, timeout=GIT_TIMEOUT_S,
                             locked=False)
        if chk.exit_code != 0:
            return info | {"status": "planted change does not apply", "detail": ctx.runner.clean(tail(chk.output))}
        ctx.runner.run(["git", "apply", str(patch_file)], cwd=planted, timeout=GIT_TIMEOUT_S, locked=False)
        r = ctx.runner.run(claim["cmd"], cwd=planted, timeout=claim["timeout"])
    if r.error or r.timed_out:
        return info | {"status": "could not run" if r.error else "timed out (inconclusive)", "detail": r.error}
    holds, why = check_expect(claim["expect"], r.exit_code, r.output)
    return info | ({"status": "still holds (cannot fail)"} if holds else {"status": "fails as required", "detail": why})


# ------------------------------------------------------------------------------------------------ parity


def check_parity(ctx: Ctx) -> dict:
    lane = ctx.lane or Lane({}, None, False, 1800)
    declared = lane.parity_paths is not None
    paths = list(lane.parity_paths) if declared else sorted({m.group(1) for f in ctx.files
                                                              if (m := SERVICE_DIR.match(f))})
    require = ctx.args.require_parity or lane.parity_require or declared
    rows = []
    if paths:
        with head_tree(ctx, "tree-parity") as tree:
            for p in paths:
                d = tree / p
                if not d.is_dir():
                    rows.append({"path": p, "status": "fail", "detail": "path does not exist at head"})
                    continue
                argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", PARITY_MARKER]
                if (d / "tests").is_dir():
                    argv.append("tests")
                env = {"PYTHONPATH": "src:tests"} if SERVICE_DIR.match(p + "/") else {}
                r = ctx.runner.run(argv, cwd=d, timeout=lane.parity_timeout, env=env)
                row = {"path": p, "exit_code": r.exit_code}
                if r.error or r.timed_out:
                    row.update(status="fail", detail=r.error or "timed out")
                elif r.exit_code == 0:
                    last = r.output.strip().splitlines()[-1]
                    row.update(status="pass", summary=TIMING.sub("", ctx.runner.clean(last)))
                elif r.exit_code == 5:
                    row.update(status="absent", detail=f"no test marked {PARITY_MARKER}")
                else:
                    row.update(status="fail", output_tail=ctx.runner.clean(tail(r.output)))
                rows.append(row)
    reasons = [f"{r['path']}: {r.get('detail') or 'parity tests failed'}" for r in rows if r["status"] == "fail"]
    if require:
        reasons += [f"{r['path']}: no {PARITY_MARKER} test, but parity is required" for r in rows
                    if r["status"] == "absent"]
        if not rows:
            reasons.append("parity is required but no path to run it in")
    status = "fail" if reasons else "pass" if any(r["status"] == "pass" for r in rows) else "absent"
    return {"status": status, "marker": PARITY_MARKER, "required": require, "paths": rows, "reasons": reasons}


# ------------------------------------------------------------------------------------------------ report


CHECKS = {"mutation": check_mutation, "lint": check_lint, "repro": check_repro, "claims": check_claims,
          "parity": check_parity}


def build_report(ctx: Ctx) -> dict:
    """Run the selected checks; with --lock-scope run, under one hold of the suite lock (a lock not obtained in
    --lock-timeout fails every selected check)."""
    if ctx.args.lock_scope != "run":
        return assemble(ctx, None)
    try:
        with SuiteLock(ctx.runner.lock, ctx.runner.lock_timeout):
            ctx.runner.held = True
            return assemble(ctx, None)
    except LockTimeout as exc:
        return assemble(ctx, str(exc))
    finally:
        ctx.runner.held = False


def assemble(ctx: Ctx, lock_error: str | None) -> dict:
    checks: dict = {}
    for kind in KINDS:
        if kind not in ctx.kinds:
            checks[kind] = {"status": "skipped", "reasons": []}
        elif lock_error:
            checks[kind] = {"status": "fail", "reasons": [lock_error]}
        else:
            progress(f"{kind} ...")
            checks[kind] = CHECKS[kind](ctx)
    for m, r in sorted(checks["mutation"].get("modules", {}).items()):
        if r.get("status") == "no-mutants" and r.get("lines"):
            ctx.incomplete.append(f"{m}: changed lines but no mutant on them (mutation did not test this change)")
    failures = [{"kind": k, "detail": r} for k in KINDS if checks[k]["status"] == "fail" for r in checks[k]["reasons"]]
    failed = sorted({f["kind"] for f in failures})
    return {
        "schema": REPORT_SCHEMA, "tool": "devtools/preflight.py", "lane": ctx.lane_name, "main": ctx.main,
        "base": ctx.base, "base_source": ctx.base_source, "head": ctx.head,
        "complete": not ctx.incomplete, "incomplete_reasons": ctx.incomplete, "changed_files": ctx.files,
        "non_production": {f: ctx.scope[f] for f in ctx.files if f in ctx.scope},
        "checks": checks, "failures": failures, "failed_kinds": failed,
        "exit_code": exit_code_for(failed) | (EXIT_INCOMPLETE if ctx.incomplete else 0), "exit_bits": EXIT_BITS,
    }


def render_markdown(rep: dict) -> str:
    verdict = "PASS" if rep["exit_code"] == 0 else "FAIL"
    lines = [f"# Preflight {rep['head'][:12]} lane {rep['lane']} (base {rep['base'][:12]}, {rep['base_source']}): "
             f"{verdict}, exit {rep['exit_code']}", ""]
    if not rep["complete"]:
        lines += [f"**NOT VALID FOR HAND-BACK:** {'; '.join(rep['incomplete_reasons'])}", ""]
    c = rep["checks"]
    lines += ["| check | status |", "|---|---|", *(f"| {k} | {c[k]['status']} |" for k in KINDS), ""]
    if c["mutation"].get("modules"):
        lines += ["Mutation (seed 1, cap 40, changed lines only):", "",
                  "| module | kind | bar | raw | without equivalents | status |", "|---|---|---|---|---|---|"]
        lines += [f"| {m} | {r.get('kind')} | {r.get('bar')} | {r.get('score_raw')} | "
                  f"{r.get('score_without_equivalents')} | {r['status']} |"
                  for m, r in sorted(c["mutation"]["modules"].items())]
        lines.append("")
    if "ruff" in c["lint"]:
        lines += [f"Lint: ruff {c['lint']['ruff']['status']}; 2026 code harness {c['lint']['code_harness']['status']}; "
                  f"gitleaks {c['lint']['gitleaks']['status']}.", ""]
    if c["repro"].get("repros"):
        gone = sum(1 for r in c["repro"]["repros"] if r["status"] == "gone")
        lines += [f"Repros: {gone}/{len(c['repro']['repros'])} break markers gone.", ""]
    if c["claims"].get("claims"):
        ok = sum(1 for r in c["claims"]["claims"] if r["status"] == "pass")
        lines += [f"Claims: {ok}/{len(c['claims']['claims'])} hold with a can-fail proof.", ""]
    if rep["failures"]:
        lines += ["Failures:", *(f"- {f['kind']}: {f['detail']}" for f in rep["failures"]), ""]
    lines.append("Exit bits: " + ", ".join(f"{k} {v}" for k, v in EXIT_BITS.items())
                 + f", incomplete {EXIT_INCOMPLETE}; 2 usage error.")
    return "\n".join(lines) + "\n"


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------ CLI


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0], allow_abbrev=False)
    p.add_argument("--lane", required=True, help="the lane name; its inputs are docs/rr/<lane>/ in the head commit")
    p.add_argument("--repo", default=".", help="the git checkout (default: current directory); HEAD is judged")
    p.add_argument("--base", help="optional assertion of the lane base: any other commit is refused")
    p.add_argument("--require-parity", action="store_true", help="a missing switch-off parity test fails")
    p.add_argument("--only", help=f"comma list of {','.join(KINDS)} (the report is then not valid for hand-back)")
    p.add_argument("--out", help="output directory (default $TMPDIR/preflight-<head12>)")
    p.add_argument("--lock", default=DEFAULT_LOCK, help="shared suite lock")
    p.add_argument("--lock-timeout", type=float, default=7200.0, help="seconds to wait for the lock per command")
    p.add_argument("--nice", type=int, default=10)
    p.add_argument("--lock-scope", choices=("per-command", "run"), default="per-command",
                   help="per-command: take the suite lock around each command; run: take it once for the whole run")
    return p


def on_sigterm(signum: int, frame: object) -> None:
    """SIGTERM (e.g. from ``timeout``) unwinds normally, so the temporary worktrees are removed."""
    raise SystemExit(128 + signum)


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.lock_timeout <= 0:
        print("preflight: --lock-timeout must be > 0", file=sys.stderr)
        return EXIT_USAGE
    work = Path(tempfile.mkdtemp(prefix="preflight-"))
    ctx: Ctx | None = None
    main_thread = threading.current_thread() is threading.main_thread()
    previous_term = signal.signal(signal.SIGTERM, on_sigterm) if main_thread else None
    try:
        ctx = prepare(args, work)
        report = build_report(ctx)
    except UsageError as exc:
        print(f"preflight: {exc}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        for t in list(ctx.trees if ctx else []):
            remove_tree(ctx, t)
        shutil.rmtree(work, ignore_errors=True)
        if main_thread:
            signal.signal(signal.SIGTERM, previous_term)
    out = Path(args.out) if args.out else Path(tempfile.gettempdir()) / f"preflight-{report['head'][:12]}"
    out.mkdir(parents=True, exist_ok=True)
    write_atomic(out / "preflight-report.json", json.dumps(report, indent=2, sort_keys=True) + "\n")
    md = render_markdown(report)
    write_atomic(out / "preflight-report.md", md)
    sys.stdout.write(md)
    print(f"preflight: wrote {out / 'preflight-report.json'} and {out / 'preflight-report.md'}", file=sys.stderr)
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
