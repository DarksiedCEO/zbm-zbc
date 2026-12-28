"""After a recovery (ADR 0062): Finance's door and its hold, what an open service may be asked, the new comparison, Andre's yes, and the daily reminder."""
import http.client
import http.server
import json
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
            self.assertEqual((post("/fin/v1/invoices")[0], seen, front.active), (200, ["/fin/v1/stripe/events", "/fin/v1/invoices"], 0))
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
        self.said, self.missing, self.disagree, self.asked, self.readings = [], [], [], [], []
        (root / "recovery-selection.json").write_bytes(canonical({"scope": {"account": "acct_x", "mode": "TEST", "accepted": "none"}}))
        (root / "recovery-service-result.json").write_bytes(b"{}")
        self.c = NS(root=root, stripe_key="k", front=NS(opened=True), control_lock=threading.RLock(), doc={"boots": {"finance": "b"}}, clients={"finance": NS(call=lambda p, b: self.said.append(b) or {"held": False})})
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
        return {"account": "acct_x", "mode": "TEST", "books_until": until, "missing": self.missing, "disagree": self.disagree, "long": "x\"" * 22000}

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
        with self.assertRaisesRegex(Refused, "not held here"):
            self.check()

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
