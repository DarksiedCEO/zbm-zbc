"""After a recovery (ADR 0062): Finance's door and its hold, what an open service may be asked, the new comparison, Andre's yes, and the daily reminder."""
import contextlib
import errno
import http.client
import http.server
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import admin_entrypoint
import after_recovery
import money_hold
import recovery_books
import recovery_controller
import schedule_state
from cold_front import Front
from owner_wire import Refused, canonical
from recovery_operator import ask
from recovery_owner import install

SHA, OTHER = "a" * 64, "b" * 64


class Door(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_every_route_of_finance(self):
        """Read in its own code: a new route waits for Andre until somebody has thought about it, and a name in the list that it does not have is a mistake."""
        api = (_runtime_path.REPOSITORY / "services/finance-py/src/api.py").read_text()
        routes = {re.sub(r"\{[a-z_]+\}", "x", p) for p in re.findall(r'@app\.(?:post|put|delete|patch)\("([^"]+)"', api)}
        money_hold.begin(self.root, SHA)
        refuses = money_hold.refuses(self.root)
        self.assertEqual({p.removeprefix("/fin/v1/") for p in routes if not refuses("POST", p)}, {
            "stripe/events", "bank/events", "rails/x/events", "receipts/x/return", "breaks/x/resolution", "reconciliations/run", "reconcile", "journal/x/corrections", "ops/observations/run"})
        self.assertGreater(len(routes), 40)
        self.assertEqual((refuses("POST", "/fin/v1/jobs/stripe-sessions/run"), refuses("POST", "/fin/v1/jobs/rail-sync/run"), refuses("POST", "/fin/v1/payout-runs")), (False, True, True))
        self.assertEqual([refuses("POST", "/fin/v1/" + p) for p in ("stripe/events/x", "stripe/events?x=1", "rails/a/b/events")], [True] * 3)
        self.assertFalse(refuses("GET", "/fin/v1/invoices/x"))

    def test_it_begins_and_ends_and_the_same_again_is_the_same(self):
        refuses = money_hold.refuses(self.root)
        self.assertFalse(refuses("POST", "/fin/v1/invoices"))
        for _ in range(2):
            money_hold.begin(self.root, SHA)
            self.assertTrue(refuses("POST", "/fin/v1/invoices"))
        self.assertEqual([money_hold.end(self.root, SHA) for _ in range(2)], [True, True])
        self.assertEqual((refuses("POST", "/fin/v1/invoices"), money_hold.end(self.root, OTHER)), (False, False))

    def test_an_unreadable_hold_holds(self):
        (self.root / money_hold.NAME).symlink_to(self.root / "nowhere")
        self.assertTrue(money_hold.refuses(self.root)("POST", "/fin/v1/invoices"))

    def test_a_disk_that_gives_an_error_holds(self):
        """R41-BLA-2: only a clear no is a no."""
        for error in (errno.EIO, errno.EACCES, errno.ESTALE, errno.ELOOP):
            with patch.object(os, "lstat", side_effect=OSError(error, "x")):
                self.assertTrue(money_hold.refuses(self.root)("POST", "/fin/v1/invoices"))
                self.assertTrue(money_hold.waits(self.root))
                with self.assertRaises(OSError):
                    money_hold.held(self.root)
        self.assertFalse(money_hold.waits(self.root))
        self.assertTrue(money_hold.refuses(self.root / "not_mounted")("POST", "/fin/v1/invoices"))  # nobody can say what was on it

    def test_no_program_asks_in_the_way_that_takes_an_error_for_a_no(self):
        """os.path.exists, lexists, isfile and isdir say no to every error. Path.exists raises on the Python of the images; on one that does not, this is red."""
        for p in _runtime_path.RUNTIME.parent.rglob("*.py"):
            self.assertIsNone(re.search(r"os[.]path[.](l?exists|isfile|isdir|islink)[(]", p.read_text()), p.name)
        with patch.object(os, "stat", side_effect=OSError(errno.EIO, "x")):
            for ask_it in (Path.exists, Path.is_file, Path.is_dir):
                with self.assertRaises(OSError):
                    ask_it(self.root)

    def test_the_real_front_asks_before_it_passes_anything_on(self):
        seen = []

        class Finance(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                seen.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
        native = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Finance)
        threading.Thread(target=native.serve_forever, daemon=True).start()
        front = Front({"finance": native.server_port})
        front.refuses = money_hold.refuses(self.root)
        front.open()

        def post(path):
            conn = http.client.HTTPConnection("127.0.0.1", front.ports["finance"], timeout=5)
            conn.request("POST", path, b"{}")
            r = conn.getresponse()
            return r.status, r.read()
        try:
            money_hold.begin(self.root, SHA)
            self.assertEqual((post("/fin/v1/invoices"), post("/fin/v1/stripe/events")), ((503, money_hold.SENTENCE), (200, b"{}")))
            money_hold.end(self.root, SHA)
            self.assertEqual((post("/fin/v1/invoices")[0], seen), (200, ["/fin/v1/stripe/events", "/fin/v1/invoices"]))
            front.close()  # it counts a request until its answer is out, and ends when none is left: the caller may have his answer a moment before
            self.assertEqual(front.active, 0)
        finally:
            front.stop()
            native.shutdown()
            native.server_close()


class OpenOwner(unittest.TestCase):
    def owner(self, member="finance", phase="OPEN", live="0"):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        o = NS(member=member, boot="b", phase=phase, front=NS(opened=phase == "OPEN", refuses=None), child=NS(poll=lambda: None), source=root, root=root, env={"FIN_STRIPE_LIVE": live}, dispatch=lambda p, b: {"old": True})
        install(o)
        return o

    def read(self, o, key, sample):
        return recovery_controller.observation(NS(clients={o.member: NS(call=lambda p, b: o.dispatch(p, b))}, doc={"boots": {o.member: "b"}}), o.member, key, sample)

    def test_the_log_may_be_read_while_open_up_to_its_last_whole_line_and_again(self):
        o = self.owner()
        log = o.source / "fin_log.jsonl"
        log.write_bytes(b'{"a":1}\n{"b":')
        self.assertEqual(self.read(o, "finance-log", 5), b'{"a":1}\n')
        log.write_bytes(b'{"a":1}\n{"b":2}\n')
        self.assertEqual((self.read(o, "finance-log", 5), self.read(o, "finance-log", 6)), (b'{"a":1}\n', b'{"a":1}\n{"b":2}\n'))
        with self.assertRaisesRegex(Refused, "absent"):  # only the newest is kept
            o.dispatch("/status", {"member": "finance", "boot": "b", "action": "recovery-read", "key": "finance-log", "sample": 5, "offset": 0})

    def test_a_closed_log_is_read_as_it_is(self):
        o = self.owner(phase="VERIFIED_CLOSED")
        (o.source / "fin_log.jsonl").write_bytes(b'{"a":1}\n{"b":')
        self.assertEqual(self.read(o, "finance-log", 0), b'{"a":1}\n{"b":')

    def test_nothing_else(self):
        with self.assertRaisesRegex(Refused, "closed"):
            self.read(self.owner("legal"), "acceptance:x", 0)
        for key in ("journal", "invoice", "/fin/v1/invoices", "acceptance:../x", "acceptance:x"):
            with self.assertRaises(Refused):
                self.read(self.owner(phase="VERIFIED_CLOSED"), key, 0)

    def test_the_closed_reads_of_legal_and_seo(self):
        said = {"/legal/v1/acceptances/acc-1": {"acceptance_id": "acc-1"}, "/seo/v1/tenants": [{"tenant_id": "t1"}, {"tenant_id": "t2"}], "/seo/v1/tenants/t1/audits": [{"audit_id": "a1", "status": "completed", "report_sha256": SHA}], "/seo/v1/tenants/t2/audits": [],
                "/seo/v1/tenants/t1/audits/a1/client-reports": [{"audit_report_sha256": SHA}, {"audit_report_sha256": SHA}]}

        def says(o, path):
            if path not in said:
                raise Refused("the application does not know it")
            return json.dumps(said[path]).encode()
        with patch("recovery_owner.ask", says):
            legal = self.owner("legal", "VERIFIED_CLOSED")
            self.assertEqual((self.read(legal, "acceptance:acc-1", 0), self.read(legal, "acceptance:acc-2", 0)), ({"acceptance_id": "acc-1"}, None))
            self.assertEqual(self.read(self.owner("seo", "VERIFIED_CLOSED"), "audits", 0), [{"audit_id": "a1", "tenant_id": "t1", "status": "completed", "report_sha256": SHA, "reports_of": [SHA]}])

    def test_the_hold_is_begun_closed_and_ended_open(self):
        def money(o, action, **more):
            return o.dispatch("/submit", {"member": "finance", "boot": "b", "action": action, "report_sha256": SHA, **more})
        o = self.owner(phase="VERIFIED_CLOSED")
        self.assertEqual(money(o, "money-hold"), {"held": True})
        self.assertTrue(o.front.refuses("POST", "/fin/v1/invoices"))
        with self.assertRaisesRegex(Refused, "no money hold"):
            money(o, "money-yes")  # not open yet
        o.phase, o.front.opened = "OPEN", True
        with self.assertRaises(Refused):
            money(o, "money-hold")
        for wrong in ({"report_sha256": "x"}, {"boot": "c"}, {"more": 1}):
            with self.assertRaises(Refused):
                money(o, "money-yes", **wrong)
        self.assertEqual([money(o, "money-yes") for _ in range(2)], [{"held": False}] * 2)
        with self.assertRaisesRegex(Refused, "no money hold"):
            money(o, "money-yes", report_sha256=OTHER)
        for member in ("legal", "seo"):
            self.assertIsNone(self.owner(member).front.refuses)

    def test_finance_in_the_other_mode_refuses(self):
        for live, mode, good in (("0", "TEST", True), ("1", "LIVE", True), ("0", "LIVE", False), ("1", "TEST", False)):
            o = self.owner(phase="VERIFIED_CLOSED", live=live)
            body = {"member": "finance", "boot": "b", "action": "recovery-mode", "mode": mode}
            if good:
                self.assertEqual(o.dispatch("/submit", body), {"mode": mode})
            else:
                with self.assertRaisesRegex(Refused, "not that of Finance"):
                    o.dispatch("/submit", body)


class Yes(unittest.TestCase):
    """The coordinator that stands after a recovery, with its files."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ways = []
        self.said, self.missing, self.disagree, self.asked, self.readings = [], [], [], [], []
        (root / "recovery-selection.json").write_bytes(canonical({"scope": {"account": "acct_x", "mode": "TEST", "accepted": "none"}}))
        (root / "recovery-service-result.json").write_bytes(b"{}")
        self.holds = False  # what Finance says
        self.c = NS(root=root, stripe_key="k", front=NS(opened=True), control_lock=threading.RLock(), doc={"boots": {"finance": "b"}}, clients={"finance": NS(call=lambda p, b: {"new_money_held": self.holds} if p == "/status" else self.said.append(b) or {"held": False})})
        self.me = NS(call=lambda p, b: json.loads(canonical(after_recovery.control(self.c, p, b))))
        recovery_controller.keep_report(root, {**self.report(), "business": {"to_look_at": [1]}})

        def judged(co, port, scope, sample, clock, accepted, until):
            self.asked.append((accepted, until))
            self.readings.append(sample)
            if self.missing is None:
                raise recovery_books.Refused("the lists of Stripe do not add up to its balance")
            return None, self.report(until)
        self.enterContext(patch.object(recovery_controller, "judged", judged))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *_: None))

    def report(self, until="day 1"):
        return {"account": "acct_x", "mode": "TEST", "books_until": until, "missing": self.missing, "disagree": self.disagree, "on_its_way": self.ways, "long": "x\"" * 22000}

    def check(self):
        return ask(self.me, ["check"], sleep=lambda _: time.sleep(.001))

    def test_a_check_then_a_yes_to_it(self):
        first = ask(self.me, ["report"])
        self.assertEqual((first["held"], first["check"], first["next"]), (True, None, "recovery check, then recovery yes " + first["yes_to"]))
        self.assertEqual([(n["word"], n["what"], n["used"], n["limit"]) for n in after_recovery.notices(self.c)], [("NEW_MONEY_IS_HELD", first["yes_to"], 0, 0)])
        with self.assertRaisesRegex(Refused, "latest recovery check"):
            ask(self.me, ["yes", first["yes_to"]])  # not without a check
        got = self.check()
        self.assertEqual((got["check"]["state"], got["yes_to"], len(got["report"]["long"]), got["report"]["business"], self.asked), ("COMPARED", first["yes_to"], 44000, {"to_look_at": [1]}, [("show", "day 1")]))
        with self.assertRaisesRegex(Refused, "latest recovery check"):
            ask(self.me, ["yes", OTHER])
        self.assertEqual([ask(self.me, ["yes", got["yes_to"]]) for _ in range(2)], [{"held": False}] * 2)  # its answer may be lost
        self.assertEqual(self.said, [{"member": "finance", "boot": "b", "action": "money-yes", "report_sha256": got["yes_to"]}])
        self.assertEqual((after_recovery.notices(self.c), ask(self.me, ["report"])["held"]), ([], False))
        self.assertEqual(self.check()["next"], "new money is not held. nothing is to be done")
        with self.assertRaisesRegex(Refused, "not held here"):
            ask(self.me, ["yes", OTHER])

    def test_finance_is_asked_each_time(self):
        """R41-REV-3: a volume of Finance from before the yes is put back, and it holds again."""
        yes = self.check()["yes_to"]
        ask(self.me, ["yes", yes])
        self.holds = True
        self.c.check = None
        self.assertEqual([(n["word"], n["what"]) for n in after_recovery.notices(self.c, {"finance": {"new_money_held": True}})], [("NEW_MONEY_IS_HELD", yes)])
        self.assertTrue(ask(self.me, ["report"])["held"])
        with self.assertRaisesRegex(Refused, "latest recovery check"):
            ask(self.me, ["yes", yes])
        self.check()
        self.assertEqual((ask(self.me, ["yes", yes]), len(self.said)), ({"held": False}, 2))

    def test_no_yes_while_a_comparison_is_under_way(self):
        """R41-SPL-2: the yes names the check that is the latest when Finance hears it."""
        yes = self.check()["yes_to"]
        go, real = threading.Event(), recovery_controller.judged
        with patch.object(recovery_controller, "judged", lambda *a: go.wait(20) and real(*a)):
            after_recovery.control(self.c, "/submit", {"kind": "recovery_check"})
            with self.assertRaisesRegex(Refused, "under way"):
                ask(self.me, ["yes", yes])
            self.missing = [{"id": "x", "cents": 1}]
            go.set()
            self.c.check_worker.join()
        with self.assertRaises(Refused):
            ask(self.me, ["yes", yes])
        self.missing = []
        yes, begun = self.check()["yes_to"], []

        def slow(p, b):
            """While Finance has the order nobody begins a comparison."""
            t = threading.Thread(target=lambda: begun.append(after_recovery.control(self.c, "/submit", {"kind": "recovery_check"})), daemon=True)
            t.start()
            time.sleep(.2)
            self.assertEqual((begun, t.is_alive()), ([], True))
            return {"held": False}
        self.c.clients["finance"].call = lambda p, b: slow(p, b) if p == "/submit" else {"new_money_held": False}
        self.assertEqual(ask(self.me, ["yes", yes]), {"held": False})

    def test_the_books_hold_more_than_stripe(self):
        """R41-CF-1: every text comes from what the comparison says."""
        self.disagree = [{"cents": 0, "booked_cents": 5}]
        got = self.check()
        self.assertIn("THE BOOKS AND STRIPE DISAGREE", got["next"])
        self.assertNotIn("yes", got["next"])
        self.assertEqual([(n["word"], n["what"], n["used"]) for n in after_recovery.notices(self.c)], [("NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE", None, 1)])
        self.missing = [{"id": "x", "cents": 1}]
        self.assertIn("DISAGREE", self.check()["next"])
        self.missing = []
        (self.c.root / "recovery-selection.json").write_bytes(canonical({"scope": {"account": "acct_x", "mode": "TEST", "accepted": recovery_books.digest(self.disagree)}}))
        self.assertEqual((self.check()["next"], after_recovery.notices(self.c)[0]["word"]), ("recovery check, then recovery yes " + got["yes_to"], "NEW_MONEY_IS_HELD"))

    def test_a_comparison_that_was_refused(self):
        """R41-CF-6: it does not end as a good one, and what is printed says that it is older."""
        out = io.StringIO()

        def command(*words):
            with patch("owner_wire.Client", lambda *_: self.me), contextlib.redirect_stdout(out), patch("recovery_operator.time.sleep"):
                return admin_entrypoint.main({"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64}, ["recovery", *words])
        self.assertEqual(command("check"), 0)
        self.missing = None
        self.assertEqual(command("check"), 3)
        said = json.loads(out.getvalue()[out.getvalue().rindex("\n{"):])
        self.assertTrue(said["next"].startswith("the last comparison was refused: the lists of Stripe do not add up"), said["next"])
        self.assertEqual(command("report"), 0)

    def test_the_days_after_the_yes(self):
        """R41-NEM-3: once a day, twice before it is told, until no event can come any more."""
        now = int(time.time())
        ask(self.me, ["yes", self.check()["yes_to"]])

        def look(at):
            before = len(self.readings)
            after_recovery.watch(self.c, at)
            self.c.check_worker.join()
            return len(self.readings) - before, [(n["word"], n["used"]) for n in after_recovery.notices(self.c, {}, at)]
        day = after_recovery.DAY
        self.assertEqual(look(now + day - 60), (0, []))
        self.assertEqual(look(now + day + 60), (1, []))
        self.assertEqual(look(now + day + 120), (0, []))
        self.missing = [{"id": "late", "cents": 1}]
        two = now + 2 * day + 120
        self.assertEqual((look(two), look(two + 60)), ((1, []), (0, [])))
        self.missing = [{"id": "another", "cents": 1}]  # that one had just happened, and is there now
        self.assertEqual(look(two + 901), (1, []))
        self.disagree = [{"cents": 5}]
        three = two + 901 + day
        self.assertEqual((look(three), look(three + 901)), ((1, []), (1, [("BOOKS_AND_STRIPE_DIFFER", 2)])))
        self.assertEqual(look(three + 5000), (0, [("BOOKS_AND_STRIPE_DIFFER", 2)]))  # told every day
        self.missing, self.disagree = [], []
        self.check()  # a person has put it right
        self.assertEqual(look(three + 5060)[1], [])
        # it cannot compare: tried again after an hour
        self.missing, four = None, three + 2 * day
        self.assertEqual((look(four)[0], look(four + 60)[0], look(four + 3700)[0]), (1, 0, 1))
        self.missing = []
        self.c.front.opened = False
        self.assertEqual(look(four + 8000)[0], 0)
        self.c.front.opened = True
        self.c.stripe_key = None
        self.assertEqual(look(now + 30 * day), (0, [("NOBODY_COMPARES_BOOKS_AND_STRIPE", 2)]))
        self.c.stripe_key = "k"
        self.ways = [{"id": "po"}]
        self.assertEqual(look(now + 30 * day)[0], 1)
        self.assertEqual(look(now + 32 * day), (1, []))  # something is still on its way
        self.ways = []
        self.assertEqual(look(now + 34 * day), (1, [("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", 0)]))
        self.assertEqual(look(now + 36 * day), (0, [("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", 0)]))
        self.c.stripe_key = None
        self.assertEqual(look(now + 37 * day), (0, []))
        self.assertEqual(len(self.said), 1)  # Finance was asked for nothing

    def test_the_mails_after_the_yes(self):
        for word, wants in (("NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE", "3 lines. No yes is possible"), ("BOOKS_AND_STRIPE_DIFFER", "differ in 3 things"), ("NOBODY_COMPARES_BOOKS_AND_STRIPE", "for 3 more days"), ("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", "take BACKUP_RECOVERY_STRIPE_KEY away")):
            told, n = [], {"word": word, "member": "finance", "what": None, "used": 3, "limit": 0}
            schedule_state.notices([n])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**n, "since": 1})
            self.assertIn(wants, " ".join(told))

    def test_no_yes_without_a_good_and_fresh_check(self):
        line = {"cents": 1}
        for missing, disagree, why in (([line], [], "still missing"), ([], [line], "disagree in another way")):
            self.missing, self.disagree = missing, disagree
            got = self.check()
            with self.assertRaisesRegex(Refused, why):
                ask(self.me, ["yes", got["yes_to"]])
        self.missing, self.disagree = None, []
        after_recovery.control(self.c, "/submit", {"kind": "recovery_check"})
        self.c.check_worker.join()
        self.assertEqual(self.c.check, {"state": "REFUSED", "why": "the lists of Stripe do not add up to its balance"})
        self.missing = []
        got = self.check()
        self.c.check["at"] -= after_recovery.YES_WITHIN + 1
        with self.assertRaisesRegex(Refused, "latest recovery check"):
            ask(self.me, ["yes", got["yes_to"]])
        self.assertEqual((self.said, len(after_recovery.notices(self.c))), ([], 1))

    def test_every_comparison_reads_anew(self):
        """An owner gives the same reading again for the same number: two checks in one second are two readings."""
        for _ in range(3):
            self.check()
        self.assertEqual(len(set(self.readings)), 3)
        self.assertEqual(self.readings, sorted(self.readings))

    def test_a_disagreement_that_andre_opened_on_does_not_stop_his_yes(self):
        self.disagree = [{"cents": 1}]
        (self.c.root / "recovery-selection.json").write_bytes(canonical({"scope": {"account": "acct_x", "mode": "TEST", "accepted": recovery_books.digest(self.disagree)}}))
        self.assertEqual(ask(self.me, ["yes", self.check()["yes_to"]]), {"held": False})

    def test_only_the_role_recover_has_the_key(self):
        self.c.stripe_key = None
        with self.assertRaisesRegex(Refused, "only the role recover"):
            self.check()
        self.assertEqual(after_recovery.notices(self.c)[0]["limit"], 1)

    def test_an_ordinary_coordinator_holds_nothing(self):
        (self.c.root / "recovery-report.json").unlink()
        self.assertEqual(after_recovery.notices(self.c), [])
        with self.assertRaisesRegex(Refused, "no report"):
            ask(self.me, ["report"])

    def test_what_the_mail_says(self):
        for missing, limit, wants in ((0, 0, "recovery check, and if it says the same: recovery yes " + SHA), (2, 0, "2 movements"), (0, 1, "start command of this service to recover")):
            told, n = [], {"word": "NEW_MONEY_IS_HELD", "member": "finance", "what": SHA, "used": missing, "limit": limit}
            schedule_state.notices([n])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(schedule_state.whole([*lines])), "x", {**n, "since": 1})
            self.assertIn(wants, "\n".join(told))
            self.assertEqual(schedule_state.LAUNCHER + "recovery yes " + SHA in told, not missing and not limit)

    def test_the_commands(self):
        env = {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64}
        for words in (["report"], ["check"], ["yes", SHA]):
            self.assertEqual(admin_entrypoint.configuration(env, ["recovery", *words]), {"role": "recovery", "token": "c" * 64, "words": words})
        for words in ([], ["yes"], ["yes", "x"], ["resume"], ["report", "x"]):
            with self.assertRaises(admin_entrypoint.Refused):
                admin_entrypoint.configuration(env, ["recovery", *words])


if __name__ == "__main__":
    unittest.main()
