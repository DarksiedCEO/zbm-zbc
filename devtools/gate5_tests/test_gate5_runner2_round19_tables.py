"""Round 19, class F (brief gate5-runner2-round19.md): the deletion mutants of round 18 prove only that a changed table differs from its
pin. Here, per table entry, a behavioural case: the real code on one input has the literal outcome of oracle_cases.py, and another
outcome when it reads the table without the entry (the entry stays in the file: the rule is simply not enforced). The entries
that no case notices are listed below, each with its reason."""
import collections
import datetime as dt
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import behaviour_cases as B  # noqa: E402
import oracle_cases as OC  # noqa: E402
import oracle_tables as O  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import table_pins as P  # noqa: E402
import test_gate5_runner2_round18_tables as r18  # noqa: E402

WHY_NOT = {  # table -> (how many of its entries no case notices, why)
    **{t: (n, "read only while the module loads, to build " + into + ", whose entries have their cases") for t, n, into in (
        ("sitting_runner.OWNER_ORDER", 5, "STEPS and HEALTH_STEPS"), ("sitting_runner.CONTROL_KEYS", 4, "STAGED_EXTRA"),
        *[("sitting_runner." + x, 4, "GUARD_TABLE") for x in ("_IN_WORK", "_IT_RUNS", "_IT_ENDED", "_NOT_BEGUN")],
        ("sitting_runner.GUARD_KEY_NAMES", 8, "_GUARD_MARKS"), ("sitting_runner.GUARD_SHARED_KEYS", 3, "_GUARD_MARKS"),
        ("freeze_plan.EXISTING", 4, "ALL_SERVICES (the other three also name the untouched services of a plan)"),
        ("freeze_plan.STEP_NAMES", 25, "BLOCK_NAMES"), ("freeze_plan.DEPLOY_FIELDS", 17, "DEPLOY_KEYS and NULLABLE_FIELDS"),
        ("freeze_plan.BUILD_FIELDS", 8, "BUILD_KEYS and NULLABLE_FIELDS"))},
    "freeze_plan.DEPLOY_EXCLUDED": (1, "a note for the reader: no code reads it (a test compares it with Railway's documented schema)"),
    "freeze_plan.DEPLOY_OBSERVED": (2, "a note for the reader: no code reads it (a test compares it with Railway's documented schema)"),
    "freeze_plan.LATEST_DEPLOYMENT_KEYS": (1, "the optional keys, one: log_ends_at; each rule of it is in round23b_ended (test_the_freeze, test_failed)"),
    "credential_plan.REQUIRED": (7, "names forbidden on backup-trigger: plan() and names_precheck refuse any name there but its two, before REQUIRED is asked"),
    "capacity_report.BESIDE_THE_MEASUREMENT": (2, "what the close file holds beside the measurement: test_gate5_runner2_round25_screen.TheOtherPrograms"),
    "freeze_plan.BYTE_ORDER_MARK": (2, "one line on a screen: test_gate5_runner2_round25_screen.TheOtherPrograms"),
    "sitting_runner.DOUBT_LOOK": (2, "one line on a screen: round26_guard.test_he_is_sent_to_what_the_doubt_is_about"),
    "sitting_runner.GUARD_TABLE": (23, "UNKNOWN is also the answer for what is not in the table, and past config.load is FATAL beside any word: round26_guard has every word at every place through the real begin"),
    "sitting_runner.GUARD_PLACES": (4, "what each accepted word says, on a screen; that it is accepted: round26_guard"),
    "sitting_runner.DOUBT_KEYS": (12, "the keys of a doubt file: round26_guard.test_files_that_are_no_doubt"),
    "sitting_runner.WHILE_STAGED": (6, "what a refusal says while something is staged: round29_staged, round30_crew.WhileStaged"),
    "sitting_runner.DECLINED": (3, "what a declined question says, on a screen: round27_questions has every question"),
    "sitting_runner.DOUBT_KINDS": (4, "the kinds of a doubt file: round26_guard.test_files_that_are_no_doubt"),
    "sitting_runner.NOT_JUDGED": (1, "one line on a screen: round26_guard.test_a_file_that_is_no_clean_text"),
    "sitting_runner.CRASH_OF_AN_OLD_ONE": (1, "one line on a screen: test_gate5_runner2_round25_screen.OneCodeTwoMeanings"),
    "sitting_runner.ORDERS": (5, "keys of lines that give an order: runner2_support.on_the_screen refuses an order behind a record, wherever one is printed"),
    "sitting_runner.HEALTH_STEPS": (1, "owner-activation:seo: its evidence kind has the same refusal code of its own"),
    "sitting_runner.ENDS": (18, "the class and the text of each of the 9 causes, for the reader (round20_ends compares them); that a name is in the table has its case"),
    "sitting_runner.BY_HAND_STEPS": (17, "which steps ask: round28_guard.ByHand compares them with the actions of every step"),
    "sitting_runner.NEEDS_THE_COMMAND_LINE": (2, "which begins ask: round28_small.TheCommandLine goes through every step"),
    "credential_plan.PASTED_NAMES": (4, "round28_small.HiddenEntries has a pasted line for each"),
    "credential_plan.PROGRAM_FILES": (6, "round28_small.OurOwnFiles reads each file of the program"),
    "sitting_runner.OUR_FILES": (4, "which files of the runner are recognised: test_gate5_runner2_round26_small.Files"),
    "sitting_runner.CAPACITY_CLOSE": (2, "the two keys of the sitting that are measured, a second time (they are CAPACITY_MEASURED): round27_rules.Example.test_the_keys_of_capacity"),
    "sitting_runner.FIRST_DUE_STEPS": (2, "CLOCK_RULES is built from them when the program is loaded, and has its own cases; what comes after them: test_gate5_runner2_round25_state.TooLate"),
    "sitting_runner.EXPORT_AND_NO_GUARD": (4, "each of the four steps: round28_time.FatalWordsInAnExport"),
    "sitting_runner.CLOCK_RULES": (5, "where a rule holds for one kind of run and not for the other: round28_time has the whole table and an admission run"),
    "sitting_runner.NEVER_OURS": (2, "the two names macOS writes: round28_witness.WhatElseIsHere"),
    "sitting_runner.KEPT_NOWHERE": (1, "one line on a screen: test_gate5_runner2_round23_kept_nowhere"),
    "sitting_runner._CORE": (8, "names on a screen: the row of backup-proof in MUST_RUN_FIRST"),
    "sitting_runner.STOP_EXIT": (2, "the exit status of the real `stop`: test_gate5_runner2_round22_state.StopAlwaysWorks"),
    "sitting_runner.DEPLOY_AGAIN": (9, "which refusals name every service at once: test_gate5_runner2_round22_time.OneCommitPerService, test_gate5_runner2_round23b_all"),
    "sitting_runner.LOG_FIELDS": (35, "the keys of each kind of line; without one of them an honest line is refused: test_gate5_runner2_round30_activation, and the lines of the real programs in test_gate5_runner2_round30_real"),
    "sitting_runner.OWN_VOLUME": (2, "the words of the two mails: test_gate5_runner2_round31_words.TheTroubles.test_the_own_volumes_of_the_two"),
    "sitting_runner.FILLS_UP": (2, "a store and a start that are half full: test_gate5_runner2_round31_words.TheTroubles"),
    "sitting_runner.FOR_INFORMATION": (2, "mails about something good: test_gate5_runner2_round31_words.TheTroubles.test_the_same_word_twice_and_a_long_one"),
    "sitting_runner.DEPLOYS": (4, "whose advice names a deployment: test_gate5_runner2_round31_words.TheTroubles.test_no_advice_breaks_what_is_under_way"),
    "sitting_runner.TROUBLES": (108, "the word and the advice of each trouble by hand: test_gate5_runner2_round31_words.TheTroubles, and the words of the mails: round27_orders"),
    "sitting_runner.LOG_REFUSED": (4, "the line of a program that did not start, whole: test_gate5_runner2_round30_activation.OneOwner"),
    "sitting_runner.OWNER_HEALTH_KEYS": (2, "the old form that only the frozen test_sitting_runner still gives (r30/TEXTS-B.md, part 3); no close takes it: test_gate5_runner2_round30_activation"),
    "sitting_runner.STAGED_EXTRA": (2, "each owner's activation: test_gate5_runner2_round30_activation.OneOwner.test_no_close_takes_the_old_form"),
    "sitting_runner.CANNOT_RUN": (7, "the same table by hand, and every step walked with it: test_gate5_runner2_round30_one_rule"),
    "sitting_runner.COORDINATOR_OPEN_WORDS": (1, "FOUND_OPEN: the walk's coordinator says OPENED; both, and every other word: test_gate5_runner2_round31_words.EveryWord"),
    "sitting_runner.OBSERVER_LAST_WORDS": (1, "ALERTS_GO_ON: the walk's observer had no trouble; test_gate5_runner2_round31_words.EveryPart"),
    "sitting_runner.OWNER_OPEN_WORDS": (2, "the two words of an owner that was opened again: the walk opens once; test_gate5_runner2_round31_words.EveryWord, and the real programs in test_gate5_runner2_round30_real"),
    "sitting_runner.EVIDENCE_KINDS": (16, "the readback of schedule-activation (its logs are read later, and are judged too: test_gate5_runner2_round22_time asks each instant alone); captured_at of five exports (round 30: that of a close too), of writer_export, of commission_export, and of the exports inside the staged and the capacity file: export_for checks the same instant itself; code and ids "
                                          "of decisions, writer_state and attest: empty or unused, these kinds have no instant and no id"),
}


class EveryEntryIsEnforced(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.patches = rs.merge_patches()
        for p in cls.patches:
            p.start()
        cls.cases = B.all_cases()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()

    def test_every_case_has_its_literal_outcome(self):
        self.assertEqual({c: self.cases[c]() for c in OC.CASES}, {c: want for c, (want, _) in OC.CASES.items()})

    def test_the_outcomes_do_not_depend_on_the_day(self):
        later = B.all_cases(dt.datetime(2027, 7, 2, 6, 58, tzinfo=dt.timezone.utc))  # another season, just before a Los Angeles midnight
        self.assertEqual({c: later[c]() for c in OC.CASES}, {c: want for c, (want, _) in OC.CASES.items()})

    def test_every_entry_has_a_case_or_a_reason(self):
        every = collections.Counter((m + "." + n, *place) for m, t in O.TABLES.items() for n, v in t.items() for place in P.parts(v))
        proven = collections.Counter(e for _, entries in OC.CASES.values() for e in entries)
        without = collections.Counter((t, *place) for t, places in OC.WITHOUT.items() for place in places)
        self.assertEqual(proven + without, every)
        self.assertEqual({t: len(places) for t, places in OC.WITHOUT.items()}, {t: n for t, (n, _) in WHY_NOT.items()})
        self.assertGreater(sum(proven.values()), 2300)

    def test_an_entry_that_is_not_enforced_is_noticed(self):
        """The mutants: one per entry, the table read without it."""
        silent, crashed = [], 0
        for c, (want, entries) in OC.CASES.items():
            for table, *place in entries:
                module, _, name = table.partition(".")
                with B.without(r18.MODULES[module], name, *place):
                    got = self.cases[c]()
                if got == want:
                    silent.append((c, table, place))
                crashed += got.startswith("CRASH")
        self.assertEqual(silent, [])
        self.assertLess(crashed, 145)  # the rest change the answer itself: another refusal, or none (round 28: 20 more tables that are read by name, STEP_MINUTES and CLOCK_RULES)

    def test_a_check_that_is_removed_is_noticed(self):
        """The entry kept, the check gone: need() no longer refuses the code a refusal case expects."""
        real, silent, n = {m: m.need for m in (sr, sr.freeze_plan)}, [], 0
        for c, (want, _) in OC.CASES.items():
            code = re.sub("^refused:", "", want)
            if not want.startswith(("refused:", "BASELINE_", "STAGED_")) or c.startswith("credential") or code == "ENDED":
                continue
            n += 1  # (ENDED: the case's own stand-in for the end of a run, not a need())
            with patch.object(sr, "need", lambda ok, k, r=real[sr], code=code: None if str(k)[:160] == code else r(ok, k)), \
                    patch.object(sr.freeze_plan, "need", lambda ok, k, r=real[sr.freeze_plan], code=code: None if str(k)[:160] == code else r(ok, k)):
                if self.cases[c]() == want:
                    silent.append(c)
        self.assertGreater(n, 180)
        self.assertEqual({c: OC.CASES[c][0] for c in silent}, RAISED_ELSEWHERE)


# These codes do not come from need() of the two modules, so this mutant cannot take their check away; the mutant above (the entry not
# enforced) covers them: capacity_report has a need() of its own, freeze_plan raises the text one directly, the case raises the halting ones.
RAISED_ELSEWHERE = {
    **{"capacity|" + c: "refused:CAPACITY_" + c for c in (
        "ALL_FIVE_STORES_REQUIRED", "FRESH_MEASUREMENT_REQUIRED", "MEASUREMENT_SCHEMA", "NONNEGATIVE_BYTE_COUNTS_REQUIRED", "STORE_MEASUREMENT_SCHEMA")},
    # N24: capacity_report gives the refusal whole; the runner raises it with what to do, without a need() of its own
    **{"capacity holds|" + r: OC.CASES["capacity holds|" + r][0] for r in ("HALF_OF_THE_BYTE_LIMIT_REACHED", "HALF_OF_THE_FILE_LIMIT_REACHED", "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP",
                                                                          "GROWTH_IS_NOT_MEASURED_HERE")},
    **{"decision|bad text in " + k: "refused:DECISIONS_TEXT_CHARACTER:\"D01-a\":NOT_OUR_WORDS" for k in ("decided_by", "question", "resolution")},
    **{"the guard says|" + c + " typed": "refused:%s|asked:%s|halted:%s" % (c, phrase, c) for c, phrase in (
        ("COMPLIANCE_STARTED_PAST_CONFIG_LOAD", "COMPLIANCE RAN PAST CONFIG.LOAD"), ("RAILWAY_CONFIG_APPLY_USED", "RAILWAY CONFIG APPLY WAS USED"))},
    **{"one time|sitting " + s: "refused:ONE_TIME_STEP_ALREADY_STARTED" for s in ("secret-provision", "compliance-commission")},  # round 26: need_the_latch names the run that holds it
    # round 26: guard_fatal_first raises this with the rows and what to do, without a need() of its own
    **{"guard|deployment " + s: "refused:COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN" for s in ("BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "SUCCESS", "WAITING")},
    # round 22 (Q-b): guard_faults names every fault itself
    **{"compliance-commission|commission_guard||without " + k: "refused:GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN" for k in ("staged_on_compliance", "unrelated_staged_changes")},
    # round 22: the case itself says whether the refusal told what to do
    **{"registry says|" + c: "refused:%s|says what to do:True" % c for c in ("EVIDENCE_REGISTRY", "EVIDENCE_REGISTRY_BROKEN", "EVIDENCE_REGISTRY_MISSING", "EVIDENCE_REGISTRY_UNANCHORED",
        "EVIDENCE_REGISTRY_ANCHOR_INVALID", "JSON_TOO_DEEP", *("EVIDENCE_MARKER_" + x for x in ("NOT_A_REGULAR_FILE", "TOO_LARGE", "NOT_UTF8", "MALFORMED", "DUPLICATE_KEY",
            "NON_FINITE_NUMBER", "NOT_AN_OBJECT", "TOO_MANY_VALUES", "BAD_CHARACTER")))}}


if __name__ == "__main__":
    unittest.main()
