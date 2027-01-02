"""R39, items 14 to 18. The books that a recovery judges are written here by the real applications in their ordinary way, never by hand: contract, activation, invoice, card, audit, report. Then the backup, all five
volumes are lost, the role recover, open, and the next backup. The recovery reads from the real applications again, on the volumes that were restored.

Stand-ins, beside those of test_a_whole_role.py: the Ledger is a double unless GATE5_LEDGER_SERVER names the built server, Stripe is Finance's own simulator. Compliance lives on a fixed day."""
import copy
import hashlib
import http.client
import json
import os
import shutil
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.parse import urlencode

import _runtime_path  # noqa: F401
import money_hold
import b2_adapter
import log_reconcile
import original_repair
import owner
import real_business
import recovery_books
import recovery_controller
import recovery_owner
import test_a_whole_role as whole
from owner_wire import MEMBERS, Refused, canonical

ENV = {"finance": "FIN", "legal": "LEGAL", "compliance": "COMPLIANCE", "seo": "SEO", "ledger": "LEDGER"}
WHERE = {"fin": "finance", "legal": "legal", "seo": "seo", "ledger": "ledger", "compliance": "compliance"}


def setUpModule():
    server = os.environ.get("GATE5_LEDGER_SERVER")
    print("the Ledger of this walk: " + ("the built server of services/ledger-rust, " + server if server else "a double (GATE5_LEDGER_SERVER names no built server)"), file=sys.stderr, flush=True)


class RealOwner(whole.Restored):
    """Its application is the real one, on this very volume."""

    start = owner.Owner.start
    stop_for_good = owner.Owner.stop_for_good

    def __init__(self, world, member):
        super().__init__(world, member)
        self.reconcile = log_reconcile.wanted(member, world.env.setdefault(member, {})) if getattr(world, "real", None) else ""
        self.log = NS(proof=lambda: "")

    def launch(self, initial=False, **more):
        if self.child is not None:
            raise Refused("duplicate child")
        out = whole.five.Owner.start(self, initial)
        real = self.world.real
        real.stores[self.member] = self.source
        try:
            real.end(self.member)
            self.child = real.start(self.member, **{**self.world.env[self.member], **more}).p
        except real_business.No as exc:
            self.world.noes.append(str(exc))
            raise Refused("native child not ready") from None
        return out

    def req(self, path, headers=None, timeout=3):
        status, raw = self.world.real.route(self.member, "GET", path, headers)
        return status, json.loads(raw)

    def effect(self, action, run):
        """The check of the real supervisor, by the word of the real application. Compliance says it in the log of its own bootstrap, which is not here."""
        if action == "verify" and self.member != "compliance":
            return owner.Owner.effect(self, action, run)
        return super().effect(action, run)

    def ready(self, ordinary=True):
        pass

    def end(self):
        if getattr(self.world, "real", None) and self.child is not None and self.child is getattr(self.world.real.on.get(self.member), "p", None):
            self.world.real.end(self.member, clean=True)


class Books(whole.TheRecovery):
    """ordinary(): the client comes, pays, gets the audit and the report. backup() and disaster(). role(): what recovers."""
    owner_of_a_store = RealOwner

    def setUp(self):
        """Real applications start in real seconds: the clock of the programs runs three times as fast here and not twenty times, or a busy computer makes their limits too short."""
        self.enterContext(patch.object(whole.QUICK, "monotonic", lambda: time.monotonic() * 3))
        self.enterContext(patch.object(whole.QUICK, "sleep", lambda s: time.sleep(s / 3)))
        super().setUp()

    def ordinary(self, unpaid=0, declined=0, away=None, twice=False, clients=1, days=0):
        """away: the Ledger takes so many events of the booking, then nobody reaches it until Stripe comes again."""
        r = self.w.real = real_business.Business(self.base / "real", clients, days)
        self.w.env, self.w.noes = {}, []
        self.addCleanup(r.end)
        r.everybody()
        r.begin(unpaid)
        self.heard = []
        for c in r.clients:
            for _ in range(declined):
                r.ask("stripe", "declines", c.session)
            paid = r.ask("stripe", "pays", c.session)
            c.payment = paid["payment"]
            if away is not None:
                r.ask("ledger", "goes_away", away)
                self.heard.append([r.deliver(e) for e in paid["events"]])
                r.ask("ledger", "goes_away", None)
                r.ask("finance", "every_day")  # its daily look writes a line in between: the same posting gets a new name when Stripe comes again
            self.heard += [[r.deliver(e) for e in paid["events"]] for _ in range(2 if twice else 1)]
            r.ask("seo", "knows", c.tenant, c.client)
            c.audit = r.ask("seo", "audit", c.tenant, c.invoice)
            r.ask("seo", "report", c.tenant, c.audit)
        r.ask("finance", "every_day")
        return r

    def backup(self):
        """The five end in order, and their stores are what B2 holds. Then they go on, as after every backup."""
        r = self.w.real
        five = [m for m in r.on if m in MEMBERS]
        r.end(*reversed(five), clean=True)
        r.days = 0
        r.ask("stripe", "today")
        files = {m: {"store": b"", original_repair.LOCK[m]: b"", **{str(p.relative_to(r.stores[m])): p.read_bytes() for p in sorted(r.stores[m].rglob("*")) if p.is_file()}} for m in MEMBERS}
        manifests = {m: {"member": m, "set_id": whole.OLD, "files": {n: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for n, raw in files[m].items()}} for m in MEMBERS}
        catalog, locator = copy.deepcopy((whole.CATALOG, whole.LOCATOR))
        for m in MEMBERS:
            catalog["members"][m]["manifest_sha256"] = b2_adapter.digest(manifests[m])
        locator.update(catalog_sha256=b2_adapter.digest(catalog), members_sha256=b2_adapter.digest(catalog["members"]))
        self.copies = (files, manifests, catalog, locator)
        for m in ("ledger", "compliance", "legal", "finance", "seo"):
            r.start(m)

    def disaster(self):
        """All five volumes are gone, and with them the applications. Stripe stays."""
        r = self.w.real
        r.end(*[m for m in r.on if m in MEMBERS])
        for m in MEMBERS:
            shutil.rmtree(r.stores[m])

    def role(self):
        r = self.w.real
        files, manifests, catalog, locator = self.copies
        order = {"kind": "recover", "selection": {**whole.ORDER["selection"], "locator": locator}, "scope": r.scope()}
        for name, value in (("FILES", files), ("MANIFESTS", manifests), ("CATALOG", catalog), ("LOCATOR", locator), ("ORDER", order), ("SCOPE", r.scope())):
            self.enterContext(patch.object(whole, name, value))
        real = {n: getattr(recovery_controller, n) for n in ("account", "judged", "business")}
        s = super().role()
        world = self.w

        class ToApplication(http.client.HTTPConnection):
            """127.0.0.1:27000 of the container of that service."""

            def connect(self):
                pass

            def request(self, method, path, body=None, headers=None):
                self.port = world.real.ports[WHERE[path.split("/")[1]]]
                http.client.HTTPConnection.connect(self)
                return super().request(method, path, body, headers or {})
        web = NS(client=NS(HTTPConnection=ToApplication))
        for thing, name, value in (*((recovery_controller, n, f) for n, f in real.items()), (recovery_owner, "http", web), (log_reconcile, "http", web), (recovery_controller, "PAUSE", .1)):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *a: NS(_call=self.to_stripe)))
        return s

    def made(self, m):
        o = super().made(m)
        t = getattr(self.w, "real", None) and self.w.real.tokens.get(m)
        if t:
            o.env.update({ENV[m] + "_SERVICE_TOKEN": t["service"], ENV[m] + "_ANDRE_APPROVAL_TOKEN": t["andre"], ENV[m] + "_CALLER_TOKENS": json.dumps(t["callers"])})
        return o

    def to_stripe(self, method, path, query=None):
        r = self.w.real
        status, raw = r.route("stripe", method, path + ("?" + urlencode(query) if query else ""), r.stripe_headers)
        return "ok" if status == 200 else "http", status, json.loads(raw)

    def recovers(self):
        """The disaster and the role, until it has ended."""
        s = self.role()
        self.order()
        self.soon(lambda: not s.worker.is_alive(), 200)
        return s

    def opens(self, s):
        """-> the report. New money is held, and all else goes on, also the next backup."""
        self.assertEqual((s.state, s.why, self.w.noes), ("OPEN", None, []))
        self.assertEqual((self.gates(s.co), self.held(), self.owners["finance"].front.decides("POST", "/fin/v1/invoices", b'{"request_id": "x"}', [])), ([True] * 6, True, money_hold.waiting(self.owners["finance"].root, "POST", "/fin/v1/invoices")))
        report = json.loads((self.base / "recover/recovery-report.json").read_bytes())
        self.a_day(s.co)
        self.assertTrue(self.held())
        return report


class TheWalk(Books):
    def happens(self, thing, *args):
        r = self.w.real
        return [r.deliver(e) for e in r.ask("stripe", thing, r.clients[0].payment, *args)]

    def same_books(self):
        """What Finance holds of the money at Stripe is what Stripe says."""
        r = self.w.real
        t = r.tokens["finance"]
        journal = json.loads(r.route("finance", "GET", "/fin/v1/journal/zbm/entries", {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "X-FIN-Caller-Token": t["callers"]["onboarding"]})[1])["entries"]
        self.assertEqual(sum(recovery_books.cents(x["debit"]) - recovery_books.cents(x["credit"]) for e in journal for x in e["lines"] if x["account"] == "1060"), r.ask("stripe", "balance"))

    def test_every_step_of_a_client(self):
        """R12, 5. A backup after each step of the ordinary way, all volumes lost, and the recovery: OPEN each time, and the report names what is not finished."""
        def nobody_paid(r, c):
            pass

        def paid(r, c):
            r.pays()
            c.known, c.tenant = c.tenant, None

        def known(r, c):
            c.tenant = c.known
            r.ask("seo", "knows", c.tenant, c.client)

        def runs(r, c):
            c.audit = r.ask("seo", "audit_runs", c.tenant, c.invoice)

        def ended(r, c):
            """The next start of SEO, and its job."""
            self.assertEqual(r.ask("seo", "next_job")["interrupted"], 1)

        def done(r, c):
            c.audit = r.ask("seo", "audit", c.tenant, c.invoice)  # the invoice of the broken one is given back

        def rendered(r, c):
            r.ask("seo", "report", c.tenant, c.audit)

        def refund(r, c):
            self.happens("refunds", 40000)

        def payout(r, c):
            self.happens("pays_out", 50000)

        def second(r, c):
            r.ask("finance", "invoice", c.client, c.contract)
        done_so_far = []
        broke = "was interrupted"
        for step, says in ((nobody_paid, None), (paid, None), (known, None), (runs, broke), (ended, broke), (done, broke), (rendered, broke), (refund, broke), (payout, broke), (second, broke)):
            if step is paid:
                done_so_far.clear()
            done_so_far.append(step)
            with self.subTest(step.__name__):
                self.doCleanups()
                self.setUp()
                r = self.w.real = real_business.Business(self.base / "real")
                self.w.env, self.w.noes = {}, []
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                for before in done_so_far:
                    before(r, r.clients[0])
                    if before is runs and step is not runs:
                        r.end("seo", clean=True)
                        r.start("seo")
                self.backup()
                self.disaster()
                s = self.recovers()
                report = self.opens(s)
                self.assertEqual((report["missing"], report["disagree"]), ([], []))
                told = [x["what"] for x in report["business"]["to_look_at"]]
                self.assertEqual((sum(broke in x for x in told), sum("no report yet" in x for x in told)), (int(says is broke), int(step is done)))
                self.same_books()
                if step is runs:  # and the client gets what was paid for
                    ended(r, r.clients[0])
                    done(r, r.clients[0])

    def test_a_held_invoice(self):
        """R12, 3. Compliance refuses the client when the money comes, or does not answer: Finance books and holds it. The recovery opens with the hold as it was, and touches nothing of it."""
        for how, when, refund in (("refused", "before", 0), ("unverified", "before", 0), ("refused", "before", 120000), ("refused", "after", 0)):
            with self.subTest(how, when=when, refund=refund):
                self.doCleanups()
                self.setUp()
                r = self.w.real = real_business.Business(self.base / "real")
                self.w.env, self.w.noes = {}, []
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                c = r.clients[0]
                c.tenant = c.audit = None
                if how == "refused":
                    self.assertEqual(r.ask("compliance", "refuses", c.client)["decision"], "REFUSE")
                else:
                    r.end("compliance", clean=True)
                if when == "after":
                    self.backup()
                r.pays()
                if refund:
                    self.happens("refunds", refund)
                before = r.native("finance", "/fin/v1/invoices/" + c.invoice, "onboarding")
                self.assertEqual(before["held_compliance"]["kind"], how)
                if how == "unverified":
                    r.start("compliance")
                if when == "before":
                    self.backup()
                self.disaster()
                s = self.recovers()
                report = self.opens(s)
                if when == "after":  # it came in between: Stripe sends it again, and Finance asks Compliance again
                    self.assertEqual([m["cents"] for m in report["missing"]], [120000, -3510])
                    for event in r.ask("stripe", "all_events"):
                        r.deliver(event)
                else:
                    self.assertEqual((report["missing"], report["stands"]["held_invoices"]), ([], [c.invoice]))
                after = r.native("finance", "/fin/v1/invoices/" + c.invoice, "onboarding")
                timed = lambda v: {k: x for k, x in v.items() if k not in ("since", "value_date")} if when == "after" else v  # noqa: E731
                self.assertEqual(timed(after["held_compliance"]), timed(before["held_compliance"]))
                self.assertEqual([after.get(k) for k in ("status", "refunded")], [before.get(k) for k in ("status", "refunded")])
                self.same_books()

    def test_the_ledger_was_away_in_the_middle_of_the_booking(self):
        """R39-BLA-3. Finance heals it by itself when Stripe comes again; what it had begun stays in the Ledger as attempted, and is no money."""
        met = 0
        for after in range(40):
            with self.subTest(after):
                self.doCleanups()
                self.setUp()
                r = self.ordinary(away=after)
                if set(self.heard[0]) <= {200, None}:
                    break
                left = [e for e in r.ask("finance", "evidence")["events"] if e["status"] == "attempted" and e["event_type"] == "journal_entry_posted"]
                if not left:
                    continue  # it went away before the first posting
                met += 1
                self.backup()
                self.disaster()
                self.opens(self.recovers())
                self.same_books()
        self.assertGreater(met, 2)

    def test_finance_was_started_again_before_stripe_came_back(self):
        """R39-BLA-4. The store of a backup from that hour, or the one on the volume: Finance refuses to start. The supervisor shows what it would void, and voids it only by its name."""
        with patch("builtins.print") as told:
            self.doCleanups()
            self.setUp()
            r = self.w.real = real_business.Business(self.base / "real")
            self.w.env, self.w.noes = {}, []
            self.addCleanup(r.end)
            r.everybody()
            r.begin()
            c = r.clients[0]
            r.pays()
            r.delivers()
            events = r.ask("stripe", "refunds", c.payment, 40000)
            r.ask("ledger", "goes_away", 4)
            self.assertNotIn(200, [r.deliver(e) for e in events])
            r.ask("ledger", "goes_away", None)
            with self.assertRaisesRegex(real_business.No, "FIN_RECONCILE_MODE=1"):
                self.backup()  # its restart, as the platform's
            self.disaster()
            s = self.recovers()
            self.assertEqual((s.state, s.why["member"], len(self.w.noes)), ("WAIT", "finance", 1))
            for value in ("1", "0" * 16):
                self.w.env["finance"] = {"FIN_RECONCILE_MODE": value}
                self.waits("finance")
                s = self.deployed()
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive(), 200)
                self.assertEqual((s.state, s.why), ("WAIT", {"word": "THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT", "member": "finance"}))
            shown = [json.loads(a.args[0].removeprefix("ZBM_BACKUP ")) for a in told.call_args_list if a.args and "WOULD_VOID" in str(a.args[0])]
            self.assertEqual((len(shown), len({v["approve"] for v in shown})), (2, 1))
            self.w.env["finance"] = {"FIN_RECONCILE_MODE": shown[0]["approve"]}
            self.waits("finance")
            s = self.deployed()
            self.order()
            self.soon(lambda: not s.worker.is_alive(), 200)
            self.w.noes.clear()
            self.assertEqual([m["cents"] for m in self.opens(s)["missing"]], [-40000])  # what was voided was never booked
            self.assertIn(200, [r.deliver(e) for e in events])
            self.same_books()


for name in [n for n in dir(whole.TheRecovery) if n.startswith("test_")]:  # they have run in their own module
    setattr(Books, name, None)

if __name__ == "__main__":
    unittest.main()
