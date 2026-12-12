"""Rule tests for devtools/preflight.py (falcon doctrine section 3, automated).

Written before the implementation (falcon section 1). Each rule below is a property the pre-check must keep:
- the mutation bar: 0.80 for money modules, 0.70 for every other listed module, money for anything unlisted;
  raw and equivalents-removed scores are both reported; below the bar fails;
- every check can fail (one test plants a failure in each check at once and expects every exit bit);
- the report is deterministic (two runs on the same refs write the same bytes);
- non-boolean values are refused where a boolean is expected (C1);
- every command runs under the shared suite lock with a bounded wait (C3), and a lock it cannot get is a failure,
  never a silent pass.

The tests use small throwaway git repositories and stand-in tools (a fake mutation harness, fake ruff, fake code
harness, fake gitleaks) so they run in seconds and are deterministic; the pinned real tools are exercised in
docs/rr/preflight.md's dogfood run. Run: python3 -m pytest -q -p no:cacheprovider devtools/test_preflight.py
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("preflight", HERE / "preflight.py")
pf = importlib.util.module_from_spec(_SPEC)
sys.modules["preflight"] = pf
_SPEC.loader.exec_module(pf)

PY = sys.executable
GIT_TIMEOUT = 60

# ------------------------------------------------------------------------------------------------ fixtures

FAKE_HARNESS = textwrap.dedent('''
    """Stand-in for devtools/mutation_harness.py: reads <root>/<target>.fakemut.json (counts, exit code) and writes a
    report in the harness's schema, recording the arguments it was given."""
    import json, sys
    from pathlib import Path
    args = sys.argv[1:]
    assert args[0] == "run", args
    def val(flag):
        return [args[i + 1] for i, a in enumerate(args) if a == flag]
    root, target = Path(val("--root")[0]), val("--target")[0]
    ctl = json.loads((root / (target + ".fakemut.json")).read_text())
    eqs = {}
    if val("--equivalents"):
        eqs = {e["id"]: e["reason"] for e in json.loads(Path(val("--equivalents")[0]).read_text())["equivalents"]}
    results = []
    for status, n in sorted(ctl["statuses"].items()):
        for i in range(n):
            rid = f"op:{status}:{i}"
            results.append({"id": rid, "line": 1, "col": 0, "operator": "cmp-flip", "original": "a", "replacement": "b",
                            "status": status, "marked_equivalent": rid in eqs, "exit_code": 0})
    counts = {k: 0 for k in ("killed", "survived", "timeout", "error", "equivalent")}
    for r in results:
        counts["equivalent" if (r["marked_equivalent"] and r["status"] == "survived") else r["status"]] += 1
    det = counts["killed"] + counts["timeout"]
    judged = det + counts["survived"]
    report = {"schema": "zbm-mutation-report/1", "complete": True, "target": target,
              "target_unchanged": ctl.get("target_unchanged", True), "counts": counts,
              "score": round(det / judged, 4) if judged else None, "failures": ctl.get("failures", []),
              "seed": int(val("--seed")[0]), "max_mutants": int(val("--max-mutants")[0]),
              "lines": [[int(x) for x in v.split("-")] for v in val("--lines")], "results": results,
              "selected_total": len(results), "in_scope_total": len(results),
              "argv_seen": {"lock": val("--lock"), "copy": val("--copy"), "workdir": val("--workdir"),
                            "test_cmd": val("--test-cmd")}}
    Path(val("--report")[0]).write_text(json.dumps(report))
    sys.exit(ctl.get("exit", 0))
''')

FAKE_RUFF = textwrap.dedent('''
    import sys
    from pathlib import Path
    bad = [p for p in sys.argv[1:] if not p.startswith("-") and Path(p).is_file() and "LINTBAD" in Path(p).read_text()]
    for p in bad:
        print(f"{p}:1:1: F401 planted lint finding")
    sys.exit(1 if bad else 0)
''')

FAKE_CODE_HARNESS = textwrap.dedent('''
    import sys
    from pathlib import Path
    args = sys.argv[1:]
    repo = Path(args[args.index("--repo") + 1])
    assert "--strict-allowlist" in args and "--base" in args and "--allowlist" in args, args
    bad = [p for p in repo.rglob("*.py") if "HARNESSBAD" in p.read_text()]
    for p in bad:
        print(f"HYGIENE M9-shell {p.relative_to(repo)}:1: planted")
    sys.exit(1 if bad else 0)
''')

FAKE_GITLEAKS = textwrap.dedent('''
    import sys
    from pathlib import Path
    args = sys.argv[1:]
    if args[0] == "dir":
        tree = Path(args[-1])
        hits = [p for p in tree.rglob("*") if p.is_file() and ".git" not in p.parts and b"FAKESECRET" in p.read_bytes()]
        sys.exit(1 if hits else 0)
    sys.exit(0)
''')

CALC_BASE = 'def add(a, b):\n    return a + b\n'
CALC_HEAD = CALC_BASE + '\n\ndef cap(x, limit):\n    if x > limit:\n        return limit\n    return x\n'
TEST_CALC = textwrap.dedent('''
    import pytest
    import calc

    def test_add():
        assert calc.add(1, 2) == 3

    @pytest.mark.switch_off_parity
    def test_parity_cap():
        assert calc.cap(5, 3) == 3
''')


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          timeout=GIT_TIMEOUT).stdout.strip()


def write(root: Path, files: dict[str, str | None]) -> None:
    for rel, content in files.items():
        p = root / rel
        if content is None:
            p.unlink(missing_ok=True)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


class Fixture:
    """A throwaway repo: base commit, head commit, stand-in tools, lane file, lock path, output dir."""

    def __init__(self, tmp: Path, head_extra: dict[str, str | None] | None = None,
                 fakemut: dict | None = None) -> None:
        self.tmp = tmp
        self.repo = tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "test")
        git(self.repo, "config", "commit.gpgsign", "false")
        write(self.repo, {"services/demo-py/src/calc.py": CALC_BASE,
                          "services/demo-py/tests/test_calc.py": TEST_CALC, "README.md": "demo\n"})
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        head = {"services/demo-py/src/calc.py": CALC_HEAD,
                "services/demo-py/src/calc.py.fakemut.json": json.dumps(
                    fakemut or {"statuses": {"killed": 9, "survived": 1}})}
        head.update(head_extra or {})
        write(self.repo, head)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "head")
        self.head = git(self.repo, "rev-parse", "HEAD")
        tools = tmp / "tools"
        tools.mkdir()
        write(tools, {"harness.py": FAKE_HARNESS, "ruff.py": FAKE_RUFF, "gitleaks.py": FAKE_GITLEAKS,
                      "code/modern_code_check.py": FAKE_CODE_HARNESS})
        self.tools = tools
        self.lane = tmp / "lane.json"
        self.lane.write_text(json.dumps({"mutation": {"services/demo-py/src/calc.py": {
            "tests": ["tests/test_calc.py"]}}}))
        self.bars = tmp / "bars.json"
        self.bars.write_text(json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": [
            {"path": "services/demo-py/src/calc.py", "reason": "demo arithmetic, touches no dollar figure"}]}))
        self.lock = tmp / "suite.lock"
        self.out = tmp / "out"

    def argv(self, *extra: str, gitleaks: str = "none") -> list[str]:
        return ["--repo", str(self.repo), "--base", self.base, "--head", self.head, "--out", str(self.out),
                "--lock", str(self.lock), "--lock-timeout", "20", "--lane", str(self.lane),
                "--bars", str(self.bars),
                "--harness", str(self.tools / "harness.py"), "--code-harness-dir", str(self.tools / "code"),
                "--allow-unpinned", "--ruff", f"{PY} {self.tools / 'ruff.py'}",
                "--gitleaks", gitleaks if gitleaks != "fake" else f"{PY} {self.tools / 'gitleaks.py'}",
                *extra]

    def run(self, *extra: str, gitleaks: str = "none") -> tuple[int, dict]:
        code = pf.main(self.argv(*extra, gitleaks=gitleaks))
        report = json.loads((self.out / "preflight-report.json").read_text())
        assert bool(code & pf.EXIT_INCOMPLETE) == (not report["complete"]), (code, report["incomplete_reasons"])
        return code & ~pf.EXIT_INCOMPLETE, report


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="pf-test-")
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()


# ------------------------------------------------------------------------------------------------ bars


class TestBars(TmpCase):
    def cfg(self, money=(), other=()):
        p = self.tmp / "b.json"
        p.write_text(json.dumps({"schema": "zbm-preflight-bars/1",
                                 "money": [{"path": m, "reason": "computes a dollar figure here"} for m in money],
                                 "other": [{"path": o, "reason": "touches no dollar figure at all"} for o in other]}))
        return pf.load_bars(p)

    def test_bar_values_are_fixed(self):
        self.assertEqual(pf.BAR_MONEY, 0.80)
        self.assertEqual(pf.BAR_OTHER, 0.70)

    def test_money_listed(self):
        kind, bar, _ = pf.classify(self.cfg(money=["services/a-py/src/x.py"]), "services/a-py/src/x.py")
        self.assertEqual((kind, bar), ("money", 0.80))

    def test_other_listed(self):
        kind, bar, _ = pf.classify(self.cfg(other=["devtools/tool.py"]), "devtools/tool.py")
        self.assertEqual((kind, bar), ("other", 0.70))

    def test_unknown_defaults_to_money(self):
        kind, bar, why = pf.classify(self.cfg(other=["devtools/tool.py"]), "devtools/other.py")
        self.assertEqual((kind, bar), ("money", 0.80))
        self.assertIn("unlisted", why)

    def test_listed_in_both_is_money(self):
        cfg = self.cfg(money=["services/*/src/ledger*.py"], other=["services/a-py/src/ledger_view.py"])
        self.assertEqual(pf.classify(cfg, "services/a-py/src/ledger_view.py")[0], "money")

    def test_glob(self):
        cfg = self.cfg(other=["devtools/*.py"])
        self.assertEqual(pf.classify(cfg, "devtools/x.py")[0], "other")
        self.assertEqual(pf.classify(cfg, "services/x.py")[0], "money")

    def test_entry_needs_reason(self):
        p = self.tmp / "b.json"
        p.write_text(json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": [{"path": "a.py"}]}))
        with self.assertRaises(pf.UsageError):
            pf.load_bars(p)

    def test_unknown_keys_refused(self):
        p = self.tmp / "b.json"
        p.write_text(json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": [], "bar_money": 0.5}))
        with self.assertRaises(pf.UsageError):
            pf.load_bars(p)

    def test_checked_in_config_loads_and_lists_preflight_as_other(self):
        cfg = pf.load_bars(HERE / "preflight_money_modules.json")
        self.assertEqual(pf.classify(cfg, "devtools/preflight.py")[0], "other")
        self.assertEqual(pf.classify(cfg, "services/finance-py/src/anything_new.py")[0], "money")


# ------------------------------------------------------------------------------------------------ diff parsing


class TestDiff(unittest.TestCase):
    DIFF = textwrap.dedent('''\
        diff --git a/x.py b/x.py
        index 1..2 100644
        --- a/x.py
        +++ b/x.py
        @@ -3,0 +4,2 @@ def f():
        +    a = 1
        +    b = 2
        @@ -10 +12 @@ def g():
        -    return 1
        +    return 2
        @@ -20,3 +22,0 @@ def h():
        -    x
        -    y
        -    z
        diff --git a/y.py b/y.py
        --- a/y.py
        +++ b/y.py
        @@ -0,0 +1,3 @@
        +a
        +b
        +c
        ''')

    def test_ranges(self):
        got = pf.parse_changed_lines(self.DIFF)
        self.assertEqual(got["x.py"], [(4, 5), (12, 12), (22, 22)])
        self.assertEqual(got["y.py"], [(1, 3)])

    def test_path_with_spaces_and_tab(self):
        d = "--- a/my file.py\t\n+++ b/my file.py\t\n@@ -1 +1 @@\n-a\n+b\n"
        self.assertEqual(pf.parse_changed_lines(d), {"my file.py": [(1, 1)]})

    def test_merge_adjacent(self):
        self.assertEqual(pf.merge_ranges([(5, 6), (1, 2), (3, 3), (9, 9)]), [(1, 3), (5, 6), (9, 9)])

    def test_pure_deletion_at_top(self):
        d = "--- a/z.py\n+++ b/z.py\n@@ -1,2 +0,0 @@\n-a\n-b\n"
        self.assertEqual(pf.parse_changed_lines(d)["z.py"], [(1, 1)])

    def test_test_paths(self):
        for p in ("services/a-py/tests/test_x.py", "devtools/test_preflight.py", "a/conftest.py", "a/x_test.py",
                  "fixtures/a.py"):
            self.assertTrue(pf.is_test_path(p), p)
        for p in ("services/a-py/src/x.py", "devtools/preflight.py", "devtools/testing_tools.py"):
            self.assertFalse(pf.is_test_path(p), p)


# ------------------------------------------------------------------------------------------------ scoring


class TestScore(unittest.TestCase):
    def rep(self, killed=0, survived=0, timeout=0, error=0, equivalent=0, failures=(), complete=True,
            unchanged=True):
        counts = {"killed": killed, "survived": survived, "timeout": timeout, "error": error,
                  "equivalent": equivalent}
        det = killed + timeout
        judged = det + survived
        return {"counts": counts, "score": round(det / judged, 4) if judged else None, "failures": list(failures),
                "complete": complete, "target_unchanged": unchanged, "results": []}

    def test_raw_and_adjusted(self):
        s = pf.score_module(self.rep(killed=14, survived=2, equivalent=2), harness_exit=0, bar=0.80)
        self.assertEqual(s["score_raw"], 0.7778)
        self.assertEqual(s["score_without_equivalents"], 0.875)
        self.assertEqual(s["status"], "pass")

    def test_below_bar_fails(self):
        s = pf.score_module(self.rep(killed=7, survived=3), harness_exit=0, bar=0.80)
        self.assertEqual(s["status"], "fail")
        self.assertTrue(any("below the bar" in r for r in s["reasons"]))

    def test_at_bar_passes(self):
        self.assertEqual(pf.score_module(self.rep(killed=8, survived=2), 0, 0.80)["status"], "pass")
        self.assertEqual(pf.score_module(self.rep(killed=7, survived=3), 0, 0.70)["status"], "pass")

    def test_raw_below_bar_but_adjusted_above_passes(self):
        s = pf.score_module(self.rep(killed=12, survived=3, equivalent=3), 0, 0.80)
        self.assertLess(s["score_raw"], 0.80)
        self.assertEqual(s["status"], "pass")

    def test_error_mutants_fail(self):
        s = pf.score_module(self.rep(killed=10, error=1), 0, 0.80)
        self.assertEqual(s["status"], "fail")

    def test_harness_failure_fails(self):
        s = pf.score_module(self.rep(killed=10, failures=["equivalent x was killed"]), 1, 0.80)
        self.assertEqual(s["status"], "fail")

    def test_incomplete_or_changed_target_fails(self):
        self.assertEqual(pf.score_module(self.rep(killed=10, complete=False), 0, 0.80)["status"], "fail")
        self.assertEqual(pf.score_module(self.rep(killed=10, unchanged=False), 0, 0.80)["status"], "fail")

    def test_rounding_to_four_places(self):
        s = pf.score_module(self.rep(killed=2, survived=1), 0, 0.80)
        self.assertEqual((s["score_raw"], s["score_without_equivalents"]), (0.6667, 0.6667))
        s = pf.score_module(self.rep(killed=2, survived=0, equivalent=1), 0, 0.80)
        self.assertEqual(s["score_raw"], 0.6667)

    def test_harness_failure_text_is_reported(self):
        s = pf.score_module(self.rep(killed=10, failures=["equivalent x was killed"]), 1, 0.80)
        self.assertIn("equivalent x was killed", s["reasons"][0])
        s = pf.score_module(self.rep(killed=10), 2, 0.80)
        self.assertIn("see output", s["reasons"][0])

    def test_not_killed_lists_real_survivors_only(self):
        rep = self.rep(killed=1, survived=1, equivalent=1)
        rep["results"] = [
            {"id": "k", "status": "killed", "marked_equivalent": False, "line": 1},
            {"id": "s", "status": "survived", "marked_equivalent": False, "line": 2},
            {"id": "e", "status": "survived", "marked_equivalent": True, "line": 3},
            {"id": "t", "status": "timeout", "marked_equivalent": False, "line": 4},
        ]
        self.assertEqual([r["id"] for r in pf.score_module(rep, 0, 0.7)["not_killed"]], ["s", "t"])

    def test_no_mutants_on_changed_lines(self):
        s = pf.score_module(self.rep(), 0, 0.80)
        self.assertEqual(s["status"], "no-mutants")
        self.assertIsNone(s["score_raw"])


# ------------------------------------------------------------------------------------------------ inputs


class TestInputs(TmpCase):
    def test_strict_bool(self):
        self.assertIs(pf.strict_bool(True, "x"), True)
        self.assertIs(pf.strict_bool(False, "x"), False)
        for bad in ("false", "true", 0, 1, "", None, [], "no"):
            with self.assertRaises(pf.UsageError, msg=repr(bad)):
                pf.strict_bool(bad, "x")

    def test_yaml_and_json(self):
        (self.tmp / "a.yaml").write_text("claims:\n  - id: c1\n")
        (self.tmp / "a.json").write_text('{"claims": [{"id": "c1"}]}')
        self.assertEqual(pf.load_structured(self.tmp / "a.yaml"), pf.load_structured(self.tmp / "a.json"))
        (self.tmp / "a.txt").write_text("{}")
        with self.assertRaises(pf.UsageError):
            pf.load_structured(self.tmp / "a.txt")

    def test_yaml_is_safe_loaded(self):
        (self.tmp / "evil.yaml").write_text("a: !!python/object/apply:os.system ['true']\n")
        with self.assertRaises(pf.UsageError):
            pf.load_structured(self.tmp / "evil.yaml")

    def test_equivalents(self):
        p = self.tmp / "eq.json"
        p.write_text(json.dumps({"equivalents": [
            {"module": "a.py", "id": "cmp-flip:f:1", "reason": "x < 0 and x <= 0 agree: x is never 0 here"}]}))
        self.assertEqual(pf.load_equivalents(p),
                         {"a.py": {"cmp-flip:f:1": "x < 0 and x <= 0 agree: x is never 0 here"}})

    def test_equivalent_needs_real_reason(self):
        p = self.tmp / "eq.json"
        for reason in ("equivalent", "", "short", None):
            p.write_text(json.dumps({"equivalents": [{"module": "a.py", "id": "i", "reason": reason}]}))
            with self.assertRaises(pf.UsageError, msg=repr(reason)):
                pf.load_equivalents(p)

    def test_equivalent_duplicate_refused(self):
        p = self.tmp / "eq.json"
        e = {"module": "a.py", "id": "i", "reason": "never observable: the value is overwritten"}
        p.write_text(json.dumps({"equivalents": [e, e]}))
        with self.assertRaises(pf.UsageError):
            pf.load_equivalents(p)

    def test_expect(self):
        ok, _ = pf.check_expect({"exit": 0, "stdout": "3"}, 0, "3\n")
        self.assertTrue(ok)
        self.assertFalse(pf.check_expect({"exit": 0, "stdout": "3"}, 0, "4\n")[0])
        self.assertFalse(pf.check_expect({"exit": 0, "stdout": "3"}, 1, "3\n")[0])
        self.assertTrue(pf.check_expect({"contains": ["a", "b"]}, 0, "xaxbx")[0])
        self.assertFalse(pf.check_expect({"contains": ["a", "q"]}, 0, "xaxbx")[0])
        self.assertTrue(pf.check_expect({"regex": r"^score 0\.9\d$"}, 0, "score 0.93\n")[0])
        self.assertFalse(pf.check_expect({"regex": r"^score 0\.9\d$"}, 0, "score 0.73\n")[0])

    def test_expect_needs_an_output_criterion(self):
        with self.assertRaises(pf.UsageError):
            pf.validate_expect({"exit": 0}, "c1")
        with self.assertRaises(pf.UsageError):
            pf.validate_expect({"exit": "0", "stdout": "x"}, "c1")

    def test_exit_codes_one_per_kind(self):
        codes = [pf.EXIT_BITS[k] for k in pf.KINDS]
        self.assertEqual(len(set(codes)), len(codes))
        for c in codes:
            self.assertEqual(c & (c - 1), 0, "each kind is its own bit")
            self.assertNotIn(c, (0, 1, pf.EXIT_USAGE))
        self.assertEqual(pf.exit_code_for([]), 0)
        self.assertEqual(pf.exit_code_for(["mutation", "claims"]), pf.EXIT_BITS["mutation"] | pf.EXIT_BITS["claims"])
        self.assertLess(pf.exit_code_for(list(pf.KINDS)), 256)


# ------------------------------------------------------------------------------------------------ documented values


class TestDocumentedValues(TmpCase):
    """C5: the defaults, bounds and codes docs/rr/preflight.md states are the ones the script uses."""

    def test_codes_and_pins(self):
        self.assertEqual(pf.EXIT_USAGE, 2)
        self.assertEqual(pf.EXIT_BITS, {"mutation": 4, "lint": 8, "repro": 16, "claims": 32, "parity": 64})
        self.assertEqual((pf.MUTATION_SEED, pf.MUTATION_CAP), (1, 40))
        self.assertEqual(pf.OUTPUT_TAIL_CHARS, 2000)
        self.assertEqual(pf.MIN_REASON_CHARS, 20)
        self.assertEqual(pf.PARITY_MARKER, "switch_off_parity")
        self.assertEqual(pf.RUFF_DEFAULT, "uvx ruff@0.15.11")
        self.assertEqual(pf.RUFF_ARGS, ("check", "--select", "E,F,W", "--ignore", "E741", "--line-length", "120"))

    def test_cli_defaults(self):
        a = pf.parser().parse_args(["--base", "b", "--head", "h"])
        self.assertEqual((a.lock, a.lock_timeout, a.nice, a.gitleaks, a.lock_scope, a.repo),
                         ("/tmp/zbm-suite.lock", 7200.0, 10, "auto", "per-command", "."))

    def test_tail(self):
        self.assertEqual(pf.tail("ab"), "ab")
        self.assertEqual(pf.tail("a" * 3000 + "z" * 2000), "z" * 2000)

    def test_lock_timeout_must_be_positive(self):
        for bad in ("0", "-1"):
            self.assertEqual(pf.main(["--base", "x", "--head", "y", "--lock-timeout", bad]), pf.EXIT_USAGE)

    def test_lane_defaults(self):
        lane = pf.load_lane(None)
        self.assertEqual((lane.parity_paths, lane.parity_require, lane.parity_timeout), (None, False, 1800))
        p = self.tmp / "lane.json"
        p.write_text(json.dumps({"mutation": {}, "parity": {}}))
        lane = pf.load_lane(p)
        self.assertEqual((lane.parity_paths, lane.parity_require, lane.parity_timeout), (None, False, 1800))
        spec = pf.module_spec("services/a-py/src/x.py", {"tests": ["tests/test_x.py"]})
        self.assertEqual((spec.workdir, spec.copy, spec.env, spec.deselect, spec.timeout, spec.deadline),
                         ("services/a-py", ["services/a-py"], {"PYTHONPATH": "src:tests"}, [], 300, 7200))
        spec = pf.module_spec("devtools/tool.py", {"tests": ["devtools/test_tool.py"]})
        self.assertEqual((spec.workdir, spec.copy, spec.env), (".", ["devtools"], {}))

    def bound(self, make, lo, hi):
        """make(value) must accept lo and hi and refuse lo - 1, hi + 1, True and a string."""
        make(lo)
        make(hi)
        for bad in (lo - 1, hi + 1, True, str(lo)):
            with self.assertRaises(pf.UsageError, msg=repr(bad)):
                make(bad)

    def test_bounds(self):
        p = self.tmp / "f.json"

        def lane_parity(v):
            p.write_text(json.dumps({"parity": {"timeout": v}}))
            pf.load_lane(p)

        def spec(key):
            return lambda v: pf.module_spec("a.py", {"tests": ["t.py"], key: v})

        def repro(key):
            def make(v):
                p.write_text(json.dumps({"repros": [{"id": "r", "cmd": "true", "marker": "M", key: v}]}))
                pf.load_markers(p)
            return make

        def claim_timeout(v):
            p.write_text(json.dumps({"claims": [{"id": "c", "cmd": "true", "expect": {"stdout": "x"}, "timeout": v}]}))
            pf.load_claims(p)

        self.bound(lane_parity, 10, 14400)
        self.bound(spec("timeout"), 5, 7200)
        self.bound(spec("deadline"), 30, 86400)
        self.bound(repro("timeout"), 1, 7200)
        self.bound(repro("expect_exit"), 0, 255)
        self.bound(claim_timeout, 1, 7200)
        self.bound(lambda v: pf.validate_expect({"exit": v, "stdout": "x"}, "c"), 0, 255)

    def test_marker_and_claim_defaults(self):
        p = self.tmp / "m.json"
        p.write_text(json.dumps({"repros": [{"id": "r", "cmd": "python3 x.py", "marker": "M"}]}))
        self.assertEqual(pf.load_markers(p), [{"id": "r", "cmd": ["python3", "x.py"], "marker": "M", "cwd": "tree",
                                               "timeout": 600, "expect_exit": None}])
        c = self.tmp / "c.json"
        c.write_text(json.dumps({"claims": [{"id": "c", "cmd": ["a"], "expect": {"stdout": "x"}}]}))
        got = pf.load_claims(c)[0]
        self.assertEqual((got["timeout"], got["can_fail"], got["expect"]), (600, None, {"stdout": "x"}))

    def test_duplicate_ids_refused(self):
        p = self.tmp / "m.json"
        p.write_text(json.dumps({"repros": [{"id": "r", "cmd": "a", "marker": "M"}] * 2}))
        with self.assertRaises(pf.UsageError):
            pf.load_markers(p)
        c = self.tmp / "c.json"
        c.write_text(json.dumps({"claims": [{"id": "c", "cmd": "a", "expect": {"stdout": "x"}}] * 2}))
        with self.assertRaises(pf.UsageError):
            pf.load_claims(c)

    def test_reason_length_edge(self):
        p = self.tmp / "eq.json"
        p.write_text(json.dumps({"equivalents": [{"module": "a.py", "id": "i", "reason": "r" * 20}]}))
        pf.load_equivalents(p)
        p.write_text(json.dumps({"equivalents": [{"module": "a.py", "id": "i", "reason": "r" * 19}]}))
        with self.assertRaises(pf.UsageError):
            pf.load_equivalents(p)

    def test_suite_lock_restores_the_alarm_handler(self):
        def mine(signum, frame):
            return None
        previous = signal.signal(signal.SIGALRM, mine)
        try:
            with pf.SuiteLock(str(self.tmp / "l.lock"), 5):
                pass
            self.assertIs(signal.getsignal(signal.SIGALRM), mine)
        finally:
            signal.signal(signal.SIGALRM, previous)

    def test_remove_tree_falls_back_when_git_cannot(self):
        fx = Fixture(self.tmp)
        plain = self.tmp / "not-a-worktree"
        (plain / "sub").mkdir(parents=True)
        ctx = types.SimpleNamespace(repo=fx.repo, trees=[plain])
        pf.remove_tree(ctx, plain)
        self.assertFalse(plain.exists())
        self.assertEqual(ctx.trees, [])


# ------------------------------------------------------------------------------------------------ end to end


class TestEndToEnd(TmpCase):
    def test_clean_run_passes(self):
        fx = Fixture(self.tmp)
        code, rep = fx.run()
        self.assertEqual(code, 0, json.dumps(rep, indent=1))
        self.assertEqual(rep["head"], fx.head)
        self.assertEqual(rep["checks"]["mutation"]["status"], "pass")
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertEqual(mod["kind"], "other")
        self.assertEqual(mod["bar"], 0.70)
        self.assertEqual(mod["score_without_equivalents"], 0.9)
        self.assertEqual(mod["harness"]["seed"], 1)
        self.assertEqual(mod["harness"]["max_mutants"], 40)
        self.assertEqual(mod["lines"], [[3, 8]])
        self.assertEqual(rep["checks"]["lint"]["gitleaks"]["status"], "deferred to CI")
        self.assertEqual(rep["checks"]["parity"]["status"], "pass")
        self.assertFalse(rep["complete"], "a stand-in harness never makes a hand-back-valid report")
        md = (fx.out / "preflight-report.md").read_text()
        self.assertIn("deferred to CI", md)
        self.assertIn("NOT VALID FOR HAND-BACK", md)

    def test_lock_and_mutation_arguments(self):
        fx = Fixture(self.tmp)
        _, rep = fx.run()
        argv = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]["harness_argv"]

        def val(flag):
            return [argv[i + 1] for i, a in enumerate(argv) if a == flag]
        self.assertEqual(val("--lock"), [str(fx.lock)])
        self.assertEqual(val("--workdir"), ["services/demo-py"])
        self.assertEqual(val("--seed"), ["1"])
        self.assertEqual(val("--max-mutants"), ["40"])
        self.assertEqual(val("--lines"), ["3-8"])
        self.assertEqual(val("--root"), ["<tree>"])
        self.assertIn("tests/test_calc.py", val("--test-cmd")[0])

    def test_report_is_deterministic(self):
        fx = Fixture(self.tmp)
        fx.run()
        first = (fx.out / "preflight-report.json").read_bytes()
        first_md = (fx.out / "preflight-report.md").read_bytes()
        fx.run()
        self.assertEqual(first, (fx.out / "preflight-report.json").read_bytes())
        self.assertEqual(first_md, (fx.out / "preflight-report.md").read_bytes())

    def test_money_bar_applies_to_unlisted_module(self):
        fx = Fixture(self.tmp, fakemut={"statuses": {"killed": 3, "survived": 1}})
        fx.bars.write_text(json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": []}))
        code, rep = fx.run()
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertEqual((mod["kind"], mod["bar"], mod["status"]), ("money", 0.80, "fail"))
        self.assertEqual(code, pf.EXIT_BITS["mutation"])

    def test_equivalents_raise_the_adjusted_score(self):
        fx = Fixture(self.tmp, fakemut={"statuses": {"killed": 6, "survived": 4}})
        eq = self.tmp / "eq.json"
        eq.write_text(json.dumps({"equivalents": [
            {"module": "services/demo-py/src/calc.py", "id": f"op:survived:{i}",
             "reason": "the branch is unreachable for x == limit: both sides return the same value"}
            for i in range(2)]}))
        code, rep = fx.run("--equivalents", str(eq))
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertEqual(mod["score_raw"], 0.6)
        self.assertEqual(mod["score_without_equivalents"], 0.75)
        self.assertEqual(code, 0)

    def test_stale_equivalent_fails(self):
        fx = Fixture(self.tmp)
        eq = self.tmp / "eq.json"
        eq.write_text(json.dumps({"equivalents": [
            {"module": "services/demo-py/src/other.py", "id": "x",
             "reason": "a module this diff does not change at all"}]}))
        code, rep = fx.run("--equivalents", str(eq))
        self.assertEqual(code, pf.EXIT_BITS["mutation"])
        self.assertTrue(any("not changed" in r for r in rep["checks"]["mutation"]["reasons"]))

    def test_unmapped_module_fails(self):
        fx = Fixture(self.tmp)
        fx.lane.write_text(json.dumps({"mutation": {}}))
        code, rep = fx.run()
        self.assertEqual(code, pf.EXIT_BITS["mutation"])
        self.assertIn("no tests", json.dumps(rep["checks"]["mutation"]))

    def test_tests_only_change_has_nothing_to_mutate(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/src/calc.py": CALC_BASE,
                                           "services/demo-py/src/calc.py.fakemut.json": None,
                                           "services/demo-py/tests/test_calc.py":
                                               TEST_CALC.replace("calc.cap(5, 3) == 3", "calc.add(1, 2) == 3"),
                                           "services/demo-py/tests/test_more.py": "def test_x():\n    pass\n"})
        code, rep = fx.run()
        self.assertEqual(rep["checks"]["mutation"]["modules"], {})
        self.assertEqual(rep["checks"]["mutation"]["status"], "pass")
        self.assertEqual(code, 0)

    def test_lock_held_elsewhere_is_a_failure_not_a_pass(self):
        fx = Fixture(self.tmp)
        fd = os.open(fx.lock, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            code = pf.main(fx.argv("--lock-timeout", "1", "--only", "parity")) & ~pf.EXIT_INCOMPLETE
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        self.assertEqual(code, pf.EXIT_BITS["parity"])
        self.assertIn("lock", json.dumps(rep["checks"]["parity"]))

    def test_run_lock_scope(self):
        fx = Fixture(self.tmp)
        rdir = self.tmp / "repros"
        write(rdir, {"r.py": "print('ok')\n"})
        m = self.tmp / "m.json"
        m.write_text(json.dumps({"repros": [{"id": "r", "cmd": [PY, "{repros}/r.py"], "marker": "BREAK"}]}))
        code, rep = fx.run("--lock-scope", "run", "--repros", str(rdir), "--markers", str(m))
        self.assertEqual(code, 0, rep["failures"])
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        argv = mod["harness_argv"]
        harness_lock = argv[argv.index("--lock") + 1]
        self.assertNotEqual(harness_lock, str(fx.lock), "the harness must not wait for the lock preflight holds")
        self.assertTrue(harness_lock.startswith("<work>/"))
        self.assertEqual(mod["lock_scope"], "run")
        fd = os.open(fx.lock, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            code, rep = fx.run("--lock-scope", "run", "--lock-timeout", "1", "--only", "mutation,parity")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertEqual(code, pf.EXIT_BITS["mutation"] | pf.EXIT_BITS["parity"])
        self.assertEqual(rep["checks"]["lint"]["status"], "skipped")
        self.assertIn("suite lock", rep["checks"]["parity"]["reasons"][0])

    def test_only_marks_partial(self):
        fx = Fixture(self.tmp)
        code, rep = fx.run("--only", "lint")
        self.assertEqual(code, 0)
        self.assertEqual(rep["checks"]["mutation"]["status"], "skipped")
        self.assertFalse(rep["complete"])

    def test_bad_ref_is_usage_error(self):
        fx = Fixture(self.tmp)
        argv = fx.argv()
        argv[argv.index("--head") + 1] = "no-such-ref"
        self.assertEqual(pf.main(argv), pf.EXIT_USAGE)

    def test_repros_need_markers(self):
        fx = Fixture(self.tmp)
        self.assertEqual(pf.main(fx.argv("--repros", str(self.tmp))), pf.EXIT_USAGE)

    def test_unpinned_harness_refused_without_flag(self):
        fx = Fixture(self.tmp)
        argv = [a for a in fx.argv() if a != "--allow-unpinned"]
        code = pf.main(argv)
        self.assertEqual(code, pf.EXIT_USAGE)

    def test_sigterm_still_removes_worktrees(self):
        fx = Fixture(self.tmp)
        rdir = self.tmp / "repros"
        flag = self.tmp / "started"
        write(rdir, {"slow.py": f"import time\nopen({str(flag)!r}, 'w').close()\ntime.sleep(60)\n"})
        m = self.tmp / "m.json"
        m.write_text(json.dumps({"repros": [{"id": "slow", "cmd": [PY, "{repros}/slow.py"], "marker": "X"}]}))
        proc = subprocess.Popen([PY, str(HERE / "preflight.py"), *fx.argv("--only", "repro", "--repros", str(rdir),
                                                                          "--markers", str(m))],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(600):
            if flag.exists():
                break
            time.sleep(0.1)
        self.assertTrue(flag.exists(), "the repro never started")
        self.assertEqual(len(git(fx.repo, "worktree", "list").splitlines()), 2)
        proc.terminate()
        self.assertEqual(proc.wait(timeout=60), 128 + 15)
        self.assertEqual(len(git(fx.repo, "worktree", "list").splitlines()), 1)

    def test_temporary_worktrees_are_removed(self):
        fx = Fixture(self.tmp)
        fx.run()
        self.assertEqual(len(git(fx.repo, "worktree", "list").splitlines()), 1)


class TestRound2(TmpCase):
    def test_incomplete_report_never_exits_zero(self):
        fx = Fixture(self.tmp)
        code = pf.main(fx.argv())
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        self.assertFalse(rep["complete"])
        self.assertEqual(code, pf.EXIT_INCOMPLETE)
        self.assertIn("gitleaks did not run locally (deferred to CI)", rep["incomplete_reasons"])

    def test_no_mutants_on_changed_lines_is_incomplete(self):
        fx = Fixture(self.tmp, fakemut={"statuses": {}})
        _, rep = fx.run("--only", "mutation")
        self.assertTrue(any("no mutant on them" in r for r in rep["incomplete_reasons"]), rep["incomplete_reasons"])

    def test_equivalents_cap(self):
        rep = {"counts": {"killed": 8, "survived": 1, "equivalent": 2}, "complete": True, "target_unchanged": True,
               "results": [], "failures": []}
        s = pf.score_module(rep, 0, 0.7)
        self.assertEqual(s["status"], "fail")
        self.assertIn("more than half", s["reasons"][-1])
        rep["counts"] = {"killed": 8, "survived": 1, "equivalent": 1}
        self.assertEqual(pf.score_module(rep, 0, 0.7)["status"], "pass")

    def test_uncommitted_equivalents_are_incomplete(self):
        fx = Fixture(self.tmp, fakemut={"statuses": {"killed": 9}})
        eq = self.tmp / "eq.json"
        eq.write_text(json.dumps({"equivalents": []}))
        _, rep = fx.run("--equivalents", str(eq), "--only", "mutation")
        self.assertIn("equivalents file is outside the repository (not committed)", rep["incomplete_reasons"])

    def bars_doc(self, other):
        return json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": [
            {"path": o, "reason": "probe: touches no dollar figure at all"} for o in other]})

    def test_bars_come_from_head_and_cannot_be_lowered_by_the_diff(self):
        """rt-counterfeit BARS_SELF_SERVED: working-tree or in-diff edits re-classified a money module."""
        fx = Fixture(self.tmp, fakemut={"statuses": {"killed": 3, "survived": 1}},
                     head_extra={"devtools/preflight_money_modules.json": self.bars_doc(["services/demo-py/*"])})
        argv = [a for a in fx.argv("--only", "mutation")]
        k = argv.index("--bars")
        del argv[k:k + 2]
        code = pf.main(argv) & ~pf.EXIT_INCOMPLETE
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertEqual((mod["kind"], mod["bar"]), ("money", 0.80), mod["bar_reason"])
        self.assertEqual(code, pf.EXIT_BITS["mutation"])
        # an uncommitted edit is never read
        (fx.repo / "devtools/preflight_money_modules.json").write_text(self.bars_doc(["services/*"]))
        pf.main(argv)
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        self.assertEqual(rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]["kind"], "money")

    def test_bars_override_is_incomplete(self):
        fx = Fixture(self.tmp)
        _, rep = fx.run("--only", "lint")
        self.assertTrue(any("--bars override" in r for r in rep["incomplete_reasons"]))


class TestRepros(TmpCase):
    def markers(self, entries):
        p = self.tmp / "markers.json"
        p.write_text(json.dumps({"repros": entries}))
        return p

    def test_marker_gone_passes_and_present_fails(self):
        fx = Fixture(self.tmp)
        rdir = self.tmp / "repros"
        write(rdir, {"r1.py": "print('all good')\n", "r2.py": "print('BREAK-R2: cap returned 5')\n"})
        m = self.markers([
            {"id": "r1", "cmd": [PY, "{repros}/r1.py"], "marker": "BREAK-R1"},
            {"id": "r2", "cmd": [PY, "{repros}/r2.py"], "marker": "BREAK-R2"}])
        code, rep = fx.run("--repros", str(rdir), "--markers", str(m), "--only", "repro")
        self.assertEqual(code, pf.EXIT_BITS["repro"])
        by_id = {r["id"]: r for r in rep["checks"]["repro"]["repros"]}
        self.assertEqual(by_id["r1"]["status"], "gone")
        self.assertEqual(by_id["r2"]["status"], "marker present")

    def test_repro_scripts_are_not_mutated(self):
        fx = Fixture(self.tmp, head_extra={"rt/repros/r.py": "print('ok')\n"})
        m = self.markers([{"id": "r", "cmd": [PY, "{repros}/r.py"], "marker": "BREAK"}])
        code, rep = fx.run("--repros", str(fx.repo / "rt/repros"), "--markers", str(m), "--only", "mutation,repro")
        self.assertEqual(code, 0, rep["failures"])
        self.assertEqual(list(rep["checks"]["mutation"]["modules"]), ["services/demo-py/src/calc.py"])
        code, rep = fx.run("--only", "mutation")
        self.assertIn("rt/repros/r.py", rep["checks"]["mutation"]["modules"])

    def test_repros_dir_holding_production_modules_refused(self):
        """rt-counterfeit FAKE_GREEN_REPROS_DIR: --repros at the repo root hid every changed module."""
        fx = Fixture(self.tmp, head_extra={"rt/r.py": "print('ok')\n"})
        m = self.markers([{"id": "r", "cmd": [PY, "{repros}/rt/r.py"], "marker": "BREAK"}])
        self.assertEqual(pf.main(fx.argv("--repros", str(fx.repo), "--markers", str(m))), pf.EXIT_USAGE)
        self.assertEqual(pf.main(fx.argv("--repros", str(fx.repo / "services/demo-py/src"), "--markers", str(m))),
                         pf.EXIT_USAGE)

    def test_empty_markers_refused(self):
        fx = Fixture(self.tmp)
        m = self.markers([])
        self.assertEqual(pf.main(fx.argv("--repros", str(self.tmp), "--markers", str(m))), pf.EXIT_USAGE)

    def test_repro_runs_against_head(self):
        fx = Fixture(self.tmp)
        rdir = self.tmp / "repros"
        write(rdir, {"r.py": "import sys\nsys.path.insert(0, 'services/demo-py/src')\nimport calc\n"
                             "print('BREAK' if calc.cap(5, 3) != 3 else 'ok')\n"})
        m = self.markers([{"id": "r", "cmd": [PY, "{repros}/r.py"], "marker": "BREAK", "expect_exit": 0}])
        code, rep = fx.run("--repros", str(rdir), "--markers", str(m), "--only", "repro")
        self.assertEqual(code, 0, rep["checks"]["repro"])

    def test_timeout_and_wrong_exit_fail(self):
        fx = Fixture(self.tmp)
        rdir = self.tmp / "repros"
        write(rdir, {"slow.py": "import time\ntime.sleep(30)\n", "crash.py": "raise SystemExit(3)\n"})
        m = self.markers([
            {"id": "slow", "cmd": [PY, "{repros}/slow.py"], "marker": "BREAK", "timeout": 1},
            {"id": "crash", "cmd": [PY, "{repros}/crash.py"], "marker": "BREAK", "expect_exit": 0}])
        code, rep = fx.run("--repros", str(rdir), "--markers", str(m), "--only", "repro")
        self.assertEqual(code, pf.EXIT_BITS["repro"])
        by_id = {r["id"]: r["status"] for r in rep["checks"]["repro"]["repros"]}
        self.assertEqual(by_id, {"slow": "timeout", "crash": "unexpected exit"})

    def test_empty_marker_refused(self):
        fx = Fixture(self.tmp)
        m = self.markers([{"id": "r", "cmd": [PY, "-c", "pass"], "marker": ""}])
        self.assertEqual(pf.main(fx.argv("--repros", str(self.tmp), "--markers", str(m))), pf.EXIT_USAGE)


class TestClaims(TmpCase):
    def setUp(self):
        super().setUp()
        self.fx = Fixture(self.tmp)
        # a planted change: cap() stops capping
        calc = self.fx.repo / "services/demo-py/src/calc.py"
        calc.write_text(CALC_HEAD.replace("return limit", "return x"))
        (self.tmp / "planted-nocap.patch").write_text(git(self.fx.repo, "diff") + "\n")
        git(self.fx.repo, "checkout", "--", ".")
        self.cmd = [PY, "-c", "import sys; sys.path.insert(0, 'services/demo-py/src'); import calc; "
                              "print(calc.cap(5, 3))"]

    def claims(self, entries, name="claims.json"):
        p = self.tmp / name
        if name.endswith(".json"):
            p.write_text(json.dumps({"claims": entries}))
        else:
            import yaml
            p.write_text(yaml.safe_dump({"claims": entries}))
        return p

    def test_claim_with_planted_proof_passes(self):
        c = self.claims([{"id": "cap", "cmd": self.cmd, "expect": {"exit": 0, "stdout": "3"},
                          "can_fail": {"planted": "planted-nocap.patch"}}], name="claims.yaml")
        code, rep = self.fx.run("--claims", str(c), "--only", "claims")
        self.assertEqual(code, 0, rep["checks"]["claims"])
        cl = rep["checks"]["claims"]["claims"][0]
        self.assertEqual((cl["status"], cl["proof"]["status"]), ("pass", "fails as required"))

    def test_mismatch_fails(self):
        c = self.claims([{"id": "cap", "cmd": self.cmd, "expect": {"stdout": "5"},
                          "can_fail": {"planted": "planted-nocap.patch"}}])
        code, _ = self.fx.run("--claims", str(c), "--only", "claims")
        self.assertEqual(code, pf.EXIT_BITS["claims"])

    def test_missing_proof_fails(self):
        c = self.claims([{"id": "cap", "cmd": self.cmd, "expect": {"stdout": "3"}}])
        code, rep = self.fx.run("--claims", str(c), "--only", "claims")
        self.assertEqual(code, pf.EXIT_BITS["claims"])
        self.assertIn("can_fail", json.dumps(rep["checks"]["claims"]))

    def test_proof_that_cannot_fail_fails(self):
        # the planted change does not touch what the claim checks: the claim still holds -> it cannot fail
        add_cmd = [PY, "-c", "import sys; sys.path.insert(0, 'services/demo-py/src'); import calc; "
                             "print(calc.add(1, 2))"]
        c = self.claims([{"id": "add", "cmd": add_cmd, "expect": {"stdout": "3"},
                          "can_fail": {"planted": "planted-nocap.patch"}}])
        code, rep = self.fx.run("--claims", str(c), "--only", "claims")
        self.assertEqual(code, pf.EXIT_BITS["claims"])
        self.assertEqual(rep["checks"]["claims"]["claims"][0]["proof"]["status"], "still holds (cannot fail)")

    def test_fixture_proof_refused(self):
        write(self.tmp, {"fx/bad.txt": "5\n"})
        c = self.claims([{"id": "f", "cmd": [PY, "-c", "print(3)"], "expect": {"stdout": "3"},
                          "can_fail": {"fixture": "fx/bad.txt"}}])
        self.assertEqual(pf.main(self.fx.argv("--claims", str(c))), pf.EXIT_USAGE)

    def test_proof_must_run_the_claims_own_command(self):
        """rt-counterfeit VACUOUS_CLAIM_PROVEN: a different proof command 'fails' against any patch."""
        c = self.claims([{"id": "v", "cmd": [PY, "-c", "print('ok')"], "expect": {"stdout": "ok"},
                          "can_fail": {"planted": "planted-nocap.patch", "cmd": [PY, "-c", "print('nope')"]}}])
        self.assertEqual(pf.main(self.fx.argv("--claims", str(c))), pf.EXIT_USAGE)
        same = self.claims([{"id": "v", "cmd": self.cmd, "expect": {"stdout": "3"},
                             "can_fail": {"planted": "planted-nocap.patch", "cmd": self.cmd}}], name="same.json")
        code, rep = self.fx.run("--claims", str(same), "--only", "claims")
        self.assertEqual(code, 0, rep["checks"]["claims"])

    def test_patch_that_does_not_apply_fails(self):
        (self.tmp / "junk.patch").write_text("--- a/nope.py\n+++ b/nope.py\n@@ -1 +1 @@\n-a\n+b\n")
        c = self.claims([{"id": "cap", "cmd": self.cmd, "expect": {"stdout": "3"},
                          "can_fail": {"planted": "junk.patch"}}])
        code, rep = self.fx.run("--claims", str(c), "--only", "claims")
        self.assertEqual(code, pf.EXIT_BITS["claims"])
        self.assertIn("does not apply", json.dumps(rep["checks"]["claims"]))


class TestParity(TmpCase):
    def test_summary_is_pytests_last_line_without_timing(self):
        fx = Fixture(self.tmp)
        _, rep = fx.run("--only", "parity")
        summary = rep["checks"]["parity"]["paths"][0]["summary"]
        self.assertTrue(summary.startswith("1 passed, 1 deselected"), summary)
        self.assertNotIn(" in ", summary)

    def test_absent_is_reported_not_failed(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/tests/test_calc.py":
                                           TEST_CALC.replace("@pytest.mark.switch_off_parity\n", "")})
        code, rep = fx.run("--only", "parity")
        self.assertEqual(code, 0)
        self.assertEqual(rep["checks"]["parity"]["status"], "absent")

    def test_absent_fails_when_required(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/tests/test_calc.py":
                                           TEST_CALC.replace("@pytest.mark.switch_off_parity\n", "")})
        code, _ = fx.run("--only", "parity", "--require-parity")
        self.assertEqual(code, pf.EXIT_BITS["parity"])

    def test_declared_but_absent_fails(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/tests/test_calc.py":
                                           TEST_CALC.replace("@pytest.mark.switch_off_parity\n", "")})
        fx.lane.write_text(json.dumps({"mutation": {"services/demo-py/src/calc.py": {"tests": ["tests/test_calc.py"]}},
                                       "parity": {"paths": ["services/demo-py"]}}))
        code, _ = fx.run("--only", "parity")
        self.assertEqual(code, pf.EXIT_BITS["parity"])

    def test_failing_parity_fails(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/tests/test_calc.py":
                                           TEST_CALC.replace("== 3\n", "== 4\n")})
        code, rep = fx.run("--only", "parity")
        self.assertEqual(code, pf.EXIT_BITS["parity"])
        self.assertEqual(rep["checks"]["parity"]["status"], "fail")

    def test_lane_require_must_be_boolean(self):
        fx = Fixture(self.tmp)
        fx.lane.write_text(json.dumps({"mutation": {}, "parity": {"require": "false"}}))
        self.assertEqual(pf.main(fx.argv()), pf.EXIT_USAGE)


class TestLint(TmpCase):
    def test_ruff_finding_fails(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/src/extra.py": "import os  # LINTBAD\n"})
        code, rep = fx.run("--only", "lint")
        self.assertEqual(code, pf.EXIT_BITS["lint"])
        self.assertEqual(rep["checks"]["lint"]["ruff"]["status"], "fail")

    def test_code_harness_finding_fails(self):
        fx = Fixture(self.tmp, head_extra={"services/demo-py/src/extra.py": "X = 1  # HARNESSBAD\n"})
        code, rep = fx.run("--only", "lint")
        self.assertEqual(code, pf.EXIT_BITS["lint"])
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["status"], "fail")

    def test_gitleaks_finding_fails_and_clean_passes(self):
        fx = Fixture(self.tmp, head_extra={"notes.txt": "FAKESECRET\n"})
        code, rep = fx.run("--only", "lint", gitleaks="fake")
        self.assertEqual(code, pf.EXIT_BITS["lint"])
        self.assertEqual(rep["checks"]["lint"]["gitleaks"]["status"], "fail")
        (self.tmp / "b").mkdir()
        fx2 = Fixture(self.tmp / "b")
        code2, rep2 = fx2.run("--only", "lint", gitleaks="fake")
        self.assertEqual(code2, 0)
        self.assertEqual(rep2["checks"]["lint"]["gitleaks"]["status"], "pass")

    def test_lint_does_not_wait_for_the_suite_lock(self):
        fx = Fixture(self.tmp)
        fd = os.open(fx.lock, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            code, rep = fx.run("--only", "lint", "--lock-timeout", "1")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertEqual(code, 0, rep["checks"]["lint"])

    def test_missing_ruff_is_a_failure(self):
        fx = Fixture(self.tmp)
        argv = fx.argv("--only", "lint")
        argv[argv.index("--ruff") + 1] = str(self.tmp / "no-such-ruff")
        code = pf.main(argv) & ~pf.EXIT_INCOMPLETE
        self.assertEqual(code, pf.EXIT_BITS["lint"])


class TestEveryCheckCanFail(TmpCase):
    """C7: one run with a planted failure in each check sets every exit bit; the clean fixture sets none."""

    def test_all_kinds_fail_together(self):
        fx = Fixture(self.tmp, fakemut={"statuses": {"killed": 1, "survived": 9}},
                     head_extra={"services/demo-py/src/extra.py": "import os  # LINTBAD\n",
                                 "services/demo-py/tests/test_calc.py": TEST_CALC.replace("== 3\n", "== 4\n")})
        rdir = self.tmp / "repros"
        write(rdir, {"r.py": "print('BREAK-1')\n"})
        markers = self.tmp / "m.json"
        markers.write_text(json.dumps({"repros": [{"id": "r", "cmd": [PY, "{repros}/r.py"], "marker": "BREAK-1"}]}))
        claims = self.tmp / "c.json"
        claims.write_text(json.dumps({"claims": [{"id": "c", "cmd": [PY, "-c", "print(2)"],
                                                  "expect": {"stdout": "3"}}]}))
        code, rep = fx.run("--repros", str(rdir), "--markers", str(markers), "--claims", str(claims))
        self.assertEqual(code, sum(pf.EXIT_BITS.values()), json.dumps(rep["failures"], indent=1))
        for kind in pf.KINDS:
            self.assertEqual(rep["checks"][kind]["status"], "fail", kind)
        self.assertEqual(sorted({f["kind"] for f in rep["failures"]}), sorted(pf.KINDS))
        md = (fx.out / "preflight-report.md").read_text()
        self.assertIn("\nFailures:\n", md)
        for kind in pf.KINDS:
            self.assertIn(f"| {kind} | fail |", md)
            self.assertIn(f"- {kind}: ", md)


class TestRemoteMutation(TmpCase):
    FAKE_REMOTE = textwrap.dedent('''
        import json, os, sys
        from pathlib import Path
        agent, service = sys.argv[1], sys.argv[2]
        mut = json.loads(Path(os.environ["MUTATION"]).read_text())
        out = Path(os.environ["MUT_OUT"]); out.mkdir(parents=True, exist_ok=True)
        results = [
            {"id": "a", "line": 5, "status": "killed", "marked_equivalent": False},
            {"id": "b", "line": 6, "status": "survived", "marked_equivalent": False},
            {"id": "c", "line": 7, "status": "killed", "marked_equivalent": False},
            {"id": "d", "line": 1, "status": "survived", "marked_equivalent": False},
        ]
        doc = {"schema": "zbm-mutation-merged/1", "config": mut, "modules": [
            {"module": m, "problems": [], "results": results, "seed": mut["seed"], "cap": mut["cap"]}
            for m in mut["modules"]]}
        (out / "mutation-merged.json").write_text(json.dumps(doc))
        print("run 4242: https://example.com/runs/4242")
    ''')

    def test_remote_scores_changed_lines_only(self):
        fx = Fixture(self.tmp)
        remote = self.tmp / "remote.py"
        remote.write_text(self.FAKE_REMOTE)
        eq = self.tmp / "eq.json"
        eq.write_text(json.dumps({"equivalents": [{"module": "services/demo-py/src/calc.py", "id": "b",
                                                   "reason": "both comparisons agree because x is an int here"}]}))
        code, rep = fx.run("--only", "mutation", "--mutation-remote", "eng-demo-1", "--agent-worktree",
                           str(fx.repo), "--remote-test", f"{PY} {remote}", "--equivalents", str(eq))
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertEqual(mod["mode"], "remote")
        self.assertEqual(mod["counts"]["killed"], 2)       # line 1 is not a changed line
        self.assertEqual(mod["counts"]["equivalent"], 1)
        self.assertEqual(mod["score_raw"], round(2 / 3, 4))
        self.assertEqual(mod["score_without_equivalents"], 1.0)
        self.assertEqual(rep["checks"]["mutation"]["remote_run"], "4242")
        # 1 of 1 survivors listed as equivalent: over the cap, so it fails for review
        self.assertIn("more than half", json.dumps(mod["reasons"]))
        self.assertEqual(code, pf.EXIT_BITS["mutation"])

    def test_remote_shards_never_zero(self):
        mods = {f"services/demo-py/src/m{i:02d}.py": f"X = {i}\n" for i in range(41)}
        fx = Fixture(self.tmp, head_extra=mods)
        fx.lane.write_text(json.dumps({"mutation": {m: {"tests": ["tests/test_calc.py"]}
                                                    for m in [*mods, "services/demo-py/src/calc.py"]}}))
        remote = self.tmp / "remote.py"
        remote.write_text(self.FAKE_REMOTE.replace(
            'mut = json.loads(Path(os.environ["MUTATION"]).read_text())',
            'mut = json.loads(Path(os.environ["MUTATION"]).read_text())\n'
            'if mut["shards"] < 1:\n    sys.exit(3)'))
        argv = fx.argv("--only", "mutation", "--mutation-remote", "eng-demo-1", "--agent-worktree", str(fx.repo),
                       "--remote-test", f"{PY} {remote}")
        pf.main(argv)
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        self.assertEqual(rep["checks"]["mutation"]["remote_exit"], 0)
        self.assertEqual(len(rep["checks"]["mutation"]["modules"]), 42)

    def test_remote_refuses_non_service_modules(self):
        fx = Fixture(self.tmp, head_extra={"devtools/tool.py": "X = 1\n"})
        remote = self.tmp / "remote.py"
        remote.write_text(self.FAKE_REMOTE)
        code = pf.main(fx.argv("--only", "mutation", "--mutation-remote", "eng-demo-1", "--agent-worktree",
                               str(fx.repo), "--remote-test", f"{PY} {remote}"))
        self.assertEqual(code, pf.EXIT_USAGE)


class TestRealHarness(TmpCase):
    """The pinned harness on a tiny module (skipped where the pinned commit is not in this clone)."""

    def test_real_pinned_harness(self):
        try:
            src = subprocess.run(["git", "-C", str(HERE), "show", f"{pf.HARNESS_COMMIT}:devtools/mutation_harness.py"],
                                 capture_output=True, check=True, timeout=GIT_TIMEOUT).stdout
        except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired):
            self.skipTest("pinned harness commit not in this clone")
        fx = Fixture(self.tmp)
        real = self.tmp / "real_harness.py"
        real.write_bytes(src)
        argv = [a for a in fx.argv("--only", "mutation") if a != "--allow-unpinned"]
        argv[argv.index("--harness") + 1] = str(real)
        argv[argv.index("--code-harness-dir") + 1] = str(self.tmp / "unused")
        code = pf.main(argv) & ~pf.EXIT_INCOMPLETE
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        mod = rep["checks"]["mutation"]["modules"]["services/demo-py/src/calc.py"]
        self.assertTrue(rep["checks"]["mutation"]["harness"]["pinned"])
        self.assertEqual(mod["harness"]["seed"], 1)
        self.assertGreater(sum(mod["counts"].values()), 0)
        self.assertIn(code, (0, pf.EXIT_BITS["mutation"]))


if __name__ == "__main__":
    unittest.main()
