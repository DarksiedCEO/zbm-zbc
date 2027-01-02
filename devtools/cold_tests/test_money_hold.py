"""After a recovery (ADR 0062): Finance's door and its hold, what an open service may be asked, the new comparison, Andre's yes, and the daily reminder."""
import contextlib
import errno
import hashlib
import http.client
import http.server
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import admin_entrypoint
import advice
import after_recovery
import money_hold
import recovery_books
import recovery_controller
import release
import restore_again
import schedule_state
import self_open
import standing
import owner_wire
import twice
from cold_front import Front
from owner_wire import NoAnswer, Refused, canonical
from recovery_operator import ask
import recovery_owner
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

    def test_nobody_is_asked_for_a_held_invoice(self):
        """By its name, however the path is written, after the yes too; all else of it goes on."""
        one, other = "fin-inv-" + "A" * 26, "fin-inv-" + "B" * 26
        refuses = money_hold.refuses(self.root)
        money_hold.name(self.root, {**money_hold.NOTHING, "names": [one]})
        for method in ("GET", "POST"):
            for path in ("/fin/v1/invoices/%s/stripe-checkout", "/fin/v1/invoices/%s/stripe-checkout?x=1", "/fin/v1/invoices/%s/stripe%%2Dcheckout", "/fin/v1/invoices/%s/stripe-checkout/"):
                self.assertEqual((refuses(method, path % one), refuses(method, path % other)), ((409, money_hold.PLEASE), False), path)
            self.assertEqual(refuses(method, "/fin/v1/invoices/fin%2Dinv-" + "A" * 26 + "/stripe-checkout"), (409, money_hold.PLEASE))
        self.assertEqual([refuses(m, p) for m, p in (("GET", "/fin/v1/invoices/" + one), ("GET", f"/fin/v1/invoices/{one}/status"), ("POST", "/fin/v1/stripe/events"), ("POST", f"/fin/v1/invoices/{one}/decision"), ("POST", "/fin/v1/invoices"))], [False] * 5)
        money_hold.begin(self.root, SHA)
        self.assertEqual((refuses("POST", f"/fin/v1/invoices/{one}/stripe-checkout"), refuses("POST", f"/fin/v1/invoices/{other}/stripe-checkout")), ((409, money_hold.PLEASE), True))
        money_hold.end(self.root, SHA)
        for broken in (b"{", b"{}", b"[1]"):  # nobody knows which: then it is every one
            (self.root / money_hold.NAMED).write_bytes(broken)
            self.assertEqual((refuses("GET", f"/fin/v1/invoices/{other}/stripe-checkout"), money_hold.says(self.root)), ((409, money_hold.PLEASE), None))
        self.assertIn("do not pay it again", json.loads(money_hold.PLEASE)["detail"])

    def test_a_held_invoice_is_not_voided(self):
        """Items 64 and 69. At once, by the door, with a word on what ends it. One that is held only because it may be the same work can be voided: that is one of its two ways out."""
        one, maybe, other = ("fin-inv-" + x * 26 for x in "ABC")
        refuses = money_hold.refuses(self.root)

        def ways(invoice, buy):
            return [refuses("POST", p) for p in (f"/fin/v1/invoices/{invoice}/void", f"/fin/v1/invoices/{invoice}/void/", f"/fin/v1/invoices/{invoice}/%76oid?x=1", f"/fin/v1/invoices/{invoice}/decision", f"/fin/v1/media-buys/{buy}/cancel", f"/fin/v1/media-buys/{buy}/%63ancel")]
        row = {"invoice": one, "why": "PAID_PAGE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": "acme", "buy": "fin-buy-1", "cents": 1, "lost": False}
        money_hold.name(self.root, recovery_books.door({"pages": [row], "stay_held": {maybe: {"for": ["cs_A"], "rests": False}}}))
        self.assertEqual({x[0] for x in ways(one, "fin-buy-1")}, {409})
        self.assertIn("recovery report", json.loads(ways(one, "fin-buy-1")[0][1])["detail"])
        self.assertEqual((ways(maybe, "fin-buy-2"), ways(other, "fin-buy-3")), ([False] * 6, [False] * 6))
        self.assertEqual((refuses("GET", f"/fin/v1/invoices/{one}/void"), refuses("POST", f"/fin/v1/invoices/{maybe}/decision"), refuses("GET", f"/fin/v1/invoices/{maybe}/stripe-checkout")), (False, False, (409, money_hold.PLEASE)))
        money_hold.name(self.root, recovery_books.door({"pages": [{**row, "lost": True, "settled": {"at": 1}}]}))  # a person knows whose payment it is
        self.assertEqual(ways(one, "fin-buy-1"), [False] * 6)
        (self.root / money_hold.NAMED).write_bytes(b"{")  # nobody knows which
        self.assertEqual({x[0] for x in ways(other, "fin-buy-3")}, {409})

    def test_every_way_of_finance_that_ends_in_a_void(self):
        """Read in Finance's code. A new one makes this red: then the door has to know it (money_hold.ENDS_IN_A_VOID), or it is said here why it does not."""
        import ast
        source, found = _runtime_path.REPOSITORY / "services/finance-py/src", set()
        for path in sorted(source.glob("*.py")):
            for f in (n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.FunctionDef)):
                for d in (n for n in ast.walk(f) if isinstance(n, ast.Dict)):
                    if any(isinstance(k, ast.Constant) and k.value == "status" and any(isinstance(x, ast.Constant) and x.value == "void" for x in ast.walk(v)) for k, v in zip(d.keys, d.values)):
                        found.add(f.name)
        api = (source / "api.py").read_text()
        routes = {name: re.search(r'@app[.]post[(]"([^"]+)"(?:(?!@app)[^$])*?svc[.]' + name + r"[(]", api)[1] for name in found}
        self.assertEqual(routes, {"void_invoice": "/fin/v1/invoices/{invoice_id}/void", "cancel_media_buy": "/fin/v1/media-buys/{buy_id}/cancel", "decide_invoice": "/fin/v1/invoices/{invoice_id}/decision"})
        self.assertEqual({n for n, route in routes.items() if money_hold.ENDS_IN_A_VOID.fullmatch(re.sub("{[^}]*}", "x", route))}, set(routes))
        self.assertIn('if inv["status"] != "draft":', (source / "svc_books.py").read_text())

    def test_every_way_of_finance_that_changes_an_invoice(self):
        """Round 16, item 5: the class. Every function of Finance that writes an invoice, with what it can write as its status. A new one makes this red, and somebody has to say here why the door need not refuse it for a held invoice."""
        import ast
        source, found = _runtime_path.REPOSITORY / "services/finance-py/src", set()
        for path in sorted(source.glob("*.py")):
            for f in (n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.FunctionDef)):
                if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "put" and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "invoices" for n in ast.walk(f)):
                    found.add(f.name)
        self.assertEqual(found, {"void_invoice", "decide_invoice", "cancel_media_buy",  # refused for a held one
                                 "draft_invoice", "create_media_buy",  # a new one; the number of a lost one is refused (reads)
                                 "bank_events", "apply_receipt", "_stripe_payment",  # paid by money that is here: a second payment is named under surplus
                                 "deposit_return", "_media_return", "_stripe_refund", "_stripe_refund_reversed", "_stripe_payment_failed", "_stripe_dispute",  # books what happened; what is open again although the money is with us is held (item 12)
                                 "_open_compliance_hold", "_recheck_hold", "_upgrade_to_sanctions", "_release_compliance_hold"})  # changes only who may see its money

    def test_no_page_for_anybody_while_a_lost_payment_stands(self):
        """Item 38. Whatever its sum or its age; but a released one gets his page."""
        lost, known, free = ("fin-inv-" + x * 26 for x in "ABC")
        refuses, held = money_hold.refuses(self.root), (409, money_hold.PLEASE)

        def page(invoice, method="POST"):
            return refuses(method, f"/fin/v1/invoices/{invoice}/stripe-checkout")
        money_hold.name(self.root, {**money_hold.NOTHING, "names": [lost], "all": True, "free": [free]})
        self.assertEqual([[page(i, m) for i in (lost, known, free)] for m in ("GET", "POST")], [[held, held, False]] * 2)
        self.assertEqual([refuses("POST", p) for p in ("/fin/v1/invoices", f"/fin/v1/invoices/{known}/decision", "/fin/v1/stripe/events")], [False] * 3)
        money_hold.begin(self.root, SHA)
        self.assertEqual((page(lost), page(free), page(known)), (held, True, held))  # before the yes nobody gets one
        money_hold.end(self.root, SHA)
        money_hold.name(self.root, {**money_hold.NOTHING, "names": [lost], "all": False})  # settled by a person's word: its own name stays
        self.assertEqual((page(known, "GET")(200, b"address"), page(lost)), (b"address", held))

    def test_the_number_of_a_lost_invoice_is_refused(self):
        """Item 106. The door works the number out of the order, as Finance does; whoever orders, for whichever client. A list that cannot be read refuses every new invoice for a while."""
        sys.path[:0] = [str(_runtime_path.REPOSITORY / "services/finance-py/src")]
        import service
        made = {w: service.rid("inv", *w, "order-42") for w in (("onboarding",), ("scheduler",), ("andre", "media"))}
        self.assertEqual({w: money_hold.numbered(*w, "order-42") for w in made}, made)
        self.assertEqual([money_hold.numbered("onboarding", x) == service.rid("inv", "onboarding", x) for x in ("", "é\"\\", "\ud800", "x" * 200)], [True] * 4)
        source = "".join(p.read_text() for p in sorted((_runtime_path.REPOSITORY / "services/finance-py/src").glob("*.py")))
        self.assertEqual(sorted(re.findall(r'rid\("inv", ([^)]*)\)', source)), ['"andre", "media", request_id', "principal, request_id"])  # nobody else makes one
        self.assertIn('caller("onboarding", "scheduler")', re.search(r'@app[.]post[(]"/fin/v1/invoices".*?svc[.]draft_invoice', source, re.S)[0])
        reads, gone = money_hold.reads(self.root), (409, canonical({"detail": advice.NUMBER_IS_GONE}))
        orders, buys = "/fin/v1/invoices", "/fin/v1/media-buys"
        self.assertFalse(reads("POST", orders, b'{"request_id":"order-42"}'))
        for who, path in ((("onboarding",), orders), (("scheduler",), orders), (("andre", "media"), buys)):
            money_hold.name(self.root, {**money_hold.NOTHING, "numbers": [made[who]]})
            for target in (path, path + "/", path + "?x=1", path.replace("v1", "v%31")):
                for body in (b'{"request_id":"order-42","client_id":"whoever"}', b'{"request_id":"x","request_id":"order-42"}', b'{"request_id":"order-42","request_id":"x"}', b'{"request_id":"\\u006frder-42"}'):
                    self.assertEqual(reads("POST", target, body), gone, (target, body))
            for method, target, body in (("POST", path, b'{"request_id":"order-43"}'), ("POST", path, b"{"), ("POST", path, b""), ("GET", path, b'{"request_id":"order-42"}'), ("POST", buys if path == orders else orders, b'{"request_id":"order-42"}'), ("POST", orders + "/x/decision", b'{"request_id":"order-42"}')):
                self.assertFalse(reads(method, target, body), (method, target, body))
        (self.root / money_hold.NAMED).write_bytes(b"{")
        self.assertEqual((reads("POST", orders, b'{"request_id":"x"}')[::2], reads("POST", "/fin/v1/stripe/events", b"{}")), ((503, {"Retry-After": "3600"}), False))

    def test_the_door_reads_the_order(self):
        """Through the real door: the order does not reach Finance, any other one does, whole."""
        got = []

        class Finance(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(201)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass
        behind = http.server.HTTPServer(("127.0.0.1", 0), Finance)
        threading.Thread(target=behind.serve_forever, daemon=True).start()
        front = Front({"finance": behind.server_port})
        self.addCleanup(lambda: (front.stop(), behind.shutdown(), behind.server_close()))
        front.refuses, front.reads = money_hold.refuses(self.root), money_hold.reads(self.root)
        front.open()

        def orders(number):
            c = http.client.HTTPConnection("127.0.0.1", front.ports["finance"], timeout=10)
            self.addCleanup(c.close)
            c.request("POST", "/fin/v1/invoices", json.dumps({"request_id": number}))
            a = c.getresponse()
            return a.status, a.read()
        money_hold.name(self.root, {**money_hold.NOTHING, "numbers": [money_hold.numbered("onboarding", "order-42")]})
        self.assertEqual((orders("order-42")[0], orders("order-43"), got), (409, (201, b"{}"), [b'{"request_id": "order-43"}']))
        money_hold.begin(self.root, SHA)  # before the yes no order at all (point 2): the caller hears when to come again
        self.assertEqual((orders("order-44")[0], len(got)), (503, 1))

    def test_a_request_of_before_the_list(self):
        """Round 16, items 7 and 10. The list is read once for a page, when the whole request is in hand; and a new list counts as in force only when nobody is under way any more who was let in by the one before."""
        at_work, goes_on, got = threading.Event(), threading.Event(), []

        class Finance(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(self.path)
                at_work.set()
                goes_on.wait(10)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass
        behind = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Finance)
        threading.Thread(target=behind.serve_forever, daemon=True).start()
        front = Front({"finance": behind.server_port})
        self.addCleanup(lambda: (goes_on.set(), front.stop(), behind.shutdown(), behind.server_close()))
        asked, real = [], money_hold.refuses(self.root)
        front.refuses = lambda *a: asked.append(a) or real(*a)
        front.open()
        name = "fin-inv-" + "A" * 26
        o = NS(member="finance", boot="b", phase="OPEN", front=front, child=NS(poll=lambda: None), source=self.root, root=self.root, env={}, dispatch=lambda *a: {"held_invoices": money_hold.says(self.root)})
        install(o)
        front.refuses = lambda *a: asked.append(a) or real(*a)
        in_force = lambda: o.dispatch("/status", {"member": "finance", "boot": "discover"})["held_invoices"].get("in_force", True)

        def page(slowly=None):
            c = http.client.HTTPConnection("127.0.0.1", front.ports["finance"], timeout=10)
            self.addCleanup(c.close)
            c.putrequest("POST", f"/fin/v1/invoices/{name}/stripe-checkout")
            c.putheader("Content-Length", "2")
            c.endheaders()
            if slowly:
                slowly()
            c.send(b"{}")
            return c

        def names(who=NS()):
            return recovery_controller.hold_names(who, lambda **b: o.dispatch("/submit", {"member": "finance", "boot": "b", **b}), recovery_books.door({"pages": [{"invoice": name, "lost": False}]}), None)
        with patch.object(money_hold, "named", wraps=money_hold.named) as reads:
            first = page()
            at_work.wait(5)
            self.assertEqual((len(asked), reads.call_count), (1, 1))
        for _ in range(2):  # it is written down at once, and it is not in force yet
            with self.assertRaises(Refused) as no:
                names()
            self.assertTrue(owner_wire.lost(no.exception))
        self.assertEqual((money_hold.named(self.root)["names"], in_force()), ([name], False))
        goes_on.set()
        self.assertEqual(first.getresponse().status, 200)
        end = time.monotonic() + 5
        while not front.since(front.passed) and time.monotonic() < end:
            time.sleep(.01)
        names()
        self.assertTrue(in_force())
        money_hold.name(self.root, money_hold.NOTHING)  # the body takes its time, and the list comes meanwhile
        self.assertEqual((page(names).getresponse().status, len(got)), (409, 1))

    def test_who_was_told_is_written_down(self):
        """Item 40: first and last time; not a name that is none; so many at most; and he leaves the list with his page."""
        names = ["fin-inv-%026d" % n for n in range(5)]
        self.assertEqual(money_hold.says(self.root)["asked"], None)
        for at in (100, 200, 4000):
            money_hold.told(self.root, names[0], at)
        money_hold.told(self.root, names[1], 4100)
        money_hold.told(self.root, "fin-inv-x", 4100)
        self.assertEqual(money_hold.asked(self.root), {names[0]: [100, 4000], names[1]: [4100, 4100]})
        self.assertEqual(money_hold.says(self.root)["asked"], recovery_books.digest(sorted(names[:2])))
        with patch.object(money_hold, "MOST", 2):
            money_hold.told(self.root, names[2], 5000)
            self.assertNotIn(names[2], money_hold.asked(self.root))
        with patch.object(money_hold, "publish", side_effect=OSError(28, "x")):
            money_hold.told(self.root, names[2], 5000)
        refuses = money_hold.refuses(self.root)
        done = refuses("POST", f"/fin/v1/invoices/{names[0]}/stripe-checkout")
        self.assertEqual((done(503, b"x"), names[0] in money_hold.asked(self.root), done(200, b"y"), names[0] in money_hold.asked(self.root)), (b"x", True, b"y", False))
        money_hold.name(self.root, {**money_hold.NOTHING, "names": [names[3]]})
        refuses("GET", f"/fin/v1/invoices/{names[3]}/stripe-checkout")
        self.assertIn(names[3], money_hold.asked(self.root))
        # one read that failed says nothing about the list: it is read again; and if that does not help either it stays as it is, and only the new name is not in it (round 17, item 6)
        real, before = money_hold.read, money_hold.asked(self.root)
        for fails, wants in ((1, {*before, names[4]}), (9, {*before, names[4]})):
            left = [fails]

            def reads(path, *more):
                if str(path).endswith(money_hold.ASKED) and left[0]:
                    left[0] -= 1
                    raise OSError(24, "too many open files")
                return real(path, *more)
            with patch.object(money_hold, "read", reads):
                money_hold.told(self.root, names[4] if fails == 1 else names[2], 9000)
            self.assertEqual(set(money_hold.asked(self.root)), wants)
        for broken in (b"{", b"[]", b'{"a":1}', b'{"a":[1]}'):
            (self.root / money_hold.ASKED).write_bytes(broken)
            self.assertEqual((money_hold.asked(self.root), money_hold.says(self.root)["asked"]), (None, money_hold.UNREAD))

    def test_only_plain_addresses_come_in(self):
        """Item 27: the rule at the door and the router of the application read the same text, or nobody reads it."""
        from cold_front import plain
        page = "/fin/v1/invoices/fin-inv-" + "A" * 26 + "/stripe-checkout"
        for good in (page, page + "?x=1", page + "?q=%2F%23;..//", "/health", "/", "/seo/v1/tenants/a%20b", "/x/a.b-c_d~e:f@g", "/x%2Dy"):
            self.assertTrue(plain(good), good)
        for bad in (page + "#x", page + "?a#b", "/" + page, page.replace("/v1/", "/v1//"), page.replace("/v1/", "/v1/./"), page.replace("/v1/", "/v1/x/../"), page + "/..", page + ";x", page + "%23", page + "%3Fx", page + "%3B", page.replace("/v1/", "/v1%2F"),
                    page.replace("/v1/", "/v1/%2E/"), page + "%2523", page + "%00", page + "%0A", page + "\\", page + "%5C", page + "%C3%A9", page + "\t", page + " ", "http://x" + page, "*", ""):
            self.assertFalse(plain(bad), bad)

    def test_the_door_itself_answers_400(self):
        front, back = Front({}), []
        front.opened, front.refuses = True, lambda m, p: back.append(p) or (409, money_hold.PLEASE)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), front.handler(("127.0.0.1", 9)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        said = []
        for path in ("/fin/v1/invoices/x/stripe-checkout#x", "/fin/v1/invoices/x/stripe-checkout"):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            c.putrequest("POST", path)
            c.endheaders()
            said.append(c.getresponse().status)
            c.close()
        self.assertEqual((said, back), ([400, 409], ["/fin/v1/invoices/x/stripe-checkout"]))

    def test_every_route_that_asks_for_the_money_of_one_invoice(self):
        """Read in Finance's code: the address of a page leaves it by these two routes, and none of the five programs writes to a client about an invoice that is open."""
        api = (_runtime_path.REPOSITORY / "services/finance-py/src/api.py").read_text()
        self.assertEqual(re.findall(r'@app\.(\w+)\("(/fin/v1/invoices/\{invoice_id\}[^"]*)"', api), [
            ("get", "/fin/v1/invoices/{invoice_id}/status"), ("get", "/fin/v1/invoices/{invoice_id}"), ("post", "/fin/v1/invoices/{invoice_id}/decision"), ("post", "/fin/v1/invoices/{invoice_id}/void"),
            ("post", "/fin/v1/invoices/{invoice_id}/stripe-checkout"), ("get", "/fin/v1/invoices/{invoice_id}/stripe-checkout"), ("get", "/fin/v1/invoices/{invoice_id}/compliance-hold"), ("post", "/fin/v1/invoices/{invoice_id}/compliance-hold/release")])
        self.assertEqual(set(re.findall(r"svc\.(\w*checkout\w*)\(", api)), {"stripe_checkout", "get_stripe_checkout"})
        books = (_runtime_path.REPOSITORY / "services/finance-py/src/svc_books.py").read_text()
        self.assertIn('iid = rid("inv", principal, request_id)', books)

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
        o = NS(member=member, boot="b", phase=phase, front=NS(opened=phase == "OPEN", refuses=None, passed=0, since=lambda mark: True), child=NS(poll=lambda: None), source=root, root=root, env={"FIN_STRIPE_LIVE": live}, dispatch=lambda p, b: {"old": True})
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

    def test_each_client_is_asked_about_once_and_no_answer_drops_another(self):
        """Item 83. business() of the recovery and the reading of the owner, for 1, 2, 3, 25 and 1,000 clients whose paid invoices alternate; the answers are larger than an owner keeps at once."""
        o, asked = self.owner("legal", phase="VERIFIED_CLOSED"), []

        def native(o, key):
            asked.append(key)
            if key == "audits":
                return b"[]"
            return canonical({"acceptance_id": key.split(":")[1], "doc_id": "d", "version": "1", "doc_sha256": SHA, "evidence_sufficient": True, "basis_in_force": True, "x": "x" * (20000 if clients == 1000 else 1)})
        seo = self.owner("seo", phase="VERIFIED_CLOSED")
        co = NS(clients={"legal": NS(call=lambda p, b: o.dispatch(p, b)), "seo": NS(call=lambda p, b: seo.dispatch(p, b))}, doc={"boots": {"legal": "b", "seo": "b"}})
        with patch.object(recovery_owner, "native", native), patch.object(recovery_controller.time, "sleep", lambda n: None):
            for clients in (1, 2, 3, 25, 1000):
                asked.clear()
                o = self.owner("legal", phase="VERIFIED_CLOSED")
                refs = {"fin-inv-%05d" % n: {"acceptance_id": "acc-%d" % (n % clients), "doc_id": "d", "version": "1", "doc_sha256": SHA} for n in range(3 * clients)}
                got = recovery_controller.business(co, NS(acceptances=lambda: refs))
                self.assertEqual((got["acceptances"], got["to_look_at"], len(asked)), (3 * clients, [], clients + ("audits" in asked)))
            # and whoever asks about one, another and the first again, hears the same three times
            self.assertEqual([self.read(o, "acceptance:" + a, 0)["acceptance_id"] for a in ("one", "two", "one")], ["one", "two", "one"])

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
        end = {"log_end": "1-" + hashlib.sha256(b"{}").hexdigest(), "names_sha256": recovery_books.digest(money_hold.NOTHING)}

        def money(o, action, **more):
            return o.dispatch("/submit", {"member": "finance", "boot": "b", "action": action, "report_sha256": SHA, **(end if action == "money-yes" else {}), **more})
        o = self.owner(phase="VERIFIED_CLOSED")
        (o.source / "fin_log.jsonl").write_bytes(b"{}\n")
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
        for log in (b"", b"{ }\n", b'{}\n{"data": {"ops": [["journal", {}]]}}\n'):  # put back, another one, something was booked since
            (o.source / "fin_log.jsonl").write_bytes(log)
            with self.assertRaisesRegex(Refused, "changed since that check"):
                money(o, "money-yes")
            self.assertTrue(o.front.refuses("POST", "/fin/v1/invoices"))
        (o.source / "fin_log.jsonl").write_bytes(b'{}\n{"data": {"ops": [["put", {}]]}}\n{"cut')
        self.assertEqual([money(o, "money-yes") for _ in range(2)], [{"held": False}] * 2)
        with self.assertRaisesRegex(Refused, "no money hold"):
            money(o, "money-yes", report_sha256=OTHER)
        for member in ("legal", "seo"):
            self.assertIsNone(self.owner(member).front.refuses)

    def test_the_list_of_held_invoices(self):
        """Whole or not at all, in every phase in which it can come; and a yes names the list that stands."""
        o = self.owner(phase="VERIFIED_CLOSED")
        (o.source / "fin_log.jsonl").write_bytes(b'{"data":{}}\n')
        names = ["fin-inv-%026d" % n for n in range(120)]

        def tell(which, /, **more):
            return recovery_controller.hold_names(NS(), lambda **body: o.dispatch("/submit", {"member": "finance", "boot": "b", **body, **more}), recovery_books.door(rows(which)), recovery_books.end_of(b'{"data":{}}\n'))

        def rows(which):
            return {"pages": [{"invoice": n, "lost": n == names[7], "page": "cs_7", "client": None, "cents": 5} for n in which], "released": []}
        whole = recovery_books.door(rows(names))
        self.assertEqual(money_hold.says(o.root), {"sha256": recovery_books.digest(money_hold.NOTHING), "count": 0, "all": False, "turn": 0, "asked": None})
        self.assertEqual(tell(names), recovery_books.digest(whole))
        self.assertEqual((money_hold.named(o.root), money_hold.says(o.root)["count"], whole["all"]), (whole, 120, True))
        for wrong in ({"sha256": SHA}, {"part": 1}, {"text": "[]"}, {"text": ["x"]}, {"text": ""}, {"more": 1}, {"parts": 401}, {"boot": "c"}):
            with self.assertRaises(Refused):
                tell(names[:3], **wrong)
        for form in (b"{}", b"[]", recovery_books.json.dumps({**whole, "all": 1}).encode(), recovery_books.json.dumps({**whole, "free": "x"}).encode(), recovery_books.json.dumps({**whole, "names": [1]}).encode()):  # whole, and of another form
            with self.assertRaisesRegex(Refused, "is not whole"):
                o.dispatch("/submit", {"member": "finance", "boot": "b", "action": "money-names", "sender": "s", "number": 1, "sha256": hashlib.sha256(form).hexdigest(), "part": 0, "parts": 1, "text": form.decode()})
        self.assertEqual(money_hold.named(o.root), whole)
        o.dispatch("/submit", {"member": "finance", "boot": "b", "action": "money-hold", "report_sha256": SHA})
        o.phase, o.front.opened = "OPEN", True
        yes = {"member": "finance", "boot": "b", "action": "money-yes", "report_sha256": SHA, "log_end": "1-" + hashlib.sha256(b'{"data":{}}').hexdigest()}
        with self.assertRaisesRegex(Refused, "held invoices is another one"):
            o.dispatch("/submit", {**yes, "names_sha256": recovery_books.digest(recovery_books.door(rows(names[:2])))})
        tell(names[:3])
        self.assertEqual(o.dispatch("/submit", {**yes, "names_sha256": recovery_books.digest(recovery_books.door(rows(names[:3])))}), {"held": False})
        self.assertEqual([o.front.refuses("POST", "/fin/v1/invoices/" + n + "/stripe-checkout") for n in names[2:4]], [(409, money_hold.PLEASE), False])
        # the list that opens the door is made of what stood in the log to a line; an invoice made after that is not in it
        log = o.source / "fin_log.jsonl"
        invoice = lambda n: canonical({"data": {"ops": [["put", {"coll": "invoices", "id": n, "rec": {}}]]}}) + b"\n"
        log.write_bytes(invoice(names[0]))
        opens = lambda which, end: recovery_controller.hold_names(NS(), lambda **body: o.dispatch("/submit", {"member": "finance", "boot": "b", **body}), recovery_books.door(rows(which)), end)
        end, stood = recovery_books.end_of(log.read_bytes()), money_hold.named(o.root)
        log.write_bytes(invoice(names[0]) * 2 + invoice(names[1]))
        with self.assertRaisesRegex(Refused, advice.ORDERED_SINCE):
            opens(names[:2], end)
        self.assertEqual(money_hold.named(o.root), stood)
        opens(names[:2], recovery_books.end_of(log.read_bytes()))
        self.assertEqual(money_hold.named(o.root)["names"], names[:2])
        opens(names[:2], end)  # it stands already: an answer was lost
        for member in ("legal", "seo"):
            with self.assertRaises(Refused):
                self.owner(member).dispatch("/submit", {"member": member, "boot": "b", "action": "money-names", "sender": "s", "number": 1, "sha256": SHA, "part": 0, "parts": 1, "text": "{}"})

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
        self.ways, self.pages, self.listed = [], [], None
        self.said, self.missing, self.disagree, self.asked, self.readings = [], [], [], [], []
        (root / "recovery-selection.json").write_bytes(canonical({"scope": {"account": "acct_x", "mode": "TEST", "accepted": "none"}}))
        (root / "recovery-service-result.json").write_bytes(b"{}")
        self.holds, self.log = True, "1-a"  # what Finance says; its log to the last line
        self.c = NS(root=root, stripe_key="k", front=NS(opened=True), control_lock=threading.RLock(), doc={"boots": {"finance": "b"}}, clients={"finance": NS(call=self.finance)})
        self.me = NS(call=lambda p, b: json.loads(canonical(after_recovery.control(self.c, p, b))))
        recovery_controller.keep_report(root, {**self.report(), "business": {"to_look_at": [1]}})

        def judged(co, port, scope, sample, clock, accepted, until, named, before):
            self.asked.append((accepted, until))
            self.before = before
            self.readings.append(sample)
            if self.missing is None:
                raise recovery_books.Refused("the lists of Stripe do not add up to its balance")
            word = {p["page"]: p.get("settled") for p in (before or {}).get("pages", ())}  # as the real one: a word of a person comes from the report of before
            pages = {"pages": [{**p, "settled": p.get("settled") or word.get(p["page"])} for p in self.pages]}
            return NS(end=self.log, kept=release.kept(self.finance_log)), {**self.report(until), **pages, **{k: (before or {}).get(k, {}) if self.pages else {} for k in ("stay_held", "let_go")}, **recovery_books.still_released(before or {}, self.pages)}
        self.finance_log, self.people, self.door = b"", {}, money_hold.NOTHING
        self.enterContext(patch.object(recovery_controller, "judged", judged))
        self.enterContext(patch.object(recovery_controller, "observation", lambda co, member, key, sample: self.finance_log if key == "finance-log" else self.people))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *_: None))

    def finance(self, path, body):
        if path == "/status":
            return {"new_money_held": self.holds, "held_invoices": {"sha256": recovery_books.digest(self.door), "turn": self.door["turn"]}}
        if body["action"] == "money-names":
            self.coming = (self.coming if body["part"] else "") + body["text"]  # in parts, as the wire takes it
            if body["part"] < body["parts"] - 1:
                return {"named": None}
            listed = json.loads(self.coming)
            if not money_hold.only_shuts(self.door, listed):  # as the real one (recovery_owner.names)
                self.door = money_hold.joined(self.door, listed)
                if recovery_books.touched(self.finance_log, body.get("read_to")) != {"made": set(), "money": set(), "nobody": False}:
                    raise Refused(advice.ORDERED_SINCE)
            self.door = listed
            self.listed = self.door["names"]
            return {"named": body["sha256"]}
        if self.holds and body["log_end"] != self.log:
            raise Refused("the books of Finance have changed since that check; recovery check again")
        self.said.append(body)
        self.holds = False
        return {"held": False}

    def report(self, until="day 1"):
        return {"account": "acct_x", "mode": "TEST", "books_until": until, "missing": self.missing, "disagree": self.disagree, "on_its_way": self.ways, "pages": self.pages, "log_end": recovery_books.end_of(getattr(self, "finance_log", b"")), "long": "x\"" * 22000, "compared_at": 1900000000}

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
        self.assertEqual(self.said, [{"member": "finance", "boot": "b", "action": "money-yes", "report_sha256": got["yes_to"], "log_end": "1-a", "names_sha256": recovery_books.digest(money_hold.NOTHING)}])
        self.assertEqual((after_recovery.notices(self.c), ask(self.me, ["report"])["held"]), ([], False))
        self.assertEqual(self.check()["next"], "new money is not held. nothing is to be done. last compared 2030-03-17 17:46 UTC")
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
        self.c.clients["finance"].call = lambda p, b: slow(p, b) if p == "/submit" else {"new_money_held": True}
        self.assertEqual(ask(self.me, ["yes", yes]), {"held": False})

    def test_a_check_is_a_word_about_one_finance_and_one_log(self):
        """R42-SPL-2: Finance's volume was put back within the hour, and the check of before freed new money. Nobody clears the check here."""
        for change in (lambda: self.c.doc["boots"].update(finance="c"), lambda: setattr(self, "log", "2-b")):
            yes = self.check()["yes_to"]
            change()
            with self.assertRaisesRegex(Refused, "since that check; recovery check again"):
                ask(self.me, ["yes", yes])
            self.assertEqual((self.said, self.holds), ([], True))
        self.assertEqual(ask(self.me, ["yes", self.check()["yes_to"]]), {"held": False})

    def test_a_check_during_the_daily_comparison_follows_it(self):
        """R42-SPL-3: it began nothing, and an earlier result was given out as its own."""
        yes = self.check()["yes_to"]
        ask(self.me, ["yes", yes])
        go, real, began = threading.Event(), recovery_controller.judged, []

        def slow(*a):
            began.append(1)
            if len(began) == 1:
                go.wait(20)
            return real(*a)
        with patch.object(recovery_controller, "judged", slow):
            after_recovery.watch(self.c, int(time.time()) + after_recovery.DAY + 5)
            self.assertEqual([after_recovery.control(self.c, "/submit", {"kind": "recovery_check"}) for _ in range(2)], [{"state": "RUNNING"}] * 2)
            self.missing = [{"id": "x", "cents": 1}]
            threading.Timer(.2, go.set).start()
            got = ask(self.me, ["check"], sleep=lambda _: time.sleep(.01))
        self.assertEqual((len(began), got["check"]["state"], got["check"]["missing"]), (2, "COMPARED", 1))

    def test_a_yes_whose_answer_was_lost(self):
        """R42-SPL-4: Finance's disk hangs, the person hears a no, and the yes takes effect later. Report and mail say what Finance says."""
        yes = self.check()["yes_to"]

        def hangs(path, body):
            if path == "/status":
                return {"new_money_held": self.holds}
            raise after_recovery.NoAnswer("timeout")
        self.c.clients["finance"].call = hangs
        with patch.object(after_recovery, "again", lambda question, seconds=30: question()):
            with self.assertRaisesRegex(Refused, "may still take effect"):
                ask(self.me, ["yes", yes])
            told = lambda: [(n["word"], n["limit"]) for n in after_recovery.notices(self.c, {"finance": {"new_money_held": self.holds}})]  # noqa: E731
            self.assertEqual((ask(self.me, ["report"])["held"], told()), (True, [("NEW_MONEY_IS_HELD", 0)]))
            self.holds = False  # now it did it
            asked = (self.c.root / after_recovery.ASKED).read_bytes()
            self.c.clients["finance"].call = lambda p, b: {"new_money_held": False} if p == "/status" else (_ for _ in ()).throw(Refused("no money hold"))  # it was another yes, or none
            self.assertEqual(told(), [("NEW_MONEY_IS_HELD", 2)])
            for by in ("mail", "report"):
                (self.c.root / after_recovery.YES).unlink(missing_ok=True)
                self.c.clients["finance"].call = hangs if by == "mail" else self.finance
                self.assertEqual(told() if by == "mail" else ask(self.me, ["report"])["held"], [] if by == "mail" else False)
                self.assertEqual(json.loads((self.c.root / after_recovery.YES).read_bytes()), {k: json.loads(asked)[k] for k in ("yes_to", "at")})
        self.assertEqual(self.said[-1]["report_sha256"], yes)
        self.assertEqual((ask(self.me, ["report"])["held"], ask(self.me, ["yes", yes])), (False, {"held": False}))
        after_recovery.watch(self.c, int(time.time()) + after_recovery.DAY + 5)  # and the daily comparison begins
        self.c.check_worker.join()
        self.assertGreater(after_recovery.watching(self.c.root)["compared"], 0)

    def test_finance_holds_nothing_and_nobody_said_yes(self):
        self.holds = False
        self.assertEqual([n["limit"] for n in after_recovery.notices(self.c, {"finance": {"new_money_held": False}})], [2])
        got = self.check()
        self.assertIn("ALTHOUGH NOBODY SAID YES", got["next"])
        self.assertEqual((ask(self.me, ["yes", got["yes_to"]]), self.said), ({"held": False}, []))
        self.assertEqual(after_recovery.notices(self.c, {"finance": {"new_money_held": False}}), [])

    def test_finance_does_not_answer(self):
        self.c.clients["finance"].call = lambda p, b: (_ for _ in ()).throw(after_recovery.NoAnswer("x"))
        got = ask(self.me, ["report"])
        self.assertEqual((got["held"], got["next"].startswith(after_recovery.NO_ANSWER)), (True, True))
        self.assertEqual([n["limit"] for n in after_recovery.notices(self.c, {})], [0])

    def test_a_report_that_cannot_be_read_stops_no_mail(self):
        """R42-BLA-5."""
        for raw in (b"{", b"{}", b"[]", None, "away"):
            for name in recovery_controller.REPORTS:
                path = self.c.root / name
                path.unlink(missing_ok=True)
                path.symlink_to("nowhere") if raw is None else raw == "away" or path.write_bytes(raw)
            for key, limit in (("k", 0), (None, 1)):
                self.c.stripe_key = key
                self.assertEqual([(n["word"], n["what"], n["limit"]) for n in after_recovery.notices(self.c)], [("NEW_MONEY_IS_HELD", None, limit)], raw)
                self.assertEqual([(n["word"], n["used"]) for n in after_recovery.notices(self.c, {"finance": {"held_invoices": {"count": 2, "sha256": SHA}}})][1:], [("INVOICES_ARE_HELD", 2)], raw)
        for limit, wants in ((0, "cannot be read"), (1, "BACKUP_RECOVERY_STRIPE_KEY"), (2, "although nobody said yes")):
            told, n = [], {"word": "NEW_MONEY_IS_HELD", "member": "finance", "what": None, "used": 0, "limit": limit}
            schedule_state.notices([n])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**n, "since": 1})
            self.assertIn(wants, " ".join(told))

    def breaks(self, *names, how=b"{"):
        for name in names:
            path = self.c.root / name
            path.unlink() if how is None else path.write_bytes(how)

    def test_the_report_is_kept_twice(self):
        """Item 95. One copy is torn or gone: the other one counts, and the next comparison writes both. A kill between the two leaves the new one, or the old one, never none."""
        lost = {"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 120000, "lost": True, "made": "d"}
        self.pages = [lost]
        first, second = recovery_controller.REPORTS
        for how in (b"{", b"", b"{}", None):
            for name in (first, second):
                self.check()
                self.breaks(name, how=how)
                got = ask(self.me, ["report"])
                self.assertEqual((got["report"]["pages"], got["next"]), ([{**lost, "settled": None}], advice.ONE_COPY), (name, how))
                self.asked.clear()
                self.check()
                self.assertEqual((self.asked, len({(self.c.root / n).read_bytes() for n in (first, second)})), ([("show", "day 1")], 1))
        old, new = after_recovery.report(self.c.root), {**after_recovery.report(self.c.root), "pages": []}
        for torn in (None, first, second):
            for cut in range(3):
                recovery_controller.keep_report(self.c.root, old)
                if torn:
                    self.breaks(torn)
                written, publish = [], recovery_controller.publish

                def dies(path, raw):
                    if len(written) == cut:
                        raise OSError("killed")
                    written.append(path.name)
                    publish(path, raw)
                with patch.object(recovery_controller, "publish", dies), contextlib.suppress(OSError):
                    recovery_controller.keep_report(self.c.root, new)
                self.assertEqual(twice.good(after_recovery.copies_of_the_report(self.c.root))[0], new if first in written else old, (torn, cut))

    def test_one_copy_frees_nothing(self):
        """Item 107. The first copy is torn, and the second may be from before the last word: what is released, settled or let go in it is held, no command works on it, it is told, and after the yes the look compares at once.
        Item 113: it stays held after that comparison too, until a person says it again, for he may have taken it back between the two copies."""
        name = {x: "fin-inv-" + x * 26 for x in "ANM"}
        self.pages = [{"invoice": name["A"], "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d", "created": 1_000}]
        self.check()
        self.books(N=("acme", "1200.00", "issued"), M=("other", "5.00", "issued"))
        self.finance_log = b"".join(line.replace(b'{"data"', b'{"at":"2026-12-01T00:00:00Z","data"') + b"\n" for line in self.finance_log.splitlines())

        def says(*words):
            self.word(*words, self.word(*words)["sha256"])
        now, look = self.after_the_yes()
        says("settled", "pi_A")
        got = ask(self.me, ["report"])["report"]
        self.assertEqual(got["held_by_client"], {"acme": [{"invoice": name["N"], "cents": 120000}], "other": [{"invoice": name["M"], "cents": 500}]})
        says("release", name["N"])
        free = (self.door["all"], sorted(self.door["names"]))
        self.assertEqual(free, (False, [name["A"], name["M"]]))
        for bad in recovery_controller.REPORTS:
            self.breaks(bad)
            after_recovery.names_stand(self.c)
            self.assertEqual((self.door["all"], self.door["free"], sorted(self.door["names"])), (True, [], [name["A"], name["M"], name["N"]]))
            for words in (("release", name["M"]), ("settled-undo", "pi_A")):
                with self.assertRaisesRegex(Refused, "one of the two copies"):
                    self.word(*words)
            told = after_recovery.notices(self.c)
            self.assertIn((after_recovery.ONE_COPY, "coordinator"), [(n["word"], n["member"]) for n in told])
            schedule_state.notices(told)
            self.c.check_worker.join()  # the word of before has just ended
            look(now + 60)
            got = ask(self.me, ["report"])
            self.assertEqual((self.door["all"], self.door["free"], sorted(self.door["names"]), after_recovery.whole(self.c.root)), (True, [], [name["A"], name["M"], name["N"]], True))
            self.assertEqual((got["report"]["released"], got["report"]["let_go"], got["report"]["pages"][0]["settled"], got["next"].startswith(advice.MADE_ANEW)), ([], {}, None, True))
            self.assertNotIn(after_recovery.ONE_COPY, [n["word"] for n in after_recovery.notices(self.c)])
            says("settled", "pi_A")
            says("release", name["N"])
            self.assertEqual((self.door["all"], sorted(self.door["names"])), free)

    def test_one_copy_and_a_release_in_the_general_hold(self):
        """Items 107 and 113, checker 16. All new money is held for a lost payment, and one invoice was released. With one copy that release is gone at once, and after a comparison too; so is what rested, and who asked is not written over the one good copy."""
        name = {x: "fin-inv-" + x * 26 for x in "AN"}
        self.pages = [{"invoice": name["A"], "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d", "created": 1_000}]
        self.check()
        self.books(N=("acme", "1200.00", "issued"))
        shown = self.word("release", name["N"])
        self.word("release", name["N"], shown["sha256"])
        self.assertEqual((self.door["all"], self.door["free"]), (True, [name["N"]]))
        self.breaks(recovery_controller.REPORTS[0])
        after_recovery.name_them(self.c)
        self.assertFalse(after_recovery.whole(self.c.root))
        for _ in range(2):
            after_recovery.names_stand(self.c)
            got = after_recovery.report(self.c.root)
            self.assertEqual((self.door["all"], self.door["free"], got["released"], got["released_for"]), (True, [], [], {}))
            self.check()
        entry = {"for": ["cs_X"], "client": "acme", "cents": 1, "rests": True}
        recovery_controller.keep_report(self.c.root, {**after_recovery.report(self.c.root), "stay_held": {name["N"]: entry}, "let_go": {name["N"]: ["cs_Y"]}})
        self.breaks(recovery_controller.REPORTS[1])
        self.assertEqual(after_recovery.report(self.c.root)["stay_held"], {name["N"]: {**entry, "for": ["cs_X", "cs_Y"], "rests": False}})

    def test_the_volume_of_the_coordinator_is_older_than_the_door(self):
        """Item 121. A word was taken back; then the coordinator is deployed on its volume of a minute before, whose report still has the word. The door has the later list: all is held until a new comparison, and the word is gone.
        If it is Finance that was put back to a volume without a list, the report is the later one, and its words stay."""
        name = "fin-inv-" + "A" * 26
        look, others = (lambda me: ({"sha256": recovery_books.digest(me.door), "turn": me.door["turn"]},)), (lambda me: ())
        for undone, wants, says in ((True, True, look), (True, True, others), (False, False, look), (False, False, others)):
            self.c.door_known = True
            self.pages = [{"invoice": name, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 1, "lost": True, "made": "d", "created": 1_000}]
            self.check()
            if after_recovery.report(self.c.root)["pages"][0].get("settled"):  # of the one before
                self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
            self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
            before = {n: (self.c.root / n).read_bytes() for n in recovery_controller.REPORTS}
            if undone:
                self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
                self.assertTrue(self.door["all"])
            else:
                self.door = money_hold.NOTHING
            for n, raw in before.items():
                (self.c.root / n).write_bytes(raw)
            self.c.door_known = False  # another program
            for _ in range(2):
                after_recovery.names_stand(self.c, *says(self))
                self.assertEqual((self.door["all"], after_recovery.whole(self.c.root), after_recovery.ONE_COPY in [n["word"] for n in after_recovery.notices(self.c)]), (wants, not wants, wants))
            self.check()
            self.assertEqual((self.door["all"], after_recovery.report(self.c.root)["pages"][0]["settled"] is None), (wants, wants))

    def test_which_of_two_lists_is_the_later_one(self):
        """Round 17, items 15 and 16. The number of a list only rises, also when the report is made anew; the same number with another list is no earlier one; and a clock that was a year ahead once keeps nothing shut."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 1, "lost": True, "made": "d", "created": 1_000}]
        files = lambda: {n: (self.c.root / n).read_bytes() for n in recovery_controller.REPORTS}

        def back(kept):
            for n, raw in kept.items():
                (self.c.root / n).write_bytes(raw)
            self.c.door_known = False  # another program

        def gone():
            for n in recovery_controller.REPORTS:
                self.breaks(n)
            self.c.door_known = False
        self.check()
        for _ in range(5):  # many lists, each with its number
            for what in ("settled", "settled-undo"):
                self.word(what, "pi_A", self.word(what, "pi_A")["sha256"])
        self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        older = files()
        gone()
        after_recovery.compare_now(self.c)
        self.assertTrue(self.door["all"])
        back(older)
        after_recovery.names_stand(self.c)
        self.assertEqual((self.door["all"], after_recovery.whole(self.c.root)), (True, False))
        # the same number and another list: which one is later nobody knows
        self.check()
        self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        self.door = {**money_hold.NOTHING, "all": True, "turn": self.door["turn"]}
        self.c.door_known = False
        after_recovery.names_stand(self.c)
        self.assertEqual((self.door["all"], after_recovery.whole(self.c.root)), (True, False))
        # the clock was ahead when a list was made, and is right again: the door has the higher number
        real = time.time
        self.check()
        with patch.object(recovery_controller.time, "time", lambda: real() + 366 * 86400):
            self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        high = self.door["turn"]
        self.assertGreater(high, (real() + 365 * 86400) * 1000)
        gone()
        after_recovery.compare_now(self.c)
        self.assertEqual((self.door["turn"], self.door["all"]), (high + 1, True))
        self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        self.assertEqual((self.door["turn"] > high + 1, self.door["all"]), (True, False))
        self.c.door_known = False
        after_recovery.names_stand(self.c)
        self.assertEqual((self.door["all"], after_recovery.whole(self.c.root)), (False, True))

    def test_neither_copy_can_be_read_after_a_start(self):
        """Item 125. The coordinator has just begun and has no report: a comparison is the only thing that makes one, so the question to the door must not end it. All is held after it."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 1, "lost": True, "made": "d", "created": 1_000}]
        self.check()
        self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        for n in recovery_controller.REPORTS:
            self.breaks(n)
        self.c.door_known = False
        with self.assertRaisesRegex(Refused, "none of its two copies"):
            after_recovery.report(self.c.root)
        after_recovery.compare_now(self.c)
        got = after_recovery.report(self.c.root)
        self.assertEqual((bool(got["pages"][0].get("settled")), self.c.door_known, self.door["all"]), (False, True, True))

    def test_the_door_does_not_answer_the_first_question(self):
        """Item 124. Nothing was put back; the coordinator has just begun, and Finance does not answer once. Neither a comparison nor a word changes the report, and with the answer the words of a person stand."""
        self.pages = [{"invoice": "fin-inv-" + x * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_" + x, "payment": "pi_" + x, "client": None, "cents": 1, "lost": True, "made": "d", "created": 1_000} for x in "AB"]
        self.check()
        for x in "AB":
            self.word("settled", "pi_" + x, self.word("settled", "pi_" + x)["sha256"])
        kept = {n: (self.c.root / n).read_bytes() for n in recovery_controller.REPORTS}
        real, self.c.door_known = self.c.clients["finance"].call, False
        self.pages = self.pages[:1]  # what a comparison would find now: the door's list is another one than it would make

        def deaf(path, body):
            if path == "/status":
                raise OSError("away")
            return real(path, body)
        self.c.clients["finance"].call = deaf
        with patch.object(after_recovery, "again", lambda ask, *seconds: ask()):
            with self.assertRaisesRegex(Refused, after_recovery.DOOR_SILENT):
                after_recovery.compare_now(self.c)
            with self.assertRaisesRegex(Refused, after_recovery.DOOR_SILENT):
                self.word("settled-undo", "pi_A")
        self.assertEqual(({n: (self.c.root / n).read_bytes() for n in kept}, self.c.door_known), (kept, False))
        lost = iter((NoAnswer("TimeoutError"),))

        def once(path, body):
            for exc in lost:
                raise exc
            return real(path, body)
        self.c.clients["finance"].call = once  # asked again by itself
        after_recovery.compare_now(self.c)
        got = after_recovery.report(self.c.root)
        self.assertEqual((bool(got["pages"][0]["settled"]), got.get("made_anew"), self.door["all"]), (True, None, False))
        # Finance cannot read its own list: that says nothing against this volume
        self.c.door_known, self.c.clients["finance"].call = False, lambda path, body: {"held_invoices": None} if path == "/status" else real(path, body)
        asks = after_recovery.again
        with patch.object(after_recovery, "again", lambda ask, *seconds: asks(ask, .1)):
            after_recovery.names_stand(self.c)
        self.assertEqual((after_recovery.whole(self.c.root), self.door["all"]), (False, True))  # round 18: unknown is not none
        after_recovery.compare_now(self.c)
        self.assertTrue(after_recovery.whole(self.c.root))
        # the door has another list, and only the second copy can be read: that one is never put aside
        self.breaks(recovery_controller.REPORTS[0])
        self.c.door_known, self.c.clients["finance"].call = False, real
        after_recovery.names_stand(self.c)
        self.assertEqual([p["page"] for p in after_recovery.report(self.c.root)["pages"]], ["cs_A"])

    def test_an_order_between_the_word_and_the_list(self):
        """Round 16, item 8. Ordered after Finance's log was read and before the door had the list: held by its name as well, and named. If the list or the second reading comes late, the look does it."""
        name = {x: "fin-inv-" + x * 26 for x in "ANM"}
        self.pages = [{"invoice": name["A"], "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1_000}]

        def ordered(*which):
            self.books(**{x: ("acme", "1.00", "issued") for x in which})
            self.finance_log = b"".join(line.replace(b'{"data"', b'{"at":"2026-12-01T00:00:00Z","data"') + b"\n" for line in self.finance_log.splitlines())
        real, away, between = self.c.clients["finance"].call, [], []

        def call(path, body):
            if away and body.get("action") == "money-names":
                raise Refused("the list of held invoices is not whole")
            if body.get("action") == "money-names" and between and after_recovery.report(self.c.root).get("look_again"):  # the list of the word, and not that of its comparison
                ordered(*between)
            return real(path, body)
        self.c.clients["finance"].call = call
        for late in (False, True):
            ordered("N")
            self.check()
            sha = self.word("settled", "pi_A")["sha256"]
            away[:], between[:] = [1] if late else [], ["N", "M"]
            said = self.word("settled", "pi_A", sha)
            if late:
                self.assertEqual(said["state"], "NOT_IN_FORCE_YET")
                away.clear()
                after_recovery.at_the_look(self.c, {})
                self.c.check_worker.join(5)
            else:
                self.assertEqual((said["state"], [i["invoice"] for i in said["held_too"]], said["next"]), ("DONE", [name["M"]], advice.HELD_TOO))
            between.clear()
            got = after_recovery.report(self.c.root)
            self.assertEqual((sorted(got["stay_held"]), "look_again" in got, sorted(self.door["names"])), ([name["M"], name["N"]], False, sorted(name.values())))
            self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
        # the second reading fails: the door stays shut for all until it has been done, and that is what he hears
        sha = self.word("settled", "pi_A")["sha256"]
        with patch.object(release, "came_between", side_effect=OSError(28, "full")):
            self.assertEqual({k: v for k, v in self.word("settled", "pi_A", sha).items() if k in ("state", "next")}, {"state": "IN_FORCE", "next": advice.IN_FORCE})
        self.assertTrue(self.door["all"])
        self.assertEqual((self.word("settled", "pi_A", sha)["state"], "look_again" in after_recovery.report(self.c.root), self.door["all"]), ("DONE", False, False))

    def lost(self, *which):
        self.pages = [{"invoice": "fin-inv-" + x * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_" + x, "payment": "pi_" + x, "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1_000} for x in which]

    def orders(self, *which):
        self.books(**{x: ("acme", "1.00", "issued") for x in which})
        self.finance_log = b"".join(line.replace(b'{"data"', b'{"at":"2026-12-01T00:00:00Z","data"') + b"\n" for line in self.finance_log.splitlines())

    def looks(self):
        """The look, until nothing is left to be done."""
        for _ in range(4):
            after_recovery.at_the_look(self.c, {"sha256": recovery_books.digest(self.door), "turn": self.door["turn"]})
            if getattr(self.c, "check_worker", None):
                self.c.check_worker.join(5)

    def test_the_door_opens_last(self):
        """Round 17, item 1. A word ``settled`` is broken off at each step in turn, and at each the program ends or goes on: whenever the door is open for all, what was ordered in between is held by its name. And the word is never lost (item 14)."""
        name, seen, words = {x: "fin-inv-" + x * 26 for x in "ANM"}, set(), []
        self.lost("A")
        keep, real = recovery_controller.keep_report, self.c.clients["finance"].call
        for ends in (False, True):
            for step in range(16):
                self.orders("N")
                self.check()
                sha, count = self.word("settled", "pi_A")["sha256"], [0]

                def breaks(what):
                    count[0] += 1
                    if count[0] - 1 == step:
                        seen.add((ends, what))
                        raise Refused("broken off")

                def call(path, body):
                    if body.get("action") != "money-names":
                        return real(path, body)
                    breaks("before the list")
                    said = real(path, body)
                    self.assertTrue(self.door["all"] or name["M"] in self.door["names"])
                    breaks("after the list")
                    return said

                def kept(root, report, *above):
                    self.orders("N", "M")  # after the reading that he was shown
                    breaks("before the report")
                    said = keep(root, report, *above)
                    breaks("after the report")
                    return said
                self.c.clients["finance"].call = call
                with patch.object(recovery_controller, "keep_report", kept):
                    self.word_or_not("settled", "pi_A", sha)
                self.c.clients["finance"].call = real
                self.assertTrue(self.door["all"] or name["M"] in self.door["names"])
                if ends:
                    self.c.door_known = False
                self.looks()
                got = after_recovery.report(self.c.root)
                said = bool(got["pages"][0].get("settled"))
                words.append(said)
                self.assertEqual((bool(got["pages"][0].get("settled")), got.get("one_copy"), "look_again" in got, self.door["all"], name["M"] in self.door["names"]), (said, None, False, not said, said), (ends, step))
                if said:
                    self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
        self.assertEqual((len(seen), {True, False} - set(words)), (8, set()))

    def word_or_not(self, *words):
        try:
            return self.word(*words)
        except Refused:
            return None

    def test_two_payments_settled_in_a_row(self):
        """Round 17, item 2. The second reading came to neither. What was ordered since is held for both, each invoice for the payments that it may stand for; nothing is released before; and a release for the one is none for the other."""
        a, b, m = ("fin-inv-" + x * 26 for x in "ABM")
        self.lost("A", "B")
        self.orders("N")
        self.check()
        with patch.object(release, "came_between", side_effect=Refused("public recovery must stay closed")):
            for x in "AB":
                self.assertEqual(self.word("settled", "pi_" + x, self.word("settled", "pi_" + x)["sha256"])["state"], "IN_FORCE")
                self.orders("N", "M")
            self.assertEqual((after_recovery.report(self.c.root)["stay_held"][m]["for"] if m in after_recovery.report(self.c.root)["stay_held"] else None, self.door["all"]), (["cs_B"], True))
            with self.assertRaisesRegex(Refused, "read once more"):
                self.word("release", m)
        self.looks()
        self.assertIsNone(self.c.check)
        self.assertEqual((after_recovery.report(self.c.root)["stay_held"][m]["for"], self.door["all"]), (["cs_A", "cs_B"], False))
        self.assertEqual([p["payment"] for p in self.word("release", m)["shown"]["unexplained"]], ["pi_A", "pi_B"])

    def test_the_second_look_does_not_come(self):
        """Round 17, items 1 and 5. Nobody gets a page, so nobody hears that nothing is to be done; after ten minutes the mail says why; and the word can be taken back although the log of Finance cannot be read."""
        self.lost("A")
        self.orders("N")
        self.check()
        real = recovery_controller.observation

        def unread(co, member, key, sample):
            if key == "finance-log":
                raise Refused("read absent")
            return real(co, member, key, sample)
        with patch.object(release, "came_between", side_effect=Refused("read absent")):
            self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        with patch.object(recovery_controller, "observation", unread):
            self.looks()
            value = after_recovery.report(self.c.root)
            self.assertIn(advice.SECOND_LOOK, after_recovery.next_step(self.c.root, value, False))
            self.assertNotIn("nothing is to be done", after_recovery.next_step(self.c.root, value, False))
            words = lambda late: [(n["what"], n["used"]) for n in self.at(late) if n["word"] == "THE_SECOND_LOOK_IS_WAITED_FOR"]
            self.assertEqual((words(0), words(700)), ([], [(after_recovery.OWNERS, 0)]))
            self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
        got = after_recovery.report(self.c.root)
        self.assertEqual((got["pages"][0]["settled"], "look_again" in got, self.door["all"]), (None, False, True))
        # it was read, and Finance does not take the list that opens: only the second look sends that one, never the look before it; and a word taken back leaves nothing of it
        call, sent = self.c.clients["finance"].call, []

        def refuses(path, body):
            if "read_to" in body and after_recovery.report(self.c.root).get("read_once_more"):
                sent.append(body)
                raise Refused("the list of held invoices is not whole")
            return call(path, body)
        self.c.clients["finance"].call = refuses
        self.assertEqual(self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])["state"], "IN_FORCE")
        with self.assertRaisesRegex(Refused, "is not whole"):
            after_recovery.names_stand(self.c, {})
        self.assertEqual((len(sent), self.door["all"]), (2, True))
        self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
        self.assertFalse({"look_again"} & set(after_recovery.report(self.c.root)))
        self.c.clients["finance"].call = call
        self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        self.assertEqual((self.c.look_why, self.door["all"]), (None, False))

    def at(self, late):
        now = time.time()
        with patch.object(after_recovery.time, "time", lambda: now + late):
            return after_recovery.about_names(self.c, {})

    def test_an_order_at_every_moment(self):
        """Finance refuses the list that opens if an invoice was made since its log was read, and it is read again; other lines change nothing."""
        self.lost("A")
        self.orders("N")
        self.check()
        sha, real, more = self.word("settled", "pi_A")["sha256"], self.c.clients["finance"].call, iter(("M", "K"))

        def call(path, body):
            if "read_to" in body and after_recovery.report(self.c.root).get("look_again"):
                x = next(more, None)
                if x:
                    self.finance_log += recovery_books.json.dumps({"at": "2026-12-01T00:00:00Z", "data": {"ops": [["put", {"coll": "invoices", "id": "fin-inv-" + x * 26, "rec": {"client_id": "acme", "total": "1.00", "status": "issued"}}]]}}).encode() + b"\n"
            return real(path, body)
        self.c.clients["finance"].call = call
        said = self.word("settled", "pi_A", sha)
        self.assertEqual((said["state"], sorted(i["invoice"][-1] for i in said["held_too"]), self.door["all"], [n[-1] for n in self.door["names"]]), ("DONE", ["K", "M"], False, ["A", "K", "M", "N"]))
        log = self.finance_log
        end = recovery_books.end_of(log)
        again = log.splitlines()[0] + b"\n"
        made = log.replace(b"M" * 26, b"Q" * 26).splitlines()[-2] + b"\n"
        nothing = {"made": set(), "money": set(), "nobody": False}
        self.assertEqual([recovery_books.touched(x, end) != nothing for x in (log, log + again, log + b'{"data":{"ops":[["journal",{}]]}}\n', log + made, log[5:], log + b"{", b"")], [False, False, False, True, True, True, True])
        self.assertEqual([recovery_books.touched(x, recovery_books.end_of(b"")) != nothing for x in (b"", log)], [False, True])

    def pending(self):
        """A word whose second reading has not come."""
        self.lost("A")
        self.orders("N")
        self.check()
        with patch.object(release, "came_between", side_effect=Refused("public recovery must stay closed")):
            self.word("settled", "pi_A", self.word("settled", "pi_A")["sha256"])
        self.orders("N", "M")

    def test_which_rows_are_in_which_mail(self):
        """What is held in a way that Finance does not know; what does not add up; and not at all what is paid and only shown open, unless something of it waits or is missing (round 17, items 14 and 19)."""
        name = {x: "fin-inv-" + x * 26 for x in "ABCD"}
        row = lambda x, why, state: {"invoice": name[x], "why": why, "state": state, "page": None, "payment": None, "client": "acme", "cents": 100, "lost": False, "settled": None}
        self.pages = [row("A", "PAID_AND_SHOWN_OPEN", "shown"), row("B", "PAID_AND_SHOWN_OPEN", "missing"), row("C", recovery_books.LOOK, recovery_books.LOOK), row("D", "PAID_PAGE_UNKNOWN", "missing")]
        self.check()
        got = {n["word"]: n["what"] for n in after_recovery.about_names(self.c, {})}
        self.assertEqual(got, {"INVOICES_ARE_HELD": "%s acme 1.00,%s acme 1.00" % (name["B"], name["D"]), "INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP": name["C"] + " acme 1.00"})
        schedule_state.notices(after_recovery.about_names(self.c, {}))
        self.assertEqual(self.door["names"], sorted(name.values()))

    def test_who_does_the_second_look(self):
        """Round 17, item 11. The look of the coordinator itself, and a comparison in between does not take the task away."""
        for compares in (False, True):
            self.pending()
            if compares:  # it does the second look itself, before its list is at the door; and what it says to the person is of after that
                got = self.check()
                self.assertEqual((self.door["all"], got["yes_to"], self.c.check["yes_to"]), (False, recovery_books.yes_to(after_recovery.report(self.c.root)), got["yes_to"]))
            else:
                self.assertTrue(self.door["all"])
            looks = self_open.SelfOpen.__new__(self_open.SelfOpen)
            looks.c, looks.states = self.c, {"finance": {"phase": "OPEN", "held_invoices": {"sha256": recovery_books.digest(self.door), "turn": self.door["turn"]}}}
            with patch.object(self_open, "over", lambda root: True):
                looks.names()
            self.c.check_worker.join(5)
            self.assertEqual((self.door["all"], sorted(after_recovery.report(self.c.root)["stay_held"])), (False, ["fin-inv-" + x * 26 for x in "MN"]))
            self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])

    def test_the_second_look_and_one_copy(self):
        """No word counts while only one copy of the report can be read: the second look opens nothing."""
        self.pending()
        (self.c.root / recovery_controller.REPORTS[1]).write_bytes(b"{")
        self.assertEqual((release.came_between(self.c), self.door["all"]), ([], True))

    def test_a_list_counts_only_when_it_is_in_force(self):
        """Round 17, item 12. Finance names it as soon as it is written down, also while a request of before is with it; so it says that too, and the look gives the list again."""
        self.lost("A")
        self.check()
        sent, real = [], self.c.clients["finance"].call
        self.c.clients["finance"].call = lambda path, body: (sent.append(body.get("action")), real(path, body))[1]
        for more, wants in (({}, 0), ({"in_force": False}, 1)):
            after_recovery.names_stand(self.c, {"sha256": recovery_books.digest(self.door), "turn": self.door["turn"], **more})
            self.assertEqual(sent.count("money-names"), wants)

    def test_the_first_list_after_a_start_is_sent_whatever_stands_there(self):
        """Round 17, item 3. Only the door knows whether a request of before the list is still under way, and says so when it is given the list, also the same one."""
        self.lost("A")
        self.check()
        real, sent = self.c.clients["finance"].call, []
        self.c.clients["finance"].call = lambda path, body: (sent.append(body.get("action")), real(path, body))[1]
        says = {"sha256": recovery_books.digest(self.door), "turn": self.door["turn"]}
        for known, wants in ((True, 0), (False, 1), (True, 0)):
            self.c.door_known = known
            after_recovery.names_stand(self.c, says)
            self.assertEqual(sent.count("money-names"), wants)
            sent.clear()

    def test_a_word_and_a_disk_that_takes_only_one_copy(self):
        """Round 16, items 4 and 11. The person hears that it may be in force already, never DONE and never that nothing was done; the same word again writes both. A `recovery check` that waits is not wiped away by it."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1_000}]
        self.check()
        sha, real = self.word("settled", "pi_A")["sha256"], recovery_controller.publish
        for takes, text in ((0, advice.NOT_WRITTEN), (1, advice.HALF_WRITTEN)):
            left = [takes]

            def publish(path, raw):
                if path.name in recovery_controller.REPORTS and b'"settled":{"at"' in raw:
                    if not left[0]:
                        raise OSError(28, "No space left on device")
                    left[0] -= 1
                return real(path, raw)
            with patch.object(recovery_controller, "publish", publish), self.assertRaisesRegex(Refused, text[:60]):
                self.word("settled", "pi_A", sha)
        self.assertEqual(self.word("settled", "pi_A", sha)["state"], "DONE")
        self.assertEqual(len({(self.c.root / n).read_bytes() for n in recovery_controller.REPORTS}), 1)
        self.c.check = {"state": "RUNNING"}
        self.word("settled-undo", "pi_A", self.word("settled-undo", "pi_A")["sha256"])
        self.assertEqual(self.c.check, {"state": "RUNNING"})

    def test_two_wrong_words_about_the_yes(self):
        """Round 16, items 2 and 3. A comparison of a clock that runs ahead ends no watch; and a yes that Finance has refused is no yes whose answer was lost."""
        now, _ = self.after_the_yes()
        watch = {"compared": now, "first": None, "differ": 0}
        for ends, wants in ((now + 40 * 86400, False), (now + 5, True)):
            after_recovery.publish(self.c.root / after_recovery.WATCH, canonical({**watch, "over": ends}))
            self.assertEqual(after_recovery.over(self.c.root, now + 10), wants)
        (self.c.root / after_recovery.YES).unlink()
        self.holds = True
        self.check()
        real = self.c.clients["finance"].call

        def refuses(path, body):
            if body.get("action") == "money-yes":
                raise Refused("the books of Finance have changed since that check")
            return real(path, body)
        self.c.clients["finance"].call = refuses
        with self.assertRaisesRegex(Refused, "have changed"):
            after_recovery.yes(self.c, self.c.check["yes_to"])
        self.c.clients["finance"].call = lambda *a: (_ for _ in ()).throw(NoAnswer("away"))
        self.assertFalse(after_recovery.late(self.c))
        self.assertFalse((self.c.root / after_recovery.YES).exists())

    def test_the_report_always_fits(self):
        """Round 16, item 6. By its bytes, whatever the names are: they give way from the end, and the number stays; the observer takes it, and the mail says how many more there are."""
        for client in ("acme", "x" * 128):
            rows = [{"word": w, "member": "finance", "what": ",".join("fin-inv-%026d %s 1200.00" % (n, client) for n in range(8)), "used": 9, "limit": 0} for w in ("INVOICES_ARE_HELD", "INVOICES_MAY_BE_FOR_THE_SAME_WORK", "MONEY_BELONGS_TO_NO_INVOICE", "PAGES_CAN_STILL_BE_PAID", "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", "A_PAYMENT_IS_SETTLED_BY_A_PERSON")]
            rows += [{"word": "STORAGE_HALF", "member": m, "what": what, "used": 300000, "limit": 524288} for m in ("finance", "legal", "seo", "ledger", "compliance") for what in ("bytes", "files")]
            value = {"run": "cold-" + "a" * 32, "limit": None, "kind": "shut", "word": "STAYS_SHUT_" + "X" * 80, "member": "ledger,finance,legal,compliance,seo", "command": "x" * 200, "open": False, "opened": {"day": 20000, "times": 5}, "notices": rows, "refusal": {"due": 1800000000, "stage": "x" * 32, "member": "legal", "word": "X" * 96}}
            whole = standing.fits(value)
            self.assertLessEqual(len(canonical({"action": "state", "start": 10 ** 9, "count": 10 ** 9, **whole})), owner_wire.MAX_REQUEST)
            self.assertEqual({**whole, "notices": [(n["word"], n["used"]) for n in whole["notices"]]}, {**value, "notices": [(n["word"], n["used"]) for n in rows]})
            schedule_state.notices(whole["notices"])
            told = []
            for n in whole["notices"][:6]:
                schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.append(" ".join(lines)), "x", {**n, "since": 1})
                self.assertIn(" and %d more" % (9 - n["what"].count("fin-inv-")), told[-1])
            self.assertEqual(value["notices"][0]["what"].count("fin-inv-"), 8)

    def test_a_word_taken_back_takes_back_only_its_own(self):
        """`settled` is taken back for payment A: what was let go or held for its page is a new question, what was for the page of B stays as it was said."""
        n, m = ("fin-inv-" + x * 26 for x in "NM")
        row = {"invoice": "fin-inv-" + "A" * 26, "why": "PAID_INVOICE_UNKNOWN", "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1, "settled": {"at": 1}}
        entry = {"client": "acme", "cents": 1, "rests": False}
        value = {"pages": [{**row, "page": "cs_A", "payment": "pi_A"}, {**row, "page": "cs_B", "payment": "pi_B"}], "let_go": {n: ["cs_A", "cs_B"], m: ["cs_A"]}, "stay_held": {n: {**entry, "for": ["cs_A", "cs_B"]}, m: {**entry, "for": ["cs_A"]}}}
        release.about(value, "settled-undo", "pi_A", {"invoices": {}, "breaks": {}, "born": {}, "stripe_sessions": {}})[1]()
        self.assertEqual((value["let_go"], value["stay_held"], [p["settled"] for p in value["pages"]]), ({n: ["cs_B"]}, {n: {**entry, "for": ["cs_B"]}}, [None, {"at": 1}]))
        # and said for one more payment, the invoice that is held for both is held for both
        value = {"pages": [{**row, "page": "cs_A", "payment": "pi_A", "settled": None}], "stay_held": {n: {**entry, "for": ["cs_B"]}}, "backup_lines": 0}
        release.about(value, "settled", "pi_A", {"invoices": {n: {"client_id": "acme", "total": "1.00", "status": "issued"}}, "breaks": {}, "born": {n: (5, 5)}, "stripe_sessions": {}})[1]()
        self.assertEqual(value["stay_held"][n]["for"], ["cs_A", "cs_B"])
        # a release answers for the pages that it is held for, and for no other one that stands in the report (item 19, S7)
        value = {"pages": [{**row, "page": "cs_A", "payment": "pi_A"}, {**row, "page": "cs_B", "payment": "pi_B"}], "stay_held": {n: {**entry, "for": ["cs_A"]}}}
        release.about(value, "release", n, {"invoices": {n: {"client_id": "acme", "total": "1.00", "status": "issued"}}, "breaks": {}, "born": {}, "stripe_sessions": {}})[1]()
        self.assertEqual(value["let_go"], {n: ["cs_A"]})

    def test_both_copies_of_the_report_are_gone(self):
        """Item 95. It is told as what it is, never as "no recovery"; one check makes it anew from the facts, what a person had said is not known any more, and every command works again. After the yes the look does it by itself."""
        lost = {"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 120000, "lost": True, "made": "d", "settled": None}
        self.pages, other = [lost], "fin-inv-" + "B" * 26
        self.books(B=("acme", "1200.00", "issued"))
        (self.c.root / "recovery-bootstrap.json").write_bytes(canonical({"old": {"recovery": {"provider": {"books_until": "2026-12-01T00:00:00Z"}}}}))
        for how in (b"{", None):
            with self.subTest(how):
                self.check()
                self.word("release", other, self.word("release", other)["sha256"])
                self.assertEqual(self.door["free"], [other])
                self.breaks(*recovery_controller.REPORTS, how=how)
                self.assertEqual(ask(self.me, ["report"])["next"], advice.REPORT_IS_GONE)
                for words in (["release", other], ["settled-undo", "pi_A"]):
                    with self.assertRaisesRegex(Refused, advice.REPORT_IS_GONE):
                        self.word(*words)
                self.assertEqual([(n["word"], n["what"], n["limit"]) for n in after_recovery.notices(self.c)], [("NEW_MONEY_IS_HELD", None, 0)])
                self.asked.clear()
                got = self.check()
                self.assertTrue(self.before.get("anew"))  # then a page made while the log was read is no news that waits: no report says what was there before (item 19, Y13)
                self.assertEqual((self.asked, self.door["free"], self.door["all"], got["next"].startswith(advice.MADE_ANEW + "NO PAYMENT PAGE")), ([("show", "2026-12-01T00:00:00Z")], [], True, True))
                self.assertEqual(self.word("release", other)["state"], "SHOWN")
        self.assertTrue(self.check()["next"].startswith(advice.MADE_ANEW))
        self.word("release", other, self.word("release", other)["sha256"])
        self.assertFalse(ask(self.me, ["report"])["next"].startswith(advice.MADE_ANEW))  # he has begun to say it again
        now, look = self.after_the_yes()
        look(now + 60)
        self.breaks(*recovery_controller.REPORTS)
        look(now + 120)
        self.assertEqual((after_recovery.report(self.c.root)["pages"], self.door["all"]), ([lost], True))
        self.pages = []
        self.assertNotIn("MADE ANEW", self.check()["next"])

    def test_until_when_the_books_went(self):
        """If the record of the recovery cannot be read either, nobody knows: from ever on."""
        for raw in (None, b"{", b"{}"):
            if raw:
                (self.c.root / "recovery-bootstrap.json").write_bytes(raw)
            self.assertEqual(after_recovery.lost_until(self.c.root), "1970-01-01T00:00:00Z")

    def test_a_yes_that_cannot_be_read(self):
        """Item 95, the table of the readers. It was given, and Finance says whether it holds: the checks go on, and the watch is rather too long. The one that was only asked for: then nobody knows of a yes, and that is told."""
        now, look = self.after_the_yes()
        yes, asked = self.c.root / after_recovery.YES, self.c.root / after_recovery.ASKED
        for raw in (b"", b"{", b"[]", b"{}"):
            yes.write_bytes(raw)
            self.assertEqual((after_recovery.given(self.c.root), self.check()["check"]["state"], after_recovery.notices(self.c)), (int(yes.stat().st_mtime), "COMPARED", []), raw)
            with self.assertRaisesRegex(Refused, "not held here"):
                ask(self.me, ["yes", OTHER])
        yes.unlink()
        for raw in (b"{", b"{}", None):
            asked.write_bytes(raw) if raw else asked.unlink()
            self.assertEqual([(n["word"], n["limit"]) for n in after_recovery.notices(self.c, {"finance": {"new_money_held": False}})], [("NEW_MONEY_IS_HELD", 2)])
            self.assertTrue(ask(self.me, ["report"])["next"].startswith(after_recovery.NO_YES))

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
        self.assertEqual(after_recovery.blind(self.c, four + 3700), after_recovery.SHORT)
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

    def after_the_yes(self):
        """-> (now, look): look(at) lets the watch look at that time, as the daily look does, and gives what is told then."""
        ask(self.me, ["yes", self.check()["yes_to"]])

        def look(at):
            after_recovery.watch(self.c, at)
            self.c.check_worker.join()
            return [(n["word"], n["what"], n["used"], n["limit"]) for n in after_recovery.notices(self.c, {}, at)]
        return int(time.time()), look

    def test_a_watch_that_cannot_look_says_so(self):
        """R42-BLA-1: every hour for a month it was refused, and nobody was told; then the recovery was called over."""
        now, look = self.after_the_yes()
        hour, refused = 3600, recovery_books.Refused("Stripe does not let this key read")
        for status, why in ((401, after_recovery.KEY), (403, after_recovery.NO_RIGHT)):
            refused.status = status
            with patch.object(recovery_controller, "judged", side_effect=refused):
                self.assertEqual(look(now + 29 * hour + status), [])
                self.assertEqual(look(now + 31 * hour + status), [("BOOKS_AND_STRIPE_ARE_NOT_COMPARED", why, 31, 0)])
                self.assertIn("NOT compared with Stripe: " + why, after_recovery.told(self.c.root, 0, False, None, after_recovery.blind(self.c, now))["next"])
        with patch.object(recovery_controller, "judged", side_effect=refused):
            for day in range(2, 200):
                self.assertEqual([n[0] for n in look(now + day * after_recovery.DAY)], ["BOOKS_AND_STRIPE_ARE_NOT_COMPARED"], day)
        self.assertEqual(look(now + 201 * after_recovery.DAY), [("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", None, 0, 0)])  # a real one, and it found nothing

    def test_an_old_report_never_says_that_all_is_well(self):
        now, _ = self.after_the_yes()
        for later, says in ((3600, "nothing is to be done"), (after_recovery.BLIND + 5, "NOT compared")):
            with patch.object(after_recovery.time, "time", lambda later=later: now + later):
                self.assertIn(says, after_recovery.told(self.c.root, 0, False)["next"])

    def test_the_recovery_is_over_only_by_a_comparison(self):
        now, look = self.after_the_yes()
        day = after_recovery.DAY
        self.assertEqual(look(now + 30 * day), [])
        self.missing = [{"id": "x", "cents": 1}]
        self.assertEqual(look(now + 32 * day), [])
        self.assertEqual(look(now + 32 * day + 1000)[0][0], "BOOKS_AND_STRIPE_DIFFER")
        self.assertEqual(look(now + 34 * day)[0][0], "BOOKS_AND_STRIPE_DIFFER")
        self.missing = []
        self.assertEqual(look(now + 34 * day + 1000)[0][0], "THE_WATCH_AFTER_THE_RECOVERY_IS_OVER")
        self.c.stripe_key = None
        self.assertEqual(look(now + 60 * day), [])

    def test_without_a_key_the_watch_is_never_over(self):
        now, look = self.after_the_yes()
        self.c.stripe_key = None
        self.assertEqual(look(now + 40 * after_recovery.DAY), [("NOBODY_COMPARES_BOOKS_AND_STRIPE", None, 0, 0)])

    def test_a_difference_seen_once(self):
        """The second look never came."""
        now, look = self.after_the_yes()
        day = now + after_recovery.DAY + 5
        self.missing = [{"id": "twice", "cents": 1}]
        self.assertEqual(look(day), [])
        self.missing = None
        self.assertEqual(look(day + 1000), [])
        self.assertEqual(look(day + 7300), [("BOOKS_AND_STRIPE_DIFFER", None, 1, 1)])

    def test_what_keeps_it_from_looking(self):
        """Nothing fails, and still nothing is compared: shut, a backup, a comparison that hangs, a clock that was wrong, a file that is not usable."""
        now, look = self.after_the_yes()
        late = now + 40 * 3600
        self.c.front.opened = False
        self.assertEqual(look(late), [("BOOKS_AND_STRIPE_ARE_NOT_COMPARED", after_recovery.BUSY, 40, 0)])
        self.c.front.opened, self.c.scheduled_worker = True, NS(is_alive=lambda: True)
        self.assertEqual(look(late)[0][1], after_recovery.BUSY)
        self.c.scheduled_worker, self.c.check_worker = None, NS(is_alive=lambda: True, join=lambda: None)
        self.assertEqual(look(late)[0][1], after_recovery.HANGS)
        self.c.check_worker = None
        after_recovery.publish(self.c.root / after_recovery.WATCH, canonical({"compared": late + 10 ** 7, "first": None, "differ": 0, "over": None}))
        self.assertEqual(look(late), [])  # that time is none: it compared, and now it knows a real one
        self.assertEqual(after_recovery.watching(self.c.root)["compared"], late)
        (self.c.root / after_recovery.WATCH).write_bytes(b"{")
        for at in (now, late):  # it may have said that something differs: told at once, and compared at once
            self.assertEqual([(n["word"], n["what"], n["used"]) for n in after_recovery.notices(self.c, {}, at)], [("BOOKS_AND_STRIPE_ARE_NOT_COMPARED", after_recovery.VOLUME, 0)])
        self.assertEqual((look(now + 5), after_recovery.watching(self.c.root)["compared"]), ([], now + 5))
        (self.c.root / after_recovery.YES).write_bytes(b"{")
        self.assertEqual([(n["word"], n["what"]) for n in after_recovery.notices(self.c, {}, late)], [("BOOKS_AND_STRIPE_ARE_NOT_COMPARED", after_recovery.VOLUME)])

    def test_every_refusal_has_a_reason(self):
        """Read in the code: a new refusal is told as what it is."""
        source = "".join((_runtime_path.REPOSITORY / "deploy/docker/maintenance/cold" / f).read_text() for f in ("recovery_books.py", "provider_recovery.py"))
        texts = set(re.findall(r"Refused\('([^']+)'", source)) - {"provider reads only"}
        self.assertGreater(len(texts), 20)
        self.assertEqual({t for t in texts if after_recovery.reason(recovery_books.Refused(t)) == after_recovery.UNKNOWN}, {"Stripe does not let this key read"})  # it comes with its number
        self.assertEqual([after_recovery.reason(e) for e in (Refused("x"), OSError(28, "x"), KeyError("x"))], [after_recovery.OWNERS, after_recovery.VOLUME, after_recovery.UNKNOWN])
        for why in schedule_state.TO_DO:
            schedule_state.notices([{"word": "BOOKS_AND_STRIPE_ARE_NOT_COMPARED", "member": "finance", "what": why, "used": 0, "limit": 0}])

    def test_an_invoice_that_is_held_by_its_name(self):
        """R42-NEM-1: it refuses no yes, it is told every day, no time ends it, and Finance has the list however often its volume changes."""
        a, b = ({"invoice": "fin-inv-" + x * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_" + x, "payment": "pi_" + x, "client": "acme", "cents": 120000, "lost": False} for x in "AB")
        plain = self.check()["yes_to"]
        self.pages = [a, b]
        got = self.check()
        self.assertNotEqual(got["yes_to"], plain)
        self.assertEqual(self.listed, [a["invoice"], b["invoice"]])
        now, look = self.after_the_yes()
        self.assertEqual(self.said[-1]["names_sha256"], recovery_books.digest(self.door))
        self.assertEqual({**self.door, "turn": 0}, recovery_books.door({"pages": [a, b]}))
        held = [("INVOICES_ARE_HELD", a["invoice"] + " acme 1200.00," + b["invoice"] + " acme 1200.00", 2, 0)]
        day = after_recovery.DAY
        for n in (1, 32, 95, 400):
            self.assertEqual(look(now + n * day), held, n)
        self.assertIn("2 invoices are held by their names", ask(self.me, ["report"])["next"])
        self.c.stripe_key = None
        self.assertEqual([n[0] for n in look(now + 401 * day)], ["NOBODY_COMPARES_BOOKS_AND_STRIPE", "INVOICES_ARE_HELD"])
        self.c.stripe_key = "k"
        self.listed = None
        after_recovery.names_stand(self.c, {"sha256": recovery_books.digest(self.door), "count": 2})
        self.assertIsNone(self.listed)
        after_recovery.names_stand(self.c, {"sha256": recovery_books.digest(money_hold.NOTHING), "count": 0})  # an older volume was put back
        self.assertEqual(self.listed, [a["invoice"], b["invoice"]])
        self.pages = []
        self.assertEqual((look(now + 402 * day), self.listed), ([("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", None, 0, 0)], []))

    def books(self, **invoices):
        """The log of Finance as it is now: it grows. If one is not there any more it is another log."""
        was, self.in_the_log = getattr(self, "in_the_log", {}), dict(invoices)
        new = {x: v for x, v in invoices.items() if was.get(x) != v} if set(was) <= set(invoices) else invoices
        self.finance_log = (self.finance_log if set(was) <= set(invoices) else b"") + b"".join(canonical({"data": {"ops": [["put", {"coll": "invoices", "id": "fin-inv-" + x * 26, "rec": {"client_id": client, "total": total, "status": status, "drafted_at": "2026-12-01T00:00:00Z"}}]]}}) + b"\n" for x, (client, total, status) in new.items())

    def word(self, *words):
        return ask(self.me, list(words), sleep=lambda _: time.sleep(.001))

    def test_one_invoice_is_released(self):
        """Item 39: Finance has to know it; it shows whose it is and what stands; nothing is done without the digest of exactly that; and a yes from before is none."""
        lost = {"invoice": "fin-inv-" + "A" * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d"}
        known = {**lost, "invoice": "fin-inv-" + "K" * 26, "page": "cs_K", "payment": "pi_K", "lost": False}
        self.pages, new = [lost, known], "fin-inv-" + "B" * 26
        self.books(B=("acme", "1200.00", "issued"), K=("other", "5.00", "issued"))
        yes = self.check()["yes_to"]
        self.assertEqual((self.door["all"], self.door["free"]), (True, []))
        for name, why in (("fin-inv-" + "Z" * 26, "does not know this invoice"), (lost["invoice"], "does not know this invoice"), (known["invoice"], "nothing holds this invoice that a release ends")):
            with self.assertRaisesRegex(Refused, why):
                self.word("release", name)
        with self.assertRaisesRegex(Refused, "nothing of this name is released"):
            self.word("release-undo", new)
        shown = self.word("release", new)
        self.assertEqual((shown["state"], [shown["shown"][k] for k in ("client", "cents", "status", "made")], [p["payment"] for p in shown["shown"]["unexplained"]], self.door["free"]), ("SHOWN", ["acme", 120000, "issued", "2026-12-01"], ["pi_A"], []))
        self.assertTrue(shown["next"].endswith("recovery release %s %s" % (new, shown["sha256"])))
        self.assertIn("this command has changed nothing", self.word("release", new, SHA)["next"])
        self.books(B=("acme", "1100.00", "issued"))  # it has changed since
        self.assertEqual((self.word("release", new, shown["sha256"])["state"], self.door["free"]), ("SHOWN", []))
        self.books(B=("acme", "1200.00", "issued"))
        self.assertEqual([self.word("release", new, shown["sha256"])["state"] for _ in range(2)], ["DONE"] * 2)  # its answer may be lost
        self.assertEqual(self.door["free"], [new])
        with self.assertRaisesRegex(Refused, "latest recovery check"):
            self.word("yes", yes)
        got = self.check()
        self.assertNotEqual(got["yes_to"], yes)
        self.assertEqual((got["report"]["released"], self.door["free"]), ([new], [new]))
        self.after_the_yes()  # after the yes too
        back = self.word("release-undo", new)
        self.assertEqual((self.word("release-undo", new, back["sha256"])["state"], self.door["free"]), ("DONE", []))
        self.word("release", new, self.word("release", new)["sha256"])
        self.pages = [known]  # nothing of a lost one stands: nothing to release from, and no old release is kept
        self.assertEqual(self.check()["report"]["released"], [])
        with self.assertRaisesRegex(Refused, "nothing holds this invoice"):
            self.word("release", new)

    def test_a_release_and_the_word_about_another_payment(self):
        """Item 104. A release was given while P was settled, so P was not shown. The word about P is taken back: the release does not answer for it. Nor does one that was given while both stood: he says it again."""
        name = {x: "fin-inv-" + x * 26 for x in "ABNM"}
        self.pages = [{"invoice": name[x], "why": "PAID_INVOICE_UNKNOWN", "page": "cs_" + x, "payment": "pi_" + x, "client": None, "cents": 120000, "lost": True, "made": "d", "created": 9e9} for x in "AB"]
        self.books(N=("acme", "1200.00", "issued"), M=("acme", "1200.00", "issued"))
        self.check()

        def says(*words):
            self.word(*words, self.word(*words)["sha256"])
            self.pages = after_recovery.report(self.c.root)["pages"]
        says("release", name["M"])
        says("settled", "pi_A")
        says("release", name["N"])
        self.assertEqual(self.door["free"], [name["M"], name["N"]])
        says("settled-undo", "pi_A")
        self.assertEqual(self.door["free"], [])  # round 18: to take a word back lets nobody out, also not by a release of before it
        self.check()
        self.assertEqual(self.door["free"], [])
        says("release", name["M"])
        self.assertEqual({p["payment"] for p in self.word("release", name["N"])["shown"]["unexplained"]}, {"pi_A", "pi_B"})
        says("release", name["N"])
        self.assertEqual(self.door["free"], [name["M"], name["N"]])

    def test_a_payment_is_settled_by_a_word(self):
        """Answer A: shown with every open invoice; a new one in between is a new list; the name stays held, it is told once, and it can be undone."""
        name = "fin-inv-" + "A" * 26
        self.pages = [{"invoice": name, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d", "created": 10 ** 9}]
        self.check()
        self.books(B=("acme", "1200.00", "issued"), C=("other", "5.00", "paid"), D=("other", "5.00", "draft"))
        for wrong, why in ((("settled", "pi_X"), "no such payment stands here"), (("settled-undo", "pi_A"), "nothing of this name is released or settled")):
            with self.assertRaisesRegex(Refused, why):
                self.word(*wrong)
        shown = self.word("settled", "pi_A")
        self.assertEqual(([i["invoice"][8] for i in shown["shown"]["open_invoices"]], shown["shown"].get("and_more"), shown["shown"]["payment"][0]["cents"]), (["B", "D"], None, 120000))
        self.assertIn("void it before, or do not go on. A draft cannot be voided and cannot be paid: do not issue it", shown["shown"]["read"])
        self.assertNotIn("before_a_void", shown["shown"])
        self.finance_log += b"".join(canonical({"data": {"ops": [["put", {"coll": "breaks", "id": n, "rec": {"leg": leg, "status": status}}]]}}) + b"\n" for n, leg, status in (("b1", "stripe_unknown_session", "open"), ("b2", "stripe_unknown_session", "resolved"), ("b3", "unapplied_cash", "open")))
        self.assertEqual(self.word("settled", "pi_A")["shown"]["before_a_void"]["breaks"], ["b1"])
        self.books(**{x: ("acme", "1.00", "issued") for x in "BDEFGH"})
        self.pages[0]["made"] = "e"
        with patch.object(release, "SHOWN", 4):
            again = self.word("settled", "pi_A", shown["sha256"])
        self.assertEqual((again["state"], len(again["shown"]["open_invoices"]), again["shown"]["and_more"], self.door["all"]), ("SHOWN", 4, 2, True))
        with patch.object(release, "SHOWN", 4):
            rest = self.word("settled", "pi_A", "from-5")
        self.assertEqual((again["shown"]["the_rest"], len(rest["shown"]["open_invoices"]), "and_more" in rest["shown"], rest["sha256"], "this command has changed nothing" in rest["next"]), ("the rest: recovery settled pi_A from-5", 2, False, again["sha256"], False))
        self.assertEqual((self.word("settled", "pi_A", again["sha256"])["state"], self.door["all"], self.door["names"]), ("DONE", False, [name]))
        once_more = self.word("settled", "pi_A", again["sha256"])  # its answer was lost
        self.assertRegex(once_more["already"], "^already done, on 20[0-9-]+ ")
        told = {n["word"]: n for n in after_recovery.notices(self.c)}
        self.assertEqual((told["INVOICES_ARE_HELD"]["limit"], told["A_PAYMENT_IS_SETTLED_BY_A_PERSON"]["what"]), (0, name + " unknown 1200.00"))
        back = self.word("settled-undo", "cs_A")
        self.assertEqual((self.word("settled-undo", "cs_A", back["sha256"])["state"], self.door["all"], after_recovery.notices(self.c)[1]["limit"]), ("DONE", True, 2))

    def test_what_cannot_be_voided_stays_held(self):
        """Items 60 and 66. After `settled` every open invoice of this client that was made since the loss stays on the list by its name, through a comparison, until a person lets it go. Nobody knows the client, not even Finance at that moment: every client's (item 84)."""
        names = {x: "fin-inv-" + x * 26 for x in "ABCDEF"}

        def pages(*which):
            self.finance_log += b"".join(canonical({"data": {"ops": [["put", {"coll": "stripe_sessions", "id": "cs_of_" + x, "rec": {"invoice_id": names[x], "expires_at": 9}}]]}}) + b"\n" for x in which)
        for client, wants in (("acme", "BC"), (None, "BCF")):  # the lost one is void, so Finance knows whose it is; or Finance does not have it
            with self.subTest(client):
                self.pages = [{"invoice": names["A"], "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": client, "cents": 120000, "lost": True, "made": "d", "created": 1_000}]
                self.check()
                self.books(**({"A": ("acme", "1200.00", "void")} if client else {}), B=("acme", "1200.00", "issued"), C=("acme", "1200.00", "issued"), D=("acme", "5.00", "paid"), E=("acme", "7.00", "issued"), F=("other", "1200.00", "issued"))
                pages(*"ABDEF")
                self.finance_log = b"".join(line.replace(b'{"data"', b'{"at":"%s","data"' % (b"1970-01-01T00:00:10Z" if b'"7.00"' in line else b"2026-12-01T00:00:00Z")) + b"\n" for line in self.finance_log.splitlines())  # E was made before the loss, all others after it
                shown = self.word("settled", "pi_A")
                self.assertEqual(([(i["invoice"], i["pages"]) for i in shown["shown"]["stay_held"]], shown["shown"]["stay_held_read"]), ([(names[x], [{"page": "cs_of_" + x, "ends": 9}] if x != "C" else []) for x in wants], advice.STAY_HELD))
                self.assertEqual(self.word("settled", "pi_A", shown["sha256"])["state"], "DONE")
                held = sorted(names[x] for x in "A" + wants)
                told = {n["word"]: n for n in after_recovery.notices(self.c)}["INVOICES_MAY_BE_FOR_THE_SAME_WORK"]
                self.assertEqual((told["used"], told["what"].split(",")[0]), (len(wants), names["B"] + " acme 1200.00"))
                self.assertEqual((self.door["all"], self.door["names"]), (False, held))
                self.pages = [dict(self.pages[0])]
                first = self.check()
                self.assertEqual(self.door["names"], held)
                let_go = names[wants[-1]]
                shown = self.word("release", let_go)
                self.assertEqual([p["payment"] for p in shown["shown"]["unexplained"]], ["pi_A"])
                self.assertEqual([self.word("release", let_go, shown["sha256"])["state"] for _ in range(2)], ["DONE"] * 2)
                second = self.check()
                self.assertEqual((self.door["names"], first["yes_to"] == second["yes_to"]), (sorted({*held} - {let_go}), False))  # also after the next comparison
                back = self.word("release-undo", let_go)
                self.assertEqual((self.word("release-undo", let_go, back["sha256"])["state"], self.door["names"]), ("DONE", held))
                back = self.word("settled-undo", "pi_A")
                self.assertEqual((self.word("settled-undo", "pi_A", back["sha256"])["state"], self.door["all"], self.door["names"]), ("DONE", True, [names["A"]]))
                shown = self.word("settled", "pi_A")
                self.word("settled", "pi_A", shown["sha256"])
                # a release answers for this payment only, and one that was given before the word for none (item 74)
                self.word("release", let_go, self.word("release", let_go)["sha256"])
                self.pages = [dict(self.pages[0]), {**self.pages[0], "page": "cs_2", "payment": "pi_2", "settled": None}]
                self.check()
                self.word("release", names["C"], self.word("release", names["C"])["sha256"])
                self.assertEqual((self.door["all"], names["C"] in self.door["free"]), (True, True))
                self.word("settled", "pi_2", self.word("settled", "pi_2")["sha256"])
                self.assertEqual((self.door["all"], self.door["names"]), (False, held))
                self.pages = []  # the money is back with him
                self.check()
                self.assertEqual(self.door["names"], [])

    def test_what_is_most_like_it_comes_first(self):
        """Item 50: the same sum and the same client, then the newest."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 120000, "lost": True, "made": "d"}]
        self.check()
        rows = (("B", "other", "5.00", "01"), ("C", "acme", "5.00", "02"), ("D", "other", "1200.00", "03"), ("E", "acme", "1200.00", "04"), ("F", "other", "5.00", "09"), ("G", "acme", "1200.00", "05"))
        self.finance_log = b"".join(canonical({"data": {"ops": [["put", {"coll": "invoices", "id": "fin-inv-" + x * 26, "rec": {"client_id": client, "total": total, "status": "issued", "drafted_at": "2026-12-%sT00:00:00Z" % day}}]]}}) + b"\n" for x, client, total, day in (*rows, ("A", "acme", "1200.00", "00"))).replace(b'A","rec":{"client_id":"acme","drafted_at":"2026-12-00T00:00:00Z","status":"issued"', b'A","rec":{"client_id":"acme","drafted_at":"2026-12-00T00:00:00Z","status":"void"')
        self.assertEqual("".join(i["invoice"][8] for i in self.word("settled", "pi_A")["shown"]["open_invoices"])[:2], "GE")
        self.assertEqual("".join(i["invoice"][8] for i in self.word("settled", "pi_A")["shown"]["open_invoices"])[-2:], "FB")

    def test_three_hundred_lost_payments(self):
        """An answer has at most 32 KB: that many rows, the number of the others, and the digest of all."""
        self.pages = [{"invoice": "fin-inv-%026d" % n, "why": "PAID_AND_UNAPPLIED", "page": "cs_%060d" % n, "payment": "pi_%d" % n, "client": None, "cents": 120000, "lost": True, "made": "2026-12-01 00:00 UTC"} for n in range(300)]
        self.check()
        self.books(B=("acme", "1200.00", "issued"))
        shown = self.word("release", "fin-inv-" + "B" * 26)
        self.assertEqual((len(shown["shown"]["unexplained"]), shown["shown"]["and_more"], len(canonical(shown)) < 32768 // 2), (release.SHOWN, 300 - release.SHOWN, True))
        self.assertEqual(self.word("release", "fin-inv-" + "B" * 26, shown["sha256"])["state"], "DONE")

    def test_finance_did_not_take_the_list(self):
        """Item 51: DONE is said only when it is in force."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d"}]
        self.check()
        self.books(B=("acme", "1200.00", "issued"))
        sha, name = self.word("release", "fin-inv-" + "B" * 26)["sha256"], "fin-inv-" + "B" * 26
        with patch.object(after_recovery, "names_stand", side_effect=Refused("control outcome unavailable")):
            self.assertEqual({k: v for k, v in self.word("release", name, sha).items()}, {"state": "NOT_IN_FORCE_YET", "next": advice.NOT_IN_FORCE_YET})
        self.assertEqual(self.word("release", name, sha)["state"], "DONE")
        self.assertEqual(self.door["free"], [name])

    def test_the_later_list_counts(self):
        """Item 62 b. The look and a command send it, and an order may be on its way for long. Under one lock, with a number that rises; another coordinator counts anew."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        o = NS(member="finance", boot="b", phase="OPEN", front=NS(opened=True, refuses=None, passed=0, since=lambda mark: True), child=NS(poll=lambda: None), source=root, root=root, env={}, dispatch=lambda p, b: None)
        install(o)
        first, second = ({"pages": [{"invoice": "fin-inv-" + x * 26, "why": "PAID_PAGE_UNKNOWN", "lost": False}]} for x in "AB")
        sent = []

        def ask(**body):
            sent.append({"member": "finance", "boot": "b", **body})
            return o.dispatch("/submit", sent[-1])
        co = NS()
        (root / "fin_log.jsonl").write_bytes(b"")
        for which in (first, second):
            recovery_controller.hold_names(co, ask, recovery_books.door(which), "0-")
        self.assertLess(sent[0]["number"], sent[-1]["number"])
        with self.assertRaisesRegex(Refused, "a later list"):
            o.dispatch("/submit", sent[0])
        self.assertEqual(money_hold.named(root)["names"], ["fin-inv-" + "B" * 26])
        o.dispatch("/submit", {**sent[0], "sender": "another program", "number": 1})
        self.assertEqual(money_hold.named(root)["names"], ["fin-inv-" + "A" * 26])
        # the report is read under the lock: whoever comes second sends what stands then
        self.pages = []
        self.check()
        inside, order = threading.Event(), []

        def slow(c, ask, listed, read_to):
            order.append(len(listed["names"]))
            inside.set()
            time.sleep(.2)
        with patch.object(recovery_controller, "hold_names", slow):
            t = threading.Thread(target=after_recovery.names_stand, args=(self.c,))
            t.start()
            inside.wait(5)
            recovery_controller.keep_report(self.c.root, {**after_recovery.report(self.c.root), "pages": second["pages"]})
            after_recovery.names_stand(self.c)
            t.join()
        self.assertEqual(order, [0, 1])

    def test_the_look_and_a_command_do_not_meet(self):
        """Item 62, 3 and 4: the look that names who asked begins under the lock of the commands, and not while a comparison works."""
        self.pages = []
        self.check()
        begun, done = [], threading.Event()
        with patch.object(after_recovery, "begins", lambda c, work: begun.append(work)):
            self.c.asked_at_last = -600
            with after_recovery.one_at_a_time(self.c):
                t = threading.Thread(target=lambda: (after_recovery.somebody_asked(self.c, {"asked": SHA}), done.set()))
                t.start()
                self.assertFalse(done.wait(.2))
                self.assertEqual(begun, [])
            t.join(5)
            self.assertEqual(len(begun), 1)
            self.c.asked_at_last = -600
            with patch.object(after_recovery, "under_way", lambda c: True):
                after_recovery.somebody_asked(self.c, {"asked": SHA})
            self.assertEqual(len(begun), 1)

    def test_what_stands_before_a_void_is_said_only_then(self):
        """Item 62, 2, 5 and 6."""
        lost = {"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1}
        breaks = {"b1": {"leg": "stripe_unknown_session", "status": "open"}}
        settled = {**lost, "settled": {"at": 1}}
        for rows, held, wants in (([lost], (), True), ([settled], (), False), ([], (), False), ([settled], ("x",), True), ([], ("x",), True)):
            self.assertEqual(recovery_books.before_a_void(breaks, rows, held) is not None, wants)
        finance = {"invoices": {}, "receipts": {}, "breaks": breaks, "stripe_sessions": {}, "born": {}}
        self.assertIn("before_a_void", release.about({"pages": [lost]}, "settled", "pi_A", finance)[0])
        self.assertNotIn("before_a_void", release.about({"pages": [settled]}, "settled-undo", "pi_A", finance)[0])
        asked = [{"invoice": "fin-inv-" + x * 26, "client": "acme", "cents": 1} for x in "BC"]
        self.assertIn(advice.THEY_WAIT % 1, after_recovery.next_step(self.c.root, {"asked": asked, "missing": [], "disagree": [], "pages": []}, False))  # clients, not invoices
        for rows, limit, text in (([lost], 1, advice.CONTACT_THEM), ([settled], 0, advice.CONTACT_FREE)):
            self.pages = rows
            self.check()
            recovery_controller.keep_report(self.c.root, {**after_recovery.report(self.c.root), "asked": asked})
            notice = next(n for n in after_recovery.notices(self.c) if n["word"] == "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM")
            said = []
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: said.extend(lines), "x", {**notice, "since": 1})
            self.assertEqual((notice["limit"], said[-1], "recovery release" in said[-1]), (limit, "what to do: " + text, limit == 1))

    def test_what_a_release_and_a_word_are_not_for(self):
        """Item 52: rules that nobody missed."""
        lost, known = ({"invoice": "fin-inv-" + x * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_" + x, "payment": "pi_" + x, "client": None, "cents": 1, "lost": x == "A", "made": "d"} for x in "AK")
        self.pages = [lost, known]
        self.check()
        with self.assertRaisesRegex(Refused, "no word ends the hold of an invoice that Finance knows"):  # and not that there is no such payment, which the report names (item 112)
            self.word("settled", "pi_K")
        # Finance's own word, if the report cannot be read
        with patch.object(after_recovery, "report", side_effect=Refused("x")):
            for says, used in (({"count": 0, "all": True, "sha256": SHA}, 0), ({"count": 2, "all": False, "sha256": SHA}, 2)):
                self.assertEqual([(n["word"], n["used"], n["limit"]) for n in after_recovery.about_names(self.c, {"finance": {"held_invoices": says}})], [("INVOICES_ARE_HELD", used, 0)])
            self.assertEqual(after_recovery.about_names(self.c, {"finance": {"held_invoices": {"count": 0, "all": False, "sha256": SHA}}}), [])
        # another command came between
        answers = iter(({"state": "RUNNING"}, {"state": "DONE", "asked": ["release", "x", None]}))
        with self.assertRaisesRegex(Refused, "another command came between"):
            ask(NS(call=lambda path, body: next(answers)), ["release", "y"])
        self.assertTrue(restore_again.OURS.fullmatch(money_hold.ASKED))

    def test_who_asked_is_read_every_ten_minutes_at_most(self):
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d"}]
        self.check()
        self.people = {"fin-inv-" + "B" * 26: [1, 2]}
        begun = []
        with patch.object(after_recovery, "begins", lambda c, work: begun.append(work)):
            for at, wants in ((1000, 1), (1500, 1), (1601, 2)):
                with patch.object(after_recovery.time, "time", lambda at=at: at):
                    after_recovery.somebody_asked(self.c, {"asked": SHA})
                self.assertEqual(len(begun), wants)

    def test_who_asked_before_the_yes_is_named_too(self):
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d"}]
        self.books(B=("acme", "1200.00", "issued"))
        self.people = {"fin-inv-" + "B" * 26: [1, 2]}
        self.assertEqual([p["client"] for p in self.check()["report"]["asked"]], ["acme"])
        told = next(n for n in after_recovery.notices(self.c) if n["word"] == "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM")
        for limit, words in ((told["limit"], advice.CONTACT_THEM), (0, advice.CONTACT_FREE)):  # nothing is held any more: no word of a release
            said = []
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, said=said, **k: said.extend(lines), "x", {**told, "limit": limit, "since": 1})
            self.assertEqual((said[-1], "release" in words), ("what to do: " + words, limit == 1))

    def test_a_strange_client_silences_no_report(self):
        """The observer takes a report whole or not at all."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_PAGE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": client, "cents": 5, "lost": False} for client in ("a b,c", "x" * 300, "\u00e9", None)]
        self.check()
        rows = after_recovery.notices(self.c)
        self.assertEqual([n["word"] for n in rows], ["NEW_MONEY_IS_HELD", "INVOICES_ARE_HELD"])
        schedule_state.notices(rows)

    def test_a_release_during_a_comparison(self):
        self.c.check_worker = NS(is_alive=lambda: True)
        with self.assertRaisesRegex(Refused, "a comparison is under way"):
            self.word("release", "fin-inv-" + "B" * 26)

    def test_who_asked_is_named(self):
        """Item 40: at the look, not only after the next comparison; with client and sum; and not one that Finance does not know or that is paid."""
        names = ["fin-inv-" + x * 26 for x in "BCZ"]
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_AND_UNAPPLIED", "page": "cs_A", "payment": "pi_A", "client": None, "cents": 120000, "lost": True, "made": "d"}]
        self.after_the_yes()
        self.books(B=("acme", "1200.00", "issued"), C=("other", "5.00", "paid"))
        self.people = {n: [100, 200] for n in names}
        sha = recovery_books.digest(sorted(names))
        after_recovery.somebody_asked(self.c, {"asked": None})
        self.assertNotIn("CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", [n["word"] for n in after_recovery.notices(self.c)])
        after_recovery.somebody_asked(self.c, {"asked": sha})
        self.c.check_worker.join()
        self.c.check_worker, self.c.asked_at_last = None, 0
        after_recovery.somebody_asked(self.c, {"asked": sha})  # it is known: nothing is read again
        self.assertIsNone(self.c.check_worker)
        rows = ask(self.me, ["report"])["report"]["asked"]
        self.assertEqual([(p["invoice"], p["client"], p["cents"], p["first"], p["last"]) for p in rows], [(names[0], "acme", 120000, 100, 200)])
        told = {n["word"]: n for n in after_recovery.notices(self.c)}
        self.assertEqual(told["CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM"]["what"], names[0] + " acme 1200.00")
        schedule_state.notices(list(told.values()))

    def test_a_list_whose_recovery_nobody_knows(self):
        for name in (*recovery_controller.REPORTS, "recovery-service-result.json"):
            (self.c.root / name).unlink()
        for says, used in (({"count": 3, "sha256": SHA}, 3), (None, 0)):
            self.assertEqual([(n["word"], n["used"], n["limit"]) for n in after_recovery.notices(self.c, {"finance": {"held_invoices": says}})], [("INVOICES_ARE_HELD", used, 1)])
        for states in ({}, {"finance": {}}, {"finance": {"held_invoices": {"count": 0, "sha256": SHA}}}):
            self.assertEqual(after_recovery.notices(self.c, states), [])

    def test_a_check_of_a_person_counts_as_one_look(self):
        """R42-CF-5: one look, and the mail said two."""
        now, look = self.after_the_yes()
        clock = [now + 100]

        def checks(at):
            clock[0] = at
            self.check()
            return [(n["word"], n["used"], n["limit"]) for n in after_recovery.notices(self.c, {}, at)]
        self.enterContext(patch.object(after_recovery, "time", NS(time=lambda: clock[0])))
        self.missing = [{"id": "x", "cents": 1}]
        self.assertEqual([checks(now + 100), checks(now + 200)], [[], []])
        self.assertEqual(checks(now + 100 + after_recovery.TWICE), [("BOOKS_AND_STRIPE_DIFFER", 1, 0)])
        self.missing = []
        self.assertEqual(checks(now + 2000), [])

    def test_only_one_comparison_at_a_time(self):
        """R42-CF-6: whoever asks, and however often, one reads."""
        now, _ = self.after_the_yes()
        go, real, at_work, most = threading.Event(), recovery_controller.judged, [], []

        def slow(*a):
            at_work.append(1)
            most.append(len(at_work))
            go.wait(20)
            out = real(*a)
            at_work.pop()
            return out
        with patch.object(recovery_controller, "judged", slow):
            for n in range(4):
                after_recovery.watch(self.c, now + after_recovery.DAY + 5 + n)
                after_recovery.control(self.c, "/submit", {"kind": "recovery_check"})
            go.set()
            self.c.check_worker.join()
        self.assertEqual((most, self.c.check["state"]), ([1, 1], "COMPARED"))

    def test_nothing_is_compared_while_the_services_are_shut(self):
        self.c.front.opened = False
        with self.assertRaisesRegex(Refused, "not open; compare when they are"):
            self.check()
        self.assertEqual(self.readings, [])

    def test_a_hold_that_does_not_end(self):
        """Finance answers, and it still holds: that is no yes."""
        yes = self.check()["yes_to"]
        self.c.clients["finance"].call = lambda p, b: {"new_money_held": True} if p == "/status" else {"named": b["sha256"]} if b["action"] == "money-names" else {"held": True}
        with self.assertRaisesRegex(Refused, "the hold did not end"):
            ask(self.me, ["yes", yes])
        self.assertFalse((self.c.root / after_recovery.YES).exists())

    def test_what_is_on_its_way_holds_the_end_up_for_90_days_at_most(self):
        """The checker's fault 5: a business with a payout always under way would never come to the end."""
        now, look = self.after_the_yes()
        day, self.ways = after_recovery.DAY, [{"id": "po"}]
        self.assertEqual([look(now + n * day) for n in (32, 60, 90)], [[]] * 3)
        self.assertEqual(look(now + 91 * day), [("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", None, 0, 0)])

    def test_what_is_booked_by_hand_and_may_come_later_keeps_the_watch(self):
        """Seeds 2004 and 2083 of the red team: a payment is booked by hand because no event brings it any more. Months later it is given back, Finance reads the whole payment and books it once more. Only the daily comparison sees that."""
        now, look = self.after_the_yes()
        day, by_hand = after_recovery.DAY, [{"entries": ["e"], "may_come_later": True}]
        with patch.object(recovery_controller, "judged", side_effect=lambda *a, real=recovery_controller.judged, **k: (lambda got: (got[0], {**got[1], "by_hand": by_hand}))(real(*a, **k))):
            self.assertEqual([look(now + n * day) for n in (32, 200, 400)], [[]] * 3)
            by_hand[0]["may_come_later"] = False
            self.assertEqual(look(now + 401 * day), [("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", None, 0, 0)])

    def test_no_mail_says_that_a_shut_business_is_open(self):
        """The checker's fault 4."""
        for why in schedule_state.TO_DO:
            told, n = [], {"word": "BOOKS_AND_STRIPE_ARE_NOT_COMPARED", "member": "finance", "what": why, "used": 40, "limit": 0}
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**n, "since": 1})
            self.assertEqual("The business is open" in " ".join(told), why != after_recovery.BUSY, why)

    def test_the_mail_about_held_invoices(self):
        for what, used, limit, wants in (("fin-inv-" + "A" * 26 + " acme 997.00", 1, 0, "acme 997.00. Their"), ("fin-inv-" + "A" * 26 + " unknown 997.00", 1, 0, "its sum, its payment and what ends it"), (",".join(["fin-inv-" + "A" * 26 + " acme 1.00"] * 8), 9, 0, "and 1 more"), (None, 3, 1, "no comparison ends it"), (None, 0, 1, "all invoices")):
            told, n = [], {"word": "INVOICES_ARE_HELD", "member": "finance", "what": what, "used": used, "limit": limit}
            schedule_state.notices([n])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**n, "since": 1})
            self.assertIn(wants, " ".join(told))

    def test_the_mail_says_who_is_held(self):
        """By their names; while nobody gets a page (2); and a list that no comparison ends (1)."""
        for limit, words, never in ((0, advice.HELD_INVOICES, "for ANY invoice"), (1, advice.HELD_BY_NOBODY, "for ANY invoice"), (2, advice.LOST_AND_HELD, "nothing of this")):
            told = []
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, told=told, **k: told.extend(lines), "x", {"word": "INVOICES_ARE_HELD", "member": "finance", "what": None, "used": 1, "limit": limit, "since": 1})
            self.assertEqual((told[-1], any("no payment page is made or shown for ANY invoice" in t for t in told)), ("what to do: " + words, limit == 2))
            self.assertNotIn(never, " ".join(told))

    def test_the_mails_after_the_yes(self):
        for word, wants in (("NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE", "3 lines. No yes is possible"), ("BOOKS_AND_STRIPE_DIFFER", "differ in 3 things"), ("NOBODY_COMPARES_BOOKS_AND_STRIPE", "for 3 more days"), ("NOBODY_COMPARES_BOOKS_AND_STRIPE", "variable BACKUP_RECOVERY_STRIPE_KEY and the start command recover"), ("THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", "take BACKUP_RECOVERY_STRIPE_KEY away")):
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
        with self.assertRaisesRegex(Refused, "BACKUP_RECOVERY_STRIPE_KEY and the start command recover are both needed"):
            self.check()
        self.assertEqual(after_recovery.notices(self.c)[0]["limit"], 1)

    def test_an_ordinary_coordinator_holds_nothing(self):
        for name in (*recovery_controller.REPORTS, "recovery-service-result.json"):
            (self.c.root / name).unlink()
        self.assertEqual(after_recovery.notices(self.c), [])
        with self.assertRaisesRegex(Refused, "no report"):
            ask(self.me, ["report"])

    def test_what_the_mail_says(self):
        for missing, limit, wants in ((0, 0, "recovery check, and if it says the same: recovery yes " + SHA), (2, 0, "2 movements"), (0, 1, "both, the variable BACKUP_RECOVERY_STRIPE_KEY and the start command recover")):
            told, n = [], {"word": "NEW_MONEY_IS_HELD", "member": "finance", "what": SHA, "used": missing, "limit": limit}
            schedule_state.notices([n])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(schedule_state.whole([*lines])), "x", {**n, "since": 1})
            self.assertIn(wants, "\n".join(told))
            self.assertEqual(schedule_state.LAUNCHER + "recovery yes " + SHA in told, not missing and not limit)

    def test_the_commands(self):
        env = {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64}
        for words in (["report"], ["check"], ["yes", SHA], ["release", "fin-inv-" + "A" * 26], ["release-undo", "fin-inv-" + "A" * 26, SHA], ["settled", "pi_1a"], ["settled-undo", "cs_test_1a", SHA], ["settled", "pi_1a", "from-41"]):
            self.assertEqual(admin_entrypoint.configuration(env, ["recovery", *words]), {"role": "recovery", "token": "c" * 64, "words": words})
        for words in ([], ["yes"], ["yes", "x"], ["resume"], ["report", "x"], ["release"], ["release", "pi_1a"], ["release", "all"], ["settled", "fin-inv-" + "A" * 26], ["settled", "pi_1a", "x"], ["settled-undo-undo", "pi_1a"], ["other-work", "pi_1a"]):
            with self.assertRaises(admin_entrypoint.Refused):
                admin_entrypoint.configuration(env, ["recovery", *words])


if __name__ == "__main__":
    unittest.main()
