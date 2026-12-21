"""Gate 5 sitting runner, round 5 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #4 of 91ac2a14.

Red team #4 (AEGIS run runner4-91ac2a1-20261221T163840Z). Each class names the finding it ports and is written to
run unchanged on 91ac2a14, where it fails (the attacker's input or timing is accepted there, refused here). Self-
contained helpers (no helper that 91ac2a14 lacks). Offline and synthetic only: no Railway, no network.
"""

import contextlib
import copy
import datetime as real_dt
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402

U = real_dt.timezone.utc
CLOCK = [None]


class FakeDT(real_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return CLOCK[0] if tz is None else CLOCK[0].astimezone(tz)


SHIM = types.SimpleNamespace(datetime=FakeDT, timedelta=real_dt.timedelta, timezone=real_dt.timezone,
                             date=real_dt.date)


def reg_count(root):
    reg = root / ".gate5-evidence-used"
    return len(os.listdir(reg)) if reg.exists() else 0


# =========================================================================== 1. check-then-confirm (rt-nemesis)
class CheckThenConfirm(r4.Base):
    """rt-nemesis unknown-unknown:2010 (high) BASELINE_STALE and business-logic-abuse:1412 (high) D12 first due: both
    were checked before the typed confirmation, which has no time limit."""

    def scenario(self, t_hist, t_begin, t_close, wait):
        with patch.object(sr, "dt", SHIM):
            CLOCK[0] = t_hist
            self.history(*before("closed-configuration"))
            CLOCK[0] = t_begin
            with patch.object(sr, "open_blockers", lambda n: []):
                self.call("begin", "closed-configuration")
            CLOCK[0] = t_close
            ev = {**T.staged("closed-configuration"), "backup_first_due_utc_seconds": sr.first_due_for(t_close)}

            def slow(phrase):
                CLOCK[0] = CLOCK[0] + wait

            with patch.object(sr, "confirm", slow):
                r = self.try_call("close", "closed-configuration", "--result", "PASS", "--evidence", self.ev(ev))
        return r

    def test_stale_baseline_after_a_slow_confirmation_refuses(self):
        t0 = real_dt.datetime(2026, 12, 22, 16, 0, tzinfo=U)
        r = self.scenario(t0, t0 + real_dt.timedelta(hours=1), t0 + real_dt.timedelta(hours=5, minutes=50),
                          real_dt.timedelta(hours=3))
        self.assertIsInstance(r, sr.Refused)
        self.assertIn("BASELINE_STALE", str(r))
        self.assertEqual(self.status_of("closed-configuration"), "UNKNOWN")

    def test_la_midnight_during_the_confirmation_refuses(self):
        tc = real_dt.datetime(2026, 12, 22, 7, 59, 30, tzinfo=U)  # 23:59:30 PST; confirmed 60 s later
        r = self.scenario(tc - real_dt.timedelta(hours=4), tc - real_dt.timedelta(minutes=30), tc,
                          real_dt.timedelta(seconds=60))
        self.assertIsInstance(r, sr.Refused)
        self.assertIn("FIRST_DUE_INVALID", str(r))
        self.assertEqual(self.status_of("closed-configuration"), "UNKNOWN")

    def test_begin_after_a_slow_confirmation_refuses(self):
        t0 = real_dt.datetime(2026, 12, 22, 16, 0, tzinfo=U)
        with patch.object(sr, "dt", SHIM):
            CLOCK[0] = t0
            self.history(*before("closed-configuration"))
            CLOCK[0] = t0 + real_dt.timedelta(hours=5, minutes=50)

            def slow(phrase):
                CLOCK[0] = CLOCK[0] + real_dt.timedelta(hours=1)

            with patch.object(sr, "confirm", slow), patch.object(sr, "open_blockers", lambda n: []):
                r = self.try_call("begin", "closed-configuration")
        self.assertIn("BASELINE_STALE", str(r))
        self.assertIsNone(self.status_of("closed-configuration"))


# =========================================================================== 2. STOP before the writer (rt-splitsecond)
class StopBeforeWriter(r4.Base):
    """rt-splitsecond toctou-window:1844 (high): a STOP file that lands while secret-provision's UNKNOWN record is
    written (the runner even chains it) does not stop the writer launch."""

    def setUp(self):
        super().setUp()
        self.history(*before("secret-provision"))
        self.binding = self.root / "binding.json"
        self.binding.write_text(json.dumps(T.binding_for(self.baseline)))
        self.launched = []

    def begin(self):
        def recorder(args, timeout):
            self.launched.append(os.path.lexists(self.run / "STOP"))
            return type("R", (), {"returncode": 1})()

        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", recorder):
            return self.try_call("begin", "secret-provision", "--binding", str(self.binding), "--evidence",
                                 self.ev({"environment_staged_changes": 0}))

    def test_stop_during_the_unknown_record_prevents_the_launch(self):
        real_link = os.link

        def link(a, b, *k, **kw):
            real_link(a, b, *k, **kw)
            if str(b).endswith("rec-%04d.json" % (2 * len(before("secret-provision")) + 1)):
                (self.run / "STOP").write_text("{}")  # the operator's out-of-band STOP

        with patch.object(sr.os, "link", link):
            r = self.begin()
        self.assertEqual(self.launched, [])
        self.assertIn("STOP", str(r))
        self.assertTrue(self.stopped())

    def test_stop_after_the_last_record_prevents_the_launch(self):
        real = sr.writer_argv

        def argv(run, binding):
            out = real(run, binding)
            (self.run / "STOP").write_text("{}")  # lands after every record, just before the launch
            return out

        with patch.object(sr, "writer_argv", argv):
            self.begin()
        self.assertEqual(self.launched, [])
        self.assertEqual(self.status_of("secret-provision"), "FAIL")

    def test_stop_while_the_writer_runs_ends_it(self):
        if not hasattr(sr, "WRITER_STOP_POLL_SECONDS"):
            self.fail("round 5: the runner does not watch STOP while the writer runs")
        state = self.run / "writer-state.json"
        stopper = subprocess.Popen([sys.executable, "-c", "import sys,time; time.sleep(0.5); "
                                    "open(sys.argv[1], 'w').write('{}')", str(self.run / "STOP")])
        t = time.monotonic()
        with self.assertRaises(sr.Refused):
            sr.run_writer_process([sys.executable, "-c", "import time; time.sleep(30)", "--state", str(state)],
                                  timeout=20)
        stopper.wait()
        self.assertLess(time.monotonic() - t, 10)


# =========================================================================== 3. identity, closed schemas
class TimestampIdentityAndClosedBaseline(r4.Base):
    """rt-revenant replay-accepted:557 (high): one capture instant in another ISO form, or with an extra key, is new
    evidence; rt-gremlin malformed-input-accepted:1615 (review): a baseline with per-service variable VALUES passes."""

    def close_baseline(self, run, b):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline", run=run)
        return self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(b), run=run)

    def test_same_instant_other_spelling_is_the_same_evidence(self):
        self.assertEqual(self.close_baseline(self.run, self.baseline), 0)
        t = real_dt.datetime.fromisoformat(self.baseline["captured_at"])
        for i, spelling in enumerate((t.astimezone(U).isoformat().replace("+00:00", "Z"),
                                      t.astimezone(real_dt.timezone(real_dt.timedelta(hours=-8))).isoformat())):
            run = self.root / ("run-%d" % i)
            run.mkdir(mode=0o700)
            r = self.close_baseline(run, {**self.baseline, "captured_at": spelling})
            self.assertNotEqual(r, 0, spelling)
            self.assertIn("EVIDENCE_ALREADY_USED", str(r))

    def test_unknown_keys_and_variable_values_refuse(self):
        values = copy.deepcopy(self.baseline)
        for s in values["services"]:
            s["variables"] = {n: "postgresql://app:hunter2hunter2@db.internal/app" for n in s["variableNames"]}
        hidden = copy.deepcopy(self.baseline)
        hidden["services"][0]["latestDeployment"] = {"meta": "postgresql://app:hunter2hunter2@db.internal/app"}
        for i, b in enumerate((values, {**self.baseline, "extra": 1}, hidden)):
            with self.subTest(i):
                run = self.root / ("run-k%d" % i)
                run.mkdir(mode=0o700)
                self.assertNotEqual(self.close_baseline(run, b), 0)
                self.assertNotEqual(self.status_of("baseline", run=run), "PASS")


# =========================================================================== 4. claim after commit (rt-blackout)
class ClaimAfterCommit(r4.Base):
    """rt-blackout partial-write-left:1149 and :1155 (high): evidence claimed before the anchor is burned by a refused
    or killed close; fail-open:1243 (review): key store down + read-only run directory loses the operator's FAIL."""

    def setUp(self):
        super().setUp()
        self.begin_open("compliance-commission", evidence=T.commission_guard())
        self.evf = self.ev(T.commission())

    def test_refused_anchor_burns_nothing(self):
        n = reg_count(self.root)
        self.ks.faults = ["fail"]
        self.assertIsInstance(self.try_call("close", "compliance-commission", "--result", "PASS", "--evidence",
                                            self.evf), sr.Refused)
        self.assertEqual(reg_count(self.root), n)
        self.assertEqual(self.try_call("close", "compliance-commission", "--result", "PASS", "--evidence", self.evf), 0)

    def test_killed_before_the_anchor_burns_nothing(self):
        n = reg_count(self.root)
        store = self.ks
        kill_file = self.root / "ks.json"

        def set_head(run_id, head):
            if head.endswith(":PASS"):
                kill_file.write_text(json.dumps({"heads": store.heads}))
                os.kill(os.getpid(), signal.SIGKILL)
            return type(store).set_head(store, run_id, head)

        pid = os.fork()
        if pid == 0:
            store.set_head = set_head
            with contextlib.suppress(BaseException):
                self.call("close", "compliance-commission", "--result", "PASS", "--evidence", self.evf)
            os._exit(0)
        _, wst = os.waitpid(pid, 0)
        self.assertTrue(os.WIFSIGNALED(wst))
        self.assertEqual(reg_count(self.root), n)
        self.assertEqual(self.try_call("close", "compliance-commission", "--result", "PASS", "--evidence", self.evf), 0)


class DoubleFaultFail(r4.Base):
    """rt-blackout fail-open:1243 (review): close FAIL with the key store down and the run directory read-only."""

    def test_operator_fail_is_not_lost(self):
        import errno
        self.begin_open("baseline")
        run_dir, real_open = str(self.run), os.open

        def ro_open(path, flags, *a, **k):
            if os.path.dirname(str(path)) == run_dir and flags & os.O_CREAT:
                raise OSError(errno.EROFS, "read-only", str(path))
            return real_open(path, flags, *a, **k)

        self.ks.faults = ["fail"] * 50
        with patch.object(sr.os, "open", ro_open):
            self.try_call("close", "baseline", "--result", "FAIL")
        self.ks.faults = []
        self.assertTrue(sr.status(self.run)["stopped"])
        self.assertNotEqual(self.try_call("close", "baseline", "--result", "PASS", "--evidence",
                                          self.ev(self.baseline)), 0)
        self.assertNotEqual(self.status_of("baseline"), "PASS")
        if hasattr(sr, "stop_marker_path"):
            with contextlib.redirect_stdout(self.out):
                sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
            self.assertEqual(self.status_of("baseline"), "FAIL")
            self.assertEqual(sr.status(self.run)["chain"], "VALID")


# =========================================================================== 5. merge (rt-counterfeit)
def git_fixture(root):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "HOME": str(root), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    repo = root / "git"
    repo.mkdir()

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env,
                              check=True).stdout.strip()
    git("init", "-q", "-b", "main")
    (repo / "f").write_text("base\n"); git("add", "f"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "lane"); (repo / "f").write_text("lane\n"); git("commit", "-qam", "lane")
    reviewed = git("rev-parse", "HEAD")
    git("checkout", "-q", "main"); (repo / "f").write_text("lane\n"); git("commit", "-qam", "squash")
    squash = git("rev-parse", "HEAD")
    (repo / "f").write_text("other\n"); git("commit", "-qam", "other")
    other = git("rev-parse", "HEAD")
    return repo, base, reviewed, squash, other


class MergeIsProven(r4.Base):
    """rt-counterfeit vacuous-success-condition:1480 (high): merge closes PASS with no merge (the readback is the
    unchanged post-repoint state and `checked` is any non-empty list)."""

    def setUp(self):
        super().setUp()
        self.repo, self.base_c, self.reviewed, self.squash, self.other = git_fixture(self.root)
        for p in (patch.object(sr, "GIT_REPO", self.repo, create=True),
                  patch.object(sr, "MERGE_BASE_COMMIT", self.base_c, create=True)):
            p.start()
            self.addCleanup(p.stop)
        self.begin_open("merge")
        self.named = [c for a in sr.BY_NAME["merge"]["actions"] for c in a.split("; ")]

    def good(self, **kw):
        return {"services": T.readback(), "result": "PASS", "checked": self.named, "main_merge_commit": self.squash,
                "reviewed_head_commit": self.reviewed, **kw}

    def test_vacuous_and_unproven_merges_refuse(self):
        cases = [{"services": T.readback(), "result": "PASS", "checked": ["merge not performed; CI not checked"]},
                 {k: v for k, v in self.good().items() if k not in ("main_merge_commit", "reviewed_head_commit")},
                 self.good(checked=self.named[:-1]),
                 self.good(main_merge_commit=self.base_c),
                 self.good(main_merge_commit=self.other),
                 self.good(main_merge_commit="0" * 40)]
        for i, ev in enumerate(cases):
            with self.subTest(i):
                self.assertNotEqual(self.try_call("close", "merge", "--result", "PASS", "--evidence",
                                                  self.ev(ev)), 0)
        self.assertEqual(self.status_of("merge"), "UNKNOWN")
        self.assertEqual(self.close("merge", self.good()), 0)


# =========================================================================== 6. anchored registry (rt-revenant)
class AnchoredRegistry(r4.Base):
    """rt-revenant replay-accepted:1208 (review): deleting the evidence registry lets a new run relaunch the writer;
    replay-accepted:661 (review, E1): the run-dir anchor key is case-sensitive."""

    def test_deleted_or_rolled_back_registry_refuses(self):
        self.begin_open("baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        reg = self.root / ".gate5-evidence-used"
        saved = {p.name: p.read_bytes() for p in reg.iterdir()}
        shutil.rmtree(reg)
        run2 = self.root / "run2"
        run2.mkdir(mode=0o700)
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline", run=run2)
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline), run=run2)
        self.assertNotEqual(r, 0)
        self.assertIn("EVIDENCE_REGISTRY_MISSING", str(r))

    def test_run_dir_key_folds_case_and_normalisation(self):
        self.assertEqual(sr.dir_id(Path("/p/Run\u00e9")), sr.dir_id(Path("/p/rune\u0301")))


# =========================================================================== 7. fatal guard facts first (rt-gremlin)
class FatalGuardFactFirst(r4.Base):
    """rt-gremlin validation-inconsistent:1718 (review): railway_config_apply_used=true is dropped (GUARD_SCHEMA, run
    not stopped) when any unrelated part of the guard evidence is malformed."""

    def test_fatal_fact_stops_despite_malformed_rows(self):
        self.history(*before("secret-commit"))
        g = T.guard()
        g["railway_config_apply_used"] = True
        g["compliance_deployments"][0]["extra"] = "x"
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(g))
        self.assertIn("RAILWAY_CONFIG_APPLY_USED", str(r))
        self.assertTrue(self.stopped())


# =========================================================================== 8. smaller items
class SmallerItems(r4.Base):
    """rt-counterfeit vacuous-success-condition:capacity_report.py:32 (review); rt-inquisitor claim-falsified
    checklist:413 (review): SIGTERM after the CLOSE confirmation, before the PASS anchor, is swallowed."""

    def test_empty_capacity_measurement_refuses(self):
        now = real_dt.datetime.now(U)
        ev = {"measured_at": now.isoformat(), "stores": {m: {"source_bytes": 0, "one_client_growth_bytes": 0}
                                                         for m in sr.capacity_report.MEMBERS}}
        with self.assertRaises(sr.Refused):
            sr.verify("capacity", ev, self.run, self.frozen)

    def test_signal_at_the_pass_anchor_fails_and_stops(self):
        self.begin_open("baseline")
        self.ks.faults = ["sigterm"]
        r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertNotEqual(r, 0)
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertTrue(self.stopped())

    def test_signal_at_the_pass_anchor_on_a_confirmed_path_fails_and_stops(self):
        self.history("baseline")
        self.ks.faults = [None, "sigterm"]  # the UNKNOWN anchor is clean; the decisions PASS anchor gets the signal
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "decisions")
        self.assertNotEqual(r, 0)
        self.assertEqual(self.status_of("decisions"), "FAIL")


class FreezeAndRunnerAgree(unittest.TestCase):
    """rt-gremlin validation-inconsistent:freeze_plan.py:189 (review): freeze crashes (AttributeError/TypeError) on
    baselines the runner accepts; they must agree, with named refusals only."""

    def test_agreement_on_malformed_baselines(self):
        from test_sitting_runner import synthetic_baseline
        mutations = []
        for value in (None, [], "", 0, {"x": 1}, [{}]):
            for path in (("config", "deploy"), ("config", "source"), ("config", "volumeMounts"), ("domains",),
                         ("tcpProxies",), ("latestDeployment",), ("service", "state")):
                mutations.append((path, value))
        crashes = []
        for path, value in mutations:
            b = synthetic_baseline()
            target = b["services"][0]
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = value
            raw = json.dumps(b)
            try:
                fp.freeze(raw)
                frozen_ok = True
            except fp.Refused:
                frozen_ok = False
            except Exception as e:  # noqa: BLE001
                crashes.append((path, value, type(e).__name__))
                continue
            try:
                fp.check_baseline(json.loads(raw))
                runner_ok = True
            except fp.Refused:
                runner_ok = False
            self.assertEqual(frozen_ok, runner_ok, (path, value))
        self.assertEqual(crashes, [])


if __name__ == "__main__":
    unittest.main()
