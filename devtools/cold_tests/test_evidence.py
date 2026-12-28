"""R38-CF-1, 4. The proof of the money and of the business in a recovery: one sound set of evidence, and a table in which exactly ONE thing of it is spoiled. Each has to be
refused, and as a contradiction exactly if it is one. Everything goes through the real provider_scope, reconcile and business_checks. At the end two whole recoveries with
these three and a Stripe that is asked over the wire."""
import copy
import hashlib
import http.client
import http.server
import json
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import _runtime_path  # noqa: F401
import b2_adapter
import member_restore
import provider_recovery
import recovery_controller
import recovery_service
import remote_restore
import test_a_whole_role as whole
import test_money_recovery
from contradiction import marked
from owner_wire import MEMBERS, Refused, canonical
from recovery_money import digest

SCOPE = {"account": "acct_test", "invoice": "inv_test", "client": "client_test", "session": "cs_test", "payment_intent": "pi_test", "mode": "TEST", "acceptance": "acc_test", "tenant": "ten_test", "audit": "aud_test"}
LAST = 5  # the line of Finance's log with the event


def sound(at=100):
    """What Stripe answers, and what the applications hold. at: when the last event was."""
    charge = {"id": "ch_test", "object": "charge", "payment_intent": "pi_test"}
    legal = {"acceptance_id": "acc_test", "doc_id": "doc", "version": "1.0", "doc_sha256": "a" * 64}
    books = test_money_recovery.fixture()
    books["invoice"]["legal_ref"] = dict(legal)
    return {
        "account": {"id": "acct_test", "object": "account"},
        "session": {"id": "cs_test", "object": "checkout.session", "created": at - 10, "livemode": False, "payment_intent": "pi_test", "client_reference_id": "inv_test", "currency": "usd", "amount_total": 150000, "payment_status": "paid"},
        "payment": {"id": "pi_test", "object": "payment_intent", "livemode": False, "status": "succeeded", "currency": "usd", "amount_received": 150000, "metadata": {"invoice_id": "inv_test"},
                    "latest_charge": {"livemode": False, "payment_intent": "pi_test", "currency": "usd", "amount": 150000, "amount_refunded": 50000, "balance_transaction": {"currency": "usd", "amount": 150000, "fee": 4380, "net": 145620}}},
        "event": {"id": "evt_one", "object": "event", "type": "charge.refunded", "created": at, "livemode": False, "api_version": provider_recovery.VERSION, "data": {"object": charge}},
        "page": {"object": "list", "url": "/v1/events", "has_more": False},
        "books": books,
        "acceptance": {**legal, "evidence_sufficient": True, "basis_in_force": True},
        "audit": {"audit_id": "aud_test", "tenant_id": "ten_test", "invoice_id": "inv_test", "status": "completed", "report_sha256": "c" * 64},
        "reports": [{"audit_id": "aud_test", "tenant_id": "ten_test", "audit_report_sha256": "c" * 64, "document_sha256": "d" * 64}],
    }


def put(evidence, path, value):
    """path: "session.currency". A value that can be called makes the new one of the old one."""
    *way, last = [int(k) if k.lstrip("-").isdigit() else k for k in path.split(".")]
    for k in way:
        evidence = evidence[k]
    evidence[last] = value(evidence[last]) if callable(value) else value


def relog(books, change):
    """Finance's log with something else in it, and in itself sound again: every line, every digest, every anchor in the Ledger."""
    rows = [json.loads(x) for x in books["finance_log"].splitlines()]
    change(rows)
    books["ledger_events"] = [e for e in books["ledger_events"] if e["event_type"] != "local_log_appended"]
    before, epoch, lines = "0" * 64, None, []
    for row in rows:
        row.pop("record_sha256")
        row["prev_line_sha256"] = before
        row["record_sha256"] = digest(row)
        raw = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
        before = hashlib.sha256(raw).hexdigest()
        epoch = epoch or before[:16]
        lines.append(raw)
        books["ledger_events"].append({"event_id": "fin-log-%s-%d-%s" % (epoch, row["seq"], before[:40]), "department": "finance", "event_type": "local_log_appended", "subject_id": "fin-log",
                                       "payload_sha256": digest({"epoch": epoch, "seq": row["seq"], "line_sha256": before, "kind": row["kind"]})})
    books["finance_log"] = b"\n".join(lines) + b"\n"


def booked(**fields):
    """How Finance has recorded the event."""
    return lambda e: relog(e["books"], lambda rows: rows[LAST - 1]["data"]["ops"][0][1]["rec"].update(fields))


class Stripe:
    """later: what the session says from the second time on that it is asked."""

    def __init__(self, evidence):
        self.e, self.asked, self.later = evidence, 0, {}

    def _call(self, method, path, query=None):
        if path == "/v1/account":
            return "ok", 200, self.e["account"]
        if path == "/v1/events":
            high = int(dict(query)["created[lte]"])
            return "ok", 200, {**self.e["page"], "data": [e for e in [self.e["event"]] if type(e["created"]) is not int or e["created"] <= high]}
        if path.startswith("/v1/checkout/sessions/"):
            self.asked += 1
            return "ok", 200, {**self.e["session"], **(self.later if self.asked > 1 else {})}
        return "ok", 200, self.e["payment"]


def judge(e, later=None):
    """The three, as execute asks them."""
    stripe = Stripe(e)
    stripe.later = later or {}
    v = recovery_controller.provider_scope(stripe, SCOPE, 111, 0)
    v.reconcile(v.inventory(), e["books"])
    try:
        recovery_controller.business_checks(e["books"]["invoice"], e["acceptance"], e["audit"], e["reports"], SCOPE)
    except Refused as exc:
        raise recovery_controller.contradicts(exc)


def posting(e):
    """Finance has posted something that is in the Ledger, and the journal does not know it."""
    e["books"]["ledger_events"].append({"event_id": "lost", "department": "finance", "event_type": "journal_entry_posted", "subject_id": "entry9", "payload_sha256": "a" * 64})


def twice(e):
    e["books"]["ledger_events"].append(dict(e["books"]["ledger_events"][0]))


def other_type(e):
    e["event"]["type"] = "charge.dispute.created"
    booked(type="charge.dispute.created")(e)


C = "payment.latest_charge."
B = C + "balance_transaction."
YES, NO = True, False
# (what, how, a contradiction?)
TABLE = [
    ("another account", ("account.id", "acct_other"), YES), ("no account", ("account.object", "x"), YES),
    ("the events are of live money", ("event.livemode", True), YES), ("an event of another version", ("event.api_version", "2020-01-01"), YES), ("a type that nobody asked for", other_type, YES), ("no event", ("event.object", "x"), YES),
    ("an event of another payment", ("event.data.object.payment_intent", "pi_other"), YES), ("an event without a name", ("event.id", None), NO), ("an event before the session", ("event.created", 1), NO), ("an event without a time", ("event.created", "100"), NO),
    ("no list of events", ("page.object", "x"), NO), ("a list of something else", ("page.url", "/v1/x"), NO), ("no word whether there are more", ("page.has_more", None), NO),
    ("an event that Finance ignored", booked(status="ignored_unknown"), NO), ("Finance booked another object", booked(object_id="ch_other"), NO), ("Finance booked another type", booked(type="charge.succeeded"), NO), ("Finance has it under another name", booked(event_id="evt_two"), NO), ("Finance has no word on it", booked(status=None), NO),
    # the first look at the session
    ("another session", ("session.id", "cs_other"), YES), ("no session", ("session.object", "x"), YES), ("the session of another invoice", ("session.client_reference_id", "inv_other"), YES), ("the session of another payment", ("session.payment_intent", "pi_other"), YES), ("a session of live money", ("session.livemode", True), YES),
    ("the session is not paid", ("session.payment_status", "unpaid"), YES), ("the session is in euro", ("session.currency", "eur"), YES), ("the session is over another amount", ("session.amount_total", 149999), YES),
    # and when the money is compared
    *(("later " + what, {field: value}, YES) for what, field, value in (("another session", "id", "cs_other"), ("no session", "object", "x"), ("of another invoice", "client_reference_id", "inv_other"), ("of another payment", "payment_intent", "pi_other"), ("of live money", "livemode", True))),
    ("another payment", ("payment.id", "pi_other"), YES), ("no payment", ("payment.object", "x"), YES), ("a payment of live money", ("payment.livemode", True), YES), ("the payment did not succeed", ("payment.status", "requires_capture"), YES), ("the payment is in euro", ("payment.currency", "eur"), YES),
    ("another amount was received", ("payment.amount_received", 149999), YES), ("the payment of another invoice", ("payment.metadata.invoice_id", "inv_other"), YES),
    ("no charge", ("payment.latest_charge", "ch_test"), YES), ("a charge of live money", (C + "livemode", True), YES), ("the charge of another payment", (C + "payment_intent", "pi_other"), YES), ("the charge is in euro", (C + "currency", "eur"), YES), ("the charge is over another amount", (C + "amount", 149999), YES),
    ("more was given back than paid", (C + "amount_refunded", 150001), YES), ("less was given back than booked", (C + "amount_refunded", 25000), YES), ("more was given back than booked", (C + "amount_refunded", 60000), YES), ("no number for what was given back", (C + "amount_refunded", None), YES),
    ("the fee is not known yet", (C + "balance_transaction", None), NO), ("no fee", (C + "balance_transaction", "txn"), YES), ("the fee is in euro", (B + "currency", "eur"), YES), ("the fee is of another amount", (B + "amount", 149999), YES), ("no number for the fee", (B + "fee", None), YES),
    ("another fee", (lambda e: e["payment"]["latest_charge"]["balance_transaction"].update(fee=4381, net=145619)), YES), ("the rest does not fit the fee", (B + "net", 145619), YES), ("a fee as high as the amount", (lambda e: e["payment"]["latest_charge"]["balance_transaction"].update(fee=150000, net=0)), YES),
    ("the books are only a part", ("books.journal.next_cursor", "x"), NO), ("the books have something more", ("books.x", 1), NO),
    ("another invoice", ("books.invoice.invoice_id", "inv_other"), YES), ("the invoice of another client", ("books.invoice.client_id", "client_other"), YES), ("an invoice in euro", ("books.invoice.currency", "EUR"), YES), ("an invoice over nothing", ("books.invoice.total", "0.00"), YES),
    ("Compliance holds the invoice", ("books.invoice.held_compliance", {"at": "x"}), YES), ("the invoice says another refund", ("books.invoice.refunded", "0.00"), YES), ("the invoice is not paid", ("books.invoice.status", "issued"), YES),
    ("a posting that the journal does not know", posting, YES), ("one name twice in the Ledger", twice, YES), ("the last refund is not in the journal", ("books.journal.entries", lambda x: x[:-1]), YES), ("no payment in the journal", ("books.journal.entries", lambda x: x[:1]), YES),
    ("a posting is not in the Ledger", ("books.ledger_events", lambda x: x[2:]), YES), ("another content in the Ledger", ("books.ledger_events.0.payload_sha256", "f" * 64), YES),
    # acceptance, audit and reports
    ("another acceptance", ("acceptance.acceptance_id", "x"), YES), ("the invoice names another acceptance", ("books.invoice.legal_ref.acceptance_id", "x"), YES), ("the acceptance of another document", ("acceptance.doc_id", "x"), YES), ("of another version", ("acceptance.version", "2.0"), YES), ("of another text", ("acceptance.doc_sha256", "f" * 64), YES),
    ("the evidence is not enough", ("acceptance.evidence_sufficient", False), YES), ("no word about the evidence", ("acceptance.evidence_sufficient", None), YES), ("its basis is not in force", ("acceptance.basis_in_force", False), YES), ("another audit", ("audit.audit_id", "x"), YES), ("the audit of another tenant", ("audit.tenant_id", "x"), YES), ("the audit of another invoice", ("audit.invoice_id", "x"), YES),
    ("the audit still runs", ("audit.status", "running"), YES), ("an audit without a report", ("reports", []), YES), ("no list of reports", ("reports", None), YES), ("too many reports", ("reports", lambda x: x * 1001), YES), ("an audit without a digest", ("audit.report_sha256", None), YES), ("a digest that is none, on both sides", lambda e: (e["audit"].update(report_sha256="c"), e["reports"][0].update(audit_report_sha256="c")), YES),
    ("the report of another audit", ("reports.0.audit_id", "x"), YES), ("the report of another tenant", ("reports.0.tenant_id", "x"), YES), ("another report than the audit's", ("reports.0.audit_report_sha256", "e" * 64), YES), ("a report without a document", ("reports.0.document_sha256", None), YES),
]
ENDED = {"status": "interrupted", "report_sha256": None, "completed_at": "2026-11-03T00:00:00Z", "interrupted_reason": "RUN_FAILED"}  # an audit that broke off has a table of its own
BROKE_OFF = [("a report nevertheless", {}, None), ("with a digest", {"report_sha256": "c" * 64}, []), ("with a report inside", {"report": {}}, []), ("without an end", {"completed_at": None}, []), ("with an end that is no time", {"completed_at": 5}, []), ("with a reason that is no word", {"interrupted_reason": 5}, []), ("with an empty end", {"completed_at": ""}, []), ("without a reason", {"interrupted_reason": None}, []), ("with an empty reason", {"interrupted_reason": ""}, [])]


class OneThingSpoiled(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: 111, monotonic=lambda: 0)))

    def spoiled(self, how):
        e, later = sound(), None
        if type(how) is dict:
            later = how
        elif callable(how):
            how(e)
        else:
            put(e, *how)
        return e, later

    def test_the_table(self):
        judge(sound())  # the control
        e = sound()
        relog(e["books"], lambda rows: None)
        judge(e)  # and a log that was written anew is sound as well
        self.assertEqual(len({what for what, _, _ in TABLE}), len(TABLE))
        for what, how, contradiction in TABLE:
            with self.subTest(what):
                with self.assertRaises((Refused, ValueError)) as no:
                    judge(*self.spoiled(how))
                self.assertEqual(marked(no.exception), contradiction, no.exception)

    def test_an_audit_that_broke_off(self):
        e = sound()
        e["audit"].update(ENDED)
        judge({**e, "reports": []})
        for what, more, reports in BROKE_OFF:
            with self.subTest(what), self.assertRaises(Refused):
                judge({**e, "audit": {**e["audit"], **more}, "reports": e["reports"] if reports is None else reports})


class TheFirstLook(unittest.TestCase):
    """Before a service is asked for anything: the session alone, and the list of the events alone."""

    def test_the_session(self):
        recovery_controller.provider_scope(Stripe(sound()), SCOPE, 111, 0)
        for field, value in (("id", "cs_other"), ("object", "x"), ("client_reference_id", "inv_other"), ("payment_intent", "pi_other"), ("livemode", True)):
            e = sound()
            put(e, "session." + field, value)
            with self.subTest(field), self.assertRaisesRegex(Refused, "lifetime binding") as no:
                recovery_controller.provider_scope(Stripe(e), SCOPE, 111, 0)
            self.assertTrue(marked(no.exception))
        for answer in (("http", 404, None), ("ok", 201, sound()["session"]), ("http", 200, sound()["session"]), ("ok", 200, [])):
            with self.subTest(answer[:2]), self.assertRaisesRegex(Refused, "read refused") as no:
                recovery_controller.provider_scope(NS(_call=lambda *a, answer=answer, **k: answer), SCOPE, 111, 0)
            self.assertFalse(marked(no.exception))

    def test_the_list_of_the_events(self):
        def events(*rows, more=False):
            """-> what the list makes of these events: (id, created)."""
            e = sound()
            pages = [[{**e["event"], "id": i, "created": t} for i, t in rows]]
            call = Stripe(e)._call
            port = NS(_call=lambda method, path, query=None: ("ok", 200, {**e["page"], "data": pages[0], "has_more": more}) if path == "/v1/events" else call(method, path, query))
            return recovery_controller.provider_scope(port, SCOPE, 111, 0).inventory()["events"]
        self.assertEqual(list(events(("evt_a", 101), ("evt_b", 100))), ["evt_a", "evt_b"])
        for what, rows, more, word in (("a name twice", [("evt_a", 100)] * 2, False, "identity/order"), ("not in their order", [("evt_a", 100), ("evt_b", 101)], False, "identity/order"), ("after the end", [("evt_a", 112)], False, "identity/order"), ("a strange name", [("evt_a/b", 100)], False, "identity/order"),
                                      ("too many", [("evt_%d" % n, 100) for n in range(101)], False, "page shape"), ("more, and none is there", [], True, "empty continuation")):
            with self.subTest(what), self.assertRaisesRegex(provider_recovery.Refused, word):
                events(*rows, more=more)


class TheOtherMarks(unittest.TestCase):
    """R38-CF-4: the contradictions of the copy and of the delivery, each with the untouched one beside it."""

    def test_the_copy(self):
        good = copy.deepcopy(whole.CATALOG)
        manifest = whole.MANIFESTS["legal"]
        receipt = good["members"]["legal"]
        remote_restore.validate_catalog(whole.LOCATOR, good)
        remote_restore.validate_manifest(manifest, receipt)
        remote_restore.tree(b'{"type":"file","path":"/a"}', {"/a"})
        cases = {
            "the catalog": lambda: remote_restore.validate_catalog(whole.LOCATOR, {**good, "seals_sha256": "9" * 64}),
            "a member of the catalog": lambda: self.member(good),
            "a manifest": lambda: remote_restore.validate_manifest({**manifest, "files": {}}, receipt),
            "the list of the files": lambda: remote_restore.tree(b'{"type":"file","path":"/b"}', {"/a"}),
        }
        for what, do in cases.items():
            with self.subTest(what), self.assertRaises(b2_adapter.Refused) as no:
                do()
            self.assertTrue(marked(no.exception), what)

    def test_each_word_of_the_catalog(self):
        """Its digests fit each time: what is wrong is only the one word."""
        def judged(locator=None, catalog=None, member=None):
            cat = {**copy.deepcopy(whole.CATALOG), **(catalog or {})}
            if member:
                cat["members"]["legal"].update(member)
            digests = {"catalog_sha256": b2_adapter.digest(cat), "members_sha256": b2_adapter.digest(cat["members"]), "seals_sha256": cat["seals_sha256"]} if type(cat["members"]) is dict else {}
            return remote_restore.validate_catalog({**whole.LOCATOR, **digests, **(locator or {})}, cat)
        judged()
        members = whole.CATALOG["members"]
        for how in ({"locator": {"x": 1}}, {"locator": {"schema": "x"}}, {"locator": {"set_id": 1}}, {"locator": {"set_id": "cold-x"}}, {"locator": {"repository": "x"}}, {"locator": {"snapshot": "x"}}, {"locator": {"catalog_sha256": "9" * 64}}, {"locator": {"members_sha256": "9" * 64}}, {"locator": {"seals_sha256": "9" * 64}},
                    {"catalog": {"x": 1}}, {"catalog": {"schema": "x"}}, {"catalog": {"set_id": "cold-" + "9" * 32}}, {"catalog": {"members": {m: v for m, v in members.items() if m != "seo"}}},
                    {"member": {"x": 1}}, {"member": {"schema": "x"}}, {"member": {"member": "seo"}}, {"member": {"set_id": "cold-" + "9" * 32}}, {"member": {"repository": "x"}}, {"member": {"verification": "x"}}, {"member": {"snapshot": "x"}}):
            with self.subTest(how), self.assertRaises(b2_adapter.Refused):
                judged(**how)

    def member(self, good):
        """A catalog that fits its digests, but names a repository of somebody else."""
        cat = copy.deepcopy(good)
        cat["members"]["legal"]["repository"] += "x"
        remote_restore.validate_catalog({**whole.LOCATOR, "catalog_sha256": b2_adapter.digest(cat), "members_sha256": b2_adapter.digest(cat["members"])}, cat)


class Http(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        at = urlsplit(self.path)
        _, status, value = self.server.stripe._call("GET", at.path, [(k, v[0]) for k, v in parse_qs(at.query).items()])
        raw = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class AWholeRecovery(whole.TheRecovery):
    """With the real provider_scope, reconcile and business_checks. The last refund came after the backup: its event is delivered and booked during the recovery."""

    def role(self, spoil=lambda e: None):
        self.e = e = sound(int(time.time()) - 500)
        spoil(e)
        lines = e["books"]["finance_log"].splitlines(keepends=True)
        self.line, entries, events = lines[-1], e["books"]["journal"]["entries"], e["books"]["ledger_events"]
        event = canonical({k: v for k, v in e["event"].items() if k != "object"})
        files, manifests, catalog, locator = copy.deepcopy((whole.FILES, whole.MANIFESTS, whole.CATALOG, whole.LOCATOR))
        files["finance"]["fin_log.jsonl"] = b"".join(lines[:-1])
        manifests["finance"]["files"]["fin_log.jsonl"] = {"bytes": len(files["finance"]["fin_log.jsonl"]), "sha256": hashlib.sha256(files["finance"]["fin_log.jsonl"]).hexdigest()}
        catalog["members"]["finance"]["manifest_sha256"] = b2_adapter.digest(manifests["finance"])
        locator.update(catalog_sha256=b2_adapter.digest(catalog), members_sha256=b2_adapter.digest(catalog["members"]))
        order = {"kind": "recover", "selection": {**whole.ORDER["selection"], "locator": locator}, "scope": SCOPE}
        for name, value in (("FILES", files), ("MANIFESTS", manifests), ("CATALOG", catalog), ("LOCATOR", locator), ("ORDER", order), ("EVENT", event)):
            self.enterContext(patch.object(whole, name, value))
        self.stripe_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Http)
        self.stripe_server.stripe = Stripe(e)
        threading.Thread(target=self.stripe_server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(lambda: (self.stripe_server.shutdown(), self.stripe_server.server_close()))
        scope, money, business = recovery_controller.provider_scope, provider_recovery.ProviderInterval.reconcile, recovery_controller.business_checks
        s = super().role()
        read = recovery_controller.observation

        def observation(co, m, key, sample):
            """Finance's log comes over the wire; the other readings are what those applications would say of the same books."""
            if key == "finance-log":
                return read(co, m, key, sample)
            all_booked = self.booked() == 1
            return copy.deepcopy({"journal": {"entries": entries if all_booked else entries[:-1], "next_cursor": None}, "ledger": [{**x, "kind": "event"} for x in events] + [{"kind": "line"}], "invoice": e["books"]["invoice"], "acceptance": e["acceptance"], "audit": e["audit"], "reports": {"reports": e["reports"]}}[key])
        for thing, name, value in ((recovery_controller, "provider_scope", scope), (recovery_controller, "business_checks", business), (recovery_controller, "observation", observation), (provider_recovery, "PAUSE", .1)):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *a: NS(_call=self.over_the_wire)))
        self.assertIs(provider_recovery.ProviderInterval.reconcile, money)
        return s

    def over_the_wire(self, method, path, query=None):
        c = http.client.HTTPConnection("127.0.0.1", self.stripe_server.server_port, timeout=5)
        try:
            c.request(method, path + ("?" + urlencode(query) if query else ""))
            r = c.getresponse()
            return "ok", r.status, json.loads(r.read())
        finally:
            c.close()

    def books(self, events, eid):
        self.events.append(eid)
        with (events.o.source / "fin_log.jsonl").open("ab") as f:
            f.write(self.line)
        return {"event_id": eid}

    def test_sound_evidence_opens(self):
        s = self.role()
        self.goes_well(s, 1)
        self.assertEqual(self.events, ["evt_one"])

    def test_one_thing_spoiled_stays_shut(self):
        for how, word in ((lambda e: put(e, "payment.latest_charge.amount_refunded", 60000), "REFUND_TOTAL"), (lambda e: put(e, "acceptance.evidence_sufficient", False), "ACTUAL_ACCEPTANCE_EVIDENCE")):
            with self.subTest(word):
                self.doCleanups()
                self.setUp()
                s = self.role(how)
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.why["word"]), ("LOCKED", word))
                self.assertEqual([o.front.opened for o in self.owners.values()], [False] * 5)

    def test_a_delivery_that_nobody_asked_for(self):
        """R38-CF-4: the last mark."""
        s = self.role()
        with patch.object(recovery_service.Service, "deliveries", lambda service, inventory: iter([(canonical({"id": "evt_other"}), "t=1")])):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why["word"], self.events), ("LOCKED", "UNEXPECTED_SIGNED_DELIVERY", []))

    def test_an_archive_with_another_file(self):
        """The archive of a service holds a file that its manifest does not know."""
        s, real = self.role(), member_restore.b.contents
        with patch.object(member_restore.b, "contents", lambda raw: {**real(raw), "x": b""}):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why), ("LOCKED", {"word": "ARCHIVE_COVERAGE", "member": MEMBERS[0]}))


for name in [n for n in dir(whole.TheRecovery) if n.startswith("test_")]:  # they have run in their own module
    setattr(AWholeRecovery, name, AWholeRecovery.__dict__.get(name))

if __name__ == "__main__":
    unittest.main()
