"""R39, items 14 to 18. The books that a recovery judges are written here by the real applications in their ordinary way, never by hand: contract, activation, invoice, card, audit, report. Then the backup, all five
volumes are lost, the role recover, open, and the next backup. The recovery reads from the real applications again, on the volumes that were restored, and Stripe's events go into the real Finance.

Stand-ins, beside those of test_a_whole_role.py: the Ledger is a double unless GATE5_LEDGER_SERVER names the built server, Stripe is Finance's own simulator. Compliance lives on a fixed day."""
import contextlib
import copy
import hashlib
import http.client
import json
import os
import shutil
import sys
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.parse import urlencode

import _runtime_path  # noqa: F401
import b2_adapter
import finance_reconcile
import original_repair
import owner
import provider_recovery
import real_business
import recovery_controller
import recovery_event
import recovery_gateway
import recovery_owner
import recovery_service
import test_a_whole_role as whole
from owner_wire import MEMBERS, Refused, canonical
from recovery_money import cents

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
        self.reconcile = finance_reconcile.wanted(world.env.setdefault(member, {})) if getattr(world, "real", None) else ""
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

    def ready(self):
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
        scope, business, reads, books = recovery_controller.provider_scope, recovery_controller.business_checks, recovery_controller.observation, recovery_event.RecoveryEvents.native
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
        for thing, name, value in ((recovery_controller, "provider_scope", scope), (recovery_controller, "business_checks", business), (recovery_controller, "observation", reads), (recovery_event.RecoveryEvents, "native", books), (recovery_owner, "http", web), (recovery_event, "http", web), (finance_reconcile, "http", web),
                                   (provider_recovery, "PAUSE", .1), (recovery_service, "EVENT", 8)):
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

    def stripe(self, over):
        """Stripe sends every event that a webhook is subscribed for again, until it hears 200. A person can ask it for that."""
        gateway = recovery_gateway.server(NS(inbox=NS(accept=lambda e: self.s.inbox.accept(e)), gateway_auth=self.cfg["gateway_auth"], is_open=lambda: False), ("127.0.0.1", 0))
        thread = threading.Thread(target=gateway.serve_forever, args=(.02,), daemon=True)
        thread.start()
        r, n = self.w.real, 0
        while not over.wait(.2):
            for body in r.ask("stripe", "all_events"):
                if json.loads(body)["type"] not in r.subscribed or over.is_set():
                    continue
                n += 1
                c = http.client.HTTPConnection("127.0.0.1", gateway.server_port, timeout=5)
                with contextlib.suppress(OSError):
                    c.request("POST", "/fin/v1/stripe/events", canonical({"request_id": "stripe-%d" % n, "payload": body, "signature": r.ask("stripe", "signed", body)}), {"Authorization": "Bearer service", "X-FIN-Caller-Token": "caller"})
                    self.answers.append(c.getresponse().status)
                c.close()
        gateway.shutdown()
        gateway.server_close()
        thread.join()

    def recovers(self):
        """The disaster and the role, until it has ended."""
        s = self.role()
        self.order()
        self.soon(lambda: not s.worker.is_alive(), 200)
        return s

    def opens(self, s):
        self.assertEqual((s.state, s.why, self.w.noes), ("OPEN", None, []))
        self.assertEqual(self.gates(s.co), [True] * 6)
        self.a_day(s.co)


class TheWalk(Books):
    def every(self, cases):
        """what: how the client comes, and what happens after it: before the backup, and after it."""
        for what, (how, before, after) in cases.items():
            with self.subTest(what):
                self.lives(how, before, after)
                self.opens(self.recovers())
                self.same_books()

    def lives(self, how, before=(), after=()):
        self.doCleanups()
        self.setUp()
        self.ordinary(**how)
        for thing, *args in before:
            self.happens(thing, *args)
        self.backup()
        for thing, *args in after:
            self.assertIn(200, self.happens(thing, *args))
        self.disaster()

    def happens(self, thing, *args):
        r = self.w.real
        return [r.deliver(e) for e in r.ask("stripe", thing, r.clients[0].payment, *args)]

    def same_books(self):
        """What Finance holds of the money at Stripe is what Stripe says."""
        r = self.w.real
        t = r.tokens["finance"]
        journal = json.loads(r.route("finance", "GET", "/fin/v1/journal/zbm/entries", {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "X-FIN-Caller-Token": t["callers"]["onboarding"]})[1])["entries"]
        self.assertEqual(sum(cents(x["debit"]) - cents(x["credit"]) for e in journal for x in e["lines"] if x["account"] == "1060"), r.ask("stripe", "balance"))

    def test_every_ordinary_client(self):
        self.every({
            "no refund": ({}, (), ()),
            "a part of it was given back": ({}, [("refunds", 40000)], ()),
            "in two parts, the second after the backup": ({}, [("refunds", 40000)], [("refunds", 10000)]),
            "all was given back": ({}, [("refunds", 120000)], ()),
            "two cards were declined before, and a refund": ({"declined": 2}, [("refunds", 40000)], ()),
            "two pages were left unpaid": ({"unpaid": 2}, (), ()),
            "Stripe sent everything twice": ({"twice": True}, [("refunds", 40000)], ()),
            "it was 27 days ago": ({"days": 27}, (), ()),
        })

    def test_every_event_that_moves_money(self):
        """R39-BLA-2, the other side: before the backup it is in the books; after it, it is delivered again and booked."""
        self.every({
            "a payout before the backup": ({}, [("pays_out", 50000)], ()),
            "a payout after it": ({}, (), [("pays_out", 50000)]),
            "a payout that came back after the backup": ({}, [("pays_out", 50000)], [("payout_fails",)]),
            "a payout that came back before it": ({}, [("pays_out", 50000), ("payout_fails",)], ()),
            "a refund that failed after the backup": ({}, [("refunds", 40000)], [("refund_fails", 40000)]),
            "a refund that failed before it": ({}, [("refunds", 40000), ("refund_fails", 40000)], ()),
        })

    def test_the_limits_of_this_recovery(self):
        """A clear word before anything is restored, nothing is locked, and the advice sends nobody round in a circle."""
        for how, after, word in (({}, [("disputes",)], "THE_PAYMENT_IS_DISPUTED"), ({"days": 30}, (), "THE_PAYMENT_IS_OLDER_THAN_29_DAYS"), ({"clients": 2}, (), "THERE_IS_ANOTHER_PAYMENT")):
            with self.subTest(word):
                self.lives(how, after)
                s = self.recovers()
                self.assertEqual((s.state, s.why["word"], self.restored), ("WAIT", word + "_A_LIMIT_OF_THIS_RECOVERY", []))
                self.assertIn("contact the coordinator of this project", s.status()["command"])

    def test_every_step_of_a_client(self):
        """R12, 5. A backup after each step of the ordinary way, all volumes lost, and the recovery: OPEN, or the declared limit, and never LOCKED."""
        def nobody_paid(r, c):
            c.payment, c.tenant, c.audit = "pi_none", None, None

        def paid(r, c):
            r.pays()
            c.known, c.tenant, c.audit = c.tenant, None, None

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
        for step, says in ((nobody_paid, None), (paid, "NO_AUDIT_YET"), (known, "NO_AUDIT_YET"), (runs, "STOPPED_IN_THE_MIDDLE_NO_REEXECUTION"), (ended, "TERMINAL_INTERRUPTED_NO_REEXECUTION"), (done, "COMPLETED_NO_REPORT_RENDERED_YET"), (rendered, "COMPLETED_HASH_BOUND_REPORT"),
                           (refund, "COMPLETED_HASH_BOUND_REPORT"), (payout, "COMPLETED_HASH_BOUND_REPORT"), (second, "THERE_IS_ANOTHER_INVOICE_A_LIMIT_OF_THIS_RECOVERY")):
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
                if step in (nobody_paid, second):
                    self.assertEqual((s.state, s.why["word"], len(self.restored)), ("WAIT", says or recovery_service.UNPAID, 0 if step is nobody_paid else 5))
                    self.assertIn("contact the coordinator of this project", s.status()["command"])
                    continue
                self.assertEqual((s.state, s.why, self.w.noes), ("OPEN", None, []))
                proof = json.loads((self.base / "recover/recovery-bootstrap.json").read_bytes())
                self.assertIn(says, str(proof))
                self.same_books()
                if step is runs:  # and the client gets what was paid for
                    ended(r, r.clients[0])
                    done(r, r.clients[0])
                self.a_day(s.co)

    def test_a_request_that_forgets_the_audit(self):
        """R12, 1. The store knows one: a slip of the pen, the answer names it, and the right request opens."""
        self.lives({})
        s, r = self.role(), self.w.real
        scope, c = r.scope(), r.clients[0]
        for change, name in (({"audit": None}, "audit %s of tenant %s" % (c.audit, c.tenant)), ({"audit": None, "tenant": None}, "audit %s of tenant %s" % (c.audit, c.tenant))):
            with self.subTest(change):
                self.client.call("/submit", {**whole.ORDER, "scope": {**scope, **change}})
                self.soon(lambda: not s.worker.is_alive(), 200)
                self.assertEqual((s.state, s.why["word"], s.why["names"], s.fixed), ("LOCKED", "THE_RESTORED_STORE_HAS_AN_AUDIT_OF_THIS_INVOICE", [name], {}))
                self.assertIn(name, s.status()["command"])
        self.order()
        self.soon(lambda: not s.worker.is_alive(), 200)
        self.opens(s)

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
                self.opens(s)
                after = r.native("finance", "/fin/v1/invoices/" + c.invoice, "onboarding")
                timed = lambda v: {k: x for k, x in v.items() if k not in ("since", "value_date")} if when == "after" else v  # noqa: E731
                self.assertEqual(timed(after["held_compliance"]), timed(before["held_compliance"]))
                self.assertEqual([after.get(k) for k in ("status", "refunded")], [before.get(k) for k in ("status", "refunded")])
                self.same_books()

    def test_a_hold_that_is_not_finances_own(self):
        """Spoiled by hand on its way: another word than the last one in Finance's own log, or about another payment, or only the word that somebody holds it."""
        self.lives({})
        s, real = self.role(), provider_recovery.ProviderInterval.compare
        for spoil in ({"held_compliance": {"kind": "refused"}}, {"held_compliance": None}, {"held": True}):
            with self.subTest(spoil):
                def compare(v, inventory, snapshot, spoil=spoil):
                    return real(v, inventory, {**snapshot, "invoice": {**snapshot["invoice"], **spoil}})
                self.doCleanups()
                self.setUp()
                self.lives({})
                s = self.role()
                with patch.object(provider_recovery.ProviderInterval, "compare", compare):
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive(), 200)
                self.assertEqual((s.state, s.why["word"]), ("LOCKED", "INVOICE_HOLD"))

    def test_a_second_invoice(self):
        """Nobody has paid it yet, so only the books know of it. That is a limit and no contradiction."""
        self.doCleanups()
        self.setUp()
        r = self.ordinary()
        c = r.clients[0]
        r.ask("finance", "invoice", c.client, c.contract)
        self.backup()
        self.disaster()
        s = self.recovers()
        self.assertEqual((s.state, s.why["word"], self.gates(NS(front=NS(opened=False)))), ("WAIT", "THERE_IS_ANOTHER_INVOICE_A_LIMIT_OF_THIS_RECOVERY", [False] * 6))
        self.assertIn("contact the coordinator of this project", s.status()["command"])

    def test_a_slip_of_the_pen_in_each_field(self):
        """R39-REV-2, NEM-2, NEM-4. why names the field, nothing is held against anybody, and the right request opens. Every value that is typed by mistake is one that exists, where there is one."""
        self.doCleanups()
        self.setUp()
        r = self.w.real = real_business.Business(self.base / "real")
        self.w.env, self.w.noes = {}, []
        self.addCleanup(r.end)
        r.everybody()
        r.begin(unpaid=1)
        r.pays()
        c = r.clients[0]
        r.delivers()
        left = next(k for k in r.ask("stripe", "all_sessions") if k != c.session)
        self.backup()
        self.disaster()
        s = self.role()
        right = r.scope()
        for field, value, state, word in (
            ("account", "acct_other", "WAIT", "THE_ACCOUNT_OF_THE_REQUEST_IS_NOT_THAT_OF_THE_STRIPE_KEY"), ("mode", "LIVE", "WAIT", "THE_MODE_OF_THE_REQUEST_IS_NOT_THAT_OF_ITS_SESSION"),
            ("session", left, "WAIT", "THE_CHECKOUT_OF_THE_REQUEST_WAS_NOT_PAID_AT_STRIPE"), ("session", "cs_nobody", "WAIT", "THE_SESSION_OF_THE_REQUEST_IS_NOT_AT_STRIPE"),
            ("payment_intent", "pi_nobody", "WAIT", "THE_PAYMENT_INTENT_OF_THE_REQUEST_IS_NOT_THAT_OF_ITS_SESSION"), ("invoice", "fin-inv-" + "0" * 26, "WAIT", "THE_INVOICE_AND_THE_SESSION_OF_THE_REQUEST_DO_NOT_BELONG_TOGETHER"),
            ("client", "acme-9", "LOCKED", "THE_CLIENT_OF_THE_REQUEST_IS_NOT_THAT_OF_THE_INVOICE"), ("acceptance", "lg-acc-" + "0" * 26, "WAIT", "THE_ACCEPTANCE_OF_THE_REQUEST_IS_NOT_IN_THE_RESTORED_STORE"),
            ("tenant", "nobody", "WAIT", "THE_TENANT_OR_THE_AUDIT_OF_THE_REQUEST_IS_NOT_IN_THE_RESTORED_STORE"), ("audit", "seo-aud-" + "0" * 40, "WAIT", "THE_TENANT_OR_THE_AUDIT_OF_THE_REQUEST_IS_NOT_IN_THE_RESTORED_STORE"),
        ):
            with self.subTest(field, value=value):
                with contextlib.suppress(Refused):
                    self.client.call("/submit", {**whole.ORDER, "scope": {**right, field: value}})
                self.soon(lambda: not s.worker.is_alive(), 200)
                self.assertEqual((s.state, (s.why or {}).get("word"), s.fixed, s.confirmed), (state, word, {}, {}))
        self.order()
        self.soon(lambda: not s.worker.is_alive(), 200)
        self.opens(s)

    def test_a_contradiction_about_a_real_audit(self):
        """R39-NEM-2. The audit exists and belongs to this client and this invoice: no other audit is taken instead of it. The report is spoiled by hand, since no application writes such a one."""
        self.lives({})
        s = self.role()
        r, real = self.w.real, recovery_controller.business_checks

        def checks(invoice, acceptance, audit, reports, scope):
            return real(invoice, acceptance, audit, [{**x, "audit_report_sha256": "f" * 64} for x in reports] if scope["audit"] == r.clients[0].audit else reports, scope)
        with patch.object(recovery_controller, "business_checks", checks):
            self.order()
            self.soon(lambda: not s.worker.is_alive(), 200)
        self.assertEqual((s.state, s.why["word"]), ("LOCKED", "REPORT_BINDING"))
        self.assertEqual(s.fixed, {k: r.scope()[k] for k in ("account", "invoice", "session", "payment_intent", "mode", "tenant", "audit")})
        for field, word in (("audit", "acceptance or the audit"), ("tenant", "acceptance or the audit"), ("session", "the payment")):
            with self.subTest(field), self.assertRaisesRegex(Refused, word):
                self.client.call("/submit", {**whole.ORDER, "scope": {**r.scope(), field: "other"}})

    def test_a_refund_that_the_books_do_not_know(self):
        """R39-REV-2, the other side. Stripe itself says that the money moved, and the books say something else: nothing leads round this payment. The books are spoiled by hand on their way."""
        self.lives({}, [("refunds", 40000)])
        s = self.role()
        real = provider_recovery.ProviderInterval.compare

        def compare(v, inventory, snapshot):
            return real(v, inventory, {**snapshot, "invoice": {**snapshot["invoice"], "refunded": "1.00"}})
        with patch.object(provider_recovery.ProviderInterval, "compare", compare):
            self.order()
            self.soon(lambda: not s.worker.is_alive(), 200)
        scope = self.w.real.scope()
        self.assertEqual((s.state, s.why["word"], s.fixed), ("LOCKED", "INVOICE_READBACK", {k: scope[k] for k in recovery_controller.PAYMENT}))
        with self.assertRaisesRegex(Refused, "the payment that contradicts"):
            self.client.call("/submit", {**whole.ORDER, "scope": {**scope, "session": "cs_other"}})

    def test_the_word_names_the_event_that_is_missing(self):
        self.lives({}, (), [("refunds", 40000)])
        s = self.role()
        with patch.object(self.s.inbox.__class__, "accept", lambda inbox, e: 503):
            self.order()
            self.soon(lambda: not s.worker.is_alive(), 200)
        event = next(json.loads(e) for e in self.w.real.ask("stripe", "all_events") if '"charge.refunded"' in e)
        self.assertEqual(s.why, {"word": "SIGNED_RECOVERY_DELIVERY_DEADLINE", "member": None, "events": ["charge.refunded " + event["id"]]})
        self.assertIn(event["id"], s.status()["command"])
        self.order()
        self.soon(lambda: not s.worker.is_alive(), 200)
        self.opens(s)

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
                self.assertEqual((s.state, s.why), ("WAIT", {"word": "FINANCE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT", "member": "finance"}))
            shown = [json.loads(a.args[0].removeprefix("ZBM_BACKUP ")) for a in told.call_args_list if a.args and "FINANCE_WOULD_VOID" in str(a.args[0])]
            self.assertEqual((len(shown), len({v["approve"] for v in shown})), (2, 1))
            self.w.env["finance"] = {"FIN_RECONCILE_MODE": shown[0]["approve"]}
            self.waits("finance")
            s = self.deployed()
            self.order()
            self.soon(lambda: not s.worker.is_alive(), 200)
            self.w.noes.clear()
            self.opens(s)
            self.same_books()


for name in [n for n in dir(whole.TheRecovery) if n.startswith("test_")]:  # they have run in their own module
    setattr(Books, name, None)

if __name__ == "__main__":
    unittest.main()
