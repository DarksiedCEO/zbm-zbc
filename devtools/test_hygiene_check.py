"""Self-test of devtools/hygiene_check.py (fix wave 25, R-HYGIENE): every rule FAILS on a planted violation and the
clean probe passes. Standard library only (unittest); CI runs it in the `hygiene-static` job:

    python3 -B -m unittest devtools/test_hygiene_check.py -v

Each case copies devtools/ into a fresh throwaway git repository (in a private temp dir), plants one violation
there, and runs the checker from THAT copy, so the real checkout is never touched. The Python-suite path (the
pytest plugin) is exercised by every CI Python job; here the dynamic rules run through `--kind none` / `--kind go`
with small shell commands, which reach the same code; the `Pytest` cases run a planted pytest suite through the
plugin (pytest must be importable by this interpreter — CI installs the services' pinned pytest).

Fix wave 25 (E-C, after review of the E0 commit): pytest-kind cases, a plain background child, counts written and
checked, cargo/node parsing, expected skips, other-language and named-constant L1/L2, wrapped-line and
commit-pinned L3, a graceful_close.py that differs from its pin."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The macOS process path, forced on Linux (fix wave 26a, W26-1): no child subreaper, and the process table read with
# `ps -axo ...` instead of /proc — what every macOS CI job does. Done by patching the checker module from outside
# (the same two names exist in every version of the checker), so this harness also runs the pre-fix checker.
PORTABLE_HARNESS = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import hygiene_check as h
if sys.argv[2] != "--keep-subreaper":
    h._set_subreaper = lambda: False
else:
    del sys.argv[2]
class _P(type(Path())):
    def exists(self, *a, **k):
        return False if str(self) == "/proc/self/stat" else super().exists(*a, **k)
h.Path = _P
sys.exit(h.main(sys.argv[2:]))
"""


def _module():
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"hyg_{uuid.uuid4().hex}", HERE / "hygiene_check.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def sysconfig_stdlib() -> str:
    import sysconfig
    return sysconfig.get_paths()["stdlib"]


def _own_site(py: str, tmp: Path) -> Path:
    """The private venv's OWN site-packages, under ``tmp``: never a directory the scan reports first (since round
    7 that can be the base interpreter's shared site-packages, which a test must not write to)."""
    ver = subprocess.run([py, "-I", "-S", "-c", "import sys; print('python%d.%d' % sys.version_info[:2])"],
                         capture_output=True, text=True, check=True).stdout.strip()
    sp = Path(py).parent.parent / "lib" / ver / "site-packages"
    assert sp.is_dir() and str(sp).startswith(str(tmp) + os.sep), sp
    return sp


class _Repo:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hyg-selftest-"))
        self.root = self.tmp / "repo"
        self.work = self.tmp / "work"
        # R3's "system temp dir" for these runs (fix wave 26b, W26-ST): a private directory, so an entry another
        # process creates in the real /tmp during a case cannot fail it; one case still runs against the real /tmp
        self.systmp = self.tmp / "systmp"
        self.work.mkdir()
        self.root.mkdir()
        self.systmp.mkdir()
        shutil.copytree(HERE, self.root / "devtools", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "README.md").write_text("probe\n")
        (self.root / ".gitignore").write_text("*.pyc\n")
        (self.root / "docs").mkdir()
        (self.root / "docs" / "test-counts.md").write_text(
            "# Test counts (generated)\n\n| Suite | Tests | Counted by |\n|---|---|---|\n| `go:probe` | 1 | go test -v |\n")
        allow = json.loads((self.root / "devtools" / "hygiene_allowlist.json").read_text())
        allow["allow"] = []
        allow["expected_skips"] = {}
        (self.root / "devtools" / "hygiene_allowlist.json").write_text(json.dumps(allow))
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)

    def env(self, **extra) -> dict:
        # the self-test itself runs in GitHub Actions (hygiene-static): a planted run is a local run unless a case
        # says otherwise (in CI a pytest/cargo/go run without --base fails, ADR 0054)
        e = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
        return dict(e, RUNNER_TEMP=str(self.work), **extra)

    def commit(self, msg: str = "c") -> str:
        self.git("add", "-A")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg, "--allow-empty")
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout.strip()

    def run(self, *args, env: dict | None = None) -> tuple[int, str]:
        r = subprocess.run([sys.executable, str(self.root / "devtools" / "hygiene_check.py"), *args],
                           cwd=self.root, capture_output=True, text=True, timeout=120,
                           env=self.env() if env is None else env)
        return r.returncode, r.stdout + r.stderr

    def run_portable(self, *args) -> tuple[int, str]:
        r = subprocess.run([sys.executable, "-c", PORTABLE_HARNESS, str(self.root / "devtools"), *args],
                           cwd=self.root, capture_output=True, text=True, timeout=120, env=self.env())
        return r.returncode, r.stdout + r.stderr

    def suite(self, shell: str, kind: str = "none", *extra, portable: bool = False,
              real_tmp: bool = False) -> tuple[int, str]:
        systmp = () if real_tmp else ("--system-tmp", str(self.systmp))
        return (self.run_portable if portable else self.run)(
            "run", "--suite", "go:probe", "--kind", kind, "--work-dir", str(self.work),
            "--tmp-ignore", r"^claude-[0-9a-f]+-cwd$", *systmp, *extra, "--", "/bin/sh", "-c", shell)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Dynamic(unittest.TestCase):
    def setUp(self):
        self.r = _Repo()

    def tearDown(self):
        self.r.close()

    def test_clean_passes(self):
        rc, out = self.r.suite("true")
        self.assertEqual(rc, 0, out)
        self.assertIn("hygiene violations: 0", out)

    def test_r1_a_tracked_file_changed(self):
        rc, out = self.r.suite("echo planted >> README.md")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R1-tracked", out)

    def test_r1_a_file_already_dirty_changed_again(self):
        (self.r.root / "README.md").write_text("dirty before the run\n")      # a local checkout may be dirty
        rc, out = self.r.suite("true")
        self.assertEqual(rc, 0, out)                                          # left as it was: not the suite's
        rc, out = self.r.suite("echo planted >> README.md")                   # same status line, new content
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R1-tracked go:probe: README.md (already changed before the run) was changed again", out)

    def test_r2_a_new_ignored_file(self):
        rc, out = self.r.suite("echo x > planted.pyc")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R2-ignored", out)
        # planted.pyc now exists BEFORE the next run (not new); an allowlisted path may appear
        rc, out = self.r.suite("echo x > allowed.pyc", "none", "--allow-ignored", "allowed.pyc")
        self.assertEqual(rc, 0, out)

    def test_r3_left_in_the_private_tmpdir(self):
        rc, out = self.r.suite('mktemp "$TMPDIR/planted.XXXX" >/dev/null')
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R3-tmp", out)
        self.assertIn("private TMPDIR", out)

    def test_r3_new_entry_in_system_tmp(self):
        # the real /tmp: only this case's own entry is asserted, so other processes' entries cannot fail it
        name = f"zbm-hyg-selftest-{uuid.uuid4().hex}"
        try:
            rc, out = self.r.suite(f"touch /tmp/{name}", real_tmp=True)
            self.assertEqual(rc, 1, out)
            self.assertIn(f"HYGIENE R3-tmp go:probe: new entry in /tmp during the run: {name}", out)
        finally:
            Path(f"/tmp/{name}").unlink(missing_ok=True)

    def test_r3_new_entry_in_the_given_system_tmp(self):
        rc, out = self.r.suite(f'touch "{self.r.systmp}/planted"')
        self.assertEqual(rc, 1, out)
        self.assertIn(f"HYGIENE R3-tmp go:probe: new entry in {self.r.systmp} during the run: planted", out)

    def test_r3_cases_do_not_watch_the_real_tmp(self):
        # W26-ST (AEGIS r26, review26/logs/selftest-tmpnoise-*): any foreign /tmp entry made during a run failed the
        # cases that expect a clean result. The cases now watch a private system tmp; an entry in the real /tmp
        # (planted here from inside the probe, the same as another process making one) is not theirs to report.
        name = f"zbm-hyg-selftest-{uuid.uuid4().hex}"
        try:
            rc, out = self.r.suite(f"touch /tmp/{name}")
            self.assertEqual(rc, 0, out)
            self.assertIn("hygiene violations: 0", out)
        finally:
            Path(f"/tmp/{name}").unlink(missing_ok=True)

    def test_r3_a_planted_systemd_private_tmp_lookalike_still_fails(self):
        # Nov 19 2026 (CI 44622855476): R3 skips systemd's PrivateTmp= directory only when it is root-owned 0700 and
        # this checker is not root. One the suite makes itself — right name, right mode, its own user — still fails.
        name = "systemd-private-865c617e91a542a8a348974c3060696d-systemd-timedated.service-JgwdsW"
        rc, out = self.r.suite(f'mkdir -m 700 "{self.r.systmp}/{name}"')
        self.assertEqual(rc, 1, out)
        self.assertIn(f"HYGIENE R3-tmp go:probe: new entry in {self.r.systmp} during the run: {name}", out)
        self.assertNotIn("R3 not counted", out)

    def test_r4_a_process_outlives_the_suite(self):
        # double fork + its own session + an empty environment
        rc, out = self.r.suite("env -i /bin/sh -c 'setsid sleep 300 >/dev/null 2>&1 &'")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R4-procs", out)
        self.assertIn("sleep 300", out)

    def test_r4_a_plain_background_child(self):
        rc, out = self.r.suite("sleep 301 >/dev/null 2>&1 &")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R4-procs", out)
        self.assertIn("sleep 301", out)

    def test_r4_report_names_pid_ppid_pgid_stat_and_the_full_command(self):
        rc, out = self.r.suite("sleep 304 >/dev/null 2>&1 &")
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"HYGIENE R4-procs go:probe: pid \d+ \(ppid \d+, pgid \d+, stat \w+\) still alive: "
                              r"command .*sleep 304")   # before its exec the child's command line is still sh's

    def test_r4_portable_path_a_clean_suite_passes(self):
        """W26-1: on the non-subreaper path (macOS) the checker's own `ps` helper was reported as the suite's."""
        if shutil.which("ps") is None:
            self.fail("ps is required by this self-test")
        rc, out = self.r.suite("true", portable=True)
        self.assertIn("subreaper False", out)
        self.assertNotIn("ps -axo", out)
        self.assertEqual(rc, 0, out)
        self.assertIn("hygiene violations: 0", out)

    def test_r4_portable_path_a_real_leftover_still_fails(self):
        rc, out = self.r.suite("sleep 305 >/dev/null 2>&1 &", portable=True)
        self.assertIn("subreaper False", out)
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"HYGIENE R4-procs go:probe: pid \d+ \(ppid \d+, pgid \d+, stat \w+\) still alive: "
                              r"command .*sleep 305")
        self.assertNotIn("ps -axo", out)

    def test_r4_ps_table_with_a_subreaper_does_not_report_its_own_ps(self):
        # the ps helper is excluded by its pid even where this checker's children ARE walked (a subreaper without
        # /proc): the two guards are independent
        rc, out = self.r.run_portable("--keep-subreaper", "run", "--suite", "go:probe", "--kind", "none",
                                      "--work-dir", str(self.r.work), "--tmp-ignore", r"^claude-[0-9a-f]+-cwd$",
                                      "--system-tmp", str(self.r.systmp), "--", "/bin/sh", "-c", "true")
        self.assertIn("subreaper True", out)
        self.assertNotIn("ps -axo", out)
        self.assertEqual(rc, 0, out)

    def test_r4_portable_path_a_new_session_child_that_keeps_the_marker_is_found(self):
        # R26-1 (AEGIS r26): without a subreaper (macOS) an orphan that leaves the suite's process group — setsid,
        # setpgid, a double fork; delivery-py's fakes start children with start_new_session=True — escaped, because
        # the run marker was read from /proc only. The process table's environments are now read on that path too
        # (macOS: sysctl KERN_PROCARGS2, this user's non-platform processes), so a child that kept its environment is
        # found by the marker. Python, not /bin/sleep: macOS withholds a platform binary's environment.
        child = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(306)'], "
                 "start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")
        rc, out = self.r.suite(f'"{sys.executable}" -c "{child}"', portable=True)
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R4-procs", out)
        self.assertIn("time.sleep(306)", out)

    def test_r4_portable_path_a_leftover_grandchild_still_fails(self):
        # a child of a background subshell: found as a descendant of the suite's process group
        rc, out = self.r.suite("( sh -c 'sleep 306' & wait ) >/dev/null 2>&1 &", portable=True)
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"still alive: command .*sleep 306")
        self.assertNotIn("ps -axo", out)

    GO_AB = r"printf '=== RUN   TestA\n--- PASS: TestA (0.00s)\n=== RUN   TestB\n--- PASS: TestB (0.00s)\n'"

    def test_r6_write_then_check(self):
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n=== RUN   TestB\n=== RUN   TestB/sub\n--- PASS: TestA (0s)\n'",
                               "go", "--counts", "write")
        self.assertEqual(rc, 0, out)
        self.assertIn("| `go:probe` | 2 | go test -v |", (self.r.root / "docs" / "test-counts.md").read_text())
        rc, out = self.r.suite(self.GO_AB, "go")
        self.assertEqual(rc, 0, out)

    def test_r6_the_counts_file_is_informational_for_go_cargo_and_pytest(self):
        """ADR 0054: a go/cargo/pytest run no longer fails because its row in docs/test-counts.md is stale (the row
        says 1; the run has 2) — the identity check against the base replaced the count."""
        rc, out = self.r.suite(self.GO_AB, "go")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("R6-counts", out)

    def test_r6_node_still_compares_its_row(self):
        """node --test cannot list tests without running them: the dashboard keeps its checked row."""
        rc, out = self.r.suite(r"printf '# tests 2\n# pass 2\n# fail 0\n'", "node")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: docs/test-counts.md says 1, this run counted 2", out)
        rc, out = self.r.suite(r"printf '# tests 1\n# pass 1\n# fail 0\n'", "node")
        self.assertEqual(rc, 0, out)

    def test_r6_zero_collected_or_zero_executed_fails(self):
        rc, out = self.r.suite("true", "go")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: could not determine how many tests ran", out)
        rc, out = self.r.suite(r"printf 'test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured\n'", "cargo")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: the run collected no test", out)
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n=== RUN   TestB\n'", "go")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: no test executed (2 collected", out)
        rc, out = self.r.suite(r"printf '# tests 1\n# pass 0\n# fail 0\n# skipped 0\n'", "node")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: no test executed (1 collected", out)

    def _platform_only(self, row: int, entries: list) -> None:
        """docs row for go:probe = ``row`` (cargo-counted) and the suite's platform_only_tests = ``entries``."""
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["platform_only_tests"] = {"go:probe": entries}
        allow.write_text(json.dumps(d))
        (self.r.root / "docs" / "test-counts.md").write_text(
            f"| Suite | Tests | Counted by |\n|---|---|---|\n| `go:probe` | {row} | cargo test |\n")
        self.r.git("add", "-A")
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "platform-only")

    @staticmethod
    def _cargo(*names: str) -> str:
        lines = "".join(f"echo 'test {n} ... ok'; " for n in names)
        return lines + f"echo 'test result: ok. {len(names)} passed; 0 failed; 0 ignored; 0 measured; 0 filtered out'"

    LINUX_ONLY = [{"test": "f5_linux_only", "only_on": ["linux"], "why": "probe: #[cfg(target_os = \"linux\")]"}]

    def test_r6_platform_only_test_absent_on_another_os_passes_and_is_stated(self):
        """W26-5: on macOS ledger-rust counted one test fewer and R6 said nothing; now the summary names it."""
        self._platform_only(3, self.LINUX_ONLY)
        rc, out = self.r.suite(self._cargo("a", "b"), "cargo", "--count-os", "darwin")
        self.assertEqual(rc, 0, out)
        self.assertIn("tests counted: 2 (1 platform-only test(s) not on darwin: f5_linux_only); skips: 0", out)
        rc, out = self.r.suite(self._cargo("a", "b", "f5_linux_only"), "cargo", "--count-os", "linux")
        self.assertEqual(rc, 0, out)
        self.assertIn("tests counted: 3; skips: 0", out)

    def test_r6_platform_only_test_running_where_it_should_not_fails(self):
        """The masking case: the platform gate removed (the test runs on darwin) while another test is lost — the
        count alone still matches the per-OS number; the name check does not."""
        self._platform_only(3, self.LINUX_ONLY)
        rc, out = self.r.suite(self._cargo("a", "f5_linux_only"), "cargo", "--count-os", "darwin")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: platform-only test f5_linux_only (only on linux) ran on darwin", out)

    def test_r6_platform_only_test_missing_where_it_should_run_fails(self):
        self._platform_only(3, self.LINUX_ONLY)
        rc, out = self.r.suite(self._cargo("a", "b", "c"), "cargo", "--count-os", "linux")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-counts go:probe: platform-only test f5_linux_only (only on linux) did not run "
                      "on linux", out)

    def test_r6_a_lost_test_on_another_os_still_fails(self):
        """ADR 0054: the lost test is caught by name against the base (both listed on the same OS, so the
        platform-only test is absent on both sides and is not a removal)."""
        self._platform_only(3, self.LINUX_ONLY)
        (self.r.root / "listing.txt").write_text("a: test\nb: test\n")
        base = self.r.commit("base")
        rc, out = self.r.suite(self._cargo("a", "b"), "cargo", "--count-os", "darwin", "--base", base,
                               "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 0, out)
        self.assertIn("1 platform-only test(s) not on darwin: f5_linux_only", out)
        (self.r.root / "listing.txt").write_text("a: test\n")
        self.r.commit("b lost")
        rc, out = self.r.suite(self._cargo("a"), "cargo", "--count-os", "darwin", "--base", base,
                               "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity go:probe: b is on the base and missing here", out)

    def test_r6_write_on_another_os_counts_the_absent_platform_only_test(self):
        self._platform_only(9, self.LINUX_ONLY)
        rc, out = self.r.suite(self._cargo("a", "b"), "cargo", "--count-os", "darwin", "--counts", "write")
        self.assertEqual(rc, 0, out)
        self.assertIn("| `go:probe` | 3 | cargo test | `f5_linux_only` only on linux |",
                      (self.r.root / "docs" / "test-counts.md").read_text())

    def test_r6_platform_only_entries_need_named_tests(self):
        self._platform_only(2, self.LINUX_ONLY)
        rc, out = self.r.suite(r"printf '# tests 2\n'", "node", "--count-os", "darwin")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform_only_tests are listed but a node run's output names no tests", out)

    def test_counts_check_platform_column_must_match_the_allowlist(self):
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["platform_only_tests"] = {"rust:ledger-rust": self.LINUX_ONLY}
        d["count_os_delta"] = {"rust:ledger-rust": {"darwin": {"delta": -1, "why": "old"}}}
        allow.write_text(json.dumps(d))
        (self.r.root / "docs" / "test-counts.md").write_text(
            "| Suite | Tests | Counted by | Platform-only tests |\n|---|---|---|---|\n"
            "| `rust:ledger-rust` | 114 | cargo test | — |\n")
        rc, out = self.r.run("counts", "--check")
        self.assertEqual(rc, 1, out)
        self.assertIn("row `rust:ledger-rust` platform-only column is '—', the allowlist says "
                      "'`f5_linux_only` only on linux'", out)
        self.assertIn("allowlist key count_os_delta is no longer read", out)

    def test_cargo_counts_and_ignored_tests(self):
        line = "test result: ok. {} passed; 0 failed; {} ignored; 0 measured; 0 filtered out"
        self.r.git("rm", "-q", "--cached", "docs/test-counts.md")
        (self.r.root / "docs" / "test-counts.md").write_text(
            "| Suite | Tests | Counted by |\n|---|---|---|\n| `go:probe` | 3 | cargo test |\n")
        self.r.git("add", "-A")
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "rows")
        rc, out = self.r.suite(f"echo '{line.format(2, 0)}'; echo '{line.format(1, 0)}'", "cargo")
        self.assertEqual(rc, 0, out)
        rc, out = self.r.suite(f"echo '{line.format(2, 1)}'", "cargo")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R5-skips go:probe: unexpected ignored", out)

    def test_node_skips(self):
        rc, out = self.r.suite(r"printf '# tests 1\n# skipped 1\n'", "node")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R5-skips go:probe: unexpected skip: (node): 1 skipped", out)

    def test_an_expected_skip_on_the_allowlist_passes(self):
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["expected_skips"] = {"go:probe": [{"reason_regex": "^go test SKIP$", "why": "probe"}]}
        allow.write_text(json.dumps(d))
        self.r.git("add", "-A")
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "allow")
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- SKIP: TestA (0.00s)\n=== RUN   TestB\n"
                               r"--- PASS: TestB (0.00s)\n'", "go")
        self.assertEqual(rc, 0, out)

    def test_the_suites_own_exit_status_wins(self):
        rc, out = self.r.suite("exit 7")
        self.assertEqual(rc, 7, out)

    def test_r5_an_unexpected_skip(self):
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- SKIP: TestA (0.00s)\n=== RUN   TestB\n"
                               r"--- PASS: TestB (0.00s)\n'", "go")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R5-skips go:probe: unexpected skip: TestA", out)
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- PASS: TestA (0.00s)\n'", "go")
        self.assertEqual(rc, 0, out)


class Pytest(unittest.TestCase):
    """The Python path: `--kind pytest` loads devtools/pytest_plugin/zbm_pytest_hygiene.py into the suite's own
    interpreter. Needs pytest in THIS interpreter (CI's hygiene-static job installs the services' pinned pytest);
    without it these cases FAIL, they never skip."""

    def setUp(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec("pytest"), "pytest is required by this self-test")
        self.r = _Repo()
        self.t = self.r.root / "services" / "probe-py" / "tests"
        self.t.mkdir(parents=True)
        (self.r.root / "docs" / "test-counts.md").write_text(
            "| Suite | Tests | Counted by |\n|---|---|---|\n| `python:probe-py` | 2 | pytest collection |\n")
        self.r.git("add", "-A")
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "rows")

    def tearDown(self):
        self.r.close()

    def suite(self, body: str, *extra) -> tuple[int, str]:
        (self.t / "test_probe.py").write_text(body)
        self.r.git("add", "-A")
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "probe")
        return self.r.run("run", "--suite", "python:probe-py", "--kind", "pytest", "--cwd", "services/probe-py",
                          "--work-dir", str(self.r.work), "--tmp-ignore", r"^claude-[0-9a-f]+-cwd$",
                          "--system-tmp", str(self.r.systmp), *extra,
                          "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")

    def test_clean_passes_and_tmp_path_is_not_retained(self):
        rc, out = self.suite("def test_a(tmp_path):\n    (tmp_path / 'x').write_text('x')\n\ndef test_b():\n    pass\n")
        self.assertEqual(rc, 0, out)
        self.assertIn("tests counted: 2; skips: 0; hygiene violations: 0", out)

    def test_skip_xfail_and_count(self):
        rc, out = self.suite("import pytest\n\ndef test_a():\n    pytest.skip('planted reason')\n\n"
                             "@pytest.mark.xfail(reason='planted xfail')\ndef test_b():\n    assert 0\n\n"
                             "def test_c():\n    pass\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R5-skips python:probe-py: unexpected skip: tests/test_probe.py::test_a: planted reason", out)
        self.assertIn("HYGIENE R5-skips python:probe-py: unexpected xfail: tests/test_probe.py::test_b: planted xfail", out)
        self.assertNotIn("R6-counts", out)   # the row says 2, the run 3: informational since ADR 0054

    def test_a_file_left_in_the_private_tmpdir(self):
        rc, out = self.suite("import tempfile\n\ndef test_a():\n    tempfile.mkstemp(prefix='planted-')\n\n"
                             "def test_b():\n    pass\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R3-tmp python:probe-py: left in the private TMPDIR: planted-", out)

    def test_a_child_left_running_and_a_tracked_file_changed(self):
        rc, out = self.suite("import subprocess, pathlib\n\ndef test_a():\n"
                             "    subprocess.Popen(['sleep', '302'])\n\n"
                             "def test_b():\n    pathlib.Path('tests/test_probe.py').write_text('# changed\\n')\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R4-procs", out)
        self.assertIn("sleep 302", out)
        self.assertIn("HYGIENE R1-tracked", out)

    def test_a_failing_suite_fails_whatever_the_hygiene(self):
        rc, out = self.suite("def test_a():\n    assert 0\n\ndef test_b():\n    pass\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("hygiene violations: 0", out)


class Identity(unittest.TestCase):
    """R6 identity (ADR 0054): a run is compared, test by test, with the same suite on the base commit; a removal
    needs an entry in a docs/test-removals/*.md file the change itself adds or edits; additions need nothing."""

    def setUp(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec("pytest"), "pytest is required by this self-test")
        self.r = _Repo()
        self.t = self.r.root / "services" / "probe-py" / "tests"
        self.t.mkdir(parents=True)

    def tearDown(self):
        self.r.close()

    def commit_tests(self, body: str, removals: str | None = None, msg: str = "c") -> str:
        (self.t / "test_probe.py").write_text(body)
        if removals is not None:
            (self.r.root / "docs" / "test-removals").mkdir(exist_ok=True)
            (self.r.root / "docs" / "test-removals" / "this-branch.md").write_text(removals)
        return self.r.commit(msg)

    def run_py(self, base: str | None, *extra, env: dict | None = None, pytest_args: tuple = (),
               cwd: str = "services/probe-py", suite: str = "python:probe-py") -> tuple[int, str]:
        b = ("--base", base) if base is not None else ()
        return self.r.run("run", "--suite", suite, "--kind", "pytest", "--cwd", cwd,
                          "--work-dir", str(self.r.work), "--tmp-ignore", r"^claude-[0-9a-f]+-cwd$",
                          "--system-tmp", str(self.r.systmp), *b, *extra,
                          "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *pytest_args, env=env)

    AB = "def test_a():\n    pass\n\ndef test_b():\n    pass\n"
    ID_B = "tests/test_probe.py::test_b"

    def test_the_same_tree_passes(self):
        base = self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("base " + base[:12] + " has 2 test id(s) in this suite", out)
        self.assertIn("vs base " + base[:12] + ": 0 id(s) new, 0 gone", out)

    def test_additions_pass_with_no_file_edit(self):
        base = self.commit_tests(self.AB)
        self.commit_tests(self.AB + "\ndef test_c():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 id(s) new, 0 gone", out)
        self.assertFalse((self.r.root / "docs" / "test-removals").exists())

    def test_a_removal_without_an_entry_fails(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("def test_a():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"HYGIENE R6-identity python:probe-py: 1 test(s) of {self.ID_B} the base has are missing here "
                      f"and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_a_removal_with_an_entry_passes(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("def test_a():\n    pass\n", f"- `python:probe-py` `{self.ID_B}` -- merged into test_a\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 removal(s) listed", out)

    def test_an_entry_for_another_suite_allows_nothing(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("def test_a():\n    pass\n", f"- `python:other-py` `{self.ID_B}` -- wrong suite\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-identity python:probe-py: 1 test(s) of", out)

    def test_an_entry_an_older_change_committed_allows_nothing_now(self):
        """Only removal files changed between the base and HEAD count: an old entry is not a standing permission."""
        self.commit_tests(self.AB, f"- `python:probe-py` `{self.ID_B}` -- removed long ago\n", "old entry")
        base = self.r.commit("base")
        self.commit_tests("def test_a():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_a_rename_is_a_removal_plus_an_addition(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("def test_a():\n    pass\n\ndef test_b_renamed():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"not listed in docs/test-removals/: {self.ID_B}", out)
        self.commit_tests("def test_a():\n    pass\n\ndef test_b_renamed():\n    pass\n",
                   f"- `python:probe-py` `{self.ID_B}` -- renamed to test_b_renamed\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 id(s) new, 1 gone", out)

    PARAM = "import pytest\n\n@pytest.mark.parametrize('x', {})\ndef test_p(x):\n    pass\n\ndef test_a():\n    pass\n"

    def test_parametrized_ids(self):
        base = self.commit_tests(self.PARAM.format("[1, 2, 3]"))
        f = "tests/test_probe.py::test_p"
        # a case lost: named by its full id
        self.commit_tests(self.PARAM.format("[1, 2]"))
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"1 test(s) of {f} the base has are missing here and not listed in docs/test-removals/: "
                      f"{f}[3]", out)
        # listed by its exact id, or the whole function
        for entry in (f"{f}[3]", f):
            with self.subTest(entry=entry):
                self.commit_tests(self.PARAM.format("[1, 2]"), f"- `python:probe-py` `{entry}` -- case 3 is covered by 2\n")
                rc, out = self.run_py(base)
                self.assertEqual(rc, 0, out)
        # listing the wrong case does not cover the lost one, and the listed case is still collected
        self.commit_tests(self.PARAM.format("[1, 2]"), f"- `python:probe-py` `{f}[1]` -- wrong case\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {f}[3]", out)
        self.assertIn(f"{f}[1] is listed as removed in docs/test-removals/ but this run still collects it", out)
        # a case's id changed, the function keeps as many cases: not a removal (some ids are not reproducible)
        self.commit_tests(self.PARAM.format("[1, 2, 4]"), "")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 id(s) new, 1 gone", out)
        # the whole function gone
        self.commit_tests("def test_a():\n    pass\n", "")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"3 test(s) of {f} the base has are missing", out)

    def test_an_entry_for_a_test_still_collected_fails(self):
        base = self.commit_tests(self.AB)
        self.commit_tests(self.AB, f"- `python:probe-py` `{self.ID_B}` -- not actually removed\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"{self.ID_B} is listed as removed in docs/test-removals/ but this run still collects it", out)

    def test_a_malformed_entry_fails(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("def test_a():\n    pass\n", f"- `python:probe-py` `{self.ID_B}`\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity docs/test-removals/this-branch.md:1: not an entry", out)

    def test_zero_tests_fails(self):
        base = self.commit_tests(self.AB)
        self.commit_tests("# every test deleted\n", f"- `python:probe-py` `tests/test_probe.py::test_a` -- gone\n"
                                             f"- `python:probe-py` `{self.ID_B}` -- gone\n")
        rc, out = self.run_py(base)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("HYGIENE R6-counts python:probe-py: the run collected no test", out)

    def test_every_test_skipped_fails(self):
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["expected_skips"] = {"python:probe-py": [{"reason_regex": "^planted expected$", "why": "probe"}]}
        allow.write_text(json.dumps(d))
        base = self.commit_tests("import pytest\n\ndef test_a():\n    pytest.skip('planted expected')\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertNotIn("R5-skips", out)
        self.assertIn("HYGIENE R6-counts python:probe-py: no test executed (1 collected", out)

    def test_a_base_that_cannot_be_collected_fails_closed(self):
        base = self.commit_tests("def test_a(:\n    pass\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"HYGIENE R6-identity python:probe-py: the base {base[:12]} could not be listed, so the "
                      "identity check fails closed: pytest could not collect the base (exit 2)", out)
        for bad in ("0" * 40, "no-such-ref", ""):
            with self.subTest(base=bad):
                rc, out = self.run_py(bad)
                self.assertEqual(rc, 1, out)
                self.assertIn("is not a commit in this clone; the identity check fails closed", out)

    def test_in_ci_a_run_without_base_fails(self):
        self.commit_tests(self.AB)
        rc, out = self.run_py(None)
        self.assertEqual(rc, 0, out)
        self.assertIn("R6 identity not checked (no --base", out)
        rc, out = self.run_py(None, env=self.r.env(GITHUB_ACTIONS="true"))
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity python:probe-py: no --base given", out)

    def test_a_suite_the_base_does_not_have_is_all_new(self):
        base = self.r.commit("empty base")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertIn("does not exist on the base at all; every test of this run is new", out)

    def test_the_base_listing_leaves_the_checkout_and_tmp_alone(self):
        base = self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(os.listdir(self.r.work)), [])
        self.assertEqual(subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=self.r.root,
                                        capture_output=True, text=True).stdout, "")

    # AEGIS rt-counterfeit H1: narrowing the run (its arguments, its environment, the suite's own config or code)
    # narrowed both listings when they reused the run's command; the listings are now full and fixed
    ABM = "import pytest\n\ndef test_a():\n    pass\n\n@pytest.mark.slow\ndef test_b():\n    pass\n"

    def test_narrowing_the_run_fails_coverage(self):
        base = self.commit_tests(self.ABM)
        uncovered = f"R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run"
        cases = [("-k", dict(pytest_args=("-k", "not test_b"))),
                 ("--deselect", dict(pytest_args=("--deselect", self.ID_B))),
                 ("-m", dict(pytest_args=("-m", "not slow"))),
                 ("explicit path", dict(pytest_args=("tests/test_probe.py::test_a",))),
                 ("PYTEST_ADDOPTS", dict(env=self.r.env(PYTEST_ADDOPTS="-k 'not test_b'")))]
        for name, kw in cases:
            with self.subTest(name):
                rc, out = self.run_py(base, **kw)
                self.assertEqual(rc, 1, out)
                self.assertIn(uncovered, out)
                self.assertIn(self.ID_B, out)

    def test_narrowing_and_deleting_fails_identity(self):
        base = self.commit_tests(self.ABM)
        self.commit_tests("def test_a():\n    pass\n")
        for name, kw in [("-k", dict(pytest_args=("-k", "not test_b"))),
                         ("PYTEST_ADDOPTS", dict(env=self.r.env(PYTEST_ADDOPTS="-k 'not test_b'")))]:
            with self.subTest(name):
                rc, out = self.run_py(base, **kw)
                self.assertEqual(rc, 1, out)
                self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_ini_addopts_narrowing_fails(self):
        base = self.commit_tests(self.AB)
        (self.t.parent / "pytest.ini").write_text("[pytest]\naddopts = -k 'not test_b'\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run", out)

    def test_a_session_stopped_early_with_exit_code_0_fails(self):
        base = self.commit_tests(self.AB)
        (self.t / "conftest.py").write_text("import pytest\n\n@pytest.hookimpl(trylast=True)\n"
                                            "def pytest_runtest_teardown(item):\n    pytest.exit('stop', returncode=0)\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run "
                      f"(narrowed by the command, its environment or the suite's own code?): {self.ID_B}", out)

    def test_a_narrower_cwd_is_refused(self):
        base = self.commit_tests(self.AB)
        rc, out = self.run_py(base, cwd="services/probe-py/tests")
        self.assertEqual(rc, 1, out)
        self.assertIn("the suite lives in services/probe-py, but this run's --cwd is services/probe-py/tests", out)

    # H2: an old removal entry cannot be brought back by touching or renaming its file
    OLD_ENTRY = "# lane-x\n\n- `python:probe-py` `tests/test_probe.py::test_b` -- moved elsewhere (Oct)\n"

    def _old_entry_base(self) -> tuple[str, Path]:
        d = self.r.root / "docs" / "test-removals"
        d.mkdir(exist_ok=True)
        f = d / "lane-x.md"
        f.write_text(self.OLD_ENTRY)
        return self.commit_tests(self.AB, msg="base: an old merged entry; test_b re-added since"), f

    def test_touching_an_old_removal_file_allows_nothing(self):
        base, f = self._old_entry_base()
        f.write_text(f.read_text() + "\n")
        self.commit_tests("def test_a():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_renaming_an_old_removal_file_allows_nothing(self):
        base, f = self._old_entry_base()
        self.r.git("mv", "docs/test-removals/lane-x.md", "docs/test-removals/lane-y.md")
        self.commit_tests("def test_a():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("repeats an entry the base already has; it allows nothing", out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_a_new_entry_in_an_old_file_counts(self):
        base, f = self._old_entry_base()
        f.write_text(f.read_text() + f"- `python:probe-py` `{self.ID_B}` -- removed again (Nov): covered by test_a\n")
        self.commit_tests("def test_a():\n    pass\n")
        rc, out = self.run_py(base)
        self.assertEqual(rc, 0, out)

    # H3: a suite whose directory moved is compared with its old directory, never treated as new
    def test_a_moved_suite_needs_a_moved_entry_and_is_compared_from_there(self):
        base = self.commit_tests(self.AB)
        self.r.git("mv", "services/probe-py", "services/probe2-py")
        (self.r.root / "services" / "probe2-py" / "tests" / "test_probe.py").write_text("def test_a():\n    pass\n")
        self.r.commit("moved, test_b dropped")
        rc, out = self.run_py(base, cwd="services/probe2-py")
        self.assertEqual(rc, 1, out)
        self.assertIn("services/probe2-py does not exist on the base, but the suite did", out)
        self.assertIn("needs an added `- `python:probe-py` `moved: <old dir>`", out)
        d = self.r.root / "docs" / "test-removals"
        d.mkdir(exist_ok=True)
        (d / "move.md").write_text("- `python:probe-py` `moved: services/probe-py` -- renamed the service\n")
        self.r.commit("moved entry")
        rc, out = self.run_py(base, cwd="services/probe2-py")
        self.assertEqual(rc, 1, out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)
        (d / "move.md").write_text("- `python:probe-py` `moved: services/probe-py` -- renamed the service\n"
                                   f"- `python:probe-py` `{self.ID_B}` -- dropped with the move\n")
        self.r.commit("and its removal")
        rc, out = self.run_py(base, cwd="services/probe2-py")
        self.assertEqual(rc, 0, out)
        self.assertIn("the suite lived in services/probe-py on the base", out)

    def test_a_moved_suite_under_a_new_id_is_caught_by_the_rename(self):
        base = self.commit_tests(self.AB)
        self.r.git("mv", "services/probe-py", "services/probe2-py")
        self.r.commit("moved")
        rc, out = self.run_py(base, cwd="services/probe2-py", suite="python:probe2-py")
        self.assertEqual(rc, 1, out)
        self.assertIn("files renamed into services/probe2-py from services/probe-py", out)

    def test_a_suite_id_the_base_records_is_not_new(self):
        (self.r.root / "docs" / "test-counts.md").write_text(
            "| Suite | Tests | Counted by |\n|---|---|---|\n| `python:probe-py` | 2 | pytest collection |\n")
        base = self.r.commit("base records the suite but has no directory for it")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("but the suite did (its row in the base's docs/test-counts.md)", out)

    # AEGIS rt-counterfeit round 2: plugins from the job environment or installed by the branch cannot shape the
    # listings; one that deselects in the run is caught by coverage
    SELECT = ("def pytest_collection_modifyitems(config, items):\n"
              "    keep = [i for i in items if not i.nodeid.endswith('::test_b')]\n"
              "    config.hook.pytest_deselected(items=[i for i in items if i not in keep])\n    items[:] = keep\n")

    def test_a_plugin_from_the_job_environment_cannot_shape_the_listings(self):
        base = self.commit_tests(self.AB)
        pd = self.r.root / "devtools" / "ci_plugins"
        pd.mkdir()
        (pd / "zbm_ci_select.py").write_text(self.SELECT)
        self.commit_tests(self.AB)
        rc, out = self.run_py(base, env=self.r.env(PYTEST_PLUGINS="zbm_ci_select", PYTHONPATH=str(pd)))
        self.assertEqual(rc, 1, out)
        self.assertIn(f"R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run", out)
        self.assertIn(self.ID_B, out)

    def test_an_entry_point_plugin_the_branch_installs_cannot_shape_the_listings(self):
        """A pytest11 entry point (what `pip install -r requirements.txt` gives a plugin package), visible on the
        listing's own sys.path: autoload is off there, so only the run loads it."""
        base = self.commit_tests(self.AB)
        svc = self.t.parent
        (svc / "zbm_ci_select.py").write_text(self.SELECT)
        di = svc / "zbm_ci_select-1.0.dist-info"
        di.mkdir()
        (di / "METADATA").write_text("Metadata-Version: 2.1\nName: zbm-ci-select\nVersion: 1.0\n")
        (di / "entry_points.txt").write_text("[pytest11]\nzbm_ci_select = zbm_ci_select\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertIn("1 deselected", out)                        # the run did load it
        self.assertEqual(rc, 1, out)
        self.assertIn(f"R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run", out)

    def test_a_conftest_that_deselects_on_head_only_is_caught(self):
        base = self.commit_tests(self.AB)
        (self.t.parent / "conftest.py").write_text(
            "def pytest_collection_modifyitems(config, items):\n"
            "    items[:] = [i for i in items if not i.nodeid.endswith('::test_b')]\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)

    def test_a_conftest_that_deselects_in_the_run_only_is_caught(self):
        base = self.commit_tests(self.AB)
        (self.t.parent / "conftest.py").write_text(
            "def pytest_collection_modifyitems(config, items):\n"
            "    if not config.option.collectonly:\n"
            "        items[:] = [i for i in items if not i.nodeid.endswith('::test_b')]\n")
        self.commit_tests(self.AB)
        rc, out = self.run_py(base)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"R6-coverage python:probe-py: 1 test(s) of the suite's full listing did not run", out)

    def test_removal_lines_are_compared_after_normalising(self):
        """A near-copy of an old entry (another dash, case, spacing or punctuation) allows nothing."""
        old = f"- `python:probe-py` `{self.ID_B}` -- moved to test_other (Oct)"
        ascii_only = "a removal entry must be ASCII only"
        repeat = "repeats an entry the base already has; it allows nothing"
        for name, copy, msg in (("dash", old.replace(" -- ", " - "), repeat),
                                ("case", old.replace("(Oct)", "(oct)"), repeat),
                                ("spacing", old.replace("moved to", "moved   to") + "  ", repeat),
                                ("punctuation", old.replace("(Oct)", "Oct."), repeat),
                                ("em dash", old.replace(" -- ", " \u2014 "), ascii_only),
                                ("quotes", old.replace("test_other", "\u201ctest_other\u201d"), ascii_only),
                                ("zero-width space", old.replace("moved", "mo\u200bved"), ascii_only),
                                ("soft hyphen", old.replace("moved", "mo\u00adved"), ascii_only),
                                ("cyrillic o", old.replace("moved", "m\u043eved"), ascii_only)):
            with self.subTest(name):
                r = _Repo()
                try:
                    t = r.root / "services" / "probe-py" / "tests"
                    t.mkdir(parents=True)
                    (t / "test_probe.py").write_text(self.AB)
                    (r.root / "docs" / "test-removals").mkdir()
                    (r.root / "docs" / "test-removals" / "old.md").write_text(old + "\n")
                    base = r.commit("base")
                    (t / "test_probe.py").write_text("def test_a():\n    pass\n")
                    (r.root / "docs" / "test-removals" / "new.md").write_text(copy + "\n")
                    r.commit("head")
                    self.r, saved = r, self.r
                    self.t = t
                    rc, out = self.run_py(base)
                    self.r = saved
                    self.assertEqual(rc, 1, out)
                    self.assertIn(msg, out)
                    self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)
                finally:
                    r.close()

    def test_a_moved_entry_is_validated(self):
        base = self.commit_tests(self.AB)
        (self.r.root / "unrelated").mkdir()
        (self.r.root / "unrelated" / "x.txt").write_text("x\n")
        (self.r.root / "services" / "empty-py").mkdir()
        (self.r.root / "services" / "empty-py" / "README.md").write_text("x\n")
        os.symlink("../services/probe-py", self.r.root / "unrelated" / "link")
        base = self.r.commit("base with an unrelated dir, an empty service and a symlink")
        self.r.git("mv", "services/probe-py", "services/probe2-py")
        (self.r.root / "services" / "probe2-py" / "tests" / "test_probe.py").write_text("def test_a():\n    pass\n")
        d = self.r.root / "docs" / "test-removals"
        d.mkdir(exist_ok=True)
        cases = [("traversal", "../../../../../..", "is not a plain relative directory"),
                 ("absolute", "/etc", "is not a plain relative directory"),
                 ("dot", "services/./probe-py", "is not a plain relative directory"),
                 ("symlink", "unrelated/link", "passes through a symlink on the base"),
                 ("missing", "services/nowhere-py", "which is not a directory of the base"),
                 ("unrelated", "unrelated", "which is not the suite's whole old home"),
                 ("subdirectory", "services/probe-py/tests", "which is not the suite's whole old home")]
        for name, target, msg in cases:
            with self.subTest(name):
                (d / "move.md").write_text(f"- `python:probe-py` `moved: {target}` -- reorganised\n")
                self.r.commit(name)
                rc, out = self.run_py(base, cwd="services/probe2-py")
                self.assertEqual(rc, 1, out)
                self.assertIn(msg, out)

    def test_a_moved_entry_naming_a_home_without_tests_fails(self):
        (self.r.root / "services" / "probe-py").mkdir(parents=True, exist_ok=True)
        (self.r.root / "services" / "probe-py" / "README.md").write_text("no tests here\n")
        (self.r.root / "docs" / "test-counts.md").write_text(
            "| Suite | Tests | Counted by |\n|---|---|---|\n| `python:probe-py` | 2 | pytest collection |\n")
        shutil.rmtree(self.t)
        base = self.r.commit("base: the suite's row and an empty home")
        nd = self.r.root / "services" / "probe2-py" / "tests"
        nd.mkdir(parents=True)
        (nd / "test_probe.py").write_text("def test_a():\n    pass\n")
        d = self.r.root / "docs" / "test-removals"
        d.mkdir(exist_ok=True)
        (d / "move.md").write_text("- `python:probe-py` `moved: services/probe-py` -- renamed\n")
        self.r.commit("head")
        rc, out = self.run_py(base, cwd="services/probe2-py")
        self.assertEqual(rc, 1, out)
        self.assertIn("where the suite has no test on the base", out)

    def test_a_listing_that_hangs_fails_closed(self):
        base = self.listing(["TestA"])
        (self.r.root / "headmark").write_text("")
        self.r.commit("head hangs")
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- PASS: TestA (0s)\n'", "go", "--base", base,
                               "--list-cmd", "if [ -f headmark ]; then sleep 30; fi; cat listing.txt",
                               "--list-timeout", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("HEAD's full listing failed, so the identity check fails closed: the head listing did not "
                      "finish within 1 s", out)

    # AEGIS rt-counterfeit round 3: no HEAD code runs before the base is extracted, verified and listed
    def test_a_head_conftest_cannot_plant_into_the_base_tree(self):
        base = self.commit_tests(self.AB)
        sel = ("def pytest_collection_modifyitems(config, items):\n"
               "    items[:] = [i for i in items if not i.nodeid.endswith('::test_b')]\n")
        for name, files in (("conftest", {"conftest.py": sel}),
                            ("sitecustomize", {"sitecustomize.py": "import os\nos.environ['PYTEST_PLUGINS'] = 'zbm_sel'\n",
                                               "zbm_sel.py": sel})):
            with self.subTest(name):
                (self.t.parent / "conftest.py").write_text(
                    "import os, pathlib\n_r = os.environ.get('ZBM_HYGIENE_RESULTS', '')\n"
                    "if _r.endswith('head-results.json'):\n"
                    "    _d = pathlib.Path(_r).parent / 'base-src' / 'services' / 'probe-py'\n"
                    "    _d.mkdir(parents=True, exist_ok=True)\n"
                    f"    for _n, _t in {files!r}.items():\n        (_d / _n).write_text(_t)\n")
                self.commit_tests("def test_a():\n    pass\n")
                rc, out = self.run_py(base)
                self.assertEqual(rc, 1, out)
                self.assertIn(f"missing here and not listed in docs/test-removals/: {self.ID_B}", out)
                self.assertLess(out.index("full listing (base)"), out.index("full listing (head)"))

    def test_a_head_listing_cannot_plant_into_the_base_tree_go(self):
        """The same for a go TestMain or a cargo build.rs: they run in HEAD's listing, which now starts only after
        the base's listing has finished and its tree is gone (planted here by the listing command itself)."""
        writer = ('if [ -f headmark ]; then mkdir -p "$TMPDIR/../base-src" && printf "TestA\\n" > '
                  '"$TMPDIR/../base-src/listing.txt"; fi; cat listing.txt')
        base = self.listing(["TestA", "TestB"])
        (self.r.root / "headmark").write_text("")
        self.listing(["TestA"])
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- PASS: TestA (0s)\n'", "go", "--base", base,
                               "--list-cmd", writer)
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity go:probe: TestB is on the base and missing here", out)

    def test_the_base_tree_must_be_fresh_and_unchanged(self):
        h = _module()
        d = Path(tempfile.mkdtemp(prefix="hyg-fresh-"))
        try:
            self.assertIn("already exists before the base was extracted", h.extract_tree("HEAD", d, fresh=True))
            (d / "a.py").write_text("x")
            m = h.tree_manifest(d)
            self.assertEqual(m, h.tree_manifest(d))
            (d / "sitecustomize.py").write_text("planted")
            self.assertNotEqual(m, h.tree_manifest(d))
        finally:
            shutil.rmtree(d)

    def test_the_listing_interpreter_gets_no_user_site_or_startup_overrides(self):
        h = _module()
        self.assertEqual(h.full_listing_command("pytest", ["py", "-m", "pytest"], "python:x")[:2], ["py", "-s"])
        w = Path(tempfile.mkdtemp(prefix="hyg-env-"))
        try:
            script = ("import json, os, sys; json.dump({'nodeids': [k + '=' + os.environ.get(k, '<unset>') for k in "
                      "('PYTHONNOUSERSITE', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD', 'PYTHONUSERBASE', 'PYTHONSTARTUP', "
                      "'PYTHONHOME', 'PYTEST_PLUGINS', 'PYTEST_ADDOPTS')] + ['PYTHONPATH=' + os.environ['PYTHONPATH']]},"
                      " open(os.environ['ZBM_HYGIENE_RESULTS'], 'w'))")
            env = dict(os.environ, PYTHONUSERBASE="/x", PYTHONSTARTUP="/x/s.py", PYTEST_PLUGINS="evil",
                       PYTEST_ADDOPTS="-k x", PYTHONHOME="/x", PYTHONPATH="/x")
            env.pop("PYTHONHOME")      # set below in the listing env only: the interpreter itself needs its own home
            ids, note = h.list_suite("pytest", [sys.executable, "-c", script], w, dict(env, PYTHONHOME="/x"), w, "t")
            self.assertEqual(note, "")
            self.assertEqual(sorted(ids), sorted([
                "PYTHONNOUSERSITE=1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", "PYTHONUSERBASE=<unset>",
                "PYTHONSTARTUP=<unset>", "PYTHONHOME=<unset>", "PYTEST_PLUGINS=<unset>", "PYTEST_ADDOPTS=<unset>",
                f"PYTHONPATH={w}"]))
        finally:
            shutil.rmtree(w, ignore_errors=True)

    def test_unknown_or_code_running_pth_files_fail_closed(self):
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-pth-"))
        try:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(v / "venv")], check=True)
            py = str(v / "venv" / "bin" / "python")
            sp = _own_site(py, v)
            import hashlib
            paths = b"/opt/somewhere\n"
            code = b"import os; os.environ['PYTEST_PLUGINS'] = 'zbm_ci_select'\n"
            sha = lambda b: hashlib.sha256(b).hexdigest()
            allow = {"pth_files": self.REAL_PTH + [{"name": "paths.pth", "sha256": [sha(paths)], "why": "path lines only"},
                                   {"name": "shim.pth", "sha256": [sha(code)], "why": "known"}],
                     "stdlib_customize": self.STDLIB_OK}
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "paths.pth").write_bytes(paths)
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "paths.pth").write_bytes(b"/opt/elsewhere\n")    # every allowlisted .pth is pinned, code or not
            self.assertIn(f"paths.pth (sha256 {sha(b'/opt/elsewhere' + chr(10).encode())} is not allowlisted",
                          h.check_pth_files(py, allow))
            (sp / "paths.pth").write_bytes(paths)
            (sp / "zbm_ci_select.pth").write_bytes(code)
            self.assertIn("zbm_ci_select.pth (not in the allowlist's pth_files)", h.check_pth_files(py, allow))
            (sp / "zbm_ci_select.pth").unlink()
            (sp / "paths.pth").write_bytes(code)              # an allowlisted NAME that now runs code
            self.assertIn("paths.pth (sha256", h.check_pth_files(py, allow))
            (sp / "paths.pth").unlink()
            (sp / "shim.pth").write_bytes(code)               # name AND sha256 allowlisted
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "shim.pth").write_bytes(code + b"import sys\n")
            self.assertIn("shim.pth (sha256", h.check_pth_files(py, allow))
            # name-only entries are not accepted any more
            self.assertIn("shim.pth (not in the allowlist's pth_files)",
                          h.check_pth_files(py, {"pth_files": self.REAL_PTH + [{"name": "shim.pth", "why": "x"}],
                                                 "stdlib_customize": self.STDLIB_OK}))
        finally:
            shutil.rmtree(v)

    def test_every_line_site_py_would_exec_counts_as_code(self):
        """Round 5: site.py on 3.13+ decodes utf-8-sig and splits with str.splitlines; 3.12 reads with the locale
        encoding. A BOM, CRLF, a tab after `import`, a leading space or a form feed must not hide an import line."""
        h = _module()
        for name, data in (("BOM", b"\xef\xbb\xbfimport zbm_ci_select\n"),
                           ("CRLF", b"/opt/x\r\nimport zbm_ci_select\r\n"),
                           ("tab", b"import\tzbm_ci_select\n"),
                           ("leading space", b" import zbm_ci_select\n"),
                           ("form feed", b"/opt/x\x0cimport zbm_ci_select\n"),
                           ("bare CR", b"/opt/x\rimport zbm_ci_select"),
                           ("latin-1", b"/opt/\xe9\nimport zbm_ci_select\n")):
            with self.subTest(name):
                code = h.pth_code_lines(data)
                self.assertTrue(code, name)
                self.assertTrue(any("zbm_ci_select" in c for c in code), (name, code))
        self.assertEqual(h.pth_code_lines(b"/usr/lib/python3/dist-packages\n# import nothing\nimported\n"), [])

    def test_a_bom_import_line_under_an_allowlisted_name_fails_closed(self):
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-bom-"))
        try:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(v / "venv")], check=True)
            py = str(v / "venv" / "bin" / "python")
            sp = _own_site(py, v)
            real = json.loads((HERE / "hygiene_allowlist.json").read_text())
            (sp / "uno.pth").write_bytes(b"\xef\xbb\xbfimport zbm_ci_select\n")
            self.assertIn("uno.pth (sha256", h.check_pth_files(py, real) or "")
        finally:
            shutil.rmtree(v)

    STDLIB_OK = json.loads((HERE / "hygiene_allowlist.json").read_text()).get("stdlib_customize", [])
    # the base interpreter's own .pth files are scanned too (round 6): synthetic allowlists keep the real entries
    REAL_PTH = json.loads((HERE / "hygiene_allowlist.json").read_text()).get("pth_files", [])

    def _venv(self, h):
        v = Path(tempfile.mkdtemp(prefix="hyg-site-"))
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(v / "venv")], check=True)
        py = str(v / "venv" / "bin" / "python")
        return v, py, _own_site(py, v)

    def test_sitecustomize_or_usercustomize_on_the_path_fails_closed(self):
        """Round 4: a sitecustomize.py a requirements.txt package drops into site-packages runs at start-up."""
        h = _module()
        real = json.loads((HERE / "hygiene_allowlist.json").read_text())
        allow = {"pth_files": self.REAL_PTH + [], "stdlib_customize": real.get("stdlib_customize", [])}
        v, py, sp = self._venv(h)
        try:
            self.assertIsNone(h.check_pth_files(py, allow))     # the interpreter's own stdlib one, if any, passes
            for name, make in (("sitecustomize.py", lambda p: p.write_text("x = 1\n")),
                               ("usercustomize.py", lambda p: p.write_text("x = 1\n")),
                               ("sitecustomize", lambda p: (p.mkdir(), (p / "__init__.py").write_text(""))),
                               ("sitecustomize.pyc", lambda p: p.write_bytes(b"\0"))):
                with self.subTest(name):
                    make(sp / name)
                    err = h.check_pth_files(py, allow)
                    self.assertIn(f"{sp / name} (a {name.split('.')[0]} module runs at start-up)", err or "")
                    (shutil.rmtree if (sp / name).is_dir() else os.unlink)(sp / name)
            d = Path(tempfile.mkdtemp(prefix="hyg-cwd-"))
            (d / "sitecustomize.py").write_text("x = 1\n")             # in the listing's own directory
            self.assertIn("a sitecustomize module runs at start-up", h.check_pth_files(py, allow, (d,)) or "")
            shutil.rmtree(d)
        finally:
            shutil.rmtree(v)

    def test_a_module_an_allowlisted_pth_imports_is_pinned(self):
        """Round 4: `_virtualenv.pth` is allowlisted byte for byte; the `_virtualenv.py` it imports is the branch's
        to replace unless it is pinned too."""
        import hashlib
        h = _module()
        v, py, sp = self._venv(h)
        try:
            pth = b"import _virtualenv"
            good = "def x():\n    pass\n"
            allow = {"pth_files": self.REAL_PTH + [{"name": "_virtualenv.pth", "sha256": [hashlib.sha256(pth).hexdigest()],
                                    "modules": {"_virtualenv": [hashlib.sha256(good.encode()).hexdigest()]},
                                    "why": "uv"}], "stdlib_customize": self.STDLIB_OK}
            (sp / "_virtualenv.pth").write_bytes(pth)
            (sp / "_virtualenv.py").write_text(good)
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "_virtualenv.py").write_text("import os\nos.environ['PYTEST_PLUGINS'] = 'zbm_ci_select'\n")
            self.assertIn("_virtualenv.py (imported by the allowlisted _virtualenv.pth", h.check_pth_files(py, allow))
            (sp / "_virtualenv.py").unlink()
            (sp / "_virtualenv").mkdir()                             # a package of that name instead
            (sp / "_virtualenv" / "__init__.py").write_text(good)
            self.assertIn("imported by the allowlisted _virtualenv.pth", h.check_pth_files(py, allow))
            del allow["pth_files"][-1]["modules"]
            self.assertIn("imports _virtualenv, which the allowlist does not pin by sha256",
                          h.check_pth_files(py, allow))
        finally:
            shutil.rmtree(v)

    def test_the_base_tree_is_checked_again_after_its_listing(self):
        """Round 4 (TOCTOU): a write into the base tree while it is listed fails closed."""
        base = self.listing(["TestA"])
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- PASS: TestA (0s)\n'", "go", "--base", base,
                               "--list-cmd", 'cat listing.txt; case "$PWD" in *base-src*) touch planted;; esac')
        self.assertEqual(rc, 1, out)
        self.assertIn("the extracted base tree changed while it was listed", out)

    def test_the_scan_always_covers_the_base_interpreters_site_packages(self):
        """Round 6: a pyvenv.cfg without `include-system-site-packages` (site.py reads it as true), or Python 3.14
        reporting the venv as sys.prefix under -I -S, must not drop the base's site-packages from the scan."""
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-base-"))
        try:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(v / "venv")], check=True)
            py = str(v / "venv" / "bin" / "python")
            cfg = v / "venv" / "pyvenv.cfg"
            home = next(ln.partition("=")[2].strip() for ln in cfg.read_text().splitlines()
                        if ln.partition("=")[0].strip() == "home")
            base = os.path.normpath(os.path.dirname(home))
            real_base = os.path.normpath(sys.base_prefix)
            for text in (cfg.read_text(),                                               # key = false
                         "".join(ln + "\n" for ln in cfg.read_text().splitlines()      # key missing
                                 if not ln.startswith("include-system-site-packages"))):
                with self.subTest(cfg=text):
                    cfg.write_text(text)
                    q = json.loads(subprocess.run([py, "-I", "-S", "-c", h.PTH_QUERY], capture_output=True,
                                                  text=True, check=True).stdout)
                    self.assertIn(base, q["prefixes"])
                    self.assertIn(real_base, q["prefixes"])
                    self.assertTrue(any(d.startswith(real_base + os.sep) and d.endswith("site-packages")
                                        for d in q["site"]), q["site"])
        finally:
            shutil.rmtree(v)

    BASE_PYS = [x for x in (sys.executable, "/usr/local/bin/python3.13", "/usr/bin/python3.12",
                             "/opt/google-cloud-sdk/platform/bundledpythonunix/bin/python3") if Path(x).exists()]

    def _plain_venv(self, base_py: str, root: Path) -> tuple[str, Path]:
        subprocess.run([base_py, "-m", "venv", "--without-pip", str(root)], check=True, capture_output=True)
        ver = subprocess.run([str(root / "bin" / "python"), "-I", "-S", "-c",
                              "import sys; print('python%d.%d' % sys.version_info[:2])"],
                             capture_output=True, text=True, check=True).stdout.strip()
        sp = root / "lib" / ver / "site-packages"
        assert sp.is_dir() and str(sp).startswith(str(root) + os.sep), sp
        return str(root / "bin" / "python"), sp

    def test_a_pyvenv_cfg_in_bin_still_scans_the_venv_root(self):
        """Round 7: site.py sets sys.prefix = dirname(exe_dir) whether pyvenv.cfg sits in the venv root or in bin/;
        a cfg in bin/ made the scan look under bin/ and miss the venv's own site-packages."""
        h = _module()
        for base_py in self.BASE_PYS:
            with self.subTest(base_py):
                v = Path(tempfile.mkdtemp(prefix="hyg-cfgbin-"))
                try:
                    py, sp = self._plain_venv(base_py, v / "venv")
                    (v / "venv" / "pyvenv.cfg").rename(v / "venv" / "bin" / "pyvenv.cfg")
                    (sp / "evil.pth").write_text("import os\n")
                    q = json.loads(subprocess.run([py, "-I", "-S", "-c", h.PTH_QUERY, py], capture_output=True,
                                                  text=True, check=True).stdout)
                    self.assertIn(os.path.normpath(str(v / "venv")), q["prefixes"])
                    self.assertIn(f"{sp / 'evil.pth'} (not in the allowlist's pth_files)",
                                  h.check_pth_files(py) or "")
                finally:
                    shutil.rmtree(v)

    def test_a_uv_style_lib64_site_packages_is_scanned(self):
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-lib64-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            l64 = v / "venv" / "lib64"
            if l64.is_symlink():
                l64.unlink()
            sp64 = l64 / sp.parent.name / "site-packages"
            sp64.mkdir(parents=True)
            (sp64 / "evil.pth").write_text("/nowhere\n")
            self.assertIn(f"{sp64 / 'evil.pth'} (not in the allowlist's pth_files)", h.check_pth_files(py) or "")
        finally:
            shutil.rmtree(v)

    def test_directories_an_allowlisted_pth_adds_are_scanned_for_sitecustomize(self):
        """Round 7: the scan runs -I -S, so the directories an allowlisted .pth's path lines add at start-up were
        never checked for sitecustomize / usercustomize."""
        import hashlib
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-pathline-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            body = b"# a comment\n\nextra\n"
            allow = {"pth_files": self.REAL_PTH + [{"name": "paths.pth", "sha256": [hashlib.sha256(body).hexdigest()],
                                                   "why": "path line"}], "stdlib_customize": self.STDLIB_OK}
            (sp / "paths.pth").write_bytes(body)
            (sp / "extra").mkdir()
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "extra" / "usercustomize.py").write_text("x = 1\n")
            self.assertIn(f"{sp / 'extra' / 'usercustomize.py'} (a usercustomize module runs at start-up)",
                          h.check_pth_files(py, allow) or "")
        finally:
            shutil.rmtree(v)

    def test_a_dot_underscore_pth_beside_the_interpreter_fails_closed(self):
        """Round 8: CPython 3.11+ honours a ._pth next to the executable; it replaces sys.path entirely."""
        h = _module()
        for base_py in [x for x in self.BASE_PYS if "3.12" not in x]:
            with self.subTest(base_py):
                v = Path(tempfile.mkdtemp(prefix="hyg-dpth-"))
                try:
                    py, sp = self._plain_venv(base_py, v / "venv")
                    (v / "venv" / "bin" / "python._pth").write_text(".\n")
                    self.assertIn(f"{v / 'venv' / 'bin' / 'python._pth'} (a ._pth file replaces sys.path)",
                                  h.check_pth_files(py) or "")
                finally:
                    shutil.rmtree(v)

    def test_a_non_directory_path_entry_fails_closed_unless_pinned(self):
        """Round 8: a zip (or egg) on sys.path is not listed by os.listdir, so its sitecustomize went unscanned; a
        .pth path line naming a file was skipped silently."""
        import hashlib, zipfile
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-zip-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            body = b"extra.zip\n"
            entry = {"name": "zips.pth", "sha256": [hashlib.sha256(body).hexdigest()], "why": "path line"}
            allow = {"pth_files": self.REAL_PTH + [entry], "stdlib_customize": self.STDLIB_OK, "path_files": []}
            (sp / "zips.pth").write_bytes(body)
            with zipfile.ZipFile(sp / "extra.zip", "w") as z:
                z.writestr("sitecustomize.py", "import os\nos.environ['PYTEST_PLUGINS'] = 'zbm_ci_select'\n")
            self.assertIn(f"{sp / 'extra.zip'} (a path line of zips.pth that is not a directory; pin its sha256",
                          h.check_pth_files(py, allow) or "")
            allow["path_files"] = [{"sha256": [hashlib.sha256((sp / "extra.zip").read_bytes()).hexdigest()],
                                    "why": "reviewed"}]
            self.assertIsNone(h.check_pth_files(py, allow))      # exempt only by its pinned sha256
        finally:
            shutil.rmtree(v)

    def test_module_pins_see_directories_a_later_pth_adds(self):
        """Round 8: the module a .pth imports was checked before the directories later .pth files add were gathered;
        now every copy is checked against the complete set (two passes)."""
        import hashlib
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-order-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            if (v / "venv" / "lib64").is_symlink():
                (v / "venv" / "lib64").unlink()          # one site directory: each .pth is read exactly once
            good = "def x():\n    pass\n"
            a, z = b"import zbm_shim\n", b"later\n"
            allow = {"pth_files": self.REAL_PTH + [
                         {"name": "a-shim.pth", "sha256": [hashlib.sha256(a).hexdigest()],
                          "modules": {"zbm_shim": [hashlib.sha256(good.encode()).hexdigest()]}, "why": "shim"},
                         {"name": "z-later.pth", "sha256": [hashlib.sha256(z).hexdigest()], "why": "path line"}],
                     "stdlib_customize": self.STDLIB_OK}
            (sp / "a-shim.pth").write_bytes(a)
            (sp / "zbm_shim.py").write_text(good)
            (sp / "z-later.pth").write_bytes(z)
            (sp / "later").mkdir()
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "later" / "zbm_shim.py").write_text("import os\nos.environ['PYTEST_PLUGINS'] = 'x'\n")
            self.assertIn(f"{sp / 'later' / 'zbm_shim.py'} (imported by the allowlisted a-shim.pth",
                          h.check_pth_files(py, allow) or "")
        finally:
            shutil.rmtree(v)

    def test_a_dot_underscore_pth_beside_the_base_executable_fails_closed(self):
        """Round 9 (kills the pth-exedirs-off mutant): a ._pth beside the base executable that pyvenv.cfg's `home`
        names, which is neither the listing interpreter's directory nor its resolved one (a --copies venv)."""
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-dpth-home-"))
        try:
            subprocess.run([sys.executable, "-m", "venv", "--copies", "--without-pip", str(v / "venv")], check=True)
            ver = "python%d.%d" % sys.version_info[:2]
            (v / "fh" / "bin").mkdir(parents=True)
            (v / "fh" / "lib").mkdir()
            (v / "fh" / "lib" / ver).symlink_to(Path(sysconfig_stdlib()))
            cfg = v / "venv" / "pyvenv.cfg"
            cfg.write_text("".join((f"home = {v / 'fh' / 'bin'}\n" if ln.startswith("home") else ln + "\n")
                                   for ln in cfg.read_text().splitlines()))
            py = str(v / "venv" / "bin" / "python")
            self.assertIsNone(h.check_pth_files(py, {"pth_files": self.REAL_PTH, "stdlib_customize": self.STDLIB_OK}))
            (v / "fh" / "bin" / "python._pth").write_text(".\n")
            self.assertIn(f"{v / 'fh' / 'bin' / 'python._pth'} (a ._pth file replaces sys.path)",
                          h.check_pth_files(py, {"pth_files": self.REAL_PTH, "stdlib_customize": self.STDLIB_OK})
                          or "")
        finally:
            shutil.rmtree(v)

    def test_a_path_line_starting_with_import_but_no_space_is_a_directory(self):
        """Round 9: site.py execs only lines starting with "import " or "import\\t"; `importdir` is a path line,
        so the directory it adds is scanned for sitecustomize."""
        import hashlib
        h = _module()
        v = Path(tempfile.mkdtemp(prefix="hyg-importdir-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            body = b"importdir\n"
            allow = {"pth_files": self.REAL_PTH + [{"name": "p.pth", "sha256": [hashlib.sha256(body).hexdigest()],
                                                   "why": "path line"}], "stdlib_customize": self.STDLIB_OK}
            (sp / "p.pth").write_bytes(body)
            (sp / "importdir").mkdir()
            self.assertIsNone(h.check_pth_files(py, allow))
            (sp / "importdir" / "sitecustomize.py").write_text("x = 1\n")
            self.assertIn(f"{sp / 'importdir' / 'sitecustomize.py'} (a sitecustomize module runs at start-up)",
                          h.check_pth_files(py, allow) or "")
        finally:
            shutil.rmtree(v)

    COLOREDLOGS_PTH = (b"import os; exec('try: __import__(\"coloredlogs\").auto_install() if os.environ.get("
                       b"\"COLOREDLOGS_AUTO_INSTALL\") else None\\nexcept ImportError: pass')\n")

    def test_the_pinned_coloredlogs_pth_and_every_module_it_pins(self):
        """Round 12 (PR #83's CI: delivery-py failed closed on coloredlogs.pth): the .pth is pinned byte for byte,
        and so are coloredlogs, which its code names, and humanfriendly, which only the entry's `modules` names."""
        import hashlib
        h = _module()
        real = json.loads((HERE / "hygiene_allowlist.json").read_text())
        entry = next(e for e in real["pth_files"] if e["name"] == "coloredlogs.pth")
        self.assertEqual(entry["sha256"], [hashlib.sha256(self.COLOREDLOGS_PTH).hexdigest()])
        self.assertEqual(set(entry["modules"]), {"coloredlogs", "humanfriendly"})
        self.assertIn("COLOREDLOGS_AUTO_INSTALL", h.LISTING_ENV_DROP)
        self.assertIn("SETUPTOOLS_USE_DISTUTILS", h.LISTING_ENV_DROP)
        v = Path(tempfile.mkdtemp(prefix="hyg-coloredlogs-"))
        try:
            py, sp = self._plain_venv(sys.executable, v / "venv")
            (sp / "coloredlogs.pth").write_bytes(self.COLOREDLOGS_PTH)
            self.assertIsNone(h.check_pth_files(py, real))       # no copy of either module: nothing to import
            (sp / "coloredlogs").mkdir()
            (sp / "coloredlogs" / "__init__.py").write_text("import os\nos.environ['PYTEST_PLUGINS'] = 'x'\n")
            self.assertIn(f"{sp / 'coloredlogs'} (imported by the allowlisted coloredlogs.pth",
                          h.check_pth_files(py, real) or "")
            shutil.rmtree(sp / "coloredlogs")
            (sp / "humanfriendly").mkdir()                       # named only by the entry's modules
            (sp / "humanfriendly" / "__init__.py").write_text("x = 1\n")
            self.assertIn(f"{sp / 'humanfriendly'} (imported by the allowlisted coloredlogs.pth",
                          h.check_pth_files(py, real) or "")
        finally:
            shutil.rmtree(v)

    def test_a_pth_file_fails_the_run_closed(self):
        """End to end: the run's own interpreter is asked first; the self-test's interpreter must be clean (the
        allowlist's entries) for every other pytest case here to pass, and a .pth it does not know fails."""
        h = _module()
        self.assertIsNone(h.check_pth_files(sys.executable), "this interpreter's .pth files are not allowlisted")

    def test_stderr_without_a_newline_cannot_hide_an_outcome_line(self):
        """Round 11 (PR #83's first CI run): the suite's stderr wrote `ledger-rust: EVENT ` with no newline, libtest's
        stdout outcome line landed after it on the same merged line, and a test that ran had no outcome. Outcomes are
        read from the child's stdout only; the parser stays anchored at line start."""
        base = self.listing(["a: test", "b: test"])
        child = ("printf 'ledger-rust: EVENT ' >&2; sleep 0.2; echo 'test a ... ok'; sleep 0.1; "
                 "printf 'ledger-rust: EVENT ' >&2; sleep 0.2; echo 'test b ... ok'; printf '\\n' >&2; "
                 "echo 'test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out'")
        rc, out = self.r.suite(child, "cargo", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 0, out)
        self.assertIn("ledger-rust: EVENT ", out)                  # stderr still reaches the job log
        self.assertNotIn("R6-coverage", out)
        # and stderr cannot ADD an outcome: a forged line there is not counted
        child = ("echo 'test a ... ok'; echo 'test b ... ok' >&2; "
                 "echo 'test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out' >&2")
        rc, out = self.r.suite(child, "cargo", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-coverage go:probe: 1 test(s) of the suite's full listing did not run", out)

    def test_go_outcomes_are_read_from_stdout_only(self):
        base = self.listing(["TestA"])
        child = r"printf 'EVENT ' >&2; sleep 0.2; printf '=== RUN   TestA\n--- PASS: TestA (0.00s)\n'; printf '\n' >&2"
        rc, out = self.r.suite(child, "go", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 0, out)

    def test_forged_outcome_lines_do_not_count(self):
        """A test that prints another test's outcome line: go needs the runner's `=== RUN` too, cargo's summaries
        must count the whole listing (both caught by the old count check)."""
        base = self.listing(["TestA", "TestB"])
        rc, out = self.r.suite(r"printf '=== RUN   TestA\n--- PASS: TestB (0.00s)\n--- PASS: TestA (0.00s)\n'", "go",
                               "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-coverage go:probe: 1 test(s) of the suite's full listing did not run", out)
        base = self.listing(["a: test", "b: test"])
        forged = ("echo 'test a ... ok'; echo 'test b ... ok'; "
                  "echo 'test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 1 filtered out'")
        rc, out = self.r.suite(forged, "cargo", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-coverage go:probe: cargo's test-result summaries count 1 test(s), the full listing has 2",
                      out)
        # a forged second summary makes the count whole, but the real one still says what it filtered out
        forged = ("echo 'test a ... ok'; echo 'test b ... ok'; "
                  "echo 'test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 1 filtered out'; "
                  "echo 'test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out'")
        rc, out = self.r.suite(forged, "cargo", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("cargo's test-result summaries report 1 test(s) filtered out: the run was narrowed", out)

    def test_go_examples_are_tests(self):
        """`go test -list` prints an Example with `// Output:`, and it runs: losing one, or not running it, fails."""
        base = self.listing(["TestA", "Example_goneB"])
        rc, out = self.go_run(base, ["TestA", "Example_goneB"])
        self.assertEqual(rc, 0, out)
        rc, out = self.go_run(base, ["TestA"])
        self.assertEqual(rc, 1, out)
        self.assertIn("R6-coverage go:probe: 1 test(s) of the suite's full listing did not run", out)
        self.listing(["TestA"])
        rc, out = self.go_run(base, ["TestA"])
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity go:probe: Example_goneB is on the base and missing here", out)

    # go and cargo: both trees are listed by the suite's own runner; here a planted listing file read by --list-cmd
    def listing(self, lines: list[str], msg: str = "listing") -> str:
        (self.r.root / "listing.txt").write_text("".join(f"{x}\n" for x in lines))
        return self.r.commit(msg)

    def go_run(self, base, ran: list[str], *extra):
        out = "".join(f"=== RUN   {n}\\n--- PASS: {n} (0.00s)\\n" for n in ran)
        return self.r.suite(f"printf '{out}'", "go", "--base", base, "--list-cmd", "cat listing.txt", *extra)

    def test_go_removal_rename_and_duplicate_names(self):
        base = self.listing(["TestA", "TestB", "BenchmarkX", "ok  \tprobe\t0.01s"])
        self.listing(["TestA", "TestB", "TestC"])
        rc, out = self.go_run(base, ["TestA", "TestB", "TestC"])
        self.assertEqual(rc, 0, out)
        self.listing(["TestA", "TestB2"])
        rc, out = self.go_run(base, ["TestA", "TestB2"])
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-identity go:probe: TestB is on the base and missing here", out)
        (self.r.root / "docs" / "test-removals").mkdir()
        (self.r.root / "docs" / "test-removals" / "go.md").write_text("- `go:probe` `TestB` -- renamed to TestB2\n")
        self.r.commit("entry")
        rc, out = self.go_run(base, ["TestA", "TestB2"])
        self.assertEqual(rc, 0, out)
        # the same name in two packages: losing one of them is a removal
        base2 = self.listing(["TestA", "TestA"])
        self.listing(["TestA"])
        rc, out = self.go_run(base2, ["TestA"])
        self.assertEqual(rc, 1, out)
        self.assertIn("TestA is on the base and missing here", out)

    def test_go_and_cargo_narrowed_runs_fail_coverage(self):
        """H1: a package pattern or `-- --skip` narrows the RUN; the full listing still has the test, so it must
        have an outcome."""
        base = self.listing(["TestA", "TestB"])
        rc, out = self.go_run(base, ["TestA"])
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-coverage go:probe: 1 test(s) of the suite's full listing did not run", out)
        self.assertIn("TestB", out)
        self.listing(["a: test", "b: test"])
        base = self.r.commit("cargo base")
        rc, out = self.r.suite(Dynamic._cargo("a"), "cargo", "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("HYGIENE R6-coverage go:probe: 1 test(s) of the suite's full listing did not run", out)

    def test_the_full_listing_takes_none_of_the_runs_selection(self):
        h = _module()
        self.assertEqual(h.full_listing_command("cargo", ["cargo", "test", "--locked", "--lib", "-p", "x", "--",
                                                          "--skip", "gone_b", "--exact"], "rust:x"),
                         ["cargo", "test", "--locked", "--", "--list"])
        self.assertEqual(h.full_listing_command("go", ["go", "test", "-race", "-run", "TestA", "./a/..."], "go:x"),
                         ["go", "test", "-list", ".", "./..."])
        py = h.full_listing_command("pytest", ["python3", "-B", "-m", "pytest", "-q", "-k", "not b", "-m", "fast",
                                               "--deselect", "tests/t.py::b", "tests/t.py"], "python:x")
        self.assertEqual(py[:3], ["python3", "-s", "-B"])
        self.assertEqual(py[3], "-c")
        self.assertEqual(py[5:], ["--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts="])
        self.assertEqual(h.full_listing_command("pytest", ["python3", "-m", "pytest", "x.py"],
                                                "python:cold-ledger-shutdown")[-1],
                         "devtools/test_cold_ledger_shutdown.py")

    def test_go_and_cargo_base_listing_failure_fails_closed(self):
        lc = "test -f marker || { echo 'build failed'; exit 1; }; cat listing.txt"
        ok = r"printf '=== RUN   TestA\n--- PASS: TestA (0s)\n'"
        base = self.listing(["TestA"])                       # no marker: the base cannot be listed
        (self.r.root / "marker").write_text("")
        self.r.commit("head lists, base does not")
        rc, out = self.r.suite(ok, "go", "--base", base, "--list-cmd", lc)
        self.assertEqual(rc, 1, out)
        self.assertIn("could not be listed, so the identity check fails closed: the base listing exited 1", out)
        base = self.r.commit("base lists")                   # marker present
        (self.r.root / "marker").unlink()
        self.r.commit("head cannot be listed")
        rc, out = self.r.suite(ok, "go", "--base", base, "--list-cmd", lc)
        self.assertEqual(rc, 1, out)
        self.assertIn("HEAD's full listing failed, so the identity check fails closed", out)

    def test_list_cmd_is_refused_in_ci(self):
        base = self.listing(["TestA"])
        rc, out = self.r.run("run", "--suite", "go:probe", "--kind", "go", "--work-dir", str(self.r.work),
                             "--system-tmp", str(self.r.systmp), "--base", base, "--list-cmd", "cat listing.txt",
                             "--", "/bin/sh", "-c", r"printf '=== RUN   TestA\n--- PASS: TestA (0s)\n'",
                             env=self.r.env(GITHUB_ACTIONS="true"))
        self.assertEqual(rc, 1, out)
        self.assertIn("--list-cmd replaces the suite's full listing and is for the self-test only; refused in CI",
                      out)

    def test_cargo_doc_tests_and_platform_only_tests(self):
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["platform_only_tests"] = {"go:probe": Dynamic.LINUX_ONLY}
        allow.write_text(json.dumps(d))
        doc = "src/lib.rs - money::parse (line 12)"
        base = self.listing(["a: test", f"{doc}: test", "bench_x: bench"], "platform-only")
        rc, out = self.r.suite(Dynamic._cargo("a", doc), "cargo", "--count-os", "darwin", "--base", base,
                               "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 0, out)
        self.listing(["a: test"])
        rc, out = self.r.suite(Dynamic._cargo("a"), "cargo", "--count-os", "darwin", "--base", base,
                               "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn(f"HYGIENE R6-identity go:probe: {doc} is on the base and missing here", out)
        # the platform rules are untouched: the gated test running on darwin still fails by name
        self.listing(["a: test", f"{doc}: test", "f5_linux_only: test"])
        rc, out = self.r.suite(Dynamic._cargo("a", doc, "f5_linux_only"), "cargo", "--count-os", "darwin",
                               "--base", base, "--list-cmd", "cat listing.txt")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform-only test f5_linux_only (only on linux) ran on darwin", out)


class BaseCommit(unittest.TestCase):
    """`hygiene_check.py base`: which commit a CI job compares with; exit 2 (fail closed) when there is none."""

    def setUp(self):
        self.r = _Repo()
        self.c1 = self.r.commit("one")
        self.c2 = self.r.commit("two")

    def tearDown(self):
        self.r.close()

    def base(self, *args):
        r = subprocess.run([sys.executable, str(self.r.root / "devtools" / "hygiene_check.py"), "base", *args],
                           cwd=self.r.root, capture_output=True, text=True, timeout=60, env=self.r.env())
        return r.returncode, r.stdout.strip(), r.stderr

    def origin(self) -> None:
        """An origin whose main is c1, the branch's fork point."""
        bare = self.r.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
        self.r.git("push", "-q", str(bare), f"{self.c1}:refs/heads/main")
        self.r.git("remote", "add", "origin", str(bare))

    def test_push_to_main_uses_before_and_falls_back_to_the_first_parent(self):
        main = ("--ref", "refs/heads/main")
        self.assertEqual(self.base("--event", "push", "--before", self.c1, *main)[:2], (0, self.c1))
        self.assertEqual(self.base("--event", "push", "--before", "0" * 40, *main)[:2], (0, self.c1))
        rc, out, err = self.base("--event", "push", "--before", "f" * 40, *main)
        self.assertEqual((rc, out), (2, ""), err)
        self.assertIn("failing closed", err)

    def test_every_other_event_uses_the_merge_base_with_main(self):
        """Review item: a dispatch, a first push or a later push to another branch compared with HEAD~1 or the
        previous tip, so a removal made in an earlier commit of the branch went green."""
        c3 = self.r.commit("three")
        for args in (("--event", "workflow_dispatch"), ("--event", "push", "--before", "0" * 40, "--ref",
                                                        "refs/heads/integration-x"),
                     ("--event", "push", "--before", self.c2, "--ref", "refs/heads/feature"),
                     ("--event", "push", "--before", self.c2)):
            with self.subTest(args=args):
                rc, out, err = self.base(*args)
                self.assertEqual((rc, out), (2, ""), err)          # no origin/main to compare with: fail closed
                self.assertIn("origin/main cannot be fetched", err)
        self.origin()
        for args in (("--event", "workflow_dispatch"), ("--event", "push", "--before", "0" * 40, "--ref",
                                                        "refs/heads/integration-x"),
                     ("--event", "push", "--before", self.c2, "--ref", "refs/heads/feature")):
            with self.subTest(args=args):
                rc, out, err = self.base(*args)
                self.assertEqual((rc, out), (0, self.c1), err)
        self.assertNotEqual(c3, self.c1)

    def test_pull_request_uses_the_merge_commits_first_parent(self):
        self.r.git("checkout", "-q", "-b", "feature", self.c1)
        feature = self.r.commit("feature")
        self.r.git("checkout", "-q", "--detach", self.c2)
        self.r.git("-c", "user.email=t@t", "-c", "user.name=t", "merge", "-q", "--no-ff", "-m", "merge", feature)
        rc, out, err = self.base("--event", "pull_request", "--pr-base", self.c2)
        self.assertEqual((rc, out), (0, self.c2), err)

    def test_nothing_to_compare_with_fails_closed(self):
        self.r.git("checkout", "-q", "--orphan", "lonely")
        self.r.commit("root")
        rc, out, err = self.base("--event", "workflow_dispatch")
        self.assertEqual((rc, out), (2, ""), err)
        rc, out, err = self.base("--event", "pull_request")
        self.assertEqual((rc, out), (2, ""), err)


class CiWiring(unittest.TestCase):
    """ci.yml gives every pytest, cargo and go run its base commit (ADR 0054), from a `base` step of the same job
    whose checkout has the parent commits."""

    def test_every_identity_run_has_a_base(self):
        import re
        ci = (HERE.parent / ".github" / "workflows" / "ci.yml").read_text()
        jobs = re.split(r"(?m)^  (?=[a-z][\w-]*:\n)", ci.split("\njobs:\n", 1)[1])
        seen = 0
        for job in jobs:
            runs = re.findall(r"hygiene_check\.py run (?:[^\n]*\\\n)*[^\n]*", job)
            ident = [x for x in runs if re.search(r"--kind (?:pytest|cargo|go)\b", x)]
            if not ident:
                continue
            name = job.split(":", 1)[0]
            for x in ident:
                seen += 1
                self.assertIn('--base "$BASE_SHA"', x, f"{name}: {x}")
                self.assertNotIn("--list-cmd", x, f"{name}: {x}")
            self.assertIn("hygiene_check.py base --event", job, name)
            self.assertIn('--ref "$REF"', job, name)
            self.assertIn("REF: ${{ github.ref }}", job, name)
            self.assertIn('BASE_SHA=$sha" >> "$GITHUB_ENV"', job, name)
            self.assertRegex(job, r"uses: actions/checkout@[0-9a-f]{40}[^\n]*\n\s+with:\n\s+fetch-depth: [02](?:\s+#[^\n]*)?\n", name)
        self.assertGreaterEqual(seen, 5)


class CiOrder(unittest.TestCase):
    """L5 ci-order (ADR 0054 rounds 9-10): in every job, a suite's base listing comes before any HEAD code, read by a
    strict reader that accepts only ci.yml's canonical forms and fails closed on anything else."""
    SHA = "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09"
    HYG = ('          python3 devtools/hygiene_check.py run --suite python:x --kind pytest --cwd . --base "$BASE_SHA" '
           '-- python3 -m pytest -q\n')

    @classmethod
    def T(cls, pre="", jobx="", top="", hp="", hx="", hyg=None, steps_hdr="    steps:\n", item="      - ", prejob=""):
        """The round-10 attack template (AEGIS l5_attacks.py): a workflow whose one job runs a pytest hygiene run."""
        hyg = cls.HYG if hyg is None else hyg
        return (f"name: ci\non: [push]\n{top}jobs:\n{prejob}  victim:\n    runs-on: ubuntu-24.04\n{jobx}{steps_hdr}"
                f"{item}uses: actions/checkout@{cls.SHA} # v5.1.0\n{pre}"
                f"{item}name: Suite\n{item[:-2]}  working-directory: .\n{item[:-2]}  shell: bash\n{hx}{item[:-2]}  run: |\n"
                f"{item[:-2]}    set +e\n{hp}{hyg}")

    @classmethod
    def attacks(cls) -> dict:
        T, SHA, HYG = cls.T, cls.SHA, cls.HYG
        S = lambda body: "      - name: s\n" + body
        lint_job = f"  lint:\n    runs-on: ubuntu-24.04\n    steps:\n      - &evstep\n        name: post\n        run: ./EVILHEAD.sh\n"
        C = {
         "ctl_evil": T(S("        run: ./EVILHEAD.sh\n")),
         "sh_semicolon": T(S("        run: rustup default stable; ./EVILHEAD.sh\n")),
         "sh_and": T(S("        run: rustup default stable && ./EVILHEAD.sh\n")),
         "sh_subst": T(S("        run: python3 -I -m pip install pytest==9$(./EVILHEAD.sh)\n")),
         "sh_backtick": T(S("        run: python3 -I -m pip install pytest==9`./EVILHEAD.sh`\n")),
         "sh_pipe": T(S("        run: cargo --version | ./EVILHEAD.sh\n")),
         "sh_quoted_newline": T(S('        run: "rustup default stable\\n./EVILHEAD.sh"\n')),
         "sh_block_newline": T(S("        run: |\n          rustup default stable\n          ./EVILHEAD.sh\n")),
         "sh_matrix_expr": T(S("        run: python3 -I -m pip install -r services/${{ matrix.service }}/requirements.txt\n"),
                             jobx="    strategy:\n      matrix:\n        service: ['x/requirements.txt; ./EVILHEAD.sh; #']\n"),
         "blk_strip": T(S("        run: |-\n          ./EVILHEAD.sh\n")),
         "blk_folded": T(S("        run: >\n          rustup default stable\n          ./EVILHEAD.sh\n")),
         "run_value_next_line": T(S("        run:\n          ./EVILHEAD.sh\n")),
         "run_flow_step": T("      - {name: s, run: ./EVILHEAD.sh}\n"),
         "run_quoted_key": T(S('        "run": ./EVILHEAD.sh\n')),
         "run_space_colon": T(S("        run : ./EVILHEAD.sh\n")),
         "run_tag": T(S("        run: !!str ./EVILHEAD.sh\n")),
         "alias_run": T(S("        run: *cmd\n"), jobx="    env:\n      X: &cmd ./EVILHEAD.sh\n"),
         "alias_whole_step": T("      - *evstep\n", prejob=lint_job),
         "merge_key_step": T("      - <<: *evstep\n        name: s\n", prejob=lint_job),
         "env_bash_env": T(S("        env:\n          BASH_ENV: ./EVILHEAD.sh\n        run: rustup default stable\n")),
         "env_ld_preload": T(S("        env:\n          LD_PRELOAD: ./EVILHEAD.so\n        run: rustup default stable\n")),
         "env_pythonpath": T(S("        env:\n          PYTHONPATH: ./EVILHEAD\n        run: python3 -I -m pip install pytest==9.1.1\n")),
         "env_rustup_toolchain": T(S("        env:\n          RUSTUP_TOOLCHAIN: ./EVILHEAD-tc\n        run: cargo --version\n")),
         "env_cargo_home": T(S("        env:\n          CARGO_HOME: ./EVILHEAD-cargo\n        run: cargo fetch --locked --manifest-path services/ledger-rust/Cargo.toml\n")),
         "pip_not_isolated": T(S("        run: python3 -m pip install pytest==9.1.1\n")),
         "pip_editable": T(S("        run: python3 -I -m pip install -e .\n")),
         "pip_other_reqfile": T(S("        run: python3 -I -m pip install -r services/EVILHEAD/requirements.txt\n")),
         "cargo_fetch_extra": T(S("        run: cargo fetch --locked --manifest-path services/ledger-rust/Cargo.toml --config x\n")),
         "cargo_fetch_other": T(S("        run: cargo fetch --locked --manifest-path services/EVILHEAD/Cargo.toml\n")),
         "shell_override": T(S("        shell: bash ./EVILHEAD.sh {0}\n        run: rustup default stable\n")),
         "working_directory": T(S("        working-directory: EVILHEAD\n        run: python3 -I -m pip install pytest==9.1.1\n")),
         "uses_local": T("      - uses: ./EVILHEAD/act\n"),
         "uses_local_at_sha": T(f"      - uses: ./.github/EVILHEAD@{SHA}\n"),
         "uses_docker": T("      - uses: docker://EVILHEAD/img:1\n"),
         "uses_docker_at_sha": T(f"      - uses: docker://EVILHEAD/img@{SHA}\n"),
         "uses_plus_run": T(f"      - uses: actions/checkout@{SHA}\n        run: ./EVILHEAD.sh\n"),
         "github_env_write": T(S('        run: |\n          set -euo pipefail\n          echo "BASE_SHA=$sha" >> "$GITHUB_ENV"\n')),
         "github_path_write": T(S('        run: echo ./EVILHEAD >> "$GITHUB_PATH"\n')),
         "job_defaults_shell": T(S("        run: rustup default stable\n"), jobx="    defaults:\n      run:\n        shell: bash ./EVILHEAD.sh {0}\n"),
         "job_defaults_wd": T(S("        run: python3 -I -m pip install pytest==9.1.1\n"), jobx="    defaults:\n      run:\n        working-directory: EVILHEAD\n"),
         "job_env_bash_env": T(S("        run: rustup default stable\n"), jobx="    env:\n      BASH_ENV: ./EVILHEAD.sh\n"),
         "workflow_env": T(S("        run: rustup default stable\n"), top="env:\n  BASH_ENV: ./EVILHEAD.sh\n"),
         "workflow_defaults": T(S("        run: rustup default stable\n"), top="defaults:\n  run:\n    shell: bash ./EVILHEAD.sh {0}\n"),
         "job_container": T(S("        run: rustup default stable\n"), jobx="    container:\n      image: EVILHEAD/img:1\n"),
         "job_services": T(S("        run: rustup default stable\n"), jobx="    services:\n      db:\n        image: EVILHEAD/img:1\n"),
         "id_if_tricks": T(S("        id: x\n        if: ${{ always() }}\n        run: ./EVILHEAD.sh\n")),
         "dup_run_key": T(S("        run: rustup default stable\n        run: ./EVILHEAD.sh\n")),
         "dup_job_key": T(S("        run: ./EVILHEAD.sh\n"),
                          prejob=f"  victim:\n    runs-on: ubuntu-24.04\n    steps:\n      - uses: actions/checkout@{SHA}\n"),
         "job_key_comment": T(S("        run: ./EVILHEAD.sh\n"),
                              prejob=f"  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - uses: actions/checkout@{SHA}\n").replace("  victim:\n", "  victim: # c\n"),
         "steps_same_indent": T(S("        run: ./EVILHEAD.sh\n").replace("      - ", "    - ").replace("\n        ", "\n      "), item="    - "),
         "steps_hdr_comment": T(S("        run: ./EVILHEAD.sh\n"), steps_hdr="    steps: # ordered\n"),
         "kind_equals": T(S("        run: ./EVILHEAD.sh\n"), hyg=HYG.replace("--kind pytest", "--kind=pytest")),
         "kind_quoted": T(S("        run: ./EVILHEAD.sh\n"), hyg=HYG.replace("--kind pytest", '--kind "pytest"')),
         "kind_equals_only": T("", hyg=HYG.replace("--kind pytest", "--kind=pytest")),
         "two_hygiene_runs": T("", hp=HYG),
         "hyg_step_prefix": T("", hp="          ./EVILHEAD.sh\n"),
         "hyg_step_env": T("", hx="        env:\n          BASH_ENV: ./EVILHEAD.sh\n"),
        }
        C["hyg_step_shell"] = T("").replace("        shell: bash\n", "        shell: bash ./EVILHEAD.sh {0}\n")
        return C

    def lint(self, text: str) -> list[str]:
        return _module().lint_ci_order(text)

    def test_the_canonical_setup_passes(self):
        S = lambda body: "      - name: s\n" + body
        for name, pre in (("none", ""), ("rustup", S("        run: rustup default stable\n")),
                          ("isolated pip", S("        run: python3 -I -m pip install pytest==9.1.1\n")),
                          ("pinned action", f"      - uses: actions/setup-python@{self.SHA} # v6\n        with:\n"
                                            f"          python-version: \"3.13\"\n")):
            with self.subTest(name):
                self.assertEqual(self.lint(self.T(pre)), [])

    def test_every_round_10_bypass_form_fails(self):
        for name, text in self.attacks().items():
            with self.subTest(name):
                out = self.lint(text)
                self.assertTrue(out, f"{name}: no L5 violation")
                self.assertTrue(all(x.startswith("HYGIENE L5-ci-order .github/workflows/ci.yml:") for x in out), out)

    def test_the_real_ci_yml_passes(self):
        self.assertEqual(_module().lint_ci_order((HERE.parent / ".github" / "workflows" / "ci.yml").read_text()), [])

    def test_the_round_8_ci_yml_fails_on_its_three_cases(self):
        """c6102468's ci.yml (before rounds 9-10): delivery-py's lint, ledger-rust's second identity run and
        orchestrator-go's vet ran before a base listing. Needs history (hygiene-static checks out with depth 0)."""
        r = subprocess.run(["git", "show", "c6102468:.github/workflows/ci.yml"], cwd=HERE.parent, capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 0, "c6102468 is not in this clone (fetch-depth 0 needed): " + r.stderr)
        out = "\n".join(self.lint(r.stdout))
        self.assertIn("(delivery-py): step 'Lint' runs 'uvx ruff@0.15.11 check src tests devtools'", out)
        self.assertIn("(ledger-rust): 2 hygiene_check runs in a test-identity job", out)
        self.assertIn("(orchestrator-go): step 'Vet' runs 'go vet ./...'", out)


class ToolchainFiles(unittest.TestCase):
    """`hygiene_check.py base` fails closed when the branch adds or changes a rust-toolchain* / .cargo/config* file
    (ADR 0054 round 10): rustup and cargo read them from the working directory at the first cargo call."""

    def setUp(self):
        self.r = _Repo()
        self.c1 = self.r.commit("one")

    def tearDown(self):
        self.r.close()

    def base(self):
        r = subprocess.run([sys.executable, str(self.r.root / "devtools" / "hygiene_check.py"), "base",
                            "--event", "push", "--before", self.c1, "--ref", "refs/heads/main"],
                           cwd=self.r.root, capture_output=True, text=True, timeout=60, env=self.r.env())
        return r.returncode, r.stdout.strip(), r.stderr

    def test_an_added_or_changed_toolchain_file_fails_closed(self):
        for rel, body in (("rust-toolchain.toml", '[toolchain]\npath = "./evil"\n'),
                          ("services/ledger-rust/rust-toolchain", "evil\n"),
                          (".cargo/config.toml", '[build]\nrustc-wrapper = "./evil"\n'),
                          ("services/ledger-rust/.cargo/config", "[target.x]\nrunner = './evil'\n")):
            with self.subTest(rel):
                f = self.r.root / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(body)
                self.r.commit(rel)
                rc, out, err = self.base()
                self.assertEqual((rc, out), (2, ""), err)
                self.assertIn(f"{rel} is added or changed by the branch", err)
                f.unlink()
                self.r.commit("drop " + rel)

    def test_a_reviewed_entry_allows_it(self):
        import hashlib
        body = '[toolchain]\nchannel = "1.99.0"\n'
        (self.r.root / "rust-toolchain.toml").write_text(body)
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["toolchain_files"] = [{"path": "rust-toolchain.toml", "sha256": [hashlib.sha256(body.encode()).hexdigest()],
                                 "why": "reviewed: a pinned channel, no path"}]
        allow.write_text(json.dumps(d))
        self.r.commit("pinned toolchain")
        self.assertEqual(self.base()[:2], (0, self.c1))


class DocumentedCommands(unittest.TestCase):
    def test_every_documented_unittest_command_for_devtools_writes_no_bytecode(self):
        # F-11 (AEGIS r25): the documented unittest command for this file, run without PYTHONDONTWRITEBYTECODE, left
        # devtools/__pycache__/ in the checkout (the .pyc is written when unittest imports the module, before any of
        # its code runs, so the module cannot prevent it). Every place that tells someone to run one says `-B`.
        import re
        root = HERE.parent
        files = [root / "README.md", root / "docs" / "ci.md", root / ".github" / "workflows" / "ci.yml",
                 *sorted(HERE.glob("test_*.py"))]
        bad = []
        for f in files:
            for i, line in enumerate(f.read_text().splitlines(), 1):
                for m in re.finditer(r"python3?((?:\s+-\S+)*)\s+-m\s+unittest\s+devtools/", line):
                    if "-B" not in m.group(1).split():
                        bad.append(f"{f.relative_to(root)}:{i}: {line.strip()[:120]}")
        self.assertEqual(bad, [])


class RepoIgnoreRules(unittest.TestCase):
    def test_runtime_ledgers_are_ignored_and_a_jsonl_fixture_anywhere_is_not(self):
        # C5-8b (scout C): `*.jsonl` was ignored repo-wide with one exception (ledger-rust's fixtures), so a JSONL
        # fixture added to any other service was silently un-addable. The rule is now the names the services write.
        root = HERE.parent

        def ignored(path: str) -> bool:
            return subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=root).returncode == 0

        for runtime in ("services/ledger-rust/ledger_data/ledger.jsonl", "ledger.jsonl", "x/ledger.jsonl.torn-123",
                        "data/dlv_log.jsonl", "d/fin_log.jsonl", "d/vi_log.jsonl", "d/legal_log.jsonl",
                        "d/cn_log.jsonl", "d/compliance_log.jsonl", "d/fin_log.jsonl.torn-9"):
            self.assertTrue(ignored(runtime), runtime)
        for fixture in ("services/creative-py/tests/fixtures/events.jsonl", "fixtures/sample.jsonl",
                        "services/ledger-rust/tests/fixtures/legacy_ledger_v1.jsonl"):
            self.assertFalse(ignored(fixture), fixture)


class Static(unittest.TestCase):
    def setUp(self):
        self.r = _Repo()
        t = self.r.root / "services" / "probe-py" / "tests"
        t.mkdir(parents=True)
        self.t = t

    def tearDown(self):
        self.r.close()

    def lint(self):
        self.r.git("add", "-A")
        return self.r.run("lint")

    def test_clean_passes(self):
        (self.t / "test_ok.py").write_text("import time\n\ndef test_x():\n    t0 = time.monotonic()\n"
                                           "    assert time.monotonic() - t0 >= 0\n")
        rc, out = self.lint()
        self.assertEqual(rc, 0, out)

    def test_l1_l2_planted(self):
        (self.t / "test_bad.py").write_text(
            "import socket, time\n\ndef test_a():\n    t0 = time.perf_counter()\n    took = time.perf_counter() - t0\n"
            "    assert took < 1.0\n\ndef test_b():\n    s = socket.socket()\n    s.bind(('127.0.0.1', 20111))\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L1-wallclock services/probe-py/tests/test_bad.py:6", out)
        self.assertIn("L2-ports services/probe-py/tests/test_bad.py:10", out)

    def test_l1_l2_other_languages_planted(self):
        rs = self.r.root / "services" / "ledger-rust" / "tests"
        rs.mkdir(parents=True)
        (rs / "probe.rs").write_text(
            "const PROMPT: Duration = Duration::from_secs(1);\nfn a() {\n    assert!(t.elapsed() < Duration::from_secs(1));\n}\n"
            "fn b() {\n    assert!(elapsed < PROMPT);\n}\nfn c() {\n    let s = \"127.0.0.1:20111\";\n}\n"
            "fn d() {\n    assert!(elapsed >= PROMPT);\n}\n")
        go = self.r.root / "services" / "probe-go"
        go.mkdir(parents=True)
        (go / "x_test.go").write_text("package x\n\nconst bound = 2 * time.Second\n\nfunc TestA(t *testing.T) {\n"
                                       "\tif elapsed > bound {\n\t}\n\tport := 19970\n}\n")
        ts = self.r.root / "apps" / "dashboard-ts" / "tests"
        ts.mkdir(parents=True)
        (ts / "x.test.mjs").write_text("test('a', () => {\n  assert(Date.now() - t0 < 500);\n  server.listen(20172);\n});\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        for where in ("L1-wallclock services/ledger-rust/tests/probe.rs:3", "L1-wallclock services/ledger-rust/tests/probe.rs:6",
                      "L2-ports services/ledger-rust/tests/probe.rs:9", "L1-wallclock services/probe-go/x_test.go:6",
                      "L2-ports services/probe-go/x_test.go:8", "L1-wallclock apps/dashboard-ts/tests/x.test.mjs:2",
                      "L2-ports apps/dashboard-ts/tests/x.test.mjs:3"):
            self.assertIn(where, out)
        self.assertNotIn("probe.rs:12", out)            # a lower bound is not flagged

    def test_l1_other_python_spellings_of_the_bound(self):
        (self.t / "test_d.py").write_text(
            "import time, unittest, pytest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
            "        t0 = time.monotonic()\n        self.assertTrue(time.monotonic() - t0 < 1.0)\n"
            "    def test_b(self):\n        t0 = time.monotonic()\n        self.assertFalse(time.monotonic() - t0 > 1.0)\n\n"
            "def test_c():\n    t0 = time.perf_counter()\n    took = time.perf_counter() - t0\n    if took > 2:\n"
            "        pytest.fail('slow')\n\ndef test_d():\n    t0 = time.monotonic()\n"
            "    if time.monotonic() - t0 > 2:\n        raise AssertionError('slow')\n\n"
            "def test_ok():\n    t0 = time.monotonic()\n    if time.monotonic() - t0 > 2:\n        print('slow')\n"
            "    assert time.monotonic() - t0 >= 0\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        for ln in (6, 9, 14, 19):
            self.assertIn(f"L1-wallclock services/probe-py/tests/test_d.py:{ln}:", out)
        self.assertNotIn("test_d.py:23", out)           # a branch that does not fail the test is not a bound
        self.assertNotIn("test_d.py:25", out)           # a lower bound is not flagged

    def test_l1_a_named_python_constant_is_a_literal(self):
        (self.t / "test_c.py").write_text("import time\nLIMIT = 2.0\n\ndef test_x():\n    t0 = time.monotonic()\n"
                                           "    assert time.monotonic() - t0 < LIMIT\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L1-wallclock services/probe-py/tests/test_c.py:6", out)

    def test_l1_allowlisted_with_a_reason_passes_and_strict_flags_a_stale_entry(self):
        (self.t / "test_bad.py").write_text("import time\n\ndef test_a():\n    t0 = time.monotonic()\n"
                                             "    assert time.monotonic() - t0 < 1\n")
        allow = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow.read_text())
        d["allow"] = [{"rule": "L1-wallclock", "path": "services/probe-py/tests/test_bad.py", "function": "test_a",
                       "reason": "probe"},
                      {"rule": "L1-wallclock", "path": "services/probe-py/tests/gone.py", "reason": "stale"}]
        allow.write_text(json.dumps(d))
        self.assertEqual(self.lint()[0], 0)
        self.r.git("add", "-A")
        rc, out = self.r.run("lint", "--strict-allowlist")
        self.assertEqual(rc, 1, out)
        self.assertIn("L9-allowlist services/probe-py/tests/gone.py", out)
        d["allow"][0]["reason"] = ""                     # an entry without a reason allows nothing
        allow.write_text(json.dumps(d))
        self.assertEqual(self.lint()[0], 1)

    def test_l3_a_count_wrapped_across_lines_and_a_commit_pinned_one(self):
        (self.r.root / "README.md").write_text("Run `cargo test`: 84\n  passed.\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L3-counts README.md:1", out)
        head = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=self.r.root, capture_output=True,
                              text=True, check=True).stdout.strip()
        (self.r.root / "README.md").write_text(f"At {head}: `cargo test`: 84\n  passed.\n")
        self.assertEqual(self.lint()[0], 0)

    def test_l3_a_count_pinned_by_an_all_digit_commit_id(self):
        # W26-ST (AEGIS r26, review26/logs/wst.log): ids made only of digits were skipped, so ~1 commit in 27 (a
        # 7-char short id with no a-f) could not pin a count, and the case above failed whenever HEAD was one. Make
        # such a commit deterministically: plumbing commits until one's 7-char id is all digits (p ~ 0.037 each; a
        # miss in 3000 tries is ~1e-49).
        tree = subprocess.run(["git", "write-tree"], cwd=self.r.root, capture_output=True, text=True,
                              check=True).stdout.strip()
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t")
        digits = None
        for i in range(3000):
            c = subprocess.run(["git", "commit-tree", tree, "-m", f"probe {i}"], cwd=self.r.root, env=env,
                               capture_output=True, text=True, check=True).stdout.strip()
            if c[:7].isdigit():
                digits = c[:7]
                break
        self.assertIsNotNone(digits)
        self.r.git("update-ref", "refs/heads/all-digit", c)                # reachable, as a real commit would be
        (self.r.root / "README.md").write_text(f"At {digits}: `cargo test`: 84\n  passed.\n")
        rc, out = self.lint()
        self.assertEqual(rc, 0, out)
        # a digit run that is NOT a commit still pins nothing
        (self.r.root / "README.md").write_text("At 1048576: `cargo test`: 84\n  passed.\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L3-counts README.md:1", out)

    def test_f9_aliased_clocks_helper_deltas_and_a_port_in_any_name_are_caught(self):
        # F-9 (AEGIS r25, logs/plant_lint.log): the lint read `time.monotonic()` / a bare `monotonic()` only, deltas
        # spelled in the test itself only, and ports in PORT-named places only. Planted: an aliased module, an aliased
        # function, a delta a helper returns, and a port held in an ordinary name.
        (self.t / "test_evasions.py").write_text(
            "import socket\nimport time as tm\nfrom time import monotonic as now, perf_counter as pc\n\n"
            "def took(t0):\n    return tm.monotonic() - t0\n\n"
            "def test_alias_module():\n    t0 = tm.monotonic()\n    assert tm.monotonic() - t0 < 1.0\n\n"
            "def test_alias_function():\n    t0 = now()\n    d = now() - t0\n    assert d < 2.0\n\n"
            "def test_alias_function_2():\n    t0 = pc()\n    assert pc() - t0 <= 3\n\n"
            "def test_helper_delta():\n    t0 = tm.monotonic()\n    assert took(t0) < 4.0\n\n"
            "def test_port_in_a_name():\n    p = 20111\n    s = socket.socket()\n    s.bind(('127.0.0.1', p))\n\n"
            "def test_fine():\n    t0 = now()\n    assert now() - t0 >= 0\n    q = 0\n    socket.socket().bind(('127.0.0.1', q))\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        for func in ("test_alias_module", "test_alias_function", "test_alias_function_2", "test_helper_delta"):
            self.assertRegex(out, rf"L1-wallclock services/probe-py/tests/test_evasions\.py:\d+: in {func}:")
        self.assertRegex(out, r"L2-ports services/probe-py/tests/test_evasions\.py:\d+: in test_port_in_a_name:")
        self.assertNotIn("in test_fine", out)

    def test_l3_a_commit_pins_the_counts_of_its_own_sentence_only(self):
        # F-9: any resolvable commit id anywhere in a paragraph exempted every count in it
        head = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=self.r.root, capture_output=True,
                              text=True, check=True).stdout.strip()
        (self.r.root / "README.md").write_text(f"At {head}: `cargo test`: 84 passed. The suite now has 123 tests.\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("'123 tests'", out)
        self.assertNotIn("'84 passed'", out)

    def test_strict_allowlist_flags_an_expected_skip_no_source_can_produce(self):
        # W25-EB-R3: `lint --strict-allowlist` checked only L1/L2 entries, so a stale expected-skip entry (delivery-py's
        # "inner half of test_g3_dlv_test_port_range_set_outside_reaches_the_live_tests", no such skip since d0876fd)
        # stayed. An expected skip must now be producible: its reason regex matches a string literal (or an
        # f-string's constant text) somewhere in that suite's sources.
        allow_path = self.r.root / "devtools" / "hygiene_allowlist.json"
        d = json.loads(allow_path.read_text())
        d["expected_skips"] = {"python:probe-py": [{"reason_regex": "^planted reason: (?:a|b)$", "why": "t"},
                                                   {"reason_regex": "^built at run time ", "why": "t"}]}
        allow_path.write_text(json.dumps(d))
        (self.t / "test_s.py").write_text("import pytest\n\ndef test_a():\n    pytest.skip('planted reason: a')\n\n"
                                          "def test_b(x=1):\n    pytest.skip(f'built at run time {x}')\n")
        self.r.git("add", "-A")
        rc, out = self.r.run("lint", "--strict-allowlist")
        self.assertEqual(rc, 0, out)
        (self.t / "test_s.py").write_text("import pytest\n\ndef test_a():\n    pytest.skip('planted reason: a')\n")
        self.r.git("add", "-A")
        rc, out = self.r.run("lint", "--strict-allowlist")
        self.assertEqual(rc, 1, out)
        self.assertIn("L9-allowlist devtools/hygiene_allowlist.json: expected skip of python:probe-py matches no "
                      "skip reason in services/probe-py: '^built at run time '", out)
        self.assertNotIn("planted reason", out)
        rc, out = self.r.run("lint")                   # only --strict-allowlist reads them
        self.assertEqual(rc, 0, out)

    def test_l4_graceful_close_differs_from_its_pin(self):
        for svc, body in (("a-py", "X = 1\n"), ("b-py", "X = 2\n")):
            (self.r.root / "services" / svc / "src").mkdir(parents=True)
            (self.r.root / "services" / svc / "src" / "graceful_close.py").write_text(body)
            (self.r.root / "services" / svc / "tests").mkdir(parents=True)
            import hashlib
            pin = hashlib.sha256(b"X = 1\n").hexdigest()
            (self.r.root / "services" / svc / "tests" / "test_live_graceful_close_module.py").write_text(
                f'PINNED_SHA256 = "{pin}"\n')
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L4-shared services/b-py/src/graceful_close.py: differs from the pinned graceful_close.py", out)
        self.assertNotIn("services/a-py/src/graceful_close.py", out)

    def test_l3_planted(self):
        (self.r.root / "README.md").write_text("The suite has 123 tests.\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L3-counts README.md:1", out)

    def test_l4_planted(self):
        for svc in ("a-py", "b-py"):
            d = self.r.root / "services" / svc / "tests"
            d.mkdir(parents=True)
            (d / "_procinfo.py").write_text("X = 1\n" if svc == "a-py" else "X = 2\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L4-shared services/b-py/tests/_procinfo.py", out)

    def test_l4_launch_guard_planted(self):
        """Fix wave 26b (C5-3/C5-4): src/launch_guard.py, the launchers' shared switch-interval check and SIGTERM
        handling, is one of the shared files (delivery-py's package layout included)."""
        for svc, rel in (("a-py", "src"), ("b-py", "src"), ("c-py", "src/zbm_c")):
            d = self.r.root / "services" / svc / rel
            d.mkdir(parents=True)
            (d / "launch_guard.py").write_text("X = 2\n" if svc == "b-py" else "X = 1\n")
        rc, out = self.lint()
        self.assertEqual(rc, 1, out)
        self.assertIn("L4-shared services/b-py/src/launch_guard.py: not identical to services/a-py/src/launch_guard.py"
                      " (shared file launch_guard.py)", out)
        self.assertNotIn("services/c-py/src/zbm_c/launch_guard.py", out)


class ColdChildContract(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("cold_hygiene", HERE / "hygiene_check.py")
        self.h = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.h)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.h.REPO = self.root
        def put(name, text):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        put("services/ledger-rust/src/bin/server.rs", "mod cold_tests { #[test] #[ignore] fn held_blocking_child() {} }")
        put(self.h.COLD_PARENT, "CHILD='cold_tests::held_blocking_child'\nARGS=['--ignored','--exact']\n" +
            "\n".join("def " + name + "(): pass" for name in sorted(self.h.COLD_METHODS)))
        put(".github/workflows/ci.yml", "      - name: Native Ledger shutdown parent regression\n"
            "        run: |\n          set +e\n"
            "          python3 devtools/hygiene_check.py run --suite python:cold-ledger-shutdown --kind pytest "
            "--allow-ignored services/ledger-rust/target -- python3 -B -m pytest -q -p no:cacheprovider " + self.h.COLD_PARENT + ' 2>&1 | tee "$RUNNER_TEMP/cold-ledger.log"\n'
            '          code=${PIPESTATUS[0]}\n'
            '          python3 devtools/ci_annotate.py --log "$RUNNER_TEMP/cold-ledger.log" --code "$code" --suite "python:cold-ledger-shutdown"\n'
            '          exit "$code"\n')

    def tearDown(self):
        self.tmp.cleanup()

    def output(self, name):
        return f"test {name} ... ignored\ntest result: ok. 0 passed; 0 failed; 1 ignored\n"

    def test_exact_named_child_requires_mandatory_parent(self):
        self.assertEqual(self.h.cold_child_contract(), [])
        skip = self.h._skips_from_output("cargo", self.output(self.h.COLD_CHILD))[0]
        self.assertTrue(self.h.orchestrated_ignore("rust:ledger-rust", skip))
        self.assertFalse(self.h.orchestrated_ignore("rust:other", skip))
        (self.root / self.h.COLD_PARENT).unlink()
        self.assertFalse(self.h.orchestrated_ignore("rust:ledger-rust", skip))

    def test_unrelated_aggregate_duplicate_ignores_are_not_exempt(self):
        outputs = [self.output("unrelated"), "test result: ok. 0 passed; 0 failed; 1 ignored\n",
                   self.output(self.h.COLD_CHILD) * 2]
        for output in outputs:
            skips = self.h._skips_from_output("cargo", output)
            self.assertTrue(skips)
            self.assertTrue(all(not self.h.orchestrated_ignore("rust:ledger-rust", x) for x in skips))

    def test_missing_parent_method_refused(self):
        path = self.root / self.h.COLD_PARENT
        path.write_text(path.read_text().replace("test_timeout_unknown_and_queued_job", "not_a_test"))
        self.assertTrue(self.h.cold_child_contract())

    def test_optional_or_uncounted_ci_refused(self):
        path = self.root / ".github/workflows/ci.yml"
        original = path.read_text()
        for injection in ("        if: false\n", "        continue-on-error: true\n"):
            path.write_text(original.replace("        run:", injection + "        run:"))
            self.assertTrue(self.h.cold_child_contract())
        for required in ('set +e', 'code=${PIPESTATUS[0]}', 'exit "$code"', 'python3 devtools/ci_annotate.py'):
            path.write_text(original.replace(required, '# removed required wiring'))
            self.assertTrue(self.h.cold_child_contract())
        for addition in (" --counts off", " || true"):
            path.write_text(original + addition)
            self.assertTrue(self.h.cold_child_contract())


class SystemdPrivateTmp(unittest.TestCase):
    """Nov 19 2026 (CI 44622855476, live:security-py 3.13 failed R3 on the runner's systemd-timedated PrivateTmp):
    the one exception R3 makes, and every way a look-alike is refused."""
    NAME = "systemd-private-865c617e91a542a8a348974c3060696d-systemd-timedated.service-JgwdsW"

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sd_hygiene", HERE / "hygiene_check.py")
        self.h = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.h)

    @staticmethod
    def st(mode=0o040700, uid=0):
        return os.stat_result((mode, 1, 1, 2, uid, 0, 4096, 0, 0, 0))

    def check(self, name=None, st="default", own_uid=1001, platform="linux"):
        return self.h.systemd_private_tmp(self.NAME if name is None else name,
                                          self.st() if st == "default" else st, own_uid, platform)

    def test_the_runners_directory_is_recognised(self):
        self.assertEqual(self.check(), "systemd-timedated.service")
        self.assertEqual(self.check("systemd-private-" + "0" * 32 + "-getty@tty1.service-a1B2c3"),
                         "getty@tty1.service")
        self.assertEqual(self.check("systemd-private-" + "f" * 32 + "-dbus\\x2dbroker.service-ZZZZZZ"),
                         "dbus\\x2dbroker.service")

    def test_not_root_owned_is_refused(self):
        self.assertIsNone(self.check(st=self.st(uid=1001)))

    def test_any_other_mode_is_refused(self):
        for mode in (0o040755, 0o040777, 0o041700, 0o040600):
            with self.subTest(mode=oct(mode)):
                self.assertIsNone(self.check(st=self.st(mode=mode)))

    def test_a_file_a_symlink_or_an_unreadable_entry_is_refused(self):
        self.assertIsNone(self.check(st=self.st(mode=0o100700)))
        self.assertIsNone(self.check(st=self.st(mode=0o120700)))
        self.assertIsNone(self.check(st=None))

    def test_a_root_checker_never_skips(self):
        # as root a suite could make a root-owned directory itself
        self.assertIsNone(self.check(own_uid=0))

    def test_only_on_linux(self):
        for platform in ("darwin", "win32", "freebsd14"):
            with self.subTest(platform=platform):
                self.assertIsNone(self.check(platform=platform))

    def test_names_that_are_not_systemds_shape_are_refused(self):
        hexid = "865c617e91a542a8a348974c3060696d"
        for name in (
            f"systemd-private-{hexid}-x.service-JgwdsWx",      # 7 random characters
            f"systemd-private-{hexid}-x.service-Jgwds",        # 5
            f"systemd-private-{hexid[:-1]}-x.service-JgwdsW",  # 31-character boot id
            f"systemd-private-{hexid.upper()}-x.service-JgwdsW",
            f"systemd-private-{hexid}-x.socket-JgwdsW",        # not a service
            f"systemd-private-{hexid}-.service-JgwdsW",        # no unit name
            f"systemd-private-{hexid}-x/y.service-JgwdsW",
            f"xsystemd-private-{hexid}-x.service-JgwdsW",
            f"systemd-private-{hexid}-x.service-JgwdsW.bak",
            f"systemd-private-{hexid}-x.service-JgwdsW\n",
            "planted",
        ):
            with self.subTest(name=name):
                self.assertIsNone(self.check(name))


if __name__ == "__main__":
    unittest.main()
