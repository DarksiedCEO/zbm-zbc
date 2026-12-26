"""Round 24: no refusal of the runner, the freeze, the writer binding or the credential writer reaches the screen as a bare code. Every code is read from the source: it has a sentence in
credential_plan.HOW, or a reason here why none is needed. What the sentence stands beside is printed by the real programs. Synthetic data only."""
import ast
import collections
import json
import os
import re
import signal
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
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402
from table_pins import K  # noqa: E402

FILES = ("sitting_runner", "freeze_plan", "writer_binding", "provision_operator", "credential_plan")
# The refusals of the credential writer are never printed: whatever it is, main says one line (and one how). It has no code words.
NOT_PRINTED = {"provision_operator", "credential_plan"}
# text of the source -> why no code can be read from it
COMPUTED = {
    "code": "the code is an argument: the place that gives it is read instead", "str(e)": "the refusal of another function, said as it is",
    "str(e) + undurable(sighting)": "the same", "code + undurable(sighting, run.latched)": "the same", "phrases[answer]": "one of DOUBT_PHRASES, below", "named.get(str(e), str(e))": "the same",
    "str(error)": "the same", "str(e) + ('' if NOTHING_DURABLE in str(e) else undurable(known.seen, known.latched))": "the same", "first": "the first of DEPLOY_AGAIN or ONLY_WAIT, below",
    "unread": "the guard file could not be read: EVIDENCE and an ending, below", "''": "stands before SITTING1_ or KEYSTORE_", "LANDED[run.landed] + text": "HOW_BEHIND",
    "code + '_' + str(e)": "a kind of file and DUPLICATE_KEY or NON_FINITE_NUMBER, below", "code + ':NAMED_TWICE'": "DECISIONS_ADMISSION_CHANGES",
    "no[0]": "credential_plan.railway_cli: another version, or no answer (round 28)",
    "code + ':NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK:' + c['service'] + ':' + credential_plan.outside(c['field'])": "DECISIONS_ADMISSION_CHANGES",
    "code + ':NOTHING_WAS_WRITTEN'": "EVIDENCE_REGISTRY and what is wrong with it: the refusal has its own lines",
    "code + ('_NOT_AFTER_BEGIN' if code == 'CONVERGED' else '_NOT_AFTER_LAST_RECORD')": "both endings are in HOW_ENDINGS", "incomplete + ':' + labels_text(left)": "ADOPT_INCOMPLETE, CONVERGE_INCOMPLETE",
}


def head(n):
    """The literal beginning of a refusal's text, or None."""
    if isinstance(n, ast.Constant) and type(n.value) is str:
        return n.value
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return head(n.left)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
        return head(n.left).split("%")[0]
    return None


def refusals():
    """[(file, function, node of the text)] of every need(..., text), Refused(text), refused_with(text, ...)."""
    out = []
    for f in FILES:
        if f in NOT_PRINTED:
            continue
        for fn in ast.walk(ast.parse((GATE5 / (f + ".py")).read_text())):
            if isinstance(fn, ast.FunctionDef):
                for n in ast.walk(fn):
                    at = {"need": 1, "Refused": 0, "refused_with": 0, "need_fresh": None}.get(getattr(n.func, "id", "")) if isinstance(n, ast.Call) else None
                    if at is not None and len(n.args) > at:
                        nodes = [n.args[at]]
                        while nodes:
                            x = nodes.pop()
                            nodes += [x.body, x.orelse] if isinstance(x, ast.IfExp) else []
                            if isinstance(x, ast.BinOp) and isinstance(x.left, ast.IfExp):
                                nodes += [x.left.body, x.left.orelse]
                            elif not isinstance(x, ast.IfExp):
                                out.append((f, fn.name, x))
    return out


def codes():
    """The code words the source can say, and the texts from which none can be read."""
    known, computed = collections.defaultdict(set), collections.defaultdict(set)
    names = {n: v for n, v in vars(sr).items() if type(v) is str}
    for f, fn, x in refusals():
        text = head(x)
        first = x
        while text is None and isinstance(first, ast.BinOp):
            first = first.left
        if text is None and isinstance(first, ast.Name) and first.id.isupper():
            text = names.get(first.id)
        if text is None and isinstance(x, ast.BinOp) and isinstance(x.right, ast.Constant) and str(x.right.value).startswith("_"):
            text = ("SECRET_COMMIT_EXPORT" if x.right.value == "_REQUIRED" else "ANY") + x.right.value  # <kind of file>_NOT_UTF8 and the like
        (known if text else computed)[text or ast.unparse(x)].add(f + "." + fn)
    return known, computed


class EveryCode(unittest.TestCase):
    maxDiff = None

    def test_every_code_of_the_source_has_a_sentence(self):
        known, _ = codes()
        self.assertGreater(len(known), 380)
        behind = ("SITTING1_", "NEW_IDS_", "INVENTORY_", "CAPACITY_", "SECRET_COMMIT_", "CONVERGE_", "THIS_IS_THE_GUARD_OF_", "DUPLICATE_KEY", "NON_FINITE_NUMBER")  # half of a code: the rest is another function's
        self.assertEqual({k: sorted(v) for k, v in known.items() if c.how_of(k) is None and k not in behind and c.how_of(k + "x") is None}, {})

    def test_what_cannot_be_read_is_listed(self):
        self.assertEqual({x: sorted(v) for x, v in codes()[1].items() if x not in COMPUTED}, {})

    def test_the_codes_that_other_places_make(self):
        kinds = [k.code for k in K.sitting_runner.EVIDENCE_KINDS.values()] + ["EVIDENCE", "BASELINE", "DECISIONS", "PLAN", "RECORD", "MANIFEST", "WRITER_STATE", "BINDING", "CODE_FILE"]
        ends = ("_NOT_UTF8", "_MALFORMED", "_NOT_AN_OBJECT", "_DUPLICATE_KEY", "_BAD_CHARACTER", "_NON_FINITE_NUMBER", "_TOO_MANY_VALUES", "_UNREADABLE", "_TOO_LARGE", "_NOT_A_REGULAR_FILE", "_SCHEMA",
                "_NOT_FRESH", "_CAPTURED_AT_INVALID", "_STEP_NOT_BEGUN")
        self.assertEqual([k + e for k in kinds for e in ends if c.how_of(k + e) is None], [])
        for code in (*K.sitting_runner.DOUBT_PHRASES, *["CAPACITY_" + x for x in K.sitting_runner.CAPACITY_CODES], *["CAPACITY_HOLD:" + x for x in ("ledger:HALF_OF_THE_BYTE_LIMIT_REACHED",)], *[x.rstrip(":") for x in K.sitting_runner.DEPLOY_AGAIN]):
            self.assertIsNotNone(c.how_of(code), code)

    def test_no_sentence_for_a_code_that_nobody_says(self):
        said = "\n".join((GATE5 / (f + ".py")).read_text().split("\nHOW=(")[0] for f in (*FILES, "capacity_report", "converged_values_readback"))
        ends = tuple(e for e, _ in c.HOW_ENDINGS)
        gone = [x for _, xs in (*c.HOW, c.HOW_INSIDE) for x in xs.split() if x.rstrip("*") not in said and not x.endswith(ends) and x.split("_", 1)[1] not in said
                and re.sub("^(CAPACITY|SECRET_COMMIT|SITTING1|THIS_IS_THE_GUARD_OF)_", "", x) not in said]
        self.assertEqual(gone, [])

    def test_each_code_has_one_sentence_and_the_sentences_are_plain(self):
        rows = (*c.HOW, c.HOW_INSIDE)
        self.assertEqual([x for x, n in collections.Counter(x for _, xs in rows for x in xs.split()).items() if n > 1], [])
        for s in [s for s, _ in rows] + [s for _, s in c.HOW_ENDINGS]:
            self.assertTrue(s.isascii() and s.isprintable() and 40 < len(s) < 470, s)
            self.assertNotRegex(s, r"\b[A-Z]+_[A-Z_]+[A-Z]\b(?<!SEO_KILLED_CAPABILITIES)(?<!LEDGER_LOG_PATH)(?<!LEDGER_SERVICE_URL)(?<!COMMISSIONED_CLOSED)(?<!ZBM_BACKUP)")  # no code word explains a code word

    def test_what_stands_before_a_code_is_said_too(self):
        for code, what in (("EVIDENCE_REGISTRY_BUSY", "another run is writing down its evidence just now"), ("OSError", "an error of the disk or the system")):  # what it is about, never its order: that is for a command that did nothing
            self.assertEqual(c.how_of("PASS_COMMITTED_THEN_" + code), "the step IS closed PASS and stays so: do not give this command again. `status` says what comes next. What came after it: " + what)
            self.assertEqual(c.how_of("STEP_IS_BEGUN_THEN_" + code), "the step IS begun: do not begin it again. `status` shows its actions and what comes next. What came after it: " + what)
        self.assertEqual(c.how_of("SITTING1_CHAIN_GAP"), "this is about sitting 1: " + c.how_of("CHAIN_GAP"))
        self.assertNotEqual(c.how_of("RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY"), c.how_of("RUN_STOPPED"))

    def test_a_refusal_that_says_it_itself_gets_no_second_line(self):
        for line in ({"how": "x"}, {"next": "x"}, {"the_step_is_begun": "x"}, {"this_run_is_stopped_but_no_place_kept_it": "x"}):
            self.assertEqual(c.with_how("RUN_LOCKED", [line]), [line])
        self.assertEqual(c.with_how("RUN_LOCKED", [{"file": "x"}]), [{"file": "x"}, {"how": c.how_of("RUN_LOCKED")}])


class OnTheScreen(unittest.TestCase):
    """The programs themselves, each in its own process with a home of its own."""

    def program(self, name, *argv):
        with tempfile.TemporaryDirectory() as home:
            r = subprocess.run([sys.executable, "-I", "-B", "-P", str(GATE5 / (name + ".py")), *argv], capture_output=True, timeout=60, env={"HOME": home, "PATH": os.environ["PATH"]})
        return r.returncode, r.stderr

    def test_the_sentence_comes_before_the_code(self):
        for name, argv, code in (("sitting_runner", ("status", "--run", "/x"), "SITTING_REFUSED: RUN_DIR_MUST_BE_PRIVATE"), ("freeze_plan", ("/no/such/file", "/x"), "FREEZE_REFUSED: OUT_MUST_BE_PRIVATE"),
                                 ("writer_binding", ("a", "b", "c", "/x"), "BINDING_REFUSED: OUT_MUST_BE_PRIVATE; rollout HOLD.")):
            rc, err = self.program(name, *argv)
            lines = err.decode().splitlines()
            self.assertEqual((rc, lines[-1]), (2, code))
            self.assertEqual(json.loads(lines[-2]), {"how": c.how_of(code.split(": ")[1].split(";")[0])})

    def test_the_writer_started_by_hand(self):
        flags = ["--confirm-" + x for x in ("exclusive-sitting", "production-branch-pinned", "manual-sealing", "presence-manifest-current")]
        for argv, how in ((["--apply", *flags], "started by the sitting runner only"), (["--apply"], "this writer ended before it was released: it wrote nothing")):
            rc, err = self.program("provision_operator", *argv)
            lines = err.decode().splitlines()
            self.assertEqual((rc, lines[-1][:5], how in json.loads(lines[-2])["how"]), (2, "STOP:", True))

    def test_an_argument_nobody_knows_is_shown_clean(self):
        for name, argv in (("sitting_runner", ("status", "--run", "/x")), ("freeze_plan", ("a", "b")), ("writer_binding", ("a", "b", "c", "d")), ("provision_operator", ())):
            rc, err = self.program(name, *argv, "\x1b[2J\u202ehello")
            self.assertEqual((rc, b"\x1b" in err, "\\x1b[2J\\u202ehello" in err.decode()), (2, False, True), name)


class NotFresh(r19f.Files):
    def test_too_old_and_too_early_with_the_numbers(self):
        for step in self.STEPS:
            self.at(step)
            for seconds, that_is in ((-31 * 60 - 5, "31 minutes ago"), (-3 * 3600 - 65, "3 hours 1 minute ago"), (600, "9 minutes ahead of the clock of this Mac: is that time in UTC?")):
                with self.assertRaises(sr.Refused) as x, patch.object(sr, "open_blockers", lambda n: []):
                    self.call("begin", step, "--evidence", self.ev({**self.guard, "captured_at": rs.captured_at(seconds)}), "--production-export", self.ev(self.export))
                *first, line = x.exception.more
                self.assertEqual([list(k) for k in first], [["before_anything_else"]] if step in ("compliance-commission", "secret-commit") else [])  # something is staged there (rounds 29, 30)
                self.assertEqual((str(x.exception), line["too_old"], line["that_is"]), ("GUARD_NOT_FRESH", "the guard", that_is))
                self.assertTrue(line["it_may_be"].startswith("at most 30 minutes old, and read after the last record of this run ("), line)
                self.assertEqual(set(line), {"too_old", "read_at", "that_is", "it_may_be", "how"})
            self.assertIsNone(self.begin_step(step, self.ev(self.guard), self.ev(self.export)))

    def test_a_length_of_time_in_words(self):
        for s, want in ((1, "1 second"), (59, "59 seconds"), (60, "1 minute"), (3600, "1 hour"), (3660, "1 hour 1 minute"), (-7200, "2 hours")):
            self.assertEqual(sr.lasted(sr.dt.timedelta(seconds=s)), want)


class CtrlCAtStop(r18.Base):
    def test_at_the_question_of_an_ordinary_stop(self):
        self.new_run("baseline", begun="decisions")
        records = sorted(p.name for p in self.run.glob("rec-*.json"))
        with patch.object(sr, "confirm", lambda p: os.kill(os.getpid(), signal.SIGINT)):
            self.assertEqual(r19f.refused(sr.main, ["stop", "--run", str(self.run)]), "INTERRUPTED_NOTHING_STOPPED")
        self.assertEqual((sr.status(self.run)["stopped"], sorted(p.name for p in self.run.glob("rec-*.json"))), (False, records))
        self.assertIsNone(r19f.refused(self.call, "close", "decisions", "--result", "PASS"))


for _c in (NotFresh, CtrlCAtStop):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c, _n

if __name__ == "__main__":
    unittest.main()
