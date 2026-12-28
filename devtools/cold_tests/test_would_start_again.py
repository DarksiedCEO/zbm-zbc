"""R40-BLA-1. The Ledger goes away in the middle of ONE write of Finance, Legal or Compliance, or SEO is killed in one: the application works on, but it would never start again, and a nightly backup, a release and a
reopening all start it again. It is asked while all are open, nobody is shut for it, a person hears which list is to be approved, and one deployment with its name heals it. With the real applications."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import condition
import log_reconcile
import owner_wire
import real_business
import repair_cli
import schedule_state
import self_open
import test_real_applications as real
from owner_wire import Refused
from supervisor_log import word

setUpModule = real.setUpModule
VARIABLE = {m: v for m, (_, v) in log_reconcile.ROUTE.items()}


class Writes:
    """One ordinary write of each: what comes before it is done here, and the write itself is given back. It says what the caller hears."""

    def __init__(self, r):
        self.r, self.n = r, 0

    def legal(self):
        """The founder approves the order form of a next client."""
        r, t = self.r, self.r.tokens["legal"]
        self.n += 1
        head = {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "Content-Type": "application/json"}

        def post(path, **body):
            status, raw = r.route("legal", "POST", "/legal/v1/documents/sow_seo_audit/versions" + path, head, json.dumps({"request_id": "next-%d%s" % (self.n, path[-8:].strip("/")), **body}))
            return status, json.loads(raw)
        v = post("", entity="zbm", party_ref="client:acme-%d" % (self.n + 10), variables={"client_legal_name": "Beta LLC", "fee_usd": "1200.00"})[1]
        return lambda: post("/%s/founder-approval" % v["version"], version_sha256=v["sha256"], rationale="Founder approval (ADR 0022): the documents of ZBM as approved by me as founder.", founder_confirms=True)[0]

    def compliance(self):
        """A client does business from another country than it said."""
        self.n += 1
        country = ("CA", "MX", "BR", "FR", "DE", "IT", "ES", "PT", "NL", "BE", "SE", "NO")[self.n - 1]

        def write():
            try:
                self.r.ask("compliance", "refuses", self.r.clients[0].client, country)
                return 200
            except real_business.No:
                return 503
        return write

    def finance(self):
        """A part of the money is given back."""
        self.n += 1
        events = self.r.ask("stripe", "refunds", self.r.clients[0].payment, 1000 * self.n)
        return lambda: max(self.r.deliver(e) or 0 for e in events)


def away(r, write, after):
    r.ask("ledger", "goes_away", after)
    try:
        return write()
    finally:
        r.ask("ledger", "goes_away", None)


class TheQuestion(unittest.TestCase):
    """At each write of the Ledger that one ordinary step makes: what is said while it works is what happens at the next start."""

    def supervisor(self, r, member):
        t = r.tokens[member]
        head = {"Authorization": "Bearer " + t["service"]}

        def req(path, headers, seconds):
            status, raw = r.route(member, "GET", path, headers)
            return status, json.loads(raw)
        return NS(member=member, boot="b", headers=lambda: dict(head), env={{"finance": "FIN", "legal": "LEGAL", "compliance": "COMPLIANCE"}[member] + "_ANDRE_APPROVAL_TOKEN": t["andre"]}, req=req, would_void=None)

    def test_it_says_what_happens(self):
        met = {}
        with patch.object(log_reconcile, "say", lambda *a, **k: None):
            for member in log_reconcile.ROUTE:
                for after in range(12):
                    with self.subTest(member, after=after), tempfile.TemporaryDirectory() as base:
                        r = real_business.Business(base)
                        self.addCleanup(r.end)
                        r.everybody()
                        r.begin()
                        r.pays()
                        o = self.supervisor(r, member)
                        self.assertIsNone(log_reconcile.starts_again(o, 9))
                        r.ask("ledger", "goes_away", 0)
                        self.assertEqual(log_reconcile.starts_again(o, 9)[0], log_reconcile.SILENT)  # an outage is no word about the store
                        r.ask("ledger", "goes_away", None)
                        heard = away(r, getattr(Writes(r), member)(), after)
                        says = log_reconcile.starts_again(o, 9)
                        r.end(member, clean=True)
                        try:
                            r.start(member)
                            starts = True
                        except real_business.No as exc:
                            self.assertIn("refusing to start", str(exc))
                            starts = False
                        self.assertEqual(says is None, starts, (says, heard))
                        if says is not None:
                            self.assertEqual((says[0], len(says[1]), says[2] > 0), (log_reconcile.AGAIN, 16, True))
                            met[member] = met.get(member, 0) + 1
                        r.end()
                        if heard == 200 and member != "compliance":  # this one goes on without a word to its caller
                            break
        self.assertEqual({m for m, n in met.items() if n}, set(log_reconcile.ROUTE), met)


class OnlyThisList(unittest.TestCase):
    """Andre's word of 2026-12-28: his token declares void only the list whose name he has set, if it is the list just shown."""

    def settles(self, r, member, name, sent):
        t, said = r.tokens[member], []

        def launch(initial, **more):
            r.end(member, clean=True)
            r.start(member, **more)

        def send(path, head, body):
            sent.append((path, head["X-Andre-Approval-Token"] == t["andre"], body["void_event_ids"]))
            status, raw = r.route(member, "POST", path, {**head, "Content-Type": "application/json"}, json.dumps(body))
            return status, json.loads(raw)
        o = TheQuestion.supervisor(self, r, member)
        o.launch, o.stop_for_good, o.reconcile = launch, lambda: None, name
        with patch.object(log_reconcile, "say", lambda who, **facts: said.append((facts["reason"], facts["approve"]))):
            try:
                log_reconcile.settle(o, send)
            except Refused as exc:
                return str(exc), said
        return None, said

    def test_the_token_voids_only_the_list_that_was_named(self):
        for member in log_reconcile.ROUTE:
            with self.subTest(member), tempfile.TemporaryDirectory() as base:
                r = real_business.Business(base)
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                r.pays()
                writes, o, names = Writes(r), TheQuestion.supervisor(self, r, member), []
                with patch.object(log_reconcile, "say", lambda *a, **k: None):
                    for _ in range(12):  # twice something is left behind: the list that was named first is no longer the list
                        for after in (1, 2, 3):
                            away(r, getattr(writes, member)(), after)
                            again = log_reconcile.starts_again(o, 9)
                            if again and again[1] not in names:
                                names.append(again[1])
                                break
                        if len(names) > 1:
                            break
                old, now = names[0], names[-1]
                self.assertNotEqual(old, now)
                sent = []
                for name in ("1", old, now[:-1], now.upper() + "x", "0" * 16):
                    self.assertEqual(self.settles(r, member, name, sent), (log_reconcile.WAITS, [("WOULD_VOID", now)]), name)
                self.assertEqual(sent, [])
                self.assertEqual(self.settles(r, member, now, sent), (None, [("HAS_VOIDED", now)]))
                self.assertEqual([(path, token) for path, token, _ in sent], [(log_reconcile.ROUTE[member][0], True)])
                self.assertEqual(self.settles(r, member, now, sent), (None, []))  # the variable was left there: nothing is sent once more
                self.assertEqual(len(sent), 1)

    def test_forty_at_once_and_a_lost_answer(self):
        """The same deed from forty sides, as after an answer that nobody heard: one line in the books of each service, and all hear the same."""
        for member in log_reconcile.ROUTE:
            with self.subTest(member), tempfile.TemporaryDirectory() as base:
                r = real_business.Business(base)
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                r.pays()
                o, writes = TheQuestion.supervisor(self, r, member), Writes(r)
                with patch.object(log_reconcile, "say", lambda *a, **k: None):
                    for after in range(12):
                        away(r, getattr(writes, member)(), after)
                        if log_reconcile.starts_again(o, 9):
                            break
                r.end(member, clean=True)
                r.start(member, **{VARIABLE[member]: "1"})
                name, this = log_reconcile.plan(o, 9)
                body = json.dumps({"request_id": "supervisor-reconcile-" + name, **this})
                before, heard = len(r.ask("ledger", "entered")), []

                def one(r=r, member=member, o=o, body=body, heard=heard):
                    while True:
                        try:
                            status, raw = r.route(member, "POST", log_reconcile.ROUTE[member][0], {**log_reconcile.headers(o), "Content-Type": "application/json"}, body)
                            break
                        except OSError:  # forty at the same door of the harness: it is asked again, as after a lost answer
                            time.sleep(.1)
                    heard.append((status, json.loads(raw).get("reconcile_event_id")))
                racers = [threading.Thread(target=one) for _ in range(40)]
                for t in racers:
                    t.start()
                for t in racers:
                    t.join()
                done = {name for status, name in heard if status == 200}
                self.assertEqual((len(heard), len(done), {status for status, _ in heard} - {200, 409}), (40, 1, set()), set(heard))  # 409: Legal does not say it a second time
                voided = [e for e in r.ask("ledger", "entered")[before:] if e.get("event_id") in done]
                self.assertEqual(len(voided), 1)
                self.assertIsNone(log_reconcile.plan(o, 9))

    def test_it_changes_between_the_look_and_the_deed(self):
        lists = [["a"], ["a", "b"]]
        said, sent = [], []

        def req(*a):
            return 200, {"fatal": [], "epoch": "e", "head_sha256": "h", "voidable": {"lines": [], "event_ids": lists[min(len(sent), 1)]}}
        o = NS(member="legal", boot="b", headers=dict, env={}, req=req, would_void=None, launch=lambda *a, **k: None, stop_for_good=lambda: self.fail("it goes on"))
        first = log_reconcile.plan(o, 1)[0]
        o.reconcile = first
        with patch.object(log_reconcile, "say", lambda who, **facts: said.append((facts["reason"], facts["names"]))), self.assertRaisesRegex(Refused, log_reconcile.WAITS):
            log_reconcile.settle(o, lambda *a: sent.append(a) or (409, {}))
        self.assertEqual((said, len(sent), o.would_void != first), ([("WOULD_VOID", ["a", "b"])], 1, True))
        # it was done before, and that answer was lost: nothing is left, and the service goes on to its ordinary start
        lists[1], ended = [], []
        sent.clear()
        o.stop_for_good = lambda: ended.append(1)
        with patch.object(log_reconcile, "say", lambda *a, **k: None):
            log_reconcile.settle(o, lambda *a: sent.append(a) or (409, {}))
        self.assertEqual((ended, len(sent)), ([1], 1))


class ANight(real.Books):
    happens = real.TheWalk.happens

    def open(self):
        """A business that is open, with its real supervisors and its first backup."""
        self.doCleanups()
        self.setUp()
        self.ordinary()
        self.backup()
        self.disaster()
        s = self.recovers()
        self.opens(s)
        self.w.noes.clear()
        return s.co, self.w.real

    def broken(self, r, member):
        """The first place at which the outage leaves something behind."""
        writes = Writes(r)
        for after in range(12):
            away(r, getattr(writes, member)(), after)
            if log_reconcile.starts_again(self.owners[member], 9) is not None:
                return
        self.fail("nothing is left behind")

    def night(self, c):
        """The due of the next night. -> the word of its refusal."""
        self.shift += 86400
        due = owner_wire.again(lambda: self.client.call("/status", {"kind": "scheduled_backup"}))["observer"]["monitoring"]["expected_due"]
        self.client.call("/submit", {"kind": "scheduled_backup", "due": due})
        self.soon(lambda: not c.scheduled_worker.is_alive(), 200)
        said = getattr(c, "refusal", None) or {}
        return said.get("word"), said.get("member")

    def test_a_night_and_one_deployment(self):
        for member in log_reconcile.ROUTE:
            with self.subTest(member):
                c, r = self.open()
                self.broken(r, member)
                boots = {m: o.boot for m, o in self.owners.items()}
                self.assertEqual(self.night(c), (word(Refused(log_reconcile.AGAIN)), member))
                self.assertEqual((self.gates(c), {m: o.boot for m, o in self.owners.items()}), ([True] * 6, boots))  # nobody was shut
                look = condition.Condition(c)
                look.measure(int(time.time()))
                notice = next(n for n in look.notices({}, int(time.time())) if n["word"] == "WOULD_NOT_START_AGAIN")
                schedule_state.notices([notice])
                told = []
                schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**notice, "since": 1})
                self.assertIn("set %s to %s in Railway and deploy %s" % (VARIABLE[member], notice["what"], member), told[-1])
                # the business goes on, and the name stays the same
                r.ask("finance", "every_day")
                self.assertEqual(log_reconcile.starts_again(self.owners[member], 9)[1], notice["what"])
                self.w.env[member] = {VARIABLE[member]: notice["what"]}
                self.restarted([member], "0")
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                opens = self_open.SelfOpen(c, now=lambda now=now: next(now))
                self.soon(lambda opens=opens: opens.look() == "FINE", 200)
                self.assertEqual((self.gates(c), self.w.noes, log_reconcile.starts_again(self.owners[member], 9)), ([True] * 6, [], None))
                self.shift += 86400
                self.a_day(c, 10)

    def test_a_reopening_shuts_nobody_for_it(self):
        c, r = self.open()
        self.broken(r, "legal")
        self.restarted(["seo"], "0")
        look = self_open.SelfOpen(c)
        self.soon(lambda: look.look() == "STAYS_SHUT_TOO_OFTEN")
        self.assertEqual([m for m, o in self.owners.items() if not o.front.opened], ["seo"])
        trouble = self.told()["trouble"]
        self.assertEqual((trouble["word"], trouble["member"]), (word(Refused(log_reconcile.AGAIN)), "legal"))
        self.assertIn("RECONCILE_MODE", trouble["command"])
        # as it says: its name, and it is deployed again; the four others and the entrance come back with it
        name = log_reconcile.starts_again(self.owners["legal"], 9)[1]
        self.w.env["legal"] = {VARIABLE["legal"]: name}
        self.restarted(["legal"], "0")
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE", 200)
        self.assertEqual((self.gates(c), self.w.noes), ([True] * 6, []))

    def test_seo_is_killed_in_the_middle_of_a_write(self):
        for anchored in (True, False):
            with self.subTest(anchored=anchored):
                c, r = self.open()
                with self.assertRaises(real_business.No):
                    r.ask("seo", "cut_off", r.clients[0].tenant, anchored)
                o = self.owners["seo"]
                self.assertTrue((o.source / "pending.line").exists())
                self.restarted(["seo"], "0", clean=False)
                repair_cli.operator_reopen(self.client)
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                opens = self_open.SelfOpen(c, now=lambda now=now: next(now))
                self.soon(lambda opens=opens: opens.look() == "FINE", 200)
                o = self.owners["seo"]
                self.assertEqual((self.gates(c), self.w.noes, [p.name for p in Path(o.source).iterdir() if p.name.startswith("pending")]), ([True] * 6, [], []))
                self.shift += 86400
                self.a_day(c, 10)


for name in [n for n in dir(real.Books) if n.startswith("test_")]:
    setattr(ANight, name, ANight.__dict__.get(name))

if __name__ == "__main__":
    unittest.main()
