#!/usr/bin/env python3
"""Repo-wide hygiene check (fix wave 25, founder ruling R-HYGIENE / H9). Standard library only.

Two halves:

``run`` — wraps ONE full suite run (any language) and fails it when, for that run:
  R1 tracked   a tracked file changed (``git status --porcelain`` differs after the run from before it, or a path it
               already listed before the run has different content after it; CI starts clean, so any difference is
               the suite's);
  R2 ignored   a new git-ignored file or directory appeared in the checkout (``git status --porcelain --ignored``,
               before vs after; build outputs a job made BEFORE the run are in the "before" set; paths given with
               --allow-ignored, e.g. a venv, are allowed);
  R3 tmp       the run's private TMPDIR is not empty at the end, or a new entry appeared directly in the system temp
               directory (/tmp) during the run (the suite runs with TMPDIR, TMP and TEMP pointing at a fresh private
               directory OUTSIDE /tmp, so anything new in /tmp was written past it; on a shared machine another
               process can create /tmp entries too — the names are printed so a person can tell; on a CI runner the
               machine is the job's alone, except for the OS itself: a systemd service started during the run gets
               a PrivateTmp= directory there, which is not counted when it is provably systemd's — see
               ``systemd_private_tmp``);
  R4 procs     a process the suite started is still alive after the suite's command exited. Tracked by process
               group and session (the suite starts as its own session leader), by an environment marker every
               descendant inherits unless it scrubs its environment, and — on Linux — by being the suite's child
               subreaper (PR_SET_CHILD_SUBREAPER), so even a double-forked, setsid'd, env-scrubbed grandchild is
               re-parented to this process and found. Elsewhere (macOS: no subreaper, table from ``ps``) the
               process group and its descendants are tracked, and (fix wave 26b, R26-1) the marker is read from each
               of this user's processes through sysctl KERN_PROCARGS2, so an orphan that left the group — setsid,
               setpgid, a double fork — is found while it keeps its environment. What escapes on macOS: an orphan
               that left the group AND scrubbed its environment, and one whose program is an Apple platform binary
               (/bin/sleep, /bin/sh: macOS withholds their environment). The checker's own ``ps`` helper is excluded
               by its pid. Each leftover is printed
               with pid, ppid, pgid, stat and its full command, then killed (by PID; they are this run's own) so
               the next job is not poisoned;
  R5 skips     a test was skipped for a reason not on the suite's expected-skip list (devtools/hygiene_allowlist.json,
               "expected_skips"); Go and Rust suites expect no skip or ignored test, the dashboard none;
  R6 tests     (ADR 0054) the suite collected no test or executed none (every one skipped); or — pytest, cargo and go
               suites, ``--base REV`` — a test that the SAME suite collects on the base commit REV is missing from
               this run and no docs/test-removals/*.md file changed between REV and HEAD lists it with a reason
               ("R6-identity"; additions need no file edit; a pytest function that keeps at least as many
               parametrized cases may change their ids; the base is extracted with ``git archive`` and listed with
               the suite's own runner — it fails closed when that cannot be done, and in GitHub Actions a pytest,
               cargo or go run without ``--base`` fails). Tests that exist on some OSes only are named in the
               allowlist ("platform_only_tests"): they must be present or absent by name as before. The node suite
               (its runner cannot list tests without running them) still compares its count with its row in
               docs/test-counts.md. ``--counts write`` rewrites the suite's row of that file, which is otherwise a
               generated, informational snapshot.

``lint`` — static rules over the whole tree:
  L1 wallclock a test asserts an UPPER bound on a wall-clock delta against a literal (Python: an ``assert``,
               ``self.assertLess*`` / ``assertTrue`` / ``assertFalse`` or an ``if … : raise / pytest.fail`` comparing ``time.time()/perf_counter()/monotonic()`` (or ``*_ns``) deltas — direct or
               through a local name — with a numeric literal; Rust/Go/TS: an ``elapsed``/``time.Since``/``Date.now()``
               delta compared with a literal duration). Fails unless an allowlist entry with a reason covers it. Lower
               bounds (delta >= literal) are not flagged: load can only lengthen elapsed time, so they cannot flake;
               CPU-time and same-work-ratio measurements are not wall-clock;
  L2 ports     a test binds or targets a hard-coded TCP port instead of port 0 / the port its child announced / the
               shared helper (an integer literal in 1024-65535 used as a port: ``bind((h, N))``, ``port=N``,
               ``"127.0.0.1:N"``, a ``*PORT*`` name or env entry set to a literal, a default port range literal);
  L3 counts    a README / docs/ci.md / ADR / ci.yml comment states a test count by hand (``N tests``, ``N/N passing``,
               ``N unit + M integration``, ``# N tests``) outside docs/test-counts.md. A count tied to a commit (a
               resolvable commit id in the same paragraph) is a historical record and allowed;
  L4 shared    the shared files are byte-identical in every service that has them (graceful_close.py, the shared
               graceful-close test files modulo their two service constants, tests/_procinfo.py with the shared port
               helper, tests/test_procinfo.py, tests/test_shared_ports.py, src/launch_guard.py — the launchers'
               switch-interval check and SIGTERM handling — and src/lookalikes.py, the shared lookalike fold) and graceful_close.py matches the sha256 the tests pin.

  L5 ci-order  (ADR 0054 rounds 9-10) in a ci.yml job that lists a base, anything but the canonical forms, or a
               step other than an action pinned by commit SHA, the canonical base step or an exact setup command
               (toolchain install, isolated `pip install`, `uv sync --frozen`, `cargo fetch --locked`), comes before
               its one pytest / cargo / go ``hygiene_check.py run``: a suite's base listing must happen before any
               HEAD-controlled code runs in its job. Read strictly; fails closed on any other form.

``counts`` — prints docs/test-counts.md's table, or (``--check``) verifies every suite row is well-formed.

``base`` — prints the commit a CI test job compares its test ids with (ADR 0054): a pull request's merge commit's
first parent (the base tip it was merged onto), a push's ``before`` commit (fetched when the clone lacks it), or
HEAD's first parent; exits 2 when none can be resolved, so the job fails closed.

Exit status: 0 clean, 1 violations, 2 usage/environment error. Every violation is printed as
``HYGIENE <rule> <suite-or-path>: <detail>``.
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST = REPO / "devtools" / "hygiene_allowlist.json"
COUNTS_DOC = REPO / "docs" / "test-counts.md"
PLUGIN_DIR = REPO / "devtools" / "pytest_plugin"
MARKER_ENV = "ZBM_HYGIENE_RUN"
REMOVALS_DIR = "docs/test-removals"
# Kinds whose runner can LIST a tree's tests without running them, so a run is compared, test by test, with the
# same suite on the base commit (ADR 0054). node --test has no list mode: the dashboard keeps its counted row.
IDENTITY_KINDS = ("pytest", "cargo", "go")

PY_SERVICES = ("detection-py", "fulfillment-py", "onboarding-py", "creative-py", "compliance-py", "verification-py",
               "clipper-network-py", "finance-py", "legal-py", "delivery-py", "security-py",
               "sales-py", "service-py", "influencer-py", "bizdev-py", "seo-py", "ooh-py", "client-portal-py")


def violation(rule: str, where: str, detail: str) -> str:
    return f"HYGIENE {rule} {where}: {detail}"


def load_allowlist() -> dict:
    return json.loads(ALLOWLIST.read_text())


# ======================================================================================================== run

def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"hygiene_check: git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def git_state() -> tuple[set[str], set[str]]:
    plain = {x for x in git("status", "--porcelain", "--untracked-files=all").splitlines() if x}
    ignored = {x[3:] for x in git("status", "--porcelain", "--ignored").splitlines() if x.startswith("!! ")}
    return plain, ignored


def dirty_digests(plain: set[str]) -> dict[str, str]:
    """sha256 of every path ``git status`` already lists before the run (a local checkout may be dirty; CI's is not):
    a suite that changes such a file again leaves its status line as it was, so R1 compares the CONTENT too
    (fix wave 25, E-C review: the E0 check compared status lines only)."""
    import hashlib
    out = {}
    for line in plain:
        path = line[3:].split(" -> ")[-1].strip('"')
        f = REPO / path
        try:
            out[path] = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "<not a file>"
        except OSError:
            out[path] = "<unreadable>"
    return out


def system_tmp() -> Path:
    # The system temp dir as the OS defines it, not as this process's TMPDIR says.
    return Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())


# systemd's PrivateTmp= directory: "systemd-private-<boot id, 32 hex>-<unit>.service-<6 random>" (systemd
# src/core/namespace.c, setup_one_tmp_dir). CI run 44622855476 (Nov 19 2026, live:security-py on 3.13) failed R3 on
# "systemd-private-…-systemd-timedated.service-JgwdsW": the Ubuntu runner started systemd-timedated mid-run.
SYSTEMD_PRIVATE_TMP = re.compile(r"^systemd-private-[0-9a-f]{32}-([A-Za-z0-9@:._\\-]+\.service)-[A-Za-z0-9]{6}\Z")


def systemd_private_tmp(name: str, st: os.stat_result | None, own_uid: int,
                        platform: str = sys.platform) -> str | None:
    """The unit name when a new system-temp entry is provably systemd's PrivateTmp= directory, else None.

    All of these must hold, so a suite cannot plant one: Linux; this checker (and so the suite it starts) does NOT
    run as root; the name has systemd's exact shape; and the entry itself (lstat, not followed) is a directory owned
    by root with mode 0700, as systemd makes it. A non-root suite cannot create a root-owned directory without
    privilege escalation (on a CI runner: sudo) — that one gap is stated in docs/ci.md, not closed."""
    if not platform.startswith("linux") or own_uid == 0 or st is None:
        return None
    m = SYSTEMD_PRIVATE_TMP.match(name)
    if m is None:
        return None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o700:
        return None
    return m.group(1)


def list_dir(p: Path) -> set[str]:
    try:
        return set(os.listdir(p))
    except OSError:
        return set()


def _set_subreaper() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(36, 1, 0, 0, 0) == 0          # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


def _reap_zombies() -> None:
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _proc_table() -> list[dict]:
    """Every process: pid, ppid, pgid, sid, state, cmd, and whether its environment carries the run marker."""
    rows = []
    if Path("/proc/self/stat").exists():
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                stat = Path(f"/proc/{d}/stat").read_text()
                rest = stat.rsplit(")", 1)[1].split()
                cmd = Path(f"/proc/{d}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
                try:
                    env = Path(f"/proc/{d}/environ").read_bytes()
                except OSError:
                    env = b""
            except (OSError, IndexError):
                continue
            rows.append({"pid": int(d), "state": rest[0], "stat": rest[0], "ppid": int(rest[1]), "pgid": int(rest[2]),
                         "sid": int(rest[3]), "cmd": cmd, "env": env})
        return rows
    # macOS / BSD: ps. `ps -ax` lists ITSELF, as a child of this checker: that row is the checker's own helper, never
    # the suite's, and is dropped by its pid (fix wave 26a, W26-1 — on every macOS job of CI #2 it was reported as
    # "still alive: ps -axo pid=,ppid=,pgid=,stat=,command="). Fix wave 26b (R26-1): the environment of each of this
    # user's processes is read as well (`_environ_of`), so the run marker finds an orphan that left the suite's
    # process group without a subreaper too — what `ps` itself no longer prints.
    helper = subprocess.Popen(["ps", "-axo", "pid=,ppid=,pgid=,uid=,stat=,command="], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True)
    out, _ = helper.communicate()
    me = os.getuid()
    for line in out.splitlines():
        f = line.split(None, 5)
        if len(f) < 5 or not f[0].isdigit() or int(f[0]) == helper.pid:
            continue
        pid = int(f[0])
        rows.append({"pid": pid, "ppid": int(f[1]), "pgid": int(f[2]), "sid": -1, "state": f[4][:1],
                     "stat": f[4], "cmd": f[5] if len(f) > 5 else "",
                     "env": _environ_of(pid) if f[3].isdigit() and int(f[3]) == me else b""})
    return rows


def _environ_of(pid: int) -> bytes:
    """A process's environment, NUL-separated, where the OS gives it to its owner; b"" otherwise (fix wave 26b,
    R26-1). macOS: sysctl KERN_PROCARGS2 — the source `ps -E` printed from — which answers for this user's processes
    and leaves the environment out for Apple's platform binaries (/bin/sleep, /bin/sh: their block ends at argv). Any
    other system on this path (the self-test's portable mode on Linux): /proc/<pid>/environ when readable."""
    if sys.platform != "darwin":
        try:
            with open(f"/proc/{pid}/environ", "rb") as fh:
                return fh.read()
        except OSError:
            return b""
    try:
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        size = ctypes.c_size_t(0)
        mib = (ctypes.c_int * 3)(1, 49, pid)                      # CTL_KERN, KERN_PROCARGS2
        if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 4:
            return b""
        buf = ctypes.create_string_buffer(size.value)
        if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            return b""
    except (OSError, AttributeError):
        return b""
    raw = buf.raw[:size.value]
    argc = int.from_bytes(raw[:4], sys.byteorder)
    _, _, rest = raw[4:].partition(b"\0")                        # the executable path, then NUL padding
    parts = rest.lstrip(b"\0").split(b"\0")
    return b"\0".join(x for x in parts[argc:] if x)


def leftover_processes(leader: int, token: str, subreaper: bool) -> list[dict]:
    """The suite's surviving processes: its process group / session (``leader``), anything carrying the run marker,
    every descendant of those, and — ONLY when this checker is the child subreaper — this checker's own children
    (orphans re-parented to it). Without a subreaper (macOS) a child of this checker is one of its own helpers
    (``ps``), never the suite's, so it is not walked (fix wave 26a, W26-1)."""
    me = os.getpid()
    rows = [r for r in _proc_table() if r["pid"] != me and r["state"] != "Z"]
    by_parent: dict[int, list[dict]] = {}
    for r in rows:
        by_parent.setdefault(r["ppid"], []).append(r)
    found: dict[int, dict] = {}
    marker = f"{MARKER_ENV}={token}".encode()
    for r in rows:
        if r["pgid"] == leader or r["sid"] == leader or marker in r["env"].split(b"\0"):
            found[r["pid"]] = r
    todo = ([r["pid"] for r in by_parent.get(me, [])] if subreaper else []) + list(found)   # orphans + descendants
    while todo:
        pid = todo.pop()
        row = next((r for r in rows if r["pid"] == pid), None)
        if row is None:
            continue
        found[pid] = row
        todo.extend(k["pid"] for k in by_parent.get(pid, []) if k["pid"] not in found)
    return sorted(found.values(), key=lambda r: r["pid"])


def kill_pids(pids: list[int]) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in pids:
            try:
                os.kill(p, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _reap_zombies()
            alive = []
            for p in pids:
                try:
                    os.kill(p, 0)
                    alive.append(p)
                except ProcessLookupError:
                    pass
            if not alive:
                return
            time.sleep(0.05)


def _count_from_output(kind: str, text: str) -> int | None:
    if kind == "cargo":
        tot = 0
        found = False
        for m in re.finditer(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", text):
            found = True
            tot += sum(int(x) for x in m.groups())
        return tot if found else None
    if kind == "go":
        names = re.findall(r"^=== RUN\s+(\S+)$", text, re.M)
        return len([n for n in names if "/" not in n]) if names else None
    if kind == "node":
        m = re.findall(r"^# tests (\d+)$", text, re.M)
        return int(m[-1]) if m else None
    return None


def _names_from_output(kind: str, text: str) -> set[str] | None:
    """Names of the tests that ran, as the runner prints them (cargo: ``test <name> ... <outcome>``; go: top-level
    ``=== RUN <name>``); None for a kind whose output names no tests here (pytest, node)."""
    if kind == "cargo":
        return set(re.findall(r"^test (\S+) \.\.\. ", text, re.M))
    if kind == "go":
        return {n for n in re.findall(r"^=== RUN\s+(\S+)$", text, re.M) if "/" not in n}
    return None


def current_os() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform


def platform_only(allow: dict, suite: str) -> list[dict]:
    """The suite's tests that exist on some OSes only (allowlist "platform_only_tests"): each entry names the test
    as the runner prints it, the OSes it runs on (``only_on``, sys.platform names, "linux" for Linux) and why.
    docs/test-counts.md's row counts EVERY listed test; on an OS outside a test's ``only_on`` that test must be
    absent and the expected count is one lower per such test (fix wave 26a, W26-5: an anonymous per-OS number
    applied silently before)."""
    return allow.get("platform_only_tests", {}).get(suite, [])


def platform_note(entries: list[dict]) -> str:
    """The docs/test-counts.md "Platform-only tests" cell for a suite (generated from the allowlist)."""
    if not entries:
        return "—"
    return "; ".join(f"`{e['test']}` only on {', '.join(e['only_on'])}" for e in entries)


def _skips_from_output(kind: str, text: str) -> list[dict]:
    if kind == "cargo":
        names = re.findall(r"^test (\S+) \.\.\. ignored(?:,.*)?$", text, re.M)
        total = sum(int(x) for x in re.findall(r"test result: \w+\. \d+ passed; \d+ failed; (\d+) ignored", text))
        if len(names) != total or len(set(names)) != len(names):
            return [{"nodeid": "(cargo)", "kind": "ignored", "reason": f"{total} ignored test(s); missing or duplicate names"}] if total or names else []
        return [{"nodeid": n, "kind": "ignored", "reason": "cargo test ignored"} for n in names]
    if kind == "go":
        return [{"nodeid": n, "kind": "skip", "reason": "go test SKIP"} for n in re.findall(r"--- SKIP: (\S+)", text)]
    if kind == "node":
        m = re.findall(r"^# skipped (\d+)$", text, re.M)
        n = int(m[-1]) if m else 0
        return [{"nodeid": "(node)", "kind": "skip", "reason": f"{n} skipped test(s)"}] if n else []
    return []


COLD_CHILD = "cold_tests::held_blocking_child"
COLD_PARENT = "devtools/test_cold_ledger_shutdown.py"
COLD_METHODS = {"test_held_blocking_write_waits_then_persists", "test_timeout_unknown_and_queued_job", "test_accepted_http_body_drains_before_clean_exit"}

def cold_child_contract(root=None):
    """Exact source/mandatory CI parent linkage; no aggregate ignored allowance."""
    root = Path(root) if root is not None else REPO
    source = root / "services/ledger-rust/src/bin/server.rs"
    if not source.exists() or "mod cold_tests" not in source.read_text():
        return ["native child fixture source absent"]
    text = source.read_text()
    if not re.search(r"mod cold_tests\s*\{[\s\S]*?#\[test\]\s*#\[ignore\]\s*fn held_blocking_child\(", text):
        return ["native child fixture declaration changed"]
    parent = root / COLD_PARENT
    try:
        tree = ast.parse(parent.read_text())
        tests = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}
        literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    except (OSError, SyntaxError):
        return ["native parent test unavailable"]
    if tests != COLD_METHODS or COLD_CHILD not in literals or not {"--ignored", "--exact"} <= literals:
        return ["native parent methods or exact child invocation changed"]
    workflow = root / ".github/workflows/ci.yml"
    try: ci = workflow.read_text()
    except OSError: return ["native parent CI missing"]
    step = re.search(r"(?m)^      - name: Native Ledger shutdown parent regression\n([\s\S]*?)(?=^      - |^  [^ ]|\Z)", ci)
    if step is None: return ["mandatory native parent CI step missing"]
    block = step.group(1)
    required = ["--suite python:cold-ledger-shutdown --kind pytest", "--allow-ignored services/ledger-rust/target", "python3 -B -m pytest -q -p no:cacheprovider " + COLD_PARENT,
                "set +e", '2>&1 | tee "$RUNNER_TEMP/cold-ledger.log"', "code=${PIPESTATUS[0]}",
                'python3 devtools/ci_annotate.py --log "$RUNNER_TEMP/cold-ledger.log" --code "$code" --suite "python:cold-ledger-shutdown"',
                'exit "$code"']
    if any(x not in block for x in required) or re.search(r"(?m)^        (?:if|continue-on-error):", block) or "--counts off" in block or "|| true" in block:
        return ["native parent CI is not mandatory/counted"]
    return []

def orchestrated_ignore(suite, skipped):
    return suite == "rust:ledger-rust" and skipped == {"nodeid": COLD_CHILD, "kind": "ignored", "reason": "cargo test ignored"} and not cold_child_contract()


# ============================================================================================ R6 test identity
# ADR 0054. A run is compared, test by test, with the same suite collected on the base commit: a test the base has
# and the run lacks must be listed, with a reason, in a docs/test-removals/*.md file the change itself adds or edits.
# Additions need no edit anywhere, so two branches that add tests to one suite never touch the same line.

# Example functions count too: `go test -list` prints those with an `// Output:` comment, and they run (`=== RUN`)
GO_TEST_ID = re.compile(r"^(?:Test|Fuzz|Example)\w*$")


def _executed_from_output(kind: str, text: str) -> int | None:
    """How many tests actually RAN (passed or failed; skipped and ignored ones did not), from the runner's output."""
    if kind == "cargo":
        m = re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed;", text)
        return sum(int(p) + int(f) for p, f in m) if m else None
    if kind == "go":
        return len(re.findall(r"^--- (?:PASS|FAIL): \S+", text, re.M))
    if kind == "node":
        p = re.findall(r"^# pass (\d+)$", text, re.M)
        f = re.findall(r"^# fail (\d+)$", text, re.M)
        return int(p[-1]) + int(f[-1]) if p and f else None
    return None


def _ids_from_listing(kind: str, text: str) -> Counter:
    """The ids a list-only run prints: cargo ``cargo test -- --list`` (``<name>: test``; benchmarks are not run by
    ``cargo test`` and are left out), go ``go test -list .`` (one top-level name per line)."""
    if kind == "cargo":
        return Counter(re.findall(r"^(.+): test$", text, re.M))
    return Counter(x.strip() for x in text.splitlines() if GO_TEST_ID.match(x.strip()))


def pytest_function(nodeid: str) -> str:
    """A pytest node id without its parametrization: ``a.py::C::test_f[x-1]`` -> ``a.py::C::test_f``."""
    i = nodeid.find("::")
    b = nodeid.find("[", i) if i != -1 else -1
    return nodeid[:b] if b != -1 else nodeid


def _resolve_commit(rev: str) -> str | None:
    if not rev or rev.startswith("-"):
        return None
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd=REPO,
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def extract_tree(sha: str, dest: Path, fresh: bool = False) -> str | None:
    """The committed tree of ``sha`` into ``dest`` (``git archive``; nothing in the checkout or .git changes).
    ``fresh``: ``dest`` must not exist yet (nothing may have been planted in it). Returns an error message, or None."""
    if fresh and os.path.lexists(dest):
        return f"{dest} already exists before the base was extracted; refusing to list a planted tree"
    dest.mkdir(parents=True, exist_ok=not fresh)
    p = subprocess.Popen(["git", "archive", "--format=tar", sha], cwd=REPO, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    assert p.stdout is not None
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tf:
            tf.extractall(dest, filter="data")
    except (tarfile.TarError, OSError, TypeError) as e:
        p.kill()
        p.wait()
        return f"could not extract {sha}: {e}"
    err = p.stderr.read().decode(errors="replace") if p.stderr else ""
    if p.wait() != 0:
        return f"git archive {sha} failed: {err.strip()}"
    return None


def tree_manifest(root: Path) -> dict[str, str]:
    """Every entry under ``root`` with its sha256 (files), link target (symlinks) or "dir", to verify that the
    extracted base tree is exactly what ``git archive`` wrote when its listing starts."""
    import hashlib
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            rel = str(p.relative_to(root))
            if p.is_symlink():
                out[rel] = "link:" + os.readlink(p)
            elif p.is_dir():
                out[rel] = "dir"
            else:
                try:
                    out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
                except OSError:
                    out[rel] = "<unreadable>"
    return out


PTH_QUERY = r"""
import json, os, site, sys, sysconfig
# Over-scan, failing closed (AEGIS rt-counterfeit rounds 6-7): every prefix site.py could take site-packages from,
# whatever `include-system-site-packages` says (site.py reads a missing key as true; under -I -S Python 3.14 already
# reports the venv as sys.prefix, 3.13 the base). site.venv() looks for exe_dir/pyvenv.cfg, then
# dirname(exe_dir)/pyvenv.cfg, and in BOTH cases sets sys.prefix = dirname(exe_dir) (round 7: a pyvenv.cfg copied
# into bin/ made dirname(cfg) = bin, missing the venv root). exe_dir is taken from the UNRESOLVED interpreter path
# (the listing's own command, argv[1], and sys.executable) and from the resolved one.
given = sys.argv[1:]
exes = [x for x in given + [sys.executable] if x]
exes += [os.path.realpath(x) for x in list(exes)]
prefixes = [sys.prefix, sys.exec_prefix, getattr(sys, "base_prefix", sys.prefix),
            getattr(sys, "base_exec_prefix", sys.exec_prefix)]
base_exe = getattr(sys, "_base_executable", "") or ""
exes += [x for x in (base_exe, os.path.realpath(base_exe) if base_exe else "") if x]
cfgs = []
exe_dirs = []
for exe in dict.fromkeys(os.path.abspath(x) for x in exes):
    exe_dir = os.path.dirname(exe)
    exe_dirs.append(exe_dir)
    prefixes.append(os.path.dirname(exe_dir))
    for cfg in (os.path.join(exe_dir, "pyvenv.cfg"), os.path.join(os.path.dirname(exe_dir), "pyvenv.cfg")):
        if os.path.isfile(cfg):
            cfgs.append(cfg)
            prefixes += [os.path.dirname(exe_dir), os.path.dirname(cfg)]
for cfg in dict.fromkeys(cfgs):
    for line in open(cfg, encoding="utf-8", errors="replace"):
        k, _, v = line.partition("=")
        if k.strip().lower() == "home" and v.strip():
            home = v.strip()
            exe_dirs += [home, os.path.realpath(home)]
            prefixes.append(os.path.dirname(home))
            prefixes.append(os.path.dirname(os.path.dirname(os.path.realpath(os.path.join(home, "python3")))))
prefixes = list(dict.fromkeys(os.path.normpath(p) for p in prefixes if p))
dirs = list(site.getsitepackages(prefixes))
ver = "python%d.%d" % sys.version_info[:2]
for p in prefixes:
    for lib in ("lib", "lib64", getattr(sys, "platlibdir", "lib")):     # uv venvs: lib64 next to lib
        dirs.append(os.path.join(p, lib, ver, "site-packages"))
    for key in ("purelib", "platlib"):
        try:
            dirs.append(sysconfig.get_paths(vars={"base": p, "platbase": p, "installed_base": p,
                                                  "installed_platbase": p})[key])
        except Exception:
            pass
paths = sysconfig.get_paths()
print(json.dumps({"site": list(dict.fromkeys(dirs)), "path": sys.path, "prefixes": prefixes, "cfgs": cfgs,
                  "exe_dirs": list(dict.fromkeys(os.path.normpath(x) for x in exe_dirs)),
                  "stdlib": [paths["stdlib"], paths["platstdlib"]]}))
"""
CUSTOMIZE = ("sitecustomize", "usercustomize")


def _tree_digest(p: Path) -> str:
    """sha256 of a module file, or of a package directory (every file but __pycache__, by relative path)."""
    import hashlib
    if p.is_file():
        return hashlib.sha256(p.read_bytes()).hexdigest()
    h = hashlib.sha256()
    for f in sorted(x for x in p.rglob("*") if x.is_file() and "__pycache__" not in x.parts):
        h.update(str(f.relative_to(p)).encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def _module_copies(name: str, dirs: list[str]) -> list[Path]:
    """Every file or package that ``import name`` could load from ``dirs`` (top-level name only)."""
    out = []
    top = name.split(".")[0]
    for d in dirs:
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for e in entries:
            if e == top or (e.startswith(top + ".") and not e.endswith((".pth", ".dist-info", ".egg-info"))):
                out.append(Path(d) / e)
    return out


def pth_code_lines(data: bytes) -> list[str]:
    """Every line of a .pth that site.py would exec on ANY supported Python, read conservatively: decoded as
    utf-8-sig (3.13+), as utf-8 without stripping a BOM (3.12's locale TextIOWrapper on a UTF-8 locale) and as
    latin-1 (any other locale; never fails); split by str.splitlines (3.13+, which also breaks on \\f, \\v, \\x1c-\\x1e,
    \\x85, U+2028/9) and by universal newlines (3.12); a line counts when, after leading white space and BOMs,
    it starts with `import` and a space or tab (site.py itself needs no leading space; this is stricter)."""
    import locale
    texts = []
    for enc in ("utf-8-sig", "utf-8", "latin-1", locale.getpreferredencoding(False)):
        try:
            texts.append(data.decode(enc))
        except (UnicodeDecodeError, LookupError):
            continue
    out: list[str] = []
    for t in texts:
        for lines in (t.splitlines(), re.split(r"\r\n|\r|\n", t)):
            for ln in lines:
                body = ln.lstrip(" \t\ufeff")
                if re.match(r"import[ \t]", body) and ln not in out:
                    out.append(ln)
    return out


def check_pth_files(python: str, allow: dict | None = None, extra_dirs: tuple = ()) -> str | None:
    """Start-up code on the listing interpreter fails closed unless it is pinned (AEGIS rt-counterfeit rounds 3-8):
    - no ``*._pth`` file may sit next to any executable the scan computes (the listing interpreter as given and
      resolved, the scan's own, the base executable, pyvenv.cfg's ``home``): one replaces sys.path entirely;
    - every .pth file on its site-packages paths must be allowlisted by name AND sha256 ("pth_files"), code or
      not; its path lines add directories (scanned below) and may not name a non-directory unless pinned;
    - every sys.path entry the scan sees that exists but is not a directory (a zip, an egg) must be pinned by
      sha256 ("path_files"): its contents are not scanned;
    - PASS 2, against the COMPLETE set of directories gathered in pass 1 (site dirs, the -I -S sys.path,
      ``extra_dirs`` and every path-line directory, to a fixed point): every non-stdlib module an allowlisted .pth's
      code line imports is pinned by the sha256 of each copy ("modules"), and no ``sitecustomize`` /
      ``usercustomize`` module or package exists except the interpreter's own stdlib one ("stdlib_customize").
    Asked with ``-I -S`` so nothing runs while it is asked. Returns an error, or None."""
    import hashlib
    allow = load_allowlist() if allow is None else allow
    known = {e["name"]: e for e in allow.get("pth_files", []) if e.get("name") and e.get("why") and e.get("sha256")}
    stdlib_ok = {h for e in allow.get("stdlib_customize", []) if e.get("why") for h in e.get("sha256", [])}
    files_ok = {h for e in allow.get("path_files", []) if e.get("why") for h in e.get("sha256", [])}
    try:
        given = python if os.sep in python else shutil.which(python)
        if not given:
            return f"could not find the listing interpreter {python!r} on PATH; the listings fail closed"
        # the listing's own interpreter path, unresolved (a venv's bin/python symlink), as site.py sees it
        given = os.path.abspath(given)
        # a ._pth beside the interpreter is checked BEFORE it is run (it may not even start with one)
        pre_dirs = [os.path.dirname(given), os.path.dirname(os.path.realpath(given))]
        # and the base executable's directory that a pyvenv.cfg beside it names (`home`): CPython honours a ._pth
        # there too, and the interpreter may then not start, so it is read here, before the interpreter runs
        exe_dir = os.path.dirname(given)
        for cfg in (os.path.join(exe_dir, "pyvenv.cfg"), os.path.join(os.path.dirname(exe_dir), "pyvenv.cfg")):
            try:
                for line in open(cfg, encoding="utf-8", errors="replace"):
                    k, _, v = line.partition("=")
                    if k.strip().lower() == "home" and v.strip():
                        pre_dirs += [v.strip(), os.path.realpath(v.strip())]
            except OSError:
                pass
        bad = [f"{Path(d) / n} (a ._pth file replaces sys.path)" for d in dict.fromkeys(pre_dirs)
               for n in (sorted(os.listdir(d)) if os.path.isdir(d) else []) if n.endswith("._pth")]
        r = subprocess.run([given, "-I", "-S", "-c", PTH_QUERY, given], capture_output=True, text=True, timeout=60)
        if bad and r.returncode != 0:
            return ("the listing interpreter has start-up code that is not allowlisted, so the listings fail closed: "
                    + "; ".join(bad))
        q = json.loads(r.stdout)
        sitedirs, path, stdlib = list(q["site"]), list(q["path"]), [str(Path(x).resolve()) for x in q["stdlib"]]
        exe_dirs = list(q["exe_dirs"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        return f"could not ask {python} for its site-packages paths: {e}"
    sha = lambda b: hashlib.sha256(b).hexdigest()
    # ._pth next to any executable: it replaces sys.path wholesale (round 8)
    for d in dict.fromkeys(exe_dirs + pre_dirs):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        bad += [f"{Path(d) / n} (a ._pth file replaces sys.path)" for n in names
                if n.endswith("._pth") and f"{Path(d) / n} (a ._pth file replaces sys.path)" not in bad]

    def non_dir(entry: str, why: str) -> None:
        """An existing path entry that is not a directory (zip, egg, file): its contents are not scanned."""
        f = Path(entry)
        try:
            ok = f.is_file() and sha(f.read_bytes()) in files_ok
        except OSError:
            ok = False
        if not ok:
            bad.append(f"{f} ({why} that is not a directory; pin its sha256 in path_files)")

    # PASS 1: every directory start-up can put on sys.path, to a fixed point
    every: list[str] = []

    def add(dirpath: str, why: str) -> bool:
        if not dirpath or not os.path.lexists(dirpath):
            return False
        if not os.path.isdir(dirpath):
            non_dir(dirpath, why)
            return False
        dirpath = os.path.abspath(dirpath)
        if dirpath in every:
            return False
        every.append(dirpath)
        return True

    for x in sitedirs:
        add(x, "a site directory")
    for x in path:
        add(x, "a sys.path entry")
    for x in extra_dirs:
        add(str(x), "the listing's directory")
    pinned_pth: list[tuple[Path, bytes, dict]] = []
    seen_pth: set[str] = set()
    # site.py reads .pth files in site directories only (never in a directory a path line adds), so one sweep over
    # the site directories gathers every directory (round 9: the earlier fixed-point loop could never iterate)
    for d in [x for x in sitedirs if os.path.isdir(x)]:
        for n in sorted(os.listdir(d)):
            if not n.endswith(".pth") or str(Path(d) / n) in seen_pth:
                continue
            f = Path(d) / n
            seen_pth.add(str(f))
            try:
                data = f.read_bytes()
            except OSError:
                bad.append(f"{f} (unreadable)")
                continue
            e = known.get(n)
            # EVERY allowlisted .pth is pinned by sha256, code or not (round 5)
            if e is None:
                bad.append(f"{f} (not in the allowlist's pth_files)")
                continue
            if sha(data) not in e.get("sha256", []):
                bad.append(f"{f} (sha256 {sha(data)} is not allowlisted for {n})")
                continue
            pinned_pth.append((f, data, e))
            # path lines, read EXACTLY as site.addpackage reads them (round 9): relative to the site dir, `#` and
            # blank lines skipped, and only a line starting with "import " or "import\t" is code — `importdir` is
            # a directory
            for t in {data.decode(enc, errors="replace") for enc in ("utf-8-sig", "utf-8", "latin-1")}:
                for ln in t.splitlines():
                    if not ln.strip() or ln.startswith("#") or ln.startswith(("import ", "import\t")):
                        continue
                    add(os.path.join(d, ln.rstrip()), f"a path line of {n}")

    # PASS 2: module pins and sitecustomize / usercustomize against the complete set
    for f, data, e in pinned_pth:
        code = pth_code_lines(data)
        if not code:
            continue
        text = "\n".join(code)
        mods = set(re.findall(r"\bimport\s+([A-Za-z_][\w.]*)", text))
        mods |= set(re.findall(r"__import__\(\s*['\"]([A-Za-z_][\w.]*)['\"]", text))
        pinned = e.get("modules", {})
        # every module the entry pins is checked too, not only the ones its code names (round 12: coloredlogs.pth
        # names coloredlogs, which imports humanfriendly)
        for m in sorted(mods | set(pinned)):
            top = m.split(".")[0]
            if top in getattr(sys, "stdlib_module_names", ()) and top not in pinned:
                continue
            want = set(pinned.get(top, []))
            if not want:
                bad.append(f"{f} imports {top}, which the allowlist does not pin by sha256")
                continue
            for c in _module_copies(top, every):
                got = _tree_digest(c)
                if got not in want:
                    bad.append(f"{c} (imported by the allowlisted {f.name}; sha256 {got} is not allowlisted)")
    for d in every:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            stem = n.split(".")[0]
            if stem in CUSTOMIZE and not n.endswith((".dist-info", ".egg-info")):
                f = Path(d) / n
                in_stdlib = any(str(f.resolve().parent) == s for s in stdlib)
                if not (in_stdlib and f.is_file() and n.endswith(".py")
                        and sha(f.read_bytes()) in stdlib_ok):
                    bad.append(f"{f} (a {stem} module runs at start-up)")
    if bad:
        return ("the listing interpreter has start-up code that is not allowlisted, so the listings fail closed: "
                + "; ".join(dict.fromkeys(bad)))
    return None


# Full listings (AEGIS rt-counterfeit H1, fix of 6025616d): the run's own command may narrow what runs (pytest -k,
# -m, --deselect, explicit paths, PYTEST_ADDOPTS, ini addopts; cargo `-- --skip`; a go package pattern). The suite is
# therefore listed IN FULL, on the base and on HEAD, with a fixed command that takes none of the run's selection:
# the identity check compares the two full listings, and the coverage check requires every test of HEAD's full
# listing to have an outcome in the run itself.

# Where each suite lives and what its full listing collects. A suite not named here lives in services/<name> (or
# apps/<name>) and is collected from there with no path arguments.
SUITE_CWD = {"python:cold-ledger-shutdown": "."}
SUITE_PATHS = {"python:cold-ledger-shutdown": ["devtools/test_cold_ledger_shutdown.py"]}
PYTEST_BOOT = ("import sys; sys.path.insert(1, {plugin!r}); import pytest; "
               "sys.exit(pytest.main(sys.argv[1:] + ['-p', 'zbm_pytest_hygiene', "
               "'-o', 'tmp_path_retention_policy=none']))")


def suite_home(suite: str, tree: Path = REPO) -> str | None:
    """The directory (relative to ``tree``) a suite id conventionally runs from, or None when ``tree`` has none."""
    if suite in SUITE_CWD:
        return SUITE_CWD[suite]
    name = suite.partition(":")[2]
    for d in ("services", "apps"):
        if name and (tree / d / name).is_dir():
            return f"{d}/{name}"
    return None


def listing_plugins(allow: dict | None = None) -> list[str]:
    """The pytest plugins a full listing loads besides the hygiene plugin (allowlist "listing_plugins", each with a
    reason). Plugin autoloading is OFF in the listings, so nothing a branch installs or injects can shape them."""
    allow = load_allowlist() if allow is None else allow
    return [e["plugin"] for e in allow.get("listing_plugins", []) if e.get("plugin") and e.get("why")]


def full_listing_command(kind: str, run_cmd: list[str], suite: str, plugins: list[str] | None = None) -> list[str]:
    """The fixed command that lists every test of the suite. Only the interpreter / tool and ``--locked`` come from
    the run's command; no selection argument does."""
    if kind == "pytest":
        i = run_cmd.index("-m")
        extra = [x for name in (listing_plugins() if plugins is None else plugins) for x in ("-p", name)]
        # -s: no user site-packages (with PYTHONNOUSERSITE=1 and PYTHONUSERBASE dropped, round 3)
        return run_cmd[:1] + ["-s"] + run_cmd[1:i] + ["-c", PYTEST_BOOT.format(plugin=str(PLUGIN_DIR)), "--collect-only", "-q", "-p",
                              "no:cacheprovider", *extra, "-o", "addopts=", *SUITE_PATHS.get(suite, [])]
    if kind == "cargo":
        return [run_cmd[0], "test"] + (["--locked"] if "--locked" in run_cmd else []) + ["--", "--list"]
    return [run_cmd[0], "test", "-list", ".", "./..."]


LIST_TIMEOUT = 1800      # seconds: a listing that hangs fails closed (cargo's builds the base from scratch)
LISTING_ENV_DROP = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONPATH", "ZBM_HYGIENE_RESULTS", "PYTHONUSERBASE",
                    "PYTHONSTARTUP", "PYTHONHOME", "PYTHONSAFEPATH", "PYTHONINSPECT", "PYTHONPLATLIBDIR",
                    "PYTHONEXECUTABLE",
                    # the variables that change what an allowlisted .pth does at start-up (round 12): coloredlogs.pth
                    # imports coloredlogs and installs its log handler only when COLOREDLOGS_AUTO_INSTALL is set;
                    # distutils-precedence.pth reads SETUPTOOLS_USE_DISTUTILS. Dropped, the listings get the
                    # pinned default of each.
                    "COLOREDLOGS_AUTO_INSTALL", "SETUPTOOLS_USE_DISTUTILS")


def list_suite(kind: str, lcmd: list[str], cwd: Path, env: dict, work: Path, tag: str,
               timeout: float = LIST_TIMEOUT) -> tuple[Counter | None, str]:
    """Run a full listing in ``cwd``; (ids, note), ids None when the listing failed (the caller fails closed).
    pytest listings get no plugin from the job: autoload off, PYTEST_PLUGINS / PYTEST_ADDOPTS cleared, PYTHONPATH
    the listing's own directory (AEGIS rt-counterfeit round 2)."""
    ltmp = work / f"{tag}-tmp"
    ltmp.mkdir(exist_ok=True)
    lenv = {k: v for k, v in env.items() if k not in LISTING_ENV_DROP}
    lenv.update(TMPDIR=str(ltmp), TMP=str(ltmp), TEMP=str(ltmp), **{MARKER_ENV: uuid.uuid4().hex})
    results = work / f"{tag}-results.json"
    if kind == "pytest":
        lenv.update(ZBM_HYGIENE_RESULTS=str(results), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONPATH=str(cwd),
                    PYTHONNOUSERSITE="1")
    print(f"hygiene_check: full listing ({tag}) in {cwd}: {shlex.join(lcmd)}", flush=True)
    try:
        # stdout and stderr apart (ADR 0054 round 11): the listing is parsed from stdout only, so nothing a build
        # script or the suite writes to stderr can split, join or add a listing line
        p = subprocess.Popen(lcmd, cwd=cwd, env=lenv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        timed_out = False
        try:
            out_b, err_b = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        try:
            os.killpg(p.pid, signal.SIGKILL)       # nothing a listing started may outlive it
        except (ProcessLookupError, PermissionError):
            pass
        if timed_out:
            out_b, err_b = p.communicate()
            return None, f"the {tag} listing did not finish within {timeout:g} s"
    except OSError as e:
        return None, f"the {tag} listing could not start: {e}"
    finally:
        shutil.rmtree(ltmp, ignore_errors=True)
    text = out_b.decode(errors="replace")
    tail = "\n".join((text + "\n" + err_b.decode(errors="replace")).splitlines()[-25:])
    if kind == "pytest":
        try:
            res = json.loads(results.read_text())
        except (OSError, ValueError):
            return None, f"pytest wrote no collection results for the {tag} (exit {p.returncode}):\n{tail}"
        finally:
            results.unlink(missing_ok=True)
        if p.returncode == 5 and not res.get("nodeids"):
            return Counter(), f"the {tag} collects no test in this suite"
        if p.returncode != 0:
            return None, f"pytest could not collect the {tag} (exit {p.returncode}):\n{tail}"
        return Counter(res.get("nodeids", [])), ""
    if p.returncode != 0:
        return None, f"the {tag} listing exited {p.returncode}:\n{tail}"
    return _ids_from_listing(kind, text), ""


def _ran_from_output(kind: str, text: str) -> Counter:
    """The tests that have an outcome in the run (cargo: ok/FAILED/ignored; go: top-level PASS/FAIL/SKIP)."""
    if kind == "cargo":
        return Counter(re.findall(r"^test (.+?) \.\.\. (?:ok|FAILED|ignored)", text, re.M))
    # an outcome line alone is not enough: a test can print "--- PASS: TestX" itself (AEGIS rt-counterfeit round 2);
    # the runner's own `=== RUN` line must be there too (forging both fools the old count check as well)
    outs = Counter(n for n in re.findall(r"^--- (?:PASS|FAIL|SKIP): (\S+)", text, re.M) if GO_TEST_ID.match(n))
    runs = Counter(n for n in re.findall(r"^=== RUN\s+(\S+)$", text, re.M) if GO_TEST_ID.match(n))
    return outs & runs


def coverage_problems(suite: str, listing: Counter, ran: Counter, kind: str = "") -> list[str]:
    """Every test of HEAD's full listing must have an outcome in the run (a skip is an outcome; R5 judges it).
    pytest: per function and its number of cases, as the identity check (the listing and the run collect separately,
    and some parameter ids are not reproducible between two collections)."""
    if kind == "pytest":
        lf: Counter = Counter(pytest_function(i) for i in listing.elements())
        rf: Counter = Counter(pytest_function(i) for i in ran.elements())
        short = {f for f in lf if rf[f] < lf[f]}
        missing = sorted(i for i in (listing - ran).elements() if pytest_function(i) in short)
    else:
        missing = sorted((listing - ran).elements())
    if not missing:
        return []
    shown = ", ".join(missing[:20]) + (f" … and {len(missing) - 20} more" if len(missing) > 20 else "")
    return [violation("R6-coverage", suite, f"{len(missing)} test(s) of the suite's full listing did not run "
                                            f"(narrowed by the command, its environment or the suite's own code?): "
                                            f"{shown}")]


def _git_ok(*args: str) -> str | None:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def suite_on_base(sha: str, suite: str, cwd_rel: str) -> str | None:
    """Evidence that ``suite`` existed on the base although ``cwd_rel`` does not: its row in the base's
    docs/test-counts.md, its id in the base's ci.yml, its conventional directory on the base, or files of
    ``cwd_rel`` that git sees as renamed from elsewhere. None when the suite is truly new."""
    counts = _git_ok("show", f"{sha}:docs/test-counts.md") or ""
    if re.search(rf"^\| `{re.escape(suite)}` \| \d+ \|", counts, re.M):
        return f"its row in the base's docs/test-counts.md"
    ci = _git_ok("show", f"{sha}:.github/workflows/ci.yml") or ""
    name = suite.partition(":")[2]
    if re.search(rf"--suite \"?{re.escape(suite)}\"?(?:\s|$)", ci) or (
            suite.startswith("python:") and name and re.search(rf"(?m)^\s*-\s*{re.escape(name)}\s*$", ci)):
        return "its id in the base's ci.yml"
    for d in ([SUITE_CWD[suite]] if suite in SUITE_CWD else [f"services/{name}", f"apps/{name}"] if name else []):
        if _git_ok("cat-file", "-e", f"{sha}:{d}") is not None and d != cwd_rel:
            return f"its directory {d} on the base"
    # no pathspec: git pairs a rename only when both sides are in the diff
    moved = _git_ok("diff", "-M", "--name-status", "--diff-filter=R", sha, "HEAD") or ""
    olds = sorted({f[1] for f in (ln.split("\t") for ln in moved.splitlines() if ln.startswith("R"))
                   if len(f) >= 3 and (cwd_rel == "." or f[2] == cwd_rel or f[2].startswith(cwd_rel + "/"))})
    if olds:
        return f"files renamed into {cwd_rel} from {olds[0]}"
    return None


REMOVAL_LINE = re.compile(r"^- `([^`]+)` `(.+?)` (?:--|-) (\S.*?)\s*$")
MOVED_PREFIX = "moved: "
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), "-")
_QUOTES = dict.fromkeys(map(ord, "\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\u00ab\u00bb\u2039\u203a\u00b4`\""),
                        "'")


def removal_key(line: str) -> tuple[str, str, str]:
    """A removal line as compared with the base's lines (AEGIS rt-counterfeit round 2): NFKC, every dash and quote
    unified, white space collapsed, casefolded, and the reason without punctuation, so a near-copy of an old entry
    (another dash, another case, extra spaces or full stops) is the same entry and allows nothing."""
    import unicodedata
    t = unicodedata.normalize("NFKC", line).translate(_DASHES).translate(_QUOTES)
    t = " ".join(t.split()).casefold()
    m = re.match(r"^- '([^']+)' '(.+?)' -+ (.*)$", t)
    if m is None:
        return ("", t, "")
    reason = " ".join("".join(c for c in m.group(3) if not unicodedata.category(c).startswith(("P", "S"))).split())
    return (m.group(1), m.group(2), reason)


def validate_moved(moved: str, sha: str, suite: str, cwd_rel: str, root: Path) -> tuple[Path | None, str]:
    """The base directory a `moved:` entry names, or (None, why it is refused): it must be a plain relative path
    inside the base tree (no ``..``, no absolute path, no symlink on the way), exist on the base, and be the suite's
    old home — its conventional directory, a ``--cwd`` of the base's ci.yml, or a directory git reports files renamed
    from into the new ``--cwd``."""
    parts = moved.split("/")
    if (not moved or moved.startswith("/") or "\\" in moved or ":" in moved
            or any(x in ("", ".", "..") for x in parts)):
        return None, f"the `moved:` entry {moved!r} is not a plain relative directory"
    base_root = root.resolve()
    cur = root
    for x in parts:
        cur = cur / x
        if cur.is_symlink():
            return None, f"the `moved:` entry {moved!r} passes through a symlink on the base"
    if not cur.is_dir() or not cur.resolve().is_relative_to(base_root):
        return None, f"the `moved:` entry names {moved}, which is not a directory of the base"
    name = suite.partition(":")[2]
    homes = {SUITE_CWD[suite]} if suite in SUITE_CWD else {f"services/{name}", f"apps/{name}"}
    ci = _git_ok("show", f"{sha}:.github/workflows/ci.yml") or ""
    # exactly the suite's whole old home (round 3: a subdirectory of it, which git's rename evidence also matched,
    # would compare only part of the old suite); rename evidence alone is not enough
    if not (moved in homes or re.search(rf"--cwd \"?{re.escape(moved)}\"?(?:\s|$)", ci)):
        return None, (f"the `moved:` entry names {moved}, which is not the suite's whole old home (its conventional "
                      f"directory {' or '.join(sorted(homes))}, or a --cwd of the base's ci.yml)")
    return cur, ""


def read_removals(base_sha: str, suite: str) -> tuple[dict[str, str], str | None, list[str]]:
    """The removals this change declares for ``suite``: entry lines ADDED between the base and HEAD in
    docs/test-removals/*.md (``git diff -U0 --no-renames``: a touched or renamed old file adds nothing, and a line
    that already exists in a removal file on the base allows nothing). An entry is one line
    ``- `<suite>` `<test id>` — <reason>``; a pytest id may be a whole function (no ``[…]``); ``moved: <old dir>`` in
    place of a test id says where a moved suite lived on the base. Returns ({test id: reason}, moved dir, problems)."""
    d = subprocess.run(["git", "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", base_sha, "HEAD", "--",
                        REMOVALS_DIR + "/"], cwd=REPO, capture_output=True, text=True)
    if d.returncode != 0:
        return {}, None, [violation("R6-identity", suite, f"could not diff {REMOVALS_DIR}/ against the base: "
                                                          f"{d.stderr.strip()}")]
    on_base: set[str] = set()
    for path in (_git_ok("ls-tree", "-r", "--name-only", base_sha, "--", REMOVALS_DIR + "/") or "").splitlines():
        on_base |= {removal_key(x) for x in (_git_ok("show", f"{base_sha}:{path}") or "").splitlines()
                    if x.strip()}
    found: dict[str, str] = {}
    moved: str | None = None
    problems: list[str] = []
    path, n = None, 0
    for line in d.stdout.splitlines():
        if line.startswith("+++ "):
            t = line[4:]
            path = t[2:] if t.startswith("b/") else None
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) - 1 if m else 0
            continue
        if not line.startswith("+") or path is None:
            continue
        n += 1
        text = line[1:]
        if not path.endswith(".md") or path.endswith("/README.md") or not text.startswith("- `"):
            continue
        if not text.isascii():
            problems.append(violation("R6-identity", f"{path}:{n}", "a removal entry must be ASCII only (a "
                                                                   "zero-width space, soft hyphen or look-alike letter "
                                                                   "makes a copy of an old entry look new)"))
            continue
        m = REMOVAL_LINE.match(text)
        if m is None:
            problems.append(violation("R6-identity", f"{path}:{n}", "not an entry ``- `<suite>` `<test id>` -- "
                                                                   "<reason>``"))
            continue
        if removal_key(text) in on_base:
            print(f"hygiene_check: {path}:{n} repeats an entry the base already has; it allows nothing",
                  flush=True)
            continue
        if m.group(1) != suite:
            continue
        if m.group(2).startswith(MOVED_PREFIX):
            moved = m.group(2)[len(MOVED_PREFIX):].strip().rstrip("/")
        else:
            found[m.group(2)] = m.group(3)
    return found, moved, problems


def identity_problems(suite: str, kind: str, base: Counter, head: Counter,
                      removals: dict[str, str]) -> list[str]:
    """Every base test HEAD's full listing lacks that ``removals`` does not list, and every listed test HEAD still
    has."""
    problems: list[str] = []
    listed = set(removals)
    if kind == "pytest":
        bf: dict[str, Counter] = {}
        hf: dict[str, Counter] = {}
        for ids, by in ((base, bf), (head, hf)):
            for i, n in ids.items():
                by.setdefault(pytest_function(i), Counter())[i] += n
        short: set[str] = set()
        for func, b in sorted(bf.items()):
            h = hf.get(func, Counter())
            deficit = sum(b.values()) - sum(h.values())
            if deficit <= 0:
                # every function the base has is still there with at least as many cases; a case's parameter id
                # may change (some are not reproducible: bytes with a timestamp in them)
                continue
            short.add(func)
            if func in listed:
                continue
            missing = sorted((b - h).elements())
            if sum(1 for x in missing if x in listed) >= deficit:
                continue
            gone = [x for x in missing if x not in listed]
            problems.append(violation("R6-identity", suite, f"{deficit} test(s) of {func} the base has are missing "
                                      f"here and not listed in {REMOVALS_DIR}/: " + ", ".join(gone)))
        for x in sorted(listed):
            if x in head or (x == pytest_function(x) and x in hf and x not in short):
                problems.append(violation("R6-identity", suite, f"{x} is listed as removed in {REMOVALS_DIR}/ but "
                                                                "this run still collects it"))
        return problems
    for i, n in sorted(base.items()):
        if head[i] < n and i not in listed:
            problems.append(violation("R6-identity", suite, f"{i} is on the base and missing here, and not listed "
                                                            f"in {REMOVALS_DIR}/"))
    for x in sorted(listed):
        if head[x] and head[x] >= base[x]:
            problems.append(violation("R6-identity", suite, f"{x} is listed as removed in {REMOVALS_DIR}/ but this "
                                                            "run still runs it"))
    return problems

def read_counts_doc() -> dict[str, int]:
    rows = {}
    if COUNTS_DOC.exists():
        for m in re.finditer(r"^\| `([^`]+)` \| (\d+) \|", COUNTS_DOC.read_text(), re.M):
            rows[m.group(1)] = int(m.group(2))
    return rows


ROW_RE = re.compile(r"^\| `([^`]+)` \| (\d+) \| ([^|\n]+) \|(?: ([^|\n]*) \|)?[ \t]*$", re.M)


def read_counts_notes() -> dict[str, str]:
    """suite -> its "Platform-only tests" cell ("" for a row without that column)."""
    if not COUNTS_DOC.exists():
        return {}
    return {m.group(1): (m.group(4) or "").strip() for m in ROW_RE.finditer(COUNTS_DOC.read_text())}


COUNTS_HEADER = """# Test counts (generated)

A generated, informational snapshot (ADR 0054): `devtools/hygiene_check.py run --counts write` rewrites a suite's
row from a real run. A pull request does NOT have to update it: CI compares every pytest, cargo and go run test by
test with the same suite on the base commit instead (a removed test must be listed in `docs/test-removals/`), and
`counts --check` only checks that every suite has one well-formed row. The one exception is `node:dashboard-ts`:
`node --test` cannot list tests without running them, so CI still compares that suite's count with its row here.
Do not edit by hand, and do not quote a test count anywhere else in the docs: link here (the hygiene lint, rule
L3, fails a hand-written count).

How each suite is counted: Python — tests collected by pytest (skips included); Rust — tests run by `cargo test`
(passed + failed + ignored, every test binary, doc tests included); Go — top-level tests run by `go test -v`
(`=== RUN` lines without a `/`); dashboard — `# tests` reported by `node --test`.

A row counts every test of the suite, including tests that exist on some operating systems only. Those are named in
the last column (from `devtools/hygiene_allowlist.json` "platform_only_tests", with the reason there): on any other
OS the check expects exactly those tests to be absent — by name — and says so in its summary line; a listed test
that runs where it should not, or is missing where it should run, fails the check.

| Suite | Tests | Counted by | Platform-only tests |
|---|---|---|---|
"""

KIND_LABEL = {"pytest": "pytest collection", "cargo": "cargo test", "go": "go test -v", "node": "node --test"}


def write_counts_doc(updates: dict[str, tuple[int, str]], allow: dict | None = None) -> None:
    allow = load_allowlist() if allow is None else allow
    rows = {}
    if COUNTS_DOC.exists():
        for m in ROW_RE.finditer(COUNTS_DOC.read_text()):
            rows[m.group(1)] = (int(m.group(2)), m.group(3).strip())
    for suite, (n, kind) in updates.items():
        rows[suite] = (n, KIND_LABEL.get(kind, kind))
    body = "".join(f"| `{s}` | {n} | {k} | {platform_note(platform_only(allow, s))} |\n"
                   for s, (n, k) in sorted(rows.items()))
    COUNTS_DOC.write_text(COUNTS_HEADER + body)


def cmd_run(a: argparse.Namespace) -> int:
    cmd = a.command
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("hygiene_check run: no command given", file=sys.stderr)
        return 2
    allow = load_allowlist()
    suite = a.suite
    kind = a.kind
    cwd = (REPO / a.cwd).resolve() if a.cwd else Path.cwd()
    work_root = Path(a.work_dir or os.environ.get("RUNNER_TEMP") or Path.home() / ".cache" / "zbm-hygiene")
    work_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"hyg-{re.sub(r'[^A-Za-z0-9]+', '-', suite)}-", dir=work_root))
    private_tmp = work / "tmp"
    private_tmp.mkdir()
    results = work / "results.json"
    log_path = work / "output.log"
    systmp = Path(a.system_tmp) if a.system_tmp else system_tmp()
    if work_root.resolve() == systmp.resolve():
        # the private TMPDIR would itself be a new top-level entry of the directory R3 watches
        print(f"hygiene_check run: --work-dir must not be {systmp} itself (a subdirectory is fine)", file=sys.stderr)
        shutil.rmtree(work, ignore_errors=True)
        return 2

    token = uuid.uuid4().hex
    env = dict(os.environ, TMPDIR=str(private_tmp), TMP=str(private_tmp), TEMP=str(private_tmp),
               PYTHONDONTWRITEBYTECODE="1", **{MARKER_ENV: token})
    if kind == "pytest":
        # `python -m pytest ARGS` -> `python -c BOOT ARGS`: the plugin's directory goes on THIS interpreter's sys.path
        # only (never PYTHONPATH, which everything the tests start would inherit); sys.path[0] is the cwd either way.
        try:
            i = cmd.index("-m")
            assert cmd[i + 1] == "pytest"
        except (ValueError, IndexError, AssertionError):
            print("hygiene_check run --kind pytest: the command must be `<python> -m pytest ...`", file=sys.stderr)
            return 2
        run_cmd_orig = list(cmd)
        cmd = cmd[:i] + ["-c", PYTEST_BOOT.format(plugin=str(PLUGIN_DIR))] + cmd[i + 2:]
    else:
        run_cmd_orig = list(cmd)

    # R6 identity and coverage (ADR 0054): the suite is listed IN FULL on HEAD and on the base, with a fixed command
    # that takes none of the run's selection, BEFORE the run's own window opens (the base tree is extracted under the
    # work dir, outside the checkout and /tmp, and removed again), so R1-R4 watch the suite alone
    base_ids: Counter | None = None
    head_full: Counter | None = None
    base_sha: str | None = None
    removals: dict[str, str] = {}
    early: list[str] = []
    if kind in IDENTITY_KINDS:
        in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
        if a.list_cmd and in_ci:
            early.append(violation("R6-identity", suite, "--list-cmd replaces the suite's full listing and is for "
                                                         "the self-test only; refused in CI"))
        if a.base is None:
            if in_ci:
                early.append(violation("R6-identity", suite, "no --base given: in CI every pytest, cargo and go run "
                                                             "is compared with its base commit (ADR 0054)"))
            else:
                print("hygiene_check: R6 identity not checked (no --base; CI always gives one)", flush=True)
        else:
            try:
                cwd_rel = cwd.relative_to(REPO).as_posix()
            except ValueError:
                cwd_rel = None
                early.append(violation("R6-identity", suite, f"the suite's directory {cwd} is outside the "
                                                             "repository; the identity check fails closed"))
            home = suite_home(suite)
            if cwd_rel is not None and home is not None and home != cwd_rel:
                early.append(violation("R6-identity", suite, f"the suite lives in {home}, but this run's --cwd is "
                                                             f"{cwd_rel}: a narrower directory would narrow both "
                                                             "listings"))
            base_sha = _resolve_commit(a.base)
            if base_sha is None:
                early.append(violation("R6-identity", suite, f"the base {a.base!r} is not a commit in this clone; "
                                                             "the identity check fails closed"))
            elif cwd_rel is not None:
                removals, moved, bad = read_removals(base_sha, suite)
                early += bad
                lcmd = (["/bin/sh", "-c", a.list_cmd] if a.list_cmd
                        else full_listing_command(kind, run_cmd_orig, suite))
                if kind == "pytest" and a.list_cmd:
                    early.append(violation("R6-identity", suite, "--list-cmd is for cargo and go suites"))
                # ORDER (AEGIS rt-counterfeit round 3): no HEAD code — no HEAD listing, no build, no run — runs until
                # the base has been extracted into a fresh directory and listed completely; a HEAD conftest, build.rs
                # or TestMain that writes into the base tree finds it already listed and gone
                pth_err = (check_pth_files(run_cmd_orig[0], extra_dirs=(cwd,))
                           if kind == "pytest" and not a.list_cmd else None)
                root = work / "base-src"
                err = pth_err or extract_tree(base_sha, root, fresh=True)
                manifest = tree_manifest(root) if not err else {}
                bnote = ""
                used_moved = False
                try:
                    bcwd = root / cwd_rel
                    if err:
                        bnote = err
                    elif not bcwd.is_dir():
                        evidence = suite_on_base(base_sha, suite, cwd_rel)
                        if moved:
                            vcwd, err = validate_moved(moved, base_sha, suite, cwd_rel, root)
                            if vcwd is not None:
                                bcwd, used_moved = vcwd, True
                                print(f"hygiene_check: {cwd_rel} is new; the suite lived in {moved} on the base "
                                      "(its `moved:` entry)", flush=True)
                        elif evidence:
                            err = (f"{cwd_rel} does not exist on the base, but the suite did ({evidence}): a moved "
                                   f"suite needs an added `- `{suite}` `moved: <old dir>` -- <reason>` line in "
                                   f"{REMOVALS_DIR}/, and is then compared with the base from there")
                        else:
                            base_ids, bnote = Counter(), (f"the suite {suite} does not exist on the base at all; "
                                                          "every test of this run is new")
                    if base_ids is None and not err:
                        lcmd_b = (["/bin/sh", "-c", a.list_cmd] if a.list_cmd
                                  else full_listing_command(kind, run_cmd_orig, suite))
                        benv = dict(env)
                        if kind == "cargo":
                            # never HEAD's target/: `git archive` gives the base's sources the commit's (older)
                            # mtimes, so cargo would find HEAD's test binary fresh and list HEAD again (seen in
                            # the rt-counterfeit cargo-skip probe). The base builds in its own directory.
                            benv["CARGO_TARGET_DIR"] = str(work / "base-target")
                        if tree_manifest(root) != manifest:
                            base_ids, bnote = None, "the extracted base tree changed before its listing"
                        else:
                            base_ids, bnote = list_suite(kind, lcmd_b, bcwd, benv, work, "base", a.list_timeout)
                            # and after it (round 4: a process left running by an earlier step can write into the
                            # tree while the base is being listed)
                            if base_ids is not None and tree_manifest(root) != manifest:
                                base_ids, bnote = None, "the extracted base tree changed while it was listed"
                        if used_moved and base_ids is not None and not base_ids:
                            base_ids, bnote = None, (f"the `moved:` entry names {moved}, where the suite has no "
                                                     "test on the base")
                    elif err:
                        bnote = err
                finally:
                    shutil.rmtree(root, ignore_errors=True)
                    shutil.rmtree(work / "base-target", ignore_errors=True)
                if base_ids is None:
                    early.append(violation("R6-identity", suite, f"the base {base_sha[:12]} could not be listed, so "
                                                                 f"the identity check fails closed: {bnote}"))
                else:
                    print(f"hygiene_check: base {base_sha[:12]} has {sum(base_ids.values())} test id(s) in this "
                          f"suite" + (f" ({bnote})" if bnote else ""), flush=True)
                    # only now does HEAD code run: its full listing
                    head_full, note = list_suite(kind, lcmd, cwd, env, work, "head", a.list_timeout)
                    if head_full is None:
                        early.append(violation("R6-identity", suite, f"HEAD's full listing failed, so the identity "
                                                                     f"check fails closed: {note}"))
    if kind == "pytest":
        env["ZBM_HYGIENE_RESULTS"] = str(results)

    plain_before, ignored_before = git_state()
    digests_before = dirty_digests(plain_before)
    tmp_before = list_dir(systmp)
    subreaper = _set_subreaper()
    print(f"hygiene_check: suite {suite} in {cwd}\n  private TMPDIR {private_tmp}\n  subreaper {subreaper}\n"
          f"  command {shlex.join(cmd)}", flush=True)
    # The child's stdout and stderr are read from SEPARATE pipes (ADR 0054 round 11: on the first CI run a suite's
    # stderr wrote "ledger-rust: EVENT " without a newline and libtest's stdout outcome line landed after it on the
    # same merged line, so a test that ran had no outcome). Both are echoed to the job log as they arrive; outcome
    # lines are parsed from stdout ONLY (libtest, go test -v and node --test write them there), so nothing the suite
    # writes to stderr can split, join, hide or add an outcome line. pytest's outcomes come from the plugin.
    import threading
    stdout_path = work / "stdout.log"
    lock = threading.Lock()
    with open(log_path, "wb") as log, open(stdout_path, "wb") as only_out:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        assert p.stdout is not None and p.stderr is not None

        def pump(src, dst, keep) -> None:
            for chunk in iter(lambda: src.read1(65536), b""):
                with lock:
                    dst.write(chunk)
                    dst.flush()
                    log.write(chunk)
                    if keep is not None:
                        keep.write(chunk)

        t_err = threading.Thread(target=pump, args=(p.stderr, sys.stderr.buffer, None), daemon=True)
        t_err.start()
        pump(p.stdout, sys.stdout.buffer, only_out)
        t_err.join()
        rc = p.wait()
    leader = p.pid
    _reap_zombies()
    out_text = stdout_path.read_text(errors="replace")

    problems: list[str] = list(early)
    # R4 first, so a leftover process cannot keep writing while the rest is checked
    left = leftover_processes(leader, token, subreaper)
    if left:
        for r in left:
            # every field a person needs to tell what it is, and the FULL command line (fix wave 26a, W26-1)
            problems.append(violation("R4-procs", suite, f"pid {r['pid']} (ppid {r['ppid']}, pgid {r['pgid']}, "
                                                         f"stat {r.get('stat', r['state'])}) still alive: "
                                                         f"command {r['cmd'] or '<none>'}"))
        kill_pids([r["pid"] for r in left])

    plain_after, ignored_after = git_state()
    for line in sorted(plain_after ^ plain_before):
        problems.append(violation("R1-tracked", suite, f"git status changed: {line!r}"))
    for path, digest in sorted(dirty_digests(plain_before & plain_after).items()):
        if digests_before.get(path) != digest:
            problems.append(violation("R1-tracked", suite, f"{path} (already changed before the run) was changed again"))
    allowed = [x.rstrip("/") + "/" for x in a.allow_ignored] + [x for x in a.allow_ignored if not x.endswith("/")]
    for path in sorted(ignored_after - ignored_before):
        if any(path == x.rstrip("/") or path.startswith(x.rstrip("/") + "/") for x in allowed):
            continue
        problems.append(violation("R2-ignored", suite, f"new git-ignored path in the checkout: {path}"))

    leftovers = sorted(os.listdir(private_tmp))
    for name in leftovers:
        problems.append(violation("R3-tmp", suite, f"left in the private TMPDIR: {name}"))
    ignore_re = [re.compile(x) for x in a.tmp_ignore]
    for name in sorted(list_dir(systmp) - tmp_before):
        if any(r.search(name) for r in ignore_re):
            continue
        try:
            entry_st = os.lstat(systmp / name)
        except OSError:
            entry_st = None
        unit = systemd_private_tmp(name, entry_st, os.getuid())
        if unit is not None:
            print(f"hygiene_check: R3 not counted: {systmp / name} is systemd's PrivateTmp directory for {unit} "
                  "(root-owned, mode 0700; made by the OS, not the suite)", flush=True)
            continue
        problems.append(violation("R3-tmp", suite, f"new entry in {systmp} during the run: {name}"))

    # R5 skips and R6 counts
    if kind == "pytest":
        try:
            res = json.loads(results.read_text())
        except (OSError, ValueError):
            res = None
            problems.append(violation("R6-counts", suite, "the pytest plugin wrote no results (did pytest start?)"))
        count = res["collected"] if res else None
        skips = res["skips"] if res else []
        executed = sum(n for o, n in res.get("counts", {}).items() if o != "skipped") if res else None
        ran_ids = Counter(res.get("outcomes", {}).keys()) if res else None
        if res and len(res.get("nodeids", [])) != count:
            problems.append(violation("R6-counts", suite, f"the plugin recorded {len(res.get('nodeids', []))} node "
                                                          f"id(s) for {count} collected test(s)"))
    else:
        count = _count_from_output(kind, out_text)
        skips = _skips_from_output(kind, out_text)
        executed = _executed_from_output(kind, out_text)
        ran_ids = _ran_from_output(kind, out_text) if kind in ("cargo", "go") else None
    expected = allow.get("expected_skips", {}).get(suite, [])
    for s in skips:
        if not orchestrated_ignore(suite, s) and not any(re.search(e["reason_regex"], s["reason"]) for e in expected):
            problems.append(violation("R5-skips", suite, f"unexpected {s['kind']}: {s['nodeid']}: {s['reason']}"))
    count_note = ""
    if a.counts != "off" and kind != "none":
        # docs/test-counts.md counts every test; tests that exist on some OSes only are NAMED in the allowlist
        # ("platform_only_tests"): here they must be present or absent by name, and the expected count is lower by
        # the absent ones — stated in the summary line (fix wave 26a, W26-5).
        osname = a.count_os or current_os()
        entries = platform_only(allow, suite)
        absent = [e for e in entries if osname not in e["only_on"]]
        names = _names_from_output(kind, out_text) if entries else None
        if entries and names is None:
            problems.append(violation("R6-counts", suite, f"platform_only_tests are listed but a {kind} run's "
                                                          f"output names no tests, so they cannot be checked"))
        for e in entries if names is not None else []:
            here = osname in e["only_on"]
            if here and e["test"] not in names:
                problems.append(violation("R6-counts", suite, f"platform-only test {e['test']} (only on "
                                          f"{', '.join(e['only_on'])}) did not run on {osname}"))
            if not here and e["test"] in names:
                problems.append(violation("R6-counts", suite, f"platform-only test {e['test']} (only on "
                                          f"{', '.join(e['only_on'])}) ran on {osname}: remove its allowlist "
                                          f"entry or restore its platform gate"))
        if absent:
            count_note = (f" ({len(absent)} platform-only test(s) not on {osname}: "
                          + ", ".join(e["test"] for e in absent) + ")")
        if count is None:
            problems.append(violation("R6-counts", suite, "could not determine how many tests ran"))
        elif a.counts == "write":
            write_counts_doc({suite: (count + len(absent), kind)}, allow)
            print(f"hygiene_check: docs/test-counts.md row `{suite}` = {count + len(absent)}{count_note}")
        elif kind not in IDENTITY_KINDS:
            # node: its runner cannot list tests without running them, so its row stays a checked count (ADR 0054)
            doc = read_counts_doc()
            if suite not in doc:
                problems.append(violation("R6-counts", suite, f"no row in docs/test-counts.md (this run: {count})"))
            elif doc[suite] - len(absent) != count:
                problems.append(violation("R6-counts", suite, f"docs/test-counts.md says {doc[suite]}"
                                          + (f" (expected {doc[suite] - len(absent)} on {osname}{count_note})"
                                             if absent else "")
                                          + f", this run counted {count}; regenerate with --counts write"))
            elif absent:
                count_note += f"; docs/test-counts.md row {doc[suite]}"
    if kind != "none":
        # R6: a suite that collects nothing, or runs nothing (every test skipped), proves nothing
        if count == 0:
            problems.append(violation("R6-counts", suite, "the run collected no test"))
        elif count is not None and not executed:
            problems.append(violation("R6-counts", suite, f"no test executed ({count} collected; every one skipped, "
                                                          "or the runner reported none run)"))
    if base_ids is not None and base_sha is not None and head_full is not None:
        if ran_ids is None:
            problems.append(violation("R6-identity", suite, "this run's test outcomes could not be read; the "
                                                            "identity check fails closed"))
        else:
            problems += identity_problems(suite, kind, base_ids, head_full, removals)
            problems += coverage_problems(suite, head_full, ran_ids, kind)
            filtered = sum(int(x) for x in re.findall(r"test result: \w+\..*?; (\d+) filtered out", out_text))
            if kind == "cargo" and filtered:
                # a full run filters nothing out; a forged extra summary cannot hide the real one's count (round 3)
                problems.append(violation("R6-coverage", suite, f"cargo's test-result summaries report {filtered} "
                                                                "test(s) filtered out: the run was narrowed"))
            if kind == "cargo" and count is not None and count < sum(head_full.values()):
                # libtest's own summaries: a test can print a forged "test X ... ok" line, not a summary of its own
                # binary (AEGIS rt-counterfeit round 2; the old count check read these same summaries)
                problems.append(violation("R6-coverage", suite, f"cargo's test-result summaries count {count} test(s), "
                                                                f"the full listing has {sum(head_full.values())}"))
            gone = sum((base_ids - head_full).values())
            new = sum((head_full - base_ids).values())
            count_note += (f"; vs base {base_sha[:12]}: {new} id(s) new, {gone} gone"
                           + (f", {len(removals)} removal(s) listed" if removals else ""))

    shutil.rmtree(work, ignore_errors=True)
    print(f"hygiene_check: suite {suite} exited {rc}; tests counted: {count}{count_note}; skips: {len(skips)}; "
          f"hygiene violations: {len(problems)}", flush=True)
    for line in problems:
        print(line, flush=True)
    if rc != 0:
        return rc
    return 1 if problems else 0


# ======================================================================================================= lint

TIME_FUNCS = {"time", "perf_counter", "monotonic", "time_ns", "perf_counter_ns", "monotonic_ns"}


def _clock_aliases(tree: ast.AST) -> tuple[frozenset[str], frozenset[str]]:
    """(names bound to the time module, names bound to one of its clock functions) by this module's imports — fix
    wave 26b (F-9): `import time as tm` and `from time import monotonic as now` read the same clock."""
    modules, funcs = {"time", "_time"}, {"perf_counter", "monotonic", "perf_counter_ns", "monotonic_ns"}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "time":
                    modules.add(a.asname or "time")
        elif isinstance(n, ast.ImportFrom) and n.module == "time":
            for a in n.names:
                if a.name in TIME_FUNCS:
                    funcs.add(a.asname or a.name)
    return frozenset(modules), frozenset(funcs)


def _delta_helpers(tree: ast.AST, modules: frozenset[str], funcs: frozenset[str]) -> frozenset[str]:
    """Functions of this module that RETURN a clock delta (`return time.monotonic() - t0`): a call to one is a delta
    (fix wave 26b, F-9: `assert took(t0) < 1` read as no clock at all)."""
    out = set()
    for f in ast.walk(tree):
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for r in ast.walk(f):
                if isinstance(r, ast.Return) and isinstance(r.value, ast.BinOp) and isinstance(r.value.op, ast.Sub) \
                        and (_is_clock_call(r.value.left, modules, funcs) or _is_clock_call(r.value.right, modules, funcs)):
                    out.add(f.name)
    return frozenset(out)


def _is_clock_call(node: ast.AST, modules: frozenset[str] = frozenset({"time", "_time"}),
                   funcs: frozenset[str] = frozenset({"perf_counter", "monotonic", "perf_counter_ns",
                                                      "monotonic_ns"})) -> bool:
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in TIME_FUNCS:
            return isinstance(f.value, ast.Name) and f.value.id in modules
        if isinstance(f, ast.Name) and f.id in funcs:
            return True
        if isinstance(f, ast.Attribute) and f.attr == "time" and isinstance(f.value, ast.Call):
            # loop.time() / asyncio.get_running_loop().time()
            g = f.value.func
            return isinstance(g, ast.Attribute) and g.attr in ("get_running_loop", "get_event_loop")
    return False


def _numeric_literal(node: ast.AST, consts: frozenset[str] = frozenset()) -> bool:
    """A numeric literal, an arithmetic expression of literals, or a NAME bound only to such an expression (module- or
    function-level ``PROMPT = 1.0``): a bound moved into a constant is still a literal bound (fix wave 25, E-C)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return True
    if isinstance(node, ast.Name):
        return node.id in consts
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _numeric_literal(node.operand, consts)
    if isinstance(node, ast.BinOp):
        return _numeric_literal(node.left, consts) and _numeric_literal(node.right, consts)
    return False


def _literal_names(scope: ast.AST) -> frozenset[str]:
    """Names in ``scope`` (not descending into nested functions/classes) whose every binding is a numeric literal
    expression; a name bound anything else even once is not a constant."""
    good: set[str] = set()
    bad: set[str] = set()
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        todo.extend(ast.iter_child_nodes(n))
        targets: list[ast.AST] = []
        value = None
        if isinstance(n, ast.Assign):
            targets, value = n.targets, n.value
        elif isinstance(n, ast.AnnAssign) and n.value is not None:
            targets, value = [n.target], n.value
        elif isinstance(n, (ast.AugAssign, ast.For, ast.AsyncFor, ast.NamedExpr, ast.With, ast.AsyncWith)):
            tgts = [i.optional_vars for i in n.items if i.optional_vars is not None] \
                if isinstance(n, (ast.With, ast.AsyncWith)) else [n.target]
            for t in tgts:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        bad.add(x.id)
            continue
        for t in targets:
            if isinstance(t, ast.Name):
                (good if _numeric_literal(value) else bad).add(t.id)
            else:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        bad.add(x.id)
    return frozenset(good - bad)


class _ClockFlow(ast.NodeVisitor):
    """Per function: names bound to clock readings (t0 = time.monotonic()) and to clock deltas
    (took = time.monotonic() - t0); then flags upper-bound assertions of a delta against a literal."""

    def __init__(self, path: str, lines: list[str], module_consts: frozenset[str] = frozenset(),
                 tree: ast.AST | None = None):
        self.path, self.lines, self.hits = path, lines, []
        self.func_stack: list[str] = []
        self.module_consts = module_consts
        # fix wave 26b (F-9): the module's clock aliases and the helpers that return a clock delta
        self.modules, self.funcs = _clock_aliases(tree) if tree is not None else _clock_aliases(ast.Module([], []))
        self.helpers = _delta_helpers(tree, self.modules, self.funcs) if tree is not None else frozenset()

    def _scan_function(self, node):
        self.func_stack.append(node.name)
        stamps: set[str] = set()
        deltas: set[str] = set()
        local = _literal_names(node)
        assigned_here = {t.id for t in ast.walk(node) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
        consts = frozenset(local | (self.module_consts - assigned_here))

        def lit(e: ast.AST) -> bool:
            return _numeric_literal(e, consts)

        def clock(e: ast.AST) -> bool:
            return _is_clock_call(e, self.modules, self.funcs)

        def is_delta(e: ast.AST) -> bool:
            if isinstance(e, ast.Name):
                return e.id in deltas
            if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in self.helpers:
                return True                                          # a helper that returns a clock delta (F-9)
            if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Sub):
                lhs, rhs = e.left, e.right
                lc = clock(lhs) or (isinstance(lhs, ast.Name) and lhs.id in stamps)
                rc = clock(rhs) or (isinstance(rhs, ast.Name) and rhs.id in stamps)
                return lc and rc
            if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("round", "abs", "float"):
                return bool(e.args) and is_delta(e.args[0])
            if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Mult, ast.Div)):
                return (is_delta(e.left) and lit(e.right)) or (is_delta(e.right) and lit(e.left))
            return False

        for sub in ast.walk(node):
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                name = sub.targets[0].id
                if clock(sub.value):
                    stamps.add(name)
                elif is_delta(sub.value):
                    deltas.add(name)
            elif isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Tuple) \
                    and isinstance(sub.value, ast.Tuple):
                for t, v in zip(sub.targets[0].elts, sub.value.elts):
                    if isinstance(t, ast.Name) and clock(v):
                        stamps.add(t.id)

        def upper_bound(cmp: ast.Compare) -> bool:
            left = cmp.left
            for op, right in zip(cmp.ops, cmp.comparators):
                if isinstance(op, (ast.Lt, ast.LtE)) and is_delta(left) and lit(right):
                    return True
                if isinstance(op, (ast.Gt, ast.GtE)) and lit(left) and is_delta(right):
                    return True
                left = right
            return False

        def exceeded(cmp: ast.Compare) -> bool:
            """The negation of an upper bound: ``delta > literal`` (a failure condition)."""
            left = cmp.left
            for op, right in zip(cmp.ops, cmp.comparators):
                if isinstance(op, (ast.Gt, ast.GtE)) and is_delta(left) and lit(right):
                    return True
                if isinstance(op, (ast.Lt, ast.LtE)) and lit(left) and is_delta(right):
                    return True
                left = right
            return False

        def fails(body: list[ast.stmt]) -> bool:
            """A block that fails the test: ``raise``, ``pytest.fail(...)`` or ``self.fail(...)``."""
            for st in body:
                for x in ast.walk(st):
                    if isinstance(x, ast.Raise):
                        return True
                    if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == "fail":
                        return True
            return False

        def any_compare(e: ast.AST, pred) -> bool:
            return any(isinstance(c, ast.Compare) and pred(c) for c in ast.walk(e))

        for sub in ast.walk(node):
            if isinstance(sub, ast.Assert):
                if any_compare(sub.test, upper_bound):
                    self.hits.append((sub.lineno, node.name))
            elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and \
                    sub.func.attr in ("assertLess", "assertLessEqual") and len(sub.args) >= 2:
                if is_delta(sub.args[0]) and lit(sub.args[1]):
                    self.hits.append((sub.lineno, node.name))
            elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.args and \
                    sub.func.attr in ("assertTrue", "assertFalse"):
                # fix wave 25 (E-C review): assertTrue(took < 1) / assertFalse(took > 1) are the same bound
                pred = upper_bound if sub.func.attr == "assertTrue" else exceeded
                if any_compare(sub.args[0], pred):
                    self.hits.append((sub.lineno, node.name))
            elif isinstance(sub, ast.If) and any_compare(sub.test, exceeded) and fails(sub.body):
                # ``if took > 1: pytest.fail(...)`` / ``raise AssertionError`` — the same bound, spelled as a branch
                self.hits.append((sub.lineno, node.name))
        self.func_stack.pop()

    def visit_FunctionDef(self, node):
        self._scan_function(node)

    visit_AsyncFunctionDef = visit_FunctionDef


PORT_NAME = re.compile(r"(?:^|_)ports?(?:_|$)|^port|port$", re.I)
HTTP_CALLS = {"get", "post", "put", "patch", "delete", "head", "request", "stream", "urlopen", "Request", "fetch"}
HOSTPORT_STR = re.compile(r"(?:https?://)?(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\]|::1)[:](\d{2,5})\b")
RANGE_STR = re.compile(r"^\s*(\d{4,5})\s*[-:]\s*(\d{4,5})\s*$")


def _port_literal(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, int) and not isinstance(v, bool) and 1024 <= v <= 65535:
            return v
        if isinstance(v, str):
            if v.isdigit() and 1024 <= int(v) <= 65535:
                return int(v)
            m = RANGE_STR.match(v)
            if m and 1024 <= int(m.group(1)) <= 65535:
                return int(m.group(1))
    return None


def _py_port_hits(tree: ast.AST) -> list[tuple[int, str, str]]:
    hits = []
    # fix wave 26b (F-9): a name bound to a port-range literal anywhere in the module, then used as the port of a
    # bind/connect (`p = 20111; s.bind((host, p))`), is a hard-coded port whatever the name
    held: dict[str, int] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            pv = _port_literal(n.value) if isinstance(n.value, ast.Constant) and isinstance(n.value.value, int) else None
            if pv:
                for tg in n.targets:
                    if isinstance(tg, ast.Name):
                        held[tg.id] = pv
    funcs: dict[int, str] = {}
    for f in ast.walk(tree):
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(f):
                if hasattr(sub, "lineno"):
                    funcs.setdefault(sub.lineno, f.name)
    for node in ast.walk(tree):
        where = funcs.get(getattr(node, "lineno", 0), "<module>")
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if name in ("bind", "connect", "connect_ex", "create_connection") and node.args and \
                    isinstance(node.args[0], ast.Tuple) and len(node.args[0].elts) >= 2:
                port = node.args[0].elts[1]
                v = _port_literal(port) or (held.get(port.id) if isinstance(port, ast.Name) else None)
                if v:
                    hits.append((node.lineno, where, f"{name}((host, {v}))"))
            for kw in node.keywords:
                if kw.arg and PORT_NAME.search(kw.arg):
                    v = _port_literal(kw.value)
                    if v:
                        hits.append((node.lineno, where, f"{kw.arg}={v}"))
            if name in ("get", "setdefault", "getenv") and len(node.args) >= 2 and \
                    isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) and \
                    PORT_NAME.search(node.args[0].value):
                v = _port_literal(node.args[1])
                if v:
                    hits.append((node.lineno, where, f"{node.args[0].value} defaults to {node.args[1].value!r}"))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                tname = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else None)
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str):
                    tname = t.slice.value
                if tname and PORT_NAME.search(tname) and node.value is not None:
                    v = _port_literal(node.value)
                    if v:
                        hits.append((node.lineno, where, f"{tname} = {v}"))
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and PORT_NAME.search(k.value):
                    pv = _port_literal(v)
                    if pv:
                        hits.append((node.lineno, where, f"{k.value!r}: {pv}"))
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if name == "range" and len(node.args) == 2 and all(
                    isinstance(x, ast.Constant) and isinstance(x.value, int) for x in node.args):
                lo, hi = node.args[0].value, node.args[1].value
                if 10000 <= lo <= 65535 and 0 < hi - lo <= 200:
                    hits.append((node.lineno, where, f"port range literal range({lo}, {hi})"))
            if name in HTTP_CALLS:
                # a request sent to a literal address (data strings — parser inputs, error-message fixtures — are not)
                for arg in list(node.args[:1]) + [k.value for k in node.keywords if k.arg in ("url", "base_url")]:
                    texts = [arg.value] if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else \
                        [v.value for v in getattr(arg, "values", []) if isinstance(v, ast.Constant) and isinstance(v.value, str)]
                    for t in texts:
                        for m in HOSTPORT_STR.finditer(t):
                            if 1024 <= int(m.group(1)) <= 65535:
                                hits.append((node.lineno, where, f"request to the literal address {m.group(0)!r}"))
    return hits


# Other languages: line-based patterns (each names the construct it catches).
OTHER_WALLCLOCK = {
    ".rs": [re.compile(r"\belapsed(?:\(\))?\s*<=?\s*(?:Duration::from_\w+\(\s*\d|\d)"),
            re.compile(r"\.elapsed\(\)\s*<=?\s*(?:Duration::from_\w+\(\s*\d|\d)")],
    ".go": [re.compile(r"(?:time\.Since\([^)]*\)|\belapsed\b|\bopen\b)\s*>=?\s*\d+\s*\*?\s*time\.\w+"),
            re.compile(r"(?:time\.Since\([^)]*\)|\belapsed\b)\s*>=?\s*time\.Duration\(\d")],
    ".ts": [re.compile(r"(?:Date\.now\(\)|performance\.now\(\))\s*-\s*\w+\s*<=?\s*\d"),
            re.compile(r"\belapsed\w*\s*<=?\s*\d")],
}
OTHER_WALLCLOCK[".mjs"] = OTHER_WALLCLOCK[".ts"]
# A bound held in a named constant whose value is a literal duration is a literal bound too (fix wave 25, E-C):
# per file, the constants are collected, then the same comparisons are matched against their names ({C}).
OTHER_CONST_DEF = {
    ".rs": re.compile(r"\bconst\s+([A-Z_][A-Z0-9_]*)\s*:\s*Duration\s*=\s*Duration::from_\w+\(\s*\d[\d_]*\s*\)\s*;"),
    ".go": re.compile(r"^\s*(?:const\s+)?([A-Za-z_]\w*)\s*(?:time\.Duration\s*)?=\s*\d+\s*\*\s*time\.\w+\s*$", re.M),
    ".ts": re.compile(r"\bconst\s+([A-Za-z_]\w*)\s*(?::\s*number\s*)?=\s*[\d_]+\s*;"),
}
OTHER_CONST_DEF[".mjs"] = OTHER_CONST_DEF[".ts"]
OTHER_WALLCLOCK_CONST = {
    ".rs": [r"\belapsed(?:\(\))?\s*<=?\s*{C}\b", r"\.elapsed\(\)\s*<=?\s*{C}\b"],
    ".go": [r"(?:time\.Since\([^)]*\)|\belapsed\b|\bopen\b)\s*>=?\s*{C}\b"],
    ".ts": [r"(?:Date\.now\(\)|performance\.now\(\))\s*-\s*\w+\s*<=?\s*{C}\b", r"\belapsed\w*\s*<=?\s*{C}\b"],
}
OTHER_WALLCLOCK_CONST[".mjs"] = OTHER_WALLCLOCK_CONST[".ts"]


def _const_wallclock_patterns(suffix: str, text: str) -> list[re.Pattern]:
    d = OTHER_CONST_DEF.get(suffix)
    names = sorted(set(d.findall(text))) if d else []
    if not names:
        return []
    alt = "(?:" + "|".join(re.escape(n) for n in names) + ")"
    return [re.compile(t.replace("{C}", alt)) for t in OTHER_WALLCLOCK_CONST.get(suffix, [])]
OTHER_PORTS = {
    ".rs": [re.compile(r"\"(?:127\.0\.0\.1|localhost|0\.0\.0\.0):([1-9]\d{3,4})\"")],
    ".go": [re.compile(r"\"(?:127\.0\.0\.1|localhost|0\.0\.0\.0)?:([1-9]\d{3,4})\""),
            re.compile(r"\b\w*[Pp]ort\w*\s*(?::?=|=)\s*([1-9]\d{3,4})\b")],
    ".ts": [re.compile(r"\b\w*PORT\w*\b[^\n]*\?\?\s*([1-9]\d{3,4})\b"), re.compile(r"\blisten\(\s*([1-9]\d{3,4})\b"),
            re.compile(r"\bfetch\(\s*[\"'`]https?://(?:127\.0\.0\.1|localhost):([1-9]\d{3,4})\b")],
}
OTHER_PORTS[".mjs"] = OTHER_PORTS[".ts"]


def _test_files() -> list[Path]:
    files = []
    for f in git("ls-files", "--cached", "--others", "--exclude-standard").splitlines():
        p = Path(f)
        if p.suffix == ".py" and "tests" in p.parts and p.parts[0] == "services":
            files.append(p)
        elif p.suffix == ".rs" and p.parts[:2] == ("services", "ledger-rust") and "tests" in p.parts:
            files.append(p)
        elif p.name.endswith("_test.go"):
            files.append(p)
        elif p.parts[:2] == ("apps", "dashboard-ts") and "tests" in p.parts and p.suffix in (".ts", ".mjs"):
            files.append(p)
    return sorted(files)


def _allowed(entries: list[dict], rule: str, path: str, func: str, text: str) -> dict | None:
    for e in entries:
        if e.get("rule") != rule or e.get("path") != path:
            continue
        if e.get("function") not in (None, func):
            continue
        if e.get("contains") and e["contains"] not in text:
            continue
        if not e.get("reason"):
            continue
        return e
    return None


def _enclosing(lines: list[str], idx: int, suffix: str) -> str:
    pat = {".rs": r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)", ".go": r"^func\s+(?:\([^)]*\)\s*)?(\w+)",
           ".ts": r"^\s*(?:test|it|describe)\(\s*[\"'`]([^\"'`]+)|^\s*(?:async\s+)?function\s+(\w+)"}
    pat[".mjs"] = pat[".ts"]
    r = re.compile(pat.get(suffix, r"$^"))
    for i in range(idx, -1, -1):
        m = r.search(lines[i])
        if m:
            return next(g for g in m.groups() if g)
    return "<module>"


_N = r"(?<![\w.,#-])(\d{1,3}(?:,\d{3})+|\d{2,5})"
COUNT_CLAIM = re.compile(
    _N + r"\s*/\s*[\d,]{2,7}\s+(?:passing|passed|tests?)\b"
    r"|" + _N + r"\s+(?:tests?|unit)\b(?!-)"
    r"|" + _N + r"\s+passed\b"
    r"|(?<![\w.,#-])(\d{1,5})\s+(?:real-binary\s+)?integration\b",
    re.I)
COMMIT_RE = re.compile(r"\b[0-9a-f]{7,40}\b")


def _commit_exists(h: str, cache: dict) -> bool:
    if h not in cache:
        r = subprocess.run(["git", "cat-file", "-e", f"{h}^{{commit}}"], cwd=REPO, capture_output=True)
        cache[h] = r.returncode == 0
    return cache[h]


def _doc_files() -> list[Path]:
    out = [Path("README.md"), Path("docs/ci.md"), Path(".github/workflows/ci.yml")]
    out += sorted(Path(p) for p in git("ls-files", "docs/adr").splitlines() if p.endswith(".md"))
    out += sorted(Path(p) for p in git("ls-files", "services/*/README.md", "apps/*/README.md").splitlines())
    return [p for p in out if (REPO / p).exists()]


_SENTENCE_END = re.compile(r"[.!?;](?=\s)")


def _sentence(flat: str, start: int, end: int) -> str:
    """The sentence of `flat` around [start, end): from after the last `.`, `!`, `?` or `;` followed by white space
    before it to the next one after it (a version number like 3.13.9 or a path like a.py is not an end)."""
    lo = max((m.end() for m in _SENTENCE_END.finditer(flat, 0, start)), default=0)
    nxt = _SENTENCE_END.search(flat, end)
    return flat[lo:nxt.start() + 1 if nxt else len(flat)]


def lint_counts(allow: dict) -> list[str]:
    problems = []
    cache: dict = {}
    for rel in _doc_files():
        text = (REPO / rel).read_text()
        lines = text.splitlines()
        # paragraphs: blank-line separated (Markdown) / one comment block (YAML)
        start = 0
        paras: list[tuple[int, int]] = []
        for i, line in enumerate(lines + [""]):
            if not line.strip() or (rel.suffix in (".yml", ".yaml") and not line.lstrip().startswith("#")):
                if i > start:
                    paras.append((start, i))
                start = i + 1
        for a, b in paras:
            block = "\n".join(lines[a:b])
            if rel.suffix in (".yml", ".yaml") and not block.lstrip().startswith("#"):
                continue
            # an id made only of digits counts too (fix wave 26b, W26-ST): ~1 short id in 27 has no a-f, and skipping
            # those lost the pin then; a digit run that is not a commit still resolves to nothing
            # matched over the whole paragraph (line breaks as spaces, offsets kept), so a count wrapped across two
            # lines ("`cargo test`: 84\n  passed") is caught too (fix wave 25, E-C); reported at its first line
            flat = block.replace("\n", " ")
            for m in COUNT_CLAIM.finditer(flat):
                # fix wave 26b (F-9): a commit id pins the counts of ITS sentence only — any resolvable id anywhere in
                # the paragraph used to exempt every count in it
                if any(_commit_exists(h, cache) for h in COMMIT_RE.findall(_sentence(flat, m.start(), m.end()))):
                    continue
                i = a + block.count("\n", 0, m.start())
                snippet = " ".join(m.group(0).split())
                e = _allowed(allow.get("allow", []), "L3-counts", str(rel), "<doc>", lines[i])
                if e:
                    continue
                problems.append(violation("L3-counts", f"{rel}:{i + 1}",
                                          f"hand-written test count {snippet!r} — link docs/test-counts.md, or "
                                          f"tie a historical count to its commit"))
    return problems


def _source_strings(root: Path) -> list[str]:
    """Every string literal in the Python files under `root`, an f-string as its constant text (placeholders
    dropped, so a reason regex anchored at the start still matches it)."""
    import ast
    out: list[str] = []
    for f in sorted(root.rglob("*.py")):
        if any(part in (".venv", "node_modules", "__pycache__") for part in f.parts):
            continue
        try:
            tree = ast.parse(f.read_text(), str(f))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                out.append("".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                out.append(node.value)
    return out


def lint_expected_skips(allow: dict) -> list[str]:
    """Fix wave 26b (W25-EB-R3): an expected skip that no source of its suite can produce is stale (delivery-py kept
    one for a test removed in d0876fd). Each `reason_regex` must match a string literal, or an f-string's constant
    text, in that suite's directory (services/<name> or apps/<name>); with its trailing `$` dropped when matched
    against an f-string's text, whose placeholders may have stood at the end."""
    problems = []
    for suite, items in sorted(allow.get("expected_skips", {}).items()):
        name = suite.partition(":")[2]
        root = next((REPO / d / name for d in ("services", "apps") if (REPO / d / name).is_dir()), None)
        strings = _source_strings(root) if root else []
        for e in items:
            rx = e.get("reason_regex", "")
            loose = rx[:-1] if rx.endswith("$") and not rx.endswith("\\$") else rx
            if not any(re.search(rx, s) or re.search(loose, s) for s in strings):
                where = root.relative_to(REPO) if root else f"<no directory for {suite}>"
                problems.append(violation("L9-allowlist", "devtools/hygiene_allowlist.json",
                                          f"expected skip of {suite} matches no skip reason in {where}: {rx!r}"))
    return problems


SHARED_TESTS = ("test_live_graceful_close_module.py", "test_fix21_graceful_close.py")
SERVICE_CONSTANTS = re.compile(r'^(MODULE|PROTOCOL) = "[\w.]+"$', re.M)


def lint_shared() -> list[str]:
    import hashlib
    problems = []
    svc = REPO / "services"
    gc = sorted(svc.glob("*/src/graceful_close.py")) + sorted(svc.glob("*/src/*/graceful_close.py"))
    digests = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in gc}
    pin_files = sorted(svc.glob("*/tests/test_live_graceful_close_module.py"))
    pins = set()
    for f in pin_files:
        m = re.search(r'PINNED_SHA256 = "([0-9a-f]{64})"', f.read_text())
        if m:
            pins.add(m.group(1))
    if (gc or pin_files) and len(pins) != 1:
        problems.append(violation("L4-shared", "graceful_close", f"the module tests pin {len(pins)} different sha256s"))
    for p, d in digests.items():
        if pins and d not in pins:
            problems.append(violation("L4-shared", str(p.relative_to(REPO)), "differs from the pinned graceful_close.py"))
    groups = {
        "test_live_graceful_close_module.py": pin_files,
        "test_fix21_graceful_close.py": sorted(svc.glob("*/tests/test_fix21_graceful_close.py"))
        + sorted(svc.glob("delivery-py/tests/test_live_graceful_close.py")),
        "_procinfo.py": sorted(svc.glob("*/tests/_procinfo.py")),
        "test_procinfo.py": sorted(svc.glob("*/tests/test_procinfo.py")),
        "test_shared_ports.py": sorted(svc.glob("*/tests/test_shared_ports.py")),
        # fix wave 26b (C5-3/C5-4): the launchers' switch-interval check and SIGTERM handling
        "launch_guard.py": sorted(svc.glob("*/src/launch_guard.py")) + sorted(svc.glob("*/src/*/launch_guard.py")),
        # war room fixes (ADR 0018): the shared lookalike fold (devtools/lookalikes/generate.py, test_lookalikes.py)
        "lookalikes.py": sorted(svc.glob("*/src/lookalikes.py")),
    }
    for name, files in groups.items():
        norm = {f: SERVICE_CONSTANTS.sub(r'\1 = "<service>"', f.read_text()) for f in files}
        ref = next(iter(norm.values()), None)
        for f, t in norm.items():
            if t != ref:
                problems.append(violation("L4-shared", str(f.relative_to(REPO)),
                                          f"not identical to {files[0].relative_to(REPO)} (shared file {name})"))
    return problems


# L5 ci-order (ADR 0054 rounds 9-10): in every CI job, a suite's BASE listing (inside its pytest / cargo / go
# `hygiene_check.py run`) must happen before any HEAD-controlled code runs in that job. Round 10: the rule is read by
# a STRICT reader that accepts only the canonical forms ci.yml uses and fails closed on anything else in a job that
# runs the hygiene check (flow-style steps, quoted keys, block-scalar variants, other indents, trailing comments on
# structural keys, anchors / aliases / merge keys / tags, duplicate keys, `--kind=`), and on any env / shell /
# working-directory / defaults / container / services, `${{ }}` expression, local or docker action, or
# GITHUB_ENV / GITHUB_PATH write before the run that is not on its exact allowlist. `pip install -r` and `uv sync`
# still run build backends of the packages the branch's requirements / lockfiles name: a dependency change, the
# equal-visibility limit (ADR 0054 "dependency changes are a trust boundary").
CI_TOP_ENV = ['env:', '  PYTHONDONTWRITEBYTECODE: "1"', '  PIP_DISABLE_PIP_VERSION_CHECK: "1"', '  CARGO_TERM_COLOR: always']
CI_JOB_KEYS = {"name", "needs", "if", "runs-on", "timeout-minutes", "strategy", "steps", "defaults"}
CI_DEFAULTS_OK = {"services/delivery-py", "services/ledger-rust", "services/orchestrator-go"}
CI_STEP_KEYS = {"name", "uses", "with", "if", "id", "run", "env", "shell", "working-directory", "timeout-minutes"}
CI_TOKEN = r'(?:"[A-Za-z0-9][A-Za-z0-9._-]*"|[A-Za-z0-9][A-Za-z0-9._-]*)'
CI_BASE_STEP = """      - name: Base commit for the test-identity check
        working-directory: .
        shell: bash
        env:
          EVENT_NAME: ${{ github.event_name }}
          PUSH_BEFORE: ${{ github.event.before }}
          PR_BASE: ${{ github.event.pull_request.base.sha }}
          REF: ${{ github.ref }}
        run: |
          set -euo pipefail
          sha=$(python3 -I devtools/hygiene_check.py base --event "$EVENT_NAME" --before "$PUSH_BEFORE" --pr-base "$PR_BASE" --ref "$REF")
          echo "BASE_SHA=$sha" >> "$GITHUB_ENV\""""
CI_HYGIENE_ENV = {"SERVICE": "${{ matrix.service }}",
                  "FAULTHANDLER_TIMEOUT": "${{ matrix.service == 'onboarding-py' && '1500' || matrix.service == "
                                          "'clipper-network-py' && '900' || '600' }}",
                  "GOTELEMETRY": '"off"'}


def _ci_setup_commands() -> list[re.Pattern]:
    svc = "|".join(re.escape(x) for x in PY_SERVICES)
    return [re.compile(x) for x in (
        r"rustup toolchain install stable --profile minimal(?: --component clippy)?",
        r"rustup default stable",
        r"cargo --version", r"cargo --version && cargo clippy --version", r"cargo --version && go version && node --version",
        r"cargo fetch --locked --manifest-path services/ledger-rust/Cargo\.toml",
        rf"python3? -I -m pip install -r services/(?:{svc}|\$\{{\{{ matrix\.service \}}\}})/requirements\.txt",
        r"python3? -I -m pip install pytest==\d+\.\d+\.\d+",
        r"uv sync --frozen --python (?:\d+\.\d+|\$\{\{ matrix\.python \}\})",
    )]


def _ci_lines(text: str) -> list[tuple[int, int, str, list[str]]]:
    """Structural lines (lineno, indent, text, block-scalar content lines); full-line comments and blank lines
    outside block scalars are skipped."""
    out: list[tuple[int, int, str, list[str]]] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        i += 1
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        ind = len(ln) - len(ln.lstrip(" "))
        content: list[str] = []
        if re.search(r":\s+[|>][-+0-9]*\s*(?:#.*)?$", ln):
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(" ")) > ind):
                content.append(lines[i])
                i += 1
        out.append((i - len(content), ind, ln, content))
    return out


def lint_ci_order(text: str, where: str = ".github/workflows/ci.yml") -> list[str]:
    problems: list[str] = []

    def bad(job: str, lineno: int, msg: str) -> None:
        problems.append(violation("L5-ci-order", f"{where}:{lineno}" + (f" ({job})" if job else ""), msg))

    if "\t" in text:
        bad("", 0, "a tab character: the strict reader accepts spaces only")
    struct = _ci_lines(text)
    # whole file: no anchors, aliases, merge keys or tags anywhere outside block scalars
    for n, ind, ln, _ in struct:
        if re.search(r"(?:^|[\s:\-\[,{])[&*][A-Za-z0-9_-]+", ln.split(" #", 1)[0]) or "<<:" in ln or re.search(r"(?:^|\s)!", ln.split(" #", 1)[0]):
            bad("", n, f"YAML anchor, alias, merge key or tag: {ln.strip()[:80]!r}")
    # top level
    top = [(n, ln) for n, ind, ln, _ in struct if ind == 0]
    keys = [re.match(r"^([a-z][\w-]*):", ln) for n, ln in top]
    if any(k is None for k in keys):
        for (n, ln), k in zip(top, keys):
            if k is None:
                bad("", n, f"not a plain top-level key: {ln[:80]!r}")
    names = [k.group(1) for k in keys if k]
    for k in set(names):
        if names.count(k) > 1:
            bad("", 0, f"duplicate top-level key {k!r}")
    jobs_at = next((n for (n, ln), k in zip(top, keys) if k and k.group(1) == "jobs"), None)
    if jobs_at is None or not any(ln == "jobs:" for n, ln in top):
        bad("", 0, "no plain `jobs:` key")
        return problems
    # split into jobs
    body = [x for x in struct if x[0] > jobs_at]
    body = body[:next((i for i, x in enumerate(body) if x[1] == 0), len(body))]
    jobs: list[tuple[str, int, list]] = []
    seen = set()
    for x in body:
        n, ind, ln, _ = x
        if ind == 2:
            m = re.fullmatch(r"  ([a-z][\w-]*):", ln)
            if not m:
                bad("", n, f"a job key must be `  <name>:` and nothing else: {ln.strip()[:80]!r}")
                jobs.append(("?", n, []))
                continue
            if m.group(1) in seen:
                bad(m.group(1), n, "duplicate job key")
            seen.add(m.group(1))
            jobs.append((m.group(1), n, []))
        elif jobs:
            jobs[-1][2].append(x)
        else:
            bad("", n, f"a line under jobs: before any job: {ln.strip()[:80]!r}")
    workflow_env = [ln for n, ind, ln, _ in struct if ind <= 2 and n > (next((n2 for (n2, l2), k in zip(top, keys) if k and k.group(1) == "env"), 10**9) - 1)
                    and n < jobs_at] if "env" in names else []
    for name, start, lines in jobs:
        raw = "\n".join(ln + ("\n" + "\n".join(c) if c else "") for _, _, ln, c in lines)
        hyg_mentions = [l for l in raw.split("\n") if "hygiene_check" in l]
        canonical_other = re.compile(r'\s*(?:sha=\$\(python3 -I devtools/hygiene_check\.py base .*|'
                                     r'python3? devtools/hygiene_check\.py run --suite "?[\w:$.-]+"? --kind (?:none|node) .*|'
                                     r'(?:run: )?python3? devtools/hygiene_check\.py (?:lint|counts)(?: [\w -]*)?(?: 2>&1 \| tee .*)?|'
                                     r'python3? -B -m unittest devtools/test_hygiene_check\.py -v 2>&1 \| tee .*|'
                                     r'--suite "devtools:test_hygiene_check"|'
                                     r'python3 devtools/ci_annotate\.py .*)')
        if not hyg_mentions or all(canonical_other.fullmatch(l) for l in hyg_mentions):
            continue                                  # no base listing in this job
        # --- a job that lists a base: strict
        if "defaults" in names:
            bad(name, 0, "workflow-level `defaults:` in a workflow with a test-identity job")
        if "env" in names:
            env_block = [ln for n, ind, ln, _ in struct if n >= next(n2 for (n2, l2), k in zip(top, keys) if k and k.group(1) == "env")]
            env_block = env_block[:1 + next((i for i, l in enumerate(env_block[1:]) if not l.startswith("  ")), len(env_block) - 1)]
            if env_block != CI_TOP_ENV:
                bad(name, 0, "workflow-level `env:` is not exactly the allowlisted block")
        jk: dict[str, int] = {}
        steps: list[dict] = []
        i = 0
        while i < len(lines):
            n, ind, ln, content = lines[i]
            i += 1
            if ind == 4:
                m = re.fullmatch(r"    ([a-z][\w-]*):(?: (.*))?", ln)
                if not m or m.group(1) not in CI_JOB_KEYS:
                    bad(name, n, f"job key not allowed in a test-identity job: {ln.strip()[:80]!r}")
                    continue
                k, v = m.group(1), m.group(2)
                if k in jk:
                    bad(name, n, f"duplicate job key {k!r}")
                jk[k] = n
                if k in ("steps", "strategy", "defaults"):
                    if v is not None:
                        bad(name, n, f"`{k}:` must stand alone on its line: {ln.strip()[:80]!r}")
                    sub = []
                    while i < len(lines) and lines[i][1] > 4:
                        sub.append(lines[i])
                        i += 1
                    if k == "defaults":
                        txt = [l for _, _, l, _ in sub]
                        if len(txt) != 2 or txt[0] != "      run:" or not re.fullmatch(r"        working-directory: (\S+)", txt[1]) \
                                or txt[1].split(": ", 1)[1] not in CI_DEFAULTS_OK:
                            bad(name, n, "job `defaults:` is not an allowlisted `run: working-directory: services/<svc>`")
                    elif k == "strategy":
                        for sn, sind, sl, sc in sub:
                            if sc or not (re.fullmatch(r"      fail-fast: (?:true|false)", sl) or sl == "      matrix:"
                                          or re.fullmatch(rf"        [a-z][\w-]*: \[{CI_TOKEN}(?:, {CI_TOKEN})*\]", sl)
                                          or re.fullmatch(r"        [a-z][\w-]*:", sl)
                                          or re.fullmatch(rf"          - {CI_TOKEN}", sl)
                                          or re.fullmatch(rf"          - \{{[a-z][\w-]*: {CI_TOKEN}(?:, [a-z][\w-]*: {CI_TOKEN})*\}}", sl)):
                                bad(name, sn, f"strategy line is not a plain token matrix: {sl.strip()[:80]!r}")
                    else:
                        steps = _ci_strict_steps(name, sub, bad)
                elif v is None or re.match(r"[|>\"'{\[]", v):
                    bad(name, n, f"job key {k!r} must have a plain one-line value")
            else:
                bad(name, n, f"unexpected line in the job: {ln.strip()[:80]!r}")
        hyg = [s for s in steps if "hygiene_check" in s["text"] and "hygiene_check.py base" not in s["text"]]
        if len(hyg) != 1:
            bad(name, start, f"{len(hyg)} hygiene_check runs in a test-identity job (exactly one: a second would "
                             "list its base after HEAD code ran)")
            continue
        h = hyg[0]
        _ci_hygiene_step(name, h, bad)
        for s in steps[:steps.index(h)]:
            _ci_pre_step(name, s, bad)
    return problems


def _ci_strict_steps(job: str, sub: list, bad) -> list[dict]:
    steps: list[dict] = []
    cur: dict | None = None
    parent = None
    for n, ind, ln, content in sub:
        text = ln + ("\n" + "\n".join(content) if content else "")
        if ind == 6:
            m = re.fullmatch(r"      - ([a-z][\w-]*): (.+)", ln)
            if not m or m.group(1) not in ("name", "uses"):
                bad(job, n, f"a step must start `      - name: ` or `      - uses: `: {ln.strip()[:80]!r}")
                cur = None
                continue
            cur = {"line": n, "keys": {}, "text": text, "with": {}, "env": {}, "run": None, "raw": [ln]}
            steps.append(cur)
            k, v = m.group(1), m.group(2)
            cur["keys"][k] = v
            parent = None
            continue
        if cur is None:
            bad(job, n, f"a line outside any step: {ln.strip()[:80]!r}")
            continue
        cur["text"] += "\n" + text
        cur["raw"].append(ln)
        cur["raw"] += content
        if ind == 8:
            m = re.fullmatch(r"        ([a-z][\w-]*):(?: (.*))?", ln)
            if not m or m.group(1) not in CI_STEP_KEYS:
                bad(job, n, f"step key not allowed or not plain: {ln.strip()[:80]!r}")
                continue
            k, v = m.group(1), m.group(2)
            if k in cur["keys"]:
                bad(job, n, f"duplicate step key {k!r}")
            cur["keys"][k] = v
            parent = k if k in ("with", "env") and v is None else None
            if k == "run":
                if v == "|":
                    cur["run"] = [c.strip() for c in content if c.strip() and not c.strip().startswith("#")]
                elif v is None or re.match(r"[|>\"'!&*{\[]", v) or v.endswith(":"):
                    bad(job, n, f"`run:` must be `run: |` or a plain one-line command: {ln.strip()[:80]!r}")
                    cur["run"] = ["<invalid>"]
                else:
                    cur["run"] = [v.strip()]
            elif k in ("with", "env") and v is not None:
                bad(job, n, f"`{k}:` must be a block of `key: value` lines: {ln.strip()[:80]!r}")
            elif v is not None and content:
                bad(job, n, f"step key {k!r} has a block-scalar value: {ln.strip()[:80]!r}")
        elif ind == 10 and parent in ("with", "env"):
            m = re.fullmatch(r"          ([A-Za-z_][\w-]*): (.+)", ln)
            if not m or content:
                bad(job, n, f"`{parent}:` entry not a plain `key: value`: {ln.strip()[:80]!r}")
                continue
            if m.group(1) in cur[parent]:
                bad(job, n, f"duplicate `{parent}:` key {m.group(1)!r}")
            cur[parent][m.group(1)] = m.group(2)
        else:
            bad(job, n, f"line at an unexpected indent in a step: {ln.strip()[:80]!r}")
    return steps


def _ci_hygiene_step(job: str, s: dict, bad) -> None:
    keys = s["keys"]
    extra = set(keys) - {"name", "working-directory", "shell", "env", "run"}
    if extra:
        bad(job, s["line"], f"the hygiene step has keys {sorted(extra)} (allowed: name, working-directory, shell, env, run)")
    if keys.get("shell", "bash") != "bash":
        bad(job, s["line"], f"the hygiene step's shell must be exactly `bash`, not {keys.get('shell')!r}")
    if keys.get("working-directory", ".") != ".":
        bad(job, s["line"], "the hygiene step's working-directory must be `.`")
    for k, v in s["env"].items():
        if CI_HYGIENE_ENV.get(k) != v:
            bad(job, s["line"], f"the hygiene step's env {k}={v!r} is not allowlisted")
    run = s["run"] or []
    if sum("hygiene_check" in l for l in run) != 1:
        bad(job, s["line"], "the hygiene step runs hygiene_check more than once (a second run lists its base after "
                            "HEAD code ran)")
    first = next((i for i, l in enumerate(run) if "hygiene_check" in l), None)
    if first is None or run[:first] != ["set +e"]:
        bad(job, s["line"], "the hygiene step must be `set +e` then the hygiene command, nothing before it")
        return
    cmd = []
    for l in run[first:]:
        cmd.append(l.rstrip("\\").strip())
        if not l.endswith("\\"):
            break
    cmd_s = " ".join(cmd)
    if not re.match(r"python3? devtools/hygiene_check\.py run --suite \"?[\w:$.-]+\"? --kind (?:pytest|cargo|go) ", cmd_s) \
            or len(re.findall(r"--kind\b", cmd_s)) != 1:
        bad(job, s["line"], f"the hygiene command is not in canonical form: {cmd_s[:100]!r}")


def _ci_pre_step(job: str, s: dict, bad) -> None:
    keys = s["keys"]
    label = keys.get("name") or keys.get("uses") or "?"
    if "\n".join(s["raw"]) == CI_BASE_STEP:
        return
    if "uses" in keys:
        if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+(?:/[\w./-]+)?@[0-9a-f]{40}(?:\s+#.*)?", keys["uses"]):
            bad(job, s["line"], f"step {label!r} before the hygiene run: not an action pinned by commit SHA")
        if set(keys) - {"uses", "with", "if", "name", "id"}:
            bad(job, s["line"], f"step {label!r} before the hygiene run: an action step with {sorted(set(keys) - {'uses', 'with', 'if', 'name', 'id'})}")
        for k, v in s["with"].items():
            v2 = v.split("   #", 1)[0].strip()
            if "${{ github." in v2 or (re.search(r"\$\{\{", v2) and not re.fullmatch(
                    r"(?:[\w./\"-]*\$\{\{ matrix\.(?:python|service|os) \}\}[\w./\"-]*|[^$]*)", v2)):
                bad(job, s["line"], f"step {label!r}: `with: {k}` holds a non-allowlisted expression")
        return
    extra = set(keys) - {"name", "run", "if", "id"}
    if extra:
        bad(job, s["line"], f"step {label!r} before the hygiene run sets {sorted(extra)} (env / shell / "
                            "working-directory only in the canonical base step)")
    cmds = _ci_setup_commands()
    for c in s["run"] or ["<no run>"]:
        if not any(r.fullmatch(c) for r in cmds):
            bad(job, s["line"], f"step {label!r} runs {c[:80]!r} before the hygiene run's base listing (only "
                                "pinned actions and the exact setup commands may come first)")


def cmd_lint(a: argparse.Namespace) -> int:
    allow = load_allowlist()
    entries = allow.get("allow", [])
    problems: list[str] = []
    used: set[int] = set()
    rules = set(a.rules.split(",")) if a.rules else {"L1", "L2", "L3", "L4", "L5"}
    for rel in _test_files():
        path = REPO / rel
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        lines = text.splitlines()
        if rel.suffix == ".py":
            try:
                tree = ast.parse(text)
            except SyntaxError as e:
                problems.append(violation("L0-parse", str(rel), str(e)))
                continue
            if "L1" in rules:
                v = _ClockFlow(str(rel), lines, _literal_names(tree), tree)
                v.visit(tree)
                for ln, func in v.hits:
                    e = _allowed(entries, "L1-wallclock", str(rel), func, lines[ln - 1])
                    if e:
                        used.add(id(e))
                        continue
                    problems.append(violation("L1-wallclock", f"{rel}:{ln}", f"in {func}: {lines[ln - 1].strip()[:140]}"))
            if "L2" in rules:
                for ln, func, what in _py_port_hits(tree):
                    e = _allowed(entries, "L2-ports", str(rel), func, lines[ln - 1])
                    if e:
                        used.add(id(e))
                        continue
                    problems.append(violation("L2-ports", f"{rel}:{ln}", f"in {func}: hard-coded port ({what})"))
        else:
            suffix = rel.suffix
            wallclock = {suffix: OTHER_WALLCLOCK.get(suffix, []) + _const_wallclock_patterns(suffix, text)}
            for i, line in enumerate(lines):
                if line.lstrip().startswith(("//", "#", "*")):
                    continue
                for rule, table, label in (("L1-wallclock", wallclock, "wall-clock upper bound"),
                                           ("L2-ports", OTHER_PORTS, "hard-coded port")):
                    if rule[:2] not in rules:
                        continue
                    for pat in table.get(suffix, []):
                        if pat.search(line):
                            func = _enclosing(lines, i, suffix)
                            e = _allowed(entries, rule, str(rel), func, line)
                            if e:
                                used.add(id(e))
                                break
                            problems.append(violation(rule, f"{rel}:{i + 1}", f"in {func}: {label}: {line.strip()[:140]}"))
                            break
    if "L3" in rules:
        problems += lint_counts(allow)
    if "L4" in rules:
        problems += lint_shared()
    ci = REPO / ".github" / "workflows" / "ci.yml"
    if "L5" in rules and ci.exists():
        problems += lint_ci_order(ci.read_text())
    if a.strict_allowlist:
        for e in entries:
            if e.get("rule") in ("L1-wallclock", "L2-ports") and id(e) not in used:
                problems.append(violation("L9-allowlist", e.get("path", "?"), f"allowlist entry matches nothing: {e}"))
        problems += lint_expected_skips(allow)
        native_source = REPO / "services/ledger-rust/src/bin/server.rs"
        if native_source.exists() and "mod cold_tests" in native_source.read_text():
            problems += [violation("L9-cold-parent", COLD_PARENT, x) for x in cold_child_contract()]
    by_service: dict[str, int] = {}
    for line in problems:
        where = line.split(" ", 3)[2]
        parts = where.split("/")
        key = "/".join(parts[:2]) if parts[0] in ("services", "apps") else parts[0].split(":")[0]
        by_service[key] = by_service.get(key, 0) + 1
    for line in problems:
        print(line)
    print(f"hygiene_check lint: {len(problems)} violation(s)" +
          ("".join(f"\n  {k}: {v}" for k, v in sorted(by_service.items())) if problems else ""))
    return 1 if problems else 0


SUITES = tuple(f"python:{s}" for s in PY_SERVICES) + ("python:cold-ledger-shutdown", "rust:ledger-rust", "go:orchestrator-go", "node:dashboard-ts")


def cmd_counts(a: argparse.Namespace) -> int:
    rows = read_counts_doc()
    if a.check:
        missing = [s for s in SUITES if s not in rows]
        extra = [s for s in rows if s not in SUITES]
        for s in missing:
            print(f"HYGIENE R6-counts docs/test-counts.md: no row for suite {s}")
        for s in extra:
            print(f"HYGIENE R6-counts docs/test-counts.md: row for unknown suite {s}")
        # the platform-only column is generated from the allowlist: the two must agree, and every entry is
        # well-formed (fix wave 26a, W26-5)
        allow = load_allowlist()
        notes = read_counts_notes()
        bad = []
        for s, entries in allow.get("platform_only_tests", {}).items():
            if s not in SUITES:
                bad.append(f"allowlist platform_only_tests names unknown suite {s}")
            for e in entries:
                if not (isinstance(e.get("test"), str) and e["test"] and isinstance(e.get("only_on"), list)
                        and e["only_on"] and all(isinstance(o, str) and o for o in e["only_on"]) and e.get("why")):
                    bad.append(f"allowlist platform_only_tests entry for {s} needs test, only_on and why: {e}")
        if "count_os_delta" in allow:
            bad.append("allowlist key count_os_delta is no longer read: name the tests in platform_only_tests")
        for s in rows:
            want = platform_note(platform_only(allow, s))
            if notes.get(s, "") != want:
                bad.append(f"row `{s}` platform-only column is {notes.get(s, '')!r}, the allowlist says {want!r}; "
                           f"regenerate with --counts write")
        for b in bad:
            print(f"HYGIENE R6-counts docs/test-counts.md: {b}")
        if missing or extra or bad:
            return 1
        print(f"docs/test-counts.md: {len(rows)} suites, one row each")
        return 0
    for k, v in sorted(rows.items()):
        print(f"{k}\t{v}")
    return 0


ZERO_SHA = re.compile(r"^0+$")


def _parents(rev: str) -> list[str]:
    r = subprocess.run(["git", "rev-list", "--parents", "-n", "1", rev], cwd=REPO, capture_output=True, text=True)
    return r.stdout.split()[1:] if r.returncode == 0 else []


def _ensure_commit(sha: str) -> str | None:
    """``sha`` as a commit of this clone, fetched from origin (depth 1) when a shallow CI clone lacks it."""
    got = _resolve_commit(sha)
    if got is None and re.fullmatch(r"[0-9a-f]{40}", sha):
        subprocess.run(["git", "fetch", "--no-tags", "--quiet", "--depth=1", "origin", sha], cwd=REPO,
                       capture_output=True)
        got = _resolve_commit(sha)
    return got


def _main_merge_base() -> str | None:
    """merge-base(HEAD, origin/main), fetching main (and, in a shallow clone, the history the merge base needs)."""
    subprocess.run(["git", "fetch", "--no-tags", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"],
                   cwd=REPO, capture_output=True)
    if _resolve_commit("refs/remotes/origin/main") is None:
        return None
    mb = _git_ok("merge-base", "HEAD", "refs/remotes/origin/main")
    if not mb and (_git_ok("rev-parse", "--is-shallow-repository") or "").strip() == "true":
        subprocess.run(["git", "fetch", "--no-tags", "--quiet", "--unshallow", "origin",
                        "+refs/heads/main:refs/remotes/origin/main"], cwd=REPO, capture_output=True)
        mb = _git_ok("merge-base", "HEAD", "refs/remotes/origin/main")
    return mb.strip() if mb and mb.strip() else None


def cmd_base(a: argparse.Namespace) -> int:
    """Print the commit a CI test job compares its test ids with (ADR 0054); exit 2 when there is none.

    pull request: the merge commit's first parent. Push to main: the previous tip (github.event.before). Anything
    else (workflow_dispatch, a first push, any push to another branch): merge-base(HEAD, origin/main), so a removal
    made in an earlier commit of the branch is still compared with main (AEGIS rt-counterfeit, review item)."""
    def say(msg: str) -> None:
        print(f"hygiene_check base: {msg}", file=sys.stderr, flush=True)

    head_parents = _parents("HEAD")
    sha = None
    if a.event in ("pull_request", "pull_request_target"):
        if len(head_parents) >= 2:
            # actions/checkout checks out refs/pull/N/merge: its first parent is the base tip it was merged onto,
            # so the comparison is exactly "what merging this PR now would remove"
            sha = head_parents[0]
            if a.pr_base and _resolve_commit(a.pr_base) not in (None, sha):
                say(f"note: pull_request.base.sha {a.pr_base[:12]} is not the merge commit's first parent "
                    f"{sha[:12]}; using the first parent (the tree this merge was built on)")
            say(f"pull request: the merge commit's first parent {sha}")
        elif a.pr_base:
            sha = _ensure_commit(a.pr_base)
            say(f"pull request without a merge commit: its base {a.pr_base}")
    elif a.event == "push" and a.ref == "refs/heads/main":
        if a.before and not ZERO_SHA.match(a.before):
            sha = _ensure_commit(a.before)
            if sha is None:
                say(f"push to main: the previous tip {a.before} cannot be fetched; failing closed")
                return 2
            say(f"push to main: the previous tip {sha}")
        elif head_parents:
            sha = head_parents[0]
            say(f"push to main without a previous tip: HEAD's first parent {sha}")
    else:
        sha = _main_merge_base()
        if sha is None:
            say(f"{a.event or 'run'} on {a.ref or 'an unnamed ref'}: origin/main cannot be fetched or has no merge "
                "base with HEAD; failing closed")
            return 2
        say(f"{a.event or 'run'} on {a.ref or 'an unnamed ref'}: merge-base(HEAD, origin/main) {sha}")
    if sha is None:
        say("no base commit can be resolved; the identity check fails closed (does the checkout have "
            "fetch-depth: 2?)")
        return 2
    bad = toolchain_file_changes(sha)
    if bad:
        for b in bad:
            say(b)
        say("failing closed: rustup and cargo read these from the working directory, so a branch's copy would run "
            "before the base listing (ADR 0054 round 10); add a reviewed entry to the allowlist's toolchain_files")
        return 2
    print(sha)
    return 0


TOOLCHAIN_FILE = re.compile(r"(?:^|/)(?:rust-toolchain(?:\.toml)?|\.cargo/config(?:\.toml)?)$")


def toolchain_file_changes(base: str, allow: dict | None = None) -> list[str]:
    """Every rust-toolchain / rust-toolchain.toml / .cargo/config / .cargo/config.toml the branch adds, changes or
    removes relative to ``base`` that the allowlist's ``toolchain_files`` does not pin (path + sha256 of HEAD's
    copy, with a reason). rustup reads rust-toolchain* and cargo reads .cargo/config* from the working directory and
    its parents at the first cargo / rustc call: a toolchain `path`, a `rustc-wrapper` or a target `runner` there
    would run the branch's binary before the base listing (ADR 0054 round 10)."""
    import hashlib
    allow = load_allowlist() if allow is None else allow
    ok = {(e.get("path"), h) for e in allow.get("toolchain_files", []) if e.get("why") for h in e.get("sha256", [])}
    r = subprocess.run(["git", "diff", "--name-status", "--no-renames", base, "HEAD"], cwd=REPO, capture_output=True,
                       text=True)
    if r.returncode != 0:
        return [f"could not diff the branch against {base}: {r.stderr.strip()}"]
    out = []
    for line in r.stdout.splitlines():
        status, _, path = line.partition("\t")
        if not TOOLCHAIN_FILE.search(path):
            continue
        if status.startswith("D"):
            out.append(f"{path} is removed by the branch (not allowlisted)")
            continue
        try:
            digest = hashlib.sha256(subprocess.run(["git", "show", f"HEAD:{path}"], cwd=REPO, capture_output=True,
                                                   check=True).stdout).hexdigest()
        except subprocess.CalledProcessError:
            digest = "<unreadable>"
        if (path, digest) not in ok:
            out.append(f"{path} is added or changed by the branch (sha256 {digest}; not in toolchain_files)")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one suite under the hygiene rules R1-R6")
    r.add_argument("--suite", required=True, help="suite id, e.g. python:detection-py, rust:ledger-rust")
    r.add_argument("--kind", required=True, choices=("pytest", "cargo", "go", "node", "none"),
                   help="how tests and skips are counted; none = not a test suite (R5/R6 off), e.g. a live run")
    r.add_argument("--cwd", help="directory to run in, relative to the repo root")
    r.add_argument("--work-dir", help="where the private TMPDIR is made (default $RUNNER_TEMP or ~/.cache/zbm-hygiene)")
    r.add_argument("--allow-ignored", action="append", default=[], help="git-ignored path the run may create")
    r.add_argument("--tmp-ignore", action="append", default=[],
                   help="regex of /tmp entry names another process on this machine creates (never in CI)")
    r.add_argument("--system-tmp", help="the directory R3 watches for new entries (default /tmp; the self-test "
                                        "points it at a private directory so other processes' /tmp entries cannot "
                                        "fail it; never in CI)")
    r.add_argument("--counts", choices=("check", "write", "off"), default="check")
    r.add_argument("--count-os", help="OS whose platform-only tests R6 applies (default: this one; the self-test "
                                      "uses it to check another OS's rules)")
    r.add_argument("--base", help="commit to compare this run's test ids with (R6 identity, ADR 0054); pytest, "
                                  "cargo and go suites; required in GitHub Actions")
    r.add_argument("--list-cmd", help="shell command that prints the suite's full listing (cargo/go format), run in "
                                      "the --cwd of HEAD and of the base tree; default: the suite's own runner. For "
                                      "the self-test only: refused in GitHub Actions")
    r.add_argument("--list-timeout", type=float, default=LIST_TIMEOUT,
                   help=f"seconds a full listing may take before it fails closed (default {LIST_TIMEOUT})")
    r.add_argument("command", nargs=argparse.REMAINDER)
    lp = sub.add_parser("lint", help="static rules L1-L4 over the whole tree")
    lp.add_argument("--rules", help="comma list of L1,L2,L3,L4 (default all)")
    lp.add_argument("--strict-allowlist", action="store_true", help="also fail on allowlist entries that match nothing")
    c = sub.add_parser("counts", help="show docs/test-counts.md")
    c.add_argument("--check", action="store_true")
    b = sub.add_parser("base", help="print the commit a CI test job compares its test ids with")
    b.add_argument("--event", default="", help="github.event_name")
    b.add_argument("--before", default="", help="github.event.before (push)")
    b.add_argument("--pr-base", default="", help="github.event.pull_request.base.sha")
    b.add_argument("--ref", default="", help="github.ref (a push compares with its previous tip only on "
                                             "refs/heads/main)")
    a = ap.parse_args(argv)
    return {"run": cmd_run, "lint": cmd_lint, "counts": cmd_counts, "base": cmd_base}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
