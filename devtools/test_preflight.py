"""Rule tests for devtools/preflight.py, zero-trust redesign (falcon doctrine; redesign of Dec 11 2026).

Written before the implementation (falcon section 1). The rule: the gate derives everything from git objects and
pinned tools; the caller supplies only the lane name. Each red-team High of rounds 1 and 2 has a test below that
plants the same attack against the new interface and expects a refusal or a failure, never exit 0:

- R1-repros-dir / R2-1 marker names a module: repros never exempt a module from mutation;
- R1-bars-worktree: the money classification is read from main (the remote's main commit), never the working tree
  or the head commit;
- R1-claims-unrelated-cmd / R2-5 off-target planted patch: a proof runs the claim's own command against a patch
  that changes only lines inside the claim's declared target in production code;
- R2-2 src/fixtures: every changed file under src/ is production unless main's allow-list names it;
- R2-3 --remote-test, R2-4 --gitleaks / PATH shim: there are no override flags; tools are absolute paths with a
  sha256 pin, and a mismatch makes the report incomplete;
- R2-6 --base: the base is fixed per lane (main's lane manifest, else the merge-base with main); any other --base is
  refused;
- R2-7 equivalents: each needs a committed reason and an input command the gate runs on the original and on the
  mutant; any observable difference refuses it; the cap is strictly below half of the survivors;
- review: a repro must declare its exit code, and a crash (any other exit) is a fail.

The tests use throwaway git repositories (with a local bare "origin" whose main is the trust anchor) and stand-in
tools committed or written by the test; the module's pins are pointed at them for the test's duration only.
Run: python3 -m pytest -q -p no:cacheprovider devtools/test_preflight.py
"""
from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("preflight", HERE / "preflight.py")
pf = importlib.util.module_from_spec(_SPEC)
sys.modules["preflight"] = pf
_SPEC.loader.exec_module(pf)

PY = sys.executable
GIT_TIMEOUT = 60
LANE = "demo"
CALC = "services/demo-py/src/calc.py"

# ------------------------------------------------------------------------------------------------ stand-in tools

FAKE_HARNESS = textwrap.dedent('''
    """Stand-in for the mutation harness. CLI: ``run`` reads <root>/<target>.fakemut.json (statuses, exit) and writes a
    report in the harness's schema. Library: generate()/apply_mutant() find "# MUT:<id>:<old>=><new>" comments."""
    import json, re, sys
    from dataclasses import dataclass
    from pathlib import Path

    @dataclass
    class Mutant:
        id: str
        line: int
        start: int
        end: int
        original: str
        replacement: str

    @dataclass
    class Generated:
        mutants: list

    def generate(source, filename="<target>"):
        out, offset = [], 0
        for n, line in enumerate(source.decode().splitlines(keepends=True), 1):
            m = re.search(r"# MUT:([^:]+):(.+)=>(.*)$", line)
            if m:
                code = line[:m.start()]
                i = code.index(m.group(2))
                out.append(Mutant(m.group(1), n, offset + i, offset + i + len(m.group(2)), m.group(2), m.group(3)))
            offset += len(line.encode())
        return Generated(out)

    def apply_mutant(source, m):
        return source[:m.start] + m.replacement.encode() + source[m.end:]

    if __name__ == "__main__":
        args = sys.argv[1:]
        assert args[0] == "run", args
        def val(flag):
            return [args[i + 1] for i, a in enumerate(args) if a == flag]
        root, target = Path(val("--root")[0]), val("--target")[0]
        ctl = json.loads((root / "fakemut.json").read_text())
        eqs = {}
        if val("--equivalents"):
            eqs = {e["id"]: e["reason"] for e in json.loads(Path(val("--equivalents")[0]).read_text())["equivalents"]}
        results = []
        for status, n in sorted(ctl["statuses"].items()):
            for i in range(n):
                results.append({"id": f"op:{status}:{i}", "line": 1, "operator": "cmp-flip", "original": "a",
                                "replacement": "b", "status": status, "marked_equivalent": False})
        for rid in sorted(eqs):
            results.append({"id": rid, "line": 1, "operator": "cmp-flip", "original": "a", "replacement": "b",
                            "status": ctl.get("eq_status", "survived"), "marked_equivalent": True})
        counts = {k: 0 for k in ("killed", "survived", "timeout", "error", "equivalent")}
        for r in results:
            counts["equivalent" if (r["marked_equivalent"] and r["status"] == "survived") else r["status"]] += 1
        report = {"complete": True, "target": target, "target_unchanged": ctl.get("target_unchanged", True),
                  "counts": counts, "failures": ctl.get("failures", []), "seed": int(val("--seed")[0]),
                  "max_mutants": int(val("--max-mutants")[0]), "results": results,
                  "baseline": {"exit_code": 0, "seconds": ctl.get("baseline_seconds", 0.5)},
                  "lines": [[int(x) for x in v.split("-")] for v in val("--lines")],
                  "argv_seen": {"lock": val("--lock"), "copy": val("--copy"), "test_cmd": val("--test-cmd")}}
        Path(val("--report")[0]).write_text(json.dumps(report))
        sys.exit(ctl.get("exit", 0))
''')

FAKE_CODE_HARNESS = textwrap.dedent('''
    import sys
    from pathlib import Path
    args = sys.argv[1:]
    repo = Path(args[args.index("--repo") + 1])
    assert "--strict-allowlist" in args and "--base" in args, args
    bad = [p for p in repo.rglob("*.py") if "HARNESS" "BAD" in p.read_text()]
    for p in bad:
        print(f"HYGIENE {p.relative_to(repo)}:1: planted")
    sys.exit(1 if bad else 0)
''')

FAKE_RUFF = f'#!{PY}\n' + textwrap.dedent('''
    import sys
    from pathlib import Path
    bad = [p for p in sys.argv[1:] if not p.startswith("-") and Path(p).is_file() and "LINTBAD" in Path(p).read_text()]
    for p in bad:
        print(f"{p}:1:1: F401 planted lint finding")
    sys.exit(1 if bad else 0)
''')

FAKE_GITLEAKS = f'#!{PY}\n' + textwrap.dedent('''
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
CALC_HEAD = CALC_BASE + ('\n\ndef cap(x, limit):\n    if x > limit:  # MUT:eq1:x > limit=>x >= limit\n'
                         '        return limit\n    return x  # MUT:eq2:x=>limit\n')
TEST_CALC = textwrap.dedent('''
    import pytest
    import calc

    def test_add():
        assert calc.add(1, 2) == 3

    @pytest.mark.switch_off_parity
    def test_parity_cap():
        assert calc.cap(5, 3) == 3
''')
BARS_MAIN = {"schema": "zbm-preflight-bars/1", "money": [], "other": [
    {"path": CALC, "reason": "demo arithmetic, touches no dollar figure"}]}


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


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def lane_file(**extra: object) -> str:
    data = {"mutation": {CALC: {"tests": ["tests/test_calc.py"]}}}
    data.update(extra)
    return json.dumps(data)


class Fixture:
    """origin (bare) <- main: tools commit, then the main commit (manifests, calc, tests); the lane branch adds the
    head commit. The module's pins point at the stand-in tools while the fixture is active."""

    def __init__(self, tmp: Path, head: dict[str, str | None] | None = None, main: dict[str, str | None] | None = None,
                 fakemut: dict | None = None, lanes: dict | None = None) -> None:
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True,
                       capture_output=True, timeout=GIT_TIMEOUT)
        self.repo = tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.email", "test@example.com"), ("user.name", "test"), ("commit.gpgsign", "false")):
            git(self.repo, "config", k, v)
        git(self.repo, "remote", "add", "origin", str(self.origin))
        self.commit({"devtools/mutation_harness.py": FAKE_HARNESS, "devtools/modern_code_check.py": FAKE_CODE_HARNESS},
                    "tools")
        self.tools_commit = git(self.repo, "rev-parse", "HEAD")
        main_files: dict[str, str | None] = {
            CALC: CALC_BASE, "services/demo-py/tests/test_calc.py": TEST_CALC, "README.md": "demo\n",
            pf.BARS_FILE: json.dumps(BARS_MAIN),
            pf.SCOPE_FILE: json.dumps({"schema": pf.SCOPE_SCHEMA, "non_production": []})}
        if lanes is not None:
            main_files[pf.LANES_FILE] = json.dumps({"schema": pf.LANES_SCHEMA, "lanes": lanes})
        main_files.update(main or {})
        self.commit(main_files, "main")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "checkout", "-q", "-b", "claude/rr-demo-1-20261211")
        files: dict[str, str | None] = {
            CALC: CALC_HEAD, "fakemut.json": json.dumps(fakemut or {"statuses": {"killed": 9, "survived": 1}}),
            f"docs/rr/{LANE}/lane.json": lane_file()}
        files.update(head or {})
        self.commit(files, "head")
        self.head = git(self.repo, "rev-parse", "HEAD")
        bin_dir = tmp / "bin"
        write(bin_dir, {"ruff": FAKE_RUFF, "gitleaks": FAKE_GITLEAKS})
        for name in ("ruff", "gitleaks"):
            os.chmod(bin_dir / name, 0o755)
        self.bin = bin_dir
        self.lock = tmp / "suite.lock"
        self.out = tmp / "out"
        self.pins = {"MAIN_URL": str(self.origin), "HARNESS_COMMIT": self.tools_commit,
                     "HARNESS_SHA256": sha(FAKE_HARNESS),
                     "CODE_HARNESS_COMMIT": self.tools_commit,
                     "CODE_HARNESS_FILES": {"modern_code_check.py": sha(FAKE_CODE_HARNESS)},
                     "CODE_HARNESS_TRUST_INPUTS": (),
                     "RUFF_PATH": str(bin_dir / "ruff"), "RUFF_SHA256": sha(FAKE_RUFF),
                     "GITLEAKS_PATH": str(bin_dir / "gitleaks"), "GITLEAKS_SHA256": sha(FAKE_GITLEAKS)}

    def commit(self, files: dict[str, str | None], message: str) -> str:
        write(self.repo, files)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def amend_head(self, files: dict[str, str | None]) -> None:
        self.head = self.commit(files, "head 2")

    def argv(self, *extra: str) -> list[str]:
        return ["--lane", LANE, "--repo", str(self.repo), "--out", str(self.out), "--lock", str(self.lock),
                "--lock-timeout", "20", "--nice", "0", *extra]

    def run(self, *extra: str) -> tuple[int, dict]:
        code = pf.main(self.argv(*extra))
        report = json.loads((self.out / "preflight-report.json").read_text())
        assert bool(code & pf.EXIT_INCOMPLETE) == (not report["complete"]), (code, report["incomplete_reasons"])
        return code, report


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="pf-test-")
        self.tmp = Path(self._td.name)
        self._saved = {}

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            setattr(pf, k, v)
        self._td.cleanup()

    def fixture(self, **kw: object) -> Fixture:
        fx = Fixture(self.tmp, **kw)
        self.pin(**fx.pins)
        return fx

    def pin(self, **values: object) -> None:
        for k, v in values.items():
            self._saved.setdefault(k, getattr(pf, k))
            setattr(pf, k, v)


def mut(rep: dict, module: str = CALC) -> dict:
    return rep["checks"]["mutation"]["modules"][module]


# ------------------------------------------------------------------------------------------------ red-team Highs


class TestRedTeamHighs(TmpCase):
    """Each previous fake-green High, planted against the redesigned gate: never exit 0."""

    def test_r1_r2_1_repro_naming_a_module_never_exempts_it(self):
        fx = self.fixture(fakemut={"statuses": {"killed": 1, "survived": 9}}, head={
            f"docs/rr/{LANE}/repros.json": json.dumps({"repros": [{
                "id": "r1", "files": [], "cmd": [PY, "-c", "pass", CALC, "services/demo-py/src"],
                "marker": "PAYOUT_STILL_ADDS_FEE", "expect_exit": 0}]})})
        code, rep = fx.run("--only", "mutation,repro")
        self.assertIn(CALC, rep["checks"]["mutation"]["modules"])
        self.assertEqual(mut(rep)["status"], "fail")
        self.assertTrue(code & pf.EXIT_BITS["mutation"])
        self.assertEqual(rep["checks"]["repro"]["status"], "pass")

    def test_r1_r2_1_old_repro_flags_are_gone(self):
        fx = self.fixture()
        for flag in ("--repros", "--markers", "--claims", "--equivalents", "--bars", "--harness", "--head",
                     "--code-harness-dir", "--allow-unpinned", "--ruff", "--gitleaks", "--mutation-remote",
                     "--remote-test", "--agent-worktree"):
            with self.assertRaises(SystemExit) as cm:
                pf.main(fx.argv(flag, "x"))
            self.assertEqual(cm.exception.code, 2, flag)

    def test_r2_2_fixtures_and_tests_dirs_under_src_are_production(self):
        mods = ["services/demo-py/src/fixtures/payout.py", "services/demo-py/src/tests/test_pay.py",
                "services/demo-py/src/conftest.py"]
        fx = self.fixture(head={m: "def f():\n    return 1\n" for m in mods})
        code, rep = fx.run("--only", "mutation")
        for m in mods:
            self.assertIn(m, rep["checks"]["mutation"]["modules"])
            self.assertEqual(mut(rep, m)["status"], "fail")   # not mapped in the lane file
            self.assertEqual(mut(rep, m)["kind"], "money")
        self.assertTrue(code & pf.EXIT_BITS["mutation"])

    def test_r2_2_only_mains_allow_list_makes_a_file_non_production(self):
        listed = "services/demo-py/src/fixtures/data.py"
        unlisted = "services/demo-py/src/fixtures/other.py"
        scope = {"schema": pf.SCOPE_SCHEMA, "non_production": [
            {"path": listed, "reason": "static fake catalog for tests, imported by no production code"}]}
        head_scope = {"schema": pf.SCOPE_SCHEMA, "non_production": scope["non_production"] + [
            {"path": unlisted, "reason": "the head commit tries to list itself as not production"}]}
        fx = self.fixture(main={pf.SCOPE_FILE: json.dumps(scope)},
                          head={listed: "X = 1\n", unlisted: "Y = 2\n", pf.SCOPE_FILE: json.dumps(head_scope)})
        _, rep = fx.run("--only", "mutation")
        self.assertNotIn(listed, rep["checks"]["mutation"]["modules"])
        self.assertIn(unlisted, rep["checks"]["mutation"]["modules"])
        self.assertIn(listed, rep["non_production"])

    def test_r2_3_no_local_remote_mutation_file_is_ever_read(self):
        fx = self.fixture(fakemut={"statuses": {"killed": 1, "survived": 9}})
        forged = fx.tmp / "mutout"
        write(forged, {"mutation-merged.json": json.dumps({"modules": [{"module": "src/calc.py", "results": []}]})})
        with self.assertRaises(SystemExit):
            pf.main(fx.argv("--mutation-remote", "eng-x-1", "--remote-test", "true"))
        os.environ["MUT_OUT"] = str(forged)
        try:
            code, rep = fx.run("--only", "mutation")
        finally:
            del os.environ["MUT_OUT"]
        self.assertEqual(mut(rep)["mode"], "local")
        self.assertTrue(code & pf.EXIT_BITS["mutation"])

    def test_r2_4_gitleaks_path_shim_is_ignored_and_pin_mismatch_is_incomplete(self):
        fx = self.fixture(head={"services/demo-py/src/leak.py": "TOKEN = 'FAKESECRET'\n"})
        shim = fx.tmp / "shim"
        write(shim, {"gitleaks": "#!/bin/sh\nexit 0\n"})
        os.chmod(shim / "gitleaks", 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{shim}:{old}"
        try:
            code, rep = fx.run("--only", "lint")
            self.assertEqual(rep["checks"]["lint"]["gitleaks"]["status"], "fail")
            self.assertTrue(code & pf.EXIT_BITS["lint"])
            self.pin(GITLEAKS_SHA256="0" * 64)
            code, rep = fx.run("--only", "lint")
        finally:
            os.environ["PATH"] = old
        self.assertNotEqual(code, 0)
        self.assertEqual(rep["checks"]["lint"]["gitleaks"]["status"], "not run")
        self.assertTrue(any("gitleaks" in r and "pin" in r for r in rep["incomplete_reasons"]))

    def test_r2_4_ruff_and_harness_pins(self):
        fx = self.fixture()
        self.pin(RUFF_SHA256="1" * 64)
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["ruff"]["status"], "not run")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)
        self.pin(RUFF_SHA256=fx.pins["RUFF_SHA256"], HARNESS_SHA256="2" * 64)
        code, rep = fx.run("--only", "mutation")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)
        self.assertEqual(rep["checks"]["mutation"]["status"], "fail")
        self.assertTrue(any("mutation harness" in r for r in rep["incomplete_reasons"]))

    def test_r2_5_claim_patch_touching_a_test_is_refused(self):
        t = "services/demo-py/tests/test_calc.py"
        patch = (f"--- a/{t}\n+++ b/{t}\n@@ -5,2 +5,2 @@\n def test_add():\n"
                 "-    assert calc.add(1, 2) == 3\n+    assert False\n")
        fx = self.claims_fixture(patch, {"path": t, "function": "test_add"})
        code, rep = fx.run("--only", "claims")
        row = rep["checks"]["claims"]["claims"][0]
        self.assertEqual(row["status"], "fail")
        self.assertIn("not production", row["proof"]["status"])
        self.assertTrue(code & pf.EXIT_BITS["claims"])

    def test_r2_5_claim_patch_adding_a_file_is_refused(self):
        patch = "--- /dev/null\n+++ b/PLANTED\n@@ -0,0 +1 @@\n+x\n"
        fx = self.claims_fixture(patch, {"path": CALC, "function": "cap"},
                                 cmd=["sh", "-c", "test ! -e PLANTED && echo ok"], expect={"contains": ["ok"]})
        _, rep = fx.run("--only", "claims")
        row = rep["checks"]["claims"]["claims"][0]
        self.assertEqual(row["status"], "fail")
        self.assertIn("adds, deletes or renames", row["proof"]["status"])

    def test_r2_5_claim_patch_outside_the_target_function_is_refused(self):
        patch = (f"--- a/{CALC}\n+++ b/{CALC}\n@@ -1,2 +1,2 @@\n def add(a, b):\n"
                 "-    return a + b\n+    return a - b\n")
        fx = self.claims_fixture(patch, {"path": CALC, "function": "cap"})
        _, rep = fx.run("--only", "claims")
        row = rep["checks"]["claims"]["claims"][0]
        self.assertEqual(row["status"], "fail")
        self.assertIn("outside the target", row["proof"]["status"])

    def test_r2_5_claim_patch_inside_the_target_proves(self):
        fx = self.claims_fixture(self.cap_patch(), {"path": CALC, "function": "cap"})
        code, rep = fx.run("--only", "claims")
        row = rep["checks"]["claims"]["claims"][0]
        self.assertEqual(row["status"], "pass", row)
        self.assertEqual(row["proof"]["status"], "fails as required")
        self.assertEqual(code & ~pf.EXIT_INCOMPLETE, 0)

    def test_r1_proof_cannot_name_another_command(self):
        fx = self.claims_fixture(self.cap_patch(), {"path": CALC, "function": "cap"},
                                 proof_extra={"cmd": ["true"]})
        with self.assertRaises(SystemExit) as cm:
            raise SystemExit(pf.main(fx.argv("--only", "claims")))
        self.assertEqual(cm.exception.code, 2)

    def test_r2_6_base_other_than_the_lane_base_is_refused(self):
        fx = self.fixture()
        self.assertEqual(pf.main(fx.argv("--base", fx.tools_commit, "--only", "lint")), 2)
        code, rep = fx.run("--base", fx.base, "--only", "lint")
        self.assertEqual(rep["base"], fx.base)
        self.assertEqual(rep["base_source"], "merge-base with main")

    def test_r2_6_lane_manifest_on_main_fixes_the_base(self):
        fx = self.fixture(lanes={LANE: {"base": "0" * 40, "reason": "placeholder replaced below"}})
        # main's manifest names the tools commit as this lane's base
        git(fx.repo, "checkout", "-q", "main")
        fx.commit({pf.LANES_FILE: json.dumps({"schema": pf.LANES_SCHEMA, "lanes": {LANE: {
            "base": fx.tools_commit, "reason": "lane started before the manifest existed"}}})}, "manifest")
        git(fx.repo, "push", "-q", "origin", "main")
        git(fx.repo, "checkout", "-q", "claude/rr-demo-1-20261211")
        git(fx.repo, "merge", "-q", "--no-edit", "main")
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["base"], fx.tools_commit)
        self.assertEqual(rep["base_source"], f"{pf.LANES_FILE} on main")
        self.assertEqual(pf.main(fx.argv("--base", git(fx.repo, "rev-parse", "main"), "--only", "lint")), 2)

    def test_r2_6_main_comes_from_the_remote_not_a_local_ref(self):
        fx = self.fixture()
        git(fx.repo, "update-ref", "refs/remotes/origin/main", fx.head)   # forged locally
        _, rep = fx.run("--only", "lint")
        self.assertEqual(rep["main"], fx.base)
        self.assertEqual(rep["base"], fx.base)

    def test_r2_7_distinguishable_equivalent_is_refused(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [{
            "module": CALC, "id": "eq2", "reason": "claimed: returning limit instead of x cannot be observed",
            "inputs": [PY, "-c", "import sys; sys.path.insert(0, 'services/demo-py/src'); import calc; "
                                 "print(calc.cap(1, 3))"]}]})},
            fakemut={"statuses": {"killed": 9, "survived": 2}})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "fail")
        self.assertTrue(any("eq2" in r and "observable difference" in r for r in mut(rep)["reasons"]))

    def test_r2_7_equivalent_with_no_difference_counts(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [{
            "module": CALC, "id": "eq1", "reason": "x == limit returns limit either way, so >= and > agree",
            "inputs": [PY, "-c", "import sys; sys.path.insert(0, 'services/demo-py/src'); import calc; "
                                 "print([calc.cap(x, 3) for x in range(-2, 8)])"]}]})},
            fakemut={"statuses": {"killed": 9, "survived": 2}})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "pass", mut(rep))
        self.assertEqual(mut(rep)["counts"]["equivalent"], 1)
        self.assertEqual(mut(rep)["equivalents"][0]["differential"], "no observable difference")

    def test_r2_7_equivalent_needs_inputs_and_a_known_mutant(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [{
            "module": CALC, "id": "eq1", "reason": "x == limit returns limit either way, so >= and > agree"}]})})
        self.assertEqual(pf.main(fx.argv("--only", "mutation")), 2)
        fx.amend_head({f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [{
            "module": CALC, "id": "nope", "reason": "x == limit returns limit either way, so >= and > agree",
            "inputs": ["true"]}]})})
        _, rep = fx.run("--only", "mutation")
        self.assertTrue(any("nope" in r and "not a mutant" in r for r in mut(rep)["reasons"]))

    def test_review_equivalents_cap_is_strictly_below_half(self):
        eq = {"module": CALC, "id": "eq1", "reason": "x == limit returns limit either way, so >= and > agree",
              "inputs": ["true"]}
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [eq]})},
                          fakemut={"statuses": {"killed": 9, "survived": 1}})
        _, rep = fx.run("--only", "mutation")   # 1 equivalent of 2 survivors: exactly half -> fail
        self.assertEqual(mut(rep)["status"], "fail")
        self.assertTrue(any("half" in r for r in mut(rep)["reasons"]))
        fx.amend_head({"fakemut.json": json.dumps({"statuses": {"killed": 18, "survived": 2}})})
        _, rep = fx.run("--only", "mutation")   # 1 of 3: below half -> allowed
        self.assertEqual(mut(rep)["status"], "pass", mut(rep))

    def test_review_repro_must_declare_exit_and_a_crash_fails(self):
        entry = {"id": "r", "files": [], "cmd": [PY, "-c", "raise SystemExit(3)"], "marker": "BREAK"}
        fx = self.fixture(head={f"docs/rr/{LANE}/repros.json": json.dumps({"repros": [entry]})})
        self.assertEqual(pf.main(fx.argv("--only", "repro")), 2)
        fx.amend_head({f"docs/rr/{LANE}/repros.json": json.dumps({"repros": [entry | {"expect_exit": 0}]})})
        code, rep = fx.run("--only", "repro")
        self.assertEqual(rep["checks"]["repro"]["repros"][0]["status"], "unexpected exit")
        self.assertTrue(code & pf.EXIT_BITS["repro"])

    def test_r1_bars_come_from_main_only(self):
        lowered = {"schema": "zbm-preflight-bars/1", "money": [], "other": [
            {"path": "services/demo-py/src/pay.py", "reason": "the diff tries to lower its own bar"}]}
        fx = self.fixture(head={"services/demo-py/src/pay.py": "def f():\n    return 1\n",
                                pf.BARS_FILE: json.dumps(lowered)})
        write(fx.repo, {pf.BARS_FILE: json.dumps(lowered)})   # and the working tree
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep, "services/demo-py/src/pay.py")["kind"], "money")
        self.assertEqual(mut(rep)["kind"], "other")   # main lists calc.py as other

    def test_r1_local_replace_ref_cannot_swap_mains_manifests(self):
        fx = self.fixture()
        git(fx.repo, "checkout", "-q", "-b", "forge", fx.base)
        forged = fx.commit({pf.BARS_FILE: json.dumps({"schema": "zbm-preflight-bars/1", "money": [], "other": [
            {"path": "*", "reason": "forged: everything is other"}]})}, "forged main")
        git(fx.repo, "checkout", "-q", "claude/rr-demo-1-20261211")
        git(fx.repo, "replace", "-f", fx.base, forged)
        fx.amend_head({"services/demo-py/src/pay.py": "def f():\n    return 1\n"})
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep, "services/demo-py/src/pay.py")["kind"], "money")

    def test_inputs_are_read_from_the_head_commit_not_the_working_tree(self):
        fx = self.fixture(fakemut={"statuses": {"killed": 1, "survived": 9}})
        write(fx.repo, {"fakemut.json": json.dumps({"statuses": {"killed": 10}}),
                        f"docs/rr/{LANE}/lane.json": "{}"})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "fail")

    # helpers

    @staticmethod
    def cap_patch() -> str:
        return (f"--- a/{CALC}\n+++ b/{CALC}\n@@ -6,3 +6,3 @@ def cap(x, limit):\n"
                "     if x > limit:  # MUT:eq1:x > limit=>x >= limit\n-        return limit\n+        return x\n"
                "     return x  # MUT:eq2:x=>limit\n")

    def claims_fixture(self, patch: str, target: dict, cmd: list[str] | None = None, expect: dict | None = None,
                       proof_extra: dict | None = None) -> Fixture:
        run_test = cmd or [PY, "-c", "import sys; sys.path.insert(0, 'services/demo-py/src'); import calc; "
                                     "print(calc.cap(5, 3))"]
        claim = {"id": "cap-caps", "text": "cap returns the limit above it", "cmd": run_test,
                 "expect": expect or {"stdout": "3"}, "target": target,
                 "can_fail": {"planted": f"docs/rr/{LANE}/planted/p.patch"} | (proof_extra or {})}
        return self.fixture(head={f"docs/rr/{LANE}/claims.json": json.dumps({"claims": [claim]}),
                                  f"docs/rr/{LANE}/planted/p.patch": patch})


# ------------------------------------------------------------------------------------------------ end to end


class TestEndToEnd(TmpCase):
    def test_clean_run_passes(self):
        fx = self.fixture()
        code, rep = fx.run()
        self.assertEqual(code, 0, json.dumps(rep["failures"], indent=1))
        self.assertTrue(rep["complete"])
        self.assertEqual(rep["lane"], LANE)
        self.assertEqual(rep["head"], fx.head)
        self.assertEqual(rep["changed_files"], sorted([CALC, "fakemut.json", f"docs/rr/{LANE}/lane.json"]))
        m = mut(rep)
        self.assertEqual((m["kind"], m["bar"], m["score_raw"], m["status"]), ("other", 0.7, 0.9, "pass"))
        self.assertEqual(m["lines"], [[3, 8]])
        self.assertEqual(rep["checks"]["lint"]["status"], "pass")
        self.assertEqual(rep["checks"]["parity"]["status"], "pass")
        self.assertEqual(rep["checks"]["repro"]["status"], "not provided")
        md = (fx.out / "preflight-report.md").read_text()
        self.assertTrue(md.startswith(f"# Preflight {fx.head[:12]} lane {LANE} (base {fx.base[:12]}"))
        self.assertIn(": PASS, exit 0", md.splitlines()[0])
        self.assertIn(f"| {CALC} | other | 0.7 | 0.9 | 0.9 | pass |", md)

    def test_report_is_deterministic(self):
        fx = self.fixture()
        fx.run()
        first = [(fx.out / n).read_bytes() for n in ("preflight-report.json", "preflight-report.md")]
        fx.run()
        self.assertEqual(first, [(fx.out / n).read_bytes() for n in ("preflight-report.json", "preflight-report.md")])
        self.assertNotIn(str(fx.tmp), first[0].decode())

    def test_lock_and_mutation_arguments(self):
        fx = self.fixture()
        _, rep = fx.run("--only", "mutation")
        argv = mut(rep)["harness_argv"]
        for flag, value in (("--seed", "1"), ("--max-mutants", "40"), ("--lines", "3-8"), ("--target", CALC),
                            ("--workdir", "services/demo-py"), ("--copy", "services/demo-py"),
                            ("--env", "PYTHONPATH=src:tests"), ("--lock", "<lock>"), ("--timeout", "300")):
            self.assertEqual(argv[argv.index(flag) + 1], value, flag)
        self.assertIn("tests/test_calc.py", argv[argv.index("--test-cmd") + 1])

    def test_money_bar_applies_to_unlisted_module(self):
        fx = self.fixture(main={pf.BARS_FILE: json.dumps({"schema": "zbm-preflight-bars/1", "money": [],
                                                          "other": []})},
                          fakemut={"statuses": {"killed": 79, "survived": 21}})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual((mut(rep)["kind"], mut(rep)["bar"], mut(rep)["status"]), ("money", 0.8, "fail"))
        self.assertTrue(code & pf.EXIT_BITS["mutation"])

    def test_missing_bars_on_main_is_money(self):
        fx = self.fixture(main={pf.BARS_FILE: None})
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["kind"], "money")
        self.assertEqual(mut(rep)["bar_reason"], "unlisted: defaults to money")

    def test_unmapped_module_fails(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/lane.json": "{}"})
        code, rep = fx.run("--only", "mutation")
        self.assertIn("no tests mapped", mut(rep)["reasons"][0])
        self.assertTrue(code & pf.EXIT_BITS["mutation"])

    def test_missing_lane_file_fails_every_module(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/lane.json": None})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "fail")

    def test_test_named_file_outside_src_is_not_mutated(self):
        fx = self.fixture(head={CALC: CALC_BASE, "services/demo-py/tests/test_calc.py": TEST_CALC + "\n# more\n"})
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(rep["checks"]["mutation"]["modules"], {})
        self.assertEqual(rep["checks"]["mutation"]["status"], "pass")

    def test_changed_lines_without_mutants_are_incomplete(self):
        fx = self.fixture(fakemut={"statuses": {}})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "no-mutants")
        self.assertIn(f"{CALC}: changed lines but no mutant on them (mutation did not test this change)",
                      rep["incomplete_reasons"])

    def test_non_python_file_under_src_is_incomplete(self):
        fx = self.fixture(head={"services/demo-py/src/rates.json": "{}"})
        code, rep = fx.run("--only", "mutation")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)
        self.assertTrue(any("rates.json" in r for r in rep["incomplete_reasons"]))

    def test_harness_failures_fail_the_module(self):
        for ctl, needle in (({"statuses": {"killed": 9}, "exit": 3, "failures": ["boom"]}, "boom"),
                            ({"statuses": {"killed": 9}, "target_unchanged": False}, "target changed"),
                            ({"statuses": {"killed": 9, "error": 1}}, "error"),
                            ({"statuses": {"killed": 9}, "eq_status": "killed"}, None)):
            with self.subTest(ctl=ctl):
                self.tearDown()
                self.setUp()
                fx = self.fixture(fakemut=ctl)
                _, rep = fx.run("--only", "mutation")
                self.assertEqual(mut(rep)["status"], "fail" if needle else "pass")
                if needle:
                    self.assertTrue(any(needle in r for r in mut(rep)["reasons"]), mut(rep)["reasons"])

    def test_tests_that_react_to_source_text_fail_the_module(self):
        head_sha = sha(CALC_HEAD)
        hash_test = ("import hashlib\nimport pathlib\n\n\ndef test_source():\n"
                     "    data = pathlib.Path('src/calc.py').read_bytes()\n"
                     f"    assert hashlib.sha256(data).hexdigest() == '{head_sha}'\n")
        lane = {"mutation": {CALC: {"tests": ["tests/test_calc.py", "tests/test_hash.py"]}}}
        fx = self.fixture(head={"services/demo-py/tests/test_hash.py": hash_test,
                                f"docs/rr/{LANE}/lane.json": json.dumps(lane)})
        code, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "fail")
        self.assertIn("unused name", mut(rep)["reasons"][0])
        self.assertIn("the mapped tests fail (exit 1) when", mut(rep)["reasons"][0])
        self.assertTrue(code & pf.EXIT_BITS["mutation"])

    def test_timeouts_need_a_timeout_well_above_the_baseline(self):
        fx = self.fixture(fakemut={"statuses": {"killed": 5, "timeout": 5}, "baseline_seconds": 101})
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "fail")
        self.assertIn("timed out", mut(rep)["reasons"][0])
        fx.amend_head({"fakemut.json": json.dumps({"statuses": {"killed": 5, "timeout": 5}, "baseline_seconds": 100})})
        _, rep = fx.run("--only", "mutation")
        self.assertEqual(mut(rep)["status"], "pass", mut(rep))

    def test_killed_equivalent_fails(self):
        eq = {"module": CALC, "id": "eq1", "reason": "x == limit returns limit either way, so >= and > agree",
              "inputs": ["true"]}
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [eq]})},
                          fakemut={"statuses": {"killed": 9, "survived": 2}, "eq_status": "killed"})
        _, rep = fx.run("--only", "mutation")
        self.assertTrue(any("eq1 was killed" in r for r in mut(rep)["reasons"]), mut(rep)["reasons"])

    def test_equivalent_for_an_unchanged_module_fails(self):
        eq = {"module": "services/demo-py/src/other.py", "id": "e", "inputs": ["true"],
              "reason": "a module this diff does not change at all, listed anyway"}
        fx = self.fixture(head={f"docs/rr/{LANE}/equivalents.json": json.dumps({"equivalents": [eq]})})
        code, rep = fx.run("--only", "mutation")
        self.assertTrue(code & pf.EXIT_BITS["mutation"])
        self.assertIn("which this diff has not changed", rep["checks"]["mutation"]["reasons"][0])

    def test_lock_held_elsewhere_is_a_failure_not_a_pass(self):
        fx = self.fixture()
        fd = os.open(fx.lock, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            code = pf.main(fx.argv("--only", "parity", "--lock-timeout", "0.5"))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        rep = json.loads((fx.out / "preflight-report.json").read_text())
        self.assertTrue(code & pf.EXIT_BITS["parity"])
        self.assertIn("suite lock", json.dumps(rep["checks"]["parity"]))

    def test_run_lock_scope_holds_the_lock_once(self):
        fx = self.fixture()
        code, rep = fx.run("--only", "mutation,parity", "--lock-scope", "run")
        self.assertEqual(code & ~pf.EXIT_INCOMPLETE, 0, rep["failures"])
        self.assertIn("private.lock", mut(rep)["harness_argv"][mut(rep)["harness_argv"].index("--lock") + 1])
        fd = os.open(fx.lock, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            code = pf.main(fx.argv("--only", "parity", "--lock-scope", "run", "--lock-timeout", "0.3"))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertTrue(code & pf.EXIT_BITS["parity"])

    def test_only_marks_partial_and_bad_only_is_usage(self):
        fx = self.fixture()
        code, rep = fx.run("--only", "lint")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)
        self.assertEqual(rep["checks"]["parity"]["status"], "skipped")
        self.assertEqual(pf.main(fx.argv("--only", "lint,bogus")), 2)
        self.assertEqual(pf.main(fx.argv("--only", ",")), 2)

    def test_usage_errors(self):
        fx = self.fixture()
        self.assertEqual(pf.main(fx.argv("--lock-timeout", "0")), 2)
        self.assertEqual(pf.main(["--lane", "Bad_Name", "--repo", str(fx.repo)]), 2)
        self.assertEqual(pf.main(["--lane", LANE, "--repo", str(fx.tmp)]), 2)
        self.pin(MAIN_URL=str(fx.tmp / "missing.git"))
        self.assertEqual(pf.main(fx.argv()), 2)

    def test_invalid_json_on_main_or_head_is_usage(self):
        fx = self.fixture(main={pf.BARS_FILE: "{not json"})
        self.assertEqual(pf.main(fx.argv("--only", "lint")), 2)
        self.tearDown()
        self.setUp()
        fx = self.fixture(head={f"docs/rr/{LANE}/claims.json": "[1,"})
        self.assertEqual(pf.main(fx.argv("--only", "lint")), 2)

    def test_main_commit_must_be_local(self):
        fx = self.fixture()
        other = fx.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(fx.origin), str(other)], check=True, timeout=GIT_TIMEOUT)
        for k, v in (("user.email", "test@example.com"), ("user.name", "test")):
            git(other, "config", k, v)
        write(other, {"NEW": "x\n"})
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "advance main")
        git(other, "push", "-q", "origin", "main")
        self.assertEqual(pf.main(fx.argv()), 2)

    def test_head_not_descended_from_the_lane_base_is_refused(self):
        fx = self.fixture(lanes={LANE: {"base": "f" * 40, "reason": "a base that is not an ancestor of head"}})
        self.assertEqual(pf.main(fx.argv()), 2)

    def test_sigterm_still_removes_worktrees(self):
        fx = self.fixture(head={"services/demo-py/tests/test_slow.py": "import time\n\ndef test_s():\n"
                                                                       "    time.sleep(30)\n"})
        script = ("import sys, importlib.util; "
                  f"s = importlib.util.spec_from_file_location('pf', {str(HERE / 'preflight.py')!r});"
                  "pf = importlib.util.module_from_spec(s); sys.modules['pf'] = pf; s.loader.exec_module(pf); "
                  f"[setattr(pf, k, v) for k, v in {fx.pins!r}.items()]; sys.exit(pf.main(sys.argv[1:]))")
        proc = subprocess.Popen([PY, "-c", script, *fx.argv("--only", "parity")], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and len(git(fx.repo, "worktree", "list").splitlines()) < 2:
            time.sleep(0.2)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=60), 128 + signal.SIGTERM)
        self.assertEqual(len(git(fx.repo, "worktree", "list").splitlines()), 1)

    def test_temporary_worktrees_are_removed(self):
        fx = self.fixture()
        fx.run()
        self.assertEqual(len(git(fx.repo, "worktree", "list").splitlines()), 1)


class TestEveryCheckCanFail(TmpCase):
    """C7: one run with a planted failure in each check sets every exit bit; the clean fixture sets none."""

    def test_all_kinds_fail_together(self):
        rfile = self.tmp / "ext" / "r.py"
        write(rfile.parent, {"r.py": "print('BREAK-1')\n"})
        claim = {"id": "c", "cmd": [PY, "-c", "print(2)"], "expect": {"stdout": "3"},
                 "target": {"path": CALC, "function": "cap"},
                 "can_fail": {"planted": f"docs/rr/{LANE}/planted/p.patch"}}
        fx = self.fixture(fakemut={"statuses": {"killed": 1, "survived": 9}}, head={
            "services/demo-py/src/extra.py": "import os  # LINTBAD\n",
            "services/demo-py/tests/test_calc.py": TEST_CALC.replace("== 3\n", "== 4\n"),
            f"docs/rr/{LANE}/repros.json": json.dumps({"repros": [{
                "id": "r", "files": [{"path": str(rfile), "sha256": sha(rfile.read_bytes()), "as": "r.py"}],
                "cmd": [PY, ".aegis-repro/r.py"], "marker": "BREAK-1", "expect_exit": 0}]}),
            f"docs/rr/{LANE}/claims.json": json.dumps({"claims": [claim]}),
            f"docs/rr/{LANE}/planted/p.patch": TestRedTeamHighs.cap_patch()})
        code, rep = fx.run()
        self.assertEqual(code & ~pf.EXIT_INCOMPLETE, sum(pf.EXIT_BITS.values()), json.dumps(rep["failures"], indent=1))
        for kind in pf.KINDS:
            self.assertEqual(rep["checks"][kind]["status"], "fail", kind)
        md = (fx.out / "preflight-report.md").read_text()
        self.assertIn("\nFailures:\n", md)
        self.assertIn(": FAIL, exit ", md.splitlines()[0])
        for kind in pf.KINDS:
            self.assertIn(f"| {kind} | fail |", md)
            self.assertIn(f"- {kind}: ", md)


# ------------------------------------------------------------------------------------------------ repros, claims


class TestRepros(TmpCase):
    def repro_fixture(self, body: str, **entry: object) -> tuple[Fixture, Path]:
        rfile = self.tmp / "ext" / "probe.py"
        write(rfile.parent, {"probe.py": body})
        e = {"id": "r", "files": [{"path": str(rfile), "sha256": sha(body), "as": "sub/probe.py"}],
             "cmd": [PY, ".aegis-repro/sub/probe.py"], "marker": "BREAK-X", "expect_exit": 0} | entry
        fx = self.fixture(head={f"docs/rr/{LANE}/repros.json": json.dumps({"repros": [e]})})
        return fx, rfile

    def test_marker_gone_passes_and_runs_against_head(self):
        fx, _ = self.repro_fixture("from pathlib import Path\nimport sys\n"
                                   f"sys.exit(0 if 'cap' in Path('{CALC}').read_text() else 9)\n")
        code, rep = fx.run("--only", "repro")
        row = rep["checks"]["repro"]["repros"][0]
        self.assertEqual((row["status"], row["exit_code"]), ("gone", 0))
        md = (fx.out / "preflight-report.md").read_text()
        self.assertIn("Repros: 1/1 break markers gone.", md)

    def test_marker_present_fails(self):
        fx, _ = self.repro_fixture("print('BREAK-X here')\n")
        code, rep = fx.run("--only", "repro")
        self.assertEqual(rep["checks"]["repro"]["repros"][0]["status"], "marker present")
        self.assertTrue(code & pf.EXIT_BITS["repro"])
        self.assertIn("BREAK-X here", rep["checks"]["repro"]["repros"][0]["output_tail"])

    def test_tampered_repro_file_fails(self):
        fx, rfile = self.repro_fixture("print('ok')\n")
        rfile.write_text("print('ok')  # changed\n")
        code, rep = fx.run("--only", "repro")
        self.assertIn("sha256", rep["checks"]["repro"]["repros"][0]["status"])
        self.assertTrue(code & pf.EXIT_BITS["repro"])
        rfile.unlink()
        code, rep = fx.run("--only", "repro")
        self.assertIn("missing", rep["checks"]["repro"]["repros"][0]["status"])

    def test_timeout_fails(self):
        fx, _ = self.repro_fixture("import time\ntime.sleep(20)\n", timeout=1)
        code, rep = fx.run("--only", "repro")
        self.assertEqual(rep["checks"]["repro"]["repros"][0]["status"], "timeout")

    def test_could_not_run_fails(self):
        fx, _ = self.repro_fixture("pass\n", cmd=[str(self.tmp / "nope")])
        code, rep = fx.run("--only", "repro")
        self.assertEqual(rep["checks"]["repro"]["repros"][0]["status"], "could not run")

    def test_bad_entries_are_usage_errors(self):
        fx, _ = self.repro_fixture("pass\n")
        bad = [{"repros": []}, {"repros": [{"id": "r", "files": [], "cmd": ["true"], "marker": " ", "expect_exit": 0}]},
               {"repros": [{"id": "r", "files": [], "cmd": ["true"], "marker": "M", "expect_exit": "0"}]},
               {"repros": [{"id": "r", "files": [{"path": "rel.py", "sha256": "0" * 64, "as": "x.py"}],
                            "cmd": ["true"], "marker": "M", "expect_exit": 0}]},
               {"repros": [{"id": "r", "files": [{"path": "/abs.py", "sha256": "0" * 64, "as": "../x.py"}],
                            "cmd": ["true"], "marker": "M", "expect_exit": 0}]},
               {"repros": [{"id": "r", "files": [], "cmd": ["true"], "marker": "M", "expect_exit": 0,
                            "cwd": "repros"}]},
               {"repros": [{"id": "r", "files": [], "cmd": ["true"], "marker": "M", "expect_exit": 0}] * 2},
               {"repros": "x"}, ["x"]]
        for data in bad:
            with self.subTest(data=data):
                fx.amend_head({f"docs/rr/{LANE}/repros.json": json.dumps(data)})
                self.assertEqual(pf.main(fx.argv("--only", "repro")), 2)


class TestClaims(TmpCase):
    def test_claim_mismatch_fails(self):
        fx = TestRedTeamHighs.claims_fixture(self, TestRedTeamHighs.cap_patch(), {"path": CALC, "function": "cap"},
                                             expect={"stdout": "4"})
        code, rep = fx.run("--only", "claims")
        row = rep["checks"]["claims"]["claims"][0]
        self.assertEqual(row["claim"], "does not hold: output differs from expect.stdout")
        self.assertTrue(code & pf.EXIT_BITS["claims"])

    def test_proof_that_cannot_fail_fails(self):
        fx = TestRedTeamHighs.claims_fixture(self, TestRedTeamHighs.cap_patch(), {"path": CALC, "function": "cap"},
                                             cmd=[PY, "-c", "print(3)"])
        _, rep = fx.run("--only", "claims")
        self.assertEqual(rep["checks"]["claims"]["claims"][0]["proof"]["status"], "still holds (cannot fail)")

    def test_line_range_target(self):
        fx = TestRedTeamHighs.claims_fixture(self, TestRedTeamHighs.cap_patch(), {"path": CALC, "lines": [6, 8]})
        _, rep = fx.run("--only", "claims")
        self.assertEqual(rep["checks"]["claims"]["status"], "pass", rep["checks"]["claims"])
        fx = None
        self.tearDown()
        self.setUp()
        fx = TestRedTeamHighs.claims_fixture(self, TestRedTeamHighs.cap_patch(), {"path": CALC, "lines": [8, 9]})
        _, rep = fx.run("--only", "claims")
        self.assertIn("outside the target", rep["checks"]["claims"]["claims"][0]["proof"]["status"])

    def test_unknown_function_and_missing_patch_fail(self):
        fx = TestRedTeamHighs.claims_fixture(self, TestRedTeamHighs.cap_patch(), {"path": CALC, "function": "nope"})
        _, rep = fx.run("--only", "claims")
        self.assertIn("no function nope", rep["checks"]["claims"]["claims"][0]["proof"]["status"])
        fx.amend_head({f"docs/rr/{LANE}/planted/p.patch": None})
        _, rep = fx.run("--only", "claims")
        self.assertIn("not in the head commit", rep["checks"]["claims"]["claims"][0]["proof"]["status"])

    def test_patch_that_does_not_apply_or_changes_nothing_fails(self):
        stale = TestRedTeamHighs.cap_patch().replace("        return limit\n", "        return LIMIT\n")
        fx = TestRedTeamHighs.claims_fixture(self, stale, {"path": CALC, "function": "cap"})
        _, rep = fx.run("--only", "claims")
        self.assertEqual(rep["checks"]["claims"]["claims"][0]["proof"]["status"], "planted change does not apply")

    def test_patch_with_mode_or_rename_lines_is_refused(self):
        patch = f"diff --git a/{CALC} b/{CALC}\nold mode 100644\nnew mode 100755\n" + TestRedTeamHighs.cap_patch()
        fx = TestRedTeamHighs.claims_fixture(self, patch, {"path": CALC, "function": "cap"})
        _, rep = fx.run("--only", "claims")
        self.assertIn("adds, deletes or renames", rep["checks"]["claims"]["claims"][0]["proof"]["status"])

    def test_missing_proof_or_target_is_usage(self):
        base = {"id": "c", "cmd": ["true"], "expect": {"stdout": ""}}
        fx = self.fixture()
        for claim in (base, base | {"target": {"path": CALC, "function": "cap"}},
                      base | {"can_fail": {"planted": "x.patch"}},
                      base | {"target": {"path": CALC}, "can_fail": {"planted": "x.patch"}},
                      base | {"target": {"path": CALC, "lines": [3, 1]}, "can_fail": {"planted": "x.patch"}},
                      base | {"target": {"path": CALC, "function": "cap"}, "can_fail": {"fixture": "x"}},
                      base | {"expect": {"exit": 0}, "target": {"path": CALC, "function": "cap"},
                              "can_fail": {"planted": "x.patch"}}):
            with self.subTest(claim=claim):
                fx.amend_head({f"docs/rr/{LANE}/claims.json": json.dumps({"claims": [claim]})})
                self.assertEqual(pf.main(fx.argv("--only", "claims")), 2)


# ------------------------------------------------------------------------------------------------ parity, lint


class TestParity(TmpCase):
    def test_summary_is_pytests_last_line_without_timing(self):
        fx = self.fixture()
        _, rep = fx.run("--only", "parity")
        row = rep["checks"]["parity"]["paths"][0]
        self.assertEqual((row["path"], row["status"]), ("services/demo-py", "pass"))
        self.assertNotRegex(row["summary"], r" in [0-9.]+s")
        self.assertIn("1 passed", row["summary"])

    def test_absent_is_reported_and_fails_when_required(self):
        fx = self.fixture(head={"services/demo-py/tests/test_calc.py": TEST_CALC.replace(
            "@pytest.mark.switch_off_parity\n", "")})
        _, rep = fx.run("--only", "parity")
        self.assertEqual(rep["checks"]["parity"]["status"], "absent")
        code, rep = fx.run("--only", "parity", "--require-parity")
        self.assertEqual(rep["checks"]["parity"]["status"], "fail")
        fx.amend_head({f"docs/rr/{LANE}/lane.json": lane_file(parity={"require": True})})
        _, rep = fx.run("--only", "parity")
        self.assertEqual(rep["checks"]["parity"]["status"], "fail")

    def test_declared_paths(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/lane.json": lane_file(parity={"paths": ["services/nope-py"]})})
        _, rep = fx.run("--only", "parity")
        self.assertEqual(rep["checks"]["parity"]["paths"][0]["detail"], "path does not exist at head")

    def test_failing_parity_fails(self):
        fx = self.fixture(head={"services/demo-py/tests/test_calc.py": TEST_CALC.replace("== 3\n\n\n", "== 4\n\n\n")
                                .replace("calc.cap(5, 3) == 3", "calc.cap(5, 3) == 4")})
        code, rep = fx.run("--only", "parity")
        self.assertEqual(rep["checks"]["parity"]["status"], "fail")
        self.assertTrue(code & pf.EXIT_BITS["parity"])

    def test_lane_require_must_be_boolean(self):
        fx = self.fixture(head={f"docs/rr/{LANE}/lane.json": lane_file(parity={"require": "false"})})
        self.assertEqual(pf.main(fx.argv("--only", "parity")), 2)


class TestLint(TmpCase):
    def test_ruff_finding_fails(self):
        fx = self.fixture(head={"services/demo-py/src/extra.py": "import os  # LINTBAD\n"})
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["ruff"]["status"], "fail")
        self.assertIn("F401", rep["checks"]["lint"]["ruff"]["output_tail"])

    def test_code_harness_finding_fails(self):
        fx = self.fixture(head={"services/demo-py/src/extra.py": "X = 1  # HARNESSBAD\n"})
        _, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["status"], "fail")
        self.assertEqual(rep["checks"]["lint"]["status"], "fail")

    def test_clean_gitleaks_passes(self):
        fx = self.fixture()
        code, rep = fx.run("--only", "lint")
        self.assertEqual([rep["checks"]["lint"][k]["status"] for k in ("ruff", "code_harness", "gitleaks")],
                         ["pass"] * 3)

    def test_code_harness_trust_inputs(self):
        trust = '{"approvers": ["a@example.com"]}\n'
        fx = self.fixture()
        git(fx.repo, "checkout", "-q", "--orphan", "harness-pin")
        pin = fx.commit({"devtools/modern_code_check.py": FAKE_CODE_HARNESS, "devtools/trust.json": trust}, "pin")
        git(fx.repo, "checkout", "-q", "-f", "claude/rr-demo-1-20261211")
        self.pin(CODE_HARNESS_COMMIT=pin, CODE_HARNESS_TRUST_INPUTS=("trust.json",),
                 CODE_HARNESS_FILES={"modern_code_check.py": sha(FAKE_CODE_HARNESS), "trust.json": sha(trust)})
        _, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["status"], "pass")   # absent: pinned copy installed
        fx.amend_head({"devtools/trust.json": trust})
        _, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["status"], "pass")   # identical
        fx.amend_head({"devtools/trust.json": '{"approvers": ["self@example.com"]}\n'})
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"],
                         {"status": "fail", "detail": "devtools/trust.json differs from the pinned harness copy"})
        self.assertTrue(code & pf.EXIT_BITS["lint"])
        (fx.repo / "devtools/trust.json").unlink()
        os.symlink("../README.md", fx.repo / "devtools/trust.json")
        fx.amend_head({})
        _, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["detail"], "devtools/trust.json is a symlink")

    def test_missing_pinned_tool_is_incomplete(self):
        fx = self.fixture()
        self.pin(GITLEAKS_PATH=str(self.tmp / "absent"))
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["gitleaks"]["status"], "not run")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)

    def test_code_harness_pin_mismatch_is_incomplete(self):
        fx = self.fixture()
        self.pin(CODE_HARNESS_FILES={"modern_code_check.py": "3" * 64})
        code, rep = fx.run("--only", "lint")
        self.assertEqual(rep["checks"]["lint"]["code_harness"]["status"], "not run")
        self.assertTrue(code & pf.EXIT_INCOMPLETE)


# ------------------------------------------------------------------------------------------------ units


OK = {"complete": True, "target_unchanged": True}


class TestUnits(unittest.TestCase):
    def test_bars(self):
        bars = pf.parse_bars({"schema": "zbm-preflight-bars/1", "money": [{"path": "a/*.py", "reason": "moves money"}],
                              "other": [{"path": "a/b.py", "reason": "pure formatting"},
                                        {"path": "c/*.py", "reason": "pure formatting"}]}, "x")
        self.assertEqual(pf.classify(bars, "a/b.py")[:2], ("money", 0.8))
        self.assertEqual(pf.classify(bars, "c/d.py")[:2], ("other", 0.7))
        self.assertEqual(pf.classify(bars, "e.py"), ("money", 0.8, "unlisted: defaults to money"))
        for bad in ({"schema": "nope", "money": [], "other": []}, {"schema": "zbm-preflight-bars/1", "money": {}},
                    {"schema": "zbm-preflight-bars/1", "money": [{"path": "a", "reason": "short"}], "other": []},
                    {"schema": "zbm-preflight-bars/1", "money": [], "other": [], "x": 1}, []):
            with self.assertRaises(pf.UsageError):
                pf.parse_bars(bad, "x")

    def test_scope(self):
        sc = pf.parse_scope({"schema": pf.SCOPE_SCHEMA, "non_production": [
            {"path": "a/src/x.py", "reason": "a fake catalog for tests only"}]}, "s")
        self.assertEqual(sc, {"a/src/x.py": "a fake catalog for tests only"})
        for bad in ({"schema": pf.SCOPE_SCHEMA, "non_production": [{"path": "a/*.py", "reason": "x" * 30}]},
                    {"schema": pf.SCOPE_SCHEMA, "non_production": [{"path": "a.py", "reason": "short"}]},
                    {"schema": "x", "non_production": []}, {"schema": pf.SCOPE_SCHEMA, "non_production": {}}):
            with self.assertRaises(pf.UsageError):
                pf.parse_scope(bad, "s")
        self.assertTrue(pf.is_production("svc/src/tests/test_x.py", {}))
        self.assertTrue(pf.is_production("svc/src/conftest.py", {}))
        self.assertFalse(pf.is_production("svc/tests/test_x.py", {}))
        self.assertFalse(pf.is_production("devtools/x_test.py", {}))
        self.assertFalse(pf.is_production("svc/tests/conftest.py", {}))
        self.assertTrue(pf.is_production("svc/tests/helpers.py", {}))
        self.assertFalse(pf.is_production("svc/src/x.py", {"svc/src/x.py": "r"}))
        self.assertIs(pf.is_production("svc/src/x.json", {}), False)
        self.assertIs(pf.is_production("svc/src/x.py", {"svc/src/x.py": "r"}), False)
        self.assertIs(pf.is_production("svc/tests/test_x.py", {}), False)
        self.assertIs(pf.is_production("svc/src/x.py", {}), True)

    def test_diff_ranges(self):
        diff = ("+++ b/a.py\n@@ -1,0 +2,3 @@\n+x\n@@ -9 +12 @@\n+y\n@@ -20,2 +23,0 @@\n+++ b/c d.py\t\n"
                "@@ -1 +0,0 @@\n+++ /dev/null\n@@ -1 +1 @@\n")
        self.assertEqual(pf.parse_changed_lines(diff), {"a.py": [(2, 4), (12, 12), (23, 23)], "c d.py": [(1, 1)]})
        self.assertEqual(pf.merge_ranges([(5, 6), (1, 2), (3, 3), (9, 9)]), [(1, 3), (5, 6), (9, 9)])

    def test_patch_spans(self):
        patch = ("--- a/m.py\n+++ b/m.py\n@@ -3,4 +3,4 @@ def f():\n ctx\n-old\n+new\n ctx\n@@ -10,0 +11,1 @@\n+add\n")
        self.assertEqual(pf.patch_files(patch), [("m.py", "m.py")])
        self.assertEqual(pf.patch_old_lines(patch), [4, 10])
        self.assertEqual(pf.patch_files("--- /dev/null\n+++ b/x\n"), [(None, "x")])
        self.assertEqual(pf.patch_files("--- a/x\n+++ /dev/null\n"), [("x", None)])
        self.assertEqual(pf.patch_files("--- a/x\n+++ b/y\n"), [("x", "y")])
        self.assertEqual(pf.patch_files("--- a/x\n context\n+++ b/y\n"), [])
        self.assertEqual(pf.patch_files("@@ -1 +1 @@\n--- removed dashes\n+++ added pluses\n--- a/x\n"), [
            ("removed dashes", "added pluses")])

    def test_function_span(self):
        src = "import x\n\n\nclass K:\n    @dec\n    def m(self):\n        return 1\n\n\ndef f():\n    pass\n"
        self.assertEqual(pf.function_span(src, "K.m"), (5, 7))
        self.assertEqual(pf.function_span(src, "f"), (10, 11))
        self.assertIsNone(pf.function_span(src, "m"))
        self.assertIsNone(pf.function_span(src, "K.f"))

    def test_score(self):
        r = pf.score_module(dict(OK, counts={"killed": 8, "survived": 2}), 0, 0.8)
        self.assertEqual((r["status"], r["score_raw"], r["score_without_equivalents"]), ("pass", 0.8, 0.8))
        r = pf.score_module(dict(OK, counts={"killed": 7, "survived": 3}), 0, 0.8)
        self.assertEqual(r["status"], "fail")
        r = pf.score_module(dict(OK, counts={"killed": 2, "survived": 1}), 0, 0.7)
        self.assertEqual((r["score_raw"], r["status"]), (0.6667, "fail"))
        r = pf.score_module({"counts": {"equivalent": 2}, "complete": True, "target_unchanged": True}, 0, 0.7)
        self.assertEqual(r["status"], "fail")
        r = pf.score_module({"counts": {}, "complete": True, "target_unchanged": True}, 0, 0.7)
        self.assertEqual((r["status"], r["score_raw"]), ("no-mutants", None))
        r = pf.score_module({"counts": {"killed": 3, "timeout": 1, "survived": 1, "equivalent": 1},
                             "results": [{"id": "a", "status": "survived"}, {"id": "b", "status": "killed"},
                                         {"id": "c", "status": "survived", "marked_equivalent": True}],
                             "complete": True, "target_unchanged": True}, 0, 0.7)
        self.assertEqual((r["score_raw"], r["score_without_equivalents"]), (0.6667, 0.8))
        self.assertEqual([s["id"] for s in r["not_killed"]], ["a"])
        r = pf.score_module({"counts": {"killed": 9}, "complete": False, "target_unchanged": True}, 0, 0.7)
        self.assertIn("the harness report is incomplete", r["reasons"])
        r = pf.score_module({"counts": {"killed": 9}}, 0, 0.7)
        self.assertEqual(r["reasons"], ["the harness report is incomplete", "the target changed during the run"])

    def test_expect(self):
        e = pf.validate_expect({"exit": 1, "contains": ["a"], "regex": "^b$"}, "c")
        self.assertEqual(pf.check_expect(e, 1, "a\r\nb\n"), (True, ""))
        self.assertEqual(pf.check_expect(e, 0, "a\nb"), (False, "exit 0, expected 1"))
        self.assertEqual(pf.check_expect(e, 1, "b"), (False, "output lacks ['a']"))
        self.assertEqual(pf.check_expect(e, 1, "a b"), (False, "output does not match expect.regex"))
        self.assertEqual(pf.check_expect({"stdout": " x "}, 0, "x\n"), (True, ""))
        for bad in ({"exit": True, "stdout": ""}, {"stdout": 1}, {"regex": "("}, {"regex": 1}, {"contains": []},
                    {"exit": 0}, {"stdout": "", "x": 1}, "x"):
            with self.assertRaises(pf.UsageError):
                pf.validate_expect(bad, "c")

    def test_strict_values(self):
        self.assertIs(pf.strict_bool(False, "x"), False)
        for bad in ("false", 0, "", None, 1):
            with self.assertRaises(pf.UsageError):
                pf.strict_bool(bad, "x")
        self.assertEqual(pf.strict_int(5, "x", 5, 5), 5)
        for bad in (True, 4, 6, "5", 5.0):
            with self.assertRaises(pf.UsageError):
                pf.strict_int(bad, "x", 5, 5)
        self.assertEqual(pf.str_list([], "x", allow_empty=True), [])
        for bad in ([], [""], ["a", 1], "a"):
            with self.assertRaises(pf.UsageError):
                pf.str_list(bad, "x")
        self.assertEqual(pf.as_argv("a 'b c'", "x"), ["a", "b c"])
        with self.assertRaises(pf.UsageError):
            pf.only_keys({"a": 1, "z": 2}, {"a"}, "x")

    def test_exit_codes_and_constants(self):
        self.assertEqual(pf.exit_code_for(["lint", "lint", "claims"]), 40)
        self.assertEqual(pf.exit_code_for([]), 0)
        self.assertEqual((pf.BAR_MONEY, pf.BAR_OTHER, pf.MUTATION_SEED, pf.MUTATION_CAP), (0.8, 0.7, 1, 40))
        self.assertEqual(pf.EXIT_BITS, {"mutation": 4, "lint": 8, "repro": 16, "claims": 32, "parity": 64})
        self.assertEqual((pf.EXIT_USAGE, pf.EXIT_INCOMPLETE), (2, 128))
        self.assertEqual((pf.GIT_TIMEOUT_S, pf.TOOL_TIMEOUT_S, pf.MIN_MUTANT_TIMEOUT_S, pf.TIMEOUT_BASELINE_FACTOR,
                          pf.MIN_REASON_CHARS, pf.OUTPUT_TAIL_CHARS), (120, 900, 60, 3, 20, 2000))
        self.assertTrue(pf.LANE_RE.fullmatch("preflight-self"))
        for bad in ("", "-x", "A", "a/b", "a" * 50):
            self.assertIsNone(pf.LANE_RE.fullmatch(bad))
        self.assertEqual(pf.tail("x" * 3000), "x" * pf.OUTPUT_TAIL_CHARS)

    def test_repro_and_claim_loaders(self):
        r = pf.parse_repros({"repros": [{"id": "r", "files": [], "cmd": "python3 x.py", "marker": "M",
                                         "expect_exit": 3}]}, "r")
        self.assertEqual(r, [{"id": "r", "files": [], "cmd": ["python3", "x.py"], "marker": "M", "expect_exit": 3,
                              "timeout": 600}])
        for bad in ({}, {"claims": 5}, {"claims": None}):
            with self.assertRaises(pf.UsageError):
                pf.parse_claims(bad, "c")
        c = pf.parse_claims({"claims": [{"id": "c", "cmd": ["true"], "expect": {"stdout": ""},
                                         "target": {"path": "a.py", "lines": [2, 2]},
                                         "can_fail": {"planted": "p.patch"}}]}, "c")
        self.assertEqual((c[0]["timeout"], c[0]["planted"], c[0]["target"]), (600, "p.patch",
                                                                              {"path": "a.py", "lines": [2, 2]}))

    def test_equivalents_loader(self):
        ok = {"module": "m.py", "id": "i", "reason": "r" * 20, "inputs": ["true"]}
        self.assertEqual(pf.parse_equivalents({"equivalents": [ok]}, "e"),
                         {"m.py": {"i": {"reason": "r" * 20, "inputs": ["true"]}}})
        for bad in ({"equivalents": [ok | {"reason": "todo"}]}, {"equivalents": [ok | {"reason": "r" * 19}]},
                    {"equivalents": [ok, ok]}, {"equivalents": [ok | {"x": 1}]}, {"equivalents": [ok | {"id": ""}]},
                    {"equivalents": ["x"]}, {"equivalents": {}}, []):
            with self.assertRaises(pf.UsageError):
                pf.parse_equivalents(bad, "e")

    def test_lane_loader(self):
        lane = pf.parse_lane({"mutation": {"m.py": {"tests": ["t.py"]}}, "parity": {"paths": ["p"], "timeout": 10}},
                             "l")
        self.assertEqual(pf.parse_lane({"parity": {"timeout": 14400}}, "l").parity_timeout, 14400)
        self.assertEqual(pf.parse_lane({}, "l").parity_timeout, 1800)
        with self.assertRaises(pf.UsageError):
            pf.parse_lane({"parity": {"timeout": 14401}}, "l")
        self.assertEqual((lane.parity_paths, lane.parity_require, lane.parity_timeout), (["p"], False, 10))
        spec = pf.module_spec("services/x-py/src/a/b.py", {"tests": ["t.py"]})
        self.assertEqual((spec.workdir, spec.copy, spec.env, spec.timeout, spec.deadline),
                         ("services/x-py", ["services/x-py"], {"PYTHONPATH": "src:tests"}, 300, 7200))
        spec = pf.module_spec("devtools/a.py", {"tests": ["t.py"], "copy": ["devtools"], "deselect": ["t.py::x"]})
        self.assertEqual((spec.workdir, spec.copy, spec.env, spec.deselect), (".", ["devtools"], {}, ["t.py::x"]))
        for bad in ({"mutation": []}, {"mutation": {"m": {"x": 1}}}, {"parity": []}, {"parity": {"x": 1}},
                    {"parity": {"timeout": 9}}, {"x": 1}, []):
            with self.assertRaises(pf.UsageError):
                pf.parse_lane(bad, "l")
        for entry in (None, {}, {"tests": ["t"], "env": {"a": 1}}, {"tests": ["t"], "workdir": ""},
                      {"tests": ["t"], "timeout": 59}):
            with self.assertRaises(pf.UsageError):
                pf.module_spec("m.py", entry)

    def test_lanes_manifest(self):
        self.assertEqual(pf.parse_lanes({"schema": pf.LANES_SCHEMA, "lanes": {"a": {"base": "a" * 40,
                                                                                   "reason": "r" * 20}}}, "x"),
                         {"a": "a" * 40})
        for bad in ({"schema": "x", "lanes": {}}, {"schema": pf.LANES_SCHEMA, "lanes": []},
                    {"schema": pf.LANES_SCHEMA, "lanes": {"a": {"base": "abc", "reason": "r" * 20}}},
                    {"schema": pf.LANES_SCHEMA, "lanes": {"a": {"base": "a" * 40}}},
                    {"schema": pf.LANES_SCHEMA, "lanes": {"a": {"base": "a" * 40, "reason": "r" * 20, "x": 1}}},
                    {"schema": pf.LANES_SCHEMA, "lanes": {"a": "x"}}, {"schema": pf.LANES_SCHEMA, "lanes": {}, "x": 1},
                    {"schema": pf.LANES_SCHEMA, "lanes": {"A!": {"base": "a" * 40, "reason": "r" * 20}}}):
            with self.assertRaises(pf.UsageError):
                pf.parse_lanes(bad, "x")

    def test_suite_lock_polls_off_the_main_thread_with_a_pause(self):
        import threading
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "l")
            fd = os.open(path, os.O_RDWR | os.O_CREAT)
            fcntl.flock(fd, fcntl.LOCK_EX)
            calls, real, seen = [], pf.fcntl.flock, {}

            def counting(f, op):
                calls.append(op)
                return real(f, op)

            def worker():
                try:
                    with pf.SuiteLock(path, 0.5):
                        seen["got"] = True
                except pf.LockTimeout as exc:
                    seen["timeout"] = str(exc)
            pf.fcntl.flock = counting
            try:
                th = threading.Thread(target=worker)
                th.start()
                th.join(10)
            finally:
                pf.fcntl.flock = real
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            self.assertIn("suite lock", seen.get("timeout", ""))
            self.assertLess(len(calls), 20)

    def test_suite_lock_restores_the_alarm_handler(self):
        with tempfile.TemporaryDirectory() as td:
            before = signal.getsignal(signal.SIGALRM)
            with pf.SuiteLock(str(Path(td) / "l"), 5):
                pass
            self.assertIs(signal.getsignal(signal.SIGALRM), before)

    def test_runner_cleans_output(self):
        r = pf.Runner("/tmp/x.lock", 1.0, 0, [("/real/path", "<tree>")])
        self.assertEqual(r.clean("\x1b[31m/real/path/a\x1b[0m"), "<tree>/a")


if __name__ == "__main__":
    unittest.main()
