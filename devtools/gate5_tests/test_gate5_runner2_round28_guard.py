"""Round 28 (rt-usurper R27-USURPER-1, -4; rt-revenant R27-REV-4; rt-inquisitor R27-INQ-8): a doubt counts from the moment the runner wrote it, whatever time was typed; what an open finding leaves to be done; every step that
orders a commit or a deployment asks whether something was done by hand. By the real begin; synthetic data only."""
import datetime as dt
import itertools
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round27_guard as r27  # noqa: E402
from table_pins import K  # noqa: E402
from test_gate5_runner2_round26_guard import ASKED, PAST, RAN, USED, row  # noqa: E402
from test_gate5_runner2_round27_guard import AHEAD, OLDER, at  # noqa: E402

UNCLEAR = "GUARD_OLDER_THAN_A_DOUBT:NOT_KNOWN_WHICH_CAME_FIRST"
restart = r27.r26.rs.restart


class Guard(r27.Guard):
    def ev(self, obj, raw=None):
        return str(obj) if isinstance(obj, Path) else super().ev(obj, raw)  # a file that was saved earlier

    def begun(self, step):
        run = types.SimpleNamespace(d=self.run, **dict(zip(("m", "sha"), sr.load_manifest(self.run), strict=True)))
        return sr.load_chain(self.run, run.m, run.sha)


for _n in [n for n in dir(Guard) if n.startswith("test_")]:
    setattr(Guard, _n, None)  # they run in their own module


class TheMomentOfTheRunner(Guard):
    def test_no_typed_time_of_a_doubted_file_counts(self):
        """Every way to write it wrong, for a file that states a fact, one with a word nobody knows, both steps: the clean guard read a minute before is older, the one read after it counts."""
        times = {"true": lambda: at(0), "8 hours early": lambda: at(-8 * 3600), "a day early": lambda: at(-86400), "a year early": lambda: at(-365 * 86400), "30 minutes early": lambda: at(-1801), "a minute ahead": lambda: at(59),
                 "8 hours ahead": lambda: at(8 * 3600), "none": lambda: "today"}
        for step, (what, when), word in itertools.product(self.STEPS, times.items(), (PAST, "listener")):
            self.at(step)
            clean = at(-60)
            self.give(step, self.of(row("CRASHED", word), captured_at=when()))
            self.assertEqual(len(self.doubts()), 1, (what, word))
            self.assertEqual(self.give(step, {**self.guard, "captured_at": clean}), OLDER, (step, what, word))
            self.assertOpen(step, True, "")
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}), (step, what, word))
            restart(self)

    def test_the_corrected_file_needs_a_reading_of_its_own(self):
        for step in self.STEPS:
            self.at(step)
            read = at(0)
            self.give(step, self.of(row("CRASHED", "listener"), captured_at=read))
            told = next(x for x in self.lines if "before_you_give_it_again" in x)["before_you_give_it_again"]
            self.assertIn("read the guard on Railway once more", told)
            self.assertEqual(self.give(step, {**self.guard, "captured_at": read}), OLDER)
            self.assertIn("guard-doubt-0001.json", self.screen)
            self.assertEqual(self.give(step, {**self.guard, "captured_at": self.doubts()[0]["at"]}), OLDER)  # the very moment is not after it
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
            restart(self)

    def test_a_file_saved_before_the_doubt_does_not_count_whatever_time_it_names(self):
        """The clock of the Mac is slow, or he typed the wrong hour: the clean guard names a time after the doubt, and its file is older than the doubt's."""
        for step in self.STEPS:
            self.at(step)
            old = self.root / "clean before.json"
            old.write_text(json.dumps({**self.guard, "captured_at": at(50)}))
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), captured_at=at(0))), ASKED)
            self.assertEqual(self.give(step, old), OLDER)
            self.assertIn("saved on this Mac before", next(x for x in self.lines if "this_file" in x)["this_file"])
            self.assertOpen(step, True, "")
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
            restart(self)

    def test_a_doubt_whose_file_the_disk_does_not_show(self):
        step, real = self.STEPS[0], sr.saved_at
        self.at(step)
        self.give(step, self.of(row("CRASHED", PAST)))

        def saved(path):
            if "guard-doubt" in str(path):
                raise sr.Refused("GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN")
            return real(path)
        with patch.object(sr, "saved_at", saved):
            self.assertEqual(self.give(step, {**self.guard, "captured_at": at(0)}), "GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN")
        with self.assertRaisesRegex(sr.Refused, "GUARD_DOUBT_NOT_READ"):
            sr.saved_at(self.root / "nothing")
        self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))

    def test_the_clock_fell_back(self):
        """rt-revenant old_guards.py, case 3: the line is written, and the guard from ten minutes before the doubt is given when the slow clock reaches it."""
        # Ninety minutes on: late in a Los Angeles evening the reserve before a one-time step is over by then, and every refusal rightly says so first. The reserve has its own tests (round28_time.Reserve).
        for step, minutes in itertools.product(self.STEPS, (1, 10, 29)):
            self.at(step)
            self.enterContext(r27.r26.patch.object(sr, "reserve_ahead", lambda run: None))
            clock = r27.r26.rs.own_clock(self)
            go = lambda n, clock=clock: clock.__setitem__(0, clock[0] + dt.timedelta(minutes=n))  # noqa: E731
            go(90)
            old = at(-60 * minutes)
            self.assertEqual(self.give(step, self.of(row("CRASHED", PAST), captured_at=at(0))), ASKED)
            go(-60)
            self.assertEqual(self.give(step, {**self.guard, "captured_at": at(0)}), AHEAD)
            go(60 - minutes)
            self.export = {**self.export, "captured_at": at(0)}
            self.assertEqual(self.give(step, {**self.guard, "captured_at": old}), UNCLEAR if minutes > 1 else OLDER, minutes)
            self.assertOpen(step, True, "")
            if minutes > 1:
                self.assertIn("Wait until the time in this line is over", next(x for x in self.lines if "that_is_in" in x)["how"])
            go(minutes + 1)
            self.assertEqual(self.give(step, {**self.guard, "captured_at": old}), OLDER)
            self.export = {**self.export, "captured_at": at(0)}
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
            restart(self)


class WhatIsLeftToBeDone(Guard):
    def held(self):
        m, _ = sr.load_manifest(self.run)
        return sr.held_by(types.SimpleNamespace(d=self.run, m=m, key=sr.KEYSTORE.get_key(m["run_id"]), chain=self.begun(None)))

    def test_a_guard_that_stated_a_fact_holds_until_its_step_is_begun(self):
        for step, (file, fact) in itertools.product(self.STEPS, ((lambda: self.of(row("CRASHED", PAST)), RAN), (lambda: {**self.guard, "railway_config_apply_used": True}, USED),
                                                                 (lambda: {**self.of(row("CRASHED", PAST)), "note": 1}, RAN))):
            self.at(step)
            self.assertIsNone(self.held())
            self.give(step, self.of(row("CRASHED", "listener")))
            self.assertIsNone(self.held())  # a wrong word says nothing of Compliance
            self.give(step, file())
            got = self.held()
            self.assertEqual((sorted(got), got["step"], got["code"]), (["code", "how", "step"], step, ASKED))
            for word in (fact, "change nothing on Railway", "contact the coordinator", "read the guard and the production export again"):
                self.assertIn(word, got["how"])
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
            self.assertIsNone(self.held())
            restart(self)

    def test_something_done_by_hand_holds_until_the_step_is_closed(self):
        step = self.STEPS[1]
        self.at(step)
        self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
        m, _ = sr.load_manifest(self.run)
        run = types.SimpleNamespace(d=self.run, m=m, key=sr.KEYSTORE.get_key(m["run_id"]), chain=self.begun(None), wrote=[])
        sr.write_doubt(run, step, {"kind": "HAND_DEPLOYMENT", "facts": [], "why": "x", "guard_captured_at": None, "the_file_says": []}, "ab")
        got = sr.held_by(run)
        self.assertEqual((got["step"], got["code"]), (step, "HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR"))
        self.assertTrue(got["how"].startswith("change nothing on Railway: no commit, no rollback, no deploy, no redeploy"))
        self.assertIn("Call the coordinator", got["how"])
        with patch.object(sr, "chain_state", lambda chain: {step: "PASS"}):
            self.assertIsNone(sr.held_by(run))
        with patch.object(sr, "read_doubt", lambda run, e: (None, "it could not be read")):
            self.assertEqual(sr.held_by(run)["code"], "GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN")
        with patch.object(sr, "read_doubt", lambda run, e: (None, "it is empty")):
            self.assertIsNone(sr.held_by(run))


class ByHand(unittest.TestCase):
    # The other steps of the sitting whose actions hold one of the words, and why they order nothing of it on Railway.
    ORDER_NONE = {"baseline": "it only reads", "merge": "a merge on GitHub", "new-resources": "it only reads", "secret-provision": "the writer's calls are --skip-deploys", "decisions": "none"}

    def test_every_step_that_orders_a_commit_or_a_deployment_asks(self):
        steps = {s["name"]: " ".join(s["actions"]) for s in K.sitting_runner.STEPS if s["name"] != "admission"}
        with_a_word = {n for n, text in steps.items() if re.search(r"(?i)\b(re)?deploy\w*|\bcommit\b", text)}
        asks = {n for n in steps if sr.asks_by_hand(types.SimpleNamespace(m={"kind": "sitting"}), n)}
        self.assertEqual(with_a_word - set(self.ORDER_NONE) - asks, set())
        self.assertEqual(asks, {"production-branch-repoint", "closed-configuration", "secret-commit", "compliance-commission", "ledger-switch", "routing", "owner-limits", "owner-activation:ledger", "owner-activation:legal",
                                "owner-activation:compliance", "owner-activation:finance", "owner-activation:seo", "control-activation", "crash-notification", "schedule-activation", "portal", "capacity"})
        self.assertEqual({n for n in [*steps, "admission"] if sr.asks_by_hand(types.SimpleNamespace(m={"kind": "admission"}), n)}, {"baseline", "capacity"})  # its steps that read production


if __name__ == "__main__":
    unittest.main()
