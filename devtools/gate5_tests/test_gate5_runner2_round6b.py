"""Gate 5 sitting runner, round 6b (eng-gate5-runner2, Dec 21 2026): regression tests for red team #6 of 5f8a6299.

Red team #6 (AEGIS run runner6-5f8a629-20261221T212216Z) and the rt-mutagen #6 survivors. Threat model as in round
6: Andre's account is trusted; honest mistakes, crashes, outages, bad provider data, the operator's own STOP and
plain bugs are in scope. Offline and synthetic only.
"""

import copy
import datetime as real_dt
import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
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
from test_gate5_runner2_round6 import drop_stop_on  # noqa: E402

U = real_dt.timezone.utc


class Refuses:
    def assertRefused(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused)) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))


# =========================================================================== 1. crash safety (rt-gremlin high)
class CrashSafety(Refuses, r4.Base):

    def test_out_of_range_instant_is_a_refusal(self):
        self.assertRefused("EVIDENCE_TIMESTAMP_INVALID", sr.evidence_identity, {"x": "0001-01-01T00:00:00+01:00"})

    def test_fatal_guard_fact_wins_over_an_out_of_range_instant(self):
        self.history(*before("secret-commit"))
        g = {**T.guard(), "railway_config_apply_used": True, "note": "0001-01-01T00:00:00+01:00"}
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(g))
        self.assertIsInstance(r, sr.Refused)
        self.assertTrue(self.stopped())

    def test_unexpected_error_in_guard_verification_halts(self):
        self.history(*before("secret-commit"))
        with patch.object(sr, "compliance_guard", side_effect=TypeError("x")), \
                patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(T.guard()))
        self.assertIn("GUARD_EVIDENCE_MALFORMED", str(r))
        self.assertTrue(self.stopped())

    def test_malformed_close_evidence_leaves_the_step_open(self):
        self.begin_open("owner-limits")
        ev = {**T.staged("owner-limits"), "x": "0001-01-01T00:00:00+01:00"}
        r = self.try_call("close", "owner-limits", "--result", "PASS", "--evidence", self.ev(ev))
        self.assertIn("EVIDENCE_TIMESTAMP_INVALID", str(r))
        self.assertEqual(self.status_of("owner-limits"), "UNKNOWN")
        self.assertFalse(self.stopped())
        with patch.object(sr, "staged_check", side_effect=KeyError("x")):
            r = self.try_call("close", "owner-limits", "--result", "PASS", "--evidence",
                              self.ev(T.staged("owner-limits")))
        self.assertIn("EVIDENCE_MALFORMED", str(r))
        self.assertEqual(self.status_of("owner-limits"), "UNKNOWN")

    def test_non_canonical_instants_refuse(self):
        for v in ("2026-12-21T02:00:00-08", "2026-12-21T10:00:00,0Z", "20261221T100000Z", "2026-12-21 10:00:00+00:00"):
            with self.subTest(v=v):
                self.assertRefused("EVIDENCE_TIMESTAMP_NOT_CANONICAL", sr.evidence_identity, {"t": v})
        self.assertTrue(sr.evidence_identity({"t": "2026-12-21T10:00:00Z", "d": "2026-12-21", "n": "20261221"}))


# =========================================================================== strict guard keys (mutagen r28/r30/r31)
class StrictGuardKeys(Refuses, r4.Base):

    def test_r28_extra_guard_key_refuses(self):
        self.assertRefused("GUARD_EVIDENCE_MALFORMED", sr.verify, "compliance_guard", {**T.guard(), "extra": 1},
                           self.run, self.frozen)

    def test_r30_row_missing_a_key_refuses(self):
        g = {**T.guard(), "compliance_deployments": [{"deployment_status": "CRASHED"}]}
        self.assertRefused("GUARD_EVIDENCE_MALFORMED", sr.verify, "compliance_guard", g, self.run, self.frozen)

    def test_r31_duplicate_name_refuses(self):
        g = T.guard()
        g = {**g, "compliance_variable_names": g["compliance_variable_names"] + g["compliance_variable_names"][:1]}
        self.assertRefused("GUARD_EVIDENCE_MALFORMED", sr.verify, "compliance_guard", g, self.run, self.frozen)


# =========================================================================== 2. registry crash-proof (rt-blackout)
class RegistryCrashProof(Refuses, r4.Base):

    def test_marker_write_leaves_no_torn_marker(self):
        self.begin_open("baseline")
        real = sr._tmp_with

        def full_disk(d, data):
            if Path(d).name == sr.REGISTRY_NAME:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(d, data)

        with patch.object(sr, "_tmp_with", full_disk):
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIn("EVIDENCE_CLAIM_FAILED_RUN_STOPPED", str(r))
        self.assertEqual([e for e in os.listdir(self.root / sr.REGISTRY_NAME)], [])  # no torn marker
        self.assertEqual(self.status_of("baseline"), "FAIL")  # the PASS is revoked
        self.assertTrue(self.stopped())

    def test_torn_marker_is_a_stop_condition_shown_by_status(self):
        self.begin_open("baseline")
        reg = self.root / sr.REGISTRY_NAME
        reg.mkdir(mode=0o700, exist_ok=True)
        (reg / ("a" * 64)).write_text("")  # e.g. written by an older runner that crashed
        st = sr.status(self.run)
        self.assertTrue(st["stopped"])
        self.assertTrue(st["registry"].startswith("BROKEN:"))
        r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIsInstance(r, sr.Refused)  # never a PASS on a broken registry
        self.assertIn("EVIDENCE_", str(r))
        self.assertNotEqual(self.status_of("baseline"), "PASS")

    def test_busy_registry_after_commit_halts(self):
        self.begin_open("baseline")
        real = sr.claim_evidence

        def busy(*a, **k):
            raise sr.Refused("EVIDENCE_REGISTRY_BUSY")

        with patch.object(sr, "claim_evidence", busy):
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIn("EVIDENCE_CLAIM_FAILED_RUN_STOPPED", str(r))
        self.assertEqual(self.status_of("baseline"), "FAIL")
        m = json.loads((self.run / "manifest.json").read_text())
        self.assertEqual(self.ks.get_stop(m["run_id"]), "STOP")
        self.assertTrue(real)

    def test_claimed_elsewhere_goes_through_halt(self):
        self.begin_open("baseline")
        with patch.object(sr, "claim_evidence", side_effect=sr.Refused("EVIDENCE_ALREADY_USED")):
            r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIn("EVIDENCE_ALREADY_USED_RUN_STOPPED", str(r))
        m = json.loads((self.run / "manifest.json").read_text())
        self.assertEqual(self.ks.get_stop(m["run_id"]), "STOP")
        self.assertTrue((self.run / "STOP").exists())

    def test_r09_two_markers_without_anchor_refuse(self):
        reg = self.root / sr.REGISTRY_NAME
        reg.mkdir(mode=0o700)
        h = sr.ZERO
        for n, e in enumerate(("1" * 64, "2" * 64), 1):
            (reg / e).write_text(json.dumps({"run_id": "r", "step": "baseline", "n": n, "prev": h}))
            h = sr.registry_link(h, e)
        self.assertRefused("EVIDENCE_REGISTRY_UNANCHORED", sr.registry_state, self.ks)


class WriterStopFlag(unittest.TestCase):
    """rt-inquisitor provision_operator:225: no new railway call after the stop signal."""

    def test_no_cli_call_after_a_stop_signal(self):
        import provision_operator as po
        calls = []
        cli = po.CLI.__new__(po.CLI)
        cli.env = {}
        po.STOPPING[0] = True
        try:
            with patch.object(po.subprocess, "run", lambda *a, **k: calls.append(a)), \
                    self.assertRaises(po.Interrupted):
                cli.call(["railway", "variable", "set"])
        finally:
            po.STOPPING[0] = False
        self.assertEqual(calls, [])


# =========================================================================== 3. observed STOP is durable (rt-revenant)
class ObservedStopIsDurable(r4.Base):

    def run_id(self):
        return json.loads((self.run / "manifest.json").read_text())["run_id"]

    def test_stop_file_seen_at_close_is_latched_and_fails_the_step(self):
        self.begin_open("owner-limits")
        (self.run / "STOP").write_text("{}")
        r = self.try_call("close", "owner-limits", "--result", "PASS", "--evidence", self.ev(T.staged("owner-limits")))
        self.assertIn("RUN_STOPPED", str(r))
        self.assertEqual(self.ks.get_stop(self.run_id()), "STOP")
        (self.run / "STOP").unlink()  # deleting the file afterwards changes nothing
        self.assertEqual(self.status_of("owner-limits"), "FAIL")
        self.assertTrue(self.stopped())

    def test_stop_file_seen_at_begin_fails_the_open_step(self):
        self.begin_open("owner-limits")
        (self.run / "STOP").write_text("{}")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.try_call("begin", "routing")
        self.assertEqual(self.ks.get_stop(self.run_id()), "STOP")
        self.assertEqual(self.status_of("owner-limits"), "FAIL")

    def test_stop_during_the_pass_record_revokes_the_pass(self):
        self.begin_open("owner-limits")
        with drop_stop_on(self.run, "PASS"):
            r = self.try_call("close", "owner-limits", "--result", "PASS", "--evidence",
                              self.ev(T.staged("owner-limits")))
        self.assertIn("RUN_STOPPED_DURING_RECORD", str(r))
        self.assertEqual(self.status_of("owner-limits"), "FAIL")
        self.assertEqual(sr.status(self.run)["chain"], "VALID")

    def test_r07_stop_file_after_the_anchor_goes_through_halt(self):
        self.history(*before("routing"))
        real = self.ks.set_head

        def drop(run_id, head):
            real(run_id, head)
            if head.endswith(":UNKNOWN"):
                (self.run / "STOP").write_text("{}")

        self.ks.set_head = drop
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "routing")
        self.assertIsInstance(r, sr.Refused)
        self.assertEqual(self.ks.get_stop(self.run_id()), "STOP")

    def test_r39_latch_and_file_both_failing_refuses_not_durable(self):
        self.begin_open("baseline")

        def refuse(*a):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        with patch.object(self.ks, "set_stop", refuse), patch.object(sr, "write_stop", lambda *a: False):
            r = self.try_call("close", "baseline", "--result", "FAIL")
        self.assertIn("STOP_NOT_DURABLE", str(r))
        self.assertTrue(os.path.lexists(sr.stop_marker_path(self.run)))


# =========================================================================== 4. baseline values
class BaselineValues(Refuses, unittest.TestCase):

    def setUp(self):
        self.b = T.baseline()

    def refuses(self, code, mutate):
        b = copy.deepcopy(self.b)
        mutate(b)
        self.assertRefused(code, fp.freeze, json.dumps(b))

    def test_staged_and_ephemeral(self):
        self.refuses("BASELINE_STAGED", lambda b: b["environment"].update(staged=True))
        self.refuses("BASELINE_STAGED", lambda b: b["services"][0].update(staged={"variables": {"A": {"value": "v"}}}))
        self.refuses("BASELINE_EPHEMERAL", lambda b: b["environment"]["environment"].update(isEphemeral=True))

    def test_value_slots_refuse_values(self):
        vid = next(iter(next(s for s in self.b["services"] if s["config"]["volumeMounts"])["config"]["volumeMounts"]))
        owner = next(i for i, s in enumerate(self.b["services"]) if s["config"]["volumeMounts"])
        self.refuses("BASELINE_VALUE:volumeMounts",
                     lambda b: b["services"][owner]["config"]["volumeMounts"][vid].update(secret="x"))
        self.refuses("BASELINE_VALUE:volumeMounts",
                     lambda b: b["services"][owner]["config"]["volumeMounts"][vid].update(mountPath="/tmp"))
        self.refuses("BASELINE_VARIABLE_NAME", lambda b: b["environment"].update(sharedVariableNames=["A=b"]))
        self.refuses("BASELINE_VALUE:limitations", lambda b: b.update(limitations=["DB_URL=postgres://x"]))
        self.refuses("BASELINE_VALUE:domains", lambda b: b["services"][0].update(domains={"serviceDomains": ["A=b"],
                                                                                            "customDomains": []}))
        self.refuses("BASELINE_VALUE:tcpProxies", lambda b: b["services"][0].update(tcpProxies=[{"value": "x"}]))

    def test_f07_deploy_value_types(self):
        self.refuses("BASELINE_", lambda b: b["services"][0]["config"].update(deploy={"restartPolicyType": {"a": 1}}))
        self.refuses("BASELINE_", lambda b: b["services"][0]["config"].update(deploy={"startCommand": ["a"]}))

    def test_captured_at_must_be_canonical(self):
        for v in ("2026-12-21T02:00:00-08", "20261221T100000Z", "2026-12-21T10:00:00,0Z"):
            with self.subTest(v=v):
                self.refuses("CAPTURED_AT_NOT_CANONICAL", lambda b: b.update(captured_at=v))

    def test_good_values_pass(self):
        b = copy.deepcopy(self.b)
        b["services"][0]["domains"] = {"serviceDomains": ["svc.up.railway.app"], "customDomains": ["api.example.com"]}
        b["services"][0]["tcpProxies"] = [{"domain": "x.proxy.rlwy.net", "proxyPort": 12345, "applicationPort": 5432}]
        b["limitations"] = ["auto-deploy setting is not observable"]
        self.assertTrue(fp.freeze(json.dumps(b)))


# =========================================================================== 5/6. commit form, schedule margin
class CommitAndSchedule(Refuses, r4.Base):

    def test_short_commit_refuses_in_repoint(self):
        ev = T.repoint(self.frozen)
        for r in ev["services"].values():
            r["branch_head_commit"] = r["deployment_commit"] = "569b029"
        self.assertRefused("REPOINT_COMMIT", sr.verify, "repoint", ev, self.run, self.frozen)

    def scenario(self, step, minutes):
        due = int(real_dt.datetime.now(U).timestamp()) + int(minutes * 60)
        self.history(*before(step), facts={"closed-configuration": {"first_due_utc_seconds": due}})
        with patch.object(sr, "open_blockers", lambda n: []):
            return self.try_call("begin", step)

    def test_schedule_activation_margin(self):
        self.assertIn("FIRST_DUE_TOO_SOON", str(self.scenario("schedule-activation", 30)))

    def test_schedule_close_margin(self):
        self.assertEqual(self.scenario("schedule-activation", 90), 0)
        later = real_dt.datetime.now(U) + real_dt.timedelta(minutes=45)
        due = sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "closed-configuration")["first_due_utc_seconds"]
        ev = {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "first_due_utc_seconds": due}
        self.assertRefused("FIRST_DUE_TOO_SOON", sr.verify, "schedule", ev, self.run, self.frozen, now=later)

    def test_r17_margin_is_sixty_minutes(self):
        self.assertIn("FIRST_DUE_TOO_SOON", str(self.scenario("control-activation", 59.5)))

    def test_r20_first_due_rechecked_after_the_confirmation(self):
        due_in = 90

        def slow(phrase):
            sr_margin.append(1)

        sr_margin = []
        with patch.object(sr, "confirm", slow):
            with patch.object(sr, "first_due_ahead", wraps=sr.first_due_ahead) as w:
                self.scenario("control-activation", due_in)
        self.assertEqual(w.call_count, 2)  # before and after the typed confirmation
        self.assertEqual(len(sr_margin), 1)


# =========================================================================== 7. founder quote
class FounderQuote(Refuses, unittest.TestCase):

    def check(self, source_text, quote):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "log.md"
            src.write_text(source_text)
            d = {"decisions": [{"id": "DY", "status": "RESOLVED", "blocks": ["admission"],
                                "founder_approval": [{"date": "2026-12-21T10:45-08:00", "quote": quote,
                                                      "source": str(src)}]}]}
            with patch.object(fp, "APPROVAL_SOURCES", (str(src),)):
                return fp.check_decisions(d)

    # Round 7: rewritten for the redesigned rule (only `Andre:` / `Andre (...):` at line start, whole quote).
    LOG = ('## 2026-12-21 10:45 PT - Andre (voice)\n'
           'Question asked (typed): "Do you confirm all of the decisions above?"\n'
           'Andre (voice, verbatim): "Yes, I confirm all of them as written."\n'
           'Reading: confirms all of them.\n'
           '## Coordinator notes\n'
           '- note (voice): "We recommend approving every decision."\n'
           'Andre: "Go ahead with the plan today."\n')

    def test_attributed_quotes_pass(self):
        self.assertTrue(self.check(self.LOG, "Yes, I confirm all of them as written."))
        self.assertTrue(self.check(self.LOG, "Go ahead with the plan today."))

    def test_one_character_quote_refuses(self):
        self.assertRefused("DECISIONS_FOUNDER_APPROVAL_MISSING", self.check, self.LOG, "Y")

    def test_assistant_text_refuses(self):
        self.assertRefused("DECISIONS_FOUNDER_QUOTE_NOT_IN_SOURCE", self.check, self.LOG,
                           "Do you confirm all of the decisions above?")
        self.assertRefused("DECISIONS_FOUNDER_QUOTE_NOT_IN_SOURCE", self.check, self.LOG, "confirms all of them.")

    def test_unattributed_line_refuses(self):
        self.assertRefused("DECISIONS_FOUNDER_QUOTE_NOT_IN_SOURCE", self.check, self.LOG,
                           "We recommend approving every decision.")

    def test_f11_unreadable_source_refuses(self):
        with tempfile.TemporaryDirectory() as t:
            d = {"decisions": [{"id": "DY", "status": "RESOLVED", "blocks": ["admission"],
                                "founder_approval": [{"date": "2026-12-21T10:45-08:00",
                                                      "quote": "Yes, I confirm all of them.", "source": t}]}]}
            with patch.object(fp, "APPROVAL_SOURCES", (t,)):
                self.assertRefused("DECISIONS_APPROVAL_SOURCE_UNREADABLE", fp.check_decisions, d)

    def test_f02_oversized_source_refuses(self):
        with patch.object(fp, "APPROVAL_SOURCE_LIMIT", len(self.LOG) - 1):
            self.assertRefused("DECISIONS_APPROVAL_SOURCE_UNREADABLE", self.check, self.LOG,
                               "Yes, I confirm all of them as written.")


# =========================================================================== 8. image source
class ImageSource(Refuses, unittest.TestCase):

    def test_every_copied_file_is_covered(self):
        files = sr.image_source_files()
        self.assertEqual(len(files), sr.IMAGE_SOURCE_COUNT)
        self.assertIn("deploy/gate5/compliance_commission.py", files)
        self.assertEqual(sum(f.startswith("services/compliance-py/src/") for f in files), 38)
        sr.image_source_check()

    def test_commission_script_is_the_image_bytes(self):
        r = subprocess.run(["git", "-C", str(sr.REPO_ROOT), "show", "f5fa44b6:deploy/gate5/compliance_commission.py"],
                           capture_output=True, check=True)
        self.assertEqual(r.stdout, (GATE5 / "compliance_commission.py").read_bytes())


# =========================================================================== mutagen #6: merge proof (r25/r26/r27)
def git_merge_fixture(root):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "HOME": str(root), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    repo = root / "g"
    repo.mkdir()

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env,
                              check=True).stdout.strip()

    def commit(f, text, msg):
        (repo / f).write_text(text)
        git("add", f)
        git("commit", "-qm", msg)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    base = commit("f", "base\n", "base")
    git("checkout", "-qb", "lane")
    reviewed = commit("f", "lane\n", "lane")
    git("checkout", "-q", "main")
    commit("g", "main work\n", "main work")
    git("merge", "-q", "--no-ff", "-m", "merge lane", "lane")
    merge = git("rev-parse", "HEAD")
    later = commit("h", "later\n", "later")
    # a side branch that merges the lane, then is merged into main (its merge is not on main's first-parent line)
    git("checkout", "-qb", "side", later)
    commit("s", "side\n", "side")
    git("merge", "-q", "--no-ff", "-m", "side merges lane", "lane")
    side_merge = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "merge side", "side")
    # an unrelated history (base only through the lane): its own main
    git("checkout", "-q", "--orphan", "other")
    git("rm", "-rqf", ".")
    commit("o", "orphan\n", "orphan root")
    git("merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "orphan merges lane", "lane")
    orphan_merge = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    return repo, base, reviewed, merge, later, side_merge, orphan_merge


class MergeProofMutagen(Refuses, unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        (self.repo, self.base, self.reviewed, self.merge, self.later, self.side_merge,
         self.orphan_merge) = git_merge_fixture(Path(self.tmp.name))
        for p in (patch.object(sr, "GIT_REPO", self.repo), patch.object(sr, "MERGE_BASE_COMMIT", self.base),
                  patch.object(sr, "MAIN_REF", "refs/heads/main")):
            p.start()
            self.addCleanup(p.stop)

    def test_true_merge_passes(self):
        self.assertTrue(sr.merge_commit_check(self.merge, self.reviewed))

    def test_r26_later_commit_is_not_the_merge(self):
        self.assertRefused("MERGE_COMMIT_NOT_THE_MERGE", sr.merge_commit_check, self.later, self.reviewed)

    def test_r27_side_branch_merge_is_not_on_main(self):
        self.assertRefused("MERGE_COMMIT_NOT_ON_MAIN", sr.merge_commit_check, self.side_merge, self.reviewed)

    def test_r25_first_parent_must_come_after_the_base(self):
        with patch.object(sr, "MAIN_REF", "refs/heads/other"):
            self.assertRefused("MERGE_COMMIT_NOT_AFTER_BASE", sr.merge_commit_check, self.orphan_merge, self.reviewed)


if __name__ == "__main__":
    unittest.main()
