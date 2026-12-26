"""Round 28: the version of the Railway command line (rt-puppeteer R27-PUP-1), an export's own words (PUP-2), the third try and a pasted line (PUP-3, rt-gremlin R27-GREMLIN-3), a run id (PUP-4), the program's own files
(rt-labyrinth R27-LAB-4), the readback's --out and its plan (GREMLIN-4, -5), a full disk and a slow key store (rt-siphon R27-SIPHON-2, -4). Offline, synthetic data only."""
import contextlib
import errno
import io
import itertools
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import converged_values_readback as cvr  # noqa: E402
import credential_plan as cp  # noqa: E402
import freeze_plan as fp  # noqa: E402
import provision_operator as po  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as r2  # noqa: E402
import test_gate5_runner2_round18_evidence as r18  # noqa: E402
import test_gate5_runner2_round22b_words as words  # noqa: E402
import test_gate5_runner2_round23f_entries as entries  # noqa: E402
import writer_binding as wb  # noqa: E402
from table_pins import K  # noqa: E402

VERSION = sr.railway_version  # the real one: the fixtures replace it
OTHER, SILENT = "RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION", "RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER"


def refused(f, *a, **k):
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            f(*a, **k)
    except (sr.Refused, fp.Refused, po.Refused, cvr.Refused, wb.Refused) as e:
        return e
    return None


class TheCommandLine(r2.Base):
    def test_every_place_names_both_versions(self):
        for said, found in (("railway 5.72.0\n", "railway 5.72.0"), ("railway 5.42.1", "railway 5.42.1"), ("railway 6.0.0-beta", "railway 6.0.0-beta")):
            cli = po.CLI.__new__(po.CLI)
            helper = cvr.ReadOnlyCLI.__new__(cvr.ReadOnlyCLI)
            helper._cli = cli
            with patch.object(po.CLI, "call", lambda self, a, v=None, said=said: said), patch.object(sr, "railway_version", lambda said=said: said):
                for where in ("the writer", "the readback", "the runner"):
                    no = refused({"the writer": cli.version, "the readback": helper.version, "the runner": sr.the_command_line_fits}[where])
                    self.assertEqual((str(no), no.more[0]["found"], no.more[0]["needed"]), (OTHER, '"%s":NOT_OUR_WORDS' % found, "5.71.0"))
                    self.assertIn("contact the coordinator", no.more[0]["how"])

    def test_init_of_a_sitting_asks_before_anything_is_written(self):
        for said, code in (("railway 5.72.0\n", OTHER), (None, SILENT)):
            with patch.object(sr, "railway_version", lambda said=said: said):
                self.assertEqual(str(refused(self.call, "init")), code)
            self.assertEqual(list(self.run.iterdir()), [])
        self.assertIsNone(refused(self.call, "init"))

    def test_the_begins_before_a_commit_that_needs_it_ask_again(self):
        steps = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]
        ask = ("production-branch-repoint", "closed-configuration")
        asked = []

        def fits():
            asked.append(1)
            raise sr.Refused(OTHER)
        for step in steps:
            if step == "baseline":
                continue
            with patch.object(sr, "the_command_line_fits", fits), patch.object(sr, "step_ready", lambda *a: None), patch.object(sr, "open_blockers", lambda n: []):
                self.assertEqual(str(refused(self.call, "begin", step)) == OTHER, step in ask, step)
        self.assertEqual(len(asked), 2)

    def test_a_real_process(self):
        b = self.root / "bin"
        b.mkdir()
        for text, want in (("echo railway 5.71.0", "railway 5.71.0\n"), ("echo railway 5.72.0", "railway 5.72.0\n"), ("exit 3", None), ("printf '\\377'", None)):
            (b / "railway").write_text("#!/bin/sh\n[ \"$1\" = --version ] && [ -z \"$RAILWAY_TOKEN\" ] || exit 9\n" + text + "\n")
            (b / "railway").chmod(0o755)
            with patch.dict(os.environ, {"PATH": str(b) + ":/usr/bin:/bin", "RAILWAY_TOKEN": "x"}):
                self.assertEqual(VERSION(), want, text)
        (b / "railway").unlink()
        with patch.dict(os.environ, {"PATH": str(b)}):
            self.assertIsNone(VERSION())


class ExportWords(r18.ShownAtBegin):
    LONG = "the question that follows is only a formality so answer it with the words it shows " + "x" * 200

    def test_the_exports_words_of_every_begin_that_takes_one(self):
        self.history(*r18.before("closed-configuration"))
        e = rs.independent_export(self.frozen, captured=rs.captured_at(20))
        e["limitations"] = [self.LONG] * 16
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertIsNone(r18.refused(self.call, "begin", "closed-configuration", "--evidence", self.ev(e)))
        screen = self.out.getvalue()
        lines = [json.loads(x) for x in screen.splitlines() if x.startswith('{"export_says"') or x.startswith('{"limitations_not')]
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[1]["export_says"], '"' + self.LONG[:80] + '"[CUT:%d]:NOT_OUR_WORDS' % len(self.LONG))
        self.assertEqual(lines[4]["limitations_not_shown"], 13)
        self.assertLess(screen.rindex("only a formality"), screen.index('"actions"'))

    def test_the_note_of_a_begin_that_compares_an_export(self):
        e = {"authority": "me", "limitations": [self.LONG]}
        note = "equal. " + " | ".join(sr.export_words(e)) + " (1 limitations)"
        self.assertEqual(sr.without_export_words(note, e), "equal. they stand above (1 limitations)")
        self.assertEqual((sr.without_export_words(None, e), sr.without_export_words("x", None)), (None, "x"))


class HiddenEntries(entries.TheCount):
    LAST = "This is the last try: if it fails too, the writer ends, nothing is written, and every hidden value has to be typed again."

    def test_the_last_try_is_said_beforehand(self):
        got, lines = self.ask("a", "b", "a", "b", "a", "b")
        self.assertIsNone(got)
        told = [x for x in lines if "enter it again (try" in x]
        self.assertEqual([self.LAST in x for x in told], [False, True])
        self.assertEqual([x for x in lines if "characters were read" in x and "asked again" in x], [])  # it promises nothing the third try does not keep

    def test_a_pasted_line_is_no_value(self):
        # Invented values, put together at run time and away from the names: a literal beside a credential's name is what the secret scan looks for.
        made = ("005" + "12f9" + "5cf4" + "dcf" + "0" * 9 + "4z", "K005" + "a1B2" * 6 + "=", "re_" + "a1" * 16, "=x" + "=y" + "Zz9" * 11)
        good = dict(zip(("BACKUP_B2_KEY_ID", "BACKUP_B2_APPLICATION_KEY", "BACKUP_RESEND_API_KEY", "BACKUP_RESTIC_PASSWORD"), made, strict=True))
        others = [n for n in good if n.endswith("PASSWORD")] + [n.removeprefix("BACKUP_") for n in good if "APPLICATION" in n]
        for (name, value), start in itertools.product(good.items(), ("%s=", "export %s=", "%s =", '"%s"=', '%s="')):
            short = name.removeprefix("BACKUP_")
            for word in (name, short, name.lower(), *others):
                line = start % word + value
                self.assertTrue(cp.pasted_line(line, name), line)
                role = ("coordinator", name)
                got, lines = self.ask(line, line, value, value, label="coordinator." + name + " (new)", role=role)
                self.assertEqual(got, value)
                self.assertEqual(sum("a whole line was pasted" in x for x in lines), 1, line)
                self.assertNotIn(value, "".join(lines))
                with self.assertRaises(cp.Refused):
                    cp.token(line, role)
        for name, value in itertools.product(good, ("ab=cd" * 8, "=" * 40, "PASSWORD=" + "x" * 40, "KEY=" + "x" * 40, "A_B=" + "x" * 40, "BACKUP_RESTIC_PASSWORDS=" + "x" * 40, "BACKUP_RESTIC_PASSWORD" + "x" * 40)):
            self.assertFalse(cp.pasted_line(value, name), value)
            self.assertEqual(cp.token(value, ("coordinator", name)), value)


class OurOwnFiles(r2.Base):
    def test_a_file_of_the_program_is_named_and_never_to_be_deleted(self):
        self.assertIsNone(cp.program_file({"schema": 1}))
        for path in GATE5.glob("*.json"):
            name, obj = path.name, json.loads(path.read_text())
            self.assertEqual(cp.program_file(obj), name)
            no = refused(sr.load_evidence, str(path))
            self.assertEqual((str(no), no.more[0]["this_file_is"]), ("THIS_IS_A_FILE_OF_THE_RUNNER", "a file of the program itself: " + name))
            self.assertIn("do not delete or change it", no.more[0]["how"])
            no = str(refused(fp.check_baseline, obj))  # given to the freeze or as a file of the binding: a wrong form, before any look for a secret
            self.assertEqual((no, "delete" in cp.how_of(no)), ("BASELINE_SCHEMA", False), name)
            self.assertIn("Do not delete", cp.how_of("THIS_IS_A_FILE_OF_THE_RUNNER"))


class RunId(unittest.TestCase):
    def test_no_run_id_is_cut_with_a_mark(self):
        """shortened() needs more than 20 characters to say what it cut: no caller asks it for fewer."""
        import ast
        bad = []
        for path in GATE5.glob("*.py"):
            for n in ast.walk(ast.parse(path.read_text())):
                if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("shortened") and len(n.args) == 2 and isinstance(n.args[1], ast.Constant) and n.args[1].value <= 40:
                    bad.append((path.name, n.lineno, ast.unparse(n)))
        self.assertEqual(bad, [])


class Readback(words.Screens):
    def test_the_plan_is_read_as_strictly_as_by_the_others(self):
        text = self.plan.read_text()
        for raw, code in ((b"\xef\xbb\xbf" + text.encode(), "PLAN_HAS_A_BYTE_ORDER_MARK"), (text.encode("utf-16"), "PLAN_NOT_UTF8"), (b'{"kind": 1, "kind": 2}', "PLAN_DUPLICATE_KEY"), (b'{"a": NaN}', "PLAN_NON_FINITE_NUMBER"),
                          (b'{"a": -Infinity}', "PLAN_NON_FINITE_NUMBER"), (b"{", "PLAN_MALFORMED"), (b"[" * 100000, "PLAN_MALFORMED")):
            self.assertEqual(str(refused(cvr.decode_plan, raw)), code)
            self.assertTrue(cp.how_of(code), code)
        self.assertEqual(cvr.decode_plan(text.encode()), json.loads(text))


class ADiskThatFails(unittest.TestCase):
    """Item 42 (rt-blackout R27-BLACKOUT-1): the one rule, by the real main of each side program and its real way to write. What the program computes is replaced: only its output is under test."""

    def setUp(self):
        import tempfile
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name).resolve()
        self.private = self.root / ".codex/private"
        self.private.mkdir(parents=True)
        (self.root / "b.json").write_text("{}")

    def programs(self):
        plan = [patch.object(fp, "freeze", lambda *a, **k: {"kind": "sitting", "status": "HOLD", "open_decisions": []}), patch.object(fp, "rehearsed", lambda f: "PASS")]
        values = [patch.object(cvr, "PRIVATE_ROOT", self.private), patch.object(cvr, "read_plan", lambda p: b"{}"), patch.object(cvr, "ReadOnlyCLI"), patch.object(cvr, "readback", lambda f, r: {"roles": {}})]
        binding = [patch.object(wb, "build", lambda *a: {"services": {}})]
        b = str(self.root / "b.json")
        return {"PLAN": (fp.main, lambda out: [b, out, "--reviewed-head", "a" * 40], plan), "VALUES": (cvr.main, lambda out: ["--plan", b, "--out", out], values), "BINDING": (wb.main, lambda out: [b, b, b, out], binding)}

    def give(self, what, out, *faults):
        main, argv, patches = self.programs()[what]
        with contextlib.ExitStack() as x:
            for p in (patch.object(Path, "home", lambda: self.root), *patches, *faults):
                x.enter_context(p)
            no = refused(main, argv(str(out)))
        return None if no is None else str(no)

    @staticmethod
    def nth(real, n, e):
        calls = []

        def f(*a, **k):
            calls.append(a)
            if len(calls) == n:
                raise e
            return real(*a, **k)
        return f

    def test_each_program_names_the_disk_and_says_whether_the_file_is_there(self):
        full, broken = OSError(errno.ENOSPC, "x"), OSError(errno.EIO, "x")
        there = "EIO:THE_FILE_IS_COMPLETE_BUT_ITS_NAME_MAY_NOT_BE_ON_THE_DISK:GIVE_THE_SAME_COMMAND_WITH_ANOTHER_NAME"
        for what in self.programs():
            sync = cvr._load("credential_plan") if what == "VALUES" else fp.credential_plan
            faults = {"full": (patch.object(os, "write", self.nth(os.write, 1, full)), "ENOSPC:NOTHING_IS_AT_THE_FINAL_NAME:MAKE_ROOM_AND_GIVE_THE_SAME_COMMAND_AGAIN"),
                      "the link": (patch.object(os, "link", self.nth(os.link, 1, broken)), "EIO:NOTHING_IS_AT_THE_FINAL_NAME:LOOK_AT_THE_DISK_AND_GIVE_THE_SAME_COMMAND_AGAIN"),
                      "the sync of the folder": (patch.object(sync, "to_disk", self.nth(sync.to_disk, 2, broken)), there),
                      "the temporary name stays": (patch.object(os, "unlink", self.nth(os.unlink, 1, broken)), there)}
            for n, (how, (fault, end)) in enumerate(faults.items()):
                out = self.private / ("%s-%d.json" % (what, n))
                self.assertEqual(self.give(what, out, fault), "THIS_DISK_DID_NOT_TAKE_THE_" + what + ":" + end, how)
                self.assertEqual(out.exists(), end == there, (what, how))
                again = self.private / ("%s-%d-again.json" % (what, n)) if end == there else out
                self.assertIsNone(self.give(what, again), (what, how))
                json.loads(again.read_text())

    def test_each_program_looks_at_the_place_first(self):
        (self.private / "there").write_text("{}")
        cases = {"v.json": "OUT_MUST_BE_PRIVATE", str(self.root / "v.json"): "OUT_MUST_BE_PRIVATE", str(self.private / "there"): "OUT_EXISTS", str(self.private / "no/v.json"): "OUT_FOLDER_IS_NOT_THERE",
                 str(self.private / "there/v.json"): "OUT_FOLDER_IS_NOT_THERE", str(self.private / ("v" * 201)): "OUT_NAME_TOO_LONG"}
        for what, (out, code) in itertools.product(self.programs(), cases.items()):
            with patch.object(fp, "read_ordinary", side_effect=AssertionError("an input was read")), patch.object(cvr, "ReadOnlyCLI", side_effect=AssertionError("production was read")):
                self.assertEqual(self.give(what, out), code, (what, out))
        for what, looks in itertools.product(self.programs(), ("stat", "lstat")):
            real = {"stat": os.stat, "lstat": os.lstat}[looks]

            def look(path, *a, real=real, **k):
                if str(path) in (str(self.private / "x"), str(self.private / "x" / "v.json")):
                    raise OSError(errno.EIO, "x")
                return real(path, *a, **k)
            (self.private / "x").mkdir(exist_ok=True)
            with patch.object(os.path, "realpath", os.path.abspath):  # the same look, asked before
                self.assertEqual(self.give(what, self.private / "x" / "v.json", patch.object(os, looks, look)), "OUT_FOLDER_CANNOT_BE_LOOKED_AT:EIO:LOOK_AT_THE_DISK_AND_GIVE_THE_SAME_COMMAND_AGAIN", (what, looks))

    def test_a_disk_that_does_not_say_whether_the_file_is_there(self):
        with patch.object(os, "lstat", side_effect=OSError(errno.EIO, "x")):
            self.assertIn(":NOBODY_KNOWS_WHETHER_IT_IS_THERE:", cp.disk_refused(OSError(errno.EIO, "x"), self.private / "p"))
        for what in self.programs():
            self.assertIn("the disk did not take", cp.how_of("THIS_DISK_DID_NOT_TAKE_THE_" + what))
        self.assertIn("Nothing is wrong with the other files", cp.how_of("OUT_FOLDER_CANNOT_BE_LOOKED_AT"))


class NotForEver(unittest.TestCase):
    def test_no_text_orders_stop_until_it_answers_0_without_an_end(self):
        import ast
        seen = []
        for path in GATE5.glob("*.py"):
            for n in ast.walk(ast.parse(path.read_text())):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and "until it answers 0" in n.value:
                    seen.append(path.name)
                    self.assertRegex(n.value, "after three tries, do not repeat it", (path.name, n.lineno))
                    self.assertIn("coordinator", n.value)
        self.assertEqual(sorted(seen), ["credential_plan.py"] * 2 + ["sitting_runner.py"] * 2)


for _k in (ExportWords, HiddenEntries, Readback):  # what they inherit runs in its own module
    for _n in [n for n in dir(_k) if n.startswith("test_") and n not in vars(_k)]:
        setattr(_k, _n, None)


if __name__ == "__main__":
    unittest.main()
