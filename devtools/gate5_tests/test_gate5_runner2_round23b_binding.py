"""Round 23, N19 (rt-blackout q2_binding_torn): the writer's binding is at its final name complete or not at all, and a refusal says whether it was the disk or a file, and
which. The program itself, in its own process where it can be. Synthetic data only."""
import contextlib
import errno
import io
import json
import os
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
import provision_operator as op  # noqa: E402
import test_writer_binding as T  # noqa: E402
import writer_binding as wb  # noqa: E402


class Binding(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(self.enterContext(tempfile.TemporaryDirectory())))
        self.private = self.root / ".codex/private"
        self.private.mkdir(parents=True, mode=0o700)
        self.files = []
        for name, x in zip(("original", "new_ids", "inventory"), T.fixtures(), strict=True):
            self.files.append(self.root / (name + ".json"))
            self.files[-1].write_text(json.dumps(x))
        self.out = self.private / "binding.json"

    def run_it(self, *files):
        r = subprocess.run([sys.executable, "-B", str(GATE5 / "writer_binding.py"), *map(str, files or self.files), str(self.out)], capture_output=True, text=True,
                           env={"HOME": str(self.root), "PATH": "/usr/bin:/bin"}, timeout=60)
        self.assertNotIn("Traceback", r.stderr)
        *how, said = r.stderr.strip().splitlines() or [""]  # round 24: the sentence stands before the code
        self.assertEqual([set(json.loads(x)) for x in how], [{"how"}] if r.returncode else [])
        return r.returncode, said

    def here(self, *patches):
        """The same command in this process, with a disk that fails."""
        with contextlib.ExitStack() as x:
            for p in (patch.object(Path, "home", lambda: self.root), contextlib.redirect_stdout(io.StringIO()), *patches):
                x.enter_context(p)
            try:
                return wb.main([*map(str, self.files), str(self.out)])
            except (wb.Refused, wb.fp.Refused) as e:
                return str(e)

    def whole(self):
        op.validate(json.loads(self.out.read_text()))
        self.assertEqual((self.out.stat().st_mode & 0o777, [p.name for p in self.private.iterdir()]), (0o600, ["binding.json"]))

    def test_a_disk_with_room(self):
        self.assertEqual(self.run_it()[0], 0)
        self.whole()
        self.assertEqual(self.run_it(), (2, "BINDING_REFUSED: OUT_EXISTS:GIVE_ANOTHER_NAME_OR_MOVE_THAT_FILE_AWAY; rollout HOLD."))
        self.whole()

    def test_a_disk_that_fails(self):
        """At each call that writes: nothing stands at the final name, the refusal names the disk, and the same command works once it is right again."""
        real = os.write

        def full(fd, data, n=[0]):  # noqa: B006 - the first piece lands
            n[0] += 1
            if n[0] % 2 == 0:
                raise OSError(errno.ENOSPC, "x")
            return real(fd, bytes(data)[:100])
        for name in ("write", "link", "sync"):
            fails = {"side_effect": OSError(errno.EIO, "x")}
            p = patch.object(os, "write", full) if name == "write" else patch.object(os, "link", **fails) if name == "link" else patch.object(wb.fp.credential_plan, "to_disk", **fails)
            with self.subTest(name):
                self.assertEqual(self.here(p), "THIS_DISK_DID_NOT_TAKE_THE_BINDING:%s:NOTHING_IS_AT_THE_FINAL_NAME:%s_AND_GIVE_THE_SAME_COMMAND_AGAIN" % (("ENOSPC", "MAKE_ROOM") if name == "write" else ("EIO", "LOOK_AT_THE_DISK")))
                self.assertEqual(list(self.private.iterdir()), [])
                self.assertEqual(self.here(), 0)
                self.whole()
                self.out.unlink()

    def test_the_sync_of_the_directory_fails(self):
        real, n = wb.fp.credential_plan.to_disk, []

        def to_disk(fd):
            n.append(fd)
            if len(n) == 2:
                raise OSError(errno.EIO, "x")
            return real(fd)
        got = self.here(patch.object(wb.fp.credential_plan, "to_disk", to_disk))
        self.assertTrue(got.startswith("THIS_DISK_DID_NOT_TAKE_THE_BINDING:EIO:THE_FILE_IS_COMPLETE"), got)
        self.whole()

    def test_another_one_made_the_file_meanwhile(self):
        link = os.link

        def first(a, b, **k):
            Path(b).write_text("not mine")
            return link(a, b, **k)
        self.assertEqual(self.here(patch.object(wb.os, "link", first)), "OUT_EXISTS")
        self.assertEqual(self.out.read_text(), "not mine")

    def test_which_file(self):
        for i, name in enumerate(("original", "new_ids", "inventory")):
            for how, want in (("gone", "INPUT_NOT_READ:%s:FileNotFoundError:LOOK_AT_THAT_FILE"), ("cut", "INPUT_IS_NO_JSON:%s:IT_MAY_BE_CUT_OR_ANOTHER_FILE"),
                              ("no text", "INPUT_NOT_UTF8:%s:SAVE_IT_AS_UTF8"), ("mark", "INPUT_HAS_A_BYTE_ORDER_MARK:%s:SAVE_IT_WITHOUT_ONE"), ("deep", "INPUT_IS_NO_JSON:%s:IT_MAY_BE_CUT_OR_ANOTHER_FILE")):
                bad = self.root / "bad.json"
                bad.unlink(missing_ok=True)
                if how != "gone":
                    bad.write_bytes({"cut": self.files[i].read_bytes()[:-20], "no text": b"\xff\xfe\x00", "mark": b"\xef\xbb\xbf" + self.files[i].read_bytes(), "deep": b"[" * 200000}[how])
                files = [*self.files[:i], bad, *self.files[i + 1:]]
                self.assertEqual(self.run_it(*files), (2, "BINDING_REFUSED: " + want % name + "; rollout HOLD."), (name, how))
        self.assertEqual(list(self.private.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
