"""Round 25, items 8 and 9 (rt-inquisitor, rt-nemesis, rt-gremlin, rt-blackout, rt-counterfeit of red team 24): what stands on the screen beside a refusal. That EVERY refusal that leaves a
command has a sentence, and that no sentence says more than the runner knows, is checked where it leaves, in every test of the suite (runner2_support.on_the_screen); here are the checks of
that check, and the places where one code has two meanings. Synthetic data only."""
import ast
import contextlib
import datetime as dt
import errno
import io
import json
import os
import re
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
import credential_plan as c  # noqa: E402
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_rehearsal as rehearsal  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402

STEPS = landed.STEPS
SAME = "ive the same command again"
# Words the runner hands to a function that are no refusal of their own: causes and places of a stop, words of status and of the writer's state, names of variables, the first half of a code.
NO_REFUSAL = """
    ALL_FIVE_STORES_REQUIRED BACKUP_FIRST_DUE_UTC_SECONDS BACKUP_LAUNCH_ENABLED CLOSE_EXPORT COMMISSIONED_CLOSED COMMISSION_EXPORT COMPLETE_HOLD
    COMPLIANCE_LEGAL_URL CONVERGED_VALUES DUPLICATE_KEY END_STATE EVIDENCE_MARKER FOUNDER_CONFIRMATION_REQUIRED FRESH_MEASUREMENT_REQUIRED
    GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM GIT_NO_LAZY_FETCH GIT_NO_REPLACE_OBJECTS GOOD_LOCATOR_NOT_KNOWN IMAGES_BEFORE IMAGE_SOURCE IT_DOES_NOT_ANSWER
    IT_ENDED_BEFORE_ITS_START KEY_STORE KEY_STORE_HEAD: KEY_STORE_LATCH LC_ALL LEDGER_LOG_PATH LEDGER_SERVICE_URL LEDGER_SWITCH TYPED_BY_THE_OPERATOR
    MARKER_OF_THIS_PATH NONNEGATIVE_BYTE_COUNTS_REQUIRED NON_FINITE_NUMBER NOT_READ NOT_SET NOT_STARTED NO_RUN_IS_PROVEN_TO_BE_STOPPED OPERATOR_FAIL OPENED_BY_ITSELF:
    OPERATOR_FAIL: RECORD_LINK_ERROR: RECORD_UNCERTAIN RUN_FILE SECRET_COMMIT_EXPORT SEO_KILLED_CAPABILITIES SITTING1_COMPLETE STOP_COMMAND SUPERVISOR_LOG
    STOP_COMMAND: STOP_FILE STOP_FILE_BEFORE_COMMIT STOP_FILE_DURING_RECORD STOP_RECORDED STOP_SEEN STOP_SEEN_AFTER_LOCK_WAIT STOP_SEEN_AT_BEGIN
    STOP_SEEN_AT_CLOSE STOP_SEEN_AT_END_OF_COMMAND STOP_SEEN_AT_RECORD STOP_SEEN_AT_START_OF_COMMAND STOP_SEEN_BEFORE_GO STOP_SEEN_BEFORE_INIT
    STOP_SEEN_BEFORE_PRINT STOP_SEEN_BEFORE_WRITER STOP_SEEN_BY_ADMISSION_RUN STOP_SIGHTED WRITER_STATE WRITER_STATE_WITHOUT_LATCH WRITER_UNFINISHED"""

NAMED_WORDS = {"ANOTHER_FIRST_DUE", "NOT_KNOWN", "NOTHING_DURABLE", "NOT_FOR_EVERY_RUN", "WHICH_CLOCK"}  # words of status, of names in the key store and of texts; no refusals


def screen_of(act):
    """(the code, the lines the program prints before it) of a refusal, or (None, [])."""
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            act()
        except sr.Refused as e:
            return str(e), c.screen(str(e), getattr(e, "more", ()), getattr(e, "stands", None))
    return None, []


def refusal(code, more=(), stands=None):
    e = sr.Refused(code)
    e.more, e.stands = more, stands
    return e


class TheCheckItself(unittest.TestCase):
    """Each rule of on_the_screen says no to what it is for, and yes to the same without it."""

    def test_each_rule(self):
        a, b = [("rec-0001.json", "UNKNOWN")], [("rec-0001.json", "UNKNOWN"), ("rec-0002.json", "PASS")]
        for e, was, now, wrong in (
                (refusal("NO_ROW_FOR_THIS"), a, a, "no sentence for NO_ROW_FOR_THIS"), (refusal("RUN_LOCKED"), a, a, None),
                (refusal("RUN_LOCKED", [{"how": "Nothing was begun. Wait a moment"}]), a, a, "says what the command did"), (refusal("RUN_LOCKED", [{"how": "wait until it has ended"}]), a, a, None),
                (refusal("RUN_LOCKED", [{"how": ""}]), a, a, "says nothing"), (refusal("RUN_LOCKED", [{"how": None}]), a, a, "says nothing"), (refusal("RUN_LOCKED", [{"wait_for": []}]), a, a, "says nothing"),  # round 26 (CF3)
               
                (refusal("PASS_COMMITTED_THEN_RUN_LOCKED", [{"how": "give the same command again"}], "closed"), a, b, "is behind a record"), (refusal("PASS_COMMITTED_THEN_RUN_LOCKED", (), "closed"), a, b, None),
                (refusal("EVIDENCE_REGISTRY_UNREADABLE:OSError", [{"how": "it is damaged, put the whole directory back"}]), a, a, "speaks of damage"), (refusal("EVIDENCE_REGISTRY_UNREADABLE:OSError"), a, a, None),
                (refusal("RUN_LOCKED", (), "nothing"), a, b, "says that nothing was recorded"), (refusal("RUN_LOCKED", (), "nothing"), a, a, None),
                (refusal("STEP_IS_BEGUN_THEN_RUN_LOCKED", (), "begun"), a, a, "no record is new")):
            got = rs.on_the_screen(e, was, now)
            self.assertTrue(got is None if wrong is None else wrong in (got or ""), (str(e), got))

    def test_the_commands_of_the_suite_are_watched(self):
        self.assertTrue(hasattr(sr.main, "__wrapped__"))

        def says(argv):
            raise sr.Refused("NO_ROW_FOR_THIS")
        with self.assertRaisesRegex(AssertionError, "no sentence for NO_ROW_FOR_THIS"):
            rs._watched(says, rs._run_in)(["status", "--run", "/x"])

    def test_what_a_program_prints_for_a_code_without_a_row(self):
        self.assertEqual(c.screen("NO_ROW_FOR_THIS", ()), [{"how": c.HOW_NONE}])
        self.assertEqual(c.screen("NO_ROW_FOR_THIS", [{"file": "x"}], "stopped"), [{"file": "x"}, {"how": c.HOW_NONE}, {"this_command": c.STANDS["stopped"]}])


class TheTable(unittest.TestCase):
    ROWS = [(s, x.split()) for s, x in (*c.HOW, c.HOW_INSIDE)] + [(s, ["ANY" + e]) for e, s in c.HOW_ENDINGS]

    def test_no_sentence_says_what_the_command_did(self):
        self.assertEqual([s for s, _ in self.ROWS if rs.DOES_NOT_KNOW.search(s)], [])

    def test_no_answer_is_never_damage(self):
        silent = [(s, x) for s, xs in self.ROWS for x in xs if sr.no_answer(x) and x != "KEYSTORE_UNAVAILABLE" and s != c.HOW_INSIDE[0]]  # another computer than the founder's: nothing to ask again
        self.assertGreater(len(silent), 8)
        self.assertEqual([x for s, x in silent if rs.RESTORES.search(s)], [])
        for s, x in silent:
            self.assertTrue(re.search("again", s), (x, s))

    def test_also_a_code_no_test_brings_to_a_screen(self):
        """About 100 of the runner's code words are only met below its commands in this suite. For them the source is read once more, by the reader that follows a code through every function it is
        handed to (round18_rehearsal.Codes): the reader of round 24 left those out (rt-counterfeit bare_code)."""
        found = rehearsal.Codes(ast.parse((GATE5 / "sitting_runner.py").read_text())).codes()
        self.assertGreater(len(found), 370)
        half = {"*:*", "*:NOTHING_WAS_WRITTEN", "*_*", "*_REQUIRED", "CAPACITY_*", "INVENTORY_*", "RUN_STOPPED*", "SECRET_COMMIT_*", "SITTING1_*", "SITTING1_STOPPED*",
                "THIS_IS_THE_GUARD_OF_*:NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP"}  # the star is a code of its own, or a step
        self.assertEqual({x for x in found if c.how_of(x.replace("*", "X")) is None} - half, set())

    def test_every_word_that_is_handed_to_a_function(self):
        """INVENTORY_NOT_CONVERGED was an argument of proven_export, and no reader of refusals saw it. Every word in capitals that is handed to any function has a sentence, or is on this list."""
        handed = {x.value for n in ast.walk(ast.parse((GATE5 / "sitting_runner.py").read_text())) if isinstance(n, ast.Call) for a in [*n.args, *[k.value for k in n.keywords]] for x in ast.walk(a)
                  if isinstance(x, ast.Constant) and type(x.value) is str and re.fullmatch(r"[A-Z][A-Z0-9]+(_[A-Z0-9]+)+(:\S*)?", x.value)}
        tree = ast.parse((GATE5 / "sitting_runner.py").read_text())
        named = {n.targets[0].id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and type(n.value.value) is str
                 and re.fullmatch(r"[A-Z][A-Z0-9]+(_[A-Z0-9]+)+(:\S*)?", n.value.value)}  # a code with a name of its own: BASELINE_STALE
        self.assertIn("ADMISSION_BASELINE_STALE", named)
        self.assertEqual({n for n, x in named.items() if c.how_of(x) is None}, NAMED_WORDS)
        self.assertIn("INVENTORY_NOT_CONVERGED", handed)
        self.assertEqual({x for x in handed if c.how_of(x) is None}, {*NO_REFUSAL.split(), "MANIFEST_FILE_SET"})  # the last: what stands behind CODE_DRIFT:


class WhatTheCommandDid(landed.Landed):
    test_every_operator_step = test_decisions = None

    def begun(self, step):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index(step)])

    def test_a_clock_set_back_while_the_writer_runs(self):
        """rt-blackout r3: 47 names were written, and the screen said that nothing was begun, and to give the same command again."""
        self.begun("secret-provision")
        off, real = [0], dt.datetime

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + dt.timedelta(seconds=off[0])

        def writer(*a, **k):
            out = self.writer(*a, **k)
            off[0] = -90
            return out
        with patch.object(dt, "datetime", Clock):
            with patch.object(sr, "run_writer_process", writer):
                code, lines = screen_of(lambda: self.call(*self.argv("secret-provision")))
            self.assertRegex(code, "^STEP_IS_BEGUN_THEN_CLOCK_IS_BEHIND_THE_LAST_RECORD:WAIT_")
            words = json.dumps(lines)
            self.assertIn({"this_command": "the step IS begun"}, lines)
            self.assertIn({"the_step_is_begun": "do not begin it again: status --run <run> shows its actions and what comes next"}, lines)
            self.assertNotIn(SAME, words)
            self.assertIn("wait_until", words)  # the fact stays
            off[0] = 0
            self.assertEqual(screen_of(lambda: self.call("close", "secret-provision", "--result", "PASS")), (None, []))

    def test_an_error_of_the_disk_behind_a_pass(self):
        self.begun("backup-proof")
        rs.chain_begin(self.run, self.plan, "backup-proof")
        real, n = sr.fsync_dir, len(list(self.run.glob("rec-*.json")))

        def sick(p):
            if len(list(self.run.glob("rec-*.json"))) > n:
                raise OSError(errno.EIO, "x")
            return real(p)
        ev = self.ev(rs.att("backup-proof"))
        with patch.object(sr, "fsync_dir", sick), patch.object(sr, "retry_wait", lambda s: True), patch.object(sr, "open_blockers", lambda n: []):
            code, lines = screen_of(lambda: self.call("close", "backup-proof", "--result", "PASS", "--evidence", ev))
        self.assertEqual(code, "PASS_COMMITTED_THEN_OSError")
        self.assertEqual(lines, [{"what_came_after": "an error of the disk or the system"}, {"the_step_is_closed": "it is closed PASS and stays so: do not give this command again. status --run <run> shows what comes next"}, {"this_command": "the step IS closed PASS and stays so"}])

    def test_nothing_and_not_known(self):
        self.begun("backup-proof")
        for argv, did in ((("begin", "routing"), "it recorded nothing: no step was begun or closed by it"), (("init",), None)):
            code, lines = screen_of(lambda argv=argv: self.call(*argv))
            self.assertIsNotNone(code)
            self.assertEqual(next((x["this_command"] for x in lines if "this_command" in x), None), did, argv)

    def test_one_failed_look_at_the_registry(self):
        """rt-blackout r1: "put the whole directory back" was said for one EIO; obeyed with a copy of an hour ago, the run was lost."""
        self.begun("backup-proof")
        real, hit = os.listdir, []

        def listing(p, *a, **k):
            if not hit and str(p).endswith(sr.REGISTRY_NAME):
                hit.append(1)
                raise OSError(errno.EIO, "x")
            return real(p, *a, **k)
        with patch.object(os, "listdir", listing), patch.object(sr, "open_blockers", lambda n: []):
            code, lines = screen_of(lambda: self.call("begin", "backup-proof"))
        self.assertEqual((code, len(hit)), ("EVIDENCE_REGISTRY_UNREADABLE:OSError", 1))
        self.assertIn("move nothing there and exchange nothing. G" + SAME, lines[0]["how"])
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(screen_of(lambda: self.call("begin", "backup-proof")), (None, []))

    def test_who_stopped_it(self):
        """rt-inquisitor p76: three causes, one answer."""
        for how in ("STOP_SEEN", "STOP_COMMAND", "OPERATOR_FAIL"):
            self.begun("backup-proof")
            if how == "STOP_SEEN":
                (self.run / "STOP").write_text("")
            elif how == "STOP_COMMAND":
                self.assertEqual(sr.main(["stop", "--run", str(self.run)]), 0)
            else:
                rs.chain_begin(self.run, self.plan, "backup-proof")
                with patch.object(sr, "open_blockers", lambda n: []), contextlib.redirect_stdout(io.StringIO()):
                    self.call("close", "backup-proof", "--result", "FAIL")
            code, lines = screen_of(lambda: self.call("begin", "backup-proof"))
            self.assertRegex(code, "^RUN_STOPPED")
            self.assertIn("stopped_because", lines[0]["how"])
            self.assertRegex(sr.status(self.run)["stopped_because"], r"\(%s\), at " % how)
        self.begun("backup-proof")
        self.assertNotIn("stopped_because", sr.status(self.run))
        self.assertTrue(sr.why_stopped([], self.run, None).startswith("not written down"))


class OneCodeTwoMeanings(operator.Sitting):
    def up_to(self, last, **life):
        self.begin_a_sitting(**life)
        self.assertIsNone(self.command("init"))
        for step in operator.STEPS[:operator.STEPS.index(last)]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def said(self, *argv):
        sr._reset_snapshot()
        with rs.before_the_merge() if not self.merged else contextlib.nullcontext():
            return screen_of(lambda: sr.main([*argv, "--run", str(self.run), "--plan", str(self.plan)]))

    def test_at_the_repoint_and_at_the_close_of_the_convergence(self):
        repoint, step = "production-branch-repoint", "closed-configuration"
        self.up_to(repoint)
        # HELD typed wrongly is no reason to look for a password
        files = [a for o, x in self.files(repoint) for a in (o, self.ev(x))]

        def typed(phrase):
            if phrase.startswith("HELD"):
                raise sr.Refused("NOT_APPROVED")
        with patch.object(sr, "confirm", typed):
            code, lines = self.said("begin", repoint, *files)
        self.assertRegex(code, "^CUSTODY_NOT_CONFIRMED:")
        self.assertEqual(lines[0]["the_question"], "the answer was not the words of the question, so it counts as no")
        self.assertIn("if you have this value at hand: the same command", lines[0]["how"])
        for s in operator.STEPS[operator.STEPS.index(repoint):operator.STEPS.index("new-resources")]:
            self.assertIsNone(self.begin(s, self.files(s)), s)
            self.assertIsNone(self.close(s, self.close_file(s)), s)
        # a step that changes nothing asks for no commit
        self.assertIsNone(self.begin("new-resources", self.files("new-resources")))
        good = self.close_file("new-resources")
        code, lines = self.said("close", "new-resources", "--result", "PASS", "--evidence", self.ev(operator.in_export("finance", lambda x: x["variableNames"].append("DEBUG"))(good, self)))
        self.assertRegex(code, "^ADOPT_INCOMPLETE:")
        self.assertIn("this step changes nothing on Railway", lines[0]["how"])
        code, lines = self.said("close", "new-resources", "--result", "PASS", "--evidence", self.ev({**good, "captured_at": h.moved(good["captured_at"], -8 * 3600)}))
        self.assertRegex(code, "^BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:")
        self.assertIn("in UTC with a Z at the end, not the time of Los Angeles", lines[0]["how"])
        self.assertIsNone(self.close("new-resources", good))
        # staged at its begin: whose it is, nobody knows
        files = self.files(step)
        bad = [(o, json.loads(json.dumps(x))) for o, x in files]
        bad[0][1]["environment"]["staged"] = True
        code, lines = self.said("begin", step, *[a for o, x in bad for a in (o, self.ev(x))])
        self.assertRegex(code, "BASELINE_STAGED$")
        self.assertIn("commit nothing, discard nothing", lines[0]["how"])
        # the step's own change, not committed yet
        self.assertIsNone(self.begin(step, files))
        good = self.close_file(step)
        bad = json.loads(json.dumps(good))
        bad["converged_export"]["environment"]["staged"] = True
        code, lines = self.said("close", step, "--result", "PASS", "--evidence", self.ev(bad))
        self.assertEqual(code, "BASELINE_STAGED")
        self.assertIn("if they are the changes of this step, they must be committed", lines[0]["how"])
        self.assertIn("commit nothing, discard nothing", c.how_of("BASELINE_STAGED"))  # everywhere else
        code, lines = self.said("close", step, "--result", "PASS", "--evidence", self.ev({**good, "backup_first_due_utc_seconds": 7}))
        self.assertEqual(code, "FIRST_DUE_INVALID")
        self.assertIn("set BACKUP_FIRST_DUE_UTC_SECONDS=", lines[0]["how"])
        self.assertNotIn("anew", c.how_of("FIRST_DUE_INVALID"))  # at schedule-activation it is armed already
        # committed_at was forgotten: one line says where it is found, and it is no deployment
        code, lines = self.said("close", step, "--result", "PASS", "--evidence", self.ev({k: v for k, v in good.items() if k != "committed_at"}))
        self.assertEqual((code, [list(x) for x in lines]), ("COMMITTED_AT_REQUIRED", [["how"], ["this_command"]]))
        self.assertIsNone(self.close(step, good))

    def test_a_crash_of_a_deployment_that_was_there(self):
        """rt-inquisitor p75: "deploy it once more" gives a healthy deployment, and no crash."""
        step = "crash-notification"
        self.up_to(step)
        old = dict(self.production.services["backup-trigger"]["latestDeployment"])
        self.assertIsNone(self.begin(step, self.files(step)))
        good = self.close_file(step)
        code, lines = self.said("close", step, "--result", "PASS", "--evidence", self.ev({**good, "deployment_id": old["id"], "deployment_created_at": old["at"]}))
        self.assertRegex(code, "^READBACK_REPLAYED:backup-trigger:")
        self.assertEqual([list(x) for x in lines], [["how"], ["this_command"]])
        self.assertIn("make the approved crash once more", lines[0]["how"])
        self.assertIsNone(self.close(step, good))


class TheOtherPrograms(unittest.TestCase):
    def program(self, name, *argv, home=None):
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([sys.executable, "-I", "-B", "-P", str(GATE5 / (name + ".py")), *argv], capture_output=True, timeout=60, env={"HOME": home or t, "PATH": os.environ["PATH"]})
        return r.returncode, r.stdout.decode(), r.stderr.decode()

    def test_the_file_of_the_capacity_step_is_taken_as_it_is(self):
        """rt-nemesis capacity_file, rt-gremlin next_step: the step says "run it on the file", and it answered the same word to everything."""
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        good = {"measured_at": now, "stores": {m: {"source_bytes": 1000, "source_files": 2, "available_bytes": 2 ** 32} for m in ("ledger", "legal", "compliance", "finance", "seo")}}
        whole = {**good, "portal_health_read_from": "https://a.example.com/health", "end_state_export": {"x": ["y" * 100] * 1000}}
        with tempfile.TemporaryDirectory() as t:
            f = Path(t, "m.json")
            for what, text, refusal in (("alone", json.dumps(good), None), ("the close file", json.dumps(whole), None), ("too old", json.dumps({**good, "measured_at": "2026-12-20T00:00:00Z"}), "CAPACITY_FRESH_MEASUREMENT_REQUIRED"),
                                        ("another way to write a time", json.dumps({**good, "measured_at": now.replace("T", " ")}), "CAPACITY_MEASURED_AT_NOT_CANONICAL"),
                                        ("no time", json.dumps({"stores": good["stores"]}), "CAPACITY_MEASUREMENT_SCHEMA"), ("a key more", json.dumps({**good, "x": 1}), "CAPACITY_MEASUREMENT_SCHEMA"),
                                        ("a list", "[]", "EVIDENCE_NOT_AN_OBJECT"), ("cut", json.dumps(good)[:-3], "EVIDENCE_MALFORMED"), ("twice", '{"stores": 1, "stores": 1}', "EVIDENCE_DUPLICATE_KEY"),
                                        ("large", " " * 2_000_001, "EVIDENCE_TOO_LARGE"), ("none", None, "EVIDENCE_UNREADABLE")):
                f.unlink(missing_ok=True) if text is None else f.write_text(text)
                rc, out, err = self.program("capacity_report", str(f))
                said = json.loads(out)
                self.assertEqual((rc, said["refusal"], err), (0 if refusal is None else 2, refusal, ""), what)
                if refusal:
                    self.assertEqual(said["ways_out"], [{"how": c.how_of(refusal)}], what)

    def test_the_readback_says_what_to_do_and_shows_an_argument_clean(self):
        rc, out, err = self.program("converged_values_readback", "--plan", "/no/such", "--out", "/x")
        self.assertEqual((rc, json.loads(err.splitlines()[0]), err.splitlines()[-1]), (2, {"how": c.how_of("OUT_MUST_BE_PRIVATE")}, "STOP: OUT_MUST_BE_PRIVATE"))  # round 28: before any file is read
        for name, argv in (("converged_values_readback", ("--plan", "/x", "--out", "/y")), ("capacity_report", ("/x",))):
            rc, out, err = self.program(name, *argv, "\x1b[2Jhello")
            self.assertEqual((rc, "\x1b" in err, "\\x1b[2Jhello" in err), (2, False, True), name)

    def test_a_byte_order_mark_and_the_one_field_written_by_hand(self):
        base = rs.live_shape_export("sitting", captured=rs.captured_at(-5))[0]
        ld = {"id": "0c0c0c0c-1234-4234-8234-0123456789ab", "at": "2026-12-20T10:00:00Z", "status": "FAILED", "log_ends_at": "config.load\n"}
        next(s for s in base["services"] if s["service"]["name"] == "compliance")["latestDeployment"] = ld
        with tempfile.TemporaryDirectory() as t:
            home = Path(t).resolve()
            (home / ".codex/private").mkdir(parents=True)
            for data, says in ((b"\xef\xbb\xbf" + json.dumps(base).encode(), "a byte order mark"), (json.dumps(base).encode(), 'must be "config.load" exactly like that')):
                (home / "b.json").write_bytes(data)
                rc, _, err = self.program("freeze_plan", str(home / "b.json"), str(home / ".codex/private/p.json"), "--reviewed-head", "a" * 40, home=str(home))
                self.assertEqual((rc, says in json.loads(err.splitlines()[0])["how"]), (2, True), err)

    def test_a_slip_in_a_path_is_said_as_one(self):
        with tempfile.TemporaryDirectory() as t:
            private = Path(t).resolve() / ".codex/private"
            private.mkdir(parents=True)
            Path(t, "a.json").write_text("{}")
            for program, first in (("freeze_plan", (t + "/a.json",)), ("writer_binding", (t + "/a.json",) * 3)):
                more = ("--reviewed-head", "a" * 40) if program == "freeze_plan" else ()
                for out, code in ((private / "sittign/x.json", "OUT_FOLDER_IS_NOT_THERE"), (private / ("x" * 300), "OUT_NAME_TOO_LONG")):
                    rc, _, err = self.program(program, *first, str(out), *more, home=str(Path(t).resolve()))
                    self.assertEqual((rc, json.loads(err.splitlines()[0])["how"], code in err.splitlines()[-1]), (2, c.how_of(code), True), err)


class SettingUpTheAdmissionRun(T.Base):
    def test_its_own_directory_as_sitting_1(self):
        """rt-nemesis admission_setup: the command waited for its own lock, and said that another one holds it."""
        with patch.object(sr, "open_run", lambda *a, **k: (None, {"kind": "admission"}, "x", {})), patch.object(sr, "plan_pinned", lambda f: None):
            self.run.mkdir(mode=0o700, exist_ok=True)
            code, lines = screen_of(lambda: sr.init(sr.run_dir(str(self.run)), "x", str(self.run)))
        self.assertEqual((code, lines), ("SITTING1_IS_THIS_RUN", [{"how": c.how_of("SITTING1_IS_THIS_RUN")}]))
        self.assertIn("Do not leave --sitting1 out here", c.how_of("SITTING1_ONLY_FOR_ADMISSION_RUN"))


for _c in (WhatTheCommandDid, OneCodeTwoMeanings, SettingUpTheAdmissionRun):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c

if __name__ == "__main__":
    unittest.main()
