"""Round 31 (rt-counterfeit R31-CF1 to CF4): a close accepts a closed list of last words; the lines come from the real modules; lines belong to the deployment beside them; schedule-activation waits for what a failing trigger needs.
Every expression with which the programs word their log is judged here by hand: a new one turns this red. Synthetic data only."""
import ast
import contextlib
import copy
import datetime as dt
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
COLD = ROOT / "deploy/docker/maintenance/cold"
sys.path[:0] = [str(ROOT / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round30_activation as act  # noqa: E402

CONTROL, SCHEDULE, OWNERS = act.CONTROL, "schedule-activation", act.OWNERS
RUN = "cold-" + "0" * 32
FAILED = "TEST_ALERT_NOT_ACCEPTED"

# By hand, from the programs: (file, how it is said, the expression) -> the words that a close may accept as the last ones of a service that is open, or () for none.
JUDGED = {
    ("coordinator.py", "tell", "'INTERRUPTED_WRITE_PUT_ASIDE'"): (), ("coordinator.py", "tell", "'FIRST_START'"): (), ("coordinator.py", "tell", "'START_OVER'"): (), ("coordinator.py", "tell", "'STAYS_SHUT_' + reason"): (),
    ("coordinator.py", "tell", "'OPENED'"): ("OPENED",), ("coordinator.py", "tell", "'FOUND_OPEN'"): ("FOUND_OPEN",), ("coordinator_rearm.py", "tell", "'OPENED'"): ("OPENED",),
    ("coordinator_rearm.py", "tell", "'REOPEN_BY_' + by"): (), ("coordinator_rearm.py", "tell", "'STAYS_SHUT_' + c.why_shut['reason']"): (),
    ("given_up.py", "tell", "'BACKUP_ENDED_' + ('COMPLETE' if value['complete'] else 'COPY_IN_DOUBT' if value['in_doubt'] else 'NOT_COMPLETE')"): (),
    ("self_open.py", "tell", "result"): ("FOUND_OPEN",),  # what judge returns: below
    ("self_open.py", "judge", "'FOUND_OPEN'"): ("FOUND_OPEN",), ("self_open.py", "tell", "'FOUND_OPEN'"): ("FOUND_OPEN",),  # the second: all is well again after trouble
    ("scheduled_trigger.py", "tell", "'BACKUP_REFUSED_' + value['word']"): (),  # the business may be open beside it: the line after it says so
    ("schedule_state.py", "why", "'why: %s, at %s, %s' % (r['word'], who, STAGES.get(r['stage'], 'at the step ' + r['stage']))"): (),  # a line of a mail
    **{("self_open.py", "judge", x): () for x in (
        "'BUSY'", "'FINE'", "'SETTLES'", "'REOPENS'", "'RUN_NOT_IDLE'", "'STAYS_SHUT_' + reason", "'STAYS_SHUT_INTERRUPTED_WRITE'", "'STAYS_SHUT_REARM_NOT_DONE'", "'STAYS_SHUT_TOO_OFTEN'",
        "'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now() - self.missing > PATIENCE else 'WAITS_FOR_AN_OWNER'",
        "'HAND_OVER_FINISHED'", "'WAITS_FOR_AN_APPLICATION'", "'STAYS_SHUT_A_SERVICE_WAS_DEPLOYED_AGAIN'", "'STAYS_SHUT_THE_ENTRANCE_IS_SHUT'",  # round 4 of the programs; the last two only in the role recover
        "'BOOKING_TAKEN_BACK'",  # a due whose backup began nothing: the business is as it was, and that is not what this word says
        "'RUN_NOT_IDLE' if c.front.opened and (not shut) else 'STAYS_SHUT_RUN_NOT_IDLE'")},
    ("owner.py", "why", "'EARLIER_RUN' if self.journal.recovered else 'NEW'"): ("EARLIER_RUN",),  # still there when it was opened again; NEW is overwritten by the first action
    ("owner.py", "why", "'EARLIER_RUN_LEFT_IN_ORDER'"): ("EARLIER_RUN_LEFT_IN_ORDER",), ("owner.py", "why", "body['action'].upper()"): ("PUBLISH",),
    **{("owner.py", "why", x): () for x in ("'UNEXPECTED'", "'STOP'", "word(exc)", "'DEPENDENCY_CALL_IN_DOUBT'", "'CHILD_ENDED'", "'NO_NOTE_' + word(exc)")},
    ("owner_rearm.py", "why", "word(exc)"): (), ("start_over.py", "why", "'START_OVER'"): (), ("left_in_order.py", "why", "'STOP'"): (), ("left_in_order.py", "why", "'LEFT_IN_ORDER'"): (),
    ("owner.py", "say", "'INTERRUPTED_WRITE_PUT_ASIDE'"): (), ("owner.py", "say", "self.why"): (), ("coordinator.py", "say", "reason"): (), ("supervisor_log.py", "say", "word(exc)"): (),
    ("admin_entrypoint.py", "say", "'ARMED'"): (), ("admin_entrypoint.py", "say", "'ALERTS_REFUSED_' + trouble if trouble else 'ALERTS_GO_ON'"): ("ALERTS_GO_ON",), ("telling.py", "say", "'ALERT'"): ("ALERT",),
    ("repair_cli.py", "why", "v['why'] or {'reason': 'it stays shut', 'member': None}"): ()}  # for the person's screen, no log
ACTIONS = {"start", "verify", "publish", "close", "stop", "seal", "restart", "upload", "verify_remote", "cleanup", "retire"}  # what owner.dispatch takes: each is a word of its log


def worded():
    """{(file, how, expression)} of everything in the programs that chooses a word of the log."""
    out = set()
    for f in sorted(COLD.glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Call):
                name = getattr(n.func, "attr", getattr(n.func, "id", None))
                if name == "tell" and n.args:
                    out.add((f.name, "tell", ast.unparse(n.args[0])))
                elif name in ("say", "say_line"):
                    out.update((f.name, "say", ast.unparse(k.value)) for k in n.keywords if k.arg == "reason")
            elif isinstance(n, ast.Assign) and any(getattr(t, "attr", getattr(t, "id", None)) == "why" for t in n.targets):
                out.add((f.name, "why", ast.unparse(n.value)))
            elif isinstance(n, ast.FunctionDef) and (f.name, n.name) == ("self_open.py", "judge"):
                out.update((f.name, "judge", ast.unparse(r.value)) for r in ast.walk(n) if isinstance(r, ast.Return))
    return out


def fixed_words():
    """supervisor_log.WORDS, read by a program of its own: the modules of the images are not laid over those of the runner."""
    got = subprocess.run([sys.executable, "-B", "-c", "import json,sys;sys.path.insert(0,sys.argv[1]);import supervisor_log as s;print(json.dumps(sorted(s.WORDS)))", str(COLD)], capture_output=True, text=True, check=True)
    return json.loads(got.stdout)


def coordinator(reason, phase="OPEN", opened=True):
    return "ZBM_BACKUP " + json.dumps({"member": None, "open": opened, "phase": phase, "reason": reason, "run": RUN, "who": "coordinator"}, sort_keys=True)


# By hand: (file, how, whose log or what it says, what else it hands over) -> the keys of the lines that this place can write beside reason (and who); two sets where a key is not always there.
MORE = {"command"}
STATE = {"phase", "open", "run", "member"}
KEYS = {
    ("coordinator.py", "say", "'coordinator'", "phase open run member reason **more"): [STATE], ("self_open.py", "tell", "result", "**end"): [STATE, STATE | MORE],
    ("coordinator_rearm.py", "tell", "'STAYS_SHUT_' + c.why_shut['reason']", "**{'command': end_command(c.doc)} if str(exc) == FIRST else {}"): [STATE, STATE | MORE],
    ("scheduled_trigger.py", "tell", "'BACKUP_REFUSED_' + value['word']", "stage due"): [STATE | {"stage", "due"}],
    ("owner.py", "say", "'owner'", "member phase fenced boot reason"): [{"member", "phase", "fenced", "boot"}], ("owner.py", "say", "'owner'", "member boot reason files"): [{"member", "boot", "files"}],
    ("admin_entrypoint.py", "say", "'observer'", "reason expected_due"): [{"expected_due"}], ("admin_entrypoint.py", "say", "'observer'", "reason"): [set()],
    ("telling.py", "say", "'observer'", "reason event primary secondary provider_message_ids"): [{"event", "primary", "secondary", "provider_message_ids"}],
    ("supervisor_log.py", "say", "who", "phase reason **facts"): [{"phase", "member"}],  # a program that refuses to start: who hands over member, below
    ("admin_entrypoint.py", "refused", "{'recover': 'coordinator'}.get(role, role)", "member"): [{"phase", "member"}], ("launcher.py", "refused", "'owner'", "member"): [{"phase", "member"}]}


def handed_over():
    """Every call that writes a line and hands over more than the reason."""
    out = set()
    for f in sorted([*COLD.glob("*.py"), *COLD.parent.glob("*.py")]):
        for n in ast.walk(ast.parse(f.read_text())):
            name = getattr(n.func, "attr", getattr(n.func, "id", None)) if isinstance(n, ast.Call) else None
            if name in ("say", "tell", "refused") and n.keywords and n.args:  # scheduled_trigger.refused and the observer's have no keywords: they are other functions
                out.add((f.name, name, ast.unparse(n.args[0]), " ".join(k.arg or ast.unparse(k) for k in n.keywords)))
    return out


class EveryKey(unittest.TestCase):
    def test_every_line_that_can_be_written_has_a_known_set_of_keys(self):
        self.assertEqual(handed_over(), set(KEYS), "a program hands over something new: which keys does its line have, and does the runner read it?")
        lines = {"coordinator": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[0] in ("coordinator.py", "self_open.py", "coordinator_rearm.py", "scheduled_trigger.py")],
                 "owner": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[:2] == ("owner.py", "say")],
                 "observer": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[2] == "'observer'"]}
        for who, sets in lines.items():
            self.assertEqual({frozenset(x) for x in sets}, {frozenset(x) for x in sr.LOG_FIELDS[who]}, who)
        self.assertEqual(sr.LOG_REFUSED, {"phase", "member", "reason", "who"})

    def test_only_these_keys_can_stand_behind_end(self):
        """self_open: end = {'command': ...} or {}."""
        tree = ast.parse((COLD / "self_open.py").read_text())
        self.assertEqual({ast.unparse(n.value) for n in ast.walk(tree) if isinstance(n, ast.Assign) and [ast.unparse(t) for t in n.targets] == ["end"]},
                         {"{'command': command(self.c.doc)} if result == 'STAYS_SHUT_RUN_NOT_IDLE' and to_end(self.c.doc) else {}"})


class EveryWord(unittest.TestCase):
    def test_every_way_to_word_the_log_is_judged(self):
        self.assertEqual(worded(), set(JUDGED), "the programs say something that nobody judged: decide whether a close may accept it, here and in sitting_runner.py")
        source = (COLD / "owner.py").read_text()
        taken = next(ast.literal_eval(n.comparators[0]) for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Compare) and isinstance(n.ops[0], ast.NotIn) and "restart" in ast.unparse(n.comparators[0]) and "body['action']" in ast.unparse(n.left))
        self.assertEqual(set(taken), ACTIONS)

    def test_the_runner_accepts_exactly_the_good_ones(self):
        good = lambda *files: {w for (f, _, _), words in JUDGED.items() if f in files for w in words}  # noqa: E731
        self.assertEqual(set(sr.COORDINATOR_OPEN_WORDS), good("coordinator.py", "coordinator_rearm.py", "self_open.py", "given_up.py"))
        self.assertEqual(set(sr.OWNER_OPEN_WORDS), good("owner.py", "owner_rearm.py", "start_over.py", "left_in_order.py"))
        self.assertEqual(set(sr.OBSERVER_LAST_WORDS), good("admin_entrypoint.py", "telling.py"))
        self.assertEqual(sr.SHUT_AND_NEW, ("NEW",))

    def test_every_other_word_is_a_refusal_with_both_flags_good(self):
        fixed = fixed_words()
        self.assertGreater(len(fixed), 100)
        plain = {*fixed, "UNCLASSIFIED_REFUSAL", "UNEXPECTED", "A_WORD_OF_TOMORROW", "opened", "OPENED ", "", "RUN_NOT_IDLE", "WAITS_FOR_AN_OWNER", "FIRST_START", "START_OVER", "FINE", "SETTLES", "REOPENS", "BUSY", "REOPEN_BY_PERSON", "REOPEN_BY_ITSELF",
                 "BACKUP_ENDED_COMPLETE", "BOOKING_TAKEN_BACK", "HAND_OVER_FINISHED", "WAITS_FOR_AN_APPLICATION", "BACKUP_REFUSED_COORDINATOR_NOT_READY", "INTERRUPTED_WRITE_PUT_ASIDE", "NEW", "LEFT_IN_ORDER", "STOP", "CHILD_ENDED", "DEPENDENCY_CALL_IN_DOUBT", *(a.upper() for a in ACTIONS - {"publish"})}
        line = {"boot": "ab" * 16, "fenced": False, "member": "seo", "phase": "OPEN", "who": "owner"}
        for word in sorted(plain | {"STAYS_SHUT_" + w for w in plain} | {"NO_NOTE_" + w for w in plain}):
            with self.assertRaises(sr.Refused, msg=word) as e:
                sr.coordinator_is_open([json.loads(coordinator(word).split(" ", 1)[1])])
            self.assertEqual(str(e.exception), "COORDINATOR_NOT_OPEN")
            said = {"coordinator": [json.loads(coordinator("OPENED").split(" ", 1)[1])], **{o: [{**line, "member": o, "reason": "PUBLISH"}] for o in OWNERS}}
            self.assertEqual(set(sr.business_is_open(said)), set(OWNERS))
            said["seo"][-1]["reason"] = word
            with self.assertRaises(sr.Refused, msg=word) as e:
                sr.business_is_open(said)
            self.assertEqual(str(e.exception), "OWNER_NOT_OPEN:seo")
        for word in (None, 1, True, ["OPENED"], {"OPENED": 1}):
            with self.assertRaises(sr.Refused):
                sr.coordinator_is_open([{"phase": "OPEN", "open": True, "reason": word}])


class EveryPart(unittest.TestCase):
    """Each part of each condition alone, without a run."""

    def refused(self, call, *args):
        with self.assertRaises(sr.Refused) as e:
            call(*args)
        return str(e.exception)

    def test_the_form_of_a_row(self):
        good = rs.activation_logs("seo")
        self.assertEqual(sr.owner_is_closed(good, "seo"), json.loads(good["seo"]["lines"][0].split(" ", 1)[1])["boot"])
        line = good["seo"]["lines"][0]
        self.assertEqual(len(sr.supervisor_lines({"seo": {**good["seo"], "lines": [line] * 200}}, ("seo",))["seo"]), 200)
        for row in (list(good["seo"]), None, *({**good["seo"], **bad} for bad in ({"lines": line}, {"lines": tuple([line])}, {"lines": []}, {"lines": [line] * 201}, {"deployment_id": 7}, {"deployment_id": None}, {"deployment_created_at": "today"},
                                                                                  {"deployment_created_at": None}, {"captured_at": "today"}, {"captured_at": None}, {"captured_at": 7}, {"more": 1}))):
            self.assertEqual(self.refused(sr.owner_is_closed, {"seo": row}, "seo"), "SUPERVISOR_LOG_ROW:seo", row)

    def test_a_shut_owner(self):
        good = rs.activation_logs("seo")
        for bad in ({"phase": "OPEN"}, {"fenced": True}, *({"reason": w} for w in ("PUBLISH", "EARLIER_RUN", "EARLIER_RUN_LEFT_IN_ORDER", "STOP", "", "new"))):
            later = act.more_lines({"supervisor_logs": good}, "seo", good["seo"]["lines"][0])
            self.assertEqual(self.refused(sr.owner_is_closed, act.said(later, "seo", **bad)["supervisor_logs"], "seo"), "OWNER_NOT_CLOSED_AND_NEW:seo", bad)

    def test_an_open_one(self):
        said = sr.supervisor_lines(rs.activation_logs(due=1), ("coordinator", "observer", *OWNERS))
        self.assertEqual(set(sr.business_is_open(said)), set(OWNERS))
        for bad in ({"open": False}, {"open": 1}, {"phase": "INITIALIZING"}):
            self.assertEqual(self.refused(sr.business_is_open, {**said, "coordinator": [{**said["coordinator"][-1], **bad}]}), "COORDINATOR_NOT_OPEN", bad)
        for o in OWNERS:
            for bad in ({"fenced": True}, {"phase": "CLOSED"}, {"phase": "OPEN_REPAIRED"}):
                self.assertEqual(self.refused(sr.business_is_open, {**said, o: [{**said[o][-1], **bad}]}), "OWNER_NOT_OPEN:" + o, bad)
            self.assertEqual(self.refused(sr.business_is_open, {**said, o: [*said[o], {"boot": "a" * 32, "files": 1, "member": o, "reason": "INTERRUPTED_WRITE_PUT_ASIDE", "who": "owner"}]}), "OWNER_NOT_OPEN:" + o)

    def test_the_observer(self):
        """The lines [ARMED, the test alert] and what else may or may not stand there."""
        armed, alert = sr.supervisor_lines({"observer": rs.activation_logs(due=5)["observer"]}, ("observer",))["observer"]
        receipt = alert["provider_message_ids"][0]
        told = lambda reason: {"reason": reason, "who": "observer"}  # noqa: E731
        for good in ([armed, alert], [armed, alert, told("ALERTS_GO_ON")], [{**armed, "expected_due": 4}, armed, alert], [armed, {**alert, "primary": "UNKNOWN"}, alert], [armed, told("ALERTS_REFUSED_UNEXPECTED"), told("ALERTS_GO_ON"), alert]):
            self.assertIsNone(sr.observer_has_told(good, 5, receipt))
        for lines, code in (
                ([], "OBSERVER_NOT_ARMED"), ([alert], "OBSERVER_NOT_ARMED"), ([told("ARMED"), alert], "OBSERVER_NOT_ARMED"), ([{**armed, "reason": "ALERTS_GO_ON"}, alert], "OBSERVER_NOT_ARMED"),
                ([armed, {**armed, "expected_due": 4}, alert], "OBSERVER_ARMED_FOR_ANOTHER_DUE"), ([armed], FAILED), ([alert, armed], FAILED), ([armed, alert, armed], FAILED),
                ([armed, {**alert, "event": 1}], FAILED), ([armed, {**alert, "event": "test-00011"}], FAILED), ([armed, {**alert, "primary": "UNKNOWN"}], FAILED), ([armed, {**alert, "secondary": "UNKNOWN"}], FAILED),
                ([armed, alert, {**alert, "primary": "EXHAUSTED", "secondary": "EXPIRED"}], FAILED), ([armed, {**alert, "provider_message_ids": receipt}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
                ([armed, {**alert, "provider_message_ids": ["x"]}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"), ([armed, alert, {**alert, "provider_message_ids": ["x"]}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
                ([armed, alert, told("ALERTS_REFUSED_UNEXPECTED")], "OBSERVER_CANNOT_TELL"), ([armed, alert, told("ALERTS_GO_ON"), told("ARMED")], "OBSERVER_CANNOT_TELL")):
            self.assertEqual(self.refused(sr.observer_has_told, lines, 5, receipt), code, lines)
        for reason in ("SENDS_AGAIN", "ALERTS_REFUSED_UNEXPECTED"):
            with self.assertRaises(sr.Refused) as e:
                sr.observer_has_told([armed, alert, told(reason)], 5, receipt)
            self.assertEqual([[*x.values()] for x in e.exception.more], [[sr.credential_plan.outside(reason)]])
        for due, shown in ((4, 4), ("a" * 40, None)):
            with self.assertRaises(sr.Refused) as e:
                sr.observer_has_told([{**armed, "expected_due": due}, alert], 5, receipt)
            self.assertEqual(e.exception.more, [{"armed_for": shown, "recorded": 5}])

    def test_whose_lines_they_are(self):
        old, new = "00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"
        first = json.loads(coordinator("FIRST_START", "INITIALIZING", False).split(" ", 1)[1])
        opened, found = {**first, "reason": "OPENED"}, {**first, "reason": "FOUND_OPEN"}

        def judged(name, recorded, lines, now):
            facts = {"ids": {"deployment": {name: [old, "x"]}}, **recorded}
            run = type("Run", (), {"chain": [{"step": "a step before", "facts": None}, {"step": "another", "facts": {"ids": {"deployment": {}}, **recorded}}, {"step": "no word of it", "facts": {"ids": facts["ids"]}}, {"step": "s", "facts": facts}]})
            try:
                return sr.logs_of_their_deployments(run, {name: {"deployment_id": now}}, {name: lines})
            except sr.Refused as e:
                self.assertEqual(str(e), "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:" + name)
                self.assertEqual([[*x.values()] for x in e.more], [["s"]])
                return [*e.more[0]][0]
        a, b, no_boot = {"boot": "a" * 32, "reason": "NEW"}, {"boot": "b" * 32, "reason": "NEW"}, {"reason": "X"}
        boots, began = {"boots": {"seo": "a" * 32}}, {"coordinator_log_began": sr.began([first])}
        same, before = "an_earlier_step_recorded_other_lines_of_this_deployment", "these_lines_were_recorded_for_the_deployment_before"
        for name, recorded, lines, now, want in (
                ("seo", boots, [a], old, None), ("seo", boots, [a, b], old, None), ("seo", boots, [b, a], old.upper(), None), ("seo", boots, [b], old, same), ("seo", boots, [no_boot], old, same),
                ("seo", boots, [b], new, None), ("seo", boots, [a], new, before), ("seo", boots, [b, a], new, before), ("seo", {}, [a], new, None), ("seo", {"boots": {"legal": "a" * 32}}, [a], new, None),
                ("seo", {**began, "boots": {}}, [first], new, None),
                ("coordinator", began, [first, opened], old, None), ("coordinator", began, [found], old, same), ("coordinator", began, [opened], old, same), ("coordinator", began, [found, first], old, None),
                ("coordinator", began, [found], new, None), ("coordinator", began, [first, opened], new, before), ("coordinator", {"coordinator_log_began": sr.began([{**first, "reason": "START_OVER"}])}, [{**first, "reason": "START_OVER"}], new, before),
                ("coordinator", {"coordinator_log_began": sr.began([found])}, [found], new, None), ("coordinator", {"coordinator_log_began": sr.began([found])}, [found], old, None)):
            self.assertEqual(judged(name, recorded, lines, now), want, (name, lines, now))

    def test_the_order_of_the_readings(self):
        logs = rs.activation_logs(due=1)
        t = logs["coordinator"]["captured_at"]
        self.assertIsNone(sr.read_in_their_order({"supervisor_logs": logs}))
        self.assertIsNone(sr.read_in_their_order({"supervisor_logs": {"seo": {**logs["seo"], "captured_at": logs["seo"]["deployment_created_at"]}}}))
        one = {"supervisor_logs": {"coordinator": logs["coordinator"]}}
        with patch.object(sr, "TRIGGER_HAS_ENDED", rs.TRIGGER_HAS_ENDED):
            self.assertIsNone(sr.read_in_their_order({**one, "trigger_runs": {"deployment_created_at": at(t, minutes=-13)}}))
            for more in ({"minutes": -13, "microseconds": 1}, {}):
                self.assertEqual(self.refused(sr.read_in_their_order, {**one, "trigger_runs": {"deployment_created_at": at(t, **more)}}), "THE_TRIGGER_MAY_STILL_ASK")
        self.assertEqual(self.refused(sr.read_in_their_order, {"supervisor_logs": {"seo": {**logs["seo"], "captured_at": at(logs["seo"]["deployment_created_at"], microseconds=-1)}}}), "DEPLOYMENT_CREATED_AFTER_READBACK:seo")


def at(instant, **more):
    return sr.stamp(dt.datetime.fromisoformat(instant.replace("Z", "+00:00")) + dt.timedelta(**more))


REAL = {}  # what the real modules said: how -> (their looks, their lines, whether all five were open)


def real_lines():
    """The real coordinator, its SelfOpen and the real observer on real files (devtools/cold_tests), in a program of their own."""
    if not REAL:
        got = subprocess.run([sys.executable, "-B", __file__, "say"], capture_output=True, text=True, timeout=300)
        if got.returncode != 0:
            raise AssertionError(got.stderr[-3000:])
        REAL.update(json.loads(got.stdout.splitlines()[-1]))
    return REAL


def say():
    """Runs as its own program."""
    import io
    import time
    sys.path.insert(0, str(ROOT / "devtools/cold_tests"))
    import five_owners as five
    import self_open
    import test_a_person_is_told as mails
    told = {}

    def lines(out):
        return [x for x in out.getvalue().splitlines() if x.startswith("ZBM_BACKUP ")]

    class Coordinator(five.InAWorld):
        def lost(self, how):
            w, out, t = self.world(), io.StringIO(), [time.time()]
            watch, looks = self_open.SelfOpen(w.c, now=lambda: t[0]), []

            def settle():
                for _ in range(200):
                    looks.append(watch.look())
                    if w.c.repair_worker:
                        w.c.repair_worker.join(20)
                    if looks[-1] not in ("SETTLES", "REOPENS", "BUSY"):
                        return
            with contextlib.redirect_stdout(out):
                if how in ("killed", "killed, then reopened by a person"):  # nobody could leave a note
                    w.deploy("legal")
                    settle()
                    if how != "killed":
                        five.rearm.begin(w.c, "PERSON")
                        w.c.repair_worker.join(20)
                        settle()
                elif how in ("silent for a moment", "silent", "silent, then back"):
                    real = w.owners["legal"].call

                    def nobody(path, body):
                        raise five.Refused("control outcome unavailable")
                    w.owners["legal"].call = nobody
                    looks.append(watch.look())
                    if how != "silent for a moment":
                        t[0] += self_open.PATIENCE + 1
                        looks.append(watch.look())
                    if how == "silent, then back":
                        w.owners["legal"].call = real
                        looks.append(watch.look())
                elif how == "left in order":
                    w.deploy("legal", clean=True)
                    settle()
                elif how == "too often":
                    for _ in range(self_open.MOST + 1):
                        w.deploy("seo", clean=True)
                        settle()
                elif how == "coordinator deployed again":
                    w.coordinate()
                elif how == "coordinator deployed again over a lost owner":
                    w.deploy("finance")
                    w.coordinate()
            told[how] = [looks, lines(out), w.all_open()]

        def a_refused_backup(self):
            """The due comes while the coordinator does something else; nothing was wrong with the five."""
            w, out = self.world(first_due=int(time.time()) - 60), io.StringIO()
            watch, looks, real = self_open.SelfOpen(w.c), [], w.owners["legal"].call
            with contextlib.redirect_stdout(out):
                looks.append(watch.look())
                w.c.normal_active = True
                w.due()
                w.c.normal_active = False
                looks.append(watch.look())
                told["a backup was refused"] = [looks[:], lines(out), w.all_open()]

                def nobody(path, body):
                    raise five.Refused("control outcome unavailable")
                for call in (nobody, real):
                    w.owners["legal"].call = call
                    looks.append(watch.look())
            told["a backup was refused, later all is well"] = [looks, lines(out), w.all_open()]

        def the_trigger(self):
            """How long the real trigger runs at most, and how it ends: [its exit or its refusal, seconds]."""
            import admin_entrypoint as adm
            import owner_wire
            clock, now = [0.0], time.time()
            due = {"no answer": None, "cut off after the booking": now - 60, "no answer first, then cut off": now - 60, "nothing due": now + 3600, "a day ahead": now + 86400 + 600, "further ahead": now + 86400 + 960}

            def run(how):
                asked = []

                class Client:
                    def __init__(self, *a):
                        pass

                    def call(self, path, body):
                        clock[0] += 3  # the longest that one question takes
                        asked.append(path)
                        if due[how] is None or how.startswith("no answer first") and clock[0] < 590:
                            raise five.Refused("control outcome unavailable")
                        return {"observer": {"monitoring": {"expected_due": int(due[how])}}, "failure": None} if path == "/status" else {"accepted": False}
                clock[0] = 0.0
                with patch.object(owner_wire, "Client", Client), patch.object(adm.time, "monotonic", lambda: clock[0]), patch.object(adm.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), contextlib.redirect_stderr(io.StringIO()):
                    try:
                        end = adm.main({"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64}, ["trigger"])
                    except five.Refused:
                        end = "refused"
                return [end, clock[0]]
            told["trigger"] = {how: run(how) for how in due}

        def test_the_words(self):
            self.a_refused_backup()
            self.the_trigger()
            for how in ("killed", "killed, then reopened by a person", "silent for a moment", "silent", "silent, then back", "left in order", "too often", "coordinator deployed again", "coordinator deployed again over a lost owner"):
                self.lost(how)

    class Observer(mails.Sitting):
        def told(self, what):
            """The lines of the observer until it has nothing more to send now."""
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                what()
                self.tick()
            return lines(out)

        def test_the_words(self):
            w = self.begin(due_in=5 * 86400)
            told["mail accepted"] = [[], self.told(lambda: w.observer.dispatch("/submit", {"action": "test-alert", "number": 9})), None]
            self.answer = "failed"
            told["mail failed"] = [[], self.told(lambda: w.observer.dispatch("/submit", {"action": "test-alert", "number": 10})), None]
            self.answer, self.away = "accepted", True
            told["mail unknown"] = [[], self.told(lambda: w.observer.dispatch("/submit", {"action": "test-alert", "number": 11})), None]

            def later():
                self.away, self.now = False, self.now + 60
            told["mail unknown, then accepted"] = [[], [*told["mail unknown"][1], *self.told(later)], None]
            self.start()  # a new deployment of the observer: only its volume is left
            for what, number in (("the same number", 11), ("the next number", 12)):
                told[what + " after a new deployment of the observer"] = [[], self.told(lambda number=number: w.observer.dispatch("/submit", {"action": "test-alert", "number": number})), None]
            told["nobody reports"] = [[], self.told(lambda: self.go(1800, coordinator=False)), None]
            self.go(900)
            told["a service was killed"] = [[], [x for x in self.told(lambda: (w.deploy("legal"), self.look.look())) if '"observer"' in x], None]
            w.b2 = None
            told["no backup"] = [[], self.told(lambda: self.go(5 * 86400 + 3600)), None]
    for one in (Coordinator, Observer):
        for name in [n for n in dir(one) if n.startswith("test_") and n != "test_the_words"]:
            setattr(one, name, None)
    load = unittest.defaultTestLoader.loadTestsFromTestCase
    done = unittest.TextTestRunner(stream=sys.stderr).run(unittest.TestSuite([load(Coordinator), load(Observer)]))
    print(json.dumps(told))
    return 0 if done.wasSuccessful() else 9


class TheRealLines(act.Base):
    SHUT = {"killed": "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER", "silent for a moment": "WAITS_FOR_AN_OWNER", "silent": "STAYS_SHUT_OWNER_DOES_NOT_ANSWER", "too often": "STAYS_SHUT_TOO_OFTEN",
            "a backup was refused": "BACKUP_REFUSED_COORDINATOR_NOT_READY",  # all five are open, and no line says so after it: self_open tells FOUND_OPEN only after a look that was not FINE. No due comes before the closes, so none of them meets it
            "coordinator deployed again over a lost owner": None}
    OPEN = {"silent, then back": "FOUND_OPEN", "a backup was refused, later all is well": "FOUND_OPEN", "killed, then reopened by a person": "OPENED", "left in order": "OPENED", "coordinator deployed again": "FOUND_OPEN"}

    def test_the_last_line_of_the_coordinator(self):
        told = real_lines()
        ev = self.opened(CONTROL)
        cases = []
        for how, word in self.SHUT.items():
            _, lines, _ = told[how]
            last = json.loads(lines[-1].split(" ", 1)[1])
            if word is not None:
                self.assertEqual(last["reason"], word, how)
            cases.append((how, act.more_lines(ev, "coordinator", *lines), "COORDINATOR_NOT_OPEN"))
        self.assertIn('"open": true', told["killed"][1][-1])  # the fault: the gate says open beside STAYS_SHUT_
        self.assertFalse(told["killed"][2])
        self.each(CONTROL, cases)
        for how, word in self.OPEN.items():
            self.assertEqual((json.loads(told[how][1][-1].split(" ", 1)[1])["reason"], told[how][2]), (word, True), how)
            row = act.more_lines(ev, "coordinator", *told[how][1])["supervisor_logs"]["coordinator"]
            sr.coordinator_is_open(sr.supervisor_lines({"coordinator": row}, ("coordinator",))["coordinator"])  # read as a close reads them
        self.assertIn('"stage"', told["a backup was refused, later all is well"][1][0])
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "coordinator", *told["left in order"][1], *told["a backup was refused, later all is well"][1])))

    def test_the_last_line_of_the_observer(self):
        told = real_lines()
        ev = self.opened(CONTROL)
        lines = ev["supervisor_logs"]["observer"]["lines"]
        self.each(CONTROL, [("mail " + how, act.more_lines(ev, "observer", *told["mail " + how][1]), FAILED) for how in ("failed", "unknown")] + [
            *[(how, act.more_lines(ev, "observer", *told[how][1]), FAILED) for how in ("nobody reports", "a service was killed", "no backup")],
            ("an earlier start sent the mail", act.more_lines(ev, "observer", lines[0]), FAILED),
            ("a real alert after the test", act.more_lines(ev, "observer", lines[-1].replace("test-0001", "0" * 16)), FAILED),
            ("trouble after the mail, then one mail in doubt", act.more_lines(ev, "observer", act.observer("ALERTS_GO_ON"), lines[-1].replace('"secondary": "ACCEPTED"', '"secondary": "UNKNOWN"')), FAILED),
            ("a word of tomorrow", act.more_lines(ev, "observer", act.observer("SENDS_AGAIN")), "OBSERVER_CANNOT_TELL"),
            ("ARMED without its due after it", act.more_lines(ev, "observer", act.observer("ARMED")), "OBSERVER_CANNOT_TELL"),
            ("armed first for the right due, then for another", act.more_lines(ev, "observer", lines[0].replace('"expected_due": ', '"expected_due": 1'), lines[1]), "OBSERVER_ARMED_FOR_ANOTHER_DUE")])
        accepted, names = told["mail accepted"][1][-1].replace('"id-', '"provider-receipt-'), ["provider-receipt-1", "provider-receipt-2"]  # as long as those of the provider
        good = {**act.only(ev, "observer", [lines[0].replace('"expected_due": ', '"expected_due": 1'), *told["mail failed"][1], lines[0], accepted, act.observer("ALERTS_REFUSED_UNEXPECTED"), act.observer("ALERTS_GO_ON")]), "alert_delivery_receipt_id": names[0]}
        self.assertIn('"UNKNOWN"', told["mail unknown, then accepted"][1][0])  # round 3: the same number is tried again by the observer itself, and the line that says so comes later
        observed = [json.loads(x.split(" ", 1)[1]) for x in [lines[0], *told["nobody reports"][1], *told["a service was killed"][1], *told["mail unknown, then accepted"][1]]]
        due = observed[0]["expected_due"]
        self.assertIsNone(sr.observer_has_told(observed, due, observed[-1]["provider_message_ids"][0]))
        for n in range(len(told["nobody reports"][1]), len(observed) - 1):  # until the last answer has come: no
            with self.assertRaises(sr.Refused):
                sr.observer_has_told(observed[:n + 1], due, observed[-1]["provider_message_ids"][0])
        self.assertIsNone(self.close(CONTROL, good))  # deployed once more for the right due, and the next number was taken


class TheMails(unittest.TestCase):
    """Which mails a normal sitting brings stands in the checklist: every subject the programs know, and what each step may bring."""

    def test_every_subject_is_in_the_checklist(self):
        tree = ast.parse((COLD / "schedule_state.py").read_text())
        subjects = {x.value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "add" for x in ast.walk(n.args[2]) if isinstance(x, ast.Constant) and x.value.isupper()}
        by_hand = {"TEST", "LOCKED", "LOCATOR", "STORAGE", "STORAGE_HALF", "URGENT STORAGE", "DAMAGED", "NO_ANSWER", "LIMITS", "NOT_SETTLED", "NOT_HEARD", "FAILED", "OVERDUE", "MISSING", "BACKUP_FAILED", "MISSING_TRIGGER", "ARCHIVE_FULL", "OPENED_BY_ITSELF"}  # FAILED, MISSING and STORAGE_HALF: words it compares with
        self.assertEqual(subjects, by_hand)
        text = (ROOT / "docs/deploy/gate5-sitting-checklist.md").read_text()
        part = text[text.index("- **Which mails come in a normal sitting**"):]
        part = part[:part.index("\n- **", 5)]
        for word in by_hand - {"FAILED", "MISSING", "STORAGE_HALF"}:
            self.assertIn("`" + word + "`", part)
        for name in sr.CANNOT_RUN:
            if name != "client-portal":  # it is not deployed before its own step
                self.assertIn(name, part.lower())


class TheOrder(act.Base):
    def test_the_log_of_the_coordinator_is_the_last_one(self):
        """After the other logs and after the export of the same close (round 32), at both closes that read it."""
        for step in (CONTROL, SCHEDULE):
            rs.restart(self)
            ev = self.opened(step)
            export = self.close_export()
            taken = export["captured_at"]
            logs = {**ev["supervisor_logs"], "coordinator": {**ev["supervisor_logs"]["coordinator"], "captured_at": at(taken, seconds=1)}}

            def when(name, instant, logs=logs, ev=ev):
                return {**ev, "supervisor_logs": {**logs, name: {**logs[name], "captured_at": instant}}}
            cases = [("it before the export", when("coordinator", at(taken, microseconds=-1)), "COORDINATOR_LOG_NOT_READ_LAST")]
            if step == CONTROL:
                last = logs["coordinator"]["captured_at"]
                cases += [
                    ("an owner after it", when("seo", at(last, microseconds=1)), "COORDINATOR_LOG_NOT_READ_LAST"), ("the observer after it", when("observer", at(last, microseconds=1)), "COORDINATOR_LOG_NOT_READ_LAST"),
                    ("it before the others", when("coordinator", at(min(r["captured_at"] for r in logs.values()), microseconds=-1)), "COORDINATOR_LOG_NOT_READ_LAST"),
                    ("read before its deployment was made", when("ledger", at(logs["ledger"]["deployment_created_at"], microseconds=-1)), "(DEPLOYMENT_CREATED_AFTER_READBACK:ledger|HEALTH_NOT_FRESH)"),
                    ("no time", {**ev, "supervisor_logs": {**logs, "seo": {k: v for k, v in logs["seo"].items() if k != "captured_at"}}}, "SUPERVISOR_LOG_ROW:seo"),
                    ("no instant", when("seo", "today"), "(SUPERVISOR_LOG_ROW:seo|STAGED_CAPTURED_AT_INVALID.*)")]
            before = self.state()
            for what, wrong, code in cases:
                self.assertRegex(str(self.close(step, wrong, export=export)), "^" + code + "$", (step, what))
                self.assertEqual(self.state(), before)
            self.assertIsNone(self.close(step, when("coordinator", taken), export=export))  # in the same instant: nothing is known to be wrong

    def test_a_log_that_was_read_before_a_refused_trigger_has_ended(self):
        """rt-counterfeit R32-CF1: the export is late enough, the log is that of the moment after the deployment."""
        ev = self.opened(SCHEDULE)
        export, made = self.close_export(), ev["trigger_runs"]["deployment_created_at"]
        for early in ({"seconds": 20}, {"minutes": 13, "microseconds": -1}):
            old = {**ev, "supervisor_logs": {"coordinator": {**ev["supervisor_logs"]["coordinator"], "captured_at": at(made, **early)}}}
            self.assertEqual(self.close(SCHEDULE, old, export=export), "THE_TRIGGER_MAY_STILL_ASK")
            self.assertEqual(self.told, [{"its_deployment_was_made": at(made), "log_not_before": at(made, minutes=13)}])
        self.assertIsNone(self.close(SCHEDULE, ev, export=export))


class TheLinesOfALog(unittest.TestCase):
    """Round 32 (rt-counterfeit R32-CF2): oldest first, from the start on, and by the times before the lines those of this deployment."""

    def judged(self, lines, name="coordinator"):
        row = {"deployment_id": "x", "deployment_created_at": "2026-12-28T10:00:00.500000Z", "captured_at": "2026-12-28T10:30:00.000000Z", "lines": lines}
        try:
            return sr.supervisor_lines({name: row}, (name,)) and None
        except sr.Refused as e:
            self.assertIsNotNone(sr.credential_plan.how_of(str(e)))
            return str(e)

    def test_newest_first(self):
        found, lost = coordinator("FOUND_OPEN"), coordinator("STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER")
        order, other = "SUPERVISOR_LOG_ORDER:coordinator", "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:coordinator"
        for lines, want in (
                ([found, lost], None), ([lost, found], order), ([coordinator("OPENED"), coordinator("FIRST_START")], order), ([coordinator("OPENED")], order), ([coordinator("RUN_NOT_IDLE"), found], order), ([coordinator("WAITS_FOR_AN_OWNER"), found], order),
                (["2026-12-28T10:00:01Z " + found, "2026-12-28T10:00:01Z " + lost], None), (["2026-12-28T10:00:02Z " + found, "2026-12-28T10:00:01Z " + lost], order),
                (["2026-12-28T10:00:02.000000001Z  " + found, "text 2026-12-28T10:00:03Z " + lost], None), (["2026-12-28T10:00:02Z " + found, lost, "2026-12-28T10:00:01Z " + lost], order),
                (["2026-12-28T02:00:02-08:00 " + found, "2026-12-28T10:00:03+00:00 " + lost], None), (["Dec 28 10:00:02 " + found, "Dec 28 10:00:01 " + lost], None),  # a time that is not known to be one: only the first word counts
                (["2026-12-28T10:00:00Z " + found], None), (["2026-12-28T09:59:59.500Z " + found], other), (["2026-12-28T09:59:40Z " + coordinator("FIRST_START"), "2026-12-28T09:59:41Z " + coordinator("OPENED")], other),
                (["2026-12-28T10:31:00Z " + found], None), (["2026-12-28T10:31:01Z " + found], other)):
            self.assertEqual(self.judged(lines), want, lines)

    def test_a_reason_that_is_no_text(self):
        for reason in (None, 1, ["FOUND_OPEN"], {}):
            line = coordinator("FOUND_OPEN").replace('"FOUND_OPEN"', json.dumps(reason))
            for lines in ([line], [line, coordinator("FOUND_OPEN")]):
                self.assertEqual(self.judged(lines), "SUPERVISOR_LOG_ORDER:coordinator", reason)
        row = {**rs.activation_logs()["coordinator"], "lines": [coordinator("OPENED"), coordinator("FOUND_OPEN")]}
        with self.assertRaises(sr.Refused) as e:
            sr.supervisor_lines({"coordinator": row}, ("coordinator",))
        self.assertEqual(e.exception.more, [{"it_begins_with": sr.credential_plan.outside("OPENED")}])

    def test_a_shut_state_first_and_open_later(self):
        """found_open refuses, the owners answer, and self_open finds all open: that begins with STAYS_SHUT_ and is right."""
        self.assertIsNone(self.judged([coordinator("STAYS_SHUT_OWNER_LEDGER_CONTROL_OUTCOME_UNAVAILABLE", opened=False), coordinator("FOUND_OPEN")]))

    def test_an_owner_and_the_observer(self):
        logs = rs.activation_logs(due=1)
        for name in (*OWNERS, "observer"):
            self.assertIsNone(self.judged(logs[name]["lines"], name))
            self.assertEqual(self.judged(logs[name]["lines"][::-1], name), "SUPERVISOR_LOG_ORDER:" + name)
        shut = logs["seo"]["lines"][0]
        self.assertIsNone(self.judged([act.interrupted(shut), shut], "seo"))
        for word in ("EARLIER_RUN", "EARLIER_RUN_LEFT_IN_ORDER"):
            self.assertIsNone(self.judged([shut.replace('"NEW"', '"' + word + '"')], "seo"))

    def test_every_word_that_can_come_first_is_by_the_programs(self):
        """What the coordinator says before its first look has ended: its own words, and what found_open returns."""
        tree = ast.parse((COLD / "coordinator.py").read_text())
        returned = {ast.unparse(r.value) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "found_open" for r in ast.walk(f) if isinstance(r, ast.Return)}
        self.assertEqual(returned, {
            "None", "'PHASE_' + d['phase'] if d['phase'].replace('_', '').isalpha() else 'PHASE'", "'RUN_NOT_IDLE'", "'OPERATION_NOT_DONE'", "'INTERRUPTED_WRITE'", "'REARM_NOT_DONE'", "'ADVANCE_NOT_DONE'",
            "'OWNER_' + m.upper() + '_' + word(exc)", "'OWNER_' + m.upper() + '_KNOWS_ANOTHER_LAST_BACKUP'", "'OWNER_' + m.upper() + '_NOT_OPEN_AND_IDLE'"})
        first = ["STAYS_SHUT_" + x for x in ("PHASE_FAILED", "PHASE", "RUN_NOT_IDLE", "OPERATION_NOT_DONE", "INTERRUPTED_WRITE", "REARM_NOT_DONE", "ADVANCE_NOT_DONE", *("OWNER_" + o.upper() + y for o in OWNERS for y in ("_UNEXPECTED", "_KNOWS_ANOTHER_LAST_BACKUP", "_NOT_OPEN_AND_IDLE")))]
        for word in (*first, "FIRST_START", "START_OVER", "FOUND_OPEN", "INTERRUPTED_WRITE_PUT_ASIDE", "REOPEN_BY_PERSON", "BACKUP_ENDED_COMPLETE", "BACKUP_REFUSED_COORDINATOR_NOT_READY"):
            self.assertIsNone(self.judged([coordinator(word)]), word)
        for word in ("STAYS_SHUT_TOO_OFTEN", "STAYS_SHUT_OWNER_DOES_NOT_ANSWER", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER", "STAYS_SHUT_OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", "OPENED", "WAITS_FOR_AN_OWNER", "REOPEN_BY_ITSELF", "BOOKING_TAKEN_BACK", "HAND_OVER_FINISHED", "WAITS_FOR_AN_APPLICATION", "RUN_NOT_IDLE", "X", ""):
            self.assertEqual(self.judged([coordinator(word)]), "SUPERVISOR_LOG_ORDER:coordinator", word)

    def test_who_can_speak_first(self):
        """By hand, each place where the coordinator speaks: can it be the first line of a deployment? Before the first look has ended only its own start speaks, and what came in at the control port, which is open already."""
        first = {
            ("coordinator.py", "'INTERRUPTED_WRITE_PUT_ASIDE'"): True, ("coordinator.py", "'FIRST_START'"): True, ("coordinator.py", "'START_OVER'"): True, ("coordinator.py", "'FOUND_OPEN'"): True, ("coordinator.py", "'STAYS_SHUT_' + reason"): True,
            ("coordinator.py", "'OPENED'"): False,  # behind FIRST_START
            ("coordinator_rearm.py", "'REOPEN_BY_' + by"): True, ("coordinator_rearm.py", "'OPENED'"): False, ("coordinator_rearm.py", "'STAYS_SHUT_' + c.why_shut['reason']"): False,  # both behind REOPEN_BY_
            ("given_up.py", "'BACKUP_ENDED_' + ('COMPLETE' if value['complete'] else 'COPY_IN_DOUBT' if value['in_doubt'] else 'NOT_COMPLETE')"): True, ("scheduled_trigger.py", "'BACKUP_REFUSED_' + value['word']"): True,
            ("self_open.py", "result"): False, ("self_open.py", "'FOUND_OPEN'"): False}  # its looks begin when the first look has ended: below
        self.assertEqual({(f, x) for f, how, x in worded() if how == "tell"}, set(first))
        entry = (COLD / "admin_entrypoint.py").read_text()
        self.assertLess(entry.index("co.begin(retained)"), entry.index("watch=SelfOpen(co)"))

    def test_the_sentences_name_the_way_out(self):
        self.assertIn("only a new deployment does", sr.credential_plan.how_of("SUPERVISOR_DID_NOT_START:seo"))
        self.assertIn("the observer was deployed again since", sr.credential_plan.how_of("TEST_ALERT_NOT_ACCEPTED"))
        self.assertIn("The next number also after the observer was deployed again", " ".join(sr.BY_NAME[CONTROL]["actions"]))
        told = real_lines()
        self.assertEqual([len(told[x][1]) for x in ("the same number after a new deployment of the observer", "the next number after a new deployment of the observer")], [0, 1])


class ItsOwnDeployment(act.Base):
    """The log of the deployment before the newest is what an operator copies when he looks at the wrong page."""

    def test_old_lines_under_a_new_id_and_the_other_way_round(self):
        was = self.opened(CONTROL)
        self.production.wait(seconds=30)
        self.production.deploy("ledger")
        self.production.deploy("coordinator")
        ev = self.close_file(CONTROL, again=True)
        first = sr.chain_facts(self.chain(), "owner-activation:ledger")["boots"]["ledger"]
        logs = ev["supervisor_logs"]
        self.assertNotEqual(first, json.loads(logs["ledger"]["lines"][-1].split(" ", 1)[1])["boot"])
        again = [x.replace(json.loads(x.split(" ", 1)[1])["boot"], "f" * 32) for x in logs["seo"]["lines"]]
        self.each(CONTROL, [("the log before", act.said(ev, "ledger", boot=first), "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:ledger"), ("another log for the same deployment", act.only(ev, "seo", again), "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:seo")])
        self.assertIn("legal", was["supervisor_logs"])
        self.assertIsNone(self.close(CONTROL, act.only(ev, "seo", [*logs["seo"]["lines"], *again])))  # Railway started the same deployment again

    def test_the_coordinator_at_the_schedule(self):
        ev = self.opened(SCHEDULE)
        row = ev["supervisor_logs"]["coordinator"]
        self.assertIn("FIRST_START", row["lines"][0])
        cut = act.only(ev, "coordinator", [coordinator("FOUND_OPEN")])
        self.each(SCHEDULE, [("another start than the recorded one", cut, "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:coordinator")])
        self.production.wait(seconds=30)
        self.production.deploy("coordinator")
        new = self.close_file(SCHEDULE, again=True)
        self.assertIn("FOUND_OPEN", new["supervisor_logs"]["coordinator"]["lines"][0])
        old = {**new, "supervisor_logs": {"coordinator": {**new["supervisor_logs"]["coordinator"], "lines": row["lines"]}}}
        self.each(SCHEDULE, [("the lines of the deployment before", old, "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:coordinator")])
        self.assertIsNone(self.close(SCHEDULE, new))

    def test_two_deployments_that_found_all_open_may_say_the_same(self):
        self.opened(CONTROL)
        self.production.wait(seconds=30)
        self.production.deploy("coordinator")
        found = act.only(self.close_file(CONTROL, again=True), "coordinator", [coordinator("FOUND_OPEN")])
        self.assertIsNone(self.close(CONTROL, found))
        self.assertIsNone(self.begin("crash-notification", self.files("crash-notification")))
        self.assertIsNone(self.close("crash-notification", self.close_file("crash-notification")))
        self.assertIsNone(self.begin(SCHEDULE, self.files(SCHEDULE)))
        self.production.deploy("coordinator")
        ev = self.close_file(SCHEDULE)
        self.assertIsNone(self.close(SCHEDULE, act.only(ev, "coordinator", [coordinator("FOUND_OPEN")])))


class TheTrigger(act.Base):
    def test_the_time_a_refused_trigger_needs(self):
        """600 s of asking, 15 s between two tries: read from the program."""
        numbers = [n.value for f in ast.walk(ast.parse((COLD / "admin_entrypoint.py").read_text())) if isinstance(f, ast.Call | ast.BinOp | ast.Compare) for n in ast.walk(f) if isinstance(n, ast.Constant) and type(n.value) is int]
        self.assertIn(600, numbers)
        self.assertIn(15, numbers)
        self.assertGreaterEqual(rs.TRIGGER_HAS_ENDED, dt.timedelta(seconds=600 + 15 + 60))
        self.assertLess(rs.TRIGGER_HAS_ENDED + dt.timedelta(minutes=5), sr.CAPTURE_WINDOW)

    def test_the_real_trigger_has_ended_by_then(self):
        """Whatever it hears: no answer at all, a coordinator that was cut off after the booking, or one after the other. Two and a half minutes are left for the start of its container."""
        told = real_lines()["trigger"]
        self.assertEqual({how: end for how, (end, _) in told.items()}, {"no answer": "refused", "cut off after the booking": 3, "no answer first, then cut off": 3, "nothing due": 0, "a day ahead": 0, "further ahead": 3})
        self.assertLessEqual(max(seconds for _, seconds in told.values()) + 150, 13 * 60)

    def test_a_day_to_the_moment(self):
        due = dt.datetime(2026, 12, 29, 11, tzinfo=dt.timezone.utc)
        run = type("Run", (), {"chain": sr.Chain([{"step": "closed-configuration", "status": "PASS", "facts": {"first_due_utc_seconds": int(due.timestamp())}}], "0" * 64, False)})
        self.assertIsNone(sr.not_more_than_a_day_ahead(run, due - dt.timedelta(days=1)))
        with self.assertRaisesRegex(sr.Refused, "^FIRST_DUE_MORE_THAN_A_DAY_AHEAD$"):
            sr.not_more_than_a_day_ahead(run, due - dt.timedelta(days=1, microseconds=1))

    def test_a_sitting_by_night(self):
        """D12 gives a sitting that closes closed-configuration after midnight a first due up to 28 hours ahead; the trigger takes more than a day (and 15 minutes) for a wrong clock and would end with exit 3."""
        self.begin_a_sitting(at=dt.datetime(2026, 12, 28, 8, 5, tzinfo=dt.timezone.utc))  # 00:05 in Los Angeles
        self.assertIsNone(self.command("init"))
        for step in act.o22.STEPS[:act.o22.STEPS.index(SCHEDULE)]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in ("decisions", "secret-provision"):
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        due = dt.datetime.fromtimestamp(sr.chain_facts(self.chain(), "closed-configuration")["first_due_utc_seconds"], dt.timezone.utc)
        self.assertEqual(due, dt.datetime(2026, 12, 29, 11, tzinfo=dt.timezone.utc))
        before, day = self.state(), dt.timedelta(days=1)
        self.assertGreater(due - self.production.at, day)
        self.production.at = due - day - dt.timedelta(minutes=3)
        self.assertEqual(self.begin(SCHEDULE, self.files(SCHEDULE)), "FIRST_DUE_MORE_THAN_A_DAY_AHEAD")
        self.assertEqual(self.told, [{"begin_not_before": "2026-12-28T11:00:00.000000Z", "in_los_angeles": "2026-12-28 03:00"}])
        self.assertEqual(self.state(), before)
        self.assertNotIn("too_late", sr.status(self.run))
        self.production.at = due - day
        self.assertIsNone(self.begin(SCHEDULE, self.files(SCHEDULE)))
        ev = self.close_file(SCHEDULE)
        self.assertLess(due - sr.instant(sr.canonical_instant(ev["trigger_runs"]["deployment_created_at"])), day)
        self.assertIsNone(self.close(SCHEDULE, ev))

    def test_an_export_before_it_would_have_ended(self):
        ev = self.opened(SCHEDULE)
        export = copy.deepcopy(self.close_export())
        made = act.o22.service(export, "backup-trigger")["latestDeployment"]["at"]
        before = self.state()
        for early in ({"seconds": 63}, {"seconds": 625}, {"minutes": 13, "microseconds": -1}):
            with patch.object(sr, "fresh_capture", lambda value, after, now, code: sr.instant(sr.canonical_instant(value))):
                got = self.close(SCHEDULE, ev, export={**export, "captured_at": at(made, **early)})
            self.assertIn(got, ("THE_TRIGGER_MAY_STILL_ASK",), early)
            self.assertEqual(self.told, [{"its_deployment_was_made": sr.stamp(sr.instant(sr.canonical_instant(made))), "export_not_before": at(made, minutes=13)}])
            self.assertEqual(self.state(), before)
        self.assertIsNone(self.close(SCHEDULE, ev, export={**export, "captured_at": at(made, minutes=13)}))
        note = self.chain()[-1]["note"]
        self.assertIn("a trigger that is refused ends with an error within 13 minutes, and this one did not", note)
        self.assertIn("says that the business is open", note)

    def test_only_its_own_whole_file_is_asked_for_more(self):
        """What the close command asks for before any check: a file that is not the readback of this step gets the refusal of its form."""
        self.opened(SCHEDULE)
        read = {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "first_due_utc_seconds": 1, "captured_at": rs.captured_at()}
        for ev, code in (({k: v for k, v in read.items() if k != "cron"}, "SCHEDULE_READBACK"), ([{}], "EVIDENCE_NOT_AN_OBJECT"), ([*read], "EVIDENCE_NOT_AN_OBJECT")):
            self.assertEqual(self.close(SCHEDULE, ev), code, ev)
        for ev in (None, 1, [*read]):
            with self.assertRaises(sr.Refused) as e:
                sr._verify_kind("schedule", ev, self.run, self.frozen, SCHEDULE, None, None, None)
            self.assertEqual(str(e.exception), "SCHEDULE_READBACK")
        self.assertEqual(sr.load_evidence_full(self.given(read), "crash-notification")[0], read)
        self.assertEqual(self.close(SCHEDULE, read), "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK")

    def test_a_trigger_that_ends_well_does_not_show_that_the_business_is_open(self):
        ev = self.opened(SCHEDULE)
        row, lost = ev["supervisor_logs"]["coordinator"], real_lines()["killed"][1]
        made = ev["trigger_runs"]["deployment_created_at"]
        self.each(SCHEDULE, [
            ("the log is not there", {k: v for k, v in ev.items() if k != "supervisor_logs"}, "COORDINATOR_LOG_NOT_SHOWN"), ("an owner was lost", act.more_lines(ev, "coordinator", *lost), "COORDINATOR_NOT_OPEN"),
            ("read before the trigger was deployed", {**ev, "supervisor_logs": {"coordinator": {**row, "captured_at": at(made, microseconds=-1)}}}, "THE_TRIGGER_MAY_STILL_ASK"),
            ("the log of an owner too", {**ev, "supervisor_logs": {"coordinator": row, "seo": row}}, "(SUPERVISOR_LOG_SERVICES|SCHEDULE_DEPLOYMENT_IDS.*)"),
            ("the log of an older deployment", {**ev, "supervisor_logs": {"coordinator": {**row, "deployment_id": "00000000-0000-4000-8000-00000000abcd"}}}, ".*coordinator")])
        self.assertIsNone(self.close(SCHEDULE, ev))


class TheExport(act.Base):
    """The mutants of round 31 that nothing had killed: each rule alone, at a service that the evidence file does not name."""

    def test_a_deployment_that_was_there_before_with_a_new_time(self):
        step = "owner-limits"
        ev = self.opened(step)
        export = copy.deepcopy(self.close_export())
        old = next(i for r in self.chain() if r["facts"] for i in [(r["facts"].get("ids") or {}).get("deployment", {}).get("ledger")] if i)[0]
        act.o22.service(export, "ledger")["latestDeployment"]["id"] = old
        before = self.state()
        self.assertIn("ledger", str(self.close(step, ev, export=export)))
        self.assertEqual(self.close(step, ev, export=export), "NOT_DEPLOYED_SINCE:owner-limits:ledger")
        self.assertEqual(self.state(), before)
        self.assertIsNone(self.close(step, ev))

    def test_the_time_of_a_deployment_that_only_the_export_shows_is_no_commit(self):
        found = []
        for step in rs.COMMITTED[1:]:
            rs.restart(self)
            ev = self.opened(step)
            export = copy.deepcopy(self.close_export())
            named = set(ev.get("services") or {}) | set(ev.get("supervisor_logs") or {}) | ({"compliance"} if "after_the_one_shot" in ev else set())
            run = type("Run", (), {"m": sr.load_manifest(self.run)[0], "chain": self.chain()})
            for name in sorted(sr.services_changed(self.frozen, run, step) - named - {"client-portal"}):
                found.append((step, name))
                other = copy.deepcopy(export)
                row = act.o22.service(other, name)["latestDeployment"]
                row["at"] = at(row["at"], seconds=-7)  # its own moment, before those of the services that the evidence file names
                before = self.state()
                self.assertEqual(self.close(step, {**ev, "committed_at": row["at"]}, export=other), "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:" + name, step)
                self.assertEqual(self.state(), before)
        self.assertEqual({s for s, _ in found}, {"secret-commit", "routing"})  # everywhere else the evidence file names every service that the step changes


class WhatAScreenShows(unittest.TestCase):
    """Mutants of the lines new since round 30 that no other test noticed."""

    def test_the_last_line(self):
        strange = "OPEN" + chr(27) + "x"
        self.assertEqual(sr.last_line({"phase": strange, "fenced": True, "open": False, "reason": "NEW", "boot": "a"}), [{"its_last_line": {"phase": sr.credential_plan.outside(strange), "fenced": True, "open": False, "reason": sr.credential_plan.outside("NEW")}}])
        self.assertNotIn(chr(27), str(sr.last_line({"phase": strange})))

    def test_a_no_names_what_no_step_explains_and_only_then(self):
        row = {"service": "seo", "deployment": "d", "created": "c"}

        def no(phrase):
            raise sr.Refused("NOT_APPROVED")
        for unexplained in ([], [row]):
            for begun, name in ((True, "routing"), (False, "routing"), (False, "secret-provision")):
                run = type("Run", (), {"chain": [{"step": name, "status": "UNKNOWN"}] if begun else [], "m": {"run_id": "r"}, "head_code": lambda self: "x"})()
                kept = []
                with patch.object(sr, "confirm", no), patch.object(sr, "show", lambda *a: None), patch.object(sr, "write_doubt", lambda run, name, doubt, sha, kept=kept: kept.append(doubt) or "file"), patch.object(sr, "onetime_holder", lambda *a: None), patch.object(
                        sr, "interruptible", contextlib.nullcontext):
                    with self.assertRaises(sr.Refused) as e:
                        sr.nothing_by_hand(run, name, "0" * 64, unexplained)
                [told] = e.exception.more
                self.assertEqual(told.get("no_step_explains"), unexplained or None)
                self.assertEqual("no_step_explains" in told, bool(unexplained))
                self.assertEqual((kept[0]["the_step_was"], "the_step_was" in told), ("begun" if begun else sr.NOT_BEGUN_THEN, name == "secret-provision"))


    def test_an_older_file_beside_a_finding(self):
        """after_the_findings: only a finding of a deployment by hand, and only a file with a time that is not later."""
        noon = "2026-12-28T12:00:00.000000Z"
        finding = {"kind": "HAND_DEPLOYMENT", "at": noon}
        run = type("Run", (), {"d": self})

        def asked(answer, *files):
            with patch.object(sr, "doubt_files", lambda d: ["one"]), patch.object(sr, "read_doubt", lambda run, e: answer):
                try:
                    return sr.after_the_findings(run, *files)
                except sr.Refused as e:
                    return str(e)
        old = "FILE_OLDER_THAN_A_FINDING:READ_PRODUCTION_AGAIN"
        self.assertIsNone(sr.after_the_findings(None, {"captured_at": noon}))
        for file, want in (({"captured_at": noon}, old), ({"captured_at": at(noon, microseconds=-1)}, old), ({"captured_at": at(noon, microseconds=1)}, None), ({"captured_at": None}, None), ({}, None), (None, None), ("text", None), (["captured_at"], None)):
            self.assertEqual(asked((finding, None), file), want, file)
        self.assertEqual(asked((finding, None), None, {"captured_at": noon}), old)
        self.assertIsNone(asked(({**finding, "kind": "GUARD"}, None), {"captured_at": noon}))
        self.assertIsNone(asked((None, "a file of nobody"), {"captured_at": noon}))
        self.assertEqual(asked((None, "it could not be read"), {}), "GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN")

    def test_the_newest_of_two_findings(self):
        findings = {"a": {"kind": "HAND_DEPLOYMENT", "step": "routing", "facts": []}, "b": {"kind": "HAND_DEPLOYMENT", "step": "owner-limits", "facts": []}}
        for chain, words in (([{"step": "routing", "status": "UNKNOWN"}], "give the same begin again"), ([{"step": "owner-limits", "status": "UNKNOWN"}], "close this step again")):
            with patch.object(sr, "doubt_files", lambda d: ["a", "b"]), patch.object(sr, "read_doubt", lambda run, e: (findings[e], None)):
                held = sr.held_by(type("Run", (), {"d": None, "chain": chain}))
            self.assertEqual(held["step"], "owner-limits")
            self.assertIn(words, held["how"])

    def test_which_begin_names_two_files(self):
        for step, two in (("owner-limits", True), ("schedule-activation", True), ("portal", True), ("baseline", False), ("new-resources", False), ("closed-configuration", False), ("secret-provision", False), ("backup-proof", False)):
            self.assertEqual("the_close_takes_two_files" in sr.begin_screen(step, "sitting", "x", None), two, step)


class WhatStatusSays(act.Base):
    """Another command holds the run: then only the latch, the files and whose they are can be asked."""

    def busy(self):
        class Held:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                raise sr.Refused("RUN_LOCKED")
        with patch.object(sr, "RunLock", Held):
            out = sr.status(self.run)
        self.assertEqual(out["chain"], "BUSY")
        return out

    def test_what_the_key_store_does_not_answer(self):
        self.up_to("owner-limits")
        self.assertEqual([self.busy()[k] for k in ("stopped", "stop_latch", "stop_held_by")], [False, "NOT_SET", []])

        def no(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(self.ks, "get_dir", no):
            out = self.busy()
        self.assertEqual(out["stopped"], "UNKNOWN")
        self.assertRegex(out["stop_latch"], "^UNREADABLE")
        with patch.object(self.ks, "get_stop", no):
            self.assertEqual(self.busy()["stopped"], "UNKNOWN")

    def test_a_stop_that_only_the_key_store_holds(self):
        self.up_to("owner-limits")
        self.ks.set_stop(sr.load_manifest(self.run)[0]["run_id"])
        out = self.busy()
        self.assertEqual((out["stopped"], out["stop_latch"]), (True, "SET"))
        self.assertIn("KEY_STORE", out["stop_held_by"])

    def test_the_latch_of_the_other_run_of_this_place(self):
        self.up_to("owner-limits")
        mine, other = sr.load_manifest(self.run)[0]["run_id"], "00000000-0000-4000-8000-00000000abcd"
        (self.run / "STOP").write_text("x")
        with patch.object(sr, "owners", lambda d, ks: sr.Owners(place=mine, own=other)), patch.object(sr, "latches", lambda *a, **k: {mine: "NOT_SET", other: "SET"}):
            self.assertIn("KEY_STORE", self.busy()["stop_held_by"])

    def test_a_finding_rules_the_screen_only_while_the_run_goes_on(self):
        self.up_to("owner-limits")
        self.assertNotIn("held_by", sr.status(self.run))
        held = {"step": "routing", "code": sr.DONE_BY_HAND, "how": "x"}
        with patch.object(sr, "held_by", lambda run: held):
            sr._reset_snapshot()
            self.assertEqual(sr.status(self.run)["held_by"], held)
            self.assertIsNone(self.command("stop"))
            sr._reset_snapshot()
            out = sr.status(self.run)
            self.assertIs(out["stopped"], True)
            self.assertNotIn("held_by", out)


class WhatACloseSays(act.Base):
    def test_the_first_of_two_and_what_waits_on_railway(self):
        step = "routing"
        ev = self.opened(step)
        export = copy.deepcopy(self.close_export())
        early = at(act.o22.service(export, "finance")["latestDeployment"]["at"], seconds=-7)
        for name in ("seo", "finance"):
            act.o22.service(export, name)["latestDeployment"]["at"] = early
        self.assertEqual(self.close(step, {**ev, "committed_at": early}, export=export), "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:finance")
        self.assertEqual(self.told[0]["is_when_railway_made_the_deployment_of"], ["finance", "seo"])
        for code, rows, waits in (("NOT_DEPLOYED:seo:x", [{"a": 1}, {"deploy_once_more": ["seo"]}], ["seo"]), ("NOT_DEPLOYED_SINCE:x:seo", [], []), ("SERVICE_NOT_RUNNING:seo:CRASHED", [{"deploy_once_more": ["seo"]}], None)):
            def wrong(names, judge, step=None, code=code, rows=rows):
                raise sr.refused_with(code, rows)
            with patch.object(sr, "for_each", wrong), contextlib.suppress(AssertionError):  # the made-up code has no sentence of its own
                self.close(step, ev)
            with patch.object(sr, "for_each", wrong), self.assertRaises(sr.Refused) as e:
                run = type("Run", (), {"m": sr.load_manifest(self.run)[0], "chain": self.chain()})
                sr.deployed_and_running(self.close_export(), self.frozen, run, step, set())
            self.assertEqual(next((x["committed_but_not_deployed"] for x in e.exception.more if "committed_but_not_deployed" in x), None), waits, code)

    def test_whose_deployments_stand_beside_the_commit_time(self):
        """The export of the close shows every deployment; without it only the rows of the evidence file count (owner-limits has none)."""
        self.opened("owner-limits")
        ex = self.close_export()
        made = act.o22.service(ex, "ledger")["latestDeployment"]["at"]
        run = type("Run", (), {"m": sr.load_manifest(self.run)[0], "chain": sr.Chain([], "0" * 64, False)})
        with patch.object(sr, "deployments_seen", lambda run: {}):
            shown = [sr.about_the_commit_time(run, "owner-limits", "staged", {"staged_services": ["ledger"]}, {"committed_at": made[:19] + "Z"}, x) for x in (None, ex)]
        self.assertEqual(["ledger" in str(x.get("in_the_same_second_railway_made_the_deployment_of")) for x in shown], [False, True])

    def test_a_step_that_takes_no_export(self):
        ev = self.opened("new-resources")
        self.assertEqual(self.command("close", "new-resources", "--result", "PASS", "--evidence", self.given(ev), "--production-export", self.given(self.close_export())), "STEP_TAKES_NO_PRODUCTION_EXPORT")
        self.assertIsNone(self.close("new-resources", ev))

    def test_whose_words_are_shown(self):
        """The words of the export: of the second file where there is one, of the file that is an export, of the one inside, or none."""
        seen, real = [], sr.show_export_words
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        with patch.object(sr, "show_export_words", lambda x: seen.append(x) or real(x)):
            for step in act.o22.STEPS:
                self.assertIsNone(self.begin(step, self.files(step)), step)
                if step in ("decisions", "secret-provision"):
                    continue
                ev, ex = self.close_file(step), self.close_export()
                del seen[:]
                self.assertIsNone(self.close(step, ev, export=ex), step)
                want = ex if step in rs.TWO_FILES else ev if step in ("baseline", "new-resources") else ev.get("converged_export") or ev.get("end_state_export") if type(ev) is dict else None
                self.assertEqual([x and x["captured_at"] for x in seen], [want and want["captured_at"]], step)


if __name__ == "__main__":
    sys.exit(say()) if sys.argv[1:] == ["say"] else unittest.main()
