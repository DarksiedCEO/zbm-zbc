"""Round 21, item G (J3, J6, J7, J10, J15, J16, J25, J26): what the runner tells the operator, and the reader of a damaged guard. Synthetic data only."""
import ast
import contextlib
import copy
import datetime as dt
import importlib
import inspect
import io
import json
import os
import signal
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import lost_runs as L  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18r  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402
from test_gate5_runner2_round20_ends import first_of  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402

refused, STEPS = r18.refused, landed.STEPS
CONFIRM = sr.confirm


class Lost(claim.Commands):
    def test_the_checklist_has_this_list(self):
        self.assertEqual(L.written(), L.listed())
        for what, test in L.LOST_RUNS:
            module, cls, name = test.split(".")
            source = inspect.getsource(getattr(getattr(importlib.import_module(module), cls), name))
            self.assertIn("lost-run list", source, (test, "says there that it shows a row of the list"))
        self.assertEqual(len({t for _, t in L.LOST_RUNS}), len(L.LOST_RUNS))

    def test_ctrl_c_at_the_question_of_a_close(self):
        """On the lost-run list: the approved rule (a signal while a step is begun ends the run); the question is not exempt."""
        self.assertIsNone(self.begin(self.seen_at_baseline))
        wrong = {**self.seen_at_baseline, "ledger": claim.made("ledger", 1)}

        def ctrl_c(prompt, right):
            os.kill(os.getpid(), signal.SIGINT)
            return right
        self.answer = ctrl_c
        self.assertIn("STEP_FAILED_STOPPED:" + claim.REPOINT, self.finish(wrong))
        self.assertTrue(sr.status(self.run)["stopped"])

    def test_the_hour_before_the_first_due(self):
        """On the lost-run list: 60 minutes before 11:00 UTC, not at it."""
        due = dt.datetime(2026, 12, 25, 11, tzinfo=dt.timezone.utc)
        for facts in ({"first_due_utc_seconds": int(due.timestamp())},):
            run = types.SimpleNamespace(chain=sr.Chain([{"step": "closed-configuration", "status": "PASS", "facts": facts}], "0" * 64, False))
            for hour, minute, second, code in ((9, 59, 59, None), (10, 0, 0, None), (10, 0, 1, "FIRST_DUE_TOO_SOON"), (11, 0, 1, "FIRST_DUE_IN_PAST")):
                self.assertEqual(refused(sr.first_due_ahead, run, due.replace(hour=hour, minute=minute, second=second)), code)

    def test_the_six_hours(self):
        """On the lost-run list: the 6 hours count from the last full comparison."""
        self.history(claim.REPOINT, "merge", "new-resources")
        run = sr.open_run(self.run, self.plan)[0]
        at = dt.datetime.fromisoformat(sr.chain_record(run.chain, "new-resources", "PASS")["at"])
        for hours, code in ((5.99, None), (6.01, "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY")):
            self.assertEqual(refused(sr.six_hour_rule, run, "closed-configuration", at + dt.timedelta(hours=hours)), code)


class Advice(landed.Landed):
    test_every_operator_step = test_decisions = None

    def next(self):
        return sr.status(self.run)["open_step"]["next"]

    def test_a_commissioning_that_did_not_finish(self):
        """J3, on the lost-run list. The image's own program refuses a second start (EMPTY_STORE_REQUIRED)."""
        self.history(*STEPS[:STEPS.index("compliance-commission")])
        rs.chain_begin(self.run, self.plan, "compliance-commission")
        said = self.next()
        for x in ("perform the actions that are not done yet", "did not print COMMISSIONED_CLOSED: do NOT run it again", "--result FAIL", "contact the coordinator"):
            self.assertIn(x, said)
        self.assertIn("EMPTY_STORE_REQUIRED", (GATE5 / "compliance_commission.py").read_text())

    def test_a_writer_that_did_not_finish(self):
        """J16 (rt-puppeteer p3): status told the operator to close PASS."""
        self.history(*STEPS[:STEPS.index("secret-provision")])
        rs.chain_begin(self.run, self.plan, "secret-provision")
        f = self.run / "writer-state.json"
        for text, says, never in ((None, "cannot tell whether the writer was released", "it ran: close"),
                                  ('{"status": "COMPLETE_HOLD", "completed_names": ["ledger.LEDGER_CALLERS"]}', "close secret-provision --result PASS", "FAIL"),
                                  ('{"status": "COMPLETE_HOLD", "completed_names": ["ledger.LEDGER_CALLERS", "legal.LEGAL_LINK_TAG_KEY"]}', "WRITER_NOT_COMPLETE:2_OF_1_WRITES", "--result PASS"),
                                  ('{"status": "COMPLETE_HOLD", "completed_names": ["ledger.NOBODY"]}', 'WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:\\"ledger.NOBODY\\":NOT_OUR_WORDS"', "--result PASS"),
                                  ('{"status": "COMPLETE_HOLD"}', "did NOT finish", "--result PASS"),
                                  ('{"status": "UNKNOWN"}', 'did NOT finish (its state file says "UNKNOWN")', "PASS"), ('{"status": "PREFLIGHT"}', 'did NOT finish (its state file says "PREFLIGHT")', "PASS"),
                                  ('{"status": 5}', "did NOT finish", "PASS"), ("{}", "did NOT finish", "PASS"), ('{"status": "CLOSE PASS\\nNOW"}', "did NOT finish", "--result PASS"),
                                  ('{"status": "COMP', "is damaged: it does not say what the writer did", "give status again")):
            if text is not None:
                f.write_text(text)
            self.assertIn(says, self.next(), text)
            self.assertNotIn(never, self.next(), text)
            self.assertNotIn("\n", self.next())


class Receipt(run20.Base):
    def test_the_receipt_is_shown_and_has_a_way_out(self):
        """J25: a deployment's id pasted as the receipt of the test alert."""
        ev, run, now = self.at("control-activation", "staged")
        i = str(uuid.uuid4())
        ev = rs.with_receipt(ev, i)
        with rs.before_the_merge():
            note, facts = sr.verify_facts("staged", ev, run.d, self.frozen, step="control-activation", ctx=run, now=now)
        self.assertIn('alert delivery receipt id "%s" (compare it with the alert mail, not with a deployment)' % i, note)
        end, run, now = self.at("capacity", "capacity")
        run = copy.copy(run)
        run.chain = sr.Chain([{**r, "facts": facts} if (r["step"], r["status"]) == ("control-activation", "PASS") else r for r in run.chain], "0" * 64, False)
        self.deploy(end, "observer", {**self.new(end["end_state_export"]["captured_at"]), "id": i})
        with self.assertRaises(sr.Refused) as c:
            sr.verify_facts("capacity", end, run.d, self.frozen, step="capacity", ctx=run, now=now)
        self.assertEqual(str(c.exception), "ID_IS_A_RECEIPT_ID:deployment:observer")
        self.assertIn("Redeploy observer", c.exception.more[0]["how"])
        self.assertIsNone(self.verify("capacity", "capacity", self.deploy(end, "observer", self.new(end["end_state_export"]["captured_at"])), run, now))


class KeyItemGone(r18.Base):
    def test_stop_works_without_it(self):
        """J6, on the lost-run list: the run's key (or head) is not in the key store any more."""
        for gone in ("get_key", "get_head"):
            self.new_run("baseline", "decisions")
            run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
            with patch.object(self.ks, gone, side_effect=sr.Refused("KEYSTORE_ITEM_MISSING")):
                self.assertEqual(self.status()[1]["stopped"], "UNKNOWN")
                self.assertEqual(refused(self.call, "begin", "merge"), "KEYSTORE_ITEM_MISSING")
                out, typed = io.StringIO(), []
                with contextlib.redirect_stdout(out), patch.object(sr, "confirm", typed.append):
                    self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 3)
                self.assertEqual(typed, ["STOP " + run_id[:8]])
                last = json.loads(out.getvalue().splitlines()[-1])
                self.assertIn("changes nothing until then", last.pop("next"))
                self.assertEqual(last, {"run": "STOPPED", "anchored": False, "why": "KEYSTORE_ITEM_MISSING", "held_by": ["MARKER", "KEY_STORE", "STOP_FILE"]})
                self.assertIs(self.status()[1]["stopped"], True)
            self.stop_file.unlink()
            self.assertIs(self.status()[1]["stopped"], True)  # the marker holds it, also when the item is back
            self.assertIn("RUN_STOPPED", refused(self.call, "begin", "merge"))

    def test_not_confirmed_stops_nothing(self):
        self.new_run("baseline")
        with patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_ITEM_MISSING")), patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")):
            self.assertEqual(refused(sr.main, ["stop", "--run", str(self.run), "--plan", str(self.plan)]), "NOT_APPROVED")
        self.assertIs(self.status()[1]["stopped"], False)
        with patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_READ_FAILED")), contextlib.redirect_stdout(io.StringIO()):  # round 22 (L13): the anchor is enough
            self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 3)  # round 23 (N11): the records come with the next `stop`
        self.assertIs(self.status()[1]["stopped"], True)

    def test_not_there_is_said_twice(self):
        for answers, want, calls in (([44, 44], "KEYSTORE_ITEM_MISSING", 2), ([44, 0], None, 2), ([0], None, 1)):
            left, n = iter(answers), []

            def run_tool(args, code, ok=(0,), left=left, n=n, **k):
                n.append(1)
                rc = next(left)
                return rc, b"ab" if rc == 0 else b""
            with patch.object(sr, "run_tool", run_tool):
                self.assertEqual(refused(sr.MacKeychain()._read, "x"), want)
            self.assertEqual(len(n), calls)


class GuardReader(r19f.Files):
    """J10 (rt-puppeteer p1, rt-gremlin guard_shift) and J26 (rt-siphon)."""

    def damaged(self):
        text = json.dumps({**self.guard, "railway_config_apply_used": True})
        i = text.index('"railway_config_apply_used"')
        return {"a lost quote": text.replace('"compliance_deployments', 'compliance_deployments', 1), "a quote too many": '"' + text, "a quote in a note": '{"note": "3" pipe", ' + text[1:],
                "start cut off": text[3:], "start cut off by two": text[2:], "a comma twice": text.replace(", ", ",, ", 1), "no comma": text[:i].rstrip(", ") + " " + text[i:],
                "a quote before the fact": text[:i] + '" ' + text[i:]}

    @rs.types_the_phrase()
    def test_the_begin_refuses_each_of_them(self):
        """Round 26: damaged is damaged; nothing in it is judged, and nobody is asked."""
        self.at("secret-commit")
        for name in self.damaged():
            for step in self.STEPS:
                self.at(step)
                self.assertEqual(self.begin_step(step, self.text(self.damaged()[name]), self.ev(self.export)), "EVIDENCE_MALFORMED", (name, step))
                self.assertOpen(step, True, name)

    def test_a_quote_behind_a_backslash_starts_no_token(self):
        """1.9 MB of quote and backslash took 8 s: each quote read 200 characters ahead. Compared with an ordinary text of the same size."""
        import time

        def work(unit):
            took = []
            for _ in range(4):
                t0 = time.process_time()
                list(sr.placed_keys(unit * (200_000 // len(unit))))
                took.append(time.process_time() - t0)
            return min(took)
        self.assertLess(work('"\\') / work('"a": 1, '), 3)

    def test_one_character_less_or_more_anywhere(self):
        """No such change makes a clean guard of one that states the fact, unless it stands in its own key or value."""
        self.at("secret-commit")
        text = json.dumps({**self.guard, "railway_config_apply_used": True})
        own = range(text.index('"railway_config_apply_used"') - 1, text.index("true") + 5)

        def safe(changed):
            obj, wrong = sr.guard_in_form(changed.encode(), "compliance_guard")
            return wrong is not None or "RAILWAY_CONFIG_APPLY_USED" in sr.guard_facts(obj)
        for i in [i for i in range(len(text)) if i not in own]:
            self.assertTrue(safe(text[:i] + text[i + 1:]), text[max(0, i - 9):i + 9])
            for more in ('"', "'", ",", "\\"):
                self.assertTrue(safe(text[:i] + more + text[i:]), (more, text[max(0, i - 9):i + 9]))

    def test_words_in_a_value_are_no_key(self):
        for value in ("the guard says railway_config_apply_used: true", "the guard says 'railway_config_apply_used': true", "{'railway_config_apply_used': True}",
                      '{"railway_config_apply_used": true}', 'he read "stopped_at": "listener"', ", 'deployment_status': 'SUCCESS'"):
            text = json.dumps({"limitations": [value], "x": 1})[:-1] + ",,}"
            self.assertEqual(str(sr.guard_in_form(text.encode(), "compliance_guard")[1]), "EVIDENCE_MALFORMED", value)
        text = "say 'a': 1, 'b': 2 \"c\": 3 \"d\" \"e\": 4\n\"f\" : 5 true \"g\": 6 word \"h\": 7"
        self.assertEqual(first_of(sr.placed_keys(text)), ["c", "e", "f", "g", "b"])

    def test_where_a_key_can_stand(self):
        for before, yes in (("", True), ("{", True), ("[1, ", True), ("}", True), ("] ", True), ("7 ", True), ("true ", True), ("null\t", True), ("x\n", True), ('"x" ', True),
                            ("word ", False), ("a: ", False), ("\\", False), ("(", False)):
            text = before + '"stopped_at" : 1'
            self.assertEqual(first_of(sr.placed_keys(text)), ["stopped_at"] if yes else [], before)

    def test_the_work_grows_with_the_text_only(self):
        """Counted: how far the reader looks, not how long it takes. One kind of quote alone was looked for to the end of the text, each time."""
        import time
        for unit in ('"a": 1, ', '"', "'a' ", "\"'", '\\"', '"a"' + " " * 70, '"' + "x" * 199):
            took = []
            for size in (20_000, 160_000):
                best = []
                for _ in range(4):
                    t0 = time.process_time()
                    sr.guard_key_named((unit * (size // len(unit) + 1))[:size])
                    best.append(time.process_time() - t0)
                took.append(min(best))
            self.assertLess((took[1] - 0.005) / took[0], 24, unit)


for _n in [n for n in dir(r19f.Files) if n.startswith("test") and n not in vars(GuardReader)]:
    setattr(GuardReader, _n, None)
del _n


# What a refusal's last word is, when it is computed. Never free text of a file: a word there can look like advice (J15).
LAST_WORD = {
    "a service's name, a step's name or a decision's id": """
        BASELINE_DEPLOY_DRIFT:* BASELINE_DRIFT:* BASELINE_SERVICE_ID_DRIFT:* BASELINE_SOURCE_DRIFT:* BASELINE_TCP_PROXY_DRIFT:* CONVERGE_STAGED_MISSING:* DEPLOYMENT_CREATED_AFTER_READBACK:*
        SUPERVISOR_LOG_ROW:* SUPERVISOR_LOG_LINE:* SUPERVISOR_LOG_OF_ANOTHER:* SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:* SUPERVISOR_LOG_ORDER:* SUPERVISOR_LOG_TIME:* THE_OBSERVER_TOLD_A_TROUBLE:* SUPERVISOR_DID_NOT_START:* OWNER_NOT_CLOSED_AND_NEW:* OWNER_NOT_OPEN:*
        THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:* THE_EXPORT_SHOWS_NO_CRASH:*:* DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:* DEPLOYMENT_CREATED_AT_CHANGED:* DEPLOYMENT_CREATED_AT_INVALID:* DEPLOYMENT_GONE:* DEPLOYMENT_NOT_AFTER_BEGIN:* DEPLOYMENT_NOT_AFTER_THE_COMMIT:* DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:*
        DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:* BEFORE_WAS_MADE_AFTER_THE_BEGIN:* ONE_TIME_LATCH_LOST:* ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE:* GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:*_OF_* ID_IS_A_*_ID:*:* ID_IS_A_*_ID:deployment:* IMAGES_BEFORE_COMMIT:* IMAGE_DIGEST:* IMAGE_DIGEST_OF_ANOTHER_SERVICE:*:* IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:*
        IMAGE_DIGEST_OF_TWO_SERVICES:*:* NOT_DEPLOYED:* NOT_DEPLOYED:*:* NOT_DEPLOYED_SINCE:*:* READBACK_DEPLOYMENT_ID:* READBACK_ID_OF_OTHER_SERVICE:*:* READBACK_IMAGE_NOT_REPOINT_IMAGE:*
        READBACK_NOT_PRODUCTION_*:* READBACK_REPLAYED:*:* READBACK_SCHEMA:* REPLACEMENT_NOT_CONFIRMED:* REPOINT_COMMIT:* REPOINT_IMAGE_CHANGED:* REPOINT_SCHEMA:* REPOINT_SOURCE:* ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:*
        COMMITTED_AT_NOT_RECORDED:* COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:* SECRET_COMMIT_STAGED_OVER_LIVE:* OPEN_DECISIONS:* ADMISSION_BLOCKED_BY_DECISIONS:* CONVERGE_VALUES_SCHEMA:* BINDING_NOT_INVENTORY:*""",
    "a field of the comparison; a variable's name stands behind names-missing: or names-extra:": """
        BASELINE_DRIFT_FIELDS:* COMMISSION_DRIFT:* CONVERGE_BEGIN_DRIFT:* END_STATE_NOT_THE_PLANS:* PLAN_DOES_NOT_CONVERGE:* ADMISSION_UNNAMED_CHANGE:*:*:* *:*""",
    "a variable's name, behind missing. or extra., or one the plan or the writer has": """
        SECRET_COMMIT_LIVE_NAMES:*:* CUSTODY_NOT_CONFIRMED:* CONVERGE_VALUE:*:* WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:* WRITER_NAMES_THAT_WERE_THERE_BEFORE:* WRITER_PRECHECK:*""",
    "a file of this repository or a run directory": """
        CODE_DRIFT:* CODE_FILE_MISSING:* CODE_UNLISTED:* IMAGE_SOURCE_DRIFT:* IMAGE_SOURCE_MISSING:* INPUT_DRIFT:* REVIEWED_HEAD_HAS_OTHER_CODE:* SITTING1_NOT_FOUND:* WRITER_CODE_DRIFT:* THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT:*""",
    "another refusal of ours": """
        *_* CAPACITY_* INVENTORY_* SECRET_COMMIT_* SITTING1_* NOT_READY:*:* NOT_READY:merge:* START_COMMAND_NOT_THE_PLANS:* START_COMMAND_OF_ANOTHER_DEPLOYMENT:* STEP_FAILED_STOPPED:*:* STEP_FAILED_STOPPED:*:*:* STOP_NOT_ANCHORED:*
        EVIDENCE_REGISTRY_UNREADABLE:* RUN_DIR_UNREADABLE:* RUN_STATE_UNREADABLE:* THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:*""",
    "the class of an error, an exit status, or NOTHING_DURABLE": """
        CANNOT_PRINT:* EVIDENCE_MALFORMED:* NOT_READY:*:REHEARSAL_FAILED:* RECORD_LINK_ERROR_RUN_STOPPED:* TERMINAL_UNAVAILABLE:* WRITER_PREFLIGHT_NOTHING_BEGUN:* INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY:*
        RUN_STOPPED* RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY* SITTING1_STOPPED* SITTING1_STOPPED:NOT_FOR_EVERY_RUN* STEP_FAILED_STOPPED:*:STOP_NOT_LATCHED*""",
}


class LastWord(unittest.TestCase):
    def test_every_refusal_that_ends_in_a_computed_part(self):
        found = r18r.Codes(ast.parse((GATE5 / "sitting_runner.py").read_text())).codes()
        listed = [c for block in LAST_WORD.values() for c in block.split()]
        self.assertEqual(sorted(c for c in found if c.endswith("*")), sorted(listed))

    def test_the_status_is_quoted_and_not_last(self):
        b, _ = rs.live_shape_export("sitting")
        run20.svc(b, "legal")["latestDeployment"] = {"id": str(uuid.uuid4()), "at": "2026-12-01T00:00:00Z", "status": "REDEPLOY_AND_EXPORT_AGAIN"}
        self.assertEqual(refused(fp.check_baseline, b, "sitting"), 'DEPLOYMENT_STATUS_NOT_KNOWN:legal:"REDEPLOY_AND_EXPORT_AGAIN":ASK_THE_COORDINATOR')


if __name__ == "__main__":
    unittest.main()
