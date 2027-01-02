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
import money_line
import recovery_books
import recovery_controller
import release
import schedule_state
import standing
import owner_wire
import twice
from cold_front import Front
from owner_wire import NoAnswer, Refused, canonical
from recovery_operator import ask
import recovery_owner
from recovery_owner import install

SHA, OTHER = "a" * 64, "b" * 64


def line(root, numbers=()):
    """The door after a recovery, with these numbers of lost invoices. The root is the volume of Finance as well."""
    (root / "fin_log.jsonl").write_bytes(b'{"data":{}}\n')
    door = money_line.Line(root, root / "fin_log.jsonl", lambda: "t", NS(passed=0, since=lambda mark: True))
    door.keep({**money_line.fresh("set-1"), "line": recovery_books.end_of(b'{"data":{}}\n'), "numbers": list(numbers)})
    return door


class Door(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_every_route_of_finance(self):
        """Read in its own code: a new route waits for Andre until somebody has thought about it, and a name in the list that it does not have is a mistake."""
        api = (_runtime_path.REPOSITORY / "services/finance-py/src/api.py").read_text()
        routes = {re.sub(r"\{[a-z_]+\}", "x", p) for p in re.findall(r'@app\.(?:post|put|delete|patch)\("([^"]+)"', api)}
        money_hold.begin(self.root, SHA)
        refuses = lambda method, path: money_hold.waiting(self.root, method, path)
        self.assertEqual({p.removeprefix("/fin/v1/") for p in routes if not refuses("POST", p)}, {
            "stripe/events", "bank/events", "rails/x/events", "receipts/x/return", "breaks/x/resolution", "reconciliations/run", "reconcile", "journal/x/corrections", "ops/observations/run"})
        self.assertGreater(len(routes), 40)
        self.assertEqual((refuses("POST", "/fin/v1/jobs/stripe-sessions/run"), refuses("POST", "/fin/v1/jobs/rail-sync/run"), refuses("POST", "/fin/v1/payout-runs")), (False, True, True))
        self.assertEqual([refuses("POST", "/fin/v1/" + p) for p in ("stripe/events/x", "stripe/events?x=1", "rails/a/b/events")], [True] * 3)
        self.assertFalse(refuses("GET", "/fin/v1/invoices/x"))

    def test_it_begins_and_ends_and_the_same_again_is_the_same(self):
        refuses = lambda method, path: money_hold.waiting(self.root, method, path)
        self.assertFalse(refuses("POST", "/fin/v1/invoices"))
        for _ in range(2):
            money_hold.begin(self.root, SHA)
            self.assertTrue(refuses("POST", "/fin/v1/invoices"))
        self.assertEqual([money_hold.end(self.root, SHA) for _ in range(2)], [True, True])
        self.assertEqual((refuses("POST", "/fin/v1/invoices"), money_hold.end(self.root, OTHER)), (False, False))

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
        self.assertEqual(found, {"void_invoice", "decide_invoice", "cancel_media_buy",  # only by a word for one of before (money_line)
                                 "draft_invoice", "create_media_buy",  # a new one; the number of a lost one is refused (money_line)
                                 "bank_events", "apply_receipt", "_stripe_payment",  # paid by money that is here: a second payment is named under surplus
                                 "deposit_return", "_media_return", "_stripe_refund", "_stripe_refund_reversed", "_stripe_payment_failed", "_stripe_dispute",  # books what happened; an invoice of before gets its page only by a word (release.no_page)
                                 "_open_compliance_hold", "_recheck_hold", "_upgrade_to_sanctions", "_release_compliance_hold"})  # changes only who may see its money

    def test_the_number_of_a_lost_invoice_is_refused(self):
        """Item 106. The door works the number out of the order, as Finance does; whoever orders, for whichever client. A record that cannot be read refuses every new invoice until it is healed."""
        sys.path[:0] = [str(_runtime_path.REPOSITORY / "services/finance-py/src")]
        import service
        made = {w: service.rid("inv", *w, "order-42") for w in (("onboarding",), ("scheduler",), ("andre", "media"))}
        self.assertEqual({w: money_hold.numbered(*w, "order-42") for w in made}, made)
        self.assertEqual([money_hold.numbered("onboarding", x) == service.rid("inv", "onboarding", x) for x in ("", "é\"\\", "\ud800", "x" * 200)], [True] * 4)
        source = "".join(p.read_text() for p in sorted((_runtime_path.REPOSITORY / "services/finance-py/src").glob("*.py")))
        self.assertEqual(sorted(re.findall(r'rid\("inv", ([^)]*)\)', source)), ['"andre", "media", request_id', "principal, request_id"])  # nobody else makes one
        self.assertIn('caller("onboarding", "scheduler")', re.search(r'@app[.]post[(]"/fin/v1/invoices".*?svc[.]draft_invoice', source, re.S)[0])
        reads, gone = lambda *x: line(self.root, lost).decides(*x, ["Bearer t"]), (409, canonical({"detail": advice.NUMBER_IS_GONE}))
        lost = []
        orders, buys = "/fin/v1/invoices", "/fin/v1/media-buys"
        self.assertFalse(reads("POST", orders, b'{"request_id":"order-42"}'))
        for who, path in ((("onboarding",), orders), (("scheduler",), orders), (("andre", "media"), buys)):
            lost[:] = [made[who]]
            for target in (path, path + "/", path + "?x=1", path.replace("v1", "v%31")):
                for body in (b'{"request_id":"order-42","client_id":"whoever"}', b'{"request_id":"x","request_id":"order-42"}', b'{"request_id":"order-42","request_id":"x"}', b'{"request_id":"\\u006frder-42"}'):
                    self.assertEqual(reads("POST", target, body), gone, (target, body))
            for method, target, body in (("POST", path, b'{"request_id":"order-43"}'), ("POST", path, b"{"), ("POST", path, b""), ("GET", path, b'{"request_id":"order-42"}'), ("POST", buys if path == orders else orders, b'{"request_id":"order-42"}'), ("POST", orders + "/x/decision", b'{"request_id":"order-42"}')):
                self.assertFalse(reads(method, target, body), (method, target, body))
        door = line(self.root)
        for name in money_line.NAMES:
            (self.root / name).write_bytes(b"{")
        self.assertEqual((door.decides("POST", orders, b'{"request_id":"x"}')[::2], door.decides("POST", "/fin/v1/stripe/events", b"{}")), ((503, {"Retry-After": "60"}), False))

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
        door = line(self.root, [money_hold.numbered("onboarding", "order-42")])
        front.decides = lambda method, path, body, auths: door.decides(method, path, body, auths) or money_hold.waiting(self.root, method, path)
        front.open()

        def orders(number):
            c = http.client.HTTPConnection("127.0.0.1", front.ports["finance"], timeout=10)
            self.addCleanup(c.close)
            c.request("POST", "/fin/v1/invoices", json.dumps({"request_id": number}))
            a = c.getresponse()
            return a.status, a.read()
        self.assertEqual((orders("order-42")[0], orders("order-43"), got), (409, (201, b"{}"), [b'{"request_id": "order-43"}']))
        money_hold.begin(self.root, SHA)  # before the yes no order at all (point 2): the caller hears when to come again
        self.assertEqual((orders("order-44")[0], len(got)), (503, 1))

    def test_who_was_told_is_written_down(self):
        """Item 40: first and last time; not a name that is none; so many at most; and he leaves the list with his page."""
        names = ["fin-inv-%026d" % n for n in range(5)]
        self.assertEqual(money_hold.asked(self.root), {})
        for at in (100, 200, 4000):
            money_hold.told(self.root, names[0], at)
        money_hold.told(self.root, names[1], 4100)
        money_hold.told(self.root, "fin-inv-x", 4100)
        self.assertEqual(money_hold.asked(self.root), {names[0]: [100, 4000], names[1]: [4100, 4100]})
        self.assertEqual(line(self.root).says()["asked"], recovery_books.digest(sorted(names[:2])))
        with patch.object(money_hold, "MOST", 2):
            money_hold.told(self.root, names[2], 5000)
            self.assertNotIn(names[2], money_hold.asked(self.root))
        with patch.object(money_hold, "publish", side_effect=OSError(28, "x")):
            money_hold.told(self.root, names[2], 5000)
        money_hold.served(self.root, names[0])
        self.assertNotIn(names[0], money_hold.asked(self.root))
        money_hold.told(self.root, names[3], 5000)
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
            self.assertEqual((money_hold.asked(self.root), line(self.root).says()["asked"]), (None, money_hold.UNREAD))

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
        front.opened, front.decides = True, lambda m, p, body, auths: back.append((p, auths)) or (409, advice.NO_PAGE_YET)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), front.handler(("127.0.0.1", 9)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        said = []
        for path in ("/fin/v1/invoices/x/stripe-checkout#x", "/fin/v1/invoices/x/stripe-checkout"):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            c.putrequest("POST", path)
            for name in ("Authorization", "authorization", "AUTHORIZATION"):
                c.putheader(name, name)
            c.endheaders()
            said.append(c.getresponse().status)
            c.close()
        self.assertEqual((said, back), ([400, 409], [("/fin/v1/invoices/x/stripe-checkout", ["Authorization", "authorization", "AUTHORIZATION"])]))  # every one of them, for whoever decides (money_line)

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
        self.assertTrue(money_hold.waiting(self.root, "POST", "/fin/v1/invoices"))

    def test_a_disk_that_gives_an_error_holds(self):
        """R41-BLA-2: only a clear no is a no."""
        for error in (errno.EIO, errno.EACCES, errno.ESTALE, errno.ELOOP):
            with patch.object(os, "lstat", side_effect=OSError(error, "x")):
                self.assertTrue(money_hold.waiting(self.root, "POST", "/fin/v1/invoices"))
                self.assertTrue(money_hold.waits(self.root))
                with self.assertRaises(OSError):
                    money_hold.held(self.root)
        self.assertFalse(money_hold.waits(self.root))
        self.assertTrue(money_hold.waiting(self.root / "not_mounted", "POST", "/fin/v1/invoices"))  # nobody can say what was on it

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
        front.decides = lambda method, path, body, auths: money_hold.waiting(self.root, method, path)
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
        o = NS(member=member, boot="b", phase=phase, front=NS(opened=phase == "OPEN", decides=None, passed=0, since=lambda mark: True), child=NS(poll=lambda: None), source=root, root=root, env={"FIN_STRIPE_LIVE": live, "FIN_SERVICE_TOKEN": "t"}, dispatch=lambda p, b: {"old": True})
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
        end = {"log_end": "1-" + hashlib.sha256(b"{}").hexdigest(), "turn": 1}

        def money(o, action, **more):
            return o.dispatch("/submit", {"member": "finance", "boot": "b", "action": action, "report_sha256": SHA, **(end if action == "money-yes" else {"of": "set-1"}), **more})
        o = self.owner(phase="VERIFIED_CLOSED")
        (o.source / "fin_log.jsonl").write_bytes(b"{}\n")
        self.assertEqual(money(o, "money-hold"), {"held": True})
        self.assertTrue(o.front.decides("POST", "/fin/v1/invoices"))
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
            self.assertTrue(o.front.decides("POST", "/fin/v1/invoices"))
        (o.source / "fin_log.jsonl").write_bytes(b'{}\n{"data": {"ops": [["put", {}]]}}\n{"cut')
        self.assertEqual([money(o, "money-yes") for _ in range(2)], [{"held": False}] * 2)
        with self.assertRaisesRegex(Refused, "no money hold"):
            money(o, "money-yes", report_sha256=OTHER)
        for member in ("legal", "seo"):
            self.assertIsNone(self.owner(member).front.decides)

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
        (root / "recovery-selection.json").write_bytes(canonical({"selection": {"locator": {"set_id": "set-1"}}, "scope": {"account": "acct_x", "mode": "TEST", "accepted": "none"}}))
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
            return NS(end=self.log, kept=release.kept(self.finance_log)), self.report(until)
        self.finance_log, self.people, self.door = b"", {}, {"of": "set-1", "turn": 1, "good": True, "shut": [], "count": 0, "settled": {}, "asked": None}
        self.enterContext(patch.object(recovery_controller, "judged", judged))
        self.enterContext(patch.object(recovery_controller, "observation", lambda co, member, key, sample: self.finance_log if key == "finance-log" else self.people))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *_: None))

    def finance(self, path, body):
        if path == "/status":
            return {"new_money_held": self.holds, "held_invoices": self.door}
        if body["action"] == "money-line":
            self.door = {**self.door, "shut": sorted({*self.door["shut"], *body["shut"]} - set(self.door["settled"]))}
            return self.door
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
        self.assertEqual(self.said, [{"member": "finance", "boot": "b", "action": "money-yes", "report_sha256": got["yes_to"], "log_end": "1-a", "turn": 1}])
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
        self.c.clients["finance"].call = lambda p, b: {"new_money_held": True} if p == "/status" else self.door if b["action"] == "money-line" else slow(p, b)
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
            if body["action"] == "money-line":
                return self.door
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
                self.assertEqual([(n["word"], n["used"]) for n in after_recovery.notices(self.c, {"finance": {"held_invoices": {"count": 2, "good": True}}})][1:], [("A_PAYMENT_HAS_NO_INVOICE", 2)], raw)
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
                self.assertEqual((got["report"]["pages"], got["next"]), ([{**lost, "settled": None}], advice.NO_PAGE_FOR_ANYBODY + advice.YES_TO + got["yes_to"]), (name, how))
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

    def lost(self, *which):
        self.pages = [{"invoice": "fin-inv-" + x * 26, "why": "PAID_INVOICE_UNKNOWN", "page": "cs_" + x, "payment": "pi_" + x, "client": "acme", "cents": 1, "lost": True, "made": "d", "created": 1_000} for x in which]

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
            rows = [{"word": w, "member": "finance", "what": ",".join("fin-inv-%026d %s 1200.00" % (n, client) for n in range(8)), "used": 9, "limit": 0} for w in ("INVOICES_ARE_HELD", "A_PAYMENT_HAS_NO_INVOICE", "MONEY_BELONGS_TO_NO_INVOICE", "PAGES_CAN_STILL_BE_PAID", "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", "A_PAYMENT_IS_SETTLED_BY_A_PERSON")]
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

    def test_both_copies_of_the_report_are_gone(self):
        """Item 95. It is told as what it is, never as "no recovery"; one check makes it anew from the facts, and what a person had said stands at the door. After the yes the look does it by itself."""
        self.lost("A")
        (self.c.root / "recovery-bootstrap.json").write_bytes(canonical({"old": {"recovery": {"provider": {"books_until": "2026-12-01T00:00:00Z"}}}}))
        for how in (b"{", None):
            with self.subTest(how):
                self.check()
                self.door["settled"], self.door["shut"] = {"pi_A": 5}, []
                self.breaks(*recovery_controller.REPORTS, how=how)
                self.assertEqual(ask(self.me, ["report"])["next"], advice.REPORT_IS_GONE)
                self.assertEqual([(n["word"], n["what"], n["limit"]) for n in after_recovery.notices(self.c)], [("NEW_MONEY_IS_HELD", None, 0)])
                self.asked.clear()
                got = self.check()
                self.assertTrue(self.before.get("anew"))  # then a page made while the log was read is no news that waits: no report says what was there before (item 19, Y13)
                self.assertEqual((self.asked, got["report"]["pages"][0]["settled"], got["report"]["shut"]), ([("show", "2026-12-01T00:00:00Z")], {"at": 5}, []))
        now, look = self.after_the_yes()
        look(now + 60)
        self.breaks(*recovery_controller.REPORTS)
        look(now + 120)
        self.assertEqual(after_recovery.report(self.c.root)["pages"][0]["settled"], {"at": 5})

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
        (self.c.root / "recovery-selection.json").write_bytes(canonical({"selection": {"locator": {"set_id": "set-1"}}, "scope": {"account": "acct_x", "mode": "TEST", "accepted": recovery_books.digest(self.disagree)}}))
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

    def books(self, **invoices):
        """The log of Finance as it is now: it grows. If one is not there any more it is another log."""
        was, self.in_the_log = getattr(self, "in_the_log", {}), dict(invoices)
        new = {x: v for x, v in invoices.items() if was.get(x) != v} if set(was) <= set(invoices) else invoices
        self.finance_log = (self.finance_log if set(was) <= set(invoices) else b"") + b"".join(canonical({"data": {"ops": [["put", {"coll": "invoices", "id": "fin-inv-" + x * 26, "rec": {"client_id": client, "total": total, "status": status, "drafted_at": "2026-12-01T00:00:00Z"}}]]}}) + b"\n" for x, (client, total, status) in new.items())

    def word(self, *words):
        return ask(self.me, list(words), sleep=lambda _: time.sleep(.001))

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
        told, said = next(n for n in after_recovery.notices(self.c) if n["word"] == "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM"), []
        schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: said.extend(lines), "x", {**told, "since": 1})
        self.assertEqual(said[-1], "what to do: " + advice.CONTACT_THEM)

    def test_a_strange_client_silences_no_report(self):
        """The observer takes a report whole or not at all."""
        self.pages = [{"invoice": "fin-inv-" + "A" * 26, "why": "PAID_PAGE_UNKNOWN", "page": "cs_A", "payment": "pi_A", "client": client, "cents": 5, "lost": False} for client in ("a b,c", "x" * 300, "\u00e9", None)]
        self.check()
        rows = after_recovery.notices(self.c)
        self.assertEqual([n["word"] for n in rows], ["NEW_MONEY_IS_HELD", "INVOICES_ARE_HELD"])
        schedule_state.notices(rows)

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
        self.c.clients["finance"].call = lambda p, b: {"new_money_held": True} if p == "/status" else self.door if b["action"] == "money-line" else {"held": True}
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
        (self.c.root / "recovery-selection.json").write_bytes(canonical({"selection": {"locator": {"set_id": "set-1"}}, "scope": {"account": "acct_x", "mode": "TEST", "accepted": recovery_books.digest(self.disagree)}}))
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
        for words in (["report"], ["check"], ["yes", SHA], ["page", "fin-inv-" + "A" * 26], ["void", "fin-inv-" + "A" * 26, SHA], ["line"], ["line", SHA], ["line", "from-41"], ["settled", "pi_1a"], ["settled-undo", "cs_test_1a", SHA], ["settled", "pi_1a", "from-41"]):
            self.assertEqual(admin_entrypoint.configuration(env, ["recovery", *words]), {"role": "recovery", "token": "c" * 64, "words": words})
        for words in ([], ["yes"], ["yes", "x"], ["resume"], ["report", "x"], ["page"], ["page", "pi_1a"], ["page", "all"], ["page-undo", "fin-inv-" + "A" * 26], ["release", "fin-inv-" + "A" * 26], ["line", "x"], ["line", "line"], ["settled", "fin-inv-" + "A" * 26], ["settled", "pi_1a", "x"], ["settled-undo-undo", "pi_1a"], ["other-work", "pi_1a"]):
            with self.assertRaises(admin_entrypoint.Refused):
                admin_entrypoint.configuration(env, ["recovery", *words])


if __name__ == "__main__":
    unittest.main()
