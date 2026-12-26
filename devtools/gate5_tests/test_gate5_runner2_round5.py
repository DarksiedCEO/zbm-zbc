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
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from table_pins import K  # noqa: E402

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
            from runner2_support import closed_configuration_close, plan_export  # round 12: converged_export
            ev = closed_configuration_close(self.frozen, sr.first_due_for(t_close), plan_export(
                self.frozen, True, t_close.strftime("%Y-%m-%dT%H:%M:%S.%fZ")))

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

        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", __import__("runner2_support").began(recorder)):
            return self.try_call("begin", "secret-provision", "--binding", str(self.binding), "--evidence",
                                 self.ev(__import__("runner2_support").inventory_export(self.frozen)))

    def test_stop_during_the_unknown_record_prevents_the_launch(self):
        real_link = os.link

        def link(a, b, *k, **kw):
            real_link(a, b, *k, **kw)
            if str(b).endswith("rec-%04d.json" % (2 * len(before("secret-provision")) + 1)):
                (self.run / "STOP").write_text("{}")  # the operator's out-of-band STOP

        with rs.disk(link=link):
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
        # R14-Q1: nothing is recorded before the writer's READY, so a STOP before the launch begins nothing.
        self.assertIsNone(self.status_of("secret-provision"))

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

    def claimed_for_this_step_only(self, before):
        """Round 20: the claims come before the commit. A transition that did not happen leaves them, for this run and this step:
        the same close works (asserted by the caller), and no other step or run can take the evidence."""
        reg = self.root / sr.REGISTRY_NAME
        rows = [json.loads(p.read_text()) for p in reg.iterdir() if not p.name.startswith(".")]
        mine = json.loads((self.run / "manifest.json").read_text())["run_id"]
        self.assertGreater(len(rows), before)
        self.assertEqual({(r["run_id"], r["step"]) for r in rows if r["n"] > before}, {(mine, "compliance-commission")})
        ids = [p.name for p in reg.iterdir() if not p.name.startswith(".") and json.loads(p.read_text())["n"] > before]
        run = sr.open_run(self.run, self.plan)[0]
        for i in ids:
            with self.assertRaisesRegex(sr.Refused, "^EVIDENCE_ALREADY_USED$"):
                sr.evidence_unused(run, [i], "ledger-switch")
            run.m = {**run.m, "run_id": "another"}
            with self.assertRaisesRegex(sr.Refused, "^EVIDENCE_ALREADY_USED$"):
                sr.evidence_unused(run, [i], "compliance-commission")
            run.m = {**run.m, "run_id": mine}

    def test_refused_anchor_burns_nothing(self):
        n = reg_count(self.root)
        self.ks.faults = ["fail"]
        self.assertIsInstance(self.try_call("close", "compliance-commission", "--result", "PASS", "--evidence",
                                            self.evf), sr.Refused)
        self.claimed_for_this_step_only(n)
        self.assertEqual(self.try_call("close", "compliance-commission", "--result", "PASS", "--evidence", self.evf), 0)

    def test_killed_before_the_anchor_burns_nothing(self):
        n = reg_count(self.root)
        store = self.ks
        kill_file = self.root / "ks.json"

        def set_head(run_id, head):
            if head.endswith(":PASS"):
                kill_file.write_text(json.dumps({"heads": store.heads, "registry": store.registry}))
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
        store.registry.update(json.loads(kill_file.read_text())["registry"])  # the real key store keeps what the child wrote
        self.claimed_for_this_step_only(n)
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
        with rs.disk(open=ro_open):
            self._last = self.try_call("close", "baseline", "--result", "FAIL")
        self.ks.faults = []
        self.assertNotIn("NOTHING_DURABLE", str(getattr(self, "_last", "")))
        self.assertTrue(sr.status(self.run)["stopped"])
        self.assertNotEqual(self.try_call("close", "baseline", "--result", "PASS", "--evidence",
                                          self.ev(self.baseline)), 0)
        self.assertNotEqual(self.status_of("baseline"), "PASS")
        if True:
            # Round 17: the latch was set, so the refused close above completed the stop (stop_seen).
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
    # Round 7: the later main commit touches another file (main's tip must still hold the lane's change).
    (repo / "g").write_text("other\n"); git("add", "g"); git("commit", "-qm", "other")
    other = git("rev-parse", "HEAD")
    return repo, base, reviewed, squash, other


class MergeIsProven(r4.Base):
    """rt-counterfeit vacuous-success-condition:1480 (high): merge closes PASS with no merge (the readback is the
    unchanged post-repoint state and `checked` is any non-empty list)."""

    def setUp(self):
        super().setUp()
        self.repo, self.base_c, self.reviewed, self.squash, self.other = git_fixture(self.root)
        for p in (patch.object(sr, "GIT_REPO", self.repo, create=True),
                  patch.object(sr, "MERGE_BASE_COMMIT", self.base_c, create=True),
                  patch.object(sr, "MAIN_REF", "refs/heads/main", create=True)):
            p.start()
            self.addCleanup(p.stop)
        # Round 6 (A4): the reviewed head is pinned in the frozen plan.
        self.frozen = fp.freeze(json.dumps(self.baseline), self.reviewed)
        self.plan.write_text(json.dumps(self.frozen))
        self.begin_open("merge")
        self.named = [c for a in K.sitting_runner.BY_NAME["merge"]["actions"] for c in a.split("; ")]

    def good(self, **kw):
        return {"services": T.readback(), "result": "PASS", "checked": self.named, "main_merge_commit": self.squash,
                "reviewed_head_commit": self.reviewed, **kw}

    def test_vacuous_and_unproven_merges_refuse(self):
        cases = [({"services": T.readback(), "result": "PASS", "checked": ["merge not performed; CI not checked"]},
                  "READBACK_SCHEMA"),
                 ({k: v for k, v in self.good().items() if k not in ("main_merge_commit", "reviewed_head_commit")},
                  "READBACK_SCHEMA"),
                 (self.good(checked=self.named[:-1]), "ATTESTATION_CHECKS_NOT_STEP"),
                 (self.good(main_merge_commit=self.base_c), "MERGE_COMMIT_NOT_ON_MAIN"),  # round 6 rule
                 (self.good(main_merge_commit=self.other), "MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD"),
                 (self.good(main_merge_commit="0" * 40), "MERGE_COMMIT_UNVERIFIABLE")]
        for i, (ev, code) in enumerate(cases):
            with self.subTest(i):
                r = self.try_call("close", "merge", "--result", "PASS", "--evidence", self.ev(ev))
                self.assertNotEqual(r, 0)
                if hasattr(sr, "merge_commit_check"):
                    self.assertIn(code, str(r))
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
            self.assertEqual(str(self.try_call("begin", "baseline", run=run2)), "EVIDENCE_REGISTRY_MISSING:NOTHING_WAS_WRITTEN")  # round 22: a new run asks first
            self.assertEqual(list(run2.iterdir()), [])
            self.assertEqual(str(self.try_call("begin", "decisions")), "EVIDENCE_REGISTRY_MISSING")

    def test_run_dir_key_folds_case_and_normalisation(self):
        self.assertEqual(sr.dir_id(Path("/p/Run\u00e9")), sr.dir_id(Path("/p/rune\u0301")))


# =========================================================================== 7. fatal guard facts first (rt-gremlin)
class FatalGuardFactFirst(r4.Base):
    """rt-gremlin validation-inconsistent:1718 (review): railway_config_apply_used=true is dropped (GUARD_SCHEMA, run
    not stopped) when any unrelated part of the guard evidence is malformed."""

    def test_a_fact_in_a_file_of_another_form_is_not_judged_and_not_lost(self):
        """Round 26: the form comes first; the refusal names the fact, and the file leaves a record."""
        self.history(*before("secret-commit"))
        g = T.guard()
        g["railway_config_apply_used"] = True
        g["compliance_deployments"][0]["extra"] = "x"
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(g))
        self.assertEqual(str(r), "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN")
        self.assertIn("RAILWAY_CONFIG_APPLY_USED", str(r.more))
        self.assertFalse(self.stopped())
        self.assertEqual([x["kind"] for x in sr.status(self.run)["guard_doubts"]], ["UNJUDGED"])


# =========================================================================== 8. smaller items
class SmallerItems(r4.Base):
    """rt-counterfeit vacuous-success-condition:capacity_report.py:32 (review); rt-inquisitor claim-falsified
    checklist:413 (review): SIGTERM after the CLOSE confirmation, before the PASS anchor, is swallowed."""

    def test_empty_capacity_measurement_refuses(self):
        now = real_dt.datetime.now(U)
        ev = {"measured_at": now.isoformat(), "stores": {m: {"source_bytes": 0, "source_files": 0, "available_bytes": 2 ** 32}
                                                         for m in K.capacity_report.MEMBERS}}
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


# =========================================================================== 9. rt-mutagen (red team #4) survivors
class MutagenR4(r4.Base):
    """rt-mutagen mutant-survived (red team #4, 91ac2a14 line numbers): one killing test each, confirmed by applying
    the mutation to the current code (lane notes). M12 is moot: the re-check after the claim is gone because the
    claim now happens after commit. These pin behaviour; most pass on 91ac2a14 too."""

    def test_M13_stop_between_anchor_and_link_is_honoured(self):
        self.begin_open("baseline")
        run_dir, store = self.run, self.ks

        def set_head(run_id, head):
            type(store).set_head(store, run_id, head)
            if head.endswith(":PASS"):
                (run_dir / "STOP").write_text("{}")

        with patch.object(store, "set_head", set_head):
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertNotEqual(r, 0)
        self.assertNotEqual(self.status_of("baseline"), "PASS")
        self.assertTrue(self.stopped())

    def test_M28_signal_killed_writer_is_fail(self):
        self.history(*before("secret-provision"))
        b = self.root / "binding.json"
        b.write_text(json.dumps(T.binding_for(self.baseline)))

        def killed(args, timeout):
            self.writer_state(T.WRITER_NAMES)
            return type("R", (), {"returncode": -9})()

        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", __import__("runner2_support").began(killed)):
            self.try_call("begin", "secret-provision", "--binding", str(b), "--evidence",
                          self.ev(__import__("runner2_support").inventory_export(self.frozen)))
        self.assertEqual(self.status_of("secret-provision"), "FAIL")

    def test_M45_tcp_proxy_drift_refuses(self):
        b = copy.deepcopy(self.baseline)
        b["services"][0]["tcpProxies"] = [{"domain": "x.proxy.example.net", "proxyPort": 5432,
                                           "applicationPort": 5432}]  # round 6b: a well-formed proxy
        self.assertRefused("BASELINE_TCP_PROXY_DRIFT", sr.verify, "baseline", b, self.run, self.frozen)

    def test_M43_baseline_older_than_two_hours_refuses(self):
        old = {**self.baseline, "captured_at": (real_dt.datetime.now(U) - real_dt.timedelta(hours=2, minutes=30))
               .isoformat()}
        self.assertRefused("BASELINE_NOT_FRESH", sr.verify, "baseline", old, self.run, self.frozen)

    def test_M05_unanchored_record_with_a_bad_hmac_is_invalid(self):
        self.call("begin", "baseline")
        recs = self.records()
        r = json.loads(recs[-1].read_text())
        m, _ = sr.load_manifest(self.run)
        stop = dict(r, seq=r["seq"] + 1, status="STOP", step="baseline", evidence_sha256=None, note="forged",
                    prev_record_sha256=sr.sha(recs[-1].read_bytes()), hmac="0" * 64)
        (self.run / ("rec-%04d.json" % stop["seq"])).write_bytes(sr.canonical(stop))
        self.assertIn("RECORD_HMAC_INVALID", sr.status(self.run)["chain"])

    def test_M82_identity_normalises_values(self):
        self.assertEqual(sr.evidence_identity({"checked": ["caf\u00e9"]}),
                         sr.evidence_identity({"checked": ["cafe\u0301"]}))

    def test_M06_run_dir_anchor_mismatch_refuses(self):
        self.call("begin", "baseline")
        run_id, _, ino = self.ks.dirs[sr.dir_id(self.run)].split(":")
        self.ks.dirs[sr.dir_id(self.run)] = run_id + ":" + "0" * 64 + ":" + ino
        self.assertRefused("RUN_DIR_ANCHOR_MISMATCH", sr.open_run, self.run, self.plan)

    def test_M09_head_two_past_the_files_refuses(self):
        self.history("baseline", "decisions")
        for p in self.records()[-2:]:
            p.unlink()
        self.assertIn("RECORD_MISSING", sr.status(self.run)["chain"])

    def test_M21_plain_stop_refuses_begin_before_the_confirmation(self):
        self.history("baseline")
        (self.run / "STOP").write_text("{}")
        asked = []
        with patch.object(sr, "confirm", lambda p: asked.append(p)), patch.object(sr, "open_blockers", lambda n: []):
            self.assertRefused("RUN_STOPPED", self.call, "begin", "decisions")
        self.assertEqual(asked, [])

    def test_M25_existing_writer_state_refuses_before_begin(self):
        self.history(*before("secret-provision"))
        (self.run / "writer-state.json").write_text("{}")
        b = self.root / "binding.json"
        b.write_text(json.dumps(T.binding_for(self.baseline)))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertRefused("WRITER_STATE_ALREADY_PRESENT", self.call, "begin", "secret-provision", "--binding",
                               str(b), "--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen)))
        self.assertIsNone(self.status_of("secret-provision"))

    def test_M31_refusal_with_a_pending_signal_is_fail_and_stop(self):
        self.begin_open("baseline")

        def refusing(*a, **k):
            sr._HELD.append(signal.SIGTERM)
            raise sr.Refused("SYNTHETIC_REFUSAL")

        with patch.object(sr, "load_evidence_full", refusing):
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIn("STEP_FAILED_STOPPED", str(r))
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_M35_first_due_now_is_already_past(self):
        now = real_dt.datetime.now(U).replace(microsecond=0)
        self.history("closed-configuration", facts={"closed-configuration": {"first_due_utc_seconds":
                                                                              int(now.timestamp())}})
        ev = {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "captured_at": __import__("runner2_support").captured_at(), "first_due_utc_seconds": int(now.timestamp())}
        self.assertRefused("FIRST_DUE_IN_PAST", sr.verify, "schedule", ev, self.run, self.frozen, now=now)

    def test_M42_duplicate_checks_refuse(self):
        self.assertRefused("ATTESTATION_INCOMPLETE", sr.attest, {"result": "PASS", "checked": ["a", "a"]})

    def test_M52_writer_names_limit_is_exact(self):
        names = ["svc.N_%d" % i for i in range(K.sitting_runner.WRITER_NAMES_LIMIT + 1)]
        (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": names,
                                                                "attempted_name": None}))
        self.assertRefused("WRITER_STATE_TOO_MANY_NAMES", sr.writer_state_check, self.run)

    def test_M67_stop_anchors_an_unanchored_final_fail(self):
        self.begin_open("merge")
        self.ks.faults = [None] + ["fail"] * 10  # the STOP anchors; the FAIL anchor keeps failing
        self.try_call("close", "merge", "--result", "FAIL")
        self.ks.faults = []
        self.assertEqual(sr.status(self.run)["tail"], "UNANCHORED_RECORD")
        with contextlib.redirect_stdout(self.out):
            sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
        st = sr.status(self.run)
        self.assertEqual((st["chain"], st["tail"]), ("VALID", "COMMITTED"))

    def test_M70_failure_after_the_unknown_intent_writes_stop(self):
        self.history("baseline")
        real_link = os.link

        def link(a, b, *k, **kw):
            if str(b).endswith("rec-0003.json"):
                raise OSError(5, "synthetic")
            return real_link(a, b, *k, **kw)

        with rs.disk(link=link), patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "decisions")  # round 29: the head is taken back, so nothing was begun and nothing is stopped
            self.assertEqual((str(r), (self.run / "STOP").exists()), ("NOT_DONE:OSError:TRY_AGAIN", False))
            with patch.object(sr.Run, "_take_back", lambda run: False):  # it cannot be taken back: the intent stands
                r = self.try_call("begin", "decisions")
        self.assertIn("STEP_FAILED_STOPPED", str(r))
        self.assertTrue((self.run / "STOP").exists())

    def test_M75_renamed_record_is_a_chain_gap(self):
        self.history("baseline")
        recs = self.records()
        recs[0].rename(self.run / "rec-0009.json")
        self.assertIn("CHAIN_GAP", sr.status(self.run)["chain"])

    def test_M77_listed_name_that_is_a_directory_is_unlisted(self):
        d = self.root / "g"
        shutil.copytree(GATE5, d, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache"))
        (d / "report_README.md").unlink()
        (d / "report_README.md").mkdir()
        with patch.object(sr, "ROOT", d), patch.object(sr, "DECISIONS", d / "open_decisions.json"):
            sr._reset_snapshot()
            self.assertRefused("CODE_UNLISTED:\"report_README.md\":NOT_OUR_WORDS", sr.code_manifest)

    def test_M79_secret_shaped_key_refuses(self):
        self.assertRefused("SECRET", sr.load_evidence, self.ev({"sk_live_" + "Q" * 20: "x"}))

    def test_M95_writer_refuses_a_reference_value(self):
        import provision_operator as po
        from test_provision_operator import Fake
        f = Fake()
        role = next(r for r in sorted(f.data) if "LEGAL_SERVICE_TOKEN" in f.data[r])
        f.data[role]["LEGAL_SERVICE_TOKEN"] = "${{shared.SECRET}}"
        with self.assertRaises(po.Refused):
            po.execute(f.binding, self.root / "state", f.read, f.write, f.prompt, f.generate)
        self.assertEqual(f.writes, [])


class LaneMRound5(r4.Base):
    """Lane M chunks (seeds 51-53) on the round-5 lines: killing tests for the non-equivalent survivors."""

    def shape(self, mutate):
        from test_sitting_runner import synthetic_baseline
        b = synthetic_baseline()
        mutate(b)
        with self.assertRaises(fp.Refused):
            fp.check_baseline(b)

    def test_freeze_shape_refusals(self):
        self.shape(lambda b: b["environment"]["project"].update(extra=1))
        self.shape(lambda b: b["environment"].update(volumes={}))
        self.shape(lambda b: b["environment"].update(sharedVariableNames=[1]))
        self.shape(lambda b: b["services"][0]["config"]["source"].update(extra="x"))
        self.shape(lambda b: b["services"][0].update(domains=[]))

    def test_registry_chain_break_refuses(self):
        self.begin_open("baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        reg = self.root / ".gate5-evidence-used"
        f = next(reg.iterdir())
        mk = json.loads(f.read_text())
        mk["prev"] = "f" * 64
        f.write_text(json.dumps(mk))
        self.assertRefused("EVIDENCE_REGISTRY_BROKEN", sr.evidence_claims, self.ks)

    def test_different_instants_are_different_evidence(self):
        a = sr.evidence_identity({"captured_at": "2026-12-21T10:00:00+00:00"})
        self.assertNotEqual(a, sr.evidence_identity({"captured_at": "2026-12-21T10:00:01+00:00"}))
        self.assertEqual(a, sr.evidence_identity({"captured_at": "2026-12-21T02:00:00-08:00"}))

    def test_fatal_guard_rows_with_one_field(self):
        for row in ({"stopped_at": "store.open", "extra": 1}, {"deployment_status": "SUCCESS", "x": 1},
                    {"stopped_at": "config.load", "deployment_status": "SUCCESS", "x": 1}):
            with self.subTest(row=row):
                g = {**T.guard(), "compliance_deployments": [row]}
                # A row with an unknown key is malformed guard evidence.
                self.assertRefused("GUARD_EVIDENCE_MALFORMED", sr.verify, "compliance_guard", g, self.run,
                                   self.frozen)

    def test_signal_pending_at_the_writer_launch_fails_without_launch(self):
        self.history(*before("secret-provision"))
        b = self.root / "binding.json"
        b.write_text(json.dumps(T.binding_for(self.baseline)))
        launched = []
        real = sr.writer_argv

        def argv(run, binding):
            sr._HELD.append(signal.SIGTERM)
            return real(run, binding)

        with patch.object(sr, "writer_argv", argv), patch.object(sr, "open_blockers", lambda n: []), \
                patch.object(sr, "run_writer_process", lambda a, timeout, on_ready=None: launched.append(1)):
            self.try_call("begin", "secret-provision", "--binding", str(b), "--evidence",
                          self.ev(__import__("runner2_support").inventory_export(self.frozen)))
        self.assertEqual(launched, [])
        self.assertIsNone(self.status_of("secret-provision"))  # R14-Q1: nothing begun before READY

    def test_capacity_needs_every_store_non_empty(self):
        now = real_dt.datetime.now(U)
        stores = {m: {"source_bytes": 10, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}
        stores["ledger"]["source_bytes"] = 0
        self.assertRefused("CAPACITY_EMPTY_MEASUREMENT", sr.verify, "capacity",
                           {"measured_at": now.isoformat(), "stores": stores}, self.run, self.frozen)

    def test_keychain_registry_items(self):
        calls = []

        def run(args, **kw):
            calls.append((args, kw.get("input")))
            return subprocess.CompletedProcess(args, 0, ("3:" + "a" * 64 + "\n").encode(), b"")

        k = sr.MacKeychain()
        with patch.object(sr.subprocess, "run", side_effect=run):
            self.assertEqual(k.get_registry("b" * 64), "3:" + "a" * 64)
            k.set_registry("b" * 64, "4:" + "c" * 64)
            self.assertRefused("KEYSTORE_REGISTRY_ID", k.get_registry, None)
        self.assertIn(b" -U ", calls[-1][1])  # the registry anchor is updated in place


class FounderApproval(unittest.TestCase):
    """Governance (brief section 10; Andre 2026-12-21 09:22 PT): a Claude review is advisory;
    FOUNDER_CONFIRMATION_REQUIRED blocks like DEFERRED. Round 9 (REDESIGN C): the founder approval is typed at the
    decisions step (test_gate5_runner2_round9); no field in open_decisions.json is an approval, and a row that still
    carries the round-8 founder_approval field refuses (closed row schema)."""

    def live(self):
        return json.loads((GATE5 / "open_decisions.json").read_text())

    def test_live_file(self):
        d = self.live()
        fp.check_decisions(d)
        status = {r["id"]: r["status"] for r in d["decisions"]}
        self.assertEqual(sorted(k for k, v in status.items() if v != "RESOLVED"), ["D14-audit-price",
                                                                                   "D16-seo-robots-fix"])
        self.assertEqual(sum(v == "RESOLVED" for v in status.values()), 14)
        self.assertFalse(any("founder_approval" in r for r in d["decisions"]))
        manifest = (GATE5 / "rollout_manifest.json").read_text()
        self.assertNotIn("Claude approves", manifest)
        self.assertIn("advisory", manifest)

    def test_freeze_and_runner_refuse_the_old_approval_field(self):
        d = self.live()
        next(x for x in d["decisions"] if x["status"] == "RESOLVED")["founder_approval"] = [
            {"ledger_id": "FA-20261221-1045-1"}]
        with self.assertRaisesRegex(fp.Refused, "^DECISIONS_SCHEMA$"):
            fp.check_decisions(d)
        with tempfile.TemporaryDirectory() as t:
            g = Path(t) / "gate5"
            shutil.copytree(GATE5, g, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache"))
            (g / "open_decisions.json").write_text(json.dumps(d))
            from test_sitting_runner import synthetic_baseline
            with patch.object(fp, "ROOT", g), self.assertRaisesRegex(fp.Refused, "^DECISIONS_SCHEMA$"):
                fp.freeze(json.dumps(synthetic_baseline()), "ab" * 20)
            with patch.object(sr, "DECISIONS", g / "open_decisions.json"):
                sr._reset_snapshot()
                try:
                    with self.assertRaisesRegex(sr.Refused, "^DECISIONS_SCHEMA$"):
                        sr.open_blockers("baseline")
                finally:
                    sr._reset_snapshot()

    def test_founder_confirmation_required_blocks_like_deferred(self):
        d = self.live()
        r = next(x for x in d["decisions"] if x["id"].startswith("D13"))
        r["status"] = "FOUNDER_CONFIRMATION_REQUIRED"
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "open_decisions.json"
            f.write_text(json.dumps(d))
            with patch.object(sr, "DECISIONS", f):
                sr._reset_snapshot()
                try:
                    self.assertIn(r["id"], sr.open_blockers("baseline"))
                    self.assertNotIn(r["id"], sr.open_blockers("decisions"))
                finally:
                    sr._reset_snapshot()


class Round5EndToEnd(r4.CliEndToEnd):
    """Wiring (round 5) through the runner's own __main__ (python3 -I -B -P, pty confirmations): a SIGTERM at the PASS
    anchor ends the step FAIL + STOP (rt-inquisitor checklist:413); a deleted evidence registry refuses
    (rt-revenant :1208)."""

    test_init_begin_close_status = test_sigterm_at_the_head_anchor_fails_and_stops = None
    test_wiped_directory_refuses_in_the_cli = test_reordered_evidence_replay_refused_in_the_cli = None

    def test_sigterm_at_the_pass_anchor(self):
        self.assertEqual(self.cli(*self.args("begin", "baseline"))[0], 0)
        evf = self.priv / "baseline.json"
        evf.write_text(json.dumps(self.baseline))
        rc, _, err = self.cli(*self.args("close", "baseline", "--result", "PASS", "--evidence", str(evf)),
                              fault="sigterm-at-pass")
        self.assertEqual(rc, 2, err)
        self.assertIn("STEP_FAILED_STOPPED", err)
        rc, out, _ = self.cli(*self.args("status"))
        st = json.loads(out)
        self.assertEqual((rc, st["stopped"], st["steps"][0]["status"]), (2, True, "FAIL"))

    def test_deleted_registry_refuses(self):
        self.assertEqual(self.cli(*self.args("begin", "baseline"))[0], 0)
        evf = self.priv / "baseline.json"
        evf.write_text(json.dumps(self.baseline))
        self.assertEqual(self.cli(*self.args("close", "baseline", "--result", "PASS", "--evidence", str(evf)))[0], 0)
        shutil.rmtree(self.priv / ".gate5-evidence-used")
        rc, _, err = self.cli(*self.args("begin", "decisions"))
        self.assertEqual(rc, 2)
        self.assertIn("EVIDENCE_REGISTRY_MISSING", err)


if __name__ == "__main__":
    unittest.main()
