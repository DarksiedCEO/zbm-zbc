"""R14-Q1 (prepared; needs Andre's approval of the main-test edit to test_sitting_runner.test_writer_step_argv_and_proof):
the one-time latch is taken only after the writer's read-only preflight reports READY, and secret-provision's
pre-evidence is the fresh inventory export the binding was built from. rt-splitsecond toctou-window:3396 (high),
rt-revenant stale-state-accepted:writer_binding.py:7, rt-nemesis/rt-inquisitor latch on honest mistakes."""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import writer_binding as wb  # noqa: E402
from runner2_support import independent_export, inventory_export  # noqa: E402
from table_pins import K  # noqa: E402


class LatchAfterPreflight(r13.RealWriterWalk):

    def test_a_name_appearing_before_the_writer_reads_costs_nothing(self):
        """rt-splitsecond's race: a variable name appears in production after the binding was built. The writer's
        preflight refuses it (a name not in the binding), BEFORE READY: nothing is recorded, the latch stays free, no
        write. Round 15: a fresh inventory with the new name is refused too (INVENTORY_NOT_CONVERGED), nothing begun."""
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("secret-provision")])
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        bpath = self.root / "binding.json"
        bpath.write_text(json.dumps(binding))
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        prod.data["coordinator"]["BACKUP_RESTIC_PASSWORD"] = "R" * 40  # the dashboard entry, after the binding

        def writer(args, timeout, on_ready=None):
            return r13.latched_writer(args, on_ready, prod)
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", writer):
            msg = r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                              self.ev(inventory_export(self.frozen, binding)))
        self.assertEqual(msg, "WRITER_PREFLIGHT_NOTHING_BEGUN:2")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())
        self.assertFalse((self.run / "writer-state.json").exists())
        self.assertEqual(prod.writes, [])
        # Round 15 (brief item 2): a retry with a fresh inventory that carries the new name is refused before
        # anything is begun: production is no longer the state the closed-configuration PASS proved.
        svc = r13.svc(inv, "coordinator")
        svc["variableNames"].append("BACKUP_RESTIC_PASSWORD")
        binding2 = wb.build(self.baseline, independent_export(self.frozen), inv)
        bpath.write_text(json.dumps(binding2))
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", writer):
            self.assertEqual(r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath),
                                         "--evidence", self.ev(inventory_export(self.frozen, binding2))),
                             "INVENTORY_NOT_CONVERGED:coordinator:names-extra:\"BACKUP_RESTIC_PASSWORD\":NOT_OUR_WORDS")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())
        self.assertEqual(prod.writes, [])

    def begin_with(self, writer):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("secret-provision")])
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        bpath = self.root / "binding.json"
        bpath.write_text(json.dumps(binding))
        self.binding_obj = binding
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", writer):
            return r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                               self.ev(inventory_export(self.frozen, binding)))

    def test_a_writer_that_writes_state_without_ready_stops_the_run(self):
        def rogue(args, timeout, on_ready=None):
            (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD",
                                                                     "completed_names": ["ledger.LEDGER_CALLERS"],
                                                                     "attempted_name": None}))
            return type("R", (), {"returncode": 0})()
        self.assertEqual(self.begin_with(rogue), "WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED")
        self.assertTrue(sr.open_run(self.run, self.plan)[0].stopped or (self.run / "STOP").exists()
                        or sr.stop_sighted(self.run, "test") is not None)
        self.assertTrue(self.latch_free())

    def test_a_stop_landing_with_the_record_gives_no_go(self):
        def writer(args, timeout, on_ready=None):
            real = sr.Run.append

            def append(run, *a, **k):
                out = real(run, *a, **k)
                (self.run / "STOP").write_text("{}")
                return out
            with patch.object(sr.Run, "append", append):
                on_ready(3)
            return type("R", (), {"returncode": 0})()
        msg = self.begin_with(writer)
        self.assertTrue(msg.startswith("STEP_FAILED_STOPPED:secret-provision"), msg)
        self.assertEqual(self.status_of("secret-provision"), "FAIL")
        self.assertIn("RUN_STOPPED", msg)
        self.assertFalse(self.latch_free())  # round 18: taken before the record, never released: no other run starts it

    def test_planned_writes_are_recorded_and_bounded(self):
        def writer(args, timeout, on_ready=None):
            on_ready(sr.provision_operator.call_budget()["max_writes"] + 1)
            return type("R", (), {"returncode": 0})()
        self.assertEqual(self.begin_with(writer), "WRITER_READY_INVALID")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())

    def test_the_binding_must_be_the_inventory(self):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("secret-provision")])
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        bpath = self.root / "binding.json"
        bpath.write_text(json.dumps(binding))
        other = inventory_export(self.frozen, binding)
        r13.svc(other, "legal")["variableNames"].append("NEW_NAME")
        with patch.object(sr, "open_blockers", lambda n: []):  # round 15: production drifted from the converged state
            self.assertEqual(r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                                         self.ev(other)), "INVENTORY_NOT_CONVERGED:legal:names-extra:\"NEW_NAME\":NOT_OUR_WORDS")
        extra = json.loads(json.dumps(binding))
        extra["services"]["legal"]["names"] = sorted(extra["services"]["legal"]["names"] + ["NEW_NAME"])
        bpath.write_text(json.dumps(extra))
        with patch.object(sr, "open_blockers", lambda n: []):  # the binding is not the (converged) inventory
            self.assertEqual(r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                                         self.ev(inventory_export(self.frozen))), "BINDING_NOT_INVENTORY:legal")
        bpath.write_text(json.dumps(binding))
        import datetime as dt
        hour_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        stale = inventory_export(self.frozen, binding, captured=hour_ago)
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                                         self.ev(stale)), "INVENTORY_NOT_FRESH")

    def test_no_go_means_no_write_and_no_state(self):
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        ready_r, ready_w = os.pipe()
        go_r, go_w = os.pipe()
        os.close(go_w)  # the runner refused: EOF instead of GO
        state = self.root / "w-state.json"
        with self.assertRaises(sr.provision_operator.Refused):
            sr.provision_operator.execute_latched(binding, str(state), prod.read, prod.write, prod.prompt,
                                                  prod.generate, ready_fd=ready_w, go_fd=go_r)
        self.assertTrue(os.read(ready_r, 32).startswith(b"READY "))
        self.assertFalse(state.exists())
        self.assertEqual(prod.writes, [])



class FinalReread(r13.T.Base):
    """R14-Q2: each write re-reads only its own service, so a change to a service the writer never writes is caught by
    the final full re-read, and the run ends UNKNOWN, never COMPLETE_HOLD."""

    def setUp(self):
        super().setUp()
        import freeze_plan as fp
        from runner2_support import captured_at, live_shape_export, reviewed_head
        self.baseline, _ = live_shape_export("sitting", captured=captured_at(40))
        self.frozen = fp.freeze(json.dumps(self.baseline), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    inventory = r13.RealWriterWalk.inventory
    inventory_drop = ()

    def test_a_change_on_an_unwritten_service_is_caught_at_the_end(self):
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        probe = r13.FakeProduction(inv, binding, r13.TYPED)
        sr.provision_operator.execute(binding, str(self.root / "probe-state"), probe.read, probe.write, probe.prompt,
                                      probe.generate)
        unwritten = sorted(set(binding["services"]) - {w[0] for w in probe.writes})
        self.assertTrue(unwritten)
        target = unwritten[0]
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        real_write = prod.write

        def write(sv, n, v):
            real_write(sv, n, v)
            prod.data[target]["DRIFTED_AFTER_FIRST_WRITE"] = "x"  # a name the binding does not list, on an unwritten service
        prod.write = write
        state = self.root / "w-state.json"
        with self.assertRaises(sr.provision_operator.Refused):
            sr.provision_operator.execute(binding, str(state), prod.read, prod.write, prod.prompt, prod.generate)
        self.assertEqual(json.loads(state.read_text())["status"], "UNKNOWN")
        self.assertEqual(len(prod.writes), len(probe.writes))  # every write happened; only the final re-read saw it


for _c in (LatchAfterPreflight,):  # inherited helpers only: the tests of round 13 run in its own module
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
