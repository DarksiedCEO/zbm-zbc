"""Round 26: one table judges a row of the guard (status word x place), and the file is judged in one order. The real begin of both guarded steps; synthetic data only."""
import contextlib
import errno
import hashlib
import io
import itertools
import json
import os
import signal
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import freeze_plan  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18b as r18b  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402

RAN, USED = "COMPLIANCE_STARTED_PAST_CONFIG_LOAD", "RAILWAY_CONFIG_APPLY_USED"
SAY_RAN, SAY_USED = "COMPLIANCE RAN PAST CONFIG.LOAD", "RAILWAY CONFIG APPLY WAS USED"
ASKED = "THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED"
UNKNOWN = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"
WAIT = "COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN"
PAST = "past config.load"

# Written by hand from the approved rule, not read from the runner. Columns: config.load, never started, "", past config.load. C clean, W wait, A asked, U unknown.
WANT = {"SUCCESS": "WUWA", "SLEEPING": "WUWA", "BUILDING": "WWWA", "DEPLOYING": "WWWA", "INITIALIZING": "WWWA", "QUEUED": "WWWA", "WAITING": "WWWA", "REMOVING": "WWWA",
        "CRASHED": "CUUA", "FAILED": "CCUA", "REMOVED": "CCUA", "SKIPPED": "UCUA", "NEEDS_APPROVAL": "UCUA", "CRASH": "UUUA", "Crashed": "UUUA", "": "UUUA"}
PLACES = ("config.load", "never started", "", PAST)
OTHER_PLACES = ("listener", "not started", "config load", "at config.load", "config.load()", "Config.Load", "config.load ", "never\u00a0started", "x" * 201, "Past config.load")
MEANS = {"C": None, "W": WAIT, "A": ASKED, "U": UNKNOWN}


def row(status, place="config.load"):
    return {"deployment_status": status, "stopped_at": place}


def one_a_line(screen, whose):
    """The doubts a begin or a close shows, one line each, behind the line that counts them."""
    lines = screen.splitlines()
    at = next(i for i, x in enumerate(lines) if x.startswith('{"%s": ' % whose))
    return [json.loads(x) for x in lines[at + 1:at + 1 + json.loads(lines[at])["the_newest_first"]]]


class Judge(r19f.Files):
    def give(self, step, file, answer="no"):
        """begin with this guard (an object, or bytes). Leaves .screen (before and after), .questions, .lines. Returns the refusal or None."""
        out, self.questions, no = io.StringIO(), [], None
        if isinstance(file, bytes):
            path = self.root / "given.json"
            path.write_bytes(file)
            self.path = str(path)
        else:
            self.path = self.ev(file)

        def ask(prompt):
            if prompt.startswith("Chain head"):
                return prompt.split('"')[1]
            self.questions.append(prompt)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        with contextlib.redirect_stdout(out), patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "ask", ask):
            try:
                sr.main(["begin", step, "--run", str(self.run), "--plan", str(self.plan), "--evidence", self.path, "--production-export", self.ev(self.export)])
            except sr.Refused as e:
                no = e
        self.before = out.getvalue()
        self.lines = cp.screen(str(no), getattr(no, "more", ()), getattr(no, "stands", None)) if no else []
        self.screen = self.before + "".join(json.dumps(x) for x in self.lines)
        return str(no) if no else None

    def anew(self, step):
        """Another project: a one-time step can be begun once."""
        rs.restart(self)
        self.at(step)

    def of(self, *rows, **more):
        return {**self.guard, "compliance_deployments": list(rows), **more}

    def files_of_doubts(self):
        return sorted(self.run.glob("guard-doubt-*"))

    def kept(self):
        return "".join(p.read_text() for p in self.files_of_doubts()) + json.dumps(sr.status(self.run))

    def shown(self):
        return json.loads(self.before)["the_file_says"]

    def asks_what_matters_first(self):
        """No word that would be a good row stands on the screen before the one question."""
        text = "\n".join(json.dumps(x) for x in self.lines)
        asked = text.index("Did it run past config.load? Then write exactly: past config.load. If you do not know, look at its log on Railway. If you still cannot tell, call the coordinator")
        for good in ("never started", '\\"config.load\\"', '"config.load"'):
            self.assertGreater(text.find(good) if good in text else asked + 1, asked, good)

    def one_unjudged(self, step, why, rows):
        """The only record: of its own kind, with nothing of the file but its sha256."""
        said = sr.status(self.run)["guard_doubts"]
        self.assertEqual([(x["kind"], x["step"], x["why"], x["the_file_says"], x["facts"], x["file_sha256"]) for x in said], [("UNJUDGED", step, why, rows, [], hashlib.sha256(Path(self.path).read_bytes()).hexdigest())])

    # ---- the table
    def test_every_status_word_at_every_place(self):
        self.assertEqual(set(freeze_plan.DEPLOYMENT_STATUSES), set(WANT) - {"CRASH", "Crashed", ""})
        for step in self.STEPS:
            self.at(step)
            for status, means in WANT.items():
                for place, m in zip(PLACES, means, strict=True):
                    got = self.give(step, self.of(row(status, place), row("CRASHED")))
                    self.assertEqual((got, len(self.questions)), (MEANS[m], int(m == "A")), (step, status, place))
                    if m == "C":
                        self.assertEqual(self.status_of(step), "UNKNOWN")
                        self.anew(step)
                    else:
                        self.assertOpen(step, True, (status, place))

    def test_any_other_place_is_unknown_beside_every_word(self):
        for step in self.STEPS:
            self.at(step)
            for status, place in itertools.product(("SUCCESS", "DEPLOYING", "CRASHED", "FAILED", "SKIPPED"), OTHER_PLACES):
                self.assertEqual((self.give(step, self.of(row("CRASHED"), row(status, place))), self.questions), (UNKNOWN, []), (step, status, place))
            self.assertOpen(step, True, "")
            self.assertEqual({x["kind"] for x in sr.status(self.run)["guard_doubts"]}, {"UNJUDGED"})

    def test_the_refusal_names_the_row_and_the_accepted_words(self):
        step = self.STEPS[0]
        self.at(step)
        self.give(step, self.of(row("CRASHED"), row("SKIPPED", ""), row("CRASHED", "x" * 201), row("Crashed"), row("CRASHED", "config.load\u00a0")))
        self.assertEqual([x["row"] for x in self.lines if "row" in x], [2, 3, 4, 5])
        self.asks_what_matters_first()
        for word in ("never started", PAST, "NEEDS_APPROVAL", "a text of 201 characters that is not shown", 'exactly \\"CRASHED\\"', "invisible"):
            self.assertIn(word, self.screen)
        skipped = next(x for x in self.lines if x.get("row") == 2)
        self.assertEqual(skipped["accepted_beside_this_status"], [PAST, "never started"])
        self.assertNotIn("xxx", self.screen)

    def test_no_row_is_left_out_in_silence(self):
        step = self.STEPS[0]
        self.at(step)
        self.give(step, self.of(*[row("CRASHED", "")] * 200))
        self.assertEqual(sum("row" in x for x in self.lines) + next(x["lines_not_shown"] for x in self.lines if "lines_not_shown" in x), 200)

    def test_wait_says_when(self):
        for step in self.STEPS:
            self.at(step)
            for word in ("SUCCESS", "REMOVING", "BUILDING"):
                self.assertEqual(self.give(step, self.of(row(word), row("CRASHED"))), WAIT)
                self.assertIn("in 5 minutes", self.screen)
                self.assertNotIn("Type exactly", self.screen)
            self.assertIsNone(self.give(step, self.of(row("CRASHED"), row("CRASHED"))))  # and then the same run goes on

    def test_a_character_nobody_sees(self):
        for step in self.STEPS:
            self.at(step)
            for place in ("config.load\u200b", "\u2060never started", PAST + "\u00ad"):
                self.assertEqual((self.give(step, self.of(row("CRASHED", place))), self.questions), ("EVIDENCE_BAD_CHARACTER", []))
                self.assertIn("nobody sees", self.screen)

    # ---- the question
    def test_both_facts_are_asked_and_either_phrase_ends_it(self):
        for step in self.STEPS:
            for phrase, fact in ((SAY_RAN, RAN), (SAY_USED, USED)):
                self.at(step)
                self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), railway_config_apply_used=True), phrase), fact)
                self.assertEqual(len(self.questions), 1)
                self.assertIn(SAY_RAN, self.questions[0])
                self.assertIn(SAY_USED, self.questions[0])
                self.assertEqual(json.loads(self.files_of_doubts()[0].read_text())["facts"], [USED, RAN])
                self.assertOpen(step, False, phrase)

    def test_the_phrase_of_a_fact_the_file_does_not_state(self):
        for step in self.STEPS:
            self.at(step)
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST)), SAY_USED), ASKED)
            self.assertEqual(self.give(step, self.of(row("CRASHED"), railway_config_apply_used=True), SAY_RAN), ASKED)
            self.assertOpen(step, True, "")

    def test_the_judged_row_is_shown_and_kept_first(self):
        for step, n in itertools.product(self.STEPS, (1, 9, 10, 30, 300)):
            self.at(step)
            self.assertEqual(self.give(step, self.of(*[row("CRASHED")] * n, row("SUCCESS", PAST))), ASKED)
            says = self.shown()
            self.assertEqual(says[1], {"row": n + 1, "deployment_status": "SUCCESS", "stopped_at": PAST})
            self.assertEqual(json.loads(self.files_of_doubts()[0].read_text())["the_file_says"], says)
            self.assertEqual(sr.status(self.run)["guard_doubts"][0]["the_file_says"], says)
            left = says[-1].get("rows_not_shown", 0)
            self.assertEqual(sum("row" in x for x in says) + left, n + 1)
        self.at(step)
        self.give(step, self.of(*[row("SUCCESS", PAST)] * 25, railway_config_apply_used=True))
        self.assertEqual(self.shown()[0], {"railway_config_apply_used": True})
        self.assertEqual(self.shown()[-1], {"rows_not_shown": 5, "of_these_past_config.load": 5})

    def test_no_sentence_orders_the_phrase(self):
        step = self.STEPS[0]
        self.at(step)
        self.give(step, self.of(row("CRASHED", PAST)))
        after = json.dumps(self.lines)
        self.assertNotIn(SAY_RAN, after)
        self.assertNotIn("phrase", after)
        self.assertNotIn(SAY_RAN, self.before)
        self.assertIn("contact the coordinator", after)

    def test_a_phrase_nearly_right(self):
        step = self.STEPS[0]
        self.at(step)
        for typed, near in ((SAY_RAN.lower(), True), (SAY_RAN + ".", True), (SAY_RAN[:-1], True), ("no", False), ("", False), ("I saw SUCCESS", False)):
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST)), typed), ASKED)
            self.assertEqual("not exactly" in self.screen, near, typed)
        self.assertOpen(step, True, "")

    def test_he_is_sent_to_what_the_doubt_is_about(self):
        step = self.STEPS[0]
        self.at(step)
        self.give(step, self.of(row("CRASHED"), railway_config_apply_used=True))
        look = json.dumps([x["look_at"] for x in self.lines if "look_at" in x])
        self.assertIn("railway config apply", look)
        self.assertNotIn("deployment of Compliance", look)

    def test_the_next_begin_shows_the_doubt_and_its_words(self):
        """MUT-3, MUT-4: what the file said stands in the question, in the record and on the screen of the next begin, before anything is typed there."""
        for step in self.STEPS:
            self.at(step)
            self.assertEqual(self.give(step, self.of(row("CRASHED"), row("SUCCESS", PAST), railway_config_apply_used=True)), ASKED)
            words = [{"railway_config_apply_used": True}, {"row": 2, "deployment_status": "SUCCESS", "stopped_at": PAST}, {"row": 1, "deployment_status": "CRASHED", "stopped_at": "config.load"}]
            self.assertEqual((self.shown(), json.loads(self.files_of_doubts()[0].read_text())["the_file_says"]), (words, words))
            self.assertIsNone(self.give(step, self.guard))
            self.assertEqual([(x["n"], x["facts"]) for x in one_a_line(self.before, "doubts_of_this_run")], [(1, [USED, RAN])])  # round 27: one line here, the words whole in status
            self.assertEqual([x["the_file_says"] for x in sr.status(self.run)["guard_doubts"]], [words])

    def test_a_real_ctrl_c_at_the_question(self):
        """MUT-5: a signal of the system while the question waits, no exception raised by hand."""
        step = self.STEPS[0]
        self.at(step)
        waited = []

        def ask(prompt):
            os.kill(os.getpid(), signal.SIGINT)
            waited.append(1)  # reached only where the signal does not arrive
            return "no"
        with patch.object(sr, "ask", ask):
            got = self.begin_step(step, self.ev(self.of(row("CRASHED", PAST))), self.ev(self.export))
        self.assertEqual((got, waited), ("INTERRUPTED_NOTHING_BEGUN", []))
        self.assertOpen(step, True, "")
        self.assertEqual(len(self.files_of_doubts()), 1)

    def test_the_note_says_which_never_started(self):
        """MUT-7: on the screen and in the signed record."""
        for step in self.STEPS:
            self.at(step)
            self.assertIsNone(self.give(step, self.of(row("FAILED", "never started"), row("CRASHED"))))
            note = json.loads(sorted(self.run.glob("rec-*.json"))[-1].read_text())["note"]
            for text in (note, self.before):
                self.assertIn("2 deployment(s), 1 stopped at config.load, 1 never started", text)
                self.assertNotIn("each stopped", text)

    # ---- the order: size, clean UTF-8, secret scan, form
    def test_a_file_that_is_no_clean_text(self):
        for step in self.STEPS:
            self.at(step)
            text = json.dumps(self.of(row("CRASHED", PAST), railway_config_apply_used=True), indent=1)
            for data, code in ((("from Railway \u2013\n" + text).encode("cp1252"), "EVIDENCE_NOT_UTF8"), (text.encode("utf-16-le"), "EVIDENCE_NOT_UTF8"), (text.encode("utf-16"), "EVIDENCE_NOT_UTF8"),
                               (text.encode() + b"\0", "EVIDENCE_NOT_UTF8"), (b"\xef\xbb\xbf" + text.encode(), "EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE"),
                               (text[:-3].encode(), "EVIDENCE_MALFORMED"), (b"\xff\xfe\x00\x81" * 9, "EVIDENCE_NOT_UTF8")):
                for answer in (SAY_RAN, SAY_USED):
                    self.assertEqual((self.give(step, data, answer), self.questions), (code, []), (step, data[:20]))
                self.assertIn("no row of this file was looked at", self.screen)
            self.assertEqual({x["kind"] for x in sr.status(self.run)["guard_doubts"]}, {"UNJUDGED"})
            self.assertOpen(step, True, "")
            self.assertIsNone(self.give(step, self.guard))

    def test_a_secret_is_never_shown_or_kept(self):
        word = "S3cr3t" + "Pw0rd" + "S3cr3t"
        line = "could not connect to postgres://app:" + word + "@db.internal:5432/x"
        for step in self.STEPS:
            self.at(step)
            for guard in (self.of(row("CRASHED"), row("CRASHED", line)), self.of(row(line, PAST)), self.of(row("CRASHED", PAST), row("CRASHED", line), railway_config_apply_used=True), self.of(row("CRASHED"), note=line)):
                for data in (json.dumps(guard).encode(), json.dumps(guard)[:-2].encode()):
                    self.assertEqual((self.give(step, data), self.questions), ("EVIDENCE_MAY_CONTAIN_SECRET", []))
                    self.assertNotIn(word, self.screen + self.kept())
            self.assertEqual({x["kind"] for x in sr.status(self.run)["guard_doubts"]}, {"UNJUDGED"})
            self.give(step, self.of(row("CRASHED"), row("CRASHED", line)))
            self.assertIn("row 2 of compliance_deployments", self.screen)

    def test_a_word_outside_the_lists_is_never_shown_or_kept(self):
        step = self.STEPS[0]
        self.at(step)
        self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), row("hunter2", "tiger7"))), ASKED)
        self.assertEqual(self.give(step, self.of(row("CRASHED"), row("hunter2", "tiger7"))), UNKNOWN)
        self.assertNotIn("hunter2", self.screen + self.kept())
        self.assertNotIn("tiger7", self.screen + self.kept())
        self.assertIn("a text of 7 characters that is not shown", self.kept())

    def test_a_wrong_form_is_not_asked_about_and_the_fact_is_not_lost(self):
        for step in self.STEPS:
            self.at(step)
            for more in ({"hunter2": 1}, {"captured_at": "today"}):
                self.assertEqual((self.give(step, self.of(row("CRASHED"), row("CRASHED", PAST), **more), SAY_RAN), self.questions), (UNKNOWN, []))
                self.assertIn('"in_rows": [2], "rows_in_all": 1', self.screen)
                self.assertNotIn("hunter2", self.screen + self.kept())
                self.asks_what_matters_first()
                self.assertEqual(sr.status(self.run)["guard_doubts"][-1]["the_file_says"], [{"row": 2, "judged": "no", "stopped_at": PAST}])
            self.assertOpen(step, True, "")

    def test_the_file_is_read_once(self):
        step, real, reads = self.STEPS[0], sr.bounded_read, []
        self.at(step)

        def reading(p, limit, code):
            data = real(p, limit, code)
            if str(p) == self.path:
                reads.append(1)
                Path(p).write_text(json.dumps(self.of(row("CRASHED", PAST))))  # somebody writes to it right after
            return data
        with patch.object(sr, "bounded_read", reading):
            self.assertIsNone(self.give(step, self.guard))
        self.assertEqual(len(reads), 1)
        record = json.loads(sorted(self.run.glob("rec-*.json"))[-1].read_text())
        self.assertEqual((record["step"], record["evidence_sha256"]), (step, sr.evidence_identity(json.loads(json.dumps(self.guard)))))

    # ---- a file that nobody could judge
    def test_a_true_word_that_is_not_accepted_leaves_a_trace(self):
        """The coordinator's case: "listener" was true. The corrected, clean file comes next, and still shows it."""
        for step in self.STEPS:
            self.at(step)
            bad = self.of(row("CRASHED"), row("CRASHED", "listener"))
            self.assertEqual(self.give(step, bad), UNKNOWN)
            self.one_unjudged(step, UNKNOWN, [{"row": 2, "judged": "no"}])
            self.assertNotIn("listener", self.screen + self.kept())
            self.assertIn("guard-doubt-0001.json", self.screen)
            for _ in range(3):  # the same bytes: one record
                self.give(step, Path(self.path).read_bytes())
            self.assertEqual(len(self.files_of_doubts()), 1)
            self.assertIsNone(self.give(step, self.guard))
            self.assertEqual([x["kind"] for x in one_a_line(self.before, "doubts_of_this_run")], ["UNJUDGED"])

    def test_every_file_that_cannot_be_judged_leaves_one(self):
        for step in self.STEPS:
            self.at(step)
            text = json.dumps(self.guard)
            other = {**self.guard, "staged_on_compliance": {}, "unrelated_staged_changes": 0} if step == "secret-commit" else None
            for data, why in ((text[:-3].encode(), "EVIDENCE_MALFORMED"), (text.encode("utf-16"), "EVIDENCE_NOT_UTF8"), (b"\xef\xbb\xbf" + text.encode(), "EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE"),
                              (json.dumps({**self.guard, "x": "ghp_" + "a1" * 18}).encode(), "EVIDENCE_MAY_CONTAIN_SECRET"), (json.dumps({**self.guard, "x": 1}).encode(), UNKNOWN),
                              *([(json.dumps(other).encode(), "THIS_IS_THE_GUARD_OF_compliance-commission:NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP")] if other else [])):
                self.at(step)
                self.assertEqual(self.give(step, data), why)
                self.one_unjudged(step, why, [])

    def test_a_wait_and_another_file_leave_none(self):
        for step in self.STEPS:
            self.at(step)
            self.assertEqual(self.give(step, self.of(row("SUCCESS"))), WAIT)
            self.assertEqual(self.give(step, self.export), r19f.NO_GUARD)
            for own in (self.plan, self.run / "manifest.json", sorted(self.run.glob("rec-*.json"))[0]):
                self.assertEqual(self.give(step, own.read_bytes()), "THIS_IS_A_FILE_OF_THE_RUNNER")
            self.assertEqual(self.files_of_doubts(), [])

    def test_their_number_is_bounded_and_a_fact_is_still_kept(self):
        step = self.STEPS[0]
        self.at(step)
        with patch.object(sr, "MOST_UNJUDGED", 3):
            for n in range(5):
                self.assertEqual(self.give(step, self.of(row("CRASHED", "x" * (n + 1)))), UNKNOWN)
                self.assertEqual("TOO_MANY_FILES_THAT_COULD_NOT_BE_JUDGED" in self.screen, n >= 3)
            self.assertEqual(len(self.files_of_doubts()), 3)
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST))), ASKED)
        self.assertEqual([x["kind"] for x in sr.status(self.run)["guard_doubts"]], ["UNJUDGED"] * 3 + ["ASKED"])

    def test_the_record_cannot_be_written(self):
        step = self.STEPS[0]
        self.at(step)
        with patch.object(sr, "_tmp_with", side_effect=OSError(errno.ENOSPC, "x")):
            self.assertEqual(self.give(step, self.of(row("CRASHED", "listener"))), UNKNOWN)  # the refusal is the same, and it says so
        self.assertIn("could_not_be_recorded", self.screen)
        self.assertEqual(self.files_of_doubts(), [])

    def test_an_older_guard_after_one_that_could_not_be_judged(self):
        step = self.STEPS[0]
        self.at(step)
        at = lambda s: (sr.dt.datetime.now(sr.dt.timezone.utc) + sr.dt.timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        self.give(step, self.of(row("CRASHED", "listener"), captured_at=at(-1)))
        self.assertEqual(self.give(step, {**self.guard, "captured_at": at(-90)}), "GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN")

    # ---- the doubt file
    def test_a_full_disk(self):
        step, real = self.STEPS[0], os.write
        self.at(step)

        def full(fd, data):
            if "doubt-" in os.readlink("/proc/self/fd/%d" % fd):
                real(fd, bytes(data[:7]))
                raise OSError(errno.ENOSPC, "x")
            return real(fd, data)
        names = sorted(os.listdir(self.run))
        for _ in range(3):
            with patch.object(os, "write", full):
                got = self.give(step, self.of(row("CRASHED", PAST)), SAY_RAN)
            self.assertEqual((got, self.questions), ("THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:OSError", []))
            self.assertIn(RAN, self.screen)
        self.assertEqual(sorted(os.listdir(self.run)), names)
        self.assertEqual(self.give(step, self.of(row("CRASHED", PAST))), ASKED)
        self.assertEqual([p.name for p in self.files_of_doubts()], ["guard-doubt-0001.json"])

    def test_a_kill_before_the_doubt_has_its_name(self):
        step = self.STEPS[0]
        self.at(step)
        (self.run / (".doubt-" + "0" * 32)).write_text("{")
        st = sr.status(self.run)
        self.assertEqual((st["stopped"], st["chain"], st.get("guard_doubts")), (False, "VALID", None))
        self.assertIsNone(self.give(step, self.guard))

    def test_the_numbers_end(self):
        step = self.STEPS[0]
        self.at(step)
        (self.run / "guard-doubt-9999.json").write_text("{}")
        names = sorted(os.listdir(self.run))
        got = self.give(step, self.of(row("CRASHED", PAST)), SAY_RAN)
        self.assertEqual((got, self.questions), ("THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:NO_NUMBER_IS_LEFT", []))
        self.assertEqual(sorted(os.listdir(self.run)), names)

    def test_files_that_are_no_doubt(self):
        step = self.STEPS[0]
        self.at(step)
        self.give(step, self.of(row("CRASHED", PAST)))
        good = json.loads(self.files_of_doubts()[0].read_text())
        key = sr.keystore().get_key(good["run_id"])

        def signed(**k):
            r = {a: b for a, b in {**good, **k}.items() if a != "hmac" and b is not None}
            return json.dumps({**r, "hmac": sr.mac(key, r)})
        record = sorted(self.run.glob("rec-*.json"))[-1].read_text()
        files = {2: record, 3: "", 4: "{", 5: "[]", 6: signed(n=6, schema="gate5-guard-doubt-v1"), 7: signed(n=1), 8: signed(n=8, step="merge"), 9: signed(n=9, facts=[]), 10: signed(n=10, facts=None), 17: signed(n=17, kind="UNJUDGED"), 18: signed(n=18, kind="x"), 19: signed(n=19, kind="UNJUDGED", facts=[]),
                 11: signed(n=11, facts=["x"]), 12: signed(n=12, step=["x"]), 13: signed(n=13, guard_captured_at="x"), 14: signed(n=14, facts=[["x"]]), 15: json.dumps({**good, "n": 15}), 16: signed(n=16)}
        for n, text in files.items():
            (self.run / ("guard-doubt-%04d.json" % n)).write_text(text)
        (self.run / "guard-doubt-0020.json").symlink_to("/nowhere")
        said = sr.status(self.run)["guard_doubts"]
        self.assertEqual([x.get("not_proven") for x in said], [None, "it is not as this run wrote it", "it is empty", *["it is not as this run wrote it"] * 12, None, None, "it is not as this run wrote it", None, "it is not as this run wrote it"])
        self.assertIs(sr.status(self.run)["stopped"], False)

    def test_a_guard_older_than_a_doubt(self):
        for step in self.STEPS:
            self.at(step)
            now = sr.dt.datetime.now(sr.dt.timezone.utc)
            at = lambda s: (now + sr.dt.timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
            read_at = at(-1)
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), captured_at=read_at)), ASKED)
            self.assertEqual(json.loads(self.files_of_doubts()[0].read_text())["guard_captured_at"], read_at[:-1] + ".000000Z")
            self.assertEqual(self.give(step, {**self.guard, "captured_at": at(-60)}), "GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN")
            self.assertOpen(step, True, "")
            # round 28: read at the same time as the doubted one is not read after it: a doubt counts from the moment the runner wrote it
            self.assertEqual(self.give(step, {**self.guard, "captured_at": at(-1)}), "GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN")
            self.assertNotEqual(self.give(step, {**self.guard, "captured_at": sr.dt.datetime.now(sr.dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}), "GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN")

    def test_a_doubted_file_with_a_time_far_ahead_closes_nothing(self):
        step = self.STEPS[0]
        self.at(step)
        self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), captured_at="2099-01-01T00:00:00Z")), ASKED)
        with patch.object(sr, "verify_pre", side_effect=sr.Refused("X")):
            self.assertEqual(self.give(step, {**self.guard, "captured_at": sr.dt.datetime.now(sr.dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}), "X")

    def test_a_doubt_that_cannot_be_read(self):
        step, real = self.STEPS[0], sr.bounded_read
        self.at(step)
        self.give(step, self.of(row("CRASHED", PAST)))
        name = self.files_of_doubts()[0].name

        def reading(p, limit, code):
            if Path(p).name == name:
                raise sr.Refused(code + "_UNREADABLE")
            return real(p, limit, code)
        with patch.object(sr, "bounded_read", reading):
            self.assertEqual(self.give(step, self.guard), "GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN")
            self.assertEqual(sr.status(self.run)["guard_doubts"], [{"file": name, "not_proven": "it could not be read"}])
        self.assertTrue((self.run / name).exists())
        self.assertOpen(step, True, "")


class Admission(r18b.Runs):
    """USURPER-3: every begin shows the doubts of the run; an admission run those of its sitting 1 too."""

    def doubt_in(self, d):
        run = types.SimpleNamespace(wrote=[], d=d, m=json.loads((d / "manifest.json").read_text()))
        run.key = sr.keystore().get_key(run.m["run_id"])
        guard = {"railway_config_apply_used": True, "compliance_deployments": [row("CRASHED")], "captured_at": "2026-12-25T10:00:00Z"}
        return sr.keep_doubt(run, "secret-commit", [USED], guard, b"x")[0]

    def begin_shows(self, step):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "confirm", side_effect=sr.Refused("X")), self.assertRaises(sr.Refused):
            sr.main(["begin", step, "--run", str(self.d), "--plan", str(self.p)])
        return out.getvalue()

    def test_an_admission_run(self):
        self.admission("decisions")
        self.assertNotIn("guard_doubts", sr.status(self.d))
        self.assertNotIn("doubts_of_sitting_1", self.begin_shows("baseline"))
        name = self.doubt_in(self.sitting1)
        for shown in (one_a_line(self.begin_shows("baseline"), "doubts_of_sitting_1"), [x["in_sitting_1"] for x in sr.status(self.d)["guard_doubts"]]):
            self.assertEqual([(x["n"], x["facts"]) for x in shown], [(1, [USED])])
        real = sr.bounded_read

        def reading(p, limit, code):
            if Path(p).name == name:
                raise sr.Refused(code + "_UNREADABLE")
            return real(p, limit, code)
        with patch.object(sr, "bounded_read", reading):
            self.assertEqual(sr.status(self.d)["guard_doubts"], [{"in_sitting_1": {"file": name, "not_proven": "it could not be read"}}])
        self.assertIs(sr.status(self.d)["stopped"], False)

    def test_a_step_without_a_guard(self):
        self.sitting("decisions")
        self.doubt_in(self.d)
        self.assertEqual([x["facts"] for x in one_a_line(self.begin_shows("baseline"), "doubts_of_this_run")], [[USED]])


for _c in (Judge, Admission):
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
