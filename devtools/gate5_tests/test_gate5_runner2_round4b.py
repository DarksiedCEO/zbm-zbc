"""Gate 5 sitting runner, round 4b (eng-gate5-runner2, Dec 21 2026): Andre's R4 answers (2026-12-21 06:55 PT).

R4-Q1: the writer's AUTHORIZED_TARGET must be the run's target (brief B4, rt-usurper :1436) and the binding is
validated before begin (rt-gremlin :1409, rt-labyrinth :1409). R4-Q2: STOP_NOT_ANCHORED locks every command but
status until the dedicated `stop` command anchors the STOP. R4-Q4: each attestation step requires its exact named
check list. Every test is written to run unchanged on fb160c79 (the round-4 head before these answers), where it
fails: the input is accepted there and refused here. Offline and synthetic only.
"""

import contextlib
import copy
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
from table_pins import K  # noqa: E402

AUTH = {"project_id": "36763540-f7ab-45fb-a4e0-0947ce5a4baa", "environment_id": "54e4a004-ab96-441d-9264-ac63d92a5d79",
        "project_name": "zbm-zbc", "environment_name": "production"}  # provision_operator.AUTHORIZED_TARGET


def roles():
    return sorted({s for s, n in K.credential_plan.REQUIRED | set(K.credential_plan.URLS)})


def binding(baseline, new_ids=None):
    """Round 15: runner2_support.binding_for (the converged names of the run frozen from `baseline`, which the
    inventory export must equal; precheck names otherwise), with the writer's AUTHORIZED_TARGET."""
    from runner2_support import binding_for
    return {**binding_for(baseline, new_ids), **AUTH}


def named(step):
    sep = ", " if step == "admission" else "; "
    return {"result": "PASS", "checked": [c for a in K.sitting_runner.BY_NAME[step]["actions"] for c in a.split(sep)]}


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
                              self.ev(__import__("runner2_support").inventory_export(self.frozen)), plan=plan)
        return r, launches

    def assert_nothing_begun(self, r, launches, code):
        self.assertIsInstance(r, sr.Refused)
        self.assertIn(code, str(r))
        self.assertEqual(launches, [])
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertFalse(self.stopped())

    def test_run_target_not_the_writers_refuses_before_begin(self):
        other = synthetic_baseline()  # random project/environment ids
        for s in other["services"]:  # round 15: production as the plan expects it (client-portal EMPTY, D01)
            if s["service"]["name"] == "client-portal":
                s["config"]["source"], s["variableNames"] = None, []
        self.baseline = other
        self.frozen = fp.freeze(json.dumps(other), "ab" * 20)  # R8-Q1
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
        # Round 12 (path A): new-resources ADOPTS; the recorded ids are the plan's (the baseline's) ids.
        from runner2_support import plan_export
        self.history(*before("new-resources"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "new-resources")
        self.assertEqual(self.close("new-resources", plan_export(self.frozen)), 0)
        t = self.frozen["target"]
        facts = dict(sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "new-resources"))
        self.assertEqual(set(facts.pop("ids")), {"deployment"})  # round 19
        self.assertEqual(facts, {"services": {n: t["services"][n] for n in K.freeze_plan.NEW},
                          "volumes": {n: t["volumes"][n] for n in K.freeze_plan.NEW_VOLUMES}})
        self.history("closed-configuration")
        other = copy.deepcopy(self.baseline)  # a binding whose new roles carry fresh ids, not the recorded ones
        for s in other["services"]:
            if s["service"]["name"] in fp.NEW:
                s["service"]["id"] = str(uuid.uuid4())
        r, launches = self.begin_writer(binding(other), history=False)
        # Round 12: the plan target now pins the adopted roles too, so the target check refuses first (the recorded
        # ids are the same ids: BINDING_NOT_NEW_RESOURCES is a second guard on the same fact).
        self.assert_nothing_begun(r, launches, "BINDING_NOT_RUN_TARGET")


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
        self.assertEqual(rc, 0)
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
        self.assertEqual(rc, 0, err)
        self.assertIn("STOPPED", out)
        rc, out, _ = self.cli(*self.args("status"))
        st = json.loads(out)
        self.assertEqual((rc, st["chain"], st["stopped"], st["steps"][0]["status"]), (2, "VALID", True, "FAIL"))


class NamedAttestations(r4.Base):
    """R4-Q4 (Andre, 2026-12-21), rt-counterfeit vacuous-success-condition:1181 — an attestation step closes PASS on
    any non-empty list of checks (backup-proof on ["nothing"])."""

    def test_each_attestation_step_needs_its_exact_checks(self):
        from runner2_support import chain_pass
        chain_pass(self.run, self.plan)  # round 11b: a bound run, whose id the admission attestation names
        run_id = sr.load_manifest(self.run)[0]["run_id"]
        for step in ("backup-proof", "schedule-removal", "portal", "admission"):
            good = named(step)
            if step == "admission":
                good["admission_run_id"] = run_id  # round 11b (B): the admission run's own id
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


class ProvisionOperatorSurvivors(unittest.TestCase):
    """Lane M harness partial run (round 4, 35 of 100) on provision_operator.py: killing tests for the 16 survivors
    (each verified by applying its mutation). These pin existing behaviour; they pass on fb160c79 too."""

    def setUp(self):
        import provision_operator as po
        from test_provision_operator import Fake
        self.po, self.f = po, Fake()
        self.tmp = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))

    def test_handler_ignores_further_signals(self):
        import signal
        saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
        try:
            with self.assertRaises(self.po.Interrupted):
                self.po._on_signal(signal.SIGTERM, None)
            self.assertTrue(all(signal.getsignal(s) == signal.SIG_IGN for s in saved))
        finally:
            for s, h in saved.items():
                signal.signal(s, h)
            self.po.STOPPING[0] = False  # round 20: the flag the handler set

    def test_decode_size_bound_is_exact(self):
        ok = '{"a": "' + "x" * (2_000_000 - 9) + '"}'
        self.assertEqual(len(ok), 2_000_000)
        self.assertTrue(self.po.decode(ok))
        with self.assertRaises(self.po.Refused):
            self.po.decode(ok + " ")

    def test_validate_refusals(self):
        import copy
        b = self.f.binding
        self.po.validate(b)
        cases = [{**b, "extra": 1}]
        c = copy.deepcopy(b); c["services"].pop(sorted(c["services"])[0]); cases.append(c)
        c = copy.deepcopy(b); c["services"][sorted(c["services"])[0]]["names"] = ["lower"]; cases.append(c)
        for c in cases:
            with self.subTest(), self.assertRaises(self.po.Refused):
                self.po.validate(c)

    def test_checked_read_bounds_and_key_grammar(self):
        b, svc = self.f.binding, sorted(self.f.binding["services"])[0]
        base = self.f.read(svc)
        full = dict(base)
        i = 0
        while len(full) < 2048:
            full["PAD_%d" % i] = "v"
            i += 1
        self.assertEqual(len(self.po.checked_read(b, svc, lambda s: full)), 2048)
        with self.assertRaises(self.po.Refused):
            self.po.checked_read(b, svc, lambda s: {**full, "PAD_X": "v"})
        with self.assertRaises(self.po.Refused):
            self.po.checked_read(b, svc, lambda s: {**base, "lower": "v"})

    def test_checkpoint_mode_and_short_writes(self):
        state = self.tmp / "writer-state.json"
        real = os.write
        with patch.object(self.po.os, "write", lambda fd, data: real(fd, bytes(data[:1]))):
            self.po.checkpoint(state, {"status": "PREFLIGHT", "completed_names": [], "attempted_name": None})
        self.assertEqual(json.loads(state.read_text())["status"], "PREFLIGHT")
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)

    def test_checkpoint_failures_leave_no_temp_file_and_raise(self):
        state = self.tmp / "writer-state.json"
        st = {"status": "PREFLIGHT", "completed_names": [], "attempted_name": None}
        for target in ("write", "replace"):
            with self.subTest(target), patch.object(self.po.os, target, side_effect=OSError(28, "full")):
                with self.assertRaises(OSError):
                    self.po.checkpoint(state, st)
            self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith(".tmp-")], [])


class ProvisionOperatorSurvivorsChunks(unittest.TestCase):
    """Lane M chunks (round 4b, seeds 11+) on provision_operator.py: killing tests for further survivors."""

    def setUp(self):
        import provision_operator as po
        from test_provision_operator import Fake
        self.po, self.f = po, Fake()
        self.tmp = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))

    def fds(self):
        return len(os.listdir("/proc/self/fd"))

    def test_decode_refuses_duplicate_keys(self):
        with self.assertRaises(self.po.Refused):
            self.po.decode('{"a": 1, "a": 2}')

    def test_checked_read_value_length_bound(self):
        b, svc = self.f.binding, sorted(self.f.binding["services"])[0]
        base = self.f.read(svc)
        self.assertTrue(self.po.checked_read(b, svc, lambda s: {**base, "BIG": "v" * 65536}))
        with self.assertRaises(self.po.Refused):
            self.po.checked_read(b, svc, lambda s: {**base, "BIG": "v" * 65537})

    def test_checkpoint_refuses_a_write_that_makes_no_progress_and_closes_its_fd(self):
        before = self.fds()
        with patch.object(self.po.os, "write", lambda fd, data: 0), self.assertRaises(self.po.Refused):
            self.po.checkpoint(self.tmp / "state.json", {"status": "PREFLIGHT"})
        self.assertEqual(self.fds(), before)

    def test_read_binding_bound_is_exact_and_closes_its_fd(self):
        f = self.tmp / "b.json"
        f.write_text("x" * 2_000_000)
        before = self.fds()
        self.assertEqual(len(self.po.read_binding(str(f))), 2_000_000)
        self.assertEqual(self.fds(), before)
        f.write_text("x" * 2_000_001)
        with self.assertRaises(self.po.Refused):
            self.po.read_binding(str(f))
        self.assertEqual(self.fds(), before)

    def test_openssl_output_is_checked(self):
        import subprocess
        for out in ("nothex\n", "ab" * 31 + "\n"):
            with self.subTest(out=out), patch.object(self.po.subprocess, "run",
                                                     lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")):
                with self.assertRaises(self.po.Refused):
                    self.po.openssl()

    def test_cli_call_timeout_and_pid_pipe_never_blocks(self):
        import subprocess
        seen = {}

        def fake(args, **kw):
            seen.update(kw)
            raise subprocess.TimeoutExpired(args, kw["timeout"])  # the child never reported its pid

        cli = self.po.CLI(self.f.binding)
        if hasattr(self.po, "STOPPING"):
            self.po.STOPPING[0] = False  # round 6b: an earlier test's direct _on_signal call must not leak here
        with patch.object(self.po.subprocess, "run", fake), self.assertRaises(self.po.Refused):
            cli.call(["railway", "--version"])
        self.assertEqual(seen["timeout"], 90)

    def test_main_prints_the_result_and_disables_core_dumps(self):
        import io
        import resource

        class CLI:
            def __init__(self, binding):
                pass

            def version(self):
                pass

            read = write = None

        out = io.StringIO()
        self.addCleanup(os.umask, os.umask(0o077))  # round 19b: the writer's main sets 0o077 for its process, here the tests'
        limits = []  # round 20: a hard limit cannot be raised again, so this process does not lower its own
        with patch.object(self.po, "read_binding", lambda p: "{}"), patch.object(self.po, "decode", lambda r: {}), \
                patch.object(self.po, "CLI", CLI), \
                patch.object(self.po, "execute_latched", lambda *a, **k: {"status": "COMPLETE_HOLD", "written_names": ()}), \
                contextlib.redirect_stdout(out), patch.object(self.po.resource, "setrlimit", lambda *a: limits.append(a)):
            rc = self.po.main([*__import__("runner2_support").writer_pipes(self), "--apply", "--binding", "b", "--binding-sha256",
                               __import__("hashlib").sha256(b"{}").hexdigest(),  # round 7
                               "--state", "s", "--confirm-exclusive-sitting",
                               "--confirm-production-branch-pinned", "--confirm-manual-sealing",
                               "--confirm-presence-manifest-current"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "COMPLETE_HOLD")
        self.assertEqual(limits, [(resource.RLIMIT_CORE, (0, 0))])


class ProvisionOperatorValidateMore(unittest.TestCase):
    """Lane M chunks (seeds 21-25) survivors in validate()/execute(): duplicate names, duplicate ids, and execute's
    own validate call."""

    def setUp(self):
        import provision_operator as po
        from test_provision_operator import Fake
        self.po, self.f = po, Fake()

    def test_duplicates_refuse(self):
        import copy
        a, b = sorted(self.f.binding["services"])[:2]
        c = copy.deepcopy(self.f.binding)
        c["services"][a]["names"] = ["SAME", "SAME"]
        d = copy.deepcopy(self.f.binding)
        d["services"][b]["id"] = d["services"][a]["id"]
        for case in (c, d):
            with self.subTest(), self.assertRaises(self.po.Refused):
                self.po.validate(case)

    def test_execute_validates_before_touching_anything(self):
        with __import__("tempfile").TemporaryDirectory() as t:
            state = Path(t) / "state"
            with self.assertRaises(self.po.Refused):
                self.po.execute({}, state, self.f.read, self.f.write, self.f.prompt, self.f.generate)
            self.assertFalse(state.exists())
        self.assertEqual(self.f.writes, [])


class LaneMRound4bRunner(r4.Base):
    """Lane M re-check of the round-4b runner code (seed 31, 40 of 69 mutants in the new lines): killing tests."""

    def stop(self):
        with contextlib.redirect_stdout(self.out):
            return sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])

    def test_a_stop_of_a_run_that_is_not_stopped(self):
        """Round 22: a person can stop any run (it answered NOTHING_TO_ANCHOR); not confirmed, it writes nothing."""
        self.history("baseline")
        n = len(self.records())
        with patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")):
            self.assertRefused("NOT_APPROVED", self.stop)
        self.assertEqual((len(self.records()), sr.status(self.run)["stopped"]), (n, False))
        self.assertEqual(self.stop(), 0)
        self.assertEqual((len(self.records()), sr.status(self.run)["stopped"]), (n + 1, True))

    def test_stop_on_a_chained_stop_writes_nothing(self):
        self.call("begin", "baseline")
        self.close("baseline", result="FAIL")
        self.assertTrue((self.run / "STOP").exists())
        n = len(self.records())
        self.assertEqual(self.stop(), 0)  # round 23 (N4): it refused NOTHING_TO_ANCHOR
        self.assertEqual(len(self.records()), n)

    def test_signal_held_at_the_stop_confirmation_cannot_undo_it(self):
        self.call("begin", "baseline")
        (self.run / "STOP").write_text("{}")  # a plain STOP with no chained record
        n = len(self.records())

        def confirm(phrase):
            sr._HELD.append(15)

        with patch.object(sr, "confirm", confirm):
            self.assertEqual(self.stop(), 0)  # round 18: a typed and accepted stop is finished
        self.assertEqual(len(self.records()), n + 2)  # STOP, FAIL of the open step

    def test_writer_target_needs_project_and_environment(self):
        run = self.history(*before("secret-provision"))
        for key in ("project_id", "environment_id"):
            with self.subTest(key), patch.dict(sr.provision_operator.AUTHORIZED_TARGET, {key: str(uuid.uuid4())}):
                self.assertRefused("WRITER_TARGET_NOT_RUN_TARGET", sr.writer_target_check, run, self.root / "none")

    def test_binding_size_bound_is_exact(self):
        run = self.history(*before("secret-provision"))
        raw = json.dumps(binding(self.baseline))
        f = self.root / "binding-big.json"
        f.write_text(raw + " " * (2_000_000 - len(raw)))
        sr.writer_target_check(run, f)
        f.write_text(raw + " " * (2_000_001 - len(raw)))
        self.assertRefused("BINDING_TOO_LARGE", sr.writer_target_check, run, f)

    def test_run_is_required_on_the_command_line(self):
        with contextlib.redirect_stderr(__import__("io").StringIO()), self.assertRaises(SystemExit):
            sr.main(["status"])


class ChecklistRound4b(unittest.TestCase):
    """R4-Q2, Q3, Q5, Q6: the checklist says what Andre approved."""

    def test_doc(self):
        doc = (TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text()
        for must in ("python3 -I -B -P deploy/gate5/sitting_runner.py stop", "Dry run on the sitting Mac",
                     "exit status 44", "LA midnight", "(a)", "(e)", "named checks"):
            self.assertIn(must, doc)


if __name__ == "__main__":
    unittest.main()
