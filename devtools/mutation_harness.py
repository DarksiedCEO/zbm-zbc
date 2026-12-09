"""Mutation harness: plant one deliberate defect at a time in a target Python module and show which ones the test
suite fails to notice (RR tab milestone 2: "end-to-end test passes from a real entrypoint, and it can fail
(mutation-checked)"). Standard library only, ast based.

    python3 devtools/mutation_harness.py list --root . --target services/service-py/src/frontdesk.py
    python3 devtools/mutation_harness.py run --root . --copy services/service-py --copy fixtures \\
        --target services/service-py/src/frontdesk.py --workdir services/service-py \\
        --test-cmd "python3 -m pytest -q -x -p no:cacheprovider tests/test_frontdesk_lane_f.py" \\
        --env PYTHONPATH=src:tests --timeout 300 --max-mutants 120 --seed 1 \\
        --equivalents docs/rr/mutation-equivalents-frontdesk.json --report /tmp/m.json --summary /tmp/m.txt

How it works
- The target is parsed with ``ast``; every mutation site is found by walking the tree (annotations, f-strings,
  match patterns and the ``if __name__ == "__main__"`` block are not mutated). Each mutant is a byte splice of the
  original source at the node's exact span, so comments and layout outside the span are untouched. A mutant that
  does not parse is dropped and counted (``dropped_unparsable``).
- Operators: cmp-flip (< <=, > >=, == !=, in/not in, is/is not), bool-flip (and <-> or), not-remove,
  const-tweak (True <-> False, int literal +1 and -1), return-none, return-falsy (the falsy value of the declared
  return type or of the returned expression's kind), stmt-delete (a bare call statement becomes ``pass``),
  loop-flip (continue <-> break), raise-remove (``raise`` becomes ``pass``).
- Order and ids are deterministic: mutants are sorted by source position; an id is
  ``<operator>:<qualname>:<hash>`` where the hash covers the operator, enclosing function, original text,
  replacement and occurrence number, so an edit elsewhere in the file does not change it.
- Bounded: ``--max-mutants`` caps a run; when there are more, a sample is drawn with ``random.Random(seed)`` and the
  cap, seed and population are reported. Mutants listed as equivalent are always run on top of the sample.
- The working tree is never edited. The ``--copy`` paths under ``--root`` are copied once into a private snapshot;
  every run (the baseline and each mutant) gets a fresh copy of that snapshot with the mutant written into it. The
  target's sha256 in the real tree is checked before and after the run and reported.
- CPU discipline (2-core shared box): one mutant at a time, each test command under ``nice -n <nice>`` (default
  10), and the flock ``--lock`` (default /tmp/zbm-suite.lock) held only while a test command runs.
- Classification per mutant: killed (the test command exits with one of ``--killed-codes``, default 1 and 2 = pytest
  test failure or a collection error caused by the mutant), survived (exit 0), timeout (``--timeout`` seconds, the
  whole process group is killed), error (any other exit). The unmutated baseline must exit 0 first.
- Equivalent mutants: ``--equivalents`` names a JSON file ``{"equivalents": [{"id": ..., "reason": ...}]}``. Every
  entry needs a written reason. An entry whose mutant is KILLED (or times out or errors) fails the run: a mutant
  that the tests catch is not equivalent, and calling it so would hide a real gap. An entry that matches no mutant
  of the current source fails the run too (stale list).

Exit codes: 0 the run completed and the equivalents list held; 1 an equivalent was killed / did not survive, an
entry is stale, or ``--fail-under`` was not met; 2 the run could not be made (bad arguments, baseline not green,
lock wait exceeded, target outside the copied tree).
"""
from __future__ import annotations

import argparse
import ast
import copy
import fcntl
import hashlib
import json
import os
import random
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

HARNESS_VERSION = "1.0"
REPORT_SCHEMA = "zbm-mutation-report/1"
DEFAULT_LOCK = "/tmp/zbm-suite.lock"
OPERATORS = (
    "cmp-flip", "bool-flip", "not-remove", "const-tweak", "return-none", "return-falsy", "stmt-delete",
    "loop-flip", "raise-remove",
)
COPY_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "*.pyc",
)
CMP_FLIP: dict[type, type] = {
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
    ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
}
FALSY_BY_TYPE_NAME = {
    "bool": "False", "int": "0", "float": "0.0", "str": "''", "bytes": "b''", "list": "[]", "List": "[]",
    "dict": "{}", "Dict": "{}", "tuple": "()", "Tuple": "()", "set": "set()", "Set": "set()",
    "frozenset": "frozenset()", "FrozenSet": "frozenset()",
}
SKIPPED_FIELDS = frozenset({"annotation", "returns", "type_comment", "type_params"})
MIN_REASON_CHARS = 20
PLACEHOLDER_REASONS = frozenset({"equivalent", "todo", "tbd", "n/a", "na", "none", "same", "-"})
OUTPUT_TAIL_CHARS = 1500


class HarnessError(Exception):
    """The run cannot be made (exit 2): bad input, baseline not green, lock not obtained."""


@dataclass(frozen=True)
class Mutant:
    """One planted defect: replace bytes ``[start, end)`` of the target with ``replacement``."""

    id: str
    operator: str
    qualname: str
    line: int
    col: int
    end_line: int
    start: int
    end: int
    original: str
    replacement: str


@dataclass
class Generated:
    """Every mutant of a source, in deterministic order, plus what was skipped while generating."""

    mutants: list[Mutant]
    dropped_unparsable: int = 0
    skipped_main_guard: int = 0


@dataclass
class TestRun:
    """The outcome of one test command run."""

    exit_code: int | None
    timed_out: bool
    seconds: float
    lock_wait_seconds: float
    output_tail: str


@dataclass
class Outcome:
    """A mutant's classification in the report."""

    id: str
    operator: str
    qualname: str
    line: int
    col: int
    original: str
    replacement: str
    status: str
    exit_code: int | None
    seconds: float
    marked_equivalent: bool = False
    equivalent_reason: str = ""
    output_tail: str = ""


@dataclass
class RunConfig:
    """Validated inputs of ``run``."""

    root: Path
    copies: list[str]
    target: str
    workdir: str
    test_cmd: list[str]
    env: dict[str, str]
    timeout: float
    max_mutants: int
    seed: int
    lines: list[tuple[int, int]]
    operators: tuple[str, ...]
    equivalents: dict[str, str]
    lock_path: str
    lock_timeout: float
    nice: int
    killed_codes: frozenset[int]
    fail_under: float | None = None
    partial_report: Path | None = None


# --------------------------------------------------------------------------------------------------- generation


def _line_starts(source: bytes) -> list[int]:
    """Byte offset of the start of every line (ast columns are UTF-8 byte offsets)."""
    starts = [0]
    for i, b in enumerate(source):
        if b == 0x0A:
            starts.append(i + 1)
    return starts


def _is_main_guard(node: ast.AST) -> bool:
    """``if __name__ == "__main__":``"""
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    t = node.test
    return (isinstance(t.left, ast.Name) and t.left.id == "__name__" and len(t.ops) == 1
            and isinstance(t.ops[0], ast.Eq) and isinstance(t.comparators[0], ast.Constant)
            and t.comparators[0].value == "__main__")


def _annotation_name(ann: ast.expr | None) -> str | None:
    """The bare type name of a simple return annotation (``bool``, ``list[str]``, ``"dict"``), else None."""
    if ann is None:
        return None
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        return ann.value.split("[", 1)[0].strip().rsplit(".", 1)[-1]
    if isinstance(ann, ast.Subscript):
        ann = ann.value
    if isinstance(ann, ast.Name):
        return ann.id
    if isinstance(ann, ast.Attribute):
        return ann.attr
    return None


def _falsy_of_value(value: ast.expr) -> str | None:
    """The falsy literal of the same kind as a returned expression, when the kind is evident from the syntax."""
    if isinstance(value, ast.Compare) or (isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not)):
        return "False"
    if isinstance(value, ast.Constant):
        v = value.value
        if isinstance(v, bool):
            return "False"
        if isinstance(v, int):
            return "0"
        if isinstance(v, str):
            return "''"
        return None
    kinds: tuple[tuple[tuple[type, ...], str], ...] = (
        ((ast.List, ast.ListComp), "[]"), ((ast.Dict, ast.DictComp), "{}"), ((ast.Tuple,), "()"),
        ((ast.Set, ast.SetComp), "set()"), ((ast.JoinedStr,), "''"),
    )
    for types, text in kinds:
        if isinstance(value, types):
            return text
    return None


class _Collector:
    """Walks a module and records (span node, operator, replacement text, qualname) candidates."""

    def __init__(self, source: bytes) -> None:
        self.source = source
        self.starts = _line_starts(source)
        self.candidates: list[tuple[ast.AST, str, str, str]] = []
        self.scope: list[str] = []
        self.returns: list[ast.expr | None] = []
        self.skipped_main_guard = 0

    def span(self, node: ast.AST) -> tuple[int, int]:
        """Byte span of a node in the source."""
        start = self.starts[node.lineno - 1] + node.col_offset  # type: ignore[attr-defined]
        end = self.starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[attr-defined]
        return start, end

    def text(self, node: ast.AST) -> str:
        """Source text of a node."""
        start, end = self.span(node)
        return self.source[start:end].decode("utf-8")

    def add(self, node: ast.AST, operator: str, replacement: str) -> None:
        """Record one candidate mutation of ``node``."""
        self.candidates.append((node, operator, replacement, ".".join(self.scope) or "<module>"))

    def walk(self, node: ast.AST) -> None:
        """Visit ``node`` and its children, skipping places where a mutation is not meaningful."""
        if isinstance(node, ast.JoinedStr):
            return
        if _is_main_guard(node):
            self.skipped_main_guard += 1
            return
        if isinstance(node, ast.match_case):
            if node.guard is not None:
                self.walk(node.guard)
            for stmt in node.body:
                self.walk(stmt)
            return
        scoped = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        if scoped:
            self.scope.append(node.name)  # type: ignore[attr-defined]
        is_func = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        if is_func:
            self.returns.append(getattr(node, "returns", None))
        try:
            self.emit(node)
            for name, value in ast.iter_fields(node):
                if name in SKIPPED_FIELDS:
                    continue
                if isinstance(value, ast.AST):
                    self.walk(value)
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, ast.AST):
                            self.walk(item)
        finally:
            if scoped:
                self.scope.pop()
            if is_func:
                self.returns.pop()

    def emit(self, node: ast.AST) -> None:
        """Record every operator that applies to ``node`` itself."""
        if isinstance(node, ast.Compare):
            self.emit_compare(node)
        elif isinstance(node, ast.BoolOp):
            flipped = copy.deepcopy(node)
            flipped.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            self.add(node, "bool-flip", f"({ast.unparse(flipped)})")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            self.add(node, "not-remove", f"({self.text(node.operand)})")
        elif isinstance(node, ast.Constant):
            self.emit_constant(node)
        elif isinstance(node, ast.Return):
            self.emit_return(node)
        elif isinstance(node, ast.Expr):
            call = node.value.value if isinstance(node.value, ast.Await) else node.value
            if isinstance(call, ast.Call):
                self.add(node, "stmt-delete", "pass")
        elif isinstance(node, ast.Continue):
            self.add(node, "loop-flip", "break")
        elif isinstance(node, ast.Break):
            self.add(node, "loop-flip", "continue")
        elif isinstance(node, ast.Raise):
            self.add(node, "raise-remove", "pass")

    def emit_compare(self, node: ast.Compare) -> None:
        """One cmp-flip per flippable operator of a (possibly chained) comparison."""
        for i, op in enumerate(node.ops):
            flipped_type = CMP_FLIP.get(type(op))
            if flipped_type is None:
                continue
            flipped = copy.deepcopy(node)
            flipped.ops[i] = flipped_type()
            self.add(node, "cmp-flip", f"({ast.unparse(flipped)})")

    def emit_constant(self, node: ast.Constant) -> None:
        """True <-> False; int literals +1 and -1."""
        value = node.value
        if isinstance(value, bool):
            self.add(node, "const-tweak", str(not value))
        elif type(value) is int:
            for new in (value + 1, value - 1):
                self.add(node, "const-tweak", str(new) if new >= 0 else f"({new})")

    def emit_return(self, node: ast.Return) -> None:
        """``return x`` -> ``return None`` and -> ``return <falsy of the declared type or of x's kind>``."""
        value = node.value
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            return
        self.add(node, "return-none", "return None")
        declared = _annotation_name(self.returns[-1]) if self.returns else None
        falsy = FALSY_BY_TYPE_NAME.get(declared or "") or _falsy_of_value(value)
        if falsy is not None and falsy != self.text(value).strip():
            self.add(node, "return-falsy", f"return {falsy}")


def _mutant_id(operator: str, qualname: str, original: str, replacement: str, occurrence: int) -> str:
    """Stable id: independent of line numbers so an unrelated edit does not rename every mutant."""
    digest = hashlib.sha256(
        "\0".join((operator, qualname, original, replacement, str(occurrence))).encode("utf-8")
    ).hexdigest()[:10]
    return f"{operator}:{qualname}:{digest}"


def generate(source: bytes, filename: str = "<target>") -> Generated:
    """Every mutant of ``source`` in deterministic order (by span, then operator, then replacement)."""
    tree = ast.parse(source, filename=filename)
    collector = _Collector(source)
    collector.walk(tree)
    rows: list[tuple[int, int, str, str, ast.AST, str]] = []
    seen: set[tuple[int, int, str]] = set()
    for node, operator, replacement, qualname in collector.candidates:
        start, end = collector.span(node)
        key = (start, end, replacement)
        if key in seen or source[start:end].decode("utf-8") == replacement:
            continue
        seen.add(key)
        rows.append((start, end, operator, replacement, node, qualname))
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
    mutants: list[Mutant] = []
    occurrences: dict[tuple[str, str, str, str], int] = {}
    dropped = 0
    for start, end, operator, replacement, node, qualname in rows:
        mutated = source[:start] + replacement.encode("utf-8") + source[end:]
        try:
            ast.parse(mutated, filename=filename)
        except SyntaxError:
            dropped += 1
            continue
        original = source[start:end].decode("utf-8")
        key4 = (operator, qualname, original, replacement)
        occurrence = occurrences.get(key4, 0)
        occurrences[key4] = occurrence + 1
        mutants.append(Mutant(
            id=_mutant_id(operator, qualname, original, replacement, occurrence), operator=operator,
            qualname=qualname, line=node.lineno, col=node.col_offset,  # type: ignore[attr-defined]
            end_line=node.end_lineno, start=start, end=end,  # type: ignore[attr-defined]
            original=original, replacement=replacement,
        ))
    return Generated(mutants, dropped_unparsable=dropped, skipped_main_guard=collector.skipped_main_guard)


def apply_mutant(source: bytes, mutant: Mutant) -> bytes:
    """The target's bytes with one mutant spliced in."""
    return source[:mutant.start] + mutant.replacement.encode("utf-8") + source[mutant.end:]


def in_scope(mutant: Mutant, lines: Sequence[tuple[int, int]], operators: Sequence[str]) -> bool:
    """A mutant is in scope when its operator is selected and its first line is in one of the line ranges."""
    if mutant.operator not in operators:
        return False
    return not lines or any(lo <= mutant.line <= hi for lo, hi in lines)


def select(mutants: Sequence[Mutant], forced: set[str], cap: int, seed: int) -> list[Mutant]:
    """Forced ids (equivalents) plus a seeded sample of the rest, up to ``cap``, kept in generation order."""
    forced_list = [m for m in mutants if m.id in forced]
    if len(forced_list) > cap:
        raise HarnessError(f"{len(forced_list)} equivalent mutants are listed but --max-mutants is {cap}")
    rest = [m for m in mutants if m.id not in forced]
    room = cap - len(forced_list)
    chosen = rest if len(rest) <= room else random.Random(seed).sample(rest, room)
    keep = {m.id for m in forced_list} | {m.id for m in chosen}
    return [m for m in mutants if m.id in keep]


# --------------------------------------------------------------------------------------------------- equivalents


def load_equivalents(path: str | None) -> dict[str, str]:
    """``{id: reason}`` from an equivalents file; every entry needs a real written reason."""
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HarnessError(f"equivalents file {path} unreadable: {exc}") from exc
    entries = data.get("equivalents") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise HarnessError(f"equivalents file {path}: expected {{\"equivalents\": [{{\"id\", \"reason\"}}]}}")
    out: dict[str, str] = {}
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise HarnessError(f"equivalents entry {i}: needs a string id")
        reason = entry.get("reason")
        if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON_CHARS \
                or reason.strip().lower() in PLACEHOLDER_REASONS:
            raise HarnessError(f"equivalents entry {entry['id']}: needs a written reason "
                               f"(at least {MIN_REASON_CHARS} characters saying why no test can tell it apart)")
        if entry["id"] in out:
            raise HarnessError(f"equivalents entry {entry['id']} listed twice")
        out[entry["id"]] = reason.strip()
    return out


# --------------------------------------------------------------------------------------------------- running


class SuiteLock:
    """Exclusive flock on the shared suite lock, held only around one test command."""

    def __init__(self, path: str, timeout: float) -> None:
        self.path = path
        self.timeout = timeout
        self.fd: int | None = None
        self.waited = 0.0

    def __enter__(self) -> "SuiteLock":
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o666)
        began = time.monotonic()
        try:
            self._acquire()
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise
        self.waited = time.monotonic() - began
        return self

    def _acquire(self) -> None:
        """Blocking flock bounded by an alarm (a polling waiter starves behind ``flock(1)`` waiters on a busy box).
        Off the main thread, where an alarm cannot be used, it polls instead."""
        assert self.fd is not None
        if threading.current_thread() is not threading.main_thread():
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise HarnessError(f"waited over {self.timeout:.0f} s for the lock {self.path}") from None
                    time.sleep(0.2)

        def on_alarm(signum: int, frame: object) -> None:
            raise HarnessError(f"waited over {self.timeout:.0f} s for the lock {self.path}")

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


def run_tests(cfg: RunConfig, tree: Path, tmpdir: Path) -> TestRun:
    """Run the test command once in ``tree`` under nice and the suite lock; kill its process group on timeout."""
    argv = (["nice", "-n", str(cfg.nice)] if cfg.nice else []) + cfg.test_cmd
    env = dict(os.environ)
    env.update(cfg.env)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TMPDIR"] = str(tmpdir)
    with SuiteLock(cfg.lock_path, cfg.lock_timeout) as lock:
        began = time.monotonic()
        proc = subprocess.Popen(argv, cwd=tree / cfg.workdir, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=cfg.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_group(proc)
            out, _ = proc.communicate(timeout=30)
        except BaseException:
            _kill_group(proc)
            proc.communicate(timeout=30)
            raise
        seconds = time.monotonic() - began
    text = out.decode("utf-8", "replace")
    return TestRun(None if timed_out else proc.returncode, timed_out, round(seconds, 2), round(lock.waited, 2),
                   text[-OUTPUT_TAIL_CHARS:])


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    """SIGKILL the test command's whole process group (it was started in its own session)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def classify(run: TestRun, killed_codes: frozenset[int]) -> str:
    """killed / survived / timeout / error."""
    if run.timed_out:
        return "timeout"
    if run.exit_code == 0:
        return "survived"
    if run.exit_code in killed_codes:
        return "killed"
    return "error"


def _fresh_tree(snapshot: Path, scratch: Path) -> Path:
    """A new copy of the snapshot (each mutant starts from clean files, whatever the last one wrote)."""
    if scratch.exists():
        shutil.rmtree(scratch)
    shutil.copytree(snapshot, scratch, symlinks=True)
    return scratch


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_snapshot(cfg: RunConfig, snapshot: Path) -> None:
    """Copy the ``--copy`` paths of the root into the snapshot, keeping their relative layout."""
    snapshot.mkdir(parents=True, exist_ok=True)
    for rel in cfg.copies:
        src = cfg.root / rel
        dst = snapshot / rel
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True, ignore=COPY_IGNORE, dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    if not (snapshot / cfg.target).is_file():
        raise HarnessError(f"target {cfg.target} is not inside the copied paths {cfg.copies}")
    if not (snapshot / cfg.workdir).is_dir():
        raise HarnessError(f"workdir {cfg.workdir} is not inside the copied paths {cfg.copies}")


def _outcome(m: Mutant, status: str, run: TestRun, cfg: RunConfig) -> Outcome:
    marked = m.id in cfg.equivalents
    keep_tail = status in ("survived", "error", "timeout") or marked
    return Outcome(
        id=m.id, operator=m.operator, qualname=m.qualname, line=m.line, col=m.col, original=m.original,
        replacement=m.replacement, status=status, exit_code=run.exit_code, seconds=run.seconds,
        marked_equivalent=marked, equivalent_reason=cfg.equivalents.get(m.id, ""),
        output_tail=run.output_tail if keep_tail else "",
    )


def execute(cfg: RunConfig) -> dict[str, object]:
    """Generate, select, run the baseline and every selected mutant; return the report dict."""
    target_path = cfg.root / cfg.target
    sha_before = _sha256(target_path)
    source = target_path.read_bytes()
    gen = generate(source, cfg.target)
    generated_ids = {m.id for m in gen.mutants}
    stale = sorted(i for i in cfg.equivalents if i not in generated_ids)
    scoped = [m for m in gen.mutants if in_scope(m, cfg.lines, cfg.operators)]
    out_of_scope_equivalents = sorted(i for i in cfg.equivalents if i in generated_ids
                                      and i not in {m.id for m in scoped})
    chosen = select(scoped, set(cfg.equivalents) & {m.id for m in scoped}, cfg.max_mutants, cfg.seed)
    outcomes: list[Outcome] = []
    with tempfile.TemporaryDirectory(prefix="zbm-mutation-") as work_s:
        work = Path(work_s)
        snapshot = work / "snapshot"
        _make_snapshot(cfg, snapshot)
        if _sha256(snapshot / cfg.target) != sha_before:
            raise HarnessError("target changed while the snapshot was taken; run again")
        tmpdir = work / "tmp"
        tmpdir.mkdir()
        baseline = run_tests(cfg, _fresh_tree(snapshot, work / "tree"), tmpdir)
        _progress(f"baseline exit {baseline.exit_code} in {baseline.seconds} s "
                  f"(lock wait {baseline.lock_wait_seconds} s)")
        if baseline.timed_out or baseline.exit_code != 0:
            raise HarnessError(f"baseline (no mutant) is not green: exit {baseline.exit_code}, timed out "
                               f"{baseline.timed_out}; output tail:\n{baseline.output_tail}")
        lock_wait = baseline.lock_wait_seconds
        for n, m in enumerate(chosen, 1):
            tree = _fresh_tree(snapshot, work / "tree")
            (tree / cfg.target).write_bytes(apply_mutant(source, m))
            run = run_tests(cfg, tree, tmpdir)
            lock_wait += run.lock_wait_seconds
            status = classify(run, cfg.killed_codes)
            outcomes.append(_outcome(m, status, run, cfg))
            _progress(f"[{n}/{len(chosen)}] {status:8s} {m.operator:12s} {cfg.target}:{m.line} {run.seconds} s")
            if cfg.partial_report is not None:
                partial = _report(cfg, gen, scoped, chosen, outcomes, baseline, stale, out_of_scope_equivalents,
                                  sha_before, _sha256(target_path), lock_wait, complete=False)
                write_json(cfg.partial_report, partial)
    sha_after = _sha256(target_path)
    return _report(cfg, gen, scoped, chosen, outcomes, baseline, stale, out_of_scope_equivalents,
                   sha_before, sha_after, lock_wait)


def write_json(path: Path, data: dict[str, object]) -> None:
    """Write a report atomically (a reader never sees half a file)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _progress(message: str) -> None:
    print(f"mutation_harness: {message}", file=sys.stderr, flush=True)


def _report(cfg: RunConfig, gen: Generated, scoped: list[Mutant], chosen: list[Mutant], outcomes: list[Outcome],
            baseline: TestRun, stale: list[str], out_of_scope_eq: list[str], sha_before: str, sha_after: str,
            lock_wait: float, complete: bool = True) -> dict[str, object]:
    """Assemble the JSON report (deterministic apart from timings and output tails)."""
    counts = {k: 0 for k in ("killed", "survived", "timeout", "error", "equivalent")}
    violations = []
    for o in outcomes:
        if o.marked_equivalent and o.status == "survived":
            counts["equivalent"] += 1
            continue
        counts[o.status] += 1
        if o.marked_equivalent:
            violations.append({"id": o.id, "line": o.line, "status": o.status,
                               "message": "listed as equivalent but the tests did not let it survive"})
    detected = counts["killed"] + counts["timeout"]
    judged = detected + counts["survived"]
    score = round(detected / judged, 4) if judged else None
    per_operator = {op: sum(1 for m in gen.mutants if m.operator == op) for op in OPERATORS}
    failures = [f"equivalent {v['id']} (line {v['line']}) was {v['status']}" for v in violations]
    failures += [f"equivalents entry {i} matches no mutant of the current source (stale)" for i in stale]
    if cfg.fail_under is not None and (score is None or score < cfg.fail_under):
        failures.append(f"score {score} is under --fail-under {cfg.fail_under}")
    return {
        "schema": REPORT_SCHEMA, "harness_version": HARNESS_VERSION, "complete": complete,
        "python": sys.version.split()[0],
        "target": cfg.target, "target_sha256": sha_before, "target_unchanged": sha_before == sha_after,
        "root": str(cfg.root), "copies": cfg.copies, "workdir": cfg.workdir, "test_cmd": cfg.test_cmd,
        "env": cfg.env, "timeout_seconds": cfg.timeout, "nice": cfg.nice, "lock": cfg.lock_path,
        "killed_codes": sorted(cfg.killed_codes), "lines": [list(r) for r in cfg.lines],
        "operators": list(cfg.operators), "seed": cfg.seed, "max_mutants": cfg.max_mutants,
        "generated_total": len(gen.mutants), "generated_per_operator": per_operator,
        "dropped_unparsable": gen.dropped_unparsable, "skipped_main_guard_blocks": gen.skipped_main_guard,
        "in_scope_total": len(scoped), "selected_total": len(chosen), "sampled": len(chosen) < len(scoped),
        "baseline": {"exit_code": baseline.exit_code, "seconds": baseline.seconds},
        "lock_wait_seconds": round(lock_wait, 2), "counts": counts, "score": score,
        "equivalents_listed": len(cfg.equivalents), "equivalence_violations": violations,
        "stale_equivalents": stale, "out_of_scope_equivalents": out_of_scope_eq,
        "failures": failures, "results": [asdict(o) for o in outcomes],
    }


def summarize(report: dict[str, object]) -> str:
    """Human summary: counts, then file:line and operator for every survivor and every non-kill."""
    c = report["counts"]
    assert isinstance(c, dict)
    lines = [
        f"mutation_harness {report['harness_version']}: {report['target']} (sha256 {str(report['target_sha256'])[:12]},"
        f" unchanged after run: {report['target_unchanged']})",
        f"  generated {report['generated_total']} mutants {report['generated_per_operator']}",
        f"  in scope {report['in_scope_total']}, selected {report['selected_total']} (cap {report['max_mutants']},"
        f" seed {report['seed']}, sampled {report['sampled']}); dropped unparsable {report['dropped_unparsable']}",
        f"  baseline exit {report['baseline']['exit_code']} in {report['baseline']['seconds']} s;"  # type: ignore
        f" lock wait {report['lock_wait_seconds']} s",
        f"  killed {c['killed']}  survived {c['survived']}  timeout {c['timeout']}  error {c['error']}"
        f"  equivalent {c['equivalent']}  score {report['score']}",
    ]
    results = report["results"]
    assert isinstance(results, list)
    for r in results:
        if r["status"] == "killed" and not r["marked_equivalent"]:
            continue
        if r["status"] == "survived" and r["marked_equivalent"]:
            tag = "EQUIVALENT"
        else:
            tag = r["status"].upper()
        orig = " ".join(str(r["original"]).split())[:90]
        lines.append(f"{tag} {report['target']}:{r['line']} {r['operator']} `{orig}` -> `{r['replacement']}`"
                     f"  [{r['id']}]")
    for failure in report["failures"]:  # type: ignore[attr-defined]
        lines.append(f"FAIL {failure}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------- CLI


def _parse_lines(values: Sequence[str]) -> list[tuple[int, int]]:
    out = []
    for v in values:
        lo_s, _, hi_s = v.partition("-")
        try:
            lo, hi = int(lo_s), int(hi_s or lo_s)
        except ValueError:
            raise HarnessError(f"--lines {v!r}: expected N or N-M") from None
        if lo < 1 or hi < lo:
            raise HarnessError(f"--lines {v!r}: expected 1 <= N <= M")
        out.append((lo, hi))
    return out


def _inside(root: Path, rel: str, what: str) -> str:
    """``rel`` must be a relative path that stays under ``root``."""
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise HarnessError(f"{what} {rel!r} must be relative to --root and stay inside it")
    if not (root / p).exists():
        raise HarnessError(f"{what} {rel!r} does not exist under {root}")
    return p.as_posix()


def build_config(a: argparse.Namespace) -> RunConfig:
    """Validate ``run`` arguments into a RunConfig."""
    root = Path(a.root).resolve()
    if not root.is_dir():
        raise HarnessError(f"--root {a.root} is not a directory")
    copies = [_inside(root, c, "--copy") for c in (a.copy or ["."])]
    env: dict[str, str] = {}
    for item in a.env or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise HarnessError(f"--env {item!r}: expected KEY=VALUE")
        env[key] = value
    ops = tuple(a.operators.split(",")) if a.operators else OPERATORS
    unknown = [o for o in ops if o not in OPERATORS]
    if unknown:
        raise HarnessError(f"unknown operators {unknown}; known: {list(OPERATORS)}")
    try:
        codes = frozenset(int(x) for x in a.killed_codes.split(","))
    except ValueError:
        raise HarnessError("--killed-codes: expected comma-separated integers") from None
    if 0 in codes:
        raise HarnessError("--killed-codes cannot include 0 (exit 0 means the tests passed)")
    if a.timeout <= 0 or a.max_mutants < 1:
        raise HarnessError("--timeout must be > 0 and --max-mutants >= 1")
    test_cmd = shlex.split(a.test_cmd)
    if not test_cmd:
        raise HarnessError("--test-cmd is empty")
    return RunConfig(
        root=root, copies=copies, target=_inside(root, a.target, "--target"),
        workdir=_inside(root, a.workdir, "--workdir"), test_cmd=test_cmd, env=env, timeout=a.timeout,
        max_mutants=a.max_mutants, seed=a.seed, lines=_parse_lines(a.lines or []), operators=ops,
        equivalents=load_equivalents(a.equivalents), lock_path=a.lock, lock_timeout=a.lock_timeout,
        nice=a.nice, killed_codes=codes, fail_under=a.fail_under,
        partial_report=Path(a.report + ".partial") if a.report else None,
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="print every mutant of a target as JSON lines (no tests run)")
    ls.add_argument("--root", default=".")
    ls.add_argument("--target", required=True)
    ls.add_argument("--lines", action="append", help="N or N-M (repeatable): only mutants starting there")
    ls.add_argument("--operators", help=f"comma list from {','.join(OPERATORS)}")
    run = sub.add_parser("run", help="run the baseline and the selected mutants; write the report")
    run.add_argument("--root", default=".", help="tree the paths below are relative to (never edited)")
    run.add_argument("--copy", action="append", help="path under --root to copy (repeatable; default all)")
    run.add_argument("--target", required=True, help="the module to mutate, relative to --root")
    run.add_argument("--workdir", default=".", help="directory the test command runs in, relative to --root")
    run.add_argument("--test-cmd", required=True, help="test command (split with shlex, no shell)")
    run.add_argument("--env", action="append", help="KEY=VALUE for the test command (repeatable)")
    run.add_argument("--timeout", type=float, required=True, help="seconds per mutant run")
    run.add_argument("--max-mutants", type=int, default=200)
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--lines", action="append", help="N or N-M (repeatable): only mutants starting there")
    run.add_argument("--operators", help=f"comma list from {','.join(OPERATORS)}")
    run.add_argument("--equivalents", help="JSON file of equivalent mutants with reasons")
    run.add_argument("--report", help="write the JSON report here (<report>.partial is kept up to date while running)")
    run.add_argument("--summary", help="write the human summary here (it is also printed)")
    run.add_argument("--lock", default=DEFAULT_LOCK)
    run.add_argument("--lock-timeout", type=float, default=7200.0)
    run.add_argument("--nice", type=int, default=10)
    run.add_argument("--killed-codes", default="1,2")
    run.add_argument("--fail-under", type=float)
    return p


def _cmd_list(a: argparse.Namespace) -> int:
    root = Path(a.root).resolve()
    target = _inside(root, a.target, "--target")
    gen = generate((root / target).read_bytes(), target)
    ops = tuple(a.operators.split(",")) if a.operators else OPERATORS
    lines = _parse_lines(a.lines or [])
    for m in gen.mutants:
        if in_scope(m, lines, ops):
            print(json.dumps({"id": m.id, "operator": m.operator, "line": m.line, "qualname": m.qualname,
                              "original": m.original, "replacement": m.replacement}, sort_keys=True))
    print(f"mutation_harness: {len(gen.mutants)} mutants, dropped unparsable {gen.dropped_unparsable}",
          file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint; returns the exit code (0 ran clean, 1 a check failed, 2 could not run)."""
    a = _parser().parse_args(argv)
    try:
        if a.cmd == "list":
            return _cmd_list(a)
        cfg = build_config(a)
        report = execute(cfg)
    except HarnessError as exc:
        print(f"mutation_harness: cannot run: {exc}", file=sys.stderr)
        return 2
    text = summarize(report)
    if a.report:
        write_json(Path(a.report), report)
        Path(a.report + ".partial").unlink(missing_ok=True)
    if a.summary:
        Path(a.summary).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
