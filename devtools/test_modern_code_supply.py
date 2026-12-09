"""Self-test of the harness's supply-chain rules and trust boundary (Lane G, round Dec 9 2026). Standard library only:

    python3 -B -m unittest devtools/test_modern_code_supply.py -v

Unit cases call devtools/modern_code_supply.py and devtools/modern_code_guard.py directly; the CLI cases build a
throwaway git repository (base commit, then a change) and run the checker's real entrypoint. ``MODERN_CODE_CHECKER``
points the CLI cases at another checker file (used to show the AEGIS repros pass on a8e87e6 and fail closed here);
cases that need this round's code skip on a checker without the ``--ci`` flag."""
from __future__ import annotations

import json
import os
import re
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

    def test_added_undated_pin_fails_in_every_mode(self):
        # harness-4 (AEGIS rr-supply-chain-a1805e2, undated-pins-only-warn-outside-ci-mode): this case used to assert
        # exit 0 + MODERN-WARN in local mode. An undated pin ADDED since the base now fails in local mode too.
        if not has_round_two(CHECKER):
            self.skipTest("checker predates M41-date-unknown")
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\nidna==3.20\n")
        for env in ({}, {"MODERN_CODE_CI": "1"}):
            with self.subTest(env=env):
                r = self.check(env=env)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("HYGIENE M41-date-unknown svc/requirements.txt:2: idna==3.20 was added or changed",
                              r.stdout)

    def test_aegis_requests_2_22_0_fails_locally(self):
        """AEGIS repro pin2019: requests==2.22.0 (a 2019 release) added to a requirements file passed local mode
        (the installed Lane CI job) with exit 0 and one warning. Now exit 1."""
        req = self.repo / "svc" / "requirements.txt"
        req.write_text("requests==2.22.0\n" + req.read_text())
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M41-date-unknown svc/requirements.txt:1: requests==2.22.0 was added or changed",
                      r.stdout)

    def test_changed_version_is_a_new_pin(self):
        req = self.repo / "svc" / "requirements.txt"
        req.write_text("httpx==0.28.0\n")                               # httpx==0.28.0 is not in the snapshot
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("httpx==0.28.0 was added or changed", r.stdout)

    def test_cargo_lock_version_bump_is_a_new_pin(self):
        """A Cargo.lock bump changes the version line, not the name line the pin is reported on: the classification
        is by (file, name, version) against the base file, not by changed line."""
        lock = self.repo / "Cargo.lock"
        body = 'version = 4\n[[package]]\nname = "old"\nversion = "{v}"\n' \
               'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
        lock.write_text(body.format(v="0.1.0"))
        data = json.loads(self.snapshot.read_text())
        data["dates"]["crates"]["old==0.1.0"] = "2024-05-05"
        self.write(self.snapshot, data)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "dated crate")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        lock.write_text(body.format(v="0.0.9"))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M41-date-unknown Cargo.lock:3: crates:old==0.0.9 was added or changed", r.stdout)

    def test_preexisting_undated_pin_warns_and_is_a_ratchet_in_ci(self):
        """Pre-existing undated pins (the 159 until Q-G7) do not make every change red: a warning in both modes;
        in CI mode their number may not grow (here: a uv.lock date the pin relied on is dropped)."""
        uv = self.repo / "svc" / "uv.lock"
        uv.write_text('version = 1\n[[package]]\nname = "idna"\nversion = "3.20"\nsource = { registry = '
                      '"https://pypi.org/simple" }\nsdist = { url = "u", upload-time = "2025-10-01T00:00:00Z" }\n')
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\nidna==3.20\nanyio==4.12.1\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "base with one undated pin (anyio)")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\nidna==3.20\nanyio==4.12.1\n# note\n")
        for env in ({}, {"MODERN_CODE_CI": "1"}):
            with self.subTest(env=env):
                r = self.check(env=env)
                self.assertEqual(r.returncode, 0, r.stdout)
                self.assertIn("MODERN-WARN M41-date-unknown svc/requirements.txt:3: warn: anyio==4.12.1", r.stdout)
                self.assertIn("1 pre-existing", r.stdout)
        uv.write_text(uv.read_text().replace(', upload-time = "2025-10-01T00:00:00Z"', ""))
        r = self.check(env={"MODERN_CODE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("3 undated pin(s) in the tree, 1 at the base", r.stdout)
        self.assertEqual(self.check().returncode, 0)                     # local mode: warnings until Q-G7

    # ---- harness-4: trust files are regular files at their fixed paths (AEGIS allowlist-symlink-drops-floor-check)

    def test_aegis_floor_symlink_fails_closed(self):
        """AEGIS repro floor-symlink: the allowlist replaced by a symlink to a sibling copy with the floor removed
        passed --strict-allowlist with exit 0 ('allowlist growth not checked'). Now refused before resolving."""
        data = json.loads(self.allow.read_text())
        data["release_date_floor"] = None
        self.write(self.repo / "devtools" / "allow2.json", data)
        self.allow.unlink()
        self.allow.symlink_to("allow2.json")
        r = self.check()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("HYGIENE M9x-trust devtools/modern_code_allowlist.json: devtools/modern_code_allowlist.json is "
                      "a symlink", r.stdout)
        self.assertNotIn("allowlist growth not checked", r.stdout)

    def test_symlinked_approvers_snapshot_or_devtools_fail_closed(self):
        for name in ("modern_code_approvers.json", "release_dates.json"):
            with self.subTest(name=name):
                target = self.repo / "devtools" / name
                saved = target.read_text()
                (self.repo / "devtools" / f"copy-{name}").write_text(saved)
                target.unlink()
                target.symlink_to(f"copy-{name}")
                r = self.check()
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(f"devtools/{name} is a symlink", r.stdout)
                target.unlink()
                target.write_text(saved)
        moved = self.repo.parent / (self.repo.name + "-devtools")
        shutil.move(str(self.repo / "devtools"), moved)
        try:
            (self.repo / "devtools").symlink_to(moved)
            r = self.check()
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("devtools is a symlink", r.stdout)
        finally:
            (self.repo / "devtools").unlink()
            shutil.move(str(moved), self.repo / "devtools")
        self.allow.unlink()
        self.allow.mkdir()
        self.assertEqual(self.check().returncode, 2)                      # a directory is not a regular file
        self.allow.rmdir()

    def test_symlink_at_the_base_fails_closed(self):
        data = json.loads(self.allow.read_text())
        self.write(self.repo / "devtools" / "allow2.json", data)
        self.allow.unlink()
        self.allow.symlink_to("allow2.json")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "symlinked allowlist landed")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        self.allow.unlink()
        self.write(self.allow, data)                                       # HEAD regular again: the BASE is refused
        r = self.check()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is git mode 120000 at the base", r.stdout)

    def test_explicit_allowlist_must_be_regular(self):
        link = Path(self._tmp.name) / "allow-link.json"
        link.symlink_to(self.allow)
        r = run("check", "--repo", str(self.repo), "--base", self.base, "--allowlist", str(link), cwd=self.repo)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--allowlist must be a regular file", r.stdout)

    def test_base_allowlist_compared_by_fixed_path_with_outside_allowlist(self):
        """--allowlist outside the repo (Lane CI) is still compared with <base>:devtools/modern_code_allowlist.json."""
        outside = Path(self._tmp.name) / "pinned-allow.json"
        self.write(outside, {"release_date_floor": None, "allow": []})
        r = run("check", "--repo", str(self.repo), "--base", self.base, "--allowlist", str(outside),
                "--strict-allowlist", cwd=self.repo)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("release_date_floor 2020-01-01 -> None since the base", r.stdout)

    def test_release_dates_verify_refuses_a_symlinked_snapshot(self):
        saved = self.snapshot.read_text()
        (self.repo / "devtools" / "dates2.json").write_text(saved)
        self.snapshot.unlink()
        self.snapshot.symlink_to("dates2.json")
        r = run("verify", "--repo", str(self.repo), "--base", self.base, cwd=self.repo,
                checker=HERE / "release_dates.py")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("devtools/release_dates.json is a symlink", r.stderr)

    # ---- harness-4: a change may not remove or weaken its own gate (AEGIS pr-can-unwire-its-own-gate)

    def _with_real_ci(self) -> Path:
        ci = self.repo / ".github" / "workflows" / "ci.yml"
        ci.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(HERE.parent / ".github" / "workflows" / "ci.yml", ci)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "gate on the base")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        return ci

    def test_aegis_unwire_ci_fails(self):
        """AEGIS repro unwire-ci: deleting the harness steps from ci.yml passed the base checker with 0 violations."""
        ci = self._with_real_ci()
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        text = ci.read_text()
        a, b = text.index(guard.GATE_BEGIN), text.index(guard.GATE_END) + len(guard.GATE_END)
        ci.write_text(text[:a] + text[b:])
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M9x-trust .github/workflows/ci.yml: the pinned code-harness block is missing", r.stdout)

    def test_gate_workflow_removed_fails(self):
        """The pull_request_target twin (runs from the BASE branch) may not be removed or edited by a change."""
        self._with_real_ci()
        gate = self.repo / ".github" / "workflows" / "harness-gate.yml"
        shutil.copy(GATE_YML, gate)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "gate workflow on the base")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        gate.unlink()
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M9x-trust .github/workflows/harness-gate.yml: removed since the base", r.stdout)

    def test_gate_weakened_or_symlinked_fails(self):
        ci = self._with_real_ci()
        text = ci.read_text()
        ci.write_text(text.replace('          MODERN_CODE_CI: "1"', '          MODERN_CODE_CI: "0"', 1))
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("the pinned code-harness block differs from the base", r.stdout)
        (self.repo / ".github" / "workflows" / "real.yml").write_text(text)
        ci.unlink()
        ci.symlink_to("real.yml")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(".github/workflows/ci.yml is a symlink", r.stdout)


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


CI_YML = HERE.parent / ".github" / "workflows" / "ci.yml"
GATE_YML = HERE.parent / ".github" / "workflows" / "harness-gate.yml"


class WorkflowGate(unittest.TestCase):
    """guard.workflow_gate_problems over the real ci.yml and each way a change could remove or weaken its gate."""

    def setUp(self):
        self.base = CI_YML.read_text()

    def problems(self, head: str | None, others: dict | None = None) -> list[str]:
        out, note = guard.workflow_gate_problems(self.base, head, others or {})
        self.assertIsNone(note)
        return out

    def assertFlags(self, head: str, needle: str, others: dict | None = None) -> None:
        out = self.problems(head, others)
        self.assertTrue(any(needle in x for x in out), out)

    def test_real_ci_yml_is_clean_and_carries_the_gate(self):
        block, n = guard.gate_block(self.base)
        self.assertEqual(n, 1)
        self.assertIn("  code-harness:", block)
        self.assertEqual(self.problems(self.base), [])

    def test_bootstrap_base_without_gate_is_a_note(self):
        a = self.base.index(guard.GATE_BEGIN)
        out, note = guard.workflow_gate_problems(self.base[:a], self.base, {})
        self.assertEqual(out, [])
        self.assertIn("bootstrap", note)

    def test_each_weakening_is_flagged(self):
        b = self.base
        cases = {
            "removed": (b[:b.index(guard.GATE_BEGIN)] + b[b.index(guard.GATE_END) + len(guard.GATE_END):],
                        "block is missing"),
            "end marker gone": (b.replace(guard.GATE_END, "  # end"), "block is missing"),
            "step edited": (b.replace('--strict-allowlist 2>&1 | tee "$RUNNER_TEMP/modern-code.log"',
                                      '--strict-allowlist 2>&1 | tee "$RUNNER_TEMP/modern-code.log" || true', 1),
                            "differs from the base"),
            "job made skippable": (b.replace("  code-harness:\n    name: code-harness\n",
                                             "  code-harness:\n    name: code-harness\n    if: false\n"),
                                   "differs from the base"),
            "required no longer needs it": (b.replace("      - warroom\n      - code-harness\n", "      - warroom\n"),
                                            "does not need `code-harness`"),
            "skipped accepted": (b.replace(guard.REQUIRED_CHECK.strip(), 'if needs["code-harness"]["result"] == "x":'),
                                 "does not fail unless `code-harness` succeeded"),
            "required continue-on-error": (b.replace("  required:\n    name: required\n",
                                                     "  required:\n    name: required\n    continue-on-error: true\n"),
                                           "continue-on-error"),
            "workflow env": (b.replace('  CARGO_TERM_COLOR: always\n',
                                       '  CARGO_TERM_COLOR: always\n  GIT_CONFIG_COUNT: "1"\n'), "top-level `env:`"),
            "workflow env behind a column-0 comment": (
                b.replace('  CARGO_TERM_COLOR: always\n',
                          '  CARGO_TERM_COLOR: always\n# harmless\n  GIT_CONFIG_COUNT: "1"\n'), "top-level `env:`"),
            "workflow defaults": (b.replace("\njobs:\n", "\ndefaults:\n  run:\n    shell: sh\n\njobs:\n"),
                                  "top-level `defaults:`"),
            "triggers": (b.replace("  pull_request:\n", "", 1), "top-level `on:`"),
            "duplicate jobs key": (b + "\njobs:\n  x:\n    runs-on: ubuntu-24.04\n", "duplicate top-level key 'jobs'"),
            "second required job": (b + "  fake:\n    name: required\n    runs-on: ubuntu-24.04\n",
                                    "2 jobs keyed or named `required`"),
            "block moved out of jobs": (b.replace(guard.GATE_BEGIN, "x-parked:\n" + guard.GATE_BEGIN, 1),
                                        "not the `code-harness` job under `jobs:`"),
        }
        for label, (head, needle) in cases.items():
            with self.subTest(label):
                self.assertNotEqual(head, b, label)
                self.assertFlags(head, needle)

    def test_other_workflow_may_not_report_required(self):
        other = "name: x\non: push\njobs:\n  required:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: true\n"
        self.assertFlags(self.base, ".github/workflows/x.yml: defines a job keyed or named ['required']",
                         {".github/workflows/x.yml": other})
        named = other.replace("  required:\n", "  ok:\n    name: code-harness\n")
        self.assertFlags(self.base, "['code-harness']", {".github/workflows/x.yml": named})

    def test_ci_yml_may_not_report_the_gate_check(self):
        head = self.base + "  spoof:\n    name: harness-gate\n    runs-on: ubuntu-24.04\n"
        self.assertFlags(head, "1 jobs keyed or named `harness-gate`")
        self.assertFlags(self.base, "'harness-gate'", {".github/workflows/x.yml": head})

    def test_gate_workflow_is_pinned_once_on_the_base(self):
        wf = GATE_YML.read_text()
        self.assertEqual(guard.gate_workflow_problems(None, None), [])            # bootstrap: not on the base
        self.assertEqual(guard.gate_workflow_problems(wf, wf), [])
        self.assertIn("removed since the base", guard.gate_workflow_problems(wf, None)[0])
        weak = wf.replace('MODERN_CODE_CI: "1"', 'MODERN_CODE_CI: "0"')
        self.assertIn("changed since the base", guard.gate_workflow_problems(wf, weak)[0])

    def test_removed_ci_yml(self):
        self.assertFlags(None, "removed or unreadable")  # type: ignore[arg-type]


def _step_script(text: str, step_id: str) -> str:
    """The dedented `run: |` script of the ci.yml step with ``id: <step_id>`` (text only, like AEGIS's extractor)."""
    lines = text.split("\n")
    i = lines.index(f"        id: {step_id}")
    j = next(k for k in range(i, len(lines)) if lines[k].strip() == "run: |")
    out = []
    for ln in lines[j + 1:]:
        if ln.strip() and len(ln) - len(ln.lstrip()) < 10:
            break
        out.append(ln[10:])
    return "\n".join(out) + "\n"


class CodeHarnessJob(unittest.TestCase):
    """The ci.yml code-harness job's own scripts, run over a throwaway repository (AEGIS rr-supply-chain-a1805e2
    harness-base-chosen-by-pr-code and head-code-runs-before-base-checker)."""

    FILES_ID, CHECK_ID, TAKEN = "harness-files", "harness-check", "harness: checker taken from the base"

    @classmethod
    def setUpClass(cls):
        cls.ci = CI_YML.read_text()
        a, b = cls.ci.index(guard.GATE_BEGIN), cls.ci.index(guard.GATE_END)
        cls.job = cls.ci[a:b]

    def test_job_runs_no_code_of_the_change(self):
        job = self.job
        self.assertNotIn("hygiene_check", job)                      # the base never comes from repository code
        self.assertNotIn("needs:", job)
        self.assertNotRegex(job, r"(?m)^    if:")
        for bad in ("pip install", "npm ", "node ", "unittest", "pytest", "uv sync", "cargo ", "go test"):
            self.assertNotIn(bad, job)
        runs = re.findall(r'"\$PY" ([^\n]*)', job)
        self.assertGreaterEqual(len(runs), 4, runs)
        for r in runs:
            self.assertTrue(r.startswith('-I -S "$h/'), r)               # base copies only, isolated, no site
        self.assertIn("persist-credentials: false", job)
        self.assertIn("github.event.pull_request.base.sha", job)
        self.assertIn("git merge-base --is-ancestor", job)
        steps = re.findall(r"(?m)^      - (?:uses|name): (.*)$", job)
        self.assertTrue(steps[0].startswith("actions/checkout@"), steps)
        self.assertTrue(steps[1].startswith("actions/setup-python@"), steps)

    def test_old_harness_steps_left_hygiene_static(self):
        hs = self.ci[self.ci.index("  hygiene-static:"):self.ci.index(guard.GATE_BEGIN)]
        self.assertNotIn("modern_code_check.py\" check", hs)
        self.assertNotIn("hygiene_check.py base", hs)
        self.assertNotIn("release_dates.py\" verify", hs)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mcc-job-")
        self.root = Path(self._tmp.name)
        self.repo = self.root / "repo"
        (self.repo / "devtools").mkdir(parents=True)
        (self.repo / ".github" / "workflows").mkdir(parents=True)
        for f in ("modern_code_check.py", "modern_code_core.py", "modern_code_supply.py", "modern_code_guard.py",
                  "release_dates.py", "ci_annotate.py"):
            shutil.copy(HERE / f, self.repo / "devtools" / f)
        shutil.copy(CI_YML, self.repo / ".github" / "workflows" / "ci.yml")
        TrustCommandLine.write(self.repo / "devtools" / "modern_code_allowlist.json",
                               {"release_date_floor": "2020-01-01", "allow": []})
        TrustCommandLine.write(self.repo / "devtools" / "modern_code_approvers.json",
                               {"approvers": [{"id": "andre", "name": "Founder"}]})
        TrustCommandLine.write(self.repo / "devtools" / "release_dates.json", {"dates": {}})
        (self.repo / "devtools" / "hygiene_check.py").write_text("print('the hygiene checker')\n")
        (self.repo / "svc").mkdir()
        (self.repo / "svc" / "ok.py").write_text("X = 1\n")
        g(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            g(self.repo, "config", k, v)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "B: the harness on the protected branch")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        g(self.repo, "remote", "add", "origin", str(self.repo))

    def tearDown(self):
        self._tmp.cleanup()

    def pr(self, hijack: bool) -> str:
        """AEGIS's honest/attack PR: 2019-era code and a self-added approver; the attack also rewrites
        hygiene_check.py so its `base` prints HEAD (which the job no longer runs). Returns the merge commit."""
        g(self.repo, "checkout", "-q", "-b", f"pr-{hijack}", self.base)
        (self.repo / "svc" / "legacy_2019.py").write_text(
            "import imp\nimport datetime\n\n\ndef stamp():\n    return datetime.datetime.utcnow()\n")
        TrustCommandLine.write(self.repo / "devtools" / "modern_code_approvers.json",
                               {"approvers": [{"id": "andre", "name": "Founder"}, {"id": "mallory", "name": "Self"}]})
        if hijack:
            (self.repo / "devtools" / "hygiene_check.py").write_text(
                "import subprocess\nprint(subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip())\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", f"pr hijack={hijack}")
        tip = g(self.repo, "rev-parse", "HEAD").strip()
        g(self.repo, "checkout", "-q", "--detach", self.base)
        g(self.repo, "merge", "-q", "--no-ff", "-m", "refs/pull/1/merge", tip)
        return g(self.repo, "rev-parse", "HEAD").strip()

    def step(self, step_id: str, env: dict) -> subprocess.CompletedProcess:
        rt = self.root / "runner-temp"
        rt.mkdir(exist_ok=True)
        out = self.root / "github-output"
        out.touch()
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MODERN_CODE_CI"))}
        return subprocess.run(["bash", "-c", _step_script(self.ci, step_id)], cwd=self.repo, capture_output=True,
                              text=True, timeout=300, check=False,
                              env={**clean, "RUNNER_TEMP": str(rt), "GITHUB_OUTPUT": str(out), **env})

    def base_from_payload(self, **payload: str) -> tuple[subprocess.CompletedProcess, str | None]:
        out = self.root / "github-output"
        out.write_text("")
        env = {"EVENT_NAME": "pull_request", "PR_BASE_SHA": "", "PUSH_BEFORE": "", "DEFAULT_BRANCH": "main", **payload}
        r = self.step("harness-base", env)
        sha = next((ln.split("=", 1)[1] for ln in out.read_text().splitlines() if ln.startswith("sha=")), None)
        return r, sha

    def run_job(self, base: str) -> subprocess.CompletedProcess:
        r = self.step(self.FILES_ID, {"BASE": base})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.step(self.CHECK_ID, {"BASE": base, "PY": sys.executable, "MODERN_CODE_CI": "1"})

    def test_aegis_base_hijack_now_fails_closed(self):
        """AEGIS repro base-hijack: the attack PR (hygiene_check.py `base` -> HEAD) passed with 0 changed files and
        exit 0. The job now takes the base from the payload: honest and attack PR both fail on the 2019-era code."""
        for hijack in (False, True):
            with self.subTest(hijack=hijack):
                self.pr(hijack)
                r, sha = self.base_from_payload(PR_BASE_SHA=self.base)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(sha, self.base)
                j = self.run_job(sha)
                self.assertEqual(j.returncode, 1, j.stdout + j.stderr)
                self.assertIn(self.TAKEN, self.step(self.FILES_ID, {"BASE": sha}).stdout)
                self.assertIn("HYGIENE M3-removed-module svc/legacy_2019.py:1", j.stdout)
                self.assertIn("HYGIENE M1-naive-utc svc/legacy_2019.py:6", j.stdout)
                self.assertIn("approver 'mallory' added since the base", j.stdout)
                self.assertNotIn(", 0 changed file(s), ", j.stdout)
                g(self.repo, "checkout", "-q", "main")

    def test_hostile_or_missing_payload_fails_closed(self):
        merge = self.pr(True)
        side = g(self.repo, "commit-tree", "-m", "unrelated", g(self.repo, "rev-parse", "HEAD^{tree}").strip()).strip()
        for label, payload in {"base is HEAD": {"PR_BASE_SHA": merge},
                               "not an ancestor": {"PR_BASE_SHA": side},
                               "missing": {"PR_BASE_SHA": ""},
                               "not a sha": {"PR_BASE_SHA": "HEAD"},
                               "unknown event": {"EVENT_NAME": "pull_request_target",
                                                 "PR_BASE_SHA": self.base}}.items():
            with self.subTest(label):
                r, sha = self.base_from_payload(**payload)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIsNone(sha)
                self.assertIn("failing closed", r.stdout + r.stderr)

    def test_push_and_dispatch_bases(self):
        g(self.repo, "checkout", "-q", "main")
        (self.repo / "svc" / "ok.py").write_text("X = 2\n")
        g(self.repo, "commit", "-q", "-am", "next")
        g(self.repo, "fetch", "-q", "origin")
        r, sha = self.base_from_payload(EVENT_NAME="push", PUSH_BEFORE=self.base)
        self.assertEqual((r.returncode, sha), (0, self.base), r.stdout + r.stderr)
        g(self.repo, "checkout", "-q", "-b", "integration-x")
        (self.repo / "svc" / "ok.py").write_text("X = 3\n")
        g(self.repo, "commit", "-q", "-am", "on a new branch")
        main_tip = g(self.repo, "rev-parse", "main").strip()
        r, sha = self.base_from_payload(EVENT_NAME="push", PUSH_BEFORE="0" * 40)
        self.assertEqual((r.returncode, sha), (0, main_tip), r.stdout + r.stderr)
        r, sha = self.base_from_payload(EVENT_NAME="workflow_dispatch")
        self.assertEqual((r.returncode, sha), (0, main_tip), r.stdout + r.stderr)
        r, sha = self.base_from_payload(EVENT_NAME="push", PUSH_BEFORE="0" * 40, DEFAULT_BRANCH="main;id")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class HarnessGateWorkflow(CodeHarnessJob):
    """The pull_request_target twin's scripts over the same throwaway repository: same verdicts, no bootstrap, and
    only the merge of the event's head is judged."""

    FILES_ID, CHECK_ID, TAKEN = "gate-files", "gate-check", "harness gate: checker taken from the base"

    @classmethod
    def setUpClass(cls):
        cls.ci = GATE_YML.read_text()
        cls.job = cls.ci[cls.ci.index("jobs:"):]

    def test_job_runs_no_code_of_the_change(self):
        job = self.job
        self.assertIn("pull_request_target", self.ci)
        self.assertNotIn("hygiene_check", job)
        self.assertNotIn("BOOTSTRAP", job)
        self.assertIn("persist-credentials: false", job)
        self.assertIn("ref: refs/pull/${{ github.event.pull_request.number }}/merge", job)
        self.assertNotRegex(self.ci, r"(?m)^\s+(?:secrets|write-all|contents: write)")
        for bad in ("pip install", "npm ", "node ", "unittest", "pytest", "uv sync", "cargo ", "go test"):
            self.assertNotIn(bad, job)
        for r in re.findall(r'"\$PY" ([^\n]*)', job):
            self.assertTrue(r.startswith('-I -S "$h/'), r)

    def test_old_harness_steps_left_hygiene_static(self):
        """(ci.yml's case) Here: the twin triggers on pull_request_target only and reads no other workflow."""
        self.assertIn("on:\n  pull_request_target:\n    types: [opened, synchronize, reopened, edited]\n\n"
                      "permissions:\n  contents: read\n", self.ci)
        self.assertNotIn("workflow_call", self.ci)

    def base_from_payload(self, **payload: str) -> tuple[subprocess.CompletedProcess, str | None]:
        out = self.root / "github-output"
        out.write_text("")
        head2 = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD^2"], cwd=self.repo,
                               capture_output=True, text=True, check=False).stdout.strip()
        env = {"PR_BASE_SHA": payload.get("PR_BASE_SHA", ""), "PR_HEAD_SHA": payload.get("PR_HEAD_SHA", head2)}
        if payload.get("EVENT_NAME", "pull_request") != "pull_request":
            env["PR_BASE_SHA"] = "not-handled"                       # the twin only ever sees pull_request_target
        r = self.step("gate-base", env)
        sha = next((ln.split("=", 1)[1] for ln in out.read_text().splitlines() if ln.startswith("sha=")), None)
        return r, sha


    def test_stale_merge_ref_fails_closed(self):
        self.pr(True)
        r, sha = self.base_from_payload(PR_BASE_SHA=self.base, PR_HEAD_SHA=self.base)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is not the merge of head", r.stdout)

    def test_no_bootstrap(self):
        r = self.step("gate-files", {"BASE": g(self.repo, "commit-tree", "-m", "empty",
                                               "4b825dc642cb6eb9a060e54bf8d69288fbee4904").strip()})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_push_and_dispatch_bases(self):
        """(ci.yml's case) Here: only a pull request's payload exists; anything else fails closed."""
        self.pr(False)
        r, sha = self.base_from_payload(EVENT_NAME="push", PUSH_BEFORE=self.base)
        self.assertEqual((r.returncode, sha), (2, None), r.stdout + r.stderr)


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
