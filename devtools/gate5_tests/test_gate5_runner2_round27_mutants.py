"""Round 27, item 45 (rt-mutagen R26-MUT-3 to 8, 11, 12): rules that could be deleted while the whole suite stayed green. Each over the set it holds for. Offline, synthetic data only."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import freeze_plan as fp  # noqa: E402
import report_cli as cli  # noqa: E402
import report_transport as transport  # noqa: E402
import test_report_delivery as reports  # noqa: E402
import test_writer_binding as bindings  # noqa: E402
import writer_binding as wb  # noqa: E402

WHO = {"--client": "client_1", "--invoice": "invoice_1", "--sender": "reports@zbestmedia.com", "--recipient": "client@example.com"}


class Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name).resolve()


class ReportToAClient(Folder):
    def setUp(self):
        super().setUp()
        self.report = self.root / "report.json"
        self.report.write_text(json.dumps(reports.fixture()))
        self.outbox = self.root / "outbox"
        self.approval = reports.prepared()[2]["approval_sha256"]

    def send(self, *argv, terminal=True, **who):
        """(how it ended, how often the key was asked for, how often the provider was called). The terminal is there unless a test takes it away: then no other rule refuses in its place."""
        args = ["--report", str(self.report), *[x for k, v in {**WHO, **{"--" + k: v for k, v in who.items()}}.items() for x in (k, v)], *argv]
        with patch.object(sys, "stdin", types.SimpleNamespace(isatty=lambda: terminal)), patch.object(cli.getpass, "getpass", return_value="re_" + "a" * 32) as key, \
                patch.object(transport, "_exchange", return_value=b'{"outcome":"accepted","message_id":"provider_1"}') as sent, contextlib.redirect_stdout(io.StringIO()):
            try:
                how = cli.main(args)
            except cli.Refused as e:
                how = str(e)
        return how, key.call_count, sent.call_count

    def nothing_left(self):
        self.assertEqual([x.name for x in self.root.iterdir()], ["report.json"])

    def test_the_same_command_with_everything_right_sends_once(self):
        self.assertEqual(self.send("--execute", "--approve-sha256", self.approval, "--outbox", str(self.outbox)), (0, 1, 1))

    def test_only_the_exact_approval_sends(self):
        document = reports.prepared()[2]["document_sha256"]
        for what, given in {"none": [], "another": ["0" * 64], "upper case": [self.approval.upper()], "its beginning": [self.approval[:-1]], "one more": [self.approval + "0"], "a blank": [self.approval + " "], "empty": [""],
                            "of the document": [document]}.items():
            got = self.send("--execute", "--outbox", str(self.outbox), *[x for g in given for x in ("--approve-sha256", g)])
            self.assertEqual(got, ("EXPLICIT_EXACT_APPROVAL_REQUIRED", 0, 0), what)
        for field, other in {"client": "client_2", "invoice": "invoice_2", "sender": "hello@zbestmedia.com", "recipient": "other@example.com"}.items():  # approved for one, given for another
            got = self.send("--execute", "--approve-sha256", self.approval, "--outbox", str(self.outbox), **{field: other})
            self.assertEqual(got, ("EXPLICIT_EXACT_APPROVAL_REQUIRED", 0, 0), field)
        self.assertEqual(self.send("--execute", "--approve-sha256", self.approval), ("EXPLICIT_EXACT_APPROVAL_REQUIRED", 0, 0))  # no outbox
        self.nothing_left()

    def test_without_execute_nothing_is_sent(self):
        for more in ([], ["--approve-sha256", self.approval], ["--outbox", str(self.outbox)], ["--approve-sha256", self.approval, "--outbox", str(self.outbox)]):
            self.assertEqual(self.send(*more), (0, 0, 0), more)
        self.nothing_left()

    def test_without_a_terminal_nothing_is_sent(self):
        self.assertEqual(self.send("--execute", "--approve-sha256", self.approval, "--outbox", str(self.outbox), terminal=False), ("HIDDEN_TERMINAL_CREDENTIAL_REQUIRED", 0, 0))
        self.nothing_left()

    def test_an_outbox_has_one_place(self):
        """A link that is moved would give a second outbox, and so a second send of the same report."""
        (self.root / "real").mkdir(mode=0o700)
        (self.root / "real/there").mkdir(mode=0o700)
        (self.root / "link").symlink_to(self.root / "real")
        for what, path in {"behind a link": self.root / "link/new", "behind a link, already there": self.root / "link/there", "a link": self.root / "link", "two points": self.root / "real/../real/new", "relative": Path("outbox")}.items():
            self.assertEqual(self.send("--execute", "--approve-sha256", self.approval, "--outbox", str(path))[::2], ("ABSOLUTE_PRIVATE_OUTBOX_REQUIRED", 0), what)
        self.assertEqual([[x.name for x in (self.root / d).iterdir()] for d in ("real", "real/there")], [["there"], []])

    def test_as_a_program_every_failure_ends_in_the_same_sentence(self):
        (self.root / "no json").write_text("{")
        (self.root / "no export").write_text("[]")
        (self.root / "empty").write_text("")
        for what, more in {"not there": [], "no json": [], "no export": [], "empty": [], "report.json": ["--execute", "--approve-sha256", "0" * 64, "--outbox", str(self.outbox)]}.items():
            r = subprocess.run([sys.executable, "-B", str(GATE5 / "report_cli.py"), "--report", str(self.root / what), *[x for kv in WHO.items() for x in kv], *more],
                               capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (2, "", "REPORT_DELIVERY_REFUSED_OR_UNKNOWN; retain outbox and reconcile before any retry.\n"), what)


class Freeze(Folder):
    def test_a_plan_whose_rehearsal_refuses_is_not_written(self):
        private = self.root / ".codex/private"
        private.mkdir(parents=True)
        (self.root / "baseline.json").write_text("{}")
        for kind, more in {"sitting": ["--reviewed-head", "a" * 40], "admission": ["--kind", "admission", "--sitting1", str(private / "run")]}.items():
            for refusal in ("NOT_READY:secret-commit:COMPLIANCE_LEGAL_URL_PRESENT", None):
                plan, seen = private / (kind + ".json"), []

                def rehearsal(frozen, refusal=refusal, seen=seen):
                    seen.append(frozen["kind"])
                    if refusal:
                        raise fp.Refused(refusal)
                    return "PASS"
                with patch.object(Path, "home", lambda: self.root), patch.object(fp, "freeze", lambda *a, kind=kind, **k: {"kind": kind, "status": "HOLD", "open_decisions": []}), \
                        patch.object(fp, "since_sitting1", lambda *a: None), patch.object(fp, "rehearsed", rehearsal), contextlib.redirect_stdout(io.StringIO()) as out:
                    argv = [str(self.root / "baseline.json"), str(plan), *more]
                    if refusal:
                        with self.assertRaisesRegex(fp.Refused, "NOT_READY:secret-commit"):
                            fp.main(argv)
                    else:
                        self.assertEqual(fp.main(argv), 0)
                self.assertEqual((seen, plan.exists(), bool(out.getvalue())), ([kind], refusal is None, refusal is None))


class BaselineOfAnotherPlace(unittest.TestCase):
    def test_no_binding_from_a_baseline_of_another_project_or_environment(self):
        for what in ("project", "environment"):
            original, new_ids, inventory = bindings.fixtures()
            original["environment"][what]["id"] = str(uuid.uuid4())
            with self.assertRaises(wb.Refused) as no:
                wb.build(original, new_ids, inventory)
            self.assertEqual(str(no.exception), "TARGET_CHANGED", what)


class Launch(unittest.TestCase):
    PROGRAMS = ("converged_values_readback.py", "freeze_plan.py", "provision_operator.py", "sitting_runner.py")

    def test_every_flag_is_needed_by_every_program_that_asks_for_them(self):
        self.assertEqual(sorted(p.name for p in GATE5.glob("*.py") if "sys.flags.isolated" in p.read_text()), list(self.PROGRAMS))
        for name in self.PROGRAMS:
            for flags, starts in {("-I", "-B", "-P"): True, ("-B", "-P"): False, ("-I", "-P"): False, ("-B",): False, ("-E", "-s", "-B", "-P"): False}.items():  # the last: all that -I stands for, but not -I
                with tempfile.TemporaryDirectory() as cache:
                    r = subprocess.run([sys.executable, *flags, "-X", "pycache_prefix=" + cache, str(GATE5 / name), "--help"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
                    self.assertEqual((name, flags, r.returncode == 2 and "LAUNCH_NOT_ISOLATED" in r.stderr), (name, flags, not starts))


if __name__ == "__main__":
    unittest.main()
