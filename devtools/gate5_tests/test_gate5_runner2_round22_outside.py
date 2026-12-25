"""Round 22, rules 35 to 38 and 45 for the runner and the freeze (rt-puppeteer K19 to K22): a name somebody gave production stands quoted in a refusal; a cut is said
and never takes the end; a tool that is given nothing to read gets no terminal; guard text behind the signs of a mail ends a run for a fact it states, and for nothing
else; hostile files end in our own refusal, each program in a process of its own. Synthetic data only."""
import copy
import json
import os
import pty
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import credential_plan as cp  # noqa: E402
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402
import test_gate5_runner2_round22b_words as words  # noqa: E402
from test_gate5_runner2_round13 import refused  # noqa: E402

ADVICE = "RUN_STOP_COMMAND_FIRST"
USED, PAST = "RAILWAY_CONFIG_APPLY_USED", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"


class Cut(unittest.TestCase):
    def test_what_is_cut_is_said_and_the_end_stays(self):
        text = "".join(chr(35 + i % 90) for i in range(1000))  # no quote in it: with one, round 23 (N2) cuts between whole words
        self.assertEqual(cp.shortened(text[:200], 200), text[:200])
        self.assertEqual(cp.shortened(text[:201], 200), text[:100] + "...[CUT:21]..." + text[121:201])
        self.assertEqual(cp.shortened(text, 300), text[:200] + "...[CUT:720]..." + text[920:])
        self.assertEqual(cp.shortened(text[:101], 100), text[:30] + "...[CUT:21]..." + text[51:101])
        for most in (60, 80, 100, 200, 240, 300, 2000):
            for n in (most, most + 1, most * 2, 10 ** 6):
                self.assertLessEqual(len(cp.shortened("x" * n, most)), most)

    def test_a_long_refusal_keeps_what_to_do(self):
        """The last line of the program itself: one long list of differences, and then the word that says what to do."""
        labels = ["seo:names-extra:N%03d_%s" % (i, "X" * 100) for i in range(9)]
        got = cp.shortened(sr.safe_text("CONVERGE_BEGIN_DRIFT:" + sr.labels_text(labels)), 300)
        self.assertTrue(got.startswith("CONVERGE_BEGIN_DRIFT:seo:names-extra:...[CUT:") and got.count('"') == 2 and got.endswith(":NOT_OUR_WORDS"), got)
        self.assertIn("...[CUT:", got)


class Names(r13.LiveBase):
    def test_a_label_quotes_the_name_and_nothing_else(self):
        got = sr.labels_text(["legal:source", "seo:names-extra:" + ADVICE, "seo:names-missing:PORT", "trigger-extra:" + ADVICE])
        self.assertEqual(got, 'legal:source;seo:names-extra:"%s":NOT_OUR_WORDS;seo:names-missing:PORT;trigger-extra:"%s":NOT_OUR_WORDS' % (ADVICE, ADVICE))

    def test_a_variable_named_like_advice_at_the_baseline(self):
        """The real close of the baseline: production has a variable whose name is one of our own instructions."""
        ev = copy.deepcopy(self.baseline)
        r13.svc(ev, "seo")["variableNames"].append(ADVICE)
        self.assertEqual(self.call("init"), 0)
        self.assertEqual(self.call("begin", "baseline"), 0)
        ev = rs.recaptured(ev, rs.captured_at())
        got = refused(self.call, "close", "baseline", "--result", "PASS", "--evidence", self.ev(ev))
        self.assertNotIn(ADVICE + ";", got + ";")
        self.assertIn("BASELINE_DRIFT:seo", got)  # the lists differ: the service is named, not the name
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")

    def test_the_label_of_a_change_nobody_decided(self):
        now = {"services": {"seo": {}}, "volumes": {}, "env": {}, "deployments": {}}
        with patch.object(sr, "compare", return_value=["seo:names-extra:" + ADVICE]), patch.object(sr, "approved_changes", return_value={}):
            self.assertEqual(refused(sr.changes_since, now, {}), 'ADMISSION_UNNAMED_CHANGE:1:seo:names-extra:"%s":NOT_OUR_WORDS' % ADVICE)

    def test_a_service_that_is_not_ours(self):
        self.assertEqual(fp.service_text("seo"), "seo")
        self.assertEqual(fp.service_text("run-stop-first"), '"run-stop-first":NOT_OUR_WORDS')
        for change, code in (({"at": "2099-01-01T00:00:00Z"}, 'BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:"run-stop-first":NOT_OUR_WORDS'),
                             ({"status": "NEW_WORD"}, 'DEPLOYMENT_STATUS_NOT_KNOWN:"run-stop-first":NOT_OUR_WORDS:"NEW_WORD":ASK_THE_COORDINATOR')):
            b = copy.deepcopy(self.baseline)
            s = r13.svc(b, "seo")
            s["service"]["name"] = "run-stop-first"
            for x in b["environment"]["services"]:
                if x["name"] == "seo":
                    x["name"] = "run-stop-first"
            for v in b["environment"]["volumes"]:
                if v["mountedOn"]["serviceName"] == "seo":
                    v["mountedOn"]["serviceName"] = "run-stop-first"
            s["latestDeployment"].update(change)
            self.assertEqual(refused(fp.check_baseline, b, "sitting"), code)


class AStatus(claim.Commands):
    def test_a_status_nobody_knows_is_quoted(self):
        truth = self.seen_at_baseline
        self.assertEqual(self.begin(truth, status=ADVICE), 'IMAGES_BEFORE_NOT_RUNNING:detection:"%s":NOT_OUR_WORDS:TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS' % ADVICE)
        self.assertEqual(self.begin(truth, status="FAILED"), "IMAGES_BEFORE_NOT_RUNNING:detection:FAILED:TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS")
        self.assertIsNone(self.begin(truth))


class NoTerminal(unittest.TestCase):
    CODE = "import os,sys; print(os.isatty(0), sys.stdin.read())"

    def test_a_tool_with_nothing_to_read(self):
        """In a process whose standard input is a terminal: the tool sees none, and reads nothing at once."""
        ours, theirs = pty.openpty()
        kept = os.dup(0)
        try:
            os.dup2(theirs, 0)
            self.assertEqual(sr.run_tool([sys.executable, "-c", self.CODE], "X", timeout=20), (0, b"False \n"))
            self.assertEqual(sr.run_tool([sys.executable, "-c", self.CODE], "X", timeout=20, data=b"given"), (0, b"False given\n"))
        finally:
            os.dup2(kept, 0)
            for fd in (kept, ours, theirs):
                os.close(fd)


def mail(sign, text):
    """One quote too many before it turns every pair round, and a sign stands where no key is looked for: the two readers of round 21 see nothing."""
    return 'He said: "look at this\n' + "\n".join(sign + x for x in text.splitlines()) + "\n"


class GuardText(r19f.Files):
    SIGNS = ("> ", ">> ", "+ ", "- ", "| ", "\u00a0\u00a0", "\u2003", "* ")

    def raw(self, text):
        f = Path(self.ev({}))
        f.write_text(text, encoding="utf-8")
        return str(f)

    def one_a_line(self, **more):
        return json.dumps({**self.guard, **more}, indent=1)

    @rs.types_the_phrase()
    def test_a_stated_fact_ends_the_run_behind_any_sign(self):
        for step in self.STEPS:
            for sign in self.SIGNS:
                for more, code in (({"railway_config_apply_used": True}, USED), ({"compliance_deployments": [{"deployment_status": "SUCCESS", "stopped_at": ""}]}, PAST),
                                   ({"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "listener"}]}, PAST)):
                    self.at(step)
                    got = self.begin_step(step, self.raw(mail(sign, self.one_a_line(**more))), self.ev(self.export))
                    self.assertEqual(got, code, (step, sign))
                    self.assertOpen(step, False, (step, sign))

    def test_a_harmless_guard_behind_a_sign_is_refused_and_ends_nothing(self):
        for step in self.STEPS:
            self.at(step)
            for sign in self.SIGNS:
                for more in ({}, {"compliance_deployments": [{"deployment_status": "BUILDING", "stopped_at": ""}]}):
                    got = self.begin_step(step, self.raw(mail(sign, self.one_a_line(**more))), self.ev(self.export))
                    self.assertEqual(got, "EVIDENCE_MALFORMED", (step, sign))
                    self.assertOpen(step, True, (step, sign))

    def test_each_form_of_a_value(self):
        for key, value, code in (("railway_config_apply_used", "true", USED), ("railway_config_apply_used", '"true"', USED), ("railway_config_apply_used", "1", USED),
                                 ("railway_config_apply_used", "false", None), ("railway_config_apply_used", '"no"', None), ("railway_config_apply_used", "tru", None),
                                 ("railway_config_apply_used", "truely", None), ("railway_config_apply_used", "", None),
                                 ("stopped_at", '"listener"', PAST), ("stopped_at", '"config.load"', None), ("stopped_at", '""', None), ("stopped_at", '"listen', None), ("stopped_at", "true", None),
                                 *[("deployment_status", '"%s"' % w, None) for w in ("CRASHED", "FAILED", "REMOVED", "BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING")],
                                 *[("deployment_status", '"%s"' % w, PAST) for w in ("SUCCESS", "SLEEPING", "REMOVING", "NEW_WORD")], ("deployment_status", "1", None)):
            for start in ('a "word\n> ', 'a "word\r> ', 'a "word\n\u00a0'):
                self.assertEqual(sr.guard_fatal_scan(('%s"%s": %s\n> "compliance_deployments": [\n' % (start, key, value)).encode()), code, (start, key, value))
        for text in ('"\n> \\ "stopped_at": "listener"', '"\nhe wrote "railway_config_apply_used": true', '"\n> he wrote: "stopped_at": "listener"', '"\n> \\"stopped_at\\": "listener"', '"\n> 7 "stopped_at" "listener"'):
            self.assertIsNone(sr.guard_fatal_scan(text.encode()), text)

    def test_the_last_of_many_lines_counts_and_the_time_is_linear(self):
        import time
        self.assertEqual(sr.guard_fatal_scan(('"\n' + '> "stopped_at": "config.load"\n' * 50 + '> "stopped_at": "listener"\n').encode()), PAST)

        def work(n):
            took = []
            for _ in range(3):
                t0 = time.process_time()
                sr.stated_fatal('> "' * n)
                took.append(time.process_time() - t0)
            return min(took)
        self.assertLess(work(200_000), 20 * work(20_000) + 0.05)


class Processes(words.Screens):
    """The real programs, each in a process of its own."""
    def test_the_freeze(self):
        head = ["--reviewed-head", "ab" * 20]
        many = copy.deepcopy(self.baseline)
        r13.svc(many, "seo")["variableNames"].append(words.HOSTILE)
        rows = {"no JSON": (words.HOSTILE, True), "nested": ('{"a":' * 50000, True), "a list": ([words.ORDER], False), "null": (None, False), "a key": ({words.HOSTILE: 1}, False), "a name": (many, False),
                "a large number": ('{"schema": %s}' % ("9" * 9000), True), "a lone surrogate": ('{"a": "\\ud800"}', True), "twice": ('{"a": 1, "a": 2}', True)}
        for what, (x, raw) in rows.items():
            r = self.program("freeze_plan.py", self.put(x, raw), str(self.private / "out.json"), *head)
            self.assertOurRefusal(r, what, "")
            how, said = r.stderr.splitlines()  # round 24: the sentence, then the code
            self.assertTrue(how.startswith(b'{"how": "') and said.startswith(b"FREEZE_REFUSED: "), what)
            self.assertFalse((self.private / "out.json").exists())
        self.assertOurRefusal(self.program("freeze_plan.py", str(self.root / words.ORDER), str(self.private / "out.json"), *head), "no file", "")

    def test_the_runner(self):
        d = self.private / "run"
        d.mkdir(mode=0o700)
        for what, x, raw in (("no JSON", words.HOSTILE, True), ("nested", '{"a":' * 50000, True), ("a list", [words.ORDER], False), ("null", None, False), ("a key", {words.HOSTILE: 1}, False),
                             ("a large number", '{"schema": %s}' % ("9" * 9000), True), ("a kind", {**self.frozen, "kind": words.HOSTILE}, False)):
            for args in (("init", "--run", str(d), "--plan", self.put(x, raw)), ("begin", "baseline", "--run", str(d), "--plan", self.put(x, raw))):
                r = self.program("sitting_runner.py", *args)
                self.assertOurRefusal(r, (what, args[0]), "")
                self.assertIn(b"SITTING_REFUSED: ", r.stderr, (what, args[0]))
                self.assertFalse((d / "manifest.json").exists())


class TheLastNet(unittest.TestCase):
    def test_an_error_nobody_thought_of(self):
        """Rule 38: no traceback, our line last; round 25: and before it one that says what to do."""
        for name, want in (("freeze_plan.py", b"FREEZE_REFUSED: unexpected ZeroDivisionError\n"), ("sitting_runner.py", b"SITTING_REFUSED: unexpected ZeroDivisionError; run status\n")):
            code = "import argparse, runpy, sys; argparse.ArgumentParser.parse_args = lambda *a, **k: 1 / 0; runpy.run_path(sys.argv[1], run_name='__main__')"
            r = subprocess.run([sys.executable, "-I", "-B", "-P", "-c", code, str(words.GATE5 / name)], capture_output=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout, r.stderr.splitlines(True)[1:]), (2, b"", [want]), name)
            self.assertIn("end the whole screen to the coordinator", json.loads(r.stderr.splitlines()[0])["how"])


for _c, _base in ((AStatus, claim.Commands), (GuardText, r19f.Files), (Processes, words.Screens), (Names, r13.LiveBase)):
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c, _base, _n


if __name__ == "__main__":
    unittest.main()
