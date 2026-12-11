"""C4 switch-off parity: with a lane's switch off, every output is byte-identical to main (ADR 0056). Test helper.

A lane writes ONE scenario function, ``scenario(rec, env)``, that drives its real code with ``env`` and hands every
output to the ``ParityRecorder`` ``rec``, on six channels (``CHANNELS``): status, snapshot, report_json, report_md,
ledger_events, request_bodies. Then:

1. record the baseline ONCE from main (the scenario runs on main's tree; the branch's code is never imported)::

       cd services/detection-py/src && python -m zbm_guards.parity record --repo ../../.. --ref <main sha> \\
           --service-dir services/detection-py --scenario-dir ../tests --scenario my_parity:scenario \\
           --switch RR_MY_SWITCH --out ../tests/fixtures/parity/my.main.json

2. assert in a test on the branch::

       assert_switch_off_parity(my_parity.scenario, FIXTURE, switches=("RR_MY_SWITCH",))

   which runs the scenario once per off form (default: the switch absent, then set to "0", the explicit off form of
   ``zbm_guards.env.env_switch``; a truthy-coercion bug such as ``if env.get(SWITCH):`` fails here) and compares
   every channel byte for byte with the baseline.

Bytes are kept exactly: ``bytes`` as given, ``str`` as UTF-8, a dict/list as compact JSON in insertion order (so a
reordered key is a difference). ``record_requests`` wraps any sync httpx transport and records
``"METHOD URL\\n" + body`` of every request sent through it.

Parity compares bytes, so a scenario must be deterministic (fix clocks, ids, temp paths). Both the check and the
recorder run the first off form twice and refuse a scenario whose two runs differ, naming the channel.

A baseline is refused when it was not recorded from ``expected_base`` (default ``MAIN_BASE``), is for another
scenario, fails its per-item sha256, or captured nothing at all (a parity check over nothing cannot fail).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import io
import json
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
from typing import Final

import httpx

__all__ = ["CHANNELS", "MAIN_BASE", "ParityCapture", "ParityFixtureError", "ParityMismatch", "ParityRecorder",
           "Scenario", "assert_switch_off_parity", "compare", "encode", "load_baseline", "record_baseline",
           "run_scenario", "scenario_name", "write_baseline"]

MAIN_BASE: Final = "87e98a58580932eef882660318f4117dfe7c4569"
CHANNELS: Final = ("status", "snapshot", "report_json", "report_md", "ledger_events", "request_bodies")
FORMAT: Final = "zbm-parity/1"
_SHA = re.compile(r"[0-9a-f]{40}")
_CONTEXT: Final = 24
GIT_TIMEOUT_S: Final = 300
RECORD_TIMEOUT_S: Final = 600


class ParityMismatch(AssertionError):
    """A switch-off output differs from main's."""


class ParityFixtureError(ValueError):
    """A baseline, scenario or argument that cannot give a meaningful parity check."""


def encode(data: bytes | bytearray | str | Mapping[str, object] | list[object]) -> bytes:
    """The exact bytes a channel keeps for ``data``."""
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    if isinstance(data, str):
        return data.encode("utf-8")
    if isinstance(data, (Mapping, list)):
        try:
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as e:
            raise ParityFixtureError(f"not JSON-encodable: {e}") from None
    raise ParityFixtureError(f"a channel takes bytes, str, dict or list, not {type(data).__name__}")


@dataclass(frozen=True, slots=True)
class ParityCapture:
    channels: Mapping[str, tuple[bytes, ...]]

    def empty(self) -> bool:
        return not any(self.channels[c] for c in CHANNELS)


class _RecordingTransport(httpx.BaseTransport):
    def __init__(self, rec: ParityRecorder, inner: httpx.BaseTransport) -> None:
        self._rec, self._inner = rec, inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._rec.add("request_bodies", f"{request.method} {request.url}\n".encode() + request.read())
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
        """Keep an HTTP answer as ``"<status>\\n" + body``."""
        self.add(channel, f"{resp.status_code}\n".encode() + resp.content)

    def record_requests(self, inner: httpx.BaseTransport) -> httpx.BaseTransport:
        """Wrap a sync httpx transport so every request sent through it is kept on ``request_bodies``."""
        return _RecordingTransport(self, inner)

    def capture(self) -> ParityCapture:
        return ParityCapture(MappingProxyType({c: tuple(v) for c, v in self._items.items()}))


Scenario = Callable[[ParityRecorder, Mapping[str, str]], None]


def scenario_name(scenario: Scenario) -> str:
    return f"{scenario.__module__}:{scenario.__qualname__}"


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


def write_baseline(path: Path | str, capture: ParityCapture, *, base: str, scenario: str) -> None:
    if not isinstance(base, str) or not _SHA.fullmatch(base):
        raise ParityFixtureError("base must be a full lowercase commit sha")
    if capture.empty():
        raise ParityFixtureError("the scenario captured nothing; a parity check over nothing cannot fail")
    doc = {"format": FORMAT, "base": base, "scenario": scenario,
           "channels": {c: [_item_out(d) for d in capture.channels[c]] for c in CHANNELS}}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def load_baseline(path: Path | str, *, scenario: str, expected_base: str = MAIN_BASE) -> ParityCapture:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ParityFixtureError(f"baseline unreadable: {type(e).__name__}") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ParityFixtureError(f"baseline is not {FORMAT}")
    if doc.get("base") != expected_base:
        raise ParityFixtureError(f"baseline was not recorded from {expected_base}")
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

    The first off form runs twice; differing runs raise ``ParityFixtureError`` (not deterministic).

    ``base_env`` (default empty, not ``os.environ``) is copied per run; the switches are removed (form ``None``)
    or set to the form. The caller's mapping is never changed.
    """
    names = _check_switches(switches)
    runs = _off_envs(base_env or {}, names, off_forms)
    baseline = load_baseline(fixture, scenario=scenario_name(scenario), expected_base=expected_base)
    for n, (label, env) in enumerate(runs):
        cap = run_scenario(scenario, env)
        if n == 0:
            _deterministic(cap, scenario, env)
        compare(baseline, cap, label=label)


# ---- recording from main --------------------------------------------------------------------------------------

def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              timeout=GIT_TIMEOUT_S).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        raise ParityFixtureError(f"git {args[0]} failed: {type(e).__name__}") from None


def record_baseline(*, repo: Path | str, ref: str, service_dir: str, scenario: str, scenario_dirs: Iterable[Path | str],
                    out: Path | str, switches: Sequence[str], forbid_dirs: Iterable[Path | str] = (),
                    extra_paths: Sequence[str] = (), timeout_s: float = RECORD_TIMEOUT_S) -> str:
    """Run ``scenario`` on ``ref``'s tree of ``service_dir`` with the switches absent; write the baseline to ``out``.

    The child process's import path is: ``ref``'s ``<service_dir>/src``, a copy of this package, then
    ``scenario_dirs`` (where the scenario module and its test fakes live). The recording is refused when the run
    imported anything from ``<repo>/<service_dir>/src`` (the branch's code) or a ``forbid_dirs`` entry. Returns the
    full sha of ``ref``.
    """
    names = _check_switches(switches)
    if scenario.count(":") != 1:
        raise ParityFixtureError("scenario must be 'module:qualname'")
    repo_p = Path(repo).resolve()
    sha = _git(repo_p, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
    forbid = [repo_p / service_dir / "src", *(Path(d) for d in forbid_dirs)]
    archive = _git(repo_p, "archive", "--format=tar", sha, "--", service_dir, *extra_paths)
    with tempfile.TemporaryDirectory(prefix="zbm-parity-") as tmp:
        tree, guards, child_out = Path(tmp, "tree"), Path(tmp, "guards"), Path(tmp, "out.json")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            tf.extractall(tree, filter="data")
        shutil.copytree(Path(__file__).resolve().parent, guards / "zbm_guards",
                        ignore=shutil.ignore_patterns("__pycache__"))
        env = {k: v for k, v in os.environ.items() if k not in names}      # PYTHONPATH is replaced below
        env["PYTHONPATH"] = os.pathsep.join([str(tree / service_dir / "src"), str(guards),
                                             *(str(Path(d).resolve()) for d in scenario_dirs)])
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        cmd = [sys.executable, "-m", "zbm_guards.parity", "_record-child", "--scenario", scenario,
               "--out", str(child_out), "--base", sha]
        for d in forbid:
            cmd += ["--forbid-dir", str(d.resolve())]
        try:
            r = subprocess.run(cmd, cwd=tree / service_dir, env=env, capture_output=True, text=True,
                               timeout=timeout_s)
        except subprocess.TimeoutExpired:
            raise ParityFixtureError(f"the recording run did not finish within {timeout_s:g}s") from None
        if r.returncode != 0:
            raise ParityFixtureError(f"the recording run failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
        out_p = Path(out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(child_out, out_p)
    return sha


def _record_child(scenario: str, out: str, base: str, forbid: list[str]) -> None:
    mod_name, _, qual = scenario.partition(":")
    try:
        target: object = importlib.import_module(mod_name)
        for part in qual.split("."):
            target = getattr(target, part)
    except (ImportError, AttributeError) as e:
        raise ParityFixtureError(f"scenario {scenario!r} not found: {type(e).__name__}") from None
    if not callable(target):
        raise ParityFixtureError(f"scenario {scenario!r} is not callable")
    cap = run_scenario(target, {})      # type: ignore[arg-type]
    _deterministic(cap, target, {})     # type: ignore[arg-type]
    roots = [Path(d) for d in forbid]
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if f and any(Path(f).resolve().is_relative_to(r) for r in roots):
            raise ParityFixtureError(f"the recording run imported branch code ({name}); the baseline must be main's")
    write_baseline(out, cap, base=base, scenario=scenario)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m zbm_guards.parity", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="record a main baseline for a scenario")
    rec.add_argument("--repo", required=True)
    rec.add_argument("--ref", default=MAIN_BASE)
    rec.add_argument("--service-dir", required=True)
    rec.add_argument("--scenario", required=True)
    rec.add_argument("--scenario-dir", action="append", required=True)
    rec.add_argument("--switch", action="append", required=True)
    rec.add_argument("--out", required=True)
    rec.add_argument("--forbid-dir", action="append", default=[])
    rec.add_argument("--extra-path", action="append", default=[])
    child = sub.add_parser("_record-child")
    child.add_argument("--scenario", required=True)
    child.add_argument("--out", required=True)
    child.add_argument("--base", required=True)
    child.add_argument("--forbid-dir", action="append", default=[])
    a = ap.parse_args(argv)
    try:
        if a.cmd == "record":
            sha = record_baseline(repo=a.repo, ref=a.ref, service_dir=a.service_dir, scenario=a.scenario,
                                  scenario_dirs=a.scenario_dir, out=a.out, switches=a.switch,
                                  forbid_dirs=a.forbid_dir, extra_paths=a.extra_path)
            print(f"recorded {a.out} from {sha}")
        else:
            _record_child(a.scenario, a.out, a.base, a.forbid_dir)
    except ParityFixtureError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
