"""Round 17: literal rows for the runner's own rules (the counterpart of the export row table): evidence shapes, capture
rules, the stop decision, notes. Each row names the exact refusal. Added from the rule-generated mutants of the round-17
lines (notes r17/mutants_r17.py): every one that lived without a row here got one, or its check was redundant and removed."""
import copy
import datetime as dt
import itertools
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402

refused, svc = r13.refused, r13.svc
U = dt.timezone.utc


def ctx(*records, d=None):
    """A stand-in run: (step, status[, facts]) records one second apart, the last one second ago."""
    now = dt.datetime.now(U) - dt.timedelta(seconds=len(records))
    return types.SimpleNamespace(d=d, ks=None, m={"kind": "sitting"}, chain=[
        {"step": r[0], "status": r[1], "at": (now + dt.timedelta(seconds=i)).isoformat(), "note": None,
         "evidence_sha256": None, "facts": r[2] if len(r) > 2 else None} for i, r in enumerate(records)])


class EvidenceShapes(T.Base):
    # kind -> the exact refusal of a wrong shape (not an object, an extra key, any key missing)
    CODES = {"staged": "STAGED_SCHEMA", "seo_activation": "STAGED_SCHEMA", "ledger_switch": "STAGED_SCHEMA",
             "routing": "STAGED_SCHEMA", "secret_commit": "SECRET_COMMIT_SCHEMA", "crash": "CRASH_SCHEMA",
             "schedule": "SCHEDULE_READBACK", "repoint": "REPOINT_SCHEMA", "production_readback": "READBACK_SCHEMA",
             "commission_guard": "GUARD_EVIDENCE_MALFORMED"}

    def test_every_wrong_shape_is_named(self):
        self.history("production-branch-repoint", "closed-configuration", "secret-provision")
        self.good = T.EvidenceFuzzNeverCrashes.good(self)
        for kind, code in self.CODES.items():
            good = self.good[kind]
            for bad in (None, [], "x", 5, {}, {**good, "zz": 1}, *({k: v for k, v in good.items() if k != x} for x in good)):
                with self.subTest(kind=kind, keys=sorted(bad) if type(bad) is dict else bad):
                    self.assertEqual(refused(sr.verify, kind, bad, self.run, self.frozen,
                                             step="owner-limits" if kind == "staged" else sr.STEP_OF_KIND[kind]), code)
        for n in (False, 0.0, "0", None):
            self.assertEqual(refused(sr.verify, "repoint", {**self.good["repoint"], "unrelated_staged_changes": n}, self.run,
                                     self.frozen), "REPOINT_SCHEMA")

    def test_guard_and_export_are_split_only_where_the_step_has_one(self):
        self.history("production-branch-repoint", "closed-configuration", "secret-provision")
        guard = T.guard()
        for ev, code in ((None, "GUARD_EVIDENCE_MALFORMED"), ([], "GUARD_EVIDENCE_MALFORMED"),
                         (guard, "SECRET_COMMIT_EXPORT_REQUIRED"), ({**guard, "production_export": None},
                                                                    "SECRET_COMMIT_EXPORT_REQUIRED"),
                         ({**guard, "production_export": []}, "SECRET_COMMIT_EXPORT_SCHEMA"),
                         ({**guard, "production_export": {"services": []}}, "BASELINE_SCHEMA"),
                         ({**guard, "captured_at": "2026-12-22T00:00:00Z"}, "GUARD_NOT_FRESH")):
            with self.subTest(code):
                self.assertEqual(refused(sr.verify, "compliance_guard", ev, self.run, self.frozen, step="secret-commit"), code)
        for ev in ({**guard, "production_export": {}}, None, []):  # only secret-commit's evidence has an export
            self.assertEqual(sr.split_guard("commission_guard", ev), (ev, None))
        self.assertEqual(refused(sr.verify, "commission_guard", {**T.commission_guard(), "production_export": {}}, self.run,
                                 self.frozen, step="compliance-commission"), "GUARD_EVIDENCE_MALFORMED")


class CaptureRules(unittest.TestCase):
    def test_each_step_kind_needs_its_begun_step_and_uses_its_own_code(self):
        old = "2026-12-22T00:00:00Z"
        for kind, row in sr.EVIDENCE_KINDS.items():
            step = sr.STEP_OF_KIND[kind] or "owner-limits"
            if row.when == "step":
                self.assertEqual(refused(sr.capture_gate, kind, {}, ctx(("decisions", "PASS")), step, dt.datetime.now(U)),
                                 row.code + "_STEP_NOT_BEGUN")
        now = dt.datetime.now(U)
        for kind, step, code in (("staged", "owner-limits", "STAGED"), ("staged", "closed-configuration", "STAGED"),
                                 ("staged", "control-activation", "HEALTH"), ("staged", "owner-activation:legal", "HEALTH"),
                                 ("seo_activation", "owner-activation:seo", "HEALTH"), ("ledger_switch", "ledger-switch", "LEDGER_SWITCH")):
            with self.subTest(step):
                self.assertEqual(refused(sr.capture_gate, kind, {"captured_at": old, "compliance_names_captured_at": old},
                                         ctx((step, "UNKNOWN")), step, now), code + "_NOT_FRESH")

    def test_missing_places_are_missing_instants(self):
        for ev, path, want in (({"a": 1}, "a", [1]), ({}, "a", [None]), (None, "a", [None]), ([], "a.b", [None]),
                               ({"s": {"x": {"c": 1}, "y": {}}}, "s.*.c", [1, None]), ({"s": {}}, "s.*.c", [None]),
                               ({"s": None}, "s.*.c", [None]), ({"s": [1]}, "s.*.c", [None]), ({}, "s.*.c", [None])):
            with self.subTest(ev=ev, path=path):
                self.assertEqual(sr.capture_values(ev, path), want)

    def test_a_crash_needs_a_begun_step_and_real_instants(self):
        ok = rs.crash_evidence()
        self.assertEqual(refused(sr.verify, "crash", ok, None, {}, ctx=ctx(("routing", "PASS"))), "CRASH_STEP_NOT_BEGUN")
        for k in ("crashed_at", "captured_at"):
            for bad in ("2026-12-22", 5, "x"):
                self.assertEqual(refused(sr.verify, "crash", {**ok, k: bad}, None, {}, ctx=ctx(("crash-notification", "UNKNOWN"))),
                                 "CRASH_SCHEMA")


class ExpectedStates(r13.LiveBase):
    def test_the_state_after_the_writer_needs_its_record(self):
        facts = {"production-branch-repoint": {}}
        for rec in (None, {}, {"completed_names": None}, {"completed_names": []}, {"completed_names": "legal.X"}):
            with self.subTest(rec):
                self.assertEqual(refused(sr.expected_after, "secret-provision", self.frozen, {**facts, "secret-provision": rec}),
                                 "WRITER_STATE_NOT_RECORDED")
                self.assertEqual(refused(sr.settle_writer_staged, {}, ctx(("secret-provision", "PASS", rec))),
                                 "WRITER_STATE_NOT_RECORDED")
        self.assertEqual(refused(sr.expected_after, "secret-provision", self.frozen, {
            **facts, "secret-provision": {"completed_names": ["nobody.X"]}}), "WRITER_STATE_SCHEMA")

    def test_only_the_writers_own_staged_names_are_moved(self):
        run = ctx(("secret-provision", "PASS", {"completed_names": ["legal.A", "legal.B", "seo.C"]}))

        def export(staged, **k):
            return {"environment": {"staged": True}, "services": [
                {"service": {"name": "legal"}, "variableNames": ["A", "Z"], "stagedChanges": staged, "staged": True, **k},
                {"service": {"name": "seo"}, "variableNames": [], "stagedChanges": [], "staged": True}]}
        moved, n = sr.settle_writer_staged(export(["A", "B"]), run)
        self.assertEqual((n, moved["services"][0], moved["environment"]), (
            2, {"service": {"name": "legal"}, "variableNames": ["A", "Z", "B"], "stagedChanges": [], "staged": False},
            {"staged": False}))
        self.assertIs(moved["services"][1]["staged"], True)  # a flag without a list is left for the export check
        for ev in (export([]), export(["C"]), export(["A", "A"]), export(["A", {}]), export(["A", 5]), export(5), export(None),
                   export(["B"], variableNames=None), export(["A"], service=None), export(["A"], service={"name": 5}),
                   {"services": None}, {"services": [None]}, {}, None, [], {**export(["B"]), "environment": None}):
            with self.subTest(str(ev)[:90]):
                got, n = sr.settle_writer_staged(ev, run)
                self.assertIs(got, ev)
                self.assertEqual(n, 0)

    def test_notes_with_nothing_left_out_and_without_limitations(self):
        import export_rows as X
        base = X.full_export()
        model = fp.check_baseline(copy.deepcopy(base))
        view = {"services": {n: sr.model_view(s) for n, s in model["services"].items()}, "volumes": model["volumes"],
                "env": model["env"]}
        note = sr.compare_note(model, view)
        self.assertTrue(note.startswith("equal in every compared field. compared: "))
        self.assertIn(". not compared: nothing. ", note)
        for lim, want in (([], "limitations the export states (0)"), (["a", "b"], "limitations the export states (2): a | b")):
            self.assertTrue(sr.export_note({"limitations": lim}, model, view).endswith(want))
        self.assertTrue(sr.export_note({}, model, view).endswith("limitations the export states (0)"))

    def test_the_baseline_note_says_same_bytes_only_when_they_are(self):
        self.begin_open("baseline")
        for sha, same in ((self.frozen["baseline_sha256"], True), ("0" * 64, False), (None, False)):
            note = sr.verify("baseline", self.baseline, self.run, self.frozen, step="baseline", evidence_sha=sha)
            self.assertEqual("same bytes as frozen" in note, same)


class StopDecision(unittest.TestCase):
    def test_every_state(self):
        """Not stopped: nothing. A stop that is complete (latch, STOP record, no open step) or only in the chain tail: a
        refusal. Anything else that was seen: halt first, then the refusal."""
        for file, marker, latched, recorded, open_, tail in itertools.product((False, True), repeat=6):
            halts = []
            run = types.SimpleNamespace(
                d="d", latched=latched, halted=False, stopped=file or latched or recorded or tail,
                chain=types.SimpleNamespace(stop_recorded=recorded, __iter__=None))
            with patch.object(sr, "stop_present", lambda d: file), patch.object(sr, "stop_marker_path", lambda d: "m"), \
                    patch.object(sr.os.path, "lexists", lambda p: marker), \
                    patch.object(sr, "chain_state", lambda c: {"x": "UNKNOWN" if open_ else "PASS"}), \
                    patch.object(sr, "halt", lambda *a: halts.append(a[1:])):
                msg = refused(sr.stop_seen, run, "merge", "WHERE", "CODE")
            with self.subTest(file=file, marker=marker, latched=latched, recorded=recorded, open=open_, tail=tail):
                self.assertEqual(msg, "CODE" if (file or marker or latched or recorded or tail) else None)
                complete = latched and recorded and not open_
                self.assertEqual(halts, [("merge", "WHERE")] if (file or marker or latched) and not complete else [])
                self.assertEqual(run.halted, msg is not None)

    def test_the_end_of_a_command(self):
        for halted, file in itertools.product((False, True), repeat=2):
            calls = []
            run = types.SimpleNamespace(d="d", halted=halted)
            with patch.object(sr, "stop_present", lambda d: file), patch.object(sr, "stop_seen", lambda *a: calls.append(a[1:])):
                sr.settle_stop([run], "merge")
                sr.settle_stop([], "merge")
            self.assertEqual(calls, [("merge", "STOP_SEEN_AT_END_OF_COMMAND", "RUN_STOPPED_DURING_COMMAND")]
                             if file and not halted else [])


class CommandGuards(T.Base):
    """Every refusal of close before its evidence is read, and the last STOP check on the way out of begin and close."""

    def close_with(self, name, result="PASS", asked=None, **k):
        with patch.object(sr, "confirm", (asked if asked is not None else []).append):
            return refused(sr.close, self.run, name, result, None, str(self.plan), **k)

    def test_close_refuses_what_is_not_an_open_step(self):
        self.history("baseline")
        rs.chain_begin(self.run, self.plan, "decisions")
        asked = []
        for name, result, code in (("nothing", "PASS", "UNKNOWN_STEP"), ("admission", "PASS", "STEP_NOT_IN_RUN_KIND"),
                                   ("baseline", "FAIL", "STEP_NOT_OPEN"), ("merge", "FAIL", "STEP_NOT_OPEN"),
                                   ("decisions", "MAYBE", "RESULT")):
            with self.subTest(code):
                self.assertEqual(self.close_with(name, result, asked), code)
        with patch.object(sr, "take_pending", lambda: 15):  # a pending signal never turns a step that is not open into a FAIL
            self.assertEqual(self.close_with("baseline", asked=asked), "STEP_NOT_OPEN")
        with patch.object(sr, "decisions_pinned", side_effect=OSError("disk")), self.assertRaises(OSError):
            self.close_with("merge", asked=asked)
        self.assertFalse(sr.status(self.run)["stopped"])
        (self.run / "STOP").touch()
        with patch.object(sr, "confirm_decisions", asked.append):
            self.assertEqual(self.close_with("decisions", asked=asked), "RUN_STOPPED")
        self.assertEqual(asked, [])

    def test_blockers_and_used_evidence_refuse_before_the_confirmation(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        rs.chain_begin(self.run, self.plan, "merge")
        asked = []
        with patch.object(sr, "open_blockers", lambda n: ["D99"]):
            self.assertEqual(self.close_with("merge", asked=asked), "OPEN_DECISIONS:D99")
        with patch.object(sr, "evidence_claim", lambda i, ks: {"run_id": "other"}), patch.object(sr, "confirm", asked.append), \
                patch.object(sr, "verify_close", lambda *a: ("n", None)):
            self.assertEqual(refused(sr.close, self.run, "merge", "PASS", self.ev({"x": 1}), str(self.plan)),
                             "EVIDENCE_ALREADY_USED")
        self.assertEqual(asked, [])

    def test_the_exit_code_of_status(self):
        base = {"chain": "VALID", "stopped": False, "stop_latch": "NOT_SET", "registry": "VALID"}
        for change, code in (({}, 0), ({"stopped": True}, 2), ({"chain": "INVALID:X"}, 2), ({"chain": "BUSY"}, 3),
                             ({"stop_latch": "UNREADABLE:X"}, 2), ({"stop_latch": "NOT_READ"}, 0), ({"registry": "BUSY"}, 3),
                             ({"sitting1": "BUSY"}, 3), ({"sitting1": "VALID"}, 0)):
            with self.subTest(change), patch.object(sr, "status", lambda d: {**base, **change}):  # noqa: B023
                self.assertEqual(self.call("status"), code)

    def test_a_writer_step_closed_by_hand(self):
        for state, result, code, status in ((False, "PASS", "STEP_FAILED_STOPPED:secret-provision:WRITER_STATE_ABSENT", "FAIL"),
                                            (False, "FAIL", None, "FAIL"), (True, "PASS", None, "PASS"), (True, "FAIL", None, "FAIL")):
            with self.subTest(state=state, result=result):
                self.run = self.root / ("run-%s-%s" % (state, result))
                self.run.mkdir(mode=0o700)
                names = [s["name"] for s in sr.STEPS]
                self.history(*names[:names.index("secret-provision")])
                rs.chain_begin(self.run, self.plan, "secret-provision")
                if state:
                    (self.run / "writer-state.json").write_text(json.dumps(
                        {"status": "COMPLETE_HOLD", "completed_names": ["ledger.LEDGER_CALLERS"], "attempted_name": None}))
                self.assertEqual(self.close_with("secret-provision", result), code)
                self.assertEqual(self.status_of("secret-provision"), status)

    def test_an_error_after_the_pass_is_committed_says_so(self):
        self.history("baseline")
        rs.chain_begin(self.run, self.plan, "decisions")
        real = sr.Run.append

        def append(run, *a, **k):
            real(run, *a, **k)
            raise OSError("terminal gone")
        with patch.object(sr.Run, "append", append), patch.object(sr, "confirm_decisions", lambda d: {
                r["id"]: sr.decision_fp(r) for r in d}), patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.close_with("decisions"), "PASS_COMMITTED_THEN_OSError")
        with self.assertRaises(IsADirectoryError):  # an error before the run is loaded is not reported as anything else
            with patch.object(sr, "open_run", side_effect=IsADirectoryError):
                sr.close(self.run, "decisions", "PASS", None, str(self.plan))

    def test_a_stop_in_the_last_moment_of_a_command_that_succeeded(self):
        real = sr.Run.append

        def append(run, *a, **k):
            out = real(run, *a, **k)
            (self.run / "STOP").touch()
            return out
        self.history("baseline", "decisions", "production-branch-repoint")
        with patch.object(sr.Run, "append", append), patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED_DURING_COMMAND")
        self.assertEqual(self.status_of("merge"), "FAIL")
        self.run = self.root / "run-b"
        self.run.mkdir(mode=0o700)
        names = [s["name"] for s in sr.STEPS]
        self.history(*names[:names.index("backup-proof")])
        rs.chain_begin(self.run, self.plan, "backup-proof")
        with patch.object(sr.Run, "append", append):
            self.assertEqual(refused(self.close, "backup-proof", rs.att("backup-proof")), "RUN_STOPPED_DURING_COMMAND")
        os.unlink(self.run / "STOP")
        self.assertTrue(sr.status(self.run)["stopped"])

    def test_status_latches_a_marker_too(self):
        self.history("baseline")
        sr.write_stop_marker(self.run, "baseline", "x")
        self.assertEqual(sr.status(self.run)["stop_latch"], "SET")


class WriterGuards(T.Base):
    def setUp(self):
        super().setUp()
        names = [s["name"] for s in sr.STEPS]
        self.history(*names[:names.index("secret-provision")])
        self.r = sr.open_run(self.run, self.plan)[0]

    def go(self, writer):
        with patch.object(sr, "run_writer_process", writer), patch.object(sr, "WRITER_SETTLE_SECONDS", 0):
            return refused(sr._run_writer, self.r, self.frozen, "secret-provision", "b", "0" * 64, None, None)

    def test_a_stop_before_the_launch_launches_nothing(self):
        (self.run / "STOP").touch()
        launched = []
        self.assertEqual(self.go(lambda *a, **k: launched.append(1)), "RUN_STOPPED_BEFORE_WRITER")
        self.assertEqual(launched, [])

    def test_a_moved_head_at_ready_records_nothing(self):
        n = len(self.r.chain)

        def writer(args, timeout, on_ready=None):
            with patch.object(self.r.ks, "get_head", lambda i: "moved"):
                on_ready(1)
        self.assertEqual(self.go(writer), "CHAIN_HEAD_MOVED_BEFORE_WRITER")
        self.assertEqual(len(self.r.chain), n)

    def test_only_a_stop_stops_the_run_during_the_preflight(self):
        for code, stopped in (("WRITER_TIMEOUT", False), ("STOP_DURING_WRITER", True)):
            def writer(args, timeout, on_ready=None):
                raise sr.Refused(code)  # noqa: B023
            self.assertEqual(self.go(writer), code)
            self.assertEqual(sr.status(self.run)["stopped"], stopped)

    def test_a_stop_after_ready_is_left_to_the_begun_step(self):
        def writer(args, timeout, on_ready=None):
            on_ready(1)
            raise sr.Refused("STOP_DURING_WRITER")
        self.assertEqual(self.go(writer), "STOP_DURING_WRITER")
        self.assertEqual(self.r.status("secret-provision"), "UNKNOWN")  # _begin's own handler does FAIL + STOP


class OtherRules(r11.Admission):
    def test_a_stop_file_seen_in_sitting_1_stops_sitting_1_for_good(self):
        self.bound(upto="capacity")
        (self.run / "STOP").touch()
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(refused(self.call, "begin", "capacity", run=self.d, plan=self.adm_plan), "SITTING1_STOPPED")
            os.unlink(self.run / "STOP")
            self.assertEqual(refused(self.call, "begin", "capacity", run=self.d, plan=self.adm_plan), "SITTING1_STOPPED")
        self.assertTrue(sr.status(self.run)["stopped"])

    def test_status_shows_a_stop_that_is_only_in_the_chain(self):
        self.history("baseline")
        real = sr.load_chain

        def tail(*a, **k):
            c = real(*a, **k)
            c.tail = sr.INTENT_WITHOUT_RECORD
            return c
        with patch.object(sr, "load_chain", tail):
            st = sr.status(self.run)
        self.assertEqual((st["stopped"], st["stop_latch"]), (True, "NOT_SET"))

    def test_which_passes_a_stop_revokes(self):
        """revoke_due: a PASS whose evidence (or a nested export of it) is not fully claimed by this run and step; with an
        unreadable registry only the chain's last live record."""
        good = {"run_id": "r", "step": "merge"}
        rec = lambda step, status, parts=None, sha="a" * 64: {  # noqa: E731
            "step": step, "status": status, "evidence_sha256": sha, "facts": {"evidence_parts": parts} if parts else None}
        chain = [rec("merge", "UNKNOWN", sha=None), rec("merge", "PASS", ["b" * 64])]
        run = types.SimpleNamespace(m={"run_id": "r"}, ks=None, chain=chain)
        for bad in ("a", "b"):
            for claim, due in (((good, True), set()), ((None, True), {"merge"}), ((good, False), {"merge"}),
                               (({**good, "run_id": "x"}, True), {"merge"}), (({**good, "step": "x"}, True), {"merge"})):
                with self.subTest(bad=bad, claim=claim), patch.object(
                        sr, "evidence_claim_anchored", lambda i, ks: claim if i == bad * 64 else (good, True)):  # noqa: B023
                    self.assertEqual(sr.revoke_due(run), due)

        def down(i, ks):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        later = [rec("routing", "UNKNOWN", sha=None)]
        stop = [{"step": "merge", "status": "STOP", "evidence_sha256": None, "facts": None}]
        with patch.object(sr, "evidence_claim_anchored", down):
            self.assertEqual(sr.revoke_due(run), {"merge"})
            run.chain = chain + stop
            self.assertEqual(sr.revoke_due(run), {"merge"})
            run.chain = chain + later
            self.assertEqual(sr.revoke_due(run), set())

    def test_a_claim_of_this_run_for_another_step_is_a_conflict(self):
        run = types.SimpleNamespace(m={"run_id": "r"}, ks=None, chain=[{"evidence_sha256": "a" * 64, "facts": None, "step": "merge"}])
        for mk, code in (({"run_id": "r", "step": "merge"}, None), ({"run_id": "r", "step": "routing"}, "EVIDENCE_REGISTRY_CONFLICT"),
                         ({"run_id": "x", "step": "merge"}, "EVIDENCE_REGISTRY_CONFLICT")):
            with patch.object(sr, "evidence_claim", lambda i, ks: mk):  # noqa: B023
                self.assertEqual(refused(sr.repair_claims, run), code)


if __name__ == "__main__":
    unittest.main()
