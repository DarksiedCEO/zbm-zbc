"""Self-test of devtools/mutation_harness.py. Standard library only:

    python3 -B -m unittest devtools/test_mutation_harness.py -v

A toy module and its unittest suite are written to a temporary tree. The suite kills every mutant the harness
plants except two that are known in advance: deleting the ``audit.append`` call in record (no test reads the audit
list: the one SURVIVOR) and ``i += 1`` -> ``i += 0`` in count_up (an endless loop: the one TIMEOUT). The harness
must report exactly that, through its real CLI. The other tests pin the equivalent-mutant rules (a killed
"equivalent" fails the run, a stale entry fails it, a reason is required), determinism of ids, order and
sampling, nice + lock discipline, and that the source tree is never edited.

The test runs use a private lock file so a CI runner or a busy shared box does not block on /tmp/zbm-suite.lock.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "devtools"))

import mutation_harness as mh  # noqa: E402

HARNESS = REPO / "devtools" / "mutation_harness.py"

TOY = textwrap.dedent('''\
    """Toy module for the mutation harness self-test."""


    def is_adult(age: int) -> bool:
        return age >= 18


    def both(a, b):
        return a and b


    def is_blank(s: str) -> bool:
        return not s.strip()


    def first_even(values: list) -> int:
        for v in values:
            if v % 2:
                continue
            return v
        raise ValueError("no even value")


    def record(sink: list, item, audit: list) -> None:
        audit.append("recorded")
        sink.append(item)


    def count_up(n: int) -> int:
        i = 0
        while i < n:
            i += 1
        return i


    if __name__ == "__main__":
        print(is_adult(20))
    ''')

TOY_TESTS = textwrap.dedent('''\
    import unittest

    import toy


    class ToyTest(unittest.TestCase):
        def test_is_adult_boundary(self):
            self.assertIs(toy.is_adult(18), True)
            self.assertIs(toy.is_adult(17), False)

        def test_both(self):
            self.assertEqual(toy.both(1, 0), 0)
            self.assertEqual(toy.both(1, 2), 2)

        def test_is_blank(self):
            self.assertIs(toy.is_blank("  "), True)
            self.assertIs(toy.is_blank("a"), False)

        def test_first_even(self):
            self.assertEqual(toy.first_even([3, 4]), 4)
            with self.assertRaises(ValueError):
                toy.first_even([1])

        def test_record(self):
            sink = []
            toy.record(sink, 5, [])
            self.assertEqual(sink, [5])   # the audit line is never checked (the known survivor)

        def test_count_up(self):
            self.assertEqual(toy.count_up(3), 3)
            self.assertEqual(toy.count_up(-1), 0)


    if __name__ == "__main__":
        unittest.main()
    ''')

TEST_CMD = f"{sys.executable} -B -m unittest -q tests.test_toy"
# (operator, line, replacement) of every mutant the harness must plant in TOY, in order.
EXPECTED_MUTANTS = [
    ("return-falsy", 5, "return False"), ("return-none", 5, "return None"), ("cmp-flip", 5, "(age > 18)"),
    ("const-tweak", 5, "17"), ("const-tweak", 5, "19"),
    ("return-none", 9, "return None"), ("bool-flip", 9, "(a or b)"),
    ("return-falsy", 13, "return False"), ("return-none", 13, "return None"), ("not-remove", 13, "(s.strip())"),
    ("const-tweak", 18, "1"), ("const-tweak", 18, "3"), ("loop-flip", 19, "break"),
    ("return-falsy", 20, "return 0"), ("return-none", 20, "return None"), ("raise-remove", 21, "pass"),
    ("stmt-delete", 25, "pass"), ("stmt-delete", 26, "pass"),
    ("const-tweak", 30, "(-1)"), ("const-tweak", 30, "1"), ("cmp-flip", 31, "(i <= n)"),
    ("const-tweak", 32, "0"), ("const-tweak", 32, "2"), ("return-falsy", 33, "return 0"),
    ("return-none", 33, "return None"),
]
SURVIVOR = ("stmt-delete", 25, "pass")
TIMEOUT = ("const-tweak", 32, "0")


def _key(m: dict) -> tuple:
    return (m["operator"], m["line"], m["replacement"])


class ToyTree:
    """A temporary tree holding the toy module and its tests."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="mh-selftest-")
        self.root = Path(self.tmp.name) / "tree"
        (self.root / "src").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "src" / "toy.py").write_text(TOY, encoding="utf-8")
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "tests" / "test_toy.py").write_text(TOY_TESTS, encoding="utf-8")
        self.out = Path(self.tmp.name) / "out"
        self.out.mkdir()
        self.lock = str(Path(self.tmp.name) / "suite.lock")

    def cli(self, *extra: str, timeout: str = "10", name: str = "report") -> tuple[int, dict, str]:
        """Run the harness CLI as a subprocess (the real entrypoint) and return (exit, report, stdout)."""
        report = self.out / f"{name}.json"
        cmd = [sys.executable, "-B", str(HARNESS), "run", "--root", str(self.root), "--target", "src/toy.py",
               "--test-cmd", TEST_CMD, "--env", "PYTHONPATH=src", "--timeout", timeout, "--lock", self.lock,
               "--report", str(report), "--summary", str(self.out / f"{name}.txt"), *extra]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        data = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
        return proc.returncode, data, proc.stdout + proc.stderr

    def write_equivalents(self, entries: list[dict], name: str = "eq.json") -> str:
        path = Path(self.tmp.name) / name
        path.write_text(json.dumps({"equivalents": entries}), encoding="utf-8")
        return str(path)

    def mutant_id(self, key: tuple) -> str:
        gen = mh.generate((self.root / "src" / "toy.py").read_bytes())
        return next(m.id for m in gen.mutants if (m.operator, m.line, m.replacement) == key)


class FullToyRun(unittest.TestCase):
    """One full run over every toy mutant through the CLI."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.toy = ToyTree()
        cls.sha_before = hashlib.sha256((cls.toy.root / "src" / "toy.py").read_bytes()).hexdigest()
        cls.code, cls.report, cls.output = cls.toy.cli()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.toy.tmp.cleanup()

    def test_generates_exactly_the_expected_mutants_in_order(self) -> None:
        self.assertEqual([_key(r) for r in self.report["results"]], EXPECTED_MUTANTS, self.output)
        self.assertEqual(self.report["skipped_main_guard_blocks"], 1)
        self.assertEqual(self.report["dropped_unparsable"], 0)

    def test_reports_exactly_one_survivor_and_one_timeout(self) -> None:
        self.assertEqual(self.code, 0, self.output)
        by_status: dict[str, list] = {}
        for r in self.report["results"]:
            by_status.setdefault(r["status"], []).append(_key(r))
        self.assertEqual(by_status.get("survived"), [SURVIVOR], self.output)
        self.assertEqual(by_status.get("timeout"), [TIMEOUT], self.output)
        self.assertNotIn("error", by_status, self.output)
        self.assertEqual(len(by_status["killed"]), len(EXPECTED_MUTANTS) - 2)
        self.assertEqual(self.report["counts"], {"killed": len(EXPECTED_MUTANTS) - 2, "survived": 1, "timeout": 1,
                                                 "error": 0, "equivalent": 0})
        self.assertEqual(self.report["baseline"]["exit_code"], 0)

    def test_summary_names_file_line_and_operator_of_the_survivor(self) -> None:
        summary = (self.toy.out / "report.txt").read_text(encoding="utf-8")
        self.assertIn('SURVIVED src/toy.py:25 stmt-delete `audit.append("recorded")` -> `pass`', summary)
        self.assertIn("TIMEOUT src/toy.py:32 const-tweak `1` -> `0`", summary)
        self.assertEqual(summary.count("SURVIVED "), 1)

    def test_source_tree_is_never_edited(self) -> None:
        after = hashlib.sha256((self.toy.root / "src" / "toy.py").read_bytes()).hexdigest()
        self.assertEqual(after, self.sha_before)
        self.assertTrue(self.report["target_unchanged"])
        self.assertEqual(self.report["target_sha256"], self.sha_before)
        self.assertFalse(list(self.toy.root.rglob("__pycache__")), "bytecode written into the source tree")

    def test_final_report_is_complete_and_the_partial_file_is_gone(self) -> None:
        self.assertIs(self.report["complete"], True)
        self.assertFalse((self.toy.out / "report.json.partial").exists())


class Equivalents(unittest.TestCase):
    """The equivalent-mutant list: reasons required, a killed or stale entry fails the run."""

    def setUp(self) -> None:
        self.toy = ToyTree()
        self.addCleanup(self.toy.tmp.cleanup)

    def test_survivor_marked_equivalent_with_reason_passes(self) -> None:
        sid = self.toy.mutant_id(SURVIVOR)
        eq = self.toy.write_equivalents([{"id": sid, "reason": "self-test: pretend the audit list is never read"}])
        code, report, out = self.toy.cli("--equivalents", eq, "--lines", "25-26", "--operators", "stmt-delete")
        self.assertEqual(code, 0, out)
        self.assertEqual(report["counts"]["equivalent"], 1)
        self.assertEqual(report["counts"]["survived"], 0)
        self.assertEqual(report["equivalence_violations"], [])

    def test_killed_mutant_marked_equivalent_fails_the_run(self) -> None:
        kid = self.toy.mutant_id(("const-tweak", 30, "(-1)"))
        eq = self.toy.write_equivalents([{"id": kid, "reason": "wrongly claimed equivalent: the tests catch it"}])
        code, report, out = self.toy.cli("--equivalents", eq, "--lines", "30", "--operators", "const-tweak")
        self.assertEqual(code, 1, out)
        self.assertEqual([v["id"] for v in report["equivalence_violations"]], [kid])
        self.assertIn(f"FAIL equivalent {kid}", out)

    def test_equivalent_is_run_even_when_the_cap_would_sample_it_out(self) -> None:
        kid = self.toy.mutant_id(("const-tweak", 32, "2"))
        eq = self.toy.write_equivalents([{"id": kid, "reason": "wrongly claimed equivalent: the tests catch it"}])
        code, report, out = self.toy.cli("--equivalents", eq, "--max-mutants", "1", "--seed", "5")
        self.assertEqual(code, 1, out)
        self.assertEqual([r["id"] for r in report["results"]], [kid])

    def test_stale_entry_fails_the_run(self) -> None:
        eq = self.toy.write_equivalents([{"id": "const-tweak:count_up:0000000000",
                                          "reason": "this mutant no longer exists in the source file"}])
        code, report, out = self.toy.cli("--equivalents", eq, "--lines", "30", "--operators", "const-tweak")
        self.assertEqual(code, 1, out)
        self.assertEqual(report["stale_equivalents"], ["const-tweak:count_up:0000000000"])

    def test_entry_without_a_written_reason_is_refused(self) -> None:
        sid = self.toy.mutant_id(SURVIVOR)
        for reason in ("", "equivalent", "TODO", "short reason"):
            eq = self.toy.write_equivalents([{"id": sid, "reason": reason}])
            code, report, out = self.toy.cli("--equivalents", eq, "--lines", "25")
            self.assertEqual(code, 2, (reason, out))
            self.assertIn("needs a written reason", out)
            self.assertEqual(report, {})


class Determinism(unittest.TestCase):
    """Same input -> same ids, order and sample."""

    SOURCE = ("def f(x):\n" + "".join(f"    x = x + {n}\n" for n in range(2, 40)) + "    return x\n").encode()

    def test_ids_and_order_are_stable(self) -> None:
        a = [(m.id, m.start) for m in mh.generate(self.SOURCE).mutants]
        b = [(m.id, m.start) for m in mh.generate(self.SOURCE).mutants]
        self.assertEqual(a, b)
        self.assertEqual(len({i for i, _ in a}), len(a), "ids collide")
        self.assertEqual([s for _, s in a], sorted(s for _, s in a))

    def test_ids_survive_an_unrelated_edit_above(self) -> None:
        moved = b"import os\n\n\n" + self.SOURCE
        self.assertEqual([m.id for m in mh.generate(self.SOURCE).mutants],
                         [m.id for m in mh.generate(moved).mutants])

    def test_sample_is_seeded_bounded_and_ordered(self) -> None:
        muts = mh.generate(self.SOURCE).mutants
        s1 = mh.select(muts, set(), 10, seed=3)
        self.assertEqual([m.id for m in s1], [m.id for m in mh.select(muts, set(), 10, seed=3)])
        self.assertEqual(len(s1), 10)
        self.assertNotEqual([m.id for m in s1], [m.id for m in mh.select(muts, set(), 10, seed=4)])
        order = [muts.index(m) for m in s1]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(mh.select(muts, set(), 10_000, seed=3)), len(muts))

    def test_annotations_fstrings_and_match_patterns_are_not_mutated(self) -> None:
        src = (b"def g(a: 'list[int]' = 3) -> int:\n    y: int = 4\n    s = f'{a + 5}'\n"
               b"    match a:\n        case 1:\n            return 2\n    return y\n")
        lines = {(m.line, m.original) for m in mh.generate(src).mutants}
        self.assertIn((1, "3"), lines)
        self.assertIn((2, "4"), lines)
        self.assertNotIn((3, "5"), lines)
        self.assertNotIn((5, "1"), lines)
        self.assertIn((6, "2"), lines)


class Discipline(unittest.TestCase):
    """Each test command runs under nice and holds the suite lock only while it runs."""

    PROBE = textwrap.dedent('''\
        import fcntl, os, sys
        fd = os.open(sys.argv[1], os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = False
        except BlockingIOError:
            held = True
        print("held" if held else "free", os.nice(0))
        ''')

    def test_runs_niced_under_the_lock_and_releases_it(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "probe.py").write_text(self.PROBE, encoding="utf-8")
            lock = str(root / "suite.lock")
            cfg = mh.RunConfig(
                root=root, copies=["."], target="probe.py", workdir=".",
                test_cmd=[sys.executable, "-I", "probe.py", lock], env={}, timeout=60, max_mutants=1, seed=0,
                lines=[], operators=mh.OPERATORS, equivalents={}, lock_path=lock, lock_timeout=60, nice=10,
                killed_codes=frozenset({1, 2}),
            )
            run = mh.run_tests(cfg, root, root)
            held, niceness = run.output_tail.split()
            self.assertEqual(held, "held")
            self.assertEqual(int(niceness), min(19, os.nice(0) + 10))
            fd = os.open(lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # free again once the run is over
            finally:
                os.close(fd)

    def test_lock_wait_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            lock = str(Path(d) / "suite.lock")
            fd = os.open(lock, os.O_RDWR | os.O_CREAT)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with self.assertRaisesRegex(mh.HarnessError, "waited over"):
                    with mh.SuiteLock(lock, 0.3):
                        self.fail("the lock was taken while another holder had it")
            finally:
                os.close(fd)
            with mh.SuiteLock(lock, 5) as held:   # free again: taken at once
                self.assertLess(held.waited, 5)

    def test_baseline_that_is_not_green_stops_the_run(self) -> None:
        toy = ToyTree()
        self.addCleanup(toy.tmp.cleanup)
        tests = toy.root / "tests" / "test_toy.py"
        tests.write_text(TOY_TESTS.replace("count_up(3), 3", "count_up(3), 4"), encoding="utf-8")
        code, report, out = toy.cli("--lines", "29")
        self.assertEqual(code, 2, out)
        self.assertIn("baseline (no mutant) is not green", out)
        self.assertEqual(report, {})

    def test_paths_outside_the_root_are_refused(self) -> None:
        toy = ToyTree()
        self.addCleanup(toy.tmp.cleanup)
        for args in (("--copy", "../x"), ("--workdir", "/tmp")):
            code, report, out = toy.cli(*args)
            self.assertEqual(code, 2, out)
            self.assertIn("must be relative to --root", out)


if __name__ == "__main__":
    unittest.main()
