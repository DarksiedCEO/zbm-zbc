"""Self-test of the harness's supply-chain rules and trust boundary (Lane G, round Dec 9 2026). Standard library only:

    python3 -B -m unittest devtools/test_modern_code_supply.py -v

Unit cases call devtools/modern_code_supply.py and devtools/modern_code_guard.py directly; the CLI cases build a
throwaway git repository (base commit, then a change) and run the checker's real entrypoint. ``MODERN_CODE_CHECKER``
points the CLI cases at another checker file (used to show the AEGIS repros pass on a8e87e6 and fail closed here);
cases that need this round's code skip on a checker without the ``--ci`` flag."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = Path(os.environ.get("MODERN_CODE_CHECKER") or HERE / "modern_code_check.py")
sys.path.insert(0, str(HERE))
import modern_code_check as mcc  # noqa: E402

supply, guard = mcc.supply, mcc.guard
DIGEST = "a" * 64


def rules(findings: list) -> list[tuple[str, int]]:
    return [(f.rule, f.line) for f in findings]


# ---------------------------------------------------------------------------------------------------- locks (M41)

class LockPins(unittest.TestCase):
    """Every lock the repo ships from yields pins the release floor can judge."""

    def test_hash_pinned_requirements_lock(self):
        text = "annotated-doc==0.0.5 \\\n    --hash=sha256:" + "1" * 64 + "\n    # via fastapi\nidna==3.20 \\\n" \
               "    --hash=sha256:" + "2" * 64 + "\n"
        found, pins = mcc.check_requirements("deploy/python/requirements.lock.txt", text)
        self.assertEqual(found, [])
        self.assertEqual([(p.name, p.version, p.line) for p in pins], [("annotated-doc", "0.0.5", 1),
                                                                        ("idna", "3.20", 4)])

    def test_cargo_lock(self):
        text = textwrap.dedent('''\
            version = 4
            [[package]]
            name = "serde"
            version = "1.0.1"
            source = "registry+https://github.com/rust-lang/crates.io-index"
            checksum = "00"
            [[package]]
            name = "ledger"
            version = "0.1.0"
            ''')
        pins = supply.cargo_lock_pins("Cargo.lock", text)
        self.assertEqual([(p.name, p.version, p.line) for p in pins], [("crates:serde", "1.0.1", 3)])

    def test_package_lock(self):
        text = json.dumps({"lockfileVersion": 3, "packages": {
            "": {"name": "app", "version": "0.1.0"},
            "node_modules/@scope/a": {"version": "1.2.3", "resolved": "https://registry.npmjs.org/@scope/a/-/a.tgz"},
            "node_modules/linked": {"link": True, "resolved": "../x"},
            "node_modules/local": {"version": "1.0.0", "resolved": "file:../local"}}}, indent=2)
        pins = supply.npm_lock_pins("package-lock.json", text)
        self.assertEqual([(p.name, p.version) for p in pins], [("npm:@scope/a", "1.2.3")])
        self.assertGreater(pins[0].line, 1)

    def test_go_mod_go_and_toolchain_lines(self):
        pins = supply.go_mod_pins("go.mod", "module x\n\ngo 1.27.3\n\ntoolchain go1.27.4\n")
        self.assertEqual([(p.name, p.version, p.line) for p in pins], [("go", "1.27.3", 3), ("go", "1.27.4", 5)])

    def test_floor_over_snapshot_dates(self):
        dates = supply.snapshot_dates({"pypi": {"Old_Pkg==1.0": "2019-03-01"}, "crates": {"serde==1.0.1": "2018-01-01"},
                                       "npm": {"left-pad==1.0.0": "2016-03-22"}, "go": {"1.13": "2019-09-03"}})
        pins = [mcc.Pin("old-pkg", "1.0", "r.txt", 1), mcc.Pin("crates:serde", "1.0.1", "Cargo.lock", 3),
                mcc.Pin("npm:left-pad", "1.0.0", "package-lock.json", 4), mcc.Pin("go", "1.13", "go.mod", 3)]
        found = mcc.check_release_floor(pins, dates, "2020-01-01", {})
        self.assertEqual([f.rule for f in found], ["M41-release-floor"] * 4)

    def test_unknown_dates_fail_in_ci_and_warn_locally(self):
        pins = [mcc.Pin("crates:serde", "1.0.1", "Cargo.lock", 3)]
        self.assertEqual([f.severity for f in supply.unknown_dates(pins, {}, ci=True)], [mcc.ERROR])
        self.assertEqual([f.severity for f in supply.unknown_dates(pins, {}, ci=False)], [mcc.WARN])
        self.assertEqual(supply.unknown_dates(pins, {("crates:serde", "1.0.1"): "2026-01-01"}, ci=True), [])

    def test_snapshot_is_validated(self):
        for bad in ('{"dates": {"pypi": {"x": "2020-01-01"}}}', '{"dates": {"pip": {}}}',
                    '{"dates": {"npm": {"a==1": "Jan 1"}}}', "[]", "{"):
            with self.subTest(bad=bad), self.assertRaises(supply.SnapshotError):
                supply.parse_snapshot(bad, "t")


# ---------------------------------------------------------------------------------------------------- Dockerfiles

class Dockerfiles(unittest.TestCase):
    """M42: every FROM carries a digest."""

    def check(self, text: str) -> list[tuple[str, int]]:
        return rules(supply.check_dockerfile("Dockerfile", textwrap.dedent(text)))

    def test_tag_only_fails(self):
        self.assertEqual(self.check("FROM python:3.12-slim\n"), [("M42-image-digest", 1)])
        self.assertEqual(self.check("FROM --platform=linux/amd64 registry:2 AS r\n"), [("M42-image-digest", 1)])

    def test_digest_forms_pass(self):
        self.assertEqual(self.check(f"FROM python:3.12-slim@sha256:{DIGEST} AS build\nFROM build\n"), [])
        self.assertEqual(self.check("ARG BASE_DIGEST\nFROM python:3.12-slim@sha256:${BASE_DIGEST}\n"), [])
        self.assertEqual(self.check(f"ARG IMG=python@sha256:{DIGEST}\nFROM ${{IMG}}\n"), [])
        self.assertEqual(self.check("FROM scratch\n"), [])

    def test_whole_image_from_an_arg_without_default_fails(self):
        found = supply.check_dockerfile("Dockerfile", "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\n")
        self.assertEqual(rules(found), [("M42-image-digest", 2)])
        self.assertIn("BASE_IMAGE", found[0].detail)

    def test_arg_default_tag_fails(self):
        self.assertEqual(self.check("ARG V=3.12\nFROM python:${V}-slim\n"), [("M42-image-digest", 2)])

    def test_run_lines(self):
        text = "FROM scratch\nRUN rustup toolchain install stable --profile minimal \\\n    && echo ok\n" \
               "RUN pip install -r requirements.txt\n"
        found = supply.check_dockerfile("Dockerfile", text, lambda rel: "x==1\n")
        self.assertEqual(rules(found), [("M43-floating-toolchain", 2), ("M45-pip-no-hashes", 4)])


# ---------------------------------------------------------------------------------------------------- workflows

class Workflows(unittest.TestCase):
    """M43-M46 are warnings over .github/workflows."""

    WF = textwrap.dedent('''\
        jobs:
          a:
            container:
              image: postgres:17
            services:
              db:
                image: postgres@sha256:%s
            steps:
              - uses: dtolnay/rust-toolchain@stable
              - run: |
                  rustup toolchain install stable --profile minimal
                  rustup toolchain install 1.99.0 --profile minimal
                  docker run -d --name ci-registry -p 127.0.0.1:5000:5000 registry:2
                  docker build -t zbm-ci/x:ci .
                  docker run --rm --network none zbm-ci/x:ci
                  python -m pip install -r services/${{ matrix.service }}/requirements.txt
                  python -m pip install -r locked.txt
                  python -m pip install --require-hashes -r services/a/requirements.txt
                  python -m pip install -r plain.txt
            env:
              GO_VERSION: "1.23.1"
        ''') % DIGEST

    def test_rules(self):
        files = {"locked.txt": "a==1 --hash=sha256:00\n", "plain.txt": "a==1\n"}
        found = supply.check_workflow(".github/workflows/ci.yml", self.WF, files.get)
        self.assertEqual(rules(found), [("M44-image-tag", 4), ("M43-floating-toolchain", 9),
                                        ("M43-floating-toolchain", 11), ("M44-image-tag", 13),
                                        ("M45-pip-no-hashes", 16), ("M45-pip-no-hashes", 19)])
        self.assertTrue(all(f.severity == mcc.WARN for f in found))

    def test_go_skew(self):
        decls = supply.go_version_decls(".github/workflows/ci.yml", self.WF)
        decls += supply.go_version_decls("sandbox.Dockerfile", "ARG GO_VERSION=1.27.3\nFROM golang:1.22-x\n")
        pins = [mcc.Pin("go", "1.27.3", "services/o/go.mod", 3), mcc.Pin("go", "1.30", "fixtures/t/go.mod", 3)]
        found = supply.check_go_skew(decls, pins)
        self.assertEqual([(f.rule, f.path, f.line) for f in found],
                         [("M46-go-version-skew", ".github/workflows/ci.yml", 21),
                          ("M46-go-version-skew", "sandbox.Dockerfile", 2)])

    def test_kinds(self):
        self.assertEqual([mcc._kind(p) for p in (".github/workflows/ci.yml", "a/Dockerfile.orchestrator",
                                                 "d/sandbox.Dockerfile", "x/Cargo.lock", "x/package-lock.json",
                                                 "docs/workflows/ci.yml")],
                         ["workflow", "docker", "docker", "cargo.lock", "npm.lock", None])


# ---------------------------------------------------------------------------------------------------- guard (unit)

class Guard(unittest.TestCase):
    """The allowlist, approvers and snapshot compared with the base."""

    BASE = {"release_date_floor": "2020-01-01", "allow": []}
    FORGED = {"release_date_floor": None, "allow": [
        {"rule": "M10-eval-exec", "path": "services/detection-py/src/new.py", "contains": "eval(user_input)",
         "count": 1, "reason": "x", "approved_by": "founder"}]}

    def test_aegis_forged_allowlist_and_null_floor(self):
        out = guard.allowlist_widening(self.BASE, self.FORGED, {"andre"}, "a.json")
        self.assertEqual(len(out), 2, out)
        self.assertIn("release_date_floor 2020-01-01 -> None", out[0])
        self.assertIn("'founder', which does not name an approver", out[1])

    def test_ci_without_approvers_file_honours_nothing(self):
        self.assertEqual(len(guard.allowlist_widening(self.BASE, self.FORGED, set(), "a.json")), 2)
        entries, notes = guard.honoured(self.FORGED["allow"], set())
        self.assertNotIn("approved_by", entries[0])
        self.assertEqual(len(notes), 1)

    def test_base_approver_counts(self):
        ok = json.loads(json.dumps(self.FORGED))
        ok["allow"][0]["approved_by"] = "andre: chat 2026-12-09 09:00 PT"
        ok["release_date_floor"] = "2021-01-01"
        self.assertEqual(guard.allowlist_widening(self.BASE, ok, {"andre"}, "a.json"), [])
        lowered = dict(ok, release_date_floor="2019-01-01")
        self.assertEqual(len(guard.allowlist_widening(self.BASE, lowered, {"andre"}, "a.json")), 1)
        lowered["release_date_floor_approved_by"] = "andre: chat 2026-12-09"
        self.assertEqual(guard.allowlist_widening(self.BASE, lowered, {"andre"}, "a.json"), [])

    def test_changed_rule_or_new_approval_is_widening(self):
        base = {"release_date_floor": None, "allow": [{"rule": "M8-no-timeout", "path": "a.py", "contains": "x",
                                                       "count": 1, "reason": "r"}]}
        renamed = {"release_date_floor": None, "allow": [dict(base["allow"][0], rule="M10-eval-exec",
                                                              approved_by="mallory: me")]}
        self.assertEqual(len(guard.allowlist_widening(base, renamed, {"andre"}, "a.json")), 1)
        stamped = {"release_date_floor": None, "allow": [dict(base["allow"][0], approved_by="mallory: me")]}
        self.assertEqual(len(guard.allowlist_widening(base, stamped, {"andre"}, "a.json")), 1)
        narrowed = {"release_date_floor": "2020-01-01", "allow": []}
        self.assertEqual(guard.allowlist_widening(base, narrowed, {"andre"}, "a.json"), [])

    def test_approvers_and_snapshot(self):
        self.assertEqual(len(guard.approvers_widening({"andre"}, {"andre", "mallory"})), 1)
        self.assertEqual(guard.approvers_widening({"andre"}, set()), [])
        self.assertEqual(len(guard.approvers_widening(None, {"mallory"})), 1)
        base = {"pypi": {"a==1": "2021-01-01", "b==1": "2021-01-01"}}
        head = {"pypi": {"a==1": "2022-01-01", "c==1": "2023-01-01"}}
        problems, added = guard.snapshot_widening(base, head, "s.json")
        self.assertEqual((len(problems), added), (2, 1))
        with self.assertRaises(guard.ApproversError):
            guard.parse_approvers('{"approvers": [{"id": "a:b", "name": "x"}]}', "t")


# ---------------------------------------------------------------------------------------------------- the CLI

def run(*args: str, cwd: Path, env: dict | None = None, checker: Path = CHECKER) -> subprocess.CompletedProcess:
    base_env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MODERN_CODE_CI"))}
    return subprocess.run([sys.executable, "-B", "-I", str(checker), *args], cwd=cwd, capture_output=True, text=True,
                          timeout=120, env={**base_env, **(env or {})}, check=False)


def g(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, timeout=60).stdout


def has_round_two(checker: Path) -> bool:
    return "--ci" in run("check", "--help", cwd=Path(tempfile.gettempdir()), checker=checker).stdout


class TrustCommandLine(unittest.TestCase):
    """The AEGIS rr-supply-chain-8bff96a repros through the real entrypoint, plus the CI-mode behaviours."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mcc-supply-")
        self.repo = Path(self._tmp.name)
        g(self.repo, "init", "-q", "-b", "main")
        g(self.repo, "config", "user.email", "test@example.com")
        g(self.repo, "config", "user.name", "test")
        g(self.repo, "config", "commit.gpgsign", "false")
        (self.repo / "devtools").mkdir()
        (self.repo / "svc").mkdir()
        (self.repo / "svc" / "ok.py").write_text("X = 1\n")
        self.allow = self.repo / "devtools" / "modern_code_allowlist.json"
        self.approvers = self.repo / "devtools" / "modern_code_approvers.json"
        self.snapshot = self.repo / "devtools" / "release_dates.json"
        self.write(self.allow, {"release_date_floor": "2020-01-01", "allow": []})
        self.write(self.approvers, {"approvers": [{"id": "andre", "name": "Founder"}]})
        self.write(self.snapshot, {"dates": {"pypi": {"httpx==0.28.1": "2024-12-06"}, "crates": {}, "npm": {},
                                             "go": {}}})
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "base")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def write(path: Path, data: dict) -> None:
        path.write_text(json.dumps(data, indent=2) + "\n")

    def check(self, *extra: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return run("check", "--repo", str(self.repo), "--base", self.base, "--strict-allowlist", *extra,
                   cwd=self.repo, env=env)

    def forge(self, approved_by: str = "founder", floor: str | None = None) -> None:
        (self.repo / "svc" / "new.py").write_text("eval(user_input)\n")
        self.write(self.allow, {"release_date_floor": floor, "allow": [
            {"rule": "M10-eval-exec", "path": "svc/new.py", "contains": "eval(user_input)", "count": 1,
             "reason": "x", "approved_by": approved_by}]})

    def test_aegis_forged_allowlist_is_rejected(self):
        self.forge(floor="2020-01-01")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("HYGIENE M10-eval-exec svc/new.py:1", r.stdout)

    def test_aegis_null_floor_is_rejected(self):
        self.write(self.allow, {"release_date_floor": None, "allow": []})
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("release_date_floor", r.stdout)

    def test_base_approver_passes_and_self_added_approver_does_not(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates the approvers file")
        self.forge("andre: chat 2026-12-09", floor="2020-01-01")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.forge("mallory: self", floor="2020-01-01")
        self.write(self.approvers, {"approvers": [{"id": "andre", "name": "Founder"},
                                                  {"id": "mallory", "name": "PR author"}]})
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("approver 'mallory' added since the base", r.stdout)
        self.assertIn("HYGIENE M10-eval-exec svc/new.py:1", r.stdout)     # the base list decides, not HEAD's

    def test_ci_mode_without_approvers_at_base_honours_nothing(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates --ci")
        self.approvers.unlink()
        g(self.repo, "commit", "-q", "-am", "no approvers")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        self.forge("Founder, review 2026-12-08", floor="2020-01-01")
        self.assertEqual(self.check().returncode, 0)                     # legacy free text, off CI
        r = self.check(env={"MODERN_CODE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M10-eval-exec svc/new.py:1", r.stdout)

    def test_undated_pin_fails_in_ci_only(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates M41-date-unknown")
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\nidna==3.20\n")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MODERN-WARN M41-date-unknown svc/requirements.txt:2", r.stdout)
        r = self.check("--ci")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M41-date-unknown svc/requirements.txt:2", r.stdout)

    def test_snapshot_date_backdated_or_removed_fails(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates the snapshot")
        self.write(self.snapshot, {"dates": {"pypi": {"httpx==0.28.1": "2026-01-01"}}})
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("date changed 2024-12-06 -> 2026-01-01", r.stdout)
        self.snapshot.write_text("{")
        self.assertEqual(self.check().returncode, 2)

    def test_snapshot_date_drives_the_floor(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates the snapshot")
        (self.repo / "Cargo.lock").write_text('version = 4\n[[package]]\nname = "old"\nversion = "0.1.0"\n'
                                              'source = "registry+https://github.com/rust-lang/crates.io-index"\n')
        data = json.loads(self.snapshot.read_text())
        data["dates"]["crates"]["old==0.1.0"] = "2017-05-05"
        self.write(self.snapshot, data)
        r = self.check("--ci")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M41-release-floor Cargo.lock:3: crates:old==0.1.0 released 2017-05-05", r.stdout)

    def test_dockerfile_tag_fails(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates M42")
        (self.repo / "svc" / "Dockerfile").write_text("FROM python:3.12-slim\n")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M42-image-digest svc/Dockerfile:1", r.stdout)

    def test_missing_companion_fails_closed(self):
        if not has_round_two(CHECKER):
            self.skipTest("single-file checker")
        lone = Path(self._tmp.name) / "lone"
        lone.mkdir()
        shutil.copy(CHECKER, lone / "modern_code_check.py")
        r = run("check", "--repo", str(self.repo), "--base", self.base, cwd=self.repo,
                checker=lone / "modern_code_check.py")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("missing; failing closed", r.stderr)

    def test_future_rule_entry_is_accepted_and_not_stale(self):
        if not has_round_two(CHECKER):
            self.skipTest("checker predates forward-compatible rule ids")
        self.write(self.allow, {"release_date_floor": "2020-01-01", "allow": [
            {"rule": "M99-future-rule", "path": "svc/ok.py", "contains": "X = 1", "count": 1, "reason": "r"}]})
        g(self.repo, "commit", "-q", "-am", "future")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        self.write(self.allow, {"release_date_floor": "2020-01-01", "allow": [
            {"rule": "not a rule", "path": "svc/ok.py", "contains": "X = 1", "count": 1, "reason": "r"}]})
        self.assertEqual(self.check().returncode, 2)


class ReleaseDates(unittest.TestCase):
    """devtools/release_dates.py with a fake registry (the real one needs network; CI only)."""

    DOCS = {
        "https://pypi.org/pypi/idna/3.20/json": {"urls": [{"upload_time_iso_8601": "2026-03-02T00:00:00Z"},
                                                          {"upload_time_iso_8601": "2026-03-01T09:00:00Z"}]},
        "https://crates.io/api/v1/crates/serde/1.0.1": {"version": {"created_at": "2017-05-05T10:00:00Z"}},
        "https://registry.npmjs.org/@scope%2Fa": {"time": {"1.2.3": "2025-01-02T00:00:00Z"}},
        "https://proxy.golang.org/golang.org/toolchain/@v/v0.0.1-go1.27.0.linux-amd64.info": {"Time": "2026-08-11T"},
    }

    def fetch(self, url: str) -> dict:
        if url not in self.DOCS:
            raise OSError(f"404 {url}")
        return self.DOCS[url]

    def test_lookup_each_ecosystem(self):
        rd = _release_dates()
        self.assertEqual(rd.lookup("pypi", "idna", "3.20", self.fetch), "2026-03-01")
        self.assertEqual(rd.lookup("crates", "serde", "1.0.1", self.fetch), "2017-05-05")
        self.assertEqual(rd.lookup("npm", "@scope/a", "1.2.3", self.fetch), "2025-01-02")
        self.assertEqual(rd.lookup("go", "go", "1.27", self.fetch), "2026-08-11")
        with self.assertRaises(ValueError):
            rd.lookup("go", "go", "1.20", self.fetch)

    def test_verify_catches_a_false_claim(self):
        rd = _release_dates()
        head = {"pypi": {"idna==3.20": "2026-03-01"}, "crates": {"serde==1.0.1": "2024-01-01"}}
        errors = rd.verify({}, head, self.fetch)
        self.assertEqual(len(errors), 1)
        self.assertIn("claims 2024-01-01, the registry says 2017-05-05", errors[0])
        self.assertEqual(rd.verify({"crates": {"serde==1.0.1": "2024-01-01"}}, head, self.fetch), [])

    def test_generate_adds_and_never_changes(self):
        rd = _release_dates()
        with tempfile.TemporaryDirectory(prefix="mcc-rd-") as tmp:
            repo = Path(tmp)
            g(repo, "init", "-q")
            (repo / "requirements.txt").write_text("idna==3.20\nmissing==1.0\n")
            snap = {"dates": {"pypi": {"idna==3.20": "2020-02-02"}}}
            errors = rd.generate(repo, snap, self.fetch)
            self.assertEqual(snap["dates"]["pypi"], {"idna==3.20": "2020-02-02"})
            self.assertEqual(len(errors), 1)
            self.assertIn("missing==1.0", errors[0])


def _release_dates():
    import importlib.util
    spec = importlib.util.spec_from_file_location("release_dates", HERE / "release_dates.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RealTree(unittest.TestCase):
    """The committed trust files parse."""

    def test_committed_files(self):
        self.assertIsInstance(guard.parse_approvers((HERE / "modern_code_approvers.json").read_text(), "a"), set)
        supply.parse_snapshot((HERE / "release_dates.json").read_text(), "s")


if __name__ == "__main__":
    unittest.main()
