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
    ("coordinator_rearm.py", "tell", "'REOPEN_BY_' + by"): (), ("coordinator_rearm.py", "tell", "c.why_shut['reason'] if str(exc) == SILENCE else 'STAYS_SHUT_' + c.why_shut['reason']"): (),
    ("given_up.py", "tell", "'BACKUP_ENDED_' + ('COMPLETE' if value['complete'] else 'COPY_IN_DOUBT' if value['in_doubt'] else 'NOT_COMPLETE')"): (),
    ("self_open.py", "tell", "says"): ("FOUND_OPEN",),  # what judge returns: below; FINE is said as FOUND_OPEN
    ("self_open.py", "judge", "'FOUND_OPEN'"): ("FOUND_OPEN",), 
    ("scheduled_trigger.py", "tell", "'BACKUP_REFUSED_' + value['word']"): (),  # the business may be open beside it: the line after it says so
    ("scheduled_trigger.py", "tell", "'BACKUP_BEGINS'"): (), ("self_open.py", "judge", "'WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS'"): (),  # round 8
    ("schedule_state.py", "why", "'why: %s, at %s, %s' % (r['word'], who, STAGES.get(r['stage'], 'at the step ' + r['stage']))"): (),  # a line of a mail
    **{("self_open.py", "judge", x): () for x in (
        "'BUSY'", "'FINE'", "'SETTLES'", "'REOPENS'", "'STAYS_SHUT_' + reason", "'STAYS_SHUT_INTERRUPTED_WRITE'", "'STAYS_SHUT_REARM_NOT_DONE'", "'STAYS_SHUT_TOO_OFTEN'",
        "'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now() - self.missing > PATIENCE else 'WAITS_FOR_AN_OWNER'",
        "'WAITS_FOR_AN_APPLICATION'",  # round 4 of the programs
        "'NO_BACKUP_CAN_BEGIN_' + why[0]",  # round 5: all six are open, and yet the next backup would not come
        "'STAYS_SHUT_RUN_NOT_IDLE'", "done")},  # done: what mend returns
    **{("self_open.py", "mend", x): () for x in ("'BOOKING_TAKEN_BACK'", "'HAND_OVER_FINISHED' if c.hand_over() else None", "None")},  # an old step was ended: how the business stands is said by the next line
    ("self_open.py", "why", "word(exc)"): (), ("self_open.py", "why", "could_book(c, states, view)"): (), ("scheduled_trigger.py", "why", "could_book(c, states, view)"): (),  # behind NO_BACKUP_CAN_BEGIN_, STAYS_SHUT_ or BACKUP_REFUSED_
    ("coordinator.py", "why", "writes(self)"): (), ("coordinator.py", "why", "str(exc)"): (),  # before the five are shut: behind BACKUP_REFUSED_
    ("telling.py", "say", "'TROUBLE'"): (), ("telling.py", "say", "'OVER'"): (),  # observer_troubles reads them; they say nothing of whether the observer can send
    ("owner.py", "why", "'EARLIER_RUN' if self.journal.recovered else 'NEW'"): ("EARLIER_RUN",),  # still there when it was opened again; NEW is overwritten by the first action
    ("owner.py", "why", "'EARLIER_RUN_LEFT_IN_ORDER'"): ("EARLIER_RUN_LEFT_IN_ORDER",), ("owner.py", "why", "body['action'].upper()"): ("PUBLISH",),
    **{("owner.py", "why", x): () for x in ("'UNEXPECTED'", "'STOP'", "word(exc)", "'DEPENDENCY_CALL_IN_DOUBT'", "'CHILD_ENDED'", "'NO_NOTE_' + word(exc)")},
    ("owner_rearm.py", "why", "word(exc)"): (), ("start_over.py", "why", "'START_OVER'"): (), ("left_in_order.py", "why", "'STOP'"): (), ("left_in_order.py", "why", "'LEFT_IN_ORDER'"): (),
    ("owner.py", "say", "'INTERRUPTED_WRITE_PUT_ASIDE'"): (), ("owner.py", "say", "self.why"): (), ("coordinator.py", "say", "reason"): (), ("supervisor_log.py", "say", "word(exc)"): (),
    ("admin_entrypoint.py", "say", "'ARMED'"): (), ("admin_entrypoint.py", "say", "'ALERTS_REFUSED_' + trouble if trouble else 'ALERTS_GO_ON'"): ("ALERTS_GO_ON",), ("telling.py", "say", "'ALERT'"): ("ALERT",),
    ("self_open.py", "judge", "'STAYS_SHUT_' + word(Refused(no))"): (),  # round 11: what a service has seen on its volume: the wrong mode, unreadable, empty, or a restore that nobody proved
    ("log_reconcile.py", "say", "'WOULD_VOID'"): (), ("log_reconcile.py", "say", "'HAS_VOIDED'"): (), ("log_reconcile.py", "say", "'ITS_CUT_OFF_WRITE_IS_SETTLED'"): (), ("owner.py", "say", "'ITS_AUDIT_WAS_INTERRUPTED'"): (),
    ("coordinator.py", "tell", "'OPENED_BUT_NOT_YET_WRITTEN'"): (),  # round 9: open, and the file does not say so yet; during a backup the copy still goes on
    ("self_open.py", "tell", "reason"): (),  # NO_ANSWER_FOR_15_MINUTES_WHILE_<work>: all five are shut
    # The role recover and BACKUP_RECOVERY_MODE=1, in no sitting: their lines have keys that the runner refuses (test_a_recovery_is_no_sitting).
    ("recovery_service.py", "say", "v['word']"): (), ("recovery_owner_boot.py", "say", "'BROKEN_RESTORE_PUT_AWAY'"): (),
    **{("recovery_service.py", "why", x): () for x in (
        "t.get('why') or {'word': 'THE_PROGRAM_ENDED_IN_THE_MIDDLE', 'member': None}", "{'word': told(exc), 'member': getattr(exc, 'member', None) or getattr(co, 'about', None)}", "self.why or {'word': 'THE_TRY_BROKE_OFF', 'member': None}", "{'word': word, 'member': member}", "{'word': why, 'member': None}", "self.why or {'word': '', 'member': None}",
        "{'word': OTHERS, 'member': None}", "None")},
    ("recovery_books.py", "why", "'Finance has heard of it and does not book it by itself' if heard else TOO_OLD"): (),
    # round 15: an older volume, and what a person said about a recovery
    **{("self_open.py", "judge", x): () for x in ("'STAYS_SHUT_' + IS_OLDER", "'STAYS_SHUT_' + word(Refused(older_volumes.UNREADABLE))", "'STAYS_SHUT_' + DEPLOYED", "self.waits_for_a_word()")},
    **{("self_open.py", "say", x): () for x in ("condition.TORN", "condition.BOTH")}, **{("log_reconcile.py", "say", x): () for x in ("'NOBODY_SAYS_WHETHER_ITS_VOLUME_IS_OLDER'", "'ITS_VOLUME_IS_OLDER'", "'ITS_VOLUME_COULD_NOT_BE_COMPARED'")},
    ("release.py", "why", "[{k: p[k] for k in ('invoice', 'payment', 'page', 'cents', 'made', 'why')} for p in value['pages'] if entry and p['page'] in entry['for'] and (not stands(p))]"): (),  # for the person's screen, no log
    ("release.py", "why", "None"): (),  # works(): why nothing could be compared; it goes into the answer to the person, no log
    ("release.py", "why", "NO_KEY if not c.stripe_key else None if after_recovery.compare_again(c) else c.why_not"): (),  # the same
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
            elif isinstance(n, ast.FunctionDef) and f.name == "self_open.py" and n.name in ("judge", "mend"):
                out.update((f.name, n.name, ast.unparse(r.value)) for r in ast.walk(n) if isinstance(r, ast.Return))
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
RECOVERY = {  # by programs that run in no sitting
    ("recovery_service.py", "say", "'coordinator'", "phase reason member open tries command"): {"phase", "member", "open", "tries", "command"},
    ("recovery_owner_boot.py", "say", "'owner'", "member boot reason"): {"member", "boot"},
    # rounds 11 and 13: a service that would not start again, or that has a list to be approved; and an audit of a client that a stop has cut off. In no sitting. The runner does not know these keys: a close with such a line is refused
    ("owner.py", "say", "'owner'", "member boot reason audits"): {"member", "boot", "audits"},
    ("log_reconcile.py", "say", "'owner'", "member boot reason approve events lines names first"): {"member", "boot", "approve", "events", "lines", "names", "first"},
    # round 15: an older volume, or one that nobody could compare; and a bad copy of what the coordinator has seen: in no sitting
    ("log_reconcile.py", "say", "'owner'", "member boot reason"): {"member", "boot"}, ("log_reconcile.py", "say", "'owner'", "member boot reason first"): {"member", "boot", "first"},
    ("self_open.py", "say", "'coordinator'", "reason"): set(), ("self_open.py", "say", "'coordinator'", "reason file"): {"file"},
    ("log_reconcile.py", "say", "'owner'", "member boot reason approve events record"): {"member", "boot", "approve", "events", "record"}}
KEYS = {
    ("coordinator.py", "tell", "'OPENED_BUT_NOT_YET_WRITTEN'", "cause"): [STATE], ("coordinator.py", "say", "'coordinator'", "phase open run member reason **more"): [STATE], ("self_open.py", "tell", "says", "**{'broke': broke['reason'], 'at': broke['member'], **({'then': NOT_READY % {'who': broke['member']}} if broke['reason'] == 'NATIVE_CHILD_NOT_READY' and broke['member'] in ROUTE else {})} if broke else {} **self.cause if result != 'FINE' else {} **{'command': command(self.c.doc)} if to_end(self.c.doc) else {}"): [STATE, STATE | MORE],
    ("coordinator_rearm.py", "tell", "c.why_shut['reason'] if str(exc) == SILENCE else 'STAYS_SHUT_' + c.why_shut['reason']", "**cause(exc) **{'command': end_command(c.doc)} if str(exc) == FIRST else {}"): [STATE, STATE | MORE],
    ("scheduled_trigger.py", "tell", "'BACKUP_REFUSED_' + value['word']", "stage due **cause(exc)"): [STATE | {"stage", "due"}],
    ("log_reconcile.py", "say", "'owner'", "member boot reason files"): [{"member", "boot", "files"}],  # SEO settles a write that was cut off, before its start: never the last line of a start
    ("owner.py", "say", "'owner'", "member phase fenced boot reason"): [{"member", "phase", "fenced", "boot"}], ("owner.py", "say", "'owner'", "member boot reason files"): [{"member", "boot", "files"}],
    ("admin_entrypoint.py", "say", "'observer'", "reason expected_due"): [{"expected_due"}], ("admin_entrypoint.py", "say", "'observer'", "reason"): [set()],
    ("telling.py", "say", "'observer'", "reason event level"): [{"event", "level"}], ("telling.py", "say", "'observer'", "reason event"): [{"event"}],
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
        self.assertEqual(handed_over(), {*KEYS, *RECOVERY}, "a program hands over something new: which keys does its line have, and does the runner read it?")
        lines = {"coordinator": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[0] in ("coordinator.py", "self_open.py", "coordinator_rearm.py", "scheduled_trigger.py")],
                 "owner": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[:2] == ("owner.py", "say")],
                 "observer": [{*x, "reason", "who"} for k, v in KEYS.items() for x in v if k[2] == "'observer'"]}
        for who, sets in lines.items():
            self.assertEqual({frozenset(x) for x in sets}, {frozenset(x) for x in sr.LOG_FIELDS[who]}, who)
        self.assertEqual(sr.LOG_REFUSED, {"phase", "member", "reason", "who"})
        for (_, _, who, _), keys in RECOVERY.items():
            self.assertNotIn(frozenset({*keys, "reason", "who"}), {frozenset(x) for x in sr.LOG_FIELDS[ast.literal_eval(who)]})


class TheCause(act.Base):
    """Round 7 of the programs: beside a word that rests on a lost answer stands free text. It is read, never judged, never shown."""
    CAUSES = ("response deadline", "there: response authentication", "ConnectionRefusedError", "OPENED", "THE_ENTRANCE_IS_SHUT", "", "x" * 60, "a secret-looking \u00e4 {\"open\": false}")

    def test_only_the_coordinator_says_it_and_only_beside_a_word(self):
        self.assertEqual({k[0] for k in KEYS if "cause" in k[3]}, {"coordinator.py", "coordinator_rearm.py", "self_open.py", "scheduled_trigger.py"})
        source = (COLD / "owner_wire.py").read_text()
        self.assertIn("def cause(exc):v=getattr(exc,'cause',None);return {'cause':v} if v else {}", source)
        self.assertIn("self.cause=str(cause)[:60]", source)

    def test_it_changes_nothing(self):
        def said(word, **more):
            x = json.loads(coordinator(word).split(" ", 1)[1])
            return "ZBM_BACKUP " + json.dumps({**x, **more}, sort_keys=True)
        ev = self.opened(CONTROL)
        for cause in self.CAUSES:
            cases = [(cause, act.more_lines(ev, "coordinator", said(word, cause=cause, **more)), code) for word, more, code in (
                ("STAYS_SHUT_OWNER_DOES_NOT_ANSWER", {"member": "legal,seo"}, "COORDINATOR_NOT_OPEN"), ("WAITS_FOR_AN_OWNER", {"member": "legal"}, "COORDINATOR_NOT_OPEN"),
                ("NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE", {}, "NO_BACKUP_CAN_BEGIN"), ("BACKUP_REFUSED_CONTROL_OUTCOME_UNAVAILABLE", {"stage": "before", "due": 1}, "COORDINATOR_NOT_OPEN"),
                ("STAYS_SHUT_A_COPY_WAS_BEGUN", {"command": "repair end-backup"}, "COORDINATOR_NOT_OPEN"))]
            self.each(CONTROL, cases)
            self.assertNotIn("cause", json.dumps(self.told))
        for wrong in (1, None, ["x"], {}):
            self.each(CONTROL, [(str(wrong), act.more_lines(ev, "coordinator", said("FOUND_OPEN", cause=wrong)), "SUPERVISOR_LOG_LINE:coordinator")])
        names = [said("STAYS_SHUT_OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", member=m, cause="response deadline") for m in ("legal", "legal,seo")]  # the same word anew with other names
        self.each(CONTROL, [("two services", act.more_lines(ev, "coordinator", *names), "COORDINATOR_NOT_OPEN")])
        self.assertEqual(self.told[0]["service"], '"legal,seo":NOT_OUR_WORDS')
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "coordinator", *names, said("WAITS_FOR_AN_OWNER", cause="response deadline"), said("FOUND_OPEN"))))


class WhatBroke(act.Base):
    """Round 14 of the programs: a reopening that was not done says what broke, where, and what to do. An honest log with it is read, and still only its last word counts."""

    def test_it_is_read_and_it_opens_nothing(self):
        def said(word="STAYS_SHUT_REARM_NOT_DONE", **more):
            return "ZBM_BACKUP " + json.dumps({**json.loads(coordinator(word).split(" ", 1)[1]), **more}, sort_keys=True)
        ev, more = self.opened(CONTROL), {"broke": "NATIVE_CHILD_NOT_READY", "at": "finance", "then": "repair reopen once"}
        self.each(CONTROL, [(str(n), act.more_lines(ev, "coordinator", said(**dict(list(more.items())[:n]))), "COORDINATOR_NOT_OPEN") for n in (0, 2, 3)])
        self.each(CONTROL, [("another word", act.more_lines(ev, "coordinator", said("FOUND_OPEN", **more)), "SUPERVISOR_LOG_LINE:coordinator"), ("no text", act.more_lines(ev, "coordinator", said(**{**more, "broke": 7})), "SUPERVISOR_LOG_LINE:coordinator")])
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "coordinator", said(**more), said("FOUND_OPEN"))))


class RoundNine(act.Base):
    """Round 9 of the programs."""

    def said(self, word, phase="OPEN", opened=True, **more):
        return "ZBM_BACKUP " + json.dumps({**json.loads(coordinator(word, phase, opened).split(" ", 1)[1]), **more}, sort_keys=True)

    def test_open_and_not_yet_written_waits_for_the_next_word(self):
        ev = self.opened(CONTROL)
        early = self.said("OPENED_BUT_NOT_YET_WRITTEN", "PUBLISHING", cause="disk")
        silent = self.said("NO_ANSWER_FOR_15_MINUTES_WHILE_REOPENING", opened=False, member="legal")
        self.each(CONTROL, [
            ("not yet written", act.more_lines(ev, "coordinator", early), "COORDINATOR_NOT_OPEN"), ("written, and that word is the last", act.more_lines(ev, "coordinator", self.said("OPENED_BUT_NOT_YET_WRITTEN")), "COORDINATOR_NOT_OPEN"),
            ("OPENED before the file says so", act.more_lines(ev, "coordinator", early, self.said("OPENED", "PUBLISHING")), "COORDINATOR_NOT_OPEN"), ("silent", act.more_lines(ev, "coordinator", silent), "COORDINATOR_NOT_OPEN"),
            *((w, act.more_lines(ev, "coordinator", self.said("STAYS_SHUT_" + w, opened=False, member="legal")), "COORDINATOR_NOT_OPEN") for w in fixed_words() if w.startswith(("THIS_RESTORED_STORE_", "THIS_SERVICE_WAITS_FOR_A_RESTORE", "THIS_SERVICE_HOLDS_ITS_OWN_STORE")))])
        self.assertEqual(len([w for w in fixed_words() if w.startswith(("THIS_RESTORED_STORE_", "THIS_SERVICE_WAITS_FOR_A_RESTORE", "THIS_SERVICE_HOLDS_ITS_OWN_STORE"))]), 3)
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "coordinator", silent, early, self.said("FOUND_OPEN"))))

    def test_a_recovery_is_no_sitting(self):
        """What the role recover and an owner with BACKUP_RECOVERY_MODE=1 write is no evidence of a sitting."""
        ev = self.opened(CONTROL)
        recover = "ZBM_BACKUP " + json.dumps({"command": None, "member": None, "open": False, "phase": "RECOVERY", "reason": "OPEN", "tries": 1, "who": "coordinator"}, sort_keys=True)
        owner = "ZBM_BACKUP " + json.dumps({"boot": "0" * 32, "member": "legal", "reason": "BROKEN_RESTORE_PUT_AWAY", "who": "owner"}, sort_keys=True)
        self.each(CONTROL, [("recover", act.more_lines(ev, "coordinator", recover, coordinator("FOUND_OPEN")), "SUPERVISOR_LOG_LINE:coordinator"), ("owner", act.more_lines(ev, "legal", owner), "SUPERVISOR_LOG_LINE:legal")])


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
        could = {n.value for n in ast.walk(ast.parse((COLD / "could_book.py").read_text())) if isinstance(n, ast.Constant) and type(n.value) is str and n.value.count("_") > 2 and n.value.isupper()}
        self.assertEqual(len(could), 18)  # INTERFACE.md 4d, the row "The words", and round 6: THE_DUE_IS_TOO_FAR_AHEAD, THE_COORDINATOR_CANNOT_WRITE, and round 7: ..._HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK, and round 8: PROGRAMS_OF_DIFFERENT_VERSIONS
        self.assertLess({"ALL_ARE_OPENED_BUT_ONE_HAS_NOT_SAID_SO_YET", "THE_FIRST_DUE_IS_TOO_FAR_AHEAD"}, set(fixed))
        plain = {*could, *fixed, "UNCLASSIFIED_REFUSAL", "UNEXPECTED", "A_WORD_OF_TOMORROW", "opened", "OPENED ", "", "RUN_NOT_IDLE", "WAITS_FOR_AN_OWNER", "FIRST_START", "START_OVER", "FINE", "SETTLES", "REOPENS", "BUSY", "REOPEN_BY_PERSON", "REOPEN_BY_ITSELF",
                 "BACKUP_ENDED_COMPLETE", "BOOKING_TAKEN_BACK", "HAND_OVER_FINISHED", "WAITS_FOR_AN_APPLICATION", "BACKUP_REFUSED_COORDINATOR_NOT_READY", "INTERRUPTED_WRITE_PUT_ASIDE", "NEW", "LEFT_IN_ORDER", "STOP", "CHILD_ENDED", "DEPENDENCY_CALL_IN_DOUBT", *(a.upper() for a in ACTIONS - {"publish"})}
        line = {"boot": "ab" * 16, "fenced": False, "member": "seo", "phase": "OPEN", "who": "owner"}
        for word in sorted(plain | {"STAYS_SHUT_" + w for w in plain} | {"NO_NOTE_" + w for w in plain}):
            with self.assertRaises(sr.Refused, msg=word) as e:
                sr.coordinator_is_open([json.loads(coordinator(word).split(" ", 1)[1])])
            self.assertEqual(str(e.exception), "NO_BACKUP_CAN_BEGIN" if word == "NO_BACKUP_CAN_BEGIN_NOW" else "COORDINATOR_NOT_OPEN")
            with self.assertRaises(sr.Refused, msg=word) as e:
                sr.coordinator_is_open([json.loads(coordinator("NO_BACKUP_CAN_BEGIN_" + word).split(" ", 1)[1])])
            self.assertEqual(str(e.exception), "NO_BACKUP_CAN_BEGIN")
            said = {"coordinator": [json.loads(coordinator("OPENED").split(" ", 1)[1])], **{o: [{**line, "member": o, "reason": "PUBLISH"}] for o in OWNERS}}
            self.assertEqual(set(sr.business_is_open(said)), set(OWNERS))
            said["seo"][-1]["reason"] = word
            with self.assertRaises(sr.Refused, msg=word) as e:
                sr.business_is_open(said)
            self.assertEqual(str(e.exception), "OWNER_NOT_OPEN:seo")
        for word in (None, 1, True, ["OPENED"], {"OPENED": 1}):
            with self.assertRaises(sr.Refused):
                sr.coordinator_is_open([{"phase": "OPEN", "open": True, "reason": word}])


def armed_and_told(lines, due, receipt):
    sr.observer_is_armed(lines, due)
    return sr.observer_has_told(lines, receipt)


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

    def test_no_backup_can_begin_is_said_of_an_open_business_only(self):
        good = json.loads(coordinator("NO_BACKUP_CAN_BEGIN_THE_SERVICE_IS_IN_DOUBT").split(" ", 1)[1])
        for more, code in (({}, "NO_BACKUP_CAN_BEGIN"), ({"member": "legal,seo"}, "NO_BACKUP_CAN_BEGIN"), ({"reason": "STAYS_SHUT_OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", "member": "legal,seo"}, "COORDINATOR_NOT_OPEN"), ({"reason": "ALL_ARE_OPENED_BUT_ONE_HAS_NOT_SAID_SO_YET", "member": "seo"}, "COORDINATOR_NOT_OPEN"), ({"open": False}, "COORDINATOR_NOT_OPEN"), ({"phase": "CLOSING"}, "COORDINATOR_NOT_OPEN")):
            with self.assertRaises(sr.Refused) as e:
                sr.coordinator_is_open([{**good, **more}])
            self.assertEqual(str(e.exception), code)
            self.assertEqual(e.exception.more[0].get("service"), '"%s":NOT_OUR_WORDS' % more["member"] if "member" in more else None)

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
            self.assertIsNone(armed_and_told(good, 5, receipt))
        for lines, code in (
                ([], "OBSERVER_NOT_ARMED"), ([alert], "OBSERVER_NOT_ARMED"), ([told("ARMED"), alert], "OBSERVER_NOT_ARMED"), ([{**armed, "reason": "ALERTS_GO_ON"}, alert], "OBSERVER_NOT_ARMED"),
                ([armed, {**armed, "expected_due": 4}, alert], "OBSERVER_ARMED_FOR_ANOTHER_DUE"), ([armed], FAILED), ([alert, armed], FAILED), ([armed, alert, armed], FAILED),
                ([armed, {**alert, "event": 1}], FAILED), ([armed, {**alert, "event": "test-00011"}], FAILED), ([armed, {**alert, "primary": "UNKNOWN"}], FAILED), ([armed, {**alert, "secondary": "UNKNOWN"}], FAILED),
                ([armed, alert, {**alert, "primary": "EXHAUSTED", "secondary": "EXPIRED"}], FAILED), ([armed, {**alert, "provider_message_ids": receipt}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
                ([armed, {**alert, "provider_message_ids": ["x"]}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"), ([armed, alert, {**alert, "provider_message_ids": ["x"]}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
                ([armed, alert, told("ALERTS_REFUSED_UNEXPECTED")], "OBSERVER_CANNOT_TELL"), ([armed, alert, told("ALERTS_GO_ON"), told("ARMED")], "OBSERVER_CANNOT_TELL")):
            self.assertEqual(self.refused(armed_and_told, lines, 5, receipt), code, lines)
        trouble, second = {**alert, "event": "STORAGE:legal", "provider_message_ids": ["x"]}, {**alert, "event": "test-0002", "provider_message_ids": ["y"]}
        for lines, code in (  # another mail may follow the test, if it was accepted; the last test counts, not the first
                ([armed, alert, trouble], None), *[([armed, alert, {**trouble, side: word}], "THE_LAST_MAIL_DID_NOT_REACH_YOU") for side in ("primary", "secondary") for word in ("FAILED", "UNKNOWN", "PENDING", None)], ([armed, alert, {**trouble, "primary": "FAILED"}, second], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"), ([armed, {**trouble, "primary": "FAILED"}, alert], None), ([armed, {**alert, "primary": "FAILED"}, trouble], FAILED), ([armed, trouble], FAILED),
                ([armed, second, alert], None), ([armed, alert, {**alert, "provider_message_ids": receipt}], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"), ([armed, alert, second], "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"), ([armed, second, alert, told("ALERTS_REFUSED_UNEXPECTED"), {"event": "NOT_HEARD", "reason": "OVER", "who": "observer"}], "OBSERVER_CANNOT_TELL")):
            if code is None:
                self.assertIsNone(armed_and_told(lines, 5, receipt), lines)
            else:
                self.assertEqual(self.refused(armed_and_told, lines, 5, receipt), code, lines)
        with self.assertRaises(sr.Refused) as e:
            armed_and_told([armed, alert, {**trouble, "primary": "FAILED"}], 5, receipt)
        self.assertEqual(e.exception.more, [{"its_last_alert": {"event": '"STORAGE:legal":NOT_OUR_WORDS', "primary": '"FAILED":NOT_OUR_WORDS', "secondary": '"ACCEPTED":NOT_OUR_WORDS'}}])  # that one, not the first
        for reason in ("SENDS_AGAIN", "ALERTS_REFUSED_UNEXPECTED"):
            with self.assertRaises(sr.Refused) as e:
                armed_and_told([armed, alert, told(reason)], 5, receipt)
            self.assertEqual([[*x.values()] for x in e.exception.more], [[sr.credential_plan.outside(reason)]])
        for due, shown in ((4, 4), ("a" * 40, None)):
            with self.assertRaises(sr.Refused) as e:
                armed_and_told([{**armed, "expected_due": due}, alert], 5, receipt)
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
                elif how in ("the observer does not run", "the observer runs again", "reopened, and then the observer is gone"):
                    if how.startswith("reopened"):
                        w.deploy("legal")
                        five.rearm.begin(w.c, "PERSON")
                        w.c.repair_worker.join(20)
                    real = w.c.observer.call

                    def away(path, body):
                        raise five.Refused("control outcome unavailable")
                    w.c.observer.call = away
                    looks.append(watch.look())
                    if how == "the observer runs again":
                        w.c.observer.call = real
                        looks.append(watch.look())
                elif how == "no backup can begin, and a person reopens":
                    import could_book
                    with patch.object(could_book, "AHEAD", -10 ** 9):  # the due of the observer is too far ahead
                        looks.append(watch.look())
                        w.deploy("legal")
                        five.rearm.begin(w.c, "PERSON")
                        w.c.repair_worker.join(20)
                        settle()
                elif how == "left in order":
                    w.deploy("legal", clean=True)
                    settle()
                elif how == "the last write came late":  # the end of publish(), whose write of run.json has failed; then start() says OPENED
                    w.c.save({**w.c.doc, "phase": "PUBLISHING"})
                    w.c.tell("OPENED_BUT_NOT_YET_WRITTEN", cause="OSError")
                    w.c.tell("OPENED")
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

        def a_backup(self):
            """What the log says while a backup goes on, and when it has ended."""
            import threading
            w, out, go = self.world(first_due=int(time.time()) - 60), io.StringIO(), threading.Event()
            watch = self_open.SelfOpen(w.c)
            with contextlib.redirect_stdout(out), patch.object(w.c, "cycle", lambda: go.wait(20), create=True), patch.object(w.c, "transfer", lambda: {"phase": "BROKEN"}, create=True):
                watch.look()
                due = w.c.observer.call("/status", {"kind": "monitor_status"})["monitoring"]["expected_due"]
                began = w.c.catalog_status("/submit", {"kind": "scheduled_backup", "due": due})["accepted"]
                time.sleep(.2)
                looks = [watch.look() for _ in range(3)]
                told["a backup goes on"] = [[*looks, began], lines(out), w.all_open()]
                go.set()
                w.c.scheduled_worker.join(20)
                looks = [watch.look() for _ in range(3)]
                told["the backup has ended"] = [looks, lines(out), w.all_open()]

        def the_trigger(self):
            """How long the real trigger runs at most, and how it ends: [its exit or its refusal, seconds]."""
            import admin_entrypoint as adm
            import owner_wire
            clock, now = [0.0], time.time()
            due = {"no answer": None, "cut off after the booking": now - 60, "no answer first, then cut off": now - 60, "nothing due": now + 3600, "a day ahead": now + 86400 + 600, "further ahead before a first backup": now + 28 * 3600, "too far ahead": now + 5 * 86400,
                   "further ahead after one": now + 86400 + 960, "a failed backup, nothing due": now + 3600, "blocked, nothing due": now + 3600, "blocked, then not": now + 3600}

            def run(how):
                asked = []

                class Client:
                    def __init__(self, *a):
                        pass

                    def call(self, path, body):
                        clock[0] += 8  # the longest that one question takes
                        asked.append(path)
                        if due[how] is None or how.startswith("no answer first") and clock[0] < 590:
                            raise five.Refused("control outcome unavailable")
                        blocked = "A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS" if "failed" in how else "THE_DUE_IS_TOO_FAR_AHEAD" if how == "too far ahead" else "THE_SERVICE_IS_IN_DOUBT" if how == "blocked, nothing due" or how == "blocked, then not" and clock[0] < 100 else None
                        return {"observer": {"monitoring": {"expected_due": int(due[how])}, "current": {"phase": "COMPLETE"} if how.endswith("after one") else None}, "failure": None, "blocked": blocked} if path == "/status" else {"accepted": False}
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
            self.a_backup()
            self.the_trigger()
            for how in ("killed", "killed, then reopened by a person", "silent for a moment", "silent", "silent, then back", "the observer does not run", "the observer runs again", "reopened, and then the observer is gone", "no backup can begin, and a person reopens", "left in order", "the last write came late", "too often", "coordinator deployed again", "coordinator deployed again over a lost owner"):
                self.lost(how)

    class Observer(mails.Sitting):
        def told(self, what):
            """The lines of the observer until it has nothing more to send now."""
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                what()
                self.tick()
            return lines(out)

        def a_damaged_store(self, w):
            """The Ledger's own check says that its store does not verify; then the next test alert."""
            w.reopen()
            w.owners["ledger"].says = (409, {"valid": False})
            w.owners["ledger"].application.look()
            self.look.look()
            self.tick()
            w.observer.dispatch("/submit", {"action": "test-alert", "number": 13})

        def repaired(self, w):
            w.owners["ledger"].says = "well"
            w.owners["ledger"].application.look()
            self.look.look()

        def after_an_hour(self, w):
            """rt-counterfeit R37-CF4 and CF6: a number that the provider refuses, given again within its hour and after it; and what a ninth number hears."""
            from supervisor_log import word
            give, sent, got = lambda number: w.observer.dispatch("/submit", {"action": "test-alert", "number": number}), [], []
            self.answer = "failed"
            for wait in (0, 1800, 1801):
                self.now += wait
                before = len(self.mails)
                w.observer.schedule.awake = self.now
                with patch("observer_control.time.time", lambda: self.now):
                    give(20)
                self.tick()
                sent.append(len([m for m in self.mails[before:] if m.subject.endswith("TEST")]) > 0)
            self.answer = "accepted"
            for number in range(21, 30):
                try:
                    give(number)
                    got.append("taken")
                except five.Refused as exc:
                    got.append(word(exc))
            return [sent, got]

        def the_observer(self, what):
            return [x for x in self.told(what) if '"observer"' in x]

        def levels(self):
            """What Teller.lines says of a store and of a start that fill up and are empty again, by the words of condition.py and Schedule.notice."""
            from telling import Teller

            def add(key, epoch, error, *lines, once=False, bad=True):
                now.append({"key": key, "epoch": epoch, "error": error, "bad": bad})
            teller, out = Teller.__new__(Teller), io.StringIO()
            teller.open = {}
            with contextlib.redirect_stdout(out):
                for used in (50, 79, 80, 100, 101, 60, 0):
                    now = []
                    for word, member in ((None if used < 50 else "STORAGE_URGENT" if used >= 80 else "STORAGE_HALF", "finance"), ("START_AT_RISK" if used >= 50 else None, "ledger")):
                        if word:
                            self.w.observer.schedule.notice(add, word + ":" + member, {"word": word, "member": member, "what": "bytes", "used": used, "limit": 100, "since": 0})
                    teller.lines(now)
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
            told["a store is damaged"] = [[], self.the_observer(lambda: self.a_damaged_store(w)), None]
            self.start()
            told["a store is damaged, and the observer was deployed again"] = [[], self.the_observer(lambda: w.observer.dispatch("/submit", {"action": "test-alert", "number": 14})), None]
            told["the damage is repaired"] = [[], self.the_observer(lambda: self.repaired(w)), None]
            told["levels"] = [[], self.levels(), None]
            self.answer = "failed"  # rt-counterfeit R35-CF1: the coordinator's own volume is more than half full
            (w.c.root / "leftovers").mkdir(exist_ok=True)
            (w.c.root / "leftovers" / "x").write_bytes(b"x" * 4400000)
            told["half full, and the provider refuses"] = [[], self.the_observer(lambda: (setattr(self, "now", self.now + 3700), self.look.look())), None]
            self.answer = "accepted"
            (w.c.root / "leftovers" / "x").unlink()
            told["after an hour"] = [[], [], self.after_an_hour(w)]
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
            "coordinator deployed again over a lost owner": None}
    OPEN = {"silent, then back": "FOUND_OPEN", "a backup was refused": "FOUND_OPEN", "the observer runs again": "FOUND_OPEN", "a backup was refused, later all is well": "FOUND_OPEN", "killed, then reopened by a person": "OPENED", "left in order": "OPENED", "coordinator deployed again": "FOUND_OPEN", "the last write came late": "FOUND_OPEN"}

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
        self.assertEqual(json.loads(told["the observer does not run"][1][-1].split(" ", 1)[1])["reason"], "NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE")  # so it is in every sitting between the two deployments of this step, and the step says so
        self.assertIn("NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE", " ".join(sr.BY_NAME[CONTROL]["actions"]))
        self.assertTrue(told["the observer does not run"][2])
        again = [json.loads(x.split(" ", 1)[1])["reason"] for x in told["reopened, and then the observer is gone"][1]]
        self.assertEqual(again[-2:], ["OPENED", "NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE"])  # a word that is new after OPENED is said (rt-counterfeit, round 34)
        self.assertEqual((told["a backup goes on"][0][:3], json.loads(told["a backup goes on"][1][-1].split(" ", 1)[1])["reason"]), (["BUSY"] * 3, "BACKUP_BEGINS"))  # the last line as long as it goes on
        self.assertNotIn(json.loads(told["the backup has ended"][1][-1].split(" ", 1)[1])["reason"], ("BACKUP_BEGINS", "REOPEN_BY_PERSON"))
        cases.append(("a backup goes on", act.more_lines(ev, "coordinator", *told["a backup goes on"][1]), "COORDINATOR_NOT_OPEN"))
        kept = told["no backup can begin, and a person reopens"]
        self.assertEqual(([json.loads(x.split(" ", 1)[1])["reason"] for x in kept[1]], kept[2]), (["NO_BACKUP_CAN_BEGIN_THE_DUE_IS_TOO_FAR_AHEAD", "REOPEN_BY_PERSON", "OPENED", "NO_BACKUP_CAN_BEGIN_THE_DUE_IS_TOO_FAR_AHEAD"], True))  # rt-counterfeit R34-CF1: until round 6 the last word stayed OPENED
        cases.append(("no backup can begin, and a person reopens", act.more_lines(ev, "coordinator", *kept[1]), "NO_BACKUP_CAN_BEGIN"))
        cases.append(("the observer does not run", act.more_lines(ev, "coordinator", *told["the observer does not run"][1]), "NO_BACKUP_CAN_BEGIN"))
        self.assertIn('"open": true', told["killed"][1][-1])  # the fault: the gate says open beside STAYS_SHUT_
        self.assertFalse(told["killed"][2])
        self.each(CONTROL, cases)
        for how, word in self.OPEN.items():
            self.assertEqual((json.loads(told[how][1][-1].split(" ", 1)[1])["reason"], told[how][2]), (word, True), how)
            row = act.more_lines(ev, "coordinator", *told[how][1])["supervisor_logs"]["coordinator"]
            sr.coordinator_is_open(sr.supervisor_lines({"coordinator": row}, ("coordinator",))["coordinator"])  # read as a close reads them
        late = told["the last write came late"][1]  # round 10 of the programs: the word comes once more when the file says OPEN
        self.assertEqual([[x[k] for k in ("reason", "phase")] for x in (json.loads(y.split(" ", 1)[1]) for y in late)], [["OPENED_BUT_NOT_YET_WRITTEN", "PUBLISHING"], ["OPENED", "PUBLISHING"], ["FOUND_OPEN", "OPEN"]])
        self.each(CONTROL, [("before it was written", act.more_lines(ev, "coordinator", *late[:-1]), "COORDINATOR_NOT_OPEN")])
        self.assertIn('"stage"', told["a backup was refused, later all is well"][1][0])
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "coordinator", *told["the observer runs again"][1], *told["left in order"][1], *told["a backup was refused, later all is well"][1], *late)))

    def test_the_last_line_of_the_observer(self):
        told = real_lines()
        ev = self.opened(CONTROL)
        lines = ev["supervisor_logs"]["observer"]["lines"]
        self.each(CONTROL, [("mail " + how, act.more_lines(ev, "observer", *told["mail " + how][1]), FAILED) for how in ("failed", "unknown")] + [
            ("a service was killed", act.more_lines(ev, "observer", *told["a service was killed"][1]), "THE_OBSERVER_TOLD_A_TROUBLE:LOCKED"),
            ("nobody reports", act.more_lines(ev, "observer", *told["nobody reports"][1]), "THE_OBSERVER_TOLD_A_TROUBLE:NOT_HEARD"),
            ("no backup", act.more_lines(ev, "observer", *told["no backup"][1]), "THE_OBSERVER_TOLD_A_TROUBLE:MISSING_TRIGGER"),
            ("its volume is armed already", act.only(ev, "observer", ['ZBM_BACKUP {"member": null, "phase": "REFUSED", "reason": "THE_OBSERVER_IS_ARMED_FOR_ANOTHER_FIRST_DUE", "who": "observer"}']), "OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE"),
            ("it does not start", act.more_lines(ev, "observer", 'ZBM_BACKUP {"member": null, "phase": "REFUSED", "reason": "THE_FIRST_DUE_IS_TOO_FAR_AHEAD", "who": "observer"}'), "SUPERVISOR_DID_NOT_START:observer"),
            ("an earlier start sent the mail", act.more_lines(ev, "observer", lines[0]), FAILED),
            ("a mail of which no line says when it began", act.more_lines(ev, "observer", lines[-1].replace("test-0001", "0" * 16)), "THE_OBSERVER_TOLD_A_TROUBLE:UNKNOWN"),
            ("trouble after the mail, then one mail in doubt", act.more_lines(ev, "observer", act.observer("ALERTS_GO_ON"), lines[-1].replace('"secondary": "ACCEPTED"', '"secondary": "UNKNOWN"')), FAILED),
            ("a word of tomorrow", act.more_lines(ev, "observer", act.observer("SENDS_AGAIN")), "OBSERVER_CANNOT_TELL"),
            ("ARMED without its due after it", act.more_lines(ev, "observer", act.observer("ARMED")), "OBSERVER_CANNOT_TELL"),
            ("armed first for the right due, then for another", act.more_lines(ev, "observer", lines[0].replace('"expected_due": ', '"expected_due": 1'), lines[1]), "OBSERVER_ARMED_FOR_ANOTHER_DUE")])
        accepted, names = told["mail accepted"][1][-1].replace('"id-', '"provider-receipt-'), ["provider-receipt-1", "provider-receipt-2"]  # as long as those of the provider
        good = {**act.only(ev, "observer", [lines[0].replace('"expected_due": ', '"expected_due": 1'), *told["mail failed"][1], lines[0], accepted, act.observer("ALERTS_REFUSED_UNEXPECTED"), act.observer("ALERTS_GO_ON")]), "alert_delivery_receipt_id": names[0]}
        self.assertIn('"UNKNOWN"', told["mail unknown, then accepted"][1][0])  # round 3: the same number is tried again by the observer itself, and the line that says so comes later
        observed = [json.loads(x.split(" ", 1)[1]) for x in [lines[0], *told["nobody reports"][1], *told["a service was killed"][1], *told["mail unknown, then accepted"][1]]]
        due = observed[0]["expected_due"]
        self.assertIsNone(armed_and_told(observed, due, observed[-1]["provider_message_ids"][0]))
        for n in range(len(told["nobody reports"][1]), len(observed) - 1):  # until the last answer has come: no
            with self.assertRaises(sr.Refused):
                armed_and_told(observed[:n + 1], due, observed[-1]["provider_message_ids"][0])
        self.assertIsNone(self.close(CONTROL, good))  # deployed once more for the right due, and the next number was taken
        self.assertNotIn("LOOK", self.chain()[-1]["note"])  # nothing but tests was told


class TheTroubles(act.Base):
    """Round 33 (rt-counterfeit R33-CF2): what the observer told beside its tests is named, with its own word and the advice of its mail."""

    def test_a_damaged_store_and_the_next_test_number(self):
        told = {how: [x.replace('"id-', '"provider-receipt-') for x in real_lines()[how][1]] for how in ("a store is damaged", "a store is damaged, and the observer was deployed again", "the damage is repaired")}
        read = lambda some: [json.loads(x.split(" ", 1)[1]) for x in some]  # noqa: E731
        key = "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED:ledger"
        self.assertEqual([(x["reason"], x["event"]) for x in read(told["the damage is repaired"])], [("OVER", key)])
        ev = self.opened(CONTROL)
        armed = ev["supervisor_logs"]["observer"]["lines"][0]
        for how, number in (("a store is damaged", "test-0013"), ("a store is damaged, and the observer was deployed again", "test-0014")):  # the new log tells it anew: nothing hides it
            words = read(told[how])
            self.assertIn(("TROUBLE", key, None), [(x["reason"], x["event"], x.get("level")) for x in words])
            self.assertEqual((words[-1]["event"], words[-1]["secondary"]), (number, "ACCEPTED"))
            bad = {**act.only(ev, "observer", [armed, *told[how]]), "alert_delivery_receipt_id": words[-1]["provider_message_ids"][0]}
            self.each(CONTROL, [(how, bad, "THE_OBSERVER_TOLD_A_TROUBLE:DAMAGED")])
            [more] = self.told
            self.assertEqual(more["it_told"], '"APPLICATION_SAYS_ITS_STORE_IS_DAMAGED:ledger":NOT_OUR_WORDS')
            self.assertIn("deploy that service again, then repair reopen", more["what_to_do"])
        self.assertIsNone(self.close(CONTROL, act.more_lines(bad, "observer", *told["the damage is repaired"])))
        note = self.chain()[-1]["note"]
        self.assertNotIn("LOOK", note)
        self.assertIn("NOT PROVEN for compliance, coordinator, finance, ledger, legal, observer, seo: the lines were given without their times", note)

    def test_half_full_may_stand_and_more_may_not(self):
        lines = [json.loads(x.split(" ", 1)[1]) for x in real_lines()["levels"][1]]
        self.assertEqual([(x["event"], x["reason"], x.get("level")) for x in lines], [
            (k, "OVER" if level is None else "TROUBLE", level) for level in ("HALF", "URGENT", "FULL", "HALF", None) for k in ("STORAGE:finance", "START:ledger")])
        t = "THE_OBSERVER_TOLD_A_TROUBLE:"
        for n, want in enumerate((["STORAGE:finance"], ["STORAGE:finance", "START:ledger"], t + "STORAGE", t + "STORAGE", t + "STORAGE", t + "STORAGE", t + "START_AT_RISK", ["STORAGE:finance", "START:ledger"], ["START:ledger"], []), 1):
            got = self.judged(*lines[:n])
            self.assertEqual(got, want if type(want) is str else [k + " (at half of its limit)" for k in want], n)
        mail = {"event": "STORAGE:finance", "primary": "ACCEPTED", "reason": "ALERT"}
        self.assertEqual(self.judged(lines[0], mail, mail), ["STORAGE:finance (at half of its limit)"])  # its daily mail says nothing of the level
        self.assertEqual(self.judged(*lines[:4]), t + "STORAGE")
        self.assertEqual([x["subject_of_its_mail"] for x in self.more], ["STORAGE", "START AT RISK"])  # every one is named
        self.assertEqual([x["line"] for x in self.more], [4, 5])
        ev = self.opened(CONTROL)
        half, mail = real_lines()["levels"][1][:1], act.told("STORAGE:finance")
        self.each(CONTROL, [("no mail about it yet", act.more_lines(ev, "observer", *half), "THE_LAST_MAIL_DID_NOT_REACH_YOU")])
        self.assertEqual(self.told, [{"line": 3, "no_mail_was_taken_since_for": '"STORAGE:finance":NOT_OUR_WORDS'}])
        self.assertIsNone(self.close(CONTROL, act.more_lines(ev, "observer", *half, mail)))
        self.assertIn("LOOK, the observer also told: STORAGE:finance (at half of its limit). What each asks of you stands in its mail", self.chain()[-1]["note"])

    def test_the_note_says_when_no_line_had_a_time(self):
        """An owner's close and the last one; control-activation is in the test above."""
        for step, names in (("owner-activation:legal", ("legal",)), (SCHEDULE, ("coordinator", "observer"))):
            for timed in (False, True):
                with self.subTest(step=step, timed=timed):
                    rs.restart(self)
                    ev = self.opened(step)
                    for name in names:
                        row = ev["supervisor_logs"][name]
                        ev = act.only(ev, name, [(row["deployment_created_at"] + " " if timed else "") + x for x in row["lines"]])
                    self.assertIsNone(self.close(step, ev))
                    self.assertEqual(self.chain()[-1]["note"].count("NOT PROVEN for " + ", ".join(names) + ": the lines were given without their times"), 0 if timed else 1)

    def test_the_last_activation_asks_the_observer_too(self):
        """Round 34 (rt-counterfeit R34-CF2): a trouble that only the observer tells, after control-activation: all are open, the trigger ends well."""
        told = real_lines()
        ev = self.opened(SCHEDULE)
        armed = ev["supervisor_logs"]["observer"]["lines"][0]
        self.each(SCHEDULE, [
            (how, act.more_lines(ev, "observer", *told[how][1]), "THE_OBSERVER_TOLD_A_TROUBLE:" + word) for how, word in (
                ("a store is damaged", "DAMAGED"), ("a store is damaged, and the observer was deployed again", "DAMAGED"), ("nobody reports", "NOT_HEARD"), ("a service was killed", "LOCKED"))] + [
            ("armed for another due", act.only(ev, "observer", [armed.replace('"expected_due": ', '"expected_due": 1')]), "OBSERVER_ARMED_FOR_ANOTHER_DUE"),
            ("it cannot send", act.more_lines(ev, "observer", act.observer("ALERTS_REFUSED_UNEXPECTED")), "OBSERVER_CANNOT_TELL"),
            ("not its log", act.more_lines(ev, "observer", act.observer("SENDS_AGAIN")), "OBSERVER_CANNOT_TELL"),
            *[(how, act.more_lines(ev, "observer", *told[how][1]), "THE_LAST_MAIL_DID_NOT_REACH_YOU") for how in ("mail failed", "mail unknown", "half full, and the provider refuses")],
            ("half full, and no mail yet", act.more_lines(ev, "observer", *told["levels"][1][:1]), "THE_LAST_MAIL_DID_NOT_REACH_YOU"),
            ("half full, its own mail refused, another one taken", act.more_lines(ev, "observer", *told["half full, and the provider refuses"][1], act.told("NOT_HEARD"), act.over("NOT_HEARD")), "THE_LAST_MAIL_DID_NOT_REACH_YOU"),
            ("started anew, and silent", act.more_lines(ev, "observer", armed), "NO_MAIL_SINCE_ITS_LAST_START"), ("never a mail", act.only(ev, "observer", [armed]), "NO_MAIL_SINCE_ITS_LAST_START"),
            ("started anew, silent, and it can send", act.more_lines(ev, "observer", armed, act.observer("ALERTS_REFUSED_UNEXPECTED"), act.observer("ALERTS_GO_ON")), "NO_MAIL_SINCE_ITS_LAST_START"),
            ("half full, and only another mail", act.more_lines(ev, "observer", *told["levels"][1][:1], act.told("NOT_HEARD:x"), act.over("NOT_HEARD:x")), "THE_LAST_MAIL_DID_NOT_REACH_YOU")])
        self.assertEqual([json.loads(x.split(" ", 1)[1]).get("primary") for x in told["half full, and the provider refuses"][1]], [None, "FAILED"])
        good = act.more_lines(ev, "observer", *told["mail accepted"][1], *told["a store is damaged"][1], *told["the damage is repaired"][1], *told["levels"][1][:1], act.told("test-0015"))  # a test alert shows as well that the mails go out
        self.assertIsNone(self.close(SCHEDULE, good))
        note = self.chain()[-1]["note"]
        self.assertIn("that of the observer tells no trouble that stands", note)
        self.assertIn("LOOK, the observer also told: STORAGE:finance (at half of its limit)", note)

    def judged(self, *lines):
        self.more = None
        try:
            return sr.observer_troubles([{"reason": "ARMED", "expected_due": 5}, *lines])
        except sr.Refused as e:
            self.assertIsNotNone(sr.credential_plan.how_of(str(e)))
            self.more = e.more
            return str(e)

    def test_the_own_volumes_of_the_two(self):
        """Round 35 (rt-counterfeit R35-CF4): no store of a client; the words of their mail."""
        program = (COLD / "schedule_state.py").read_text()
        for name, words, more in (("coordinator", "nothing can be written there: no backup, and no reopening", ". The mail may also name the time that a copy takes: at its limit every backup fails"), ("observer", "nobody can be mailed", "")):
            self.assertIn("When it is full " + words, program)
            self.assertEqual(self.judged({"event": "STORAGE:" + name, "level": "URGENT", "reason": "TROUBLE"}), "THE_OBSERVER_TOLD_A_TROUBLE:STORAGE")
            self.assertEqual(self.more[0]["what_to_do"], "contact the coordinator of this project: the own volume of that service fills up. When it is full, " + words + more)
        self.judged({"event": "STORAGE:legal", "level": "URGENT", "reason": "TROUBLE"})
        self.assertIn("no client before the storage release", self.more[0]["what_to_do"])

    def test_no_advice_breaks_what_is_under_way(self):
        """Round 36, as the mails of round 8: whoever is told to deploy is told first how to see that nothing goes on. The words of the log are those of the programs."""
        said = {ast.unparse(n.args[0]) for f in COLD.glob("*.py") for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "tell" and n.args}
        self.assertLess({"'BACKUP_BEGINS'", "'REOPEN_BY_' + by", "'OPENED_BUT_NOT_YET_WRITTEN'", "reason"}, said)
        self.assertIn("'NO_ANSWER_FOR_15_MINUTES_WHILE_'+under[0]", (COLD / "self_open.py").read_text())
        rule = "BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. Wait until the last line is none of these"
        for key in ("APPLICATION_SAYS_ITS_STORE_IS_DAMAGED:ledger", "APPLICATION_DOES_NOT_ANSWER:seo", "STORAGE_NOT_MEASURED:legal", "START:ledger"):
            self.judged({"event": key, "level": "URGENT", "reason": "TROUBLE"})
            self.assertIn(rule, self.more[0]["what_to_do"], key)
        source = (ROOT / "deploy/gate5/sitting_runner.py").read_text()
        table = ast.literal_eval(next(n.value for n in ast.parse(source).body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "TROUBLES"))
        deploys = sorted(k for k, (_, advice) in table.items() if "deploy" in advice)
        self.assertEqual(deploys, ["APPLICATION_DOES_NOT_ANSWER", "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED", "NOT_HEARD", "START", "STORAGE_NOT_MEASURED"])  # those above; NOT_HEARD: only a coordinator that has stopped
        for key in ("NOT_HEARD", "BLOCKED", "SHUT:X:legal", "DOWN:legal", "RECOVERY_LOCKED"):  # these name no deployment, or only that of a program that has stopped
            self.judged({"event": key, "level": None, "reason": "TROUBLE"})
            self.assertNotIn(rule, self.more[0]["what_to_do"], key)
        self.judged({"event": "NOT_HEARD", "level": None, "reason": "TROUBLE"})
        self.assertIn("If it has stopped, deploy it again. If it runs, leave it alone", self.more[0]["what_to_do"])
        self.assertIn("If it has stopped, deploy it again. If it runs, leave it alone", (COLD / "advice.py").read_text())
        opens = next(ast.literal_eval(n.value) for n in ast.parse((COLD / "admin_entrypoint.py").read_text()).body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "OPENS")
        self.assertEqual(opens, {"inspect", "reopen", "end-backup"})  # what may be typed in the container of the coordinator: the checklist and the runner name these there
        self.assertIn("/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py repair inspect`. It only reads. `\"under_way\":null`", (ROOT / "docs/deploy/gate5-sitting-checklist.md").read_text())
        self.assertIn("'under_way':says(c)", (COLD / "coordinator_repair.py").read_text())
        self.assertIn(rule, sr.REOPEN)
        self.assertIn(rule, " ".join(sr.BY_NAME["capacity"]["actions"]))
        for step in (CONTROL, SCHEDULE):
            self.assertIn(rule, " ".join(sr.BY_NAME[step]["actions"]))
        for code in ("OWNER_NOT_OPEN:seo", "SERVICE_NOT_RUNNING:seo"):
            self.assertIn("no backup and no reopening goes on", sr.credential_plan.how_of(code))
        self.assertIn("A backup or reopening goes on, also with a silent service: wait until it ends", sr.credential_plan.how_of("COORDINATOR_NOT_OPEN"))

    def test_the_mail_that_says_give_no_command(self):
        """Round 9 of the programs: a silence while all are shut is told under SHUT, and its mail says to wait."""
        self.assertIn("and give no command'", (COLD / "advice.py").read_text())
        self.judged({"event": "SHUT:NO_ANSWER_FOR_15_MINUTES_WHILE_REOPENING:legal", "level": None, "reason": "TROUBLE"})
        self.assertEqual((self.more[0]["subject_of_its_mail"], self.more[0]["what_to_do"]), ("LOCKED", "what the mail says: a command, or to wait and give none"))

    def test_the_same_word_twice_and_a_long_one(self):
        day = {"event": "OPENED_BY_ITSELF:20815", "reason": "ALERT"}
        self.assertEqual(self.judged(day, day), ["OPENED_BY_ITSELF:20815"])
        good = {"event": "BACKUP_DONE:cold-" + "a" * 32, "primary": "ACCEPTED", "reason": "ALERT"}  # round 15 of the programs: every good backup brings a mail
        self.assertEqual(self.judged(good, good), [good["event"]])
        self.assertEqual(self.judged({"event": good["event"], "level": None, "reason": "TROUBLE"}), "THE_OBSERVER_TOLD_A_TROUBLE:UNKNOWN")
        [said] = self.judged({"event": "OPENED_BY_ITSELF:" + "7" * 900, "reason": "ALERT"})
        self.assertLessEqual(len(said), 80)

    def test_every_key_of_the_programs(self):
        """By hand, each key the observer can make a mail of: what the runner says of it alone, and that only OVER ends it."""
        tree = ast.parse((COLD / "schedule_state.py").read_text())
        made = {ast.unparse(n.args[0]) for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "add"}
        self.assertEqual(made, {"'SHUT:%s:all' % t['word']", "'SHUT:%s:%s' % (t['word'], t['member'] or 'all')", "'NOT_SETTLED:' + w['word']", "'NOT_HEARD'", "'NO_BACKUP:%d:%s' % (due, what)", "key", "'OPENED_BY_ITSELF:%d' % o['day']", "'STORAGE:' + m", "'START:' + m", "'BLOCKED'", "'DOWN:' + w['member']",
                                "key + ':' + n['what']", "key + ':ONCE'", "key + ':NO_YES'", "key + ':DOOR'", "'BACKUP_DONE:' + g['locator']['set_id']", "'RECOVERY_BEGUN:' + b['run']"})
        notices = next(ast.literal_eval(n.value) for n in ast.walk(tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "NOTICES")
        self.assertEqual(set(notices), {"START_AT_RISK", "STORAGE_HALF", "STORAGE_URGENT", "STORAGE_NOT_MEASURED", "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED", "APPLICATION_DOES_NOT_ANSWER", "WOULD_NOT_START_AGAIN", "NEW_MONEY_IS_HELD",
                                        "NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE", "BOOKS_AND_STRIPE_DIFFER", "NOBODY_COMPARES_BOOKS_AND_STRIPE", "THE_WATCH_AFTER_THE_RECOVERY_IS_OVER",
                                        "BOOKS_AND_STRIPE_ARE_NOT_COMPARED", "INVOICES_ARE_HELD", "WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ", "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", "PAGES_CAN_STILL_BE_PAID", "INVOICES_MAY_BE_FOR_THE_SAME_WORK", "INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP", "THE_SECOND_LOOK_IS_WAITED_FOR", "MONEY_BELONGS_TO_NO_INVOICE", "A_PAYMENT_IS_SETTLED_BY_A_PERSON", "ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ", "NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN", "A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD", "IT_IS_OPEN_ON_AN_OLDER_VOLUME", "A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT", "NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES", "ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ", "THE_DAILY_LOOK_FAILS"})
        t = "THE_OBSERVER_TOLD_A_TROUBLE:"
        heads = {"OPENED_BY_ITSELF"}
        for key, word in (
                ("APPLICATION_SAYS_ITS_STORE_IS_DAMAGED:ledger", "DAMAGED"), ("APPLICATION_DOES_NOT_ANSWER:seo", "NO_ANSWER"), ("STORAGE_NOT_MEASURED:legal", "STORAGE"), ("STORAGE:finance", "STORAGE"), ("STORAGE:coordinator", "STORAGE"), ("STORAGE:observer", "STORAGE"), ("START:ledger", "START_AT_RISK"),
                ("SHUT:OWNER_WAS_NOT_LEFT_IN_ORDER:legal", "LOCKED"), ("SHUT:GOOD_LOCATOR_NOT_KNOWN:all", "LOCATOR"), ("NOT_SETTLED:WAITS_FOR_AN_OWNER", "NOT_SETTLED"), ("NOT_HEARD", "NOT_HEARD"), ("BLOCKED", "NO_BACKUP_POSSIBLE"), ("DOWN:legal,seo", "LOCKED"),
                ("NO_BACKUP:1798542000:MISSING", "MISSING_TRIGGER"), ("NO_BACKUP:1798542000:OVERDUE", "OVERDUE"), ("NO_BACKUP:1798542000:FAILED", "BACKUP_FAILED"), ("ARCHIVE_FULL:legal", "ARCHIVE_FULL"), ("RECOVERY_LOCKED", "LOCKED"), ("WOULD_NOT_START_AGAIN:legal", "WOULD_NOT_START_AGAIN"), ("NEW_MONEY_IS_HELD:finance", "NEW_MONEY_IS_HELD"),
                ("NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE:finance", "NEW_MONEY_IS_HELD"), ("BOOKS_AND_STRIPE_DIFFER:finance", "BOOKS_AND_STRIPE_DIFFER"), ("NOBODY_COMPARES_BOOKS_AND_STRIPE:finance", "NOBODY_COMPARES"), ("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER:finance", "RECOVERY_IS_OVER"),
                ("BOOKS_AND_STRIPE_ARE_NOT_COMPARED:coordinator", "BOOKS_NOT_COMPARED"), ("INVOICES_ARE_HELD:coordinator", "INVOICES_ARE_HELD"), ("WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ:coordinator", "WHO_WAITS_FOR_US"), ("CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM:coordinator", "CONTACT_THESE_CLIENTS"), ("PAGES_CAN_STILL_BE_PAID:coordinator", "PAGES_ARE_OPEN"), ("INVOICES_MAY_BE_FOR_THE_SAME_WORK:coordinator", "THE_SAME_WORK"), ("INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP:coordinator", "LOOK_AT_THESE_INVOICES"), ("THE_SECOND_LOOK_IS_WAITED_FOR:finance", "NO_PAYMENT_PAGES"), ("THE_SECOND_LOOK_IS_WAITED_FOR:finance:DOOR", "NO_PAYMENT_PAGES"), ("MONEY_BELONGS_TO_NO_INVOICE:coordinator", "PAID_TWICE"), ("A_PAYMENT_IS_SETTLED_BY_A_PERSON:coordinator", "SETTLED_BY_YOUR_WORD"), ("ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ:coordinator", "A_COPY_IS_BAD"), ("RECOVERY_BEGUN:cold-1", "RECOVERY_HAS_BEGUN"), ("NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN:coordinator", "NOBODY_KNOWS"), ("A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD:coordinator", "A_PART_WAS_NOT_UNDERSTOOD"), ("IT_IS_OPEN_ON_AN_OLDER_VOLUME:coordinator", "OLDER_VOLUME"), ("A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT:coordinator", "OLDER_VOLUME"), ("NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES:coordinator", "BOTH_COPIES_ARE_BAD"), ("ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ:coordinator", "A_COPY_IS_BAD"), ("THE_DAILY_LOOK_FAILS:coordinator", "A_LOOK_FAILS"), ("NEW_MONEY_IS_HELD:finance:NO_YES", "NEW_MONEY_IS_HELD"), ("BOOKS_AND_STRIPE_DIFFER:finance:ONCE", "BOOKS_AND_STRIPE_DIFFER"),
                ("A_WORD_OF_TOMORROW:legal", "UNKNOWN"), ("A_WORD_OF_TOMORROW:MISSING", "UNKNOWN"), ("A_WORD_OF_TOMORROW:observer", "UNKNOWN"), ("", "UNKNOWN"), (7, "UNKNOWN"), ("test-0001", "UNKNOWN")):
            begins, ends, mail = {"event": key, "level": None, "reason": "TROUBLE"}, {"event": key, "reason": "OVER"}, {"event": key, "primary": "ACCEPTED", "reason": "ALERT"}
            other = {"event": "ANOTHER:legal", "reason": "OVER"}
            for lines in ([begins], [begins, mail], [begins, ends, begins], [begins, other], *([[mail]] if key != "test-0001" else [])):
                self.assertEqual(self.judged(*lines), t + word, (key, lines))
            for lines in ([begins, ends], [begins, mail, ends], [begins, {"reason": "ARMED", "expected_due": 5}]):  # a new start tells anew what stands
                self.assertEqual(self.judged(*lines), [], (key, lines))
            for level in ("HALF", "URGENT", "FULL", "half", 1):
                half = level == "HALF" and word in ("STORAGE", "START_AT_RISK") and not key.startswith("STORAGE_NOT")
                self.assertEqual(self.judged({**begins, "level": level}), [key + " (at half of its limit)"] if half else t + word, (key, level))
            heads.add(str(key).partition(":")[0])
        self.assertEqual(self.judged({"event": "test-0001", "reason": "ALERT"}), [])
        self.assertEqual(self.judged({"event": "OPENED_BY_ITSELF:20815", "level": None, "reason": "TROUBLE"}), t + "UNKNOWN")  # the programs say no such line
        self.assertEqual(set(sr.TROUBLES), heads - {"OPENED_BY_ITSELF", "A_WORD_OF_TOMORROW", "", "7", "test-0001"})


class TheMails(unittest.TestCase):
    """Which mails a normal sitting brings stands in the checklist: every subject the programs know, and what each step may bring."""

    def test_every_subject_is_in_the_checklist(self):
        tree = ast.parse((COLD / "schedule_state.py").read_text())
        subjects = {x.value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "add" for x in ast.walk(n.args[2]) if isinstance(x, ast.Constant) and x.value.isupper()}
        by_hand = {"TEST", "LOCKED", "LOCATOR", "STORAGE", "STORAGE_HALF", "URGENT STORAGE", "DAMAGED", "NO_ANSWER", "START AT RISK", "NO_BACKUP_POSSIBLE", "NOT_SETTLED", "NOT_HEARD", "FAILED", "OVERDUE", "MISSING", "BACKUP_FAILED", "MISSING_TRIGGER", "ARCHIVE_FULL", "OPENED_BY_ITSELF", "WOULD NOT START AGAIN", "NEW MONEY IS HELD", "BOOKS AND STRIPE DIFFER", "NOBODY COMPARES", "RECOVERY IS OVER", "A COPY IS BAD", "A LOOK FAILS", "A PART WAS NOT UNDERSTOOD", "BACKUP DONE", "BOOKS NOT COMPARED", "BOTH COPIES ARE BAD", "CONTACT THESE CLIENTS", "INVOICES ARE HELD", "NEW MONEY IS NOT HELD", "NOBODY KNOWS", "OLDER VOLUME", "PAGES ARE OPEN", "PAID TWICE", "RECOVERY HAS BEGUN", "SETTLED BY YOUR WORD", "THE SAME WORK", "WHO WAITS FOR US", "LOOK AT THESE INVOICES", "NO PAYMENT PAGES"}  # FAILED, MISSING and STORAGE_HALF: words it compares with
        self.assertEqual(subjects, by_hand)
        text = (ROOT / "docs/deploy/gate5-sitting-checklist.md").read_text()
        part = text[text.index("- **Which mails come in a normal sitting**"):]
        part = part[:part.index("\n- **", 5)]
        waits = {t.id: x for n in tree.body if isinstance(n, ast.Assign) for t, x in [(n.targets[0], ast.unparse(n.value))] if isinstance(t, ast.Name)}
        for name, value, words in (("LONGEST", "12 * 3600", "never more than 12 hours"), ("WAY", "900", "does not come to an end for 15 minutes"), ("WAY", "900", "has not been at it for 15 minutes"), ("QUIET", "900", "the coordinator has not reported for 15 minutes")):
            self.assertEqual(waits[name], value)
            self.assertIn(words, part)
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
            if step == SCHEDULE:
                logs["observer"] = {**logs["observer"], "captured_at": taken}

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
            else:
                cases += [("the observer before the export", when("observer", at(taken, microseconds=-1)), "OBSERVER_LOG_OLDER_THAN_THE_EXPORT"), ("the observer after it", when("observer", at(taken, seconds=1, microseconds=1)), "COORDINATOR_LOG_NOT_READ_LAST")]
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
            for names in (("observer",), ("observer", "coordinator")):  # the log of the observer as well (round 34)
                logs = ev["supervisor_logs"]
                old = {**ev, "supervisor_logs": {**logs, **{n: {**logs[n], "captured_at": at(made, **early)} for n in names}}}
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
            self.more = e.more
            return str(e)

    def test_newest_first(self):
        found, lost = coordinator("FOUND_OPEN"), coordinator("STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER")
        order, other = "SUPERVISOR_LOG_ORDER:coordinator", "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:coordinator"
        for lines, want in (
                ([found, lost], None), ([lost, found], order), ([coordinator("OPENED"), coordinator("FIRST_START")], order), ([coordinator("OPENED")], order), ([coordinator("RUN_NOT_IDLE"), found], order), ([coordinator("WAITS_FOR_AN_OWNER"), found], order),
                (["2026-12-28T10:00:01Z " + found, "2026-12-28T10:00:01Z " + lost], None), (["2026-12-28T10:00:02Z " + found, "2026-12-28T10:00:01Z " + lost], order),
                (["2026-12-28T02:00:02-08:00 " + found, "2026-12-28T10:00:03+00:00 " + lost], None),
                (["2026-12-28T10:00:00Z " + found], None), (["2026-12-28T09:59:59.500Z " + found], other), (["2026-12-28T09:59:40Z " + coordinator("FIRST_START"), "2026-12-28T09:59:41Z " + coordinator("OPENED")], other),
                (["2026-12-28T10:31:00Z " + found], None), (["2026-12-28T10:31:01Z " + found], other)):
            self.assertEqual(self.judged(lines), want, lines)

    def test_a_time_is_read_to_the_end_or_refused(self):
        """Round 33 (rt-counterfeit R33-CF1): each form that is read is USED: the same two lines newest first are refused, and so is a line of before the deployment."""
        found, later = coordinator("FOUND_OPEN"), coordinator("REOPEN_BY_ITSELF")
        order, other, unread = "SUPERVISOR_LOG_ORDER:coordinator", "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:coordinator", "SUPERVISOR_LOG_TIME:coordinator"
        for form in ("2026-12-28T10:0%d:02.615000123Z", "2026-12-28T10:0%d:02.615000Z", "2026-12-28T10:0%d:02.6Z", "2026-12-28T10:0%d:02Z", "2026-12-28 10:0%d:02.615000123Z", "2026-12-28 10:0%d:02 Z", "2026-12-28 10:0%d:02,615+00:00", "2026-12-28T02:0%d:02.615000123-08:00",
                     "2026-12-28 15:3%d:02 +0530", "  2026-12-28T10:0%d:02Z  "):
            self.assertIsNone(self.judged([form % 1 + " " + found, form % 2 + " " + later]), form)
            self.assertEqual(self.judged([form % 2 + " " + found, form % 1 + " " + later]), order, form)
            self.assertEqual(self.judged([(form % 1).replace("12-28", "12-27") + " " + found]), other, form)
        for one, two, want in (("999", "998", None), ("1001", "0999", order)):  # behind the microseconds nothing is compared: cut, not rounded
            self.assertEqual(self.judged(["2026-12-28T10:00:02.000000" + one + "Z " + found, "2026-12-28T10:00:02.000000" + two + "Z " + later]) if one == "999" else
                             self.judged(["2026-12-28T10:00:02.00000" + one + "Z " + found, "2026-12-28T10:00:02.00000" + two + "Z " + later]), want)
        times = sr.line_times("coordinator", {"lines": ["2026-12-28T10:00:02.999999999Z " + found]})
        self.assertEqual(times, [dt.datetime(2026, 12, 28, 10, 0, 2, 999999, tzinfo=dt.timezone.utc)])
        for before, why in (("2026-12-28 10:00:02", "it is a time without a zone"), ("2026-12-28T10:00:02.5", "it is a time without a zone"), ("Dec 28 10:00:02", "it is no time that can be read"), ("text 2026-12-28T10:00:02Z", "it is no time that can be read"),
                            ("2026-12-28T10:00:02Z info", "it is no time that can be read"), ("2026-12-28T10:00:02.1234567891Z", "it is no time that can be read"), ("2026-13-28T10:00:02Z", "it is no time that can be read"), ("2026-12-28T10:00Z", "it is no time that can be read"),
                            ("[inf]", "it is no time that can be read"), ("2026-12-28T10:00:02 UTC", "it is no time that can be read")):
            for lines in ([before + " " + found], ["2026-12-28T10:00:01Z " + found, before + " " + later]):
                self.assertEqual(self.judged(lines), unread, before)
                self.assertEqual(self.more, [{"line": len(lines), "before_it": '"%s":NOT_OUR_WORDS' % before, "why": why}])
        for lines, n in ((["2026-12-28T10:00:02Z " + found, later], 2), (["2026-12-28T10:00:02Z " + found, later, later], 2), ([found, "2026-12-28T10:00:02Z " + later], 1)):
            self.assertEqual(self.judged(lines), unread)
            self.assertEqual(self.more, [{"line": n, "before_it": "", "why": "other lines of this log have a time"}])

    def test_a_log_without_times_says_what_is_not_proven(self):
        logs = {n: {"lines": ["2026-12-28T10:00:02Z " + coordinator("FOUND_OPEN")] if n == "seo" else [coordinator("FOUND_OPEN")] * 2} for n in ("seo", "legal", "coordinator")}
        self.assertEqual(sr.order_not_proven(logs), "; NOT PROVEN for coordinator, legal: the lines were given without their times, so nobody saw that they are in their order and of this deployment")
        self.assertEqual(sr.order_not_proven({"seo": logs["seo"]}), "")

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
            "'OWNER_' + m.upper() + '_' + word(exc)", "'OWNER_' + m.upper() + '_KNOWS_ANOTHER_LAST_BACKUP'", "'OWNER_' + m.upper() + '_NOT_OPEN_AND_IDLE'", "word(exc)"})
        floor = next(n for n in ast.walk(ast.parse((COLD / "idle_rearm.py").read_text())) if isinstance(n, ast.FunctionDef) and n.name == "floor")
        self.assertEqual({ast.unparse(n.args[0]) for n in ast.walk(floor) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "Refused"}, {"OLDER", "FIT", "COORDINATOR"})  # word(exc): one of these three
        volumes = [w for w in fixed_words() if w.startswith("THE_VOLUME") and w not in ("THE_VOLUME_OF_THIS_ROLE_CANNOT_BE_READ_DEPLOY_IT_AGAIN", "THE_VOLUME_OF_THE_SERVICE_IS_OLDER_THAN_THE_ONE_IT_LAST_WORKED_ON")]  # only the role recover, of itself; and what is found when the log is compared (older_volumes), not by floor
        self.assertEqual(len(volumes), 3)
        first = ["STAYS_SHUT_" + x for x in ("PHASE_FAILED", "PHASE", "RUN_NOT_IDLE", "OPERATION_NOT_DONE", "INTERRUPTED_WRITE", "REARM_NOT_DONE", "ADVANCE_NOT_DONE", *("OWNER_" + o.upper() + y for o in OWNERS for y in ("_UNEXPECTED", "_KNOWS_ANOTHER_LAST_BACKUP", "_NOT_OPEN_AND_IDLE")))]
        for word in (*first, *("STAYS_SHUT_" + w for w in volumes), "FIRST_START", "START_OVER", "FOUND_OPEN", "INTERRUPTED_WRITE_PUT_ASIDE", "REOPEN_BY_PERSON", "BACKUP_ENDED_COMPLETE", "BACKUP_BEGINS", "BACKUP_REFUSED_COORDINATOR_NOT_READY"):
            self.assertIsNone(self.judged([coordinator(word)]), word)
        for word in ("STAYS_SHUT_TOO_OFTEN", "STAYS_SHUT_OWNER_DOES_NOT_ANSWER", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER", "STAYS_SHUT_OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", "OPENED", "WAITS_FOR_AN_OWNER", "REOPEN_BY_ITSELF", "BOOKING_TAKEN_BACK", "HAND_OVER_FINISHED", "WAITS_FOR_AN_APPLICATION", "RUN_NOT_IDLE", "X", ""):
            self.assertEqual(self.judged([coordinator(word)]), "SUPERVISOR_LOG_ORDER:coordinator", word)

    def test_who_can_speak_first(self):
        """By hand, each place where the coordinator speaks: can it be the first line of a deployment? Before the first look has ended only its own start speaks, and what came in at the control port, which is open already."""
        first = {
            ("coordinator.py", "'INTERRUPTED_WRITE_PUT_ASIDE'"): True, ("coordinator.py", "'FIRST_START'"): True, ("coordinator.py", "'START_OVER'"): True, ("coordinator.py", "'FOUND_OPEN'"): True, ("coordinator.py", "'STAYS_SHUT_' + reason"): True,
            ("coordinator.py", "'OPENED'"): False,  # behind FIRST_START
            ("coordinator.py", "'OPENED_BUT_NOT_YET_WRITTEN'"): False,  # the end of publish(): behind FIRST_START or BACKUP_BEGINS
            ("self_open.py", "reason"): False,  # by a look, over work that has said itself before
            ("coordinator_rearm.py", "'REOPEN_BY_' + by"): True, ("coordinator_rearm.py", "'OPENED'"): False, ("coordinator_rearm.py", "c.why_shut['reason'] if str(exc) == SILENCE else 'STAYS_SHUT_' + c.why_shut['reason']"): False,  # both behind REOPEN_BY_
            ("given_up.py", "'BACKUP_ENDED_' + ('COMPLETE' if value['complete'] else 'COPY_IN_DOUBT' if value['in_doubt'] else 'NOT_COMPLETE')"): True, ("scheduled_trigger.py", "'BACKUP_REFUSED_' + value['word']"): True, ("scheduled_trigger.py", "'BACKUP_BEGINS'"): True,
            ("self_open.py", "says"): False}  # its looks begin when the first look has ended: below
        self.assertEqual({(f, x) for f, how, x in worded() if how == "tell"}, set(first))
        entry = (COLD / "admin_entrypoint.py").read_text()
        self.assertLess(entry.index("co.begin(retained)"), entry.index("watch=SelfOpen(co)"))

    def test_the_sentences_name_the_way_out(self):
        self.assertIn("only a new deployment does", sr.credential_plan.how_of("SUPERVISOR_DID_NOT_START:seo"))
        self.assertIn("the observer was deployed again since", sr.credential_plan.how_of("TEST_ALERT_NOT_ACCEPTED"))
        sent, numbers = real_lines()["after an hour"][2]
        self.assertEqual(sent, [True, True, False])  # so the same number helps within the hour only
        self.assertEqual({*numbers}, {"taken", "SCHEDULE_OUTBOX_EVIDENCE_REFUSED"})
        page = (ROOT / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertIn("A ninth number is refused (`SCHEDULE_OUTBOX_EVIDENCE_REFUSED`)", page)
        self.assertNotIn("no new test alert is asked for", page)
        self.assertIn("the same number sends nothing any more", page)
        self.assertIn("the same number sends nothing any more", " ".join(sr.BY_NAME[CONTROL]["actions"]))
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
        old = {**new, "supervisor_logs": {**new["supervisor_logs"], "coordinator": {**new["supervisor_logs"]["coordinator"], "lines": row["lines"]}}}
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
        """Whatever it hears: no answer at all, a coordinator that was cut off after the booking, or one after the other. More than two minutes are left for the start of its container."""
        told = real_lines()["trigger"]
        self.assertEqual({how: end for how, (end, _) in told.items()}, {"no answer": "refused", "cut off after the booking": 3, "no answer first, then cut off": 3, "nothing due": 0, "a day ahead": 0,
                                                                              "further ahead before a first backup": 0,  # a sitting by night (D12: up to 28 hours): no wait until three any more
                                                                              "too far ahead": 3, "further ahead after one": 3, "a failed backup, nothing due": 3, "blocked, nothing due": 3, "blocked, then not": 0})
        self.assertLessEqual(max(seconds for _, seconds in told.values()) + 140, 13 * 60)

    def test_a_sitting_by_night(self):
        """D12 gives a sitting that closes closed-configuration after midnight a first due up to 28 hours ahead. Since round 5 of the programs the trigger ends well over it, as long as no backup was ever booked: nothing waits."""
        self.begin_a_sitting(at=dt.datetime(2026, 12, 28, 8, 5, tzinfo=dt.timezone.utc))  # 00:05 in Los Angeles
        self.assertIsNone(self.command("init"))
        self.walk_on(act.o22.STEPS[:act.o22.STEPS.index(SCHEDULE) + 1])
        due = dt.datetime.fromtimestamp(sr.chain_facts(self.chain(), "closed-configuration")["first_due_utc_seconds"], dt.timezone.utc)
        self.assertEqual(due, dt.datetime(2026, 12, 29, 11, tzinfo=dt.timezone.utc))
        self.assertGreater(due - self.production.at, dt.timedelta(days=1))

    def walk_on(self, steps):
        for step in steps:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in ("decisions", "secret-provision"):
                self.assertIsNone(self.close(step, self.close_file(step)), step)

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
            ("read before the trigger was deployed", {**ev, "supervisor_logs": {n: {**r, "captured_at": at(made, microseconds=-1)} for n, r in ev["supervisor_logs"].items()}}, "THE_TRIGGER_MAY_STILL_ASK"),
            ("no log of the observer", {**ev, "supervisor_logs": {"coordinator": row}}, "SUPERVISOR_LOG_SERVICES"), ("the log of an owner too", {**ev, "supervisor_logs": {**ev["supervisor_logs"], "seo": row}}, "(SUPERVISOR_LOG_SERVICES|SCHEDULE_DEPLOYMENT_IDS.*)"),
            ("the log of an older deployment", {**ev, "supervisor_logs": {**ev["supervisor_logs"], "coordinator": {**row, "deployment_id": "00000000-0000-4000-8000-00000000abcd"}}}, ".*coordinator")])
        self.assertIsNone(self.close(SCHEDULE, ev))


class OverMidnight(act.Base):
    """A sitting that begins at 22:30 in Los Angeles and crosses midnight in the middle of a step. Round 33 walked all 24 of them; here those that look at the day."""
    MIDNIGHT = dt.datetime(2026, 12, 28, 8, tzinfo=dt.timezone.utc)

    def in_the_evening(self, step):
        """Everything before `step`; then it is a minute before midnight."""
        self.begin_a_sitting(at=self.MIDNIGHT - dt.timedelta(minutes=90))
        self.assertIsNone(self.command("init"))
        self.walk_on(act.o22.STEPS[:act.o22.STEPS.index(step)])

    walk_on = TheTrigger.walk_on

    def recorded(self):
        return dt.datetime.fromtimestamp(sr.chain_facts(self.chain(), "closed-configuration")["first_due_utc_seconds"], dt.timezone.utc)

    def test_between_begin_and_close(self):
        for step in ("secret-commit", CONTROL, "crash-notification", SCHEDULE):
            with self.subTest(step):
                rs.restart(self)
                self.in_the_evening(step)
                self.production.at = max(self.production.at, self.MIDNIGHT - dt.timedelta(minutes=1))
                self.assertIsNone(self.begin(step, self.files(step)))
                self.production.at = max(self.production.at, self.MIDNIGHT + dt.timedelta(minutes=1))
                self.assertIsNone(self.close(step, self.close_file(step)))
                self.walk_on(act.o22.STEPS[act.o22.STEPS.index(step) + 1:act.o22.STEPS.index(SCHEDULE) + 1])
                self.assertEqual(self.recorded(), dt.datetime(2026, 12, 28, 11, tzinfo=dt.timezone.utc))  # that of the evening, to the end

    def test_the_file_before_and_the_close_after_it(self):
        """closed-configuration is the only step that asks for the day: FIRST_DUE_INVALID, nothing is recorded, and what it says to do leads on."""
        step = "closed-configuration"
        self.in_the_evening(step)
        self.production.at = self.MIDNIGHT - dt.timedelta(minutes=20)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        self.assertLess(self.production.at, self.MIDNIGHT)
        before, self.production.at = self.state(), self.MIDNIGHT + dt.timedelta(seconds=30)
        self.assertEqual(self.close(step, ev), "FIRST_DUE_INVALID")
        self.assertEqual(self.state(), before)
        [more] = self.told
        due = int(dt.datetime(2026, 12, 29, 11, tzinfo=dt.timezone.utc).timestamp())
        self.assertEqual(more["it_must_be"], due)
        self.assertIn("set BACKUP_FIRST_DUE_UTC_SECONDS=%d on observer, commit, deploy observer" % due, more["how"])
        early = ev["committed_at"]
        self.production.wait(seconds=30)
        late = sr.stamp(self.production.at)
        self.production.wait(seconds=30)
        self.production.deploy("observer")
        self.production.wait(seconds=30)
        again = self.close_file(step, again=True)
        self.assertEqual(again["backup_first_due_utc_seconds"], due)
        self.assertIsNone(self.close(step, {**again, "committed_at": {s: late if s == "observer" else early for s in again["staged_services"]}}))
        self.walk_on(act.o22.STEPS[act.o22.STEPS.index(step) + 1:act.o22.STEPS.index(SCHEDULE) + 1])
        self.assertEqual(int(self.recorded().timestamp()), due)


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
