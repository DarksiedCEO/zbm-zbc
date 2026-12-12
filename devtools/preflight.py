#!/usr/bin/env python3
"""Preflight: the falcon pre-check (falcon doctrine, section 3) as a deterministic script. Not an AI judgement.

    python3 devtools/preflight.py --base 87e98a58 --head HEAD --lane docs/rr/<lane>/preflight-lane.json \\
        [--equivalents FILE] [--repros DIR --markers FILE] [--claims FILE] [--out DIR]

Every check runs on a fresh temporary git worktree of the HEAD commit (never on the engineer's working tree), so
only committed code is judged. Checks (docs/rr/preflight.md has the file formats):

  mutation  Changed lines are ``git diff -U0 <merge-base(base, head)> <head>``. Every changed non-test Python module
            gets one run of Lane M's mutation harness, pinned to commit HARNESS_COMMIT and its sha256 (the same pin
            as the Lane CI workflow): ``--lines`` = the changed ranges, ``--seed 1``, ``--max-mutants 40``, the
            tests the lane file maps to the module. Bar: 0.80 for money modules, 0.70 for modules listed as not
            money in devtools/preflight_money_modules.json; a module listed nowhere is money. The raw score counts
            listed equivalents as survivors; the score with equivalents removed is the one held to the bar.
            ``--mutation-remote AGENT`` delegates to remote_test.sh's MUTATION mode instead (service src modules
            only; that mode has no line scoping and no equivalents input, so its whole-module sample is filtered
            to the changed lines here and equivalents are applied here).
  lint      ruff (the brief's command), the 2026 code harness exactly as Lane CI runs it (modern_code_check.py at
            CODE_HARNESS_COMMIT, sha256-checked, ``check --base <base> --strict-allowlist`` in local mode), and
            gitleaks when installed ("deferred to CI" otherwise).
  repro     Each red-team repro command from the markers file runs on HEAD; its break marker must be gone.
  claims    Each claim's command must give its expected output, and its can-fail proof (the same or another
            command, run against a planted patch or with a named fixture) must NOT give it.
  parity    ``pytest -m switch_off_parity`` in each changed service (or the paths the lane file declares).

Every pytest/command run holds the shared suite lock (``--lock``, default /tmp/zbm-suite.lock) with a bounded
wait; the mutation harness takes the same lock itself around each test command (``--lock-scope per-command``), or
preflight takes it once and holds it for its whole run (``--lock-scope run``). Do not wrap this script in
``flock`` on the same lock: it would wait for itself.

Output: <out>/preflight-report.json and <out>/preflight-report.md (deterministic for the same refs and inputs: no
timings, temporary paths replaced by <tree>/<work>). Exit code: 0 all checks pass; 2 usage/config error (nothing
judged); otherwise the OR of one bit per failed check kind: mutation 4, lint 8, repro 16, claims 32, parity 64.
1 means the script itself crashed.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import fnmatch
import hashlib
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
from pathlib import Path

REPORT_SCHEMA = "zbm-preflight-report/1"
BARS_SCHEMA = "zbm-preflight-bars/1"
LANE_BASE = "87e98a58580932eef882660318f4117dfe7c4569"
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
BAR_MONEY = 0.80
BAR_OTHER = 0.70
MUTATION_SEED = 1
MUTATION_CAP = 40
RUFF_DEFAULT = "uvx ruff@0.15.11"
RUFF_ARGS = ("check", "--select", "E,F,W", "--ignore", "E741", "--line-length", "120")
PARITY_MARKER = "switch_off_parity"
DEFAULT_LOCK = "/tmp/zbm-suite.lock"
DEFAULT_BARS = "devtools/preflight_money_modules.json"
REMOTE_TEST_DEFAULT = "/home/claude/tools/remote_test.sh"
GITLEAKS_FALLBACK = "/home/claude/tools/gitleaks/gitleaks"
KINDS = ("mutation", "lint", "repro", "claims", "parity")
EXIT_BITS = {"mutation": 4, "lint": 8, "repro": 16, "claims": 32, "parity": 64}
EXIT_USAGE = 2
EXIT_INCOMPLETE = 128   # set whenever the report is not complete (exit 0 = every required check ran)
MIN_REASON_CHARS = 20
PLACEHOLDER_REASONS = frozenset({"equivalent", "todo", "tbd", "n/a", "na", "none", "same", "-"})
GIT_TIMEOUT_S = 120
TOOL_TIMEOUT_S = 900
OUTPUT_TAIL_CHARS = 2000
SERVICE_SRC = re.compile(r"^(services/[a-z0-9-]+-py)/(src/.+\.py)$")
SERVICE_DIR = re.compile(r"^(services/[a-z0-9-]+-py)/")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TIMING = re.compile(r" in [0-9.]+s( \([0-9:]+\))?")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class UsageError(Exception):
    """Bad arguments or input files: nothing is judged (exit 2)."""


class LockTimeout(Exception):
    """The shared suite lock was not obtained within --lock-timeout."""


# ------------------------------------------------------------------------------------------------ small helpers


def strict_bool(value: object, name: str) -> bool:
    """C1: only a real boolean is a boolean ("false", 0, "", None are refused, never coerced)."""
    if value is True or value is False:
        return value
    raise UsageError(f"{name} must be true or false (a JSON/YAML boolean), got {value!r}")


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


def load_structured(path: Path) -> object:
    """A JSON (.json) or YAML (.yaml/.yml, safe loader only) file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"{path}: unreadable: {exc}") from exc
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            return json.loads(text)
        except ValueError as exc:
            raise UsageError(f"{path}: invalid JSON: {exc}") from exc
    if suffix in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError as exc:
            raise UsageError(f"{path}: PyYAML is not installed; use the JSON form") from exc
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise UsageError(f"{path}: invalid or unsafe YAML: {exc}") from exc
    raise UsageError(f"{path}: expected a .json, .yaml or .yml file")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def progress(message: str) -> None:
    """Progress on stderr only (the report stays deterministic)."""
    print(f"preflight: {message}", file=sys.stderr, flush=True)


def tail(text: str) -> str:
    return text[-OUTPUT_TAIL_CHARS:]


# ------------------------------------------------------------------------------------------------ bars


@dataclass
class Bars:
    money: list[tuple[str, str]]
    other: list[tuple[str, str]]
    base: "Bars | None" = None   # the classification at the merge-base: a module money there stays money


def load_bars(path: Path) -> Bars:
    """The checked-in module classification. Bars are fixed in code; the file only says which modules are money."""
    return parse_bars(load_structured(path), path)


def parse_bars(data: object, path: object) -> Bars:
    if not isinstance(data, dict):
        raise UsageError(f"{path}: expected an object")
    only_keys(data, {"schema", "notes", "money", "other"}, str(path))
    if data.get("schema") != BARS_SCHEMA:
        raise UsageError(f"{path}: schema must be {BARS_SCHEMA!r}")
    out: dict[str, list[tuple[str, str]]] = {}
    for key in ("money", "other"):
        entries = data.get(key)
        if not isinstance(entries, list):
            raise UsageError(f"{path}: {key} must be a list")
        rows = []
        for i, e in enumerate(entries):
            if not isinstance(e, dict):
                raise UsageError(f"{path}: {key}[{i}] must be an object")
            only_keys(e, {"path", "reason"}, f"{path}: {key}[{i}]")
            p, reason = e.get("path"), e.get("reason")
            if not isinstance(p, str) or not p.strip():
                raise UsageError(f"{path}: {key}[{i}] needs a path")
            if not isinstance(reason, str) or len(reason.strip()) < 10:
                raise UsageError(f"{path}: {key}[{i}] ({p}) needs a written reason")
            rows.append((p.strip(), reason.strip()))
        out[key] = rows
    return Bars(money=out["money"], other=out["other"])


def classify(bars: Bars, module: str) -> tuple[str, float, str]:
    """(kind, bar, why). A money match wins over an 'other' match; a module listed nowhere is money. A module that is
    money in the base classification stays money: a bar is only lowered on main, never by the diff under test."""
    if bars.base is not None and classify(bars.base, module)[0] == "money":
        head_kind = classify(Bars(bars.money, bars.other), module)
        if head_kind[0] != "money":
            return "money", BAR_MONEY, "money at the merge-base: the diff under test cannot lower its bar"
    for pattern, _ in bars.money:
        if fnmatch.fnmatchcase(module, pattern):
            return "money", BAR_MONEY, f"listed as money ({pattern})"
    for pattern, _ in bars.other:
        if fnmatch.fnmatchcase(module, pattern):
            return "other", BAR_OTHER, f"listed as not money ({pattern})"
    return "money", BAR_MONEY, "unlisted: defaults to money"


# ------------------------------------------------------------------------------------------------ diff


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
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            rng = (start, start + count - 1) if count else (max(start, 1), max(start, 1))
            found.setdefault(current, []).append(rng)
    return {k: merge_ranges(v) for k, v in found.items()}


def is_test_path(path: str) -> bool:
    p = Path(path)
    name = p.name
    if any(part in ("tests", "test", "fixtures") for part in p.parts[:-1]):
        return True
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py") or name == "conftest.py"


# ------------------------------------------------------------------------------------------------ git


def git(repo: Path, *args: str, check: bool = True) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args], capture_output=True,
                              text=True, timeout=GIT_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UsageError(f"git {' '.join(args)}: {exc}") from exc
    if check and proc.returncode != 0:
        raise UsageError(f"git {' '.join(args)} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout


def resolve(repo: Path, ref: str) -> str:
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", out):
        raise UsageError(f"{ref!r} is not a commit in {repo}")
    return out


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    """Paths that exist at head and differ from base (added, modified, renamed or copied)."""
    parts = git(repo, "diff", "--no-ext-diff", "--name-status", "-z", "-M", base, head).split("\0")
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
    """Exclusive flock on the shared suite lock with a bounded wait (blocking + alarm on the main thread, the same
    way the mutation harness takes it; polling elsewhere)."""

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
        assert self.fd is not None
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
        if self.fd is not None:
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
        if locked and self.nice and shutil.which("nice"):
            full = ["nice", "-n", str(self.nice), *full]
        e = dict(os.environ)
        e.update(env or {})
        e["PYTHONDONTWRITEBYTECODE"] = "1"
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
            return Result(None, "", error=f"cannot run {argv[0]!r}: {exc.strerror or exc}")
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


# ------------------------------------------------------------------------------------------------ inputs


def load_equivalents(path: Path | None) -> dict[str, dict[str, str]]:
    """{module: {mutant id: reason}}; every entry needs a real written reason."""
    if path is None:
        return {}
    data = load_structured(path)
    entries = data.get("equivalents") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsageError(f"{path}: expected {{\"equivalents\": [{{\"module\", \"id\", \"reason\"}}]}}")
    out: dict[str, dict[str, str]] = {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise UsageError(f"{path}: equivalents[{i}] must be an object")
        only_keys(e, {"module", "id", "reason"}, f"{path}: equivalents[{i}]")
        module, mid, reason = e.get("module"), e.get("id"), e.get("reason")
        if not isinstance(module, str) or not module or not isinstance(mid, str) or not mid:
            raise UsageError(f"{path}: equivalents[{i}] needs a module and an id")
        if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON_CHARS \
                or reason.strip().lower() in PLACEHOLDER_REASONS:
            raise UsageError(f"{path}: equivalents[{i}] ({mid}) needs a written reason of at least "
                             f"{MIN_REASON_CHARS} characters saying why no test can tell it apart")
        if mid in out.get(module, {}):
            raise UsageError(f"{path}: equivalent {mid} of {module} is listed twice")
        out.setdefault(module, {})[mid] = reason.strip()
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


def load_lane(path: Path | None) -> Lane:
    if path is None:
        return Lane({}, None, False, 1800)
    data = load_structured(path)
    if not isinstance(data, dict):
        raise UsageError(f"{path}: expected an object")
    only_keys(data, {"mutation", "parity", "notes"}, str(path))
    mutation = data.get("mutation", {})
    if not isinstance(mutation, dict) or not all(isinstance(v, dict) for v in mutation.values()):
        raise UsageError(f"{path}: mutation must map module paths to objects")
    for module, entry in mutation.items():
        only_keys(entry, {"tests", "workdir", "copy", "env", "deselect", "timeout", "deadline"},
                  f"{path}: mutation[{module}]")
    parity = data.get("parity", {})
    if not isinstance(parity, dict):
        raise UsageError(f"{path}: parity must be an object")
    only_keys(parity, {"paths", "require", "timeout"}, f"{path}: parity")
    paths = str_list(parity["paths"], f"{path}: parity.paths") if "paths" in parity else None
    require = strict_bool(parity["require"], f"{path}: parity.require") if "require" in parity else False
    timeout = strict_int(parity.get("timeout", 1800), f"{path}: parity.timeout", 10, 14400)
    return Lane(mutation, paths, require, timeout)


def module_spec(module: str, entry: dict | None) -> ModuleSpec:
    """Defaults: a service module runs in its service dir with PYTHONPATH=src:tests and copies that service; any
    other module runs from the repo root and copies its own directory. Tests are never defaulted."""
    if entry is None or not entry.get("tests"):
        raise UsageError(f"{module}: no tests mapped in the lane file (mutation.{module}.tests)")
    m = SERVICE_SRC.match(module)
    if m:
        workdir, copy, env = m.group(1), [m.group(1)], {"PYTHONPATH": "src:tests"}
    else:
        workdir, copy, env = ".", [str(Path(module).parent) or "."], {}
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
        timeout=strict_int(entry.get("timeout", 300), f"{name}.timeout", 5, 7200),
        deadline=strict_int(entry.get("deadline", 7200), f"{name}.deadline", 30, 86400),
    )


def validate_expect(expect: object, cid: str) -> dict:
    if not isinstance(expect, dict):
        raise UsageError(f"claim {cid}: expect must be an object")
    only_keys(expect, {"exit", "stdout", "contains", "regex"}, f"claim {cid}: expect")
    strict_int(expect.get("exit", 0), f"claim {cid}: expect.exit", 0, 255)
    if not any(k in expect for k in ("stdout", "contains", "regex")):
        raise UsageError(f"claim {cid}: expect needs an expected output (stdout, contains or regex)")
    if "stdout" in expect and not isinstance(expect["stdout"], str):
        raise UsageError(f"claim {cid}: expect.stdout must be a string")
    if "contains" in expect:
        str_list(expect["contains"], f"claim {cid}: expect.contains")
    if "regex" in expect:
        if not isinstance(expect["regex"], str):
            raise UsageError(f"claim {cid}: expect.regex must be a string")
        try:
            re.compile(expect["regex"])
        except re.error as exc:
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


def as_argv(value: object, name: str) -> list[str]:
    if isinstance(value, str) and value.strip():
        return shlex.split(value)
    return str_list(value, name)


def substitute(argv: Sequence[str], mapping: dict[str, str]) -> list[str]:
    out = []
    for a in argv:
        for key, val in mapping.items():
            a = a.replace("{" + key + "}", val)
        out.append(a)
    return out


def load_markers(path: Path) -> list[dict]:
    data = load_structured(path)
    entries = data.get("repros") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsageError(f"{path}: expected {{\"repros\": [{{\"id\", \"cmd\", \"marker\"}}]}}")
    if not entries:
        raise UsageError(f"{path}: the repros list is empty: with --repros, at least one repro must run")
    seen, out = set(), []
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise UsageError(f"{path}: repros[{i}] must be an object")
        only_keys(e, {"id", "cmd", "marker", "cwd", "timeout", "expect_exit", "finding"}, f"{path}: repros[{i}]")
        rid = e.get("id")
        if not isinstance(rid, str) or not rid or rid in seen:
            raise UsageError(f"{path}: repros[{i}] needs a unique id")
        seen.add(rid)
        marker = e.get("marker")
        if not isinstance(marker, str) or not marker.strip():
            raise UsageError(f"{path}: repro {rid}: marker must be a non-empty string")
        cwd = e.get("cwd", "tree")
        if cwd not in ("tree", "repros"):
            raise UsageError(f"{path}: repro {rid}: cwd must be 'tree' or 'repros'")
        out.append({"id": rid, "cmd": as_argv(e.get("cmd"), f"repro {rid}: cmd"), "marker": marker, "cwd": cwd,
                    "timeout": strict_int(e.get("timeout", 600), f"repro {rid}: timeout", 1, 7200),
                    "expect_exit": None if e.get("expect_exit") is None
                    else strict_int(e["expect_exit"], f"repro {rid}: expect_exit", 0, 255)})
    return out


def load_claims(path: Path) -> list[dict]:
    data = load_structured(path)
    entries = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsageError(f"{path}: expected {{\"claims\": [{{\"id\", \"cmd\", \"expect\", \"can_fail\"}}]}}")
    base = path.resolve().parent
    seen, out = set(), []
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise UsageError(f"{path}: claims[{i}] must be an object")
        only_keys(e, {"id", "cmd", "expect", "can_fail", "timeout", "text"}, f"{path}: claims[{i}]")
        cid = e.get("id")
        if not isinstance(cid, str) or not cid or cid in seen:
            raise UsageError(f"{path}: claims[{i}] needs a unique id")
        seen.add(cid)
        claim = {"id": cid, "cmd": as_argv(e.get("cmd"), f"claim {cid}: cmd"),
                 "expect": validate_expect(e.get("expect"), cid),
                 "timeout": strict_int(e.get("timeout", 600), f"claim {cid}: timeout", 1, 7200),
                 "text": e.get("text", "") if isinstance(e.get("text", ""), str) else "", "can_fail": None}
        proof = e.get("can_fail")
        if proof is not None:
            if not isinstance(proof, dict):
                raise UsageError(f"claim {cid}: can_fail must be an object")
            only_keys(proof, {"planted", "fixture", "cmd"}, f"claim {cid}: can_fail")
            if "fixture" in proof or "planted" not in proof:
                raise UsageError(f"claim {cid}: can_fail needs a planted patch (fixture proofs are refused: the "
                                 "proof must run the claim's own command against a planted change)")
            if "cmd" in proof and as_argv(proof["cmd"], f"claim {cid}: can_fail.cmd") != claim["cmd"]:
                raise UsageError(f"claim {cid}: can_fail.cmd differs from the claim's command: the proof must run "
                                 "the claim's own command")
            kind = "planted"
            if not isinstance(proof[kind], str) or not proof[kind]:
                raise UsageError(f"claim {cid}: can_fail.{kind} must be a path")
            target = (base / proof[kind]).resolve()
            if not target.exists():
                raise UsageError(f"claim {cid}: can_fail.{kind} {proof[kind]} does not exist (relative to {base})")
            pcmd = as_argv(proof["cmd"], f"claim {cid}: can_fail.cmd") if "cmd" in proof else claim["cmd"]
            if kind == "fixture" and not any("{fixture}" in a for a in pcmd):
                raise UsageError(f"claim {cid}: a fixture proof's command must use {{fixture}}")
            claim["can_fail"] = {"kind": kind, "path": str(target), "name": proof[kind], "cmd": pcmd}
        out.append(claim)
    return out


# ------------------------------------------------------------------------------------------------ scoring


def score_module(report: dict, harness_exit: int, bar: float) -> dict:
    """Raw score (listed equivalents counted as survivors) and the score with equivalents removed (held to the
    bar). Any harness failure, incomplete run, changed target or errored mutant fails the module."""
    c = {k: int(report.get("counts", {}).get(k, 0)) for k in ("killed", "survived", "timeout", "error",
                                                                 "equivalent")}
    detected = c["killed"] + c["timeout"]
    judged = detected + c["survived"]
    judged_raw = judged + c["equivalent"]
    raw = round(detected / judged_raw, 4) if judged_raw else None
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
    if judged == 0 and c["equivalent"] and not reasons:
        reasons.append("every mutant on the changed lines is listed as equivalent")
    if c["equivalent"] and c["equivalent"] * 2 > c["equivalent"] + c["survived"]:
        reasons.append(f"{c['equivalent']} of {c['equivalent'] + c['survived']} survivors are listed as equivalent "
                       "(more than half): needs review")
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
    base: str
    head: str
    merge_base: str
    kinds: list[str]
    files: list[str]
    lines: dict[str, list[tuple[int, int]]]
    bars: Bars
    lane: Lane
    equivalents: dict[str, dict[str, str]]
    markers: list[dict] | None
    claims: list[dict] | None
    runner: Runner
    work: Path
    harness: dict = field(default_factory=dict)
    code_harness: dict = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)
    trees: list[Path] = field(default_factory=list)
    repro_files: set[str] = field(default_factory=set)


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


def mutation_modules(ctx: Ctx) -> list[str]:
    """Changed non-test Python modules. Only files a marker command names (repro scripts) are left out."""
    return [f for f in ctx.files if f.endswith(".py") and not is_test_path(f) and f not in ctx.repro_files]


def resolve_harness(ctx: Ctx) -> None:
    a = ctx.args
    if a.harness:
        p = Path(a.harness).resolve()
        if not p.is_file():
            raise UsageError(f"--harness {a.harness} is not a file")
        source = "--harness " + p.name
    else:
        p = ctx.work / "mutation_harness.py"
        try:
            data = subprocess.run(["git", "-C", str(ctx.repo), "show",
                                   f"{HARNESS_COMMIT}:devtools/mutation_harness.py"],
                                  capture_output=True, check=True, timeout=GIT_TIMEOUT_S).stdout
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise UsageError(f"the pinned mutation harness commit {HARNESS_COMMIT[:7]} is not in this clone "
                             f"(git fetch origin {HARNESS_COMMIT}): {exc}") from exc
        p.write_bytes(data)
        source = f"git {HARNESS_COMMIT[:7]}"
    digest = sha256_bytes(p.read_bytes())
    pinned = digest == HARNESS_SHA256
    if not pinned:
        if not a.allow_unpinned:
            raise UsageError(f"mutation harness sha256 {digest[:12]} is not the pinned {HARNESS_SHA256[:12]} "
                             "(--allow-unpinned makes a report that is not valid for hand-back)")
        ctx.incomplete.append("mutation harness is not the pinned one")
    ctx.harness = {"path": p, "sha256": digest, "pinned": pinned, "source": source}


def resolve_code_harness(ctx: Ctx) -> None:
    a = ctx.args
    d = ctx.work / "code-harness"
    if a.code_harness_dir:
        src = Path(a.code_harness_dir).resolve()
        if not (src / "modern_code_check.py").is_file():
            raise UsageError(f"--code-harness-dir {a.code_harness_dir} has no modern_code_check.py")
        shutil.copytree(src, d)
    else:
        d.mkdir()
        for name in CODE_HARNESS_FILES:
            try:
                data = subprocess.run(["git", "-C", str(ctx.repo), "show", f"{CODE_HARNESS_COMMIT}:devtools/{name}"],
                                      capture_output=True, check=True, timeout=GIT_TIMEOUT_S).stdout
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                raise UsageError(f"the pinned code harness commit {CODE_HARNESS_COMMIT[:7]} is not in this clone "
                                 f"(git fetch origin {CODE_HARNESS_COMMIT}): {exc}") from exc
            (d / name).write_bytes(data)
    bad = [n for n, s in CODE_HARNESS_FILES.items()
           if not (d / n).is_file() or sha256_bytes((d / n).read_bytes()) != s]
    if bad:
        if not a.allow_unpinned:
            raise UsageError(f"code harness files differ from the pin {CODE_HARNESS_COMMIT[:7]}: {bad}")
        ctx.incomplete.append("code harness is not the pinned one")
    ctx.code_harness = {"dir": d, "pinned": not bad}


def committed_bars(repo: Path, rev: str) -> Bars | None:
    """The classification file as committed at ``rev`` (never the working tree); None when it is not there."""
    text = git(repo, "show", f"{rev}:{DEFAULT_BARS}", check=False)
    if not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise UsageError(f"{DEFAULT_BARS} at {rev[:12]}: invalid JSON: {exc}") from exc
    return parse_bars(data, f"{DEFAULT_BARS}@{rev[:12]}")


def check_repro_inputs(ctx: Ctx) -> None:
    """Only the files the marker commands name are repro scripts. A repros directory holding any other changed
    production module is refused (it would otherwise hide that module from mutation)."""
    rdir = Path(ctx.args.repros).resolve()
    named = set()
    for e in ctx.markers or []:
        for a in substitute(e["cmd"], {"repros": str(rdir), "tree": str(ctx.repo)}):
            q = Path(a)
            if q.is_absolute() and q.resolve().is_relative_to(rdir) and q.resolve().is_relative_to(ctx.repo):
                named.add(q.resolve().relative_to(ctx.repo).as_posix())
    ctx.repro_files = named
    hidden = [f for f in ctx.files if f.endswith(".py") and not is_test_path(f) and f not in named
              and (ctx.repo / f).resolve().is_relative_to(rdir)]
    if hidden:
        raise UsageError(f"--repros {ctx.args.repros} contains changed production modules {hidden}: point it at the "
                         "repro scripts' own directory")


def check_equivalents_committed(ctx: Ctx, path: Path) -> None:
    rp = path.resolve()
    if not rp.is_relative_to(ctx.repo):
        ctx.incomplete.append("equivalents file is outside the repository (not committed)")
        return
    rel = rp.relative_to(ctx.repo).as_posix()
    committed = git(ctx.repo, "show", f"{ctx.head}:{rel}", check=False)
    if committed != rp.read_text(encoding="utf-8"):
        ctx.incomplete.append(f"equivalents file {rel} differs from (or is missing in) the head commit")


def prepare(args: argparse.Namespace, work: Path) -> Ctx:
    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        raise UsageError(f"--repo {args.repo} is not a git checkout")
    base, head = resolve(repo, args.base), resolve(repo, args.head)
    mb = git(repo, "merge-base", base, head).strip()
    kinds = list(KINDS)
    incomplete = []
    if args.only:
        kinds = [k.strip() for k in args.only.split(",") if k.strip()]
        bad = [k for k in kinds if k not in KINDS]
        if bad or not kinds:
            raise UsageError(f"--only: unknown kinds {bad}; known {list(KINDS)}")
        incomplete.append(f"--only {','.join(kinds)}: the other checks did not run")
    if bool(args.repros) != bool(args.markers):
        raise UsageError("--repros and --markers go together")
    if args.repros and not Path(args.repros).is_dir():
        raise UsageError(f"--repros {args.repros} is not a directory")
    files = changed_files(repo, mb, head)
    py = [f for f in files if f.endswith(".py")]
    diff = git(repo, "diff", "--no-color", "--no-ext-diff", "--unified=0", "-M", mb, head, "--", *py) if py else ""
    if args.bars:
        bars = load_bars(Path(args.bars))
        incomplete.append("--bars override: the classification is not the committed one")
    else:
        bars = committed_bars(repo, head) or Bars([], [])
        bars.base = committed_bars(repo, mb) or Bars([], [])
    ctx = Ctx(args=args, repo=repo, base=base, head=head, merge_base=mb, kinds=kinds, files=files,
              lines=parse_changed_lines(diff), bars=bars,
              lane=load_lane(Path(args.lane) if args.lane else None),
              equivalents=load_equivalents(Path(args.equivalents) if args.equivalents else None),
              markers=load_markers(Path(args.markers)) if args.markers else None,
              claims=load_claims(Path(args.claims)) if args.claims else None,
              runner=Runner(args.lock, args.lock_timeout, args.nice, [(str(work), "<work>")]), work=work,
              incomplete=incomplete)
    if ctx.markers is not None:
        check_repro_inputs(ctx)
    if args.equivalents:
        check_equivalents_committed(ctx, Path(args.equivalents))
    if "mutation" in kinds:
        if args.mutation_remote:
            check_remote_plan(ctx)
        else:
            resolve_harness(ctx)
    if "lint" in kinds:
        resolve_code_harness(ctx)
    return ctx


# ------------------------------------------------------------------------------------------------ mutation


def check_mutation(ctx: Ctx) -> dict:
    modules = mutation_modules(ctx)
    reasons: list[str] = []
    stale = sorted(m for m in ctx.equivalents if m not in modules)
    reasons += [f"equivalents listed for {m}, which this diff has not changed" for m in stale]
    result: dict = {"status": "pass", "modules": {}, "reasons": reasons, "seed": MUTATION_SEED,
                    "cap_per_module": MUTATION_CAP}
    if ctx.args.mutation_remote:
        remote = run_remote_mutation(ctx, modules)
        reasons += remote.pop("reasons", [])
        result.update(remote)
    else:
        result["harness"] = {"sha256": ctx.harness["sha256"], "pinned": ctx.harness["pinned"],
                             "source": ctx.harness["source"]}
        if modules:
            with head_tree(ctx, "tree-mutation") as tree:
                for module in modules:
                    result["modules"][module] = run_local_mutation(ctx, tree, module)
    bad = sorted(m for m, r in result["modules"].items() if r["status"] == "fail")
    result["reasons"] += [f"{m}: {'; '.join(result['modules'][m]['reasons'])}" for m in bad]
    if result["reasons"]:
        result["status"] = "fail"
    return result


def run_local_mutation(ctx: Ctx, tree: Path, module: str) -> dict:
    kind, bar, why = classify(ctx.bars, module)
    lines = ctx.lines.get(module, [])
    rec: dict = {"mode": "local", "kind": kind, "bar": bar, "bar_reason": why, "lines": [list(r) for r in lines]}
    try:
        spec = module_spec(module, ctx.lane.mutation.get(module))
    except UsageError as exc:
        rec.update(status="fail", reasons=[str(exc)])
        return rec
    out = ctx.work / "mutation" / re.sub(r"[^A-Za-z0-9]+", "_", module)
    out.mkdir(parents=True, exist_ok=True)
    test_cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--tb=line", *spec.tests,
                *(f"--deselect={d}" for d in spec.deselect)]
    argv = [sys.executable, "-I", str(ctx.harness["path"]), "run", "--root", str(tree)]
    for c in spec.copy:
        argv += ["--copy", c]
    argv += ["--target", module, "--workdir", spec.workdir, "--test-cmd", shlex.join(test_cmd)]
    for k, v in sorted(spec.env.items()):
        argv += ["--env", f"{k}={v}"]
    # per-command: the harness takes the shared lock around each test run (fair to others, slow on a busy box).
    # run: preflight already holds the shared lock for its whole run, so the harness gets a private lock and cannot
    # wait for itself.
    harness_lock = str(out / "private.lock") if ctx.runner.held else ctx.runner.lock
    argv += ["--timeout", str(spec.timeout), "--max-mutants", str(MUTATION_CAP), "--seed", str(MUTATION_SEED),
             "--lock", harness_lock, "--lock-timeout", f"{ctx.runner.lock_timeout:g}",
             "--nice", str(ctx.runner.nice), "--report", str(out / "report.json"),
             "--summary", str(out / "summary.txt")]
    for lo, hi in lines:
        argv += ["--lines", f"{lo}-{hi}"]
    eqs = ctx.equivalents.get(module, {})
    if eqs:
        eq_file = out / "equivalents.json"
        eq_file.write_text(json.dumps({"equivalents": [{"id": i, "reason": r} for i, r in sorted(eqs.items())]}),
                           encoding="utf-8")
        argv += ["--equivalents", str(eq_file)]
    rec["harness_argv"] = [ctx.runner.clean(a) for a in argv]
    rec["equivalents_listed"] = sorted(eqs)
    if not lines:
        rec.update(status="no-mutants", reasons=[], counts={}, score_raw=None, score_without_equivalents=None)
        return rec
    progress(f"mutation: {module} ({kind}, bar {bar}), lines {lines}; partial report: {out / 'report.json.partial'}")
    rec["lock_scope"] = ctx.args.lock_scope
    res = ctx.runner.run(argv, cwd=tree, timeout=spec.deadline, locked=False)
    report_path = out / "report.json"
    if res.timed_out or res.error or not report_path.is_file():
        why_not = res.error or (f"overall deadline {spec.deadline} s exceeded" if res.timed_out
                                else f"harness exit {res.exit_code}, no report")
        rec.update(status="fail", reasons=[why_not], output_tail=ctx.runner.clean(tail(res.output)))
        return rec
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rec["harness"] = {k: report.get(k) for k in ("seed", "max_mutants", "generated_total", "in_scope_total",
                                                 "selected_total", "target_sha256", "lines")}
    rec.update(score_module(report, res.exit_code or 0, bar))
    if report.get("seed") != MUTATION_SEED or report.get("max_mutants") != MUTATION_CAP:
        rec["status"] = "fail"
        rec["reasons"].append("the harness did not run with seed 1 / cap 40")
    if rec["status"] == "fail":
        rec["output_tail"] = ctx.runner.clean(tail(res.output))
    return rec


def check_remote_plan(ctx: Ctx) -> None:
    modules = mutation_modules(ctx)
    services = set()
    for m in modules:
        hit = SERVICE_SRC.match(m)
        if not hit:
            raise UsageError(f"--mutation-remote: {m} is not a services/<svc>-py/src module (remote_test.sh's "
                             "MUTATION mode only mutates service src modules); run without --mutation-remote")
        services.add(hit.group(1))
    if len(services) > 1:
        raise UsageError(f"--mutation-remote: changed modules span services {sorted(services)}; one service per run")
    agent = ctx.args.mutation_remote
    if not re.fullmatch(r"eng-[a-z0-9-]+", agent):
        raise UsageError("--mutation-remote: agent names look like eng-<lane>-<n>")
    wt = Path(ctx.args.agent_worktree or f"/home/claude/wt/{agent}")
    wt_head = git(wt, "rev-parse", "HEAD").strip() if wt.exists() else ""
    if wt_head != ctx.head:
        raise UsageError(f"--mutation-remote tests the committed HEAD of {wt} ({wt_head[:12] or 'missing'}), "
                         f"not --head {ctx.head[:12]}: they must be the same commit")
    for m in modules:
        module_spec(m, ctx.lane.mutation.get(m))


def run_remote_mutation(ctx: Ctx, modules: list[str]) -> dict:
    out: dict = {"mode": "remote", "modules": {}, "notes": [
        "remote_test.sh MUTATION mode samples 40 mutants of the WHOLE module (no line scoping, no equivalents "
        "input); only results on changed lines are scored here and equivalents are applied here"]}
    if not modules:
        return out
    svc = SERVICE_SRC.match(modules[0]).group(1)
    specs = {m: module_spec(m, ctx.lane.mutation.get(m)) for m in modules}
    tests = sorted({t for s in specs.values() for t in s.tests})
    deselect = sorted({d for s in specs.values() for d in s.deselect})
    rel = {m: SERVICE_SRC.match(m).group(2) for m in modules}
    mut = {"modules": [rel[m] for m in modules], "tests": tests, "deselect": deselect, "cap": MUTATION_CAP,
           "seed": MUTATION_SEED, "shards": max(1, min(10, 40 // len(modules)))}
    mfile = ctx.work / "remote-mutation.json"
    mfile.write_text(json.dumps(mut, indent=1), encoding="utf-8")
    mout = ctx.work / "remote-mutation-out"
    argv = [*shlex.split(ctx.args.remote_test), ctx.args.mutation_remote, svc.split("/", 1)[1]]
    res = ctx.runner.run(argv, cwd=ctx.repo, timeout=4 * 3600, locked=False,
                         env={"MUTATION": str(mfile), "MUT_OUT": str(mout)})
    run_id = re.search(r"^run (\d+):", res.output, re.MULTILINE)
    out["remote_run"] = run_id.group(1) if run_id else None
    out["remote_exit"] = res.exit_code
    merged_path = mout / "mutation-merged.json"
    if not merged_path.is_file():
        extra = f", {res.error}" if res.error else ""
        out["reasons"] = [f"remote mutation produced no merged report (exit {res.exit_code}{extra})"]
        out["output_tail"] = ctx.runner.clean(tail(res.output))
        return out
    merged = json.loads(merged_path.read_text(encoding="utf-8"))
    by_mod = {m.get("module"): m for m in merged.get("modules", [])}
    for m in modules:
        kind, bar, why = classify(ctx.bars, m)
        lines = ctx.lines.get(m, [])
        entry = by_mod.get(rel[m])
        rec: dict = {"mode": "remote", "kind": kind, "bar": bar, "bar_reason": why, "lines": [list(r) for r in lines]}
        if entry is None:
            rec.update(status="fail", reasons=["module missing from the remote merged report"])
            out["modules"][m] = rec
            continue
        eqs = ctx.equivalents.get(m, {})
        on_lines = [dict(r) for r in entry.get("results", []) if any(lo <= int(r["line"]) <= hi for lo, hi in lines)]
        violations = []
        for r in on_lines:
            r["marked_equivalent"] = r["id"] in eqs
            if r["marked_equivalent"] and r["status"] != "survived":
                violations.append(f"equivalent {r['id']} was {r['status']}")
        counts = {k: 0 for k in ("killed", "survived", "timeout", "error", "equivalent")}
        for r in on_lines:
            counts["equivalent" if (r["marked_equivalent"] and r["status"] == "survived") else r["status"]] += 1
        report = {"counts": counts, "complete": True, "target_unchanged": True, "results": on_lines,
                  "failures": violations + list(entry.get("problems", []))}
        rec.update(score_module(report, 1 if report["failures"] else 0, bar))
        rec["remote_sample_on_changed_lines"] = len(on_lines)
        rec["equivalents_not_sampled"] = sorted(set(eqs) - {r["id"] for r in on_lines})
        if not on_lines and lines:
            rec["status"] = "fail"
            rec["reasons"].append("the remote whole-module sample hit none of the changed lines: run locally")
        out["modules"][m] = rec
    return out


# ------------------------------------------------------------------------------------------------ lint


def check_lint(ctx: Ctx) -> dict:
    a = ctx.args
    res: dict = {}
    py = [f for f in ctx.files if f.endswith(".py")]
    with head_tree(ctx, "tree-lint") as tree:
        if py:
            r = ctx.runner.run([*shlex.split(a.ruff), *RUFF_ARGS, *py], cwd=tree, timeout=TOOL_TIMEOUT_S, locked=False)
            res["ruff"] = tool_status(ctx, r, f"{a.ruff} {' '.join(RUFF_ARGS)} <{len(py)} changed .py files>")
        else:
            res["ruff"] = {"status": "pass", "detail": "no Python file changed"}
        res["code_harness"] = run_code_harness(ctx, tree)
        res["gitleaks"] = run_gitleaks(ctx, tree)
    failed = [k for k in ("ruff", "code_harness", "gitleaks") if res[k]["status"] == "fail"]
    res["status"] = "fail" if failed else "pass"
    res["reasons"] = [f"{k}: {res[k].get('detail', '')}".strip() for k in failed]
    return res


def tool_status(ctx: Ctx, r: Result, command: str) -> dict:
    if r.error:
        return {"status": "fail", "command": command, "detail": r.error}
    if r.timed_out:
        return {"status": "fail", "command": command, "detail": "timed out"}
    if r.exit_code == 0:
        return {"status": "pass", "command": command}
    detail = "findings" if r.exit_code == 1 else f"could not run (exit {r.exit_code})"
    return {"status": "fail", "command": command, "detail": detail, "output_tail": ctx.runner.clean(tail(r.output))}


def run_code_harness(ctx: Ctx, tree: Path) -> dict:
    """As Lane CI's lane-code-harness job: pinned trust inputs installed only where the lane has none; a lane copy
    that differs from the pin fails."""
    d = ctx.code_harness["dir"]
    problems = []
    for name in CODE_HARNESS_TRUST_INPUTS:
        pinned, lane = d / name, tree / "devtools" / name
        if not pinned.is_file():
            continue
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
    env = {k: v for k, v in os.environ.items() if k != "MODERN_CODE_CI"}
    argv = [sys.executable, "-I", str(d / "modern_code_check.py"), "check", "--repo", str(tree), "--allowlist",
            str(d / "modern_code_allowlist.json"), "--base", ctx.base, "--strict-allowlist"]
    r = ctx.runner._spawn(argv, tree, TOOL_TIMEOUT_S, env | {"PYTHONDONTWRITEBYTECODE": "1"})
    out = tool_status(ctx, r, f"modern_code_check.py check --base {ctx.base[:12]} --strict-allowlist "
                              f"(pin {CODE_HARNESS_COMMIT[:7]}: {ctx.code_harness['pinned']})")
    return out


def run_gitleaks(ctx: Ctx, tree: Path) -> dict:
    choice = ctx.args.gitleaks
    if choice == "none":
        return {"status": "deferred to CI", "detail": "gitleaks not used locally (--gitleaks none)"}
    if choice == "auto":
        found = shutil.which("gitleaks") or (GITLEAKS_FALLBACK if os.access(GITLEAKS_FALLBACK, os.X_OK) else None)
        if not found:
            return {"status": "deferred to CI", "detail": "gitleaks is not installed locally"}
        cmd = [found]
    else:
        cmd = shlex.split(choice)
    cfg = ["--config", str(tree / ".gitleaks.toml")] if (tree / ".gitleaks.toml").is_file() else []
    flags = ["--no-banner", "--redact", "--exit-code", "1", *cfg]
    r1 = ctx.runner.run([*cmd, "git", *flags, f"--log-opts={ctx.merge_base}..{ctx.head}", str(ctx.repo)],
                        cwd=tree, timeout=TOOL_TIMEOUT_S, locked=False)
    s1 = tool_status(ctx, r1, f"gitleaks git --log-opts={ctx.merge_base[:12]}..{ctx.head[:12]}")
    if s1["status"] != "pass":
        return s1
    r2 = ctx.runner.run([*cmd, "dir", *flags, str(tree)], cwd=tree, timeout=TOOL_TIMEOUT_S, locked=False)
    s2 = tool_status(ctx, r2, "gitleaks dir <head tree>")
    if s2["status"] != "pass":
        return s2
    return {"status": "pass", "command": "gitleaks git (commits) + gitleaks dir (head tree)"}


# ------------------------------------------------------------------------------------------------ repro, claims


def check_repro(ctx: Ctx) -> dict:
    if ctx.markers is None:
        return {"status": "not provided", "repros": [], "reasons": []}
    rdir = str(Path(ctx.args.repros).resolve())
    ctx.runner.sanitize.append((rdir, "<repros>"))
    rows = []
    with head_tree(ctx, "tree-repro") as tree:
        for e in ctx.markers:
            argv = substitute(e["cmd"], {"repros": rdir, "tree": str(tree)})
            cwd = tree if e["cwd"] == "tree" else Path(rdir)
            r = ctx.runner.run(argv, cwd=cwd, timeout=e["timeout"])
            row = {"id": e["id"], "marker": e["marker"], "exit_code": r.exit_code}
            if r.error:
                row["status"] = "could not run"
                row["detail"] = r.error
            elif r.timed_out:
                row["status"] = "timeout"
            elif e["marker"] in r.output:
                row["status"] = "marker present"
            elif e["expect_exit"] is not None and r.exit_code != e["expect_exit"]:
                row["status"] = "unexpected exit"
            else:
                row["status"] = "gone"
            if row["status"] != "gone":
                row["output_tail"] = ctx.runner.clean(tail(r.output))
            rows.append(row)
    bad = [r for r in rows if r["status"] != "gone"]
    return {"status": "fail" if bad else "pass", "repros": rows,
            "reasons": [f"repro {r['id']}: {r['status']}" for r in bad]}


def check_claims(ctx: Ctx) -> dict:
    if ctx.claims is None:
        return {"status": "not provided", "claims": [], "reasons": []}
    rows = []
    with head_tree(ctx, "tree-claims") as tree:
        for c in ctx.claims:
            row: dict = {"id": c["id"], "cmd": [ctx.runner.clean(a) for a in c["cmd"]]}
            r = ctx.runner.run(substitute(c["cmd"], {"tree": str(tree)}), cwd=tree, timeout=c["timeout"])
            holds, why = (False, r.error or "timed out") if (r.error or r.timed_out) else \
                check_expect(c["expect"], r.exit_code, r.output)
            row["claim"] = "holds" if holds else f"does not hold: {why}"
            if not holds:
                row["output_tail"] = ctx.runner.clean(tail(r.output))
            row["proof"] = run_proof(ctx, c, tree)
            ok = holds and row["proof"]["status"] == "fails as required"
            row["status"] = "pass" if ok else "fail"
            rows.append(row)
    bad = [r for r in rows if r["status"] != "pass"]
    return {"status": "fail" if bad else "pass", "claims": rows,
            "reasons": [f"claim {r['id']}: {r['claim']}; can_fail: {r['proof']['status']}" for r in bad]}


def run_proof(ctx: Ctx, claim: dict, tree: Path) -> dict:
    proof = claim["can_fail"]
    if proof is None:
        return {"status": "missing (every claim needs a can_fail proof)"}
    info = {"kind": proof["kind"], "against": proof["name"], "cmd": [ctx.runner.clean(a) for a in proof["cmd"]]}
    if proof["kind"] == "fixture":
        argv = substitute(proof["cmd"], {"fixture": proof["path"], "tree": str(tree)})
        r = ctx.runner.run(argv, cwd=tree, timeout=claim["timeout"])
        return info | proof_status(claim, r)
    with head_tree(ctx, f"tree-planted-{claim['id']}") as planted:
        chk = ctx.runner.run(["git", "apply", "--check", proof["path"]], cwd=planted, timeout=GIT_TIMEOUT_S,
                             locked=False)
        if chk.exit_code != 0:
            return info | {"status": "planted change does not apply", "detail": ctx.runner.clean(tail(chk.output))}
        ctx.runner.run(["git", "apply", proof["path"]], cwd=planted, timeout=GIT_TIMEOUT_S, locked=False)
        if not git(planted, "status", "--porcelain").strip():
            return info | {"status": "planted change changes nothing"}
        argv = substitute(proof["cmd"], {"tree": str(planted)})
        r = ctx.runner.run(argv, cwd=planted, timeout=claim["timeout"])
        return info | proof_status(claim, r)


def proof_status(claim: dict, r: Result) -> dict:
    if r.error:
        return {"status": "could not run", "detail": r.error}
    if r.timed_out:
        return {"status": "timed out (inconclusive)"}
    holds, why = check_expect(claim["expect"], r.exit_code, r.output)
    return {"status": "still holds (cannot fail)"} if holds else {"status": "fails as required", "detail": why}


# ------------------------------------------------------------------------------------------------ parity


def check_parity(ctx: Ctx) -> dict:
    declared = ctx.lane.parity_paths is not None
    if declared:
        paths = list(ctx.lane.parity_paths)
    else:
        paths = sorted({m.group(1) for f in ctx.files if (m := SERVICE_DIR.match(f))})
    require = ctx.args.require_parity or ctx.lane.parity_require or declared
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
                r = ctx.runner.run(argv, cwd=d, timeout=ctx.lane.parity_timeout, env=env)
                row = {"path": p, "exit_code": r.exit_code}
                if r.error:
                    row.update(status="fail", detail=r.error)
                elif r.timed_out:
                    row.update(status="fail", detail="timed out")
                elif r.exit_code == 0:
                    last = r.output.strip().splitlines()[-1] if r.output.strip() else ""
                    row.update(status="pass", summary=TIMING.sub("", ctx.runner.clean(last)))
                elif r.exit_code == 5:
                    row.update(status="absent", detail=f"no test marked {PARITY_MARKER}")
                else:
                    row.update(status="fail", output_tail=ctx.runner.clean(tail(r.output)))
                rows.append(row)
    reasons = [f"{r['path']}: {r.get('detail') or 'parity tests failed'}" for r in rows if r["status"] == "fail"]
    if require:
        reasons += [f"{r['path']}: no {PARITY_MARKER} test, but parity is required"
                    + (" (declared in the lane file)" if declared else "") for r in rows if r["status"] == "absent"]
        if not rows:
            reasons.append("parity is required but no path to run it in")
    if reasons:
        status = "fail"
    elif any(r["status"] == "pass" for r in rows):
        status = "pass"
    else:
        status = "absent"
    return {"status": status, "marker": PARITY_MARKER, "required": require, "paths": rows, "reasons": reasons}


# ------------------------------------------------------------------------------------------------ report


CHECKS = {"mutation": check_mutation, "lint": check_lint, "repro": check_repro, "claims": check_claims,
          "parity": check_parity}


def completeness(ctx: Ctx, checks: dict) -> None:
    """Things that make a green report not a full one."""
    if checks["lint"].get("gitleaks", {}).get("status") == "deferred to CI":
        ctx.incomplete.append("gitleaks did not run locally (deferred to CI)")
    for m, r in sorted(checks["mutation"].get("modules", {}).items()):
        if r.get("status") == "no-mutants" and r.get("lines"):
            ctx.incomplete.append(f"{m}: changed lines but no mutant on them (mutation did not test this change)")


def build_report(ctx: Ctx) -> dict:
    """Run the selected checks; with --lock-scope run, under one hold of the suite lock (a lock not obtained in
    --lock-timeout fails every selected check)."""
    if ctx.args.lock_scope != "run":
        return assemble(ctx, None)
    try:
        with SuiteLock(ctx.runner.lock, ctx.runner.lock_timeout):
            ctx.runner.held = True
            try:
                return assemble(ctx, None)
            finally:
                ctx.runner.held = False
    except LockTimeout as exc:
        return assemble(ctx, str(exc))


def assemble(ctx: Ctx, lock_error: str | None) -> dict:
    checks: dict = {}
    for kind in KINDS:
        if kind in ctx.kinds and lock_error:
            checks[kind] = {"status": "fail", "reasons": [lock_error]}
        elif kind in ctx.kinds:
            progress(f"{kind} ...")
            checks[kind] = CHECKS[kind](ctx)
            progress(f"{kind}: {checks[kind]['status']}")
        else:
            checks[kind] = {"status": "skipped", "reasons": []}
    completeness(ctx, checks)
    failures = [{"kind": k, "detail": r} for k in KINDS if checks[k]["status"] == "fail"
                for r in (checks[k].get("reasons") or ["failed"])]
    failed = sorted({f["kind"] for f in failures})
    return {
        "schema": REPORT_SCHEMA, "tool": "devtools/preflight.py",
        "base": ctx.base, "merge_base": ctx.merge_base, "head": ctx.head,
        "complete": not ctx.incomplete, "incomplete_reasons": ctx.incomplete,
        "changed_files": ctx.files, "checks": checks, "failures": failures, "failed_kinds": failed,
        "exit_code": exit_code_for(failed) | (0 if not ctx.incomplete else EXIT_INCOMPLETE), "exit_bits": EXIT_BITS,
    }


def render_markdown(rep: dict) -> str:
    verdict = "PASS" if rep["exit_code"] == 0 else "FAIL"
    lines = [f"# Preflight {rep['head'][:12]} (base {rep['base'][:12]}, merge-base {rep['merge_base'][:12]}): "
             f"{verdict}, exit {rep['exit_code']}", ""]
    if not rep["complete"]:
        lines += [f"**NOT VALID FOR HAND-BACK:** {'; '.join(rep['incomplete_reasons'])}", ""]
    c = rep["checks"]
    lines += ["| check | status |", "|---|---|"]
    for k in KINDS:
        lines.append(f"| {k} | {c[k]['status']} |")
    lines.append("")
    if c["mutation"].get("modules"):
        lines += ["Mutation (seed 1, cap 40, changed lines only):", "",
                  "| module | kind | bar | raw | without equivalents | status |", "|---|---|---|---|---|---|"]
        for m, r in sorted(c["mutation"]["modules"].items()):
            lines.append(f"| {m} | {r.get('kind')} | {r.get('bar')} | {r.get('score_raw')} | "
                         f"{r.get('score_without_equivalents')} | {r['status']} |")
        lines.append("")
    if "ruff" in c["lint"]:
        lines.append(f"Lint: ruff {c['lint']['ruff']['status']}; 2026 code harness "
                     f"{c['lint']['code_harness']['status']}; gitleaks {c['lint']['gitleaks']['status']}.")
        lines.append("")
    if c["repro"].get("repros"):
        gone = sum(1 for r in c["repro"]["repros"] if r["status"] == "gone")
        lines += [f"Repros: {gone}/{len(c['repro']['repros'])} break markers gone.", ""]
    if c["claims"].get("claims"):
        ok = sum(1 for r in c["claims"]["claims"] if r["status"] == "pass")
        lines += [f"Claims: {ok}/{len(c['claims']['claims'])} hold with a can-fail proof.", ""]
    if rep["failures"]:
        lines.append("Failures:")
        lines += [f"- {f['kind']}: {f['detail']}" for f in rep["failures"]]
        lines.append("")
    lines.append("Exit bits: " + ", ".join(f"{k} {v}" for k, v in EXIT_BITS.items())
                 + f", incomplete {EXIT_INCOMPLETE}; 2 usage error.")
    return "\n".join(lines) + "\n"


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------ CLI


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", default=".", help="the git checkout (default: current directory)")
    p.add_argument("--base", required=True, help="base ref (the lane base, e.g. 87e98a58)")
    p.add_argument("--head", required=True, help="head ref (a committed revision; uncommitted work is not judged)")
    p.add_argument("--lane", help="lane file (JSON/YAML): mutation tests per module, parity paths")
    p.add_argument("--bars", help=f"module classification file (default {DEFAULT_BARS})")
    p.add_argument("--equivalents", help="equivalent mutants with reasons (JSON/YAML)")
    p.add_argument("--repros", help="directory of red-team repros ({repros} in commands)")
    p.add_argument("--markers", help="markers file (JSON/YAML): each repro's command and break marker")
    p.add_argument("--claims", help="claims file (JSON/YAML): command, expected output, can_fail proof")
    p.add_argument("--require-parity", action="store_true", help="a missing switch-off parity test fails")
    p.add_argument("--only", help=f"comma list of {','.join(KINDS)} (the report is then not valid for hand-back)")
    p.add_argument("--out", help="output directory (default $TMPDIR/preflight-<head12>)")
    p.add_argument("--lock", default=DEFAULT_LOCK, help="shared suite lock")
    p.add_argument("--lock-timeout", type=float, default=7200.0, help="seconds to wait for the lock per command")
    p.add_argument("--nice", type=int, default=10)
    p.add_argument("--lock-scope", choices=("per-command", "run"), default="per-command",
                   help="per-command: take the suite lock around each command (the harness: each test run); "
                        "run: take it once and hold it for the whole preflight run (faster when other jobs hold "
                        "it for long runs)")
    p.add_argument("--ruff", default=RUFF_DEFAULT, help=f"ruff command (default {RUFF_DEFAULT!r})")
    p.add_argument("--gitleaks", default="auto", help="'auto' (PATH, then the tools copy), 'none', or a command")
    p.add_argument("--harness", help="mutation harness file (default: git show of the pinned commit)")
    p.add_argument("--code-harness-dir", help="directory with the 2026 code harness files (default: pinned commit)")
    p.add_argument("--allow-unpinned", action="store_true",
                   help="accept harness files that differ from the pins (marks the report not valid for hand-back)")
    p.add_argument("--mutation-remote", metavar="AGENT", help="delegate mutation to remote_test.sh MUTATION mode")
    p.add_argument("--remote-test", default=REMOTE_TEST_DEFAULT, help="remote_test.sh command")
    p.add_argument("--agent-worktree", help="the agent's worktree (default /home/claude/wt/AGENT)")
    return p


def is_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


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
    previous_term = signal.signal(signal.SIGTERM, on_sigterm) if is_main_thread() else None
    try:
        try:
            ctx = prepare(args, work)
            report = build_report(ctx)
        except UsageError as exc:
            print(f"preflight: {exc}", file=sys.stderr)
            return EXIT_USAGE
    finally:
        if ctx is not None:
            for t in list(ctx.trees):
                remove_tree(ctx, t)
        shutil.rmtree(work, ignore_errors=True)
        if previous_term is not None:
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
