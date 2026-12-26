"""Round 28, item 45 (rt-mutagen R27-MUT-3, -4, -6, -7, -8): rules of the writer that could be deleted while every test stayed green. Each over the set it holds for. Offline, synthetic data only."""
import contextlib
import io
import itertools
import json
import os
import sys
import tempfile
import types
import unittest
import uuid
import warnings
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import provision_operator as po  # noqa: E402
import runner2_support  # noqa: E402,F401 - the leak guard
from test_provision_operator import Fake  # noqa: E402

IDENTITY = ("RAILWAY_PROJECT_ID", "RAILWAY_ENVIRONMENT_ID", "RAILWAY_PROJECT_NAME", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_SERVICE_ID", "RAILWAY_SERVICE_NAME")
FLAGS = ("--confirm-exclusive-sitting", "--confirm-production-branch-pinned", "--confirm-manual-sealing", "--confirm-presence-manifest-current")


class Writer(unittest.TestCase):
    def run_it(self, f):
        """(what the state file says at the end or None, how many values were written, whether it refused)."""
        with tempfile.TemporaryDirectory() as d:
            path, refused = Path(d) / "state", False
            try:
                po.execute(f.binding, path, f.read, f.write, f.prompt, f.generate)
            except po.Refused:
                refused = True
            return json.loads(path.read_text())["status"] if path.exists() else None, len(f.writes), refused

    def test_the_same_world_with_nothing_wrong_is_written(self):
        end, written, refused = self.run_it(Fake())
        self.assertEqual((end, written > 0, refused), ("COMPLETE_HOLD", True, False))

    def test_each_identity_that_railway_answers_is_checked_at_every_service(self):
        """One of the six wrong, missing, empty or null, at one service: refused before the first write."""
        for key, service in itertools.product(IDENTITY, sorted(Fake().data)):
            f = Fake()
            f.data[service][key] = str(uuid.uuid4()) if key.endswith("_ID") else "other"
            end, written, refused = self.run_it(f)
            self.assertEqual((written, refused, end == "COMPLETE_HOLD"), (0, True, False), (key, service))
        for key, how in itertools.product(IDENTITY, ("missing", "empty", "null", "other letters")):
            f = Fake()
            if how == "missing":
                del f.data["legal"][key]
            else:
                f.data["legal"][key] = {"empty": "", "null": None, "other letters": f.data["legal"][key].upper() + " "}[how]
            self.assertEqual(self.run_it(f)[1:], (0, True), (key, how))

    def test_two_services_exchanged_in_the_binding(self):
        """An honest slip in the file: both ids are real, each names the other's service. Railway's answer for the id tells the name."""
        f = Fake()
        by_id = {row["id"]: s for s, row in f.binding["services"].items()}
        rows = f.binding["services"]
        rows["legal"]["id"], rows["finance"]["id"] = rows["finance"]["id"], rows["legal"]["id"]
        real = f.read
        f.read = lambda s: real(by_id[f.binding["services"][s]["id"]])
        self.assertEqual(self.run_it(f)[1:], (0, True))

    def test_a_reference_is_never_written_as_a_value(self):
        """D02: `${{...}}` is text to the writer and a pointer to Railway. Whichever value it comes through at the last."""
        real = po.materialize
        for text in ("${{ledger.LEDGER_CALLERS}}", "x${{shared.A}}y", "${{"):
            f = Fake()
            with patch.object(po, "materialize", lambda v, text=text: text if isinstance(v, po.c.Secret) else real(v)):
                self.assertEqual(self.run_it(f)[1:], (0, True), text)

    def test_an_entry_that_would_be_shown_is_no_entry(self):
        """getpass warns and echoes where it cannot hide what is typed: that is refused before the value is taken, at both entries."""
        for shown_at in (1, 2):
            asked = []

            def ask(prompt, asked=asked, shown_at=shown_at):
                asked.append(prompt)
                if len(asked) == shown_at:
                    warnings.warn("Can not control echo on the terminal.", po.getpass.GetPassWarning, stacklevel=2)
                return "a-value"
            with patch.object(po.sys, "stdin", types.SimpleNamespace(isatty=lambda: True)), patch.object(po.getpass, "getpass", ask), contextlib.redirect_stderr(io.StringIO()) as err, warnings.catch_warnings():
                warnings.simplefilter("ignore")
                with self.assertRaises(po.getpass.GetPassWarning):
                    po.hidden("legal.X")
            self.assertEqual(len(asked), shown_at)
            self.assertNotIn("a-value", err.getvalue())

    def start(self, flags):
        """main with these acknowledgements and everything else right. Returns (refused, how far it came)."""
        came, held = [], [os.pipe(), os.pipe()]
        try:
            with tempfile.TemporaryDirectory() as d:
                b = Path(d) / "binding.json"
                b.write_text(json.dumps(Fake().binding))
                argv = ["--apply", "--binding", str(b), "--state", str(Path(d) / "state"), "--binding-sha256", po.hashlib.sha256(b.read_bytes()).hexdigest(), "--ready-fd", str(held[0][1]), "--go-fd", str(held[1][0]), *flags]
                with patch.object(po.CLI, "version", lambda s: came.append("version")), patch.object(po, "execute_latched", lambda *a, **k: came.append("preflight") or {}), patch.object(po.resource, "setrlimit"), \
                        patch.object(po.os, "umask"), contextlib.redirect_stdout(io.StringIO()):
                    try:
                        po.main(argv)
                        return False, came
                    except po.Refused:
                        return True, came
        finally:
            for fd in itertools.chain(*held):
                with contextlib.suppress(OSError):
                    os.close(fd)

    def test_every_one_of_the_four_acknowledgements_is_needed(self):
        self.assertEqual(self.start(FLAGS), (False, ["version", "preflight"]))
        for n in range(4):
            for some in itertools.combinations(FLAGS, n):
                self.assertEqual(self.start(some), (True, []), some)


if __name__ == "__main__":
    unittest.main()
