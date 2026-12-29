"""Option B, number 5: the coordinator opens again by itself after clean stops, at most three times an hour, and never in doubt."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import self_open
import test_reopen as part2
from owner_wire import MEMBERS, Refused
from self_open import SelfOpen


class Base(part2.TheCoordinator):
    """The coordinator of the other file; its tests are not run again here."""

    def watch(self, c):
        self.t, self.begun, c.mails = 1_000_000, [], []
        seen = c.observer.call

        def observer(path, body):
            if path != "/submit":
                return seen(path, body)
            if body["action"] == "state-begin":
                return {"start": 1}
            if body["kind"] == "shut" and (not c.mails or [body[k] for k in ("word", "member")] != [c.mails[-1][k] for k in ("word", "member")]):
                c.mails.append(body)  # as the observer: the same trouble is one trouble (test_a_person_is_told.py)
            elif body["kind"] == "fine":
                c.mails.append({"word": None, "member": None})
                c.mails[:] = [m for m in c.mails if m["word"]]
            return {"heard": True}
        c.observer = NS(call=observer)
        c.silences = NS(told=lambda: None)
        c.found_open = lambda: None
        w = SelfOpen(c, now=lambda: self.t)
        self.enterContext(patch.object(self_open, "begin", lambda c, by: self.begun.append(by)))
        return w

    def looks(self, w, n=2):
        return [w.look() for _ in range(n)]


for name in [n for n in dir(part2.TheCoordinator) if n.startswith("test_")]:
    setattr(Base, name, None)


class ItOpens(Base):
    def test_after_a_clean_stop_once_all_is_quiet(self):
        c = self.make()
        w = self.watch(c)
        self.assertEqual((self.looks(w), self.begun, c.mails), (["SETTLES", "REOPENS"], ["ITSELF"], []))

    def test_five_restarts_one_after_the_other_are_one_reopening(self):
        c = self.make()
        w = self.watch(c)
        w.look()
        for i, m in enumerate(m for m in MEMBERS if m != "seo"):
            c.states[m].update(boot=str(i + 3) * 32, phase="RECOVERY_REQUIRED", left_in_order=True)
            self.assertEqual(w.look(), "SETTLES")
        self.assertEqual((w.look(), self.begun), ("REOPENS", ["ITSELF"]))

    def test_a_look_that_breaks_off_is_told_and_stops_no_other(self):
        """R42-BLA-1, the same cause: what this look does beside its judgement broke off in silence, and its last words stood for ever."""
        w = self.watch(self.make(seo={"boot": part2.BOOT, "phase": "OPEN", "child_pid": 7}))
        storage = {"word": "STORAGE_NOT_MEASURED", "member": "seo", "what": None, "used": 0, "limit": 0}
        money = dict(storage, word="NEW_MONEY_IS_HELD")
        w.condition.measure, w.condition.notices = lambda now: None, lambda states, now: [storage]
        words = lambda: [n["word"] for n in w.notices]  # noqa: E731
        for name in ("watch", "notices"):
            with self.subTest(name), patch.object(self_open.after_recovery, "notices", lambda *a: [money]):
                w.look()
                self.assertEqual(words(), ["STORAGE_NOT_MEASURED", "NEW_MONEY_IS_HELD"])
                with patch.object(self_open.after_recovery, name, side_effect=KeyError("x")):
                    w.look()
                    self.t += 899
                    w.look()
                    self.assertEqual(words(), ["STORAGE_NOT_MEASURED", "NEW_MONEY_IS_HELD"])
                    self.t += 1
                    w.condition.notices = lambda states, now: []
                    w.look()
                    self.assertEqual(words(), ["NEW_MONEY_IS_HELD", "THE_DAILY_LOOK_FAILS"])
                w.condition.notices = lambda states, now: [storage]
                w.look()
                self.assertEqual(words(), ["STORAGE_NOT_MEASURED", "NEW_MONEY_IS_HELD"])

    def test_all_open_and_only_its_own_gate_shut(self):
        c = self.make(seo={"boot": part2.BOOT, "phase": "OPEN", "child_pid": 7})
        w = self.watch(c)
        self.assertEqual(w.look(), "FINE")
        c.front.opened = False
        self.assertEqual((w.look(), c.front.opened, self.begun), ("FOUND_OPEN", True, []))
        c.front.opened, c.found_open = False, lambda: "ADVANCE_NOT_DONE"
        self.assertEqual((w.look(), c.front.opened), ("STAYS_SHUT_ADVANCE_NOT_DONE", False))


    def test_a_backup_that_begins_while_it_asks_is_left_alone(self):
        """The answers are old by then: the gate that the backup has shut must stay shut."""
        for begins in ({"phase": "PREPARING"}, {"schedule": {"due": 1}}, None):
            c = self.make(seo={"boot": part2.BOOT, "phase": "OPEN", "child_pid": 7})
            w = self.watch(c)
            real = c.clients[MEMBERS[-1]]

            def last(*a, real=real, c=c, begins=begins):
                c.front.opened = False
                c.doc = {**c.doc, **(begins or {})}
                c.normal_active = True
                return real.call(*a)
            c.clients[MEMBERS[-1]] = NS(call=last)
            self.assertEqual((w.look(), c.front.opened), ("BUSY", False))


class ItStaysShut(Base):
    def test_in_every_doubt_with_one_mail(self):
        for change, word in (({"seo": {"left_in_order": False}}, "OWNER_WAS_NOT_LEFT_IN_ORDER"), ({"legal": {"in_doubt": True, "fenced": True}}, "OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST"), ({"legal": {"phase": "CLOSED"}}, "OWNER_WAS_NOT_LEFT_IN_ORDER"),
                             ({"legal": {"run": "cold-" + "9" * 32}}, "THE_VOLUMES_DO_NOT_FIT_TOGETHER_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST")):
            with self.subTest(word=word, change=change):
                (self.d / "self-open.json").unlink(missing_ok=True)
                c = self.make(**change)
                w = self.watch(c)
                self.assertEqual((set(self.looks(w, 4)), self.begun, len(c.mails), c.said), ({"STAYS_SHUT_" + word}, [], 1, ["STAYS_SHUT_" + word]))
                self.assertEqual((c.mails[0]["word"], c.mails[0]["member"]), (word, "seo" if "seo" in change else "legal"))

    def test_no_restart_but_one_that_shut_itself(self):
        for change in ({"phase": "UNKNOWN", "in_doubt": True, "fenced": True}, {"phase": "CLOSED"}, {"phase": "OPEN", "fenced": True, "in_doubt": True}):
            c = self.make(seo={"boot": part2.BOOT, "phase": "OPEN", "child_pid": 7}, legal=change)
            w = self.watch(c)
            (self.d / "self-open.json").unlink(missing_ok=True)
            self.assertEqual((w.look()[:11], self.begun, len(c.mails)), ("STAYS_SHUT_", [], 1), change)

    def test_a_fourth_time_within_an_hour(self):
        c = self.make()
        w = self.watch(c)
        for _ in range(3):
            self.assertEqual(self.looks(w), ["SETTLES", "REOPENS"])
            w.seen = None
            self.t += 60
        w = self.watch_again(c, w)  # a restart of the coordinator forgets nothing
        self.assertEqual((self.looks(w), len(self.begun), c.front.opened, len(c.mails)), (["SETTLES", "STAYS_SHUT_TOO_OFTEN"], 3, False, 1))
        self.t += 100 * 3600  # time heals nothing
        w = self.watch_again(c, w)
        self.assertEqual(self.looks(w), ["SETTLES", "STAYS_SHUT_TOO_OFTEN"])
        (self.d / "idle-rearm.json").write_text('{"phase":"DONE","by":"PERSON","number":4}')
        w.seen = None
        self.assertEqual(self.looks(w), ["SETTLES", "REOPENS"])

    def test_twice_an_hour_is_not_too_often(self):
        c = self.make()
        w = self.watch(c)
        for _ in range(5):
            self.assertEqual(self.looks(w), ["SETTLES", "REOPENS"])
            w.seen = None
            self.t += 1801

    def watch_again(self, c, w):
        return SelfOpen(c, now=lambda: self.t)

    def test_a_clock_that_went_back_gives_no_fourth(self):
        c = self.make()
        w = self.watch(c)
        for _ in range(3):
            self.looks(w)
            w.seen = None
        self.t -= 500_000
        self.assertEqual(self.looks(w)[-1], "STAYS_SHUT_TOO_OFTEN")

    def test_while_something_is_under_way_or_failed_it_does_nothing(self):
        for change in ({"schedule": {"due": 1}}, {"phase": "FAILED"}, {"phase": "SEALING"}, {"trigger_failure": {}}, {"repair_rpc": {}}, {"seals": {"seo": 1}}, {"barrier": {}}):
            c = self.make(doc=part2.WhoMayBeTaken().run_doc(**change))
            w = self.watch(c)
            (self.d / "self-open.json").unlink(missing_ok=True)
            c.take_back = lambda c=c: (_ for _ in ()).throw(Refused("control outcome unavailable"))
            self.assertEqual((set(self.looks(w)), self.begun, len(c.mails)), ({"STAYS_SHUT_RUN_NOT_IDLE"}, [], 1), change)  # seo is shut, and that is told
            c.states["seo"].update(boot=part2.BOOT, phase="OPEN", child_pid=7)
            said = set(self.looks(w))
            if change == {"repair_rpc": {}}:
                self.assertEqual(said, {"FINE"})  # it hinders no backup
            else:
                self.assertEqual({x[:20] for x in said}, {"NO_BACKUP_CAN_BEGIN_"}, change)  # open all the same, and not fine
            self.assertEqual(self.begun, [])
        c = self.make()
        w = self.watch(c)
        for change in ({"normal_active": True}, {"repair_worker": NS(is_alive=lambda: True)}, {"scheduled_worker": NS(is_alive=lambda: True)}):
            with patch.multiple(c, create=True, **change):
                self.assertEqual((w.look(), self.begun), ("BUSY", []))

    def test_a_reopening_that_broke_is_for_a_person(self):
        c = self.make()
        (self.d / "idle-rearm.json").write_text('{"phase":"UNKNOWN"}')
        w = self.watch(c)
        self.assertEqual((self.looks(w)[-1], self.begun, len(c.mails)), ("STAYS_SHUT_REARM_NOT_DONE", [], 1))

    def test_an_owner_that_does_not_answer_is_waited_for_then_told(self):
        c = self.make()
        w = self.watch(c)
        real = c.clients["seo"]
        c.clients["seo"] = NS(call=lambda *a: (_ for _ in ()).throw(Refused("control outcome unavailable")))
        self.assertEqual((w.look(), c.mails), ("WAITS_FOR_AN_OWNER", []))
        self.t += 901
        self.assertEqual((w.look(), len(c.mails)), ("STAYS_SHUT_OWNER_DOES_NOT_ANSWER", 1))
        c.clients["seo"] = real
        self.assertEqual(self.looks(w), ["SETTLES", "REOPENS"])

    def test_the_observer_first(self):
        c = self.make()
        c.observer = NS(call=lambda *a: {"monitoring": {"state": "ARMED", "expected_due": 1}, "current": {"phase": "DISPATCHED"}})
        w = self.watch(c)
        self.assertEqual((self.looks(w)[-1], self.begun, (self.d / "self-open.json").exists()), ("STAYS_SHUT_OBSERVER_NEXT_DUE_NOT_ESTABLISHED", [], False))  # no attempt was counted
        self.assertEqual(w.record()["opened"], [])

    def test_a_damaged_record(self):
        c = self.make()
        (self.d / "self-open.json").write_text("{}")
        w = self.watch(c)
        self.assertEqual((self.looks(w)[-1], self.begun, len(c.mails), w.record()["shut"]), ("STAYS_SHUT_TOO_OFTEN", [], 1, 0))  # how often it opened is not known
        (self.d / "idle-rearm.json").write_text('{"phase":"DONE","by":"PERSON","number":1}')
        self.assertEqual((w.look(), self.begun), ("REOPENS", ["ITSELF"]))
        (self.d / "idle-rearm.json").unlink()
        (self.d / "self-open.json").unlink()

    def test_what_ends_it_is_said_with_the_service(self):
        c = self.make(legal={"in_doubt": True})
        self.watch(c).look()
        self.assertEqual((c.mails[0]["member"], c.mails[0]["command"]), ("legal", "deploy legal again, then repair reopen"))
        c = self.make(doc=part2.WhoMayBeTaken().run_doc(phase="FAILED", seals={"seo": 1}))
        self.watch(c).look()
        self.assertEqual((c.mails[0]["member"], c.mails[0]["command"]), ("seo", "repair end-backup " + part2.RUN + ", then repair reopen"))

    def test_a_report_that_was_not_taken_is_said_again(self):
        c = self.make(legal={"in_doubt": True})
        w = self.watch(c)
        real, n = c.observer.call, []

        def lame(path, body):
            n.append(body["action"])
            if len(n) in (1, 3):
                raise Refused("control outcome unavailable")
            return {"heard": False} if len(n) == 4 else real(path, body)
        c.observer = w.standing.observer = NS(call=lame)
        self.looks(w, 6)
        self.assertEqual((n, len(c.mails)), (["state-begin", "state-begin", "state", "state", "state-begin", "state"], 1))
        self.t += 61
        w.look()
        self.assertEqual(n[-1:], ["state"])  # once a minute, though nothing has changed

    def test_openings_by_itself_are_counted_by_day(self):
        c = self.make(seo={"boot": part2.BOOT, "phase": "OPEN", "child_pid": 7})
        w = self.watch(c)
        for number, by in ((1, "ITSELF"), (2, "ITSELF"), (2, "ITSELF"), (3, "PERSON"), (4, "ITSELF")):
            (self.d / "idle-rearm.json").write_text('{"phase":"DONE","by":"%s","number":%d}' % (by, number))
            SelfOpen(c, now=lambda: self.t).look()
        self.assertEqual(w.record()["days"], [[self.t // 86400, 3]])


if __name__ == "__main__":
    unittest.main()
