"""Round 18b (brief gate5-runner2-round18b.md, B1): the runner never writes a record it cannot read back, and a stop is
always recorded against a step of this kind of run. Synthetic data only."""
import ast
import contextlib
import io
import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
NAMES = [s["name"] for s in K.sitting_runner.STEPS] + ["nonsense", "stop", "init", ""]
HEX = "ab" * 32
MOMENTS = ("before", "after the lock", "after the load", "at the prompt", "mistyped", "ctrl-c")
PROMPT = MOMENTS[3:]


class Runs(r11.Admission, r18.Base):
    """Both kinds of run, idle or with an open step; self.d is the run under test, self.p its plan."""

    def sitting(self, *history, begun=None):
        self.new_run(*history, begun=begun)
        self.d, self.p = self.run, self.plan

    def admission(self, *history, begun=None):
        if not hasattr(self, "sitting1"):
            self.new_run()
            ids = self.complete_sitting1()
            self.sitting1 = self.run
            self.adm_plan, _ = self.admission_plan(ids)
        self.d, self.p = self.adm_dir(), self.adm_plan
        self.init_adm(self.p, self.d, self.sitting1)
        if history:
            rs.chain_pass(self.d, self.p, *history)
        if begun:
            rs.chain_begin(self.d, self.p, begun)

    def act(self, *argv):
        if argv[0] == "stop":  # the helper adds the paths to the other commands only
            argv = ("stop", "--run", str(self.d), "--plan", str(self.p))
        with contextlib.redirect_stdout(io.StringIO()):
            return refused(self.call, *argv, run=self.d, plan=self.p)

    def shown(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sr.main(["status", "--run", str(self.d)])
        return json.loads(out.getvalue())

    def records(self):
        return [(r["step"], r["status"]) for r in
                (json.loads(f.read_text()) for f in sorted(self.d.glob("rec-*.json")))]

    def run_with_stop(self, argv, moment):
        """The command with a STOP file that appears at `moment` (None: never). Returns (it appeared, a prompt was shown)."""
        seen = {"stop": False, "asked": False}

        def land():
            seen["stop"] = True
            (self.d / "STOP").touch()

        def after(real, when):
            def go(*a, **k):
                got = real(*a, **k)
                if moment == when:
                    land()
                return got
            return go

        def confirm(phrase):
            seen["asked"] = True
            if moment in PROMPT:
                land()
            if moment == "mistyped":
                raise sr.Refused("NOT_APPROVED")
            if moment == "ctrl-c":
                raise sr.Interrupted(2)
        if moment == "before":
            land()
        with patch.object(sr, "confirm", confirm), patch.object(sr, "open_run", after(sr.open_run, "after the load")), \
                patch.object(sr, "create_manifest", after(sr.create_manifest, "after the load")), \
                patch.object(sr.RunLock, "__enter__", after(sr.RunLock.__enter__, "after the lock")):
            self.act(*argv)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.d / "STOP")
        return seen["stop"], seen["asked"]

    def assertReadableStoppedAndFinishes(self, note):
        """Readable, stopped, and `stop` leaves a complete stop."""
        st = self.shown()
        self.assertTrue(st["stopped"], note)
        if not (self.d / "manifest.json").exists():
            self.assertEqual(self.act("init"), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY", note)
            return
        self.assertEqual(st["chain"], "VALID", note)
        self.assertIn(self.act("stop"), (None, "NOTHING_TO_ANCHOR"), note)
        self.assertComplete(note)

    def assertComplete(self, note):
        m, m_sha = sr.load_manifest(self.d)
        chain = sr.load_chain(self.d, m, m_sha)
        self.assertEqual((chain.tail, chain.stop_recorded, self.ks.get_stop(m["run_id"])), ("COMMITTED", True, "STOP"), note)
        self.assertNotIn("UNKNOWN", sr.chain_state(chain).values(), note)
        self.assertEqual(self.shown()["chain"], "VALID", note)


class EveryCommandEveryName(Runs):
    def setUp(self):
        super().setUp()
        self.enterContext(rs.parsed_once())

    def sweep(self, prepare, commands):
        landed, prompts = 0, 0
        prepare = rs.once_made(self, prepare, lambda: dict.fromkeys([self.d, getattr(self, "sitting1", self.d)]))
        for argv in commands:
            prepare()
            _, asked = self.run_with_stop(argv, None)
            for moment in MOMENTS if asked else MOMENTS[:3]:
                prepare()
                there = self.run_with_stop(argv, moment)[0]
                self.assertTrue(there or moment == "after the load", (argv, moment))  # some refuse before they load the run
                if there:
                    landed += 1
                    prompts += moment in PROMPT
                    self.assertReadableStoppedAndFinishes((argv, moment))
        return landed, prompts

    @staticmethod
    def of(*names):
        for n in names:
            yield from (("begin", n), ("close", n, "--result", "FAIL"), ("close", n, "--result", "PASS"))

    def test_a_sitting_run(self):
        self.sweep(lambda: self.sitting("baseline", "decisions"), [*self.of(*NAMES), ("stop",)])

    def test_a_sitting_run_with_an_open_step(self):
        begun = lambda: self.sitting("baseline", "decisions", "production-branch-repoint", begun="merge")  # noqa: E731
        landed, prompts = self.sweep(begun, [("close", "merge", "--result", "FAIL"), ("close", "admission", "--result", "FAIL"),
                                             ("close", "nonsense", "--result", "FAIL"), ("begin", "merge"), ("stop",)])
        self.assertGreater(landed, 13)
        self.assertEqual(prompts, 6)  # of the typed FAIL and (round 22) of the typed stop

    def test_an_admission_run(self):
        self.sweep(lambda: self.admission("baseline"), [*self.of(*NAMES), ("stop",)])

    def test_an_admission_run_with_an_open_step(self):
        landed, prompts = self.sweep(lambda: self.admission("baseline", "decisions", begun="capacity"),
                                     [("close", "capacity", "--result", "FAIL"), ("close", "merge", "--result", "FAIL"), ("stop",)])
        self.assertGreater(landed, 8)
        self.assertEqual(prompts, 6)  # of the typed FAIL and (round 22) of the typed stop

    def test_the_first_command_of_a_run(self):
        landed, _ = self.sweep(self.sitting, [("init",), ("begin", "baseline"), ("begin", "merge"), ("stop",)])
        self.assertGreater(landed, 8)

    def test_the_prompt_of_the_stop_command(self):
        """The case that broke: `stop` has something to finish (a STOP file) and its confirmation is not given."""
        for begun, want in ((None, [("decisions", "STOP")]), ("merge", [("merge", "STOP"), ("merge", "FAIL")])):
            for how in PROMPT:
                history = ("baseline", "decisions") + (("production-branch-repoint",) if begun else ())
                self.sitting(*history, begun=begun)
                (self.d / "STOP").touch()
                self.assertEqual(self.run_with_stop(("stop",), how), (True, True))
                self.assertEqual(self.records()[-len(want):], want, (begun, how))
                self.assertReadableStoppedAndFinishes((begun, how))


class StopStep(Runs):
    def test_the_rule(self):
        self.sitting("baseline", "decisions", "production-branch-repoint", begun="merge")
        run = sr.open_run(self.d, self.p)[0]
        for name, want in (("routing", "routing"), ("stop", "merge"), ("admission", "merge"), (None, "merge")):
            self.assertEqual(sr.stop_step(run, name, ("baseline",)), want, name)
        self.sitting("baseline", "decisions")
        run = sr.open_run(self.d, self.p)[0]
        self.assertEqual(sr.stop_step(run, "init", ("decisions", "baseline")), "baseline")
        self.assertEqual(sr.stop_step(run, "init"), "decisions")
        self.admission()
        run = sr.open_run(self.d, self.p)[0]
        self.assertEqual([sr.stop_step(run, n) for n in ("admission", "merge", "stop")], ["admission", "baseline", "baseline"])


    def test_the_stop_command_names_the_step_it_revokes(self):
        self.sitting("baseline", "decisions")
        self.ks.set_stop(sr.load_manifest(self.d)[0]["run_id"])
        with patch.object(sr, "revoke_due", lambda run, *claims: {"baseline"}):
            self.assertIsNone(self.act("stop"))
        self.assertEqual(self.records()[-2:], [("baseline", "STOP"), ("baseline", "FAIL")])

    def test_a_broken_registry_found_at_load_leaves_the_open_step(self):
        self.sitting("baseline", "decisions", "production-branch-repoint", begun="merge")

        def broken():
            raise sr.Refused("EVIDENCE_REGISTRY_MISSING")
        self.assertEqual(refused(sr.registry_guard, broken), "EVIDENCE_REGISTRY_MISSING")
        self.assertEqual(self.records()[-1], ("merge", "UNKNOWN"))


class WhatIsWrittenCanBeRead(Runs):
    BAD = (  # step, status, evidence, note, facts -> the refusal of reader and writer
        (("stop", "STOP", None, None, None), "RECORD_SCHEMA"), (("nonsense", "STOP", None, None, None), "RECORD_SCHEMA"),
        (("admission", "STOP", None, None, None), "RECORD_SCHEMA"), ((None, "STOP", None, None, None), "RECORD_SCHEMA"),
        (("admission", "UNKNOWN", None, None, None), "RECORD_SCHEMA"), (("merge", "DONE", None, None, None), "RECORD_SCHEMA"),
        (("merge", "STOP", HEX, None, None), "RECORD_TRANSITION"), (("merge", "PASS", None, None, None), "RECORD_TRANSITION"),
        (("merge", "FAIL", None, None, None), "RECORD_TRANSITION"), (("baseline", "UNKNOWN", None, None, None), "RECORD_TRANSITION"),
        (("baseline", "FAIL", None, None, None), "RECORD_TRANSITION"),
        (("merge", "UNKNOWN", "x", None, None), "EVIDENCE_REUSED_IN_CHAIN"),
        (("merge", "UNKNOWN", HEX, None, {"evidence_parts": [HEX]}), "EVIDENCE_REUSED_IN_CHAIN"),
        (("merge", "UNKNOWN", None, None, {"evidence_parts": [7]}), "EVIDENCE_REUSED_IN_CHAIN"),
        (("merge", "STOP", None, "a\u202eb", None), "RECORD_BAD_CHARACTER"),
        (("merge", "STOP", None, "n" * 1_000_001, None), "RECORD_TOO_LARGE"))

    def write(self, run, fields):
        step, status, evidence, note, facts = fields
        return refused(run._write, step, status, evidence, note, facts, status not in ("FAIL", "STOP"))

    def test_the_writer_refuses_exactly_what_the_reader_refuses(self):
        for fields, code in self.BAD:
            with self.subTest(str(fields)[:80]):
                self.sitting("baseline", "decisions", "production-branch-repoint")
                run = sr.open_run(self.d, self.p)[0]
                files, head = sorted(os.listdir(self.d)), self.ks.get_head(run.m["run_id"])
                self.assertEqual(self.write(run, fields), code)
                self.assertEqual((sorted(os.listdir(self.d)), self.ks.get_head(run.m["run_id"])), (files, head))
                self.assertEqual((self.shown()["chain"], self.shown()["stopped"]), ("VALID", False))
                with patch.object(sr, "read_record"), patch.object(sr, "claim_held"), patch.object(
                        sr, "evidence_unused", return_value=()):  # the same record, forged
                    self.write(run, fields)
                self.assertGreater(len(os.listdir(self.d)), len(files))
                self.assertEqual(refused(sr.load_chain, self.d, *sr.load_manifest(self.d), None, "0:" + "0" * 64), code)

    def test_every_field_of_a_record(self):
        """One good record, one field changed, sealed again with the run's key (but for the seal itself)."""
        self.sitting("baseline")
        run = sr.open_run(self.d, self.p)[0]
        good = json.loads((self.d / "rec-0002.json").read_text())  # the PASS of baseline
        first = json.loads((self.d / "rec-0001.json").read_text())

        def read(r, seal=True, state=None, stopped=False, used=()):
            r = {k: v for k, v in r.items() if k != "hmac"}
            r["hmac"] = sr.mac(run.key, r) if seal else "0" * 64
            return refused(sr.read_record, sr.canonical(r), run.m, run.key, 2, good["prev_record_sha256"],
                           {"baseline": "UNKNOWN"} if state is None else state, stopped, set(used))
        self.assertIsNone(read(good))
        self.assertEqual(read(good, seal=False), "RECORD_HMAC_INVALID")
        for change, code in (({"seq": 3}, "RECORD_SCHEMA"), ({"seq": True}, "RECORD_SCHEMA"), ({"seq": 2.0}, "RECORD_SCHEMA"),
                             ({"schema": "gate5-run-record-v2"}, "RECORD_SCHEMA"), ({"more": 1}, "RECORD_SCHEMA"),
                             ({"run_id": str(uuid.uuid4())}, "RECORD_NOT_BOUND_TO_RUN"), ({"plan_sha256": HEX}, "RECORD_NOT_BOUND_TO_RUN"),
                             ({"code_sha256": HEX}, "RECORD_NOT_BOUND_TO_RUN"), ({"prev_record_sha256": HEX}, "CHAIN_BROKEN")):
            self.assertEqual(read({**good, **change}), code, change)
        self.assertEqual(read({k: v for k, v in good.items() if k != "note"}), "RECORD_SCHEMA")
        self.assertEqual(read({**good, "evidence_sha256": HEX}, used=(HEX,)), "EVIDENCE_REUSED_IN_CHAIN")
        self.assertIsNone(read({**good, "evidence_sha256": HEX}))
        self.assertEqual(read({**first, "seq": 2, "prev_record_sha256": good["prev_record_sha256"]}), "RECORD_TRANSITION")
        fail = {**good, "status": "FAIL"}
        for state, stopped, code in (({"baseline": "UNKNOWN"}, True, None), ({"baseline": "PASS"}, True, None), ({"baseline": "FAIL"}, True, "RECORD_TRANSITION"),
                                     ({}, True, "RECORD_TRANSITION"), ({"baseline": "UNKNOWN"}, False, "RECORD_TRANSITION"),
                                     ({"baseline": "PASS"}, False, "RECORD_TRANSITION")):
            self.assertEqual(read(fail, state=state, stopped=stopped), code, (state, stopped))
        self.assertEqual(read(good, stopped=True), "RECORD_TRANSITION")

    def test_a_nested_export_used_earlier_in_the_run(self):
        self.sitting("baseline", "decisions", "production-branch-repoint")
        run = sr.open_run(self.d, self.p)[0]
        run.append("merge", "UNKNOWN", evidence_sha=HEX)
        self.assertEqual(self.write(run, ("merge", "PASS", None, None, {"evidence_parts": [HEX]})), "EVIDENCE_ALREADY_USED")
        self.assertEqual(self.records()[-1], ("merge", "UNKNOWN"))

    def test_after_a_stop(self):
        for fields in (("merge", "STOP", None, None, None), ("merge", "UNKNOWN", None, None, None)):
            self.sitting("baseline")
            run = sr.open_run(self.d, self.p)[0]
            sr.halt(run, "decisions", "STOP_COMMAND")
            self.assertEqual(self.write(run, fields), "RECORD_TRANSITION")
        self.assertComplete("after")

    def test_one_reader_one_writer(self):
        tree = ast.parse((GATE5 / "sitting_runner.py").read_text())

        def pick(n):
            called = isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", None))
            if called in ("read_record", "_write"):
                return called if called == "read_record" or getattr(n.func.value, "id", "") == "self" else None
            return "RECORD_SCHEMA" if isinstance(n, ast.Name) and n.id == "RECORD_SCHEMA" else None
        got = {k: n for k, n in r18.uses(tree, pick).items() if not k[1].startswith("MacKeychain")}
        self.assertEqual(got, {("read_record", "_load_chain"): 1, ("read_record", "Run._write"): 1, ("read_record", "RehearsedRun.record"): 1,
                               ("_write", "Run._append"): 2,
                               ("RECORD_SCHEMA", ""): 1, ("RECORD_SCHEMA", "read_record"): 1, ("RECORD_SCHEMA", "Run._write"): 1, ("RECORD_SCHEMA", "RehearsedRun.record"): 1})


class NoRecordAtAll(Runs):
    def test_stop_finishes_a_halt_that_could_not_write(self):
        for kind in ("refused", "disk full"):
            error = sr.Refused("RECORD_SCHEMA") if kind == "refused" else OSError(28, "x")
            for argv in (("begin", "merge"), ("stop",), ("close", "admission", "--result", "FAIL")):
                with self.subTest(error=kind, argv=argv):
                    self.sitting("baseline", "decisions", "production-branch-repoint")
                    before = self.records()
                    with patch.object(sr.Run, "_write", side_effect=error):
                        self.assertTrue(self.run_with_stop(argv, "before")[0])
                    self.assertEqual(self.records(), before)
                    self.assertTrue(rs.stop_marker(self.root, self.d).exists())
                    self.assertReadableStoppedAndFinishes(argv)
                    self.assertEqual(self.records()[-1][1], "STOP")


if __name__ == "__main__":
    unittest.main()
