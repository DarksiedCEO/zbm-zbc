"""Gate 5 sitting runner, round 4b (eng-gate5-runner2, Dec 21 2026): Andre's R4 answers (2026-12-21 06:55 PT).

R4-Q1: the writer's AUTHORIZED_TARGET must be the run's target (brief B4, rt-usurper :1436) and the binding is
validated before begin (rt-gremlin :1409, rt-labyrinth :1409). R4-Q2: STOP_NOT_ANCHORED locks every command but
status until the dedicated `stop` command anchors the STOP. R4-Q4: each attestation step requires its exact named
check list. Every test is written to run unchanged on fb160c79 (the round-4 head before these answers), where it
fails: the input is accepted there and refused here. Offline and synthetic only.
"""

import contextlib
import json
import os
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_sitting_runner import synthetic_baseline  # noqa: E402

AUTH = {"project_id": "36763540-f7ab-45fb-a4e0-0947ce5a4baa", "environment_id": "54e4a004-ab96-441d-9264-ac63d92a5d79",
        "project_name": "zbm-zbc", "environment_name": "production"}  # provision_operator.AUTHORIZED_TARGET


def roles():
    return sorted({s for s, n in sr.credential_plan.REQUIRED | set(sr.credential_plan.URLS)})


def binding(baseline, new_ids=None):
    ids = {s["service"]["name"]: s["service"]["id"] for s in baseline["services"]}
    ids.update((new_ids or {}).get("services", {}))
    return {**AUTH, "services": {r: {"id": ids.get(r) or str(uuid.uuid4()), "complete_names": True, "names": []}
                                 for r in roles()}}


def named(step):
    sep = ", " if step == "admission" else "; "
    return {"result": "PASS", "checked": [c for a in sr.BY_NAME[step]["actions"] for c in a.split(sep)]}


class WriterBeginChecks(r4.Base):
    """R4-Q1 / brief B4 (rt-usurper confused-deputy:1436), rt-gremlin validation-inconsistent:1409, rt-labyrinth
    substitution-accepted:1409: a writer step begins (UNKNOWN, writer launched, then FAIL + STOP ends the run) with a
    run target the writer does not serve, a malformed binding, or a binding naming other services."""

    def begin_writer(self, b, plan=None, history=True):
        launches = []
        if history:
            self.history(*before("secret-provision"))
        f = self.root / ("binding-%s.json" % uuid.uuid4().hex[:6])
        f.write_text(json.dumps(b))

        def fake(args, timeout):
            launches.append(args)
            return type("R", (), {"returncode": 2})()

        with patch.object(sr, "open_blockers", lambda n: []), self.writer_patch(fake):
            r = self.try_call("begin", "secret-provision", "--binding", str(f), "--evidence",
                              self.ev({"environment_staged_changes": 0}), plan=plan)
        return r, launches

    def assert_nothing_begun(self, r, launches, code):
        self.assertIsInstance(r, sr.Refused)
        self.assertIn(code, str(r))
        self.assertEqual(launches, [])
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertFalse(self.stopped())

    def test_run_target_not_the_writers_refuses_before_begin(self):
        other = synthetic_baseline()  # random project/environment ids
        self.baseline = other
        self.frozen = fp.freeze(json.dumps(other))
        self.plan.write_text(json.dumps(self.frozen))
        r, launches = self.begin_writer(binding(other))
        self.assert_nothing_begun(r, launches, "WRITER_TARGET_NOT_RUN_TARGET")

    def test_malformed_binding_refuses_before_begin(self):
        r, launches = self.begin_writer({})
        self.assert_nothing_begun(r, launches, "BINDING_INVALID")

    def test_binding_naming_another_service_refuses_before_begin(self):
        b = binding(self.baseline)
        b["services"]["ledger"]["id"] = str(uuid.uuid4())
        r, launches = self.begin_writer(b)
        self.assert_nothing_begun(r, launches, "BINDING_NOT_RUN_TARGET")

    def test_binding_new_ids_must_be_the_recorded_ones(self):
        new_ids = {"services": {n: str(uuid.uuid4()) for n in ("compliance", "coordinator", "observer",
                                                               "backup-trigger", "client-portal")},
                   "volumes": {n: str(uuid.uuid4()) for n in ("compliance", "coordinator", "observer")}}
        self.history(*before("new-resources"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "new-resources")
        self.assertEqual(self.close("new-resources", new_ids), 0)
        self.assertEqual(sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "new-resources"), new_ids)
        self.history("closed-configuration")
        r, launches = self.begin_writer(binding(self.baseline), history=False)  # new roles: fresh ids, not the recorded ones
        self.assert_nothing_begun(r, launches, "BINDING_NOT_NEW_RESOURCES")


class StopNotAnchoredLock(r4.Base):
    """R4-Q2 (Andre, 2026-12-21): after STOP_NOT_ANCHORED every command but status refuses until `stop` anchors the
    STOP; status reports it. (rt-nemesis :798 / rt-revenant :798 residual.)"""

    def test_lock_and_stop_command(self):
        self.begin_open("merge")
        self.ks.faults = ["fail"] * 10
        self.assertIn("STOP_NOT_ANCHORED", str(self.try_call("close", "merge", "--result", "FAIL")))
        self.ks.faults = []
        st = sr.status(self.run)
        self.assertIn("STOP_NOT_ANCHORED", st["chain"])
        for argv in (("close", "merge", "--result", "FAIL"), ("begin", "new-resources")):
            with self.subTest(argv=argv), patch.object(sr, "open_blockers", lambda n: []):
                self.assertIn("STOP_NOT_ANCHORED", str(self.try_call(*argv)))
        with contextlib.redirect_stdout(self.out):
            rc = sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
        self.assertEqual(rc, 2)
        st = sr.status(self.run)
        self.assertEqual(st["chain"], "VALID")
        self.assertTrue(st["stopped"])
        self.assertEqual(self.status_of("merge"), "FAIL")
        (self.run / "STOP").unlink()  # the STOP is now anchored: removing files cannot resume the run
        for p in self.records()[-2:]:
            p.unlink()
        self.assertNotEqual(sr.status(self.run)["chain"], "VALID")


class StopCommandEndToEnd(r4.CliEndToEnd):
    """R4-Q2 end to end through the runner's own __main__ (python3 -I -B -P, pty confirmations)."""

    test_init_begin_close_status = test_sigterm_at_the_head_anchor_fails_and_stops = None
    test_wiped_directory_refuses_in_the_cli = test_reordered_evidence_replay_refused_in_the_cli = None

    def test_stop_not_anchored_then_stop(self):
        self.assertEqual(self.cli(*self.args("begin", "baseline"))[0], 0)
        rc, _, err = self.cli(*self.args("close", "baseline", "--result", "FAIL"), fault="fail-stop-anchors")
        self.assertEqual(rc, 2)
        self.assertIn("STOP_NOT_ANCHORED", err)
        rc, out, _ = self.cli(*self.args("status"))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_NOT_ANCHORED", json.loads(out)["chain"])
        rc, _, err = self.cli(*self.args("close", "baseline", "--result", "FAIL"))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_NOT_ANCHORED", err)
        rc, out, err = self.cli(*self.args("stop"))
        self.assertEqual(rc, 2, err)
        self.assertIn("STOPPED", out)
        rc, out, _ = self.cli(*self.args("status"))
        st = json.loads(out)
        self.assertEqual((rc, st["chain"], st["stopped"], st["steps"][0]["status"]), (2, "VALID", True, "FAIL"))


class NamedAttestations(r4.Base):
    """R4-Q4 (Andre, 2026-12-21), rt-counterfeit vacuous-success-condition:1181 — an attestation step closes PASS on
    any non-empty list of checks (backup-proof on ["nothing"])."""

    def test_each_attestation_step_needs_its_exact_checks(self):
        for step in ("backup-proof", "schedule-removal", "portal", "admission"):
            good = named(step)
            for bad in ({"result": "PASS", "checked": ["nothing"]},
                        {**good, "checked": good["checked"][:-1]},
                        {**good, "checked": good["checked"] + ["extra check"]}):
                with self.subTest(step=step, n=len(bad["checked"])), self.assertRaises(sr.Refused):
                    sr.verify("attest", bad, self.run, self.frozen, step=step)
            self.assertTrue(sr.verify("attest", {**good, "checked": good["checked"][::-1]}, self.run, self.frozen,
                                      step=step))

    def test_backup_proof_close_refuses_a_vacuous_attestation(self):
        self.begin_open("backup-proof")
        self.assertNotEqual(self.try_call("close", "backup-proof", "--result", "PASS", "--evidence",
                                          self.ev({"result": "PASS", "checked": ["nothing"]})), 0)
        self.assertEqual(self.status_of("backup-proof"), "UNKNOWN")
        self.assertEqual(self.close("backup-proof", named("backup-proof")), 0)


class ChecklistRound4b(unittest.TestCase):
    """R4-Q2, Q3, Q5, Q6: the checklist says what Andre approved."""

    def test_doc(self):
        doc = (TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text()
        for must in ("python3 -I -B -P deploy/gate5/sitting_runner.py stop", "Dry run on the sitting Mac",
                     "exit status 44", "LA midnight", "(a)", "(e)", "named checks"):
            self.assertIn(must, doc)


if __name__ == "__main__":
    unittest.main()
