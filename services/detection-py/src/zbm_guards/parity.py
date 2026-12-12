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

``record`` (p41, p50): the scenario runs in a child Python (``-I``) on COPIES only: main's tree from ``git archive``,
a copy of this package and a copy of each scenario dir, with its own temp dir. An audit hook in the child refuses
opening any file outside those copies and the Python installation, refuses writing outside its temp dir, and refuses
starting processes; a refusal refuses the recording even if the scenario caught the error. The repo's working tree
and every scenario dir's working tree are denied explicitly.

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
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import httpx

__all__ = ["CHANNELS", "MAIN_BASE", "MAIN_SERVICE_TREE", "ParityCapture", "ParityFixtureError", "ParityMismatch",
           "ParityRecorder", "Scenario", "assert_switch_off_parity", "compare", "encode", "load_baseline",
           "record_baseline", "run_scenario", "scenario_name", "scenario_source_sha256", "verify_baseline"]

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
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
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
    path = inspect.getsourcefile(scenario)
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


# ---- recording from main, in a sandboxed child ----------------------------------------------------------------

def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              timeout=GIT_TIMEOUT_S).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        raise ParityFixtureError(f"git {args[0]} failed: {type(e).__name__}") from None


def _toplevel(path: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=GIT_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return Path(out.stdout.strip()).resolve() if out.returncode == 0 and out.stdout.strip() else None


_BOOT = """import json, sys
cfg = json.loads(sys.argv[1])
sys.path[:0] = cfg["path"]
from zbm_guards.parity import _child_main
raise SystemExit(_child_main(cfg))
"""


def record_baseline(*, repo: Path | str, ref: str, service_dir: str, scenario: str, scenario_dirs: Iterable[Path | str],
                    out: Path | str, switches: Sequence[str], forbid_dirs: Iterable[Path | str] = (),
                    extra_paths: Sequence[str] = (), timeout_s: float = RECORD_TIMEOUT_S) -> str:
    """Run ``scenario`` on ``ref``'s tree of ``service_dir`` (switches absent) in a sandboxed child; write ``out``.

    Returns the full sha of ``ref``. Refused: a recording that tried to open a file outside the copies and the
    Python installation, to write outside its temp dir, or to start a process; a non-deterministic scenario.
    """
    names = _check_switches(switches)
    if scenario.count(":") != 1:
        raise ParityFixtureError("scenario must be 'module:qualname'")
    repo_p = Path(repo).resolve()
    sha = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
    tree_id = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{sha}:{service_dir}").decode().strip()
    archive = _git(repo_p, "archive", "--format=tar", sha, "--", service_dir, *extra_paths)
    scen_srcs = [Path(d).resolve() for d in scenario_dirs]
    deny = {repo_p, *(Path(d).resolve() for d in forbid_dirs)}
    for d in scen_srcs:
        deny.add(d)
        top = _toplevel(d)
        if top is not None:
            deny.add(top)
    top = _toplevel(repo_p)
    if top is not None:
        deny.add(top)
    with tempfile.TemporaryDirectory(prefix="zbm-parity-") as tmp:
        root = Path(tmp).resolve()
        tree, guards, ctmp, child_out = root / "tree", root / "guards", root / "tmp", root / "out.json"
        ctmp.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            tf.extractall(tree, filter="data")
        shutil.copytree(Path(__file__).resolve().parent, guards / "zbm_guards",
                        ignore=shutil.ignore_patterns("__pycache__"))
        scen_copies = []
        for i, d in enumerate(scen_srcs):
            dest = root / "scen" / str(i)
            shutil.copytree(d, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            scen_copies.append(str(dest))
        boot = root / "boot.py"
        boot.write_text(_BOOT, encoding="utf-8")
        cfg = {"path": [str(tree / service_dir / "src"), str(guards), *scen_copies], "scenario": scenario,
               "out": str(child_out), "base": sha, "tree": tree_id, "root": str(root),
               "deny": sorted(str(d) for d in deny)}
        env = {k: v for k, v in os.environ.items() if k not in names and not k.startswith("PYTHON")}
        env.update(TMPDIR=str(ctmp), TMP=str(ctmp), TEMP=str(ctmp))
        try:
            r = subprocess.run([sys.executable, "-I", "-B", str(boot), json.dumps(cfg)], cwd=tree / service_dir,
                               env=env, capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise ParityFixtureError(f"the recording run did not finish within {timeout_s:g}s") from None
        if r.returncode != 0:
            raise ParityFixtureError(f"the recording run failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
        out_p = Path(out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(child_out, out_p)
    return sha


def verify_baseline(fixture: Path | str, *, repo: Path | str, service_dir: str, scenario: str,
                    scenario_dirs: Iterable[Path | str], switches: Sequence[str], extra_paths: Sequence[str] = (),
                    timeout_s: float = RECORD_TIMEOUT_S) -> None:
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
                        timeout_s=timeout_s)
        fresh, fresh_doc = _load_doc(fresh_path, scenario=scenario, expected_base=doc["base"])
    if fresh_doc["scenario_sha256"] != doc["scenario_sha256"]:
        raise ParityFixtureError("the scenario source changed since the fixture was recorded; record it again")
    try:
        compare(fresh, cap, label="fixture vs a fresh recording from main")
    except ParityMismatch as e:
        raise ParityFixtureError(f"the fixture is not main's output: {e}") from None


# ---- the child (runs inside the sandbox) ------------------------------------------------------------------------

_PROCESS_EVENTS: Final = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
                                    "os.fork", "os.forkpty", "pty.spawn", "os.startfile"})
_WRITE_FLAGS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _under(path: str, roots: Iterable[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _install_sandbox(root: str, deny: list[str], violations: list[str]) -> None:
    allow_read = sorted({os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix,
                                                       sys.base_exec_prefix, *sys.path) if p and os.path.isdir(p)}
                        | {"/dev", "/proc", "/sys", "/etc", "/usr/share/zoneinfo", "/usr/lib/locale",
                           "/usr/share/locale"})
    prefixes = [os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)]
    root_real = os.path.realpath(root)
    deny_real = [os.path.realpath(d) for d in deny]
    busy = threading.local()

    def allowed(path: str, write: bool) -> bool:
        if _under(path, [root_real]):
            return True
        if write:
            return path in ("/dev/null",)
        if _under(path, prefixes):
            return True
        if _under(path, deny_real):
            return False
        return _under(path, allow_read)

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if getattr(busy, "on", False):
            return
        if event in _PROCESS_EVENTS or event.startswith("os.exec") or event.startswith("os.spawn"):
            violations.append(f"start a process ({event})")
            raise PermissionError("zbm_guards record: starting a process is refused")
        if event != "open" or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        busy.on = True
        try:
            raw = os.fsdecode(args[0])
            path = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw))
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            write = bool((isinstance(mode, str) and any(c in mode for c in "wax+")) or flags & _WRITE_FLAGS)
            ok = allowed(path, write)
        finally:
            busy.on = False
        if not ok:
            violations.append(path)
            raise PermissionError(f"zbm_guards record: {path} is outside main's archived tree")
    sys.addaudithook(hook)


def _violation(violations: list[str]) -> ParityFixtureError:
    what = violations[0]
    if what.startswith("start a process"):
        return ParityFixtureError(f"the recording run tried to {what}")
    return ParityFixtureError(f"the recording run tried to read outside main's archived tree ({what})")


def _child_main(cfg: dict[str, Any]) -> int:
    violations: list[str] = []
    try:
        mod_name, _, qual = cfg["scenario"].partition(":")
        _install_sandbox(cfg["root"], cfg["deny"], violations)
        try:
            target: object = importlib.import_module(mod_name)
            for part in qual.split("."):
                target = getattr(target, part)
        except (ImportError, AttributeError) as e:
            if violations:
                raise _violation(violations) from None
            raise ParityFixtureError(f"scenario {cfg['scenario']!r} not found: {type(e).__name__}") from None
        if not callable(target):
            raise ParityFixtureError(f"scenario {cfg['scenario']!r} is not callable")
        scenario: Scenario = target      # type: ignore[assignment]
        try:
            cap = run_scenario(scenario, {})
            _deterministic(cap, scenario, {})
        except Exception:
            if violations:
                raise _violation(violations) from None
            raise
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
    rec.add_argument("--ref", default=MAIN_BASE)
    rec.add_argument("--out", required=True)
    rec.add_argument("--forbid-dir", action="append", default=[])
    ver.add_argument("--fixture", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "record":
            sha = record_baseline(repo=a.repo, ref=a.ref, service_dir=a.service_dir, scenario=a.scenario,
                                  scenario_dirs=a.scenario_dir, out=a.out, switches=a.switch,
                                  forbid_dirs=a.forbid_dir, extra_paths=a.extra_path)
            print(f"recorded {a.out} from {sha}")
        else:
            verify_baseline(a.fixture, repo=a.repo, service_dir=a.service_dir, scenario=a.scenario,
                            scenario_dirs=a.scenario_dir, switches=a.switch, extra_paths=a.extra_path)
            print(f"verified {a.fixture}: it is the base commit's output")
    except ParityFixtureError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
