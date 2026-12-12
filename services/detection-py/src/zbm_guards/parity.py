"""C4 switch-off parity: with a lane's switch off, every output is byte-identical to main (ADR 0056). Test helper.

A lane writes ONE scenario function, ``scenario(rec, env)``, that drives its real code with ``env`` and hands every
output to the ``ParityRecorder`` ``rec``, on six channels (``CHANNELS``): status, snapshot, report_json, report_md,
ledger_events, request_bodies. Then:

1. record the baseline ONCE from main::

       cd services/detection-py/src && python -m zbm_guards.parity record --repo ../../.. --ref <main sha> \\
           --service-dir services/detection-py --scenario-dir ../tests --scenario my_parity:scenario \\
           --switch RR_MY_SWITCH --out ../tests/fixtures/parity/my.main.json

2. assert in a test on the branch::

       assert_switch_off_parity(my_parity.scenario, FIXTURE, switches=("RR_MY_SWITCH",))

   which runs the scenario once per off form (default: the switch absent, then set to "0", the explicit off form of
   ``zbm_guards.env.env_switch``; a truthy-coercion bug such as ``if env.get(SWITCH):`` fails here) and compares
   every channel byte for byte with the baseline;

3. where main's commit is in the clone (a CI job with full history, an AEGIS run), confirm the fixture really is
   main's output: ``python -m zbm_guards.parity verify ... --fixture <file>`` (``verify_baseline``) records again
   from the fixture's base and refuses a fixture that differs.

What is kept, exactly:
- ``bytes`` as given, ``str`` as UTF-8, a dict/list as compact JSON in insertion order. Only JSON's own types are
  accepted: a non-``str`` key, a tuple, a set, bytes or any other object is refused, never folded into JSON (red team
  on 465b214, p40 C);
- ``record_requests`` wraps a sync httpx transport and keeps, per request, ``METHOD URL``, every header and the body;
  ``response`` keeps the status, every header and the body. Headers are lower-cased and sorted by name (values in
  their original order); the value of a sensitive header (authorization, cookie, set-cookie, or a name containing
  token, secret, key, signature, password, session or auth) is kept as ``sha256:<hex>``, so a changed secret is
  still a difference but the secret is not written into a fixture (p40 A, B).

Baselines (format ``zbm-parity/2``) are bound to main by content: ``base`` (the commit), ``tree`` (the git tree id of
main's service dir at that commit), ``scenario`` and ``scenario_sha256`` (the scenario module's source). The check
refuses a baseline whose scenario source has changed since it was recorded. Baselines are written only by ``record``
(the writer is private). A hand-written fixture cannot be told from a real one without main's objects: that is
what ``verify`` is for (p40 D).

``record`` (p41, p50, p42; round 3 redesign approved Dec 11 2026): main's baseline is recorded in a child process
that cannot reach the branch tree by path.
- The child runs on copies in a fresh temp dir outside the repo (a temp dir inside the branch tree is refused):
  ``git archive`` of main's commit, a copy of this package and of each scenario dir. Its cwd is main's archived
  service dir; it runs ``python -I -B`` with every ``PYTHON*`` and ``LD_*`` variable removed and the switches unset.
- Kernel layer (required by default): Landlock. From before the scenario is imported, the child (and anything it
  starts) may read only the temp root, the Python installation and system dirs (/dev, /proc, /sys, /etc, /lib,
  /usr/lib and locale/zoneinfo data), may write only its own temp and output dirs (not the archived copies), and may
  execute nothing. This holds for every route into the kernel: Python's open, ctypes/libc, os.mkdir, os.rename,
  ``_posixsubprocess``. Where ``unshare`` can make a private mount namespace (root, or unprivileged user namespaces
  allowed), the branch tree (the repo, its top level, this package's source and the scenario dirs) is also covered
  by an empty read-only tmpfs, so it is not even there to name. A branch tree under one of the readable dirs cannot
  be isolated and is refused.
- Checks: before the scenario runs, sys.path is cut to entries inside the temp root or the Python installation, and
  every imported module's file must lie there (checked again after import and after the run); the audit hook
  refuses, as a secondary check, reads outside the readable dirs, writes outside the temp/output dirs, ctypes and
  process starts (``_posixsubprocess.fork_exec``, which raises no audit event, is replaced); any refusal, even one
  the scenario caught, refuses the recording. After the run the copies' sha256 must be unchanged. The hook cannot
  see what CPython raises no audit event for (os.mkfifo, os.mknod, raw syscalls through an already-loaded library);
  that is the kernel layer's job.
- What it does NOT guarantee: Landlock does not limit network access or reads through file descriptors the child
  inherited (it inherits none but stdio); the Python installation itself is trusted and readable (a venv inside the
  repo is readable, though nothing else of the repo is); a kernel without Landlock gets no kernel layer at all.
  There ``record`` refuses unless ``isolation="audit"`` is named: the audit hook, the sha256 check and, where strace
  is installed, an ``strace -f`` log scanned for branch paths and process starts. That mode detects; it does not
  physically prevent, and a determined scenario may get past an audit hook.

Parity compares bytes, so a scenario must be deterministic (fix clocks, ids, temp paths). Both the check and the
recorder run the first off form twice and refuse a scenario whose two runs differ, naming the channel.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import inspect
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, NoReturn

import httpx

__all__ = ["CHANNELS", "ISOLATIONS", "MAIN_BASE", "MAIN_SERVICE_TREE", "ParityCapture", "ParityFixtureError",
           "ParityMismatch", "ParityRecorder", "Scenario", "assert_switch_off_parity", "compare", "encode",
           "landlock_abi", "load_baseline", "namespace_available", "record_baseline", "run_scenario", "scenario_name",
           "scenario_source_sha256", "verify_baseline"]

MAIN_BASE: Final = "87e98a58580932eef882660318f4117dfe7c4569"
# git rev-parse MAIN_BASE:services/detection-py
MAIN_SERVICE_TREE: Final = "afeab42adc673960216ff71f250656901780c73a"
CHANNELS: Final = ("status", "snapshot", "report_json", "report_md", "ledger_events", "request_bodies")
FORMAT: Final = "zbm-parity/2"
_SHA1 = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SENSITIVE = re.compile(r"^(authorization|proxy-authorization|cookie|set-cookie)$|token|secret|key|signature|"
                        r"password|session|auth", re.IGNORECASE)
_CONTEXT: Final = 24
GIT_TIMEOUT_S: Final = 300
RECORD_TIMEOUT_S: Final = 600


class ParityMismatch(AssertionError):
    """A switch-off output differs from main's."""


class ParityFixtureError(ValueError):
    """A baseline, scenario or argument that cannot give a meaningful parity check."""


def _check_json(value: object) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ParityFixtureError("not JSON-encodable: a non-finite float")
        return
    if type(value) is list:
        for v in value:
            _check_json(v)
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if type(k) is not str:
                raise ParityFixtureError(f"not JSON-encodable: a {type(k).__name__} key would be folded to a string")
            _check_json(v)
        return
    raise ParityFixtureError(f"not JSON-encodable: {type(value).__name__} is not a JSON type")


def encode(data: bytes | bytearray | str | Mapping[str, object] | list[object]) -> bytes:
    """The exact bytes a channel keeps for ``data``."""
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    if isinstance(data, str):
        return data.encode("utf-8")
    if isinstance(data, (Mapping, list)) and type(data) is not tuple:
        _check_json(data)
        return json.dumps(dict(data) if isinstance(data, Mapping) else data, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")      # _check_json already refused nan/inf
    raise ParityFixtureError(f"a channel takes bytes, str, dict or list, not {type(data).__name__}")


def _headers_block(headers: httpx.Headers) -> bytes:
    lines = []
    for raw_name, raw_value in sorted(headers.raw, key=lambda kv: kv[0].lower()):
        name = raw_name.decode("latin-1").lower()
        value = raw_value.decode("latin-1")
        if _SENSITIVE.search(name):
            value = "sha256:" + hashlib.sha256(raw_value).hexdigest()
        lines.append(f"{name}: {value}\n")
    return "".join(lines).encode("latin-1")


@dataclass(frozen=True, slots=True)
class ParityCapture:
    channels: Mapping[str, tuple[bytes, ...]]

    def empty(self) -> bool:
        return not any(self.channels[c] for c in CHANNELS)


class _RecordingTransport(httpx.BaseTransport):
    def __init__(self, rec: ParityRecorder, inner: httpx.BaseTransport) -> None:
        self._rec, self._inner = rec, inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._rec.add("request_bodies", f"{request.method} {request.url}\n".encode() + _headers_block(request.headers)
                      + b"\n" + request.read())
        return self._inner.handle_request(request)


class ParityRecorder:
    """Collects a scenario's outputs, in order, per channel."""

    def __init__(self) -> None:
        self._items: dict[str, list[bytes]] = {c: [] for c in CHANNELS}

    def add(self, channel: str, data: bytes | bytearray | str | Mapping[str, object] | list[object]) -> None:
        if channel not in self._items:
            raise ParityFixtureError(f"unknown channel {channel!r}; channels are {CHANNELS}")
        self._items[channel].append(encode(data))

    def status(self, data: bytes | str | Mapping[str, object]) -> None:
        self.add("status", data)

    def snapshot(self, data: bytes | str | Mapping[str, object]) -> None:
        self.add("snapshot", data)

    def report_json(self, data: bytes | str | Mapping[str, object]) -> None:
        self.add("report_json", data)

    def report_md(self, data: bytes | str) -> None:
        self.add("report_md", data)

    def ledger_event(self, data: bytes | str | Mapping[str, object]) -> None:
        self.add("ledger_events", data)

    def request_body(self, data: bytes | str | Mapping[str, object]) -> None:
        self.add("request_bodies", data)

    def response(self, channel: str, resp: httpx.Response) -> None:
        """Keep an HTTP answer as ``"<status>\\n" + headers + "\\n" + body``."""
        self.add(channel, f"{resp.status_code}\n".encode() + _headers_block(resp.headers) + b"\n" + resp.content)

    def record_requests(self, inner: httpx.BaseTransport) -> httpx.BaseTransport:
        """Wrap a sync httpx transport so every request sent through it is kept on ``request_bodies``."""
        return _RecordingTransport(self, inner)

    def capture(self) -> ParityCapture:
        return ParityCapture(MappingProxyType({c: tuple(v) for c, v in self._items.items()}))


Scenario = Callable[[ParityRecorder, Mapping[str, str]], None]


def scenario_name(scenario: Scenario) -> str:
    return f"{scenario.__module__}:{scenario.__qualname__}"


def scenario_source_sha256(scenario: Scenario) -> str:
    """sha256 of the source file that defines ``scenario`` (a changed scenario needs a new baseline)."""
    try:
        path = inspect.getsourcefile(scenario)
    except TypeError:                        # a builtin or C function
        path = None
    if path is None:
        raise ParityFixtureError("the scenario has no source file")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_scenario(scenario: Scenario, env: Mapping[str, str]) -> ParityCapture:
    rec = ParityRecorder()
    scenario(rec, env)
    return rec.capture()


def _deterministic(first: ParityCapture, scenario: Scenario, env: Mapping[str, str]) -> None:
    try:
        compare(first, run_scenario(scenario, env), label="same scenario, run twice")
    except ParityMismatch as e:
        raise ParityFixtureError(f"the scenario is not deterministic (fix its clocks, ids, temp paths): {e}") from None


def compare(expected: ParityCapture, actual: ParityCapture, *, label: str = "") -> None:
    """Raise ``ParityMismatch`` at the first channel/item/byte where ``actual`` differs from ``expected`` (main)."""
    tag = f"switch-off parity broken [{label}]" if label else "switch-off parity broken"
    for ch in CHANNELS:
        want, got = expected.channels[ch], actual.channels[ch]
        if len(want) != len(got):
            raise ParityMismatch(f"{tag}: channel {ch!r}: main has {len(want)} item(s), branch has {len(got)} item(s)")
        for i, a in enumerate(want):
            b = got[i]
            if a == b:
                continue
            off = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            lo = max(off - _CONTEXT, 0)
            raise ParityMismatch(f"{tag}: channel {ch!r} item {i}: first difference at byte {off} (main {len(a)} "
                                 f"bytes, branch {len(b)} bytes): main {a[lo:off + _CONTEXT]!r} "
                                 f"branch {b[lo:off + _CONTEXT]!r}")


# ---- baseline files -------------------------------------------------------------------------------------------

def _item_out(data: bytes) -> dict[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    try:
        return {"text": data.decode("utf-8"), "sha256": digest}
    except UnicodeDecodeError:
        return {"b64": base64.b64encode(data).decode("ascii"), "sha256": digest}


def _item_in(item: object) -> bytes:
    if not isinstance(item, dict) or set(item) not in ({"text", "sha256"}, {"b64", "sha256"}):
        raise ParityFixtureError("each baseline item is {text|b64, sha256}")
    try:
        data = item["text"].encode("utf-8") if "text" in item else base64.b64decode(item["b64"], validate=True)
    except (AttributeError, ValueError, TypeError):
        raise ParityFixtureError("a baseline item does not decode") from None
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise ParityFixtureError("a baseline item fails its sha256")
    return data


def _write_baseline(path: Path | str, capture: ParityCapture, *, base: str, tree: str, scenario: str,
                    scenario_sha256: str) -> None:
    """Private: baselines come from ``record``. Kept importable for the module's own tests."""
    if not isinstance(base, str) or not _SHA1.fullmatch(base):
        raise ParityFixtureError("base must be a full lowercase commit sha")
    if not isinstance(tree, str) or not _SHA1.fullmatch(tree):
        raise ParityFixtureError("tree must be a full lowercase git tree id")
    if not isinstance(scenario_sha256, str) or not _SHA256.fullmatch(scenario_sha256):
        raise ParityFixtureError("scenario_sha256 must be a sha256 hex digest")
    if capture.empty():
        raise ParityFixtureError("the scenario captured nothing; a parity check over nothing cannot fail")
    doc = {"format": FORMAT, "base": base, "tree": tree, "scenario": scenario, "scenario_sha256": scenario_sha256,
           "channels": {c: [_item_out(d) for d in capture.channels[c]] for c in CHANNELS}}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _load_doc(path: Path | str, *, scenario: str, expected_base: str | None) -> tuple[ParityCapture, dict[str, Any]]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ParityFixtureError(f"baseline unreadable: {type(e).__name__}") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ParityFixtureError(f"baseline is not {FORMAT}")
    if not isinstance(doc.get("base"), str) or not _SHA1.fullmatch(doc["base"]):
        raise ParityFixtureError("baseline base is not a commit sha")
    if expected_base is not None and doc["base"] != expected_base:
        raise ParityFixtureError(f"baseline was not recorded from {expected_base}")
    if not isinstance(doc.get("tree"), str) or not _SHA1.fullmatch(doc["tree"]):
        raise ParityFixtureError("baseline tree is not a git tree id")
    if not isinstance(doc.get("scenario_sha256"), str) or not _SHA256.fullmatch(doc["scenario_sha256"]):
        raise ParityFixtureError("baseline scenario_sha256 is not a sha256")
    if doc.get("scenario") != scenario:
        raise ParityFixtureError(f"baseline is for scenario {doc.get('scenario')!r}, not {scenario!r}")
    chans = doc.get("channels")
    if not isinstance(chans, dict) or set(chans) != set(CHANNELS):
        raise ParityFixtureError(f"baseline channels must be exactly {CHANNELS}")
    out: dict[str, tuple[bytes, ...]] = {}
    for c in CHANNELS:
        if not isinstance(chans[c], list):
            raise ParityFixtureError(f"baseline channel {c!r} is not a list")
        out[c] = tuple(_item_in(it) for it in chans[c])
    cap = ParityCapture(MappingProxyType(out))
    if cap.empty():
        raise ParityFixtureError("the baseline captured nothing; a parity check over nothing cannot fail")
    return cap, doc


def load_baseline(path: Path | str, *, scenario: str, expected_base: str = MAIN_BASE,
                  scenario_sha256: str | None = None) -> ParityCapture:
    cap, doc = _load_doc(path, scenario=scenario, expected_base=expected_base)
    if scenario_sha256 is not None and doc["scenario_sha256"] != scenario_sha256:
        raise ParityFixtureError("the scenario source changed since the baseline was recorded; record it again")
    return cap


# ---- the check ------------------------------------------------------------------------------------------------

def _check_switches(switches: Sequence[str]) -> tuple[str, ...]:
    if isinstance(switches, str) or not isinstance(switches, (list, tuple)):
        raise ParityFixtureError("switches must be a list or tuple of names")
    got = tuple(switches)
    if not got or not all(isinstance(s, str) and s for s in got) or len(set(got)) != len(got):
        raise ParityFixtureError("switches must be distinct non-empty names, at least one")
    return got


def _off_envs(base_env: Mapping[str, str], switches: tuple[str, ...],
              off_forms: Sequence[str | None]) -> list[tuple[str, dict[str, str]]]:
    forms = tuple(off_forms)
    if not forms or not all(f is None or isinstance(f, str) for f in forms) or len(set(forms)) != len(forms):
        raise ParityFixtureError("off_forms must be distinct str or None (absent), at least one")
    runs = []
    for form in forms:
        env = dict(base_env)
        for s in switches:
            if form is None:
                env.pop(s, None)
            else:
                env[s] = form
        label = "absent" if form is None else ",".join(f"{s}={form}" for s in switches)
        runs.append((label, env))
    return runs


def assert_switch_off_parity(scenario: Scenario, fixture: Path | str, *, switches: Sequence[str],
                             off_forms: Sequence[str | None] = (None, "0"),
                             base_env: Mapping[str, str] | None = None, expected_base: str = MAIN_BASE) -> None:
    """Run ``scenario`` once per off form and assert every channel equals the main baseline in ``fixture``.

    The first off form runs twice; differing runs raise ``ParityFixtureError`` (not deterministic). ``base_env``
    (default empty, not ``os.environ``) is copied per run; the caller's mapping is never changed. A baseline whose
    scenario source differs from the scenario's current source is refused.
    """
    names = _check_switches(switches)
    runs = _off_envs(base_env or {}, names, off_forms)
    baseline = load_baseline(fixture, scenario=scenario_name(scenario), expected_base=expected_base,
                             scenario_sha256=scenario_source_sha256(scenario))
    for n, (label, env) in enumerate(runs):
        cap = run_scenario(scenario, env)
        if n == 0:
            _deterministic(cap, scenario, env)
        compare(baseline, cap, label=label)


# ---- recording from main, in an isolated child ------------------------------------------------------------------

def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              timeout=GIT_TIMEOUT_S).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        raise ParityFixtureError(f"git {args[0]} failed: {type(e).__name__}") from None


_BOOT = """import json, sys
cfg = json.loads(sys.argv[1])
sys.path[:0] = cfg["path"]
from zbm_guards.parity import _child_main
raise SystemExit(_child_main(cfg))
"""

ISOLATIONS: Final = ("auto", "landlock", "audit")
# The layers each mode turns on. ``_layers=`` (tests only) runs a subset, so each layer is shown to work alone.
LAYERS: Final = frozenset({"ns", "landlock", "hook", "imports", "digest", "strace"})
_MODE_LAYERS: Final = MappingProxyType({"auto": frozenset({"ns", "landlock", "hook", "imports", "digest"}),
                                        "landlock": frozenset({"landlock", "hook", "imports", "digest"}),
                                        "audit": frozenset({"hook", "imports", "digest", "strace"})})
_SYSTEM_READ: Final = ("/dev", "/proc", "/sys", "/etc", "/usr/share/zoneinfo", "/usr/lib/locale", "/usr/share/locale",
                       "/lib", "/lib64", "/usr/lib", "/usr/lib64")
_STRIPPED_ENV: Final = ("PYTHON", "LD_")

# Landlock (Linux >= 5.13): same syscall numbers on every architecture.
_LL_CREATE, _LL_ADD, _LL_RESTRICT = 444, 445, 446
_LL_EXECUTE, _LL_WRITE_FILE, _LL_READ_FILE, _LL_READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_LL_TRUNCATE, _LL_IOCTL_DEV = 1 << 14, 1 << 15


def _libc() -> Any:
    import ctypes
    lib = ctypes.CDLL(None, use_errno=True)
    lib.syscall.restype = ctypes.c_long
    return lib


def landlock_abi() -> int:
    """The kernel's Landlock ABI version; 0 where Landlock is missing or disabled (or not Linux)."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        return max(int(_libc().syscall(_LL_CREATE, None, 0, 1)), 0)
    except (OSError, AttributeError):
        return 0


def _ll_handled(abi: int) -> int:
    bits = (1 << 13) - 1                         # ABI 1: execute .. make_sym
    if abi >= 2:
        bits |= 1 << 13                          # refer (rename/link across dirs)
    if abi >= 3:
        bits |= _LL_TRUNCATE
    if abi >= 5:
        bits |= _LL_IOCTL_DEV
    return bits


def _landlock(read: Sequence[str], write: Sequence[str]) -> int:
    """Child only: from here on this process (and anything it starts) may read only under ``read`` and ``write``,
    write only under ``write``, and execute nothing. Raises ``OSError`` if the kernel refuses."""
    import ctypes

    class _PathBeneath(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]

    abi = landlock_abi()
    if abi < 1:
        raise OSError("Landlock is not available")
    libc = _libc()
    handled = _ll_handled(abi)
    file_bits = _LL_EXECUTE | _LL_WRITE_FILE | _LL_READ_FILE | _LL_TRUNCATE | _LL_IOCTL_DEV
    attr = ctypes.c_uint64(handled)
    rs = libc.syscall(_LL_CREATE, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if rs < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset failed")
    try:
        rules = [(p, _LL_READ_FILE | _LL_READ_DIR) for p in read] + [(p, handled & ~_LL_EXECUTE) for p in write]
        for path, access in rules:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue                         # a listed dir this machine does not have
            try:
                if not os.path.isdir(path):
                    access &= file_bits
                rule = _PathBeneath(access & handled, fd)
                if libc.syscall(_LL_ADD, rs, 1, ctypes.byref(rule), 0) < 0:
                    raise OSError(ctypes.get_errno(), f"landlock_add_rule failed for {path}")
            finally:
                os.close(fd)
        if libc.prctl(38, 1, 0, 0, 0) != 0:      # PR_SET_NO_NEW_PRIVS
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
        if libc.syscall(_LL_RESTRICT, rs, 0) < 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self failed")
    finally:
        os.close(rs)
    return abi


def _unshare_argv() -> list[str]:
    argv = ["unshare", "--mount", "--propagation", "private"]
    if os.geteuid() != 0:
        argv += ["--user", "--map-root-user"]
    return [*argv, "--"]


def _hide(paths: Sequence[str]) -> int:
    """Child only, inside a private mount namespace: cover each path with an empty read-only tmpfs. Returns how many
    were covered (a refused mount is skipped; Landlock still stands behind it)."""
    libc = _libc()
    flags = 1 | 2 | 4 | 8                         # MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC
    return sum(libc.mount(b"tmpfs", os.fsencode(p), b"tmpfs", flags, b"size=4k,mode=0555") == 0 for p in paths)


_NS_CACHE: dict[str, bool] = {}


def namespace_available() -> bool:
    """True where ``unshare`` can make a private mount namespace in which this user may mount (cached)."""
    if "ok" not in _NS_CACHE:
        ok = False
        if sys.platform.startswith("linux") and shutil.which("unshare"):
            with tempfile.TemporaryDirectory(prefix="zbm-parity-ns-") as d:
                code = (f"import sys\nsys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
                        f"from zbm_guards.parity import _hide\nraise SystemExit(0 if _hide([{d!r}]) == 1 else 3)\n")
                try:
                    ok = subprocess.run([*_unshare_argv(), sys.executable, "-I", "-B", "-c", code],
                                        capture_output=True, timeout=60).returncode == 0
                except (OSError, subprocess.TimeoutExpired):
                    ok = False
        _NS_CACHE["ok"] = ok
    return _NS_CACHE["ok"]


def _tree_digest(path: str) -> str:
    """sha256 over every file's relative path and bytes under ``path`` (symlinks by their target text)."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, path).encode("utf-8", "surrogateescape")
            data = os.readlink(full).encode() if os.path.islink(full) else Path(full).read_bytes()
            h.update(len(rel).to_bytes(8, "big") + rel + len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def _prefixes() -> list[str]:
    return sorted({os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)})


def _strace_findings(log: Path, hidden: Sequence[str], write: Sequence[str]) -> list[str]:
    """Audit mode: paths under the branch tree, and any process started, in an ``strace -f`` log."""
    found = []
    execs = 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if "execve(" in line and "= -1" not in line:
            execs += 1
            if execs > 1:
                found.append("start a process (strace: execve)")
        for path in re.findall(r'"(/[^"]*)"', line):
            if _under(os.path.normpath(path), hidden) and not _under(os.path.normpath(path), write):
                found.append(f"{path} (strace)")
    return found


def record_baseline(*, repo: Path | str, ref: str, service_dir: str, scenario: str, scenario_dirs: Iterable[Path | str],
                    out: Path | str, switches: Sequence[str], extra_paths: Sequence[str] = (),
                    timeout_s: float = RECORD_TIMEOUT_S, isolation: str = "auto",
                    _layers: Iterable[str] | None = None) -> str:
    """Run ``scenario`` on ``ref``'s tree of ``service_dir`` (switches absent) in an isolated child; write ``out``.

    Returns the full sha of ``ref``. ``isolation``: ``"auto"`` (default: Landlock, plus a private mount namespace
    where one can be made), ``"landlock"`` (Landlock only) or ``"audit"`` (no kernel layer: the audit hook, an
    ``strace`` check where strace exists, and the copies' sha256; weak, and only when asked for by name). Refused:
    no kernel layer outside audit mode; a temp dir inside the branch tree; a branch tree under a dir the child may
    read; a recording that tried to read outside the copies and the Python installation, to write outside its temp
    dir, to use ctypes or to start a process; one that changed the copies; a non-deterministic scenario.
    """
    names = _check_switches(switches)
    if type(isolation) is not str or isolation not in ISOLATIONS:
        raise ParityFixtureError(f"isolation must be one of {ISOLATIONS}")
    if scenario.count(":") != 1:
        raise ParityFixtureError("scenario must be 'module:qualname'")
    layers = _MODE_LAYERS[isolation] if _layers is None else frozenset(_layers)
    if not layers <= LAYERS:
        raise ParityFixtureError(f"unknown isolation layers {sorted(layers - LAYERS)}")
    if "landlock" in layers and landlock_abi() < 1:
        raise ParityFixtureError("no kernel isolation (Landlock) on this platform: the branch tree would stay "
                                 "reachable from the recording; isolation='audit' is the weak mode, by name only")
    repo_p = Path(repo).resolve()
    sha = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
    tree_id = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{sha}:{service_dir}").decode().strip()
    top = os.path.realpath(_git(repo_p, "rev-parse", "--show-toplevel").decode().strip())
    archive = _git(repo_p, "archive", "--format=tar", sha, "--", service_dir, *extra_paths)
    scen_srcs = [Path(d).resolve() for d in scenario_dirs]
    hidden = sorted({str(repo_p), top, str(Path(__file__).resolve().parent), *map(str, scen_srcs)})
    root = os.path.realpath(tempfile.mkdtemp(prefix="zbm-parity-"))
    try:
        if _under(root, hidden):
            raise ParityFixtureError(f"the temp dir {root} is inside the branch tree; set TMPDIR outside it")
        readable = [*_prefixes(), *_SYSTEM_READ]
        for h in hidden:
            if _under(h, readable):
                raise ParityFixtureError(f"the branch tree {h} is under a dir the recording child may read "
                                         "(readable); it cannot be isolated")
        rootp = Path(root)
        tree, guards, ctmp, outd = rootp / "tree", rootp / "guards", rootp / "tmp", rootp / "out"
        ctmp.mkdir()
        outd.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            tf.extractall(tree, filter="data")
        shutil.copytree(Path(__file__).resolve().parent, guards / "zbm_guards",
                        ignore=shutil.ignore_patterns("__pycache__"))
        scen_copies = []
        for i, d in enumerate(scen_srcs):
            dest = rootp / "scen" / str(i)
            shutil.copytree(d, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            scen_copies.append(str(dest))
        boot = rootp / "boot.py"
        boot.write_text(_BOOT, encoding="utf-8")
        copies = [str(tree), str(guards), *scen_copies, str(boot)]
        before = [_tree_digest(c) if os.path.isdir(c) else hashlib.sha256(Path(c).read_bytes()).hexdigest()
                  for c in copies]
        use_ns = "ns" in layers and namespace_available()
        cfg = {"path": [str(tree / service_dir / "src"), str(guards), *scen_copies], "scenario": scenario,
               "out": str(outd / "baseline.json"), "base": sha, "tree": tree_id, "root": root,
               "read": [root, *readable], "write": [str(ctmp), str(outd)], "imports": [root, *_prefixes()],
               "landlock": "landlock" in layers, "hook": "hook" in layers, "imports_check": "imports" in layers,
               "hide": hidden if use_ns else []}
        env = {k: v for k, v in os.environ.items() if k not in names and not k.startswith(_STRIPPED_ENV)}
        env.update(TMPDIR=str(ctmp), TMP=str(ctmp), TEMP=str(ctmp))
        argv = [sys.executable, "-I", "-B", str(boot), json.dumps(cfg)]
        if use_ns:
            argv = [*_unshare_argv(), *argv]
        trace = rootp / "strace.log"
        if "strace" in layers and shutil.which("strace"):
            argv = ["strace", "-f", "-qq", "-e", "trace=%file,%process", "-o", str(trace), *argv]
        try:
            r = subprocess.run(argv, cwd=tree / service_dir, env=env, capture_output=True, text=True,
                               timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise ParityFixtureError(f"the recording run did not finish within {timeout_s:g}s") from None
        if r.returncode != 0:
            raise ParityFixtureError(f"the recording run failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
        after = [_tree_digest(c) if os.path.isdir(c) else hashlib.sha256(Path(c).read_bytes()).hexdigest()
                 for c in copies]
        if "digest" in layers and after != before:
            raise ParityFixtureError("the recording run changed main's archived tree or the copies")
        if trace.exists():
            found = _strace_findings(trace, hidden, cfg["write"])
            if found:
                raise ParityFixtureError(f"the recording run tried to read outside main's archived tree ({found[0]})")
        out_p = Path(out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(outd / "baseline.json", out_p)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return sha


def verify_baseline(fixture: Path | str, *, repo: Path | str, service_dir: str, scenario: str,
                    scenario_dirs: Iterable[Path | str], switches: Sequence[str], extra_paths: Sequence[str] = (),
                    timeout_s: float = RECORD_TIMEOUT_S, isolation: str = "auto") -> None:
    """Record again from the fixture's base and refuse a fixture that is not main's output (needs main's objects)."""
    cap, doc = _load_doc(fixture, scenario=scenario, expected_base=None)
    repo_p = Path(repo).resolve()
    tree_id = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{doc['base']}:{service_dir}").decode().strip()
    if tree_id != doc["tree"]:
        raise ParityFixtureError("the fixture's tree is not the base commit's tree for this service")
    with tempfile.TemporaryDirectory(prefix="zbm-parity-verify-") as tmp:
        fresh_path = Path(tmp) / "fresh.json"
        record_baseline(repo=repo_p, ref=doc["base"], service_dir=service_dir, scenario=scenario,
                        scenario_dirs=scenario_dirs, out=fresh_path, switches=switches, extra_paths=extra_paths,
                        timeout_s=timeout_s, isolation=isolation)
        fresh, fresh_doc = _load_doc(fresh_path, scenario=scenario, expected_base=doc["base"])
    if fresh_doc["scenario_sha256"] != doc["scenario_sha256"]:
        raise ParityFixtureError("the scenario source changed since the fixture was recorded; record it again")
    try:
        compare(fresh, cap, label="fixture vs a fresh recording from main")
    except ParityMismatch as e:
        raise ParityFixtureError(f"the fixture is not main's output: {e}") from None


# ---- the child (runs inside the isolation) ------------------------------------------------------------------------

_PROCESS_EVENTS: Final = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
                                    "os.fork", "os.forkpty", "pty.spawn", "os.startfile"})
_CTYPES_EVENTS: Final = frozenset({"ctypes.dlopen", "ctypes.dlsym", "ctypes.dlsym/handle", "ctypes.call_function"})
# event -> ((path index, dir_fd index or None), ...): where its paths are, and what a relative one is relative to
_PATH_WRITE_EVENTS: Final = MappingProxyType({
    "os.mkdir": ((0, 2),), "os.rename": ((0, 2), (1, 3)), "os.remove": ((0, 1),), "os.rmdir": ((0, 1),),
    "os.link": ((0, 2), (1, 3)), "os.symlink": ((1, 2),), "os.chmod": ((0, 2),), "os.chown": ((0, 3),),
    "os.truncate": ((0, None),), "os.utime": ((0, 3),), "os.chflags": ((0, None),), "os.lchflags": ((0, None),),
    "os.lchmod": ((0, None),), "os.setxattr": ((0, None),), "os.removexattr": ((0, None),)})
# os.mkfifo and os.mknod raise no audit event in CPython (3.12, 3.13): the hook cannot see them; Landlock refuses them
# (make_fifo / make_reg / make_char ... rights are handled and granted only under the write dirs).
_PATH_READ_EVENTS: Final = frozenset({"os.listdir", "os.scandir", "os.getxattr", "os.listxattr"})
_WRITE_FLAGS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _under(path: str, roots: Iterable[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _real(target: str | bytes | os.PathLike[Any], dir_fd: object = None) -> str:
    raw = os.fsdecode(target)
    if not os.path.isabs(raw):
        base = os.getcwd()
        if type(dir_fd) is int and dir_fd >= 0:
            try:
                base = os.readlink(f"/proc/self/fd/{dir_fd}")
            except OSError:
                pass
        raw = os.path.join(base, raw)
    return os.path.realpath(raw)


def _refuse_spawn(violations: list[str]) -> None:
    """``_posixsubprocess.fork_exec`` raises no audit event: replace it (and subprocess's own reference)."""
    def refused(*_a: object, **_k: object) -> NoReturn:
        violations.append("start a process (_posixsubprocess.fork_exec)")
        raise PermissionError("zbm_guards record: starting a process is refused")
    for name in ("_posixsubprocess", "subprocess"):
        mod = sys.modules.get(name)
        for attr in ("fork_exec", "_fork_exec"):
            if mod is not None and hasattr(mod, attr):
                setattr(mod, attr, refused)


def _install_sandbox(cfg: Mapping[str, Any], violations: list[str]) -> None:
    """Secondary check (the kernel layer is the primary one): reads under ``cfg["read"]``; writes under
    ``cfg["write"]`` and /dev/null; no ctypes, no processes. Every refusal is kept and refuses the recording."""
    write = [os.path.realpath(p) for p in cfg["write"]]
    readable = [os.path.realpath(p) for p in cfg["read"]] + write

    def refuse(what: str) -> NoReturn:
        violations.append(what)
        raise PermissionError(f"zbm_guards record: refused: {what}")

    def write_paths(event: str, args: tuple[Any, ...]) -> list[str]:
        out = []
        for pi, fi in _PATH_WRITE_EVENTS[event]:
            a = args[pi] if pi < len(args) else None
            if isinstance(a, (str, bytes, os.PathLike)):
                out.append(_real(a, args[fi] if fi is not None and fi < len(args) else None))
        return out

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event in _PROCESS_EVENTS:
            refuse(f"start a process ({event})")
        if event in _CTYPES_EVENTS:
            refuse(f"use ctypes ({event})")
        if event in _PATH_WRITE_EVENTS:
            for p in write_paths(event, args):
                if not _under(p, write):
                    refuse(f"write outside its temp dir ({p})")
        elif event in _PATH_READ_EVENTS:
            if args and isinstance(args[0], (str, bytes, os.PathLike)):
                p = _real(args[0])
                if not _under(p, readable):
                    refuse(p)
        elif event == "open":
            target, _mode, flags = args
            if not isinstance(target, (str, bytes, os.PathLike)):
                return                                   # an already-open file descriptor
            path = _real(target)
            if flags & _WRITE_FLAGS:
                if not (path == "/dev/null" or _under(path, write)):
                    refuse(f"write outside its temp dir ({path})")
            elif not _under(path, readable):
                refuse(path)
    sys.addaudithook(hook)


def _inside(path: str, allowed: Sequence[str], install: Sequence[str]) -> bool:
    """``path`` resolves under ``allowed``, or lies (unresolved) in the Python installation, whose own symlinks are
    trusted (Debian links ``sitecustomize.py`` to /etc)."""
    return _under(os.path.realpath(path), allowed) or _under(os.path.abspath(path), install)


def _check_imports(allowed: Sequence[str], install: Sequence[str], violations: list[str]) -> None:
    """Every sys.path entry and every imported module's file must resolve under ``allowed`` (or the installation)."""
    for entry in sys.path:
        if entry and not _inside(entry, allowed, install):
            violations.append(f"sys.path entry {entry}")
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if isinstance(f, str) and not _inside(f, allowed, install):
            violations.append(f"module file {f}")


def _violation(violations: list[str]) -> ParityFixtureError:
    what = violations[0]
    if what.startswith(("start a process", "use ctypes")):
        return ParityFixtureError(f"the recording run tried to {what}")
    if what.startswith("write outside"):
        return ParityFixtureError(f"the recording run tried to read outside main's archived tree or {what}")
    return ParityFixtureError(f"the recording run tried to read outside main's archived tree ({what})")


def _child_main(cfg: dict[str, Any]) -> int:
    violations: list[str] = []
    try:
        allowed = [os.path.realpath(p) for p in cfg["imports"]]
        install = [p for p in allowed if p != os.path.realpath(cfg["root"])]
        sys.path[:] = [p for p in sys.path if p and _inside(p, allowed, install)]
        if cfg["hide"]:
            _hide(cfg["hide"])
        if cfg["landlock"]:
            try:
                _landlock(cfg["read"], [*cfg["write"], "/dev/null"])
            except OSError as e:
                raise ParityFixtureError(f"the kernel isolation could not be applied: {e}") from None
        if cfg["hook"]:
            _refuse_spawn(violations)
            _install_sandbox(cfg, violations)
        check = cfg["imports_check"]
        mod_name, _, qual = cfg["scenario"].partition(":")
        try:
            target: object = importlib.import_module(mod_name)
            for part in qual.split("."):
                target = getattr(target, part)
        except Exception as e:
            if violations:                   # a refused open while importing (at import time)
                raise _violation(violations) from None
            if isinstance(e, (ImportError, AttributeError)):
                raise ParityFixtureError(f"scenario {cfg['scenario']!r} not found: {type(e).__name__}") from None
            raise
        if not callable(target):
            raise ParityFixtureError(f"scenario {cfg['scenario']!r} is not callable")
        scenario: Scenario = target      # type: ignore[assignment]
        if check:
            _check_imports(allowed, install, violations)
        if violations:
            raise _violation(violations)
        try:
            cap = run_scenario(scenario, {})
            _deterministic(cap, scenario, {})
        except Exception:
            if violations:
                raise _violation(violations) from None
            raise
        if check:
            _check_imports(allowed, install, violations)
        if violations:                   # refused opens the scenario caught still refuse the recording
            raise _violation(violations)
        _write_baseline(cfg["out"], cap, base=cfg["base"], tree=cfg["tree"], scenario=cfg["scenario"],
                        scenario_sha256=scenario_source_sha256(scenario))
    except ParityFixtureError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m zbm_guards.parity", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="record a main baseline for a scenario")
    ver = sub.add_parser("verify", help="record again from the fixture's base and compare")
    for p in (rec, ver):
        p.add_argument("--repo", required=True)
        p.add_argument("--service-dir", required=True)
        p.add_argument("--scenario", required=True)
        p.add_argument("--scenario-dir", action="append", required=True)
        p.add_argument("--switch", action="append", required=True)
        p.add_argument("--extra-path", action="append", default=[])
        p.add_argument("--isolation", choices=ISOLATIONS, default="auto")
    rec.add_argument("--ref", default=MAIN_BASE)
    rec.add_argument("--out", required=True)
    ver.add_argument("--fixture", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "record":
            sha = record_baseline(repo=a.repo, ref=a.ref, service_dir=a.service_dir, scenario=a.scenario,
                                  scenario_dirs=a.scenario_dir, out=a.out, switches=a.switch,
                                  extra_paths=a.extra_path, isolation=a.isolation)
            print(f"recorded {a.out} from {sha}")
        else:
            verify_baseline(a.fixture, repo=a.repo, service_dir=a.service_dir, scenario=a.scenario,
                            scenario_dirs=a.scenario_dir, switches=a.switch, extra_paths=a.extra_path,
                            isolation=a.isolation)
            print(f"verified {a.fixture}: it is the base commit's output")
    except ParityFixtureError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
