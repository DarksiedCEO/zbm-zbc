"""Round 22, rule 48: what a record will hold is on the screen before the last answer of its command. For every record of a whole sitting: its facts, minus the literal list
BOOKKEEPING, are printed one a line, word for word as they are recorded. Synthetic data only."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import honest_operator as h  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

sr = h.sr
THE_PLANS = "the plan's own ids, checked to be the same: ids of services, volumes and the project are never printed (test_gate5_runner2, test_sitting_runner)"
FILES, ROWS = "the fingerprint of a file or of bytes the screen speaks of", "shown row by row, in full, with one answer a row (confirm_decisions)"
# {fact: why it is not printed as a line of its own}. Nothing else may be missing.
BOOKKEEPING = {
    "services": THE_PLANS, "volumes": THE_PLANS,
    "evidence_parts": FILES, "binding_sha256": FILES, "writer_state_sha256": FILES, "decisions_sha256": FILES,
    "decisions": ROWS, "founder_typed_fp": ROWS, "custody_confirmed": "each name is asked for with an answer of its own (confirm_custody)",
    "end_state": "production's whole state, equal to the frozen plan in every field the note names as compared; what the plan leaves open is in the note, the deployments are in ids"}
# Records written after the last answer: the writer's own count, and what it did.
NO_ANSWER_AFTER = {("secret-provision", "UNKNOWN"): {"planned_writes"}, ("secret-provision", "PASS"): {"completed_names"}}


class Screen(o22.Sitting):
    def command(self, *argv, run=None, plan=None):
        """The refusal, or None. self.before: what was on the screen at the last answer."""
        out, at = io.StringIO(), [0]

        def answered(f):
            def go(*a):
                at[0] = len(out.getvalue())
                return f(*a)
            return go
        sr._reset_snapshot()
        with contextlib.ExitStack() as x:
            for name in ("confirm", "ask", "read_fingerprint"):
                x.enter_context(patch.object(sr, name, answered(getattr(sr, name))))
            x.enter_context(contextlib.redirect_stdout(out))
            x.enter_context(contextlib.nullcontext() if self.merged else h.rs.before_the_merge())
            no = r13.refused(sr.main, [*argv, "--run", str(self.run), "--plan", str(self.plan)])
        self.before, self.screen = out.getvalue()[:at[0]], out.getvalue()
        return no

    def lines(self):
        """{fact: value} of the lines that say what will be recorded."""
        found = [json.loads(x) for x in self.before.splitlines() if x.startswith('{"will_be_recorded": ')]
        self.assertEqual(len({x["will_be_recorded"] for x in found}), len(found))
        return {x["will_be_recorded"]: x["value"] for x in found}

    def judged(self, step, known):
        """The records this command wrote, compared with its screen. Returns the facts it left out."""
        left_out = set()
        for r in self.chain()[known:]:
            facts, late = r["facts"] or {}, NO_ANSWER_AFTER.get((r["step"], r["status"]), set())
            left_out |= set(facts) & {*BOOKKEEPING, *late}
            want = {k: v for k, v in facts.items() if k not in BOOKKEEPING and k not in late}
            if (r["step"], r["status"]) != (step, "PASS") or step not in h.CLOSED_BY_BEGIN:
                self.assertEqual(self.lines(), want, (r["step"], r["status"]))
            else:  # the PASS inside its begin
                self.assertEqual(want, {})
        return left_out

    def test_every_record_of_a_sitting(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        left_out, seen = set(), {}
        for step in o22.STEPS:
            for act in (lambda s=step: self.begin(s, self.files(s)), *([] if step in h.CLOSED_BY_BEGIN else [lambda s=step: self.close(s, self.close_file(s))])):
                known = len(self.chain())
                self.assertIsNone(act(), step)
                left_out |= self.judged(step, known)
                seen.update(self.lines())
        self.assertEqual(left_out, {*BOOKKEEPING, "planned_writes", "completed_names"})  # no reason without a fact
        self.assertLessEqual({"ids", "main_tip", "converge_roles", "images_claimed", "health_read_at", "crash_deployment_id", "committed_at", "first_due_utc_seconds"}, set(seen))

    def test_main_moves_while_the_operator_answers(self):
        """The tip that is recorded is the one that was shown."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in ("baseline", "decisions"):
            self.assertIsNone(self.begin(step, self.files(step)))
            if step == "baseline":
                self.assertIsNone(self.close(step, self.close_file(step)))
        tips = ["a" * 40, "b" * 40]
        files = self.files(h.REPOINT)
        with patch.object(sr, "repoint_readiness", lambda run, frozen: tips.pop(0)):
            self.assertEqual(self.begin(h.REPOINT, files), "EVIDENCE_CHANGED_AT_CONFIRMATION")
        self.assertEqual((self.lines()["main_tip"], tips, self.state()[1]), ("a" * 40, [], False))
        self.assertIsNone(self.begin(h.REPOINT, self.files(h.REPOINT)))

    def test_the_writers_names_when_the_step_is_closed_by_hand(self):
        """A runner that was killed after the writer ended: the close by hand asks, and shows them first."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS[:o22.STEPS.index(h.WRITER)]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        files = self.files(h.WRITER)
        with patch.object(sr, "writer_state_to_disk", side_effect=sr.Refused("WRITER_STATE_UNREADABLE")):
            self.assertIsNotNone(self.begin(h.WRITER, files))
        known = len(self.chain())
        self.assertIsNone(self.close(h.WRITER, None))
        names = self.chain()[known:][-1]["facts"]["completed_names"]
        self.assertEqual((self.lines()["completed_names"], len(names) > 40), (names, True))

    def test_the_text_is_json_in_plain_characters(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sr.show_facts({"b": {"x": 'a"\x1b\u202e'}, "a": [1, None], "decisions_sha256": "0", "ids": {}})
        text = out.getvalue()
        self.assertEqual([json.loads(x) for x in text.splitlines()], [{"will_be_recorded": "a", "value": [1, None]}, {"will_be_recorded": "b", "value": {"x": 'a"\x1b\u202e'}},
                                                                     {"will_be_recorded": "ids", "value": {}}])
        self.assertEqual([c for c in text if not (" " <= c <= "~" or c == "\n")], [])


if __name__ == "__main__":
    unittest.main()
