"""Round 23, N23 (rt-splitsecond w4_orphan_write): the head write of a killed command reaches the key store after the same command was given again. The refusal is right; its advice said
that the last record, which is right, was "not what the runner wrote" and had to be replaced. Synthetic data only."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402


class OldWrite(operator.Sitting):
    def up_to_the_repoint(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in ("baseline", "decisions", "production-branch-repoint"):
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step != "decisions":
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def killed_as_it_writes_the_head(self, act):
        """act() in a process of its own that is gone at its head write. Returns that write."""
        out = self.root / "head-write.json"

        def write(run_id, head):
            out.write_text(json.dumps([run_id, head]))
            os._exit(9)
        pid = os.fork()
        if pid == 0:
            try:
                with patch.object(self.ks, "set_head", write):
                    act()
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 9)
        return json.loads(out.read_text())

    def refusal(self, *argv):
        """(the code, the lines before it) of one command."""
        real, heard = sr.main, []

        def main(a):
            try:
                return real(a)
            except sr.Refused as e:
                heard.extend(getattr(e, "more", ()))
                raise
        with patch.object(sr, "main", main):
            return self.command(*argv), heard

    def test_it_lands_after_the_next_command(self):
        """On the lost-run list: nothing is ended by it, and the run cannot go on."""
        self.up_to_the_repoint()
        late = self.killed_as_it_writes_the_head(lambda: self.begin("merge", []))
        self.production.wait(minutes=1)
        self.assertIsNone(self.begin("merge", []))
        files = {f.name: f.read_bytes() for f in self.run.glob("*.json")}
        last = sorted(f for f in files if f.startswith("rec-"))[-1]
        self.ks.set_head(*late)
        code, more = self.refusal("begin", "new-resources")
        self.assertEqual((code, len(more)), ("CHAIN_HEAD_MISMATCH", 1))
        self.assertIn("another writing of %s than the one in this directory. The file here is right" % last, more[0]["the_key_store"])
        self.assertIn("keep all of them and put nothing back", more[0]["the_key_store"])
        self.assertIn("This run is lost all the same: the runner never corrects the key store. `stop` stops it; contact the coordinator", more[0]["how"])
        self.assertNotIn("not what the runner wrote", json.dumps(more))
        st = sr.status(self.run)
        self.assertEqual((st["stopped"], st["chain"], len(st["repair"])), ("UNKNOWN", "INVALID:CHAIN_HEAD_MISMATCH", 1))
        self.assertIn("The file here is right", st["repair"][0]["the_key_store"])
        self.assertEqual({f.name: f.read_bytes() for f in self.run.glob("*.json")}, files)
        self.assertIsNone(self.command("stop"))
        self.assertIs(sr.status(self.run)["stopped"], True)

    def test_an_older_keychain_is_said_as_before(self):
        """Its head names an earlier record: the newer keychain back is a way on, so the words differ from those of the late write."""
        self.up_to_the_repoint()
        run_id, new = sr.load_manifest(self.run)[0]["run_id"], None
        older = self.ks.get_head(run_id)
        self.assertIsNone(self.begin("merge", []))
        new = self.ks.get_head(run_id)
        self.ks.set_head(run_id, older)
        code, more = self.refusal("begin", "new-resources")
        self.assertEqual((code, len(more)), ("CHAIN_HEAD_MISMATCH", 1))
        self.assertIn("it names record 6 as the last one, and here is more, each one this run's own, which it does not know yet: rec-0007.json", more[0]["the_key_store"])
        self.assertIn("the newer keychain back, then the same command again", more[0]["how"])
        self.ks.set_head(run_id, new)
        self.assertEqual(self.refusal("begin", "new-resources")[0], "PREVIOUS_STEP_NOT_PASS")


if __name__ == "__main__":
    unittest.main()
