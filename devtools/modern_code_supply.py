"""Supply-chain rules of the 2026 code harness (Lane G): every lock the repo ships from, Dockerfiles, CI workflows.

* M41 (release floor) reaches every lock: requirements*.txt (``deploy/python/requirements.lock.txt``, the
  detection-py image's hash-pinned lock, included), ``Cargo.lock``, ``package-lock.json`` and the ``go`` /
  ``toolchain`` lines of ``go.mod``. Dates come from ``uv.lock`` (upload-time, in the tree) or from the committed
  snapshot ``devtools/release_dates.json``, which ``devtools/release_dates.py generate`` writes in a CI job that has
  network. A pin with no date anywhere is M41-date-unknown: an error in CI (``--ci``), a warning locally.
* M42: a Dockerfile ``FROM`` must carry ``@sha256:<digest>``.
* M43-M46 (warnings until the founder rules otherwise; devtools/../briefs question list): floating Rust channels,
  CI containers by tag, ``pip install -r`` without hashes, Go versions in CI/Dockerfiles below go.mod's.

Standard library only; loaded by path by devtools/modern_code_check.py.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shlex
import sys
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import ModuleType


def _core() -> ModuleType:
    """The shared core module, loaded by path next to this file when the checker has not loaded it yet."""
    if "modern_code_core" not in sys.modules:
        spec = importlib.util.spec_from_file_location("modern_code_core",
                                                      Path(__file__).resolve().with_name("modern_code_core.py"))
        if spec is None or spec.loader is None:
            raise ImportError("modern_code_core.py is missing next to modern_code_supply.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["modern_code_core"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["modern_code_core"]


core = _core()
Finding, Pin, snippet_of, canonical = core.Finding, core.Pin, core.snippet_of, core.canonical

SNAPSHOT_REL = "devtools/release_dates.json"
ECOSYSTEMS = ("pypi", "crates", "npm", "go")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
Reader = Callable[[str], "str | None"]


def kind_of(rel: str) -> str | None:
    """The supply-chain kind of a repo-relative path, or None."""
    name = rel.rsplit("/", 1)[-1]
    if name == "Cargo.lock":
        return "cargo.lock"
    if name == "package-lock.json":
        return "npm.lock"
    if name == "Dockerfile" or name.startswith("Dockerfile.") or name.endswith(".Dockerfile"):
        return "docker"
    if rel.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")):
        return "workflow"
    return None


def version_key(version: str) -> tuple[int, ...]:
    """Numeric release tuple of a dotted version (``1.27.3`` -> (1, 27, 3); ``1.23`` -> (1, 23, 0))."""
    nums = [int(x) for x in re.findall(r"\d+", version.split("-")[0])[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


# ================================================================================================== locks -> pins

def _line_index(lines: list[str], pattern: str) -> int:
    rx = re.compile(pattern)
    return next((i for i, raw in enumerate(lines, 1) if rx.search(raw)), 1)


def cargo_lock_pins(path: str, text: str) -> list:
    """Every crates.io package of a Cargo.lock as a Pin named ``crates:<name>`` (path/git members skipped)."""
    lines = text.splitlines()
    data = tomllib.loads(text)
    starts: dict[tuple[str, str], int] = {}
    for i in range(len(lines) - 1):
        m = re.fullmatch(r'name = "([^"]+)"', lines[i])
        v = re.fullmatch(r'version = "([^"]+)"', lines[i + 1])
        if m and v:
            starts.setdefault((m.group(1), v.group(1)), i + 1)
    pins = []
    for pkg in data.get("package", []):
        if not str(pkg.get("source", "")).startswith("registry+"):
            continue
        name, version = str(pkg.get("name")), str(pkg.get("version"))
        pins.append(Pin(f"crates:{name}", version, path, starts.get((name, version), 1)))
    return pins


def npm_lock_pins(path: str, text: str) -> list:
    """Every registry package of a package-lock.json (v2/v3 ``packages``) as a Pin named ``npm:<name>``."""
    data = json.loads(text)
    lines = text.splitlines()
    pins = []
    packages = data.get("packages", {}) if isinstance(data, dict) else {}
    for key, meta in packages.items():
        if not key or not isinstance(meta, dict) or meta.get("link") or "version" not in meta:
            continue
        if not str(meta.get("resolved", "")).startswith("https://registry.npmjs.org/"):
            continue
        name = meta.get("name") or key.rsplit("node_modules/", 1)[-1]
        line = _line_index(lines, re.escape(json.dumps(key)) + r"\s*:")
        pins.append(Pin(f"npm:{name}", str(meta["version"]), path, line))
    return pins


GO_LINE = re.compile(r"^(go|toolchain)\s+(?:go)?(\d+\.\d+(?:\.\d+)?)\s*(?://.*)?$")


def go_mod_pins(path: str, text: str) -> list:
    """The ``go`` and ``toolchain`` lines of a go.mod as Pins named ``go`` (the Go release they name)."""
    pins = []
    for i, raw in enumerate(text.splitlines(), 1):
        m = GO_LINE.match(raw.strip())
        if m:
            pins.append(Pin("go", m.group(2), path, i))
    return pins


# ================================================================================================== snapshot

class SnapshotError(Exception):
    """The release-date snapshot is malformed: the check fails closed (exit 2)."""


def snapshot_key(eco: str, name: str, version: str) -> tuple[str, str]:
    """The (pin name, version) a snapshot entry dates: pypi names are PEP 503 canonical and unprefixed (as the
    harness's Python pins are); crates/npm carry their ecosystem prefix; Go is ``go``."""
    if eco == "pypi":
        return canonical(name), version
    if eco == "go":
        return "go", version
    return f"{eco}:{name}", version


def parse_snapshot(text: str, where: str) -> dict[str, dict[str, str]]:
    """Validate a snapshot (``{"dates": {eco: {"name==version" | version(go): "YYYY-MM-DD"}}}``); return its
    ``dates`` mapping."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SnapshotError(f"{where}: {e}") from e
    dates = data.get("dates") if isinstance(data, dict) else None
    if not isinstance(dates, dict) or set(dates) - set(ECOSYSTEMS):
        raise SnapshotError(f"{where}: needs a 'dates' object keyed by {', '.join(ECOSYSTEMS)}")
    for eco, entries in dates.items():
        if not isinstance(entries, dict):
            raise SnapshotError(f"{where}: dates.{eco} must be an object")
        for k, v in entries.items():
            if not (isinstance(v, str) and DATE.match(v)) or (eco != "go" and "==" not in k):
                raise SnapshotError(f"{where}: dates.{eco}[{k!r}] must be 'name==version': 'YYYY-MM-DD'")
    return dates


def snapshot_dates(dates: dict[str, dict[str, str]]) -> dict[tuple[str, str], str]:
    """The snapshot as the {(pin name, version): date} map the floor check reads."""
    out: dict[tuple[str, str], str] = {}
    for eco, entries in dates.items():
        for k, v in entries.items():
            name, _, version = k.partition("==") if eco != "go" else ("go", "", k)
            out[snapshot_key(eco, name, version)] = v
    return out


def unknown_dates(pins: list, dates: dict[tuple[str, str], str], ci: bool) -> list:
    """M41-date-unknown, one per pin with no date: an error in CI, a warning otherwise."""
    found = []
    seen: set[tuple[str, str, str, int]] = set()
    for p in pins:
        key = (p.name, p.version, p.path, p.line)
        if (p.name, p.version) in dates or key in seen:
            continue
        seen.add(key)
        prefix = "" if ci else "warn: "
        found.append(Finding("M41-date-unknown", p.path, p.line, p.line, "",
                             f"{prefix}{p.name}=={p.version} has no release date in uv.lock or {SNAPSHOT_REL} "
                             "(run `devtools/release_dates.py generate` in the CI job that has network)"))
    return found


PIN_KINDS = ("req", "pyproject", "go.mod", "cargo.lock", "npm.lock", "uv.lock")


def undated_split(pins: list, dates: dict[tuple[str, str], str], base_pins: Counter,
                  changed: set[str]) -> tuple[list, list]:
    """(undated pins ADDED or CHANGED since the base, undated pins that already existed there). A pin is pre-existing
    when its file did not change, or when the base version of its file (its base path when renamed) pinned the same
    name at the same version (``base_pins``: (HEAD path, name, version) -> count; a copy beyond that count is new)."""
    left = Counter(base_pins)
    new, old, seen = [], [], set()
    for p in pins:
        key = (p.name, p.version, p.path, p.line)
        if (p.name, p.version) in dates or key in seen:
            continue
        seen.add(key)
        if p.path in changed:
            if left[(p.path, p.name, p.version)] > 0:
                left[(p.path, p.name, p.version)] -= 1
                old.append(p)
            else:
                new.append(p)
        else:
            old.append(p)
    return new, old


def pin_date_problems(new: list, old: list, changed: set[str], base_undated: int | None,
                      ci: bool) -> tuple[list[str], list, str]:
    """(failure lines, warnings, summary note) for undated pins (round harness-4, AEGIS rr-supply-chain-a1805e2).

    * An undated pin ADDED or CHANGED since the base fails in EVERY mode (local, Lane CI, CI): a new pin must be
      dated by uv.lock or the snapshot, so ``requests==2.22.0`` (2019) cannot slip in as a warning. Not
      allowlistable.
    * Pre-existing undated pins are warnings (printed for changed files) until the Q-G7 snapshot is committed. In CI
      mode they are a RATCHET: their number may not grow past the base's (``base_undated``), so a date removed or a
      uv.lock entry dropped cannot add one either."""
    fails = [f"HYGIENE M41-date-unknown {p.path}:{p.line}: {p.name}=={p.version} was added or changed since the base "
             f"and has no release date in uv.lock or {SNAPSHOT_REL} [a new pin must be dated, in every mode: "
             "run `devtools/release_dates.py generate` in the CI job that has network, or pin a dated release]"
             for p in new]
    warns = [Finding("M41-date-unknown", p.path, p.line, p.line, "", f"warn: {p.name}=={p.version} has no release "
                     f"date (pre-existing at the base; ratchet until {SNAPSHOT_REL} is generated, Q-G7)")
             for p in old if p.path in changed]
    total = len(new) + len(old)
    if ci and base_undated is not None and total > base_undated:
        fails.append(f"HYGIENE M41-date-unknown {SNAPSHOT_REL}: {total} undated pin(s) in the tree, {base_undated} at "
                     "the base: the undated-pin ratchet may not grow (a date removed or a uv.lock entry dropped)")
    base = "not counted" if base_undated is None else str(base_undated)
    note = (f"modern_code_check: M41 undated pins: {len(new)} added/changed (fail), {len(old)} pre-existing "
            f"(warn; ratchet {'enforced' if ci else 'not enforced off CI'}: base {base})")
    return fails, warns, note


def _pins_at(m: ModuleType, rel: str, kind: str, text: str, read) -> list:
    """The exact pins of one lock/requirements file (uv.lock included); [] when it does not parse."""
    try:
        return m.uv_lock_dates(rel, text)[1] if kind == "uv.lock" else m.check_text(rel, kind, text, read)[1]
    except (tomllib.TOMLDecodeError, ValueError):
        return []


def pin_dates(m: ModuleType, repo: Path, base: str, res, ch, ci: bool) -> tuple[list[str], list, str]:
    """``pin_date_problems`` (``m``: the checker module) over HEAD's pins, the base versions of the changed lock
    files and (CI mode) the number of undated pins in the whole base tree (the ratchet)."""
    read = m._base_reader(repo, base)
    base_pins: Counter = Counter()
    for path in ch.lines:
        kind, src = m._kind(path), ch.renames.get(path, path)
        text = read(src) if kind in PIN_KINDS else None
        for p in _pins_at(m, src, kind, text, read) if text is not None else []:
            base_pins[(path, p.name, p.version)] += 1
    new, old = undated_split(res.pins, res.dates, base_pins, set(ch.lines))
    base_undated = None
    if ci:
        pins, dates = [], {}
        snap = read(SNAPSHOT_REL)
        if snap:
            dates.update(snapshot_dates(parse_snapshot(snap, f"{base[:12]}:{SNAPSHOT_REL}")))
        for rel in m.git(repo, "ls-tree", "-r", "-z", "--name-only", base).split("\0"):
            kind = m._kind(rel) if rel else None
            text = read(rel) if kind in PIN_KINDS else None
            if text is not None and kind == "uv.lock":
                try:
                    dates.update(m.uv_lock_dates(rel, text)[0])
                except tomllib.TOMLDecodeError:
                    pass
            pins += _pins_at(m, rel, kind, text, read) if text is not None else []
        base_undated = sum(len(x) for x in undated_split(pins, dates, Counter(), set()))
    return pin_date_problems(new, old, set(ch.lines), base_undated, ci)


# ================================================================================================== Dockerfiles

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
ARG_DIGEST = re.compile(r"@sha256:\$\{?(\w+)\}?$")
VAR = re.compile(r"\$\{(\w+)(?::?-([^}]*))?\}|\$(\w+)")


def _logical(text: str) -> list[tuple[int, str]]:
    """Dockerfile/shell lines with ``\\`` continuations joined and comment lines dropped, with their first line."""
    out: list[tuple[int, str]] = []
    buf, start = "", 0
    for i, raw in enumerate(text.splitlines(), 1):
        if not buf:
            start = i
            if raw.lstrip().startswith("#"):
                continue
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1] + " "
            continue
        buf += raw
        if buf.strip():
            out.append((start, buf.strip()))
        buf = ""
    if buf.strip():
        out.append((start, buf.strip()))
    return out


def _substitute(ref: str, args: dict[str, str | None]) -> tuple[str, list[str]]:
    """``ref`` with ARG defaults substituted, and the build args that stayed unresolved."""
    unresolved: list[str] = []

    def one(m: re.Match) -> str:
        name = m.group(1) or m.group(3)
        value = args.get(name) if args.get(name) is not None else m.group(2)
        if value is None:
            unresolved.append(name)
            return m.group(0)
        return value
    return VAR.sub(one, ref), unresolved


def check_dockerfile(path: str, text: str, read: Reader = lambda r: None) -> list:
    """M42 on every FROM; M43/M45 on RUN lines; (M46 is cross-file: see ``go_version_decls``)."""
    lines = text.splitlines()
    found = []
    args: dict[str, str | None] = {}
    stages: set[str] = set()
    for ln, logical in _logical(text):
        word, _, rest = logical.partition(" ")
        word = word.upper()
        if word == "ARG":
            name, eq, default = rest.strip().partition("=")
            args[name.strip()] = default.strip().strip('"') if eq else args.get(name.strip())
        elif word == "FROM":
            toks = [t for t in rest.split() if not t.startswith("--")]
            if not toks:
                continue
            problem = _from_problem(toks[0], args, stages)
            if problem:
                found.append(Finding("M42-image-digest", path, ln, ln, snippet_of(lines, ln), problem))
            if len(toks) >= 3 and toks[1].upper() == "AS":
                stages.add(toks[2].lower())
        elif word == "RUN":
            found += _shell_rules(path, lines, ln, rest, read)
    return found


def _from_problem(image: str, args: dict[str, str | None], stages: set[str]) -> str | None:
    ref, unresolved = _substitute(image, args)
    if ref.lower() in stages or ref == "scratch" or DIGEST.search(ref):
        return None
    m = ARG_DIGEST.search(ref)
    if m and m.group(1) in unresolved and len(unresolved) == 1:
        return None                     # @sha256:${BASE_DIGEST}: the digest is a required build argument
    if unresolved and ref.startswith("$"):
        return (f"FROM {image}: the whole image is build arg {unresolved[0]} with no default: a digest pin cannot "
                "be shown (give the image as name@sha256:${DIGEST_ARG})")
    return f"FROM {ref}: no @sha256:<digest> pin (a tag is mutable)"


# ================================================================================================== shell / CI

RUST_CHANNEL = re.compile(r"\brustup\b[^;&|\n]*?\b(?:toolchain\s+install|install|default|update|override\s+set)"
                          r"\s+(?:[^;&|\n]*\s)?(stable|beta|nightly)\b"
                          r"|dtolnay/rust-toolchain@(stable|beta|nightly)\b"
                          r"|^\s*toolchain:\s*['\"]?(stable|beta|nightly)['\"]?\s*$")
DOCKER_CMD = re.compile(r"\bdocker\s+(run|pull|create)\b(.*)$")
DOCKER_VALUE_FLAGS = {"--name", "-p", "--publish", "-e", "--env", "--env-file", "-v", "--volume", "--mount",
                      "--network", "--net", "--entrypoint", "-w", "--workdir", "-u", "--user", "--platform", "-l",
                      "--label", "--add-host", "--cpus", "-m", "--memory", "--restart", "--tmpfs", "--cap-add",
                      "--cap-drop", "--security-opt", "--ulimit", "--pids-limit", "--health-cmd", "-h", "--hostname",
                      "--log-driver", "--log-opt", "--shm-size", "--stop-signal", "--cidfile", "--device", "--dns"}
BUILD_TAG = re.compile(r"\bdocker\s+(?:buildx\s+)?build\b.*?(?:-t|--tag)[ =]['\"]?([^\s'\"]+)")
PIP_R = re.compile(r"\bpip3?\s+install\b(.*?)(?:\s(?:-r|--requirement)[ =]?)(\S*\$\{\{[^}]*\}\}\S*|\S+)")


def _docker_image(args: str) -> str | None:
    """The image argument of ``docker run|pull|create <args>`` (first non-option token)."""
    try:
        toks = shlex.split(args, comments=False)
    except ValueError:
        toks = args.split()
    skip = False
    for t in toks:
        if skip:
            skip = False
            continue
        if t.startswith("-"):
            skip = "=" not in t and t in DOCKER_VALUE_FLAGS
            continue
        return t
    return None


def _shell_rules(path: str, lines: list[str], ln: int, cmd: str, read: Reader, built: frozenset = frozenset()) \
        -> list:
    found = []
    snip = snippet_of(lines, ln)
    m = RUST_CHANNEL.search(cmd)
    if m:
        channel = next(g for g in m.groups() if g)
        found.append(Finding("M43-floating-toolchain", path, ln, ln, snip,
                             f"Rust toolchain by channel '{channel}': pin a version (e.g. 1.99.0)"))
    d = DOCKER_CMD.search(cmd)
    if d:
        image = _docker_image(d.group(2))
        if image and "$" not in image and "@sha256:" not in image and image not in built:
            found.append(Finding("M44-image-tag", path, ln, ln, snip, f"docker {d.group(1)} {image}: by tag"))
    p = PIP_R.search(cmd)
    if p and "--require-hashes" not in cmd:
        target = p.group(2).strip("'\"")
        body = None if ("$" in target or "{{" in target) else read(target)
        if body is None or "--hash=" not in body:
            why = "its path is not resolvable here" if body is None else "the file has no --hash lines"
            found.append(Finding("M45-pip-no-hashes", path, ln, ln, snip,
                                 f"pip install -r {target} without --require-hashes ({why})"))
    return found


def check_workflow(path: str, text: str, read: Reader = lambda r: None) -> list:
    """M43, M44 and M45 over a GitHub Actions workflow, line by line (``run:`` bodies included); an image the same
    workflow builds (``docker build -t X``) is local, not a registry tag."""
    lines = text.splitlines()
    built = frozenset(BUILD_TAG.findall(text.replace("\\\n", " ")))
    found = []
    for ln, logical in _logical(text):
        found += _shell_rules(path, lines, ln, logical, read, built)
        img = re.match(r"^-?\s*image:\s*['\"]?([^\s'\"#]+)", logical) or \
            re.match(r"^-?\s*uses:\s*['\"]?docker://([^\s'\"#]+)", logical)
        if img and "$" not in img.group(1) and "@sha256:" not in img.group(1):
            found.append(Finding("M44-image-tag", path, ln, ln, snippet_of(lines, ln),
                                 f"container image {img.group(1)}: by tag"))
    return found


GO_DECL = re.compile(r"(?:\bGO_VERSION\b\s*[:=]\s*|\bgo-version:\s*|\bgolang:)['\"]?(\d+\.\d+(?:\.\d+)?)")


def go_version_decls(path: str, text: str) -> list[tuple[str, int, str, str]]:
    """(path, line, version, line text) of every Go toolchain version a workflow or Dockerfile names."""
    lines = text.splitlines()
    return [(path, i, m.group(1), snippet_of(lines, i)) for i, raw in enumerate(lines, 1)
            for m in GO_DECL.finditer(raw)]


def check_go_skew(decls: list[tuple[str, int, str, str]], go_pins: list) -> list:
    """M46: a declared Go toolchain below the highest go/toolchain line of the repo's non-fixture go.mod files."""
    shipped = [p for p in go_pins if not p.path.startswith("fixtures/")]
    if not shipped:
        return []
    top = max(shipped, key=lambda p: version_key(p.version))
    return [Finding("M46-go-version-skew", path, ln, ln, snip,
                    f"Go {ver} here, but {top.path} declares go {top.version}")
            for path, ln, ver, snip in decls if version_key(ver) < version_key(top.version)]
