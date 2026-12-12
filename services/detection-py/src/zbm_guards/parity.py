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

``record`` (p41, p50, p42; round 3 redesign approved Dec 11 2026; round 4 trust boundary, red team on 2348e293):
main's baseline is recorded in a child process that cannot reach the branch tree, and the parent trusts nothing the
child leaves behind.
- The child runs on copies in a fresh temp dir outside the repo (a temp dir inside the branch tree is refused):
  ``git archive`` of main's commit, a copy of this package and of each scenario dir. Its cwd is main's archived
  service dir; it runs ``python -I -B`` in its own session, stdin ``/dev/null``, with every ``PYTHON*`` and
  ``LD_*`` variable removed and the switches unset. When it ends, its whole process group is killed.
- Kernel layer 1, Landlock (required by default), applied before the scenario is imported, for the child and
  anything it starts. It handles every right the running ABI offers (``_ll_rights``; source: the kernel's
  ``include/uapi/linux/landlock.h`` and ``security/landlock/limits.h`` at v7.0, ABI 8): filesystem rights (ABI 1-5);
  TCP bind and connect (ABI 4) with no port allowed; scopes (ABI 6): no connecting to an abstract unix socket made
  outside the sandbox and no signal to a process outside it. ABI 7 and 8 add no access right (7: audit logging
  flags; 8: ``LANDLOCK_RESTRICT_SELF_TSYNC``, which is passed from ABI 8 so every thread gets the domain). The child
  may read only the temp root, the Python installation, its own ``/proc/self`` entry, the device nodes ``/dev/null``,
  ``/dev/zero``, ``/dev/full``, ``/dev/random``, ``/dev/urandom`` and system dirs (/sys, /etc, /lib, /usr/lib and
  locale/zoneinfo data); never another process's /proc entry (so not the parent's environ, cwd or memory) and never
  a world-writable dir (/tmp, /dev/shm). It may write only its own temp and output dirs and execute nothing. Below
  ABI 6 (no scopes) ``record`` refuses unless ``allow_old_landlock=True``, and the record says so.
- Kernel layer 2, a seccomp filter (``_seccomp_deny_sockets``, x86_64 and aarch64; anything else refuses): socket(2)
  and io_uring_setup(2) fail with EACCES, and so does every syscall of a foreign ABI (x32, i386). This closes the
  sockets Landlock cannot express (UDP, pathname unix sockets, raw and netlink sockets); socketpair(2), which only
  joins two ends inside the child, stays allowed (asyncio uses it).
- There is no mount namespace layer (removed in round 4): the CI runners cannot make one, so it was never exercised
  where the gate runs, and Landlock alone denied every route the red team tried (rt-mutagen :817, :536).
- The parent treats every child output as hostile. It reads the child's result through ONE file descriptor opened
  with O_NOFOLLOW | O_NOCTTY | O_NONBLOCK in the output dir it made (a symlink, FIFO, device, directory, second hard
  link, other device or oversize file refuses), parses and validates it, and writes the fixture itself; base, tree
  and scenario come from the parent. The isolation the child really applied is the first line it writes to stdout,
  before the scenario is imported. The copies' digest and the strace log are read the same way (no link followed,
  no FIFO opened).
- Checks: before the scenario runs, sys.path is cut to entries inside the temp root or the Python installation, and
  every imported module's file must lie there (checked again after import and after the run); the audit hook
  refuses, as a secondary check, reads outside the readable dirs, writes outside the temp/output dirs, ctypes and
  process starts (``_posixsubprocess.fork_exec``, which raises no audit event, is replaced); any refusal, even one
  the scenario caught, refuses the recording. The hook's helpers are closures bound when it is installed, so a
  scenario that rebinds ``zbm_guards.parity._under`` / ``_real`` or ``os.path.realpath`` does not change it. After
  the run the copies' sha256 must be unchanged. The hook cannot see what CPython raises no audit event for
  (os.mkfifo, os.mknod, raw syscalls through an already-loaded library); that is the kernel layers' job.
- Every baseline states its isolation (``isolation``: mode, layers, Landlock ABI and the rights handed to the kernel,
  restrict flags, seccomp, whether an old ABI was allowed). ``"landlock"`` mode means both kernel layers ran;
  anything less is ``"audit"``. ``assert_switch_off_parity`` and ``verify_baseline`` refuse an audit-mode baseline
  (and ``verify`` refuses to re-record in audit mode) unless ``allow_audit=True``, and always report the mode. The
  label is written by ``record``; a hand-written fixture can claim anything, which is what ``verify`` is for.
- What it does NOT guarantee: the Python installation itself is trusted and readable (a venv inside the repo is
  readable, though nothing else of the repo is; on CI runners the installation is writable by the runner user);
  files writable only by root or the installation's owner are trusted. A kernel without Landlock gets no kernel
  layer: ``record`` refuses unless ``isolation="audit"`` is named, which runs the audit hook, the sha256 check and,
  where strace is installed, an ``strace -f`` log scanned for branch paths and process starts. That mode detects; it
  does not prevent: a determined scenario gets past an audit hook (it can reach the hook's state through ``gc``).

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
import signal
import stat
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
           "landlock_abi", "load_baseline", "record_baseline", "run_scenario", "scenario_name",
           "scenario_source_sha256", "verify_baseline"]

MAIN_BASE: Final = "87e98a58580932eef882660318f4117dfe7c4569"
# git rev-parse MAIN_BASE:services/detection-py
MAIN_SERVICE_TREE: Final = "afeab42adc673960216ff71f250656901780c73a"
CHANNELS: Final = ("status", "snapshot", "report_json", "report_md", "ledger_events", "request_bodies")
FORMAT: Final = "zbm-parity/2"                   # since round 4 every baseline also carries "isolation"
_CHILD_FORMAT: Final = "zbm-parity-child/1"      # what the child hands the parent (never written as a fixture)
MAX_CHILD_OUTPUT: Final = 256 * 1024 * 1024      # bytes the parent reads back from the child's result
MAX_TRACE: Final = 512 * 1024 * 1024             # bytes of strace log the parent reads (audit mode)
SCOPE_ABI: Final = 6                             # first Landlock ABI that scopes signals and abstract unix sockets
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
                    scenario_sha256: str, isolation: Mapping[str, Any]) -> None:
    """Private: baselines come from ``record``. Kept importable for the module's own tests. ``isolation`` is checked
    by ``_check_isolation`` (``_isolation_record`` builds a consistent one)."""
    if not isinstance(base, str) or not _SHA1.fullmatch(base):
        raise ParityFixtureError("base must be a full lowercase commit sha")
    if not isinstance(tree, str) or not _SHA1.fullmatch(tree):
        raise ParityFixtureError("tree must be a full lowercase git tree id")
    if not isinstance(scenario_sha256, str) or not _SHA256.fullmatch(scenario_sha256):
        raise ParityFixtureError("scenario_sha256 must be a sha256 hex digest")
    if capture.empty():
        raise ParityFixtureError("the scenario captured nothing; a parity check over nothing cannot fail")
    iso = _check_isolation(isolation)
    doc = {"format": FORMAT, "base": base, "tree": tree, "scenario": scenario, "scenario_sha256": scenario_sha256,
           "isolation": iso, "channels": {c: [_item_out(d) for d in capture.channels[c]] for c in CHANNELS}}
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
    if "isolation" not in doc:
        raise ParityFixtureError("the baseline does not state its isolation (recorded before round 4); record it again")
    doc["isolation"] = _check_isolation(doc["isolation"])
    return _channels(doc.get("channels"), "baseline"), doc


def _channels(chans: object, what: str) -> ParityCapture:
    if not isinstance(chans, dict) or set(chans) != set(CHANNELS):
        raise ParityFixtureError(f"{what} channels must be exactly {CHANNELS}")
    out: dict[str, tuple[bytes, ...]] = {}
    for c in CHANNELS:
        if not isinstance(chans[c], list):
            raise ParityFixtureError(f"{what} channel {c!r} is not a list")
        out[c] = tuple(_item_in(it) for it in chans[c])
    cap = ParityCapture(MappingProxyType(out))
    if cap.empty():
        raise ParityFixtureError(f"the {what} captured nothing; a parity check over nothing cannot fail")
    return cap


_ISO_KEYS: Final = frozenset({"mode", "layers", "landlock_abi", "handled_access_fs", "handled_access_net", "scoped",
                              "restrict_flags", "seccomp", "old_landlock_allowed"})


def _isolation_record(mode: str, layers: Iterable[str], landlock_abi: int = 0, seccomp: str | None = None,
                      old_landlock_allowed: bool = False) -> dict[str, Any]:
    """A consistent ``isolation`` record: the rights are the ones ``_landlock`` hands the kernel at that ABI."""
    fs, net, scope = _ll_rights(landlock_abi) if landlock_abi else (0, 0, 0)
    return _check_isolation({"mode": mode, "layers": sorted(set(layers)), "landlock_abi": landlock_abi,
                             "handled_access_fs": fs, "handled_access_net": net, "scoped": scope,
                             "restrict_flags": _ll_restrict_flags(landlock_abi) if landlock_abi else 0,
                             "seccomp": seccomp, "old_landlock_allowed": old_landlock_allowed})


def _check_isolation(iso: object) -> dict[str, Any]:
    """Refuse an isolation record that is malformed or inconsistent: "landlock" mode needs both kernel layers, the
    rights of its ABI, and (below ABI 6) the old-ABI allowance."""
    if not isinstance(iso, Mapping) or set(iso) != _ISO_KEYS:
        raise ParityFixtureError(f"the isolation record must have exactly the keys {sorted(_ISO_KEYS)}")
    d = dict(iso)
    layers = d["layers"]
    if d["mode"] not in ("landlock", "audit") or type(layers) is not list or layers != sorted(set(layers)) or \
            not all(type(x) is str and x in LAYERS for x in layers):
        raise ParityFixtureError("the isolation record has an unknown mode or layers")
    ints = ("landlock_abi", "handled_access_fs", "handled_access_net", "scoped", "restrict_flags")
    if not all(type(d[k]) is int and d[k] >= 0 for k in ints) or d["seccomp"] not in (None, "deny-socket") or \
            type(d["old_landlock_allowed"]) is not bool:
        raise ParityFixtureError("the isolation record has a malformed field")
    abi = d["landlock_abi"]
    rights = (_ll_rights(abi), _ll_restrict_flags(abi)) if abi else ((0, 0, 0), 0)
    if rights != ((d["handled_access_fs"], d["handled_access_net"], d["scoped"]), d["restrict_flags"]):
        raise ParityFixtureError("the isolation record's rights are not the ones its Landlock ABI hands the kernel")
    kernel = abi >= 1 and d["seccomp"] == "deny-socket" and {"landlock", "seccomp"} <= set(layers)
    if (d["mode"] == "landlock") != kernel:
        raise ParityFixtureError("the isolation record's mode does not match its layers")
    if d["mode"] == "landlock" and abi < SCOPE_ABI and not d["old_landlock_allowed"]:
        raise ParityFixtureError(f"the isolation record claims Landlock ABI {abi} (< {SCOPE_ABI}) without allowing it")
    return d


def _refuse_audit(iso: Mapping[str, Any], what: str, allow_audit: bool) -> None:
    if iso["mode"] != "landlock" and not allow_audit:
        raise ParityFixtureError(f"{what} was recorded in {iso['mode']!r} mode (detect-only, not isolated); pass "
                                 "allow_audit=True to accept it")


def _load_checked(path: Path | str, *, scenario: str, expected_base: str, scenario_sha256: str | None,
                  allow_audit: bool) -> tuple[ParityCapture, dict[str, Any]]:
    cap, doc = _load_doc(path, scenario=scenario, expected_base=expected_base)
    if scenario_sha256 is not None and doc["scenario_sha256"] != scenario_sha256:
        raise ParityFixtureError("the scenario source changed since the baseline was recorded; record it again")
    _refuse_audit(doc["isolation"], "the baseline", allow_audit)
    return cap, doc["isolation"]


def load_baseline(path: Path | str, *, scenario: str, expected_base: str = MAIN_BASE,
                  scenario_sha256: str | None = None, allow_audit: bool = False) -> ParityCapture:
    """The baseline's capture; an audit-mode baseline is refused unless ``allow_audit=True``."""
    return _load_checked(path, scenario=scenario, expected_base=expected_base, scenario_sha256=scenario_sha256,
                         allow_audit=allow_audit)[0]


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
                             base_env: Mapping[str, str] | None = None, expected_base: str = MAIN_BASE,
                             allow_audit: bool = False) -> dict[str, Any]:
    """Run ``scenario`` once per off form and assert every channel equals the main baseline in ``fixture``.

    The first off form runs twice; differing runs raise ``ParityFixtureError`` (not deterministic). ``base_env``
    (default empty, not ``os.environ``) is copied per run; the caller's mapping is never changed. A baseline whose
    scenario source differs from the scenario's current source is refused, and so is an audit-mode baseline unless
    ``allow_audit=True``. Returns the baseline's ``isolation`` record (its mode is always reported).
    """
    names = _check_switches(switches)
    runs = _off_envs(base_env or {}, names, off_forms)
    baseline, iso = _load_checked(fixture, scenario=scenario_name(scenario), expected_base=expected_base,
                                  scenario_sha256=scenario_source_sha256(scenario), allow_audit=allow_audit)
    for n, (label, env) in enumerate(runs):
        cap = run_scenario(scenario, env)
        if n == 0:
            _deterministic(cap, scenario, env)
        compare(baseline, cap, label=label)
    return iso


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
# The layers each mode turns on. ``_layers=`` (tests only) runs a subset, so each layer is shown to work alone; it may
# also name a fault (``FAULTS``) that makes that kernel layer's apply fail inside the child.
LAYERS: Final = frozenset({"landlock", "seccomp", "hook", "imports", "digest", "strace"})
FAULTS: Final = frozenset({"fault:landlock", "fault:seccomp"})
_MODE_LAYERS: Final = MappingProxyType({"auto": frozenset({"landlock", "seccomp", "hook", "imports", "digest"}),
                                        "landlock": frozenset({"landlock", "seccomp", "hook", "imports", "digest"}),
                                        "audit": frozenset({"hook", "imports", "digest", "strace"})})
_SYSTEM_READ: Final = ("/proc/self", "/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom", "/sys",
                       "/etc", "/usr/share/zoneinfo", "/usr/lib/locale", "/usr/share/locale", "/lib", "/lib64",
                       "/usr/lib", "/usr/lib64")
_STRIPPED_ENV: Final = ("PYTHON", "LD_")
_ISO_LINE: Final = "ZBM-PARITY-ISOLATION "

# Landlock (Linux >= 5.13): same syscall numbers on every architecture. Rights, by the ABI that added them
# (include/uapi/linux/landlock.h, security/landlock/limits.h, kernel v7.0 = ABI 8):
#   fs: ABI 1 bits 0-12 (execute .. make_sym), ABI 2 bit 13 refer, ABI 3 bit 14 truncate, ABI 5 bit 15 ioctl_dev
#   net: ABI 4 bind_tcp (bit 0), connect_tcp (bit 1)      scope: ABI 6 abstract_unix_socket (bit 0), signal (bit 1)
#   restrict_self flags: ABI 7 log_* (not used: logging only), ABI 8 tsync (bit 3)
_LL_CREATE, _LL_ADD, _LL_RESTRICT = 444, 445, 446
_LL_EXECUTE, _LL_WRITE_FILE, _LL_READ_FILE, _LL_READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_LL_TRUNCATE, _LL_IOCTL_DEV = 1 << 14, 1 << 15
_LL_NET_ALL: Final = 0b11
_LL_SCOPE_ALL: Final = 0b11
_LL_TSYNC: Final = 1 << 3


def _libc() -> Any:
    import ctypes
    lib = ctypes.CDLL(None, use_errno=True)
    lib.syscall.restype = ctypes.c_long
    return lib


def landlock_abi() -> int:
    """The kernel's Landlock ABI version (LANDLOCK_CREATE_RULESET_VERSION); 0 where Landlock is missing or disabled
    (or not Linux)."""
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


def _ll_rights(abi: int) -> tuple[int, int, int]:
    """(handled_access_fs, handled_access_net, scoped) for ``abi``: every right that ABI offers."""
    return _ll_handled(abi), _LL_NET_ALL if abi >= 4 else 0, _LL_SCOPE_ALL if abi >= SCOPE_ABI else 0


def _ll_restrict_flags(abi: int) -> int:
    return _LL_TSYNC if abi >= 8 else 0


def _landlock(read: Sequence[str], write: Sequence[str], *, max_abi: int | None = None) -> dict[str, int]:
    """Child only: from here on this process (and anything it starts) may read only under ``read`` and ``write``,
    write only under ``write``, execute nothing, bind or connect no TCP port, connect to no abstract unix socket and
    signal no process outside the sandbox (as far as the ABI offers). ``max_abi`` (tests) uses an older ABI.
    Returns the ABI and rights handed to the kernel. Raises ``OSError`` if the kernel refuses."""
    import ctypes

    class _PathBeneath(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]

    abi = landlock_abi()
    if abi < 1:
        raise OSError("Landlock is not available")
    if max_abi is not None:
        abi = min(abi, max_abi)
    libc = _libc()
    fs, net, scope = _ll_rights(abi)
    file_bits = _LL_EXECUTE | _LL_WRITE_FILE | _LL_READ_FILE | _LL_TRUNCATE | _LL_IOCTL_DEV
    fields = (fs, net, scope)[:3 if abi >= SCOPE_ABI else 2 if abi >= 4 else 1]
    attr = (ctypes.c_uint64 * len(fields))(*fields)       # struct landlock_ruleset_attr, as long as the ABI knows
    rs = libc.syscall(_LL_CREATE, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if rs < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset failed")
    flags = _ll_restrict_flags(abi)
    try:
        rules = [(p, _LL_READ_FILE | _LL_READ_DIR) for p in read] + [(p, fs & ~_LL_EXECUTE) for p in write]
        for path, access in rules:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue                         # a listed dir this machine does not have
            try:
                if not os.path.isdir(path):
                    access &= file_bits
                rule = _PathBeneath(access & fs, fd)
                if libc.syscall(_LL_ADD, rs, 1, ctypes.byref(rule), 0) < 0:
                    raise OSError(ctypes.get_errno(), f"landlock_add_rule failed for {path}")
            finally:
                os.close(fd)
        if libc.prctl(38, 1, 0, 0, 0) != 0:      # PR_SET_NO_NEW_PRIVS
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
        if libc.syscall(_LL_RESTRICT, rs, flags) < 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self failed")
    finally:
        os.close(rs)
    return {"landlock_abi": abi, "handled_access_fs": fs, "handled_access_net": net, "scoped": scope,
            "restrict_flags": flags}


# seccomp: (AUDIT_ARCH, socket nr, io_uring_setup nr) per machine (asm/unistd*.h; audit.h AUDIT_ARCH_*)
_SECCOMP_ARCH: Final = MappingProxyType({"x86_64": (0xC000003E, 41, 425), "aarch64": (0xC00000B7, 198, 425)})
_EACCES: Final = 13


def _seccomp_program(machine: str) -> list[tuple[int, int, int, int]]:
    """Classic BPF over struct seccomp_data (nr at offset 0, arch at 4): a foreign arch, an x32 syscall, socket(2)
    and io_uring_setup(2) get EACCES; everything else is allowed (Landlock does the rest)."""
    if machine not in _SECCOMP_ARCH:
        raise OSError(f"no socket filter for machine {machine!r}")
    arch, nr_socket, nr_uring = _SECCOMP_ARCH[machine]
    ld, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06                  # BPF_LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K
    allow, deny = 0x7FFF0000, 0x00050000 | _EACCES             # SECCOMP_RET_ALLOW, SECCOMP_RET_ERRNO | EACCES
    return [(ld, 0, 0, 4), (jeq, 0, 5, arch), (ld, 0, 0, 0), (jge, 3, 0, 0x40000000), (jeq, 2, 0, nr_socket),
            (jeq, 1, 0, nr_uring), (ret, 0, 0, allow), (ret, 0, 0, deny)]


def _seccomp_deny_sockets() -> str:
    """Child only: install the filter (needs no_new_privs, set here). Raises ``OSError`` if it cannot."""
    import ctypes
    import platform

    class _Filter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32)]

    class _Prog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_Filter))]

    prog = _seccomp_program(platform.machine())
    arr = (_Filter * len(prog))(*[_Filter(*i) for i in prog])
    fprog = _Prog(len(prog), ctypes.cast(arr, ctypes.POINTER(_Filter)))
    libc = _libc()
    ul = ctypes.c_ulong
    if libc.prctl(ctypes.c_int(38), ul(1), ul(0), ul(0), ul(0)) != 0:                 # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
    if libc.prctl(ctypes.c_int(22), ul(2), ul(ctypes.addressof(fprog)), ul(0), ul(0)) != 0:   # SECCOMP_MODE_FILTER
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_SECCOMP) failed")
    return "deny-socket"


# ---- reading what the child left behind (the parent trusts none of it) ----------------------------------------------

def _read_fd(fd: int, limit: int, what: str) -> bytes:
    chunks, n = [], 0
    while True:
        b = os.read(fd, min(1 << 20, limit + 1 - n))
        if not b:
            return b"".join(chunks)
        n += len(b)
        chunks.append(b)
        if n > limit:
            raise ParityFixtureError(f"the recording child's output {what} is larger than {limit} bytes")


def _read_child_file(directory: str, name: str, limit: int) -> bytes:
    """Read ``directory/name`` through one fd: no symlink followed (the dir or the file), no FIFO or device opened,
    a regular file on the dir's device with one link and at most ``limit`` bytes; anything else is refused."""
    if not name or "/" in name or name in (".", ".."):
        raise ParityFixtureError(f"the recording child's output name {name!r} is not a plain name")
    try:
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise ParityFixtureError(f"the recording child's output dir is not a plain directory ({e.strerror})") from None
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
        except OSError as e:
            raise ParityFixtureError(f"the recording child's output {name} cannot be opened safely "
                                     f"({e.strerror})") from None
        try:
            st, dst = os.fstat(fd), os.fstat(dfd)
            if not stat.S_ISREG(st.st_mode):
                raise ParityFixtureError(f"the recording child's output {name} is not a regular file")
            if st.st_dev != dst.st_dev or st.st_nlink != 1:
                raise ParityFixtureError(f"the recording child's output {name} is linked from elsewhere")
            if st.st_size > limit:
                raise ParityFixtureError(f"the recording child's output {name} is larger than {limit} bytes")
            return _read_fd(fd, limit, name)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def _child_result(raw: bytes) -> tuple[ParityCapture, str]:
    """Parse and validate the child's result: exactly {format, channels, scenario_sha256}."""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ParityFixtureError("the recording child's output is not JSON") from None
    if not isinstance(doc, dict) or set(doc) != {"format", "channels", "scenario_sha256"} or \
            doc["format"] != _CHILD_FORMAT:
        raise ParityFixtureError(f"the recording child's output is not a {_CHILD_FORMAT} record")
    if not isinstance(doc["scenario_sha256"], str) or not _SHA256.fullmatch(doc["scenario_sha256"]):
        raise ParityFixtureError("the recording child's scenario_sha256 is not a sha256")
    return _channels(doc["channels"], "recording child's output"), doc["scenario_sha256"]


def _child_isolation(stdout: str) -> dict[str, Any]:
    """The isolation the child applied: the first line it wrote, before the scenario was imported."""
    line = stdout.split("\n", 1)[0]
    if not line.startswith(_ISO_LINE):
        raise ParityFixtureError("the recording child did not report its isolation")
    try:
        got = json.loads(line[len(_ISO_LINE):])
    except ValueError:
        raise ParityFixtureError("the recording child's isolation report is not JSON") from None
    if not isinstance(got, dict) or set(got) != {"landlock", "seccomp"}:
        raise ParityFixtureError("the recording child's isolation report is malformed")
    return got


def _tree_digest(path: str) -> str:
    """sha256 over every entry under ``path``: its relative path, its kind and (files) its bytes or (symlinks) its
    target text. Nothing is followed and no FIFO or device is opened (the child may have left them)."""
    h = hashlib.sha256()

    def walk(d: str, rel: bytes) -> None:
        with os.scandir(d) as it:
            entries = sorted(it, key=lambda e: e.name)
        for e in entries:
            r = rel + b"/" + os.fsencode(e.name) if rel else os.fsencode(e.name)
            st = e.stat(follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                kind, data = b"d", b""
            elif stat.S_ISLNK(st.st_mode):
                kind, data = b"l", os.fsencode(os.readlink(e.path))
            elif stat.S_ISREG(st.st_mode):
                fd = os.open(e.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                try:
                    kind, data = b"f", _read_fd(fd, 1 << 62, "copy")
                finally:
                    os.close(fd)
            else:
                kind, data = b"o", str(stat.S_IFMT(st.st_mode)).encode()
            h.update(kind + len(r).to_bytes(8, "big") + r + len(data).to_bytes(8, "big") + data)
            if kind == b"d":
                walk(e.path, r)
    walk(path, b"")
    return h.hexdigest()


def _prefixes() -> list[str]:
    return sorted({os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)})


def _strace_findings(log: Path, hidden: Sequence[str], write: Sequence[str]) -> list[str]:
    """Audit mode: paths under the branch tree, and any process started, in an ``strace -f`` log (read like any other
    child output: no link followed)."""
    text = _read_child_file(str(log.parent), log.name, MAX_TRACE).decode("utf-8", errors="replace")
    found = []
    execs = 0
    for line in text.splitlines():
        if "execve(" in line and "= -1" not in line:
            execs += 1
            if execs > 1:
                found.append("start a process (strace: execve)")
        for path in re.findall(r'"(/[^"]*)"', line):
            if _under(os.path.normpath(path), hidden) and not _under(os.path.normpath(path), write):
                found.append(f"{path} (strace)")
    return found


def _kill_group(proc: subprocess.Popen[str]) -> None:
    """The child ran in its own session: kill whatever of it is left (a forked helper must not outlive it)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def record_baseline(*, repo: Path | str, ref: str, service_dir: str, scenario: str, scenario_dirs: Iterable[Path | str],
                    out: Path | str, switches: Sequence[str], extra_paths: Sequence[str] = (),
                    timeout_s: float = RECORD_TIMEOUT_S, isolation: str = "auto", allow_old_landlock: bool = False,
                    _layers: Iterable[str] | None = None, _max_abi: int | None = None) -> str:
    """Run ``scenario`` on ``ref``'s tree of ``service_dir`` (switches absent) in an isolated child; write ``out``.

    Returns the full sha of ``ref``. ``isolation``: ``"auto"`` (default) and ``"landlock"`` (the same since round 4:
    Landlock with every right the ABI offers, plus the seccomp socket filter) or ``"audit"`` (no kernel layer: the
    audit hook, an ``strace`` check where strace exists, and the copies' sha256; detect-only, by name only).
    ``allow_old_landlock=True`` records on a Landlock ABI below 6 (no signal / abstract-socket scope); the record says
    so. Refused: no kernel layer outside audit mode; a temp dir inside the branch tree; a branch tree under a dir the
    child may read; a recording that tried to read outside the copies and the Python installation, to write outside
    its temp dir, to use ctypes or to start a process; one that changed the copies; a child output that is not one
    plain, valid file; a non-deterministic scenario. The fixture states the isolation the child really applied.
    """
    names = _check_switches(switches)
    if type(isolation) is not str or isolation not in ISOLATIONS:
        raise ParityFixtureError(f"isolation must be one of {ISOLATIONS}")
    if type(allow_old_landlock) is not bool:
        raise ParityFixtureError("allow_old_landlock must be a bool")
    if scenario.count(":") != 1:
        raise ParityFixtureError("scenario must be 'module:qualname'")
    asked = _MODE_LAYERS[isolation] if _layers is None else frozenset(_layers)
    if not asked <= LAYERS | FAULTS:
        raise ParityFixtureError(f"unknown isolation layers {sorted(asked - LAYERS - FAULTS)}")
    layers, faults = asked & LAYERS, asked & FAULTS
    if "landlock" in layers:
        abi = landlock_abi() if _max_abi is None else min(landlock_abi(), _max_abi)
        if abi < 1:
            raise ParityFixtureError("no kernel isolation (Landlock) on this platform: the branch tree would stay "
                                     "reachable from the recording; isolation='audit' is the weak mode, by name only")
        if abi < SCOPE_ABI and not allow_old_landlock:
            raise ParityFixtureError(f"Landlock ABI {abi} cannot scope signals and abstract unix sockets (needs "
                                     f"{SCOPE_ABI}); pass allow_old_landlock=True to record anyway (the record "
                                     "says so)")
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
        cfg = {"path": [str(tree / service_dir / "src"), str(guards), *scen_copies], "scenario": scenario,
               "out": str(outd / "baseline.json"), "root": root,
               "read": [root, *readable], "write": [str(ctmp), str(outd)], "imports": [root, *_prefixes()],
               "landlock": "landlock" in layers, "seccomp": "seccomp" in layers, "hook": "hook" in layers,
               "imports_check": "imports" in layers, "max_abi": _max_abi, "faults": sorted(faults)}
        env = {k: v for k, v in os.environ.items() if k not in names and not k.startswith(_STRIPPED_ENV)}
        env.update(TMPDIR=str(ctmp), TMP=str(ctmp), TEMP=str(ctmp))
        argv = [sys.executable, "-I", "-B", str(boot), json.dumps(cfg)]
        trace = rootp / "strace.log"
        traced = "strace" in layers and shutil.which("strace") is not None
        if traced:
            argv = ["strace", "-f", "-qq", "-e", "trace=%file,%process", "-o", str(trace), *argv]
        proc = subprocess.Popen(argv, cwd=tree / service_dir, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise ParityFixtureError(f"the recording run did not finish within {timeout_s:g}s") from None
        finally:
            _kill_group(proc)
        if proc.returncode != 0:
            raise ParityFixtureError(f"the recording run failed (exit {proc.returncode}): {stderr.strip()[-1500:]}")
        applied = _child_isolation(stdout)
        ll = applied["landlock"]
        if ("landlock" in layers) != isinstance(ll, dict) or \
                applied["seccomp"] != ("deny-socket" if "seccomp" in layers else None):
            raise ParityFixtureError("the recording child did not apply the isolation it was asked for")
        after = [_tree_digest(c) if os.path.isdir(c) else hashlib.sha256(Path(c).read_bytes()).hexdigest()
                 for c in copies]
        if "digest" in layers and after != before:
            raise ParityFixtureError("the recording run changed main's archived tree or the copies")
        if traced:
            found = _strace_findings(trace, hidden, cfg["write"])
            if found:
                raise ParityFixtureError(f"the recording run tried to read outside main's archived tree ({found[0]})")
        cap, scen_sha = _child_result(_read_child_file(str(outd), "baseline.json", MAX_CHILD_OUTPUT))
        abi = ll["landlock_abi"] if isinstance(ll, dict) else 0
        iso = _isolation_record("landlock" if {"landlock", "seccomp"} <= layers else "audit", layers, abi,
                                applied["seccomp"], old_landlock_allowed=0 < abi < SCOPE_ABI)
        if isinstance(ll, dict) and any(ll.get(k) != iso[k] for k in ("handled_access_fs", "handled_access_net",
                                                                       "scoped", "restrict_flags")):
            raise ParityFixtureError("the recording child's Landlock rights are not the ones its ABI offers")
        _write_baseline(out, cap, base=sha, tree=tree_id, scenario=scenario, scenario_sha256=scen_sha, isolation=iso)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return sha


def verify_baseline(fixture: Path | str, *, repo: Path | str, service_dir: str, scenario: str,
                    scenario_dirs: Iterable[Path | str], switches: Sequence[str], extra_paths: Sequence[str] = (),
                    timeout_s: float = RECORD_TIMEOUT_S, isolation: str = "auto", allow_audit: bool = False,
                    allow_old_landlock: bool = False) -> dict[str, Any]:
    """Record again from the fixture's base and refuse a fixture that is not main's output (needs main's objects).

    Refuses an audit-mode fixture, and re-recording in audit mode, unless ``allow_audit=True``. Returns
    ``{"fixture": <its isolation>, "fresh": <the new recording's isolation>}``.
    """
    cap, doc = _load_doc(fixture, scenario=scenario, expected_base=None)
    _refuse_audit(doc["isolation"], "the fixture", allow_audit)
    if isolation == "audit" and not allow_audit:
        raise ParityFixtureError("a fresh recording in 'audit' mode (detect-only) cannot vouch for a fixture; pass "
                                 "allow_audit=True to accept it")
    repo_p = Path(repo).resolve()
    tree_id = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{doc['base']}:{service_dir}").decode().strip()
    if tree_id != doc["tree"]:
        raise ParityFixtureError("the fixture's tree is not the base commit's tree for this service")
    with tempfile.TemporaryDirectory(prefix="zbm-parity-verify-") as tmp:
        fresh_path = Path(tmp) / "fresh.json"
        record_baseline(repo=repo_p, ref=doc["base"], service_dir=service_dir, scenario=scenario,
                        scenario_dirs=scenario_dirs, out=fresh_path, switches=switches, extra_paths=extra_paths,
                        timeout_s=timeout_s, isolation=isolation, allow_old_landlock=allow_old_landlock)
        fresh, fresh_doc = _load_doc(fresh_path, scenario=scenario, expected_base=doc["base"])
    _refuse_audit(fresh_doc["isolation"], "the fresh recording", allow_audit)
    if fresh_doc["scenario_sha256"] != doc["scenario_sha256"]:
        raise ParityFixtureError("the scenario source changed since the fixture was recorded; record it again")
    try:
        compare(fresh, cap, label="fixture vs a fresh recording from main")
    except ParityMismatch as e:
        raise ParityFixtureError(f"the fixture is not main's output: {e}") from None
    return {"fixture": doc["isolation"], "fresh": fresh_doc["isolation"]}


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


def _resolver() -> tuple[Callable[[str, Iterable[str]], bool], Callable[..., str]]:
    """``under`` and ``real`` as closures over the functions they use, bound now: rebinding the module's ``_under`` /
    ``_real`` or ``os.path.realpath`` afterwards does not change them."""
    realpath, getcwd, readlink, fsdecode = os.path.realpath, os.getcwd, os.readlink, os.fsdecode
    isabs, join, sep, int_, type_ = os.path.isabs, os.path.join, os.sep, int, type

    def under(path: str, roots: Iterable[str]) -> bool:
        for r in roots:
            if path == r or path.startswith(r.rstrip(sep) + sep):
                return True
        return False

    def real(target: str | bytes | os.PathLike[Any], dir_fd: object = None) -> str:
        raw = fsdecode(target)
        if not isabs(raw):
            base = getcwd()
            if type_(dir_fd) is int_ and dir_fd >= 0:          # type: ignore[operator]
                try:
                    base = readlink(f"/proc/self/fd/{dir_fd}")
                except OSError:
                    pass
            raw = join(base, raw)
        return realpath(raw)
    return under, real


_real = _resolver()[1]       # module-level form, for tests and the parent's own checks


def _refuse_spawn(violations: list[str]) -> None:
    """``_posixsubprocess.fork_exec`` raises no audit event: replace it (and subprocess's own reference)."""
    append = violations.append

    def refused(*_a: object, **_k: object) -> NoReturn:
        append("start a process (_posixsubprocess.fork_exec)")
        raise PermissionError("zbm_guards record: starting a process is refused")
    for name in ("_posixsubprocess", "subprocess"):
        mod = sys.modules.get(name)
        for attr in ("fork_exec", "_fork_exec"):
            if mod is not None and hasattr(mod, attr):
                setattr(mod, attr, refused)


def _install_sandbox(cfg: Mapping[str, Any], violations: list[str]) -> None:
    """Secondary check (the kernel layers are the primary ones): reads under ``cfg["read"]``; writes under
    ``cfg["write"]`` and /dev/null; no ctypes, no processes. Every refusal is kept and refuses the recording. Every
    helper the hook uses is bound here, as a closure."""
    under, real = _resolver()
    write = tuple(os.path.realpath(p) for p in cfg["write"])
    readable = tuple(os.path.realpath(p) for p in cfg["read"]) + write
    append, perm, isinst = violations.append, PermissionError, isinstance
    pathlike = (str, bytes, os.PathLike)
    process_events, ctypes_events, read_events = _PROCESS_EVENTS, _CTYPES_EVENTS, _PATH_READ_EVENTS
    write_events, write_flags = dict(_PATH_WRITE_EVENTS), _WRITE_FLAGS

    def refuse(what: str) -> NoReturn:
        append(what)
        raise perm(f"zbm_guards record: refused: {what}")

    def write_paths(event: str, args: tuple[Any, ...]) -> list[str]:
        out = []
        for pi, fi in write_events[event]:
            a = args[pi] if pi < len(args) else None
            if isinst(a, pathlike):
                out.append(real(a, args[fi] if fi is not None and fi < len(args) else None))
        return out

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event in process_events:
            refuse(f"start a process ({event})")
        if event in ctypes_events:
            refuse(f"use ctypes ({event})")
        if event in write_events:
            for p in write_paths(event, args):
                if not under(p, write):
                    refuse(f"write outside its temp dir ({p})")
        elif event in read_events:
            if args and isinst(args[0], pathlike):
                p = real(args[0])
                if not under(p, readable):
                    refuse(p)
        elif event == "open":
            target, _mode, flags = args
            if not isinst(target, pathlike):
                return                                   # an already-open file descriptor
            path = real(target)
            if flags & write_flags:
                if not (path == "/dev/null" or under(path, write)):
                    refuse(f"write outside its temp dir ({path})")
            elif not under(path, readable):
                refuse(path)
    sys.addaudithook(hook)


def _inside(path: str, allowed: Sequence[str], install: Sequence[str]) -> bool:
    """``path`` resolves under ``allowed``, or lies (unresolved) in the Python installation, whose own symlinks are
    trusted (Debian links ``sitecustomize.py`` to /etc)."""
    return _under(os.path.realpath(path), allowed) or _under(os.path.abspath(path), install)


def _cut_sys_path(paths: Sequence[str], allowed: Sequence[str], install: Sequence[str]) -> list[str]:
    """The sys.path entries kept before the scenario is imported: non-empty ones inside ``allowed`` or the
    installation (a ``.pth`` file, e.g. an editable install of the branch, can add an entry outside)."""
    return [p for p in paths if p and _inside(p, allowed, install)]


def _import_checker(allowed: Sequence[str], install: Sequence[str],
                    violations: list[str]) -> Callable[[], None]:
    """Every sys.path entry and every imported module's file must resolve under ``allowed`` (or the installation).
    A closure bound before the scenario is imported, so the scenario cannot rebind what it calls."""
    under, _ = _resolver()
    realpath, abspath, append, modules, syspath = os.path.realpath, os.path.abspath, violations.append, sys.modules, sys
    allowed_t, install_t = tuple(allowed), tuple(install)

    def inside(path: str) -> bool:
        return under(realpath(path), allowed_t) or under(abspath(path), install_t)

    def check() -> None:
        for entry in list(syspath.path):
            if entry and not inside(entry):
                append(f"sys.path entry {entry}")
        for mod in list(modules.values()):
            f = getattr(mod, "__file__", None)
            if isinstance(f, str) and not inside(f):
                append(f"module file {f}")
    return check


def _violation(violations: list[str]) -> ParityFixtureError:
    what = violations[0]
    if what.startswith(("start a process", "use ctypes")):
        return ParityFixtureError(f"the recording run tried to {what}")
    if what.startswith("write outside"):
        return ParityFixtureError(f"the recording run tried to read outside main's archived tree or {what}")
    return ParityFixtureError(f"the recording run tried to read outside main's archived tree ({what})")


def _faulty_libc(faults: Sequence[str]) -> Callable[[], Any]:
    """Tests only (``_layers`` fault names): a libc whose Landlock ruleset creation or seccomp install fails."""
    real = _libc

    def make() -> Any:
        import ctypes
        lib = real()

        class _Faulty:
            def __getattr__(self, name: str) -> Any:
                return getattr(lib, name)

            def syscall(self, nr: int, *args: Any) -> int:
                if "fault:landlock" in faults and nr == _LL_CREATE and args and args[0] is not None:
                    ctypes.set_errno(1)
                    return -1
                return lib.syscall(nr, *args)

            def prctl(self, option: Any, *args: Any) -> int:
                if "fault:seccomp" in faults and getattr(option, "value", option) == 22:
                    ctypes.set_errno(22)
                    return -1
                return lib.prctl(option, *args)
        return _Faulty()
    return make


def _write_child(path: str, cap: ParityCapture, scenario_sha256: str) -> None:
    doc = {"format": _CHILD_FORMAT, "scenario_sha256": scenario_sha256,
           "channels": {c: [_item_out(d) for d in cap.channels[c]] for c in CHANNELS}}
    Path(path).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _child_main(cfg: dict[str, Any]) -> int:
    violations: list[str] = []
    # bound before anything of the scenario runs
    run, deterministic, violation, write_child, source_sha = (run_scenario, _deterministic, _violation, _write_child,
                                                             scenario_source_sha256)
    try:
        allowed = [os.path.realpath(p) for p in cfg["imports"]]
        install = [p for p in allowed if p != os.path.realpath(cfg["root"])]
        sys.path[:] = _cut_sys_path(sys.path, allowed, install)
        if cfg["faults"]:
            globals()["_libc"] = _faulty_libc(cfg["faults"])
        applied: dict[str, Any] = {"landlock": None, "seccomp": None}
        try:
            if cfg["landlock"]:
                applied["landlock"] = _landlock(cfg["read"], [*cfg["write"], "/dev/null"], max_abi=cfg["max_abi"])
            if cfg["seccomp"]:
                applied["seccomp"] = _seccomp_deny_sockets()
        except OSError as e:
            raise ParityFixtureError(f"the kernel isolation could not be applied: {e}") from None
        sys.stdout.write(_ISO_LINE + json.dumps(applied, sort_keys=True) + "\n")
        sys.stdout.flush()
        if cfg["hook"]:
            _refuse_spawn(violations)
            _install_sandbox(cfg, violations)
        check = _import_checker(allowed, install, violations) if cfg["imports_check"] else None
        mod_name, _, qual = cfg["scenario"].partition(":")
        try:
            target: object = importlib.import_module(mod_name)
            for part in qual.split("."):
                target = getattr(target, part)
        except Exception as e:
            if violations:                   # a refused open while importing (at import time)
                raise violation(violations) from None
            if isinstance(e, (ImportError, AttributeError)):
                raise ParityFixtureError(f"scenario {cfg['scenario']!r} not found: {type(e).__name__}") from None
            raise
        if not callable(target):
            raise ParityFixtureError(f"scenario {cfg['scenario']!r} is not callable")
        scenario: Scenario = target      # type: ignore[assignment]
        if check:
            check()
        if violations:
            raise violation(violations)
        try:
            cap = run(scenario, {})
            deterministic(cap, scenario, {})
        except Exception:
            if violations:
                raise violation(violations) from None
            raise
        if check:
            check()
        if violations:                   # refused opens the scenario caught still refuse the recording
            raise violation(violations)
        write_child(cfg["out"], cap, source_sha(scenario))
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
        p.add_argument("--allow-old-landlock", action="store_true",
                       help="record on a Landlock ABI below 6 (no signal/abstract-socket scope); the record says so")
    ver.add_argument("--allow-audit", action="store_true", help="accept an audit-mode (detect-only) fixture")
    rec.add_argument("--ref", default=MAIN_BASE)
    rec.add_argument("--out", required=True)
    ver.add_argument("--fixture", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "record":
            sha = record_baseline(repo=a.repo, ref=a.ref, service_dir=a.service_dir, scenario=a.scenario,
                                  scenario_dirs=a.scenario_dir, out=a.out, switches=a.switch,
                                  extra_paths=a.extra_path, isolation=a.isolation,
                                  allow_old_landlock=a.allow_old_landlock)
            iso = json.loads(Path(a.out).read_text(encoding="utf-8"))["isolation"]
            print(f"recorded {a.out} from {sha} (isolation {iso['mode']}, Landlock ABI {iso['landlock_abi']}, "
                  f"seccomp {iso['seccomp']})")
        else:
            rep = verify_baseline(a.fixture, repo=a.repo, service_dir=a.service_dir, scenario=a.scenario,
                                  scenario_dirs=a.scenario_dir, switches=a.switch, extra_paths=a.extra_path,
                                  isolation=a.isolation, allow_audit=a.allow_audit,
                                  allow_old_landlock=a.allow_old_landlock)
            print(f"verified {a.fixture}: it is the base commit's output (fixture isolation "
                  f"{rep['fixture']['mode']}, fresh recording {rep['fresh']['mode']} with Landlock ABI "
                  f"{rep['fresh']['landlock_abi']})")
    except ParityFixtureError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
